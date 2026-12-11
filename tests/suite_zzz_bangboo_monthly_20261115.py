"""2026-11-15 绝区零邦布币商店月度自动化回归。

2026-11-15 定案：信源清单→邦布币页签每月把邦布券买满（月剩余×5，50% 折扣
20 邦布币/张）；特邀帮手礼盒/浓缩型冷却液/邦布系统控件/玛瑟尔改装原件不买，
四件本页独占商品作页签特征指纹（tab_content_markers）。

为什么是独立的第三条月流程：邦布券买满后卡片整卡消失（同信号残响母带口径），
而 2026-11-08 起的采购语义是「一件没买到就看不到 = 布局变化，失败不写标记」。
若塞进 ZZZ_MONTHLY 共用流程+标记，任一步失败后的下批重跑会因先跑的那步商品
消失而永久失败，邦布币步永远轮不到——与 11-06 后勤拆分同因。故独立 flow_key、
独立 monthly_flow:ZZZ_BANGBOO_MONTHLY 门控、独立 runner（_EXTRA_MONTHLY_FLOWS
第 2 条），与主流程/后勤流程互不阻断。

跑法：.venv\\Scripts\\python.exe tests\\suite_zzz_bangboo_monthly_20261115.py
"""

from __future__ import annotations

import io
import json
import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.monthly_exchange as mx  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402

FAILURES = []
LOG = logging.getLogger("zzz_bangboo_monthly_test")
LOG.addHandler(logging.NullHandler())


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} :: {detail}")
        FAILURES.append(name)








def test_wiring():
    print("[2] 调度接线：附加流程第 2 条、独立 runner")
    extras = tbr._EXTRA_MONTHLY_FLOWS.get("ZenlessZoneZero", ())
    check("邦布币挂在绝区零附加流程第 2 条",
          len(extras) == 2 and extras[-1] == ("ZZZ_BANGBOO_MONTHLY", "绝区零邦布币商店"),
          extras)
    runner = tbr._EXTRA_MONTHLY_RUNNERS.get("ZZZ_BANGBOO_MONTHLY")
    check("runner 指向 btr.run_zzz_bangboo_monthly_background",
          runner is btr.run_zzz_bangboo_monthly_background, runner)
    with mock.patch.object(btr, "_run_monthly_flow", return_value=(True, "ok")) as run:
        ok, _ = btr.run_zzz_bangboo_monthly_background(LOG)
    check("runner 用独立 flow_key 调 _run_monthly_flow",
          ok and run.call_args[0][1] == "ZZZ_BANGBOO_MONTHLY", run.call_args)
    check("主映射不受影响（其它游戏零影响）",
          len(tbr._MONTHLY_FLOW_BY_APP) == 5
          and "ZZZ_BANGBOO_MONTHLY" not in tbr._MONTHLY_RUNNERS)


def test_rebuy_semantics():
    """邦布券月度重跑语义（桩 _buy_once，不碰真窗口）。

    - 点商品无弹窗 = 已达上限（月初重跑撞上月内已买满的主场景），不算失败；
    - 买到一半后商品消失 = 买满隐藏，按已购买处理，不算失败；
    - 一件没买到就看不到 = 布局变化/加载异常，必须失败（不写月度标记）。
    前两条是买满消失口径下的正常重跑路径，第三条保住诚实失败。
    """
    print("[3] 邦布券重跑语义（买满消失 / 部分购买 / 未找到）")
    items = [{"name": "邦布券", "count": 5, "ocr_text": "邦布券"}]

    def run_buy(results):
        calls = iter(results)

        def fake(logger, hwnd, item, confirm_template, scales, confidences, stop_check, **kw):
            return next(calls)

        with mock.patch.object(mx, "_buy_once", side_effect=fake):
            return mx._buy_items(
                LOG, 0, items, "unused_confirm.png", "邦布币兑换", [], [], None,
                scroll_search=False, step=None,
            )

    ok, summaries = run_buy([mx.NO_POPUP])
    check("点击无弹窗 → 已达上限口径，整步成功",
          ok is True and len(summaries) == 1 and "邦布券" in summaries[0] and "0/5" in summaries[0],
          summaries)

    ok, summaries = run_buy([mx.BOUGHT, mx.BOUGHT, mx.ITEM_MISSING])
    check("买到 2 张后卡片消失 → 按已购买处理，整步成功",
          ok is True and "2/5" in summaries[0], summaries)

    ok, summaries = run_buy([mx.ITEM_MISSING])
    check("一件没买到就看不到 → 失败（不写月度标记）",
          ok is False and "0/5" in summaries[0], summaries)

    ok, summaries = run_buy([mx.STOPPED])
    check("用户停止 → 整步失败", ok is False, summaries)


def main():
    test_wiring()
    test_rebuy_semantics()


if __name__ == "__main__":
    main()
    if FAILURES:
        print(f"\n{len(FAILURES)} FAILED: {FAILURES}")
        sys.exit(1)
    print("\nALL PASS")
