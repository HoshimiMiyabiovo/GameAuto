# -*- coding: utf-8 -*-
"""WorkBuddy 签到流程修复回归（2026-10-29）。

当天两次 WoolFlow 都报 WORKBUDDY ❌，实际是：
1. 点完「立即领取」后加油站页关闭，重新导航时模板把聊天侧栏的
   「做任务赢积分好礼」促销卡误认成菜单项，点了没反应；
2. 验证步找不到「今日已领取」→ 假失败；
3. 收尾逻辑只认 close_process_on_finish，WorkBuddy fail=false 仍被强杀
   （它是用户日常聊天软件，AGENTS 明确禁止）。

本套件锁定：
- 步骤1/5 使用头像固定区比例坐标，不再依赖会随用户头像变化的模板；
- 步骤2/6 改为纯 OCR 定位「Buddy加油站」（无模板、OCR 开启、失败回退上一步）；
- 2026-12-08 #693 后，步骤6 与「今日已领取」验证之间有「到达加油站页」确认步
  （OCR 等「每日可领/今日已领取」，未到 retry_prev 重新导航）；
- WORKBUDDY / QODER 的 close_process_on_finish/fail 均为 false；
- _close_wool_flow 成功看 finish、失败看 fail，尊重配置。
"""

import json
import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _load(name):
    return json.loads((PROJECT_ROOT / name).read_text(encoding="utf-8"))


def test_config():
    print("[1] 流程配置：头像等待 + 菜单气泡点击 + 日志核验、不关闭软件")
    for name in ("flow_configs.example.json", "flow_configs.json"):
        path = PROJECT_ROOT / name
        if not path.is_file():
            continue
        cfg = _load(name)
        wb = cfg.get("WORKBUDDY") or {}
        steps = wb.get("steps") or []
        check(f"{name} WORKBUDDY 5 步", len(steps) == 5, len(steps))
        if len(steps) != 5:
            continue
        s_ready, s_avatar, s_auto, s_bubble, s_verify = steps
        check(f"{name} 步骤1 先等 App 签到状态就绪（日志 pattern，可选）",
              s_ready.get("action") == "wait_for_log" and bool(s_ready.get("pattern"))
              and s_ready.get("optional_if_missing") is True,
              (s_ready.get("action"), s_ready.get("pattern"), s_ready.get("optional_if_missing")))
        check(f"{name} 步骤2 使用固定头像坐标", s_avatar.get("action") == "click_fixed",
              s_avatar.get("action"))
        check(f"{name} 步骤2 不再依赖头像模板", not s_avatar.get("template"), s_avatar.get("template"))
        try:
            point = (round(1920 * float(s_avatar["x_frac"])), round(1035 * float(s_avatar["y_frac"])))
        except (KeyError, TypeError, ValueError):
            point = None
        check(f"{name} 步骤2 坐标锚定 (43,1006)", point == (43, 1006), point)
        check(f"{name} 步骤2 点前等 App 状态回填", float(s_avatar.get("focus_settle_sec") or 0) >= 1.0,
              s_avatar.get("focus_settle_sec"))
        check(f"{name} 步骤3 以 App 日志确认自动领取",
              s_auto.get("action") == "wait_for_log" and s_auto.get("source") == "WORKBUDDY",
              (s_auto.get("action"), s_auto.get("source")))
        check(f"{name} 步骤3 未领到先重新点头像", s_auto.get("on_fail") == "retry_prev",
              s_auto.get("on_fail"))
        check(f"{name} 步骤4 点菜单气泡的立即领取", s_bubble.get("action") == "click_template",
              s_bubble.get("action"))
        check(f"{name} 步骤4 限定头像菜单区域",
              s_bubble.get("ocr_region_frac") == [0.0, 0.38, 0.42, 0.8],
              s_bubble.get("ocr_region_frac"))
        check(f"{name} 步骤4 点击前复核目标仍在", s_bubble.get("click_guard_missing_texts") == ["立即领取"],
              s_bubble.get("click_guard_missing_texts"))
        check(f"{name} 步骤4 可选（App 自领成功即跳过）", s_bubble.get("optional_if_missing") is True)
        check(f"{name} 步骤5 非 optional 日志验证步",
              s_verify.get("action") == "wait_for_log" and not s_verify.get("optional_if_missing"),
              (s_verify.get("action"), s_verify.get("optional_if_missing")))
        check(f"{name} 步骤5 只看气泡点击之后的日志",
              s_verify.get("since_step") == "点击菜单Buddy加油站气泡的立即领取",
              s_verify.get("since_step"))
        qoder = cfg.get("QODER") or {}
        if name.endswith("example.json"):
            # 共享示例保持安全默认；本地配置由用户自己勾选，不强制
            check(f"{name} WORKBUDDY 默认不关", wb.get("close_process_on_finish") is False)
            check(f"{name} QODER 默认不关", qoder.get("close_process_on_finish") is False)
        else:
            check(f"{name} WORKBUDDY 关闭开关为布尔", isinstance(wb.get("close_process_on_finish"), bool))
            check(f"{name} QODER 关闭开关为布尔", isinstance(qoder.get("close_process_on_finish"), bool))


def test_fixed_click_point():
    print("[2] 固定坐标：窗口比例换算 + run_flow 接线")
    orig = ffr._window_rect
    try:
        ffr._window_rect = lambda hwnd: (0, 0, 1920, 1035)
        step = {"x_frac": 43 / 1920, "y_frac": 1006 / 1035}
        check("1920x1035 回到历史点击点", ffr._fixed_click_point(1, step) == (43, 1006))
        ffr._window_rect = lambda hwnd: (100, 50, 2020, 1085)
        check("非零窗口原点不影响本地坐标", ffr._fixed_click_point(1, step) == (43, 1006))
        ffr._window_rect = lambda hwnd: (0, 0, 3840, 2070)
        check("分辨率变化按比例缩放", ffr._fixed_click_point(1, step) == (86, 2012))
        check("越界坐标拒绝点击", ffr._fixed_click_point(1, {"x_frac": 1.1, "y_frac": 0.5}) is None)
        check("缺失坐标拒绝点击", ffr._fixed_click_point(1, {"x_frac": 0.5}) is None)
    finally:
        ffr._window_rect = orig
    check("run_flow 接线 click_fixed", "click_fixed" in ffr.run_flow.__code__.co_consts)


def test_close_logic():
    print("[3] 收尾逻辑：成功看 finish、失败看 fail")
    calls = []
    logger = logging.getLogger("test_wool")
    orig = ffr.close_flow_processes
    ffr.close_flow_processes = lambda logger, key, process_names=None: calls.append(key)
    try:
        cfg_wb_keep = {"window_process_names": ["WorkBuddy.exe"], "close_process_on_finish": False, "close_process_on_fail": False}
        btr._close_wool_flow(logger, "WORKBUDDY", cfg_wb_keep, True)
        btr._close_wool_flow(logger, "WORKBUDDY", cfg_wb_keep, False)
        check("WorkBuddy 配置保留时不关", calls == [], calls)
        cfg_wb_close = {"window_process_names": ["WorkBuddy.exe"], "close_process_on_finish": True, "close_process_on_fail": False}
        btr._close_wool_flow(logger, "WORKBUDDY", cfg_wb_close, True)
        check("WorkBuddy 用户勾选关闭时执行关闭", calls == ["WORKBUDDY"], calls)
        calls.clear()

        cfg_mm = {"window_process_names": ["MiniMax.exe"], "close_process_on_finish": True, "close_process_on_fail": True}
        btr._close_wool_flow(logger, "MINIMAX", cfg_mm, True)
        btr._close_wool_flow(logger, "MINIMAX", cfg_mm, False)
        check("MiniMax 成功/失败都关闭", calls == ["MINIMAX", "MINIMAX"], calls)
        calls.clear()

        cfg_q = {"window_process_names": ["Qoder.exe"], "close_process_on_finish": False, "close_process_on_fail": False}
        btr._close_wool_flow(logger, "QODER", cfg_q, True)
        check("Qoder 配置保留时不关", calls == [], calls)
        cfg_q_close = {"window_process_names": ["Qoder.exe"], "close_process_on_finish": True, "close_process_on_fail": False}
        btr._close_wool_flow(logger, "QODER", cfg_q_close, True)
        check("Qoder 用户勾选关闭时执行关闭", calls == ["QODER"], calls)
        calls.clear()

        cfg_only_fail = {"window_process_names": ["X.exe"], "close_process_on_finish": True, "close_process_on_fail": False}
        btr._close_wool_flow(logger, "X", cfg_only_fail, False)
        check("失败且 fail=false 不关闭", calls == [], calls)
        btr._close_wool_flow(logger, "X", cfg_only_fail, True)
        check("成功且 finish=true 关闭", calls == ["X"], calls)
    finally:
        ffr.close_flow_processes = orig


def main():
    test_config()
    test_fixed_click_point()
    test_close_logic()
    src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "background_template_runner.py").read_text(encoding="utf-8")
    check("调用方把 ok 传给收尾", "_close_wool_flow(logger, flow_key, cfg, ok)" in src)
    runner_src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "foreground_flow_runner.py").read_text(encoding="utf-8")
    check("run_flow 不再硬拦截关闭开关", "PROTECTED_CLOSE_FLOWS" not in runner_src)
    bridge_src = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "bridge.py").read_text(encoding="utf-8")
    check("GUI 允许用户勾选关闭", "拒绝开启受保护软件的自动关闭" not in bridge_src)
    qml = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "views" / "WoolView.qml").read_text(encoding="utf-8")
    check("QML 开关可用", "受保护（不自动关闭）" not in qml and "saveWoolFlowCloseOnFinish" in qml)
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
