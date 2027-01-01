"""失败人话摘要：把 flow_failures 里的技术报错转成「上次运行」卡片能一眼看懂的话。

数据流：
    flow_failures 表（runtime/flow_diagnostics.record_failure 写入）
        → build_failure_digest(app_key, since_ts, until_ts)
        → {"reason": "MINIMAX：公告弹窗关不掉…\\nRACCOON：弹出了滑块验证…",
           "shots": [{"label": "RACCOON", "image": "20270101_180737_…_ocr.jpg"}]}
        → 上次运行条目（ui/bridge_views/automation.py 实时 + overview.py 今日历史种子）
        → AutomationView.qml 失败行下方的人话原因与「看截图」按钮。

约定：
- 只读库、永不抛异常——卡片摘要失败顶多没有原因，不能拖垮批次收尾或总览聚合。
- 「薅羊毛集合」（WoolFlow）是聚合任务：一条聚合记录（error 里是「站点 ❌/✅」名单，
  没有截图）+ 若干子站带图记录；子站明细按聚合行的 ❌ 名单回查同轮窗口内的子记录。
- 人话规则是纯关键字映射（humanize_failure），不认识的报错兜底成「卡在「步骤名」」，
  绝不把技术括号原样丢给用户。
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger("GameAutomation.FailureDigest")

# 聚合任务：一个 app_key 下跑多站点，失败明细在子站记录里
WOOL_FLOW_KEY = "WoolFlow"

_FAILED_SITE_RE = re.compile(r"([A-Za-z0-9_.-]+)\s*❌")
_WAIT_MISS_RE = re.compile(r"(\d+)\s*(?:s|秒)\s*内(?:未见|未发现|未检测到|没看到|没找到)")
_ANCHOR_AFTER_MISS_RE = re.compile(
    r"(?:未见|未发现|未检测到|没看到|没找到)[^「」]{0,6}「([^」]{1,20})」"
)
_ANCHOR_RE = re.compile(r"「([^」]{1,20})」")
_POPUP_RE = re.compile(r"公告弹窗[（(]([^）)]{1,20})[）)]")


def _extract_anchor(text: str) -> str:
    """取报错里最像「要找的东西」的引号词：优先「未见/未发现」后面那个。"""
    for pattern in (_ANCHOR_AFTER_MISS_RE, _ANCHOR_RE):
        m = pattern.search(text or "")
        if m:
            return m.group(1).strip()
    return ""


def humanize_failure(flow_key: str, step: str, error: str) -> str:
    """把一条失败记录转成人话短句（纯函数，不读库）。

    规则按优先级：验证码/滑块 → 「N 秒内未见/未发现」→ 公告弹窗/遮罩 →
    找不到按钮 → 超时 → 游戏退出，都不中兜底「卡在「步骤名」」。
    """
    text = str(error or "").strip()
    step_label = str(step or "").strip() or str(flow_key or "").strip()
    if not text:
        return f"卡在「{step_label}」" if step_label else ""
    if any(k in text for k in ("滑块", "验证码", "安全验证")):
        return "弹出了滑块验证，要你手动拖一下"
    m = _WAIT_MISS_RE.search(text)
    if m:
        anchor = _extract_anchor(text)
        if anchor:
            return f"等了 {m.group(1)} 秒，没等到「{anchor}」"
        return f"等了 {m.group(1)} 秒，没等到要点的东西"
    if "遮罩" in text or "公告弹窗" in text or ("弹窗" in text and ("关不" in text or "仍在" in text)):
        m = _POPUP_RE.search(text)
        name = f"「{m.group(1)}」" if m else ""
        return f"{name}公告弹窗关不掉，把点击挡住了"
    if "未匹配模板" in text or "未找到" in text or "没找到" in text or "未发现" in text:
        anchor = _extract_anchor(text)
        return f"页面上没找到「{anchor}」" if anchor else "页面上没找到要点的按钮"
    if "超时" in text or "timeout" in text.lower():
        return "等超时了"
    if "game_exited_unconfirmed" in f"{step_label} {text}" or "游戏已退出" in text:
        return "游戏中途退出了"
    return f"卡在「{step_label}」" if step_label else "没跑成"


def _row_ts(row: Dict[str, Any]) -> float:
    return float(row.get("ts") or 0.0)


def _row_extra(row: Dict[str, Any]) -> Dict[str, Any]:
    extra = row.get("extra")
    return extra if isinstance(extra, dict) else {}


def _shot_of(row: Dict[str, Any]) -> str:
    return str(row.get("image_path") or "").strip()


def _row_error(row: Dict[str, Any]) -> str:
    return str(row.get("error") or "")


def _failed_sites(error: str) -> List[str]:
    """从聚合行 error（「MINIMAX ❌ WORKBUDDY ✅ …」）里按出现顺序取失败站点名。"""
    sites: List[str] = []
    for raw in _FAILED_SITE_RE.findall(error or ""):
        site = raw.strip()
        if site and site not in sites:
            sites.append(site)
    return sites


def _digest_aggregate(key: str, rows: List[Dict[str, Any]], start_ts: float) -> Dict[str, Any]:
    """聚合失败（薅羊毛集合）：每个失败站点一行人话 + 该站当轮截图。"""
    aggs = [
        r for r in rows
        if str(r.get("flow_key") or "") == key or str(r.get("game_key") or "") == key
    ]
    if not aggs:
        return {}
    agg = max(aggs, key=_row_ts)
    error = _row_error(agg)
    sites = _failed_sites(error)
    if not sites:
        reason = humanize_failure(
            str(agg.get("flow_key") or key), str(agg.get("step") or ""), error
        )
        out: Dict[str, Any] = {"reason": reason}
        shot = _shot_of(agg)
        if shot:
            out["shots"] = [{"label": "", "image": shot}]
        return out
    agg_ts = _row_ts(agg)
    duration = float(_row_extra(agg).get("duration_sec") or 0.0)
    # 聚合行的 extra.duration_sec 记着整段耗时，子站记录落在这段窗口里；
    # 没有耗时（老数据/跳过）就退回整段 since_ts 窗口。
    win_start = max(start_ts - 2.0, agg_ts - duration - 5.0) if duration > 0 else start_ts - 2.0
    ordered = sorted(rows, key=_row_ts, reverse=True)
    lines: List[str] = []
    shots: List[Dict[str, str]] = []
    for site in sites:
        site_up = site.upper()
        sub = None
        for r in ordered:
            fk = str(r.get("flow_key") or "").upper()
            gk = str(r.get("game_key") or "").upper()
            if site_up not in (fk, gk):
                continue
            ts = _row_ts(r)
            if win_start <= ts <= agg_ts + 2.0:
                sub = r
                break
        if sub is None:
            lines.append(f"{site}：没跑成（没有失败详情）")
            continue
        lines.append(
            f"{site}："
            + humanize_failure(
                str(sub.get("flow_key") or site), str(sub.get("step") or ""), _row_error(sub)
            )
        )
        shot = _shot_of(sub)
        if shot:
            shots.append({"label": site, "image": shot})
    out = {"reason": "\n".join(lines)}
    if shots:
        out["shots"] = shots
    return out


def _digest_single(key: str, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """单个游戏/流程失败：取窗口内最新一条归属该 app 的记录。"""
    key_up = key.upper()
    hits = []
    for r in rows:
        fk = str(r.get("flow_key") or "").upper()
        gk = str(r.get("game_key") or "").upper()
        err = _row_error(r)
        if key_up in (fk, gk) or err.startswith(f"[{key}]"):
            hits.append(r)
    if not hits:
        return {}
    row = max(hits, key=_row_ts)
    reason = humanize_failure(
        str(row.get("flow_key") or key), str(row.get("step") or ""), _row_error(row)
    )
    out: Dict[str, Any] = {"reason": reason}
    shot = _shot_of(row)
    if shot:
        out["shots"] = [{"label": "", "image": shot}]
    return out


def build_failure_digest(
    app_key: str,
    *,
    since_ts: float = 0.0,
    until_ts: float = 0.0,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """给一个失败任务生成人话摘要。

    参数：
        app_key: 任务 app_key（如 WoolFlow / wuwa / GenshinImpact）
        since_ts: 窗口起点（实时：任务开始时刻；今日历史：当天 0 点）
        until_ts: 窗口终点（<=0 表示「到当前时刻」）
        now: 测试注入用当前时刻（默认 time.time()）
    返回：
        {} 或 {"reason": str, "shots": [{"label": str, "image": 文件名}]}；
        shots 里的 image 是 flow_failures.image_path（裸文件名，交给
        bridge.openFlowFailureImage 解析成 artifacts/flow_failures 下的绝对路径）。
    失败模式：任何异常（库锁/路径缺失/脏数据）都吞掉返回 {}，只记 debug。
    """
    key = str(app_key or "").strip()
    if not key:
        return {}
    try:
        now_ts = float(now) if now is not None else time.time()
        end_ts = float(until_ts) if until_ts and float(until_ts) > 0 else now_ts + 2.0
        start_ts = float(since_ts) if since_ts and float(since_ts) > 0 else end_ts - 86400.0
        from ..settings.paths import WORKFLOW_DB_PATH
        from ..storage.workflow_db import WorkflowDB

        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        rows = db.query_flow_failures_between(start_ts, end_ts, limit=600)
        if not rows:
            return {}
        if key.upper() == WOOL_FLOW_KEY.upper():
            return _digest_aggregate(key, rows, start_ts)
        return _digest_single(key, rows)
    except Exception as exc:
        logger.debug("[失败摘要] 生成人话摘要失败(%s): %s", app_key, exc)
        return {}
