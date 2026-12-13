"""AStudio 每日福利领取（2026-11-17 接入薅羊毛集合）。

页面模型（实机截图实锤，1358×843 窗口）：AStudio（AI 工作台，Electron）启动后
主界面 = 左侧栏（新建任务/搜索/插件/任务）+ 中央大 logo「AStudio 工作再多变
工具不用变」+ 输入框占位「把任务交给我」；**左下角**悬浮福利卡片：
  「限时每日福利」标题 + 「今日可领100积分」副标题 + 黑底白字 [领取] 按钮
  （按钮在卡片内右对齐，宽约 50px）+ 右上 × 关闭。
卡片钉在窗口左下角（与窗口大小/是否最大化无关，只随左下角走），所以区域
判定全部用**窗口相对比例**（x ≤ 0.40w、y ≥ 0.55h），OCR 只负责认字。

需求定案口径：「启动后直接领」——不做任何入口导航，主界面出来就点卡片按钮。
（对比 QODER/CODEARTS 需要点头像/悬停轨迹，这里是唯一零导航的羊毛流程。）

成败核验：AStudio 无本地领取日志可核验（对比 MINIMAX/TRAE/Qoder），OCR 是
唯一判据，fail-closed 三态（popup_state）：
  - claimable：左下区域有可点的「领取」块；
  - claimed：出现已领类文字（已领/明日再来/已签到——「已领取/今日已领」都含
    「已领」子串，一个词覆盖）；
  - absent：卡片不在。**已领态卡片长什么样没有截图**，候选词首跑取证校准。

幂等口径（2026-12-13 由 fail-open 改为 fail-closed）：卡片等 POPUP_WAIT_SEC
仍没有可点按钮时**不再一律当已领**——只要这一帧还能看到卡片锚点词
（限时每日福利/今日可领），说明卡片就在屏幕上，只是「领取」两个字没被
认出来（12-12 18:22:30、12-13 12:44:44 等帧实锤 OCR 把它读成 `灾取`
conf 0.64，同帧 `今日可领100积分` 是 1.00），必须判失败，交上层
record_failure 落原始帧并触发重跑；只有连锚点词也看不到（卡片收起/今日
无福利）才按「今日已领」放行。改这一刀前 26 天里 16 天走的是旧出口，
其中绝大多数是假成功（见 docs/changelog/2026-12.md 12-13 条）。

风险与未实机验证项（首跑按 ocr_debug_snapshot / flow_failures 取证校准）：
  - 点击后卡片行为未知：消失 / 文字变已领 / 弹积分 toast，三态核验都能接住；
  - 「领取」按钮可能与「今日可领100积分」被 OCR 并块 → claim_click_point
    按按钮在卡片内**右对齐**做右缘内缩换算（同 CODEARTS 并块兜底思路）；
  - OCR 坐标系坑与 CODEARTS 相同：box 是截图局部坐标、center 是屏幕绝对
    坐标（差区域原点），并块换算必须用相对块中心的偏移。
"""

from __future__ import annotations

import logging
import time
from typing import List, Optional, Sequence, Tuple

from .window_ops import (
    click_window_local as _click,
    ensure_visible as _ensure_visible,
    ocr_window as _ocr,
    to_local as _to_local,
    window_rect as _window_rect,
)

LOGGER = logging.getLogger("GameAutomation")

# 卡片锚点词：确认左下角那块是福利卡片（而不是别的「领取」文字）。
# 「限时每日福利」是标题全串；「每日福利」「今日可领」是 OCR 漏字/并块时的容忍候选。
CARD_ANCHOR_TEXTS = ("限时每日福利", "每日福利", "今日可领")
CLAIM_BUTTON_TEXT = "领取"
# 点击后的"已领态"文字候选（未实锤，首跑取证校准）。「已领」覆盖 已领取/
# 今日已领/已领 N 天 等变体；「可领」不匹配（今日可领100积分 是未领态副标题）。
CLAIMED_TEXTS = ("已领", "明日再来", "已签到")

# 卡片搜索区：窗口左下角（x ≤ 0.40w、y ≥ 0.55h）。实测 1358×843 卡片在
# x 0.015-0.184、y 0.83-0.94；放大到最大化窗口（1920×1080）时卡片像素尺寸
# 不变、仍钉左下角，比例区间只会更宽松，不会漏。
CARD_REGION_X_MAX_FRAC = 0.40
CARD_REGION_Y_MIN_FRAC = 0.55

# OCR 把「今日可领100积分」和「领取」并成一块时，按钮在该块内**右对齐**
# （按钮右缘≈卡片内容右缘），按钮宽约 50px，取右缘内缩 28px ≈ 按钮中心。
MERGED_BUTTON_INSET = 28

POPUP_WAIT_SEC = 30.0     # 主界面出来后等福利卡片（Electron 首帧渲染可能滞后）
VERIFY_POLL_SEC = 20.0    # 点击后核验轮询时长


def _norm_text(text) -> str:
    """OCR 子串匹配前的归一化：去全部空白（onnxocr 会把英文标签稳定拆字，
    2026-11-08 XM 实锤）+ 去截断省略号 + 小写。"""
    return "".join(str(text or "").split()).replace("…", "").lower()


def card_region_blocks(results: Sequence[dict], rect) -> List[dict]:
    """过滤出窗口左下角福利卡片区域的 OCR 块（纯函数）。

    rect = (left, top, width, height)（_window_rect 屏幕坐标）；OCR 结果的
    center 是屏幕绝对坐标，换算成窗口相对比例后做区域闸。
    """
    if not rect:
        return []
    left, top, width, height = rect
    out: List[dict] = []
    for item in results or []:
        center = (item or {}).get("center")
        if not center or len(center) < 2:
            continue
        fx = (center[0] - left) / max(1, int(width))
        fy = (center[1] - top) / max(1, int(height))
        if fx <= CARD_REGION_X_MAX_FRAC and fy >= CARD_REGION_Y_MIN_FRAC:
            out.append(item)
    return out


def claim_button_block(results: Sequence[dict]) -> Optional[dict]:
    """在（已过区域闸的）OCR 块里选「领取」按钮块（纯函数）。

    优先级：
      1. 归一化后**恰为**「领取」的独立块——黑底白字按钮 OCR 几乎总是单独成块；
      2. 并块：含「领取」且长度明显超过按钮四个字符、且带卡片锚点词
        （「今日可领100积分领取」这类并块形态）——排除同区域其他含「领取」的
        长文本块误判。
    都不命中返回 None。
    """
    for item in results or []:
        if _norm_text((item or {}).get("text")) == CLAIM_BUTTON_TEXT:
            return item
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if (
            CLAIM_BUTTON_TEXT in text
            and len(text) > len(CLAIM_BUTTON_TEXT) + 2
            and any(marker in text for marker in CARD_ANCHOR_TEXTS)
        ):
            return item
    return None


def claim_click_point(block: dict) -> Optional[Tuple[int, int]]:
    """「领取」点击点（纯函数）：精确块取中心；并块按按钮右对齐内缩换算。

    坐标系坑（同 CODEARTS）：box 是截图局部坐标、center 是屏幕绝对坐标
    （差一个区域原点，结果里不带原点）——并块兜底不能直接用 box 绝对值，
    改算「按钮点击位相对块中心的偏移」再叠加到 center 上，与原点无关：
        点击位 x = 块右缘 - MERGED_BUTTON_INSET
        相对偏移 = (x2 - inset) - (x1 + x2) / 2
    """
    center = (block or {}).get("center")
    if not center or len(center) < 2:
        return None
    cx, cy = int(center[0]), int(center[1])
    text = _norm_text((block or {}).get("text"))
    box = (block or {}).get("box")
    if text != CLAIM_BUTTON_TEXT and box and len(box) >= 4:
        x1, x2 = int(min(box[0], box[2])), int(max(box[0], box[2]))
        if (x2 - x1) > 3 * MERGED_BUTTON_INSET:
            cx = int(cx + (x2 - MERGED_BUTTON_INSET) - (x1 + x2) / 2)
    return cx, cy


def popup_state(results: Sequence[dict]) -> str:
    """福利卡片状态判定（纯函数）：claimable / claimed / absent。

    - 已领类文字在场（已领/明日再来/已签到）→ claimed；
      注意先于 claimable 判：已领态「已领取」也含「领取」子串，顺序反了会把
      已领态当可点态再点一次。
    - 有可点的「领取」块 → claimable；
    - 两者皆无 → absent（卡片不在/未渲染，由调用方结合等待预算裁决幂等出口）。
    """
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text and any(keyword in text for keyword in CLAIMED_TEXTS):
            return "claimed"
    if claim_button_block(results) is not None:
        return "claimable"
    return "absent"


def has_card_anchor(results: Sequence[dict]) -> bool:
    """左下区域里是否能看到福利卡片锚点词（诊断用：区分「卡片在但按钮没认出」）。"""
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text and any(marker in text for marker in CARD_ANCHOR_TEXTS):
            return True
    return False


def timeout_verdict(blocks: Sequence[dict]) -> Tuple[bool, str]:
    """等满 POPUP_WAIT_SEC 仍没有可点按钮或已领态时的裁决（纯函数，强制 fail-closed）。

    2026-12-13 二次收紧：卡片锚点在时固然失败（「灾取/灭取」漏字）；卡片完全
    不见（未登录/页面没加载/OCR 故障/窗口空白）同样不能假定成「今日已领」，
    统一 fail-closed 判失败并交上层落截图取证，不再放任何无证据的假成功。
    """
    seen = "、".join(
        sorted({str((b or {}).get("text") or "").strip() for b in blocks or []} - {""})
    )
    if has_card_anchor(blocks):
        return False, (
            f"卡片在但 {int(POPUP_WAIT_SEC)}s 内没认出「领取」按钮"
            f"（卡片区 OCR: {seen[:80] or '空'}）"
        )
    return False, (
        f"左下角未找到「限时每日福利」卡片或已领态文字（等了 {int(POPUP_WAIT_SEC)}s，"
        f"卡片区 OCR: {seen[:80] or '空'}）"
    )


# ── 真机交互层（pytest 全部打桩，绝不真动鼠标）────────────────────────
# 窗口矩形 / 点击 / OCR / 前台化统一走 window_ops（别名导入，保持模块级打桩点）；
# 遮挡 30% 闸门与阈值说明见该模块。


def _wait_for(
    logger: logging.Logger,
    hwnd: int,
    rect,
    judge,
    timeout_sec: float,
    interval: float,
    stop_check=None,
):
    """轮询 OCR 直到 judge(results) 返回非 None；超时返回 None。

    judge 收到的是**未过滤**的全窗 OCR 结果（区域闸在 judge 内部用 rect 做，
    便于纯函数直接测）；每轮先打任务心跳（新增等待循环必须续命，06 分篇
    2026-11-05 起）并尊重 stop_check。
    """
    from .foreground_flow_runner import _heartbeat_beat

    end = time.time() + max(1.0, float(timeout_sec))
    last = None
    while time.time() < end:
        _heartbeat_beat()
        if stop_check and stop_check():
            return None
        results = _ocr(logger, hwnd)
        last = judge(results)
        if last is not None:
            return last
        time.sleep(interval)
    return None


def claim_daily(
    logger: logging.Logger,
    hwnd: int,
    scales=None,
    confidences=None,
    timeout_sec: int = 90,
    stop_check=None,
) -> Tuple[bool, str]:
    """等左下角福利卡片 → 点「领取」→ OCR 三态核验。

    契约：成功 (True, 说明)；失败 (False, 原因)。全程尊重 stop_check，且共享
    timeout_sec 总预算（分相等待按剩余预算封顶，防 OCR 变慢时两段等待叠加
    穿透上层步骤超时）。幂等：卡片显示已领态 / 等不到卡片都按今日已领通过。
    scales/confidences 仅保留签名兼容（全 OCR 零模板，用不到）。
    """
    logger = logger or LOGGER
    del scales, confidences
    rect = _window_rect(hwnd)
    if not rect:
        return False, "未找到 AStudio 窗口"
    deadline = time.time() + max(30, int(timeout_sec))

    def budgeted(sec: float) -> float:
        """分相等待按剩余总预算封顶（最少 1s，让 judge 至少跑一轮再判超时）。"""
        return max(1.0, min(sec, deadline - time.time()))

    def stopped() -> bool:
        return bool(stop_check and stop_check())

    visible, reason = _ensure_visible(hwnd)
    if not visible:
        return False, reason

    def card_judge(ocr_results):
        blocks = card_region_blocks(ocr_results, rect)
        state = popup_state(blocks)
        if state == "claimed":
            return ("claimed", None)
        if state == "claimable":
            return ("claimable", claim_button_block(blocks))
        return None

    # ── Phase 1：等卡片出现（已领态直接幂等出口）──
    found = _wait_for(logger, hwnd, rect, card_judge, budgeted(POPUP_WAIT_SEC), 1.0, stop_check)
    if stopped():
        return False, "用户请求停止"
    if not found:
        # 卡片等不到：先看这一帧还有没有卡片锚点词（fail-closed，12-13 改）。
        # 锚点还在 = 卡片就在屏幕上、只是按钮没认出来 → 判失败，让上层
        # record_failure 落原始帧并触发重跑；锚点也没有才按已领放过。
        ok, reason = timeout_verdict(card_region_blocks(_ocr(logger, hwnd), rect))
        if ok:
            logger.warning("[AStudio] %s", reason)
        else:
            logger.error("[AStudio] %s", reason)
        return ok, reason
    state, btn = found
    if state == "claimed":
        logger.info("[AStudio] 福利卡片已显示已领态文字，今日已领（幂等通过）")
        return True, "卡片显示已领态文字（视为今日已领）"

    # ── Phase 2：点击「领取」──
    point = claim_click_point(btn)
    if not point:
        return False, "「领取」块缺少 center 坐标，无法换算点击点"
    lx, ly = _to_local(rect, point)
    _click(hwnd, lx, ly)
    logger.info("[AStudio] 已点击「%s」 @ (%d, %d) [块: %s]",
                CLAIM_BUTTON_TEXT, point[0], point[1], str(btn.get("text"))[:40])

    # ── Phase 3：核验（强制 fail-closed）：已领文字 或 连续多帧确认卡片完全收起 ──
    # 2026-12-13：旧实现只看 state == "absent"，当卡片还在（has_card_anchor=True）
    # 但 OCR 把「领取」读偏成「灾取」时，会误判成「卡片收起」而假成功！
    # 现在：1) 卡片锚点还在时绝不判 closed；2) 无锚点且无已领文字时，要求窗内
    # 正常有界面文字且连续 2 帧确认卡片确实消失，防单帧 OCR 漏读假成功。
    closed_streak = {"n": 0}

    def verify_judge(ocr_results):
        if not ocr_results:
            closed_streak["n"] = 0
            return None
        blocks = card_region_blocks(ocr_results, rect)
        state = popup_state(blocks)
        if state == "claimed":
            return "claimed"
        if state == "absent" and not has_card_anchor(blocks) and len(ocr_results) >= 2:
            closed_streak["n"] += 1
            if closed_streak["n"] >= 2:
                return "closed"
            return None
        closed_streak["n"] = 0
        return None

    verdict = _wait_for(logger, hwnd, rect, verify_judge, budgeted(VERIFY_POLL_SEC), 1.5, stop_check)
    if stopped():
        return False, "用户请求停止"
    if verdict == "claimed":
        msg = "卡片出现已领态文字"
    elif verdict == "closed":
        msg = "点击后「限时每日福利」卡片已连续两帧确认收起"
    else:
        anchor_seen = has_card_anchor(card_region_blocks(_ocr(logger, hwnd), rect))
        extra = "" if anchor_seen else "（且未见卡片锚点词，可能点到别处或卡片未确认收起）"
        return False, f"点击领取后卡片状态未确认成功（未见已领态且卡片未稳定收起）{extra}"
    logger.info("[AStudio] 领取核验通过: %s", msg)
    return True, msg
