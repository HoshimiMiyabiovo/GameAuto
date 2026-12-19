"""每日进度不做占位卡片回归（2026-12-19 口径）。

历史：2026-12-11 曾在异环/白荆没有当日数据时注入「待执行」占位卡，并打
`not_started` 让 UI 显示「未开始」而不是「未完成」（见 changelog 12-11）。

2026-12-19 用户定案推翻该口径：**「不要占位，没有就是没有」**——当天没跑过的
游戏不进每日进度页，也不进汇总条。占位卡会让人误以为「今天有记录」，而且
鸣潮曾因为「有日志但没跑成」被算成失败，占位与真实记录混在一起更难分辨。

现口径：
  1. `_inject_external_log_progress` 只处理「今天真有脚本日志」的游戏，
     `latest_daily_log()` 返回 None 时直接跳过，不生成任何卡片；
  2. 库里/API 已有记录的卡片保持原样，不会被空占位合并出「待执行」假任务；
  3. 白荆这类无外部日志的游戏，当天没写库就不出现（`_ensure_baijing_placeholder`
     已删除，`GameProfile.always_placeholder` / `empty_daily` / `build_empty_daily`
     一并移除）。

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
    return games


def _by_key(games, key):
    return [g for g in games if g.get("game_key") == key]


def test_no_placeholder_without_log():
    print("[1] 今天哪个游戏都没日志：一张卡片都不生成")
    games = _inject([])
    check("games 保持为空", games == [], games)
    check("没有异环占位卡", not _by_key(games, "nte"), games)
    check("没有白荆卡片", not _by_key(games, "baijing"), games)
    check("没有任何卡片带 not_started",
          not any(g.get("not_started") for g in games), games)


def test_real_log_still_injected():
    print("[2] 当天有脚本日志：照常注入真实进度")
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
    check("卡片就是日志内容（有「日常领取」）",
          bool(nte) and any(t.get("task_name") == "日常领取" for t in nte[0].get("tasks") or []),
          nte)


def test_existing_record_untouched():
    print("[3] 已有记录但当天没日志：原数据保持，不合并空占位")
    games = [{
        "game_key": "nte",
        "game_name": "异环",
        "uid": "",
        "nickname": "",
        "is_all_success": False,
        "has_failed": False,
        "progress_percent": 0,
        "tasks": [{"task_key": "签到", "task_name": "签到",
                   "status": "success", "message": ""}],
        "errors": [],
    }]
    before = [dict(g) for g in games]
    _inject(games)
    nte = _by_key(games, "nte")
    check("卡片只有一张", len(nte) == 1, games)
    check("任务清单没被塞进「游戏内每日」假任务",
          bool(nte) and [t.get("task_name") for t in nte[0]["tasks"]] == ["签到"], nte)
    check("原有数据完全没动", games == before, games)


def test_baijing_only_from_real_records():
    print("[4] 白荆：只有真实写库的卡片，不会被补出来")
    games = _inject([])
    check("无记录 → 不出现白荆卡片", not _by_key(games, "baijing"), games)

    real = {
        "game_key": "baijing",
        "game_name": "白荆回廊",
        "uid": "",
        "nickname": "",
        "is_all_success": True,
        "has_failed": False,
        "progress_percent": 100,
        "tasks": [{"task_key": "daily", "task_name": "日常任务",
                   "status": "success", "message": ""}],
        "errors": [],
    }
    games = [real]
    _inject(games)
    baijing = _by_key(games, "baijing")
    check("有真实记录时卡片仍在", len(baijing) == 1, games)
    check("真实记录原样保留", baijing and baijing[0] == real, baijing)


def main():
    test_no_placeholder_without_log()
    test_real_log_still_injected()
    test_existing_record_untouched()
    test_baijing_only_from_real_records()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
