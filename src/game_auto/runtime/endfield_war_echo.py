"""终末地「战争回响」按赛季轮换周对齐的调度门控（2026-12-19）。

为什么不再用固定 N 天
--------------------
战争回响是赛季制，赛季里**按周轮换**一批三关：森空岛 card/detail 的
``warEchoes.seasons[0].weeks[]`` 里 ``week.startTs → week.endTs`` 实测正好 7 天
（游离赛季「游离轮换Ⅲ」= 12-09 04:00 → 12-16 04:00），每关 ``star`` 0~3 =
普通/困难/残酷三档，三关满星 3×3=9。

2026-12-12 接入时按「每 14 天轮换一期」定了 ``interval_flow:EF_WAR_ECHO``
（距上次成功 ≥14 天才跑），实际是**隔一周打一次**：2026-12-14 那次成功打的是
「游离轮换Ⅲ」，12-16 换批后本赛季这批（12-16~12-23）整轮漏掉，之后 12-28、
01-11 还会漏掉赛季末的批（赛季 01-07 结束）。

现行口径（2026-12-19 用户拍板）
------------------------------
1. 读当周状态：优先实时森空岛 card/detail；失败退回 ``data/cache`` 里 24h 内的
   快照；两条都拿不到、或拿到的周 ``endTs`` 已过 → 返回 None，调用方回落
   N 天门控（``_INTERVAL_FLOW_BY_APP`` 现在是 7 天）。宁可多跑一次，也不整轮漏。
2. 当周已满星 → 不跑（省一遍启动 + 战斗）。
3. 当周已跑成功过（``war_echo_week:<KEY>`` 标记 == 本周身份）→ 不跑。
4. 距 ``week.endTs`` 不足 ``MIN_REMAINING_SEC`` → 不跑，留给下一批/下一周，
   免得跑到一半被强制轮换、星级判定必然失败。
5. 其余情况 → 跑；成功后同时写周标记与 ``interval_flow`` 日期标记。

对外只有三类入口：纯函数（``parse_week`` / ``week_gate`` / ``week_identity``）、
状态读取（``load_week_state``）、门控判定（``evaluate_gate``）。调度层只调
``evaluate_gate`` / ``mark_week_done``，其余留给套件直接测。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

LOGGER = logging.getLogger("GameAutomation")

ENDFIELD_APP_KEY = "ArknightsEndfield"

# 每关 普通(1 星)/困难(2 星)/残酷(3 星) 三档；三关满星 9。
STARS_PER_GROUP = 3
WEEK_MAX_STARS = STARS_PER_GROUP * 3

# 实测一次战争回响三档全跑约 10 分钟（2026-12-14 那次 622s）。留 20 分钟余量：
# 距换批不足这个数就不再起跑，避免跑一半被轮换清场、结算自检必然失败。
MIN_REMAINING_SEC = 20 * 60

# 缓存快照的可信窗口。超过就只认实时接口——一周前的快照可能已经是上一批。
CACHE_MAX_AGE_SEC = 24 * 3600

_SEASON_KEY = "warEchoes"


def _as_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    """把服务端可能是字符串的 epoch/星数转 int；解析不了返回 default。"""
    try:
        if value is None or value == "":
            return default
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _find_block(obj: Any, key: str, depth: int = 8) -> Optional[dict]:
    """在任意嵌套结构里找第一个 key 对应的 dict（缓存文件套了几层壳都能找）。

    只为容忍 ``data/cache/endfield_skland.json`` 的外层包装变化（``result`` /
    ``data`` / ``raw`` / ``detail``），不做通用 JSONPath。
    """
    if depth < 0:
        return None
    if isinstance(obj, dict):
        block = obj.get(key)
        if isinstance(block, dict):
            return block
        for value in obj.values():
            found = _find_block(value, key, depth - 1)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for value in obj[:5]:
            found = _find_block(value, key, depth - 1)
            if found is not None:
                return found
    return None


def parse_week(week: Any, season_name: str = "") -> Optional[Dict[str, Any]]:
    """``weeks[0]`` → 归一化周状态；结构不对（缺 endTs / 非 dict）返回 None。

    Returns:
        {
          "season_name": str, "week_name": str,
          "start_ts": int, "end_ts": int,
          "stars": int,            # 服务端汇总的当周星数（可能缺）
          "max_stars": int,        # 恒为 WEEK_MAX_STARS
          "groups": [{"name": str, "star": int}],
        }
    """
    if not isinstance(week, dict):
        return None
    end_ts = _as_int(week.get("endTs"))
    if not end_ts:
        return None
    start_ts = _as_int(week.get("startTs")) or 0
    groups: list = []
    for group in week.get("dungeonGroups") or []:
        if not isinstance(group, dict):
            continue
        groups.append({
            "name": str(group.get("name") or ""),
            "star": _as_int(group.get("star"), 0) or 0,
        })
    return {
        "season_name": str(season_name or ""),
        "week_name": str(week.get("name") or ""),
        "start_ts": start_ts,
        "end_ts": end_ts,
        "stars": _as_int(week.get("stars"), 0) or 0,
        "max_stars": WEEK_MAX_STARS,
        "groups": groups,
    }


def extract_week(payload: Any) -> Optional[Dict[str, Any]]:
    """从 card/detail 原始数据（或整份缓存文件）里取当前赛季当周状态。

    取 ``warEchoes.seasons[0].weeks[0]``：前者是当季、后者是当周（服务端就按
    这个顺序给，见 clients/skendfield_data._season_section 的实测注释）。
    """
    war = _find_block(payload, _SEASON_KEY)
    if not war:
        return None
    seasons = war.get("seasons")
    if not isinstance(seasons, list) or not seasons:
        return None
    season = seasons[0] if isinstance(seasons[0], dict) else {}
    weeks = season.get("weeks")
    if not isinstance(weeks, list) or not weeks:
        return None
    return parse_week(weeks[0], str(season.get("name") or ""))


def week_identity(week: Dict[str, Any]) -> str:
    """本周的唯一身份（写进 task_meta，判断"这周打过了没有"）。

    用 ``赛季名|周名|endTs``：名字可能重复（同一个赛季多周都叫「游离轮换Ⅱ」
    这类序号名在跨赛季时会重），endTs 是绝对时间，换批必变。
    """
    return f"{week.get('season_name') or ''}|{week.get('week_name') or ''}|{week.get('end_ts') or 0}"


def week_stars(week: Dict[str, Any]) -> int:
    """当周已拿星数：优先按每关 star 累加（服务端汇总字段可能滞后）。"""
    groups = week.get("groups") or []
    if groups:
        return sum(int(g.get("star") or 0) for g in groups)
    return int(week.get("stars") or 0)


def is_week_full(week: Dict[str, Any]) -> bool:
    """当周三关是否都已满星（普通/困难/残酷各一次）。

    有分组星数就按分组判（每关都要 ≥STARS_PER_GROUP）；只有汇总字段时退而
    按 ``stars >= max_stars`` 判。
    """
    groups = week.get("groups") or []
    if groups:
        return all(int(g.get("star") or 0) >= STARS_PER_GROUP for g in groups)
    return week_stars(week) >= int(week.get("max_stars") or WEEK_MAX_STARS)


def _format_remaining(seconds: float) -> str:
    """剩余时长的中文表述（≥1 小时按小时，否则按分钟）。"""
    if seconds >= 3600:
        return f"{seconds / 3600:.1f} 小时"
    return f"{max(int(seconds // 60), 0)} 分钟"


def week_gate(
    week: Dict[str, Any],
    now_ts: float,
    done_identity: str = "",
    min_remaining_sec: int = MIN_REMAINING_SEC,
) -> Tuple[bool, str]:
    """当周是否该跑一次（纯函数），返回 (要不要跑, 人话原因)。

    判定顺序就是优先级：已打过 > 已满星 > 本周已结束 > 剩余时间不够 > 该跑。
    """
    identity = week_identity(week)
    if done_identity and done_identity == identity:
        return False, f"本周已打过（{week.get('week_name') or identity}）"
    if is_week_full(week):
        return False, f"本周已满星（{week_stars(week)}/{week.get('max_stars')}）"
    remaining = float(week.get("end_ts") or 0) - float(now_ts)
    if remaining <= 0:
        return False, "数据里的这一周已经结束（快照过期），按无数据处理"
    if remaining < min_remaining_sec:
        return (
            False,
            f"距下次轮换只剩 {_format_remaining(remaining)}，留给下一轮换批次",
        )
    return True, (
        f"本周未满星（{week_stars(week)}/{week.get('max_stars')}），"
        f"距轮换 {_format_remaining(remaining)}"
    )


def _skland_credentials(app_key: str = ENDFIELD_APP_KEY) -> Tuple[str, str]:
    """取森空岛签到 token / server（与每日检查、抽卡同步同源，读不到给空串）。

    ``skendfield_sign`` 位于 ``app_config.json`` 顶层（不在单游戏子段里），
    必须走 ``settings.manager.load(force=True)`` 读取；``app_key`` 参数保留
    兼容既有调用签名。
    """
    from ..settings import manager as cfg_manager

    _ = app_key
    try:
        cfg = cfg_manager.load(force=True) or {}
    except Exception as exc:  # noqa: BLE001 - 配置读不到只降级，不阻断批次
        LOGGER.warning("[战争回响] 读取森空岛配置失败: %s", exc)
        return "", "cn"
    section = cfg.get("skendfield_sign")
    section = section if isinstance(section, dict) else {}
    token = str(section.get("token") or "").strip()
    server = str(section.get("server") or "cn").strip() or "cn"
    return token, server


def _from_live(
    app_key: str,
    now_ts: float,
    fetcher: Optional[Callable[..., Dict[str, Any]]],
) -> Tuple[Optional[Dict[str, Any]], str]:
    """实时接口取当周状态，返回 (周状态, 失败原因)。"""
    token, server = _skland_credentials(app_key)
    if not token:
        return None, "未配置森空岛 token"
    if fetcher is None:
        from ..clients.skendfield_data import fetch_endfield_data as fetcher  # type: ignore[assignment]
    try:
        data = fetcher(token, server=server)
    except Exception as exc:  # noqa: BLE001 - 网络/签名异常都只降级到缓存
        LOGGER.warning("[战争回响] 森空岛查询异常: %s", exc)
        return None, f"查询异常: {exc}"
    if not isinstance(data, dict) or not data.get("ok"):
        message = str((data or {}).get("message") or "未取到数据") if isinstance(data, dict) else "返回异常"
        return None, message
    week = extract_week(data.get("raw"))
    if week is None:
        return None, "接口里没有战争回响周数据"
    if float(week.get("end_ts") or 0) <= now_ts:
        return None, "接口里的这一周已结束"
    return week, ""


def _from_cache(
    now_ts: float,
    cache_path: Optional[Path],
    cache_max_age_sec: int,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """读本地快照缓存（GUI 打开终末地页时会写），返回 (周状态, 失败原因)。"""
    if cache_path is None:
        from ..settings.paths import ENDFIELD_SKLAND_CACHE

        cache_path = ENDFIELD_SKLAND_CACHE
    path = Path(cache_path)
    if not path.is_file():
        return None, "无本地缓存"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"缓存读取失败: {exc}"
    if not isinstance(payload, dict):
        return None, "缓存结构异常"
    fetched_at = float(payload.get("fetched_at") or 0)
    age = now_ts - fetched_at if fetched_at else float("inf")
    if fetched_at and age > cache_max_age_sec:
        return None, f"缓存已过期（{age / 3600:.1f} 小时前）"
    week = extract_week(payload)
    if week is None:
        return None, "缓存里没有战争回响周数据"
    if float(week.get("end_ts") or 0) <= now_ts:
        return None, "缓存里的这一周已结束"
    return week, ""


def load_week_state(
    app_key: str = ENDFIELD_APP_KEY,
    now_ts: Optional[float] = None,
    *,
    cache_path: Optional[Path] = None,
    fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
    cache_max_age_sec: int = CACHE_MAX_AGE_SEC,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """取当周状态，返回 (周状态, 来源/失败原因)；拿不到返回 (None, 原因)。

    实时优先、缓存兜底。实时接口要登录森空岛（两次 HTTP，各 15s 超时），
    失败在批次里只降级，不影响后续任务。
    """
    now = float(now_ts if now_ts is not None else time.time())
    week, live_reason = _from_live(app_key, now, fetcher)
    if week is not None:
        return week, "森空岛实时"
    week, cache_reason = _from_cache(now, cache_path, cache_max_age_sec)
    if week is not None:
        return week, "本地缓存"
    return None, f"实时: {live_reason}；缓存: {cache_reason}"


def week_meta_key(flow_key: str) -> str:
    """周标记的门控键（workflow.sqlite3 的 task_meta）。"""
    return f"war_echo_week:{flow_key}"


def read_week_mark(flow_key: str, db_path: Optional[str] = None) -> str:
    """读本周身份标记；读不到（含读库失败）返回空串，按"本周没打过"处理。"""
    from ..settings.paths import WORKFLOW_DB_PATH
    from ..storage.workflow_db import WorkflowDB

    try:
        db = WorkflowDB(str(db_path or WORKFLOW_DB_PATH))
        return str(db.get_task_meta(week_meta_key(flow_key)) or "")
    except Exception as exc:  # noqa: BLE001 - 门控读失败不该拖垮批次
        LOGGER.warning("[战争回响] 读取周标记失败: %s", exc)
        return ""


def mark_week_done(flow_key: str, identity: str, db_path: Optional[str] = None) -> None:
    """记录"这一周已经打成功"（只在成功时写；失败不写，下批重试）。"""
    if not identity:
        return
    from ..settings.paths import WORKFLOW_DB_PATH
    from ..storage.workflow_db import WorkflowDB

    db = WorkflowDB(str(db_path or WORKFLOW_DB_PATH))
    db.set_task_meta(week_meta_key(flow_key), identity)


def evaluate_gate(
    flow_key: str,
    app_key: str = ENDFIELD_APP_KEY,
    now_ts: Optional[float] = None,
    *,
    loader: Optional[Callable[..., Tuple[Optional[Dict[str, Any]], str]]] = None,
) -> Optional[Tuple[bool, str, Dict[str, Any]]]:
    """调度层入口：返回 (要不要跑, 人话原因, 周状态)；None = 没有周数据，回落 N 天。

    loader 只为套件注入（默认就是 load_week_state），生产不要传。
    """
    now = float(now_ts if now_ts is not None else time.time())
    load = loader or load_week_state
    week, source = load(app_key, now)
    if week is None:
        LOGGER.warning("[战争回响] 未取到当周状态，将回落 N 天口径: %s", source)
        return None
    done = read_week_mark(flow_key)
    due, reason = week_gate(week, now, done)
    return due, f"{reason}｜数据源：{source}", week
