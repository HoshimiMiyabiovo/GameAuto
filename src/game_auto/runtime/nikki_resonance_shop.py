"""无限暖暖 · 商城 → 共鸣商店（静谧水滴兑换，每月一次，2026-12-22 从 nikki_calendar.py 拆出）。

入口：主界面按 H 进商城 → 左列上拖找「共鸣商店」→ 切到「静谧水滴兑换」→ 逐件购买。
由 `nikki_calendar._run_flow_inner` 在回到主界面之后调用，清单来自
app_config.json → nikki.resonance_shop。

几何定标（2026-11-01 截图定标，1919x1079）：
  - 主界面 H 进商城（商城 (0.077,0.047) / 购物车 (0.168,0.046)）；左列「美鸭梨优选」
    初始 (0.115,0.830)，滚轮向下后 (0.115,0.287)，「共鸣商店」出现在 (0.105,0.787)。
  - 共鸣商店页两页签（2026-12-01 版本改版为左上纵向排列，11 月版是顶部水平并排）：
    澎湃浪花兑换 (0.152,0.212) / 静谧水滴兑换 (0.152,0.325)。
  - **必须切到静谧水滴兑换**：用专属商品 万象星实/虹彩棱镜/流辉棱镜/璨光棱镜 确认页签
    （澎湃页没有），没确认到就**不买**，防止买错货币；静谧页 启示水晶 (0.292,0.383) /
    共鸣水晶 (0.436,0.384)，本月限购 5/5 在名上方 (0.320,0.204)/(0.465,0.204)，单价 40。

按月门控（WorkflowDB meta `monthly_sequence:nikki_resonance_shop`）。
"""

from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional, Tuple

from .nikki_common import (
    RESONANCE_META_KEY,
    _abs_region,
    _buy_plan_items,
    _click,
    _dismiss_continue_screens,
    _focus,
    _focus_and_press,
    _in_abs,
    _markers_present,
    _monthly_done,
    _norm,
    _ocr_full,
    _pick,
    _record_failure,
    _record_key_no_response,
    _stop,
    _wait_for,
    _window_rect,
    load_resonance_shop_plan,
)


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


# ── 商城 → 共鸣商店（2026-11-01 截图定标，1919x1079）────────────
# 商城左列：初始「美鸭梨优选」(0.115,0.830)，滚动后 (0.115,0.287)；
# 「共鸣商店」滚动后 (0.105,0.787)。页面标志用 商城+购物车（主界面只有商城，没有购物车）。
SHOP_MARKERS = ("商城", "购物车")
SHOP_MENU_ITEM = "美鸭梨优选"
RESONANCE_ENTRY = "共鸣商店"
RESONANCE_TABS = ("澎湃浪花兑换", "静谧水滴兑换")
RESONANCE_TAB_TARGET = "静谧水滴兑换"
# 两个页签的**商品指纹**（2026-11-06 定案，对齐绝区零/崩铁/原神的
# tab_content_markers + forbidden_texts 双向闸）。两页都卖「启示水晶/共鸣水晶/
# 无敌碎星闪粉」，只是单价不同（澎湃 20 / 静谧 40），**这三个不能当指纹**；
# 必须靠各自独占的商品。参考图 ref_nikki_resonance_{surge,serene}_20261101.png。
# 静谧页独占（澎湃页没有），用来**正向确认**已切到静谧水滴兑换。
SERENE_MARKERS = ("万象星实", "璨光棱镜", "流辉棱镜", "虹彩棱镜",
                  "噗灵", "纯真丝线", "闪亮泡泡")
# 澎湃页独占（静谧页没有），用来**反向排除**；命中即说明还在澎湃浪花兑换，
# 绝不能按 40 静谧水滴的口径去点购买，否则花错货币。
SURGE_MARKERS = ("慢慢恢复花露", "精萃慢慢恢复花露", "缓速花露",
                 "眩晕花露", "日光果", "星光果", "盛宴毛毡")
SHOP_MENU_REGION = (0.00, 0.15, 0.22, 0.95)
# 2026-12-01 版本改版：页签从顶部水平并排（11 月定标 澎湃 0.313 / 静谧 0.500 @ y0.119）
# 改为左上纵向排列。旧区域 (0.22,0.07,0.78,0.18) 完全扫不到新页签 → 失败记录 #579
# 「未找到静谧水滴兑换页签」（OCR 全屏 conf 1.00 读到、被 region 过滤掉）。
# 新定标按 12-01 失败截图实跑 onnxocr v6：澎湃 (0.152,0.212) / 静谧 (0.152,0.325)。
RESONANCE_TAB_REGION = (0.08, 0.10, 0.30, 0.40)
SHOP_GRID_REGION = (0.15, 0.14, 0.92, 0.95)
# 左列滚动（2026-11-06 实机）：滚轮逐格、拖左列滚动条**完全无效**——
# 20:26 十三轮滚轮、20:51 三次拖条，左列 OCR 恒定「越冬之约…美鸭梨优选」。
# 必须按住左键**从下往上一次大位移**拖动；分成多小步时 UE5 只认第一个位移，
# 后面全被吞（22:19 分 30 小步时拖 3 次才滚到底，22:22 一次大位移就够）。
SHOP_MENU_DRAG = (0.08, 0.88, 0.23)  # x / y起点 / y终点，窗口比例
SHOP_MENU_DRAG_TIMES = 3             # 最多拖 3 次，每次复扫 OCR

# 右侧商品网格翻页（2027-01-02 实机 #1147：买满重进后，已售罄道具会移到滚动列表底部，
# 不在首屏）。先在网格中部发逐格滚轮，若列表未动则改在第 1/2 列间空白缝（1920x1080
# 实测 x=691..715 纯底色）做 UE5 单次大位移拖动，避免误点商品卡弹出购买框。
SHOP_GRID_WHEEL_ANCHOR = (0.55, 0.55)
SHOP_GRID_WHEEL_TICKS = 12
SHOP_GRID_WHEEL_PAUSE = 0.06
SHOP_GRID_DRAG = (0.366, 0.85, 0.25)
SHOP_GRID_SCROLL_MAX = 6
GRID_SHIFT_MIN_FRAC = 0.04


def _resonance_entry_point(entry: Dict, rect) -> Tuple[int, int]:
    """左列「共鸣商店」入口：直接点**文字中心**。

    与「晶石兑换」不同构：晶石兑换是图标在上、文字在下，点文字无效；
    共鸣商店文字中心即可命中（2026-11-07 #211 实机：上移到图标圆区
    反而点不进去，页面纹丝不动）。rect 仅为签名兼容，不用。
    """
    return tuple(entry["center"])


def _is_shop_page(items: List[Dict]) -> bool:
    # 主界面也有「商城」但没有「购物车」，两个都命中才算进了商城
    return len(_markers_present(items, SHOP_MARKERS, 0.45)) >= 2


def _is_resonance_page(items: List[Dict]) -> bool:
    return len(_markers_present(items, RESONANCE_TABS, 0.45)) >= 2


def _has_serene_markers(items: List[Dict]) -> bool:
    return bool(_markers_present(items, SERENE_MARKERS, 0.5))


def _page_fingerprint(items: List[Dict]):
    """返回 (静谧页独占商品命中集合, 澎湃页独占商品命中集合)。"""
    return (_markers_present(items, SERENE_MARKERS, 0.5),
            _markers_present(items, SURGE_MARKERS, 0.5))


def _serene_page_guard(items: List[Dict]) -> bool:
    """**双向闸**：静谧页独占商品必须出现，澎湃页独占商品必须一个都不出现。

    只看 `_has_serene_markers` 不够——切页动画中间帧可能同时残留两页商品，
    且两页都有同名的「启示水晶/共鸣水晶/无敌碎星闪粉」。保守起见两者都命中时
    判 False（宁可不买，也不能花错货币）。对齐 `monthly_exchange` 的
    `tab_content_markers` + `forbidden_texts` 口径。
    """
    serene, surge = _page_fingerprint(items)
    return bool(serene) and not surge


def _drag_menu_up(logger: logging.Logger, hwnd: int, rect, times: int = 1) -> None:
    """商城左列**从下往上一次大位移拖动**，把底部常规分类推上来。

    滚轮（`pyautogui.scroll`）和拖滚动条对这个 UE5 列表都无效（11-06 实机）。
    `mouseDown` 后只发**一个** `moveTo` 到终点：分 30 小步时游戏只响应第一个
    位移，其余全被吞，效率极低。`finally` 保证异常时也松开左键。
    """
    import pyautogui

    from .foreground_flow_runner import FailSafeAborted

    left, top, width, height = rect
    fx, fy0, fy1 = SHOP_MENU_DRAG
    x = left + int(width * fx)
    y0 = top + int(height * fy0)
    y1 = top + int(height * fy1)
    _focus(hwnd)
    for _ in range(max(1, int(times))):
        try:
            pyautogui.moveTo(x, y0)
            time.sleep(0.2)
            pyautogui.mouseDown()
            try:
                time.sleep(0.15)
                pyautogui.moveTo(x, y1)
                time.sleep(0.3)
            finally:
                pyautogui.mouseUp()
        except pyautogui.FailSafeException as exc:
            raise FailSafeAborted(
                "PyAutoGUI 紧急停止已触发：鼠标位于屏幕左上角 (0,0)。"
            ) from exc
        time.sleep(0.6)
    logger.info("[无限暖暖·共鸣商店] 左列上拖 %s 次 @ x=%s y %s→%s",
                times, x, y0, y1)


def _grid_items_snapshot(items: List[Dict], region) -> Dict[str, List[int]]:
    """提取商品网格内的 {归一化文本: [中心y, ...]}，用于判断翻页是否真的移动了列表。"""
    snap: Dict[str, List[int]] = {}
    for item in items or []:
        try:
            conf = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            continue
        center = item.get("center")
        if conf < 0.45 or not _in_abs(center, region):
            continue
        text = _norm(item.get("text") or "")
        if len(text) < 2:
            continue
        snap.setdefault(text, []).append(int(center[1]))
    return snap


def _grid_changed(before: Dict[str, List[int]], after: Dict[str, List[int]], height: int) -> bool:
    """结合文本集合变化（≥2 项）与共有文本的纵向位移中位数判断是否真的翻动了页面。"""
    if not before or not after:
        return bool(before) != bool(after)
    keys_before = set(before)
    keys_after = set(after)
    if len(keys_before ^ keys_after) >= 2:
        return True
    shifts = sorted(
        abs(after[k][0] - before[k][0])
        for k in (keys_before & keys_after)
        if len(before[k]) == 1 and len(after[k]) == 1
    )
    if not shifts:
        return False
    min_shift = max(12, int(max(1, int(height)) * GRID_SHIFT_MIN_FRAC))
    return shifts[len(shifts) // 2] >= min_shift


def _scroll_grid_wheel(
    logger: logging.Logger,
    hwnd: int,
    rect,
    direction: int = -1,
    stop_check=None,
) -> bool:
    """在共鸣商店右侧商品网格内逐格发滚轮事件；True=执行完成，False=中断或异常。"""
    import pyautogui

    from .foreground_flow_runner import FailSafeAborted

    left, top, width, height = rect
    x = left + int(width * SHOP_GRID_WHEEL_ANCHOR[0])
    y = top + int(height * SHOP_GRID_WHEEL_ANCHOR[1])
    step = -1 if int(direction) < 0 else 1
    _focus(hwnd)
    try:
        pyautogui.moveTo(x, y)
        for _ in range(SHOP_GRID_WHEEL_TICKS):
            if _stop(stop_check):
                return False
            pyautogui.scroll(step)
            if not _sleep(SHOP_GRID_WHEEL_PAUSE, stop_check):
                return False
    except pyautogui.FailSafeException as exc:
        raise FailSafeAborted(
            "PyAutoGUI 紧急停止已触发：鼠标位于屏幕左上角 (0,0)。"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - 滚轮异常交由上层退回列缝拖动兜底
        logger.debug("[无限暖暖·共鸣商店] 商品网格滚轮异常: %s", exc)
        return False
    return _sleep(0.5, stop_check)


def _drag_grid_vertical(
    logger: logging.Logger,
    hwnd: int,
    rect,
    direction: int = -1,
    stop_check=None,
) -> bool:
    """在商品列间空白缝上做单次大位移拖动（UE5 列表对滚轮不响应时的兜底）。"""
    import pyautogui

    from .foreground_flow_runner import FailSafeAborted

    left, top, width, height = rect
    fx, fy_low, fy_high = SHOP_GRID_DRAG
    x = left + int(width * fx)
    y0 = top + int(height * (fy_low if int(direction) < 0 else fy_high))
    y1 = top + int(height * (fy_high if int(direction) < 0 else fy_low))
    _focus(hwnd)
    try:
        pyautogui.moveTo(x, y0)
        if not _sleep(0.15, stop_check):
            return False
        pyautogui.mouseDown()
        try:
            if not _sleep(0.15, stop_check):
                return False
            pyautogui.moveTo(x, y1)
            _sleep(0.25, stop_check)
        finally:
            pyautogui.mouseUp()
    except pyautogui.FailSafeException as exc:
        raise FailSafeAborted(
            "PyAutoGUI 紧急停止已触发：鼠标位于屏幕左上角 (0,0)。"
        ) from exc
    if _stop(stop_check):
        return False
    return _sleep(0.6, stop_check)


def _make_grid_scroller(logger: logging.Logger, hwnd: int, stop_check=None):
    """构造共鸣商店商品网格翻页器：优先滚轮、不动则改用列缝拖动，到底返回 False。"""
    state = {"use_drag": False}

    def _scroll(direction: int = -1) -> bool:
        if _stop(stop_check):
            return False
        rect = _window_rect(hwnd)
        if not rect:
            return False
        region = _abs_region(rect, SHOP_GRID_REGION)
        height = int(rect[3])
        before = _grid_items_snapshot(_ocr_full(logger, hwnd), region)

        if not state["use_drag"] and _scroll_grid_wheel(
            logger, hwnd, rect, direction=direction, stop_check=stop_check
        ):
            after_wheel = _grid_items_snapshot(_ocr_full(logger, hwnd), region)
            if _grid_changed(before, after_wheel, height):
                logger.info("[无限暖暖·共鸣商店] 商品网格滚轮翻页生效")
                return True
            logger.info("[无限暖暖·共鸣商店] 商品网格滚轮未生效，切换列缝拖动翻页")
            state["use_drag"] = True

        if _stop(stop_check):
            return False
        if not _drag_grid_vertical(
            logger, hwnd, rect, direction=direction, stop_check=stop_check
        ):
            return False
        after_drag = _grid_items_snapshot(_ocr_full(logger, hwnd), region)
        if _grid_changed(before, after_drag, height):
            logger.info("[无限暖暖·共鸣商店] 商品网格拖动翻页生效")
            return True
        logger.info("[无限暖暖·共鸣商店] 商品网格翻页后内容无变化（已到底部）")
        return False

    return _scroll


def _open_shop(logger: logging.Logger, hwnd: int, stop_check=None) -> bool:
    """主界面 → 商城：**就按 H，三次**。H 是顶栏「商城」图标的官方快捷键。

    11-01～11-05「已进入商城」0 次。11-04 08:52 按 H 三次，OCR 恒定 17 区域、
    失败截图仍是主世界 3D HUD；同一次运行里 08:49 两次 `SetForegroundWindow
    失败`、08:50:40 游戏窗口「已最小化或已关闭，还原失败」——但这两条都在
    按 H 之前且对象/时点错配，**不能据此断定 H 发给了别的窗口**（23:50 更正）。
    23:28 起不再绕鼠标（主世界光标被 UE5 锁在中心），改由 `_focus_and_press`
    每轮先抢前台再发带扫描码的 H；是否真因待明早全屏快照 + 前台窗口记录定案。
    """
    for attempt in range(1, 4):
        if _stop(stop_check):
            return False
        _focus_and_press(hwnd, "h")
        logger.info("[无限暖暖·共鸣商店] 按 H 打开商城（第 %s/3 次）", attempt)
        items = _wait_for(logger, hwnd, _is_shop_page, timeout=6.0, stop_check=stop_check)
        if items:
            logger.info("[无限暖暖·共鸣商店] 已进入商城")
            return True
        _dismiss_continue_screens(logger, hwnd, stop_check, max_rounds=2)
    _record_key_no_response(logger, "h", hwnd)
    return False


def _find_resonance_entry(logger: logging.Logger, hwnd: int, stop_check=None) -> Optional[Dict]:
    """左列**从下往上一次大位移拖动**找「共鸣商店」，每拖一次复扫 OCR。

    旧实现用滚轮向下/向上各 10 次（`_scroll_at`），11-06 实机证明对 UE5 这个
    列表完全无效：三轮共 13 次滚轮，左列 OCR 始终是「越冬之约…美鸭梨优选」。
    11-01 留存图 `ref_nikki_shop_menu_scrolled_20261101.png` 显示滚动后左列从
    「美鸭梨优选」开始、共鸣商店在倒数第二项 —— 它就在底下，拖出来即可。
    """
    rect = _window_rect(hwnd)
    if not rect:
        return None
    region = _abs_region(rect, SHOP_MENU_REGION)
    for attempt in range(SHOP_MENU_DRAG_TIMES + 1):
        if _stop(stop_check):
            return None
        items = _ocr_full(logger, hwnd)
        entry = _pick(items, (RESONANCE_ENTRY,), min_conf=0.5, region=region)
        if entry:
            logger.info("[无限暖暖·共鸣商店] 左列找到「共鸣商店」@ %s（上拖 %s 次）",
                        entry["center"], attempt)
            return entry
        if attempt == SHOP_MENU_DRAG_TIMES:
            break
        _drag_menu_up(logger, hwnd, rect)
    return None


def _select_serene_tab(logger: logging.Logger, hwnd: int, stop_check=None) -> bool:
    """必须切到「静谧水滴兑换」：用**双向商品指纹**确认，而不是只看页签名。

    两页都有同名的启示/共鸣水晶与无敌碎星闪粉，只是货币不同；因此除了要求
    静谧页独占商品（万象星实/棱镜/噗灵等）出现，还要求澎湃页独占商品
    （日光果/星光果/花露等）一个都不出现。切页动画的中间帧两页内容可能
    同时残留，此时判 False，宁可重试也不买。
    """
    if _stop(stop_check):
        return False
    first = _ocr_full(logger, hwnd)
    if _serene_page_guard(first):
        logger.info("[无限暖暖·共鸣商店] 已在「静谧水滴兑换」：%s",
                    sorted(_page_fingerprint(first)[0]))
        return True
    surge = _page_fingerprint(first)[1]
    if surge:
        logger.warning("[无限暖暖·共鸣商店] 当前仍是「澎湃浪花兑换」（命中 %s），"
                       "该页水晶单价 20 不是静谧水滴 40，禁止购买", sorted(surge))
    rect = _window_rect(hwnd)
    if not rect:
        return False
    region = _abs_region(rect, RESONANCE_TAB_REGION)
    for _ in range(2):
        if _stop(stop_check):
            return False
        items = _ocr_full(logger, hwnd)
        tab = _pick(items, (RESONANCE_TAB_TARGET,), min_conf=0.5, region=region)
        if not tab:
            _record_failure(logger, "共鸣商店-页签", "未找到「静谧水滴兑换」页签", hwnd, items)
            return False
        _click(tab["center"])
        logger.info("[无限暖暖·共鸣商店] 点击「静谧水滴兑换」@ %s", tab["center"])
        if not _sleep(1.2, stop_check):
            return False
        page = _wait_for(logger, hwnd, _serene_page_guard, timeout=5.0, stop_check=stop_check)
        if page:
            logger.info("[无限暖暖·共鸣商店] 已确认静谧水滴页：静谧独占=%s，澎湃独占=无",
                        sorted(_page_fingerprint(page)[0]))
            return True
    last = _ocr_full(logger, hwnd)
    logger.error("[无限暖暖·共鸣商店] 点击后仍未切到静谧水滴页：静谧独占=%s 澎湃独占=%s",
                 sorted(_page_fingerprint(last)[0]), sorted(_page_fingerprint(last)[1]))
    _record_failure(logger, "共鸣商店-页签", "点击后仍未切到「静谧水滴兑换」", hwnd)
    return False


def _run_resonance_shop(logger: logging.Logger, hwnd: int, stop_check=None) -> str:
    """主界面（H 或顶栏商城图标）→ 商城 → 左列滚动找共鸣商店 → 静谧水滴兑换 → 换抽卡道具（每月）。"""
    plan = load_resonance_shop_plan(logger)
    if not plan.get("enabled"):
        return "共鸣商店已关闭"
    if not plan["items"]:
        return "共鸣商店清单为空（待定）"
    if _monthly_done(logger, RESONANCE_META_KEY):
        logger.info("[无限暖暖·共鸣商店] 本月已兑换，跳过")
        return "本月共鸣商店已完成"
    if _stop(stop_check):
        return "用户停止"

    if not _open_shop(logger, hwnd, stop_check=stop_check):
        _record_failure(logger, "共鸣商店-商城", "按 H / 点顶栏商城图标后仍未进入商城", hwnd)
        return "商城未打开（按 H 与顶栏图标均无效，已记录）"
    entry = _find_resonance_entry(logger, hwnd, stop_check=stop_check)
    if not entry:
        _record_failure(logger, "共鸣商店-入口", "左列滚动后未找到「共鸣商店」", hwnd)
        return "未找到「共鸣商店」入口"
    rect = _window_rect(hwnd)
    point = _resonance_entry_point(entry, rect) if rect else tuple(entry["center"])
    _click(point)
    logger.info("[无限暖暖·共鸣商店] 点击「共鸣商店」圆形图标 @ %s（文字中心 %s 上方）",
                point, entry["center"])
    if not _sleep(1.2, stop_check):
        return '用户停止'
    page = _wait_for(logger, hwnd, _is_resonance_page, timeout=8.0, stop_check=stop_check)
    if not page:
        _record_failure(logger, "共鸣商店-页面", "未进入共鸣商店", hwnd)
        return "未进入共鸣商店"
    if not _select_serene_tab(logger, hwnd, stop_check=stop_check):
        return "未确认「静谧水滴兑换」页签，未购买"
    # 二次复核（对齐绝区零/原神 forbidden_texts）：切页成功到点第一件商品之间
    # 可能还有切页动画、浮层或上一屏残留，再取一次 OCR 走同一双向闸。
    recheck = _ocr_full(logger, hwnd)
    serene, surge = _page_fingerprint(recheck)
    if not _serene_page_guard(recheck):
        logger.error("[无限暖暖·共鸣商店] 购买前货币复核未通过：静谧独占=%s 澎湃独占=%s，"
                     "拒绝购买", sorted(serene), sorted(surge))
        _record_failure(logger, "共鸣商店-货币复核",
                        f"购买前页签复核未通过：静谧独占={sorted(serene)} "
                        f"澎湃独占={sorted(surge)}", hwnd, recheck)
        return "购买前货币复核未通过（未购买）"
    logger.info("[无限暖暖·共鸣商店] 购买前货币复核通过：静谧独占=%s",
                sorted(serene))
    return _buy_plan_items(
        logger,
        hwnd,
        plan,
        stop_check,
        SHOP_GRID_REGION,
        RESONANCE_META_KEY,
        "共鸣商店",
        scroll_fn=_make_grid_scroller(logger, hwnd, stop_check),
        max_scrolls=SHOP_GRID_SCROLL_MAX,
    )
