"""无限暖暖 · 晶石兑换（每月一次，2026-12-22 从 nikki_calendar.py 拆出）。

入口：搭配赛页左列「晶石兑换」→ 商品网格逐件购买。由
`nikki_calendar._run_flow_inner` 在领奖段之后调用，清单来自
app_config.json → nikki.crystal_exchange。

几何定标（2026-11-01 截图实跑 RapidOCR，参考图 data/artifacts/ref_nikki_*_20261101.png，
1919x1079）：
  - 搭配赛页：「领取奖励」(0.501,0.697)、左列「晶石兑换」(0.078,0.718)、
    「赛事嘉奖」(0.078,0.830)
  - 晶石兑换：共鸣水晶 (0.221,0.353) / 启示水晶 (0.364,0.353)，价格 120；
    「本月限购 N/M」在商品名上方、中心右移约 0.026 窗宽（N 是剩余次数）。
    价格 OCR 会被图标污染（120 常识别成 4120），所以**购买只用「本月限购」N 递减作
    到账证据**，不解析价格。
  - 兑换确认弹窗（2026-11-01 截图）：标题「兑换」(0.501,0.209)、数量默认 1、
    底部按钮「确认」(0.500,0.751)、「本月限购 3/3」(0.622,0.538)、「合计」(0.580,0.651)。
    **标题也叫「兑换」且 conf 常高于按钮（0.66 vs 0.64）**：确认词表必须去掉「兑换」，
    按「确认」找按钮，否则会点标题、弹窗不动却被当成已确认。

按月门控（WorkflowDB meta `monthly_sequence:nikki_crystal_exchange`），逐件购买；
库存不足/没点到就如实记 shortfall/failed，没买满（非售罄）时不写月度标记留给下次重试。
"""

from __future__ import annotations

import logging
from typing import Dict, List, Tuple

from .nikki_common import (
    EXCHANGE_GRID_REGION,
    MONTHLY_META_KEY,
    _abs_region,
    _buy_plan_items,
    _click,
    _dismiss_continue_screens,
    _monthly_done,
    _ocr_full,
    _pick,
    _record_failure,
    _stop,
    _wait_for,
    _window_rect,
    load_crystal_exchange_plan,
)


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


# ── 页面文字特征 / 区域
EXCHANGE_TITLE = "晶石兑换"
LIMIT_KEYWORD = "本月限购"

# 搭配赛页左列菜单区域（「晶石兑换」入口所在）
STAGE_MENU_REGION = (0.00, 0.55, 0.22, 0.92)

# 搭配赛页左列「晶石兑换」也是「圆形图标在上、文字在下」，文字本身不是按钮。
# 2026-11-06 实机：文字中心 (149,774) 及左右/上下各偏移都点不动，点上移 42px 的
# (149,732) 一次就进兑换页（随后共鸣水晶×3 / 启示水晶×3 全部买满）。文字框高约
# 38px → 上移 1.1 个框高。偏移按 OCR 文字框高度算（换分辨率自适应），box 缺失时
# 退窗高比例 42/1080。与 `_pair_click_point` 同一口径，别再写死像素。
EXCHANGE_ICON_DY_BOX_RATIO = -1.1
EXCHANGE_ICON_DY_WINDOW_RATIO = -0.039


def _is_exchange_page(items: List[Dict]) -> bool:
    # 共鸣商店页也有「本月限购」；必须同时有「晶石兑换」标题才算兑换页。
    return bool(
        _pick(items, (EXCHANGE_TITLE,), 0.5)
        and _pick(items, (LIMIT_KEYWORD,), 0.5)
    )


def _exchange_entry_point(entry: Dict, rect) -> Tuple[int, int]:
    """「晶石兑换」入口真正可点的坐标：文字正上方的圆形图标。

    与 `_pair_click_point` 同理：左列是图标在上、文字在下，点文字中心无反应。
    偏移优先按 OCR 文字框高度（随分辨率缩放），box 取不到时退窗高比例。
    `entry["center"]` 是屏幕绝对坐标，返回值也保持屏幕绝对坐标。
    """
    cx, cy = entry["center"]
    box = entry.get("box")
    if box:
        try:
            _x1, y1, _x2, y2 = (int(v) for v in box)
            box_h = max(1, y2 - y1)
            return (int(cx), int(cy + box_h * EXCHANGE_ICON_DY_BOX_RATIO))
        except (TypeError, ValueError):
            pass
    _left, _top, _width, height = rect
    return (int(cx), int(cy + height * EXCHANGE_ICON_DY_WINDOW_RATIO))


def _crystal_exchange_pending(logger: logging.Logger) -> bool:
    """本月是否还需要进搭配赛页做晶石兑换（启用、有清单、月度标记未写）。"""
    plan = load_crystal_exchange_plan(logger)
    if not plan.get("enabled") or not plan["items"]:
        return False
    return not _monthly_done(logger, MONTHLY_META_KEY)


def _exchange_crystals(logger: logging.Logger, hwnd: int, stop_check=None) -> str:
    plan = load_crystal_exchange_plan(logger)
    if not plan.get("enabled"):
        return "晶石兑换已关闭"
    if not plan["items"]:
        return "晶石兑换清单为空（待定）"
    if _monthly_done(logger, MONTHLY_META_KEY):
        logger.info("[无限暖暖·晶石兑换] 本月已兑换，跳过")
        return "本月晶石兑换已完成"
    if _stop(stop_check):
        return "用户停止"

    rect = _window_rect(hwnd)
    if not rect:
        return "窗口不可用，跳过晶石兑换"
    _dismiss_continue_screens(logger, hwnd, stop_check, max_rounds=2)
    # 左列「晶石兑换」入口要轮询几次：搭配赛页刚切出来时左列菜单还在渲染，
    # 一次 OCR 认不到就当"没有入口"，后面整段兑换都做不了。
    entry = None
    for attempt in range(1, 4):
        items = _ocr_full(logger, hwnd)
        entry = _pick(items, (EXCHANGE_TITLE,), min_conf=0.5, region=_abs_region(rect, STAGE_MENU_REGION))
        if entry:
            break
        if attempt < 3 and not _sleep(1.2, stop_check):
            return '用户停止'
    if not entry:
        _record_failure(logger, "晶石兑换-入口", "搭配赛页未找到左侧「晶石兑换」", hwnd, items)
        return "未找到「晶石兑换」入口"
    point = _exchange_entry_point(entry, rect)
    _click(point)
    logger.info(
        "[无限暖暖·晶石兑换] 点击左侧「晶石兑换」圆形图标 @ %s（文字中心 %s 上方）",
        point, entry["center"],
    )
    if not _sleep(1.2, stop_check):
        return '用户停止'
    page = _wait_for(logger, hwnd, _is_exchange_page, timeout=8.0, stop_check=stop_check)
    if not page:
        _record_failure(logger, "晶石兑换-页面", "未进入晶石兑换页", hwnd)
        return "未进入晶石兑换页"
    return _buy_plan_items(
        logger, hwnd, plan, stop_check, EXCHANGE_GRID_REGION, MONTHLY_META_KEY, "晶石兑换"
    )
