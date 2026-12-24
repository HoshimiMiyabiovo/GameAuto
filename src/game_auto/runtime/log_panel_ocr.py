# -*- coding: utf-8 -*-
r"""日志面板小字取证（2026-12-18）。

## 为什么有这个模块

CJ（赛尔号·重聚脱机巅峰）第 8 步「确认开打」的成败证据，全在工具**左下那块
日志面板**上：点「一键刷任务」后有没有回显「开始匹配 / 匹配成功」，只有面板知
道。但整窗 OCR 对那块 10px 小字几乎读不出来——`flow_failures#891` 取证里面板
三行只剩时间戳，正文整块丢失（`[12-18 11:24:19]` / `初婚化资源完成`），事后
只能靠人眼看截图猜。

工具自己的日志文件在安装目录（`<工具目录>\log*.txt` 之类），既不在工作区内、
沙盒也拿不到；而**面板本身就是它的日志**。所以把面板单独裁出来放大再识别：
12px 的字 ×3 = 36px 的识别输入，正文就能读出来了。

## 用法

    from .log_panel_ocr import capture_log_panel
    panel = capture_log_panel(logger, hwnd, frac=[0.04, 0.67, 0.66, 0.86])
    panel["lines"]   # 每个识别行一条（已按 y 分组合并、按 x 排序）

返回字典永远存在，读不出来时 `ok=False` + `reason` 说明卡在哪一步
（no_window / no_region / no_screenshot / no_engine / ocr_failed）。

## 铁律

1. **旁路取证，永不抛异常**：调用点在失败分支里，取证炸了不能掩盖原失败；
2. **区域坐标系与流程步骤一致**：frac 是窗口相对比例 `[x0, y0, x1, y1]`，
   换算直接复用 `flow_vision._step_ocr_region`，和 `ocr_region_frac` 同一套，
   不要在这里另写一份（否则会和步骤实际搜索的区域错位）；
3. **失败即降级**：没有窗口句柄、比例不对、引擎不可用都只是少一段证据，
   调用方照常收口。
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..services.file_ownership import ensure_owner_full_control
from ..services.safe_log import safe_debug

# 放大倍数上限：面板通常 600~1000px 宽，×3 后 ~3000px；再大既慢又容易爆内存
DEFAULT_SCALE = 3.0
MAX_SCALE = 4.0
# 放大后的像素总量上限（约 1600 万，单帧 RGB 约 48MB）
MAX_PIXELS = 16_000_000
# 面板一次最多取多少行（面板能滚动，全取会稀释日志）
DEFAULT_MAX_LINES = 12
# 同一行判定阈值：纵向中心差 < 该行的 0.6 倍行高即视为同一行
_LINE_MERGE_RATIO = 0.6

_UNSAFE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff._-]+")


def _safe_tag(text: str, limit: int = 32) -> str:
    return (_UNSAFE.sub("_", str(text or "").strip())[:limit] or "panel").strip("_")


def _window_rect(hwnd) -> Optional[Tuple[int, int, int, int]]:
    """窗口矩形 (left, top, width, height)；最小化占位值(-32000)按取不到处理。

    与 `foreground_flow_runner._window_rect` 同口径（那边不 import 本模块，
    这里也不 import 它，避免取证旁路和主流程互相牵扯）。
    """
    try:
        import win32gui

        left, top, right, bottom = win32gui.GetWindowRect(int(hwnd))
    except Exception:
        return None
    if right <= left or bottom <= top:
        return None
    if left <= -30000 and top <= -30000:
        return None
    return left, top, right - left, bottom - top


def _region_from_frac(frac, rect) -> Optional[Tuple[int, int, int, int]]:
    """[x0,y0,x1,y1] 窗口相对比例 → 屏幕绝对 (left, top, width, height)。"""
    if not frac:
        return None
    try:
        from .flow_vision import _step_ocr_region
    except ImportError:
        # 兜底：flow_vision 不可用（测试桩/单独 import）时按同一公式手算
        _step_ocr_region = None
    if _step_ocr_region is not None:
        # 只兜 ImportError：_step_ocr_region 自身的 bug 不能被静默回退到第二份公式
        return _step_ocr_region(frac, rect)
    try:
        fx0, fy0, fx1, fy1 = (float(v) for v in frac)
    except (TypeError, ValueError):
        return None
    if not rect or len(rect) != 4:
        return None
    left, top, w, h = rect
    if w <= 0 or h <= 0:
        return None
    x0, y0 = left + fx0 * w, top + fy0 * h
    width = max(1, int((fx1 - fx0) * w))
    height = max(1, int((fy1 - fy0) * h))
    if width < 8 or height < 8:
        return None
    return int(x0), int(y0), width, height


def _clamp_scale(scale, size: Tuple[int, int]) -> float:
    """按目标像素总量夹住放大倍数（太小也无意义，统一不低于 1.0）。"""
    try:
        k = float(scale if scale is not None else DEFAULT_SCALE)
    except (TypeError, ValueError):
        k = DEFAULT_SCALE
    k = max(1.0, min(MAX_SCALE, k))
    try:
        w, h = int(size[0]), int(size[1])
    except Exception:
        return k
    if w <= 0 or h <= 0:
        return k
    while k > 1.0 and w * k * h * k > MAX_PIXELS:
        k = round(k - 0.5, 2)
    return max(1.0, k)


def _upscale(img, scale: float):
    """Lanczos 放大 + 轻提对比：深底浅字的小字面板放大后对比度会被插值拉平。"""
    if scale <= 1.0:
        return img
    from PIL import Image, ImageEnhance

    w, h = img.size
    big = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    try:
        big = ImageEnhance.Contrast(big.convert("RGB")).enhance(1.3)
    except Exception:
        return big
    return big


def _normalize(results) -> List[Dict[str, Any]]:
    """把引擎输出统一成 [{'text','conf','box','cx','cy','h'}]，异常条目直接丢。"""
    items: List[Dict[str, Any]] = []
    for entry in results or []:
        try:
            box, text, conf = entry[0], entry[1], entry[2]
            text = str(text or "").strip()
            if not text:
                continue
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
        except Exception:
            continue
        x1, x2 = min(xs), max(xs)
        y1, y2 = min(ys), max(ys)
        items.append({
            "text": text,
            "conf": float(conf or 0.0),
            "box": (int(x1), int(y1), int(x2), int(y2)),
            "cx": (x1 + x2) / 2.0,
            "cy": (y1 + y2) / 2.0,
            "h": max(1.0, y2 - y1),
        })
    return items


def _group_lines(items: Sequence[Dict[str, Any]], max_lines: int) -> List[str]:
    """按纵向中心分组还原成"行"，行内按 x 拼接。

    面板一行往往被检测头切成 2~3 段（时间戳 / 正文），不合并会读成碎片。
    """
    if not items:
        return []
    ordered = sorted(items, key=lambda it: (it["cy"], it["cx"]))
    lines: List[Dict[str, Any]] = []
    for it in ordered:
        target = None
        for line in lines:
            tol = _LINE_MERGE_RATIO * max(line["h"], it["h"])
            if abs(line["cy"] - it["cy"]) <= tol:
                target = line
                break
        if target is None:
            lines.append({"cy": it["cy"], "h": it["h"], "parts": [it]})
        else:
            target["parts"].append(it)
            n = len(target["parts"])
            target["cy"] = (target["cy"] * (n - 1) + it["cy"]) / n
            target["h"] = max(target["h"], it["h"])
    lines.sort(key=lambda line: line["cy"])
    out: List[str] = []
    for line in lines:
        parts = sorted(line["parts"], key=lambda it: it["cx"])
        text = " ".join(p["text"] for p in parts).strip()
        if text:
            out.append(text)
    if max_lines and len(out) > int(max_lines):
        # 面板通常最新一行在最下面，留尾部
        out = out[-int(max_lines):]
    return out


def _save(img, tag: str) -> str:
    """把放大后的面板图存到 artifacts/flow_failures，方便人眼复核。"""
    try:
        from ..settings.paths import FLOW_FAILURE_DIR

        FLOW_FAILURE_DIR.mkdir(parents=True, exist_ok=True)
        name = f"{time.strftime('%Y%m%d_%H%M%S')}_logpanel_{_safe_tag(tag)}.jpg"
        path = FLOW_FAILURE_DIR / name
        img.convert("RGB").save(path, "JPEG", quality=85)
        ensure_owner_full_control(path)
        return str(path)
    except Exception:
        return ""


def capture_log_panel(
    logger: Optional[logging.Logger] = None,
    hwnd=None,
    *,
    frac=None,
    scale=None,
    max_lines=None,
    engine=None,
    save_image: bool = False,
    tag: str = "",
) -> Dict[str, Any]:
    """裁剪日志面板 → 放大 → OCR，返回识别到的行。永不抛异常。

    frac        : 窗口相对比例 [x0, y0, x1, y1]；与步骤 `ocr_region_frac` 同坐标系。
    scale       : 放大倍数（默认 3.0，按像素上限自动夹住）。
    max_lines   : 最多返回多少行（默认 12，取末尾）。
    engine      : 复用调用方已有引擎；None 时取默认 onnxocr v6。
    save_image  : 是否把放大后的面板图另存一张（默认否，失败截图已有一帧）。
    """
    out: Dict[str, Any] = {
        "ok": False,
        "reason": "",
        "region": None,
        "scale": 0.0,
        "texts": [],
        "lines": [],
        "image": "",
        "elapsed_ms": 0.0,
    }
    try:
        rect = _window_rect(hwnd)
        if rect is None:
            out["reason"] = "no_window"
            return out
        region = _region_from_frac(frac, rect)
        if region is None:
            out["reason"] = "no_region"
            return out
        out["region"] = region

        from .ocr_click_tester import grab_screen

        screenshot = grab_screen(region=region)
        if screenshot is None:
            out["reason"] = "no_screenshot"
            return out

        k = _clamp_scale(scale, screenshot.size)
        out["scale"] = k
        img = _upscale(screenshot, k)
        if save_image:
            out["image"] = _save(img, tag)

        eng = engine
        if eng is None:
            from .ocr_click_tester import _get_onnxocr_engine

            eng = _get_onnxocr_engine() if callable(_get_onnxocr_engine) else None
        if eng is None:
            out["reason"] = "no_engine"
            return out

        import numpy as np

        started = time.time()
        try:
            results, _elapse = eng(np.asarray(img))
        except Exception as exc:  # noqa: BLE001 - 引擎异常按"读不出"处理
            out["reason"] = f"ocr_failed: {exc}"[:200]
            return out
        out["elapsed_ms"] = round((time.time() - started) * 1000, 1)

        items = _normalize(results)
        out["texts"] = [it["text"] for it in items]
        out["lines"] = _group_lines(items, DEFAULT_MAX_LINES if max_lines is None else max_lines)
        out["ok"] = bool(out["lines"])
        out["reason"] = "" if out["ok"] else "empty"
        return out
    except Exception as exc:  # noqa: BLE001 - 旁路取证，任何异常都只降级
        out["reason"] = f"exception: {exc}"[:200]
        safe_debug(logger, "[日志面板取证] 异常（已忽略）: %s", exc)
        return out
