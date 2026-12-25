# -*- coding: utf-8 -*-
"""AutoClaw 每日打开即关闭回归（2026-12-21）。

背景：用户要求把 AutoClaw（智谱 AI 桌面端，`F:\\Program Files\\autoclaw\\AutoClaw2\\
AutoClaw2.exe`）并入薅羊毛一条龙，口径「**每天打开 5s 关闭即可**」；界面左下角
那张「VIP 升级会员 / 每日签到 400 积分」卡用户明确不点，所以本流程是纯开合型
（无领取动作）。实机取证：Electron 应用（FileVersion 2.8.3.627 / chromium 44.7.0），
进程名 `AutoClaw2.exe`（实测 6 个进程），主窗类名 `Chrome_WidgetWin_1`、标题
`AutoClaw`、1936×1048 @(-8,-8)，用户收进托盘时可见性 false；界面常驻锚点
「新建任务 / 定时任务 / 远程控制」（左侧栏顶部，参考帧
`data/artifacts/ref_autoclaw_20261221.png`）。

本套件锁：
[1] 双份配置（example 必查；本地 flow_configs.json 存在才查镜像）：两步结构、
    第 1 步 wait_template 非 optional（它是本流程的强制结束成败判定，schema 要求
    wool_open_close_app 收尾前必须有非 optional 核验步）、末步 wool_open_close_app
    hold_sec=5、close_process_on_finish/fail 固定 false（防集合收尾按进程名批量
    误杀用户会话）、reuse_existing_window=true、窗口标题/进程名锚点；
    schema 校验零错误 + wool_required_verify_indices == [0, 1]；
[2] 接线锁：WOOL_FLOW_KEYS 末位是 AUTOCLAW（末位锁从 LINGXI 移交）、GUI/WebUI
    显示名 meta、内建动作登记、GUI 路径配置页有 flow_exe.AUTOCLAW 行、本机
    flow_exe_paths 已配（存在才校验路径真实存在）；
[3] 跨天口径（用户 2026-12-21 拍板「严格每天重新打开」）：复用今天 0 点前启动的
    实例必须判红（不伪造「今日已打开」），AUTOCLAW 不得进
    CLAIM_VERIFIED_REUSE_FLOWS；今天启动的复用实例只记账成功；
    本轮拉起的实例停留 5s（hold_sec 原样传进停留循环）后 WM_CLOSE 关闭；
[4] 关闭安全闸：宿主祖先进程 / 本轮启动前就存在的 pid / 存活超年龄闸 → 只记账
    不关闭；停留期间自行退出 → 不再发关闭。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\test_suites.py -q -k autoclaw
（经 tests/test_suites.py 子进程跑；直接文件调用有 stdout 包装 capture 老毛病）
"""

import io
import inspect
import json
import logging
import os
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.wool_app_session as was  # noqa: E402
from wool_config_contract import setup_wizard_flow_exe_checks  # noqa: E402

FAILURES = []

KEY = "AUTOCLAW"
STEP_NAMES = ["等待 AutoClaw 主界面", "打开即关闭"]
STEP_ACTIONS = ["wait_template", "wool_open_close_app"]


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _load_cfg(path: Path):
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _assert_flow_shape(cfg: dict, label: str) -> None:
    check(f"{label} 存在 {KEY} 流程", isinstance(cfg, dict))
    if not isinstance(cfg, dict):
        return
    check(f"{label} 已启用", bool(cfg.get("enabled", True)))
    check(f"{label} 窗口标题锚点含 AutoClaw",
          any("AutoClaw" in str(k) for k in cfg.get("window_title_keywords") or []),
          cfg.get("window_title_keywords"))
    check(f"{label} 进程名锚点含 AutoClaw2.exe",
          "AutoClaw2.exe" in (cfg.get("window_process_names") or []),
          cfg.get("window_process_names"))
    check(f"{label} 复用已开窗口（用户日常在用，不重拉第二实例）",
          bool(cfg.get("reuse_existing_window", False)))
    check(f"{label} close_process_on_finish=false（集合收尾按进程名批量清理会误杀用户会话）",
          cfg.get("close_process_on_finish") is False, cfg.get("close_process_on_finish"))
    check(f"{label} close_process_on_fail=false",
          cfg.get("close_process_on_fail") is False, cfg.get("close_process_on_fail"))

    steps = cfg.get("steps") or []
    check(f"{label} 两步结构", [s.get("name") for s in steps] == STEP_NAMES,
          [s.get("name") for s in steps])
    check(f"{label} 动作序列 = 等主界面 → 开合",
          [s.get("action") for s in steps] == STEP_ACTIONS,
          [s.get("action") for s in steps])
    if len(steps) != 2:
        return
    wait_step, close_step = steps
    check(f"{label} 第 1 步非 optional（它同时是强制结束成败判定）",
          not bool(wait_step.get("optional_if_missing", False)))
    check(f"{label} 第 1 步是界面核验（wait_template + 文字锚点）",
          wait_step.get("action") == "wait_template"
          and bool(wait_step.get("target_text")), wait_step.get("target_text"))
    check(f"{label} 第 1 步锚点含「新建任务」（左侧栏常驻项，实机参考帧）",
          "新建任务" in (wait_step.get("target_text") or []), wait_step.get("target_text"))
    check(f"{label} 末步 hold_sec=5（用户口径「打开5s关闭」）",
          close_step.get("hold_sec") == 5, close_step.get("hold_sec"))
    check(f"{label} 末步优雅关闭（WM_CLOSE 优先，超时才强杀）",
          bool(close_step.get("graceful_close", True)) and int(close_step.get("close_timeout_sec", 0)) > 0,
          (close_step.get("graceful_close"), close_step.get("close_timeout_sec")))


def test_configs():
    print("[1] 双份配置结构 + schema 强制结束判定")
    example = _load_cfg(PROJECT_ROOT / "flow_configs.example.json")
    check("flow_configs.example.json 可解析", isinstance(example, dict))
    if isinstance(example, dict):
        _assert_flow_shape(example.get(KEY), "example")
        errs = schema.errors(schema.validate_flow_config(example[KEY], KEY, check_templates=False))
        check("example 配置零校验错误", errs == [], errs)
        check("example 强制终验步 = [第1步核验, 末步开合]",
              schema.wool_required_verify_indices(example[KEY], KEY) == [0, 1],
              schema.wool_required_verify_indices(example[KEY], KEY))

    live_path = PROJECT_ROOT / "flow_configs.json"
    if live_path.exists():
        live = _load_cfg(live_path)
        if isinstance(live, dict) and KEY in live:
            _assert_flow_shape(live.get(KEY), "本机")
            errs = schema.errors(schema.validate_flow_config(live[KEY], KEY, check_templates=False))
            check("本机配置零校验错误", errs == [], errs)
            if isinstance(example, dict) and KEY in example:
                check("本机与 example 的 AUTOCLAW 一致", live[KEY] == example[KEY])
        else:
            check("本机 flow_configs.json 已接入 AUTOCLAW", False, "缺少 AUTOCLAW 段")
    else:
        print("  SKIP 本机 flow_configs.json 不存在，只查 example")

    # 反例：去掉前置核验步（只剩开合）必须被 schema 拦住，否则就是「打开失败也报绿」
    bad = {
        "enabled": True,
        "window_title_keywords": ["AutoClaw"],
        "steps": [{"name": "打开即关闭", "action": "wool_open_close_app"}],
    }
    check("纯开合（无核验步）被 schema 拦截",
          len(schema.errors(schema.validate_flow_config(bad, KEY, check_templates=False))) == 1,
          schema.errors(schema.validate_flow_config(bad, KEY, check_templates=False)))

    bad_opt = json.loads(json.dumps(example[KEY])) if isinstance(example, dict) else None
    if bad_opt:
        bad_opt["steps"][0]["optional_if_missing"] = True
        check("核验步改成 optional 被拦截（不允许跳过）",
              len(schema.errors(schema.validate_flow_config(bad_opt, KEY, check_templates=False))) == 1,
              schema.errors(schema.validate_flow_config(bad_opt, KEY, check_templates=False)))


def test_wiring():
    print("[2] 接线锁：WOOL_FLOW_KEYS / 显示名 meta / 向导页 / 路径映射")
    check(f"WOOL_FLOW_KEYS 含 {KEY}", KEY in btr.WOOL_FLOW_KEYS, btr.WOOL_FLOW_KEYS)
    check("WOOL_FLOW_KEYS 中 AUTOCLAW 在 SCNET 之前（2026-12-25 SCNET 接入后让出末位，末位锁移交 scnet 套件）",
          "SCNET" in btr.WOOL_FLOW_KEYS
          and btr.WOOL_FLOW_KEYS.index(KEY) < btr.WOOL_FLOW_KEYS.index("SCNET"),
          btr.WOOL_FLOW_KEYS)
    check("schema 与 runner 同源", list(schema.WOOL_FLOW_KEYS) == list(btr.WOOL_FLOW_KEYS))

    from game_auto.ui.bridge_views.automation import AutomationView

    check("GUI _WOOL_FLOW_META 含 AUTOCLAW",
          AutomationView._WOOL_FLOW_META.get(KEY) == "AutoClaw 每日打开",
          AutomationView._WOOL_FLOW_META.get(KEY))
    webui_src = (PROJECT_ROOT / "src/game_auto/ui/webui/api/wool.py").read_text(encoding="utf-8")
    check("WebUI meta 含 AUTOCLAW", '"AUTOCLAW"' in webui_src)
    check("内建动作 wool_open_close_app 已登记", "wool_open_close_app" in ffr._BUILTIN_ACTIONS)
    check("GUI 路径配置页有 AUTOCLAW 行",
          "flow_exe.AUTOCLAW" in (PROJECT_ROOT / "src/game_auto/ui/bridge_views/setup.py").read_text(encoding="utf-8"))
    for text, ok in setup_wizard_flow_exe_checks(PROJECT_ROOT, btr.WOOL_FLOW_KEYS):
        check(text, ok)

    for app_cfg_path in (PROJECT_ROOT / "data" / "app_config.json", PROJECT_ROOT / "app_config.json"):
        if not app_cfg_path.exists():
            continue
        app_cfg = json.loads(app_cfg_path.read_text(encoding="utf-8"))
        exe = str((app_cfg.get("flow_exe_paths") or {}).get(KEY) or "")
        check(f"flow_exe_paths.AUTOCLAW 已配（{app_cfg_path.name}）", bool(exe), exe)
        if exe:
            check("AutoClaw2.exe 路径实际存在", os.path.exists(exe), exe)
        break


def _logger():
    log = logging.getLogger("GameAutomation.test_autoclaw")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def _run_once(**kwargs):
    """用桩替换真实关闭动作，只观察 open_close_app_once 的决策。"""
    calls = {"graceful": 0, "force": 0, "hold": None}
    ancestor = kwargs.pop("ancestor", False)
    age = kwargs.pop("age", 30.0)
    started_before = kwargs.pop("started_before", False)
    created_before_today = kwargs.pop("created_before_today", False)
    alive_after_close = kwargs.pop("alive_after_close", True)
    held_exit = kwargs.pop("held_exit", True)
    defaults = dict(
        logger=_logger(),
        flow_key=KEY,
        hwnd=1234,
        pid=4321,
        reused_window=False,
        launched_after=0.0,
        step={"hold_sec": 5, "close_timeout_sec": 20, "max_process_age_sec": 600},
    )
    defaults.update(kwargs)

    def fake_sleep(sec, pid, stop_check=None):
        calls["hold"] = float(sec)
        return held_exit

    with patch.object(was, "_request_graceful_close",
                      lambda *a, **k: calls.__setitem__("graceful", calls["graceful"] + 1) or True), \
            patch.object(was, "_force_close_tree",
                         lambda *a, **k: calls.__setitem__("force", calls["force"] + 1) or True), \
            patch.object(was, "_sleep_watch", fake_sleep), \
            patch.object(was, "_process_alive", lambda pid: alive_after_close), \
            patch.object(was, "_process_age_sec", lambda pid: age), \
            patch.object(was, "_pid_is_self_ancestor", lambda pid: ancestor), \
            patch.object(was, "_process_started_before", lambda pid, ts: started_before), \
            patch.object(was, "_created_before_today", lambda pid: created_before_today):
        ok, msg = was.open_close_app_once(**defaults)
    return ok, msg, calls


def test_strict_daily_reopen():
    print("[3] 跨天口径（严格每天重新打开）+ 5s 停留")
    check("AUTOCLAW 不在 CLAIM_VERIFIED_REUSE_FLOWS（没有领取核验步，不能给跨天复用开绿灯）",
          KEY not in was.CLAIM_VERIFIED_REUSE_FLOWS, sorted(was.CLAIM_VERIFIED_REUSE_FLOWS))

    ok, msg, calls = _run_once(reused_window=True, created_before_today=True)
    check("复用昨天启动的实例 → 判红（今天没重新打开，不伪造成功）", ok is False, (ok, msg))
    check("判红说明写明「跨天未重启」", "跨天未重启" in msg, msg)
    check("判红时零关闭动作（绝不打断用户会话）",
          calls == {"graceful": 0, "force": 0, "hold": None}, calls)

    ok, msg, calls = _run_once(reused_window=True, created_before_today=False)
    check("复用今天启动的实例 → 记成功且不关闭",
          ok is True and calls == {"graceful": 0, "force": 0, "hold": None}, (msg, calls))
    check("说明写明无需打开", "无需打开" in msg, msg)

    ok, msg, calls = _run_once(launched_after=1000.0)
    check("本轮拉起的实例 → 停留 5s 后 WM_CLOSE 关闭",
          ok is True and calls["graceful"] == 1 and calls["hold"] == 5.0, (msg, calls))
    check("成功说明写明已打开（关闭兜底时如实写「关闭未完成」）",
          "已打开" in msg, msg)


def test_close_safety_gates():
    print("[4] 关闭安全闸")
    ok, msg, calls = _run_once(ancestor=True)
    check("目标是宿主祖先进程 → 成功且不关闭",
          ok is True and calls == {"graceful": 0, "force": 0, "hold": None}, (msg, calls))
    check("宿主拦截留了可读说明", "宿主" in msg, msg)

    ok, msg, calls = _run_once(started_before=True, launched_after=1000.0)
    check("pid 在本轮启动前就存在（单实例交接/陈旧窗口）→ 不关闭",
          ok is True and calls == {"graceful": 0, "force": 0, "hold": None}, (msg, calls))
    check("说明写明既有实例", "既有实例" in msg, msg)

    ok, msg, calls = _run_once(age=3600.0)
    check("存活超过年龄闸 → 不关闭",
          ok is True and calls == {"graceful": 0, "force": 0, "hold": None}, (msg, calls))

    ok, msg, calls = _run_once(alive_after_close=False)
    check("WM_CLOSE 后进程已退出 → 不做强制结束",
          ok is True and calls["graceful"] == 1 and calls["force"] == 0, (msg, calls))

    ok, msg, calls = _run_once(held_exit=False)
    check("停留期间自行退出 → 成功且不再发关闭",
          ok is True and calls == {"graceful": 0, "force": 0, "hold": 5.0}, (msg, calls))

    ok, msg, calls = _run_once(pid=None)
    check("没有进程句柄 → 失败（不假装成功）", ok is False, msg)

    ok, msg, calls = _run_once(launched_after=1000.0, stop_check=lambda: True)
    check("停留中收到停止请求 → 失败且不关闭",
          ok is False and calls["graceful"] == 0, (ok, msg, calls))


def test_dispatch_passes_params():
    print("[5] 接线行为：_dispatch_step_action 透传 hwnd/pid/launched_after")
    captured = {}

    def fake(*args, **kwargs):
        captured.update(kwargs)
        return True, "ok"

    with patch.object(was, "open_close_app_once", fake):
        ok, _msg, _hwnd, _pid = ffr._dispatch_step_action(
            logger=_logger(),
            flow_key=KEY,
            step={"hold_sec": 5},
            name="打开即关闭",
            step_no=2,
            action="wool_open_close_app",
            hwnd=1234,
            pid=4321,
            scales=[1.0],
            confidences=[0.9],
            stop_check=None,
            reused_window=False,
            launched_after=12345.0,
        )
    check("dispatch 执行成功", ok is True)
    check("launched_after 原样透传", captured.get("launched_after") == 12345.0, captured)
    check("hwnd/pid 透传", captured.get("hwnd") == 1234 and captured.get("pid") == 4321, captured)
    check("open_close_app_once 签名含 launched_after",
          "launched_after" in inspect.signature(was.open_close_app_once).parameters)


def main():
    test_configs()
    test_wiring()
    test_strict_daily_reopen()
    test_close_safety_gates()
    test_dispatch_passes_params()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
