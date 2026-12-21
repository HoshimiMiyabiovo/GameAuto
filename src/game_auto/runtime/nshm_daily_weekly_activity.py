# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板 每周「周活跃奖励」子任务（2026-12-15 接入，看板底部进度条）。

## 每周「周活跃奖励」（2026-12-15 接入，看板底部进度条）

用户口径（2026-12-15）：「每天日课领完可以领周活跃奖励，一天 100，一周最多 500」。
看板底部「周活跃奖励」进度条（100/200/300/400/500 五个节点，左边是当前进度圆牌），
两张 1919×1079 手采帧（可领 / 已领）：

1. **可领只认节点图标上方的「可领取」气泡**（`weekly_activity_claim_points`，实帧
   OCR 中心 (723,882)、conf 1.00）：领完后气泡消失、图标叠「已领」（OCR 实帧只读
   出半边「领」，不拿它反判）。区域限定 `WEEKLY_ACTIVITY_REGION_FRAC`（x 0.33~0.70）
   把左边的「日课点进度 / 当前进度」与右边的「探域寻珍 / 风云狂欢礼」挡在外面。
2. **点击点在气泡正下方的奖励图标上**（气泡中心下移 `WEEKLY_ACTIVITY_ICON_DY`
   0.058×窗高，实帧 y≈944）；多个节点按从左到右依次领。
3. **到账判据**：出现领奖浮层（关掉后再扫）或该节点「可领取」气泡消失（横向容差
   `WEEKLY_ACTIVITY_NODE_MATCH_DX`）；最多轮询 3 轮防领取动画没落定。点了没到账的
   节点不再回点，全部未到账则如实失败并取证。
4. **排队位置**：`run_daily_board` 在五卡领取与 100 进度**之后**调它（日课做完才
   累积到 100 的倍数），失败只写摘要、不阻断回大世界；只有真领到才置 `weekly_gained`
   并计入 `did_anything`——空态/失败不得把死掉的日课写成成功。
5. 参数：步骤里的 `weekly_activity` 子字典（`enabled` / `timeout_sec`），不配就走
   模块默认（90s 预算、最多 5 个节点）。

OCR/点击/等待/领奖浮层走 `nshm_daily_common`。
测试打桩口径：`_do_weekly_activity` / `_run_weekly_activity_flow` /
`weekly_activity_claim_points` 都在本模块 patch。
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Sequence, Tuple

from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG, PAGE_SETTLE_SEC


# ── 每周「周活跃奖励」（看板底部进度条，2026-12-15 接入）─────────────────────
# 用户口径：「每天日课领完可以领周活跃奖励，一天 100，一周最多 500」。看板底部
# 「周活跃奖励」进度条：左边「当前进度」圆牌，右边 100/200/300/400/500 五个节点；
# 可领节点在图标上方挂「可领取」气泡，领完气泡消失、图标上叠「已领」（2026-12-15
# 两张 1919×1079 手采帧：可领气泡中心 (723,882)、节点数字中心 (709,1022)）。
# 可领只认气泡文字，不按亮度猜；点击点落在气泡正下方的奖励图标上。
WEEKLY_ACTIVITY_TEXTS = ("周活跃奖励",)
# 折叠态：没有可领取节点时，看板底部把整条进度收成一个汇总格——2026-12-15 11:34
# 实跑帧只显示「140/200 即将领取」，没有「周活跃奖励」字样。这不是失败也不是可领，
# 按「当前未到可领档」跳过（收口改严后必须把它和真正的版式异常分开，否则天天假红）。
WEEKLY_ACTIVITY_COLLAPSED_TEXTS = ("即将领取",)
# 区域：底部进度条一带（x 0.33~0.70 圈住 100~500 节点与可领取气泡；左边挡开
# 「日课点进度 / 当前进度」，右边挡开「探域寻珍 4/8 / 风云狂欢礼」）
WEEKLY_ACTIVITY_REGION_FRAC = (0.33, 0.78, 0.70, 1.0)
WEEKLY_ACTIVITY_CLAIMABLE_TEXTS = ("可领取", "可领")
# 气泡中心 → 节点奖励图标中心：实测气泡 y≈882、图标 y≈944，差 0.058×窗高
WEEKLY_ACTIVITY_ICON_DY = 0.058
# 同一节点的横向容差（节点间距 ≈0.072×窗宽，取一半略小）：验到账时判断这个节点
# 的「可领取」气泡是不是还在
WEEKLY_ACTIVITY_NODE_MATCH_DX = 0.030
# 一周最多 5 个节点（100/200/300/400/500，用户口径「一天 100 一周最多 500」）
WEEKLY_ACTIVITY_MAX_CLAIMS = 5
# 点完等气泡消失/浮层出现：最多轮询 3 次、间隔 0.8s（防领取动画没落定被误判未到账）
WEEKLY_ACTIVITY_POLL_TRIES = 3
WEEKLY_ACTIVITY_POLL_INTERVAL_SEC = 0.8
DEFAULT_WEEKLY_ACTIVITY_TIMEOUT_SEC = 90.0


def weekly_activity_claim_points(
    results: Sequence[Dict], region,
) -> List[Tuple[float, float]]:
    """看板底部「周活跃奖励」进度条上所有可领节点的点击点（窗口比例，从左到右）。

    可领只认节点图标上方的「可领取」气泡（实帧 conf 1.00；领完后气泡消失、图标叠
    「已领」——OCR 对「已领」小字常只读出半边「领」，所以不用「已领」反判）。
    点击点取气泡中心正下方 `WEEKLY_ACTIVITY_ICON_DY` 处的奖励图标：实帧气泡中心
    (0.3768, 0.8174)、图标中心 y≈0.875。区域限定 `WEEKLY_ACTIVITY_REGION_FRAC`
    把「日课点进度 / 当前进度」与右边的「探域寻珍 / 风云狂欢礼」挡在外面。
    """
    if not region:
        return []
    x0, y0, x1, y1 = WEEKLY_ACTIVITY_REGION_FRAC
    points: List[Tuple[float, float]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not text or not any(common._norm(w) in text for w in WEEKLY_ACTIVITY_CLAIMABLE_TEXTS):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        points.append((cx, min(0.995, cy + WEEKLY_ACTIVITY_ICON_DY)))
    points.sort(key=lambda p: p[0])
    return points


def _do_weekly_activity(
    logger, hwnd, step, rect, stop_check, deadline: Optional[float] = None,
) -> Tuple[bool, str, bool]:
    """每周「周活跃奖励」：看板底部进度条上把「可领取」的节点领掉。

    返回 (是否成功, 说明, 是否真拿到收益)。外层 try/except 与风云宝箱/风云狂欢礼同口径：
    先取证再转成失败文案，不让异常冲出 `run_daily_board` 把 100 进度与回大世界带走。
    """
    try:
        return _run_weekly_activity_flow(logger, hwnd, step, rect, stop_check, deadline)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块日课崩掉
        detail = f"周活跃奖励子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            common._youli()._record_failure(
                logger, hwnd, "周活跃奖励子流程异常", detail, common._scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 周活跃奖励异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail, False


def _run_weekly_activity_flow(logger, hwnd, step, rect, stop_check, deadline=None):
    y = common._youli()
    cfg = step.get("weekly_activity")
    cfg = dict(cfg) if isinstance(cfg, dict) else {}
    if cfg.get("enabled") is False:
        return True, "周活跃奖励在步骤参数里关了（跳过）", False
    try:
        timeout = float(cfg.get("timeout_sec") or step.get("weekly_activity_timeout_sec")
                        or DEFAULT_WEEKLY_ACTIVITY_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_WEEKLY_ACTIVITY_TIMEOUT_SEC
    if deadline:
        timeout = min(timeout, max(20.0, deadline - time.time()))
    deadline = time.time() + max(20.0, timeout)

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str, bool]:
        """失败即取证（走统一取证链，flow_key=NSHM_DAILY / game_key=nshm）。"""
        try:
            sample = results if results is not None else common._scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 周活跃奖励取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail, False

    results, _image, region = common._scan(logger, hwnd)
    if region is None:
        return fail("读周活跃奖励", "截不到窗口（OCR/截图失败）", results)
    if not y._hit(y._texts(results), WEEKLY_ACTIVITY_TEXTS):
        # 刚点完 100 进度节点可能还在过关动画：等一拍再看，读不到才如实失败
        if not common._sleep(PAGE_SETTLE_SEC, stop_check):
            return False, "用户停止", False
        results, _image, region = common._scan(logger, hwnd)
        if region is None:
            return fail("读周活跃奖励", "截不到窗口（OCR/截图失败）", results)
        if not y._hit(y._texts(results), WEEKLY_ACTIVITY_TEXTS):
            if y._hit(y._texts(results), WEEKLY_ACTIVITY_COLLAPSED_TEXTS):
                return True, "周活跃奖励为折叠态（即将领取，当前未到可领档），跳过", False
            return fail("读周活跃奖励",
                        "看板底部没读到「周活跃奖励」（可能不在青崖书看板或版式变了）",
                        results)

    claims = 0
    verified = 0
    stuck: List[float] = []
    while claims < WEEKLY_ACTIVITY_MAX_CLAIMS:
        if common._stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            if claims == 0:
                return fail("周活跃奖励", f"读取周活跃奖励超过预算（{timeout:.0f}s）", results)
            break
        points = [
            p for p in weekly_activity_claim_points(results, region)
            if all(abs(p[0] - sx) > WEEKLY_ACTIVITY_NODE_MATCH_DX for sx in stuck)
        ]
        if not points:
            break
        pt = points[0]
        logger.info("%s 领取周活跃奖励节点 @ 比例 %s", LOG_TAG,
                    (round(pt[0], 4), round(pt[1], 4)))
        if not common._click_frac(logger, rect, pt):
            return fail("周活跃奖励领取", "点可领取节点失败（前台归属闸拒绝/坐标异常）", results)
        claims += 1
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False

        # 验到账：领奖浮层（关掉后再扫下一个）或该节点「可领取」气泡消失；
        # 多等两轮防领取动画没落定被误判成未到账。
        popped = False
        settled = False
        last, last_region = results, region
        for attempt in range(WEEKLY_ACTIVITY_POLL_TRIES):
            after, _img, after_region = common._scan(logger, hwnd)
            if after_region is None:
                break
            last, last_region = after, after_region
            if common._has_reward_popup(after):
                popped = True
                break
            remain = weekly_activity_claim_points(after, after_region)
            if not any(abs(p[0] - pt[0]) <= WEEKLY_ACTIVITY_NODE_MATCH_DX for p in remain):
                settled = True
                break
            if attempt + 1 < WEEKLY_ACTIVITY_POLL_TRIES:
                if not common._sleep(WEEKLY_ACTIVITY_POLL_INTERVAL_SEC, stop_check):
                    return False, "用户停止", False
        if popped:
            y._dismiss_popups(logger, hwnd, stop_check)
            verified += 1
            results, _image, region = common._scan(logger, hwnd)
            if region is None:
                break
            continue
        if settled:
            verified += 1
            results, region = last, last_region
            continue
        # 点了没到账：这个节点不再回点（防连点），其余可领节点照试
        stuck.append(pt[0])
        logger.error("%s 周活跃奖励节点未到账 @ 比例 %s", LOG_TAG,
                     (round(pt[0], 4), round(pt[1], 4)))
        results, region = last, last_region

    if claims and not verified:
        return fail("周活跃奖励领取",
                    f"点了 {claims} 次可领取节点，既没出领奖浮层、「可领取」气泡也没消失",
                    results)
    if verified:
        detail = f"已领取周活跃奖励 {verified} 个节点（点击 {claims} 次）"
        if claims > verified:
            detail += f"，另有 {claims - verified} 次点击未到账"
        return True, detail, True
    return True, "周活跃奖励未见可领取节点（今日未到 100 或已领）", False
