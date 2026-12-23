"""白荆回廊（Seed / GateMK）启动器 + 游戏内自动化流程。

流程概览：
1. 点击启动器「开始游戏」→ 等待 GateMK-Win64-Shipping.exe 进程（游戏本体）
2. 游戏窗口内：点击「关闭公告」→ 点击「进入游戏」
3. 进入游戏后延长等待 60s（加载/过场）
4. 常态匹配阶段（动态背景，需多次匹配）：
   - 出现「点击屏幕继续」→ 点击（推进过场/对话）
   - 出现「关闭」→ 点击（关闭异常/未知弹窗）
   - 未知态 → 连续按 ESC 恢复（最多 10 次）
   - 纯模板匹配连续命中（默认 5 帧）识别到「主界面」→ 视为进入主界面，流程结束
   所有后续任务都从主界面这一页启动。

日常任务（2026-10-18 起重构）：不再回放固定坐标序列，改为视觉版流程
（见 runtime/baijing_daily.py）：主界面 → 点右侧「任务」按钮（OCR 优先+
模板兜底）→ 日常任务列表 → 一键/逐个领取 → 关闭列表回主界面。
验证 / 周常仍为固定点击序列回放（assets/click_sequences/白荆回廊-*.json）。

说明：
- 启动器可执行文件：Seed_OB_Prod.exe（位于版本目录 1.1.1.7 下）
- 游戏本体可执行文件：GateMK-Win64-Shipping.exe
- 启动器内「开始游戏」按钮通过模板 白荆回廊-开始游戏.png 联合 OCR 识别并点击
- 游戏内各 UI 通过模板匹配（白荆回廊-*.png）识别
"""

import ctypes
import logging
import os
import time
from typing import Dict, Optional, Tuple

import numpy as np
import psutil
import pyautogui
from PIL import Image
import win32api
import win32con
import win32gui
import win32process

from ..settings.paths import BAIJING_VERIFY_DIR, TEMPLATES_DIR, WORKFLOW_DB_PATH
from ..services.file_ownership import ensure_owner_full_control
from .foreground_flow_runner import _pyautogui_click_guarded
from .ocr_click_tester import (
    ocr_and_template_match,
    ocr_window_content,
    _find_by_template,
    _window_obscured_ratio,
    grab_screen,
)


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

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

# ── 一条龙固定序列名 ──
# 注意：日常已改为视觉版流程（runtime/baijing_daily.py，从主界面点「任务」进
# 日常任务列表），不再回放 BAIJING_DAILY_SEQ；该 JSON 保留作历史归档，
# 视觉流程连续失败时可人工回退使用。
BAIJING_DAILY_SEQ = "白荆回廊-日常"
BAIJING_VERIFY_SEQ = "白荆回廊-验证"
BAIJING_WEEKLY_SEQ = "白荆回廊-每周商店购买"
BAIJING_GAME_KEY = "baijing"
BAIJING_GAME_NAME = "白荆回廊"
# 验证截图：卡片内压缩预览宽（像素），原图按比例缩放后转 JPEG
BAIJING_VERIFY_MAX_WIDTH = 480
BAIJING_VERIFY_JPEG_QUALITY = 72
# 仅保留最近 N 天截图
BAIJING_VERIFY_KEEP_DAYS = 7

# 进入游戏后的固定加载/过场等待秒数（已延长至 60s，定案）
ENTER_GAME_WAIT_SEC = 60
# 等待游戏本体进程超过这个秒数仍未启动 → 触发一次启动器状态诊断（写日志+失败原因）
PROCESS_WAIT_DIAGNOSIS_SEC = 60

# ── 启动器更新提示（2026-11-05 实锤）──
# 游戏维护后启动器会弹「检测到游戏有新版本，请确认是否更新？」+ 取消/确定。
# 旧流程只找「开始游戏」，不点「确定」→ 游戏本体进程永远起不来（300s 超时）。
# 更新下载可能很久，确认过一次后等待上限放宽到 30 分钟（按停止键仍可中断）。
LAUNCHER_UPDATE_MARKERS = ("检测到游戏有新版本", "确认是否更新", "游戏有新版本")
LAUNCHER_UPDATE_CONFIRM_TEXTS = ("确定",)
UPDATE_WAIT_TIMEOUT_SEC = 1800
# 启动器仍在下载/校验时的界面特征（按钮文案会变成「更新中 xx%」「暂停」等）。
# 2026-12-03 事故：确认更新后脚本只等游戏进程、从不回头再点「开始游戏」，
# 下载完成（10:48:38）到超时（11:13:54）这 25 分钟全在空等。
LAUNCHER_BUSY_MARKERS = (
    "更新中",
    "下载中",
    "校验中",
    "正在更新",
    "正在下载",
    "正在校验",
    "暂停",
    "取消更新",
)
# 更新完成、启动器恢复可点后，重试点击「开始游戏」的最大轮数
UPDATE_RELAUNCH_MAX_ROUNDS = 30
# 每轮重试点击的间隔秒数（下载完成后通常第一轮就能命中）
UPDATE_RELAUNCH_INTERVAL_SEC = 20.0
# 判定「下载已完成」后，等启动器把按钮画回来再点的宽限秒数
UPDATE_RELAUNCH_SETTLE_SEC = 5.0
# 常态匹配阶段最大循环次数（每轮约 1~2s，足够覆盖正常载入与过场）
MAIN_LOOP_MAX_CYCLES = 150
# 连续 ESC 恢复的最大次数
MAX_CONSECUTIVE_ESC = 10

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
        logger.debug('[白荆回廊] EnumWindows 异常: %s', e)

    if not found:
        return None
    # 选最大的窗口（游戏窗口通常最大）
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
        # 绕过 Windows 前台锁限制：模拟 ALT 键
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
            logger.debug('[白荆回廊] SetForegroundWindow 失败: %s，尝试 AttachThreadInput', e)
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
                logger.debug('[白荆回廊] AttachThreadInput 聚焦失败: %s', e)
        # 无论前台焦点是否成功，都置顶一次，保证截图/OCR 拿到的是游戏画面
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
        try:
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
            win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        except Exception as e:
            logger.debug('[白荆回廊] SetWindowPos 置顶失败: %s', e)
        if foreground_ok:
            logger.debug('[白荆回廊] 已聚焦游戏窗口 HWND=%s', hwnd)
        else:
            logger.debug('[白荆回廊] 已置顶游戏窗口 HWND=%s（前台焦点可能未取得）', hwnd)
    except Exception as e:
        logger.debug('[白荆回廊] 聚焦游戏窗口失败: %s', e)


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


def _point_in_window(point: Tuple[int, int], hwnd: Optional[int]) -> bool:
    """命中点是否落在目标窗口矩形内（hwnd 为空 = 不限制）。"""
    if not hwnd:
        return True
    region = _window_region(hwnd)
    if not region:
        return False
    left, top, width, height = region
    x, y = point
    return left <= x < left + width and top <= y < top + height


def _point_covered_by_other_window(point: Tuple[int, int], hwnd: Optional[int]) -> bool:
    """命中点处的顶层窗口不是目标窗口 → 点下去点的是别的窗口（常见：跑日志的控制台）。

    矩形命中还不够：启动器只被控制台压住一角时，坐标仍在启动器矩形内，
    但那一像素上的窗口是控制台，合成点击会落在控制台上（2026-11-02 事故形态）。
    """
    if not hwnd:
        return False
    try:
        top = win32gui.WindowFromPoint((int(point[0]), int(point[1])))
    except Exception:
        return False
    if not top or top == hwnd:
        return False
    try:
        if win32gui.GetParent(top) == hwnd:
            return False  # 目标窗口自己的子窗口
    except Exception as exc:  # noqa: BLE001 - 判定不了就按被遮挡处理
        # GetParent 在窗口正在销毁时会抛 pywintypes.error。此时无法证明命中的是
        # 自己人，保守按"被遮挡"返回 True——多一次窗口置前，好过点到别人窗口上。
        _LOGGER.debug("[白荆回廊] 命中窗口父子关系判定失败 (hwnd=%s): %s", top, exc)
    return True


def _find_window_by_process(logger: logging.Logger, process_name: str) -> Optional[int]:
    """按进程名找可见顶级窗口（不要求窗口有标题），取面积最大的那个。

    `_find_game_window` 要求窗口有标题；启动器窗口标题在部分环境下可能为空，
    那样就一路落到"拒绝全屏识别"直接失败，所以这里补一条不挑标题的路径。
    """
    found = []

    def _enum(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if psutil.Process(pid).name().lower() == process_name.lower():
                found.append(hwnd)
        except Exception as exc:
            logger.debug("[白荆回廊] 枚举窗口失败: %s", exc)

    try:
        win32gui.EnumWindows(_enum, None)
    except Exception as e:
        logger.debug("[白荆回廊] EnumWindows 异常: %s", e)

    if not found:
        return None
    try:
        best = max(found, key=lambda h: win32gui.GetWindowRect(h)[2] - win32gui.GetWindowRect(h)[0])
    except Exception:
        best = found[0]
    return best


def _resolve_launcher_window(logger: logging.Logger) -> Optional[int]:
    """定位白荆启动器窗口（Seed_OB_Prod.exe），失败回退标题前缀 '白荆回廊'。

    2026-11-02 事故根因：点「开始游戏」时没限定窗口，OCR 全屏识别把跑日志的
    cmd 控制台里自己那行「启动: 点击启动器「开始游戏」按钮」当成了按钮，点在了
    控制台日志上 → 启动器没被点到 → 游戏本体进程 300s 起不来（失败 #145/#146）。
    定位到启动器窗口，识别范围才能被限定在窗口矩形内。
    """
    hwnd = _find_game_window(logger, LAUNCHER_PROCESS)
    if hwnd:
        logger.info('[白荆回廊] 启动器窗口已定位（进程 %s）HWND=%s', LAUNCHER_PROCESS, hwnd)
        return hwnd
    # 启动器窗口没有标题时，按进程找（不挑标题）
    hwnd = _find_window_by_process(logger, LAUNCHER_PROCESS)
    if hwnd:
        logger.info('[白荆回廊] 启动器窗口已定位（进程 %s，无标题）HWND=%s', LAUNCHER_PROCESS, hwnd)
        return hwnd
    # 回退：标题含「白荆回廊」（启动器主窗口标题实测带该前缀）。
    # 游戏本体窗口标题同样含该前缀，这里要排除掉。
    try:
        found = []

        def _cb(h, _):
            if not win32gui.IsWindowVisible(h):
                return
            if "白荆回廊" not in (win32gui.GetWindowText(h) or ""):
                return
            try:
                _, pid = win32process.GetWindowThreadProcessId(h)
                if psutil.Process(pid).name().lower() == GAME_PROCESS.lower():
                    return  # 游戏本体窗口，不是启动器
            except Exception as exc:  # noqa: BLE001 - 进程已退出/pywin32 错误都按"非游戏进程"
                # 拿不到进程名就无法排除这是游戏本体窗口；按候选收下，外层还会按
                # 面积取最大，且调用方只把它当"启动器窗口"用一次，误选代价可控。
                _LOGGER.debug("[白荆回廊] 回退枚举里进程名判定失败 (hwnd=%s): %s", h, exc)
            found.append(h)

        win32gui.EnumWindows(_cb, None)
        if found:
            best = max(found, key=lambda h: win32gui.GetWindowRect(h)[2] - win32gui.GetWindowRect(h)[0])
            logger.info('[白荆回廊] 通过标题回退定位启动器窗口 HWND=%s', best)
            return best
    except Exception as exc:
        logger.debug('[白荆回廊] 标题回退定位启动器窗口失败: %s', exc)
    return None


def _wait_launcher_window(logger: logging.Logger, timeout: float = 30.0, interval: float = 1.0) -> Optional[int]:
    """等待启动器窗口出现（启动器渲染/启动都要时间），超时返回 None。"""
    deadline = time.time() + timeout
    while True:
        hwnd = _resolve_launcher_window(logger)
        if hwnd:
            return hwnd
        if time.time() >= deadline:
            return None
        time.sleep(interval)


def _match_template_in_screenshot(
    template_img: Image.Image,
    screenshot: Image.Image,
    thresholds: Tuple[float, ...] = MAIN_UI_TEMPLATE_THRESHOLDS,
) -> Tuple[Optional[Tuple[int, int]], float]:
    """在已抓取的截图上直接做模板匹配，避免重复截图。

    返回 (中心坐标, 最高置信度)，未命中返回 (None, 0.0)。
    """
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
    """纯模板匹配，全速连续判定是否处于主界面（本次不使用 OCR）。

    在 budget_sec 内连续抓取屏幕（WGC GPU 直采），对每帧做
    白荆回廊-主界面.png 模板匹配：
      - 某帧命中 → 连续命中计数 +1；
      - 某帧未命中 → 连续命中计数清零（应对动态背景动画瞬时失配）；
      - 连续命中达到 MAIN_UI_CONSECUTIVE_FRAMES（默认 5）帧即判定为主界面。
    超时未达连续命中数则返回 False。
    """
    region = _window_region(hwnd)

    # 加载主界面模板图（PIL，避免 OpenCV 中文路径问题）
    template_path = _TPL.get("main_ui", "")
    template_img: Optional[Image.Image] = None
    if template_path and os.path.exists(template_path):
        try:
            template_img = Image.open(template_path)
        except Exception as e:
            logger.debug('[白荆回廊] 主界面模板加载失败: %s', e)

    if template_img is None:
        logger.warning('[白荆回廊] 主界面模板缺失，无法做模板匹配: %s', template_path)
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

        # ── 抓取一帧（WGC GPU 直采，优先窗口区域）──
        try:
            screenshot = grab_screen(region=region)
        except Exception as e:
            logger.debug('[白荆回廊] 主界面截图失败: %s', e)
            continue

        # ── 模板匹配（在已抓取的截图上直接匹配，避免重复 GDI 截图）──
        try:
            center, tpl_conf = _match_template_in_screenshot(template_img, screenshot)
        except Exception:
            center, tpl_conf = None, 0.0

        if center:
            consecutive += 1
            last_center = center
            last_conf = tpl_conf
            logger.info(
                '[白荆回廊] 主界面模板命中（第 %s 帧连续命中）@ %s (置信度 %.2f)', consecutive, center, tpl_conf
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
                    '[白荆回廊] 连续 %s 帧命中主界面模板，判定已处于主界面（共 %s 帧，耗时 %.2fs）', consecutive, frame_count, elapsed
                )
                return True, evidence
        else:
            if consecutive > 0:
                logger.debug(
                    '[白荆回廊] 主界面模板本帧未命中，连续命中计数重置（之前 %s）', consecutive
                )
            consecutive = 0

        # 全速循环，不主动 sleep；每 1 秒输出一次调试心跳
        now = time.perf_counter()
        if now - last_log >= 1.0:
            logger.debug(
                '[白荆回廊] 主界面识别中… 已识别 %s 帧，当前连续命中 %s', frame_count, consecutive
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
        '[白荆回廊] %.1fs 内未连续 %s 帧命中主界面模板（最多连续 %s 帧，共 %s 帧），继续常态匹配',
        budget_sec,
        MAIN_UI_CONSECUTIVE_FRAMES,
        consecutive,
        frame_count,
    )
    return False, evidence


def _match_template(
    logger: logging.Logger,
    template_path: str,
    hwnd: Optional[int],
    tries: int = 3,
    interval: float = 0.4,
) -> Optional[Tuple[int, int]]:
    """模板匹配（带重试以对抗动态背景动画），返回中心坐标或 None。

    先按游戏窗口区域匹配，失败再退全屏；confidence 由 ocr_click_tester 内部
    阶梯下降（0.9/0.85/0.8），tries 次重试应对动画帧导致的瞬时失配。
    """
    if not template_path or not os.path.exists(template_path):
        logger.warning('[白荆回廊] 模板文件不存在: %s', template_path)
        return None
    region = _window_region(hwnd)
    for _ in range(max(1, tries)):
        center = _find_by_template(logger, template_path, region=region)
        if not center and region:
            center = _find_by_template(logger, template_path, region=None)
        if center:
            return center
        time.sleep(interval)
    return None


def _wait_process(
    logger: logging.Logger,
    process_name: str,
    timeout: int = 300,
    stop_check=None,
    on_wait=None,
    on_poll=None,
    poll_after: float = 8.0,
    poll_interval: float = 30.0,
) -> Optional[int]:
    """等待指定进程启动，返回 PID。stop_check 命中则立即返回 None。

    on_wait：等待超过 60s 仍未启动时回调一次（用于中途诊断并落日志），
    回调异常不影响主流程。
    on_poll：启动后每隔 poll_interval 秒回调一次；返回正数可把剩余等待时间
    延长到该秒数（用于「点完开始游戏才发现启动器弹了更新提示」的场景）。
    """
    deadline = time.time() + timeout
    started_at = time.time()
    diagnosed = False
    next_poll = time.time() + poll_after
    while time.time() < deadline:
        if stop_check and stop_check():
            logger.info('[白荆回廊] 等待 %s 期间收到停止信号，中止等待', process_name)
            return None
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                if proc.info["name"] and proc.info["name"].lower() == process_name.lower():
                    logger.info('[白荆回廊] 游戏本体进程已启动: %s PID=%s', process_name, proc.info['pid'])
                    return proc.info["pid"]
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                # 进程已退出或无权限读取，继续轮询
                pass
        if not diagnosed and on_wait is not None and (time.time() - started_at) >= PROCESS_WAIT_DIAGNOSIS_SEC:
            diagnosed = True
            try:
                on_wait()
            except Exception as exc:
                logger.debug('[白荆回廊] 等待进程期间诊断失败（已忽略）: %s', exc)
        if on_poll is not None and time.time() >= next_poll:
            next_poll = time.time() + poll_interval
            try:
                extra = on_poll()
            except Exception as exc:
                logger.debug('[白荆回廊] 等待进程期间轮询失败（已忽略）: %s', exc)
                extra = None
            if isinstance(extra, (int, float)) and extra > 0:
                deadline = max(deadline, time.time() + float(extra))
                logger.info('[白荆回廊] 等待游戏进程的时限已延长到 %.0fs（更新/下载中）', extra)
        if not _sleep(2, stop_check):
            return None
    logger.warning('[白荆回廊] 等待游戏本体进程超时: %s (%ss)', process_name, timeout)
    return None


def _compact_ocr_text(value) -> str:
    """去掉 OCR 文本里的空白，便于 '' 判断与短按钮名匹配。"""
    return "".join(str(value or "").split())


def _find_launcher_update_prompt(results) -> Optional[Dict]:
    """从 OCR 结果里找启动器更新确认弹窗；没有返回 None。"""
    for item in results or []:
        text = _compact_ocr_text(item.get("text"))
        if any(marker in text for marker in LAUNCHER_UPDATE_MARKERS):
            return item
    return None


def _confirm_launcher_update(
    logger: logging.Logger,
    hwnd: Optional[int],
    stop_check=None,
) -> bool:
    """检测并点击启动器「检测到游戏有新版本」弹窗的「确定」。

    2026-11-05 实锤：08:53 / 09:36 两轮都在等游戏进程，启动器一直停在
    「检测到游戏有新版本，请确认是否更新？」（截图
    `20261105_093654_BaiJing_等待游戏进程.jpg`），「开始游戏」按钮还在但点不动。
    旧流程从不识别这个弹窗，300s 后只会报「点击未生效」。

    返回 True 表示确实看到并点击了更新确认（调用方据此放宽后续等待）。
    没看到弹窗、或弹窗里找不到「确定」都返回 False，不会盲点。
    """
    if not hwnd:
        return False
    try:
        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - 识别失败不能拖死启动
        logger.debug("[白荆回廊] 检查启动器更新提示失败: %s", exc)
        return False

    marker = _find_launcher_update_prompt(results)
    if not marker:
        return False

    logger.warning(
        "[白荆回廊] 检测到启动器更新提示: %r（需要点「确定」才能继续）",
        marker.get("text"),
    )
    marker_center = marker.get("center") or (0, 0)
    best = None
    best_dist = None
    for item in results:
        text = _compact_ocr_text(item.get("text"))
        if text not in LAUNCHER_UPDATE_CONFIRM_TEXTS:
            continue
        center = item.get("center") or (0, 0)
        dist = abs(center[0] - marker_center[0]) + abs(center[1] - marker_center[1])
        if best is None or dist < best_dist:
            best = item
            best_dist = dist
    if best is None:
        logger.error("[白荆回廊] 更新提示已出现，但 OCR 没找到「确定」按钮，无法自动确认")
        return False

    center = best.get("center")
    if not center:
        logger.error("[白荆回廊] 更新提示的「确定」按钮没有中心坐标，无法点击")
        return False
    _pyautogui_click_guarded(int(center[0]), int(center[1]))
    logger.info('[白荆回廊] 已点击启动器更新提示的「确定」@ %s', center)

    # 等弹窗消失；更新下载期间启动器可能自己刷新，最多等 20s。
    deadline = time.time() + 20
    while time.time() < deadline:
        if stop_check and stop_check():
            return True
        if not _sleep(1.0, stop_check):
            return True
        try:
            latest = ocr_window_content(logger, hwnd=hwnd) or []
        except Exception as exc:  # noqa: BLE001
            logger.debug("[白荆回廊] 等待更新提示消失时 OCR 失败: %s", exc)
            return True
        if not _find_launcher_update_prompt(latest):
            logger.info("[白荆回廊] 启动器更新提示已关闭")
            return True
    logger.warning("[白荆回廊] 点击「确定」后更新提示仍在（可能正在下载/刷新）")
    return True


def _launcher_still_updating(results) -> bool:
    """启动器界面是否仍在下载/校验（按钮文案是「更新中 xx%」这类）。

    2026-12-03：维护日确认更新后，启动器等下载完才把按钮变回「开始游戏」。
    下载期间点「开始游戏」是无效的，必须先判断忙碌态，避免把空点击当成
    「已重新发起启动」。
    """
    for item in results or []:
        text = _compact_ocr_text(item.get("text"))
        if any(marker in text for marker in LAUNCHER_BUSY_MARKERS):
            return True
    return False


def _diagnose_launcher_state(logger: logging.Logger, hwnd: Optional[int]) -> str:
    """点完「开始游戏」后仍没等到游戏进程时，给出可行动的诊断文本。

    2026-11-02：失败只写「游戏本体进程未启动」，事后看不出点击到底生效没有。
    这里补三件事：启动器窗口还在不在、「开始游戏」按钮是否还在原位、窗口被谁挡住。
    """
    if not hwnd or not win32gui.IsWindow(hwnd):
        return "启动器窗口已消失（可能点击后自动关闭，也可能是误关）"
    parts = [f"启动器窗口 HWND={hwnd}"]
    region = _window_region(hwnd)
    if region:
        parts.append(f"区域={region}")
    try:
        ratio = _window_obscured_ratio(hwnd)
    except Exception as exc:
        logger.debug('[白荆回廊] 诊断遮挡比例失败: %s', exc)
        ratio = None
    if ratio is not None:
        parts.append(f"被遮挡 {ratio * 100:.0f}%")
    try:
        still = _find_by_template(logger, _TPL.get("launcher_start", ""), region=region)
    except Exception as exc:
        logger.debug('[白荆回廊] 诊断时模板匹配异常: %s', exc)
        still = None
    if still:
        parts.append(f"「开始游戏」按钮仍在原位 {still}（点击未生效，疑似点到控制台/日志窗口）")
    else:
        parts.append("「开始游戏」按钮已消失（点击已生效，游戏可能仍在加载）")
    try:
        prompt = _find_launcher_update_prompt(
            ocr_window_content(logger, hwnd=hwnd) or []
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug('[白荆回廊] 诊断更新提示失败: %s', exc)
        prompt = None
    if prompt:
        parts.append(f"启动器仍显示更新提示「{prompt.get('text')}」（需点「确定」并等更新完成）")
    return "；".join(parts)


def _find_and_click(
    logger: logging.Logger,
    template_key: str,
    target_text: str,
    timeout: int = 60,
    poll_interval: float = 1.5,
    stop_check=None,
    hwnd: Optional[int] = None,
) -> bool:
    """联合模板+OCR 定位启动器「开始游戏」并点击，返回是否成功。

    传 hwnd 时，模板匹配与 OCR 都被限定在该窗口矩形内；命中点还会二次校验是否
    落在窗口内，窗外命中（典型是日志/控制台窗口里的同名文字）一律丢弃。
    窗口几乎被别的窗口盖住时先置顶、本轮不识别——屏幕合成里那个矩形根本不是
    启动器画面，识别结果必假。

    2026-11-02 事故：hwnd=None（=全屏）时，OCR 读到 cmd 控制台里自己那行
    「启动: 点击启动器「开始游戏」按钮」，点击落在控制台日志上，启动器没被点到，
    游戏本体进程 300s 起不来。**不要**再退回全屏识别——没拿到目标窗口时直接失败。
    """
    if not hwnd:
        logger.error(
            "[白荆回廊] 未指定目标窗口，拒绝全屏识别"
            "（全屏会把日志/控制台窗口的文字当成按钮，2026-11-02 就是这么点歪的）"
        )
        return False
    tpl = _TPL.get(template_key, "")
    deadline = time.time() + timeout
    while time.time() < deadline:
        if stop_check and stop_check():
            logger.info("[白荆回廊] 点击等待期间收到停止信号，中止")
            return False
        region = _window_region(hwnd)
        if not region:
            # 启动器更新/刷新时窗口可能重建：句柄失效就按进程名重新接管，
            # 否则会在旧句柄上一直空转到 timeout（2026-11-05 更新弹窗场景）。
            fresh = _resolve_launcher_window(logger)
            if fresh and fresh != hwnd:
                logger.info('[白荆回廊] 启动器窗口句柄已刷新 %s -> %s', hwnd, fresh)
                hwnd = fresh
                continue
            logger.warning("[白荆回廊] 目标窗口不可用（已关闭/最小化），本轮跳过识别")
            if not _sleep(poll_interval, stop_check):
                return False
            continue
        try:
            ratio = _window_obscured_ratio(hwnd)
        except Exception as exc:
            logger.debug('[白荆回廊] 遮挡检测失败: %s', exc)
            ratio = None
        if ratio is not None and ratio >= 0.3:
            logger.warning(
                '[白荆回廊] 目标窗口被遮挡 %.0f%%，置顶后重试（不识别被遮挡区域，避免点到日志/控制台窗口）', ratio * 100
            )
            _focus_game_window(logger, hwnd)
            if not _sleep(0.5, stop_check):
                return False
            try:
                ratio2 = _window_obscured_ratio(hwnd)
            except Exception:
                ratio2 = None
            if ratio2 is not None and ratio2 >= 0.9:
                logger.warning(
                    '[白荆回廊] 置顶后目标窗口仍被遮挡 %.0f%%，本轮不识别', ratio2 * 100
                )
                if not _sleep(poll_interval, stop_check):
                    return False
                continue
        center, method = ocr_and_template_match(target_text, tpl, logger, hwnd=hwnd, region=region)
        if center:
            if not _point_in_window(center, hwnd):
                logger.warning(
                    '[白荆回廊] 命中点 %s 不在目标窗口内，已丢弃（疑似命中日志/控制台窗口的文字）', center
                )
                if not _sleep(poll_interval, stop_check):
                    return False
                continue
            # 命中点若被别的窗口压着（控制台只盖住启动器一角时最常见），
            # 合成点击会落到那个窗口上 → 先把自己抬高再确认一次。
            if _point_covered_by_other_window(center, hwnd):
                _focus_game_window(logger, hwnd)
                if not _sleep(0.3, stop_check):
                    return False
                if _point_covered_by_other_window(center, hwnd):
                    logger.warning(
                        '[白荆回廊] 命中点 %s 仍被别的窗口盖住，已丢弃（点下去会点到日志/控制台窗口）', center
                    )
                    if not _sleep(poll_interval, stop_check):
                        return False
                    continue
            _pyautogui_click_guarded(center[0], center[1])
            logger.info(
                '[白荆回廊] 已点击启动器"%s" [方式: %s] @ (%s, %s)', target_text, method, center[0], center[1]
            )
            return True
        if not _sleep(poll_interval, stop_check):
            return False
    logger.debug('[白荆回廊] 未找到启动器"%s" (超时 %ss)', target_text, timeout)
    return False


def _click_template_until(
    logger: logging.Logger,
    template_key: str,
    label: str,
    hwnd: Optional[int],
    timeout: int = 90,
    poll_interval: float = 1.5,
    stop_check=None,
) -> bool:
    """在 timeout 内持续匹配并点击指定模板（用于进入阶段的确定性步骤）。"""
    tpl = _TPL.get(template_key, "")
    if not tpl:
        logger.error('[白荆回廊] 模板键不存在: %s', template_key)
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        if stop_check and stop_check():
            logger.info('[白荆回廊] 等待「%s」期间收到停止信号，中止', label)
            return False
        center = _match_template(logger, tpl, hwnd, tries=2, interval=0.3)
        if center:
            _pyautogui_click_guarded(center[0], center[1])
            logger.info('[白荆回廊] 已点击"%s" @ %s', label, center)
            return True
        if not _sleep(poll_interval, stop_check):
            return False
    logger.debug('[白荆回廊] 未找到"%s" (超时 %ss)', label, timeout)
    return False


def _record_baijing_flow_failure(
    logger: logging.Logger,
    step: str,
    error: str,
    hwnd=None,
) -> None:
    """白荆启动/进入阶段失败 → 落 flow_failures（含截图）。

    2026-11-02：启动器阶段现在能拿到启动器窗口句柄（Seed_OB_Prod.exe），
    截图按启动器窗口区域抓（flow_diagnostics 传 hwnd 时只截该窗口矩形）；
    拿不到句柄才退回全屏——2026-11-02 之前白荆失败一条截图都没有，事后完全
    看不出启动器长什么样、卡在哪一步。
    """
    try:
        from .flow_diagnostics import record_failure

        record_failure(
            logger,
            flow_key="BaiJing",
            step=step,
            error=error,
            hwnd=hwnd,
            game_key=BAIJING_GAME_KEY,
            extra={"stage": "baijing_ingame"},
        )
    except Exception as e:  # noqa: BLE001 - 取证失败不能影响主流程
        logger.debug('[白荆回廊] 失败取证记录异常（已忽略）: %s', e)


def run_baijing_ingame_flow(config: dict, logger: logging.Logger, stop_check=None) -> bool:
    """白荆回廊启动器 + 游戏内自动化主流程。

    1) 点启动器开始游戏 → 等待游戏本体进程
    2) 游戏窗口内：关闭公告 → 进入游戏 → 延长等待 60s
    3) 常态匹配直到识别主界面（点击屏幕继续 / 关闭异常 / 连续 ESC 恢复）

    返回值由 automation_controller 忽略（调用后直接进入 _monitor_game），
    这里返回 True 表示流程已尽力执行完进入步骤。
    stop_check: 无参回调，返回 True 即尽快中止并返回 False。
    """
    def _stopped() -> bool:
        try:
            return bool(stop_check and stop_check())
        except Exception:
            return False

    logger.info("=" * 50 + "\n[白荆回廊] 开始启动器 + 游戏内流程\n" + "=" * 50)

    # ════════════ 启动阶段（线性，状态确定） ════════════
    logger.info("[白荆回廊] 启动: 点击启动器「开始游戏」按钮")
    # 启动器渲染慢（这台机器冷启动常常要几十秒才出按钮），2026-11-02 用 60s
    # 只等到 14 次重试全失败就退出，现在放宽到 120s。
    # 2026-11-02 事故：识别不限定窗口 → OCR 读到 cmd 控制台里自己那行「开始游戏」
    # 日志，点击落在控制台上，启动器没被点到 → 游戏本体进程 300s 起不来。
    # 现在先定位启动器窗口、置顶，再只在窗口矩形内识别；定位不到就拒绝全屏识别。
    launcher_hwnd = _wait_launcher_window(logger, timeout=30)
    if launcher_hwnd:
        _focus_game_window(logger, launcher_hwnd)
        if not _sleep(0.5, stop_check):
            return False
    else:
        logger.warning(
            "[白荆回廊] 未定位到启动器窗口，拒绝全屏识别"
            "（全屏会把日志/控制台窗口的文字当成按钮，2026-11-02 就是这么点歪的）"
        )

    # 2026-11-05 实锤：启动器先弹「检测到游戏有新版本，请确认是否更新？」，
    # 不点「确定」的话「开始游戏」点了也没用。先处理弹窗，再去找按钮。
    update_confirmed = False
    if launcher_hwnd:
        update_confirmed = _confirm_launcher_update(
            logger, launcher_hwnd, stop_check=stop_check
        )
        if update_confirmed:
            logger.warning(
                "[白荆回廊] 启动器需要更新：已确认提示，等待启动器就绪/下载完成后再点「开始游戏」"
            )
            if not _sleep(2.0, stop_check):
                return False
            launcher_hwnd = _wait_launcher_window(logger, timeout=20) or launcher_hwnd
            _focus_game_window(logger, launcher_hwnd)

    start_timeout = UPDATE_WAIT_TIMEOUT_SEC if update_confirmed else 120
    if not _find_and_click(
        logger,
        "launcher_start",
        "开始游戏",
        timeout=start_timeout,
        stop_check=stop_check,
        hwnd=launcher_hwnd,
    ):
        if _stopped():
            logger.info("[白荆回廊] 用户停止，退出进入流程")
        else:
            logger.error("[白荆回廊] 启动器「开始游戏」按钮未找到")
            _record_baijing_flow_failure(
                logger,
                "启动器开始游戏",
                "启动器「开始游戏」按钮未找到"
                + (
                    "（未定位到启动器窗口，已拒绝全屏识别）"
                    if not launcher_hwnd
                    else "（模板+OCR 均未在启动器窗口内命中）"
                )
                + (f"；已确认更新提示，等待 {start_timeout}s 仍未就绪" if update_confirmed else ""),
                hwnd=launcher_hwnd,
            )
        return False
    for _ in range(6):
        if _stopped():
            logger.info("[白荆回廊] 用户停止，退出进入流程")
            return False
        if not _sleep(0.5, stop_check):
            return False

    logger.info('[白荆回廊] 启动: 等待游戏本体进程 %s', GAME_PROCESS)
    diagnosis = {"text": ""}
    # 更新下载完成后需要再点一次「开始游戏」；这里记录已经重新点击过几次，
    # 避免每轮轮询都无脑重点（点完还没拉起进程时，重点无效且会干扰启动器）。
    relaunch_state = {"rounds": 0}

    def _diagnose():
        text = _diagnose_launcher_state(logger, launcher_hwnd)
        diagnosis["text"] = text
        logger.warning('[白荆回廊] 等待游戏进程已超过 60s 仍未启动：%s', text)

    def _relaunch_after_update() -> bool:
        """更新下载完成后重新点击「开始游戏」，返回本轮是否成功点下。

        2026-12-03 事故根因（维护日）：确认更新后 `update_confirmed=True`
        直接短路返回，脚本从此只等进程、不再碰启动器；启动器下载完
        （10:48:38 资源落地）需要再点一次「开始游戏」才会拉起游戏本体，
        于是空等到 11:13:54 的 1800s 上限失败。这里补上重新点击：
          1. 仍弹更新提示 → 继续点「确定」；
          2. 仍显示「更新中/下载中」→ 什么都不做，继续等；
          3. 界面已恢复可点 → 按模板+OCR 点「开始游戏」，并限制次数。
        """
        nonlocal launcher_hwnd, update_confirmed
        fresh = _resolve_launcher_window(logger)
        if fresh:
            launcher_hwnd = fresh
        if not launcher_hwnd:
            return False

        # 1) 又冒出更新提示（下载分批时会出现）→ 继续确认
        if _confirm_launcher_update(logger, launcher_hwnd, stop_check=stop_check):
            update_confirmed = True
            logger.warning("[白荆回廊] 更新过程中再次出现更新提示，已重新确认")
            return False

        # 2) 还在下载/校验 → 等，别乱点
        try:
            results = ocr_window_content(logger, hwnd=launcher_hwnd) or []
        except Exception as exc:  # noqa: BLE001 - 识别失败按「不确定」处理，继续等
            logger.debug('[白荆回廊] 检查启动器下载状态失败（已忽略）: %s', exc)
            return False
        if _launcher_still_updating(results):
            logger.debug("[白荆回廊] 启动器仍在下载/校验，继续等待")
            return False

        # 3) 界面已恢复 → 重新点击「开始游戏」
        if relaunch_state["rounds"] >= UPDATE_RELAUNCH_MAX_ROUNDS:
            return False
        relaunch_state["rounds"] += 1
        logger.warning(
            '[白荆回廊] 更新下载已完成，重新点击「开始游戏」（第 %s/%s 轮）', relaunch_state['rounds'], UPDATE_RELAUNCH_MAX_ROUNDS
        )
        _focus_game_window(logger, launcher_hwnd)
        if not _sleep(min(UPDATE_RELAUNCH_SETTLE_SEC, 3.0), stop_check):
            return False
        clicked = _find_and_click(
            logger,
            "launcher_start",
            "开始游戏",
            timeout=UPDATE_RELAUNCH_INTERVAL_SEC,
            stop_check=stop_check,
            hwnd=launcher_hwnd,
        )
        if clicked:
            logger.info("[白荆回廊] 更新完成后已重新点击「开始游戏」，继续等待游戏进程")
        else:
            logger.warning(
                "[白荆回廊] 更新已结束但没找到「开始游戏」按钮"
                "（可能已自动启动或界面尚未就绪），下轮继续尝试"
            )
        return clicked

    def _poll_update():
        """等待进程期间的轮询：先兜更新弹窗，再兜「下载完成后重新点击」。"""
        nonlocal update_confirmed
        if not update_confirmed:
            # 点完「开始游戏」后才弹更新提示的启动器也要兜住
            if _confirm_launcher_update(logger, launcher_hwnd, stop_check=stop_check):
                update_confirmed = True
                return UPDATE_WAIT_TIMEOUT_SEC
            return None
        # 已确认过更新：下载完成后必须再点一次「开始游戏」，否则永远起不来
        _relaunch_after_update()
        return None

    process_timeout = UPDATE_WAIT_TIMEOUT_SEC if update_confirmed else 300
    game_pid = _wait_process(
        logger,
        GAME_PROCESS,
        timeout=process_timeout,
        stop_check=stop_check,
        on_wait=_diagnose,
        on_poll=_poll_update,
        poll_after=8.0,
        # 2026-12-03：更新期间要尽早发现「下载完成」，30s 一轮太粗
        poll_interval=8.0 if update_confirmed else 30.0,
    )
    if not game_pid:
        if _stopped():
            logger.info("[白荆回廊] 用户停止，退出进入流程")
        else:
            detail = diagnosis.get("text") or _diagnose_launcher_state(logger, launcher_hwnd)
            timeout_label = UPDATE_WAIT_TIMEOUT_SEC if update_confirmed else 300
            logger.error('[白荆回廊] 游戏本体进程 %s 未启动：%s', GAME_PROCESS, detail)
            _record_baijing_flow_failure(
                logger,
                "等待游戏进程",
                f"游戏本体进程 {GAME_PROCESS} 未启动（超时 {timeout_label}s）"
                + ("；已确认更新提示" if update_confirmed else "")
                + f"；{detail}",
                hwnd=launcher_hwnd,
            )
        return False

    # 查找游戏窗口句柄
    hwnd = None
    for _ in range(30):
        if _stopped():
            logger.info("[白荆回廊] 用户停止，退出进入流程")
            return False
        hwnd = _find_game_window(logger, GAME_PROCESS)
        if hwnd:
            logger.info('[白荆回廊] 游戏窗口已就绪 HWND=%s', hwnd)
            break
        if not _sleep(2, stop_check):
            return False
    if not hwnd:
        logger.warning("[白荆回廊] 未找到游戏窗口句柄，后续步骤将按全屏匹配")

    pyautogui.PAUSE = 0.1

    # ════════════ 进入阶段（关闭公告 → 进入游戏 → 延长等待） ════════════
    logger.info("[白荆回廊] 进入阶段: 关闭公告")
    _focus_game_window(logger, hwnd)
    _click_template_until(logger, "close_announce", "关闭公告", hwnd, timeout=45, stop_check=stop_check)
    if _stopped():
        logger.info("[白荆回廊] 用户停止，退出进入流程")
        return False

    logger.info("[白荆回廊] 进入阶段: 点击「进入游戏」")
    _focus_game_window(logger, hwnd)
    if not _click_template_until(logger, "enter_game", "进入游戏", hwnd, timeout=120, stop_check=stop_check):
        if _stopped():
            logger.info("[白荆回廊] 用户停止，退出进入流程")
            return False
        logger.warning("[白荆回廊] 未找到「进入游戏」按钮，可能已在游戏中，继续后续流程")

    logger.info('[白荆回廊] 进入游戏，延长等待 %ss（加载/过场）...', ENTER_GAME_WAIT_SEC)
    waited = 0.0
    while waited < ENTER_GAME_WAIT_SEC:
        if _stopped():
            logger.info("[白荆回廊] 用户停止，退出进入流程")
            return False
        if not _sleep(min(1.0, ENTER_GAME_WAIT_SEC - waited), stop_check):
            return False
        waited += 1.0

    # 预热 WGC 截图（首帧初始化较慢），让 detect_baijing_main_ui 内第一帧更快；
    # 主界面判定已改为纯模板匹配，不再预热 OCR 引擎。
    logger.info("[白荆回廊] 预热 WGC 截图…")
    try:
        grab_screen(region=_window_region(hwnd))
        logger.info("[白荆回廊] WGC 截图已预热")
    except Exception as e:
        logger.debug('[白荆回廊] WGC 截图预热失败，将回退 GDI: %s', e)

    # ════════════ 常态匹配阶段（动态背景，多次匹配直到主界面） ════════════
    logger.info(
        '[白荆回廊] 进入常态匹配：点击屏幕继续 / 关闭异常界面 / 连续ESC恢复，直至识别「主界面」（ESC 最多连续 %s 次）', MAX_CONSECUTIVE_ESC
    )
    reached_main = False
    esc_count = 0
    for cycle in range(MAIN_LOOP_MAX_CYCLES):
        if _stopped():
            logger.info("[白荆回廊] 用户停止，退出进入流程")
            return False
        # 窗口句柄可能中途变化，重试查找
        if hwnd is None:
            hwnd = _find_game_window(logger, GAME_PROCESS)
        _focus_game_window(logger, hwnd)

        # 1) 主界面（目标态，优先判定）
        # 使用 GPU 加速 OCR + 模板匹配综合判定，每次最多 3 秒全速识别
        is_main, evidence = detect_baijing_main_ui(logger, hwnd)
        if is_main:
            logger.info(
                '[白荆回廊] 综合判定已进入主界面（证据: %s）', evidence
            )
            reached_main = True
            break

        # 2) 点击屏幕继续（出现即点击，推进过场/对话）
        cont_c = _match_template(logger, _TPL["tap_continue"], hwnd, tries=2, interval=0.3)
        if cont_c:
            _pyautogui_click_guarded(cont_c[0], cont_c[1])
            logger.info('[白荆回廊] 点击「点击屏幕继续」 @ %s（推进过场）', cont_c)
            esc_count = 0  # 出现了有效操作，重置连续 ESC 计数
            if not _sleep(1.0, stop_check):
                return False
            continue

        # 3) 关闭异常/未知弹窗
        close_c = _match_template(logger, _TPL["close"], hwnd, tries=2, interval=0.3)
        if close_c:
            _pyautogui_click_guarded(close_c[0], close_c[1])
            logger.info('[白荆回廊] 点击「关闭」关闭异常界面 @ %s', close_c)
            esc_count = 0
            if not _sleep(1.0, stop_check):
                return False
            continue

        # 4) 未知态：连续按 ESC 恢复（最多 MAX_CONSECUTIVE_ESC 次）
        if esc_count < MAX_CONSECUTIVE_ESC:
            pyautogui.press("escape")
            esc_count += 1
            logger.info('[白荆回廊] 未知态，按 ESC 恢复 (#%s/%s)', esc_count, MAX_CONSECUTIVE_ESC)
            if not _sleep(1.0, stop_check):
                return False
            continue

        # 5) ESC 已达上限仍未知：保持对主界面/点击屏幕继续/关闭 的常态匹配，空转等待
        logger.debug('[白荆回廊] 未匹配任何态且 ESC 达上限，空转等待 (cycle #%s)', cycle + 1)
        if not _sleep(2.0, stop_check):
            return False

    if reached_main:
        logger.info("=" * 50 + "\n[白荆回廊] 已进入主界面，游戏内流程完成\n" + "=" * 50)
    else:
        logger.warning(
            "[白荆回廊] 未识别到「主界面」（循环结束/ESC 达上限），"
            "已尽力进入；后续交由监控流程与任务调度"
        )
    return True


# ════════════════════════════════════════════════════════════════════
#  一条龙扩展：日常 / 验证(WGC截图) / 周常 / 关闭 + 进度落盘
# ════════════════════════════════════════════════════════════════════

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
    # 版本号会变，用前缀匹配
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
            logger.info('[白荆回廊] 通过标题回退定位窗口 HWND=%s', best)
            return best
    except Exception as exc:
        logger.debug("[白荆回廊] 标题回退定位窗口失败: %s", exc)
    return None


def _prune_old_verify_images(logger: logging.Logger):
    """保留最近 N 天截图，其余删除。"""
    try:
        import time as _t
        dir_p = BAIJING_VERIFY_DIR
        if not dir_p.exists():
            return
        now = _t.time()
        cutoff = now - BAIJING_VERIFY_KEEP_DAYS * 86400
        for fp in dir_p.glob("*.jpg"):
            try:
                if fp.stat().st_mtime < cutoff:
                    fp.unlink()
                    logger.debug('[白荆回廊] 清理过期验证图: %s', fp.name)
            except Exception as exc:
                logger.debug('[白荆回廊] 清理验证图失败 %s: %s', fp.name, exc)
        for fp in dir_p.glob("*.png"):
            try:
                if fp.stat().st_mtime < cutoff:
                    fp.unlink()
                    logger.debug('[白荆回廊] 清理过期验证图: %s', fp.name)
            except Exception as exc:
                logger.debug('[白荆回廊] 清理验证图失败 %s: %s', fp.name, exc)
    except Exception as e:
        logger.debug('[白荆回廊] 清理验证图失败: %s', e)


def _capture_and_compress_verify(
    logger: logging.Logger, hwnd: Optional[int]
) -> Optional[str]:
    """WGC 抓取验证画面→压缩→落盘，返回相对路径（供 extra_json）。"""
    try:
        region = _window_region(hwnd)
        try:
            img = grab_screen(region=region)
        except Exception as e:
            logger.warning('[白荆回廊] 截图失败，回退 GDI: %s', e)
            img = grab_screen(region=region)
        # 压缩：按宽度等比缩放至 MAX_WIDTH，转 JPEG
        w, h = img.size
        if w > BAIJING_VERIFY_MAX_WIDTH:
            ratio = BAIJING_VERIFY_MAX_WIDTH / float(w)
            nh = max(1, int(h * ratio))
            img = img.resize((BAIJING_VERIFY_MAX_WIDTH, nh), Image.LANCZOS)
        BAIJING_VERIFY_DIR.mkdir(parents=True, exist_ok=True)
        date_key = _baijing_today_key()
        # 文件名：YYYY-MM-DD.jpg；同一天覆盖，保证卡片只看最新
        out_path = BAIJING_VERIFY_DIR / f"{date_key}.jpg"
        # JPEG 压缩
        if img.mode in ("RGBA", "LA"):
            bg = Image.new("RGB", img.size, (0, 0, 0))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")
        img.save(str(out_path), "JPEG", quality=BAIJING_VERIFY_JPEG_QUALITY, optimize=True)
        ensure_owner_full_control(out_path)
        # 清理旧图
        _prune_old_verify_images(logger)
        # 返回相对 artifacts 的路径，便于 bridge 转 file://
        try:
            from ..settings.paths import BASE_DIR
            rel = out_path.relative_to(BASE_DIR)
            return str(rel).replace("\\", "/")
        except Exception:
            return str(out_path)
    except Exception as e:
        logger.warning('[白荆回廊] 验证截图保存失败: %s', e, exc_info=True)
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
        logger.warning('[白荆回廊] 写入进度失败 %s: %s', task_key, e)


def _ensure_baijing_window_valid(logger: logging.Logger, hwnd: Optional[int]) -> Optional[int]:
    """校验句柄有效性，无效则重找；返回有效句柄或 None。"""
    try:
        import win32gui as _wg
        if hwnd and _wg.IsWindow(hwnd) and _wg.IsWindowVisible(hwnd):
            return hwnd
    except Exception as exc:
        logger.debug("[白荆回廊] 窗口有效性检查失败: %s", exc)
    # 重找
    nh = _resolve_baijing_window(logger)
    if nh:
        logger.info('[白荆回廊] 窗口句柄已刷新 %s -> %s', hwnd, nh)
    return nh


def _play_sequence_with_verify_capture(
    logger: logging.Logger,
    seq_name: str,
    hwnd: Optional[int],
    stop_check=None,
) -> Tuple[bool, Optional[str]]:
    """回放固定序列；在 kind==mark 时做 WGC 截图（压缩）。返回 (是否成功, 截图相对路径)。

    安全策略：窗口匹配失败则直接失败，绝不回退绝对坐标盲点，避免点到桌面/其他窗口。
    """
    verify_path: Optional[str] = None
    try:
        from .click_sequence import ClickSequencePlayer
        player = ClickSequencePlayer(logger)
        seq = player.load(seq_name)

        # 窗口句柄获取与校验（带重试，避免启动瞬间窗口未就绪）
        if hwnd is None or not _ensure_baijing_window_valid(logger, hwnd):
            hwnd = _resolve_baijing_window(logger)
        if hwnd is None:
            for _ in range(5):
                if not _sleep(1.0, stop_check):
                    return False, verify_path
                hwnd = _resolve_baijing_window(logger)
                if hwnd:
                    break
        if hwnd is None:
            logger.error('[白荆回廊] 序列 %s 窗口匹配失败（未找到白荆回廊窗口），已中止回放避免盲点', seq_name)
            _record_baijing_task(logger, "window_match", "窗口匹配", "failed", f"{seq_name} 未找到窗口")
            return False, None
        # 聚焦
        _focus_game_window(logger, hwnd)
        if not _sleep(0.6, stop_check):
            return False, verify_path

        # 适配 stop_check -> threading.Event
        stop_event = None
        if stop_check is not None:
            class _Adapter:
                def is_set(self):  # noqa
                    try:
                        return bool(stop_check())
                    except Exception:
                        return False
            stop_event = _Adapter()

        # 手动逐事件回放以便在 mark 处截图；窗口 rect 仅取自 hwnd，不依赖旧版标题关键字
        total = len(seq.events)
        if total == 0:
            logger.warning('[白荆回廊] 序列为空: %s', seq_name)
            return False, None
        logger.info('[白荆回廊] 开始回放: %s 共 %s 步 HWND=%s', seq_name, total, hwnd)
        rect = _window_region(hwnd)
        if not rect:
            logger.error('[白荆回廊] 序列 %s 无法获取窗口区域，HWND=%s 已失效', seq_name, hwnd)
            return False, None

        for idx, ev in enumerate(seq.events, start=1):
            if stop_event and stop_event.is_set():
                logger.info("[白荆回廊] 收到停止信号，序列中断")
                return False, verify_path
            gap = ev.gap_after if ev.gap_after is not None else 0.5
            kind = getattr(ev, "kind", "click")
            if kind == "mark":
                logger.info('[白荆回廊] 序列 %s 步骤%s/%s: ✚ 标记，触发截图', seq_name, idx, total)
                hwnd = _ensure_baijing_window_valid(logger, hwnd)
                if hwnd is None:
                    logger.error('[白荆回廊] 序列 %s 步骤%s/%s: 窗口丢失，截图跳过', seq_name, idx, total)
                    continue
                # 稍等 UI 稳定 0.5s 再抓
                if not _sleep(0.5, stop_check):
                    return False, verify_path
                _focus_game_window(logger, hwnd)
                p = _capture_and_compress_verify(logger, hwnd)
                if p:
                    verify_path = p
                    logger.info('[白荆回廊] 验证截图已保存: %s', p)
                else:
                    logger.warning("[白荆回廊] 标记处截图失败")
            elif kind == "key":
                # 按键前确保窗口仍在前台（避免按键发到别的窗口）
                hwnd = _ensure_baijing_window_valid(logger, hwnd) or hwnd
                if hwnd:
                    _focus_game_window(logger, hwnd)
                try:
                    from .click_sequence import _press_recorded_key
                    if not _press_recorded_key(getattr(ev, "key", "")):
                        logger.warning('[白荆回廊] 按键无法识别: %s', ev.key)
                    else:
                        logger.info('[白荆回廊] 序列 %s 步骤%s/%s: 按键 %s', seq_name, idx, total, ev.key)
                except Exception as e:
                    logger.warning('[白荆回廊] 按键回放异常 %s: %s', ev.key, e)
            else:
                # click - 必须基于窗口相对坐标，窗口失效/无相对坐标则直接失败，绝不盲点绝对坐标
                hwnd = _ensure_baijing_window_valid(logger, hwnd)
                if hwnd is None:
                    logger.error('[白荆回廊] 序列 %s 步骤%s/%s: 窗口丢失，停止回放避免误触桌面', seq_name, idx, total)
                    return False, verify_path
                rect = _window_region(hwnd)
                if not rect:
                    logger.error('[白荆回廊] 序列 %s 步骤%s/%s: 无法获取窗口区域 HWND=%s', seq_name, idx, total, hwnd)
                    return False, verify_path
                if ev.rel_x is None or ev.rel_y is None:
                    logger.error(
                        '[白荆回廊] 序列 %s 步骤%s/%s: 缺少相对坐标，拒绝盲点绝对坐标 (%s,%s)', seq_name, idx, total, ev.x, ev.y
                    )
                    return False, verify_path
                sx = int(rect[0] + ev.rel_x)
                sy = int(rect[1] + ev.rel_y)
                # 越界校验：点击点必须在当前窗口内
                if not (rect[0] <= sx <= rect[0] + rect[2] and rect[1] <= sy <= rect[1] + rect[3]):
                    logger.warning(
                        '[白荆回廊] 序列 %s 步骤%s/%s: 坐标越界 (%s,%s) 不在窗口 %s 内，已跳过避免误触', seq_name, idx, total, sx, sy, rect
                    )
                    return False, verify_path
                try:
                    _focus_game_window(logger, hwnd)
                except Exception as exc:
                    logger.debug("[白荆回廊] 点击前聚焦窗口失败: %s", exc)
                try:
                    _pyautogui_click_guarded(sx, sy, button=getattr(ev, "button", "left") or "left")
                    logger.info(
                        '[白荆回廊] 序列 %s 步骤%s/%s: 点击 (%s,%s) rel=(%s,%s) btn=%s HWND=%s',
                        seq_name,
                        idx,
                        total,
                        sx,
                        sy,
                        ev.rel_x,
                        ev.rel_y,
                        ev.button,
                        hwnd,
                    )
                except Exception as e:
                    logger.warning('[白荆回廊] 点击失败 (%s,%s): %s', sx, sy, e)
                    return False, verify_path
            if gap and gap > 0 and idx < total:
                # 中断可响应
                slept = 0.0
                while slept < gap:
                    if stop_event and stop_event.is_set():
                        return False, verify_path
                    step = min(0.2, gap - slept)
                    if not _sleep(step, stop_check):
                        return False, verify_path
                    slept += step
        logger.info('[白荆回廊] 序列完成: %s', seq_name)
        return True, verify_path
    except FileNotFoundError as e:
        logger.error('[白荆回廊] 序列不存在: %s (%s)', seq_name, e, exc_info=True)
        return False, None
    except Exception as e:
        logger.error('[白荆回廊] 序列回放异常 %s: %s', seq_name, e, exc_info=True)
        return False, verify_path


def _maybe_run_weekly(logger: logging.Logger, hwnd: Optional[int], stop_check=None) -> Optional[str]:
    """每周执行一次周常：俱乐部商店「全量购买」（视觉版）。

    2026-12-05 起不再回退固定坐标序列：旧序列录制于 1.0.2（34 步盲点），界面早已
    改版，且回放只校验点击派发、不校验是否真买到，会把失败写成「本周已完成」并
    让整周跳过。现在只有视觉版**确认买到**（purchased>0）才写本周门控；其余情况
    记失败，下次运行重试。
    """
    try:
        from ..storage.workflow_db import WorkflowDB
        import time as _t
        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        week_key = _t.strftime("%G-W%V")
        meta_key = f"weekly_sequence:{BAIJING_WEEKLY_SEQ}"
        if db.get_task_meta(meta_key) == week_key:
            logger.info('[白荆回廊] 周常 %s 本周已执行，跳过', BAIJING_WEEKLY_SEQ)
            _record_baijing_task(logger, "weekly", "每周商店购买", "already", "本周已完成", extra={"week": week_key})
            return None
        # 1) 视觉版：俱乐部商店逐个扫商品购买
        vision = None
        try:
            from .baijing_shop import run_club_store_weekly
            shop_hwnd = _ensure_baijing_window_valid(logger, hwnd) or _resolve_baijing_window(logger)
            vision = run_club_store_weekly(logger, shop_hwnd, stop_check=stop_check)
        except Exception as e:
            logger.warning('[白荆回廊] 俱乐部商店视觉购买异常: %s', e, exc_info=True)
            vision = None
        purchased = int((vision or {}).get("purchased") or 0)
        if purchased > 0:
            try:
                db.set_task_meta(meta_key, week_key)
            except Exception as e:
                logger.warning('[白荆回廊] 写入周常 meta 失败: %s', e)
            detail = vision.get("detail") or ""
            _record_baijing_task(
                logger,
                "weekly",
                "每周商店购买",
                "success",
                detail,
                extra={"week": week_key, "engine": "vision", **vision},
            )
            return f"  🛒 白荆回廊每周商店购买: ✅ {detail}"
        detail = (vision or {}).get("detail") or "无结果"
        status = (vision or {}).get("status") or "failed"
        if status == "already":
            # 商店页「没有可买」也可能是页面没加载出来：只记当日结果，不写本周门控，
            # 下次运行再验一次，避免又一次把整周锁死。
            _record_baijing_task(
                logger,
                "weekly",
                "每周商店购买",
                "already",
                detail,
                extra={"week": week_key, "engine": "vision", **vision},
            )
            logger.info('[白荆回廊] 周常视觉版未扫到可买商品（%s），不写本周门控，下次再验', detail)
            return f"  🛒 白荆回廊每周商店购买: ☑️ {detail}"
        _record_baijing_task(
            logger,
            "weekly",
            "每周商店购买",
            "failed",
            f"视觉版未完成：{detail}",
            extra={"week": week_key, "engine": "vision", **vision},
        )
        logger.warning('[白荆回廊] 视觉版俱乐部商店购买未完成（%s），记失败，下次运行重试', detail)
        return "  🛒 白荆回廊每周商店购买: ❌ 失败（下次运行重试）"
    except Exception as e:
        logger.warning('[白荆回廊] 周常执行异常: %s', e, exc_info=True)
        _record_baijing_task(logger, "weekly", "每周商店购买", "failed", f"异常: {e}")
        return f"  🛒 白荆回廊每周商店购买: ❌ 异常: {e}"


def _maybe_run_fitting_weekly(
    logger: logging.Logger, hwnd: Optional[int], stop_check=None
) -> Optional[str]:
    """「拟合回归」每周活动（2026-11-07 提权实机探索后落地）。

    与俱乐部商店**各自独立门控**：商店失败/本周已买过都不影响拟合回归，反之亦然。
    不另建 flow_configs 独立流程——白荆是 post_launch_ingame_flow=baijing 的内置
    模板流程，启动器/加载过场/进主界面都有专门逻辑，独立 run_flow 要重做整套并
    多启动一次客户端。挂在这里复用已到主界面的窗口，仍遵守「一个刷新周期一条
    独立门控」。

    周口径用 weekly_flow_week_key()（ISO 周、整体后移 4 小时，对齐其它每周流程），
    meta 键 weekly_flow:BAIJING_FITTING。失败不写标记，下次批次按游戏内
    「本周累积波次 N/50」自动补打剩余场次，天然幂等。
    """
    try:
        from ..storage.workflow_db import WorkflowDB
        from .background_template_runner import weekly_flow_meta_key, weekly_flow_week_key

        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        week_key = weekly_flow_week_key()
        meta_key = weekly_flow_meta_key("BAIJING_FITTING")
        if db.get_task_meta(meta_key) == week_key:
            _record_baijing_task(
                logger, "fitting_weekly", "拟合回归（每周）", "already", "本周已完成",
                extra={"week": week_key},
            )
            return None

        from .baijing_fitting import run_fitting_regression

        game_hwnd = _ensure_baijing_window_valid(logger, hwnd) or _resolve_baijing_window(logger)
        if not game_hwnd:
            _record_baijing_task(
                logger, "fitting_weekly", "拟合回归（每周）", "failed", "找不到游戏窗口",
                extra={"week": week_key},
            )
            return "  🎯 白荆回廊拟合回归: ❌ 找不到游戏窗口（下次运行重试）"

        result = run_fitting_regression(logger, game_hwnd, stop_check=stop_check)
        ok = bool(result.get("ok"))
        detail = str(result.get("detail") or "无结果")
        if ok:
            try:
                db.set_task_meta(meta_key, week_key)
            except Exception as e:
                logger.warning('[白荆回廊] 写入拟合回归周标记失败: %s', e)
        _record_baijing_task(
            logger, "fitting_weekly", "拟合回归（每周）",
            "success" if ok else "failed", detail,
            extra={"week": week_key, "runs": result.get("runs"), "claimed": result.get("claimed")},
        )
        logger.info('[白荆回廊] 拟合回归%s: %s', '执行成功，本周不再重复' if ok else '执行失败，下次重试', detail)
        return f"  🎯 白荆回廊拟合回归: {'✅' if ok else '❌'} {detail}"
    except Exception as e:
        logger.warning('[白荆回廊] 拟合回归阶段异常: %s', e, exc_info=True)
        _record_baijing_task(
            logger, "fitting_weekly", "拟合回归（每周）", "failed", f"异常: {e}",
        )
        return f"  🎯 白荆回廊拟合回归: ❌ 异常: {e}"


def _maybe_run_trial_periodic(
    logger: logging.Logger, hwnd: Optional[int], stop_check=None
) -> Optional[str]:
    """「角色试玩（试玩关卡）」周期活动（2026-11-19 截图接入）。

    实测约 14 天刷新 → 独立日期门控（meta=periodic_flow:BAIJING_TRIAL，
    存上次成功 ISO 日期）；失败不写标记，下一批按门控重试。链路与目标见
    `runtime/baijing_trial.py`（活动中心 → 试玩关卡 → 逐槽开战，战斗段复用
    拟合回归）。与俱乐部商店/拟合回归/联合训练场各自独立门控，互不连坐。
    """
    try:
        import datetime as _dt

        from ..storage.workflow_db import WorkflowDB
        from .baijing_trial import TRIAL_META_KEY, run_trial_activity, trial_due

        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        last = db.get_task_meta(TRIAL_META_KEY)
        if not trial_due(last):
            _record_baijing_task(
                logger, "trial_periodic", "角色试玩（14天）", "already",
                f"周期未到（上次 {last}）", extra={"last": last},
            )
            return None

        game_hwnd = _ensure_baijing_window_valid(logger, hwnd) or _resolve_baijing_window(logger)
        if not game_hwnd:
            _record_baijing_task(
                logger, "trial_periodic", "角色试玩（14天）", "failed", "找不到游戏窗口",
            )
            return "  🎭 白荆回廊角色试玩: ❌ 找不到游戏窗口（下次运行重试）"

        result = run_trial_activity(logger, game_hwnd, stop_check=stop_check)
        ok = bool(result.get("ok"))
        detail = str(result.get("detail") or "无结果")
        if ok:
            try:
                db.set_task_meta(TRIAL_META_KEY, _dt.date.today().isoformat())
            except Exception as e:
                logger.warning('[白荆回廊] 写入角色试玩周期标记失败: %s', e)
        _record_baijing_task(
            logger, "trial_periodic", "角色试玩（14天）",
            "success" if ok else "failed", detail,
            extra={
                "fought": result.get("fought"),
                "slots": result.get("slots"),
                "last": last,
            },
        )
        logger.info(
            '[白荆回廊] 角色试玩%s: %s', '执行成功，本周期不再重复' if ok else '执行失败，下次重试', detail
        )
        return f"  🎭 白荆回廊角色试玩: {'✅' if ok else '❌'} {detail}"
    except Exception as e:
        logger.warning('[白荆回廊] 角色试玩阶段异常: %s', e, exc_info=True)
        _record_baijing_task(
            logger, "trial_periodic", "角色试玩（14天）", "failed", f"异常: {e}",
        )
        return f"  🎭 白荆回廊角色试玩: ❌ 异常: {e}"


def _maybe_run_monthly(logger: logging.Logger, hwnd: Optional[int], stop_check=None) -> Optional[str]:
    """每月执行一次：有猫零售「有猫兑换」按清单购买（2026-10-25 新增）。

    购买清单来自 app_config.json → baijing.cat_exchange.items（当月还没定买什么，
    所以清单默认为空）。**清单为空时只报「待配置」，不进商店、不买任何东西，
    也不写月度 meta**——等清单补上后本月还能补跑。
    """
    try:
        from ..storage.workflow_db import WorkflowDB
        import time as _t
        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        month_key = _t.strftime("%Y-%m")
        meta_key = "monthly_sequence:baijing_cat_exchange"
        if db.get_task_meta(meta_key) == month_key:
            logger.info("[白荆回廊] 每月有猫兑换 本月已执行，跳过")
            _record_baijing_task(
                logger, "monthly", "每月有猫兑换", "already", "本月已完成",
                extra={"month": month_key},
            )
            return "  🛒 白荆回廊每月有猫兑换: ☑️ 本月已执行"
        # 1) 读清单（空 → 诚实跳过，不碰游戏）
        try:
            from .baijing_cat_exchange import load_cat_exchange_plan
            plan = load_cat_exchange_plan(logger)
        except Exception as e:
            logger.warning('[白荆回廊] 读取有猫兑换清单失败: %s', e, exc_info=True)
            plan = {"enabled": True, "tab": "", "items": []}
        if not plan.get("enabled"):
            _record_baijing_task(
                logger, "monthly", "每月有猫兑换", "skipped", "配置已关闭",
                extra={"month": month_key},
            )
            return "  🛒 白荆回廊每月有猫兑换: ⏸ 已关闭"
        if not plan.get("items"):
            _record_baijing_task(
                logger, "monthly", "每月有猫兑换", "skipped", "购买清单为空（待定）",
                extra={"month": month_key},
            )
            logger.info("[白荆回廊] 每月有猫兑换：购买清单为空（待定），本次不进入商店")
            return "  🛒 白荆回廊每月有猫兑换: ⏸ 购买清单待定"
        # 2) 进商店按清单买
        try:
            from .baijing_cat_exchange import run_cat_exchange_monthly
            shop_hwnd = _ensure_baijing_window_valid(logger, hwnd) or _resolve_baijing_window(logger)
            result = run_cat_exchange_monthly(logger, shop_hwnd, stop_check=stop_check)
        except Exception as e:
            logger.warning('[白荆回廊] 有猫兑换购买异常: %s', e, exc_info=True)
            _record_baijing_task(
                logger, "monthly", "每月有猫兑换", "failed", f"异常: {e}",
                extra={"month": month_key},
            )
            return f"  🛒 白荆回廊每月有猫兑换: ❌ 异常: {e}"
        status = result.get("status")
        detail = result.get("detail") or ""
        if status in ("success", "already"):
            try:
                db.set_task_meta(meta_key, month_key)
            except Exception as e:
                logger.warning('[白荆回廊] 写入月度 meta 失败: %s', e)
            _record_baijing_task(
                logger, "monthly", "每月有猫兑换",
                "success" if status == "success" else "already",
                detail, extra={"month": month_key, **result},
            )
            icon = "✅" if status == "success" else "☑️"
            return f"  🛒 白荆回廊每月有猫兑换: {icon} {detail}"
        _record_baijing_task(
            logger, "monthly", "每月有猫兑换", "failed", detail or "执行失败",
            extra={"month": month_key, **result},
        )
        logger.warning('[白荆回廊] 每月有猫兑换失败：%s', detail)
        return f"  🛒 白荆回廊每月有猫兑换: ❌ {detail or '失败（下次运行重试）'}"
    except Exception as e:
        logger.warning('[白荆回廊] 月度任务执行异常: %s', e, exc_info=True)
        _record_baijing_task(logger, "monthly", "每月有猫兑换", "failed", f"异常: {e}")
        return f"  🛒 白荆回廊每月有猫兑换: ❌ 异常: {e}"


def _close_baijing_game(logger: logging.Logger):
    """关闭白荆游戏与启动器进程树。"""
    try:
        from .foreground_flow_runner import close_flow_processes
        hwnd = _resolve_baijing_window(logger)
        pid = None
        if hwnd:
            try:
                import win32process as _wp
                _, pid = _wp.GetWindowThreadProcessId(hwnd)
            except Exception:
                pid = None
        close_flow_processes(logger, "BaiJing", pid=pid, process_names=[GAME_PROCESS, LAUNCHER_PROCESS])
        logger.info("[白荆回廊] 已请求关闭游戏进程")
    except Exception as e:
        logger.warning('[白荆回廊] 关闭游戏失败: %s', e, exc_info=True)


def _make_stop_check_with_heartbeat(controller):
    """构造白荆一条龙的停止回调：每次轮询停止标志的同时上报任务线程心跳。

    execute_task 在任务一开始就启动 task_heartbeat_watchdog，但 beat() 原本只在
    _monitor_game 循环里调用——白荆走 run_baijing_full_flow，全程零心跳，整条
    流程超过 600 秒就被看门狗按"任务线程卡死"误杀（2026-10-25 冷启动实例：光等
    游戏本体进程就 4 分钟，09:38:41 在进入阶段被 600s 无心跳腰斩，连日常都没跑到）。
    白荆流程所有长循环本来就轮询 stop_check（见 AGENTS「长等待必须可中断」），
    借这个既有节拍捎带心跳：线程真卡死时停止轮询、心跳随之停止，看门狗保护不失效。
    """
    if controller is None:
        return None
    heartbeat = getattr(controller, "_heartbeat", None)

    def _stop_and_beat() -> bool:
        if heartbeat is not None:
            try:
                heartbeat.beat()
            except Exception:
                # 心跳上报失败不能影响停止判定（beat 只是时间戳写入，实际不会抛）
                pass
        # 看门狗止损只中止当前任务，也要让白荆流程的等待循环响应；
        # 有控制器方法时优先走它，老调用方/测试桩仍回退到原始标志。
        task_abort = getattr(controller, "_task_abort_requested", None)
        if callable(task_abort):
            return bool(task_abort())
        return bool(getattr(controller, "stop_current_task", False))

    return _stop_and_beat


def run_baijing_full_flow(config: dict, logger: logging.Logger, controller=None) -> bool:
    """白荆回廊一条龙：进入游戏 → 日常(视觉版) → 验证(WGC截图) → 周常(视觉版) → 月度(有猫兑换) → 关闭。

    - 日常为视觉版流程（baijing_daily.run_baijing_daily_vision_flow）：
      主界面 → 点「任务」→ 日常任务列表 → 领取 → 关闭回主界面，不依赖固定坐标。
    - 验证仍为固定点击序列回放（验证的 mark 处做 WGC 截图并压缩落盘）；
      周常（俱乐部商店全量购买）为视觉版 baijing_shop.buy_club_store_all，
      跑不通时回退旧坐标序列。
    - 月度（2026-10-25 新增）：有猫零售「有猫兑换」按配置清单购买
      （baijing_cat_exchange.run_cat_exchange_monthly），每月一次；
      清单为空（买什么还没定）时只报「待定」，不进商店。
    - 结果写入 daily_progress（game_key=baijing），验证图路径在 extra.verify_image。
    - 无论成功失败，最终关闭游戏（除非被 stop 提前中断）。
    - 返回 False 仅代表进入阶段失败，其余步骤失败仍返回 True 让上层按脚本时长判定。
    """
    stop_check = _make_stop_check_with_heartbeat(controller)
    try:
        logger.info("=" * 50 + "\n[白荆回廊] 一条龙开始\n" + "=" * 50)
        # 1) 进入游戏（视觉方案）
        ok_entry = run_baijing_ingame_flow(config, logger, stop_check=stop_check)
        if not ok_entry:
            _record_baijing_task(logger, "enter_game", "进入游戏", "failed", "视觉方案未完成")
            logger.error("[白荆回廊] 进入游戏失败，跳过后续任务并尝试关闭")
            _record_baijing_task(logger, "daily", "日常任务", "skipped", "进入失败跳过")
            _record_baijing_task(logger, "verify", "验证", "skipped", "进入失败跳过")
            _close_baijing_game(logger)
            return False
        _record_baijing_task(logger, "enter_game", "进入游戏", "success", "已进入主界面")
        # 拿到窗口
        hwnd = _resolve_baijing_window(logger)
        if hwnd:
            _focus_game_window(logger, hwnd)
            time.sleep(1.0)
        else:
            logger.warning("[白荆回廊] 未能定位游戏窗口，日常视觉流程将自行重试定位")

        if stop_check and stop_check():
            logger.info("[白荆回廊] 收到停止信号，跳过日常/验证/周常")
            _close_baijing_game(logger)
            return False

        # 2) 日常（视觉版：主界面 → 任务 → 日常任务列表 → 领取，2026-10-18 重构；
        #    旧固定坐标序列 BAIJING_DAILY_SEQ 保留作历史归档，不再默认回放）
        try:
            from .baijing_daily import run_baijing_daily_vision_flow
            ok_daily = run_baijing_daily_vision_flow(logger, hwnd, stop_check=stop_check)
            if ok_daily:
                logger.info("[白荆回廊] 日常完成")
            else:
                if stop_check and stop_check():
                    _record_baijing_task(logger, "daily", "日常任务", "skipped", "用户停止")
                    _close_baijing_game(logger)
                    return False
                logger.warning("[白荆回廊] 日常未完成，仍继续验证")
        except Exception as e:
            _record_baijing_task(logger, "daily", "日常任务", "failed", f"异常: {e}")
            logger.error('[白荆回廊] 日常异常: %s', e, exc_info=True)

        if stop_check and stop_check():
            _close_baijing_game(logger)
            return False

        # 3) 验证（含截图）
        verify_path = None
        try:
            ok_verify, verify_path = _play_sequence_with_verify_capture(logger, BAIJING_VERIFY_SEQ, hwnd, stop_check=stop_check)
            if ok_verify:
                extra = {"verify_image": verify_path} if verify_path else {}
                _record_baijing_task(logger, "verify", "验证", "success", "已完成", extra=extra)
                logger.info('[白荆回廊] 验证完成，截图: %s', verify_path)
            else:
                if stop_check and stop_check():
                    _record_baijing_task(logger, "verify", "验证", "skipped", "用户停止")
                    _close_baijing_game(logger)
                    return False
                # 即使回放失败，也尝试补拍一张窗口图保证卡片有图
                if not verify_path:
                    verify_path = _capture_and_compress_verify(logger, hwnd)
                extra = {"verify_image": verify_path} if verify_path else {}
                _record_baijing_task(logger, "verify", "验证", "failed", "回放失败或截图缺失", extra=extra)
                logger.warning("[白荆回廊] 验证失败")
        except Exception as e:
            _record_baijing_task(logger, "verify", "验证", "failed", f"异常: {e}")
            logger.error('[白荆回廊] 验证异常: %s', e, exc_info=True)

        if stop_check and stop_check():
            _close_baijing_game(logger)
            return False

        # 4) 周常（每周一次）
        try:
            weekly_line = _maybe_run_weekly(logger, hwnd, stop_check=stop_check)
            if weekly_line:
                # 额外写一条便于 task_batch_runner 汇总？这里只打日志
                logger.info(weekly_line)
        except Exception as e:
            logger.warning('[白荆回廊] 周常阶段异常: %s', e)

        # 4.5) 拟合回归（每周，2026-11-07 实机落地）：独立周标记，
        #      与上面俱乐部商店互不影响；内部按「本周累积波次」自行决定打 0~2 场。
        try:
            fitting_line = _maybe_run_fitting_weekly(logger, hwnd, stop_check=stop_check)
            if fitting_line:
                logger.info(fitting_line)
        except Exception as e:
            logger.warning('[白荆回廊] 拟合回归阶段异常: %s', e)

        # 4.6) 角色试玩（约 14 天周期，2026-11-19 截图接入）：活动中心 →
        #      试玩关卡 → 逐槽开战（战斗段复用拟合链）；独立日期门控。
        #      放在联合训练场之前：试玩退场停在哪页不确定，后面 joint 的
        #      _ensure_main_ui 多做一轮恢复兜底。
        try:
            trial_line = _maybe_run_trial_periodic(logger, hwnd, stop_check=stop_check)
            if trial_line:
                logger.info(trial_line)
        except Exception as e:
            logger.warning('[白荆回廊] 角色试玩阶段异常: %s', e)

        # 4.7) 联合训练场（2026-11-15 入口层）：只读侦察——外勤 → 联合训练场 →
        #      防区状态识别取证；摆队（队长不可重复）/每周结算领取等实机取证
        #      后接入（phase 2）。分支失败不连坐（同回声猎区口径）。
        try:
            from .baijing_joint_training import run_joint_training_recon

            joint = run_joint_training_recon(logger, hwnd, stop_check=stop_check)
            _record_baijing_task(
                logger,
                "joint_training",
                "联合训练场",
                joint.get("status", "skipped"),
                joint.get("detail", ""),
                extra={
                    k: joint[k]
                    for k in ("zones", "countdown", "entered", "returned_main")
                    if joint.get(k) is not None
                },
            )
            logger.info('[白荆回廊] 联合训练场：%s %s', joint.get('status'), joint.get('detail'))
        except Exception as e:
            logger.warning('[白荆回廊] 联合训练场阶段异常: %s', e)

        if stop_check and stop_check():
            _close_baijing_game(logger)
            return False

        # 5) 月度（有猫兑换按清单购买，每月一次；清单为空则只报「待定」）
        try:
            monthly_line = _maybe_run_monthly(logger, hwnd, stop_check=stop_check)
            if monthly_line:
                logger.info(monthly_line)
        except Exception as e:
            logger.warning('[白荆回廊] 月度阶段异常: %s', e)

        # 6) 关闭游戏
        logger.info("[白荆回廊] 一条龙任务结束，准备关闭游戏")
        _close_baijing_game(logger)
        logger.info("=" * 50 + "\n[白荆回廊] 一条龙结束\n" + "=" * 50)
        return True
    except Exception as e:
        logger.error('[白荆回廊] 一条龙异常: %s', e, exc_info=True)
        try:
            _close_baijing_game(logger)
        except Exception as exc:
            logger.debug("[白荆回廊] 异常退出时关闭游戏失败: %s", exc)
        return False
