r"""2026-12-04 TRAE「日志确认签到」误报（失败记录 #653）回归。

现场（auto_runner.log 11:32:54 + 失败截图 20261204_113254_TRAE_日志确认签到.jpg）：
  1. 11:31:51.577 main.log 记下 ttnet fetch request .../checkin_credits/claim；
     历史每天 100ms 内会跟一条 ttnet fetch response ... 200 OK，这天没有；
  2. 失败截图里账号面板明确显示「已签到」(conf 1.00) 与「本账号今日已签到，
     明日再来」(conf 1.00) —— 签到其实成功了，是核验看不到；
  3. 真因是客户端夜里自动更新：build 2.3.103559 → 2.3.110868，新版 main.log
     不写任何 ttnet fetch response 行（当天两个会话 377 / 89 条 request、
     0 条 response；此前每天 request:response ≈ 1:1）。

修法（wool_claim_logs.verify_trae）分三段证据降级：
  ① 老格式 request + 200 OK；
  ② 有 claim 请求 + UI OCR 命中「已签到/今日已签到/明日再来」；
  ③ 没有 request 但 UI 已签到（当天早先已签，幂等通过）。
失败文案在"只有 request、零 response"时点明新版客户端不落该日志。

跑法：.venv/Scripts/python.exe tests/suite_trae_verify_20261204.py
"""

import io
import json
import logging
import sys
import unittest.mock as mock
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES = []
OCT = "game_auto.runtime.ocr_click_tester"
FAKE_ROOT = PROJECT_ROOT / "data" / "cache" / "_trae_fake_logs"
TODAY = datetime.now().strftime("%Y%m%d")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _logger():
    logger = logging.getLogger("test_trae_verify")
    logger.setLevel(logging.CRITICAL)
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger


def _write_log(body: str) -> Path:
    """在 data/cache 下造一份当天的 TRAE main.log（别落 artifacts 证据目录）。"""
    session = FAKE_ROOT / (TODAY + "T120000")
    session.mkdir(parents=True, exist_ok=True)
    log = session / "main.log"
    log.write_text(body, encoding="utf-8")
    return log


CLAIM_REQ = (
    "2026-12-04T11:31:51.577+08:00 [info] ttnet fetch request "
    "https://api.trae.cn/trae/api/v2/ug/checkin_credits/claim\n"
)
STATUS_REQ = (
    "2026-12-04T11:31:45.186+08:00 [info] ttnet fetch request "
    "https://api.trae.cn/trae/api/v2/ug/checkin_credits/status\n"
)
CLAIM_OK = CLAIM_REQ + (
    "2026-12-04T11:31:51.690+08:00 [info] ttnet fetch response "
    "https://api.trae.cn/trae/api/v2/ug/checkin_credits/claim 200 OK\n"
)
# 失败截图 #653 的真实 OCR 片段
UI_SIGNED = [
    {"text": "每日领100积分", "confidence": 1.00, "center": (73, 600)},
    {"text": "已签到", "confidence": 1.00, "center": (242, 611)},
    {"text": "本账号今日已签到，明日再来", "confidence": 1.00, "center": (241, 580)},
]
UI_UNSIGNED = [
    {"text": "每日领100积分", "confidence": 1.00, "center": (73, 600)},
    {"text": "签到", "confidence": 0.96, "center": (240, 611)},
    {"text": "升级权益", "confidence": 1.00, "center": (151, 563)},
]


def _run(log_body, ui, timeout=1, hwnd=1234):
    from game_auto.runtime import wool_claim_logs as wl

    _write_log(log_body)
    with mock.patch.object(wl, "trae_log_roots", return_value=[FAKE_ROOT]), \
         mock.patch(OCT + ".ocr_window_content", return_value=ui):
        return wl.verify_trae(_logger(), timeout, hwnd)


def test_legacy_log_hit():
    print("[1] 老格式：request + 200 OK 同行 → 日志即判成功")
    ok, msg = _run(CLAIM_OK, UI_UNSIGNED)
    check("判成功", ok, msg)
    check("走日志路径", "日志" in msg, msg)


def test_new_build_log_with_ui():
    print("[2] 新格式（只有 request、零 response）+ UI 已签到 → 判成功")
    ok, msg = _run(STATUS_REQ + CLAIM_REQ, UI_SIGNED)
    check("判成功（不能误报）", ok, msg)
    check("文案点明「新版日志不落 response 行」", "response" in msg, msg)
    check("文案带上 UI 证据", "已签到" in msg, msg)


def test_new_build_log_without_ui():
    print("[3] 新格式 + UI 没有已签到文案 → 判失败，并点明新版日志行为")
    ok, msg = _run(STATUS_REQ + CLAIM_REQ, UI_UNSIGNED)
    check("判失败", not ok, msg)
    check("点明「不再落该日志」", "不再落该日志" in msg, msg)


def test_no_request_but_ui_signed():
    print("[4] 没有 claim 请求但 UI 已签到（当天早先签过）→ 幂等通过")
    ok, msg = _run(STATUS_REQ, UI_SIGNED)
    check("判成功", ok, msg)
    check("文案说明「稍早已签到」", "稍早已签到" in msg, msg)


def test_ui_unreadable_falls_back_to_fail():
    print("[5] 没有日志证据、也没 hwnd（拿不到 UI）→ 判失败")
    ok, msg = _run(STATUS_REQ, UI_SIGNED, hwnd=None)
    check("判失败", not ok, msg)
    check("口径仍是「未找到 200 OK」", "200 OK" in msg, msg)


def test_unsigned_ui_not_false_positive():
    print("[6] 未签到文案（「签到」二字）不能被当成已签到")
    ok, msg = _run(STATUS_REQ + CLAIM_REQ, UI_UNSIGNED)
    check("判失败（防假阳性）", not ok, msg)


def test_config_ui_texts():
    print("[7] flow_configs：TRAE 末步配了 ui_texts")
    for name in ("flow_configs.json", "flow_configs.example.json"):
        cfg = json.loads((PROJECT_ROOT / name).read_text(encoding="utf-8"))
        step = next((s for s in (cfg.get("TRAE") or {}).get("steps") or []
                     if s.get("action") == "wool_verify_log"), None)
        check(name + ": 有 wool_verify_log 步", step is not None)
        if step:
            texts = step.get("ui_texts") or []
            check(name + ": ui_texts 含 已签到", "已签到" in texts, texts)
            check(name + ": ui_texts 不含裸「签到」", "签到" not in texts, texts)


def main():
    try:
        test_legacy_log_hit()
        test_new_build_log_with_ui()
        test_new_build_log_without_ui()
        test_no_request_but_ui_signed()
        test_ui_unreadable_falls_back_to_fail()
        test_unsigned_ui_not_false_positive()
        test_config_ui_texts()
    finally:
        try:
            for p in FAKE_ROOT.glob("*"):
                (p / "main.log").unlink(missing_ok=True)
                p.rmdir()
            FAKE_ROOT.rmdir()
        except Exception:
            pass
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
