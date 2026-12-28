"""白荆回廊「周常」一键领取回归测试（2026-12-21）。

纯 mock，不连游戏。覆盖：
  1. _on_weekly_tab：实帧「累计活跃度·周」命中；日常页「累计活跃度」/叶脉页/低置信度/空帧不误命中
  2. _claim_weekly_rewards：
     - 已在周常页 → 直接找「一键领取」点击并关弹窗
     - 日常页出发 → OCR 命中「周常」tab → 确认周常页 → 点「一键领取」→ 不走比例兜底
     - OCR 未命中「周常」tab → 走比例兜底进入周常页 → 点「一键领取」
     - 两种方式都未进入周常页 → 绝不点击「一键领取」，返回 False
     - 已在周常页但无「一键领取」按钮 → 正常返回 True 且不点击
     - 两阶段领取（先领任务再领里程碑）：点击后按钮消失即停止，常亮时最多点 WEEKLY_CLAIM_MAX_ROUNDS 次
     - 任务面板未打开 / 用户停止 → 返回 False 且不点击
  3. _ensure_daily_tab：停在周常页（「累计活跃度·周」）时不会被误判为日常页，会点击「日常」tab 切换
  4. run_baijing_daily_vision_flow 接线：日常处理完 → 周常 → 叶脉联结，并记录 weekly_claimed 到 extra
"""

import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_daily as bdaily  # noqa: E402
import game_auto.runtime.baijing_task_handlers as bhandlers  # noqa: E402
import game_auto.runtime.baijing_tasklist as btasklist  # noqa: E402

LOG = logging.getLogger("test_baijing_weekly_claim")
FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class _NoSleep:
    @staticmethod
    def sleep(_s):
        pass

    @staticmethod
    def time():
        return 0.0


def test_on_weekly_tab():
    print("[1] _on_weekly_tab 页面判据（正向子串，不与日常页串页）")
    weekly_frame = [
        {"text": "主线指引", "center": (207, 277), "confidence": 1.00},
        {"text": "日常", "center": (206, 384), "confidence": 1.00},
        {"text": "周常", "center": (205, 490), "confidence": 1.00},
        {"text": "累计活跃度·周", "center": (586, 356), "confidence": 1.00},
        {"text": "一键领取", "center": (1717, 842), "confidence": 1.00},
    ]
    daily_frame = [
        {"text": "主线指引", "center": (207, 277), "confidence": 1.00},
        {"text": "日常", "center": (206, 384), "confidence": 1.00},
        {"text": "累计活跃度", "center": (586, 356), "confidence": 1.00},
        {"text": "一键领取", "center": (1717, 842), "confidence": 1.00},
    ]
    leaf_frame = [
        {"text": "任务总览", "center": (736, 856), "confidence": 0.99},
        {"text": "本日任务", "center": (440, 329), "confidence": 0.99},
        {"text": "全部领取", "center": (1360, 859), "confidence": 0.99},
    ]
    low_conf_frame = [
        {"text": "累计活跃度·周", "center": (586, 356), "confidence": 0.40},
    ]
    no_dot_frame = [
        {"text": "累计活跃度周", "center": (586, 356), "confidence": 0.90},
    ]
    for label, frame, expected in (
        ("实帧「累计活跃度·周」命中", weekly_frame, True),
        ("去间隔点「累计活跃度周」命中", no_dot_frame, True),
        ("日常页「累计活跃度」不误命中", daily_frame, False),
        ("叶脉页不误命中", leaf_frame, False),
        ("低置信度不误命中", low_conf_frame, False),
        ("空帧不误命中", [], False),
    ):
        with mock.patch.object(bhandlers, "ocr_window_content", return_value=frame):
            got = bhandlers._on_weekly_tab(LOG, 12345)
        check(label, got is expected, got)


def _run_claim(
    *,
    panel_open=True,
    on_weekly_seq=(False, True),
    ocr_tab=None,
    claim_seq=None,
    stop_check=None,
):
    clicks = []
    dismisses = []
    on_iter = iter(on_weekly_seq)
    last_on = on_weekly_seq[-1] if on_weekly_seq else False
    claim_iter = iter(claim_seq if claim_seq is not None else [])
    last_claim = claim_seq[-1] if claim_seq else None

    def fake_on(_logger, _hwnd):
        nonlocal last_on
        try:
            last_on = next(on_iter)
        except StopIteration:
            pass
        return last_on

    def fake_wait(_logger, _hwnd, timeout=8.0, stop_check=None):
        return fake_on(_logger, _hwnd)

    def fake_ocr(_logger, texts, _hwnd, **kwargs):
        if tuple(texts) == tuple(bhandlers.WEEKLY_TAB_TEXTS):
            check_region = kwargs.get("frac_region")
            if check_region != bhandlers.WEEKLY_TAB_REGION:
                raise AssertionError(f"周常 tab 区域错误: {check_region}")
            return ocr_tab
        if tuple(texts) == tuple(bhandlers.CLAIM_ALL_TEXTS):
            if kwargs.get("frac_region") != bhandlers.WEEKLY_CLAIM_ALL_REGION:
                raise AssertionError(f"一键领取区域错误: {kwargs.get('frac_region')}")
            if "已领取" not in tuple(kwargs.get("exclude") or ()):
                raise AssertionError("一键领取未排除「已领取」")
            try:
                return next(claim_iter)
            except StopIteration:
                return last_claim
        return None

    with (
        mock.patch.object(bhandlers, "time", _NoSleep),
        mock.patch.object(bhandlers, "_ensure_window", return_value=12345),
        mock.patch.object(bhandlers, "_ensure_task_list_open", return_value=panel_open),
        mock.patch.object(bhandlers, "_on_weekly_tab", side_effect=fake_on),
        mock.patch.object(bhandlers, "_wait_weekly_tab", side_effect=fake_wait),
        mock.patch.object(bhandlers, "_ocr_best_match", side_effect=fake_ocr),
        mock.patch.object(
            bhandlers,
            "_pyautogui_click_guarded",
            side_effect=lambda x, y, *a, **k: clicks.append(("click", (x, y))),
        ),
        mock.patch.object(
            bhandlers,
            "_click_ratio",
            side_effect=lambda _l, _h, ratio, label="": clicks.append(("ratio", ratio)),
        ),
        mock.patch.object(
            bhandlers,
            "_dismiss_overlay",
            side_effect=lambda _l, _h: dismisses.append(True) or False,
        ),
    ):
        ok = bhandlers._claim_weekly_rewards(LOG, 12345, stop_check=stop_check)
    return ok, clicks, dismisses


def test_claim_weekly_rewards():
    print("[2] _claim_weekly_rewards 状态机")

    # 2.1 OCR 命中周常 tab → 点击「一键领取」→ 不走比例兜底
    ok, clicks, dismisses = _run_claim(
        on_weekly_seq=(False, True),
        ocr_tab={"text": "周常", "center": (205, 490), "confidence": 1.0},
        claim_seq=[{"text": "一键领取", "center": (1717, 842), "confidence": 1.0}, None],
    )
    check("OCR 进页并领取返回 True", ok is True, ok)
    check("点击了 OCR 周常 tab", ("click", (205, 490)) in clicks, clicks)
    check("未走周常 tab 比例兜底", ("ratio", bhandlers.WEEKLY_TAB_FALLBACK) not in clicks, clicks)
    check("点击了一键领取", ("click", (1717, 842)) in clicks, clicks)
    check("领取后尝试关闭弹窗", len(dismisses) >= 1, dismisses)

    # 2.2 OCR 未命中周常 tab → 走比例兜底进入 → 一键领取
    ok, clicks, _ = _run_claim(
        on_weekly_seq=(False, True),
        ocr_tab=None,
        claim_seq=[{"text": "一键领取", "center": (1717, 842), "confidence": 1.0}, None],
    )
    check("比例兜底进页并领取返回 True", ok is True, ok)
    check("走了周常 tab 比例兜底", ("ratio", bhandlers.WEEKLY_TAB_FALLBACK) in clicks, clicks)
    check("兜底进页后点击了一键领取", ("click", (1717, 842)) in clicks, clicks)

    # 2.3 未能进入周常页 → 不点一键领取，返回 False
    ok, clicks, _ = _run_claim(
        on_weekly_seq=(False, False, False),
        ocr_tab={"text": "周常", "center": (205, 490), "confidence": 1.0},
        claim_seq=[{"text": "一键领取", "center": (1717, 842), "confidence": 1.0}],
    )
    check("未进页返回 False", ok is False, ok)
    check("未进页不点一键领取", ("click", (1717, 842)) not in clicks, clicks)

    # 2.4 已在周常页但无可领奖励 → 不点击，返回 True
    ok, clicks, _ = _run_claim(
        on_weekly_seq=(True,),
        ocr_tab={"text": "周常", "center": (205, 490), "confidence": 1.0},
        claim_seq=[None],
    )
    check("无可领奖励返回 True", ok is True, ok)
    check("无可领奖励零点击", clicks == [], clicks)

    # 2.5 两阶段领取（按钮始终在场也受 WEEKLY_CLAIM_MAX_ROUNDS 上限保护）
    ok, clicks, _ = _run_claim(
        on_weekly_seq=(True,),
        claim_seq=[{"text": "一键领取", "center": (1717, 842), "confidence": 1.0}],
    )
    claim_clicks = [c for c in clicks if c == ("click", (1717, 842))]
    check(
        "一键领取受轮数上限约束",
        ok is True and len(claim_clicks) == bhandlers.WEEKLY_CLAIM_MAX_ROUNDS,
        claim_clicks,
    )

    # 2.6 任务面板未打开 / 用户停止 → 返回 False 且零点击
    ok, clicks, _ = _run_claim(panel_open=False, on_weekly_seq=(False,))
    check("面板未打开返回 False", ok is False and clicks == [], (ok, clicks))

    ok, clicks, _ = _run_claim(stop_check=lambda: True)
    check("用户停止返回 False", ok is False and clicks == [], (ok, clicks))


def test_ensure_daily_tab_excludes_weekly():
    print("[3] _ensure_daily_tab 停在周常页时会切回日常")
    clicks = []
    state = {"on_daily": False}

    def fake_ocr(_logger, texts, _hwnd, **kwargs):
        if tuple(texts) == ("累计活跃度",):
            exclude = tuple(kwargs.get("exclude") or ())
            if "累计活跃度周" not in exclude:
                raise AssertionError(f"未排除累计活跃度周: {exclude}")
            if state["on_daily"]:
                return {"text": "累计活跃度", "center": (586, 356), "confidence": 0.99}
            return None
        if tuple(texts) == ("日常",):
            return {"text": "日常", "center": (206, 384), "confidence": 1.0}
        return None

    def fake_click(x, y, *a, **k):
        clicks.append((x, y))
        state["on_daily"] = True

    with (
        mock.patch.object(btasklist, "time", _NoSleep),
        mock.patch.object(btasklist, "_ensure_window", return_value=12345),
        mock.patch.object(btasklist, "_ocr_best_match", side_effect=fake_ocr),
        mock.patch.object(btasklist, "_pyautogui_click_guarded", side_effect=fake_click),
    ):
        ok = btasklist._ensure_daily_tab(LOG, 12345)
    check("切换成功返回 True", ok is True, ok)
    check("点击了左侧「日常」tab", (206, 384) in clicks, clicks)


def test_daily_flow_wiring():
    print("[4] run_baijing_daily_vision_flow 接线顺序与 extra 记录")
    order = []
    recorded = {}

    def fake_record(_logger, task_key, name, status, message, extra=None):
        recorded[task_key] = {"status": status, "message": message, "extra": extra}

    summary = {
        "claim_all": 1,
        "claim": 0,
        "goto_seen": 0,
        "rounds": 1,
        "scanned": 1,
        "tasks_total": 1,
        "done": 1,
        "activity_earned": 100,
        "activity_max": 100,
        "activity_catalog": 100,
        "activity_total": 100,
        "activity_source": "game_panel",
        "states": {"login": {"done": True}},
    }

    with (
        mock.patch.object(bdaily, "_sleep", return_value=True),
        mock.patch.object(bdaily, "_ensure_window", return_value=12345),
        mock.patch.object(bdaily, "_focus_game_window"),
        mock.patch.object(bdaily, "detect_baijing_main_ui", return_value=(True, "ok")),
        mock.patch.object(bdaily, "open_daily_task_list", return_value=True),
        mock.patch.object(
            bdaily,
            "process_task_list",
            side_effect=lambda *a, **k: order.append("daily") or dict(summary),
        ),
        mock.patch.object(
            bdaily,
            "_claim_weekly_rewards",
            side_effect=lambda *a, **k: order.append("weekly") or True,
        ),
        mock.patch.object(
            bdaily,
            "_claim_leaf_vein_rewards",
            side_effect=lambda *a, **k: order.append("leaf") or True,
        ),
        mock.patch.object(
            bdaily,
            "close_task_list",
            side_effect=lambda *a, **k: order.append("close") or True,
        ),
        mock.patch.object(
            bdaily,
            "claim_club_daily_reward",
            return_value={"status": "already", "detail": "ok"},
        ),
        mock.patch.object(
            bdaily,
            "buy_daily_free_gift_pack",
            return_value={"status": "already", "purchased": False, "detail": "ok", "attempts": 0},
        ),
        mock.patch.object(
            bdaily,
            "run_baijing_free_pull",
            return_value={"status": "already", "pulled": False, "detail": "ok"},
        ),
        mock.patch.object(
            bdaily,
            "claim_daily_mail",
            return_value={
                "status": "already",
                "claimed": False,
                "detail": "ok",
                "returned_main": True,
            },
        ),
        mock.patch.object(bdaily, "_record_baijing_task", side_effect=fake_record),
        mock.patch.object(bdaily, "_record_step_failure"),
    ):
        ok = bdaily.run_baijing_daily_vision_flow(LOG, 12345)
    check("主流程返回 True", ok is True, ok)
    check("顺序为 daily -> weekly -> leaf -> close", order == ["daily", "weekly", "leaf", "close"], order)
    check(
        "extra 记录 weekly_claimed=True",
        (recorded.get("daily", {}).get("extra") or {}).get("weekly_claimed") is True,
        recorded.get("daily"),
    )


def main():
    test_on_weekly_tab()
    test_claim_weekly_rewards()
    test_ensure_daily_tab_excludes_weekly()
    test_daily_flow_wiring()
    if FAILURES:
        print(f"\nFAIL ({len(FAILURES)}): {FAILURES}")
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
