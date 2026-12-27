# -*- coding: utf-8 -*-
"""终末地「物资调度」全买：按周对齐的调度门控（2026-12-26）。

用户口径：终末地物资调度里可以用调度券买道具，每周日（游戏内实际为周一 04:00）
清空超出上限的调度券；截图里的道具要全买，武陵切地区后四号谷地也全买。
因此采购要卡在清空前，而不是随便某天跑：

- 每周清空/刷新的时刻 = 周一 04:00（与 periodic_keys 的周口径一致）；
- 采购窗口 = 清空前 48 小时，即周六 04:00 → 周一 04:00（玩家口径的「周日」是
  最后一天，周六跑也能覆盖；周一批次若在 04:00 前仍算本期窗口）；
- 每期只跑一次：成功后写 `material_dispatch_week:<KEY>` = 本期清空日（周一日期），
  同一期再判直接跳过；失败不写，下一批重试；
- 成功同时照常写 `interval_flow:<KEY>` 日期标记（周期巡检/日志用）。

对外入口：纯函数 `next_reset_at` / `window_gate` / `week_identity`，状态读写
`read_week_mark` / `mark_week_done`，调度判定 `evaluate_gate`。调度层只调
`evaluate_gate` 与 `mark_week_done`。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional, Tuple

LOGGER = logging.getLogger("GameAutomation")

ENDFIELD_APP_KEY = "ArknightsEndfield"
# 周一 04:00 清空溢出调度券并每周刷新（datetime.weekday：周一=0）。
RESET_WEEKDAY = 0
RESET_HOUR = 4
# 清空前 48 小时开窗：周六 04:00 → 周一 04:00。
WINDOW_HOURS = 48


def _naive(now: datetime) -> datetime:
    """统一成本地 naive 时间，避免 aware/naive 混比报错。"""
    return now.replace(tzinfo=None) if now.tzinfo is not None else now


def next_reset_at(now: Optional[datetime] = None) -> datetime:
    """下一次「溢出调度券清空 / 每周刷新」时刻（周一 04:00）。

    恰好在周一 04:00 时返回下周一 —— 这一刻本期已结束，下一期窗口还没开。
    """
    now = _naive(now or datetime.now())
    days_ahead = (RESET_WEEKDAY - now.weekday()) % 7
    reset = (now + timedelta(days=days_ahead)).replace(
        hour=RESET_HOUR, minute=0, second=0, microsecond=0
    )
    if reset <= now:
        reset += timedelta(days=7)
    return reset


def window_start_at(now: Optional[datetime] = None) -> datetime:
    """本期采购窗口开启时刻 = 下次清空前 48 小时。"""
    return next_reset_at(now) - timedelta(hours=WINDOW_HOURS)


def week_identity(now: Optional[datetime] = None) -> str:
    """本期身份 = 本期清空日的日期（周一，YYYY-MM-DD），跨期必变。"""
    return next_reset_at(now).strftime("%Y-%m-%d")


def _format_remaining(seconds: float) -> str:
    if seconds >= 3600:
        return f"{seconds / 3600:.1f} 小时"
    return f"{max(int(seconds // 60), 0)} 分钟"


def window_gate(now: Optional[datetime] = None, done_identity: str = "") -> Tuple[bool, str]:
    """本期要不要跑（纯函数），返回 (是否到期, 人话原因)。"""
    now = _naive(now or datetime.now())
    identity = week_identity(now)
    if done_identity and done_identity == identity:
        return False, f"本期已买完（清空日 {identity}）"
    reset = next_reset_at(now)
    start = reset - timedelta(hours=WINDOW_HOURS)
    if now < start:
        return (
            False,
            f"未到周末采购窗口（清空日 {identity}，周六 04:00 起；"
            f"距清空 {_format_remaining((reset - now).total_seconds())}）",
        )
    return (
        True,
        f"周末采购窗口内（清空日 {identity}，距清空 {_format_remaining((reset - now).total_seconds())}）",
    )


def week_meta_key(flow_key: str) -> str:
    """本期采购标记键（workflow.sqlite3 的 task_meta）。"""
    return f"material_dispatch_week:{flow_key}"


def read_week_mark(flow_key: str, db_path: Optional[str] = None) -> str:
    """读本期身份标记；读不到（含读库失败）返回空串，按本期没买完处理。"""
    from ..settings.paths import WORKFLOW_DB_PATH
    from ..storage.workflow_db import WorkflowDB

    try:
        db = WorkflowDB(str(db_path or WORKFLOW_DB_PATH))
        return str(db.get_task_meta(week_meta_key(flow_key)) or "")
    except Exception as exc:  # noqa: BLE001 - 门控读失败不该拖垮批次
        LOGGER.warning("[物资调度] 读取周标记失败: %s", exc)
        return ""


def mark_week_done(flow_key: str, identity: str, db_path: Optional[str] = None) -> None:
    """记录本期已经买完（只在成功时写；失败不写，下批重试）。"""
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
    db_path: Optional[str] = None,
) -> Tuple[bool, str, str]:
    """调度层入口：返回 (要不要跑, 人话原因, 本期身份)。

    app_key 仅为与战争回响的门控签名保持同构（本流程固定终末地）。
    """
    _ = app_key
    now = datetime.fromtimestamp(float(now_ts)) if now_ts is not None else datetime.now()
    done = read_week_mark(flow_key, db_path)
    due, reason = window_gate(now, done)
    return due, reason, week_identity(now)


__all__ = [
    "ENDFIELD_APP_KEY",
    "RESET_WEEKDAY",
    "RESET_HOUR",
    "WINDOW_HOURS",
    "next_reset_at",
    "window_start_at",
    "window_gate",
    "week_identity",
    "week_meta_key",
    "read_week_mark",
    "mark_week_done",
    "evaluate_gate",
]
