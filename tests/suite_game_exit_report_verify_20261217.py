"""游戏进程消失时的脚本报告门控回归（2026-12-17，当晚按三层口径重写）。

两次事故，方向相反：

- **上午（假成功）**：蓝色星原卡在「检测到更新内容，游戏即将重启」弹窗，人工
  提权点确定后游戏进程退出。`_monitor_game` 的 game_exited 出口只看进程是否
  消失，加上跑够 MIN_RUN_TIME 就被判成功；而 ok-ap 当天没写任何报告，日常
  根本没跑。
- **傍晚（假失败）**：为堵上午加的 `is_all_success` 门控上线首日把 6 条全打红。
  异环影院约会/异象家具/喷泉签到、暖暖美鸭梨挖掘这类边角任务天天失败，
  10 月以来一直按「边角失败不重试」记 success，用"全部任务成功"当门控等于
  把这条定案推翻。

现在分三层，各管各的：

  层 1 脚本收尾 —— `_game_exit_report_fresh` 只校验「本次报告存在且时间新鲜」，
         **不判 is_all_success**；
  层 2 日常结论 —— 复用 `GameDailyRecord.completion_state()`，不另写一套；
  层 3 明细 —— 有本次报告一律按收工落 success，未完成项只进 message/明细行，
         不再以 failed 写进 daily_progress。

断言：
  1. 三个解析器产出的 report_time 都是完整 ISO（原神只有时分秒 → 拼文件名日期，
     绝区零 → 拼日志日期，暖暖 → 补行内时间戳）
  2. 层 1 门控：只有时分秒 / 空 report_time / 昨天的报告 → 拦；本次报告 →
     放行并交出解析结果；有报告但边角失败 → 仍然放行
  3. 层 3 结算：有报告 + 未完成项 → success=True 且文案「已收工（N 项未完成）」；
     真无报告 → game_exited_unconfirmed 判失败
  4. 层 2：completion_state 口径（异环日常领取/暖暖朝夕心愿），以及批次层
     日志复核不会被边角失败拖成改判
  5. 接线锚点：门控改名、is_all_success 已从门控删除、结算层认 game_exited 收工

跑法：.venv\\Scripts\\python.exe tests\\suite_game_exit_report_verify_20261217.py
"""

import inspect
import logging
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.runtime import automation_controller as ac  # noqa: E402
from game_auto.runtime import task_batch_runner as tbr  # noqa: E402
from game_auto.runtime.controller import monitor as monitor_mod  # noqa: E402
from game_auto.services import bettergi_daily_parser as bp  # noqa: E402
from game_auto.services import whimbox_daily_parser as wp  # noqa: E402
from game_auto.services import zzz_daily_parser as zp  # noqa: E402
from game_auto.services.daily_progress_tracker import (  # noqa: E402
    DailyTaskRecord, GameDailyRecord,
)

FAILURES = []
LOGGER = logging.getLogger("game_exit_report_test")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


class _patch:
    """最小打桩上下文（不依赖 unittest.mock，套件直跑即可）。"""

    def __init__(self, obj, name, value):
        self.obj = obj
        self.name = name
        self.value = value
        self.old = None
        self.had = False

    def __enter__(self):
        self.had = hasattr(self.obj, self.name)
        self.old = getattr(self.obj, self.name, None)
        setattr(self.obj, self.name, self.value)
        return self

    def __exit__(self, *exc):
        if self.had:
            setattr(self.obj, self.name, self.old)
        else:
            try:
                delattr(self.obj, self.name)
            except AttributeError:
                pass
        return False


def _profile(daily_parser="pkg.parser:parse"):
    from types import SimpleNamespace

    return SimpleNamespace(daily_parser=daily_parser)


class _StubController:
    """结算方法只需要这几样：只读标志、日志、报告快照、短时长复核。"""

    def __init__(self, report=None):
        self.logger = LOGGER
        self.stop_current_task = False
        self.watchdog_aborted_task = False
        self._game_exit_report_snapshot = report

    def _module_mode_active(self, config):
        return False

    def _task_abort_requested(self):
        return False

    def _script_daily_completed_since(self, app_name, started_at):
        return False


# 快照读取与门控用生产实现，不在这里复制一份逻辑（否则测的是桩不是代码）
_StubController._take_game_exit_report = ac.AutomationController._take_game_exit_report
_StubController._game_exit_report_fresh = ac.AutomationController._game_exit_report_fresh


# ── 1. 解析器 report_time 必须是完整 ISO ────────────────────────────────


def test_parser_report_time():
    print("[1] 解析器 report_time 补日期（原神/绝区零只有时分秒，暖暖原本恒空）")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        bettergi = root / "better-genshin-impact20261217.log"
        bettergi.write_text(
            "\n".join([
                "[09:11:03.123] [INF] 开始执行一条龙",
                '▶ "领取『每日委托』奖励！"',
                '[09:15:20.456] [INF] 探索派遣完成',
                '"探索派遣" 完成',
                "[10:02:11.001] [INF] 一条龙结束",
            ]),
            encoding="utf-8",
        )
        data = bp._parse_bettergi_log(bettergi)
        check("原神解析出报告", bool(data), data)
        if data:
            rt = str(data.get("report_time") or "")
            check("原神 report_time 是完整 ISO", bool(datetime.fromisoformat(rt)), rt)
            check("原神日期取文件名（2026-12-17）", rt.startswith("2026-12-17"), rt)
            check("原神取最后一条时间戳（10:02:11）", "10:02:11" in rt, rt)

        zzz = root / "log.txt.2026-12-17"
        zzz.write_text(
            "\n".join([
                "[12:00:01.100] [operation.py 1] [INFO]: 指令[ 一条龙 ] 节点 进入游戏序章 返回状态 什么都不做",
                "[12:10:05.200] [operation.py 675] [INFO]: 指令[ 活跃度奖励 ] 执行成功 返回状态 活跃度已满",
                "[12:12:30.300] [operation.py 675] [INFO]: 指令[ 一条龙 ] 执行成功 返回状态 全部结束",
            ]),
            encoding="utf-8",
        )
        zdata = zp.parse_zzz_log(zzz)
        check("绝区零解析出报告", bool(zdata), zdata)
        if zdata:
            zrt = str(zdata.get("report_time") or "")
            check("绝区零 report_time 是完整 ISO", bool(datetime.fromisoformat(zrt)), zrt)
            check("绝区零日期拼的是日志日期", zrt.startswith("2026-12-17"), zrt)

        whimbox = root / "whimbox-2026-12-17.log"
        whimbox.write_text(
            "\n".join([
                "2026-12-17 22:09:11.267 | INFO | "
                "whimbox.task.task_template:log_to_gui:336 - ✅ 朝夕心愿完成度：500/500",
                "2026-12-17 22:20:58.830 | INFO | "
                "whimbox.task.task_template:log_to_gui:336 - ✅ 一条龙结束",
            ]),
            encoding="utf-8",
        )
        wdata = wp.parse_whimbox_log(whimbox)
        check("暖暖解析出报告", bool(wdata), wdata)
        if wdata:
            wrt = str(wdata.get("report_time") or "")
            check("暖暖不再恒空", bool(wrt), wrt)
            check("暖暖 report_time 是完整 ISO", bool(datetime.fromisoformat(wrt)), wrt)
            check("暖暖取最后一条时间戳", "22:20:58" in wrt, wrt)


# ── 2. 层 1 门控：只判「本次报告存在且新鲜」 ──────────────────────────────


def test_gate_freshness_only():
    print("[2] _game_exit_report_fresh：只看本次报告是否存在")
    gate = ac.AutomationController._game_exit_report_fresh
    ctl = _StubController()
    now = time.time()
    fresh = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now))

    def _gate(data, started_at=None):
        prof = _profile()
        prof.latest_daily_log = lambda: data
        return gate(ctl, "GenshinImpact", prof, now - 60 if started_at is None else started_at)

    got = _gate({"is_all_success": True, "report_time": fresh, "tasks": []})
    check("本次报告 → 放行并交出解析结果", isinstance(got, dict) and got.get("report_time") == fresh)

    # 边角失败：is_all_success=False 仍然放行（首日把 6 条打红的根因已被移除）
    edge = {
        "is_all_success": False,
        "has_failed": True,
        "report_time": fresh,
        "tasks": [{"task_name": "影院约会", "status": "failed"}],
    }
    got = _gate(edge)
    check("有报告但边角失败 → 仍然放行（不判 is_all_success）", isinstance(got, dict))

    check("只有时分秒（老格式）→ 拦截", _gate({"is_all_success": True, "report_time": "09:11:03"}) is None)
    check("空 report_time → 拦截", _gate({"is_all_success": True, "report_time": ""}) is None)
    check("无报告（今天没跑）→ 拦截", _gate(None) is None)

    old = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - 86400))
    check("昨天的旧报告 → 拦截", _gate({"is_all_success": True, "report_time": old}) is None)

    prof_no_parser = _profile("")
    check(
        "无 daily_parser 的游戏不走门控（调用方自行跳过）",
        gate(ctl, "baijing", prof_no_parser, now - 60) is None,
    )


def test_short_duration_rule_keeps_all_success():
    print("[2b] 短时长豁免仍认 is_all_success（与层 1 是两件事）")
    from types import SimpleNamespace

    import game_auto.games as games

    ctl = _StubController()
    now = time.time()
    fresh = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now))

    def _run(data):
        prof = SimpleNamespace(daily_parser="pkg.parser:parse", latest_daily_log=lambda: data)
        with _patch(games, "get_profile", lambda key: prof):
            return ac.AutomationController._script_daily_completed_since(ctl, "NTE", now - 60)

    check("本次报告全成功 → 短时长可豁免",
          _run({"is_all_success": True, "report_time": fresh, "tasks": []}) is True)
    check("本次报告有边角失败 → 不豁免（短时长不认「跑过了」）",
          _run({"is_all_success": False, "report_time": fresh, "tasks": []}) is False)
    check("今天的旧报告借不过来",
          _run({"is_all_success": True,
                "report_time": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - 86400)),
                "tasks": []}) is False)


def test_periodic_direct_bypasses_daily_report_gate():
    print("[2c] 调度层专用单任务（ok-ef -t <Task> -e）不走日常报告门控，也不吃最短时长")
    gate = monitor_mod.daily_report_gate_applies
    prof = _profile()
    check("普通日常脚本仍走日常报告门控", gate(prof, {"name": "DailyDefault"}) is True)
    check("无 daily_parser 的脚本不走门控", gate(_profile(""), {}) is False)
    check("调度层专用单任务（_periodic_direct）不走门控（有 daily_parser 也不走）",
          gate(prof, {"_periodic_direct": True}) is False)
    check("profile 为 None 且非单任务 → 不走门控", gate(None, {}) is False)

    # _select_launch_config 只对 periodic_launch_options 选中的方案打标
    synthetic = {
        "launcher_options": [{"name": "DailyDefault", "type": "script", "launcher": "X:/fake/ok-ef.exe",
                              "launcher_params": ["-t", "1", "-e"], "script_process_name": "ok-ef.exe"}],
        "periodic_launch_options": [{"name": "WarEchoDirect", "type": "script", "launcher": "X:/fake/ok-ef.exe",
                                     "launcher_params": ["-t", "WarEchoBothTask", "-e"]}],
    }
    lc_daily, _, _ = ac.AutomationController._select_launch_config(synthetic, None)
    lc_direct, _, _ = ac.AutomationController._select_launch_config(synthetic, "WarEchoDirect")
    check("日常方案不打 _periodic_direct", not lc_daily.get("_periodic_direct"))
    check("调度层方案打 _periodic_direct", lc_direct.get("_periodic_direct") is True)
    lc_plain, _, _ = ac.AutomationController._select_launch_config({"type": "normal"}, None)
    check("无 launcher_options 的旧配置原样返回不带标记", "_periodic_direct" not in lc_plain)

    # 结算：单任务短时长（112s < MIN_RUN_TIME）脚本自己关游戏收工 → 交给结果标记复核，不按过短判死
    settle = ac.AutomationController._settle_task_result
    ok, status, duration = settle(
        _StubController(), "ArknightsEndfield", {}, "明日方舟：终末地", "战争回响三档",
        True, 112, "game_exited", periodic_direct=True)
    check("单任务短时长已收工 → 不判过短（成功交复核层）", ok is True, (ok, status))
    check("单任务文案写清结果由脚本标记复核", "单任务" in status and "结果标记复核" in status, status)
    check("单任务文案不写成纯成功", status != "成功", status)
    ok2, status2, _ = settle(
        _StubController(), "ArknightsEndfield", {}, "明日方舟：终末地", "日常（ok-ef 一条龙）",
        True, 112, "game_exited")
    check("普通脚本短时长未确认仍判过短（原口径不变）", ok2 is False and "过短" in status2, (ok2, status2))
    ok3, _, _ = settle(
        _StubController(), "ArknightsEndfield", {}, "明日方舟：终末地", "物资调度全买",
        False, 30, "timeout", periodic_direct=True)
    check("单任务超时（monitor_result=False）仍判失败", ok3 is False, ok3)
    check("monitor 用统一门控函数",
          "daily_report_gate_applies" in inspect.getsource(ac.AutomationController._monitor_game))


# ── 3. 层 3 结算：有报告即收工，未完成项只进文案 ──────────────────────────


def test_settle_report_path():
    print("[3] _settle_task_result：有报告 = 正常收工，不再以 failed 落库")
    settle = ac.AutomationController._settle_task_result

    report = {
        "is_all_success": False,
        "has_failed": True,
        "report_time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "tasks": [
            {"task_name": "日常领取", "status": "success"},
            {"task_name": "影院约会", "status": "failed"},
            {"task_name": "异象家具", "status": "failed"},
            {"task_name": "喷泉签到", "status": "failed"},
            {"task_name": "羁遇赠礼", "status": "pending"},
            {"task_name": "美鸭梨挖掘", "status": "skipped"},
        ],
    }
    ctl = _StubController(report)
    ok, status, duration = settle(
        ctl, "NTE", {}, "异环", "ok-nte", True, 2400, "game_exited")
    check("有本次报告 → 判收工（success=True，不触发重试）", ok is True, ok)
    check("文案带未完成项数", "已收工（4 项未完成" in status, status)
    check("文案带失败项名", "影院约会" in status, status)
    check("skipped 不算未完成项", "美鸭梨挖掘" not in status, status)
    check("不再出现旧合成文案", "未确认" not in status and "日常完成" not in status, status)
    check("时长如实保留", duration == 2400, duration)

    # 报告全部干净 → 就是「成功」，不额外加戏
    clean = _StubController({"is_all_success": True, "report_time": "x", "tasks": [
        {"task_name": "日常领取", "status": "success"}]})
    ok, status, _ = settle(clean, "NTE", {}, "异环", "ok-nte", True, 2400, "game_exited")
    check("报告全干净 → 成功", ok is True and status == "成功", (ok, status))

    # 真无报告（人肉关游戏 / 卡更新弹窗）仍然是失败，进统一重试
    empty = _StubController(None)
    ok, status, _ = settle(empty, "AzurPromilia", {}, "蓝色星原", "默认脚本",
                           False, 2874, "game_exited_unconfirmed")
    check("game_exited_unconfirmed → 判失败", ok is False, ok)
    check("状态文案写清原因", "未确认" in status, status)
    check("不误报超时", "超时" not in status, status)

    # 快照只能用一次：读完即清，重试轮不会借上一轮的明细
    again = _StubController(dict(report))
    settle(again, "NTE", {}, "异环", "ok-nte", True, 600, "game_exited")
    check("快照读后即清（重试轮不借用）",
          getattr(again, "_game_exit_report_snapshot", "missing") is None)


# ── 4. 层 2：completion_state 才是「当天是否完成」的唯一裁决 ──────────────


def test_completion_state_is_layer2():
    print("[4] 层 2：completion_state 口径（不复用、不改写）")
    nte = GameDailyRecord(
        game_key="nte",
        game_name="异环",
        tasks=[
            DailyTaskRecord("日常领取", "日常领取", "script", "success"),
            DailyTaskRecord("活跃度", "活跃度", "community", "success",
                            extra={"current": 100, "total": 100}),
            DailyTaskRecord("影院约会", "影院约会", "script", "failed"),
        ],
    )
    check("异环：日常领取 success + 活跃度 100/100 → completed（含边角失败）",
          nte.completion_state() == "completed", nte.completion_state())

    nte_low = GameDailyRecord(
        game_key="nte",
        game_name="异环",
        tasks=[
            DailyTaskRecord("日常领取", "日常领取", "script", "success"),
            DailyTaskRecord("活跃度", "活跃度", "community", "success",
                            extra={"current": 50, "total": 100}),
        ],
    )
    check("异环：活跃度 50/100 → 不是 completed（所以不能当门控）",
          nte_low.completion_state() != "completed", nte_low.completion_state())

    nikki = GameDailyRecord(
        game_key="nikki",
        game_name="无限暖暖",
        tasks=[
            DailyTaskRecord("朝夕心愿", "朝夕心愿", "script", "success",
                            extra={"current": 500, "total": 500}),
            DailyTaskRecord("美鸭梨挖掘", "美鸭梨挖掘", "script", "failed"),
            DailyTaskRecord("星海拾光", "星海拾光", "script", "failed"),
        ],
    )
    check("暖暖：朝夕心愿 success → completed（边角失败不拖累）",
          nikki.completion_state() == "completed", nikki.completion_state())

    nikki_bad = GameDailyRecord(
        game_key="nikki",
        game_name="无限暖暖",
        tasks=[DailyTaskRecord("朝夕心愿", "朝夕心愿", "script", "failed")],
    )
    check("暖暖：朝夕心愿 failed → failed", nikki_bad.completion_state() == "failed")


def test_batch_verify_ignores_edges():
    print("[4b] 批次层日志复核：边角失败不改判，关键任务失败才改判")
    from types import SimpleNamespace

    import game_auto.games as games

    logger = LOGGER

    def _run(data):
        prof = SimpleNamespace(
            game_key="nikki",
            daily_parser="pkg.parser:parse",
            verify_scripts=(),
            daily_tool="whimbox",
            augment_verify=lambda d, loader, log: False,
            latest_daily_log=lambda: data,
        )
        with _patch(games, "get_profile", lambda key: prof):
            return tbr._verify_script_log_result("InfinityNikki", "whimbox", "无限暖暖", logger)

    ok_data = {
        "game_key": "nikki",
        "game_name": "无限暖暖",
        "is_all_success": False,
        "has_failed": True,
        "errors": ["美鸭梨挖掘 失败"],
        "tasks": [
            {"task_name": "朝夕心愿", "status": "success",
             "extra": {"current": 500, "total": 500}},
            {"task_name": "美鸭梨挖掘", "status": "failed"},
        ],
    }
    ok_msg = _run(ok_data)
    check("朝夕心愿 success + 边角失败 → 不改判", ok_msg is None, ok_msg)

    bad_data = {
        "game_key": "nikki",
        "game_name": "无限暖暖",
        "is_all_success": False,
        "has_failed": True,
        "errors": ["朝夕心愿 失败"],
        "tasks": [{"task_name": "朝夕心愿", "status": "failed",
                   "extra": {"current": 100, "total": 500}}],
    }
    msg = _run(bad_data)
    check("朝夕心愿 failed → 改判失败", bool(msg), msg)


# ── 5. 接线锚点 ─────────────────────────────────────────────────────────


def test_wiring():
    print("[5] 接线锚点（只查稳定标识符；行为由前面几组断言覆盖）")
    monitor_src = inspect.getsource(ac.AutomationController._monitor_game)
    take_src = inspect.getsource(ac.AutomationController._take_game_exit_report)

    check("门控已改名", not hasattr(ac.AutomationController, "_game_exit_report_confirmed"))
    check("game_exited 出口调用新门控", "_game_exit_report_fresh" in monitor_src)
    check("新 end_reason 已接入", "game_exited_unconfirmed" in monitor_src)
    check("进程消失后给有界宽限等报告落盘（脚本常先关游戏再写汇总）",
          ac.GAME_EXIT_REPORT_GRACE_SEC > 0 and "GAME_EXIT_REPORT_GRACE_SEC" in monitor_src)
    check("解析结果交给结算层复用", "_game_exit_report_snapshot" in monitor_src)
    check("未完成项统计可复用", callable(ac._unfinished_task_names))
    check("快照读取走 getattr 防御（测试桩 __new__ 常见）", "getattr" in take_src)


if __name__ == "__main__":
    test_parser_report_time()
    test_gate_freshness_only()
    test_periodic_direct_bypasses_daily_report_gate()
    test_short_duration_rule_keeps_all_success()
    test_settle_report_path()
    test_completion_state_is_layer2()
    test_batch_verify_ignores_edges()
    test_wiring()
    if FAILURES:
        print(f"\n=== FAIL {len(FAILURES)}: {FAILURES} ===")
        raise SystemExit(1)
    print("\n=== ALL PASS ===")
