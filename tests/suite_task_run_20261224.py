# -*- coding: utf-8 -*-
"""2026-12-24：TaskRun / 统一监控器协议 / TaskOutcome / 兼容属性回归测试。

验证：
1. TaskRun 中止判定优先级（skip > watchdog > user）与批次级标志只读不写；
2. 监控器挂载（start 返回 False 不登记不 stop）、ExitStack 逆序拆除、幂等 stop、
   poll 异常隔离、detach 提前卸载；
3. AutomationController：两次 execute_task_outcome 互不污染（module_info /
   watchdog / skip / exit_report / monitor 全部隔离）；
4. 兼容属性层：watchdog_aborted_task / skip_current_task / active_bettergi_monitor /
   last_module_task_info 转发到当前 TaskRun，__new__ 桩也能用；
5. run_task_with_outcome 交出去的监控器在控制器支持/不支持 execute_task_outcome
   两种情况下都保证被拆除；
6. 批次层不再碰真 AutomationController 的任务级标志（只读 TaskOutcome）。

跑法：.venv\\Scripts\\python.exe tests\\suite_task_run_20261224.py
"""

import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import automation_controller as ac  # noqa: E402
from game_auto.runtime import task_batch_runner as tbr  # noqa: E402
from game_auto.runtime.task_run import (  # noqa: E402
    ABORT_SKIP,
    ABORT_USER,
    ABORT_WATCHDOG,
    BetterGIStallMonitor,
    CompletionLogMonitor,
    TaskMonitor,
    TaskOutcome,
    TaskRun,
    run_task_with_outcome,
)

FAILURES = []
LOGGER = logging.getLogger("test.task_run")
LOGGER.addHandler(logging.NullHandler())


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} | {detail}")
        FAILURES.append(name)


class FakeMonitor:
    def __init__(self, name, events, *, start_result=True, poll_result=None, poll_exc=None):
        self.name = name
        self.events = events
        self.start_result = start_result
        self.poll_result = poll_result
        self.poll_exc = poll_exc
        self.end_reason = f"{name}_abort"
        self.label = f"监控 {name}"
        self.stops = 0

    def start(self):
        self.events.append(f"start:{self.name}")
        return self.start_result

    def poll(self):
        if self.poll_exc is not None:
            raise self.poll_exc
        return self.poll_result

    def stop(self):
        self.stops += 1
        self.events.append(f"stop:{self.name}")


def _stub_controller():
    ctl = ac.AutomationController.__new__(ac.AutomationController)
    ctl.logger = LOGGER
    ctl.stop_current_task = False
    ctl._current_run = None

    class _FakeHB:
        def start(self, *a, **k):
            pass

        def beat(self):
            pass

        def stop(self):
            pass

    ctl._heartbeat = _FakeHB()
    return ctl


def test_abort_priority_and_isolation():
    print("[1] TaskRun 中止判定优先级")
    batch_stopped = [False]
    run = TaskRun("GenshinImpact", stop_batch_check=lambda: batch_stopped[0], logger=LOGGER)
    check("初始未中止", run.abort_requested() is False and run.aborted_by() is None)
    batch_stopped[0] = True
    check("仅整批 stop -> user", run.abort_requested() is True and run.aborted_by() == ABORT_USER)
    run.watchdog_aborted = True
    check("watchdog 优先于 user", run.aborted_by() == ABORT_WATCHDOG)
    run.skip_requested = True
    check("skip 优先于 watchdog", run.aborted_by() == ABORT_SKIP)
    run.close()
    check("close 不改批次标志", batch_stopped[0] is True)


def test_monitor_lifecycle():
    print("[2] 监控器挂载 / 逆序拆除 / 幂等 / poll 异常隔离")
    events = []
    run = TaskRun("GenshinImpact", logger=LOGGER)
    m1 = FakeMonitor("m1", events)
    m2 = FakeMonitor("m2", events, start_result=False)
    m3 = FakeMonitor("m3", events, poll_exc=RuntimeError("boom"))
    m4 = FakeMonitor("m4", events, poll_result="卡住了")

    check("TaskMonitor 协议匹配", isinstance(m1, TaskMonitor))
    check("m1 start 成功", run.attach(m1, name="m1") is True)
    check("m2 start 返回 False 不登记", run.attach(m2, name="m2") is False and run.get_monitor("m2") is None)
    run.attach(m3, name="m3")
    run.attach(m4, name="m4")

    hits = list(run.poll_monitors())
    check("poll 异常被隔离且命中 m4", len(hits) == 1 and hits[0][0] is m4 and hits[0][1] == "卡住了", hits)

    check("提前 detach m3 会 stop", run.detach("m3") is True and m3.stops == 1)
    run.close()
    run.close()  # 幂等
    check("m2 未被 stop", m2.stops == 0)
    check("逆序拆除且不重复 stop", events == [
        "start:m1", "start:m2", "start:m3", "start:m4",
        "stop:m3", "stop:m4", "stop:m1",
    ], events)
    check("关闭后再 attach 抛 RuntimeError", _raises(RuntimeError, lambda: run.attach(m1)))


def _raises(exc_type, fn):
    try:
        fn()
    except exc_type:
        return True
    return False


def test_adapters():
    print("[3] 现有监控器适配器")
    calls = []

    class RawGI:
        def poll_stall(self):
            return "停滞 400s"

        def stop(self):
            calls.append("gi.stop")

    gi = BetterGIStallMonitor(RawGI())
    check("GI 适配器符合协议", isinstance(gi, TaskMonitor))
    check("GI 适配器 poll 转发 poll_stall", gi.poll() == "停滞 400s")
    gi.stop()
    check("GI 适配器 stop 转发", calls == ["gi.stop"])

    class RawNikki:
        def wait_for_task_results(self, timeout=0.0):
            calls.append(("nikki.wait", timeout))

        def stop(self):
            calls.append("nikki.stop")

    nk = CompletionLogMonitor(RawNikki(), settle_timeout=3.5)
    check("Nikki 适配器 poll 为 None", nk.poll() is None)
    nk.stop()
    check("Nikki stop 先等待再停止", calls[1:] == [("nikki.wait", 3.5), "nikki.stop"], calls)


def test_execute_task_outcome_isolation():
    print("[4] 两次 execute_task_outcome 状态与监控器完全隔离")
    ctl = _stub_controller()
    events = []
    mon1 = FakeMonitor("b1", events)
    mon2 = FakeMonitor("b2", events)

    fake_cfg = {"display_name": "测试游戏", "script_name": "mock", "type": "normal", "launcher": "x.exe"}

    def fake_launch(cfg, script_type, **kw):
        return True, 1234

    def fake_monitor_first(app_name, config, script_pid, **kw):
        ctl.watchdog_aborted_task = True
        ctl.last_module_task_info = {"DailyItems": [{"key": "a"}]}
        ctl._game_exit_report_snapshot = {"tasks": []}
        return False, 12, "timeout"

    def fake_monitor_second(app_name, config, script_pid, **kw):
        check("第二轮看不到上一轮 watchdog 标志", ctl.watchdog_aborted_task is False)
        check("第二轮看不到上一轮 module_info", ctl.last_module_task_info == {})
        check("第二轮看不到上一轮 exit_report", ctl._game_exit_report_snapshot is None)
        check("第二轮挂的是 mon2 而非 mon1", ctl._run().get_monitor("bettergi") is mon2)
        return True, 400, "game_exited"

    with patch.object(ac, "resolve_app_key", lambda k: k), \
         patch.object(ac, "get_app_config", lambda k: dict(fake_cfg)), \
         patch.object(ac, "get_app_display_name", lambda k: "测试游戏"), \
         patch.object(ac, "get_script_display_name", lambda k, s: "mock"), \
         patch.object(ctl, "_cleanup_key_listener", lambda: None), \
         patch.object(ctl, "_cleanup_stale_script_before_launch", lambda *a, **k: None), \
         patch.object(ctl, "_configured_game_process_name", lambda cfg: ""), \
         patch.object(ctl, "_run_prelaunch_flow", lambda *a, **k: (True, "")), \
         patch.object(ctl, "_launch_normal", fake_launch), \
         patch.object(ctl, "_log_script_process_context", lambda *a, **k: None), \
         patch.object(ctl, "_click_game_window_after_launch", lambda *a, **k: None), \
         patch.object(ctl, "_run_post_launch_hooks", lambda *a, **k: None), \
         patch.object(ctl, "_kill_related_processes", lambda *a, **k: None), \
         patch.object(ctl, "_monitor_game", fake_monitor_first):
        out1 = ctl.execute_task_outcome("FakeApp", monitors={"bettergi": mon1})

    check("第一轮 Outcome 带 aborted_by=watchdog", out1.aborted_by == ABORT_WATCHDOG, out1)
    check("第一轮 Outcome 带 module_info", out1.module_info == {"DailyItems": [{"key": "a"}]}, out1)
    check("第一轮结束即清空 _current_run", ctl._current_run is None)
    check("第一轮监控器已 stop", mon1.stops == 1)

    with patch.object(ac, "resolve_app_key", lambda k: k), \
         patch.object(ac, "get_app_config", lambda k: dict(fake_cfg)), \
         patch.object(ac, "get_app_display_name", lambda k: "测试游戏"), \
         patch.object(ac, "get_script_display_name", lambda k, s: "mock"), \
         patch.object(ctl, "_cleanup_key_listener", lambda: None), \
         patch.object(ctl, "_cleanup_stale_script_before_launch", lambda *a, **k: None), \
         patch.object(ctl, "_configured_game_process_name", lambda cfg: ""), \
         patch.object(ctl, "_run_prelaunch_flow", lambda *a, **k: (True, "")), \
         patch.object(ctl, "_launch_normal", fake_launch), \
         patch.object(ctl, "_log_script_process_context", lambda *a, **k: None), \
         patch.object(ctl, "_click_game_window_after_launch", lambda *a, **k: None), \
         patch.object(ctl, "_run_post_launch_hooks", lambda *a, **k: None), \
         patch.object(ctl, "_kill_related_processes", lambda *a, **k: None), \
         patch.object(ctl, "_monitor_game", fake_monitor_second):
        out2 = ctl.execute_task_outcome("FakeApp", monitors={"bettergi": mon2})

    check("第二轮 Outcome 干净无残留", out2.aborted_by is None and out2.module_info == {}, out2)
    check("第二轮监控器已 stop", mon2.stops == 1)


def test_compat_properties_and_run_helper():
    print("[5] 兼容属性与 run_task_with_outcome 兜底卸载")
    ctl = _stub_controller()
    ctl.skip_current_task = True
    check("skip_current_task 转发至 TaskRun", ctl._current_run.skip_requested is True)
    ctl.watchdog_aborted_task = True
    check("watchdog_aborted_task 转发至 TaskRun", ctl._current_run.watchdog_aborted is True)

    class RawGI:
        def poll_stall(self):
            return None

        def stop(self):
            pass

    raw = RawGI()
    ctl.active_bettergi_monitor = raw
    check("active_bettergi_monitor 读回原始对象", ctl.active_bettergi_monitor is raw)
    ctl.active_bettergi_monitor = None
    check("active_bettergi_monitor 置空已摘除", ctl.active_bettergi_monitor is None)

    events = []
    mon = FakeMonitor("fallback", events)

    class LegacyCtl:
        logger = LOGGER

        def execute_task(self, app_key, script_choice=None):
            return True, "ok", 5

    out = run_task_with_outcome(LegacyCtl(), "FakeApp", monitors={"m": mon})
    check("旧三元组替身返回 TaskOutcome", isinstance(out, TaskOutcome) and out.success is True, out)
    check("旧替身路径仍负责逆序 stop 监控器", mon.stops == 1)


def test_batch_does_not_touch_task_flags_on_real_controller():
    print("[6] 批次层对真控制器只读 TaskOutcome，不碰任务级属性")
    ctl = _stub_controller()
    ctl.watchdog_aborted_task = True
    ok, msg = tbr._settle_watchdog_abort(ctl, True, "用户终止", aborted_by=ABORT_WATCHDOG)
    check("按 TaskOutcome 收口看门狗", ok is False and "看门狗止损" in msg and "用户终止" not in msg, (ok, msg))
    check("未改动控制器上的标志", ctl.watchdog_aborted_task is True)

    # 批次入口也不清真控制器的任务级标志（stub 掉收尾补跑，避免真的调进 execute_task）
    ctl.watchdog_aborted_task = True
    ctl.skip_current_task = True
    ctl.stop_current_task = True
    with patch.object(tbr, "ensure_qbittorrent_running", lambda c: None), \
         patch.object(tbr, "run_startup_sign_tasks", lambda apps: []), \
         patch.object(tbr, "_is_game_script_done_today", lambda k: True), \
         patch.object(tbr, "_sweep_pending_monthly_flows", lambda *a, **k: None), \
         patch.object(tbr, "_sweep_pending_version_cycle_flows", lambda *a, **k: None), \
         patch.object(tbr, "_sweep_pending_interval_flows", lambda *a, **k: None), \
         patch.object(tbr, "_run_extra_version_cycle_flows", lambda *a, **k: None):
        tbr.run_task_batch(ctl, [])
    check("批次入口清了 stop_current_task", ctl.stop_current_task is False)
    check("批次入口没清 watchdog_aborted_task", ctl.watchdog_aborted_task is True)
    check("批次入口没清 skip_current_task", ctl.skip_current_task is True)


def test_post_launch_hook_registry():
    print("[7] post_launch_hooks 注册表按阶段分发与收口")
    from types import SimpleNamespace

    from game_auto.runtime.controller import post_launch_hooks as plh

    order = []

    def _h_ensure(ctx):
        order.append("ensure")
        return None

    def _h_ingame(ctx):
        order.append("ingame")
        return True, "钩子收口", 42

    plh.register_post_launch_hook("post_launch_ensure_main", "_test_e", _h_ensure)
    plh.register_post_launch_hook("post_launch_ingame_flow", "_test_i", _h_ingame)
    try:
        ctl = _stub_controller()
        res = plh.run_post_launch_hooks(
            ctl,
            {},
            {"post_launch_ensure_main": "_test_e", "post_launch_ingame_flow": "_test_i"},
            "测试",
            "脚本",
            123,
            launch_started_at=0.0,
            runtime_processes={},
            app_name="TestGame",
        )
        check("阶段按顺序执行且返回三元组收口", order == ["ensure", "ingame"] and res == (True, "钩子收口", 42), (order, res))

        order.clear()
        fake_profile = SimpleNamespace(post_launch_hooks={"post_launch_ensure_main": "_test_e"})
        with patch("game_auto.games.get_profile", lambda name: fake_profile):
            res2 = plh.run_post_launch_hooks(
                ctl, {}, {}, "测试", "脚本", 123,
                launch_started_at=0.0, runtime_processes={}, app_name="TestGame",
            )
        check("支持从 GameProfile.post_launch_hooks 声明兜底", order == ["ensure"] and res2 is None, (order, res2))
    finally:
        plh.POST_LAUNCH_HOOKS.pop(("post_launch_ensure_main", "_test_e"), None)
        plh.POST_LAUNCH_HOOKS.pop(("post_launch_ingame_flow", "_test_i"), None)


def main():
    test_abort_priority_and_isolation()
    test_monitor_lifecycle()
    test_adapters()
    test_execute_task_outcome_isolation()
    test_compat_properties_and_run_helper()
    test_batch_does_not_touch_task_flags_on_real_controller()
    test_post_launch_hook_registry()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
