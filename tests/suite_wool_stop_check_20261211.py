# -*- coding: utf-8 -*-
"""薅羊毛集合停止链路回归（2026-12-11）。

背景（12-11 实跑事故）：用户点「停止」后，集合把 MINIMAX/WORKBUDDY 跑完还拉起了
TRAE；auto_runner.log 里 20:05:56–20:08:56 打了近两百条
`[Bridge] 用户请求停止任务`，而整条 wool 链路没有任何代码读这个标志：
- run_wool_flow_background 的 for 循环不检查停止，子流程一个接一个往下拉；
- 循环内 run_flow(logger, flow_key) 不传 stop_check，子流程内部
  （启动等待/窗口等待/步骤搜索）也永远感知不到停止。

修复后的合约（本套件锁定）：
[1] stop_check 首轮即 True：一个子流程都不启动，返回 False + 「⏹ 未执行（用户停止）」；
[2] 跑完第一个子流程后停止：后续不再启动，已跑完的结果保留在汇总消息里；
[3] stop_check 逐层透传到 run_flow（子流程内部的中断收口靠它）；
[4] stop_check=None 与旧调用完全兼容：照常跑完整个集合；
[5] 停止消息不会被 is_updating_skip 误判成「客户端更新中」跳过类。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_wool_stop_check_20261211.py -q
"""

import io
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()

# 羊毛账本隔离（2026-12-13）：run_wool_flow_background 会就地落生产账本，
# 不隔离时 pytest 会把 data/cache/wool_daily_state.json 写脏（17:41:47 实锤）。
from isolate_wool_state import install as _install_wool_state  # noqa: E402

_install_wool_state()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
from game_auto.runtime.skip_signals import updating_skip_reason  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  → {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _wool_env(flow_keys, run_flow_side):
    """统一打桩：预热/收尾/流程配置全部替换，run_flow 用注入的行为。

    run_flow_side(calls) 按已执行次数决定返回值，用于模拟「跑到一半用户点停止」。
    返回捕获到的 run_flow kwargs 列表，供断言透传。
    """
    calls = []

    def _fake_run_flow(logger, flow_key, stop_check=None, **kwargs):
        idx = len(calls)
        calls.append({"flow_key": flow_key, "stop_check": stop_check})
        return run_flow_side(idx, flow_key, stop_check)

    def _fake_cfg(key):
        return {"enabled": True}

    return calls, _fake_run_flow, _fake_cfg


def test_stop_before_first_flow():
    print("[1] 集合启动前已请求停止：一个子流程都不启动")
    lg = btr.LOGGER
    calls, fake_run, fake_cfg = _wool_env(
        ["MINIMAX", "WORKBUDDY"], lambda idx, key, sc: (True, "ok")
    )
    with patch.object(btr, "_start_ocr_warmup", return_value=None), \
            patch.object(btr, "run_flow", side_effect=fake_run), \
            patch("game_auto.runtime.foreground_flow_runner._load_flow_config", side_effect=fake_cfg), \
            patch.object(btr, "_close_wool_flow", return_value=False):
        ok, msg = btr.run_wool_flow_background(
            lg, ["MINIMAX", "WORKBUDDY"], stop_check=lambda: True
        )
    check("run_flow 零次调用", len(calls) == 0, calls)
    check("整体不算成功", ok is False, msg)
    check("消息含未执行标记", "MINIMAX ⏹ 未执行（用户停止）" in msg, msg)


def test_stop_after_first_flow():
    print("[2] 第一个子流程后停止：后续不再启动，已跑完结果保留")
    lg = btr.LOGGER
    # 模拟用户在第一个子流程结束后点停止：run_flow 执行一次即把标志置位
    flag = {"stopped": False}

    def _stop_after_first(idx, key, sc):
        if idx == 0:
            flag["stopped"] = True
        return True, "ok"

    calls, fake_run, fake_cfg = _wool_env(
        ["MINIMAX", "WORKBUDDY", "TRAE"], _stop_after_first
    )
    with patch.object(btr, "_start_ocr_warmup", return_value=None), \
            patch.object(btr, "run_flow", side_effect=fake_run), \
            patch("game_auto.runtime.foreground_flow_runner._load_flow_config", side_effect=fake_cfg), \
            patch.object(btr, "_close_wool_flow", return_value=False):
        ok, msg = btr.run_wool_flow_background(
            lg,
            ["MINIMAX", "WORKBUDDY", "TRAE"],
            stop_check=lambda: flag["stopped"],
        )
    check("run_flow 只执行到断点前一项", len(calls) == 1, calls)
    check("断点是 WORKBUDDY", calls and calls[0]["flow_key"] == "MINIMAX", calls)
    check("整体不算成功", ok is False, msg)
    check("已跑完项保留 ✅", "MINIMAX ✅" in msg, msg)
    check("断点项标未执行", "WORKBUDDY ⏹ 未执行（用户停止）" in msg, msg)
    check("后续项未出现在消息", "TRAE" not in msg, msg)


def test_stop_check_passthrough():
    print("[3] stop_check 逐层透传给 run_flow")
    lg = btr.LOGGER
    captured = []
    with patch.object(btr, "_start_ocr_warmup", return_value=None), \
            patch.object(
                btr, "run_flow",
                side_effect=lambda logger, key, stop_check=None, **kw: (
                    captured.append({"key": key, "stop_check": stop_check}) or (True, "ok")
                ),
            ), \
            patch("game_auto.runtime.foreground_flow_runner._load_flow_config",
                  return_value={"enabled": True}), \
            patch.object(btr, "_close_wool_flow", return_value=False):
        sentinel = lambda: False  # noqa: E731
        btr.run_wool_flow_background(
            lg, ["MINIMAX", "WORKBUDDY"], stop_check=sentinel
        )
    check("每个子流程都收到 stop_check 回调", all(c["stop_check"] is sentinel for c in captured), captured)
    check("run_flow 按顺序执行两个子流程", [c["key"] for c in captured] == ["MINIMAX", "WORKBUDDY"], captured)


def test_none_stop_check_compat():
    print("[4] stop_check=None 与旧调用兼容")
    lg = btr.LOGGER
    calls, fake_run, fake_cfg = _wool_env(
        ["MINIMAX", "WORKBUDDY"], lambda idx, key, sc: (True, "ok")
    )
    with patch.object(btr, "_start_ocr_warmup", return_value=None), \
            patch.object(btr, "run_flow", side_effect=fake_run), \
            patch("game_auto.runtime.foreground_flow_runner._load_flow_config", side_effect=fake_cfg), \
            patch.object(btr, "_close_wool_flow", return_value=False):
        ok, msg = btr.run_wool_flow_background(lg, ["MINIMAX", "WORKBUDDY"])
    check("全集跑完", len(calls) == 2, calls)
    check("全部成功", ok is True and msg.count("✅") == 2, msg)


def test_stop_message_not_updating_skip():
    print("[5] 停止消息不被误判为「客户端更新中」")
    reason = updating_skip_reason("WORKBUDDY ⏹ 未执行（用户停止）")
    check("updating_skip_reason 返回空串", reason == "", reason)
    ok_msg = "MINIMAX ✅ WORKBUDDY ⏹ 未执行（用户停止）"
    check("聚合消息同样不误判", updating_skip_reason(ok_msg) == "", ok_msg)


def main():
    test_stop_before_first_flow()
    test_stop_after_first_flow()
    test_stop_check_passthrough()
    test_none_stop_check_compat()
    test_stop_message_not_updating_skip()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
