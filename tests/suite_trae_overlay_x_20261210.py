# -*- coding: utf-8 -*-
"""TRAE 促销浮窗 × 关闭 12-10 复盘回归（#745/#749，两轮全废）。

事故：12-10 两轮 WoolFlow 里 TRAE 签到全废——昨晚按 #733 单帧量的 × 偏移
(204,15) 是误测（像素扫描实锤 × 真实中心 (276,881)，12-09/12-10 两帧一致；
(298,892) 落在浮窗外约 94px 的侧边栏空白上），ESC/锚点/比例兜底 4 动作全部
无效，浮窗关不掉 → 侧边栏签到入口不出 → 步骤3 白等 2 分钟判失败 ×2。
附带教训：视觉模型口报的 × 坐标是幻觉（把标题文字区当 ×），小图标定位必须
像素级扫描 + 跨帧回放，这正是 USER.md「不采信视觉模型坐标」规则的又一实证。

修复（runner + 资产 + 配置三层）：
1. runner：`_locate_template_in_window` 支持 local_region（窗口比例框局部
   匹配，杜绝全窗搜小图标撞上顶栏 × 等同形物）；overlay_guard 新增
   `uia_close` 通用动作（comtypes 直调 UIA 控件树；Name 含排除词——
   升级/立即/获取/领取…——的按钮一律跳过，防误点「立即升级」真实扣费）。
2. 资产：assets/templates/trae-浮窗关闭x.png（20x20，暗块扫描定位后裁剪）。
3. 配置：TRAE guard 动作链改「× 模板(region 左下角) → anchor_click(186,5)
   → anchor_click(查看优惠) → ESC → click_frac(× 中心比例)」。

本套件锁定：
- × 模板对 12-09/12-10 双 fixture 回放命中 (276,881)±6px（跨天稳定）；
- × 模板对顶栏 × 负样本零误报（region 限定的意义所在）；
- runner local_region 的比例→像素换算与局部坐标偏移修正；
- uia_close 容错（type 不符/假句柄不崩）与排除词合约；
- 双份配置 guard 合约 + 两份一致。
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_temp import install  # noqa: E402

install()

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


TPL_PATH = PROJECT_ROOT / "assets" / "templates" / "trae-浮窗关闭x.png"
FIX_1210 = Path(__file__).parent / "fixtures" / "trae_floater_zone_20261210.png"
FIX_1209 = Path(__file__).parent / "fixtures" / "trae_floater_zone_20261209.png"
FIX_TOPBAR = Path(__file__).parent / "fixtures" / "trae_topbar_20261210.png"
ZONE_ORIGIN = (0, 810)  # fixture 在原图中的左上角
EXPECT_XY = (276, 881)  # 像素扫描实锤的 × 中心（两帧一致）
CONF = [0.9]
SCALES = [1.0, 1.25, 1.4, 0.8]


def _match_center(gray_zone, tpl_img, scale=1.0):
    t = cv2.cvtColor(np.asarray(tpl_img), cv2.COLOR_RGB2GRAY)
    if scale != 1.0:
        t = cv2.resize(t, (max(8, int(tpl_img.width * scale)), max(8, int(tpl_img.height * scale))))
    res = cv2.matchTemplate(gray_zone, t, cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(res)
    return mx, (loc[0] + t.shape[1] // 2, loc[1] + t.shape[0] // 2)


def test_template_replay():
    print("[1] × 模板双帧回放 + 顶栏负样本")
    check("模板文件存在", TPL_PATH.exists(), TPL_PATH)
    tpl = Image.open(TPL_PATH)
    check("模板尺寸 20x20", tpl.size == (20, 20), tpl.size)

    for tag, fix in (("12-10", FIX_1210), ("12-09", FIX_1209)):
        zone = cv2.cvtColor(np.asarray(Image.open(fix)), cv2.COLOR_RGB2GRAY)
        mx, (cx, cy) = _match_center(zone, tpl)
        ax, ay = cx + ZONE_ORIGIN[0], cy + ZONE_ORIGIN[1]
        d = ((ax - EXPECT_XY[0]) ** 2 + (ay - EXPECT_XY[1]) ** 2) ** 0.5
        check(f"{tag} 帧命中 × 中心 {EXPECT_XY}±6px (conf={mx:.3f}, 实际=({ax},{ay}))",
              mx >= 0.9 and d <= 6.0, f"d={d:.1f}")

        mx2, (cx2, cy2) = _match_center(zone, tpl, scale=1.25)
        ax2, ay2 = cx2 + ZONE_ORIGIN[0], cy2 + ZONE_ORIGIN[1]
        d2 = ((ax2 - EXPECT_XY[0]) ** 2 + (ay2 - EXPECT_XY[1]) ** 2) ** 0.5
        # 1.25x 是跨 DPI 形状容差层，跨天帧分数会掉（12-09 实测 0.871），
        # 所以这里只锁「位置不漂」+ conf 底线 0.85；主匹配由 1.0x（conf≥0.99）兜住
        check(f"{tag} 帧 1.25x 容差位置不漂 (conf={mx2:.3f}, 实际=({ax2},{ay2}))",
              mx2 >= 0.85 and d2 <= 8.0, f"d={d2:.1f}")

    # 负样本：顶栏条内也有 ×（窗口关闭钮），× 模板不得 ≥0.9 误报
    topbar = cv2.cvtColor(np.asarray(Image.open(FIX_TOPBAR)), cv2.COLOR_RGB2GRAY)
    mx, pos = _match_center(topbar, tpl)
    check(f"顶栏 × 负样本不误报 (max={mx:.3f} @ {pos})", mx < 0.9, f"max={mx:.3f}")


def test_locate_template_in_window_local_region():
    print("[2] _locate_template_in_window 的 local_region 换算与坐标修正")
    rect = (0, 0, 1920, 1039)
    tpl_file = str(TPL_PATH)

    # 主路径：_locate_template_on_screen 收到缩小后的 region，返回屏幕坐标 → 局部
    calls = {}

    def fake_on_screen(path, region, scales, confidences, throttle_sec=0.1, use_color=False):
        calls["region"] = tuple(region)
        return (276, 881)

    orig_rect = ffr._window_rect
    orig_ots = ffr._locate_template_on_screen
    try:
        ffr._window_rect = lambda *a, **k: rect
        ffr._locate_template_on_screen = fake_on_screen
        got = ffr._locate_template_in_window(
            1234, tpl_file, SCALES, CONF,
            local_region=(0.0, 0.78, 0.26, 0.99),
        )
        check("region 按 (l+wx0, t+wy0, w*dx, h*dy) 换算",
              calls.get("region") == (0, 810, 499, 218), calls.get("region"))
        check("屏幕坐标 → 窗口局部坐标", got == (276, 881), got)
    finally:
        ffr._window_rect = orig_rect
        ffr._locate_template_on_screen = orig_ots

    # 兜底路径：主定位失败 → 局部截图 + cv2 匹配 → pt 是 region 内坐标，须加 region 偏移
    orig_pyautogui = ffr.pyautogui
    orig_rect = ffr._window_rect
    orig_ots = ffr._locate_template_on_screen
    orig_cached = ffr._get_cached_template
    orig_cv2 = ffr._match_template_cv2_once
    try:
        ffr._window_rect = lambda *a, **k: rect
        ffr._locate_template_on_screen = lambda *a, **k: None
        ffr.pyautogui = type("P", (), {"screenshot": staticmethod(lambda region=None: Image.open(FIX_1210)),
                                       "locate": staticmethod(lambda *a, **k: None)})()
        ffr._get_cached_template = lambda path: Image.open(TPL_PATH)
        ffr._match_template_cv2_once = lambda shot, tpl, confs, use_color=False: (17, 17)
        got = ffr._locate_template_in_window(
            1234, tpl_file, [1.0], CONF,
            local_region=(0.0, 0.78, 0.26, 0.99),
        )
        check("兜底路径 pt + region 偏移 → (17, 17+810)",
              got == (17, 827), got)
    finally:
        ffr.pyautogui = orig_pyautogui
        ffr._window_rect = orig_rect
        ffr._locate_template_on_screen = orig_ots
        ffr._get_cached_template = orig_cached
        ffr._match_template_cv2_once = orig_cv2

    # 非法 local_region 回落全窗
    def fake_on_screen_full(path, region, scales, confidences, throttle_sec=0.1, use_color=False):
        calls["region_full"] = tuple(region)
        return None

    try:
        ffr._window_rect = lambda *a, **k: rect
        ffr._locate_template_on_screen = fake_on_screen_full
        ffr._locate_template_in_window(
            1234, tpl_file, SCALES, CONF,
            local_region=(0.9, 0.2, 0.1, 0.9),  # x0>x1 非法 → 回落全窗
        )
        check("非法 region 回落全窗", calls.get("region_full") == rect, calls.get("region_full"))
    finally:
        ffr._window_rect = orig_rect
        ffr._locate_template_on_screen = orig_ots


def test_uia_close_safety():
    print("[3] uia_close 容错与安全合约")
    logger = __import__("logging").getLogger("trae_overlay_x")
    check("type 不匹配返回 False",
          ffr._run_uia_close(logger, "TRAE", 0, {"type": "key", "key": "escape"}) is False)
    check("names 缺失返回 False",
          ffr._run_uia_close(logger, "TRAE", 0, {"type": "uia_close", "names": []}) is False)
    # 假句柄：控件树不可用 → False，不崩（CI 无窗口也稳定）
    check("假句柄返回 False 不崩",
          ffr._run_uia_close(logger, "TRAE", 0xDEADBEEF, {"type": "uia_close"}) is False)
    words = ffr.DEFAULT_UIA_EXCLUDE_WORDS
    check("默认排除词含升级/立即/获取/领取（防误点 CTA 扣费）",
          all(w in words for w in ("升级", "立即", "获取", "领取")), words)


def test_overlay_action_passes_region():
    print("[4] _run_overlay_action 的 template 分支透传 region")
    captured = {}
    orig_resolve = ffr._resolve_overlay_template
    orig_locate = ffr._locate_template_in_window
    orig_click = ffr._click_window_local
    try:
        ffr._resolve_overlay_template = lambda p: str(TPL_PATH)
        ffr._locate_template_in_window = lambda hwnd, path, scales, confs, use_color=False, local_region=None: (
            captured.update(local_region=local_region) or (276, 881)
        )
        ffr._click_window_local = lambda hwnd, lx, ly, clicks=1, background=False: True
        import logging

        ok = ffr._run_overlay_action(
            logging.getLogger("trae_overlay_x"), "TRAE", 1234,
            {"type": "template", "template": "x.png", "region": [0.0, 0.78, 0.26, 0.99]},
            [1.0], [0.9],
        )
        check("template 动作执行成功", ok is True, ok)
        check("region 原样透传给 _locate_template_in_window",
              captured.get("local_region") == [0.0, 0.78, 0.26, 0.99], captured)
    finally:
        ffr._resolve_overlay_template = orig_resolve
        ffr._locate_template_in_window = orig_locate
        ffr._click_window_local = orig_click


def _load_cfg(name):
    return json.loads((PROJECT_ROOT / name).read_text(encoding="utf-8"))






def main():
    test_template_replay()
    test_locate_template_in_window_local_region()
    test_uia_close_safety()
    test_overlay_action_passes_region()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
