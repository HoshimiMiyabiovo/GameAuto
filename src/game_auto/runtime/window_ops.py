"""窗口级通用操作：各流程脚本共享的「窗口矩形 / 点击 / OCR / 前台化」薄封装。

背景：领取脚本（astudio/codearts/dumate/lingxi/raccoon/qoder）与启动器
（genshin/nikki/starrail/azur）此前各自复制同一套窗口操作：惰性导入
foreground_flow_runner、30% 遮挡复核、屏幕/客户区坐标换算、OCR 容错、
进程探测。逻辑一致却散在十来个文件里，改一处漏一处的风险随游戏数增长。
本模块是唯一实现，各文件只保留别名（函数名不变，打桩点不变）。

调用约定（别改坏了）：
- 重量级依赖（foreground_flow_runner / ocr_click_tester，导入即拉起 OCR
  运行时）一律**函数内惰性导入**：顶层导入会拖慢 GUI 启动，并可能与
  flow_runner 形成循环依赖。
- 各模块用别名导入保留模块级私有名，例如
  `from .window_ops import ocr_window as _ocr`。回归套件靠
  `patch.object(模块, "_ocr")` 打桩，别名后模块全局在调用时解析，打桩有效。
- `ocr_window` 不吞异常（领取脚本要感知 OCR 故障）；启动器「OCR 失败当
  空帧继续」用 `ocr_window_safe(..., tag=游戏名)`，日志前缀由 tag 提供。
- `ensure_visible` 的遮挡阈值 30% 是 Qoder 2026-10-24 假阳性的既有防线，
  不要按游戏分叉；只有文案里的窗口名用 `label` 参数化（DuMate 叫「搭子窗口」，
  Qoder 叫「Qoder 窗口」）。
"""

from __future__ import annotations

import logging
import time
from typing import List, Tuple

# 遮挡率闸门：≥30% 认为点击会被别的窗口吞掉（Qoder 2026-10-24 假阳性同款防线）。
OBSCURED_RATIO_MAX = 0.3
# 聚焦后等窗口动画/置前稳定；被遮挡时再聚焦一次复测。
FOCUS_SETTLE_SEC = 0.8


def window_rect(hwnd: int):
    """窗口屏幕矩形 (left, top, width, height)；拿不到返回 None。"""
    from .foreground_flow_runner import _window_rect as impl

    return impl(hwnd)


def focus_window(hwnd: int) -> None:
    """把窗口切到前台（不做遮挡复核）。"""
    from .foreground_flow_runner import _focus_window

    _focus_window(hwnd)


def click_window_local(hwnd: int, lx: int, ly: int, *, human_move: bool = False) -> bool:
    """在窗口客户区坐标点击；返回是否真的发出了点击。

    human_move=True 时由 foreground_flow_runner 按人手缓动轨迹移鼠、停稳后再按
    （小浣熊签到，2026-12-16 起）；默认 False 保持原单次落点行为。
    """
    from .foreground_flow_runner import _click_window_local

    return bool(_click_window_local(hwnd, int(lx), int(ly), human_move=bool(human_move)))


def click_screen_center(center) -> None:
    """按屏幕绝对坐标点位点击。"""
    from .foreground_flow_runner import _click_screen

    _click_screen(int(center[0]), int(center[1]))


def ocr_window(logger: logging.Logger, hwnd: int, region=None) -> List[dict]:
    """整窗（或指定区域）OCR；异常向上抛，由调用方决定是否 fail-closed。"""
    from .ocr_click_tester import ocr_window_content

    return ocr_window_content(logger, hwnd=hwnd, region=region) or []


def ocr_window_safe(
    logger: logging.Logger,
    hwnd: int,
    region=None,
    *,
    tag: str = "",
) -> List[dict]:
    """OCR 失败按空帧返回，只记 warning —— 启动器等待循环用（不因 OCR 崩流程）。"""
    from .ocr_click_tester import ocr_window_content

    try:
        return ocr_window_content(logger, hwnd=hwnd, region=region) or []
    except Exception:  # noqa: BLE001 - OCR 属可重试环节，空帧交给等待逻辑
        logger.warning("[%s] OCR 失败", tag or "启动器", exc_info=True)
        return []


def ensure_visible(hwnd: int, label: str = "窗口") -> Tuple[bool, str]:
    """前台化 + 遮挡复核：≥30% 遮挡时重聚焦一次，仍遮挡则拒绝执行。

    返回 (ok, reason)。点击脚本进入流程前必须过这道闸，否则点击会落进
    别的窗口（Qoder 2026-10-24 假阳性）。
    """
    from .ocr_click_tester import _window_obscured_ratio

    focus_window(hwnd)
    time.sleep(FOCUS_SETTLE_SEC)
    try:
        ratio = _window_obscured_ratio(hwnd)
    except Exception:
        ratio = None
    if ratio is not None and ratio >= OBSCURED_RATIO_MAX:
        focus_window(hwnd)
        time.sleep(FOCUS_SETTLE_SEC)
        try:
            ratio = _window_obscured_ratio(hwnd)
        except Exception:
            ratio = None
    if ratio is not None and ratio >= OBSCURED_RATIO_MAX:
        return False, f"{label}被其他窗口遮挡约 {ratio:.0%}"
    return True, ""


def to_local(rect, screen_xy) -> Tuple[int, int]:
    """屏幕绝对坐标 → 窗口客户区相对坐标。"""
    left, top, _w, _h = rect
    return int(screen_xy[0]) - left, int(screen_xy[1]) - top


def item_in_region(
    item: dict,
    rect,
    x_min: float,
    x_max: float,
    y_min: float,
    y_max: float,
) -> bool:
    """OCR 项中心点是否落在窗口比例区域 [x_min, x_max] × [y_min, y_max] 内。"""
    if not rect:
        return False
    left, top, width, height = rect
    center = (item or {}).get("center")
    if not center or len(center) < 2:
        return False
    fx = (center[0] - left) / max(1, int(width))
    fy = (center[1] - top) / max(1, int(height))
    return x_min <= fx <= x_max and y_min <= fy <= y_max


def hwnd_pid(hwnd: int) -> int:
    """窗口所属进程 PID；句柄无效返回 0。"""
    import win32process

    try:
        return int(win32process.GetWindowThreadProcessId(hwnd)[1])
    except Exception:
        return 0


def process_name(pid: int) -> str:
    """PID → 小写进程名；进程已退出返回空串。"""
    import psutil

    try:
        return (psutil.Process(pid).name() or "").lower()
    except Exception:
        return ""


def window_alive(hwnd: int) -> bool:
    """窗口句柄是否仍存在。"""
    import win32gui

    try:
        return bool(hwnd) and bool(win32gui.IsWindow(hwnd))
    except Exception:
        return False


def pick_text(items, texts, min_conf: float = 0.4, region=None):
    """在 OCR 结果里按候选词挑置信度最高的一块。

    返回 (conf, 命中词, item) 或 None。region=(left, top, width, height)
    时只接受 center 落在区域内的块（未做区域截图的场景用）。
    """
    best = None
    for item in items:
        text = str(item.get("text") or "")
        if not text:
            continue
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < min_conf:
            continue
        if region:
            x, y = item.get("center", (0, 0))
            left, top, width, height = region
            if not (left <= x <= left + width and top <= y <= top + height):
                continue
        for cand in texts:
            if cand in text:
                if best is None or conf > best[0]:
                    best = (conf, cand, item)
                break
    return best
