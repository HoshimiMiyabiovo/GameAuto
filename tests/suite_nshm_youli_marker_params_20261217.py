# -*- coding: utf-8 -*-
"""游历彩色模板匹配参数回归（2026-12-17 建立）。

## 这套件在拦什么

12-17 复盘：`nshm_daily._do_youli` 调 `nshm_youli.run_youli_daily` 时不传
scales / confidences，两者默认 None 一路传到 `_locate_template_in_window(...,
use_color=True)`：
1. 整屏匹配在 `for scale in scales` 抛 TypeError，被 `_locate_template_in_window`
   的 `except Exception` 吞成未命中；
2. 局部兜底同样在 `for scale in scales` 抛 TypeError，被 `_locate_marker` 的
   except 包成「彩色模板匹配异常」。
于是「彩色模板未命中」其实是匹配一次都没执行，两张蓝档模板从未上场。

## 覆盖
1. `resolve_match_params`：显式入参 > flow_configs match_* > 模块默认；
2. `_locate_marker` 收到 None 时传给 runner 的也是有效列表且 use_color=True；
3. `_locate_template_on_screen` / `_locate_template_in_window` 收到 None 不再抛
   TypeError（整屏路径 + 局部兜底路径都覆盖）；
4. `_match_template_cv2_once` 收到 confidences=None 仍能按默认阈值彩色匹配；
5. `nshm_daily._do_youli` 把解析后的 scales/confidences 传进 run_youli_daily；
6. `run_youli_daily` 被直接调用（None）时先解析再进 run_youli_visit。

全部打桩：不读 flow_configs.json、不碰真实窗口/截图/鼠标键盘、不写生产库。
"""

import logging
import os
import sys
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from PIL import Image  # noqa: E402
import numpy as np  # noqa: E402

from game_auto.runtime import flow_vision as fv  # noqa: E402
from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402
from game_auto.runtime import nshm_daily as nd  # noqa: E402
from game_auto.runtime import nshm_youli as ny  # noqa: E402

FAILURES = []
LOG = logging.getLogger("nshm_marker_params_test")
LOG.setLevel(logging.CRITICAL)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


def _with_flow_config(cfg, fn):
    orig = ffr._load_flow_config
    try:
        ffr._load_flow_config = cfg if callable(cfg) else (lambda _key: cfg)
        return fn()
    finally:
        ffr._load_flow_config = orig


def test_resolve_match_params():
    print("[1] resolve_match_params：显式入参 > 流程配置 > 模块默认")
    cfg = {
        "enabled": True,
        "match_scales": [0.75, 1.0],
        "match_confidences": [0.96, 0.9],
        "steps": [{"action": "nshm_daily", "youli": {}}],
    }

    def _from_cfg():
        return ny.resolve_match_params()

    scales, confs = _with_flow_config(cfg, _from_cfg)
    check("未传参 → 读 flow_configs 的 match_scales", scales == [0.75, 1.0], scales)
    check("未传参 → 读 flow_configs 的 match_confidences",
          confs == [0.96, 0.9], confs)

    scales2, confs2 = _with_flow_config(
        cfg, lambda: ny.resolve_match_params([1.5], [0.99, 0.95]))
    check("显式入参优先", scales2 == [1.5] and confs2 == [0.99, 0.95],
          (scales2, confs2))

    scales3, confs3 = _with_flow_config(
        cfg, lambda: ny.resolve_match_params(scales=[1.25]))
    check("只传 scales 时 confidences 仍回落到配置",
          scales3 == [1.25] and confs3 == [0.96, 0.9], (scales3, confs3))

    scales4, confs4 = _with_flow_config(None, _from_cfg)
    check("流程未配置 → 模块默认 scales",
          scales4 == list(ny.DEFAULT_MATCH_SCALES), scales4)
    check("流程未配置 → 模块默认 confidences",
          confs4 == list(ny.DEFAULT_MATCH_CONFIDENCES), confs4)

    def boom(_key):
        raise RuntimeError("配置损坏")

    scales5, confs5 = _with_flow_config(boom, _from_cfg)
    check("配置读取异常 → 默认值不炸",
          scales5 == list(ny.DEFAULT_MATCH_SCALES)
          and confs5 == list(ny.DEFAULT_MATCH_CONFIDENCES), (scales5, confs5))

    bad = {"match_scales": [0, "坏值", -1],
           "match_confidences": ["坏值", 2.0, 0.0]}
    scales6, confs6 = _with_flow_config(bad, _from_cfg)
    check("配置全非法 → 回落默认值",
          scales6 == list(ny.DEFAULT_MATCH_SCALES)
          and confs6 == list(ny.DEFAULT_MATCH_CONFIDENCES), (scales6, confs6))


def test_locate_marker_gets_valid_params():
    print("[2] _locate_marker 收到 None 时仍给 runner 传有效 scales/confidences")
    calls = []
    tpls = list(ny.DEFAULT_MARKER_TEMPLATES)

    def fake_locate(hwnd, template_path, scales, confidences, use_color=False,
                    local_region=None):
        calls.append((template_path, scales, confidences, use_color))
        return (100, 200)

    with mock.patch.object(ny, "_rect", lambda _h: (10, 20, 1920, 1080)), \
            mock.patch.object(ffr, "_locate_template_in_window", fake_locate):
        hit, detail = ny._locate_marker(LOG, 0, {}, None, None)

    check("命中且坐标换算到屏幕绝对坐标", hit == (110, 220), (hit, detail))
    check("模板喂进 runner 且 use_color=True",
          len(calls) == 1 and calls[0][0] == tpls[0] and calls[0][3] is True, calls)
    check("传给 runner 的 scales 是非空数值列表",
          bool(calls) and isinstance(calls[0][1], list) and len(calls[0][1]) > 0,
          calls[0][1] if calls else None)
    check("传给 runner 的 confidences 是非空数值列表",
          bool(calls) and isinstance(calls[0][2], list) and len(calls[0][2]) > 0,
          calls[0][2] if calls else None)
    check("没有『彩色模板匹配异常』", "异常" not in str(detail), detail)

    calls.clear()
    with mock.patch.object(ny, "_rect", lambda _h: (0, 0, 100, 100)), \
            mock.patch.object(ffr, "_locate_template_in_window", fake_locate):
        ny._locate_marker(LOG, 0, {}, [1.5], [0.93])
    check("显式参数原样透传",
          bool(calls) and calls[0][1] == [1.5] and calls[0][2] == [0.93], calls)


def test_runner_accepts_none_params():
    print("[3] _locate_template_on_screen / _locate_template_in_window 接受 None")
    tpl_path = str(ny.DEFAULT_MARKER_TEMPLATES[0])

    # 3a: 整屏匹配入口自身也不能在 `for scale in scales` 抛 TypeError
    seen = {}
    shot = Image.new("RGB", (200, 120), (10, 20, 30))
    tpl_obj = Image.new("RGB", (20, 20), (10, 20, 30))

    def fake_match(screenshot, tpl, confidences, use_color=False):
        seen["confs"] = list(confidences)
        seen["use_color"] = use_color
        return (17, 17)

    with mock.patch.object(ffr.pyautogui, "screenshot", lambda region=None: shot), \
            mock.patch.object(ffr, "_get_cached_template", lambda _p: tpl_obj), \
            mock.patch.object(ffr, "_match_template_cv2_once", fake_match):
        pt = ffr._locate_template_on_screen(tpl_path, (100, 50, 200, 120), None, None,
                                            use_color=True)
    check("整屏入口 None 参数仍能匹配", pt == (117, 67), pt)
    check("整屏入口把 confidences 归一成非空列表",
          bool(seen.get("confs")) and seen.get("use_color") is True, seen)

    # 3b: 主定位未命中 → 局部兜底路径；旧代码在 `for scale in scales` 抛 TypeError
    rect = (100, 200, 800, 600)
    fallback_seen = {}
    fallback_shot = Image.new("RGB", (800, 600), (5, 5, 5))

    def fake_fallback_match(screenshot, tpl, confidences, use_color=False):
        fallback_seen["confs"] = list(confidences)
        fallback_seen["use_color"] = use_color
        return (30, 40)

    proxy = type("P", (), {
        "screenshot": staticmethod(lambda region=None: fallback_shot),
        "locate": staticmethod(lambda *a, **k: None),
    })()
    with mock.patch.object(ffr, "_window_rect", lambda _h: rect), \
            mock.patch.object(ffr, "_locate_template_on_screen", lambda *a, **k: None), \
            mock.patch.object(ffr, "pyautogui", proxy), \
            mock.patch.object(ffr, "_get_cached_template", lambda _p: tpl_obj), \
            mock.patch.object(ffr, "_match_template_cv2_once", fake_fallback_match):
        got = ffr._locate_template_in_window(
            1234, tpl_path, None, None, use_color=True,
            local_region=(0.0, 0.0, 1.0, 1.0),
        )
    check("局部兜底路径 None 参数不抛异常并命中", got == (30, 40), got)
    check("局部兜底把 confidences 归一成非空列表且保持彩色",
          bool(fallback_seen.get("confs")) and fallback_seen.get("use_color") is True,
          fallback_seen)

    # 3c: 主路径命中时也把归一后的参数传给 _locate_template_on_screen
    passed = {}

    def fake_on_screen(path, region, scales, confidences, throttle_sec=0.1,
                       use_color=False):
        passed["scales"] = list(scales)
        passed["confs"] = list(confidences)
        passed["use_color"] = use_color
        return (150, 260)

    with mock.patch.object(ffr, "_window_rect", lambda _h: rect), \
            mock.patch.object(ffr, "_locate_template_on_screen", fake_on_screen):
        got2 = ffr._locate_template_in_window(1234, tpl_path, None, None, use_color=True)
    check("主路径命中 → 窗口局部坐标", got2 == (50, 60), got2)
    check("主路径把归一后的参数交出去",
          bool(passed.get("scales")) and bool(passed.get("confs"))
          and passed.get("use_color") is True, passed)


def test_color_match_with_none_confidences():
    print("[4] _match_template_cv2_once 收到 confidences=None 仍能完成彩色匹配")
    yy, xx = np.mgrid[0:120, 0:180]
    arr = np.zeros((120, 180, 3), dtype=np.uint8)
    arr[..., 0] = (xx * 3) % 256
    arr[..., 1] = (yy * 5) % 256
    arr[..., 2] = ((xx + yy) * 7) % 256
    img = Image.fromarray(arr, "RGB")
    tpl = img.crop((60, 40, 100, 80))
    pt = fv._match_template_cv2_once(img, tpl, None, use_color=True)
    check("None 阈值 → 默认阈值命中模板自身",
          pt is not None and abs(pt[0] - 80) <= 1 and abs(pt[1] - 60) <= 1, pt)
    pt2 = fv._match_template_cv2_once(img, tpl, [], use_color=True)
    check("空阈值列表 → 默认阈值命中", pt2 is not None, pt2)


def test_do_youli_passes_resolved_params():
    print("[5] nshm_daily._do_youli 把解析后的 scales/confidences 传进 run_youli_daily")
    cfg = {
        "enabled": True,
        "match_scales": [1.0, 0.9],
        "match_confidences": [0.91, 0.86],
        "steps": [{"action": "nshm_daily", "youli": {}}],
    }
    seen = {}

    def fake_run(logger, hwnd, step=None, *, scales=None, confidences=None,
                 stop_check=None):
        seen["scales"] = scales
        seen["confidences"] = confidences
        seen["step"] = step
        return True, "游历完成"

    board_step = {
        "name": "日课看板",
        "action": "nshm_daily",
        "youli": {
            "marker_templates": list(ny.DEFAULT_MARKER_TEMPLATES),
            "marker_point_fracs": [],
        },
    }
    orig = ny.run_youli_daily
    try:
        ny.run_youli_daily = fake_run
        ok, msg = _with_flow_config(cfg, lambda: nd._do_youli(LOG, 0, board_step, None))
    finally:
        ny.run_youli_daily = orig
    check("子流程按成功返回", ok is True, msg)
    check("_do_youli 传入配置的 scales", seen.get("scales") == [1.0, 0.9], seen)
    check("_do_youli 传入配置的 confidences",
          seen.get("confidences") == [0.91, 0.86], seen)
    check("子步骤模板路径仍被锚定",
          all(os.path.isabs(t) for t in (seen.get("step") or {}).get("marker_templates") or []),
          seen.get("step"))


def test_run_youli_daily_resolves_before_visit():
    print("[6] run_youli_daily 直接调用（None 入参）时先解析再进 run_youli_visit")
    cfg = {
        "enabled": True,
        "match_scales": [1.1, 1.0, 0.9],
        "match_confidences": [0.97, 0.92],
        "steps": [{"action": "nshm_youli"}],
    }
    seen = {}

    def fake_visit(logger, hwnd, step, *, scales=None, confidences=None,
                   stop_check=None, deadline=None):
        seen["scales"] = scales
        seen["confidences"] = confidences
        return True, "游历完成", ny.TASK_DONE

    patches = [
        mock.patch.object(ny, "_rect", lambda _h: (0, 0, 1920, 1080)),
        mock.patch.object(ny, "_ensure_main_world",
                          lambda *a, **k: (True, "已在大世界", [])),
        mock.patch.object(ny, "_open_qingyashu",
                          lambda *a, **k: (True, "青崖书已打开", [])),
        mock.patch.object(ny, "_open_youli_page",
                          lambda *a, **k: (True, "已在游历页", [])),
        mock.patch.object(ny, "run_youli_visit", fake_visit),
        mock.patch.object(ny, "_back_to_main_world",
                          lambda *a, **k: (True, "已回大世界", [])),
    ]
    try:
        for p in patches:
            p.start()
        ok, msg = _with_flow_config(
            cfg, lambda: ny.run_youli_daily(LOG, 0, {"timeout_sec": 60}))
    finally:
        for p in reversed(patches):
            p.stop()
    check("整趟返回成功", ok is True, msg)
    check("run_youli_visit 收到配置 scales", seen.get("scales") == [1.1, 1.0, 0.9], seen)
    check("run_youli_visit 收到配置 confidences",
          seen.get("confidences") == [0.97, 0.92], seen)


def main():
    test_resolve_match_params()
    test_locate_marker_gets_valid_params()
    test_runner_accepts_none_params()
    test_color_match_with_none_confidences()
    test_do_youli_passes_resolved_params()
    test_run_youli_daily_resolves_before_visit()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
