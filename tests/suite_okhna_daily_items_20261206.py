# -*- coding: utf-8 -*-
"""2026-12-06：ok-hna 每日子项落库（DailyItems 透传链路）回归。

覆盖：
1. _record_module_daily_items 正常写入（key/status/message/current/total → 行 + extra_json）
2. 失败/跳过子项不覆盖当天已 success 行（protect 语义，还原 12-06「16:49 打 6 轮、18:25 没打」场景）
3. success 子项覆盖旧行（后写为准）
4. 残缺子项（缺 key / 非 dict）跳过不炸
5. controller.last_module_task_info 快照在 execute_task module 分支被保存（源码合约）

跑法：.venv\\Scripts\\python.exe tests\\suite_okhna_daily_items_20261206.py
"""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sandbox_temp import install  # noqa: E402

install()

from game_auto.services.daily_progress_tracker import DailyProgressTracker  # noqa: E402
from game_auto.storage.workflow_db import WorkflowDB  # noqa: E402
from game_auto.runtime.task_batch_runner import _record_module_daily_items  # noqa: E402

CHECKS = []


def check(name, cond, detail=""):
    CHECKS.append((name, bool(cond), detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" | {detail}" if detail and not cond else ""))


ITEMS_FULL = [
    {"key": "精力作战", "name": "精力作战", "status": "success", "message": "打 6 轮，体力 240 → 120", "current": 120, "total": None},
    {"key": "每日目标", "name": "每日目标", "status": "success", "message": "领取 3 条，活跃度 0 → 500"},
    {"key": "今日活跃", "name": "今日活跃", "status": "success", "message": "500/500", "current": 500, "total": 500},
    {"key": "活跃度里程碑", "name": "活跃度里程碑", "status": "success", "message": "领取 1 个里程碑宝箱（活跃度 500）"},
    {"key": "帮会助力/战令", "name": "帮会助力/战令", "status": "success", "message": "奖励页+任务页一键领取完成（共 1 轮）"},
    {"key": "邮件", "name": "邮件", "status": "already", "message": "无红点，没有可领取附件"},
]


def rows(db_path, game_key="nexus_anima", date_key=None):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    sql = "select task_key, task_name, source, status, message, extra_json from daily_progress where game_key=?"
    params = [game_key]
    if date_key:
        sql += " and date_key=?"
        params.append(date_key)
    return {r["task_key"]: dict(r) for r in conn.execute(sql, params)}


def main():
    tmp = Path(tempfile.mkdtemp(prefix="okhna_daily_items_"))
    db_path = str(tmp / "workflow.sqlite3")
    tracker = DailyProgressTracker(WorkflowDB(db_path))
    logger = type("L", (), {"warning": staticmethod(lambda *a, **k: None),
                            "info": staticmethod(lambda *a, **k: None)})()

    print("[1] 正常写入：6 条子项全部落库")
    n = _record_module_daily_items(tracker, "nexus_anima", "因缘精灵", ITEMS_FULL, logger)
    check("返回记录数 6", n == 6, str(n))
    got = rows(db_path)
    check("行数 6+1(script_ok-hna 由调用方写，这里 6)", len(got) == 6, str(list(got)))
    stamina = got.get("精力作战", {})
    check("精力作战 message", stamina.get("message") == "打 6 轮，体力 240 → 120", stamina.get("message"))
    check("精力作战 extra.current=120", '"current": 120' in (stamina.get("extra_json") or ""),
          stamina.get("extra_json"))
    activity = got.get("今日活跃", {})
    check("今日活跃 500/500 extra", '"current": 500' in (activity.get("extra_json") or "")
          and '"total": 500' in (activity.get("extra_json") or ""), activity.get("extra_json"))
    check("今日活跃 status=success", activity.get("status") == "success", activity.get("status"))
    check("邮件 already", got.get("邮件", {}).get("status") == "already", got.get("邮件", {}).get("status"))
    check("source=script", all(r["source"] == "script" for r in got.values()))

    print("[2] failed/skipped 不覆盖当天 success（16:49 打 6 轮 → 18:25 体力耗尽没打）")
    replay = [
        {"key": "精力作战", "name": "精力作战", "status": "skipped",
         "message": "剩余体力 9 不足一次作战（单次 20）", "current": 9, "total": None},
        {"key": "每日目标", "name": "每日目标", "status": "skipped", "message": "本轮未跑到"},
    ]
    n2 = _record_module_daily_items(tracker, "nexus_anima", "因缘精灵", replay, logger)
    check("返回记录数 2", n2 == 2, str(n2))
    got2 = rows(db_path)
    check("精力作战保留 success+原 message", got2["精力作战"]["status"] == "success"
          and got2["精力作战"]["message"] == "打 6 轮，体力 240 → 120", got2["精力作战"]["message"])
    check("每日目标仍是 success", got2["每日目标"]["status"] == "success", got2["每日目标"]["status"])

    print("[3] success 子项正常覆盖旧行（后写为准）")
    update = [{"key": "每日目标", "name": "每日目标", "status": "success",
               "message": "领取 4 条，活跃度 500 → 900"}]
    _record_module_daily_items(tracker, "nexus_anima", "因缘精灵", update, logger)
    got3 = rows(db_path)
    check("每日目标更新为新 message", got3["每日目标"]["message"] == "领取 4 条，活跃度 500 → 900",
          got3["每日目标"]["message"])

    print("[4] 残缺子项安全跳过")
    dirty = [
        {"name": "无key子项", "status": "success", "message": "缺 key 应被跳过"},
        "不是dict",
        {"key": "邮件", "name": "邮件", "status": "success", "message": "邮件附件已全部领取"},
    ]
    n4 = _record_module_daily_items(tracker, "nexus_anima", "因缘精灵", dirty, logger)
    check("残缺输入只落 1 条（邮件）", n4 == 1, str(n4))
    got4 = rows(db_path)
    check("邮件 already→success 覆盖", got4["邮件"]["status"] == "success", got4["邮件"]["status"])
    check("无key子项未入库", "无key子项" not in got4)

    print("[5] controller 快照合约（execute_task module 分支保存 info）")
    src = (
        (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "automation_controller.py").read_text(encoding="utf-8")
        + "\n"
        + (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "task_run.py").read_text(encoding="utf-8")
    )
    check("last_module_task_info 初始化存在", "self.module_info: Dict[str, Any] = {}" in src)
    check("module 分支保存 info 快照", "self.last_module_task_info = dict(result.info)" in src)
    runner_src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "task_batch_runner.py").read_text(encoding="utf-8")
    check("批次层读 last_module_task_info 落库", "last_module_task_info" in runner_src
          and "_record_module_daily_items" in runner_src)
    # ok-hna 是仓库外的兄弟脚本项目，换机后位置不同：路径走环境变量 OK_HNA_ROOT，
    # 缺省按 <项目上级>/autoGame/ok-hna 找；找不到就跳过这两条外部源码断言，避免
    # 套件只能跑在作者本机（此前写死本机绝对路径，路径本身也随仓库公开了）。
    okhna_daily = Path(os.environ.get(
        "OK_HNA_ROOT", PROJECT_ROOT.parent / "autoGame" / "ok-hna")) / "tasks" / "daily.py"
    if okhna_daily.is_file():
        okhna_src = okhna_daily.read_text(encoding="utf-8")
        check("ok-hna 写 DailyItems", "self.info['DailyItems'] = []" in okhna_src)
        check("ok-hna 精力作战幂等兜底", "_record_stamina_item" in okhna_src)
    else:
        print(f"  SKIP 未找到 ok-hna 脚本源码（{okhna_daily}），跳过外部源码断言")

    failed = [name for name, ok, _ in CHECKS if not ok]
    print(f"\n结果：{len(CHECKS) - len(failed)}/{len(CHECKS)} 通过")
    if failed:
        print("失败项：", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
