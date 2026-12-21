"""周期流程的门控键与周期键：**全库唯一实现**。

为什么单独一个模块（2026-12-20）：`background_template_runner` 里定义的
`monthly_flow_meta_key` / `weekly_flow_meta_key` / `version_cycle_meta_key` /
`interval_flow_meta_key` / `weekly_flow_week_key` 现在被「周期项状态巡检」
（`runtime/periodic_status.py`）复用，而巡检要能在没有 GUI 依赖的环境里跑通
（psutil / pyautogui 装不上的沙箱、纯逻辑回归），不能顺着
`background_template_runner` 那条 import 链把整堆重依赖拉进来。

所以把这几处口径搬到这里（纯 stdlib：datetime），`background_template_runner`
改为从这里 import 并**原样再导出**——外部调用点（task_batch_runner、
periodic_status、测试）用的仍是同一份实现，别在任何地方再拼一遍键名。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

# 版本周期 CD（日历不可用时的兜底）：崩铁版本 42 天一更
VERSION_CYCLE_CD_DAYS = 42


def monthly_flow_meta_key(flow_key: str) -> str:
    """每月流程的门控键（workflow.sqlite3 的 task_meta）。"""
    return f"monthly_flow:{flow_key}"


def weekly_flow_meta_key(flow_key: str) -> str:
    """每周流程的门控键（workflow.sqlite3 的 task_meta）。"""
    return f"weekly_flow:{flow_key}"


def version_cycle_meta_key(flow_key: str) -> str:
    """版本周期流程的门控键（workflow.sqlite3 的 task_meta）。"""
    return f"version_cycle:{flow_key}"


def interval_flow_meta_key(flow_key: str) -> str:
    """N 天周期流程的门控键（workflow.sqlite3 的 task_meta）。"""
    return f"interval_flow:{flow_key}"


def weekly_flow_week_key(now: Optional[datetime] = None) -> str:
    """「本周」的键：ISO 周（%G-W%V），整体后移 4 小时。

    绝区零是**周一 04:00** 刷新。周一 01:00 跑的时候游戏里还是上一周的数据，
    直接按自然周记会把标记写到新的一周，真正的新一周反而被跳过。后移 4 小时
    让 00:00-04:00 仍算上一周。ISO 周（%G-W%V）以周一为一周起点，与此一致。
    """
    stamp = (now or datetime.now()) - timedelta(hours=4)
    return stamp.strftime("%G-W%V")


__all__ = [
    "VERSION_CYCLE_CD_DAYS",
    "monthly_flow_meta_key",
    "weekly_flow_meta_key",
    "version_cycle_meta_key",
    "interval_flow_meta_key",
    "weekly_flow_week_key",
]
