"""绝区零商店「一次买多个」数量控件回归（2027-01-01）。

背景：用户反馈「绝区零商店你一个一个买啊？你打算买到什么时候」。ZZZ 兑换确认弹窗
带数量滑条 + 减/加圆钮（默认 ×1），旧实现买 N 个 = N 轮弹窗+确认。现新增
step.quantity_control：OCR 读「兑换数量×N」「月剩余×M」→ 目标 min(count, M)
→ 连点加号（多了用减号退）→ 读回数量校验后一次确认。

覆盖：
  [1] 解析弹窗「兑换数量×N」「月剩余×M」
  [2] 正常一次买满 6 个：点 5 次加号、确认 1 次，bought_units=6 / limit_reached
  [3] 月剩余不足 count（10 要 4）：目标取剩余 4，买完 limit_reached
  [4] count 小于月剩余（2 / 5）：只买 2 个，limit_reached=False
  [5] 加号一次跳 +2：用减号退回到目标值
  [6] 读回超过目标且退不回来：QUANTITY_MISMATCH，绝不点确认
  [7] 读不到「兑换数量」：退回旧口径（默认 ×1 确认，bought_units=1）
  [8] 未配 quantity_control：不启用、不多读 OCR（旧行为不变）
  [9] buy_shop_groups 端到端：每商品只开一次弹窗，摘要 6/6、10/10
  [10] monthly_exchange._buy_items：按 bought_units 记账、剩余不足收口、失配判失败

跑法：.venv\\Scripts\\python.exe tests\\suite_zzz_shop_quantity_20270101.py
"""

from __future__ import annotations

import io
import logging
import sys
import time
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.monthly_exchange as mx  # noqa: E402
import game_auto.runtime.ocr_click_tester as oct_mod  # noqa: E402
import game_auto.runtime.zzz_monthly_shop as shop  # noqa: E402

FAILURES = []

WINDOW = (0, 0, 1919, 1079)
ITEM_XY = (500, 400)
CONFIRM_XY = (1121, 763)
PLUS_FRAC = [0.6628, 0.6233]
MINUS_FRAC = [0.3364, 0.6233]


def _frac_xy(frac):
    return (int(frac[0] * WINDOW[2]), int(frac[1] * WINDOW[3]))


PLUS_XY = _frac_xy(PLUS_FRAC)
MINUS_XY = _frac_xy(MINUS_FRAC)

QTY_CFG = {
    "anchor_text": "兑换数量",
    "remaining_text": "月剩余",
    "plus_point_frac": PLUS_FRAC,
    "minus_point_frac": MINUS_FRAC,
    "click_interval_sec": 0.01,
}


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


class FakeDialog:
    """模拟兑换确认弹窗：OCR 帧、数量加减、确认扣剩余。"""

    def __init__(self, remaining_by_item=None, plus_step=1, minus_works=True, ocr_qty=True):
        self.remaining_by_item = dict(remaining_by_item or {})
        self.plus_step = plus_step
        self.minus_works = minus_works
        self.ocr_qty = ocr_qty
        self.dialog_open = False
        self.qty = 1
        self.remaining = 0
        self.current_item = ""
        self.item_clicks = 0
        self.confirm_clicks = 0
        self.plus_clicks = 0
        self.minus_clicks = 0
        self.ocr_calls = 0

    def reset_dialog(self, item_name=""):
        self.current_item = item_name
        self.qty = 1
        self.remaining = int(self.remaining_by_item.get(item_name, 0))

    def ocr(self, _logger, hwnd=None, region=None, engine=None):
        self.ocr_calls += 1
        if not self.dialog_open:
            return [{"text": "音擎残芯", "center": (500, 400), "confidence": 0.99}]
        rows = [
            {"text": "兑换确认", "center": (657, 316), "confidence": 0.99},
            {"text": f"月剩余×{self.remaining}", "center": (960, 700), "confidence": 1.0},
        ]
        if self.ocr_qty:
            rows.append(
                {"text": f"兑换数量×{self.qty}", "center": (952, 605), "confidence": 0.99}
            )
        return rows

    def click(self, hwnd, x, y, clicks=1, **_kwargs):
        point = (int(x), int(y))
        if point == ITEM_XY:
            self.item_clicks += 1
            self.dialog_open = True
            self.reset_dialog(self.current_item)
        elif point == CONFIRM_XY:
            self.confirm_clicks += 1
            if self.dialog_open:
                self.remaining = max(0, self.remaining - self.qty)
                self.dialog_open = False
        elif point == PLUS_XY:
            self.plus_clicks += 1
            if self.dialog_open:
                self.qty = min(self.remaining, self.qty + self.plus_step)
        elif point == MINUS_XY:
            self.minus_clicks += 1
            if self.dialog_open and self.minus_works:
                self.qty = max(1, self.qty - 1)
        return True

    def wait_gone(self, *_args, **_kwargs):
        self.dialog_open = False
        return True


def _env(fake, *, locate_item=None):
    from contextlib import ExitStack

    stack = ExitStack()
    stack.enter_context(mock.patch.object(ffr, "_window_rect", return_value=WINDOW))
    stack.enter_context(mock.patch.object(
        oct_mod, "ocr_window_content", side_effect=fake.ocr,
    ))
    stack.enter_context(mock.patch.object(ffr, "_click_window_local", side_effect=fake.click))
    stack.enter_context(mock.patch.object(shop, "_locate_confirm_button",
                                          return_value=(CONFIRM_XY, "template")))
    stack.enter_context(mock.patch.object(shop, "_wait_gone", side_effect=fake.wait_gone))
    stack.enter_context(mock.patch.object(shop, "_sleep", lambda *_a, **_k: True))
    stack.enter_context(mock.patch.object(time, "sleep", lambda *_a, **_k: None))
    if locate_item is not None:
        stack.enter_context(mock.patch.object(shop, "_locate_item", side_effect=locate_item))
    else:
        stack.enter_context(mock.patch.object(shop, "_locate_item", return_value=ITEM_XY))
    return stack


def _buy(fake, step, item, locate_item=None):
    fake.current_item = str(item.get("name") or "")
    detail = {}
    with _env(fake, locate_item=locate_item):
        got = shop._buy_once(
            logging.getLogger("test"), 1, item, "confirm.png", [1.0], [0.8], None,
            label="商店采购", step=step, detail_out=detail,
        )
    return got, detail


def test_parse_dialog_quantity():
    print("[1] 解析弹窗「兑换数量×N」「月剩余×M」")
    frame = [
        {"text": "兑换确认", "center": (657, 316), "confidence": 0.99},
        {"text": "原装母带×3", "center": (876, 442), "confidence": 0.98},
        {"text": "兑换数量×3", "center": (952, 605), "confidence": 0.99},
        {"text": "月剩余×5", "center": (960, 700), "confidence": 1.0},
    ]
    with mock.patch("game_auto.runtime.ocr_click_tester.ocr_window_content", return_value=frame):
        qty, remain = shop._read_dialog_quantity(logging.getLogger("t"), 1)
    check("数量=3", qty == 3, qty)
    check("剩余=5", remain == 5, remain)
    with mock.patch("game_auto.runtime.ocr_click_tester.ocr_window_content", return_value=[]):
        qty, remain = shop._read_dialog_quantity(logging.getLogger("t"), 1)
    check("读不到 → (None, None)", qty is None and remain is None, (qty, remain))


def test_buy_full_in_one_dialog():
    print("[2] 正常一次买满 6 个：点 5 次加号、确认 1 次")
    fake = FakeDialog({"音擎残芯": 6})
    step = {"quantity_control": QTY_CFG}
    item = {"name": "音擎残芯", "count": 6}
    got, detail = _buy(fake, step, item)
    check("返回 BOUGHT", got == shop.BOUGHT, got)
    check("bought_units=6", detail.get("bought_units") == 6, detail)
    check("limit_reached=True", detail.get("limit_reached") is True, detail)
    check("加号点了 5 次", fake.plus_clicks == 5, fake.plus_clicks)
    check("减号没点", fake.minus_clicks == 0, fake.minus_clicks)
    check("只确认 1 次", fake.confirm_clicks == 1, fake.confirm_clicks)
    check("弹窗扣完剩余=0", fake.remaining == 0, fake.remaining)


def test_remaining_less_than_count():
    print("[3] 月剩余不足 count（要 10 剩 4）：目标取 4")
    fake = FakeDialog({"日常业绩": 4})
    step = {"quantity_control": QTY_CFG}
    item = {"name": "日常业绩", "count": 10}
    got, detail = _buy(fake, step, item)
    check("返回 BOUGHT", got == shop.BOUGHT, got)
    check("bought_units=4", detail.get("bought_units") == 4, detail)
    check("limit_reached=True", detail.get("limit_reached") is True, detail)
    check("加号点了 3 次", fake.plus_clicks == 3, fake.plus_clicks)
    check("确认 1 次", fake.confirm_clicks == 1, fake.confirm_clicks)


def test_count_less_than_remaining():
    print("[4] count 小于月剩余（要 2 剩 5）：只买 2 个")
    fake = FakeDialog({"原装母带": 5})
    step = {"quantity_control": QTY_CFG}
    item = {"name": "原装母带", "count": 2}
    got, detail = _buy(fake, step, item)
    check("返回 BOUGHT", got == shop.BOUGHT, got)
    check("bought_units=2", detail.get("bought_units") == 2, detail)
    check("limit_reached=False", detail.get("limit_reached") is False, detail)
    check("加号点了 1 次", fake.plus_clicks == 1, fake.plus_clicks)
    check("买完还剩 3", fake.remaining == 3, fake.remaining)


def test_plus_overshoot_then_minus_back():
    print("[5] 加号一次跳 +2：用减号退回到目标值")
    # 目标 2（从 1 点一次加号跳到 3），再点 1 次减号回到 2
    fake = FakeDialog({"音擎残芯": 6}, plus_step=2)
    step = {"quantity_control": QTY_CFG}
    item = {"name": "音擎残芯", "count": 2}
    got, detail = _buy(fake, step, item)
    check("返回 BOUGHT", got == shop.BOUGHT, got)
    check("bought_units=2", detail.get("bought_units") == 2, detail)
    check("用了减号校正", fake.minus_clicks >= 1, fake.minus_clicks)
    check("确认 1 次", fake.confirm_clicks == 1, fake.confirm_clicks)


def test_overshoot_unrecoverable_blocks_confirm():
    print("[6] 读回超过目标且退不回来：QUANTITY_MISMATCH，绝不点确认")
    fake = FakeDialog({"音擎残芯": 6}, plus_step=5, minus_works=False)
    step = {"quantity_control": QTY_CFG}
    item = {"name": "音擎残芯", "count": 2}
    got, detail = _buy(fake, step, item)
    check("返回 QUANTITY_MISMATCH", got == shop.QUANTITY_MISMATCH, got)
    check("零确认点击", fake.confirm_clicks == 0, fake.confirm_clicks)
    check("detail 带原因", "超过目标" in str(detail.get("reason")), detail)


def test_anchor_missing_falls_back_to_single():
    print("[7] 读不到「兑换数量」：退回旧口径（默认 ×1 确认）")
    fake = FakeDialog({"音擎残芯": 6}, ocr_qty=False)
    step = {"quantity_control": QTY_CFG}
    item = {"name": "音擎残芯", "count": 6}
    got, detail = _buy(fake, step, item)
    check("返回 BOUGHT", got == shop.BOUGHT, got)
    check("bought_units=1（保守记账）", detail.get("bought_units") == 1, detail)
    check("limit_reached=False", detail.get("limit_reached") is False, detail)
    check("没点加号", fake.plus_clicks == 0, fake.plus_clicks)
    check("确认 1 次（×1）", fake.confirm_clicks == 1, fake.confirm_clicks)


def test_no_config_keeps_old_behavior():
    print("[8] 未配 quantity_control：不启用、不多读 OCR")
    fake = FakeDialog({"音擎残芯": 6})
    item = {"name": "音擎残芯", "count": 6}
    got, detail = _buy(fake, {}, item)
    check("返回 BOUGHT", got == shop.BOUGHT, got)
    check("bought_units=1（按 1 记，旧口径不变）", detail.get("bought_units") == 1, detail)
    check("limit_reached=False", detail.get("limit_reached") is False, detail)
    check("没点加号", fake.plus_clicks == 0, fake.plus_clicks)
    # 点前角标读 1 次 + 买后关浮层读 1 次；数量控件不额外 OCR
    check("OCR 调用 ≤ 2 次", fake.ocr_calls <= 2, fake.ocr_calls)


def test_buy_shop_groups_end_to_end():
    print("[9] buy_shop_groups 端到端：每商品一次弹窗，摘要 6/6、10/10")
    fake = FakeDialog({"音擎残芯": 6, "日常业绩": 10})
    step = {
        "confirm_template": str(PROJECT_ROOT / "assets" / "templates" / "绝区零-商店-确认.png"),
        "quantity_control": QTY_CFG,
        "shop_groups": [
            {
                "name": "哨站后勤",
                "items": [
                    {
                        "name": "音擎残芯",
                        "template": str(PROJECT_ROOT / "assets" / "templates" / "绝区零-商店-音擎残芯.png"),
                        "count": 6,
                    },
                    {
                        "name": "日常业绩",
                        "template": str(PROJECT_ROOT / "assets" / "templates" / "绝区零-商店-日常业绩.png"),
                        "count": 10,
                    },
                ],
            }
        ],
    }

    def locate_item(_logger, _hwnd, item, *_args, **_kwargs):
        fake.current_item = item.get("name", "")
        return ITEM_XY

    with _env(fake, locate_item=locate_item), \
            mock.patch.object(shop, "capture_shop_evidence", lambda *a, **k: None):
        ok, msg = shop.buy_shop_groups(
            logging.getLogger("test"), 1, step,
            scales=[1.0], confidences=[0.8], stop_check=None,
        )
    check("all_ok=True", ok is True, msg)
    check("摘要含 音擎残芯 6/6", "音擎残芯: 6/6" in msg, msg)
    check("摘要含 日常业绩 10/10", "日常业绩: 10/10" in msg, msg)
    check("两件商品各只确认 1 次（共 2 次）", fake.confirm_clicks == 2, fake.confirm_clicks)
    check("加号总点击数 5+9=14", fake.plus_clicks == 14, fake.plus_clicks)


def test_monthly_exchange_accounting():
    print("[10] monthly_exchange._buy_items：按 bought_units 记账/剩余不足/失配")
    calls = []

    def fake_buy_once(_logger, _hwnd, item, *_args, **kwargs):
        detail_out = kwargs.get("detail_out")
        name = item.get("name")
        calls.append(name)
        if name == "加密母带":
            detail_out["bought_units"] = 5
            detail_out["limit_reached"] = True
            return shop.BOUGHT
        if name == "原装母带":
            detail_out["bought_units"] = 3
            detail_out["limit_reached"] = True
            return shop.BOUGHT
        if name == "坏数量":
            detail_out["reason"] = "兑换数量读回 5 超过目标 2，未点确认"
            return shop.QUANTITY_MISMATCH
        return shop.NO_POPUP

    items = [
        {"name": "加密母带", "count": 5},
        {"name": "原装母带", "count": 5},
    ]
    with mock.patch.object(mx, "_buy_once", side_effect=fake_buy_once), \
            mock.patch.object(mx, "_close_item_panel", lambda *a, **k: None), \
            mock.patch.object(mx, "_locate_item", return_value=None), \
            mock.patch.object(mx, "_read_item_remaining", return_value=0), \
            mock.patch.object(mx, "_sleep", lambda *a, **k: True):
        ok, summaries = mx._buy_items(
            logging.getLogger("test"), 1, items, "confirm.png", "信源兑换",
            [1.0], [0.8], None, scroll_search=False, step={"quantity_control": QTY_CFG},
        )
    check("每件只跑一轮（共 2 次）", calls == ["加密母带", "原装母带"], calls)
    check("all_ok=True", ok is True, summaries)
    check("加密母带 5/5", "加密母带: 5/5" in summaries, summaries)
    check("原装母带 3/5（剩余不足也算完成）",
          "原装母带: 3/5（月度券已售罄，按本月已完成处理）" in summaries, summaries)

    calls.clear()
    items_bad = [
        {"name": "坏数量", "count": 2},
        {"name": "加密母带", "count": 5},
    ]
    with mock.patch.object(mx, "_buy_once", side_effect=fake_buy_once), \
            mock.patch.object(mx, "_close_item_panel", lambda *a, **k: None), \
            mock.patch.object(mx, "_sleep", lambda *a, **k: True):
        ok, summaries = mx._buy_items(
            logging.getLogger("test"), 1, items_bad, "confirm.png", "信源兑换",
            [1.0], [0.8], None, scroll_search=False, step={"quantity_control": QTY_CFG},
        )
    check("失配 → all_ok=False", ok is False, summaries)
    check("摘要写明数量超目标",
          any("兑换数量读回 5 超过目标 2" in s for s in summaries), summaries)
    check("后续商品继续买", calls == ["坏数量", "加密母带"], calls)


def main():
    test_parse_dialog_quantity()
    test_buy_full_in_one_dialog()
    test_remaining_less_than_count()
    test_count_less_than_remaining()
    test_plus_overshoot_then_minus_back()
    test_overshoot_unrecoverable_blocks_confirm()
    test_anchor_missing_falls_back_to_single()
    test_no_config_keeps_old_behavior()
    test_buy_shop_groups_end_to_end()
    test_monthly_exchange_accounting()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
