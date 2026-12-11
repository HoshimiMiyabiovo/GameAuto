# -*- coding: utf-8 -*-
"""回归：重聚 CJ「一键刷任务」点击后开打核验（2026-12-06）。

事故：CJ 流程第 7 步点「一键刷任务」用的是 `confirm_type=none`，执行器只保证
「模板/OCR 找到了按钮 + 点击已发出」，点完界面有没有反应完全不看；CJ 流程又
到这一步就结束，没有后续验证。12-06 18:24 截图里任务表空、`剩余：/10` 没有
数字，流程仍报成功——按钮明显没点上。

实测真相（19:34 成功帧）：点完后工具左下日志面板会多出几行
（开始匹配 / 匹配成功 / 即将进入战斗…），没变就是没点上。本套件锁定：
  [1] 成功帧日志能命中、失败帧（只有初始化）不命中，OCR 缺字变体也能命中
  [2] ocr_find_any_text 对日志行做子串匹配（不要求整行相等）
  [3] tests/ci_suites.txt 已登记

（配置内容断言已按 2026-12-10 口径移除：flow_configs 属运行时可改数据。）

跑法：.venv\\Scripts\\python.exe tests\\suite_cj_start_verify_20261206.py
"""

from __future__ import annotations

import io
import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.ocr_click_tester as oct_mod  # noqa: E402

FAILURES = []
LOG = logging.getLogger("cj_start_verify_test")
LOG.addHandler(logging.NullHandler())

# 12-06 19:34 成功帧的左下日志（截图原文；不含账号标识）。
SUCCESS_LOG_LINES = [
    "[12-06 19:34:59]即将进入战斗",
    "[12-06 19:34:59]精灵背包已完成",
    "[12-06 19:34:59]双方阵容已生成",
    "[12-06 19:34:56]3V3匹配成功365367493",
    "[12-06 19:34:56]开始匹配",
    "[12-06 19:34:55]重铸完成",
    "[12-06 19:34:54]3V3精灵更换完成",
    "[12-06 19:34:54]一键连招成功",
]

# 12-06 18:24 失败帧：只有启动日志，任务表空、剩余无数字。
IDLE_LOG_LINES = [
    "[12-06 18:24:17]初始化完成",
    "[12-06 18:24:18]赛尔号重聚已加载成功",
    "[12-06 18:24:18]赛尔号重聚已加载成功",
]


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} — {detail}")
        FAILURES.append(name)


def _norm(text: str) -> str:
    return "".join(str(text or "").split())


def _log_hits(lines, targets):
    """按 OCR 归一化（去空白）后的子串匹配，返回命中的日志行。"""
    norm_targets = [_norm(t) for t in targets]
    return [
        line for line in lines
        if any(target and target in _norm(line) for target in norm_targets)
    ]


# ── [1] 成功/失败日志判定 ─────────────────────────────────────────────
def test_success_and_idle_fixtures():
    print("[1] 成功帧命中、失败帧不命中（用户两张截图原文）")
    targets = ["开始匹配", "匹配成功", "进入战斗"]
    hits = _log_hits(SUCCESS_LOG_LINES, targets)
    check("成功帧至少命中 1 条开打特征", len(hits) >= 1, hits)
    check("成功帧命中「即将进入战斗」",
          any("进入战斗" in h for h in hits), hits)
    idle_hits = _log_hits(IDLE_LOG_LINES, targets)
    check("失败帧（只有初始化）0 命中", not idle_hits, idle_hits)
    # OCR 常见缺字：即将→即；匹配成功夹在 3V3 长串里。
    variants = [
        "[12-06 19:34:59]即进入战斗",
        "[12-06 19:34:56]3V3包建匹配成功965367493",
    ]
    check("OCR 缺字变体仍能命中", bool(_log_hits(variants, targets)),
          _log_hits(variants, targets))


def test_ocr_matcher_accepts_log_lines():
    print("[2] ocr_find_any_text 对日志行做子串匹配（不要求整行相等）")
    targets = ["开始匹配", "匹配成功", "进入战斗"]
    rows = [
        {
            "text": line,
            "confidence": 0.99,
            "box": (0, i * 12, 120, i * 12 + 10),
            "center": (60, 100 + i * 12),
        }
        for i, line in enumerate(SUCCESS_LOG_LINES)
    ]
    with patch.object(oct_mod, "_ocr_scan", return_value=(rows, None, (0, 0, 200, 300))):
        hit = oct_mod.ocr_find_any_text(
            targets, LOG, hwnd=None, region=(0, 0, 200, 300), min_confidence=0.5
        )
    check("日志行命中 OCR 匹配器", hit is not None, hit)
    if hit:
        check("命中项是日志行（带时间戳）", "[" in str(hit.get("text")), hit.get("text"))


# ── [4] 双份配置契约 ──────────────────────────────────────────────────


# ── [3] CI 登记 ───────────────────────────────────────────────────────
def test_ci_registration():
    print("[3] tests/ci_suites.txt 已登记本套件")
    ci = (PROJECT_ROOT / "tests/ci_suites.txt").read_text(encoding="utf-8")
    check("CI 清单包含 suite_cj_start_verify_20261206.py",
          "suite_cj_start_verify_20261206.py" in ci)


def main():
    test_success_and_idle_fixtures()
    test_ocr_matcher_accepts_log_lines()
    test_ci_registration()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
