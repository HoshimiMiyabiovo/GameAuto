# -*- coding: utf-8 -*-
"""灵犀托盘壳窗劫持回归（2026-12-08）。

背景：薅羊毛 LINGXI 步骤 1「等待灵犀主界面」11:37 / 12:30 两连败，失败取证图
``20261208_113757_LINGXI_等待灵犀主界面.jpg`` 只有 **321 字节 / 16×16 像素**（复盘质询
「这是什么鬼」）。实机枚举该进程窗口：

    hwnd=67400  title='灵犀AI助手'                    class='Tauri Window' visible=False 1650x919
    hwnd=67498  title='LingxiAssistantMlcoreDeviceChangeWindow'                visible=False 136x39
    hwnd=67396  title='com.cmcc.lingxi-assistant-siw' class='...-sic'          visible=True   16x16

真因不是 OCR、也不是配置：`_find_window_by_filters` 只认可见窗，主窗被用户收进
托盘（hidden）后，进程里唯一的可见窗是那个 16×16 的辅助壳窗；旧
`_filter_flow_window_candidates` 在「全是小窗」时原样回退 → 壳窗被当主界面接管 →
OCR 防护按「被遮挡 100%」拒绝识别（16×16 里也放不下任何界面文字）→ 重试耗尽 →
取证只截到 16×16。

本套件锁三处修复：
[1] `_find_window_by_pid` 按「够尺寸 + 面积」选主窗，不再取枚举到的第一个；
[2] `_find_window_by_filters` 对「标题不命中关键词」的候选加尺寸门槛（标题命中
    的小窗仍可回退，保住迷你模式应用）；
[3] `_wait_window_for_flow` 不再无条件「按进程接管」标题未命中的小窗；以及
    「隐藏主窗可唤回」路径（`_find_hidden_main_window` / `_reveal_hidden_window`）。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_lingxi_tray_shell_window_20261208.py -q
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


class FakeWin32Gui:
    """最小 win32gui 桩（支持 ShowWindow / IsWindow / 可见性可变）。"""

    def __init__(self, windows, foreground=None):
        # windows: {hwnd: {"title","rect"(l,t,w,h → 内部按 right/bottom 存),"visible","iconic"}}
        self.windows = windows
        self.foreground = foreground

    def IsWindow(self, hwnd):
        return hwnd in self.windows

    def IsWindowVisible(self, hwnd):
        return bool(self.windows.get(hwnd, {}).get("visible", False))

    def IsIconic(self, hwnd):
        return bool(self.windows.get(hwnd, {}).get("iconic", False))

    def GetWindowRect(self, hwnd):
        rect = self.windows[hwnd]["rect"]
        if rect is None:
            raise RuntimeError("GetWindowRect on dead hwnd")
        # 内部契约：GetWindowRect 返回 (left, top, right, bottom)
        l, t, w, h = rect
        return (l, t, l + w, t + h)

    def GetWindowText(self, hwnd):
        return self.windows[hwnd].get("title", "")

    def GetForegroundWindow(self):
        return self.foreground

    def SetForegroundWindow(self, hwnd):
        self.foreground = hwnd

    def ShowWindow(self, hwnd, cmd):
        self.windows[hwnd]["visible"] = True
        self.windows[hwnd].setdefault("rect", (0, 0, 400, 300))
        return True

    def EnumWindows(self, callback, _lparam):
        for hwnd in self.windows:
            callback(hwnd, None)


class FakeWin32Process:
    def __init__(self, pid_by_hwnd):
        self.pid_by_hwnd = pid_by_hwnd

    def GetWindowThreadProcessId(self, hwnd):
        return 0, self.pid_by_hwnd.get(hwnd, 0)


class FakeWin32Con:
    SW_RESTORE = 9


LINGXI_PID = 27184
MAIN, DEVCHG, SHELL = 67400, 67498, 67396


def _lingxi_windows(main_visible=False):
    """按 2026-12-08 实机枚举结果构造（主窗默认隐藏=托盘态）。

    顺序刻意让 16×16 壳窗排在**最前**：实跑时 EnumWindows 就先把壳窗交出来
    （旧 `_find_window_by_pid` 取 `found[0]` 于是稳定挑中它）。
    """
    return {
        SHELL: {"title": "com.cmcc.lingxi-assistant-siw",
                "rect": (0, 0, 16, 16), "visible": True, "iconic": False},
        DEVCHG: {"title": "LingxiAssistantMlcoreDeviceChangeWindow",
                 "rect": (0, 0, 136, 39), "visible": False, "iconic": False},
        MAIN: {"title": "灵犀AI助手", "rect": (270, 60, 1650, 919),
               "visible": main_visible, "iconic": False},
    }


def test_find_window_by_pid_prefers_main():
    print("[1] _find_window_by_pid 不取「枚举到的第一个可见窗」")
    # 主窗可见时：16×16 壳窗排前面也不得胜出
    windows = _lingxi_windows(main_visible=True)
    pid_by = {MAIN: LINGXI_PID, DEVCHG: LINGXI_PID, SHELL: LINGXI_PID}
    with patch.object(ffr, "win32gui", FakeWin32Gui(windows)), \
            patch.object(ffr, "win32process", FakeWin32Process(pid_by)):
        got = ffr._find_window_by_pid(LINGXI_PID)
    check("主窗可见时选 1650×919 主窗（不选 16×16 壳窗）", got == MAIN, got)

    # 主窗隐藏时：只剩 16×16 壳窗，仍返回它（保持旧兜底，不返回 None）
    windows = _lingxi_windows(main_visible=False)
    with patch.object(ffr, "win32gui", FakeWin32Gui(windows)), \
            patch.object(ffr, "win32process", FakeWin32Process(
                {MAIN: LINGXI_PID, DEVCHG: LINGXI_PID, SHELL: LINGXI_PID})):
        got = ffr._find_window_by_pid(LINGXI_PID)
    check("主窗隐藏时仍返回唯一可见窗（不返回 None）", got == SHELL, got)


def test_find_window_by_filters_rejects_tiny_unmatched():
    print("[2] _find_window_by_filters：标题不命中的小窗不得被当主界面")
    windows = _lingxi_windows(main_visible=False)
    pid_by = {MAIN: LINGXI_PID, DEVCHG: LINGXI_PID, SHELL: LINGXI_PID}
    gui = FakeWin32Gui(windows)
    with patch.object(ffr, "win32gui", gui), \
            patch.object(ffr, "win32process", FakeWin32Process(pid_by)), \
            patch.object(ffr, "_process_matches_filters", return_value=True), \
            patch.object(ffr, "_process_name_of", return_value="lingxi-assistant.exe"):
        got = ffr._find_window_by_filters(
            title_keywords=["灵犀AI助手"], process_names=["lingxi-assistant.exe"]
        )
    check("托盘态下不把 16×16 壳窗当主窗口（返回 None）", got is None, got)

    # 标题命中的小窗仍走「全是小窗」回退，保住迷你模式应用
    windows = {SHELL: {"title": "灵犀AI助手 迷你", "rect": (0, 0, 16, 16),
                       "visible": True, "iconic": False}}
    with patch.object(ffr, "win32gui", FakeWin32Gui(windows)), \
            patch.object(ffr, "win32process", FakeWin32Process({SHELL: LINGXI_PID})), \
            patch.object(ffr, "_process_matches_filters", return_value=True), \
            patch.object(ffr, "_process_name_of", return_value="lingxi-assistant.exe"):
        got = ffr._find_window_by_filters(
            title_keywords=["灵犀AI助手"], process_names=["lingxi-assistant.exe"]
        )
    check("标题命中的小窗仍可回退（迷你模式不受影响）",
          got is not None and got[0] == SHELL, got)


def test_wait_window_for_flow_no_blind_takeover():
    print("[3] _wait_window_for_flow 不对标题未命中的小窗「按进程接管」")
    windows = _lingxi_windows(main_visible=False)
    pid_by = {MAIN: LINGXI_PID, DEVCHG: LINGXI_PID, SHELL: LINGXI_PID}
    with patch.object(ffr, "win32gui", FakeWin32Gui(windows)), \
            patch.object(ffr, "win32process", FakeWin32Process(pid_by)), \
            patch.object(ffr, "_process_matches_filters", return_value=True), \
            patch.object(ffr, "_process_name_of", return_value="lingxi-assistant.exe"), \
            patch.object(ffr, "_sleep_interruptible", return_value=True):
        got = ffr._wait_window_for_flow(
            LINGXI_PID,
            timeout=1,
            title_keywords=["灵犀AI助手"],
            process_names=["lingxi-assistant.exe"],
            launched_after=0.0,
            logger=None,
        )
    check("标题未命中的 16×16 壳窗不再被接管（返回 None）", got == (None, None), got)

    # 标题未命中但够尺寸的大窗仍按旧口径接管（WorkBuddy 双进程改名场景）
    windows = {SHELL: {"title": "WorkBuddy Main", "rect": (0, 0, 1280, 800),
                       "visible": True, "iconic": False}}
    with patch.object(ffr, "win32gui", FakeWin32Gui(windows)), \
            patch.object(ffr, "win32process", FakeWin32Process({SHELL: 900})), \
            patch.object(ffr, "_process_matches_filters", return_value=True), \
            patch.object(ffr, "_process_name_of", return_value="WorkBuddy-app.exe"), \
            patch.object(ffr, "_is_window_owned", return_value=True):
        got = ffr._wait_window_for_flow(
            900, timeout=1, title_keywords=["WorkBuddy"], process_names=["WorkBuddy.exe"],
        )
    check("标题未命中的大窗仍按进程接管（改名双进程不回归）",
          got == (SHELL, 900), got)


def test_find_hidden_main_window():
    print("[4] _find_hidden_main_window：托盘态能认出被隐藏的主窗")
    windows = _lingxi_windows(main_visible=False)
    pid_by = {MAIN: LINGXI_PID, DEVCHG: LINGXI_PID, SHELL: LINGXI_PID}
    with patch.object(ffr, "win32gui", FakeWin32Gui(windows)), \
            patch.object(ffr, "win32process", FakeWin32Process(pid_by)):
        got = ffr._find_hidden_main_window(LINGXI_PID, ["灵犀AI助手"])
    check("找到隐藏的 1650×919 主窗", got == MAIN, got)

    with patch.object(ffr, "win32gui", FakeWin32Gui(_lingxi_windows(True))), \
            patch.object(ffr, "win32process", FakeWin32Process(pid_by)):
        got = ffr._find_hidden_main_window(LINGXI_PID, ["灵犀AI助手"])
    check("主窗已可见时不返回它（不重复唤回）", got is None, got)

    check("无标题关键词时不做猜测", ffr._find_hidden_main_window(LINGXI_PID, []) is None)
    check("pid 为空时返回 None", ffr._find_hidden_main_window(0, ["灵犀AI助手"]) is None)

    # 设备变更窗（136×39，标题不含关键词）不得被当成主窗
    windows = {DEVCHG: windows[DEVCHG], SHELL: windows[SHELL]}
    with patch.object(ffr, "win32gui", FakeWin32Gui(windows)), \
            patch.object(ffr, "win32process", FakeWin32Process(pid_by)):
        got = ffr._find_hidden_main_window(LINGXI_PID, ["灵犀AI助手"])
    check("辅助窗（标题不命中/尺寸不够）不冒充主窗", got is None, got)


def test_reveal_hidden_window():
    print("[5] _reveal_hidden_window：ShowWindow 后可见即成功")
    import logging

    windows = _lingxi_windows(main_visible=False)
    gui = FakeWin32Gui(windows)
    logger = logging.getLogger("test.lingxi")
    with patch.object(ffr, "win32gui", gui), \
            patch.object(ffr, "win32con", FakeWin32Con):
        ok = ffr._reveal_hidden_window(MAIN, logger, "LINGXI")
    check("唤回成功", ok is True)
    check("主窗已变为可见", gui.windows[MAIN]["visible"] is True)

    class _DeadGui(FakeWin32Gui):
        def ShowWindow(self, hwnd, cmd):
            return False

        def IsWindowVisible(self, hwnd):
            return hwnd != MAIN and super().IsWindowVisible(hwnd)

    with patch.object(ffr, "win32gui", _DeadGui(_lingxi_windows(False))), \
            patch.object(ffr, "win32con", FakeWin32Con):
        ok = ffr._reveal_hidden_window(MAIN, logger, "LINGXI")
    check("唤不回（仍隐藏）时诚实返回 False", ok is False)


def main():
    test_find_window_by_pid_prefers_main()
    test_find_window_by_filters_rejects_tiny_unmatched()
    test_wait_window_for_flow_no_blind_takeover()
    test_find_hidden_main_window()
    test_reveal_hidden_window()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
