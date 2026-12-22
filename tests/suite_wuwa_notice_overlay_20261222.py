# -*- coding: utf-8 -*-
"""鸣潮游戏内公告弹窗（KRWebClient/KRWebRender）遮挡放行 + 模板关闭回归（2026-12-22）。

背景（2026-12-22 #998/#999/#1001/#1003）：
1. 鸣潮公告弹窗（「推荐 / 公告 / 资讯」）由 Client-Win64-Shipping.exe 的子进程
   ``KRWebClient.exe`` / ``KRWebRender.exe`` 承载（不同 PID）。
2. 旧 ``_window_obscured_ratio`` 与 ``_foreground_click_block_reason`` 只放行同 PID，
   导致 OCR 误判 100% 遮挡并切到看不见公告的 WGC（四张 _ocr.jpg 全是底图框叠
   公告原图），同时点击防护也会拒点公告右上角 ✕。
3. 旧 ``_dismiss_flow_overlay`` 强制要求 ``texts``，纯图标 ✕ 无法触发。

本套件锁：
[1] ``is_owned_overlay_pid``：同 PID / 白名单直属与孙代子进程放行；非白名单子进程、
    非后代白名单进程、PID 复用（create_time 倒挂）、异常/假 PID 一律 fail-closed。
[2] ``_window_obscured_ratio`` 与 ``_foreground_click_block_reason``：鸣潮 WebView
    子进程覆盖时 0% 遮挡且允许点击；无关跨进程窗口仍判 100% 且拒绝点击。
[3] ``_dismiss_flow_overlay`` 纯 ``detect_template`` 检测、关闭复核、未命中零动作与
    预算语义（兼容原有 ``texts`` 路径）。
[4] 模板 ``assets/templates/wuwa/notice_close_x.png`` 存在且在两份配置中引用通过
    schema 校验；若本机存在 144532 取证帧则离线复核匹配度与误报余量。

跑法：.venv\\Scripts\\python.exe tests\\suite_wuwa_notice_overlay_20261222.py
"""

import io
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.flow_config_schema as fcs  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.ocr_click_tester as oct_  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


class _FakeProc:
    def __init__(self, pid, name, create_time, parent=None):
        self.pid = pid
        self._name = name
        self._ctime = create_time
        self._parent = parent

    def name(self):
        return self._name

    def create_time(self):
        return self._ctime

    def parent(self):
        return self._parent


def _fake_psutil(proc_map):
    class _Error(Exception):
        pass

    class _NoSuch(_Error):
        pass

    def _ctor(pid):
        if pid not in proc_map:
            raise _NoSuch(pid)
        return proc_map[pid]

    return SimpleNamespace(Process=_ctor, Error=_Error, NoSuchProcess=_NoSuch)


def test_is_owned_overlay_pid():
    print("[1] is_owned_overlay_pid 白名单 + 父子链 + create_time")
    game = _FakeProc(1000, "Client-Win64-Shipping.exe", 100.0)
    sdk = _FakeProc(1100, "KRSDKExternal.exe", 105.0, parent=game)
    web_client = _FakeProc(1200, "KRWebClient.exe", 110.0, parent=sdk)
    web_render = _FakeProc(1300, "KRWebRender.exe", 112.0, parent=web_client)
    bad_child = _FakeProc(1400, "cmd.exe", 115.0, parent=game)
    foreign_web = _FakeProc(2200, "KRWebClient.exe", 120.0, parent=_FakeProc(2000, "Other.exe", 50.0))
    recycled_parent = _FakeProc(3000, "Client-Win64-Shipping.exe", 500.0)
    recycled_child = _FakeProc(3100, "KRWebClient.exe", 120.0, parent=recycled_parent)

    fake_ps = _fake_psutil({
        1000: game,
        1100: sdk,
        1200: web_client,
        1300: web_render,
        1400: bad_child,
        2200: foreign_web,
        3000: recycled_parent,
        3100: recycled_child,
    })

    with mock.patch.dict(sys.modules, {"psutil": fake_ps}):
        check("同 PID 放行", oct_.is_owned_overlay_pid(1000, 1000) is True)
        check("直属 KRSDKExternal 放行", oct_.is_owned_overlay_pid(1000, 1100) is True)
        check("孙代 KRWebClient 放行", oct_.is_owned_overlay_pid(1000, 1200) is True)
        check("重孙 KRWebRender 放行", oct_.is_owned_overlay_pid(1000, 1300) is True)
        check("非白名单子进程（cmd.exe）拒绝", oct_.is_owned_overlay_pid(1000, 1400) is False)
        check("他家同名 KRWebClient 拒绝", oct_.is_owned_overlay_pid(1000, 2200) is False)
        check("create_time 倒挂（PID 复用）拒绝", oct_.is_owned_overlay_pid(3000, 3100) is False)
        check("不存在 PID fail-closed", oct_.is_owned_overlay_pid(1000, 9999) is False)
        check("零 PID fail-closed", oct_.is_owned_overlay_pid(0, 1200) is False)


def test_obscure_and_click_guard():
    print("[2] 遮挡判定与前台点击硬闸协同放行嵌入式公告子进程")
    game_hwnd, web_hwnd, foreign_hwnd = 100, 200, 300
    pids = {game_hwnd: 1000, web_hwnd: 1200, foreign_hwnd: 9000}

    game = _FakeProc(1000, "Client-Win64-Shipping.exe", 100.0)
    web = _FakeProc(1200, "KRWebClient.exe", 110.0, parent=game)
    foreign = _FakeProc(9000, "CrystalDiskMark64.exe", 10.0)
    fake_ps = _fake_psutil({1000: game, 1200: web, 9000: foreign})

    pts = [(33, 33), (66, 33), (33, 66), (66, 66)]

    def _ratio(hit_hwnd):
        fake_user32 = SimpleNamespace(
            GetAncestor=lambda h, _f: h,
            WindowFromPoint=lambda pt: hit_hwnd if (pt.x, pt.y) in pts else 0,
        )
        fake_shcore = SimpleNamespace(SetProcessDpiAwareness=lambda _v: 0)
        fake_gui = SimpleNamespace(
            IsWindow=lambda _h: True,
            IsIconic=lambda _h: False,
            GetWindowRect=lambda _h: (0, 0, 100, 100),
            GetWindowText=lambda _h: "鸣潮",
        )
        fake_proc = SimpleNamespace(GetWindowThreadProcessId=lambda h: (0, pids.get(h, 0)))
        with mock.patch.dict(sys.modules, {"psutil": fake_ps}), \
                mock.patch.object(oct_, "win32gui", fake_gui), \
                mock.patch.object(oct_, "win32process", fake_proc), \
                mock.patch.object(oct_.ctypes, "windll",
                                  SimpleNamespace(user32=fake_user32, shcore=fake_shcore)):
            return oct_._window_obscured_ratio(game_hwnd, samples=2)

    check("子进程公告覆盖 → 0% 遮挡", _ratio(web_hwnd) == 0.0)
    check("无关进程覆盖 → 100% 遮挡", _ratio(foreign_hwnd) == 1.0)

    def _click_reason(fg_hwnd, owner_hwnd):
        fake_gui = SimpleNamespace(
            GetForegroundWindow=lambda: fg_hwnd,
            WindowFromPoint=lambda _pt: owner_hwnd,
            GetAncestor=lambda h, _f: h,
            GetWindowText=lambda h: {
                game_hwnd: "鸣潮", web_hwnd: "Notice", foreign_hwnd: "CrystalDiskMark"
            }.get(h, ""),
        )
        fake_proc = SimpleNamespace(GetWindowThreadProcessId=lambda h: (0, pids.get(h, 0)))
        with mock.patch.dict(sys.modules, {"psutil": fake_ps}), \
                mock.patch.object(ffr, "win32gui", fake_gui), \
                mock.patch.object(ffr, "win32process", fake_proc):
            return ffr._foreground_click_block_reason(game_hwnd, 50, 50)

    check("子进程公告在前台且归属点击点 → 放行点击", _click_reason(web_hwnd, web_hwnd) == "")
    check("无关进程占前台 → 仍拦点击", "不在前台" in _click_reason(foreign_hwnd, foreign_hwnd))
    check("游戏在前台但点击点被无关进程盖住 → 仍拦点击", "其他窗口" in _click_reason(game_hwnd, foreign_hwnd))


def test_overlay_guard_detect_template():
    print("[3] _dismiss_flow_overlay 支持纯 detect_template 检测与复核")
    logger = logging.getLogger("test_wuwa_notice_overlay")
    guard = {
        "detect_template": "assets/templates/wuwa/notice_close_x.png",
        "detect_region": [0.78, 0.13, 0.87, 0.22],
        "detect_scales": [1.0],
        "detect_confidences": [0.9],
        "actions": [{"type": "template", "template": "assets/templates/wuwa/notice_close_x.png"}],
        "settle_sec": 0.0,
        "max_dismiss": 2,
    }

    with mock.patch.object(ffr, "_sleep_interruptible", lambda *a, **k: True), \
            mock.patch.object(ffr, "_resolve_overlay_template", lambda p: p):
        # 3a 命中 → 执行 1 次动作 → 模板消失 → True
        seq = [(1577, 186), None]
        calls = []
        state = {"count": 0}
        with mock.patch.object(ffr, "_locate_template_in_window",
                               side_effect=lambda *a, **k: seq.pop(0)), \
                mock.patch.object(ffr, "_run_overlay_action",
                                  side_effect=lambda *a, **k: calls.append(a[3]["type"]) or True):
            ok = ffr._dismiss_flow_overlay(logger, "WUWA_VERSION_SHOP", 1, guard, [1.0], [0.9], state=state)
        check("3a 模板命中并关闭后消失 → True", ok is True and calls == ["template"] and state["count"] == 1,
              (ok, calls, state))

        # 3b 未命中 → 零动作零消耗
        calls = []
        state = {"count": 0}
        with mock.patch.object(ffr, "_locate_template_in_window", return_value=None), \
                mock.patch.object(ffr, "_run_overlay_action",
                                  side_effect=lambda *a, **k: calls.append(1) or True):
            ok = ffr._dismiss_flow_overlay(logger, "WUWA_VERSION_SHOP", 1, guard, [1.0], [0.9], state=state)
        check("3b 模板未命中 → 不动作不耗预算", ok is False and calls == [] and state["count"] == 0,
              (ok, calls, state))

        # 3c 动作后仍在场 → False 且耗一次预算
        state = {"count": 0}
        with mock.patch.object(ffr, "_locate_template_in_window", return_value=(1577, 186)), \
                mock.patch.object(ffr, "_run_overlay_action", return_value=True):
            ok = ffr._dismiss_flow_overlay(logger, "WUWA_VERSION_SHOP", 1, guard, [1.0], [0.9], state=state)
        check("3c 关闭失败 → False 且预算 +1", ok is False and state["count"] == 1, (ok, state))

        # 3d texts 与 detect_template 都空 → 立即返回 False
        check("3d 空守卫配置 → False",
              ffr._dismiss_flow_overlay(logger, "X", 1, {"detect_template": ""}, [1.0], [0.9]) is False)


def test_template_and_schema():
    print("[4] 模板文件与配置 schema 校验")
    tpl = PROJECT_ROOT / "assets" / "templates" / "wuwa" / "notice_close_x.png"
    check("notice_close_x.png 存在", tpl.is_file(), tpl)
    for name in ("flow_configs.json", "flow_configs.example.json"):
        path = PROJECT_ROOT / name
        if not path.is_file():
            continue
        cfg = json.loads(path.read_text(encoding="utf-8")).get("WUWA_VERSION_SHOP")
        issues = fcs.validate_flow_config(cfg, "WUWA_VERSION_SHOP", check_templates=False)
        errs = [x for x in issues if x.level == fcs.LEVEL_ERROR]
        check(f"[{name}] WUWA_VERSION_SHOP schema 零 error", not errs,
              fcs.format_issues(errs) if errs else "")

    sample = PROJECT_ROOT / "data" / "artifacts" / "flow_failures" / "20261222_144532_WUWA_VERSION_SHOP_主世界就绪.jpg"
    if tpl.is_file() and sample.is_file():
        try:
            import cv2
            import numpy as np

            img = cv2.imdecode(np.fromfile(str(sample), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            t = cv2.imdecode(np.fromfile(str(tpl), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            res = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
            _, max_v, _, max_loc = cv2.minMaxLoc(res)
            check("实帧匹配度 >= 0.99", max_v >= 0.99, (max_v, max_loc))
            cv2.rectangle(res, (max_loc[0] - 20, max_loc[1] - 20), (max_loc[0] + 20, max_loc[1] + 20), -1.0, -1)
            _, fp_v, _, fp_loc = cv2.minMaxLoc(res)
            check("全窗最高误报 < 0.70", fp_v < 0.70, (fp_v, fp_loc))
        except ImportError:
            print("  SKIP 缺 cv2/numpy，跳过实帧离线回放")


def main():
    test_is_owned_overlay_pid()
    test_obscure_and_click_guard()
    test_overlay_guard_detect_template()
    test_template_and_schema()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
