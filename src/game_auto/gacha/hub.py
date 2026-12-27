"""统一抽卡页数据装配。

目标：把八款游戏（原神/星铁/绝区零/鸣潮/终末地/无限暖暖/异环/蓝色星原）
的抽卡记录整理成同一份 payload，供 GachaView.qml 用一套界面渲染：

    overview  KPI
    pools     卡池统计 + 当前垫数
    recent    最近获得（出金）
    top_items 高频出金

各游戏原始解析仍留在自己的分析器里；本模块只做「取数 → 统一字段」的适配，
不复制一套逐游戏的统计逻辑。异环走 NTE_Gacha_Exporter/塔吉多导入，
蓝色星原走本地 OCR 读屏 / 悠悠 data.json 导入（KCP 抓包仅作协议诊断，
见 gacha/azur_promilia_*.py）。
"""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..services.safe_log import safe_debug
from .record_order import parse_record_time, sort_records

LOGGER = logging.getLogger("GameAutomation")

# 统一口径：high_rank 用字符串，和 DB / 现有分析器一致。
GACHA_GAME_DEFS: Dict[str, Dict[str, Any]] = {
    "hk4e": {
        "label": "原神",
        "high_rank": "5",
        "high_label": "5★",
        "pity_cap": 90,
        "icon_group": "hoyo",
    },
    "hkrpg": {
        "label": "星穹铁道",
        "high_rank": "5",
        "high_label": "5★",
        "pity_cap": 90,
        "icon_group": "hoyo",
    },
    "nap": {
        "label": "绝区零",
        "high_rank": "4",
        "high_label": "S级",
        "pity_cap": 90,
        "icon_group": "hoyo",
    },
    "wuwa": {
        "label": "鸣潮",
        "high_rank": "5",
        "high_label": "5★",
        "pity_cap": 80,
        "icon_group": "kuro",
    },
    "endfield": {
        "label": "终末地",
        "high_rank": "6",
        "high_label": "6★",
        # 6★ 基础 0.8%、65 抽起加概率、80 抽小保底必出（官方规则）；
        # 另有「本期累计 120 抽必出当期 UP」的大保底，且不跨池继承。
        # 旧值 99 是早期猜的，会把 79/80 抽的金错标成「偏非」而不是吃满。
        "pity_cap": 80,
        "icon_group": "endfield",
    },
    "nikki": {
        "label": "无限暖暖",
        "high_rank": "5",
        "high_label": "5★",
        "pity_cap": 20,
        "icon_group": "nikki",
    },
    "nte": {
        "label": "异环",
        "high_rank": "5",
        # 异环的稀有度叫 S 级（S 角色 / S 弧盘），不是五星。
        "high_label": "S级",
        # 角色棋盘 90 抽必出当期 UP；弧盘研募单独按 60 抽 S 保底，见 _pity_cap。
        "pity_cap": 90,
        "icon_group": "nte",
    },
    "azur_promilia": {
        # 抽卡记录来自本地 OCR 读屏 / 悠悠 data.json 导入（azur_promilia_ocr/yoyo），非官方接口。
        # 保底口径：角色池 90 抽、灵子池 80 抽且不歪，取角色池作统一上限。
        "label": "蓝色星原",
        "high_rank": "5",
        "high_label": "5★",
        "pity_cap": 90,
        "icon_group": "azur_promilia",
    },
}

GAME_ORDER: Tuple[str, ...] = (
    "hk4e", "hkrpg", "nap", "wuwa", "endfield", "nikki", "nte", "azur_promilia",
)

RECENT_LIMIT = 12
TOP_ITEM_LIMIT = 20


def _num(value: Any) -> int:
    try:
        return int(float(str(value or "0")))
    except Exception:
        return 0


def _fnum(value: Any, digits: int = 1) -> float:
    """浮点字段（官方口径的 average "63.2"、pearpal 的平均间隔）保留小数，
    别被 _num 截成整数——「平均 63.2 抽/金」截成 63 会被当成算错。"""
    try:
        return round(float(str(value or "0")), digits)
    except Exception:
        return 0.0


def _pct(part: int, total: int) -> str:
    if total <= 0:
        return "0%"
    return f"{part / total * 100:.1f}%"


def _rate_value(part: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(part / total * 100, 1)


def _sort_time(value: Any) -> str:
    """时间字段规范化：统一成「YYYY-MM-DD HH:MM:SS」。

    真库同一账号并存 `2026-12-16T20:03:42+08:00`（官方导出）与
    `2026-12-16 20:03:42`（webcache 同步）。界面按前 16 字符显示，两种写法
    QML 都能截对，但「点最近获得卡片定位到同一抽」的比较用的是全串，
    格式不同就跳不过去，索性统一。解析失败退回旧的字符串清洗。
    """
    text = str(value or "")
    parsed = parse_record_time(text)
    if parsed != datetime.min:
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    return text.replace("T", " ").replace("Z", "")


def _category_from_text(pool_name: str, item_type: str, game_code: str) -> str:
    """粗分类：角色 / 武器 / 常驻 / 邦布 / 套装。"""
    item = str(item_type or "").lower()
    pool = str(pool_name or "")
    if "邦布" in item or "邦布" in pool or "bangboo" in item:
        return "bangboo"
    # 蓝色星原的「灵子」是专武位产物，语义等同武器——不映射的话会被
    # 归成角色，最近获得里灵子会显示成「角色」徽标。
    if game_code == "azur_promilia" and ("灵子" in str(item_type or "") or "灵子" in pool):
        return "weapon"
    if (
        "武器" in item or "光锥" in item or "音擎" in item or "weapon" in item
        or "武器" in pool or "光锥" in pool or "音擎" in pool or "弧盘" in pool
    ):
        return "weapon"
    if any(key in pool for key in ("常驻", "标准", "基础", "standard")):
        return "standard"
    if game_code == "nikki":
        return "outfit"
    return "character"


def _pool_category(game_code: str, pool_name: str, history: Sequence[Dict[str, Any]],
                   records: Optional[Sequence[Dict[str, Any]]] = None) -> str:
    # 卡池本身的类型优先：常驻跃迁里也会出光锥，不能因为出货记录就判成武器池。
    pool_level = _category_from_text(pool_name, "", game_code)
    if pool_level != "character":
        return pool_level
    for item in history:
        category = _category_from_text(pool_name, item.get("item_type", ""), game_code)
        if category != "character":
            return category
    if records:
        for record in records:
            item_type = record.get("item_type") or record.get("category") or ""
            category = _category_from_text(pool_name, item_type, game_code)
            if category != "character":
                return category
    return "character"


def _pity_cap(game_code: str, pool_name: str) -> int:
    base = int(GACHA_GAME_DEFS.get(game_code, {}).get("pity_cap", 90) or 90)
    # 异环弧盘研募是「60 抽 S 保底 + 80 抽当期 UP 大保底」两段机制，欧非档位
    # 与池头垫数都按 S 保底 60 算；80 抽那条单独写在 mechanic_note 里，不能
    # 拿 80 当统一上限——否则 57 抽会被标成「正常」，实际离 S 保底只剩 3 抽。
    if game_code == "nte" and "弧盘" in pool_name:
        return 60
    if "武器" in pool_name or "光锥" in pool_name or "音擎" in pool_name or "申领" in pool_name or "弧盘" in pool_name:
        return 80
    if game_code == "nap" and "邦布" in pool_name:
        return 100
    # 蓝色星原：灵子池（专武位）80 抽保底且不歪，角色池 90 抽。这里的
    # 「灵子」不能用上面那串武器关键词命中——它的池显示名是「绯影入怀」
    # 「恒序观测」这类不含武器字样的名字，只能按物品类型/池大类判。
    if game_code == "azur_promilia" and _is_azur_spirit_pool(pool_name):
        return 80
    return base


def _is_azur_spirit_pool(pool_name: str) -> bool:
    """蓝色星原池名是否属于「灵子」（专武位）池。

    映射表里灵子池只有两条：``绯影入怀``（限定，category 2）与
    ``恒序观测``（常驻，category 10）。池名随版本换（限定池每期改名），
    所以这里按「常驻灵子池固定名 + 映射表池号→大类」两级判定，避免把
    新限定灵子池错当成角色池而把保底上限算成 90。
    """
    name = str(pool_name or "")
    if not name:
        return False
    if name.startswith("灵子") or "灵子" in name:
        return True
    try:
        from .azur_promilia_sync import load_mapping

        pools = load_mapping().get("pools") or {}
        for pool in pools.values():
            if isinstance(pool, dict) and str(pool.get("name") or "") == name:
                return str(pool.get("category") or "") == "2" or str(pool.get("category") or "") == "10"
    except Exception:  # noqa: BLE001 - 映射表问题不该让抽卡页报错
        return False
    return False


def _top_items(items: Iterable[Dict[str, Any]], limit: int = TOP_ITEM_LIMIT) -> List[Dict[str, Any]]:
    counter: Counter = Counter()
    sample: Dict[str, Dict[str, Any]] = {}
    for item in items:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        counter[name] += 1
        sample.setdefault(name, item)
    rows: List[Dict[str, Any]] = []
    for name, count in counter.most_common(limit):
        item = dict(sample.get(name) or {})
        item["name"] = name
        item["count"] = count
        rows.append(item)
    return rows


def _account_rows(db, game_code: str) -> List[Dict[str, Any]]:
    try:
        return db.get_gacha_accounts(game_code) or []
    except Exception:
        return []


def _game_counts(db) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for code in GAME_ORDER:
        accounts = _account_rows(db, code)
        record_count = 0
        for account in accounts:
            try:
                record_count += int(db.get_gacha_record_count(code, str(account.get("uid") or "")))
            except Exception as exc:  # noqa: BLE001 - 单账号计数失败不该让整张游戏卡消失
                # 读不出来就少算这个账号的抽数（KPI 偏小），必须留 debug 线索，
                # 否则「记录数对不上」只能翻 DB 猜。
                LOGGER.debug(
                    "[GachaHub] 抽卡记录数读取失败: game=%s uid=%s err=%s",
                    code, account.get("uid"), exc,
                )
        rows.append({
            "code": code,
            "label": GACHA_GAME_DEFS[code]["label"],
            "high_label": GACHA_GAME_DEFS[code]["high_label"],
            "account_count": len(accounts),
            "record_count": record_count,
        })
    return rows


def _pool_from_items(
    game_code: str,
    pool_name: str,
    total: int,
    high_label: str,
    history: Sequence[Dict[str, Any]],
    current_pity: int,
    earliest: str = "",
    latest: str = "",
    category: str = "",
) -> Dict[str, Any]:
    high_count = len(history)
    pities = [max(1, _num(item.get("pity", 0))) for item in history if _num(item.get("pity", 0)) > 0]
    avg = round(sum(pities) / len(pities), 1) if pities else 0
    if not category:
        category = _category_from_text(pool_name, "", game_code)
    return {
        "pool_name": pool_name,
        "category": category,
        "total_pulls": total,
        "high_rarity_count": high_count,
        "high_rarity_rate": _pct(high_count, total),
        "average_pity": avg,
        "current_pity": current_pity,
        "pity_cap": _pity_cap(game_code, pool_name),
        "high_label": high_label,
        "earliest_time": earliest,
        "latest_time": latest,
        "high_rarity_history": list(history),
    }


def _history_item(
    name: str,
    time: str,
    pity: int,
    pool_name: str,
    item_type: str,
    game_code: str,
    item_id: str = "",
    is_new: bool = False,
    up: Optional[bool] = None,
    time_label: str = "",
) -> Dict[str, Any]:
    return {
        "name": str(name or ""),
        "time": _sort_time(time),
        "time_label": time_label,
        "pity": int(pity or 0),
        "pool_name": str(pool_name or ""),
        "category": _category_from_text(pool_name, item_type, game_code),
        "item_type": str(item_type or ""),
        "item_id": str(item_id or ""),
        "is_new": bool(is_new),
        "up": up,
        "draw_index": 0,
        "icon_url": "",
        "icon_path": "",
        "rank_label": GACHA_GAME_DEFS.get(game_code, {}).get("high_label", ""),
    }


def _overview(
    total: int,
    high_count: int,
    history: Sequence[Dict[str, Any]],
    current_pity: int,
    earliest: str,
    latest: str,
    latest_import: str,
    import_count: int,
    account_count: int,
) -> Dict[str, Any]:
    pities = [max(1, _num(item.get("pity", 0))) for item in history if _num(item.get("pity", 0)) > 0]
    return {
        "total_pulls": int(total),
        "high_rarity_count": int(high_count),
        "high_rarity_rate": _pct(high_count, total),
        "high_rarity_rate_value": _rate_value(high_count, total),
        "average_pity": round(sum(pities) / len(pities), 1) if pities else 0,
        "current_pity": int(current_pity),
        "earliest_time": earliest,
        "latest_time": latest,
        "latest_import": latest_import,
        "import_count": int(import_count),
        "account_count": int(account_count),
    }


def _breakdown(pools: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for pool in pools:
        category = str(pool.get("category") or "character")
        row = result.setdefault(category, {
            "total_pulls": 0,
            "high_rarity_count": 0,
            "pool_count": 0,
            "current_pity": 0,
        })
        row["total_pulls"] += int(pool.get("total_pulls", 0) or 0)
        row["high_rarity_count"] += int(pool.get("high_rarity_count", 0) or 0)
        row["pool_count"] += 1
        row["current_pity"] = max(row["current_pity"], int(pool.get("current_pity", 0) or 0))
    for row in result.values():
        row["high_rarity_rate"] = _pct(row["high_rarity_count"], row["total_pulls"])
    return result


# ── 米哈游三款 ──────────────────────────────────────────────────

def _build_hoyo(db, game_code: str, uid: str) -> Dict[str, Any]:
    from .hoyo_analysis import (
        build_high_rarity_history,
        build_overview,
        build_pool_analysis,
    )
    from .hoyo_importer import get_banner_name, get_game_config
    from .luck_analysis import build_hoyo_luck

    records = db.get_gacha_records(game_code, uid)
    latest = db.get_latest_gacha_import(game_code, uid)
    overview_raw = build_overview(records, game_code, latest, len(_account_rows(db, game_code)))
    pools_raw = build_pool_analysis(records, game_code)
    history_raw = build_high_rarity_history(records, game_code, limit=500)
    high_rank = GACHA_GAME_DEFS[game_code]["high_rank"]
    high_label = GACHA_GAME_DEFS[game_code]["high_label"]
    config = get_game_config(game_code)
    pity_groups = dict(config.get("pity_groups") or {})

    group_pity: Dict[str, int] = defaultdict(int)
    pool_types: Dict[str, set] = defaultdict(set)
    # 走真实抽序（解析后的时间 + 数值 record_id）：卡池垫数必须与 hoyo_analysis /
    # luck_analysis 同一口径，否则「池头垫数」与「最近获得」的 X 抽会互相打架。
    for record in sort_records(records):
        gacha_type = str(record.get("gacha_type") or "")
        pool_types[get_banner_name(game_code, gacha_type)].add(gacha_type)
        group = str(pity_groups.get(gacha_type, gacha_type))
        group_pity[group] += _num(record.get("count", 1) or 1)
        if str(record.get("rank_type") or "") == high_rank:
            group_pity[group] = 0

    pools: List[Dict[str, Any]] = []
    for pool_name, data in pools_raw.items():
        types = sorted(pool_types.get(pool_name) or [])
        gacha_type = str(types[0]) if types else ""
        group = str(pity_groups.get(gacha_type, gacha_type))
        history = [
            _history_item(
                item.get("name", ""), item.get("time", ""), item.get("pity", 0),
                pool_name, item.get("item_type", ""), game_code,
            )
            for item in data.get("high_rarity_list", [])
        ]
        history.reverse()
        pools.append(_pool_from_items(
            game_code, pool_name, int(data.get("total", 0)), high_label,
            history, int(group_pity.get(group, 0)),
            data.get("earliest_time", ""), data.get("latest_time", ""),
            _pool_category(game_code, pool_name, data.get("high_rarity_list", [])),
        ))

    recent = [
        _history_item(
            item.get("name", ""), item.get("time", ""), item.get("pity", 0),
            item.get("banner", ""), item.get("item_type", ""), game_code,
        )
        for item in history_raw
    ]
    luck: Dict[str, Any] = {}
    try:
        luck = build_hoyo_luck(records, game_code)
    except Exception as exc:  # noqa: BLE001 - 歪率失败不影响抽卡页
        LOGGER.debug("[GachaHub] HoYo luck 计算失败: %s", exc)

    return _assemble(game_code, uid, overview_raw, pools, recent, latest, luck)


def _assemble(game_code: str, uid: str, overview_raw: Dict[str, Any],
              pools: List[Dict[str, Any]], recent: List[Dict[str, Any]],
              latest: Optional[Dict[str, Any]], luck: Dict[str, Any]) -> Dict[str, Any]:
    total = int(overview_raw.get("total_records", overview_raw.get("total_pulls", 0)) or 0)
    high_count = int(
        overview_raw.get("high_rarity_count",
                         overview_raw.get("six_star_count",
                                          overview_raw.get("five_star_count", 0))) or 0
    )
    history_all = [item for pool in pools for item in pool.get("high_rarity_history", [])]
    current_pity = max((int(p.get("current_pity", 0) or 0) for p in pools), default=0)
    overview = _overview(
        total, high_count, history_all, current_pity,
        str(overview_raw.get("earliest_time") or ""),
        str(overview_raw.get("latest_time") or ""),
        str((latest or {}).get("imported_at") or ""),
        0, 0,
    )
    return {
        "game_code": game_code,
        "label": GACHA_GAME_DEFS[game_code]["label"],
        "high_label": GACHA_GAME_DEFS[game_code]["high_label"],
        "pity_cap": GACHA_GAME_DEFS[game_code]["pity_cap"],
        "uid": uid,
        "overview": overview,
        "pools": pools,
        "recent": recent[:RECENT_LIMIT],
        "top_items": _top_items(history_all),
        "breakdown": _breakdown(pools),
        "luck": luck or {},
    }


# ── 鸣潮 ────────────────────────────────────────────────────────

def _build_wuwa(db, uid: str) -> Dict[str, Any]:
    from .luck_analysis import build_wuwa_luck
    from .wuwa_analysis import (
        build_wuwa_five_star_history,
        build_wuwa_overview,
        build_wuwa_pool_analysis,
        db_to_wuwa_records,
        sort_wuwa_records,
    )

    db_rows = db.get_gacha_records("wuwa", uid)
    records = db_to_wuwa_records(db_rows)
    overview_raw = build_wuwa_overview(records)
    pools_raw = build_wuwa_pool_analysis(records)
    history_raw = build_wuwa_five_star_history(records, limit=500)
    latest = db.get_latest_gacha_import("wuwa", uid)
    high_label = GACHA_GAME_DEFS["wuwa"]["high_label"]

    current: Dict[str, int] = defaultdict(int)
    for record in sort_wuwa_records(records):
        pool = record.pool_display
        current[pool] += record.quantity
        if record.rarity == 5:
            current[pool] = 0

    pools: List[Dict[str, Any]] = []
    for pool_name, data in pools_raw.items():
        history = [
            _history_item(
                item.get("name", ""), item.get("time", ""), item.get("pity", 0),
                pool_name, item.get("type", ""), "wuwa",
            )
            for item in data.get("five_star_list", [])
        ]
        history.reverse()
        pools.append(_pool_from_items(
            "wuwa", pool_name, int(data.get("total", 0)), high_label,
            history, int(current.get(pool_name, 0)),
            data.get("earliest_time", ""), data.get("latest_time", ""),
            _pool_category("wuwa", pool_name, data.get("five_star_list", [])),
        ))
    # 用池内金记录反推均价（build_wuwa_pool_analysis 没直接给 avg）
    for pool in pools:
        pities = [_num(item.get("pity", 0)) for item in pool["high_rarity_history"] if _num(item.get("pity", 0)) > 0]
        pool["average_pity"] = round(sum(pities) / len(pities), 1) if pities else 0

    recent = [
        _history_item(
            item.get("name", ""), item.get("time", ""), item.get("pity", 0),
            item.get("pool", ""), item.get("type", ""), "wuwa",
        )
        for item in history_raw
    ]
    luck: Dict[str, Any] = {}
    try:
        luck = build_wuwa_luck(records)
    except Exception as exc:  # noqa: BLE001
        LOGGER.debug("[GachaHub] 鸣潮 luck 计算失败: %s", exc)

    return _assemble("wuwa", uid, overview_raw, pools, recent, latest, luck)


# ── 终末地 ──────────────────────────────────────────────────────

def _build_endfield(db, uid: str) -> Dict[str, Any]:
    from .endfield_analysis import (
        build_overview,
        build_pool_analysis,
        build_six_star_history,
        db_to_endfield_records,
        endfield_record_sort_key,
    )

    db_rows = db.get_gacha_records("endfield", uid)
    records = db_to_endfield_records(db_rows)
    overview_raw = build_overview(records)
    pools_raw = build_pool_analysis(records)
    history_raw = build_six_star_history(records, limit=500)
    latest = db.get_latest_gacha_import("endfield", uid)
    high_label = GACHA_GAME_DEFS["endfield"]["high_label"]

    current: Dict[str, int] = defaultdict(int)
    pool_items: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    # 抽序按 gachaTs 数值 + seqId 数值（同毫秒十连的 seqId 是数字串，
    # 字符串比较会把 _100 排到 _91 前面，见 endfield_record_sort_key）。
    for record in sorted(records, key=endfield_record_sort_key):
        pool = record.get("pool_display", "")
        pool_items[pool].append(record)
        current[pool] += 1
        if record.get("rarity") == 6:
            current[pool] = 0

    pools: List[Dict[str, Any]] = []
    for pool_name, data in pools_raw.items():
        history = [
            _history_item(
                item.get("name", ""), item.get("time", ""), item.get("pity", 0),
                pool_name, "character" if "角色" in pool_name else "weapon",
                "endfield", is_new=bool(item.get("is_new")),
            )
            for item in data.get("six_star_list", [])
        ]
        history.reverse()
        pools.append(_pool_from_items(
            "endfield", pool_name, int(data.get("total", 0)), high_label,
            history, int(current.get(pool_name, 0)),
            data.get("earliest_time", ""), data.get("latest_time", ""),
            _pool_category("endfield", pool_name, data.get("six_star_list", []), pool_items.get(pool_name)),
        ))
    for pool in pools:
        pities = [_num(item.get("pity", 0)) for item in pool["high_rarity_history"] if _num(item.get("pity", 0)) > 0]
        pool["average_pity"] = round(sum(pities) / len(pities), 1) if pities else 0

    recent = [
        _history_item(
            item.get("name", ""), item.get("time", ""), item.get("pity", 0),
            item.get("pool", ""), "character" if "角色" in item.get("pool", "") else "weapon",
            "endfield", is_new=bool(item.get("is_new")),
        )
        for item in history_raw
    ]
    return _assemble("endfield", uid, overview_raw, pools, recent, latest, {})


# ── 异环 ────────────────────────────────────────────────────────

NTE_POOL_NAMES = {
    "1": "限定棋盘",
    "2": "标准棋盘",
    "3": "弧盘研募",
}

# 异环卡池机制口径（2026-12-06 按官方公告/攻略核对）：
# - 限定棋盘：90 抽必出当期 UP 角色，100% 不歪；
# - 弧盘研募：S 弧盘 60 抽小保底、当期 UP 80 抽大保底，80 抽前出的 S 只有
#   25% 是当期 UP（约 75% 歪）。
# 官方接口只给稀有明细（charid/rareCount/luckyType/timeStamp），不告诉每件
# 是不是 UP，luckyType 也不是歪/中标记，所以这里只把机制写在池卡上，不逐条
# 编造「歪」标签。high_noun 供 QML 把通用「出金」换成实际产物名。
NTE_POOL_MECHANICS: Dict[str, Dict[str, Any]] = {
    "弧盘研募": {
        "high_noun": "S 弧盘",
        "mechanic_tag": "含歪",
        "mechanic_note": (
            "含歪池：S 弧盘 60 抽小保底，当期 UP 80 抽大保底；80 抽前出 S 只有 "
            "25% 是当期 UP（约 75% 歪）。官方明细不带 UP 标记，本页只列 S 弧盘、"
            "不逐条判歪。"
        ),
        "up_pity_cap": 80,
    },
}


def _nte_pool_mechanics(pool_name: str) -> Dict[str, Any]:
    """异环池的机制说明字段（空 dict 表示按通用口径展示）。"""
    return dict(NTE_POOL_MECHANICS.get(str(pool_name or ""), {}))


def _load_nte_snapshot(uid: str) -> Dict[str, Any]:
    """读塔吉多官方抽卡快照（nte_fetch 落盘），缺失/损坏返回空 dict。

    快照只是记录口径之上的官方聚合增强，读不到不影响主流程。
    """
    if not uid:
        return {}
    try:
        from .nte_fetch import load_snapshot

        return load_snapshot(uid) or {}
    except Exception as exc:  # noqa: BLE001 - 快照是增强数据，失败降级为纯记录口径
        LOGGER.debug("[异环抽卡] 快照加载失败: %s", exc)
        return {}


def _merge_nte_snapshot(pools: List[Dict[str, Any]], snapshot: Dict[str, Any]) -> None:
    """把官方聚合（快照）叠加到记录口径池数据上（就地修改，只增不减）。

    官方接口给的是聚合 + 稀有明细，不是逐抽流水：
    - 总抽数/出金数取记录口径与官方 drawCount/rareCount 的较大值；
    - 记录口径无出货历史时平均出货用官方 average；
    - pity_cap 用官方 m（实测弧盘 60，记录口径猜的 80 不准）；
    - 当前垫数：官方明细比记录新（或该池无记录）时用 drawCount-明细垫数和
      估算——滚动窗口（约 180 天）下明细之和可能小于 drawCount，此时是上界，
      打 current_pity_estimated 标（QML 显示 ≈）；窗口完整（和==drawCount）
      则估算值是精确的，不打标。
    """
    by_name = {str(p.get("pool_name") or ""): p for p in pools}
    for spool in snapshot.get("pools") or []:
        if not isinstance(spool, dict):
            continue
        name = str(spool.get("pool_name") or "")
        if not name:
            continue
        draw_count = _num(spool.get("drawCount"))
        rare_count = _num(spool.get("rareCount"))
        draw_sum = _num(spool.get("draw_sum"))
        est = max(0, draw_count - draw_sum) if draw_count else 0
        exact_est = draw_count > 0 and draw_sum == draw_count
        pool = by_name.get(name)
        if pool is None:
            # 官方有数、记录口径无该池（纯在线用户/新池）：造只有官方聚合的池
            cap = _num(spool.get("pity_cap")) or _pity_cap("nte", name)
            pools.append({
                "pool_name": name,
                "category": _pool_category("nte", name, [], []),
                "total_pulls": draw_count,
                "high_rarity_count": rare_count,
                "high_rarity_rate": _pct(rare_count, draw_count),
                "average_pity": _fnum(spool.get("average")),
                "current_pity": est,
                "pity_cap": cap,
                "high_label": GACHA_GAME_DEFS["nte"]["high_label"],
                "earliest_time": "",
                "latest_time": str(spool.get("latest_time") or ""),
                "high_rarity_history": [],
                "official": True,
                "current_pity_estimated": not exact_est,
            })
            by_name[name] = pools[-1]
            continue
        if draw_count > _num(pool.get("total_pulls")):
            pool["total_pulls"] = draw_count
            pool["official"] = True
        if rare_count > _num(pool.get("high_rarity_count")):
            pool["high_rarity_count"] = rare_count
            pool["official"] = True
        pool["high_rarity_rate"] = _pct(
            _num(pool.get("high_rarity_count")), _num(pool.get("total_pulls")))
        if _fnum(pool.get("average_pity")) == 0 and _fnum(spool.get("average")) > 0:
            pool["average_pity"] = _fnum(spool.get("average"))
        if _num(spool.get("pity_cap")) > 0:
            pool["pity_cap"] = _num(spool.get("pity_cap"))
        if str(spool.get("latest_time") or "") > str(pool.get("latest_time") or ""):
            pool["current_pity"] = est
            pool["current_pity_estimated"] = not exact_est


def _nte_raw_rare_pity(row: Dict[str, Any]) -> int:
    """塔吉多在线明细行的官方垫数（raw_json.rareCount=距上次出货抽数）。

    DB 只存稀有出货不存逐抽流水，流水序位推不出真实垫数；导出器 JSON
    导入的行 raw_json 无 rareCount（返回 0，调用方回退流水序位）。
    """
    raw = row.get("raw_json")
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001 - 坏 JSON 当无官方垫数
            raw = None
    if isinstance(raw, dict):
        return _num(raw.get("rareCount"))
    return 0


def _build_nte(db, uid: str) -> Dict[str, Any]:
    rows = db.get_gacha_records("nte", uid)
    latest = db.get_latest_gacha_import("nte", uid)
    high_rank = GACHA_GAME_DEFS["nte"]["high_rank"]
    high_label = GACHA_GAME_DEFS["nte"]["high_label"]
    records: List[Dict[str, Any]] = []
    for row in rows:
        pool_name = str(row.get("gacha_type") or "")
        pool_name = NTE_POOL_NAMES.get(pool_name, pool_name or "限定棋盘")
        item_type = str(row.get("item_type") or "")
        if not item_type:
            item_type = "weapon" if pool_name == "弧盘研募" else "character"
        records.append({
            "time": _sort_time(row.get("time")),
            "name": str(row.get("name") or ""),
            "item_id": str(row.get("item_id") or ""),
            "item_type": item_type,
            "rarity": _num(row.get("rank_type")),
            "count": _num(row.get("count", 1) or 1),
            "record_id": str(row.get("record_id") or ""),
            "pool_name": pool_name,
            "rare_pity": _nte_raw_rare_pity(row),
        })
    # 解析时间 + 复合 record_id 自然序（同一秒多件按数值序位）；旧写法比原串，
    # 高潮记录之外的批内顺序也会错。
    records = sort_records(records)

    current: Dict[str, int] = defaultdict(int)
    pool_items: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    history_by_pool: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for record in records:
        pool = record["pool_name"]
        pool_items[pool].append(record)
        current[pool] += record["count"]
        if record["rarity"] == int(high_rank):
            history_by_pool[pool].append(_history_item(
                record["name"], record["time"],
                record["rare_pity"] or current[pool], pool,
                record["item_type"], "nte", item_id=record["item_id"],
            ))
            current[pool] = 0

    pools: List[Dict[str, Any]] = []
    for pool_name, items in pool_items.items():
        history = list(reversed(history_by_pool.get(pool_name, [])))
        pools.append(_pool_from_items(
            "nte", pool_name, sum(item["count"] for item in items), high_label,
            history, int(current.get(pool_name, 0)),
            items[0]["time"] if items else "", items[-1]["time"] if items else "",
            _pool_category("nte", pool_name, history, items),
        ))
    pools.sort(key=lambda p: p["total_pulls"], reverse=True)
    recent = [item for pool in pools for item in pool["high_rarity_history"]]
    recent.sort(key=lambda item: item.get("time", ""), reverse=True)
    overview_raw = {
        "total_records": sum(item["count"] for item in records),
        "high_rarity_count": sum(len(v) for v in history_by_pool.values()),
        "earliest_time": records[0]["time"] if records else "",
        "latest_time": records[-1]["time"] if records else "",
    }
    # 官方聚合快照叠加（在线同步落盘的官方口径，只增不减；缺失时纯记录口径）
    snapshot = _load_nte_snapshot(uid)
    if snapshot:
        _merge_nte_snapshot(pools, snapshot)
        overview_raw["total_records"] = sum(_num(p["total_pulls"]) for p in pools)
        overview_raw["high_rarity_count"] = sum(_num(p["high_rarity_count"]) for p in pools)
    # 机制口径在快照合并后再盖一次：官方快照可能造出新池，不能只给记录口径的池打标。
    for pool in pools:
        pool.update(_nte_pool_mechanics(pool.get("pool_name", "")))
    payload = _assemble("nte", uid, overview_raw, pools, recent, latest, {})
    if snapshot:
        payload["official"] = {
            "fetched_at": str(snapshot.get("fetched_at") or ""),
            "rolename": str(snapshot.get("rolename") or ""),
            "pools": [
                {
                    "pool_name": str(p.get("pool_name") or ""),
                    "draw_count": _num(p.get("drawCount")),
                    "rare_count": _num(p.get("rareCount")),
                    "average": _fnum(p.get("average")),
                    "pity_cap": _num(p.get("pity_cap")),
                    # 官方框也按池产物名显示（弧盘研募是「S 弧盘」而不是「出金」）
                    "high_noun": _nte_pool_mechanics(str(p.get("pool_name") or "")).get("high_noun", ""),
                    "player_over": str(p.get("playerOver") or ""),
                    "latest_time": str(p.get("latest_time") or ""),
                }
                for p in (snapshot.get("pools") or []) if isinstance(p, dict)
            ],
        }
    return payload


# ── 蓝色星原 ────────────────────────────────────────────────────

def _build_azur_promilia(db, uid: str) -> Dict[str, Any]:
    """蓝色星原：旅谣 抽卡页装配（数据源为 OCR 读屏 / 悠悠导入入库的行）。

    与其它游戏的口径差异：
    - 记录里 ``gacha_type`` 存的是**池显示名**、``uigf_gacha_type`` 存池号，
      两者都不是稳定主键。**池聚合按池号**（``uigf_gacha_type``）：映射表
      更新后旧行的显示名会变（限定池换期改名），按名聚合会把同一池拆成
      两段、垫数从 0 重算。显示名取「最近一次导入」那行的值。
    - 垫数同样按池号累计；灵子（专武位）池与角色池各自独立（两套保底互不
      影响）。
    - 池分类由映射表的大类决定，不按产物反推——角色池也会出灵子。
    """
    rows = db.get_gacha_records("azur_promilia", uid)
    latest = db.get_latest_gacha_import("azur_promilia", uid)
    high_rank = str(GACHA_GAME_DEFS["azur_promilia"]["high_rank"])
    high_label = GACHA_GAME_DEFS["azur_promilia"]["high_label"]

    records: List[Dict[str, Any]] = []
    display_name: Dict[str, str] = {}
    display_rank: Dict[str, tuple] = {}
    for row in rows:
        item_type = str(row.get("item_type") or "")
        pool_id = str(row.get("uigf_gacha_type") or "")
        pool_name = str(row.get("gacha_type") or "") or _azur_pool_name(pool_id)
        pool_key = pool_id or pool_name
        records.append({
            "time": _sort_time(row.get("time")),
            "name": str(row.get("name") or ""),
            "item_id": str(row.get("item_id") or ""),
            "item_type": item_type,
            "rarity": _num(row.get("rank_type")),
            "count": max(1, _num(row.get("count", 1) or 1)),
            "record_id": str(row.get("record_id") or ""),
            "pool_name": pool_name,
            "pool_key": pool_key,
        })
        # 同一池号可能因为映射表更新而留下多个显示名（限定池换期改名）。
        # 取「最近一次导入/写入」那行的名字：row id 单调递增且 upsert 会
        # 原地更新 import_id，比按时间挑名字更贴近当前映射结果。
        rank = (_num(row.get("import_id")), _num(row.get("id")))
        if pool_name and rank >= display_rank.get(pool_key, (0, 0)):
            display_name[pool_key] = pool_name
            display_rank[pool_key] = rank
    # 解析时间 + record_id 自然序：蓝原十连 record_id 尾号 1..10 按原串排会
    # 变成 1,10,2,...,9，批内抽序与垫数错位（2026-12-19 审计）。
    records = sort_records(records)

    current: Dict[str, int] = defaultdict(int)
    pool_items: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    history_by_pool: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for record in records:
        key = record["pool_key"]
        pool_items[key].append(record)
        # 计数走数量字段：十连在部分回包里是一条 count=10 的记录
        current[key] += record["count"]
        if record["rarity"] == int(high_rank):
            history_by_pool[key].append(_history_item(
                record["name"], record["time"], current[key],
                display_name.get(key) or record["pool_name"], record["item_type"],
                "azur_promilia", item_id=record["item_id"],
            ))
            current[key] = 0

    pools: List[Dict[str, Any]] = []
    for key, items in pool_items.items():
        name = display_name.get(key) or key
        history = list(reversed(history_by_pool.get(key, [])))
        pools.append(_pool_from_items(
            "azur_promilia", name, sum(item["count"] for item in items), high_label,
            history, int(current.get(key, 0)),
            items[0]["time"] if items else "", items[-1]["time"] if items else "",
            _azur_pool_category(key, name),
        ))
    pools.sort(key=lambda p: p["total_pulls"], reverse=True)
    recent = [item for pool in pools for item in pool["high_rarity_history"]]
    recent.sort(key=lambda item: item.get("time", ""), reverse=True)
    overview_raw = {
        "total_records": sum(item["count"] for item in records),
        "high_rarity_count": sum(len(value) for value in history_by_pool.values()),
        "earliest_time": records[0]["time"] if records else "",
        "latest_time": records[-1]["time"] if records else "",
    }
    payload = _assemble(
        "azur_promilia", uid, overview_raw, pools, recent, latest, {},
    )
    payload["mode"] = "raw" if records else "empty"
    # OCR/悠悠导入没有「官方聚合快照」，页面用 overview 就够；这里只补一个来源
    # 说明，供 UI 解释「数据是本地采集、不是官方导出」。
    payload["source_note"] = (
        "记录来自本地 OCR 读屏采集或悠悠 data.json 导入；未采集到的历史不会自动补全。"
    )
    return payload


def _azur_pool_name(pool_id: Any) -> str:
    """池号 → 映射表里的池显示名（映射缺失时退化成「卡池 #id」）。

    刻意**不走** ``azur_promilia_sync.resolve_pool``：那个函数在映射缺失时
    每条都打 WARNING（它是入库层的告警，合理），而这里是展示层，一屏几十条
    记录会把日志刷满。所以直接读映射表，缺失静默降级。
    """
    key = str(pool_id or "")
    if not key:
        return ""
    try:
        from .azur_promilia_sync import UNKNOWN_POOL_LABEL, load_mapping

        pool = (load_mapping().get("pools") or {}).get(key)
        if isinstance(pool, dict) and pool.get("name"):
            return str(pool["name"])
        return UNKNOWN_POOL_LABEL.format(pool_id=key)
    except Exception:  # noqa: BLE001 - 映射表缺失时池名留空由调用方兜底
        return ""


# 映射表的 category → 页面分类。**池类型必须由池自己的大类决定**，
# 不能按"池里出过灵子"反推：角色池同样会出灵子（专武位），
# 一旦按产物判，限定角色池会因为一件灵子被整体标成武器池（实测过）。
_AZUR_CATEGORY_KIND = {
    "1": "character",   # 弦定观测：限定角色
    "2": "weapon",      # 羁点观测：限定灵子
    "8": "standard",    # 新手观测
    "9": "standard",    # 角色常驻
    "10": "weapon",     # 灵子常驻
}


def _azur_pool_category(pool_id: str, pool_name: str = "") -> str:
    """蓝色星原卡池分类：先查映射表大类，查不到才按池名兜底。"""
    key = str(pool_id or "")
    if key:
        try:
            from .azur_promilia_sync import load_mapping

            pool = (load_mapping().get("pools") or {}).get(key)
            if isinstance(pool, dict):
                kind = _AZUR_CATEGORY_KIND.get(str(pool.get("category") or ""))
                if kind:
                    return kind
        except Exception as exc:  # noqa: BLE001 - 映射表问题不该让抽卡页报错
            # 回退按池名猜是兜底可以，但映射表坏了要留痕，否则整池静默归类错了都不知道
            safe_debug(
                LOGGER,
                "[抽卡] 蓝原池分类映射读取失败，按池名兜底（pool_id=%s）: %s",
                key, exc,
            )
    # 兜底：灵子池的显示名里带「灵子」（新池未及更新映射时的最后一道判断）
    if "灵子" in str(pool_name or ""):
        return "weapon"
    return "character"


# ── 无限暖暖 ────────────────────────────────────────────────────

def _build_nikki(db, uid: str) -> Dict[str, Any]:
    from .nikki_resonance_analysis import (
        build_pearpal_pool_summary,
        build_pool_summary as build_raw_pool_summary,
        db_to_nikki_document,
        nikki_record_sort_key,
    )
    from .nikki_resonance_fetch import GACHA_POOLS

    db_rows = db.get_gacha_records("nikki", uid)
    latest = db.get_latest_gacha_import("nikki", uid)
    document = db_to_nikki_document(db_rows)
    records_by_pool = document.get("records_by_pool", {})
    pearpal_by_pool = document.get("pearpal_by_pool", {})
    high_label = GACHA_GAME_DEFS["nikki"]["high_label"]

    pools: List[Dict[str, Any]] = []
    recent: List[Dict[str, Any]] = []
    five_star_total = 0
    estimated_total_sum = 0
    total_records_sum = 0
    earliest_overall = ""
    latest_overall = ""

    # raw 路径用 (db_row, raw_json) 对；pearpal 摘要行的 raw_json 同样带
    # pool_id，必须排除，否则会混进真实逐抽行污染序位推算。
    raw_rows_by_pool: Dict[str, List[Tuple[Dict[str, Any], Dict[str, Any]]]] = defaultdict(list)
    for row in db_rows:
        try:
            raw = json.loads(row.get("raw_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        if "draw_index" in raw or "pool_cnt" in raw or "card_pool_id" in raw:
            continue
        pool_id = str(raw.get("pool_id") or "")
        if pool_id in GACHA_POOLS:
            raw_rows_by_pool[pool_id].append((row, raw))

    # 每池选源：tlog 逐抽行带时间且间隔精确（接口行序为严格倒序，反转后即
    # 真实抽序，见 _normalize_pool_rows）；pearpal 的
    # pool_cnt 是全生命周期序位，覆盖面比 tlog 留存窗口广——老池逐抽记录被
    # tlog 服务端清掉、常驻池被窗口截尾时，只有 pearpal 有完整数据。覆盖面
    # 打平或 tlog 更广时优先 tlog。
    for pool_id, pool_name in GACHA_POOLS.items():
        raw_rows = records_by_pool.get(pool_id) or []
        pp_rows = pearpal_by_pool.get(pool_id) or []
        pp_total = max((int(item.get("pool_cnt", 0)) + 1 for item in pp_rows), default=0)
        if raw_rows and len(raw_rows) >= pp_total:
            # raw 模式的 5★ 历史与保底：逐抽记录带时间但无星级，按 DB rank_type
            # （导入时由 nuan5 banners UP 套装映射回填，见
            # nikki_item_catalog.resolve_item_rarity）逐池按时间序还原第 N 抽与
            # 保底间隔，对齐 pearpal 模式的出货历史能力。
            # 第几抽口径：legacy 摘要行自带真实池内序位（legacy_pool_cnt+1，
            # pearpal「pool_cnt+1=第几抽」同口径），真实逐抽行在 legacy 之上顺延；
            # 估算总抽数取池内最大序位（legacy 池 = pearpal「最后事件位置≈总抽数」
            # 同口径），出金率分母用估算总抽数、不再被「摘要只有 4/5★ 事件」抬高。
            summary = build_raw_pool_summary(pool_id, raw_rows)
            ordered = sorted(
                raw_rows_by_pool.get(pool_id, []),
                key=lambda pair: nikki_record_sort_key(pair[0]),
            )
            legacy_total = 0
            for _row, raw in ordered:
                if raw.get("legacy"):
                    legacy_total = max(legacy_total, int(raw.get("legacy_pool_cnt") or 0) + 1)
            real_rank = 0
            draw_indices: Dict[str, int] = {}
            for row, raw in ordered:
                if raw.get("legacy"):
                    index = int(raw.get("legacy_pool_cnt") or 0) + 1
                else:
                    real_rank += 1
                    index = legacy_total + real_rank
                draw_indices[str(row.get("record_id") or "")] = index
            estimated_total = max(draw_indices.values()) if draw_indices else 0
            estimated_total_sum += estimated_total
            total_records_sum += _num(summary.get("total_records", 0))
            history: List[Dict[str, Any]] = []
            last_five_index = 0
            for row, _raw in ordered:
                if str(row.get("rank_type") or "") != "5":
                    continue
                index = draw_indices.get(str(row.get("record_id") or ""), 0)
                gap = index - last_five_index
                last_five_index = index
                five_star_total += 1
                name = str(row.get("name") or f"ID {row.get('item_id', '')}")
                history_item = _history_item(
                    name, str(row.get("time") or ""), gap, pool_name,
                    "outfit", "nikki", item_id=str(row.get("item_id", "")),
                )
                history_item["draw_index"] = index
                history_item["time_label"] = f"第 {index} 抽"
                history.append(history_item)
            pools.append(_pool_from_items(
                "nikki", pool_name, estimated_total, high_label,
                history, max(estimated_total - last_five_index, 0),
                summary.get("earliest_time", ""), summary.get("latest_time", ""), "outfit",
            ))
            pools[-1]["pity_cap"] = GACHA_GAME_DEFS["nikki"]["pity_cap"]
            recent.extend(history)
            if summary.get("earliest_time") and (
                not earliest_overall or str(summary["earliest_time"]) < earliest_overall
            ):
                earliest_overall = str(summary["earliest_time"])
            if summary.get("latest_time") and (
                not latest_overall or str(summary["latest_time"]) > latest_overall
            ):
                latest_overall = str(summary["latest_time"])
        elif pp_rows:
            summary = build_pearpal_pool_summary(pool_id, pp_rows)
            history = []
            for item in summary.get("five_star_history", []):
                name = (
                    item.get("display_name_with_type")
                    or item.get("display_name")
                    or item.get("item_name")
                    or ("ID " + str(item.get("item_id", "")))
                )
                row = _history_item(
                    name, "", item.get("five_gap", 0), pool_name,
                    "outfit", "nikki", item_id=str(item.get("item_id", "")),
                    time_label=f"第 {item.get('draw_index', 0)} 抽",
                )
                row["draw_index"] = _num(item.get("draw_index", 0))
                history.append(row)
            pools.append(_pool_from_items(
                "nikki", pool_name, int(summary.get("estimated_total_pulls", 0)), high_label,
                history, int(summary.get("current_five_pity", 0)),
                "", "", "outfit",
            ))
            # pearpal 摘要给的是逐事件平均间隔（40/3=13.333333333333334），不取整
            # 会被 QML 原样渲染成 17.90909090909091——统一按 1 位小数落值。
            pools[-1]["average_pity"] = round(float(summary.get("average_five_gap") or 0), 1)
            pools[-1]["pity_cap"] = GACHA_GAME_DEFS["nikki"]["pity_cap"]
            recent.extend(history)
            estimated_total_sum += _num(summary.get("estimated_total_pulls", 0))
            five_star_total += _num(summary.get("five_count", 0))
            total_records_sum += _num(summary.get("event_count", 0))

    if recent:
        # 无时间戳的 pearpal 摘要行时间解析成 datetime.min，倒序后自然垫底。
        recent.sort(
            key=lambda item: (parse_record_time(item.get("time")), _num(item.get("draw_index", 0))),
            reverse=True,
        )
    overview_raw = {
        "total_records": total_records_sum,
        "total_pulls": estimated_total_sum,
        "five_count": five_star_total,
        "earliest_time": earliest_overall,
        "latest_time": latest_overall,
    }

    payload = _assemble("nikki", uid, {
        "total_records": overview_raw.get("total_pulls", overview_raw.get("total_records", 0)),
        "high_rarity_count": overview_raw.get("five_count", 0),
        "earliest_time": overview_raw.get("earliest_time", ""),
        "latest_time": overview_raw.get("latest_time", ""),
    }, pools, recent, latest, {})
    # 每池选源后整体可能是混合模式：有 pearpal 池（无时间范围）时标 mixed
    if not pools:
        payload["mode"] = "empty"
    elif all(str(pool.get("latest_time") or "") for pool in pools):
        payload["mode"] = "raw"
    else:
        payload["mode"] = "mixed"
    return payload


# ── 出金记录（卡池/最近获得点开后的明细）────────────────────────

RECORD_LIST_LIMIT = 5000

_RANK_TEXT: Dict[str, Dict[str, str]] = {
    "hk4e": {"4": "4★", "3": "3★"},
    "hkrpg": {"4": "4★", "3": "3★"},
    "nap": {"3": "A级", "2": "B级"},
    "wuwa": {"4": "四星", "3": "三星"},
    "endfield": {"5": "五星", "4": "四星"},
    "nikki": {"4": "4★", "3": "3★"},
    "nte": {"4": "4★", "3": "3★"},
}


def _rank_text(game_code: str, rank: str) -> str:
    high_rank = str(GACHA_GAME_DEFS.get(game_code, {}).get("high_rank") or "")
    if rank and rank == high_rank:
        return str(GACHA_GAME_DEFS[game_code]["high_label"])
    return _RANK_TEXT.get(game_code, {}).get(rank, f"{rank}★" if rank else "")


def _draw_row(
    name: str,
    time: str,
    pool_name: str,
    item_type: str,
    game_code: str,
    rank: str = "",
    item_id: str = "",
    pity: int = 0,
    draw_index: int = 0,
    is_new: bool = False,
    time_label: str = "",
    banner_name: str = "",
) -> Dict[str, Any]:
    rank_str = str(rank or "")
    return {
        "name": str(name or ""),
        "time": _sort_time(time),
        "time_label": time_label,
        "pool_name": str(pool_name or ""),
        # 真实卡池名（终末地 raw_json 的 pool_name，如「晨星于此闪耀」）；
        # 终末地歪/中要靠它查档期表，其他游戏留空
        "banner_name": str(banner_name or ""),
        "category": _category_from_text(pool_name, item_type, game_code),
        "item_type": str(item_type or ""),
        "item_id": str(item_id or ""),
        "rank": rank_str,
        "rank_label": _rank_text(game_code, rank_str),
        "is_high": bool(rank_str) and rank_str == str(GACHA_GAME_DEFS[game_code]["high_rank"]),
        "pity": int(pity or 0),
        "draw_index": int(draw_index or 0),
        "is_new": bool(is_new),
        # 逐条标签：由 luck_analysis.mark_record_tags 装配（歪/中 · 欧非 · 双黄）
        "up_state": "",
        "luck_tag": "",
        "twin": False,
        "icon_url": "",
        "icon_path": "",
    }


def _records_hoyo(db, game_code: str, uid: str):
    from .hoyo_analysis import _pity_group_code, get_high_rarity_rank
    from .hoyo_importer import get_banner_name

    # 解析时间 + record_id 统一抽序（2026-12-18 口径）；旧原串排序在 ISO/朴素
    # 时间混存时会把同一天的记录排反，明细垫数跟着错。
    records = sort_records(db.get_gacha_records(game_code, uid))
    high_rank = get_high_rarity_rank(game_code)
    pity: Dict[str, int] = defaultdict(int)
    draw_index: Dict[str, int] = defaultdict(int)
    rows: List[Dict[str, Any]] = []
    pools: List[str] = []
    for record in records:
        gacha_type = str(record.get("gacha_type") or "")
        pool = get_banner_name(game_code, gacha_type)
        group = _pity_group_code(game_code, gacha_type)
        count = max(1, _num(record.get("count", 1) or 1))
        pity[group] += count
        draw_index[pool] += count
        rank = str(record.get("rank_type") or "")
        rows.append(_draw_row(
            record.get("name", ""), record.get("time", ""), pool,
            record.get("item_type", ""), game_code, rank=rank,
            item_id=str(record.get("item_id") or ""),
            pity=pity[group], draw_index=draw_index[pool],
        ))
        if rank == high_rank:
            pity[group] = 0
        if pool not in pools:
            pools.append(pool)
    return rows, pools, False


def _records_wuwa(db, uid: str):
    from .wuwa_analysis import db_to_wuwa_records, sort_wuwa_records

    # 曾按 (时间, 名字) 排序：同秒十连里中文名会把抽序打乱（鉴心/心被算成
    # 2 抽，主页面 11 抽）。这里与主页面共用同一 canonical 抽序。
    records = sort_wuwa_records(db_to_wuwa_records(db.get_gacha_records("wuwa", uid)))
    high_rank = str(GACHA_GAME_DEFS["wuwa"]["high_rank"])
    pity: Dict[str, int] = defaultdict(int)
    draw_index: Dict[str, int] = defaultdict(int)
    rows: List[Dict[str, Any]] = []
    pools: List[str] = []
    for record in records:
        pool = str(record.pool_display or record.pool_name or "未知卡池")
        quantity = max(1, int(record.quantity or 1))
        pity[pool] += quantity
        draw_index[pool] += quantity
        rank = str(record.rarity)
        rows.append(_draw_row(
            record.name, record.time_str, pool, record.item_type, "wuwa",
            rank=rank, item_id=record.resource_id,
            pity=pity[pool], draw_index=draw_index[pool],
        ))
        if rank == high_rank:
            pity[pool] = 0
        if pool not in pools:
            pools.append(pool)
    return rows, pools, False


def _records_endfield(db, uid: str):
    from .endfield_analysis import db_to_endfield_records

    records = db_to_endfield_records(db.get_gacha_records("endfield", uid))
    high_rank = str(GACHA_GAME_DEFS["endfield"]["high_rank"])
    pity: Dict[str, int] = defaultdict(int)
    draw_index: Dict[str, int] = defaultdict(int)
    rows: List[Dict[str, Any]] = []
    pools: List[str] = []
    for record in records:
        pool = str(record.get("pool_display") or record.get("pool_name") or "未知卡池")
        category = str(record.get("category") or ("character" if "角色" in pool else "weapon"))
        pity[pool] += 1
        draw_index[pool] += 1
        rank = str(record.get("rarity") or "")
        rows.append(_draw_row(
            record.get("name", ""), record.get("gacha_time") or record.get("gacha_ts", ""),
            pool, category, "endfield", rank=rank,
            pity=pity[pool], draw_index=draw_index[pool],
            is_new=bool(record.get("is_new")),
            banner_name=str(record.get("pool_name") or ""),
        ))
        if rank == high_rank:
            pity[pool] = 0
        if pool not in pools:
            pools.append(pool)
    return rows, pools, False


def _records_nte(db, uid: str):
    high_rank = str(GACHA_GAME_DEFS["nte"]["high_rank"])
    pity: Dict[str, int] = defaultdict(int)
    draw_index: Dict[str, int] = defaultdict(int)
    rows: List[Dict[str, Any]] = []
    pools: List[str] = []
    records = sort_records(db.get_gacha_records("nte", uid))
    for record in records:
        raw_pool = str(record.get("gacha_type") or "")
        pool = NTE_POOL_NAMES.get(raw_pool, raw_pool or "限定棋盘")
        item_type = str(record.get("item_type") or "")
        if not item_type:
            item_type = "weapon" if pool == "弧盘研募" else "character"
        count = max(1, _num(record.get("count", 1) or 1))
        pity[pool] += count
        draw_index[pool] += count
        rank = str(record.get("rank_type") or "")
        # 塔吉多在线行只存稀有明细，流水序位推不出真实垫数：官方 rareCount 优先
        # （与 _build_nte 同口径），导出器全量行/缺 raw_json 时回退流水序位。
        rare_pity = _nte_raw_rare_pity(record)
        shown_pity = rare_pity if (rank == high_rank and rare_pity > 0) else pity[pool]
        rows.append(_draw_row(
            record.get("name", ""), record.get("time", ""), pool, item_type, "nte",
            rank=rank, item_id=str(record.get("item_id") or ""),
            pity=shown_pity, draw_index=draw_index[pool],
        ))
        if rank == high_rank:
            pity[pool] = 0
        if pool not in pools:
            pools.append(pool)
    return rows, pools, False


def _records_nikki(db, uid: str):
    from .nikki_resonance_analysis import (
        build_pearpal_pool_summary,
        db_to_nikki_document,
        nikki_record_sort_key,
    )
    from .nikki_resonance_fetch import GACHA_POOLS

    db_rows = db.get_gacha_records("nikki", uid)
    document = db_to_nikki_document(db_rows)
    records_by_pool = document.get("records_by_pool") or {}
    pearpal_by_pool = document.get("pearpal_by_pool") or {}

    if any(records_by_pool.values()) or any(pearpal_by_pool.values()):
        rows: List[Dict[str, Any]] = []
        pools: List[str] = []
        used_pearpal = False
        for pool_id, pool_name in GACHA_POOLS.items():
            # 每池选源，与 _build_nikki 同口径：tlog 覆盖面够（或更广）用逐抽
            # 行；pearpal 覆盖更广（老池/截尾池）才用摘要事件。
            pool_rows = sorted(
                (
                    row for row in db_rows
                    if _nikki_raw_pool_id(row) == pool_id
                ),
                key=nikki_record_sort_key,
            )
            pp_rows = pearpal_by_pool.get(pool_id) or []
            pp_total = max((int(item.get("pool_cnt", 0)) + 1 for item in pp_rows), default=0)
            if pool_rows and len(pool_rows) >= pp_total:
                pity = 0
                for ordinal, row in enumerate(pool_rows, start=1):
                    pity += 1
                    rank = str(row.get("rank_type") or "")
                    rows.append(_draw_row(
                        row.get("name") or f"ID {row.get('item_id', '')}",
                        row.get("time", ""), pool_name, "outfit", "nikki",
                        rank=rank, item_id=str(row.get("item_id") or ""),
                        pity=pity, draw_index=ordinal,
                    ))
                    if rank == "5":
                        pity = 0
            elif pp_rows:
                summary = build_pearpal_pool_summary(pool_id, pp_rows)
                for item in summary.get("five_star_history", []):
                    name = (
                        item.get("display_name_with_type")
                        or item.get("display_name")
                        or item.get("item_name")
                        or ("ID " + str(item.get("item_id", "")))
                    )
                    draw_index = _num(item.get("draw_index", 0))
                    rows.append(_draw_row(
                        name, "", pool_name, "outfit", "nikki", rank="5",
                        item_id=str(item.get("item_id") or ""),
                        pity=_num(item.get("five_gap", 0)), draw_index=draw_index,
                        time_label=f"第 {draw_index} 抽",
                    ))
                used_pearpal = True
            else:
                continue
            pools.append(pool_name)
        # build_high_rarity_records 末尾统一 reverse() 成「新→旧」。这里按
        # 升序排：有时间的按解析时间；无时间戳的 pearpal 摘要行放最前，
        # reverse 后才会落到列表最后（原先用 "9999" 垫底，反转后反而顶到
        # 最前面，165 条老池摘要排在 60 条带时间的新记录之上）。无时间的
        # 行没有跨池可比性：按池序分组、池内按 draw_index 升序，反转后就是
        # 池序正序 + 池内最新在前。
        pool_order = {str(name): idx for idx, name in enumerate(GACHA_POOLS.values())}

        def _nikki_row_order(row: Dict[str, Any]) -> Tuple[int, int, Any, int]:
            time_text = str(row.get("time") or "")
            draw = _num(row.get("draw_index", 0))
            if time_text:
                return (1, 0, parse_record_time(time_text), draw)
            return (0, -pool_order.get(str(row.get("pool_name") or ""), 0), datetime.min, draw)

        rows.sort(key=_nikki_row_order)
        return rows, pools, used_pearpal

    return [], [], False


def _nikki_raw_pool_id(row: Dict[str, Any]) -> str:
    try:
        raw = json.loads(row.get("raw_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        return ""
    if "draw_index" in raw or "pool_cnt" in raw or "card_pool_id" in raw:
        return ""
    return str(raw.get("pool_id") or "")


def _records_azur_promilia(db, uid: str):
    """蓝色星原出金明细：按池号归并、垫数按池号累计（口径见 _build_azur_promilia）。"""
    high_rank = str(GACHA_GAME_DEFS["azur_promilia"]["high_rank"])
    records = sort_records(db.get_gacha_records("azur_promilia", uid))
    pity: Dict[str, int] = defaultdict(int)
    draw_index: Dict[str, int] = defaultdict(int)
    rows: List[Dict[str, Any]] = []
    pools: List[str] = []
    for record in records:
        pool_id = str(record.get("uigf_gacha_type") or "")
        pool = str(record.get("gacha_type") or "") or _azur_pool_name(pool_id)
        pool_key = pool_id or pool
        item_type = str(record.get("item_type") or "")
        count = max(1, _num(record.get("count", 1) or 1))
        pity[pool_key] += count
        draw_index[pool_key] += count
        rank = str(record.get("rank_type") or "")
        rows.append(_draw_row(
            record.get("name", ""), record.get("time", ""), pool, item_type,
            "azur_promilia", rank=rank,
            item_id=str(record.get("item_id") or ""),
            pity=pity[pool_key], draw_index=draw_index[pool_key],
        ))
        if rank == high_rank:
            pity[pool_key] = 0
        if pool not in pools:
            pools.append(pool)
    return rows, pools, False


def build_high_rarity_records(
    db,
    game_code: str,
    uid: str,
    pool_name: str = "",
    catalog: Any = None,
) -> Dict[str, Any]:
    """出金明细：某游戏某 UID 的最高星记录（可按卡池过滤），时间倒序。

    只列最高星产物，低星抽卡不进明细（抽卡记录页只关心出金）。
    无限暖暖 Pearpal 摘要模式只有五星出货历史，返回 partial=True 并附说明。
    """
    game_code = game_code if game_code in GACHA_GAME_DEFS else "hk4e"
    uid = str(uid or "")
    payload: Dict[str, Any] = {
        "game_code": game_code,
        "uid": uid,
        "label": GACHA_GAME_DEFS[game_code]["label"],
        "high_label": GACHA_GAME_DEFS[game_code]["high_label"],
        "pool_name": str(pool_name or ""),
        "pool_names": [],
        "records": [],
        "pool_stats": {},
        "total": 0,
        "truncated": False,
        "partial": False,
        "note": "",
    }
    if not uid:
        payload["note"] = "暂无账号记录，请先在页面导入抽卡数据。"
        return payload
    try:
        if game_code in ("hk4e", "hkrpg", "nap"):
            rows, pools, partial = _records_hoyo(db, game_code, uid)
        elif game_code == "wuwa":
            rows, pools, partial = _records_wuwa(db, uid)
        elif game_code == "endfield":
            rows, pools, partial = _records_endfield(db, uid)
        elif game_code == "nikki":
            rows, pools, partial = _records_nikki(db, uid)
        elif game_code == "azur_promilia":
            rows, pools, partial = _records_azur_promilia(db, uid)
        else:
            rows, pools, partial = _records_nte(db, uid)
    except Exception as exc:  # noqa: BLE001 - 弹窗空态优于报错
        LOGGER.exception("[GachaHub] 出金记录装配失败: game=%s uid=%s", game_code, uid)
        payload["error"] = str(exc)
        return payload

    payload["pool_names"] = pools
    rows = [row for row in rows if row["is_high"]]
    # 逐条标签（歪/中 · 欧非档位 · 双黄）与池级歪/中汇总：在池过滤前按各池
    # 完整时间线判定，升序传入（rows 此时尚未 reverse）；失败不阻塞明细展示。
    try:
        from .luck_analysis import mark_record_tags, pool_up_stats

        mark_record_tags(rows, game_code, lambda pool_name: _pity_cap(game_code, pool_name))
        payload["pool_stats"] = pool_up_stats(rows, game_code)
    except Exception as exc:  # noqa: BLE001 - 标签是锦上添花
        LOGGER.debug("[GachaHub] 出金记录标签装配失败: game=%s uid=%s %s", game_code, uid, exc)
    if pool_name:
        rows = [row for row in rows if row["pool_name"] == pool_name]
    payload["total"] = len(rows)
    rows.reverse()
    if len(rows) > RECORD_LIST_LIMIT:
        rows = rows[:RECORD_LIST_LIMIT]
        payload["truncated"] = True
    payload["records"] = rows
    payload["partial"] = bool(partial)
    if partial:
        payload["note"] = "存在仅含 Pearpal 摘要（只有 4/5★ 事件）的卡池，这些池没有逐抽明细。"
    if catalog is not None:
        try:
            catalog.attach_game({
                "game_code": game_code,
                "records": rows,
                "recent": [],
                "pools": [],
                "top_items": [],
            })
        except Exception as exc:  # noqa: BLE001 - 图鉴失败不影响明细
            LOGGER.debug("[GachaHub] 出金记录图鉴附加失败: %s", exc)
    return payload


# ── 对外入口 ────────────────────────────────────────────────────

def build_hub_payload(
    db,
    selected_game: str,
    selected_uid: str = "",
    catalog: Any = None,
) -> Dict[str, Any]:
    """装配统一抽卡页数据；失败时返回空壳而不是抛错（UI 只显示空态）。"""
    game_code = selected_game if selected_game in GACHA_GAME_DEFS else "hk4e"
    accounts = _account_rows(db, game_code)
    uid = str(selected_uid or (accounts[0].get("uid") if accounts else "") or "")
    payload: Dict[str, Any] = {
        "game_code": game_code,
        "label": GACHA_GAME_DEFS[game_code]["label"],
        "high_label": GACHA_GAME_DEFS[game_code]["high_label"],
        "pity_cap": GACHA_GAME_DEFS[game_code]["pity_cap"],
        "uid": uid,
        "accounts": accounts,
        "games": _game_counts(db),
        "overview": {},
        "pools": [],
        "recent": [],
        "top_items": [],
        "breakdown": {},
        "luck": {},
    }
    if not uid:
        if catalog is not None:
            try:
                meta = catalog.load()
                payload["catalog"] = {
                    "updated_at": int(meta.get("updated_at") or 0),
                    "errors": list(meta.get("errors") or [])[:8],
                }
            except Exception as exc:  # noqa: BLE001 - 图鉴元信息缺失不该让空态页报错
                LOGGER.debug("[GachaHub] 图鉴元信息读取失败: game=%s err=%s", game_code, exc)
        return payload
    try:
        if game_code in ("hk4e", "hkrpg", "nap"):
            payload.update(_build_hoyo(db, game_code, uid))
        elif game_code == "wuwa":
            payload.update(_build_wuwa(db, uid))
        elif game_code == "endfield":
            payload.update(_build_endfield(db, uid))
        elif game_code == "nikki":
            payload.update(_build_nikki(db, uid))
        elif game_code == "nte":
            payload.update(_build_nte(db, uid))
        elif game_code == "azur_promilia":
            payload.update(_build_azur_promilia(db, uid))
        # 修复 _assemble 里拿不到的导入次数/账号数
        payload["overview"]["account_count"] = len(accounts)
        payload["overview"]["import_count"] = sum(
            int(account.get("import_count") or 0) for account in accounts
        )
    except Exception as exc:  # noqa: BLE001 - 页面空态优于整页报错
        LOGGER.exception("[GachaHub] 装配失败: game=%s uid=%s", game_code, uid)
        payload["error"] = str(exc)

    if catalog is not None:
        try:
            catalog.attach_game(payload)
        except Exception as exc:  # noqa: BLE001 - 图鉴失败不影响抽卡页
            LOGGER.warning("[GachaHub] 图鉴附加失败: %s", exc)
    # 保证 uid/账号信息不被适配器覆盖
    payload["accounts"] = accounts
    payload["uid"] = uid
    payload["game_code"] = game_code
    payload["label"] = GACHA_GAME_DEFS[game_code]["label"]
    return payload
