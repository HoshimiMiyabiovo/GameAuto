# -*- coding: utf-8 -*-
"""白荆回廊·每日领取邮件（2026-12-27 实机截图建模）。

职责：主界面左上角邮件入口 → 邮件面板 → 「全部签收」/「签收」→ 关闭面板回主界面；
独立落库 `daily_mail`，供 `baijing_daily.run_baijing_daily_vision_flow` 调用。

数据流：`run_baijing_daily_vision_flow` 在精神深潜免费单抽之后调用 `claim_daily_mail`；
收尾复用 `baijing_scene._ensure_main_ui`（场景登记表已登记「邮件/公告面板」退出规则）。

不变量与坑：
- 入口图标没有文字：模板 `白荆回廊-邮件入口.png` 只裁图标下半区（1919x1079 实机帧
  (140,47)-(235,91)，95x44），完全避开右上角红点——红点数字/有无都不影响匹配；命中后
  按窗宽上移回图标正中，模板未命中才走导航比例兜底 (0.095, 0.047)。
- 邮件面板判据复用 `baijing_scene._mail_panel_hit`（≥2 个独占词，页面判定铁律）。
- 待签收态 = 列表出现「待签收」或右侧蓝色「签收」按钮（整词精确，排除「已签收/
  全部签收」）；领完态 = 「已签收」且无待签收证据（#456 实帧蓝色按钮已变「删除」）。
- **领奖动作禁止盲点**（06-robustness A 类）：只点 OCR 命中的「全部签收」或「签收」；
  两者都没识别到但有待签收证据时，落失败取证，绝不按写死比例坐标硬点。
- 点击后可能弹「点击屏幕继续」等奖励层，先消遮挡再复核邮件面板；收尾统一
  `_ensure_main_ui`（邮件面板右上 X 的退出规则在 `baijing_scene` 登记表里）。
"""
import logging
import time
from typing import Dict, List, Optional, Tuple

from ..settings.paths import TEMPLATES_DIR
from .baijing_common import (
    _capture_daily_list_snapshot,
    _click_ratio,
    _dismiss_overlay,
    _ensure_window,
    _normalize_text,
    _pick_result,
    _record_step_failure,
    _scene_results,
    _stopped,
    _template_center,
)
from .baijing_core import (
    _focus_game_window,
    _window_region,
    detect_baijing_main_ui,
)
from .baijing_scene import _ensure_main_ui, _mail_panel_hit
from .foreground_flow_runner import _pyautogui_click_guarded


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


# ── 入口图标（主界面左上角功能图标行第 2 个，设置(0.052) / 邮件(0.095) / 好友(0.138)）──
# 模板 1920 参考分辨率裁剪：1919x1079 实机帧 (140,47)-(235,91)，只含图标下半区，完全避开
# 右上角红点（红点 bbox 196..227, 15..45）。实测有红点 conf=1.000、无红点 0.995、
# 红点加宽到 172..232 时 0.920；整图次峰仅 0.60，邮件面板帧 0.79（<0.82 阈值不误触）。
MAIL_ENTRY_TEMPLATE = str(TEMPLATES_DIR / "白荆回廊-邮件入口.png")
MAIL_ENTRY_REGION = (0.06, 0.00, 0.125, 0.10)   # 只框第 2 个图标，右界避开好友图标
MAIL_ENTRY_FALLBACK = (0.095, 0.047)             # 既有实测比例（导航入口比例兜底）
# 模板中心 (187.5, 69) 比图标中心 (186, 49) 低约 20px；命中后按窗宽上移点到图标正中。
MAIL_ENTRY_TEMPLATE_UP_RATIO = 0.0104

MAIL_OPEN_ATTEMPTS = 2
MAIL_OPEN_TIMEOUT_SEC = 8.0

# ── 邮件面板判定与领取控件（1919x1079 实机帧实测） ──
# 待签收列表项 `[待签收]12月24日更新结束通知`；领完变「已签收」。
MAIL_PENDING_TEXTS = ("待签收",)
MAIL_SIGNED_TEXTS = ("已签收",)
MAIL_CLAIM_ALL_TEXTS = ("全部签收",)
# 「全部签收」白色按钮 bbox (388,794)-(695,867) → 中心 (542,830)
MAIL_CLAIM_ALL_REGION = (0.20, 0.70, 0.39, 0.86)
# 右侧详情蓝钮「签收」bbox (1541,782)-(1762,855) → 中心 (1651,818)；已签收后变「删除」
MAIL_SIGN_BTN_TEXTS = ("签收",)
MAIL_SIGN_BTN_REGION = (0.78, 0.70, 0.94, 0.82)
MAIL_DELETE_BTN_TEXTS = ("删除",)

MAIL_CLAIM_MAX_ROUNDS = 2
MAIL_SETTLE_TIMEOUT_SEC = 8.0
MAIL_POLL_INTERVAL_SEC = 1.0
# 点击全部签收后若弹确认/奖励弹窗，只认弹窗中部区域里的精确「确认/确定」按钮
MAIL_POPUP_CONFIRM_REGION = (0.20, 0.30, 0.80, 0.95)


def _mail_texts(results: Optional[List[Dict]], min_conf: float = 0.5) -> List[str]:
    """当帧 OCR 文本（置信度过滤 + 归一化），用于「待签收/已签收」状态词判定。"""
    out: List[str] = []
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < min_conf:
            continue
        t = _normalize_text(str(r.get("text") or ""))
        if t:
            out.append(t)
    return out


def _scan_mail_state(logger: logging.Logger, hwnd, results: List[Dict]) -> Dict:
    """解析邮件面板当前状态（只读，不点击）。

    返回 dict：
      panel_hit  : `_mail_panel_hit` 的命中 dict / None
      pending    : 是否存在待签收证据（列表「待签收」或右侧精确「签收」按钮）
      signed     : 是否出现已签收凭据（「已签收」或右侧按钮已变「删除」）
      claim_all  : OCR 命中的「全部签收」按钮 / None
      sign_btn   : OCR 命中的右侧「签收」按钮（整词精确，排除「已签收/全部签收」）/ None
      delete_btn : OCR 命中的右侧「删除」按钮 / None
      pending_items / signed_items : 命中的归一化文字列表
    """
    texts = _mail_texts(results)
    pending_items = [t for t in texts if any(m in t for m in MAIL_PENDING_TEXTS)]
    signed_items = [t for t in texts if any(m in t for m in MAIL_SIGNED_TEXTS)]
    # exact_only：`_pick_result` 的反向子串规则会让「签收」命中「全部签收/已签收」，
    # 所以「全部签收」和右侧「签收」按钮都必须整词精确命中。
    claim_all = _pick_result(
        logger,
        hwnd,
        results,
        MAIL_CLAIM_ALL_TEXTS,
        frac_region=MAIL_CLAIM_ALL_REGION,
        min_conf=0.55,
        exact_only=True,
    )
    sign_btn = _pick_result(
        logger,
        hwnd,
        results,
        MAIL_SIGN_BTN_TEXTS,
        frac_region=MAIL_SIGN_BTN_REGION,
        min_conf=0.55,
        exact_only=True,
        exclude=("已", "待", "全部"),
    )
    delete_btn = _pick_result(
        logger,
        hwnd,
        results,
        MAIL_DELETE_BTN_TEXTS,
        frac_region=MAIL_SIGN_BTN_REGION,
        min_conf=0.55,
        exact_only=True,
    )
    pending = bool(pending_items) or sign_btn is not None
    signed = bool(signed_items) or delete_btn is not None
    return {
        "panel_hit": _mail_panel_hit(logger, hwnd, results),
        "pending": pending,
        "signed": signed,
        "claim_all": claim_all,
        "sign_btn": sign_btn,
        "delete_btn": delete_btn,
        "pending_items": pending_items,
        "signed_items": signed_items,
    }


def _pick_mail_action(state: Dict) -> Optional[Dict]:
    """优先点「全部签收」（一次领完），未识别时才退回右侧精确「签收」按钮。"""
    return state.get("claim_all") or state.get("sign_btn")


def _open_mail_panel(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """主界面点击左上角邮件入口进邮件面板（模板优先 → 导航比例兜底，最多重试 2 次）。"""
    hwnd = _ensure_window(logger, hwnd)
    if not hwnd:
        return False
    for attempt in range(1, MAIL_OPEN_ATTEMPTS + 1):
        if _stopped(stop_check):
            return False
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            return False
        _focus_game_window(logger, hwnd)
        _dismiss_overlay(logger, hwnd)
        center = _template_center(
            logger,
            hwnd,
            MAIL_ENTRY_TEMPLATE,
            frac_region=MAIL_ENTRY_REGION,
            threshold=0.82,
        )
        if center:
            win = _window_region(hwnd)
            click = center
            if win:
                dy = int(round(MAIL_ENTRY_TEMPLATE_UP_RATIO * win[2]))
                click = (center[0], center[1] - dy)
            _pyautogui_click_guarded(*click)
            logger.info("[白荆回廊·邮件] 点击邮件入口图标（模板）@ %s", click)
        else:
            _click_ratio(
                logger, hwnd, MAIL_ENTRY_FALLBACK, "「邮件」入口图标（比例兜底）"
            )
        if not _sleep(1.5, stop_check):
            return False
        # 轮询邮件面板判据（≥2 独占词），不做单词 OCR 判页
        deadline = time.time() + MAIL_OPEN_TIMEOUT_SEC
        while time.time() < deadline:
            if _stopped(stop_check):
                return False
            hwnd = _ensure_window(logger, hwnd)
            if not hwnd:
                return False
            results = _scene_results(logger, hwnd)
            if _mail_panel_hit(logger, hwnd, results):
                logger.info("[白荆回廊·邮件] 已进入邮件面板")
                return True
            # 可能弹出「新物品已存入」遮挡层：先消掉再看一眼
            cont = _pick_result(
                logger, hwnd, results, ("点击屏幕继续",), min_conf=0.55
            )
            if cont:
                _pyautogui_click_guarded(*cont["center"])
                logger.info(
                    "[白荆回廊·邮件] 点击「点击屏幕继续」@ %s", cont["center"]
                )
                if not _sleep(0.8, stop_check):
                    return False
                continue
            if _dismiss_overlay(logger, hwnd):
                if not _sleep(0.8, stop_check):
                    return False
                continue
            if not _sleep(MAIL_POLL_INTERVAL_SEC, stop_check):
                return False
        logger.warning(
            "[白荆回廊·邮件] 第 %s/%s 次点击邮件入口后未确认进入邮件面板",
            attempt,
            MAIL_OPEN_ATTEMPTS,
        )
    return False


def _wait_mail_claimed(
    logger: logging.Logger,
    hwnd,
    stop_check=None,
    timeout: float = MAIL_SETTLE_TIMEOUT_SEC,
) -> Tuple[str, List[Dict]]:
    """点击签收后等待落定：消掉奖励提示，复核邮件面板已无待签收证据。

    返回 (state, last_results)：
      - "claimed"      : 邮件面板在屏且已无待签收证据；
      - "panel_closed" : 点击后回到主界面（视为签收完成，面板已关）；
      - "still_pending": 超时仍看到待签收证据；
      - "lost_window"  : 窗口丢失；
      - "stopped"      : 用户停止。
    """
    deadline = time.time() + timeout
    last_results: List[Dict] = []
    while time.time() < deadline:
        if _stopped(stop_check):
            return "stopped", last_results
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            return "lost_window", last_results
        results = _scene_results(logger, hwnd)
        last_results = results
        # 先查弹窗按钮再判邮件面板：弹窗半透明时底层「清理已读/全部签收」仍可能被 OCR
        # 读到，若先判面板会把确认框当成「无待签收」假成功。
        cont = _pick_result(logger, hwnd, results, ("点击屏幕继续",), min_conf=0.55)
        if cont:
            _pyautogui_click_guarded(*cont["center"])
            logger.info("[白荆回廊·邮件] 点击「点击屏幕继续」@ %s", cont["center"])
            if not _sleep(0.8, stop_check):
                return "stopped", last_results
            continue
        confirm = _pick_result(
            logger,
            hwnd,
            results,
            ("确认", "确定"),
            frac_region=MAIL_POPUP_CONFIRM_REGION,
            min_conf=0.65,
            exact_only=True,
            exclude=("取消",),
        )
        if confirm:
            _pyautogui_click_guarded(*confirm["center"])
            logger.info(
                "[白荆回廊·邮件] 点击弹窗「%s」@ %s", confirm["text"], confirm["center"]
            )
            if not _sleep(0.8, stop_check):
                return "stopped", last_results
            continue
        state = _scan_mail_state(logger, hwnd, results)
        if state["panel_hit"]:
            if not state["pending"]:
                return "claimed", results
            # 动画/延迟或模板类浮层：先消遮挡，再等下一轮复核
            if _dismiss_overlay(logger, hwnd):
                if not _sleep(0.8, stop_check):
                    return "stopped", last_results
                continue
            if not _sleep(MAIL_POLL_INTERVAL_SEC, stop_check):
                return "stopped", last_results
            continue
        if detect_baijing_main_ui(logger, hwnd, budget_sec=1.0)[0]:
            return "panel_closed", results
        if _dismiss_overlay(logger, hwnd):
            if not _sleep(0.8, stop_check):
                return "stopped", last_results
            continue
        if not _sleep(MAIL_POLL_INTERVAL_SEC, stop_check):
            return "stopped", last_results
    return "still_pending", last_results


def _fail_claim(
    out: Dict,
    logger: logging.Logger,
    hwnd,
    detail: str,
    results: Optional[List[Dict]],
) -> None:
    """把签收轮次标记为失败并落结构化取证（拒绝盲点/未确认成功共用）。"""
    out.update(
        status="failed",
        claimed=False,
        detail=detail,
        failure_detail=detail,
        failure_recorded=True,
    )
    _record_step_failure(logger, hwnd, "领取邮件", detail, ocr_results=results)
    logger.warning("[白荆回廊·邮件] %s", detail)


def _claim_mail_rounds(
    logger: logging.Logger,
    hwnd,
    state: Dict,
    results: List[Dict],
    stop_check=None,
) -> Dict:
    """在已确认的邮件面板上执行最多 MAIL_CLAIM_MAX_ROUNDS 轮签收并复核。"""
    out = {
        "status": "failed",
        "claimed": False,
        "detail": "",
        "failure_detail": "",
        "failure_recorded": False,
        "stopped": False,
        "results": results,
    }
    clicked_label = ""
    for rnd in range(1, MAIL_CLAIM_MAX_ROUNDS + 1):
        if _stopped(stop_check):
            out.update(stopped=True, detail="用户停止")
            return out
        if not state["panel_hit"]:
            _fail_claim(out, logger, hwnd, "待签收状态下邮件面板不在屏", results)
            return out
        action = _pick_mail_action(state)
        if not action:
            _fail_claim(
                out,
                logger,
                hwnd,
                "存在待签收邮件但未识别到「全部签收」/「签收」按钮（拒绝盲点）",
                results,
            )
            return out
        clicked_label = str(action.get("text") or "").strip() or (
            "全部签收" if state.get("claim_all") is action else "签收"
        )
        _pyautogui_click_guarded(*action["center"])
        logger.info(
            "[白荆回廊·邮件] 第 %s/%s 轮点击「%s」@ %s",
            rnd,
            MAIL_CLAIM_MAX_ROUNDS,
            clicked_label,
            action["center"],
        )
        if not _sleep(1.5, stop_check):
            out.update(stopped=True, detail="用户停止")
            return out
        outcome, fresh = _wait_mail_claimed(logger, hwnd, stop_check=stop_check)
        if outcome in ("claimed", "panel_closed"):
            detail = f"已点击「{clicked_label}」领取邮件"
            if outcome == "panel_closed":
                detail += "（邮件面板已关闭）"
            out.update(
                status="success", claimed=True, detail=detail, results=fresh or results
            )
            logger.info("[白荆回廊·邮件] %s", detail)
            return out
        if outcome == "stopped":
            out.update(stopped=True, detail="用户停止")
            return out
        if outcome == "lost_window":
            _fail_claim(out, logger, hwnd, "领取过程中游戏窗口丢失", fresh or results)
            return out
        # still_pending / 超时：用最新一帧准备下一轮重试
        results = fresh or results
        state = _scan_mail_state(logger, hwnd, results)
        out["results"] = results
        if state["panel_hit"] and not state["pending"]:
            detail = f"已点击「{clicked_label}」领取邮件"
            out.update(status="success", claimed=True, detail=detail)
            logger.info("[白荆回廊·邮件] %s", detail)
            return out
        logger.warning(
            "[白荆回廊·邮件] 第 %s/%s 轮点击「%s」后仍有待签收证据，%s",
            rnd,
            MAIL_CLAIM_MAX_ROUNDS,
            clicked_label,
            "重试" if rnd < MAIL_CLAIM_MAX_ROUNDS else "停止重试",
        )
    _fail_claim(
        out,
        logger,
        hwnd,
        f"点击「{clicked_label or '签收'}」后仍未确认签收成功",
        results,
    )
    return out


def _finish_mail_result(
    logger: logging.Logger, hwnd, result: Dict, stop_check=None
) -> Dict:
    """收尾：回主界面（邮件面板 X 走场景登记表）并打印最终结果。"""
    if not _stopped(stop_check):
        result["returned_main"] = _ensure_main_ui(logger, hwnd, stop_check=stop_check)
        if not result["returned_main"]:
            logger.warning("[白荆回廊·邮件] 领取收尾后未能确认回到主界面（后续步骤会自行恢复）")
    logger.info(
        "[白荆回廊·邮件] 结果 %s：%s，回主界面=%s",
        result["status"],
        result["detail"],
        result["returned_main"],
    )
    return result


def claim_daily_mail(logger: logging.Logger, hwnd, stop_check=None) -> Dict:
    """白荆回廊·每日领取邮件（主界面左上角邮件入口 → 全部签收/签收 → 关闭回主界面）。

    返回 {"status", "claimed", "detail", "returned_main"}：
      - status="success" / claimed=True：本次已签收邮件并确认面板无待签收证据；
      - status="already" / claimed=False：邮件面板里没有待签收邮件；
      - status="failed"：未进入邮件面板 / 有待签收但识别不到签收按钮 / 点击后未确认成功；
      - status="skipped"：用户停止或未能回到主界面。
    """
    result = {"status": "skipped", "claimed": False, "detail": "", "returned_main": False}
    if _stopped(stop_check):
        result["detail"] = "用户停止"
        return result
    hwnd = _ensure_window(logger, hwnd)
    if not hwnd:
        result.update(status="failed", detail="未找到游戏窗口")
        return result
    if not _ensure_main_ui(logger, hwnd, stop_check=stop_check):
        result.update(status="skipped", detail="多次尝试仍未回到主界面，跳过领取邮件")
        logger.info("[白荆回廊·邮件] %s", result["detail"])
        return result

    if not _open_mail_panel(logger, hwnd, stop_check=stop_check):
        if _stopped(stop_check):
            result["detail"] = "用户停止"
            return result
        result.update(status="failed", detail="点击邮件入口后未进入邮件面板")
        _record_step_failure(logger, hwnd, "领取邮件", result["detail"])
        logger.warning("[白荆回廊·邮件] %s", result["detail"])
        return _finish_mail_result(logger, hwnd, result, stop_check=stop_check)

    _capture_daily_list_snapshot(logger, hwnd, prefix="mail_panel")

    results = _scene_results(logger, hwnd)
    state = _scan_mail_state(logger, hwnd, results)
    if not state["panel_hit"]:
        # 刚确认进页后极短闪断（动画/加载）：再取一帧复核
        results = _scene_results(logger, hwnd)
        state = _scan_mail_state(logger, hwnd, results)
    if not state["panel_hit"]:
        result.update(status="failed", detail="进入邮件面板后未确认面板特征")
        _record_step_failure(
            logger, hwnd, "领取邮件", result["detail"], ocr_results=results
        )
        logger.warning("[白荆回廊·邮件] %s", result["detail"])
        return _finish_mail_result(logger, hwnd, result, stop_check=stop_check)

    if not state["pending"]:
        detail = (
            "邮件面板无待签收邮件（已签收/无附件）"
            if state["signed"]
            else "邮件面板无待签收邮件"
        )
        result.update(status="already", claimed=False, detail=detail)
        logger.info("[白荆回廊·邮件] %s", detail)
        return _finish_mail_result(logger, hwnd, result, stop_check=stop_check)

    outcome = _claim_mail_rounds(logger, hwnd, state, results, stop_check=stop_check)
    if outcome["stopped"]:
        result["detail"] = "用户停止"
        return result
    result.update(
        status=outcome["status"],
        claimed=outcome["claimed"],
        detail=outcome["detail"],
    )
    return _finish_mail_result(logger, hwnd, result, stop_check=stop_check)
