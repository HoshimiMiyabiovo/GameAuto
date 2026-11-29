"""统一抽卡页数据装配。

目标：把七款游戏（原神/星铁/绝区零/鸣潮/终末地/无限暖暖/异环）的抽卡记录
整理成同一份 payload，供 GachaView.qml 用一套界面渲染：

    overview  KPI
    pools     卡池统计 + 当前垫数
    recent    最近获得（出金）
    top_items 高频出金

各游戏原始解析仍留在自己的分析器里；本模块只做「取数 → 统一字段」的适配，
不复制一套逐游戏的统计逻辑。异环是本次新增的导入格式（NTE_Gacha_Exporter）。
"""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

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
        "pity_cap": 99,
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
        "high_label": "5★",
        "pity_cap": 90,
        "icon_group": "nte",
    },
}

GAME_ORDER: Tuple[str, ...] = (
    "hk4e", "hkrpg", "nap", "wuwa", "endfield", "nikki", "nte",
)

RECENT_LIMIT = 12
TOP_ITEM_LIMIT = 20


def _num(value: Any) -> int:
    try:
        return int(float(str(value or "0")))
    except Exception:
        return 0


def _pct(part: int, total: int) -> str:
    if total <= 0:
        return "0%"
    return f"{part / total * 100:.1f}%"


def _rate_value(part: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(part / total * 100, 1)


def _sort_time(value: Any) -> str:
    return str(value or "").replace("T", " ").replace("Z", "")


def _category_from_text(pool_name: str, item_type: str, game_code: str) -> str:
    """粗分类：角色 / 武器 / 常驻 / 邦布 / 套装。"""
    item = str(item_type or "").lower()
    pool = str(pool_name or "")
    if "邦布" in item or "邦布" in pool or "bangboo" in item:
        return "bangboo"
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
    if "武器" in pool_name or "光锥" in pool_name or "音擎" in pool_name or "申领" in pool_name or "弧盘" in pool_name:
        return 80
    if game_code == "nap" and "邦布" in pool_name:
        return 100
    return base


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
            except Exception:
                pass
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
    for record in sorted(records, key=lambda r: (str(r.get("time") or ""), str(r.get("record_id") or ""))):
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
    )

    db_rows = db.get_gacha_records("wuwa", uid)
    records = db_to_wuwa_records(db_rows)
    overview_raw = build_wuwa_overview(records)
    pools_raw = build_wuwa_pool_analysis(records)
    history_raw = build_wuwa_five_star_history(records, limit=500)
    latest = db.get_latest_gacha_import("wuwa", uid)
    high_label = GACHA_GAME_DEFS["wuwa"]["high_label"]

    current: Dict[str, int] = defaultdict(int)
    for record in sorted(records, key=lambda r: r.time_str):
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
    for record in sorted(records, key=lambda r: (r.get("gacha_ts", ""), r.get("seq_id", ""))):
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
        })
    records.sort(key=lambda r: (r["time"], r["record_id"]))

    current: Dict[str, int] = defaultdict(int)
    pool_items: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    history_by_pool: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for record in records:
        pool = record["pool_name"]
        pool_items[pool].append(record)
        current[pool] += record["count"]
        if record["rarity"] == int(high_rank):
            history_by_pool[pool].append(_history_item(
                record["name"], record["time"], current[pool], pool,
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
    return _assemble("nte", uid, overview_raw, pools, recent, latest, {})


# ── 无限暖暖 ────────────────────────────────────────────────────

def _build_nikki(db, uid: str) -> Dict[str, Any]:
    from .nikki_resonance_analysis import (
        build_overview as build_raw_overview,
        build_pearpal_overview,
        build_pearpal_pool_summary,
        build_pool_summary as build_raw_pool_summary,
        db_to_nikki_document,
    )
    from .nikki_resonance_fetch import GACHA_POOLS

    db_rows = db.get_gacha_records("nikki", uid)
    latest = db.get_latest_gacha_import("nikki", uid)
    document = db_to_nikki_document(db_rows)
    records_by_pool = document.get("records_by_pool", {})
    pearpal_by_pool = document.get("pearpal_by_pool", {})
    high_label = GACHA_GAME_DEFS["nikki"]["high_label"]
    has_raw = any(bool(rows) for rows in records_by_pool.values())
    has_pearpal = any(bool(rows) for rows in pearpal_by_pool.values())

    pools: List[Dict[str, Any]] = []
    recent: List[Dict[str, Any]] = []
    if has_pearpal:
        overview_raw = build_pearpal_overview(pearpal_by_pool)
        for pool_id, pool_name in GACHA_POOLS.items():
            rows = pearpal_by_pool.get(pool_id, [])
            if not rows:
                continue
            summary = build_pearpal_pool_summary(pool_id, rows)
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
            pools[-1]["average_pity"] = summary.get("average_five_gap", 0)
            pools[-1]["pity_cap"] = GACHA_GAME_DEFS["nikki"]["pity_cap"]
            recent.extend(history)
        recent.sort(key=lambda item: item.get("draw_index", 0), reverse=True)
    elif has_raw:
        overview_raw = build_raw_overview(records_by_pool)
        # raw 模式的 5★ 历史与保底：逐抽记录带时间但无星级，按 DB rank_type
        # （导入时由 nuan5 banners UP 套装映射回填，见
        # nikki_item_catalog.resolve_item_rarity）逐池按时间序还原第 N 抽与
        # 保底间隔，对齐 pearpal 模式的出货历史能力。
        raw_rows_by_pool: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for row in db_rows:
            try:
                raw = json.loads(row.get("raw_json") or "{}")
            except (json.JSONDecodeError, TypeError):
                continue
            pool_id = str(raw.get("pool_id") or "")
            if pool_id in GACHA_POOLS:
                raw_rows_by_pool[pool_id].append(row)
        five_star_total = 0
        for pool_id, pool_name in GACHA_POOLS.items():
            rows = records_by_pool.get(pool_id, [])
            if not rows:
                continue
            summary = build_raw_pool_summary(pool_id, rows)
            ordered = sorted(
                raw_rows_by_pool.get(pool_id, []),
                key=lambda item: (str(item.get("time") or ""), str(item.get("record_id") or "")),
            )
            history: List[Dict[str, Any]] = []
            last_five_ordinal = 0
            for ordinal, row in enumerate(ordered, 1):
                if str(row.get("rank_type") or "") != "5":
                    continue
                gap = ordinal - last_five_ordinal
                last_five_ordinal = ordinal
                five_star_total += 1
                name = str(row.get("name") or f"ID {row.get('item_id', '')}")
                history_item = _history_item(
                    name, str(row.get("time") or ""), gap, pool_name,
                    "outfit", "nikki", item_id=str(row.get("item_id", "")),
                )
                history_item["draw_index"] = ordinal
                history_item["time_label"] = f"第 {ordinal} 抽"
                history.append(history_item)
            pools.append(_pool_from_items(
                "nikki", pool_name, int(summary.get("total_records", 0)), high_label,
                history, max(len(ordered) - last_five_ordinal, 0),
                summary.get("earliest_time", ""), summary.get("latest_time", ""), "outfit",
            ))
            pools[-1]["pity_cap"] = GACHA_GAME_DEFS["nikki"]["pity_cap"]
            recent.extend(history)
        if recent:
            recent.sort(key=lambda item: str(item.get("time") or ""), reverse=True)
        overview_raw["five_count"] = five_star_total
    else:
        overview_raw = {"total_records": 0, "five_count": 0, "earliest_time": "", "latest_time": ""}

    payload = _assemble("nikki", uid, {
        "total_records": overview_raw.get("total_pulls", overview_raw.get("total_records", 0)),
        "high_rarity_count": overview_raw.get("five_count", 0),
        "earliest_time": overview_raw.get("earliest_time", ""),
        "latest_time": overview_raw.get("latest_time", ""),
    }, pools, recent, latest, {})
    payload["mode"] = "pearpal" if has_pearpal else ("raw" if has_raw else "empty")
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
            except Exception:
                pass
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
