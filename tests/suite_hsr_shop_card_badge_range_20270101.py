# -*- coding: utf-8 -*-
"""崩铁戏言成真：商品卡「已售罄」角标按本卡纵向区间归属（2027-01-01）。

事故（2026-12-27 首跑，采购后截图 data/artifacts/monthly_shop/20261227_103322_戏言成真_采购后.jpg）：
自塑尘脂、遗器残骸买完后轮到最后一件「孤星明尘」（货架 可兑换 2/2 仍在卖），
`_buy_once` 的 `_read_card_badges` 以商品名中心为圆心、dy_tol=300 扫角标，
把**正下方自塑尘脂卡**的「已售罄」角标算到了孤星明尘头上 → 返回 SOLD_OUT →
摘要写成「孤星明尘: 月度券已售罄，本月已完成」、version_cycle 标记照写，整期漏买。

实测 OCR 坐标（1920x1080 窗口局部，960x540 证据图 ×2）：
- 孤星明尘×100 名字中心 (432, 408)
- 同卡「可兑换：2/2」角标中心 (378, 236) → dy = -172px（上方）
- 下方自塑尘脂卡「已售罄」角标中心 (358, 556) → dy = +148px（下方）
- 自塑尘脂名字中心 (432, 728) → 其本卡「已售罄」角标 dy = -172px
行距 320px，本卡角标恒在商品名上方 ~0.16 窗高，旧 dy_tol=300 同时覆盖下方邻卡。

修复：`_read_card_badges` 新增可选 `dy_range`（相对商品名中心的纵向像素区间）；
`_buy_once` 从 `step.card_badge_dy_range_frac` × 窗高换算后传入（崩铁配 [-0.22,-0.08]）。
不配时保持旧 dy_tol 口径（绝区零/蓝原零回归）。

本套件锁：
  [1] 旧口径复现：不配 dy_range 时孤星明尘被下方「已售罄」误判售罄；
  [2] 配 dy_range 后：孤星明尘不判售罄，下方自塑尘脂仍正确判售罄；
  [3] `_card_badge_dy_range` 换算/缺省/坏配置/无窗口尺寸容错；
  [4] `_buy_once` 端到端：带 frac 配置时绕过售罄闸门去点击（返回 NOT_FULL 而非
      SOLD_OUT），不带配置仍按旧口径 SOLD_OUT 零点击。
"""

from __future__ import annotations

import io
import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.ocr_click_tester as oct_  # noqa: E402
import game_auto.runtime.zzz_monthly_shop as shop  # noqa: E402

FAILURES = []
LOG = logging.getLogger("hsr_shop_card_badge_range_test")
LOG.addHandler(logging.NullHandler())

# 2026-12-27 证据图 OCR 实测（换算到 1920x1080 窗口局部坐标）
HSR_ROWS = [
    {"text": "可兑换：2/2", "center": (378, 236)},       # 孤星明尘本卡角标
    {"text": "孤星明尘×100", "center": (432, 408)},       # 目标商品名
    {"text": "已售罄", "center": (358, 556)},             # 正下方自塑尘脂卡角标（会串）
    {"text": "已售帮", "center": (600, 556)},             # 邻列遗器残骸卡角标
    {"text": "自塑尘脂", "center": (432, 728)},
]

HSR_FRAC = [-0.22, -0.08]
HSR_DY_RANGE = (-237, -86)  # 1080 窗高 × frac


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} :: {detail}")
        FAILURES.append(name)


def test_old_behavior_repro():
    print("[1] 旧口径复现：不配 dy_range 会被下方邻卡「已售罄」串中")
    with mock.patch.object(oct_, "ocr_window_content", return_value=list(HSR_ROWS)):
        u, s = shop._read_card_badges(LOG, 1, (432, 408))
    check("旧口径孤星明尘被误判已售罄（复现 12-27 事故）", u is False and s is True, (u, s))


def test_dy_range_scopes_own_card():
    print("[2] 配 dy_range 后只认本卡上方角标")
    with mock.patch.object(oct_, "ocr_window_content", return_value=list(HSR_ROWS)):
        u, s = shop._read_card_badges(LOG, 1, (432, 408), dy_range=HSR_DY_RANGE)
        check("孤星明尘（可兑换 2/2）不被下方「已售罄」串中", u is False and s is False, (u, s))
        # 同卡在售：上方角标是「可兑换：2/2」，也不该命中不限购
        u2, s2 = shop._read_card_badges(LOG, 1, (432, 728), dy_range=HSR_DY_RANGE)
        check("自塑尘脂自身已售罄仍正确判 True", u2 is False and s2 is True, (u2, s2))
        # 「已售帮」OCR 抖动、且位于下方邻列：同样不得误伤
        rows = [{"text": "孤星明尘×100", "center": (432, 408)},
                {"text": "已售帮", "center": (358, 556)}]
    with mock.patch.object(oct_, "ocr_window_content", return_value=rows):
        u3, s3 = shop._read_card_badges(LOG, 1, (432, 408), dy_range=HSR_DY_RANGE)
        check("下方「已售帮」抖动同样被挡在区间外", u3 is False and s3 is False, (u3, s3))


def test_dy_range_config_parsing():
    print("[3] _card_badge_dy_range 换算与容错")
    with mock.patch.object(ffr, "_window_rect", return_value=(0, 0, 1920, 1080)):
        got = shop._card_badge_dy_range({"card_badge_dy_range_frac": HSR_FRAC}, 1)
        check("1920x1080 + [-0.22,-0.08] → (-237,-86)", got == HSR_DY_RANGE, got)
        check("缺省配置 → None（走旧口径）",
              shop._card_badge_dy_range({}, 1) is None)
        check("None step → None", shop._card_badge_dy_range(None, 1) is None)
        check("坏长度 → None",
              shop._card_badge_dy_range({"card_badge_dy_range_frac": [-0.2]}, 1) is None)
        check("上下界写反 → None",
              shop._card_badge_dy_range({"card_badge_dy_range_frac": [-0.08, -0.22]}, 1) is None)
        check("非数字 → None",
              shop._card_badge_dy_range({"card_badge_dy_range_frac": ["a", "b"]}, 1) is None)
    with mock.patch.object(ffr, "_window_rect", return_value=None):
        got2 = shop._card_badge_dy_range({"card_badge_dy_range_frac": HSR_FRAC}, 1)
        check("取不到窗口尺寸 → None（退回旧口径，不崩）", got2 is None, got2)


def _run_buy_once(step):
    clicks = []

    def fake_click(hwnd, x, y, **kwargs):
        clicks.append((x, y))

    with mock.patch.object(ffr, "_window_rect", return_value=(0, 0, 1920, 1080)), \
         mock.patch.object(oct_, "ocr_window_content", return_value=list(HSR_ROWS)), \
         mock.patch.object(shop, "_locate_item", return_value=(432, 408)), \
         mock.patch.object(shop, "_sleep", return_value=True), \
         mock.patch.object(shop, "_locate_confirm_button", return_value=(None, None)), \
         mock.patch.object(shop, "_read_item_remaining", return_value=2), \
         mock.patch.object(ffr, "_click_window_local", side_effect=fake_click):
        result = shop._buy_once(
            LOG, 1, {"name": "孤星明尘", "ocr_text": "孤星明尘", "count": 2},
            "confirm.png", [1.0], [0.8], None, label="戏言成真",
            step=step,
        )
    return result, clicks


def test_buy_once_end_to_end():
    print("[4] _buy_once：带 card_badge_dy_range_frac 不再误判售罄")
    step_new = {"card_badge_dy_range_frac": HSR_FRAC}
    result, clicks = _run_buy_once(step_new)
    check("带 frac 配置 → 不返回 SOLD_OUT，点开商品卡走购买链路",
          result == shop.NOT_FULL and len(clicks) >= 1, (result, clicks))
    result_old, clicks_old = _run_buy_once({})
    check("不带 frac 配置（旧口径）仍返回 SOLD_OUT 零点击",
          result_old == shop.SOLD_OUT and clicks_old == [], (result_old, clicks_old))


def main():
    test_old_behavior_repro()
    test_dy_range_scopes_own_card()
    test_dy_range_config_parsing()
    test_buy_once_end_to_end()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
