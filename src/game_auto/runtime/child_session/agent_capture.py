"""agent 侧的窗口截屏：窗口 WGC 优先，GDI 回退。

为什么是「窗口 WGC」：整屏 WGC 抓的是会话屏幕合成结果，窗口被盖就只剩遮挡物；
窗口 WGC（GraphicsCaptureItem::CreateForWindow）拿目标窗口自己的表面——在子会话
里游戏窗口必然可见，但可能被 agent 自己关掉的弹窗短暂压住，窗口级抓取不受影响。

会话按 hwnd 常驻缓存（与 runtime.ocr_click_tester._WindowWgcSession 同款模式）：
窗口句柄失效/关闭后重建；连续失败进入冷却期，期间直接走 GDI 回退。
帧统一转成 RGB ndarray（h, w, 3），经协议发给宿主。

本模块只在 agent（子会话）内运行；windows_capture / numpy 都是函数内惰性导入，
主桌面侧导入本包不会拉起这些依赖。
"""

import threading
import time

_FIRST_FRAME_TIMEOUT_SEC = 1.5
_FAIL_COOLDOWN_SEC = 30.0


class WindowCapture:
    """单个 hwnd 的常驻 WGC 捕获会话（按需重建）。"""

    def __init__(self, hwnd: int, log=None):
        self.hwnd = hwnd
        self.log = log or (lambda *a: None)
        self.latest = None          # 最近一帧（RGB ndarray）
        self.latest_ts = 0.0
        self.control = None         # start_free_threaded 返回的会话控制柄
        self.closed = False
        self.failed = False
        self.failed_until = 0.0
        self.frame_error_logged = False

    def _store_frame(self, frame, _control):
        try:
            buf = frame.frame_buffer
            if buf is None:
                return
            self.latest = self._to_rgb(buf)
            self.latest_ts = time.time()
        except Exception as exc:
            # 回调跑在库的采集线程里，抛异常会让截屏面整体静默失效；
            # 同一会话只记第一条，避免每帧刷日志
            if not self.frame_error_logged:
                self.frame_error_logged = True
                self.log('frame buffer error:', repr(exc))

    @staticmethod
    def _to_rgb(buf):
        """windows-capture 的帧是 BGRA/BGR ndarray，统一转 RGB。"""
        import numpy as np
        if buf.ndim == 3 and buf.shape[2] == 4:
            return np.ascontiguousarray(buf[:, :, 2::-1])  # BGRA → RGB（丢 alpha）
        if buf.ndim == 3 and buf.shape[2] == 3:
            return np.ascontiguousarray(buf[:, :, 2::-1])  # BGR → RGB
        return np.ascontiguousarray(buf)

    def start(self) -> bool:
        if self.closed:
            return False
        if self.failed and time.time() < self.failed_until:
            return False
        if self.control is not None and self.latest is not None:
            return True
        if self.failed:  # 冷却期结束后允许重试一轮
            self.failed = False
            self.latest = None
        try:
            import windows_capture as wc
        except ImportError:
            self.failed = True
            self.failed_until = time.time() + 300.0
            return False
        try:
            # 库按回调函数名识别事件，闭包必须叫 on_frame_arrived / on_closed
            def on_frame_arrived(frame, control):
                self._store_frame(frame, control)

            def on_closed():
                self.closed = True

            cap = wc.WindowsCapture(
                window_hwnd=self.hwnd,
                cursor_capture=False,
                draw_border=False,
            )
            cap.event(on_frame_arrived)
            cap.event(on_closed)
            self.control = cap.start_free_threaded()
        except Exception as exc:
            self.failed = True
            self.failed_until = time.time() + _FAIL_COOLDOWN_SEC
            self.log('WGC start failed:', repr(exc))
            self.stop()
            return False
        deadline = time.time() + _FIRST_FRAME_TIMEOUT_SEC
        while time.time() < deadline:
            if self.latest is not None:
                return True
            if self.closed:
                break
            time.sleep(0.05)
        self.failed = True
        self.failed_until = time.time() + _FAIL_COOLDOWN_SEC
        self.stop()
        return False

    def stop(self) -> None:
        control, self.control = self.control, None
        self.latest = None
        if control is not None:
            try:
                control.stop()
            except Exception as exc:
                self.log('WGC stop failed:', repr(exc))

    def get_frame(self, timeout: float = 2.0):
        """取最近一帧；缓存过期则等待新帧，超时/失败返回 None。"""
        started = time.time()
        if not self.start():
            return None
        deadline = started + max(timeout, 0.0)
        while self.latest is None or self.latest_ts < started:
            if self.closed or time.time() >= deadline:
                return None
            time.sleep(0.05)
        return self.latest


class ScreenCapture:
    """按目标窗口取帧的入口：WGC 会话按 hwnd 缓存，失效/未命中重建。"""

    def __init__(self, log=None):
        self.log = log or (lambda *a: None)
        self._lock = threading.Lock()
        self._hwnd = 0
        self._session = None

    def close(self):
        with self._lock:
            if self._session is not None:
                self._session.stop()
                self._session = None
            self._hwnd = 0

    def frame_for_hwnd(self, hwnd: int, timeout: float = 2.0):
        with self._lock:
            if hwnd and hwnd != self._hwnd:
                if self._session is not None:
                    self._session.stop()
                self._session = WindowCapture(hwnd, self.log)
                self._hwnd = hwnd
            session = self._session
        if session is None:
            return None
        return session.get_frame(timeout)


def grab_window_gdi(hwnd: int):
    """GDI 回退：按窗口客户区截会话屏幕再裁剪。

    只在 WGC 不可用时兜底——要求窗口在会话屏幕上可见，被完全盖住会截到遮挡物；
    对「先看 agent 是否给出 WGC 帧」的主链路足够。
    """
    import win32gui
    try:
        left, top, right, bottom = win32gui.GetClientRect(hwnd)
        if right <= 0 or bottom <= 0:
            return None
        from PIL import ImageGrab
        sx, sy = win32gui.ClientToScreen(hwnd, (0, 0))
        img = ImageGrab.grab(bbox=(sx, sy, sx + right, sy + bottom), all_screens=False)
        if img.mode != 'RGB':
            img = img.convert('RGB')
        import numpy as np
        return np.ascontiguousarray(img)
    except Exception as exc:
        _ = exc  # GDI 截屏失败（如无桌面）直接返回 None，由上层报「拿不到帧」
        return None
