# -*- coding: utf-8 -*-
"""绝区零后勤商店售罄卡/弹窗防卡死与当月跨重跑台账回归（2027-01-01）。

事故（#1143，2027-01-01 19:45）：上午 11:39 跑完哨站后勤 3 件 + 协会物资调律校音器/
仓鼠笼后在日常业绩 8/10 中途停止（未写月度标记）；晚上重跑时：
1. 哨站后勤 3 件已从货架消失，但无前次已买记录时 ITEM_MISSING(bought==0) 直接判失败；
2. 协会物资「调律校音器」灰卡留在货架只标「限购×0」（不标「已售罄」），模板命中点开后
   弹出「兑换确认 / 已售罄 / 限购×0 / 灰确认」弹窗并报「确认后弹窗未关」；
3. 弹窗未关掉就继续扫后面的仓鼠笼访问器/日常业绩，把货架糊住导致全灭；
4. `_leave_shop_to_main` 按第 3 次 ESC 回大世界后没复查，误报没回到主世界。

覆盖：
  [1] `_is_sold_out_text` / `_read_card_badges`：识别 `限购×0` / `已达上限` / `月剩余×0`，
      不误伤 `限购×10`/`限购×20`/`不限购`，且 `card_badge_dy_range_frac` 排除上方邻卡；
  [2] 卡面命中 `限购×0` → 点前拦截返回 `SOLD_OUT`，零点击；
  [3] 卡面漏检但点出「兑换确认 / 已售罄 / 限购×0」弹窗 → 首轮 OCR 即判 `SOLD_OUT`
      并点右上角 × 关闭，零加号/确认点击；
  [4] 确认卡住 / 数量失配 / 假成功 → `_close_confirm_dialog` 仅在「兑换确认」仍在场时
      点 ×（失败再走 `_press_dialog_escape`），不误按商店 ESC；
  [5] `_leave_shop_to_main`：第 3 次 ESC 后复查电台图标命中即返回 True；
  [6] 当月逐项台账：写入临时 WorkflowDB（生产库隔离），中断重跑时已买完撤架项判已完成，
      未进台账项且非 `pre_done` 仍按 2026-11-08 铁律判失败；`tab_confirmed=False` 不放行；
      `foreground_flow_runner._STEP_ACTION_SPECS["zzz_shop_buy"]` 透传 `flow_key`。

跑法：.venv\\Scripts\\python.exe tests\\suite_zzz_logistics_shop_sold_out_20270101.py
"""

from __future__ import annotations

import io
import logging
import sys
import tempfile
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.ocr_click_tester as oct_mod  # noqa: E402
import game_auto.runtime.zzz_monthly_shop as shop  # noqa: E402

FAILURES = []
LOG = logging.getLogger("zzz_logistics_sold_out_test")
LOG.addHandler(logging.NullHandler())

WINDOW = (0, 0, 1920, 1080)
ITEM_XY = (1136, 783)
CONFIRM_XY = (977, 730)
CLOSE_XY = (int(shop.DIALOG_CLOSE_FRAC[0] * 1920), int(shop.DIALOG_CLOSE_FRAC[1] * 1080))
QTY_CFG = {
    "anchor_text": "兑换数量",
    "remaining_text": "月剩余",
    "plus_point_frac": [0.6628, 0.6233],
    "minus_point_frac": [0.3364, 0.6233],
    "click_interval_sec": 0.01,
}


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} :: {detail}")
        FAILURES.append(name)


def test_sold_out_badge_patterns_and_row_scope():
    print("[1] 卡面售罄识别：限购×0 / 已达上限，不误伤 限购×10 与上方邻卡")
    for text in ("限购×0", "限购:0/1", "本月限购：0/5", "月剩余×0", "已达上限", "已售罄", "已售帮"):
        check(f"识别售罄文本 {text!r}", shop._is_sold_out_text(text))
    for text in ("限购×10", "限购×20", "限购×30", "限购×2", "不限购", "月剩余×5", "本月限购：5/5"):
        check(f"不误伤在售/不限购 {text!r}", not shop._is_sold_out_text(text))

    # 哨站后勤：第 1 行「深度清扫」已达上限在 y=511，第 2 行在售卡中心在 y=670（dy=-159）
    rows = [
        {"text": "已达上限", "center": (1136, 511)},
        {"text": "音擎残芯", "center": (1136, 578)},
        {"text": "限购×6", "center": (1136, 840)},
    ]
    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_mod, "ocr_window_content", return_value=rows):
        dy_range = shop._card_badge_dy_range({"card_badge_dy_range_frac": [0.02, 0.34]}, 1)
        u, s = shop._read_card_badges(LOG, 1, (1136, 670), dy_range=dy_range)
        check("card_badge_dy_range_frac=[0.02,0.34] 排除上方第 1 行已达上限",
              u is False and s is False, (u, s))

        sold_rows = [
            {"text": "调律校音器", "center": (1136, 650)},
            {"text": "限购×0", "center": (1136, 917)},
        ]
    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_mod, "ocr_window_content", return_value=sold_rows):
        u2, s2 = shop._read_card_badges(LOG, 1, (1136, 783), dy_range=dy_range)
        check("本卡下方 限购×0 → sold_out=True", u2 is False and s2 is True, (u2, s2))


def test_buy_once_blocks_zero_limit_card_before_click():
    print("[2] 卡面命中 限购×0 → 点前拦截返回 SOLD_OUT，零点击")
    rows = [{"text": "调律校音器", "center": (1136, 650)}, {"text": "限购×0", "center": (1136, 917)}]
    clicks = []
    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_mod, "ocr_window_content", return_value=rows), \
            mock.patch.object(shop, "_locate_item", return_value=ITEM_XY), \
            mock.patch.object(ffr, "_click_window_local", side_effect=lambda _h, x, y, **k: clicks.append((x, y))):
        got = shop._buy_once(
            LOG, 1, {"name": "调律校音器"}, "confirm.png", [1.0], [0.8], None,
            step={"card_badge_dy_range_frac": [0.02, 0.34], "quantity_control": QTY_CFG},
        )
    check("返回 SOLD_OUT", got == shop.SOLD_OUT, got)
    check("未点击商品卡", clicks == [], clicks)


def test_opened_sold_out_dialog_closes_and_returns_sold_out():
    print("[3] 漏过卡面时点开「兑换确认 / 已售罄 / 限购×0」弹窗 → 关弹窗并判 SOLD_OUT")
    state = {"dialog": False, "clicks": []}

    def fake_ocr(_logger, hwnd=None, region=None):
        if not state["dialog"]:
            return [{"text": "调律校音器", "center": (1136, 650)}]
        return [
            {"text": "兑换确认", "center": (657, 316), "confidence": 1.0},
            {"text": "调律校音器×1", "center": (890, 442), "confidence": 1.0},
            {"text": "已售罄", "center": (960, 560), "confidence": 1.0},
            {"text": "限购×0", "center": (960, 646), "confidence": 1.0},
            {"text": "确认", "center": CONFIRM_XY, "confidence": 1.0},
        ]

    def fake_click(_hwnd, x, y, clicks=1, **_kw):
        pt = (int(x), int(y))
        state["clicks"].append(pt)
        if pt == ITEM_XY:
            state["dialog"] = True
        elif pt == CLOSE_XY:
            state["dialog"] = False
        return True

    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_mod, "ocr_window_content", side_effect=fake_ocr), \
            mock.patch.object(shop, "_locate_item", return_value=ITEM_XY), \
            mock.patch.object(shop, "_locate_confirm_button", return_value=(CONFIRM_XY, "ocr")), \
            mock.patch.object(ffr, "_click_window_local", side_effect=fake_click), \
            mock.patch.object(shop, "_sleep", lambda *a, **k: True):
        got = shop._buy_once(
            LOG, 1, {"name": "调律校音器"}, "confirm.png", [1.0], [0.8], None,
            step={"quantity_control": QTY_CFG},
        )
    check("返回 SOLD_OUT", got == shop.SOLD_OUT, got)
    check("弹窗已关闭（点了右上角 ×）", state["dialog"] is False and CLOSE_XY in state["clicks"], state)
    check("未点击灰色确认按钮", CONFIRM_XY not in state["clicks"], state["clicks"])


def test_close_confirm_dialog_guard_and_escape_fallback():
    print("[4] 卡住弹窗关闭：确认未关时先点 × 再 ESC 兜底；无弹窗绝不乱按")
    # 无「兑换确认」时绝不点击或按 ESC
    clicks = []
    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_mod, "ocr_window_content", return_value=[{"text": "邦布券", "center": (500, 300)}]), \
            mock.patch.object(ffr, "_click_window_local", side_effect=lambda _h, x, y, **k: clicks.append((x, y))), \
            mock.patch.object(shop, "_press_dialog_escape") as esc_mock:
        shop._close_confirm_dialog(LOG, 1, "后勤商店", None)
    check("无弹窗 → 零点击零 ESC", clicks == [] and not esc_mock.called, (clicks, esc_mock.call_count))

    # CONFIRM_GONE_FAIL 时关闭卡住的弹窗（× 未关掉则走 ESC 兜底）
    esc_calls = []
    dialog_rows = [
        {"text": "兑换确认", "center": (657, 316)},
        {"text": "兑换数量×1", "center": (952, 605)},
        {"text": "月剩余×1", "center": (960, 700)},
    ]
    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_mod, "ocr_window_content", return_value=dialog_rows), \
            mock.patch.object(shop, "_locate_item", return_value=ITEM_XY), \
            mock.patch.object(shop, "_locate_confirm_button", return_value=(CONFIRM_XY, "ocr")), \
            mock.patch.object(shop, "_wait_confirm_button_gone", return_value=False), \
            mock.patch.object(shop, "_reward_popup_present", return_value=False), \
            mock.patch.object(ffr, "_click_window_local", side_effect=lambda _h, x, y, **k: clicks.append((x, y))), \
            mock.patch.object(shop, "_press_dialog_escape", side_effect=lambda: esc_calls.append(1)), \
            mock.patch.object(shop, "_sleep", lambda *a, **k: True):
        got = shop._buy_once(
            LOG, 1, {"name": "音擎残芯"}, "confirm.png", [1.0], [0.8], None,
            step={},
        )
    check("确认未关返回 CONFIRM_GONE_FAIL", got == shop.CONFIRM_GONE_FAIL, got)
    check("先点 × 关闭、仍在时补按 ESC", CLOSE_XY in clicks and esc_calls == [1], (clicks, esc_calls))


def test_leave_shop_checks_after_last_escape():
    print("[5] _leave_shop_to_main：第 3 次 ESC 后复查电台图标命中即返回 True")
    esc_n = {"n": 0}
    locate_results = iter([None, None, None, (1728, 359)])  # 3 次按前未见，第 3 次 ESC 后命中

    def fake_locate(*_a, **_k):
        return next(locate_results, None)

    step = {"exit_marker_template": "assets/templates\\绝区零-主界面-电台.png"}
    with mock.patch.object(shop, "_locate", side_effect=fake_locate), \
            mock.patch.object(ffr, "press_key_scancode", side_effect=lambda k: esc_n.__setitem__("n", esc_n["n"] + 1)), \
            mock.patch.object(shop, "_sleep", lambda *a, **k: True):
        ok = shop._leave_shop_to_main(LOG, 1, step, "后勤商店", [1.0], [0.8], None)
    check("按 3 次 ESC 后复查命中 → 返回 True", ok is True and esc_n["n"] == 3, (ok, esc_n))


def test_monthly_item_ledger_and_retry_isolation():
    print("[6] 当月逐项台账：中断重跑跳过前次已买撤架项，未入台账仍判失败")
    # 接线检查：runner 必须透传 flow_key 到 buy_shop_groups
    spec = ffr._STEP_ACTION_SPECS.get("zzz_shop_buy")
    check("zzz_shop_buy 规格启用 flow_key_kwarg",
          spec is not None and spec.flow_key_kwarg is True, spec)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_db = Path(tmpdir) / "test_workflow.sqlite3"
        step = {
            "confirm_template": "assets/templates\\绝区零-商店-确认.png",
            "shop_groups": [
                {
                    "name": "哨站后勤",
                    "tab_selected_template": "assets/templates\\绝区零-商店-哨站后勤页签.png",
                    "items": [
                        {"name": "音擎残芯", "ocr_text": "音擎残芯", "count": 6},
                        {"name": "原装母带", "ocr_text": "原装母带", "count": 2},
                    ],
                },
                {
                    "name": "协会物资",
                    "tab_template": "assets/templates\\绝区零-商店-协会物资页签.png",
                    "items": [
                        {"name": "日常业绩", "ocr_text": "日常业绩", "count": 10},
                    ],
                },
            ],
        }

        def fake_locate(_hwnd, tpl, *_a, **_k):
            name = Path(str(tpl)).name
            if "哨站后勤页签" in name:
                return (230, 237)
            if "协会物资页签" in name:
                return (230, 302)
            return None

        # 第 1 轮：哨站后勤 2 项买完，协会物资日常业绩用户停止
        def run1_buy_once(_logger, _hwnd, item, *_a, **kwargs):
            detail = kwargs.get("detail_out")
            nm = item.get("name")
            if nm == "音擎残芯":
                detail["bought_units"] = 6
                return shop.BOUGHT
            if nm == "原装母带":
                detail["bought_units"] = 2
                return shop.BOUGHT
            return shop.STOPPED

        with mock.patch.object(shop, "WORKFLOW_DB_PATH", tmp_db), \
                mock.patch.object(shop, "capture_shop_evidence", lambda *a, **k: None), \
                mock.patch.object(shop, "_locate", side_effect=fake_locate), \
                mock.patch.object(ffr, "_click_window_local", return_value=True), \
                mock.patch.object(shop, "_sleep", lambda *a, **k: True), \
                mock.patch.object(shop, "_buy_once", side_effect=run1_buy_once):
            ok1, msg1 = shop.buy_shop_groups(
                LOG, 1, step, scales=[1.0], confidences=[0.8],
                flow_key="ZZZ_LOGISTICS_MONTHLY",
            )
            done_after_1 = shop._load_done_monthly_items("ZZZ_LOGISTICS_MONTHLY")
        check("第 1 轮中途停止返回 False", ok1 is False, msg1)
        check("台账只记录已买完的 2 项（不含中止项）",
              done_after_1 == {"哨站后勤/音擎残芯", "哨站后勤/原装母带"}, done_after_1)

        # 第 2 轮：哨站后勤 2 项已撤架（ITEM_MISSING），协会物资日常业绩正常买完
        def run2_buy_once(_logger, _hwnd, item, *_a, **kwargs):
            detail = kwargs.get("detail_out")
            if item.get("name") == "日常业绩":
                detail["bought_units"] = 10
                return shop.BOUGHT
            return shop.ITEM_MISSING

        with mock.patch.object(shop, "WORKFLOW_DB_PATH", tmp_db), \
                mock.patch.object(shop, "capture_shop_evidence", lambda *a, **k: None), \
                mock.patch.object(shop, "_locate", side_effect=fake_locate), \
                mock.patch.object(ffr, "_click_window_local", return_value=True), \
                mock.patch.object(shop, "_sleep", lambda *a, **k: True), \
                mock.patch.object(shop, "_buy_once", side_effect=run2_buy_once):
            ok2, msg2 = shop.buy_shop_groups(
                LOG, 1, step, scales=[1.0], confidences=[0.8],
                flow_key="ZZZ_LOGISTICS_MONTHLY",
            )
        check("第 2 轮前次已买撤架项不再报错，整步返回 True", ok2 is True, msg2)
        check("摘要标明本月前次已买完", "本月前次已买完" in msg2 and "日常业绩: 10/10" in msg2, msg2)

        # 对照：页签没确认成功时（tab_confirmed=False）不能靠台账放行撤架项
        with mock.patch.object(shop, "WORKFLOW_DB_PATH", tmp_db), \
                mock.patch.object(shop, "capture_shop_evidence", lambda *a, **k: None), \
                mock.patch.object(shop, "_locate", return_value=None), \
                mock.patch.object(ffr, "_click_window_local", return_value=True), \
                mock.patch.object(shop, "_sleep", lambda *a, **k: True), \
                mock.patch.object(shop, "_buy_once", side_effect=run2_buy_once):
            ok_notab, msg_notab = shop.buy_shop_groups(
                LOG, 1, step, scales=[1.0], confidences=[0.8],
                flow_key="ZZZ_LOGISTICS_MONTHLY",
            )
        check("页签未确认时撤架仍失败（禁盲跳过）",
              ok_notab is False and "不能按已购买处理" in msg_notab, msg_notab)

        # 对照：没有 flow_key（或新月无台账）时 ITEM_MISSING(bought==0) 仍按 2026-11-08 判失败
        with mock.patch.object(shop, "WORKFLOW_DB_PATH", tmp_db), \
                mock.patch.object(shop, "capture_shop_evidence", lambda *a, **k: None), \
                mock.patch.object(shop, "_locate", side_effect=fake_locate), \
                mock.patch.object(ffr, "_click_window_local", return_value=True), \
                mock.patch.object(shop, "_sleep", lambda *a, **k: True), \
                mock.patch.object(shop, "_buy_once", return_value=shop.ITEM_MISSING):
            ok_fresh, msg_fresh = shop.buy_shop_groups(
                LOG, 1, step, scales=[1.0], confidences=[0.8],
                flow_key="ZZZ_OTHER_EMPTY_LEDGER",
            )
        check("无台账记录时 0 命中仍诚实失败",
              ok_fresh is False and "不能按已购买处理" in msg_fresh, msg_fresh)


def main():
    test_sold_out_badge_patterns_and_row_scope()
    test_buy_once_blocks_zero_limit_card_before_click()
    test_opened_sold_out_dialog_closes_and_returns_sold_out()
    test_close_confirm_dialog_guard_and_escape_fallback()
    test_leave_shop_checks_after_last_escape()
    test_monthly_item_ledger_and_retry_isolation()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
