"""百度搭子每日签到（2026-11-26）。

兼容两代 UI：
- 旧版首页直接显示「双端签到积分+500」卡片与「立即签到」按钮；
- 1.0.97 新版首页取消卡片，入口变为左下角礼盒 → 账户菜单「可用积分」
  → 积分页签到卡片。

首页/积分页都可能弹出「项目功能上新」公告弹窗（服务端下发，无已读标记），
模态遮罩会把落在弹窗外的点击全部吞掉（2026-11-27 #514 实锤），因此所有
判页/核验循环都带弹窗检测：见到就先关再继续。

所有点击都有独立页面/状态校验：礼盒点完必须看到「可用积分」，积分页点完
必须看到「立即签到」或已签到文案；「立即签到」点完只认「今日已签到 / 已签到 /
签到成功 / 明日再来」。拿不到明确已签到证据一律失败，不把“点过了”当成功。

客户端自身的更新下载浮层（「正在下载更新...v1.0.101」+ 进度条 + 「最小化」，
2026-12-07 #694 实锤）：它带全屏半透明遮罩，整页压灰、签到点击原样被吞，
且不像「项目功能上新」那样有明确标题可判。处理顺序是「先收起来，再不行就跳过」——
最小化能收起（浮层本身就是最小化按钮）；当帧没认到「最小化」时，浮层也可能只是
下载中的瞬时态（2026-12-19 实锤：1.0.103 下载完成就自行收起，OCR 只抓到标题+进度），
先轮询等它自行消失，仍不消失才按 `CLIENT_UPDATING_SKIP` 出口交给上层记 skipped
（不记失败、不重试），绝不把「客户端自己在下 773MB 更新」写成签到失败。
"""

from __future__ import annotations

import logging
import time
from typing import Optional, Sequence, Tuple

from .ocr_poll import claim_budget, wait_for_ocr
from .ocr_text import normalize_ocr_text as _norm_text
from .skip_signals import CLIENT_UPDATING_SKIP
from .window_ops import (
    click_window_local as _click,
    ensure_visible,
    ocr_window as _ocr,
    to_local as _to_local,
    window_rect as _window_rect,
)


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

LOGGER = logging.getLogger("GameAutomation")

CLAIM_BUTTON_TEXT = "立即签到"
# 2026-11-30：搭子 1.0.99 实包（app.asar）里的成功态按钮是「今日已签（3s）」
# 倒计时（卡片 3 秒后自动收起），不是「今日已签到」——旧文案表只认「已签到」，
# 命中不了真实成功态。
CLAIMED_TEXTS = ("今日已签到", "今日已签", "已签到", "签到成功", "明日再来")
# 服务端拒绝 / 前端兜底错误提示（卡片保留、按钮回到「立即签到」）——见到就
# 把真实原因写进失败文案，别再只报「未出现已签到文案」。
SIGNIN_ERROR_TEXTS = (
    "签到失败", "稍后重试", "登录失效", "请先登录", "请重新登录",
    "已经签到", "已签到过", "网络异常", "请求失败",
)
POINTS_ENTRY_TEXT = "可用积分"
SIGNIN_PAGE_TEXTS = ("积分账单", "赠送积分", "每日签到", "快来签到领积分啦")

# 「项目功能上新」公告弹窗（2026-11-27 #514 实锤）：首页中央模态卡 + 全屏遮罩，
# 服务端下发、本地无已读标记，每次启动都可能再弹（同 MiniMax 更新公告的形态）。
# 遮罩在弹窗外挡着时，「立即签到」明明 OCR 命中（conf 1.00）点击却被遮罩吞掉
# ——当帧点完 25 秒核验等不到已签到文案直接判死。必须先关弹窗再签到。
#   - 标题「项目功能上新」在首页/积分页正常界面均不出现，可当弹窗独占特征；
#   - × 字形 OCR 置信度低（当帧 0.67），只能当候选位；同屏左侧签到卡自己
#     也有一个关闭 X（conf 0.92）——X 候选必须限定在标题右上方向，否则会
#     把签到卡关掉。
ANNOUNCE_TITLE_TEXT = "项目功能上新"
ANNOUNCE_GLYPHS = ("×", "x", "X", "✕", "ⅹ", "Ⅹ")

# ── 客户端更新下载浮层（2026-12-07 #694 实锤）────────────────────────────
# 搭子自己拉新版本时，在窗口中部浮一张卡片：标题「正在下载更新...v1.0.101」、
# 进度「363.53 / 773.46 MB」、「剩余28秒」、右下角「最小化」，再罩一层全屏
# 半透明遮罩（当帧左侧栏平均亮度 143.6 / 正常帧 237.9，纯白像素 0% / 91%）。
#
# 与公告弹窗的区别：没有模态标题可当独占特征，遮罩也没有「点空白关闭」的
# 约定；唯一稳定抓手是这三条文案。用「任意两条同时在场」而不是「任一条
# 命中」——「剩余」「最小化」这类词在正常业务界面（任务倒计时、窗口按钮）
# 也会出现，单条命中会把正常页判成更新中而误跳过整个签到。
UPDATE_TITLE_TEXTS = ("正在下载更新", "正在下载新版本", "正在更新")
UPDATE_PROGRESS_TEXTS = ("剩余", "/ ")          # 「363.53 / 773.46 MB」
UPDATE_MINIMIZE_TEXT = "最小化"

# 收起浮层后的复核窗口：点「最小化」到遮罩淡出要一点时间，太短会误判没收起
# 而白走「跳过」分支（跳过会让当天不签到，代价比多等两秒大）。
UPDATE_DISMISS_WAIT_SEC = 3.0

# 当帧认不到「最小化」时的自行消失等待窗口（2026-12-19）。新版客户端检测到
# 更新后是「先下载、下完自动收起浮层」，下载中的帧经常只有标题+进度、没有按钮：
# 12-09/12-11/12-16/12-17 的浮层都在 1~3 秒后自行消失，旧逻辑当帧判死白丢当天
# 签到；12-19 的 1.0.103 冷下载用了 12 秒（10 秒仍可能赶不上，交给 20 分钟补跑）。
# 轮询间隔沿用收起复核的 0.4s，避免把「下完收起」的一瞬拖成整秒。
UPDATE_TRANSIENT_WAIT_SEC = 10.0
UPDATE_POLL_SEC = 0.4

MENU_WAIT_SEC = 10.0
POINTS_PAGE_WAIT_SEC = 20.0
VERIFY_POLL_SEC = 25.0
POLL_SEC = 1.0
GIFT_X_LOCAL = 295
GIFT_BOTTOM_INSET = 40


def find_block(results: Sequence[dict], keyword: str, *, exact: bool = False) -> Optional[dict]:
    """找 OCR 文字块；exact=True 时只接受归一化后完全相等。"""
    target = _norm_text(keyword)
    for item in results or []:
        text = _norm_text((item or {}).get("text"))
        if text and ((text == target) if exact else (target in text)):
            return item
    return None


def claim_button_block(results: Sequence[dict]) -> Optional[dict]:
    """只认独立「立即签到」按钮，避免命中宣传语「快来签到领积分啦」。"""
    return find_block(results, CLAIM_BUTTON_TEXT, exact=True)


def points_entry_block(results: Sequence[dict]) -> Optional[dict]:
    """账户菜单里的「可用积分 1,100 >」入口，允许 OCR 并块。"""
    return find_block(results, POINTS_ENTRY_TEXT)


def claimed_text(results: Sequence[dict]) -> Optional[str]:
    """返回已签到证据文案；已签到判定必须先于可领取判定。"""
    for item in results or []:
        text = str((item or {}).get("text") or "").strip()
        normalized = _norm_text(text)
        if normalized and any(_norm_text(keyword) in normalized for keyword in CLAIMED_TEXTS):
            return text
    return None


def signin_error_text(results: Sequence[dict]) -> Optional[str]:
    """服务端/前端签到失败提示（卡片保留时的 toast），用于把真实原因带回上层。"""
    for item in results or []:
        text = str((item or {}).get("text") or "").strip()
        normalized = _norm_text(text)
        if normalized and any(_norm_text(keyword) in normalized for keyword in SIGNIN_ERROR_TEXTS):
            return text
    return None


def signin_page_visible(results: Sequence[dict]) -> bool:
    """积分页专属内容，用于区分“菜单还开着”与“已经进入积分页”。"""
    return any(find_block(results, text) is not None for text in SIGNIN_PAGE_TEXTS)


def announce_title_block(results: Sequence[dict]) -> Optional[dict]:
    """「项目功能上新」公告弹窗标题；首页/积分页正常界面均无此文案。"""
    return find_block(results, ANNOUNCE_TITLE_TEXT)


def update_overlay_present(results: Sequence[dict]) -> bool:
    """客户端更新下载浮层是否在场（「任意两条特征同时命中」口径）。

    为什么不用单条命中：`UPDATE_PROGRESS_TEXTS` 里的「剩余」在任务倒计时
    界面也会出现、「最小化」是任何窗口都有的按钮。单条命中会把正常页误判
    成更新中而直接跳过签到——代价是当天真的没签，比漏判大得多。因此要求
    至少两类特征同时在帧内：标题 + (进度 或 最小化) 才算。
    """
    hits = 0
    for group in (UPDATE_TITLE_TEXTS, UPDATE_PROGRESS_TEXTS, (UPDATE_MINIMIZE_TEXT,)):
        if any(find_block(results, keyword) is not None for keyword in group):
            hits += 1
    return hits >= 2


def update_minimize_point(results: Sequence[dict]) -> Optional[Tuple[int, int]]:
    """更新浮层「最小化」按钮的屏幕坐标。

    只用精确的「最小化」文字块：界面右上角的窗口最小化按钮通常是纯图标、
    OCR 未必出字；即便同帧出现两个「最小化」，其余候选要求位于浮层标题
    下方（更新卡片里按钮在标题/进度条之下），据此挑与更新标题垂直距离
    最近的那个，避免误点窗口按钮把整个搭子最小化。
    """
    candidates = []
    for item in results or []:
        if _norm_text((item or {}).get("text")) != _norm_text(UPDATE_MINIMIZE_TEXT):
            continue
        center = (item or {}).get("center")
        if not center or len(center) < 2:
            continue
        candidates.append((int(center[0]), int(center[1])))
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    title = None
    for keyword in UPDATE_TITLE_TEXTS:
        title = find_block(results, keyword)
        if title:
            break
    if title and title.get("center"):
        ty = int(title["center"][1])
        # 浮层内按钮在标题下方（y 更大）；窗口按钮在标题上方，用距离取最近
        below = [c for c in candidates if c[1] >= ty]
        pool = below or candidates
        return min(pool, key=lambda c: abs(c[1] - ty))
    return min(candidates, key=lambda c: c[0])


def _wait_update_overlay_gone(logger, hwnd, wait_sec: Optional[float] = None) -> bool:
    """轮询等待更新浮层自行消失（下载完成后客户端会收起）；返回是否已消失。

    `wait_sec` 默认取 `UPDATE_TRANSIENT_WAIT_SEC`。调用方只在「当帧没有
    『最小化』按钮」时进来：此时浮层可能是下载中的瞬时态，也可能是已经进入
    安装阶段（不会自行消失，等满窗口后仍返回 False，由上层按更新中跳过）。
    """
    wait_sec = UPDATE_TRANSIENT_WAIT_SEC if wait_sec is None else wait_sec
    end = time.time() + wait_sec
    while time.time() < end:
        time.sleep(UPDATE_POLL_SEC)
        if not update_overlay_present(_ocr(logger, hwnd)):
            return True
    return False


def _dismiss_update_overlay(logger, hwnd, rect, results) -> bool:
    """点「最小化」收起更新下载浮层；复核浮层消失才算收起。

    返回 True 表示浮层已消失（可以继续签到），False 表示收不起（调用方按
    「客户端更新中」跳过）。收不起的典型场景是更新已进入安装阶段——此时
    最小化按钮失效、遮罩仍在，任何点击都不会被业务界面接收。
    当帧没有「最小化」按钮时先等 `UPDATE_TRANSIENT_WAIT_SEC` 看它是否自行
    消失（下载完成会收起），避免把只持续几秒的下载浮层当成安装阶段跳过。
    """
    point = update_minimize_point(results)
    if not point:
        logger.warning(
            "[DuMate] 检测到更新下载浮层，但未找到「最小化」按钮，先等 %.0f 秒看是否自行收起",
            UPDATE_TRANSIENT_WAIT_SEC,
        )
        if _wait_update_overlay_gone(logger, hwnd):
            logger.info("[DuMate] 更新浮层已自行消失（下载完成），继续签到")
            return True
        logger.warning(
            "[DuMate] 更新浮层 %.0f 秒内未消失（更新仍在下载/安装），按「客户端更新中」跳过",
            UPDATE_TRANSIENT_WAIT_SEC,
        )
        return False
    lx, ly = _to_local(rect, point)
    if not _click(hwnd, lx, ly):
        logger.warning("[DuMate] 更新浮层「最小化」点击被前台防护闸拦截")
        return False
    logger.info("[DuMate] 已点击更新浮层「最小化」@ (%d, %d)，等待遮罩收起", point[0], point[1])
    end = time.time() + UPDATE_DISMISS_WAIT_SEC
    while time.time() < end:
        time.sleep(UPDATE_POLL_SEC)
        if not update_overlay_present(_ocr(logger, hwnd)):
            logger.info("[DuMate] 更新浮层已收起，继续签到")
            return True
    logger.warning(
        "[DuMate] 更新浮层收起失败（可能是更新已进入安装阶段），按「客户端更新中」跳过"
    )
    return False



def claim_click_point(block: dict) -> Optional[Tuple[int, int]]:
    center = (block or {}).get("center")
    if not center or len(center) < 2:
        return None
    return int(center[0]), int(center[1])


def gift_local_point(rect) -> Optional[Tuple[int, int]]:
    """新版首页左下角礼盒的窗口局部坐标。

    1.0.97 实机截图 1936×1048：礼盒中心约 (295,1008)。左侧栏是固定宽度，
    横坐标不随窗口宽度缩放；纵坐标锚定底边。它是导航入口而非购买坐标，点完必须
    以「可用积分」菜单出现作为硬校验。
    """
    if not rect:
        return None
    _left, _top, _width, height = rect
    if height <= 0:
        return None
    return GIFT_X_LOCAL, max(1, int(height) - GIFT_BOTTOM_INSET)


# ── 真机交互层（pytest 全部打桩，绝不真动鼠标）────────────────────────
# 窗口矩形 / 点击 / OCR 统一走 window_ops（别名导入，保持模块级打桩点）。


def _ensure_visible(hwnd: int) -> Tuple[bool, str]:
    """前台化 + 遮挡复核；label 保留「搭子窗口」，便于按窗口名在日志里分辨。"""
    return ensure_visible(hwnd, label="搭子窗口")


def _dismiss_announce_popup(logger, hwnd, rect, results) -> bool:
    """关闭「项目功能上新」公告弹窗：逐候选位点 × → ESC 兜底，每步复核。

    调用方先用 announce_title_block 确认弹窗在场再进这里。× 候选限定在
    标题右上方向（水平不小于标题中心、垂直不高于标题中心 +60px 容差），
    排除同屏左侧签到卡自己的关闭 X——点错会把签到卡关掉。每次点击后
    重 OCR 复核标题消失才算关掉；× 全无效时 ESC 收尾（模态卡多数支持）。
    返回 True 表示弹窗已确认消失，False 表示没关掉（调用方继续原流程，
    失败取证会留下现场）。
    """
    title = announce_title_block(results)
    if not title:
        return False
    logger.warning("[DuMate] 检测到「%s」公告弹窗，先关掉再签到", ANNOUNCE_TITLE_TEXT)
    title_center = title.get("center") or (0, 0)
    glyphs = {_norm_text(g) for g in ANNOUNCE_GLYPHS}
    candidates = []
    for item in results or []:
        if _norm_text((item or {}).get("text")) not in glyphs:
            continue
        center = (item or {}).get("center")
        if not center:
            continue
        if center[0] >= title_center[0] and center[1] <= title_center[1] + 60:
            candidates.append((int(center[0]), int(center[1])))
    for sx, sy in candidates:
        lx, ly = _to_local(rect, (sx, sy))
        if not _click(hwnd, lx, ly):
            logger.debug("[DuMate] 点公告弹窗 ×(%d,%d) 被防护闸拦下", sx, sy)
            continue
        logger.info("[DuMate] 已点击公告弹窗 × @ (%d, %d)", sx, sy)
        time.sleep(1.0)
        if not announce_title_block(_ocr(logger, hwnd)):
            logger.info("[DuMate] 公告弹窗已关闭（×）")
            return True
    try:
        import pyautogui

        from .foreground_flow_runner import _focus_window

        _focus_window(hwnd)
        time.sleep(0.4)
        pyautogui.press("escape")
        time.sleep(1.0)
    except Exception as exc:
        logger.debug("[DuMate] ESC 关公告弹窗异常: %s", exc)
    if not announce_title_block(_ocr(logger, hwnd)):
        logger.info("[DuMate] 公告弹窗已关闭（ESC）")
        return True
    logger.warning("[DuMate] 公告弹窗仍未关闭（×/ESC 均无效）")
    return False


def _wait_for(logger, hwnd, judge, timeout_sec, stop_check=None):
    """轮询 OCR 直到 judge(results) 返回非 None；间隔取模块常量 POLL_SEC。"""
    return wait_for_ocr(logger, hwnd, judge, timeout_sec, POLL_SEC, stop_check, ocr=_ocr)


_ANNOUNCE_BLOCKED = object()  # verify 哨兵：核验帧里见到公告弹窗（点击被遮罩吞了）
_UPDATE_OVERLAY_BLOCKED = object()  # verify 哨兵：见到更新浮层且已收起（需重点一次）


class _ClientUpdating:
    """verify 判据：更新浮层收不起 → 按「客户端更新中」跳过，不记失败。"""


class _SigninRejected:
    """verify 判据：核验帧里看到服务端/前端签到失败提示（toast）。"""

    def __init__(self, message: str) -> None:
        self.message = message


def _log_screen_texts(logger, hwnd) -> None:
    """失败时把当前页文字打进日志，便于定位服务端拒绝原因/卡在哪个状态。"""
    try:
        texts = [
            str(item.get("text") or "").strip()
            for item in _ocr(logger, hwnd)
            if str(item.get("text") or "").strip()
        ]
    except Exception as exc:  # noqa: BLE001 - 诊断日志失败不影响主判定
        logger.debug("[DuMate] 失败取证 OCR 异常: %s", exc)
        return
    logger.warning("[DuMate] 签到失败时页面文字: %s", " | ".join(texts)[:1200])


_MAX_CLAIM_CLICKS = 2  # 首点 + 遮罩（公告弹窗/更新浮层）挡掉后的重点


def _click_claim_and_verify(logger, hwnd, rect, deadline, stop_check=None) -> Tuple[bool, str]:
    """点「立即签到」并核验出已签到证据；遮罩挡掉时最多重点一次。

    返回 (ok, 说明)。三条出口必须分清，别混成"签到失败"：
    - True：页面出现「今日已签到/今日已签/已签到/签到成功/明日再来」；
    - False + `CLIENT_UPDATING_SKIP`：客户端在下载更新、浮层收不起（外部原因，
      上层记 skipped，不写失败取证、不重试）；
    - False + 具体原因：真的没签上（没按钮/被防护闸拦/服务端拒绝/点后无证据）。
    """
    results = _ocr(logger, hwnd)
    already = claimed_text(results)
    if already:
        return True, f"页面显示「{already}」"

    def verify_judge(ocr_results):
        evidence = claimed_text(ocr_results)
        if evidence:
            return evidence
        if update_overlay_present(ocr_results):
            # 点击后（或在核验途中）客户端开始下更新：遮罩会吞掉后续所有点击。
            # 先尝试收起；收不起就立刻改判跳过，别把 25 秒核验白等满后
            # 记成「签到失败」——这不是签到失败（2026-12-07 #694）。
            logger.warning("[DuMate] 核验途中出现更新下载浮层")
            if _dismiss_update_overlay(logger, hwnd, rect, ocr_results):
                return _UPDATE_OVERLAY_BLOCKED
            return _ClientUpdating()
        if announce_title_block(ocr_results):
            # 公告弹窗在场 = 刚才那次点击落在遮罩上没生效，关掉后哨兵返回，
            # 别把 25 秒核验白等满
            _dismiss_announce_popup(logger, hwnd, rect, ocr_results)
            return _ANNOUNCE_BLOCKED
        rejected = signin_error_text(ocr_results)
        if rejected:
            # 2026-11-30：卡片保留 + toast 报错 = 服务端拒绝（登录失效/已签过等），
            # 不再空等满 25s，把真实原因带回失败文案。
            return _SigninRejected(rejected)
        return None

    blocked_reason = ""
    for attempt in range(_MAX_CLAIM_CLICKS):
        if attempt:
            # 哨兵说明遮罩已撤，重扫一帧再点：此刻可能已是已签到态（首次点击
            # 虽被遮罩吞掉，但请求可能已发出）
            if not _sleep(0.8, stop_check):
                return (False, '用户请求停止')
            results = _ocr(logger, hwnd)
            already = claimed_text(results)
            if already:
                return True, f"页面显示「{already}」"
        button = claim_button_block(results)
        point = claim_click_point(button or {})
        if not point:
            return False, "未找到独立的「立即签到」按钮"
        lx, ly = _to_local(rect, point)
        if not _click(hwnd, lx, ly):
            return False, "「立即签到」点击被前台防护闸拦截"
        logger.info("[DuMate] %s点击「立即签到」@ (%d, %d)",
                    blocked_reason, point[0], point[1])

        remaining = max(1.0, deadline - time.time())
        evidence = _wait_for(logger, hwnd, verify_judge, min(VERIFY_POLL_SEC, remaining), stop_check)
        if isinstance(evidence, _ClientUpdating):
            _log_screen_texts(logger, hwnd)
            return False, CLIENT_UPDATING_SKIP
        if isinstance(evidence, _SigninRejected):
            logger.warning("[DuMate] 签到被拒绝: %s", evidence.message)
            _log_screen_texts(logger, hwnd)
            return False, f"签到失败（服务端提示：{evidence.message}）"
        if evidence is not None and evidence not in (_ANNOUNCE_BLOCKED, _UPDATE_OVERLAY_BLOCKED):
            logger.info("[DuMate] 签到核验通过: %s", evidence)
            return True, f"签到成功（页面显示「{evidence}」）"
        if stop_check and stop_check():
            return False, "用户请求停止"
        if evidence is _ANNOUNCE_BLOCKED:
            # 2026-11-27 #514：第一次点击被弹窗遮罩吞掉——弹窗已关，重点一次，
            # 别直接判死（2026-11-02 MiniMax 同形态实锤：点对了坐标也发不出请求）
            blocked_reason = "遮罩收起后重"
            continue
        if evidence is _UPDATE_OVERLAY_BLOCKED:
            blocked_reason = "更新浮层收起后重"
            continue
        # evidence is None：25 秒核验白等完、连遮罩都没有——不再重点
        break
    _log_screen_texts(logger, hwnd)
    return False, "点击「立即签到」后未出现已签到/签到成功文案"


def claim_daily(
    logger: logging.Logger,
    hwnd: int,
    scales=None,
    confidences=None,
    timeout_sec: int = 120,
    stop_check=None,
) -> Tuple[bool, str]:
    """旧首页卡片或新版礼盒→可用积分→积分页签到，返回 (ok, 说明)。"""
    logger = logger or LOGGER
    del scales, confidences
    rect = _window_rect(hwnd)
    if not rect:
        return False, "未找到百度搭子窗口"
    deadline, remaining, _ = claim_budget(timeout_sec, stop_check)

    visible, reason = _ensure_visible(hwnd)
    if not visible:
        return False, reason

    results = _ocr(logger, hwnd)
    # 更新下载浮层要先处理：它带全屏遮罩，签到按钮即便 OCR 命中（conf 1.00）
    # 点击也会被遮罩吞掉，白等满核验窗口后记一条"签到失败"（2026-12-07 #694）。
    # 收不起就走跳过出口——这是外部原因，不该记成签到失败、也不该重试。
    if update_overlay_present(results):
        if not _dismiss_update_overlay(logger, hwnd, rect, results):
            return False, CLIENT_UPDATING_SKIP
        if not _sleep(0.8, stop_check):
            return (False, '用户请求停止')
        results = _ocr(logger, hwnd)
    if announce_title_block(results):
        # 公告弹窗带全屏遮罩，不先关掉，后面礼盒/按钮的点击全会落在遮罩上
        if _dismiss_announce_popup(logger, hwnd, rect, results):
            if not _sleep(0.8, stop_check):
                return (False, '用户请求停止')
            results = _ocr(logger, hwnd)
    # 收起浮层/关掉弹窗后可能已是已签到态（点了被吞但服务端其实入账），先认一次
    if update_overlay_present(results):
        return False, CLIENT_UPDATING_SKIP
    already = claimed_text(results)
    if already:
        return True, f"今日已签到（页面显示「{already}」）"

    button = claim_button_block(results)
    if button is not None:
        return _click_claim_and_verify(logger, hwnd, rect, deadline, stop_check)

    points = points_entry_block(results)
    if points is None:
        gift = gift_local_point(rect)
        if not gift:
            return False, "无法计算新版首页礼盒入口坐标"
        if not _click(hwnd, gift[0], gift[1]):
            return False, "左下角礼盒点击被前台防护闸拦截"
        logger.info("[DuMate] 已点击左下角礼盒 @ 窗口局部 (%d, %d)", gift[0], gift[1])

        def menu_judge(ocr_results):
            if announce_title_block(ocr_results):
                # 弹窗可能在等菜单期间弹出，挡住「可用积分」入口——关掉后继续等
                _dismiss_announce_popup(logger, hwnd, rect, ocr_results)
                return None
            block = points_entry_block(ocr_results)
            return block.get("center") if block else None

        points_center = _wait_for(logger, hwnd, menu_judge, remaining(MENU_WAIT_SEC), stop_check)
        if not points_center:
            if stop_check and stop_check():
                return False, "用户请求停止"
            return False, "点击礼盒后未出现「可用积分」菜单入口"
        points = {"center": points_center, "text": POINTS_ENTRY_TEXT}
    else:
        logger.info("[DuMate] 账户菜单已打开，跳过礼盒点击")

    points_point = claim_click_point(points)
    if not points_point:
        return False, "「可用积分」入口缺少 center 坐标"
    lx, ly = _to_local(rect, points_point)
    if not _click(hwnd, lx, ly):
        return False, "「可用积分」点击被前台防护闸拦截"
    logger.info("[DuMate] 已点击「可用积分」@ (%d, %d)", points_point[0], points_point[1])

    def page_judge(ocr_results):
        if announce_title_block(ocr_results):
            # 公告弹窗可能延迟弹出并盖住积分页卡片，先关再判
            _dismiss_announce_popup(logger, hwnd, rect, ocr_results)
            return None
        already = claimed_text(ocr_results)
        if already:
            return ("claimed", already)
        button = claim_button_block(ocr_results)
        if button is not None:
            return ("claimable", None)
        if signin_page_visible(ocr_results):
            return ("page_without_button", None)
        return None

    state = _wait_for(logger, hwnd, page_judge, remaining(POINTS_PAGE_WAIT_SEC), stop_check)
    if stop_check and stop_check():
        return False, "用户请求停止"
    if not state:
        return False, "点击「可用积分」后未进入积分页或未找到签到卡片"
    if state[0] == "claimed":
        return True, f"今日已签到（页面显示「{state[1]}」）"
    if state[0] == "page_without_button":
        return False, "积分页已打开，但既无「立即签到」也无已签到文案"
    return _click_claim_and_verify(logger, hwnd, rect, deadline, stop_check)
