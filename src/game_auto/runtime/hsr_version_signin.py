"""崩铁「F1 旅情事记 → 巡星之礼」版本七日签到（2026-12-24）。

需求（2026-12-24 用户需求 + 2 张实机截图，参考图存档 data/artifacts/）：
崩坏：星穹铁道每次版本更新后，主世界按 F1 打开「旅情事记 / 活动札记」，
左侧「巡星之礼」是累计签到七天送十连的活动（1+1+3+1+1+3 = 10 张星轨专票，
第 7 天奖励按版本可能为外观/道具）。版本更新后第七天开始领即可（门控在
background_template_runner 的 `version_cycle:HSR_VERSION_SIGNIN`，
`open_delay_days=6`：开服当天算第 1 天，第 7 个自然日放行）。

数据流：flow_configs 的 HSR_VERSION_SIGNIN 最后一步（action=hsr_version_signin）
→ `claim_version_signin`：检查当前帧（已在签到页/活动札记页则跳过按键，有
「获得物品」浮层先关）→ 主世界按 F1（非主世界且非活动页时先按 ESC 回到
主世界再试）→ 切到左栏「巡星之礼」→ 签到前取证 → 循环 {扫卡片区
「领取/已领取/待签到」→ 点最左上角「领取」→ 落定状态机（关晚到的「获得物品」
浮层 + 等卡片计数变化并稳定）} → 无「领取」且无「待签到」且 `claimed >= target_days`
（默认 7）→ 签到后取证 → 成功才关闭活动札记回主世界；未领满 / 仍有待签到 /
失败时保留现场给 run_flow 失败取证，且不写版本标记（下次批次自动继续领）。

入口缺失分支（2026-12-29 实锤）：崩铁把**已领满七天**的「巡星之礼」卡片从
「活动札记」左栏摘掉——整列上移一格，开拓任务顶到原「巡星之礼」的 (106,251)。
于是 `_find_sidebar_text` 永远找不到入口，玩家手动领完后流程每天空跑一次 ❌
（12-29 08:38 / 11:32 两帧，`flow_failures` #1109/#1115）。现在切页签前先走
`_confirm_signin_entry_absent`：**连续 2 帧**都确认「旅情事记本体 + 左栏读到
≥3 条活动名 + 左右两侧都没有「巡星之礼」+ 卡片区没有任何状态按钮」时，按
「已领完下架 / 活动结束」处理——取证一次、正常关页面、返回成功让
`_run_version_cycle_flow` 写掉版本标记，避免每天报错。帧太薄（左栏读不出
几条）时不认，仍旧按原样报失败，不会把 OCR 抽风当完成。

页面判定（登记在 tests/suite_page_judgement_policy.py，实帧快照矩阵见
tests/suite_hsr_version_signin_20261224.py）：
- `_is_event_page`：左上角标题「旅情事记」AND（「活动札记」或左栏「巡星之礼」
  或「奖励进度」/「活动说明」），先排除「获得物品」浮层；
- `_is_signin_page`：左上角标题「旅情事记」AND 右侧内容区有「巡星之礼」
  AND 右侧卡片区 ≥1 个「领取 / 已领取 / 待签到」（先排除「获得物品」浮层）。
- `_signin_entry_absent`：否定判定（入口退场），证据见上，不是判页函数。

实帧 OCR 校验（1919x1079，2026-12-24 用户截图）：
- 主世界：`崩铁-主界面.png` 模板 max=0.9983 @ (27,66)，签到页/商城页均 ≤0.46；
- 旅情事记左上「旅情事记」@ (141,49) [0.073,0.045] conf=1.000；
  「活动札记」@ (153,77) [0.080,0.071] conf=0.999；
- 「奖励进度：」@ (455,66) [0.237,0.061] conf=0.999；
- 右上关闭「×」OCR 未识别，亮像素质心实测 @ (1862,66) [0.970,0.061]；
- 左栏「巡星之礼」@ (101,252) [0.053,0.234] conf=1.000；
- 右侧标题「巡星之礼」@ (1727,196) [0.900,0.182] conf=1.000；
  「活动说明」@ (1784,140) [0.930,0.130] conf=1.000；
- 7 张卡片按钮（全部 conf=1.000）：行1 y≈0.553（x≈0.553/0.640/0.719），
  行2 y≈0.778（x≈0.547/0.634/0.720），第 7 天大卡 (0.825,0.778)。
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..settings.paths import TEMPLATES_DIR
from .monthly_exchange import _press_escape, _sleep
from .monthly_shop_evidence import capture_shop_evidence
from .ocr_text import normalize_ocr_text

LOGGER = logging.getLogger("GameAutomation")

DEFAULT_LABEL = "崩铁版本七日签到"
DEFAULT_TAB_TEXT = "巡星之礼"
DEFAULT_TARGET_DAYS = 7
DEFAULT_MAX_CLAIMS = 10

MAIN_TEMPLATE = str(TEMPLATES_DIR / "崩铁-主界面.png")

# ── 页面判据（归一化后文本）────────────────────────────────────────────────
EVENT_TITLE = "旅情事记"
EVENT_SUBTITLE = "活动札记"
EVENT_SECONDARY_MARKERS = ("奖励进度", "活动说明", "开拓任务")
CLAIMABLE_TEXTS = ("领取", "可领取")
CLAIMED_TEXT = "已领取"
PENDING_TEXT = "待签到"
CLOSE_TEXTS = ("x", "×")
# 窄口径浮层标记（刻意不含裸「获得」：活动描述/任务文案可能带「获得」）
REWARD_MARKERS = ("获得物品", "点击空白处关闭", "点击空白区域关闭", "点击任意位置关闭")

MIN_CONF = 0.5
CARD_MIN_CONF = 0.6

# ── 入口缺失（已领满下架 / 活动结束，2026-12-29 实锤）─────────────────────
# 左栏至少读出这么多条活动名，才敢认为「列表读到了、入口确实不在」：
# 12-29 实帧左栏 7 条全部 conf≥0.98；只有 1~2 条的帧一律当 OCR 抽风，继续报失败。
ABSENT_MIN_SIDEBAR_ROWS = 3
# 连续这么多帧同样结论才认（单帧漏识不当退场）
ABSENT_CONFIRM_FRAMES = 2
ABSENT_DETAIL = (
    "旅情事记左栏已无「巡星之礼」入口（右侧文字/卡片区也无该活动）："
    "已领满下架或活动已结束，视为完成"
)

# ── 区域比例（窗口局部 0~1，取自 1919x1079 实帧并留余量）──────────────────
TITLE_MAX_X_FRAC = 0.25
TITLE_MAX_Y_FRAC = 0.14
SIDEBAR_MAX_X_FRAC = 0.22
CONTENT_MIN_X_FRAC = 0.45
CARD_MIN_X_FRAC = 0.48
CARD_MIN_Y_FRAC = 0.45
CARD_MAX_Y_FRAC = 0.90
ROW_BUCKET_FRAC = 0.08
CLOSE_MIN_X_FRAC = 0.90
CLOSE_MAX_Y_FRAC = 0.13
CLOSE_FALLBACK_FRAC = (0.970, 0.061)
REWARD_DISMISS_FRAC = (0.92, 0.93)

# ── 节奏 / 重试上限 ────────────────────────────────────────────────────────
POLL_SEC = 0.5
OPEN_ATTEMPTS = 3
OPEN_WAIT_SEC = 8.0
TAB_ATTEMPTS = 2
TAB_WAIT_SEC = 8.0
CLAIM_CLICK_ATTEMPTS = 2
SETTLE_BUDGET_SEC = 12.0
SETTLE_GRACE_SEC = 2.5
POPUP_DISMISS_TRIES = 3
POPUP_SETTLE_SEC = 0.8
CLOSE_MAX_ATTEMPTS = 3
CLOSE_WAIT_SEC = 4.0

# 单张卡片领取结果
CLAIMED = "claimed"
NO_CHANGE = "no_change"
POPUP_STUCK = "popup_stuck"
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


def _is_main_world(hwnd: int, scales=None, confidences=None) -> bool:
    """检查崩铁主界面特征图标（实测主世界 0.9983，活动/商店页 ≤0.46）。"""
    if not os.path.isfile(MAIN_TEMPLATE):
        return False
    rect = _rect_of(hwnd)
    if not rect:
        return False
    from .foreground_flow_runner import _locate_template_on_screen

    try:
        hit = _locate_template_on_screen(
            MAIN_TEMPLATE,
            rect,
            scales or (1.0, 1.25, 0.8),
            confidences or (0.88, 0.84, 0.8),
        )
        return hit is not None
    except Exception:  # noqa: BLE001 - 模板匹配异常按未命中处理，不阻断按键重试
        return False


def _press_f1(hwnd: int) -> None:
    """在游戏窗口内发带硬件扫描码的 F1（Unity 界面优先认扫描码）。"""
    from .foreground_flow_runner import _focus_window, press_key_scancode

    _focus_window(hwnd)
    press_key_scancode("f1")


def _click_point(
    logger: logging.Logger,
    hwnd: int,
    point,
    what: str,
    label: str = DEFAULT_LABEL,
) -> bool:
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
    """从右侧卡片区解析「领取 / 已领取 / 待签到」按钮（按上→下、左→右排序）。"""
    _, _, width, height = rect
    claimable: List[_Row] = []
    claimed: List[_Row] = []
    pending: List[_Row] = []
    for row in _rows(results, rect, CARD_MIN_CONF):
        if (
            row.lx < width * CARD_MIN_X_FRAC
            or row.ly < height * CARD_MIN_Y_FRAC
            or row.ly > height * CARD_MAX_Y_FRAC
        ):
            continue
        if row.text in CLAIMABLE_TEXTS:
            claimable.append(row)
        elif row.text == CLAIMED_TEXT:
            claimed.append(row)
        elif row.text == PENDING_TEXT:
            pending.append(row)
    bucket = max(1, int(height * ROW_BUCKET_FRAC))
    claimable.sort(key=lambda r: (r.ly // bucket, r.lx))
    claimed.sort(key=lambda r: (r.ly // bucket, r.lx))
    pending.sort(key=lambda r: (r.ly // bucket, r.lx))
    return {"claimable": claimable, "claimed": claimed, "pending": pending}


# ── 页面判定（已登记 tests/suite_page_judgement_policy.py）─────────────────

def _classify_frame(
    results: Sequence[Dict],
    rect,
    *,
    tab_text: str = DEFAULT_TAB_TEXT,
) -> str:
    """当前帧所属页面：reward / signin / event / ""（都不像）。

    顺序即排除顺序：「获得物品」浮层盖在活动札记上时背景被模糊，先判浮层；
    再判具体的「巡星之礼」签到页（标题 + 右侧专属标题 + ≥1 张卡状态）；
    最后判通用「旅情事记」页面（标题 + 副标题/左栏入口/已知辅助标记）。
    """
    _, _, width, height = rect
    rows = _rows(results, rect)
    if not rows:
        return ""
    texts = [r.text for r in rows]
    if any(any(m in t for m in REWARD_MARKERS) for t in texts):
        return "reward"

    has_event_title = any(
        r.text == EVENT_TITLE
        and r.lx <= width * TITLE_MAX_X_FRAC
        and r.ly <= height * TITLE_MAX_Y_FRAC
        for r in rows
    )
    if not has_event_title:
        return ""

    norm_tab = normalize_ocr_text(tab_text)
    has_content_marker = any(
        r.lx >= width * CONTENT_MIN_X_FRAC and norm_tab and norm_tab in r.text
        for r in rows
    )
    cards = _card_buttons(results, rect)
    if has_content_marker and (cards["claimable"] or cards["claimed"] or cards["pending"]):
        return "signin"

    has_subtitle = any(
        r.text == EVENT_SUBTITLE
        and r.lx <= width * TITLE_MAX_X_FRAC
        and r.ly <= height * TITLE_MAX_Y_FRAC
        for r in rows
    )
    has_sidebar_tab = any(
        r.lx <= width * SIDEBAR_MAX_X_FRAC and norm_tab and norm_tab in r.text
        for r in rows
    )
    has_secondary = any(
        any(marker in r.text for marker in EVENT_SECONDARY_MARKERS)
        for r in rows
    )
    if has_subtitle or has_sidebar_tab or has_secondary:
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
    """是否停在 F1「旅情事记 / 活动札记」页面（含签到子页；先排除获得物品浮层）。"""
    state, _rect, _cur = _frame_state(logger, hwnd, results)
    return state in ("event", "signin")


def _is_signin_page(
    logger: logging.Logger,
    hwnd: int,
    results=None,
    *,
    tab_text: str = DEFAULT_TAB_TEXT,
) -> bool:
    """是否停在「巡星之礼」七日签到子页（标题 + 右侧标题 + 卡片状态三证据）。"""
    state, _rect, _cur = _frame_state(logger, hwnd, results, tab_text=tab_text)
    return state == "signin"


def _dismiss_reward_popup(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Optional[bool]:
    """关闭崩铁「获得物品」浮层（窄口径，避免误伤含裸「获得」的普通文案）。

    返回 None=当前没有浮层，True=已关闭，False=关不掉或用户停止。
    """
    rect = _rect_of(hwnd)
    if not rect:
        return None
    left, top, width, height = rect
    dismiss_xy = (
        int(left + width * REWARD_DISMISS_FRAC[0]),
        int(top + height * REWARD_DISMISS_FRAC[1]),
    )
    seen = False
    for attempt in range(1, POPUP_DISMISS_TRIES + 1):
        if _stopped(stop_check):
            return False
        results = _ocr(logger, hwnd)
        texts = [r.text for r in _rows(results, rect)]
        if not any(any(m in t for m in REWARD_MARKERS) for t in texts):
            return True if seen else None
        seen = True
        logger.info("[%s] 检测到「获得物品」浮层，点空白关闭（第 %s/%s 次）", label, attempt, POPUP_DISMISS_TRIES)
        _click_point(logger, hwnd, dismiss_xy, "浮层空白区", label)
        if not _sleep(POPUP_SETTLE_SEC, stop_check):
            return False
    logger.warning("[%s] 「获得物品」浮层点了 %s 次仍在", label, POPUP_DISMISS_TRIES)
    return False


# ── 元素定位 ────────────────────────────────────────────────────────────────

def _find_sidebar_text(results: Sequence[Dict], rect, target: str) -> Optional[_Row]:
    """在活动札记左侧栏找目标文字（exact 优先，其次子串）。"""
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


def _find_close_button(results: Sequence[Dict], rect) -> Tuple[int, int]:
    """活动札记右上角关闭「×」坐标（OCR 优先，漏识回退 1919x1079 实测比例）。

    注意这里不能走 normalize_ocr_text：归一化会把首尾装饰符里的「×」剥成空串。
    """
    left, top, width, height = rect
    hits: List[Tuple[float, int, int]] = []
    for result in results or []:
        raw_text = str(result.get("text") or "").strip().lower()
        if raw_text not in CLOSE_TEXTS:
            continue
        try:
            conf = float(result.get("confidence") or 0)
        except (TypeError, ValueError):
            continue
        center = result.get("center")
        if conf < MIN_CONF or not center or len(center) < 2:
            continue
        sx, sy = int(center[0]), int(center[1])
        lx, ly = sx - left, sy - top
        if lx >= width * CLOSE_MIN_X_FRAC and ly <= height * CLOSE_MAX_Y_FRAC:
            hits.append((conf, sx, sy))
    if hits:
        _conf, best_x, best_y = max(hits, key=lambda item: item[0])
        return (best_x, best_y)
    return (
        int(left + width * CLOSE_FALLBACK_FRAC[0]),
        int(top + height * CLOSE_FALLBACK_FRAC[1]),
    )


# ── 入口缺失（已领满下架 / 活动结束）───────────────────────────────────────

def _signin_entry_absent(
    results: Sequence[Dict],
    rect,
    tab_text: str = DEFAULT_TAB_TEXT,
) -> bool:
    """旅情事记页上「巡星之礼」整个活动都不在列表（已领满下架 / 活动已结束）。

    2026-12-29 实锤：领满七天后崩铁把这张卡从「活动札记」左栏摘掉，整列上移
    一格（开拓任务顶到原「巡星之礼」的 (106,251)，其余 7 条活动名 OCR conf 0.98~1.00），
    不是漏识、不是滚动、也不是改名（12-24 参考帧同名同位）。

    窄口径（宁可漏判继续报失败，也不把 OCR 抽风当完成）：
    1. 页面必须是「旅情事记」本体（`_classify_frame` == "event"；浮层/签到页都不算）；
    2. 左栏必须读出 ≥ABSENT_MIN_SIDEBAR_ROWS 条文字（证明列表读到了；标题带
       「旅情事记/活动札记」也落在左栏 x 区间内，按 y 排除掉，只数真正的活动条目）；
    3. 左栏与右侧内容区都没有 tab_text；
    4. 卡片区没有「领取/已领取/待签到」（有卡片状态就不叫退场）。
    """
    if not rect:
        return False
    if _classify_frame(results, rect, tab_text=tab_text) != "event":
        return False
    _, _, width, height = rect
    norm_tab = normalize_ocr_text(tab_text)
    if not norm_tab:
        return False
    rows = _rows(results, rect)
    sidebar = [
        r for r in rows
        if r.lx <= width * SIDEBAR_MAX_X_FRAC and r.ly > height * TITLE_MAX_Y_FRAC
    ]
    if len(sidebar) < ABSENT_MIN_SIDEBAR_ROWS:
        return False
    if any(norm_tab in r.text for r in sidebar):
        return False
    if any(norm_tab in r.text and r.lx >= width * CONTENT_MIN_X_FRAC for r in rows):
        return False
    cards = _card_buttons(results, rect)
    return not (cards["claimable"] or cards["claimed"] or cards["pending"])


def _confirm_signin_entry_absent(
    logger: logging.Logger,
    hwnd: int,
    tab_text: str,
    results: Optional[Sequence[Dict]] = None,
    rect=None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> bool:
    """连续 ABSENT_CONFIRM_FRAMES 帧都判定「入口缺失」才认（首帧复用调用方 OCR）。"""
    cur_results = results
    cur_rect = rect
    for idx in range(ABSENT_CONFIRM_FRAMES):
        if _stopped(stop_check):
            return False
        if idx > 0 or cur_results is None or cur_rect is None:
            cur_rect = _rect_of(hwnd)
            if not cur_rect:
                return False
            cur_results = _ocr(logger, hwnd)
        if not _signin_entry_absent(cur_results, cur_rect, tab_text):
            return False
        if idx + 1 < ABSENT_CONFIRM_FRAMES and not _sleep(POLL_SEC, stop_check):
            return False
    return True


# ── 步骤 ────────────────────────────────────────────────────────────────────

def _open_event_page(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    tab_text: str,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str, Optional[str], Optional[List[Dict]], Optional[Any]]:
    """确保进入 F1「旅情事记」页面。返回 (ok, msg, state, results, rect)。"""
    popup_dismissed = 0
    attempt = 0
    while attempt < OPEN_ATTEMPTS:
        if _stopped(stop_check):
            return False, "用户停止", None, None, None
        state, rect, results = _frame_state(logger, hwnd, tab_text=tab_text)
        if not rect:
            return False, "游戏窗口不可用，无法打开旅情事记", None, None, None
        if state in ("event", "signin"):
            return True, "", state, results, rect
        if state == "reward":
            if popup_dismissed >= OPEN_ATTEMPTS:
                return False, "登录奖励浮层重复出现无法进入旅情事记", None, None, None
            popup_dismissed += 1
            logger.info("[%s] 打开旅情事记前发现「获得物品」浮层，先关闭", label)
            if _dismiss_reward_popup(logger, hwnd, label, stop_check) is False:
                return False, "登录奖励浮层无法关闭，无法打开旅情事记", None, None, None
            if not _sleep(0.8, stop_check):
                return False, "用户停止", None, None, None
            continue

        attempt += 1
        # 第 2 次若不在主世界（可能停在手机菜单/其它子页），先按 ESC 清一层再按 F1
        if attempt >= 2 and not _is_main_world(hwnd, scales, confidences):
            logger.info("[%s] 第 %s/%s 次：未见主世界特征，先按 ESC 返回一层", label, attempt, OPEN_ATTEMPTS)
            _press_escape(hwnd)
            if not _sleep(1.0, stop_check):
                return False, "用户停止", None, None, None
        logger.info("[%s] 第 %s/%s 次：按 F1 打开旅情事记", label, attempt, OPEN_ATTEMPTS)
        _press_f1(hwnd)

        end = time.time() + OPEN_WAIT_SEC
        while True:
            if _stopped(stop_check):
                return False, "用户停止", None, None, None
            if not _sleep(POLL_SEC, stop_check):
                return False, "用户停止", None, None, None
            state, rect, results = _frame_state(logger, hwnd, tab_text=tab_text)
            if state in ("event", "signin"):
                return True, "", state, results, rect
            if state == "reward":
                if _dismiss_reward_popup(logger, hwnd, label, stop_check) is False:
                    return False, "「获得物品」浮层无法关闭", None, None, None
                break
            if time.time() >= end:
                break

    return False, f"尝试 {OPEN_ATTEMPTS} 次仍未能打开 F1「旅情事记」页面", None, None, None


def _select_signin_tab(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    tab_text: str,
    results: Optional[List[Dict]],
    rect,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str, Optional[List[Dict]], Optional[Any]]:
    """在旅情事记左栏切换到「巡星之礼」。"""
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
        if state == "reward":
            if _dismiss_reward_popup(logger, hwnd, label, stop_check) is False:
                return False, "「获得物品」浮层无法关闭", None, None
            cur_results = None
            continue

        entry = _find_sidebar_text(cur_results, cur_rect, tab_text)
        if entry is None:
            return (
                False,
                f"旅情事记左栏未找到「{tab_text}」（可能已全部领完下架、活动未开启或改名）",
                None,
                None,
            )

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
            if state == "reward":
                if _dismiss_reward_popup(logger, hwnd, label, stop_check) is False:
                    return False, "「获得物品」浮层无法关闭", None, None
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
    """点「领取」后的落定状态机（防「获得物品」浮层晚到竞态）。"""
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
        if state == "reward":
            changed_since = None
            if _dismiss_reward_popup(logger, hwnd, label, stop_check) is False:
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
    """签到全部完成后关闭旅情事记回主世界（优先点右上 ×，兜底 ESC）。"""
    for attempt in range(1, CLOSE_MAX_ATTEMPTS + 1):
        if _stopped(stop_check):
            return
        state, rect, results = _frame_state(logger, hwnd, tab_text=tab_text)
        if not rect or state not in ("event", "signin", "reward"):
            return
        if state == "reward":
            _dismiss_reward_popup(logger, hwnd, label, stop_check)
        elif attempt == 1:
            close_xy = _find_close_button(results, rect)
            _click_point(logger, hwnd, close_xy, "旅情事记关闭「×」", label)
        else:
            _press_escape(hwnd)
            logger.info("[%s] 收尾：按 ESC 退出旅情事记（第 %s 次）", label, attempt)
        end = time.time() + CLOSE_WAIT_SEC
        while time.time() < end:
            if not _sleep(POLL_SEC, stop_check):
                return
            state, rect, _results = _frame_state(logger, hwnd, tab_text=tab_text)
            if not rect or state not in ("event", "signin", "reward"):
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
    """逐张点击「领取」并复核，直到没有「领取」或达到异常上限。"""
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
        if state == "reward":
            if _dismiss_reward_popup(logger, hwnd, label, stop_check) is False:
                return False, "「获得物品」浮层无法关闭"
            cur_results = None
            continue
        if state != "signin":
            return False, f"签到过程中离开了「{tab_text}」页面（当前={state or '未知'}）"

        cards = _card_buttons(cur_results, cur_rect)
        claimable = cards["claimable"]
        claimed = cards["claimed"]
        pending = cards["pending"]
        logger.info(
            "[%s] 当前卡片：已领取 %s / 领取 %s / 待签到 %s（目标 %s 天，本次已新领 %s 次）",
            label, len(claimed), len(claimable), len(pending), target_days, newly_claimed,
        )
        if not claimable:
            if not pending and len(claimed) >= target_days:
                return True, f"已领满 {len(claimed)}/{target_days} 天（本次新领 {newly_claimed} 次）"
            if pending:
                return False, (
                    f"仍有 {len(pending)} 天待签到（已领取 {len(claimed)}/{target_days} 天，"
                    f"本次新领 {newly_claimed} 次，下次批次继续）"
                )
            return False, (
                f"未领满 {len(claimed)}/{target_days} 天（本次新领 {newly_claimed} 次，"
                f"可能 OCR 漏识「已领取」，下次批次继续）"
            )

        if newly_claimed >= max_claims:
            return False, f"连续点击领取 {newly_claimed} 次后仍有「领取」（上限 {max_claims}），疑似状态未刷新"

        btn = claimable[0]
        if not _click_point(logger, hwnd, (btn.x, btn.y), f"「{btn.text}」", label):
            return False, "点击防护拒绝了点击「领取」（窗口不在前台或被遮挡）"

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
            logger.warning("[%s] 点击「领取」后状态未变化，重试一次", label)
            cur_results = settle_results
            cur_rect = settle_rect
            continue
        if outcome == NO_CHANGE:
            return False, f"点击「领取」@{btn.x},{btn.y} 后状态未变化，已停止"
        return False, "点击「领取」后无法确认回到签到页"


def claim_version_signin(
    logger: logging.Logger,
    hwnd: int,
    step: Dict[str, Any],
    *,
    scales=None,
    confidences=None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """执行崩铁版本七日签到（HSR_VERSION_SIGNIN 的最后一步）。

    step 字段（全部可选）：
    - log_label: 日志前缀（缺省「崩铁版本七日签到」）
    - tab_text: 旅情事记左栏入口名（缺省「巡星之礼」）
    - target_days: 视为领满的「已领取」天数（缺省 7）
    - max_claims: 单次最多领取点击次数（缺省 10）

    契约：scales / confidences / stop_check 为 keyword-only（对齐 _STYLE_STEP）。
    只有无「领取」、无「待签到」且 `claimed >= target_days` 才返回 True
    （上层据此写版本标记）；未领满或失败时不关闭旅情事记，保留真实画面给
    run_flow 失败取证。

    额外一支（2026-12-29）：旅情事记页上入口整个不在列表（连续 2 帧确认，
    见 `_signin_entry_absent`）时按「已领满下架 / 活动结束」处理——取证一次、
    关页面、返回 True，让门控写掉版本标记，不再每天空跑报 ❌。
    """
    label = str(step.get("log_label") or DEFAULT_LABEL).strip() or DEFAULT_LABEL
    tab_text = str(step.get("tab_text") or DEFAULT_TAB_TEXT).strip() or DEFAULT_TAB_TEXT
    target_days = max(1, int(step.get("target_days") or DEFAULT_TARGET_DAYS))
    max_claims = max(target_days, int(step.get("max_claims") or DEFAULT_MAX_CLAIMS))

    if _stopped(stop_check):
        return False, "用户停止"

    ok, msg, state, results, rect = _open_event_page(
        logger, hwnd, label, tab_text, scales, confidences, stop_check
    )
    if not ok:
        return False, msg

    if state != "signin":
        # 先问「入口是不是整个退场了」（已领满下架 / 活动结束）：是就当完成收口，
        # 否则照旧切页签（找不到入口再按原样诚实失败）。
        if _confirm_signin_entry_absent(logger, hwnd, tab_text, results, rect, stop_check):
            logger.warning(
                "[%s] 旅情事记左栏已无「%s」入口（整列上移一格、右侧也无该活动标题/卡片），"
                "判定为已领满下架或活动结束；取证后按完成处理（写版本标记，下次不再空跑）",
                label, tab_text,
            )
            capture_shop_evidence(
                logger, hwnd, flow_label=label, stage="入口缺失",
                summary=ABSENT_DETAIL, annotate=True,
            )
            _close_event_page(logger, hwnd, label, tab_text, stop_check)
            if _stopped(stop_check):
                return False, "用户停止 | " + ABSENT_DETAIL
            return True, ABSENT_DETAIL
        ok, msg, results, rect = _select_signin_tab(
            logger, hwnd, label, tab_text, results, rect, stop_check
        )
        if not ok:
            return False, msg

    if results is None or rect is None:
        return False, "未能读取签到页面状态"

    capture_shop_evidence(logger, hwnd, flow_label=label, stage="签到前")
    ok, detail = _claim_all(
        logger, hwnd, label, tab_text, target_days, max_claims, results, rect, stop_check
    )
    capture_shop_evidence(
        logger, hwnd, flow_label=label, stage="签到后", summary=detail, annotate=True
    )

    if ok:
        _close_event_page(logger, hwnd, label, tab_text, stop_check)
    else:
        # 失败 / 未领满时保留旅情事记现场给 run_flow 失败取证（同 nte_version_signin 口径）
        logger.info("[%s] 未领满或执行失败，保留现场给失败取证", label)
    if _stopped(stop_check):
        return False, "用户停止 | " + detail
    return ok, detail
