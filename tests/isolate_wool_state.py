"""把羊毛账本钉到临时文件，防止套件写生产 `data/cache/wool_daily_state.json`（2026-12-13）。

背景：`run_wool_flow_background` 每跑完一个子流程就调 `wool_progress.record()` 落账；
套件直接调它又没打桩 STATE_PATH 时，pytest 会把生产账本写脏（12-13 16:02:40 把
DUMATE 的真成功改回 skipped，17:41:47 又把 MINIMAX/WORKBUDDY 重写了一遍）。
conftest 的 session 守卫只能事后报警，这里在进程内先兜住：

- 优先用 harness 注入的 `GAMEAUTO_WOOL_STATE_PATH`（tests/test_suites.py 逐套件注入）；
- 没有就自建临时文件，绝不碰生产路径。

用法（套件在 sys.path 插好之后调用，幂等）：

    from isolate_wool_state import install as _install_wool_state
    _install_wool_state()
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def install() -> Path:
    """把 wool_progress.STATE_PATH 指到临时账本，返回该路径（幂等）。"""
    from game_auto.runtime import wool_progress

    override = os.environ.get("GAMEAUTO_WOOL_STATE_PATH", "").strip()
    path = (
        Path(override)
        if override
        else Path(tempfile.mkdtemp(prefix="wool_state_")) / "wool_daily_state.json"
    )
    wool_progress.STATE_PATH = path
    return path
