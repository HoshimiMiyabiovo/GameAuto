"""豆包工作（DoubaoWork）每日签到领取（2026-12-17 接入薅羊毛集合）。

任务事实（2026-12-17 用户截图 + 本机前端日志取证）
--------------------------------------------------
豆包工作（`<ProgramFiles>\\DoubaoWork\\DoubaoWork.exe`，进程 `DoubaoWork.exe`，
窗口标题固定后缀「豆包工作」）原先口径是「每天打开 5s 关闭即可」。2026-12-17
客户端新增每日签到卡片（左侧栏底部、用户头像正上方）：

  「今日签到领 200 额度」（「200」蓝色）
  「额度可用于完成工作任务」
  [立即签到]（蓝底白字通栏胶囊按钮，卡片内无关闭 ×）

状态机（本机 22:19:33 用户手动点击 + 应用前端日志实锤）：点「立即签到」后
416ms 前端事件 `sidebar_card_popup_action_result {buttonId:"checkin",
cardCode:"daily_signin", outcome:"exit"}` 落地，紧接
`sidebar_card_popup_emptied {cardCode:"daily_signin"}` —— 卡片被移出侧栏，
没有留在卡片上的「已签到」态。重复运行 / 用户已手动签到时卡片同样不在。

成败口径（fail-closed）
-----------------------
- 点击前：先认卡片锚点（「今日签到领」/「额度可用于完成工作任务」/「今日签到」），
  再认卡片正下方的「立即签到」按钮（相对纵距 sanity check，防 OCR 帧坐标系错位
  时照坐标点偏）；只认锚点 + 按钮同帧出现，避免点到页面别处的同名文字。
- 点击后必须出现下列证据之一才算成功：
    ① 卡片变已签到类文案（已签到/今日已签/明日再来/签到成功）；
    ② 卡片锚点与按钮一起从画面消失，且整帧 OCR 仍读得到主界面文字
       （新工作任务/豆包工作/发送消息或创建任务 等，排除整帧空/OCR 故障）；
    ③ 应用前端日志出现今日签到成功记录（见下）。
  都没有 → 失败，绝不把没签成记成成功。
- 等卡片窗口内始终没有卡片：今日前端日志已有签到成功记录 → 幂等通过
  （今日已签到，用户可能已手动签过）；日志也没有 → 失败（未登录/活动未下发/
  页面未加载/OCR 故障都可能让卡片缺席，不能直接假定今日已领——沿用 ASTUDIO
  2026-12-13 收紧口径）。

前端日志证据
------------
`%LOCALAPPDATA%\\DoubaoWork\\User Data\\sdk_storage\\log\\saman_frontend_*.log`
每行带 `[pid:thread:MMDD/HHMMSS.mmm:...]` 时间前缀。当天出现
`sidebar_card_popup_action_result` 且含 `"cardCode":"daily_signin"`、
`"buttonId":"checkin"`、`"outcome":"exit"` 即证明今日签到已点成功（2026-12-17
实机手动点击的唯一一条记录即此形态）。只读当天（mtime 今天）的日志文件。

UI 几何（2026-12-17 用户截图 1919×1031 实测 OCR）
------------------------------------------------
  标题「今日签到领 200 额度」     box [18,860,154,882] center (86,871)
  副标题「额度可用于完成工作任务」 box [16,882,154,902] center (85,892)
  按钮文字「立即签到」           box [82,920,142,942] center (112,931)
  蓝底按钮视觉范围约 [19,905,202,952]，点文字中心即命中按钮。
  锚点（标题）与按钮文字纵距 ≈ 60px ≈ 0.058×窗高；ANCHOR_BUTTON_MAX_GAP_FRAC=0.20
  留足缩放余量。卡片钉在左侧栏底部（窗口左下角），区域不做绝对比例门禁——
  OCR 命中文字即视为存在，位置只用于锚点/按钮的相对关系校验与候选排序。

2026-12-29 客户端 2.42.17 改版实测（10:45:23 标注图
`ocr_debug/ocr_match_DOUBAOWORK_s1_*_1798512322993.jpg`）：卡片换成新文案
「签到领 200 额度」+「天天来豆包，免费领额度」+ 右侧「立即签到」+ 右上角 ×，
标题/副标题/按钮不再纵向排成一列（按钮在卡片右侧，与文字块左右并列）；且卡片只
露面约 2.5s 就被关掉（10:45:25.22 帧还在、25.58 帧已消失，日志无点击）。同日
前端日志文件也换名成 `saman_2026.1229.0.log`/二进制 `.alaudalog`，旧
`saman_frontend_*.log` 不再更新、新文件明文里搜不到 daily_signin → 日志兜底
（`log_has_today_signin`）在新版本上实际失效，签到核验只能靠 OCR。
抢卡加速（2026-12-29）：flow 配置步骤1 `post_delay_sec=0`（不白等 1s）；窗口
已在前台时 Phase 0 先直接 OCR 当前帧（不等 `ensure_visible` 的 focus + 0.8s），
未命中/不在前台才走原慢路径；点击仍由 `_click_window_local` 的前台防护闸把关。

坐标系：OCR 结果的 `center` 是屏幕绝对坐标、`box` 是截图局部坐标（差区域原点）。

点击方式：`human_move=True`（人手缓动移鼠、停稳再按；2026-12-16 用户口径）。
"""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from .ocr_poll import claim_budget, wait_for_ocr
from .ocr_text import normalize_ocr_text as _norm_text
from .window_ops import (
    click_window_local as _click_window_local,
    ensure_visible as _ensure_visible,
    ocr_window as _ocr,
    to_local as _to_local,
    window_rect as _window_rect,
)

LOGGER = logging.getLogger("GameAutomation")

# 卡片锚点词：确认当时画面里那块是每日签到卡片。
# 旧版（2026-12-17 文案）：「今日签到领 200 额度」/ 副标题「额度可用于完成工作任务」/「今日签到」
# 新版（2026-12-29 实机改版，额度 200、标题去「今日」、副标题换文案）：
#   标题「签到领 200 额度」+ 副标题「天天来豆包，免费领额度」+ 右侧「立即签到」。
# 新旧两套都收录：只认卡片独有文案，且仍要求同帧下方出现「立即签到」块才算可领。
CARD_ANCHOR_TEXTS = (
    "今日签到领",
    "额度可用于完成工作任务",
    "今日签到",
    "签到领",
    "天天来豆包",
)
CLAIM_BUTTON_TEXT = "立即签到"
# 点击后的已签态候选（未实机观察到——实机点完卡片直接移出侧栏；首跑取证校准）。
CLAIMED_TEXTS = ("已签到", "今日已签", "明天再来", "明日再来", "签到成功")
# 主界面文字：卡片消失后用来确认这一帧仍是豆包工作主界面（排除整帧空/OCR 故障）。
MAIN_UI_TEXTS = ("新工作任务", "豆包工作", "发送消息或创建任务", "定时任务", "工作台")

# 锚点→按钮纵距上限（占窗口高比例）。实测 0.058h；0.20h 容纳窗口缩放与并块，
# 同时拦住 OCR 帧坐标系错位（整帧 Y 偏几十~上百像素）的坏帧。
ANCHOR_BUTTON_MAX_GAP_FRAC = 0.20
# 并块兜底：卡片标题/副标题/按钮被 OCR 并成一块时，按钮在卡片最底一行，
# 取「块底缘 - 内缩」≈ 按钮文字中心（按钮文字高约 22px，底边上缩半个字高）。
MERGED_BUTTON_INSET_BOTTOM = 12

# 点击后立即复核：仍可领且按钮现位与已点位偏差超过该阈值 → 认为点偏，按最新帧补点。
CLICK_MISALIGN_RETRY_PX = 40.0
CLICK_RETRY_MAX = 1

CARD_WAIT_SEC = 30.0     # 主界面出来后等签到卡片（侧栏卡片由服务端下发，冷启动可能滞后）
VERIFY_POLL_SEC = 20.0   # 点击后核验预算（实机 0.4s 卡片即被移出）
POLL_INTERVAL_SEC = 1.0

FRONTEND_LOG_GLOB = "saman_frontend_*.log"
# 前端日志里签到结果事件的特征子串（2026-12-17 用户手动点击实机记录）。
_LOG_SIGNIN_EVENT = "sidebar_card_popup_action_result"
_LOG_SIGNIN_CARD = '"cardCode":"daily_signin"'
_LOG_SIGNIN_BUTTON = '"buttonId":"checkin"'
_LOG_SIGNIN_OUTCOME = '"outcome":"exit"'
# 行首时间前缀形如 [33512:30048:1217/221934.179:INFO:FRONTEND(0)] → "1217" 为 MMDD。
_LOG_TIME_RE = re.compile(r":(\d{4})/\d{6}(?:\.\d+)?:")


def _anchor_blocks(results: Sequence[dict]) -> List[dict]:
    out: List[dict] = []
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text and any(marker in text for marker in CARD_ANCHOR_TEXTS):
            out.append(item)
    return out


def card_anchor_present(results: Sequence[dict]) -> bool:
    """画面里是否有「今日签到领 200 额度」卡片锚点词（纯函数）。"""
    return bool(_anchor_blocks(results))


def anchor_button_gap_frac(
    results: Sequence[dict], button: Optional[dict], rect=None
) -> Optional[float]:
    """锚点→按钮纵距占窗口高的比例（纯函数）；无锚点/无 rect/按钮不在锚点下方返回 None。"""
    if button is None or not rect:
        return None
    center = (button or {}).get("center")
    if not center or len(center) < 2:
        return None
    height = float((rect or (0, 0, 0, 0))[3] or 0)
    if height <= 0:
        return None
    by = float(center[1])
    gaps: List[float] = []
    for anc in _anchor_blocks(results):
        ac = (anc or {}).get("center")
        if not ac or len(ac) < 2:
            continue
        ay = float(ac[1])
        if by > ay:
            gaps.append((by - ay) / height)
    return min(gaps) if gaps else None


def claim_button_block(
    results: Sequence[dict], rect=None
) -> Optional[dict]:
    """选「立即签到」按钮块（纯函数）。

    优先级：
      1. 归一化后**恰为**「立即签到」的独立块，且位于某个卡片锚点正下方、
         纵距不超过 ANCHOR_BUTTON_MAX_GAP_FRAC（多个候选取离锚点最近的一块）；
      2. 并块兜底：块内同时含「立即签到」与卡片锚点词（OCR 把整张卡片并成一块）。
    没有卡片锚点词 → 一律不认（避免点到页面别处的同名文字）。
    """
    results = list(results or [])
    anchors = _anchor_blocks(results)
    exact = [item for item in results if _norm_text((item or {}).get("text")) == CLAIM_BUTTON_TEXT]
    if exact:
        if not anchors:
            return None
        best: Optional[dict] = None
        best_score: Optional[float] = None
        for btn in exact:
            bc = (btn or {}).get("center")
            if not bc or len(bc) < 2:
                continue
            gap = anchor_button_gap_frac(results, btn, rect)
            if gap is not None and gap > ANCHOR_BUTTON_MAX_GAP_FRAC:
                continue
            for anc in anchors:
                ac = (anc or {}).get("center")
                if not ac or len(ac) < 2:
                    continue
                dy = float(bc[1]) - float(ac[1])
                if dy <= 0:
                    continue
                score = dy + abs(float(bc[0]) - float(ac[0])) * 0.25
                if best_score is None or score < best_score:
                    best, best_score = btn, score
        return best
    for item in results:
        text = _norm_text((item or {}).get("text"))
        if (
            CLAIM_BUTTON_TEXT in text
            and any(marker in text for marker in CARD_ANCHOR_TEXTS)
        ):
            return item
    return None


def claim_click_point(block: dict) -> Optional[Tuple[int, int]]:
    """「立即签到」点击点（纯函数）：精确块取中心；并块按按钮通栏末行换算。

    坐标系坑（同 LINGXI/ASTUDIO/RACCOON）：`box` 是截图区域局部坐标、`center`
    是屏幕绝对坐标（差区域原点）——并块兜底只算「点击位相对块中心的偏移」再叠
    到 center 上，与原点无关：
        点击位 y = 块底缘 - MERGED_BUTTON_INSET_BOTTOM
    x 仍取块中心：按钮是通栏宽胶囊，块中心略偏左也在按钮面内。
    """
    center = (block or {}).get("center")
    if not center or len(center) < 2:
        return None
    cx, cy = int(center[0]), int(center[1])
    text = _norm_text((block or {}).get("text"))
    box = (block or {}).get("box")
    if text != CLAIM_BUTTON_TEXT and box and len(box) >= 4:
        y1, y2 = int(min(box[1], box[3])), int(max(box[1], box[3]))
        if (y2 - y1) > 2 * MERGED_BUTTON_INSET_BOTTOM:
            target_y = y2 - MERGED_BUTTON_INSET_BOTTOM
            cy = int(cy + target_y - (y1 + y2) / 2)
    return cx, cy


def card_state(results: Sequence[dict], rect=None) -> str:
    """卡片状态判定（纯函数）：claimable / claimed / absent。

    顺序：先认卡片锚点（没有锚点一律 absent，不把别处同名文字当这张卡）→
    再判已签类文字（先于 claimable：避免把已签态当可点态再点一次）→
    再判可点的「立即签到」块 → 其余 absent（卡片在但按钮没认出/距锚点异常）。
    """
    if not card_anchor_present(results):
        return "absent"
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text and any(keyword in text for keyword in CLAIMED_TEXTS):
            return "claimed"
    if claim_button_block(results, rect) is not None:
        return "claimable"
    return "absent"


def main_ui_present(results: Sequence[dict]) -> bool:
    """整帧 OCR 是否读到豆包工作主界面文字（纯函数，核验「卡片消失」时防全空帧）。"""
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text and any(marker in text for marker in MAIN_UI_TEXTS):
            return True
    return False


def _snapshot_texts(results: Sequence[dict], limit: int = 24) -> str:
    texts = [str((item or {}).get("text") or "").strip() for item in results or []]
    texts = [t for t in texts if t]
    if not texts:
        return "<OCR 空>"
    shown = texts[:limit]
    more = "" if len(texts) <= limit else f" …(+{len(texts) - limit})"
    return " / ".join(shown)[:400] + more


# ── 前端日志证据（纯函数 + 薄封装，回归套件直接测纯函数）──────────────────


def _frontend_log_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA", "") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "DoubaoWork" / "User Data" / "sdk_storage" / "log"


def _log_line_month_day(line: str) -> Optional[Tuple[int, int]]:
    m = _LOG_TIME_RE.search(line or "")
    if not m:
        return None
    mmdd = m.group(1)
    try:
        return int(mmdd[:2]), int(mmdd[2:])
    except ValueError:
        return None


def log_line_is_signin_result(line: str) -> bool:
    """一行前端日志是否是「每日签到点击成功」记录（纯函数）。"""
    line = line or ""
    return (
        _LOG_SIGNIN_EVENT in line
        and _LOG_SIGNIN_CARD in line
        and _LOG_SIGNIN_BUTTON in line
        and _LOG_SIGNIN_OUTCOME in line
    )


def log_text_has_signin_result(text: str, month: int, day: int) -> bool:
    """日志文本里是否有当天的每日签到成功记录（纯函数，按行时间前缀的月/日过滤）。"""
    for line in (text or "").splitlines():
        if not log_line_is_signin_result(line):
            continue
        if _log_line_month_day(line) == (int(month), int(day)):
            return True
    return False


def log_has_today_signin(now: Optional[float] = None, log_dir: Optional[Path] = None) -> bool:
    """豆包工作前端日志里今天是否已有每日签到成功记录。

    只读本地当天仍在写的 `saman_frontend_*.log`（mtime ≥ 今日 0 点），
    行内再按 MMDD 过滤一次（跨天未重启的进程可能继续写昨天的文件）。
    读不到目录/文件/编码失败一律返回 False（调用方按「无日志证据」处理）。
    """
    ts = time.time() if now is None else float(now)
    local = time.localtime(ts)
    month, day = local.tm_mon, local.tm_mday
    day_start = time.mktime((local.tm_year, local.tm_mon, local.tm_mday, 0, 0, 0, 0, 0, -1))
    directory = Path(log_dir) if log_dir is not None else _frontend_log_dir()
    try:
        if not directory.is_dir():
            return False
        candidates = sorted(directory.glob(FRONTEND_LOG_GLOB))
    except OSError:
        return False
    for path in candidates:
        try:
            if path.stat().st_mtime < day_start - 60:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if log_text_has_signin_result(text, month, day):
            return True
    return False


def _log_has_today_signin(logger: Optional[logging.Logger] = None) -> bool:
    try:
        return log_has_today_signin()
    except Exception:  # noqa: BLE001 - 日志证据读取失败按「无证据」处理，不打断主流程
        if logger is not None:
            logger.debug("[豆包工作] 读取前端日志失败", exc_info=True)
        return False


# ── 真机交互层（pytest 全部打桩，绝不真动鼠标）────────────────────────
# 窗口矩形 / 点击 / OCR / 前台化统一走 window_ops（别名导入，保持模块级打桩点）。


def _click(hwnd: int, lx: int, ly: int) -> bool:
    """豆包工作签到点击：固定 human_move=True（人手缓动移鼠 + 停稳再按）。"""
    return _click_window_local(hwnd, lx, ly, human_move=True)


def _window_is_foreground(hwnd: int) -> bool:
    """目标窗口是否已在前台（同 root owner 即算），供快路径判断能否直接信当前帧。"""
    if not hwnd:
        return False
    try:
        import win32gui

        fg = win32gui.GetForegroundWindow()
        if not fg:
            return False
        if fg == hwnd:
            return True
        return win32gui.GetAncestor(fg, 2) == win32gui.GetAncestor(hwnd, 2)
    except Exception:  # noqa: BLE001 - 查不到前台一律按非前台走慢路径
        return False


def _wait_for(
    logger: logging.Logger,
    hwnd: int,
    judge,
    timeout_sec: float,
    interval: float = POLL_INTERVAL_SEC,
    stop_check=None,
):
    """轮询 OCR 直到 judge(results) 返回非 None；超时返回 None。"""
    return wait_for_ocr(logger, hwnd, judge, timeout_sec, interval, stop_check, ocr=_ocr)


def claim_daily(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    scales=None,
    confidences=None,
    timeout_sec: int = 90,
    stop_check=None,
) -> Tuple[bool, str]:
    """等左侧栏底部签到卡片 → 点「立即签到」→ 核验卡片消失/已签/日志。

    契约：成功 (True, 说明)；失败 (False, 原因)。全程尊重 stop_check，且共享
    timeout_sec 总预算（分相等待按剩余预算封顶）。幂等：卡片已是已签文案，
    或卡片不在但今日前端日志已有签到成功记录 → 按今日已签通过；**卡片不在
    且日志无记录 → 失败**（不伪造幂等成功）。
    """
    logger = logger or LOGGER
    del scales, confidences
    rect = _window_rect(hwnd)
    if not rect:
        return False, "未找到豆包工作窗口"
    _deadline, budgeted, stopped = claim_budget(timeout_sec, stop_check)

    def _refresh():
        return _ocr(logger, hwnd)

    def _classify(frame):
        st = card_state(frame, rect)
        if st == "claimed":
            return ("claimed", None)
        if st == "claimable":
            return ("claimable", claim_button_block(frame, rect))
        return None

    # ── Phase 0 快路径（2026-12-29）：悬浮签到卡只露面约 2.5 秒，窗口已经在
    # 前台时先直接 OCR 当前帧（不等 ensure_visible 的 focus + 0.8s 停顿）；
    # 误遮挡时 _ocr 自带遮挡告警/拒绝，点击仍走 _click_window_local 的前台
    # 防护闸（目标不在前台/点属别的窗口一律拒点），不放松安全口径。
    initial = _refresh() if _window_is_foreground(hwnd) else []
    found = _classify(initial)

    # ── Phase 0 慢路径：卡片不在 / 窗口不在前台 → 前台化 + 遮挡复核后重抓一帧 ──
    if found is None:
        visible, reason = _ensure_visible(hwnd)
        if not visible:
            return False, reason
        initial = _refresh()
        found = _classify(initial)

    if found is None:
        # 卡片缺席：先看应用前端日志今天是否已有签到成功记录（用户可能已手动签）
        if _log_has_today_signin(logger):
            logger.info("[豆包工作] 未看到签到卡片，但应用日志显示今日已签到（幂等通过）")
            return True, "今日已签到（应用日志确认）"
        # 等卡片渲染（客户端冷启动 / 侧栏卡片下发延迟）
        last_frame: List[Sequence[dict]] = [initial]

        def card_judge(ocr_results):
            last_frame[0] = ocr_results
            return _classify(ocr_results)

        found = _wait_for(logger, hwnd, card_judge, budgeted(CARD_WAIT_SEC), POLL_INTERVAL_SEC, stop_check)
        if stopped():
            return False, "用户请求停止"
        if not found:
            if _log_has_today_signin(logger):
                logger.info("[豆包工作] 等卡片超时，但应用日志显示今日已签到（幂等通过）")
                return True, "今日已签到（应用日志确认）"
            frame = last_frame[0]
            if not frame:
                return False, "窗口 OCR 全空（引擎/窗口异常），无法确认豆包工作签到卡片状态"
            if card_anchor_present(frame):
                return False, (
                    f"等 {int(CARD_WAIT_SEC)}s 卡片锚点在，但认不出卡片正下方的「立即签到」按钮"
                    f"（或按钮距锚点异常）；当帧 OCR: {_snapshot_texts(frame)}"
                )
            return False, (
                f"{int(CARD_WAIT_SEC)}s 内未找到每日签到卡片（旧版「今日签到领 200 额度」/新版"
                f"「签到领 200 额度」），且今日应用日志无签到记录"
                f"（可能未登录/活动未下发/页面未加载，或卡片已自动关闭）；当帧 OCR: {_snapshot_texts(frame)}"
            )
    state, btn = found
    if state == "claimed":
        logger.info("[豆包工作] 卡片显示已签到，今日已签（幂等通过）")
        return True, "卡片显示已签到，今日已签"

    # ── Phase 2：点「立即签到」──
    point = claim_click_point(btn)
    if not point:
        return False, "「立即签到」块缺少 center 坐标，无法换算点击点"
    _click(hwnd, *_to_local(rect, point))
    clicked_point = point
    logger.info(
        "[豆包工作] 已点击「%s」 @ (%d, %d) [块: %s]",
        CLAIM_BUTTON_TEXT,
        point[0],
        point[1],
        str((btn or {}).get("text"))[:48],
    )

    # 点击后立即复核一帧：按钮仍可领且现位与已点位偏差过大 → 按最新帧补点一次。
    for _attempt in range(CLICK_RETRY_MAX):
        if stopped():
            return False, "用户请求停止"
        frame = _refresh()
        if card_state(frame, rect) != "claimable":
            break
        latest_btn = claim_button_block(frame, rect)
        latest_point = claim_click_point(latest_btn) if latest_btn else None
        if not latest_point:
            break
        drift = max(
            abs(latest_point[0] - clicked_point[0]),
            abs(latest_point[1] - clicked_point[1]),
        )
        if drift < CLICK_MISALIGN_RETRY_PX:
            break
        logger.warning(
            "[豆包工作] 复核发现按钮现位与已点位偏差 %dpx（疑似点偏），按最新帧补点",
            int(drift),
        )
        _click(hwnd, *_to_local(rect, latest_point))
        clicked_point = latest_point

    # ── Phase 3：核验（fail-closed）：已签态 / 卡片消失+主界面仍在 / 日志记录 ──
    def verify_judge(ocr_results):
        if not ocr_results:
            return None
        if card_state(ocr_results, rect) == "claimed":
            return "claimed"
        if (
            not card_anchor_present(ocr_results)
            and claim_button_block(ocr_results, rect) is None
            and main_ui_present(ocr_results)
        ):
            return "card_gone"
        return None

    verdict = _wait_for(logger, hwnd, verify_judge, budgeted(VERIFY_POLL_SEC), POLL_INTERVAL_SEC, stop_check)
    if stopped():
        return False, "用户请求停止"
    if verdict == "claimed":
        msg = "签到成功（点击后卡片变为已签到）"
        logger.info("[豆包工作] 签到核验通过: %s", msg)
        return True, msg
    if verdict == "card_gone":
        msg = "签到成功（已点击「立即签到」，签到卡片已消失）"
        logger.info("[豆包工作] 签到核验通过: %s", msg)
        return True, msg
    if _log_has_today_signin(logger):
        msg = "签到成功（应用日志确认今日签到记录）"
        logger.info("[豆包工作] 签到核验通过: %s", msg)
        return True, msg

    last = _refresh()
    detail = "签到卡片仍在（点击可能未命中或服务端未受理）" if card_anchor_present(last) else "未见签到成功证据"
    return False, f"点击「立即签到」后未成功：{detail}；当帧 OCR: {_snapshot_texts(last)}"
