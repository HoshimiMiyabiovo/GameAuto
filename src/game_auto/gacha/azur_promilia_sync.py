"""蓝色星原：旅谣 抽卡记录的映射与入库（纯数据处理，不抓包、不联网）。

本模块的定位
------------
上游是 ``azur_promilia_capture`` 抓来的 :class:`GachaRecord` 原始记录，
下游是项目统一的 ``gacha_records`` 表。中间这一步负责：

1. **卡池分类映射**：``pool_id`` → ``pools[].category`` → ``categories[].名称``。
   映射表内置于 ``azur_promilia_mapping.json``（源自客户端资源，随游戏版本更新）。
2. **星级归一化**：服务端 ``rarity_raw`` 是 0 基，界面用 1 基星级，
   二者**恒定差 1**（角色 3/4、灵子 2/3/4 分别对应 4/5、3/4/5 星）。
   映射表里两者都存，落库用 ``stars``，不做二次加减。
3. **字段适配**：转成 ``gacha_records`` 的列结构，复用
   ``UNIQUE(game_code, uid, record_id)`` 天然去重。

为什么不在这里做统计
--------------------
抽卡分析（出金间隔、UP 命中率）统一由 ``gacha/hub.py`` 按 ``game_code`` 分派，
本模块只保证「记录进库且字段正确」。若要接分析页，只需在
``GACHA_GAME_DEFS`` 与 ``hub`` 的分派处加一个分支。

时间口径
--------
``gacha_time_raw`` 是服务端时间戳。映射表口径与原工具一致采用 **UTC+8**
（``display_time_utc8``），落库 ``time`` 写成 ``YYYY-MM-DD HH:MM:SS`` 字符串，
与米哈游系保持一致，便于跨游戏统一排序。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .azur_promilia_kcp import GachaRecord
from .record_order import record_sort_key

LOGGER = logging.getLogger("GameAutomation")

# game_code：与 gacha/hub.py 的 GACHA_GAME_DEFS、games/azur_promilia.py 的
# game_key 对齐，避免落库时出现第二套命名。
AZUR_GAME_CODE = "azur_promilia"

_CN_TZ = timezone(timedelta(hours=8))
_MAPPING_PATH = Path(__file__).with_name("azur_promilia_mapping.json")

# 池号在映射表里查不到时的占位。**不要**抛异常：游戏上新池是常态，
# 一条记录没映射上不该让整次同步失败，落库时保留池号并标 WARNING 即可。
UNKNOWN_POOL_LABEL = "卡池 #{pool_id}"


class AzurMappingError(RuntimeError):
    """映射表损坏或结构不符（属于打包错误，必须修，不可静默降级）。"""


@lru_cache(maxsize=1)
def load_mapping(path: Optional[str] = None) -> Dict[str, Any]:
    """加载内置映射表（进程内缓存）。

    失败模式：文件缺失或 JSON 结构坏 → :class:`AzurMappingError`。
    这类问题只能靠修包解决，不返回空表糊弄过去（否则所有记录都变成「未知卡池」，
    故障从「报错」退化成「静默错数据」，更难排查）。
    """
    target = Path(path) if path else _MAPPING_PATH
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AzurMappingError(f"抽卡映射表缺失：{target}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise AzurMappingError(f"抽卡映射表读取失败：{target} → {exc}") from exc

    for key in ("categories", "pools", "items"):
        if not isinstance(payload.get(key), dict) or not payload[key]:
            raise AzurMappingError(f"抽卡映射表缺少有效字段：{key}")
    return payload


def mapping_resource_version() -> str:
    """映射表对齐的游戏资源版本（非客户端版本）。"""
    return str(load_mapping().get("resource_version") or "")


def resolve_pool(pool_id: str) -> Tuple[str, str]:
    """池号 → (卡池显示名, 分类显示名)。

    两级都可能缺：新池（``pool_id`` 未登记）退回 ``卡池 #<id>``；
    池登记了但 category 未登记则分类留空串。两种情况都记 WARNING，
    不抛异常——游戏更新快于本工具时，部分记录仍应入库。
    """
    mapping = load_mapping()
    pools: Dict[str, Any] = mapping["pools"]
    categories: Dict[str, Any] = mapping["categories"]

    key = str(pool_id or "")
    pool = pools.get(key)
    if not isinstance(pool, dict):
        LOGGER.warning(
            "[蓝色星原抽卡] 池号 %s 不在映射表（resource_version=%s），"
            "按「%s」入库；请随游戏版本更新 azur_promilia_mapping.json",
            key, mapping.get("resource_version"), UNKNOWN_POOL_LABEL.format(pool_id=key),
        )
        return UNKNOWN_POOL_LABEL.format(pool_id=key), ""

    pool_name = str(pool.get("name") or UNKNOWN_POOL_LABEL.format(pool_id=key))
    category_key = str(pool.get("category") or "")
    category_name = str(categories.get(category_key) or "")
    if not category_name:
        LOGGER.warning(
            "[蓝色星原抽卡] 池号 %s 的分类 %s 未登记，分类留空",
            key, category_key,
        )
    return pool_name, category_name


def resolve_item(item_type: str, item_id: str) -> Tuple[str, str, str]:
    """产物 → (名称, 星级, 类型名)。

    查不到时返回 ``("", "", "")`` 并记 WARNING。**不做数值补全**：
    星级未知就是未知，按 0 星入库会让「出金统计」整体失真。
    """
    mapping = load_mapping()
    items: Dict[str, Any] = mapping["items"]
    type_names: Dict[str, Any] = mapping.get("item_type_names") or {}

    key = f"{item_type}:{item_id}"
    entry = items.get(key)
    type_name = str(type_names.get(str(item_type)) or "")
    if not isinstance(entry, dict):
        LOGGER.warning(
            "[蓝色星原抽卡] 产物 %s 不在映射表，名称与星级留空（resource_version=%s）",
            key, mapping.get("resource_version"),
        )
        return "", "", type_name
    return (
        str(entry.get("name") or ""),
        str(entry.get("stars") or ""),
        type_name,
    )


def resolve_record_uid(records: Iterable[GachaRecord], fallback: str = "") -> str:
    """从一批记录里定出 uid（落库账号）。

    优先级：记录自带的 ``player_id`` > ``fallback``。
    抓包链路不读账号配置，``player_id`` 是唯一「从协议里直采」的身份来源；
    它缺失时退回到调用方给的值（用户手工填写的 uid），两者都空就返回空串，
    **不造值**——编一个 uid 落库会污染抽卡页账号列表。

    注意：一条记录都没带 player_id 时不要"取最像 ID 的那个字段"硬凑，
    宁可让上层提示用户补 uid。
    """
    for record in records:
        if record.player_id:
            return str(record.player_id)
    return str(fallback or "")


def format_gacha_time(raw: Any) -> str:
    """把 ``gacha_time_raw`` 转成 ``YYYY-MM-DD HH:MM:SS``（UTC+8）。

    容错：接受秒级与毫秒级时间戳（游戏不同字段口径不一，> 1e11 视为毫秒）。
    非正数/无法解析返回空串——时间未知比填个 1970 更诚实。
    """
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    if value > 10_000_000_000:  # 秒级到 2286 年，超过即判定为毫秒
        value //= 1000
    try:
        return datetime.fromtimestamp(value, _CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return ""


def to_db_record(record: GachaRecord, uid: str) -> Dict[str, Any]:
    """单条原始记录 → ``gacha_records`` 行字典。

    ``gacha_type`` 存**卡池显示名**（与 nte/endfield 两路一致：库里存展示名，
    统计页直接按名聚合）；``uigf_gacha_type`` 存池号，作为跨版本稳定标识。
    """
    pool_name, category_name = resolve_pool(record.pool_id)
    name, stars, type_name = resolve_item(record.item_type, record.item_id)
    uid = str(uid or record.player_id or "")

    record_id = record.record_id or _synthetic_record_id(record, uid)
    return {
        "record_id": record_id,
        "uid": uid,
        "gacha_type": pool_name,
        "uigf_gacha_type": str(record.pool_id or ""),
        "item_id": str(record.item_id or ""),
        "name": name,
        "item_type": type_name,
        "rank_type": stars,
        "count": max(1, int(record.item_num or 1)),
        "time": format_gacha_time(record.gacha_time_raw),
        "lang": "zh-cn",
        "timezone": "UTC+8",
        "raw_json": json.dumps(
            {
                "pool_id": record.pool_id,
                "category": record.category or category_name,
                "item_type": record.item_type,
                "item_id": record.item_id,
                "gacha_time_raw": record.gacha_time_raw,
                "record_id": record.record_id,
                "player_id": record.player_id,
                # 来源按记录实际通道写：OCR 与抓包是两条并行数据源，
                # 混标会让「这条记录可靠吗」无法追溯（OCR 需要人工兜底）。
                "source": str((record.raw or {}).get("source") or "kcp_capture"),
            },
            ensure_ascii=False,
        ),
    }


def _synthetic_record_id(record: GachaRecord, uid: str) -> str:
    """服务端未给 record_id 时，用业务键生成稳定的合成 ID。

    稳定性很重要：``gacha_records`` 靠 ``record_id`` 去重，若每次采集都变，
    同一条抽卡会被重复入库。这里用「池号+产物+时间+序号」拼接，
    同一物理抽取在任何一次采集中都得到同一个 ID。
    """
    return "ap_{uid}_{pool}_{type}_{item}_{time}_{num}".format(
        uid=uid or "0",
        pool=record.pool_id or "0",
        type=record.item_type or "0",
        item=record.item_id or "0",
        time=record.gacha_time_raw or 0,
        num=record.item_num or 1,
    )


def build_rows(
    records: Iterable[GachaRecord],
    uid: str,
) -> List[Dict[str, Any]]:
    """批量转换 + 按 ``record_id`` 去重（同一次采集内的重复包）。

    **不按 (time, item) 去重**：十连里同一件物品连出两次是合法数据，
    按内容去重会吃掉真实记录。跨采集的去重交给数据库的 UNIQUE 约束。

    ``uid`` 为空时逐条退回到记录自带的 ``player_id``（抓包链路的正常路径：
    调用方不需要事先知道账号）。仍为空的行照常产出，由入库层拒写并提示。
    """
    rows: List[Dict[str, Any]] = []
    seen: set = set()
    for record in records:
        row = to_db_record(record, uid or record.player_id or "")
        if row["record_id"] in seen:
            continue
        seen.add(row["record_id"])
        rows.append(row)
    # 解析时间 + record_id 自然序：同一发十连的 record_id 尾号 1..10 按原串
    # 排会变成 1,10,2,...,9，批内抽序与垫数错位。
    rows.sort(key=record_sort_key)
    return rows


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总本次同步结果，供日志与 GUI 提示（不含任何账号敏感信息）。"""
    pools: Dict[str, int] = {}
    stars: Dict[str, int] = {}
    unknown_items = 0
    unknown_pools = 0
    for row in rows:
        pool = str(row.get("gacha_type") or "")
        pools[pool] = pools.get(pool, 0) + 1
        star = str(row.get("rank_type") or "")
        if star:
            stars[star] = stars.get(star, 0) + 1
        if not row.get("name"):
            unknown_items += 1
        if pool.startswith("卡池 #"):
            unknown_pools += 1
    return {
        "total": len(rows),
        "pools": pools,
        "stars": stars,
        "unknown_items": unknown_items,
        "unknown_pools": unknown_pools,
        "resource_version": mapping_resource_version(),
    }
