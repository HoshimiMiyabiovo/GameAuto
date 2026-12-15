"""原神「重跑只领委托/派遣，领完直接收工」回归（2026-12-18）。

用户口径（定案原文）：「以后如果原神第一遍失败，重跑领完委托/派遣不管失败与否
直接杀。狗粮一天不能捡两次，第二遍纯白跑。」

机制：当天原神已经跑过一遍时（统一重试 / GUI「只重跑未完成」/ 定时补跑 / 手动
再点一次），给 BetterGI 日志监控打开 `retry_short_circuit`——委托奖励与探索派遣
两项都有结论（完成行，或 BetterGI 那句「未完成或者已领取 / 未探索完成或已领取」
跳过行）就立刻杀进程收工，不再等一条龙把狗粮跑完。**刻意不在这里判成败**：
两项都拿到 → 事后 `_apply_bettergi_verdict` 改判成功；有跳过项 → 如实判失败，
但也不会再为它跑第三遍。

断言：
  1. claims_settled 四态（只有单项有结论时为 False）
  2. poll_retry_claims_done 门控：默认关闭 / 打开但未齐 / 齐了返回文案 /
     **启动回放的历史行不算数**（否则重试刚开跑就被秒杀）
  3. 文案含两项状态与「狗粮」说明
  3b. live 行接线（回放不带 live、watch 循环带 live=True、四个标记只在 live 下置位）
  4. 监控层接线（_monitor_game 轮询 + end_reason + 先杀进程再返回）
  5. _settle_task_result 的 end_reason 文案映射
  6. _is_genshin_second_pass 判定（retry_pass / 今日已跑 / 首次 / 其它游戏）
  7. _has_script_run_today（script_ 行 / 只有 sign_ 行 / 无该游戏 / 异常）
  8. 批次层透传锚点（_run_monitored_stage 设标志 / _execute_task_stage 透传 /
     _run_single_task 计算并写报告 / 统一重试带 retry_pass=True）
  9. 行为级：_run_monitored_stage 真把 retry_short_circuit 设到 monitor 上

跑法：.venv\\Scripts\\python.exe tests\\suite_genshin_retry_short_20261218.py
"""

import logging
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from game_auto.runtime import automation_controller as ac  # noqa: E402
from game_auto.runtime import bettergi_log_monitor as bm  # noqa: E402
from game_auto.runtime import task_batch_runner as tbr  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("gi_retry_short_test")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


def _fresh_monitor():
    return bm.BetterGILogMonitor(LOGGER, log_dir=r"NUL:\nonexistent", file_pattern="x*.log")


def _monitor_with_lines(lines, retry_short_circuit=False, live=False):
    """live=False 模拟"启动回放历史日志"，live=True 模拟"watch 循环读到新行"。"""
    m = _fresh_monitor()
    for line in lines:
        m._process_line(line, live=live)
    m.retry_short_circuit = retry_short_circuit
    return m


COMMISSION_DONE = '▶ "领取『每日委托』奖励！"'
COMMISSION_SKIP = '▶ "领取『每日委托』奖励" 未完成或者已领取'
EXPEDITION_DONE = '"探索派遣" 完成'
EXPEDITION_SKIP = '▶ "探索派遣" 未探索完成或已领取'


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
        return self.value

    def __exit__(self, *exc):
        if self.had:
            setattr(self.obj, self.name, self.old)
        else:
            try:
                delattr(self.obj, self.name)
            except AttributeError:
                pass
        return False


def test_claims_settled():
    print("[1] claims_settled 四态")
    m = _fresh_monitor()
    check("初始未齐", m.claims_settled is False)

    m = _monitor_with_lines([COMMISSION_DONE])
    check("只有委托完成 → 未齐", m.claims_settled is False)

    m = _monitor_with_lines([COMMISSION_DONE, EXPEDITION_SKIP])
    check("委托完成 + 派遣跳过 → 齐", m.claims_settled is True)

    m = _monitor_with_lines([COMMISSION_SKIP, EXPEDITION_DONE])
    check("委托跳过 + 派遣完成 → 齐", m.claims_settled is True)

    m = _monitor_with_lines([COMMISSION_SKIP, EXPEDITION_SKIP])
    check("两项都跳过（今天没得领）→ 齐", m.claims_settled is True)

    m = _monitor_with_lines([EXPEDITION_DONE])
    check("只有派遣 → 未齐", m.claims_settled is False)


def test_poll_retry_claims_done_gate():
    print("[2] poll_retry_claims_done 门控与文案")
    lines = [COMMISSION_DONE, EXPEDITION_DONE]

    m = _monitor_with_lines(lines, live=True)
    check("默认关闭时不触发（首轮跑不等委托/派遣）", m.poll_retry_claims_done() is None)

    m = _monitor_with_lines([COMMISSION_DONE], retry_short_circuit=True, live=True)
    check("打开但只有一项有结论 → 不触发", m.poll_retry_claims_done() is None)

    # 关键防线：启动回放的历史日志（live=False）不能算"这一遍领到了"，
    # 否则重试刚开跑就被秒杀、一个动作都没做。
    m = _monitor_with_lines(lines, retry_short_circuit=True, live=False)
    check("历史回放的已领到不算数（不在开跑瞬间秒杀）", m.poll_retry_claims_done() is None)
    check("但日级标记照样记（摘要/判定要用）", m.claims_settled is True)
    check("本次运行标记为空", m.run_claims_settled is False)

    m = _monitor_with_lines(lines, retry_short_circuit=True, live=True)
    reason = m.poll_retry_claims_done()
    check("两项齐全 → 触发", reason is not None, reason)
    check("本次运行标记已置位", m.run_claims_settled is True)
    check("文案含委托与派遣", "委托奖励" in reason and "探索派遣" in reason, reason)
    check("文案写明原因（狗粮只能捡一次）", "狗粮" in reason and "第二遍" in reason, reason)

    m = _monitor_with_lines([COMMISSION_DONE, EXPEDITION_SKIP], retry_short_circuit=True, live=True)
    reason = m.poll_retry_claims_done()
    check("派遣被跳过也算有结论 → 触发", reason is not None, reason)
    check("跳过项如实写进文案", "探索派遣今天无可领" in reason, reason)
    check("跳过不影响两项判定独立", "委托奖励已领到" in reason, reason)

    # 混合场景：历史里有委托完成行，本次只来了派遣行 → 本次两项都算有结论
    m = _fresh_monitor()
    m._process_line(COMMISSION_DONE, live=False)
    m._process_line(EXPEDITION_DONE, live=True)
    m.retry_short_circuit = True
    check("本次只有派遣行 → 仍未齐（委托这一遍没走）", m.poll_retry_claims_done() is None)
    m._process_line(COMMISSION_SKIP, live=True)
    check("本遍两条 live 行齐了 → 触发", m.poll_retry_claims_done() is not None)


def test_controller_wiring():
    print("[3] 监控层接线（_monitor_game）")
    import inspect

    src = inspect.getsource(ac.AutomationController._monitor_game)
    check("轮询 poll_retry_claims_done", "poll_retry_claims_done" in src)
    check("新 end_reason 在源码里", '"genshin_retry_claims_done"' in src)
    check("不落失败取证（按计划收工，不是事故现场）",
          "capture_monitor_evidence" not in src.split("poll_retry_claims_done")[1].split("current_game")[0])

    frag = src[src.find("原神重跑缩短"):]
    check("先杀进程后返回", 0 < frag.find("_kill_related_processes") < frag.find("genshin_retry_claims_done"))
    check("杀游戏也杀脚本", "include_script=True" in frag[:frag.find("genshin_retry_claims_done")])
    check("返回 monitor_result=True（成败交给事后判定）",
          "return True, duration, \"genshin_retry_claims_done\"" in frag)

    settle = inspect.getsource(ac.AutomationController._settle_task_result)
    check("状态文案映射新 end_reason", 'end_reason == "genshin_retry_claims_done"' in settle)
    check("文案说明只领委托/派遣", "只领委托/派遣" in settle)
    check("文案说明狗粮只能捡一次", "狗粮每天只能捡一次" in settle)


def test_live_line_wiring():
    print("[3b] live 行接线（回放历史不算本次运行）")
    import inspect

    init_src = inspect.getsource(bm.BetterGILogMonitor._initialize_from_existing_logs)
    watch_src = inspect.getsource(bm.BetterGILogMonitor._watch_once)
    parse_src = inspect.getsource(bm.BetterGILogMonitor._parse_file_from_offset)
    line_src = inspect.getsource(bm.BetterGILogMonitor._process_line)
    check("启动回放不带 live", "live=True" not in init_src)
    check("watch 循环带 live=True", "live=True" in watch_src)
    check("解析层把 live 透传给 _process_line", "live=live" in parse_src)
    check("_process_line 有 live 形参", "live: bool = False" in line_src)
    check("四个标记分支都在 live 下置位", line_src.count("self.run_commission_settled = True") == 2
          and line_src.count("self.run_expedition_settled = True") == 2)


def test_settle_status_text():
    print("[4] _settle_task_result 归约出的状态文案")
    ctl = ac.AutomationController.__new__(ac.AutomationController)
    ctl.logger = LOGGER
    ctl.stop_current_task = False
    ctl.watchdog_aborted_task = False
    with _patch(ac.AutomationController, "_module_mode_active", lambda self, config: False), \
            _patch(ac.AutomationController, "_script_daily_completed_since", lambda self, app, since: False):
        ok, status, duration = ctl._settle_task_result(
            "GenshinImpact", {}, "原神", "BetterGI", True, 90, "genshin_retry_claims_done")
    check("状态文案是重跑收工", "只领委托/派遣" in status, status)
    check("时长原样返回", duration == 90, duration)
    check("不谎报成功（成败由 _apply_bettergi_verdict 定）", ok is False, ok)


def test_second_pass_predicate():
    print("[5] _is_genshin_second_pass 判定")
    with _patch(tbr, "_has_script_run_today", lambda app_key: False):
        check("首次跑 → 不缩短", tbr._is_genshin_second_pass("GenshinImpact", False) is False)
        check("统一重试 retry_pass=True → 缩短", tbr._is_genshin_second_pass("GenshinImpact", True) is True)

    with _patch(tbr, "_has_script_run_today", lambda app_key: True):
        check("今日已跑过（GUI/定时补跑第二次）→ 缩短",
              tbr._is_genshin_second_pass("GenshinImpact", False) is True)

    with _patch(tbr, "_has_script_run_today", lambda app_key: True):
        check("其它游戏不受影响（崩铁）", tbr._is_genshin_second_pass("HonkaiStarRail", True) is False)
        check("其它游戏不受影响（绝区零）", tbr._is_genshin_second_pass("ZenlessZoneZero", False) is False)


def test_has_script_run_today():
    print("[6] _has_script_run_today 读当日进度表")
    def _fake_tracker(tasks):
        return SimpleNamespace(load_today=lambda: SimpleNamespace(
            games=[SimpleNamespace(game_key="genshin", tasks=tasks)]))

    with _patch(tbr, "resolve_game_key", lambda app_key: "genshin"), \
            _patch(tbr, "get_tracker", lambda path: _fake_tracker(
                [SimpleNamespace(task_key="script_BetterGI")])):
        check("有 script_ 行 → 跑过", tbr._has_script_run_today("GenshinImpact") is True)

    with _patch(tbr, "resolve_game_key", lambda app_key: "genshin"), \
            _patch(tbr, "get_tracker", lambda path: _fake_tracker(
                [SimpleNamespace(task_key="sign_mihoyo"), SimpleNamespace(task_key="便笺")])):
        check("只有签到/API 行 → 没跑过", tbr._has_script_run_today("GenshinImpact") is False)

    with _patch(tbr, "resolve_game_key", lambda app_key: "genshin"), \
            _patch(tbr, "get_tracker", lambda path: SimpleNamespace(
                load_today=lambda: SimpleNamespace(games=[]))):
        check("今天没有该游戏记录 → 没跑过", tbr._has_script_run_today("GenshinImpact") is False)

    def _boom(path):
        raise RuntimeError("db locked")

    with _patch(tbr, "resolve_game_key", lambda app_key: "genshin"), \
            _patch(tbr, "get_tracker", _boom):
        check("读库异常 → 按没跑过处理（保持旧行为）", tbr._has_script_run_today("GenshinImpact") is False)

    with _patch(tbr, "resolve_game_key", lambda app_key: ""), \
            _patch(tbr, "get_tracker", lambda path: _fake_tracker(
                [SimpleNamespace(task_key="script_BetterGI")])):
        check("解析不出游戏 key → 没跑过", tbr._has_script_run_today("Unknown") is False)


def test_batch_wiring():
    print("[7] 批次层透传锚点")
    import inspect

    monitored = inspect.getsource(tbr._run_monitored_stage)
    check("_run_monitored_stage 接受 retry_short_circuit", "retry_short_circuit: bool = False" in monitored)
    check("_run_monitored_stage 设置 monitor 标志", "bettergi_monitor.retry_short_circuit = True" in monitored)

    stage = inspect.getsource(tbr._execute_task_stage)
    check("_execute_task_stage 传给监控阶段",
          "retry_short_circuit=retry_short_circuit" in stage)

    single = inspect.getsource(tbr._run_single_task)
    check("_run_single_task 接受 retry_pass", "retry_pass: bool = False" in single)
    check("_run_single_task 调判定", "_is_genshin_second_pass(app_key, retry_pass)" in single)
    check("_run_single_task 把标志传给执行阶段", "retry_short_circuit=_second_pass" in single)
    check("报告行写明缩短口径", "重跑缩短" in single)

    batch = inspect.getsource(tbr.run_task_batch)
    check("统一重试带 retry_pass=True", "retry_pass=True" in batch)


def test_behaviour_monitor_flag():
    print("[8] 行为级：_run_monitored_stage 真的打开缩短模式")
    monitor = _fresh_monitor()
    calls = {}

    def _fake_factory(config, logger):
        calls["factory"] = True
        return monitor

    def _execute_task(app_name, script_choice=None):
        calls["execute"] = (app_name, script_choice)
        return True, "成功", 60

    ctl = SimpleNamespace(
        logger=LOGGER,
        active_bettergi_monitor=None,
        execute_task=_execute_task,
    )
    with _patch(tbr, "start_bettergi_log_monitor", _fake_factory):
        execution = tbr._run_monitored_stage(
            ctl, "GenshinImpact", {}, None, retry_short_circuit=True)
    check("工厂被调用", calls.get("factory") is True)
    check("retry_short_circuit 已设到 monitor", monitor.retry_short_circuit is True)
    check("execute_task 被调用", calls.get("execute") == ("GenshinImpact", None), calls.get("execute"))
    check("摘要在 stop 之后可取", execution.bettergi_summary is not None)
    check("挂载已清理", ctl.active_bettergi_monitor is None)

    monitor2 = _fresh_monitor()
    ctl2 = SimpleNamespace(logger=LOGGER, active_bettergi_monitor=None, execute_task=_execute_task)
    with _patch(tbr, "start_bettergi_log_monitor", lambda config, logger: monitor2):
        tbr._run_monitored_stage(ctl2, "GenshinImpact", {}, None)
    check("首轮跑不开缩短模式", monitor2.retry_short_circuit is False)


def main():
    test_claims_settled()
    test_poll_retry_claims_done_gate()
    test_controller_wiring()
    test_live_line_wiring()
    test_settle_status_text()
    test_second_pass_predicate()
    test_has_script_run_today()
    test_batch_wiring()
    test_behaviour_monitor_flag()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
