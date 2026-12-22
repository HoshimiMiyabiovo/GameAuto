# -*- coding: utf-8 -*-
"""鸣潮启动器「启动器版本更新」模态框自动点击回归（2026-12-22）。

事故：12-22 鸣潮 4.0 更新时官方启动器弹出同 PID 的独立顶层窗
``krupdatereminderdlg``（标题「启动器版本更新」，按钮「退出 / 更新」）。
11-18 的 exact 修复只让步骤1 不点标题，但没有步骤点弹窗的「更新」按钮：
步骤1 隔着弹窗命中主窗按钮图并 confirm=none 默认成功，步骤2 起每 5s OCR
只扫到 20~29 个文本区域，永远等不到「进入游戏」，白等 3600s（人工提权点掉
弹窗后才解开）。本补丁在定位循环每轮先扫同 PID 模态框，exact 点「更新」
并等弹窗消失，再由既有窗口刷新接管重启后的启动器。

本套件锁（纯行为，不读仓库配置）：
[1] 模态框识别：同 PID + 类名/标题命中；跨 PID、不可见、主窗一律不认。
[2] 点击链：exact 只找「更新」、点弹窗局部坐标、无弹窗/OCR 未命中/点击被拦都不误点。
[3] 接线：仅 cfg.handle_launcher_update_modal 为真时进入弹窗守卫。

跑法：.venv\\Scripts\\python.exe tests\\suite_wuwa_launcher_update_modal_20261222.py
"""

import io
import logging
import sys
from pathlib import Path
from unittest import mock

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


def _logger():
    log = logging.getLogger("test_wuwa_launcher_modal")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


class FakeWin32Gui:
    """(hwnd, class, title, visible) 四元组表驱动的 win32gui 替身。"""

    def __init__(self, windows):
        self.windows = windows

    def EnumWindows(self, callback, _):
        for hwnd, cls, title, visible in self.windows:
            callback(hwnd, None)
        return True

    def IsWindowVisible(self, hwnd):
        for h, _, _, visible in self.windows:
            if h == hwnd:
                return visible
        return False

    def GetClassName(self, hwnd):
        for h, cls, _, _ in self.windows:
            if h == hwnd:
                return cls
        return ""

    def GetWindowText(self, hwnd):
        for h, _, title, _ in self.windows:
            if h == hwnd:
                return title
        return ""


class FakeWin32Process:
    def __init__(self, pid_by_hwnd):
        self.pid_by_hwnd = pid_by_hwnd

    def GetWindowThreadProcessId(self, hwnd):
        return 0, self.pid_by_hwnd.get(hwnd, 0)


def test_find_modal():
    print("[1] 模态框识别：同 PID + 类名/标题，排除主窗/跨进程/隐藏窗")
    windows = [
        (461846, "krupdatereminderdlg", "启动器版本更新", True),
        (724110, "Chrome_WidgetWin_1", "库洛游戏", True),
        (888, "krupdatereminderdlg", "启动器版本更新", False),
        (999, "krupdatereminderdlg", "启动器版本更新", True),
    ]
    pids = {461846: 13176, 724110: 13176, 888: 13176, 999: 9999}
    with mock.patch.object(ffr, "win32gui", FakeWin32Gui(windows)), \
         mock.patch.object(ffr, "win32process", FakeWin32Process(pids)):
        check("同 PID 类名命中", ffr._find_wuwa_launcher_update_modal(13176) == 461846)
        check("跨 PID 不认", ffr._find_wuwa_launcher_update_modal(9999) == 999)
        check("无关 PID 返回 None", ffr._find_wuwa_launcher_update_modal(12345) is None)

    title_only = [(555, "CustomDlg", "启动器版本更新", True)]
    with mock.patch.object(ffr, "win32gui", FakeWin32Gui(title_only)), \
         mock.patch.object(ffr, "win32process", FakeWin32Process({555: 42})):
        check("仅标题命中也认（类名改版兜底）", ffr._find_wuwa_launcher_update_modal(42) == 555)

    main_only = [(724110, "Chrome_WidgetWin_1", "库洛游戏", True)]
    with mock.patch.object(ffr, "win32gui", FakeWin32Gui(main_only)), \
         mock.patch.object(ffr, "win32process", FakeWin32Process({724110: 42})):
        check("启动器主窗不误判为弹窗", ffr._find_wuwa_launcher_update_modal(42) is None)


def test_handle_modal():
    print("[2] 点击链：exact 找「更新」并点弹窗局部坐标，失败路径不误点")
    logger = _logger()
    with mock.patch.object(ffr, "_find_wuwa_launcher_update_modal", side_effect=[461846, None]), \
         mock.patch.object(ffr, "_ocr_locate_labeled_in_window", return_value=("更新", (763, 461))) as ocr, \
         mock.patch.object(ffr, "_click_window_local", return_value=True) as click, \
         mock.patch.object(ffr.time, "sleep"):
        ok = ffr._handle_wuwa_launcher_update_modal(logger, 13176, "WuwaLauncher", wait_sec=5)
        check("弹窗处理成功返回 True", ok is True)
        check("OCR 用 exact 精确匹配「更新」",
              ocr.call_args.kwargs.get("match_mode") == "exact"
              and ocr.call_args.args[2] == ["更新"], ocr.call_args)
        check("点击落在弹窗窗口局部坐标",
              click.call_args.args == (461846, 763, 461)
              and click.call_args.kwargs.get("background") is False, click.call_args)

    with mock.patch.object(ffr, "_find_wuwa_launcher_update_modal", return_value=None), \
         mock.patch.object(ffr, "_ocr_locate_labeled_in_window") as ocr, \
         mock.patch.object(ffr, "_click_window_local") as click:
        ok = ffr._handle_wuwa_launcher_update_modal(logger, 13176, "WuwaLauncher")
        check("无弹窗返回 False 且零 OCR/点击",
              ok is False and not ocr.called and not click.called)

    with mock.patch.object(ffr, "_find_wuwa_launcher_update_modal", return_value=461846), \
         mock.patch.object(ffr, "_ocr_locate_labeled_in_window", return_value=None), \
         mock.patch.object(ffr, "_click_window_local") as click:
        ok = ffr._handle_wuwa_launcher_update_modal(logger, 13176, "WuwaLauncher", wait_sec=0)
        check("OCR 未命中「更新」时不盲点", ok is True and not click.called)

    with mock.patch.object(ffr, "_find_wuwa_launcher_update_modal", return_value=461846) as find, \
         mock.patch.object(ffr, "_ocr_locate_labeled_in_window", return_value=("更新", (763, 461))), \
         mock.patch.object(ffr, "_click_window_local", return_value=False), \
         mock.patch.object(ffr.time, "sleep"):
        ok = ffr._handle_wuwa_launcher_update_modal(logger, 13176, "WuwaLauncher", wait_sec=30)
        check("点击被防护闸拦下时不空等 30s", ok is True and find.call_count == 1, find.call_count)


def test_locate_step_wiring():
    print("[3] 接线：仅 handle_launcher_update_modal 开启时调用弹窗守卫")
    step = {
        "name": "等待更新完成",
        "action": "wait_template",
        "template": "assets/templates/wuwa-enter.png",
        "target_text": "进入游戏",
        "timeout_sec": 10,
    }
    patches = [
        mock.patch.object(ffr, "_stop_requested", return_value=False),
        mock.patch.object(ffr, "_heartbeat_beat"),
        mock.patch.object(ffr, "_refresh_flow_window", return_value=724110),
        mock.patch.object(ffr, "_recover_flow_window", return_value=(None, None)),
        mock.patch.object(ffr, "_window_available_for_ocr", return_value=True),
        mock.patch.object(ffr, "_focus_window"),
        mock.patch.object(ffr, "_locate_template_in_window", return_value=(100, 100)),
    ]
    for enabled in (True, False):
        cfg = {"handle_launcher_update_modal": True} if enabled else {}
        spec = ffr._parse_step_spec(
            step, cfg, "WuwaLauncher", 0, 0,
            flow_ocr_match_mode="exact", flow_ocr_debug=False, flow_enable_ocr=True,
        )
        with mock.patch.object(ffr, "_handle_wuwa_launcher_update_modal") as guard:
            for p in patches:
                p.start()
            try:
                res = ffr._locate_step_target(
                    _logger(), "WuwaLauncher", cfg, spec,
                    hwnd=724110, pid=13176,
                    window_title_keywords=["库洛"],
                    window_process_names=["launcher_main.exe"],
                    step_local_region={},
                    scales=[1.0], confidences=[0.9],
                    stop_check=None,
                )
            finally:
                for p in patches:
                    p.stop()
        check(f"开关={enabled} 时守卫调用次数", guard.call_count == int(enabled), guard.call_count)
        check(f"开关={enabled} 时原步骤仍命中模板", res.center == (100, 100))


def main():
    test_find_modal()
    test_handle_modal()
    test_locate_step_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
