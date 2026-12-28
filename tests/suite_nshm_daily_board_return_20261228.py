# -*- coding: utf-8 -*-
"""逆水寒日课「游历失败后停在游历页，回不到青崖书看板」回归（2026-12-28 #1097~#1100）。

事故现场（data/logs/auto_runner.log 13:09:54~13:10:25）：
  游历事件推进失败（#1096）后 `run_youli_daily` 直接返回，画面停在游历地图
  （20261228_131020_NSHM_DAILY_读周活跃奖励 取证帧）。随后 `run_daily_board` 的
  `_ensure_board` 里：`_ensure_main_world` 放行「日课/游历子页」，`_open_qingyashu`
  又对「已在游历页」直接返回 True（`青崖书被跳过`，游历子流程用）→ 旧 `_ensure_board`
  把游历页当成看板放行 → 主循环 30 轮空转（13:09:54~13:10:16 全是 33~39 区域的
  OCR），接着 100 进度（按兜底比例点在了游历地图上）、周活跃奖励、探域寻珍
  全在游历页上判失败（#1098/#1099），收尾「读不到看板」（#1100）—— 一批取证帧
  全是同一张游历地图。

修法（`nshm_daily_board._ensure_board`）：
  `_open_qingyashu` 回来先核对 `_is_qingyashu_page(results)`；停在游历/小镇模块页
  （`_is_youli_page` 或 `_is_module_open`）→ 按 ESC 退一层（04 篇游历路径：
  游历页 → … → ESC 回看板）→ `_wait_page` 等青崖书看板；等不到如实失败，
  不再把游历页当看板放行。

夹具：
  - YOULI_FRAME：#1098 实机失败帧（20261228_131020_读周活跃奖励）落库的 20 条
    游历地图文本（含「风雅宋」「离线交互」「游历」）；
  - BOARD_FRAME：青崖书判据文本（「青崖书」+「日课点进度」/「活力」）。

跑法：python tests/suite_nshm_daily_board_return_20261228.py
"""

import sys
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_daily_board as nd_board  # noqa: E402
from game_auto.runtime import nshm_youli as ny  # noqa: E402

W, H = 1920, 1080
RECT = (0, 0, W, H)
FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _row(text, conf, center):
    return {"text": text, "confidence": conf,
            "box": [center[0] - 60, center[1] - 20, 120, 40], "center": tuple(center)}


# ── #1098 实机失败帧落库文本（20261228_131020_NSHM_DAILY_读周活跃奖励）──────
YOULI_TEXTS = [
    "游历", "足迹", "玩法补领", "西域", "北境", "游历", "雪", "仙居原", "永夜星都",
    "境", "鬼", "风雅宋", "汴京", "市", "东极海", "离线交互", "磁州", "桃溪村",
    "前往航海", "杭州",
]
YOULI_FRAME = [_row(t, 0.98, (300 + (i % 5) * 300, 150 + (i // 5) * 120))
               for i, t in enumerate(YOULI_TEXTS)]
BOARD_FRAME = [
    _row("青崖书", 1.00, (300, 80)),
    _row("日课点进度", 1.00, (350, 950)),
    _row("活力", 0.98, (120, 300)),
]


class _Logger:
    def __init__(self):
        self.lines = []

    def _log(self, msg, *args):
        self.lines.append(msg % args if args else str(msg))

    info = debug = warning = error = _log


def _install_harness(open_results, wait_ok=True):
    """`_ensure_board` 的打桩：y 用真判页函数（ny）+ 桩 IO。"""
    calls = {"escape": 0, "wait_what": [], "ensure_main": 0, "open": 0}
    saved = {"youli": nd_board.common._youli, "sleep": nd_board.common._sleep}

    def fake_wait_page(logger, hwnd, predicate, stop_check, timeout, what=""):
        calls["wait_what"].append(what)
        frame = BOARD_FRAME if wait_ok else YOULI_FRAME
        return bool(predicate(frame)), frame

    y = types.SimpleNamespace(
        DEFAULT_STEP_TIMEOUT_SEC=ny.DEFAULT_STEP_TIMEOUT_SEC,
        _rect=lambda hwnd: RECT,
        _ensure_main_world=lambda logger, hwnd, stop_check: (
            calls.__setitem__("ensure_main", calls["ensure_main"] + 1),
            (True, "已在日课/游历界面", YOULI_FRAME))[1],
        _open_qingyashu=lambda logger, hwnd, step, stop_check, rect: (
            calls.__setitem__("open", calls["open"] + 1),
            (True, "已在游历页（青崖书被跳过）", open_results))[1],
        _is_qingyashu_page=ny._is_qingyashu_page,
        _is_youli_page=ny._is_youli_page,
        _is_module_open=ny._is_module_open,
        _press_escape=lambda logger: calls.__setitem__("escape", calls["escape"] + 1),
        _wait_page=fake_wait_page,
    )
    nd_board.common._youli = lambda: y
    nd_board.common._sleep = lambda sec, stop_check=None: True

    def restore():
        nd_board.common._youli = saved["youli"]
        nd_board.common._sleep = saved["sleep"]
    return calls, restore


def test_ensure_board_escapes_youli_page():
    print("[1] `_ensure_board` 停在游历页（#1098 实机文本）→ ESC 一层 → 青崖书看板")
    check("夹具是游历页判据（真 _is_youli_page）", ny._is_youli_page(YOULI_FRAME))
    check("夹具不是青崖书（真 _is_qingyashu_page）", not ny._is_qingyashu_page(YOULI_FRAME))
    calls, restore = _install_harness(YOULI_FRAME)
    try:
        ok, detail = nd_board._ensure_board(_Logger(), 1, {}, None)
    finally:
        restore()
    check("回到看板（True）", ok, detail)
    check("按了 1 次 ESC 从游历页退层", calls["escape"] == 1, calls)
    check("等的是「青崖书看板」", calls["wait_what"] == ["青崖书看板"], calls["wait_what"])
    check("说明里写明从游历/小镇页 ESC 回来", "ESC" in detail and "看板" in detail, detail)


def test_ensure_board_on_board_no_escape():
    print("[1b] 本来就在看板 → 直接过，不按 ESC")
    calls, restore = _install_harness(BOARD_FRAME)
    try:
        ok, detail = nd_board._ensure_board(_Logger(), 1, {}, None)
    finally:
        restore()
    check("看板上直接 True", ok, detail)
    check("没有按 ESC", calls["escape"] == 0, calls)


def test_ensure_board_esc_fails_honestly():
    print("[1c] ESC 一层仍没回到看板 → 如实失败（不再把游历页当看板放行）")
    calls, restore = _install_harness(YOULI_FRAME, wait_ok=False)
    try:
        ok, detail = nd_board._ensure_board(_Logger(), 1, {}, None)
    finally:
        restore()
    check("返回 False", not ok, detail)
    check("文案点名「游历/小镇页」与「没回到青崖书看板」",
          "游历/小镇页" in detail and "没回到青崖书看板" in detail, detail)
    check("还是按了 1 次 ESC 才判失败", calls["escape"] == 1, calls)


def main():
    test_ensure_board_escapes_youli_page()
    test_ensure_board_on_board_no_escape()
    test_ensure_board_esc_fails_honestly()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
