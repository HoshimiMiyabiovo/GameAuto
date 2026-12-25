"""OCR 轮询等待与分相预算：羊毛领取流程的公共骨架（2026-12-15 收敛）。

`_wait_for` 在 astudio/codearts/dumate/lingxi/raccoon 五份领取模块里各复制了
一份（有的带任务心跳、有的不带；间隔有的传参、有的读模块常量），`claim_daily`
开头「deadline + budgeted(sec) 按剩余总预算封顶 + stopped()」的闭包也重复了
五份。这里收成单点实现：

- `wait_for_ocr(...)`：每轮先 `_heartbeat_beat()` 再查停止标志，然后调调用方
  传入的 `ocr(logger, hwnd)` 与 `judge(results)`；judge 返回非 None 立刻返回，
  超时/停止返回 None。`ocr` 与常量由各模块薄包装传入（模块全局名在调用时
  解析，天然保留 `patch.object(模块, "_ocr")` / 改 `POLL_SEC` 的打桩效果）。
- `claim_budget(timeout_sec, stop_check)`：返回 `(deadline, budgeted, stopped)`，
  契约与五份旧闭包一致——`deadline = now + max(30, timeout_sec)`，
  `budgeted(sec) = max(1.0, min(sec, deadline - now))`。
"""

from __future__ import annotations

import time
from typing import Callable, Optional, Tuple


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .flow_primitives import sleep_interruptible

    return sleep_interruptible(seconds, stop_check)


def wait_for_ocr(
    logger,
    hwnd: int,
    judge: Callable,
    timeout_sec: float,
    interval: float,
    stop_check=None,
    *,
    ocr: Optional[Callable] = None,
):
    """轮询 OCR 直到 judge(results) 返回非 None；超时/停止返回 None。

    契约：
    - `ocr(logger, hwnd)` 必传（各模块传自己的 `_ocr` 别名，保持打桩点）；
    - judge 收到**未过滤**的全窗 OCR 结果，区域闸在 judge 内部做，便于纯函数单测；
    - 每轮先打任务心跳（06 分篇 2026-11-05 起：长等待必须续命）并尊重 stop_check；
    - timeout_sec 下限 1s（让 judge 至少跑一轮再判超时），与旧实现一致。
    """
    from .flow_primitives import heartbeat_beat as _heartbeat_beat

    end = time.time() + max(1.0, float(timeout_sec))
    while time.time() < end:
        _heartbeat_beat()
        if stop_check and stop_check():
            return None
        results = ocr(logger, hwnd)
        verdict = judge(results)
        if verdict is not None:
            return verdict
        if not _sleep(interval, stop_check):
            return None
    return None


def claim_budget(timeout_sec, stop_check=None) -> Tuple[float, Callable[[float], float], Callable[[], bool]]:
    """领取流程总预算：返回 (deadline, budgeted, stopped)。

    - `deadline`：调用方个别分支（如 dumate 把剩余预算传给核对函数）直接使用；
    - `budgeted(sec)`：分相等待按剩余总预算封顶，最少 1s 让 judge 至少跑一轮；
    - `stopped()`：外部 stop_check 的布尔包装（None 视为未停止）。
    """
    deadline = time.time() + max(30, int(timeout_sec))

    def budgeted(sec: float) -> float:
        return max(1.0, min(float(sec), deadline - time.time()))

    def stopped() -> bool:
        return bool(stop_check and stop_check())

    return deadline, budgeted, stopped
