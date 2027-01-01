"""WPS 灵犀 每日登录智点领取（2027-01-01 接入薅羊毛集合）。

任务事实（2026-12-31 实机截图 OCR + 客户端 app.asar 取证）
--------------------------------------------------------
- 应用：WPS 灵犀（Electron，`<ProgramFiles>\\lingxi-desktop\\WPS 灵犀.exe`，
  进程 `WPS 灵犀.exe`，主窗标题 `WPS灵犀`，类名 `Chrome_WidgetWin_1`）。
  主界面左侧栏底部有一张轮播推广卡（实机 1259×881 截图：卡片 x 0.056-0.240、
  y 0.883-0.963）：登录奖励态 = 「每日登录领奖励」+「每日可领 100 智点，
  领取后31天内有效」+ 按钮「前往领取」+ 右上角 ×。
- 轮播（asar：`growth-plan-carousel`，`TN(..., 6e3)` 每 6s 切一张）：卡池
  = 登录奖励（login-reward）/「灵犀成长计划」（growth-plan）/ 邀请好友
  （invite）；登录奖励状态 `claimed` 时该卡被
  `.filter(a=>a.id!=="login-reward"||n!=="claimed")` 直接滤掉，所以**已领态
  主界面看不到登录奖励卡**，但「灵犀成长计划」卡（按钮「立即前往」）仍在。
- 点「前往领取」/「立即前往」→ asar `RV` 走 `window.open(url, "_blank",
  "width=1100,height=720")` 打开独立窗口，标题「灵犀成长计划」（同进程）。
  页内左卡「每日登录奖励」：可领态 [订阅领双倍] [立即领取]；点「立即领取」→
  居中弹窗「奖励已到账 / 每日登录奖励已领取 / +100 智点 / 到期时间：… /
  [知道了]」；关掉后左卡变「今日已领 100 智点」+ 按钮「今日已领」。
  实机参考帧（2026-12-31）：`data/artifacts/ref_wpslingxi_main_20261231.png`（主窗轮播卡未领，
  1259×881）/`ref_wpslingxi_claimable_20261231.png`（成长计划窗左卡可领，1080×708）/
  `ref_wpslingxi_success_20261231.png`（奖励已到账弹窗 + 背景今日已领，1090×708）。

成败口径（fail-closed，无本地领取日志）
---------------------------------------
- 主界面卡片显示「已领取」→ 今日已领（幂等零点击）。
- 否则在主界面左下角等轮播卡出现，点「前往领取」（登录奖励卡）或「立即前往」
  （成长计划卡）打开成长计划窗口；页内只认两种状态：左卡「今日已领」→ 幂等
  成功；左卡「立即领取」→ 点击后必须 OCR 到成功弹窗「奖励已到账」+
  「每日登录奖励已领取」（或左卡变「今日已领」）才算成功；都没有 → 失败。
- 轮播卡等满 MAIN_CARD_WAIT_SEC 仍找不到（用户点了 × 当天不再显示 / 未登录 /
  活动下线 / 轮播没轮到）→ 失败，不按幂等成功糊弄：卡片有独立 ×，昨天领过
  不代表今天已领（沿用 LINGXI 2026-12-08 收紧口径）。
- 成功弹窗「知道了」关不掉只告警，不把已到账的领取判失败（同 lingxi_claim）。
- 本次点开的成长计划窗口在**成功**收尾时关掉（WM_CLOSE）；不是本轮打开的
  窗口原样保留；关窗失败只告警。失败时保留窗口供人工查看/下轮复用。

权限与关闭口径
--------------
- 2026-12-31 实测：客户端与普通用户进程同为 Medium IL（TokenElevation=0），
  不需要管理员；若客户端将来提权运行，run_flow 的 `_uipi_block_reason` 会拦。
- `close_process_on_finish/fail=false` 固定：WPS 灵犀是用户日常 AI 助手，集合
  收尾 `_close_wool_flow` 是**按进程名批量**清理，置 true 会把用户正在用的
  会话一起杀掉；`reuse_existing_window=true` 复用已有窗口，不新拉进程。

坐标系：OCR 结果 `center` 是屏幕绝对坐标、`box` 是截图局部坐标（差区域原
点）；并块换算用相对块中心的偏移，不能直接用 box 绝对值。
"""

from __future__ import annotations

import logging
import time
from typing import List, Optional, Sequence, Tuple

from .ocr_poll import claim_budget, wait_for_ocr
from .ocr_text import normalize_ocr_text as _norm_text
from .window_ops import (
    click_window_local as _click,
    ensure_visible as _ensure_visible,
    hwnd_pid as _hwnd_pid,
    item_in_region as _in_region,
    ocr_window as _ocr,
    to_local as _to_local,
    window_rect as _window_rect,
)


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `flow_primitives.sleep_interruptible`（每 0.25s 查停止 + 续任务
    心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .flow_primitives import sleep_interruptible

    return sleep_interruptible(seconds, stop_check)


LOGGER = logging.getLogger("GameAutomation")

# ── 主界面轮播卡（窗口左下角）────────────────────────────────────────────
# 实测 1259×881：卡片 x 0.056-0.240、y 0.883-0.963；按钮「前往领取」中心
# (0.209, 0.951)。搜索区锁窗口左下角（x ≤ 0.35w、y ≥ 0.80h），卡在轮播时会
# 短暂换成「灵犀成长计划」「邀请好友得智点」等卡。
MAIN_CARD_REGION_X_MAX_FRAC = 0.35
MAIN_CARD_REGION_Y_MIN_FRAC = 0.80
# 登录奖励卡锚点 / 按钮（asar login-reward：title=每日登录领奖励、
# description=每日可领 {amount} 智点，领取后31天内有效；buttonText
# claimable=前往领取 / claimed=已领取 / loading=加载中 / error=重试）。
LOGIN_CARD_ANCHOR_TEXTS = ("每日登录领奖励", "每日可领")
LOGIN_CLAIM_BUTTON_TEXT = "前往领取"
# 已领态：asar 的 claimed 卡被滤掉，但按钮文案仍是「已领取」，OCR 撞到就按已领收。
LOGIN_CLAIMED_TEXTS = ("已领取",)
# 成长计划卡（asar growth-plan：title="[WPSLINGXI]成长计划" → 灵犀成长计划，
# description=做任务，领智点，好礼多多等你开启；buttonText=立即前往）。
MAIN_GROWTH_CARD_ANCHOR_TEXTS = ("成长计划", "做任务，领智点", "好礼多多")
GROWTH_CARD_BUTTON_TEXT = "立即前往"

# ── 成长计划窗口（标题「灵犀成长计划」，window.open 1100×720）─────────────
# 实测 1080×708：左卡「每日登录奖励」x 0.046-0.267、y 0.453-0.80；可领按钮
# 「立即领取」中心 (0.212, 0.785)；已领按钮「今日已领」同位置；右卡「连续活跃
# 奖励」从 x 0.326 起，区域闸 x ≤ 0.35w 不会串到右卡。
GROWTH_CARD_REGION_X_MAX_FRAC = 0.35
GROWTH_CARD_REGION_Y_MIN_FRAC = 0.40
GROWTH_CARD_REGION_Y_MAX_FRAC = 0.88
GROWTH_CARD_ANCHOR_TEXTS = ("每日登录奖励", "今日可领", "本月上限", "领取后31天")
GROWTH_CLAIM_BUTTON_TEXT = "立即领取"
GROWTH_CLAIMED_TEXTS = ("今日已领", "已领取")

# ── 成功弹窗（居中，实测 1090×708）──────────────────────────────────────
# 「奖励已到账」center (0.354, 0.371)；「每日登录奖励已领取」center (0.356, 0.444)；
# 「知道了」center (0.656, 0.668)。背景左卡的「今日已领」按钮 (0.212, 0.785)
# 也落在 x 0.20-0.80 内，所以弹窗判定必须「标题 + 明细」双词，不能只看标题。
DIALOG_REGION_X_MIN_FRAC = 0.20
DIALOG_REGION_X_MAX_FRAC = 0.80
DIALOG_REGION_Y_MIN_FRAC = 0.25
DIALOG_REGION_Y_MAX_FRAC = 0.80
SUCCESS_TITLE_TEXT = "奖励已到账"
SUCCESS_DETAIL_TEXTS = ("每日登录奖励已领取",)
ACK_BUTTON_TEXT = "知道了"

# 并块兜底：按钮都在卡片/弹窗右下角，按「块右缘内缩 / 底缘上缩」换算点击点。
# 实测：主界面「前往领取」按钮中心距块右缘 31px、距块底缘 10px；成长页
# 「立即领取」距右缘 31px、距底缘 10px；弹窗「知道了」距右缘 23px、距底缘 11px。
MERGED_BUTTON_INSET_RIGHT = 30
MERGED_BUTTON_INSET_BOTTOM = 10

# 成长计划窗口标题关键词 / 尺寸门槛（1100×720 的独立顶层窗；排掉小壳窗）。
GROWTH_WINDOW_TITLE_KEYWORD = "灵犀成长计划"
GROWTH_WINDOW_MIN_WIDTH = 600
GROWTH_WINDOW_MIN_HEIGHT = 400

MAIN_CARD_WAIT_SEC = 30.0      # 主界面轮播卡等卡（6s 一张、3 张一轮≈18s）
GROWTH_WINDOW_WAIT_SEC = 15.0  # 点卡片后等成长计划窗口出现
# 2027-01-01 18:11 实机取证：成长页 HTML/资源实测 <0.1s、API 超时 10s，故障为
# Electron 沙箱子渲染进程卡白屏（仅标题栏、内存 113-141MB 远低于正常 250-331MB）。
# 不干等 60s：维持 30s 轮询，仍为空白且剩余预算充足时关窗重开重试一次。
GROWTH_PAGE_WAIT_SEC = 30.0    # 成长计划页等「立即领取 / 今日已领 / 弹窗」
GROWTH_BODY_Y_MIN_FRAC = 0.08  # 跳过顶部标题栏（实测约 0.015-0.025h）判正文空白
GROWTH_BLANK_REOPEN_MAX = 1    # 成长计划窗仍白屏时最多关窗重开次数
GROWTH_REOPEN_MIN_REMAINING_SEC = 25.0  # 重开前至少留出重开 + 首屏 + 核验预算
VERIFY_POLL_SEC = 20.0         # 点「立即领取」后等成功弹窗或已领态
CLOSE_WAIT_SEC = 5.0           # 点「知道了」关成功弹窗的等待预算
GROWTH_CLOSE_WAIT_SEC = 3.0    # 收尾关本次打开的成长计划窗口


# ── 纯函数（区域闸 / 状态判定 / 点击点换算）───────────────────────────────


def _has_any(blocks: Sequence[dict], markers: Sequence[str]) -> bool:
    """OCR 块归一化文本里是否含任一关键词（纯函数）。"""
    for item in blocks or []:
        text = _norm_text((item or {}).get("text"))
        if text and any(_norm_text(m) in text for m in markers):
            return True
    return False


def main_card_region_blocks(results: Sequence[dict], rect) -> List[dict]:
    """主界面左下角轮播卡区域的 OCR 块（纯函数）。"""
    return [
        item
        for item in results or []
        if _in_region(item, rect, 0.0, MAIN_CARD_REGION_X_MAX_FRAC, MAIN_CARD_REGION_Y_MIN_FRAC, 1.0)
    ]


def growth_card_region_blocks(results: Sequence[dict], rect) -> List[dict]:
    """成长计划窗口左卡区域的 OCR 块（纯函数）。"""
    return [
        item
        for item in results or []
        if _in_region(
            item,
            rect,
            0.0,
            GROWTH_CARD_REGION_X_MAX_FRAC,
            GROWTH_CARD_REGION_Y_MIN_FRAC,
            GROWTH_CARD_REGION_Y_MAX_FRAC,
        )
    ]


def dialog_region_blocks(results: Sequence[dict], rect) -> List[dict]:
    """成功弹窗（窗口中央）区域的 OCR 块（纯函数）。"""
    return [
        item
        for item in results or []
        if _in_region(
            item,
            rect,
            DIALOG_REGION_X_MIN_FRAC,
            DIALOG_REGION_X_MAX_FRAC,
            DIALOG_REGION_Y_MIN_FRAC,
            DIALOG_REGION_Y_MAX_FRAC,
        )
    ]


def button_block(blocks: Sequence[dict], text: str) -> Optional[dict]:
    """在（已过区域闸的）OCR 块里找按钮块（纯函数）。

    优先级：归一化后**恰为**按钮文字（或按钮文字为其末段短串）的独立块；
    其次并块（文本明显长于按钮文字且包含按钮文字，如
    「每日登录领奖励…前往领取」/「订阅领双倍立即领取」）。
    """
    target = _norm_text(text)
    merged = None
    for item in blocks or []:
        norm = _norm_text((item or {}).get("text"))
        if not norm:
            continue
        if norm == target or norm.endswith(target) and len(norm) <= len(target) + 6:
            return item
        if merged is None and target in norm and len(norm) > len(target) + 2:
            merged = item
    return merged


def button_click_point(block: dict, text: str) -> Optional[Tuple[int, int]]:
    """按钮点击点（纯函数）：精确块取中心；并块按右下角换算（box 相对坐标坑）。

    坐标系坑：box 是截图局部坐标、center 是屏幕绝对坐标（差一个区域原点）——
    并块兜底不能直接用 box 绝对值，改算「按钮点击位相对块中心的偏移」再叠加
    到 center 上，与原点无关：
        点击位 x = 块右缘 - MERGED_BUTTON_INSET_RIGHT
        点击位 y = 块底缘 - MERGED_BUTTON_INSET_BOTTOM
    """
    center = (block or {}).get("center")
    if not center or len(center) < 2:
        return None
    cx, cy = int(center[0]), int(center[1])
    norm = _norm_text((block or {}).get("text"))
    box = (block or {}).get("box")
    target = _norm_text(text)
    if norm != target and box and len(box) >= 4:
        x1, x2 = int(min(box[0], box[2])), int(max(box[0], box[2]))
        y1, y2 = int(min(box[1], box[3])), int(max(box[1], box[3]))
        if (x2 - x1) > 3 * MERGED_BUTTON_INSET_RIGHT:
            target_x = x2 - MERGED_BUTTON_INSET_RIGHT
            target_y = y2 - MERGED_BUTTON_INSET_BOTTOM
            cx = int(cx + target_x - (x1 + x2) / 2)
            cy = int(cy + target_y - (y1 + y2) / 2)
    return cx, cy


def main_card_state(blocks: Sequence[dict]) -> Tuple[str, Optional[dict]]:
    """主界面轮播卡状态判定（纯函数）：返回 (state, 按钮块)。

    state：
      - `login_claimed`：登录奖励卡 + 「已领取」→ 幂等出口；
      - `login_claimable`：登录奖励卡 + 「前往领取」→ 点它打开成长计划窗口；
      - `growth_open`：成长计划卡（或邀请卡不算）+「立即前往」→ 点它打开成长
        计划窗口（登录奖励卡 claimed 被滤掉后就走这条去成长页复核）；
      - `absent`：没有可点的卡（轮到邀请卡 / 卡片被 × 关掉 / 未登录 / OCR 漏读）。
    先判 claimed 再判 claimable：「已领取」不含「前往领取」，但顺序固定防回归。
    """
    if _has_any(blocks, LOGIN_CARD_ANCHOR_TEXTS):
        if _has_any(blocks, LOGIN_CLAIMED_TEXTS):
            return "login_claimed", None
        button = button_block(blocks, LOGIN_CLAIM_BUTTON_TEXT)
        if button is not None:
            return "login_claimable", button
        return "absent", None
    if _has_any(blocks, MAIN_GROWTH_CARD_ANCHOR_TEXTS):
        button = button_block(blocks, GROWTH_CARD_BUTTON_TEXT)
        if button is not None:
            return "growth_open", button
    return "absent", None


def growth_card_state(blocks: Sequence[dict]) -> Tuple[str, Optional[dict]]:
    """成长计划窗口左卡状态判定（纯函数）：返回 (state, 按钮块)。

    - 没有卡片锚点词（每日登录奖励 / 今日可领 / 本月上限 / 领取后31天）→ absent；
    - 已领类文字（今日已领 / 已领取）→ claimed，**先于 claimable 判**：
      「今日已领」不是「立即领取」，但顺序统一防回归；
    - 可点的「立即领取」块 → claimable；
    - 有锚点但两者皆无 → absent（交给调用方 fail-closed）。
    """
    if not _has_any(blocks, GROWTH_CARD_ANCHOR_TEXTS):
        return "absent", None
    if _has_any(blocks, GROWTH_CLAIMED_TEXTS):
        return "claimed", None
    button = button_block(blocks, GROWTH_CLAIM_BUTTON_TEXT)
    if button is not None:
        return "claimable", button
    return "absent", None


def growth_page_is_blank(results: Sequence[dict], rect) -> bool:
    """成长计划页正文区是否仍为空白（仅标题栏或全空，纯函数）。

    用于区分「页面还没加载出来 / Electron 子窗白屏」与「页面已加载但没认出
    每日登录奖励卡片」——前者在有剩余预算时值得关窗重开重试一次，后者不重开。
    """
    if not rect:
        return False
    for item in results or []:
        if not _norm_text((item or {}).get("text")):
            continue
        if _in_region(item, rect, 0.0, 1.0, GROWTH_BODY_Y_MIN_FRAC, 1.0):
            return False
    return True


def success_dialog_state(results: Sequence[dict], rect) -> str:
    """成功弹窗状态（纯函数）：success / title_only / absent。

    只认窗口中央区域。必须同时出现「奖励已到账」标题与「每日登录奖励已领取」
    明细；背景左卡的「今日已领」按钮也落在区域 x 范围内，只看标题会被误判。
    """
    blocks = dialog_region_blocks(results, rect)
    texts = [_norm_text((item or {}).get("text")) for item in blocks]
    if not any(SUCCESS_TITLE_TEXT in text for text in texts):
        return "absent"
    if any(any(detail in text for detail in SUCCESS_DETAIL_TEXTS) for text in texts):
        return "success"
    return "title_only"


def ack_button_block(blocks: Sequence[dict]) -> Optional[dict]:
    """成功弹窗里的「知道了」按钮块（纯函数：精确块优先，并块兜底）。"""
    return button_block(blocks, ACK_BUTTON_TEXT)


def pick_growth_window(windows: Sequence[dict], pid: int = 0) -> Optional[int]:
    """从顶层窗口快照里挑「灵犀成长计划」窗口（纯函数）。

    windows 每项：{hwnd, pid, title, rect:(l,t,r,b), visible, iconic}。规则：
    标题含「灵犀成长计划」、可选同 PID、可见、非最小化占位矩形、够主窗尺寸；
    多扇时取面积最大者。
    """
    best = 0
    best_area = 0
    for row in windows or []:
        if not isinstance(row, dict):
            continue
        if GROWTH_WINDOW_TITLE_KEYWORD not in str(row.get("title") or ""):
            continue
        if pid and int(row.get("pid") or 0) != int(pid):
            continue
        if not bool(row.get("visible", False)):
            continue
        rect = row.get("rect")
        if not rect or len(rect) < 4:
            continue
        try:
            left, top, right, bottom = (int(v) for v in rect[:4])
        except (TypeError, ValueError):
            continue
        if left <= -30000 or top <= -30000:
            continue
        width, height = right - left, bottom - top
        if width < GROWTH_WINDOW_MIN_WIDTH or height < GROWTH_WINDOW_MIN_HEIGHT:
            continue
        area = width * height
        if area > best_area:
            best, best_area = int(row.get("hwnd") or 0), area
    return best or None


# ── 真机交互层（pytest 全部打桩，绝不真动鼠标）────────────────────────
# 窗口矩形 / 点击 / OCR / 前台化统一走 window_ops（别名导入，保持模块级打桩点）。


def _snapshot_top_windows() -> List[dict]:
    """枚举当前桌面顶层窗快照（hwnd/pid/title/rect/visible/iconic）。"""
    import win32gui
    import win32process

    rows: List[dict] = []

    def _callback(hwnd, _):
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            rows.append(
                {
                    "hwnd": int(hwnd),
                    "pid": int(pid or 0),
                    "title": win32gui.GetWindowText(hwnd) or "",
                    "rect": win32gui.GetWindowRect(hwnd),
                    "visible": bool(win32gui.IsWindowVisible(hwnd)),
                    "iconic": bool(win32gui.IsIconic(hwnd)),
                }
            )
        except Exception:  # noqa: BLE001 - 枚举期间窗口被销毁就跳过它，不能中断整个枚举
            return

    try:
        win32gui.EnumWindows(_callback, None)
    except Exception as exc:  # noqa: BLE001 - 枚举失败按无窗口处理（调用方会 fail-closed）
        LOGGER.debug("[WPS灵犀] EnumWindows 枚举窗口失败: %s", exc)
    return rows


def find_growth_window(main_hwnd: int) -> Optional[int]:
    """找同进程的「灵犀成长计划」窗口；没有返回 None。"""
    pid = 0
    try:
        pid = int(_hwnd_pid(main_hwnd) or 0)
    except Exception as exc:  # noqa: BLE001 - 取不到 pid 就退化为按标题跨进程找
        LOGGER.debug("[WPS灵犀] 取主窗口 PID 失败: %s", exc)
    return pick_growth_window(_snapshot_top_windows(), pid)


def _wait_for(
    logger: logging.Logger,
    hwnd: int,
    judge,
    timeout_sec: float,
    interval: float,
    stop_check=None,
):
    """轮询 OCR 直到 judge(results) 返回非 None；超时返回 None。

    judge 收到的是**未过滤**的全窗 OCR 结果（区域闸在 judge 内部做，便于纯函数
    直接测）。实现统一在 ocr_poll.wait_for_ocr（含任务心跳/停止检查）。
    """
    return wait_for_ocr(logger, hwnd, judge, timeout_sec, interval, stop_check, ocr=_ocr)


def _wait_for_growth_window(main_hwnd: int, timeout_sec: float, stop_check=None) -> Optional[int]:
    """等「灵犀成长计划」窗口出现；超时/停止返回 None。"""
    end = time.time() + max(0.5, float(timeout_sec))
    while True:
        growth = find_growth_window(main_hwnd)
        if growth:
            return growth
        if stop_check and stop_check():
            return None
        if time.time() >= end:
            return None
        if not _sleep(0.5, stop_check):
            return None


def _close_window(logger: logging.Logger, hwnd: int, timeout_sec: float, stop_check=None) -> bool:
    """给窗口发 WM_CLOSE 并等它消失（隐藏/销毁都算）；失败只告警返回 False。"""
    import win32con
    import win32gui

    try:
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    except Exception as exc:  # noqa: BLE001 - 关窗失败不能反过来把已成功的领取判失败
        logger.warning("[WPS灵犀] 发送 WM_CLOSE 失败: %s", exc)
        return False
    end = time.time() + max(0.5, float(timeout_sec))
    while time.time() < end:
        if stop_check and stop_check():
            return False
        try:
            if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd):
                return True
        except Exception:  # noqa: BLE001 - 查询窗口状态失败按已销毁处理（句柄失效即消失）
            return True
        if not _sleep(0.25, stop_check):
            return False
    return False


def _close_success_dialog(
    logger: logging.Logger,
    hwnd: int,
    rect,
    stop_check=None,
) -> bool:
    """点弹窗「知道了」并确认它消失；关不掉只告警，不把已到账的领取判失败。"""
    logger = logger or LOGGER
    deadline = time.time() + CLOSE_WAIT_SEC
    clicked = False
    while time.time() < deadline:
        if stop_check and stop_check():
            return False
        results = _ocr(logger, hwnd)
        if success_dialog_state(results, rect) != "success":
            return True
        button = ack_button_block(dialog_region_blocks(results, rect))
        point = button_click_point(button, ACK_BUTTON_TEXT) if button is not None else None
        if not point:
            if not _sleep(0.4, stop_check):
                return False
            continue
        _click(hwnd, *_to_local(rect, point))
        clicked = True
        logger.info("[WPS灵犀] 已点击成功弹窗「%s」 @ (%d, %d)", ACK_BUTTON_TEXT, point[0], point[1])
        if not _sleep(1.0, stop_check):
            return False
    if clicked:
        logger.warning("[WPS灵犀] 成功弹窗 %ds 内未消失（领取已确认，继续）", int(CLOSE_WAIT_SEC))
    return False


def _open_growth_page(
    logger: logging.Logger,
    hwnd: int,
    rect,
    budgeted,
    stop_check,
) -> Tuple[str, Optional[int]]:
    """主界面等轮播卡并点开成长计划窗口。

    返回 `(verdict, growth_hwnd)`：verdict ∈ opened / claimed / stopped / absent。
    轮播每 6s 切一张（登录奖励 / 成长计划 / 邀请），等卡预算 CARD_WAIT_SEC 覆盖
    一轮半；点中后等成长窗口 GROWTH_WINDOW_WAIT_SEC，没出来就继续下一轮。
    """
    deadline = time.time() + budgeted(MAIN_CARD_WAIT_SEC)
    while time.time() < deadline:
        if stop_check and stop_check():
            return "stopped", None
        growth = find_growth_window(hwnd)
        if growth:
            logger.info("[WPS灵犀] 发现已打开的「灵犀成长计划」窗口 HWND=%s，直接复用", growth)
            return "opened", growth
        blocks = main_card_region_blocks(_ocr(logger, hwnd), rect)
        state, block = main_card_state(blocks)
        if state == "login_claimed":
            logger.info("[WPS灵犀] 主界面卡片显示「已领取」，今日已领（幂等通过）")
            return "claimed", None
        if state in ("login_claimable", "growth_open"):
            button_text = LOGIN_CLAIM_BUTTON_TEXT if state == "login_claimable" else GROWTH_CARD_BUTTON_TEXT
            point = button_click_point(block, button_text)
            if point:
                _click(hwnd, *_to_local(rect, point))
                logger.info(
                    "[WPS灵犀] 已点击主界面卡片「%s」 @ (%d, %d) [块: %s]",
                    button_text,
                    point[0],
                    point[1],
                    str((block or {}).get("text"))[:48],
                )
                growth = _wait_for_growth_window(hwnd, budgeted(GROWTH_WINDOW_WAIT_SEC), stop_check)
                if growth:
                    logger.info("[WPS灵犀] 已打开「灵犀成长计划」窗口 HWND=%s", growth)
                    return "opened", growth
                logger.warning(
                    "[WPS灵犀] 已点「%s」%ds 内未出现「灵犀成长计划」窗口，继续等卡",
                    button_text,
                    int(GROWTH_WINDOW_WAIT_SEC),
                )
        if not _sleep(1.0, stop_check):
            return "stopped", None
    return "absent", None


def _growth_page_timeout_verdict(
    last_ocr: Sequence[dict],
    rect,
    wait_sec: float,
    reopen_attempts: int,
) -> Tuple[bool, str, bool]:
    """成长页等满预算仍无状态时的失败消息与空白标记。"""
    if growth_page_is_blank(last_ocr, rect):
        reopen_note = f"，已重开 {reopen_attempts} 次" if reopen_attempts else ""
        return False, (
            f"「灵犀成长计划」页 {int(wait_sec)}s 内未见「每日登录奖励」"
            f"可领/已领状态（窗口正文仍为空白未加载{reopen_note}）"
        ), True
    return False, (
        f"「灵犀成长计划」页 {int(wait_sec)}s 内未见「每日登录奖励」"
        "可领/已领状态（未登录/页面未加载/活动下线都可能）"
    ), False


def _claim_on_growth_detail(
    logger: logging.Logger,
    hwnd: int,
    budgeted,
    stop_check,
    *,
    reopen_attempts: int = 0,
) -> Tuple[bool, str, bool]:
    """在「灵犀成长计划」窗口里判状态 → 点「立即领取」→ 核验 → 点「知道了」。

    返回 `(ok, msg, still_blank)`：`still_blank=True` 表示等满本轮预算后窗口
    正文区仍无任何 OCR 文字（仅标题栏或全空），供 `claim_daily` 决定是否重开。
    """
    rect = _window_rect(hwnd)
    if not rect:
        return False, "未找到「灵犀成长计划」窗口", False
    visible, reason = _ensure_visible(hwnd)
    if not visible:
        return False, reason, False

    last_ocr: List[dict] = []
    wait_sec = budgeted(GROWTH_PAGE_WAIT_SEC)

    def _judge(ocr_results):
        nonlocal last_ocr
        last_ocr = list(ocr_results or [])
        if not ocr_results:
            return None
        if success_dialog_state(ocr_results, rect) == "success":
            return "dialog", None
        state, button = growth_card_state(growth_card_region_blocks(ocr_results, rect))
        if state == "claimed":
            return "claimed", None
        if state == "claimable":
            return "claimable", button
        return None

    found = _wait_for(logger, hwnd, _judge, wait_sec, 1.0, stop_check)
    if stop_check and stop_check():
        return False, "用户请求停止", False
    if not found:
        return _growth_page_timeout_verdict(last_ocr, rect, wait_sec, reopen_attempts)
    state, button = found
    if state == "claimed":
        logger.info("[WPS灵犀] 成长计划页显示「今日已领」，今日已领（幂等通过）")
        return True, "成长计划页显示「今日已领」，今日已领", False
    if state == "dialog":
        closed = _close_success_dialog(logger, hwnd, rect, stop_check)
        logger.info("[WPS灵犀] 发现上次遗留的「奖励已到账」弹窗，已按今日已领处理（关闭=%s）", closed)
        return True, "发现「奖励已到账」弹窗（视为今日已领）", False

    point = button_click_point(button, GROWTH_CLAIM_BUTTON_TEXT)
    if not point:
        return False, "「立即领取」块缺少 center 坐标，无法换算点击点", False
    _click(hwnd, *_to_local(rect, point))
    logger.info(
        "[WPS灵犀] 已点击「%s」 @ (%d, %d) [块: %s]",
        GROWTH_CLAIM_BUTTON_TEXT,
        point[0],
        point[1],
        str((button or {}).get("text"))[:48],
    )

    def _verify(ocr_results):
        if not ocr_results:
            return None
        if success_dialog_state(ocr_results, rect) == "success":
            return "dialog"
        cstate, _ = growth_card_state(growth_card_region_blocks(ocr_results, rect))
        return "claimed" if cstate == "claimed" else None

    verdict = _wait_for(logger, hwnd, _verify, budgeted(VERIFY_POLL_SEC), 1.0, stop_check)
    if stop_check and stop_check():
        return False, "用户请求停止", False
    if verdict == "dialog":
        closed = _close_success_dialog(logger, hwnd, rect, stop_check)
        msg = "领取成功（已看到「奖励已到账 / 每日登录奖励已领取」弹窗）"
        if not closed:
            msg += "，但「知道了」弹窗未能关闭"
        logger.info("[WPS灵犀] 领取核验通过: %s", msg)
        return True, msg, False
    if verdict == "claimed":
        msg = "点击后卡片变为「今日已领」"
        logger.info("[WPS灵犀] 领取核验通过: %s", msg)
        return True, msg, False
    return False, "点击「立即领取」后未见「奖励已到账」弹窗或「今日已领」态", False


def _claim_on_growth(
    logger: logging.Logger,
    hwnd: int,
    budgeted,
    stop_check,
) -> Tuple[bool, str]:
    """兼容封装：在「灵犀成长计划」窗口里执行领取并返回 `(ok, msg)`。"""
    ok, msg, _still_blank = _claim_on_growth_detail(logger, hwnd, budgeted, stop_check)
    return ok, msg


def claim_daily(
    logger: logging.Logger,
    hwnd: int,
    scales=None,
    confidences=None,
    timeout_sec: int = 120,
    stop_check=None,
) -> Tuple[bool, str]:
    """主界面轮播卡 → 打开「灵犀成长计划」→ 领每日登录奖励 → 核验成功弹窗 → 关窗。

    契约：成功 (True, 说明)；失败 (False, 原因)。全程尊重 stop_check，且共享
    timeout_sec 总预算（分相等待按剩余预算封顶）。幂等：主界面卡片显示「已领取」
    或成长计划页显示「今日已领」/ 上次遗留成功弹窗都按今日已领通过；轮播卡与
    成长页都等不到状态时 fail-closed（卡片有独立 ×，缺席不能证明已领）。
    本轮打开的成长计划窗等满预算仍空白未加载且剩余预算充足时，关窗重开重试一次。
    """
    logger = logger or LOGGER
    del scales, confidences
    rect = _window_rect(hwnd)
    if not rect:
        return False, "未找到 WPS 灵犀主窗口"
    _deadline, budgeted, stopped = claim_budget(timeout_sec, stop_check)
    visible, reason = _ensure_visible(hwnd)
    if not visible:
        return False, reason

    growth_hwnd = find_growth_window(hwnd)
    opened_by_run = False
    if growth_hwnd:
        logger.info("[WPS灵犀] 发现已打开的「灵犀成长计划」窗口 HWND=%s，直接复用", growth_hwnd)
    else:
        verdict, growth_hwnd = _open_growth_page(logger, hwnd, rect, budgeted, stop_check)
        if verdict == "stopped" or stopped():
            return False, "用户请求停止"
        if verdict == "claimed":
            return True, "主界面卡片显示「已领取」，今日已领"
        if verdict != "opened" or not growth_hwnd:
            return False, (
                f"主界面左下角 {int(MAIN_CARD_WAIT_SEC)}s 内未找到「每日登录领奖励」卡片"
                "（可能被 × 关掉/未登录/活动下线/轮播未轮到）"
            )
        opened_by_run = True

    ok = False
    msg = ""
    for attempt in range(GROWTH_BLANK_REOPEN_MAX + 1):
        ok, msg, still_blank = _claim_on_growth_detail(
            logger, growth_hwnd, budgeted, stop_check, reopen_attempts=attempt
        )
        if ok or stopped() or not still_blank or not opened_by_run:
            break
        if attempt >= GROWTH_BLANK_REOPEN_MAX:
            break
        if budgeted(GROWTH_PAGE_WAIT_SEC) < GROWTH_REOPEN_MIN_REMAINING_SEC:
            logger.info("[WPS灵犀] 成长计划页仍为空白，但剩余预算不足 %.0fs，不再重开", GROWTH_REOPEN_MIN_REMAINING_SEC)
            break
        logger.warning(
            "[WPS灵犀] 「灵犀成长计划」窗口仍为空白未加载，关闭并重新打开重试 (%d/%d)",
            attempt + 1,
            GROWTH_BLANK_REOPEN_MAX,
        )
        if not _close_window(logger, growth_hwnd, GROWTH_CLOSE_WAIT_SEC, stop_check):
            logger.warning("[WPS灵犀] 关闭空白「灵犀成长计划」窗口失败，放弃重开 HWND=%s", growth_hwnd)
            break
        visible, reason = _ensure_visible(hwnd)
        if not visible:
            msg = reason
            break
        verdict, reopened_hwnd = _open_growth_page(logger, hwnd, rect, budgeted, stop_check)
        if verdict == "stopped" or stopped():
            return False, "用户请求停止"
        if verdict == "claimed":
            return True, "主界面卡片显示「已领取」，今日已领"
        if verdict != "opened" or not reopened_hwnd:
            return False, (
                f"「灵犀成长计划」页空白重开失败（主界面 {int(MAIN_CARD_WAIT_SEC)}s "
                "内未找到轮播卡或窗口未弹出）"
            )
        growth_hwnd = reopened_hwnd
    if ok and opened_by_run:
        closed = _close_window(logger, growth_hwnd, GROWTH_CLOSE_WAIT_SEC, stop_check)
        if closed:
            logger.info("[WPS灵犀] 已关闭本次打开的「灵犀成长计划」窗口 HWND=%s", growth_hwnd)
        else:
            logger.warning("[WPS灵犀] 收尾关闭「灵犀成长计划」窗口失败（领取已成功，继续）HWND=%s", growth_hwnd)
    return ok, msg
