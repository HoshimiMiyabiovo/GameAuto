"""码道Agent Space（CodeArts Agent）每日积分领取（2026-11-16 接入薅羊毛集合）。

页面模型（三张截图像素级实测，1920 宽最大化窗口）：
  右上角标题栏图标条：限时福利 / 侧栏 / 刷新 / 设置 / 表情 / **个人图标**（从右往左
  数过 关闭/最大化/最小化 后的第 4 个，带红点=有权益待领取）→ 点它弹出**下拉面板**
  （账号/总已用积分/活动福利/码道控制台…，面板左缘 x≈1538）→ 鼠标**悬停**（不点击）
  「活动福利」行 → 左侧弹出**签到浮层**（每日签到领100积分 + [每日领取] 按钮，
  浮层右缘 x≈1537，与面板左缘**共享同一条边**）→ 从两四边形连接处把鼠标移进浮层 →
  点「每日领取」。

**鼠标轨迹铁律（实测）**：签到浮层靠悬停保持，鼠标一旦从两四边形连接处以外的
路径接近就会整体消失。所以「活动福利」→ 浮层内 每日领取 必须走受控路径：
  ① 悬停「活动福利」（面板内，y≈160）；
  ② 从该点**水平左移** JUNCTION_ENTRY_DX 像素 —— 两条路径全程贴着 面板∪连接边∪浮层
     的并集走，绝不经过浮层以外的空白区；
  ③ 浮层内再移到「每日领取」并点击。
浮层与面板都是**右锚定**的固定尺寸卡片，以上全是相对像素偏移，与窗口大小/是否最大化
无关；OCR 只用来定位「活动福利」「每日领取」的文字块，不做区域猜测。

同名词防护（2026-12-14 #812/#818）：会话列表标题/聊天区也会出现「活动福利」「今日已领」
（实际标题「活动福利OCR误判今日已领」曾排在全帧 OCR 前面，被当成面板行带去悬停侧栏）。
面板行判定必须同时看到 ≥2 个面板独有文案才算面板已开，候选精确匹配优先、并块时按面板
上下文就近消歧；已领文字只认独立短块（精确匹配），不吃长句里的子串。

成败核验：CodeArts 无本地领取日志（对比 MINIMAX/TRAE/Qoder），OCR 是唯一判据，
fail-closed：点击后「每日领取」消失或出现已领类文字才算成功。已领态浮层
（2026-12-10 #750 取证实锤）=「每日签到领50积分」标签 +「今日已领」、无按钮，
等待阶段直接按今日已领幂等通过（不等满超时落 fallback）；浮层没弹出且面板
「待领取」副标题消失 → 也视为今日已领（幂等重跑无害）。注意面板副标题实为
「您的权益待领取 >」，泛指整个权益区（含学生认证等），每日签到领完它仍在——
已领判定必须认浮层本身，不能指望副标题消失。
"""

from __future__ import annotations

import logging
import math
import time
from typing import List, Optional, Sequence, Tuple

from ..settings.paths import TEMPLATES_DIR
from .ocr_poll import claim_budget, wait_for_ocr
from .ocr_text import normalize_ocr_text as _norm_text
from .window_ops import (
    click_window_local as _click,
    ensure_visible as _ensure_visible,
    ocr_window as _ocr,
    to_local as _to_local,
    window_rect as _window_rect,
)


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

LOGGER = logging.getLogger("GameAutomation")

AVATAR_TEMPLATE = str(TEMPLATES_DIR / "codearts-个人图标.png")

# 面板行与浮层按钮的 OCR 关键词。「每日签到领100积分」是浮层标签行，与按钮
# 分开两个文字块；若 OCR 把两者并成一块，claim_click_point 会按右对齐兜底。
BENEFIT_ROW_TEXT = "活动福利"
CLAIM_BUTTON_TEXT = "每日领取"
# 浮层"已领态"文字候选（2026-12-10 #750 取证实锤：已领态浮层 =「每日签到领
# 50积分」标签 +「今日已领」，无「每日领取」按钮）
CLAIMED_TEXTS = ("已领取", "今日已领", "已签到", "明日再来")
# 浮层标签行前缀（积分面额会变：100→50，前缀「每日签到领」稳定）。等待阶段用
# 标签锚点+已领文字双证据认已领态浮层——单看已领文字会被面板/会话列表里的
# 同名文字误伤（浮层没弹时不能拿别处的「已签到」当已领）。
POPUP_LABEL_TEXT = "每日签到领"
# 面板独有文案（下拉面板打开时与「活动福利」同帧出现，主界面/会话列表/聊天区没有
# 这一组组合）。面板是否已开必须 ≥2 个不同标记在场，不能单凭「活动福利」一个词
# ——会话标题里就有它（2026-12-14 #812/#818 实锤）。
PANEL_CONTEXT_TEXTS = (
    "码道控制台", "已用积分", "退出登录", "变更权益", "增购积分",
    "产品路标", "帮助文档", "心愿墙", "反馈建议", "检查更新",
)
PANEL_CONTEXT_MIN_HITS = 2
# 面板「活动福利」行的副标题。2026-12-10 实锤它泛指整个权益区（含学生认证等），
# 每日签到领完仍在（#750 误报根因之一）——只在"浮层没弹"时作 fail-closed 兜底
# 判据，不再当"未领"的充分证据。
PENDING_SUBTITLE = "待领取"

# 从「活动福利」中心到浮层内的水平进层距离。实测（1920 截图）：活动福利文字
# 中心 x≈1578，浮层右缘 x≈1537（=面板左缘，共享边），左移 100px 落在浮层内
# 约 60px 处；偏移的是相对距离，窗口挪到哪都成立。
JUNCTION_ENTRY_DX = -100
# OCR 把「每日签到领100积分 ●」和「每日领取」并成一块时，按钮在该块内**右对齐**
# （按钮右缘≈文字块右缘），按钮宽约 72px，取右缘内缩 36px ≈ 按钮中心。
MERGED_BUTTON_INSET = 36

AVATAR_REGION_X0_FRAC = 0.75   # 头像搜索区：窗口顶部右侧条带（设置面板「账号」行
AVATAR_REGION_H_FRAC = 0.055   # 里有同款人形图标，全窗匹配 0.997 误命中，必须锁条带）
PANEL_WAIT_SEC = 8.0           # 点头像后等面板
POPUP_WAIT_SEC = 10.0          # 悬停后等签到浮层
VERIFY_POLL_SEC = 12.0         # 点击后核验轮询时长


def find_block(results: Sequence[dict], keyword: str) -> Optional[dict]:
    """在 OCR 结果里找第一个包含 keyword 的文字块（归一化后子串匹配）。"""
    kw = _norm_text(keyword)
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text and kw in text:
            return item
    return None


def _block_center(block: dict) -> Optional[Tuple[float, float]]:
    center = (block or {}).get("center")
    try:
        if center and len(center) >= 2:
            return float(center[0]), float(center[1])
    except (TypeError, ValueError):
        pass
    return None


def _block_line_height(block: dict, default: float = 24.0) -> float:
    box = (block or {}).get("box")
    try:
        if box and len(box) >= 4:
            height = abs(float(box[3]) - float(box[1]))
            if 4.0 <= height <= 200.0:
                return height
    except (TypeError, ValueError):
        pass
    return default


def panel_context_blocks(results: Sequence[dict]) -> List[dict]:
    """面板独有文案块：不同标记凑够 PANEL_CONTEXT_MIN_HITS 个才返回（否则空）。"""
    hits: List[dict] = []
    markers = set()
    for item in results or []:
        norm = _norm_text((item or {}).get("text"))
        matched = [m for m in PANEL_CONTEXT_TEXTS if m in norm]
        if matched:
            markers.update(matched)
            hits.append(item)
    return hits if len(markers) >= PANEL_CONTEXT_MIN_HITS else []


def find_benefit_row(results: Sequence[dict]) -> Optional[dict]:
    """定位下拉面板的「活动福利」行（纯函数，同名词防护）。

    2026-12-14 #812/#818：会话列表标题「活动福利OCR误判今日已领」排在全帧
    OCR 前面，旧 find_block 把它当面板行 → 面板没开却跳过点头像去悬停侧栏，
    签到浮层永远弹不出来。现在：
      1) 必须 ≥2 个面板独有文案在场（面板真的开着）才认任何「活动福利」；
      2) 精确等于「活动福利」的独立短块优先，多个候选按到面板上下文块的
         距离就近消歧（侧栏同名标题离面板列很远）；
      3) 没有精确块时（OCR 把行与副标题并块），只认落在面板上下文列附近的
         候选，侧栏/聊天区同名长句一律不认。
    """
    ctx_blocks = panel_context_blocks(results)
    if not ctx_blocks:
        return None
    candidates = [
        item for item in results or []
        if BENEFIT_ROW_TEXT in _norm_text((item or {}).get("text"))
    ]
    if not candidates:
        return None

    def dist_to_ctx(block: dict) -> float:
        bc = _block_center(block)
        if bc is None:
            return float("inf")
        best = float("inf")
        for ctx in ctx_blocks:
            cc = _block_center(ctx)
            if cc is None:
                continue
            best = min(best, math.hypot(bc[0] - cc[0], bc[1] - cc[1]))
        return best

    exact = [c for c in candidates if _norm_text(c.get("text")) == BENEFIT_ROW_TEXT]
    pool = exact or candidates
    chosen = min(pool, key=dist_to_ctx)
    if not exact:
        line_h = max(_block_line_height(chosen), _block_line_height(ctx_blocks[0]))
        if dist_to_ctx(chosen) > 8.0 * line_h:
            return None
    return chosen


def find_claim_button(results: Sequence[dict]) -> Optional[dict]:
    """浮层「每日领取」按钮块（纯函数，同名词防护）。

    精确等于「每日领取」的独立块优先；OCR 把标签「每日签到领100积分」和
    按钮并成一块时，块内必须含浮层标签前缀「每日签到领」才认。会话标题/
    聊天长句里顺带出现的「每日领取」子串不算按钮。
    """
    candidates = []
    for item in results or []:
        norm = _norm_text((item or {}).get("text"))
        if CLAIM_BUTTON_TEXT not in norm:
            continue
        if norm == CLAIM_BUTTON_TEXT or POPUP_LABEL_TEXT in norm:
            candidates.append(item)
    if not candidates:
        return None
    exact = [c for c in candidates if _norm_text(c.get("text")) == CLAIM_BUTTON_TEXT]
    return (exact or candidates)[0]


def _claimed_text_present(results: Sequence[dict]) -> bool:
    """已领态文字只认独立短块（精确匹配），长句里的「今日已领」子串不算。"""
    for item in results or []:
        if _norm_text((item or {}).get("text")) in CLAIMED_TEXTS:
            return True
    return False


def claim_click_point(block: dict) -> Optional[Tuple[int, int]]:
    """「每日领取」点击点（纯函数）：精确块取中心；与标签并块时按钮右对齐。

    坐标系坑：OCR 结果的 box 是截图局部坐标、center 是屏幕绝对坐标（差一个
    区域原点，而结果里不带原点）——所以并块兜底不能用 box 绝对值，改算
    「按钮点击位相对块中心的偏移」再叠加到 center 上，与原点无关：
        点击位 x = 块右缘 - MERGED_BUTTON_INSET（按钮右对齐，右缘≈块右缘）
        相对偏移 = (x2 - inset) - (x1 + x2) / 2
    对恰好只含「每日领取」的块，inset≈半宽，偏移≈0，公式退化为取中心。
    """
    center = (block or {}).get("center")
    if not center or len(center) < 2:
        return None
    cx, cy = int(center[0]), int(center[1])
    text = str((block or {}).get("text") or "").strip()
    box = (block or {}).get("box")
    # 并块判定：块文本明显比按钮四个字长（标签「每日签到领100积分」被并进来）
    if len(text) > len(CLAIM_BUTTON_TEXT) + 2 and box and len(box) >= 4:
        x1, x2 = int(min(box[0], box[2])), int(max(box[0], box[2]))
        width = x2 - x1
        if width > 3 * MERGED_BUTTON_INSET:
            cx = int(cx + (x2 - MERGED_BUTTON_INSET) - (x1 + x2) / 2)
    return cx, cy


def popup_state(results: Sequence[dict]) -> str:
    """浮层状态判定（纯函数）：claimable / claimed / absent。

    - 有「每日领取」按钮块 → claimable（可点）；
    - 无按钮但出现独立已领短块 → claimed；
    - 两者都无 → absent（浮层不在/未弹出，由调用方结合面板副标题裁决）。
    """
    if find_claim_button(results):
        return "claimable"
    if _claimed_text_present(results):
        return "claimed"
    return "absent"


def pending_subtitle_visible(results: Sequence[dict]) -> bool:
    """面板「活动福利」行的「待领取」副标题是否还在（有权益没领的标志）。"""
    return find_block(results, PENDING_SUBTITLE) is not None


def popup_wait_judge(results: Sequence[dict]) -> Optional[Tuple]:
    """等待签到浮层阶段的判定（纯函数）。

    - 有「每日领取」→ (点击点, 块)：可领态，调用方走轨迹点击；
    - 浮层标签锚点 + 已领文字同时在场 → ("claimed", None)：已领态浮层
      （2026-12-10 #750：同日重跑时浮层显示「每日签到领50积分 + 今日已领」，
      无按钮）——直接幂等通过。否则会等满 POPUP_WAIT_SEC 落到 fallback，
      被常驻的「您的权益待领取」副标题误判成悬停失效（#750 实锤）；
    - 其余（含只有已领文字、无浮层标签的面板/会话列表干扰形态）→ None。
    """
    blk = find_claim_button(results)
    if blk:
        pt = claim_click_point(blk)
        if pt:
            return pt, blk
    if find_block(results, POPUP_LABEL_TEXT) and popup_state(results) == "claimed":
        return "claimed", None
    return None


def verify_verdict(results: Sequence[dict]) -> Optional[str]:
    """点击「每日领取」后的核验裁决（纯函数）：claimed / closed / None。

    - claimed：浮层标签「每日签到领」+ 独立已领短块同时在场（只看已领文字会被
      会话标题「活动福利OCR误判今日已领」误伤成假成功）；
    - closed：无按钮、无浮层标签（浮层真的收起）；
    - 其余（OCR 全空/标签仍在但按钮漏读）→ None，继续轮询等待。
    """
    if not results:
        return None
    state = popup_state(results)
    has_label = find_block(results, POPUP_LABEL_TEXT) is not None
    if state == "claimed" and has_label:
        return "claimed"
    if state == "absent" and not has_label:
        return "closed"
    return None


# ── 真机交互层（pytest 全部打桩，绝不真动鼠标）────────────────────────
# 窗口矩形 / 点击 / OCR / 前台化统一走 window_ops（别名导入，保持模块级打桩点）。


def _hover(hwnd: int, lx: int, ly: int, duration: float = 0.25) -> None:
    from .foreground_flow_runner import _hover_window_local
    _hover_window_local(hwnd, int(lx), int(ly), duration=duration)


def _locate_avatar(logger: logging.Logger, hwnd: int, scales, confidences) -> Optional[Tuple[int, int]]:
    """顶部右侧条带内找个人图标（屏幕绝对坐标）。找不到返回 None。"""
    import os

    from .foreground_flow_runner import _locate_template_on_screen

    if not os.path.isfile(AVATAR_TEMPLATE):
        LOGGER.error("[CodeArts] 个人图标模板不存在: %s", AVATAR_TEMPLATE)
        return None
    rect = _window_rect(hwnd)
    if not rect:
        return None
    left, top, w, h = rect
    x0 = left + int(w * AVATAR_REGION_X0_FRAC)
    region = (x0, top, max(1, left + w - x0), max(1, int(h * AVATAR_REGION_H_FRAC)))
    return _locate_template_on_screen(
        AVATAR_TEMPLATE, region, scales, confidences
    )


def _wait_for(
    logger: logging.Logger,
    hwnd: int,
    judge,
    timeout_sec: float,
    interval: float,
    stop_check=None,
):
    """轮询 OCR 直到 judge(results) 返回非 None；超时返回 None。

    judge: OCR 结果列表 -> 任意裁决值（None=继续等）。实现统一在
    ocr_poll.wait_for_ocr（含任务心跳/停止检查），传 `ocr=_ocr` 保持打桩点。
    """
    return wait_for_ocr(logger, hwnd, judge, timeout_sec, interval, stop_check, ocr=_ocr)


def claim_daily(
    logger: logging.Logger,
    hwnd: int,
    scales=None,
    confidences=None,
    timeout_sec: int = 90,
    stop_check=None,
) -> Tuple[bool, str]:
    """点头像 → 悬停活动福利 → 连接处轨迹进浮层 → 点每日领取 → OCR 核验。

    契约：成功 (True, 说明)；失败 (False, 原因)。重试幂等——面板已开时不再
    点头像（再点一次会把面板收起，重试反而必败）。所有等待尊重 stop_check，
    且共享 timeout_sec 总预算（分相等待时长按剩余预算封顶，防 OCR 变慢时
    三段等待叠加超时穿透上层步骤超时）。
    """
    logger = logger or LOGGER
    scales = scales or [1.0, 1.25, 0.8]
    confidences = confidences or [0.92, 0.9]
    rect = _window_rect(hwnd)
    if not rect:
        return False, "未找到 CodeArts Agent 窗口"
    _deadline, budgeted, stopped = claim_budget(timeout_sec, stop_check)

    visible, reason = _ensure_visible(hwnd)
    if not visible:
        return False, reason

    # 面板可能已开（上一轮重试/用户手动）：先 OCR 一次，别急着点头像
    # （面板开着再点头像会把它收起，重试反而必败）。
    results = _ocr(logger, hwnd)
    benefit = find_benefit_row(results)
    avatar = None
    if benefit is None:
        avatar = _locate_avatar(logger, hwnd, scales, confidences)
        if not avatar:
            return False, "右上角未找到个人图标（模板不命中或窗口被遮挡）"
        ax_l, ay_l = _to_local(rect, avatar)
        _click(hwnd, ax_l, ay_l)
        logger.info("[CodeArts] 已点击右上角个人图标 @ (%d, %d)", avatar[0], avatar[1])

        def panel_judge(ocr_results):
            blk = find_benefit_row(ocr_results)
            return (blk.get("center"), blk.get("text")) if blk else None

        found = _wait_for(logger, hwnd, panel_judge, budgeted(PANEL_WAIT_SEC), 1.0, stop_check)
        if not found:
            return False, "点击个人图标后面板未出现（未找到「活动福利」行）"
        center, _text = found
        benefit = {"center": center, "text": _text}
    else:
        logger.info("[CodeArts] 面板已开（重试/手动场景），跳过点头像")
        avatar = _locate_avatar(logger, hwnd, scales, confidences)

    # ── 悬停路径 ①：头像锚点 → 正下方竖直进面板 → 面板内移到「活动福利」行 ──
    # 面板是头像的下拉层：从面板外直接斜穿可能路过面板上沿以外的标题条把面板
    # 晃没；先回到锚点（悬停锚点不关面板），再正下方进面板、面板内部移动。
    # 重试/手动场景头像定位不到时，退化为直接移到目标行（可能触发一次面板
    # 收起，由外层 retry_step 下一轮重新点头像恢复）。
    bx_l, by_l = _to_local(rect, benefit["center"])
    if avatar:
        ax_l, ay_l = _to_local(rect, avatar)
        _hover(hwnd, ax_l, ay_l, duration=0.2)
        _hover(hwnd, ax_l, ay_l + 60, duration=0.15)
    _hover(hwnd, bx_l, by_l, duration=0.3)
    logger.info("[CodeArts] 已悬停「%s」 @ (%d, %d)（不点击）", BENEFIT_ROW_TEXT, bx_l, by_l)

    # ── 等签到浮层 ──
    # 判定在纯函数 popup_wait_judge（可领→点击点 / 已领态→claimed 哨兵 /
    # 未弹出→None），pytest 覆盖纯函数，真机只走这层薄包装。
    if stopped():
        return False, "用户请求停止"
    found = _wait_for(logger, hwnd, popup_wait_judge, budgeted(POPUP_WAIT_SEC), 1.0, stop_check)
    if stopped():
        return False, "用户请求停止"
    if not found:
        # 2026-12-13 强制 fail-closed：浮层没弹出来（悬停失效/UI 改版/OCR 异常）
        # 绝不能拿「面板没看到待领取」假定成「今日已领」（当天 12:44 实锤假成功）。
        # 已领态悬停仍会弹出「每日签到领… + 今日已领」浮层，拿不到浮层一律失败。
        results = _ocr(logger, hwnd)
        if pending_subtitle_visible(results):
            return False, "悬停「活动福利」后签到浮层未弹出（面板仍显示待领取）"
        return False, "悬停「活动福利」后未弹出签到浮层，无法确认是否已领取"

    point, blk = found
    if point == "claimed":
        return True, "签到浮层显示已领态文字（视为今日已领，幂等通过）"
    # ── 悬停路径 ②：从「活动福利」水平左移穿过两四边形连接边进浮层 ──
    _hover(hwnd, bx_l + JUNCTION_ENTRY_DX, by_l, duration=0.25)
    if not _sleep(0.4, stop_check):
        return False, '用户请求停止'
    # ── 悬停路径 ③：浮层内移到「每日领取」再点击（全程不出浮层） ──
    results = _ocr(logger, hwnd)
    blk2 = find_claim_button(results) or blk
    pt2 = claim_click_point(blk2) or point
    cx_l, cy_l = _to_local(rect, pt2)
    _hover(hwnd, cx_l, cy_l, duration=0.25)
    if not _sleep(0.2, stop_check):
        return False, '用户请求停止'
    _click(hwnd, cx_l, cy_l)
    logger.info("[CodeArts] 已点击「%s」 @ (%d, %d) [块: %s]",
                CLAIM_BUTTON_TEXT, pt2[0], pt2[1], str(blk2.get("text"))[:40])

    # ── 核验（强制 fail-closed）：必须看到明确已领文字，否则失败 ──
    # 2026-12-13：旧口径把 state == "absent" 直接当「浮层收起=成功」，若 OCR
    # 漏读按钮字样或悬停浮层意外滑脱收起，就会假成功。现在要求：
    # 1) 浮层标签 + 独立已领短块同时出现才算成功（verify_verdict，滤掉会话
    #    标题「活动福利OCR误判今日已领」里的「今日已领」子串）；
    # 2) 若浮层确实收起（无按钮无标签），重新悬停「活动福利」复核一次，
    #    只有复核浮层显示已领态才算成功；仍可领或仍无证据一律判失败。
    verdict = _wait_for(logger, hwnd, verify_verdict, budgeted(VERIFY_POLL_SEC), 1.5, stop_check)
    if stopped():
        return False, "用户请求停止"
    if verdict == "claimed":
        msg = "浮层出现已领态文字"
        logger.info("[CodeArts] 领取核验通过: %s", msg)
        return True, msg
    if verdict == "closed":
        logger.info("[CodeArts] 点击后浮层收起，重新悬停「%s」复核已领态", BENEFIT_ROW_TEXT)
        if avatar:
            ax_l, ay_l = _to_local(rect, avatar)
            _hover(hwnd, ax_l, ay_l, duration=0.2)
            _hover(hwnd, ax_l, ay_l + 60, duration=0.15)
        _hover(hwnd, bx_l, by_l, duration=0.3)
        recheck = _wait_for(logger, hwnd, popup_wait_judge, budgeted(min(POPUP_WAIT_SEC, 6.0)), 1.0, stop_check)
        if stopped():
            return False, "用户请求停止"
        if recheck and recheck[0] == "claimed":
            msg = "点击后浮层收起，重悬停复核显示已领态"
            logger.info("[CodeArts] 领取核验通过: %s", msg)
            return True, msg
        if recheck:
            return False, "点击每日领取后浮层曾收起，但重悬停复核仍显示「每日领取」（未生效）"
        return False, "点击每日领取后浮层收起，重悬停未能确认已领态"
    return False, "点击每日领取后浮层状态未变化（按钮仍在、无已领文字）"
