"""灵犀AI助手 每日算力豆领取（2026-12-08 接入薅羊毛集合）。

页面模型（用户截图 + 2026-12-08 提权实机截图/OCR 实锤，1500×959 窗口）：
灵犀AI助手（中国移动，Tauri + WebView2，`<ProgramFiles>\\移动灵犀\\灵犀AI助手\\lingxi-assistant.exe`，
进程 `lingxi-assistant.exe`，窗口标题「灵犀AI助手」）主界面 = 左侧栏（灵犀 AI 助手 /
新建对话 / 技能 / 定时任务 / 智能体 / 最近对话）+ 中央「我是灵犀，有什么可以帮你吗？」
+ 底部输入框「发送消息给灵犀...」；**左下角**（用户头像/手机号上方）固定卡片：
  「AI每日畅想计划」标题 + 「200算力豆免费领」紫色副标题 + 浅灰胶囊按钮 [立即领取]
  + 右侧礼物插画 + 右上角 ×。
点击「立即领取」后 0.4s 内弹出居中成功弹窗：
  「领取成功」+ 活动名称 AI每日畅想计划 + 发放算力豆 200个 + 有效期 31天 + [关闭]。
关闭弹窗后卡片按钮就地变为「已领取，去查看」（标题/副标题不变）。

用户需求口径：把「AI每日畅想计划 200算力豆免费领」并入薅羊毛集合，每天点一下领取。

成败核验（fail-closed，无本地领取日志）：
  - 点击后必须看到居中弹窗「领取成功」+「发放算力豆」（OCR 双词），或卡片出现
    「已领取」；二者都没有 → 失败。
  - 已领态「已领取，去查看」也含「领取」子串，必须先判 claimed 再判 claimable，
    顺序反了会把已领态再点一次。
  - 卡片找不到（被用户 × 关掉/未登录/活动下线）→ 失败，不按幂等成功糊弄：
    卡片有独立关闭按钮，缺席不能证明今天已领。

坐标系：box 是截图局部坐标、center 是屏幕绝对坐标；并块换算用相对块中心的偏移。

权限：灵犀客户端以管理员运行（TokenElevation=1，2026-12-08 实测）；本程序必须同样
提权，否则 UIPI 会静默吞掉点击（run_flow 的 `_uipi_block_reason` 会提前拦）。
"""

from __future__ import annotations

import logging
import time
from typing import List, Optional, Sequence, Tuple

LOGGER = logging.getLogger("GameAutomation")

# 卡片锚点词：确认左下角那块是「AI每日畅想计划」卡片，而不是别处的「立即领取」。
# 「算力豆免费领」是副标题全串；「每日畅想」容忍 OCR 漏掉 AI/计划 的形态。
CARD_ANCHOR_TEXTS = ("AI每日畅想计划", "算力豆免费领", "每日畅想")
CLAIM_BUTTON_TEXT = "立即领取"
# 已领态文字（2026-12-08 实机：关闭成功弹窗后按钮变「已领取，去查看」）。
CLAIMED_TEXTS = ("已领取", "今日已领", "明日再来")
# 成功弹窗（2026-12-08 实机 OCR）：「领取成功」+「发放算力豆」双词才算成功。
SUCCESS_TITLE_TEXT = "领取成功"
SUCCESS_DETAIL_TEXTS = ("发放算力豆", "算力豆")
CLOSE_BUTTON_TEXT = "关闭"

# 卡片搜索区：窗口左下角（x ≤ 0.35w、y ≥ 0.70h）。实测 1500×959 卡片
# x 0.046-0.267、y 0.797-0.925；按钮中心 (0.062, 0.859)。
CARD_REGION_X_MAX_FRAC = 0.35
CARD_REGION_Y_MIN_FRAC = 0.70

# 成功弹窗搜索区：窗口中央（弹窗居中，与窗口大小无关）。实测 1500×959：
# 「领取成功」相对 (0.362, 0.410)，「关闭」相对 (0.559, 0.565)。
DIALOG_REGION_X_MIN_FRAC = 0.15
DIALOG_REGION_X_MAX_FRAC = 0.85
DIALOG_REGION_Y_MIN_FRAC = 0.25
DIALOG_REGION_Y_MAX_FRAC = 0.80

# OCR 并块兜底：卡片标题/副标题/按钮并成一块时，按钮在卡片内**左对齐**、
# 位于块的最后一行。按钮宽约 60px，左缘内缩 30px≈按钮中心；按钮高约 22px，
# 底缘上缩 12px≈按钮中心。
MERGED_BUTTON_INSET_LEFT = 30
MERGED_BUTTON_INSET_BOTTOM = 12

CARD_WAIT_SEC = 30.0      # 主界面出来后等卡片（WebView 首帧渲染可能滞后）
VERIFY_POLL_SEC = 20.0    # 点击后等「领取成功」/已领取态
CLOSE_WAIT_SEC = 5.0      # 关闭成功弹窗的等待预算


def _norm_text(text) -> str:
    """OCR 子串匹配前的归一化：去全部空白 + 去截断省略号 + 小写。"""
    return "".join(str(text or "").split()).replace("…", "").lower()


def _in_region(item: dict, rect, x_min: float, x_max: float, y_min: float, y_max: float) -> bool:
    if not rect:
        return False
    left, top, width, height = rect
    center = (item or {}).get("center")
    if not center or len(center) < 2:
        return False
    fx = (center[0] - left) / max(1, int(width))
    fy = (center[1] - top) / max(1, int(height))
    return x_min <= fx <= x_max and y_min <= fy <= y_max


def card_region_blocks(results: Sequence[dict], rect) -> List[dict]:
    """过滤出窗口左下角每日畅想卡片区域的 OCR 块（纯函数）。"""
    return [
        item
        for item in results or []
        if _in_region(item, rect, 0.0, CARD_REGION_X_MAX_FRAC, CARD_REGION_Y_MIN_FRAC, 1.0)
    ]


def dialog_region_blocks(results: Sequence[dict], rect) -> List[dict]:
    """过滤出窗口中央成功弹窗区域的 OCR 块（纯函数）。"""
    return [
        item
        for item in results or []
        if _in_region(
            item,
            rect,
            DIALOG_REGION_X_MIN_FRAC,
            DIALOG_REGION_X_MAX_FRAC,
            DIALOG_REGION_Y_MIN_FRAC,
            DIALOG_REGION_Y_MAX_FRAC,
        )
    ]


def card_anchor_present(blocks: Sequence[dict]) -> bool:
    """左下区域里是否有卡片锚点词（区分「卡片在但按钮没认出」）。"""
    for item in blocks or []:
        text = _norm_text((item or {}).get("text"))
        if text and any(marker in text for marker in CARD_ANCHOR_TEXTS):
            return True
    return False


def claim_button_block(blocks: Sequence[dict]) -> Optional[dict]:
    """在（已过区域闸的）OCR 块里选「立即领取」按钮块（纯函数）。

    优先级：
      1. 归一化后**恰为**「立即领取」的独立块；
      2. 并块：含「立即领取」、长度明显超过按钮四个字、且带卡片锚点词
         （「AI每日畅想计划200算力豆免费领立即领取」这类形态）。
    「已领取，去查看」不含「立即领取」，不会被选中。
    """
    for item in blocks or []:
        if _norm_text((item or {}).get("text")) == CLAIM_BUTTON_TEXT:
            return item
    for item in blocks or []:
        text = _norm_text((item or {}).get("text"))
        if (
            CLAIM_BUTTON_TEXT in text
            and len(text) > len(CLAIM_BUTTON_TEXT) + 2
            and any(marker in text for marker in CARD_ANCHOR_TEXTS)
        ):
            return item
    return None


def claim_click_point(block: dict) -> Optional[Tuple[int, int]]:
    """「立即领取」点击点（纯函数）：精确块取中心；并块按按钮左/下对齐换算。

    坐标系坑：box 是截图局部坐标、center 是屏幕绝对坐标（差一个区域原点）——
    并块兜底不能直接用 box 绝对值，改算「按钮点击位相对块中心的偏移」再叠加
    到 center 上，与原点无关：
        点击位 x = 块左缘 + MERGED_BUTTON_INSET_LEFT
        点击位 y = 块底缘 - MERGED_BUTTON_INSET_BOTTOM
    """
    center = (block or {}).get("center")
    if not center or len(center) < 2:
        return None
    cx, cy = int(center[0]), int(center[1])
    text = _norm_text((block or {}).get("text"))
    box = (block or {}).get("box")
    if text != CLAIM_BUTTON_TEXT and box and len(box) >= 4:
        x1, x2 = int(min(box[0], box[2])), int(max(box[0], box[2]))
        y1, y2 = int(min(box[1], box[3])), int(max(box[1], box[3]))
        if (x2 - x1) > 3 * MERGED_BUTTON_INSET_LEFT:
            target_x = x1 + MERGED_BUTTON_INSET_LEFT
            target_y = y2 - MERGED_BUTTON_INSET_BOTTOM
            cx = int(cx + target_x - (x1 + x2) / 2)
            cy = int(cy + target_y - (y1 + y2) / 2)
    return cx, cy


def card_state(blocks: Sequence[dict]) -> str:
    """卡片状态判定（纯函数）：claimable / claimed / absent。

    - 没有卡片锚点词 → absent（不把别处的「立即领取/已领取」当这张卡）；
    - 已领类文字（已领取/今日已领/明日再来）→ claimed；
      注意先于 claimable 判：已领态「已领取，去查看」也含「领取」子串；
    - 有可点的「立即领取」块 → claimable；
    - 有锚点但两者皆无 → absent（卡片在但按钮/已领态没认出，交给调用方失败）。
    """
    if not card_anchor_present(blocks):
        return "absent"
    for item in blocks or []:
        text = _norm_text((item or {}).get("text"))
        if text and any(keyword in text for keyword in CLAIMED_TEXTS):
            return "claimed"
    if claim_button_block(blocks) is not None:
        return "claimable"
    return "absent"


def success_dialog_state(results: Sequence[dict], rect) -> str:
    """成功弹窗状态（纯函数）：success / title_only / absent。

    只认窗口中央区域。必须同时出现「领取成功」标题与「发放算力豆/算力豆」
    明细，避免把别处一个「领取成功」toast 当成这张活动卡的结果。
    """
    blocks = dialog_region_blocks(results, rect)
    texts = [_norm_text((item or {}).get("text")) for item in blocks]
    if not any(SUCCESS_TITLE_TEXT in text for text in texts):
        return "absent"
    if any(any(detail in text for detail in SUCCESS_DETAIL_TEXTS) for text in texts):
        return "success"
    return "title_only"


def close_button_block(blocks: Sequence[dict]) -> Optional[dict]:
    """成功弹窗里的「关闭」按钮块（纯函数）。"""
    for item in blocks or []:
        if _norm_text((item or {}).get("text")) == CLOSE_BUTTON_TEXT:
            return item
    return None


# ── 真机交互层（pytest 全部打桩，绝不真动鼠标）────────────────────────


def _window_rect(hwnd: int):
    from .foreground_flow_runner import _window_rect as impl

    return impl(hwnd)


def _click(hwnd: int, lx: int, ly: int) -> None:
    from .foreground_flow_runner import _click_window_local

    _click_window_local(hwnd, int(lx), int(ly))


def _ocr(logger: logging.Logger, hwnd: int) -> List[dict]:
    from .ocr_click_tester import ocr_window_content

    return ocr_window_content(logger, hwnd=hwnd) or []


def _ensure_visible(hwnd: int) -> Tuple[bool, str]:
    """前台化 + 遮挡检查（≥30% 拒绝执行，Qoder 2026-10-24 假阳性同款防线）。"""
    from .foreground_flow_runner import _focus_window
    from .ocr_click_tester import _window_obscured_ratio

    _focus_window(hwnd)
    time.sleep(0.8)
    try:
        ratio = _window_obscured_ratio(hwnd)
    except Exception:
        ratio = None
    if ratio is not None and ratio >= 0.3:
        _focus_window(hwnd)
        time.sleep(0.8)
        try:
            ratio = _window_obscured_ratio(hwnd)
        except Exception:
            ratio = None
    if ratio is not None and ratio >= 0.3:
        return False, f"窗口被其他窗口遮挡约 {ratio:.0%}"
    return True, ""


def _to_local(rect, screen_xy) -> Tuple[int, int]:
    left, top, _w, _h = rect
    return int(screen_xy[0]) - left, int(screen_xy[1]) - top


def _wait_for(
    logger: logging.Logger,
    hwnd: int,
    judge,
    timeout_sec: float,
    interval: float,
    stop_check=None,
):
    """轮询 OCR 直到 judge(results) 返回非 None；超时返回 None。

    judge 收到的是**未过滤**的全窗 OCR 结果（区域闸在 judge 内部做，便于纯函数
    直接测）；每轮先打任务心跳并尊重 stop_check。
    """
    from .foreground_flow_runner import _heartbeat_beat

    end = time.time() + max(1.0, float(timeout_sec))
    while time.time() < end:
        _heartbeat_beat()
        if stop_check and stop_check():
            return None
        results = _ocr(logger, hwnd)
        verdict = judge(results)
        if verdict is not None:
            return verdict
        time.sleep(interval)
    return None


def _close_success_dialog(
    logger: logging.Logger,
    hwnd: int,
    rect,
    stop_check=None,
) -> bool:
    """点弹窗「关闭」并确认它消失；关不掉只告警，不把已到账的领取判失败。"""
    from .foreground_flow_runner import _heartbeat_beat

    logger = logger or LOGGER
    deadline = time.time() + CLOSE_WAIT_SEC
    clicked = False
    while time.time() < deadline:
        _heartbeat_beat()
        if stop_check and stop_check():
            return False
        results = _ocr(logger, hwnd)
        if success_dialog_state(results, rect) != "success":
            return True
        button = close_button_block(dialog_region_blocks(results, rect))
        if button is None:
            time.sleep(0.4)
            continue
        point = button.get("center")
        if not point:
            time.sleep(0.4)
            continue
        _click(hwnd, *_to_local(rect, point))
        clicked = True
        logger.info("[灵犀] 已点击成功弹窗「关闭」 @ (%d, %d)", point[0], point[1])
        time.sleep(1.0)
    if clicked:
        logger.warning("[灵犀] 成功弹窗 %ds 内未消失（领取已确认，继续）", int(CLOSE_WAIT_SEC))
    return False


def claim_daily(
    logger: logging.Logger,
    hwnd: int,
    scales=None,
    confidences=None,
    timeout_sec: int = 90,
    stop_check=None,
) -> Tuple[bool, str]:
    """等左下角每日畅想卡片 → 点「立即领取」→ 核验成功弹窗 → 关弹窗。

    契约：成功 (True, 说明)；失败 (False, 原因)。全程尊重 stop_check，且共享
    timeout_sec 总预算（分相等待按剩余预算封顶，防 OCR 变慢时两段等待叠加穿透
    上层步骤超时）。幂等：卡片已是「已领取，去查看」/上次弹窗还开着都按今日
    已领通过；**卡片完全找不到不按幂等成功**（有独立 × 关闭按钮，缺席不能
    证明已领）。
    """
    logger = logger or LOGGER
    del scales, confidences
    rect = _window_rect(hwnd)
    if not rect:
        return False, "未找到灵犀AI助手窗口"
    deadline = time.time() + max(30, int(timeout_sec))

    def budgeted(sec: float) -> float:
        """分相等待按剩余总预算封顶（最少 1s，让 judge 至少跑一轮再判超时）。"""
        return max(1.0, min(sec, deadline - time.time()))

    def stopped() -> bool:
        return bool(stop_check and stop_check())

    visible, reason = _ensure_visible(hwnd)
    if not visible:
        return False, reason

    # ── Phase 0：上次运行点完没关的成功弹窗（幂等出口）──
    if success_dialog_state(_ocr(logger, hwnd), rect) == "success":
        closed = _close_success_dialog(logger, hwnd, rect, stop_check)
        logger.info("[灵犀] 发现上次遗留的「领取成功」弹窗，已按今日已领处理（关闭=%s）", closed)
        return True, "发现「领取成功」弹窗（视为今日已领）"

    def card_judge(ocr_results):
        blocks = card_region_blocks(ocr_results, rect)
        state = card_state(blocks)
        if state == "claimed":
            return ("claimed", None)
        if state == "claimable":
            return ("claimable", claim_button_block(blocks))
        return None

    # ── Phase 1：等卡片出现（已领态直接幂等出口）──
    found = _wait_for(logger, hwnd, card_judge, budgeted(CARD_WAIT_SEC), 1.0, stop_check)
    if stopped():
        return False, "用户请求停止"
    if not found:
        # 卡片可能刚好晚于等待窗口弹出成功弹窗（例如用户手动点过），再认一次。
        if success_dialog_state(_ocr(logger, hwnd), rect) == "success":
            _close_success_dialog(logger, hwnd, rect, stop_check)
            return True, "发现「领取成功」弹窗（视为今日已领）"
        return False, (
            f"左下角未找到「AI每日畅想计划」卡片（等了 {int(CARD_WAIT_SEC)}s；"
            "可能被手动关闭/未登录/活动已下线）"
        )
    state, btn = found
    if state == "claimed":
        logger.info("[灵犀] 卡片显示「已领取」，今日已领（幂等通过）")
        return True, "卡片显示「已领取」，今日已领"

    # ── Phase 2：点击「立即领取」──
    point = claim_click_point(btn)
    if not point:
        return False, "「立即领取」块缺少 center 坐标，无法换算点击点"
    lx, ly = _to_local(rect, point)
    _click(hwnd, lx, ly)
    logger.info(
        "[灵犀] 已点击「%s」 @ (%d, %d) [块: %s]",
        CLAIM_BUTTON_TEXT,
        point[0],
        point[1],
        str((btn or {}).get("text"))[:48],
    )

    # ── Phase 3：核验（fail-closed）：成功弹窗 或 卡片已领取 才算成功 ──
    def verify_judge(ocr_results):
        if not ocr_results:
            # OCR 全空（窗口被挡/引擎故障）≠ 成功：继续轮询，避免假成功。
            return None
        if success_dialog_state(ocr_results, rect) == "success":
            return "success"
        if card_state(card_region_blocks(ocr_results, rect)) == "claimed":
            return "claimed"
        return None

    verdict = _wait_for(logger, hwnd, verify_judge, budgeted(VERIFY_POLL_SEC), 1.0, stop_check)
    if stopped():
        return False, "用户请求停止"
    if verdict == "success":
        closed = _close_success_dialog(logger, hwnd, rect, stop_check)
        msg = "领取成功（已看到「领取成功/发放算力豆」弹窗）"
        if not closed:
            msg += "，但成功弹窗未能关闭"
        logger.info("[灵犀] 领取核验通过: %s", msg)
        return True, msg
    if verdict == "claimed":
        msg = "点击后卡片变为「已领取」"
        logger.info("[灵犀] 领取核验通过: %s", msg)
        return True, msg

    anchor = card_anchor_present(card_region_blocks(_ocr(logger, hwnd), rect))
    extra = "" if anchor else "（且卡片锚点词也不见了，可能点到别处）"
    return False, f"点击「立即领取」后未见「领取成功」弹窗或已领取态{extra}"
