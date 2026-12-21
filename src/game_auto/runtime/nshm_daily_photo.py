# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板「拍照」子任务（2026-12-13 接入）。

## 拍照子任务（2026-12-13 接入，三张 1919×1079 实机帧：看板 / 拍照模式 / 拍照结果）

用户口径（2026-12-13）：「日课页面，拍照子任务，点进去直接回车，点击关闭。再 esc 返回
主世界，即可完成该子任务。」链路与判据：

1. 点青崖书推荐区的**「拍照」卡**（副标题「完成一次拍照」）→ **拍照模式**：顶部一行
   镜头操作提示（镜头移动 / WASD 角色移动 / 镜头距离 / 镜头旋转）、左侧竖排页签
   （环境 / 模板 / 滤镜 / 动作 / 相机 / 画面 / 灯光 / 角色）、左下「影棚 | 街拍」、
   右下圆形快门（按钮下缘写着「回车」）。判据 `_is_photo_page`：专属标记 ≥2
   （镜头移动 / 镜头距离 / 镜头旋转 / 影棚 / 街拍）——**刻意不认「模板 / 滤镜 / 动作 /
   画面 / 灯光」**：它们是左侧竖排页签的通用词，与青崖书「推荐」同族，裸判容易串页。
2. **直接回车**拍一张（用户口径，也是按钮上写着的快捷键）。回车走
   `nshm_youli._press_key`（扫描码按住 0.15s，Unity 只认这个）；最多按 `PHOTO_ENTER_TRIES`
   次，每次按完等 `PHOTO_RESULT_WAIT_SEC` 看海报。
3. **成功判据是拍照结果浮层出现**（`_is_photo_result_page`：大号「恭喜获得」+ 底部
   「点击空白处关闭」+ 海报底部按钮 角色信息/游戏图标/一键美化 ≥2）——浮层里有
   「获得了 交子/雁形瓷哨」的结算行，只有真的拍成了才会出现；回车点了但没浮层，就不
   写成功。回车两次都没浮层时退一步**点快门**（OCR 认「回车」提示就点它，认不到才用
   实测比例 `PHOTO_SHUTTER_POINT_FRAC` 兜底），仍没有才如实失败。
4. **点空白关闭**：海报外的暗区（`PHOTO_BLANK_CLOSE_FRAC`，实测左侧 8% 处是纯背景、
   不会压到「编辑」/二维码/「一键美化」）点一下即关，关不掉最多点
   `PHOTO_CLOSE_TRIES` 次；仍关不掉就如实失败（不假装关掉了继续往下走）。
5. **ESC 回主世界**（`nshm_youli._back_to_main_world`，以 HUD 锚点为准：拍照模式在
   关掉海报之后还要一次 ESC 才退出来，多按一次也无副作用），回到主世界由看板接着
   `_ensure_board` 按 F1 重开青崖书领卡。

失败路径与好感度同口径：除「用户停止」外每条都先 `_record_failure` 取证再返回，子流程
异常由 `_do_photo` 外层 try/except 转成「拍照子流程异常」并取证，不让它冲出
`run_daily_board` 把 100 进度与回大世界一起带走。

调用 `board_mod.read_board` 找卡；OCR/点击/等待走 `nshm_daily_common`。
测试打桩口径：`_do_photo` / `_run_photo_flow` / `_close_photo_result` /
`_press_enter_until_result` / `_shutter_point` / `_is_photo*_page` 都在本模块
patch；`read_board` 在 `nshm_daily_board` patch。
"""

from __future__ import annotations

import time
from typing import Dict, List, Sequence, Tuple

from . import nshm_daily_board as board_mod
from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG, PAGE_SETTLE_SEC


# ── 拍照子任务（2026-12-13）─────────────────────────────────────────────────
# 拍照模式专属标记：顶部镜头操作提示 + 左下「影棚/街拍」（实帧都在同一屏）。
# **刻意不认「模板/滤镜/动作/画面/灯光」**——那是左侧竖排页签的通用词，与青崖书
# 「推荐」同族，单词裸判容易把别的页面认成拍照模式。
PHOTO_PAGE_MARKERS = ("镜头移动", "镜头距离", "镜头旋转", "影棚", "街拍")
PHOTO_PAGE_MIN_MARKERS = 2
# 拍成后的海报/结算浮层：大号「恭喜获得」+ 底部「点击空白处关闭」+ 海报底部按钮。
# 只有真拍成了才会出现（浮层里带「获得了 交子…」结算行），所以它是成功判据。
PHOTO_RESULT_MARKERS = ("恭喜获得", "点击空白处关闭", "角色信息", "游戏图标", "一键美化")
PHOTO_RESULT_MIN_MARKERS = 2
# 快门 = 右下圆形按钮，实帧按钮下缘就写着「回车」提示：OCR 认得就点它，认不到才用
# 实测比例 `PHOTO_SHUTTER_POINT_FRAC` 兜底（回车是主路径，这个只是退路）。
# 比例按入库帧 `ref_nshm_photo_mode_20261213.png` 重新标定（2026-12-13）：白色圆盘中心
# (0.924, 0.890)，圆盘占 x 0.907~0.941 / y 0.870~0.913；旧值 (0.872, 0.900) 落在圆盘
# 左侧暗背景上（实测该点像素 RGB≈(20,24,22)），点下去等于点空气。
PHOTO_SHUTTER_HINT_TEXTS = ("回车",)
PHOTO_SHUTTER_HINT_REGION_FRAC = (0.75, 0.75, 1.0, 1.0)
PHOTO_SHUTTER_POINT_FRAC = (0.9240, 0.8900)
# 关闭海报点空白：实测海报左边缘约占 15%，这里取 8% 的纯背景带，压不到「编辑」/
# 二维码/「一键美化」；与 nshm_youli 的领奖浮层空白点同口径。
PHOTO_BLANK_CLOSE_FRAC = (0.0800, 0.5000)
PHOTO_CLOSE_TRIES = 3
# 关闭键兜底（2026-12-18 加）：点空白只对「恭喜获得 + 点击空白处关闭」那张领奖海报
# 有效；拍照模块自己的**作品预览页**（底部 角色信息/游戏图标、右下 下载/竖屏/分享/
# 更多/编辑、右上金色菱形 ✕）整屏都被浮层铺满，左侧根本没有空白带——2026-12-16
# 12:07:30 那一跑就是在这里空点 3 次：点落在浮层自己的深蓝边框上（该帧实测
# RGB(31,31,21)），照片亮面从 x≈0.087 才开始。
# ✕ 中心实测自同一张失败帧 20261216_120730（1920×1080，金色菱形像素中心 1727,120）
# → 比例 (0.900, 0.111)。**这是从取证图上量的，没在实机上手动点过**：首次实跑要
# 确认这一下真能把浮层关掉（关不掉的退路是 ESC，见 PHOTO_CLOSE_ESC_PRESSES）。
PHOTO_CLOSE_BTN_FRAC = (0.9000, 0.1110)
# 兜底 ESC 次数：结果浮层的海报/作品页都吃这一下，只按 1 次——再退一步由
# `_back_to_main_world` 按 HUD 判据继续收口，这里不连按（连按会把看板也一起退掉）。
PHOTO_CLOSE_ESC_PRESSES = 1
PHOTO_ENTER_TRIES = 2
PHOTO_RESULT_WAIT_SEC = 8.0
DEFAULT_PHOTO_TIMEOUT_SEC = 90.0


def _is_photo_page(results: Sequence[Dict]) -> bool:
    """拍照模式页：专属标记 ≥2（镜头移动/镜头距离/镜头旋转/影棚/街拍）。

    不认「模板 / 滤镜 / 动作 / 画面 / 灯光」——它们是左侧竖排页签的通用词，单词裸判
    容易把别的页面（含青崖书）认成拍照模式；顶部镜头提示与左下「影棚/街拍」只在
    拍照模式出现。
    """
    texts = common._youli()._texts(results)
    return common._youli()._count_markers(texts, PHOTO_PAGE_MARKERS) >= PHOTO_PAGE_MIN_MARKERS


def _is_photo_result_page(results: Sequence[Dict]) -> bool:
    """拍照结果海报：专属标记 ≥2（恭喜获得/点击空白处关闭/角色信息/游戏图标/一键美化）。

    浮层里带「获得了 交子…」的结算行，只有**真的拍成了**才会出现，所以拍照子任务
    的成功只认它——「按了回车」不等于「拍到了」。
    """
    texts = common._youli()._texts(results)
    return (common._youli()._count_markers(texts, PHOTO_RESULT_MARKERS)
            >= PHOTO_RESULT_MIN_MARKERS)


def _shutter_point(results: Sequence[Dict], rect) -> Tuple[float, float]:
    """快门点击点：优先 OCR 认「回车」提示的位置，否则用实测比例兜底。

    实帧里右下圆形按钮下缘写着「回车」两字，OCR 认得出来就直接点它；认不到（或窗口
    区域/坐标拿不到）才退到实测比例 `PHOTO_SHUTTER_POINT_FRAC`——回车是主路径，这
    只是「回车没收到」时的退路，不靠它判成功。
    """
    if rect:
        item = common._youli()._find_point(
            results, PHOTO_SHUTTER_HINT_TEXTS, rect, PHOTO_SHUTTER_HINT_REGION_FRAC,
        )
        center = item.get("center") if isinstance(item, dict) else None
        left, top, w, h = rect
        if center and w and h:
            return ((float(center[0]) - left) / w, (float(center[1]) - top) / h)
    return PHOTO_SHUTTER_POINT_FRAC


def _press_enter_until_result(
    logger, hwnd, stop_check, deadline,
) -> Tuple[bool, str, List[Dict]]:
    """按回车拍照，每次都等一眼拍照结果浮层。返回 (是否拍成, 说明, 当帧 OCR)。

    用户口径「点进去直接回车」：回车是游戏按钮上写着的快捷键，走
    `nshm_youli._press_key`（扫描码按住 0.15s，Unity 只认这个）。最多按
    `PHOTO_ENTER_TRIES` 次——按了没反应时再按一次是合理的，但绝不无限空按。
    """
    y = common._youli()
    results: List[Dict] = []
    for attempt in range(1, PHOTO_ENTER_TRIES + 1):
        if common._stopped(stop_check):
            return False, "用户停止", results
        if time.time() > deadline:
            return False, "拍照超过子任务预算", results
        wait = min(PHOTO_RESULT_WAIT_SEC, max(1.0, deadline - time.time()))
        logger.info("%s 按回车拍照（第 %d 次）", LOG_TAG, attempt)
        if not y._press_key(logger, "enter"):
            return False, "回车发送失败（按键未被接收）", results
        ok, results = y._wait_page(logger, hwnd, _is_photo_result_page, stop_check, wait)
        if ok:
            return True, f"回车 {attempt} 次拍下照片", results
    return False, "按回车后没出现拍照结果浮层", results


def _close_photo_result(
    logger, hwnd, rect, stop_check,
) -> Tuple[bool, str, List[Dict]]:
    """关掉拍照结果：点空白 → 点右上 ✕ → ESC，三条退路依次上。返回 (关掉没, 说明, OCR)。

    为什么要有三条（2026-12-18 修正）：拍照结果其实是两个不同页面，关闭方式不同——
    ①**领奖海报**（恭喜获得 / 点击空白处关闭）：用户 2026-12-13 口径「点击关闭」，
      2026-12-13 实机验证过点海报外空白带能关，这是主路；
    ②**作品预览页**（角色信息/游戏图标 + 下载/竖屏/分享/更多/编辑 + 右上 ✕）：整屏被
      浮层铺满，左边没有空白带可点。2026-12-16 12:07:30 那一跑就是把它当海报，
      在 `PHOTO_BLANK_CLOSE_FRAC` 上连点 3 次全落在浮层边框上，然后判失败；
    ③ESC：两个变体都吃这一下，是最后的礼貌退场。

    三条都不成才返回 False。**调用方据此不判红**（`_run_photo_flow`）：拍照子任务的
    成功判据是「结果浮层出现」，关不掉的收尾交给 `_back_to_main_world` 的 ESC。
    "用户停止" 与「点击被前台归属闸拒绝」仍原样返回，不吞掉真问题。
    """
    results: List[Dict] = []

    def still_open() -> bool:
        """读一帧判「还开着吗」；结果写回 results 供上层取证/返回。"""
        nonlocal results
        results, _image, _region = common._scan(logger, hwnd)
        return _is_photo_result_page(results)

    for attempt in range(1, PHOTO_CLOSE_TRIES + 1):
        if common._stopped(stop_check):
            return False, "用户停止", results
        if not still_open():
            return True, f"拍照结果已关闭（点空白 {attempt - 1} 次）", results
        logger.info("%s 点空白处关闭拍照结果（第 %d 次）@ 比例 %s", LOG_TAG, attempt,
                    PHOTO_BLANK_CLOSE_FRAC)
        if not common._click_frac(logger, rect, PHOTO_BLANK_CLOSE_FRAC):
            return False, "关闭拍照结果的点击失败（前台归属闸拒绝/坐标异常）", results
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
    if not still_open():
        return True, f"拍照结果已关闭（点空白 {PHOTO_CLOSE_TRIES} 次）", results

    # ② 右上角 ✕：作品预览页只有这一个关闭键（点空白对它无效）
    logger.info("%s 点空白没关掉，改点右上角 ✕ @ 比例 %s", LOG_TAG, PHOTO_CLOSE_BTN_FRAC)
    if common._click_frac(logger, rect, PHOTO_CLOSE_BTN_FRAC):
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
        if not still_open():
            return True, "拍照结果已关闭（点空白没关掉，点右上角 ✕ 关掉）", results
    else:
        logger.warning("%s 点右上角 ✕ 失败（前台归属闸拒绝/坐标异常）", LOG_TAG)

    # ③ ESC：海报/作品页都退一层
    for attempt in range(1, PHOTO_CLOSE_ESC_PRESSES + 1):
        if common._stopped(stop_check):
            return False, "用户停止", results
        logger.info("%s 点空白与 ✕ 都没关掉，改按 ESC（第 %d 次）", LOG_TAG, attempt)
        common._press_escape(logger)
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
        if not still_open():
            return True, f"拍照结果已关闭（ESC {attempt} 次）", results

    return False, (
        f"点空白 {PHOTO_CLOSE_TRIES} 次、点右上角 ✕、ESC {PHOTO_CLOSE_ESC_PRESSES} 次"
        "都没关掉拍照结果浮层"
    ), results


def _do_photo(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """拍照子任务：拍照卡 → 回车拍一张 → 关掉结果（点空白 → ✕ → ESC）→ 回大世界。

    用户口径（2026-12-13）：「日课页面，拍照子任务，点进去直接回车，点击关闭。再 esc
    返回主世界，即可完成该子任务。」成功**只认拍照结果浮层出现**（浮层里带「获得了
    交子…」结算行）——回车按下去了不等于拍到了。

    外层 try/except 与 `_do_favor` / `_do_youli` 同口径：子流程抛异常时先取证再转成
    失败文案，不让它冲出 `run_daily_board` 把 100 进度与「回大世界」一起带走。
    """
    try:
        return _run_photo_flow(logger, hwnd, step, rect, stop_check)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块看板崩掉
        detail = f"拍照子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            common._youli()._record_failure(
                logger, hwnd, "拍照子流程异常", detail, common._scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 拍照异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail


def _run_photo_flow(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    y = common._youli()
    try:
        timeout = float(step.get("photo_timeout_sec") or DEFAULT_PHOTO_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_PHOTO_TIMEOUT_SEC
    deadline = time.time() + max(30.0, timeout)

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str]:
        """失败即取证：走统一取证链（截图 + OCR 标注图 + 当帧文本落 flow_failures）。

        窗口此刻还活着，等看板收尾完就再也看不到这一帧了；取证自身失败只记 debug，
        不改变失败结论。
        """
        try:
            sample = results if results is not None else common._scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 拍照取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail

    board = board_mod.read_board(logger, hwnd)
    card = None
    if board is not None:
        for c in board["cards"]:
            if any(common._norm(w) in str(c.get("title") or "") for w in board_mod.PHOTO_CARD_TEXTS):
                card = c
                break
    if card is None:
        return fail("找拍照卡", "看板上没找到「拍照」卡",
                    board["results"] if board is not None else None)
    x0, y0, x1, y1 = card["box"]
    pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    logger.info("%s 点「拍照」卡进拍照模式 @ 比例 %s", LOG_TAG,
                (round(pt[0], 4), round(pt[1], 4)))
    if not common._click_frac(logger, rect, pt):
        return fail("进拍照模式", "点「拍照」卡失败（前台归属闸拒绝/坐标异常）")
    if not common._sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"

    ok, results = y._wait_page(
        logger, hwnd,
        lambda res: _is_photo_page(res) or _is_photo_result_page(res),
        stop_check, min(20.0, max(5.0, deadline - time.time())),
    )
    if not ok:
        return fail("进拍照模式",
                    "点「拍照」卡后没认出拍照模式（镜头移动/镜头距离/镜头旋转/影棚/街拍）",
                    results)

    if _is_photo_result_page(results):
        # 少数情况下点卡直接落到拍照结果页：跳过回车
        logger.info("%s 点卡后直接是拍照结果页，跳过回车", LOG_TAG)
        detail = "点卡后直接出结果"
    else:
        shot_ok, detail, results = _press_enter_until_result(
            logger, hwnd, stop_check, deadline)
        if not shot_ok:
            if common._stopped(stop_check):
                return False, "用户停止"
            # 退路：点快门（实帧按钮下缘写着「回车」，OCR 认不到才用实测比例）
            shutter = _shutter_point(results, rect)
            logger.info("%s 回车没拍到，改点快门兜底 @ 比例 %s", LOG_TAG,
                        (round(shutter[0], 4), round(shutter[1], 4)))
            if not common._click_frac(logger, rect, shutter):
                return fail("拍照", "点快门失败（前台归属闸拒绝/坐标异常）", results)
            if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止"
            ok, results = y._wait_page(
                logger, hwnd, _is_photo_result_page, stop_check,
                min(PHOTO_RESULT_WAIT_SEC, max(1.0, deadline - time.time())),
            )
            if not ok:
                return fail("拍照",
                            "按回车/点快门后都没出现拍照结果（恭喜获得/点击空白处关闭）",
                            results)
            detail = "点快门拍下照片"
    logger.info("%s %s", LOG_TAG, detail)

    close_ok, close_detail, results = _close_photo_result(
        logger, hwnd, rect, stop_check)
    if not close_ok:
        if common._stopped(stop_check):
            return False, "用户停止"
        # 关不掉**不判红**（2026-12-18 用户拍板 A+C）：拍照子任务的判据是「结果浮层
        # 出现」，浮层还挂着由下面 `_back_to_main_world` 的 ESC 收口。这里只写 warning、
        # 不落失败取证——否则「其实已经拍到了、只是收尾多按一下」也会被算成当日失败
        # （2026-12-16 12:07 那次整块日课就是被这一步判红的）。
        # 真回不了大世界时 `_back_to_main_world` 仍会如实失败并取证，失败不会丢。
        logger.warning("%s %s（交给回大世界的 ESC 收尾，不判失败）", LOG_TAG, close_detail)
        close_note = f"{close_detail}，已由 ESC 收尾"
    else:
        close_note = close_detail

    ok, back_detail, back_results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "拍照后回大世界", back_detail, back_results)
        return False, f"拍照后回不到大世界：{back_detail}"
    return True, f"拍照完成（{detail}；{close_note}；ESC 回大世界）"
