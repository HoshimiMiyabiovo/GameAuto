# -*- coding: utf-8 -*-
"""2026-12-29：whimbox 异常结束（无汇总块）杀游戏前补取证回归。

事故：12-28 无限暖暖首轮（11:19）与统一重试（14:01）都被 whimbox 报
「前往页面 「奇想日历」 失败」异常结束、复核改判「朝夕心愿未完成（0/500）」，
但两条 flow_failures 的 image_path/hwnd/ocr_texts 全空——批次层 script_task
在游戏进程被杀后才落库（save_image=False），画面永久丢失。

修法：FileCompletionMonitor 识别异常结束行时打 abnormal_exit 标记，
完成回调在终止暖暖进程**之前**调 _capture_abnormal_exit_evidence 抓全屏取证并落库；
_batch 层 _persist_task_outcome 随后经 latest_failure_evidence 复用这张图。

跑法：.venv\\Scripts\\python.exe tests/suite_whimbox_abnormal_evidence_20261229.py
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from game_auto.runtime import flow_diagnostics as fd  # noqa: E402
from game_auto.runtime import whimbox_log_monitor as wlm  # noqa: E402

FAILS = []
LOG = logging.getLogger("whimbox_abnormal_evidence_test")
LOG.setLevel(logging.CRITICAL)

FAIL_LINE = ("2026-12-28 14:00:51.829 | INFO     | __main__:run_one_dragon:80 - "
             "一条龙任务完成: 前往页面 「奇想日历」 失败")
OK_LINE = ("2026-12-29 10:09:08.010 | INFO     | __main__:run_one_dragon:80 - "
           "✅ 一条龙结束")
GOTO_FAIL_LINE = ("2026-12-28 13:57:55.172 | ERROR    | whimbox.ui.ui:goto_page:215 - "
                  "goto_page failed: 前往页面 「朝夕心愿」 失败")

CONFIG = {
    "game": {"process_name": "FakeNikki-Win64-Shipping.exe"},
    "whimbox_log_monitor": {
        "log_dir": r"X:\labs\whimbox_logs",
        "file_pattern": "whimbox-*.log",
        "completion_markers": ["✅ 一条龙结束", "一条龙任务完成: "],
        "poll_interval": 0.5,
    },
}


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name}  {detail}")


def _monitor():
    return wlm.FileCompletionMonitor(
        LOG,
        log_dir=CONFIG["whimbox_log_monitor"]["log_dir"],
        file_pattern="whimbox-*.log",
        completion_markers=CONFIG["whimbox_log_monitor"]["completion_markers"],
    )


def test_abnormal_flag():
    print("[1] 异常结束行打标，正常汇总/中途 goto_page 失败不打标")
    mon = _monitor()
    mon._process_line(Path("whimbox-2026-12-28.log"), GOTO_FAIL_LINE)
    check("中途 goto_page 失败不打标", not mon.abnormal_exit)
    mon._process_line(Path("whimbox-2026-12-28.log"), FAIL_LINE)
    check("异常结束行打标", mon.abnormal_exit)
    check("matched_line 保留失败原文", "奇想日历" in mon.matched_line, mon.matched_line)

    ok_mon = _monitor()
    ok_mon._process_line(Path("whimbox-2026-12-29.log"), OK_LINE)
    check("正常结束不打标", not ok_mon.abnormal_exit)


def test_evidence_payload():
    print("[2] 取证调用参数：全屏抓图 + 归属 InfinityNikki/nikki")
    mon = _monitor()
    mon._process_line(Path("whimbox-2026-12-28.log"), FAIL_LINE)
    with mock.patch.object(fd, "record_failure", return_value=1) as rec:
        wlm._capture_abnormal_exit_evidence(LOG, mon)
    check("调用一次 record_failure", rec.call_count == 1, rec.call_count)
    kw = rec.call_args.kwargs
    check("flow_key=InfinityNikki", kw.get("flow_key") == "InfinityNikki", kw.get("flow_key"))
    check("game_key=nikki", kw.get("game_key") == "nikki", kw.get("game_key"))
    check("save_image=True", kw.get("save_image") is True)
    check("不传 hwnd 走全屏", "hwnd" not in kw or not kw.get("hwnd"))
    check("步骤名点明异常结束", kw.get("step") == "奇想盒异常结束", kw.get("step"))
    check("extra.kind=whimbox_abnormal_evidence",
          (kw.get("extra") or {}).get("kind") == "whimbox_abnormal_evidence", kw.get("extra"))
    check("error 带失败行与日志名",
          "奇想日历" in str(kw.get("error")) and "whimbox-2026-12-28.log" in str(kw.get("error")),
          kw.get("error"))


def test_order_before_kill():
    print("[3] 完整回调链：异常结束先取证、再杀游戏进程")
    events = []
    done = threading.Event()

    def fake_record(*_args, **_kwargs):
        events.append("evidence")
        return 1

    def fake_kill(_pid):
        events.append("kill")
        done.set()

    with mock.patch.object(wlm.ProcessSupervisor, "find_processes",
                           return_value=[SimpleNamespace(pid=4242)]), \
         mock.patch.object(wlm.ProcessSupervisor, "safe_kill_process",
                           side_effect=fake_kill), \
         mock.patch.object(fd, "record_failure", side_effect=fake_record):
        mon = wlm.start_infinity_nikki_log_monitor(CONFIG, LOG, stop_game_on_completion=True)
        try:
            mon._process_line(Path("whimbox-2026-12-28.log"), FAIL_LINE)
            check("回调内等待杀进程完成", done.wait(3.0))
            check("先取证再杀进程", events == ["evidence", "kill"], events)
        finally:
            mon.stop()

    ok_events = []
    ok_done = threading.Event()

    def ok_kill(_pid):
        ok_events.append("kill")
        ok_done.set()

    def ok_record(*_args, **_kwargs):
        ok_events.append("evidence")
        return 1

    with mock.patch.object(wlm.ProcessSupervisor, "find_processes",
                           return_value=[SimpleNamespace(pid=4343)]), \
         mock.patch.object(wlm.ProcessSupervisor, "safe_kill_process",
                           side_effect=ok_kill), \
         mock.patch.object(fd, "record_failure", side_effect=ok_record):
        mon2 = wlm.start_infinity_nikki_log_monitor(CONFIG, LOG, stop_game_on_completion=True)
        try:
            mon2._process_line(Path("whimbox-2026-12-29.log"), OK_LINE)
            check("正常结束等待杀进程完成", ok_done.wait(3.0))
            check("正常结束只杀进程不取证", ok_events == ["kill"], ok_events)
        finally:
            mon2.stop()


def test_evidence_failure_does_not_block_kill():
    print("[4] 取证自身抛异常也不能阻断杀游戏进程")
    done = threading.Event()

    def explode(*_args, **_kwargs):
        raise RuntimeError("取证通道故障")

    def fake_kill(_pid):
        done.set()

    with mock.patch.object(wlm.ProcessSupervisor, "find_processes",
                           return_value=[SimpleNamespace(pid=4444)]), \
         mock.patch.object(wlm.ProcessSupervisor, "safe_kill_process",
                           side_effect=fake_kill), \
         mock.patch.object(fd, "record_failure", side_effect=explode):
        mon = wlm.start_infinity_nikki_log_monitor(CONFIG, LOG, stop_game_on_completion=True)
        try:
            mon._process_line(Path("whimbox-2026-12-28.log"), FAIL_LINE)
            check("取证异常仍完成杀进程", done.wait(3.0))
        finally:
            mon.stop()


def main():
    test_abnormal_flag()
    test_evidence_payload()
    test_order_before_kill()
    test_evidence_failure_does_not_block_kill()
    print(f"\n{'FAILED: ' + ', '.join(FAILS) if FAILS else 'ALL PASS'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
