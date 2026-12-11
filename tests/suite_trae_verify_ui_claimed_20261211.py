# -*- coding: utf-8 -*-
"""TRAE 签到核验：新版客户端 + 「已领取」文案回归（2026-12-11 #768）。

实跑事故（21:38-21:39）：
- 点击「每日签到」卡片上的「签到」按钮后，App 日志 21:38:48 已发出
  ``checkin_credits/claim`` 请求，UI 按钮 21:38:49 变成「已领取」——签到成功；
- 末步仍判失败，原因有两个：
  1. ``verify_trae`` 的 UI 词表只有「已签到 / 明日再来」，没有 5.x 实际使用的
     「已领取」；
  2. ``saw_response_line`` 只看整份日志里有没有**任意** ``ttnet fetch response``
     行。当天 20:18 的旧会话里有一条无关 response，就把变量置真，失败文案
     变成「未找到 checkin_credits/claim 200 OK」，掩盖了「claim 请求已发出」
     这个事实，排查方向被带偏。

本套件锁四件事：
1. 只有 claim URL 的 response 才算 claim 响应；
2. 旧会话的无关 response 不再污染失败文案；
3. UI 命中「已领取」时，有 claim 请求按成功；无请求按幂等成功；
4. 老格式（request+200 OK 同一行）仍然最硬通过。
"""

import logging
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.runtime import wool_claim_logs as w  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("suite_trae_verify_ui_claimed")
LOGGER.addHandler(logging.NullHandler())
TODAY = datetime.now().strftime("%Y%m%d")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _write_log(root: Path, session_suffix: str, lines):
    session = root / f"{TODAY}T{session_suffix}"
    session.mkdir(parents=True, exist_ok=True)
    (session / "main.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _with_roots(root: Path):
    class _Ctx:
        def __enter__(self):
            self.orig = w.trae_log_roots
            w.trae_log_roots = lambda: [root]
            return self

        def __exit__(self, *exc):
            w.trae_log_roots = self.orig
            return False

    return _Ctx()


def _with_ui(reply):
    class _Ctx:
        def __enter__(self):
            self.orig = w._trae_ui_signed
            w._trae_ui_signed = lambda logger, hwnd, ui_texts=None: reply(logger, hwnd, ui_texts)
            return self

        def __exit__(self, *exc):
            w._trae_ui_signed = self.orig
            return False

    return _Ctx()


CLAIM_REQUEST = (
    "2026-12-11T21:38:48.481+08:00 [info] ttnet fetch request "
    "https://api.trae.cn/trae/api/v2/ug/checkin_credits/claim"
)
UNRELATED_RESPONSE = (
    "2026-12-11T20:18:52.100+08:00 [info] ttnet fetch response "
    "https://api.trae.cn/trae/api/v2/user/profile 200 OK"
)
OLD_CLAIM_OK = (
    "2026-12-11T10:00:00.000+08:00 [info] ttnet fetch response "
    "https://api.trae.cn/trae/api/v2/ug/checkin_credits/claim 200 OK"
)


def test_claim_response_matcher():
    print("[1] 只认 claim URL 的 response 行")
    check("无关 response 不算 claim 响应", w._trae_claim_response(UNRELATED_RESPONSE) is None)
    check("claim response 命中", bool(w._trae_claim_response(OLD_CLAIM_OK)))
    check("claim request 不算 response", w._trae_claim_response(CLAIM_REQUEST) is None)


def test_unrelated_response_does_not_pollute_message():
    print("[2] 旧会话无关 response 不再污染失败文案")
    with tempfile.TemporaryDirectory(prefix="trae_verify_") as tmp:
        root = Path(tmp) / "Trae CN" / "logs"
        _write_log(root, "201800", [UNRELATED_RESPONSE])
        _write_log(root, "213818", [CLAIM_REQUEST])
        with _with_roots(root), _with_ui(lambda *a: None):
            t0 = time.time()
            ok, msg = w.verify_trae(LOGGER, timeout_sec=1, hwnd=1, ui_texts=["已领取"])
            elapsed = time.time() - t0
        check("判失败", ok is False, msg)
        check(
            "文案指出只有 claim 请求",
            "只有 checkin_credits/claim 请求" in msg and "未找到" not in msg,
            msg,
        )
        check("核验窗口约 1s（未死循环）", elapsed < 5.0, f"{elapsed:.1f}s")


def test_ui_yilequ_marks_success():
    print("[3] claim 请求 + UI「已领取」= 成功")
    with tempfile.TemporaryDirectory(prefix="trae_verify_") as tmp:
        root = Path(tmp) / "Trae CN" / "logs"
        _write_log(root, "201800", [UNRELATED_RESPONSE])
        _write_log(root, "213818", [CLAIM_REQUEST])
        with _with_roots(root), _with_ui(lambda *a: "已领取"):
            ok, msg = w.verify_trae(LOGGER, timeout_sec=1, hwnd=1, ui_texts=["已领取"])
        check("判成功", ok is True, msg)
        check("证据文案带已领取", "已领取" in msg, msg)


def test_ui_only_idempotent():
    print("[4] 无 claim 请求 + UI「已领取」= 今日稍早已签到")
    with tempfile.TemporaryDirectory(prefix="trae_verify_") as tmp:
        root = Path(tmp) / "Trae CN" / "logs"
        _write_log(root, "213818", ["2026-12-11T21:00:00.000+08:00 [info] startup"])
        with _with_roots(root), _with_ui(lambda *a: "已领取"):
            ok, msg = w.verify_trae(LOGGER, timeout_sec=1, hwnd=1, ui_texts=["已领取"])
        check("判成功", ok is True, msg)
        check("幂等文案", "稍早已签到" in msg, msg)


def test_old_format_still_hardest():
    print("[5] 老格式 request+200 OK 仍然优先通过")
    with tempfile.TemporaryDirectory(prefix="trae_verify_") as tmp:
        root = Path(tmp) / "Trae CN" / "logs"
        _write_log(root, "100000", [OLD_CLAIM_OK])
        with _with_roots(root), _with_ui(lambda *a: None):
            ok, msg = w.verify_trae(LOGGER, timeout_sec=1, hwnd=1)
        check("判成功", ok is True, msg)
        check("日志成功文案", "签到接口成功" in msg, msg)


def test_no_evidence():
    print("[6] 无请求、无 UI：失败文案不再暗示 200 OK")
    with tempfile.TemporaryDirectory(prefix="trae_verify_") as tmp:
        root = Path(tmp) / "Trae CN" / "logs"
        _write_log(root, "213818", ["2026-12-11T21:00:00.000+08:00 [info] startup"])
        with _with_roots(root), _with_ui(lambda *a: None):
            ok, msg = w.verify_trae(LOGGER, timeout_sec=1, hwnd=1)
        check("判失败", ok is False, msg)
        check("文案含请求或 200 OK", "请求或 200 OK" in msg, msg)


def test_default_texts_include_yilequ():
    print("[7] 默认 UI 词表包含「已领取」")
    check("默认词表", "已领取" in w._TRAE_SIGNED_TEXTS, str(w._TRAE_SIGNED_TEXTS))


def main():
    test_claim_response_matcher()
    test_unrelated_response_does_not_pollute_message()
    test_ui_yilequ_marks_success()
    test_ui_only_idempotent()
    test_old_format_still_hardest()
    test_no_evidence()
    test_default_texts_include_yilequ()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
