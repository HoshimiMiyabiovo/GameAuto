# -*- coding: utf-8 -*-
"""通用「异常退出必须留证」守卫（2026-12-13 建立）。

## 为什么有这个模块

2026-12-13 #802/#804：逆水寒日课看板在 `run_daily_board` 收尾时抛
`too many values to unpack (expected 2)`，异常直接穿过模块的
`_record_failure` 取证点；控制器的 `except` 只把异常转成一行文字，
接着照跑战令、清进程，等任务收口落库时窗口已经没了——`image_path / ocr_texts /
hwnd` 全空，事后无法回看（审计见 `docs/审计-逆水寒日课异常绕过取证-20261213.md`）。

单点补丁（控制器的 `_record_flow_exception_evidence`）只能救已经写到的
分支；以后再往一条龙里加任务，只要它自己 `try/except` 吞掉异常、或者异常
发生在内建动作里，取证照样会丢。所以把「异常 → 当帧取证」抽成一个守卫，
挂在**所有任务都会经过的单一入口**上：

- `runtime/foreground_flow_runner._dispatch_step_action`：25 个内建动作的
  唯一入口（注册表 `_STEP_ACTION_SPECS` 新增动作自动覆盖）；
- 控制器 `post_launch_*` 钩子 / 其他任务入口：用 `evidence_on_exception`
  包住调用（结构化回归 `tests/suite_task_evidence_on_exception_20261213.py`
  会遍历注册表、并检查钩子里的每个 `except` 是否留证）。

## 约定

1. **只取证，不吞异常、不改返回值**：调用方原有的失败收口逻辑一行不动；
2. **取证自身失败绝不掩盖原异常**：没窗口 / 没 OCR / 写库失败都只吞自己；
3. `hwnd` 传调用点当时已知的句柄（窗口还活着才有图）；没有就传 `None`，
   `record_failure` 会退化成全屏截图（口径见 `flow_diagnostics.record_failure` 注释）。

## 用法

    from .evidence_guard import evidence_on_exception

    with evidence_on_exception(logger, flow_key, f"步骤{step_no} {name}", hwnd=hwnd):
        ok, msg, hwnd, pid = _run_step_action(spec, ctx)

异常会先落一条 `kind=flow_exception` 的 flow_failures（截图 + 当帧 OCR），
再原样抛出去；调用方该接住的照旧接住。
"""
from __future__ import annotations

import contextlib
import logging
from typing import Any, Iterator, Optional

__all__ = ["record_exception", "evidence_on_exception"]

_LOGGER = logging.getLogger(__name__)


def record_exception(
    logger: Any,
    flow_key: str,
    step: str,
    exc: BaseException,
    *,
    hwnd: Optional[int] = None,
    game_key: str = "",
    extra: Optional[dict] = None,
) -> Optional[int]:
    """把一个异常落成 flow_failures（截图 + 当帧 OCR），返回记录 id。永不抛异常。"""
    payload = {"kind": "flow_exception", "exc_type": type(exc).__name__}
    if extra:
        payload.update(extra)
    try:
        from .flow_diagnostics import record_failure

        return record_failure(
            logger,
            flow_key=str(flow_key or ""),
            step=str(step or "异常退出"),
            error=f"{type(exc).__name__}: {exc}",
            hwnd=hwnd,
            game_key=str(game_key or ""),
            save_image=True,
            extra=payload,
        )
    except Exception:
        # 取证是旁路：它自己炸了不能把原异常换掉，也不能递归再写日志（
        # flow_diagnostics.record_failure 自身已有同样的静默兜底，这里再包一层
        # 是为了 import 失败 / 猴子补丁异常也不外泄）。
        return None


@contextlib.contextmanager
def evidence_on_exception(
    logger: Any,
    flow_key: str,
    step: str,
    *,
    hwnd: Optional[int] = None,
    game_key: str = "",
    extra: Optional[dict] = None,
) -> Iterator[None]:
    """上下文守卫：块内抛异常时先留证，再把原异常抛回去。"""
    try:
        yield
    except Exception as exc:  # noqa: BLE001 - 留证后原样抛出，调用方照旧收口
        record_exception(
            logger, flow_key, step, exc, hwnd=hwnd, game_key=game_key, extra=extra
        )
        raise
