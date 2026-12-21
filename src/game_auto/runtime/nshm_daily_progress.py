# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板收尾「100 进度节点」（看板左下日课点进度）。

定位：左下 `日课点进度` 那一排菱形 + 下方数字（20/40/60/80/100）。数字好认、菱形
不好认，所以定位走 OCR 找「100」，再往上提 `PROGRESS_NODE_DY`（实测数字中心与
菱形中心差 0.051×窗高）；OCR 找不到才退回实测比例点 `PROGRESS_100_FALLBACK_FRAC`。
`_claim_progress_100` 点击后只认「出现领奖浮层」为真领到（2026-12-15 收口改严：
没有浮层 = 未到 100 或今日已领，不能把没到 100 的日课当成点成功过）。

OCR/点击/等待走 `nshm_daily_common`；测试打桩口径：本模块函数都在本模块 patch。
"""

from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG


# ── 日课点进度（左下，100 节点）─────────────────────────────────────────────
PROGRESS_REGION_FRAC = (0.0, 0.84, 0.58, 1.0)
PROGRESS_100_TEXTS = ("100",)
# 文字中心 → 菱形中心：实测差 0.051×窗高（数字在菱形下方）
PROGRESS_NODE_DY = -0.051
PROGRESS_100_FALLBACK_FRAC = (0.4745, 0.8957)


def progress_100_point(results: Sequence[Dict], region) -> Optional[Tuple[float, float]]:
    """左下「日课点进度」100 节点的点击点（窗口比例）；认不到返回 None。

    优先 OCR 找「100」再往上提一颗菱形的高度；没有就把候选文字放宽成「含 100」的
    短串（OCR 偶尔把 100 读成 10O / 1OO，短串仍能拦住长数字如 1000）。
    """
    if not region:
        return None
    x0, y0, x1, y1 = PROGRESS_REGION_FRAC
    best = None
    best_x = -1.0
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not text or len(text) > 4:
            continue
        if not any(w in text for w in PROGRESS_100_TEXTS):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        if cx > best_x:
            best, best_x = (cx, cy), cx
    if best is None:
        return None
    return (best[0], best[1] + PROGRESS_NODE_DY)


def _claim_progress_100(logger, hwnd, rect, stop_check) -> Tuple[bool, str]:
    """点左下「日课点进度」的 100 节点，并报告有没有领到。"""
    y = common._youli()
    results, _image, region = common._scan(logger, hwnd)
    pt = progress_100_point(results, region)
    if pt is None:
        pt = PROGRESS_100_FALLBACK_FRAC
        logger.info("%s 未认出 100 数字，按实测比例点兜底 %s", LOG_TAG, PROGRESS_100_FALLBACK_FRAC)
    else:
        logger.info("%s 点 100 进度节点 @ 比例 %s", LOG_TAG, (round(pt[0], 4), round(pt[1], 4)))
    if not common._click_frac(logger, rect, pt):
        return False, "100 进度节点点击失败（前台归属闸拒绝/坐标异常）"
    if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止"
    after = common._scan(logger, hwnd)[0]
    texts = y._texts(after)
    if y._hit(texts, y.REWARD_POPUP_TEXTS) or y._hit(texts, y.BLANK_CLOSE_TEXTS):
        y._dismiss_popups(logger, hwnd, stop_check)
        return True, "100 进度奖励已领取"
    # 没有领奖浮层 = 没能证明真领到（2026-12-15 实跑日课点只有 40 时也走这里，
    # 旧实现返回 True 把没到 100 的日课当成点成功过）；改严收口后按未领到处理。
    return False, "已点 100 进度节点但未见领奖浮层（未到 100 或今日已领）"
