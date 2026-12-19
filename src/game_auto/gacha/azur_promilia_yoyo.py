"""蓝色星原：悠悠（yoyo-gate）导出 ``data.json`` 的只读导入。

外部采集器只负责在用户本机产出 ``yoyo-data`` v2 文件，本模块不启动、不下载、
不打包它，只把文件转成 ``gacha_records`` 行。字段口径见
``docs/notes/azur-promilia-yoyo-plugin-20261206.md``。

三个必须处理的差异：

1. 一次十连共用一个 ``record_id``，靠 ``reward_index``（1 起）区分；
   本仓 ``gacha_records`` 只按 ``record_id`` 去重，所以这里合成
   ``<record_id>_<reward_index>``，否则十连会被压成一条。
2. 文件里只有 ``category``，没有 ``pool_id``/单期池名；池名只能回到
   ``mapping["categories"]`` 的分类级名称。
3. 没有名字/星级，按 ``item_type:item_id`` 查 ``azur_promilia_mapping.json``；
   查不到时名字回填 ``未知 #<id>``，不伪造星级。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .azur_promilia_sync import format_gacha_time, load_mapping, resolve_item
from .record_order import record_sort_key

GAME_CODE = "azur_promilia"
EXPORT_APP = "yoyo-gate"
SOURCE = "yoyo_gate"


class YoyoDataError(ValueError):
    """data.json 结构不合法，或没有可导入的记录。"""


def load_yoyo_data(path: str | Path) -> Dict[str, Any]:
    """读取并校验 ``yoyo-data`` 文件，返回原始字典。

    失败模式直接抛 :class:`YoyoDataError`，由调用方转成用户可读提示；
    不做静默降级，避免把空文件当成"成功导入 0 条"。
    """
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise YoyoDataError(f"读取失败：{exc}") from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise YoyoDataError(f"不是有效 JSON：{exc}") from exc
    if not isinstance(raw, dict):
        raise YoyoDataError("JSON 顶层必须是对象")
    if str(raw.get("format") or "") != "yoyo-data":
        raise YoyoDataError(f"不是 yoyo-data 文件（format={raw.get('format')!r}）")
    account = raw.get("account")
    if not isinstance(account, dict):
        raise YoyoDataError("缺少 account 对象")
    uid = str(account.get("uid") or "").strip()
    if not uid:
        raise YoyoDataError("缺少 account.uid")
    if not isinstance(raw.get("gacha"), list):
        raise YoyoDataError("缺少 gacha 数组")
    return raw


def _category_name(categories: Dict[str, Any], category: int) -> str:
    name = str(categories.get(str(category)) or "").strip()
    return name or f"分类 #{category}"


def build_rows(
    data: Dict[str, Any],
    mapping: Optional[Dict[str, Any]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """把一份 ``yoyo-data`` 转成 ``gacha_records`` 行，返回 ``(uid, rows)``。"""
    m = mapping or load_mapping()
    categories = m.get("categories") or {}
    uid = str((data.get("account") or {}).get("uid") or "").strip()
    if not uid:
        raise YoyoDataError("缺少 account.uid")

    rows: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for raw in data.get("gacha") or []:
        if not isinstance(raw, dict):
            continue
        base_id = str(raw.get("record_id") or "").strip()
        if not base_id:
            continue
        try:
            reward_index = int(raw.get("reward_index") or 1)
        except (TypeError, ValueError):
            reward_index = 1
        if reward_index <= 0:
            reward_index = 1
        record_id = f"{base_id}_{reward_index}"
        if record_id in seen:
            continue
        seen.add(record_id)

        try:
            category = int(raw.get("category") or 0)
        except (TypeError, ValueError):
            category = 0
        item_type = str(raw.get("item_type") or "")
        item_id = str(raw.get("item_id") or "")
        name, stars, type_name = resolve_item(item_type, item_id)
        if not name:
            name = f"未知 #{item_id}" if item_id else "未知"

        try:
            time_raw = int(raw.get("gacha_time_raw") or 0)
        except (TypeError, ValueError):
            time_raw = 0

        rows.append(
            {
                "record_id": record_id,
                "uid": uid,
                "gacha_type": _category_name(categories, category),
                "uigf_gacha_type": f"category:{category}",
                "item_id": item_id,
                "name": name,
                "item_type": type_name,
                "rank_type": stars,
                "count": 1,
                "time": format_gacha_time(time_raw),
                "lang": "zh-cn",
                "timezone": "UTC+8",
                "raw_json": json.dumps(
                    {
                        "source": SOURCE,
                        "record_id": base_id,
                        "reward_index": reward_index,
                        "category": category,
                        "item_type": item_type,
                        "item_id": item_id,
                        "gacha_time_raw": time_raw,
                    },
                    ensure_ascii=False,
                ),
            }
        )

    # 悠悠的 record_id = <十连键>_<reward_index>（1..10 倒序），按原串排会
    # 1,10,2,...；解析时间 + 自然序与抓包/展示层同口径。
    rows.sort(key=record_sort_key)
    return uid, rows


def import_yoyo_file(db, path: str | Path) -> Tuple[str, Dict[str, int], int]:
    """读取 ``data.json`` → 建导入批次 → 写 ``gacha_records``。

    返回 ``(uid, stats, record_count)``；重复导入同一份文件时
    靠 ``(game_code, uid, record_id)`` 唯一键更新，不会翻倍。
    """
    data = load_yoyo_data(path)
    uid, rows = build_rows(data)
    if not rows:
        raise YoyoDataError("文件里没有可导入的抽卡记录")
    import_id = db.start_gacha_import(
        {
            "game_code": GAME_CODE,
            "uid": uid,
            "source_path": str(path),
            "source_hash": "",
            "uigf_version": "",
            "export_app": EXPORT_APP,
            "export_app_version": "",
            "export_timestamp": "",
            "lang": "zh-cn",
            "timezone": "UTC+8",
            "total_records": len(rows),
            "notes": "外部采集器 yoyo-data 只读导入",
        }
    )
    stats = db.upsert_gacha_records(GAME_CODE, uid, import_id, rows)
    return uid, stats, len(rows)
