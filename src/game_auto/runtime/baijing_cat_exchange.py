"""白荆回廊 · 有猫零售「有猫兑换」每月购买（2026-10-25 新增）。

背景：2026-10-25 实测发现「有猫零售 → 有猫兑换」页每月刷新，可以每月买点小东西；
但**具体买什么当月还没定**，所以购买清单走配置
（app_config.json → `baijing.cat_exchange.items`），清单为空时本流程只报「待配置」，
绝不乱买东西、绝不报假成功（对齐 AGENTS「optional/跳过不得报成功」铁律）。

几何定标（2026-10-25 截图实跑 OCR，参考图
artifacts/ref_baijing_cat_exchange_20261025.png，1919x1079）：
  - 左列入口**按文字定位**，不写死坐标（2026-12-02 改，见
    `baijing_common._resolve_column_entry`）：命中「有猫兑换」即点它自己，漏识才按
    具名邻居行距推算。原先的 fy 0.44~0.53 窄带 + (0.105,0.489) 兜底点在 11-26 更新
    撤掉列首「有猫推荐」、整列上移一行后双双踩空（有猫兑换实际到了 fy 0.421，
    兜底点落到了「特级商店」），12 月购买因此落空
  - 顶部页签行 frac y = 0.200：小猫礼品 0.272 / 大猫兑换 0.403 / 橘猫尊享 0.534 /
    活动拾遗 0.664 / 动态立绘 0.795（x frac）
  - 商品名行 frac y = 0.483（第一行）/ 0.795（第二行），
    五列 x frac = 0.280 / 0.433 / 0.587 / 0.741 / 0.895
  - 价格数字行在名下方 0.035 窗高，数字中心比名中心右移约 0.013 窗宽
    （实测：秘银拓片 12 @+26、无错回环 160 @+24、海隅点数 12 @+23、单向介点 15 @+26）
  - **价格数字 OCR 召回约 60%**（个位价 6/6/6/6 全部漏检）→ 定位主锚是「商品名」，
    价格只用于预算校验，取不到价格就不买（宁可漏买不可超支）

配置格式（app_config.json）：
    "baijing": {
      "cat_exchange": {
        "enabled": true,
        "tab": "小猫礼品",
        "items": [
          {"name": "同调线索", "qty": 5},
          {"name": "一刹闪回", "qty": 5},
          {"name": "心迹", "qty": 1}
        ]
      }
    }
  - items 支持字符串（"心迹"）或对象（上面那种）
  - qty = 一项买几件（默认 1）。逐件走「点商品→购买」，每件都有购买弹窗确认；
    库存不够会停在「剩余0件」，差额记进 shortfall（部分买到仍算 success，detail 写清）
  - max_price = 单次购买弹窗的**总价**上限（有猫）；设了但读不到合计金额 → 不买（诚实失败）
  - max_qty = 点「最大」一次买满剩余库存：**本页签从未定标、按钮又没有文字，一律拒绝盲点**
    （配置里写了 max_qty 直接失败取证并返回 max_unsupported，请改用 qty 逐件买）
"""

import difflib
import logging
import re
import time
from typing import Dict, List, Optional, Tuple

import pyautogui

from .baijing_daily import (
    SHOP_BUY_FALLBACK,
    SHOP_DIALOG_BUY_REGION,
    SHOP_DIALOG_BUY_TEXTS,
    SHOP_DIALOG_MARKERS,
    SHOP_DIALOG_REGION,
    _click_ratio,
    _dismiss_overlay,
    _ensure_window,
    _leave_retail_shop,
    _ocr_best_match,
    _open_retail_shop,
    _stopped,
    _wait_page_markers,
    _wait_purchase_settled,
)
from .baijing_common import (
    _abs_region,
    _capture_daily_list_snapshot,
    _record_step_failure,
    _resolve_column_entry,
    _same_click_target,
    _scene_results,
    read_dialog_total,
)
from .baijing_flow import _focus_game_window, _window_region, detect_baijing_main_ui
from .foreground_flow_runner import _pyautogui_click_guarded
from .ocr_click_tester import _normalize_text, ocr_window_content


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

# ── 左列入口 ────────────────────────────────────────────────────────
# 只做文字匹配，不给绝对坐标：入口在第几行由 _resolve_column_entry 现算
CAT_EXCHANGE_ENTRY_TEXTS = ("有猫兑换",)

# ── 顶部页签 ────────────────────────────────────────────────────────
CAT_TAB_TEXTS = ("小猫礼品", "大猫兑换", "橘猫尊享", "活动拾遗", "动态立绘")
CAT_TAB_REGION = (0.20, 0.18, 0.90, 0.24)      # 页签行 frac y ≈ 0.200
# 页面标志：这两个页签只在「有猫兑换」页出现（别的零售页没有）
CAT_PAGE_MARKERS = ("大猫兑换", "橘猫尊享")

# ── 商品网格 ────────────────────────────────────────────────────────
# 排除顶栏资源数字（y<0.16）、左列功能区（x<0.18）、页签行（y<0.24）
CAT_GRID_REGION = (0.18, 0.24, 1.00, 0.95)
CAT_PRICE_DY = 0.035        # 价格数字中心在商品名中心下方多少窗高
CAT_PRICE_DX = 0.013        # 价格数字中心比商品名中心右移多少窗宽
CAT_PRICE_BAND_DY = 0.050   # 价格数字搜索窗（名下方）
CAT_PRICE_BAND_DX = 0.070   # 价格数字搜索窗（同列）

CAT_SOLD_OUT_TEXTS = ("剩余0件", "已售罄", "已购买", "已领完")
CAT_NAME_MIN_CONF = 0.45    # 商品名 OCR 置信度下限（实测「卷礁」只有 0.51）
CAT_FUZZY_MIN_RATIO = 0.85  # 名称模糊匹配下限（exact 优先）
CAT_FUZZY_MARGIN = 0.05     # 与次优候选的最小差距（避免两个候选都像）

# 价格文本：纯数字/逗号（排除 "剩余5件"、"x4,000"、"2.5折" 这类）
_PRICE_TEXT_RE = re.compile(r"^[\d,]{1,9}$")


def _parse_price(text: str) -> Optional[int]:
    """'1,427' → 1427；'40[160]' → 40；非价格文本 → None。"""
    tnorm = _normalize_text(str(text or "")).replace(",", "")
    if not tnorm or not tnorm.isdigit():
        return None
    try:
        return int(tnorm)
    except ValueError:
        return None


def load_cat_exchange_plan(logger: logging.Logger) -> Dict:
    """读 app_config.json → baijing.cat_exchange，返回规范化后的购买计划。

    返回 {"enabled": bool, "tab": str, "items": [{"name","qty","max_price","max_qty","tab"}]}
    qty 缺省/非法/<1 一律按 1 处理；读不到配置时返回空清单（调用方据此跳过，绝不猜着买）。
    """
    plan: Dict = {"enabled": True, "tab": "", "items": []}
    try:
        from ..settings import manager as _cfg_manager

        cfg = _cfg_manager.load(force=True) or {}
        section = (cfg.get("baijing") or {}).get("cat_exchange") or {}
    except Exception as e:  # noqa: BLE001 - 配置读失败只降级，不炸一条龙
        logger.warning('[白荆回廊·有猫兑换] 读取配置失败（按空清单处理）: %s', e)
        return plan

    plan["enabled"] = bool(section.get("enabled", True))
    plan["tab"] = str(section.get("tab") or "").strip()
    raw_items = section.get("items") or []
    if not isinstance(raw_items, list):
        logger.warning("[白荆回廊·有猫兑换] 配置 items 不是列表，按空清单处理")
        raw_items = []
    for raw in raw_items:
        if isinstance(raw, str):
            raw = {"name": raw}
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        max_price = raw.get("max_price")
        try:
            max_price = int(max_price) if max_price not in (None, "") else None
        except (TypeError, ValueError):
            max_price = None
        try:
            qty = int(raw.get("qty", 1))
        except (TypeError, ValueError):
            qty = 1
        if qty < 1:
            qty = 1
        plan["items"].append(
            {
                "name": name,
                "qty": qty,
                "max_price": max_price,
                "max_qty": bool(raw.get("max_qty", False)),
                "tab": str(raw.get("tab") or plan["tab"] or "").strip(),
            }
        )
    logger.info(
        f"[白荆回廊·有猫兑换] 购买清单载入 {len(plan['items'])} 项"
        + (
            "："
            + "、".join(
                f"{i['name']}×{i['qty']}" if i["qty"] > 1 else i["name"] for i in plan["items"]
            )
            if plan["items"]
            else "（空清单，待定）"
        )
    )
    return plan


def _find_name_match(results: List[Dict], target: str, abs_grid) -> Optional[Dict]:
    """在商品网格里按名称找商品卡：精确优先，其次模糊（需唯一）。"""
    tnorm_target = _normalize_text(target)
    if not tnorm_target:
        return None
    exact: List[Dict] = []
    fuzzy: List[Tuple[float, Dict]] = []
    for r in results:
        try:
            conf = float(r.get("confidence") or 0.0)
            center = r.get("center")
        except Exception:
            continue
        if conf < CAT_NAME_MIN_CONF or not center:
            continue
        if abs_grid:
            ax0, ay0, aw, ah = abs_grid
            if not (ax0 <= center[0] <= ax0 + aw and ay0 <= center[1] <= ay0 + ah):
                continue
        tnorm = _normalize_text(str(r.get("text") or ""))
        if not tnorm:
            continue
        if tnorm == tnorm_target:
            exact.append(r)
        else:
            ratio = difflib.SequenceMatcher(None, tnorm_target, tnorm).ratio()
            if ratio >= CAT_FUZZY_MIN_RATIO:
                fuzzy.append((ratio, r))
    if exact:
        return max(exact, key=lambda r: float(r.get("confidence") or 0.0))
    if not fuzzy:
        return None
    fuzzy.sort(key=lambda x: x[0], reverse=True)
    if len(fuzzy) > 1 and (fuzzy[0][0] - fuzzy[1][0]) < CAT_FUZZY_MARGIN:
        return None  # 两个候选都像 → 宁可不买
    return fuzzy[0][1]


def _find_price_hit(results: List[Dict], name_center: Tuple[int, int], win_region) -> Optional[Dict]:
    """在商品名下方找价格数字（读不到返回 None，调用方走比例兜底）。"""
    if not win_region:
        return None
    left, top, width, height = win_region
    nx, ny = name_center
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
        if not (left <= x <= left + width and top <= y <= top + height):
            continue
        if not _PRICE_TEXT_RE.match(_normalize_text(str(r.get("text") or ""))):
            continue
        dx = (x - nx) / float(width)
        dy = (y - ny) / float(height)
        if -CAT_PRICE_BAND_DX <= dx <= CAT_PRICE_BAND_DX and 0.005 <= dy <= CAT_PRICE_BAND_DY:
            if best is None or conf > float(best.get("confidence") or 0.0):
                best = r
    return best


def _find_sold_out_near(results: List[Dict], name_center: Tuple[int, int], win_region) -> Optional[str]:
    """商品名正上方（卡片图底部角标）若有「剩余0件/已售罄」→ 该商品已买完/不可买。"""
    if not win_region:
        return None
    left, top, width, height = win_region
    nx, ny = name_center
    for r in results:
        tnorm = _normalize_text(str(r.get("text") or ""))
        if not any(k in tnorm for k in CAT_SOLD_OUT_TEXTS):
            continue
        center = r.get("center")
        if not center:
            continue
        x, y = int(center[0]), int(center[1])
        if not (left <= x <= left + width and top <= y <= top + height):
            continue
        if abs(x - nx) <= CAT_PRICE_BAND_DX * width and -0.09 * height <= (y - ny) <= 0.02 * height:
            return str(r.get("text") or "")
    return None


def open_cat_exchange(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """进「有猫零售」→ 左列「有猫兑换」，并确认已切到该页（页签行出现）。

    入口按文字定位：命中就用命中点，漏识才按具名邻居的行距推算（见
    `_resolve_column_entry`）。点完页面标记没出现就再取一帧重定位——零售子页
    共用同一条左列，上一轮点错行时这一轮能自己纠回来；两轮坐标相同则不再重复点。
    任何一级都定不出来就直接失败并落当帧证据，不点写死坐标赌一把。
    """
    if not _open_retail_shop(logger, hwnd, stop_check=stop_check):
        logger.warning("[白荆回廊·有猫兑换] 未打开零售页")
        return False
    clicked: Optional[Tuple[int, int]] = None
    last_results: List[Dict] = []
    last_detail = "未尝试点击"
    for attempt in (1, 2):
        if _stopped(stop_check):
            return False
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            logger.warning("[白荆回廊·有猫兑换] 窗口丢失，放弃进入有猫兑换页")
            return False
        results = _scene_results(logger, hwnd)
        last_results = results
        got = _resolve_column_entry(logger, hwnd, results, CAT_EXCHANGE_ENTRY_TEXTS)
        logger.info(
            '[白荆回廊·有猫兑换] 第 %s 轮左列识别：%s', attempt, got['dump'] or '（本列无文本）'
        )
        if not got["point"]:
            last_detail = (
                f"左列定位失败：{got['how']}｜{got['dump'] or '本列无文本'}（不点写死坐标）"
            )
            logger.warning('[白荆回廊·有猫兑换] %s', last_detail)
            break
        if clicked and _same_click_target(clicked, got["point"]):
            last_detail = (
                f"两轮定位到同一坐标 {got['point']} 页面仍未切换｜{got['dump'] or '本列无文本'}"
            )
            logger.warning('[白荆回廊·有猫兑换] %s', last_detail)
            break
        _pyautogui_click_guarded(*got["point"])
        clicked = got["point"]
        last_detail = f"已点 {got['point']}（{got['how']}）仍未出现页签行"
        logger.info('[白荆回廊·有猫兑换] 点击左列「有猫兑换」@ %s（%s）', got['point'], got['how'])
        if not _sleep(1.8, stop_check):
            return False
        if _wait_page_markers(logger, hwnd, CAT_PAGE_MARKERS, timeout=8.0, stop_check=stop_check):
            logger.info("[白荆回廊·有猫兑换] 已进入有猫兑换页")
            return True
        logger.warning('[白荆回廊·有猫兑换] 点完未出现「有猫兑换」页签行（%s）', got['how'])
    _record_step_failure(
        logger, hwnd, "有猫兑换入口", last_detail,
        flow_key="BaiJingCatExchange", ocr_results=last_results,
    )
    return False


def switch_cat_tab(logger: logging.Logger, hwnd, tab_name: str, stop_check=None) -> bool:
    """切到指定页签（清单项可带 tab；不填就用配置里的默认页签）。"""
    if not tab_name:
        return True
    tab = _ocr_best_match(logger, (tab_name,), hwnd, frac_region=CAT_TAB_REGION, min_conf=0.55)
    if not tab:
        logger.warning('[白荆回廊·有猫兑换] 未找到页签 %r，留在当前页签', tab_name)
        return False
    _pyautogui_click_guarded(*tab["center"])
    logger.info('[白荆回廊·有猫兑换] 切到页签 %r @ %s', tab_name, tab['center'])
    if not _sleep(1.5, stop_check):
        return False
    return True


def _buy_one_cat_item(logger: logging.Logger, hwnd, item: Dict, stop_check=None) -> Dict:
    """买单个商品。返回 {"state", "name", "price", "detail"}。

    state: purchased / missing / sold_out / over_price / price_unknown /
           no_dialog / unconfirmed / max_unsupported / failed
    """
    name = item["name"]
    out: Dict = {"state": "failed", "name": name, "price": None, "detail": ""}
    results = ocr_window_content(logger, hwnd=hwnd)
    if not results:
        out.update(state="failed", detail="OCR 无结果")
        return out
    abs_grid = _abs_region(hwnd, CAT_GRID_REGION)
    win_region = _window_region(hwnd)
    match = _find_name_match(results, name, abs_grid)
    if not match:
        out.update(state="missing", detail="当前页签商品网格里没找到该商品")
        logger.warning('[白荆回廊·有猫兑换] %s 未在网格中找到（可能不在当前页签/需翻页）', name)
        return out
    name_center = (int(match["center"][0]), int(match["center"][1]))
    logger.info(
        '[白荆回廊·有猫兑换] 命中商品 %r（OCR %r conf %.2f）@ %s', name, match.get('text'), float(match.get('confidence') or 0), name_center
    )

    sold = _find_sold_out_near(results, name_center, win_region)
    if sold:
        out.update(state="sold_out", detail=f"卡片标记 {sold!r}，不可购买")
        logger.info('[白荆回廊·有猫兑换] %s %s', name, out['detail'])
        return out

    # 价格数字优先用 OCR 命中；读不到（个位价常漏检）走比例兜底
    price_hit = _find_price_hit(results, name_center, win_region)
    if price_hit:
        price = _parse_price(str(price_hit.get("text") or ""))
        click_point = (int(price_hit["center"][0]), int(price_hit["center"][1]))
        logger.info('[白荆回廊·有猫兑换] %s 价格 %s（OCR 命中）', name, price)
    else:
        price = None
        if win_region:
            left, top, width, height = win_region
            click_point = (
                int(name_center[0] + CAT_PRICE_DX * width),
                int(name_center[1] + CAT_PRICE_DY * height),
            )
            logger.info(
                '[白荆回廊·有猫兑换] %s 价格数字未识别（常见于个位价），按比例兜底点击 %s', name, click_point
            )
        else:
            out.update(state="failed", detail="窗口区域不可用，无法定位价格按钮")
            return out
    out["price"] = price

    _pyautogui_click_guarded(*click_point)
    logger.info('[白荆回廊·有猫兑换] 点击 %s 价格按钮 @ %s', name, click_point)
    if not _wait_page_markers(
        logger,
        hwnd,
        SHOP_DIALOG_MARKERS,
        timeout=6.0,
        stop_check=stop_check,
        frac_region=SHOP_DIALOG_REGION,
    ):
        # 没弹窗有两种可能：① 商品已买完（卡片变灰/无价格）② 点歪了没点到价格按钮。
        # 重新扫一遍该列的售罄标记，把「已买完」和「没点到」区分开，别混报一个失败。
        _dismiss_overlay(logger, hwnd)
        sold_after = None
        try:
            fresh = ocr_window_content(logger, hwnd=hwnd)
            sold_after = _find_sold_out_near(fresh or [], name_center, win_region)
        except Exception as e:  # noqa: BLE001
            logger.debug('[白荆回廊·有猫兑换] 复查售罄标记失败: %s', e)
        if sold_after:
            out.update(state="sold_out", detail=f"点击后卡片标记 {sold_after!r}，已买完")
            logger.info('[白荆回廊·有猫兑换] %s %s', name, out['detail'])
            return out
        out.update(state="no_dialog", detail="点击后未出现购买弹窗（可能点到非交互元素）")
        logger.warning('[白荆回廊·有猫兑换] %s %s', name, out['detail'])
        return out

    # 需要买满剩余库存时点「最大」：该按钮**无文字**、本页签从未做过锚点定标，
    # 按 2026-12-02 口径不做无依据盲点（点在弹窗里的别处 = 少买/多买都不自知）→
    # 直接失败取证，让调用方改用 qty 逐件买（已实测路径）。
    if item.get("max_qty"):
        out.update(state="max_unsupported", detail="配置要求点「最大」，但该按钮无文字未定标，拒绝盲点（请改用 qty）")
        logger.warning('[白荆回廊·有猫兑换] %s %s', name, out['detail'])
        _record_step_failure(
            logger, hwnd, "有猫兑换买满", f"{name}: {out['detail']}", flow_key="BaiJingCatExchange",
        )
        return out

    # 预算校验：合计金额超过上限 → 不买
    max_price = item.get("max_price")
    if max_price is not None:
        total = read_dialog_total(logger, hwnd)
        if total is None:
            _dismiss_overlay(logger, hwnd)
            out.update(state="price_unknown", detail=f"读不到合计金额，无法校验上限 {max_price}，放弃购买")
            logger.warning('[白荆回廊·有猫兑换] %s %s', name, out['detail'])
            return out
        if total > max_price:
            _dismiss_overlay(logger, hwnd)
            out.update(state="over_price", price=total, detail=f"合计 {total} > 上限 {max_price}，放弃购买")
            logger.warning('[白荆回廊·有猫兑换] %s %s', name, out['detail'])
            return out

    hit = _ocr_best_match(
        logger, SHOP_DIALOG_BUY_TEXTS, hwnd, frac_region=SHOP_DIALOG_BUY_REGION, min_conf=0.55
    )
    if hit:
        _pyautogui_click_guarded(*hit["center"])
        logger.info('[白荆回廊·有猫兑换] 点击「购买」@ %s', hit['center'])
    else:
        _click_ratio(logger, hwnd, SHOP_BUY_FALLBACK, "「购买」（比例兜底）")
    state = _wait_purchase_settled(logger, hwnd, timeout=12.0, stop_check=stop_check)
    _dismiss_overlay(logger, hwnd)
    if state == "purchased":
        out.update(state="purchased", detail="购买成功")
        logger.info('[白荆回廊·有猫兑换] %s 购买成功', name)
    else:
        out.update(state="unconfirmed", detail="点了购买但没确认到账")
        logger.warning('[白荆回廊·有猫兑换] %s %s', name, out['detail'])
    return out


def buy_cat_exchange_items(
    logger: logging.Logger,
    hwnd,
    items: List[Dict],
    stop_check=None,
) -> Dict:
    """按清单逐项购买（页签按项切换；qty > 1 时逐件买）。返回汇总结果。

    qty 走逐件购买而不是点「最大」：单件路径（点商品→购买→弹窗消失）是实测过的，
    「最大」按钮在本页签没有验证过；库存不够时多出的轮次会命中「已买完」，
    差额记进 shortfall（部分买到仍报 success，detail 里如实写出）。
    """
    result: Dict = {
        "status": "skipped",
        "purchased": 0,
        "items": [],
        "missing": [],
        "failed": [],
        "shortfall": [],
        "detail": "",
    }
    if not items:
        result.update(status="skipped", detail="购买清单为空（待定）")
        return result
    current_tab = ""
    stopped = False
    for item in items:
        if _stopped(stop_check):
            stopped = True
            break
        want_tab = item.get("tab") or ""
        if want_tab and want_tab != current_tab:
            switch_cat_tab(logger, hwnd, want_tab, stop_check=stop_check)
            current_tab = want_tab
        try:
            qty = int(item.get("qty") or 1)
        except (TypeError, ValueError):
            qty = 1
        qty = max(1, qty)
        bought = 0
        last_out: Optional[Dict] = None
        for _ in range(qty):
            if _stopped(stop_check):
                stopped = True
                break
            hwnd = _ensure_window(logger, hwnd)
            if not hwnd:
                last_out = {"state": "failed", "detail": "游戏窗口丢失"}
                break
            out = _buy_one_cat_item(logger, hwnd, item, stop_check=stop_check)
            if out.get("state") == "purchased":
                bought += 1
                continue
            last_out = out
            break
        if bought:
            result["purchased"] += bought
            result["items"].append(f"{item['name']}×{bought}" if qty > 1 else item["name"])
            if bought < qty:
                reason = (last_out or {}).get("state") or "stopped"
                result["shortfall"].append(f"{item['name']} {bought}/{qty}（{reason}）")
        else:
            state = (last_out or {}).get("state") or "failed"
            if state == "sold_out":
                result["missing"].append(f"{item['name']}(已买完)")
            elif state == "missing":
                # 没找到 ≠ 已买完：可能是商品不在当前页签/需要翻页 → 老实记「未找到」
                result["missing"].append(f"{item['name']}(未找到)")
            elif (last_out or {}).get("detail") == "游戏窗口丢失":
                result["failed"].append(f"{item['name']}(窗口丢失)")
            else:
                result["failed"].append(f"{item['name']}({state})")
        logger.info(
            f"[白荆回廊·有猫兑换] {item['name']} → 买到 {bought}/{qty}"
            + (f"（{last_out.get('detail') or last_out.get('state')}）" if last_out else "")
        )
        if stopped:
            break

    if stopped:
        result["detail"] = "用户停止"
        logger.info('[白荆回廊·有猫兑换] %s（已买 %s 件）', result['detail'], result['purchased'])
        return result

    if result["purchased"]:
        result["status"] = "success"
        result["detail"] = f"已购买 {result['purchased']} 件：" + "、".join(result["items"])
        if result["shortfall"]:
            result["detail"] += f"；未买满：{'、'.join(result['shortfall'])}"
        if result["missing"]:
            result["detail"] += f"；未买到：{'、'.join(result['missing'])}"
        if result["failed"]:
            result["detail"] += f"；失败：{'、'.join(result['failed'])}"
    elif result["missing"] and not result["failed"] and all("已买完" in m for m in result["missing"]):
        result["status"] = "already"
        result["detail"] = "清单内商品均已买完/不可买：" + "、".join(result["missing"])
    else:
        result["status"] = "failed"
        result["detail"] = (
            "未买到任何商品"
            + (f"；未找到/已买完：{'、'.join(result['missing'])}" if result["missing"] else "")
            + (f"；失败：{'、'.join(result['failed'])}" if result["failed"] else "")
        )
    logger.info('[白荆回廊·有猫兑换] 结果 %s：%s', result['status'], result['detail'])
    return result


def run_cat_exchange_monthly(logger: logging.Logger, hwnd=None, stop_check=None) -> Dict:
    """每月入口：主界面 → 有猫兑换 → 按清单买 → 返回主界面。

    返回 {"status": success|already|failed|skipped, "purchased", "items", "detail"}。
    """
    result: Dict = {"status": "skipped", "purchased": 0, "items": [], "detail": ""}
    if _stopped(stop_check):
        result["detail"] = "用户停止"
        return result
    plan = load_cat_exchange_plan(logger)
    if not plan.get("enabled"):
        result["detail"] = "配置已关闭（baijing.cat_exchange.enabled=false）"
        logger.info('[白荆回廊·有猫兑换] %s', result['detail'])
        return result
    if not plan["items"]:
        result["detail"] = "购买清单为空（待定，暂不购买）"
        logger.info('[白荆回廊·有猫兑换] %s', result['detail'])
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
        logger.warning('[白荆回廊·有猫兑换] %s，本次跳过', result['detail'])
        return result

    if not open_cat_exchange(logger, hwnd, stop_check=stop_check):
        _leave_retail_shop(logger, hwnd, stop_check=stop_check)
        result.update(status="failed", detail="未进入有猫兑换页")
        return result
    _capture_daily_list_snapshot(logger, hwnd, prefix="cat_exchange")
    if plan.get("tab"):
        switch_cat_tab(logger, hwnd, plan["tab"], stop_check=stop_check)

    result = buy_cat_exchange_items(logger, hwnd, plan["items"], stop_check=stop_check)
    back_ok = _leave_retail_shop(logger, hwnd, stop_check=stop_check)
    if not back_ok:
        logger.warning("[白荆回廊·有猫兑换] 未确认回到主界面")
    return result
