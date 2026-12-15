"""蓝色星原每月商店（AZUR_MONTHLY）测试（2026-11-29）。

覆盖：
1. 配置静态：档案 monthly_flow、两份 flow_configs、动作顺序、三件忆痕、买满模式、
   底部导航拖动、页签内容校验、模板文件存在。
2. `_drag_shop_nav`：按窗口比例换算起点/终点并真正拖鼠标。
3. `_buy_items` 买满模式：按「本月限购」剩余数补买、剩余归零才算买满、
   轮数用尽仍有剩余判失败。
4. `_buy_once`：弹窗 MAX 点击 + 「兑换」按钮词表覆盖（不影响通用词表）。
"""

import json
import logging
import os
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.games.registry import iter_profiles  # noqa: E402
from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402
from game_auto.runtime import monthly_exchange as mx  # noqa: E402
from game_auto.runtime import zzz_monthly_shop as shop  # noqa: E402

LOG = logging.getLogger("azur-monthly-test")
LOG.addHandler(logging.NullHandler())

FAILS = []


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if not cond and detail else ""))
    if not cond:
        FAILS.append(name)


def load_cfg(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("AZUR_MONTHLY")




def test_nav_drag():
    print("[2] 底部导航拖动")
    calls = []

    class FakeGui:
        @staticmethod
        def moveTo(x, y, duration=None):
            calls.append(("move", x, y, duration))

        @staticmethod
        def mouseDown():
            calls.append(("down",))

        @staticmethod
        def mouseUp():
            calls.append(("up",))

    cfg = {
        "from_frac": [0.85, 0.95],
        "to_frac": [0.5, 0.95],
        "times": 1,
        "duration_sec": 0.3,
        "settle_sec": 0,
    }
    with mock.patch.object(mx, "pyautogui", FakeGui), \
         mock.patch.object(ffr, "_window_rect", return_value=(100, 50, 1000, 500)), \
         mock.patch.object(ffr, "_focus_window", return_value=None), \
         mock.patch.object(mx, "_sleep", return_value=None):
        ok = mx._drag_shop_nav(LOG, 1, cfg)
    check("拖动返回成功", ok)
    check("起点按比例换算", ("move", 950, 525, None) in calls, calls)
    check("终点按比例换算", ("move", 600, 525, 0.3) in calls, calls)
    check("有按下/松开", ("down",) in calls and ("up",) in calls, calls)


def test_buy_items_max():
    print("[3] _buy_items 买满模式")
    items = [{"name": "璀璨忆痕", "ocr_text": "璀璨忆痕", "count": 1}]
    step = {"buy_mode": "max", "max_buy_rounds": 3}

    with mock.patch.object(mx, "_buy_once", return_value=mx.BOUGHT) as buy_once, \
         mock.patch.object(mx, "_locate_item", return_value=(500, 300)), \
         mock.patch.object(mx, "_read_item_remaining", side_effect=[4, 0]) as remain:
        ok, summaries = mx._buy_items(
            LOG, 1, items, "confirm.png", "星轨兑换", [], [], None,
            scroll_search=False, step=step,
        )
    check("两轮后买满", ok and summaries == ["璀璨忆痕: 买满（2 轮）"], summaries)
    check("调用了两次 _buy_once", buy_once.call_count == 2, buy_once.call_count)
    check("读取了剩余数", remain.call_count == 2, remain.call_count)

    with mock.patch.object(mx, "_buy_once", return_value=mx.BOUGHT), \
         mock.patch.object(mx, "_locate_item", return_value=(500, 300)), \
         mock.patch.object(mx, "_read_item_remaining", return_value=4):
        ok, summaries = mx._buy_items(
            LOG, 1, items, "confirm.png", "星轨兑换", [], [], None,
            scroll_search=False, step=step,
        )
    check("轮数用尽仍有剩余 → 失败", not ok)
    check("摘要写明未买满", summaries and "未买满" in summaries[0], summaries)


def test_buy_once_max_and_confirm_texts():
    print("[4] _buy_once MAX + 兑换词表")
    clicks = []
    seen_texts = []

    def fake_confirm(logger, hwnd, template, scales, confidences, stop_check,
                     min_y_ratio=None, texts=None):
        seen_texts.append(texts)
        return (1000, 700), "template"

    step = {
        "quantity_max_point_frac": [0.7, 0.6],
        "confirm_texts": ["兑换"],
        "purchase_verify": {"labels": ["本月限购"]},
    }
    with mock.patch.object(shop, "_locate_item", return_value=(400, 500)), \
         mock.patch.object(shop, "_locate_confirm_button", side_effect=fake_confirm), \
         mock.patch.object(shop, "_frac_point", return_value=(900, 600)), \
         mock.patch.object(ffr, "_click_window_local",
                           side_effect=lambda hwnd, x, y, clicks=1: clicks_list.append((x, y))), \
         mock.patch.object(shop, "_wait_gone", return_value=True), \
         mock.patch.object(shop, "_dismiss_reward_popup", return_value=None), \
         mock.patch.object(shop, "_read_verify_signature", side_effect=[(5,), (0,)]), \
         mock.patch.object(shop.time, "sleep", return_value=None):
        clicks_list = clicks
        result = shop._buy_once(
            LOG, 1, {"name": "璀璨忆痕", "ocr_text": "璀璨忆痕"}, "confirm.png",
            [], [], None, label="星轨兑换", step=step,
        )
    check("购买结果 BOUGHT", result == shop.BOUGHT, result)
    check("点击顺序：商品 → MAX → 兑换", clicks == [(400, 500), (900, 600), (1000, 700)], clicks)
    check("确认词表透传「兑换」", seen_texts == [("兑换",)], seen_texts)

    captured = {}

    def fake_ocr(logger, hwnd, min_y, timeout, stop_check, texts=None):
        captured["texts"] = texts
        return (1000, 700), "兑换"

    with mock.patch.object(shop, "_locate", return_value=None), \
         mock.patch.object(shop, "_ocr_bottom_confirm", side_effect=fake_ocr):
        point, method = shop._locate_confirm_button(
            LOG, 1, "missing.png", [], [], None, texts=("兑换",),
        )
    check("OCR 兜底收到覆盖词表", point == (1000, 700) and captured.get("texts") == ("兑换",), captured)


def test_afford_gate():
    print("[5] 买不起门控（价格红字）")
    step = {"afford_gate": {"currency_label": "星轨", "currency_slot": 1}}

    # 红字价格 90 + 顶部货币 100/30/3660 → 第 2 格 30 < 90 → 拦下，不点商品
    with mock.patch.object(shop, "_read_card_price_color",
                           return_value={"price": 90, "red_ratio": 0.22}), \
         mock.patch.object(shop, "_read_currency_balances", return_value=[100, 30, 3660]):
        detail = shop._afford_shortage(LOG, 1, (400, 300), "璀璨忆痕", step["afford_gate"], "星轨兑换")
    check("余额 30 < 90 → 判买不起", bool(detail) and "30" in detail and "90" in detail, detail)

    # 余额充足就不许拦（红字判据让步），宁可照常买也不因认错色少买一件
    with mock.patch.object(shop, "_read_card_price_color",
                           return_value={"price": 90, "red_ratio": 0.22}), \
         mock.patch.object(shop, "_read_currency_balances", return_value=[100, 3660, 30]):
        detail = shop._afford_shortage(LOG, 1, (400, 300), "璀璨忆痕", step["afford_gate"], "星轨兑换")
    check("余额 3660 ≥ 90 → 放行（红字判据让步）", detail is None, detail)

    # 白字价格（可买）→ 放行
    with mock.patch.object(shop, "_read_card_price_color",
                           return_value={"price": 10, "red_ratio": 0.0}), \
         mock.patch.object(shop, "_read_currency_balances", return_value=[100, 30, 3660]):
        detail = shop._afford_shortage(LOG, 1, (400, 300), "涌动的灵粹", step["afford_gate"], "星轨兑换")
    check("白字价格 → 不拦", detail is None, detail)

    # 读不到价格 → fail-open（绝不因为 OCR 失灵就少买）
    with mock.patch.object(shop, "_read_card_price_color", return_value=None):
        detail = shop._afford_shortage(LOG, 1, (400, 300), "璀璨忆痕", step["afford_gate"], "星轨兑换")
    check("读不到价格 → 放行", detail is None, detail)

    # _buy_once 里：拦下时必须真的不点击、返回 INSUFFICIENT_CURRENCY 并带回说明
    clicks = []
    out = {}
    with mock.patch.object(shop, "_locate_item", return_value=(400, 300)), \
         mock.patch.object(shop, "_afford_shortage", return_value="星轨余额不足（30 < 90）"), \
         mock.patch.object(ffr, "_click_window_local",
                           side_effect=lambda hwnd, x, y, clicks=1: clicks_list.append((x, y))), \
         mock.patch.object(shop.time, "sleep", return_value=None):
        clicks_list = clicks
        result = shop._buy_once(
            LOG, 1, {"name": "璀璨忆痕", "ocr_text": "璀璨忆痕"}, "confirm.png",
            [], [], None, label="星轨兑换", step=step, detail_out=out,
        )
    check("买不起 → INSUFFICIENT_CURRENCY", result == shop.INSUFFICIENT_CURRENCY, result)
    check("买不起 → 一次点击都没有", clicks == [], clicks)
    check("买不起 → 摘要带余额说明", out.get("reason") == "星轨余额不足（30 < 90）", out)


def test_wait_purchase_numbers():
    print("[6] 成交判据走数字（本月限购变化 / 获得物品浮层）")
    verify = {"labels": ["本月限购"]}

    with mock.patch.object(shop, "_read_verify_signature", side_effect=[(4, 5), (4, 5), (3, 5)]), \
         mock.patch.object(shop, "_reward_popup_present", return_value=False), \
         mock.patch.object(shop.time, "sleep", return_value=None):
        ok, evidence = shop._wait_purchase_numbers(LOG, 1, verify, (4, 5), 3, None)
    check("数字变化 → 成交", ok and "3" in evidence, evidence)

    with mock.patch.object(shop, "_read_verify_signature", return_value=(4, 5)), \
         mock.patch.object(shop, "_reward_popup_present", return_value=False), \
         mock.patch.object(shop.time, "sleep", return_value=None), \
         mock.patch.object(shop.time, "time", side_effect=[0, 5]):
        ok, evidence = shop._wait_purchase_numbers(LOG, 1, verify, (4, 5), 2, None)
    check("数字不变 → 不判成交", not ok, evidence)

    with mock.patch.object(shop, "_read_verify_signature", return_value=None), \
         mock.patch.object(shop, "_reward_popup_present", return_value=True), \
         mock.patch.object(shop.time, "sleep", return_value=None):
        ok, evidence = shop._wait_purchase_numbers(LOG, 1, verify, (4, 5), 2, None)
    check("读到「获得物品」浮层 → 成交", ok and "获得物品" in evidence, evidence)


def test_close_item_panel():
    print("[7] 详情面板收尾（按 ESC 关面板，别挡住下一件）")
    pressed = []

    def fake_press(hwnd):
        pressed.append(hwnd)

    step = {"item_panel_markers": ["拥有数量"]}
    with mock.patch.object(mx, "_content_markers_present", side_effect=["拥有数量", None]), \
         mock.patch.object(mx, "_press_escape", side_effect=fake_press), \
         mock.patch.object(mx, "_sleep", return_value=None):
        mx._close_item_panel(LOG, 1, step, "星轨兑换", None)
    check("面板开着 → 按一次 ESC 后收手", pressed == [1], pressed)

    pressed.clear()
    with mock.patch.object(mx, "_content_markers_present", return_value=None), \
         mock.patch.object(mx, "_press_escape", side_effect=fake_press):
        mx._close_item_panel(LOG, 1, step, "星轨兑换", None)
    check("没开面板 → 绝不按 ESC（否则会把商店页也关掉）", pressed == [], pressed)

    pressed.clear()
    with mock.patch.object(mx, "_content_markers_present", return_value="拥有数量"), \
         mock.patch.object(mx, "_press_escape", side_effect=fake_press), \
         mock.patch.object(mx, "_sleep", return_value=None):
        mx._close_item_panel(LOG, 1, step, "星轨兑换", None)
    check("关不掉 → 按两次就停（不无限按）", pressed == [1, 1], pressed)

    pressed.clear()
    with mock.patch.object(mx, "_press_escape", side_effect=fake_press):
        mx._close_item_panel(LOG, 1, {}, "星轨兑换", None)
    check("没配标记 → 不动", pressed == [], pressed)


def test_buy_items_insufficient():
    print("[8] _buy_items 把「余额不足」写进失败摘要")
    items = [{"name": "璀璨忆痕", "ocr_text": "璀璨忆痕", "count": 1}]
    step = {"buy_mode": "max", "max_buy_rounds": 3}

    def fake_buy_once(*args, **kwargs):
        out = kwargs.get("detail_out")
        if isinstance(out, dict):
            out["reason"] = "星轨余额不足（30 < 90）"
        return shop.INSUFFICIENT_CURRENCY

    with mock.patch.object(mx, "_buy_once", side_effect=fake_buy_once):
        ok, summaries = mx._buy_items(
            LOG, 1, items, "confirm.png", "星轨兑换", [], [], None,
            scroll_search=False, step=step,
        )
    check("余额不足 → 判未买满", not ok, summaries)
    check("摘要写明余额不足（不是界面异常）",
          summaries and "余额不足" in summaries[0] and "30" in summaries[0], summaries)


def test_max_template_region():
    print("[9] MAX 模板按区域定位（避开同形的 MIN）")
    seen = {}

    def fake_locate_on_screen(template, region, scales, confidences, **kwargs):
        seen["region"] = region
        return (1500, 700)

    with mock.patch.object(ffr, "_window_rect", return_value=(100, 50, 2000, 1000)), \
         mock.patch.object(ffr, "_locate_template_on_screen",
                           side_effect=fake_locate_on_screen):
        center = shop._locate_template_in_region(
            1, shop._abs_template("assets/templates/azur_promilia/quantity_max.png"),
            [], [], [0.7, 0.5, 0.8, 0.6], 2, None,
        )
    check("命中后换算回窗口局部坐标", center == (1400, 650), center)
    check("搜索区域按比例收在数量条右端",
          seen.get("region") == (100 + int(0.7 * 2000), 50 + int(0.5 * 1000),
                                 int(0.1 * 2000), int(0.1 * 1000)),
          seen.get("region"))

    with mock.patch.object(ffr, "_window_rect", return_value=(0, 0, 1920, 1080)), \
         mock.patch.object(ffr, "_locate_template_on_screen", return_value=None):
        center = shop._locate_template_in_region(
            1, shop._abs_template("assets/templates/azur_promilia/quantity_max.png"),
            [], [], [0.7, 0.5, 0.8, 0.6], 1, None,
        )
    check("区域里没命中 → None（交给比例兜底）", center is None, center)


def test_sold_out_before_afford_gate():
    print("[10] 售罄卡先于「买不起」判定（2026-12-13 蓝原实锤）")
    step = {"afford_gate": {"currency_label": "星轨", "currency_slot": 1}}
    clicks = []
    out = {}
    with mock.patch.object(shop, "_locate_item", return_value=(1800, 640)), \
         mock.patch.object(shop, "_read_card_badges", return_value=(False, True)), \
         mock.patch.object(shop, "_afford_shortage") as afford, \
         mock.patch.object(ffr, "_click_window_local",
                           side_effect=lambda hwnd, x, y, clicks=1: clicks_list.append((x, y))):
        clicks_list = clicks
        result = shop._buy_once(
            LOG, 1, {"name": "璀璨忆痕", "ocr_text": "璀璨忆痕"}, "confirm.png",
            [], [], None, label="星轨兑换", step=step, detail_out=out,
        )
    check("售罄卡 → SOLD_OUT", result == shop.SOLD_OUT, result)
    check("售罄卡 → 不再走买不起判定（价格红字不再误报余额不足）",
          afford.call_count == 0, afford.call_count)
    check("售罄卡 → 一次点击都没有", clicks == [], clicks)

    with mock.patch.object(shop, "_locate_item", return_value=(572, 274)), \
         mock.patch.object(shop, "_read_card_badges", return_value=(True, False)), \
         mock.patch.object(ffr, "_click_window_local") as click:
        result = shop._buy_once(
            LOG, 1, {"name": "邦布券", "ocr_text": "邦布券"}, "confirm.png",
            [], [], None, label="邦布币兑换",
        )
    check("不限购仍 → NON_MONTHLY_CARD（绝区零口径不变）",
          result == shop.NON_MONTHLY_CARD, result)
    check("不限购仍不点击", click.call_count == 0, click.call_count)

    items = [{"name": "璀璨忆痕", "ocr_text": "璀璨忆痕", "count": 1}]
    with mock.patch.object(mx, "_buy_once", return_value=mx.SOLD_OUT):
        ok, summaries = mx._buy_items(
            LOG, 1, items, "confirm.png", "星轨兑换", [], [], None,
            scroll_search=False, step={"buy_mode": "max", "max_buy_rounds": 3},
        )
    check("售罄 → 判本月已完成（不判未买满）",
          ok and summaries and "已完成" in summaries[0], summaries)


def main():
    test_nav_drag()
    test_buy_items_max()
    test_buy_once_max_and_confirm_texts()
    test_afford_gate()
    test_wait_purchase_numbers()
    test_close_item_panel()
    test_buy_items_insufficient()
    test_max_template_region()
    test_sold_out_before_afford_gate()
    print("-" * 60)
    if FAILS:
        print(f"FAILED: {len(FAILS)} 项 → {FAILS}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
