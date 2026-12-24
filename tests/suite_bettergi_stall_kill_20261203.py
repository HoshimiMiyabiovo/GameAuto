"""BetterGI 卡主界面停滞检测与提前强杀回归（2026-12-03）。

事故：2026-12-03 #629，BetterGI 打出「当前不在游戏主界面，等待进入主界面后
执行任务」后 89 分钟零日志空转，一条龙 5 个任务一个没跑，直到 90 分钟监控
超时才被杀。定案：该形态几乎不可能自动恢复，检测到就提前强杀脚本和
游戏重试（失败进统一重试，无需新增重试代码）。

判定口径：特征行置位 + 日志停滞超 stall_threshold_sec（默认 300s）才判死。
单看特征行会误杀正常等待（正常流程等 30 秒后自动回主界面开跑）；
单看日志无增长会踩"脚本不一定持续输出"的历史坑（ok-ww stall_without_update
已被移除的教训）。误杀安全网：真跑完时 _apply_bettergi_verdict 的一票否决
会改判成功。

断言：
  1. 特征行/进展行的等待标志生命周期
  2. poll_stall 三态（无标志 / 新鲜 / 停滞超阈值）
  3. 任意新行刷新停滞计时基准（含 [ERR] 行）
  4. 阈值下限 60s
  5. genshin profile 配置 stall_threshold_sec=300
  6. 接线锚点：_monitor_game 轮询 + end_reason 映射 + task_batch_runner
     挂载/清理 + 工厂读取配置
  7. 真实事故日志回放（better-genshin-impact20261203.log，本机才有则跑）

跑法：.venv\\Scripts\\python.exe tests\\suite_bettergi_stall_kill_20261203.py
"""

import logging
import os
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"))

from game_auto.runtime import bettergi_log_monitor as bm  # noqa: E402
from game_auto.runtime import task_batch_runner as tbr  # noqa: E402
from game_auto.runtime import automation_controller as ac  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("gi_stall_test")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


def _fresh_monitor(**kwargs):
    return bm.BetterGILogMonitor(
        LOGGER, log_dir=r"NUL:\nonexistent", file_pattern="x*.log", **kwargs
    )


def test_waiting_flag_lifecycle():
    print("[1] 等待标志生命周期（真实行格式回放）")
    m = _fresh_monitor()
    check("初始未置位", m.waiting_main_ui is False)

    # 12-03 事故形态：特征行（正文行，无日志头）
    m._process_line("当前不在游戏主界面，等待进入主界面后执行任务...")
    check("特征行置位", m.waiting_main_ui is True)

    # 12-02 正常形态：30 秒后一条龙开跑 → 解除武装
    m._process_line("一条龙任务执行: 1/5")
    check("一条龙任务执行行清除", m.waiting_main_ui is False)

    m._process_line("当前不在游戏主界面，等待进入主界面后执行任务...")
    m._process_line('→ "任务启动！"')
    check("任务启动行清除", m.waiting_main_ui is False)

    # 头行（含 [INF]）与正文行互不影响标志
    m._process_line("[07:42:07.183] [INF] [Primary:S1] TaskControl")
    check("普通日志头不改标志", m.waiting_main_ui is False)


def test_poll_stall_verdict():
    print("[2] poll_stall 三态裁决")
    m = _fresh_monitor(stall_threshold_sec=300.0)
    check("无特征行不触发", m.poll_stall() is None)

    m._process_line("当前不在游戏主界面，等待进入主界面后执行任务...")
    check("特征行+日志新鲜不触发", m.poll_stall() is None)

    # 模拟 89 分钟零日志（12-03 事故形态）：回拨计时基准
    m.last_activity_at -= 5400
    reason = m.poll_stall()
    check("停滞超阈值触发", reason is not None and "5400" in reason, reason)

    # 阈值边界：停滞时间小于阈值不触发
    m2 = _fresh_monitor(stall_threshold_sec=300.0)
    m2._process_line("当前不在游戏主界面，等待进入主界面后执行任务...")
    m2.last_activity_at -= 299
    check("停滞未达阈值不触发", m2.poll_stall() is None)
    m2.last_activity_at -= 2
    check("停滞超过阈值触发", m2.poll_stall() is not None)

    # 进流行解除武装后即使时间流逝也不触发
    m._process_line('→ "任务启动！"')
    check("进流行后不再触发", m.poll_stall() is None)


def test_activity_refresh():
    print("[3] 任意新行刷新停滞基准")
    m = _fresh_monitor(stall_threshold_sec=300.0)
    m.last_activity_at -= 600
    m._process_line("[07:42:06.860] [INF] [Primary:S1] HomePageViewModel")
    import time
    check("普通日志头刷新基准", time.time() - m.last_activity_at < 60)

    m.last_activity_at -= 600
    m._process_line("[07:42:08.000] [ERR] [Primary:S1] SomeClass")
    check("[ERR] 行也刷新基准（进程活着在写日志）", time.time() - m.last_activity_at < 60)


def test_threshold_floor():
    print("[4] 阈值下限 60s")
    m = _fresh_monitor(stall_threshold_sec=0)
    check("0 钳到 60", m.stall_threshold_sec == 60.0, m.stall_threshold_sec)
    m = _fresh_monitor(stall_threshold_sec=30)
    check("30 钳到 60", m.stall_threshold_sec == 60.0, m.stall_threshold_sec)


def test_config_threshold():
    print("[5] genshin profile 配置阈值")
    from game_auto.settings import APPS
    cfg = (APPS.get("GenshinImpact") or {}).get("bettergi_log_monitor") or {}
    check("配置含 stall_threshold_sec", "stall_threshold_sec" in cfg, cfg)
    check("配置值 300", cfg.get("stall_threshold_sec") == 300, cfg.get("stall_threshold_sec"))


def test_wiring():
    print("[6] 接线锚点")
    import inspect

    # 接线锚点例外：巨型入口函数（execute_task_outcome/_monitor_game/_run_single_task）
    # 无法在测试里真调用，允许 inspect.getsource 检查稳定标识符
    monitor_src = inspect.getsource(ac.AutomationController._monitor_game)
    check("_monitor_game 统一轮询 run.poll_monitors", "poll_monitors" in monitor_src)
    check("BetterGIStallMonitor 适配器暴露 poll_stall 与 bettergi_stall",
          "poll_stall" in inspect.getsource(ac.BetterGIStallMonitor)
          and ac.BetterGIStallMonitor.end_reason == "bettergi_stall")

    execute_src = inspect.getsource(ac.AutomationController.execute_task_outcome)
    check("execute_task_outcome 挂载 monitors 到 TaskRun", "run.attach(" in execute_src)
    check("execute_task_outcome finally 关闭 TaskRun", "run.close()" in execute_src)
    # 状态文案映射自 2026-12-12 execute_task 拆分起在 _settle_task_result 里
    settle_src = inspect.getsource(ac.AutomationController._settle_task_result)
    check("结果判定 helper 映射 bettergi_stall 状态", '"bettergi_stall"' in settle_src)
    check("execute_task_outcome 接入结果判定 helper", "_settle_task_result" in execute_src)

    init_src = inspect.getsource(ac.AutomationController.__init__)
    check("__init__ 初始化 _current_run 槽", "_current_run" in init_src)

    # 2026-12-12 起常规脚本分支拆进 _run_monitored_stage；2026-12-24 起改为经
    # monitors 参数把 BetterGIStallMonitor 交给 TaskRun 生命周期统一管理与卸载。
    runner_src = inspect.getsource(tbr._run_single_task)
    mon_stage_src = inspect.getsource(tbr._run_monitored_stage)
    check("单任务入口只做编排（调用 _execute_task_stage）",
          "_execute_task_stage" in runner_src)
    check("批次经 BetterGIStallMonitor 传入", "BetterGIStallMonitor" in mon_stage_src)
    check("批次走 run_task_with_outcome 统一拆除", "run_task_with_outcome" in mon_stage_src)
    check("批次不再直接写 active_bettergi_monitor",
          "active_bettergi_monitor =" not in mon_stage_src)

    factory_src = inspect.getsource(bm.start_bettergi_log_monitor)
    check("工厂读取 stall_threshold_sec", "stall_threshold_sec" in factory_src)


def _replay_log_path(filename):
    """真实日志回放取路径：BETTERGI_LOG_DIR 环境变量 → app_config 登记的本机日志目录 → None。

    仓库里不写死安装位置：本机在哪装 BetterGI 由用户在 app_config 里登记
    （apps.GenshinImpact.bettergi_log_monitor.log_dir），换机只改配置。
    """
    from pathlib import Path

    log_dir = os.environ.get("BETTERGI_LOG_DIR", "")
    if not log_dir:
        try:
            import json

            from game_auto.settings.paths import APP_CONFIG_PATH

            raw = json.loads(APP_CONFIG_PATH.read_text(encoding="utf-8"))
            app = (raw.get("apps") or {}).get("GenshinImpact") or {}
            log_dir = ((app.get("bettergi_log_monitor") or {}).get("log_dir") or "")
            if not log_dir:
                # 没配 monitor 的 log_dir 时，按登记的 BetterGI 安装目录推 <root>/log
                exe = (app.get("_discovery") or {}).get("script_exe_path") or app.get("launcher") or ""
                cand = Path(exe).parent / "log" if exe else None
                if cand is not None and cand.is_dir():
                    log_dir = str(cand)
        except Exception as exc:  # 配置缺失/损坏只影响本段回放，不影响其余断言
            print(f"  （读 app_config 取 BetterGI 日志目录失败：{exc}）")
            log_dir = ""
    if not log_dir:
        return None
    path = Path(log_dir) / filename
    return path if path.is_file() else None


def test_real_incident_log_replay():
    """回放 2026-12-03 真实事故日志：特征行被抓到、停滞可判定、一条龙确实没跑。"""
    print("[7] 真实事故日志回放（better-genshin-impact20261203.log）")
    path = _replay_log_path("better-genshin-impact20261203.log")
    if path is None:
        print("  SKIP 未登记 BetterGI 日志目录（app_config 或 BETTERGI_LOG_DIR）或该日志不存在")
        return
    m = _fresh_monitor()
    m._parse_file_from_offset(path, 0)
    check("特征行被抓到", m.waiting_main_ui is True)
    check("委托/派遣标记全空（一条龙确实没跑）",
          not m.commission_completed and not m.expedition_completed)
    # 事故日志 07:42:57 后 89 分钟零日志：把基准回拨到最后一行时刻的语义下
    # （本回放把 last_activity_at 定格在文件读完的时刻），再回拨 5400s 模拟停滞
    m.last_activity_at -= 5400
    check("停滞判定触发", m.poll_stall() is not None)
    # 19:52 手动启动的二次会话里有「更新脚本成功」等日志但无任务启动行，
    # 等待标志不应被无关行清除
    check("无关行不清除标志", m.waiting_main_ui is True)


def test_monitor_evidence_helper():
    print("[8] 监控强杀取证 helper（行为级）")
    from unittest.mock import patch

    import game_auto.runtime.flow_diagnostics as fd

    ctl = ac.AutomationController.__new__(ac.AutomationController)
    ctl.logger = LOGGER

    with patch.object(fd, "record_failure") as rf:
        ctl._capture_monitor_evidence(
            "GenshinImpact", "原神", "bettergi_stall", 0.0, detail="停滞 400 秒"
        )
        check("record_failure 被调用一次", rf.call_count == 1)
        kwargs = rf.call_args.kwargs
        check("save_image=True（#629 截图=无 的根因修复）", kwargs.get("save_image") is True)
        check("hwnd 未传（全屏截图，不踩窗口 rect 洞）", "hwnd" not in kwargs)
        check("flow_key=app_name", kwargs.get("flow_key") == "GenshinImpact")
        check("step=end_reason", kwargs.get("step") == "bettergi_stall")
        check("game_key 已解析", kwargs.get("game_key") == "genshin")
        extra = kwargs.get("extra") or {}
        check("extra.kind=monitor_evidence", extra.get("kind") == "monitor_evidence")
        check("extra.end_reason", extra.get("end_reason") == "bettergi_stall")
        check("extra.duration_sec 存在", "duration_sec" in extra)
        check("error 含 detail", "停滞 400 秒" in str(kwargs.get("error")))

    with patch.object(fd, "record_failure", side_effect=RuntimeError("db down")):
        try:
            ctl._capture_monitor_evidence("GenshinImpact", "原神", "timeout", 0.0)
            check("record_failure 抛异常时 helper 不炸（强杀主流程不受影响）", True)
        except Exception as exc:
            check("record_failure 抛异常时 helper 不炸（强杀主流程不受影响）", False, exc)


def test_evidence_wiring():
    print("[9] 取证接线锚点（各强杀出口均在杀进程前调用）")
    import inspect

    src = inspect.getsource(ac.AutomationController._monitor_game)
    # 2026-12-17 新增 game_exited_unconfirmed 出口（报告门控失败）也走取证；
    # 用下限而非精确计数，避免以后再加强杀出口就误报。
    check("三个以上出口都调用取证", src.count("self._capture_monitor_evidence(") >= 3)

    helper_src = inspect.getsource(ac.AutomationController._capture_monitor_evidence)
    check("helper 落 record_failure", "record_failure" in helper_src)
    check("helper 显式保存截图", "save_image=True" in helper_src)

    # 出口顺序：截图必须发生在 _kill_related_processes 之前（游戏画面还在时）
    # 锚点例外：监控循环无法在测试里真跑，用 getsource 的顺序断言锁住关键不变量
    timeout_frag = src[src.find("游戏监控超时"):]
    check("timeout 出口先截图后杀进程",
          0 <= timeout_frag.find("_capture_monitor_evidence") < timeout_frag.find("_kill_related_processes"))
    stall_frag = src[src.find("run.poll_monitors()"):]
    check("监控器中止出口先截图后杀进程",
          0 <= stall_frag.find("_capture_monitor_evidence") < stall_frag.find("_kill_related_processes"))
    unconfirmed_frag = src[src.find("游戏进程已退出，但脚本本次没有产出报告"):]
    check("game_exited_unconfirmed 出口先截图后杀进程",
          0 <= unconfirmed_frag.find("_capture_monitor_evidence") < unconfirmed_frag.find("_kill_related_processes"))


def main():
    test_waiting_flag_lifecycle()
    test_poll_stall_verdict()
    test_activity_refresh()
    test_threshold_floor()
    test_config_threshold()
    test_wiring()
    test_real_incident_log_replay()
    test_monitor_evidence_helper()
    test_evidence_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
