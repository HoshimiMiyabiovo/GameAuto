"""2026-12-03 绝区零邦布币「不限购」常驻券护栏回归。

背景（真实事故 #630 / #638，同日两次同型）：
邦布币页改版后主货架多出一张**常驻「不限购」邦布券**（原价 40 邦布币），
月度 5 折券挪到底部「珍藏兑换」条、买完显示「已售罄」。商品模板只裁图标区，
两张卡图标一模一样 → 模板命中常驻券就点，每跑一次白扣 40 币；而剩下 4 张带
「月剩余」的卡（礼盒1/冷却液10/控件25/玛瑟尔1）一个数没变，防假成功签名恒为
(1,1,10,25) → 判假成功、月度标记不落 → 下批再扣 40，可无限循环。

本套件锁定四件事：
  1. 卡片命中「不限购」→ 返回 NON_MONTHLY_CARD，**绝不点击**（拦在白扣之前）；
  2. 「不限购」+ 月度券「已售罄」→ 判本月已完成（用户口径：手动买完要算完成）；
  3. 「不限购」但没看到售罄 → 诚实失败，不写月度标记（否则下月永远不买）；
  4. 判据抗 OCR 抖动与邻卡串扰（已售罄会读成「已售帮」；卡片横向间距 ~218px，
     圆形半径 320 会把邻卡的「不限购」收进来）。

跑法：.venv\\Scripts\\python.exe tests\\suite_zzz_bangboo_non_monthly_20261203.py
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

import game_auto.runtime.monthly_exchange as mx  # noqa: E402
import game_auto.runtime.zzz_monthly_shop as zs  # noqa: E402

FAILURES = []
LOG = logging.getLogger("zzz_bangboo_non_monthly_test")
LOG.addHandler(logging.NullHandler())

# 12-03 采购后截图（1920x1080 逻辑坐标）实测 OCR 结果，只保留判据用到的行。
# 主货架：邦布券 572 / 玛瑟尔 790 / 礼盒 1010 / 冷却液 1232 / 控件 1452 / 丁尼 1676，
# 角标行 y≈223，商品名行 y≈137。
REAL_OCR_ROWS = [
    {"text": "邦布券", "center": (572, 274)},
    {"text": "不限购", "center": (572, 446)},          # 主货架常驻券角标
    {"text": "玛瑟尔改装原件", "center": (790, 274)},
    {"text": "月制余×1", "center": (790, 446)},        # OCR 把「月剩余」读成「月制余」
    {"text": "『特邀邦手」礼盒", "center": (1010, 274)},
    {"text": "月剩余×1", "center": (1010, 446)},
    {"text": "浓缩型冷却液", "center": (1232, 274)},
    {"text": "月剩余×10", "center": (1232, 446)},
    {"text": "邦布系统控件", "center": (1452, 274)},
    {"text": "月剩余×25", "center": (1452, 446)},
    {"text": "丁尼", "center": (1676, 274)},
    {"text": "不限购", "center": (1676, 446)},          # 邻卡（丁尼）也有不限购
    {"text": "珍藏兑换", "center": (180, 512)},
    {"text": "邦布券", "center": (570, 646)},           # 底部珍藏条那格
    {"text": "×1", "center": (566, 794)},
    {"text": "Q刷新28天", "center": (572, 816)},
    {"text": "已售帮", "center": (622, 886)},           # 「已售罄」OCR 抖动写法
]


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} :: {detail}")
        FAILURES.append(name)


def _patch_ocr(rows):
    """把 ocr_window_content 打桩成给定行，返回 context manager。"""
    return mock.patch.object(
        zs, "ocr_window_content", create=True, side_effect=lambda *a, **k: list(rows),
    )


def _ocr_module():
    """ocrc_click_tester 模块（真实函数在那边，桩也要打在那边）。"""
    import game_auto.runtime.ocr_click_tester as oct_

    return oct_


def test_badge_column_alignment():
    print("[1] 卡片角标判据：列对齐，不串邻卡")
    oct_ = _ocr_module()
    with mock.patch.object(oct_, "ocr_window_content", return_value=list(REAL_OCR_ROWS)):
        # 主货架邦布券：命中不限购
        u, s = zs._read_card_badges(LOG, 1, (572, 274))
        check("主货架邦布券 → 不限购=True", u is True and s is False, (u, s))
        # 中间四张月剩余卡：不能被邻卡的「不限购」串到（圆形 320 会串）
        for name, cx in (("玛瑟尔", 790), ("礼盒", 1010), ("冷却液", 1232), ("控件", 1452)):
            u, s = zs._read_card_badges(LOG, 1, (cx, 274))
            check(f"{name} 不被邻卡不限购串扰", u is False and s is False, (u, s))
        # 丁尼确实是不限购（自身角标），这是正确的
        u, _s = zs._read_card_badges(LOG, 1, (1676, 274))
        check("丁尼自身是不限购（判 True 正确）", u is True, u)


def test_sold_out_anchor():
    print("[2] 月度份额售罄：名字锚定 + OCR 抖动容错")
    oct_ = _ocr_module()
    with mock.patch.object(oct_, "ocr_window_content", return_value=list(REAL_OCR_ROWS)):
        check("「已售帮」抖动写法仍判售罄（名字锚定）",
              zs._monthly_share_sold_out(LOG, 1) is True)
    # 只有主货架券、没有任何售罄 → 不能判完成
    rows = [r for r in REAL_OCR_ROWS if "已售" not in r["text"] and "售罄" not in r["text"]]
    with mock.patch.object(oct_, "ocr_window_content", return_value=rows):
        check("没有售罄标记 → 不判完成", zs._monthly_share_sold_out(LOG, 1) is False)
    # 售罄挂在别的格（远离邦布券名字）→ 不能判完成
    far = [{"text": "邦布券", "center": (570, 646)},
           {"text": "已售罄", "center": (1700, 886)}]
    with mock.patch.object(oct_, "ocr_window_content", return_value=far):
        check("售罄离邦布券名字太远 → 不判完成",
              zs._monthly_share_sold_out(LOG, 1) is False)


def test_buy_once_refuses_click():
    print("[3] _buy_once：命中不限购 → NON_MONTHLY_CARD，不点击")
    oct_ = _ocr_module()
    with mock.patch.object(zs, "_locate_item", return_value=(572, 274)), \
         mock.patch.object(oct_, "ocr_window_content", return_value=list(REAL_OCR_ROWS)), \
         mock.patch.object(zs, "_click_window_local", create=True) as click:
        result = zs._buy_once(
            LOG, 1, {"name": "邦布券", "ocr_text": "邦布券"},
            "confirm.png", [1.0], [0.8], None, label="邦布币兑换",
        )
    check("返回 NON_MONTHLY_CARD", result == zs.NON_MONTHLY_CARD, result)
    check("从未点击（白扣 40 币的入口被堵死）", click.call_count == 0, click.call_count)


def run_buy(results, sold_out):
    calls = iter(results)

    def fake(*a, **k):
        return next(calls)

    items = [{"name": "邦布券", "count": 5, "ocr_text": "邦布券"}]
    with mock.patch.object(mx, "_buy_once", side_effect=fake), \
         mock.patch.object(mx, "_monthly_share_sold_out", return_value=sold_out):
        return mx._buy_items(
            LOG, 1, items, "confirm.png", "邦布币兑换", [], [], None,
            scroll_search=False, step=None,
        )


def test_completion_semantics():
    print("[4] 收口语义：售罄=已完成 / 仅常驻券=诚实失败")

    ok, summaries = run_buy([mx.NON_MONTHLY_CARD], sold_out=True)
    check("不限购 + 已售罄 → 判本月已完成（用户：手动买完算完成）",
          ok is True and any("已售罄" in s and "已完成" in s for s in summaries),
          summaries)

    ok, summaries = run_buy([mx.NON_MONTHLY_CARD], sold_out=False)
    check("不限购但没看到售罄 → 失败（不写月度标记，下月才会继续买）",
          ok is False and any("不能按已购买处理" in s for s in summaries), summaries)

    # 买到一部分后才只剩常驻券 + 售罄 → 已完成
    ok, summaries = run_buy([mx.BOUGHT, mx.NON_MONTHLY_CARD], sold_out=True)
    check("买到 1 张后剩常驻券 + 售罄 → 已完成",
          ok is True and any("已售罄" in s for s in summaries), summaries)


def test_legacy_paths_untouched():
    print("[5] 旧路径零回归：正常购买/已达上限仍原样")
    ok, summaries = run_buy([mx.BOUGHT] * 5, sold_out=False)
    check("正常买满 5/5 不受影响",
          ok is True and any("5/5" in s for s in summaries), summaries)
    ok, summaries = run_buy([mx.NO_POPUP], sold_out=False)
    check("点击无弹窗仍按已达上限（不计失败）",
          ok is True and any("0/5" in s for s in summaries), summaries)


def main():
    test_badge_column_alignment()
    test_sold_out_anchor()
    test_buy_once_refuses_click()
    test_completion_semantics()
    test_legacy_paths_untouched()


if __name__ == "__main__":
    main()
    if FAILURES:
        print(f"\n{len(FAILURES)} FAILED: {FAILURES}")
        sys.exit(1)
    print("\nALL PASS")
