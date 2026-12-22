# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板「小镇」子任务（2026-12-16 接入）。

用户口径：「子任务没有顺序，是看识别的，哪个刷出来了做哪个，刷到游历走游历路径，
刷到小镇走小镇路径，免得你已经刷到其中一个了但是非要刷到另一个浪费时间。」
所以这张卡**只做小镇**：点「小镇」卡进模块 → `nshm_youli.claim_town_once`
（切页签 → 「点击领取」/F2 → 关浮层）→ 由看板 `_ensure_board` 重开青崖书领卡。
不找游历任务标记、不点「奖励领取」——游历走 `nshm_daily_youli`。

调用 `board_mod.read_board` 找卡；OCR/点击/等待走 `nshm_daily_common`。
测试打桩口径：`_do_town` 在本模块 patch；`read_board` 在 `nshm_daily_board` patch。
"""

from __future__ import annotations

from typing import Tuple

from . import nshm_daily_board as board_mod
from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG, PAGE_SETTLE_SEC


def _do_town(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """小镇子任务：点「小镇」卡进模块 → 切「小镇」页领经营收益 → ESC 回大世界。

    2026-12-16 用户口径：「子任务没有顺序，是看识别的，哪个刷出来了做哪个，刷到游历
    走游历路径，刷到小镇走小镇路径，免得你已经刷到其中一个了但是非要刷到另一个浪费
    时间」。所以小镇这张卡**只做小镇**：调 `nshm_youli.claim_town_once`（切页签 →
    「点击领取」/F2 → 关浮层），不找游历任务标记、不点「奖励领取」；出模块由看板
    接着 `_ensure_board` 重开青崖书领卡（用户口径「退出回来领奖励即可」）。
    """
    y = common._youli()
    board = board_mod.read_board(logger, hwnd)
    card = None
    if board is not None:
        for c in board["cards"]:
            if any(common._norm(w) in str(c.get("title") or "") for w in board_mod.TOWN_CARD_TEXTS):
                card = c
                break
    if card is None:
        detail = "看板上没找到「小镇」卡"
        y._record_failure(logger, hwnd, "小镇", detail, board["results"] if board else [])
        return False, detail
    x0, y0, x1, y1 = card["box"]
    pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    logger.info("%s 点「小镇」卡进模块 @ 比例 %s", LOG_TAG, (round(pt[0], 4), round(pt[1], 4)))
    if not common._click_frac(logger, rect, pt):
        detail = "点「小镇」卡失败（前台归属闸拒绝/坐标异常）"
        y._record_failure(logger, hwnd, "小镇", detail, board["results"] if board else [])
        return False, detail
    if not common._sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"

    # 参数与游历同源（写在看板步的 `youli` 字典里，改超时只改一处）。
    sub = step.get("youli")
    module_step = dict(sub) if isinstance(sub, dict) else {}
    try:
        page_timeout = max(8.0, float(module_step.get("step_timeout_sec") or 20.0))
    except (TypeError, ValueError):
        page_timeout = 20.0
    # 入口判据 = 页内标记 或 左下双页签条（`_is_module_open`）。2026-12-22 #984：页内
    # 按钮（总览/可招募/集珍…）在场景加载/浮层遮挡时会先后消失，只看它们会把明明
    # 开着的小镇页判成「模块没打开」，白等 20s 后 ESC 退出并中断整轮日课。
    ok, _results = y._wait_page(
        logger, hwnd, lambda r: y._is_module_open(r, rect), stop_check, page_timeout, what="小镇模块",
    )
    if not ok:
        # 点卡片没打开模块（可能把任务点开了/没反应）：ESC 回看板，如实报失败。
        common._press_escape(logger)
        common._sleep(ACTION_COOLDOWN_SEC, stop_check)
        detail = (
            f"点「小镇」卡后 {page_timeout:.0f}s 内没认出游历/小镇页"
            f"（当帧：{y.page_label(_results)}）"
        )
        y._record_failure(logger, hwnd, "小镇", detail, common._scan(logger, hwnd)[0])
        return False, detail

    ok, detail = y.claim_town_once(logger, hwnd, module_step, stop_check)
    if not ok:
        logger.warning("%s 小镇领取失败：%s", LOG_TAG, detail)
        # 失败也把页面退回大世界，别把看板留在模块里。
        y._back_to_main_world(logger, hwnd, stop_check)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    ok, back_detail, back_results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "回大世界", back_detail, back_results)
        return False, f"小镇领取后回不到大世界：{back_detail}"
    return True, detail
