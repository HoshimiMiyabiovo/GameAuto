# -*- coding: utf-8 -*-
"""点击防护拒点后走重试链 + 诊断补强回归（2026-12-29）。

背景（当天 07:39 实机，失败记录 #1108）：XM 独立流程步骤3「进入脱机」模板已命中
(518,283)，但发点击前的前台硬闸判定「目标窗口不在前台（前台 HWND=131984 标题=''，
目标 HWND=723326 标题='xm seer脱机日常'）」→ 零输入拒点。此后：

* `run_flow` 收到 `clicked=False` 直接 `return False` —— 步骤配置的
  `on_fail=retry_step` / `max_attempts=3` 一次都没生效，`_collect_failure_evidence`
  也没走，落库是「截图=无 / ocr_texts=[]」，事后连现场图都没有；
* XMFlow 属 standalone，被 `retry_candidates` 的 `not is_standalone_task(...)`
  挡在统一重试之外，当天再没跑过。

本套件锁定修复后的四处行为：

[1] 拒点原因带**前台进程名**（标题为空时也能认出是谁抢的）；
[2] `_click_window_local` 抢前台多轮重试：前台一瞬抖动可在同一次点击内自愈；
[3] 全程抢不回来仍然 fail-closed（零输入 + False）；
[4] `run_flow` 拒点走 `_next_step_after_failure`（max_attempts+1 次尝试），
    耗尽后补采一次取证帧并返回真实拒点原因；
[5] `_select_retry_candidates`：standalone 失败项入选统一重试，skipped/熔断不入选。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_click_guard_retry_20261229.py -q
"""

import io
import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
from game_auto.runtime import task_batch_runner as tbr  # noqa: E402

FAILURES = []

TARGET = 100   # 「xm seer脱机日常」主窗
OTHER = 900    # 抢走前台的别的进程窗口（标题为空，与当天 HWND=131984 同形态）


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


class FakeWin32Process:
    def __init__(self, pids):
        self.pids = pids

    def GetWindowThreadProcessId(self, hwnd):
        return 0, self.pids.get(hwnd, 0)


class SeqGui:
    """GetForegroundWindow 按剧本返回（最后一帧重复），用于模拟焦点抖动。"""

    def __init__(self, foreground_seq, rect=(0, 0, 1000, 800)):
        self.seq = list(foreground_seq)
        self.calls = 0
        self.rect = rect

    def GetForegroundWindow(self):
        index = min(self.calls, len(self.seq) - 1)
        self.calls += 1
        return self.seq[index]

    def WindowFromPoint(self, _point):
        return TARGET

    def GetAncestor(self, hwnd, _flags):
        return hwnd

    def GetWindowText(self, hwnd):
        # 与实机一致：抢焦点的那个窗口标题是空的
        return {TARGET: "xm seer脱机日常", OTHER: ""}.get(hwnd, "")

    def GetWindowRect(self, _hwnd):
        return self.rect


class _FakeProc:
    def __init__(self, name="obs64.exe"):
        self._name = name

    def name(self):
        return self._name


def test_block_reason_process_name():
    print("[1] 拒点原因带前台进程名（标题为空也能定位）")
    with patch.object(ffr, "win32gui", SeqGui([OTHER])), \
            patch.object(ffr, "win32process", FakeWin32Process({TARGET: 500, OTHER: 700})), \
            patch.object(ffr.psutil, "Process", return_value=_FakeProc()):
        reason = ffr._foreground_click_block_reason(TARGET, 10, 20)
    check("仍判为「不在前台」", "不在前台" in reason, reason)
    check("原因里带前台进程名", "obs64.exe" in reason, reason)
    check("原因里带目标窗口标题", "xm seer脱机日常" in reason, reason)

    # 取不到进程名（pid 已退出等）时保持原样、不抛错
    with patch.object(ffr, "win32gui", SeqGui([OTHER])), \
            patch.object(ffr, "win32process", FakeWin32Process({TARGET: 500, OTHER: 700})), \
            patch.object(ffr.psutil, "Process", side_effect=ffr.psutil.NoSuchProcess(700)):
        reason = ffr._foreground_click_block_reason(TARGET, 10, 20)
    check("取不到进程名仍返回原因（不抛错）", "不在前台" in reason, reason)
    check("取不到进程名时不留空壳「进程=''」", "进程=" not in reason, reason)


def test_click_recovers_from_jitter():
    print("[2] 前台抖动一次后自愈（同一次点击内抢回前台）")
    focus_calls = []
    clicks = []
    gui = SeqGui([OTHER, OTHER, TARGET])  # 首检被抢 → 重试轮抢回
    with patch.object(ffr, "win32gui", gui), \
            patch.object(ffr, "win32process", FakeWin32Process({TARGET: 500, OTHER: 700})), \
            patch.object(ffr, "FOREGROUND_FOCUS_RETRY_DELAYS", (0.0, 0.0, 0.0)), \
            patch.object(ffr, "_focus_window", lambda h: focus_calls.append(h)), \
            patch.object(ffr.pyautogui, "click", None), \
            patch.object(ffr, "_pyautogui_click_guarded",
                         lambda *a, **kw: clicks.append((a, kw))):
        ok = ffr._click_window_local(TARGET, 518, 283)
    check("抖动后仍完成点击", ok is True, ok)
    check("只点一次", len(clicks) == 1, clicks)
    check("点击坐标 = 窗口原点 + 局部坐标", clicks and clicks[0][0][:2] == (518, 283), clicks)
    check("抢前台重试真的发生了（聚焦 >= 2 次）", len(focus_calls) >= 2, len(focus_calls))


def test_click_still_fail_closed():
    print("[3] 全程抢不到仍 fail-closed（零输入 + False）")
    focus_calls = []
    clicks = []
    delays = (0.0, 0.0, 0.0)
    with patch.object(ffr, "win32gui", SeqGui([OTHER])), \
            patch.object(ffr, "win32process", FakeWin32Process({TARGET: 500, OTHER: 700})), \
            patch.object(ffr, "FOREGROUND_FOCUS_RETRY_DELAYS", delays), \
            patch.object(ffr, "_focus_window", lambda h: focus_calls.append(h)), \
            patch.object(ffr.pyautogui, "click", None), \
            patch.object(ffr, "_pyautogui_click_guarded",
                         lambda *a, **kw: clicks.append((a, kw))):
        ok = ffr._click_window_local(TARGET, 518, 283)
    check("被拦返回 False", ok is False, ok)
    check("被拦时零点击", clicks == [], clicks)
    check("首检 + 每轮重试都重新聚焦", len(focus_calls) == 1 + len(delays), len(focus_calls))
    check("默认重试节奏是多轮（>=2）",
          isinstance(ffr.FOREGROUND_FOCUS_RETRY_DELAYS, tuple)
          and len(ffr.FOREGROUND_FOCUS_RETRY_DELAYS) >= 2,
          ffr.FOREGROUND_FOCUS_RETRY_DELAYS)


def test_retry_step_semantics():
    print("[4] _next_step_after_failure 对 retry_step 的语义（拒点分支复用它）")
    logger = logging.getLogger("GameAutomation.click_guard_spec_test")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    step = {
        "name": "进入脱机",
        "action": "click_template",
        "target_text": "进入脱机",
        "on_fail": "retry_step",
        "max_attempts": 3,
    }
    spec = ffr._parse_step_spec(
        step, {}, "XM", 1, 0,
        flow_ocr_match_mode="", flow_ocr_debug=False, flow_enable_ocr=True,
    )
    attempts = {}
    seq = [
        ffr._next_step_after_failure(spec, logger, "XM", attempts, reason="点击防护拒点")
        for _ in range(4)
    ]
    check("retry_step 重试当前步骤（不是回退上一步）", seq[:3] == [1, 1, 1], seq)
    check("max_attempts=3 用尽后返回 None", seq[3] is None, seq)


def _fake_flow_cfg():
    return {
        "enabled": True,
        "window_title_keywords": ["xm seer"],
        "window_wait_sec": 1,
        "startup_wait_sec": 0,
        "close_process_on_finish": False,
        "close_process_on_fail": False,
        "steps": [
            {
                "name": "进入脱机",
                "action": "click_template",
                "target_text": "进入脱机",
                "enable_ocr_fallback": True,
                "on_fail": "retry_step",
                "max_attempts": 3,
            }
        ],
    }


def test_run_flow_retries_refusal():
    print("[5] run_flow 拒点走重试链，耗尽后补取证（XM #1108 形态）")
    logger = logging.getLogger("GameAutomation.click_guard_run_flow_test")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    refusal = (
        "[XM] 步骤失败: 进入脱机（目标窗口不在前台或点击坐标被其他窗口占用，已拒绝点击）"
    )
    click_calls = []
    evidence = []
    located = ffr._StepLocateResult(
        center=(518, 283), match_method="template", hwnd=TARGET, pid=4242, local_region=None
    )

    def _fake_click(*_a, **_k):
        click_calls.append(1)
        # 与 _click_step_target 真实签名一致：(clicked, msg, hwnd, local_region)
        return False, refusal, TARGET, None

    with patch.object(ffr, "_load_flow_config", return_value=_fake_flow_cfg()), \
            patch.object(ffr, "_validate_flow_config", return_value=[]), \
            patch.object(ffr, "_clear_parked_failsafe_cursor", lambda _l: None), \
            patch.object(ffr, "_resolve_exe_path", return_value="C:/fake/xm.exe"), \
            patch.object(ffr, "_resolve_shortcut_target", side_effect=lambda p: p), \
            patch.object(ffr, "_launch_maybe_elevated", return_value=4242), \
            patch.object(ffr, "_log_script_version", lambda *a, **k: None), \
            patch.object(ffr, "_sleep_interruptible", return_value=True), \
            patch.object(ffr, "_wait_window_for_flow", return_value=(TARGET, 4242)), \
            patch.object(ffr, "_uipi_block_reason", return_value=""), \
            patch.object(ffr, "_refresh_flow_window", return_value=TARGET), \
            patch.object(ffr, "_recover_flow_window", return_value=(TARGET, 4242)), \
            patch.object(ffr, "_dismiss_external_popups", lambda *a, **k: None), \
            patch.object(ffr, "_locate_step_target", return_value=located), \
            patch.object(ffr, "_click_step_target", side_effect=_fake_click), \
            patch.object(ffr, "_focus_window", lambda _h: None), \
            patch.object(ffr, "_collect_failure_evidence",
                         side_effect=lambda **kw: evidence.append(kw)), \
            patch.object(ffr, "close_flow_processes", lambda *a, **k: None):
        ok, msg = ffr.run_flow(logger, "XM_FAKE")

    check("流程返回 False", ok is False, ok)
    check("重试链生效：点击尝试 max_attempts+1 = 4 次", len(click_calls) == 4, len(click_calls))
    check("耗尽后补采一次取证帧", len(evidence) == 1, len(evidence))
    check("取证 error 是真实拒点原因",
          evidence and "已拒绝点击" in str(evidence[0].get("error", "")),
          evidence[0].get("error") if evidence else "未取证")
    check("取证带上重试次数与上限",
          evidence and evidence[0].get("retry_count") == 4
          and evidence[0].get("max_attempts") == 3,
          evidence[0] if evidence else "未取证")
    check("最终文案仍是拒点原因（不吞成「未匹配模板」）", "已拒绝点击" in msg, msg)


def _result(app_key, *, state="failed", stop=False):
    return tbr.TaskAppResult(
        app_key=app_key,
        script_choice=None,
        effective_script_choice=None,
        display_name=app_key,
        script_name="",
        label=app_key,
        success=(state == "success"),
        message="",
        duration=1,
        time_str="00:00",
        state=state,
        should_stop_batch=stop,
    )


def test_select_retry_candidates():
    print("[6] _select_retry_candidates：standalone 入选、skipped/熔断不入选")
    results = [
        _result("XMFlow"),                      # standalone 失败 → 要重试（今天丢的就是它）
        _result("WoolFlow", state="skipped"),   # 整批更新跳过 → 不重试
        _result("GenshinImpact"),               # 常规游戏失败 → 重试
        _result("CJFlow", stop=True),           # FailSafe 熔断 → 不重试
        _result("InfinityNikki", state="success"),
    ]
    picked = [r.app_key for r in tbr._select_retry_candidates(results)]
    check("standalone 失败项入选统一重试", "XMFlow" in picked, picked)
    check("skipped（整批更新跳过）不重试", "WoolFlow" not in picked, picked)
    check("熔断项不重试", "CJFlow" not in picked, picked)
    check("成功项不入选", "InfinityNikki" not in picked, picked)
    check("入选集合精确等于 {XMFlow, GenshinImpact}", picked == ["XMFlow", "GenshinImpact"], picked)


def main():
    test_block_reason_process_name()
    test_click_recovers_from_jitter()
    test_click_still_fail_closed()
    test_retry_step_semantics()
    test_run_flow_retries_refusal()
    test_select_retry_candidates()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
