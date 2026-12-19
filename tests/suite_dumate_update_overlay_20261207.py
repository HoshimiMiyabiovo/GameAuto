# -*- coding: utf-8 -*-
"""DuMate 客户端更新浮层识别与「更新中跳过」口径（2026-12-07 #694）。

事故：搭子自己在下载 v1.0.101（浮层「正在下载更新...」+ 进度 + 最小化，
全屏半透明遮罩把整页压灰），「立即签到」OCR 命中 conf 1.00、点击原样被吞，
25 秒核验等不到已签到文案 → 记成「签到失败」并落失败截图。这不是签到失败。

覆盖：
[1] 判定口径：更新浮层「任意两条特征」才触发（单条不误判）；最小化按钮定位
    不误点窗口按钮；
[2] 打桩流程：浮层收起成功→继续签到并成功；收不起→返回 CLIENT_UPDATING_SKIP；
    核验途中出现浮层→收不起时立刻跳过（不白等 25s）；收起后重点能成功；
[2b] 无「最小化」的瞬时浮层（2026-12-19）：先等它自行消失→继续签到；
    等满仍不消失→才按更新中跳过；
[3] 跨层语义：run_flow 遇更新跳过不写失败取证；wool 汇总记 ⏭ 而非 ❌；
    只有整批都跳过才算整批 skipped（混合批次仍按失败侧处理）；
[4] 补跑队列：客户端更新跳过排 20 分钟补跑，不查更新日历（查不到会丢条目）。
"""

import io
import sys
from datetime import datetime
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.insert_src = None
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# 沙箱兼容 + 羊毛账本隔离（2026-12-13）：本套件会调 run_wool_flow_background，
# 它在子流程结束时就地落 `data/cache/wool_daily_state.json`；不隔离会把生产账本
# 写脏（12-13 16:02:40 把 DUMATE 的真成功改回 skipped 就是这条路径）。
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
from isolate_wool_state import install as _install_wool_state  # noqa: E402

_install_wool_state()

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.dumate_claim as dclaim  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402
from game_auto.runtime.skip_signals import (  # noqa: E402
    CLIENT_UPDATING_SKIP,
    GAME_UPDATING_SKIP,
    is_updating_skip,
    updating_skip_reason,
)

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


# 2026-12-07 #694 当帧实测文字（坐标同原图）
UPDATE_FRAME = [
    {"text": "正在下载更新...v1.0.101", "center": (880, 463)},
    {"text": "剩余28秒", "center": (813, 501)},
    {"text": "363.53 / 773.46 MB", "center": (1083, 499)},
    {"text": "最小化", "center": (1098, 563)},
    {"text": "立即签到", "center": (359, 836)},
    {"text": "本月已签5天", "center": (301, 736)},
]


def test_detection():
    print("[1] 更新浮层判定")
    check("#694 当帧识别为更新浮层", dclaim.update_overlay_present(UPDATE_FRAME))

    # 单条特征不能触发：正常页面里「剩余」是任务倒计时、「最小化」是窗口按钮
    check("只有「剩余」不误判",
          not dclaim.update_overlay_present([{"text": "剩余28秒"}, {"text": "立即签到"}]))
    check("只有「最小化」不误判",
          not dclaim.update_overlay_present([{"text": "最小化"}, {"text": "新任务"}]))
    check("正常签到页不误判",
          not dclaim.update_overlay_present(
              [{"text": "立即签到"}, {"text": "双端签到领积分+500"}, {"text": "本月已签5天"}]))
    check("空帧不误判", not dclaim.update_overlay_present([]))

    # 最小化按钮：浮层内按钮在标题下方；窗口按钮（若有）在上方，取下方最近者
    frame = [
        {"text": "最小化", "center": (1098, 40)},     # 窗口右上按钮
        {"text": "正在下载更新...v1.0.101", "center": (880, 463)},
        {"text": "最小化", "center": (1098, 563)},    # 浮层内按钮
    ]
    point = dclaim.update_minimize_point(frame)
    check("最小化定位到浮层内按钮（不点窗口按钮）", point == (1098, 563), point)
    check("无最小化时返回 None",
          dclaim.update_minimize_point([{"text": "正在下载更新"}]) is None)
    check("单个最小化直接用", dclaim.update_minimize_point(
        [{"text": "最小化", "center": (700, 800)}]) == (700, 800))


def _run_flow(ocr_sequence, *, rect=(0, 0, 1936, 1048), timeout_sec=30):
    ocr_iter = iter(ocr_sequence)
    last = []
    clock = {"t": 1_000_000.0}

    def next_ocr(*_a, **_k):
        nonlocal last
        try:
            last = next(ocr_iter)
        except StopIteration:
            pass
        return last

    def fake_sleep(sec):
        # 假时钟：sleep 推进时间，让 `_dismiss_update_overlay` 的等待窗口
        # 真的会到点结束（否则它会在一帧之内把整条 OCR 序列吃光）
        clock["t"] += max(0.0, float(sec or 0))

    with mock.patch.object(dclaim, "_window_rect", return_value=rect), \
         mock.patch.object(dclaim, "_ensure_visible", return_value=(True, "")), \
         mock.patch.object(dclaim, "_ocr", side_effect=next_ocr), \
         mock.patch.object(dclaim, "_click", return_value=True) as click, \
         mock.patch.object(dclaim, "POLL_SEC", 0.001), \
         mock.patch.object(dclaim, "MENU_WAIT_SEC", 0.01), \
         mock.patch.object(dclaim, "POINTS_PAGE_WAIT_SEC", 0.01), \
         mock.patch.object(dclaim, "VERIFY_POLL_SEC", 0.01), \
         mock.patch.object(dclaim, "UPDATE_DISMISS_WAIT_SEC", 0.05), \
         mock.patch.object(dclaim, "UPDATE_TRANSIENT_WAIT_SEC", 0.05), \
         mock.patch.object(dclaim.time, "time", side_effect=lambda: clock["t"]), \
         mock.patch.object(dclaim.time, "sleep", side_effect=fake_sleep):
        result = dclaim.claim_daily(mock.Mock(), 1234, timeout_sec=timeout_sec)
    return result, click


def test_flow():
    print("[2] 打桩流程")
    button = [{"text": "立即签到", "center": (500, 700)}]
    claimed = [{"text": "今日已签到", "center": (500, 700)}]

    # 更新浮层收起成功 → 正常签到
    result, click = _run_flow([UPDATE_FRAME, [], button, button, claimed])
    check("浮层收起后签到成功", result[0] and "签到成功" in result[1], result)
    check("先点最小化再点签到", click.call_count == 2
          and click.call_args_list[0] == mock.call(1234, 1098, 563)
          and click.call_args_list[1] == mock.call(1234, 500, 700),
          [c.args for c in click.call_args_list])

    # 收不起（更新已进入安装阶段）→ 跳过，不记失败
    result, click = _run_flow([UPDATE_FRAME, UPDATE_FRAME, UPDATE_FRAME])
    check("浮层收不起：返回客户端更新跳过",
          not result[0] and CLIENT_UPDATING_SKIP in result[1], result)
    check("收不起时不点签到按钮", click.call_count == 1, click.call_count)

    # 已签到但仍显示浮层：收不起也应跳过（而不是误判成功/失败）
    result, click = _run_flow([UPDATE_FRAME, UPDATE_FRAME, UPDATE_FRAME])
    check("跳过出口带「客户端更新中」语义", is_updating_skip(result[1]), result)

    # 核验途中出现浮层且收不起 → 立刻跳过，不白等满核验窗口
    result, click = _run_flow([button, button, UPDATE_FRAME, UPDATE_FRAME])
    check("核验途中出现浮层：跳过而非失败",
          not result[0] and is_updating_skip(result[1]) and "未出现" not in result[1], result)

    # 核验途中出现浮层但能收起 → 重点一次并成功
    result, click = _run_flow([button, button, UPDATE_FRAME, [], button, claimed])
    check("浮层收起后重点成功", result[0] and "签到成功" in result[1], result)


NO_MINIMIZE_FRAME = [
    # 2026-12-19 1.0.103 下载中的真实形态：只有标题+进度，没有「最小化」
    {"text": "正在下载更新...v1.0.103", "center": (880, 463)},
    {"text": "剩余12秒", "center": (813, 501)},
    {"text": "363.53 / 773.46 MB", "center": (1083, 499)},
    {"text": "立即签到", "center": (359, 836)},
]


def test_transient_overlay():
    print("[2b] 无「最小化」的瞬时更新浮层（2026-12-19）")
    check("无最小化按钮也识别为更新浮层", dclaim.update_overlay_present(NO_MINIMIZE_FRAME))
    check("无最小化时定位返回 None", dclaim.update_minimize_point(NO_MINIMIZE_FRAME) is None)

    button = [{"text": "立即签到", "center": (500, 700)}]
    claimed = [{"text": "今日已签到", "center": (500, 700)}]

    # 浮层下一帧自行消失（下载完成）→ 继续签到，且不应误点「最小化」
    result, click = _run_flow([NO_MINIMIZE_FRAME, [], button, button, claimed])
    check("浮层自行消失后签到成功", result[0] and "签到成功" in result[1], result)
    check("自行消失路径只点签到按钮", click.call_count == 1,
          [c.args for c in click.call_args_list])

    # 浮层等满窗口仍不消失（安装阶段/仍在下载）→ 照旧按更新中跳过
    result, click = _run_flow([NO_MINIMIZE_FRAME, NO_MINIMIZE_FRAME, NO_MINIMIZE_FRAME])
    check("浮层持续存在才跳过",
          not result[0] and is_updating_skip(result[1]), result)
    check("跳过路径不点签到按钮", click.call_count == 0, click.call_count)


def test_cross_layer():
    print("[3] 跨层跳过语义")
    check("GAME_UPDATING_SKIP 仍判为跳过", is_updating_skip(GAME_UPDATING_SKIP))
    check("CLIENT_UPDATING_SKIP 判为跳过", is_updating_skip(CLIENT_UPDATING_SKIP))
    check("普通失败不判为跳过", not is_updating_skip("步骤失败: 执行每日签到 (未出现文案)"))
    check("空消息不判为跳过", not is_updating_skip(""))
    check("updating_skip_reason 返回标准标记",
          updating_skip_reason(f"[DUMATE] 步骤失败: x ({CLIENT_UPDATING_SKIP})")
          == CLIENT_UPDATING_SKIP)

    # wool 汇总：跳过记 ⏭，不算失败
    with mock.patch.object(btr, "_start_ocr_warmup"), \
         mock.patch.object(btr, "_close_wool_flow"), \
         mock.patch("game_auto.runtime.foreground_flow_runner._load_flow_config",
                    return_value={"enabled": True}), \
         mock.patch.object(btr, "run_flow",
                           side_effect=[(False, f"[DUMATE] 步骤失败: x ({CLIENT_UPDATING_SKIP})"),
                                        (True, "[MINIMAX] 流程执行成功")]):
        ok, msg = btr.run_wool_flow_background(mock.Mock(), ["DUMATE", "MINIMAX"])
    check("跳过子流程记 ⏭ 不记 ❌", "DUMATE ⏭" in msg and "DUMATE ❌" not in msg, msg)
    check("有成功子流程时 all_ok 保持 True", ok is True, (ok, msg))
    check("汇总消息保留标准标记（可被上层再识别）", is_updating_skip(msg), msg)

    with mock.patch.object(btr, "_start_ocr_warmup"), \
         mock.patch.object(btr, "_close_wool_flow"), \
         mock.patch("game_auto.runtime.foreground_flow_runner._load_flow_config",
                    return_value={"enabled": True}), \
         mock.patch.object(btr, "run_flow",
                           side_effect=[(False, f"[DUMATE] x ({CLIENT_UPDATING_SKIP})"),
                                        (False, "[MINIMAX] 步骤失败: 未匹配")]):
        ok, msg = btr.run_wool_flow_background(mock.Mock(), ["DUMATE", "MINIMAX"])
    check("真失败仍让 all_ok=False", ok is False, (ok, msg))
    check("真失败仍记 ❌", "MINIMAX ❌" in msg, msg)

    # 整批 vs 混合
    check("全部跳过 → 整批 skipped 判定",
          tbr._all_wool_subflows_skipped(
              f"DUMATE ⏭ {CLIENT_UPDATING_SKIP} RACCOON ⏭ {CLIENT_UPDATING_SKIP}"))
    check("混合（有 ✅）不算整批跳过",
          not tbr._all_wool_subflows_skipped(f"MINIMAX ✅ DUMATE ⏭ {CLIENT_UPDATING_SKIP}"))
    check("混合（有 ❌）不算整批跳过",
          not tbr._all_wool_subflows_skipped(f"MINIMAX ❌ DUMATE ⏭ {CLIENT_UPDATING_SKIP}"))
    check("全禁用提示不算整批跳过",
          not tbr._all_wool_subflows_skipped("已跳过（全部禁用或未到刷新时间）"))


def test_retry_queue():
    print("[4] 客户端更新补跑队列")
    from game_auto.ui.bridge_views.scheduler import SchedulerView

    inst = SchedulerView.__new__(SchedulerView)
    inst._update_retry_lock = __import__("threading").RLock()
    saved = {"items": []}
    inst._load_update_retries = lambda: list(saved["items"])
    inst._save_update_retries = lambda items: saved.update(items=items)

    result = mock.Mock(app_key="WoolFlow", state="success",
                       message=f"MINIMAX ✅ DUMATE ⏭ {CLIENT_UPDATING_SKIP}",
                       success=True, script_choice=None)
    from game_auto.services.game_update_calendar import CN_TZ
    now = datetime(2026, 12, 7, 11, 30, tzinfo=CN_TZ)
    # 混合批次：整体 success，但跳过项仍要排队，且不能去查更新日历
    with mock.patch("game_auto.ui.bridge_views.scheduler.get_update_info",
                    side_effect=AssertionError("不应查更新日历")) as gui:
        inst._handle_update_retry_result(result, now=now)
    check("混合批次也排队补跑", len(saved["items"]) == 1, saved["items"])
    check("条目类型是 client_update",
          (saved["items"][0].get("kind") == "client_update") if saved["items"] else False,
          saved["items"])
    check("未调用更新日历（查不到会丢条目）", gui.call_count == 0)
    if saved["items"]:
        due = inst._parse_retry_dt(saved["items"][0]["due_at"])
        check("首次补跑延后 20 分钟",
              due is not None and (due - now).total_seconds() == 20 * 60,
              saved["items"][0].get("due_at"))

    # 纯失败（非更新）不应被 client_update 分支吞掉
    saved["items"] = []
    failed = mock.Mock(app_key="WoolFlow", state="failed",
                       message="MINIMAX ❌ 未匹配", success=False, script_choice=None)
    with mock.patch("game_auto.ui.bridge_views.scheduler.get_update_info",
                    return_value=None):
        inst._handle_update_retry_result(failed, now=now)
    check("普通失败不排队 client_update",
          all(e.get("kind") != "client_update" for e in saved["items"]), saved["items"])

    # 成功且无跳过 → 清空已有条目
    saved["items"] = [{"app_key": "WoolFlow", "kind": "client_update",
                       "date": "2026-12-07", "attempt": 0, "due_at": "2026-12-07T11:50:00"}]
    okres = mock.Mock(app_key="WoolFlow", state="success",
                      message="MINIMAX ✅ DUMATE ✅", success=True, script_choice=None)
    inst._handle_update_retry_result(okres, now=now)
    check("全成功清空补跑条目", saved["items"] == [], saved["items"])


def main():
    test_detection()
    test_flow()
    test_transient_overlay()
    test_cross_layer()
    test_retry_queue()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
