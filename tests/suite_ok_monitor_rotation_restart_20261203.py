"""ok 系脚本日志监控：轮转误读 / 异常口径 / 停滞收口回归（2026-12-03）。

事故：2026-12-03 #634 蓝色星原 ok-ap 日常。委托战斗打不过 CHALLENGE FAILED，
脚本自己陷入「重开挑战」循环，11:34 起日志静默 6 分钟后抛 Loop time out。
GameAuto 侧三处缺陷把本该止损的 3 分钟吞掉了：

  1. **轮转误读历史错误**：ok-ap 是 pyappify 壳，「app.*」日志在 11:18 启动
     瞬间仍在写前一天的 app.2026-12-02，随后轮转成 app.2026-12-03 继续写。
     监控把「启动后新出现的路径」当新文件从偏移 0 读，整段历史错误被当成
     本次运行的新报错 → 监控一开始就置位 error 状态。
  2. **首条异常口径**：first_error_line 在整个监控生命周期只记第一条且永不
     重置。于是失败记录写的是 12-02 09:27 早已自愈的「Home Daily: Unknown
     page」，而真实死因是 22 分钟后「Commission Daily: Loop time out」，
     排查方向被彻底带偏。
  3. **停滞不收口**：「游戏进程在运行就跳过重启」这个守卫让 on_restart_requested
     永远只打一行日志。而「报错后停滞」的前提恰恰是脚本和游戏都还活着——
     11:37 判定停滞到 11:40 才被另一条通路收掉，白等 3 分钟。

口径（2026-12-03 修复，2026-12-28 修正停滞收口）：
  • 启动后新出现的日志文件从尾部起读；已在启动快照里的文件保持旧行为
  • 诊断优先给最新一条异常，首条保留供追溯
  • 报错后停滞 = 该收口：不论包装器/引擎是否已退出，只要完成标记未置位，
    脚本（含引擎子进程）与游戏一起清——脚本退出≠任务完成，留着游戏只会
    让主控 _monitor_game 死等游戏退出
  • 收口请求经 CompletionLogMonitor.poll 交给主控提前强杀分支，不再只靠回调
    静默杀进程

断言：
  1. 轮转：新出现文件从尾部起读，历史错误不计入
  2. 轮转：启动快照里已有的文件仍从头续读（旧行为不回退）
  3. 轮转：文件被截断后仍从 0 重读
  4. 异常口径：首条与最新一条都保留，诊断文案优先最新
  5. 异常口径：无新异常时退回首条
  6. 停滞收口：脚本存活时脚本+游戏都被清理
  7. 停滞收口：脚本已退出时也清掉游戏（主控不能空等残留游戏）
  8. 停滞收口：包装器已退但引擎仍在时按 cleanup_cmd_patterns 补刀引擎+游戏
  9. 完成标记置位时跳过收口
 10. 停滞请求经 CompletionLogMonitor.poll 暴露给主控（完成标记优先）
 11. 界面兜底：游戏已在运行（跳过 OCR）时不算已处理，不重置停滞计时
 12. 真实事故形态回放：12-02 历史错误不进入 12-03 运行

跑法：.venv\\Scripts\\python.exe tests\\suite_ok_monitor_rotation_restart_20261203.py
"""

import logging
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"))

from game_auto.runtime import ok_ww_log_monitor as owm  # noqa: E402
from game_auto.runtime.task_run import CompletionLogMonitor  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("ok_monitor_test")

# 2026-12-03 真实事故行（app.2026-12-02 / app.2026-12-03 原文摘录）
OLD_ERROR_LINE = (
    "2026-12-02 09:27:54.857  INFO ... TaskExecutor DailyTask:"
    "任务失败标记 | Home Daily: 异常: Unknown page."
)
REAL_ERROR_LINE = (
    "2026-12-03 11:40:24.510 INFO ... TaskExecutor DailyTask:"
    "任务失败标记 | Commission Daily: 异常: Loop time out."
)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


def _make_monitor(log_dir, *, file_pattern="app.*", markers=("任务失败标记 |",)):
    return owm.OkScriptErrorMonitor(
        LOGGER,
        log_dir=str(log_dir),
        file_pattern=file_pattern,
        script_name="ok-ap",
        error_markers=list(markers),
        poll_interval=0.05,
    )


def _tmp_dir():
    # 项目约定：临时目录显式钉到 data/cache，绝不落仓库根
    base = Path(str(__import__("pathlib").Path(__file__).resolve().parents[1] / "data" / "cache"))
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"_tmp_okmon_{time.time_ns()}"
    path.mkdir()
    return path


def _cleanup(path: Path):
    try:
        for item in path.iterdir():
            item.unlink()
        path.rmdir()
    except OSError:
        pass


def _drain(m, rounds=6):
    """跑几轮读取循环体（不启线程），让新增行被消费。

    直接驱动 OkScriptErrorMonitor 里真正的读文件逻辑：临时把 _watch_loop
    的循环体抽出来会重复实现，这里改为临时降 poll_interval 后手动触发一次
    _read_once（见 monitor 内部实现）。
    """
    for _ in range(rounds):
        m._read_once()
        time.sleep(0.02)


def test_rotation_new_file_starts_at_tail():
    print("[1] 轮转：启动后新出现的文件从尾部起读，历史错误不计入")
    d = _tmp_dir()
    try:
        # 启动瞬间：只有「昨天」的文件，且里面就有历史错误
        old = d / "app.2026-12-02"
        old.write_text(OLD_ERROR_LINE + "\n", encoding="utf-8")

        m = _make_monitor(d)
        m.start()
        try:
            check("启动时未误报历史错误", not m.error_detected_event.is_set())

            # 轮转：新路径出现，内容含旧错误 + 新错误
            new = d / "app.2026-12-03"
            new.write_text(OLD_ERROR_LINE + "\n", encoding="utf-8")
            _drain(m)

            check(
                "轮转出的新文件起始内容不当成新错误",
                not m.error_detected_event.is_set(),
                f"first={m.first_error_line[:60]}",
            )

            # 之后真正追加的新错误必须能被认到
            with new.open("a", encoding="utf-8") as fh:
                fh.write(REAL_ERROR_LINE + "\n")
            _drain(m)

            check("追加的真实新错误被检出", m.error_detected_event.is_set())
            check(
                "检出的是最新一条",
                "Loop time out" in (m.last_error_line or ""),
                m.last_error_line[:80],
            )
        finally:
            m.stop()
    finally:
        _cleanup(d)


def test_rotation_existing_file_keeps_reading():
    print("[2] 轮转：启动快照里已有的文件仍从原偏移续读（旧行为不回退）")
    d = _tmp_dir()
    try:
        # 启动前就存在的常驻日志（ok-script.log 形态，无日期后缀）
        log = d / "ok-script.log"
        log.write_text("启动前的旧内容\n", encoding="utf-8")

        m = _make_monitor(d, file_pattern="ok-script*.log")
        m.start()
        try:
            with log.open("a", encoding="utf-8") as fh:
                fh.write(REAL_ERROR_LINE + "\n")
            _drain(m)
            check("常驻日志追加的新错误被检出", m.error_detected_event.is_set())
        finally:
            m.stop()
    finally:
        _cleanup(d)


def test_truncated_file_reread_from_zero():
    print("[3] 轮转：文件被截断后仍从 0 重读")
    d = _tmp_dir()
    try:
        log = d / "ok-script.log"
        log.write_text("x" * 500, encoding="utf-8")
        m = _make_monitor(d, file_pattern="ok-script*.log")
        m.start()
        try:
            # 截断重建（size 变小）→ 应回到偏移 0
            log.write_text(REAL_ERROR_LINE + "\n", encoding="utf-8")
            _drain(m)
            check("截断重建后能读到新内容", m.error_detected_event.is_set())
        finally:
            m.stop()
    finally:
        _cleanup(d)


def test_error_detail_prefers_latest():
    print("[4] 异常口径：首条与最新都保留，诊断优先最新")
    m = _make_monitor(r"NUL:\nonexistent")
    path = Path("app.2026-12-03")

    m._mark_error(path, OLD_ERROR_LINE)
    check("首条与最新相同时不重复", m._describe_last_error() == OLD_ERROR_LINE)

    m._mark_error(path, REAL_ERROR_LINE)
    detail = m._describe_last_error()
    check("保留首条", m.first_error_line == OLD_ERROR_LINE)
    check("保留最新", m.last_error_line == REAL_ERROR_LINE)
    check("诊断优先最新", "Loop time out" in detail, detail[:100])
    check("诊断带首条供追溯", "Unknown page" in detail, detail[:100])
    check("记录了最新错误文件", m.last_error_file.endswith("app.2026-12-03"))


def test_error_detail_falls_back_to_first():
    print("[5] 异常口径：无后续异常时退回首条")
    m = _make_monitor(r"NUL:\nonexistent")
    m._mark_error(Path("app.2026-12-03"), REAL_ERROR_LINE)
    check("单条时直接用该条", m._describe_last_error() == REAL_ERROR_LINE)


def _run_restart_capture(*, script_alive: bool, engine_alive: bool = False, completed: bool):
    """构造工厂里的 _handle_restart_requested 并捕获被杀进程名。"""
    killed = []
    queried = []

    class _FakeSupervisor:
        @staticmethod
        def find_processes(name, cmd_pattern=None, exact_name=True):
            queried.append((name, cmd_pattern))
            if name == "ok-ap.exe" and cmd_pattern is None and script_alive:
                return [type("P", (), {"pid": 111, "name": lambda self: name})()]
            if name == "pythonw.exe" and cmd_pattern == "ok-ap" and engine_alive:
                return [type("P", (), {"pid": 333, "name": lambda self: name})()]
            if name == "AzurPromilia.exe" and cmd_pattern is None:
                return [type("P", (), {"pid": 222, "name": lambda self: name})()]
            return []

        @staticmethod
        def safe_kill_process(pid):
            killed.append(pid)
            return True

    config = {
        "script_name": "ok-ap",
        "launcher": "ok-ap.exe",
        "script_process_name": "ok-ap.exe",
        "game": {"process_name": "AzurPromilia.exe"},
        "cleanup_processes": [],
        "cleanup_cmd_patterns": [{"name": "pythonw.exe", "cmdline": "ok-ap"}],
        "ok_script_log_monitor": {"log_dir": r"NUL:\nonexistent", "abort_on_error": True},
    }

    orig = owm.ProcessSupervisor
    captured = {}

    try:
        # 拦截 .start()，避免真的起监控线程
        orig_start = owm.OkScriptErrorMonitor.start
        owm.OkScriptErrorMonitor.start = lambda self: self
        try:
            monitor = owm.start_ok_script_log_monitor(config, LOGGER)
            captured["cb"] = monitor.on_restart_requested if monitor else None
            captured["monitor"] = monitor
        finally:
            owm.OkScriptErrorMonitor.start = orig_start

        monitor = captured["monitor"]
        if completed and monitor is not None:
            monitor.completed_event.set()

        # 桩必须在回调执行期间生效：_handle_restart_requested 在闭包里按模块
        # 全局引用 ProcessSupervisor，工厂返回后再替换才算数。
        owm.ProcessSupervisor = _FakeSupervisor  # type: ignore[assignment]
        if captured["cb"] is not None:
            captured["cb"](monitor)
    finally:
        owm.ProcessSupervisor = orig  # type: ignore[assignment]

    return killed, queried


def test_stall_restart_kills_script_and_game():
    print("[6] 停滞收口：脚本存活时脚本+游戏都被清理")
    killed, queried = _run_restart_capture(script_alive=True, completed=False)
    check("脚本被清理", 111 in killed, f"killed={killed}")
    check("游戏也被清理（停滞收口要干净起点）", 222 in killed, f"killed={killed}")
    check("游戏进程被纳入清理范围", any(n == "AzurPromilia.exe" for n, _ in queried), f"queried={queried}")


def test_stall_restart_kills_game_when_script_gone():
    print("[7] 停滞收口：脚本已退出时也清掉游戏（主控不能空等残留游戏）")
    killed, _queried = _run_restart_capture(script_alive=False, completed=False)
    check("脚本不存在时不误杀别的 ok-ap.exe", 111 not in killed, f"killed={killed}")
    check("游戏仍被清理（2026-12-28：留游戏会让主控死等）", 222 in killed, f"killed={killed}")


def test_stall_restart_kills_engine_when_wrapper_gone():
    print("[8] 停滞收口：包装器已退但引擎仍在时补刀引擎+游戏")
    killed, queried = _run_restart_capture(script_alive=False, engine_alive=True, completed=False)
    check("引擎按命令行特征被清理", 333 in killed, f"killed={killed}")
    check("游戏被清理", 222 in killed, f"killed={killed}")
    check(
        "按 cleanup_cmd_patterns 精确查询引擎",
        ("pythonw.exe", "ok-ap") in queried,
        f"queried={queried}",
    )


def test_stall_restart_skipped_when_completed():
    print("[9] 完成标记置位时跳过收口")
    killed, _queried = _run_restart_capture(script_alive=True, engine_alive=True, completed=True)
    check("已完成时不杀任何进程", killed == [], f"killed={killed}")


def test_completion_adapter_exposes_stall_request():
    print("[10] 停滞请求经 CompletionLogMonitor.poll 暴露给主控")

    class _Raw:
        def __init__(self):
            self.restart_requested_event = threading.Event()
            self.completed_event = threading.Event()
            self.failure_reason = "ok-nte 日志报错后停滞约 182 秒；最新异常：boom"

        def stop(self):
            pass

    raw = _Raw()
    adapter = CompletionLogMonitor(raw, settle_timeout=0.0)
    check("未请求时不打断主控", adapter.poll() is None)
    raw.restart_requested_event.set()
    reason = adapter.poll()
    check("停滞请求带原因返回", reason and "报错后停滞约 182 秒" in reason, f"reason={reason!r}")
    check("end_reason 归为 ok_script_stall", getattr(adapter, "end_reason", "") == "ok_script_stall")
    raw.completed_event.set()
    check("完成标记置位后不再打断（已完成优先）", adapter.poll() is None)


def test_nte_fallback_not_handled_when_game_running():
    print("[11] 界面兜底：游戏已在运行时不算已处理（不重置停滞计时）")

    class _GameRunningSupervisor:
        @staticmethod
        def find_processes(name, cmd_pattern=None, exact_name=True):
            if name == "HTGame.exe":
                return [type("P", (), {"pid": 1, "name": lambda self: name})()]
            return []

    config = {
        "script_name": "ok-nte",
        "script_process_name": "ok-nte.exe",
        "game": {"process_name": "HTGame.exe"},
        "ok_script_log_monitor": {"ui_stall_fallback": {"enabled": True}},
    }
    orig = owm.ProcessSupervisor
    owm.ProcessSupervisor = _GameRunningSupervisor  # type: ignore[assignment]
    try:
        handled = owm._run_nte_ocr_click(
            LOGGER, config, config["ok_script_log_monitor"], reason="测试"
        )
    finally:
        owm.ProcessSupervisor = orig  # type: ignore[assignment]
    check("游戏已运行时不报「兜底已执行」", handled is False, f"handled={handled!r}")


def test_real_incident_replay():
    print("[12] 真实事故形态回放：12-02 历史错误不进入 12-03 运行")
    d = _tmp_dir()
    try:
        # 启动瞬间仍在写「昨天」的文件
        old = d / "app.2026-12-02"
        old.write_text(
            "\n".join([OLD_ERROR_LINE, "raise PageNotFoundError('Unknown page.')"]) + "\n",
            encoding="utf-8",
        )
        m = _make_monitor(d)
        m.start()
        try:
            # 轮转出的今日文件：先带上历史尾巴（模拟复制），再追加真实死因
            new = d / "app.2026-12-03"
            new.write_text(OLD_ERROR_LINE + "\n", encoding="utf-8")
            _drain(m)
            check(
                "历史 Unknown page 未污染本次运行",
                "Unknown page" not in (m.first_error_line or ""),
                (m.first_error_line or "")[:80],
            )

            with new.open("a", encoding="utf-8") as fh:
                fh.write("TaskExecutor CommissionDailyTask: failed switch chars\n")
                fh.write(REAL_ERROR_LINE + "\n")
            _drain(m)

            check("真实死因被检出", "Loop time out" in (m.last_error_line or ""))
            check(
                "失败诊断指向真实死因",
                "Loop time out" in m._describe_last_error(),
                m._describe_last_error()[:100],
            )
        finally:
            m.stop()
    finally:
        _cleanup(d)


def main():
    print("=" * 60)
    print("ok 日志监控：轮转误读 / 异常口径 / 停滞收口（2026-12-03）")
    print("=" * 60)

    test_rotation_new_file_starts_at_tail()
    test_rotation_existing_file_keeps_reading()
    test_truncated_file_reread_from_zero()
    test_error_detail_prefers_latest()
    test_error_detail_falls_back_to_first()
    test_stall_restart_kills_script_and_game()
    test_stall_restart_kills_game_when_script_gone()
    test_stall_restart_kills_engine_when_wrapper_gone()
    test_stall_restart_skipped_when_completed()
    test_completion_adapter_exposes_stall_request()
    test_nte_fallback_not_handled_when_game_running()
    test_real_incident_replay()

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项 -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
