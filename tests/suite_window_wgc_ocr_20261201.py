# -*- coding: utf-8 -*-
"""窗口 WGC 遮挡兜底回归（2026-12-01）。

背景：异环 NTE_MONTHLY 的启动器被其他窗口遮挡 100%，整屏 WGC 只能拍到
遮挡窗口的画面，OCR 防护拒绝识别，流程空转。现在在「hwnd + 高遮挡 +
置顶失败」时切到目标窗口自己的 WGC 会话（常驻缓存、句柄失效重建），
OCR 坐标按窗口帧原点换算。

本套件锁：
[1] 窗口帧尺寸 → 屏幕矩形映射（客户区优先、窗口矩形兜底、对不上返回 None）；
[2] 窗口 WGC 会话缓存/复用/窗口失效后清理；
[3] _ocr_scan 在遮挡时用窗口帧 OCR，中心点按窗口原点偏移，不再调整屏截图；
[4] 窗口 WGC 不可用时保持原行为：拒绝识别，不拿遮挡窗口文字冒充目标。

跑法：.venv\\Scripts\\python.exe tests\\suite_window_wgc_ocr_20261201.py
"""

import io
import logging
import sys
import types
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import game_auto.runtime.ocr_click_tester as oct  # noqa: E402

LOGGER = logging.getLogger("test.window_wgc")
FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


class FakeGui:
    def __init__(self, client=(0, 0, 800, 600), origin=(100, 100),
                 rect=(100, 100, 800, 600), alive=True):
        self.client = client
        self.origin = origin
        self.rect = rect
        self.alive = alive

    def GetClientRect(self, hwnd):
        return self.client

    def ClientToScreen(self, hwnd, point):
        return (self.origin[0] + point[0], self.origin[1] + point[1])

    def IsWindow(self, hwnd):
        return self.alive


class FakeControl:
    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


class FakeFrame:
    def __init__(self, buf):
        self.frame_buffer = buf


class FakeCapture:
    instances = 0

    def __init__(self, **kwargs):
        FakeCapture.instances += 1
        self.kwargs = kwargs
        self.frame_handler = None
        self.closed_handler = None
        self.control = FakeControl()

    def event(self, handler):
        if handler.__name__ == "on_frame_arrived":
            self.frame_handler = handler
        elif handler.__name__ == "on_closed":
            self.closed_handler = handler
        else:
            raise ValueError("invalid handler")
        return handler

    def start_free_threaded(self):
        buf = np.zeros((4, 4, 4), dtype=np.uint8)
        buf[:, :, :3] = 200
        self.frame_handler(FakeFrame(buf), None)
        return self.control


def _fake_windows_capture():
    module = types.ModuleType("windows_capture")
    module.WindowsCapture = FakeCapture
    return module


def test_capture_region():
    print("[1] 窗口帧 → 屏幕矩形映射")
    gui = FakeGui()
    with patch.object(oct, "win32gui", gui):
        got = oct._window_capture_region(0xDEAD, 800, 600)
    check("客户区尺寸命中 → 客户区原点", got == (100, 100, 800, 600), got)

    gui = FakeGui(client=(0, 0, 780, 560), origin=(110, 120))
    with patch.object(oct, "win32gui", gui), \
            patch.object(oct, "_get_window_region", return_value=(100, 100, 800, 600)):
        got = oct._window_capture_region(0xDEAD, 800, 600)
    check("窗口矩形尺寸命中 → 窗口原点", got == (100, 100, 800, 600), got)

    gui = FakeGui(client=(0, 0, 780, 560), origin=(110, 120))
    with patch.object(oct, "win32gui", gui), \
            patch.object(oct, "_get_window_region", return_value=(100, 100, 640, 480)):
        got = oct._window_capture_region(0xDEAD, 800, 600)
    check("尺寸对不上 → None（宁可回退）", got is None, got)


def test_session_cache():
    print("[2] 窗口 WGC 会话缓存/复用/失效清理")
    FakeCapture.instances = 0
    with oct._window_wgc_lock:
        oct._window_wgc_sessions.clear()
    gui = FakeGui(alive=True)
    try:
        with patch.dict(sys.modules, {"windows_capture": _fake_windows_capture()}), \
                patch.object(oct, "win32gui", gui), \
                patch.object(oct, "_window_capture_region",
                             return_value=(100, 100, 4, 4)):
            first = oct._grab_window_wgc(LOGGER, 0xBEEF)
            second = oct._grab_window_wgc(LOGGER, 0xBEEF)
            check("首次抓取成功", first is not None, first)
            check("同 hwnd 复用会话（只建一次）", FakeCapture.instances == 1,
                  FakeCapture.instances)
            check("帧与区域正确",
                  first is not None and first[0].size == (4, 4)
                  and first[1] == (100, 100, 4, 4), first)
            control = oct._window_wgc_sessions[0xBEEF].control
            gui.alive = False
            oct._grab_window_wgc(LOGGER, 0xBEEF)
            check("窗口失效后移除会话", 0xBEEF not in oct._window_wgc_sessions)
            check("失效时停掉 capture", control is not None and control.stopped,
                  control)
            check("第二次返回值可用", second is not None, second)
    finally:
        with oct._window_wgc_lock:
            oct._window_wgc_sessions.clear()


def test_scan_uses_window_frame():
    print("[3] _ocr_scan 遮挡时用窗口帧识别")
    gui = FakeGui(alive=True)
    image = Image.new("RGB", (800, 600), "white")

    class FakeEngine:
        def __call__(self, _arr):
            box = [(10, 20), (110, 20), (110, 60), (10, 60)]
            return ([(box, "开始游戏", 0.99)], 0.01)

    with patch.object(oct, "win32gui", gui), \
            patch.object(oct, "_ensure_window_region",
                         return_value=(100, 100, 800, 600)), \
            patch.object(oct, "_window_obscured_ratio", return_value=1.0), \
            patch.object(oct, "_try_raise_target", return_value=False), \
            patch.object(oct, "_grab_window_wgc",
                         return_value=(image, (100, 100, 800, 600))), \
            patch.object(oct, "grab_screen",
                         side_effect=AssertionError("不应回退整屏截图")), \
            patch.object(oct, "_get_onnxocr_engine", return_value=FakeEngine()):
        results, screenshot, region = oct._ocr_scan(LOGGER, hwnd=0xBEEF)
    check("识别到目标文字", len(results) == 1 and results[0]["text"] == "开始游戏",
          results)
    check("center 按窗口原点偏移",
          results and results[0]["center"] == (160, 140), results)
    check("截图用窗口帧", screenshot is image)
    check("region 为窗口屏幕矩形", region == (100, 100, 800, 600), region)


def test_scan_refuses_without_window_frame():
    print("[4] 窗口 WGC 不可用时保持拒绝")
    gui = FakeGui(alive=True)
    with patch.object(oct, "win32gui", gui), \
            patch.object(oct, "_ensure_window_region",
                         return_value=(100, 100, 800, 600)), \
            patch.object(oct, "_window_obscured_ratio", return_value=1.0), \
            patch.object(oct, "_try_raise_target", return_value=False), \
            patch.object(oct, "_grab_window_wgc", return_value=None), \
            patch.object(oct, "grab_screen",
                         side_effect=AssertionError("不应回退整屏截图")):
        results, screenshot, region = oct._ocr_scan(LOGGER, hwnd=0xBEEF)
    check("返回空结果", results == [] and screenshot is None and region is None,
          (results, screenshot, region))


def main():
    test_capture_region()
    test_session_cache()
    test_scan_uses_window_frame()
    test_scan_refuses_without_window_frame()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
