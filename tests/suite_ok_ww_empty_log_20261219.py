"""ok-ww「凌晨的 run 不归第二天」+「没跑就不出卡片」回归（2026-12-19）。

事故现场（本机 auto_runner.log + okww 日志实锤）：
  * 12-19 00:07:32 内置 ok-ww 被启动，00:12:23 起真跑了一条龙
    （`DailyTask:打开每日任务` → `TacetTask` 刷残象，体力 240→0），
    00:16:01 用户关掉 ok-ww（`TaskExecutor:sleep Exit event set`），
    因此没有 `Successfully Executed Task` 收尾标志；
  * `ok-script.log` 是滚动文件，首行日期是 12-19，`find_today_ok_ww_log`
    于是把整份文件当「今天的日志」，00:12 那次 12-18 游戏日的 run 被算进
    12-19 的记录 → 08:53 打开「每日进度」，鸣潮卡片红底
    「有失败 · 未检测到任务完成标志」，而用户当天确实什么都没干。

定案口径（游戏日以 4:00 分界，与 tracker 的 today_key(4) 一致）：
  1. 文件日期 == 今天时先按 4:00 切窗口，只看今天 4:00 之后的行；
  2. 窗口里没有任何 `DailyTask:` 行（只有启动/OCR 初始化行，或者整份文件
     都是凌晨残留）→ 今日未跑，解析返回 None；
  3. 窗口内有 `open_daily` 却没收尾 → 真中断，仍判失败（口径不放宽）；
  4. 文件日期不是今天（历史归档、回放）→ 不切窗口，口径不变。

配套口径（同日用户定案「不要占位，没有就是没有」）：解析出「今日未跑」后
**不生成任何卡片**——既不是失败红卡，也不是以前那种「待执行」占位卡。

跑法：.venv\\Scripts\\python.exe tests\\suite_ok_ww_empty_log_20261219.py
"""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.games.base as game_profile  # noqa: E402
import game_auto.services.ok_ww_daily_parser as ok_ww_parser  # noqa: E402
import game_auto.ui.bridge_backends.daily_progress as dp  # noqa: E402

FAILURES = []
FAKE_TODAY = "2026-12-19"


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


# 今天凌晨那次 run：4:00 之前、没有收尾标志（真实事故的形状，pid 是编造的）
DAWN_RUN = """\
2026-12-19 00:12:23,182 INFO TaskExecutor DailyTask:info_set current task wait main esc=True
2026-12-19 00:12:46,198 INFO TaskExecutor DailyTask:打开每日任务
2026-12-19 00:12:57,796 INFO TaskExecutor DailyTask:info_set current daily progress 0
2026-12-19 00:13:10,710 INFO TaskExecutor TacetTask:info_set current_stamina 240
2026-12-19 00:15:56,848 INFO TaskExecutor BaseWWTask:current stamina: 0 must_use completed
2026-12-19 00:16:01,320 INFO MainThread ok:quit app
"""

# 只把 ok-ww 界面打开过：init 行里任务清单写作 ['src.task.DailyTask', 'DailyTask']，
# 不带冒号——这正是「拿带冒号的 DailyTask: 当运行痕迹」不会误命中配置行的原因。
GUI_ONLY = (
    "2026-12-19 09:00:00,000 INFO MainThread ok:ok-script init v3.8.26, ['main.py'], pid=9999 "
    "config: {'onetime_tasks': [['src.task.DailyTask', 'DailyTask'], "
    "['src.task.FarmEchoTask', 'FarmEchoTask']]}\n"
    "2026-12-19 09:00:02,350 INFO DefaultOCRInit TaskExecutor:init onnxocr {'use_openvino': True}\n"
    "2026-12-19 09:00:03,468 INFO MainThread ok:do_init, end\n"
)

DAYTIME_RUN_OK = """\
2026-12-19 10:00:00,000 INFO TaskExecutor DailyTask:open_daily
2026-12-19 10:05:00,000 INFO TaskExecutor DailyTask:Task completed
2026-12-19 10:09:00,000 INFO TaskExecutor TaskExecutor:Successfully Executed Task, Exiting Game and App!
"""

DAYTIME_RUN_BROKEN = """\
2026-12-19 10:00:00,000 INFO TaskExecutor DailyTask:open_daily
2026-12-19 10:00:30,000 ERROR TaskExecutor DailyTask:open_daily boom
"""


def _parse(text):
    """按「今天 = FAKE_TODAY」解析一段日志。"""
    with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8") as fh:
        fh.write(text)
        path = fh.name
    try:
        with patch.object(ok_ww_parser, "_today_key", return_value=FAKE_TODAY):
            return ok_ww_parser.parse_ok_ww_log(path)
    finally:
        Path(path).unlink(missing_ok=True)


def test_dawn_run_not_counted_today():
    print("[1] 凌晨那次未收尾的 run 不算今天的失败（事故现场形状）")
    data = _parse(DAWN_RUN)
    check("整份文件都在今天 4:00 之前 → 今日未跑（None）", data is None, data)

    data = _parse(DAWN_RUN + GUI_ONLY)
    check("凌晨 run + 白天只开界面 → 今日未跑（None）", data is None, data)
    check("不会带出「未检测到任务完成标志」",
          data is None or not any("未检测到任务完成标志" in e for e in data.get("errors") or []),
          data and data.get("errors"))


def test_window_keeps_today_run():
    print("[2] 窗口只认今天 4:00 之后的 run")
    data = _parse(DAWN_RUN + DAYTIME_RUN_OK)
    check("凌晨 run + 白天跑完 → 判成功", data is not None and data["is_all_success"] is True,
          data and data["is_all_success"])
    check("成功里没有 errors 残留", data is not None and data["errors"] == [],
          data and data["errors"])
    check("凌晨 run 的残象任务没混进今天",
          data is not None and all("tacet" not in str(t.get("task_key", "")).lower()
                                   for t in data["tasks"]),
          data and [t.get("task_key") for t in data["tasks"]])


def test_daytime_interruption_still_fails():
    print("[3] 4:00 之后真中断 → 仍然判失败（口径不放宽）")
    data = _parse(DAYTIME_RUN_BROKEN)
    check("中断 → is_all_success=False", data is not None and data["is_all_success"] is False,
          data and data["is_all_success"])
    check("中断 → errors 写明未检测到完成标志",
          data is not None and any("未检测到任务完成标志" in e for e in data["errors"]),
          data and data["errors"])


def test_history_files_not_windowed():
    print("[4] 历史归档（文件日期不是今天）不切窗口，口径照旧")
    history = """\
2026-11-02 00:30:00,000 INFO TaskExecutor DailyTask:open_daily
2026-11-02 00:31:00,000 ERROR TaskExecutor DailyTask:open_daily boom
"""
    data = _parse(history)
    check("历史日志的凌晨 run 仍按原口径判失败",
          data is not None and data["is_all_success"] is False, data)


def test_gui_only_log():
    print("[5] 只开过界面（窗口内没有 DailyTask 行）→ 今日未跑")
    data = _parse(GUI_ONLY)
    check("只有启动/OCR 行 → None", data is None, data)


def test_legacy_log_without_open_daily():
    print("[6] 有子任务行但没有 open_daily 的老形态日志 → 仍按窗口内整段解析")
    data = _parse("""\
2026-12-19 09:00:00,000 INFO TaskExecutor DailyTask:info_set current task claim mail
2026-12-19 09:01:00,000 INFO TaskExecutor DailyTask:claim mail already completed
""")
    check("老形态 → 不被当成「没跑」", data is not None, data)
    check("老形态 → 子任务解析出来",
          data is not None and any(t["task_key"] == "claim mail" for t in data["tasks"]),
          data and data["tasks"])


def _inject_all_none(games):
    """所有解析器都返回 None（今天谁都没跑），跑一遍真实注入链路。

    注意：不能只 patch 几个解析模块——``iter_profiles()`` 里还有蓝原（ok-ap）
    等档，逐个列举迟早漏一个（2026-12-19 本机就有当天蓝原报告，漏 patch 后
    真实卡片被注入，套件在「有数据的机器」上假红）。这里直接打桩
    ``GameProfile.latest_daily_log``，语义就是「所有工具今天都没日志」。
    """
    class FakeBridge:
        def _real_completion_percent(self, game_key, tasks):
            return None, None

    with patch.object(game_profile.GameProfile, "latest_daily_log", return_value=None):
        dp._inject_external_log_progress(FakeBridge(), games)
    return games



def test_no_card_when_not_started():
    print("[7] 今天没跑 → 不生成任何卡片（不是失败，也不是占位）")
    games = _inject_all_none([])
    check("games 保持为空", games == [], games)
    check("没有鸣潮卡片", not [g for g in games if g.get("game_key") == "wuwa"], games)


def test_existing_api_record_untouched():
    print("[8] 已有库街区记录但没跑脚本 → 原数据保持不变")
    games = [{
        "game_key": "wuwa",
        "game_name": "鸣潮",
        "uid": "100000001",
        "nickname": "测试角色",
        "is_all_success": False,
        "has_failed": False,
        "progress_percent": 90,
        "tasks": [{"task_key": "今日活跃", "task_name": "今日活跃", "status": "pending",
                   "message": "90/100", "extra": {"current": 90, "total": 100}}],
        "errors": [],
    }]
    before = [dict(g) for g in games]
    _inject_all_none(games)
    check("卡片还是一张", len(games) == 1, games)
    check("数据没被空占位合并", games == before, games)


def main():
    test_dawn_run_not_counted_today()
    test_window_keeps_today_run()
    test_daytime_interruption_still_fails()
    test_history_files_not_windowed()
    test_gui_only_log()
    test_legacy_log_without_open_daily()
    test_no_card_when_not_started()
    test_existing_api_record_untouched()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
