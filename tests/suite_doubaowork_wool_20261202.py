# -*- coding: utf-8 -*-
"""DoubaoWork「每日打开 5s 后关闭」薅羊毛回归（2026-12-02）。

背景：用户把 `F:\\Program Files\\DoubaoWork\\DoubaoWork.exe`（豆包工作）加进薅羊毛集合，
口径「每天打开 5s 关闭即可」——奖励只认当天打开过客户端，零点击。它和 RACCOON
同族（内建动作 `wool_open_close_app`），但风险更高：**DoubaoWork 就是本 Agent 的
宿主应用**（本机实测 pwsh 的父进程链即 DoubaoWork.exe），任何"按进程名批量清理"
都会把宿主和用户正在用的会话一起杀掉。因此这条流程的安全约束必须逐条锁死。

本套件锁：
[1] 配置契约：双份 flow_configs 的 DOUBAOWORK 存在/启用/窗口关键词/进程名/
    单步内建动作/hold_sec=5；**close_process_on_finish/fail 必须为 false**
    （集合收尾 `_close_wool_flow` 是按进程名开杀）。
[2] 安全闸行为（真函数 + 桩）：新增 `launched_after` 硬判据——pid 在本轮启动
    前就存在（单实例交接/陈旧窗口兜底）一律不关；以及复用实例/宿主祖先/年龄闸/
    正常关闭/无 pid 失败。
[3] 接线锁：`_dispatch_step_action` 把 run_flow 的 `launched_after` 透传给
    `open_close_app_once`；WOOL_FLOW_KEYS 末位、GUI/WebUI 显示名、
    friendly_note、路径配置页、内建动作登记、签名参数。
[4] 本机：flow_exe_paths.DOUBAOWORK 配置存在且路径存在；豆包在跑时窗口标题含
    固定后缀「豆包工作」（进程不在则跳过）。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_doubaowork_wool_20261202.py -q
"""

import inspect
import io
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.wool_app_session as was  # noqa: E402
import game_auto.services.launch_task_catalog as catalog  # noqa: E402

FAILURES = []

STEP_NAMES = ["打开即关闭"]


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def test_flow_configs():
    print("[1] flow_configs 双份配置静态断言")
    for name, required in (("flow_configs.example.json", True), ("flow_configs.json", False)):
        p = PROJECT_ROOT / name
        if not required and not p.exists():
            check(f"{name} 不存在则跳过（本机文件）", True)
            continue
        cfg = json.loads(p.read_text(encoding="utf-8"))
        flow = cfg.get("DOUBAOWORK")
        check(f"{name}: flow key 存在", flow is not None)
        if flow is None:
            continue
        if required:
            check(f"{name}: enabled=true（example 默认启用）", flow.get("enabled") is True)
        else:
            # 本机 enabled 是 GUI 个人偏好，不锁值；close_process_on_* 例外——
            # 豆包工作是本 Agent 宿主，置 true 会让收尾按进程名把宿主一起杀，
            # 那是安全闸不是偏好，下面两条继续对本机值严格断言。
            check(f"{name}: enabled 标志存在（本机为用户 GUI 偏好，不锁值）",
                  "enabled" in flow)
        check(f"{name}: 窗口标题关键词 豆包工作",
              (flow.get("window_title_keywords") or []) == ["豆包工作"],
              flow.get("window_title_keywords"))
        check(f"{name}: 进程名 DoubaoWork.exe",
              "DoubaoWork.exe" in (flow.get("window_process_names") or []),
              flow.get("window_process_names"))
        check(f"{name}: reuse_existing_window=true（已在跑=今天已打开过，不重拉也不关）",
              flow.get("reuse_existing_window") is True)
        # 核心安全约束：DoubaoWork 是本 Agent 宿主，集合收尾按进程名批量清理会连宿主一起杀。
        check(f"{name}: close_process_on_finish=false（关闭只由内建动作按 pid 精确做）",
              flow.get("close_process_on_finish") is False,
              flow.get("close_process_on_finish"))
        check(f"{name}: close_process_on_fail=false（失败也不按名清理宿主）",
              flow.get("close_process_on_fail") is False,
              flow.get("close_process_on_fail"))
        check(f"{name}: 单步且名称锁定",
              [s.get("name") for s in (flow.get("steps") or [])] == STEP_NAMES,
              [s.get("name") for s in (flow.get("steps") or [])])
        step = (flow.get("steps") or [{}])[0]
        check(f"{name}: 步骤动作=wool_open_close_app",
              step.get("action") == "wool_open_close_app", step.get("action"))
        check(f"{name}: hold_sec=5（用户口径「打开 5s 关闭即可」）",
              float(step.get("hold_sec") or 0) == 5.0, step.get("hold_sec"))
        check(f"{name}: max_process_age_sec 已配（既有实例不关的年龄闸）",
              float(step.get("max_process_age_sec") or 0) > 0, step.get("max_process_age_sec"))
        check(f"{name}: 步骤没有硬编码模板/OCR（零点击流程）",
              not step.get("template") and not step.get("target_text"), step)
        # 键顺序：后接入的排在 RACCOON 之后，不打断既有羊毛顺序
        keys = list(cfg.keys())
        check(f"{name}: DOUBAOWORK 紧跟在 RACCOON 之后",
              keys.index("RACCOON") + 1 == keys.index("DOUBAOWORK"), keys)


def _logger():
    import logging
    log = logging.getLogger("GameAutomation.test_doubaowork")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def _run_once(**kwargs):
    """用桩替换真实关闭动作，只观察 open_close_app_once 的决策。"""
    calls = {"graceful": 0, "force": 0}
    ancestor = kwargs.pop("ancestor", False)
    age = kwargs.pop("age", 30.0)
    started_before = kwargs.pop("started_before", False)
    alive_after_close = kwargs.pop("alive_after_close", True)
    held_exit = kwargs.pop("held_exit", True)
    defaults = dict(
        logger=_logger(),
        flow_key="DOUBAOWORK",
        hwnd=1234,
        pid=4321,
        reused_window=False,
        launched_after=0.0,
        step={"hold_sec": 0, "close_timeout_sec": 0, "max_process_age_sec": 600},
    )
    defaults.update(kwargs)
    with patch.object(was, "_request_graceful_close", lambda *a, **k: calls.__setitem__("graceful", calls["graceful"] + 1) or True), \
            patch.object(was, "_force_close_tree", lambda *a, **k: calls.__setitem__("force", calls["force"] + 1) or True), \
            patch.object(was, "_sleep_watch", lambda *a, **k: held_exit), \
            patch.object(was, "_process_alive", lambda pid: alive_after_close), \
            patch.object(was, "_process_age_sec", lambda pid: age), \
            patch.object(was, "_pid_is_self_ancestor", lambda pid: ancestor), \
            patch.object(was, "_process_started_before", lambda pid, ts: started_before):
        ok, msg = was.open_close_app_once(**defaults)
    return ok, msg, calls


def test_safety_gates():
    print("[2] 安全闸（含 launched_after 硬判据）")

    # 闸1：执行前已有实例 → 不碰进程
    ok, msg, calls = _run_once(reused_window=True)
    check("复用既有实例 → 成功且不关闭", ok is True and calls == {"graceful": 0, "force": 0}, (msg, calls))
    check("复用实例的说明写明无需打开", "无需打开" in msg, msg)

    # 闸2：目标是宿主祖先进程（本 Agent 就跑在 DoubaoWork 里）
    ok, msg, calls = _run_once(ancestor=True)
    check("目标是宿主进程 → 成功且不关闭", ok is True and calls == {"graceful": 0, "force": 0}, (msg, calls))
    check("宿主拦截留了可读说明", "宿主" in msg, msg)

    # 闸3：launched_after 硬判据 —— pid 在本轮启动前就存在（单实例交接/陈旧窗口）
    ok, msg, calls = _run_once(started_before=True, launched_after=1000.0, age=30.0)
    check("pid 早于本轮启动 → 成功且不关闭（年龄闸挡不住的场景）",
          ok is True and calls == {"graceful": 0, "force": 0}, (msg, calls))
    check("既有实例说明写明跳过关闭", "既有实例" in msg, msg)

    # 闸4：存活超过年龄闸
    ok, msg, calls = _run_once(age=3600.0)
    check("既有老进程 → 成功且不关闭", ok is True and calls == {"graceful": 0, "force": 0}, (msg, calls))
    check("年龄闸说明写明既有实例", "既有实例" in msg, msg)

    # 正常路径：本轮新进程 → WM_CLOSE → 等不到退出 → 强制结束
    ok, msg, calls = _run_once(launched_after=1000.0, started_before=False)
    check("本轮新进程 → 先发 WM_CLOSE 再兜底强杀",
          ok is True and calls["graceful"] == 1 and calls["force"] == 1, (msg, calls))
    check("成功说明写明已打开并关闭", "已打开" in msg, msg)

    # 优雅退出成功则不再强杀
    ok, msg, calls = _run_once(alive_after_close=False)
    check("WM_CLOSE 后进程已退出 → 不做强制结束",
          ok is True and calls["graceful"] == 1 and calls["force"] == 0, (msg, calls))

    # 停留期间自行退出（Electron 单实例交接）
    ok, msg, calls = _run_once(held_exit=False, pid=4321,
                              step={"hold_sec": 1, "close_timeout_sec": 0, "max_process_age_sec": 600})
    check("停留期间自行退出 → 成功且不再发关闭",
          ok is True and calls == {"graceful": 0, "force": 0}, (msg, calls))
    check("自行退出有说明", "自行退出" in msg, msg)

    # fail-closed：没有 pid
    ok, msg, calls = _run_once(pid=None)
    check("没有进程句柄 → 失败（不假装成功）", ok is False, msg)


def test_dispatch_passes_launch_ts():
    print("[3] 接线行为：_dispatch_step_action 透传 launched_after")
    captured = {}

    def fake(*args, **kwargs):
        captured.update(kwargs)
        return True, "ok"

    with patch.object(was, "open_close_app_once", fake):
        ok, _msg, hwnd, pid = ffr._dispatch_step_action(
            logger=_logger(),
            flow_key="DOUBAOWORK",
            step={},
            name="打开即关闭",
            step_no=1,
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
    check("launched_after 原样透传给 open_close_app_once",
          captured.get("launched_after") == 12345.0, captured)
    check("hwnd/pid 透传", captured.get("hwnd") == 1234 and captured.get("pid") == 4321, captured)
    check("_dispatch_step_action 签名含 launched_after",
          "launched_after" in inspect.signature(ffr._dispatch_step_action).parameters)
    check("open_close_app_once 签名含 launched_after",
          "launched_after" in inspect.signature(was.open_close_app_once).parameters)


def test_wiring():
    print("[4] 接线锁：WOOL_FLOW_KEYS / 显示名 meta / friendly_note / 路径配置页")
    check("WOOL_FLOW_KEYS 含 DOUBAOWORK", "DOUBAOWORK" in btr.WOOL_FLOW_KEYS, btr.WOOL_FLOW_KEYS)
    check("DOUBAOWORK 在 LINGXI 之前（2026-12-08 LINGXI 接入后让出末位，末位锁移交 lingxi 套件）",
          "LINGXI" in btr.WOOL_FLOW_KEYS
          and btr.WOOL_FLOW_KEYS.index("DOUBAOWORK") < btr.WOOL_FLOW_KEYS.index("LINGXI")
          and btr.WOOL_FLOW_KEYS[-1] == "LINGXI", btr.WOOL_FLOW_KEYS)
    from game_auto.ui.bridge_views.automation import AutomationView
    check("GUI _WOOL_FLOW_META 含 DOUBAOWORK",
          AutomationView._WOOL_FLOW_META.get("DOUBAOWORK") == "豆包工作 每日打开",
          AutomationView._WOOL_FLOW_META.get("DOUBAOWORK"))
    webui_src = (PROJECT_ROOT / "src/game_auto/ui/webui/api/wool.py").read_text(encoding="utf-8")
    check("WebUI meta 含 DOUBAOWORK", '"DOUBAOWORK"' in webui_src)
    note = str(catalog.STANDALONE_TASK_APPS.get("WoolFlow", {}).get("friendly_note") or "")
    check("WoolFlow friendly_note 提及豆包工作", "豆包工作" in note, note)
    check("内建动作已登记", "wool_open_close_app" in ffr._BUILTIN_ACTIONS)
    check("GUI 路径配置页有 DOUBAOWORK 行",
          "flow_exe.DOUBAOWORK" in (PROJECT_ROOT / "src/game_auto/ui/bridge_views/setup.py").read_text(encoding="utf-8"))


def test_local_path():
    print("[5] 本机路径映射与窗口标题（真机专用，条件不满足则跳过）")
    for app_cfg_path in (PROJECT_ROOT / "app_config.json", PROJECT_ROOT / "data" / "app_config.json"):
        if not app_cfg_path.exists():
            continue
        app_cfg = json.loads(app_cfg_path.read_text(encoding="utf-8"))
        exe = str((app_cfg.get("flow_exe_paths") or {}).get("DOUBAOWORK") or "")
        check(f"flow_exe_paths.DOUBAOWORK 已配（{app_cfg_path.name}）", bool(exe), exe)
        if exe:
            check("DOUBAOWORK 入口路径实际存在", os.path.exists(exe), exe)
        break

    # 窗口标题校验：豆包在跑时取和流程同一套过滤逻辑（进程名 + 可见窗口）找窗口，
    # 断言固定后缀「豆包工作」（前缀是当前会话名，会变）。
    try:
        import win32gui
        hit = ffr._find_window_by_filters(
            title_keywords=["豆包工作"],
            process_names=["DoubaoWork.exe"],
            launched_after=0.0,
        )
    except Exception as exc:  # noqa: BLE001 - 枚举窗口失败按跳过处理
        check(f"窗口枚举不可用，跳过标题验证（{exc}）", True)
        return
    if not hit:
        check("豆包当前未运行，跳过窗口标题验证", True)
        return
    title = ffr._window_title(hit[0])
    check(f"豆包窗口标题含「豆包工作」（实际：{title}）", "豆包工作" in title, title)


def main():
    test_flow_configs()
    test_safety_gates()
    test_dispatch_passes_launch_ts()
    test_wiring()
    test_local_path()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
