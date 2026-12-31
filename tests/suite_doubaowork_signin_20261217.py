# -*- coding: utf-8 -*-
"""DoubaoWork 每日签到领取回归（2026-12-17）。

背景：豆包工作 2026-12-17 客户端左侧栏底部新增「今日签到领 200 额度」卡片
（副标题「额度可用于完成工作任务」+ 蓝底通栏按钮 [立即签到]）。用户要求并入
薅羊毛集合。实机取证（用户截图 OCR + 前端日志）：点「立即签到」0.4s 后卡片被
移出侧栏（sidebar_card_popup_action_result {buttonId:checkin, cardCode:daily_signin,
outcome:exit} → sidebar_card_popup_emptied）。因此：
  - 卡片缺席不能直接当已领（未登录/活动未下发/页面未加载也会缺席）→ 用应用
    前端日志当天是否已有签到成功记录作第二证据；日志也没有则 fail-closed 失败。
  - 实现镜像 lingxi_claim / raccoon_claim：内建动作 doubaowork_claim_daily，
    全 OCR 零模板，锚点 + 正下方按钮相对纵距校验，human_move 点击。

本套件锁：
[1] 接线锁：WOOL_FLOW_KEYS 含 DOUBAOWORK；GUI/WebUI 显示名、WoolFlow
    friendly_note、路径配置页覆盖；内建动作已登记且模块函数存在；
    WOOL_CLAIM_VERIFY_ACTIONS 收录；schema 去掉 DOUBAOWORK 开合特例
    （WOOL 流程以 wool_open_close_app 收尾前必须有非 optional 核验步）；
[2] doubaowork_claim 纯函数：card_state（claimable/claimed/absent，无锚点不认）、
    按钮块选择（锚点正下方 + 纵距上限）、并块点击点换算、纵距比例、
    主界面文字判定、前端日志行/文本判定；2026-12-29 卡片改版夹具
    （「签到领 200 额度」+「天天来豆包，免费领额度」+ 右侧「立即签到」）；
[3] 常量：锚点词 / 按钮词 / 已签词 / 等待与核验预算；
[4] claim_daily 真机交互层打桩：可领→点击→卡片消失成功 / 已签幂等零点击 /
    卡片缺席+今日日志有记录幂等 / 卡片缺席+无日志必失败（不伪造幂等成功）/
    OCR 全空必失败 / 锚点在按钮认不出必失败 / 点击后无证据必失败 / 停止标志 /
    点击位漂移补点 / 日志兜底核验；
[5] 前端日志文件读取：当天文件命中、只见旧日期行不算、mtime 旧文件不算。

跑法：.venv\\Scripts\\python.exe tests\\suite_doubaowork_signin_20261217.py
"""

import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.doubaowork_claim as dclaim  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.services.launch_task_catalog as catalog  # noqa: E402
from wool_config_contract import setup_wizard_flow_exe_checks  # noqa: E402

FAILURES = []

# 实机截图测量坐标（1919×1031 窗口客户区；见模块 docstring）：
#   标题 (86,871) / 副标题 (85,892) / 按钮文字 (112,931)
SAMPLE_TITLE = {"text": "今日签到领 200 额度", "center": (86, 871), "box": (18, 860, 154, 882)}
SAMPLE_SUBTITLE = {"text": "额度可用于完成工作任务", "center": (85, 892), "box": (16, 882, 154, 902)}
SAMPLE_BUTTON = {"text": "立即签到", "center": (112, 931), "box": (82, 920, 142, 942)}
SAMPLE_MAIN = [
    {"text": "新工作任务", "center": (67, 107)},
    {"text": "豆包工作", "center": (62, 63)},
    {"text": "发送消息或创建任务.../使用技能 @ 添加资料", "center": (770, 941)},
]
RECT = (0, 0, 1919, 1031)

# 2026-12-29 10:45:23 实机改版卡片（标注图
# data/artifacts/ocr_debug/ocr_match_DOUBAOWORK_s1_等待豆包工作主界面_1798512322993.jpg
# 实测；原帧 1936×1048）：标题「签到领 200 额度」+ 副标题「天天来豆包，免费领额度」
# + 卡片右侧「立即签到」。日志 auto_runner.log:6403-6405 逐块文本一致。
SAMPLE_NEW_TITLE = {"text": "签到领 200 额度", "center": (86, 887), "box": (18, 876, 154, 898)}
SAMPLE_NEW_SUBTITLE = {
    "text": "天天来豆包，免费领额度",
    "center": (94, 943),
    "box": (25, 935, 163, 951),
}
SAMPLE_NEW_BUTTON = {"text": "立即签到", "center": (234, 937), "box": (206, 929, 262, 945)}
RECT_NEW = (0, 0, 1936, 1048)


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _logger():
    import logging

    log = logging.getLogger("GameAutomation.test_doubaowork_signin")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def test_wiring():
    print("[1] 接线锁：流程键 / 显示名 / 内建动作 / schema 契约")
    check("WOOL_FLOW_KEYS 含 DOUBAOWORK", "DOUBAOWORK" in btr.WOOL_FLOW_KEYS, btr.WOOL_FLOW_KEYS)
    from game_auto.ui.bridge_views.automation import AutomationView

    check(
        "GUI _WOOL_FLOW_META 显示名改为 豆包工作 每日签到",
        AutomationView._WOOL_FLOW_META.get("DOUBAOWORK") == "豆包工作 每日签到",
        AutomationView._WOOL_FLOW_META.get("DOUBAOWORK"),
    )
    webui_src = (PROJECT_ROOT / "src/game_auto/ui/webui/api/wool.py").read_text(encoding="utf-8")
    check("WebUI meta 含 DOUBAOWORK 每日签到", '"DOUBAOWORK": "豆包工作 每日签到"' in webui_src)
    note = str(catalog.STANDALONE_TASK_APPS.get("WoolFlow", {}).get("friendly_note") or "")
    check("WoolFlow friendly_note 提及 豆包工作 每日签到", "豆包工作 每日签到" in note, note)
    check("内建动作登记 BUILTIN_ACTIONS", "doubaowork_claim_daily" in schema.BUILTIN_ACTIONS)
    check("内建动作登记 _BUILTIN_ACTIONS", "doubaowork_claim_daily" in ffr._BUILTIN_ACTIONS)
    check("WOOL_CLAIM_VERIFY_ACTIONS 收录 doubaowork_claim_daily",
          "doubaowork_claim_daily" in schema.WOOL_CLAIM_VERIFY_ACTIONS)
    spec = ffr._STEP_ACTION_SPECS.get("doubaowork_claim_daily")
    check("_STEP_ACTION_SPECS 指向 .doubaowork_claim/claim_daily",
          spec is not None and spec.module == ".doubaowork_claim" and spec.target == "claim_daily",
          spec)
    check("doubaowork_claim.claim_daily 可导入", callable(getattr(dclaim, "claim_daily", None)))

    cfg = {
        "enabled": True,
        "window_title_keywords": ["豆包工作"],
        "steps": [
            {"name": "等主界面", "action": "wait_template", "target_text": ["新工作任务"]},
            {"name": "每日签到", "action": "doubaowork_claim_daily"},
            {"name": "打开即关闭", "action": "wool_open_close_app"},
        ],
    }
    errs = schema.errors(schema.validate_flow_config(cfg, "DOUBAOWORK", check_templates=False))
    check("标准三步配置 schema 零错误", errs == [], errs)
    check("终验步下标 = [签到步, 收尾步]",
          schema.wool_required_verify_indices(cfg, "DOUBAOWORK") == [1, 2],
          schema.wool_required_verify_indices(cfg, "DOUBAOWORK"))
    bad_only_close = {
        "enabled": True,
        "window_title_keywords": ["豆包工作"],
        "steps": [{"name": "打开即关闭", "action": "wool_open_close_app"}],
    }
    errs_only = schema.errors(
        schema.validate_flow_config(bad_only_close, "DOUBAOWORK", check_templates=False)
    )
    check("DOUBAOWORK 仅开合一步（无签到核验）被 schema 拦截", len(errs_only) == 1, errs_only)

    # 2026-12-29：悬浮签到卡只露面约 2.5s，步骤1 等主界面后不再白等 1s post_delay
    for cfg_name in ("flow_configs.example.json", "flow_configs.json"):
        cfg_path = PROJECT_ROOT / cfg_name
        if not cfg_path.exists():
            continue
        fcfg = json.loads(cfg_path.read_text(encoding="utf-8")).get("DOUBAOWORK") or {}
        steps = fcfg.get("steps") or []
        delay = steps[0].get("post_delay_sec") if steps else None
        check(f"{cfg_name}: DOUBAOWORK 步骤1 post_delay_sec ≤0.2（抢悬浮卡窗口）",
              delay is not None and float(delay) <= 0.2, delay)

    for app_cfg_path in (PROJECT_ROOT / "app_config.json", PROJECT_ROOT / "data" / "app_config.json"):
        if not app_cfg_path.exists():
            continue
        app_cfg = json.loads(app_cfg_path.read_text(encoding="utf-8"))
        exe = str((app_cfg.get("flow_exe_paths") or {}).get("DOUBAOWORK") or "")
        check(f"flow_exe_paths.DOUBAOWORK 已配（{app_cfg_path.name}）", bool(exe), exe)
        if exe:
            check("DOUBAOWORK 入口路径实际存在", os.path.exists(exe), exe)
        break
    for text, ok in setup_wizard_flow_exe_checks(PROJECT_ROOT, btr.WOOL_FLOW_KEYS):
        check(text, ok)


def test_pure_functions():
    print("[2] doubaowork_claim 纯函数")
    unclaimed = [SAMPLE_TITLE, SAMPLE_SUBTITLE, SAMPLE_BUTTON, *SAMPLE_MAIN]
    check("card_state: 实机坐标未领态 → claimable",
          dclaim.card_state(unclaimed, RECT) == "claimable",
          dclaim.card_state(unclaimed, RECT))
    # 2026-12-29 改版文案（实机失败帧夹具）：旧白名单只认「今日签到领」会判 absent
    new_card = [SAMPLE_NEW_TITLE, SAMPLE_NEW_SUBTITLE, SAMPLE_NEW_BUTTON, *SAMPLE_MAIN]
    check("card_state: 2026-12-29 改版卡片（签到领 200 额度+天天来豆包+右侧立即签到）→ claimable",
          dclaim.card_state(new_card, RECT_NEW) == "claimable",
          dclaim.card_state(new_card, RECT_NEW))
    new_btn = dclaim.claim_button_block(new_card, RECT_NEW)
    check("按钮块: 改版卡片选中右侧「立即签到」", new_btn is SAMPLE_NEW_BUTTON, new_btn)
    check("点击点: 改版卡片取按钮中心 (234, 937)",
          new_btn is not None and dclaim.claim_click_point(new_btn) == (234, 937),
          dclaim.claim_click_point(new_btn) if new_btn else None)
    new_gap = dclaim.anchor_button_gap_frac(new_card, SAMPLE_NEW_BUTTON, RECT_NEW)
    check(f"纵距比例: 改版卡片标题→按钮 ≈0.048h（实际 {new_gap}）",
          new_gap is not None and 0.03 <= new_gap <= 0.08, new_gap)
    # 新卡按钮在右侧、与副标题几乎同一水平线（dy<0）：只有副标题时拿不到「锚点下方按钮」→ absent
    check("card_state: 改版卡片只有副标题+按钮（按钮不在锚点下方）→ absent（不盲点）",
          dclaim.card_state([SAMPLE_NEW_SUBTITLE, SAMPLE_NEW_BUTTON], RECT_NEW) == "absent")
    claimed = [SAMPLE_TITLE, SAMPLE_SUBTITLE, {"text": "已签到", "center": (112, 931)}]
    check("card_state: 卡片+已签到文案 → claimed",
          dclaim.card_state(claimed, RECT) == "claimed")
    check("card_state: 无锚点的「立即签到」→ absent（防点到页面别处）",
          dclaim.card_state([{"text": "立即签到", "center": (600, 500)}], RECT) == "absent")
    check("card_state: 无锚点的「已签到」→ absent",
          dclaim.card_state([{"text": "已签到", "center": (600, 500)}], RECT) == "absent")
    check("card_state: 空结果 → absent", dclaim.card_state([], RECT) == "absent")
    check("card_state: 并块（锚点+立即签到）→ claimable",
          dclaim.card_state(
              [{"text": "今日签到领200额度额度可用于完成工作任务立即签到",
                "center": (85, 901), "box": (16, 860, 154, 942)}],
              RECT,
          ) == "claimable",
          dclaim.card_state(
              [{"text": "今日签到领200额度额度可用于完成工作任务立即签到",
                "center": (85, 901), "box": (16, 860, 154, 942)}],
              RECT,
          ))
    far_button = [SAMPLE_TITLE, SAMPLE_SUBTITLE, {"text": "立即签到", "center": (112, 1200)}]
    check("card_state: 按钮距锚点纵距超限 → absent（不按错位帧点击）",
          dclaim.card_state(far_button, RECT) == "absent")

    btn = dclaim.claim_button_block
    picked = btn(unclaimed, RECT)
    check("按钮块: 选中锚点正下方的独立「立即签到」块", picked is SAMPLE_BUTTON, picked)
    dup = [
        SAMPLE_TITLE,
        SAMPLE_SUBTITLE,
        {"text": "立即签到", "center": (900, 300), "box": (860, 290, 940, 312)},
        SAMPLE_BUTTON,
    ]
    check("按钮块: 页面别处的同名块不抢（取离锚点最近的下方块）",
          btn(dup, RECT) is SAMPLE_BUTTON, btn(dup, RECT))
    check("按钮块: 无锚点 → None", btn([{"text": "立即签到", "center": (112, 931)}], RECT) is None)
    above_only = [
        SAMPLE_TITLE,
        {"text": "立即签到", "center": (112, 800), "box": (82, 790, 142, 812)},
    ]
    check("按钮块: 锚点上方（dy<0）的块不选", btn(above_only, RECT) is None)
    check("按钮块: 锚点+并块可兜底",
          btn([{"text": "今日签到领200额度额度可用于完成工作任务立即签到",
                "center": (85, 901), "box": (16, 860, 154, 942)}], RECT) is not None)
    check("按钮块: 含锚点但无「立即签到」→ None",
          btn([{"text": "今日签到领200额度额度可用于完成工作任务"}], RECT) is None)

    gap = dclaim.anchor_button_gap_frac(unclaimed, SAMPLE_BUTTON, RECT)
    # 两个锚点取较近的副标题 → 按钮纵距 39px ≈ 0.038h（标题→按钮 60px ≈ 0.058h）。
    check(f"纵距比例: 实机样本 ≈0.038~0.058（实际 {gap}）",
          gap is not None and 0.02 <= gap <= 0.08, gap)
    check("纵距比例: 按钮在锚点上方 → None",
          dclaim.anchor_button_gap_frac(
              [SAMPLE_TITLE], {"text": "立即签到", "center": (112, 700)}, RECT
          ) is None)
    check("纵距比例: 无 rect → None", dclaim.anchor_button_gap_frac(unclaimed, SAMPLE_BUTTON, None) is None)

    pt = dclaim.claim_click_point
    check("点击点: 精确块取中心", pt(SAMPLE_BUTTON) == (112, 931), pt(SAMPLE_BUTTON))
    merged = {
        "text": "今日签到领200额度额度可用于完成工作任务立即签到",
        "center": (85, 901),
        "box": (16, 860, 154, 942),
    }
    # 并块：box 为截图局部坐标、center 为屏幕绝对坐标；按钮在块最底行：
    # y = 块底缘(942) - 内缩(12) = 930；换算成相对块中心的偏移叠加到 center(901)。
    check("点击点: 并块取底缘内缩后的按钮位",
          pt(merged) == (85, 930), pt(merged))
    check("点击点: 缺 center → None", pt({"text": "立即签到"}) is None)

    check("main_ui_present: 实机主界面文字 → True", dclaim.main_ui_present(SAMPLE_MAIN))
    check("main_ui_present: 只有卡片文字 → False",
          not dclaim.main_ui_present([SAMPLE_TITLE, SAMPLE_SUBTITLE, SAMPLE_BUTTON]))
    check("main_ui_present: 空 → False", not dclaim.main_ui_present([]))

    # 前端日志行判定（取自 2026-12-17 22:19:34 用户手动点击实机记录形态）
    real_line = (
        '[33512:30048:1217/221934.179:INFO:FRONTEND(0)] [neotix] [office-api-logger]  '
        '"[webview][unknown][flow-web][logifier-report]: {"version":1,"type":"event",'
        '"level":"info","eventName":"sidebar_card_popup_action_result","meta":'
        '{"buttonId":"checkin","campaignGroupCode":"pc_incentive_task_mvp_v3",'
        '"cardCode":"daily_signin","durationMs":416,"interactionType":"CheckIn",'
        '"outcome":"exit"}}", source:  (0)'
    )
    check("日志行: 实机签到成功记录 → True", dclaim.log_line_is_signin_result(real_line))
    check("日志行: 去掉 outcome=exit → False",
          not dclaim.log_line_is_signin_result(real_line.replace('"outcome":"exit"', '"outcome":"stay"')))
    check("日志行: 去掉 daily_signin → False",
          not dclaim.log_line_is_signin_result(real_line.replace('daily_signin', 'other_card')))
    check("日志行: emptied 事件不算 result → False",
          not dclaim.log_line_is_signin_result(
              real_line.replace("sidebar_card_popup_action_result", "sidebar_card_popup_emptied")))
    check("日志文本: 当天(12,17) 命中", dclaim.log_text_has_signin_result(real_line, 12, 17))
    check("日志文本: 昨天(12,16) 不命中", not dclaim.log_text_has_signin_result(real_line, 12, 16))
    check("日志文本: 空文本不命中", not dclaim.log_text_has_signin_result("", 12, 17))


def test_constants():
    print("[3] 区域/核验常量")
    check("锚点词含「今日签到领」与副标题全串",
          "今日签到领" in dclaim.CARD_ANCHOR_TEXTS
          and "额度可用于完成工作任务" in dclaim.CARD_ANCHOR_TEXTS,
          dclaim.CARD_ANCHOR_TEXTS)
    check("锚点词含 2026-12-29 改版文案「签到领」「天天来豆包」",
          "签到领" in dclaim.CARD_ANCHOR_TEXTS and "天天来豆包" in dclaim.CARD_ANCHOR_TEXTS,
          dclaim.CARD_ANCHOR_TEXTS)
    check("锚点词不收录「立即签到」本身（防无锚点误点）",
          "立即签到" not in dclaim.CARD_ANCHOR_TEXTS, dclaim.CARD_ANCHOR_TEXTS)
    check("按钮词 = 立即签到", dclaim.CLAIM_BUTTON_TEXT == "立即签到")
    check("已签词含「已签到」且不误伤「立即签到」",
          "已签到" in dclaim.CLAIMED_TEXTS
          and not any(k in dclaim.CLAIM_BUTTON_TEXT for k in dclaim.CLAIMED_TEXTS),
          dclaim.CLAIMED_TEXTS)
    check("纵距上限 0.05~0.5（实测 0.058，留缩放余量）",
          0.05 <= dclaim.ANCHOR_BUTTON_MAX_GAP_FRAC <= 0.5,
          dclaim.ANCHOR_BUTTON_MAX_GAP_FRAC)
    check("并块底缘内缩 0~25px", 0 < dclaim.MERGED_BUTTON_INSET_BOTTOM < 25,
          dclaim.MERGED_BUTTON_INSET_BOTTOM)
    check("卡片等待预算 15~60s", 15 <= dclaim.CARD_WAIT_SEC <= 60, dclaim.CARD_WAIT_SEC)
    check("点击后核验预算 10~60s", 10 <= dclaim.VERIFY_POLL_SEC <= 60, dclaim.VERIFY_POLL_SEC)


def _install_claim_stubs(
    ocr_frames,
    wait_frames,
    clicks,
    log_values,
    rect=(120, 40, 1919, 1031),
    foreground=True,
    ensure_calls=None,
):
    """把 claim_daily 的窗口/OCR/点击/等待/日志读取全部打桩，返回还原函数。"""
    original = {
        "_window_rect": dclaim._window_rect,
        "_ensure_visible": dclaim._ensure_visible,
        "_window_is_foreground": dclaim._window_is_foreground,
        "_ocr": dclaim._ocr,
        "_click": dclaim._click,
        "_wait_for": dclaim._wait_for,
        "_log_has_today_signin": dclaim._log_has_today_signin,
    }
    ocr_seq = list(ocr_frames)
    wait_seq = list(wait_frames)
    logs = list(log_values)

    def fake_ocr(_logger, _hwnd):
        return ocr_seq.pop(0) if ocr_seq else []

    def fake_wait(_logger, _hwnd, judge, _timeout, _interval, stop_check=None):
        while wait_seq:
            frame = wait_seq.pop(0)
            verdict = judge(frame)
            if verdict is not None:
                return verdict
        return None

    def fake_log(_logger=None):
        return logs.pop(0) if logs else False

    def fake_ensure(_hwnd):
        if ensure_calls is not None:
            ensure_calls.append(1)
        return (True, "")

    dclaim._window_rect = lambda _hwnd: rect
    dclaim._ensure_visible = fake_ensure
    dclaim._window_is_foreground = lambda _hwnd: bool(foreground)
    dclaim._ocr = fake_ocr
    dclaim._click = lambda _hwnd, lx, ly: clicks.append((int(lx), int(ly)))
    dclaim._wait_for = fake_wait
    dclaim._log_has_today_signin = fake_log

    def restore():
        for name, fn in original.items():
            setattr(dclaim, name, fn)

    return restore


def _shift_blocks(blocks):
    """把本地测得的坐标块平移到带偏移的窗口屏幕坐标（rect=(120,40,...)）。"""
    ox, oy = 120, 40
    out = []
    for item in blocks:
        moved = dict(item)
        c = item.get("center")
        if c:
            moved["center"] = (c[0] + ox, c[1] + oy)
        b = item.get("box")
        if b and len(b) >= 4:
            moved["box"] = (b[0], b[1], b[2], b[3])
        out.append(moved)
    return out


def test_claim_daily_behavior():
    print("[4] claim_daily 打桩：可领点击成功 / 已签幂等 / 缺席判定 / 失败 / 停止")
    claimable = _shift_blocks([SAMPLE_TITLE, SAMPLE_SUBTITLE, SAMPLE_BUTTON, *SAMPLE_MAIN])
    main_only = _shift_blocks(SAMPLE_MAIN)
    claimed = _shift_blocks([SAMPLE_TITLE, SAMPLE_SUBTITLE, {"text": "已签到", "center": (112, 931)}])

    # 1) 可领 → 点击 → 复核帧已消失 → 核验帧主界面仍在 → 成功
    clicks = []
    ensure_calls = []
    restore = _install_claim_stubs(
        [claimable, main_only], [main_only], clicks, [False], ensure_calls=ensure_calls
    )
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("可领态：点击「立即签到」→ 卡片消失 → 成功", ok is True, (ok, msg))
        check("可领态：点击坐标换算为窗口内 (112, 931)", clicks == [(112, 931)], clicks)
        check("可领态：说明含「签到成功」且提卡片已消失", "签到成功" in msg and "消失" in msg, msg)
        check("可领态：前台窗口走快路径，不调用 _ensure_visible（省 0.8s 聚焦等待）",
              ensure_calls == [], ensure_calls)
    finally:
        restore()

    # 1b) 2026-12-29 改版卡片：同样可领 → 点击按钮中心 → 卡片消失 → 成功
    new_claimable = _shift_blocks(
        [SAMPLE_NEW_TITLE, SAMPLE_NEW_SUBTITLE, SAMPLE_NEW_BUTTON, *SAMPLE_MAIN]
    )
    new_main_only = _shift_blocks(SAMPLE_MAIN)
    clicks = []
    restore = _install_claim_stubs(
        [new_claimable, new_main_only], [new_main_only], clicks, [False], rect=(120, 40, 1936, 1048)
    )
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("改版卡片：可领态 → 点击右侧「立即签到」→ 成功", ok is True, (ok, msg))
        check("改版卡片：点击坐标换算为窗口内 (234, 937)", clicks == [(234, 937)], clicks)
    finally:
        restore()

    # 2) 已签态：零点击幂等
    clicks = []
    restore = _install_claim_stubs([claimed], [], clicks, [False])
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("已签态：直接成功且零点击", ok and not clicks, (ok, msg, clicks))
        check("已签态：说明含「已签」", "已签" in msg, msg)
    finally:
        restore()

    # 3) 卡片缺席 + 今日日志已有签到记录 → 幂等通过
    clicks = []
    restore = _install_claim_stubs([main_only], [], clicks, [True])
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("卡片缺席+日志有记录：幂等成功且零点击", ok and not clicks, (ok, msg, clicks))
        check("卡片缺席+日志有记录：说明写明应用日志确认", "应用日志" in msg, msg)
    finally:
        restore()

    # 4) 卡片缺席 + 无日志 → 必失败（不伪造幂等成功）
    clicks = []
    restore = _install_claim_stubs([main_only, main_only], [], clicks, [False, False])
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("卡片缺席+无日志：必须失败", not ok, (ok, msg))
        check("卡片缺席+无日志：说明含「未找到」", "未找到" in msg, msg)
        check("卡片缺席+无日志：零点击", not clicks, clicks)
    finally:
        restore()

    # 5) 整帧 OCR 全空 → 必失败（引擎/窗口异常）
    clicks = []
    restore = _install_claim_stubs([[]], [], clicks, [False, False])
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("OCR 全空：必须失败", not ok, (ok, msg))
        check("OCR 全空：说明含「OCR 全空」", "OCR 全空" in msg, msg)
    finally:
        restore()

    # 6) 锚点在但按钮认不出 → 失败并给出区分性说明
    clicks = []
    no_button = _shift_blocks([SAMPLE_TITLE, SAMPLE_SUBTITLE, *SAMPLE_MAIN])
    restore = _install_claim_stubs([no_button, no_button], [], clicks, [False, False])
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("锚点在按钮认不出：必须失败", not ok, (ok, msg))
        check("锚点在按钮认不出：说明含「立即签到」", "立即签到" in msg, msg)
        check("锚点在按钮认不出：零点击", not clicks, clicks)
    finally:
        restore()

    # 7) 点击后卡片仍在（无成功证据）→ 必失败
    clicks = []
    restore = _install_claim_stubs(
        [claimable, claimable, claimable], [claimable, claimable], clicks, [False, False]
    )
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("点击后无成功证据：必须失败", not ok, (ok, msg))
        check("点击后无成功证据：说明含「未成功」与「卡片仍在」",
              "未成功" in msg and "卡片仍在" in msg, msg)
    finally:
        restore()

    # 8) 停止标志：立即失败、零点击
    clicks = []
    restore = _install_claim_stubs([main_only], [], clicks, [False, False])
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123, stop_check=lambda: True)
        check("停止标志：失败且零点击", not ok and not clicks, (ok, msg, clicks))
        check("停止标志：说明含「停止」", "停止" in msg, msg)
    finally:
        restore()

    # 9) 点击后复核发现按钮位漂移 → 按最新帧坐标补点一次
    clicks = []
    moved_btn = {"text": "立即签到", "center": (160, 931), "box": (130, 920, 190, 942)}
    moved = _shift_blocks([SAMPLE_TITLE, SAMPLE_SUBTITLE, moved_btn, *SAMPLE_MAIN])
    restore = _install_claim_stubs(
        [claimable, moved], [main_only], clicks, [False]
    )
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("按钮位漂移：补点一次后成功", ok, (ok, msg))
        check("按钮位漂移：先点 (112,931) 再按最新帧补点 (160,931)",
              clicks == [(112, 931), (160, 931)], clicks)
    finally:
        restore()

    # 10) 点击后画面没等到终态，但应用日志出现今日签到记录 → 成功
    clicks = []
    restore = _install_claim_stubs(
        [claimable, claimable], [claimable], clicks, [True]
    )
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("日志兜底：画面未确认但日志有今日记录 → 成功", ok, (ok, msg))
        check("日志兜底：说明含「应用日志确认」", "应用日志确认" in msg, msg)
    finally:
        restore()

    # 11) 窗口不在前台：跳过快路径 → ensure_visible 前台化后照常点击成功
    clicks = []
    ensure_calls = []
    restore = _install_claim_stubs(
        [claimable, main_only],
        [main_only],
        clicks,
        [False],
        foreground=False,
        ensure_calls=ensure_calls,
    )
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("非前台窗口：先 _ensure_visible 前台化，再点击成功", ok is True and ensure_calls == [1],
              (ok, msg, ensure_calls))
        check("非前台窗口：点击坐标仍为窗口内 (112, 931)", clicks == [(112, 931)], clicks)
    finally:
        restore()

    # 12) 前台窗口但卡片缺席：快路径未命中 → 仍走 ensure_visible 慢路径（安全口径不变）
    clicks = []
    ensure_calls = []
    restore = _install_claim_stubs(
        [main_only, main_only], [main_only], clicks, [False, False],
        ensure_calls=ensure_calls,
    )
    try:
        ok, msg = dclaim.claim_daily(_logger(), 123)
        check("前台但无卡片：必须失败且走过 ensure_visible 慢路径",
              not ok and ensure_calls == [1] and not clicks, (ok, msg, ensure_calls, clicks))
    finally:
        restore()


def test_log_file_scan():
    print("[5] 前端日志文件读取：当天命中 / 旧日期不算 / mtime 旧文件不算")
    now = time.time()
    mmdd = time.strftime("%m%d", time.localtime(now))
    hit_line = (
        f'[1:2:{mmdd}/120000.000:INFO:FRONTEND(0)] [neotix] [office-api-logger]  '
        '"[webview][unknown][flow-web][logifier-report]: {"version":1,"type":"event",'
        '"level":"info","eventName":"sidebar_card_popup_action_result","meta":'
        '{"buttonId":"checkin","campaignGroupCode":"pc_incentive_task_mvp_v3",'
        '"cardCode":"daily_signin","durationMs":416,"interactionType":"CheckIn",'
        '"outcome":"exit"}}", source:  (0)\n'
    )
    with tempfile.TemporaryDirectory() as tmp:
        log_dir = Path(tmp)
        (log_dir / "saman_frontend_2026.1217.0.log").write_text(hit_line, encoding="utf-8")
        check("当天日志命中 → True", dclaim.log_has_today_signin(now=now, log_dir=log_dir) is True)
        check("非当天日期 → False",
              dclaim.log_has_today_signin(now=now - 86400, log_dir=log_dir) is False)

    with tempfile.TemporaryDirectory() as tmp:
        log_dir = Path(tmp)
        p = log_dir / "saman_frontend_2026.1217.0.log"
        p.write_text(hit_line, encoding="utf-8")
        old = now - 3 * 86400
        os.utime(p, (old, old))
        check("mtime 早于今天的旧文件不算 → False",
              dclaim.log_has_today_signin(now=now, log_dir=log_dir) is False)

    with tempfile.TemporaryDirectory() as tmp:
        check("空目录 → False",
              dclaim.log_has_today_signin(now=now, log_dir=Path(tmp)) is False)
    check("不存在的目录 → False",
          dclaim.log_has_today_signin(now=now, log_dir=Path("Z:/__no_such_dir__")) is False)


def main():
    test_wiring()
    test_pure_functions()
    test_constants()
    test_claim_daily_behavior()
    test_log_file_scan()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
