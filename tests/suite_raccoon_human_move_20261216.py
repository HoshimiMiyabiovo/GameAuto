# -*- coding: utf-8 -*-
"""小浣熊签到「人手缓动移鼠」回归（2026-12-16）。

用户口径：小浣熊签到点击不要瞬间把鼠标挪过去点，要一点点模拟人手的
「启动 → 滑行 → 停止」再点击。实现：
- foreground_flow_runner 新增 min-jerk 缓动轨迹 + 分步 moveTo（_pause=False），
  _pyautogui_click_guarded / _pyautogui_click_held 增加 human_move 开关
  （默认 False：旧流程仍是一步 moveTo，旧套件口径不变）；
- window_ops.click_window_local(..., human_move=True) 透传；
- raccoon_claim 的「领取积分 / 我知道了 / 补点」三处统一走 `rc._click`（包装固定
  `human_move=True`，仍保持 3 参签名让旧打桩可拦截）。

本套件锁行为：
  [1] 缓动曲线/轨迹：起止慢、末点精确、沿路径单调推进且不偏离目标走廊；
  [2] _human_move_to：多次 moveTo、每步 _pause=False、终到目标、步间隔合计≈时长；
  [3] 点击时序：多步缓动 → 停稳 sleep → mouseDown → 按住 sleep → mouseUp；
  [4] 默认 human_move=False 仍是单次 moveTo（其它流程不受影响）；
  [5] 接线：_click_window_local → _pyautogui_click_guarded、window_ops 透传；
  [6] raccoon_claim 三处点击统一走 rc._click，且 rc._click 固定透传 human_move=True。

跑法：.venv\\Scripts\\python.exe tests\\suite_raccoon_human_move_20261216.py
"""

import io
import logging
import random
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.raccoon_claim as rc  # noqa: E402
import game_auto.runtime.window_ops as wops  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  <- {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def test_ease_and_path():
    print("[1] 缓动曲线与轨迹")
    check("时长：近距离取下限、远距离封顶、中距在两者之间",
          ffr._human_move_duration(1) == ffr.HUMAN_MOVE_MIN_SEC
          and ffr._human_move_duration(5000) == ffr.HUMAN_MOVE_MAX_SEC
          and ffr.HUMAN_MOVE_MIN_SEC < ffr._human_move_duration(600) < ffr.HUMAN_MOVE_MAX_SEC,
          (ffr._human_move_duration(1), ffr._human_move_duration(600), ffr._human_move_duration(5000)))
    check("min-jerk：0→0、1→1、中点 0.5 且起止速度接近 0",
          ffr._human_ease(0.0) == 0.0 and ffr._human_ease(1.0) == 1.0
          and abs(ffr._human_ease(0.5) - 0.5) < 1e-9
          and ffr._human_ease(0.02) < 0.001 and 1.0 - ffr._human_ease(0.98) < 0.001,
          (ffr._human_ease(0.02), ffr._human_ease(0.5), ffr._human_ease(0.98)))
    start, end = (100, 100), (900, 500)
    pts = ffr._human_move_path(start, end, duration=0.4)
    check("轨迹多步且末点精确等于目标、不含起点（不瞬移）",
          len(pts) >= 8 and pts[-1] == end and start not in pts, (len(pts), pts[:2], pts[-2:]))
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = (dx * dx + dy * dy) ** 0.5
    proj = [((x - start[0]) * dx + (y - start[1]) * dy) / (dist * dist) for x, y in pts]
    check("沿位移方向单调推进（不来回折返）",
          all(b >= a - 1e-9 for a, b in zip(proj, proj[1:])), proj)
    check("整条轨迹不偏离目标直线 > 4px（小弧线只为人手化，不点偏）",
          max(abs((x - start[0]) * (-dy) + (y - start[1]) * dx) / dist for x, y in pts) <= 4.0)
    steps = [((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
             for a, b in zip([start] + pts, pts)]
    mid_idx = len(steps) // 2
    check("起步/收尾单步位移明显小于中段（启动/停止慢）",
          max(steps[:3]) < steps[mid_idx] and steps[-1] < steps[mid_idx],
          (steps[:3], steps[mid_idx], steps[-1]))
    pts2 = ffr._human_move_path(start, end, duration=0.4, rng=random.Random(7))
    check("带随机轻抖仍精确落在目标（rng 只影响弧/抖动）",
          len(pts2) >= 8 and pts2[-1] == end, pts2[-2:])
    check("光标已在目标上 → 不绕圈，单点收口",
          ffr._human_move_path((50, 60), (50, 60)) == [(50, 60)])


def test_human_move_to():
    print("[2] _human_move_to：分步移动 / 关闭 pyautogui PAUSE / 总耗时有界")
    moves = []
    sleeps = []
    with patch.object(ffr.pyautogui, "position", lambda: (10, 20)), \
            patch.object(ffr.pyautogui, "moveTo",
                         lambda *a, **k: moves.append((a, k))), \
            patch.object(ffr.time, "sleep", lambda s: sleeps.append(float(s))):
        n = ffr._human_move_to(410, 320)
    check("分步 moveTo 多次（不是瞬间一步）", n >= 8 and len(moves) == n, (n, len(moves)))
    check("每一步都关闭 pyautogui 默认 PAUSE（_pause=False）",
          all(kw.get("_pause") is False for _a, kw in moves), moves[:2])
    check("最后一步精确落在目标坐标",
          bool(moves) and tuple(moves[-1][0])[:2] == (410, 320), moves[-1:] if moves else None)
    total = sum(sleeps)
    dur = ffr._human_move_duration(((410 - 10) ** 2 + (320 - 20) ** 2) ** 0.5)
    check("步间隔 sleep 合计约等于缓动时长（不会退化成即时落点）",
          0.5 * dur <= total <= dur + 1e-6 and len(sleeps) == len(moves) - 1,
          (len(sleeps), total, dur))


def test_click_order():
    print("[3] 点击时序：缓动多步 → 停稳 → down → 按住 → up")
    events = []
    with patch.object(ffr.pyautogui, "position", lambda: (0, 0)), \
            patch.object(ffr.pyautogui, "moveTo",
                         lambda *a, **k: events.append(("move", a, k))), \
            patch.object(ffr.pyautogui, "mouseDown",
                         lambda *a, **k: events.append(("down", a, k))), \
            patch.object(ffr.pyautogui, "mouseUp",
                         lambda *a, **k: events.append(("up", a, k))), \
            patch.object(ffr.time, "sleep",
                         lambda s: events.append(("sleep", round(float(s), 6)))):
        ffr._pyautogui_click_held(500, 300, 0.06, human_move=True)
    move_events = [e for e in events if e[0] == "move"]
    check("缓动阶段多次 moveTo 且都带 _pause=False",
          len(move_events) >= 8 and all(e[2].get("_pause") is False for e in move_events),
          len(move_events))
    check("最后一步 moveTo 到目标 (500, 300)",
          bool(move_events) and tuple(move_events[-1][1])[:2] == (500, 300),
          move_events[-1:] if move_events else None)
    kinds = [e[0] for e in events]
    down_idx = kinds.index("down") if "down" in kinds else -1
    check("停稳 sleep 后才 mouseDown（不是落点瞬间触发）",
          down_idx == len(events) - 3
          and events[down_idx - 1] == ("sleep", round(ffr.HUMAN_CLICK_SETTLE_SEC, 6)),
          events[-5:])
    check("按住 0.06s 后 mouseUp（hold 语义不变）",
          kinds.count("down") == 1 and kinds.count("up") == 1
          and events[down_idx + 1] == ("sleep", 0.06) and kinds[-1] == "up",
          events[-4:])


def test_default_unchanged():
    print("[4] 默认 human_move=False：仍是单次 moveTo 落点（其它流程/旧套接口径）")
    events = []
    with patch.object(ffr.pyautogui, "moveTo",
                      lambda *a, **k: events.append(("move", a, k))), \
            patch.object(ffr.pyautogui, "mouseDown",
                         lambda *a, **k: events.append(("down", a, k))), \
            patch.object(ffr.pyautogui, "mouseUp",
                         lambda *a, **k: events.append(("up", a, k))), \
            patch.object(ffr.time, "sleep",
                         lambda s: events.append(("sleep", round(float(s), 6)))):
        ffr._pyautogui_click_held(500, 300, 0.06)
    check("只调用一次 moveTo（无缓动、无停稳 sleep）",
          [e[0] for e in events] == ["move", "down", "sleep", "up"]
          and tuple(events[0][1])[:2] == (500, 300),
          events)


def test_wiring():
    print("[5] 接线：_click_window_local → guarded；window_ops 透传 human_move")
    guarded = []
    with patch.object(ffr, "_window_rect", lambda _h: (10, 20, 800, 600)), \
            patch.object(ffr, "_release_modifier_keys", lambda: None), \
            patch.object(ffr, "_focus_window", lambda *a, **k: None), \
            patch.object(ffr, "_foreground_click_block_reason", lambda *a, **k: ""), \
            patch.object(ffr, "_pyautogui_click_guarded",
                         lambda *a, **k: guarded.append((a, k))):
        ok = ffr._click_window_local(1, 100, 200, human_move=True)
        ffr._click_window_local(1, 100, 200)
    check("human_move=True 透传到点击收口（坐标为窗口局部→屏幕换算）",
          ok is True and guarded[0][1].get("human_move") is True
          and tuple(guarded[0][0][:2]) == (110, 220), guarded)
    check("默认调用 human_move=False（不影响其它调用点）",
          guarded[1][1].get("human_move") is False, guarded[1][1])

    forwarded = []
    with patch("game_auto.runtime.foreground_flow_runner._click_window_local",
               lambda *a, **k: forwarded.append((a, k)) or True):
        ok1 = wops.click_window_local(1234, 55, 66, human_move=True)
        ok2 = wops.click_window_local(1234, 55, 66)
    check("window_ops.click_window_local 透传 human_move（True/默认 False）",
          ok1 is True and ok2 is True
          and forwarded[0][0] == (1234, 55, 66)
          and forwarded[0][1].get("human_move") is True
          and forwarded[1][1].get("human_move") is False,
          forwarded)


def test_raccoon_click_ack_human_move():
    print("[6] raccoon_claim：点击统一走 _click，且 _click 固定 human_move=True")
    log = logging.getLogger("GameAutomation.test_raccoon_human_move")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    clicks = []
    rect = (100, 50, 1000, 800)
    block = {"text": "我知道了", "center": [180, 530]}
    with patch.object(rc, "_click", lambda *a: clicks.append(a)):
        rc._click_ack(log, 1234, rect, block)
    check("「我知道了」走统一点击 _click（坐标换算正确）",
          len(clicks) == 1 and clicks[0] == (1234, 80, 480),
          clicks)

    forwarded = []
    with patch.object(rc, "_click_window_local",
                      lambda *a, **k: forwarded.append((a, k)) or True):
        ok = rc._click(1234, 80, 480)
    check("rc._click 固定透传 human_move=True 给 window_ops（旧 3 参打桩仍可拦截）",
          ok is True and forwarded == [((1234, 80, 480), {"human_move": True})],
          forwarded)


def main():
    test_ease_and_path()
    test_human_move_to()
    test_click_order()
    test_default_unchanged()
    test_wiring()
    test_raccoon_click_ack_human_move()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
