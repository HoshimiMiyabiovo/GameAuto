"""延迟解析门面模块 `automation_controller`，让既有针对门面的 monkeypatch 继续生效。

若干回归套件（如 `suite_launch_timeout` / `suite_wuwa_window_wait` /
`suite_ok_ap_daily` / `suite_task_failure_evidence_reuse`）直接 patch
`automation_controller.<symbol>`；子模块通过本助手在调用期读取，避免拆分后
patch 打偏。
"""

from __future__ import annotations

import sys
from typing import Any


def ac() -> Any:
    """返回已加载的 `game_auto.runtime.automation_controller` 模块。"""
    return sys.modules["game_auto.runtime.automation_controller"]
