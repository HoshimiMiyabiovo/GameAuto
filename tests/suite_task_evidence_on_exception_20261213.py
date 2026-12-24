# -*- coding: utf-8 -*-
"""通用「异常退出必须留证」回归（2026-12-13 建立）。

## 这个套件保证什么

一条龙的任何任务，**异常退出时都不能绕开取证链路**：异常必须先在窗口还活着时
落一条 flow_failures（截图 + 当帧 OCR），再由调用方决定吞掉还是继续抛。
判据不是「某个模块写了 try/except」，而是两条结构性约束：

1. **引擎侧**：所有内建动作都走 `foreground_flow_runner._dispatch_step_action`
   （注册表 `_STEP_ACTION_SPECS`）。套件遍历**当前注册表里的每一个动作**，
   把实现换成「必抛异常」的桩，断言 dispatch 先留证再抛——以后新增动作自动纳入，
   不需要改这个套件。
2. **钩子侧**：`automation_controller` 里每个接住异常
   又不 re-raise 的 `except`，要么自己调取证函数，要么后面有延后取证；每个
   任务入口调用（`run_* / claim_* / ensure_* / enter_* / execute_* / do_*`）都必须
   落在「带取证的 try」里。**新加一条分支如果绕开取证，[3] 直接红**。

## 跑法

    .venv\\Scripts\\python.exe tests/suite_task_evidence_on_exception_20261213.py

不碰真实窗口/OCR/鼠标键盘；`record_failure` 全程打桩，不写生产库。
"""

import ast
import logging
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from game_auto.runtime import evidence_guard  # noqa: E402

FAILURES = []
LOG = logging.getLogger("task_evidence_test")
LOG.setLevel(logging.CRITICAL)

EVIDENCE_NAMES = {
    "record_failure",
    "record_exception",
    "_record_flow_exception_evidence",
    "_record_launch_failure_evidence",
}
# 任务入口命名约定：run_* / claim_* / ensure_* / enter_* / execute_* / do_*
FLOW_CALL_RE = re.compile(r"^(run|claim|ensure|enter|execute|do)_")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


class _Recorder:
    """替换 flow_diagnostics.record_failure：记录调用，不写库。"""

    def __init__(self, result=1, boom=False):
        self.calls = []
        self.result = result
        self.boom = boom

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.boom:
            raise RuntimeError("record_failure 自身炸了")
        return self.result

    @property
    def count(self):
        return len(self.calls)

    def last_kw(self):
        return self.calls[-1][1] if self.calls else {}


def _patch_record_failure(recorder):
    import game_auto.runtime.flow_diagnostics as fd

    original = fd.record_failure
    fd.record_failure = recorder

    def restore():
        fd.record_failure = original

    return restore


# ── 1. 守卫本体 ───────────────────────────────────────────────────────────

def test_guard_unit():
    print("[1] 守卫本体：先留证，再原样抛")
    rec = _Recorder()
    restore = _patch_record_failure(rec)
    try:
        evidence_guard.record_exception(
            LOG, "PROBE_DAILY", "收尾回大世界", ValueError("too many values to unpack"), hwnd=4242
        )
    finally:
        restore()
    kw = rec.last_kw()
    check("异常落成一条失败记录", rec.count == 1)
    check("带了 flow_key", kw.get("flow_key") == "PROBE_DAILY", kw.get("flow_key"))
    check("带了步骤名", kw.get("step") == "收尾回大世界", kw.get("step"))
    check("错误里保留异常类型与文本",
          "ValueError" in str(kw.get("error")) and "too many values" in str(kw.get("error")),
          kw.get("error"))
    check("带上当帧句柄", kw.get("hwnd") == 4242, kw.get("hwnd"))
    check("标记为 flow_exception", (kw.get("extra") or {}).get("kind") == "flow_exception",
          kw.get("extra"))

    # 上下文守卫：异常要先落库，再原样抛
    rec2 = _Recorder()
    restore2 = _patch_record_failure(rec2)
    escaped = None
    try:
        with evidence_guard.evidence_on_exception(LOG, "PROBE_DAILY", "打开青崖书", hwnd=777):
            raise RuntimeError("boom-in-body")
    except RuntimeError as exc:
        escaped = exc
    finally:
        restore2()
    check("块内异常仍原样抛出", isinstance(escaped, RuntimeError) and str(escaped) == "boom-in-body")
    check("抛出前已留证", rec2.count == 1, rec2.count)
    check("句柄传到了记录里", rec2.last_kw().get("hwnd") == 777)

    # 取证自身炸掉不能掩盖原异常
    rec3 = _Recorder(boom=True)
    restore3 = _patch_record_failure(rec3)
    escaped2 = None
    try:
        with evidence_guard.evidence_on_exception(LOG, "PROBE_DAILY", "任意步"):
            raise KeyError("origin")
    except KeyError as exc:
        escaped2 = exc
    finally:
        restore3()
    check("取证失败不吃掉原异常", isinstance(escaped2, KeyError) and str(escaped2) == "'origin'")


# ── 2. 注册表全遍历：任何内建动作抛异常都先留证 ─────────────────────────────

def test_dispatch_covers_every_registered_action():
    print("[2] 内建动作全遍历：注册表里的每个动作（含以后新增）异常都先留证")
    from game_auto.runtime import foreground_flow_runner as ffr

    actions = sorted(ffr._STEP_ACTION_SPECS)
    check("注册表非空（>= 20 个动作）", len(actions) >= 20, len(actions))

    rec = _Recorder()
    restore = _patch_record_failure(rec)
    original_run = ffr._run_step_action

    def boom(spec, ctx):
        raise RuntimeError("action-boom")

    ffr._run_step_action = boom
    missing = []
    not_raised = []
    try:
        for action in actions:
            before = rec.count
            escaped = None
            try:
                ffr._dispatch_step_action(
                    logger=LOG,
                    flow_key="PROBE_FLOW",
                    step={"action": action},
                    name=f"步骤-{action}",
                    step_no=1,
                    action=action,
                    hwnd=31337,
                    pid=None,
                    scales=[],
                    confidences=[],
                    stop_check=None,
                )
            except RuntimeError as exc:
                escaped = exc
            if escaped is None:
                not_raised.append(action)
            if rec.count - before < 1:
                missing.append(action)
    finally:
        ffr._run_step_action = original_run
        restore()

    check("每个动作的异常都照旧抛给调用方", not not_raised, not_raised)
    check("每个动作抛出前都落了一条取证", not missing, missing)
    check("取证条数与动作数一致", rec.count == len(actions), (rec.count, len(actions)))
    kw = rec.last_kw()
    check("取证记录带流程名与窗口句柄",
          kw.get("flow_key") == "PROBE_FLOW" and kw.get("hwnd") == 31337,
          (kw.get("flow_key"), kw.get("hwnd")))
    check("取证记录标成 flow_exception", (kw.get("extra") or {}).get("kind") == "flow_exception")


def test_dispatch_success_path_untouched():
    print("[2b] 正常返回不受影响（守卫只在异常时动手）")
    from game_auto.runtime import foreground_flow_runner as ffr

    rec = _Recorder()
    restore = _patch_record_failure(rec)
    original_run = ffr._run_step_action
    ffr._run_step_action = lambda spec, ctx: (True, "ok", 99, None)
    try:
        ok, msg, hwnd, pid = ffr._dispatch_step_action(
            logger=LOG, flow_key="PROBE_FLOW", step={}, name="任意动作", step_no=1,
            action="zzz_shop_buy", hwnd=1, pid=None, scales=[], confidences=[],
            stop_check=None,
        )
    finally:
        ffr._run_step_action = original_run
        restore()
    check("返回三元组原样透传", ok is True and hwnd == 99 and pid is None, (ok, hwnd, pid))
    check("成功路径不写失败取证", rec.count == 0, rec.count)


# ── 3. 钩子侧结构闸：吞异常必须留证 ────────────────────────────────────────

def _call_display_name(node, *, include_self=False):
    """给 Call 节点取个可读名字。

    self.* 默认返回 None（控制器自己的方法不算任务入口）；取证函数恰好是
    self._record_*_evidence 这种形态，检测取证时用 include_self=True。
    """
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        if (isinstance(func.value, ast.Name) and func.value.id == "self"
                and not include_self):
            return None
        return func.attr
    return None


def _has_evidence_call(nodes):
    for node in nodes:
        for sub in ast.walk(node):
            if (isinstance(sub, ast.Call)
                    and _call_display_name(sub, include_self=True) in EVIDENCE_NAMES):
                return True
    return False


def _has_raise(nodes):
    for node in nodes:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Raise):
                return True
    return False


def _flow_calls_in(stmts):
    names = []
    for stmt in stmts:
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Call):
                name = _call_display_name(sub)
                if name and FLOW_CALL_RE.match(name):
                    names.append((name, sub.lineno))
    return names


def _audit_controller_source(source):
    """按「吞异常必须留证」审计一份 automation_controller 源码。

    扫模块里所有函数（含控制器方法）：只要函数里调了任务入口
    （run_* / claim_* / ensure_* / enter_* / execute_* / do_*，self.* 除外），
    就要求调用落在带取证的 try 里；每个接住异常又不 re-raise 的 handler 必须
    自己留证，或者后面有延后取证。

    返回 (unguarded, naked, stats)：
    - unguarded: [(函数名, 行号, 调用列表)]
    - naked:     [(函数名, 调用名, 行号)]
    - stats:     {flow_calls, handlers, funcs_with_calls}
    """
    tree = ast.parse(source)
    funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]

    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    unguarded = []
    naked = []
    total_flow = 0
    total_handlers = 0
    funcs_with_calls = set()

    for func in funcs:
        flow_calls = _flow_calls_in([func])
        handlers = [n for n in ast.walk(func) if isinstance(n, ast.ExceptHandler)]
        total_flow += len(flow_calls)
        total_handlers += len(handlers)
        if flow_calls:
            funcs_with_calls.add(func.name)

        # 取证行号：用于识别「延后取证」（handler 里先置失败标志，后面统一取证）
        evidence_lines = sorted({
            sub.lineno
            for sub in ast.walk(func)
            if (isinstance(sub, ast.Call)
                and _call_display_name(sub, include_self=True) in EVIDENCE_NAMES)
        })

        for handler in handlers:
            try_node = parents.get(handler)
            if not isinstance(try_node, ast.Try):
                continue
            if _has_raise(handler.body):
                continue
            calls = _flow_calls_in(try_node.body)
            if not calls:
                continue  # 纯清理/参数解析的 try，不归这条规则管
            if _has_evidence_call(handler.body):
                continue
            if any(line > handler.lineno for line in evidence_lines):
                continue
            unguarded.append((func.name, handler.lineno, calls))

        # 每个任务入口调用都必须落在带取证的 try 里
        def guarded_try(call_node):
            node = call_node
            while node in parents:
                node = parents[node]
                if isinstance(node, ast.Try):
                    if not _flow_calls_in(node.body):
                        continue
                    if any(_has_evidence_call(h.body) for h in node.handlers):
                        return True
                    # handler 置失败标志、后面延后取证也算（日课「启动接管」分支）
                    if any(line > node.lineno for line in evidence_lines):
                        return True
            return False

        for stmt in func.body:
            for sub in ast.walk(stmt):
                if not isinstance(sub, ast.Call):
                    continue
                name = _call_display_name(sub)
                if name and FLOW_CALL_RE.match(name) and not guarded_try(sub):
                    naked.append((func.name, name, sub.lineno))

    stats = {
        "flow_calls": total_flow,
        "handlers": total_handlers,
        "funcs_with_calls": len(funcs_with_calls),
    }
    return unguarded, naked, stats


def test_hook_branches_require_evidence():
    print("[3] 控制器结构闸：每个任务入口调用都必须留证，吞异常的分支必须留证")
    ctrl_dir = PROJECT_ROOT / "src" / "game_auto" / "runtime" / "controller"
    unguarded, naked = [], []
    stats = {"flow_calls": 0, "handlers": 0, "funcs_with_calls": 0}
    for path in (
        ctrl_dir / "post_launch_hooks.py",
        ctrl_dir / "module_mode.py",
        ctrl_dir / "launch.py",
    ):
        u, n, s = _audit_controller_source(path.read_text(encoding="utf-8"))
        unguarded.extend(u)
        naked.extend(n)
        for k in stats:
            stats[k] += s[k]
    check("扫到了任务入口调用（>= 8）", stats["flow_calls"] >= 8, stats)
    check("扫到了 except 处理器（>= 5）", stats["handlers"] >= 5, stats)
    check("任务入口分布在多个方法（>= 3）", stats["funcs_with_calls"] >= 3, stats)
    check("没有「吞掉任务异常却不留证」的分支", not unguarded, unguarded)
    check("任务入口调用都在带取证的 try 里", not naked, naked)


def test_structural_gate_bites():
    print("[3b] 结构闸自检：造一个绕开取证的新分支，必须判红")
    bad = '''
def _run_some_new_hook(self):
    try:
        ok = run_new_task(self.logger)
    except Exception as exc:
        ok = False
    return ok
'''
    unguarded, naked, _ = _audit_controller_source(bad)
    check("识别出「吞异常未留证」", bool(unguarded), unguarded)
    check("识别出「裸调任务入口」", bool(naked), naked)

    good = '''
def _run_some_new_hook(self):
    try:
        ok = run_new_task(self.logger)
    except Exception as exc:
        self._record_flow_exception_evidence("Game", "新任务", exc)
        raise
    return ok
'''
    unguarded2, naked2, _ = _audit_controller_source(good)
    check("带取证的新分支判绿", not unguarded2 and not naked2, (unguarded2, naked2))


# ── 4. 控制器异常取证 helper 本体 ──────────────────────────────────────────

def test_controller_exception_helper():
    print("[4] 控制器 _record_flow_exception_evidence 本体")
    from game_auto.runtime.automation_controller import AutomationController

    ctrl = AutomationController.__new__(AutomationController)
    ctrl.logger = LOG

    rec = _Recorder()
    restore = _patch_record_failure(rec)
    try:
        ctrl._record_flow_exception_evidence("Nshm", "日课看板异常", ValueError("expected 2"))
    finally:
        restore()
    kw = rec.last_kw()
    check("异常落一条记录", rec.count == 1, rec.count)
    check("flow_key 是游戏名", bool(kw.get("flow_key")), kw.get("flow_key"))
    check("步骤与错误文本齐全",
          kw.get("step") == "日课看板异常" and "ValueError" in str(kw.get("error")),
          (kw.get("step"), kw.get("error")))
    check("kind=flow_exception", (kw.get("extra") or {}).get("kind") == "flow_exception")

    # 取证自身炸掉时 helper 不抛
    rec_boom = _Recorder(boom=True)
    restore_boom = _patch_record_failure(rec_boom)
    raised = None
    try:
        ctrl._record_flow_exception_evidence("Nshm", "日课看板异常", ValueError("x"))
    except Exception as exc:
        raised = exc
    finally:
        restore_boom()
    check("取证失败不外泄", raised is None, raised)

    # 空 app_name 直接跳过（不产生无主记录）
    rec_empty = _Recorder()
    restore_empty = _patch_record_failure(rec_empty)
    try:
        ctrl._record_flow_exception_evidence("", "任意步", ValueError("x"))
    finally:
        restore_empty()
    check("空 app_name 不写记录", rec_empty.count == 0, rec_empty.count)


def main():
    test_guard_unit()
    test_dispatch_covers_every_registered_action()
    test_dispatch_success_path_untouched()
    test_hook_branches_require_evidence()
    test_structural_gate_bites()
    test_controller_exception_helper()
    print()
    if FAILURES:
        print(f"FAIL {len(FAILURES)} 项")
        for item in FAILURES:
            print("  -", item)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
