"""MiniMax / TRAE 薅羊毛领取日志核验（2026-10-24）。

日志证据（本机实测）：
- MiniMax: ``%APPDATA%/MiniMax/logs/api-MM-DD.log``
  ``POST .../minimax-cloud/api/v1/signin/claim`` → status 200 + baseRespStatusCode 0
- TRAE: ``%APPDATA%/Trae CN/logs/<YYYYMMDD...>/main.log``
  ``ttnet fetch response .../checkin_credits/claim 200 OK``

WorkBuddy 没有可用的本地领取日志（logs/main.log 停在 2026-09-03，
debug.log 只有 crashpad 错误），仍用 UI「今日已领取」非 optional 确认。
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple

from ..settings.paths import BASE_DIR

LOGGER = logging.getLogger("GameAutomation")


def _appdata() -> Path:
    root = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(root)


def _tail(path: Path, max_bytes: int = 2_000_000) -> str:
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - max_bytes))
        return f.read().decode("utf-8", "ignore")


def _abs_template(path: str) -> str:
    if not path:
        return ""
    if os.path.isabs(path):
        return path
    return str(BASE_DIR / path)


def minimax_log_path() -> Path:
    return _appdata() / "MiniMax" / "logs" / f"api-{datetime.now():%m-%d}.log"


def _minimax_claim(text: str) -> Optional[str]:
    for line in reversed(text.splitlines()):
        if (
            "signin/claim" in line
            and '"status":"200' in line
            and '"baseRespStatusCode":0' in line
        ):
            return line[:240]
    return None


def _minimax_opened_card(text: str) -> bool:
    """日志里有没有签到卡片的 config/status 请求（= 卡片确实被打开过）。"""
    return "signin/status" in text or "signin/config" in text


# MiniMax 启动公告弹窗（服务端灰度下发，固定像素尺寸的模态卡）：
#   - 2026-11-02 第一次实锤：弹窗在场时点「签到得」，应用一个 signin/claim 都不发；
#     同一按钮用户手动点却成功。
#   - 标题文本框 (590,398)-(808,424) @1936x1048 全屏抓图，conf 0.85；
#     关闭 X 在 (1333,349) → 相对标题中心固定像素偏移 (+634,-62)。
#   - 2026-11-26 #513：X 用窗宽比例外推，窗口非最大化时差 ~90px（算出 (1234,341)，
#     真实 × 在 ≈(1325,343)）；改成「标题中心 + 固定像素偏移」为主 + 「立即体验」兑底。
#   - 2026-12-04 #652：文案换成「M4 首发上线」，而检测只认标题「更新已来」→
#     函数第一行就 return False，压根没进关闭流程；遮罩一直在场，步骤5 与自愈重试
#     两次点击全被吞（api 日志零 claim）。当晚截图实测：弹窗外整页亮度 255→191，
#     是真遮罩——点击落在遮罩上，按钮收不到。
#   ⇒ 只认标题 = 每换一版文案复发一次。检测改认这张卡**稳定存在**的元素：
#     通栏 CTA「立即体验」。标题只用来把 X 定得更准，不再是关弹窗的前提。
#   - 版本号不变也会弹（是公告不是本地更新），本地无"已读"标记 → 每次启动都可能再弹。
_UPDATE_POPUP_TITLES = ("更新已来", "本次更新", "首发上线")
_UPDATE_POPUP_TEXTS = _UPDATE_POPUP_TITLES  # 旧名（历史断言/外部引用）兼容
_UPDATE_POPUP_TITLE = "更新已来"  # 旧常量保留：只作标题候选之一
_UPDATE_POPUP_CLOSE_DX = 0.327   # X 按钮相对标题中心的水平偏移（窗宽比例，旧兑底）
_UPDATE_POPUP_CLOSE_DY = -0.059  # 垂直偏移（窗高比例，旧兑底）
_UPDATE_POPUP_CLOSE_PX = (634, -62)  # X 相对标题中心的固定像素偏移（2026-11-02 实测，主判据）
_UPDATE_POPUP_CTA_TEXT = "立即体验"
# X 相对「立即体验」中心的下偏移（2026-11-26 / 2026-12-04 两张现场图实测：
#   (1075,278)-(562,656)=(+513,-378)；(1327,320)-(807,717)=(+520,-397)，取中值）
_UPDATE_POPUP_CTA_CLOSE_PX = (517, -388)
# 2027-01-01「AI管家Bunny升级!/更新已来」竖版卡片（宽 553px/高 685px）：
# 旧横版偏移与比例点全落进右侧暗遮罩（窗口 (-8,-8,1936,1048) 内点到 (1485,437)/(1447,506)/(1326,319)）。
# 同轮像素定位 × 窗口内中心 (1209,219)，由日志反推锚点中心「立即体验」(968,825)、「更新已来」(813,568)。
_UPDATE_POPUP_CLOSE_TEMPLATE = "assets/templates/minimax-更新弹窗关闭x.png"
_UPDATE_POPUP_CLOSE_REGION = (0.45, 0.12, 0.80, 0.42)
_UPDATE_POPUP_TALL_CTA_CLOSE_PX = (241, -606)
_UPDATE_POPUP_TALL_TITLE_CLOSE_PX = (396, -349)
_UPDATE_POPUP_TALL_CLOSE_FRAC = (0.625, 0.209)
# CTA 只有落在窗口这个中部区域才算公告卡：左下角签到卡在 x~9%/y~90%，
# 页面里的「体验 MiniMax H3 Image」等宣传位也不在中带。
_UPDATE_POPUP_CTA_BAND = (0.20, 0.15, 0.85, 0.92)  # x0, y0, x1, y1（窗口比例）
# 弹窗右上角 ×/X 的 OCR 字形（置信度低 ~0.55，只能当候选位，不能当唯一判据）
_UPDATE_POPUP_GLYPHS = ("×", "x", "X", "✕", "ⅹ", "Ⅹ")


def _find_popup_anchor(results, rect):
    """在当帧 OCR 结果里找公告弹窗锚点，返回 (item, kind)，kind ∈ {"cta","title"}。

    CTA 优先：公告卡每版都换版面（2026-11-26「更新已来」卡的 X 在标题中心
    +(634,-62)，2026-12-04「M4 首发上线」卡变成 +(567,-79)），标题偏移是
    **卡面特定**的；而通栏「立即体验」到右上角 X 的距离两版都是 +(517,-388)。
    连 CTA 都没认到时才退回标题，至少还有一次机会。
    """
    from .flow_vision import find_text_anchor

    cta, _ = find_text_anchor(
        results, rect, (_UPDATE_POPUP_CTA_TEXT,), band=_UPDATE_POPUP_CTA_BAND
    )
    if cta is not None:
        return cta, "cta"
    title, _ = find_text_anchor(results, rect, _UPDATE_POPUP_TITLES)
    if title is not None:
        return title, "title"
    return None, ""


def _popup_present(logger, hwnd) -> bool:
    """当帧窗口里还摆着公告弹窗吗（只用于失败诊断文案，绝不抛）。"""
    if not hwnd:
        return False
    try:
        from .foreground_flow_runner import _window_rect
        from .ocr_click_tester import ocr_window_content

        rect = _window_rect(hwnd)
        if not rect:
            return False
        return _find_popup_anchor(ocr_window_content(logger, hwnd=hwnd) or [], rect)[0] is not None
    except Exception:  # noqa: BLE001
        return False


# MiniMax 的遮罩兜底配置：与 flow_configs.json 的 MINIMAX.overlay_guard 同构。
# 流程配置在场时以配置为准（可以在不改代码的前提下加动作/改文案），这里是
# 裸调函数（单测、老调用点）时的等价副本，保证两条路径语义一致。
_MINIMAX_OVERLAY_GUARD = {
    "texts": [_UPDATE_POPUP_CTA_TEXT, *_UPDATE_POPUP_TITLES],
    "require": 1,
    "band": list(_UPDATE_POPUP_CTA_BAND),
    "actions": [
        {"type": "key", "key": "escape"},
        {
            "type": "template",
            "template": _UPDATE_POPUP_CLOSE_TEMPLATE,
            "region": list(_UPDATE_POPUP_CLOSE_REGION),
            "confidences": [0.9],
        },
        {
            "type": "uia_close",
            "names": ["关闭", "Close"],
            "region": list(_UPDATE_POPUP_CLOSE_REGION),
        },
        {
            "type": "anchor_click",
            "anchor_texts": [_UPDATE_POPUP_CTA_TEXT],
            "offset": list(_UPDATE_POPUP_TALL_CTA_CLOSE_PX),
            "band": list(_UPDATE_POPUP_CTA_BAND),
        },
        {
            "type": "anchor_click",
            "anchor_texts": list(_UPDATE_POPUP_TITLES),
            "offset": list(_UPDATE_POPUP_TALL_TITLE_CLOSE_PX),
            "band": list(_UPDATE_POPUP_CTA_BAND),
        },
        {
            "type": "anchor_click",
            "anchor_texts": [_UPDATE_POPUP_CTA_TEXT],
            "offset": list(_UPDATE_POPUP_CTA_CLOSE_PX),
            "band": list(_UPDATE_POPUP_CTA_BAND),
        },
        {
            "type": "anchor_click",
            "anchor_texts": list(_UPDATE_POPUP_TITLES),
            "offset": list(_UPDATE_POPUP_CLOSE_PX),
            "band": list(_UPDATE_POPUP_CTA_BAND),
        },
        {"type": "click_frac", "x": _UPDATE_POPUP_TALL_CLOSE_FRAC[0], "y": _UPDATE_POPUP_TALL_CLOSE_FRAC[1]},
        {"type": "click_frac", "x": 0.685, "y": 0.305},
    ],
    "settle_sec": 1.0,
    "max_dismiss": 2,
}


def minimax_overlay_guard(flow_cfg=None):
    """取 MINIMAX 的 overlay_guard：流程配置优先，缺省用内置同构副本。"""
    if isinstance(flow_cfg, dict):
        guard = flow_cfg.get("overlay_guard")
        if isinstance(guard, dict) and guard.get("texts"):
            return guard
    return _MINIMAX_OVERLAY_GUARD


def dismiss_minimax_update_popup(
    logger: Optional[logging.Logger],
    hwnd: Optional[int],
    wait_sec: float = 0.0,
    guard=None,
    flow_cfg=None,
) -> bool:
    """关掉 MiniMax 启动公告弹窗，返回是否确认关掉——薄封装，机制全在通用 overlay_guard。

    2026-12-04 #652 复盘：这个函数此前自带一整套私有检测/候选位/复核逻辑，和
    通用 overlay_guard 重复，而且比它更容易腐化——旧版只认标题「更新已来」一个
    文案，公告换成「M4 首发上线」后函数第一行就 return False，遮罩一直压着签到
    按钮，两次点击全被吞（api 日志零 claim）。现在这里只保留三件私有的事：

      1) 等公告卡渲染：卡片比流程第一步晚约十秒才出现（12-04：11:29:46 启动、
         11:30:01 扫不到、11:30:12 已在场），所以 wait_sec 期间反复扫特征；
      2) 先把焦点给 MiniMax：wool 批量并行时别的窗口可能压在上面，ESC 会发进
         别的程序、点击会落在遮挡窗口上（2026-11-26 当晚实测两次都如此）；
      3) 调 foreground_flow_runner._dismiss_flow_overlay：特征命中 → 依次执行
         动作（ESC → CTA 偏移点 X → 标题偏移点 X → 比例兜底）→ **每次动作后
         重扫复核**，遮罩真的消失才返回 True。

    检测词、区域、偏移、动作序列都在 flow_configs.json 的 MINIMAX.overlay_guard，
    改文案不再需要动代码。
    """
    if not hwnd:
        return False
    try:
        from .foreground_flow_runner import (
            _dismiss_flow_overlay,
            _focus_window,
            _overlay_signature_hits,
        )

        g = guard or minimax_overlay_guard(flow_cfg)
        texts = [str(t) for t in (g.get("texts") or []) if str(t or "").strip()]
        if not texts:
            return False
        band = g.get("band")
        deadline = time.time() + max(0.0, float(wait_sec or 0.0))
        hits = _overlay_signature_hits(logger, hwnd, texts, band=band)
        while not hits and time.time() < deadline:
            time.sleep(1.0)
            hits = _overlay_signature_hits(logger, hwnd, texts, band=band)
        if not hits:
            return False  # 没有弹窗 → 不打扰

        logger.warning("[MiniMax] 检测到公告弹窗（命中 %s），先关掉再签到", hits)
        _focus_window(hwnd)
        time.sleep(0.4)
        state = {"count": 0}
        ok = _dismiss_flow_overlay(
            logger, "MINIMAX", hwnd, g, [1.0, 1.25, 0.8], [0.9], state=state
        )
        if ok:
            logger.info("[MiniMax] 公告弹窗已关闭（overlay_guard，动作用了 %s 次）", state.get("count"))
        else:
            logger.warning("[MiniMax] 公告弹窗仍未关闭（overlay_guard 动作序列用尽）")
        return ok
    except Exception as exc:  # noqa: BLE001 - 关弹窗失败绝不阻断签到主流程
        logger.warning("[MiniMax] 关公告弹窗异常: %s", exc, exc_info=True)
        return False


def _click_minimax_sign_button(
    logger: Optional[logging.Logger],
    hwnd: Optional[int],
    target_text: str = "签到得",
) -> bool:
    """重新定位并点击「签到得」按钮（核验失败时的自愈重试）。

    2026-11-02 实锤：步骤4 的点击坐标落在按钮上（OCR 命中「签到得 ⊙ 400」，
    点击 (182,958)），但应用没发出 signin/claim —— api 日志里只有
    signin/config + signin/status 两个 GET，**没有任何 claim POST**。
    也就是说「点了但没生效」，不是「日志没落盘」。这种时候再点一次是有效的。

    点击打两个位置：文字中心 + 文字左侧 ~18px（硬币图标位置），
    避免"文字是标签、真正的按钮是左边图标"时点了没反应。

    2026-11-26 #513 加固：
      - wool 批量并行时 qoder 窗口压住签到按钮区域，原「聚焦→立刻点」被点击
        防护拒绝（前台校验过了、点击点归属却是别的窗口——遮挡窗口浮在目标之上，
        `_focus_window` 的 TOPMOST→NOTOPMOST 舞步压不过同样置顶的窗口），
        两次点击全被拦下、根本没发出去。现在改成**强制置顶闭环**：
        聚焦 → 校验可点性 → 仍被挡就保留 TOPMOST 压住遮挡窗口再校验 →
        通过才发点击，点完（或放弃）立刻撤掉 TOPMOST 还别人窗口；
      - OCR 与点击之间窗口可能移动，换算后落在窗口外的坐标直接丢弃
        （当晚实测出现窗口内坐标 (-130,814) 的无效点击）。
    """
    if not hwnd or not target_text:
        return False
    import win32con
    import win32gui

    from .foreground_flow_runner import (
        _focus_window,
        _foreground_click_block_reason,
        _pyautogui_click_guarded,
        _release_modifier_keys,
        _window_rect,
    )
    from .ocr_click_tester import _normalize_text, ocr_window_content

    try:
        results = ocr_window_content(logger, hwnd=hwnd) or []
        rect = _window_rect(hwnd)
    except Exception as exc:
        logger.warning("[MiniMax] 重试点签到按钮前 OCR/取窗失败: %s", exc)
        return False
    if not rect:
        return False
    want = _normalize_text(target_text)
    best = None
    for item in results:
        text = _normalize_text(str(item.get("text") or ""))
        if not want or want not in text:
            continue
        if best is None or float(item.get("confidence") or 0) > float(best.get("confidence") or 0):
            best = item
    if not best or not best.get("center"):
        return False
    left, top, win_w, win_h = rect
    box = best.get("box") or ()
    center = best["center"]
    # 窗口内坐标；出窗的点丢弃（窗口移动/遮挡时 OCR 坐标可能是陈旧帧的）
    points = [(int(center[0]) - left, int(center[1]) - top)]
    if len(box) == 4:
        points.append((int(box[0]) - left - 18, int(center[1]) - top))  # 硬币图标候选位
    points = [(lx, ly) for lx, ly in points if 0 <= lx < win_w and 0 <= ly < win_h]
    if not points:
        logger.warning("[MiniMax] 「%s」坐标换算后不在窗口内，放弃点击", target_text)
        return False
    # 强制置顶闭环：确认窗口在前台且点击点不被别的窗口压住后才发点击。
    first_sx, first_sy = left + points[0][0], top + points[0][1]
    reason = ""
    topmost_held = False
    try:
        try:
            for attempt in range(3):
                if attempt == 0:
                    _focus_window(hwnd)
                    time.sleep(0.5)
                reason = _foreground_click_block_reason(hwnd, first_sx, first_sy)
                if not reason:
                    break
                # 还被挡：保留 TOPMOST（不走 _focus_window 的 TOPMOST→NOTOPMOST
                # 舞步），压住同样置顶/浮在上面的遮挡窗口，再校验一次
                try:
                    win32gui.SetWindowPos(
                        hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                        win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
                    )
                    topmost_held = True
                except Exception as exc:
                    logger.debug("[MiniMax] 保留 TOPMOST 失败: %s", exc)
                time.sleep(0.3)
            if reason:
                logger.warning(
                    "[MiniMax] 重试点「%s」前无法让窗口可点（%s），不发点击",
                    target_text, reason,
                )
                return False
            _release_modifier_keys()
            for lx, ly in points:
                _pyautogui_click_guarded(left + lx, top + ly)
                logger.info("[MiniMax] 点击「%s」窗口内 (%s,%s)", target_text, lx, ly)
                time.sleep(0.8)
            return True
        finally:
            if topmost_held:
                try:
                    win32gui.SetWindowPos(
                        hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
                        win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
                    )
                except Exception as exc:  # noqa: BLE001 - finally 里绝不能覆盖返回值
                    # 还原置顶只是恢复观感：窗口可能已关闭或被别的程序改了样式，
                    # 失败最多让窗口继续保持置顶，不影响签到结果。
                    logger.debug("[MiniMax] 还原窗口置顶状态失败: %s", exc)
    except Exception as exc:
        logger.warning("[MiniMax] 重试点签到按钮异常: %s", exc, exc_info=True)
        return False


def _minimax_ui_signed(
    logger: Optional[logging.Logger],
    hwnd: Optional[int],
    ui_text: str,
) -> Optional[str]:
    """UI 兜底：OCR 找「今日已签到」文案，返回命中文本。

    这里刻意**不用模板**：模板 minimax-今日已签到.png 是"灰底圆角按钮"，与未签到时
    黑底的「签到得 ⊙ 400」按钮在 TM_CCOEFF_NORMED 下高度相似（2026-10-26 实测
    在未签到截图上 conf=0.9477，兜底阈值仅 0.88 → 必然假阳性，把"没签"判成"已签"）。
    OCR 文案匹配无歧义，也不受按钮配色/字号变化影响。
    """
    if not hwnd or not ui_text:
        return None
    try:
        from .ocr_click_tester import ocr_window_content

        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception:
        logger.debug("[MiniMax] UI OCR 兜底失败", exc_info=True)
        return None
    want = str(ui_text).replace(" ", "")
    for item in results:
        text = str(item.get("text") or "").replace(" ", "")
        if want and want in text:
            return text
    return None


def verify_minimax(
    logger: Optional[logging.Logger] = None,
    hwnd: Optional[int] = None,
    scales=None,
    confidences=None,
    ui_template: str = "",
    timeout_sec: int = 30,
    ui_text: str = "今日已签到",
    retry_click_text: str = "签到得",
) -> Tuple[bool, str]:
    logger = logger or LOGGER
    start = time.time()
    end = start + max(1, int(timeout_sec))
    retried = False
    tail_text = ""
    # 进场先兜一次公告弹窗：它比流程第一步晚渲染（2026-12-04 #652：11:30:01
    # 扫不到、11:30:12 已在场），等末步核验时遮罩早把点击吞了；这里发现就
    # 立刻关掉并补点一次，不必干等半程超时。
    if hwnd and retry_click_text:
        try:
            if dismiss_minimax_update_popup(logger, hwnd) and _click_minimax_sign_button(logger, hwnd, retry_click_text):
                retried = True
                end = max(end, time.time() + max(5, int(timeout_sec)) // 2)
        except Exception:  # noqa: BLE001 - 兜底失败不影响日志核验主流程
            logger.debug("[MiniMax] 进场关公告弹窗异常", exc_info=True)
    while time.time() < end:
        path = minimax_log_path()
        try:
            if path.is_file():
                tail_text = _tail(path)
                hit = _minimax_claim(tail_text)
                if hit:
                    logger.info("[MiniMax] 签到日志命中: %s", hit)
                    return True, "MiniMax 签到接口成功（日志）"
        except OSError as exc:
            logger.debug("[MiniMax] 读取日志失败: %s", exc)
        # 自愈：过了一半时间还没 claim，且按钮还在界面上 → 说明上次点击没被
        # 应用接收，再点一次（2026-11-02 实测这种"点了没生效"确实会发生：
        # 坐标完全正确、应用却一个 signin/claim 都没发）。
        if (
            not retried
            and retry_click_text
            and (time.time() - start) >= max(5, int(timeout_sec)) / 2
        ):
            retried = True
            # 先关掉公告弹窗（文案每版都换，检测认「立即体验」通栏 CTA，不认标题）
            dismiss_minimax_update_popup(logger, hwnd)
            if _click_minimax_sign_button(logger, hwnd, retry_click_text):
                # 重新点完再等一轮，别立刻返回失败
                end = max(end, time.time() + max(5, int(timeout_sec)) // 2)
        time.sleep(1.0)

    # 已经签到过时可能不会再次发 claim 请求，用 UI「今日已签到」文案兜底。
    hit_text = _minimax_ui_signed(logger, hwnd, ui_text)
    if hit_text:
        logger.info("[MiniMax] UI 命中签到文案: %s", hit_text)
        return True, "MiniMax UI 显示今日已签到"
    if tail_text and _minimax_opened_card(tail_text):
        if _popup_present(logger, hwnd):
            popup_hint = "；公告弹窗（更新已来/立即体验）仍在场，遮罩把点击吞了"
        else:
            popup_hint = "——点击没被应用接收（可能被失焦/遮挡窗口吞掉）"
        return False, (
            "MiniMax 有 signin/config+status（启动即拉，不能证明卡片真开过），"
            "但始终没有 signin/claim"
            + ("；已自动重试点击一次仍未生效" if retried else "")
            + popup_hint
        )
    return False, "MiniMax 今日日志与 UI 均未确认签到成功"


def trae_log_roots():
    root = _appdata()
    return [root / "Trae CN" / "logs", root / "TRAE SOLO CN" / "logs"]


def _trae_claim(text: str) -> Optional[str]:
    """老口径：请求与 200 OK 响应在同一行（build ≤ 2.3.103559）。"""
    for line in text.splitlines():
        if "checkin_credits/claim" in line and "200 OK" in line:
            return line[:240]
    return None


def _trae_claim_request(text: str) -> Optional[str]:
    """签到的**请求**行（新旧客户端都有），用于"点击真的发出去了"的证据。"""
    for line in text.splitlines():
        if "checkin_credits/claim" in line and "request" in line:
            return line[:240]
    return None


def _trae_claim_response(text: str) -> Optional[str]:
    """签到请求对应的 ``ttnet fetch response`` 行（只认 claim 这条 URL）。

    2026-12-11 #768 复盘：旧实现只看整份日志里有没有任意 ``ttnet fetch
    response`` 行，当天 20:18 的旧会话里有一条无关 response，就把
    ``saw_response_line`` 置真 —— 明明 21:38 的 claim 请求已经发出，失败
    文案却报「未找到 checkin_credits/claim 200 OK」，把排查方向带偏。
    这里只认 URL 里带 ``checkin_credits/claim`` 的响应行。
    """
    for line in text.splitlines():
        if "checkin_credits/claim" in line and "ttnet fetch response" in line:
            return line[:240]
    return None


# 签到成功后的 UI 文案（2026-12-04 #653 失败截图 OCR 实测：账号面板里
# 「已签到」conf 1.00 与悬浮提示「本账号今日已签到，明日再来」conf 1.00 同时在场；
# 2026-12-11 #768 实测 5.x 的「每日签到」卡片在领取成功后按钮文案是「已领取」，
# 既不是「已签到」也不是「明日再来」，漏了它就会把成功判成失败）
_TRAE_SIGNED_TEXTS = ("今日已签到", "已签到", "明日再来", "已领取")


def _trae_ui_signed(
    logger: Optional[logging.Logger],
    hwnd: Optional[int],
    ui_texts=None,
) -> Optional[str]:
    """UI 兜底：OCR 窗口找签到成功文案，返回命中的文本（找不到 None）。

    刻意只认"已签到/明日再来"这类**结果态**文案，不认「签到」二字——未签到时
    按钮本身就写着「签到」，认它会立刻假阳性。
    """
    if not hwnd:
        return None
    try:
        from .ocr_click_tester import ocr_window_content

        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception:  # noqa: BLE001 - OCR 失败按"没有证据"处理
        logger.debug("[TRAE] UI OCR 兜底失败", exc_info=True)
        return None
    wants = [
        str(t or "").replace(" ", "")
        for t in (ui_texts or _TRAE_SIGNED_TEXTS)
        if str(t or "").strip()
    ]
    for item in results:
        text = str(item.get("text") or "").replace(" ", "")
        for want in wants:
            if want and want in text:
                return text
    return None


def verify_trae(
    logger: Optional[logging.Logger] = None,
    timeout_sec: int = 30,
    hwnd: Optional[int] = None,
    ui_texts=None,
) -> Tuple[bool, str]:
    """TRAE 每日签到核验：老格式日志 → 新格式日志 + UI → UI 幂等。

    2026-12-04 #653 复盘：TRAE 夜里自动更新到 build 2.3.110868，新版 main.log
    **不再写 ``ttnet fetch response ... 200 OK``**——当天两个会话共 377 / 89 条
    request、0 条 response（此前每天 request:response ≈ 1:1）→ 旧核验按老格式找
    response 行必然失败，可签到其实成功了（失败截图账号面板里「已签到」与
    「本账号今日已签到，明日再来」都在，conf 1.00）。所以证据分三段降级：
      ① 老格式 request+200 OK（最硬）；
      ② 有 claim 请求 + UI 命中已签到文案（新格式的等价证据）；
      ③ 没有 request 但 UI 已签到（当天早先已签，幂等通过）。
    """
    logger = logger or LOGGER
    today = datetime.now().strftime("%Y%m%d")
    end = time.time() + max(1, int(timeout_sec))
    saw_request = False
    saw_claim_response = False
    last_ui_check = 0.0
    ui_hit: Optional[str] = None
    while time.time() < end:
        saw_request = False
        saw_claim_response = False
        for root in trae_log_roots():
            if not root.is_dir():
                continue
            for session in sorted(root.glob(f"{today}*")):
                log = session / "main.log"
                try:
                    if not log.is_file():
                        continue
                    text = _tail(log)
                except OSError:
                    continue
                hit = _trae_claim(text)
                if hit:
                    logger.info("[TRAE] 签到日志命中: %s", hit)
                    return True, "TRAE 签到接口成功（日志）"
                if _trae_claim_request(text):
                    saw_request = True
                if _trae_claim_response(text):
                    saw_claim_response = True
        # UI 兜底：每 3 秒最多扫一次，别把 30s 核验窗口全耗在 OCR 上
        if hwnd and (saw_request or not saw_claim_response):
            if time.time() - last_ui_check >= 3.0:
                last_ui_check = time.time()
                ui_hit = _trae_ui_signed(logger, hwnd, ui_texts)
            if ui_hit:
                if saw_request:
                    logger.info("[TRAE] 日志无 response 行，但 UI 显示: %s", ui_hit)
                    return True, f"TRAE 签到成功（新版日志不落 response 行，UI 显示「{ui_hit}」）"
                logger.info("[TRAE] 无 claim 请求，UI 显示今日已签到: %s", ui_hit)
                return True, f"TRAE 今日稍早已签到（UI 显示「{ui_hit}」）"
        time.sleep(1.0)
    if saw_request and not saw_claim_response:
        return False, (
            "TRAE 日志只有 checkin_credits/claim 请求、没有该请求的 ttnet fetch response 行"
            "（2026-12-04 build 2.3.110868 起客户端不再落该日志），"
            "UI 也没看到「已签到/已领取/明日再来」文案"
        )
    return False, "TRAE 今日日志未找到 checkin_credits/claim 请求或 200 OK"


# ── WorkBuddy 签到日志 ─────────────────────────────────────────────────────
# 2026-12-09：WorkBuddy 的签到是账号级动作（头像菜单气泡 / 左下角卡），
# 判定必须看 App 自己的日志——UI 上的「立即领取 / 今日已领取」是轮换推广卡，
# 只能说明卡片长得像，不能证明账号真领到（12-05~12-08 连续四天 UI 查不到
# 「今日已领取」而 today_checked_in 一直是 false）。
# 日志里的判定证据（%USERPROFILE%/.workbuddy/logs/main.log，JSON 行）：
#   [Checkin] claimDailyCheckin success      领取接口成功（最硬）
#   [Checkin] handleClaim skipped: today...  当天早先已领（幂等通过）
#   [Checkin] fetchCheckinStatus success ... today_checked_in:true  服务端确认已领


def workbuddy_log_path() -> Path:
    """App 主进程日志（Electron main，单位毫秒级写入）。"""
    root = Path(os.environ.get("USERPROFILE") or str(Path.home()))
    return root / ".workbuddy" / "logs" / "main.log"


def _parse_log_ts(value: str) -> Optional[datetime]:
    """解析 ISO8601 UTC 时间戳（日志里是 ``2026-12-08T03:33:54.371Z``）。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text[:23].rstrip("Z"), "%Y-%m-%dT%H:%M:%S.%f")
    except ValueError:
        try:
            return datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return None


def workbuddy_claim_evidence(text: str, since: Optional[datetime] = None) -> Optional[str]:
    """从日志尾部文本里找「今天真的领到」的证据，返回证据说明或 None。

    since 给定时只认该时刻之后的行（本轮流程开始时间），避免把昨天/人工领取
    的旧记录当成自己的成果；省缺时只看内容不看时间（供离线取证用）。
    """
    for line in reversed(str(text or "").splitlines()):
        if "[Checkin]" not in line:
            continue
        if since is not None:
            ts = None
            idx = line.find('"timestamp":"')
            if idx >= 0:
                start = idx + len('"timestamp":"')
                end = line.find('"', start)
                ts = _parse_log_ts(line[start:end]) if end > start else None
            if ts is None or ts < since:
                continue
        if "claimDailyCheckin success" in line:
            return "WorkBuddy 领取接口成功（claimDailyCheckin success）"
        if "handleClaim skipped: today already checked in" in line:
            return "WorkBuddy 今日稍早已领取（handleClaim skipped）"
        if "fetchCheckinStatus success" in line and '"today_checked_in":true' in line:
            return "WorkBuddy 服务端确认今日已领取（today_checked_in=true）"
    return None


def workbuddy_today_checked_in(timeout_sec: int = 0, since: Optional[datetime] = None) -> bool:
    """一次性判断：日志里是否已有今日领取证据（timeout_sec>0 时轮询等待）。"""
    end = time.time() + max(0, int(timeout_sec))
    while True:
        path = workbuddy_log_path()
        text = ""
        try:
            if path.is_file():
                text = _tail(path)
        except OSError:
            text = ""
        if text and workbuddy_claim_evidence(text, since):
            return True
        if time.time() >= end:
            return False
        time.sleep(1.0)


def _log_since_from_epoch(since_epoch: Optional[float]) -> Optional[datetime]:
    """把「本轮流程开始时刻」（本地 epoch）换算成日志用的 UTC 时间。"""
    if not since_epoch:
        return None
    try:
        return datetime.fromtimestamp(float(since_epoch), tz=timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None


def _log_line_timestamp(line: str) -> Optional[datetime]:
    """从 JSON 日志行里取 ``"timestamp":"..."``（取不到返回 None）。"""
    idx = str(line or "").find('"timestamp":"')
    if idx < 0:
        return None
    start = idx + len('"timestamp":"')
    end = line.find('"', start)
    if end <= start:
        return None
    return _parse_log_ts(line[start:end])


# 能用 `pattern` 等待日志的来源（2026-12-10）：只登记有稳定 JSON 行、路径确定的
# App。加新来源时在 resolve_log_source_path 里加一行分支即可。
def resolve_log_source_path(source: str) -> Optional[Path]:
    key = str(source or "").upper()
    if key == "WORKBUDDY":
        return workbuddy_log_path()
    return None


def wait_log_pattern(
    logger: Optional[logging.Logger] = None,
    timeout_sec: int = 20,
    pattern: str = "",
    since: Optional[datetime] = None,
    source: str = "",
) -> Tuple[bool, str]:
    """等日志里出现匹配 ``pattern`` 的行，返回 (是否命中, 说明)。

    2026-12-10 引入：`wait_for_log` 原来只会核验「领没领到」这一种结论，
    但 WorkBuddy 的坑在**点之前**——App 刚启动那几秒还没把签到状态拉回来
    （`[Checkin] refreshStatus -> active` 那条 JSON 行），此时点头像，菜单
    不展开、App 也不自动 `handleClaim`（12-05/07/08/09 四天日志里点击都比
    状态就绪早 2~4s）。固定 `focus_settle_sec` 只能猜秒数，这里改成等真实
    证据：pattern 命中才算就绪。

    ``since`` 给定时只看这之后的行（找不到时间戳的行一律不认），避免拿昨天
    的 `available` 当今天的就绪信号。
    """
    logger = logger or LOGGER
    path = resolve_log_source_path(source)
    if path is None:
        return False, f"日志等待不支持来源: {source or '空'}"
    try:
        regex = re.compile(str(pattern or ""))
    except re.error as exc:
        return False, f"日志等待正则无效: {pattern} ({exc})"
    if not str(pattern or "").strip():
        return False, "日志等待未配置 pattern"
    if since is not None and since.tzinfo is not None:
        # 日志时间戳是 UTC naive；带时区的 since 先统一，免得比较时抛 TypeError。
        since = since.astimezone(timezone.utc).replace(tzinfo=None)
    deadline = time.time() + max(1, int(timeout_sec))
    while True:
        text = ""
        try:
            if path.is_file():
                text = _tail(path)
        except OSError as exc:
            logger.debug("[日志等待] 读取失败: %s", exc)
        for line in reversed(text.splitlines()):
            if not regex.search(line):
                continue
            if since is not None:
                ts = _log_line_timestamp(line)
                if ts is None or ts < since:
                    continue
            return True, f"日志命中 {pattern}: {line.strip()[:180]}"
        if time.time() >= deadline:
            return False, (
                f"{max(1, int(timeout_sec))}s 内日志未出现 {pattern}（{path.name}）"
            )
        time.sleep(1.0)


def verify_workbuddy(
    logger: Optional[logging.Logger] = None,
    timeout_sec: int = 30,
    since_epoch: Optional[float] = None,
) -> Tuple[bool, str]:
    """WorkBuddy 每日领取核验：只看 App 日志，不看轮换卡片文案。

    为什么不再用 UI「今日已领取」：2026-12-05~12-08 连续四天，流程把左下角
    轮换卡上的「立即领取」当成领取入口（点击后 App 侧零 handleClaim），验证步
    再 OCR 找「今日已领取」——卡片轮换后文字消失，报 ❌；而 App 日志里的
    today_checked_in 一直是 false，说明这四天确实一次都没领到。
    日志是唯一能区分「点了但没领到」与「领到了只是卡片换了」的证据。
    """
    logger = logger or LOGGER
    since = _log_since_from_epoch(since_epoch)
    end = time.time() + max(1, int(timeout_sec))
    while time.time() < end:
        path = workbuddy_log_path()
        text = ""
        try:
            if path.is_file():
                text = _tail(path)
        except OSError as exc:
            logger.debug("[WorkBuddy] 读日志失败: %s", exc)
        evidence = workbuddy_claim_evidence(text, since) if text else None
        if evidence:
            logger.info("[WorkBuddy] 日志核验通过: %s", evidence)
            return True, evidence
        time.sleep(1.5)
    horizon = "（仅本轮开始后）" if since else ""
    return False, (
        f"WorkBuddy 日志{horizon}没有今日领取记录"
        "（无 claimDailyCheckin success / today_checked_in=true）"
    )


def verify(
    logger: Optional[logging.Logger] = None,
    source: str = "",
    hwnd: Optional[int] = None,
    scales=None,
    confidences=None,
    step: Optional[dict] = None,
    timeout_sec: int = 30,
) -> Tuple[bool, str]:
    source = str(source or "").upper()
    step = step or {}
    # `pattern` 优先：等的是"某个状态出现了"（如 WorkBuddy 的 uiState:available），
    # 不是"有没有领到"，与各来源固定的领取证据互不影响。
    pattern = str(step.get("pattern") or "").strip()
    if pattern:
        return wait_log_pattern(
            logger,
            timeout_sec,
            pattern,
            _log_since_from_epoch(step.get("since_epoch")),
            source,
        )
    if source == "MINIMAX":
        return verify_minimax(
            logger,
            hwnd,
            scales,
            confidences,
            str(step.get("ui_template") or ""),
            timeout_sec,
            str(step.get("ui_text") or "今日已签到"),
            str(step.get("retry_click_text") or "签到得"),
        )
    if source == "TRAE":
        return verify_trae(
            logger,
            timeout_sec,
            hwnd,
            step.get("ui_texts"),
        )
    if source == "WORKBUDDY":
        return verify_workbuddy(
            logger,
            timeout_sec,
            step.get("since_epoch") if step else None,
        )
    return False, f"不支持的日志核验来源: {source or '空'}"


def act_dismiss_update(ctx):
    """内建动作入口（context 形态）：MiniMax 关闭「更新已来」公告弹窗（非致命）。"""
    try:
        wait_sec = float(ctx.step.get("wait_sec") or 0.0)
    except (TypeError, ValueError):
        wait_sec = 0.0
    dismissed = dismiss_minimax_update_popup(ctx.logger, ctx.hwnd, wait_sec=wait_sec)
    return True, ("已关闭" if dismissed else "未检测到/未关闭（继续）"), ctx.hwnd, ctx.pid


def act_verify_log(ctx):
    """内建动作入口（context 形态）：MiniMax/TRAE/WorkBuddy 以接口日志为准核验。"""
    ok, msg = verify(
        ctx.logger,
        str(ctx.step.get("source") or ""),
        ctx.hwnd,
        ctx.scales,
        ctx.confidences,
        ctx.step,
        int(ctx.step.get("timeout_sec", 30)),
    )
    return bool(ok), str(msg or ""), ctx.hwnd, ctx.pid


def act_wait_for_log(ctx):
    """内建动作入口（context 形态）：以应用自身日志为准的等待/核验步。"""
    step = ctx.step
    hit_ts = ctx.steps_hit_ts or {}
    since_epoch = None
    since_step = str(step.get("since_step") or "").strip()
    if since_step and since_step in hit_ts:
        since_epoch = hit_ts[since_step]
    if since_epoch is None:
        since_epoch = step.get("since_epoch") or ctx.flow_started_ts
    ok, msg = verify(
        ctx.logger,
        str(step.get("source") or ctx.flow_key),
        ctx.hwnd,
        ctx.scales,
        ctx.confidences,
        {**step, "since_epoch": since_epoch},
        int(step.get("timeout_sec", 30)),
    )
    if ok:
        return True, str(msg or ""), ctx.hwnd, ctx.pid
    if bool(step.get("optional_if_missing", False)):
        ctx.logger.warning(
            "[%s] 步骤%s日志等待未命中，按 optional 跳过: %s (%s)",
            ctx.flow_key, ctx.step_no, ctx.name, msg,
        )
        return True, "", ctx.hwnd, ctx.pid
    return False, str(msg or ""), ctx.hwnd, ctx.pid
