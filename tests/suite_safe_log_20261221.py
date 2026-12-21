# -*- coding: utf-8 -*-
"""日志 fail-open 统一封装回归（2026-12-21）。

背景：失败取证有「永不抛异常」铁律，但日志设施自己也会坏（12-06 日志断流、
pythonw 下 stderr=None、Qt handler 回调抛错），于是调用点到处手写
`try: logger.debug(...) / except Exception: pass`——样板重复、注释易漏。
新增 `game_auto.services.safe_log`（safe_log / safe_debug / safe_warning）收口。

本套件锁住三条：
  [1] 封装本身永不抛异常：logger=None / 缺方法 / 方法抛错 / 真实 handler emit 抛错
      都返回 False；正常时返回 True，msg 与 args 原样转发（保持延迟格式化）；
  [2] `flow_diagnostics.record_failure` 铁律：写库成功后 logger.warning 抛异常
      也不能吞掉已写库的 row_id；logger=None 照常返回 id；写库与 logger 双炸
      时返回 None 且不外抛；
  [3] `src/game_auto` 里不再残留「try: logger.xxx(...) / except Exception: pass」
      （或 `if logger is not None: logger.xxx(...)`）的嵌套样板（AST 扫描）。

跑法：python tests/suite_safe_log_20261221.py
"""
from __future__ import annotations

import ast
import io
import logging
import os
import sys
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

if hasattr(sys.stdout, "buffer") and (not sys.stdout.encoding or sys.stdout.encoding.lower() != "utf-8"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from game_auto.services.safe_log import safe_debug, safe_log, safe_warning  # noqa: E402
from game_auto.runtime import flow_diagnostics as fd  # noqa: E402
import game_auto.storage.workflow_db as workflow_db_mod  # noqa: E402

FAILURES = []
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "fatal", "log"}


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(f"{name} {detail}")


class _RaisingLogger:
    """每个日志方法都抛异常：模拟坏掉的 handler / 已关闭的流。"""

    def __init__(self):
        self.calls = []

    def _raise(self, level, *args, **kwargs):
        self.calls.append((level, args, kwargs))
        raise RuntimeError(f"{level} broken")

    def debug(self, *args, **kwargs):
        return self._raise("debug", *args, **kwargs)

    def warning(self, *args, **kwargs):
        return self._raise("warning", *args, **kwargs)


class _RecordingLogger:
    def __init__(self):
        self.calls = []

    def debug(self, msg, *args, **kwargs):
        self.calls.append((msg, args, kwargs))


class _OnlyDebugLogger:
    def debug(self, *args, **kwargs):
        pass


def test_safe_log_never_raises():
    print("[1] safe_log / safe_debug / safe_warning 永不抛异常")
    check("logger=None → False（debug）", safe_debug(None, "x %s", 1) is False)
    check("logger=None → False（warning）", safe_warning(None, "x %s", 1) is False)
    check("logger=None → False（safe_log）", safe_log(None, "debug", "x") is False)

    broken = _RaisingLogger()
    check("logger.debug 抛异常 → 吞掉返回 False", safe_debug(broken, "a=%s", 1) is False)
    check("logger.warning 抛异常 → 吞掉返回 False", safe_warning(broken, "b=%s", 2) is False)
    check("safe_log 转发到指定级别且吞异常", safe_log(broken, "debug", "c=%s", 3) is False)
    check("确实尝试调用过日志方法", [c[0] for c in broken.calls] == ["debug", "warning", "debug"], broken.calls)

    only_debug = _OnlyDebugLogger()
    check("logger 缺 warning 方法 → False 不抛", safe_warning(only_debug, "x") is False)
    check("logger 缺 debug 方法以外仍可用", safe_debug(only_debug, "x") is True)

    rec = _RecordingLogger()
    ok = safe_debug(rec, "a=%s b=%s", 1, 2, exc_info=False)
    check("正常调用返回 True", ok is True)
    check("msg/args/kwargs 原样转发（保持延迟格式化）",
          rec.calls == [("a=%s b=%s", (1, 2), {"exc_info": False})], rec.calls)

    class _ExplodingHandler(logging.Handler):
        def emit(self, record):
            raise RuntimeError("emit broken")

    lg = logging.getLogger("safe_log_test.explode")
    lg.handlers[:] = []
    lg.propagate = False
    lg.setLevel(logging.DEBUG)
    lg.addHandler(_ExplodingHandler())
    try:
        check("真实 Logger 的 handler emit 抛异常 → 返回 False 不外抛",
              safe_warning(lg, "boom %s", 1) is False)
    finally:
        lg.handlers[:] = []

    class _CaptureHandler(logging.Handler):
        def __init__(self):
            super().__init__()
            self.records = []

        def emit(self, record):
            self.records.append(record)

    cap = _CaptureHandler()
    lg2 = logging.getLogger("safe_log_test.capture")
    lg2.handlers[:] = [cap]
    lg2.propagate = False
    lg2.setLevel(logging.DEBUG)
    try:
        ok2 = safe_debug(lg2, "v=%s", "中文")
        check("真实 Logger 正常发出 → True 且文本正确",
              ok2 is True and len(cap.records) == 1
              and cap.records[0].getMessage() == "v=中文"
              and cap.records[0].args == ("中文",),
              [(r.getMessage(), r.args) for r in cap.records])
    finally:
        lg2.handlers[:] = []


def test_record_failure_contract():
    print("[2] record_failure：日志抛异常也不能吞掉已写库的 id")
    written = []

    class _FakeDB:
        def __init__(self, path):
            self.path = path

        def record_flow_failure(self, record):
            written.append(record)
            return 4242

    class _BoomDB:
        def __init__(self, path):
            raise RuntimeError("db unavailable")

    patches = [
        mock.patch.object(fd, "is_test_process", return_value=False),
        mock.patch.object(fd, "capture_failure_image", return_value=("", "")),
        mock.patch.object(fd, "_collect_ocr_results", return_value=[]),
        mock.patch.object(fd, "prune_old_failure_images", return_value=0),
        mock.patch.object(fd, "_results_to_sample", return_value=[]),
    ]
    for p in patches:
        p.start()
    try:
        with mock.patch.object(workflow_db_mod, "WorkflowDB", _FakeDB):
            rid = fd.record_failure(_RaisingLogger(), "SafeLogFlow", "步骤A", "boom")
            check("logger.warning 抛异常时仍返回已写库 row_id",
                  rid == 4242 and len(written) == 1, f"rid={rid!r} written={len(written)}")
            rid_none = fd.record_failure(None, "SafeLogFlow", "步骤A", "boom")
            check("logger=None 照常返回 row_id", rid_none == 4242, rid_none)
            rid_broken = fd.record_failure(_RaisingLogger(), "SafeLogFlow", "步骤A", "boom")
            check("logger 持续坏掉不影响后续落库", rid_broken == 4242)

        with mock.patch.object(workflow_db_mod, "WorkflowDB", _BoomDB):
            rid_fail = fd.record_failure(_RaisingLogger(), "SafeLogFlow", "步骤A", "boom")
            check("写库失败 + logger 也炸 → 返回 None 不外抛", rid_fail is None, rid_fail)

        ev = fd.latest_failure_evidence(_RaisingLogger(), flow_key="SafeLogFlow")
        check("latest_failure_evidence 在坏 logger 下仍返回 None 不外抛", ev is None, ev)
    finally:
        for p in patches:
            p.stop()


def _is_logger_call_stmt(stmt):
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        fn = stmt.value.func
        if isinstance(fn, ast.Attribute) and fn.attr in LOG_METHODS:
            return "logger" in ast.unparse(fn.value).lower()
    return False


def _is_logger_guard_try(node):
    """try 体只做一条 logger.xxx 调用（或 if logger is not None 包一条）且 handler 只有 pass。"""
    if not node.handlers:
        return False
    if not all(all(isinstance(x, ast.Pass) for x in h.body) for h in node.handlers):
        return False
    body = [s for s in node.body
            if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
    if len(body) != 1:
        return False
    stmt = body[0]
    if _is_logger_call_stmt(stmt):
        return True
    if (isinstance(stmt, ast.If) and not stmt.orelse and stmt.body
            and all(_is_logger_call_stmt(s) for s in stmt.body)):
        return True
    return False


def test_no_handwritten_logger_guard():
    print("[3] src/game_auto 不再有手写 logger 静默 try/except 样板")
    hits = []
    scanned = 0
    for p in sorted((PROJECT_ROOT / "src" / "game_auto").rglob("*.py")):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as exc:
            FAILURES.append(f"语法错误 {p}: {exc}")
            continue
        scanned += 1
        for node in ast.walk(tree):
            if isinstance(node, ast.Try) and _is_logger_guard_try(node):
                hits.append(f"{p.relative_to(PROJECT_ROOT)}:{node.lineno}")
    check("扫描到项目源码文件", scanned > 0, scanned)
    check("无手写 logger 静默 try/except 样板（统一走 safe_log）", not hits, hits[:10])


def main():
    test_safe_log_never_raises()
    test_record_failure_contract()
    test_no_handwritten_logger_guard()
    print()
    if FAILURES:
        print(f"FAIL {len(FAILURES)} 项")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
