"""异环活跃度改按 ok-nte 日志 F1 面板 OCR 读数判定回归（2026-12-28）。

背景（用户口径）：2026-12-28 异环日常核心 3 项成功、边角 4 项失败，卡片活跃度
只有 30/100 判 failed——但塔吉多 roleHome 的 dayvalue 是 stale 旧值（2026-11-05
事故后仅展示），ok-nte 自己在 14:07 领活跃度奖励时从 F1 活动面板 OCR 到的是 100。
定案：「活跃度」判定与展示一律以 ok-nte 日志里的 F1 面板读数为准。

本套件锁住这条链：
1. 解析器识别 `ocr found daily activity N` / `info_set daily activity N`，一天多读
   取最大值（避免面板加载中误读 0 覆盖已读到的 100），产出「活跃度」计数任务
   （extra current/total=100，满 100 记 success、未满记 pending）；
2. 合并展示时，日志里的「活跃度」优先，丢掉库里 roleHome 的 stale 行，且进度
   百分比用活跃度读数（不再显示脚本子任务 3/7=42%）；
3. completion_state：日常领取 success + 活跃度 100 → completed（即使边角失败）；
   活跃度 <100 仍按旧口径否决（有失败项 → failed，无失败项 → pending）；
4. check_games_progress 把解析出的「活跃度」带 extra 落库（UPSERT 覆盖 roleHome
   的 stale 30 行），卡片取库即 completed；
5. 没有活跃度读数（旧日志/未跑到）时保持原样：不新增占位行。

只构造合成日志与临时库，不读真实日志、不写生产库。
跑法：PYTHONIOENCODING=utf-8 .venv\\Scripts\\python.exe -m pytest tests/suite_nte_activity_from_log_20261228.py -q
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as install_sandbox_temp

install_sandbox_temp()
# 临时库必须放 .temp（data/ 下会被「测试进程不写生产库」守卫拦掉）
TEMP_ROOT = PROJECT_ROOT / ".temp"
TEMP_ROOT.mkdir(parents=True, exist_ok=True)

from game_auto.clients import daily_checker as dc  # noqa: E402
from game_auto.games import nte as nte_mod  # noqa: E402
from game_auto.services import daily_progress_tracker as dpt  # noqa: E402
from game_auto.services import ok_nte_daily_parser as op  # noqa: E402

_SUMMARY_LINES = [
    "2026-12-28 14:15:40,459 INFO TaskExecutor DailyRoutineTask:info_set "
    "success ['异象界域', '一咖舍', '日常领取']",
    "2026-12-28 14:15:40,459 INFO TaskExecutor DailyRoutineTask:info_set "
    "failed ['影院约会', '喷泉签到', '异象家具', '羁遇赠礼']",
    "2026-12-28 14:15:40,459 INFO TaskExecutor DailyRoutineTask:info_set skipped []",
]


def _write_log(tmp: Path, lines: list[str]) -> Path:
    path = tmp / "ok-script.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ── 1. 解析器 ────────────────────────────────────────────────────────────
def test_parser_activity_uses_day_max():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        log = _write_log(Path(tmp), [
            "2026-12-28 14:03:06,800 INFO TaskExecutor AnomalyTask:info_set 当前任务 异象界域",
            "2026-12-28 14:03:07,242 INFO TaskExecutor AnomalyTask:ocr found daily activity 0",
            "2026-12-28 14:03:07,242 INFO TaskExecutor AnomalyTask:info_set daily activity 0",
            "2026-12-28 14:07:17,949 INFO TaskExecutor DailyClaimTask:ocr found daily activity 60",
            "2026-12-28 14:07:17,949 INFO TaskExecutor DailyClaimTask:info_set daily activity 60",
            "2026-12-28 14:07:19,000 INFO TaskExecutor DailyClaimTask:ocr found daily activity 180",
            "2026-12-28 14:07:19,000 INFO TaskExecutor DailyClaimTask:info_set daily activity 180",
            "2026-12-28 14:07:21,000 INFO TaskExecutor DailyClaimTask:info_set daily activity 100",
            # 面板加载中误读 0，不能把已读到的 100 覆盖回 0
            "2026-12-28 14:09:00,000 INFO TaskExecutor AnomalyTask:info_set daily activity 0",
            *_SUMMARY_LINES,
        ])
        data = op.parse_ok_nte_log(log)
    assert data is not None
    activities = [t for t in data["tasks"] if t["task_name"] == "活跃度"]
    assert len(activities) == 1, activities
    act = activities[0]
    assert act["extra"] == {"current": 100, "total": 100}, act
    assert act["status"] == "success", act
    assert act["message"] == "100/100"
    # 完成度跟活跃度走，不再被 3/7 的脚本子任务比例拖成 42%
    assert data["progress_percent"] == 100, data["progress_percent"]


def test_parser_activity_partial_is_pending():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        log = _write_log(Path(tmp), [
            "2026-12-28 14:07:17,949 INFO TaskExecutor DailyClaimTask:info_set daily activity 70",
            *_SUMMARY_LINES,
        ])
        data = op.parse_ok_nte_log(log)
    assert data is not None
    act = next(t for t in data["tasks"] if t["task_name"] == "活跃度")
    assert act["extra"] == {"current": 70, "total": 100}
    assert act["status"] == "pending"
    assert act["message"] == "70/100"
    assert data["progress_percent"] == 70, data["progress_percent"]


def test_parser_no_activity_line_adds_nothing():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        log = _write_log(Path(tmp), [
            "2026-12-28 14:03:07,242 INFO TaskExecutor AnomalyTask:info_set daily activity None",
            *_SUMMARY_LINES,
        ])
        data = op.parse_ok_nte_log(log)
    assert data is not None
    assert not [t for t in data["tasks"] if t["task_name"] == "活跃度"], data["tasks"]


# ── 2. 合并展示 ──────────────────────────────────────────────────────────
def _ok_nte_data(activity: int | None = 100):
    tasks = [
        {"task_key": "日常领取", "task_name": "日常领取", "status": "success", "message": ""},
        {"task_key": "影院约会", "task_name": "影院约会", "status": "failed", "message": ""},
    ]
    if activity is not None:
        tasks.append({
            "task_key": "活跃度", "task_name": "活跃度",
            "status": "success" if activity >= 100 else "pending",
            "message": f"{activity}/100",
            "extra": {"current": activity, "total": 100},
        })
    return {
        "game_key": "nte", "game_name": "异环", "uid": "", "nickname": "ok-nte",
        "is_all_success": False, "has_failed": True, "progress_percent": 42,
        "tasks": tasks, "errors": ["影院约会 失败"], "report_time": "2026-12-28 14:15:40",
    }


def test_merge_prefers_log_activity_and_drops_stale():
    game = {
        "game_key": "nte", "game_name": "异环",
        "tasks": [
            {"task_key": "sign_BBS", "task_name": "BBS签到", "status": "success"},
            {"task_key": "sign_异环", "task_name": "异环签到", "status": "success"},
            {"task_key": "游戏签到", "task_name": "游戏签到", "status": "success"},
            {"task_key": "活跃度", "task_name": "活跃度", "status": "pending",
             "message": "30/100", "extra": {"current": 30, "total": 100, "stale": True}},
        ],
        "has_failed": False, "progress_percent": 30,
    }
    nte_mod.merge_daily_log(None, game, _ok_nte_data(100), "ok-nte", "nte")
    activities = [t for t in game["tasks"] if t["task_name"] == "活跃度"]
    assert len(activities) == 1, activities
    assert activities[0]["extra"] == {"current": 100, "total": 100}
    assert "stale" not in activities[0]["extra"]
    assert game["progress_percent"] == 100, game["progress_percent"]
    assert game["progress_source"] == "real"
    names = [t["task_name"] for t in game["tasks"]]
    assert "游戏签到" not in names and "BBS签到" in names and "异环签到" in names, names


def test_merge_without_log_activity_keeps_old_behavior():
    game = {
        "game_key": "nte", "game_name": "异环",
        "tasks": [
            {"task_key": "活跃度", "task_name": "活跃度", "status": "pending",
             "message": "30/100", "extra": {"current": 30, "total": 100, "stale": True}},
        ],
        "has_failed": False, "progress_percent": 30,
    }
    nte_mod.merge_daily_log(None, game, _ok_nte_data(None), "ok-nte", "nte")
    assert any(t["task_name"] == "活跃度" and t["extra"].get("stale") for t in game["tasks"])
    assert game["progress_percent"] == 42, game["progress_percent"]


# ── 3. completion_state ──────────────────────────────────────────────────
def _rec(activity: int, edge_failed: bool = True):
    tasks = [
        dpt.DailyTaskRecord("日常领取", "日常领取", "script", "success"),
        dpt.DailyTaskRecord(
            "活跃度", "活跃度", "script", "success" if activity >= 100 else "pending",
            message=f"{activity}/100",
            extra={"current": activity, "total": 100},
        ),
    ]
    if edge_failed:
        tasks.append(dpt.DailyTaskRecord("影院约会", "影院约会", "script", "failed"))
    return dpt.GameDailyRecord(
        game_key="nte", game_name="异环", tasks=tasks,
        errors=["影院约会 失败"] if edge_failed else [],
    )


def test_completion_uses_log_activity():
    rec_full = _rec(100)
    assert rec_full.completion_state() == "completed"
    assert rec_full.real_progress_percent() == 100

    rec_partial = _rec(70)  # 有边角失败项：活跃度未满仍判 failed（旧口径否决保留）
    assert rec_partial.completion_state() == "failed"

    rec_partial_clean = _rec(70, edge_failed=False)
    assert rec_partial_clean.completion_state() == "pending"


# ── 4. 落库 ──────────────────────────────────────────────────────────────
def test_check_games_progress_records_log_activity_with_extra():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        db_path = str(Path(tmp) / "workflow.sqlite3")
        tracker = dpt.get_tracker(db_path)
        status = dc.GameDailyStatus(
            game_key="nte", game_name="异环", uid="250000000001", nickname="测试角色",
            is_daily_completed=False,
            tasks=[
                dc.DailyTaskItem(name="活跃度", current=30, total=100, is_completed=False),
                dc.DailyTaskItem(name="本性像素", current=360, total=360, is_completed=True),
                dc.DailyTaskItem(name="都市活力", current=0, total=700, is_completed=False),
                dc.DailyTaskItem(name="异环签到", current=1, total=1, is_completed=True),
            ],
        )
        parsed = op.parse_ok_nte_log(
            _write_log(Path(tmp), [
                "2026-12-28 14:07:17,949 INFO TaskExecutor DailyClaimTask:info_set daily activity 100",
                *_SUMMARY_LINES,
            ])
        )
        assert parsed is not None
        parsed["tasks"].insert(0, {"task_key": "日常领取", "task_name": "日常领取",
                                   "status": "success", "message": ""})
        with patch.object(dc, "check_tajiduo_daily", lambda **kw: status), \
             patch.object(op, "parse_latest_ok_nte_log", lambda: parsed), \
             patch.object(dc, "_record_whimbox_script_tasks", lambda tracker: None):
            dc.check_games_progress(
                config={"tajiduo_sign": {"token": "t", "deviceid": "d", "uid": "250000000001"}},
                game_keys=["nte"],
                tracker=tracker,
            )
        snap = tracker.load_today()
    game = next(g for g in snap.games if g.game_key == "nte")
    activities = [t for t in game.tasks if t.task_name == "活跃度"]
    assert len(activities) == 1, activities
    assert activities[0].extra == {"current": 100, "total": 100}, activities[0].extra
    assert activities[0].source == "script"
    assert activities[0].status == "success"
    assert game.completion_state() == "completed", game.completion_state()


def main():
    tests = [
        value for name, value in globals().items()
        if name.startswith("test_") and callable(value)
    ]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"ALL PASS ({len(tests)} 组)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
