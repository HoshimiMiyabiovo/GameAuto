"""森空岛（Skland）终末地数据查询客户端 — 走官方 API。

背景
----
项目原本用第三方协议终端 ``end-api.shallow.ink`` 查终末地数据，需要额外到
https://end.shallow.ink/ 注册拿 ``api_key`` / ``framework_token``。配置不全时
bridge 会报「查询失败或缺少必要参数」，这是终末地查询失败的主要原因。

森空岛官方本身就开放了数据接口，而且用的**就是用户已经填好的签到 token**，
不需要任何额外注册。本模块即封装这条路。

端点
----
    GET  /api/v1/game/player/binding           获取绑定的游戏与角色
    GET  /api/v1/game/endfield/card/detail     终末地角色卡片（含任务进度）

    Base: https://zonai.skland.com/api/v1   国服
          https://zonai.skport.com/api/v1   国际服

认证与参数
----------
card/detail 需要三样东西，缺一不可：

    请求头 cred           login() 换到的 cred
    请求头 sk-game-role   形如 ``3_{roleId}_{serverId}``（3 是终末地的 gameId）
    Query                 roleId、serverId

这与项目 ``skendfield_sign.py`` 里签到组装 ``sk-game-role`` 的方式一致。

⚠️ 踩坑：先前照抄 ak-endfield-mcp 用了
``/api/v1/game/player/gameData?uid=``，实测 **404** —— 该路径对终末地不存在。
正确路径以 skland-kit 的 ``getEndfieldDetails`` 为准。

用法
----
    from clients.skendfield_data import fetch_endfield_data
    data = fetch_endfield_data(token, server="cn")
    if data["ok"]:
        print(data["daily"])   # {"current": 80, "total": 100}
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from .skendfield_sign import (
    PLATFORM,
    SERVER_CONFIG,
    VNAME,
    SkEndfieldClient,
    SkEndfieldSignError,
    _request,
)

LOGGER = logging.getLogger("GameAutomation")

# 终末地角色卡片（含任务进度）。与 binding 同在 /api/v1 下。
CARD_DETAIL_PATH = "/api/v1/game/endfield/card/detail"

# 终末地在森空岛的 gameId，用于拼 sk-game-role 头
ENDFIELD_GAME_ID = 3

# 签到日历（GET，无 query）。国服 /api/v1/...，国际服 /web/v1/...——路径直接从
# SERVER_CONFIG 的 sign_url 取，避免两处硬编码打架。
ATTENDANCE_PATH = "/api/v1/game/endfield/attendance"

# zonai 业务码 -> 给人看的下一步动作（官方前端也是这套语义）
_RESPONSE_CODE_HINTS = {
    10000: "登录态可能已过期，请重新从浏览器抓取 Token",
    10001: "需要重新登录森空岛，或该角色未绑定",
    10002: "未登录，请重新填写 Token",
    10003: "签名或本地时间异常，请检查系统时间是否准确",
}

# card/detail 响应里"每日任务"可能出现的容器键
_DAILY_KEYS = (
    "dailyMission", "daily_mission", "daily", "dailies",
    "dailyTask", "daily_task", "dailyTasks", "daily_tasks",
    "task", "tasks", "dailyActivity", "daily_activity",
)
# 进度值键名。前两个是终末地实测字段名（见 skland-kit types/player.ts 的
# EndfieldDetails.dailyMission: { dailyActivation, maxDailyActivation }）
_CURRENT_KEYS = ("dailyActivation", "activation",
                 "current", "cur", "finished", "completed", "done",
                 "completedCount", "completed_count", "value", "progress")
_TOTAL_KEYS = ("maxDailyActivation", "maxActivation", "max_activation",
               "total", "max", "all", "limit",
               "totalCount", "total_count", "target", "need")


def _as_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    """宽松转 int，失败返回 default。"""
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _sign_with_query(sign_token: str, path: str, query: str, body: str = "") -> tuple:
    """生成**带 query** 的接口签名。

    ⚠️ 森空岛的签名字符串顺序是 ``path + query + body + timestamp + header_json``
    （见 skland-kit 的 ``utils/signature.ts``）。而项目
    ``skendfield_sign._generate_sign`` 只拼 ``path + body + timestamp + header``，
    **漏了 query**——签到用的 binding / attendance 都没 query，所以一直没暴露；
    一旦请求带 query（如 card/detail?roleId=..&serverId=..），
    服务端算出的签名就对不上，返回 ``code=10000 请求异常``。

    这里按官方顺序补上 query，其余算法（HMAC-SHA256 → MD5）保持不变。
    """
    t = str(int(time.time()))
    sign_header = {"platform": PLATFORM, "timestamp": t, "dId": "", "vName": VNAME}
    sign_header_str = json.dumps(sign_header, separators=(",", ":"))
    sign_str = path + query + body + t + sign_header_str
    hmac_hex = hmac.new(
        sign_token.encode("utf-8"), sign_str.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    md5_sign = hashlib.md5(hmac_hex.encode("utf-8")).hexdigest()
    return md5_sign, sign_header


def _base_url(server: str) -> str:
    """由 SERVER_CONFIG 推导 zonai 基址，避免硬编码域名。"""
    cfg = SERVER_CONFIG.get(server) or SERVER_CONFIG["cn"]
    bind_url = cfg["bind_url"]                       # https://zonai.skland.com/api/v1/game/player/binding
    parsed = urlparse(bind_url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _extract_role(binding: Dict[str, Any]) -> tuple[str, str]:
    """从绑定信息里取 (roleId, serverId)。

    card/detail 用 roleId + serverId 定位角色（不是 uid）。
    结构与 ``skendfield_sign.do_sign`` 里取角色的方式保持一致：
    优先 defaultRole，其次 roles[0]。
    """
    if not isinstance(binding, dict):
        return "", ""
    default_role = binding.get("defaultRole") or {}
    if not default_role:
        roles = binding.get("roles") or []
        if roles and isinstance(roles[0], dict):
            default_role = roles[0]
    role_id = str(default_role.get("roleId") or "").strip()
    server_id = str(default_role.get("serverId") or "").strip()
    return role_id, server_id


def _pick_daily(raw_data: Dict[str, Any]) -> Optional[Dict[str, int]]:
    """从 card/detail 响应里提取每日任务进度 {current, total}。"""
    if not isinstance(raw_data, dict):
        return None

    # 依次尝试：顶层 → detail 子层 → data 子层，每层再找 daily 类容器
    # （skland-kit 的 getEndfieldDetails 声明返回 { detail: EndfieldDetails }，
    #  实际接口的 data 可能直接就是 EndfieldDetails，两种都要覆盖）
    containers: List[Any] = [raw_data]
    for layer_key in ("detail", "data"):
        layer = raw_data.get(layer_key)
        if isinstance(layer, dict):
            containers.append(layer)
            for key in _DAILY_KEYS:
                if isinstance(layer.get(key), dict):
                    containers.append(layer[key])
    for key in _DAILY_KEYS:
        if isinstance(raw_data.get(key), dict):
            containers.append(raw_data[key])

    for container in containers:
        if not isinstance(container, dict):
            continue
        current = None
        total = None
        for key in _CURRENT_KEYS:
            current = _as_int(container.get(key))
            if current is not None:
                break
        for key in _TOTAL_KEYS:
            total = _as_int(container.get(key))
            if total is not None:
                break
        if current is not None or total is not None:
            return {"current": current or 0, "total": total or 0}

    return None


def _unwrap(raw_data: Dict[str, Any]) -> Dict[str, Any]:
    """取真正的详情层：接口可能直接在 data 上，也可能包一层 detail。"""
    if not isinstance(raw_data, dict):
        return {}
    detail = raw_data.get("detail")
    if isinstance(detail, dict):
        return detail
    return raw_data


def _extract_extras(raw_data: Dict[str, Any]) -> Dict[str, Any]:
    """从 card/detail 里提取除每日活跃外的常用展示字段。

    字段结构依据 skland-kit ``types/player.ts`` 的 ``EndfieldDetails``。
    """
    d = _unwrap(raw_data)
    if not d:
        return {}

    extras: Dict[str, Any] = {}

    base = d.get("base") if isinstance(d.get("base"), dict) else {}
    if base.get("name"):
        extras["role_name"] = str(base["name"])
    if base.get("level") is not None:
        extras["level"] = _as_int(base.get("level"))
    if base.get("worldLevel") is not None:
        extras["world_level"] = _as_int(base.get("worldLevel"))
    if base.get("serverName"):
        extras["server_name"] = str(base["serverName"])
    if base.get("charNum") is not None:
        extras["char_num"] = _as_int(base.get("charNum"))
    main_mission = base.get("mainMission")
    if isinstance(main_mission, dict) and main_mission.get("description"):
        extras["main_mission"] = str(main_mission["description"])

    # 体力：真实 API 里 dungeon 是 detail 的直接子对象（dict），
    # 形如 {curStamina, maxStamina, maxTs}（与 skland-kit types/player.ts 一致）。
    # 旧假设放在 domain[].dungeon 里，这里两者都兼容。
    dungeon = d.get("dungeon") if isinstance(d.get("dungeon"), dict) else {}
    if dungeon.get("curStamina") is not None:
        extras["stamina"] = _as_int(dungeon.get("curStamina"))
        extras["max_stamina"] = _as_int(dungeon.get("maxStamina"))
        extras["stamina_recover_ts"] = dungeon.get("maxTs")
    else:
        domains = d.get("domain") if isinstance(d.get("domain"), list) else []
        for dm in domains:
            if not isinstance(dm, dict):
                continue
            dg = dm.get("dungeon")
            if isinstance(dg, dict) and dg.get("curStamina") is not None:
                extras["stamina"] = _as_int(dg.get("curStamina"))
                extras["max_stamina"] = _as_int(dg.get("maxStamina"))
                extras["stamina_recover_ts"] = dg.get("maxTs")
                break

    bp = d.get("bpSystem") if isinstance(d.get("bpSystem"), dict) else {}
    if bp.get("curLevel") is not None:
        extras["bp_level"] = _as_int(bp.get("curLevel"))
        extras["bp_max_level"] = _as_int(bp.get("maxLevel"))

    achieve = d.get("achieve") if isinstance(d.get("achieve"), dict) else {}
    if achieve.get("count") is not None:
        extras["achieve_count"] = _as_int(achieve.get("count"))

    return extras



# ── 展示快照 ─────────────────────────────────────────────────────────
# 背景（2026-12-12）：card/detail 一次就返回了 detail 下 17 个块（base / chars /
# achieve / spaceShip / domain / dungeon / bpSystem / dailyMission / weeklyMission /
# credit / warEchoes / indieHard ...），旧 UI 只挑了 5 个数展示，用户反馈"信息量太少"。
#
# build_endfield_snapshot() 把这些块整理成 **可直接渲染** 的结构：中文字段名、百分比、
# 本地时间串都在这里算好，QML 只做 Repeater 铺格子。这样"取数 + 百分比 + 时间格式化"
# 只有一份实现，也能在没有 Qt 的环境里单测（tests/suite_endfield_skland_snapshot_*）。
#
# 约定：
#   * 结构缺失一律降级为 None / [] / 0，不抛异常——官方随时可能加字段或改拼写；
#   * 原始秒级时间戳保留（QML 可能要倒计时），另给 *_text 的本地时间串给人看；
#   * 不在快照里编造游戏专有名词（例如帝江号舱室名），接口没给的就不猜。

_ROOM_LABEL = "舱室"

_TONE_OK = "ok"
_TONE_WARN = "warn"
_TONE_INFO = "info"
_TONE_MUTED = "muted"

# 地区建设的采集项：接口在 levels[] 里给 {count,total}，在 collections[] 里只有 count。
# 只认 levels[]（有 total 才能画进度条），键名按实测响应固定。
_COLLECTION_LABELS = (
    ("trchestCount", "宝箱"),
    ("puzzleCount", "谜题"),
    ("blackboxCount", "黑匣"),
    ("trstarCount", "星标"),
    ("equipTrchestCount", "装备箱"),
)


def _pct(cur: Any, total: Any) -> Optional[float]:
    """百分比（0~100，1 位小数）。total 不可用或 <=0 时返回 None（而不是 0）。"""
    c = _as_int(cur) or 0
    t = _as_int(total) or 0
    if t <= 0:
        return None
    return round(max(0.0, min(100.0, c / t * 100.0)), 1)


def _ts_text(ts: Any, fmt: str = "%m-%d %H:%M") -> str:
    """秒级时间戳 -> 本地时间串。0/空/非法都返回空串。

    坑：card/detail 用 maxTs = 0 表示"体力已满、没有恢复截止时间"，
    所以 0 必须当"无"处理，不能当 1970 年格式化出来。
    """
    n = _as_int(ts)
    if not n or n <= 0:
        return ""
    try:
        return time.strftime(fmt, time.localtime(n))
    except (OSError, ValueError, OverflowError):
        return ""


def _duration_text(seconds: Any) -> str:
    """秒 -> "3天2小时" / "1小时23分" / "12分" / "不足1分"。"""
    sec = _as_int(seconds) or 0
    if sec <= 0:
        return ""
    if sec < 60:
        return "不足1分"
    minutes = sec // 60
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}天{hours}小时"
    if hours:
        return f"{hours}小时{minutes}分"
    return f"{minutes}分"


def _pair(cur: Any, total: Any) -> Dict[str, Any]:
    """把 count/total 归一成 {cur,total,pct}。"""
    c = _as_int(cur) or 0
    t = _as_int(total) or 0
    return {"cur": c, "total": t, "pct": _pct(c, t)}


def _metric(key: str, label: str, value: str, sub: str = "",
            pct: Optional[float] = None, tone: str = _TONE_INFO) -> Dict[str, Any]:
    """概览页的一张指标卡（QML 直接 Repeater 渲染）。"""
    return {"key": key, "label": label, "value": value, "sub": sub,
            "pct": pct, "tone": tone}


def _profile_section(detail: Dict[str, Any]) -> Dict[str, Any]:
    """base 块：昵称/等级/世界等级/干员数/武器数/档案数/主线。"""
    base = detail.get("base") if isinstance(detail.get("base"), dict) else {}
    mission = base.get("mainMission") if isinstance(base.get("mainMission"), dict) else {}
    return {
        "name": str(base.get("name") or ""),
        "role_id": str(base.get("roleId") or ""),
        "level": _as_int(base.get("level")),
        "world_level": _as_int(base.get("worldLevel")),
        "exp": _as_int(base.get("exp")),
        "avatar": str(base.get("avatarUrl") or ""),
        "server": str(base.get("serverName") or ""),
        "created_text": _ts_text(base.get("createTime"), "%Y-%m-%d"),
        "last_login_text": _ts_text(base.get("lastLoginTime")),
        "char_num": _as_int(base.get("charNum")),
        "weapon_num": _as_int(base.get("weaponNum")),
        "doc_num": _as_int(base.get("docNum")),
        "main_mission": str(mission.get("description") or ""),
    }


def _stamina_block(detail: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """体力：dungeon 是 detail 的直接子对象，形如 {curStamina,maxStamina,maxTs}。

    旧版曾假设在 domain[].dungeon 里（那是错的，留着兼容以防老服务端）。
    maxTs 是"回满时刻"，已满时接口给 0。
    """
    dungeon = detail.get("dungeon") if isinstance(detail.get("dungeon"), dict) else {}
    if not dungeon:
        for dm in detail.get("domain") or []:
            if isinstance(dm, dict) and isinstance(dm.get("dungeon"), dict):
                dungeon = dm["dungeon"]
                break
    cur = _as_int(dungeon.get("curStamina"))
    total = _as_int(dungeon.get("maxStamina"))
    if cur is None and total is None:
        return None

    recover_ts = _as_int(dungeon.get("maxTs")) or 0
    now = _as_int(detail.get("currentTs")) or int(time.time())
    full = bool(total and cur is not None and cur >= total)
    recover_text = ""
    if not full and recover_ts > now:
        recover_text = _duration_text(recover_ts - now)
    return {
        "cur": cur or 0,
        "total": total or 0,
        "pct": _pct(cur or 0, total or 0),
        "full": full,
        "recover_ts": recover_ts,
        "recover_text": recover_text,
    }


def _chars_section(detail: Dict[str, Any]) -> Dict[str, Any]:
    """chars 块：干员的练度（等级/精英化/潜能/武器）+ 稀有度分布。

    条目只保留展示需要的字段——charData 里有技能/天赋全文（整包响应 1.2MB），
    塞进快照会让每次刷新都搬一遍几 MB 的字符串。
    """
    raw_chars = detail.get("chars") if isinstance(detail.get("chars"), list) else []
    items: List[Dict[str, Any]] = []
    rarity_counts: Dict[int, int] = {}
    level_sum = 0
    level_n = 0
    max_evolve = 0
    for entry in raw_chars:
        if not isinstance(entry, dict):
            continue
        char_data = entry.get("charData") if isinstance(entry.get("charData"), dict) else {}
        weapon = entry.get("weapon") if isinstance(entry.get("weapon"), dict) else {}
        weapon_data = weapon.get("weaponData") if isinstance(weapon.get("weaponData"), dict) else {}
        rarity = _as_int((char_data.get("rarity") or {}).get("value"))
        level = _as_int(entry.get("level"))
        evolve = _as_int(entry.get("evolvePhase"))
        if rarity is not None:
            rarity_counts[rarity] = rarity_counts.get(rarity, 0) + 1
        if level:
            level_sum += level
            level_n += 1
        if evolve:
            max_evolve = max(max_evolve, evolve)
        items.append({
            "name": str(char_data.get("name") or ""),
            "rarity": rarity,
            "level": level or 0,
            "evolve": evolve or 0,
            "potential": _as_int(entry.get("potentialLevel")) or 0,
            "profession": str((char_data.get("profession") or {}).get("value") or ""),
            "property": str((char_data.get("property") or {}).get("value") or ""),
            "weapon": str(weapon_data.get("name") or ""),
            "weapon_level": _as_int(weapon.get("level")) or 0,
            "weapon_rarity": _as_int((weapon_data.get("rarity") or {}).get("value")),
            "avatar": str(char_data.get("avatarSqUrl") or char_data.get("avatarRtUrl") or ""),
            "owned_text": _ts_text(entry.get("ownTs"), "%Y-%m-%d"),
        })
    # 高稀有度/高练度排前面：列表默认视线第一条就是最强角色
    items.sort(key=lambda it: (-(it["rarity"] or 0), -it["level"], -it["evolve"], it["name"]))
    return {
        "count": len(items),
        "items": items,
        "rarity": [{"label": f"{r}★", "value": r, "count": rarity_counts[r]}
                   for r in sorted(rarity_counts, reverse=True)],
        "avg_level": round(level_sum / level_n, 1) if level_n else None,
        "max_evolve": max_evolve,
        "elite_num": sum(1 for it in items if max_evolve and it["evolve"] >= max_evolve),
    }


# 能从干员条目里反推 chr_xxx 代号的字段：
#   talent.attrNodes          ["chr_0026_lastrite_3", ...]
#   talent.latestPassiveSkillNodes / latestFactorySkillNodes / latestSpaceshipSkillNodes
#   charData.{abilityTalents,combatTalents,cultivationTalents}[].id
# 这几处都是 "<charId>_<后缀>" 形式，所以"房间里的 charId 是某条节点的前缀"即可认领。
_SPACE_CHAR_NODE_KEYS = (
    "attrNodes", "latestPassiveSkillNodes",
    "latestFactorySkillNodes", "latestSpaceshipSkillNodes",
)
_SPACE_CHAR_TABLE_KEYS = ("abilityTalents", "combatTalents", "cultivationTalents")


def _char_reference_texts(entry: Dict[str, Any]) -> List[str]:
    """收集干员条目里所有可能带 chr_xxx 代号的字符串（天赋/技能节点 id）。"""
    texts: List[str] = []
    talent = entry.get("talent") if isinstance(entry.get("talent"), dict) else {}
    for key in _SPACE_CHAR_NODE_KEYS:
        values = talent.get(key)
        if isinstance(values, list):
            texts.extend(str(v) for v in values if v)
    char_data = entry.get("charData") if isinstance(entry.get("charData"), dict) else {}
    for key in _SPACE_CHAR_TABLE_KEYS:
        rows = char_data.get(key)
        if isinstance(rows, list):
            texts.extend(str(row["id"]) for row in rows
                         if isinstance(row, dict) and row.get("id"))
    return texts


def _resolve_space_char_names(detail: Dict[str, Any], char_ids: List[str]) -> Dict[str, str]:
    """帝江号舱室里的 charId -> 中文名。

    接口的 spaceShip.rooms[].chars[] 只给 charId（如 chr_0005_chen）+ 头像，
    但同一个响应里的 detail.chars[] 带着该干员的技能/天赋节点 id（chr_0005_chen_2
    这类），于是可以按"节点 id 以 charId + '_' 开头"反查名字——**不用维护
    id->名 的静态表**，新干员进池也自动认得。

    Args:
        detail: card/detail 的 detail 层
        char_ids: 舱室里出现的 charId（可重复）

    Returns:
        {charId: name}；认不出来的 id 不出现在结果里（调用方按"未知干员"处理）。
    """
    pending = [cid for cid in dict.fromkeys(char_ids) if cid]
    if not pending:
        return {}
    resolved: Dict[str, str] = {}
    for entry in detail.get("chars") or []:
        if not isinstance(entry, dict) or not pending:
            continue
        char_data = entry.get("charData") if isinstance(entry.get("charData"), dict) else {}
        name = str(char_data.get("name") or "")
        if not name:
            continue
        texts = _char_reference_texts(entry)
        if not texts:
            continue
        for char_id in list(pending):
            # 只认 "完全相等" 或 "charId_后缀"：避免 chr_0005_chen 误吞 chr_0005_chen2
            if any(text == char_id or text.startswith(char_id + "_") for text in texts):
                resolved[char_id] = name
                pending.remove(char_id)
    return resolved


def _spaceship_section(detail: Dict[str, Any]) -> Dict[str, Any]:
    """spaceShip 块（帝江号）：舱室等级 + 派驻干员（头像与名字）。

    名字来自 _resolve_space_char_names 的节点反查（见其 docstring），不再只是
    "派驻 3 人"。认不出的 charId 记到 unknown 里，UI 显示"未知干员"，
    绝不按顺序猜人。
    """
    block = detail.get("spaceShip") if isinstance(detail.get("spaceShip"), dict) else {}
    rooms_raw = block.get("rooms") if isinstance(block.get("rooms"), list) else []

    ids_in_rooms: List[str] = []
    for room in rooms_raw:
        if isinstance(room, dict):
            for char in room.get("chars") or []:
                if isinstance(char, dict) and char.get("charId"):
                    ids_in_rooms.append(str(char["charId"]))
    name_map = _resolve_space_char_names(detail, ids_in_rooms)

    rooms: List[Dict[str, Any]] = []
    char_total = 0
    unknown: List[str] = []
    for index, room in enumerate(rooms_raw, start=1):
        if not isinstance(room, dict):
            continue
        chars = room.get("chars") if isinstance(room.get("chars"), list) else []
        char_total += len(chars)
        names: List[str] = []
        for char in chars:
            if not isinstance(char, dict):
                continue
            char_id = str(char.get("charId") or "")
            name = name_map.get(char_id)
            if not name and char_id:
                unknown.append(char_id)
            names.append(name or "未知干员")
        rooms.append({
            "title": f"{_ROOM_LABEL} {index}",
            "type": _as_int(room.get("type")),
            "level": _as_int(room.get("level")),
            "char_count": len(chars),
            "chars": names,
            "avatars": [str(c.get("avatarUrl") or "") for c in chars
                        if isinstance(c, dict) and c.get("avatarUrl")][:4],
        })
    return {"rooms": rooms, "room_count": len(rooms), "char_count": char_total,
            "unknown_ids": list(dict.fromkeys(unknown))}


def _domain_section(detail: Dict[str, Any]) -> List[Dict[str, Any]]:
    """domain 块（地区建设）：地区等级 + 各据点资金 + 采集/探索进度。

    levels[] 给每张地图的 {count,total}，collections[] 只有 count 没有 total
    （画不了进度条），所以只认 levels[]，再按地区汇总。
    """
    domains: List[Dict[str, Any]] = []
    for dm in detail.get("domain") or []:
        if not isinstance(dm, dict):
            continue
        settlements: List[Dict[str, Any]] = []
        for st in dm.get("settlements") or []:
            if not isinstance(st, dict):
                continue
            money = _as_int(st.get("remainMoney")) or 0
            money_max = _as_int(st.get("moneyMax")) or 0
            settlements.append({
                "name": str(st.get("name") or ""),
                "level": _as_int(st.get("level")),
                "money": money,
                "money_max": money_max,
                "money_pct": _pct(money, money_max),
                "max_level": bool(st.get("isFinalMaxLevel")),
            })

        totals = {key: [0, 0] for key, _label in _COLLECTION_LABELS}
        maps: List[Dict[str, Any]] = []
        for lv in dm.get("levels") or []:
            if not isinstance(lv, dict):
                continue
            parts: List[Dict[str, Any]] = []
            for key, label in _COLLECTION_LABELS:
                node = lv.get(key) if isinstance(lv.get(key), dict) else {}
                cur = _as_int(node.get("count")) or 0
                total = _as_int(node.get("total")) or 0
                if total <= 0:
                    continue
                totals[key][0] += cur
                totals[key][1] += total
                parts.append({"key": key, "label": label, "cur": cur,
                              "total": total, "pct": _pct(cur, total)})
            if parts:
                maps.append({"name": str(lv.get("name") or lv.get("levelId") or ""),
                             "parts": parts})

        explore: List[Dict[str, Any]] = []
        for key, label in _COLLECTION_LABELS:
            cur, total = totals[key]
            if total <= 0:
                continue
            explore.append({"key": key, "label": label, "cur": cur,
                            "total": total, "pct": _pct(cur, total)})

        # 空壳（没有名字/据点/进度，常见于官方临时下发 {}）直接丢掉，
        # 否则 UI 会渲染出一张"地区 无数据"的空卡
        if not settlements and not explore and not maps and not dm.get("name"):
            continue
        domains.append({
            "name": str(dm.get("name") or dm.get("domainId") or ""),
            "level": _as_int(dm.get("level")),
            "settlements": settlements,
            "explore": explore,
            "maps": maps,
        })
    return domains


def _achieve_section(detail: Dict[str, Any]) -> Dict[str, Any]:
    """achieve 块：奖章总数、分类分布、最近获得、镀层数量。

    接口没有"成就总数（含未获得）"，只有已获得列表，所以不给百分比。
    """
    block = detail.get("achieve") if isinstance(detail.get("achieve"), dict) else {}
    medals_raw = block.get("achieveMedals") if isinstance(block.get("achieveMedals"), list) else []
    categories: Dict[str, int] = {}
    recent: List[Dict[str, Any]] = []
    plated = 0
    for medal in medals_raw:
        if not isinstance(medal, dict):
            continue
        data = medal.get("achievementData") if isinstance(medal.get("achievementData"), dict) else {}
        cate = str(data.get("cateName") or "其他")
        categories[cate] = categories.get(cate, 0) + 1
        if medal.get("isPlated"):
            plated += 1
        ts = _as_int(medal.get("obtainTs")) or 0
        recent.append({
            "name": str(data.get("name") or ""),
            "cate": cate,
            "ts": ts,
            "date": _ts_text(ts, "%Y-%m-%d"),
        })
    recent.sort(key=lambda it: -it["ts"])
    return {
        "count": _as_int(block.get("count")) or len(medals_raw),
        "medal_count": len(medals_raw),
        "categories": [{"name": name, "count": count}
                       for name, count in sorted(categories.items(), key=lambda kv: -kv[1])],
        "recent": recent[:8],
        "plated": plated,
    }


def _season_section(detail: Dict[str, Any]) -> Dict[str, Any]:
    """warEchoes（战争回响赛季）/ indieHard（独立硬核挑战）/ crisisContract。

    warEchoes.seasons[0] 是当季，seasons[0].weeks[0] 是当周；indieHardGroups 里
    dungeonGroups[].dungeons[] 才是具体关卡，isPass 标记通关。
    """
    war = detail.get("warEchoes") if isinstance(detail.get("warEchoes"), dict) else {}
    seasons: List[Dict[str, Any]] = []
    for season in war.get("seasons") or []:
        if not isinstance(season, dict):
            continue
        weeks = season.get("weeks") if isinstance(season.get("weeks"), list) else []
        week = weeks[0] if weeks and isinstance(weeks[0], dict) else {}
        groups = [str(g.get("name") or "") for g in (week.get("dungeonGroups") or [])
                  if isinstance(g, dict) and g.get("name")]
        seasons.append({
            "name": str(season.get("name") or ""),
            "stars": _as_int(season.get("stars")) or 0,
            "week": str(week.get("name") or ""),
            "week_stars": _as_int(week.get("stars")) or 0,
            "groups": groups,
            "end_text": _ts_text(season.get("endTs"), "%m-%d"),
            "all_plus": bool(season.get("allPlusTasks")),
        })

    indie: List[Dict[str, Any]] = []
    indie_block = detail.get("indieHard") if isinstance(detail.get("indieHard"), dict) else {}
    for group in indie_block.get("indieHardGroups") or []:
        if not isinstance(group, dict):
            continue
        passes: List[bool] = []
        for dg in group.get("dungeonGroups") or []:
            if not isinstance(dg, dict):
                continue
            for dungeon in dg.get("dungeons") or []:
                if isinstance(dungeon, dict):
                    passes.append(bool(dungeon.get("isPass")))
        indie.append({
            "name": str(group.get("name") or ""),
            "activity": str(group.get("activityName") or ""),
            "in_activity": bool(group.get("isInActivity")),
            "passed": sum(1 for ok in passes if ok),
            "total": len(passes),
            "end_text": _ts_text(group.get("activityEndTs"), "%m-%d %H:%M"),
        })

    crisis: List[Dict[str, Any]] = []
    for item in detail.get("crisisContract") or []:
        if isinstance(item, dict):
            crisis.append({
                "name": str(item.get("name") or ""),
                "level": _as_int(item.get("level")) or 0,
            })
    return {"seasons": seasons, "indie": indie, "crisis": crisis}


def _attendance_section(attendance: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """签到日历（/game/endfield/attendance）：今日签到状态 + 已签天数 + 逐日标记。

    实测字段：data.hasToday（今天签没签）、data.calendar[{awardId,available,done}]、
    data.resourceInfoMap{awardId:{name,count,icon}}（奖励名与数量靠它翻译）。

    奖励名只按"日历前缀全 done"推断：实测日历是按天顺序推进的（前 N 格 true、
    后面 false），所以第 cycle_done 格就是"最近领到的奖励"，下一格是明天的。
    前缀一旦不连续（官方改结构/补签），就不猜，直接留空。
    """
    data = attendance.get("data") if isinstance(attendance, dict) else None
    data = data if isinstance(data, dict) else {}
    calendar = [item for item in (data.get("calendar") or []) if isinstance(item, dict)]
    marks = [bool(item.get("done")) for item in calendar]
    done_count = sum(1 for ok in marks if ok)
    prefix_done = marks[:done_count] == [True] * done_count

    rewards = data.get("resourceInfoMap") if isinstance(data.get("resourceInfoMap"), dict) else {}

    def _reward_text(index: int) -> str:
        """第 index 格的奖励文案（"中级作战记录 ×3"），拿不到返回空串。"""
        if not prefix_done or index < 0 or index >= len(calendar):
            return ""
        award_id = str(calendar[index].get("awardId") or "")
        info = rewards.get(award_id) if isinstance(rewards.get(award_id), dict) else {}
        name = str(info.get("name") or "")
        if not name:
            return ""
        count = _as_int(info.get("count")) or 0
        return f"{name} ×{count}" if count else name

    return {
        "has_today": bool(data.get("hasToday")),
        "cycle_done": done_count,
        "cycle_total": len(marks),
        "marks": marks,
        "latest_reward": _reward_text(done_count - 1),
        "next_reward": _reward_text(done_count),
        "ok": isinstance(attendance, dict) and _as_int(attendance.get("code")) == 0,
    }


def build_endfield_snapshot(
    raw_data: Dict[str, Any],
    attendance: Optional[Dict[str, Any]] = None,
    sign: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """把 card/detail 的 data 整理成 UI 可直接渲染的快照。

    Args:
        raw_data: card/detail 响应里的 data（接口可能包一层 detail，两种都认）
        attendance: 可选，签到日历响应（/game/endfield/attendance 的整个响应）
        sign: 可选，本地记录的签到状态 {date,status,message}

    Returns:
        关键键：profile / metrics / stamina / chars / spaceship / domains /
        achieve / season / attendance / sign。

    失败模式：任何字段缺失都只让对应子块降级（空列表/None），本函数不抛异常。
    """
    detail = _unwrap(raw_data) or {}
    profile = _profile_section(detail)
    stamina = _stamina_block(detail)
    chars = _chars_section(detail)
    achieve = _achieve_section(detail)
    season = _season_section(detail)

    daily_block = detail.get("dailyMission") if isinstance(detail.get("dailyMission"), dict) else {}
    daily = _pair(daily_block.get("dailyActivation"), daily_block.get("maxDailyActivation"))
    weekly_block = detail.get("weeklyMission") if isinstance(detail.get("weeklyMission"), dict) else {}
    weekly = _pair(weekly_block.get("score"), weekly_block.get("total"))
    bp_block = detail.get("bpSystem") if isinstance(detail.get("bpSystem"), dict) else {}
    credit_block = detail.get("credit") if isinstance(detail.get("credit"), dict) else {}
    credit_ts = _as_int(credit_block.get("nextRefreshTs")) or 0

    # 指标卡（概览页）——顺序就是 UI 上的顺序，从"今天做没做完"到"账号体量"
    metrics: List[Dict[str, Any]] = []
    if daily["total"]:
        done = daily["cur"] >= daily["total"]
        metrics.append(_metric("daily", "每日活跃",
                               f"{daily['cur']} / {daily['total']}",
                               "已完成" if done else "未完成",
                               daily["pct"], _TONE_OK if done else _TONE_WARN))
    if weekly["total"]:
        # 完成度取整：60.0% 这种小数对周常进度没有信息量
        metrics.append(_metric("weekly", "本周任务",
                               f"{weekly['cur']} / {weekly['total']}",
                               f"完成 {round(weekly['pct'] or 0)}%",
                               weekly["pct"], _TONE_INFO))
    if stamina:
        stamina_sub = "已满" if stamina["full"] else (
            f"{stamina['recover_text']}后回满" if stamina["recover_text"] else "恢复中")
        metrics.append(_metric("stamina", "体力",
                               f"{stamina['cur']} / {stamina['total']}",
                               stamina_sub, stamina["pct"],
                               _TONE_OK if stamina["full"] else _TONE_WARN))
    bp_level = _as_int(bp_block.get("curLevel"))
    bp_max = _as_int(bp_block.get("maxLevel"))
    if bp_level is not None:
        metrics.append(_metric("battle_pass", "电台等级",
                               f"{bp_level} / {bp_max}" if bp_max else str(bp_level),
                               "通行证", _pct(bp_level, bp_max), _TONE_INFO))
    if credit_block:
        credit_cur = _as_int(credit_block.get("count")) or 0
        credit_total = _as_int(credit_block.get("total")) or 0
        has_today = bool(credit_block.get("hasToday"))
        if has_today:
            credit_sub = "今日已领"
        elif credit_ts:
            credit_sub = f"{_ts_text(credit_ts, '%m-%d %H:%M')} 刷新"
        else:
            credit_sub = "待领取"
        metrics.append(_metric("credit", "信用点",
                               f"{credit_cur} / {credit_total}",
                               credit_sub, _pct(credit_cur, credit_total),
                               _TONE_OK if has_today else _TONE_WARN))
    if achieve["count"]:
        metrics.append(_metric("achieve", "成就", str(achieve["count"]),
                               f"{len(achieve['categories'])} 类奖章", None, _TONE_INFO))
    if profile["char_num"] is not None:
        sub_parts = []
        if profile["weapon_num"] is not None:
            sub_parts.append(f"武器 {profile['weapon_num']}")
        if profile["doc_num"] is not None:
            sub_parts.append(f"档案 {profile['doc_num']}")
        metrics.append(_metric("chars", "干员", str(profile["char_num"]),
                               " · ".join(sub_parts), None, _TONE_INFO))
    if profile["world_level"] is not None:
        metrics.append(_metric("world", "世界等级", f"Lv.{profile['world_level']}",
                               f"等级 {profile['level']}" if profile["level"] else "",
                               None, _TONE_MUTED))

    return {
        "generated_ts": _as_int(detail.get("currentTs")) or 0,
        "generated_text": _ts_text(detail.get("currentTs")),
        "profile": profile,
        "metrics": metrics,
        "stamina": stamina,
        "daily": daily,
        "weekly": weekly,
        "battle_pass": {"cur": bp_level or 0, "total": bp_max or 0,
                        "pct": _pct(bp_level or 0, bp_max or 0)},
        "credit": {"cur": _as_int(credit_block.get("count")) or 0,
                   "total": _as_int(credit_block.get("total")) or 0,
                   "has_today": bool(credit_block.get("hasToday")),
                   "next_refresh_ts": credit_ts,
                   "next_refresh_text": _ts_text(credit_ts)},
        "chars": chars,
        "spaceship": _spaceship_section(detail),
        "domains": _domain_section(detail),
        "achieve": achieve,
        "season": season,
        "attendance": _attendance_section(attendance),
        "sign": dict(sign or {}),
    }


def _attendance_path(server: str) -> str:
    """签到日历的 path（按服务端取，国际服在 /web/v1 下）。"""
    cfg = SERVER_CONFIG.get(server) or SERVER_CONFIG["cn"]
    return urlparse(cfg["sign_url"]).path or ATTENDANCE_PATH


def _fetch_attendance(
    client: "SkEndfieldClient", role_id: str, server_id: str, server: str,
) -> Optional[Dict[str, Any]]:
    """拉签到日历（GET attendance，无 query）。

    它只用于"本期签到进度"展示，属于锦上添花：请求失败/返回非 0 一律返回 None，
    绝不让它把 card/detail 的成功结果拖成失败（用户看到主数据比看到签到格子重要）。
    """
    client_any = client
    path = _attendance_path(server)
    # 无 query 的 GET，签名串里 query 段为空串
    sign, sign_header = _sign_with_query(client_any._sign_token, path, "")
    headers = {
        "cred": client_any._cred,
        "platform": sign_header["platform"],
        "vName": sign_header["vName"],
        "timestamp": sign_header["timestamp"],
        "sign": sign,
        "sk-game-role": f"{ENDFIELD_GAME_ID}_{role_id}_{server_id}",
        "x-requested-with": "com.hypergryph.skland",
    }
    url = f"{_base_url(server)}{path}"
    try:
        resp = _request("GET", url, headers=headers)
    except Exception as exc:  # noqa: BLE001 - 网络/HTTP 异常都只降级，不冒泡
        LOGGER.info("[森空岛数据] 签到日历请求失败（忽略该块）: %s", exc)
        return None
    if not isinstance(resp, dict) or resp.get("code") != 0:
        LOGGER.info("[森空岛数据] 签到日历返回异常（忽略该块）: %s",
                    resp.get("message") if isinstance(resp, dict) else resp)
        return None
    return resp


# card/detail 里体积大、UI 用不到的字段：技能/天赋长描述、等级参数表、武器介绍。
# 这些字段占了整包响应（1.2MB）的大头，但"原始数据"面板只需要看键结构。
_RAW_SKILL_DROP = ("desc", "descParams", "descLevelParams", "descs", "forms")
_RAW_TALENT_DROP = ("desc", "descParams")


def slim_card_detail_raw(raw: Dict[str, Any]) -> Dict[str, Any]:
    """裁掉 card/detail 原始响应里的大段文案，保留结构供"原始数据"排查。

    为什么要裁：整包 1.2MB（28 名干员 × 4 技能 × 12 级参数表），既写磁盘缓存又
    整包 JSON.stringify 给 QML，刷新一次就是几 MB 的拷贝；裁完约 1/10，键名不变。

    Args:
        raw: card/detail 的 data（不是整个响应）

    Returns:
        新的 dict（不改入参）；非预期结构原样返回，不抛异常。
    """
    if not isinstance(raw, dict):
        return raw
    detail = raw.get("detail") if isinstance(raw.get("detail"), dict) else raw
    chars = detail.get("chars") if isinstance(detail.get("chars"), list) else None
    if not isinstance(chars, list):
        return raw

    slim_chars: List[Any] = []
    for entry in chars:
        if not isinstance(entry, dict):
            slim_chars.append(entry)
            continue
        slim_entry = dict(entry)
        char_data = entry.get("charData") if isinstance(entry.get("charData"), dict) else None
        if isinstance(char_data, dict):
            slim_data = dict(char_data)
            for field in ("skills", "abilityTalents", "combatTalents", "cultivationTalents"):
                rows = slim_data.get(field)
                if isinstance(rows, list):
                    slim_data[field] = [
                        {k: v for k, v in row.items()
                         if k not in _RAW_SKILL_DROP and k not in _RAW_TALENT_DROP}
                        if isinstance(row, dict) else row
                        for row in rows
                    ]
            slim_entry["charData"] = slim_data
        weapon = entry.get("weapon") if isinstance(entry.get("weapon"), dict) else None
        if isinstance(weapon, dict):
            slim_weapon = dict(weapon)
            weapon_data = weapon.get("weaponData") if isinstance(weapon.get("weaponData"), dict) else None
            if isinstance(weapon_data, dict):
                slim_weapon["weaponData"] = {
                    k: v for k, v in weapon_data.items()
                    if k not in ("description", "function")
                }
            slim_entry["weapon"] = slim_weapon
        slim_chars.append(slim_entry)

    slim_detail = dict(detail)
    slim_detail["chars"] = slim_chars
    if detail is raw:
        return slim_detail
    slim_raw = dict(raw)
    slim_raw["detail"] = slim_detail
    return slim_raw


def fetch_endfield_data(
    token: str, server: str = "cn", with_attendance: bool = False,
) -> Dict[str, Any]:
    """查询终末地每日数据（走森空岛官方 API）。

    Args:
        token: 森空岛 token，即签到用的那个
               （web-api.skland.com/account/info/hg 返回的 data.content）
        server: "cn" | "global"
        with_attendance: 是否额外拉一次签到日历（多一次请求，GUI 展示签到进度用；
               每日检查/定时任务不需要，默认关闭）

    Returns:
        {
            "ok": bool,
            "uid": str,
            "role_name": str,
            "server_name": str,
            "daily": {"current": int, "total": int} | None,
            "extras": dict,       # 便笺摘要（体力/电台/成就/干员数/主线…）
            "snapshot": dict,     # 展示快照（build_endfield_snapshot 产物）
            "attendance": dict | None,  # 签到日历原始响应（未请求/失败为 None）
            "raw": dict,          # card/detail.data 原始结构，便于自行解析
            "raw_keys": [str],    # 顶层键名，便于排查结构
            "message": str,       # 失败原因
        }
    """
    result: Dict[str, Any] = {
        "ok": False, "uid": "", "role_name": "", "server_name": "",
        "daily": None, "extras": {}, "snapshot": {}, "attendance": None,
        "raw": {}, "raw_keys": [], "message": "",
    }

    if not (token or "").strip():
        result["message"] = "未配置森空岛 token"
        return result

    client = SkEndfieldClient(token=token, server=server)
    try:
        binding = client.login()
    except SkEndfieldSignError as exc:
        result["message"] = f"森空岛登录失败: {exc}"
        LOGGER.warning("[森空岛数据] 登录失败: %s", exc)
        return result
    except Exception as exc:  # noqa: BLE001 - 网络异常也要收敛成结构化结果
        result["message"] = f"森空岛登录异常: {exc}"
        LOGGER.warning("[森空岛数据] 登录异常: %s", exc)
        return result

    role_id, server_id = _extract_role(binding)
    default_role = (binding or {}).get("defaultRole") or {}
    result["uid"] = role_id
    result["role_name"] = default_role.get("nickname", "")
    result["server_name"] = default_role.get("serverName", "")

    if not role_id or not server_id:
        result["message"] = "未能从绑定信息中解析出 roleId / serverId"
        LOGGER.warning("[森空岛数据] 绑定信息缺少 roleId/serverId，已有键: %s",
                       list((binding or {}).keys()))
        return result

    # query 必须与最终 URL 上的完全一致，否则签名不匹配 -> code=10000
    query = f"roleId={role_id}&serverId={server_id}"

    # 注意：card/detail 带 query，必须用 _sign_with_query（签名串要含 query）；
    # 若沿用 _generate_sign 会因签名不含 query 被服务端判为请求异常。
    sign, sign_header = _sign_with_query(client._sign_token, CARD_DETAIL_PATH, query)
    headers = {
        "cred": client._cred,
        "platform": sign_header["platform"],
        "vName": sign_header["vName"],
        "timestamp": sign_header["timestamp"],
        "sign": sign,
        "sk-game-role": f"{ENDFIELD_GAME_ID}_{role_id}_{server_id}",
        "x-requested-with": "com.hypergryph.skland",
    }

    url = f"{_base_url(server)}{CARD_DETAIL_PATH}?{query}"
    try:
        resp = _request("GET", url, headers=headers)
    except Exception as exc:  # noqa: BLE001
        result["message"] = f"card/detail 请求异常: {exc}"
        LOGGER.warning("[森空岛数据] card/detail 请求异常: %s", exc)
        return result

    code = resp.get("code", -1) if isinstance(resp, dict) else -1
    if code != 0:
        msg = resp.get("message", resp.get("msg", "未知错误")) if isinstance(resp, dict) else str(resp)
        # 官方码语义（见 docs/conventions/02-credentials-security.md）：10000 是 cred/token
        # 过期或签名不匹配，10001 需要重新登录/未绑定，10003 是签名或本地时间异常。
        # 直接把"该怎么办"写进 message，省得用户对着 code 猜。
        hint = _RESPONSE_CODE_HINTS.get(code, "")
        result["message"] = f"card/detail 返回 code={code}: {msg}" + (f"（{hint}）" if hint else "")
        LOGGER.warning("[森空岛数据] %s", result["message"])
        return result

    data = resp.get("data") or {}
    if not isinstance(data, dict):
        data = {}

    result["ok"] = True
    result["raw"] = data
    result["raw_keys"] = list(data.keys())
    result["daily"] = _pick_daily(data)
    result["extras"] = _extract_extras(data)

    # 签到日历单独一次请求（失败不影响主结果），再统一整理成展示快照
    if with_attendance:
        result["attendance"] = _fetch_attendance(client, role_id, server_id, server)
    result["snapshot"] = build_endfield_snapshot(
        data, attendance=result.get("attendance"))

    # extras 里的角色名/区服比 binding 的更准（来自游戏内存档），优先用它
    if result["extras"].get("role_name"):
        result["role_name"] = result["extras"]["role_name"]
    if result["extras"].get("server_name"):
        result["server_name"] = result["extras"]["server_name"]

    if result["daily"] is None:
        # 数据拿到了但没识别出每日进度——把键名写进日志，便于对齐真实结构
        LOGGER.info("[森空岛数据] card/detail 成功但未识别到每日任务字段，顶层键: %s",
                    result["raw_keys"])

    return result


def format_endfield_data_report(data: Dict[str, Any]) -> List[str]:
    """把 fetch_endfield_data 的结果整理成可读文本行。"""
    lines: List[str] = []
    if not data.get("ok"):
        return [f"终末地数据查询失败：{data.get('message') or '未知原因'}"]

    extras = data.get("extras") or {}
    role = data.get("role_name") or "未知角色"
    level = extras.get("level")
    channel = data.get("server_name") or ""
    head = f"终末地 {role}"
    if level is not None:
        head += f" Lv.{level}"
    if channel:
        head += f"（{channel}）"
    lines.append(head)

    daily = data.get("daily")
    if daily and daily.get("total"):
        cur, total = daily["current"], daily["total"]
        flag = "已完成" if cur >= total else "未完成"
        lines.append(f"  每日活跃：{cur}/{total}（{flag}）")
    else:
        lines.append("  每日活跃：未识别到数据（把结果里的 raw_keys 发我即可修好解析）")

    if extras.get("stamina") is not None:
        lines.append(f"  体力：{extras['stamina']}/{extras.get('max_stamina') or '?'}")
    # 周任务/信用点在 snapshot 里（fetch 顶层只保留 daily/extras 这些老键）
    snap = data.get("snapshot") or {}
    weekly = snap.get("weekly") or {}
    if weekly.get("total"):
        lines.append(f"  本周任务：{weekly.get('cur', 0)}/{weekly['total']}")
    credit = snap.get("credit") or {}
    if credit.get("total"):
        lines.append(f"  信用点：{credit.get('cur', 0)}/{credit['total']}"
                     f"{'（今日已领）' if credit.get('has_today') else ''}")
    if extras.get("bp_level") is not None:
        lines.append(f"  电台等级：{extras['bp_level']}/{extras.get('bp_max_level') or '?'}")
    if extras.get("achieve_count") is not None:
        lines.append(f"  成就：{extras['achieve_count']}")
    if extras.get("char_num") is not None:
        lines.append(f"  干员数：{extras['char_num']}")
    if extras.get("main_mission"):
        lines.append(f"  主线：{extras['main_mission']}")

    return lines


if __name__ == "__main__":  # pragma: no cover - 手动排查用
    import sys

    logging.basicConfig(level=logging.INFO)
    tok = sys.argv[1] if len(sys.argv) > 1 else ""
    svr = sys.argv[2] if len(sys.argv) > 2 else "cn"
    out = fetch_endfield_data(tok, svr)
    print(json.dumps({k: v for k, v in out.items() if k != "raw"},
                     ensure_ascii=False, indent=2))
    if out.get("ok"):
        print("raw 顶层键:", out.get("raw_keys"))
