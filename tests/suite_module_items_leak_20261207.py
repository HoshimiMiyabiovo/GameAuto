# -*- coding: utf-8 -*-
"""2026-12-07：模块任务子项（ok-hna DailyItems）不得外泄到后续任务。

事故：因缘精灵（ok-hna 模块模式）跑完后，controller.last_module_task_info 里的
6 条子项被同批后面每个任务各写一遍到自己的 game_key 下（重聚独立流程 / Qoder
每日积分 / 薅羊毛集合 / 异环 / 原神 / 蓝色星原），日报里凭空多出别人的日常项，
还把那些游戏的「全部完成 / 脚本 100%」判据带偏。

本套件按真实链路复现：同一个 controller 先跑模块任务、再跑独立任务，
断言子项只落在模块任务自己的 game_key 下。

跑法：.venv\\Scripts\\python.exe tests\\suite_module_items_leak_20261207.py
"""

import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.task_batch_runner as tbr  # noqa: E402
import game_auto.services.daily_progress_tracker as dpt  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("test.module_items_leak")
LOGGER.addHandler(logging.NullHandler())

ITEMS = [
    {"key": "精力作战", "name": "精力作战", "status": "success", "message": "打 2 轮", "current": 3},
    {"key": "每日目标", "name": "每日目标", "status": "success", "message": "领取 3 条"},
    {"key": "今日活跃", "name": "今日活跃", "status": "success", "message": "500/500",
     "current": 500, "total": 500},
    {"key": "活跃度里程碑", "name": "活跃度里程碑", "status": "success", "message": "领取 1 个宝箱"},
    {"key": "帮会助力/战令", "name": "帮会助力/战令", "status": "success", "message": "一键领取完成"},
    {"key": "邮件", "name": "邮件", "status": "already", "message": "无红点"},
]


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} | {detail}")
        FAILURES.append(name)


class FakeTracker:
    def __init__(self):
        self.script_runs = []
        self.tasks = []

    def record_script_run(self, **kwargs):
        self.script_runs.append(kwargs)

    def record_task(self, **kwargs):
        self.tasks.append(kwargs)


class FakeController:
    """只实现 _run_single_task 用到的接口；execute_task 模拟模块模式收尾。"""

    def __init__(self):
        self.logger = LOGGER
        self.stop_current_task = False
        self.watchdog_aborted_task = False
        self.last_module_task_info = {}
        self.active_bettergi_monitor = None

    def execute_task(self, app_key, script_choice):
        self.last_module_task_info = {"DailyItems": [dict(i) for i in ITEMS]}
        return True, "成功", 400


MODULE_APP_CFG = {
    "NexusAnima": {
        "display_name": "因缘精灵",
        "script_name": "ok-hna",
        "module_mode": {"enabled": True},
    }
}


def run_pair():
    """先跑模块任务（写子项），再用同一个 controller 跑独立任务。"""
    controller = FakeController()
    tracker = FakeTracker()
    with patch.object(tbr, "get_app_config", lambda key: MODULE_APP_CFG.get(key, {})), \
         patch.object(tbr, "prepare_app_for_runtime", lambda *a, **k: False), \
         patch.object(tbr, "run_wool_flow_background", lambda *a, **k: (True, "已跳过")), \
         patch.object(tbr, "_auto_query_daily_progress", lambda *a, **k: None), \
         patch.object(tbr, "_verify_script_log_result", lambda *a, **k: None), \
         patch("game_auto.services.game_update_calendar.get_maintenance_state", lambda *a, **k: None), \
         patch.object(dpt, "get_tracker", lambda *a, **k: tracker):
        tbr._run_single_task(controller, "NexusAnima", None, cj_should_run=False)
        tbr._run_single_task(controller, "QoderFlow", None, cj_should_run=False)
    return controller, tracker


def main():
    print("[1] 模块任务子项只落在自己的 game_key 下")
    controller, tracker = run_pair()
    check("模块任务落库 6 条子项", len(tracker.tasks) == 6, len(tracker.tasks))
    check("全部子项 game_key=nexus_anima",
          all(t.get("game_key") == "nexus_anima" for t in tracker.tasks),
          sorted({t.get("game_key") for t in tracker.tasks}))
    check("子项 task_key 与源一致",
          [t.get("task_key") for t in tracker.tasks] == [i["key"] for i in ITEMS],
          [t.get("task_key") for t in tracker.tasks])
    check("两个任务各记一次脚本运行",
          sorted(r.get("game_key") for r in tracker.script_runs) == ["QoderFlow", "nexus_anima"],
          [r.get("game_key") for r in tracker.script_runs])

    print("[2] 独立任务不继承上一轮的模块子项快照")
    check("独立任务跑完后快照已清空", controller.last_module_task_info == {},
          controller.last_module_task_info)

    print("[3] 独立任务即使拿到陈旧快照也不落库（任务开始即清空）")
    stale = FakeController()
    stale.last_module_task_info = {"DailyItems": [dict(i) for i in ITEMS]}
    tracker2 = FakeTracker()
    with patch.object(tbr, "run_wool_flow_background", lambda *a, **k: (True, "已跳过")), \
         patch.object(tbr, "_auto_query_daily_progress", lambda *a, **k: None), \
         patch.object(tbr, "_verify_script_log_result", lambda *a, **k: None), \
         patch.object(dpt, "get_tracker", lambda *a, **k: tracker2):
        tbr._run_single_task(stale, "QoderFlow", None, cj_should_run=False)
    check("QoderFlow 名下 0 条子项", tracker2.tasks == [], tracker2.tasks)
    check("QoderFlow 仍记脚本运行", len(tracker2.script_runs) == 1, tracker2.script_runs)

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
