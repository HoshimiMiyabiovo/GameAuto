# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板「好感度（侠缘）」子任务（2026-12-17 接入）。

## 好感度子任务（2026-12-17 接入，五张 1920×1080 手采帧）

用户口径（2026-12-17）：「好感度子任务，点进来再点阿初，相会，赠礼，礼物随便选一个，
赠送。两次 esc 返回主世界，子任务完毕。」链路与判据：

1. 点青崖书推荐区的**「好感度」卡**（副标题「赠送礼物或完成心愿日常或与江湖友人互动」）
   → **侠缘页**：左侧竖排页签（侠缘 / 侠友 / 江湖友人 / 门客 / 萍踪 / 异世友人）
   + 底部一排联系人头像（方承意 / 叶问舟 / 叶雪青 / 无情 / 阿初 / 燕无归…，未解锁的
   只有剪影）+ 右侧圆形「相会」。判据 `_is_xiaoyuan_page`：专属标记 ≥2（江湖友人 /
   异世友人 / 萍踪 / 门客 / 相会）；**刻意不认「好感度」**——那是青崖书上的卡名。
2. 点底部联系人**「阿初」**（`FAVOR_CONTACT`，可用步骤参数 `favor_contact` 换人），
   再点右侧**「相会」**→ **阿初页**：左侧「手记」+ 右侧竖排动作列（赠礼 / 闲谈 /
   同游 / 寻访 / 邀访）+ 顶部好感度等级（君子之交·一 + 数值）。
   判据 `_is_favor_page`：右侧列与「手记」≥2，且先排除赠礼面板。
3. 点**「赠礼」**→ **赠礼面板**：左上「喜好笔记」、右上「品质」下拉、中间 4 列 × 3 行
   礼物格（带爱心的才是涨好感的礼物）、下半部礼物名条 + 数量滑条（未选时 0、
   选中后自动 1）+「赠送」按钮 + 底部「赠礼次数 N/M」。
   判据 `_is_gift_page`：专属标记 ≥2（喜好笔记 / 长按查看物品描述 / 赠礼次数 / 品质）。
4. **随便选一件礼物**：礼物格里的图标没有文字名，所以不按 OCR 认格，而是按实测比例位
   `GIFT_SLOT_POINTS_FRAC`（第一行四格，等于「随便选一个」）逐个点，**命中判据是下半部
   礼物名条出现了新文字**（实帧：选中「布老虎」后该条才出现名字）。四个候选位都读不到
   名字 → 如实失败（面板可能没货或版式改了），不空点。
5. 点**「赠送」**（OCR 认词，认不到才用实测比例兜底）；成功判据是**「赠礼次数 N/M」的
   N 减一**（实帧 50/50 → 49/50，同时好感度 2751 → 2755、礼物数量 3 → 2）。读不到次数
   就不写成功——与看板「不把空跑写成成功」同一口径。
6. **ESC 两次**回大世界（实机录像：第一次关赠礼面板、第二次退出侠缘页），
   回到主世界后由看板继续（`_ensure_board` 会按 F1 重开青崖书）。

调用 `board_mod.read_board` 找卡；OCR/点击/等待走 `nshm_daily_common`。
测试打桩口径：`_do_favor` / `_run_favor_flow` / `_pick_gift` / `_is_*_page` /
`gift_count` / `gift_name_texts` 都在本模块 patch；`read_board` 在
`nshm_daily_board` patch。
"""

from __future__ import annotations

import re
import time
from typing import Dict, List, Optional, Sequence, Tuple

from . import nshm_daily_board as board_mod
from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG, PAGE_SETTLE_SEC


# ── 好感度（侠缘）子任务 ────────────────────────────────────────────────────
# 联系人：实帧底部一排是「方承意 / 叶问舟 / 叶雪青 / 无情 / 阿初 / 燕无归(未解锁)」，
# 用户口径固定点阿初；要换人就在步骤里写 `favor_contact`。
DEFAULT_FAVOR_CONTACT = "阿初"
# 侠缘（联系人）页专属标记：左侧竖排页签 + 右侧「相会」。**不收「好感度」**——
# 那是青崖书推荐卡上的卡名，单词裸判会把看板当侠缘页。
XIAOYUAN_PAGE_MARKERS = ("江湖友人", "异世友人", "萍踪", "门客", "相会")
XIAOYUAN_PAGE_MIN_MARKERS = 2
MEET_TEXTS = ("相会",)
# 阿初页专属标记：右侧竖排动作列（赠礼/闲谈/同游/寻访/邀访）+ 左侧「手记」。
FAVOR_PAGE_MARKERS = ("闲谈", "同游", "寻访", "邀访", "手记", "知交树")
FAVOR_PAGE_MIN_MARKERS = 2
FAVOR_GIFT_TEXTS = ("赠礼",)
# 赠礼面板底部的「赠送」按钮（与阿初页右侧的「赠礼」是两个不同按钮，别混）
GIFT_ACTION_TEXTS = ("赠送",)
# 赠礼面板专属标记（实帧：左上「喜好笔记」、右上「品质」、「长按查看物品描述」、
# 底部「赠礼次数 50/50」）。
GIFT_PAGE_MARKERS = ("喜好笔记", "长按查看物品描述", "赠礼次数", "品质")
GIFT_PAGE_MIN_MARKERS = 2
# 底部联系人行 / 右侧相会按钮 / 右侧动作列 / 赠送按钮的区域限定（窗口比例）
XIAOYUAN_CONTACT_REGION_FRAC = (0.05, 0.90, 1.0, 1.0)
XIAOYUAN_MEET_REGION_FRAC = (0.55, 0.30, 1.0, 0.90)
FAVOR_GIFT_BTN_REGION_FRAC = (0.85, 0.03, 1.0, 0.95)
GIFT_ACTION_REGION_FRAC = (0.55, 0.70, 1.0, 0.90)
# 赠礼二次确认（实帧里没有，留兜底：真弹了「确定/确认」就点它）
GIFT_CONFIRM_TEXTS = ("确定", "确认")
GIFT_CONFIRM_REGION_FRAC = (0.45, 0.40, 1.0, 0.95)
# 礼物格候选点：实帧 4 列 × 3 行，第一行四格（「随便选一个」→ 从左到右试）。
# 实测 1920×1080：列中心 x≈0.6450/0.7075/0.7700/0.8325，行中心 y≈0.3510。
GIFT_SLOT_POINTS_FRAC = (
    (0.6450, 0.3510), (0.7075, 0.3510), (0.7700, 0.3510), (0.8325, 0.3510),
    (0.6450, 0.4440), (0.7075, 0.4440),
)
# 礼物名条：选中礼物后「布老虎」出现在这一带（未选中时是空的）——选中的判据。
GIFT_NAME_BAND_FRAC = (0.55, 0.60, 0.95, 0.68)
# 赠送按钮实测中心（OCR 认不到「赠送」时才用）
GIFT_ACTION_POINT_FRAC = (0.7250, 0.7900)
# 赠礼次数：「赠礼次数 50/50」→ (已用, 上限)。成功后已用数减一，是唯一硬判据。
GIFT_COUNT_RE = re.compile(r"赠礼次数(\d+)/(\d+)")
# 收尾 ESC 次数：用户口径「两次 esc 返回主世界」（实机：一次关面板、一次退侠缘页）
FAVOR_EXIT_ESC_PRESSES = 2
DEFAULT_FAVOR_TIMEOUT_SEC = 150.0


def _is_xiaoyuan_page(results: Sequence[Dict]) -> bool:
    """侠缘（好感度联系人）页：专属标记 ≥2（江湖友人/异世友人/萍踪/门客/相会）。

    刻意不认「好感度」三个字——那是青崖书推荐卡上的卡名，单词裸判会把看板认成侠缘页；
    这五个词只在侠缘页出现（青崖书/游历页/小镇页/朋友圈页都没有）。
    """
    texts = common._youli()._texts(results)
    return common._youli()._count_markers(texts, XIAOYUAN_PAGE_MARKERS) >= XIAOYUAN_PAGE_MIN_MARKERS


def _is_gift_page(results: Sequence[Dict]) -> bool:
    """赠礼面板：专属标记 ≥2（喜好笔记/长按查看物品描述/赠礼次数/品质）。"""
    texts = common._youli()._texts(results)
    return common._youli()._count_markers(texts, GIFT_PAGE_MARKERS) >= GIFT_PAGE_MIN_MARKERS


def _is_favor_page(results: Sequence[Dict]) -> bool:
    """相会后的「阿初」页：右侧动作列（闲谈/同游/寻访/邀访）+「手记」≥2。

    赠礼面板上右侧那一列文字**仍然可见**，所以必须先排除赠礼面板，否则两个页面
    会同时判 True——和 `_is_youli_page` 排除青崖书是同一个道理。
    """
    if _is_gift_page(results):
        return False
    texts = common._youli()._texts(results)
    return common._youli()._count_markers(texts, FAVOR_PAGE_MARKERS) >= FAVOR_PAGE_MIN_MARKERS


def gift_count(results: Sequence[Dict]) -> Optional[Tuple[int, int]]:
    """从「赠礼次数 N/M」读出 (已用, 上限)；读不到返回 None。

    这是赠礼成功的**硬判据**：实帧赠送前后 50/50 → 49/50。读不到就不写成功。
    """
    for text in common._youli()._texts(results):
        match = GIFT_COUNT_RE.search(text)
        if not match:
            continue
        try:
            return int(match.group(1)), int(match.group(2))
        except (TypeError, ValueError):
            continue
    return None


def gift_name_texts(results: Sequence[Dict], region) -> List[str]:
    """礼物名条（面板下半部「布老虎」那一行）里读到的文字，按出现顺序。

    未选中礼物时这一带是空的，选中后才出现名字——「选中了没」就靠它判，
    不靠「点了就是选中」。
    """
    x0, y0, x1, y1 = GIFT_NAME_BAND_FRAC
    out: List[str] = []
    for item in results or []:
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        text = common._norm(str(item.get("text") or ""))
        if text:
            out.append(text)
    return out


def _pick_gift(logger, hwnd, rect, region, before_names: Sequence[str],
               stop_check, deadline) -> Tuple[bool, str, List[Dict], object]:
    """在赠礼面板里「随便选一件礼物」：候选位逐个点，看到礼物名出现才算选中。"""
    y = common._youli()
    seen = {str(n) for n in before_names}
    results: List[Dict] = []
    for idx, frac in enumerate(GIFT_SLOT_POINTS_FRAC):
        if common._stopped(stop_check):
            return False, "用户停止", results, region
        if time.time() > deadline:
            return False, "选礼物超过子任务预算", results, region
        logger.info("%s 选礼物候选%d @ 比例 %s", LOG_TAG, idx + 1,
                    (round(frac[0], 4), round(frac[1], 4)))
        if not common._click_frac(logger, rect, frac):
            return False, "选礼物点击失败（前台归属闸拒绝/坐标异常）", results, region
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results, region
        results, _image, region = common._scan(logger, hwnd)
        if not _is_gift_page(results):
            # 点到面板外面去了：不再盲试（面板状态已不可信），交给看板重来
            return False, "选礼物时点飞了（已不在赠礼面板）", results, region
        new_names = [n for n in gift_name_texts(results, region) if n not in seen]
        if new_names:
            return True, f"已选中「{new_names[0]}」", results, region
        y._dismiss_popups(logger, hwnd, stop_check)
    return False, "候选位都没认出礼物名（面板可能没货或版式变了）", results, region


def _do_favor(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """好感度子任务：好感度卡 → 侠缘页 → 阿初 → 相会 → 赠礼 → 选一件 → 赠送 → ESC×2。

    用户口径（2026-12-17）：「点进来再点阿初，相会，赠礼，礼物随便选一个，赠送。
    两次 esc 返回主世界，子任务完毕。」成功**只认「赠礼次数 N/M」的 N 减一**——
    赠送按钮点得动并不等于礼物送出去了。

    `_run_favor_flow` 外面这层 try/except 与 `_do_youli` 同口径：子流程抛异常时
    **先取证再转成失败文案**，不让它冲出 `run_daily_board` 把后面的 100 进度节点和
    「回大世界」一起带走（那两条是看板收尾，丢掉就整块日课白跑）。
    """
    try:
        return _run_favor_flow(logger, hwnd, step, rect, stop_check)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块看板崩掉
        detail = f"好感度子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            common._youli()._record_failure(
                logger, hwnd, "好感度子流程异常", detail, common._scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 好感度异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail


def _run_favor_flow(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:  # noqa: C901
    y = common._youli()
    try:
        timeout = float(step.get("favor_timeout_sec") or DEFAULT_FAVOR_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_FAVOR_TIMEOUT_SEC
    deadline = time.time() + max(30.0, timeout)
    contact = str(step.get("favor_contact") or DEFAULT_FAVOR_CONTACT).strip() or DEFAULT_FAVOR_CONTACT

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str]:
        """失败即取证：走统一取证链 `flow_diagnostics.record_failure`
        （截图 + OCR 标注图 + 当帧文本落 `flow_failures`，永不抛），经
        `nshm_youli._record_failure` 转发，flow_key=NSHM_DAILY、game_key=nshm。

        窗口此刻还活着，等看板收尾完就再也看不到这一帧了；取证自身失败只记 debug，
        不改变失败结论。
        """
        try:
            sample = results if results is not None else common._scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 好感度取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail

    board = board_mod.read_board(logger, hwnd)
    card = None
    if board is not None:
        for c in board["cards"]:
            if any(common._norm(w) in str(c.get("title") or "") for w in board_mod.FAVOR_CARD_TEXTS):
                card = c
                break
    if card is None:
        return fail("找好感度卡", "看板上没找到「好感度」卡",
                    board["results"] if board is not None else None)
    x0, y0, x1, y1 = card["box"]
    pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    logger.info("%s 点「好感度」卡进侠缘页 @ 比例 %s", LOG_TAG,
                (round(pt[0], 4), round(pt[1], 4)))
    if not common._click_frac(logger, rect, pt):
        return fail("进侠缘页", "点「好感度」卡失败（前台归属闸拒绝/坐标异常）")
    if not common._sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"

    ok, results = y._wait_page(
        logger, hwnd,
        lambda res: _is_xiaoyuan_page(res) or _is_favor_page(res),
        stop_check, max(5.0, deadline - time.time()),
    )
    if not ok:
        y._record_failure(logger, hwnd, "进入侠缘页",
                          "点「好感度」卡后没认出侠缘页", results)
        return False, "点「好感度」卡后没认出侠缘页（江湖友人/异世友人/萍踪/门客/相会）"

    if _is_favor_page(results) and not _is_xiaoyuan_page(results):
        # 少数情况下点卡直接落到已选中联系人的阿初页：跳过选人与相会
        logger.info("%s 点卡后直接是阿初页（联系人已选中），跳过「阿初/相会」", LOG_TAG)
    else:
        item = y._find_point(results, (contact,), rect, XIAOYUAN_CONTACT_REGION_FRAC)
        if item is None:
            y._record_failure(logger, hwnd, "选联系人",
                              f"侠缘页底部没认出「{contact}」", results)
            return False, f"侠缘页底部没认出联系人「{contact}」"
        logger.info("%s 点联系人「%s」@ %s", LOG_TAG, contact, item.get("center"))
        if not y._click_screen(logger, item["center"]):
            return fail("选联系人", f"点联系人「{contact}」失败（前台归属闸拒绝/坐标异常）",
                        results)
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止"
        ok, results = y._wait_page(
            logger, hwnd,
            lambda res: y._find_point(res, MEET_TEXTS, rect, XIAOYUAN_MEET_REGION_FRAC) is not None
            or _is_favor_page(res),
            stop_check, min(15.0, max(3.0, deadline - time.time())),
        )
        if not ok:
            y._record_failure(logger, hwnd, "选联系人",
                              f"点「{contact}」后没出现「相会」按钮", results)
            return False, f"点「{contact}」后没出现「相会」按钮"
        meet = y._find_point(results, MEET_TEXTS, rect, XIAOYUAN_MEET_REGION_FRAC)
        if meet is not None:
            logger.info("%s 点「相会」@ %s", LOG_TAG, meet.get("center"))
            if not y._click_screen(logger, meet["center"]):
                return fail("进入相会页", "点「相会」失败（前台归属闸拒绝/坐标异常）", results)
            if not common._sleep(PAGE_SETTLE_SEC, stop_check):
                return False, "用户停止"
        ok, results = y._wait_page(logger, hwnd, _is_favor_page, stop_check,
                                   min(20.0, max(5.0, deadline - time.time())))
        if not ok:
            y._record_failure(logger, hwnd, "进入相会页", "点「相会」后没认出阿初页", results)
            return False, "点「相会」后没认出阿初页（闲谈/同游/寻访/邀访/手记）"

    gift_btn = y._find_point(results, FAVOR_GIFT_TEXTS, rect, FAVOR_GIFT_BTN_REGION_FRAC)
    if gift_btn is None:
        results = y._ocr(logger, hwnd)
        gift_btn = y._find_point(results, FAVOR_GIFT_TEXTS, rect, FAVOR_GIFT_BTN_REGION_FRAC)
    if gift_btn is None:
        y._record_failure(logger, hwnd, "打开赠礼", "阿初页右侧没找到「赠礼」", results)
        return False, "阿初页右侧没找到「赠礼」按钮"
    logger.info("%s 点「赠礼」@ %s", LOG_TAG, gift_btn.get("center"))
    if not y._click_screen(logger, gift_btn["center"]):
        return fail("打开赠礼", "点「赠礼」失败（前台归属闸拒绝/坐标异常）", results)
    if not common._sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"
    ok, results = y._wait_page(logger, hwnd, _is_gift_page, stop_check,
                               min(15.0, max(5.0, deadline - time.time())))
    if not ok:
        y._record_failure(logger, hwnd, "打开赠礼面板", "点「赠礼」后没认出赠礼面板", results)
        return False, "点「赠礼」后没认出赠礼面板（喜好笔记/长按查看物品描述/赠礼次数）"

    results, _image, region = common._scan(logger, hwnd)
    if not _is_gift_page(results):
        return fail("打开赠礼面板", "赠礼面板读不到（OCR/截图失败）", results)
    before = gift_count(results)
    before_names = gift_name_texts(results, region)
    pick_ok, pick_detail, results, region = _pick_gift(
        logger, hwnd, rect, region, before_names, stop_check, deadline)
    if not pick_ok:
        y._record_failure(logger, hwnd, "选礼物", pick_detail, results)
        return False, f"选礼物失败：{pick_detail}"
    logger.info("%s %s", LOG_TAG, pick_detail)

    act = y._find_point(results, GIFT_ACTION_TEXTS, rect, GIFT_ACTION_REGION_FRAC)
    if act is not None:
        logger.info("%s 点「赠送」@ %s", LOG_TAG, act.get("center"))
        if not y._click_screen(logger, act["center"]):
            return fail("赠送礼物", "点「赠送」失败（前台归属闸拒绝/坐标异常）", results)
    else:
        logger.info("%s 未认出「赠送」文字，按实测比例兜底 %s", LOG_TAG,
                    GIFT_ACTION_POINT_FRAC)
        if not common._click_frac(logger, rect, GIFT_ACTION_POINT_FRAC):
            return fail("赠送礼物", "点「赠送」失败（前台归属闸拒绝/坐标异常）", results)
    if not common._sleep(ACTION_COOLDOWN_SEC * 2, stop_check):
        return False, "用户停止"
    results = y._ocr(logger, hwnd)
    if y._hit(y._texts(results), GIFT_CONFIRM_TEXTS):
        confirm = y._find_point(results, GIFT_CONFIRM_TEXTS, rect, GIFT_CONFIRM_REGION_FRAC)
        if confirm is not None:
            logger.info("%s 赠礼二次确认 @ %s", LOG_TAG, confirm.get("center"))
            y._click_screen(logger, confirm["center"])
            if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止"
            results = y._ocr(logger, hwnd)
    after = gift_count(results)
    if before is None or after is None or after[0] >= before[0]:
        y._record_failure(
            logger, hwnd, "赠送礼物",
            f"赠送后赠礼次数没减少（前 {before} / 后 {after}）", results,
        )
        return False, (
            f"赠送后没能核对成功：赠礼次数 {before} → {after}"
            "（礼物可能没送出去，或次数文案没读到）"
        )

    for _ in range(FAVOR_EXIT_ESC_PRESSES):
        common._press_escape(logger)
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止"
    return True, (
        f"赠礼成功（{pick_detail}）：赠礼次数 {before[0]}→{after[0]}，"
        f"ESC {FAVOR_EXIT_ESC_PRESSES} 次回大世界"
    )
