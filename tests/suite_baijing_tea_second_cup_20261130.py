# -*- coding: utf-8 -*-
"""白荆回廊午后茶憩：第 2 杯不再提供时按会话自然结束（2026-11-30 #559）。

现场：11-29 #547、11-30 #559 连续两天第 1 杯受理后，第 2 杯 90s 轮询不到
「喝茶/再来一杯」，画面停在茶憩房间（只剩 结束茶憩/茶憩纪念函），旧逻辑落
失败；随后 `_drive_tea_summary` 点「结束茶憩」照样能等到摘要。说明这局游戏
只提供了一杯，不是卡死。补丁：第 2 杯轮询落空且前一杯已受理 → 记日志按自然
结束处理，继续走「结束茶憩」摘要；摘要仍是唯一完成证据（不放宽成功口径）。
第 1 杯轮询落空仍是失败。

跑法：.venv\\Scripts\\python.exe tests\\suite_baijing_tea_second_cup_20261130.py
"""

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_common as bcommon  # noqa: E402
import game_auto.runtime.baijing_scene as bscene  # noqa: E402
import game_auto.runtime.baijing_task_handlers as bd  # noqa: E402
import game_auto.runtime.baijing_tasklist as btasklist  # noqa: E402

LOG = logging.getLogger("tea-second-cup-test")
FAILS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  PASS {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {extra}")


class FakeTime:
    def __init__(self):
        self.t = 0.0

    def time(self):
        self.t += 0.05
        return self.t

    def monotonic(self):
        self.t += 0.05
        return self.t

    def sleep(self, s):
        self.t += float(s)


class TeaEnv:
    """按需提供喝茶按钮：single_cup=True 时只给第 1 杯，第 2 杯轮询落空。"""

    def __init__(self, single_cup=True, summary=True):
        self.single_cup = single_cup
        self.summary = summary
        self.offered = 0
        self.clicks = []
        self.ratios = []
        self.failures = []
        self._saved = {}

    def _wait(self, logger, hwnd, markers, timeout=6.0, stop_check=None, frac_region=None):
        if tuple(markers) == tuple(bd.TEA_SELECT_MARKERS):
            return False
        if tuple(markers) == tuple(bd.TEA_SCENE_MARKERS):
            return True
        if tuple(markers) == tuple(bd.TEA_SUMMARY_MARKERS):
            return self.summary
        return False

    def _ocr(self, logger, texts, hwnd, frac_region=None, min_conf=0.5, exclude=()):
        t = tuple(texts)
        if t == tuple(bd.TEA_DRINK_TEXTS):
            limit = 1 if self.single_cup else 2
            if self.offered < limit:
                self.offered += 1
                return {"text": "再来一杯", "confidence": 0.9, "center": (1701, 946)}
            return None
        if t == tuple(bd.TEA_TOPIC_MENU_MARKERS):
            if self.offered:
                return {"text": "选择话题", "confidence": 0.9, "center": (1445, 388)}
            return None
        if t == tuple(bd.TEA_SUMMARY_MARKERS) and self.summary:
            return {"text": "茶憩结束", "confidence": 0.9, "center": (960, 540)}
        if any(m in texts for m in bd.REST_ROOM_MARKERS):
            return {"text": "拜访他人", "confidence": 0.8, "center": (1338, 1004)}
        if t == tuple(bd.TEA_CONFIRM_MARKERS):
            return {"text": "是否前往茶憩?", "confidence": 0.9, "center": (952, 478)}
        return None

    def _ratio(self, logger, hwnd, ratio, label=""):
        self.ratios.append((tuple(ratio), label))
        return (int(ratio[0] * 1920), int(ratio[1] * 1080))

    def install(self):
        fake_time = FakeTime()
        pairs = {
            "_find_row_button": lambda *a, **k: (1700, 346),
            "_pyautogui_click_guarded": lambda x, y, *a, **k: self.clicks.append((x, y)),
            "_wait_page_markers": self._wait,
            "_ocr_best_match": self._ocr,
            "_click_ratio": self._ratio,
            "_return_to_task_panel": lambda *a, **k: True,
            "_record_step_failure": lambda logger, hwnd, step, detail: self.failures.append((step, detail)),
            "_ensure_window": lambda logger, hwnd: hwnd,
            "_window_region": lambda hwnd: (0, 0, 1920, 1080),
            "_scene_results": lambda logger, hwnd=None: [],
            "time": fake_time,
            "_sleep": lambda s, stop_check=None: (fake_time.sleep(s) or True),
        }
        for name, value in pairs.items():
            for m in (bd, bcommon, bscene, btasklist):
                if hasattr(m, name):
                    self._saved[(id(m), name)] = (m, name, getattr(m, name))
                    setattr(m, name, value)

    def restore(self):
        for m, name, orig in self._saved.values():
            setattr(m, name, orig)


def run_tea(single_cup):
    env = TeaEnv(single_cup=single_cup)
    env.install()
    try:
        ok = bd._handle_tea_break_task(LOG, 1)
    finally:
        env.restore()
    return ok, env


def test_single_cup_is_natural_end():
    print("[1] 只提供 1 杯：第 2 杯轮询落空 → 自然结束，照样等摘要判成功")
    ok, env = run_tea(single_cup=True)
    check("返回 True（摘要出现）", ok is True, ok)
    check("不为第 2 杯落失败证据", env.failures == [], env.failures)
    summary_clicks = [r for r, label in env.ratios if "摘要" in label]
    check("点过摘要区域", len(summary_clicks) == 1, env.ratios)


def test_first_cup_missing_still_fails():
    print("[2] 第 1 杯就轮询不到：维持失败（不放宽口径）")
    env = TeaEnv(single_cup=True, summary=False)
    env.install()
    try:
        # 让第 1 杯也不提供：offered 预置到上限；同时没有摘要可等
        env.offered = 1
        ok = bd._handle_tea_break_task(LOG, 1)
    finally:
        env.restore()
    check("返回 False", ok is False, ok)
    check("落了一条午后茶憩失败记录",
          any(step == "午后茶憩" for step, _ in env.failures), env.failures)


def test_source_branch():
    print("[3] 源码分支：第 2 杯只在前一杯已受理时自然结束")
    src = (PROJECT_ROOT / "src/game_auto/runtime/baijing_task_handlers.py").read_text(
        encoding="utf-8"
    )
    check("分支条件 rnd > 1 and cup_confirmed", "if rnd > 1 and cup_confirmed:" in src)
    check("日志写明自然结束", "按会话自然结束处理" in src)


def main():
    test_single_cup_is_natural_end()
    test_first_cup_missing_still_fails()
    test_source_branch()
    print(f"\n{'FAILED: ' + ', '.join(FAILS) if FAILS else 'ALL PASS'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
