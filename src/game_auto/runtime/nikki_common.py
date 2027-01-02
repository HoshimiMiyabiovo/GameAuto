"""无限暖暖 · 奇想日历/晶石兑换/共鸣商店 共享底座（2026-12-22 从 nikki_calendar.py 拆出）。

三个业务段（领奖 / 晶石兑换 / 共鸣商店）共用这一套，改一处不要抄第二份：

- OCR 与文字匹配：`_ocr_full` / `_pick` / `_pick_confirm` / `_markers_present` /
  `_in_abs` / `_abs_region` / `_norm`
- 点击与按键：`_click_ratio` / `_click_with_alt` / `_press_key` / `_press_esc` /
  `_focus_and_press` / `_ensure_game_foreground`（含前台窗口取证）
- 等待与收尾：`_wait_for` / `_dismiss_continue_screens` / `_record_failure`
- 清单与月度门控：`_load_nikki_shop_plan` / `load_crystal_exchange_plan` /
  `load_resonance_shop_plan` / `_monthly_done` / `_mark_monthly_done`
- **购买引擎**：`_find_item_name` → `_read_limit_near` → `_wait_confirm` → `_buy_one` →
  `_buy_plan_items`。晶石兑换与共鸣商店共用这一份；到账只认「本月限购」N 递减或
  购买后出现奖励页，二者都没有就 unconfirmed，不报假成功。
- 回主界面与交接：`_return_to_main` / `_ensure_main_or_close` /
  `_close_game_for_whimbox_restart`

对外唯一的 action 入口仍是 `runtime/nikki_calendar.run_nikki_calendar_flow`
（action=nikki_calendar，绑定见 foreground_flow_runner）。本模块不注册 action。
拆分说明见 docs/conventions/04-game-flows/nikki.md。
"""

from __future__ import annotations

import difflib
import logging
import re
import time
from typing import Callable, Dict, List, Optional, Tuple

from ..settings.paths import WORKFLOW_DB_PATH
from .window_ops import (
    click_screen_center as _click,
    focus_window as _focus,
    ocr_window_safe,
    window_rect as _window_rect,
)


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


# ── 页面文字特征（跨段共用）
CALENDAR_TITLE = "奇想日历"

CONTINUE_TEXTS = ("空白区域继续", "空白区域", "点击屏幕继续")
REWARD_TITLE_TEXTS = ("恭喜获得",)
CONTINUE_WAIT_TIMEOUT = 3.0
CONTINUE_POLL_INTERVAL = 0.5

CONFIRM_TEXTS = ("确认兑换", "确认", "确定", "购买")
CANCEL_TEXTS = ("取消",)

# ── 顶栏图标点击：已停用，勿再接回主世界入口（2026-11-05 23:28 定案）────
# 主世界鼠标被 UE5 锁在屏幕中心、按 Alt 才有光标；而顶栏每个图标都有官方
# 快捷键（商城 H / 奇想日历 L，见 nikki_topbar_ref_20261105.png）。
# `_open_calendar` / `_open_shop` 现在只按 L / H 三次，焦点由
# `_ensure_game_foreground` 保证。下面这些常量与 `_top_bar_icon_point`、
# `_calendar_icon_point` / `_shop_icon_point` / `_click_with_alt` 仅留给
# **纯 UI 页面内**的点击（那种页面鼠标自动可用），主世界入口不再调用。
CALENDAR_ICON_POINT = (0.802, 0.061)
CALENDAR_LABEL_OFFSET_RATIO = 0.035
CALENDAR_ICON_ATTEMPT = 2
SHOP_ICON_POINT = (0.637, 0.061)  # 1222/1920, 66/1080
SHOP_ICON_ATTEMPT = 2

# 主世界顶部菜单文字（OCR 兜底判主界面，日历页没有这些）
MAIN_OCR_MARKERS = ("商城", "换装", "任务", "设计图", "无限之心")

# ── 区域与后续交互点（窗口比例）
DIALOG_REGION = (0.20, 0.15, 0.80, 0.88)
EXCHANGE_GRID_REGION = (0.15, 0.10, 0.90, 0.78)
BLANK_CONTINUE_POINT = (0.50, 0.82)

# 商品名 → 本月限购的相对位置（实测：名中心上方 0.18 窗高、右移 0.026 窗宽）
LIMIT_DX = 0.026
LIMIT_BAND_DX = 0.10
LIMIT_DY_MIN = -0.26
LIMIT_DY_MAX = -0.10

# 售罄角标/提示严格限定在单张商品卡宽高内（横向列间距 ~0.144，纵向行距 ~0.289）
SOLD_OUT_MARKERS = ("已售罄", "售罄", "已兑完", "已买完", "已达上限")
SOLD_OUT_BAND_DX = 0.075
SOLD_OUT_DY_MAX = 0.08

# 商品名匹配阈值
NAME_MIN_CONF = 0.45
FUZZY_MIN_RATIO = 0.85
FUZZY_MARGIN = 0.05

# 「本月限购 N/M」：N 是剩余次数，M 是上限
_LIMIT_RE = re.compile(r"本月限购\s*(\d+)\s*/\s*(\d+)")

MONTHLY_META_KEY = "monthly_sequence:nikki_crystal_exchange"
RESONANCE_META_KEY = "monthly_sequence:nikki_resonance_shop"
# 奇迹之冠搭配赛领奖：每月刷新一次，确认领过（或确认无奖励可领）后当月不再进日历检查
CROWN_META_KEY = "monthly_sequence:nikki_crown_claim"


def _stop(stop_check: Optional[Callable[[], bool]]) -> bool:
    return bool(stop_check and stop_check())


def _norm(text: str) -> str:
    from .ocr_click_tester import _normalize_text

    return _normalize_text(str(text or ""))


def _ocr_full(logger: logging.Logger, hwnd: int, region=None) -> List[Dict]:
    """OCR 失败按空帧处理（等待逻辑会重试）；日志标签保留「奇想日历」。"""
    return ocr_window_safe(logger, hwnd, region=region, tag="无限暖暖·奇想日历")


def _click_with_alt(point) -> None:
    """主世界顶栏点击：先按住 Alt 呼出被 UE5 锁定的鼠标，点完松开。

    2026-11-05 实机反馈：暖暖正常游玩时鼠标被锁在屏幕正中，**按 Alt 才有
    可自由移动的光标**。项目里 `_click_screen` 是 `pyautogui.moveTo(x,y)` +
    按住点击，光标被游戏拉回中心时点击就落在世界里，顶栏图标收不到
    （11-05 08:32 点「奇想日历」图标、11-04 点「商城」都没反应）。
    顶栏放大图 `data/artifacts/nikki_topbar_ref_20261105.png` 证实每个图标
    都有官方快捷键（商城 H / 奇想日历 L / 共鸣 O / 任务 U / 换装 C…），
    **键盘仍是主路径**；这里只给鼠标兜底加一道保险。

    「按一下 Alt 切换显示」和「必须按住 Alt 才显示」两种机制都覆盖：
    按下 → 等一帧 → 点击 → 松开，点击全程 Alt 处于按下状态。
    finally 保证异常时也松开，不把修饰键留在系统里。
    """
    import win32api
    import win32con

    scan = win32api.MapVirtualKey(win32con.VK_MENU, 0)
    win32api.keybd_event(win32con.VK_MENU, scan, 0, 0)
    try:
        time.sleep(0.15)
        _click(point)
        time.sleep(0.10)
    finally:
        win32api.keybd_event(win32con.VK_MENU, scan, win32con.KEYEVENTF_KEYUP, 0)


def _click_ratio(logger: logging.Logger, hwnd: int, frac: Tuple[float, float], label: str,
                 unlock_mouse: bool = False) -> bool:
    rect = _window_rect(hwnd)
    if not rect:
        logger.warning("[无限暖暖·奇想日历] 窗口区域不可用，无法点击%s", label)
        return False
    left, top, width, height = rect
    point = (left + int(width * frac[0]), top + int(height * frac[1]))
    if unlock_mouse:
        _click_with_alt(point)
    else:
        _click(point)
    logger.info("[无限暖暖·奇想日历] 点击%s @ %s%s", label, point,
                "（Alt 呼出鼠标）" if unlock_mouse else "")
    return True


def _press_key(key: str) -> None:
    """游戏内按键（L 奇想日历 / H 商城）：统一发带扫描码、按住 0.15s 的真实按键。

    2026-11-05 更正归因：扫描码是**加固**，不是「日历打不开」的根因。
    11-01 12:26:10 用 `pyautogui.press('l')` 第 2 下就打开了日历（OCR 区域数
    18→33，随后进到奇迹之冠 hub），证明瞬时按键对暖暖并非一概无效；暖暖是
    **UE5**，与今天绝区零（Unity）按键被吞是两件事，别再合并解释。
    11-05 真正的退化在 `_open_calendar` 的尝试顺序与图标坐标（见该函数注释）。
    """
    from .foreground_flow_runner import press_key_scancode

    press_key_scancode(key)


def _foreground_snapshot() -> Dict:
    """当前**前台窗口**的硬证据：hwnd / pid / exe / title。

    `record_failure` 的 `window_title` 记的是**目标**窗口，不是前台窗口；
    截图又是按目标 hwnd 矩形裁剪的全屏画面。所以历史失败记录能证明
    「游戏画面没变」，却回答不了「按键发给了谁」（23:50 复盘追问）。
    这里专门把前台窗口本身查出来，随日志/快照一起留证。
    """
    import win32gui
    import win32process

    try:
        fg = win32gui.GetForegroundWindow()
        _, pid = win32process.GetWindowThreadProcessId(fg) if fg else (0, 0)
        exe = ""
        if pid:
            try:
                import psutil

                exe = psutil.Process(pid).name()
            except Exception:  # noqa: BLE001 - 取不到进程名不影响其它字段
                pass
        return {
            "hwnd": int(fg or 0),
            "pid": int(pid or 0),
            "exe": exe,
            "title": win32gui.GetWindowText(fg) if fg else "",
        }
    except Exception as exc:  # noqa: BLE001 - 取证自身不能拖垮按键链路
        return {"error": str(exc)}


def _record_key_no_response(logger: logging.Logger, key: str, hwnd: int) -> None:
    """三次按键都没打开目标页面：落**全屏**快照 + 前台窗口硬证据。

    故意 `hwnd=None`：`capture_failure_image` 传了 hwnd 会按窗口矩形裁剪，
    只能看到游戏；不传才是整屏，能看出有没有别的窗口盖着 / 谁在前台。
    只在三次全失败这条罕见路径抓一次，避免把用户桌面常态化存盘。
    """
    snap = _foreground_snapshot()
    logger.error("[无限暖暖] 按 %s 三次无反应｜前台窗口=%s｜目标 hwnd=%s",
                 str(key).upper(), snap, hwnd)
    try:
        from .flow_diagnostics import capture_failure_image

        raw, annotated = capture_failure_image(
            logger, hwnd=None,
            tag=f"NikkiLauncher_按{key.upper()}三次无反应_前台取证",
        )
        logger.info("[无限暖暖] 全屏取证快照: %s", raw or annotated or "无")
    except Exception as exc:  # noqa: BLE001 - 取证失败不影响流程
        logger.debug("[无限暖暖] 全屏取证失败: %s", exc)


def _ensure_game_foreground(logger: logging.Logger, hwnd: int) -> bool:
    """按键前把游戏窗口拉到前台；按 **PID** 比较，兼容 UE5 多窗口。

    2026-11-05 23:50 更正：`keybd_event` 只发给前台窗口是事实，但
    **11-04 按 H 那一刻前台是谁，现有日志/快照都没有记录**：
    - 08:49 两次 `SetForegroundWindow 失败` 发生在**启动器阶段**（游戏窗口
      08:50:09 才就绪），不能拿来说 08:52 的 H；
    - 08:50:40「窗口已最小化、还原失败」之后 08:51:44 起 OCR 正常、08:52:16
      报「已进入主界面」，按 H 时窗口是可用的；
    - 失败快照是按目标 hwnd 裁剪的全屏图，画面是干净的游戏主世界、没有被
      别的窗口遮挡 —— 反而**不支持**「窗口被盖住」。
    所以「H 发丢了」只是候选解释之一（另有按键形式、游戏状态、页面判定
    假阴性），不是定论。这个函数是**加固 + 取证**：每轮记录真实前台窗口，
    三次失败另有全屏快照（见 `_record_key_no_response`）。

    不用 `_focus_window`：它会发一次 Alt 短按绕过 Windows 前台锁，而 Alt 正是
    暖暖「呼出鼠标」的切换键，会顺手把游戏状态切走（23:11 实机反馈）。
    这里改用 `AttachThreadInput` 正经抢前台，finally 保证一定 detach。
    """
    import win32api
    import win32con
    import win32gui
    import win32process

    try:
        _, target_pid = win32process.GetWindowThreadProcessId(hwnd)
        snap = _foreground_snapshot()
        logger.info("[无限暖暖] 按键前前台窗口: %s（目标 hwnd=%s pid=%s）",
                    snap, hwnd, target_pid)
        fg = win32gui.GetForegroundWindow()
        _, fg_pid = win32process.GetWindowThreadProcessId(fg) if fg else (0, 0)
        if fg_pid == target_pid:
            return True
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        tid_fg = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
        tid_me = win32api.GetCurrentThreadId()
        attached = False
        try:
            if tid_fg and tid_fg != tid_me:
                win32process.AttachThreadInput(tid_me, tid_fg, True)
                attached = True
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        finally:
            if attached:
                win32process.AttachThreadInput(tid_me, tid_fg, False)
        time.sleep(0.35)
        fg2 = win32gui.GetForegroundWindow()
        _, fg2_pid = win32process.GetWindowThreadProcessId(fg2) if fg2 else (0, 0)
        ok = fg2_pid == target_pid
        if not ok:
            snap2 = _foreground_snapshot()
            logger.warning(
                "[无限暖暖] 前台不是游戏：目标 hwnd=%s pid=%s，前台窗口=%s",
                hwnd, target_pid, snap2,
            )
        return ok
    except Exception as exc:  # noqa: BLE001 - 聚焦失败仍按键，但必须留下证据
        logger.warning("[无限暖暖] 聚焦游戏窗口失败：%s", exc)
        return False


def _focus_and_press(hwnd: int, key: str) -> None:
    """L / H 按键：先确保游戏在前台，再发带扫描码的真实按键。

    11-02 曾把「按 L 三次打不开」归因为焦点没切过来（方向对，但实现只是
    `_focus()` 后 sleep 0.35 再查一次 hwnd 是否相等，抢不回来照样静默按键）。
    现在改成 PID 校验 + AttachThreadInput 抢前台，抢不回来明确告警。
    """
    from .foreground_flow_runner import _release_modifier_keys

    logger = logging.getLogger("GameAutomation")
    ok = _ensure_game_foreground(logger, hwnd)
    # 先抬起 Alt/Ctrl/Shift/Win：残留修饰键会让 L/H 被当成组合键吞掉
    _release_modifier_keys()
    _press_key(key)
    logger.info("[无限暖暖] 已按 %s（前台确认=%s，目标 hwnd=%s）",
                str(key).upper(), ok, hwnd)


def _press_esc() -> None:
    from .nikki_launcher import _press_esc as impl

    impl()


def _has_main(hwnd: int, scales, confidences) -> bool:
    from .nikki_launcher import _has_main as impl

    try:
        return bool(impl(hwnd, scales, confidences))
    except Exception:  # noqa: BLE001 - 模板缺失/窗口失效按非主界面处理
        return False


def _abs_region(rect, frac) -> Tuple[int, int, int, int]:
    left, top, width, height = rect
    fx0, fy0, fx1, fy1 = frac
    return (
        left + int(width * fx0),
        top + int(height * fy0),
        int(width * (fx1 - fx0)),
        int(height * (fy1 - fy0)),
    )


def _in_abs(center, region) -> bool:
    if not center or not region:
        return False
    x, y = int(center[0]), int(center[1])
    left, top, width, height = region
    return left <= x <= left + width and top <= y <= top + height


def _pick(
    items: List[Dict],
    texts,
    min_conf: float = 0.5,
    region=None,
    exclude=(),
) -> Optional[Dict]:
    """在 OCR 结果里挑目标文字：精确优先，其次子串；排除黑名单（如「取消」）。"""
    exact = None
    partial = None
    for item in items or []:
        text = _norm(item.get("text") or "")
        if not text:
            continue
        try:
            conf = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < min_conf:
            continue
        if any(_norm(x) in text for x in exclude if x):
            continue
        center = item.get("center")
        if region and not _in_abs(center, region):
            continue
        for cand in texts:
            cnorm = _norm(cand)
            if not cnorm:
                continue
            if text == cnorm:
                if exact is None or conf > exact[0]:
                    exact = (conf, item)
                break
            if cnorm in text and (partial is None or conf > partial[0]):
                partial = (conf, item)
    best = exact or partial
    return best[1] if best else None


def _pick_confirm(items: List[Dict], region) -> Optional[Dict]:
    """兑换弹窗按钮：按词序找（确认兑换 > 确认 > 确定 > 购买）。

    弹窗标题也叫「兑换」且置信度常高于按钮（实测 0.66 vs 0.64），词表里不能含
    「兑换」，否则会点标题、弹窗不动却被当成已确认。
    """
    for cand in CONFIRM_TEXTS:
        hit = _pick(items, (cand,), min_conf=0.5, region=region, exclude=CANCEL_TEXTS)
        if hit:
            return hit
    return None


def _markers_present(items: List[Dict], markers, min_conf: float = 0.45) -> set:
    found = set()
    for item in items or []:
        text = _norm(item.get("text") or "")
        if not text:
            continue
        try:
            conf = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            continue
        if conf < min_conf:
            continue
        for marker in markers:
            if _norm(marker) in text:
                found.add(marker)
    return found


def _is_main_world(items: List[Dict]) -> bool:
    """OCR 兜底判断是否主世界（顶部菜单文字命中 ≥2 个）。"""
    return len(_markers_present(items, MAIN_OCR_MARKERS)) >= 2


def _top_bar_icon_point(items: List[Dict], rect, label: str) -> Optional[Tuple[int, int]]:
    """顶栏图标点击点：只认**独立短标签**，命中后上移到图标中心。

    标签在图标下方（参考图实测标签 y≈105、图标中心 y≈66，1919x1079），
    所以按窗口高度的 0.035 上移；连读/无标签返回 None，由调用方退回固定比例。

    **顶栏连读不能当标签**（2026-11-05 08:32 实锤）：RapidOCR 常把整排图标读成
    「奇迹之旅活动大厅 奇想日历 无限之心」@(1502,103)，其 center 是整排中心，
    旧代码据此算出 (1503,65) 点下去 —— 落在相邻图标/空白处，日历没开，
    后续按 L 也没恢复。「商城」标签同样可能与相邻图标连读。
    """
    if not rect:
        return None
    left, top, width, height = rect
    # 连读特征词要排除 label 自身，否则「奇想日历 L」「商城 H」这类带键位提示的
    # 独立标签会被自己误杀（2026-11-05 回归 [5] 抓到）
    connected_words = tuple(
        word for word in MAIN_OCR_MARKERS
        + ("活动大厅", "奇迹之旅", "奇想日历", "共鸣")
        if word != label
    )
    for item in items or []:
        text = _norm(item.get("text") or "")
        if label not in text:
            continue
        # 连读块含其它顶栏词或明显过长：中心不代表该图标的位置
        if text != label and (
            len(text) > len(label) + 2
            or any(word in text for word in connected_words)
        ):
            continue
        center = item.get("center")
        if not center:
            continue
        x, y = center
        # 只要顶部 16% 高度内、右半边的那一个，避免命中页面里的同名文字
        if y <= top + height * 0.16 and x >= left + width * 0.55:
            return (int(x), int(y - height * CALENDAR_LABEL_OFFSET_RATIO))
    return None


def _calendar_icon_point(items: List[Dict], rect) -> Optional[Tuple[int, int]]:
    """右上角「奇想日历」图标点击点；连读时返回 None 由调用方用固定比例。"""
    return _top_bar_icon_point(items, rect, CALENDAR_TITLE)


def _shop_icon_point(items: List[Dict], rect) -> Optional[Tuple[int, int]]:
    """主世界顶栏「商城」图标点击点：按 H 打不开商城时的兜底入口。"""
    return _top_bar_icon_point(items, rect, "商城")


def _wait_for(
    logger: logging.Logger,
    hwnd: int,
    predicate: Callable[[List[Dict]], bool],
    timeout: float,
    stop_check=None,
    interval: float = 1.0,
) -> Optional[List[Dict]]:
    end = time.time() + max(0.5, float(timeout))
    while time.time() < end:
        if _stop(stop_check):
            return None
        items = _ocr_full(logger, hwnd)
        if predicate(items):
            return items
        if not _sleep(interval, stop_check):
            return None
    return None


def _dismiss_continue_screens(
    logger: logging.Logger,
    hwnd: int,
    stop_check=None,
    max_rounds: int = 4,
) -> int:
    """暖暖奖励界面通用收尾：识别「空白区域继续」→ 点屏幕下方空白处。

    多次出现（连续领奖）时循环处理；「恭喜获得」已出现但右下提示还在淡入时，
    短等它渲染出来后再点（避免 2027-01-01 实机中误判成 unconfirmed）；
    两者都没看到就立即返回 0。
    """
    dismissed = 0
    for _ in range(max(1, int(max_rounds))):
        if _stop(stop_check):
            break
        items = _ocr_full(logger, hwnd)
        hit = _pick(items, CONTINUE_TEXTS, min_conf=0.5)
        if not hit and _pick(items, REWARD_TITLE_TEXTS, min_conf=0.5):
            deadline = time.time() + CONTINUE_WAIT_TIMEOUT
            while time.time() < deadline:
                if not _sleep(CONTINUE_POLL_INTERVAL, stop_check):
                    return dismissed
                items = _ocr_full(logger, hwnd)
                hit = _pick(items, CONTINUE_TEXTS, min_conf=0.5)
                if hit or not _pick(items, REWARD_TITLE_TEXTS, min_conf=0.5):
                    break
        if not hit:
            break
        if not _click_ratio(logger, hwnd, BLANK_CONTINUE_POINT, "「空白区域继续」空白处"):
            break
        dismissed += 1
        if not _sleep(1.0, stop_check):
            break
    return dismissed


def _record_failure(
    logger: logging.Logger,
    step: str,
    message: str,
    hwnd,
    ocr_results: Optional[List[Dict]] = None,
) -> None:
    try:
        from .flow_diagnostics import record_failure

        record_failure(
            logger,
            flow_key="NikkiLauncher",
            step=step,
            error=message,
            hwnd=hwnd,
            ocr_results=ocr_results,
            extra={"kind": "nikki_calendar"},
        )
    except Exception as exc:  # noqa: BLE001 - 诊断自身失败不能影响主流程
        logger.debug("[无限暖暖·奇想日历] 记录失败诊断异常 %s: %s", step, exc)


def _load_nikki_shop_plan(logger: logging.Logger, section_name: str, label: str) -> Dict:
    """读 app_config.json → nikki.<section_name> 的通用清单解析。

    返回 {"enabled": bool, "items": [{"name","qty"}]}；qty 缺省/非法/<1 按 1，
    上限 99（防配置手滑把循环开太大）。读不到配置返回空清单（跳过兑换，不乱买东西）。
    """
    plan: Dict = {"enabled": True, "items": []}
    try:
        from ..settings import manager as cfg_manager

        cfg = cfg_manager.load(force=True) or {}
        section = (cfg.get("nikki") or {}).get(section_name) or {}
    except Exception as e:  # noqa: BLE001 - 配置读失败只降级，不炸一条龙
        logger.warning("[无限暖暖·%s] 读取配置失败（按空清单处理）: %s", label, e)
        return plan

    plan["enabled"] = bool(section.get("enabled", True))
    raw_items = section.get("items") or []
    if not isinstance(raw_items, list):
        logger.warning("[无限暖暖·%s] 配置 items 不是列表，按空清单处理", label)
        raw_items = []
    for raw in raw_items:
        if isinstance(raw, str):
            raw = {"name": raw}
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        try:
            qty = int(raw.get("qty", 1))
        except (TypeError, ValueError):
            qty = 1
        qty = max(1, min(99, qty))
        plan["items"].append({"name": name, "qty": qty})
    logger.info(
        "[无限暖暖·%s] 清单载入 %s 项%s",
        label,
        len(plan["items"]),
        "：" + "、".join(
            f"{i['name']}×{i['qty']}" if i["qty"] > 1 else i["name"] for i in plan["items"]
        )
        if plan["items"]
        else "（空清单，跳过兑换）",
    )
    return plan


def load_crystal_exchange_plan(logger: logging.Logger) -> Dict:
    """晶石兑换清单（app_config.json → nikki.crystal_exchange）。"""
    return _load_nikki_shop_plan(logger, "crystal_exchange", "晶石兑换")


def load_resonance_shop_plan(logger: logging.Logger) -> Dict:
    """共鸣商店清单（app_config.json → nikki.resonance_shop）。"""
    return _load_nikki_shop_plan(logger, "resonance_shop", "共鸣商店")


def _month_key() -> str:
    return time.strftime("%Y-%m")


def _monthly_done(logger: logging.Logger, meta_key: str = MONTHLY_META_KEY) -> bool:
    try:
        from ..storage.workflow_db import WorkflowDB

        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        return db.get_task_meta(meta_key) == _month_key()
    except Exception as exc:  # noqa: BLE001 - 读不到就当没做过
        logger.debug("[无限暖暖·月度标记] 读取失败 %s: %s", meta_key, exc)
        return False


def _mark_monthly_done(logger: logging.Logger, meta_key: str = MONTHLY_META_KEY) -> None:
    try:
        from ..storage.workflow_db import WorkflowDB

        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        db.set_task_meta(meta_key, _month_key())
        logger.info("[无限暖暖·月度标记] 已写入 %s=%s", meta_key, _month_key())
    except Exception as exc:  # noqa: BLE001 - 写标记失败下次会重试，不阻塞
        logger.warning("[无限暖暖·月度标记] 写入失败 %s: %s", meta_key, exc)


def _find_item_name(
    items: List[Dict],
    target: str,
    rect,
    grid_frac=EXCHANGE_GRID_REGION,
) -> Optional[Dict]:
    """在商店网格里按名称找商品卡（精确优先，其次唯一模糊匹配）。"""
    tnorm = _norm(target)
    if not tnorm:
        return None
    grid = _abs_region(rect, grid_frac)
    exact: List[Dict] = []
    fuzzy: List[Tuple[float, Dict]] = []
    for item in items or []:
        try:
            conf = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            continue
        center = item.get("center")
        if conf < NAME_MIN_CONF or not _in_abs(center, grid):
            continue
        text = _norm(item.get("text") or "")
        if not text:
            continue
        if text == tnorm:
            exact.append(item)
            continue
        ratio = difflib.SequenceMatcher(None, tnorm, text).ratio()
        if ratio >= FUZZY_MIN_RATIO:
            fuzzy.append((ratio, item))
    if exact:
        return max(exact, key=lambda r: float(r.get("confidence") or 0.0))
    if not fuzzy:
        return None
    fuzzy.sort(key=lambda x: x[0], reverse=True)
    if len(fuzzy) > 1 and (fuzzy[0][0] - fuzzy[1][0]) < FUZZY_MARGIN:
        return None  # 两个候选都像 → 宁可不买
    return fuzzy[0][1]


def _read_limit_near(items: List[Dict], name_center, rect) -> Optional[Tuple[int, int, str]]:
    """读商品卡上方的「本月限购 N/M」，返回 (剩余, 上限, 原文)。"""
    if not rect or not name_center:
        return None
    _, _, width, height = rect
    nx, ny = int(name_center[0]), int(name_center[1])
    for item in items or []:
        text = str(item.get("text") or "")
        match = _LIMIT_RE.search(text)
        if not match:
            continue
        center = item.get("center")
        if not center:
            continue
        x, y = int(center[0]), int(center[1])
        dx = (x - nx) / float(width)
        dy = (y - ny) / float(height)
        if -LIMIT_BAND_DX <= dx <= LIMIT_BAND_DX and LIMIT_DY_MIN <= dy <= LIMIT_DY_MAX:
            try:
                return int(match.group(1)), int(match.group(2)), text.strip()
            except ValueError:
                continue
    return None


def _has_sold_out_near(items: List[Dict], name_center, rect) -> Optional[str]:
    """检查商品卡自身区域（严限同卡宽高内）是否有「已售罄/已达上限」等文字。"""
    if not rect or not name_center:
        return None
    _, _, width, height = rect
    nx, ny = int(name_center[0]), int(name_center[1])
    for item in items or []:
        raw = str(item.get("text") or "").strip()
        norm = _norm(raw)
        if not norm:
            continue
        try:
            conf = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.45:
            continue
        if not any(_norm(marker) in norm for marker in SOLD_OUT_MARKERS):
            continue
        center = item.get("center")
        if not center:
            continue
        dx = (int(center[0]) - nx) / float(width)
        dy = (int(center[1]) - ny) / float(height)
        if -SOLD_OUT_BAND_DX <= dx <= SOLD_OUT_BAND_DX and LIMIT_DY_MIN <= dy <= SOLD_OUT_DY_MAX:
            return raw
    return None


def _wait_confirm(logger: logging.Logger, hwnd: int, timeout: float, stop_check=None) -> Optional[Dict]:
    """等商品兑换弹窗的确认按钮（「确认兑换/兑换/购买/确认」）。"""
    rect = _window_rect(hwnd)
    if not rect:
        return None
    region = _abs_region(rect, DIALOG_REGION)
    end = time.time() + max(0.5, timeout)
    while time.time() < end:
        if _stop(stop_check):
            return None
        items = _ocr_full(logger, hwnd)
        hit = _pick_confirm(items, region)
        if hit:
            return hit
        if not _sleep(0.8, stop_check):
            return None
    return None


def _buy_one(
    logger: logging.Logger,
    hwnd: int,
    name: str,
    stop_check=None,
    grid_frac=EXCHANGE_GRID_REGION,
) -> Dict:
    """买一件商品。返回 {"state", "detail", "before", "after"}。

    state: purchased / missing / sold_out / no_dialog / unconfirmed / failed
    到账证据只认「本月限购 N」递减或购买后出现「空白区域继续」奖励页，二者都没有就
    unconfirmed（不报假成功）。
    """
    out: Dict = {"state": "failed", "detail": "", "before": None, "after": None}
    rect = _window_rect(hwnd)
    if not rect:
        out["detail"] = "窗口区域不可用"
        return out
    _dismiss_continue_screens(logger, hwnd, stop_check, max_rounds=2)
    items = _ocr_full(logger, hwnd)
    match = _find_item_name(items, name, rect, grid_frac)
    if not match:
        out.update(state="missing", detail="兑换页商品网格里没找到该商品")
        logger.warning("[无限暖暖·晶石兑换] %s 未在网格中找到（可能不在首屏/需翻页）", name)
        return out
    name_center = (int(match["center"][0]), int(match["center"][1]))
    limit = _read_limit_near(items, name_center, rect)
    before = limit[0] if limit else None
    out["before"] = before
    if before == 0:
        out.update(state="sold_out", detail=f"本月限购已为 0（{limit[2] if limit else ''}）")
        logger.info("[无限暖暖·晶石兑换] %s 本月已换完", name)
        return out
    if before is None:
        sold_marker = _has_sold_out_near(items, name_center, rect)
        if sold_marker:
            out.update(state="sold_out", detail=f"卡片已标「{sold_marker}」")
            logger.info("[无限暖暖·晶石兑换] %s 本月已换完（%s）", name, sold_marker)
            return out
    logger.info(
        "[无限暖暖·晶石兑换] 点击商品 %r（OCR %r conf %.2f）@ %s%s",
        name,
        match.get("text"),
        float(match.get("confidence") or 0),
        name_center,
        f"，本月限购 {before}" if before is not None else "（本月限购未识别）",
    )
    _click(name_center)

    confirm = _wait_confirm(logger, hwnd, timeout=6.0, stop_check=stop_check)
    dismissed = 0
    if confirm:
        center = confirm.get("center")
        if center:
            _click(center)
            logger.info("[无限暖暖·晶石兑换] 点击「%s」@ %s", confirm.get("text"), center)
        if not _sleep(1.0, stop_check):
            out['detail'] = '用户停止'
            return out
        dismissed = _dismiss_continue_screens(logger, hwnd, stop_check, max_rounds=3)
    else:
        logger.warning("[无限暖暖·晶石兑换] %s 点击后未出现确认弹窗", name)

    if not _sleep(0.8, stop_check):
        out['detail'] = '用户停止'
        return out
    fresh = _ocr_full(logger, hwnd)
    if confirm and _pick(fresh, CONTINUE_TEXTS + REWARD_TITLE_TEXTS, min_conf=0.5):
        extra = _dismiss_continue_screens(logger, hwnd, stop_check, max_rounds=2)
        dismissed += extra
        if extra:
            if not _sleep(0.8, stop_check):
                out["detail"] = "用户停止"
                return out
            fresh = _ocr_full(logger, hwnd)
    after_limit = _read_limit_near(fresh, name_center, rect)
    after = after_limit[0] if after_limit else None
    out["after"] = after
    if before is not None and after is not None and after < before:
        out.update(state="purchased", detail=f"本月限购 {before}→{after}")
        logger.info("[无限暖暖·晶石兑换] %s 购买成功（本月限购 %s→%s）", name, before, after)
        return out
    if dismissed:
        out.update(state="purchased", detail="购买后出现「空白区域继续」奖励页")
        logger.info("[无限暖暖·晶石兑换] %s 购买成功（奖励页已确认）", name)
        return out
    if not confirm:
        out.update(state="no_dialog", detail="点击后未出现确认弹窗，且无到账证据")
        logger.warning("[无限暖暖·晶石兑换] %s %s", name, out["detail"])
        return out
    out.update(state="unconfirmed", detail=f"点了确认但本月限购未变化（{before}→{after}）")
    logger.warning("[无限暖暖·晶石兑换] %s %s", name, out["detail"])
    return out


def _buy_item_qty(
    logger: logging.Logger,
    hwnd: int,
    item: Dict,
    stop_check,
    grid_frac,
    label: str,
) -> Tuple[int, Optional[Dict], bool]:
    """购买单条清单项（最多 qty 件），返回 (已买件数, 最后未成交结果, 是否用户停止)。"""
    name = item["name"]
    qty = int(item.get("qty") or 1)
    bought = 0
    last: Optional[Dict] = None
    stopped = False
    for _ in range(qty):
        if _stop(stop_check):
            stopped = True
            break
        out = _buy_one(logger, hwnd, name, stop_check=stop_check, grid_frac=grid_frac)
        if out.get("state") == "purchased":
            bought += 1
            continue
        last = out
        break
    logger.info("[无限暖暖·%s] %s → 买到 %s/%s", label, name, bought, qty)
    return bought, last, stopped


def _run_plan_sequential(
    logger: logging.Logger,
    hwnd: int,
    items: List[Dict],
    stop_check,
    grid_frac,
    label: str,
) -> Tuple[Dict[int, Tuple[int, Optional[Dict]]], bool]:
    """不翻页的顺序购买路径（晶石兑换等单屏网格）。"""
    results: Dict[int, Tuple[int, Optional[Dict]]] = {}
    for idx, item in enumerate(items):
        bought, last, stopped = _buy_item_qty(logger, hwnd, item, stop_check, grid_frac, label)
        results[idx] = (bought, last)
        if stopped:
            return results, True
    return results, False


def _run_plan_with_scroll(
    logger: logging.Logger,
    hwnd: int,
    items: List[Dict],
    stop_check,
    grid_frac,
    label: str,
    scroll_fn: Callable[[int], bool],
    max_scrolls: int,
) -> Tuple[Dict[int, Tuple[int, Optional[Dict]]], bool]:
    """带向下翻页的购买路径：优先处理当前屏可见项，全部不可见才翻页再扫。"""
    results: Dict[int, Tuple[int, Optional[Dict]]] = {}
    pending = list(enumerate(items))
    scrolls = 0
    while pending and not _stop(stop_check):
        rect = _window_rect(hwnd)
        screen_items = _ocr_full(logger, hwnd) if rect else []
        hit_pos = next(
            (
                pos
                for pos, (_idx, it) in enumerate(pending)
                if rect and _find_item_name(screen_items, it["name"], rect, grid_frac)
            ),
            None,
        )
        if hit_pos is not None:
            idx, item = pending.pop(hit_pos)
            bought, last, stopped = _buy_item_qty(
                logger, hwnd, item, stop_check, grid_frac, label
            )
            results[idx] = (bought, last)
            if stopped:
                return results, True
            continue
        if scrolls >= max(0, int(max_scrolls)) or not scroll_fn(-1):
            break
        scrolls += 1
    if _stop(stop_check):
        return results, True
    for idx, item in pending:
        bought, last, stopped = _buy_item_qty(logger, hwnd, item, stop_check, grid_frac, label)
        results[idx] = (bought, last)
        if stopped:
            return results, True
    return results, False


def _collect_plan_outcomes(
    items: List[Dict],
    results: Dict[int, Tuple[int, Optional[Dict]]],
) -> Tuple[int, List[str], List[str], List[str], List[str]]:
    """把逐项购买结果按原始清单顺序聚合成计数与分类明细。"""
    purchased = 0
    bought_labels: List[str] = []
    missing: List[str] = []
    failed: List[str] = []
    shortfall: List[str] = []
    for idx, item in enumerate(items):
        if idx not in results:
            continue
        name = item["name"]
        qty = int(item.get("qty") or 1)
        bought, last = results[idx]
        if bought:
            purchased += bought
            bought_labels.append(f"{name}×{bought}" if qty > 1 else name)
            if bought < qty:
                shortfall.append(f"{name} {bought}/{qty}（{(last or {}).get('state') or 'stopped'}）")
            continue
        state = (last or {}).get("state") or "failed"
        if state == "sold_out":
            missing.append(f"{name}(已买完)")
        elif state == "missing":
            missing.append(f"{name}(未找到)")
        else:
            failed.append(f"{name}({state})")
    return purchased, bought_labels, missing, failed, shortfall


def _buy_plan_items(
    logger: logging.Logger,
    hwnd: int,
    plan: Dict,
    stop_check,
    grid_frac,
    meta_key: str,
    label: str,
    scroll_fn: Optional[Callable[[int], bool]] = None,
    max_scrolls: int = 6,
) -> str:
    """在已打开的商店页按清单逐件购买（点商品→确认→空白区域继续），返回摘要。

    到账只认「本月限购 N/M」递减或奖励页出现；部分买到但有硬失败/没买满（非售罄）
    时不写月度标记，留给下次重试；售罄导致的差额视为正常完成。
    提供 `scroll_fn` 时：优先买当前屏可见项；当前屏一个都不见就向下翻页再扫，
    直到命中或触底（共鸣商店买满重进后，已售罄道具会移到滚动列表底部）。
    """
    items = plan["items"]
    if scroll_fn is None:
        results, stopped = _run_plan_sequential(
            logger, hwnd, items, stop_check, grid_frac, label
        )
    else:
        results, stopped = _run_plan_with_scroll(
            logger, hwnd, items, stop_check, grid_frac, label, scroll_fn, max_scrolls
        )
    purchased, bought_labels, missing, failed, shortfall = _collect_plan_outcomes(items, results)

    if stopped:
        logger.info("[无限暖暖·%s] 用户停止（已买 %s 件，不写月度标记）", label, purchased)
        return "用户停止（兑换未完成）"

    detail = ""
    if purchased:
        detail = f"已兑换 {purchased} 件：" + "、".join(bought_labels)
        if shortfall:
            detail += f"；未买满：{'、'.join(shortfall)}"
        if missing:
            detail += f"；未买到：{'、'.join(missing)}"
        if failed:
            detail += f"；失败：{'、'.join(failed)}"
        # 只有「库存不足（sold_out）」可以接受为完成；未找到/点了没反应/没确认到账
        # 都要下轮重试，否则本月剩下的库存会被月度标记永久锁死。
        retry_needed = (
            bool(failed)
            or any("sold_out" not in s for s in shortfall)
            or any("已买完" not in m for m in missing)
        )
        if retry_needed:
            detail += "；未写月度标记（下次运行重试）"
            logger.warning("[无限暖暖·%s] %s", label, detail)
        else:
            _mark_monthly_done(logger, meta_key)
            logger.info("[无限暖暖·%s] %s", label, detail)
        return detail
    if missing and not failed and all("已买完" in m for m in missing):
        detail = "清单内商品本月均已换完：" + "、".join(missing)
        _mark_monthly_done(logger, meta_key)
        logger.info("[无限暖暖·%s] %s", label, detail)
        return detail
    detail = "未兑换到任何商品"
    if missing:
        detail += f"；未找到/已买完：{'、'.join(missing)}"
    if failed:
        detail += f"；失败：{'、'.join(failed)}"
    _record_failure(logger, f"{label}-购买", detail, hwnd)
    logger.warning("[无限暖暖·%s] %s", label, detail)
    return detail


def _return_to_main(logger: logging.Logger, hwnd: int, scales, confidences, stop_check=None) -> bool:
    for attempt in range(1, 6):
        if _stop(stop_check):
            return False
        _dismiss_continue_screens(logger, hwnd, stop_check, max_rounds=2)
        if _has_main(hwnd, scales, confidences):
            logger.info("[无限暖暖·奇想日历] 已回到主界面")
            return True
        _focus(hwnd)
        _press_esc()
        logger.info("[无限暖暖·奇想日历] 按 ESC 返回主界面（第 %s/5 次）", attempt)
        if not _sleep(1.2, stop_check):
            return False
    return _has_main(hwnd, scales, confidences)


def _close_game_for_whimbox_restart(logger: logging.Logger) -> None:
    """交接兜底：关闭游戏，让 whimbox 重新启动并进入主界面。

    2026-11-01 定案：后续接奇想盒时必须保证游戏在主界面；保证不了就关掉游戏，
    让奇想盒按自己的启动流程重新进。只关游戏本体，不动启动器。
    """
    try:
        from .foreground_flow_runner import _find_process_by_exact_name, close_flow_processes
        from .nikki_launcher import GAME_PROCESS

        close_flow_processes(logger, "NikkiLauncher", None, [GAME_PROCESS])
        # 等进程真正退出，避免 whimbox 启动时撞上正在退出的旧窗口
        for _ in range(20):
            if not _find_process_by_exact_name(GAME_PROCESS):
                break
            time.sleep(0.5)
        logger.warning(
            "[无限暖暖·交接] 未能确认回到主界面，已关闭游戏 %s，交给 whimbox 重新进入",
            GAME_PROCESS,
        )
    except Exception as exc:  # noqa: BLE001 - 关游戏失败只能记录，后续仍交给 whimbox
        logger.warning("[无限暖暖·交接] 关闭游戏失败: %s", exc)


def _ensure_main_or_close(logger: logging.Logger, hwnd: int, scales, confidences, stop_check=None) -> str:
    """交接前检查：主界面 → main；回不去 → 关游戏 → closed；用户停止 → stopped。"""
    if _stop(stop_check):
        return "stopped"
    if _return_to_main(logger, hwnd, scales, confidences, stop_check=stop_check):
        return "main"
    _record_failure(logger, "奇想日历-交接", "未能确认回到主界面，已关闭游戏交给 whimbox 重新进入", hwnd)
    _close_game_for_whimbox_restart(logger)
    return "closed"
