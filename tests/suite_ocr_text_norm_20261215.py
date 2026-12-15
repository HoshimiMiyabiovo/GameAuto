# -*- coding: utf-8 -*-
"""OCR 文本归一化收敛回归（2026-12-15）。

背景：`_norm_text` 曾有 6+ 份实现且口径不一——astudio/dumate/lingxi/raccoon
四份逐字相同，codearts 多 strip(_EDGE_SYMBOLS)，script_checklist 用
rstrip(".…")，nshm_launcher 去间隔点，ocr_click_tester._normalize_text 只去
空白+小写。现统一委托 `runtime/ocr_text.normalize_ocr_text`，本套件锁：
[1] 唯一实现 `normalize_ocr_text` 的语义（空白/省略号/间隔点/首尾装饰符/小写，
    数字小数点保留）；
[2] 各调用方模块的 `_norm_text` / `_norm` / `_normalize_text` 输出与唯一实现
    逐条一致，防止再各写一份；
[3] `ocr_poll.claim_budget` 的分相预算封顶与停止回调契约。
"""

import io
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from game_auto.runtime import (  # noqa: E402
    astudio_claim,
    codearts_claim,
    dumate_claim,
    lingxi_claim,
    nshm_daily,
    nshm_launcher,
    nshm_youli,
    ocr_click_tester,
    ocr_poll,
    ocr_text,
    raccoon_claim,
    script_checklist,
)

FAILURES = []


def check(label, ok, detail=None):
    print(f"  {'PASS' if ok else 'FAIL'} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


FIXTURES = [
    ("Uni ty", "unity"),
    ("限时每日福利", "限时每日福利"),
    ("闯·荡江湖", "闯荡江湖"),
    ("● 活动福利", "活动福利"),
    ("今日可领100积分…", "今日可领100积分"),
    ("任务...", "任务"),
    ("1.5元", "1.5元"),
    ("  A B\tC ", "abc"),
    ("", ""),
    (None, ""),
]


def test_canonical_semantics():
    print("[1] normalize_ocr_text 语义")
    for raw, expected in FIXTURES:
        got = ocr_text.normalize_ocr_text(raw)
        check(f"{raw!r} → {expected!r}", got == expected, got)


def test_all_modules_agree():
    print("[2] 各调用方模块输出与唯一实现一致")
    targets = [
        ("astudio_claim._norm_text", astudio_claim._norm_text),
        ("codearts_claim._norm_text", codearts_claim._norm_text),
        ("dumate_claim._norm_text", dumate_claim._norm_text),
        ("lingxi_claim._norm_text", lingxi_claim._norm_text),
        ("raccoon_claim._norm_text", raccoon_claim._norm_text),
        ("script_checklist._norm_text", script_checklist._norm_text),
        ("nshm_launcher._norm_text", nshm_launcher._norm_text),
        ("nshm_daily._norm", nshm_daily._norm),
        ("nshm_youli._norm", nshm_youli._norm),
        ("ocr_click_tester._normalize_text", ocr_click_tester._normalize_text),
    ]
    for name, fn in targets:
        mismatches = [
            (raw, fn(raw), expected)
            for raw, expected in FIXTURES
            if fn(raw) != expected
        ]
        check(name, not mismatches, mismatches[:2])


def test_claim_budget_contract():
    print("[3] claim_budget：分相预算封顶 / 停止回调")
    deadline, budgeted, stopped = ocr_poll.claim_budget(90, lambda: True)
    check("deadline 在未来（timeout_sec=90）", deadline > 0)
    check("budgeted 按请求值封顶（小请求原样返回）", budgeted(1.5) == 1.5, budgeted(1.5))
    check("budgeted 不低于 1s", budgeted(0.001) == 1.0, budgeted(0.001))
    check("budgeted 不吃到超过总预算", budgeted(10_000) <= 90.0, budgeted(10_000))
    check("stopped 透传 stop_check", stopped() is True)
    _deadline2, _budgeted2, stopped2 = ocr_poll.claim_budget(90, None)
    check("stop_check=None 视为未停止", stopped2() is False)


def main():
    test_canonical_semantics()
    test_all_modules_agree()
    test_claim_budget_contract()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
