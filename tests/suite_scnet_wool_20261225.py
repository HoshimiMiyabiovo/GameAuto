# -*- coding: utf-8 -*-
"""SCNet 计算服务 每日免费 Tokens 领取回归（2026-12-25）。

覆盖：
[1] 源码接线锁：SCNET 在 WOOL_FLOW_KEYS 排 PHANTHYWORK 之前（2026-12-28 起
    末位让给 PHANTHYWORK）、schema 与 runner 同源、
    scnet_claim_daily 已登记 _BUILTIN_ACTIONS / WOOL_CLAIM_VERIFY_ACTIONS、
    GUI/WebUI meta 与路径配置页向导覆盖全部羊毛流程、WoolFlow friendly_note、
    通知铃铛模板资产存在。
[2] schema 契约（使用内联夹具，不读仓库配置文件）：两步结构零错误、
    wool_required_verify_indices == [1]、optional 终验被拦。
[3] 纯函数状态机：
    - **防误判铁律**：同面板并存「每日免费领 3000 万 Tokens · 立即领取」与
      「超算互联网11.11 年终钜惠 · 已领取」时，必须判 claimable 且点中每日那条，
      绝不能被另一条的「已领取」误判幂等成功；
    - 无上下文的孤立「立即领取」/「已领取」拒认；
    - 多个「立即领取」按距离每日上下文锚点最近选取；
    - v4.4.1「今日已领取」「领取成功」直接判 claimed；
    - 裸「已领取」仅在邻近每日上下文且无「立即领取」时采信；
    - 「正在领取…」「领取结果待确认」判 pending，「领取失败」判 failed；
    - v4.2.2 右上角「活动福利」与 v4.4.1 收件箱「动态」/「活动」区域闸。
[4] claim_daily 行为（全打桩）：
    - 幂等已领（今日已领取）零点击通过；
    - v4.4.1 展开铃铛 → 切「动态」→ 选「活动」→ 点「立即领取」→ 见「领取成功」；
    - v4.2.2 右上角「活动福利」展开 → 点「立即领取」→ 见「今日已领取」；
    - 找不到每日条目（fail-closed）返回 False；
    - 点击后卡在「正在领取… / 领取结果待确认」超时返回 False；
    - 点击后明确「领取失败」返回 False；
    - 铃铛定位模板命中优先，失配走固定窄栏偏移兜底。
"""

from __future__ import annotations

import io
import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.scnet_claim as sclaim  # noqa: E402
from game_auto.services import launch_task_catalog as catalog  # noqa: E402
from wool_config_contract import setup_wizard_flow_exe_checks  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("suite_scnet_wool")
LOGGER.addHandler(logging.NullHandler())
LOGGER.propagate = False

KEY = "SCNET"
RECT = (0, 0, 1920, 1080)


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  <- {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _blk(text: str, fx: float, fy: float) -> dict:
    left, top, w, h = RECT
    cx = int(left + fx * w)
    cy = int(top + fy * h)
    return {
        "text": text,
        "center": [cx, cy],
        "box": [cx - 40, cy - 12, cx + 40, cy + 12],
        "confidence": 0.96,
    }


def test_wiring():
    print("[1] 接线锁")
    check("WOOL_FLOW_KEYS 含 SCNET", KEY in btr.WOOL_FLOW_KEYS, btr.WOOL_FLOW_KEYS)
    check("WOOL_FLOW_KEYS 中 SCNET 在 PHANTHYWORK 之前（2026-12-28 PHANTHYWORK 接入后让出末位，末位锁移交 phanthywork 套件）",
          "PHANTHYWORK" in btr.WOOL_FLOW_KEYS
          and btr.WOOL_FLOW_KEYS.index(KEY) < btr.WOOL_FLOW_KEYS.index("PHANTHYWORK"),
          btr.WOOL_FLOW_KEYS)
    check("schema 与 runner 同源", list(schema.WOOL_FLOW_KEYS) == list(btr.WOOL_FLOW_KEYS))
    check("scnet_claim_daily 已登记 _BUILTIN_ACTIONS", "scnet_claim_daily" in ffr._BUILTIN_ACTIONS)
    check(
        "scnet_claim_daily 已登记 WOOL_CLAIM_VERIFY_ACTIONS",
        "scnet_claim_daily" in schema.WOOL_CLAIM_VERIFY_ACTIONS,
    )
    check("scnet_claim.claim_daily 可导入", callable(getattr(sclaim, "claim_daily", None)))

    from game_auto.ui.bridge_views.automation import AutomationView

    check(
        "GUI _WOOL_FLOW_META 含 SCNET",
        AutomationView._WOOL_FLOW_META.get(KEY) == "SCNet 计算服务 每日领取",
        AutomationView._WOOL_FLOW_META.get(KEY),
    )
    webui_src = (PROJECT_ROOT / "src/game_auto/ui/webui/api/wool.py").read_text(encoding="utf-8")
    check("WebUI meta 含 SCNET", '"SCNET"' in webui_src)
    note = str(catalog.STANDALONE_TASK_APPS.get("WoolFlow", {}).get("friendly_note") or "")
    check("WoolFlow friendly_note 提及 SCNet", "SCNet" in note, note)
    for text, ok in setup_wizard_flow_exe_checks(PROJECT_ROOT, btr.WOOL_FLOW_KEYS):
        check(text, ok)
    bell_asset = PROJECT_ROOT / "assets" / "templates" / "scnet-通知铃铛.png"
    check("通知铃铛模板资产存在且非空", bell_asset.is_file() and bell_asset.stat().st_size > 0)


def test_schema_contract():
    print("[2] schema 契约（内联夹具）")
    sample = {
        "enabled": True,
        "window_title_keywords": ["计算服务"],
        "window_process_names": ["计算服务.exe"],
        "reuse_existing_window": True,
        "close_process_on_finish": False,
        "close_process_on_fail": False,
        "steps": [
            {"name": "等待 SCNet 主界面", "action": "wait_template", "target_text": ["新建任务"]},
            {"name": "领取每日免费 Tokens", "action": "scnet_claim_daily", "timeout_sec": 90},
        ],
    }
    errs = schema.errors(schema.validate_flow_config(sample, KEY, check_templates=False))
    check("内联配置零校验错误", errs == [], errs)
    check(
        "强制终验步指向 scnet_claim_daily",
        schema.wool_required_verify_indices(sample, KEY) == [1],
        schema.wool_required_verify_indices(sample, KEY),
    )

    bad = dict(sample, steps=[sample["steps"][0], dict(sample["steps"][1], optional_if_missing=True)])
    bad_errs = schema.errors(schema.validate_flow_config(bad, KEY, check_templates=False))
    check("终验步改为 optional 被拦截", bool(bad_errs), bad_errs)


def test_pure_state_machine():
    print("[3] 纯函数状态机与防误判铁律")
    # 双活动并存（v4.2.2 截图真实形态）：每日未领 + 年终钜惠已领取
    dual_unclaimed = [
        _blk("活动福利", 0.78, 0.14),
        _blk("每日免费领 3000 万 Tokens", 0.78, 0.21),
        _blk("立即领取", 0.92, 0.25),
        _blk("超算互联网11.11 年终钜惠", 0.78, 0.35),
        _blk("已领取", 0.74, 0.40),
    ]
    check("双活动并存判定 claimable（不被年终钜惠「已领取」误导）",
          sclaim.panel_state(dual_unclaimed, RECT) == "claimable")
    btn = sclaim.find_claim_button(dual_unclaimed, RECT)
    check("选中「立即领取」按钮坐标正确", btn is not None and btn["text"] == "立即领取", btn)

    # 无上下文孤立按钮/已领取一律拒认
    isolated = [_blk("立即领取", 0.5, 0.5)]
    check("无上下文孤立「立即领取」拒认", sclaim.find_claim_button(isolated, RECT) is None)
    isolated_claimed = [_blk("已领取", 0.5, 0.5)]
    check("无每日上下文裸「已领取」判 absent",
          sclaim.panel_state(isolated_claimed, RECT) == "absent")

    # 多个立即领取时选距离每日上下文最近的
    multi_btn = [
        _blk("每日免费领 3000 万 Tokens", 0.20, 0.70),
        _blk("立即领取", 0.25, 0.74),
        _blk("其他推广活动", 0.20, 0.30),
        _blk("立即领取", 0.25, 0.32),
    ]
    picked = sclaim.find_claim_button(multi_btn, RECT)
    check("多按钮优先选靠近每日免费领的「立即领取」",
          picked is not None and picked["center"][1] == int(0.74 * 1080), picked)

    # 远处的裸「已领取」不认作每日已领
    far_claimed = [
        _blk("每日免费领 3000 万 Tokens", 0.78, 0.21),
        _blk("已领取", 0.20, 0.80),
    ]
    check("远离每日锚点的裸「已领取」不误判 claimed",
          sclaim.panel_state(far_claimed, RECT) == "absent")

    # 邻近每日锚点的裸「已领取」（无立即领取）判 claimed
    near_claimed = [
        _blk("每日免费领 3000 万 Tokens", 0.78, 0.21),
        _blk("已领取", 0.78, 0.26),
    ]
    check("邻近每日锚点的裸「已领取」判 claimed",
          sclaim.panel_state(near_claimed, RECT) == "claimed")

    # v4.4.1 无歧义证据
    check("「今日已领取」直接判 claimed",
          sclaim.panel_state([_blk("今日已领取", 0.2, 0.8)], RECT) == "claimed")
    check("「领取成功」toast 直接判 claimed",
          sclaim.panel_state([_blk("领取成功", 0.5, 0.1)], RECT) == "claimed")
    check("「正在领取…」判 pending",
          sclaim.panel_state([_blk("正在领取…", 0.2, 0.8)], RECT) == "pending")
    check("「领取结果待确认」判 pending",
          sclaim.panel_state([_blk("领取结果待确认", 0.2, 0.8)], RECT) == "pending")
    check("「领取失败」判 failed",
          sclaim.panel_state([_blk("领取失败", 0.2, 0.8)], RECT) == "failed")
    check("空 OCR 判 absent（fail-closed）", sclaim.panel_state([], RECT) == "absent")

    # 入口定位纯函数
    v422_top = [_blk("活动福利", 0.86, 0.06)]
    check("v4.2.2 右上角「活动福利」命中", sclaim.find_welfare_trigger(v422_top, RECT) is not None)
    chat_mention = [_blk("活动福利", 0.40, 0.50)]
    check("聊天区同名「活动福利」不误命中触发器",
          sclaim.find_welfare_trigger(chat_mention, RECT) is None)

    inbox_frame = [
        _blk("通知与动态", 0.12, 0.55),
        _blk("任务", 0.08, 0.60),
        _blk("动态", 0.14, 0.60),
        _blk("活动", 0.10, 0.66),
    ]
    check("收件箱展开识别 True", sclaim.is_inbox_open(inbox_frame))
    check("收件箱「动态」页签命中", sclaim.find_updates_tab(inbox_frame, RECT) is not None)
    check("收件箱「活动」筛选命中", sclaim.find_activity_filter(inbox_frame, RECT) is not None)
    no_inbox = [_blk("动态", 0.14, 0.60), _blk("活动", 0.10, 0.66)]
    check("收件箱未开时拒认「动态/活动」",
          sclaim.find_updates_tab(no_inbox, RECT) is None
          and sclaim.find_activity_filter(no_inbox, RECT) is None)


def _run_claim(frames, bell_hit=None):
    """按序列喂 OCR 帧给 claim_daily，记录所有点击坐标。"""
    idx = {"i": 0}
    clicks = []

    def fake_ocr(_logger, _hwnd):
        i = min(idx["i"], len(frames) - 1)
        idx["i"] += 1
        return frames[i]

    def fake_click(_hwnd, lx, ly):
        clicks.append((lx, ly))

    def fake_locate(*_a, **_k):
        return bell_hit

    with patch.object(sclaim, "_window_rect", lambda _hwnd: RECT), \
            patch.object(sclaim, "_ensure_visible", lambda _hwnd: (True, "")), \
            patch.object(sclaim, "_ocr", fake_ocr), \
            patch.object(sclaim, "_click", fake_click), \
            patch.object(sclaim, "_sleep", lambda _s, _sc=None: True), \
            patch.object(sclaim, "wait_for_ocr", _fake_wait_factory(fake_ocr)), \
            patch.object(ffr, "_locate_template_on_screen", fake_locate):
        ok, msg = sclaim.claim_daily(LOGGER, 1234, timeout_sec=30)
    return ok, msg, clicks


def _fake_wait_factory(fake_ocr):
    def _wait(logger, hwnd, judge, timeout_sec, interval, stop_check=None, ocr=None):
        del logger, timeout_sec, interval, stop_check
        for _ in range(5):
            res = judge((ocr or fake_ocr)(None, hwnd))
            if res is not None:
                return res
        return None
    return _wait


def test_claim_flows():
    print("[4] claim_daily 行为测试（全打桩）")

    # 1) 幂等已领：零点击
    ok, msg, clicks = _run_claim([
        [_blk("每日免费领", 0.15, 0.80), _blk("今日已领取", 0.15, 0.86)],
    ])
    check("今日已领取 → 幂等成功且零点击", ok and not clicks and "已领取" in msg, (ok, msg, clicks))

    # 2) v4.4.1 完整流程：铃铛（模板命中）→ 动态 → 活动 → 立即领取 → 领取成功
    bell_center = (34, 998)
    frames_v441 = [
        [_blk("新建任务", 0.1, 0.1)],  # 初始无活动卡
        [_blk("新建任务", 0.1, 0.1)],  # _open_activity_surface 首扫
        [_blk("通知与动态", 0.12, 0.55), _blk("动态", 0.14, 0.60)],  # 点铃铛后
        [_blk("通知与动态", 0.12, 0.55), _blk("活动", 0.10, 0.66)],  # 切动态后
        [_blk("通知与动态", 0.12, 0.55), _blk("每日免费领 3000 万 Tokens", 0.15, 0.72),
         _blk("立即领取", 0.22, 0.78)],  # 选活动后
        [_blk("领取成功", 0.50, 0.10), _blk("今日已领取", 0.22, 0.78)],  # 点击后核验
    ]
    ok, msg, clicks = _run_claim(frames_v441, bell_hit={"center": bell_center})
    check("v4.4.1 全链路领取成功", ok and "领取成功" in msg, (ok, msg, clicks))
    check("v4.4.1 首击模板命中的铃铛且点击顺序正确",
          len(clicks) == 4 and clicks[0] == bell_center, clicks)

    # 3) v4.2.2 兼容：右上角活动福利 → 双活动并存点立即领取 → 今日已领取
    frames_v422 = [
        [_blk("活动福利", 0.86, 0.06)],
        [_blk("活动福利", 0.86, 0.06)],
        [_blk("活动福利", 0.78, 0.14), _blk("每日免费领 3000 万 Tokens", 0.78, 0.21),
         _blk("立即领取", 0.92, 0.25), _blk("年终钜惠", 0.78, 0.35), _blk("已领取", 0.74, 0.40)],
        [_blk("每日免费领 3000 万 Tokens", 0.78, 0.21), _blk("今日已领取", 0.92, 0.25)],
    ]
    ok, msg, clicks = _run_claim(frames_v422)
    check("v4.2.2 双活动并存链路领取成功", ok, (ok, msg, clicks))
    check("v4.2.2 先点活动福利再点立即领取", len(clicks) == 2, clicks)

    # 4) 模板失配时走固定窄栏坐标兜底
    pt = sclaim.find_bell_point(LOGGER, 1234, (100, 50, 1200, 800))
    check("铃铛兜底坐标按窗口左下固定偏移计算",
          pt == (100 + sclaim.BELL_FALLBACK_X, 50 + 800 - sclaim.BELL_FALLBACK_FROM_BOTTOM), pt)

    # 5) 找不到每日条目 → fail-closed 失败
    ok, msg, _clicks = _run_claim([[_blk("新建任务", 0.1, 0.1)]])
    check("找不到每日条目 → fail-closed 失败", not ok, (ok, msg))

    # 6) 点击后卡在待确认 → 超时失败
    frames_pending = [
        [_blk("活动福利", 0.78, 0.14), _blk("每日免费领", 0.78, 0.21), _blk("立即领取", 0.92, 0.25)],
        [_blk("活动福利", 0.78, 0.14), _blk("领取结果待确认", 0.78, 0.21)],
    ]
    ok, msg, _clicks = _run_claim(frames_pending)
    check("待确认超时 → fail-closed 失败", not ok and "待确认" in msg, (ok, msg))

    # 7) 点击后返回领取失败 → 失败
    frames_failed = [
        [_blk("活动福利", 0.78, 0.14), _blk("每日免费领", 0.78, 0.21), _blk("立即领取", 0.92, 0.25)],
        [_blk("活动福利", 0.78, 0.14), _blk("领取失败", 0.78, 0.21)],
    ]
    ok, msg, _clicks = _run_claim(frames_failed)
    check("领取失败文案 → 失败", not ok and "领取失败" in msg, (ok, msg))


def main():
    test_wiring()
    test_schema_contract()
    test_pure_state_machine()
    test_claim_flows()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
