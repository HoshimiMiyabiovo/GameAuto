# -*- coding: utf-8 -*-
"""ZZZ 后勤商店入口「同页误命中」几何门控 回归（2026-12-02 00:17 实跑取证 #594）。

背景：12-01 09:08（#575）模板 `绝区零-后勤商店入口.png` 在手机菜单里误命中右侧
(1629,770)，当天加的是 **页面级** 校验 `template_require_texts: ["后勤商店"]`——
只问「这页有没有这个词」。12-02 00:17 同一个模板又打在 (1629,770)，而 OCR 同一帧
就在正确卡片上读到「后勤商店」(1301,623) conf 1.00：页面是对的、控件是错的，
页面级校验照样放行 → 点进「我的好友」页 → 步骤 3 四次尝试全废、月度采购失败。

修法：新增 `template_require_near`（特征文字命中点距模板命中点的容差，按窗口高度
比例），超容差即丢弃模板命中、改走 OCR。本套件回放两种命中距离与旧语义兜底。

覆盖：
  [1] 12-02 实锤回放：相距 328px > 容差 172px → 丢弃模板、点 OCR 找到的卡片
  [2] 正确命中（相距 59px）不被误杀，仍走模板
  [3] 未配 near → 保持页面级旧语义（WorkBuddy 页标题离按钮很远，不能拦）
  [4] 取不到窗口尺寸 → 保守放行，绝不凭空拦掉点击
  [5] 特征不在场 → 与 near 无关，照旧丢弃
  [6] 配置接线：两份 flow_configs + runner 透传 + 词表/阈值口径
  [7] 入口模板重裁（离线像素矩阵，取证图缺失时跳过）：手机菜单 ≥0.90 命中卡片，
      好友页/商店页/大世界等全部 <0.80；旧模板在同一帧只有隔壁 0.808
  [8] 手机菜单场景规则（#596/#597）：·/` toggle 关闭 → 回大世界；两次不关落取证；
      词表对 4 张真帧做互斥矩阵（旅程已剔除，ESC 菜单活动名「返天空的旅程」会撞词）

跑法：.venv\\Scripts\\python.exe tests/suite_zzz_shop_entry_gate_20261202.py
"""

import io
import json
import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from game_auto.runtime import flow_diagnostics as fd  # noqa: E402
from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402
from game_auto.runtime import zzz_scene as zs  # noqa: E402

FAILURES = []

# 2026-12-02 00:17:07 同一帧的两个读数（auto_runner.log 逐行转录）
MIS_HIT = (1629, 770)          # 模板命中（隔壁卡片，点进去是「我的好友」）
LABEL = (1301, 623)            # OCR「后勤商店」conf 1.00（正确卡片上的文字）
GOOD_HIT = (1360, 597)         # 11 月历史成功坐标（模板正确命中时的中心）
NEAR_FRAC = 0.16               # 配置里的容差比例
WIN = (0, 0, 1920, 1080)       # 窗口 rect (l, t, w, h)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} — {detail}", flush=True)
        FAILURES.append(name)


def _probe(template_center, feature_center, near_frac, rect=WIN, enable_ocr=True,
           feature_text="后勤商店"):
    """跑一次 `_locate_with_ocr_fallback`，返回 (坐标, 方式, 告警文本)。"""
    logger = logging.getLogger("zzz_gate_test")
    records = []

    class _Cap(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.WARNING:
                records.append(record.getMessage())

    handler = _Cap()
    logger.addHandler(handler)
    gate = None if feature_center is None else (feature_text, feature_center)
    try:
        with mock.patch.object(ffr, "_locate_template_in_window",
                               return_value=template_center), \
             mock.patch.object(ffr, "_ocr_locate_labeled_in_window", return_value=gate), \
             mock.patch.object(ffr, "_window_rect", return_value=rect):
            center, method = ffr._locate_with_ocr_fallback(
                logger=logger, hwnd=1, template_path="x.png",
                target_text=feature_text if enable_ocr else [],
                scales=[1.0], confidences=[0.88], enable_ocr=enable_ocr,
                require_template_texts=[feature_text],
                require_template_near_frac=near_frac,
            )
    finally:
        logger.removeHandler(handler)
    return center, method, " | ".join(records)


def test_mis_hit_rejected():
    print("[1] 12-02 实锤回放：同页隔壁卡片命中被丢弃，改点 OCR 的卡片文字")
    offset = max(abs(MIS_HIT[0] - LABEL[0]), abs(MIS_HIT[1] - LABEL[1]))
    limit = int(NEAR_FRAC * WIN[3])
    check("实锤间距 328px 确实超容差", offset == 328 and offset > limit, (offset, limit))
    center, method, log = _probe(MIS_HIT, LABEL, NEAR_FRAC)
    check("丢弃模板命中、返回 OCR 坐标", center == LABEL and method == "ocr", (center, method))
    check("告警写明超出容差 172px", "超出容差 172px" in log, log)
    check("告警写明页面对、控件错", "页面对、控件错" in log, log)
    check("告警写明改走 OCR", "改走 OCR 判定" in log, log)


def test_good_hit_kept():
    print("[2] 正确命中不被误杀")
    offset = max(abs(GOOD_HIT[0] - LABEL[0]), abs(GOOD_HIT[1] - LABEL[1]))
    check("历史成功坐标与标签相距 59px 在容差内", offset == 59 and offset < int(NEAR_FRAC * WIN[3]),
          offset)
    center, method, log = _probe(GOOD_HIT, LABEL, NEAR_FRAC)
    check("模板命中生效", center == GOOD_HIT and method == "template", (center, method))
    check("不误告警", "超出容差" not in log, log)


def test_legacy_page_level():
    print("[3] 未配 near → 保持页面级旧语义")
    center, method, log = _probe(MIS_HIT, ("Buddy加油站", LABEL), None)
    check("远距特征仍算在场、模板命中保留", center == MIS_HIT and method == "template",
          (center, method))
    check("不产生容差告警", "超出容差" not in log, log)


def test_no_window_rect():
    print("[4] 取不到窗口尺寸 → 保守放行")
    center, method, _ = _probe(MIS_HIT, LABEL, NEAR_FRAC, rect=None)
    check("rect 为 None 时不拦模板", center == MIS_HIT and method == "template", (center, method))


def test_feature_absent():
    print("[5] 特征不在场 → 与 near 无关，照旧丢弃")
    center, method, log = _probe(MIS_HIT, None, NEAR_FRAC, enable_ocr=False)
    check("特征缺失时丢弃模板命中", center is None and method is None, (center, method))
    check("告警写明未通过页面特征校验", "未通过页面特征校验" in log, log)


def test_config_wiring():
    print("[6] 配置接线与透传")
    runner_src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" /
                  "foreground_flow_runner.py").read_text(encoding="utf-8")
    check("runner 有几何门控函数", "def _template_hit_corroborated(" in runner_src)
    check("run_flow 读取 template_require_near",
          'step.get("template_require_near")' in runner_src)
    check("门控容差已透传给定位函数",
          "require_template_near_frac=step_template_require_near" in runner_src)
    for name in ("flow_configs.json", "flow_configs.example.json"):
        cfg = json.loads((PROJECT_ROOT / name).read_text(encoding="utf-8"))
        steps = cfg["ZZZ_LOGISTICS_MONTHLY"]["steps"]
        step = next((s for s in steps if s.get("name") == "点击后勤商店"), {})
        near = step.get("template_require_near")
        check(f"{name} 点击后勤商店配了 near", isinstance(near, float) and 0.0 < near < 1.0, near)
        check(f"{name} near 与页面特征同时配置",
              bool(step.get("template_require_texts")), step.get("template_require_texts"))
        check(f"{name} 点击后仍用页签模板确认",
              step.get("confirm_type") == "template_match", step.get("confirm_type"))


def test_template_recrop_matrix():
    print("[7] 入口模板重裁：只锁「后勤商店」单卡，别的页面一律 <0.80")
    tpl_path = PROJECT_ROOT / "assets" / "templates" / "绝区零-后勤商店入口.png"
    frames = {
        "手机菜单": PROJECT_ROOT / "data/artifacts/flow_failures" /
                  "20261202_003222_ZZZ_BANGBOO_MONTHLY_场景校正.jpg",
        "好友页": PROJECT_ROOT / "data/artifacts/flow_failures" /
                 "20261202_003217_ZZZ_LOGISTICS_MONTHLY_点击.jpg",
        "后勤商店页": PROJECT_ROOT / "data/artifacts/monthly_shop" /
                   "20261110_212216_后勤商店_采购前.jpg",
        "信号残响页": PROJECT_ROOT / "data/artifacts/ref_zzz_signal_resonance_20261101.png",
        "邦布币页": PROJECT_ROOT / "data/artifacts/ref_zzz_bangboo_coin_20261115.png",
    }
    missing = [str(p.relative_to(PROJECT_ROOT)) for p in (tpl_path, *frames.values())
               if not p.is_file()]
    if missing:
        print(f"  SKIP 取证图/模板缺失（data/ 不入库），未核对 {len(missing)} 个文件")
        return
    import cv2
    import numpy as np
    from PIL import Image

    def _gray(path, size=(1920, 1080)):
        im = Image.open(path).convert("RGB")
        if size is not None and im.size != size:
            im = im.resize(size)
        return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2GRAY)

    tpl = _gray(tpl_path, size=None)
    check("新模板已收窄到单卡 120x100", tpl.shape == (100, 120), tpl.shape)
    scores = {}
    for name, path in frames.items():
        frame = _gray(path)
        best = (0.0, None)
        for s in (1.0, 1.25, 1.5, 0.8, 0.67):
            t = cv2.resize(tpl, None, fx=s, fy=s,
                           interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
            if t.shape[0] > frame.shape[0] or t.shape[1] > frame.shape[1]:
                continue
            _mn, mx, _mnl, mxl = cv2.minMaxLoc(
                cv2.matchTemplate(frame, t, cv2.TM_CCOEFF_NORMED))
            h, w = t.shape[:2]
            if mx > best[0]:
                best = (float(mx), (int(mxl[0] + w // 2), int(mxl[1] + h // 2)))
        scores[name] = best
    hit, at = scores["手机菜单"]
    check("手机菜单命中卡片 ≥0.90", hit >= 0.90, scores["手机菜单"])
    check("命中点就在后勤商店卡上 (1301,597)",
          at is not None and abs(at[0] - 1301) <= 25 and abs(at[1] - 597) <= 25, at)
    check("命中点距 OCR 标签 (1301,623) 在几何容差内",
          at is not None and max(abs(at[0] - LABEL[0]), abs(at[1] - LABEL[1]))
          <= int(NEAR_FRAC * WIN[3]), at)
    for name in ("好友页", "后勤商店页", "信号残响页", "邦布币页"):
        check(f"{name} 不再被误命中（<{0.80:.2f}）", scores[name][0] < 0.80, scores[name])


# 2026-12-02 00:32:22 / 00:32:23 / ESC 功能菜单(10-25) 真帧 onnxocr v6 逐行转录
PHONE_TEXTS = [
    "ANGPL", "ANGels", "OF DELUSION", "FREQUENT", "NEW!", "商城", "音像店", "改装店",
    "旅程", "NEW!", "10", "后勤商店", "攻略", "仓库", "合作者", "COMMUNITY", "NEW!",
    "站点", "情报板", "好友", "个人主页", "GENERAL", "导览套件",
]
FRIEND_TEXTS = [
    "我的好友", "添加好友", "寻找好友", "好友数量5/60", "黑名单", "飘飘·在线",
    "神探·前7%", "自己这里什么都没有…", "yun云帆船离线『最后登录：今日内」", "弈天棋尊",
]
ESC_MENU_TEXTS = [
    "飘飘", "124/240", "MAX/MAX", "EVENTS", "怪奇诡屋惊魂记", "CMD", "返天空的旅程",
    "NEW!", "零号空洞：矩阵行动", "HOUR",
]
SHOP_TEXTS = [
    "街区", "调律校音器", "原装母带", "邦布券", "日常业绩", "储值电卡", "哨站后勤",
    "协会物资", "潜能影集",
]


class PhoneMachine:
    """状态机：phone →（·/` 键）→ world；key_works=False 时按键无效。"""

    def __init__(self, key_works=True):
        self.state = "phone"
        self.key_works = key_works
        self.keys = []
        self.clicks = []

    def rows(self, logger, hwnd=None, **kwargs):
        texts = {"phone": PHONE_TEXTS, "world": ["星期四"]}[self.state]
        return [{"text": t, "confidence": 1.0, "center": (0, 0), "box": [0, 0, 0, 0]}
                for t in texts]

    def template(self, hwnd, template_path, scales, confidences, use_color=False):
        return None

    def click(self, x, y):
        self.clicks.append((int(x), int(y)))

    def press(self, key, **kwargs):
        self.keys.append(key)
        if self.state == "phone" and self.key_works:
            self.state = "world"


def _phone_harness(machine):
    failures = []
    patches = [
        mock.patch.object(zs, "ocr_window_content", side_effect=machine.rows),
        mock.patch.object(zs, "_process_age_sec", return_value=99999.0),
        mock.patch.object(ffr, "_locate_template_in_window", side_effect=machine.template),
        mock.patch.object(ffr, "_pyautogui_click_guarded", side_effect=machine.click),
        mock.patch.object(ffr, "press_key_scancode", side_effect=machine.press),
        mock.patch.object(fd, "record_failure",
                          side_effect=lambda logger, fk, step, err, **k: failures.append(err)),
        mock.patch.object(zs.time, "sleep", lambda *_: None),
    ]
    for p in patches:
        p.start()
    try:
        ok, msg = zs.ensure_main_world(logging.getLogger("zzz_phone_test"), hwnd=1,
                                       stop_check=lambda: False, scales=[1.0],
                                       confidences=[0.88],
                                       flow_key="ZZZ_BANGBOO_MONTHLY", context="回放")
    finally:
        mock.patch.stopall()
    return ok, msg, failures


def test_phone_scene():
    print("[8] 手机菜单场景规则（#596/#597）")
    m = PhoneMachine(key_works=True)
    ok, msg, failures = _phone_harness(m)
    check("手机菜单 → 大世界", ok is True and msg == "大世界", f"ok={ok} msg={msg}")
    check("按的是 ·/`（oem3），不是 ESC", m.keys == ["oem3"], m.keys)
    check("不点任何坐标", m.clicks == [], m.clicks)
    check("零失败取证", not failures, failures)

    m2 = PhoneMachine(key_works=False)
    ok2, msg2, failures2 = _phone_harness(m2)
    check("两次按键未关闭判失败", ok2 is False, f"ok={ok2} msg={msg2}")
    check("最多按两次", m2.keys == ["oem3", "oem3"], m2.keys)
    check("落取证一次且写明手机菜单",
          len(failures2) == 1 and "手机菜单" in failures2[0], failures2)

    hits = zs._count_markers(PHONE_TEXTS, zs.PHONE_MARKERS)
    check("手机菜单帧命中 ≥2", hits >= 2, hits)
    for name, texts in (("好友页", FRIEND_TEXTS), ("ESC功能菜单", ESC_MENU_TEXTS),
                        ("后勤商店页", SHOP_TEXTS)):
        n = zs._count_markers(texts, zs.PHONE_MARKERS)
        check(f"{name} 不触发手机规则（{n}<2）", n < 2, n)
    check("「旅程」不在词表（ESC 菜单活动名「返天空的旅程」会子串撞词）",
          "旅程" not in zs.PHONE_MARKERS, zs.PHONE_MARKERS)
    scene_src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" /
                 "zzz_scene.py").read_text(encoding="utf-8")
    check("手机规则排在好友页规则之后（更具体的页先认领）",
          scene_src.rindex("_count_markers(texts, FRIEND_MARKERS) >= 2")
          < scene_src.rindex("_count_markers(texts, PHONE_MARKERS) >= 2"))


def main():
    test_mis_hit_rejected()
    test_good_hit_kept()
    test_legacy_page_level()
    test_no_window_rect()
    test_feature_absent()
    test_config_wiring()
    test_template_recrop_matrix()
    test_phone_scene()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
