"""游戏内「兑换商店」每月采购的通用流程（2026-10-25）。

目前使用者（都由对应月度流程驱动）：
- 绝区零 ZZZ_MONTHLY：主界面 ESC → 商城(24HOUR) → 信源清单 → **信号残响**
- 崩铁 HSR_MONTHLY：主界面 ESC → 商店 → 兑换商店 → **余烬兑换**
- 原神 GENSHIN_MONTHLY：主界面 ESC → 商城 → 尘辉兑换 → **星尘兑换**
- 异环 NTE_MONTHLY：主界面 ESC → 商城 → 集市兑换 → **迷迭兑换**
- 蓝色星原 AZUR_MONTHLY：ESC → 商城 → 底部分类条左拖 → 星轨兑换 → **星轨回归**

导航骨架一致（ESC 打开主菜单 → 点商店入口 → 点左侧/底部导航 → 点顶部页签 →
按清单逐个兑换 → ESC 回主世界），差异全在 step 配置里：入口文字/模板、导航文字与
搜索区域、底部导航拖动（`nav_drag`）、页签文字/模板、确认按钮模板、退出标志模板、
商品清单，以及买满模式（`buy_mode=max`：弹窗点 MAX 后兑换，按「本月限购」剩余数
补买到 0）。

**页签强校验（2026-10-25 两次定案「一定要进入余烬兑换/信号残响」）**：
页签模板一律裁「未选中态」。点完页签后必须等到模板消失（= 页签变成选中态）才算
进入成功；点两次仍未切换就整步失败，绝不"点一下就当成功"往下买。如果进来时模板
本来就不命中（上次已停在该页签，或模板失效），按 OCR 找到页签文字为依据继续，并在
日志里写明判定依据。

购买清单在 flow_configs.json 的 step.items。2026-10-25 定案「具体买什么下个月
告诉你」，两个流程当前都是空清单：空清单只记一条「待定」日志并直接返回，**不按 ESC、
不点开商店** —— 每月空跑一遍无关界面没有意义。

购买交互沿用后勤商店（runtime/zzz_monthly_shop.py::_buy_once）：点商品卡 → 弹确认
→ 点确认；弹窗默认数量 ×1，买 N 个 = N 轮。崩铁余烬兑换的弹窗形态尚未实跑，
下月补清单时先看日志，再按实际截图补 confirm_template，不要凭猜。

退出：买完按 ESC 逐层退，直到能看到 `exit_marker_template`（主世界特征：
绝区零「···」按钮 / 崩铁主界面图标）。先检查再按键，避免多按一次又把主世界切回菜单。
"""

from __future__ import annotations

import logging
import os
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import pyautogui

from ..settings.paths import resolve_template_path as _abs_template
from .monthly_shop_evidence import capture_shop_evidence
from .zzz_monthly_shop import (
    ALREADY_BOUGHT_REASONS,
    BOUGHT,
    CONFIRM_GONE_FAIL,
    INSUFFICIENT_CURRENCY,
    ITEM_MISSING,
    NO_POPUP,
    NON_MONTHLY_CARD,
    NOT_FULL,
    PURCHASE_UNVERIFIED,
    QUANTITY_MISMATCH,
    REWARD_POPUP_STUCK,
    SOLD_OUT,
    STOPPED,
    _buy_once,
    _dismiss_reward_popup,
    _frac_point,
    _locate,
    _locate_item,
    _locate_ocr,
    _monthly_share_sold_out,
    _read_item_remaining,
    _wait_gone,
)

LOGGER = logging.getLogger("GameAutomation")

MENU_ATTEMPTS = 3            # ESC 打开主菜单的尝试次数（三次都见不到商店入口 = 界面不对）
MENU_WAIT_SEC = 10           # 单次找商店入口超时
ESC_HOLD_SEC = 0.15          # 扫描码 ESC 的按住时长（2026-11-05 绝区零实机值）
NAV_WAIT_SEC = 20            # 商店页里找左侧导航超时（页面加载有过渡动画）
# 商店顶层页签（崩铁「推荐商店 / 常驻商店」）：2026-12-24 实锤——4.8 开服后点
# 「商店」默认落在「推荐商店」时装促销页，左侧兑换导航与顶部子页签只挂在
# 「常驻商店」下，旧流程当场搜不到「兑换商店」。step 配 `shop_tab_text` 才启用。
SHOP_TAB_ATTEMPTS = 2        # 顶层页签点击重试次数
SHOP_TAB_PROBE_SEC = 2       # 探针超时：先看导航行在不在（在就不用切页签）
SHOP_TAB_CONFIRM_SEC = 8     # 点完顶层页签后等左侧导航行出现
TAB_WAIT_SEC = 15            # 找目标页签超时
TAB_SWITCH_SEC = 8           # 点页签后等「未选中态」消失的超时
TAB_ATTEMPTS = 2             # 页签点击重试次数
SHORT_WAIT_SEC = 8           # 第二次及以后的重试用短超时
PAGE_ATTEMPTS = 2            # 「左侧导航 → 顶部页签」组合重试次数
PAGE_SETTLE_SEC = 2.0        # 页面切换稳定等待
EXIT_MAX_ESC = 3             # 退出时最多按几次 ESC
EXIT_CHECK_SEC = 5           # 每次 ESC 后等主世界特征出现的超时

# ── 商品列表翻页（2026-11-02）────────────────────────────────────────────
# 兑换页的商品排成可滚动网格，同屏只有 2~3 行：崩铁余烬兑换实测可见「命运的足迹 /
# 冒险记录 / 信用点 / 无生残刃…」，清单里的星轨专票/星轨通票在折叠区以下。
# 一次整窗 OCR 看不到 → 被"看不到=已买过"吞掉，静默漏买。
# 改成：当前视图定位不到就往下翻着找，翻遍列表仍没有才算"已买过"。
# 2026-11-04 三次取证（三月七 `module/automation/local_input.py::mouse_scroll`）：
# 它是 `for _ in range(count): pyautogui.scroll(-1, _pause=True)` —— **一次只发一格、
# 每格之间带 pause**，日志里「滚轮滚动 -12 次」「-40 次」就是这个循环。旧实现
# `pyautogui.scroll(-5)` 一次性发 delta=-600，Unity 网格逐帧吃 wheel 事件时会被
# 吞掉，表现正是「8 屏滚完商品卡一行没动」。这里照抄逐格 + 间隔，并改成 -12。
SCROLL_STEP = -12                   # 每屏 12 格单格滚轮事件（三月七同款量级）
SCROLL_TICK_PAUSE_SEC = 0.08        # 单格之间的间隔，让游戏逐帧处理
SCROLL_SETTLE_SEC = 0.6             # 滚完等列表重绘
SCROLL_MAX_PAGES = 8                # 最多往下翻几屏
SCROLL_ANCHOR_DEFAULT = (0.60, 0.55)  # 滚轮落点（窗口比例）：商品网格中部
# 2026-11-03 修：原来用 32x18 缩略图的 MD5 判断"滚动了没有"，卡片角标有闪烁/
# 光效，签名每帧都不同 → 「列表没变化」的熔断一次都没触发，每件商品 8 轮 x 25s
# OCR 全跑满（3 件烧了 12 分钟）。改成灰度缩略图的平均像素差：真实滚动差 > 10，
# 角标闪烁的面积极小（差 < 1），连续两次低于阈值才判定滚轮无效。
SCROLL_DIFF_THRESHOLD = 2.0
SCROLL_STATIC_STREAK = 2
# 翻页时每屏只需一次整窗 OCR 就能判断有没有该商品，不再等满 25s
SCROLL_LOCATE_OCR_TIMEOUT = 6
# 2026-11-04 二次实锤：像素差也被背景动画骗了 —— 余烬兑换每屏差 30~40，
# 失败截图里商品卡一行没换，effective 却被记成 8、scroll_verified_dead=0，
# 上层因此把「看不到」当「已买过」（07:51:45 日志实锤的漏买通道）。
# 现在以「列表文字签名」为准判断内容是否真的换了一批；滚轮连续无效时
# 改用拖动右侧滚动条（截图右缘能看到滚动条），两种都无效才判 dead。
SCROLL_BAR_X_FRAC = 0.995        # 滚动条贴着窗口右缘
SCROLL_BAR_TOP_FRAC = 0.34       # 滑块上部（往下拖的起点）
SCROLL_BAR_BOTTOM_FRAC = 0.76    # 往下拖的终点 / 往上拖的起点
# 2026-11-04 五次取证：`tasks/daily/ember_exchange.py::_scroll_to_bottom_for_retry`
# 才是三月七真正的「翻页」—— 商品在列表最底下，它不逐屏翻，而是顶部整屏扫一遍
# 后把没命中的商品记进 unresolved_items，鼠标移到列表中心
# `RETRY_SCROLL_CENTER_CROP=(955/1920,535/1080,10/1920,10/1080)`，
# 一次性 `mouse_scroll(120,-1,False)` **滚到底**，再补扫一次。
SCROLL_TO_BOTTOM_TICKS = 120
SCROLL_TO_BOTTOM_ANCHOR = (955 / 1920, 535 / 1080)
SCROLL_BOTTOM_TICK_SEC = 0.01
SCROLL_BOTTOM_SETTLE_SEC = 1.0

# 已选中页签的亮度判据：选中态是亮色胶囊（绝区零黄底 / 崩铁白底），
# 未选中态是暗底白字。实测 1919x1079：绝区零 145 vs 78，崩铁 188 vs 53。
# 取区块尺寸按窗口比例换算，阈值可用 step.tab_selected_brightness 覆盖。
TAB_PATCH_WIDTH_FRAC = 0.05
TAB_PATCH_HEIGHT_FRAC = 0.035
TAB_SELECTED_BRIGHTNESS = 110.0
FORBIDDEN_MIN_CONF = 0.5    # 错页签拦截的 OCR 置信度下限
CONTENT_MIN_CONF = 0.45     # 页签内容强校验（专属商品 OCR）置信度下限

# 2026-12-04 异环实锤（11:51:32 OCR 日志 + 失败取证图）：月商店进场时游戏弹
# 「获得物品（点击空白区域关闭）」登录奖励浮层，把主菜单入口挡住——浮层挂着
# 时整窗 OCR 搜不到「商城」，而 ESC 对它只是先关浮层、再按才开主菜单，白白
# 烧掉一轮重试。门控刻意用窄口径（不含 zzz_monthly_shop.REWARD_POPUP_TEXTS
# 里的裸「获得」——主世界任务文案可能带「获得」，误判会在大世界右下角点一下），
# 确认命中才复用实机验证过的 `_dismiss_reward_popup` 点空白关闭。
LOGIN_POPUP_MARKERS = ("获得物品", "点击空白区域关闭")


def _content_markers_present(
    logger: logging.Logger,
    hwnd: int,
    markers: Sequence[str],
) -> Optional[str]:
    """全窗 OCR 找目标页签的专属商品（如原神星尘页的「摩拉」）。

    页签选中态的模板/亮度天然容易混淆（实测未选中态模板在已选中页仍 0.854），
    所以有专属商品可查时以页面内容为准。窗口不可用/OCR 失败返回 None，
    调用方必须按「未确认」处理，绝不放行购买。
    """
    markers = [str(m).strip() for m in markers or [] if str(m).strip()]
    if not markers:
        return None
    try:
        from .ocr_click_tester import ocr_window_content

        items = ocr_window_content(logger, hwnd)
    except Exception as exc:  # noqa: BLE001 - OCR 失败按未确认处理
        logger.debug('[每月兑换] 页签内容校验 OCR 失败: %s', exc)
        return None
    for item in items or []:
        text = str(item.get("text") or "")
        if not text:
            continue
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < CONTENT_MIN_CONF:
            continue
        for marker in markers:
            if marker in text:
                return marker
    return None


def _sleep(seconds: float, stop_check: Optional[Callable[[], bool]] = None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 + 续任务
    心跳）；保留模块级别名是为了既有套件 `patch.object(mx, "_sleep", ...)` 继续生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


def _press_escape(hwnd: int) -> None:
    """在游戏窗口内按 ESC：必须发带硬件扫描码的按键，且按住一小会儿。

    2026-11-05 绝区零实机逐项对比（双方都提权、UIPI 无阻碍、前台窗口就是游戏）：
    - `pyautogui.press("escape")` / `keyDown+keyUp` / `press("f3")` —— 全无反应，
      主菜单根本打不开，`_open_exchange_page` 按 3 次 ESC 全是白按；
    - `win32api.keybd_event(vk, MapVirtualKey(vk), ...)` 按住 0.15s ——
      vk=114 立刻开出城募页面、vk=27 一次退回主世界、再一次开出主菜单。
    Unity 只认带扫描码的按键事件。这里统一改掉，崩铁/异环的 ESC 退出链路
    同样受益；用 finally 保证异常时也会松开键，不留下卡住的 ESC。
    """
    import win32api
    import win32con

    from .foreground_flow_runner import _focus_window

    _focus_window(hwnd)
    vk = win32con.VK_ESCAPE
    scan = win32api.MapVirtualKey(vk, 0)
    try:
        win32api.keybd_event(vk, scan, 0, 0)
        time.sleep(ESC_HOLD_SEC)
    finally:
        win32api.keybd_event(vk, scan, win32con.KEYEVENTF_KEYUP, 0)


def _visible_texts(logger: logging.Logger, hwnd: int) -> List[Dict]:
    """当前窗口的 OCR 结果（单独抽出便于测试替换）。"""
    from .ocr_click_tester import ocr_window_content

    return ocr_window_content(logger, hwnd=hwnd) or []


def _check_forbidden_texts(
    logger: logging.Logger,
    hwnd: int,
    step: Dict,
    label: str,
) -> Tuple[bool, str]:
    """错页签拦截：目标页签上绝不该出现的文字命中即失败，不进入购买。

    三个游戏的口径一致：
    - 绝区零：信号余波的硫磺石/燃狱齿轮/嵌合编译器/啜泣摇篮（RapidOCR 会把它认成
      「嚼泣摇篮」，配置里两个写法都列）
    - 崩铁：星芒兑换的五星光锥（银河铁道之夜等五件）
    - 原神：星辉兑换的宗室武器（长剑/大剑/猎枪/秘法录/长弓）
    OCR 失败只告警不拦截（页签本身已有模板/亮度校验，这里是第二道防线）。
    """
    forbidden = [str(t).strip() for t in (step.get("forbidden_texts") or []) if str(t).strip()]
    if not forbidden:
        return True, ""
    try:
        results = _visible_texts(logger, hwnd)
    except Exception as exc:
        logger.warning('[%s] 错页签校验 OCR 失败，跳过这道额外校验: %s', label, exc)
        return True, ""

    for item in results:
        try:
            confidence = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < FORBIDDEN_MIN_CONF:
            continue
        text = str(item.get("text") or "")
        compact = text.replace(" ", "")
        for bad in forbidden:
            if bad in compact:
                logger.error(
                    '[%s] 检测到「%s」(%.2f)，当前不在目标页签，放弃购买', label, text, confidence
                )
                return False, f"检测到「{text}」，当前不在目标页签"
    return True, ""


def _region_frac(step: Dict, key: str) -> Optional[Sequence[float]]:
    raw = step.get(key)
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        frac = [float(v) for v in raw]
    except (TypeError, ValueError):
        return None
    if not (0.0 <= frac[0] < frac[2] <= 1.0 and 0.0 <= frac[1] < frac[3] <= 1.0):
        return None
    return frac


def _locate_ocr_region(
    logger: logging.Logger,
    hwnd: int,
    text: str,
    timeout_sec: int,
    region_frac: Sequence[float],
    stop_check: Optional[Callable[[], bool]] = None,
    interval: float = 0.5,
) -> Optional[Tuple[int, int]]:
    """在窗口的相对区域内 OCR 定位（按窗口尺寸换算屏幕区域）。

    崩铁左侧导航有「商店 / 兑换商店」面包屑与导航行同文案，必须限定区域才能点对；
    绝区零不传 region_frac，走全窗定位。
    """
    from .foreground_flow_runner import _focus_window, _ocr_locate_in_window, _window_rect

    end = time.time() + max(1, int(timeout_sec))
    while time.time() < end:
        if stop_check is not None and stop_check():
            return None
        rect = _window_rect(hwnd)
        if not rect:
            return None
        left, top, width, height = rect
        fx1, fy1, fx2, fy2 = region_frac
        search_region = (
            left + int(width * fx1),
            top + int(height * fy1),
            max(1, int(width * (fx2 - fx1))),
            max(1, int(height * (fy2 - fy1))),
        )
        _focus_window(hwnd)
        center = _ocr_locate_in_window(logger, hwnd, text, search_region=search_region)
        if center:
            return center
        if not _sleep(interval, stop_check):
            return None
    return None


def _find_shop_entry(
    logger: logging.Logger,
    hwnd: int,
    template: str,
    text: str,
    scales,
    confidences,
    timeout_sec: int,
    stop_check: Optional[Callable[[], bool]],
    point_frac: Optional[Sequence[float]] = None,
) -> Optional[Tuple[int, int]]:
    """主菜单里的商店入口：模板 → OCR 文字 → 固定比例坐标。

    2026-11-05 绝区零实机：主菜单底部商城入口是「24 HOUR」纯图标，OCR 把
    它认成 `24 / HOUR`，中文「商城」标签太小也常常识别不到；模板在动态背景下
    也可能失配。`point_frac` 是最后一道兜底，坐标系与 `_locate` / `_locate_ocr`
    一致（窗口局部像素），调用方只在按过 ESC 之后才传，避免在主世界瞎点。
    """
    if template and os.path.isfile(template):
        center = _locate(hwnd, template, scales, confidences, timeout_sec, stop_check)
        if center:
            return center
    center = _locate_ocr(logger, hwnd, text, SHORT_WAIT_SEC, stop_check)
    if center:
        return center
    if point_frac:
        fixed = _frac_point(hwnd, point_frac)
        if fixed:
            logger.info("[每月兑换] 模板/OCR 都没命中商店入口，改用固定比例坐标 @ %s", fixed)
            return fixed
    return None


def _tab_brightness(logger: logging.Logger, hwnd: int, center: Tuple[int, int]) -> Optional[float]:
    """采样页签中心小块的灰度均值，用于判定「是否选中态」。读不到返回 None。"""
    from PIL import ImageStat

    from .foreground_flow_runner import _window_rect

    rect = _window_rect(hwnd)
    if not rect:
        return None
    left, top, width, height = rect
    pw = max(24, int(width * TAB_PATCH_WIDTH_FRAC))
    ph = max(16, int(height * TAB_PATCH_HEIGHT_FRAC))
    box = (
        left + int(center[0]) - pw // 2,
        top + int(center[1]) - ph // 2,
        pw,
        ph,
    )
    try:
        patch = pyautogui.screenshot(region=box).convert("L")
        return float(ImageStat.Stat(patch).mean[0])
    except Exception as exc:
        logger.debug('[每月兑换] 读取页签亮度失败: %s', exc)
        return None


def _select_tab(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    step: Dict,
    label: str,
    tab_text: str,
    tab_template: str,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str]:
    """点顶部页签并验证真的进入目标页签。

    定位优先级：未选中态模板 → OCR 页签文字 → 相邻页签中点
    （崩铁「余烬兑换」会被 RapidOCR 认成「余煨兑换」，中点兜底实测必要）。

    验证分两条路：
    - 模板命中（= 当前未选中）：点完必须等到模板消失，点两次仍不消失就整步失败；
    - 模板不命中（= 已在目标页签 / 模板失效）：用页签中心亮度确认选中态，
      亮度不够就点一次再测，仍不够同样失败 —— 绝不在无法确认页签的情况下往下买。
    """
    from .foreground_flow_runner import _click_window_local

    has_template = bool(tab_template) and os.path.isfile(tab_template)
    try:
        threshold = float(step.get("tab_selected_brightness", TAB_SELECTED_BRIGHTNESS) or TAB_SELECTED_BRIGHTNESS)
    except (TypeError, ValueError):
        threshold = TAB_SELECTED_BRIGHTNESS
    between = [str(t).strip() for t in (step.get("tab_between_texts") or []) if str(t).strip()]
    content_markers = [
        str(t).strip() for t in (step.get("tab_content_markers") or []) if str(t).strip()
    ]
    tab_point_frac = step.get("tab_point_frac")

    # 内容优先：目标页签有专属商品（原神星尘页的摩拉/嬗变之尘等）时，以页面内容为准。
    # 页签选中态模板/亮度在视觉上天然容易混淆，不再作为该游戏的放行依据。
    if content_markers:
        hit = _content_markers_present(logger, hwnd, content_markers)
        if hit:
            logger.info('[%s] 已在「%s」（页面出现专属商品「%s」）', label, tab_text, hit)
            return True, f"已在「{tab_text}」"
        # 动态定位优先（OCR 页签文字 → 相邻页签中点），防活动/联动新增临时页签把固定坐标挤歪
        # （2026-12-23 鸣潮海市兑换新增「幻梦珊瑚」页签，旧坐标点到「余波珊瑚」）；
        # 文字认错（如异环「迷迭兑换」→「迷送兑换」）时再回退 tab_point_frac，点完仍用专属商品校验。
        center = _locate_ocr(logger, hwnd, tab_text, SHORT_WAIT_SEC, stop_check)
        if center is None and len(between) >= 2:
            left = _locate_ocr(logger, hwnd, between[0], SHORT_WAIT_SEC, stop_check)
            right = _locate_ocr(logger, hwnd, between[1], SHORT_WAIT_SEC, stop_check)
            if left and right:
                center = ((left[0] + right[0]) // 2, (left[1] + right[1]) // 2)
                logger.info(
                    '[%s] 页签文字未识别，按相邻「%s」「%s」中点定位 @ %s',
                    label, between[0], between[1], center,
                )
        if center is None and tab_point_frac:
            center = _frac_point(hwnd, tab_point_frac)
            if center:
                logger.info(
                    '[%s] OCR/中点未命中，回退固定比例坐标定位「%s」页签 @ %s',
                    label, tab_text, center,
                )
        if center is None:
            return False, f"未找到「{tab_text}」页签"
        for attempt in range(1, TAB_ATTEMPTS + 1):
            if stop_check is not None and stop_check():
                return False, "用户停止"
            _click_window_local(hwnd, center[0], center[1], clicks=1)
            logger.info('[%s] 已点击「%s」页签 @ %s（内容校验，第 %s 次）', label, tab_text, center, attempt)
            _sleep(1.0, stop_check)
            hit = _content_markers_present(logger, hwnd, content_markers)
            if hit:
                logger.info('[%s] 内容确认已在「%s」（看到专属商品「%s」）', label, tab_text, hit)
                return True, f"已切换到「{tab_text}」"
            logger.warning('[%s] 点击后仍看不到「%s」专属商品，重试', label, tab_text)
        return False, (
            f"未确认在「{tab_text}」"
            f"（未看到 {'/'.join(content_markers)} 等专属商品），未购买"
        )

    center = _frac_point(hwnd, tab_point_frac) if tab_point_frac else None
    if center:
        logger.info('[%s] 按固定比例坐标定位「%s」页签 @ %s', label, tab_text, center)
    unselected = None
    if center is None:
        unselected = _locate(hwnd, tab_template, scales, confidences, TAB_WAIT_SEC, stop_check) if has_template else None
        center = unselected
    if center is None:
        center = _locate_ocr(logger, hwnd, tab_text, SHORT_WAIT_SEC, stop_check)
    if center is None and len(between) >= 2:
        left = _locate_ocr(logger, hwnd, between[0], SHORT_WAIT_SEC, stop_check)
        right = _locate_ocr(logger, hwnd, between[1], SHORT_WAIT_SEC, stop_check)
        if left and right:
            center = ((left[0] + right[0]) // 2, (left[1] + right[1]) // 2)
            logger.info(
                '[%s] 页签文字未识别，按相邻「%s」「%s」中点定位 @ %s', label, between[0], between[1], center
            )
    if center is None:
        return False, f"未找到「{tab_text}」页签"

    if has_template and unselected is not None:
        for attempt in range(1, TAB_ATTEMPTS + 1):
            if stop_check is not None and stop_check():
                return False, "用户停止"
            _click_window_local(hwnd, center[0], center[1], clicks=1)
            logger.info('[%s] 已点击「%s」页签 @ %s（第 %s 次）', label, tab_text, center, attempt)
            if _wait_gone(hwnd, tab_template, scales, confidences, TAB_SWITCH_SEC, stop_check):
                logger.info('[%s] 页签已切换（未选中态模板消失）', label)
                _sleep(0.5, stop_check)
                return True, f"已切换到「{tab_text}」"
            logger.warning('[%s] 点击后「%s」仍是未选中态，重试', label, tab_text)
            unselected = _locate(hwnd, tab_template, scales, confidences, SHORT_WAIT_SEC, stop_check)
            if unselected is None:
                return True, f"已切换到「{tab_text}」"
            center = unselected
        return False, f"未能切换到「{tab_text}」页签（仍停留在其它页签）"

    # 模板不命中：已在目标页签，或模板/分辨率导致失效 —— 用亮度确认
    brightness = _tab_brightness(logger, hwnd, center)
    if brightness is not None and brightness >= threshold:
        logger.info('[%s] 「%s」已是选中态（亮度 %.0f ≥ %.0f）', label, tab_text, brightness, threshold)
        return True, f"「{tab_text}」已处于选中态"

    for attempt in range(1, TAB_ATTEMPTS + 1):
        if stop_check is not None and stop_check():
            return False, "用户停止"
        _click_window_local(hwnd, center[0], center[1], clicks=1)
        logger.info('[%s] 已点击「%s」页签 @ %s（亮度判定路径，第 %s 次）', label, tab_text, center, attempt)
        _sleep(0.8, stop_check)
        brightness = _tab_brightness(logger, hwnd, center)
        if brightness is not None and brightness >= threshold:
            logger.info('[%s] 页签已选中（亮度 %.0f ≥ %.0f）', label, brightness, threshold)
            return True, f"已切换到「{tab_text}」"

    if brightness is None:
        return False, f"无法读取「{tab_text}」页签亮度，未确认已进入目标页签"
    return False, f"未能切换到「{tab_text}」页签（亮度 {brightness:.0f} < {threshold:.0f}）"


def _dismiss_login_popup_if_present(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    stop_check: Optional[Callable[[], bool]],
) -> None:
    """进场时的登录奖励浮层（获得物品/点击空白区域关闭）点空白关掉。

    2026-12-04 异环实锤：月商店补跑点完「进入游戏」进主城，登录奖励浮层挂在
    屏幕中央（OCR 只见「获得物品/90/30000/点击空白区域关闭」几行字），商城
    入口搜索整轮空转。窄口径确认命中后交给 `_dismiss_reward_popup`（11-05 起
    在采购链路实机验证：异环浮层点右下角空白即关），关不掉时由它的错误日志
    收场，不影响后续 ESC 逐层兜底。
    """
    try:
        results = _visible_texts(logger, hwnd)
    except Exception as exc:  # noqa: BLE001 - OCR 不可用就交给原有 ESC 兜底
        logger.debug('[%s] 登录浮层检测 OCR 失败，跳过: %s', label, exc)
        return
    for item in results:
        try:
            conf = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < FORBIDDEN_MIN_CONF:
            continue
        text = str(item.get("text") or "").replace(" ", "")
        for marker in LOGIN_POPUP_MARKERS:
            if marker in text:
                logger.info('[%s] 检测到登录奖励浮层（命中「%s」），点空白关闭', label, marker)
                _dismiss_reward_popup(logger, hwnd, label)
                _sleep(0.5, stop_check)
                return


def _ensure_shop_tab(
    logger: logging.Logger,
    hwnd: int,
    step: Dict,
    label: str,
    nav_text: str,
    nav_region: Optional[Sequence[float]],
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str]:
    """确认商店停在「带目标左侧导航」的顶层页签上（崩铁：推荐商店 / 常驻商店）。

    2026-12-24 实锤（12-23 4.8 开服后连续两次失败，取证图是推荐商店时装页
    「时若浮光」）：崩铁点「商店」进来默认停在「推荐商店」，「兑换商店 /
    聚灵铸星 / 外观商店 / 协议商店 / 捕获梦华 / 星琼购买」六行导航与顶部
    「星芒兑换…戏言成真」子页签**只挂在常驻商店下**；推荐商店左栏是装扮卡片、
    顶栏只有两个页签。旧流程在该页面上搜 20 秒「兑换商店」零命中，连带
    「戏言成真」判未找到、整步失败。

    口径：只有 step 配了 `shop_tab_text` 才启用（其它游戏不配 = 行为完全不变）。
    ① 先探一次 `nav_text`，已经在目标子页就不点（客户端会记住上次停留的页签，
       省一次挥动，也不把已在正确页面的流程推去重选）；
    ② 点了必须等 `nav_text` 真的出现才算切过去——切页属 B 类操作，允许
       `shop_tab_point_frac` 兜底点击，但一定由导航行接住，绝不放行到购买；
    ③ 两轮都确认不了 → 整步失败，原因写清是哪个顶层页签没切过去。
    """
    from .foreground_flow_runner import _click_window_local

    tab_text = str(step.get("shop_tab_text") or "").strip()
    if not tab_text:
        return True, ""
    if not nav_text:
        # 没有左侧导航就没有「切没切过去」的判据：不点，交给后续页签判据（模板/
        # 内容标记）兜底。这里点一下等于制造一次无法验证的盲点。
        logger.debug('[%s] 配了 shop_tab_text 但没有 nav_text，跳过顶层页签切换', label)
        return True, ""
    point_frac = step.get("shop_tab_point_frac")
    region = _region_frac(step, "shop_tab_region_frac")

    def _probe_nav(timeout_sec: int) -> Optional[Tuple[int, int]]:
        if not nav_text:
            return None
        if nav_region:
            return _locate_ocr_region(logger, hwnd, nav_text, timeout_sec, nav_region, stop_check)
        return _locate_ocr(logger, hwnd, nav_text, timeout_sec, stop_check)

    if _probe_nav(SHOP_TAB_PROBE_SEC):
        logger.info('[%s] 商店已在含「%s」的顶层页，无需切换「%s」', label, nav_text, tab_text)
        return True, ""

    target = nav_text or "目标导航"
    last_reason = f"未识别到商店顶层页签「{tab_text}」"
    for attempt in range(1, SHOP_TAB_ATTEMPTS + 1):
        if stop_check is not None and stop_check():
            return False, "用户停止"
        if region:
            center = _locate_ocr_region(logger, hwnd, tab_text, SHORT_WAIT_SEC, region, stop_check)
        else:
            center = _locate_ocr(logger, hwnd, tab_text, SHORT_WAIT_SEC, stop_check)
        if center is None and point_frac:
            center = _frac_point(hwnd, point_frac)
            if center:
                logger.info(
                    '[%s] OCR 未认到「%s」，回退固定比例坐标 @ %s（点完仍用「%s」校验）',
                    label, tab_text, center, target,
                )
        if center is None:
            # 同一画面再搜一次也是零命中，交给上层按失败收工（省一轮 20s 导航搜索）
            return False, last_reason
        _click_window_local(hwnd, center[0], center[1], clicks=1)
        logger.info('[%s] 已点击商店顶层页签「%s」@ %s（第 %s 次）', label, tab_text, center, attempt)
        _sleep(PAGE_SETTLE_SEC, stop_check)
        if _probe_nav(SHOP_TAB_CONFIRM_SEC):
            logger.info('[%s] 已切到含「%s」的顶层页（「%s」确认）', label, target, tab_text)
            return True, ""
        last_reason = f"点「{tab_text}」后仍看不到「{target}」"
        logger.warning('[%s] %s（第 %s 次）', label, last_reason, attempt)
    return False, last_reason


def _open_exchange_page(
    logger: logging.Logger,
    hwnd: int,
    step: Dict,
    label: str,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str]:
    """主界面 → 商店 → 导航（左侧/底部）→ 目标页签。返回 (是否到达, 说明)。"""
    from .foreground_flow_runner import _click_window_local

    shop_template = _abs_template(str(step.get("shop_entry_template") or ""))
    shop_text = str(step.get("shop_entry_text") or "商店").strip() or "商店"
    nav_text = str(step.get("nav_text") or "").strip()
    nav_region = _region_frac(step, "nav_region_frac")
    tab_text = str(step.get("tab_text") or "").strip()
    tab_template = _abs_template(str(step.get("tab_template") or ""))

    # 固定比例坐标只在按过 ESC（确认已进主菜单）之后才允许用；第一轮还在
    # 主世界时直接点会把点击浪费在大世界上。
    entry_point_frac = step.get("shop_entry_point_frac")
    entry = None
    for attempt in range(1, MENU_ATTEMPTS + 1):
        if stop_check is not None and stop_check():
            return False, "用户停止"
        # 进城常挂着「获得物品（点击空白区域关闭）」登录奖励浮层（2026-12-04
        # 异环实锤），先点空白清屏再搜，不然入口搜索整轮空转。
        _dismiss_login_popup_if_present(logger, hwnd, label, stop_check)
        entry = _find_shop_entry(
            logger, hwnd, shop_template, shop_text, scales, confidences,
            MENU_WAIT_SEC, stop_check,
            point_frac=entry_point_frac if attempt > 1 else None,
        )
        if entry:
            break
        # 看不到商店入口：多半还停在大世界（需要 ESC 打开菜单），逐次 ESC 退一层再找
        logger.info('[%s] 未见「%s」入口，按 ESC 打开主菜单（第 %s 次）', label, shop_text, attempt)
        _press_escape(hwnd)
        _sleep(1.5, stop_check)
    if entry is None:
        # 2026-12-04 异环实锤：循环最后一次 ESC 可能刚好把主菜单打开（前面几次
        # 分别被进城加载吞掉、关掉登录奖励浮层），旧代码 ESC 后不再搜索就直接
        # 判「未找到入口」——失败 2 秒后的取证截图里「商城」清清楚楚（conf 1.00）。
        # 这里补搜最后一轮，固定比例坐标兜底一并启用（此时必然按过 ESC，符合
        # 它「只在按过 ESC 后才允许用」的前提）。
        entry = _find_shop_entry(
            logger, hwnd, shop_template, shop_text, scales, confidences,
            MENU_WAIT_SEC, stop_check, point_frac=entry_point_frac,
        )
    if entry is None:
        return False, f"未找到主菜单「{shop_text}」入口"

    _click_window_local(hwnd, entry[0], entry[1], clicks=1)
    logger.info('[%s] 已点击「%s」入口 @ %s', label, shop_text, entry)
    _sleep(PAGE_SETTLE_SEC, stop_check)

    # 横向导航条的游戏（蓝色星原）：目标分类在屏幕外，先把底栏向左拖一屏。
    nav_drag = step.get("nav_drag")
    if isinstance(nav_drag, dict) and nav_drag:
        _drag_shop_nav(logger, hwnd, nav_drag, stop_check)

    # 商店顶层页签（崩铁：推荐商店/常驻商店）：左侧兑换导航与顶部子页签只挂在
    # 常驻商店下，4.8 起点「商店」默认落在推荐商店 → 不先切过来，下面整段
    # 导航搜索必然空转（2026-12-24 两次失败）。未配 shop_tab_text 的游戏直接放行。
    shop_tab_ok, shop_tab_reason = _ensure_shop_tab(
        logger, hwnd, step, label, nav_text, nav_region, stop_check,
    )
    if not shop_tab_ok:
        return False, shop_tab_reason

    last_reason = ""
    nav_seen = False
    for attempt in range(1, PAGE_ATTEMPTS + 1):
        if stop_check is not None and stop_check():
            return False, "用户停止"

        nav = None
        if nav_text:
            if nav_region:
                nav = _locate_ocr_region(
                    logger, hwnd, nav_text,
                    NAV_WAIT_SEC if attempt == 1 else SHORT_WAIT_SEC,
                    nav_region, stop_check,
                )
            else:
                nav = _locate_ocr(
                    logger, hwnd, nav_text,
                    NAV_WAIT_SEC if attempt == 1 else SHORT_WAIT_SEC,
                    stop_check,
                )
            if nav:
                nav_seen = True
                _click_window_local(hwnd, nav[0], nav[1], clicks=1)
                logger.info('[%s] 已点击左侧「%s」@ %s', label, nav_text, nav)
                _sleep(PAGE_SETTLE_SEC, stop_check)
            else:
                logger.warning('[%s] 商店页未识别到「%s」（第 %s 次）', label, nav_text, attempt)

        if tab_text:
            tab_ok, tab_msg = _select_tab(
                logger, hwnd, step, label, tab_text, tab_template,
                scales, confidences, stop_check,
            )
            if tab_ok:
                return True, tab_msg
            last_reason = tab_msg
            logger.warning('[%s] %s（第 %s 次）', label, tab_msg, attempt)
        else:
            # 没有页签要求：确认导航点过即可
            if nav:
                return True, f"已进入「{nav_text}」页面"
            last_reason = f"未识别到「{nav_text}」"

        if nav is None:
            # 连导航文字都认不到，再重试也是同一画面，直接收工
            break

    if nav_text and not nav_seen:
        # 旧口径只说「未找到页签」，把「商店压根没停在正确顶层页」这层原因藏掉了
        # （2026-12-23/24 复盘两次都在这里绕圈）。失败文案直接点出导航缺失。
        return False, (
            f"商店页未识别到「{nav_text}」"
            f"（左侧导航缺失：商店可能停在其它顶层页签，核对 shop_tab_text / nav_region_frac）"
        )
    return False, last_reason or "未能进入目标页面"


def _scroll_anchor_point(hwnd: int, anchor_frac) -> Optional[Tuple[int, int]]:
    """滚轮落点的屏幕坐标（窗口相对比例 → 屏幕绝对坐标）。"""
    try:
        from .foreground_flow_runner import _window_rect

        rect = _window_rect(hwnd)
        if not rect:
            return None
        left, top, width, height = rect
        fx, fy = float(anchor_frac[0]), float(anchor_frac[1])
        if not (0.0 < fx < 1.0 and 0.0 < fy < 1.0):
            return None
        return (int(left + width * fx), int(top + height * fy))
    except Exception as exc:  # noqa: BLE001 - 换算失败就当不能滚
        LOGGER.debug("[每月兑换] 滚轮落点换算失败: %s", exc)
        return None


def _scroll_shop_list(
    logger: logging.Logger,
    hwnd: int,
    amount: int,
    anchor_frac,
    stop_check: Optional[Callable[[], bool]] = None,
) -> bool:
    """在商品网格上滚一屏：逐格发送单格滚轮事件，返回是否执行成功。

    不能写成 `pyautogui.scroll(amount)` 一次发完 —— 三月七的实机日志证明
    游戏列表只吃「一格一个事件、事件之间有间隔」的滚动。见 SCROLL_STEP 注释。
    """
    point = _scroll_anchor_point(hwnd, anchor_frac)
    if not point:
        return False
    try:
        from .foreground_flow_runner import _focus_window

        _focus_window(hwnd)
        pyautogui.moveTo(point[0], point[1])
        step = -1 if int(amount) < 0 else 1
        for _ in range(abs(int(amount))):
            if stop_check is not None and stop_check():
                return False
            pyautogui.scroll(step)
            _sleep(SCROLL_TICK_PAUSE_SEC, stop_check)
    except Exception as exc:  # noqa: BLE001 - 滚不动不影响主流程
        logger.debug('[每月兑换] 滚动商品列表失败: %s', exc)
        return False
    _sleep(SCROLL_SETTLE_SEC, stop_check)
    return True


def _list_text_signature(logger: logging.Logger, hwnd: int):
    """当前商品列表的 OCR 文字集合签名，用来判列表是否真换了内容。

    2026-11-04 20:17 实跑教训：首版把 y//24 分桶塞进签名，卡片光效让 OCR
    框每帧抖 1~2px 就跨桶，8 屏全判「文字变化」，`effective=8`、一次都没
    切到拖动滚动条，严格语义形同虚设。现在**只收文字、不带坐标**，并且用
    Jaccard 差异率（见 `_signatures_differ`）容忍少量 OCR 抖动。
    取不到 OCR 时返回 None，调用方自动退回旧的像素差判据。
    """
    try:
        from .ocr_click_tester import ocr_window_content

        items = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - OCR 不可用就退回像素差
        LOGGER.debug("[每月兑换] 列表文字签名 OCR 失败: %s", exc)
        return None
    parts = set()
    for item in items:
        text = str(item.get("text") or "").strip()
        if len(text) < 2:
            continue
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.55:
            continue
        parts.add(text)
    return frozenset(parts) if parts else None


def _signatures_differ(before, after, ratio: float = 0.12) -> bool:
    """两屏文字集合是否真的换了一批内容（差异率 > 12% 才算滚了）。

    游戏卡片光效会让单帧 OCR 少认/多认一两条，全等比较太严；用对称差集
    占并集的比例容忍这种噪声。任一为空时按"变了"处理，交回像素差兜底。
    """
    if before is None or after is None:
        return True
    a, b = frozenset(before), frozenset(after)
    if a == b:
        return False
    union = a | b
    return bool(union) and len(a ^ b) / len(union) > ratio


def _drag_shop_nav(
    logger: logging.Logger,
    hwnd: int,
    cfg: Dict,
    stop_check: Optional[Callable[[], bool]] = None,
) -> bool:
    """商店页横向导航条的拖动（蓝色星原商城底部面板）。

    蓝色星原商城没有左侧导航：分类条在底部，默认只露出「新星优荐…凝聚空晶」，
    「星轨兑换」在屏幕外，需要把底栏向左拖一屏（2026-11-29 截图实测流程）。
    拖动本身不做点击判定，拖完仍按 nav_text 的 OCR 结果决定是否点导航。
    """
    from_frac = cfg.get("from_frac")
    to_frac = cfg.get("to_frac")
    if not (isinstance(from_frac, (list, tuple)) and len(from_frac) == 2):
        return False
    if not (isinstance(to_frac, (list, tuple)) and len(to_frac) == 2):
        return False
    try:
        from .foreground_flow_runner import _focus_window, _window_rect

        rect = _window_rect(hwnd)
        if not rect:
            return False
        left, top, width, height = rect
        try:
            times = max(1, min(3, int(cfg.get("times", 1) or 1)))
        except (TypeError, ValueError):
            times = 1
        try:
            duration = max(0.1, float(cfg.get("duration_sec", 0.45) or 0.45))
        except (TypeError, ValueError):
            duration = 0.45
        try:
            settle = max(0.0, float(cfg.get("settle_sec", 1.0) or 1.0))
        except (TypeError, ValueError):
            settle = 1.0
        start = (
            int(left + width * float(from_frac[0])),
            int(top + height * float(from_frac[1])),
        )
        end = (
            int(left + width * float(to_frac[0])),
            int(top + height * float(to_frac[1])),
        )
        _focus_window(hwnd)
        for _ in range(times):
            if stop_check is not None and stop_check():
                return False
            pyautogui.moveTo(start[0], start[1])
            pyautogui.mouseDown()
            pyautogui.moveTo(end[0], end[1], duration=duration)
            pyautogui.mouseUp()
            _sleep(settle, stop_check)
    except Exception as exc:  # noqa: BLE001 - 拖不动按未执行处理，交给后续 OCR 判定
        logger.warning('[每月兑换] 拖动商店底部导航失败: %s', exc)
        return False
    logger.info('[每月兑换] 已将底部导航从 %s 拖到 %s（%s 次）', start, end, times)
    return True


def _drag_shop_scrollbar(
    logger: logging.Logger,
    hwnd: int,
    downward: bool = True,
    stop_check: Optional[Callable[[], bool]] = None,
) -> bool:
    """滚轮对游戏内网格无效时的兜底：直接拖右侧滚动条滑块。

    2026-11-04 证据图右缘 x≈957/960、y≈150~430/540 有一条滚动条滑块，
    说明列表本身可滚，只是 Unity 网格不吃 WM_MOUSEWHEEL。
    """
    try:
        from .foreground_flow_runner import _focus_window, _window_rect

        rect = _window_rect(hwnd)
        if not rect:
            return False
        left, top, width, height = rect
        x = int(left + width * SCROLL_BAR_X_FRAC)
        y_from = SCROLL_BAR_TOP_FRAC if downward else SCROLL_BAR_BOTTOM_FRAC
        y_to = SCROLL_BAR_BOTTOM_FRAC if downward else SCROLL_BAR_TOP_FRAC
        _focus_window(hwnd)
        pyautogui.moveTo(x, int(top + height * y_from))
        pyautogui.mouseDown()
        pyautogui.moveTo(x, int(top + height * y_to), duration=0.35)
        pyautogui.mouseUp()
    except Exception as exc:  # noqa: BLE001 - 拖不动就如实返回 False
        logger.debug('[每月兑换] 拖动滚动条失败: %s', exc)
        return False
    _sleep(SCROLL_SETTLE_SEC, stop_check)
    return True


def _scroll_list_to_edge(
    logger: logging.Logger,
    hwnd: int,
    down: bool,
    anchor_frac,
    stop_check: Optional[Callable[[], bool]] = None,
) -> bool:
    """三月七 `_scroll_to_bottom_for_retry` 同款：一次性逐格滚到列表底（或回顶）。

    落点用它的 `RETRY_SCROLL_CENTER_CROP`（列表正中央），120 个单格
    `pyautogui.scroll(±1, _pause=False)` 连续发出，中间只留 10ms 让游戏
    逐帧处理。不要把它拆成「每屏滚一点 + 每屏 OCR」—— 商品就在最底下，
    一屏一屏找永远碰不到，还会在每屏 8 秒的 OCR 里让惯性回弹。
    """
    point = _scroll_anchor_point(hwnd, anchor_frac)
    if not point:
        return False
    try:
        from .foreground_flow_runner import _focus_window

        _focus_window(hwnd)
        pyautogui.moveTo(point[0], point[1])
        _sleep(SCROLL_BOTTOM_SETTLE_SEC, stop_check)
        step = -1 if down else 1
        for _ in range(SCROLL_TO_BOTTOM_TICKS):
            if stop_check is not None and stop_check():
                return False
            pyautogui.scroll(step, _pause=False)
            _sleep(SCROLL_BOTTOM_TICK_SEC, stop_check)
    except Exception as exc:  # noqa: BLE001 - 滚不动就如实返回 False
        logger.debug('[每月兑换] 一次滚到列表边缘失败: %s', exc)
        return False
    _sleep(SCROLL_SETTLE_SEC, stop_check)
    return True


def _list_thumb(hwnd: int, anchor_frac):
    """取商品区灰度缩略图（32x18 像素列表）；取不到返回 None。

    不再用 MD5：卡片角标闪烁/光效会导致每帧哈希都不同，`sig == before` 永远
    不成立，熔断形同虚设。像素列表可以算平均差，对小幅动画不敏感。
    """
    try:
        from .foreground_flow_runner import _window_rect

        rect = _window_rect(hwnd)
        if not rect:
            return None
        left, top, width, height = rect
        fx, fy = float(anchor_frac[0]), float(anchor_frac[1])
        box = (
            int(left + width * max(0.0, fx - 0.25)),
            int(top + height * max(0.0, fy - 0.25)),
            max(1, int(width * 0.5)),
            max(1, int(height * 0.5)),
        )
        img = pyautogui.screenshot(region=box).convert("L").resize((32, 18))
        return list(img.getdata())
    except Exception as exc:  # noqa: BLE001 - 取不到缩略图按"未知"处理
        LOGGER.debug("[每月兑换] 取列表缩略图失败: %s", exc)
        return None


def _thumb_diff(before, after) -> float:
    """两张缩略图的平均像素差（0~255）；任一为空返回一个大值。"""
    if not before or not after or len(before) != len(after):
        return 999.0
    return sum(abs(int(a) - int(b)) for a, b in zip(before, after, strict=False)) / len(before)


def _scroll_find_item(
    logger: logging.Logger,
    hwnd: int,
    item: Dict,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
    label: str,
    diag: Optional[Dict[str, int]] = None,
) -> Optional[Tuple[int, int]]:
    """当前视图没有该商品时，往下翻着找（长列表页必备）。

    2026-11-02 实锤：崩铁余烬兑换页同屏只有 2~3 行商品，证据图里能看到的只有
    「命运的足迹 / 冒险记录 / 煤油以太 / 遗失碎金 / 信用点 / 无生残刃…」，
    清单里的**星轨专票、星轨通票在折叠区下方**，一次整窗 OCR 根本看不到 →
    被"看不到=已买过"吞掉，静默漏买。

    2026-11-03 二次实锤（复盘复核）：这个修复**实测无效**——
      - 原先用 32x18 缩略图 MD5 判断"滚没滚"，卡片角标闪烁让签名每帧都变，
        「列表没变化」的熔断一次都没触发；
      - 滚轮对崩铁商城网格到底有没有效，从未被验证，校验失效后这个未知被完全掩盖；
      - 每屏 OCR 还等满 25s，8 屏 × 3 件 ≈ 12 分钟纯空转。
    现在：像素平均差判滚动 + 连续两次判定不动就熔断 + 每屏 OCR 缩短到 6s，
    并且翻页失败要落 flow_failures 证据（截图 + 当帧文字），不再静默"按已购买处理"。

    2026-11-04 三次实锤：像素差同样会被背景动画骗——余烬兑换每屏差 30~40，
    可商品卡一行没换，`effective` 被算成 8、`scroll_verified_dead=0`，上层又
    把「看不到」当「已买过」（07:51:45 日志：三项 0/5 按已购买处理）。
    现在每屏取一次 OCR 文字集合签名（带 12% 抖动容忍）：签名不变就是没滚；
    滚轮连续两次没滚就改用拖动右缘滚动条，两种都无效才让 diag 标 dead。
    20:17 实跑又补一层：滚动本身改成逐格单事件（见 SCROLL_STEP），否则
    签名判得再准也只是在原地判"没滚"。

    diag（2026-11-04）：调用方传入共享 dict，用于把"滚动到底有没有生效"暴露给
    `_buy_items` 的判定——`effective_pages` 是画面真的变过的页数；翻遍了仍没找到
    且 `scroll_verified_dead` 为 1（一屏都没滚成功）时，调用方**不得**把"看不到"
    当"已买过"（滚轮无效时折叠区下的商品永远看不到，那是漏买不是买完）。
    """
    from .zzz_monthly_shop import _locate_item

    anchor = SCROLL_ANCHOR_DEFAULT
    item_name = str(item.get("name") or "商品")
    last_diff = 999.0
    scrolled = 0
    effective = 0
    mode = "wheel"
    diag = diag if diag is not None else {}
    try:
        prev = _list_thumb(hwnd, anchor)
        prev_sig = _list_text_signature(logger, hwnd)
        # 只有真拿到 OCR 文字签名才启用「改拖滚动条」这条新路径；无 OCR 的
        # 测试/降级环境保持旧的像素差熔断行为，不会去动用户的鼠标。
        sig_enabled = prev_sig is not None
        static_streak = 0
        if sig_enabled:
            # 2026-11-04：三月七 `ember_exchange.py` 的做法是「顶部整屏扫一遍 →
            # 一次性滚 120 格到底 → 底部补扫」，没有命中才继续别的尝试。
            # 实锤清单商品就在最底下；我们先补这一刀，8 屏逐格滚动留作兜底。
            logger.info('[%s] 先按三月七口径一次滚到列表底部补扫', label)
            if _scroll_list_to_edge(
                logger, hwnd, True, SCROLL_TO_BOTTOM_ANCHOR, stop_check
            ):
                bottom_center = _locate_item(
                    logger, hwnd, item, scales, confidences, stop_check, label,
                    ocr_timeout=SCROLL_LOCATE_OCR_TIMEOUT,
                )
                if bottom_center:
                    logger.info('[%s] 列表底部补扫命中商品 @ %s', label, bottom_center)
                    diag["effective_pages"] = max(1, effective)
                    return bottom_center
                # 底部也没有 → 滚回顶部，继续原来的逐屏查找
                _scroll_list_to_edge(
                    logger, hwnd, False, SCROLL_TO_BOTTOM_ANCHOR, stop_check
                )
        for page in range(1, SCROLL_MAX_PAGES + 1):
            if stop_check is not None and stop_check():
                return None
            if mode == "drag":
                advanced = _drag_shop_scrollbar(logger, hwnd, True, stop_check)
            else:
                advanced = _scroll_shop_list(logger, hwnd, SCROLL_STEP, anchor, stop_check)
            if not advanced:
                logger.warning('[%s] 商品列表滚不动（%s 未执行），停止翻页', label, mode)
                break
            cur = _list_thumb(hwnd, anchor)
            last_diff = _thumb_diff(prev, cur)
            cur_sig = _list_text_signature(logger, hwnd)
            if sig_enabled and cur_sig is not None:
                changed = _signatures_differ(prev_sig, cur_sig)
            else:
                # 降级：拿不到文字签名时仍按旧的像素差判断
                changed = cur is not None and last_diff >= SCROLL_DIFF_THRESHOLD
            logger.info(
                '[%s] 翻页第 %s 屏（%s）：像素差 %.1f，列表文字%s', label, page, mode, last_diff, '变化' if changed else '未变'
            )
            if not changed:
                static_streak += 1
                logger.warning(
                    '[%s] 第 %s 次 %s 后列表内容没变（像素差 %.1f）', label, page, mode, last_diff
                )
                if sig_enabled and mode == "wheel" and static_streak >= SCROLL_STATIC_STREAK:
                    # 像素差大但文字一行没换 = 背景动画，滚轮其实没滚列表。
                    # 截图右缘有滚动条 → 直接拖滑块再试，别再空烧 8 屏 OCR。
                    logger.warning('[%s] 滚轮对该网格无效，改用拖动右侧滚动条', label)
                    mode = "drag"
                    static_streak = 0
                elif static_streak >= SCROLL_STATIC_STREAK:
                    logger.warning(
                        '[%s] 连续 %s 次翻不动，停止翻页（不再空等 OCR）', label, static_streak
                    )
                    break
            else:
                static_streak = 0
                effective += 1
            prev = cur if cur is not None else prev
            prev_sig = cur_sig if cur_sig is not None else prev_sig
            scrolled = page
            center = _locate_item(
                logger, hwnd, item, scales, confidences, stop_check, label,
                ocr_timeout=SCROLL_LOCATE_OCR_TIMEOUT,
            )
            if center:
                logger.info('[%s] 翻到第 %s 屏后找到商品 @ %s', label, page, center)
                # 不滚回去：返回的坐标马上要用来点击，回滚会点错位置
                diag["effective_pages"] = effective
                return center
        # 没找到：滚回顶部，下一个商品从头找（滚轮无效时别白滚）
        if scrolled:
            for _ in range(SCROLL_MAX_PAGES):
                if not _scroll_shop_list(logger, hwnd, -SCROLL_STEP, anchor, stop_check):
                    break
            if mode == "drag":
                _drag_shop_scrollbar(logger, hwnd, False, stop_check)
        diag["effective_pages"] = effective
        diag["scroll_verified_dead"] = 1 if effective == 0 else 0
        _record_scroll_failure(logger, hwnd, label, item_name, scrolled, last_diff)
        return None
    except Exception as exc:  # noqa: BLE001 - 翻页兜底失败不能拖垮采购
        logger.warning('[%s] 翻页查找异常（已忽略）: %s', label, exc)
        return None


def _record_scroll_failure(
    logger: logging.Logger,
    hwnd: int,
    label: str,
    item_name: str,
    scrolled: int,
    last_diff: float,
) -> None:
    """翻页翻遍了仍没找到商品 → 落一条失败取证（截图 + 当帧 OCR）。

    2026-11-03 口径：这种"按已购买处理"的静默路径必须留证据，否则
    滚轮是否真的滚了、页面停在哪一屏，事后完全查不到。
    """
    try:
        from .flow_diagnostics import record_failure

        record_failure(
            logger,
            flow_key=label,
            step=f"{item_name}·翻页查找",
            error=(
                f"翻页 {scrolled} 屏仍未找到（末次像素差 {last_diff:.1f}；"
                f"以列表文字签名为准，像素差大也可能是背景动画，"
                f"滚轮无效时会改拖右侧滚动条）"
            ),
            hwnd=hwnd,
            save_image=True,
            extra={"kind": "monthly_shop_scroll", "scrolled_pages": scrolled},
        )
    except Exception as exc:  # noqa: BLE001 - 取证失败不能影响采购
        logger.debug('[%s] 翻页失败取证写入失败（已忽略）: %s', label, exc)


def _close_item_panel(
    logger: logging.Logger,
    hwnd: int,
    step: Optional[Dict],
    label: str,
    stop_check: Optional[Callable[[], bool]],
) -> None:
    """关掉商品详情面板（step.item_panel_markers 命中才按 ESC）。

    2026-12-06 蓝色星原实锤：点商品卡打开的详情面板**成交/失败都不自动关**，面板
    盖住整个商品网格后，下一件商品的模板/OCR 全落空（12-04/05/06 三天「析光忆痕
    商品未找到」都是这个次生伤害），买满模式下一轮也读不到卡片角标。

    只认面板标记文字：没看到标记就**绝不按 ESC**——蓝原在商店页按一次 ESC 就退回
    主菜单，会直接把后续采购带偏。标记消失即收手，按两次还在就记 WARNING 交给
    上层（不静默）。
    """
    step = step or {}
    markers = [
        str(m).strip() for m in (step.get("item_panel_markers") or []) if str(m).strip()
    ]
    if not markers:
        return
    if _content_markers_present(logger, hwnd, markers) is None:
        return
    for attempt in (1, 2):
        if stop_check is not None and stop_check():
            return
        _press_escape(hwnd)
        _sleep(1.0, stop_check)
        if _content_markers_present(logger, hwnd, markers) is None:
            logger.info('[%s] 已按 ESC 关闭商品详情面板（第 %s 次）', label, attempt)
            return
    logger.warning(
        '[%s] 商品详情面板按 2 次 ESC 仍未关闭，下一件商品可能被遮挡', label
    )


def _buy_items(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    items: List[Dict],
    confirm_template: str,
    label: str,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
    scroll_search: bool = True,
    step: Optional[Dict] = None,
) -> Tuple[bool, List[str]]:
    """按清单逐项兑换。返回 (是否全部成功, 每项摘要)。

    单项判定沿用后勤商店：NO_POPUP 视为已达上限/已购（正常业务状态，不计失败并
    中断该项剩余次数）；**定位不到的收口分两段（2026-11-08 起）**：买到一半后商品
    消失 = 买满隐藏，维持"已买过"口径；**一件都没买到就看不到 = 布局变化/加载
    异常，判失败**（11-07 异环事故：模板全程未命中被写成"质感骰子 5/5"假成功、
    三重钥匙 0 命中写成"3/20 按已购买处理"——盲点废除后没有命中就没有购买，
    诚实失败落证据，不写月度标记）；只有确认后弹窗不关才算真失败。

    scroll_search=True 时，当前视图定位不到会先往下翻页找（长列表页必备），
    翻遍列表仍没有才按"已买过"处理。**例外（2026-11-04）**：翻页跑完但一屏都没
    滚动成功（`scroll_verified_dead`，滚轮对该列表无效）时，"看不到"可能是折叠区
    下的商品根本没被扫到——这时判失败，不按已购买处理，下次批次会带着
    flow_failures 的证据重试。

    `step.buy_mode="max"`（2026-11-29 蓝色星原）：忽略 item.count，每件最多
    `max_buy_rounds` 轮「MAX → 兑换」；每轮买完重读卡片「本月限购」剩余数，
    >0 继续买、归零/读不到才收口。轮数用尽仍有剩余 → 判未买满（不写月度标记），
    避免货币不足时把「只买了 1 个」记成买满。

    `step.afford_gate`（2026-12-06 蓝色星原）：点商品前先看价格是不是红字，红字
    （且顶部货币确实不够）直接记「余额不足」并跳过 —— 不点开面板、不进兑换链路，
    失败摘要能一眼看出是没钱，不是界面卡死。

    `step.item_panel_markers`：每件商品开始前/每次 `_buy_once` 返回后检查详情
    面板标记，命中就按 ESC 关掉。蓝原面板成交/失败都不自动关，留着会盖住整片网格，
    下一件商品和买满模式的下一轮都会定位失败（2026-12-04/05/06 实锤）。
    """
    summaries: List[str] = []
    all_ok = True
    missing_count = 0
    scroll_diag: Dict[str, int] = {}

    def _scroll_finder(*args, **kwargs):
        # 包一层把共享 diag 塞进去；模块级名字在调用时解析，测试 patch
        # mx._scroll_find_item 依然生效。
        return _scroll_find_item(*args, diag=scroll_diag, **kwargs)

    scroll_finder = _scroll_finder if scroll_search else None

    step_cfg = step or {}
    max_mode = str(step_cfg.get("buy_mode") or "").strip().lower() == "max"
    try:
        max_rounds = max(1, int(step_cfg.get("max_buy_rounds", 3) or 3))
    except (TypeError, ValueError):
        max_rounds = 3
    if max_mode:
        logger.info(
            '[%s] 买满模式：每件最多 %s 轮「MAX → 兑换」，以卡片「本月限购」剩余数归零为准', label, max_rounds
        )

    for raw in items:
        if stop_check is not None and stop_check():
            return False, summaries + ["用户停止"]

        name = str(raw.get("name") or "未命名商品").strip() or "未命名商品"
        try:
            count = max(1, int(raw.get("count", 1) or 1))
        except (TypeError, ValueError):
            count = 1

        item = dict(raw)
        item["name"] = name
        # 未给模板也未给 ocr_text 时直接拿商品名做 OCR 定位：兑换页卡片上就是商品名
        # 文字（实测 conf 0.66-0.79），先跑起来，有稳定模板再补 template。
        if not str(item.get("template") or "").strip() and not str(item.get("ocr_text") or "").strip():
            item["ocr_text"] = name

        bought = 0
        reason = ""
        remain = None
        sold_out_done = False
        # _buy_once 把「为什么没买成」写进来（如"星轨余额不足（30 < 90）"），
        # 让失败摘要说人话，不把稳定业务状态报成界面异常（2026-12-06 蓝原）。
        detail: Dict[str, str] = {}
        rounds = max_rounds if max_mode else count
        # 上一件留下的详情面板先清掉，否则本件从一开始就看不见（2026-12-06 蓝原）
        _close_item_panel(logger, hwnd, step, label, stop_check)
        for _ in range(rounds):
            # step 只在调用方传了配置时才透传：旧回归套件直接打桩 `_buy_once`
            # 且签名不含新参数，无条件传 keyword 会把它们全部打挂。
            buy_kwargs = {"label": label, "scroll_finder": scroll_finder}
            if step is not None:
                buy_kwargs["step"] = step
                buy_kwargs["detail_out"] = detail
            result = _buy_once(
                logger, hwnd, item, confirm_template,
                scales, confidences, stop_check, **buy_kwargs,
            )
            # 面板收尾放在结果分派之前：买满模式下一轮要重新定位卡片，失败退出时也
            # 不能让面板留在屏幕上挡死下一件商品。
            if result != STOPPED:
                _close_item_panel(logger, hwnd, step, label, stop_check)
            if result == BOUGHT:
                # 2027-01-01：step.quantity_control 一次买 N 个时，_buy_once 在
                # detail_out 里回报本次实际买到的个数；旧口径缺省 1，行为不变。
                try:
                    units = max(1, int(detail.get("bought_units") or 1))
                except (TypeError, ValueError):
                    units = 1
                bought += units
                if max_mode:
                    # 买满模式：重新定位卡片并读「本月限购」剩余数，>0 继续买。
                    # 读不到（卡片消失/角标隐藏/OCR 失败）按买满收口，避免无限重买。
                    own_text = str(item.get("ocr_text") or name).strip()
                    again = _locate_item(
                        logger, hwnd, item, scales, confidences, stop_check, label,
                    )
                    remain = None
                    if again is not None:
                        remain = _read_item_remaining(
                            logger, hwnd, again, item_text=own_text,
                        )
                    if remain is None or remain <= 0:
                        break
                    logger.info('[%s] %s 还剩 %s 个，继续兑换', label, name, remain)
                    continue
                if bought >= count:
                    break
                if detail.get("limit_reached"):
                    # 弹窗「月剩余」本来就少于 count：这次已把剩余买光，不再空转下一轮
                    reason = "月度券已售罄，按本月已完成处理"
                    break
                continue
            if result == STOPPED:
                return False, summaries + [f"{name}: 用户停止"]
            if result == NO_POPUP:
                # 已在 `_buy_once` 里重试过一次（浮层遮挡会重试成功），重试仍无弹窗
                # 按「已达上线」处理（2026-11-01 口径：到上限后商品不再可兑）
                reason = "已达上限或无弹窗"
                break
            if result == NOT_FULL:
                # 2026-11-03 口径：页面还显示剩余数量就不能算完成（原神 4/5 事故）
                reason = "页面仍有剩余，未买满"
                break
            if result == ITEM_MISSING:
                if scroll_finder is not None and scroll_diag.get("scroll_verified_dead"):
                    # 2026-11-04：翻页开着却一屏都没滚成功——"看不到"不能当"已买过"，
                    # 否则滚轮失效时折叠区下的商品永远漏买（11-03 中午崩铁 0/5 实锤）。
                    # 判失败 → 本步不成功 → 不写月度标记，下批带着翻页取证重试。
                    reason = "商品未找到且页面无法滚动（滚轮疑似无效），不能按已购买处理"
                    break
                if bought == 0:
                    # 2026-11-07 异环事故收口：盲点购买废除后，模板/OCR 全程未命中
                    # 且一件都没买到 = 布局变化/加载异常，"看不到"不能再当"已买过"
                    # （11-07 实锤：三重钥匙 0 次命中被写成"3/20 按已购买处理"）。
                    reason = "商品未在页面找到（模板/OCR 均未命中），不能按已购买处理"
                    break
                missing_count += 1
                reason = "页面上没看到该商品，按已购买处理"
                break
            if result == CONFIRM_GONE_FAIL:
                reason = "确认后弹窗未关"
                break
            if result == INSUFFICIENT_CURRENCY:
                # 2026-12-06 蓝原：价格红字 = 买不起。这不是界面异常，也不是"已买过"，
                # 摘要原样带出余额/价格，用户看一眼就知道要去补哪种货币。
                reason = detail.get("reason") or "货币余额不足，未购买"
                break
            if result == REWARD_POPUP_STUCK:
                reason = "「获得物品」浮层未关闭，无法继续采购"
                break
            if result == PURCHASE_UNVERIFIED:
                reason = "点完确认但限购/库存数字未变，疑似假成功"
                break
            if result == QUANTITY_MISMATCH:
                reason = detail.get("reason") or "兑换数量未设到目标值，未点确认"
                break
            if result == SOLD_OUT:
                # 2026-12-13 蓝原实锤：卡片自己挂着「已售罄」= 本月份额买完（含手动买完），
                # 是正证据，直接收口；它在 `_buy_once` 里已排在「买不起」之前判定，
                # 否则售罄卡的红字价格会把它误报成余额不足。
                sold_out_done = True
                break
            if result == NON_MONTHLY_CARD:
                # 2026-12-03：定位到的卡带「不限购」= 常驻券，不是本月折扣券
                # （绝区零邦布币页改版后主货架多出原价常驻券，月度券挪到底部
                # 「珍藏兑换」条、买完显示「已售罄」）。只有拿到「月度券已售罄」
                # 的正证据才判本月已完成（口径：手动买完要判完成）；没有售罄
                # 证据说明月度券还没上/还在卖，诚实失败落证据，绝不因为
                # 「只看到常驻券」就写月度标记——否则下月刷新会永远不买。
                if _monthly_share_sold_out(logger, hwnd):
                    sold_out_done = True
                else:
                    reason = (
                        "只找到「不限购」常驻券，未确认月度券已售罄，不能按已购买处理"
                    )
                break

        if max_mode:
            if sold_out_done:
                # 2026-12-03：只剩「不限购」常驻券且月度券已售罄 = 本月份额买完
                logger.info('[%s] %s: 月度券已售罄，本月已完成（不买常驻券）', label, name)
                summaries.append(f"{name}: 月度券已售罄，本月已完成")
            elif bought and remain is not None and remain <= 0:
                logger.info('[%s] %s 已买满（%s 轮）', label, name, bought)
                summaries.append(f"{name}: 买满（{bought} 轮）")
            elif bought and remain is None:
                # 「本月限购」角标读不到（卡片消失/OCR 失败）：按 MAX 兑换成功收口，
                # 但不写「买满」，避免把读不到证据的情况说成已清空。
                logger.info('[%s] %s 已兑换（%s 轮，剩余数未读到）', label, name, bought)
                summaries.append(f"{name}: 已兑换（{bought} 轮，剩余数未读到）")
            elif not bought and reason in ALREADY_BOUGHT_REASONS:
                logger.info('[%s] %s: 已无剩余（%s）', label, name, reason)
                summaries.append(f"{name}: 已无剩余（{reason}）")
            else:
                if bought and remain:
                    reason = f"页面仍显示剩余 {remain}，未买满"
                logger.warning('[%s] %s: 未买满（%s）', label, name, reason or '未知')
                summaries.append(f"{name}: 未买满（{reason or '未知'}）")
                all_ok = False
        elif sold_out_done:
            # 2026-12-03（口径）：月度券已售罄 = 本月份额买完（含手动买完），
            # 判完成、写月度标记，不再因为「没买到」每月重跑。
            logger.info('[%s] %s: 月度券已售罄，本月已完成（不买常驻券）', label, name)
            summaries.append(f"{name}: 月度券已售罄，本月已完成")
        elif bought >= count:
            logger.info('[%s] %s 完成 %s/%s', label, name, bought, count)
            summaries.append(f"{name}: {bought}/{count}")
        else:
            log_fn = logger.info if reason in ALREADY_BOUGHT_REASONS else logger.warning
            log_fn(f"[{label}] {name}: {bought}/{count}（{reason or '未知'}）")
            summaries.append(f"{name}: {bought}/{count}（{reason or '未知'}）")
            if reason not in ALREADY_BOUGHT_REASONS:
                all_ok = False

    if items and missing_count == len(items):
        # 整张清单一件都没看到：按口径算"本月已买完"，但要留一条可排查的日志
        logger.warning(
            '[%s] 清单 %s 项全部未在页面上出现，按本月已购买处理（如确认没买过，请检查商品模板 / OCR 文字）', label, len(items)
        )

    return all_ok, summaries


def _leave_to_main_world(
    logger: logging.Logger,
    hwnd: int,
    step: Dict,
    label: str,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]],
) -> bool:
    """买完逐层 ESC 回主世界，以主世界特征模板（exit_marker_template）为到达标志。

    先检查再按键：已经在主世界时不再按 ESC（否则会重新打开菜单，把下一步定位带偏）。
    """
    marker = _abs_template(str(step.get("exit_marker_template") or ""))
    if not marker or not os.path.isfile(marker):
        # 没配到达标志时按两次 ESC 兜底（商店 → 菜单 → 主世界）
        logger.warning('[%s] 未配置 exit_marker_template，按 ESC 两次兜底返回主界面', label)
        for _ in range(2):
            if stop_check is not None and stop_check():
                return False
            _press_escape(hwnd)
            _sleep(1.5, stop_check)
        return True

    for _ in range(EXIT_MAX_ESC):
        if stop_check is not None and stop_check():
            return False
        if _locate(hwnd, marker, scales, confidences, EXIT_CHECK_SEC, stop_check):
            return True
        _press_escape(hwnd)
        _sleep(1.5, stop_check)

    if stop_check is not None and stop_check():
        return False
    if _locate(hwnd, marker, scales, confidences, EXIT_CHECK_SEC, stop_check):
        return True
    logger.warning('[%s] ESC 后仍未确认回到主界面（下一步会再校验主世界特征）', label)
    return False


def buy_monthly_exchange(
    logger: logging.Logger,
    hwnd: int,
    step: Dict,
    *,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """执行「商店 → 兑换商店 → 目标页签」每月兑换（绝区零 / 崩铁共用）。

    step 字段：
    - items: [{"name", "template"?, "ocr_text"?, "count"?}]，为空则整段跳过
    - log_label: 日志前缀（如「信源兑换」「余烬兑换」）
    - shop_entry_template / shop_entry_text: 主菜单商店入口（模板优先，OCR 兜底）
    - nav_text / nav_region_frac: 左侧导航文字；region 为 [fx1, fy1, fx2, fy2] 窗口相对区域
    - shop_tab_text / shop_tab_region_frac / shop_tab_point_frac: 商店**顶层**页签
      （崩铁「常驻商店」：左侧兑换导航与顶部子页签只挂在这一层，4.8 起「商店」默认
      停在推荐商店时装页）。配了才启用；点完必须等 nav_text 出现才算切过去
    - nav_drag: 底部横向分类条拖动（蓝色星原）：{from_frac, to_frac, times, settle_sec}
    - tab_text / tab_template: 顶部页签（模板必须是未选中态，用于验证切换成功）
    - tab_between_texts: 目标页签左右邻居文字，OCR 认错目标文字时按两者中点定位
    - tab_selected_brightness: 选中态亮度阈值（默认 110，实测绝区零 145/78、崩铁 188/53、原神 186/114）
    - forbidden_texts: 错页签拦截词（如原神星辉兑换的宗室武器），命中即失败、不购买
    - confirm_template: 兑换确认弹窗的「确认」按钮模板
    - confirm_texts: 确认按钮词表覆盖（蓝色星原弹窗按钮是「兑换」）
    - quantity_max_template / quantity_max_region_frac / quantity_max_point_frac:
      弹窗数量 MAX 控件（买满用）。MIN/MAX 同形，模板必须限定搜索区域，比例坐标作兜底
    - confirm_verify_numbers: 成交判据改用「本月限购」数字变化 +「获得物品」浮层
      （蓝原「兑换」常驻详情面板，成交也不会让按钮消失，旧判据恒失败）
    - afford_gate: {currency_label, currency_slot, ...} 点商品前读价格红字判「买不起」
    - item_panel_markers: 商品详情面板的 OCR 标记词（如「拥有数量」）；命中即按 ESC
      关面板，避免面板盖住网格让下一件商品定位/读角标全落空
    - buy_mode: "max" 时每件商品点 MAX 后兑换，直到「本月限购」剩余数归零
    - max_buy_rounds: 买满模式单件最多几轮（默认 3；MAX 失效时按默认数量逐轮补买）
    - exit_marker_template: 买完后用于确认已回主世界的模板（主世界特征）
    - item_scroll_search: 当前视图找不到商品时是否往下翻页找（默认开；关掉就是
      旧行为——一次整窗 OCR，看不到即按已买过）

    返回 (是否成功, 摘要)。空清单也算成功（本月无采购需求），摘要写明「待定」。
    """
    label = str(step.get("log_label") or "每月兑换").strip() or "每月兑换"

    items = [it for it in (step.get("items") or []) if isinstance(it, dict)]
    if not items:
        logger.info('[%s] 兑换清单待定（items 为空），本月跳过兑换（不打开商店）', label)
        return True, "兑换清单待定（未配置商品），跳过本月兑换"

    if stop_check is not None and stop_check():
        return False, "用户停止"

    confirm_template = _abs_template(str(step.get("confirm_template") or ""))
    if not confirm_template or not os.path.isfile(confirm_template):
        return False, "确认按钮模板缺失，无法兑换"

    page_ok, page_msg = _open_exchange_page(
        logger, hwnd, step, label, scales, confidences, stop_check,
    )
    if not page_ok:
        return False, page_msg

    content_markers = [
        str(t).strip() for t in (step.get("tab_content_markers") or []) if str(t).strip()
    ]
    if content_markers:
        hit = _content_markers_present(logger, hwnd, content_markers)
        if not hit:
            return False, (
                f"未确认在目标页签（未看到 {'/'.join(content_markers)} 等专属商品），未购买"
            )
        logger.info('[%s] 购买前内容复核通过（看到「%s」）', label, hit)

    guard_ok, guard_msg = _check_forbidden_texts(logger, hwnd, step, label)
    if not guard_ok:
        return False, guard_msg

    # 采购前留一张货架截图：本次判定"看不到商品算已买过"，复核时要能看出
    # 当时页面上到底有没有这些东西（模板/OCR 失灵 vs 真买完）。
    capture_shop_evidence(logger, hwnd, flow_label=label, stage="采购前")

    buy_ok, summaries = _buy_items(
        logger, hwnd, items, confirm_template, label, scales, confidences, stop_check,
        scroll_search=bool(step.get("item_scroll_search", True)),
        step=step,
    )
    if not buy_ok and any("用户停止" in s for s in summaries):
        return False, "用户停止 | " + "，".join(summaries)

    # 买完仍停在兑换页，趁现在留"采购后"证据（离开后只剩主世界，没有复核价值）
    detail = "，".join(summaries) if summaries else "无商品"
    capture_shop_evidence(
        logger, hwnd, flow_label=label, stage="采购后",
        summary=detail + ("" if buy_ok else "（有未买够项，见日志）"),
        annotate=True,
    )

    exit_ok = _leave_to_main_world(logger, hwnd, step, label, scales, confidences, stop_check)
    if stop_check is not None and stop_check():
        return False, "用户停止 | " + "，".join(summaries)
    if not exit_ok:
        detail += "（未确认返回主界面）"
    return buy_ok, detail
