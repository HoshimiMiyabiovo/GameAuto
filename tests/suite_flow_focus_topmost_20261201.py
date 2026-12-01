# -*- coding: utf-8 -*-
"""流程窗口置顶回归（2026-12-01）。

背景：异环 NTE_MONTHLY 两次卡在启动器「开始更新→等待开始游戏」。OCR 报
「目标窗口几乎完全被遮挡（100%），置顶后仍不可见，本次拒绝识别」，
日志里同时只有 ``SetForegroundWindow 失败: (5, '拒绝访问。')``，没有任何
``SetWindowPos`` 记录。根因是 ``_focus_window`` 把置顶写在
``SetForegroundWindow`` 成功之后：前台一抛异常，外层 except 直接把置顶整块
跳过，OCR 防护却仍打印「置顶后仍不可见」。

本套件锁：
[1] SetForegroundWindow 抛异常时，SetWindowPos(TOPMOST/NOTOPMOST) 必须照常执行；
[2] 置顶先于抢前台执行；
[3] 最小化窗口先 ShowWindow(SW_RESTORE)；
[4] ShowWindow / SetWindowPos 自身异常不阻断其余步骤。

跑法：.venv\\Scripts\\python.exe tests\\suite_flow_focus_topmost_20261201.py
"""

import io
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


class FakeGui:
    def __init__(self, iconic=False, foreground_error=None,
                 show_error=None, pos_error=None):
        self.iconic = iconic
        self.foreground_error = foreground_error
        self.show_error = show_error
        self.pos_error = pos_error
        self.calls = []

    def IsIconic(self, hwnd):
        return self.iconic

    def ShowWindow(self, hwnd, cmd):
        self.calls.append(("ShowWindow", hwnd, cmd))
        if self.show_error:
            raise self.show_error

    def SetWindowPos(self, hwnd, insert_after, x, y, cx, cy, flags):
        self.calls.append(("SetWindowPos", hwnd, insert_after, flags))
        if self.pos_error:
            raise self.pos_error

    def SetForegroundWindow(self, hwnd):
        self.calls.append(("SetForegroundWindow", hwnd))
        if self.foreground_error:
            raise self.foreground_error


class FakeApi:
    def __init__(self):
        self.calls = []

    def keybd_event(self, vk, scan, flags, extra):
        self.calls.append((vk, flags))


def _call(gui, api=None):
    with patch.object(ffr, "win32gui", gui), patch.object(ffr, "win32api", api or FakeApi()):
        ffr._focus_window(1234)
        ffr._expire_topmost(1234)


def _positions(calls):
    return [c[0] for c in calls]


def test_foreground_error_still_tops():
    print("[1] SetForegroundWindow 报错时置顶仍执行")
    gui = FakeGui(foreground_error=RuntimeError("(5, '拒绝访问。')"))
    _call(gui)
    tops = [c for c in gui.calls if c[0] == "SetWindowPos"]
    check("SetWindowPos 执行了两次", len(tops) == 2, tops)
    if len(tops) == 2:
        check("先 TOPMOST 再 NOTOPMOST",
              tops[0][2] == ffr.win32con.HWND_TOPMOST
              and tops[1][2] == ffr.win32con.HWND_NOTOPMOST, tops)


def test_topmost_before_foreground():
    print("[2] 置顶先于抢前台")
    gui = FakeGui()
    _call(gui)
    seq = _positions(gui.calls)
    check("SetWindowPos 在 SetForegroundWindow 之前",
          "SetWindowPos" in seq and "SetForegroundWindow" in seq
          and seq.index("SetWindowPos") < seq.index("SetForegroundWindow"), seq)


def test_iconic_restore():
    print("[3] 最小化窗口先还原")
    gui = FakeGui(iconic=True)
    _call(gui)
    shows = [c for c in gui.calls if c[0] == "ShowWindow"]
    check("ShowWindow(9) 已调用", shows and shows[0][2] == 9, shows)
    check("还原后仍置顶", any(c[0] == "SetWindowPos" for c in gui.calls), gui.calls)


def test_show_window_error_not_blocking():
    print("[4] ShowWindow 异常不阻断置顶")
    gui = FakeGui(iconic=True, show_error=RuntimeError("denied"))
    _call(gui)
    check("置顶仍执行", any(c[0] == "SetWindowPos" for c in gui.calls), gui.calls)
    check("抢前台仍尝试", any(c[0] == "SetForegroundWindow" for c in gui.calls), gui.calls)


def test_setwindowpos_error_not_blocking():
    print("[5] SetWindowPos 异常不阻断抢前台")
    gui = FakeGui(pos_error=RuntimeError("denied"))
    _call(gui)
    check("抢前台仍尝试", any(c[0] == "SetForegroundWindow" for c in gui.calls), gui.calls)


def test_lease_renewal():
    print("[6] 置顶租约续租、到期只取消一次")
    gui = FakeGui(foreground_error=RuntimeError("(5, '拒绝访问。')"))
    with patch.object(ffr, "win32gui", gui), patch.object(ffr, "win32api", FakeApi()):
        ffr._focus_window(1234)
        ffr._focus_window(1234)
        tops = [c for c in gui.calls
                if c[0] == "SetWindowPos" and c[2] == ffr.win32con.HWND_TOPMOST]
        check("两次调用两次置顶", len(tops) == 2, tops)
        ffr._expire_topmost(1234)
        notops = [c for c in gui.calls
                  if c[0] == "SetWindowPos" and c[2] == ffr.win32con.HWND_NOTOPMOST]
        check("到期只取消一次", len(notops) == 1, notops)


def main():
    test_foreground_error_still_tops()
    test_topmost_before_foreground()
    test_iconic_restore()
    test_show_window_error_not_blocking()
    test_setwindowpos_error_not_blocking()
    test_lease_renewal()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
