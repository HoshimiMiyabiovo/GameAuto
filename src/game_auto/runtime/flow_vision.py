"""流程视觉定位：模板匹配 + OCR 定位的原子能力（2026-11-30 从 foreground_flow_runner 拆出）。

拆分背景
--------
`foreground_flow_runner.py` 涨到 3800 行，其中约 900 行是「在窗口里找到目标」这件
事的纯工具函数：模板图缓存、单次 OpenCV 匹配、屏幕/窗口内定位、OCR 标注定位、
局部搜索区域换算。它们无共享可变状态（除模板图缓存），与编排水流无关，搬出来让
runner 只留编排。

**本模块只放原子能力，不放编排**。语义层（模板命中后还要验页面特征、弹窗词优先、
失败取证）留在 runner 的 `_locate_with_ocr_fallback`，因为它需要和步骤配置、日志
标签、失败证据打交道，属于流程语义而非视觉原语。

与 runner 的兼容契约（重要）
--------------------------
历史测试大量使用 `mock.patch.object(ffr, "_locate_template_in_window", ...)` 这类
「替换 runner 模块属性」的打桩方式，靠的是「被调方查 runner 的全局名」这套机制。
为了让这些打桩继续生效，runner 里保留**同名转发函数**，本模块内**不互相直接调用**：

- runner 的 `_locate_template_in_window` 会自己查 `_window_rect` 和
  `_locate_template_on_screen`，再调本模块的 `_match_template_cv2_once`；
- 本模块的任何函数都不调用 runner 里的同名转发层，避免出现「绕过打桩」的调用路径。

换句话说：**搬走的是算法，留在 runner 的是接线**。改本模块前先确认这条契约，
否则会静默破坏回归套件（打桩失效 = 测试去截真实屏幕）。
"""

from __future__ import annotations

import logging
import math
import os
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

Rect = Tuple[int, int, int, int]
_LOGGER = logging.getLogger("GameAutomation")

# 模板图缓存：避免每次匹配都 Image.open 读盘（抄 ok-script FeatureSet 预加载思路）
_TEMPLATE_IMAGE_CACHE: Dict[str, Any] = {}
_TEMPLATE_CACHE_LIMIT = 64
# 模板匹配参数兜底（与 run_flow 的默认 match_scales / match_confidences 同源）。
DEFAULT_MATCH_SCALES: Tuple[float, ...] = (1.0, 1.25, 0.8)
DEFAULT_MATCH_CONFIDENCES: Tuple[float, ...] = (0.9, 0.85, 0.8)


def _coerce_match_values(values, *, kind: str) -> List[float]:
    """清洗模板匹配参数：返回有效浮点列表；空列表表示没给有效值，由调用方回落默认。"""
    out: List[float] = []
    if values is None or isinstance(values, (str, bytes)):
        return out
    try:
        items = list(values)
    except TypeError:
        return out
    for item in items:
        try:
            value = float(item)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(value):
            continue
        if kind == "scale":
            if value <= 0:
                continue
        elif not (0.0 < value <= 1.0):
            continue
        out.append(value)
    return out


def _normalize_match_scales(scales) -> List[float]:
    """None/空/非法值回落到默认尺度，避免 `for scale in scales` 抛 TypeError。"""
    return _coerce_match_values(scales, kind="scale") or list(DEFAULT_MATCH_SCALES)


def _normalize_match_confidences(confidences) -> List[float]:
    """None/空/非法值回落到默认阈值，避免匹配在 `min(confidences)` 处静默失败。"""
    return _coerce_match_values(confidences, kind="confidence") or list(DEFAULT_MATCH_CONFIDENCES)


def _get_cached_template(template_path: str) -> Optional[Any]:
    if not template_path or not os.path.exists(template_path):
        return None
    img = _TEMPLATE_IMAGE_CACHE.get(template_path)
    if img is not None:
        return img
    try:
        # PIL 先加载规避 OpenCV 中文路径问题，与 _find_by_template 一致
        img = Image.open(template_path)
        img.load()
        # 简单上限防内存膨胀
        if len(_TEMPLATE_IMAGE_CACHE) > _TEMPLATE_CACHE_LIMIT:
            _TEMPLATE_IMAGE_CACHE.clear()
        _TEMPLATE_IMAGE_CACHE[template_path] = img
        return img
    except Exception:
        return None


def _match_template_cv2_once(
    screenshot: Any,
    tpl: Any,
    confidences,
    use_color: bool = False,
) -> Optional[Tuple[int, int]]:
    """单张截图上对单个尺度模板匹配一次，返回截图内中心坐标。

    同一张 matchTemplate 结果只取全局最大值，与最低阈值比一次即可
    （等价于旧高→低逐阈值循环，但少做 N-1 次 minMaxLoc）。

    use_color=True 走 BGR 三通道匹配：灰度过不了的红/蓝同形图标
    （异环质感骰子 vs 捏造骰子，灰度互匹配 0.976、彩色 0.689）靠这个分开。
    代价是单次匹配慢 2~3 倍，而且对渲染色差更敏感；**默认关闭**，
    只有 step/item 显式配 color_match 才开。
    """
    try:
        import cv2
        import numpy as np
        confidences = _normalize_match_confidences(confidences)

        def _to_array(src):
            if hasattr(src, "convert"):
                return np.asarray(src.convert("RGB"))
            arr = np.asarray(src)
            # 非 PIL 输入按 OpenCV 约定当 BGR，转成 RGB 与 PIL 分支统一
            if arr.ndim == 3 and arr.shape[2] >= 3:
                return arr[:, :, 2::-1] if arr.shape[2] == 3 else cv2.cvtColor(arr, cv2.COLOR_BGRA2RGB)
            return arr

        scr_arr = _to_array(screenshot)
        tpl_arr = _to_array(tpl)
        if use_color:
            scr_img = scr_arr
            tpl_img = tpl_arr
            if scr_img.ndim != 3 or tpl_img.ndim != 3:
                return None   # 彩色匹配遇到灰度图直接放弃，不瞎猜
            if scr_img.shape[2] != tpl_img.shape[2]:
                return None
        else:
            scr_img = cv2.cvtColor(scr_arr, cv2.COLOR_RGB2GRAY) if scr_arr.ndim == 3 else scr_arr
            tpl_img = cv2.cvtColor(tpl_arr, cv2.COLOR_RGB2GRAY) if tpl_arr.ndim == 3 else tpl_arr
        if tpl_img.shape[0] > scr_img.shape[0] or tpl_img.shape[1] > scr_img.shape[1]:
            return None
        res = cv2.matchTemplate(scr_img, tpl_img, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        min_conf = float(min(confidences))
        if max_val >= min_conf:
            h, w = tpl_img.shape[:2]
            return int(max_loc[0] + w // 2), int(max_loc[1] + h // 2)
    except Exception as exc:
        _LOGGER.debug("[模板] 匹配异常: %s", exc)
    return None


def _window_available_for_ocr(hwnd: int) -> bool:
    """窗口当前能否被 OCR 取到有效区域（最小化/句柄失效/尺寸为 0 → False）。

    与 `ocr_click_tester._ocr_scan` 的「窗口不可用」分支同源：那种状态下 OCR
    一定返回空结果，上层却只会当「未匹配」继续轮询到 timeout_sec。
    2026-11-04 异环启动器在启动器/游戏本体间反复换窗口，就是这样空转了
    12 分钟（20:35:31→20:47:23）却连一条失败记录都没留下。

    注意只判「窗口不可用」，**不判被遮挡**：异环可后台点击，被别的窗口挡住
    不影响操作，不该因此把流程判死。
    """
    try:
        from .ocr_click_tester import _ensure_window_region

        return _ensure_window_region(hwnd) is not None
    except Exception as exc:  # noqa: BLE001 - 探测失败也按不可用，靠连续时长阈值兜底
        logging.getLogger("GameAutomation").debug("[流程] 窗口可用性探测失败: %s", exc)
        return False


def _ocr_locate_labeled_in_window(
    logger: logging.Logger,
    hwnd: Optional[int],
    target_text: Any,
    min_confidence: float = 0.5,
    search_region: Optional[Tuple[int, int, int, int]] = None,
    exclude_texts: Optional[List[str]] = None,
    match_mode: Optional[str] = None,
    anchor: Any = None,
    near: Optional[Dict] = None,
    ambiguous_action: str = "warn",
    debug_tag: Optional[str] = None,
    save_debug: bool = False,
    engine: Optional[object] = None,
    window_rect_fn=None,
    normalize_texts_fn=None,
) -> Optional[Tuple[str, Tuple[int, int]]]:
    """
    使用OCR在窗口中定位目标文字，并返回命中的候选词（_ocr_locate_in_window 的带标签版）。
    返回 (命中的候选词, 窗口局部坐标) 或 None。
    单次截图+单次 OCR 同时匹配全部候选（dismiss_texts 与目标文字共用一次扫描）。
    engine: 指定推理引擎（None 用默认 onnxocr v6；高精度步骤同引擎）。

    window_rect_fn / normalize_texts_fn: 由调用方注入 `_window_rect` 与
        `_normalize_target_text_candidates`。窗口矩形换算必须走 runner 的全局名，
        否则测试对 `_window_rect` 的打桩会被静默绕过（见本模块 docstring 的兼容契约）。
    """
    if normalize_texts_fn is None:
        normalize_texts_fn = _normalize_target_text_candidates
    if window_rect_fn is None:
        raise TypeError("_ocr_locate_labeled_in_window 需要 window_rect_fn（窗口矩形换算必须走调用方全局名）")

    target_candidates = normalize_texts_fn(target_text)
    if not target_candidates:
        return None

    try:
        from .ocr_click_tester import ocr_find_any_text

        # 单次截图+单次 OCR 匹配全部候选（抄 ok-script match=[...] 一次过滤）
        if search_region:
            result = ocr_find_any_text(
                target_texts=target_candidates,
                logger=logger,
                hwnd=None,
                region=search_region,
                min_confidence=min_confidence,
                exclude_texts=exclude_texts,
                match_mode=match_mode or "legacy",
                anchor=anchor,
                near=near,
                ambiguous_action=ambiguous_action,
                debug_tag=debug_tag,
                save_debug=save_debug,
                engine=engine,
            )
        else:
            result = ocr_find_any_text(
                target_texts=target_candidates,
                logger=logger,
                hwnd=hwnd,
                min_confidence=min_confidence,
                exclude_texts=exclude_texts,
                match_mode=match_mode or "legacy",
                anchor=anchor,
                near=near,
                ambiguous_action=ambiguous_action,
                debug_tag=debug_tag,
                save_debug=save_debug,
                engine=engine,
            )
        if not result:
            return None
        center = result["center"]
        matched = str(result.get("matched_target") or target_candidates[0])
        if not hwnd:
            return (matched, center)
        rect = window_rect_fn(hwnd)
        if not rect:
            # 目标窗口当前不可用（最小化/已关闭，rect 是 -32000 占位值或空）：
            # 无法把屏幕坐标换算成窗口局部坐标，此时给坐标必然错位。
            # 返回 None 让上层按"未匹配"重试（步骤会重新 focus/还原窗口）。
            return None
        left, top, _, _ = rect
        return (matched, (center[0] - left, center[1] - top))
    except Exception as e:
        logger.debug('OCR定位失败: %s', str(e))
    return None


def _ocr_locate_in_window(
    logger: logging.Logger,
    hwnd: Optional[int],
    target_text: Any,
    min_confidence: float = 0.5,
    search_region: Optional[Tuple[int, int, int, int]] = None,
    exclude_texts: Optional[List[str]] = None,
    match_mode: Optional[str] = None,
    anchor: Any = None,
    near: Optional[Dict] = None,
    ambiguous_action: str = "warn",
    debug_tag: Optional[str] = None,
    save_debug: bool = False,
    engine: Optional[object] = None,
    window_rect_fn=None,
    normalize_texts_fn=None,
) -> Optional[Tuple[int, int]]:
    """
    使用OCR在窗口中定位目标文字（备选方案）。
    返回窗口局部坐标或None。
    search_region: 屏幕坐标的局部搜索区域 (left, top, width, height)，限制OCR搜索范围
    match_mode / anchor / near: 结构化匹配配置（精确>前缀>子串 + 锚点几何）
    engine: 指定推理引擎（None 用默认 onnxocr v6）。

    window_rect_fn / normalize_texts_fn: 见 `_ocr_locate_labeled_in_window`。
    """
    hit = _ocr_locate_labeled_in_window(
        logger,
        hwnd,
        target_text,
        min_confidence=min_confidence,
        search_region=search_region,
        exclude_texts=exclude_texts,
        match_mode=match_mode,
        anchor=anchor,
        near=near,
        ambiguous_action=ambiguous_action,
        debug_tag=debug_tag,
        save_debug=save_debug,
        engine=engine,
        window_rect_fn=window_rect_fn,
        normalize_texts_fn=normalize_texts_fn,
    )
    return hit[1] if hit else None


def _step_ocr_region(frac, rect) -> Optional[Tuple[int, int, int, int]]:
    """窗口相对比例 [x0,y0,x1,y1] → 屏幕绝对 (left, top, width, height)。

    每轮用当前窗口矩形实时换算：窗口移动/换屏自动跟随；窗口尺寸变化时按比例
    缩放（对固定布局的应用如 XM 脚本窗口是稳定的）。算不出返回 None（回退全窗扫描）。
    """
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
    return (
        int(x0), int(y0),
        max(1, int((fx1 - fx0) * w)), max(1, int((fy1 - fy0) * h)),
    )


def _calc_local_search_region(
    center_local: Tuple[int, int],
    template_path: str,
    hwnd: int,
    scale: float = 2.0,
    window_rect_fn=None,
) -> Optional[Tuple[int, int, int, int]]:
    """
    以识别位置为中心，按模板的scale倍大小计算局部搜索区域（屏幕坐标）。
    用于限制OCR搜索范围，防止页面其他内容（如通知）干扰识别。
    返回：(left, top, width, height) 屏幕坐标，或None

    window_rect_fn: 由调用方注入 runner 的 `_window_rect`，保持打桩可见（见模块 docstring）。
    """
    if not template_path or not os.path.exists(template_path):
        return None
    if window_rect_fn is None:
        raise TypeError("_calc_local_search_region 需要 window_rect_fn（窗口矩形换算必须走调用方全局名）")
    try:
        tpl = Image.open(template_path)
        region_w = int(tpl.width * scale)
        region_h = int(tpl.height * scale)
        rect = window_rect_fn(hwnd)
        if not rect:
            return None
        left, top, _, _ = rect
        screen_x = left + center_local[0]
        screen_y = top + center_local[1]
        x1 = max(0, screen_x - region_w // 2)
        y1 = max(0, screen_y - region_h // 2)
        return (x1, y1, region_w, region_h)
    except Exception:
        return None


# 文本候选归一化随视觉定位一起搬来（OCR 候选词处理是视觉层的一部分）。
# runner 侧保留同名转发，供测试与其自身调用，行为完全一致。
def _normalize_target_text_candidates(target_text: Any) -> List[str]:
    if target_text is None:
        return []
    if isinstance(target_text, str):
        values = [target_text]
    elif isinstance(target_text, (list, tuple, set)):
        values = list(target_text)
    else:
        values = [str(target_text)]

    unique_values: List[str] = []
    seen = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        unique_values.append(text)
    return unique_values


def band_contains(rect, band, center) -> bool:
    """center（屏幕坐标）是否落在窗口比例区域 band 内；band 缺省/非法时一律算命中。"""
    if not band or not center:
        return True
    try:
        fx0, fy0, fx1, fy1 = (float(v) for v in band)
    except (TypeError, ValueError):
        return True
    if not rect or len(rect) != 4:
        return True
    left, top, width, height = rect
    if width <= 0 or height <= 0:
        return True
    try:
        lx = float(center[0]) - left
        ly = float(center[1]) - top
    except (TypeError, ValueError):
        return True
    return (fx0 * width) <= lx <= (fx1 * width) and (fy0 * height) <= ly <= (fy1 * height)


def find_text_anchor(results, rect, texts, band=None):
    """在当帧 OCR 结果里找锚点文字，返回 (item, 命中的配置文本)；找不到 (None, "")。

    texts 任一被包含（归一化后）即算命中，取置信度最高的那个；band 给了就只认
    落在该窗口比例区域内的命中——同一句文案出现在页头/促销位时靠它排除。
    """
    from .ocr_click_tester import _normalize_text

    wanted = [str(t).strip() for t in (texts or []) if str(t or "").strip()]
    if not wanted or not rect:
        return None, ""
    best = None
    best_text = ""
    for item in results or []:
        text = _normalize_text(str(item.get("text") or ""))
        center = item.get("center")
        if not text or not center:
            continue
        hit = next((w for w in wanted if _normalize_text(w) in text), None)
        if hit is None:
            continue
        if not band_contains(rect, band, center):
            continue
        if best is None or float(item.get("confidence") or 0) > float(best.get("confidence") or 0):
            best, best_text = item, hit
    return best, best_text


def refine_glyph_near(logger, hwnd, sx: int, sy: int, glyphs, region_size=(180, 140)):
    """在预测点附近小区域再 OCR 一次找 ×/X 字形，返回屏幕坐标；找不到 None。

    整窗 OCR 经常漏掉十几像素的图标（2026-12-04 那帧整窗只认到顶部横幅的
    「升级套餐×」，公告卡自己的 × 一个都没出）；裁一小块再识别命中率高得多。
    """
    from .ocr_click_tester import _ocr_scan

    glyph_set = tuple(glyphs or ("×", "x", "X", "✕"))
    try:
        rw, rh = int(region_size[0]), int(region_size[1])
    except (TypeError, IndexError, ValueError):
        rw, rh = 180, 140
    try:
        region = (int(sx) - rw // 2, int(sy) - rh // 2, rw, rh)
        results, _img, _region = _ocr_scan(logger=logger, hwnd=hwnd, region=region)
    except Exception as exc:  # noqa: BLE001 - 精修失败让调用方退回预测点
        logger.debug("锚点附近字形精修 OCR 失败: %s", exc)
        return None
    best = None
    for item in results or []:
        glyph = str(item.get("text") or "").strip()
        center = item.get("center")
        if glyph not in glyph_set or not center:
            continue
        if best is None or float(item.get("confidence") or 0) > float(best.get("confidence") or 0):
            best = item
    return best["center"] if best else None
