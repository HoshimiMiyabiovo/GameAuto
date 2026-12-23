# -*- coding: utf-8 -*-
"""白荆回廊·精神深潜「海域同游」每日首次免费单抽（2026-12-21 实机截图建模）。

流程：
1. 主界面底栏点「精神深潜」（OCR 优先，比例兜底）；
2. 确认进入抽卡页（双证据：顶栏「今日次数上限」或「返回」+ ≥2 抽卡页词）；
3. 左侧卡池列表滚到最底部（OCR 签名校验前后不变才停）；
4. 在左侧列表里选中最底下（y 最大）的「记忆烙痕」卡池；
5. 双证据确认右侧已是「海域同游」（标题「海域同游」+ 独有词「潜航一次/友情勋章/同游券/SR记忆烙痕」）；
6. 严格免费闸门：左侧单抽按钮区出现「潜航一次」（排除「十」）且有「每日首次免费」或「无消耗」才点击；
   - 无免费标记但「潜航一次」仍在 → 判定今日已抽过，返回 already 且绝不点击；
   - 严禁点击「潜航十次」，单抽按钮不做无文字比例盲点；
7. 动画界面点右上「SKIP」（OCR 优先；确认出现深潜动画文案时才允许比例兜底）；
8. 结果界面点底部居中「确认」；
9. 左上「返回」（兜底 ESC）回主界面。

防重复：task_key="daily_free_pull"，写入 WorkflowDB meta `baijing_daily_free_pull:<日期>`，
与 `daily_gift` 同口径（同日已 success/already 或 meta ok 直接跳过）。
"""
import logging
import time
from typing import Dict, List, Optional, Tuple

import pyautogui

from ..settings.paths import WORKFLOW_DB_PATH
from .baijing_common import (
    MAX_CLOSE_ATTEMPTS,
    SCROLL_POST_DELAY,
    _abs_region,
    _click_ratio,
    _dismiss_overlay,
    _ensure_window,
    _normalize_text,
    _ocr_best_match,
    _pick_result,
    _record_step_failure,
    _scene_results,
    _stopped,
    _wheel_post,
    _wheel_real,
)
from .baijing_flow import (
    _baijing_today_key,
    _focus_game_window,
    detect_baijing_main_ui,
)
from .baijing_scene import _ensure_main_ui
from .foreground_flow_runner import _pyautogui_click_guarded


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

# ── 实机截图比例（2026-12-21 用户提供 6 张 16:9 截图） ──
# 主界面底栏「精神深潜」：夹在「战术刻印」与「有猫零售」之间
GACHA_ENTRY_TEXTS = ("精神深潜",)
GACHA_ENTRY_REGION = (0.48, 0.87, 0.68, 1.00)
GACHA_ENTRY_FALLBACK = (0.573, 0.935)

# 抽卡页特征（双证据，防单关键词误判）
GACHA_TOP_LIMIT_MARKER = "今日次数上限"
GACHA_PAGE_AUX_MARKERS = ("同调者", "记忆烙痕", "共鸣一次", "潜航一次", "海域同游")

# 左侧卡池列表区域与滚动参数
GACHA_LIST_REGION = (0.03, 0.14, 0.19, 0.84)
GACHA_LIST_SCROLL_MAX = 8
GACHA_LIST_SCROLL_NOTCHES = -6
GACHA_BANNER_MEMORY_TEXTS = ("记忆烙痕",)
GACHA_BANNER_MIN_CONF = 0.50

# 目标卡池「海域同游」确认（右侧区域）
GACHA_TARGET_TITLE = ("海域同游",)
GACHA_TARGET_AUX_MARKERS = ("潜航一次", "友情勋章", "同游券", "SR记忆烙痕")
GACHA_TARGET_REGION = (0.45, 0.55, 1.00, 1.00)

# 免费单抽安全闸门：严格限定在左侧单抽按钮区，排除右侧「潜航十次」（x>=0.76）
GACHA_FREE_TAG_TEXTS = ("每日首次免费",)
GACHA_FREE_TAG_REGION = (0.48, 0.74, 0.78, 0.90)
GACHA_FREE_COST_TEXTS = ("无消耗",)
GACHA_FREE_PULL_BTN_TEXTS = ("潜航一次",)
GACHA_FREE_PULL_BTN_REGION = (0.52, 0.85, 0.76, 0.98)
GACHA_FREE_PULL_COST_REGION = (0.52, 0.85, 0.78, 0.99)
GACHA_FREE_PULL_EXCLUDE = ("十", "10")

# 抽卡动画 SKIP（右上角）与结果页「确认」（底部居中）
GACHA_ANIMATION_MARKERS = ("滑动轨迹", "开始深潜")
GACHA_SKIP_TEXTS = ("SKIP",)
GACHA_SKIP_REGION = (0.80, 0.00, 1.00, 0.15)
GACHA_SKIP_FALLBACK = (0.930, 0.055)
GACHA_CONFIRM_TEXTS = ("确认", "确定")
GACHA_CONFIRM_REGION = (0.35, 0.82, 0.65, 0.98)

# 抽卡页左上「返回」
GACHA_BACK_REGION = (0.00, 0.00, 0.20, 0.10)

# 选择卡池与整体尝试次数
GACHA_SELECT_MAX_ATTEMPTS = 2
GACHA_RESULT_TIMEOUT_SEC = 25.0


def _free_pull_meta_key() -> str:
    return f"baijing_daily_free_pull:{_baijing_today_key()}"


def _free_pull_marked_done() -> bool:
    """今日是否已经成功抽过「海域同游」免费单抽（task_meta 标记）。"""
    try:
        from ..storage.workflow_db import WorkflowDB

        return WorkflowDB(str(WORKFLOW_DB_PATH)).get_task_meta(_free_pull_meta_key()) == "ok"
    except Exception:  # noqa: BLE001 - meta 读失败按未完成处理，交页面免费闸门把关
        return False


def _mark_free_pull_done(logger: logging.Logger) -> None:
    try:
        from ..storage.workflow_db import WorkflowDB

        WorkflowDB(str(WORKFLOW_DB_PATH)).set_task_meta(_free_pull_meta_key(), "ok")
    except Exception as exc:  # noqa: BLE001 - 落盘失败不影响主流程结果返回
        logger.debug("[白荆回廊·免费抽] 写入免费抽 meta 失败（已忽略）: %s", exc)


def _today_free_pull_status() -> Optional[str]:
    """读今日 daily_progress 中 daily_free_pull 状态（独立 helper 便于测试打桩）。"""
    from .baijing_common import _baijing_task_status_today

    return _baijing_task_status_today("daily_free_pull")


def _in_abs_region(center, abs_region: Optional[Tuple[int, int, int, int]]) -> bool:
    if not center:
        return False
    if not abs_region:
        return True
    ax0, ay0, aw, ah = abs_region
    return ax0 <= center[0] <= ax0 + aw and ay0 <= center[1] <= ay0 + ah


def _gacha_page_confirmed(logger: logging.Logger, hwnd, results: List[Dict]) -> bool:
    """抽卡页双证据：顶栏「今日次数上限」+ 任意抽卡词，或「返回」+ ≥2 抽卡页词。"""
    if not results:
        return False
    texts = [_normalize_text(str(r.get("text") or "")) for r in results]
    aux_hits = {m for m in GACHA_PAGE_AUX_MARKERS if any(m in t for t in texts)}
    has_limit = any(GACHA_TOP_LIMIT_MARKER in t for t in texts)
    if has_limit and aux_hits:
        return True
    has_back = _pick_result(
        logger, hwnd, results, ("返回",), frac_region=GACHA_BACK_REGION, min_conf=0.5
    ) is not None
    return has_back and len(aux_hits) >= 2


def _sea_banner_confirmed(logger: logging.Logger, hwnd, results: List[Dict]) -> bool:
    """「海域同游」卡池页双证据：右下区标题「海域同游」AND ≥1 专属词。"""
    if not results:
        return False
    title_hit = _pick_result(
        logger,
        hwnd,
        results,
        GACHA_TARGET_TITLE,
        frac_region=GACHA_TARGET_REGION,
        min_conf=0.50,
    )
    if not title_hit:
        return False
    abs_region = _abs_region(hwnd, GACHA_TARGET_REGION)
    texts = [
        _normalize_text(str(r.get("text") or ""))
        for r in results
        if _in_abs_region(r.get("center"), abs_region)
    ]
    return any(
        _normalize_text(m) in t
        for m in GACHA_TARGET_AUX_MARKERS
        for t in texts
    )


def _list_region_signature(hwnd, results: List[Dict]) -> str:
    """左侧卡池列表 OCR 签名（含粗粒度 y 槽位，避免同名「记忆烙痕」位移看不出来）。"""
    abs_region = _abs_region(hwnd, GACHA_LIST_REGION)
    items = []
    for r in results or []:
        center = r.get("center")
        if not _in_abs_region(center, abs_region):
            continue
        tnorm = _normalize_text(str(r.get("text") or ""))
        if not tnorm:
            continue
        y_bucket = int(round(center[1] / 12.0)) if center else 0
        items.append((y_bucket, tnorm))
    items.sort()
    return "|".join(f"{y}:{t}" for y, t in items)


def _pick_bottom_memory_banner(hwnd, results: List[Dict]) -> Optional[Dict]:
    """在左侧卡池列表区域内挑选最底下（center[1] 最大）的「记忆烙痕」条目。"""
    abs_region = _abs_region(hwnd, GACHA_LIST_REGION)
    targets = [_normalize_text(t) for t in GACHA_BANNER_MEMORY_TEXTS]
    best = None
    best_y = -1
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < GACHA_BANNER_MIN_CONF:
            continue
        center = r.get("center")
        if not _in_abs_region(center, abs_region):
            continue
        tnorm = _normalize_text(str(r.get("text") or ""))
        if not tnorm or not any(t in tnorm for t in targets):
            continue
        if center[1] > best_y:
            best = r
            best_y = center[1]
    return best


def _scroll_banner_list_to_bottom(
    logger: logging.Logger,
    hwnd,
    stop_check=None,
    max_scrolls: int = GACHA_LIST_SCROLL_MAX,
) -> List[Dict]:
    """把左侧卡池列表滚到最底部，直到滚动后列表 OCR 签名不再变化。"""
    region = _abs_region(hwnd, GACHA_LIST_REGION)
    latest = _scene_results(logger, hwnd)
    if not region:
        return latest
    sx = region[0] + region[2] // 2
    sy = region[1] + region[3] // 2
    prev_sig = _list_region_signature(hwnd, latest)
    for idx in range(1, max_scrolls + 1):
        if _stopped(stop_check):
            break
        moved = False
        if _wheel_real(logger, hwnd, sx, sy, GACHA_LIST_SCROLL_NOTCHES):
            if not _sleep(SCROLL_POST_DELAY, stop_check):
                break
            fresh = _scene_results(logger, hwnd)
            fresh_sig = _list_region_signature(hwnd, fresh)
            if fresh_sig != prev_sig:
                latest, prev_sig = fresh, fresh_sig
                moved = True
                logger.info("[白荆回廊·免费抽] 左侧卡池列表下滚 #%s 生效", idx)
            else:
                logger.info("[白荆回廊·免费抽] 真实滚轮后左侧卡池列表无变化，尝试 PostMessage 兜底")
                if _wheel_post(logger, hwnd, sx, sy, GACHA_LIST_SCROLL_NOTCHES):
                    if not _sleep(SCROLL_POST_DELAY, stop_check):
                        break
                    fresh = _scene_results(logger, hwnd)
                    fresh_sig = _list_region_signature(hwnd, fresh)
                    if fresh_sig != prev_sig:
                        latest, prev_sig = fresh, fresh_sig
                        moved = True
                        logger.info("[白荆回廊·免费抽] PostMessage 滚轮下滚 #%s 生效", idx)
        elif _wheel_post(logger, hwnd, sx, sy, GACHA_LIST_SCROLL_NOTCHES):
            if not _sleep(SCROLL_POST_DELAY, stop_check):
                break
            fresh = _scene_results(logger, hwnd)
            fresh_sig = _list_region_signature(hwnd, fresh)
            if fresh_sig != prev_sig:
                latest, prev_sig = fresh, fresh_sig
                moved = True
                logger.info("[白荆回廊·免费抽] PostMessage 滚轮下滚 #%s 生效", idx)
        if not moved:
            logger.info("[白荆回廊·免费抽] 左侧卡池列表已到达底部（第 %s 轮无变化）", idx)
            break
    return latest


def _open_gacha_page(logger: logging.Logger, hwnd, stop_check=None, timeout: float = 8.0) -> bool:
    """主界面底栏点击「精神深潜」，等待抽卡页双证据确认。"""
    _focus_game_window(logger, hwnd)
    hit = _ocr_best_match(
        logger, GACHA_ENTRY_TEXTS, hwnd, frac_region=GACHA_ENTRY_REGION, min_conf=0.55
    )
    if hit:
        _pyautogui_click_guarded(*hit["center"])
        logger.info("[白荆回廊·免费抽] 点击「精神深潜」@ %s", hit["center"])
    else:
        _click_ratio(logger, hwnd, GACHA_ENTRY_FALLBACK, "「精神深潜」（比例兜底）")
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _stopped(stop_check):
            return False
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            return False
        if _gacha_page_confirmed(logger, hwnd, _scene_results(logger, hwnd)):
            logger.info("[白荆回廊·免费抽] 已确认进入精神深潜抽卡页")
            return True
        if not _sleep(1.0, stop_check):
            return False
    return False


def _select_bottom_sea_banner(logger: logging.Logger, hwnd, stop_check=None) -> Tuple[bool, List[Dict]]:
    """滚到底后点击最底下的「记忆烙痕」卡池，并双证据校验右侧为「海域同游」。"""
    results: List[Dict] = []
    for attempt in range(1, GACHA_SELECT_MAX_ATTEMPTS + 1):
        if _stopped(stop_check):
            return False, results
        results = _scroll_banner_list_to_bottom(logger, hwnd, stop_check=stop_check)
        if _sea_banner_confirmed(logger, hwnd, results):
            logger.info("[白荆回廊·免费抽] 右侧已在「海域同游」卡池")
            return True, results
        bottom = _pick_bottom_memory_banner(hwnd, results)
        if not bottom:
            logger.warning(
                "[白荆回廊·免费抽] 第 %s/%s 次：左侧卡池列表未找到「记忆烙痕」",
                attempt,
                GACHA_SELECT_MAX_ATTEMPTS,
            )
            continue
        _pyautogui_click_guarded(*bottom["center"])
        logger.info(
            "[白荆回廊·免费抽] 点击最底下「记忆烙痕」卡池 @ %s (%.2f)",
            bottom["center"],
            float(bottom.get("confidence") or 0.0),
        )
        if not _sleep(1.2, stop_check):
            return False, results
        fresh = _scene_results(logger, hwnd)
        if _sea_banner_confirmed(logger, hwnd, fresh):
            logger.info("[白荆回廊·免费抽] 已双证据确认进入「海域同游」卡池")
            return True, fresh
        logger.warning(
            "[白荆回廊·免费抽] 第 %s/%s 次：点击后右侧未确认是「海域同游」，重新确认底部",
            attempt,
            GACHA_SELECT_MAX_ATTEMPTS,
        )
        results = fresh
    return False, results


def _evaluate_free_single_pull(
    logger: logging.Logger, hwnd, results: List[Dict]
) -> Tuple[str, Optional[Dict]]:
    """严格评估当前帧是否允许执行免费单抽。

    返回 (state, button_hit):
      - ("ready", btn_hit)：确认在「海域同游」且存在「每日首次免费」或「无消耗」，且定位到左侧「潜航一次」；
      - ("already", None)：确认在「海域同游」且「潜航一次」仍在，但无「每日首次免费」也无「无消耗」；
      - ("unsafe", None)：未确认是「海域同游」，或按钮异常/找不到「潜航一次」（绝不盲点）。
    """
    if not _sea_banner_confirmed(logger, hwnd, results):
        return "unsafe", None
    pull_btn = _pick_result(
        logger,
        hwnd,
        results,
        GACHA_FREE_PULL_BTN_TEXTS,
        frac_region=GACHA_FREE_PULL_BTN_REGION,
        min_conf=0.50,
        exclude=GACHA_FREE_PULL_EXCLUDE,
    )
    free_tag = _pick_result(
        logger,
        hwnd,
        results,
        GACHA_FREE_TAG_TEXTS,
        frac_region=GACHA_FREE_TAG_REGION,
        min_conf=0.50,
    )
    free_cost = _pick_result(
        logger,
        hwnd,
        results,
        GACHA_FREE_COST_TEXTS,
        frac_region=GACHA_FREE_PULL_COST_REGION,
        min_conf=0.50,
    )
    if pull_btn and (free_tag or free_cost):
        logger.info(
            "[白荆回廊·免费抽] 免费闸门通过：tag=%r cost=%r btn=%r @ %s",
            free_tag.get("text") if free_tag else None,
            free_cost.get("text") if free_cost else None,
            pull_btn.get("text"),
            pull_btn.get("center"),
        )
        return "ready", pull_btn
    if pull_btn and not free_tag and not free_cost:
        logger.info("[白荆回廊·免费抽] 「海域同游」未见「每日首次免费」/「无消耗」，判定今日已抽过")
        return "already", None
    logger.warning(
        "[白荆回廊·免费抽] 未在安全区域定位到「潜航一次」(tag=%s, cost=%s)，拒绝盲点",
        bool(free_tag),
        bool(free_cost),
    )
    return "unsafe", None


def _pick_skip_hit(logger: logging.Logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """在右上区域大小写不敏感查找 SKIP 按钮。"""
    abs_region = _abs_region(hwnd, GACHA_SKIP_REGION)
    best = None
    best_conf = -1.0
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.45:
            continue
        if not _in_abs_region(r.get("center"), abs_region):
            continue
        tnorm = _normalize_text(str(r.get("text") or "")).upper()
        if "SKIP" in tnorm and conf > best_conf:
            best, best_conf = r, conf
    return best


def _wait_skip_and_confirm(
    logger: logging.Logger,
    hwnd,
    stop_check=None,
    timeout: float = GACHA_RESULT_TIMEOUT_SEC,
) -> bool:
    """抽卡点击后：点击右上「SKIP」跳过动画，再点击底部「确认」完成结算。"""
    skip_clicked = False
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _stopped(stop_check):
            return False
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            return False
        results = _scene_results(logger, hwnd)
        confirm = _pick_result(
            logger,
            hwnd,
            results,
            GACHA_CONFIRM_TEXTS,
            frac_region=GACHA_CONFIRM_REGION,
            min_conf=0.50,
            exact_only=True,
        )
        if confirm:
            _pyautogui_click_guarded(*confirm["center"])
            logger.info("[白荆回廊·免费抽] 点击结算「%s」@ %s", confirm["text"], confirm["center"])
            if not _sleep(1.5, stop_check):
                return False
            _dismiss_overlay(logger, hwnd)
            return True
        if not skip_clicked:
            skip_hit = _pick_skip_hit(logger, hwnd, results)
            if skip_hit:
                _pyautogui_click_guarded(*skip_hit["center"])
                logger.info("[白荆回廊·免费抽] 点击右上「SKIP」@ %s", skip_hit["center"])
                skip_clicked = True
                if not _sleep(1.2, stop_check):
                    return False
                continue
            anim_hit = _pick_result(
                logger, hwnd, results, GACHA_ANIMATION_MARKERS, min_conf=0.50
            )
            if anim_hit:
                _click_ratio(logger, hwnd, GACHA_SKIP_FALLBACK, "深潜动画「SKIP」（比例兜底）")
                skip_clicked = True
                if not _sleep(1.2, stop_check):
                    return False
                continue
        if not _sleep(0.8, stop_check):
            return False
    logger.warning("[白荆回廊·免费抽] 等待结算「确认」超时（skip_clicked=%s）", skip_clicked)
    return False


def _leave_gacha_page(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """抽卡页返回主界面（左上「返回」→ ESC），返回是否已回主界面。"""
    for attempt in range(1, MAX_CLOSE_ATTEMPTS + 1):
        if _stopped(stop_check):
            return False
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            return False
        _dismiss_overlay(logger, hwnd)
        ok, _ = detect_baijing_main_ui(logger, hwnd, budget_sec=2.0)
        if ok:
            logger.info("[白荆回廊·免费抽] 已从精神深潜返回主界面")
            return True
        back = _ocr_best_match(
            logger, ("返回",), hwnd, frac_region=GACHA_BACK_REGION, min_conf=0.55
        )
        if back:
            _pyautogui_click_guarded(*back["center"])
            logger.info("[白荆回廊·免费抽] 点击抽卡页「返回」@ %s", back["center"])
        else:
            _focus_game_window(logger, hwnd)
            pyautogui.press("escape")
            logger.info("[白荆回廊·免费抽] 按 ESC 退出抽卡页 (#%s/%s)", attempt, MAX_CLOSE_ATTEMPTS)
        if not _sleep(1.5, stop_check):
            return False
    ok, _ = detect_baijing_main_ui(logger, hwnd, budget_sec=2.0)
    if not ok:
        logger.warning("[白荆回廊·免费抽] 多次尝试后仍未从精神深潜回到主界面")
    return ok


def run_baijing_free_pull(logger: logging.Logger, hwnd, stop_check=None) -> Dict:
    """执行白荆回廊「精神深潜」最底部「海域同游」每日首次免费单抽。

    返回 {"status", "pulled", "detail"}：
      - status="success" / pulled=True：完成每日免费单抽并点「确认」；
      - status="already"：今日已抽过（进度记录/meta 或页面无免费标记）；
      - status="skipped" / "failed"：原因见 detail。
    """
    result = {"status": "skipped", "pulled": False, "detail": ""}
    if _stopped(stop_check):
        result["detail"] = "用户停止"
        return result
    hwnd = _ensure_window(logger, hwnd)
    if not hwnd:
        result.update(status="failed", detail="未找到游戏窗口")
        return result

    prev = _today_free_pull_status()
    if prev in ("success", "already") or _free_pull_marked_done():
        result.update(status="already", detail="今日已抽取（进度记录/meta）")
        logger.info("[白荆回廊·免费抽] %s，跳过精神深潜", result["detail"])
        return result

    if not _ensure_main_ui(logger, hwnd, stop_check=stop_check):
        result.update(status="skipped", detail="多次尝试仍未回到主界面，跳过精神深潜")
        logger.info("[白荆回廊·免费抽] %s", result["detail"])
        return result

    if not _open_gacha_page(logger, hwnd, stop_check=stop_check):
        result.update(status="failed", detail="未进入精神深潜抽卡页")
        _record_step_failure(logger, hwnd, "精神深潜免费单抽", result["detail"])
        _leave_gacha_page(logger, hwnd, stop_check=stop_check)
        return result

    ok, frame = _select_bottom_sea_banner(logger, hwnd, stop_check=stop_check)
    if not ok:
        result.update(status="failed", detail="未定位到最底下「海域同游」记忆烙痕卡池")
        _record_step_failure(logger, hwnd, "精神深潜免费单抽", result["detail"], ocr_results=frame)
        _leave_gacha_page(logger, hwnd, stop_check=stop_check)
        return result

    state, pull_btn = _evaluate_free_single_pull(logger, hwnd, frame)
    if state == "already":
        _mark_free_pull_done(logger)
        result.update(status="already", detail="今日已抽取（页面无免费标记）")
        _leave_gacha_page(logger, hwnd, stop_check=stop_check)
        return result
    if state != "ready" or not pull_btn:
        result.update(status="failed", detail="未通过「海域同游」免费单抽安全闸门，拒绝点击")
        _record_step_failure(logger, hwnd, "精神深潜免费单抽", result["detail"], ocr_results=frame)
        _leave_gacha_page(logger, hwnd, stop_check=stop_check)
        return result

    _pyautogui_click_guarded(*pull_btn["center"])
    logger.info("[白荆回廊·免费抽] 点击「潜航一次」（每日首次免费）@ %s", pull_btn["center"])
    if not _sleep(1.5, stop_check):
        result['detail'] = '用户停止'
        return result

    confirmed = _wait_skip_and_confirm(logger, hwnd, stop_check=stop_check)
    _leave_gacha_page(logger, hwnd, stop_check=stop_check)
    if confirmed:
        _mark_free_pull_done(logger)
        result.update(status="success", pulled=True, detail="已完成「海域同游」每日首次免费单抽")
        logger.info("[白荆回廊·免费抽] %s", result["detail"])
        return result

    result.update(status="failed", detail="已点击免费单抽，但未确认结算「确认」按钮")
    _record_step_failure(logger, hwnd, "精神深潜免费单抽", result["detail"])
    return result
