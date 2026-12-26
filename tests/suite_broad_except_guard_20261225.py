# -*- coding: utf-8 -*-
"""大块业务逻辑宽捕获 AST 巡检守卫与核心路径回归（2026-12-25）。

背景（2026-12-25 代码质量治理）：
  Win32/Qt/psutil 边界需要大量 1~5 行微型 try/except，这属桌面自动化合理防御；
  真正掩盖代码缺陷（AttributeError/KeyError/TypeError）的是「≥20 行大块业务逻辑
  整段 try ... except Exception 且无日志或只记 debug 静默吞掉」。
  项目规范里「永不抛异常」只约束纯取证/诊断旁路与收尾 finally，不该外溢到核心
  裁决/汇总路径（如日志复核、每日进度聚合、周期巡检）。

本套件锁三件事：
  [1] AST 巡检：src/game_auto 下所有非诊断模块中，禁止 try 体 ≥20 行且无日志或仅
      debug 吞掉 Exception/BaseException/裸 except；同时核对诊断白名单仍存在；
  [2] 合成代码自检：验证守卫确实会拦下 20L+ 静默/debug 吞错，并放行 warning/raise/
      窄异常/短边界；
  [3] 行为回归：日志复核（_verify_script_log_result / _load_api_key_progress_tasks）、
      周期巡检（_report_periodic_status）、每日进度汇总（_attach_completion_state）、
      OCR 定位（_ocr_locate_labeled_in_window）遇非预期异常时至少落 WARNING，不再静默。

跑法：.venv\\Scripts\\python.exe tests\\suite_broad_except_guard_20261225.py
"""

import ast
import logging
import os
import sys
import unittest.mock as mock
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
PKG_DIR = SRC_DIR / "game_auto"
sys.path.insert(0, str(SRC_DIR))

FAILURES = []

# 阈值：try 头部到第一个 except 行之间达到该行数即视为「大块逻辑」
MIN_TRY_SPAN_LINES = 20

# 纯取证/诊断旁路模块（显式遵循 failure-diagnosis.md 永不抛异常铁律，整文件豁免）
DIAGNOSTIC_MODULES = {
    "runtime/flow_diagnostics.py",
    "runtime/controller/evidence.py",
    "runtime/monthly_shop_evidence.py",
    "runtime/log_panel_ocr.py",
    "runtime/evidence_guard.py",
}

# 嵌入业务模块内的纯取证/调试图旁路函数（逐一审计登记，禁用通配符）
DIAGNOSTIC_FUNCTIONS = {
    ("runtime/foreground_flow_runner.py", "_collect_failure_evidence"),
    ("runtime/foreground_flow_runner.py", "_capture_wool_success_evidence"),
    ("runtime/foreground_flow_runner.py", "_capture_log_panel_progress"),
    ("runtime/ocr_click_tester.py", "_save_match_debug"),
    ("runtime/ocr_click_tester.py", "_save_click_debug_overlays"),
    ("runtime/task_batch_runner.py", "_record_script_failure_evidence"),
}

# 视为「对运行态可见」的告警/错误/上报调用名（不含 debug / safe_debug）
_VISIBLE_LOG_CALLS = {
    "warning",
    "warn",
    "safe_warning",
    "error",
    "exception",
    "critical",
    "info",
    "emit_event",
    "_record_failure",
    "record_exception",
    "_record_flow_exception_evidence",
    "showerror",
}


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  -> {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _is_broad_handler(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name) and handler.type.id in ("Exception", "BaseException"):
        return True
    if isinstance(handler.type, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in ("Exception", "BaseException")
            for elt in handler.type.elts
        )
    return False


def _handler_visible_or_reraises(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(handler):
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Call):
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else (func.id if isinstance(func, ast.Name) else "")
            )
            if name.lower() in _VISIBLE_LOG_CALLS:
                return True
    return False


def scan_source(src: str, rel_path: str):
    """扫描单份源码，返回违反「大块静默/仅 debug 宽捕获」守卫的条目列表。"""
    if rel_path in DIAGNOSTIC_MODULES:
        return []
    tree = ast.parse(src, filename=rel_path)
    func_map = {}

    def _walk_fn(node, cur_fn="<module>"):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            cur_fn = node.name
        func_map[id(node)] = cur_fn
        for child in ast.iter_child_nodes(node):
            _walk_fn(child, cur_fn)

    _walk_fn(tree)
    violations = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        for handler in node.handlers:
            if not _is_broad_handler(handler):
                continue
            try_span = handler.lineno - node.lineno - 1
            if try_span < MIN_TRY_SPAN_LINES:
                continue
            fn_name = func_map.get(id(node), "<module>")
            if (rel_path, fn_name) in DIAGNOSTIC_FUNCTIONS:
                continue
            if _handler_visible_or_reraises(handler):
                continue
            violations.append(
                f"{rel_path}:{node.lineno}-{handler.lineno} ({try_span}L in {fn_name})"
            )
    return violations


def test_ast_guard_repo():
    print("[1] AST 巡检：非诊断模块不得有 >=20 行且静默/仅 debug 吞掉的宽捕获")
    violations = []
    seen_funcs = set()
    for dirpath, _, filenames in os.walk(PKG_DIR):
        for fn in filenames:
            if not fn.endswith(".py"):
                continue
            fp = Path(dirpath) / fn
            rel = fp.relative_to(PKG_DIR).as_posix()
            src = fp.read_text(encoding="utf-8", errors="replace")
            violations.extend(scan_source(src, rel))
            if any(r == rel for r, _ in DIAGNOSTIC_FUNCTIONS):
                tree = ast.parse(src, filename=rel)
                for n in ast.walk(tree):
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        seen_funcs.add((rel, n.name))

    check(
        "src/game_auto 零违规",
        len(violations) == 0,
        f"共 {len(violations)} 处: " + "; ".join(violations[:8]),
    )
    missing_mods = [m for m in sorted(DIAGNOSTIC_MODULES) if not (PKG_DIR / m).exists()]
    check("DIAGNOSTIC_MODULES 白名单文件均存在", len(missing_mods) == 0, missing_mods)
    missing_fns = sorted(DIAGNOSTIC_FUNCTIONS - seen_funcs)
    check("DIAGNOSTIC_FUNCTIONS 白名单函数均存在", len(missing_fns) == 0, missing_fns)


def test_ast_guard_self_check():
    print("[2] 合成代码自检：守卫能拦违规、放行合规写法")
    pad = "\n".join(f"    x{i} = {i}" for i in range(20))

    bad_pass = f"def f():\n  try:\n{pad}\n  except Exception:\n    pass\n"
    bad_debug = f"def f(logger):\n  try:\n{pad}\n  except Exception as e:\n    logger.debug('%s', e)\n"
    ok_warn = f"def f(logger):\n  try:\n{pad}\n  except Exception as e:\n    logger.warning('%s', e)\n"
    ok_raise = f"def f():\n  try:\n{pad}\n  except Exception:\n    raise\n"
    ok_narrow = f"def f():\n  try:\n{pad}\n  except OSError:\n    return None\n"
    ok_short = "def f():\n  try:\n    a = 1\n  except Exception:\n    return None\n"

    check("20L+ except Exception: pass 被拦", len(scan_source(bad_pass, "runtime/sample.py")) == 1)
    check("20L+ 仅 logger.debug 被拦", len(scan_source(bad_debug, "runtime/sample.py")) == 1)
    check("20L+ logger.warning 放行", len(scan_source(ok_warn, "runtime/sample.py")) == 0)
    check("20L+ 重抛 raise 放行", len(scan_source(ok_raise, "runtime/sample.py")) == 0)
    check("20L+ 窄异常 OSError 放行", len(scan_source(ok_narrow, "runtime/sample.py")) == 0)
    check("短 try 边界放行", len(scan_source(ok_short, "runtime/sample.py")) == 0)


class _CaptureHandler(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def test_core_paths_log_warning():
    print("[3] 核心裁决/汇总路径：非预期异常不再藏进 debug 或静默跳过")
    from game_auto.runtime import flow_vision, task_batch_runner as tbr
    from game_auto.ui.bridge_backends import daily_progress as dp

    # 3a) 日志复核 _verify_script_log_result
    lg = logging.getLogger("test_broad_except_verify")
    lg.propagate = False
    cap = _CaptureHandler()
    lg.handlers[:] = [cap]
    with mock.patch("game_auto.games.get_profile", side_effect=RuntimeError("boom-verify")):
        res = tbr._verify_script_log_result("Genshin", "BetterGI", "原神", lg)
    warns = [r for r in cap.records if r.levelno >= logging.WARNING]
    check("_verify_script_log_result 异常返回 None 不崩批次", res is None)
    check("_verify_script_log_result 异常落 WARNING + exc_info", len(warns) == 1 and warns[0].exc_info is not None)

    # 3b) 日志复核 API 关键任务加载 _load_api_key_progress_tasks
    cap.records.clear()
    with mock.patch.object(tbr, "get_tracker", side_effect=RuntimeError("boom-db")):
        merged = tbr._load_api_key_progress_tasks("endfield", lg)
    warns = [r for r in cap.records if r.levelno >= logging.WARNING]
    check("_load_api_key_progress_tasks 异常返回空列表", merged == [])
    check("_load_api_key_progress_tasks 异常落 WARNING", len(warns) == 1)

    # 3c) 周期巡检 _report_periodic_status
    cap.records.clear()
    fake_ctrl = SimpleNamespace(logger=lg)
    with mock.patch("game_auto.storage.workflow_db.WorkflowDB", side_effect=RuntimeError("boom-periodic")):
        tbr._report_periodic_status(fake_ctrl, [], [])
    warns = [r for r in cap.records if r.levelno >= logging.WARNING]
    check("_report_periodic_status 异常落 WARNING + exc_info", len(warns) == 1 and warns[0].exc_info is not None)

    # 3d) 每日进度汇总 _attach_completion_state
    dp_cap = _CaptureHandler()
    dp.logger.addHandler(dp_cap)
    try:
        games = [
            "bad-item-not-a-dict",
            {"game_key": "genshin", "game_name": "原神", "tasks": [], "errors": []},
        ]
        dp._attach_completion_state(games)
    finally:
        dp.logger.removeHandler(dp_cap)
    warns = [r for r in dp_cap.records if r.levelno >= logging.WARNING]
    check("_attach_completion_state 坏条目落 WARNING + exc_info", len(warns) == 1 and warns[0].exc_info is not None)
    check("_attach_completion_state 后续正常条目仍被处理", "completion_state" in games[1])

    # 3e) OCR 定位 _ocr_locate_labeled_in_window
    cap.records.clear()
    with mock.patch(
        "game_auto.runtime.ocr_click_tester.ocr_find_any_text",
        side_effect=RuntimeError("boom-ocr"),
    ):
        found = flow_vision._ocr_locate_labeled_in_window(
            lg, hwnd=123, target_text="确认", window_rect_fn=lambda h: (0, 0, 100, 100)
        )
    warns = [r for r in cap.records if r.levelno >= logging.WARNING]
    check("_ocr_locate_labeled_in_window 异常返回 None", found is None)
    check("_ocr_locate_labeled_in_window 异常落 WARNING", len(warns) == 1)


def main():
    test_ast_guard_repo()
    test_ast_guard_self_check()
    test_core_paths_log_warning()
    if FAILURES:
        print(f"\nFAILED ({len(FAILURES)}): {FAILURES}")
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
