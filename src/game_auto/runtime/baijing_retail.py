"""白荆回廊·有猫零售公共导航与购买弹窗原语（供 daily / shop / cat_exchange 共用）。

职责：
- 主界面底栏「有猫零售」进入/退出（``_open_retail_shop`` / ``_leave_retail_shop``）；
- 购买确认弹窗识别、点击「购买」与到账等待（``_buy_in_dialog`` / ``_wait_purchase_settled``）；
- 零售页与弹窗的公共几何/OCR 常量（``SHOP_*``）。

分层约定：
- 本模块只依赖 ``baijing_core``、``baijing_common`` 与 ``foreground_flow_runner``；
- ``baijing_shop`` 与 ``baijing_cat_exchange`` 从本模块导入零售共享能力，不再反向依赖
  ``baijing_daily``；``baijing_daily`` 保留同名导入与 facade 重导出以兼容现有调用方。
"""

from __future__ import annotations

import logging
import time

import pyautogui

from .baijing_common import (
    MAX_CLOSE_ATTEMPTS,
    _click_ratio,
    _dismiss_overlay,
    _ensure_window,
    _ocr_best_match,
    _stopped,
    _wait_page_markers,
)
from .baijing_core import _focus_game_window, detect_baijing_main_ui
from .flow_primitives import sleep_interruptible
from .foreground_flow_runner import _pyautogui_click_guarded


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。"""
    return sleep_interruptible(seconds, stop_check)


# 主界面底栏「有猫零售」（夹在「精神深潜」与「活动中心」之间）
SHOP_ENTRY_TEXTS = ("有猫零售",)
SHOP_ENTRY_REGION = (0.62, 0.88, 0.80, 1.00)
SHOP_ENTRY_FALLBACK = (0.712, 0.935)

# 零售页特征文字（不用「客服」：主界面左下角有「Q客服」，子串匹配会假命中）
SHOP_PAGE_MARKERS = (
    "有猫推荐", "精选礼包", "已购礼包自动收起", "X晶体充值", "X晶体验值",
)

# 已买完时的字样（找不到价格/「免费」时用来区分"已领取"与"没找到"）
SHOP_SOLD_OUT_TEXTS = ("剩余0件", "已售罄", "已购买", "已领完")

# 购买确认弹窗特征（不要把「购买」当弹窗特征：买完后卡片变「已购买」会永远命中）
SHOP_DIALOG_MARKERS = ("内容", "合计")
SHOP_DIALOG_REGION = (0.15, 0.20, 0.92, 0.80)
SHOP_DIALOG_BUY_TEXTS = ("购买",)
SHOP_DIALOG_BUY_REGION = (0.35, 0.55, 0.95, 0.85)
SHOP_BUY_FALLBACK = (0.606, 0.707)

# 「最大」购买数量按钮：弹窗内 + 号右侧的蓝色双箭头图标（仅俱乐部商店使用）
SHOP_MAX_QTY_FALLBACK = (0.713, 0.524)

# 零售页左上「返回」与打开零售页最大尝试次数
SHOP_BACK_REGION = (0.0, 0.0, 0.20, 0.10)
SHOP_MAX_ATTEMPTS = 2


def _open_retail_shop(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """主界面底栏点「有猫零售」进入零售页（OCR 优先，比例兜底）。"""
    _focus_game_window(logger, hwnd)
    hit = _ocr_best_match(
        logger, SHOP_ENTRY_TEXTS, hwnd, frac_region=SHOP_ENTRY_REGION, min_conf=0.55
    )
    if hit:
        _pyautogui_click_guarded(*hit["center"])
        logger.info("[白荆回廊·日常] 点击「有猫零售」@ %s", hit["center"])
    else:
        _click_ratio(logger, hwnd, SHOP_ENTRY_FALLBACK, "「有猫零售」（比例兜底）")
    return _wait_page_markers(logger, hwnd, SHOP_PAGE_MARKERS, timeout=8.0, stop_check=stop_check)


def _buy_in_dialog(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """购买确认弹窗点「购买」（OCR 优先，比例兜底）。"""
    hit = _ocr_best_match(
        logger, SHOP_DIALOG_BUY_TEXTS, hwnd, frac_region=SHOP_DIALOG_BUY_REGION, min_conf=0.55
    )
    if hit:
        _pyautogui_click_guarded(*hit["center"])
        logger.info("[白荆回廊·日常] 点击「购买」@ %s", hit["center"])
    else:
        _click_ratio(logger, hwnd, SHOP_BUY_FALLBACK, "「购买」（比例兜底）")
    return True


def _wait_purchase_settled(logger: logging.Logger, hwnd, timeout: float = 12.0, stop_check=None) -> str:
    """点完「购买」后确认到账。返回 "purchased" / "unknown"。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _stopped(stop_check):
            return "unknown"
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            return "unknown"
        if _ocr_best_match(
            logger, SHOP_DIALOG_MARKERS, hwnd, min_conf=0.55, frac_region=SHOP_DIALOG_REGION
        ):
            if not _sleep(1.0, stop_check):
                return "unknown"
            continue
        _dismiss_overlay(logger, hwnd)
        sold = _ocr_best_match(logger, SHOP_SOLD_OUT_TEXTS, hwnd, min_conf=0.5)
        if sold:
            logger.info("[白荆回廊·日常] 卡片显示 %r，确认购买成功", sold["text"])
        else:
            logger.info("[白荆回廊·日常] 购买弹窗已关闭，确认购买完成")
        return "purchased"
    logger.warning("[白荆回廊·日常] 点「购买」后弹窗仍在，未确认到账")
    return "unknown"


def _leave_retail_shop(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """零售页返回主界面（左上「返回」→ ESC），返回是否已回主界面。"""
    for attempt in range(1, MAX_CLOSE_ATTEMPTS + 1):
        if _stopped(stop_check):
            return False
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            return False
        _dismiss_overlay(logger, hwnd)
        ok, _ = detect_baijing_main_ui(logger, hwnd, budget_sec=2.0)
        if ok:
            logger.info("[白荆回廊·日常] 已从零售页回到主界面")
            return True
        back = _ocr_best_match(logger, ("返回",), hwnd, frac_region=SHOP_BACK_REGION, min_conf=0.55)
        if back:
            _pyautogui_click_guarded(*back["center"])
            logger.info("[白荆回廊·日常] 点击零售页「返回」@ %s", back["center"])
        else:
            _focus_game_window(logger, hwnd)
            pyautogui.press("escape")
            logger.info("[白荆回廊·日常] 按 ESC 退出零售页 (#%s/%s)", attempt, MAX_CLOSE_ATTEMPTS)
        if not _sleep(1.5, stop_check):
            return False
    ok, _ = detect_baijing_main_ui(logger, hwnd, budget_sec=2.0)
    if not ok:
        logger.warning("[白荆回廊·日常] 多次尝试后仍未从零售页回到主界面")
    return ok
