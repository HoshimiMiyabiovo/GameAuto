# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板「朋友圈」子任务（2026-12-16 接入，OCR 认页 + 认计数点）。

用户口径（2026-12-16）：「朋友圈任务进去随便哪个朋友圈点个赞即可（全服的点过了
就切到本服点）。」链路：点看板「朋友圈」卡 → 朋友圈页（判据 ≥2 专属词）→
全服页逐条点赞；一次子任务至少点到 `LIKE_MIN_CLICKS` 次，不够就切本服页再点 →
ESC 回看板。

- **朋友圈**：页签「猜你喜欢 / 全服 / 本服 / 同城」+ 排序「按热度」是页面专属词
  （`_is_moments_page` 要 ≥2 个）。点赞点在帖子底部动作条，三个计数里**最左那个
  是点赞数**，拇指图标就在它左边约 0.011×窗宽处；点赞成不成以「图标区域由暗变亮」
  判定（实测未点赞是半透明灰、点赞后变亮白，两张帧对比明显）。

2026-12-19 口径（「点赞点了再取消也可以算完成，所以保险起见可以多点几次」）：
动作条里认到的帖子逐条各点一次（已赞的点了就是取消，同样算互动），点击被前台
归属闸接收**且点完仍在朋友圈页**才记一次互动（2026-12-31 #1132：全服第 2 个锚点
点下去整页换成了别的界面——是点开了帖子不是点赞，ESC 退回不计点赞）；亮度前后值
只写说明留证据、不再当阈值；最终算不算数由青崖书那张卡验收（看板 `_verify`/
收口看未领卡），不是由点击次数说话。

调用 `board_mod.read_board` 找卡；OCR/点击/等待走 `nshm_daily_common`。
测试打桩口径：本模块的 `like_anchors` / `_do_moments` 在本模块 patch；
`read_board` 在 `nshm_daily_board` patch。
"""

from __future__ import annotations

import re
import time
from typing import Dict, List, Sequence, Tuple

from . import nshm_daily_board as board_mod
from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG, PAGE_SETTLE_SEC


# 朋友圈页专属词：四页签 + 排序方式（青崖书/游历页/小镇页都没有这些词）
MOMENTS_PAGE_MARKERS = ("猜你喜欢", "全服", "本服", "同城", "按热度")
MOMENTS_PAGE_MIN_MARKERS = 2
MOMENTS_TAB_TEXTS = ("全服", "本服")
# 点赞：动作条区域 + 拇指图标相对点赞计数左边缘的横向偏移 + 点亮后的亮度增量。
# 2026-12-15 实机手控（1920×1080、全服页首帖）：动作条（拇指/评论/转发/礼物）在
# y≈571（0.529 窗高）、点赞数「109.7万」左缘 x=438——旧区域 y 从 0.60 起把整条动作条
# 挡在外面，like_anchors 直接空手（报「没找到点赞计数」）。放宽到 0.45 才盖住它。
MOMENTS_LIKE_REGION_FRAC = (0.10, 0.45, 0.62, 0.99)
LIKE_ICON_DX_FRAC = -0.011
LIKE_ICON_HALF_FRAC = (0.012, 0.014)
LIKE_BRIGHT_DELTA = 10.0
# 2026-12-19 用户口径：「点赞点了再取消也可以算完成，所以保险起见可以多点几次」。
# 因此**不再拿亮度变化当成功阈值**：12-19 实跑 81→158、12-18 101→126 都过了 +10，
# 却都低于同一模块 `CLAIMABLE_MIN_BRIGHT`(175) 这个「已赞」门槛——两次「已点赞」都不可信，
# 青崖书那张「朋友圈」卡也就一直没变可领。现在的口径：
# ①动作条里认到的帖子**逐条各点一次**（点=互动；已赞的点了就是取消，同样算互动），
#   所以「已亮就跳过」的规则一并去掉；
# ②点击被前台归属闸接收即记一次互动，亮度前后值只写进说明留证据，不当判据；
# ③一次子任务至少点到 `LIKE_MIN_CLICKS` 次，不够就切下一页签继续点；
# ④最终算不算数由青崖书那张卡验收（`_verify_card_done`），不是由点击次数说话。
LIKE_MAX_ANCHORS = 6
LIKE_MIN_CLICKS = 2
# 计数文案：计数 token（纯数字，可带千分位/万/千/亿后缀或 + 号）可**连写多个**——
# 12-15 实机 OCR 把同一行动作条的「109.7万」和评论数「5.3万」并成一个框
# 「109.7万5.3万」（conf 0.918，框左缘仍是点赞数左缘，按左缘算的图标位照样准）。
# 「10分钟前」这类时间文案含中文单位，整串匹配仍挡住。
COUNT_TEXT_RE = re.compile(r"^(?:\d+(?:[.,]\d+)?[万千亿]?\+?)+$")
# 合并计数框的最大字符数（单计数实测 ≤6，「109.7万5.3万」11 字符）
COUNT_TEXT_MAX_LEN = 16
# 同一动作条（行）的纵向容差（窗高比例）：一行里只有最左那个计数是点赞数，
# 右侧评论/转发/礼物的计数不能当成第二条帖子的点赞锚点。
LIKE_ROW_TOL_FRAC = 0.025


# 子任务预算：游历沿用 nshm_youli.CHAIN_TIMEOUT_SEC，朋友圈给这么多
DEFAULT_MOMENTS_TIMEOUT_SEC = 120.0


def like_point(count_box: Sequence[float]) -> Tuple[float, float]:
    """点赞点击点：点赞计数框左边缘往左 `LIKE_ICON_DX_FRAC`，纵向同计数中心。"""
    x_left = float(count_box[0])
    y_mid = (float(count_box[1]) + float(count_box[3])) / 2.0
    return (x_left + LIKE_ICON_DX_FRAC, y_mid)


def like_sample_box(point: Tuple[float, float]) -> Tuple[float, float, float, float]:
    hx, hy = LIKE_ICON_HALF_FRAC
    return (point[0] - hx, point[1] - hy, point[0] + hx, point[1] + hy)


def _is_moments_page(results: Sequence[Dict]) -> bool:
    """朋友圈页：专属标记 ≥2（猜你喜欢/全服/本服/同城/按热度）。

    这五个词是朋友圈独有的（青崖书推荐区只有卡名、游历/小镇页只有收益与总览），
    因此 ≥2 就足以与看板互斥；刻意不认「朋友圈」三个字——那张卡就长在青崖书上，
    单词裸判会把看板当成朋友圈页。
    """
    texts = common._youli()._texts(results)
    return common._youli()._count_markers(texts, MOMENTS_PAGE_MARKERS) >= MOMENTS_PAGE_MIN_MARKERS


def like_anchors(results: Sequence[Dict], region, limit: int = LIKE_MAX_ANCHORS):
    """帖子动作条里的「点赞计数」比例框，按行从上到下、每行取最左那个，最多 `limit` 行。

    三格计数依次是 点赞 / 评论 / 转发，**一行里最左那个才是点赞数**，拇指图标在它
    左边 `LIKE_ICON_DX_FRAC` 处。两条实机约束（2026-12-15 手控）：
    ① OCR 会把「109.7万5.3万」这种相邻计数并成一个框——文本按「计数 token 连写」认，
       框左缘仍是点赞数左缘，直接用；
    ② 同一行里右侧的评论/转发/礼物计数不是别的帖子——按纵向行（`LIKE_ROW_TOL_FRAC`）
       分组，每行只留最左一个，避免把「转发计数」的图标位当点赞点乱点。
    """
    x0, y0, x1, y1 = MOMENTS_LIKE_REGION_FRAC
    found: List[Tuple[float, float, Tuple[float, float, float, float]]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not text or len(text) > COUNT_TEXT_MAX_LEN or not COUNT_TEXT_RE.match(text):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        found.append((cy, cx, fb))
    found.sort(key=lambda row: (row[0], row[1]))
    rows: List[List[Tuple[float, float, Tuple[float, float, float, float]]]] = []
    for entry in found:
        if rows and abs(entry[0] - rows[-1][0][0]) <= LIKE_ROW_TOL_FRAC:
            rows[-1].append(entry)
        else:
            rows.append([entry])
    anchors = [min(row, key=lambda e: e[1])[2] for row in rows]
    return anchors[:max(1, int(limit))]


def _click_like_posts(logger, hwnd, rect, stop_check) -> Tuple[int, List[str]]:
    """当前页签动作条里认到的帖子**逐条各点一次**赞，返回 (点击被接收的次数, 逐条说明)。

    成功判据只有一条：点击被前台归属闸接收（`_click_frac` 返回 True）**且点完还在
    朋友圈页**（`_is_moments_page` 复核）。亮度前后值只写进说明留证据，**不再当阈值**——
    2026-12-19 用户口径「点赞点了再取消也可以算完成，多点几次更保险」，所以「已亮=已赞=
    跳过」的旧规则一并去掉：点了等于取消赞，照样是一次互动。旧口径（+10 亮度即成功）在
    12-19（81→158）和 12-18（101→126）都判过「已点赞」，可青崖书那张卡始终没变可领——
    亮度证明不了游戏记没记账，真凭据是 `_verify_card_done`。

    2026-12-31 #1132 起每次点完复核页归属：全服第 2 个锚点点下去整页换成了另一个界面
    （OCR 文本 60+ → 20 条）——是点开了帖子/浮层不是点赞；旧代码照样记「已点击」、按
    2 次收工，青崖书「朋友圈」卡一直没变可领（日课点停在 80）。不在朋友圈页就 ESC
    退回、**这一下不计点赞**，接着试下一个锚点（或在 `_do_moments` 里按不足 2 次切
    本服页签）；点完读不到画面也如实收口，不瞎计。
    """
    results, image, region = common._scan(logger, hwnd)
    if region is None:
        return 0, ["点赞前截不到窗口"]
    boxes = like_anchors(results, region)
    if not boxes:
        return 0, ["动作条里没找到点赞计数（页面可能未加载完）"]
    clicks = 0
    details: List[str] = []
    for idx, box in enumerate(boxes, 1):
        if common._stopped(stop_check):
            details.append("用户停止")
            break
        pt = like_point(box)
        before = common._mean_brightness(image, like_sample_box(pt), region)
        if not common._click_frac(logger, rect, pt):
            details.append(f"第{idx}条点击失败（前台归属闸拒绝/坐标异常）")
            continue
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            details.append("用户停止")
            break
        results2, image2, region2 = common._scan(logger, hwnd)
        if not results2:
            details.append(f"第{idx}条点击后读不到画面（无法复核是否点赞）")
            break
        if not _is_moments_page(results2):
            # 点开的是帖子/浮层，不是点赞（#1132）：ESC 退回，这一下不计点赞。
            logger.info("%s 第%d条点完不在朋友圈页（点开了别的页面），ESC 退回、不计点赞",
                        LOG_TAG, idx)
            details.append(f"第{idx}条点开了别的页面（非点赞）→ ESC 退回")
            common._press_escape(logger)
            if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                details.append("用户停止")
                break
            results, image, region = common._scan(logger, hwnd)
            if not _is_moments_page(results or []):
                details.append("ESC 后回不到朋友圈页")
                break
            continue
        clicks += 1
        after = common._mean_brightness(image2, like_sample_box(pt), region2)
        if before is not None and after is not None:
            tag = "变亮" if after - before >= LIKE_BRIGHT_DELTA else "未见变化"
            details.append(f"第{idx}条已点击 {before:.0f}→{after:.0f}（{tag}）")
        else:
            details.append(f"第{idx}条已点击（取不到亮度）")
    return clicks, details


def _do_moments(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """朋友圈子任务：点卡进朋友圈 → 全服点赞，点不动就切本服再点 → ESC 回看板。

    用户口径：「进去随机哪个朋友圈点个赞即可，全服的点过了就切到本服点。」
    所以只按「一条帖子的动作条」做，不做滚动翻页——一次点赞就够拿收益。
    """
    y = common._youli()
    try:
        timeout = float(step.get("moments_timeout_sec") or DEFAULT_MOMENTS_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_MOMENTS_TIMEOUT_SEC
    deadline = time.time() + max(20.0, timeout)
    card = None
    board = board_mod.read_board(logger, hwnd)
    if board is not None:
        for c in board["cards"]:
            if any(common._norm(w) in str(c.get("title") or "") for w in board_mod.MOMENTS_CARD_TEXTS):
                card = c
                break
    if card is None:
        return False, "看板上没找到「朋友圈」卡"
    x0, y0, x1, y1 = card["box"]
    pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    logger.info("%s 点「朋友圈」卡进朋友圈页 @ 比例 %s", LOG_TAG, (round(pt[0], 4), round(pt[1], 4)))
    if not common._click_frac(logger, rect, pt):
        return False, "点「朋友圈」卡失败"
    if not common._sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"

    ok, results = y._wait_page(logger, hwnd, _is_moments_page, stop_check,
                               max(5.0, deadline - time.time()))
    if not ok:
        return False, "点「朋友圈」卡后没认出朋友圈页（猜你喜欢/全服/本服/同城）"

    detail = ""
    seen: List[str] = []
    total_clicks = 0
    for tab in MOMENTS_TAB_TEXTS:
        if common._stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            seen.append(f"{tab}页超预算未点")
            break
        item = y._find_point(results, (tab,), rect)
        if item is not None:
            logger.info("%s 切页签「%s」@ %s", LOG_TAG, tab, item.get("center"))
            y._click_screen(logger, item["center"])
            if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止"
            results = common._scan(logger, hwnd)[0] or results
        clicks, tab_details = _click_like_posts(logger, hwnd, rect, stop_check)
        total_clicks += clicks
        if clicks:
            seen.append(f"{tab}页点赞 {clicks} 次（{'，'.join(tab_details)}）")
        else:
            seen.append(f"{tab}页没点上（{'，'.join(tab_details)}）")
        logger.info("%s %s页点赞 %d 次：%s", LOG_TAG, tab, clicks, "，".join(tab_details))
        if total_clicks >= LIKE_MIN_CLICKS:
            break
    # 无论点成几次都 ESC 回看板：报错文案要落到青崖书那张卡上，不留在朋友圈页
    common._press_escape(logger)
    common._sleep(ACTION_COOLDOWN_SEC, stop_check)
    detail = "；".join(seen) or "两个页签都没点上"
    if total_clicks >= LIKE_MIN_CLICKS:
        return True, f"点赞点击 {total_clicks} 次（{detail}）"
    return False, f"点赞只点成 {total_clicks}/{LIKE_MIN_CLICKS} 次（{detail}）"
