"""每日进度占位卡不得冒充「未完成」回归（2026-12-11）。

背景：2026-12-11 用户还没开始跑，每日进度页却显示「2026-12-11 记录：2 款游戏，
0 完成，0 失败，2 未完成」。当天库里一条记录都没有，那两张卡片是
`_inject_external_log_progress`（异环）与 `_ensure_baijing_placeholder`（白荆）
注入的占位卡；`_attach_completion_state` 把它们判成 pending，QML 直接按
「未完成」计入汇总——把"没跑过"说成了"跑了没做完"。

口径：占位卡打 `not_started=True`，UI 单独显示「未开始 / 待执行」并排除出
「未完成」计数；库里已有真实记录、或当日脚本日志存在时不得打该标记。

跑法：.venv\\Scripts\\python.exe tests\\suite_daily_placeholder_not_started_20261211.py
"""

import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.games.base as base  # noqa: E402
import game_auto.ui.bridge_backends.daily_progress as dp  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class FakeBridge:
    def _real_completion_percent(self, game_key, tasks):
        return None, None


def _inject(games, log_by_game=None):
    """跑一遍真实的注入链路；log_by_game 模拟"某游戏今天有脚本日志"。"""
    log_by_game = log_by_game or {}

    def _fake_latest(self):
        return log_by_game.get(self.game_key)

    with patch.object(base.GameProfile, "latest_daily_log", _fake_latest):
        dp._inject_external_log_progress(FakeBridge(), games)
        dp._ensure_baijing_placeholder(FakeBridge(), games)
    return games


def _by_key(games, key):
    return [g for g in games if g.get("game_key") == key]


def test_placeholder_marked():
    print("[1] 今日无记录：占位卡必须带 not_started")
    games = _inject([])
    nte = _by_key(games, "nte")
    baijing = _by_key(games, "baijing")
    check("异环占位卡存在", len(nte) == 1, games)
    check("白荆占位卡存在", len(baijing) == 1, games)
    check("异环占位卡 not_started=True", bool(nte) and nte[0].get("not_started") is True, nte)
    check("白荆占位卡 not_started=True",
          bool(baijing) and baijing[0].get("not_started") is True, baijing)
    # 占位卡仍要保留可见的任务清单（异环「游戏内每日」/白荆内置流程）
    check("异环占位保留「游戏内每日」",
          bool(nte) and any(t.get("task_name") == "游戏内每日" for t in nte[0].get("tasks") or []),
          nte)
    check("白荆占位保留内置任务清单",
          bool(baijing) and len(baijing[0].get("tasks") or []) > 0, baijing)


def test_real_record_not_marked():
    print("[2] 库里有真实记录：合并占位任务但不打 not_started")
    games = [{
        "game_key": "nte",
        "game_name": "异环",
        "uid": "",
        "nickname": "",
        "is_all_success": False,
        "has_failed": False,
        "progress_percent": 0,
        "tasks": [{"task_key": "社区签到", "task_name": "社区签到",
                   "status": "success", "message": ""}],
        "errors": [],
    }]
    _inject(games)
    nte = _by_key(games, "nte")
    check("真实记录卡片只有一张", len(nte) == 1, games)
    check("真实记录卡片不带 not_started",
          bool(nte) and not nte[0].get("not_started"), nte)
    check("真实记录的任务没被占位覆盖",
          bool(nte) and any(t.get("task_name") == "社区签到" for t in nte[0].get("tasks") or []),
          nte)


def test_log_present_not_marked():
    print("[3] 当日脚本日志存在：注入的是真实进度，不打 not_started")
    log = {
        "game_key": "nte",
        "game_name": "异环",
        "uid": "",
        "nickname": "ok-nte",
        "is_all_success": True,
        "has_failed": False,
        "progress_percent": 100,
        "tasks": [{"task_key": "日常领取", "task_name": "日常领取",
                   "status": "success", "message": ""}],
        "errors": [],
    }
    games = _inject([], log_by_game={"nte": log})
    nte = _by_key(games, "nte")
    check("日志卡片存在", len(nte) == 1, games)
    check("日志卡片不带 not_started", bool(nte) and not nte[0].get("not_started"), nte)


def test_baijing_not_duplicated():
    print("[4] 白荆已有卡片：不重复注入占位")
    games = [{
        "game_key": "baijing",
        "game_name": "白荆回廊",
        "uid": "",
        "nickname": "",
        "is_all_success": False,
        "has_failed": False,
        "progress_percent": 0,
        "tasks": [{"task_key": "daily", "task_name": "日常任务",
                   "status": "success", "message": ""}],
        "errors": [],
    }]
    _inject(games)
    baijing = _by_key(games, "baijing")
    check("白荆卡片仍只有一张", len(baijing) == 1, games)
    check("已有白荆卡片不带 not_started",
          bool(baijing) and not baijing[0].get("not_started"), baijing)


def main():
    test_placeholder_marked()
    test_real_record_not_marked()
    test_log_present_not_marked()
    test_baijing_not_duplicated()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
