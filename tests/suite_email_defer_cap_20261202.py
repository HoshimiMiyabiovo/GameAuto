"""日报推迟上限 + 卡死兜底回归测试（2026-12-02）。

背景：日报统一推迟到「当天所有批次 + 定时任务 + 更新补跑」结束后发送，
但待发报告只存内存。当天异环补跑卡死在启动器 40+ 分钟、程序中途被关，
累积的日报彻底丢失（用户发现"今天又没有发邮件"）。本次加两道保险：
  1) 收尾推迟满 2h 仍没等到全部结束 → 先发掉已累积的报告；
  2) 批次运行中推迟满 30min（批次卡在收尾补跑等内部步骤）→
     30s tick 里 _check_email_stuck 兜发。
关机不参与强制发送，仍按原逻辑等全部任务结束；防重复改为缓冲驱动
（发送后清空缓冲，当天后续批次有新报告补发续报）。

纯 mock，不启动 GUI。用 UiBridge.__new__ 绕过 QApplication，断言：
  1. 首次收尾推迟：deferred_since 被记录、缓冲累积、不发信
  2. 推迟 <2h 再次收尾：继续推迟不发
  3. 推迟 ≥2h 收尾：强制发送、缓冲清空、deferred_since 复位、关机仍推迟
  4. _check_email_stuck 收尾推迟态：运行中+推迟满 30min 才兜发；未满/非运行/无待发不发
  5. 缓冲空不发
  6. 发送失败内容回缓冲，下次触发重试
  7. 兜发后当天后续批次有新报告 → 补发续报
  8. 关机等发信结束后才调度（沿用旧约定）
2026-12-03 补：批次中途卡死（收尾 finally 永远到不了）时，12-02 版两道
保险全部失明（缓冲空 + deferred_since 未建立），当天日报再丢一次。新增：
  9. on_after_app 实时缓冲单任务 report_lines + 刷新任务动静时间戳
 10. 批次中途 30min 无任务动静且缓冲非空 → 兜发部分日报（正文带标注行）
 11. 复现 12-03 场景：11 个任务跑完后第 12 个卡死 70 分钟 → 兜发不丢
 12. 中途兜底不触发条件：未运行/缓冲空/无进度基准/未满 30min

跑法：.venv\\Scripts\\python.exe tests\\suite_email_defer_cap_20261202.py
"""

import sys
import threading
import time

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"))

from game_auto.runtime import task_batch_runner  # noqa: E402
from game_auto.ui.bridge import UiBridge  # noqa: E402
from game_auto.ui.bridge_views.automation import (  # noqa: E402
    EMAIL_FORCE_AFTER_SEC,
    EMAIL_STUCK_AFTER_SEC,
)

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class FakeResult:
    def __init__(self, lines):
        self.report = list(lines)
        self.warnings = []
        self.app_key = "ZenlessZoneZero"
        self.state = "success"
        self.success = True
        self.message = ""


class FakeTaskResult:
    """on_after_app 收到的单任务结果（对应真实 TaskAppResult 的相关字段）。"""

    def __init__(self, lines):
        self.app_key = "ZenlessZoneZero"
        self.state = "success"
        self.success = True
        self.message = ""
        self.report_lines = list(lines)


def make_bridge():
    b = UiBridge.__new__(UiBridge)
    b._is_running = False
    b._run_generation = 1
    b._email_pending = False
    b._email_sent_date = ""
    b._email_report = []
    b._email_warnings = []
    b._email_deferred_since = None
    b._email_last_progress_ts = None
    b._email_send_lock = threading.Lock()
    b._active_email_thread = None
    b._shutdown_pending = False
    b._shutdown_deferred = False
    b._shutdown_scheduled = False
    b.pending_followups = []
    b.sent = []
    b.shutdowns = []
    b.events = []
    b.toasts = []
    b._request_toast = lambda msg, color=None: b.toasts.append(msg)
    b.emit_event = lambda *a, **k: None
    b.loadDailyProgress = lambda: None
    b._get_controller = lambda: object()
    b._handle_update_retry_result = lambda result: None
    b._unfired_scheduled_today = lambda: list(b.pending_followups)
    b._pending_update_retries = lambda: []

    def fake_send(automation_report, automation_warnings):
        b.events.append("email_start")
        b.sent.append((list(automation_report), list(automation_warnings)))
        b.events.append("email_end")
        return True, ""

    def fake_shutdown(delay=60):
        b.events.append("shutdown")
        b.shutdowns.append(delay)
        b._shutdown_scheduled = True
        return True

    b._send_daily_email_report = fake_send
    b._schedule_shutdown = fake_shutdown
    return b


def run_backend(b, lines, email, shutdown):
    fake = FakeResult(lines)
    original = task_batch_runner.run_task_batch

    def fake_run(controller, targets, hooks=None, force_rerun=False):
        return fake

    task_batch_runner.run_task_batch = fake_run
    try:
        b._run_automation_backend([{"app_key": "ZenlessZoneZero"}], False, email, shutdown)
    finally:
        task_batch_runner.run_task_batch = original


def run_backend_with_hooks(b, task_lines, batch_report, email, shutdown):
    """模拟批次：先触发 on_before_app/on_after_app 再正常收尾返回。

    对应真实 run_task_batch 的调用时序，用于验证中途实时缓冲。
    """
    fake = FakeResult(batch_report)
    original = task_batch_runner.run_task_batch

    def fake_run(controller, targets, hooks=None, force_rerun=False):
        if hooks is not None:
            if hooks.on_before_app is not None:
                hooks.on_before_app("ZenlessZoneZero", "绝区零", "OneDragon")
            if hooks.on_after_app is not None:
                hooks.on_after_app(FakeTaskResult(task_lines))
        return fake

    task_batch_runner.run_task_batch = fake_run
    try:
        b._run_automation_backend([{"app_key": "ZenlessZoneZero"}], False, email, shutdown)
    finally:
        task_batch_runner.run_task_batch = original


def wait_until(predicate, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_first_defer_records_since():
    print("[1] 首次收尾推迟：记录 deferred_since、缓冲累积、不发信")
    b = make_bridge()
    b.pending_followups = [{"id": "later-1130"}]
    run_backend(b, ["✅ 主批次完成"], True, True)
    check("不发信", b.sent == [], b.sent)
    check("邮件转入待发", b._email_pending is True)
    check("报告已累积", b._email_report == ["✅ 主批次完成"], b._email_report)
    check("deferred_since 已记录", b._email_deferred_since is not None, b._email_deferred_since)
    check("deferred_since 记录的是现在", abs(time.time() - b._email_deferred_since) < 5)
    check("关机转入推迟", b._shutdown_deferred is True)

    # 推迟未满上限的再次收尾：继续推迟、不发
    b._email_deferred_since = time.time() - (EMAIL_FORCE_AFTER_SEC - 600)
    run_backend(b, ["✅ 第二批完成"], True, True)
    check("未满上限仍不发信", b.sent == [], b.sent)
    check("两批报告都在缓冲", b._email_report == ["✅ 主批次完成", "✅ 第二批完成"], b._email_report)
    check("deferred_since 保持首次时刻", b._email_deferred_since is not None
          and b._email_deferred_since < time.time() - (EMAIL_FORCE_AFTER_SEC - 700))


def test_force_send_after_cap():
    print("[2] 推迟满 2h 收尾：强制发送缓冲，关机仍推迟")
    b = make_bridge()
    b.pending_followups = [{"id": "later"}]
    run_backend(b, ["✅ 主批次完成"], True, True)
    b._email_deferred_since = time.time() - (EMAIL_FORCE_AFTER_SEC + 60)
    b.pending_followups = [{"id": "still-later"}]
    run_backend(b, ["✅ 卡住的批次完成"], True, True)
    check("满上限强制发信", wait_until(lambda: len(b.sent) == 1), b.sent)
    check("邮件包含两批累积", b.sent and b.sent[0][0] == ["✅ 主批次完成", "✅ 卡住的批次完成"], b.sent)
    check("缓冲已清空", b._email_report == [] and b._email_warnings == [])
    check("pending 已复位", b._email_pending is False)
    check("deferred_since 已复位", b._email_deferred_since is None)
    check("记录当日已发日期", bool(b._email_sent_date), b._email_sent_date)
    check("有提示 toast", any("先发送已累积的日报" in t for t in b.toasts), b.toasts)
    # 关机不参与强制发送：剩余任务没跑完，关机继续推迟
    check("关机不强制执行", b.shutdowns == [], b.shutdowns)
    check("关机仍处于推迟", b._shutdown_pending is True and b._shutdown_deferred is True)

    # 剩余任务跑完的正常收尾：缓冲空不发信，关机正常执行
    b.pending_followups = []
    run_backend(b, ["✅ 补跑批次完成"], False, True)
    check("缓冲空不再发信", len(b.sent) == 1, b.sent)
    check("关机等全部结束后执行", wait_until(lambda: len(b.shutdowns) == 1), b.shutdowns)


def test_email_stuck_guard():
    print("[3] 卡死兜底：运行中 + 推迟满 30min 才兜发")
    b = make_bridge()

    # 无待发邮件：直接跳过
    b._check_email_stuck()
    check("无待发不触发", b.sent == [], b.sent)

    # 有待发但批次没在跑：不触发
    b._email_pending = True
    b._email_report = ["✅ 积压报告"]
    b._email_deferred_since = time.time() - (EMAIL_STUCK_AFTER_SEC + 60)
    b._check_email_stuck()
    check("批次没在跑不触发", b.sent == [], b.sent)

    # 批次在跑但推迟未满 30min：不触发
    b._is_running = True
    b._email_deferred_since = time.time() - (EMAIL_STUCK_AFTER_SEC - 600)
    b._check_email_stuck()
    check("未满 30min 不触发", b.sent == [], b.sent)

    # 批次在跑 + 推迟满 30min：兜发
    b._email_deferred_since = time.time() - (EMAIL_STUCK_AFTER_SEC + 60)
    b._check_email_stuck()
    check("满 30min 兜发", wait_until(lambda: len(b.sent) == 1), b.sent)
    check("兜发内容为缓冲报告", b.sent and b.sent[0][0] == ["✅ 积压报告"], b.sent)
    check("缓冲清空", b._email_report == [])
    check("deferred_since 复位", b._email_deferred_since is None)
    check("pending 复位", b._email_pending is False)
    check("有兜底提示", any("批次疑似卡住" in t for t in b.toasts), b.toasts)


def test_empty_buffer_no_send():
    print("[4] 缓冲空：不发送")
    b = make_bridge()
    thread = b._send_pending_email_report()
    check("返回 None", thread is None)
    check("不启动发送线程", b.sent == [] and b._active_email_thread is None)


def test_failed_send_returns_to_buffer():
    print("[5] 发送失败：内容回缓冲，下次触发重试")
    b = make_bridge()
    b.fail_once = True

    def flaky_send(automation_report, automation_warnings):
        b.events.append("email_start")
        if b.fail_once:
            b.fail_once = False
            return False, "smtp connect timeout"
        b.sent.append((list(automation_report), list(automation_warnings)))
        b.events.append("email_end")
        return True, ""

    b._send_daily_email_report = flaky_send
    b.pending_followups = []
    run_backend(b, ["✅ 失败也要重试的批次"], True, False)
    check("全部结束触发发送（失败）", wait_until(lambda: b.events.count("email_start") == 1), b.events)
    check("失败后内容回缓冲", wait_until(lambda: b._email_report == ["✅ 失败也要重试的批次"]), b._email_report)
    check("失败回滚已发日期", b._email_sent_date == "", b._email_sent_date)
    # 下一次触发（卡死兜底）重试成功
    b._email_pending = True
    b._is_running = True
    b._email_deferred_since = time.time() - (EMAIL_STUCK_AFTER_SEC + 60)
    b._check_email_stuck()
    check("重试发送成功", wait_until(lambda: len(b.sent) == 1), b.sent)
    check("重试后缓冲清空", b._email_report == [])


def test_followup_report_after_stuck_send():
    print("[6] 兜发后当天后续批次新报告 → 补发续报")
    b = make_bridge()
    # 第一批收尾推迟（缓冲 A）
    b.pending_followups = [{"id": "later"}]
    run_backend(b, ["✅ 第一批"], True, True)
    # 批次卡住 30min，兜发 A
    b._is_running = True
    b._email_deferred_since = time.time() - (EMAIL_STUCK_AFTER_SEC + 60)
    b._check_email_stuck()
    check("兜发第一封", wait_until(lambda: len(b.sent) == 1), b.sent)
    check("第一封只有第一批", b.sent[0][0] == ["✅ 第一批"], b.sent)
    # 卡死的批次最终收尾（email=True），缓冲 B
    b._is_running = False
    run_backend(b, ["✅ 卡死后跑完的批次"], True, True)
    check("第二批报告进缓冲", b._email_report == ["✅ 卡死后跑完的批次"], b._email_report)
    # 剩余任务清空后正常收尾 → 补发续报
    b.pending_followups = []
    run_backend(b, ["✅ 收尾批次"], False, True)
    check("补发续报第二封", wait_until(lambda: len(b.sent) == 2), b.sent)
    check(
        "续报含兜发之后的两批内容",
        b.sent[1][0] == ["✅ 卡死后跑完的批次", "✅ 收尾批次"],
        b.sent,
    )


def test_shutdown_waits_for_email_thread():
    print("[7] 关机在发信结束后才调度")
    b = make_bridge()

    def slow_send(automation_report, automation_warnings):
        b.events.append("email_start")
        time.sleep(0.05)
        b.sent.append((list(automation_report), list(automation_warnings)))
        b.events.append("email_end")
        return True, ""

    b._send_daily_email_report = slow_send
    b.pending_followups = []
    run_backend(b, ["✅ 主批次完成"], True, True)
    check("发出一封", wait_until(lambda: len(b.sent) == 1), b.sent)
    check("关机已调度", wait_until(lambda: len(b.shutdowns) == 1), b.shutdowns)
    check(
        "事件顺序：先发信后关机",
        b.events == ["email_start", "email_end", "shutdown"],
        b.events,
    )


def test_midrun_hook_buffers_report_lines():
    print("[8] 批次中途 hook 实时缓冲单任务报告行 + 动静时间戳")
    b = make_bridge()
    # 有剩余任务 → 收尾推迟、缓冲保留，才能观察中途灌入 + 收尾 extend 的重复
    b.pending_followups = [{"id": "later"}]
    ts_before = time.time()
    line = "[绝区零] ✅ 成功 (运行: 300秒)"
    run_backend_with_hooks(b, [line], [line], True, False)
    check("中途缓冲已灌入单任务行", line in b._email_report, b._email_report)
    check(
        "收尾整批 extend 后缓冲含同文本重复行（发送时去重兜底）",
        b._email_report.count(line) == 2,
        b._email_report,
    )
    check(
        "任务动静时间戳已刷新",
        b._email_last_progress_ts is not None and b._email_last_progress_ts >= ts_before,
        b._email_last_progress_ts,
    )
    # 剩余任务清空 → 正常收尾发送，重复行被 dict.fromkeys 去掉
    b.pending_followups = []
    run_backend(b, [], False, False)
    check("发出一封", wait_until(lambda: len(b.sent) == 1), b.sent)
    check("邮件中该行不重复（dict.fromkeys 去重生效）", b.sent[0][0].count(line) == 1, b.sent)


def test_midrun_stuck_fallback_sends_partial():
    print("[9] 批次中途卡死：30min 无任务动静且缓冲非空 → 兜发部分日报")
    b = make_bridge()
    b._is_running = True
    b._email_report = ["[鸣潮] ✅ 成功 (运行: 320秒)", "[绝区零] ❌ 失败: 超时"]
    # 批次中途：收尾 finally 没跑过，pending/推迟状态都没建立（12-03 场景形态）
    b._email_pending = False
    b._email_deferred_since = None
    b._email_last_progress_ts = time.time() - (EMAIL_STUCK_AFTER_SEC + 60)
    b._check_email_stuck()
    check("中途兜发一封", wait_until(lambda: len(b.sent) == 1), b.sent)
    check(
        "正文首行带部分日报标注",
        b.sent and b.sent[0][0] and b.sent[0][0][0].startswith("⏳ 部分日报"),
        b.sent,
    )
    check("正文含缓冲任务行", "[鸣潮] ✅ 成功 (运行: 320秒)" in b.sent[0][0], b.sent)
    check("缓冲已清空", b._email_report == [])
    check("pending 复位", b._email_pending is False)
    check("有中途兜底提示", any("无任务动静" in t for t in b.toasts), b.toasts)
    # 批次仍卡死：缓冲已空，不重复触发
    b._check_email_stuck()
    time.sleep(0.05)
    check("缓冲空不重复触发", len(b.sent) == 1, b.sent)


def test_midrun_stuck_guard():
    print("[10] 中途兜底不触发条件：未运行/缓冲空/无进度基准/未满 30min")
    b = make_bridge()
    # 批次没在跑
    b._email_report = ["✅ 积压报告"]
    b._email_last_progress_ts = time.time() - (EMAIL_STUCK_AFTER_SEC + 60)
    b._check_email_stuck()
    check("批次没在跑不触发", b.sent == [], b.sent)
    # 缓冲空（没内容可发）
    b._is_running = True
    b._email_report = []
    b._check_email_stuck()
    check("缓冲空不触发", b.sent == [], b.sent)
    # 无进度基准（防御：正常批次开始就会设置）
    b._email_report = ["✅ 积压报告"]
    b._email_last_progress_ts = None
    b._check_email_stuck()
    check("无进度基准不触发", b.sent == [], b.sent)
    # 未满 30min
    b._email_last_progress_ts = time.time() - (EMAIL_STUCK_AFTER_SEC - 600)
    b._check_email_stuck()
    check("未满 30min 不触发", b.sent == [], b.sent)


def test_today_replay():
    print("[11] 复现 12-03 场景：11 个任务跑完、第 12 个卡死 70 分钟 → 日报不丢")
    b = make_bridge()
    done_lines = [f"[游戏{i}] ✅ 成功 (运行: 600秒)" for i in range(1, 12)]
    with b._email_send_lock:
        b._email_report.extend(done_lines)
    b._is_running = True
    b._email_pending = False
    b._email_deferred_since = None
    # 12-03 实况：异环 11:51:27 进场后卡在启动器，13:02 程序被关（卡了 ~70 分钟）
    b._email_last_progress_ts = time.time() - 70 * 60
    b._check_email_stuck()
    check("卡死 70 分钟后兜发", wait_until(lambda: len(b.sent) == 1), b.sent)
    check(
        "部分日报含 11 个任务行 + 标注行",
        b.sent and len(b.sent[0][0]) == 12,
        b.sent,
    )
    check("已完成任务行不缺", "[游戏1] ✅ 成功 (运行: 600秒)" in b.sent[0][0], b.sent)
    check("缓冲已清空", b._email_report == [])
    # 卡死的批次最终被人工止损跑完 → 正常收尾补发续报（含全量汇总）
    b._is_running = False
    b.pending_followups = []
    run_backend_with_hooks(
        b,
        ["[异环] ❌ 失败: 启动器遮挡"],
        done_lines + ["[异环] ❌ 失败: 启动器遮挡"],
        True,
        False,
    )
    check("收尾补发续报", wait_until(lambda: len(b.sent) == 2), b.sent)
    check(
        "续报含全量任务行（含异环失败行）",
        b.sent[1][0].count("[游戏1] ✅ 成功 (运行: 600秒)") == 1
        and "[异环] ❌ 失败: 启动器遮挡" in b.sent[1][0],
        b.sent[1][0],
    )


def main():
    test_first_defer_records_since()
    test_force_send_after_cap()
    test_email_stuck_guard()
    test_empty_buffer_no_send()
    test_failed_send_returns_to_buffer()
    test_followup_report_after_stuck_send()
    test_shutdown_waits_for_email_thread()
    test_midrun_hook_buffers_report_lines()
    test_midrun_stuck_fallback_sends_partial()
    test_midrun_stuck_guard()
    test_today_replay()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
