"""异环「F4 活动 → 环期赠礼」版本七日签到（2026-12-24）。

需求（2026-12-24 用户定案 + 2 张实机截图，参考图存档 data/artifacts/）：
异环每个版本更新后，主世界按 F4 打开「活动」，左侧「限时 → 环期赠礼」有个
累计签到七天送十连的活动（1+1+2+1+1+1+3 = 10 颗红骰子）。版本更新后第七天
开始领即可（门控在 background_template_runner 的 `version_cycle:NTE_VERSION_SIGNIN`，
`open_delay_days=6`：开服当天算第 1 天，第 7 个自然日放行）。

数据流：flow_configs 的 NTE_VERSION_SIGNIN 最后一步（action=nte_version_signin）
→ `claim_version_signin`：检查当前帧（已在签到页/活动页则跳过按键，有登录奖励
浮层先关）→ 主世界按 F4（失败兜底点右上角 F4 图标）→ 活动页切到「环期赠礼」
（必要时先切「限时」）→ 签到前取证 → 循环 {扫卡片区「可领取/已领取」→ 点最
左上角「可领取」→ 落定状态机（关晚到的「获得物品」浮层 + 等卡片计数变化并稳定）}
→ 无「可领取」后确认 `claimed >= target_days`（默认 7）→ 签到后取证 → 成功才
关闭活动页回主世界；未领满 / 失败时保留现场给 run_flow 失败取证，且不写版本标记
（下次批次自动继续领）。

页面判定（登记在 tests/suite_page_judgement_policy.py，实帧快照矩阵见
tests/suite_nte_version_signin_20261224.py）：
- `_is_event_page`：左上角标题「活动」AND 左侧栏「限时」（先排除「获得物品」浮层）；
- `_is_signin_page`：左上角标题「活动」AND 右侧内容区有「签到领取奖励」或「环期赠礼」
  AND 右侧卡片区 ≥1 个「可领取 / 已领取」（先排除「获得物品」浮层）。

实帧 OCR 校验（1919x1079，2026-12-24 用户截图）：
- 主世界右上角 F4 文字 @ (1606, 88) [0.837, 0.082] conf=1.000，图标在其正上方约 0.032h；
- 活动页左上「活动」@ (147, 59.5) conf=1.000；右上「X」@ (1832, 61.5) conf=0.951；
- 左栏「限时」@ (136, 199) conf=0.999；「环期赠礼」@ (199, 281) conf=1.000；
- 右侧标题「环期赠礼」@ (1703, 200.5) conf=0.999；「签到领取奖励」@ (1769, 339) conf=1.000；
- 7 张卡片按钮（全部 conf=1.000）：行1 y≈0.595（x≈0.598/0.690/0.783），
  行2 y≈0.852（x≈0.598/0.691/0.783），7 DAY 大卡 (0.904, 0.837)。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from .monthly_exchange import _press_escape, _sleep
from .monthly_shop_evidence import capture_shop_evidence
from .ocr_text import normalize_ocr_text
from .zzz_monthly_shop import _dismiss_reward_popup

LOGGER = logging.getLogger("GameAutomation")

DEFAULT_LABEL = "异环版本七日签到"
DEFAULT_TAB_TEXT = "环期赠礼"
DEFAULT_TARGET_DAYS = 7
DEFAULT_MAX_CLAIMS = 10

# ── 页面判据（归一化后文本）────────────────────────────────────────────────
EVENT_TITLE = "活动"
LIMITED_TAB = "限时"
SIGNIN_SUBTITLE = "签到领取奖励"
CLAIMABLE_TEXT = "可领取"
CLAIMED_TEXT = "已领取"
CLOSE_TEXTS = ("x", "×")
# 窄口径浮层标记（刻意不含裸「获得」：主世界任务文案可能带「获得」）
REWARD_MARKERS = ("获得物品", "点击空白区域关闭")
# 2026-12-26 实机 #1052：登录后弹出的小月卡全屏领奖浮层，会吞掉 F4 按键。
# 判定要求独占 CTA「点击领取今日奖励」，或「晶开采凭证」+ 卡片页脚英文双证据
# （兼顾淡入帧只认到「晶开采凭证 / ANOMALY HUNTERS GUILD」的情况；刻意不用
# 「剩余天数」，避免与商城月卡购买页混淆）。
MONTHLY_CARD_CTA_TEXT = "点击领取今日奖励"
MONTHLY_CARD_TITLE_MARKERS = ("异晶开采凭证", "晶开采凭证")
MONTHLY_CARD_GUILD_TEXT = "anomalyhuntersguild"
MONTHLY_CARD_FALLBACK_FRAC = (0.50, 0.90)
MONTHLY_CARD_DISMISS_TRIES = 3
BLOCKING_POPUP_STATES = ("reward", "monthly_card")

MIN_CONF = 0.5
CARD_MIN_CONF = 0.6

# ── 区域比例（窗口局部 0~1，取自 1919x1079 实帧并留余量）──────────────────
TITLE_MAX_X_FRAC = 0.25
TITLE_MAX_Y_FRAC = 0.15
SIDEBAR_MAX_X_FRAC = 0.25
CONTENT_MIN_X_FRAC = 0.45
CARD_MIN_X_FRAC = 0.50
CARD_MIN_Y_FRAC = 0.45
ROW_BUCKET_FRAC = 0.08
CLOSE_MIN_X_FRAC = 0.88
CLOSE_MAX_Y_FRAC = 0.14
CLOSE_FALLBACK_FRAC = (0.955, 0.057)

HUD_F4_MIN_X_FRAC = 0.65
HUD_F4_MAX_Y_FRAC = 0.16
HUD_F4_ICON_UP_FRAC = 0.032

# ── 节奏 / 重试上限 ────────────────────────────────────────────────────────
POLL_SEC = 0.5
OPEN_ATTEMPTS = 3
MAX_POPUP_DISMISSALS = OPEN_ATTEMPTS + 2
OPEN_WAIT_SEC = 8.0
TAB_ATTEMPTS = 2
TAB_WAIT_SEC = 8.0
CLAIM_CLICK_ATTEMPTS = 2
SETTLE_BUDGET_SEC = 12.0
SETTLE_GRACE_SEC = 2.5
CLOSE_MAX_ATTEMPTS = 3
CLOSE_WAIT_SEC = 4.0

# 单张卡片领取结果
CLAIMED = "claimed"
NO_CHANGE = "no_change"
POPUP_STUCK = "popup_stuck"
CLICK_BLOCKED = "click_blocked"
PAGE_LOST = "page_lost"
STOPPED = "stopped"


class _Row(NamedTuple):
    """一条 OCR 文字：归一化文本 + 置信度 + 屏幕绝对 / 窗口局部中心。"""

    text: str
    conf: float
    x: int
    y: int
    lx: int
    ly: int


def _rect_of(hwnd: int):
    """窗口矩形 (left, top, width, height)，取不到返回 None（便于套件打桩）。"""
    from .foreground_flow_runner import _window_rect

    return _window_rect(hwnd)


def _ocr(logger: logging.Logger, hwnd: int) -> List[Dict]:
    """整窗 OCR；失败返回空列表，交给等待/重试逻辑判定。"""
    from .ocr_click_tester import ocr_window_content

    try:
        return ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - OCR 异常按空帧处理，由上层超时取证
        logger.debug("[%s] OCR 失败: %s", DEFAULT_LABEL, exc)
        return []


def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    return bool(stop_check is not None and stop_check())


def _press_f4(hwnd: int) -> None:
    """在游戏窗口内发带硬件扫描码的 F4（UE5/Unity 界面只认扫描码）。"""
    from .foreground_flow_runner import _focus_window, press_key_scancode

    _focus_window(hwnd)
    press_key_scancode("f4")


def _click_point(logger: logging.Logger, hwnd: int, point, what: str, label: str = DEFAULT_LABEL) -> bool:
    """按屏幕绝对坐标点击（换算成窗口局部坐标后经点击防护发出）。"""
    from .foreground_flow_runner import _click_window_local

    rect = _rect_of(hwnd)
    if not rect or not point:
        return False
    ok = _click_window_local(hwnd, int(point[0]) - rect[0], int(point[1]) - rect[1], clicks=1)
    if ok:
        logger.info("[%s] 已点%s @ (%s,%s)", label, what, int(point[0]), int(point[1]))
    return bool(ok)


def _rows(results: Sequence[Dict], rect, min_conf: float = MIN_CONF) -> List[_Row]:
    left, top = rect[0], rect[1]
    rows: List[_Row] = []
    for result in results or []:
        try:
            conf = float(result.get("confidence") or 0)
        except (TypeError, ValueError):
            continue
        center = result.get("center")
        text = normalize_ocr_text(result.get("text"))
        if not text or conf < min_conf or not center or len(center) < 2:
            continue
        sx, sy = int(center[0]), int(center[1])
        rows.append(_Row(text, conf, sx, sy, sx - left, sy - top))
    return rows


def _card_buttons(results: Sequence[Dict], rect) -> Dict[str, List[_Row]]:
    """从右侧卡片区解析「可领取 / 已领取」按钮列表（按上→下、左→右排序）。"""
    _, _, width, height = rect
    claimable: List[_Row] = []
    claimed: List[_Row] = []
    for row in _rows(results, rect, CARD_MIN_CONF):
        if row.lx < width * CARD_MIN_X_FRAC or row.ly < height * CARD_MIN_Y_FRAC:
            continue
        if row.text == CLAIMABLE_TEXT:
            claimable.append(row)
        elif row.text == CLAIMED_TEXT:
            claimed.append(row)
    bucket = max(1, int(height * ROW_BUCKET_FRAC))
    claimable.sort(key=lambda r: (r.ly // bucket, r.lx))
    claimed.sort(key=lambda r: (r.ly // bucket, r.lx))
    return {"claimable": claimable, "claimed": claimed}


# ── 页面判定（已登记 tests/suite_page_judgement_policy.py）─────────────────

def _classify_frame(
    results: Sequence[Dict],
    rect,
    *,
    tab_text: str = DEFAULT_TAB_TEXT,
) -> str:
    """当前帧所属页面：reward / monthly_card / signin / event / ""（都不像）。

    顺序即排除顺序：「获得物品」与月卡领奖浮层盖在主世界/活动页上时背景被模糊，
    先判浮层；再判具体的七日签到内容区（标题 + 右侧专属标记 + ≥1 张卡状态）；
    最后判通用活动页（标题 + 左栏「限时」）。
    """
    _, _, width, height = rect
    rows = _rows(results, rect)
    if not rows:
        return ""
    texts = [r.text for r in rows]
    if any(any(m in t for m in REWARD_MARKERS) for t in texts):
        return "reward"
    if any(MONTHLY_CARD_CTA_TEXT in t for t in texts) or (
        any(any(m in t for m in MONTHLY_CARD_TITLE_MARKERS) for t in texts)
        and any(MONTHLY_CARD_GUILD_TEXT in t for t in texts)
    ):
        return "monthly_card"

    has_event_title = any(
        r.text == EVENT_TITLE and r.lx <= width * TITLE_MAX_X_FRAC and r.ly <= height * TITLE_MAX_Y_FRAC
        for r in rows
    )
    if not has_event_title:
        return ""

    norm_tab = normalize_ocr_text(tab_text)
    has_content_marker = any(
        r.lx >= width * CONTENT_MIN_X_FRAC
        and (SIGNIN_SUBTITLE in r.text or (norm_tab and norm_tab in r.text))
        for r in rows
    )
    cards = _card_buttons(results, rect)
    if has_content_marker and (cards["claimable"] or cards["claimed"]):
        return "signin"

    has_limited = any(
        r.text == LIMITED_TAB and r.lx <= width * SIDEBAR_MAX_X_FRAC
        for r in rows
    )
    if has_limited:
        return "event"
    return ""


def _frame_state(
    logger: logging.Logger,
    hwnd: int,
    results=None,
    *,
    tab_text: str = DEFAULT_TAB_TEXT,
) -> Tuple[str, Optional[Any], List[Dict]]:
    rect = _rect_of(hwnd)
    if not rect:
        return "", None, []
    cur = list(results) if results is not None else _ocr(logger, hwnd)
    return _classify_frame(cur, rect, tab_text=tab_text), rect, cur


def _is_event_page(logger: logging.Logger, hwnd: int, results=None) -> bool:
    """是否停在 F4「活动」页面（含签到子页；先排除获得物品浮层）。"""
    state, _rect, _cur = _frame_state(logger, hwnd, results)
    return state in ("event", "signin")


def _is_signin_page(
    logger: logging.Logger,
    hwnd: int,
    results=None,
    *,
    tab_text: str = DEFAULT_TAB_TEXT,
) -> bool:
    """是否停在「环期赠礼」七日签到子页（标题 + 右侧内容标记 + 卡片状态三证据）。"""
    state, _rect, _cur = _frame_state(logger, hwnd, results, tab_text=tab_text)
    return state == "signin"


# ── 元素定位 ────────────────────────────────────────────────────────────────

def _find_sidebar_text(results: Sequence[Dict], rect, target: str) -> Optional[_Row]:
    """在活动页左侧栏找目标文字（exact 优先，其次子串）。"""
    _, _, width, _ = rect
    norm_target = normalize_ocr_text(target)
    if not norm_target:
        return None
    candidates = [r for r in _rows(results, rect) if r.lx <= width * SIDEBAR_MAX_X_FRAC]
    exact = [r for r in candidates if r.text == norm_target]
    if exact:
        return max(exact, key=lambda r: r.conf)
    partial = [r for r in candidates if norm_target in r.text]
    if partial:
        return max(partial, key=lambda r: r.conf)
    return None


def _find_hud_f4_icon(results: Sequence[Dict], rect) -> Optional[Tuple[int, int]]:
    """从主世界右上角 HUD 找 F4 标签，返回其上方图标中心（屏幕绝对坐标）。"""
    _, _, width, height = rect
    hits = [
        r for r in _rows(results, rect)
        if r.text == "f4" and r.lx >= width * HUD_F4_MIN_X_FRAC and r.ly <= height * HUD_F4_MAX_Y_FRAC
    ]
    if not hits:
        return None
    best = max(hits, key=lambda r: r.conf)
    return (best.x, max(rect[1], int(best.y - height * HUD_F4_ICON_UP_FRAC)))


def _find_close_button(results: Sequence[Dict], rect) -> Tuple[int, int]:
    """活动页右上角关闭「X」坐标（OCR 优先，漏识回退实测比例）。"""
    left, top, width, height = rect
    hits = [
        r for r in _rows(results, rect)
        if r.text in CLOSE_TEXTS and r.lx >= width * CLOSE_MIN_X_FRAC and r.ly <= height * CLOSE_MAX_Y_FRAC
    ]
    if hits:
        best = max(hits, key=lambda r: r.conf)
        return (best.x, best.y)
    return (int(left + width * CLOSE_FALLBACK_FRAC[0]), int(top + height * CLOSE_FALLBACK_FRAC[1]))


# ── 步骤 ────────────────────────────────────────────────────────────────────

def _find_monthly_card_cta(results: Sequence[Dict], rect) -> Optional[Tuple[int, int]]:
    """在月卡领奖浮层里定位「点击领取今日奖励」文字中心。"""
    hits = [r for r in _rows(results, rect) if MONTHLY_CARD_CTA_TEXT in r.text]
    if not hits:
        return None
    best = max(hits, key=lambda r: r.conf)
    return (best.x, best.y)


def _dismiss_monthly_card_popup(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    stop_check: Optional[Callable[[], bool]] = None,
    *,
    initial_results: Optional[Sequence[Dict]] = None,
    initial_rect=None,
) -> bool:
    """点击并关闭异环「异晶开采凭证」月卡每日领奖浮层。

    2026-12-26 实机 #1052：登录后该模态浮层盖满全屏并吞掉 F4；点「点击领取
    今日奖励」后可能直接关闭，也可能再弹「获得物品」浮层（交给外层继续处理）。
    """
    cur_results = list(initial_results) if initial_results is not None else None
    cur_rect = initial_rect
    for attempt in range(1, MONTHLY_CARD_DISMISS_TRIES + 1):
        if _stopped(stop_check):
            return False
        if cur_results is None or not cur_rect:
            cur_rect = _rect_of(hwnd)
            if not cur_rect:
                return False
            cur_results = _ocr(logger, hwnd)
        if _classify_frame(cur_results, cur_rect) != "monthly_card":
            return True

        cta = _find_monthly_card_cta(cur_results, cur_rect)
        if cta is None and attempt == 1:
            # 淡入帧可能尚未渲染底部提示文字，先等一拍再扫，避免盲点过渡帧
            if not _sleep(0.6, stop_check):
                return False
            cur_results = None
            continue
        if cta is None:
            left, top, width, height = cur_rect
            cta = (
                int(left + width * MONTHLY_CARD_FALLBACK_FRAC[0]),
                int(top + height * MONTHLY_CARD_FALLBACK_FRAC[1]),
            )
        if not _click_point(logger, hwnd, cta, f"「{MONTHLY_CARD_CTA_TEXT}」", label):
            return False
        if not _sleep(1.0, stop_check):
            return False
        cur_results = None

    rect = _rect_of(hwnd)
    if not rect:
        return False
    return _classify_frame(_ocr(logger, hwnd), rect) != "monthly_card"


def _dismiss_blocking_popup(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    state: str,
    results: Optional[Sequence[Dict]],
    rect,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str]:
    """统一关闭阻挡页面的浮层（获得物品 / 月卡每日领奖）。"""
    if state == "monthly_card":
        logger.info("[%s] 发现月卡领奖浮层，点击领取今日奖励", label)
        ok = _dismiss_monthly_card_popup(
            logger, hwnd, label, stop_check, initial_results=results, initial_rect=rect
        )
        if _stopped(stop_check):
            return False, "用户停止"
        return (True, "") if ok else (False, "月卡领奖浮层无法关闭")
    if _dismiss_reward_popup(logger, hwnd, label) is False:
        return False, "「获得物品」浮层无法关闭"
    return True, ""


def _open_event_page(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    label: str,
    tab_text: str,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str, Optional[str], Optional[List[Dict]], Optional[Any]]:
    """确保进入 F4 活动页。返回 (ok, msg, state, results, rect)。"""
    popup_dismissed = 0
    attempt = 0
    while attempt < OPEN_ATTEMPTS:
        if _stopped(stop_check):
            return False, "用户停止", None, None, None
        state, rect, results = _frame_state(logger, hwnd, tab_text=tab_text)
        if not rect:
            return False, "游戏窗口不可用，无法打开活动页", None, None, None
        if state in ("event", "signin"):
            return True, "", state, results, rect
        if state in BLOCKING_POPUP_STATES:
            if popup_dismissed >= MAX_POPUP_DISMISSALS:
                return False, "登录奖励浮层重复出现无法进入活动页", None, None, None
            popup_dismissed += 1
            if state == "reward":
                logger.info("[%s] 打开活动前发现「获得物品」浮层，先关闭", label)
            ok, err = _dismiss_blocking_popup(logger, hwnd, label, state, results, rect, stop_check)
            if not ok:
                fail_msg = (
                    err if state == "monthly_card" or err == "用户停止"
                    else "登录奖励浮层无法关闭，无法打开活动页"
                )
                return False, fail_msg, None, None, None
            if not _sleep(0.8, stop_check):
                return False, "用户停止", None, None, None
            continue

        attempt += 1
        # 第 2 次优先点右上角 HUD「F4」图标（绕开按键被吞/输入法焦点问题）
        f4_icon = _find_hud_f4_icon(results, rect) if attempt == 2 else None
        if f4_icon is not None:
            logger.info("[%s] 第 %s/%s 次：点击右上角 F4 图标 @ %s", label, attempt, OPEN_ATTEMPTS, f4_icon)
            _click_point(logger, hwnd, f4_icon, "右上角 F4 图标", label)
        else:
            logger.info("[%s] 第 %s/%s 次：按 F4 打开活动页", label, attempt, OPEN_ATTEMPTS)
            _press_f4(hwnd)

        end = time.time() + OPEN_WAIT_SEC
        while True:
            if _stopped(stop_check):
                return False, "用户停止", None, None, None
            if not _sleep(POLL_SEC, stop_check):
                return False, "用户停止", None, None, None
            state, rect, results = _frame_state(logger, hwnd, tab_text=tab_text)
            if state in ("event", "signin"):
                return True, "", state, results, rect
            if state in BLOCKING_POPUP_STATES:
                ok, err = _dismiss_blocking_popup(logger, hwnd, label, state, results, rect, stop_check)
                if not ok:
                    return False, err, None, None, None
                if popup_dismissed < MAX_POPUP_DISMISSALS:
                    popup_dismissed += 1
                    # 弹窗吞掉了本次 F4，不占用重试次数（仍受 MAX_POPUP_DISMISSALS 封顶）
                    attempt = max(0, attempt - 1)
                break
            if time.time() >= end:
                break

    return False, f"尝试 {OPEN_ATTEMPTS} 次仍未能打开 F4「活动」页面", None, None, None


def _select_signin_tab(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    label: str,
    tab_text: str,
    results: Optional[List[Dict]],
    rect,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str, Optional[List[Dict]], Optional[Any]]:
    """在活动页左栏切换到「环期赠礼」（必要时先点「限时」）。"""
    cur_results = results
    cur_rect = rect
    for attempt in range(1, TAB_ATTEMPTS + 1):
        if _stopped(stop_check):
            return False, "用户停止", None, None
        state, cur_rect, cur_results = _frame_state(logger, hwnd, cur_results, tab_text=tab_text)
        if not cur_rect:
            return False, "游戏窗口不可用", None, None
        if state == "signin":
            return True, "", cur_results, cur_rect
        if state in BLOCKING_POPUP_STATES:
            ok, err = _dismiss_blocking_popup(logger, hwnd, label, state, cur_results, cur_rect, stop_check)
            if not ok:
                return False, err, None, None
            cur_results = None
            continue

        entry = _find_sidebar_text(cur_results, cur_rect, tab_text)
        if entry is None:
            limited = _find_sidebar_text(cur_results, cur_rect, LIMITED_TAB)
            if limited is not None:
                logger.info("[%s] 左栏未见「%s」，先点「%s」", label, tab_text, LIMITED_TAB)
                _click_point(logger, hwnd, (limited.x, limited.y), f"「{LIMITED_TAB}」页签", label)
                if not _sleep(1.0, stop_check):
                    return False, "用户停止", None, None
                state, cur_rect, cur_results = _frame_state(logger, hwnd, tab_text=tab_text)
                if cur_rect:
                    if state == "signin":
                        return True, "", cur_results, cur_rect
                    entry = _find_sidebar_text(cur_results, cur_rect, tab_text)

        if entry is None:
            return False, f"活动页左栏未找到「{tab_text}」（请检查活动是否已结束或改名）", None, None

        if not _click_point(logger, hwnd, (entry.x, entry.y), f"「{tab_text}」入口", label):
            return False, f"点击防护拒绝了点击「{tab_text}」", None, None

        end = time.time() + TAB_WAIT_SEC
        while True:
            if _stopped(stop_check):
                return False, "用户停止", None, None
            if not _sleep(POLL_SEC, stop_check):
                return False, "用户停止", None, None
            state, cur_rect, cur_results = _frame_state(logger, hwnd, tab_text=tab_text)
            if state == "signin":
                return True, "", cur_results, cur_rect
            if state in BLOCKING_POPUP_STATES:
                ok, err = _dismiss_blocking_popup(logger, hwnd, label, state, cur_results, cur_rect, stop_check)
                if not ok:
                    return False, err, None, None
                break
            if time.time() >= end:
                break
        logger.warning("[%s] 第 %s/%s 次点击「%s」后未确认进入签到页", label, attempt, TAB_ATTEMPTS, tab_text)
        cur_results = None

    return False, f"未能进入「{tab_text}」签到页面", None, None


def _settle_after_claim(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    tab_text: str,
    prev_claimable: int,
    prev_claimed: int,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[str, Optional[List[Dict]], Optional[Any]]:
    """点「可领取」后的落定状态机（防「获得物品」浮层晚到竞态）。

    参考 2026-12-20 nte_hunter_exchange 教训：异环领奖浮层常在点击后 ~2s 才渲染，
    因此每一轮都重新分类帧：
    - reward → `_dismiss_reward_popup` 关闭（关不掉返回 POPUP_STUCK）；
    - signin 且按钮计数已变化 → 连续稳定 SETTLE_GRACE_SEC 才算落定；
    - 其它帧 → 继续等待直至总预算耗尽。
    """
    end = time.time() + SETTLE_BUDGET_SEC
    changed_since: Optional[float] = None
    last_state = ""
    while True:
        if _stopped(stop_check):
            return STOPPED, None, None
        state, rect, results = _frame_state(logger, hwnd, tab_text=tab_text)
        if not rect:
            return PAGE_LOST, None, None
        last_state = state
        if state in BLOCKING_POPUP_STATES:
            changed_since = None
            ok, _err = _dismiss_blocking_popup(logger, hwnd, label, state, results, rect, stop_check)
            if _stopped(stop_check):
                return STOPPED, None, None
            if not ok:
                return POPUP_STUCK, results, rect
        elif state == "signin":
            cards = _card_buttons(results, rect)
            if len(cards["claimable"]) < prev_claimable or len(cards["claimed"]) > prev_claimed:
                now = time.time()
                if changed_since is None:
                    changed_since = now
                elif now - changed_since >= SETTLE_GRACE_SEC:
                    return CLAIMED, results, rect
            else:
                changed_since = None
        else:
            changed_since = None

        if time.time() >= end:
            if last_state == "signin":
                return NO_CHANGE, results, rect
            return PAGE_LOST, results, rect
        if not _sleep(POLL_SEC, stop_check):
            return STOPPED, None, None


def _close_event_page(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    tab_text: str,
    stop_check: Optional[Callable[[], bool]],
) -> None:
    """签到全部完成后关闭活动页回主世界（优先点右上 X，兜底 ESC）。"""
    for attempt in range(1, CLOSE_MAX_ATTEMPTS + 1):
        if _stopped(stop_check):
            return
        state, rect, results = _frame_state(logger, hwnd, tab_text=tab_text)
        if not rect or state not in ("event", "signin", *BLOCKING_POPUP_STATES):
            return
        if state in BLOCKING_POPUP_STATES:
            _dismiss_blocking_popup(logger, hwnd, label, state, results, rect, stop_check)
        elif attempt == 1:
            close_xy = _find_close_button(results, rect)
            _click_point(logger, hwnd, close_xy, "活动页关闭「X」", label)
        else:
            _press_escape(hwnd)
            logger.info("[%s] 收尾：按 ESC 退出活动页（第 %s 次）", label, attempt)
        end = time.time() + CLOSE_WAIT_SEC
        while time.time() < end:
            if not _sleep(POLL_SEC, stop_check):
                return
            state, rect, _results = _frame_state(logger, hwnd, tab_text=tab_text)
            if not rect or state not in ("event", "signin", *BLOCKING_POPUP_STATES):
                return


def _claim_all(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    tab_text: str,
    target_days: int,
    max_claims: int,
    results: List[Dict],
    rect,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str]:
    """逐张点击「可领取」并复核，直到没有「可领取」或达到异常上限。"""
    newly_claimed = 0
    cur_results = results
    cur_rect = rect
    same_click_retries = 0

    while True:
        if _stopped(stop_check):
            return False, "用户停止"
        state, cur_rect, cur_results = _frame_state(logger, hwnd, cur_results, tab_text=tab_text)
        if not cur_rect:
            return False, "游戏窗口不可用"
        if state in BLOCKING_POPUP_STATES:
            ok, err = _dismiss_blocking_popup(logger, hwnd, label, state, cur_results, cur_rect, stop_check)
            if not ok:
                return False, err
            cur_results = None
            continue
        if state != "signin":
            return False, f"签到过程中离开了「{tab_text}」页面（当前={state or '未知'}）"

        cards = _card_buttons(cur_results, cur_rect)
        claimable = cards["claimable"]
        claimed = cards["claimed"]
        logger.info(
            "[%s] 当前卡片：已领取 %s / 可领取 %s（目标 %s 天，本次已新领 %s 次）",
            label, len(claimed), len(claimable), target_days, newly_claimed,
        )
        if not claimable:
            if len(claimed) >= target_days:
                return True, f"已领满 {len(claimed)}/{target_days} 天（本次新领 {newly_claimed} 次）"
            return False, (
                f"未领满 {len(claimed)}/{target_days} 天（本次新领 {newly_claimed} 次，"
                f"可能仍有天数未解锁或 OCR 漏识，下次批次继续）"
            )

        if newly_claimed >= max_claims:
            return False, f"连续点击领取 {newly_claimed} 次后仍有「可领取」（上限 {max_claims}），疑似状态未刷新"

        btn = claimable[0]
        if not _click_point(logger, hwnd, (btn.x, btn.y), f"「{CLAIMABLE_TEXT}」", label):
            return False, "点击防护拒绝了点击「可领取」（窗口不在前台或被遮挡）"

        outcome, settle_results, settle_rect = _settle_after_claim(
            logger, hwnd, label, tab_text, len(claimable), len(claimed), stop_check
        )
        if outcome == CLAIMED:
            newly_claimed += 1
            same_click_retries = 0
            cur_results = settle_results
            cur_rect = settle_rect
            continue
        if outcome == STOPPED:
            return False, "用户停止"
        if outcome == POPUP_STUCK:
            return False, "领取后「获得物品」浮层无法关闭"
        if outcome == NO_CHANGE and same_click_retries < CLAIM_CLICK_ATTEMPTS - 1:
            same_click_retries += 1
            logger.warning("[%s] 点击「可领取」后状态未变化，重试一次", label)
            cur_results = settle_results
            cur_rect = settle_rect
            continue
        if outcome == NO_CHANGE:
            return False, f"点击「可领取」@{btn.x},{btn.y} 后状态未变化，已停止"
        return False, "点击「可领取」后无法确认回到签到页"


def claim_version_signin(
    logger: logging.Logger,
    hwnd: int,
    step: Dict[str, Any],
    *,
    scales=None,
    confidences=None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """执行异环版本七日签到（NTE_VERSION_SIGNIN 的最后一步）。

    step 字段（全部可选）：
    - log_label: 日志前缀（缺省「异环版本七日签到」）
    - tab_text: 活动页左栏入口名（缺省「环期赠礼」）
    - target_days: 视为领满的「已领取」天数（缺省 7）
    - max_claims: 单次最多领取点击次数（缺省 10）

    契约：scales / confidences / stop_check 为 keyword-only（对齐 _STYLE_STEP）。
    只有 `claimed >= target_days` 且无「可领取」才返回 True（上层据此写版本标记）；
    未领满或失败时不关闭活动页，保留真实画面给 run_flow 失败取证。
    """
    _ = (scales, confidences)  # 本流程纯 OCR + 按键，无需模板缩放参数
    label = str(step.get("log_label") or DEFAULT_LABEL).strip() or DEFAULT_LABEL
    tab_text = str(step.get("tab_text") or DEFAULT_TAB_TEXT).strip() or DEFAULT_TAB_TEXT
    target_days = max(1, int(step.get("target_days") or DEFAULT_TARGET_DAYS))
    max_claims = max(target_days, int(step.get("max_claims") or DEFAULT_MAX_CLAIMS))

    if _stopped(stop_check):
        return False, "用户停止"

    ok, msg, state, results, rect = _open_event_page(logger, hwnd, label, tab_text, stop_check)
    if not ok:
        return False, msg

    if state != "signin":
        ok, msg, results, rect = _select_signin_tab(logger, hwnd, label, tab_text, results, rect, stop_check)
        if not ok:
            return False, msg

    if results is None or rect is None:
        return False, "未能读取签到页面状态"

    capture_shop_evidence(logger, hwnd, flow_label=label, stage="签到前")
    ok, detail = _claim_all(logger, hwnd, label, tab_text, target_days, max_claims, results, rect, stop_check)
    capture_shop_evidence(logger, hwnd, flow_label=label, stage="签到后", summary=detail, annotate=True)

    if ok:
        _close_event_page(logger, hwnd, label, tab_text, stop_check)
    else:
        # 失败 / 未领满时保留活动页现场给 run_flow 失败取证（同 nte_hunter_exchange 口径）
        logger.info("[%s] 未领满或执行失败，保留现场给失败取证", label)
    if _stopped(stop_check):
        return False, "用户停止 | " + detail
    return ok, detail
