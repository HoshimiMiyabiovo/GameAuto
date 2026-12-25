"""屏幕截图底座服务（WGC GPU 直采优先，pyautogui GDI 回退）。

职责：
- 提供与 OCR / 流程执行器解耦的整屏或指定区域截图原语 ``grab_screen``；
- 维护常驻 Windows Graphics Capture 主屏采集线程，失败时自动降级 GDI。

分层约定：
- 归属 ``services/``，供 ``services.game_shot_service`` 与 ``runtime.ocr_click_tester``
  共同作为下游调用，消除 ``services -> runtime`` 的反向依赖；
- 重量级图形依赖（cv2 / pyautogui / PIL / windows_capture）在调用时按需导入，
  避免导入服务模块即拉起整套视觉栈。
"""

from __future__ import annotations

import logging
import threading
import time

_wgc_capture = None
_wgc_thread = None
_wgc_latest = None       # 最新一帧 BGRA numpy（来自 WGC）
_wgc_control = None
_wgc_running = False
_wgc_failed = False      # 首次失败则禁用，避免反复尝试拖慢循环
_wgc_frame_ts = 0.0      # 最近一帧到达的 wall 时间（陈旧帧判定，审计 P2-4）
_wgc_lock = threading.Lock()  # ensure_started 串行化：并发首调会开两个常驻会话


def _wgc_on_frame(frame, control):
    global _wgc_latest, _wgc_control, _wgc_frame_ts
    try:
        _wgc_latest = frame.frame_buffer
        _wgc_control = control
        _wgc_frame_ts = time.time()
    except Exception:
        # 帧回调失败只丢失当前帧，下一次回调会继续，不能刷日志
        pass


def _wgc_thread_main():
    global _wgc_running, _wgc_latest, _wgc_control, _wgc_frame_ts
    try:
        import windows_capture as wc

        cap = wc.WindowsCapture(cursor_capture=False, draw_border=False, monitor_index=1)

        @cap.event
        def on_frame_arrived(frame, control):
            _wgc_on_frame(frame, control)

        @cap.event
        def on_closed():
            pass

        cap.start()   # 阻塞直到 control.stop()
    except Exception as e:
        logging.getLogger("GameAutomation").warning("[WGC] 捕获线程异常，回退 pyautogui: %s", e)
    finally:
        # 退出必须清帧（审计 P2-4）：不清的话下次 ensure_started 会被旧帧
        # 秒过判定"已就绪"，OCR 拿死会话的陈旧屏幕内容做匹配点击
        _wgc_running = False
        _wgc_latest = None
        _wgc_control = None
        _wgc_frame_ts = 0.0


def _wgc_ensure_started() -> bool:
    """启动持久 WGC 捕获线程；无显示器/不可用返回 False（调用方走 pyautogui 回退）。"""
    global _wgc_thread, _wgc_running, _wgc_failed
    if _wgc_failed:
        return False
    with _wgc_lock:
        if _wgc_running and _wgc_latest is not None:
            return True
        try:
            import windows_capture  # noqa: F401  未安装则直接回退
        except ImportError:
            _wgc_failed = True
            return False
        start_ts = time.time()
        t = threading.Thread(target=_wgc_thread_main, daemon=True)
        t.start()
        # 等待"晚于本次启动"的首帧（最多 ~2.5s）：只判 _wgc_latest 非空会被
        # 上个死会话的残留帧骗过
        for _ in range(50):
            if _wgc_latest is not None and _wgc_frame_ts >= start_ts:
                break
            time.sleep(0.05)
        if _wgc_latest is None or _wgc_frame_ts < start_ts:
            _wgc_failed = True
            _wgc_running = False
            return False
        _wgc_running = True
        _wgc_thread = t
        return True


def grab_screen(region=None):
    """统一截图：优先 WGC（GPU 直采，高帧率、不卡游戏）；失败/无显示器回退 pyautogui(GDI)。

    region: (left, top, width, height) 或 None 全屏（与 pyautogui 约定一致）。
    返回 PIL.Image(RGB)，与 pyautogui.screenshot() 完全兼容。
    """
    import pyautogui
    from PIL import Image

    if _wgc_ensure_started() and _wgc_latest is not None:
        try:
            import cv2

            buf = _wgc_latest
            if buf.ndim == 3 and buf.shape[2] == 4:
                rgb = cv2.cvtColor(buf[:, :, :3], cv2.COLOR_BGR2RGB)
            elif buf.ndim == 3 and buf.shape[2] == 3:
                rgb = cv2.cvtColor(buf, cv2.COLOR_BGR2RGB)
            else:
                rgb = buf
            img = Image.fromarray(rgb)
            if region is None:
                return img
            left, top, width, height = region
            fw, fh = img.size
            # 帧必须完整覆盖 region：WGC 帧分辨率与目标屏不一致（显示器切换/
            # 缩放变化瞬间帧未更新）时，crop 会在右/下侧补黑边，OCR 拿到的
            # 是「半屏窗口」，坐标换算整体错位（2026-12-09 RACCOON「领取积分」
            # 点击 Y 偏 153px 的成因之一）。容不下就告警并回退 GDI 截图。
            if left + width <= fw and top + height <= fh:
                return img.crop((left, top, left + width, top + height))
            logging.getLogger("GameAutomation").warning(
                "[WGC] 帧 %dx%d 容不下区域 (%d, %d, %d, %d)，回退 GDI 截图（防黑边坐标错位）",
                fw, fh, int(left), int(top), int(width), int(height),
            )
            return pyautogui.screenshot(region=region)
        except Exception as e:
            logging.getLogger("GameAutomation").warning("[WGC] 帧转换失败，回退 pyautogui: %s", e)
    if region is not None:
        return pyautogui.screenshot(region=region)
    return pyautogui.screenshot()
