# -*- coding: utf-8 -*-
"""无限暖暖启动器「软件更新 / 版本升级成功，即将重启客户端」弹窗回归（2026-12-04）。

实机背景（失败记录 #642/#658，截图 data/artifacts/flow_failures/
20261204_095155 与 20261204_125357）：启动器自更新完成后弹模态框，正文
「版本升级成功，即将重启客户端」，只有一个「确定」按钮。旧逻辑只认
「有新版本 → 立即更新」，这里整窗 OCR 照样扫得到右下「启动游戏」，点下去被
模态框挡住却当已启动 → 300s 等不到游戏窗口 → 整条暖暖任务中止。

全部用假 OCR 帧，不启动启动器、不点击桌面：
  [1] 只认「版本升级成功/即将重启客户端」正文；按几何范围挑它下方的「确定」
  [2] 点「确定」后等弹窗消失，返回 clicked
  [3] 弹窗在但 OCR 没认出「确定」→ present，不去点底下无效的启动游戏
  [4] 启动器 → 弹窗 → 确定 → 等启动器重启 → 再点启动游戏 全链路（顺序不能反）
  [5] 一直认不出按钮时，报清是「软件更新」弹窗而不是「有新版本」
"""

import io
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from game_auto.runtime import nikki_launcher as nl  # noqa: E402

FAILURES = []
LOG = __import__("logging").getLogger("nikki_update_done_test")
LOG.addHandler(__import__("logging").NullHandler())

# 2026-12-04 12:53 失败截图的 OCR 条目形态
DONE_FRAME = [
    {"text": "v1.3.3", "confidence": 1.00, "center": (60, 20)},
    {"text": "无限暖暖", "confidence": 0.99, "center": (160, 100)},
    {"text": "软件更新", "confidence": 1.00, "center": (640, 300)},
    {"text": "版本升级成功,即将重启客户端", "confidence": 0.99, "center": (660, 350)},
    {"text": "确定", "confidence": 1.00, "center": (810, 410)},
    {"text": "公告", "confidence": 1.00, "center": (120, 490)},
    {"text": "启动游戏", "confidence": 1.00, "center": (1047, 642)},
]
NO_BUTTON_FRAME = [item for item in DONE_FRAME if item["text"] != "确定"]

PROMPT_FRAME = [
    {"text": "有新版本", "confidence": 0.99, "center": (640, 290)},
    {"text": "立即更新", "confidence": 0.96, "center": (757, 497)},
    {"text": "退出", "confidence": 0.93, "center": (671, 497)},
    {"text": "启动游戏", "confidence": 0.95, "center": (1047, 642)},
]

CONFIRM = (810, 410)
START = (1047, 642)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} — {detail}", flush=True)
        FAILURES.append(name)


class FakeTime:
    """替掉模块里的 time：sleep 直接拨表，让等待循环确定性地收敛。"""

    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, sec):
        self.t += sec


def _harness(frames, clicks, launcher_button=True, repeat_last=False):
    """返回 context manager：假 OCR/点击/窗口，帧按顺序消费。

    帧用尽后默认给空帧（弹窗已消失）；repeat_last=True 时一直重复最后一帧
    （弹窗赖着不走）。
    """
    it = iter(frames)
    last = [[]]
    _clock = FakeTime()

    def fake_ocr(logger, hwnd, region=None):
        try:
            last[0] = next(it)
        except StopIteration:
            if not repeat_last:
                last[0] = []
        return last[0]

    patches = [
        mock.patch.object(nl, "_window_rect", return_value=(320, 156, 1280, 720)),
        mock.patch.object(nl, "_focus", lambda hwnd: None),
        mock.patch.object(nl, "_window_alive", return_value=True),
        mock.patch.object(nl, "_find_game_process", return_value=None),
        mock.patch.object(nl, "_ocr", fake_ocr),
        mock.patch.object(nl, "_click", lambda center: clicks.append(tuple(center))),
        mock.patch.object(nl, "time", _clock),
        mock.patch.object(nl, "_sleep",
                          lambda s, stop_check=None: (_clock.sleep(s) or True)),
    ]
    if launcher_button:
        patches.append(mock.patch.object(
            nl, "_launcher_button", return_value=("启动游戏", {"center": START})))
    return patches


def test_update_done_state():
    print("[1] 弹窗识别与「确定」按钮挑选")
    marker, button = nl._update_done_state(DONE_FRAME)
    check("正文命中", marker is not None and "版本升级成功" in marker["text"], marker)
    check("挑中弹窗里的确定", button is not None and tuple(button["center"]) == CONFIRM, button)

    plain = [
        {"text": "启动游戏", "confidence": 1.00, "center": START},
        {"text": "确定", "confidence": 1.00, "center": CONFIRM},
    ]
    check("普通启动器页面不误判", nl._update_done_state(plain) == (None, None))
    check("「有新版本」弹窗不误判", nl._update_done_state(PROMPT_FRAME) == (None, None))

    spaced = [dict(item) for item in DONE_FRAME]
    spaced[4]["text"] = "确 定"
    btn = nl._update_done_state(spaced)[1]
    check("OCR 读成「确 定」也命中", btn is not None and tuple(btn["center"]) == CONFIRM, btn)

    far = list(DONE_FRAME) + [
        {"text": "确定", "confidence": 0.99, "center": (660, 200)},
        {"text": "确定", "confidence": 0.99, "center": (300, 690)},
    ]
    btn = nl._update_done_state(far)[1]
    check("正文上方/很远的同名按钮不参与", btn is not None and tuple(btn["center"]) == CONFIRM, btn)

    low = [dict(item) for item in DONE_FRAME]
    low[4]["confidence"] = 0.30
    marker, button = nl._update_done_state(low)
    check("按钮置信度低不盲点", marker is not None and button is None, (marker, button))


def test_handle_done_clicks_confirm():
    print("[2] 点「确定」并等弹窗消失")
    clicks = []
    patches = _harness([DONE_FRAME, []], clicks, launcher_button=False)
    for p in patches:
        p.start()
    try:
        state = nl._handle_update_prompt(LOG, 123, {"update_prompt_wait_sec": 5})
    finally:
        for p in reversed(patches):
            p.stop()
    check("返回 clicked", state == "clicked", state)
    check("只点了确定", clicks == [CONFIRM], clicks)


def test_handle_done_without_button():
    print("[3] 没认出「确定」→ present")
    clicks = []
    patches = _harness([NO_BUTTON_FRAME], clicks, launcher_button=False)
    for p in patches:
        p.start()
    try:
        state = nl._handle_update_prompt(LOG, 123, {})
    finally:
        for p in reversed(patches):
            p.stop()
    check("返回 present", state == "present", state)
    check("零点击", clicks == [], clicks)


def test_launcher_done_then_start():
    print("[4] 启动器 → 确定 → 重启 → 启动游戏 全链路")
    clicks = []
    patches = _harness([DONE_FRAME, []], clicks)
    for p in patches:
        p.start()
    try:
        ok, msg = nl._launch_game_from_launcher(LOG, 123, {"launcher_timeout_sec": 10}, None)
    finally:
        for p in reversed(patches):
            p.stop()
    check("链路成功", ok, msg)
    check("先确定后启动游戏", clicks == [CONFIRM, START], clicks)


def test_launcher_done_never_clicks_start():
    print("[5] 认不出按钮时不点启动游戏、报清弹窗类型")
    clicks = []
    patches = _harness([NO_BUTTON_FRAME], clicks, repeat_last=True)
    for p in patches:
        p.start()
    try:
        ok, msg = nl._launch_game_from_launcher(LOG, 123, {"launcher_timeout_sec": 6}, None)
    finally:
        for p in reversed(patches):
            p.stop()
    check("诚实失败", not ok, (ok, msg))
    check("报的是「软件更新」弹窗", "软件更新" in msg, msg)
    check("零点击", clicks == [], clicks)


def test_wiring():
    print("[6] 接线")
    check("识别函数存在", hasattr(nl, "_update_done_state") and hasattr(nl, "_dismiss_update_done"))
    check("按钮词表只有确定", nl.UPDATE_DONE_BUTTONS == ("确定",), nl.UPDATE_DONE_BUTTONS)
    check("正文词表有实机出处",
          "版本升级成功" in nl.UPDATE_DONE_MARKERS and "即将重启客户端" in nl.UPDATE_DONE_MARKERS,
          nl.UPDATE_DONE_MARKERS)


def main():
    test_update_done_state()
    test_handle_done_clicks_confirm()
    test_handle_done_without_button()
    test_launcher_done_then_start()
    test_launcher_done_never_clicks_start()
    test_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
