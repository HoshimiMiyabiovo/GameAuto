"""一条龙编排/收尾服务回归（2026-12-12）。

背景：``ui/bridge_views/automation.py::_run_automation_backend`` 原先同时管
维护预检、批次执行、邮件推迟、关机调度、WebUI 状态同步，而 WebUI 的
``/run`` 与 CLI 各写一份（WebUI 没预检、CLI 没预检也没日报/关机）。现在：

  - 编排（预检 → 队列 → 执行 → 结果）在 ``services/automation_batch.py``
  - 收尾状态机（日报推迟/兜发/关机）在 ``services/post_run.py``
  - GUI / WebUI / CLI 只保留「事件 → 界面」的翻译

纯 mock，不启动 GUI、不联网、不动真实补跑队列。断言：

  1. 预检：维护中的游戏剔除并登记补跑；独立任务不查维护状态；查询异常 fail-open
  2. 队列：被剔除项标「已排队（更新）」，其余「待执行」
  3. 执行：observer 依次收到 queue → deferred → started → finished，outcome 带 report
  4. 执行异常：记录到 outcome.error，不向调用方抛（收尾 finally 仍会跑）
  5. 全部维护中：仍调用 run_task_batch（保持旧语义，启动前签到照走）
  6. 收尾服务：推迟累计、2h 强制发送、关机等发信结束、发完再关机
  7. GUI 转发：替换 _send_daily_email_report 后协调器取到新桩

跑法：.venv\\Scripts\\python.exe tests\\suite_automation_service_20261212.py
"""

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from game_auto.runtime import task_batch_runner  # noqa: E402
from game_auto.services.automation_batch import (  # noqa: E402
    BatchRunner,
    build_queue_items,
    split_maintenance_targets,
)
from game_auto.services.post_run import (  # noqa: E402
    EMAIL_FORCE_AFTER_SEC,
    PostRunCoordinator,
)

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class FakeBatch:
    def __init__(self, report=None, warnings=None):
        self.report = list(report or [])
        self.warnings = list(warnings or [])


class FakeTaskResult:
    def __init__(self, app_key="ZenlessZoneZero", state="success", success=True):
        self.app_key = app_key
        self.state = state
        self.success = success
        self.message = ""
        self.report_lines = [f"[{app_key}] ✅ 成功"]


class RecorderObserver:
    def __init__(self):
        self.events = []

    def on_queue(self, items):
        self.events.append(("queue", [(i.app_key, i.state) for i in items]))

    def on_deferred(self, item):
        self.events.append(("deferred", item["app_key"]))

    def on_all_deferred(self):
        self.events.append(("all_deferred", None))

    def on_app_started(self, app_key, script_choice, display_name):
        self.events.append(("started", app_key))

    def on_app_finished(self, result):
        self.events.append(("finished", result.app_key))


def state():
    return {"under_maintenance": True, "open_at_dt": None, "version": "9.9"}


def test_preflight_split_and_retry():
    print("[1] 预检：维护中剔除并登记补跑，独立任务不查维护状态")
    scheduled = []
    checked = []

    def fake_state(app_key):
        checked.append(app_key)
        if app_key == "ZenlessZoneZero":
            return state()
        if app_key == "WutheringWaves":
            raise RuntimeError("announcement api down")
        return None

    result = split_maintenance_targets(
        [("ZenlessZoneZero", None), ("WutheringWaves", "ok-ww"), ("XMFlow", None)],
        schedule_retry=lambda k, s, info: scheduled.append((k, s)),
        maintenance_state=fake_state,
    )
    check("维护游戏剔除", [k for k, _ in result.runnable] == ["WutheringWaves", "XMFlow"], result.runnable)
    check("维护游戏进入 deferred", [d["app_key"] for d in result.deferred] == ["ZenlessZoneZero"], result.deferred)
    check("登记补跑一次", scheduled == [("ZenlessZoneZero", None)], scheduled)
    check("独立任务不查维护接口", "XMFlow" not in checked, checked)
    check("查询异常 fail-open", ("WutheringWaves", "ok-ww") in result.runnable, result.runnable)


def test_queue_items():
    print("[2] 队列：被剔除项标「已排队（更新）」")
    items = build_queue_items(
        [("ZenlessZoneZero", None), ("WutheringWaves", "ok-ww")],
        {"ZenlessZoneZero"},
    )
    check("两项都在队列", len(items) == 2, items)
    check("维护项排队态", items[0].state == "已排队（更新）", items[0].state)
    check("正常项待执行", items[1].state == "待执行", items[1].state)
    check("task_name 拼接脚本名", "(" in items[1].task_name and ")" in items[1].task_name, items[1].task_name)


def run_with_fake_batch(runner, targets, fake_run):
    original = task_batch_runner.run_task_batch
    task_batch_runner.run_task_batch = fake_run
    try:
        return runner.run(targets)
    finally:
        task_batch_runner.run_task_batch = original


def test_runner_events_and_outcome():
    print("[3] 执行：observer 事件顺序与 outcome 报告")
    obs = RecorderObserver()
    seen_targets = []

    def fake_run(controller, targets, hooks=None, force_rerun=False):
        seen_targets.append(list(targets))
        hooks.on_before_app("ZenlessZoneZero", None, "绝区零")
        hooks.on_after_app(FakeTaskResult())
        return FakeBatch(["[绝区零] ✅ 成功"])

    runner = BatchRunner(
        object(),
        obs,
        preflight=lambda apps: ([(apps[0][0], None)], []),
    )
    outcome = run_with_fake_batch(runner, [("ZenlessZoneZero", None)], fake_run)
    check("只把 runnable 交给批次", seen_targets == [[("ZenlessZoneZero", None)]], seen_targets)
    check("事件顺序 queue→started→finished",
          [e[0] for e in obs.events] == ["queue", "started", "finished"], obs.events)
    check("outcome 带报告", outcome.report == ["[绝区零] ✅ 成功"], outcome.report)
    check("outcome 无错误", outcome.error is None, outcome.error)


def test_runner_swallows_error_for_finalize():
    print("[4] 执行异常：记录到 outcome.error，收尾仍能跑")

    def boom(controller, targets, hooks=None, force_rerun=False):
        raise RuntimeError("FailSafeException 穿透")

    runner = BatchRunner(object(), RecorderObserver(), preflight=lambda apps: (list(apps), []))
    outcome = run_with_fake_batch(runner, [("ZenlessZoneZero", None)], boom)
    check("异常被记录", isinstance(outcome.error, RuntimeError), outcome.error)
    check("不向调用方抛", True)


def test_all_deferred_still_calls_batch():
    print("[5] 全部维护中：仍调用 run_task_batch（保持旧语义）")
    seen = []

    def fake_run(controller, targets, hooks=None, force_rerun=False):
        seen.append(list(targets))
        return FakeBatch()

    obs = RecorderObserver()
    runner = BatchRunner(
        object(), obs, preflight=lambda apps: ([], [{"app_key": "ZenlessZoneZero", "script_choice": None, "state": state()}])
    )
    run_with_fake_batch(runner, [("ZenlessZoneZero", None)], fake_run)
    check("批次收到空列表", seen == [[]], seen)
    check("observer 收到 all_deferred", ("all_deferred", None) in obs.events, obs.events)


def make_post_run_state():
    return SimpleNamespace(
        _email_pending=False,
        _email_sent_date="",
        _email_report=[],
        _email_warnings=[],
        _email_deferred_since=None,
        _email_last_progress_ts=None,
        _email_send_lock=threading.Lock(),
        _active_email_thread=None,
        _shutdown_pending=False,
        _shutdown_deferred=False,
        _shutdown_scheduled=False,
    )


def make_coordinator(st, *, sent, shutdowns, events=None, pending=0, running=False):
    events = events if events is not None else []

    def send(automation_report, automation_warnings):
        events.append("email_start")
        time.sleep(0.01)
        sent.append((list(automation_report), list(automation_warnings)))
        events.append("email_end")
        return True, ""

    def shutdown():
        events.append("shutdown")
        shutdowns.append(True)
        st._shutdown_scheduled = True
        return True

    return PostRunCoordinator(
        st,
        email_sender=send,
        shutdown_scheduler=shutdown,
        toast=lambda *a, **k: None,
        pending_provider=lambda: pending,
        is_running=lambda: running,
        generation=lambda: 1,
    )


def wait_until(pred, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def test_post_run_defer_then_force():
    print("[6] 收尾：推迟累计 → 2h 强制发送 → 关机等发信")
    st = make_post_run_state()
    sent, shutdowns, events = [], [], []
    coord = make_coordinator(st, sent=sent, shutdowns=shutdowns, events=events, pending=1)

    plan = coord.begin(email_on_finish=True, shutdown_on_finish=True,
                       report=["✅ 第一批"], warnings=[])
    check("有后续任务时推迟", plan.deferred is True and plan.forced_sent is False, plan)
    check("缓冲累积", st._email_report == ["✅ 第一批"], st._email_report)
    check("推迟计时已记录", st._email_deferred_since is not None)
    check("关机转推迟", st._shutdown_deferred is True and st._shutdown_pending is True)

    st._email_deferred_since = time.time() - (EMAIL_FORCE_AFTER_SEC + 60)
    plan = coord.begin(email_on_finish=True, shutdown_on_finish=True,
                       report=["✅ 第二批"], warnings=[])
    check("满 2h 强制发送", wait_until(lambda: len(sent) == 1), sent)
    check("两批合并发送", sent[0][0] == ["✅ 第一批", "✅ 第二批"], sent)
    check("缓冲清空", st._email_report == [], st._email_report)
    check("关机未执行", shutdowns == [], shutdowns)

    coord.s._email_pending = True  # 模拟后续批次仍待发
    coord._pending_provider = lambda: 0
    coord.s._shutdown_pending = True
    coord.finalize()
    check("发信结束后才关机", wait_until(lambda: len(shutdowns) == 1), shutdowns)
    check("事件顺序发信→关机", events[-2:] == ["email_end", "shutdown"], events)


def test_post_run_stuck_guard():
    print("[7] 收尾：批次中途 30min 无动静 → 兜发部分日报")
    st = make_post_run_state()
    sent = []
    coord = make_coordinator(st, sent=sent, shutdowns=[], pending=0, running=True)
    st._email_report = ["[鸣潮] ✅ 成功"]
    st._email_last_progress_ts = time.time() - 31 * 60
    coord.check_stuck()
    check("兜发一封", wait_until(lambda: len(sent) == 1), sent)
    check("正文标注部分日报", sent and sent[0][0][0].startswith("⏳ 部分日报"), sent)
    check("缓冲清空", st._email_report == [], st._email_report)


def test_gui_forwarding_uses_latest_stub():
    print("[8] GUI 转发：替换 _send_daily_email_report 后协调器取到新桩")
    from game_auto.ui.bridge import UiBridge

    b = UiBridge.__new__(UiBridge)
    b._is_running = False
    b._run_generation = 1
    b._email_pending = True
    b._email_sent_date = ""
    b._email_report = ["✅ 报告"]
    b._email_warnings = []
    b._email_deferred_since = None
    b._email_last_progress_ts = None
    b._email_send_lock = threading.Lock()
    b._active_email_thread = None
    b._shutdown_pending = False
    b._shutdown_deferred = False
    b._shutdown_scheduled = False
    calls = []

    def stub(automation_report, automation_warnings):
        calls.append(list(automation_report))
        return True, ""

    b._send_daily_email_report = stub
    b._request_toast = lambda *a, **k: None
    b._schedule_shutdown = lambda *a, **k: True
    b._unfired_scheduled_today = lambda: []
    b._pending_update_retries = lambda: []

    thread = b._send_pending_email_report()
    check("协调器用到替换后的桩", wait_until(lambda: calls == [["✅ 报告"]]), calls)
    check("返回发送线程", thread is not None, thread)


def test_webui_run_uses_shared_runner():
    print("[9] WebUI /run 接入同一 BatchRunner（不再是自写 hooks）")
    import game_auto.services.automation_batch as svc
    import game_auto.ui.webui.api.automation as api
    from game_auto.ui.webui import state as ws

    calls = []

    class FakeOutcome:
        report = []
        warnings = []
        error = None

    class FakeRunner:
        def __init__(self, controller, observer=None, **kwargs):
            calls.append(("init", observer))

        def run(self, targets, force_rerun=False):
            calls.append(("run", list(targets), force_rerun))
            return FakeOutcome()

    original = svc.BatchRunner
    svc.BatchRunner = FakeRunner
    try:
        ws.release_running("webui")
        resp = api.run({"apps": [{"app_key": "ZenlessZoneZero", "script_choice": None}]})
        check("run 接受请求", resp.get("ok") is True, resp)
        check(
            "WebUI 走统一 BatchRunner",
            wait_until(lambda: any(c[0] == "run" for c in calls)),
            calls,
        )
        check("observer 随 runner 注入", any(c[0] == "init" and c[1] is not None for c in calls), calls)
    finally:
        svc.BatchRunner = original
        ws.release_running("webui")


def main():
    test_preflight_split_and_retry()
    test_queue_items()
    test_runner_events_and_outcome()
    test_runner_swallows_error_for_finalize()
    test_all_deferred_still_calls_batch()
    test_post_run_defer_then_force()
    test_post_run_stuck_guard()
    test_gui_forwarding_uses_latest_stub()
    test_webui_run_uses_shared_runner()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())