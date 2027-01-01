"""白银之城 ok-sp 每日分步明细（ok-sp 日志解析 / merge_daily_log / DailyItems 落库 / 离线回填）回归套件。"""

from __future__ import annotations

import logging
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import sandbox_temp

sandbox_temp.install()

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from game_auto.clients.daily_checker import check_games_progress
from game_auto.games.silver_palace import PROFILE as SILVER_PROFILE, merge_daily_log
from game_auto.runtime.task_batch_runner import _persist_task_outcome
from game_auto.services.daily_progress_tracker import DailyProgressTracker
from game_auto.services.ok_sp_daily_parser import (
    parse_ok_sp_log,
    record_ok_sp_script_tasks,
)
from game_auto.services.utils import today_key
from game_auto.storage.workflow_db import WorkflowDB
from game_auto.ui.bridge_backends import daily_progress as dp_backend


_PASSED = 0
_FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global _PASSED, _FAILED
    if cond:
        _PASSED += 1
        print(f"  PASS {name}")
    else:
        _FAILED += 1
        print(f"  FAIL {name}" + (f": {detail}" if detail else ""))


def _make_temp_tracker(tmp: Path) -> DailyProgressTracker:
    db = WorkflowDB(str(tmp / "workflow_test.sqlite3"))
    return DailyProgressTracker(db)


def test_parser_4am_cutoff_and_gui_only() -> None:
    print("[1] 4:00 跨日边界与纯 GUI 空日志不造占位卡")
    tmp = Path(tempfile.mkdtemp(prefix="oksp_4am_"))
    try:
        today = today_key(4)
        yesterday_dt = datetime.strptime(today, "%Y-%m-%d")
        pre_4am_ts = yesterday_dt.replace(hour=3, minute=30, second=0).strftime("%Y-%m-%d %H:%M:%S")
        post_4am_ts = (yesterday_dt + timedelta(hours=10)).strftime("%Y-%m-%d %H:%M:%S")

        # 情况 A：日志只含凌晨 03:30 的记录 -> 属于昨天游戏日 -> 今日返回 None
        log_pre = tmp / "ok-script.log"
        log_pre.write_text(
            f"{pre_4am_ts},100 INFO TaskExecutor OneDragonTask:一条龙完成：待办领取 1 项\n",
            encoding="utf-8",
        )
        check("凌晨 03:30 记录不算今日", parse_ok_sp_log(log_pre, filter_today=True) is None)

        # 情况 B：今日 10:00 只有 ok-script 界面初始化，没有任何 OneDragonTask 痕迹 -> None
        log_gui = tmp / "ok-script-gui.log"
        log_gui.write_text(
            f"{post_4am_ts},001 INFO MainThread ok:app path /opt/ok-sp\n"
            f"{post_4am_ts},002 INFO MainThread TaskExecutor:install ocr translations error for en_US\n"
            f"{post_4am_ts},003 INFO update_window_size hwnd_window:do_update_window_size\n",
            encoding="utf-8",
        )
        check("纯 GUI 初始化不生成卡片", parse_ok_sp_log(log_gui, filter_today=True) is None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_parser_nested_semicolons_and_stamina_pending() -> None:
    print("[2] 括号内分号不被误切 + 历练未清完降级为 pending(current=240)")
    tmp = Path(tempfile.mkdtemp(prefix="oksp_summary_"))
    try:
        today = today_key(4)
        base_dt = datetime.strptime(today, "%Y-%m-%d").replace(hour=19, minute=40, second=0)
        ts1 = base_dt.strftime("%Y-%m-%d %H:%M:%S")
        ts2 = (base_dt + timedelta(seconds=25)).strftime("%Y-%m-%d %H:%M:%S")

        log_file = tmp / "ok-script.log"
        log_file.write_text(
            f"{ts1},100 INFO TaskExecutor OneDragonTask:一条龙：已确认在主世界，开始执行\n"
            f"{ts1},200 INFO TaskExecutor OneDragonTask:点击「领取全部」: Box(x=1, y=2)\n"
            f"{ts2},674 INFO TaskExecutor OneDragonTask:一条龙完成："
            "商城月度采购 2027-01 已采购（跳过）；"
            "待办领取 0 项；"
            "邮箱领取完成；"
            "城市地产普通收益已领取并核验；"
            "同谋赠礼 共送出 0 份（馨西亚二世(未送出)）；"
            "历练跳过（培养目标无符合条件的可刷条目（跳过不消耗体力的获取途径 作战范式；跳过不消耗体力的获取途径 大世界击败【狼人】类敌人后获取）（清单滚动后内容不再变化））；"
            "⚠️ 历练未清完，仍剩精力 240（培养目标无符合条件的可刷条目（跳过不消耗体力的获取途径 作战范式；跳过不消耗体力的获取途径 大世界击败【狼人】类敌人后获取）（清单滚动后内容不再变化））；"
            "侦探行令 纪事已收/行录无可收\n",
            encoding="utf-8",
        )
        res = parse_ok_sp_log(log_file, filter_today=True)
        check("解析结果非空", isinstance(res, dict))
        assert res is not None
        check("game_key 为 silver_palace", res.get("game_key") == "silver_palace")
        check("report_time 正确", res.get("report_time") == ts2, str(res.get("report_time")))
        check("因历练未清完 is_all_success=False", res.get("is_all_success") is False)
        check("has_failed=False", res.get("has_failed") is False)

        tasks = {t["task_key"]: t for t in res["tasks"]}
        check("共解析 7 个步骤（括号内分号未误拆）", len(res["tasks"]) == 7, str(list(tasks.keys())))
        check("商城月度采购=already", tasks.get("商城月度采购", {}).get("status") == "already")
        check("待办事项=already", tasks.get("待办事项", {}).get("status") == "already")
        check("邮箱领取=success", tasks.get("邮箱领取", {}).get("status") == "success")
        check("城市地产收益=success", tasks.get("城市地产收益", {}).get("status") == "success")
        check("同谋赠礼=already", tasks.get("同谋赠礼", {}).get("status") == "already")
        st = tasks.get("历练清体力", {})
        check("历练清体力=pending", st.get("status") == "pending")
        check("历练清体力 current=240", st.get("current") == 240)
        check("历练清体力 total=None", st.get("total") is None)
        check("历练清体力 message 含剩余精力", "仍剩精力 240" in st.get("message", ""))
        check("侦探行令=success", tasks.get("侦探行令", {}).get("status") == "success")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_parser_midrun_abort_identifies_failed_step() -> None:
    print("[3] 中途异常中止无汇总行时：精确识别已完成与失败步骤")
    tmp = Path(tempfile.mkdtemp(prefix="oksp_abort_"))
    try:
        today = today_key(4)
        base_dt = datetime.strptime(today, "%Y-%m-%d").replace(hour=19, minute=23, second=0)
        t1 = base_dt.strftime("%Y-%m-%d %H:%M:%S")
        t2 = (base_dt + timedelta(seconds=20)).strftime("%Y-%m-%d %H:%M:%S")
        t3 = (base_dt + timedelta(seconds=35)).strftime("%Y-%m-%d %H:%M:%S")
        t4 = (base_dt + timedelta(seconds=45)).strftime("%Y-%m-%d %H:%M:%S")

        log_file = tmp / "ok-script.log"
        log_file.write_text(
            f"{t1},100 INFO TaskExecutor OneDragonTask:一条龙：已确认在主世界，开始执行\n"
            f"{t1},200 INFO TaskExecutor OneDragonTask:一条龙：先检测商城月度采购（本月未购才执行，已购则跳过）\n"
            f"{t2},023 INFO TaskExecutor OneDragonTask:商城月度采购（2027-01）完成：审视弹 x5（消耗 300）\n"
            f"{t2},024 INFO TaskExecutor OneDragonTask:一条龙：开始待办事项领取（ESC → 待办事项 → 城中漫游）\n"
            f"{t3},180 INFO TaskExecutor OneDragonTask:一条龙：待办事项领取完成，本次领取 1 项\n"
            f"{t3},337 INFO TaskExecutor OneDragonTask:一条龙：开始邮箱领取（ESC → 邮件图标 →「领取全部」）\n"
            f"{t4},350 INFO TaskExecutor OneDragonTask:[恢复] 邮箱领取 有意中止，不重试：TaskDisabledException: 手动停止\n",
            encoding="utf-8",
        )
        res = parse_ok_sp_log(log_file, filter_today=True)
        check("中止日志解析非空", isinstance(res, dict))
        assert res is not None
        check("has_failed=True", res.get("has_failed") is True)
        check("is_all_success=False", res.get("is_all_success") is False)
        tasks = {t["task_key"]: t for t in res["tasks"]}
        check("商城月度采购=success", tasks.get("商城月度采购", {}).get("status") == "success")
        check("待办事项=success", tasks.get("待办事项", {}).get("status") == "success")
        check("邮箱领取=failed", tasks.get("邮箱领取", {}).get("status") == "failed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_merge_daily_log_contracts() -> None:
    print("[4] merge_daily_log 原地升级旧卡 / 保护新鲜 DB 明细 / 保护 failed 状态")
    check("档案声明 daily_tool=ok-sp", SILVER_PROFILE.daily_tool == "ok-sp")
    check("档案声明 daily_parser", "ok_sp_daily_parser" in SILVER_PROFILE.daily_parser)
    check("档案声明 daily_merge", "merge_daily_log" in SILVER_PROFILE.daily_merge)

    today = today_key(4)
    dt = datetime.strptime(today, "%Y-%m-%d").replace(hour=19, minute=40, second=27)
    log_ts = dt.timestamp()
    report_time = dt.strftime("%Y-%m-%d %H:%M:%S")
    parsed_pending = {
        "game_key": "silver_palace",
        "game_name": "白银之城",
        "report_time": report_time,
        "tasks": [
            {"key": "待办事项", "name": "待办事项", "task_key": "待办事项", "task_name": "待办事项",
             "source": "script", "status": "already", "message": "领取 0 项", "current": None, "total": None},
            {"key": "历练清体力", "name": "历练清体力", "task_key": "历练清体力", "task_name": "历练清体力",
             "source": "script", "status": "pending", "message": "未清完，仍剩精力 240", "current": 240, "total": None},
        ],
        "is_all_success": False,
        "has_failed": False,
        "progress_percent": 50,
    }

    # 4a: 仅有 legacy script_ok-sp 行 -> 原地展开分步并重写 ok-sp 文案
    legacy_game = {
        "game_key": "silver_palace",
        "game_name": "白银之城",
        "uid": "",
        "nickname": "",
        "is_all_success": True,
        "has_failed": False,
        "progress_percent": 100,
        "checked_at": log_ts + 5,
        "tasks": [{"task_key": "script_ok-sp", "task_name": "ok-sp", "source": "script",
                   "status": "success", "message": "成功", "current": None, "total": None}],
        "errors": [],
    }
    ret = merge_daily_log(None, legacy_game, parsed_pending, "ok-sp", "silver_palace")
    check("merge_daily_log 原地修改 game dict", ret is legacy_game and len(legacy_game["tasks"]) == 3)
    check("旧卡升为 is_all_success=False", legacy_game["is_all_success"] is False)
    check("script_ok-sp 提示未完成项", "历练清体力" in legacy_game["tasks"][0]["message"])

    # 4b: DB 已有新鲜 DailyItems（checked_at >= log_ts）-> 不被日志覆盖
    fresh_db_game = {
        "game_key": "silver_palace",
        "game_name": "白银之城",
        "uid": "",
        "nickname": "",
        "is_all_success": True,
        "has_failed": False,
        "progress_percent": 100,
        "checked_at": log_ts + 2,
        "tasks": [
            {"task_key": "script_ok-sp", "task_name": "ok-sp", "source": "script", "status": "success", "message": "成功"},
            {"task_key": "商城月度采购", "task_name": "商城月度采购", "source": "script", "status": "success", "message": "已买"},
        ],
        "errors": [],
    }
    merge_daily_log(None, fresh_db_game, parsed_pending, "ok-sp", "silver_palace")
    check("DB 已有新鲜明细时原样保留", len(fresh_db_game["tasks"]) == 2 and fresh_db_game["tasks"][1]["task_key"] == "商城月度采购")

    # 4c: 用户独立跑了更新的 ok-sp（log_ts > checked_at + 15）-> 用新日志刷新
    stale_db_game = dict(fresh_db_game, checked_at=log_ts - 120)
    stale_db_game["tasks"] = list(fresh_db_game["tasks"])
    merge_daily_log(None, stale_db_game, parsed_pending, "ok-sp", "silver_palace")
    check("日志明显新于 DB 时更新为新明细", len(stale_db_game["tasks"]) == 3 and stale_db_game["is_all_success"] is False)

    # 4d: DB 只有 script_ok-sp=failed（且比日志新）-> 保护 failed 不被旧成功日志洗白
    parsed_old_ok = {
        "game_key": "silver_palace",
        "report_time": (dt - timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S"),
        "tasks": [{"key": "待办事项", "name": "待办事项", "task_key": "待办事项", "task_name": "待办事项",
                   "source": "script", "status": "success", "message": "领取 1 项", "current": None, "total": None}],
        "is_all_success": True,
        "has_failed": False,
        "progress_percent": 100,
    }
    failed_game = {
        "game_key": "silver_palace",
        "game_name": "白银之城",
        "is_all_success": False,
        "has_failed": True,
        "progress_percent": 0,
        "checked_at": log_ts,
        "tasks": [{"task_key": "script_ok-sp", "task_name": "ok-sp", "source": "script",
                   "status": "failed", "message": "启动超时"}],
        "errors": [],
    }
    merge_daily_log(None, failed_game, parsed_old_ok, "ok-sp", "silver_palace")
    check("较新 failed 状态不被较早成功日志洗白", failed_game["has_failed"] is True and len(failed_game["tasks"]) == 1)


def test_task_batch_runner_persists_daily_items_and_unfinished_msg() -> None:
    print("[5] task_batch_runner._persist_task_outcome 同步落库 DailyItems 与未完成提醒")
    tmp = Path(tempfile.mkdtemp(prefix="oksp_persist_"))
    try:
        test_db_path = tmp / "batch_test.sqlite3"
        controller = SimpleNamespace(logger=logging.getLogger("test_oksp_batch"))
        module_info = {
            "DailyItems": [
                {"key": "商城月度采购", "name": "商城月度采购", "status": "already", "message": "2027-01 已采购"},
                {"key": "邮箱领取", "name": "邮箱领取", "status": "success", "message": "邮箱领取完成"},
                {"key": "历练清体力", "name": "历练清体力", "status": "pending",
                 "message": "未清完，仍剩精力 240", "current": 240, "total": None},
            ]
        }
        with mock.patch("game_auto.settings.paths.WORKFLOW_DB_PATH", test_db_path):
            _persist_task_outcome(
                controller,
                app_key="SilverPalace",
                script_name="ok-sp",
                display_name="白银之城",
                state="success",
                message="成功",
                duration=42,
                ok_script_attempt=None,
                module_info=module_info,
            )

        tracker = DailyProgressTracker(WorkflowDB(str(test_db_path)))
        snap = tracker.load_today()
        sp = next((g for g in snap.games if g.game_key == "silver_palace"), None)
        check("tracker 中写入了 silver_palace", sp is not None)
        assert sp is not None
        by_key = {t.task_key: t for t in sp.tasks}
        check("script_ok-sp 不再盲写'成功'而是标出未完成项",
              "历练清体力" in by_key.get("script_ok-sp").message)
        check("落库了 3 个分步明细", all(k in by_key for k in ("商城月度采购", "邮箱领取", "历练清体力")))
        check("历练清体力 extra.current=240", by_key["历练清体力"].extra.get("current") == 240)
        check("GameDailyRecord.completion_state() == pending", sp.completion_state() == "pending")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_daily_checker_backfill_and_scope() -> None:
    print("[6] daily_checker 回填旧记录与单游戏作用域隔离")
    tmp = Path(tempfile.mkdtemp(prefix="oksp_checker_"))
    try:
        today = today_key(4)
        base_dt = datetime.strptime(today, "%Y-%m-%d").replace(hour=19, minute=40, second=0)
        ts = base_dt.strftime("%Y-%m-%d %H:%M:%S")
        log_dir = tmp / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "ok-script.log").write_text(
            f"{ts},100 INFO TaskExecutor OneDragonTask:一条龙：已确认在主世界，开始执行\n"
            f"{ts},200 INFO TaskExecutor OneDragonTask:一条龙完成：待办领取 0 项；⚠️ 历练未清完，仍剩精力 120（仅测试）；侦探行令 纪事已收/行录无可收\n",
            encoding="utf-8",
        )

        tracker = _make_temp_tracker(tmp)
        tracker.record_script_run("silver_palace", "白银之城", "ok-sp", "success", "成功")

        with mock.patch.dict("os.environ", {"GAMEAUTO_OKSP_LOG_DIR": str(log_dir)}):
            # 只请求查 nte 时不应顺手改写 silver_palace
            check_games_progress({}, game_keys=["nte"], tracker=tracker)
            snap_nte_only = tracker.load_today()
            sp_before = next(g for g in snap_nte_only.games if g.game_key == "silver_palace")
            check("只查 nte 时不顺手回填 silver_palace", len(sp_before.tasks) == 1)

            # 请求查 silver_palace 时通过 check_games_progress 自动触发回填
            check_games_progress({}, game_keys=["silver_palace"], tracker=tracker)
            snap_sp = tracker.load_today()
            sp_mid = next(g for g in snap_sp.games if g.game_key == "silver_palace")
            check("查 silver_palace 时 check_games_progress 回填 3 条分步任务",
                  len(sp_mid.tasks) == 4, f"tasks={len(sp_mid.tasks)}")

        snap_after = tracker.load_today()
        sp_after = next(g for g in snap_after.games if g.game_key == "silver_palace")
        by_key = {t.task_key: t for t in sp_after.tasks}
        check("旧 script_ok-sp 行被刷新为已收工提示", "历练清体力" in by_key["script_ok-sp"].message)
        check("分步明细落库且 completion_state==pending",
              "历练清体力" in by_key and sp_after.completion_state() == "pending")

        # 再次调用（已有新鲜 DailyItems）不应重复覆写
        time.sleep(0.02)
        wrote_again = record_ok_sp_script_tasks(tracker, log_dir=log_dir)
        check("已有新鲜 DailyItems 时二次调用跳过覆写", wrote_again == 0, f"wrote_again={wrote_again}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_bridge_inject_and_completion_state() -> None:
    print("[7] DailyProgressBridge 日志注入（无 DB / 旧 DB 升级）+ completion_state 联动")
    tmp = Path(tempfile.mkdtemp(prefix="oksp_bridge_"))
    try:
        today = today_key(4)
        ts = datetime.strptime(today, "%Y-%m-%d").replace(hour=19, minute=40, second=27).strftime("%Y-%m-%d %H:%M:%S")
        log_dir = tmp / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "ok-script.log").write_text(
            f"{ts},100 INFO TaskExecutor OneDragonTask:一条龙：已确认在主世界，开始执行\n"
            f"{ts},200 INFO TaskExecutor OneDragonTask:一条龙完成：待办领取 0 项；⚠️ 历练未清完，仍剩精力 240（无可刷条目）；侦探行令 纪事已收/行录无可收\n",
            encoding="utf-8",
        )
        bridge = SimpleNamespace(
            _attach_completion_state=dp_backend._attach_completion_state,
            _extract_task_counts=dp_backend._extract_task_counts,
        )
        with mock.patch.dict("os.environ", {"GAMEAUTO_OKSP_LOG_DIR": str(log_dir)}):
            # 空 DB 独立运行场景（not replaced）
            games_standalone: list[dict] = []
            dp_backend._inject_external_log_progress(bridge, games_standalone)
            dp_backend._tag_workflow_flags(games_standalone)
            dp_backend._attach_completion_state(games_standalone)
            sp1 = next((g for g in games_standalone if g.get("game_key") == "silver_palace"), None)
            check("空 DB 注入独立运行卡片", sp1 is not None and sp1.get("completion_state") == "pending")
            check("独立运行带 3 条完整 task_key 明细",
                  sp1 is not None and all("task_key" in t for t in sp1.get("tasks", [])))

            # 旧 DB 只有 script_ok-sp=success（今天截图同款）-> 原地升成分步 + 待完成
            games_legacy: list[dict] = [{
                "game_key": "silver_palace",
                "game_name": "白银之城",
                "uid": "",
                "nickname": "",
                "is_all_success": True,
                "has_failed": False,
                "progress_percent": 100,
                "checked_at": time.time(),
                "tasks": [{"task_key": "script_ok-sp", "task_name": "ok-sp",
                           "source": "script", "status": "success", "message": "成功"}],
                "errors": [],
            }]
            dp_backend._inject_external_log_progress(bridge, games_legacy)
            dp_backend._tag_workflow_flags(games_legacy)
            dp_backend._attach_completion_state(games_legacy)
            sp2 = games_legacy[0]
            check("旧 DB 卡片 completion_state 转为 pending", sp2.get("completion_state") == "pending")
            check("旧 DB ok-sp 行被改写提示未完成项",
                  "历练清体力" in sp2["tasks"][0].get("message", ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    test_parser_4am_cutoff_and_gui_only()
    test_parser_nested_semicolons_and_stamina_pending()
    test_parser_midrun_abort_identifies_failed_step()
    test_merge_daily_log_contracts()
    test_task_batch_runner_persists_daily_items_and_unfinished_msg()
    test_daily_checker_backfill_and_scope()
    test_bridge_inject_and_completion_state()
    print("-" * 60)
    print(f"结果：{_PASSED}/{_PASSED + _FAILED} 通过")
    return 0 if _FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
