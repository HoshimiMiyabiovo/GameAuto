# -*- coding: utf-8 -*-
"""回归：回声猎区两阶段战斗转阶段重开（2026-12-01，#560/#581 误判战败翻案）。

用户实锤：回声猎区节点战斗**分两阶段**，第 1 阶段打完会正常回到布阵页，
要重新布阵点「开始战斗」进第 2 阶段——11-30 #560 与 12-01 #581 两张回布阵页
取证帧都在 (~195,77) 稳定读到阶段指示「2/2」（置信度 1.00），旧规则
「离开过布阵页又回 deploy = 疑似战败」把两次转阶段都判成了战败：
节点 B 从未打下来（本周期已清标记只有 A），还把拟合/试玩/训练场整链拖挂。

修复：
- `_echo_deploy_phase_pending`：布阵页帧读到「2/2」（整框或前缀）→ 转阶段信号；
- `_echo_wait_battle_settled`：开打后回布阵页 + 「2/2」且未转过阶段 →
  重新布阵点「开始战斗」继续等收敛（限 1 次，防「2/2」另有含义时无限重打）；
- 没读到「2/2」或已转过仍回布阵页 → 维持战败/未开打判定（落证据）。

跑法：.venv\\Scripts\\python.exe tests\\suite_baijing_echo_phase_20261201.py
"""

import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_echo as be  # noqa: E402
import game_auto.runtime.baijing_fitting as bf  # noqa: E402

LOG = logging.getLogger("echo-phase-test")
FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


# ── 取证帧原样抄录 ────────────────────────────────────────────────
# 12-01 11:26:10 #581 布阵页当帧 OCR（原样摘录关键行，坐标按 1919x1079）
DEPLOY_FRAME_2_2 = [
    {"text": "12", "confidence": 1.0, "center": (349, 76)},
    {"text": "体质", "confidence": 1.0, "center": (987, 51)},
    {"text": "防御", "confidence": 1.0, "center": (1183, 51)},
    {"text": "攻击", "confidence": 1.0, "center": (1379, 51)},
    {"text": "专精", "confidence": 1.0, "center": (1579, 51)},
    {"text": "终端", "confidence": 1.0, "center": (1776, 51)},
    {"text": "2/2", "confidence": 1.0, "center": (197, 77)},
    {"text": "Esc", "confidence": 1.0, "center": (76, 119)},
    {"text": "意识幻城", "confidence": 1.0, "center": (194, 122)},
    {"text": "6/10 施放主动技能后触发", "confidence": 0.98, "center": (278, 253)},
    {"text": "开始战斗", "confidence": 1.0, "center": (1746, 980)},
]

# 同帧但阶段指示还停在「1/2」（模拟首段布阵页/真战败回布阵页）
DEPLOY_FRAME_1_2 = [
    dict(it, text="1/2") if it["text"] == "2/2" else dict(it)
    for it in DEPLOY_FRAME_2_2
]


def test_phase_detector():
    print("[1] 转阶段信号判定：整框「2/2」/前缀可认，「12/2」「1/2」不认")
    f = be._echo_deploy_phase_pending
    check("#581 真帧（含 2/2）→ True", f(DEPLOY_FRAME_2_2) is True)
    check("空帧 → False", f([]) is False and f(None) is False)
    check("1/2（首段布阵页/战败回页）→ False", f(DEPLOY_FRAME_1_2) is False)
    check("12/2 截断误配不认（防深度等级 12 拼接）",
          f([{"text": "12/2", "confidence": 1.0, "center": (197, 77)}]) is False)
    check("「2/2意识幻城」拼接前缀 → True",
          f([{"text": "2/2意识幻城", "confidence": 1.0, "center": (197, 100)}]) is True)
    check("属性数字（无 2/2）→ False", f(DEPLOY_FRAME_2_2[:6]) is False)


class FakeTime:
    """脚本化时钟：每次 time() 前进 step 秒；sleep 只记账不等待。"""

    def __init__(self, step=0.05):
        self.t = 0.0
        self.step = step
        self.sleeps = []

    def time(self):
        self.t += self.step
        return self.t

    def sleep(self, s):
        self.sleeps.append(float(s))
        self.t += float(s)


def _run_wait_settled(pages, deadline_sec=100.0, fake_time=None, repeat_last=False):
    """按脚本逐帧跑 _echo_wait_battle_settled，桩全打在 baijing_fitting 上
    （wait_settled / deploy_and_start 都是函数体内 lazy import）。
    repeat_last=True 时脚本耗尽后停留末帧（测 30s 闸这类多次轮询场景）。"""
    seq = list(pages)
    clicks = {"n": 0}
    holder = {"last": None}

    def fake_page_now(logger, hwnd):
        assert seq or repeat_last, "页面脚本耗尽（流程没按预期收敛）"
        if not seq:
            return holder["last"]
        holder["last"] = seq[0]
        return seq.pop(0)

    ft = fake_time or FakeTime()
    deadline = ft.time() + deadline_sec
    with patch.object(bf, "_page_now", fake_page_now), \
         patch.object(bf, "_wait_deploy_settled", return_value=True), \
         patch.object(bf, "_click", side_effect=lambda *a, **k: clicks.__setitem__(
             "n", clicks["n"] + 1) or True), \
         patch.object(be, "_echo_map_confirmed",
                      side_effect=lambda items: any(
                          "猎区地图" in str(it.get("text") or "") for it in items or [])), \
         patch.object(be, "time", ft):
        ok, reason, items = be._echo_wait_battle_settled(LOG, "hwnd-stub", None, deadline)
    return ok, reason, clicks["n"], seq


def test_phase_transition_restarts():
    print("[2] 转阶段重开：回布阵页+2/2 → 重新布阵开打 → 打完回地图算完成")
    pages = [
        ("unknown", [{"text": "战斗中", "confidence": 1.0, "center": (960, 540)}]),
        ("deploy", DEPLOY_FRAME_2_2),          # 第 1 阶段打完回布阵页（#581 现场）
        ("unknown", [{"text": "战斗中", "confidence": 1.0, "center": (960, 540)}]),
        ("map", [{"text": "猎区地图", "confidence": 1.0, "center": (960, 300)}]),
    ]
    ok, reason, clicks, leftover = _run_wait_settled(pages)
    check("最终成功回猎区地图", ok is True and reason == "map", (ok, reason))
    check("转阶段重开点了 1 次「开始战斗」", clicks == 1, clicks)
    check("页面脚本走完", leftover == [], leftover)


def test_defeat_without_phase_marker():
    print("[3] 无「2/2」回布阵页仍判战败（不盲点重开）")
    pages = [
        ("unknown", [{"text": "战斗中", "confidence": 1.0, "center": (960, 540)}]),
        ("deploy", DEPLOY_FRAME_1_2),          # 没有 2/2 → 维持 #560 旧口径
    ]
    ok, reason, clicks, _left = _run_wait_settled(pages)
    check("判失败", ok is False, (ok, reason))
    check("原因是战败/未开打口径", "退回布阵页" in reason and "战败" in reason, reason)
    check("零重开点击", clicks == 0, clicks)


def test_restart_bounded():
    print("[4] 转阶段只重开 1 次：第 2 次回布阵页判失败（防 2/2 另有含义无限重打）")
    pages = [
        ("unknown", [{"text": "战斗中", "confidence": 1.0, "center": (960, 540)}]),
        ("deploy", DEPLOY_FRAME_2_2),          # 第 1 次转阶段 → 重开
        ("unknown", [{"text": "战斗中", "confidence": 1.0, "center": (960, 540)}]),
        ("deploy", DEPLOY_FRAME_2_2),          # 又回布阵页 → 重开额度已用完
    ]
    ok, reason, clicks, _left = _run_wait_settled(pages)
    check("判失败", ok is False, (ok, reason))
    check("仍是战败口径（非转阶段文案）", "退回布阵页" in reason, reason)
    check("只点过 1 次重开", clicks == 1, clicks)


def test_no_start_30s_rule_intact():
    print("[5] 开场 30s 未开打规则保持：哪怕帧里有 2/2 也不重开（seen_non_deploy 闸）")
    # 每次时钟调用 +10s：started 后第 4 次调用就跨过 30s 闸
    pages = [("deploy", DEPLOY_FRAME_2_2)]
    ft = FakeTime(step=10.0)
    ok, reason, clicks, _left = _run_wait_settled(
        pages, deadline_sec=100.0, fake_time=ft, repeat_last=True)
    check("判失败", ok is False, (ok, reason))
    check("原因含未开打口径", "战败/未开打" in reason, reason)
    check("零重开点击（开局没离开过布阵页不算转阶段）", clicks == 0, clicks)


def test_restart_start_click_failure():
    print("[6] 转阶段重开点「开始战斗」没生效 → 带原因失败，不空转")
    seq = [
        ("unknown", [{"text": "战斗中", "confidence": 1.0, "center": (960, 540)}]),
        ("deploy", DEPLOY_FRAME_2_2),
        ("deploy", DEPLOY_FRAME_2_2),   # 第 1 次点击后复核：仍在布阵页
        ("deploy", DEPLOY_FRAME_2_2),   # 第 2 次点击后复核：仍在布阵页
    ]
    clicks = {"n": 0}
    ft = FakeTime()

    def fake_page_now(logger, hwnd):
        assert seq, "页面脚本耗尽"
        return seq.pop(0)

    deadline = ft.time() + 100.0
    with patch.object(bf, "_page_now", fake_page_now), \
         patch.object(bf, "_wait_deploy_settled", return_value=True), \
         patch.object(bf, "_click", side_effect=lambda *a, **k: clicks.__setitem__(
             "n", clicks["n"] + 1) or True), \
         patch.object(bf, "BATTLE_START_MAX_ATTEMPTS", 2), \
         patch.object(be, "time", ft):
        ok, reason, _items = be._echo_wait_battle_settled(
            LOG, "hwnd-stub", None, deadline)
    check("判失败", ok is False, (ok, reason))
    check("原因是转阶段未开打", "转阶段重新布阵未开打" in reason, reason)
    check("按补点上限点满 2 次", clicks["n"] == 2, clicks)


def main():
    test_phase_detector()
    test_phase_transition_restarts()
    test_defeat_without_phase_marker()
    test_restart_bounded()
    test_no_start_30s_rule_intact()
    test_restart_start_click_failure()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
