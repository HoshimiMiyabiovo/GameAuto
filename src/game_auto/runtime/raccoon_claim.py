"""商汤小浣熊「每日积分领取」（2026-12-09 起，替换原「打开即关闭」口径）。

任务事实
--------
用户口径（2026-11-22）原本是「每天打开一次再关闭就行了」——奖励只认当天打开过
客户端，零点击。**2026-12-09 用户反馈「小浣熊的积分现在需要手动领取了」**，
并从客户端安装包（`F:\\Program Files\\商汤\\@raccoonoffice-desktop\\resources\\app.asar`）取证到
新的每日积分规则：

- 资源文案 `dailyClaimRule`：「每日积分需当天领取，领取后到账，有效期为 7 天。」
  `dailyGrantRule`：「每日积分每天 00:00 发放，默认当日 24:00 清零，当天登录后
  有效期延长至 7 天。」——打开客户端只是让积分**可领**，不再自动到账。
- 侧栏左下角卡片（用户截图实锤）：小浣熊头像 + 「今日积分待领取」+「**300**」+
  「今日 24:00 前领取 · 领取后可用 7 天」+ 胶囊按钮「**领取积分**」+ 右上角 ×。
  卡片只在 `daily_point_claim.enabled && status==="claimable"` 时渲染
  （`sidebar` 自动展开；用户点 × 会把当天 `business_date_timestamp` 写进
  localStorage `office:daily-claim:<账号>`，当天不再自动弹）。
- 点「领取积分」后的真实链路（同一份 asar 的 store + 弹窗组件）：
  1. `POST /api/web/points/v2/daily-claim/prepare` → `{claim_token, points}`；
  2. 立刻初始化**阿里云验证码**（`aliyunCaptcha-window-popup`，
     `mode:"popup"`、`slideStyle:{width:320,height:40}`，弹窗标题「安全验证」），
     由 SDK 弹滑块；
  3. 滑块回调拿 `captcha_param` → `POST /api/web/points/v2/daily-claim`
     → `{status:"claimed", granted_points, available_points}`；
  4. 卡片就地变成功态：「积分已到账」+ 到账积分 + 「可用至 …」+ 按钮
     「我知道了」。
- 失败文案（i18n `dailyClaim.errors`）：「验证失败，请重新验证。」/
  「验证服务暂不可用，请稍后重试。」/「本次领取凭证已失效，请重新领取。」/
  「该笔每日积分已领取，请查看积分明细。」/「积分领取处理中，请稍后重试…」/
  「领取失败，请稍后重试。」/「领取结果未确认…」/「领取信息加载失败，请重试。」

为什么不能全自动
----------------
第 2 步是**阿里云滑块安全验证**。本模块的边界是「点按钮 + 识别状态 + 交接人工」：
不实现、也不尝试绕过验证码。命中验证弹窗后按 `manual_verify_wait_sec` 给用户
一段时间自己拖滑块（期间只 OCR 轮询，不碰鼠标），拖完就按成功收尾；超时则
fail-closed 报「需人工完成安全验证」，**不把没领到记成成功**。

成败口径（fail-closed，无本地领取日志）
--------------------------------------
- 成功只认四种证据：卡片出现成功态（「积分已到账」/「我知道了」）、
  已领文案（「该笔每日积分已领取」）、处理中文案（「积分领取处理中」/
  「领取结果确认中」，服务端已受理）、或人工验证后上述证据迟到出现。
- 卡片完全不在（等 `card_wait_sec` 仍无锚点）→ **WARN + 幂等成功**：
  卡片只在可领时自动渲染，缺席基本等于今天已领或用户已手动关掉；这条出口
  也是「用户点 × 关掉卡片」时唯一的兜底（写文档说明，不再假装能区分）。
- 点了按钮却既无成功证据也无失败文案 → 失败（提示看 flow_failures 取证）。
  2026-12-09 实锤补充：点击帧坐标系错位会让点击落偏（按钮真实位置 Y 偏 153px），
  之后 20s 判定窗白等——两层防线：①点击前校验「锚点行→按钮」窗口内纵距占比
  （`ANCHOR_BUTTON_MAX_GAP_FRAC`，超限重抓一帧复核，仍异常就 fail-closed 不点）；
  ②点击后立即复核一帧，按钮仍 claimable 且与已点坐标偏差超过
  `CLICK_MISALIGN_RETRY_PX` 就按最新帧坐标补点（`CLICK_RETRY_MAX` 次内），
  不干等判定窗口。
- 命中验证弹窗且人工没在等待窗口内完成 → 失败，文案写明「已停在验证弹窗，
  请手动拖动滑块」，并且**不关闭应用**（流程失败 + `close_process_on_fail=false`），
  用户回来还能直接拖。

坐标系：OCR 结果的 `center` 是屏幕绝对坐标、`box` 是截图局部坐标（差区域原点），
区域闸与并块换算都用窗口相对比例（卡片钉在窗口左下角，随窗口大小不变）
——与 `lingxi_claim` / `astudio_claim` 同一套坑。
"""

from __future__ import annotations

import logging
import time
from typing import List, Optional, Sequence, Tuple

LOGGER = logging.getLogger("GameAutomation")

# 卡片锚点：确认左下角这块是每日积分卡片，而不是别处的「领取」字样。
# 「今日积分待领取」是标题全串；「领取后可用」来自副行
# 「今日 24:00 前领取 · 领取后可用 7 天」（OCR 常把 · 两侧并块）。
CARD_ANCHOR_TEXTS = ("今日积分待领取", "积分待领取", "领取后可用", "今日24:00前领取")
CLAIM_BUTTON_TEXT = "领取积分"

# 已领态：用户在设置页/上次运行已经领过。卡片会以「今日积分待领取 + 关闭」
# 的错误态出现，文案来自 i18n `dailyClaim.errors.alreadyClaimed`。
CLAIMED_TEXTS = ("该笔每日积分已领取", "每日积分已领取", "今日已领取", "已领取")

# 成功态：卡片就地变「积分已到账」+「我知道了」（i18n `pointGrant`）。
SUCCESS_TEXTS = ("积分已到账", "我知道了")
# 服务端已受理但结果未定：按成功收尾并在文案里标注，避免重复点出新的凭证。
PROCESSING_TEXTS = ("积分领取处理中", "领取结果确认中", "正在领取积分")

# 阿里云验证码弹窗特征词（弹窗标题「安全验证」+ 滑块区提示语）。
# 只做「看见了」判定，不代表能解——本模块不解验证码（见模块 docstring）。
# **不要收裸「滑块」**：窗口里还开着用户的会话/文档，正文提到「滑块」会被误判成
# 验证码，白等 manual_verify_wait_sec 再报「需要安全验证」。只认弹窗/提示语全串。
CAPTCHA_TEXTS = ("安全验证", "拖动滑块", "按住滑块", "请完成验证", "完成安全验证", "验证失败")

# 硬失败文案（i18n `dailyClaim.errors`）。「验证服务暂不可用」不再重试：
# SDK 起不来时点多少次都是同一结果，留给用户手动处理。
ERROR_TEXTS = (
    "领取失败",
    "验证服务暂不可用",
    "本次领取凭证已失效",
    "领取结果未确认",
    "领取信息加载失败",
)

# 卡片搜索区：窗口左下角（x ≤ 0.40w、y ≥ 0.55h）。
# 用户截图实锤（1920×1032 窗口）：卡片 x 0.016-0.130、y 0.72-0.98，
# 按钮中心大约 (0.087, 0.94)；同一区域上方的轮播广告卡不含「领取积分」，
# 靠锚点词与按钮文字双重门控排除。
CARD_REGION_X_MAX_FRAC = 0.40
CARD_REGION_Y_MIN_FRAC = 0.55

# 并块兜底：卡片标题/副行/按钮被 OCR 并成一块时，按钮是卡片内**通栏最后一行**，
# 取「块底缘 - 内缩」≈ 按钮中心（按钮高约 30px、底边上缩 15px）。
MERGED_BUTTON_INSET_BOTTOM = 15

CARD_WAIT_SEC = 40.0          # Electron 冷启动 + 登录态/资格接口回来后卡片才渲染
VERIFY_WAIT_SEC = 20.0        # 点击后没有验证码时的成功/失败判定窗口
MANUAL_VERIFY_WAIT_SEC = 60.0  # 命中安全验证后留给用户拖滑块的时间（0=不等，直接失败）
POLL_INTERVAL_SEC = 1.2

# 点击前 sanity check：「卡片标题锚点行 → 领取积分按钮」的窗口内纵距 / 窗口高。
# 取证帧实测真实卡片 ≈ 0.085h（70px/820h，标题-副行-按钮纵向紧排），并块兜底
# 之外的散行形态不会超过 ~0.2h；OCR 坐标系错位帧（2026-12-09 RACCOON 实锤）实测
# ≥0.45h。阈值取 0.20h：正常帧与测试夹具（0.15h）都放行，错位帧必拦。
ANCHOR_BUTTON_MAX_GAP_FRAC = 0.20

# 点击后立即复核：仍 claimable 且最新按钮位与已点坐标偏差超过该阈值 → 认为点偏
# （2026-12-09 RACCOON 实锤：点击帧把按钮算到 (514,841)、20s 后按钮其实在
# (514,688)，Y 偏 153px，点进侧栏推广区白等 20s 才 fail-closed）。此时用最新帧
# 坐标补点一次，而不是干等判定窗口。
CLICK_MISALIGN_RETRY_PX = 40.0
CLICK_RETRY_MAX = 1


def _norm_text(text) -> str:
    """OCR 子串匹配前的归一化：去全部空白 + 去截断省略号 + 小写。"""
    return "".join(str(text or "").split()).replace("…", "").lower()


def _in_region(item: dict, rect, x_min: float, x_max: float, y_min: float, y_max: float) -> bool:
    if not rect:
        return False
    left, top, width, height = rect
    center = (item or {}).get("center")
    if not center or len(center) < 2:
        return False
    fx = (center[0] - left) / max(1, int(width))
    fy = (center[1] - top) / max(1, int(height))
    return x_min <= fx <= x_max and y_min <= fy <= y_max


def card_region_blocks(results: Sequence[dict], rect) -> List[dict]:
    """过滤出窗口左下角每日积分卡片区域的 OCR 块（纯函数）。"""
    return [
        item
        for item in results or []
        if _in_region(item, rect, 0.0, CARD_REGION_X_MAX_FRAC, CARD_REGION_Y_MIN_FRAC, 1.0)
    ]


def _texts(blocks: Sequence[dict]) -> List[str]:
    return [_norm_text((item or {}).get("text")) for item in blocks or []]


def _has_any(texts: Sequence[str], markers: Sequence[str]) -> bool:
    return any(marker in text for text in texts if text for marker in markers)


def card_anchor_present(blocks: Sequence[dict]) -> bool:
    """左下区域里是否有卡片锚点词（区分「卡片在但按钮没认出」）。"""
    return _has_any(_texts(blocks), CARD_ANCHOR_TEXTS)


def claim_button_block(blocks: Sequence[dict]) -> Optional[dict]:
    """在（已过区域闸的）OCR 块里选「领取积分」按钮块（纯函数）。

    优先级：
      1. 归一化后**恰为**「领取积分」的独立块（胶囊按钮 OCR 通常单独成块）；
      2. 并块：含「领取积分」、长度明显超过按钮、且带卡片锚点词
         （「今日积分待领取300今日24:00前领取领取后可用7天领取积分」这类形态）。
    """
    for item in blocks or []:
        if _norm_text((item or {}).get("text")) == CLAIM_BUTTON_TEXT:
            return item
    for item in blocks or []:
        text = _norm_text((item or {}).get("text"))
        if (
            CLAIM_BUTTON_TEXT in text
            and len(text) > len(CLAIM_BUTTON_TEXT) + 4
            and any(marker in text for marker in CARD_ANCHOR_TEXTS)
        ):
            return item
    return None


def claim_click_point(block: dict) -> Optional[Tuple[int, int]]:
    """「领取积分」点击点（纯函数）：精确块取中心；并块按按钮通栏末行换算。

    坐标系坑（同 LINGXI/ASTUDIO）：`box` 是截图区域局部坐标、`center` 是屏幕
    绝对坐标（结果里不带区域原点）——并块兜底只算「点击位相对块中心的偏移」，
    再叠加到 `center` 上，与原点无关：
        点击位 y = 块底缘 - MERGED_BUTTON_INSET_BOTTOM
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


def button_gap_from_anchor(
    blocks: Sequence[dict], button: Optional[dict], rect=None
) -> Optional[float]:
    """「卡片标题锚点行 → 领取积分按钮」的窗口内纵距占窗口高的比例（纯函数）。

    用途：点击前 sanity check。标题和按钮在真实卡片上只差 ~0.085×窗口高，
    若 OCR 结果的坐标系错位（截图帧与窗口矩形不齐），这个距离会被整体拉偏；
    超过 `ANCHOR_BUTTON_MAX_GAP_FRAC` 即判帧异常，拒绝按坐标点击。rect 为空
    或并块形态（标题+按钮同块）无法拆行时返回 None 表示无法校验（放行，交由
    点击后复核兜底）。
    """
    if button is None:
        return None
    center = (button or {}).get("center")
    if not center or len(center) < 2:
        return None
    by = float(center[1])
    ay = None
    for item in blocks or []:
        text = _norm_text((item or {}).get("text"))
        if not text:
            continue
        if CLAIM_BUTTON_TEXT in text:
            continue
        if any(marker in text for marker in CARD_ANCHOR_TEXTS):
            c = (item or {}).get("center")
            if c and len(c) >= 2:
                ay = float(c[1])
                break
    if ay is None or not rect:
        return None
    height = (rect or (0, 0, 0, 0))[3]
    if int(height) <= 0:
        return None
    return abs(by - ay) / float(height)


def button_gap_ok(blocks: Sequence[dict], button: Optional[dict], rect=None) -> bool:
    """True=可以按坐标点（纵距正常或无法校验）；False=锚点-按钮纵距异常。"""
    gap = button_gap_from_anchor(blocks, button, rect)
    if gap is None:
        return True
    return gap <= ANCHOR_BUTTON_MAX_GAP_FRAC


def card_state(blocks: Sequence[dict]) -> str:
    """卡片状态判定（纯函数）：claimable / claimed / success / processing / absent。

    顺序（不能反）：
      - 成功态/已领态先判——「积分已到账」「该笔每日积分已领取」里也有「领取」；
      - 处理中次之；
      - 再判可点的「领取积分」块；
      - 有锚点但不认识 → absent（交给调用方按「卡片在但状态未知」处理）。
    """
    texts = _texts(blocks)
    if _has_any(texts, CLAIMED_TEXTS):
        return "claimed"
    if _has_any(texts, SUCCESS_TEXTS):
        return "success"
    if _has_any(texts, PROCESSING_TEXTS):
        return "processing"
    if claim_button_block(blocks) is not None:
        return "claimable"
    return "absent"


def captcha_present(results: Sequence[dict]) -> bool:
    """整窗是否有安全验证弹窗特征（阿里云弹窗可能压在窗口中央，不限左下区域）。"""
    return _has_any(_texts(results), CAPTCHA_TEXTS)


def error_text(results: Sequence[dict], rect) -> str:
    """卡片区域里的硬失败文案（没有返回空串）。优先返回命中的那条原文。"""
    for item in card_region_blocks(results, rect):
        text = _norm_text((item or {}).get("text"))
        if not text:
            continue
        if any(marker in text for marker in ERROR_TEXTS):
            return text
    return ""


def success_ack_block(blocks: Sequence[dict]) -> Optional[dict]:
    """成功态里的「我知道了」按钮块（纯函数）。"""
    for item in blocks or []:
        if "我知道了" in _norm_text((item or {}).get("text")):
            return item
    return None


# ── 真机交互层（pytest 全部打桩，绝不真动鼠标）────────────────────────


def _window_rect(hwnd: int):
    from .foreground_flow_runner import _window_rect as impl

    return impl(hwnd)


def _click(hwnd: int, lx: int, ly: int) -> None:
    from .foreground_flow_runner import _click_window_local

    _click_window_local(hwnd, int(lx), int(ly))


def _ocr(logger: logging.Logger, hwnd: int) -> List[dict]:
    from .ocr_click_tester import ocr_window_content

    return ocr_window_content(logger, hwnd=hwnd) or []


def _ensure_visible(hwnd: int) -> Tuple[bool, str]:
    """前台化 + 遮挡检查（≥30% 拒绝执行，Qoder 2026-10-24 假阳性同款防线）。"""
    from .foreground_flow_runner import _focus_window
    from .ocr_click_tester import _window_obscured_ratio

    _focus_window(hwnd)
    time.sleep(0.8)
    try:
        ratio = _window_obscured_ratio(hwnd)
    except Exception:
        ratio = None
    if ratio is not None and ratio >= 0.3:
        _focus_window(hwnd)
        time.sleep(0.8)
        try:
            ratio = _window_obscured_ratio(hwnd)
        except Exception:
            ratio = None
    if ratio is not None and ratio >= 0.3:
        return False, f"窗口被其他窗口遮挡约 {ratio:.0%}"
    return True, ""


def _to_local(rect, screen_xy) -> Tuple[int, int]:
    left, top, _w, _h = rect
    return int(screen_xy[0]) - left, int(screen_xy[1]) - top


def _snapshot_texts(results: Sequence[dict], limit: int = 24) -> str:
    """失败时把当帧 OCR 文本压成一行，便于日志/flow_failures 复核。"""
    texts = [str((item or {}).get("text") or "").strip() for item in results or []]
    texts = [t for t in texts if t]
    if not texts:
        return "<OCR 空>"
    shown = texts[:limit]
    more = "" if len(texts) <= limit else f" …(+{len(texts) - limit})"
    return " | ".join(shown) + more


def judge_card(blocks: Sequence[dict]):
    """对一批卡片区域块给出可处理态：返回 (state, 目标块) 或 None（不可处理）。"""
    state = card_state(blocks)
    if state == "claimable":
        return state, claim_button_block(blocks)
    if state in ("claimed", "success", "processing"):
        return state, success_ack_block(blocks)
    return None


def _wait_card(logger: logging.Logger, hwnd: int, rect, timeout_sec: float, stop_check=None):
    """等卡片进入某个可处理态。

    返回 (found, saw_any)：found 是 (state, block) 或 None（超时/停止）；saw_any 表示
    这段时间里整窗 OCR **是否读到过任何文字**——全程全空说明引擎/窗口异常，
    不能拿"卡片没出现"去当「今日已领」（见 claim_daily 的 miss 分支）。
    """
    from .foreground_flow_runner import _heartbeat_beat

    saw_any = False
    end = time.time() + max(1.0, float(timeout_sec))
    while time.time() < end:
        _heartbeat_beat()
        if stop_check and stop_check():
            return None, saw_any
        results = _ocr(logger, hwnd)
        if results:
            saw_any = True
        found = judge_card(card_region_blocks(results, rect))
        if found is not None:
            return found, True
        time.sleep(POLL_INTERVAL_SEC)
    return None, saw_any


def _wait_outcome(
    logger: logging.Logger,
    hwnd: int,
    rect,
    *,
    base_wait_sec: float,
    manual_wait_sec: float,
    stop_check=None,
):
    """点击后等结果；命中安全验证则把等待窗口延长到 manual_wait_sec。

    返回 (verdict, payload)：verdict ∈ success / claimed / processing / captcha / error / timeout。
    """
    from .foreground_flow_runner import _heartbeat_beat

    start = time.time()
    deadline = start + max(1.0, float(base_wait_sec))
    captcha_seen = False
    last_results: List[dict] = []
    while True:
        now = time.time()
        if stop_check and stop_check():
            return "timeout", None
        if now >= deadline:
            break
        _heartbeat_beat()
        results = _ocr(logger, hwnd)
        if results:
            last_results = results
        blocks = card_region_blocks(results, rect)
        state = card_state(blocks)
        if state == "success":
            return "success", success_ack_block(blocks)
        if state == "claimed":
            return "claimed", None
        if state == "processing":
            return "processing", None
        err = error_text(results, rect)
        if err:
            return "error", err
        if captcha_present(results):
            if not captcha_seen:
                captcha_seen = True
                manual_deadline = start + max(0.0, float(manual_wait_sec))
                if manual_deadline > deadline:
                    deadline = manual_deadline
                    logger.info(
                        "[小浣熊] 检测到安全验证弹窗，等待人工完成滑块（最多 %ds，"
                        "期间不操作鼠标）",
                        int(max(0.0, float(manual_wait_sec))),
                    )
        time.sleep(POLL_INTERVAL_SEC)
    if captcha_seen:
        return "captcha", _snapshot_texts(last_results)
    return "timeout", _snapshot_texts(last_results)


def _click_ack(logger: logging.Logger, hwnd: int, rect, block: Optional[dict]) -> None:
    """点成功态里的「我知道了」；没有块就跳过（只是收尾，不影响已到账判定）。"""
    if not block:
        return
    point = block.get("center")
    if not point or len(point) < 2:
        return
    _click(hwnd, *_to_local(rect, point))
    logger.info("[小浣熊] 已点击「我知道了」 @ (%d, %d)", int(point[0]), int(point[1]))


def claim_daily(
    logger: logging.Logger,
    hwnd: int,
    scales=None,
    confidences=None,
    timeout_sec: int = 240,
    stop_check=None,
    card_wait_sec: Optional[float] = None,
    manual_verify_wait_sec: Optional[float] = None,
) -> Tuple[bool, str]:
    """等左下角每日积分卡片 → 点「领取积分」→ 识别到账/安全验证/失败。

    点击前对候选帧做「锚点行→按钮」纵距 sanity check（防 OCR 帧坐标系错位时
    照坐标点偏）；点击后立即复核一帧，按钮仍可点且与已点位偏差超过
    `CLICK_MISALIGN_RETRY_PX` 则按最新帧补点一次，再进结果判定窗口。

    契约：成功返回 (True, 说明)；失败返回 (False, 原因)。全程尊重 stop_check，
    并遵守 `timeout_sec` 总预算（分相等待按剩余预算封顶，防 OCR 变慢时叠加
    穿透上层步骤超时）。

    `card_wait_sec`：等卡片出现的窗口（默认 `CARD_WAIT_SEC`）。
    `manual_verify_wait_sec`：命中安全验证后留给用户拖滑块的时间（默认
    `MANUAL_VERIFY_WAIT_SEC`；0 = 明确「需人工验证」立刻失败，不干等）。
    `scales`/`confidences` 仅为签名兼容（全 OCR 零模板）。
    """
    logger = logger or LOGGER
    del scales, confidences
    rect = _window_rect(hwnd)
    if not rect:
        return False, "未找到商汤小浣熊窗口"

    wait_card = CARD_WAIT_SEC if card_wait_sec is None else max(0.0, float(card_wait_sec))
    manual_wait = (
        MANUAL_VERIFY_WAIT_SEC if manual_verify_wait_sec is None else max(0.0, float(manual_verify_wait_sec))
    )
    deadline = time.time() + max(30, int(timeout_sec))

    def budgeted(sec: float) -> float:
        """分相等待按剩余总预算封顶（最少 1s，让判定至少跑一轮）。"""
        return max(1.0, min(float(sec), deadline - time.time()))

    def stopped() -> bool:
        return bool(stop_check and stop_check())

    visible, reason = _ensure_visible(hwnd)
    if not visible:
        return False, reason

    def _refresh():
        """抓一帧整窗 OCR 并过区域闸（Phase 0 判定与点击后复核共用同一口径）。"""
        return card_region_blocks(_ocr(logger, hwnd), rect)

    # ── Phase 0：先看一眼现有卡片（终态幂等收尾；可领则直接进点击，省一次 OCR）──
    blocks = _refresh()
    found = judge_card(blocks)
    if found is not None and found[0] == "success":
        _click_ack(logger, hwnd, rect, found[1])
        return True, "卡片已是「积分已到账」成功态（视为今日已领）"
    if found is not None and found[0] == "claimed":
        return True, "卡片显示已领取（视为今日已领）"
    if found is not None and found[0] == "processing":
        logger.warning("[小浣熊] 卡片显示「积分领取处理中」，按已受理处理：%s", _snapshot_texts(blocks))
        return True, "卡片显示「积分领取处理中」（服务端已受理）"

    # ── Phase 1：等卡片出现（claimable 才算可点）──
    saw_any = bool(blocks)
    if found is None:
        found, saw_card_ocr = _wait_card(logger, hwnd, rect, budgeted(wait_card), stop_check)
        saw_any = saw_any or saw_card_ocr
    if stopped():
        return False, "用户请求停止"
    if not found:
        if not saw_any:
            # 整窗 OCR 全空 ≠ 卡片不存在：引擎/窗口故障时继续往下走会把
            # 「今天没领到」记成成功（LINGXI/ASTUDIO 同款 fail-closed 口径）。
            return False, "窗口 OCR 全空（引擎/窗口异常），无法确认每日积分卡片状态"
        logger.warning(
            "[小浣熊] 左下角 %ds 内未见「今日积分待领取」卡片：按今日已领/已手动关闭处理"
            "（卡片只在可领时自动渲染；若怀疑漏领请到 设置→资源用量 核对）。当帧 OCR: %s",
            int(wait_card),
            _snapshot_texts(_ocr(logger, hwnd)),
        )
        return True, f"未发现每日积分卡片（等了 {int(wait_card)}s），按今日已领/已关闭处理"

    state, block = found
    if state == "claimed":
        return True, "卡片显示已领取（视为今日已领）"
    if state == "success":
        _click_ack(logger, hwnd, rect, block)
        return True, "卡片已是「积分已到账」成功态（视为今日已领）"
    if state == "processing":
        logger.warning("[小浣熊] 卡片显示「积分领取处理中」，按已受理处理")
        return True, "卡片显示「积分领取处理中」（服务端已受理）"

    # ── Phase 2：点「领取积分」──
    point = claim_click_point(block)
    if not point:
        return False, "「领取积分」块缺少 center 坐标，无法换算点击点"
    if not button_gap_ok(blocks, block, rect):
        # 锚点行与按钮的纵距远超真实卡片形态：OCR 帧坐标系错位（截图帧与窗口
        # 矩形不齐），照坐标点必偏（2026-12-09 RACCOON 实锤 Y 偏 153px）。
        # 重抓一帧复核；仍是坏帧就 fail-closed，绝不点可能落在无关区域的坐标。
        logger.warning(
            "[小浣熊] 锚点-按钮纵距异常（疑似 OCR 帧坐标系错位），重抓一帧复核: %s",
            _snapshot_texts(blocks),
        )
        blocks = _refresh()
        if stopped():
            return False, "用户请求停止"
        found = judge_card(blocks)
        if found is None or found[0] != "claimable":
            return False, (
                "「领取积分」按钮帧异常（锚点-按钮纵距超限）且复核帧不可领，"
                f"为避免点偏放弃点击。当帧 OCR: {_snapshot_texts(blocks)}"
            )
        block = found[1]
        if not button_gap_ok(blocks, block, rect):
            return False, (
                "「领取积分」按钮帧异常（锚点-按钮纵距超限），重抓一帧后仍异常，"
                f"为避免点偏放弃点击。当帧 OCR: {_snapshot_texts(blocks)}"
            )
        point = claim_click_point(block)
        if not point:
            return False, "「领取积分」块缺少 center 坐标，无法换算点击点"

    def _press(label: str, target_point) -> None:
        lx, ly = _to_local(rect, target_point)
        _click(hwnd, lx, ly)
        logger.info(
            "[小浣熊] %s「%s」 @ (%d, %d) [块: %s]",
            label,
            CLAIM_BUTTON_TEXT,
            target_point[0],
            target_point[1],
            str((block or {}).get("text"))[:48],
        )

    _press("已点击", point)
    clicked_point = point

    # 点击后立即复核一帧：若按钮仍是 claimable 且最新按钮位与已点坐标明显
    # 不一致，说明刚才点偏了（判定窗口里干等 20s 也等不到结果）。此时不再
    # 干等，直接用最新帧坐标补点一次（CLICK_RETRY_MAX 次内），再进结果判定。
    for _attempt in range(CLICK_RETRY_MAX):
        if stopped():
            return False, "用户请求停止"
        blocks = _refresh()
        found = judge_card(blocks)
        if found is None or found[0] != "claimable":
            break  # 卡片已进终态/消失/整帧异常 → 交给 Phase 3 判定
        latest_block = found[1]
        latest_point = claim_click_point(latest_block)
        if not latest_point:
            break
        drift = max(abs(latest_point[0] - clicked_point[0]), abs(latest_point[1] - clicked_point[1]))
        if drift < CLICK_MISALIGN_RETRY_PX:
            break  # 位置一致（±CLICK_MISALIGN_RETRY_PX 内）→ 认为已点中，正常等结果
        if not button_gap_ok(blocks, latest_block, rect):
            break  # 复核帧本身就是坐标系错位帧，不能用它的坐标补点
        logger.warning(
            "[小浣熊] 复核发现点击位与按钮现位偏差 %dpx（疑似点偏），按最新帧补点",
            int(drift),
        )
        block = latest_block
        _press("补点", latest_point)
        clicked_point = latest_point

    # ── Phase 3：识别结果（成功 / 安全验证 / 失败）──
    verdict, payload = _wait_outcome(
        logger,
        hwnd,
        rect,
        base_wait_sec=budgeted(VERIFY_WAIT_SEC),
        manual_wait_sec=manual_wait,
        stop_check=stop_check,
    )
    if stopped():
        return False, "用户请求停止"
    if verdict == "success":
        _click_ack(logger, hwnd, rect, payload)
        msg = "领取成功（已看到「积分已到账」）"
        logger.info("[小浣熊] 领取核验通过: %s", msg)
        return True, msg
    if verdict == "claimed":
        msg = "卡片显示「已领取」（今日已领）"
        logger.info("[小浣熊] 领取核验通过: %s", msg)
        return True, msg
    if verdict == "processing":
        logger.warning("[小浣熊] 点击后卡片显示「积分领取处理中」，按已受理处理")
        return True, "点击后显示「积分领取处理中」（服务端已受理，稍后自动到账）"
    if verdict == "error":
        return False, f"领取失败：{payload}"
    if verdict == "captcha":
        if manual_wait <= 0:
            return False, (
                "点击「领取积分」后需要完成安全验证（阿里云滑块），自动化不解验证码；"
                "已停在验证弹窗，请手动拖动滑块完成领取"
            )
        return False, (
            f"点击「领取积分」后弹出了安全验证（阿里云滑块），等 {int(manual_wait)}s "
            "内未检测到到账：自动化不解验证码，窗口已保留在验证弹窗，请手动拖动滑块完成领取"
        )
    return False, (
        "点击「领取积分」后既没看到「积分已到账」也没看到失败提示（可能弹窗未渲染/OCR 漏字）；"
        f"当帧 OCR: {payload}"
    )
