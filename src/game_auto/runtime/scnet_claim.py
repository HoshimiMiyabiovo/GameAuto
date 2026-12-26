"""SCNet 计算服务 每日免费 Tokens 领取（2026-12-25 接入薅羊毛集合）。

客户端事实（2026-12-25 实机 + `app.asar` 取证）：
  - 应用：SCNet 计算服务（Electron，`<ProgramFiles>\\scnet\\scnet-client\\计算服务.exe`），
    进程名 `计算服务.exe`，主窗口标题 `计算服务`（类名 `Chrome_WidgetWin_1`）。
  - 接入当天客户端由 v4.2.2 自动更新至 v4.4.1，**两代活动入口差异很大**：
    * **v4.4.1（现行）**：取消了右上角「活动福利」下拉，改为**左侧窄栏底部铃铛**
      （`通知与动态`，位于左下角圆形头像正上方）+ **左侧栏事件卡片停靠区**
      （`活动福利` / `每日免费领` / `立即领取`）。打开收件箱后切「动态」→「活动」
      即可见每日免费领条目；领取后toast「领取成功」，条目徽章变「今日已领取」并提示
      「明日 00:00」。
    * **v4.2.2（历史参考）**：右上角「活动福利 / N项活动」胶囊按钮 → 下拉面板 →
      「每日免费领 3000 万 Tokens」右侧黑底 [立即领取]。
  - **防误判铁律（双活动并存）**：v4.2.2 实机截图同时存在两项活动：
    ①「每日免费领 3000 万 Tokens」（未领，按钮「立即领取」）；
    ②「超算互联网11.11 年终钜惠」（长期态「已领取」）。
    若整帧搜裸「已领取」，会在 ① 未领时被 ② 误判幂等成功！
    因此：**「立即领取」优先于「已领取」判**；裸「已领取」仅在存在每日上下文词
    （`每日免费领`/`3000万`/`Tokens`/`明日00:00`）且同行/同面板无「立即领取」时生效；
    v4.4.1 的「今日已领取」与领取后 toast「领取成功」可直接判已领。

权限与关闭口径：
  - 2026-12-25 实测客户端以管理员运行（普通进程 OpenProcessToken ERROR_ACCESS_DENIED），
    本程序必须同样提权运行，否则 UIPI 静默吞点击（`run_flow` 预检会拦并给出提示）。
  - 默认 `reuse_existing_window=true`、`close_process_on_finish/fail=false`：用户日常
    用它管理项目，集合收尾按进程名批量清理会误杀会话。
"""

from __future__ import annotations

import logging
import os
from typing import List, Optional, Sequence, Tuple

from ..settings.paths import TEMPLATES_DIR
from .ocr_poll import claim_budget, wait_for_ocr
from .ocr_text import normalize_ocr_text as _norm_text
from .window_ops import (
    click_window_local as _click,
    ensure_visible as _ensure_visible,
    item_in_region as _in_region,
    ocr_window as _ocr,
    to_local as _to_local,
    window_rect as _window_rect,
)


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（保留模块级别名便于测试打桩）。"""
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


LOGGER = logging.getLogger("GameAutomation")

# v4.4.1 左侧窄栏底部铃铛模板（23×25，1936×1048 实机裁剪；左下条带误命中天花板 0.2717）
BELL_TEMPLATE = str(TEMPLATES_DIR / "scnet-通知铃铛.png")
BELL_SCALES = (1.0, 1.25, 0.8)
BELL_CONFIDENCES = (0.85, 0.78)
# 左下角铃铛搜索条带（避免匹配顶部主页图标；全窗误命中 0.6097，条带内 0.2717）
BELL_REGION_X_MAX_FRAC = 0.08
BELL_REGION_Y_MIN_FRAC = 0.70
# 当铃铛带未读徽标导致模板失配时，按固定窄栏布局兜底（1936×1048 实测 x=34, h-80）
BELL_FALLBACK_X = 34
BELL_FALLBACK_FROM_BOTTOM = 80

# ── 文案锚点（来自实机截图与 v4.4.1 app.asar 语言包）────────────────────
CLAIM_BUTTON_TEXT = "立即领取"
WELFARE_TRIGGER_TEXT = "活动福利"
INBOX_ANCHOR_TEXTS = ("通知与动态", "活动福利", "全部动态", "动态筛选")
UPDATES_TAB_TEXT = "动态"
ACTIVITY_FILTER_TEXT = "活动"

# 每日免费领上下文词：用于把「每日活动」与同面板其它已领取活动区分开
DAILY_CONTEXT_TEXTS = (
    "每日免费领",
    "每日免费",
    "3000万",
    "Tokens",
    "明日00:00",
    "明日00",
)
# 无歧义的「今日已领」证据（v4.4.1 每日卡片徽章 / 领取成功 toast）
STRICT_CLAIMED_TEXTS = ("今日已领取", "领取成功")
# 泛化「已领取」：仅在有每日上下文词且同帧无「立即领取」时采信
GENERIC_CLAIMED_TEXT = "已领取"
PENDING_TEXTS = ("正在领取", "正在查询", "领取结果待确认")
FAILED_TEXTS = ("领取失败", "活动请求失败", "数据不完整")

PANEL_WAIT_SEC = 10.0     # 点开铃铛/活动福利后等面板渲染
CARD_WAIT_SEC = 20.0      # 主界面/面板内等目标状态
VERIFY_POLL_SEC = 25.0    # 点击「立即领取」后等成功证据
RETRY_CLICK_WAIT_SEC = 2.0
# 同行/同卡距离闸：判定裸「已领取」是否属于每日活动条目
DAILY_MATCH_MAX_DX_FRAC = 0.45
DAILY_MATCH_MAX_DY_FRAC = 0.16


def _block_center(item: dict) -> Optional[Tuple[int, int]]:
    center = (item or {}).get("center")
    if not center or len(center) < 2:
        return None
    return int(center[0]), int(center[1])


def _daily_context_blocks(results: Sequence[dict]) -> List[dict]:
    """返回含每日免费领上下文词的 OCR 块。"""
    hits: List[dict] = []
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text and any(_norm_text(kw) in text for kw in DAILY_CONTEXT_TEXTS):
            hits.append(item)
    return hits


def _distance_score(a: dict, b: dict) -> float:
    ca = _block_center(a)
    cb = _block_center(b)
    if not ca or not cb:
        return float("inf")
    dx = ca[0] - cb[0]
    dy = ca[1] - cb[1]
    return dx * dx + dy * dy


def _near_any(block: dict, anchors: Sequence[dict], rect) -> bool:
    """判断 block 是否在任意锚点附近（同条目/同卡片容差）。"""
    if not anchors or not rect or len(rect) < 4:
        return False
    cb = _block_center(block)
    if not cb:
        return False
    _, _, w, h = rect
    max_dx = max(1, int(w)) * DAILY_MATCH_MAX_DX_FRAC
    max_dy = max(1, int(h)) * DAILY_MATCH_MAX_DY_FRAC
    for anchor in anchors:
        ca = _block_center(anchor)
        if not ca:
            continue
        if abs(cb[0] - ca[0]) <= max_dx and abs(cb[1] - ca[1]) <= max_dy:
            return True
    return False


def is_inbox_open(results: Sequence[dict]) -> bool:
    """判断收件箱/活动福利面板是否已展开（纯函数）。"""
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if not text:
            continue
        if any(_norm_text(k) in text for k in ("通知与动态", "全部动态", "动态筛选")):
            return True
    return False


def find_updates_tab(results: Sequence[dict], rect) -> Optional[dict]:
    """在收件箱顶部找「动态」页签（纯函数，避免误点聊天区同名文字）。"""
    if not is_inbox_open(results):
        return None
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text == UPDATES_TAB_TEXT and _in_region(item, rect, 0.0, 0.65, 0.0, 1.0):
            return item
    return None


def find_activity_filter(results: Sequence[dict], rect) -> Optional[dict]:
    """在收件箱「动态」页内找「活动」筛选胶囊（纯函数）。"""
    if not is_inbox_open(results):
        return None
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text == ACTIVITY_FILTER_TEXT and _in_region(item, rect, 0.0, 0.65, 0.0, 1.0):
            return item
    return None


def find_welfare_trigger(results: Sequence[dict], rect) -> Optional[dict]:
    """v4.2.2 兼容：定位右上角「活动福利」胶囊按钮（纯函数）。"""
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if WELFARE_TRIGGER_TEXT in text and _in_region(item, rect, 0.60, 1.0, 0.0, 0.16):
            return item
    return None


def find_claim_button(results: Sequence[dict], rect) -> Optional[dict]:
    """寻找「立即领取」按钮块（纯函数）。

    优先精确块；若有多个，选距离「每日免费领 / 3000万 / Tokens」最近的那个，
    避免同一面板有多个可领活动时点错。若当前页只有活动福利/通知面板上下文，
    也接受独立「立即领取」块（无上下文的孤立文字拒认，防聊天区误点）。
    """
    del rect
    daily_anchors = _daily_context_blocks(results)
    has_panel_context = bool(daily_anchors) or is_inbox_open(results) or any(
        WELFARE_TRIGGER_TEXT in _norm_text((it or {}).get("text")) for it in results or []
    )
    if not has_panel_context:
        return None

    exact: List[dict] = []
    merged: List[dict] = []
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if not text:
            continue
        if text == CLAIM_BUTTON_TEXT:
            exact.append(item)
        # 并块只接受短句（避免聊天正文引用「立即领取」误命中）
        elif (
            CLAIM_BUTTON_TEXT in text
            and len(text) <= 24
            and any(_norm_text(kw) in text for kw in DAILY_CONTEXT_TEXTS)
        ):
            merged.append(item)

    candidates = exact or merged
    if not candidates:
        return None
    if daily_anchors and len(candidates) > 1:
        candidates.sort(key=lambda b: min(_distance_score(b, a) for a in daily_anchors))
    return candidates[0]


def find_daily_claimed_marker(results: Sequence[dict], rect) -> Optional[dict]:
    """寻找每日活动的「已领」证据块（纯函数）。

    铁律：
    - 「今日已领取」与「领取成功」属无歧义证据，直接采信；
    - 裸「已领取」必须**位于每日上下文锚点附近**才采信（防 v4.2.2 同面板里
      另一条长期活动「超算互联网11.11 年终钜惠 · 已领取」误判成功）。
    """
    daily_anchors = _daily_context_blocks(results)
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if not text:
            continue
        if any(_norm_text(kw) in text for kw in STRICT_CLAIMED_TEXTS):
            return item
    if daily_anchors:
        for item in results or []:
            text = _norm_text((item or {}).get("text"))
            if not text or GENERIC_CLAIMED_TEXT not in text:
                continue
            if _near_any(item, daily_anchors, rect):
                return item
    return None


def panel_state(results: Sequence[dict], rect) -> str:
    """判定当前 OCR 帧的活动状态（纯函数）。

    返回值：
      - ``"claimable"``：存在可点的「立即领取」按钮（**优先级最高**）；
      - ``"pending"``：正在领取/正在查询/领取结果待确认；
      - ``"failed"``：明确出现领取失败文案；
      - ``"claimed"``：无「立即领取」，且见「今日已领取 / 领取成功」或每日行旁的「已领取」；
      - ``"absent"``：无足够证据（fail-closed，不得假设已领）。
    """
    if not results:
        return "absent"
    if find_claim_button(results, rect) is not None:
        return "claimable"

    # 若页面同时在「正在领取… / 领取结果待确认」等中间态，不要急着判成功/失败
    texts = [_norm_text((item or {}).get("text")) for item in results]
    if any(any(_norm_text(kw) in text for kw in PENDING_TEXTS) for text in texts):
        return "pending"
    if find_daily_claimed_marker(results, rect) is not None:
        return "claimed"
    if any(any(_norm_text(kw) in text for kw in FAILED_TEXTS) for text in texts):
        return "failed"
    return "absent"


# ── 真机交互层（单元测试全部打桩）─────────────────────────────────────


def find_bell_point(
    logger: logging.Logger,
    hwnd: int,
    rect,
    scales=None,
    confidences=None,
) -> Optional[Tuple[int, int]]:
    """定位 v4.4.1 左下角通知铃铛屏幕坐标（模板优先，固定窄栏偏移兜底）。"""
    del hwnd
    if not rect or len(rect) < 4:
        return None
    left, top, w, h = rect
    if w <= 0 or h <= 0:
        return None

    if os.path.isfile(BELL_TEMPLATE):
        try:
            from .foreground_flow_runner import _locate_template_on_screen

            region = (
                int(left),
                int(top + h * BELL_REGION_Y_MIN_FRAC),
                max(1, int(w * BELL_REGION_X_MAX_FRAC)),
                max(1, int(h * (1.0 - BELL_REGION_Y_MIN_FRAC))),
            )
            hit = _locate_template_on_screen(
                BELL_TEMPLATE,
                region,
                list(scales or BELL_SCALES),
                list(confidences or BELL_CONFIDENCES),
            )
            if hit:
                pt = hit.get("center") if isinstance(hit, dict) else hit
                if pt and len(pt) >= 2:
                    logger.info("[SCNet] 模板命中通知铃铛 @ (%d, %d)", int(pt[0]), int(pt[1]))
                    return int(pt[0]), int(pt[1])
        except Exception as exc:  # noqa: BLE001 - 模板探测失败改走固定窄栏兜底
            logger.debug("[SCNet] 通知铃铛模板匹配异常，改走兜底坐标: %s", exc)

    # 铃铛带未读角标或不同缩放时，按实测固定窄栏几何兜底（x=34, 距底 80px）
    fx = int(left + BELL_FALLBACK_X)
    fy = int(top + max(10, h - BELL_FALLBACK_FROM_BOTTOM))
    logger.info("[SCNet] 使用固定窄栏坐标兜底点击通知铃铛 @ (%d, %d)", fx, fy)
    return fx, fy


def _open_activity_surface(
    logger: logging.Logger,
    hwnd: int,
    rect,
    scales=None,
    confidences=None,
    stop_check=None,
) -> bool:
    """展开活动入口：v4.2.2 右上角「活动福利」优先，否则点击 v4.4.1 左下铃铛。"""
    results = _ocr(logger, hwnd)
    if panel_state(results, rect) in ("claimable", "claimed"):
        return True

    # v4.2.2 兼容：右上角有「活动福利」直接点
    trigger = find_welfare_trigger(results, rect)
    if trigger is not None:
        pt = _block_center(trigger)
        if pt:
            _click(hwnd, *_to_local(rect, pt))
            logger.info("[SCNet] 已点击右上角「%s」 @ (%d, %d)", WELFARE_TRIGGER_TEXT, pt[0], pt[1])
            return _sleep(0.8, stop_check)

    # v4.4.1：收件箱未开时先点左下角铃铛
    if not is_inbox_open(results):
        bell_pt = find_bell_point(logger, hwnd, rect, scales=scales, confidences=confidences)
        if not bell_pt:
            return False
        _click(hwnd, *_to_local(rect, bell_pt))
        logger.info("[SCNet] 已点击通知铃铛 @ (%d, %d)", bell_pt[0], bell_pt[1])
        if not _sleep(0.8, stop_check):
            return False
        results = _ocr(logger, hwnd)

    # 若展开的是收件箱「任务」页签，切到「动态」→「活动」筛选
    if panel_state(results, rect) not in ("claimable", "claimed"):
        updates_tab = find_updates_tab(results, rect)
        if updates_tab is not None:
            pt = _block_center(updates_tab)
            if pt:
                _click(hwnd, *_to_local(rect, pt))
                logger.info("[SCNet] 已切换收件箱「动态」页签 @ (%d, %d)", pt[0], pt[1])
                if not _sleep(0.6, stop_check):
                    return False
                results = _ocr(logger, hwnd)
        act_filter = find_activity_filter(results, rect)
        if act_filter is not None and panel_state(results, rect) not in ("claimable", "claimed"):
            pt = _block_center(act_filter)
            if pt:
                _click(hwnd, *_to_local(rect, pt))
                logger.info("[SCNet] 已点击「活动」筛选 @ (%d, %d)", pt[0], pt[1])
                if not _sleep(0.6, stop_check):
                    return False
    return True


def claim_daily(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    scales=None,
    confidences=None,
    timeout_sec: int = 90,
    stop_check=None,
) -> Tuple[bool, str]:
    """打开 SCNet 活动福利/通知与动态 → 领取每日免费 Tokens → fail-closed 核验。

    返回 ``(ok, 说明)``：
      - 幂等：看到「今日已领取 / 领取成功」或每日条目旁的「已领取」（且无「立即领取」）
        直接返回成功、零领取点击；
      - 失败：找不到入口、找不到每日活动卡片、领取失败/待确认超时、点击后无已领证据
        一律返回 False（不伪造幂等成功）。
    """
    logger = logger or LOGGER
    rect = _window_rect(hwnd)
    if not rect:
        return False, "未找到 SCNet 计算服务窗口"
    _deadline, budgeted, stopped = claim_budget(timeout_sec, stop_check)

    visible, reason = _ensure_visible(hwnd)
    if not visible:
        return False, reason

    # ── Phase 1：直接检查当前帧是否已有活动卡/面板；无则展开入口 ──
    def state_judge(ocr_results):
        st = panel_state(ocr_results, rect)
        if st == "claimable":
            return ("claimable", find_claim_button(ocr_results, rect))
        if st == "claimed":
            return ("claimed", None)
        return None

    results = _ocr(logger, hwnd)
    found = state_judge(results)
    if not found:
        if not _open_activity_surface(
            logger, hwnd, rect, scales=scales, confidences=confidences, stop_check=stop_check
        ):
            if stopped():
                return False, "用户请求停止"
            return False, "未能打开 SCNet 活动福利/通知与动态入口"
        found = wait_for_ocr(
            logger, hwnd, state_judge, budgeted(CARD_WAIT_SEC), 1.0, stop_check, ocr=_ocr
        )

    if stopped():
        return False, "用户请求停止"
    if not found:
        return False, (
            "未在 SCNet 活动福利/通知与动态中找到每日免费领条目或「今日已领取」状态"
            "（可能未登录、活动已结束或入口改版）"
        )

    state, btn = found
    if state == "claimed":
        logger.info("[SCNet] 检测到今日已领取状态，幂等通过")
        return True, "每日免费 Tokens 今日已领取（幂等通过）"

    # ── Phase 2：点击「立即领取」──
    pt = _block_center(btn)
    if not pt:
        return False, "「立即领取」块缺少 center 坐标，无法点击"
    _click(hwnd, *_to_local(rect, pt))
    logger.info(
        "[SCNet] 已点击「%s」 @ (%d, %d) [块: %s]",
        CLAIM_BUTTON_TEXT,
        pt[0],
        pt[1],
        str((btn or {}).get("text"))[:48],
    )

    # ── Phase 3：核验（fail-closed）──
    last_state = "absent"

    def verify_judge(ocr_results):
        nonlocal last_state
        if not ocr_results:
            return None
        st = panel_state(ocr_results, rect)
        last_state = st
        if st == "claimed":
            return "claimed"
        if st == "failed":
            return "failed"
        # pending/claimable/absent 继续轮询直到超时
        return None

    verdict = wait_for_ocr(
        logger, hwnd, verify_judge, budgeted(VERIFY_POLL_SEC), 1.0, stop_check, ocr=_ocr
    )
    if stopped():
        return False, "用户请求停止"
    if verdict == "claimed":
        msg = "领取成功（已检测到「领取成功 / 今日已领取」状态）"
        logger.info("[SCNet] %s", msg)
        return True, msg
    if verdict == "failed":
        return False, "SCNet 返回领取失败，请打开客户端查看活动详情"
    if last_state == "pending":
        return False, "点击「立即领取」后仍处于「正在领取 / 领取结果待确认」状态（超时未确认）"
    return False, "点击「立即领取」后未检测到「领取成功」或「今日已领取」状态"
