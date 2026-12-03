"""蓝色星原进主世界：ok-ap 页面拓扑、弹窗恢复与 ESC 兜底的 GameAuto 移植。"""

from __future__ import annotations

import logging
import os
import time
from functools import lru_cache
from typing import Callable, Optional, Sequence, Tuple

import cv2
import numpy as np
from PIL import Image

from ..settings.paths import TEMPLATES_DIR

LOGGER = logging.getLogger("GameAutomation")
LOG_TAG = "[蓝色星原]"
GAME_PROCESS = "azurpromilia.exe"
TEMPLATE_DIR = str(TEMPLATES_DIR / "azur_promilia")

MAIN_TEMPLATE = os.path.join(TEMPLATE_DIR, "char_button.png")
MAIN_ROI = (0.90, 0.00, 1.00, 0.12)
LOGIN_TEMPLATE = os.path.join(TEMPLATE_DIR, "login_out.png")
LOGIN_ROI = (0.90, 0.90, 1.00, 1.00)
CLAIM_TEMPLATE = os.path.join(TEMPLATE_DIR, "claim_popup.png")
CONFIRM_TEMPLATES = (
    os.path.join(TEMPLATE_DIR, "confirm_button.png"),
    os.path.join(TEMPLATE_DIR, "confirm_button_2.png"),
    os.path.join(TEMPLATE_DIR, "confirm_button_3.png"),
)
CONFIRM_ROIS = {
    CONFIRM_TEMPLATES[0]: (0.52, 0.53, 0.70, 0.72),
    CONFIRM_TEMPLATES[1]: (0.65, 0.72, 0.83, 0.90),
    CONFIRM_TEMPLATES[2]: (0.50, 0.54, 0.66, 0.72),
}
CLAIM_ROI = (0.40, 0.29, 0.60, 0.49)
CLAIM_CLOSE_RATIO = (0.50155, 0.89210)

# 对齐 ok-ap 的 check_feature；认不出时仍走弹窗与 ESC 兜底。
SUBPAGE_TEMPLATES = (
    ("菜单", "menu_backpack.png", "white", 0.80),
    ("家园", "home_kibo_manage.png", None, 0.80),
    ("家园建筑", "home_building_check.png", None, 0.80),
    ("家园制作台", "home_building_crafting_table.png", None, 0.60),
    ("家园花盆", "home_building_pot.png", None, 0.60),
    ("家园餐厅", "home_restaurant_check.png", None, 0.80),
    ("委托", "commission_check.png", None, 0.80),
    ("委托材料", "commission_daily_material_check.png", None, 0.80),
    ("委托首领", "commission_daily_boss_check.png", None, 0.80),
    ("委托装备", "commission_daily_equipment_check.png", None, 0.80),
    ("邮件", "mail_button_claim_all.png", "white", 0.80),
    ("商店", "shop_check.png", "white", 0.80),
    ("日常活跃", "active_daily_check.png", "non_white", 0.80),
    ("周常活跃", "active_weekly_check.png", "non_white", 0.80),
    ("大月卡任务", "big_month_card_task_check.png", None, 0.80),
    ("大月卡奖励", "big_month_card_reward_check.png", None, 0.80),
    ("大月卡", "big_month_card_check.png", None, 0.80),
)
SUBPAGE_ROIS = {
    "menu_backpack.png": (0.0880, 0.8630, 0.1974, 0.9843),
    "home_kibo_manage.png": (0.8750, 0.8231, 0.9922, 0.9528),
    "home_building_check.png": (0.8297, 0.0954, 0.9698, 0.2546),
    "home_building_crafting_table.png": (0.0740, 0.2231, 0.2323, 0.3852),
    "home_building_pot.png": (0.0854, 0.5019, 0.2292, 0.6694),
    "home_restaurant_check.png": (0.4375, 0.1296, 0.5615, 0.2593),
    "commission_check.png": (0.3036, 0.9074, 0.4099, 1.0000),
    "commission_daily_material_check.png": (0.2521, 0.8157, 0.3687, 0.9713),
    "commission_daily_boss_check.png": (0.4464, 0.8148, 0.5630, 0.9694),
    "commission_daily_equipment_check.png": (0.6401, 0.8130, 0.7578, 0.9722),
    "mail_button_claim_all.png": (0.2771, 0.6954, 0.3938, 0.8333),
    "shop_check.png": (0.0000, 0.0000, 0.0943, 0.1130),
    "active_daily_check.png": (0.4234, 0.0000, 0.5438, 0.1130),
    "active_weekly_check.png": (0.4589, 0.0000, 0.5740, 0.1130),
    "big_month_card_task_check.png": (0.5104, 0.9065, 0.6286, 1.0000),
    "big_month_card_reward_check.png": (0.3391, 0.9083, 0.4568, 1.0000),
    "big_month_card_check.png": (0.0125, 0.5222, 0.1474, 0.6861),
}

WHITE_HSV_LOWER = (0, 0, 200)
WHITE_HSV_UPPER = (180, 50, 255)
ACTION_COOLDOWN_SEC = 1.5
MAIN_RECHECK_SEC = 0.5

# 窗口重抓口径（2026-12-02 #607/#620）：进程存在 ≠ 窗口存在。AZUR_MONTHLY 拉起
# 游戏后 run_flow 按启动 PID 抓到的常是引导期临时窗口（Unity 起真窗口/换进程
# 承载时它会被关掉），句柄失效不再直接判死，按进程名重抓可见窗口继续恢复。
WINDOW_REFIND_BUDGET_SEC = 120.0   # 重抓总预算（step 可配 window_refind_sec）
WINDOW_POLL_SEC = 2.0              # 重抓轮询间隔
WINDOW_PROCESS_GRACE_SEC = 15.0    # 进程持续缺席超过宽限才判退出（window_process_grace_sec）


def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    try:
        return bool(stop_check and stop_check())
    except Exception:
        return False


def _sleep(seconds: float, stop_check: Optional[Callable[[], bool]]) -> bool:
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(max(0.0, float(seconds)), stop_check=stop_check)


def _hwnd_pid(hwnd: int) -> int:
    try:
        import win32process

        return int(win32process.GetWindowThreadProcessId(hwnd)[1])
    except Exception:
        return 0


def _process_name(pid: int) -> str:
    try:
        import psutil

        return (psutil.Process(pid).name() or "").lower()
    except Exception:
        return ""


def _window_alive(hwnd: int) -> bool:
    try:
        import win32gui

        return bool(hwnd) and bool(win32gui.IsWindow(hwnd))
    except Exception:
        return False


def _game_process_running() -> bool:
    """游戏进程是否存在——与窗口是否存在分开判（2026-12-02 用户口径）。"""
    try:
        import psutil

        for proc in psutil.process_iter(attrs=("name",)):
            if (proc.info.get("name") or "").lower() == GAME_PROCESS:
                return True
    except Exception:
        pass
    return False


def _iter_game_windows():
    """枚举蓝色星原进程当前可见的顶层窗口，按面积降序。

    引导期可能出现临时小窗（启动器/闪屏），Unity 起真窗口时会把它关掉，
    所以每次调用都实时枚举，由调用方在预算内轮询重抓。
    """
    import win32gui
    import win32process

    found = []

    def _callback(hwnd, _):
        try:
            if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd):
                return
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if _process_name(pid) != GAME_PROCESS:
                return
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            width, height = right - left, bottom - top
            if width <= 0 or height <= 0:
                return
            if left <= -30000 and top <= -30000:  # 最小化窗口的占位矩形
                return
            found.append((int(hwnd), int(pid), int(width), int(height)))
        except Exception:
            return

    try:
        win32gui.EnumWindows(_callback, None)
    except Exception:
        return []
    found.sort(key=lambda item: item[2] * item[3], reverse=True)
    return found


def _ensure_game_window(logger, hwnd, budget_sec, stop_check, grace_sec):
    """拿到一个「进程匹配且活着的可见窗口」，返回 (hwnd, pid, 失败原因)。

    传入句柄健康（IsWindow 且进程匹配）时原样接手，不产生等待、不碰系统枚举；
    否则按进程名在预算内轮询重抓：进程在但窗口没出就继续等，进程持续缺席
    超过宽限才判退出。窗口句柄失效 ≠ 游戏没了（#607/#620：引导窗口被
    Unity 关掉是正常路径）。
    """
    if _window_alive(hwnd) and _process_name(_hwnd_pid(hwnd)) == GAME_PROCESS:
        return hwnd, _hwnd_pid(hwnd), ""

    if _window_alive(hwnd) and not _game_process_running():
        # 句柄活着但进程不对，且游戏进程根本没在跑：拉起已失败，等不出结果
        reason = (
            f"窗口进程不是 {GAME_PROCESS}（当前: {_process_name(_hwnd_pid(hwnd)) or '?'}，"
            "游戏进程未运行）"
        )
        logger.error("%s %s", LOG_TAG, reason)
        return None, None, reason

    if _window_alive(hwnd):
        wait_reason = f"传入窗口进程不是 {GAME_PROCESS}（当前: {_process_name(_hwnd_pid(hwnd)) or '?'}）"
    else:
        wait_reason = "传入窗口句柄已失效"
    logger.warning(
        "%s %s，按进程名重抓游戏窗口（预算 %.0fs，进程缺席宽限 %.0fs）",
        LOG_TAG, wait_reason, budget_sec, grace_sec,
    )

    deadline = time.monotonic() + budget_sec
    absent_since: Optional[float] = None
    while True:
        if _stopped(stop_check):
            return None, None, "用户请求停止"
        _heartbeat()
        candidates = _iter_game_windows()
        if candidates:
            new_hwnd, new_pid, width, height = candidates[0]
            logger.info(
                "%s 已接管游戏窗口 HWND=%s PID=%s（%dx%d）",
                LOG_TAG, new_hwnd, new_pid, width, height,
            )
            return new_hwnd, new_pid, ""
        now = time.monotonic()
        if _game_process_running():
            absent_since = None
        elif absent_since is None:
            absent_since = now
        if absent_since is not None and now - absent_since >= grace_sec:
            reason = f"游戏进程已退出（连续 {now - absent_since:.0f}s 未检测到 {GAME_PROCESS}）"
            logger.error("%s %s", LOG_TAG, reason)
            return None, None, reason
        if now >= deadline:
            if absent_since is None:
                reason = f"等待游戏窗口超时（进程仍在运行，等 {budget_sec:.0f}s 未见可用窗口）"
            else:
                reason = f"游戏进程已退出（连续 {now - absent_since:.0f}s 未检测到 {GAME_PROCESS}）"
            logger.error("%s %s", LOG_TAG, reason)
            return None, None, reason
        if not _sleep(WINDOW_POLL_SEC, stop_check):
            return None, None, "用户请求停止"


def _window_region(hwnd: int):
    from .ocr_click_tester import _ensure_window_region

    return _ensure_window_region(hwnd)


def _focus(hwnd: int) -> None:
    from .foreground_flow_runner import _focus_window

    _focus_window(hwnd)


def _click(hwnd: int, center) -> bool:
    from .foreground_flow_runner import _click_window_local

    region = _window_region(hwnd)
    if region is None:
        return False
    left, top, _, _ = region
    return bool(_click_window_local(hwnd, int(center[0]) - left, int(center[1]) - top))


def _foreground_ready(hwnd: int) -> bool:
    from .foreground_flow_runner import _same_process_window

    try:
        import win32gui

        foreground = win32gui.GetForegroundWindow()
    except Exception:
        return False
    return bool(foreground and (foreground == hwnd or _same_process_window(foreground, hwnd)))


def _press_escape(logger, hwnd: int) -> bool:
    from .foreground_flow_runner import press_key_scancode

    if not _foreground_ready(hwnd):
        _focus(hwnd)
    if not _foreground_ready(hwnd):
        logger.warning("%s 目标窗口不在前台，拒绝向其他程序发送 ESC", LOG_TAG)
        return False
    press_key_scancode("escape")
    return True


def _heartbeat() -> None:
    from .foreground_flow_runner import _heartbeat_beat

    _heartbeat_beat()


@lru_cache(maxsize=64)
def _load_template(path: str, mask_mode: Optional[str]):
    with Image.open(path) as image:
        bgr = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    if mask_mode is None:
        return bgr, None

    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(WHITE_HSV_LOWER, dtype=np.uint8),
                       np.array(WHITE_HSV_UPPER, dtype=np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((2, 2), np.uint8))
    if mask_mode == "non_white":
        mask = cv2.bitwise_not(mask)
    elif mask_mode != "white":
        raise ValueError(f"未知模板掩膜: {mask_mode}")
    return bgr, mask


def _match_template(
    hwnd: int,
    template_path: str,
    roi: Tuple[float, float, float, float],
    scales: Sequence[float],
    threshold: float,
    mask_mode: Optional[str] = None,
):
    """在窗口 ROI 内做彩色模板匹配，返回 (屏幕 x, 屏幕 y, 分数)。"""
    region = _window_region(hwnd)
    if region is None or not os.path.isfile(template_path):
        return None
    left, top, width, height = region
    if width <= 0 or height <= 0:
        return None

    from .ocr_click_tester import grab_screen

    rx = max(0, min(width - 1, int(width * roi[0])))
    ry = max(0, min(height - 1, int(height * roi[1])))
    rw = max(1, min(width - rx, int(width * (roi[2] - roi[0]))))
    rh = max(1, min(height - ry, int(height * (roi[3] - roi[1]))))
    try:
        shot = grab_screen((left + rx, top + ry, rw, rh))
        if shot is None:
            return None
        search = cv2.cvtColor(np.asarray(shot.convert("RGB")), cv2.COLOR_RGB2BGR)
        template, mask = _load_template(template_path, mask_mode)
    except Exception as exc:
        LOGGER.debug("%s 模板读取/截图失败 %s: %s", LOG_TAG, os.path.basename(template_path), exc)
        return None

    best = None
    for scale in scales:
        scale = float(scale)
        if scale <= 0:
            continue
        tw = max(1, int(round(template.shape[1] * scale)))
        th = max(1, int(round(template.shape[0] * scale)))
        if tw > rw or th > rh:
            continue
        interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        scaled = cv2.resize(template, (tw, th), interpolation=interpolation)
        scaled_mask = None
        if mask is not None:
            scaled_mask = cv2.resize(mask, (tw, th), interpolation=cv2.INTER_NEAREST)
            if not np.any(scaled_mask):
                continue
        try:
            result = cv2.matchTemplate(search, scaled, cv2.TM_CCOEFF_NORMED, mask=scaled_mask)
        except cv2.error:
            continue
        np.nan_to_num(result, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
        _, score, _, loc = cv2.minMaxLoc(result)
        if score >= float(threshold):
            center = (left + rx + int(loc[0] + tw / 2), top + ry + int(loc[1] + th / 2))
            if best is None or score > best[2]:
                best = (center[0], center[1], float(score))
    return best


def _known_subpage(logger, hwnd: int, scales, threshold: float) -> Optional[str]:
    for label, filename, mask_mode, page_threshold in SUBPAGE_TEMPLATES:
        hit = _match_template(
            hwnd,
            os.path.join(TEMPLATE_DIR, filename),
            SUBPAGE_ROIS[filename],
            scales,
            min(threshold, page_threshold),
            mask_mode,
        )
        if hit:
            logger.info("%s 识别到已知子页「%s」@ %s（%.2f）", LOG_TAG, label, hit[:2], hit[2])
            return label
    return None


def _handle_popup(logger, hwnd: int, scales, threshold: float, logged_in: bool):
    if not logged_in:
        hit = _match_template(hwnd, LOGIN_TEMPLATE, LOGIN_ROI, scales, threshold, "non_white")
        if hit:
            region = _window_region(hwnd)
            if region:
                left, top, width, height = region
                if _click(hwnd, (left + width // 2, top + height // 2)):
                    logger.info("%s 点击登录页中央进入游戏", LOG_TAG)
                    return True

    for path in CONFIRM_TEMPLATES:
        hit = _match_template(hwnd, path, CONFIRM_ROIS[path], scales, threshold)
        if hit:
            if _click(hwnd, hit):
                logger.info("%s 点击确认弹窗 @ %s（%.2f）", LOG_TAG, hit[:2], hit[2])
                return True

    hit = _match_template(hwnd, CLAIM_TEMPLATE, CLAIM_ROI, scales, 0.97)
    if hit:
        region = _window_region(hwnd)
        if region:
            left, top, width, height = region
            center = (
                left + int(width * CLAIM_CLOSE_RATIO[0]),
                top + int(height * CLAIM_CLOSE_RATIO[1]),
            )
            if _click(hwnd, center):
                logger.info("%s 点击底部空白处关闭领奖弹窗 @ %s", LOG_TAG, center)
                return True
    return False


def enter_main_interface(
    logger: logging.Logger,
    hwnd: int,
    step: dict,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]] = None,
    flow_key: str = "",
) -> Tuple[bool, str, Optional[int], Optional[int]]:
    """把蓝色星原画面恢复到主世界，返回 (ok, message, hwnd, pid)。

    窗口口径（2026-12-02，#607/#620）：进程存在 ≠ 窗口存在。AZUR_MONTHLY 拉起
    游戏后 run_flow 按启动 PID 抓到的常是引导期临时窗口，Unity 起真窗口/换进程
    承载时它会被关掉——句柄失效不再直接判「游戏窗口已关闭」，而是按进程名在
    预算（step 可配 window_refind_sec，默认 120s）内重抓可见窗口继续恢复；
    进程持续缺席超过宽限（window_process_grace_sec，默认 15s）才判退出。
    """
    required = [MAIN_TEMPLATE, LOGIN_TEMPLATE, CLAIM_TEMPLATE, *CONFIRM_TEMPLATES]
    required.extend(os.path.join(TEMPLATE_DIR, item[1]) for item in SUBPAGE_TEMPLATES)
    missing = [path for path in required if not os.path.isfile(path)]
    if missing:
        return False, f"模板缺失: {', '.join(os.path.basename(p) for p in missing)}", hwnd, None

    refind_budget = max(
        5.0, float(step.get("window_refind_sec", WINDOW_REFIND_BUDGET_SEC) or WINDOW_REFIND_BUDGET_SEC)
    )
    grace_sec = max(
        1.0, float(step.get("window_process_grace_sec", WINDOW_PROCESS_GRACE_SEC) or WINDOW_PROCESS_GRACE_SEC)
    )
    hwnd, pid, acquire_reason = _ensure_game_window(logger, hwnd, refind_budget, stop_check, grace_sec)
    if hwnd is None:
        return False, acquire_reason, hwnd, None

    timeout = max(1.0, float(step.get("timeout_sec", 90) or 90))
    deadline = time.monotonic() + timeout
    threshold = float(step.get("template_confidence", min(confidences) if confidences else 0.80) or 0.80)
    region = _window_region(hwnd)
    if region is None:
        return False, "游戏窗口区域不可用", hwnd, pid
    width = int(region[2])
    configured_scales = step.get("template_scales") or scales or []
    scale_candidates = [width / 1920.0, *configured_scales]
    scale_candidates = sorted({round(float(value), 4) for value in scale_candidates if float(value) > 0})
    main_hits = 0
    logged_in = False
    esc_enabled = bool(step.get("esc", True))

    while time.monotonic() < deadline:
        if _stopped(stop_check):
            return False, "用户请求停止", hwnd, pid
        if not _window_alive(hwnd):
            logger.warning(
                "%s 窗口句柄失效（HWND=%s），按进程名重抓（预算 %.0fs）",
                LOG_TAG, hwnd, refind_budget,
            )
            new_hwnd, new_pid, acquire_reason = _ensure_game_window(
                logger, hwnd, refind_budget, stop_check, grace_sec
            )
            if new_hwnd is None:
                return False, acquire_reason, hwnd, pid
            hwnd, pid = new_hwnd, new_pid
            region = _window_region(hwnd)
            if region is not None:
                width = int(region[2])
                configured_scales = step.get("template_scales") or scales or []
                scale_candidates = [width / 1920.0, *configured_scales]
                scale_candidates = sorted(
                    {round(float(value), 4) for value in scale_candidates if float(value) > 0}
                )
            main_hits = 0
            continue
        _heartbeat()
        _focus(hwnd)

        main = _match_template(hwnd, MAIN_TEMPLATE, MAIN_ROI, scale_candidates, threshold, "white")
        if main:
            logged_in = True
            main_hits += 1
            if main_hits >= 2:
                after_sleep = max(0.0, float(step.get("after_sleep", 0) or 0))
                if after_sleep and not _sleep(after_sleep, stop_check):
                    return False, "用户请求停止", hwnd, pid
                logger.info("%s 已进入主世界（连续 %d 帧）", LOG_TAG, main_hits)
                return True, "已进入主世界", hwnd, pid
            if not _sleep(MAIN_RECHECK_SEC, stop_check):
                return False, "用户请求停止", hwnd, pid
            continue
        main_hits = 0

        subpage = _known_subpage(logger, hwnd, scale_candidates, threshold)
        if subpage:
            if esc_enabled and _press_escape(logger, hwnd):
                logger.info("%s 已知子页「%s」按 ESC 返回主世界", LOG_TAG, subpage)
                action = "esc"
            else:
                action = "none"
        elif _handle_popup(logger, hwnd, scale_candidates, threshold, logged_in):
            action = "popup"
        elif esc_enabled and _press_escape(logger, hwnd):
            logger.info("%s 未识别页面，按 ESC 返回主世界", LOG_TAG)
            action = "esc"
        else:
            action = "none"

        if action == "none":
            if not _sleep(MAIN_RECHECK_SEC, stop_check):
                return False, "用户请求停止", hwnd, pid
        elif not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户请求停止", hwnd, pid

    message = f"等待主世界超时（{timeout:g}s）"
    logger.error("%s %s", LOG_TAG, message)
    return False, message, hwnd, pid
