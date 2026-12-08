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


def test_config():
    print("[1] AZUR_MONTHLY 配置")
    profile = {p.app_key: p for p in iter_profiles()}.get("AzurPromilia")
    check("档案存在", profile is not None)
    check("monthly_flow=AZUR_MONTHLY", getattr(profile, "monthly_flow", "") == "AZUR_MONTHLY")
    check("monthly_label 非空", bool(getattr(profile, "monthly_label", "")))

    for path in ("flow_configs.json", "flow_configs.example.json"):
        cfg = load_cfg(path)
        check(f"{path} 有 AZUR_MONTHLY", cfg is not None)
        if not cfg:
            continue
        steps = cfg.get("steps") or []
        # 2026-12-03 用户口径：必须经官方启动器启动，禁止直拉 AzurPromilia.exe。
        # 步骤链变成 启动游戏 → 等游戏进程 → 进主世界 → 月商店。
        check(f"{path} 四步：启动器 click → wait_process → azur_enter_main → monthly_exchange",
              [s.get("action") for s in steps]
              == ["click_template", "wait_process", "azur_enter_main", "monthly_exchange"],
              [s.get("action") for s in steps])
        check(f"{path} 走官方启动器（exe_from_official_launcher）",
              cfg.get("exe_from_official_launcher") == "AzurPromilia"
              and not cfg.get("exe_from_game")
              and not cfg.get("exe_path"),
              {"exe_from_official_launcher": cfg.get("exe_from_official_launcher"),
               "exe_from_game": cfg.get("exe_from_game"), "exe_path": cfg.get("exe_path")})
        if steps:
            launch = steps[0]
            check(f"{path} 启动器按钮文案",
                  "启动游戏" in (launch.get("target_text") or []),
                  launch.get("target_text"))
            check(f"{path} 启动器不点就跳过（已登录直接进游戏）",
                  launch.get("optional_if_missing") is True)
            wait_step = steps[1]
            check(f"{path} 等的是游戏本体进程",
                  wait_step.get("process_name") == "AzurPromilia.exe"
                  and wait_step.get("switch_window_to_process") is True)
            # launcher.exe 是通用启动器名，禁止进 window_process_names
            # （close_flow_processes 按名兜底会误杀别家启动器，2026-12-03 探针实锤）。
            check(f"{path} 窗口只认游戏本体进程",
                  cfg.get("window_process_names") == ["AzurPromilia.exe"],
                  cfg.get("window_process_names"))
            check(f"{path} 关闭时不按名兜底清理",
                  cfg.get("close_process_on_fail") is False
                  and cfg.get("close_process_on_finish") is False,
                  {"fail": cfg.get("close_process_on_fail"),
                   "finish": cfg.get("close_process_on_finish")})
        step = steps[-1]
        check(f"{path} 买满模式", step.get("buy_mode") == "max")
        check(f"{path} 底部导航拖动", isinstance(step.get("nav_drag"), dict))
        check(f"{path} 页签内容校验", step.get("tab_content_markers"))
        check(f"{path} 两件忆痕（纯粹忆痕不买，2026-11-29 拍板）",
              [it.get("name") for it in step.get("items") or []]
              == ["璀璨忆痕", "析光忆痕"],
              step.get("items"))
        check(f"{path} 购买证据标签", (step.get("purchase_verify") or {}).get("labels") == ["本月限购"])
        mx_point = [float(v) for v in (step.get("quantity_max_point_frac") or [])]
        check(
            f"{path} MAX 比例坐标按实测圆心（0.746/0.578，12-06 实锤旧值 0.736 点在圆外）",
            len(mx_point) == 2 and abs(mx_point[0] - 0.746) < 0.002 and abs(mx_point[1] - 0.578) < 0.002,
            step.get("quantity_max_point_frac"),
        )
        check(
            f"{path} MAX 模板限定区域（避开同形的 MIN）",
            isinstance(step.get("quantity_max_region_frac"), list)
            and len(step.get("quantity_max_region_frac")) == 4,
            step.get("quantity_max_region_frac"),
        )
        check(f"{path} 成交判据走数字", step.get("confirm_verify_numbers") is True)
        gate = step.get("afford_gate") or {}
        check(
            f"{path} 买不起门控（星轨余额/价格红字）",
            isinstance(gate, dict) and gate.get("currency_label") == "星轨"
            and gate.get("currency_slot") == 1,
            gate,
        )
        check(
            f"{path} 详情面板标记（每件处理后关面板）",
            step.get("item_panel_markers") == ["拥有数量"],
            step.get("item_panel_markers"),
        )
        check(f"{path} 确认词表含兑换", step.get("confirm_texts") == ["兑换"])
        for key in ("shop_entry_template", "confirm_template", "exit_marker_template",
                    "quantity_max_template"):
            rel = step.get(key)
            check(f"{path} {key} 存在", bool(rel) and (PROJECT_ROOT / rel).is_file(), rel)
        for it in step.get("items") or []:
            rel = it.get("template")
            check(f"{path} 商品模板 {it.get('name')}", bool(rel) and (PROJECT_ROOT / rel).is_file(), rel)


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


def main():
    test_config()
    test_nav_drag()
    test_buy_items_max()
    test_buy_once_max_and_confirm_texts()
    test_afford_gate()
    test_wait_purchase_numbers()
    test_close_item_panel()
    test_buy_items_insufficient()
    test_max_template_region()
    print("-" * 60)
    if FAILS:
        print(f"FAILED: {len(FAILS)} 项 → {FAILS}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
