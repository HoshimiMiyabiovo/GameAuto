# -*- coding: utf-8 -*-
"""停止响应契约回归（2026-12-23）：有 stop_check 的函数不许再裸 time.sleep。

背景（12-23 审计「低级实现」）：12-15 已把 `_sleep` 统一成可中断契约
（`foreground_flow_runner._sleep_interruptible`，0.25s 粒度查停止 + 续心跳），
但大量函数签名里明明有 `stop_check`，内部却直接 `time.sleep(...)` 绕过了停止
回调——用户点「停止」后按钮像失灵，最长要等满 5~6 秒才响应（白荆 6.0s、
暖暖 5.0s、绝区零加载 3.0s、原神/崩铁进入主界面 2.0s、脚本更新等待 5s …）。

修复：这些函数内的裸 `time.sleep` 全部改走模块级 `_sleep(sec, stop_check)`，
按返回值提前退出（`if not _sleep(...): return <中止值>`）；同时更新
`background_template_runner` 的稳定文档欠账——实查 12-11/12-12 起
`run_wool_background → run_wool_flow_background → run_flow` 与
`_run_monthly_flow → run_flow` 已全部透传 stop_check（stability.md 旧条目
「仍未接线」已过期，本次同步更正）。

本套件锁四件事：
  [1] AST 审计：runtime 模块中，签名含 stop_check 的函数（含嵌套）里不再有裸
      `time.sleep`（白名单只留睡眠原语本身与 ≤0.6s 的短轮询 helper）；
  [2] 各模块都暴露模块级 `_sleep(seconds, stop_check=None) -> bool`，返回 False
      时代表期间收到停止；stop_check=True 时立即返回且不真睡；
  [3] 行为：进入主界面 / 场景等待 / 页面等待等长等待在停止置位后 <1s 内收尾；
  [4] 薅羊毛/月商店链路每个 run_flow 调用都带 stop_check（不再有裸调用）。

跑法：.venv\\Scripts\\python.exe tests\\suite_sleep_stop_contract_20261223.py
"""

import ast
import importlib
import logging
import sys
import time
import unittest.mock as mock
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  -> {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


# 白名单：睡眠原语本身 / 已自带每轮停止检查的短轮询 helper（单次 ≤0.6s）
_WHITELIST = {
    ("flow_primitives", "sleep_interruptible"),
    ("foreground_flow_runner", "_sleep_interruptible"),
    ("foreground_flow_runner", "_wait_window_by_pid"),
    ("foreground_flow_runner", "_wait_window_for_flow"),
    ("foreground_flow_runner", "_handle_wuwa_launcher_update_modal"),
    ("foreground_flow_runner", "_wait_any_template"),
    ("foreground_flow_runner", "run_flow"),
    ("wool_app_session", "_sleep_watch"),
}

# 本轮补齐 _sleep 别名的模块（全部 runtime 模块）
_SLEEP_MODULES = [
    "baijing_task_handlers", "baijing_echo", "baijing_scene", "baijing_flow",
    "baijing_daily", "baijing_tasklist", "baijing_free_pull", "baijing_trial",
    "baijing_shop", "baijing_fitting", "baijing_cat_exchange",
    "baijing_joint_training", "baijing_common", "baijing_core", "baijing_retail",
    "genshin_launcher", "genshin_unlocker", "starrail_launcher", "zzz_scene", "nikki_launcher",
    "zzz_monthly_shop", "nikki_common", "nikki_calendar",
    "nikki_crystal_exchange", "nikki_resonance_shop",
    "script_checklist", "raccoon_claim", "dumate_claim", "lingxi_claim",
    "qoder_claim", "codearts_claim", "okww_module_session", "wool_app_session",
    "zzz_battle_assist", "monthly_exchange", "nte_launcher", "ocr_poll",
    "tray_activation",
]


def test_ast_no_bare_sleep():
    print("[1] AST 审计：含 stop_check 的函数里不得再有裸 time.sleep")
    runtime_dir = SRC_DIR / "game_auto" / "runtime"
    offenders = []
    for path in sorted(runtime_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module_name = path.stem

        class Visitor(ast.NodeVisitor):
            def __init__(self):
                self.stack = []

            def visit_FunctionDef(self, node):
                self.stack.append(node)
                self.generic_visit(node)
                self.stack.pop()

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_Call(self, node):
                func = node.func
                if (isinstance(func, ast.Attribute) and func.attr == "sleep"
                        and isinstance(func.value, ast.Name) and func.value.id == "time"
                        and self.stack):
                    has_stop = any(
                        a.arg == "stop_check"
                        for fn in self.stack
                        for a in fn.args.args + fn.args.kwonlyargs
                    )
                    if has_stop:
                        names = {fn.name for fn in self.stack}
                        if not any((module_name, n) in _WHITELIST for n in names):
                            offenders.append(
                                f"{path.name}:{node.lineno} {self.stack[-1].name}"
                            )
                self.generic_visit(node)

        Visitor().visit(tree)
    check("runtime 内零裸睡（白名单除外）", not offenders, offenders)


def test_module_sleep_aliases():
    print("[2] 各模块 _sleep 别名：stop 置位立即返回 False，否则完整睡完返回 True")
    bad = []
    for name in _SLEEP_MODULES:
        mod = importlib.import_module(f"game_auto.runtime.{name}")
        sleep_fn = getattr(mod, "_sleep", None)
        if not callable(sleep_fn):
            bad.append(f"{name}: 缺 _sleep")
            continue
        t0 = time.time()
        got_stop = sleep_fn(5.0, lambda: True)
        elapsed = time.time() - t0
        if got_stop is not False:
            bad.append(f"{name}: stop=True 返回 {got_stop!r}（应为 False）")
        elif elapsed > 0.5:
            bad.append(f"{name}: stop=True 仍耗时 {elapsed:.2f}s")
        if sleep_fn(0.01, None) is not True:
            bad.append(f"{name}: 完整睡完未返回 True")
        if sleep_fn(0.05, lambda: False) is not True:
            bad.append(f"{name}: stop=False 未返回 True")
    check("全部模块 _sleep 契约一致", not bad, bad[:8])


def test_flow_runner_primitive():
    print("[3] 唯一实现 _sleep_interruptible 的停止语义")
    from game_auto.runtime import foreground_flow_runner as ffr

    t0 = time.time()
    got = ffr._sleep_interruptible(5.0, lambda: True)
    check("stop=True → 立即 False", got is False and (time.time() - t0) < 0.5, got)
    check("stop=None → 完整睡完 True", ffr._sleep_interruptible(0.05, None) is True)
    check("短等待正常返回 True", ffr._sleep_interruptible(0.05, lambda: False) is True)


def _flip_stop():
    """第一次查询 False（进循环），之后 True（模拟睡眠期间点了停止）。"""
    state = {"n": 0}

    def _stop():
        state["n"] += 1
        return state["n"] > 1

    return _stop


def test_enter_main_interfaces_stop_fast():
    print("[4] 进入主界面（原神/崩铁）等待睡眠期间收到停止 → 秒级返回")
    for mod_name, label in (
        ("genshin_launcher", "原神"),
        ("starrail_launcher", "星铁"),
    ):
        mod = importlib.import_module(f"game_auto.runtime.{mod_name}")
        log = logging.getLogger(f"sleep-contract-{mod_name}")
        step = {"login_timeout_sec": 60, "name": f"进入{label}主界面"}
        with mock.patch.object(mod.os.path, "isfile", return_value=True), \
                mock.patch.object(mod, "_hwnd_pid", return_value=4321), \
                mock.patch.object(mod, "_process_name", return_value=mod.GAME_PROCESS.lower()), \
                mock.patch.object(mod, "_window_alive", return_value=True), \
                mock.patch.object(mod, "_focus", lambda hwnd: None), \
                mock.patch.object(mod, "_ocr", lambda *a, **k: []), \
                mock.patch.object(mod, "_match_center", lambda *a, **k: None), \
                mock.patch.object(mod, "_window_rect", lambda hwnd: None):
            t0 = time.time()
            ok, msg, _hwnd, _pid = mod.enter_main_interface(
                log, 4321, step, [1.0], [0.9], stop_check=_flip_stop()
            )
            elapsed = time.time() - t0
        check(f"{label}：停止后返回 ok=False", ok is False, msg)
        check(f"{label}：文案标明用户停止", "停止" in msg, msg)
        check(f"{label}：未等满 60s / 1s 内收尾", elapsed < 1.0, round(elapsed, 3))


def test_scene_and_page_wait_stop_fast():
    print("[5] 场景/页面等待的睡眠也响应停止")
    from game_auto.runtime import baijing_common as bcommon
    from game_auto.runtime import zzz_scene

    log = logging.getLogger("sleep-contract-scene")

    with mock.patch.object(bcommon, "_ensure_window", lambda logger, hwnd: hwnd), \
            mock.patch.object(bcommon, "_ocr_best_match", lambda *a, **k: None):
        t0 = time.time()
        got = bcommon._wait_page_markers(
            log, 1, ("标记",), timeout=10.0, stop_check=_flip_stop()
        )
        elapsed = time.time() - t0
    check("白荆 _wait_page_markers 停止 → False", got is False, got)
    check("白荆页面等待 1s 内收尾", elapsed < 1.0, round(elapsed, 3))

    t0 = time.time()
    state = zzz_scene._wait_loading_scene(log, 1, _flip_stop())
    elapsed = time.time() - t0
    check("绝区零加载等待停止 → stopped", state == "stopped", state)
    check("绝区零加载等待 1s 内收尾", elapsed < 1.0, round(elapsed, 3))


def test_wool_monthly_run_flow_wired():
    print("[6] 薅羊毛/月商店链路：每个 run_flow 调用都透传 stop_check")
    path = SRC_DIR / "game_auto" / "runtime" / "background_template_runner.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    missing = []
    total = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "run_flow":
            total += 1
            if "stop_check" not in {k.arg for k in node.keywords}:
                missing.append(node.lineno)
    check("存在 run_flow 调用点", total > 0, total)
    check("全部 run_flow 调用都带 stop_check", not missing, missing)


def main():
    test_ast_no_bare_sleep()
    test_module_sleep_aliases()
    test_flow_runner_primitive()
    test_enter_main_interfaces_stop_fast()
    test_scene_and_page_wait_stop_fast()
    test_wool_monthly_run_flow_wired()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
