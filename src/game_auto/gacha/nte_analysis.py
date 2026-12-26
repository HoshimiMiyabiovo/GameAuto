"""异环（Neverness to Everness）抽卡记录导入。

数据来源：NTE_Gacha_Exporter 导出的 JSON。异环没有公开抽卡接口，社区工具
导出后由用户选择文件导入。本模块只认结构、不依赖导出器安装位置。

已知导出结构（兼容多种变体）：
    {"list": [...]}
    {"nte": [...]} / {"nte": {"list": [...]}}
    {"records": [...]}
字段兼容：
    time / gacha_ts / gachaTs
    name / item_name / charName / weaponName
    item_id / itemId / charId / weaponId
    rank_type / rarity
    gacha_type / pool_type / poolType / pool_id
池类型：
    1 = 限定棋盘，2 = 标准棋盘，3 = 弧盘研募（武器）
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from .record_order import record_sort_key

LOGGER = logging.getLogger("GameAutomation")

NTE_POOL_NAMES = {
    "1": "限定棋盘",
    "2": "标准棋盘",
    "3": "弧盘研募",
}

_CN_TZ = timezone(timedelta(hours=8))


def _first(*values: Any) -> Any:
    for value in values:
        if value not in (None, ""):
            return value
    return ""


def _normalize_time(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text.isdigit():
        number = int(text)
        if len(text) == 13:
            stamp = number / 1000.0
        elif len(text) == 10:
            stamp = float(number)
        else:
            return text
        try:
            return datetime.fromtimestamp(stamp, _CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return text
    return text.replace("T", " ").replace("Z", "")


def _unwrap(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return []
    for key in ("list", "records", "items"):
        value = data.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    for key in ("nte", "neverness", "NevernessToEverness"):
        value = data.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            nested = _unwrap(value)
            if nested:
                return nested
    return []


def _pool_type(item: Dict[str, Any]) -> str:
    raw = _first(
        item.get("gacha_type"),
        item.get("gachaType"),
        item.get("pool_type"),
        item.get("poolType"),
        item.get("pool_id"),
        item.get("poolId"),
        item.get("cardPoolType"),
    )
    text = str(raw or "").strip()
    if text in NTE_POOL_NAMES:
        return text
    lower = text.lower()
    if "arc" in lower or "weapon" in lower or "武器" in text:
        return "3"
    if "standard" in lower or "常驻" in text or "标准" in text:
        return "2"
    return "1"


def _item_type(item: Dict[str, Any], pool_type: str) -> str:
    raw = str(_first(
        item.get("item_type"),
        item.get("itemType"),
        item.get("record_type"),
        item.get("resourceType"),
        item.get("category"),
    ) or "").lower()
    if "weapon" in raw or "武器" in raw or raw == "2":
        return "weapon"
    if "char" in raw or "角色" in raw or raw == "1":
        return "character"
    return "weapon" if pool_type == "3" else "character"


def load_nte_export(file_path: str) -> List[Dict[str, Any]]:
    """解析 NTE_Gacha_Exporter JSON，返回标准化记录列表（按时间升序）。"""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"找不到异环抽卡文件: {path}")
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    items = _unwrap(raw)
    if not items:
        raise ValueError("异环导出文件里没有可识别的抽卡记录（list/records 为空）")
    info = raw.get("info") if isinstance(raw, dict) else {}
    fallback_uid = str(_first(
        (info or {}).get("uid"),
        (info or {}).get("player_id"),
        raw.get("uid") if isinstance(raw, dict) else "",
        "",
    ) or "").strip() or "NTE"

    records: List[Dict[str, Any]] = []
    seq_by_key: Dict[tuple, int] = {}
    for _index, item in enumerate(items):
        time_text = _normalize_time(_first(
            item.get("time"),
            item.get("gacha_ts"),
            item.get("gachaTs"),
            item.get("gacha_time"),
        ))
        if not time_text:
            continue
        pool_type = _pool_type(item)
        item_id = str(_first(
            item.get("item_id"),
            item.get("itemId"),
            item.get("charId"),
            item.get("weaponId"),
            item.get("resourceId"),
        ) or "")
        name = str(_first(
            item.get("name"),
            item.get("item_name"),
            item.get("itemName"),
            item.get("charName"),
            item.get("weaponName"),
        ) or "")
        rarity = int(_first(item.get("rank_type"), item.get("rankType"), item.get("rarity"), 0) or 0)
        uid = str(_first(item.get("uid"), item.get("player_id"), fallback_uid) or fallback_uid)
        record_id = str(_first(
            item.get("id"),
            item.get("record_id"),
            item.get("recordId"),
            item.get("seqId"),
            item.get("seq_id"),
        ) or "")
        if not record_id:
            key = (time_text, pool_type, item_id)
            seq = seq_by_key.get(key, 0) + 1
            seq_by_key[key] = seq
            compact = "".join(ch for ch in time_text if ch.isdigit())
            record_id = f"nte_{uid}_{compact}_{pool_type}_{item_id or 'x'}_{seq}"
        pool_name = NTE_POOL_NAMES[pool_type]
        item_type = _item_type(item, pool_type)
        records.append({
            "uid": uid,
            "record_id": record_id,
            "gacha_type": pool_name,
            "uigf_gacha_type": pool_type,
            "item_id": item_id,
            "name": name,
            "item_type": item_type,
            "rarity": rarity,
            "count": 1,
            "time": time_text,
            "raw": item,
        })
    # 解析时间 + record_id 自然序：异环 record_id 后缀是同一秒多件的序号，
    # 原串比较会把 _10 排到 _2 前；混合时间写法也按解析后的时间排。
    records.sort(key=record_sort_key)
    if not records:
        raise ValueError("异环导出文件里没有带时间的有效抽卡记录")
    LOGGER.info("[异环抽卡] 解析完成: records=%d uid=%s", len(records), records[0]["uid"])
    return records


def nte_to_db_records(records: List[Dict[str, Any]], uid: str = "") -> List[Dict[str, Any]]:
    """转换成 gacha_records 行；gacha_type 存卡池显示名，和终末地/鸣潮同口径。"""
    rows: List[Dict[str, Any]] = []
    real_uid = str(uid or (records[0].get("uid") if records else "") or "NTE")
    for index, record in enumerate(records):
        rows.append({
            "record_id": str(record.get("record_id") or f"nte_{real_uid}_{index}"),
            "gacha_type": str(record.get("gacha_type") or "限定棋盘"),
            "uigf_gacha_type": str(record.get("uigf_gacha_type") or "1"),
            "item_id": str(record.get("item_id") or ""),
            "name": str(record.get("name") or ""),
            "item_type": str(record.get("item_type") or "character"),
            "rank_type": str(record.get("rarity") or 0),
            "count": int(record.get("count", 1) or 1),
            "time": str(record.get("time") or ""),
            "lang": "zh-cn",
            "timezone": "UTC+8",
            "raw_json": json.dumps(record.get("raw") or record, ensure_ascii=False, default=str),
        })
    return rows


def extract_uid(records: List[Dict[str, Any]]) -> str:
    for record in records:
        uid = str(record.get("uid") or "").strip()
        if uid:
            return uid
    return "NTE"
