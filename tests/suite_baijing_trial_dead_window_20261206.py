# -*- coding: utf-8 -*-
"""回归：白荆回廊试玩链死窗口止损（2026-12-06 实机日志实锤）。

事故：角色试玩挂机中游戏窗口被关/最小化且还原失败，OCR 防护层按 2026-10-17
铁律拒回退全屏、每轮返回空帧（设计正确），但试玩链等待循环把空帧当 unknown
继续「挂机中… 页面=unknown」傻等 BATTLE_TIMEOUT_SEC=420s 才超时——窗口都没了
还有什么好等的。11-04 给 run_flow 步骤匹配加过 window_dead_timeout_sec 止损，
可试玩链是单步内长循环、绕过 run_flow 全程裸奔。

本套件锁定：
  [1] _window_unusable 判据（死句柄/最小化/零尺寸/异常 → 不可用；健康 → 可用）
  [2] 等待循环连续 WINDOW_DEAD_ABORT_STREAK 轮不可用 → 以 dead_window 中止，
      不再耗到 timeout；窗口抖动恢复（防护层 SW_RESTORE 成功）→ streak 清零继续等
  [3] _run_single_slot 对 dead_window 的失败文案与取证（含开战后内联循环）
  [4] 合约锁：守卫接线 4 处、ci_suites.txt 登记、旧套件打桩已补 _window_unusable
  [5] 全链打桩：挂机中窗口死亡 → run_trial_activity 快速失败并出窗口文案

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_baijing_trial_dead_window_20261206.py -q
"""

import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_trial as bt  # noqa: E402

FAILURES = []
LOG = logging.getLogger("baijing_dead_window_test")
LOG.addHandler(logging.NullHandler())


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} — {detail}")
        FAILURES.append(name)


# ── [1] 窗口活性判据 ──────────────────────────────────────────────────
def test_window_unusable_predicate():
    print("[1] _window_unusable 判据（与 _ensure_window_region 同口径）")
    check("hwnd 为空 → 不可用", bt._window_unusable(None) is True)
    check("hwnd=0 → 不可用", bt._window_unusable(0) is True)
    with patch("win32gui.IsWindow", return_value=False), \
         patch("win32gui.IsIconic", return_value=False), \
         patch("win32gui.GetWindowRect", return_value=(0, 0, 100, 100)):
        check("句柄已销毁 → 不可用（12-06 事故形态：窗口被关）",
              bt._window_unusable(123) is True)
    with patch("win32gui.IsWindow", return_value=True), \
         patch("win32gui.IsIconic", return_value=True):
        check("最小化 → 不可用（还原交给 OCR 防护层自动 SW_RESTORE）",
              bt._window_unusable(123) is True)
    with patch("win32gui.IsWindow", return_value=True), \
         patch("win32gui.IsIconic", return_value=False), \
         patch("win32gui.GetWindowRect", return_value=(0, 0, 0, 0)):
        check("零尺寸矩形 → 不可用", bt._window_unusable(123) is True)
    with patch("win32gui.IsWindow", return_value=True), \
         patch("win32gui.IsIconic", return_value=False), \
         patch("win32gui.GetWindowRect", side_effect=RuntimeError("boom")):
        check("GetWindowRect 异常 → 不可用（宁可止损不空转）",
              bt._window_unusable(123) is True)
    with patch("win32gui.IsWindow", return_value=True), \
         patch("win32gui.IsIconic", return_value=False), \
         patch("win32gui.GetWindowRect", return_value=(100, 200, 2019, 1279)):
        check("健康窗口 → 可用（继续正常等待）", bt._window_unusable(123) is False)


# ── [2] 等待循环止损 ──────────────────────────────────────────────────
def test_wait_battle_settled_aborts():
    print("[2] 挂机等待：死窗口连续 3 轮 → dead_window 中止（不再空转 420s）")
    calls = {"window": 0, "page": 0}

    def _unusable(hwnd):
        calls["window"] += 1
        return True

    def _page(logger, hwnd):
        calls["page"] += 1
        return "unknown", []

    with patch.object(bt, "_window_unusable", side_effect=_unusable), \
         patch.object(bt, "_trial_page_now", side_effect=_page), \
         patch.object(bt.time, "sleep"):
        ok, page, items = bt._wait_battle_settled(LOG, 123, None)
    check("返回 (False, dead_window)", (ok, page) == (False, "dead_window"), (ok, page))
    check("只查了 3 轮窗口、扫了 2 帧就中止",
          calls["window"] == bt.WINDOW_DEAD_ABORT_STREAK
          and calls["page"] == bt.WINDOW_DEAD_ABORT_STREAK - 1, calls)


def test_streak_resets_on_recovery():
    print("[2b] 窗口短暂抖动又恢复（防护层还原成功场景）→ streak 清零继续等")
    pattern = [True, True, False]   # 周期性：最多连续 2 轮不可用，不触发闸门
    state = {"i": 0}
    pages = ["battle", "battle", "battle", "battle", "battle", "result"]

    def _unusable(hwnd):
        v = pattern[state["i"] % len(pattern)]
        state["i"] += 1
        return v

    def _page(logger, hwnd):
        return pages.pop(0), []

    with patch.object(bt, "_window_unusable", side_effect=_unusable), \
         patch.object(bt, "_trial_page_now", side_effect=_page), \
         patch.object(bt.time, "sleep"):
        ok, page, _ = bt._wait_battle_settled(LOG, 123, None)
    check("抖动不误触发，等到 result 正常返回", (ok, page) == (True, "result"), (ok, page))
    check("窗口检查做了 6 轮（> 闸门值），全靠 streak 清零撑住", state["i"] == 6, state["i"])


def test_wait_trial_page_aborts():
    print("[2c] 等活动页/试玩页：死窗口连续 3 轮 → dead_window 中止")
    with patch.object(bt, "_window_unusable", return_value=True), \
         patch.object(bt, "_trial_page_now", side_effect=lambda l, h: ("unknown", [])), \
         patch.object(bt.time, "sleep"):
        ok, page, _ = bt._wait_trial_page(LOG, 123, "hub", 10.0, None)
    check("等 hub 中止为 dead_window", (ok, page) == (False, "dead_window"), (ok, page))


def test_back_to_trial_page_aborts():
    print("[2d] 结算后回试玩页：死窗口连续 3 轮 → dead_window 中止")
    with patch.object(bt, "_window_unusable", return_value=True), \
         patch.object(bt, "_trial_page_now", side_effect=lambda l, h: ("unknown", [])), \
         patch.object(bt, "_click", return_value=(1, 1)), \
         patch.object(bt.time, "sleep"):
        ok, page, _ = bt._back_to_trial_page(LOG, 123, "result", [], None)
    check("回试玩页中止为 dead_window", (ok, page) == (False, "dead_window"), (ok, page))


# ── [3] 单槽失败文案与取证 ────────────────────────────────────────────
def test_run_single_slot_dead_window_detail():
    print("[3] 挂机结算 dead_window → 失败文案点明窗口已关闭，并落 1 条取证")
    out = {}
    with patch.object(bt, "_ocr_best_match",
                      return_value={"text": "开始试玩", "center": (5, 5)}), \
         patch.object(bt, "_pyautogui_click_guarded"), \
         patch.object(bt, "_window_unusable", return_value=False), \
         patch.object(bt, "_click", return_value=(1, 1)), \
         patch.object(bt, "_wait_page", return_value=(True, "team", [])), \
         patch.object(bt, "_trial_page_now",
                      side_effect=[("deploy", []), ("battle", [])]), \
         patch.object(bt, "_wait_deploy_settled", return_value=True), \
         patch.object(bt, "_wait_battle_settled", return_value=(False, "dead_window", [])), \
         patch.object(bt, "_record_failure") as rec, \
         patch.object(bt.time, "sleep"):
        state = bt._run_single_slot(LOG, 123, None, out)
    check("槽位判 failed", state == "failed", state)
    check("step=挂机结算", out.get("step") == "挂机结算", out.get("step"))
    check("文案点明窗口已关闭", "窗口" in str(out.get("detail")), out.get("detail"))
    check("取证落库 1 条", rec.call_count == 1, rec.call_count)


def test_run_single_slot_inline_loop_aborts():
    print("[3b] 开战后等布阵/战斗的内联循环：死窗口连续 3 轮 → 中止不再等满 20s")
    out = {}
    page_calls = {"n": 0}

    def _page(logger, hwnd):
        page_calls["n"] += 1
        return "unknown", []

    with patch.object(bt, "_ocr_best_match",
                      return_value={"text": "开始试玩", "center": (5, 5)}), \
         patch.object(bt, "_pyautogui_click_guarded"), \
         patch.object(bt, "_click", return_value=(1, 1)), \
         patch.object(bt, "_wait_page", return_value=(True, "team", [])), \
         patch.object(bt, "_trial_page_now", side_effect=_page), \
         patch.object(bt, "_window_unusable", return_value=True), \
         patch.object(bt, "_record_failure"), \
         patch.object(bt.time, "sleep"):
        state = bt._run_single_slot(LOG, 123, None, out)
    check("槽位判 failed", state == "failed", state)
    check("step=作战开始", out.get("step") == "作战开始", out.get("step"))
    check("文案带 dead_window", "dead_window" in str(out.get("detail")), out.get("detail"))
    check("只扫了 2 帧就中止（未耗满 20s）",
          page_calls["n"] == bt.WINDOW_DEAD_ABORT_STREAK - 1, page_calls)


# ── [4] 合约锁 ────────────────────────────────────────────────────────
def test_contract_locks():
    print("[4] 合约锁：守卫接线覆盖 / CI 登记 / 旧套件打桩")
    src = (PROJECT_ROOT / "src/game_auto/runtime/baijing_trial.py").read_text(encoding="utf-8")
    check("WINDOW_DEAD_ABORT_STREAK = 3 已定义", "WINDOW_DEAD_ABORT_STREAK = 3" in src)
    hits = src.count("_abort_dead_window(logger, hwnd)")
    check("守卫接线 4 处（等活动页/挂机结算/回试玩页/开战后内联循环）", hits == 4, hits)
    ci = (PROJECT_ROOT / "tests/ci_suites.txt").read_text(encoding="utf-8")
    check("ci_suites.txt 登记本套件", "suite_baijing_trial_dead_window_20261206.py" in ci)
    old = (PROJECT_ROOT / "tests/suite_baijing_trial_20261119.py").read_text(encoding="utf-8")
    stubs = old.count('patch.object(bt, "_window_unusable"')
    check("旧套件打桩已补 _window_unusable（桩 hwnd=123 真实 win32 下必判死）",
          stubs >= 2, stubs)


# ── [5] 全链打桩 ──────────────────────────────────────────────────────
class _Script:
    """按脚本返回页面；点击一律成功，不碰真实游戏。"""

    def __init__(self, pages):
        self.pages = list(pages)

    def page_now(self, logger, hwnd):
        return (self.pages.pop(0) if self.pages else "unknown"), []

    def click(self, logger, hwnd, point, label=""):
        return (1, 1)


def test_flow_dead_window_mid_battle():
    print("[5] 全链：挂机中窗口死亡 → run_trial_activity 快速失败并出窗口文案")
    script = _Script(["hub", "trial", "trial", "deploy", "battle", "battle", "battle"])
    with patch.object(bt, "_trial_page_now", side_effect=script.page_now), \
         patch.object(bt, "_window_unusable", return_value=True), \
         patch.object(bt, "_ocr_best_match", return_value={"text": "ok", "center": (5, 5)}), \
         patch.object(bt, "_pyautogui_click_guarded"), \
         patch.object(bt, "_click", side_effect=script.click), \
         patch.object(bt, "_wait_page", return_value=(True, "team", [])), \
         patch.object(bt, "_wait_deploy_settled", return_value=True), \
         patch.object(bt, "_record_failure"), \
         patch.object(bt.time, "sleep"), \
         patch("game_auto.runtime.baijing_scene._ensure_main_ui", return_value=True):
        out = bt.run_trial_activity(LOG, 123)
    check("整链失败", out.get("ok") is False, out.get("detail"))
    check("停在挂机结算", out.get("step") == "挂机结算", out.get("step"))
    check("文案点明窗口已关闭", "窗口" in str(out.get("detail")), out.get("detail"))
    check("脚本页全部按预期消费（无多余空转轮）", len(script.pages) == 0, script.pages)


def main():
    test_window_unusable_predicate()
    test_wait_battle_settled_aborts()
    test_streak_resets_on_recovery()
    test_wait_trial_page_aborts()
    test_back_to_trial_page_aborts()
    test_run_single_slot_dead_window_detail()
    test_run_single_slot_inline_loop_aborts()
    test_contract_locks()
    test_flow_dead_window_mid_battle()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
