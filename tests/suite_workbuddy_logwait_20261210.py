# -*- coding: utf-8 -*-
"""`wait_for_log` 支持 `pattern`：等「状态就绪」而不是靠秒数猜（2026-12-10）。

事故：WORKBUDDY 12-05/07/08/09 连续四天 ❌。12-09 已改成「点头像 → App 自领 →
日志核验」，但点头像仍用固定 `focus_settle_sec=2.0`。复盘 App 日志发现四天的点击
都发生在 `[Checkin] refreshStatus -> active`（App 把签到状态拉回来）之前
2.4~4.0s：

  12-07 11:18:34.9 点击，38.9 才 available
  12-08 11:26:39.6 点击，43.5 才 available
  12-09 12:05:27.0 点击，29.4 才 available

状态没就绪时点头像，菜单不展开、App 也不 `handleClaim` → 一整天没领到。固定
等 2s 只是把误差从 2.4s 缩到 0.4s，仍在赌。

修正：`wait_for_log` 新增 `pattern`——日志里出现指定正则行才算通过；流程里在点
头像前插一步「等 `uiState:available|claimed`」，等不到按 optional 跳过（后面还有
非 optional 的领取终验兜底）。

本套件锁定：
- `wait_log_pattern`：命中 available/claimed、不认无关行、`since` 之后没证据不认、
  正则非法/来源未知时报错而不是假通过；
- `verify()` 有 `pattern` 时走日志等待（不被各来源固定证据逻辑抢走）；
- `_dispatch_step_action`：wait_for_log 失败 + `optional_if_missing` 才跳过，
  非 optional 仍然失败（不许把终验改成可选）；
- 两份 flow_configs：5 步、第 1 步是状态就绪等待、pattern 能匹配真实日志行。
"""

import json
import logging
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_temp import install  # noqa: E402

install()

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.wool_claim_logs as wcl  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("test_workbuddy_logwait")
LOGGER.addHandler(logging.NullHandler())

PATTERN = r'\[Checkin\] refreshStatus -> active.*"uiState":"(available|claimed)"'


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _line(ts, ui_state, checked=False):
    return (
        '{"timestamp":"%s","level":"info","scope":"queue-diag","message":'
        '["[Checkin] refreshStatus -> active",{"uiState":"%s","today_checked_in":%s}]}'
        % (ts, ui_state, "true" if checked else "false")
    )


AVAILABLE = _line("2026-12-10T01:02:03.123Z", "available")
CLAIMED = _line("2026-12-10T01:02:04.500Z", "claimed", checked=True)
UNRELATED = (
    '{"timestamp":"2026-12-10T01:02:05.000Z","level":"info","scope":"renderer",'
    '"message":["[Settings] dialog opened",{"uiState":"available"}]}'
)


def _with_log(lines):
    """把 workbuddy_log_path 指到临时日志，并写入给定行。"""
    tmp = Path(tempfile.mkdtemp(prefix="wb_logwait_"))
    path = tmp / "main.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_pattern_hit():
    print("[1] wait_log_pattern：命中 available / claimed")
    orig = wcl.workbuddy_log_path
    try:
        path = _with_log([AVAILABLE])
        wcl.workbuddy_log_path = lambda: path
        ok, msg = wcl.wait_log_pattern(LOGGER, 1, PATTERN, None, "WORKBUDDY")
        check("uiState:available 命中", ok and "refreshStatus" in msg, msg)

        path = _with_log([CLAIMED])
        wcl.workbuddy_log_path = lambda: path
        ok, msg = wcl.wait_log_pattern(LOGGER, 1, PATTERN, None, "WORKBUDDY")
        check("uiState:claimed 命中（今天已领也算就绪）", ok, msg)
    finally:
        wcl.workbuddy_log_path = orig


def test_pattern_reject():
    print("[2] 不认无关行 / 旧行 / 非法输入")
    orig = wcl.workbuddy_log_path
    try:
        path = _with_log([UNRELATED])
        wcl.workbuddy_log_path = lambda: path
        ok, msg = wcl.wait_log_pattern(LOGGER, 1, PATTERN, None, "WORKBUDDY")
        check("同名 uiState 但不在 [Checkin] 行 → 不认", not ok and "未出现" in msg, msg)

        # 只有旧行、since 在其之后 → 不能拿昨天的 available 当今天的就绪
        path = _with_log([AVAILABLE])
        wcl.workbuddy_log_path = lambda: path
        since = datetime(2026, 12, 10, 1, 5, 0, tzinfo=timezone.utc)
        ok, msg = wcl.wait_log_pattern(LOGGER, 1, PATTERN, since, "WORKBUDDY")
        check("since 之前的旧状态不算就绪", not ok and "未出现" in msg, msg)

        ok, msg = wcl.wait_log_pattern(LOGGER, 1, "([", None, "WORKBUDDY")
        check("正则非法 → 明确报错，不假通过", not ok and "正则无效" in msg, msg)

        ok, msg = wcl.wait_log_pattern(LOGGER, 1, PATTERN, None, "MINIMAX")
        check("未登记来源 → 明确报错", not ok and "不支持来源" in msg, msg)

        path = _with_log([AVAILABLE])
        wcl.workbuddy_log_path = lambda: path
        ok, msg = wcl.wait_log_pattern(LOGGER, 1, "", None, "WORKBUDDY")
        check("没配 pattern → 报错而不是空等", not ok and "未配置 pattern" in msg, msg)
    finally:
        wcl.workbuddy_log_path = orig


def test_verify_route():
    print("[3] verify()：pattern 优先，且透传 since")
    captured = {}
    orig = wcl.wait_log_pattern

    def fake(logger=None, timeout_sec=20, pattern="", since=None, source=""):
        captured.update(timeout_sec=timeout_sec, pattern=pattern, since=since, source=source)
        return True, "stub"

    wcl.wait_log_pattern = fake
    try:
        epoch = 1765328400.0  # 2026-12-10 01:00:00Z
        ok, msg = wcl.verify(
            LOGGER, "WORKBUDDY", None, [], [],
            {"pattern": PATTERN, "since_epoch": epoch}, 7,
        )
        check("有 pattern → 走 wait_log_pattern", ok and captured.get("pattern") == PATTERN)
        check("超时按步骤配置透传", captured.get("timeout_sec") == 7, captured)
        expect = datetime.fromtimestamp(epoch, tz=timezone.utc).replace(tzinfo=None)
        check("since 由 epoch 换成日志 UTC 时间", captured.get("since") == expect, captured.get("since"))
        check("来源透传", captured.get("source") == "WORKBUDDY", captured)
    finally:
        wcl.wait_log_pattern = orig


def test_dispatch_optional():
    print("[4] dispatch：wait_for_log 的 optional 语义")
    orig = wcl.wait_log_pattern
    wcl.wait_log_pattern = lambda *a, **k: (False, "20s 内日志未出现 x")
    try:
        base = {"action": "wait_for_log", "source": "WORKBUDDY", "pattern": PATTERN,
                "timeout_sec": 1}
        ok, msg, hwnd, pid = ffr._dispatch_step_action(
            logger=LOGGER, flow_key="WORKBUDDY", step=dict(base, optional_if_missing=True),
            name="等状态", step_no=1, action="wait_for_log", hwnd=1, pid=None,
            scales=[], confidences=[], stop_check=None, steps_hit_ts={}, flow_started_ts=1.0,
        )
        check("optional 的前置等待等不到 → 跳过继续", ok, msg)

        ok, msg, hwnd, pid = ffr._dispatch_step_action(
            logger=LOGGER, flow_key="WORKBUDDY", step=dict(base),
            name="终验", step_no=5, action="wait_for_log", hwnd=1, pid=None,
            scales=[], confidences=[], stop_check=None, steps_hit_ts={}, flow_started_ts=1.0,
        )
        check("非 optional 的终验等不到 → 失败（不许假通过）",
              not ok and "未出现" in msg, msg)
    finally:
        wcl.wait_log_pattern = orig


def test_config():
    print("[5] 两份 flow_configs：5 步 + 状态就绪步契约")
    seen = 0
    for name in ("flow_configs.json", "flow_configs.example.json"):
        path = PROJECT_ROOT / name
        if not path.is_file():
            continue
        seen += 1
        wb = json.loads(path.read_text(encoding="utf-8")).get("WORKBUDDY") or {}
        steps = wb.get("steps") or []
        check(f"{name} WORKBUDDY 5 步", len(steps) == 5, len(steps))
        if len(steps) != 5:
            continue
        ready, avatar = steps[0], steps[1]
        check(f"{name} 步骤1 是日志等待", ready.get("action") == "wait_for_log", ready.get("action"))
        check(f"{name} 步骤1 来源 WORKBUDDY", ready.get("source") == "WORKBUDDY", ready.get("source"))
        check(f"{name} 步骤1 等 Ui 状态而非领取证据",
              "uiState" in str(ready.get("pattern") or ""), ready.get("pattern"))
        check(f"{name} 步骤1 等不到不判死", ready.get("optional_if_missing") is True)
        check(f"{name} 步骤1 超时 >= 10s（覆盖慢启动 4.4s）",
              int(ready.get("timeout_sec") or 0) >= 10, ready.get("timeout_sec"))
        check(f"{name} 步骤2 才是点头像", avatar.get("action") == "click_fixed", avatar.get("action"))

        regex = re.compile(str(ready.get("pattern") or ""))
        check(f"{name} pattern 能匹配真实 available 行", bool(regex.search(AVAILABLE)))
        check(f"{name} pattern 能匹配真实 claimed 行", bool(regex.search(CLAIMED)))
        check(f"{name} pattern 不匹配无关 uiState 行", not regex.search(UNRELATED))
        check(f"{name} 非 optional 终验仍保留", not steps[-1].get("optional_if_missing"))
    check("至少检查到一份配置", seen >= 1, seen)

    # 两份配置的 WORKBUDDY steps 必须一致（mirror 规则）
    local = PROJECT_ROOT / "flow_configs.json"
    example = PROJECT_ROOT / "flow_configs.example.json"
    if local.is_file() and example.is_file():
        a = (json.loads(local.read_text(encoding="utf-8")).get("WORKBUDDY") or {}).get("steps")
        b = (json.loads(example.read_text(encoding="utf-8")).get("WORKBUDDY") or {}).get("steps")
        check("两份配置 WORKBUDDY steps 一致", a == b, "steps differ")


def test_source_wiring():
    print("[6] runner 源码接线")
    src = Path(ffr.__file__).read_text(encoding="utf-8")
    check("wait_for_log 分支处理 optional_if_missing",
          'bool(step.get("optional_if_missing", False))' in src
          and "日志等待未命中，按 optional 跳过" in src)
    wcl_src = Path(wcl.__file__).read_text(encoding="utf-8")
    check("verify() 先看 pattern", 'pattern = str(step.get("pattern") or "").strip()' in wcl_src)
    check("wait_log_pattern 用 since 过滤旧行", "ts < since" in wcl_src)


def main():
    test_pattern_hit()
    test_pattern_reject()
    test_verify_route()
    test_dispatch_optional()
    test_config()
    test_source_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
