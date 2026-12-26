# -*- coding: utf-8 -*-
"""单跑隔离 + 周期流程防重复回归（2026-12-26）。

覆盖：
1. `_run_extra_version_cycle_flows` 必须把 app_key 记入 `_VERSION_CYCLE_CHECKED`，
   否则收尾补漏会在同一批次里把同一游戏的版本商店/七日签到再跑一遍；
2. `run_task_batch` 入口必须清 `_INTERVAL_CHECKED`，否则同会话后续批次漏跑；
3. `run_task_batch(..., single_run=True)` 跳过目标游戏与跨游戏的全部周期/补跑；
   `single_run=False` 维持一条龙既有行为；
4. `BatchRunner.run(..., single_run=True)` 透传 `single_run=True`，`False` 时不传；
5. `UiBridge` 只有一处 `runSingleApp` 定义，且走 `single_run=True`。

跑法：.venv\\Scripts\\python.exe tests\\suite_single_run_20261226.py
"""

import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _fake_controller():
    class _Ctrl:
        stop_current_task = False
        watchdog_aborted_task = False
        skip_current_task = False
        logger = logging.getLogger("suite_single_run")

        def _cooldown_before_next_task(self, *_a, **_kw):
            pass

    return _Ctrl()


def _fake_result(app_key):
    from game_auto.runtime import task_batch_runner as tbr

    return tbr.TaskAppResult(
        app_key=app_key,
        script_choice=None,
        effective_script_choice=None,
        display_name=app_key,
        script_name="test",
        label=app_key,
        success=True,
        message="ok",
        duration=1.0,
        time_str="1秒",
        state="success",
        report_lines=[f"{app_key} ✅ ok"],
    )


def test_version_cycle_dedup():
    print("[1] 版本周期流程记入 _VERSION_CYCLE_CHECKED，收尾补漏不重复触发")
    from game_auto.runtime import task_batch_runner as tbr

    saved = set(tbr._VERSION_CYCLE_CHECKED)
    calls = []
    try:
        tbr._VERSION_CYCLE_CHECKED.clear()
        with mock.patch.object(
            tbr, "_run_pending_version_cycle_flow",
            side_effect=lambda _c, app, fk, _lbl: calls.append((app, fk)) or None,
        ):
            tbr._run_extra_version_cycle_flows(_fake_controller(), "HonkaiStarRail", [], [])
            check("已记入 _VERSION_CYCLE_CHECKED",
                  "HonkaiStarRail" in tbr._VERSION_CYCLE_CHECKED,
                  str(tbr._VERSION_CYCLE_CHECKED))
            calls.clear()
            tbr._sweep_pending_version_cycle_flows(_fake_controller(), [], [])
            check("收尾补漏不再重跑 HonkaiStarRail",
                  not any(app == "HonkaiStarRail" for app, _ in calls),
                  str(calls))
    finally:
        tbr._VERSION_CYCLE_CHECKED.clear()
        tbr._VERSION_CYCLE_CHECKED.update(saved)


def test_interval_checked_cleared():
    print("[2] run_task_batch 入口清空 _INTERVAL_CHECKED")
    from game_auto.runtime import task_batch_runner as tbr

    saved = set(tbr._INTERVAL_CHECKED)
    try:
        tbr._INTERVAL_CHECKED.clear()
        tbr._INTERVAL_CHECKED.add("ArknightsEndfield")
        with mock.patch.object(tbr, "run_startup_sign_tasks", return_value=[]), \
             mock.patch.object(tbr, "ensure_qbittorrent_running"), \
             mock.patch.object(tbr, "_sweep_pending_monthly_flows"), \
             mock.patch.object(tbr, "_sweep_pending_version_cycle_flows"), \
             mock.patch.object(tbr, "_sweep_pending_interval_flows"), \
             mock.patch.object(tbr, "_report_periodic_status"):
            tbr.run_task_batch(_fake_controller(), [])
        check("批次入口已清空 _INTERVAL_CHECKED",
              "ArknightsEndfield" not in tbr._INTERVAL_CHECKED,
              str(tbr._INTERVAL_CHECKED))
    finally:
        tbr._INTERVAL_CHECKED.clear()
        tbr._INTERVAL_CHECKED.update(saved)


def test_single_run_skips_periodic_and_sweeps():
    print("[3] single_run=True 跳过全部附带周期流程与收尾补跑")
    from game_auto.runtime import task_batch_runner as tbr

    hits = []

    def _rec(name):
        return lambda *_a, **_kw: hits.append(name)

    with mock.patch.object(tbr, "run_startup_sign_tasks", return_value=[]), \
         mock.patch.object(tbr, "ensure_qbittorrent_running"), \
         mock.patch.object(tbr, "_run_single_task",
                           side_effect=lambda _c, app, *_a, **_kw: _fake_result(app)), \
         mock.patch.object(tbr, "_is_game_script_done_today", return_value=False), \
         mock.patch.object(tbr, "_append_monthly_report", side_effect=_rec("monthly")), \
         mock.patch.object(tbr, "_append_weekly_report", side_effect=_rec("weekly")), \
         mock.patch.object(tbr, "_run_extra_version_cycle_flows", side_effect=_rec("version")), \
         mock.patch.object(tbr, "_append_interval_report", side_effect=_rec("interval")), \
         mock.patch.object(tbr, "_sweep_pending_monthly_flows", side_effect=_rec("sweep_monthly")), \
         mock.patch.object(tbr, "_sweep_pending_version_cycle_flows", side_effect=_rec("sweep_version")), \
         mock.patch.object(tbr, "_sweep_pending_interval_flows", side_effect=_rec("sweep_interval")), \
         mock.patch.object(tbr, "_report_periodic_status", side_effect=_rec("periodic_status")):
        tbr.run_task_batch(_fake_controller(), [("HonkaiStarRail", None)], single_run=True)
        check("正常出口：single_run=True 零附带/零补跑", hits == [], str(hits))

        hits.clear()
        with mock.patch.object(tbr, "_is_game_script_done_today", return_value=True):
            tbr.run_task_batch(_fake_controller(), [("HonkaiStarRail", None)], single_run=True)
        check("今日已完成出口：single_run=True 零附带/零补跑", hits == [], str(hits))

        hits.clear()
        tbr.run_task_batch(_fake_controller(), [("HonkaiStarRail", None)], single_run=False)
        check("常规批次：附带与收尾补跑照常触发",
              all(k in hits for k in (
                  "monthly", "weekly", "version", "interval",
                  "sweep_monthly", "sweep_version", "sweep_interval", "periodic_status",
              )),
              str(hits))


def test_batch_runner_forwards_single_run():
    print("[4] BatchRunner.run 仅在 single_run=True 时透传参数")
    from game_auto.services.automation_batch import BatchRunner

    seen = []

    def _fake_exec(_ctrl, targets, **kwargs):
        seen.append((targets, dict(kwargs)))
        return None

    runner = BatchRunner(
        _fake_controller(),
        preflight=lambda t: (list(t), []),
        batch_executor=_fake_exec,
    )
    runner.run([("HonkaiStarRail", None)], single_run=False)
    runner.run([("HonkaiStarRail", None)], single_run=True)
    check("single_run=False 不传 single_run 键（兼容既有桩）",
          "single_run" not in seen[0][1], str(seen[0][1]))
    check("single_run=True 显式透传 single_run=True",
          seen[1][1].get("single_run") is True, str(seen[1][1]))


def test_bridge_run_single_app_single_definition():
    print("[5] Bridge 仅保留一处 runSingleApp 定义且走 single_run=True")
    from game_auto.ui.bridge import UiBridge
    from game_auto.ui.bridge_views.overview import OverviewViewMixin

    definers = [cls for cls in UiBridge.__mro__ if "runSingleApp" in cls.__dict__]
    check("UiBridge MRO 仅一处 runSingleApp",
          definers == [OverviewViewMixin], str(definers))


def main():
    test_version_cycle_dedup()
    test_interval_checked_cleared()
    test_single_run_skips_periodic_and_sweeps()
    test_batch_runner_forwards_single_run()
    test_bridge_run_single_app_single_definition()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {FAILURES}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
