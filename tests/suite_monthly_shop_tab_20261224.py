# -*- coding: utf-8 -*-
"""月商店「商店顶层页签」回归（2026-12-24）。

背景：崩铁 4.8（12-23 11:00 开服）起点「商店」默认落在**推荐商店**（新时装
「银河潮流指南·自在游」促销页），左侧「兑换商店 / 聚灵铸星 / 外观商店…」六行
导航与顶部「星芒兑换…戏言成真」子页签**只挂在常驻商店下**；推荐商店左栏是装扮
卡片、顶栏只有两个页签。12-23 20:17 与 12-24 09:21 两次 HSR_VERSION_SHOP 失败
取证图都是推荐商店，日志里「兑换商店」20 秒零命中（每帧只扫到 6~7 个文本区，
就是左栏那几张装扮卡），随后「戏言成真」页签也判未找到。

修复：引擎新增 `_ensure_shop_tab`，step 配 `shop_tab_text` 时先确认商店停在
带目标左侧导航的顶层页签上。本套件锁这条链的判据：
[1] 默认停在推荐商店 → 点「常驻商店」→ 导航行出现 → 才算通过；
[2] 已在常驻商店（导航行可见）→ 不点顶层页签（省一次挥动，不干扰记住页签的客户端）；
[3] 顶层页签 OCR 认不到 → 回退 `shop_tab_point_frac` 点一次，仍由导航行接住；
[4] 点了没切过去 → 整步失败、不点导航、不进页签、零购买；
[5] 没配 `shop_tab_text`（绝区零/原神/余烬兑换）→ 行为完全不变；
[6] 配了 `shop_tab_text` 但没配 `nav_text` → 不制造无法验证的盲点，直接放行；
[7] 区域限定生效（顶栏左上），失败文案点明「左侧导航缺失」。

注意：套件不读仓库里的 flow_configs 做断言（2026-12-10 口径），step 全部在
本文件内构造。
"""

import logging
import sys
import unittest.mock as mock
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402
from game_auto.runtime import monthly_exchange as mx  # noqa: E402

FAILURES = []
SCALES = [1.0, 1.25]
CONFS = [0.88, 0.84]

ENTRY = (1300, 400)        # ESC 菜单里的「商店」入口
RESIDENT_TAB = (455, 72)   # 「常驻商店」页签（12-24 失败帧 1919x1079 实测位置）
NAV = (170, 382)           # 左侧「兑换商店」导航行（同 11-01 实测）
# 比例兜底坐标换算回像素 = RESIDENT_TAB，便于断言「走的是同一处」
POINT_FRAC = (455 / 1919, 72 / 1079)


def check(label, ok, detail=None):
    print(("  PASS " if ok else "  FAIL ") + label + ("" if ok or detail is None else f"  ← {detail}"))
    if not ok:
        FAILURES.append(label)


class FakeShop:
    """三态：菜单（商店入口）/ 推荐商店（左侧无导航）/ 常驻商店（左侧有导航）。"""

    def __init__(self, top_tab="recommend", tab_ocr_ok=True, switch_works=True):
        self.top_tab = top_tab
        self.tab_ocr_ok = tab_ocr_ok
        self.switch_works = switch_works
        self.page = "menu"
        self.clicks = []

    def ocr(self, text):
        """UI 上真实存在的文字：推荐商店页只有两个顶栏页签，没有兑换导航。"""
        if text == "兑换商店":
            return NAV if (self.page == "shop" and self.top_tab == "resident") else None
        if text == "常驻商店":
            return RESIDENT_TAB if (self.page == "shop" and self.tab_ocr_ok) else None
        return None

    def click(self, x, y):
        self.clicks.append((x, y))
        if (x, y) == ENTRY:
            self.page = "shop"
        elif (x, y) == RESIDENT_TAB:
            if self.switch_works:
                self.top_tab = "resident"
        elif (x, y) == NAV:
            pass
        else:
            raise AssertionError(f"意外点击坐标: {(x, y)}")


def make_step(**over):
    step = {
        "log_label": "戏言成真",
        "shop_entry_text": "商店",
        "shop_tab_text": "常驻商店",
        "shop_tab_region_frac": [0.0, 0.02, 0.32, 0.12],
        "shop_tab_point_frac": list(POINT_FRAC),
        "nav_text": "兑换商店",
        "nav_region_frac": [0.0, 0.18, 0.2, 0.95],
        "tab_text": "戏言成真",
    }
    step.update(over)
    return step


def run_case(step, fake):
    """直接跑 _open_exchange_page：只关心「商店入口 → 顶层页签 → 左侧导航 → 页签」。"""
    regions = []
    state = {"select_tab": 0}

    def fake_region_ocr(logger, hwnd, text, timeout_sec, region_frac, stop_check=None, interval=0.5):
        regions.append((text, list(region_frac)))
        return fake.ocr(text)

    def fake_ocr(logger, hwnd, text, timeout, stop_check=None, interval=0.5):
        return fake.ocr(text)

    def fake_select_tab(logger, hwnd, step_, label, tab_text, tab_template, scales, confs,
                        stop_check=None):
        # 没进常驻商店时「戏言成真」这排子页签根本不存在（真实行为）
        state["select_tab"] += 1
        if fake.page != "shop" or fake.top_tab != "resident":
            return False, f"未找到「{tab_text}」页签"
        return True, f"已切换到「{tab_text}」"

    with mock.patch.object(mx, "_find_shop_entry", lambda *a, **k: ENTRY), \
         mock.patch.object(mx, "_dismiss_login_popup_if_present", lambda *a, **k: None), \
         mock.patch.object(mx, "_press_escape", lambda hwnd: None), \
         mock.patch.object(mx, "_sleep", lambda seconds, stop_check=None: True), \
         mock.patch.object(mx, "_locate_ocr", fake_ocr), \
         mock.patch.object(mx, "_locate_ocr_region", fake_region_ocr), \
         mock.patch.object(mx, "_frac_point", lambda hwnd, frac: RESIDENT_TAB), \
         mock.patch.object(mx, "_select_tab", fake_select_tab), \
         mock.patch.object(ffr, "_click_window_local",
                           lambda hwnd, x, y, clicks=1, interval=0.2, background=False: fake.click(x, y)):
        ok, msg = mx._open_exchange_page(
            logging.getLogger("suite"), 1234, step, "戏言成真", SCALES, CONFS, None)
    return ok, msg, fake, regions, state


def test_switch_from_recommend():
    print("[1] 默认停在推荐商店 → 点「常驻商店」后才进得去兑换商店")
    ok, msg, fake, regions, state = run_case(make_step(), FakeShop())
    check("整体成功", ok is True, msg)
    check("点击顺序：商店入口 → 常驻商店 → 兑换商店",
          fake.clicks == [ENTRY, RESIDENT_TAB, NAV], f"{fake.clicks}")
    check("顶层页签走顶栏左上区域（避开左栏装扮卡）",
          ("常驻商店", [0.0, 0.02, 0.32, 0.12]) in regions, f"{regions}")
    check("切完后正常进页签", state["select_tab"] == 1 and fake.top_tab == "resident",
          f"{state} top_tab={fake.top_tab}")


def test_already_resident():
    print("[2] 已在常驻商店（导航行可见）→ 不点顶层页签")
    ok, msg, fake, _, _ = run_case(make_step(), FakeShop(top_tab="resident"))
    check("整体成功", ok is True, msg)
    check("点击顺序：商店入口 → 兑换商店（没有多余的页签点击）",
          fake.clicks == [ENTRY, NAV], f"{fake.clicks}")


def test_point_frac_fallback():
    print("[3] 顶层页签 OCR 认不到 → 比例坐标兜底，仍由导航行接住")
    ok, msg, fake, _, _ = run_case(make_step(), FakeShop(tab_ocr_ok=False))
    check("整体成功", ok is True, msg)
    check("兜底点在「常驻商店」页签位置",
          fake.clicks == [ENTRY, RESIDENT_TAB, NAV], f"{fake.clicks}")


def test_switch_failed():
    print("[4] 点了顶层页签但没切过去 → 整步失败、零购买")
    ok, msg, fake, _, state = run_case(make_step(), FakeShop(switch_works=False))
    check("整步失败", ok is False, msg)
    check("失败原因写明顶层页签没切过去",
          "常驻商店" in msg and "兑换商店" in msg, msg)
    check("不点导航行", NAV not in fake.clicks, f"{fake.clicks}")
    check("不尝试点子页签", state["select_tab"] == 0, f"{state}")


def test_without_shop_tab():
    print("[5] 没配 shop_tab_text（绝区零/原神/余烬兑换）→ 行为完全不变")
    step = make_step()
    for key in ("shop_tab_text", "shop_tab_region_frac", "shop_tab_point_frac"):
        step.pop(key, None)
    ok, msg, fake, _, _ = run_case(step, FakeShop(top_tab="resident"))
    check("在常驻商店页照旧成功", ok is True and fake.clicks == [ENTRY, NAV],
          f"{fake.clicks} / {msg}")

    ok2, msg2, fake2, _, _ = run_case(step, FakeShop())
    check("停在推荐商店时不再死等（失败文案点明导航缺失）",
          ok2 is False and "左侧导航缺失" in msg2, msg2)
    check("失败时零点击（除入口）", fake2.clicks == [ENTRY], f"{fake2.clicks}")


def test_tab_without_nav_text():
    print("[6] 配了 shop_tab_text 却没有 nav_text → 不制造无法验证的盲点")
    step = make_step(nav_text="", nav_region_frac=None)
    ok, _, fake, _, state = run_case(step, FakeShop())
    check("不点任何顶层页签", fake.clicks == [ENTRY], f"{fake.clicks}")
    check("不假装成功（子页签判据照旧拦下）", ok is False and state["select_tab"] >= 1, f"{state}")


def test_wiring():
    print("[7] 接线锚点（存在性用 hasattr，不锁源码文案）")
    check("引擎有 _ensure_shop_tab", hasattr(mx, "_ensure_shop_tab"))
    check("常量齐备",
          all(hasattr(mx, n) for n in ("SHOP_TAB_ATTEMPTS", "SHOP_TAB_PROBE_SEC", "SHOP_TAB_CONFIRM_SEC")))


def main():
    test_switch_from_recommend()
    test_already_resident()
    test_point_frac_fallback()
    test_switch_failed()
    test_without_shop_tab()
    test_tab_without_nav_text()
    test_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
