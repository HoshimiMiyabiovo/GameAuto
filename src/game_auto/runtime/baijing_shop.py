"""白荆回廊有猫零售 · 每周「俱乐部商店」全量购买（2026-10-18 视觉版）。

替代已删除的固定坐标序列（白荆回廊-每周商店购买.json：34 步盲点，录于 1.0.2.1082，
坐标写死只买固定几件，UI 一改版就整段失效；而且回放不校验是否真买到，曾把失败写成
「本周已完成」锁死整周，2026-12-05 移除）。商店每周刷新，漏买要等下一周。

流程（起点：主界面，与每日免费礼包共用同一套零售页导航）：
  1. 主界面底栏「有猫零售」（_open_retail_shop）
  2. 左侧功能列「俱乐部商店」
  3. 反复扫描商品网格，找出所有价格按钮（¥数字 / 免费 / 兑换）→ 逐个点开
     → 购买弹窗先点「最大」把数量拉满（+ 号右侧蓝色双箭头）
     → 点「购买」→ 等弹窗关闭 → 重新扫描
     （买过的卡片不再有价格按钮，扫不到新目标即视为全部买完）
  4. 返回主界面

识别策略：
  - 价格按钮不写死坐标，按「文本像价格」+「落在商品网格区域」筛当前屏可见卡片；
    卡片图里的数字（如道具数量 10/40/1000）同样像价格，点开也只是打开该商品的
    购买弹窗，方向上仍然是想买的东西，最坏是空点一次，不会误购。
  - 排除「已购买 / 已售罄 / 剩余0件」等已买标记。
  - 商品名取按钮正上方同列最近的一条非价格文本，仅用于日志与去重签名。
  - 全程不写死绝对坐标，点击坐标一律来自当前帧 OCR 结果。
  - 若商品网格需要翻页/滚动购买，本流程只覆盖当前可见区域，会在日志里提示
    可见目标数，便于判断是否需要补翻页逻辑。

进度记录：由 baijing_flow._maybe_run_weekly 统一写 daily_progress
（task_key=weekly，name=每周商店购买），extra 带 items/visible_targets。
"""

import logging
import re
from typing import Dict, List, Optional, Tuple

import pyautogui

from .baijing_common import (
    _abs_region,
    _capture_daily_list_snapshot,
    _click_ratio,
    _dismiss_overlay,
    _ensure_window,
    _ocr_best_match,
    _stopped,
    _wait_page_markers,
    read_dialog_total,
)
from .baijing_core import _focus_game_window, _window_region, detect_baijing_main_ui
from .baijing_retail import (
    SHOP_BUY_FALLBACK,
    SHOP_DIALOG_BUY_REGION,
    SHOP_DIALOG_BUY_TEXTS,
    SHOP_DIALOG_MARKERS,
    SHOP_DIALOG_REGION,
    SHOP_MAX_QTY_FALLBACK,
    _leave_retail_shop,
    _open_retail_shop,
    _wait_purchase_settled,
)
from .foreground_flow_runner import _pyautogui_click_guarded
from .ocr_click_tester import _normalize_text, ocr_window_content


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

# 左侧功能列「俱乐部商店」（实测左列自上而下：…家具兑换 0.766 / 俱乐部商店 0.834 /
# 自游盒子 0.902）。限定 fy 0.72~0.98 避开「家具兑换」。
CLUB_ENTRY_TEXTS = ("俱乐部商店", "俱乐部")
CLUB_ENTRY_REGION = (0.0, 0.72, 0.20, 0.98)
# 商品网格区域（排除顶栏资源数字与左侧功能列）
CLUB_GRID_REGION = (0.18, 0.18, 1.00, 0.95)
# 商品名相对价格按钮的位置：同列（±CLUB_NAME_DX 窗宽）、上方（CLUB_NAME_DY 窗高内）
CLUB_NAME_DX = 0.06
CLUB_NAME_DY = 0.22
# 名字候选要排除的文本（价格/已购/剩余/弹窗字样都不算商品名）
CLUB_NAME_EXCLUDE = ("已购买", "已售罄", "已领完", "剩余", "免费", "兑换", "购买", "合计", "内容")
# 已买/售罄标记
CLUB_SOLD_OUT_TEXTS = ("已购买", "已售罄", "已领完", "剩余0件", "售罄")
# 价格按钮文案（¥648 / ￥6 / 198 / 免费 / 兑换）
CLUB_FREE_TEXTS = ("免费", "兑换")
CLUB_PRICE_RE = re.compile(r"^[¥￥]?\d{1,6}$")
# 单轮最多尝试的商品数 / 最多重跑几轮（防止布局异常时无限点）
CLUB_MAX_TARGETS = 24
CLUB_MAX_ATTEMPTS = 2
# 商店页快照前缀（落 artifacts/baijing_verify/ 便于核对导航与商品数）
CLUB_SNAPSHOT_PREFIX = "club_store"
# 顶栏资源数值带（截图：95,210 / 64 两个数字，客服按钮在更右侧）。俱乐部商店扣的是
# 左边那个资源，但图标无文字，取带内全部数字做购买前后差值，任一格减少即算扣款成功。
CLUB_CURRENCY_REGION = (0.68, 0.0, 0.98, 0.07)
# 商品卡上的库存标签「剩余N件」
CLUB_REMAINING_RE = re.compile(r"剩余\s*(\d+)\s*件")


def _is_sold_out(tnorm: str) -> bool:
    return any(k in tnorm for k in CLUB_SOLD_OUT_TEXTS)


def _is_price_like(tnorm: str) -> bool:
    return tnorm in CLUB_FREE_TEXTS or bool(CLUB_PRICE_RE.match(tnorm))


def _parse_shop_int(text: str) -> Optional[int]:
    """'95,210' / '¥648' → 整数；含字母或为空返回 None（OCR 把 O 读成 0 这类不猜）。"""
    t = _normalize_text(text).replace(",", "").lstrip("¥￥")
    if not t or not t.isdigit():
        return None
    return int(t)


def _target_price(target: Dict) -> Optional[int]:
    """价格按钮文案 → 单价；「免费 / 兑换」返回 None（不按金额校验）。"""
    m = re.search(r"(\d{1,6})", str(target.get("text") or ""))
    return int(m.group(1)) if m else None


def _read_shop_state(  # noqa: C901
    logger: logging.Logger, hwnd, target: Optional[Dict] = None
) -> Dict:
    """OCR 一帧，取顶栏货币数值与目标卡「剩余N件」/已购标记，供成交前后比对。"""
    state: Dict = {"currency": [], "remaining": None, "sold": False}
    try:
        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - 取证失败不能打断购买主流程
        logger.debug('[白荆回廊·俱乐部商店] 成交取证 OCR 失败: %s', exc)
        return state
    cur_abs = _abs_region(hwnd, CLUB_CURRENCY_REGION)
    if cur_abs:
        ax0, ay0, aw, ah = cur_abs
        values: List[Tuple[int, int]] = []
        for r in results:
            try:
                conf = float(r.get("confidence") or 0.0)
                center = r.get("center")
            except Exception:
                continue
            if conf < 0.5 or not center:
                continue
            cx, cy = int(center[0]), int(center[1])
            if not (ax0 <= cx <= ax0 + aw and ay0 <= cy <= ay0 + ah):
                continue
            val = _parse_shop_int(str(r.get("text") or ""))
            if val is None or val <= 0:
                continue
            values.append((cx, val))
        values.sort()
        state["currency"] = [v for _, v in values]
    if target and target.get("center"):
        cx, cy = target["center"]
        _left, _top, ww, wh = _window_region(hwnd) or (0, 0, 1, 1)
        best = None
        for r in results:
            try:
                conf = float(r.get("confidence") or 0.0)
                center = r.get("center")
            except Exception:
                continue
            if conf < 0.5 or not center:
                continue
            x, y = int(center[0]), int(center[1])
            if abs(x - cx) > 0.09 * ww or not (-0.26 * wh <= y - cy <= 0.06 * wh):
                continue
            m = CLUB_REMAINING_RE.search(_normalize_text(str(r.get("text") or "")))
            if not m:
                continue
            dist = abs(x - cx) + abs(y - cy)
            if best is None or dist < best[0]:
                best = (dist, int(m.group(1)))
        if best is not None:
            state["remaining"] = best[1]
        for r in results:
            try:
                conf = float(r.get("confidence") or 0.0)
                center = r.get("center")
            except Exception:
                continue
            if conf < 0.5 or not center:
                continue
            x, y = int(center[0]), int(center[1])
            if abs(x - cx) > 0.10 * ww or not (-0.26 * wh <= y - cy <= 0.10 * wh):
                continue
            if _is_sold_out(_normalize_text(str(r.get("text") or ""))):
                state["sold"] = True
                break
    return state


def _verify_purchase(
    logger: logging.Logger, hwnd, target: Dict, before: Dict
) -> str:
    """购买后置校验：货币扣减 / 剩余件数减少 / 卡片变已购，任一成立才算成交。

    返回 "currency" / "remaining" / "sold_out" / ""（未验证到成交）。
    """
    after = _read_shop_state(logger, hwnd, target)
    price = _target_price(target)
    need = max(1, int((price or 0) * 0.9))
    # 货币：按顶栏从左到右的槽位逐格比对（95,210 / 64 两格），长度不一致说明 OCR
    # 少读了一格，槽位会错位——宁可放弃这条证据，交给剩余件数/已购标记兜底，
    # 也不能拿「大额货币 vs 小额晶体」交叉相减造出假成交。
    bc = before.get("currency") or []
    ac = after.get("currency") or []
    if len(bc) == len(ac) and bc:
        for b, a in zip(bc, ac, strict=False):
            if b - a >= need:
                logger.info(
                    '[白荆回廊·俱乐部商店] 成交校验通过（货币 %s → %s，单价 %s）', b, a, price
                )
                return "currency"
    rb, ra = before.get("remaining"), after.get("remaining")
    if rb is not None and ra is not None and ra < rb:
        logger.info('[白荆回廊·俱乐部商店] 成交校验通过（剩余 %s 件 → %s 件）', rb, ra)
        return "remaining"
    if after.get("sold") and not before.get("sold"):
        logger.info("[白荆回廊·俱乐部商店] 成交校验通过（卡片已变已购买/售罄）")
        return "sold_out"
    logger.warning(
        '[白荆回廊·俱乐部商店] 成交校验未通过：货币 %s→%s，剩余 %s→%s，已购标记 %s→%s',
        before.get('currency'),
        after.get('currency'),
        rb,
        ra,
        before.get('sold'),
        after.get('sold'),
    )
    return ""


def _nearest_item_name(results: List[Dict], center: Tuple[int, int], win_region) -> str:
    """价格按钮正上方同列最近的非价格文本 = 商品名（仅用于日志/去重）。"""
    if not win_region:
        return ""
    left, top, width, height = win_region
    cx, cy = center
    best = ""
    best_y = -1
    for r in results:
        try:
            conf = float(r.get("confidence") or 0.0)
            c = r.get("center")
        except Exception:
            continue
        if conf < 0.5 or not c:
            continue
        x, y = int(c[0]), int(c[1])
        if not (left <= x <= left + width and top <= y <= top + height):
            continue
        if not (cx - CLUB_NAME_DX * width <= x <= cx + CLUB_NAME_DX * width):
            continue
        if not (cy - CLUB_NAME_DY * height <= y <= cy - 0.015 * height):
            continue
        tnorm = _normalize_text(str(r.get("text") or ""))
        if not tnorm or _is_price_like(tnorm) or _is_sold_out(tnorm):
            continue
        if any(k in tnorm for k in CLUB_NAME_EXCLUDE):
            continue
        if y > best_y:
            best, best_y = tnorm, y
    return best


def _collect_buy_targets(logger: logging.Logger, hwnd) -> List[Dict]:
    """扫描当前帧，返回所有「像价格按钮」的商品卡目标（行优先排序）。"""
    results = ocr_window_content(logger, hwnd=hwnd)
    if not results:
        return []
    abs_region = _abs_region(hwnd, CLUB_GRID_REGION)
    win_region = _window_region(hwnd)
    targets: List[Dict] = []
    for r in results:
        try:
            conf = float(r.get("confidence") or 0.0)
            center = r.get("center")
        except Exception:
            continue
        if conf < 0.5 or not center:
            continue
        cx, cy = int(center[0]), int(center[1])
        if abs_region:
            ax0, ay0, aw, ah = abs_region
            if not (ax0 <= cx <= ax0 + aw and ay0 <= cy <= ay0 + ah):
                continue
        tnorm = _normalize_text(str(r.get("text") or ""))
        if not tnorm or _is_sold_out(tnorm) or not _is_price_like(tnorm):
            continue
        targets.append({"text": tnorm, "center": (cx, cy), "conf": conf})
    for t in targets:
        t["name"] = _nearest_item_name(results, t["center"], win_region)
    targets.sort(key=lambda t: (t["center"][1], t["center"][0]))
    for t in targets:
        sig = t["name"] or f"{t['text']}@{t['center'][0] // 60},{t['center'][1] // 60}"
        t["sig"] = sig
        logger.info(
            '[白荆回廊·俱乐部商店] 候选商品 %s 价格 %r @ %s', t['name'] or '(无名)', t['text'], t['center']
        )
    return targets


def _buy_one_target(logger: logging.Logger, hwnd, target: Dict, stop_check=None) -> str:
    """点开一个商品 → 弹窗点「最大」拉满数量 → 点「购买」→ 成交后置校验。

    返回 "purchased"（校验到真买到）/ "no_dialog"（点到的不是可交互卡片，多半是
    卡面装饰数字）/ "unconfirmed"（弹窗没关，没结算）/ "unverified"（弹窗关了但
    货币没扣、剩余没减、卡片没变已购——不能算成交）。
    """
    before = _read_shop_state(logger, hwnd, target)
    _pyautogui_click_guarded(*target["center"])
    logger.info(
        '[白荆回廊·俱乐部商店] 点击 %s 价格按钮 @ %s', target['name'] or '(无名)', target['center']
    )
    if not _wait_page_markers(
        logger,
        hwnd,
        SHOP_DIALOG_MARKERS,
        timeout=6.0,
        stop_check=stop_check,
        frac_region=SHOP_DIALOG_REGION,
    ):
        # 卡片图里的数字等点不中卡片时会走到这里：不算失败，跳过该目标继续
        logger.warning("[白荆回廊·俱乐部商店] 点击后未出现购买弹窗（可能点到卡片图内非交互元素）")
        _dismiss_overlay(logger, hwnd)
        return "no_dialog"
    # 弹窗已出现 → 先把购买数量设为「最大」（+ 号右侧蓝色双箭头图标，无文字可 OCR，
    # 按弹窗固定比例点）。不点这一步每次都只买 1 件（2026-10-20 实测）。
    # 这是本模块唯一保留的无文字比例点击：它在**已用页面特征确认过的弹窗**里，
    # 且点完立刻比对「合计」金额验证是否真生效——没生效就写进日志与 detail，
    # 让"只买 1 件"变成可见事实而不是运气（2026-12-02 口径：盲点必须可证伪）。
    total_before = read_dialog_total(logger, hwnd)
    _click_ratio(logger, hwnd, SHOP_MAX_QTY_FALLBACK, "「最大」数量按钮")
    if not _sleep(0.4, stop_check):
        return 'unconfirmed'
    total_after = read_dialog_total(logger, hwnd)
    if total_before is not None and total_after is not None:
        if total_after > total_before:
            logger.info('[白荆回廊·俱乐部商店] 「最大」已生效：合计 %s → %s', total_before, total_after)
        elif total_after == total_before:
            logger.warning(
                '[白荆回廊·俱乐部商店] 点「最大」后合计仍是 %s，未生效（本件按 1 件买）——该按钮位置可能已随版本变化，需要重新定标',
                total_after,
            )
    hit = _ocr_best_match(
        logger, SHOP_DIALOG_BUY_TEXTS, hwnd, frac_region=SHOP_DIALOG_BUY_REGION, min_conf=0.55
    )
    if hit:
        _pyautogui_click_guarded(*hit["center"])
        logger.info('[白荆回廊·俱乐部商店] 点击「购买」@ %s', hit['center'])
    else:
        _click_ratio(logger, hwnd, SHOP_BUY_FALLBACK, "「购买」（比例兜底）")
    state = _wait_purchase_settled(logger, hwnd, timeout=12.0, stop_check=stop_check)
    _dismiss_overlay(logger, hwnd)
    if state != "purchased":
        return "unconfirmed"
    # 弹窗关闭只是「操作完成」，不等于「买到」：再用货币差值 / 剩余件数 / 已购标记
    # 做一次独立校验（2026-12-05 加），校验不过就不计入成交。
    method = _verify_purchase(logger, hwnd, target, before)
    if not method:
        return "unverified"
    target["verified_by"] = method
    return "purchased"


def _open_club_store(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """进零售页 → 左侧「俱乐部商店」。"""
    if not _open_retail_shop(logger, hwnd, stop_check=stop_check):
        logger.warning("[白荆回廊·俱乐部商店] 未打开零售页")
        return False
    entry = _ocr_best_match(
        logger, CLUB_ENTRY_TEXTS, hwnd, frac_region=CLUB_ENTRY_REGION, min_conf=0.55
    )
    if entry:
        _pyautogui_click_guarded(*entry["center"])
        logger.info('[白荆回廊·俱乐部商店] 点击「俱乐部商店」@ %s', entry['center'])
    else:
        logger.warning("[白荆回廊·俱乐部商店] 左列未找到「俱乐部商店」")
        return False
    # 「俱乐部商店」这四个字在整个商店页都在（左侧功能列），只能当「已进商店页」的
    # 弱标志；真正确认靠后面能否扫到商品卡片。
    return _sleep(2.0, stop_check)


def buy_club_store_all(logger: logging.Logger, hwnd, stop_check=None) -> Dict:  # noqa: C901
    """俱乐部商店全量购买（每周刷新）。返回结果字典。

    {"status": success|already|failed|skipped, "purchased": n,
     "items": [商品名...], "visible_targets": 首轮可见目标数, "detail": str}
    """
    result: Dict = {
        "status": "skipped",
        "purchased": 0,
        "items": [],
        "visible_targets": 0,
        "detail": "",
        "attempts": 0,
        "verified_by": [],
    }
    if _stopped(stop_check):
        result["detail"] = "用户停止"
        return result
    hwnd = _ensure_window(logger, hwnd)
    if not hwnd:
        result.update(status="failed", detail="未找到游戏窗口")
        return result
    is_main, evidence = detect_baijing_main_ui(logger, hwnd, budget_sec=3.0)
    if not is_main and not _stopped(stop_check):
        # 口径：不知道页面到哪了先 ESC 退一层再判
        _focus_game_window(logger, hwnd)
        pyautogui.press("escape")
        if not _sleep(1.5, stop_check):
            result['detail'] = '用户停止'
            return result
        is_main, evidence = detect_baijing_main_ui(logger, hwnd, budget_sec=3.0)
    if not is_main:
        result.update(status="skipped", detail=f"未处于主界面（证据: {evidence}）")
        logger.warning('[白荆回廊·俱乐部商店] %s，本次跳过', result['detail'])
        return result

    tried = set()
    saw_dialog = False
    for attempt in range(1, CLUB_MAX_ATTEMPTS + 1):
        if _stopped(stop_check):
            result["detail"] = "用户停止"
            return result
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            result.update(status="failed", detail="游戏窗口丢失")
            return result
        result["attempts"] = attempt
        if not _open_club_store(logger, hwnd, stop_check=stop_check):
            _leave_retail_shop(logger, hwnd, stop_check=stop_check)
            if not _sleep(1.5, stop_check):
                result['detail'] = '用户停止'
                return result
            continue
        _capture_daily_list_snapshot(logger, hwnd, prefix=CLUB_SNAPSHOT_PREFIX)
        for step in range(1, CLUB_MAX_TARGETS + 1):
            if _stopped(stop_check):
                result["detail"] = "用户停止"
                return result
            hwnd = _ensure_window(logger, hwnd)
            if not hwnd:
                result.update(status="failed", detail="游戏窗口丢失")
                return result
            targets = _collect_buy_targets(logger, hwnd)
            if attempt == 1 and step == 1:
                result["visible_targets"] = len(targets)
            pending = [t for t in targets if t["sig"] not in tried]
            if not pending:
                break
            target = pending[0]
            tried.add(target["sig"])
            name = target["name"] or target["text"]
            state = _buy_one_target(logger, hwnd, target, stop_check=stop_check)
            if state == "purchased":
                result["purchased"] += 1
                result["items"].append(name)
                result.setdefault("verified_by", []).append(
                    f"{name}:{target.get('verified_by') or '?'}"
                )
                logger.info(
                    '[白荆回廊·俱乐部商店] 已购买 %s（%s 件）', name, result['purchased']
                )
            elif state == "no_dialog":
                logger.info('[白荆回廊·俱乐部商店] %s 非可交互卡片，跳过', name)
            elif state == "unverified":
                logger.warning(
                    '[白荆回廊·俱乐部商店] %s 点了购买但未验证到成交（货币/剩余/已购均无变化），不计入', name
                )
            else:
                logger.warning('[白荆回廊·俱乐部商店] %s 未能确认购买，跳过', name)
            saw_dialog = saw_dialog or state != "no_dialog"
        back_ok = _leave_retail_shop(logger, hwnd, stop_check=stop_check)
        logger.info(
            '[白荆回廊·俱乐部商店] 第 %s/%s 轮结束：本轮后累计购买 %s 件，回主界面=%s',
            attempt,
            CLUB_MAX_ATTEMPTS,
            result['purchased'],
            back_ok,
        )
        if result["purchased"] or back_ok:
            break
        if not _sleep(1.5, stop_check):
            result['detail'] = '用户停止'
            return result

    if result["purchased"]:
        result.update(
            status="success",
            detail=(
                f"已购买 {result['purchased']} 件（首屏可见 {result['visible_targets']} 个目标）："
                + "、".join(result["items"][:12])
            ),
        )
    elif not saw_dialog:
        result.update(status="already", detail="未扫到可购买商品（本周应已买完或页面未加载）")
    else:
        result.update(status="failed", detail="扫到商品但均未验证到成交（货币/剩余/已购无变化）")
    logger.info('[白荆回廊·俱乐部商店] 结果 %s：%s', result['status'], result['detail'])
    return result


def run_club_store_weekly(logger: logging.Logger, hwnd=None, stop_check=None) -> Dict:
    """周常入口包装：供 baijing_flow._maybe_run_weekly 调用（内部自兜异常）。"""
    try:
        return buy_club_store_all(logger, hwnd, stop_check=stop_check)
    except Exception as e:  # noqa: BLE001 - 周常兜底不能把一条龙炸掉
        logger.warning('[白荆回廊·俱乐部商店] 视觉购买异常: %s', e, exc_info=True)
        return {"status": "failed", "purchased": 0, "items": [], "visible_targets": 0,
                "detail": f"异常: {e}", "attempts": 0}
