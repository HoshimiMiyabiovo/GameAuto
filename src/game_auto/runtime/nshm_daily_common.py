# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板 的共享底层原语（2026-12-21 从 nshm_daily.py 拆出）。

职责：把「OCR 一帧 / 文本归一化 / 可中断睡眠 / 点击闸 / ESC / 领奖浮层判定」
这些每个子活动都要用的薄封装收在一处，供看板编排 `nshm_daily.py` 与各子模块
（`nshm_daily_board` / `nshm_daily_moments` / `nshm_daily_favor` /
`nshm_daily_photo` / `nshm_daily_town` / `nshm_daily_youli` /
`nshm_daily_progress` / `nshm_daily_carnival` / `nshm_daily_weekly_box` /
`nshm_daily_weekly_activity`）共用。

依赖方向只向下：本模块不 import 任何 `nshm_daily_*` 子模块、也不碰看板判据，
避免成环。底层实现全部复用 `nshm_youli`（OCR / 点击闸 / 可中断睡眠 / 心跳 /
取证）；`_norm` 直接走无依赖的 `ocr_text.normalize_ocr_text`（纯函数要在没装
OCR 的测试环境里单独跑）。

测试打桩口径：OCR/点击/等待这些共享原语一律 patch 本模块 `nshm_daily_common`
（`_youli` / `_scan` / `_click_frac` / `_sleep` / `_stopped`）——子模块与编排层
都是按模块属性调用 `common._xxx(...)`，patch 各子模块上的同名绑定不生效。
"""

from __future__ import annotations

import logging
from typing import Callable, Dict, Optional, Sequence, Tuple


LOG_TAG = "[逆水寒日课]"


ACTION_COOLDOWN_SEC = 1.2
PAGE_SETTLE_SEC = 1.5


# ── 基础工具：能复用的都复用 nshm_youli（OCR / 点击 / 等待 / 心跳 / 取证）─────

def _youli():
    """惰性拿 nshm_youli 模块：本模块与它共用 OCR、点击闸、可中断睡眠与心跳。"""
    from . import nshm_youli

    return nshm_youli


def _norm(text: str) -> str:
    """OCR 文本归一化：直接走无依赖的 ocr_text.normalize_ocr_text。

    刻意不绕 `nshm_youli` 与 `ocr_click_tester`：`plan_next_action` /
    `progress_100_point` 这些纯函数要能在没装 OCR 的测试环境里单独跑
    （套件直跑就是这个场景），且口径必须与全项目一致。
    """
    from .ocr_text import normalize_ocr_text

    return normalize_ocr_text(text)


def _sleep(seconds: float, stop_check: Optional[Callable[[], bool]] = None) -> bool:
    """转发 nshm_youli._sleep（统一契约，参数顺序与其它模块一致：秒数在前）。"""
    return _youli()._sleep(seconds, stop_check)


def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    return _youli()._stopped(stop_check)


def _scan(logger: logging.Logger, hwnd: int):
    """一次截图 + 一次 OCR：返回 (识别结果, PIL 截图, 区域)。像素判据与 OCR 共用一帧。

    为什么不各调各的：卡名与「领取」水印都在同一次 OCR 里，像素亮度也只是同一帧的
    截图；两次抓屏之间卡片可能正好换过（刷新/领取有动画），两帧不一致就会出现
    「名字是游历、水印是另一张卡的，其实是下一张」。
    """
    try:
        from .ocr_click_tester import _ocr_scan

        return _ocr_scan(logger, hwnd=hwnd)
    except Exception as exc:  # noqa: BLE001 - OCR/抓屏异常按「读不到」处理
        logger.debug("%s 截图/OCR 异常: %s", LOG_TAG, exc)
        return [], None, None


def _mean_brightness(image, box_frac: Tuple[float, float, float, float],
                     region) -> Optional[float]:
    """窗口比例框内的平均灰度（0~255）；取不到返回 None。"""
    if image is None or not region:
        return None
    try:
        from PIL import ImageStat

        left, top, w, h = region
        img_w, img_h = image.size
        x0, y0, x1, y1 = box_frac
        px = (
            max(0, min(img_w - 1, int(img_w * x0))),
            max(0, min(img_h - 1, int(img_h * y0))),
            max(1, min(img_w, int(img_w * x1))),
            max(1, min(img_h, int(img_h * y1))),
        )
        if px[2] <= px[0] or px[3] <= px[1]:
            return None
        patch = image.crop(px).convert("L")
        return float(ImageStat.Stat(patch).mean[0])
    except Exception:  # noqa: BLE001 - 缺 PIL/裁剪失败按「无亮度」处理
        return None


def _local_frac_box(item: Dict, region) -> Optional[Tuple[float, float, float, float]]:
    """OCR 项 → 窗口比例框（优先用截图局部 box，缺 box 时用屏幕 center 反算）。"""
    if not region:
        return None
    left, top, w, h = region
    if not w or not h:
        return None
    try:
        box = item.get("box")
        if box and len(box) == 4:
            x0, y0, x1, y1 = (float(box[0]) - left, float(box[1]) - top,
                              float(box[2]) - left, float(box[3]) - top)
        elif item.get("center"):
            cx = float(item["center"][0]) - left
            cy = float(item["center"][1]) - top
            x0, y0, x1, y1 = cx - 1, cy - 1, cx + 1, cy + 1
        else:
            return None
    except (TypeError, ValueError):
        return None
    return (x0 / w, y0 / h, x1 / w, y1 / h)


def _click_frac(logger: logging.Logger, rect, frac: Tuple[float, float]) -> bool:
    return _youli()._click_frac(logger, rect, (float(frac[0]), float(frac[1])))


def _press_escape(logger: logging.Logger) -> None:
    _youli()._press_escape(logger)


def _has_reward_popup(results: Sequence[Dict]) -> bool:
    """当前帧是不是「获得奖励」领奖浮层（恭喜获得 / 点击空白处关闭界面）。"""
    y = _youli()
    texts = y._texts(results)
    return y._hit(texts, y.REWARD_POPUP_TEXTS) or y._hit(texts, y.BLANK_CLOSE_TEXTS)
