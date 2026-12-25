"""流程执行底层原语（R0 叶子模块，零 runtime 内部依赖）。

职责：
- 停止检查与任务心跳透传（``stop_requested`` / ``heartbeat_beat`` / ``sleep_interruptible``）；
- 硬件扫描码键位别名表（``SCANCODE_VK_ALIASES``，供 ``flow_config_schema`` 离线校验）；
- 窗口置顶租约与前台唤醒（``focus_window`` / ``focus_window_impl`` / ``expire_topmost_impl``）；
- 前台按住式点击与紧急停止异常（``FailSafeAborted`` / ``pyautogui_click_guarded``）。

分层约定：
- 本模块只依赖标准库、Win32/pyautogui 与 ``services.task_heartbeat_watchdog``，
  **禁止**导入 ``runtime`` 包内任何其他模块；
- ``ocr_click_tester``、``flow_config_schema``、``ocr_poll``、``tray_activation``、
  ``genshin_unlocker`` 等底层/辅助模块统一依赖本模块，不再反向导入顶层编排器
  ``foreground_flow_runner``。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable, Dict, Optional

from ..services.task_heartbeat_watchdog import beat_thread_heartbeat

_LOGGER = logging.getLogger("GameAutomation")

# VK_SHIFT=0x10, VK_CONTROL=0x11, VK_MENU=0x12：直接用标准 Win32 常量值，
# 使 flow_config_schema 在无 pywin32 的纯静态校验环境也能拿到完整键位表。
SCANCODE_VK_ALIASES: Dict[str, int] = {
    "esc": 27, "escape": 27, "enter": 13, "return": 13, "tab": 9,
    "space": 32, "backspace": 8,
    "oem3": 0xC0, "grave": 0xC0, "tilde": 0xC0,
    "~": 0xC0, "`": 0xC0, "·": 0xC0,
    "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
    **{f"f{i}": 111 + i for i in range(1, 13)},  # VK_F1=112 ... VK_F12=123
}


def stop_requested(stop_check: Optional[Callable[[], bool]]) -> bool:
    """流程内统一的停止标志检查。stop_check 为 None 时永不停止。"""
    if stop_check is None:
        return False
    try:
        return bool(stop_check())
    except Exception:
        return False


def heartbeat_beat() -> None:
    """任务线程心跳透传（非任务线程为空操作）。"""
    beat_thread_heartbeat()


def sleep_interruptible(
    seconds: float,
    stop_check: Optional[Callable[[], bool]] = None,
    step: float = 0.25,
) -> bool:
    """可被停止标志打断的睡眠。返回 False 表示期间收到了停止请求。"""
    remaining = float(seconds)
    while remaining > 0:
        if stop_requested(stop_check):
            return False
        heartbeat_beat()
        time.sleep(min(step, remaining))
        remaining -= step
    return not stop_requested(stop_check)


# ── 置顶租约与前台唤醒 ─────────────────────────────────────────────────────

_TOPMOST_LEASE_SEC = 1.5
_TOPMOST_LOCK = threading.Lock()
_TOPMOST_TIMER: Optional[threading.Timer] = None
_TOPMOST_HWND: Optional[int] = None


def _restore_topmost_impl(hwnd: int, gui=None) -> None:
    import win32con
    import win32gui as _default_gui

    g = gui or _default_gui
    try:
        g.SetWindowPos(
            hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )
    except Exception as exc:
        _LOGGER.debug("[窗口] 取消置顶失败: %s", exc)


def expire_topmost_impl(hwnd: int, *, gui=None) -> None:
    global _TOPMOST_TIMER, _TOPMOST_HWND
    with _TOPMOST_LOCK:
        if _TOPMOST_HWND != hwnd:
            return
        _TOPMOST_HWND = None
        timer, _TOPMOST_TIMER = _TOPMOST_TIMER, None
    if timer is not None:
        timer.cancel()
    _restore_topmost_impl(hwnd, gui=gui)


def _hold_topmost_impl(hwnd: int, *, gui=None) -> None:
    global _TOPMOST_TIMER, _TOPMOST_HWND
    old = None
    with _TOPMOST_LOCK:
        if _TOPMOST_TIMER is not None:
            _TOPMOST_TIMER.cancel()
        if _TOPMOST_HWND is not None and _TOPMOST_HWND != hwnd:
            old = _TOPMOST_HWND
        _TOPMOST_HWND = hwnd
        timer = threading.Timer(
            _TOPMOST_LEASE_SEC,
            expire_topmost_impl,
            args=(hwnd,),
            kwargs={"gui": gui},
        )
        timer.daemon = True
        _TOPMOST_TIMER = timer
        timer.start()
    if old is not None:
        _restore_topmost_impl(old, gui=gui)


def focus_window_impl(hwnd: int, *, gui=None, api=None) -> None:
    """置顶与抢前台分两步独立执行；允许注入 gui/api 以便 foreground_flow_runner 测试打桩。"""
    import win32api as _default_api
    import win32con
    import win32gui as _default_gui

    g = gui or _default_gui
    a = api or _default_api

    try:
        if g.IsIconic(hwnd):
            g.ShowWindow(hwnd, 9)
    except Exception as exc:
        _LOGGER.debug("[窗口] 还原最小化失败: %s", exc)

    try:
        g.SetWindowPos(
            hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )
        _hold_topmost_impl(hwnd, gui=g)
    except Exception as exc:
        _LOGGER.debug("[窗口] SetWindowPos 置顶失败: %s", exc)

    try:
        try:
            a.keybd_event(win32con.VK_MENU, 0, 0, 0)
            a.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        except Exception as exc:
            _LOGGER.debug("[窗口] 模拟 Alt 键失败: %s", exc)
        g.SetForegroundWindow(hwnd)
    except Exception as exc:
        _LOGGER.debug("[窗口] SetForegroundWindow 失败（置顶已单独执行）: %s", exc)


def focus_window(hwnd: int) -> None:
    focus_window_impl(hwnd)


# ── 前台点击防护收口 ─────────────────────────────────────────────────────


class FailSafeAborted(Exception):
    """自动化紧急停止收口（watchdog 心跳丢失 / GUI 停止 / stop_check 触发）。"""


_FAILSAFE_HINT = "自动化已停止（watchdog 心跳 / GUI 停止 / stop_check）。"

try:
    DEFAULT_CLICK_HOLD_SEC = max(0.0, float(os.environ.get("GAMEAUTO_CLICK_HOLD_SEC", "0.06")))
except (TypeError, ValueError):
    DEFAULT_CLICK_HOLD_SEC = 0.06


def pyautogui_click_guarded(
    x: int,
    y: int,
    clicks: int = 1,
    interval: float = 0.2,
    button: str = "left",
    hold_sec: Optional[float] = None,
) -> None:
    """供底层模块（如 ocr_click_tester）使用的前台按住式点击收口。"""
    import pyautogui

    pyautogui.FAILSAFE = False
    hold = DEFAULT_CLICK_HOLD_SEC if hold_sec is None else max(0.0, float(hold_sec))
    count = max(1, int(clicks))
    try:
        if hold > 0:
            pyautogui.moveTo(int(x), int(y))
            for i in range(count):
                pyautogui.mouseDown(button=button)
                try:
                    time.sleep(hold)
                finally:
                    pyautogui.mouseUp(button=button)
                if i + 1 < count and interval:
                    time.sleep(interval)
        else:
            pyautogui.click(int(x), int(y), clicks=count, interval=interval, button=button)
    except pyautogui.FailSafeException as exc:
        _LOGGER.warning("[fail-safe] %s", _FAILSAFE_HINT)
        raise FailSafeAborted(_FAILSAFE_HINT) from exc
