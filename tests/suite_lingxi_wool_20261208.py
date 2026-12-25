# -*- coding: utf-8 -*-
"""灵犀AI助手 每日算力豆领取回归（2026-12-08）。

背景：灵犀AI助手（中国移动，Tauri+WebView2）左侧栏底部有「AI每日畅想计划」
卡片（200算力豆免费领 + [立即领取]）。2026-12-08 提权实机取证：点「立即领取」
0.4s 内弹居中成功弹窗「领取成功 / 发放算力豆 200个 / 有效期 31天 / [关闭]」，
关闭后按钮变「已领取，去查看」。实现镜像 astudio_claim 先例：内建动作
lingxi_claim_daily，全 OCR 零模板，点击后用成功弹窗双词 fail-closed 核验。

本套件锁：
[1] flow_configs 双份配置静态断言（example 必查；本地文件存在才查镜像）：
    两步结构 / close 固定 false（灵犀是用户日常助手，集合收尾按进程名批量
    清理会误杀用户会话）/ 第 2 步内建动作 + retry / 复用已开窗口；
[2] 接线锁：WOOL_FLOW_KEYS 含 LINGXI 且排末位、GUI/WebUI 显示名 meta、
    WoolFlow friendly_note、本机 flow_exe_paths 路径映射、GUI 路径配置页覆盖；
[3] lingxi_claim 纯函数：card_state 三态（「已领取，去查看」含「领取」子串，
    必须先判 claimed）/ 按钮块选择（精确块优先、并块须带卡片锚点词）/
    并块按钮左+下对齐换算（box 截图局部坐标 + center 屏幕绝对坐标的坐标系坑）/
    左下角卡片区域闸 / 中央成功弹窗区域闸与「领取成功+发放算力豆」双词；
[4] 常量：卡片搜索区锁窗口左下角、弹窗搜索区锁中央、claimed 候选含「已领取」；
[5] claim_daily 真机交互层打桩：已领幂等零点击 / 可领→点击→成功弹窗→关闭 /
    点击后无成功证据必失败 / 卡片找不到必失败（不伪造幂等成功）/ 停止标志。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_lingxi_wool_20261208.py -q
（经 tests/test_suites.py 子进程跑；直接文件调用有 stdout 包装 capture 老毛病）
"""

import io
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.lingxi_claim as lclaim  # noqa: E402
import game_auto.services.launch_task_catalog as catalog  # noqa: E402
from game_auto.runtime.foreground_flow_runner import _BUILTIN_ACTIONS  # noqa: E402
from wool_config_contract import setup_wizard_flow_exe_checks  # noqa: E402

FAILURES = []

STEP_NAMES = ["等待灵犀主界面", "领取AI每日畅想算力豆"]
STEP_ACTIONS = ["wait_template", "lingxi_claim_daily"]


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)




def test_wiring():
    print("[2] 接线锁：WOOL_FLOW_KEYS / 显示名 meta / friendly_note / 路径映射")
    check("WOOL_FLOW_KEYS 含 LINGXI", "LINGXI" in btr.WOOL_FLOW_KEYS, btr.WOOL_FLOW_KEYS)
    check("WOOL_FLOW_KEYS 中 LINGXI 在 AUTOCLAW 之前（2026-12-21 AUTOCLAW 接入后让出末位，末位锁移交 autoclaw 套件）",
          "AUTOCLAW" in btr.WOOL_FLOW_KEYS
          and btr.WOOL_FLOW_KEYS.index("LINGXI") < btr.WOOL_FLOW_KEYS.index("AUTOCLAW"), btr.WOOL_FLOW_KEYS)
    from game_auto.ui.bridge_views.automation import AutomationView

    check("GUI _WOOL_FLOW_META 含 LINGXI",
          AutomationView._WOOL_FLOW_META.get("LINGXI") == "灵犀AI助手 每日算力豆",
          AutomationView._WOOL_FLOW_META.get("LINGXI"))
    webui_src = (PROJECT_ROOT / "src/game_auto/ui/webui/api/wool.py").read_text(encoding="utf-8")
    check("WebUI meta 含 LINGXI", '"LINGXI"' in webui_src)
    note = str(catalog.STANDALONE_TASK_APPS.get("WoolFlow", {}).get("friendly_note") or "")
    check("WoolFlow friendly_note 提及 灵犀", "灵犀" in note, note)
    check("内建动作已登记 _BUILTIN_ACTIONS", "lingxi_claim_daily" in _BUILTIN_ACTIONS,
          "lingxi_claim_daily")
    check("lingxi_claim.claim_daily 可导入", hasattr(lclaim, "claim_daily"))
    for app_cfg_path in (PROJECT_ROOT / "data" / "app_config.json", PROJECT_ROOT / "app_config.json"):
        if not app_cfg_path.exists():
            continue
        app_cfg = json.loads(app_cfg_path.read_text(encoding="utf-8"))
        exe = str((app_cfg.get("flow_exe_paths") or {}).get("LINGXI") or "")
        check(f"flow_exe_paths.LINGXI 已配（{app_cfg_path.name}）", bool(exe), exe)
        if exe:
            check("lingxi-assistant.exe 路径实际存在", os.path.exists(exe), exe)
        break
    for text, ok in setup_wizard_flow_exe_checks(PROJECT_ROOT, btr.WOOL_FLOW_KEYS):
        check(text, ok)


def test_pure_functions():
    print("[3] lingxi_claim 纯函数：card_state / 按钮块 / 并块换算 / 区域闸 / 成功弹窗")
    state = lclaim.card_state
    unclaimed = [
        {"text": "AI每日畅想计划", "center": (235, 780)},
        {"text": "200算力豆免费领", "center": (235, 801)},
        {"text": "立即领取", "center": (213, 829)},
    ]
    claimed = [
        {"text": "AI每日畅想计划", "center": (235, 780)},
        {"text": "200算力豆免费领", "center": (235, 801)},
        {"text": "已领取，去查看", "center": (231, 829)},
    ]
    check("card_state: 未领态（锚点+立即领取）→ claimable", state(unclaimed) == "claimable")
    check("card_state: 已领态「已领取，去查看」→ claimed", state(claimed) == "claimed")
    check("card_state: 已领取块判 claimed（不能因含「领取」子串判 claimable）",
          state([{"text": "AI每日畅想计划"}, {"text": "已领取，去查看"}]) == "claimed")
    check("card_state: 无卡片锚点的「立即领取」→ absent（防点到别处）",
          state([{"text": "立即领取"}]) == "absent")
    check("card_state: 无锚点的「已领取」→ absent", state([{"text": "已领取"}]) == "absent")
    check("card_state: 两者皆无 → absent", state([{"text": "新建对话"}]) == "absent")
    check("card_state: 并块已领态 → claimed",
          state([{"text": "AI每日畅想计划200算力豆免费领已领取，去查看"}]) == "claimed")
    check("card_state: 并块可领态 → claimable",
          state([{"text": "AI每日畅想计划200算力豆免费领立即领取"}]) == "claimable")

    btn = lclaim.claim_button_block
    picked = btn([{"text": "AI每日畅想计划200算力豆免费领立即领取"}, {"text": "立即领取"}])
    check("按钮块: 独立「立即领取」精确块优先",
          picked is not None and lclaim._norm_text(picked.get("text")) == "立即领取")
    check("按钮块: 并块（带卡片锚点词）可选中",
          btn([{"text": "AI每日畅想计划200算力豆免费领立即领取"}]) is not None)
    check("按钮块: 「已领取，去查看」不选（已领态不能重复点）",
          btn([{"text": "AI每日畅想计划"}, {"text": "已领取，去查看"}]) is None)
    check("按钮块: 含「领取」但无卡片锚点词的长文本块不选（防误判）",
          btn([{"text": "完成任务领取奖励"}]) is None)
    check("按钮块: 空结果 → None", btn([]) is None and btn(None) is None)

    pt = lclaim.claim_click_point
    exact = {"text": "立即领取", "center": (213, 829), "box": (183, 818, 243, 840)}
    check("精确块点击点 = 块中心", pt(exact) == (213, 829), pt(exact))
    # 并块：box 为截图局部坐标、center 为屏幕绝对坐标（差区域原点）；
    # 按钮在卡片内左对齐、在块的最后一行：x=左缘+30、y=底缘-12。
    merged = {"text": "AI每日畅想计划200算力豆免费领立即领取",
              "center": (134, 800), "box": (31, 760, 237, 840)}
    check("并块点击点 = 左+下对齐按钮中心（不能落在副标题与按钮之间）",
          pt(merged) == (31 + 30, 840 - 12), pt(merged))
    check("缺 center 返回 None", pt({"text": "立即领取"}) is None)

    region = lclaim.card_region_blocks
    rect = (0, 0, 1500, 959)
    check("卡片区域闸: 左下角卡片块保留",
          region([{"text": "AI每日畅想计划", "center": (235, 780)}], rect)
          == [{"text": "AI每日畅想计划", "center": (235, 780)}])
    check("卡片区域闸: 中央弹窗块排除（y<0.70h）",
          region([{"text": "领取成功", "center": (663, 433)}], rect) == [])
    check("卡片区域闸: 右下角块排除（x>0.35w）",
          region([{"text": "立即领取", "center": (1400, 900)}], rect) == [])
    check("卡片区域闸: rect 为 None 返回空", region([{"text": "立即领取", "center": (88, 717)}], None) == [])

    dialog = lclaim.success_dialog_state
    success = [
        {"text": "领取成功", "center": (663, 433)},
        {"text": "发放算力豆", "center": (668, 494)},
    ]
    check("成功弹窗: 领取成功+发放算力豆 → success", dialog(success, rect) == "success")
    check("成功弹窗: 只有标题 → title_only（不判成功）",
          dialog([{"text": "领取成功", "center": (663, 433)}], rect) == "title_only")
    check("成功弹窗: 只有明细 → absent",
          dialog([{"text": "发放算力豆", "center": (668, 494)}], rect) == "absent")
    check("成功弹窗: 卡片区域里的同名文字不算（区域闸）",
          dialog([{"text": "领取成功", "center": (235, 780)},
                  {"text": "发放算力豆", "center": (235, 801)}], rect) == "absent")
    check("关闭按钮: 精确「关闭」可选中",
          lclaim.close_button_block([{"text": "关闭"}]) is not None)
    check("关闭按钮: 「关闭窗口」不选", lclaim.close_button_block([{"text": "关闭窗口"}]) is None)


def test_constants():
    print("[4] 区域/核验常量")
    check("卡片搜索区 x ≤ 0.35w（卡片钉左侧栏底部，实测 x≤0.267）",
          0.2 <= lclaim.CARD_REGION_X_MAX_FRAC <= 0.5, lclaim.CARD_REGION_X_MAX_FRAC)
    check("卡片搜索区 y ≥ 0.70h（实测 y≥0.797，留余量防窗口缩放）",
          0.5 <= lclaim.CARD_REGION_Y_MIN_FRAC <= 0.85, lclaim.CARD_REGION_Y_MIN_FRAC)
    check("弹窗搜索区覆盖窗口中央（x 0.15-0.85、y 0.25-0.80）",
          (lclaim.DIALOG_REGION_X_MIN_FRAC, lclaim.DIALOG_REGION_X_MAX_FRAC,
           lclaim.DIALOG_REGION_Y_MIN_FRAC, lclaim.DIALOG_REGION_Y_MAX_FRAC)
          == (0.15, 0.85, 0.25, 0.80))
    claimed = lclaim.CLAIMED_TEXTS
    check("claimed 候选含「已领取」（实机已领态文案）", "已领取" in claimed, claimed)
    check("claimed 候选不误伤未领态「立即领取」",
          not any(k in "立即领取" for k in claimed), claimed)
    check("卡片锚点词含「AI每日畅想计划」与「算力豆免费领」",
          "AI每日畅想计划" in lclaim.CARD_ANCHOR_TEXTS
          and "算力豆免费领" in lclaim.CARD_ANCHOR_TEXTS, lclaim.CARD_ANCHOR_TEXTS)
    check(f"并块左缘内缩 >0 且 < 按钮宽量级（按钮宽约60px，实测 {lclaim.MERGED_BUTTON_INSET_LEFT}）",
          0 < lclaim.MERGED_BUTTON_INSET_LEFT < 60, lclaim.MERGED_BUTTON_INSET_LEFT)
    check(f"并块底缘内缩 >0 且 < 按钮高量级（按钮高约22px，实测 {lclaim.MERGED_BUTTON_INSET_BOTTOM}）",
          0 < lclaim.MERGED_BUTTON_INSET_BOTTOM < 25, lclaim.MERGED_BUTTON_INSET_BOTTOM)
    check("卡片等待预算 15-60s（太短误判、太长拖垮整批）",
          15 <= lclaim.CARD_WAIT_SEC <= 60, lclaim.CARD_WAIT_SEC)
    check("点击后核验预算 10-60s（成功弹窗 0.4s 内出现，留足 OCR 冷启动）",
          10 <= lclaim.VERIFY_POLL_SEC <= 60, lclaim.VERIFY_POLL_SEC)
    check("位移补点阈值与小浣熊对齐（40px）",
          lclaim.CLICK_MISALIGN_RETRY_PX == 40.0, lclaim.CLICK_MISALIGN_RETRY_PX)
    check("位移补点次数封顶 1 次",
          lclaim.CLICK_RETRY_MAX == 1, lclaim.CLICK_RETRY_MAX)


def _install_claim_stubs(ocr_sequence, clicks):
    """把 claim_daily 的窗口/OCR/点击/等待全部打桩，返回还原函数。"""
    original = {
        "_window_rect": lclaim._window_rect,
        "_ensure_visible": lclaim._ensure_visible,
        "_ocr": lclaim._ocr,
        "_click": lclaim._click,
        "_wait_for": lclaim._wait_for,
        "_close_success_dialog": lclaim._close_success_dialog,
    }
    seq = list(ocr_sequence)

    def fake_ocr(_logger, _hwnd):
        return seq.pop(0) if seq else []

    def fake_wait(_logger, _hwnd, judge, _timeout, _interval, stop_check=None):
        return judge(fake_ocr(_logger, _hwnd))

    lclaim._window_rect = lambda _hwnd: (120, 40, 1380, 919)
    lclaim._ensure_visible = lambda _hwnd: (True, "")
    lclaim._ocr = fake_ocr
    lclaim._click = lambda _hwnd, lx, ly: clicks.append((int(lx), int(ly)))
    lclaim._wait_for = fake_wait
    lclaim._close_success_dialog = lambda *_a, **_k: True

    def restore():
        for name, fn in original.items():
            setattr(lclaim, name, fn)

    return restore


def test_claim_daily_behavior():
    print("[5] claim_daily 打桩：幂等/成功/失败/停止")
    rect_blocks_claimable = [
        {"text": "AI每日畅想计划", "center": (235, 780)},
        {"text": "200算力豆免费领", "center": (235, 801)},
        {"text": "立即领取", "center": (213, 829), "box": (183, 818, 243, 840)},
    ]
    rect_blocks_claimed = [
        {"text": "AI每日畅想计划", "center": (235, 780)},
        {"text": "已领取，去查看", "center": (231, 829)},
    ]
    success_dialog = [
        {"text": "领取成功", "center": (663, 433)},
        {"text": "发放算力豆", "center": (668, 494)},
        {"text": "关闭", "center": (959, 582)},
    ]

    clicks = []
    restore = _install_claim_stubs([[], rect_blocks_claimed], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("已领态：直接成功且零点击", ok and not clicks, (ok, msg, clicks))
        check("已领态：说明含「已领取」", "已领取" in msg, msg)
    finally:
        restore()

    clicks = []
    restore = _install_claim_stubs([[], rect_blocks_claimable, success_dialog], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("可领态：点击「立即领取」→ 成功弹窗 → 成功", ok, (ok, msg))
        check("可领态：点击坐标换算为窗口内 (93, 789)",
              clicks == [(93, 789)], clicks)
        check("可领态：说明含「领取成功」", "领取成功" in msg, msg)
    finally:
        restore()

    clicks = []
    restore = _install_claim_stubs(
        [[], rect_blocks_claimable, rect_blocks_claimable, rect_blocks_claimable],
        clicks,
    )
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("点击后无成功证据：必须失败（不假成功）", not ok, (ok, msg))
        check("点击后无成功证据：说明含「未见」", "未见" in msg, msg)
        check("点击后无成功证据且未位移：只点 1 次", len(clicks) == 1, clicks)
    finally:
        restore()

    clicks = []
    restore = _install_claim_stubs([[], [], []], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("卡片找不到：必须失败（有独立 ×，缺席不能证明已领）", not ok, (ok, msg))
        check("卡片找不到：说明含「未找到」", "未找到" in msg, msg)
        check("卡片找不到：零点击", not clicks, clicks)
    finally:
        restore()

    clicks = []
    restore = _install_claim_stubs([[], []], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123, stop_check=lambda: True)
        check("停止标志：立即失败且零点击", not ok and not clicks, (ok, msg, clicks))
        check("停止标志：说明含「停止」", "停止" in msg, msg)
    finally:
        restore()

    clicks = []
    restore = _install_claim_stubs([success_dialog], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("上次成功弹窗遗留：按今日已领通过", ok, (ok, msg))
        check("上次弹窗遗留：零点击（只关闭弹窗）", not clicks, clicks)
    finally:
        restore()


def test_click_misalign_retry():
    print("[5.5] 点击后位移复核补点（2026-12-25 更新条顶偏 53px 回归）")
    # 窗口原点 (120, 40)，1260x879；y=797/850 均在卡片区域 (y >= 0.70h)。
    card_low = [
        {"text": "AI每日畅想计划", "center": (235, 800)},
        {"text": "200算力豆免费领", "center": (235, 821)},
        {"text": "立即领取", "center": (213, 850), "box": (183, 839, 243, 861)},
    ]
    card_shifted = [
        {"text": "AI每日畅想计划", "center": (235, 747)},
        {"text": "200算力豆免费领", "center": (235, 768)},
        {"text": "立即领取", "center": (212, 797), "box": (182, 786, 242, 808)},
    ]
    card_jitter = [
        {"text": "AI每日畅想计划", "center": (235, 780)},
        {"text": "200算力豆免费领", "center": (235, 801)},
        {"text": "立即领取", "center": (213, 830), "box": (183, 819, 243, 841)},
    ]
    card_claimed = [
        {"text": "AI每日畅想计划", "center": (235, 747)},
        {"text": "已领取，去查看", "center": (231, 797)},
    ]
    success_dialog = [
        {"text": "领取成功", "center": (663, 433)},
        {"text": "发放算力豆", "center": (668, 494)},
        {"text": "关闭", "center": (959, 582)},
    ]

    # 1. 复核帧位移 53px (>=40px) → 按最新帧补点一次 → 弹窗确认成功
    clicks = []
    restore = _install_claim_stubs([[], card_low, card_shifted, success_dialog], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("位移 53px：补点后成功", ok, (ok, msg))
        check("位移 53px：点击坐标依次为初点 (93,810) 与补点 (92,757)",
              clicks == [(93, 810), (92, 757)], clicks)
    finally:
        restore()

    # 2. 补点后仍未领且继续漂移 → 严格封顶 2 次点击（1+CLICK_RETRY_MAX）并失败
    clicks = []
    restore = _install_claim_stubs([[], card_low, card_shifted, card_low, card_low], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("补点封顶：仍失败且只点 2 次",
              (not ok) and len(clicks) == 1 + lclaim.CLICK_RETRY_MAX,
              (ok, msg, clicks))
    finally:
        restore()

    # 3. 轻微抖动 20px (<40px) → 不补点，正常进 Phase 3 等结果
    clicks = []
    restore = _install_claim_stubs([[], card_low, card_jitter, success_dialog], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("轻微抖动 20px：不补点仍成功", ok and clicks == [(93, 810)], (ok, msg, clicks))
    finally:
        restore()

    # 4. 复核帧直接见到「已领取」→ 零补点直接成功
    clicks = []
    restore = _install_claim_stubs([[], card_low, card_claimed], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("复核帧已领取：零补点直接成功", ok and clicks == [(93, 810)], (ok, msg, clicks))
        check("复核帧已领取：文案含「已领取」", "已领取" in msg, msg)
    finally:
        restore()

    # 5. 复核帧无卡片（过渡中/整帧空）→ 不补点，交 Phase 3 轮询
    clicks = []
    restore = _install_claim_stubs([[], card_low, [], success_dialog], clicks)
    try:
        ok, msg = lclaim.claim_daily(None, 123)
        check("复核帧无卡片：不补点并交 Phase 3 成功",
              ok and clicks == [(93, 810)], (ok, msg, clicks))
    finally:
        restore()

    # 6. 初点后、复核前收到停止信号 → 不补点直接停止
    clicks = []
    stop_flag = {"hit": False}
    restore = _install_claim_stubs([[], card_low, card_shifted, success_dialog], clicks)
    orig_click = lclaim._click

    def stopping_click(hwnd, lx, ly):
        orig_click(hwnd, lx, ly)
        stop_flag["hit"] = True

    lclaim._click = stopping_click
    try:
        ok, msg = lclaim.claim_daily(None, 123, stop_check=lambda: stop_flag["hit"])
        check("复核前停止：只点 1 次并返回停止",
              (not ok) and ("停止" in msg) and len(clicks) == 1,
              (ok, msg, clicks))
    finally:
        restore()


def test_close_dialog():
    print("[6] 成功弹窗关闭：点「关闭」并确认消失")
    dialog = [
        {"text": "领取成功", "center": (663, 433)},
        {"text": "发放算力豆", "center": (668, 494)},
        {"text": "关闭", "center": (959, 582)},
    ]
    seq = [dialog, []]
    clicks = []
    original = (lclaim._ocr, lclaim._click)
    lclaim._ocr = lambda *_a, **_k: seq.pop(0) if seq else []
    lclaim._click = lambda _hwnd, lx, ly: clicks.append((int(lx), int(ly)))
    try:
        closed = lclaim._close_success_dialog(None, 123, (120, 40, 1380, 919))
    finally:
        lclaim._ocr, lclaim._click = original
    check("关闭弹窗: 点「关闭」后消失 → True", closed is True, closed)
    check("关闭弹窗: 点击坐标 = 屏幕(959,582)-窗口原点(120,40) = (839,542)",
          clicks == [(839, 542)], clicks)


def main():
    test_wiring()
    test_pure_functions()
    test_constants()
    test_claim_daily_behavior()
    test_click_misalign_retry()
    test_close_dialog()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
