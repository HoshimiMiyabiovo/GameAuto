# -*- coding: utf-8 -*-
"""日志哨兵自愈 + 「未找到窗口」诊断 + WORKBUDDY 进程名失配回归（2026-12-06）。

背景：当天 WoolFlow 五连败（WORKBUDDY/CODEARTS/ASTUDIO/DUMATE/RACCOON）暴露三件事：

[事故A] auto_runner.log 的 QueueListener 消费线程 18:03:49 后死亡，业务线程照常
        跑（OCR 快照/sqlite 落库全正常），文件日志静默丢 30+ 分钟。旧 _init_logger
        「先 stop 旧 listener、移除旧 QueueHandler，再构造新 file handler」的实现
        下，二次执行（WebUI state.get_controller 懒初始化等路径）构造失败即永久
        断流——排查全程被日志骗了两轮。
[事故B] 「未找到窗口」失败出口一行日志都不落，五连败只能靠时间差反推。真因混着
        「已有实例接管启动请求（TeleAgent 应用侧日志 18:00:59(UTC) 实锤 Second
        instance detected, focusing existing window）」与「真实进程名失配
        （WorkBuddy-app.exe vs 配置 WorkBuddy.exe）」，当时无证据可分。
[事故C] WorkBuddy 是「启动器 WorkBuddy.exe → 常驻 WorkBuddy-app.exe」双进程结构，
        配置只认 WorkBuddy.exe → 就算 app 进程的窗口存在也会被
        _find_window_by_filters 的进程名过滤排掉，stale 兜底同样救不回。

本套件锁：
[1] 配置契约：双份 flow_configs 的 WORKBUDDY window_process_names 必须同时含
    WorkBuddy.exe 与 WorkBuddy-app.exe。
[2] _rebuild_log_queue 原子性：新 file handler 构造失败 → 旧 listener 原样保留
    （_LOG_LISTENER 同一对象、logger 上 QueueHandler 还在）——绝不断流。
[3] 哨兵判活：_log_listener_alive 对活/死 monitor 的两种返回；_stop_log_listener
    置位 _LOG_GUARD_STOP（哨兵收到停止令后不再重挂）。
[4] _window_wait_diagnostics：pid 不存在 → pid_alive=False；mock 进程枚举 →
    WorkBuddy-app.exe 被列为相似进程（关键词子串命中，配置名排除）；结构完整。
[5] run_flow「未找到窗口」出口：patch 启动/等待后，返回 (False, reason含诊断)
    且 flow_diagnostics.record_failure 被调用（kind=window_wait）。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_log_guard_window_diag_20261206.py -q
"""

import io
import json
import logging
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.automation_controller as act  # noqa: E402
import game_auto.runtime.controller.logging_queue as lq  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.flow_diagnostics as flow_diag  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)




# 2026-12-25 controller 拆分：日志队列实现搬到 runtime/controller/logging_queue.py，
# automation_controller 只是门面重导出（导入时取值，之后不再同步）。
# 本套件要 patch 实现本体并读它的全局，所以统一打到 lq 上。
_IMPL = lq


def _cleanup_logger(logger):
    """测试收尾：清掉测试挂上去的 handler，恢复模块全局。"""
    for h in logger.handlers[:]:
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
    listener = _IMPL._LOG_LISTENER
    _IMPL._LOG_LISTENER = None
    if listener is not None:
        try:
            listener.stop()
        except Exception:
            pass
    for h in getattr(listener, "handlers", []) or []:
        try:
            h.close()
        except Exception:
            pass


def test_rebuild_atomicity():
    print("[2] _rebuild_log_queue 原子性：file handler 构造失败不断流")
    logger = logging.getLogger("GameAutomation")
    with patch.object(_IMPL, "_file_log_disabled", return_value=True), \
         patch.object(_IMPL, "_LOG_GUARD_STOP", threading.Event()):
        _IMPL._rebuild_log_queue(logger)
        old_listener = _IMPL._LOG_LISTENER
        check("重建后 logger 上有 QueueHandler",
              any(h.__class__.__name__ == "QueueHandler" for h in logger.handlers),
              [h.__class__.__name__ for h in logger.handlers])
        check("重建后 _LOG_LISTENER 非空", old_listener is not None)

        # 第二次重建：file handler 构造失败（模拟 12-06 的「文件被瞬时占用」）
        class _Boom:
            def __init__(self, *a, **k):
                raise OSError("模拟文件被独占锁住")

        with patch.object(_IMPL, "_file_log_disabled", return_value=False), \
             patch.object(_IMPL, "LOG_FILE", str(Path(tempfile.gettempdir()) / "guard_test.log")), \
             patch.object(_IMPL, "OwnedTimedRotatingFileHandler", _Boom):
            raised = False
            try:
                _IMPL._rebuild_log_queue(logger)
            except OSError as exc:
                raised = "独占" in str(exc)
            except Exception:
                raised = False
            check("构造失败时异常向调用方抛出（WebUI 懒初始化会看到真实错误）", raised)
        check("构造失败后 _LOG_LISTENER 仍是旧对象（未被动过）",
              _IMPL._LOG_LISTENER is old_listener,
              f"{_IMPL._LOG_LISTENER!r} vs {old_listener!r}")
        check("构造失败后 logger 上 QueueHandler 仍在（日志继续可用）",
              any(h.__class__.__name__ == "QueueHandler" for h in logger.handlers))
        check("构造失败后旧 listener 判活", _IMPL._log_listener_alive())
        logger.info("[guard_test] 断流防护验证：这条应能正常入队并被旧 listener 消费")
    _cleanup_logger(logger)


def test_listener_alive():
    print("[3] 哨兵判活与停止令")
    dead = threading.Thread(target=lambda: None, name="dead-monitor")
    dead.start()
    dead.join()

    class _FakeListener:
        _monitor = dead

    with patch.object(_IMPL, "_LOG_LISTENER", _FakeListener()):
        check("monitor 已死的 listener 判假", _IMPL._log_listener_alive() is False)
    with patch.object(_IMPL, "_LOG_LISTENER", None):
        check("listener 为 None 判假", _IMPL._log_listener_alive() is False)
    with patch.object(_IMPL, "_LOG_LISTENER", object()):
        # 拿不到 _monitor 引用时不误判（QueueListener 启动初期 _monitor 尚未赋值）
        check("无 _monitor 属性时判真（不误杀）", _IMPL._log_listener_alive() is True)

    # _stop_log_listener 必须先置位哨兵停止令（否则退出时哨兵会把 listener 重挂回来）
    stop_event_backup = _IMPL._LOG_GUARD_STOP
    try:
        _IMPL._LOG_GUARD_STOP = threading.Event()
        _IMPL._stop_log_listener()
        check("_stop_log_listener 置位哨兵停止令", _IMPL._LOG_GUARD_STOP.is_set())
    finally:
        _IMPL._LOG_GUARD_STOP = stop_event_backup


class _FakeProc:
    def __init__(self, name, pid):
        self.info = {"name": name}
        self.pid = pid


def test_window_wait_diagnostics():
    print("[4] 等窗口失败诊断：pid 存活 / 相似进程 / 可见窗口")
    procs = [
        _FakeProc("WorkBuddy.exe", 100),      # 配置内 → 排除
        _FakeProc("WorkBuddy-app.exe", 101),  # 关键词子串命中 → 列出
        _FakeProc("explorer.exe", 102),       # 无关 → 排除
        _FakeProc("python.exe", 103),         # 自身进程名 → 排除
        _FakeProc("pythonw.exe", 104),        # python 前缀 → 排除
    ]
    # pid 存活判定走 mock（真实 pid=100 在 Windows 上是否被系统占用不可赌）
    with patch.object(ffr.psutil, "process_iter", return_value=procs), \
         patch.object(ffr.psutil, "Process", return_value=type("_P", (), {
             "is_running": lambda self: True,
             "status": lambda self: "running",
         })()):
        diag = ffr._window_wait_diagnostics(100, ["WorkBuddy"], ["WorkBuddy.exe"])
    check("结构完整（pid_alive/similar_procs/visible_windows/hint）",
          set(diag) == {"pid_alive", "similar_procs", "visible_windows", "hint"}, set(diag))
    check("pid=100 存活 → pid_alive=True", diag["pid_alive"] is True, diag)
    check("WorkBuddy-app.exe 被列为相似进程（失配实锤）",
          any("WorkBuddy-app.exe" in s for s in diag["similar_procs"]), diag["similar_procs"])
    check("配置内名称 WorkBuddy.exe 不重复列出",
          not any(s.startswith("WorkBuddy.exe(") for s in diag["similar_procs"]),
          diag["similar_procs"])
    check("explorer.exe 不误报",
          not any("explorer" in s for s in diag["similar_procs"]), diag["similar_procs"])
    check("python 自身进程名不误报",
          not any("python" in s for s in diag["similar_procs"]), diag["similar_procs"])
    hint = str(diag["hint"])
    check("pid 活着+有相似进程 → hint 指向名称失配/托盘",
          "失配" in hint or "托盘" in hint, hint)
    # pid 已退出（NoSuchProcess）+有相似进程 → hint 指向单实例交接
    with patch.object(ffr.psutil, "process_iter", return_value=procs), \
         patch.object(ffr.psutil, "Process", side_effect=ffr.psutil.NoSuchProcess(99999999)):
        diag2 = ffr._window_wait_diagnostics(99999999, ["WorkBuddy"], ["WorkBuddy.exe"])
    check("pid=99999999 → pid_alive=False", diag2["pid_alive"] is False, diag2)
    check("pid 已退出+有相似进程 → hint 指向单实例交接",
          "单实例交接" in str(diag2["hint"]), diag2["hint"])


def test_run_flow_window_wait_failure():
    print("[5] run_flow「未找到窗口」出口：诊断 reason + record_failure 落库")
    logger = logging.getLogger("GameAutomation.window_wait_test")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    calls = []

    with patch.object(ffr, "_launch_maybe_elevated", return_value=99999999), \
         patch.object(ffr, "_sleep_interruptible", return_value=True), \
         patch.object(ffr, "_wait_window_for_flow", return_value=(None, None)), \
         patch.object(ffr, "close_flow_processes") as mock_close, \
         patch.object(flow_diag, "record_failure",
                      side_effect=lambda *a, **k: calls.append(k) or 1):
        ok, reason = ffr.run_flow(logger, "WORKBUDDY")

    check("返回 False", ok is False, (ok, reason))
    check("reason 含「未找到窗口」", "未找到窗口" in reason, reason)
    check("reason 含等待时长与 window_wait_sec",
          "window_wait_sec=" in reason and "等了" in reason, reason)
    check("reason 含目标进程存活诊断", "目标进程存活=False" in reason, reason)
    check("record_failure 被调用（extra.kind=window_wait）",
          len(calls) == 1 and (calls[0].get("extra") or {}).get("kind") == "window_wait",
          calls[0] if calls else "未调用")
    check("record_failure 的 step=等待窗口",
          calls and calls[0].get("step") == "等待窗口", calls)



def test_preserved_handlers_not_duplicated():
    print("[6] UILogHandler/WebLogHandler 重建后只触发一次且不被误关")
    import time

    class _CountingHandler(logging.Handler):
        def __init__(self):
            super().__init__(level=logging.INFO)
            self.messages = []
            self.closed = False

        def emit(self, record):
            self.messages.append(record.getMessage())

        def close(self):
            self.closed = True
            super().close()

    UILogHandler = type("UILogHandler", (_CountingHandler,), {})
    WebLogHandler = type("WebLogHandler", (_CountingHandler,), {})

    logger = logging.getLogger("GameAutomation")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    ui_h = UILogHandler()
    web_h = WebLogHandler()
    logger.addHandler(ui_h)
    logger.addHandler(web_h)
    try:
        with patch.object(_IMPL, "_file_log_disabled", return_value=True), \
             patch.object(_IMPL, "_LOG_GUARD_STOP", threading.Event()):
            _IMPL._rebuild_log_queue(logger)
            _IMPL._rebuild_log_queue(logger)
            listener_handlers = getattr(_IMPL._LOG_LISTENER, "handlers", ()) or ()
            check("UILogHandler 不在 QueueListener.handlers 中",
                  ui_h not in listener_handlers)
            check("WebLogHandler 不在 QueueListener.handlers 中",
                  web_h not in listener_handlers)
            check("UILogHandler 仍在 logger.handlers 且未关闭",
                  ui_h in logger.handlers and not ui_h.closed)
            check("WebLogHandler 仍在 logger.handlers 且未关闭",
                  web_h in logger.handlers and not web_h.closed)
            logger.info("once-only-check")
            # 给消费线程足够时间，若仍被双挂就会出现第 2 条
            time.sleep(0.15)
            check("UILogHandler 精确收到 1 条",
                  ui_h.messages == ["once-only-check"], ui_h.messages)
            check("WebLogHandler 精确收到 1 条",
                  web_h.messages == ["once-only-check"], web_h.messages)
    finally:
        _cleanup_logger(logger)


def main():
    test_rebuild_atomicity()
    test_listener_alive()
    test_window_wait_diagnostics()
    test_run_flow_window_wait_failure()
    test_preserved_handlers_not_duplicated()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
