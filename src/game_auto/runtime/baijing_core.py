"""白荆回廊·底层核心原语（窗口定位/置顶/主界面识别/今日键/进度写入）。

分层约定：
- 本模块是白荆回廊子系统（``baijing_*``）的**最底层**，只依赖标准库、Win32/psutil、
  ``settings``、``services`` 与 ``services.screen_capture``，**禁止**导入任何其他
  ``baijing_*`` 模块或 ``foreground_flow_runner`` 顶层；
- 从 ``baijing_flow.py`` 拆出，消除 ``baijing_common`` / ``baijing_scene`` /
  ``baijing_tasklist`` / ``baijing_daily`` 等全部白荆模块对顶层编排器
  ``baijing_flow`` 的反向循环依赖；
- ``baijing_flow.py`` 重导出本模块符号以兼容旧调用与测试打桩点。
"""

from __future__ import annotations

import ctypes
import logging
import os
import time
from typing import Dict, Optional, Tuple

import numpy as np
import psutil
from PIL import Image
import win32api
import win32con
import win32gui
import win32process

from ..services.screen_capture import grab_screen
from ..settings.paths import TEMPLATES_DIR, WORKFLOW_DB_PATH
from .flow_primitives import sleep_interruptible


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。"""
    return sleep_interruptible(seconds, stop_check)


_LOGGER = logging.getLogger("GameAutomation")

# 模板路径
_TPL = {
    "launcher_start": str(TEMPLATES_DIR / "白荆回廊-开始游戏.png"),
    "close_announce": str(TEMPLATES_DIR / "白荆回廊-关闭公告.png"),
    "enter_game": str(TEMPLATES_DIR / "白荆回廊-进入游戏.png"),
    "tap_continue": str(TEMPLATES_DIR / "白荆回廊-点击屏幕继续.png"),
    "close": str(TEMPLATES_DIR / "白荆回廊-关闭.png"),
    "main_ui": str(TEMPLATES_DIR / "白荆回廊-主界面.png"),
}

# 游戏本体进程名（启动器点击「开始游戏」后由它拉起）
GAME_PROCESS = "GateMK-Win64-Shipping.exe"
# 启动器进程名（用于日志/忽略判断）
LAUNCHER_PROCESS = "Seed_OB_Prod.exe"

BAIJING_GAME_KEY = "baijing"
BAIJING_GAME_NAME = "白荆回廊"
# 验证截图：卡片内压缩预览宽（像素），原图按比例缩放后转 JPEG
BAIJING_VERIFY_MAX_WIDTH = 480
BAIJING_VERIFY_JPEG_QUALITY = 72
# 仅保留最近 N 天截图
BAIJING_VERIFY_KEEP_DAYS = 7

# ════════════════ 动态主界面识别配置 ════════════════
# 单次识别预算（秒）：全速循环，最多 3 秒给出判定
MAIN_UI_DETECT_BUDGET_SEC = 3.0
# 连续命中帧数：主界面模板需连续命中这么多帧才判定为主界面，
# 用于对抗动态背景动画导致的瞬时失配（少数字帧未命中即重置计数）。
MAIN_UI_CONSECUTIVE_FRAMES = 5
# 模板匹配阶梯阈值（取最高满足者），用于判定单帧是否命中主界面
MAIN_UI_TEMPLATE_THRESHOLDS = (0.9, 0.85, 0.8)


def _find_game_window(logger: logging.Logger, process_name: str = GAME_PROCESS) -> Optional[int]:
    """通过进程名查找可见的顶级窗口句柄（取最大窗口）。"""
    found = []

    def _enum(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            proc = psutil.Process(pid)
            if proc.name().lower() == process_name.lower():
                title = win32gui.GetWindowText(hwnd)
                if title:  # 只要有标题的顶级窗口
                    found.append(hwnd)
        except Exception as exc:
            logger.debug("[白荆回廊] 枚举窗口失败: %s", exc)

    try:
        win32gui.EnumWindows(_enum, None)
    except Exception as e:
        logger.debug("[白荆回廊] EnumWindows 异常: %s", e)

    if not found:
        return None
    best = max(found, key=lambda h: win32gui.GetWindowRect(h)[2] - win32gui.GetWindowRect(h)[0])
    return best


def _focus_game_window(logger: logging.Logger, hwnd: Optional[int]):
    """聚焦游戏窗口，确保点击/按键能生效。

    绕过 Windows 前台锁限制：模拟 ALT 键 + AttachThreadInput 兜底；
    即使前台焦点拿不到，也强制把窗口提到最前，避免截图/OCR 被 IDE 等窗口遮挡。
    """
    if not hwnd:
        return
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
    except Exception as e:
        logger.debug("[白荆回廊] 还原最小化窗口失败: %s", e)
        return
    try:
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
    except Exception as exc:
        logger.debug("[白荆回廊] 模拟 Alt 键失败: %s", exc)
    foreground_ok = False
    try:
        win32gui.SetForegroundWindow(hwnd)
        foreground_ok = win32gui.GetForegroundWindow() == hwnd
    except Exception as e:
        logger.debug("[白荆回廊] SetForegroundWindow 失败: %s，尝试 AttachThreadInput", e)
    if not foreground_ok:
        try:
            fg = win32gui.GetForegroundWindow()
            fg_thread = win32process.GetWindowThreadProcessId(fg)[0]
            target_thread = win32process.GetWindowThreadProcessId(hwnd)[0]
            attached = False
            if fg_thread != target_thread:
                ctypes.windll.user32.AttachThreadInput(fg_thread, target_thread, True)
                attached = True
            try:
                win32gui.SetForegroundWindow(hwnd)
                foreground_ok = win32gui.GetForegroundWindow() == hwnd
            finally:
                if attached:
                    ctypes.windll.user32.AttachThreadInput(fg_thread, target_thread, False)
        except Exception as e:
            logger.debug("[白荆回廊] AttachThreadInput 聚焦失败: %s", e)
    flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
    try:
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
        win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    except Exception as e:
        logger.debug("[白荆回廊] SetWindowPos 置顶失败: %s", e)
    if foreground_ok:
        logger.debug("[白荆回廊] 已聚焦游戏窗口 HWND=%s", hwnd)
    else:
        logger.debug("[白荆回廊] 已置顶游戏窗口 HWND=%s（前台焦点可能未取得）", hwnd)


def _window_region(hwnd: Optional[int]) -> Optional[Tuple[int, int, int, int]]:
    """返回 (left, top, width, height) 窗口区域，失败返回 None。"""
    if not hwnd:
        return None
    try:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width = max(0, right - left)
        height = max(0, bottom - top)
        if width == 0 or height == 0:
            return None
        return left, top, width, height
    except Exception:
        return None


def _match_template_in_screenshot(
    template_img: Image.Image,
    screenshot: Image.Image,
    thresholds: Tuple[float, ...] = MAIN_UI_TEMPLATE_THRESHOLDS,
) -> Tuple[Optional[Tuple[int, int]], float]:
    """在已抓取的截图上直接做模板匹配，避免重复截图。"""
    try:
        import cv2

        tpl_gray = cv2.cvtColor(np.asarray(template_img), cv2.COLOR_RGB2GRAY)
        scr_gray = cv2.cvtColor(np.asarray(screenshot), cv2.COLOR_RGB2GRAY)
        if tpl_gray.shape[0] > scr_gray.shape[0] or tpl_gray.shape[1] > scr_gray.shape[1]:
            return None, 0.0
        match_result = cv2.matchTemplate(scr_gray, tpl_gray, cv2.TM_CCOEFF_NORMED)
        for thresh in thresholds:
            _, max_val, _, max_loc = cv2.minMaxLoc(match_result)
            if max_val >= thresh:
                h, w = tpl_gray.shape[:2]
                return (max_loc[0] + w // 2, max_loc[1] + h // 2), max_val
    except Exception as exc:
        _LOGGER.debug("[白荆回廊] 模板匹配异常: %s", exc)
    return None, 0.0


def detect_baijing_main_ui(
    logger: logging.Logger,
    hwnd: Optional[int],
    budget_sec: float = MAIN_UI_DETECT_BUDGET_SEC,
) -> Tuple[bool, Dict]:
    """纯模板匹配，全速连续判定是否处于主界面（本次不使用 OCR）。"""
    region = _window_region(hwnd)

    template_path = _TPL.get("main_ui", "")
    template_img: Optional[Image.Image] = None
    if template_path and os.path.exists(template_path):
        try:
            template_img = Image.open(template_path)
        except Exception as e:
            logger.debug("[白荆回廊] 主界面模板加载失败: %s", e)

    if template_img is None:
        logger.warning("[白荆回廊] 主界面模板缺失，无法做模板匹配: %s", template_path)
        return False, {"reason": "template_missing", "frames": 0, "elapsed_sec": 0.0}

    start = time.perf_counter()
    deadline = start + budget_sec

    frame_count = 0
    consecutive = 0
    last_center: Optional[Tuple[int, int]] = None
    last_conf = 0.0
    last_log = start

    while time.perf_counter() < deadline:
        frame_count += 1
        current_region = _window_region(hwnd) if hwnd else region
        if current_region:
            region = current_region

        try:
            screenshot = grab_screen(region=region)
        except Exception as e:
            logger.debug("[白荆回廊] 主界面截图失败: %s", e)
            continue

        try:
            center, tpl_conf = _match_template_in_screenshot(template_img, screenshot)
        except Exception:
            center, tpl_conf = None, 0.0

        if center:
            consecutive += 1
            last_center = center
            last_conf = tpl_conf
            logger.info(
                "[白荆回廊] 主界面模板命中（第 %s 帧连续命中）@ %s (置信度 %.2f)",
                consecutive, center, tpl_conf,
            )
            if consecutive >= MAIN_UI_CONSECUTIVE_FRAMES:
                elapsed = time.perf_counter() - start
                evidence = {
                    "reason": "consecutive_template_matched",
                    "consecutive": consecutive,
                    "template_center": last_center,
                    "template_conf": last_conf,
                    "frames": frame_count,
                    "elapsed_sec": elapsed,
                }
                logger.info(
                    "[白荆回廊] 连续 %s 帧命中主界面模板，判定已处于主界面（共 %s 帧，耗时 %.2fs）",
                    consecutive, frame_count, elapsed,
                )
                return True, evidence
        else:
            if consecutive > 0:
                logger.debug(
                    "[白荆回廊] 主界面模板本帧未命中，连续命中计数重置（之前 %s）",
                    consecutive,
                )
            consecutive = 0

        now = time.perf_counter()
        if now - last_log >= 1.0:
            logger.debug(
                "[白荆回廊] 主界面识别中… 已识别 %s 帧，当前连续命中 %s",
                frame_count, consecutive,
            )
            last_log = now

    elapsed = time.perf_counter() - start
    evidence = {
        "reason": "budget_exhausted",
        "consecutive": consecutive,
        "template_center": last_center,
        "template_conf": last_conf,
        "frames": frame_count,
        "elapsed_sec": elapsed,
    }
    logger.info(
        "[白荆回廊] %.1fs 内未连续 %s 帧命中主界面模板（最多连续 %s 帧，共 %s 帧），继续常态匹配",
        budget_sec,
        MAIN_UI_CONSECUTIVE_FRAMES,
        consecutive,
        frame_count,
    )
    return False, evidence


def _baijing_today_key() -> str:
    """与 daily_progress_tracker._today_key 同步：04:00 为日界。"""
    try:
        from ..services.daily_progress_tracker import _today_key as _dp_today

        return _dp_today()
    except Exception:
        import time as _t

        tm = _t.localtime()
        if tm.tm_hour < 4:
            tm_y = _t.localtime(_t.time() - 86400)
            return _t.strftime("%Y-%m-%d", tm_y)
        return _t.strftime("%Y-%m-%d", tm)


def _resolve_baijing_window(logger: logging.Logger) -> Optional[int]:
    """优先按进程名定位白荆窗口，失败回退标题前缀 '白荆回廊'。"""
    hwnd = _find_game_window(logger, GAME_PROCESS)
    if hwnd:
        return hwnd
    try:
        import win32gui as _wg

        found = []

        def _cb(h, _):
            if not _wg.IsWindowVisible(h):
                return
            t = _wg.GetWindowText(h) or ""
            if "白荆回廊" in t:
                found.append(h)

        _wg.EnumWindows(_cb, None)
        if found:
            best = max(found, key=lambda h: _wg.GetWindowRect(h)[2] - _wg.GetWindowRect(h)[0])
            logger.info("[白荆回廊] 通过标题回退定位窗口 HWND=%s", best)
            return best
    except Exception as exc:
        logger.debug("[白荆回廊] 标题回退定位窗口失败: %s", exc)
    return None


def _record_baijing_task(
    logger: logging.Logger,
    task_key: str,
    task_name: str,
    status: str,
    message: str = "",
    extra: Optional[Dict] = None,
):
    """写 daily_progress，失败不抛异常。"""
    try:
        from ..services.daily_progress_tracker import get_tracker

        tracker = get_tracker(str(WORKFLOW_DB_PATH))
        tracker.record_task(
            game_key=BAIJING_GAME_KEY,
            game_name=BAIJING_GAME_NAME,
            task_key=task_key,
            task_name=task_name,
            status=status,
            source="script",
            message=message,
            extra=extra or {},
        )
    except Exception as e:
        logger.warning("[白荆回廊] 写入进度失败 %s: %s", task_key, e)
