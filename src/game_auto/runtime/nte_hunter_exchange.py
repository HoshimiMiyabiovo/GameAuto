"""异环「商城 → 猎人交易所」随版本全量兑换（2026-12-20）。

需求（2026-12-20 用户定案 + 8 张实机截图）：猎人交易所随**版本更新**刷新货架，
把清单里的商品全部换空——环石、三重钥匙的全部档位，以及所有「…材料自选箱」。
买空的卡片会从货架上消失，后面的卡片整体左移 / 上浮。

为什么不复用通用 `monthly_exchange`（三点硬差异）：
1. **同名多卡**：环石 3 档（库存 100/160/240）、三重钥匙 3 档（8/14/18）。通用引擎
   是「商品名 → count 轮」，表达不了「每张卡各自买空」；
2. **三段式成交**：点卡 →「购买」弹窗（数量默认 1，要拉满）→「提示」二次确认 →
   「获得物品」浮层。通用 `_buy_once` 只认一次确认按钮；
3. **买完即消失**：成交证据是「卡片从货架消失 + 顶部瓦斯余额减少」，没有
   「本月库存」数字可读。

数据流：flow_configs 的 NTE_VERSION_SHOP 最后一步（action=nte_hunter_exchange）
→ `buy_hunter_exchange`：ESC 开菜单 → 点「商城」→ 左列「猎人交易所」（导航复用
monthly_exchange._open_exchange_page）→ 页面强校验 → 循环 {扫描货架 → 买掉最
左上角一张目标卡 → 复核成交} → 当前屏无目标就下翻 → 到底仍无目标即收工 →
采购后取证 → 成功才 ESC 回主世界。买完点「确认」后的落定走 `_settle_to_shelf`
状态机（分类帧 → 按状态派发，「获得物品」浮层晚到也接得住）；页面级失败与滚动
死路先 `_recover_to_shelf` 现场恢复（关遮挡 / 重进商城）再接着买，失败时不回主
世界、把现场留给失败取证。门控在 background_template_runner 的
`version_cycle:NTE_VERSION_SHOP`（更新日历版本号变化才跑，成功才写标记；买空的
卡片不会再出现，所以中途失败后下一批重跑是接着买，不会重复扣瓦斯）。

**先买最左上角**不是随口定的：卡片买空后下方卡片会上浮。按这个顺序，多数版本
不需要翻页就能把所有目标轮进可视区（12-20 这版 4 行 20 卡、10 个目标都在
前两行或能上浮到前两行）；翻页只是兜底，而异环商店网格吃不吃滚轮**没有实机
证据**（12-04 月商店那轮没触发过翻页），所以翻不动时必须靠滚动条滑块位置区分
「已到底」和「滚轮无效」——后者判失败落证据，不能当成买完。

定位口径（商店采购禁盲点铁律）：卡片只按 OCR 商品名点，弹窗按钮只按 OCR 文字点；
仅有的两处无文字操作都在**已用三个专属标记确认过的购买弹窗**里、且都以读回的数量为准
——拖滑块（弹窗刚打开时数量恒为 1、滑块在轨道左端，起点确定）和「∧」拉满（按
「购买数量」标签 + 窗口比例偏移点）。读回的数量必须等于「库存」剩余数才算生效，
否则换下一条路径（拖滑块 →「∧」→ 小库存点「+」补齐），仍不相等就取消不买。
点「购买」之前的余额校验、二次确认文案的「购买 N 个【商品名】」核对，
是花钱前最后两道闸。

页面判定（登记在 tests/suite_page_judgement_policy.py，实帧矩阵见
tests/suite_nte_hunter_exchange_20261220.py）：
- `_is_hunter_page`：「TYCOON LEVEL」页头 AND ≥1 条「库存:N/N」卡片行，并先排除
  弹窗/浮层（购买弹窗自己也带一条「库存:N/N」，浮层盖着时页头被模糊）；
- `_is_buy_dialog_page`：「购买数量」AND「取消」AND 标签下方的「购买」按钮；
- `_is_confirm_hint_page`：标题「提示」AND 正文「是否花费」AND「确认」。
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from .monthly_exchange import (
    _leave_to_main_world,
    _list_text_signature,
    _open_exchange_page,
    _press_escape,
    _scroll_shop_list,
    _signatures_differ,
    _sleep,
)
from .monthly_shop_evidence import capture_shop_evidence
from .ocr_text import normalize_ocr_text
from .zzz_monthly_shop import _dismiss_reward_popup

LOGGER = logging.getLogger("GameAutomation")

DEFAULT_LABEL = "猎人交易所"

# ── 页面 / 弹窗判据（全部是归一化后的 OCR 文本）──────────────────────────
PAGE_HEADER_MARKERS = ("tycoonlevel",)   # 页头「TYCOON LEVEL」大亨等级横幅
QTY_LABEL = "购买数量"
HINT_TITLE = "提示"
HINT_BODY = "是否花费"
CONFIRM_TEXT = "确认"
CANCEL_TEXT = "取消"
BUY_TEXT = "购买"
# 刻意不收 zzz_monthly_shop.REWARD_POPUP_TEXTS 里的裸「获得」（主世界任务文案会带）
REWARD_MARKERS = ("获得物品", "点击空白区域关闭")
MIN_CONF = 0.5         # 判页 / 按钮文字的置信度下限
CARD_MIN_CONF = 0.6    # 货架卡片商品名要点它开弹窗，门槛略高

# 「库存:100/100」「库存:：8/8」（12-20 实帧两种写法都出现过）→ (剩余, 总数)
_STOCK_RE = re.compile(r"库存[:：]*(\d+)/(\d+)")
_NUMBER_RE = re.compile(r"[\d,]+")
# 「是否花费15,000方斯购买100个【环石】？」——OCR 把「瓦斯」认成「方斯」，
# 货币名不做判据；长商品名折行时各段按阅读顺序拼起来再匹配。
_HINT_RE = re.compile(r"是否花费([\d,]+).{0,8}?购买(\d+)个【(.+?)】")

# ── 几何（窗口比例；数值取自 1919x1079 实帧）──────────────────────────────
# 货架卡片：图标在上，「库存」行居中，商品名紧贴其下，再往下才是价格条。
STOCK_ABOVE_MIN_FRAC = 13 / 1079     # 「库存」行到商品名的纵向距离下限
STOCK_ABOVE_MAX_FRAC = 66 / 1079     # 上限（价格行在 ~79px，必须排除在外）
NAME_COLUMN_TOL_FRAC = 0.06          # 同列容差（卡宽 ~305px，长名中心可能略偏）
ROW_BUCKET_FRAC = 0.05               # 行分桶高度：同行的商品名 y 差远小于它
CARD_ICON_UP_FRAC = 0.12             # 点商品名没反应时，改点其上方卡面图标区
# 购买弹窗：左半栏是商品图 + 名称，右半栏「库存 / 已拥有 / 购买数量」，底部
# 「取消 | 合计价 | 购买」。标题也叫「购买」(y≈283)，按钮词必须取标签下方那一条。
DIALOG_NAME_MAX_DX_FRAC = 0.12       # 商品名在「购买数量」标签左侧 ≥ 0.12 窗宽
DIALOG_NAME_UP_FRAC = 0.03           # 商品名相对「库存」行的上/下界
DIALOG_NAME_DOWN_FRAC = 0.20
DIALOG_NAME_FALLBACK_UP_FRAC = 0.28  # 「库存」行没读到时，改按标签上方这个距离找
ROW_TOL_FRAC = 0.035                 # 「同一行」的纵向容差
QTY_BOX_DX0_FRAC = 70 / 1919         # 数量框相对标签中心的横向范围（不含左侧「−」）
QTY_BOX_DX1_FRAC = 200 / 1919
QTY_BOX_DY_FRAC = 26 / 1079
QTY_MAX_DX_FRAC = 773 / 1919         # 「∧」拉满按钮中心（标签中心 → 按钮，x≈1580）
QTY_MAX_DY_FRAC = 4 / 1079
KNOB_LEFT_DX_FRAC = 278 / 1919       # 滑块在数量=1 时的中心（轨道左端）
KNOB_RIGHT_DX_FRAC = 664 / 1919      # 滑块拉满时的中心（轨道右端）
PLUS_DX_FRAC = 706 / 1919            # 「+」按钮中心
PLUS_FALLBACK_MAX = 12               # 「∧」和拖滑块都无效时，最多点几次「+」补齐
PRICE_GAP_FRAC = 0.05                # 合计价与「取消」「购买」按钮的最小横向间距
# 顶部右侧瓦斯余额（「13,437,306」@ (1686,59)），只用于成交前后的差值比对
CURRENCY_MIN_X_FRAC = 0.80
CURRENCY_MAX_Y_FRAC = 0.12
# 右缘滚动条：滑块是中性灰 (189,189,189)，轨道内芯深灰 (35)，轨道外侧是蓝色页面
# 背景；上下箭头按钮 (123,123,123) 偏暗，靠亮度下限排除。
SCROLLBAR_X0_FRAC = 1884 / 1919
SCROLLBAR_X1_FRAC = 1900 / 1919
TRACK_TOP_FRAC = 320 / 1079
TRACK_BOTTOM_FRAC = 924 / 1079
THUMB_TOP_CENTER_FRAC = 436 / 1079   # 货架停在顶部时滑块的中心
THUMB_NEUTRAL_TOL = 18
THUMB_LUM_MIN = 150
THUMB_LUM_MAX = 215
THUMB_MIN_COL_RATIO = 0.35           # 一行里至少多少比例的采样列是滑块灰
THUMB_MIN_ROWS_FRAC = 0.03           # 短于它的亮段（箭头/高光）不算滑块
AT_BOTTOM_TOL_FRAC = 0.02

# ── 节奏 / 上限 ──────────────────────────────────────────────────────────
POLL_SEC = 0.5
DIALOG_WAIT_SEC = 8      # 点卡片后等购买弹窗
HINT_WAIT_SEC = 6        # 点「购买」后等二次确认（或直接成交）
SETTLE_WAIT_SEC = 8      # 点「确认」后等浮层 / 货架（_settled_parser，reward/hunter 都算落定）
PAGE_WAIT_SEC = 8        # 等货架页可确认
OVERLAY_CLOSE_TRIES = 4  # 逐层关弹窗最多几轮
# 落定状态机（2026-12-20 第一次实跑事故）：「获得物品」浮层在点「确认」后 ~2s 才
# 渲染出来，旧两段式（查一眼浮层 → 只认货架帧）在浮层出现前查完就死等，浮层帧被
# 无视到超时——明明买成了却弃单。改为轮询分类帧按状态派发，预算与稳定窗如下。
SETTLE_BUDGET_SEC = 20   # 落定总预算：覆盖浮层 ~2s 渲染延迟 + 最多 3 轮「点空白关闭」
SETTLE_GRACE_SEC = 4     # 货架页要连续稳定这么久才认「已落定」（防浮层淡入前被当成货架）
SCROLL_ANCHOR = (0.55, 0.60)   # 滚轮落点：货架网格中部
SCROLL_STEP = -12              # 与 monthly_exchange.SCROLL_STEP 同量级（逐格单事件）
MAX_SCROLLS = 6
DEFAULT_MAX_BUYS = 40    # 单次运行最多成交几张卡（防「买完不消失」时无限扣钱）
OCR_READABLE_RATIO = 0.75  # 一张都没买时，卡片名至少要读出这个比例才敢说「目标不在货架」
DRAG_SEC = 0.4

# 单张卡的购买结果
BOUGHT = "bought"                    # 复核到成交（卡片消失 或 余额减少）
NO_DIALOG = "no_dialog"              # 点卡片不弹购买弹窗
NAME_MISMATCH = "name_mismatch"      # 弹窗商品与点下的卡片不一致
QTY_NOT_MAX = "qty_not_max"          # 数量没能拉到库存上限
INSUFFICIENT = "insufficient"        # 瓦斯余额 < 合计价
HINT_MISMATCH = "hint_mismatch"      # 二次确认文案与预期不符
NOT_CONFIRMED = "not_confirmed"      # 点了购买/确认却没有推进
POPUP_STUCK = "popup_stuck"          # 「获得物品」浮层关不掉
PAGE_LOST = "page_lost"              # 成交后货架页确认不了
UNVERIFIED = "unverified"            # 走完流程但卡片还在、余额没变
CLICK_BLOCKED = "click_blocked"      # 点击防护拦下（窗口不在前台/被别的窗口挡住）
STOPPED = "stopped"

# 页面级失败先现场恢复再弃单（2026-12-20 两次实跑事故：第一次买成 1 张却被「获得物品」
# 浮层判死弃单，第二次货架滚不动判死弃单，都在 ESC 回主世界后把现场也毁了，失败取证
# 只拍到主界面）。恢复 = 逐层关遮挡 → 重进商城导航；上限防止原地打转重复扣钱。
RECOVERABLE_CODES = frozenset({PAGE_LOST, POPUP_STUCK, NOT_CONFIRMED, UNVERIFIED, NO_DIALOG})
MAX_PAGE_RECOVERIES = 2


class _Row(NamedTuple):
    """一条 OCR 文字：归一化文本 + 屏幕绝对 / 窗口局部中心坐标。"""

    text: str
    conf: float
    x: int      # 屏幕绝对
    y: int
    lx: int     # 窗口局部
    ly: int


def _rect_of(hwnd: int):
    """窗口矩形 (left, top, width, height)，取不到返回 None。

    单独成函数是给套件打桩用（假 hwnd 在真实 win32 下取不到矩形）。
    """
    from .foreground_flow_runner import _window_rect

    return _window_rect(hwnd)


def _ocr(logger: logging.Logger, hwnd: int, region=None) -> List[Dict]:
    """一次 OCR（整窗或指定屏幕区域），失败按「什么都没看到」返回空。"""
    from .ocr_click_tester import ocr_window_content

    try:
        return ocr_window_content(logger, hwnd=hwnd, region=region) or []
    except Exception as exc:  # noqa: BLE001 - OCR 不可用等同没看到，由调用方判失败取证
        logger.debug("[%s] OCR 失败: %s", DEFAULT_LABEL, exc)
        return []


def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    return bool(stop_check is not None and stop_check())


def _rows(results: Sequence[Dict], rect, min_conf: float = MIN_CONF) -> List[_Row]:
    """OCR 结果 → 可用文字行（丢掉空文本 / 低置信 / 没有坐标的）。"""
    left, top = rect[0], rect[1]
    rows: List[_Row] = []
    for result in results or []:
        try:
            conf = float(result.get("confidence") or 0)
        except (TypeError, ValueError):
            continue
        center = result.get("center")
        text = normalize_ocr_text(result.get("text"))
        if not text or conf < min_conf or not center or len(center) < 2:
            continue
        sx, sy = int(center[0]), int(center[1])
        rows.append(_Row(text, conf, sx, sy, sx - left, sy - top))
    return rows


def _is_number(text: str) -> bool:
    return bool(_NUMBER_RE.fullmatch(text)) and any(ch.isdigit() for ch in text)


def _to_int(text: str) -> Optional[int]:
    """'100' / '15,000' → 整数；不是纯数字返回 None。"""
    return int(text.replace(",", "")) if _is_number(text) else None


# ── 页面判定 ─────────────────────────────────────────────────────────────

def _classify_frame(results: Sequence[Dict], rect) -> str:
    """当前帧属于哪一层：hint / buy_dialog / reward / hunter / ""（都不像）。

    顺序即排除顺序：弹窗与浮层盖在货架上时背景被模糊，页头文字认不出；而购买
    弹窗自己也带一条「库存:N/N」。所以先判弹窗 / 浮层，最后才判货架页。
    """
    texts = [row.text for row in _rows(results, rect)]
    if any(HINT_BODY in text for text in texts) and any(HINT_TITLE in text for text in texts):
        return "hint"
    if any(QTY_LABEL in text for text in texts):
        return "buy_dialog"
    if any(any(marker in text for marker in REWARD_MARKERS) for text in texts):
        return "reward"
    header = any(any(marker in text for marker in PAGE_HEADER_MARKERS) for text in texts)
    if header and any(_STOCK_RE.search(text) for text in texts):
        return "hunter"
    return ""


def _frame_state(logger: logging.Logger, hwnd: int, results) -> Tuple[str, Optional[Any]]:
    """判当前帧属于哪一层；results 为 None 时自己 OCR。窗口取不到返回 ("", rect=None)。"""
    rect = _rect_of(hwnd)
    if not rect:
        return "", None
    if results is None:
        results = _ocr(logger, hwnd)
    return _classify_frame(results, rect), rect


def _is_hunter_page(logger: logging.Logger, hwnd: int, results=None) -> bool:
    """是否停在猎人交易所货架页（证据见模块 docstring 的页面判定一节）。"""
    return _frame_state(logger, hwnd, results)[0] == "hunter"


def _is_buy_dialog_page(logger: logging.Logger, hwnd: int, results=None) -> bool:
    """是否开着购买弹窗（「购买数量」+「取消」+ 底部「购买」三标记）。"""
    return _frame_state(logger, hwnd, results)[0] == "buy_dialog"


def _is_confirm_hint_page(logger: logging.Logger, hwnd: int, results=None) -> bool:
    """是否开着二次确认弹窗（「提示」+「是否花费」+「确认」三标记）。"""
    return _frame_state(logger, hwnd, results)[0] == "hint"


# ── 纯解析（全部吃 OCR 结果 + 窗口矩形，便于用实帧快照回归）─────────────────

def _compile_items(raw_items) -> List[Tuple[str, str]]:
    """step.items → [(归一化商品名, 匹配方式)]。

    match 缺省 exact（卡片名整串相等——「环石」不会误伤「环石加工」这类同前缀
    商品）；suffix = 卡片名以它结尾（「材料自选箱」命中所有「…材料自选箱」）。
    """
    patterns: List[Tuple[str, str]] = []
    for raw in raw_items or []:
        if not isinstance(raw, dict):
            continue
        name = normalize_ocr_text(raw.get("name"))
        if not name:
            continue
        mode = str(raw.get("match") or "exact").strip().lower()
        patterns.append((name, mode if mode in ("exact", "suffix") else "exact"))
    return patterns


def _match_item(text: str, patterns: Sequence[Tuple[str, str]]) -> Optional[str]:
    """卡片名命中哪条清单项；都不命中返回 None。"""
    for name, mode in patterns:
        if text == name or (mode == "suffix" and text.endswith(name)):
            return name
    return None


def _name_below(stock_row: _Row, rows: Sequence[_Row], width: int, height: int) -> Optional[_Row]:
    """「库存」行正下方同列最近的非库存文字（= 这张卡的商品名）；没有返回 None。"""
    nearest: Optional[_Row] = None
    nearest_dy = 0
    for row in rows:
        if _STOCK_RE.search(row.text):
            continue
        dy = row.ly - stock_row.ly
        if not (height * STOCK_ABOVE_MIN_FRAC <= dy <= height * STOCK_ABOVE_MAX_FRAC):
            continue
        if abs(row.lx - stock_row.lx) > width * NAME_COLUMN_TOL_FRAC:
            continue
        if nearest is None or dy < nearest_dy:
            nearest, nearest_dy = row, dy
    return nearest


def _scan_cards(results: Sequence[Dict], rect, patterns: Sequence[Tuple[str, str]]) -> Dict[str, Any]:
    """扫当前屏的货架，返回 {"cards": 命中清单的目标卡, "cards_total": 卡片数, "cards_named": 读出名字的卡片数}。

    每张卡 = 一条「库存:N/N」行 + 其正下方同列最近的非库存文字（商品名）；价格
    条在更下方（~79px），被 STOCK_ABOVE_MAX_FRAC 排除。cards_total / cards_named
    给调用方做「卡片名识别率」自检：读不出名字的卡越多，越不能把「没看到目标」
    当成「目标已买完」。目标卡按行优先（上→下、左→右）排好序。
    """
    _, _, width, height = rect
    rows = _rows(results, rect, CARD_MIN_CONF)
    stocks = [row for row in rows if _STOCK_RE.search(row.text)]
    cards: List[Dict[str, Any]] = []
    named = 0
    for stock_row in stocks:
        name_row = _name_below(stock_row, rows, width, height)
        if name_row is None:
            continue
        named += 1
        match = _STOCK_RE.search(stock_row.text)
        item = _match_item(name_row.text, patterns)
        if item is None or match is None:
            continue
        cards.append({
            "item": item,
            "name": name_row.text,
            "x": name_row.x,
            "y": name_row.y,
            "stock_left": int(match.group(1)),
            "stock_total": int(match.group(2)),
            "conf": name_row.conf,
        })
    bucket = max(1, int(height * ROW_BUCKET_FRAC))
    cards.sort(key=lambda card: (card["y"] // bucket, card["x"]))
    return {"cards": cards, "cards_total": len(stocks), "cards_named": named}


def _parse_buy_dialog(results: Sequence[Dict], rect) -> Optional[Dict[str, Any]]:
    """购买弹窗的结构化读数；不是购买弹窗（没有「购买数量」）返回 None。

    {"name": 商品名, "stock_left"/"stock_total": 库存, "qty": 当前数量,
     "price": 底部合计价, "label"/"cancel"/"buy": 各控件的屏幕绝对坐标}
    读不到的项为 None，由调用方决定能不能继续（数量与库存读不到就不买）。
    """
    _, _, width, height = rect
    rows = _rows(results, rect)
    label = next((row for row in rows if QTY_LABEL in row.text), None)
    if label is None:
        return None
    stock_row = next((row for row in rows if _STOCK_RE.search(row.text)), None)
    stock_match = _STOCK_RE.search(stock_row.text) if stock_row is not None else None

    # 商品名在左半栏顶部：「库存」行没读到时，改按「购买数量」标签上方的固定距离找
    anchor_y = stock_row.ly if stock_row is not None else label.ly - height * DIALOG_NAME_FALLBACK_UP_FRAC
    name = "".join(
        row.text for row in sorted(rows, key=lambda row: (row.ly, row.lx))
        if not _STOCK_RE.search(row.text) and not _is_number(row.text)
        and row.lx < label.lx - width * DIALOG_NAME_MAX_DX_FRAC
        and anchor_y - height * DIALOG_NAME_UP_FRAC <= row.ly <= anchor_y + height * DIALOG_NAME_DOWN_FRAC
    )

    def _lowest(text: str, below_y: float) -> Optional[_Row]:
        hits = [row for row in rows if row.text == text and row.ly > below_y]
        return max(hits, key=lambda row: row.ly) if hits else None

    cancel = _lowest(CANCEL_TEXT, label.ly)
    buy = _lowest(BUY_TEXT, label.ly + height * ROW_TOL_FRAC)   # 跳过弹窗标题「购买」
    qty: Optional[int] = None
    for row in rows:
        dx = row.lx - label.lx
        if (_is_number(row.text) and abs(row.ly - label.ly) <= height * ROW_TOL_FRAC
                and width * QTY_BOX_DX0_FRAC < dx < width * QTY_BOX_DX1_FRAC):
            qty = _to_int(row.text)
    price: Optional[int] = None
    if buy is not None:
        for row in rows:
            if not _is_number(row.text) or abs(row.ly - buy.ly) > height * ROW_TOL_FRAC:
                continue
            if row.lx > buy.lx - width * PRICE_GAP_FRAC:
                continue
            if cancel is not None and row.lx < cancel.lx + width * PRICE_GAP_FRAC:
                continue
            price = _to_int(row.text)
    return {
        "name": name,
        "stock_left": int(stock_match.group(1)) if stock_match else None,
        "stock_total": int(stock_match.group(2)) if stock_match else None,
        "qty": qty,
        "price": price,
        "label": (label.x, label.y),
        "cancel": (cancel.x, cancel.y) if cancel is not None else None,
        "buy": (buy.x, buy.y) if buy is not None else None,
    }


def _parse_hint(results: Sequence[Dict], rect) -> Optional[Dict[str, Any]]:
    """二次确认弹窗的结构化读数；不是它返回 None。

    {"qty"/"name"/"cost": 文案里的数量 / 商品名 / 花费, "raw": 拼接后的正文,
     "confirm"/"cancel": 按钮屏幕绝对坐标}
    """
    if _classify_frame(results, rect) != "hint":
        return None
    rows = _rows(results, rect)
    raw = "".join(row.text for row in sorted(rows, key=lambda row: (row.ly, row.lx)))
    match = _HINT_RE.search(raw)

    def _xy(text: str) -> Optional[Tuple[int, int]]:
        hits = [row for row in rows if row.text == text]
        if not hits:
            return None
        best = max(hits, key=lambda row: row.conf)
        return (best.x, best.y)

    return {
        "qty": int(match.group(2)) if match else None,
        "name": match.group(3) if match else "",
        "cost": _to_int(match.group(1)) if match else None,
        "raw": raw,
        "confirm": _xy(CONFIRM_TEXT),
        "cancel": _xy(CANCEL_TEXT),
    }


def _read_currency(results: Sequence[Dict], rect) -> Optional[int]:
    """顶部右侧瓦斯余额；读不到返回 None（只影响成交复核的一道证据）。"""
    _, _, width, height = rect
    values: List[int] = []
    for row in _rows(results, rect):
        if not (_is_number(row.text) and row.lx >= width * CURRENCY_MIN_X_FRAC
                and row.ly <= height * CURRENCY_MAX_Y_FRAC):
            continue
        if "," not in row.text and len(row.text) < 4:
            continue        # 余额至少是带千分位 / 4 位以上的长数，排除零散小数字
        value = _to_int(row.text)
        if value is not None:
            values.append(value)
    return max(values) if values else None


def _name_consistent(shown: str, expected: str, min_len: int = 4) -> bool:
    """弹窗 / 二次确认里读到的商品名是否就是点下的那张卡。

    长名在弹窗里折行、或 OCR 截断时只会读到**前半段**（弹窗里的字更大、行更短，
    折行只会让读到的更短，不会更长）：允许「读到的是预期名的前缀」，但至少 4 个字
    ——「环石」只有 2 个字，不允许拿它去认「环石加工」。反方向（读到的比预期更长，
    如预期「三重钥匙」却读到「三重钥匙扣」）一律不一致：那是别的商品，不是折行。
    """
    shown, expected = normalize_ocr_text(shown), normalize_ocr_text(expected)
    if not shown:
        return False
    if shown == expected:
        return True
    return len(shown) >= min_len and expected.startswith(shown)


# ── 交互 ─────────────────────────────────────────────────────────────────

def _click_point(logger: logging.Logger, hwnd: int, point, what: str, label: str = DEFAULT_LABEL) -> bool:
    """按屏幕绝对坐标点一下，返回是否真发出了点击（被点击防护拦下返回 False）。

    OCR 的 center 是屏幕绝对坐标，`_click_window_local` 吃窗口局部坐标，这里换算。
    """
    from .foreground_flow_runner import _click_window_local

    rect = _rect_of(hwnd)
    if not rect or not point:
        return False
    ok = _click_window_local(hwnd, int(point[0]) - rect[0], int(point[1]) - rect[1], clicks=1)
    if ok:
        logger.info("[%s] 已点%s @ (%s,%s)", label, what, int(point[0]), int(point[1]))
    return bool(ok)


def _wait_state(logger, hwnd, stop_check, timeout_sec, parser):
    """轮询 OCR 直到 parser(results, rect) 给出非 None，返回 (results, rect, value)。

    超时 / 用户停止 / 窗口取不到都返回 (None, None, None)，调用方必须按失败处理。
    """
    end = time.time() + timeout_sec
    while True:
        if _stopped(stop_check):
            return None, None, None
        rect = _rect_of(hwnd)
        if not rect:
            return None, None, None
        results = _ocr(logger, hwnd)
        value = parser(results, rect) if results else None
        if value is not None:
            return results, rect, value
        if time.time() >= end:
            return None, None, None
        if not _sleep(POLL_SEC, stop_check):
            return None, None, None


def _settled_parser(results, rect):
    """点「确认」后的落点：获得物品浮层 或 直接回到货架。"""
    return results if _classify_frame(results, rect) in ("reward", "hunter") else None


def _read_quantity(logger, hwnd, rect, label_point) -> Optional[int]:
    """读购买弹窗的数量框。先只识别数量框那一小块（干净、快），漏检再退回整窗。"""
    left, top, width, height = rect
    lx, ly = label_point[0] - left, label_point[1] - top
    region = (
        int(label_point[0] + width * QTY_BOX_DX0_FRAC),
        int(label_point[1] - height * QTY_BOX_DY_FRAC),
        max(8, int(width * (QTY_BOX_DX1_FRAC - QTY_BOX_DX0_FRAC))),
        max(8, int(height * 2 * QTY_BOX_DY_FRAC)),
    )
    rows = [row for row in _rows(_ocr(logger, hwnd, region=region), rect) if _is_number(row.text)]
    if not rows:
        rows = [
            row for row in _rows(_ocr(logger, hwnd), rect)
            if _is_number(row.text) and abs(row.ly - ly) <= height * ROW_TOL_FRAC
            and width * QTY_BOX_DX0_FRAC < row.lx - lx < width * QTY_BOX_DX1_FRAC
        ]
    return _to_int(max(rows, key=lambda row: row.conf).text) if rows else None


def _drag(logger, hwnd, start, end, label: str, stop_check) -> bool:
    """屏幕绝对坐标拖动；任何路径都保证松开左键，被点击防护拦下时不发输入。"""
    import pyautogui

    from .foreground_flow_runner import _focus_window, _foreground_click_block_reason

    try:
        _focus_window(hwnd)
        reason = _foreground_click_block_reason(hwnd, int(start[0]), int(start[1]))
        if reason:
            logger.warning("[%s] 拖动被点击防护拦下：%s", label, reason)
            return False
        pyautogui.moveTo(int(start[0]), int(start[1]))
        pyautogui.mouseDown()
        try:
            pyautogui.moveTo(int(end[0]), int(end[1]), duration=DRAG_SEC)
        finally:
            pyautogui.mouseUp()
    except Exception as exc:  # noqa: BLE001 - 拖不动按未执行处理，交给数量读回判定
        logger.debug("[%s] 拖动失败（已忽略）: %s", label, exc)
        return False
    _sleep(0.3, stop_check)
    return True


def _set_quantity_to(logger, hwnd, label: str, rect, dialog, target: int, stop_check) -> Optional[int]:
    """把购买数量拉到 target（= 库存剩余数），返回最终读到的数量。

    三条路径逐级降级，每条都以读回的数字为准：
    ① 拖滑块——放在第一位是因为弹窗刚打开时数量恒为 1、滑块停在轨道左端，
       起点是确定的；反过来先点「∧」，万一它不是「拉满」而是「+10」，滑块挪走后
       拖动就按空了；
    ② 点「∧」（+ 号右侧的双箭头 = 拉满；拉满后它和「+」一起变灰）；
    ③ 差得不多就点「+」逐个补。
    """
    label_x, label_y = dialog["label"]
    width, height = rect[2], rect[3]

    def _point(dx_frac: float) -> Tuple[int, int]:
        return (int(label_x + dx_frac * width), int(label_y + QTY_MAX_DY_FRAC * height))

    qty = dialog["qty"]
    if _drag(logger, hwnd, _point(KNOB_LEFT_DX_FRAC), _point(KNOB_RIGHT_DX_FRAC), label, stop_check):
        _sleep(0.5, stop_check)
        qty = _read_quantity(logger, hwnd, rect, dialog["label"])
    logger.info("[%s] 拖滑块后数量读到 %s（目标 %s）", label, qty, target)
    if qty == target:
        return qty

    if _click_point(logger, hwnd, _point(QTY_MAX_DX_FRAC), "数量「∧」拉满", label):
        _sleep(0.5, stop_check)
        qty = _read_quantity(logger, hwnd, rect, dialog["label"])
    logger.info("[%s] 点「∧」后数量读到 %s（目标 %s）", label, qty, target)
    if qty == target or qty is None:
        return qty

    gap = target - qty
    if 0 < gap <= PLUS_FALLBACK_MAX:
        for _ in range(gap):
            if not _sleep(0.12, stop_check):
                break
            if not _click_point(logger, hwnd, _point(PLUS_DX_FRAC), "数量「+」", label):
                break
        _sleep(0.3, stop_check)
        qty = _read_quantity(logger, hwnd, rect, dialog["label"])
        logger.info("[%s] 点 %s 次「+」后数量读到 %s（目标 %s）", label, gap, qty, target)
    return qty


def _close_overlays(logger, hwnd, label: str, stop_check) -> bool:
    """把二次确认 / 购买弹窗 / 获得物品浮层逐层关掉，直到回到猎人交易所货架。

    每一层都按它自己的「取消」按钮文字点（找不到才退 ESC）；返回是否回到了货架页。
    """
    for attempt in range(1, OVERLAY_CLOSE_TRIES + 1):
        if _stopped(stop_check):
            return False
        rect = _rect_of(hwnd)
        if not rect:
            return False
        results = _ocr(logger, hwnd)
        state = _classify_frame(results, rect) if results else ""
        if state == "hunter":
            return True
        if state == "reward":
            if _dismiss_reward_popup(logger, hwnd, label) is False:
                return False
        else:
            point = None
            if state == "hint":
                point = (_parse_hint(results, rect) or {}).get("cancel")
            elif state == "buy_dialog":
                point = (_parse_buy_dialog(results, rect) or {}).get("cancel")
            if point:
                _click_point(logger, hwnd, point, "「取消」", label)
            else:
                _press_escape(hwnd)
            logger.info("[%s] 收尾：关闭%s（第 %s 次）", label, state or "未知遮挡", attempt)
        _sleep(0.8, stop_check)
    return False


def _wait_after_buy(logger, hwnd, stop_check):
    """点「购买」后等三种落点之一，返回 (kind, hint)：hint / page；超时返回 None。

    生产日志（12-04 迷迭兑换）证明数量=1 时点「购买」直接成交、没有二次确认；
    数量拉满后弹「提示」要再点「确认」。两种都要接住——落点里的 reward 与 hunter
    都归成 page（弹窗已关），浮层交给后面的 `_dismiss_reward_popup`。
    """
    end = time.time() + HINT_WAIT_SEC
    while True:
        if _stopped(stop_check):
            return None
        rect = _rect_of(hwnd)
        if not rect:
            return None
        results = _ocr(logger, hwnd)
        state = _classify_frame(results, rect) if results else ""
        if state == "hint":
            return "hint", _parse_hint(results, rect)
        if state in ("reward", "hunter"):
            return "page", None
        if time.time() >= end:
            return None
        if not _sleep(POLL_SEC, stop_check):
            return None


def _settle_to_shelf(logger, hwnd, stop_check, label):
    """点「确认」/「购买」后等现场落回货架页（白荆式落定状态机：分类帧 → 按状态派发）。

    2026-12-20 第一次实跑事故的根因是旧两段式自带竞态：`_dismiss_reward_popup` 只
    OCR 一眼，浮层比那一眼晚到（实测确认后 ~2.1s 才渲染）就被当「本来没有浮层」放行，
    随后的货架等待只认 hunter 帧，浮层帧被无视到超时。这里每一轮都重新分类当前帧：
    - reward → `_dismiss_reward_popup` 点空白关闭（浮层多晚出现都接得住；它返回
      False = 点了 3 次仍在，如实上报 popup_stuck）；
    - hunter → 连续稳定 SETTLE_GRACE_SEC 才认落定（防浮层淡入前的一帧假货架）；
    - hint / buy_dialog / 未知帧 → 只等待不动手：落定阶段不该出现花钱两步的控件，
      此时任何点击都可能落进半透明过渡帧，交给超时后的现场恢复（重扫货架自然会
      接住没成交的单）。
    返回 (results, rect, kind)，kind ∈ {"hunter", "popup_stuck"}；超时 / 停止 /
    窗口取不到返回 (None, None, None)。
    """
    end = time.time() + SETTLE_BUDGET_SEC
    hunter_since = None
    while True:
        if _stopped(stop_check):
            return None, None, None
        rect = _rect_of(hwnd)
        if not rect:
            return None, None, None
        results = _ocr(logger, hwnd)
        state = _classify_frame(results, rect) if results else ""
        if state == "hunter":
            now = time.time()
            if hunter_since is None:
                hunter_since = now
            elif now - hunter_since >= SETTLE_GRACE_SEC:
                return results, rect, "hunter"
        else:
            hunter_since = None
            if state == "reward" and _dismiss_reward_popup(logger, hwnd, label) is False:
                return results, rect, "popup_stuck"
        if time.time() >= end:
            return None, None, None
        if not _sleep(POLL_SEC, stop_check):
            return None, None, None


def _wait_shelf_ready(logger, hwnd, stop_check, label):
    """等货架页可用；期间挂着「获得物品」浮层就顺手关掉（落定状态机的入口复用）。

    买成一张卡后浮层可能晚到（渲染前镜头是货架、~2s 后浮层才盖上来）：只认货架帧
    的等待会把浮层帧无视到超时。凡是「接下来要在货架上做事」的等待一律走这里。
    返回 (results, rect)；超时 / 浮层关不掉 / 停止返回 (None, None)。
    """
    results, rect, kind = _settle_to_shelf(logger, hwnd, stop_check, label)
    if results is None or kind == "popup_stuck":
        return None, None
    return results, rect


def _buy_out_card(logger, hwnd, card: Dict[str, Any], ctx: Dict[str, Any],
                  stop_check) -> Tuple[str, str, int]:
    """买空一张目标卡。返回 (结果码, 说明, 成交数量)。

    花钱的两步各有文字闸：点「购买」前——弹窗商品名要对得上、数量要等于库存剩余、
    合计价不能超过余额；点「确认」前——二次确认文案要写着「购买 N 个【该商品】」。
    任何一闸不过就取消，不买。成交后用「卡片消失 或 余额减少」复核，都没有就不算。
    """
    label = ctx["label"]
    entry = (card["name"], card["stock_left"])
    balance_before = ctx["balance"]
    scan_before = list(ctx["scan"]["cards"])   # 成交前的货架快照，复核时比对

    # ── ① 点卡片开弹窗（点商品名没反应，就上移到卡面图标区再点一次）
    dialog = None
    rect = ctx["rect"]
    for attempt in (1, 2):
        dy = 0 if attempt == 1 else int(rect[3] * CARD_ICON_UP_FRAC)
        point = (card["x"], card["y"] - dy)
        if not _click_point(logger, hwnd, point, f"商品卡「{card['name']}」", label):
            return CLICK_BLOCKED, "点击防护拒绝了点击（游戏窗口不在前台或被其它窗口遮挡），未购买", 0
        _results, found_rect, dialog = _wait_state(logger, hwnd, stop_check, DIALOG_WAIT_SEC, _parse_buy_dialog)
        if dialog is not None:
            rect = found_rect
            break
        if _stopped(stop_check):
            return STOPPED, "用户停止", 0
        logger.warning("[%s] 第 %s 次点击「%s」后没看到购买弹窗", label, attempt, card["name"])
    if dialog is None:
        return NO_DIALOG, f"点击「{card['name']}」两次都没弹出购买弹窗（卡片可能刚被买掉或位置已变）", 0

    # ── ② 弹窗里的商品必须就是点下的那张卡
    if not _name_consistent(dialog["name"], card["name"]):
        _close_overlays(logger, hwnd, label, stop_check)
        return NAME_MISMATCH, (
            f"弹窗商品读成「{dialog['name'] or '?'}」，与点下的卡片「{card['name']}」不一致，已取消"
        ), 0
    target = dialog["stock_left"] if dialog["stock_left"] else card["stock_left"]
    if not target:
        _close_overlays(logger, hwnd, label, stop_check)
        return QTY_NOT_MAX, "弹窗和卡片都读不到「库存」剩余数，无法确认数量已拉满，未购买", 0

    # ── ③ 数量拉满（读回的数量必须等于库存剩余数）
    qty = dialog["qty"]
    if qty != target:
        qty = _set_quantity_to(logger, hwnd, label, rect, dialog, target, stop_check)
    if qty != target:
        _close_overlays(logger, hwnd, label, stop_check)
        return QTY_NOT_MAX, f"购买数量没拉到库存上限（目标 {target}，读到 {qty}），未购买", 0

    # ── ④ 重读弹窗拿合计价；余额不够就不点「购买」
    _results, _rect2, fresh = _wait_state(logger, hwnd, stop_check, 3, _parse_buy_dialog)
    price = (fresh or {}).get("price")
    if price is None and dialog["price"] is not None:
        price = dialog["price"] * target          # 没读到合计就按单价 × 数量估
    if price is not None and balance_before is not None and price > balance_before:
        _close_overlays(logger, hwnd, label, stop_check)
        return INSUFFICIENT, f"「{card['name']}」瓦斯不足（余额 {balance_before:,} < 合计 {price:,}）", 0

    # ── ⑤ 点「购买」→ 等二次确认（或直接成交）
    if not dialog["buy"]:
        _close_overlays(logger, hwnd, label, stop_check)
        return NOT_CONFIRMED, "购买弹窗里找不到底部的「购买」按钮，未购买", 0
    state = None
    for attempt in (1, 2):
        if not _click_point(logger, hwnd, dialog["buy"], "弹窗「购买」", label):
            return CLICK_BLOCKED, "点击防护拒绝了点击「购买」，未购买", 0
        state = _wait_after_buy(logger, hwnd, stop_check)
        if state is not None:
            break
        if _stopped(stop_check):
            return STOPPED, "用户停止", 0
        logger.warning("[%s] 第 %s 次点「购买」后没有出现二次确认/成交", label, attempt)
    if state is None:
        _close_overlays(logger, hwnd, label, stop_check)
        return NOT_CONFIRMED, f"点「购买」两次都没出现二次确认或成交（{card['name']} × {target}）", 0

    if state[0] == "hint":
        hint = state[1] or {}
        ok_hint = hint.get("qty") == target and _name_consistent(str(hint.get("name") or ""), card["name"])
        if not ok_hint or not hint.get("confirm"):
            _close_overlays(logger, hwnd, label, stop_check)
            return HINT_MISMATCH, (
                f"二次确认文案与预期不符（读到「{hint.get('raw') or '?'}」，"
                f"预期购买 {target} 个【{card['name']}】），已取消"
            ), 0
        settled = (None, None, None)
        for attempt in (1, 2):
            if not _click_point(logger, hwnd, hint["confirm"], "二次确认「确认」", label):
                return CLICK_BLOCKED, "点击防护拒绝了点击「确认」", 0
            settled = _wait_state(logger, hwnd, stop_check, SETTLE_WAIT_SEC, _settled_parser)
            if settled[0] is not None:
                break
            if _stopped(stop_check):
                return STOPPED, "用户停止", 0
            logger.warning("[%s] 第 %s 次点「确认」后二次确认弹窗没消失", label, attempt)
        if settled[0] is None:
            _close_overlays(logger, hwnd, label, stop_check)
            return NOT_CONFIRMED, f"点「确认」两次后二次确认弹窗仍不消失（{card['name']} × {target}）", 0

    # ── ⑥⑦ 落定：关「获得物品」浮层（异环的浮层不点不散），等货架页稳定回来。
    # 落定状态机每轮重新分类、按状态派发——浮层比旧「查一眼」晚到也接得住
    #（2026-12-20 实跑事故：确认后 ~2.1s 才渲染的浮层被当「没有浮层」放行，弃单）。
    results, rect, kind = _settle_to_shelf(logger, hwnd, stop_check, label)
    if results is None:
        if _stopped(stop_check):
            return STOPPED, "用户停止", 0
        return PAGE_LOST, f"「{card['name']}」走完购买流程后货架页确认不了，后续商品未复核", 0
    if kind == "popup_stuck":
        return POPUP_STUCK, "「获得物品」浮层关不掉，无法继续采购", 0

    # ── ⑦ 成交复核：卡片从货架消失，或瓦斯余额减少
    after = _scan_cards(results, rect, ctx["patterns"])
    ctx["scan"] = after
    ctx["rect"] = rect
    balance_after = _read_currency(results, rect)
    if balance_after is not None:
        ctx["balance"] = balance_after
    if entry[1] is not None:
        gone = entry not in [(c["name"], c["stock_left"]) for c in after["cards"]]
    else:
        # 卡片上的「库存」当时没读到：退而比同名卡片的张数
        before_n = sum(1 for c in scan_before if c["name"] == card["name"])
        gone = sum(1 for c in after["cards"] if c["name"] == card["name"]) < before_n
    paid = balance_after is not None and balance_before is not None and balance_after < balance_before
    if not gone and not paid:
        return UNVERIFIED, (
            f"「{card['name']}」走完购买流程，但卡片仍在货架、瓦斯余额也没变"
            f"（{balance_before} → {balance_after}），疑似没成交"
        ), 0
    how = "卡片已从货架消失" if gone else "瓦斯余额减少"
    logger.info("[%s] 成交复核通过：%s（%s × %s，余额 %s → %s）", label, how, card["name"], target,
                balance_before, balance_after)
    return BOUGHT, f"{card['name']}×{target}", target


# ── 翻页（兜底）──────────────────────────────────────────────────────────

def _signature_changed(logger, hwnd, before) -> bool:
    """货架文字签名是否真的换了一批内容；拿不到签名时不假设滚动生效。"""
    after = _list_text_signature(logger, hwnd)
    if before is None or after is None:
        return False
    return _signatures_differ(before, after)


def _scrollbar_thumb(logger, hwnd) -> Optional[Tuple[int, int]]:
    """右缘滚动条滑块在窗口里的纵向范围 (y0, y1)；读不到返回 None。

    只读像素不点击：滑块是中性灰、轨道内芯深灰、轨道外侧是蓝色页面背景，
    三者在「近似无彩色 + 亮度带」上分得开（12-20 实帧顶部/底部两态都验过）。
    """
    try:
        from .ocr_click_tester import grab_screen

        rect = _rect_of(hwnd)
        if not rect:
            return None
        left, top, width, height = rect
        x0, x1 = int(left + width * SCROLLBAR_X0_FRAC), int(left + width * SCROLLBAR_X1_FRAC)
        y0 = int(top + height * TRACK_TOP_FRAC)
        y1 = int(top + height * (TRACK_BOTTOM_FRAC + AT_BOTTOM_TOL_FRAC))
        img = grab_screen(region=(x0, y0, max(4, x1 - x0), max(4, y1 - y0))).convert("RGB")
        px = img.load()
        w, h = img.size
        need = max(2, int(w * THUMB_MIN_COL_RATIO))
        best: Optional[Tuple[int, int]] = None
        run_start: Optional[int] = None
        for yy in range(h):
            gray = 0
            for xx in range(w):
                r, g, b = px[xx, yy][:3]
                if (max(r, g, b) - min(r, g, b) <= THUMB_NEUTRAL_TOL
                        and THUMB_LUM_MIN <= (r + g + b) // 3 <= THUMB_LUM_MAX):
                    gray += 1
            on = gray >= need
            if on and run_start is None:
                run_start = yy
            if run_start is not None and (not on or yy == h - 1):
                run_end = yy if on else yy - 1
                if best is None or run_end - run_start > best[1] - best[0]:
                    best = (run_start, run_end)
                run_start = None
        if best is None or (best[1] - best[0]) < height * THUMB_MIN_ROWS_FRAC:
            return None
        return (y0 + best[0] - top, y0 + best[1] - top)
    except Exception as exc:  # noqa: BLE001 - 读不到滑块按「不知道在哪」处理
        logger.debug("[%s] 读滚动条滑块失败: %s", DEFAULT_LABEL, exc)
        return None


def _scrollbar_at_bottom(logger, hwnd) -> bool:
    """滚动条是否已到底。滑块读不到时返回 False（= 不能当成已到底）。"""
    rect = _rect_of(hwnd)
    thumb = _scrollbar_thumb(logger, hwnd) if rect else None
    if thumb is None or not rect:
        return False
    return thumb[1] >= rect[3] * (TRACK_BOTTOM_FRAC - AT_BOTTOM_TOL_FRAC)


def _drag_scrollbar(logger, hwnd, label: str, stop_check) -> bool:
    """把右缘滚动条滑块往下拖一截（滚轮对网格无效时的兜底）。"""
    rect = _rect_of(hwnd)
    if not rect:
        return False
    left, top, width, height = rect
    x = int(left + width * (SCROLLBAR_X0_FRAC + SCROLLBAR_X1_FRAC) / 2)
    thumb = _scrollbar_thumb(logger, hwnd)
    if thumb is not None:
        y_start = int(top + (thumb[0] + thumb[1]) / 2)
    else:
        y_start = int(top + height * THUMB_TOP_CENTER_FRAC)   # 读不到滑块：按顶部态试一次
    y_end = int(top + height * (TRACK_BOTTOM_FRAC - AT_BOTTOM_TOL_FRAC))
    if y_end - y_start < height * 0.05:
        return False       # 滑块已经在底端，没什么可拖
    ok = _drag(logger, hwnd, (x, y_start), (x, y_end), label, stop_check)
    _sleep(0.6, stop_check)
    return ok


def _scroll_page_down(logger, hwnd, label: str, sig_before, stop_check) -> bool:
    """货架下翻一屏，返回内容是否真的变了（滚轮 → 拖滚动条两道）。"""
    if not _scroll_shop_list(logger, hwnd, SCROLL_STEP, SCROLL_ANCHOR, stop_check):
        return False
    if _signature_changed(logger, hwnd, sig_before):
        return True
    logger.info("[%s] 滚轮没让货架内容变化，改拖右缘滚动条", label)
    if not _drag_scrollbar(logger, hwnd, label, stop_check):
        return False
    return _signature_changed(logger, hwnd, sig_before)


# ── 主循环 ───────────────────────────────────────────────────────────────

def _recover_to_shelf(logger, hwnd, step, label, scales, confidences, stop_check,
                      *, force_reenter: bool = False) -> bool:
    """页面级失败后把现场救回猎人交易所货架页（白荆式回退：判页 → 按状态归位）。

    先逐层关遮挡（浮层 / 弹窗，很多失败只是被「获得物品」盖住，关掉即回）；
    关不回来、或调用方要求强制重进（货架滚不动时页面本身是好的，必须重进让
    滚动位置归零），才走完整导航：ESC 菜单 → 商城 → 猎人交易所 → 等货架页可确认。
    """
    if _stopped(stop_check):
        return False
    if not force_reenter and _close_overlays(logger, hwnd, label, stop_check):
        return True
    logger.warning("[%s] 关遮挡回不到货架页，按 ESC 菜单重进商城导航", label)
    if not _open_exchange_page(logger, hwnd, step, label, scales, confidences, stop_check)[0]:
        return False
    results, _rect = _wait_shelf_ready(logger, hwnd, stop_check, label)
    return results is not None


def _buy_out_all(logger, hwnd, step: Dict, patterns, label: str, scales, confidences,
                 stop_check) -> Tuple[bool, str]:
    """循环「扫描 → 买掉最左上角目标卡 → 复核」，直到翻到底都没有目标。

    页面级失败（PAGE_LOST / POPUP_STUCK / NOT_CONFIRMED / UNVERIFIED）与货架
    滚动死路不再直接弃单：先 `_recover_to_shelf` 现场恢复（上限
    MAX_PAGE_RECOVERIES），恢复后重扫货架接着买——买空的卡已从货架消失，不会
    重复扣钱；2026-12-20 第一次实跑就是买成 1 张后被浮层竞态弃单。
    """
    try:
        max_buys = max(1, int(step.get("max_buys", DEFAULT_MAX_BUYS) or DEFAULT_MAX_BUYS))
    except (TypeError, ValueError):
        max_buys = DEFAULT_MAX_BUYS
    ctx: Dict[str, Any] = {"label": label, "patterns": patterns, "balance": None, "rect": None,
                           "scan": {"cards": [], "cards_total": 0, "cards_named": 0}, "skipped": set()}
    bought_cards = 0
    units_by_item: Dict[str, int] = {}
    skipped_notes: List[str] = []
    cards_total = cards_named = 0
    reached_bottom = False
    scrolls = 0
    recoveries = 0

    def _fail(detail: str) -> Tuple[bool, str]:
        done = f"（此前已买空 {bought_cards} 张卡）" if bought_cards else ""
        return False, detail + done

    def _resume_after_recovery() -> None:
        # 重进商城后货架回到顶部：翻页/到底状态一并归零，重新按「最左上角」推进
        nonlocal scrolls, reached_bottom
        scrolls = 0
        reached_bottom = False

    while True:
        if _stopped(stop_check):
            return _fail("用户停止")
        results, rect = _wait_shelf_ready(logger, hwnd, stop_check, label)
        if results is None:
            # 等不到货架页（页面被切走 / 弹窗关不掉）：先现场恢复再弃单——上一张
            # 卡可能刚买成，弃单会让剩余商品全部漏扫。
            detail = "猎人交易所货架页无法确认（页面被切走或弹窗关不掉），后续商品未扫描"
            if recoveries < MAX_PAGE_RECOVERIES:
                recoveries += 1
                logger.warning("[%s] %s；尝试现场恢复（第 %s/%s 次）",
                               label, detail, recoveries, MAX_PAGE_RECOVERIES)
                if _recover_to_shelf(logger, hwnd, step, label, scales, confidences, stop_check):
                    _resume_after_recovery()
                    continue
            return _fail(detail)
        scan = _scan_cards(results, rect, patterns)
        ctx["scan"] = scan
        ctx["rect"] = rect
        cards_total += scan["cards_total"]
        cards_named += scan["cards_named"]
        balance = _read_currency(results, rect)
        if balance is not None:
            ctx["balance"] = balance
        targets = [
            card for card in scan["cards"]
            if (card["stock_left"] is None or card["stock_left"] > 0)
            and (card["name"], card["stock_left"]) not in ctx["skipped"]
        ]
        if not targets:
            if reached_bottom:
                break
            # 先看滑块：已经在底端就没有更多商品可扫（短货架 / 重排后自动回底），
            # 不必再滚——滚轮在底端的回弹偶发改变 OCR 签名，会白滚到熔断误报。
            if _scrollbar_at_bottom(logger, hwnd):
                logger.info("[%s] 货架已到底，没有可兑换的目标商品", label)
                reached_bottom = True
                break
            if _scroll_page_down(logger, hwnd, label, _list_text_signature(logger, hwnd), stop_check):
                scrolls += 1
                if scrolls > MAX_SCROLLS:
                    return _fail(f"货架翻页 {scrolls} 次后仍未到底，疑似滚动异常，已停止")
                continue
            # 滚轮、拖滚动条都没让内容变化：到底是「本来就在底端」还是「网格不吃
            # 滚动」只能靠滑块位置区分——后者下方商品根本没扫到，绝不能当买完。
            if _scrollbar_at_bottom(logger, hwnd):
                logger.info("[%s] 货架已到底，没有可兑换的目标商品", label)
                reached_bottom = True
                break
            detail = "货架滚不动且无法确认已到底部（滚动条滑块读不到或不在底端），下方商品未扫描"
            if recoveries < MAX_PAGE_RECOVERIES:
                # 先现场恢复再弃单（12-20 第二次实跑死在这）：重进商城让滚动归零，
                # 下方商品重新滚进来；恢复不了才认失败。
                recoveries += 1
                logger.warning("[%s] %s；尝试现场恢复（第 %s/%s 次，重进商城）",
                               label, detail, recoveries, MAX_PAGE_RECOVERIES)
                if _recover_to_shelf(logger, hwnd, step, label, scales, confidences,
                                     stop_check, force_reenter=True):
                    _resume_after_recovery()
                    continue
            return _fail(detail)
        if bought_cards >= max_buys:
            return _fail(f"成交 {bought_cards} 张后超过单次上限 {max_buys}，货架仍有目标，疑似有卡片买完不消失")
        card = targets[0]
        code, detail, units = _buy_out_card(logger, hwnd, card, ctx, stop_check)
        if code == BOUGHT:
            bought_cards += 1
            units_by_item[card["item"]] = units_by_item.get(card["item"], 0) + units
            logger.info("[%s] 已买空 %s（累计 %s 张）", label, detail, bought_cards)
        elif code == INSUFFICIENT:
            # 稳定的业务事实：这张卡本版本买不了，记下来跳过，不让循环原地打转
            ctx["skipped"].add((card["name"], card["stock_left"]))
            skipped_notes.append(detail)
            logger.warning("[%s] %s，跳过这张卡", label, detail)
        else:
            logger.error("[%s] %s", label, detail)
            if code not in RECOVERABLE_CODES or recoveries >= MAX_PAGE_RECOVERIES:
                return _fail(detail)
            # 页面级失败先现场恢复（关遮挡 / 重进商城），回来重扫货架接着买：
            # 买空的卡已消失不会重复买；没买成的卡会再次进购买链路（各道闸照走）。
            recoveries += 1
            logger.warning("[%s] %s；尝试现场恢复（第 %s/%s 次）",
                           label, detail, recoveries, MAX_PAGE_RECOVERIES)
            if not _recover_to_shelf(logger, hwnd, step, label, scales, confidences, stop_check):
                return _fail(detail + "；现场恢复后货架页仍确认不了")
            _resume_after_recovery()
            continue

    if bought_cards == 0 and not skipped_notes and cards_named < cards_total * OCR_READABLE_RATIO:
        return False, (
            f"货架卡片名识别率过低（{cards_named}/{cards_total} 张读不出商品名），"
            f"无法确认目标商品真的不在货架上"
        )
    parts = [f"{name} {units}" for name, units in units_by_item.items()]
    summary = f"已买空 {bought_cards} 张卡（{'、'.join(parts)}）" if bought_cards else "货架上没有可兑换的目标商品"
    if skipped_notes:
        return False, "瓦斯不足未买：" + "；".join(skipped_notes) + "。" + summary
    return True, summary


def buy_hunter_exchange(logger: logging.Logger, hwnd: int, step: Dict, *, scales, confidences,
                        stop_check: Optional[Callable[[], bool]] = None) -> Tuple[bool, str]:
    """执行「商城 → 猎人交易所」全量兑换（NTE_VERSION_SHOP 的最后一步）。

    step 字段：
    - items: [{"name", "match"?}]，match 缺省 exact、suffix = 卡名以它结尾；
      为空时记一条日志直接返回成功（与 monthly_exchange 的空清单语义一致）
    - log_label: 日志前缀（缺省「猎人交易所」）
    - shop_entry_template / shop_entry_text: 主菜单商店入口（模板优先，OCR 兜底）
    - nav_text / nav_region_frac: 左列导航文字与搜索区域（窗口比例）
    - max_buys: 单次运行最多成交几张卡（缺省 40，防「买完不消失」无限扣钱）
    - exit_marker_template: 买完后确认已回主世界的模板（缺省按 ESC 两次兜底）

    返回 (是否成功, 摘要)。只有清单里的目标卡全部买空（或本来就不在货架上）才成功。
    """
    label = str(step.get("log_label") or DEFAULT_LABEL).strip() or DEFAULT_LABEL
    patterns = _compile_items(step.get("items"))
    if not patterns:
        logger.info("[%s] 兑换清单为空，本次跳过（不打开商店）", label)
        return True, "兑换清单为空，跳过"

    if _stopped(stop_check):
        return False, "用户停止"

    page_ok, page_msg = _open_exchange_page(logger, hwnd, step, label, scales, confidences, stop_check)
    if not page_ok:
        return False, page_msg

    # 导航点过 ≠ 到了目标页：必须看到「TYCOON LEVEL」页头 +「库存」卡片行才往下买
    # （等页期间挂着登录奖励 / 上轮遗留的浮层也顺手关掉）
    results, _rect = _wait_shelf_ready(logger, hwnd, stop_check, label)
    if results is None:
        if _stopped(stop_check):
            return False, "用户停止"
        return False, "未确认进入猎人交易所（没看到「TYCOON LEVEL」页头与「库存」卡片行），未购买"

    capture_shop_evidence(logger, hwnd, flow_label=label, stage="采购前")

    ok, detail = _buy_out_all(logger, hwnd, step, patterns, label, scales, confidences, stop_check)

    capture_shop_evidence(logger, hwnd, flow_label=label, stage="采购后", summary=detail, annotate=True)
    if ok:
        _leave_to_main_world(logger, hwnd, step, label, scales, confidences, stop_check)
    else:
        # 失败时不按 ESC 回主世界：run_flow 的失败取证马上要拍当前画面，把真实的
        # 卡点现场（浮层 / 弹窗 / 货架）留给取证图。2026-12-20 事故里失败取证图是
        # ESC 两次之后的主界面+手机菜单，卡点画面全丢，只能靠 monthly_shop 的
        # 采购后截图反推。
        logger.info("[%s] 未全部完成，跳过「回主世界」收尾，保留现场给失败取证", label)
    if _stopped(stop_check):
        return False, "用户停止 | " + detail
    return ok, detail
