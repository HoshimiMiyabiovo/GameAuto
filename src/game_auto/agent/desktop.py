"""Agent 桌面干预原语：目标窗口解析、截图、OCR、点击、按键。

安全口径（与 foreground_flow_runner / ocr_click_tester 的既有防护对齐）：
- 只做窗口级操作：无论是否传 hwnd，都只在「游戏库登记的进程」里解析可见游戏窗口，
  非已登记游戏进程或找不到就报错；绝不回退全屏 OCR/截图（全屏会被日志/别的窗口文字污染）。
- 点击只走 `_click_window_local`（先置顶/前台化，再按 `_foreground_click_block_reason`
  校验窗口在前台且点击点不属于别的进程），按键前用同一条前台校验复核，
  不直接调 pyautogui / PostMessage 旁路。
- 坐标统一用屏幕绝对坐标：OCR 返回的 center 就是屏幕坐标，截图返回的 region
  也是屏幕矩形，调用方不需要自己做坐标换算。
- 本模块不做权限/租约/自动化运行态校验（这些在 agent.host 里统一做），
  也不 import host/gateway，避免循环依赖。
"""

from __future__ import annotations

import base64
import io
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from .protocol import AgentError

LOGGER = logging.getLogger("GameAutomation.Agent")


# ── 可打桩的底层薄封装（测试替换这些模块级函数，不碰真实桌面） ─────────

def _library_game_processes() -> set:
    from ..services.game_shot_service import _library_game_identity

    procs, _titles = _library_game_identity()
    return {str(p).strip().lower() for p in procs if str(p).strip()}


def _window_proc_name(hwnd: int) -> str:
    try:
        import win32process

        _thread_id, pid = win32process.GetWindowThreadProcessId(int(hwnd))
    except Exception:
        return ""
    if not pid:
        return ""
    try:
        import psutil

        return str(psutil.Process(int(pid)).name() or "").strip().lower()
    except Exception:
        return ""


def _foreground_hwnd() -> int:
    try:
        import win32gui

        return int(win32gui.GetForegroundWindow() or 0)
    except Exception:
        return 0


def _resolve_window_impl(hwnd: Optional[int]) -> int:
    """把显式 hwnd 或自动发现结果解析成可用窗口句柄（失败抛 AgentError）。"""
    import win32gui

    if hwnd is not None:
        if isinstance(hwnd, bool):
            raise AgentError("bad_request", f"无效的窗口句柄: {hwnd}")
        try:
            h = int(hwnd)
        except (TypeError, ValueError):
            raise AgentError("bad_request", f"无效的窗口句柄: {hwnd}") from None
        if h <= 0 or not win32gui.IsWindow(h):
            raise AgentError("bad_request", f"无效的窗口句柄: {hwnd}")
        if not win32gui.IsWindowVisible(h):
            raise AgentError("window_unavailable", f"目标窗口不可见（HWND={h}）")
        # 发现文件对同账户非提权进程可读且 GUI 以管理员运行：显式 hwnd 必须同样
        # 校验进程归属，防止跨窗口截图/OCR 或跨越 UIPI 向任意提权窗口注入力。
        procs = _library_game_processes()
        proc_name = _window_proc_name(h)
        if not proc_name or proc_name not in procs:
            raise AgentError(
                "forbidden",
                f"目标窗口进程不在已登记游戏列表中（HWND={h}, process={proc_name or 'unknown'}）",
            )
        return h
    procs = _library_game_processes()
    fg = _foreground_hwnd()
    if fg and _window_proc_name(fg) in procs:
        return fg
    best: List[Tuple[int, int]] = []

    def _collect(h: int, _param) -> None:
        try:
            if not win32gui.IsWindowVisible(h) or win32gui.IsIconic(h):
                return
            if _window_proc_name(h) not in procs:
                return
            left, top, right, bottom = win32gui.GetWindowRect(h)
            area = max(0, right - left) * max(0, bottom - top)
            if area > 0:
                best.append((area, int(h)))
        except Exception:
            return

    try:
        win32gui.EnumWindows(_collect, None)
    except Exception as exc:
        raise AgentError("capture_failed", f"枚举游戏窗口失败: {exc}") from exc
    if not best:
        raise AgentError(
            "no_game_window",
            "未找到可见的游戏窗口：请先激活游戏窗口，或在请求里显式传 hwnd",
        )
    best.sort(reverse=True)
    return int(best[0][1])


def _window_region(hwnd: int) -> Tuple[int, int, int, int]:
    """窗口屏幕矩形 (left, top, width, height)；最小化/已关闭/尺寸非法时报错。"""
    from ..runtime.foreground_flow_runner import _window_rect

    rect = _window_rect(int(hwnd))
    if not rect:
        raise AgentError("window_unavailable", f"目标窗口不可用（最小化/已关闭/尺寸非法）HWND={hwnd}")
    left, top, width, height = (int(v) for v in rect)
    if width <= 0 or height <= 0:
        raise AgentError("window_unavailable", f"目标窗口尺寸非法（{width}x{height}）HWND={hwnd}")
    return left, top, width, height


def _capture_image(hwnd: int, region: Tuple[int, int, int, int]):
    """抓目标窗口画面：优先窗口 WGC（被遮挡也能抓自身表面），失败回退区域截图。"""
    try:
        from ..runtime.ocr_click_tester import _grab_window_wgc

        got = _grab_window_wgc(LOGGER, int(hwnd))
        if got is not None:
            img, region2 = got
            if img is not None:
                return img, tuple(int(v) for v in (region2 or region))
    except Exception as exc:
        LOGGER.debug("[Agent] 窗口 WGC 截图失败，回退屏幕区域截图: %s", exc)
    try:
        from ..runtime.ocr_click_tester import grab_screen

        img = grab_screen(region=region)
    except Exception as exc:
        raise AgentError("capture_failed", f"截图失败: {exc}") from exc
    if img is None:
        raise AgentError("capture_failed", "截图失败：未获取到画面")
    return img, region


def _ocr_items(hwnd: int) -> List[Dict[str, Any]]:
    from ..runtime.ocr_click_tester import ocr_window_content

    try:
        items = ocr_window_content(LOGGER, hwnd=int(hwnd)) or []
    except Exception as exc:
        raise AgentError("ocr_failed", f"OCR 失败: {exc}") from exc
    return list(items)


def _click_local(hwnd: int, lx: int, ly: int, clicks: int = 1) -> bool:
    from ..runtime.foreground_flow_runner import _click_window_local

    return bool(_click_window_local(int(hwnd), int(lx), int(ly), clicks=max(1, int(clicks))))


def _focus_window(hwnd: int) -> None:
    from ..runtime import window_ops

    window_ops.focus_window(int(hwnd))


def _check_foreground(hwnd: int, sx: int, sy: int) -> str:
    from ..runtime.foreground_flow_runner import _foreground_click_block_reason

    return str(_foreground_click_block_reason(int(hwnd), int(sx), int(sy)) or "")


def _validate_key(key: str) -> str:
    from ..runtime.foreground_flow_runner import _scancode_vk

    k = str(key or "").strip()
    if not k:
        raise AgentError("bad_request", "key 不能为空")
    try:
        _scancode_vk(k)
    except Exception as exc:
        raise AgentError("bad_request", f"不支持的按键: {key!r}（{exc}）") from exc
    return k


def _press_key_scancode(key: str) -> None:
    from ..runtime.foreground_flow_runner import press_key_scancode

    press_key_scancode(key)


# ── 对 host 暴露的公开原语 ─────────────────────────────────────────

def resolve_window(hwnd: Optional[int] = None) -> int:
    """显式 hwnd 校验可见性与已登记游戏进程归属；未给时优先前台游戏窗，否则取面积最大的可见游戏窗。"""
    return _resolve_window_impl(hwnd)


def capture_window_png(hwnd: Optional[int] = None) -> Dict[str, Any]:
    """截目标窗口并返回 PNG base64（带窗口屏幕矩形，供坐标换算参考）。"""
    target = resolve_window(hwnd)
    region = _window_region(target)
    img, region = _capture_image(target, region)
    buf = io.BytesIO()
    try:
        img.save(buf, format="PNG")
    except Exception as exc:
        raise AgentError("capture_failed", f"PNG 编码失败: {exc}") from exc
    return {
        "hwnd": int(target),
        "width": int(getattr(img, "width", 0) or 0),
        "height": int(getattr(img, "height", 0) or 0),
        "region": [int(v) for v in region],
        "format": "png",
        "image_base64": base64.b64encode(buf.getvalue()).decode("ascii"),
    }


def ocr_window(hwnd: Optional[int] = None, min_confidence: Optional[float] = None) -> Dict[str, Any]:
    """对目标窗口做一次 OCR，返回文本块（center 为屏幕坐标）。"""
    target = resolve_window(hwnd)
    _window_region(target)  # 先校验窗口可用，避免对着已最小化窗口空跑 OCR
    raw_items = _ocr_items(target)
    items: List[Dict[str, Any]] = []
    threshold = None
    if min_confidence is not None:
        try:
            threshold = float(min_confidence)
        except (TypeError, ValueError):
            raise AgentError("bad_request", f"min_confidence 不是数字: {min_confidence!r}") from None
    for item in raw_items:
        try:
            conf = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if threshold is not None and conf < threshold:
            continue
        center = item.get("center") or (0, 0)
        box = item.get("box") or (0, 0, 0, 0)
        try:
            cx, cy = int(center[0]), int(center[1])
        except (TypeError, IndexError, ValueError):
            cx, cy = 0, 0
        try:
            box_list = [int(round(float(v))) for v in list(box)[:4]]
        except (TypeError, ValueError):
            box_list = []
        items.append({
            "text": str(item.get("text") or ""),
            "confidence": round(conf, 4),
            "center": [cx, cy],
            "box": box_list,
            "source": str(item.get("source") or ""),
        })
    return {"hwnd": int(target), "items": items, "count": len(items)}


def click_screen_point(x: float, y: float, hwnd: Optional[int] = None, clicks: int = 1) -> Dict[str, Any]:
    """按屏幕坐标点击目标窗口内某点（先校验坐标落在窗口矩形内，再走前台点击守卫）。"""
    target = resolve_window(hwnd)
    left, top, width, height = _window_region(target)
    try:
        xi, yi = int(round(float(x))), int(round(float(y)))
    except (TypeError, ValueError):
        raise AgentError("bad_request", f"点击坐标不是数字: ({x!r}, {y!r})") from None
    if not (left <= xi < left + width and top <= yi < top + height):
        raise AgentError(
            "bad_request",
            f"点击坐标 ({xi}, {yi}) 不在目标窗口范围内: HWND={target} rect=({left}, {top}, {width}, {height})",
        )
    try:
        count = max(1, min(int(clicks or 1), 5))
    except (TypeError, ValueError):
        count = 1
    lx, ly = xi - left, yi - top
    try:
        ok = _click_local(target, lx, ly, count)
    except AgentError:
        raise
    except Exception as exc:
        raise AgentError("input_failed", f"点击失败: {exc}") from exc
    if not ok:
        raise AgentError("input_blocked", "点击被前台/遮挡防护拦下（目标窗口不在前台或被其他窗口遮挡）")
    return {"hwnd": int(target), "x": xi, "y": yi, "local_x": lx, "local_y": ly, "clicks": count}


def click_text(
    text: str,
    hwnd: Optional[int] = None,
    min_confidence: float = 0.6,
    clicks: int = 1,
) -> Dict[str, Any]:
    """在当前窗口 OCR 结果里找文字并点击其中心：整词相等优先，其次子串包含。"""
    needle = "".join(str(text or "").split())
    if not needle:
        raise AgentError("bad_request", "text 不能为空")
    target = resolve_window(hwnd)
    ocr = ocr_window(target, min_confidence=None)
    best = None
    best_rank = 0
    for item in ocr["items"]:
        raw_text = "".join(str(item.get("text") or "").split())
        if not raw_text:
            continue
        if raw_text == needle:
            rank = 2
        elif needle in raw_text:
            rank = 1
        else:
            continue
        conf = float(item.get("confidence") or 0.0)
        if best is None or rank > best_rank or (rank == best_rank and conf > best[0]):
            best = (conf, item)
            best_rank = rank
    if best is None:
        raise AgentError("text_not_found", f"未在目标窗口 OCR 中找到文本: {text!r}")
    conf, item = best
    try:
        threshold = float(min_confidence)
    except (TypeError, ValueError):
        threshold = 0.6
    if conf < threshold:
        raise AgentError(
            "text_not_found",
            f"找到文本 {item.get('text')!r} 但置信度 {conf:.2f} 低于阈值 {threshold:.2f}",
        )
    center = item.get("center") or [0, 0]
    clicked = click_screen_point(center[0], center[1], target, clicks=clicks)
    return {
        "matched_text": str(item.get("text") or ""),
        "confidence": round(conf, 4),
        "hwnd": int(target),
        "click": clicked,
    }


def press_key(key: str, hwnd: Optional[int] = None) -> Dict[str, Any]:
    """向目标窗口发一次扫描码按键（先置前并校验前台归属，失败不发输入）。"""
    k = _validate_key(key)
    target = resolve_window(hwnd)
    left, top, width, height = _window_region(target)
    try:
        _focus_window(target)
    except Exception as exc:
        LOGGER.debug("[Agent] 聚焦目标窗口失败: %s", exc)
    time.sleep(0.15)
    block = _check_foreground(target, left + width // 2, top + height // 2)
    if block:
        raise AgentError("input_blocked", f"按键被前台防护拦下: {block}")
    try:
        _press_key_scancode(k)
    except Exception as exc:
        raise AgentError("input_failed", f"按键失败: {exc}") from exc
    return {"hwnd": int(target), "key": k}
