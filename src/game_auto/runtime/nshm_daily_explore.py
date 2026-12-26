# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板「探域寻珍」子任务（2026-12-26 接入，两张实机帧）。

## 探域寻珍（看板右下角「周活跃奖励」与「风云狂欢礼」之间）

用户口径（2026-12-26）：「逆水寒日课页面，探域寻珍达到了8/8的节点，点一下，再点击
领取即可。」流程与判据如下（依据两张 1919×1079 实机截图过 onnxocr v6 核对）：

1. **入口 = 看板「探域寻珍」**：位于看板右下角「周活跃奖励」（x≤0.68）与
   「风云狂欢礼」（x≥0.86）之间。标签「探域寻珍」（含「探域寻珍>」「探域寻珍≥」）
   中心实测 (0.7384, 0.8309)；箱子中心在标签正下方 `EXPLORE_ENTRY_LABEL_DY`
   （0.065×窗高，实测 y≈0.895）；底部进度角标 `N/8`（如 `4/8` / `5/8` / `8/8`）
   中心实测 (0.7379~0.7566, 0.946)，conf 0.992~0.998。
2. **门控（达到 8/8 才进入）**：通过 `explore_badge` 解析 `EXPLORE_BADGE_REGION_FRAC`
   (0.68, 0.88, 0.84, 1.0) 内的 `N/M`（挡掉左侧 `600/500` 与右侧 `5/1`）。
   读不到角标或 `cur < total`（未满 8/8）时直接跳过，不白点进面板；达到 `cur >= total`
   （如 `8/8`）才点箱子进入「探域寻珍」页面。
3. **页面判据 `_is_explore_page`**：专属标记 ≥2（`起点 / 每达7000 / 每达500 /
   自动解锁 / 关隘 / 武蕴提升 / 内功提升 / 罗彩加速`）。**刻意不认「探域寻珍」与
   「风云宝箱」**——两者在青崖书看板上同时出现，单词裸判必然与看板串页；8 个
   标记均取自互不重叠的独立文本行，避免单行并词重复计数。
4. **领取与到账核验**：地图上解锁待领的关隘节点上方会挂深色「可领取」气泡
   （实测 8/8 节点中心 `(0.6991, 0.2034)`，conf 1.000；已领的 4/8 节点只剩「已领」）。
   先点「可领取」气泡本体（避开箱体上的道具小图标，以免弹出物品说明）；若无弹窗
   且气泡未消失，再补点一次气泡正下方的节点宝箱（偏移 `EXPLORE_CHEST_OFFSET_FRAC`
   `(-0.013, 0.147)`）。到账只认「出现领奖浮层（恭喜获得 / 点击空白*）」或
   「重扫页面仍在本页且该处『可领取』气泡消失」，绝不把「点下去了」当成领到。
   达到 8/8 但页面上已全部「已领」（无「可领取」）时按空态跳过，不算失败也不算收益。
5. **收尾回看板**：按 ESC（最多 `EXPLORE_EXIT_ESC_PRESSES` 次；仍停在本页时点右上
   菱形 `X` `EXPLORE_CLOSE_BTN_FRAC=(0.9530, 0.1070)`）退回青崖书看板；若意外退回
   大世界或未知态则复用 `board_mod._ensure_board` 归位，确保 `run_daily_board`
   后续读取 `after_board` 指纹与取证仍在看板帧上。

调用 `board_mod.read_board` / `_ensure_board`；OCR/点击/等待/领奖浮层走
`nshm_daily_common`。测试打桩口径：`_do_explore` / `_run_explore_flow` /
`explore_badge` / `explore_entry_point` / `explore_claim_points` / `explore_chest_point` /
`_is_explore_page` 在本模块 patch；`read_board` / `_ensure_board` 在 `nshm_daily_board`
patch。
"""

from __future__ import annotations

import re
import time
from typing import Dict, List, Optional, Sequence, Tuple

from . import nshm_daily_board as board_mod
from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG, PAGE_SETTLE_SEC


# ── 看板「探域寻珍」入口（右下角，周活跃奖励与风云狂欢礼之间）────────────────
EXPLORE_ENTRY_TEXTS = ("探域寻珍",)
# 横向 0.64~0.84 挡开左侧「周活跃奖励」(≤0.60) 与右侧「风云狂欢礼」(≥0.86)
EXPLORE_ENTRY_REGION_FRAC = (0.64, 0.76, 0.84, 0.92)
# 标签中心 (0.7384, 0.8309) → 箱子图标中心 (0.738, 0.896)，差 0.065×窗高
EXPLORE_ENTRY_LABEL_DY = 0.065
EXPLORE_ENTRY_POINT_FRAC = (0.7420, 0.8950)
# 进度角标「8/8」：x 0.68~0.84 把左侧「500」「600/500」(≤0.66) 与右侧「5/1」(≥0.86) 挡在外面
EXPLORE_BADGE_REGION_FRAC = (0.68, 0.88, 0.84, 1.0)
EXPLORE_BADGE_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")

# ── 探域寻珍页面判据与领取点位 ──────────────────────────────────────────────
# 八个标记落在页面不同独立行上，刻意排除「探域寻珍」「风云宝箱」（看板同屏出现）。
EXPLORE_PAGE_MARKERS = (
    "起点",
    "每达7000",
    "每达500",
    "自动解锁",
    "关隘",
    "武蕴提升",
    "内功提升",
    "罗彩加速",
)
EXPLORE_PAGE_MIN_MARKERS = 2
# 可领取气泡区域：涵盖右上 8/8 关隘与右下 4/8 关隘，挡掉左侧说明正文
EXPLORE_CLAIM_REGION_FRAC = (0.45, 0.10, 0.98, 0.85)
EXPLORE_CLAIMABLE_TEXTS = ("可领取", "可领")
EXPLORE_CLAIM_EXCLUDE_TEXTS = ("不可", "已领")
EXPLORE_CLAIM_MAX_LEN = 6
# 「可领取」气泡中心 (0.6991, 0.2034) → 节点宝箱底座中心 (0.686, 0.350)
EXPLORE_CHEST_OFFSET_FRAC = (-0.0130, 0.1470)
EXPLORE_NODE_MATCH_DX = 0.050
EXPLORE_NODE_MATCH_DY = 0.050
# 右上角菱形关闭按钮（实测 1919×1079 帧比例）
EXPLORE_CLOSE_BTN_FRAC = (0.9530, 0.1070)

EXPLORE_MAX_CLAIMS = 2
EXPLORE_POLL_TRIES = 3
EXPLORE_POLL_INTERVAL_SEC = 0.8
EXPLORE_EXIT_ESC_PRESSES = 2
EXPLORE_ESC_RECOVER_TRIES = 2
DEFAULT_EXPLORE_TIMEOUT_SEC = 90.0


def _is_explore_page(results: Sequence[Dict]) -> bool:
    """探域寻珍页面：专属标记 ≥2（起点/每达7000/每达500/自动解锁/关隘/武蕴提升/内功提升/罗彩加速）。

    **刻意不认「探域寻珍」与「风云宝箱」**：青崖书看板右下角与左栏就写着这两组词，
    单词裸判会把看板认成探域寻珍页。
    """
    texts = common._youli()._texts(results)
    return common._youli()._count_markers(texts, EXPLORE_PAGE_MARKERS) >= EXPLORE_PAGE_MIN_MARKERS


def explore_badge(results: Sequence[Dict], region) -> Optional[Tuple[int, int]]:
    """看板右下角「探域寻珍」下方的进度角标 `N/8` → (已解锁数, 总数)；读不到返回 None。

    `EXPLORE_BADGE_REGION_FRAC` (0.68, 0.88, 0.84, 1.0) 把左侧周活跃「600/500」
    与右侧风云狂欢礼「5/1」挡在外面，防止串读。
    """
    if not region:
        return None
    x0, y0, x1, y1 = EXPLORE_BADGE_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        match = EXPLORE_BADGE_RE.match(common._norm(str(item.get("text") or "")))
        if not match:
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        try:
            return int(match.group(1)), int(match.group(2))
        except (TypeError, ValueError):
            continue
    return None


def explore_entry_point(results: Sequence[Dict], region) -> Tuple[float, float]:
    """看板「探域寻珍」入口箱子的点击点（窗口比例）。

    优先定位「探域寻珍」标签中心再下移 `EXPLORE_ENTRY_LABEL_DY` 落到箱子图标上；
    OCR 漏读标签时退回实测比例 `EXPLORE_ENTRY_POINT_FRAC`。
    """
    if not region:
        return EXPLORE_ENTRY_POINT_FRAC
    x0, y0, x1, y1 = EXPLORE_ENTRY_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not any(common._norm(w) in text for w in EXPLORE_ENTRY_TEXTS):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        return (cx, min(0.995, cy + EXPLORE_ENTRY_LABEL_DY))
    return EXPLORE_ENTRY_POINT_FRAC


def explore_claim_points(results: Sequence[Dict], region) -> List[Tuple[float, float]]:
    """探域寻珍页面上所有「可领取」气泡中心（窗口比例，从左到右）。

    只认长度 ≤6、含「可领取/可领」且不含「不可/已领」的短标签，限定在右侧关隘区
    `EXPLORE_CLAIM_REGION_FRAC`，避免左侧规则正文误命中。
    """
    if not region:
        return []
    x0, y0, x1, y1 = EXPLORE_CLAIM_REGION_FRAC
    points: List[Tuple[float, float]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not text or len(text) > EXPLORE_CLAIM_MAX_LEN:
            continue
        if any(common._norm(bad) in text for bad in EXPLORE_CLAIM_EXCLUDE_TEXTS):
            continue
        if not any(common._norm(w) in text for w in EXPLORE_CLAIMABLE_TEXTS):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        points.append((cx, cy))
    points.sort(key=lambda pt: pt[0])
    return points


def explore_chest_point(bubble_pt: Tuple[float, float]) -> Tuple[float, float]:
    """根据「可领取」气泡中心推算下方节点宝箱底座的点击比例坐标（钳位到窗口内）。"""
    dx, dy = EXPLORE_CHEST_OFFSET_FRAC
    return (
        max(0.005, min(0.995, float(bubble_pt[0]) + dx)),
        max(0.005, min(0.995, float(bubble_pt[1]) + dy)),
    )


def _escape_recover(logger, hwnd, stop_check) -> List[Dict]:
    """进页面卡在未知态时 ESC 兜底，停在可识别页（探域寻珍/青崖书/主世界）即止。"""
    y = common._youli()
    results = common._scan(logger, hwnd)[0]

    def known(items) -> bool:
        return (_is_explore_page(items)
                or y._is_qingyashu_page(items)
                or y._is_main_world(items))

    for _ in range(EXPLORE_ESC_RECOVER_TRIES):
        if common._stopped(stop_check) or known(results):
            break
        common._press_escape(logger)
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            break
        results = common._scan(logger, hwnd)[0]
    return results


def _return_to_board(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """从探域寻珍页面退回青崖书看板（ESC 优先，必要时点右上角 X 或 F1 重开）。"""
    y = common._youli()
    results = common._scan(logger, hwnd)[0]
    if y._is_qingyashu_page(results):
        return True, "已在青崖书看板"

    for _ in range(EXPLORE_EXIT_ESC_PRESSES):
        if common._stopped(stop_check):
            return False, "用户停止"
        if not _is_explore_page(results):
            break
        common._press_escape(logger)
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止"
        results = common._scan(logger, hwnd)[0]
        if y._is_qingyashu_page(results):
            return True, "ESC 返回青崖书看板"

    if _is_explore_page(results):
        logger.info("%s ESC 未退出探域寻珍，改点右上角关闭按钮 @ %s",
                    LOG_TAG, EXPLORE_CLOSE_BTN_FRAC)
        if common._click_frac(logger, rect, EXPLORE_CLOSE_BTN_FRAC):
            if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止"
            results = common._scan(logger, hwnd)[0]
            if y._is_qingyashu_page(results):
                return True, "点关闭按钮返回青崖书看板"
        if _is_explore_page(results):
            return False, "退出探域寻珍失败：仍停留在探域寻珍页面"

    if y._is_qingyashu_page(results):
        return True, "已返回青崖书看板"
    ok, back_detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
    if not ok:
        return False, f"探域寻珍后回不到青崖书：{back_detail}"
    return True, back_detail


def _click_and_poll(
    logger, hwnd, rect, target_pt: Tuple[float, float], bubble_pt: Tuple[float, float],
    stop_check, desc: str,
) -> Tuple[str, Sequence[Dict], object]:
    """点击目标并轮询领奖浮层或「可领取」气泡消失。

    返回 (状态, 最新帧 OCR, 最新区域)：
    状态为 `"popped"` / `"settled"` / `"unchanged"` / `"click_failed"` / `"stopped"`。
    """
    y = common._youli()
    logger.info("%s 点探域寻珍「%s」@ 比例 %s", LOG_TAG, desc,
                (round(target_pt[0], 4), round(target_pt[1], 4)))
    if not common._click_frac(logger, rect, target_pt):
        return "click_failed", [], None
    if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
        return "stopped", [], None

    last: Sequence[Dict] = []
    last_region = None
    for attempt in range(EXPLORE_POLL_TRIES):
        after, _img, after_region = common._scan(logger, hwnd)
        if after_region is None:
            break
        last, last_region = after, after_region
        if common._has_reward_popup(after):
            y._dismiss_popups(logger, hwnd, stop_check)
            fresh, _img2, fresh_region = common._scan(logger, hwnd)
            return "popped", fresh, fresh_region
        remain = explore_claim_points(after, after_region)
        gone = not any(
            abs(p[0] - bubble_pt[0]) <= EXPLORE_NODE_MATCH_DX
            and abs(p[1] - bubble_pt[1]) <= EXPLORE_NODE_MATCH_DY
            for p in remain
        )
        if gone and _is_explore_page(after):
            return "settled", after, after_region
        if attempt + 1 < EXPLORE_POLL_TRIES and not common._sleep(EXPLORE_POLL_INTERVAL_SEC, stop_check):
            return "stopped", after, after_region
    return "unchanged", last, last_region


def _do_explore(
    logger, hwnd, step, rect, stop_check, deadline: Optional[float] = None,
) -> Tuple[bool, str, bool]:
    """青崖书看板「探域寻珍」：进度达 8/8 时进入领奖并返回看板。

    返回 (是否成功, 说明, 是否真拿到收益)。未达 8/8 或已领完返回 `(True, ..., False)`，
    不伪造当日收益；子流程异常由外层捕获转成失败并取证，不阻断看板主流程收尾。
    """
    try:
        return _run_explore_flow(logger, hwnd, step, rect, stop_check, deadline)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块日课崩掉
        detail = f"探域寻珍子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            common._youli()._record_failure(
                logger, hwnd, "探域寻珍子流程异常", detail, common._scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 探域寻珍异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail, False


def _run_explore_flow(logger, hwnd, step, rect, stop_check, deadline=None):  # noqa: C901
    y = common._youli()
    cfg = step.get("explore")
    cfg = dict(cfg) if isinstance(cfg, dict) else {}
    if cfg.get("enabled") is False:
        return True, "探域寻珍在步骤参数里关了（跳过）", False
    if common._stopped(stop_check):
        return False, "用户停止", False
    try:
        timeout = float(cfg.get("timeout_sec") or step.get("explore_timeout_sec")
                        or DEFAULT_EXPLORE_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_EXPLORE_TIMEOUT_SEC
    if deadline:
        timeout = min(timeout, max(20.0, deadline - time.time()))
    deadline = time.time() + max(20.0, timeout)

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str, bool]:
        """失败即取证（走统一取证链，flow_key=NSHM_DAILY / game_key=nshm）。"""
        try:
            sample = results if results is not None else common._scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 探域寻珍取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail, False

    # 1) 读看板进度角标：达到 8/8 才点进去；未达 8/8 或读不到进度直接跳过。
    board = board_mod.read_board(logger, hwnd)
    if common._stopped(stop_check):
        return False, "用户停止", False
    if board is None:
        return fail("读青崖书看板", "读不到青崖书看板（OCR/截图失败）")
    if not board["is_board"]:
        return fail("读青崖书看板", "当前不在青崖书看板，找不到探域寻珍入口",
                    board["results"])

    badge = explore_badge(board["results"], board["region"])
    if badge is None:
        return True, "看板未读到探域寻珍进度（如未开放或角标未识别），跳过", False
    cur, total = badge
    logger.info("%s 看板「探域寻珍」进度：%d/%d", LOG_TAG, cur, total)
    if total <= 0 or cur < total:
        return True, f"探域寻珍进度 {cur}/{total}，未达 {total}/{total}，跳过", False

    # 2) 已达到 8/8：点入口进入探域寻珍页面。
    entry = explore_entry_point(board["results"], board["region"])
    logger.info("%s 探域寻珍已达 %d/%d，点击入口 @ 比例 %s", LOG_TAG, cur, total,
                (round(entry[0], 4), round(entry[1], 4)))
    if not common._click_frac(logger, rect, entry):
        return fail("进探域寻珍", "点探域寻珍入口失败（前台归属闸拒绝/坐标异常）",
                    board["results"])
    if not common._sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止", False

    ok, results = y._wait_page(
        logger, hwnd, _is_explore_page, stop_check,
        min(15.0, max(5.0, deadline - time.time())), what="探域寻珍",
    )
    if not ok:
        results = _escape_recover(logger, hwnd, stop_check)
        if not _is_explore_page(results):
            fail_res = fail("进探域寻珍",
                            "点探域寻珍后没认出探域寻珍页面"
                            "（起点/每达7000/每达500/自动解锁/关隘）", results)
            _return_to_board(logger, hwnd, step, rect, stop_check)
            return fail_res

    results, _image, region = common._scan(logger, hwnd)
    if region is None or not _is_explore_page(results):
        fail_res = fail("读探域寻珍页面", "探域寻珍页面读不到（OCR/截图失败）", results)
        _return_to_board(logger, hwnd, step, rect, stop_check)
        return fail_res

    # 3) 认「可领取」气泡并点击领取：优先点气泡本体，未变化再点下方宝箱底座一次。
    claims = 0
    verified = 0
    stuck: List[Tuple[float, float]] = []
    attempts = 0
    while attempts < EXPLORE_MAX_CLAIMS:
        if common._stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            break
        if region is None:
            break
        points = [
            pt for pt in explore_claim_points(results, region)
            if all(
                abs(pt[0] - sx) > EXPLORE_NODE_MATCH_DX
                or abs(pt[1] - sy) > EXPLORE_NODE_MATCH_DY
                for sx, sy in stuck
            )
        ]
        if not points:
            break
        attempts += 1
        bubble_pt = points[0]
        claims += 1
        status, next_res, next_reg = _click_and_poll(
            logger, hwnd, rect, bubble_pt, bubble_pt, stop_check, "可领取",
        )
        if status == "stopped":
            return False, "用户停止", False
        if status == "click_failed":
            fail_res = fail("探域寻珍领取", "点「可领取」失败（前台归属闸拒绝/坐标异常）",
                            results)
            _return_to_board(logger, hwnd, step, rect, stop_check)
            return fail_res
        if status in ("popped", "settled"):
            verified += 1
            results, region = next_res, next_reg
            continue

        # 气泡本身可能只是浮层提示：再点一次下方宝箱底座（同一节点只兜底一次）
        if common._stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            results, region = next_res or results, next_reg or region
            break
        chest_pt = explore_chest_point(bubble_pt)
        claims += 1
        status2, next_res2, next_reg2 = _click_and_poll(
            logger, hwnd, rect, chest_pt, bubble_pt, stop_check, "节点宝箱",
        )
        if status2 == "stopped":
            return False, "用户停止", False
        if status2 == "click_failed":
            fail_res = fail("探域寻珍领取", "点节点宝箱失败（前台归属闸拒绝/坐标异常）",
                            next_res or results)
            _return_to_board(logger, hwnd, step, rect, stop_check)
            return fail_res
        if status2 in ("popped", "settled"):
            verified += 1
            results, region = next_res2, next_reg2
            continue

        stuck.append(bubble_pt)
        logger.error("%s 探域寻珍节点未到账 @ 比例 %s", LOG_TAG,
                     (round(bubble_pt[0], 4), round(bubble_pt[1], 4)))
        results, region = next_res2 or next_res or results, next_reg2 or next_reg or region

    if claims and not verified:
        fail_res = fail("探域寻珍领取",
                        f"点了 {claims} 次探域寻珍领取，既没出领奖浮层、「可领取」气泡也没消失",
                        results)
        _return_to_board(logger, hwnd, step, rect, stop_check)
        return fail_res

    # 4) 退出探域寻珍回到青崖书看板，供 run_daily_board 收尾复核。
    back_ok, back_detail = _return_to_board(logger, hwnd, step, rect, stop_check)
    if not back_ok:
        return fail("探域寻珍收尾", back_detail)

    if verified:
        detail = f"已领取探域寻珍 {cur}/{total} 奖励（到账 {verified} 个，点击 {claims} 次）"
        return True, detail, True
    return True, f"探域寻珍 {cur}/{total} 已领完（未见可领取）", False
