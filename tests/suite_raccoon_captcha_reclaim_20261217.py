# -*- coding: utf-8 -*-
"""小浣熊签到「关掉滑块弹窗 → 重新点领取积分」回归（2026-12-17）。

用户口径：阿里云安全验证（滑块）弹窗可以点右上角 × 关掉，然后重新点
「领取积分」再领一次。实现（runtime/raccoon_claim.py）：

- 命中安全验证后不再原地等人工：`captcha_close_point` 定位弹窗右上角 ×
  （优先当帧 OCR 里与标题同排右侧的 ×/X 字形块；漏认时按「标题中心 +
  0.20w」外推）→ `_click`（human_move）点 × → 轮询复核弹窗特征消失 →
  卡片回到可领态后重新点「领取积分」，最多 `CAPTCHA_RETRY_MAX` 次；
- 仍弹验证码 / × 关不掉 / 重试用完 → 退回旧口径：按 `manual_verify_wait_sec`
  等人工拖滑块，超时 fail-closed（不解验证码、不伪造参数）。

本套件锁行为：
  [1] 纯函数：× 定位（字形块/外推/排除窗口标题栏 X 与左侧字形/无标题 None）；
  [2] 行为：关弹窗→重领→到账成功（点击顺序 领取→×→领取→我知道了）、
      OCR 漏认 × 外推点也能关、关掉后直接成功态、重试用完退人工兜底失败、
      关掉后卡片不回可领态则放弃重领；
  [3] `_close_captcha_popup`：点 × 后复核弹窗消失、定位不到不点、关不掉返回 False。

跑法：.venv\\Scripts\\python.exe tests\\suite_raccoon_captcha_reclaim_20261217.py
"""

import io
import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.raccoon_claim as rc  # noqa: E402

FAILURES = []

# 测试统一用的小预算（真实值见模块常量）：轮询 10ms、验证窗口 50ms、关窗/回可领复核 50ms。
rc.POLL_INTERVAL_SEC = 0.01
rc.VERIFY_WAIT_SEC = 0.05
rc.CAPTCHA_CLOSE_WAIT_SEC = 0.05
rc.CAPTCHA_CLOSE_SETTLE_SEC = 0.01
rc.CAPTCHA_RECLAIM_WAIT_SEC = 0.05

RECT = (100, 50, 1000, 800)  # left, top, width, height


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _logger():
    log = logging.getLogger("GameAutomation.test_raccoon_captcha_reclaim")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def blk(text, fx, fy):
    """造一个 OCR 结果块（center 是屏幕绝对坐标：区域原点 + 窗口内比例）。"""
    left, top, w, h = RECT
    return {"text": text, "center": [int(left + fx * w), int(top + fy * h)], "confidence": 0.95}


def card(*texts):
    return [blk(t, 0.08, 0.60 + 0.05 * i) for i, t in enumerate(texts)]


CLAIM_CARD = card("今日积分待领取", "300", "今日 24:00 前领取 · 领取后可用 7 天", "领取积分")
SUCCESS_CARD = card("积分已到账", "300", "可用至 2026-12-16 00:00", "我知道了")
MAIN_PAGE = [blk("新建任务", 0.05, 0.10)]

# 安全验证弹窗：标题 (0.5, 0.4)、滑块提示 (0.5, 0.5)、× 在标题同排右侧 (0.7, 0.4)。
CAPTCHA_POPUP = [
    blk("请完成安全验证", 0.5, 0.4),
    blk("请按住滑块，拖动到最右边", 0.5, 0.5),
    blk("×", 0.7, 0.4),
]
# 同款弹窗但 OCR 漏认 ×：关窗点靠「标题中心 + 0.20w」外推（同样落在 0.7w, 0.4h）。
CAPTCHA_POPUP_NO_X = [
    blk("请完成安全验证", 0.5, 0.4),
    blk("请按住滑块，拖动到最右边", 0.5, 0.5),
]


class Seq:
    """按调用次序吐快照；用完一直重复最后一个。"""

    def __init__(self, items):
        self.items = list(items)
        self.calls = 0

    def __call__(self, *_a, **_k):
        self.calls += 1
        return self.items[min(self.calls - 1, len(self.items) - 1)]


def run_claim(snapshots, **kwargs):
    """打桩跑一次 claim_daily，返回 (ok, msg, 点击记录, OCR 调用次数)。"""
    clicks = []
    ocr = Seq(snapshots) if not callable(snapshots) else snapshots

    def fake_click(hwnd, lx, ly):
        clicks.append((int(hwnd), int(lx), int(ly)))

    defaults = dict(timeout_sec=60, card_wait_sec=0.3, manual_verify_wait_sec=0.05)
    defaults.update(kwargs)
    with patch.object(rc, "_window_rect", lambda hwnd: RECT), \
            patch.object(rc, "_ensure_visible", lambda hwnd: (True, "")), \
            patch.object(rc, "_ocr", ocr), \
            patch.object(rc, "_click", fake_click):
        ok, msg = rc.claim_daily(_logger(), 1234, **defaults)
    return ok, msg, clicks, ocr.calls


def click_at(clicks, idx, fx, fy):
    """第 idx 次点击是否落在窗口内比例坐标 (fx, fy)（容 ±2px；点击记录是窗口局部坐标）。"""
    if len(clicks) <= idx:
        return False
    _hwnd, lx, ly = clicks[idx]
    return abs(lx - fx * RECT[2]) <= 2 and abs(ly - fy * RECT[3]) <= 2


def test_close_point_pure():
    print("[1] 纯函数：安全验证弹窗 × 定位")

    title_fx, title_fy = 0.5, 0.4
    title_only = [blk("请完成安全验证", title_fx, title_fy)]
    point = rc.captcha_close_point(title_only, RECT)
    want = (int(RECT[0] + (title_fx + rc.CAPTCHA_CLOSE_DX_FRAC) * RECT[2]), int(RECT[1] + title_fy * RECT[3]))
    check("漏认 × 时按标题中心 + 0.20w 同排外推", point == want, (point, want))

    with_glyph = title_only + [blk("×", 0.72, 0.405)]
    point = rc.captcha_close_point(with_glyph, RECT)
    glyph_center = (int(RECT[0] + 0.72 * RECT[2]), int(RECT[1] + 0.405 * RECT[3]))
    check("同排右侧的 × 字形块优先（取实际字形坐标，不是外推）", point == glyph_center, (point, glyph_center))

    with_titlebar_x = title_only + [blk("X", 0.95, 0.02)]
    point = rc.captcha_close_point(with_titlebar_x, RECT)
    check("窗口标题栏的关闭 X（窗口最顶端）不入选 → 仍走外推", point == want, (point, want))

    left_glyph = title_only + [blk("×", 0.3, 0.4)]
    check("标题左侧的 × 不算（防止点到页面其它关闭钮）",
          rc.captcha_close_point(left_glyph, RECT) == want, rc.captcha_close_point(left_glyph, RECT))

    far_glyph = [blk("安全验证", 0.2, 0.4), blk("×", 0.9, 0.4)]
    point = rc.captcha_close_point(far_glyph, RECT)
    want_far = (int(RECT[0] + (0.2 + rc.CAPTCHA_CLOSE_DX_FRAC) * RECT[2]), int(RECT[1] + 0.4 * RECT[3]))
    check("超出 0.45w 的远字形不入选 → 外推", point == want_far, (point, want_far))

    truncated = [blk("完成安全验证", title_fx, title_fy)]
    check("标题被 OCR 截断成「完成安全验证」也认", rc.captcha_title_block(truncated) is not None)

    check("无弹窗标题 → None（调用方放弃自动关闭）",
          rc.captcha_close_point([blk("请按住滑块，拖动到最右边", 0.5, 0.5)], RECT) is None)
    check("没有窗口矩形 → None", rc.captcha_close_point(with_glyph, None) is None)

    check("关窗重领常量合理（重试 ≥1、外推偏移 0.15~0.25w）",
          rc.CAPTCHA_RETRY_MAX >= 1 and 0.15 <= rc.CAPTCHA_CLOSE_DX_FRAC <= 0.25,
          (rc.CAPTCHA_RETRY_MAX, rc.CAPTCHA_CLOSE_DX_FRAC))


def test_close_popup_helper():
    print("[1.5] _close_captcha_popup：点 × → 复核弹窗消失")

    clicks = []
    seq = Seq([CAPTCHA_POPUP, CLAIM_CARD])
    with patch.object(rc, "_ocr", seq), patch.object(rc, "_click", lambda *a: clicks.append(a)):
        ok = rc._close_captcha_popup(_logger(), 1234, RECT, CAPTCHA_POPUP)
    check("点 × 后复核弹窗消失 → True", ok is True, ok)
    check("点击落在 × 字形块（窗口局部坐标 0.7w, 0.4h）",
          len(clicks) == 1 and clicks[0] == (1234, 700, 320), clicks)

    clicks = []
    with patch.object(rc, "_ocr", Seq([CAPTCHA_POPUP])), patch.object(rc, "_click", lambda *a: clicks.append(a)):
        ok = rc._close_captcha_popup(_logger(), 1234, RECT, CAPTCHA_POPUP)
    check("点 × 后弹窗一直在 → False（交回人工兜底）", ok is False, ok)

    clicks = []
    with patch.object(rc, "_ocr", Seq([CLAIM_CARD])), patch.object(rc, "_click", lambda *a: clicks.append(a)):
        ok = rc._close_captcha_popup(_logger(), 1234, RECT, CLAIM_CARD)
    check("帧里没有弹窗标题 → 不点、返回 False", ok is False and clicks == [], (ok, clicks))


def test_reclaim_success():
    print("[2] 关掉滑块弹窗 → 重新点「领取积分」→ 到账成功")

    frames = [
        CLAIM_CARD,      # 1 Phase 0 首帧：可领
        CAPTCHA_POPUP,   # 2 点完领取后的复核帧：弹窗已出
        CAPTCHA_POPUP,   # 3 结果判定：见验证码立即返回
        CAPTCHA_POPUP,   # 4 定位 × 的当帧
        CLAIM_CARD,      # 5 点 × 后复核：弹窗已关（卡片回到可领）
        CLAIM_CARD,      # 6 关窗后重扫：可领 → 重新点击
        SUCCESS_CARD,    # 7 重领后复核帧：直接到账
        SUCCESS_CARD,    # 8 结果判定：成功态
    ]
    ok, msg, clicks, _ = run_claim(frames)
    check("关窗重领后看到「积分已到账」→ 成功", ok is True and "领取成功" in msg, (ok, msg))
    check("共 4 次点击：领取 → 弹窗 × → 重新领取 → 我知道了", len(clicks) == 4, clicks)
    check("第 1 次点「领取积分」", click_at(clicks, 0, 0.08, 0.75), clicks[:2])
    check("第 2 次点弹窗 ×（标题同排右侧字形块）", click_at(clicks, 1, 0.7, 0.4), clicks[:2])
    check("第 3 次关窗后重新点「领取积分」", click_at(clicks, 2, 0.08, 0.75), clicks[1:3])
    check("第 4 次点成功态「我知道了」收尾", click_at(clicks, 3, 0.08, 0.75), clicks[2:])

    frames_no_x = [
        CLAIM_CARD,
        CAPTCHA_POPUP_NO_X,
        CAPTCHA_POPUP_NO_X,
        CAPTCHA_POPUP_NO_X,
        CLAIM_CARD,
        CLAIM_CARD,
        SUCCESS_CARD,
        SUCCESS_CARD,
    ]
    ok, msg, clicks, _ = run_claim(frames_no_x)
    check("OCR 漏认 × 字形 → 按标题外推点关窗，重领仍成功", ok is True and len(clicks) == 4, (ok, msg, clicks))
    check("外推关窗点也落在弹窗右上角（0.7w, 0.4h）", click_at(clicks, 1, 0.7, 0.4), clicks[:2])

    frames_success_after_close = [
        CLAIM_CARD,
        CAPTCHA_POPUP,
        CAPTCHA_POPUP,
        CAPTCHA_POPUP,
        SUCCESS_CARD,    # 点 × 后弹窗消失，卡片已是成功态（主判据在关窗复核帧 + 重扫帧）
        SUCCESS_CARD,
    ]
    ok, msg, clicks, _ = run_claim(frames_success_after_close)
    check("关掉弹窗后卡片直接是成功态 → 成功并点掉「我知道了」",
          ok is True and "领取成功" in msg and len(clicks) == 3, (ok, msg, clicks))
    check("第 2 次是关窗 ×、第 3 次直接是「我知道了」收尾（不再重复点「领取积分」）",
          click_at(clicks, 1, 0.7, 0.4) and click_at(clicks, 2, 0.08, 0.75), clicks)


def test_retry_exhausted_fallback():
    print("[2.5] 重试用完仍弹验证码 → 退回人工兜底 fail-closed")

    frames = [
        CLAIM_CARD,      # 1 Phase 0
        CAPTCHA_POPUP,   # 2 点后复核
        CAPTCHA_POPUP,   # 3 判定 → 第 1 次关窗
        CAPTCHA_POPUP,   # 4 定位 ×
        CLAIM_CARD,      # 5 弹窗已关
        CLAIM_CARD,      # 6 重新点击（第 2 次领取）
        CAPTCHA_POPUP,   # 7 重领后复核
        CAPTCHA_POPUP,   # 8 判定 → 第 2 次关窗
        CAPTCHA_POPUP,   # 9 定位 ×
        CLAIM_CARD,      # 10 弹窗已关
        CLAIM_CARD,      # 11 重新点击（第 3 次领取）
        CAPTCHA_POPUP,   # 12 重领后复核
        CAPTCHA_POPUP,   # 13 判定：重试用完 → 不再关窗，转人工兜底
    ]
    ok, msg, clicks, _ = run_claim(frames)
    check("重试用完仍弹验证码且人工未完成 → 失败（不假装领到）", ok is False, (ok, msg))
    check("失败文案写明「安全验证/手动拖动滑块」", "安全验证" in msg and "滑块" in msg, msg)
    check("共 5 次点击：领取→×→领取→×→领取（重试上限封顶，弹窗留给人工）",
          len(clicks) == 5, clicks)
    check("点击顺序交替：领取(0.08w,0.75h) 与 ×(0.7w,0.4h)",
          click_at(clicks, 0, 0.08, 0.75) and click_at(clicks, 1, 0.7, 0.4)
          and click_at(clicks, 2, 0.08, 0.75) and click_at(clicks, 3, 0.7, 0.4)
          and click_at(clicks, 4, 0.08, 0.75), clicks)


def test_reclaim_not_claimable():
    print("[2.6] 关窗后卡片未回到可领态 → 放弃自动重领")

    frames = [
        CLAIM_CARD,
        CAPTCHA_POPUP,
        CAPTCHA_POPUP,
        CAPTCHA_POPUP,
        CLAIM_CARD,
        MAIN_PAGE,       # 之后一直是主界面（卡片不在）
    ]
    ok, msg, clicks, _ = run_claim(frames)
    check("关窗后卡片一直不可领 → 不再点击、不判成功", ok is False and len(clicks) == 2, (ok, msg, clicks))
    check("没有凭空点「领取积分」或「我知道了」",
          click_at(clicks, 0, 0.08, 0.75) and click_at(clicks, 1, 0.7, 0.4), clicks)


def main():
    test_close_point_pure()
    test_close_popup_helper()
    test_reclaim_success()
    test_retry_exhausted_fallback()
    test_reclaim_not_claimable()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
