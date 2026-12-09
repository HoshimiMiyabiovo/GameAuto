# -*- coding: utf-8 -*-
"""商汤小浣熊「每日积分领取」回归（2026-12-09）。

背景：2026-12-09 用户反馈「小浣熊的积分现在需要手动领取了」。客户端安装包
（`app.asar`）取证确认规则变了：

- i18n `dailyClaimRule`：「每日积分需当天领取，领取后到账，有效期为 7 天。」
  ——打开客户端只让积分可领，不再自动入账（原「打开即关闭」口径失效）。
- 侧栏左下角卡片：「今日积分待领取 300 / 今日 24:00 前领取·领取后可用 7 天 /
  [领取积分]」。
- 点「领取积分」→ `POST /api/web/points/v2/daily-claim/prepare` 拿 claim_token
  → **阿里云验证码（popup 模式、滑块）** → 过验证才 `POST /v2/daily-claim`
  → 卡片就地变「积分已到账 / 我知道了」。

所以本套件锁三件事：
[1] 纯函数：左下区域闸、卡片状态机（claimable/claimed/success/processing/absent）、
    「领取积分」并块点击点换算、验证码与硬失败文案识别；
[2] `claim_daily` 行为（全打桩，不点真鼠标）：卡片缺席幂等成功、已领幂等、
    点按钮→到账成功、命中安全验证→交给人工（超时 fail-closed / 人工拖完→成功）、
    硬失败文案→失败、窗口缺失/用户停止→失败；
[3] 接线与配置契约：内建动作登记 + dispatch 透传参数、两份 flow_configs 的三步
    动作序列、`manual_verify_wait_sec` 可配（0=不等）。

边界（写在这里防止以后有人"顺手"加功能）：**不解验证码**。命中阿里云滑块后只在
`manual_verify_wait_sec` 内等用户自己拖，超时就 fail-closed 报到账失败并保留窗口。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_raccoon_claim_20261209.py -q
"""

import io
import json
import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.raccoon_claim as rc  # noqa: E402
from wool_config_contract import personal_switch_checks, report_personal_switches  # noqa: E402

FAILURES = []

# 测试统一用的小预算（真实值在运行时由流程配置给）：轮询 10ms、验证窗口 50ms。
rc.POLL_INTERVAL_SEC = 0.01
rc.VERIFY_WAIT_SEC = 0.05

RECT = (100, 50, 1000, 800)  # left, top, width, height


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _logger():
    log = logging.getLogger("GameAutomation.test_raccoon_claim")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def blk(text, fx, fy, box=None):
    """造一个 OCR 结果块（center 是屏幕绝对坐标，box 是截图区域局部坐标）。"""
    left, top, w, h = RECT
    item = {"text": text, "center": [int(left + fx * w), int(top + fy * h)], "confidence": 0.95}
    if box is not None:
        item["box"] = box
    return item


def card(*texts):
    """卡片区域的块序列（纵向排布，都在左下角）。"""
    return [blk(t, 0.08, 0.60 + 0.05 * i) for i, t in enumerate(texts)]


CLAIM_CARD = card("今日积分待领取", "300", "今日 24:00 前领取 · 领取后可用 7 天", "领取积分")
SUCCESS_CARD = card("积分已到账", "300", "可用至 2026-12-16 00:00", "我知道了")
CLAIMED_CARD = card("今日积分待领取", "该笔每日积分已领取，请查看积分明细。")
CAPTCHA_POPUP = [blk("安全验证", 0.5, 0.4), blk("请按住滑块，拖动到最右边", 0.5, 0.5)]


class Seq:
    """按调用次序吐快照；用完一直重复最后一个。"""

    def __init__(self, items):
        self.items = list(items)
        self.calls = 0

    def __call__(self, *_a, **_k):
        self.calls += 1
        return self.items[min(self.calls - 1, len(self.items) - 1)]


def run_claim(snapshots, **kwargs):
    """打桩跑一次 claim_daily，返回 (ok, msg, 点击记录, _ocr 调用次数)。"""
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


def expect_click(clicks, fx, fy):
    """点击坐标是否落在预期的窗口相对位置（容 ±2px，center 取整）。"""
    left, top, w, h = RECT
    want = (left + fx * w, top + fy * h)
    if not clicks:
        return False
    _hwnd, lx, ly = clicks[0]
    return abs(lx - (want[0] - left)) <= 2 and abs(ly - (want[1] - top)) <= 2


def test_pure_functions():
    print("[1] 纯函数：区域闸 / 状态机 / 并块点击点 / 验证码与失败文案")

    left_bottom = card("今日积分待领取", "领取积分")
    right_top = [blk("今日积分待领取", 0.85, 0.10), blk("领取积分", 0.85, 0.14)]
    blocks = rc.card_region_blocks(left_bottom + right_top, RECT)
    check("区域闸只留左下角（右上同文案被剔除）", len(blocks) == 2, len(blocks))

    state = rc.card_state(card("今日积分待领取", "领取积分"))
    check("可领态：有锚点 + 领取积分按钮 → claimable", state == "claimable", state)

    state = rc.card_state(CLAIMED_CARD)
    check("已领态（该笔每日积分已领取）→ claimed", state == "claimed", state)

    state = rc.card_state(SUCCESS_CARD)
    check("成功态（积分已到账/我知道了）→ success", state == "success", state)

    state = rc.card_state(card("积分领取处理中，请稍后重试"))
    check("处理中 → processing", state == "processing", state)

    state = rc.card_state(card("今日积分待领取", "300"))
    check("只有锚点没有按钮/终态 → absent", state == "absent", state)

    merged = [blk("今日积分待领取300今日24:00前领取·领取后可用7天领取积分", 0.08, 0.90,
                  box=[10, 600, 410, 720])]
    button = rc.claim_button_block(merged)
    check("并块也能认出「领取积分」按钮", button is not None)
    point = rc.claim_click_point(button) if button else None
    expect_y = int(button["center"][1] + (720 - rc.MERGED_BUTTON_INSET_BOTTOM) - (600 + 720) / 2) if button else None
    check("并块点击点落在块底缘内缩处（不是块中心）", point is not None and point[1] == expect_y, (point, expect_y))

    exact = [blk("领取积分", 0.08, 0.93)]
    check("独立按钮块取中心",
          rc.claim_click_point(rc.claim_button_block(exact)) == (int(100 + 0.08 * 1000), int(50 + 0.93 * 800)),
          rc.claim_click_point(rc.claim_button_block(exact)))

    check("安全验证弹窗整窗可见即命中", rc.captcha_present(CAPTCHA_POPUP) is True)
    check("普通 OCR 文本不误判验证码", rc.captcha_present(SUCCESS_CARD) is False)
    check("卡片区域能认出硬失败文案",
          "领取失败" in rc.error_text(card("领取失败，请稍后重试。"), RECT),
          rc.error_text(card("领取失败，请稍后重试。"), RECT))
    check("窗口中央的同类文案不算卡片失败（区域闸）",
          rc.error_text([blk("领取失败，请稍后重试。", 0.6, 0.3)], RECT) == "",
          rc.error_text([blk("领取失败，请稍后重试。", 0.6, 0.3)], RECT))
    check("常量与客户端 i18n 对齐（领取积分/安全验证/该笔每日积分已领取）",
          rc.CLAIM_BUTTON_TEXT == "领取积分"
          and "安全验证" in rc.CAPTCHA_TEXTS
          and "该笔每日积分已领取" in rc.CLAIMED_TEXTS)


def test_claim_behaviour():
    print("[2] claim_daily 行为（全打桩，不点真鼠标）")

    ok, msg, clicks, _ = run_claim([[blk("新建任务", 0.05, 0.10)]])
    check("卡片缺席但 OCR 正常 → 幂等成功（卡片只在可领时渲染）", ok is True and "未发现" in msg, (ok, msg))
    check("卡片缺席时不点任何东西", clicks == [], clicks)

    ok, msg, clicks, _ = run_claim([[]])
    check("整窗 OCR 全空 → 失败（不拿空结果当「今日已领」）",
          ok is False and "OCR 全空" in msg, (ok, msg))

    ok, msg, clicks, _ = run_claim([CLAIMED_CARD])
    check("卡片显示已领 → 成功且零点击", ok is True and clicks == [] and "已领取" in msg, (ok, msg, clicks))

    ok, msg, clicks, _ = run_claim([SUCCESS_CARD])
    check("上次遗留成功态 → 成功并点掉「我知道了」", ok is True and len(clicks) == 1, (ok, msg, clicks))
    check("「我知道了」点在该按钮中心",
          expect_click(clicks, 0.08, 0.60 + 0.05 * 3), clicks)

    ok, msg, clicks, ocr_calls = run_claim([CLAIM_CARD, CLAIM_CARD, SUCCESS_CARD])
    check("点「领取积分」后看到「积分已到账」→ 成功", ok is True and "领取成功" in msg, (ok, msg, ocr_calls))
    check("先点领取按钮（卡片首行 → 按钮行坐标）",
          len(clicks) >= 1 and expect_click(clicks, 0.08, 0.60 + 0.05 * 3), clicks)
    check("再点「我知道了」收尾（共 2 次点击）", len(clicks) == 2, clicks)

    ok, msg, clicks, _ = run_claim([CLAIM_CARD, CAPTCHA_POPUP])
    check("命中安全验证且人工未完成 → 失败（不假装领到）", ok is False, (ok, msg))
    check("失败文案写明「安全验证/手动拖动滑块」",
          "安全验证" in msg and "滑块" in msg, msg)
    check("验证码阶段不额外点击（不代替人工）", len(clicks) == 1, clicks)

    ok, msg, clicks, _ = run_claim([CLAIM_CARD, CAPTCHA_POPUP, CAPTCHA_POPUP, SUCCESS_CARD])
    check("人工拖完滑块后看到到账 → 成功", ok is True and "领取成功" in msg, (ok, msg))
    check("人工验证完成后仍点了「我知道了」", len(clicks) == 2, clicks)

    ok, msg, clicks, _ = run_claim([CLAIM_CARD, CAPTCHA_POPUP], manual_verify_wait_sec=0)
    check("manual_verify_wait_sec=0 → 一看到验证码就失败退出",
          ok is False and "手动拖动滑块" in msg, (ok, msg))

    ok, msg, clicks, _ = run_claim([CLAIM_CARD, card("领取失败，请稍后重试。")])
    check("点击后出现硬失败文案 → 失败并原样带出", ok is False and "领取失败" in msg, (ok, msg))

    ok, msg, clicks, _ = run_claim([CLAIM_CARD, card("今日积分待领取", "300")])
    check("点击后既无成功也无失败证据 → fail-closed", ok is False and "既没看到" in msg, (ok, msg))

    with patch.object(rc, "_window_rect", lambda hwnd: None):
        ok, msg = rc.claim_daily(_logger(), 1234, card_wait_sec=0.1, manual_verify_wait_sec=0)
    check("拿不到窗口 → 失败", ok is False and "窗口" in msg, msg)

    stop = {"flag": False}

    def _stopper():
        stop["flag"] = True
        return True

    with patch.object(rc, "_window_rect", lambda hwnd: RECT), \
            patch.object(rc, "_ensure_visible", lambda hwnd: (True, "")), \
            patch.object(rc, "_ocr", lambda *a, **k: []), \
            patch.object(rc, "_click", lambda *a, **k: None):
        ok, msg = rc.claim_daily(_logger(), 1234, card_wait_sec=0.2, stop_check=_stopper)
    check("用户停止 → 失败并写明", ok is False and "停止" in msg, msg)


def test_misalign_guard():
    print("[2.5] 点偏防线：点击前纵距 sanity check + 点击后复核补点（2026-12-09 错位实锤回归）")

    # ── 纯函数：锚点-按钮纵距占比 ──
    normal = CLAIM_CARD
    btn = rc.claim_button_block(normal)
    gap = rc.button_gap_from_anchor(normal, btn, RECT)
    check("正常卡片纵距占比 ≈ 0.15（标题→按钮隔 3 行）", gap is not None and abs(gap - 0.15) < 0.01, gap)
    check("正常纵距 → 放行", rc.button_gap_ok(normal, btn, RECT) is True)

    merged = [blk("今日积分待领取300今日24:00前领取·领取后可用7天领取积分", 0.08, 0.90, box=[10, 600, 410, 720])]
    check("并块无法拆行 → 放行（交由点击后复核兜底）",
          rc.button_gap_ok(merged, rc.claim_button_block(merged), RECT) is True)

    only_btn = [blk("领取积分", 0.08, 0.93)]
    check("无锚点行 → 放行（无法校验）",
          rc.button_gap_ok(only_btn, rc.claim_button_block(only_btn), RECT) is True)

    # 错位帧形态（2026-12-09 实锤：按钮相对锚点整体下坠 ~0.35h+）
    mis_btn = blk("领取积分", 0.08, 0.95)
    bad = card("今日积分待领取", "300", "今日 24:00 前领取 · 领取后可用 7 天") + [mis_btn]
    gap = rc.button_gap_from_anchor(bad, mis_btn, RECT)
    check("错位帧纵距占比 ≥ 0.3", gap is not None and gap >= 0.3, gap)
    check("错位帧 → 拦截", rc.button_gap_ok(bad, mis_btn, RECT) is False)

    def frame(anchor_fy, btn_fy):
        """构造一张可领卡片：标题锚点行在 anchor_fy，按钮在 btn_fy（窗口内比例）。"""
        return [
            blk("今日积分待领取", 0.08, anchor_fy),
            blk("300", 0.08, anchor_fy + 0.03),
            blk("今日 24:00 前领取 · 领取后可用 7 天", 0.08, anchor_fy + 0.06),
            blk("领取积分", 0.08, btn_fy),
        ]

    orig = frame(0.62, 0.72)         # 正常帧：纵距 0.10h
    shifted = frame(0.62, 0.79)      # 点击后按钮位移：0.79h（drift 56px ≥ 40 阈值，纵距 0.17h 正常）
    bad_shifted = frame(0.62, 0.90)  # 错位帧：纵距 0.28h 超限

    # ── 行为：点击后复核发现按钮位移 → 用最新帧坐标补点 ──
    ok, msg, clicks, _ = run_claim([orig, shifted, SUCCESS_CARD])
    check("点击后复核发现按钮位移 ≥ 阈值 → 按最新帧补点", ok is True and "领取成功" in msg, (ok, msg))
    check("共 3 次点击：原始点击 + 补点 + 「我知道了」", len(clicks) == 3, clicks)
    check("原始点击落在旧按钮位（0.72h）", expect_click([clicks[0]], 0.08, 0.72), clicks)
    check("补点落在新按钮位（0.79h）", expect_click([clicks[1]], 0.08, 0.79), clicks)

    ok, msg, clicks, _ = run_claim([orig, shifted])
    check("补点后仍无结果 → fail-closed（不无限重试）", ok is False and "既没看到" in msg, (ok, msg))
    check("领取点击共 2 次（原始+补点，CLICK_RETRY_MAX 封顶）", len(clicks) == 2, clicks)

    # 复核帧本身是错位帧（纵距超限）→ 不能拿它的坐标补点
    ok, msg, clicks, _ = run_claim([orig, bad_shifted])
    check("复核帧本身错位 → 不补点、fail-closed", ok is False and len(clicks) == 1, (ok, msg, clicks))

    # 点击前就发现错位帧 → 重抓一帧复核，按新帧点击
    ok, msg, clicks, _ = run_claim([bad_shifted, shifted, SUCCESS_CARD])
    check("点击前检出错位帧 → 重抓复核后按新帧点击", ok is True and "领取成功" in msg, (ok, msg))
    check("首点落在新帧按钮位（0.79h）而非错位帧按钮位", len(clicks) >= 1 and expect_click([clicks[0]], 0.08, 0.79), clicks)

    # 复核帧已进终态 → 不补点，直接进结果判定
    ok, msg, clicks, _ = run_claim([CLAIM_CARD, SUCCESS_CARD])
    check("点击后卡片已是成功态 → 不补点直接核验通过", ok is True and len(clicks) == 2, (ok, msg, clicks))

    check("防线常量与实测对齐（补点阈值 40px / 纵距阈值 0.15-0.25h / 重试 1 次）",
          rc.CLICK_MISALIGN_RETRY_PX == 40
          and 0.15 <= rc.ANCHOR_BUTTON_MAX_GAP_FRAC <= 0.25
          and rc.CLICK_RETRY_MAX == 1,
          (rc.CLICK_MISALIGN_RETRY_PX, rc.ANCHOR_BUTTON_MAX_GAP_FRAC, rc.CLICK_RETRY_MAX))

def test_wiring():
    print("[3] 接线：内建动作登记 / dispatch 透传参数")
    check("raccoon_claim_daily 已登记为内建动作", "raccoon_claim_daily" in ffr._BUILTIN_ACTIONS)

    captured = {}

    def fake_claim(logger, hwnd, **kwargs):
        captured.update(kwargs)
        captured["hwnd"] = hwnd
        return True, "ok"

    step = {
        "name": "领取每日积分（含安全验证交接）",
        "action": "raccoon_claim_daily",
        "card_wait_sec": 40,
        "manual_verify_wait_sec": 60,
        "timeout_sec": 240,
    }
    with patch.object(rc, "claim_daily", fake_claim):
        ok, _msg, hwnd, _pid = ffr._dispatch_step_action(
            logger=_logger(),
            flow_key="RACCOON",
            step=step,
            name=step["name"],
            step_no=2,
            action="raccoon_claim_daily",
            hwnd=4321,
            pid=9876,
            scales=[1.0],
            confidences=[0.9],
            stop_check=None,
        )
    check("dispatch 成功返回并透传 hwnd", ok is True and hwnd == 4321, (ok, hwnd))
    check("card_wait_sec/manual_verify_wait_sec/timeout_sec 透传为数值",
          captured.get("card_wait_sec") == 40.0
          and captured.get("manual_verify_wait_sec") == 60.0
          and captured.get("timeout_sec") == 240,
          captured)

    def failing_claim(logger, hwnd, **kwargs):
        return False, "需要完成安全验证（阿里云滑块）"

    with patch.object(rc, "claim_daily", failing_claim):
        ok, msg, _hwnd, _pid = ffr._dispatch_step_action(
            logger=_logger(),
            flow_key="RACCOON",
            step=step,
            name=step["name"],
            step_no=2,
            action="raccoon_claim_daily",
            hwnd=4321,
            pid=9876,
            scales=[1.0],
            confidences=[0.9],
            stop_check=None,
        )
    check("失败时把原因带成「步骤失败」文案", ok is False and "步骤失败" in msg and "安全验证" in msg, msg)


def test_flow_configs():
    print("[4] 两份 flow_configs 的三步契约")
    expected_actions = ["wait_template", "raccoon_claim_daily", "wool_open_close_app"]
    for name, required in (("flow_configs.example.json", True), ("flow_configs.json", False)):
        p = PROJECT_ROOT / name
        if not required and not p.exists():
            check(f"{name} 不存在则跳过（本机文件）", True)
            continue
        cfg = json.loads(p.read_text(encoding="utf-8"))
        flow = cfg.get("RACCOON")
        check(f"{name}: flow key 存在", flow is not None)
        if flow is None:
            continue
        steps = flow.get("steps") or []
        check(f"{name}: 三步动作序列 = 等主界面/领积分/打开即关闭",
              [s.get("action") for s in steps] == expected_actions,
              [s.get("action") for s in steps])
        if len(steps) < 2:
            continue
        claim_step = steps[1]
        check(f"{name}: 领积分步骤 card_wait_sec>0（冷启动等卡片）",
              float(claim_step.get("card_wait_sec") or 0) > 0, claim_step.get("card_wait_sec"))
        check(f"{name}: 领积分步骤配了 manual_verify_wait_sec（人工过验证码的窗口）",
              "manual_verify_wait_sec" in claim_step, claim_step.get("manual_verify_wait_sec"))
        check(f"{name}: 领积分步骤不给模板/锚点文字（全 OCR 卡片识别）",
              not claim_step.get("template") and not claim_step.get("target_text"), claim_step)
        wait_step = steps[0]
        check(f"{name}: 首步等主界面有候选文字（新建任务等）",
              bool(wait_step.get("target_text")) and wait_step.get("enable_ocr_fallback") is True,
              wait_step.get("target_text"))
        check(f"{name}: 收尾仍是 wool_open_close_app + hold_sec/年龄闸",
              steps[-1].get("action") == "wool_open_close_app"
              and float(steps[-1].get("hold_sec") or 0) > 0
              and float(steps[-1].get("max_process_age_sec") or 0) > 0,
              steps[-1])
        if required:
            check(f"{name}: close_process_on_finish=false（关闭由内建动作按 pid 精确做）",
                  flow.get("close_process_on_finish") is False, flow.get("close_process_on_finish"))
            check(f"{name}: close_process_on_fail=false（失败也不按名清理宿主）",
                  flow.get("close_process_on_fail") is False, flow.get("close_process_on_fail"))
        else:
            for text, ok in personal_switch_checks(name, flow):
                check(text, ok)
            report_personal_switches(
                name, flow,
                close_consequence="小浣熊桌面端用户日常在用，关掉会打断正在开的窗口")
        check(f"{name}: 窗口关键词/进程名未变（商汤小浣熊 / 商汤小浣熊.exe）",
              (flow.get("window_title_keywords") or []) == ["商汤小浣熊"]
              and "商汤小浣熊.exe" in (flow.get("window_process_names") or []),
              (flow.get("window_title_keywords"), flow.get("window_process_names")))


def main():
    test_pure_functions()
    test_claim_behaviour()
    test_misalign_guard()
    test_wiring()
    test_flow_configs()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
