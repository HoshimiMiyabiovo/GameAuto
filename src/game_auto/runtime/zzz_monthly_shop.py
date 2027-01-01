"""绝区零后勤商店每月采购（2026-10-21）。

由 ZZZ_MONTHLY 流程的「后勤商店采购」步骤（action=zzz_shop_buy）驱动，
业务参数（页签/商品/数量）全在 flow_configs.json 的 step.shop_groups，
本模块只含交互逻辑，不含购买清单。

交互模型（按 2026-10-21 截图实测）：
- 打开商店默认停在「哨站后勤」页；「协会物资」需点左侧页签切换
- 点商品图标 → 弹「兑换确认」→ 点「确认」→ 弹窗关闭；弹窗默认兑换数量 ×1，
  因此买 N 个 = N 轮「点商品 → 确认」，不操作数量控件（最稳）
- 已达上限的商品点击后不弹窗（确认按钮不出现），此时跳过该商品剩余次数
- 商品定位：优先模板；模板缺失或未命中时用 item.ocr_text 做 OCR 文字定位兜底
  （点文字中心，商品卡整卡为热区），用于暂无模板图的新商品

模板路径统一经 _abs_template 锚定到项目根目录（与 _normalize_flow_paths 同规则），
flow 配置里写相对路径「assets/templates\\xxx.png」即可。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from ..settings.paths import (
    WORKFLOW_DB_PATH,
    is_production_data_path,
    is_test_process,
    resolve_template_path as _abs_template,
)
from .monthly_shop_evidence import capture_shop_evidence
from .ui_coords import CONFIRM_MIN_Y_RATIO


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

LOGGER = logging.getLogger("GameAutomation")

ITEM_TIMEOUT_SEC = 20        # 商品图标匹配超时（轮询）
OCR_TIMEOUT_SEC = 25         # OCR 文字定位超时（轮询，单次识别 1-3s）
CONFIRM_TIMEOUT_SEC = 15     # 点商品后等确认按钮出现
CONFIRM_GONE_SEC = 10        # 点确认后等弹窗关闭
TAB_TIMEOUT_SEC = 20         # 页签匹配超时（切换用）
TAB_SELECTED_TIMEOUT_SEC = 10  # 目标页签选中态确认超时
SETTLE_SEC = 0.8             # 点击后画面稳定等待
TAB_SWITCH_SETTLE_SEC = 2.0  # 页签切换后等待
# 兑换成功后的「获得物品」浮层（原神/崩铁都有，中间偏下显示"纠缠之缘×1"）。
# 2026-11-03 实锤：第 1 个买完后浮层还挂着，第 2 次的 OCR 直接命中浮层上的商品名
# （原神日志：纠缠之缘 @ (960,607)，正是浮层位置，不是卡片），点过去没有弹窗 →
# 被 `_buy_once` 判成"已达上限"，于是纠缠之缘/相遇之缘各只买 1 个（采购前后截图
# 5→4），却记录 1/5 当成功。这里买完先等浮层消失再让下一次定位。
POST_BUY_SETTLE_SEC = 2.5
# 第一次点商品后没等到确认弹窗时的重试间隔：等「获得物品」浮层散掉再定位一次。
RETRY_SETTLE_SEC = 2.0
# 2026-11-05 异环实锤：它的「获得物品」浮层写着「点击空白区域关闭」，
# **不会自动散掉**（原神/崩铁的浮层会自动消失，所以 2.5s 的等待以前够用）。
# 浮层一直盖在商品卡上，下一轮定位/点击全落在浮层 → 质感骰子 1/5、
# 三重钥匙 0/20，还被当成「已达上限」写进成功报告与月度标记。
# 2026-11-10 实锤：绝区零后勤商店的成功弹窗与异环不同——OCR 只读到一个词
# 「获得」（没有「物品」后缀），中间商品名（音擎残芯）、底部「确认」。词表
# 不命中「获得」时 `_dismiss_reward_popup` 会当"没有浮层"直接放行，弹窗盖住
# 商品卡导致后续全部定位失败（0848 采购前 47 个文字块 → 0851 采购后只剩 3 块）。
# 「获得」做子串匹配足够特异：游戏内大世界/商店页没有独立的「获得」二字，
# 命中的都是「获得物品」或 ZZZ 的「获得」弹窗。
REWARD_POPUP_TEXTS = ("获得物品", "获得", "点击空白区域关闭")
# 2026-11-10 实锤：绝区零后勤商店的成功弹窗底部是「确认」按钮（OCR 三行：
# 获得 / 音擎残芯 / 确认），且没有「点击空白区域关闭」提示——点右下角空白
# 根本关不掉（旧代码就是在这条路上空转 3 次仍判"没有浮层"放行）。
# 异环浮层没有确认按钮，仍走空白关闭，两条路径靠 OCR 命中分派。
REWARD_CONFIRM_TEXTS = ("确认", "购买", "确定")
# 浮层是居中大卡片，右下角是明确的空白区（避开左侧导航、顶部页签、商品卡）。
REWARD_POPUP_DISMISS_FRAC = (0.92, 0.93)
REWARD_POPUP_DISMISS_TRIES = 3
REWARD_POPUP_SETTLE_SEC = 0.8

# 2026-11-06 提权实机（data/artifacts/zzz_stage1.py）反复踩到：兑换确认弹窗的
# **标题**就叫「兑换确认」@y≈316，真正的确认按钮在弹窗**底部** @y≈763（1080p）。
# OCR 按「确认」找会先命中标题，点上去库存一点没扣，看起来却像"点了确认"。
# 正式代码以前只走 confirm_template，模板失配时既没有 OCR 兜底，也不校验命中点
# 是否在底部；11-06 上午 #201「加密母带 0/5（确认后弹窗未关）」即此通道。
# 口径与探针一致：只认窗口下部（ui_coords.CONFIRM_MIN_Y_RATIO = 700/1080）的按钮词，
# 模板命中也必须过同一道闸；比例按窗高换算，换 4K / 开 DSR 都不失效。
CONFIRM_BUTTON_TEXTS = ("确认", "购买", "确定")
CONFIRM_OCR_MIN_CONF = 0.4
CONFIRM_TEMPLATE_FIRST_SEC = 5                       # 模板先短轮询，失配立刻转 OCR
CONFIRM_OCR_RETRY_SEC = CONFIRM_TIMEOUT_SEC - CONFIRM_TEMPLATE_FIRST_SEC
CONFIRM_GONE_POLL_SEC = 0.5
CONFIRM_GONE_NEAR_FRAC = 0.04    # 「按钮还在原位」的容差（窗口宽/高比例）

EXIT_MAX_ESC = 3             # 采购完最多按几次 ESC 回主世界
EXIT_CHECK_SEC = 5           # 每次 ESC 后等主世界特征出现的超时

# 单次购买结果
BOUGHT = "bought"                # 买成功 1 个
NO_POPUP = "no_popup"            # 点商品后无弹窗（大概率已达上限）
NOT_FULL = "not_full"            # 点商品无弹窗，但页面还显示有剩余（中断，未买满）
ITEM_MISSING = "item_missing"    # 商品图标匹配不到
CONFIRM_GONE_FAIL = "confirm_gone_fail"  # 点了确认但弹窗不关（如余额不足换了提示）
REWARD_POPUP_STUCK = "reward_popup_stuck"  # 「获得物品」浮层关不掉，后续采购不可信
PURCHASE_UNVERIFIED = "purchase_unverified"  # 点完确认但余额/库存没变，疑似假成功
STOPPED = "stopped"              # 用户请求停止
# 定位到的卡片是「不限购」常驻商品，不是本月折扣券 —— 不点击，由上层结合售罄标记收口。
NON_MONTHLY_CARD = "non_monthly_card"
# 定位到的卡片自己就挂着「已售罄」= 本月份额买完的正证据（含用户手动买完），不点击。
# 与 NON_MONTHLY_CARD 分开：那个只是"这张不是月度券"，还得再找一次月度券的售罄标记。
SOLD_OUT = "sold_out"
# 卡片价格显示红字 = 货币买不起（2026-12-06 蓝色星原实锤，见 _afford_shortage）。
# 与 CONFIRM_GONE_FAIL 区分开：这是"没钱"这条稳定的业务事实，不是界面异常，
# 日志与失败摘要要能一眼看出来，别再把用户引到"弹窗卡住"的死胡同。
INSUFFICIENT_CURRENCY = "insufficient_currency"
# 2027-01-01：数量控件读回的数字比目标大（点了确认就会多花货币）——中止该商品，
# 不确认购买；与"确认后弹窗未关"分开，日志能一眼看出是数量没设对。
QUANTITY_MISMATCH = "quantity_mismatch"

# ── 兑换弹窗数量控件（2027-01-01 绝区零）──────────────────────────────────
# 用户反馈「绝区零商店你一个一个买啊？你打算买到什么时候」：ZZZ 的「兑换确认」弹窗
# 自带数量滑条 + 减/加圆钮（弹窗默认 ×1），以前买 N 个 = N 轮「点商品 → 确认」，
# 10 个日常业绩要开 10 次弹窗、等 10 次获得浮层。step.quantity_control 启用后：
# OCR 读「兑换数量×N」「月剩余×M」→ 目标 = min(count, M) → 连点加号（点多了用
# 减号退）→ 读回数量等于目标才点确认，一次买完。
# 坐标实测自 2026-11-01 实机弹窗参考图
# data/artifacts/ref_zzz_signal_resonance_dialog_20261101.png（1919x1079）：
# 「兑换数量×1」@(952,605)、加号圆钮 @(1272,672)、减号圆钮 @(645,672)、
# 「月剩余×5」@(960,700)。比例按窗口换算，16:9 换分辨率不失效。
# 读不到「兑换数量」或读回失准时退回旧的一轮一个口径（少买但绝不超买）。
QUANTITY_CLICK_INTERVAL_SEC = 0.15   # 连点 +/- 的间隔（Unity 按钮需逐次触发）
QUANTITY_SETTLE_SEC = 0.35           # 点完数量后等数字刷新
QUANTITY_READ_SETTLE_SEC = 0.2       # 首次没读到弹窗文字时的重读间隔
QUANTITY_READ_TRIES = 2              # 读「兑换数量」失败后的重读次数
QUANTITY_ADJUST_ROUNDS = 3           # 读回 → 补点/退点的最大校正轮数

# 2026-12-03 实机（#630 / #638，两次同型）：绝区零「邦布币」页改版后，主货架多出一张
# **常驻「不限购」邦布券**（原价 40 邦布币），月度 5 折券挪到底部「珍藏兑换」条，
# 买完显示「已售罄」。邦布券模板只裁了图标区、两张卡图标相同 → 命中常驻券照点，
# 每次白扣 40 币；而页面上 4 张带「月剩余」的卡（礼盒1/冷却液10/控件25/玛瑟尔1）
# 一个数字没变，签名恒为 (1,1,10,25) → 又被防假成功判失败，月度标记永不落，
# 下次批次再扣 40。护栏：点之前读卡片附近文字，命中「不限购」= 这不是月度券。
NON_MONTHLY_MARKERS = ("不限购",)
# OCR 实测（12-03 同一张图两次识别）：游戏内窗口截图读成「已售罄」(1.00)，
# 重跑图片读成「已售帮」(0.88) ——「罄」字识别不稳，只写精确串会时灵时不灵。
# 2027-01-01 实测（#1143）：绝区零后勤商店「协会物资」买满的卡片留在货架上
# 只写「限购×0」（不消失也不写「已售罄」），「哨站后勤」常驻限满卡写「已达上限」，
# 点进限购×0 灰卡后弹出「兑换确认 / 已售罄 / 限购×0 / 灰色不可点确认」弹窗。
SOLD_OUT_MARKERS = ("已售罄", "已售帮", "售罄", "已达上限")
_ZERO_LIMIT_RE = re.compile(r"(?:本月限购|限购|月[剩制]余)[:：×xX*+]?0(?:\D|$)")

# 绝区零「兑换确认」弹窗右上角红 × 按钮（实测 2026-11-01 1919x1079 @(0.6821,0.2874)
# 与 2027-01-01 960x540 @(0.6814,0.2865)）及弹窗中心识别区（排除背景边缘卡片）
DIALOG_CLOSE_FRAC = (0.682, 0.287)
DIALOG_OCR_BOX_FRAC = (0.25, 0.22, 0.75, 0.80)
DIALOG_CLOSE_SETTLE_SEC = 0.6

# 「本月已经买过」的四种表现，都不计失败（2026-11-01 / 2026-12-03 / 2027-01-01）：
#   1. 点了商品不出弹窗 —— 已达上限
#   2. 页面上根本看不到商品 —— 到上限后商店直接不展示该商品
#   3. 只剩「不限购」常驻券且月度券已售罄 —— 月度份额买完（含用户手动买完）
#   4. 本月前次已买完（WorkflowDB 当月逐项记录已确认）后撤架 —— 中途中断重跑时不再判错
# 买之前已确认进对页签，所以"看不到"按已购买处理，不是失败。
ALREADY_BOUGHT_REASONS = (
    "已达上限或无弹窗",
    "页面上没看到该商品，按已购买处理",
    "月度券已售罄，按本月已完成处理",
    "本月前次已买完，按已购买处理",
)

# ── 「买不起」判据（2026-12-06 蓝色星原 #680 实锤）─────────────────────────
# 事故链：星轨余额 30、璀璨/析光忆痕单价 90 → 卡片价格「90」是**红字**（可买的
# 10 是白字）→ 点「兑换」什么都不会发生 → 面板不关 → 旧判据报「确认后弹窗未关」，
# 日志完全看不出是没钱，连续三天（12-04/05/06）同一个坑。
# 这里用游戏自己给的信号：价格数字的红/白。只按价格数字的 OCR box 取色，不认货币
# 图标（蓝原顶部三格货币靠图标区分容易认错），红像素占比过阈值才算"买不起"。
AFFORD_PRICE_DX_FRAC = 0.09        # 价格行相对商品卡心的横向容差（窗口宽比例）
AFFORD_PRICE_DY_MIN_FRAC = 0.05    # 价格行在卡心下方的最小偏移（窗口高比例）
AFFORD_PRICE_DY_MAX_FRAC = 0.30    # 最大偏移（再往下就是下一排卡了）
AFFORD_PRICE_MIN_CONF = 0.5        # 价格数字的 OCR 置信度下限
AFFORD_RED_MIN = 110               # 红色通道下限（防止暗背景/灰字误算成红）
AFFORD_RED_DOMINANCE = 45          # R 比 max(G,B) 至少高这么多才算"红字"
AFFORD_MIN_RED_RATIO = 0.02        # box 内红像素占比阈值（白字实测 ≈0，红字 >0.1）
AFFORD_CURRENCY_REGION_FRAC = (0.60, 0.0, 1.0, 0.065)  # 顶部货币条（窗口比例）

# 成交判据按数字走时（step.confirm_verify_numbers）的轮询间隔：读「本月限购」
# 签名很贵（整窗 OCR ~250ms），0.6s 足够覆盖面板刷新又不烧 CPU。
PURCHASE_NUMBER_POLL_SEC = 0.6
QUANTITY_MAX_TIMEOUT_SEC = 3       # 找弹窗数量 MAX 的模板轮询上限（失配马上转比例兜底）


def _locate(
    hwnd: int,
    template: str,
    scales,
    confidences,
    timeout_sec: int,
    stop_check: Optional[Callable[[], bool]] = None,
    interval: float = 0.5,
    use_color: bool = False,
) -> Optional[Tuple[int, int]]:
    """轮询匹配模板，命中返回窗口局部中心坐标，超时/停止返回 None。

    use_color=True 走三通道匹配：只对「灰度分不开、颜色是唯一判据」的商品开
    （异环红/蓝骰子灰度互匹配 0.976，彩色 0.689）。
    """
    from .foreground_flow_runner import _focus_window, _locate_template_in_window

    end = time.time() + max(1, int(timeout_sec))
    while time.time() < end:
        if stop_check is not None and stop_check():
            return None
        _focus_window(hwnd)
        center = _locate_template_in_window(
            hwnd, template, scales, confidences, use_color=use_color,
        )
        if center:
            return center
        if not _sleep(interval, stop_check):
            return None
    return None


def _wait_gone(
    hwnd: int,
    template: str,
    scales,
    confidences,
    timeout_sec: int,
    stop_check: Optional[Callable[[], bool]] = None,
    interval: float = 0.5,
) -> bool:
    """轮询等待模板消失（弹窗关闭）。超时返回 False。"""
    from .foreground_flow_runner import _locate_template_in_window

    end = time.time() + max(1, int(timeout_sec))
    while time.time() < end:
        if stop_check is not None and stop_check():
            return False
        if _locate_template_in_window(hwnd, template, scales, confidences) is None:
            return True
        if not _sleep(interval, stop_check):
            return False
    return False


def _locate_ocr(
    logger: logging.Logger,
    hwnd: int,
    text: str,
    timeout_sec: int,
    stop_check: Optional[Callable[[], bool]] = None,
    interval: float = 0.5,
) -> Optional[Tuple[int, int]]:
    """轮询用 OCR 定位目标文字（无模板商品的兜底），命中返回窗口局部中心坐标。"""
    from .foreground_flow_runner import _focus_window, _ocr_locate_in_window

    end = time.time() + max(1, int(timeout_sec))
    while time.time() < end:
        if stop_check is not None and stop_check():
            return None
        _focus_window(hwnd)
        center = _ocr_locate_in_window(logger, hwnd, text)
        if center:
            return center
        if not _sleep(interval, stop_check):
            return None
    return None


def _confirm_min_local_y(hwnd: int, ratio=None) -> Optional[int]:
    """「底部确认按钮」的窗口局部 y 下界；窗口尺寸取不到返回 None（不猜测，放行）。

    `ui_coords.min_confirm_y` 吃 (l,t,r,b) 且返回**屏幕** y；这里 `_window_rect`
    返回 (l,t,w,h)，点击坐标又全是**窗口局部**，所以直接用比例乘窗高，不混两套口径。
    取不到 rect（窗口最小化/测试桩）时返回 None：宁可保持旧行为，也不凭空拦掉购买。
    """
    from .foreground_flow_runner import _window_rect

    rect = _window_rect(hwnd)
    if not rect:
        return None
    try:
        value = float(ratio if ratio is not None else CONFIRM_MIN_Y_RATIO)
    except (TypeError, ValueError):
        value = CONFIRM_MIN_Y_RATIO
    if not 0.0 < value < 1.0:
        value = CONFIRM_MIN_Y_RATIO
    return int(rect[3] * value)


def _confirm_bottom_region(hwnd: int, min_y: Optional[int]):
    """只扫弹窗底部的 OCR 区域（屏幕绝对 l,t,w,h）；标题「兑换确认」根本进不来。"""
    from .foreground_flow_runner import _window_rect

    rect = _window_rect(hwnd)
    if not rect:
        return None
    left, top, width, height = rect
    cut = min_y if min_y is not None else 0
    return (left, top + cut, width, max(1, height - cut))


def _ocr_bottom_confirm(
    logger: logging.Logger,
    hwnd: int,
    min_y: Optional[int],
    timeout_sec: int,
    stop_check: Optional[Callable[[], bool]],
    texts: Optional[Sequence[str]] = None,
) -> Tuple[Optional[Tuple[int, int]], Optional[str]]:
    """OCR 兜底找底部确认按钮，返回 (窗口局部坐标, 命中文本)；找不到返回 (None, None)。

    与 11-06 实机探针同口径：按钮词 + 置信度 + 底部区域。region 已把标题截掉，
    坐标仍按 `_ocr_scan` 契约减窗口原点换算回局部坐标再交给 `_click_window_local`。

    texts：按钮词表覆盖（蓝色星原弹窗按钮是「兑换」，不在通用词表里）。
    """
    from .foreground_flow_runner import _window_rect
    from .ocr_click_tester import ocr_window_content

    words = tuple(texts or CONFIRM_BUTTON_TEXTS)
    rect = _window_rect(hwnd)
    if not rect:
        return None, None
    left, top, _width, _height = rect
    region = _confirm_bottom_region(hwnd, min_y)
    end = time.time() + max(1, int(timeout_sec))
    while time.time() < end:
        if stop_check is not None and stop_check():
            return None, None
        try:
            items = ocr_window_content(logger, hwnd=hwnd, region=region) or []
        except Exception as exc:  # noqa: BLE001 - OCR 失败按未命中处理，下一轮重试
            LOGGER.debug('[商店采购] 底部确认按钮 OCR 失败: %s', exc)
            items = []
        cands = []
        for item in items:
            text = str(item.get("text") or "")
            if not any(word in text for word in words):
                continue
            if float(item.get("confidence") or 0) < CONFIRM_OCR_MIN_CONF:
                continue
            center = item.get("center") or (0, 0)
            local = (int(center[0]) - left, int(center[1]) - top)
            if min_y is not None and local[1] < min_y:
                continue
            cands.append((float(item.get("confidence") or 0), local, text))
        if cands:
            cands.sort(key=lambda c: (-c[0], c[1][1]))
            _conf, local, text = cands[0]
            return local, text
        if not _sleep(CONFIRM_GONE_POLL_SEC, stop_check):
            return (None, None)
    return None, None


def _locate_confirm_button(
    logger: logging.Logger,
    hwnd: int,
    template: str,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
    min_y_ratio=None,
    texts: Optional[Sequence[str]] = None,
) -> Tuple[Optional[Tuple[int, int]], Optional[str]]:
    """定位确认按钮 → (窗口局部坐标, "template"/"ocr")；找不到 → (None, None)。

    模板命中**必须**在弹窗底部；命中标题区（y < 下界）或模板失配一律转 OCR 底部兜底。
    模板只先等 CONFIRM_TEMPLATE_FIRST_SEC，剩下的时间留给 OCR，总时长仍是
    CONFIRM_TIMEOUT_SEC，不拖慢「弹窗出得慢」的场景。
    texts：按钮词表覆盖（蓝色星原弹窗按钮是「兑换」）。
    """
    min_y = _confirm_min_local_y(hwnd, min_y_ratio)
    center = _locate(
        hwnd, template, scales, confidences, CONFIRM_TEMPLATE_FIRST_SEC, stop_check,
    )
    if center and (min_y is None or center[1] >= min_y):
        return center, "template"
    if center:
        logger.warning(
            '[商店采购] 确认按钮模板命中 y=%s < 底部下界 %s，疑似弹窗标题「兑换确认」，不点击，改走 OCR 底部兜底', center[1], min_y
        )
    else:
        logger.info("[商店采购] 确认按钮模板未命中，改走 OCR 底部兜底")
    local, text = _ocr_bottom_confirm(
        logger, hwnd, min_y, CONFIRM_OCR_RETRY_SEC, stop_check, texts=texts,
    )
    if local:
        logger.info('[商店采购] OCR 命中底部确认按钮「%s」@ %s', text, local)
        return local, "ocr"
    return None, None


def _confirm_button_still_at(
    logger: logging.Logger,
    hwnd: int,
    point: Tuple[int, int],
    min_y: Optional[int],
    texts: Optional[Sequence[str]] = None,
) -> bool:
    """点完确认后，原位置附近是否还看得到同一个底部按钮（= 弹窗没关）。"""
    from .foreground_flow_runner import _window_rect
    from .ocr_click_tester import ocr_window_content

    words = tuple(texts or CONFIRM_BUTTON_TEXTS)
    rect = _window_rect(hwnd)
    if not rect:
        return False
    left, top, width, height = rect
    tol = max(20, int(max(width, height) * CONFIRM_GONE_NEAR_FRAC))
    try:
        items = ocr_window_content(
            logger, hwnd=hwnd, region=_confirm_bottom_region(hwnd, min_y),
        ) or []
    except Exception as exc:  # noqa: BLE001 - 取不到证据就不拦，交给模板 _wait_gone
        LOGGER.debug('[商店采购] 确认按钮消失复核 OCR 失败: %s', exc)
        return False
    for item in items:
        text = str(item.get("text") or "")
        if not any(word in text for word in words):
            continue
        if float(item.get("confidence") or 0) < CONFIRM_OCR_MIN_CONF:
            continue
        center = item.get("center") or (0, 0)
        local = (int(center[0]) - left, int(center[1]) - top)
        if min_y is not None and local[1] < min_y:
            continue
        if abs(local[0] - point[0]) <= tol and abs(local[1] - point[1]) <= tol:
            return True
    return False


def _read_verify_signature(
    logger: logging.Logger,
    hwnd: int,
    verify: Optional[Dict],
):
    """读「月剩余/本月限购/本月库存」等数字当购买证据，返回排序后的数字元组。

    11-06 实机教训：只看「确认按钮点过了」会假成功（前两次库存 3/5、20/20 一点
    没变，靠截图对比才发现）。这里不依赖任何坐标——整窗 OCR 里凡是命中配置标签
    的数字全收进签名，真买了签名必变；**读不到就返回 None 保守放行**，避免弹窗
    遮罩 / 浮层遮挡 / 别的游戏没有这个标签时误判成失败。
    """
    if not isinstance(verify, dict) or not verify:
        return None
    labels = [str(t).strip() for t in (verify.get("labels") or []) if str(t).strip()]
    if not labels:
        return None
    from .ocr_click_tester import ocr_window_content

    try:
        items = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - 取不到证据就不拦
        LOGGER.debug('[商店采购] 购买证据 OCR 失败: %s', exc)
        return None
    numbers = []
    for item in items:
        text = str(item.get("text") or "")
        if not any(label in text for label in labels):
            continue
        numbers.extend(int(m.group()) for m in re.finditer(r"\d+", text))
    return tuple(sorted(numbers)) if numbers else None


def _wait_confirm_button_gone(
    logger: logging.Logger,
    hwnd: int,
    point: Tuple[int, int],
    min_y: Optional[int],
    stop_check: Optional[Callable[[], bool]],
    timeout_sec: int = CONFIRM_GONE_SEC,
    texts: Optional[Sequence[str]] = None,
) -> bool:
    """OCR 兜底路径专用：模板本就失配时 `_wait_gone` 恒真，必须自己复核按钮消失。"""
    end = time.time() + max(1, int(timeout_sec))
    while time.time() < end:
        if stop_check is not None and stop_check():
            return False
        if not _confirm_button_still_at(logger, hwnd, point, min_y, texts=texts):
            return True
        if not _sleep(CONFIRM_GONE_POLL_SEC, stop_check):
            return False
    return False


def _frac_point(hwnd: int, frac) -> Optional[Tuple[int, int]]:
    """把 [fx, fy]（窗口相对比例）换算成窗口局部像素坐标。

    给「图标在灰度下无法区分」的商品兜底：异环迷迭兑换的质感骰子（红）和
    捏造骰子（蓝）转灰度后互相匹配 0.976，模板/OCR 都认不准，只能按固定布局点。
    比例坐标跟着窗口尺寸走，换分辨率不会失效，但游戏改版布局变了要重新量。
    """
    try:
        from .foreground_flow_runner import _window_rect

        rect = _window_rect(hwnd)
        if not rect:
            return None
        _, _, width, height = rect
        fx, fy = float(frac[0]), float(frac[1])
        if not (0.0 < fx < 1.0 and 0.0 < fy < 1.0):
            return None
        return (int(fx * width), int(fy * height))
    except Exception as exc:  # noqa: BLE001 - 取不到窗口就当定位失败
        LOGGER.debug('[商店采购] 比例坐标换算失败 %s: %s', frac, exc)
        return None


def _locate_item(
    logger: logging.Logger,
    hwnd: int,
    item: Dict,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
    label: str,
    ocr_timeout: Optional[int] = None,
) -> Optional[Tuple[int, int]]:
    """按 模板 → OCR 文字 的优先级定位商品，返回窗口局部中心坐标。

    两道定位都是「看到目标商品才点」：模板未命中且 OCR 也找不到就返回 None，
    由调用方按 ITEM_MISSING 处理（2026-11-07 起禁止 point_frac 盲点购买，
    见函数内注释）。拆成独立函数是为了让「当前视图找不到 → 翻页再找」能
    复用同一套定位逻辑（2026-11-02：崩铁余烬兑换的商品网格同屏只有 2~3 行，
    票类商品在折叠区以下，一次整窗 OCR 根本看不到，会被"看不到=已买过"
    吞成静默漏买）。

    ocr_timeout：翻页场景专用。默认 `OCR_TIMEOUT_SEC=25s` 是给"首屏找商品"的，
    翻页时每屏都等满 25s 会变成 8 屏×25s 的空转（2026-11-03 实测 3 件商品烧了
    12 分钟），翻页只需单次整窗 OCR 就能判断当前屏有没有，给 6s 足够。
    """
    item_name = str(item.get("name", "商品") or "商品")
    item_template = _abs_template(str(item.get("template", "") or ""))
    ocr_text = str(item.get("ocr_text", "") or "").strip()
    has_template = bool(item_template) and os.path.isfile(item_template)
    use_color = bool(item.get("color_match"))
    try:
        locate_timeout = max(1, int(item.get("_locate_timeout_sec") or ITEM_TIMEOUT_SEC))
    except (TypeError, ValueError):
        locate_timeout = ITEM_TIMEOUT_SEC

    center = None
    # 定位只有两道：模板（配了 color_match 走三通道）→ OCR 文字，都是
    # 「看到目标商品才点」。**point_frac 盲点购买已废除（2026-11-07 异环事故）**：
    # 迷迭兑换月初布局变化，质感骰子旧坐标 (0.256,0.371) 落到第一格捏造骰子上，
    # 5 连击买光捏造骰子（0/5）+ 缀缀棉花 3 个，报告却写「质感骰子 5/5」假成功
    # ——迷迭是抽卡兑换来的货币，宁可定位失败落证据等人工校准，绝不按旧布局
    # 盲点花货币。
    if has_template:
        center = _locate(
            hwnd, item_template, scales, confidences, locate_timeout, stop_check,
            use_color=use_color,
        )
        if center and use_color:
            logger.info('[%s] %s 彩色模板命中 @ %s', label, item_name, center)
    if center is None and ocr_text:
        if stop_check is not None and stop_check():
            return None
        way = "OCR文字定位（无模板）" if not has_template else "OCR兜底（模板未命中）"
        logger.info('[%s] %s 改用%s: %s', label, item_name, way, ocr_text)
        center = _locate_ocr(
            logger, hwnd, ocr_text, int(ocr_timeout or OCR_TIMEOUT_SEC), stop_check
        )
    return center


# 「本月剩余数量:4」（原神）/「可兑换: 4/5」（崩铁）——都取第一个数字当剩余可兑换数。
# 2026-11-03 口径：纠缠之缘还写着 4/5 就必须算未完成，不能按"已达上限"静默成功。
_REMAIN_PATTERNS = (
    re.compile(r"剩余数量\s*[:：]?\s*(\d+)"),
    re.compile(r"可兑换\s*[:：]?\s*(\d+)\s*[／/]"),
    # 蓝色星原：卡片/弹窗角标「本月限购：5/5」，第一个数字是剩余可买数。
    re.compile(r"本月限购\s*[:：]?\s*(\d+)"),
    # 鸣潮海市兑换（残振珊瑚页）：卡片/弹窗角标「限购：7/7」，第一个数字是
    # 剩余可买数（2026-12-06 截图定标）。放在最后：带「本月限购」的角标
    # 已被上一条先命中，而「不限购」（绝区零常驻券）没有数字，不会误命中。
    re.compile(r"限购\s*[:：]?\s*(\d+)"),
)


def _read_item_remaining(
    logger: logging.Logger,
    hwnd: int,
    center: Tuple[int, int],
    radius: int = 320,
    item_text: str = "",
) -> Optional[int]:
    """读目标商品卡片附近的剩余可兑换数量，读不到返回 None。

    只在「点击无弹窗」时用来区分两种状态：
      - 剩余 > 0：根本没买满（浮层遮挡/点击落空），必须报未完成；
      - 剩余 = 0 或读不到：商品到月上限后不展示/变灰，维持旧的"已购"口径。
    radius 按卡片尺寸给的：商品名和「剩余数量」行通常在同一张卡里，320px 足够，
    又不会串到隔壁卡。

    item_text（2026-11-04 守卫）：商品自己的名字/ocr_text。崩铁的商品到月上限
    后**整卡从货架消失**（08:47 证据图：命运的足迹 2/2 后第一格直接空掉），
    这时点中的是隔壁卡——如果只看「附近有没有 可兑换: N/M」，邻卡的
    「可兑换: 80/80」会把真买完误判成"未买满"，从此每月都报失败。
    所以给了 item_text 时，必须商品名也出现在坐标附近（= 卡还是这张卡）
    才允许报剩余 > 0；名字不在 → 返回 None 走旧口径。
    """
    try:
        from .ocr_click_tester import ocr_window_content

        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - 读不到就交给旧口径，不能拖垮采购
        LOGGER.debug('[商店采购] 读取商品剩余数量失败: %s', exc)
        return None
    cx, cy = int(center[0]), int(center[1])
    own = str(item_text or "").replace(" ", "").strip()
    own_found = False
    best_val: Optional[int] = None
    best_dist: Optional[int] = None
    for r in results:
        if not isinstance(r, dict):
            continue
        try:
            c = r.get("center") or (0, 0)
            x, y = int(c[0]), int(c[1])
        except (TypeError, ValueError, IndexError):
            continue
        if abs(x - cx) > radius or abs(y - cy) > radius:
            continue
        text = str(r.get("text") or "")
        compact = text.replace(" ", "")
        # 商品名只用来判定"这张卡还是不是目标卡"；「可兑换: N/M」徽标行
        # 本来就不含商品名，两件事不能混在同一个 continue 里（否则徽标
        # 永远读不到，剩余数量恒为 None，2026-11-04 首版踩坑）。
        if own and (own in compact or compact in own):
            own_found = True
        for pat in _REMAIN_PATTERNS:
            m = pat.search(text)
            if not m:
                continue
            val = int(m.group(1))
            dist = abs(x - cx) + abs(y - cy)
            if best_dist is None or dist < best_dist:
                best_val, best_dist = val, dist
            break
    if own and not own_found:
        # 坐标附近没有商品自己的名字：点中的多半是别的东西（卡片已消失），
        # 邻卡的剩余数量不可信，按"读不到"处理。
        LOGGER.debug(
            '[商店采购] 坐标 %s 附近未找到商品名「%s」，剩余数量不可信', center, own
        )
        return None
    return best_val


def _read_card_badges(
    logger: logging.Logger,
    hwnd: int,
    center: Tuple[int, int],
    dx_tol: int = 130,
    dy_tol: int = 300,
    dy_range: Optional[Tuple[int, int]] = None,
) -> Tuple[bool, bool]:
    """读目标卡片上的限购角标 → (是否「不限购」, 是否出现「已售罄」)。

    2026-12-03 实机（#630 / #638）：绝区零邦布币页改版后主货架多出一张**常驻
    「不限购」邦布券**（原价 40 币），月度 5 折券挪到底部「珍藏兑换」条、买完显示
    「已售罄」。商品模板只裁图标区，两张卡图标一模一样 → 模板命中常驻券就点，
    每跑一次白扣 40 币；而剩下 4 张带「月剩余」的卡（礼盒1/冷却液10/控件25/
    玛瑟尔1）一个数没变，防假成功签名恒为 (1,1,10,25) → 判假成功、月度标记不落，
    下批再扣 40，可以无限循环。

    判定**只认文字不认图标**（模板认不出价格和限购标签）。

    半径为什么分 x/y 而不是圆形 320：实测 12-03 1080p 坐标，同一排商品卡横向
    间距只有 ~218px（邦布券 572 / 玛瑟尔 790 / 礼盒 1010 / 冷却液 1232 / 控件
    1452 / 丁尼 1676），而角标就在本卡名字正下方 ~172px。圆形 320 会把邻卡的
    「不限购」一起收进来（实测玛瑟尔/控件被误判成不限购）。故按**列对齐**判：
    x 方向只认本卡列（±130 = 半张卡宽），y 方向允许到 300（覆盖图标→角标）。

    dy_range（2027-01-01 崩铁戏言成真事故）：可选的角标纵向偏移窗口（相对传入
    center 的像素，负值 = 商品名上方）。网格密排时上下两行相邻卡的角标同样落在
    dy_tol=300 内——12-27 实机 1080p：孤星明尘商品名 (432,408)，同卡「可兑换」
    角标在上方 -172px，正下方自塑尘脂（已售罄）的「已售罄」角标却在 +148px，
    被误算到孤星明尘头上 → 判 SOLD_OUT 跳过、`version_cycle` 标记照写、整期漏买。
    配了 dy_range 就只认该区间（调用方按 step.card_badge_dy_range_frac × 窗高
    换算）；不配 = 旧行为 dy_tol 径向容忍。
    """
    from .ocr_click_tester import ocr_window_content

    try:
        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - 读不到就交给旧路径，不能拖垮采购
        LOGGER.debug('[商店采购] 读取卡片限购角标失败: %s', exc)
        return False, False

    cx, cy = int(center[0]), int(center[1])
    unlimited = False
    sold_out = False
    for r in results:
        try:
            c = r.get("center") or (0, 0)
            x, y = int(c[0]), int(c[1])
            if abs(x - cx) > dx_tol:
                continue
            dy = y - cy
            if dy_range is not None:
                if not (dy_range[0] <= dy <= dy_range[1]):
                    continue
            elif abs(dy) > dy_tol:
                continue
            compact = str(r.get("text") or "").replace(" ", "")
            if not compact:
                continue
            if any(m in compact for m in NON_MONTHLY_MARKERS):
                unlimited = True
            if _is_sold_out_text(compact):
                sold_out = True
        except Exception:
            continue
    return unlimited, sold_out


def _is_sold_out_text(compact: str) -> bool:
    """判断去除空白后的角标/弹窗文本是否表示已售罄或限购归零。"""
    if not compact:
        return False
    return any(m in compact for m in SOLD_OUT_MARKERS) or bool(_ZERO_LIMIT_RE.search(compact))


def _read_dialog_texts(logger: logging.Logger, hwnd: int) -> List[str]:
    """读取居中弹窗区域内的去空白 OCR 文本列表（排除背景边缘商品卡）。"""
    from .foreground_flow_runner import _window_rect
    from .ocr_click_tester import ocr_window_content

    try:
        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - 读不到弹窗文本交给旧流程兜底
        LOGGER.debug('[商店采购] 读取兑换弹窗文本失败: %s', exc)
        return []
    rect = _window_rect(hwnd)
    texts: List[str] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        compact = str(r.get("text") or "").replace(" ", "")
        if not compact:
            continue
        if rect and len(rect) >= 4 and int(rect[2]) > 0 and int(rect[3]) > 0:
            left, top, width, height = rect
            center = r.get("center")
            if center and len(center) >= 2:
                lx = (int(center[0]) - left) / width
                ly = (int(center[1]) - top) / height
                fx0, fy0, fx1, fy1 = DIALOG_OCR_BOX_FRAC
                if not (fx0 <= lx <= fx1 and fy0 <= ly <= fy1):
                    continue
        texts.append(compact)
    return texts


def _dialog_is_sold_out(logger: logging.Logger, hwnd: int) -> bool:
    """已点开「兑换确认」弹窗时，弹窗自身是否写着「已售罄 / 限购×0」（确认键灰掉）。"""
    texts = _read_dialog_texts(logger, hwnd)
    if not texts:
        return False
    has_dialog = any("兑换确认" in t for t in texts)
    if not has_dialog:
        return False
    return any(_is_sold_out_text(t) for t in texts)


def _press_dialog_escape() -> None:
    """关闭兑换弹窗时的扫描码 ESC 兜底（单测进程不发真实全局按键）。"""
    if is_test_process():
        return
    from .foreground_flow_runner import press_key_scancode

    press_key_scancode("escape")


def _close_confirm_dialog(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    stop_check: Optional[Callable[[], bool]],
) -> None:
    """确认「兑换确认」弹窗还在屏幕上时把它关掉，避免遮挡后续商品定位。

    绝不盲关：只有弹窗区 OCR 明确见到「兑换确认」才点右上角 ×（失配再 ESC），
    关闭后复查确认消失；已退回商店页时绝不动手，防止 ESC 把商店本身关掉。
    """
    from .foreground_flow_runner import _click_window_local

    texts = _read_dialog_texts(logger, hwnd)
    if not any("兑换确认" in t for t in texts):
        return
    close_pt = _frac_point(hwnd, DIALOG_CLOSE_FRAC)
    if close_pt is not None:
        logger.info('[%s] 兑换弹窗仍开着，点击右上角 × 关闭 @ %s', label, close_pt)
        _click_window_local(hwnd, close_pt[0], close_pt[1], clicks=1)
        if not _sleep(DIALOG_CLOSE_SETTLE_SEC, stop_check):
            return
        texts = _read_dialog_texts(logger, hwnd)
        if not any("兑换确认" in t for t in texts):
            return
    if stop_check is not None and stop_check():
        return
    logger.info('[%s] 点 × 后兑换弹窗仍在，按 ESC 关闭', label)
    _press_dialog_escape()
    _sleep(DIALOG_CLOSE_SETTLE_SEC, stop_check)


def _card_badge_dy_range(step: Optional[Dict], hwnd: int) -> Optional[Tuple[int, int]]:
    """按 step.card_badge_dy_range_frac 换算角标纵向搜索窗口（窗口局部像素）。

    配置形如 `[-0.22, -0.08]`（窗高比例，负 = 商品名上方，1080p 即 -237~-86px）。
    缺省/格式错/取不到窗口尺寸一律返回 None（保持 dy_tol 旧口径），不容许
    配置错误把护栏整个关掉：dy_range=None 时 `_read_card_badges` 仍走原路径。
    """
    frac = step.get("card_badge_dy_range_frac") if isinstance(step, dict) else None
    if not (isinstance(frac, (list, tuple)) and len(frac) == 2):
        return None
    try:
        lo_f, hi_f = float(frac[0]), float(frac[1])
    except (TypeError, ValueError):
        return None
    if not (lo_f < hi_f):
        return None
    from .foreground_flow_runner import _window_rect

    try:
        rect = _window_rect(hwnd)
    except Exception as exc:  # noqa: BLE001 - 取不到窗口尺寸就退回旧口径
        LOGGER.debug('[商店采购] 读取窗口尺寸失败（角标纵向范围）: %s', exc)
        return None
    if not rect:
        return None
    try:
        height = int(rect[3])
    except (TypeError, ValueError, IndexError):
        return None
    if height <= 0:
        return None
    return (int(height * lo_f), int(height * hi_f))


def _monthly_share_sold_out(
    logger: logging.Logger,
    hwnd: int,
    name_radius: int = 320,
) -> bool:
    """「邦布券」这张卡的月度份额是否已售罄（含用户手动买完）。

    2026-12-03 口径：**「不限购」只说明这张不是月度券，不能直接判完成**——
    否则下月市场刷新、脚本还没买时会误判「已完成」而永远不买。必须再有一个
    「月度份额确实没了」的正证据才收口。

    正证据 =「邦布券」名字旁边挂着「已售罄」。**不能做全窗扫描**：底部
    「珍藏兑换」一整条每格都可能挂已售罄（12-03 实测 5 格全是 EMPTY/已售罄），
    全窗看到一个就判完成，会把「邦布券还在卖」误判成买完，从此每月不买。
    也**不能只按"定位到的卡片半径"**：模板命中的是主货架那张常驻券，
    距底部珍藏条 600+px，同样判不到。

    改为名字锚定：只有「邦布券」文字在 radius 内**同时**出现售罄标记才算。
    实测（12-03 1080p 窗口坐标）：底部珍藏格「邦布券」→「已售罄」≈246px
    （radius 320 覆盖）；主货架「邦布券」→ 底部售罄 ≈614px（不会误连）。
    OCR 两次识别分别读成「已售罄」(1.00)/「已售帮」(0.88)，故用前缀兜底。
    """
    from .ocr_click_tester import ocr_window_content

    try:
        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - 读不到就当没有，交回诚实失败
        LOGGER.debug('[商店采购] 读取售罄标记失败: %s', exc)
        return False

    names: List[Tuple[int, int]] = []
    sold: List[Tuple[int, int]] = []
    for r in results:
        try:
            c = r.get("center") or (0, 0)
            x, y = int(c[0]), int(c[1])
            compact = str(r.get("text") or "").replace(" ", "")
            if not compact:
                continue
            if "邦布券" in compact:
                names.append((x, y))
            elif any(m in compact for m in SOLD_OUT_MARKERS):
                sold.append((x, y))
        except Exception:
            continue
    if not names or not sold:
        return False
    for nx, ny in names:
        for sx, sy in sold:
            if abs(sx - nx) <= name_radius and abs(sy - ny) <= name_radius:
                LOGGER.info(
                    '[商店采购] 检测到「邦布券」已售罄 @ (%s,%s)/售罄标记 (%s,%s)', nx, ny, sx, sy
                )
                return True
    return False


def _reward_popup_present(logger: logging.Logger, hwnd: int) -> bool:
    """整窗 OCR 是否挂着「获得物品」奖励浮层（OCR 不可用按没有处理）。"""
    from .ocr_click_tester import ocr_window_content

    try:
        texts = [
            str(r.get("text") or "")
            for r in (ocr_window_content(logger, hwnd=hwnd) or [])
        ]
    except Exception as exc:  # noqa: BLE001 - 读不到就交给旧口径，不能拖垮采购
        LOGGER.debug("[商店采购] 检测获得物品浮层失败: %s", exc)
        return False
    return any(any(k in t for k in REWARD_POPUP_TEXTS) for t in texts)


def _dismiss_reward_popup(logger: logging.Logger, hwnd: int, label: str):
    """买成功后确保「获得物品」浮层消失。

    原神/崩铁的浮层会自动散掉（POST_BUY_SETTLE_SEC 够用），异环的浮层
    写着「点击空白区域关闭」、**不点就一直挂着**，把商品卡全遮住。这里
    OCR 检测浮层文字 → 关掉它 → 复查，最多 3 次。

    关闭方式按弹窗形态分派（2026-11-10 实锤）：
    - 绝区零后勤商店：底部是「确认」按钮（OCR 三行 获得/商品名/确认），
      没有「点击空白区域关闭」提示，点右下角空白关不掉 → OCR 定位确认
      按钮并点击（屏幕绝对坐标换算成窗口局部）。
    - 异环：浮层写着「点击空白区域关闭」、没有确认按钮 → 点右下角空白。
    两条路径共用同一套「检测文字 → 点击 → 复查」循环，优先确认按钮、
    找不到再点空白。

    返回 None=本来就没有浮层（正常）、True=已关闭、False=关不掉（异常）。
    """
    from .foreground_flow_runner import _click_window_local, _window_rect
    from .ocr_click_tester import ocr_window_content

    rect = _window_rect(hwnd)
    if not rect:
        return None
    left, top, width, height = rect
    x = int(width * REWARD_POPUP_DISMISS_FRAC[0])
    y = int(height * REWARD_POPUP_DISMISS_FRAC[1])
    seen = False
    for attempt in range(1, REWARD_POPUP_DISMISS_TRIES + 1):
        try:
            ocr_results = ocr_window_content(logger, hwnd=hwnd) or []
        except Exception as exc:  # noqa: BLE001 - OCR 不可用就按"没有浮层"处理，不拖垮采购
            LOGGER.debug("[%s] 检测获得物品浮层失败: %s", label, exc)
            return None
        texts = [str(r.get("text") or "") for r in ocr_results]
        if not any(any(k in t for k in REWARD_POPUP_TEXTS) for t in texts):
            return True if seen else None
        seen = True
        # 优先点弹窗里的「确认」按钮（ZZZ 形态）。ocr_window_content 的
        # center 是屏幕绝对坐标，_click_window_local 吃窗口局部坐标。
        confirm_center = None
        for r in ocr_results:
            text = str(r.get("text") or "")
            if not any(k in text for k in REWARD_CONFIRM_TEXTS):
                continue
            c = r.get("center")
            if not c or len(c) < 2:
                continue
            confirm_center = (int(c[0]) - left, int(c[1]) - top)
            break
        if confirm_center is not None:
            logger.info(
                '[%s] 检测到「获得」弹窗，点确认按钮关闭（第 %s 次）@ 局部 %s', label, attempt, confirm_center
            )
            _click_window_local(hwnd, confirm_center[0], confirm_center[1], clicks=1)
        else:
            logger.info('[%s] 检测到「获得物品」浮层，点空白关闭（第 %s 次）@ (%s,%s)', label, attempt, x, y)
            _click_window_local(hwnd, x, y, clicks=1)
        time.sleep(REWARD_POPUP_SETTLE_SEC)
    logger.error('[%s] 「获得物品」浮层点了 %s 次仍在，停止本商品采购', label, REWARD_POPUP_DISMISS_TRIES)
    return False


def _locate_template_in_region(
    hwnd: int,
    template: str,
    scales,
    confidences,
    region_frac: Sequence[float],
    timeout_sec: int,
    stop_check: Optional[Callable[[], bool]] = None,
    interval: float = 0.4,
) -> Optional[Tuple[int, int]]:
    """只在窗口的限定区域里找模板，返回窗口局部坐标；区域/模板无效返回 None。

    2026-12-06 蓝色星原：兑换面板数量条上的 MIN 和 MAX 是同一颗灰圆按钮，裁出来的
    模板灰度互匹 ≈1.0，整窗匹配会先命中左边的 MIN（点了等于没点，数量一直是 1）。
    把搜索区收在数量条右端（step.quantity_max_region_frac）才能稳定命中 MAX。
    """
    from .foreground_flow_runner import _locate_template_on_screen, _window_rect

    if not template or not os.path.isfile(template):
        return None
    rect = _window_rect(hwnd)
    if not rect:
        return None
    left, top, width, height = rect
    try:
        fx0, fy0, fx1, fy1 = [float(v) for v in region_frac]
    except (TypeError, ValueError):
        return None
    if not (0.0 <= fx0 < fx1 <= 1.0 and 0.0 <= fy0 < fy1 <= 1.0):
        return None
    # round 而不是 int：0.6-0.5 在浮点里是 0.0999…，截断会把区域少算 1px
    region = (
        left + int(fx0 * width),
        top + int(fy0 * height),
        max(8, int(round((fx1 - fx0) * width))),
        max(8, int(round((fy1 - fy0) * height))),
    )
    end = time.time() + max(1, int(timeout_sec))
    while time.time() < end:
        if stop_check is not None and stop_check():
            return None
        point = _locate_template_on_screen(template, region, scales, confidences)
        if point:
            return (int(point[0]) - left, int(point[1]) - top)
        if not _sleep(interval, stop_check):
            return None
    return None


def _read_card_price_color(
    logger: logging.Logger,
    hwnd: int,
    center: Tuple[int, int],
    afford: Dict,
) -> Optional[Dict]:
    """读商品卡下方的价格数字与它的颜色 → {"price": int|None, "red_ratio": float}。

    2026-12-06 蓝色星原实锤：星轨余额 30、忆痕单价 90，卡片价格「90」是**红字**，
    可买的「10」（涌动的灵粹）是白字 —— 红字就是游戏自己给的"买不起"信号，比先认
    货币图标再比余额可靠（蓝原顶部三格货币靠图标区分容易认错）。

    只认**价格数字自身**的像素：先在卡心下方找纯数字文本（价格行取最低的一条，
    避开上面的「本月限购 4/5」角标），再用它的 OCR box 截一小块算红像素占比。
    读不到价格 → 返回 None，调用方必须按"看不出买不起"放行（fail-open）。
    """
    from .foreground_flow_runner import _window_rect
    from .ocr_click_tester import grab_screen, ocr_window_content

    rect = _window_rect(hwnd)
    if not rect:
        return None
    left, top, width, height = rect
    dx = int(width * float(afford.get("price_dx_frac", AFFORD_PRICE_DX_FRAC)))
    dy_min = int(height * float(afford.get("price_dy_min_frac", AFFORD_PRICE_DY_MIN_FRAC)))
    dy_max = int(height * float(afford.get("price_dy_max_frac", AFFORD_PRICE_DY_MAX_FRAC)))
    cx, cy = int(center[0]), int(center[1])
    try:
        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - 读不到价格就放行，绝不拦死购买
        logger.debug('[商店采购] 读取商品价格失败: %s', exc)
        return None
    best = None
    for result in results:
        try:
            text = str(result.get("text") or "").strip()
            if not re.fullmatch(r"\d{1,4}", text):
                continue
            if float(result.get("confidence") or 0) < AFFORD_PRICE_MIN_CONF:
                continue
            point = result.get("center") or (0, 0)
            # OCR 的 center 是屏幕绝对坐标，center 参数是窗口局部坐标，先换算
            x = int(point[0]) - left
            y = int(point[1]) - top
            if abs(x - cx) > dx or not (dy_min <= y - cy <= dy_max):
                continue
            if best is None or y > best["y"]:
                best = {"y": y, "price": int(text), "box": result.get("box")}
        except Exception:
            continue
    if not best:
        return None
    red_ratio = 0.0
    box = best.get("box")
    try:
        if box and len(box) == 4:
            x1, y1, x2, y2 = [int(v) for v in box]
            pad = 2
            shot = grab_screen(
                region=(x1 - pad, y1 - pad, max(2, x2 - x1 + 2 * pad), max(2, y2 - y1 + 2 * pad)),
            ).convert("RGB")
            total = 0
            red = 0
            for (r_val, g_val, b_val) in shot.getdata():
                total += 1
                if r_val >= AFFORD_RED_MIN and r_val - max(g_val, b_val) >= AFFORD_RED_DOMINANCE:
                    red += 1
            red_ratio = (red / total) if total else 0.0
    except Exception as exc:  # noqa: BLE001 - 取色失败按"看不出红字"处理
        logger.debug('[商店采购] 价格取色失败: %s', exc)
        return None
    return {"price": best.get("price"), "red_ratio": red_ratio}


def _read_currency_balances(
    logger: logging.Logger,
    hwnd: int,
    afford: Dict,
) -> List[int]:
    """读商店顶部货币条上的数字（左→右），只用于日志/失败说明；读不到返回 []。"""
    from .foreground_flow_runner import _window_rect
    from .ocr_click_tester import ocr_window_content

    rect = _window_rect(hwnd)
    if not rect:
        return []
    left, top, width, height = rect
    try:
        fx0, fy0, fx1, fy1 = [float(v) for v in (afford.get("currency_region_frac") or AFFORD_CURRENCY_REGION_FRAC)]
    except (TypeError, ValueError):
        fx0, fy0, fx1, fy1 = AFFORD_CURRENCY_REGION_FRAC
    region = (
        left + int(fx0 * width),
        top + int(fy0 * height),
        max(8, int((fx1 - fx0) * width)),
        max(8, int((fy1 - fy0) * height)),
    )
    try:
        results = ocr_window_content(logger, hwnd=hwnd, region=region) or []
    except Exception as exc:  # noqa: BLE001 - 只影响日志，读不到就空
        logger.debug('[商店采购] 读取顶部货币失败: %s', exc)
        return []
    found: List[Tuple[int, int]] = []
    for result in results:
        try:
            text = str(result.get("text") or "").strip()
            if not re.fullmatch(r"\d{1,7}", text):
                continue
            if float(result.get("confidence") or 0) < 0.4:
                continue
            point = result.get("center") or (0, 0)
            found.append((int(point[0]), int(text)))
        except Exception:
            continue
    found.sort(key=lambda pair: pair[0])
    return [value for _x, value in found]


def _afford_shortage(
    logger: logging.Logger,
    hwnd: int,
    center: Tuple[int, int],
    item_name: str,
    afford: Dict,
    label: str,
) -> Optional[str]:
    """点商品前判「买不起」：价格红字（且余额确实不够）→ 返回说明串；否则 None。

    2026-12-06 蓝色星原 #680 实锤：星轨 30、忆痕 90，点「兑换」什么都没发生、
    面板不关，被记成"确认后弹窗未关"，日志看不出真实原因。这里把"没钱"提前拦下来，
    不进点击链路、也不再把面板留在屏幕上。

    交叉校验：红字与顶部货币矛盾时（余额 ≥ 价格）以余额为准放行 —— 宁可照常买，
    也不因为认错色块少买一件。
    """
    info = _read_card_price_color(logger, hwnd, center, afford)
    if not info:
        return None
    try:
        red_ratio = float(info.get("red_ratio") or 0.0)
    except (TypeError, ValueError):
        return None
    if red_ratio < float(afford.get("min_red_ratio", AFFORD_MIN_RED_RATIO)):
        return None
    price = info.get("price")
    balances = _read_currency_balances(logger, hwnd, afford)
    slot = afford.get("currency_slot")
    currency = str(afford.get("currency_label") or "货币").strip() or "货币"
    balance = None
    if isinstance(slot, int) and 0 <= slot < len(balances):
        balance = balances[slot]
    if balance is not None and price is not None and balance >= price:
        logger.warning(
            '[%s] %s 价格 %s 取色偏红，但%s余额 %s ≥ %s，按可买继续（红字判据让步）', label, item_name, price, currency, balance, price
        )
        return None
    if balance is not None and price is not None:
        detail = f"{currency}余额不足（{balance} < {price}）"
    elif price is not None:
        detail = f"{currency}余额不足（价格 {price} 显示红字）"
    else:
        detail = f"{currency}余额不足（价格显示红字）"
    if balances:
        detail += f"，顶部货币 {'/'.join(str(v) for v in balances)}"
    logger.warning(
        '[%s] %s %s → 跳过本件，不点商品（余额不足，不是界面异常）', label, item_name, detail
    )
    return detail


def _wait_purchase_numbers(
    logger: logging.Logger,
    hwnd: int,
    verify: Optional[Dict],
    before,
    timeout_sec: int = CONFIRM_GONE_SEC,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """用数字证据判成交：本月限购/月剩余数字变了，或出现「获得物品」浮层。

    2026-12-06 蓝色星原实锤：蓝原的「兑换」是物品详情面板里的常驻按钮，成交**不会
    让按钮消失**，旧的"等确认按钮不在原位"判据恒失败（12-05/12-06 都因此把"没买成"
    报成"确认后弹窗未关"）。改成读 step.purchase_verify.labels 指向的数字签名：
    变了就是真成交；另外「获得物品」浮层也是成交的正证据。
    """
    end = time.time() + max(2, int(timeout_sec))
    while time.time() < end:
        if stop_check is not None and stop_check():
            return False, "用户停止"
        after = _read_verify_signature(logger, hwnd, verify)
        if after is not None and after != before:
            return True, f"本月限购数字 {before} → {after}"
        if _reward_popup_present(logger, hwnd):
            return True, "出现「获得物品」浮层"
        if not _sleep(PURCHASE_NUMBER_POLL_SEC, stop_check):
            return (False, '用户停止')
    return False, ""


def _parse_dialog_quantity(
    items: Sequence[Dict],
    anchor_text: str = "兑换数量",
    remaining_text: str = "月剩余",
) -> Tuple[Optional[int], Optional[int]]:
    """从 OCR 文本项解析「兑换数量×N」「月剩余×M」。"""
    anchor = str(anchor_text or "").replace(" ", "")
    remain_marker = str(remaining_text or "").replace(" ", "")
    qty: Optional[int] = None
    remaining: Optional[int] = None
    for item in items or ():
        text = str(item.get("text") or "").replace(" ", "")
        if not text:
            continue
        numbers = re.findall(r"\d+", text)
        if not numbers:
            continue
        if qty is None and anchor and anchor in text:
            qty = int(numbers[-1])
        elif remaining is None and remain_marker and remain_marker in text:
            remaining = int(numbers[-1])
    return qty, remaining


def _items_indicate_dialog_sold_out(items: Sequence[Dict], hwnd: int) -> bool:
    """在同一帧 OCR 结果里判定「兑换确认」弹窗是否处于已售罄/限购×0状态。"""
    from .foreground_flow_runner import _window_rect

    rect = _window_rect(hwnd)
    texts: List[str] = []
    for r in items or ():
        if not isinstance(r, dict):
            continue
        compact = str(r.get("text") or "").replace(" ", "")
        if not compact:
            continue
        if rect and len(rect) >= 4 and int(rect[2]) > 0 and int(rect[3]) > 0:
            left, top, width, height = rect
            center = r.get("center")
            if center and len(center) >= 2:
                lx = (int(center[0]) - left) / width
                ly = (int(center[1]) - top) / height
                fx0, fy0, fx1, fy1 = DIALOG_OCR_BOX_FRAC
                if not (fx0 <= lx <= fx1 and fy0 <= ly <= fy1):
                    continue
        texts.append(compact)
    return any("兑换确认" in t for t in texts) and any(_is_sold_out_text(t) for t in texts)


def _read_dialog_quantity(
    logger: logging.Logger,
    hwnd: int,
    anchor_text: str = "兑换数量",
    remaining_text: str = "月剩余",
) -> Tuple[Optional[int], Optional[int]]:
    """OCR 兑换弹窗里的「兑换数量×N」「月剩余×M」→ (当前数量, 剩余可买数)。

    只认含锚点词的整行文字（2027-01-01 在参考图上实测「兑换数量×1」conf 0.99），
    取该行最后一个数字。读不到返回 None，调用方按旧的一轮一个口径降级，
    绝不瞎猜数量去点确认。
    """
    from .ocr_click_tester import ocr_window_content

    try:
        items = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - OCR 失败按读不到处理，走旧口径
        LOGGER.debug("[商店采购] 读取弹窗数量失败: %s", exc)
        return None, None
    return _parse_dialog_quantity(items, anchor_text, remaining_text)


def _read_dialog_state(
    logger: logging.Logger,
    hwnd: int,
    anchor_text: str = "兑换数量",
    remaining_text: str = "月剩余",
) -> Tuple[Optional[int], Optional[int], bool]:
    """单次 OCR 读取兑换弹窗的数量、剩余与是否已售罄/限购×0（零额外 OCR 开销）。"""
    from .ocr_click_tester import ocr_window_content

    try:
        items = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - OCR 失败按读不到处理，走旧口径
        LOGGER.debug("[商店采购] 读取弹窗状态失败: %s", exc)
        return None, None, False
    qty, remaining = _parse_dialog_quantity(items, anchor_text, remaining_text)
    sold_out = _items_indicate_dialog_sold_out(items, hwnd)
    return qty, remaining, sold_out


def _click_quantity_step(
    logger: logging.Logger,
    hwnd: int,
    frac,
    label: str,
    item_name: str,
    what: str,
    stop_check: Optional[Callable[[], bool]],
    interval_sec: float,
    times: int,
) -> bool:
    """按窗口比例坐标连点 +/- 按钮 times 次；被防护拦下或用户停止返回 False。"""
    from .foreground_flow_runner import _click_window_local

    point = _frac_point(hwnd, frac)
    if point is None:
        logger.warning("[%s] %s 数量「%s」按钮比例坐标无效: %s", label, item_name, what, frac)
        return False
    for _ in range(max(1, int(times))):
        if stop_check is not None and stop_check():
            return False
        clicked = _click_window_local(hwnd, point[0], point[1], clicks=1)
        if clicked is False:
            logger.warning(
                "[%s] %s 数量「%s」按钮点击被防护拦下 @ %s", label, item_name, what, point
            )
            return False
        if not _sleep(interval_sec, stop_check):
            return False
    return True


def _read_initial_dialog_state(
    logger: logging.Logger,
    hwnd: int,
    anchor: str,
    remain_text: str,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[Optional[int], Optional[int], bool, bool]:
    """弹窗刚打开时读初始数量/剩余/售罄状态（带有限次重读），返回 (qty, remaining, sold_out, stopped)。"""
    qty, remaining, dialog_sold_out = _read_dialog_state(logger, hwnd, anchor, remain_text)
    for _ in range(max(0, QUANTITY_READ_TRIES - 1)):
        if qty is not None or dialog_sold_out:
            break
        if not _sleep(QUANTITY_READ_SETTLE_SEC, stop_check):
            return qty, remaining, dialog_sold_out, True
        qty, remaining, dialog_sold_out = _read_dialog_state(logger, hwnd, anchor, remain_text)
    return qty, remaining, dialog_sold_out, False


def _apply_quantity_control(
    logger: logging.Logger,
    hwnd: int,
    step: Optional[Dict],
    item: Dict,
    label: str,
    stop_check: Optional[Callable[[], bool]],
) -> Dict:
    """按 step.quantity_control 把兑换弹窗数量设到目标值，返回状态字典。

    配置字段：anchor_text（默认「兑换数量」）/ remaining_text（默认「月剩余」）/
    plus_point_frac、minus_point_frac（窗口比例坐标）/ click_interval_sec。

    返回键：
      enabled       启用了数量控件
      qty           最终读回的数量（读不到为 None）
      target        目标数量 = min(item.count, 弹窗月剩余)
      remaining     弹窗「月剩余×M」（读不到为 None）
      limit_reached 目标覆盖本月剩余（这次买完该商品售罄）
      mismatch      读回数量超过目标 —— 调用方必须中止、绝不点确认
      sold_out      弹窗自身已显示「已售罄 / 限购×0」
    """
    info: Dict = {
        "enabled": False, "qty": None, "target": None,
        "remaining": None, "limit_reached": False, "mismatch": False,
        "sold_out": False,
    }
    cfg = step.get("quantity_control") if isinstance(step, dict) else None
    if not isinstance(cfg, dict) or not cfg:
        return info
    plus_frac = cfg.get("plus_point_frac")
    minus_frac = cfg.get("minus_point_frac")
    if not plus_frac:
        logger.warning("[%s] quantity_control 缺少 plus_point_frac，按默认数量兑换", label)
        return info
    info["enabled"] = True
    item_name = str(item.get("name", "商品") or "商品")
    anchor = str(cfg.get("anchor_text") or "兑换数量").strip() or "兑换数量"
    remain_text = str(cfg.get("remaining_text") or "月剩余").strip() or "月剩余"
    try:
        count = max(1, int(item.get("count", 1) or 1))
    except (TypeError, ValueError):
        count = 1
    try:
        interval = max(0.02, float(cfg.get("click_interval_sec", QUANTITY_CLICK_INTERVAL_SEC)))
    except (TypeError, ValueError):
        interval = QUANTITY_CLICK_INTERVAL_SEC

    qty, remaining, dialog_sold_out, stopped = _read_initial_dialog_state(
        logger, hwnd, anchor, remain_text, stop_check,
    )
    info["qty"] = qty
    info["remaining"] = remaining
    if stopped:
        return info
    if dialog_sold_out:
        info["sold_out"] = True
        return info
    if qty is None:
        logger.warning(
            "[%s] %s 弹窗里没读到「%s」数量，按默认数量逐个补买", label, item_name, anchor
        )
        return info

    target = count
    if remaining is not None and remaining >= 1:
        target = min(count, remaining)
    target = max(1, target)
    info["target"] = target
    info["limit_reached"] = bool(remaining is not None and target >= remaining)
    if qty == target:
        return info

    for round_no in range(1, QUANTITY_ADJUST_ROUNDS + 1):
        diff = target - qty
        if diff == 0:
            break
        if diff > 0:
            ok = _click_quantity_step(
                logger, hwnd, plus_frac, label, item_name, "＋", stop_check, interval, diff,
            )
        elif minus_frac:
            ok = _click_quantity_step(
                logger, hwnd, minus_frac, label, item_name, "－", stop_check, interval, -diff,
            )
        else:
            ok = False
        if not ok:
            break
        if not _sleep(QUANTITY_SETTLE_SEC, stop_check):
            break
        new_qty, _remain = _read_dialog_quantity(logger, hwnd, anchor, remain_text)
        if new_qty is None:
            new_qty, _remain = _read_dialog_quantity(logger, hwnd, anchor, remain_text)
        logger.info(
            "[%s] %s 数量调整第 %s 轮：目标 %s，读回 %s",
            label, item_name, round_no, target, new_qty,
        )
        if new_qty is None:
            # 读不回数字时不能拿旧值当真：置 None，调用方按默认数量保守记账
            qty = None
            info["qty"] = None
            break
        qty = new_qty
        info["qty"] = qty
    if qty is not None and qty > target:
        info["mismatch"] = True
        logger.error(
            "[%s] %s 兑换数量读回 %s 超过目标 %s，不点确认（避免多花货币）",
            label, item_name, qty, target,
        )
    return info


def _buy_once(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    item: Dict,
    confirm_template: str,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
    label: str = "商店采购",
    scroll_finder: Optional[Callable[..., Optional[Tuple[int, int]]]] = None,
    step: Optional[Dict] = None,
    detail_out: Optional[Dict] = None,
) -> str:
    """执行一次「点商品 → 确认」。返回 BOUGHT/NO_POPUP/.../INSUFFICIENT_CURRENCY/STOPPED。

    detail_out：调用方传入的可选 dict，返回前会写入 reason（如"星轨余额不足（30 < 90）"），
    供上层拼失败摘要，避免"余额不足"被笼统报成界面异常。

    商品定位只有 模板 → OCR 文字 两道（2026-11-07 起 point_frac 盲点购买已废除，
    见 `_locate_item` 注释），点完同样要等确认弹窗出现，点空/点错照样会暴露成
    NO_POPUP。
    label 只影响日志前缀（信源残响兑换复用本函数，避免日志里出现"商店采购"字样）。
    scroll_finder：当前视图定位不到时的翻页兜底（见 monthly_exchange._scroll_find_item）；
    为 None 时保持旧行为（找不到 = 已买过，不做额外操作）。
    step：`confirm_min_y_ratio`（底部按钮下界比例）/ `purchase_verify`（购买证据
    标签词表）/ `confirm_texts`（按钮词表覆盖，如蓝色星原的「兑换」）/
    `quantity_max_point_frac`、`quantity_max_template` + `quantity_max_region_frac`
    （弹窗数量 MAX 按钮，蓝色星原买满用；MIN/MAX 同形，必须限定区域）/
    `quantity_control`（弹窗只有 +/- 没有 MAX 按钮时用：按商品 count 连点加号、
    读回数量校验后一次确认，绝区零三套月商店用，见 `_apply_quantity_control`）/
    `confirm_verify_numbers`（成交判据改用「本月限购」数字变化 +「获得物品」浮层，
    蓝原这种"兑换按钮常驻面板、成交也不消失"的商店必须开）/ `afford_gate`
    （点商品前读价格红字判买不起，见 `_afford_shortage`）等可选配置；
    缺省时只启用底部按钮过滤，不做数字核对。
    """
    from .foreground_flow_runner import _click_window_local

    if stop_check is not None and stop_check():
        return STOPPED

    step = step or {}
    if detail_out is not None:
        # 上一轮留下的数量记账不能串到本轮
        detail_out.pop("bought_units", None)
        detail_out.pop("limit_reached", None)
    min_y_ratio = step.get("confirm_min_y_ratio")
    verify = step.get("purchase_verify")
    confirm_texts = tuple(
        str(t).strip() for t in (step.get("confirm_texts") or []) if str(t).strip()
    ) or None
    # 点商品之前读一次证据：此时商店页干净，弹窗/浮层还没遮住限购数字。
    before = _read_verify_signature(logger, hwnd, verify) if verify else None

    item_name = str(item.get("name", "商品") or "商品")
    center = _locate_item(logger, hwnd, item, scales, confidences, stop_check, label)
    if center is None and scroll_finder is not None:
        if stop_check is not None and stop_check():
            return STOPPED
        logger.info('[%s] %s 当前视图没找到，翻页再找', label, item_name)
        center = scroll_finder(logger, hwnd, item, scales, confidences, stop_check, label)
    if center is None:
        if stop_check is not None and stop_check():
            return STOPPED
        logger.warning('[%s] %s 定位失败（模板/OCR 均未命中）', label, item_name)
        return ITEM_MISSING

    # 2026-12-03 护栏：定位到的卡片带「不限购」= 常驻商品，不是本月折扣券。
    # 绝区零邦布币页两张券图标相同，模板只认图标 → 必须靠文字区分，命中就绝不点击
    # （点一次白扣 40 币且防假成功签名不变，会每批重跑再扣）。翻页兜底找回来的
    # 卡片同样要在点之前过这道闸。
    # **必须排在「买不起」之前**（2026-12-13 蓝色星原实锤）：售罄卡的价格同样是红字，
    # 先过 afford_gate 会把「本月份额已买完」误报成余额不足 → 月度标记不写、每轮重跑。
    unlimited, sold_out_near = _read_card_badges(
        logger, hwnd, center, dy_range=_card_badge_dy_range(step, hwnd),
    )
    if sold_out_near:
        logger.info('[%s] %s 卡片已标「已售罄」，本月份额买完', label, item_name)
        return SOLD_OUT
    if unlimited:
        logger.warning(
            '[%s] %s 卡片标记「不限购」，不是本月折扣券，拒绝点击', label, item_name
        )
        return NON_MONTHLY_CARD

    # 买不起就别点（2026-12-06 蓝色星原 #680）：价格红字 = 货币不足，点「兑换」什么
    # 都不会发生，面板还赖着不走，旧链路会把它报成"确认后弹窗未关"。这一步在点商品
    # **之前**拦下，既不点开面板、也不进点击链路。
    afford = step.get("afford_gate")
    if isinstance(afford, dict) and afford:
        shortage = _afford_shortage(logger, hwnd, center, item_name, afford, label)
        if shortage:
            if detail_out is not None:
                detail_out["reason"] = shortage
            return INSUFFICIENT_CURRENCY

    _click_window_local(hwnd, center[0], center[1], clicks=1)
    if not _sleep(SETTLE_SEC, stop_check):
        return STOPPED

    confirm_center, confirm_method = _locate_confirm_button(
        logger, hwnd, confirm_template, scales, confidences, stop_check,
        min_y_ratio=min_y_ratio, texts=confirm_texts,
    )
    if confirm_center is None:
        if stop_check is not None and stop_check():
            return STOPPED
        # 2026-11-03 实锤：上一次兑换的「获得物品」浮层可能还挂着（浮层上有商品名），
        # 这一击落在浮层上、等不到确认弹窗，就被判"已达上限"——原神纠缠之缘只买到
        # 1/5（采购前后截图 5→4）却记成功。等 2 秒重新定位再点一次，仍无弹窗才算真上限。
        if not _sleep(RETRY_SETTLE_SEC, stop_check):
            return STOPPED
        retry_center = _locate_item(logger, hwnd, item, scales, confidences, stop_check, label)
        if retry_center:
            logger.info('[%s] %s 首次点击未弹确认，重新定位再点一次 @ %s', label, item_name, retry_center)
            _click_window_local(hwnd, retry_center[0], retry_center[1], clicks=1)
            if not _sleep(SETTLE_SEC, stop_check):
                return STOPPED
            confirm_center, confirm_method = _locate_confirm_button(
                logger, hwnd, confirm_template, scales, confidences, stop_check,
                min_y_ratio=min_y_ratio, texts=confirm_texts,
            )
    if confirm_center is None:
        if stop_check is not None and stop_check():
            return STOPPED
        # 2026-11-03 口径：页面还写着"剩余 4"就说明没买满，不能算已达上限。
        # item_text 守卫（2026-11-04）：卡片到上限会整卡消失，点中的可能是邻卡，
        # 邻卡的「可兑换: 80/80」不能拿来判未买满。
        own_text = str(item.get("ocr_text") or item_name or "").strip()
        remain = _read_item_remaining(logger, hwnd, center, item_text=own_text)
        if remain is not None and remain > 0:
            logger.warning(
                '[%s] %s 点击无弹窗，但页面仍显示剩余 %s 个 → 判未买满', label, item_name, remain
            )
            return NOT_FULL
        logger.info('[%s] 点击商品后未弹出兑换确认（可能已达上限），结束该商品', label)
        return NO_POPUP

    # 蓝色星原：兑换弹窗带数量滑条 + MIN/-/+/MAX，买满先点 MAX（2026-11-29）。
    # 2026-12-06 实锤两件事：①MIN/MAX 是同一颗灰圆按钮，整窗模板匹配先命中 MIN，
    # 点了数量纹丝不动（面板一直是 1）→ 必须限定搜索区域；②旧比例坐标
    # (0.736, 0.574) 落在 MAX 圆左边缘外约 10px，等于空点，已按实测圆心改成
    # (0.7464, 0.5787)。模板限定区域 → 比例坐标兜底，两条都失配才按 ×1 兑换。
    max_template = _abs_template(str(step.get("quantity_max_template") or ""))
    max_point_frac = step.get("quantity_max_point_frac")
    max_region_frac = step.get("quantity_max_region_frac")
    if max_point_frac or (max_template and os.path.isfile(max_template)):
        max_center = None
        max_way = ""
        if max_template and os.path.isfile(max_template):
            if max_region_frac:
                max_center = _locate_template_in_region(
                    hwnd, max_template, scales, confidences, max_region_frac,
                    QUANTITY_MAX_TIMEOUT_SEC, stop_check,
                )
            else:
                max_center = _locate(
                    hwnd, max_template, scales, confidences, QUANTITY_MAX_TIMEOUT_SEC, stop_check,
                )
            if max_center:
                max_way = "模板"
        if max_center is None and max_point_frac:
            max_center = _frac_point(hwnd, max_point_frac)
            max_way = "比例坐标"
        if max_center is None:
            logger.warning('[%s] %s 未定位到数量 MAX 按钮，按默认数量兑换', label, item_name)
        else:
            _click_window_local(hwnd, max_center[0], max_center[1], clicks=1)
            logger.info('[%s] %s 已点数量 MAX（%s）@ %s', label, item_name, max_way, max_center)
            if not _sleep(SETTLE_SEC, stop_check):
                return STOPPED

    # 绝区零（2027-01-01）：弹窗只有减/加号没有 MAX 按钮，按 step.quantity_control
    # 读到「兑换数量×N / 月剩余×M」后连点加号设到 min(count, M)，读回校验过一次确认。
    qty_info = _apply_quantity_control(logger, hwnd, step, item, label, stop_check)
    bought_units = 1
    limit_reached = False
    if qty_info.get("enabled"):
        qty_read = qty_info.get("qty")
        target_qty = qty_info.get("target")
        if qty_info.get("sold_out") or (qty_read is None and _dialog_is_sold_out(logger, hwnd)):
            logger.info('[%s] %s 兑换弹窗显示已售罄/限购归零，关闭弹窗并按本月已买完处理', label, item_name)
            _close_confirm_dialog(logger, hwnd, label, stop_check)
            return SOLD_OUT
        if qty_info.get("mismatch"):
            if detail_out is not None:
                detail_out["reason"] = (
                    f"兑换数量读回 {qty_read} 超过目标 {target_qty}，未点确认"
                )
            _close_confirm_dialog(logger, hwnd, label, stop_check)
            return QUANTITY_MISMATCH
        if qty_read is not None and qty_read >= 1:
            bought_units = int(qty_read)
        if (
            qty_info.get("limit_reached")
            and qty_read is not None
            and target_qty is not None
            and qty_read == target_qty
        ):
            limit_reached = True
        if target_qty is not None:
            logger.info(
                '[%s] %s 本次一次兑换 %s 个（目标 %s，月剩余 %s）',
                label, item_name, bought_units, target_qty, qty_info.get("remaining"),
            )

    # 成交判据换成数字（step.confirm_verify_numbers）：在**点兑换之前**读一次签名，
    # 点完对比同一个面板里的「本月限购」—— 蓝原面板常驻，按钮消失这条判据不成立。
    verify_by_numbers = bool(step.get("confirm_verify_numbers")) and verify is not None
    sig_before = None
    if verify_by_numbers:
        sig_before = _read_verify_signature(logger, hwnd, verify)
        if sig_before is None:
            logger.info('[%s] %s 读不到「本月限购」数字，成交判定退回按钮消失口径', label, item_name)
            verify_by_numbers = False

    _click_window_local(hwnd, confirm_center[0], confirm_center[1], clicks=1)
    if not _sleep(SETTLE_SEC, stop_check):
        return STOPPED

    if verify_by_numbers:
        bought_ok, evidence = _wait_purchase_numbers(
            logger, hwnd, verify, sig_before, CONFIRM_GONE_SEC, stop_check,
        )
        if not bought_ok:
            if stop_check is not None and stop_check():
                return STOPPED
            logger.warning(
                '[%s] %s 点「兑换」后本月限购仍是 %s、也没出现「获得物品」浮层 —— 本次没成交', label, item_name, sig_before
            )
            _close_confirm_dialog(logger, hwnd, label, stop_check)
            return CONFIRM_GONE_FAIL
        logger.info('[%s] %s 成交证据：%s', label, item_name, evidence)
        # 数字已经变了就是真成交，下面那次"前后签名一致=假成功"的复核不用再跑。
        before = None
        gone = True
    elif confirm_method == "ocr":
        # 模板本来就没命中时 `_wait_gone` 会立刻返回 True，等于「点了标题也算买成功」。
        # 必须用同一套底部探测复核按钮真的从原位消失，否则 OCR 兜底反而开了假成功通道。
        gone = _wait_confirm_button_gone(
            logger, hwnd, confirm_center,
            _confirm_min_local_y(hwnd, min_y_ratio), stop_check,
            texts=confirm_texts,
        )
    else:
        gone = _wait_gone(hwnd, confirm_template, scales, confidences, CONFIRM_GONE_SEC, stop_check)
    if not gone:
        if stop_check is not None and stop_check():
            return STOPPED
        if not _reward_popup_present(logger, hwnd):
            if _dialog_is_sold_out(logger, hwnd):
                logger.info('[%s] %s 弹窗显示已售罄/限购归零，关闭弹窗并按本月已买完处理', label, item_name)
                _close_confirm_dialog(logger, hwnd, label, stop_check)
                return SOLD_OUT
            logger.warning('[%s] 已点确认但弹窗未关闭（可能余额不足或界面异常）', label)
            _close_confirm_dialog(logger, hwnd, label, stop_check)
            return CONFIRM_GONE_FAIL
        # 购买已成功：复核命中的是奖励弹窗自带的「确认」按钮（ZZZ 获得弹窗，
        # 2026-11-10 实锤）。这里若返回，浮层会盖住商店让后续商品全看不见；
        # 放行到下面的关浮层 + 购买证据复核。
        logger.info('[%s] 确认复核未过但检测到「获得」奖励弹窗，按买成功处理并关浮层', label)
    # 等「获得物品」浮层散掉：不等的话下一次 OCR 会命中浮层上的商品名，
    # 点过去不是商品卡、等不到确认弹窗，就被误判成"已达上限"（2026-11-03 实锤）。
    if not _sleep(POST_BUY_SETTLE_SEC, stop_check):
        return STOPPED
    # 2026-11-05：异环的浮层不会自己散，必须点空白关掉；关不掉就返回失败码，
    # 让上层判失败、不写月度标记，避免「1/5 + 0/20 却算本月已买完」。
    popup = _dismiss_reward_popup(logger, hwnd, label)
    if popup is False:
        return REWARD_POPUP_STUCK

    # 防假成功：点了「确认」、弹窗也关了，但限购/库存数字一点没变 —— 11-06
    # 实机前两次就是这种假成功。两次都读到且签名完全一致才判失败，读不到就放行。
    if before is not None:
        after = _read_verify_signature(logger, hwnd, verify)
        if after is not None and after == before:
            logger.error(
                '[%s] %s 点完确认但购买证据未变化（%s），疑似点到弹窗标题的假成功，本次不计入已购买', label, item_name, before
            )
            _close_confirm_dialog(logger, hwnd, label, stop_check)
            return PURCHASE_UNVERIFIED
    if detail_out is not None:
        detail_out["bought_units"] = bought_units
        detail_out["limit_reached"] = limit_reached
    return BOUGHT


def _leave_shop_to_main(
    logger: logging.Logger,
    hwnd: int,
    step: Dict,
    label: str,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
) -> bool:
    """买完按 ESC 退回主世界（step 配了 exit_marker_template 才执行）。

    2026-11-01 定案「记得返回」：采购完别把游戏停在商店页，否则下次启动
    或下一个流程要人工退出。主世界特征用「绝区零-主界面-电台」那类模板，
    先确认再按键，避免多按一次又把主世界切回菜单。
    """
    marker = _abs_template(str(step.get("exit_marker_template") or ""))
    if not marker or not os.path.isfile(marker):
        return True   # 没配就当不需要退出，保持旧行为
    from .foreground_flow_runner import press_key_scancode

    for _ in range(EXIT_MAX_ESC):
        if stop_check is not None and stop_check():
            return False
        if _locate(hwnd, marker, scales, confidences, EXIT_CHECK_SEC, stop_check):
            logger.info('[%s] 已退回主世界', label)
            return True
        press_key_scancode("escape")
        if not _sleep(1.2, stop_check):
            return False
    # 最后一次 ESC 发出后必须复查一次：弹窗+商店+手机恰好 3 层时第 3 下才回大世界
    if _locate(hwnd, marker, scales, confidences, EXIT_CHECK_SEC, stop_check):
        logger.info('[%s] 已退回主世界', label)
        return True
    logger.warning('[%s] 采购完成，但按 %s 次 ESC 没确认回到主世界', label, EXIT_MAX_ESC)
    return False


def monthly_shop_items_meta_key(flow_key: str, month_key: Optional[str] = None) -> str:
    """当月逐项已买完台账在 WorkflowDB.task_meta 的键名。"""
    month = month_key or time.strftime("%Y-%m")
    return f"monthly_shop_items:{flow_key}:{month}"


def _can_use_monthly_item_ledger(flow_key: str) -> bool:
    """非空 flow_key 且测试进程不读写生产库时才启用当月逐项台账。"""
    if not str(flow_key or "").strip():
        return False
    return not (is_test_process() and is_production_data_path(WORKFLOW_DB_PATH))


def _load_done_monthly_items(flow_key: str, month_key: Optional[str] = None) -> Set[str]:
    """读取本月已买完（可跨中断重跑跳过撤架失败）的 `页签/商品` 集合。"""
    if not _can_use_monthly_item_ledger(flow_key):
        return set()
    try:
        from ..storage.workflow_db import WorkflowDB

        raw = WorkflowDB(str(WORKFLOW_DB_PATH)).get_task_meta(
            monthly_shop_items_meta_key(flow_key, month_key)
        )
        if not raw:
            return set()
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return {str(v) for v in parsed if str(v).strip()}
    except Exception as exc:  # noqa: BLE001 - 台账读不到按未买处理，不放松门控
        LOGGER.debug('[商店采购] 读取当月已购项台账失败(%s): %s', flow_key, exc)
    return set()


def _record_done_monthly_item(
    flow_key: str, item_key: str, month_key: Optional[str] = None
) -> None:
    """把本轮明确买满/售罄的 `页签/商品` 记入当月台账（中断重跑时撤架不再判错）。"""
    if not item_key or not _can_use_monthly_item_ledger(flow_key):
        return
    try:
        from ..storage.workflow_db import WorkflowDB

        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        meta_key = monthly_shop_items_meta_key(flow_key, month_key)
        done = _load_done_monthly_items(flow_key, month_key)
        if item_key in done:
            return
        done.add(item_key)
        db.set_task_meta(meta_key, json.dumps(sorted(done), ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 - 台账写失败不能搞崩采购流程
        LOGGER.debug('[商店采购] 写入当月已购项台账失败(%s/%s): %s', flow_key, item_key, exc)


def _resolve_shop_scroll_finder(step: Dict):
    """step 开启 item_scroll_search 时懒加载翻页定位器（避免顶层循环导入）。"""
    if not step.get("item_scroll_search"):
        return None
    from .monthly_exchange import _scroll_find_item

    return _scroll_find_item


def buy_shop_groups(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    step: Dict,
    *,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]] = None,
    flow_key: str = "",
) -> Tuple[bool, str]:
    """按 shop_groups 配置执行后勤商店采购。

    step 需要的字段：
    - confirm_template: 兑换确认弹窗的「确认」按钮模板
    - log_label: 日志/证据截图前缀（默认「后勤商店」）
    - shop_groups: [{"name", "tab_template"?, "tab_selected_template"?,
                     "items": [{"name", "template", "count"}]}]

    返回 (是否全部买够, 摘要消息)。
    """
    log_label = str(step.get("log_label") or "后勤商店").strip() or "后勤商店"
    eff_flow_key = str(flow_key or step.get("flow_key") or "").strip()
    confirm_template = _abs_template(str(step.get("confirm_template", "") or ""))
    if not confirm_template or not os.path.isfile(confirm_template):
        return False, "确认按钮模板缺失，无法采购"

    groups = step.get("shop_groups", []) or []
    if not groups:
        return False, "shop_groups 配置为空"

    from .foreground_flow_runner import _click_window_local

    summaries: List[str] = []
    all_ok = True
    stopped = False
    missing_count = 0      # 页面上没看到的商品数（按"已买过"处理）
    total_items = 0        # 通过配置检查、真正参与采购的商品数
    done_items = _load_done_monthly_items(eff_flow_key)
    scroll_finder = _resolve_shop_scroll_finder(step)

    # 采购前留一张货架截图：「看不到商品算已买过」的判定要靠它事后复核
    capture_shop_evidence(logger, hwnd, flow_label=log_label, stage="采购前")

    for group in groups:
        if stopped:
            break
        if not isinstance(group, dict):
            continue
        group_name = str(group.get("name", "未命名组") or "未命名组")
        tab_template = _abs_template(str(group.get("tab_template", "") or ""))
        tab_selected_template = _abs_template(str(group.get("tab_selected_template", "") or ""))
        tab_confirmed = True

        # 1) 确认当前已在目标页签（哨站后勤：打开商店默认就在此页）
        if tab_selected_template and os.path.isfile(tab_selected_template):
            if _locate(hwnd, tab_selected_template, scales, confidences,
                       TAB_SELECTED_TIMEOUT_SEC, stop_check):
                logger.info('[商店采购] %s 已在目标页签', group_name)
            else:
                tab_confirmed = False
                logger.warning('[商店采购] %s 未确认到选中态页签，继续尝试商品匹配', group_name)

        # 2) 需要时点击页签切换（协会物资）
        if tab_template and os.path.isfile(tab_template):
            center = _locate(hwnd, tab_template, scales, confidences, TAB_TIMEOUT_SEC, stop_check)
            if center is not None:
                _click_window_local(hwnd, center[0], center[1], clicks=1)
                logger.info('[商店采购] %s 已点击页签切换', group_name)
                tab_confirmed = True
                if not _sleep(TAB_SWITCH_SETTLE_SEC, stop_check):
                    return False, '用户停止'
            else:
                if stop_check is not None and stop_check():
                    stopped = True
                    break
                logger.warning('[商店采购] %s 页签未匹配（可能已在目标页），继续', group_name)

        # 3) 逐商品购买
        for item in group.get("items", []) or []:
            if stopped:
                break
            if not isinstance(item, dict):
                continue
            item_name = str(item.get("name", "未命名商品") or "未命名商品")
            item_template = _abs_template(str(item.get("template", "") or ""))
            ocr_text = str(item.get("ocr_text", "") or "").strip()
            try:
                count = max(1, int(item.get("count", 1) or 1))
            except (TypeError, ValueError):
                count = 1

            has_template = bool(item_template) and os.path.isfile(item_template)
            if not has_template and not ocr_text:
                logger.error('[商店采购] %s/%s 模板缺失且无 OCR 兜底，跳过: %s', group_name, item_name, item_template)
                summaries.append(f"{group_name}/{item_name}: 模板缺失跳过")
                all_ok = False
                continue
            if not has_template:
                logger.info('[商店采购] %s/%s 无模板，使用 OCR 文字定位: %s', group_name, item_name, ocr_text)

            total_items += 1
            item_key = f"{group_name}/{item_name}"
            pre_done = tab_confirmed and item_key in done_items
            probe_item = item
            if pre_done and "_locate_timeout_sec" not in item:
                probe_item = dict(item)
                probe_item["_locate_timeout_sec"] = 2

            bought = 0
            reason = ""
            item_scroll = None if pre_done else scroll_finder
            for _ in range(count):
                buy_detail: Dict = {}
                result = _buy_once(
                    logger, hwnd, probe_item, confirm_template,
                    scales, confidences, stop_check,
                    scroll_finder=item_scroll,
                    step=step, detail_out=buy_detail,
                )
                if result == BOUGHT:
                    # 2027-01-01：数量控件一次买 N 个时 _buy_once 在 detail_out 里回报
                    # 实际买到的个数；旧口径/未配数量控件时缺省 1，行为不变。
                    try:
                        units = max(1, int(buy_detail.get("bought_units") or 1))
                    except (TypeError, ValueError):
                        units = 1
                    bought += units
                    if bought >= count:
                        break
                    if buy_detail.get("limit_reached"):
                        # 弹窗「月剩余」本来就少于 count：这次已把剩余买光，不再空转下一轮
                        reason = "月度券已售罄，按本月已完成处理"
                        break
                    continue
                if result == STOPPED:
                    stopped = True
                    reason = "用户停止"
                    break
                if result == SOLD_OUT:
                    reason = "月度券已售罄，按本月已完成处理"
                    break
                if result == NO_POPUP:
                    # `_buy_once` 内部已重试过一次（浮层遮挡可重试成功），仍无弹窗按上限处理
                    reason = "已达上限或无弹窗"
                    break
                if result == NOT_FULL:
                    reason = "页面仍有剩余，未买满"
                    break
                if result == ITEM_MISSING:
                    if bought == 0:
                        if pre_done:
                            reason = "本月前次已买完，按已购买处理"
                            break
                        # 2026-11-07 异环事故收口：一次都没定位到就判失败（不写月度
                        # 标记），不能把"看不到"硬说成"已购买"——布局变化时那是错的。
                        reason = "商品未在页面找到（模板/OCR 均未命中），不能按已购买处理"
                        break
                    missing_count += 1
                    reason = "页面上没看到该商品，按已购买处理"
                    break
                if result == CONFIRM_GONE_FAIL:
                    reason = "确认后弹窗未关"
                    break
                if result == REWARD_POPUP_STUCK:
                    reason = "「获得物品」浮层未关闭，无法继续采购"
                    break
                if result == PURCHASE_UNVERIFIED:
                    reason = "点完确认但限购/库存数字未变，疑似假成功"
                    break
                if result == QUANTITY_MISMATCH:
                    reason = str(buy_detail.get("reason") or "兑换数量未设到目标值，未点确认")
                    break

            if bought >= count:
                _record_done_monthly_item(eff_flow_key, item_key)
                logger.info('[商店采购] %s/%s 完成 %s/%s', group_name, item_name, bought, count)
                summaries.append(f"{group_name}/{item_name}: {bought}/{count}")
            else:
                log_fn = logger.info if reason in ALREADY_BOUGHT_REASONS else logger.warning
                log_fn(
                    f"[商店采购] {group_name}/{item_name}: {bought}/{count}（{reason or '未知'}）"
                )
                summaries.append(f"{group_name}/{item_name}: {bought}/{count}（{reason or '未知'}）")
                if reason not in ALREADY_BOUGHT_REASONS:
                    # 已达上限 / 页面没看到商品 = 本月已买过，正常业务状态，不计失败
                    all_ok = False
                elif not stopped:
                    _record_done_monthly_item(eff_flow_key, item_key)

    if total_items and missing_count == total_items:
        # 整张清单一件都没看到：按口径算"本月已买完"，但留一条可排查的日志
        logger.warning(
            '[商店采购] 清单 %s 项全部未在页面上出现，按本月已购买处理（如确认没买过，请检查商品模板 / OCR 文字）', total_items
        )

    # 采购后证据：仍停在商店页，能看到剩余月上限；stopped 时也留，记下停在哪
    detail = "，".join(summaries) if summaries else "无商品"
    if stopped:
        detail += "（用户停止）"
    elif not all_ok:
        detail += "（有未买够项，见日志）"
    capture_shop_evidence(
        logger, hwnd, flow_label=log_label, stage="采购后", summary=detail, annotate=True
    )

    if stopped:
        return False, "用户停止 | " + "，".join(summaries)
    # 2026-11-01 定案「记得返回」：买完退回主世界，别停在商店页
    _leave_shop_to_main(logger, hwnd, step, log_label, scales, confidences, stop_check)
    return all_ok, "，".join(summaries)
