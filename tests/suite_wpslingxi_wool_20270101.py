# -*- coding: utf-8 -*-
"""WPS 灵犀 每日登录智点领取回归（2027-01-01）。

背景：WPS 灵犀（Electron，lingxi-desktop，进程 WPS 灵犀.exe，主窗「WPS灵犀」）
主界面左下角轮播推广卡「每日登录领奖励 / 每日可领 100 智点 / [前往领取]」，
点开 1100×720 独立窗口「灵犀成长计划」，左卡「每日登录奖励」[立即领取] →
居中弹窗「奖励已到账 / 每日登录奖励已领取 / +100 智点 / [知道了]」→ 卡片变
「今日已领」。实机三张截图（2026-12-31）OCR 定标：
  主窗 1259×881：卡片 x 0.056-0.240、y 0.883-0.963；「前往领取」center (263,838)。
  成长窗 1080×708：左卡 x 0.046-0.267、y 0.453-0.80；「立即领取」center (229,556)
  = 已领态「今日已领」同位置；弹窗标题 (386,263)、明细 (388,317)、「知道了」(715,473)。
asar 证据：登录奖励卡 claimed 时被 filter 滤掉，只剩「灵犀成长计划」卡（[立即前往]）；
轮播 6s 一张，所以等卡预算要覆盖整个轮播周期。

本套件锁：
[1] 接线锁：WPSLINGXI 在 WOOL_FLOW_KEYS 末位、schema/runner 同源、
    wpslingxi_claim_daily 已登记 BUILTIN_ACTIONS / WOOL_CLAIM_VERIFY_ACTIONS /
    _STEP_ACTION_SPECS、GUI/WebUI 显示名 meta、GUI 路径配置页 flow_exe.WPSLINGXI、
    WoolFlow friendly_note 提及 WPS 灵犀、模块可导入；
[2] schema 契约（内联夹具，不读仓库配置）：wait_template → wpslingxi_claim_daily
    零错误、wool_required_verify_indices == [1]、末步 optional 被拦；
[3] 纯函数：main_card_state 四态（登录可领 / 已领取 / 成长计划卡 / 邀请卡不算）、
    growth_card_state 三态（今日已领先于立即领取）、按钮块选择与并块右下角换算
    （box 局部坐标 + center 屏幕绝对坐标的坐标系坑）、主界面左下 / 成长页左卡 /
    弹窗中央三处区域闸、成功弹窗「奖励已到账 + 每日登录奖励已领取」双词判据、
    pick_growth_window（同 PID / 可见 / 非最小化 / 够尺寸 / 取最大）；
[4] claim_daily 全打桩：已领取幂等零点击 / 成长页今日已领幂等 / 成长计划卡
    （立即前往）兜底路径 / 可领→点前往领取→成长窗→点立即领取→成功弹窗→知道了
    →成功时关本轮打开的成长窗 / 遗留成功弹窗按已领 / 点后无证据必失败 /
    轮播卡等不到必失败（零点击）/ 点卡后成长窗没出来必失败 / 停止标志 /
    已开成长窗不重复点主界面卡且不关用户窗口；
[5] _close_success_dialog 点「知道了」坐标换算与关不掉返回 False。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_wpslingxi_wool_20270101.py -q
（经 tests/test_suites.py 子进程跑；直接文件调用有 stdout 包装 capture 老毛病）
"""

import io
import logging
import sys
import time
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.wpslingxi_claim as wl  # noqa: E402
from wool_config_contract import setup_wizard_flow_exe_checks  # noqa: E402

FAILURES = []
KEY = "WPSLINGXI"

MAIN_RECT = (0, 0, 1259, 881)
GROWTH_RECT = (0, 0, 1080, 708)
MAIN_HWND = 111
GROWTH_HWND = 222


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  <- {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _logger():
    log = logging.getLogger("GameAutomation.test_wpslingxi")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def _blk(text, cx, cy, box=None):
    item = {"text": text, "center": [int(cx), int(cy)], "confidence": 0.96}
    if box is not None:
        item["box"] = box
    return item


def _shift(blocks, dx, dy):
    out = []
    for item in blocks:
        row = dict(item)
        row["center"] = [item["center"][0] + dx, item["center"][1] + dy]
        if item.get("box"):
            b = item["box"]
            row["box"] = (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)
        out.append(row)
    return out


# ── 实机 OCR 定标夹具（2026-12-31 三张截图）────────────────────────────
def main_login_claimable():
    return [
        _blk("WPS灵犀", 48, 17),
        _blk("新任务", 113, 65),
        _blk("每日登录领奖励", 124, 788, (73, 779, 176, 797)),
        _blk("每日可领100智点，领取后31天内有效", 183, 810, (73, 802, 294, 819)),
        _blk("前往领取", 263, 838, (235, 829, 291, 848)),
    ]


def main_login_claimed():
    return [
        _blk("新任务", 113, 65),
        _blk("每日登录领奖励", 124, 788),
        _blk("已领取", 263, 838),
    ]


def main_growth_card():
    return [
        _blk("新任务", 113, 65),
        _blk("灵犀成长计划", 124, 788),
        _blk("做任务，领智点，好礼多多等你开启", 183, 810),
        _blk("立即前往", 263, 838),
    ]


def main_invite_card():
    return [
        _blk("新任务", 113, 65),
        _blk("邀请好友得智点", 124, 788),
        _blk("邀请新用户，最高可得10,000 智点", 183, 810),
        _blk("立即前往", 263, 838),
    ]


def growth_claimable():
    return [
        _blk("灵犀成长计划", 68, 11),
        _blk("每日登录奖励", 120, 334, (52, 321, 189, 347)),
        _blk("领取后31天内有效", 110, 362),
        _blk("今日可领100 智点", 140, 418),
        _blk("订阅后可领200 智点", 128, 449),
        _blk("本月上限0/1,500", 169, 517),
        _blk("订阅领双倍", 111, 555, (73, 546, 149, 565)),
        _blk("立即领取", 229, 556, (199, 549, 260, 564)),
        _blk("连续活跃奖励", 420, 334),
        _blk("未达成", 436, 558),
    ]


def growth_claimed():
    return [
        _blk("灵犀成长计划", 68, 11),
        _blk("每日登录奖励", 120, 334),
        _blk("今日已领 100 智点", 138, 418, (50, 404, 227, 432)),
        _blk("订阅后可领200智点", 125, 448),
        _blk("本月上限100/1,500", 167, 517),
        _blk("订阅领双倍", 108, 556),
        _blk("今日已领", 228, 556, (198, 546, 259, 566)),
        _blk("未达成", 434, 558),
    ]


def growth_dialog():
    return [
        _blk("灵犀成长计划", 68, 11),
        _blk("奖励已到账", 386, 263, (322, 249, 451, 278)),
        _blk("每日登录奖励已领取", 388, 317, (324, 310, 453, 325)),
        _blk("+100", 389, 388),
        _blk("智点", 451, 393),
        _blk("到期时间：1月31日23:52", 663, 394),
        _blk("每日登录奖励", 117, 334),
        _blk("今日已领 100 智点", 138, 418),
        _blk("知道了", 715, 473, (693, 463, 738, 484)),
        _blk("今日已领", 228, 556),
    ]


# ── [1] 接线锁 ───────────────────────────────────────────────────────────
def test_wiring():
    print("[1] 接线锁：WOOL_FLOW_KEYS / 显示名 meta / 向导页 / 内建动作")
    check("WOOL_FLOW_KEYS 含 WPSLINGXI", KEY in btr.WOOL_FLOW_KEYS, btr.WOOL_FLOW_KEYS)
    check(
        "WPSLINGXI 在 PHANTHYWORK 之后的末位（2027-01-01 接入排末位）",
        "PHANTHYWORK" in btr.WOOL_FLOW_KEYS
        and btr.WOOL_FLOW_KEYS.index("PHANTHYWORK") < btr.WOOL_FLOW_KEYS.index(KEY)
        and btr.WOOL_FLOW_KEYS[-1] == KEY,
        btr.WOOL_FLOW_KEYS,
    )
    check("schema 与 runner 同源", list(schema.WOOL_FLOW_KEYS) == list(btr.WOOL_FLOW_KEYS))
    check("LINGXI（灵犀AI助手）仍在集合里且不被挤掉", "LINGXI" in btr.WOOL_FLOW_KEYS)
    check(
        "wpslingxi_claim_daily 已登记 _BUILTIN_ACTIONS",
        "wpslingxi_claim_daily" in ffr._BUILTIN_ACTIONS,
    )
    check(
        "wpslingxi_claim_daily 在 _STEP_ACTION_SPECS",
        "wpslingxi_claim_daily" in ffr._STEP_ACTION_SPECS,
    )
    check(
        "wpslingxi_claim_daily 已登记 WOOL_CLAIM_VERIFY_ACTIONS",
        "wpslingxi_claim_daily" in schema.WOOL_CLAIM_VERIFY_ACTIONS,
    )
    check("wpslingxi_claim.claim_daily 可导入", callable(getattr(wl, "claim_daily", None)))

    from game_auto.ui.bridge_views.automation import AutomationView

    check(
        "GUI _WOOL_FLOW_META 含 WPSLINGXI",
        AutomationView._WOOL_FLOW_META.get(KEY) == "WPS 灵犀 每日智点",
        AutomationView._WOOL_FLOW_META.get(KEY),
    )
    webui_src = (PROJECT_ROOT / "src/game_auto/ui/webui/api/wool.py").read_text(encoding="utf-8")
    check("WebUI meta 含 WPSLINGXI", '"WPSLINGXI"' in webui_src)
    setup_src = (PROJECT_ROOT / "src/game_auto/ui/bridge_views/setup.py").read_text(encoding="utf-8")
    check("GUI 路径配置页有 flow_exe.WPSLINGXI 行", '"flow_exe.WPSLINGXI"' in setup_src)
    for text, ok in setup_wizard_flow_exe_checks(PROJECT_ROOT, btr.WOOL_FLOW_KEYS):
        check(text, ok)
    note = str(__import__("game_auto.services.launch_task_catalog", fromlist=["x"]).STANDALONE_TASK_APPS.get("WoolFlow", {}).get("friendly_note") or "")
    check("WoolFlow friendly_note 提及 WPS 灵犀", "WPS 灵犀" in note, note)


# ── [2] schema 契约（内联夹具）───────────────────────────────────────────
def test_schema_contract():
    print("[2] schema 契约（内联夹具，不读仓库配置）")
    sample = {
        "enabled": True,
        "window_title_keywords": ["WPS灵犀"],
        "window_process_names": ["WPS 灵犀.exe"],
        "reuse_existing_window": True,
        "close_process_on_finish": False,
        "close_process_on_fail": False,
        "steps": [
            {"name": "等待 WPS 灵犀主界面", "action": "wait_template", "target_text": ["新任务"]},
            {"name": "领取 WPS 灵犀每日智点", "action": "wpslingxi_claim_daily", "timeout_sec": 120},
        ],
    }
    errs = schema.errors(schema.validate_flow_config(sample, KEY, check_templates=False))
    check("内联配置零校验错误", errs == [], errs)
    check(
        "强制终验步指向 wpslingxi_claim_daily",
        schema.wool_required_verify_indices(sample, KEY) == [1],
        schema.wool_required_verify_indices(sample, KEY),
    )
    bad = dict(sample, steps=[sample["steps"][0], dict(sample["steps"][1], optional_if_missing=True)])
    bad_errs = schema.errors(schema.validate_flow_config(bad, KEY, check_templates=False))
    check("终验步改为 optional 被拦截", bool(bad_errs), bad_errs)
    bad_click = dict(sample, steps=[sample["steps"][0], {"name": "点一下", "action": "click_template", "target_text": "领取"}])
    bad_click_errs = schema.errors(schema.validate_flow_config(bad_click, KEY, check_templates=False))
    check("以 click_template 收尾被拦截", bool(bad_click_errs), bad_click_errs)


# ── [3] 纯函数 ───────────────────────────────────────────────────────────
def test_main_card_state():
    print("[3] 主界面轮播卡状态判定")
    blocks = wl.main_card_region_blocks(main_login_claimable(), MAIN_RECT)
    state, btn = wl.main_card_state(blocks)
    check("登录奖励卡 + 前往领取 → login_claimable", state == "login_claimable", (state, btn))
    check("按钮块即「前往领取」", btn is not None and wl._norm_text(btn.get("text")) == "前往领取", btn)

    state, _ = wl.main_card_state(wl.main_card_region_blocks(main_login_claimed(), MAIN_RECT))
    check("登录奖励卡 + 已领取 → login_claimed", state == "login_claimed", state)

    state, btn = wl.main_card_state(wl.main_card_region_blocks(main_growth_card(), MAIN_RECT))
    check("灵犀成长计划卡 + 立即前往 → growth_open", state == "growth_open", (state, btn))
    check("成长卡按钮块即「立即前往」", btn is not None and wl._norm_text(btn.get("text")) == "立即前往", btn)

    state, _ = wl.main_card_state(wl.main_card_region_blocks(main_invite_card(), MAIN_RECT))
    check("邀请好友卡（立即前往但无成长/登录锚点）→ absent（不点错卡）", state == "absent", state)

    check(
        "无锚点的孤立「前往领取」→ absent",
        wl.main_card_state([_blk("前往领取", 263, 838)])[0] == "absent",
    )
    check(
        "无锚点的孤立「已领取」→ absent",
        wl.main_card_state([_blk("已领取", 263, 838)])[0] == "absent",
    )
    check("空结果 → absent", wl.main_card_state([])[0] == "absent")
    merged = [
        _blk("每日登录领奖励", 124, 788),
        _blk("每日登录领奖励每日可领100智点，领取后31天内有效前往领取", 182, 813, (73, 779, 291, 848)),
    ]
    state, btn = wl.main_card_state(merged)
    check("并块登录卡 → claimable", state == "login_claimable", state)
    check(
        "并块点击点 = 右缘-30 / 底缘-10（box 局部坐标换算，±1px 取整）",
        wl.button_click_point(btn, "前往领取") == (261, 837),
        wl.button_click_point(btn, "前往领取"),
    )
    state, _ = wl.main_card_state([_blk("每日登录领奖励每日可领100智点已领取", 160, 815, (73, 779, 291, 848))])
    check("并块已领态 → login_claimed", state == "login_claimed", state)


def test_button_and_click_point():
    print("[3.1] 按钮块选择 / 点击点换算 / 并块")
    check("精确块优先", wl.button_block([_blk("立即领取", 1, 1), _blk("订阅领双倍立即领取", 2, 2)], "立即领取")["center"] == [1, 1])
    check(
        "并块（含卡片锚点词的长块）可选中",
        wl.button_block([_blk("每日登录领奖励每日可领100智点前往领取", 160, 815, (73, 779, 291, 848))], "前往领取") is not None,
    )
    check("「已领取」不选为「前往领取」", wl.button_block([_blk("已领取", 263, 838)], "前往领取") is None)
    check("「今日已领」不选为「立即领取」", wl.button_block([_blk("今日已领", 228, 556)], "立即领取") is None)
    exact = {"text": "立即领取", "center": (229, 556), "box": (199, 549, 260, 564)}
    check("精确块点击点 = 块中心", wl.button_click_point(exact, "立即领取") == (229, 556))
    merged = {"text": "订阅领双倍立即领取", "center": (166, 556), "box": (73, 546, 260, 566)}
    check(
        "并块点击点 = 右缘-30 / 底缘-10（不落两个按钮中间，±1px 取整）",
        wl.button_click_point(merged, "立即领取") == (229, 556),
        wl.button_click_point(merged, "立即领取"),
    )
    check("缺 center 返回 None", wl.button_click_point({"text": "知道了"}, "知道了") is None)
    shifted = {"text": "订阅领双倍立即领取", "center": (166 + 120, 556 + 40), "box": (73, 546, 260, 566)}
    check(
        "并块坐标随 center 原点平移（box 原点差 120/40 不丢）",
        wl.button_click_point(shifted, "立即领取") == (349, 596),
        wl.button_click_point(shifted, "立即领取"),
    )


def test_growth_card_state():
    print("[3.2] 成长计划页左卡状态判定")
    state, btn = wl.growth_card_state(wl.growth_card_region_blocks(growth_claimable(), GROWTH_RECT))
    check("左卡可领 → claimable", state == "claimable", state)
    check("按钮块即「立即领取」", btn is not None and wl._norm_text(btn.get("text")) == "立即领取", btn)
    state, _ = wl.growth_card_state(wl.growth_card_region_blocks(growth_claimed(), GROWTH_RECT))
    check("左卡「今日已领」→ claimed", state == "claimed", state)
    state, _ = wl.growth_card_state([_blk("今日已领", 228, 556), _blk("每日登录奖励", 120, 334)])
    check("锚点+今日已领 → claimed（先于 claimable）", state == "claimed", state)
    check(
        "只有「立即领取」无左卡锚点 → absent（防点到右卡/别处）",
        wl.growth_card_state([_blk("立即领取", 229, 556)])[0] == "absent",
    )
    check(
        "有锚点但无按钮/已领 → absent",
        wl.growth_card_state([_blk("每日登录奖励", 120, 334), _blk("本月上限0/1,500", 169, 517)])[0] == "absent",
    )
    check("空结果 → absent", wl.growth_card_state([])[0] == "absent")


def test_regions_and_dialog():
    print("[3.3] 区域闸 / 成功弹窗双词 / 窗口挑选")
    main_blocks = wl.main_card_region_blocks(main_login_claimable(), MAIN_RECT)
    check("主界面区域闸：左下卡片保留", any(b["text"] == "前往领取" for b in main_blocks))
    check("主界面区域闸：中央文字排除", not any(b["text"] == "新任务" for b in main_blocks))
    check(
        "主界面区域闸：右下角块排除",
        wl.main_card_region_blocks([_blk("前往领取", 1100, 840)], MAIN_RECT) == [],
    )
    check("主界面区域闸：rect None 返回空", wl.main_card_region_blocks(main_login_claimable(), None) == [])

    growth_blocks = wl.growth_card_region_blocks(growth_claimable(), GROWTH_RECT)
    check("成长页区域闸：左卡按钮保留", any(b["text"] == "立即领取" for b in growth_blocks))
    check("成长页区域闸：右卡「连续活跃奖励」排除", not any(b["text"] == "连续活跃奖励" for b in growth_blocks))
    check(
        "成长页区域闸：顶部标题/下方任务区排除",
        not any(b["text"] in ("灵犀成长计划", "做任务，获得更多智点") for b in growth_blocks),
    )

    dialog = growth_dialog()
    check("成功弹窗：标题+明细 → success", wl.success_dialog_state(dialog, GROWTH_RECT) == "success")
    check(
        "成功弹窗：只有标题 → title_only（不判成功）",
        wl.success_dialog_state([_blk("奖励已到账", 386, 263)], GROWTH_RECT) == "title_only",
    )
    check(
        "成功弹窗：只有明细 → absent",
        wl.success_dialog_state([_blk("每日登录奖励已领取", 388, 317)], GROWTH_RECT) == "absent",
    )
    bg_only = [
        _blk("每日登录奖励", 117, 334),
        _blk("今日已领 100 智点", 138, 418),
        _blk("今日已领", 228, 556),
    ]
    check("背景已领态不算成功弹窗（要弹窗标题+明细）", wl.success_dialog_state(bg_only, GROWTH_RECT) == "absent")
    check(
        "弹窗左卡区域外的同名文字不算（区域闸）",
        wl.success_dialog_state(
            [_blk("奖励已到账", 100, 300), _blk("每日登录奖励已领取", 100, 330)], GROWTH_RECT
        ) == "absent",
    )
    check("「知道了」精确块可选中", wl.ack_button_block(wl.dialog_region_blocks(dialog, GROWTH_RECT)) is not None)
    check("「知道了」并块可选中", wl.ack_button_block([_blk("知道了知道了", 700, 470, (680, 460, 745, 485))]) is not None)

    check("空白页判定：仅标题栏文字（2027-01-01 18:11 现场）→ True", wl.growth_page_is_blank([
        _blk("灵犀成长计划", 68, 11),
        _blk("□", 1040, 12),
        _blk("×", 1068, 12),
    ], GROWTH_RECT) is True)
    check("空白页判定：空结果 → True", wl.growth_page_is_blank([], GROWTH_RECT) is True)
    check("空白页判定：正文出现「每日登录奖励」→ False", wl.growth_page_is_blank(growth_claimable(), GROWTH_RECT) is False)
    check("空白页判定：正文出现任意文字（如未登录）→ False", wl.growth_page_is_blank([_blk("请先登录", 540, 360)], GROWTH_RECT) is False)
    check("空白页判定：rect None → False", wl.growth_page_is_blank([], None) is False)

    windows = [
        {"hwnd": 1, "pid": 9, "title": "灵犀成长计划", "rect": (0, 0, 1100, 720), "visible": True},
        {"hwnd": 2, "pid": 7, "title": "其他程序", "rect": (0, 0, 1900, 1000), "visible": True},
        {"hwnd": 3, "pid": 9, "title": "灵犀成长计划", "rect": (0, 0, 1100, 720), "visible": False},
    ]
    check("pick_growth_window：同 PID + 可见 → 命中", wl.pick_growth_window(windows, 9) == 1)
    check("pick_growth_window：pid=0 不筛 PID 仍取可见那扇", wl.pick_growth_window(windows, 0) == 1)
    check(
        "pick_growth_window：最小化占位矩形排除",
        wl.pick_growth_window(
            [{"hwnd": 4, "pid": 9, "title": "灵犀成长计划", "rect": (-32000, -32000, -31890, -31980), "visible": True}],
            9,
        ) is None,
    )
    check(
        "pick_growth_window：小壳窗排除",
        wl.pick_growth_window([{"hwnd": 5, "pid": 9, "title": "灵犀成长计划", "rect": (0, 0, 200, 100), "visible": True}], 9)
        is None,
    )
    check(
        "pick_growth_window：多扇取面积最大",
        wl.pick_growth_window(
            [
                {"hwnd": 6, "pid": 9, "title": "灵犀成长计划", "rect": (0, 0, 700, 500), "visible": True},
                {"hwnd": 7, "pid": 9, "title": "灵犀成长计划", "rect": (0, 0, 1100, 720), "visible": True},
            ],
            9,
        ) == 7,
    )


def test_constants():
    print("[3.4] 常量：区域/预算/并块内缩")
    check("主界面卡片区 x ≤ 0.35w", 0.2 <= wl.MAIN_CARD_REGION_X_MAX_FRAC <= 0.5, wl.MAIN_CARD_REGION_X_MAX_FRAC)
    check("主界面卡片区 y ≥ 0.80h（实测 0.883）", 0.7 <= wl.MAIN_CARD_REGION_Y_MIN_FRAC <= 0.9, wl.MAIN_CARD_REGION_Y_MIN_FRAC)
    check(
        "成长页左卡区覆盖左卡（x ≤ 0.35w、y 0.40-0.88）",
        wl.GROWTH_CARD_REGION_X_MAX_FRAC == 0.35
        and (wl.GROWTH_CARD_REGION_Y_MIN_FRAC, wl.GROWTH_CARD_REGION_Y_MAX_FRAC) == (0.40, 0.88),
        (wl.GROWTH_CARD_REGION_X_MAX_FRAC, wl.GROWTH_CARD_REGION_Y_MIN_FRAC, wl.GROWTH_CARD_REGION_Y_MAX_FRAC),
    )
    check(
        "弹窗区域覆盖中央（x 0.20-0.80、y 0.25-0.80）",
        (
            wl.DIALOG_REGION_X_MIN_FRAC,
            wl.DIALOG_REGION_X_MAX_FRAC,
            wl.DIALOG_REGION_Y_MIN_FRAC,
            wl.DIALOG_REGION_Y_MAX_FRAC,
        ) == (0.20, 0.80, 0.25, 0.80),
    )
    check("claimed 候选含「今日已领」「已领取」", "今日已领" in wl.GROWTH_CLAIMED_TEXTS and "已领取" in wl.GROWTH_CLAIMED_TEXTS)
    check("claimed 候选不误伤未领态「立即领取」", not any(k in "立即领取" for k in wl.GROWTH_CLAIMED_TEXTS))
    check("登录卡锚点含「每日登录领奖励」", "每日登录领奖励" in wl.LOGIN_CARD_ANCHOR_TEXTS)
    check("成长卡锚点含「成长计划」/「好礼多多」", "成长计划" in wl.MAIN_GROWTH_CARD_ANCHOR_TEXTS and "好礼多多" in wl.MAIN_GROWTH_CARD_ANCHOR_TEXTS)
    check("成长页左卡锚点含「每日登录奖励」", "每日登录奖励" in wl.GROWTH_CARD_ANCHOR_TEXTS)
    check("轮播等卡预算 25-60s（6s 一张、3 张一轮≈18s）", 25 <= wl.MAIN_CARD_WAIT_SEC <= 60, wl.MAIN_CARD_WAIT_SEC)
    check("点卡后等成长窗 10-30s", 10 <= wl.GROWTH_WINDOW_WAIT_SEC <= 30, wl.GROWTH_WINDOW_WAIT_SEC)
    check("成长页状态等待 20-30s（页面秒开，白屏不干等 60s）", 20 <= wl.GROWTH_PAGE_WAIT_SEC <= 30, wl.GROWTH_PAGE_WAIT_SEC)
    check("空白页重开次数 = 1", wl.GROWTH_BLANK_REOPEN_MAX == 1, wl.GROWTH_BLANK_REOPEN_MAX)
    check("空白页正文门槛位于标题栏下方（0.05-0.15）", 0.05 <= wl.GROWTH_BODY_Y_MIN_FRAC <= 0.15, wl.GROWTH_BODY_Y_MIN_FRAC)
    check("点击后核验预算 10-60s", 10 <= wl.VERIFY_POLL_SEC <= 60, wl.VERIFY_POLL_SEC)
    check("并块右内缩 20-40px（实测 23-31）", 20 <= wl.MERGED_BUTTON_INSET_RIGHT <= 40, wl.MERGED_BUTTON_INSET_RIGHT)
    check("并块底内缩 5-20px（实测 10-11）", 5 <= wl.MERGED_BUTTON_INSET_BOTTOM <= 20, wl.MERGED_BUTTON_INSET_BOTTOM)
    check("成长窗标题关键词 = 灵犀成长计划", wl.GROWTH_WINDOW_TITLE_KEYWORD == "灵犀成长计划")


# ── [4] claim_daily 打桩 ─────────────────────────────────────────────────
class _Fake:
    """把 claim_daily 的窗口/OCR/点击/等待全部打桩。"""

    def __init__(self, main_ocr=(), growth_ocr=(), growth_open=True, initial_growth=None):
        self.main_q = list(main_ocr)
        self.growth_q = list(growth_ocr)
        self.growth = initial_growth
        self.growth_open = growth_open
        self.clicks = []
        self.closed = []

    def ocr(self, _logger, hwnd):
        queue = self.main_q if hwnd == MAIN_HWND else self.growth_q
        if not queue:
            return []
        return queue.pop(0) if len(queue) > 1 else list(queue[0])

    def click(self, hwnd, lx, ly):
        self.clicks.append((int(hwnd), int(lx), int(ly)))
        if hwnd == MAIN_HWND and self.growth_open and self.growth is None:
            self.growth = GROWTH_HWND
        return True

    def find_growth(self, _main_hwnd):
        return self.growth

    def find_wait(self, _main_hwnd, _timeout, stop_check=None):
        return self.growth

    def wait(self, _logger, hwnd, judge, _timeout, _interval, stop_check=None):
        return judge(self.ocr(_logger, hwnd))

    def close_window(self, _logger, hwnd, _timeout, stop_check=None):
        self.closed.append(int(hwnd))
        self.growth = None
        return True


def _run_claim(fake, **kwargs):
    original = {
        "_window_rect": wl._window_rect,
        "_ensure_visible": wl._ensure_visible,
        "_ocr": wl._ocr,
        "_click": wl._click,
        "_wait_for": wl._wait_for,
        "find_growth_window": wl.find_growth_window,
        "_wait_for_growth_window": wl._wait_for_growth_window,
        "_close_window": wl._close_window,
        "_close_success_dialog": wl._close_success_dialog,
        "_sleep": wl._sleep,
        "MAIN_CARD_WAIT_SEC": wl.MAIN_CARD_WAIT_SEC,
        "GROWTH_WINDOW_WAIT_SEC": wl.GROWTH_WINDOW_WAIT_SEC,
    }

    def rect_of(hwnd):
        return MAIN_RECT if hwnd == MAIN_HWND else GROWTH_RECT

    wl._window_rect = rect_of
    wl._ensure_visible = lambda _hwnd: (True, "")
    wl._ocr = fake.ocr
    wl._click = fake.click
    wl._wait_for = fake.wait
    wl.find_growth_window = fake.find_growth
    wl._wait_for_growth_window = fake.find_wait
    wl._close_window = fake.close_window
    wl._close_success_dialog = lambda *_a, **_k: True
    wl._sleep = lambda _sec, _sc=None: True
    wl.MAIN_CARD_WAIT_SEC = 0.25
    wl.GROWTH_WINDOW_WAIT_SEC = 0.05
    ok, msg = wl.claim_daily(_logger(), MAIN_HWND, timeout_sec=60, stop_check=kwargs.get("stop_check"))

    def restore():
        for name, fn in original.items():
            setattr(wl, name, fn)

    return ok, msg, restore


def test_claim_daily_behavior():
    print("[4] claim_daily 打桩：幂等 / 成功 / 失败 / 停止 / 已开窗复用")

    # 1) 主界面卡片显示已领取 → 幂等零点击
    fake = _Fake(main_ocr=[main_login_claimed()])
    ok, msg, restore = _run_claim(fake)
    try:
        check("主界面「已领取」→ 直接成功", ok, (ok, msg))
        check("已领取：零点击", not fake.clicks, fake.clicks)
        check("已领取：不关任何窗口", not fake.closed, fake.closed)
        check("已领取：说明含「已领取」", "已领取" in msg, msg)
    finally:
        restore()

    # 2) 主界面登录卡可领 → 点前往领取 → 成长页可领 → 点立即领取 → 成功弹窗 → 关本轮开的窗
    fake = _Fake(
        main_ocr=[[], main_login_claimable()],
        growth_ocr=[growth_claimable(), growth_dialog()],
    )
    ok, msg, restore = _run_claim(fake)
    try:
        check("可领全链路 → 成功", ok, (ok, msg))
        check("成功：点击顺序 = 主窗「前往领取」(263,838) → 成长窗「立即领取」(229,556)",
              [(h, lx, ly) for h, lx, ly in fake.clicks] == [(MAIN_HWND, 263, 838), (GROWTH_HWND, 229, 556)],
              fake.clicks)
        check("成功：说明含「奖励已到账」", "奖励已到账" in msg, msg)
        check("成功：关掉本轮打开的成长计划窗", fake.closed == [GROWTH_HWND], fake.closed)
    finally:
        restore()

    # 2b) 窗口原点偏移时点击坐标换算为窗口内坐标
    fake = _Fake(main_ocr=[main_login_claimable()], growth_ocr=[growth_claimable(), growth_dialog()])
    fake.growth = GROWTH_HWND  # 已开窗 → 直接走成长页，不点主界面卡
    ok, msg, restore = _run_claim(fake)
    try:
        check("已开成长窗：直接走成长页成功", ok, (ok, msg))
        check("已开成长窗：只点成长页「立即领取」", [(h, lx, ly) for h, lx, ly in fake.clicks] == [(GROWTH_HWND, 229, 556)], fake.clicks)
        check("用户已开的成长窗：收尾不关闭", not fake.closed, fake.closed)
        check("已开窗成功说明含领取成功", "领取成功" in msg, msg)
    finally:
        restore()

    # 3) 主界面登录卡被滤掉（已领），轮到「灵犀成长计划」卡 → 点立即前往 → 成长页今日已领
    fake = _Fake(
        main_ocr=[main_invite_card(), main_growth_card()],
        growth_ocr=[growth_claimed()],
    )
    ok, msg, restore = _run_claim(fake)
    try:
        check("成长计划卡兜底路径 → 成功", ok, (ok, msg))
        check("成长计划卡：点击主窗「立即前往」后零点击成长页",
              [(h, lx, ly) for h, lx, ly in fake.clicks] == [(MAIN_HWND, 263, 838)], fake.clicks)
        check("成长页「今日已领」幂等说明含「今日已领」", "今日已领" in msg, msg)
        check("成长计划卡兜底成功：关本轮打开的成长窗", fake.closed == [GROWTH_HWND], fake.closed)
    finally:
        restore()

    # 3b) 成长页直接「今日已领」（已开窗）→ 幂等、零点击
    fake = _Fake(growth_ocr=[growth_claimed()], initial_growth=GROWTH_HWND)
    ok, msg, restore = _run_claim(fake)
    try:
        check("成长页今日已领：成功且零点击", ok and not fake.clicks, (ok, msg, fake.clicks))
        check("成长页今日已领：说明含「今日已领」", "今日已领" in msg, msg)
    finally:
        restore()

    # 4) 点击立即领取后无成功证据 → 失败
    fake = _Fake(main_ocr=[main_login_claimable()], growth_ocr=[growth_claimable(), growth_claimable(), growth_claimable()])
    ok, msg, restore = _run_claim(fake)
    try:
        check("点「立即领取」后无成功证据：必须失败", not ok, (ok, msg))
        check("无成功证据：说明含「未见」", "未见" in msg, msg)
        check("无成功证据：点了一次立即领取", [c for c in fake.clicks if c[0] == GROWTH_HWND] == [(GROWTH_HWND, 229, 556)], fake.clicks)
        check("失败时保留成长窗（不关）", not fake.closed, fake.closed)
    finally:
        restore()

    # 5) 点击后卡片直接变「今日已领」→ 成功
    fake = _Fake(main_ocr=[main_login_claimable()], growth_ocr=[growth_claimable(), growth_claimed()])
    ok, msg, restore = _run_claim(fake)
    try:
        check("点击后卡片变「今日已领」→ 成功", ok, (ok, msg))
        check("点击后变今日已领：说明含「今日已领」", "今日已领" in msg, msg)
    finally:
        restore()

    # 6) 上次遗留成功弹窗 → 按今日已领、零点击立即领取
    fake = _Fake(growth_ocr=[growth_dialog()], initial_growth=GROWTH_HWND)
    ok, msg, restore = _run_claim(fake)
    try:
        check("遗留「奖励已到账」弹窗：按今日已领通过", ok and not fake.clicks, (ok, msg, fake.clicks))
        check("遗留弹窗：说明含「奖励已到账」", "奖励已到账" in msg, msg)
        check("遗留弹窗：用户已开窗不关闭", not fake.closed, fake.closed)
    finally:
        restore()

    # 7) 主界面轮播卡等不到（邀请卡/空帧/被 × 关掉）→ 失败、零点击
    fake = _Fake(main_ocr=[main_invite_card()])
    ok, msg, restore = _run_claim(fake)
    try:
        check("轮播卡等不到：必须失败（不按幂等糊弄）", not ok, (ok, msg))
        check("轮播卡等不到：零点击", not fake.clicks, fake.clicks)
        check("轮播卡等不到：说明含「未找到」", "未找到" in msg, msg)
    finally:
        restore()

    # 8) 点卡后成长窗没出来 → 失败
    fake = _Fake(main_ocr=[main_login_claimable()], growth_open=False)
    ok, msg, restore = _run_claim(fake)
    try:
        check("点卡后成长窗没出来：失败", not ok, (ok, msg))
        check("成长窗没出来：说明含「未找到」或「未出现」", ("未找到" in msg) or ("未出现" in msg), msg)
        check("成长窗没出来：点过主界面卡（次数 ≥ 1）", any(c[0] == MAIN_HWND for c in fake.clicks), fake.clicks)
    finally:
        restore()

    # 9) 停止标志：立即失败、零点击
    fake = _Fake(main_ocr=[main_login_claimable()], growth_ocr=[growth_claimable()])
    ok, msg, restore = _run_claim(fake, stop_check=lambda: True)
    try:
        check("停止标志：失败且零点击", (not ok) and not fake.clicks, (ok, msg, fake.clicks))
        check("停止标志：说明含「停止」", "停止" in msg, msg)
    finally:
        restore()

    # 10) 成长页等不到状态（页面未加载/空白白屏）→ 重开 1 次仍空白 → 失败
    fake = _Fake(main_ocr=[main_login_claimable()], growth_ocr=[[_blk("灵犀成长计划", 68, 11)]])
    ok, msg, restore = _run_claim(fake)
    try:
        check("成长页无「每日登录奖励」状态：失败", not ok, (ok, msg))
        check("成长页无状态：说明含「未见」与「空白」", "未见" in msg and "空白" in msg, msg)
        check("成长页空白：触发 1 次关窗重开", fake.closed == [GROWTH_HWND], fake.closed)
        check("成长页无状态：说明含「已重开 1 次」", "已重开 1 次" in msg, msg)
        check("成长页无状态：零点击（成长页）", not any(c[0] == GROWTH_HWND for c in fake.clicks), fake.clicks)
    finally:
        restore()

    # 10b) 成长页首次空白 → 关窗重开后加载出可领态 → 领取成功并收尾关窗
    fake = _Fake(
        main_ocr=[main_login_claimable(), main_login_claimable()],
        growth_ocr=[
            [_blk("灵犀成长计划", 68, 11), _blk("□", 1040, 12), _blk("×", 1068, 12)],
            growth_claimable(),
            growth_dialog(),
        ],
    )
    ok, msg, restore = _run_claim(fake)
    try:
        check("空白页重开后加载成功 → 领取成功", ok, (ok, msg))
        check("空白页重开：关窗 2 次（1 次重开 + 1 次成功收尾）", fake.closed == [GROWTH_HWND, GROWTH_HWND], fake.closed)
        growth_clicks = [c for c in fake.clicks if c[0] == GROWTH_HWND]
        check(
            "空白页重开：成功点击成长页「立即领取」",
            growth_clicks == [(GROWTH_HWND, 229, 556)],
            fake.clicks,
        )
    finally:
        restore()

    # 10c) 成长页已有正文（未登录/页面改版，非白屏）→ 不重开直接失败
    fake = _Fake(
        main_ocr=[main_login_claimable()],
        growth_ocr=[[_blk("灵犀成长计划", 68, 11), _blk("请先登录", 540, 360)]],
    )
    ok, msg, restore = _run_claim(fake)
    try:
        check("成长页非空白缺卡片：失败且不重开", (not ok) and not fake.closed, (ok, msg, fake.closed))
        check("成长页非空白缺卡片：说明不含「空白」", "空白" not in msg, msg)
    finally:
        restore()

    # 10d) 用户已打开的成长窗空白 → 不关用户窗口，直接失败
    fake = _Fake(
        growth_ocr=[[_blk("灵犀成长计划", 68, 11)]],
        initial_growth=GROWTH_HWND,
    )
    ok, msg, restore = _run_claim(fake)
    try:
        check("用户已开空白窗：失败且不关窗", (not ok) and not fake.closed, (ok, msg, fake.closed))
        check("用户已开空白窗：说明含「空白」", "空白" in msg, msg)
    finally:
        restore()


def test_close_success_dialog():
    print("[5] 成功弹窗关闭：点「知道了」并确认消失")
    seq = [growth_dialog(), []]
    clicks = []
    original = (wl._ocr, wl._click, wl._sleep, wl.CLOSE_WAIT_SEC)
    wl._ocr = lambda *_a, **_k: seq.pop(0) if seq else []
    wl._click = lambda hwnd, lx, ly: clicks.append((int(hwnd), int(lx), int(ly))) or True
    wl._sleep = lambda _sec, _sc=None: True
    try:
        closed = wl._close_success_dialog(_logger(), GROWTH_HWND, GROWTH_RECT)
    finally:
        wl._ocr, wl._click, wl._sleep, wl.CLOSE_WAIT_SEC = original
    check("关闭弹窗：点知道了后消失 → True", closed is True, closed)
    check("关闭弹窗：点击坐标 = 「知道了」(715,473) 窗口内", clicks == [(GROWTH_HWND, 715, 473)], clicks)

    seq = [growth_dialog()]
    clicks = []
    original = (wl._ocr, wl._click, wl._sleep, wl.CLOSE_WAIT_SEC)
    wl._ocr = lambda *_a, **_k: seq[0]
    wl._click = lambda hwnd, lx, ly: clicks.append((int(hwnd), int(lx), int(ly))) or True
    wl._sleep = lambda _sec, _sc=None: True
    wl.CLOSE_WAIT_SEC = 0.15
    try:
        closed = wl._close_success_dialog(_logger(), GROWTH_HWND, GROWTH_RECT)
    finally:
        wl._ocr, wl._click, wl._sleep, wl.CLOSE_WAIT_SEC = original
    check("关闭弹窗：弹窗关不掉 → False 且点过知道了", closed is False and bool(clicks), (closed, clicks[:3]))


def test_close_window():
    print("[6] 收尾关窗（WM_CLOSE）")
    with patch("win32gui.PostMessage") as post, patch("win32gui.IsWindow", return_value=False):
        ok = wl._close_window(_logger(), GROWTH_HWND, 0.2)
    check("WM_CLOSE 后窗口销毁 → True", ok is True, ok)
    check("确实发了 WM_CLOSE 且带目标 HWND", post.call_args is not None and post.call_args[0][0] == GROWTH_HWND, post.call_args)
    with patch("win32gui.PostMessage") as post, patch("win32gui.IsWindow", return_value=True),             patch("win32gui.IsWindowVisible", return_value=True):
        orig_sleep = wl._sleep
        wl._sleep = lambda _sec, _sc=None: True
        try:
            ok = wl._close_window(_logger(), GROWTH_HWND, 0.1)
        finally:
            wl._sleep = orig_sleep
    check("窗口一直没关掉 → 超时返回 False（只告警不判失败）", ok is False, ok)


def main():
    test_wiring()
    test_schema_contract()
    test_main_card_state()
    test_button_and_click_point()
    test_growth_card_state()
    test_regions_and_dialog()
    test_constants()
    test_claim_daily_behavior()
    test_close_success_dialog()
    test_close_window()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
