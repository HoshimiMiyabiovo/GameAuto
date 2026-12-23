# -*- coding: utf-8 -*-
"""TRAE「年度报告」居中模态卡挡住签到 + 头像点击「无验证默认成功」（2026-12-23 #1011）。

事故（2026-12-23 20:43:53，失败记录 #1011）：

1. Trae 启动后弹居中的「TRAE 年度报告 / 2026 用户报告」模态卡（当帧卡片
   x≈743-1175 / y≈335-776，右上角 ✕ 中心 (1156,283)），模态抢焦点 →
   步骤2 点左下角头像 (77,1001) 时用户面板根本没展开。
2. 步骤2 当时是 `confirm_type: none`，点完「无验证-默认成功」，流程照常往下走。
3. 步骤3「点击每日签到入口」的 `trae-每日签到.png` 与 OCR 三连空 → 3 次重试耗尽；
   失败帧 OCR 只读到卡片文案（进入 TRAE LAND / 2026 用户报告…），一个「签到」字都没有。
4. 流程级 `overlay_guard.texts` 只列双12/会员促销五条，年度报告不在判据里，
   兜底从未触发；就算命中，关闭 × 模板的 region 锁在左下角 y≥0.78，
   也够不到居中卡 y≈0.27 的 ✕。

本套件锁定（**不读仓库里的 flow_configs**——按 2026-12-10 定案，配置内容由用户随时改，
行为断言一律在套件内构造字典）：

- `overlay_guard` 支持「多组」：逐组识别、各用自己那组动作、共用一份 max_dismiss 预算；
- 年度报告那组的判据选点：当帧 OCR 原文能命中、左下角同主题提示卡与促销文案不误报、
  band 只框住卡片文字区；
- 步骤2 的 `template_match` 确认能拦住「点了但面板没开」，同时保留旧 `none` 的对照；
- schema 把 overlay_guard 的静默失效形态（空判据 / 动作类型拼错 / 模板不存在 /
  比例越界 / 空列表）判 red；
- 关闭模板资产本身可用（24×24、✕ 笔画居中）。
"""

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
from game_auto.runtime.flow_config_schema import validate_flow_config  # noqa: E402
from game_auto.runtime.flow_vision import band_contains  # noqa: E402

FAILURES = []

# 失败帧（data/artifacts/flow_failures/20261223_204353_TRAE_点击每日签到入口_ocr.jpg）
# 里卡片区域的 OCR 原文（置信度原样摘录，含 onnx 拆分出来的空格/竖线）。
CARD_TEXTS = [
    "TRAE 年度报告",
    "2026用户报告|重温你与 TRAE的这一年",
    "解锁你的 2026 专属年度角色",
    "回顾你与 TRAE 的那些特别时刻",
    "参与年度报告活动，赢取积分、咖啡等礼品",
    "进入 TRAE LAND",
]

# 同一帧左下角的同主题提示卡（标题几乎一样，但没有任何一个「卡片独有」的按钮/条目）。
TOAST_TEXTS = [
    "2026 用户报告 | 重温你与 TRAE 的这一年",
    "你的 2026 年度报告已生成，来 TRAE LAND 解",
    "锁你的年度角色",
    "立即查看",
]

# 第一组（左下角促销浮窗）的特征词，用来验证两组判据互不误伤。
PROMO_TEXTS = ["双12限时优惠", "查看优惠", "会员首月立减", "立即升级"]

REPORT_TEXTS = [
    "进入 TRAE LAND",
    "回顾你与 TRAE 的那些特别时刻",
    "参与年度报告活动",
    "TRAE 年度报告",
]

# 卡片文字块在 1920x1039 帧上的比例框（x0,y0,x1,y1）= x 710-1210 / y 488-800。
REPORT_BAND = [0.37, 0.47, 0.63, 0.77]

CLOSE_TEMPLATE = "assets/templates/trae-年度报告关闭x.png"

PROMO_GUARD = {
    "texts": PROMO_TEXTS,
    "require": 1,
    "actions": [{"type": "key", "key": "escape"}],
    "settle_sec": 0.0,
    "max_dismiss": 3,
}

REPORT_GUARD = {
    "texts": REPORT_TEXTS,
    "require": 1,
    "band": REPORT_BAND,
    "detect_template": CLOSE_TEMPLATE,
    "detect_region": [0.55, 0.20, 0.70, 0.38],
    "detect_scales": [1.0],
    "detect_confidences": [0.9],
    "actions": [
        {"type": "template", "template": CLOSE_TEMPLATE,
         "region": [0.55, 0.20, 0.70, 0.38], "scales": [1.0], "confidences": [0.9]},
        {"type": "key", "key": "escape"},
        {"type": "click_frac", "x": 0.602, "y": 0.272},
    ],
    "settle_sec": 0.0,
    "max_dismiss": 3,
}


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _snapshot():
    return (
        ffr._overlay_signature_hits,
        ffr._run_overlay_action,
        ffr._sleep_interruptible,
        ffr._wait_any_template,
        ffr._locate_template_in_window,
    )


def _restore(saved):
    (
        ffr._overlay_signature_hits,
        ffr._run_overlay_action,
        ffr._sleep_interruptible,
        ffr._wait_any_template,
        ffr._locate_template_in_window,
    ) = saved


def test_multi_group_guard():
    print("[1] overlay_guard 多组：逐组识别 / 各用各的动作 / 共用预算")
    logger = logging.getLogger("test_trae_guard")
    saved = _snapshot()
    try:
        ffr._sleep_interruptible = lambda seconds, stop_check=None: True
        promo, report = dict(PROMO_GUARD), dict(REPORT_GUARD)
        promo["actions"] = [{"type": "key", "key": "escape"}]
        report["actions"] = [{"type": "template", "template": "close.png"}]

        # 1.1 第一组不命中、第二组命中 → 只跑第二组的动作，命中即停
        closed = {"flag": False}

        def hits_second(logger_, hwnd, texts, band=None):
            if texts == REPORT_TEXTS:
                return [] if closed["flag"] else ["进入 TRAE LAND"]
            return []

        calls = []

        def act(logger_, flow_key, hwnd, action, scales, confidences):
            calls.append(action.get("type"))
            closed["flag"] = True
            return True

        ffr._overlay_signature_hits = hits_second
        ffr._run_overlay_action = act
        state = {"count": 0}
        ok = ffr._dismiss_flow_overlay(
            logger, "TRAE", 1, [promo, report], [1.0], [0.9], state=state
        )
        check("第一组不命中时第二组仍被尝试并关闭成功", ok is True, ok)
        check("只执行了第二组自己的动作", calls == ["template"], calls)
        check("命中一次预算 +1", state["count"] == 1, state)

        # 1.2 两组都不命中 → 两组都扫描过、返回 False、不消耗预算
        scans = []

        def hits_none(logger_, hwnd, texts, band=None):
            scans.append(tuple(texts))
            return []

        ffr._overlay_signature_hits = hits_none
        ffr._run_overlay_action = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("不该执行动作")
        )
        state = {"count": 0}
        ok = ffr._dismiss_flow_overlay(
            logger, "TRAE", 1, [promo, report], [1.0], [0.9], state=state
        )
        check("两组都扫过", len(scans) == 2, scans)
        check("未命中返回 False", ok is False, ok)
        check("未命中不消耗预算", state["count"] == 0, state)

        # 1.3 两组都命中且都关不掉 → 预算共用（各计一次，累计 2）
        ffr._overlay_signature_hits = lambda logger_, hwnd, texts, band=None: ["x"]

        def act_ineffective(logger_, flow_key, hwnd, action, scales, confidences):
            return False

        ffr._run_overlay_action = act_ineffective
        state = {"count": 0}
        ok = ffr._dismiss_flow_overlay(
            logger, "TRAE", 1, [promo, report], [1.0], [0.9], state=state
        )
        check("两组都关不掉时返回 False", ok is False, ok)
        check("预算由两组共用（2 次）", state["count"] == 2, state)

        # 1.4 列表里混入非 dict → 不抛异常
        ffr._overlay_signature_hits = lambda logger_, hwnd, texts, band=None: []
        ffr._run_overlay_action = lambda *a, **k: False
        ok = ffr._dismiss_flow_overlay(
            logger, "TRAE", 1, [None, promo], [1.0], [0.9], state={"count": 0}
        )
        check("列表里混入 None 不炸", ok is False, ok)

        # 1.5 停止请求：第一组之后不再试第二组
        seen = []

        def hits_mark(logger_, hwnd, texts, band=None):
            seen.append(tuple(texts))
            return []

        ffr._overlay_signature_hits = hits_mark
        ok = ffr._dismiss_flow_overlay(
            logger,
            "TRAE",
            1,
            [promo, report],
            [1.0],
            [0.9],
            stop_check=lambda: True,
            state={"count": 0},
        )
        check("停止后不再试下一组", len(seen) == 1 and ok is False, (seen, ok))
    finally:
        _restore(saved)


def test_report_signatures():
    print("[2] 年度报告判据：当帧命中、提示卡/促销不误报、band 只框卡片文字区")
    card_hits = ffr._match_overlay_signatures(CARD_TEXTS, REPORT_TEXTS)
    check("卡片原文命中 ≥2 条特征", len(card_hits) >= 2, card_hits)
    check("命中项含「进入 TRAE LAND」", "进入 TRAE LAND" in card_hits, card_hits)
    check("卡片原文不命中促销组特征",
          ffr._match_overlay_signatures(CARD_TEXTS, PROMO_TEXTS) == [],
          ffr._match_overlay_signatures(CARD_TEXTS, PROMO_TEXTS))

    toast_hits = ffr._match_overlay_signatures(TOAST_TEXTS, REPORT_TEXTS)
    check("左下角同主题提示卡不误报", toast_hits == [], toast_hits)
    check("提示卡不误报促销组",
          ffr._match_overlay_signatures(TOAST_TEXTS, PROMO_TEXTS) == [],
          ffr._match_overlay_signatures(TOAST_TEXTS, PROMO_TEXTS))

    check("促销文案不命中报告组",
          ffr._match_overlay_signatures(PROMO_TEXTS, REPORT_TEXTS) == [],
          ffr._match_overlay_signatures(PROMO_TEXTS, REPORT_TEXTS))

    rect = (0, 0, 1920, 1039)
    check("卡片标题中心 (900,560) 落在 band 内",
          band_contains(rect, REPORT_BAND, (900, 560)) is True)
    check("左下角提示卡中心 (140,860) 落在 band 外",
          band_contains(rect, REPORT_BAND, (140, 860)) is False)
    check("顶栏 (960,60) 落在 band 外",
          band_contains(rect, REPORT_BAND, (960, 60)) is False)


def test_step2_confirm():
    print("[3] 步骤2「点头像」确认策略：面板没展开就判失败")
    logger = logging.getLogger("test_trae_step2")
    saved = _snapshot()
    try:
        step = {
            "name": "点击左下角头像展开用户区",
            "action": "click_template",
            "template": "assets/templates/trae-用户头像.png",
            "target_text": "用户",
            "confirm_type": "template_match",
            "confirm_templates": ["assets/templates/trae-每日签到.png"],
            "confirm_timeout_sec": 8,
        }
        ffr._wait_any_template = lambda *a, **k: None
        ok, reason = ffr.execute_confirm_strategy(
            logger=logger, hwnd=1, step=step, scales=[1.0], confidences=[0.9],
            enable_ocr=True,
        )
        check("面板没展开 → 确认失败", ok is False, (ok, reason))

        waited = {}
        ffr._wait_any_template = lambda hwnd, templates, timeout, scales, confidences, **k: (
            waited.update({"templates": list(templates), "timeout": timeout}) or (30, 480)
        )
        ok, reason = ffr.execute_confirm_strategy(
            logger=logger, hwnd=1, step=step, scales=[1.0], confidences=[0.9],
            enable_ocr=True,
        )
        check("看到面板里的「每日签到」→ 确认成功", ok is True, (ok, reason))
        check("等的是「每日签到」模板", waited.get("templates") == step["confirm_templates"], waited)
        check("按 confirm_timeout_sec 等（8s）", waited.get("timeout") == 8, waited)

        # 对照组：事故当天的配置（confirm_type=none）点完就算成功
        legacy = {k: v for k, v in step.items() if k not in ("confirm_templates", "confirm_timeout_sec")}
        legacy["confirm_type"] = "none"
        ok, reason = ffr.execute_confirm_strategy(
            logger=logger, hwnd=1, step=legacy, scales=[1.0], confidences=[0.9],
            enable_ocr=True,
        )
        check("旧的 none 配置是无验证默认成功（本事故入口）",
              ok is True and "无验证" in str(reason), (ok, reason))
    finally:
        _restore(saved)


def _flow_cfg(guard, step_guard=None):
    steps = [{
        "name": "点击左下角头像展开用户区",
        "action": "click_template",
        "template": "assets/templates/trae-用户头像.png",
        "target_text": "用户",
        "confirm_type": "none",
    }]
    if step_guard is not None:
        steps.append({
            "name": "点击每日签到入口",
            "action": "click_template",
            "template": "assets/templates/trae-每日签到.png",
            "target_text": "每日签到",
            "overlay_guard": step_guard,
        })
    else:
        steps.append({
            "name": "点击每日签到入口",
            "action": "click_template",
            "template": "assets/templates/trae-每日签到.png",
            "target_text": "每日签到",
        })
    # 薅羊毛流程的收尾步必须是终验动作（flow_config_schema 的强制判定），
    # 否则本套件会先被那条规则判红、测不到 overlay_guard。
    steps.append({
        "name": "日志确认签到",
        "action": "wool_verify_log",
        "source": "TRAE",
        "timeout_sec": 30,
    })
    return {
        "window_process_names": ["Trae CN.exe"],
        "overlay_guard": guard,
        "steps": steps,
    }


def _errors(cfg, flow_key="TRAE", path_exists=None):
    issues = validate_flow_config(
        cfg, flow_key, path_exists=path_exists or (lambda p: True), check_templates=True
    )
    return [i for i in issues if i.level == "error"]


def test_schema_guard_validation():
    print("[4] schema：overlay_guard 的静默失效形态判 red")
    check("两组配置零 error", _errors(_flow_cfg([PROMO_GUARD, REPORT_GUARD])) == [])

    blank = {"texts": [], "actions": [{"type": "key", "key": "escape"}]}
    msgs = [i.message for i in _errors(_flow_cfg(blank))]
    check("没有判据 → 报「识别不到」", any("识别不到" in m for m in msgs), msgs)

    bad_type = {"texts": ["x"], "actions": [{"type": "escape"}]}
    msgs = [i.message for i in _errors(_flow_cfg(bad_type))]
    check("动作类型拼错 → 报「不认识」并给可用类型",
          any("不认识" in m and "click_frac" in m for m in msgs), msgs)

    missing_tpl = {"texts": ["x"], "detect_template": "assets/templates/没有这张.png",
                   "actions": [{"type": "key", "key": "escape"}]}
    msgs = [i.message for i in _errors(
        _flow_cfg(missing_tpl), path_exists=lambda p: "没有这张" not in p
    )]
    check("detect_template 不存在 → 报模板缺失",
          any("detect_template" in m and "不存在" in m for m in msgs), msgs)

    msgs = [i.message for i in _errors(_flow_cfg([]))]
    check("空列表 → 报「等于没配」", any("空列表" in m for m in msgs), msgs)

    out_of_range = {"texts": ["x"], "actions": [{"type": "click_frac", "x": 1.4, "y": 0.3}]}
    msgs = [i.message for i in _errors(_flow_cfg(out_of_range))]
    check("click_frac 越界 → 报 0~1", any("0~1" in m for m in msgs), msgs)

    bad_band = {"texts": ["x"], "band": [0.1, 0.2, 0.3],
                "actions": [{"type": "key", "key": "escape"}]}
    msgs = [i.message for i in _errors(_flow_cfg(bad_band))]
    check("band 不是 4 个比例 → 报错", any("band" in m for m in msgs), msgs)

    step_level = [i for i in _errors(_flow_cfg(PROMO_GUARD, step_guard={}))]
    check("步骤级空列表也被校验，并指到该步骤",
          bool(step_level) and step_level[0].step_no == 2
          and step_level[0].step_name == "点击每日签到入口",
          [(i.step_no, i.step_name, i.message[:40]) for i in step_level])

    real = validate_flow_config(
        _flow_cfg([PROMO_GUARD, REPORT_GUARD]), "TRAE", check_templates=True
    )
    check("仓库内关闭模板路径可解析（默认文件系统）",
          [i for i in real if i.level == "error"] == [],
          [i.message for i in real if i.level == "error"])


def test_close_template_asset():
    print("[5] 关闭模板资产：24x24、✕ 笔画居中")
    path = PROJECT_ROOT / CLOSE_TEMPLATE
    check("模板文件存在", path.exists(), path)
    if not path.exists():
        return
    from PIL import Image

    import numpy as np

    img = Image.open(path).convert("L")
    check("尺寸 24x24", img.size == (24, 24), img.size)
    arr = np.asarray(img, dtype=float)
    ys, xs = np.nonzero(arr < 160)
    check("有可见 ✕ 笔画", len(xs) >= 20, len(xs))
    if len(xs):
        cx, cy = float(xs.mean()), float(ys.mean())
        check("笔画重心居中（裁切对齐，点击点即中心）",
              abs(cx - 11.5) <= 3.0 and abs(cy - 11.5) <= 3.0, (round(cx, 1), round(cy, 1)))


def main():
    test_multi_group_guard()
    test_report_signatures()
    test_step2_confirm()
    test_schema_guard_validation()
    test_close_template_asset()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
