"""异环「游戏名片」数据中心客户端 — 塔吉多官方 H5 接口。

背景
----
塔吉多（Tajiduo）是异环的官方社区。H5 游戏名片页
https://webstatic.tajiduo.com/bbs/yh-game-record/index.html 一次展示
猎人等级 / 鉴定等级 / 大亨等级 / 活跃天数 / 我的角色 / 城市探索 / 成就 /
房产 / 载具 / 抽卡，信息量远大于本项目原先只取的 5 个便笺数值。

接口与签到同源（复用 tajiduo_sign 段的 token + deviceid，H5 请求头），
不需要额外注册。端点清单 2026-12-12 从 H5 bundle 逆向并实测：

    GET /apihub/awapi/yh/roleHome?roleId=         总览聚合（角色基础/探索/资产/成就）
    GET /apihub/awapi/yh/characters?roleId=       角色明细（属性/弧盘/驱动盘/技能）
    GET /apihub/awapi/yh/achieveProgress?roleId=  成就分类 + 金银铜奖章
    GET /apihub/awapi/yh/areaProgress?roleId=     城市探索分区明细
    GET /apihub/awapi/yh/realestate?roleId=       房产 + 家具收集
    GET /apihub/awapi/yh/vehicles?roleId=         载具 + 改装数值
    GET /apihub/awapi/yh/gacha?roleId=            抽卡聚合（android 认证头，见 nte_fetch）

roleHome 一个响应就覆盖了 H5 首页的全部模块（角色/探索/资产/成就汇总），
其余端点只补充各分区详情。除 gacha 外全部走 H5 请求头；gacha 只认 android
认证头（TajiduoClient._auth_request），已在 gacha/nte_fetch.py 验证。

资产 CDN（H5 bundle 里的 Ne 常量）
--------------------------------
    https://webstatic.tajiduo.com/bbs/yh-game-records-web-source
    /avatar/square/{avatar}.PNG        /character/tall/{id}.PNG
    /character/detail/{id}.png         /character/element/{elementType}.PNG
    /character/group/{groupType}.PNG   /area/small/{areaId}.png
    /realestate/detail/{showId}.png    /verhicle/wide/{showId}.png  ← 官方路径就是 verhicle

字段语义
--------
- lev = 猎人等级，worldlevel = 鉴定等级，tycoonLevel = 大亨等级，
  roleloginDays = 活跃天数（H5 首页原样标注，2026-12-12 从 bundle 核对）；
- slev = 混频等级，awakenLev = 觉醒等级，likeabilitylev = 羁遇好感累计，
  fork = 弧盘，suit = 空幕（core/pie 为驱动盘槽位）；字段含义对齐社区实现
  tyql688/NTEUID 的 sdk/tajiduo_model.py；
- 官方 H5 脚注：「所有数据以当日 0 点读取值为准」——本模块把这句话原样透出为
  snapshot.stale_note，不把名片数值包装成实时数据；
- 元素 CHARACTER_ELEMENT_TYPE_* 的中文名可从角色 properties 的
  「光/灵/咒/暗/魂/相属性异能伤害增强」反查，本模块据此建映射；
- CHARACTER_GROUP_TYPE_* 官方 H5 只显示图标不显示文字，本模块只透出
  group_icon，不猜中文名。

用法
----
    from clients.nte_data import fetch_nte_profile
    data = fetch_nte_profile(token, deviceid)
    if data["ok"]:
        snap = data["snapshot"]          # 全部中文标签/百分比/时间串都在 Python 侧算好
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from .tajiduo_sign import TajiduoClient

LOGGER = logging.getLogger("GameAutomation")

# 异环在塔吉多 getGameRecordCard 里的 gameId
NTE_GAME_ID = 1289

# H5 游戏名片页的静态资源根（bundle 里 Ne 常量）
NTE_ASSET_BASE = "https://webstatic.tajiduo.com/bbs/yh-game-records-web-source"

# 各分区端点（不带 /apihub/awapi 前缀，统一拼）
ROLE_HOME_PATH = "/apihub/awapi/yh/roleHome"
CHARACTERS_PATH = "/apihub/awapi/yh/characters"
ACHIEVE_PATH = "/apihub/awapi/yh/achieveProgress"
AREA_PATH = "/apihub/awapi/yh/areaProgress"
REALESTATE_PATH = "/apihub/awapi/yh/realestate"
VEHICLES_PATH = "/apihub/awapi/yh/vehicles"
GACHA_PATH = "/apihub/awapi/yh/gacha"

# CHARACTER_ELEMENT_TYPE_* → 中文（由角色 properties 的「X属性异能伤害增强」反查）
ELEMENT_LABELS: Dict[str, str] = {
    "CHARACTER_ELEMENT_TYPE_COSMOS": "光",
    "CHARACTER_ELEMENT_TYPE_NATURE": "灵",
    "CHARACTER_ELEMENT_TYPE_INCANTATION": "咒",
    "CHARACTER_ELEMENT_TYPE_CHAOS": "暗",
    "CHARACTER_ELEMENT_TYPE_PSYCHE": "魂",
    "CHARACTER_ELEMENT_TYPE_LAKSHANA": "相",
}

# ITEM_QUALITY_* → (颜色键, 展示等级)。社区映射 ORANGE=S / PURPLE=A / BLUE=B，
# 与本项目抽卡页「S 弧盘/出金」的口径一致；颜色键只给 QML 上色，不参与文案。
QUALITY_LABELS: Dict[str, Tuple[str, str]] = {
    "ITEM_QUALITY_ORANGE": ("orange", "S"),
    "ITEM_QUALITY_PURPLE": ("purple", "A"),
    "ITEM_QUALITY_BLUE": ("blue", "B"),
}

# 角色主属性里最值得摆上卡片的几项（顺序即展示顺序）
_MAIN_PROP_IDS = ("hpmax", "atk", "def", "crit", "critdamage", "chargegetefficiency")
_MAIN_PROP_LABELS = {
    "hpmax": "生命值", "atk": "攻击力", "def": "防御力", "crit": "暴击率",
    "critdamage": "暴击伤害", "chargegetefficiency": "充能效率",
}


class NteDataError(RuntimeError):
    """异环游戏名片查询失败（凭据缺失 / roleHome 无数据）。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _as_int(value: Any, default: int = 0) -> int:
    """宽松转 int（接口大量数值是字符串），失败返回 default。"""
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _as_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _pct(cur: Any, total: Any) -> float:
    """百分比（0~100，保留 1 位）；total<=0 返回 0，cur>total 夹到 100。"""
    c, t = _as_int(cur), _as_int(total)
    if t <= 0:
        return 0.0
    return round(max(0.0, min(100.0, c * 100.0 / t)), 1)


def _asset(path: str) -> str:
    """拼静态资源 URL（path 不带域名，允许带前导 /）。"""
    path = _as_text(path)
    if not path:
        return ""
    if not path.startswith("/"):
        path = "/" + path
    return NTE_ASSET_BASE + path


def _list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _progress_items(raw_detail: Any) -> List[Dict[str, Any]]:
    """把 {id,name,progress,total} 列表整理成展示项；total<=0 的杂项丢弃。"""
    out: List[Dict[str, Any]] = []
    for item in _list(raw_detail):
        if not isinstance(item, dict):
            continue
        total = _as_int(item.get("total"))
        if total <= 0:
            continue
        cur = min(_as_int(item.get("progress")), total)
        out.append({
            "id": _as_text(item.get("id")),
            "name": _as_text(item.get("name")) or _as_text(item.get("id")),
            "cur": cur,
            "total": total,
            "pct": _pct(cur, total),
        })
    return out

def _element_label(element: str) -> str:
    element = _as_text(element)
    if element in ELEMENT_LABELS:
        return ELEMENT_LABELS[element]
    # 未识别的新元素：只脱前缀，别硬猜中文
    return element.replace("CHARACTER_ELEMENT_TYPE_", "")


def _quality(element: str) -> Tuple[str, str]:
    return QUALITY_LABELS.get(_as_text(element), ("muted", ""))


def _char_ids(raw: Any) -> List[str]:
    """房产里的 chars 字段是 JSON 数组字符串（"" / "[]" / "[1036,1076]"）。"""
    text = _as_text(raw)
    if not text:
        return []
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    return [str(x) for x in data if str(x).strip()]


def _char_item(raw: Any, basic: Any = None) -> Dict[str, Any]:
    """把 characters 端点（或缺明细时的 roleHome.characters）整理成一行。"""
    raw, basic = _dict(raw), _dict(basic)

    def pick(key: str, default: Any = "") -> Any:
        value = raw.get(key)
        if value is None or value == "":
            value = basic.get(key)
        return default if value is None else value

    cid = _as_text(pick("id"))
    quality = _as_text(pick("quality"))
    qkey, qlabel = _quality(quality)
    element = _as_text(pick("elementType"))
    group = _as_text(pick("groupType"))
    fork = _dict(raw.get("fork"))
    suit = _dict(raw.get("suit"))
    core = _list(suit.get("core"))
    pie = _list(suit.get("pie"))

    prop_map: Dict[str, str] = {}
    for prop in _list(raw.get("properties")):
        if isinstance(prop, dict) and _as_text(prop.get("id")):
            prop_map[_as_text(prop.get("id"))] = _as_text(prop.get("value"))
    main_props = [
        {"id": pid, "name": _MAIN_PROP_LABELS[pid], "value": prop_map[pid]}
        for pid in _MAIN_PROP_IDS if pid in prop_map
    ]

    fork_quality = _as_text(fork.get("quality"))
    fk_key, fk_label = _quality(fork_quality)
    return {
        "id": cid,
        "name": _as_text(pick("name")) or cid or "?",
        "level": _as_int(pick("alev"), 1),
        "rarity": qkey,
        "rarity_label": qlabel,
        "quality": quality,
        "element": element,
        "element_label": _element_label(element),
        "group": group,
        "awaken": _as_int(pick("awakenLev")),
        "likeability": _as_int(pick("likeabilitylev")),
        "fork_name": _as_text(fork.get("name")),
        "fork_level": _as_int(fork.get("alev")),
        "fork_rarity": fk_key,
        "fork_rarity_label": fk_label,
        "suit_name": _as_text(suit.get("name")),
        "suit_pieces": len([p for p in (core + pie) if isinstance(p, dict)]),
        "suit_level": _as_int(pick("slev")),
        "main_props": main_props,
        # 列表头像用 tall（约 80KB），detail 是 400KB 的立绘大图，只在详情页用
        "avatar_url": _asset(f"/character/tall/{cid}.PNG") if cid else "",
        "tall_url": _asset(f"/character/tall/{cid}.PNG") if cid else "",
        "detail_url": _asset(f"/character/detail/{cid}.png") if cid else "",
        "element_icon": _asset(f"/character/element/{element}.PNG") if element else "",
        "group_icon": _asset(f"/character/group/{group}.PNG") if group else "",
    }


def _char_summary(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    rarity: Dict[str, Dict[str, Any]] = {}
    elements: Dict[str, Dict[str, Any]] = {}
    levels = []
    for item in items:
        levels.append(_as_int(item.get("level")))
        key = _as_text(item.get("rarity")) or "muted"
        label = _as_text(item.get("rarity_label")) or "?"
        bucket = rarity.setdefault(key, {"key": key, "label": label, "count": 0})
        bucket["count"] += 1
        ekey = _as_text(item.get("element")) or "unknown"
        elabel = _as_text(item.get("element_label")) or "?"
        ebucket = elements.setdefault(ekey, {"key": ekey, "label": elabel, "count": 0})
        ebucket["count"] += 1

    def _order(entry: Dict[str, Any]) -> Tuple[int, str]:
        # 橙在前、紫在后；同色按中文名
        rank = {"orange": 0, "purple": 1, "blue": 2}.get(entry["key"], 9)
        return rank, entry["label"]

    return {
        "count": len(items),
        "avg_level": round(sum(levels) / len(levels), 1) if levels else 0,
        "max_level": max(levels) if levels else 0,
        "rarity": sorted(rarity.values(), key=_order),
        "elements": sorted(elements.values(), key=lambda e: (-e["count"], e["label"])),
    }


def _build_achievements(ach: Any, home_ach: Any) -> Dict[str, Any]:
    ach, home_ach = _dict(ach), _dict(home_ach)
    count = _as_int(ach.get("achievementCnt")) or _as_int(home_ach.get("achievementCnt"))
    total = _as_int(ach.get("total")) or _as_int(home_ach.get("total"))
    categories = _progress_items(ach.get("detail"))
    medals = [
        {"key": "gold", "label": "金", "count": _as_int(ach.get("goldUmdCnt"))},
        {"key": "silver", "label": "银", "count": _as_int(ach.get("silverUmdCnt"))},
        {"key": "bronze", "label": "铜", "count": _as_int(ach.get("bronzeUmdCnt"))},
    ]
    return {
        "count": count, "total": total, "pct": _pct(count, total),
        "medals": medals, "categories": categories,
    }


def _build_areas(areas: Any, home_areas: Any) -> List[Dict[str, Any]]:
    """城市探索：优先 areaProgress 明细，缺了回退 roleHome.areaProgress 汇总。"""
    base_by_id = {
        _as_text(a.get("id")): a for a in _list(home_areas)
        if isinstance(a, dict)
    }
    rows = [a for a in _list(areas) if isinstance(a, dict)]
    if not rows:
        rows = [a for a in _list(home_areas) if isinstance(a, dict)]
    out: List[Dict[str, Any]] = []
    for item in rows:
        aid = _as_text(item.get("id"))
        base = base_by_id.get(aid) or {}
        cur = _as_int(item.get("progress"))
        if not cur:
            cur = _as_int(base.get("progress"))
        total = _as_int(item.get("total")) or _as_int(base.get("total"))
        out.append({
            "id": aid,
            "name": _as_text(item.get("name")) or _as_text(base.get("name")) or aid,
            "cur": min(cur, total) if total else cur,
            "total": total,
            "pct": _pct(cur, total),
            "image": _asset(f"/area/small/{aid}.png") if aid else "",
            "details": _progress_items(item.get("detail")),
        })
    return out


def _build_realestate(estate: Any, home_estate: Any) -> Dict[str, Any]:
    estate, home_estate = _dict(estate), _dict(home_estate)
    items: List[Dict[str, Any]] = []
    for raw in _list(estate.get("detail")):
        if not isinstance(raw, dict):
            continue
        furn = [f for f in _list(raw.get("fdetail")) if isinstance(f, dict)]
        furn_own = sum(1 for f in furn if f.get("own"))
        chars = _char_ids(raw.get("chars"))
        items.append({
            "id": _as_text(raw.get("id")),
            "name": _as_text(raw.get("name")) or _as_text(raw.get("id")),
            "own": bool(raw.get("own")),
            "furniture_own": furn_own,
            "furniture_total": len(furn),
            "furniture_pct": _pct(furn_own, len(furn)),
            "chars": chars,
            "image": _asset(f"/realestate/detail/{_as_text(raw.get('id'))}.png") if raw.get("id") else "",
        })
    items.sort(key=lambda x: (not x["own"], -x["furniture_own"], x["name"]))
    return {
        "own": _as_int(estate.get("ownCnt")) or _as_int(home_estate.get("ownCnt")),
        "total": _as_int(estate.get("total")) or _as_int(home_estate.get("total")),
        "show_name": _as_text(estate.get("showName")) or _as_text(home_estate.get("showName")),
        "show_id": _as_text(estate.get("showId")) or _as_text(home_estate.get("showId")),
        "items": items,
    }


def _build_vehicles(vehicles: Any, home_vehicle: Any) -> Dict[str, Any]:
    vehicles, home_vehicle = _dict(vehicles), _dict(home_vehicle)
    items: List[Dict[str, Any]] = []
    for raw in _list(vehicles.get("detail")):
        if not isinstance(raw, dict):
            continue
        base = [
            {"name": _as_text(p.get("name")), "value": _as_text(p.get("value"))}
            for p in _list(raw.get("base")) if isinstance(p, dict)
        ]
        advanced = [
            {"name": _as_text(p.get("name")), "value": _as_text(p.get("value")),
             "max": _as_text(p.get("max"))}
            for p in _list(raw.get("advanced")) if isinstance(p, dict)
        ]
        items.append({
            "id": _as_text(raw.get("id")),
            "name": _as_text(raw.get("name")) or _as_text(raw.get("id")),
            "own": bool(raw.get("own")),
            "base": base,
            "advanced": advanced,
            "image": _asset(f"/verhicle/wide/{_as_text(raw.get('id'))}.png") if raw.get("id") else "",
        })
    # 官方口径小坑（2026-12-12 实测）：roleHome.vehicle.ownCnt=5，但
    # vehicles.detail 里 own=true 只有 4 条——当前展示车 M1000 在 detail 里
    # own=false。showId/showName 表示「展示中车辆」，必然已拥有；只在
    # 「ownCnt 比明细里的已拥有数多」时按它兜底对齐（否则不动明细，避免
    # 把详情没覆盖的车虚构成已拥有）。detail 里没有该 id 时补一条纯展示条目。
    show_id = _as_text(vehicles.get("showId")) or _as_text(home_vehicle.get("showId"))
    show_name = _as_text(vehicles.get("showName")) or _as_text(home_vehicle.get("showName"))
    own_cnt = _as_int(vehicles.get("ownCnt")) or _as_int(home_vehicle.get("ownCnt"))
    if own_cnt > sum(1 for item in items if item["own"]) and show_id:
        listed = {item["id"]: item for item in items}
        if show_id in listed:
            listed[show_id]["own"] = True
        elif show_name:
            items.append({
                "id": show_id, "name": show_name, "own": True,
                "base": [], "advanced": [],
                "image": _asset(f"/verhicle/wide/{show_id}.png"),
            })
    items.sort(key=lambda x: (not x["own"], x["name"]))
    own_cnt = max(own_cnt, sum(1 for item in items if item["own"]))
    return {
        "own": own_cnt,
        "total": _as_int(vehicles.get("total")) or _as_int(home_vehicle.get("total")),
        "show_name": show_name,
        "show_id": show_id,
        "items": items,
    }


def _build_gacha(gacha: Any) -> Dict[str, Any]:
    from ..gacha.nte_fetch import NTE_TAB_POOL_MAP

    gacha = _dict(gacha)
    pools: List[Dict[str, Any]] = []
    total_draws = 0
    total_rares = 0
    for raw in _list(gacha.get("gachaDetails")):
        if not isinstance(raw, dict):
            continue
        tab = _as_text(raw.get("tab"))
        _, display = NTE_TAB_POOL_MAP.get(tab, ("", tab or "未知卡池"))
        draws = _as_int(raw.get("drawCount"))
        rares = _as_int(raw.get("rareCount"))
        total_draws += draws
        total_rares += rares
        pools.append({
            "tab": tab,
            "name": display,
            "draws": draws,
            "rares": rares,
            "average": _as_text(raw.get("average")),
            "pity_cap": _as_int(raw.get("m")),
            "player_over": _as_text(raw.get("playerOver")),
        })
    return {
        "pools": pools,
        "total_draws": total_draws,
        "total_rares": total_rares,
        "luck_title": _as_text(gacha.get("luckTitle")),
    }


def _fmt_ts(ts: Optional[float]) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts if ts else time.time()))


def build_nte_snapshot(
    home: Any,
    characters: Any = None,
    achievements: Any = None,
    areas: Any = None,
    realestate: Any = None,
    vehicles: Any = None,
    gacha: Any = None,
    sign: Any = None,
    fetched_at: Optional[float] = None,
    warnings: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """把 roleHome + 6 个详情端点的原始响应整理成 QML 直接渲染的快照。

    纯函数（不联网、不写盘），空/脏数据一律降级成空列表，不抛异常——
    bridge 缓存里可能存着上一版本的结构，面板要能照常显示空态。
    所有中文标签、百分比、时间串都在这里算好，QML 只做 Repeater 铺格子。
    """
    home = _dict(home)
    char_raw = [c for c in _list(characters) if isinstance(c, dict)]
    if not char_raw:
        char_raw = [c for c in _list(home.get("characters")) if isinstance(c, dict)]
    base_by_id = {
        _as_text(c.get("id")): c for c in _list(home.get("characters"))
        if isinstance(c, dict)
    }
    char_items = [_char_item(c, base_by_id.get(_as_text(c.get("id")))) for c in char_raw]
    char_items.sort(key=lambda c: (-_as_int(c.get("level")), 0 if c.get("rarity") == "orange" else 1,
                                   _as_text(c.get("name"))))
    char_summary = _char_summary(char_items)

    avatar = _as_text(home.get("avatar"))
    profile = {
        "name": _as_text(home.get("rolename")),
        "level": _as_int(home.get("lev")),
        "level_label": "猎人等级",
        "world_level": _as_int(home.get("worldlevel")),
        "world_level_label": "鉴定等级",
        "tycoon_level": _as_int(home.get("tycoonLevel")),
        "login_days": _as_int(home.get("roleloginDays")),
        "char_count": _as_int(home.get("charidCnt")) or len(char_items),
        "server": _as_text(home.get("servername")),
        "role_id": _as_text(home.get("roleid")),
        "account_uid": _as_text(home.get("userid")),
        "avatar": avatar,
        "avatar_url": _asset(f"/avatar/square/{avatar}.PNG") if avatar and avatar != "None" else "",
    }

    stamina_cur = _as_int(home.get("staminaValue"))
    stamina_max = _as_int(home.get("staminaMaxValue"))
    city_cur = _as_int(home.get("citystaminaValue"))
    city_max = _as_int(home.get("citystaminaMaxValue"))
    daily_cur = _as_int(home.get("dayvalue"))
    daily_max = 100  # 异环每日活跃度上限（登录 20 + 日常累积，满 100 领全部奖励）

    # weekcopiesremainCnt 常整键缺失（社区实测：只有正常退出游戏后才刷新出来），
    # 缺失时显示「待同步」而不是 0/3——「没重算的 0」和「真的用完」不可区分。
    week_raw = home.get("weekcopiesremainCnt")
    weekly_copies = {
        "available": week_raw is not None and week_raw != "",
        "cur": _as_int(week_raw),
        "total": 3,
    }

    ach = _build_achievements(achievements, home.get("achieveProgress"))
    area_items = _build_areas(areas, home.get("areaProgress"))
    estate = _build_realestate(realestate, home.get("realestate"))
    vehicle = _build_vehicles(vehicles, home.get("vehicle"))
    gacha_snap = _build_gacha(gacha)

    # 房产条目只给角色 id（"chars": "[1036,1076]"），在这里翻成名字，
    # 免得 QML 再维护一份 id→名字映射。
    char_names = {c["id"]: c["name"] for c in char_items if c.get("id")}
    for estate_item in estate["items"]:
        estate_item["char_names"] = [char_names.get(cid, cid) for cid in estate_item["chars"]]

    area_cur = sum(a["cur"] for a in area_items)
    area_total = sum(a["total"] for a in area_items)

    def metric(key: str, label: str, value: str, pct: float, tone: str, hint: str = "") -> Dict[str, Any]:
        return {"key": key, "label": label, "value": value, "pct": pct, "tone": tone, "hint": hint}

    rarity_text = " · ".join(f"{r['label']} {r['count']}" for r in char_summary["rarity"])
    medal_text = " · ".join(f"{m['label']} {m['count']}" for m in ach["medals"] if m["count"])
    metrics = [
        metric("daily", "每日活跃度", f"{daily_cur} / {daily_max}", _pct(daily_cur, daily_max),
               "ok" if daily_cur >= daily_max else "warn", "满 100 领全部奖励"),
        metric("stamina", "本性像素", f"{stamina_cur} / {stamina_max}", _pct(stamina_cur, stamina_max),
               "ok" if stamina_max and stamina_cur >= stamina_max else "info",
               "H5 名片值，实测可能滞后"),
        metric("city_stamina", "都市活力", f"{city_cur} / {city_max}", _pct(city_cur, city_max),
               "ok" if city_max and city_cur >= city_max else "info", "大亨经营消耗"),
        metric("week_copies", "周本次数",
               (f"{weekly_copies['cur']} / {weekly_copies['total']}"
                if weekly_copies["available"] else "待同步"),
               (_pct(weekly_copies["cur"], weekly_copies["total"])
                if weekly_copies["available"] else 0.0),
               "info" if weekly_copies["available"] else "muted",
               "" if weekly_copies["available"] else "正常退出游戏后才刷新，缺失不代表 0"),
        metric("achieve", "成就", f"{ach['count']} / {ach['total']}", ach["pct"], "info", medal_text),
        metric("chars", "角色", str(char_summary["count"]), 0.0, "info",
               (rarity_text + (f" · 平均 Lv.{char_summary['avg_level']:g}" if char_summary["count"] else ""))),
        metric("area", "城市探索", f"{area_cur} / {area_total}", _pct(area_cur, area_total), "info",
               f"{len(area_items)} 个地区"),
        metric("estate", "房产", f"{estate['own']} / {estate['total']}", _pct(estate["own"], estate["total"]),
               "info", estate.get("show_name") or ""),
        metric("vehicle", "载具", f"{vehicle['own']} / {vehicle['total']}",
               _pct(vehicle["own"], vehicle["total"]), "info", vehicle.get("show_name") or ""),
        metric("gacha", "抽卡", f"{gacha_snap['total_draws']} 抽", 0.0, "info",
               (f"金 {gacha_snap['total_rares']}" + (f" · {gacha_snap['luck_title']}"
                                                      if gacha_snap["luck_title"] else ""))),
        metric("login_days", "活跃天数", str(profile["login_days"]), 0.0, "muted",
               f"大亨 Lv.{profile['tycoon_level']}"),
    ]

    sign_info = _dict(sign)
    snapshot = {
        "profile": profile,
        "metrics": metrics,
        "daily": {"cur": daily_cur, "total": daily_max, "pct": _pct(daily_cur, daily_max)},
        "weekly_copies": weekly_copies,
        "stale_note": "所有数据以当日 0 点读取值为准",
        "stamina": {"cur": stamina_cur, "total": stamina_max, "pct": _pct(stamina_cur, stamina_max),
                    "full": bool(stamina_max and stamina_cur >= stamina_max)},
        "city_stamina": {"cur": city_cur, "total": city_max, "pct": _pct(city_cur, city_max),
                         "full": bool(city_max and city_cur >= city_max)},
        "achievements": ach,
        "areas": {
            "items": area_items,
            "cur": area_cur,
            "total": area_total,
            "pct": _pct(area_cur, area_total),
        },
        "characters": {**char_summary, "items": char_items},
        "realestate": estate,
        "vehicles": vehicle,
        "gacha": gacha_snap,
        "sign": {
            "date": _as_text(sign_info.get("date")),
            "status": _as_text(sign_info.get("status")),
            "message": _as_text(sign_info.get("message")),
        },
        "generated_text": _fmt_ts(fetched_at),
        "fetched_at": float(fetched_at or time.time()),
        "warnings": [str(w) for w in _list(warnings) if str(w).strip()],
        "raw": slim_nte_raw(
            home=home, characters=char_raw, achievements=achievements,
            areas=areas, realestate=realestate, vehicles=vehicles,
        ),
    }
    return snapshot


def slim_nte_raw(
    home: Any = None,
    characters: Any = None,
    achievements: Any = None,
    areas: Any = None,
    realestate: Any = None,
    vehicles: Any = None,
) -> Dict[str, Any]:
    """裁掉技能长描述/属性全表后的原始响应，供「原始数据」折叠区与缓存落盘。

    characters 端点整包约 300KB（技能/城市技能/驱动盘词条全量），而面板只需要
    角色名/等级/品质/元素/弧盘/套装——不裁的话缓存文件和 QML JSON 都会被撑爆。
    """
    chars_slim: List[Dict[str, Any]] = []
    for raw in _list(characters):
        if not isinstance(raw, dict):
            continue
        fork = _dict(raw.get("fork"))
        suit = _dict(raw.get("suit"))
        chars_slim.append({
            "id": _as_text(raw.get("id")),
            "name": _as_text(raw.get("name")),
            "alev": _as_int(raw.get("alev")),
            "quality": _as_text(raw.get("quality")),
            "elementType": _as_text(raw.get("elementType")),
            "groupType": _as_text(raw.get("groupType")),
            "awakenLev": _as_int(raw.get("awakenLev")),
            "likeabilitylev": _as_int(raw.get("likeabilitylev")),
            "fork": {"name": _as_text(fork.get("name")), "alev": _as_int(fork.get("alev")),
                     "quality": _as_text(fork.get("quality"))},
            "suit": {"name": _as_text(suit.get("name")),
                     "pieces": len(_list(suit.get("core"))) + len(_list(suit.get("pie")))},
        })
    return {
        "roleHome": _dict(home),
        "characters": chars_slim,
        "achieveProgress": _dict(achievements),
        "areaProgress": _list(areas),
        "realestate": _dict(realestate),
        "vehicles": _dict(vehicles),
    }


def _pick_role_id(cards: Any) -> str:
    """从 getGameRecordCard 里挑异环角色 ID（gameId=1289 或游戏名含「异环」）。"""
    rows = [c for c in _list(cards) if isinstance(c, dict)]
    for card in rows:
        role = _dict(card.get("bindRoleInfo")).get("roleId")
        if not role:
            continue
        gid = _as_int(card.get("gameId"), -1)
        gname = _as_text(card.get("gameName"))
        if gid == NTE_GAME_ID or "异环" in gname or "Neverness" in gname:
            return str(role)
    for card in rows:
        role = _dict(card.get("bindRoleInfo")).get("roleId")
        if role:
            return str(role)
    return ""


def _payload_json(body: Any) -> Any:
    """塔吉多统一响应 {ok, code, data}：code==0 才取 data，否则 None。"""
    if isinstance(body, dict) and body.get("code") == 0 and body.get("data") is not None:
        return body.get("data")
    return None


def fetch_nte_profile(
    token: str,
    deviceid: str,
    uid: str = "0",
    *,
    role_id: str = "",
    phone: str = "",
    password: str = "",
    refresh_token: str = "",
    token_rotated_cb=None,
    with_details: bool = True,
    with_gacha: bool = True,
) -> Dict[str, Any]:
    """查询异环游戏名片并整理成快照。

    凭据与签到同源（tajiduo_sign 段），token 失效由 TajiduoClient 自动
    refreshToken 轮换 / 账密重登。roleHome 是必需项，失败抛 NteDataError；
    其余 6 个分区端点都是 best-effort：单个失败只记 warning，面板对应分区
    显示空态，不影响总览。

    返回 {"ok", "message", "role_id", "role_name", "server_name", "snapshot",
          "warnings"}。调用方（bridge）只把成功结果写缓存。
    """
    token = _as_text(token)
    deviceid = _as_text(deviceid)
    if not token or not deviceid:
        raise NteDataError("缺少塔吉多 Token 或 Device ID，请先在「塔吉多签到」卡片填写")

    client = TajiduoClient(
        token=token, deviceid=deviceid, uid=str(uid or "0"),
        phone=phone or "", password=password or "",
        refresh_token=refresh_token or "", token_rotated_cb=token_rotated_cb,
    )

    role = _as_text(role_id)
    if not role:
        try:
            role = _pick_role_id(client.fetch_game_cards())
        except Exception as exc:  # noqa: BLE001 - 名片接口失败下面会给出明确错误
            LOGGER.warning("[异环名片] 取游戏角色失败：%s", exc)
    if not role:
        raise NteDataError("塔吉多账号未绑定异环角色，请先在塔吉多 App 绑定游戏角色")

    home = client.fetch_role_home(role)
    if not _dict(home):
        raise NteDataError("roleHome 返回空（token 失效或该角色未绑定游戏数据）")

    warnings: List[str] = []
    blocks: Dict[str, Any] = {}

    if with_details:
        for name, path, expect in (
            ("characters", CHARACTERS_PATH, list),
            ("achieveProgress", ACHIEVE_PATH, dict),
            ("areaProgress", AREA_PATH, list),
            ("realestate", REALESTATE_PATH, dict),
            ("vehicles", VEHICLES_PATH, dict),
        ):
            try:
                code, body = client._h5_request("GET", path, query={"roleId": role})
                data = _payload_json(body)
                if isinstance(data, expect):
                    blocks[name] = data
                else:
                    warnings.append(f"{name} 无数据（http={code}）")
            except Exception as exc:  # noqa: BLE001 - 分区失败不影响总览
                LOGGER.warning("[异环名片] %s 查询失败：%s", name, exc)
                warnings.append(f"{name} 查询失败")

    gacha = {}
    if with_gacha:
        try:
            gacha = client.fetch_gacha(role) or {}
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("[异环名片] 抽卡聚合查询失败：%s", exc)
            warnings.append("gacha 查询失败")

    snapshot = build_nte_snapshot(
        home=home,
        characters=blocks.get("characters"),
        achievements=blocks.get("achieveProgress"),
        areas=blocks.get("areaProgress"),
        realestate=blocks.get("realestate"),
        vehicles=blocks.get("vehicles"),
        gacha=gacha,
        warnings=warnings,
    )
    LOGGER.info(
        "[异环名片] 查询完成：%s 角色 %d / 探索 %d 区 / 成就 %s / 抽卡 %d 抽%s",
        snapshot["profile"].get("name") or role,
        snapshot["characters"]["count"], len(snapshot["areas"]["items"]),
        snapshot["achievements"]["count"], snapshot["gacha"]["total_draws"],
        f"（{len(warnings)} 个分区降级）" if warnings else "",
    )
    return {
        "ok": True,
        "message": "",
        "role_id": role,
        "role_name": snapshot["profile"].get("name", ""),
        "server_name": snapshot["profile"].get("server", ""),
        "snapshot": snapshot,
        "warnings": warnings,
    }


def format_nte_profile_report(snapshot: Dict[str, Any]) -> List[str]:
    """把快照压成签到/查询成功提示用的几行摘要（不锁措辞）。"""
    snap = _dict(snapshot)
    prof = _dict(snap.get("profile"))
    chars = _dict(snap.get("characters"))
    ach = _dict(snap.get("achievements"))
    areas = _dict(snap.get("areas"))
    estate = _dict(snap.get("realestate"))
    vehicle = _dict(snap.get("vehicles"))
    gacha = _dict(snap.get("gacha"))
    lines: List[str] = []
    if prof.get("name"):
        lines.append(
            f"角色 {prof.get('name')} · 猎人 Lv.{prof.get('level')} · 鉴定 Lv.{prof.get('world_level')}"
            f" · 大亨 Lv.{prof.get('tycoon_level')}"
        )
    lines.append(
        f"角色 {chars.get('count', 0)} · 成就 {ach.get('count', 0)}/{ach.get('total', 0)}"
        f" · 探索 {areas.get('cur', 0)}/{areas.get('total', 0)}"
    )
    lines.append(
        f"房产 {estate.get('own', 0)}/{estate.get('total', 0)}"
        f" · 载具 {vehicle.get('own', 0)}/{vehicle.get('total', 0)}"
        f" · 抽卡 {gacha.get('total_draws', 0)} 抽 / 金 {gacha.get('total_rares', 0)}"
    )
    return lines
