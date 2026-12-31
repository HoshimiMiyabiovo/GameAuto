"""XM 登录失败重试回归（2026-12-31 建）。

背景：12-31 07:39 XM 首跑，步骤5 点完「登录」后脚本日志面板打
「[07:39:41]:游戏服务器登录失败！」并停在登录页（失败帧
`20261231_074104_XM_同步限时活动勾选.jpg` 可证：左上仍是账号/密码/登录，
左侧任务清单为空），步骤6 清单同步照旧滚了四轮空表后判失败 #1126。
用户建议「多点几次登录也许就登上了」——现在清单同步开始前（以及某轮滚完
整表仍无行时）先 OCR 找登录失败标记，命中就再点 OCR 定位到的「登录」按钮，
等 `login_retry_wait_sec` 秒复查，最多 `login_retry_attempts` 次；未配该键
的流程（CJ 等）行为零变化。

断言（mock `_ocr_scan` / `_click_tab` / `_wait_seconds` / 点击打桩）：
  1. 首帧登录失败 → 点「登录」→ 等待 → 再扫干净 → 清单同步成功
  2. 重试用尽仍失败 → (False, 明确说明)，点击次数 = 配置次数，不点标签
  3. 未配置 login_retry_attempts（CJ 等旧流程）→ 零变化，不查不点
  4. 配置开启但无失败文字 → 不点登录，直接进清单扫描
  5. 有失败文字但 OCR 找不到「登录」按钮 → 明确失败，不盲点
  6. 等待期间 stop_check → (False, 用户停止)
  7. 失败标记 / 登录按钮定位：去空白归一化、整词优先、最靠上优先
  8. 双份 flow_configs XM 步骤已配 3 次重试（防配置漂移）
  9. 静态：sync_checklist 两处接入、点击仍走前台防护守卫

跑法：.venv\\Scripts\\python.exe tests/suite_xm_login_retry_20261231.py
"""

import inspect
import json
import logging
import sys
import tempfile
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402
from game_auto.runtime import script_checklist as scl  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


REGION = (100, 50, 900, 600)  # (left, top, width, height)
LOGIN_BTN = {
    "text": "登录", "confidence": 1.0,
    "center": [596.0, 364.0], "box": (560, 350, 620, 380),
}
FAIL_MAIN = {
    "text": "[07:39:41]:游戏服务器登录失败！", "confidence": 0.96,
    "center": [1245.0, 607.0], "box": (1130, 598, 1370, 616),
}
FAIL_FLASH = {
    "text": "[07:39:41]:[Flash] 服务器登录失败", "confidence": 0.95,
    "center": [1230.0, 592.0], "box": (1120, 584, 1350, 600),
}
ROW_ACTIVITY = {
    "text": "限时活动—鹿铃好礼", "confidence": 0.95,
    "box": (220, 120, 430, 140), "center": (325, 130),
}


def _sync_env(frames, *, step_extra=None, state_rows='{"XM:限时活动": ["限时活动—鹿铃好礼"]}',
              stop_check=None):
    """搭 sync_checklist 的桩；frames 是 _ocr_scan 依次返回的 OCR 结果列表。"""
    from PIL import Image

    image = Image.new("RGB", (REGION[2], REGION[3]), "white")
    queue = [list(f) for f in frames]
    calls = {"scans": 0, "click_tab": 0, "clicks": [], "waits": []}
    last = [ROW_ACTIVITY]

    def fake_scan(logger, hwnd=None, **kwargs):
        calls["scans"] += 1
        if queue:
            last[0] = queue.pop(0)
        return last[0], image, REGION

    def fake_click_tab(*_a, **_k):
        calls["click_tab"] += 1
        return True, "已点击标签 Unity"

    def fake_click(x, y, **kwargs):
        calls["clicks"].append((int(x), int(y)))

    def fake_wait(seconds, sc=None):
        if sc and sc():
            return False
        calls["waits"].append(float(seconds))
        return True

    tmp = tempfile.TemporaryDirectory()
    state_file = Path(tmp.name) / "seen.json"
    state_file.write_text(state_rows, encoding="utf-8")
    step = {
        "checklist_tab": "Unity",
        "row_prefix": "限时活动",
        "max_rounds": 8,
        "timeout_sec": 60,
        "pre_click_wait_sec": 0,
    }
    if step_extra:
        step.update(step_extra)
    patchers = [
        mock.patch.object(scl, "STATE_FILE", state_file),
        mock.patch.object(scl, "_click_tab", side_effect=fake_click_tab),
        mock.patch.object(scl, "_scroll_list_to_top", return_value=True),
        mock.patch.object(scl, "_ocr_scan", side_effect=fake_scan),
        mock.patch.object(scl, "_wait_seconds", side_effect=fake_wait),
        mock.patch.object(scl, "_sleep", return_value=True),
        mock.patch.object(scl.pyautogui, "scroll"),
        mock.patch("win32api.SetCursorPos"),
        mock.patch.object(scl.win32gui, "SetForegroundWindow"),
        mock.patch.object(ffr, "_pyautogui_click_guarded", side_effect=fake_click),
        mock.patch.object(
            scl, "_locate_checkbox",
            side_effect=lambda _shot, box: (
                box[0] + 8, (box[1] + box[3]) // 2, True),
        ),
    ]
    return tmp, state_file, step, calls, patchers


def _run_sync(step, stop_check=None):
    return scl.sync_checklist(
        logger=logging.getLogger("test"), flow_key="XM", step=step,
        hwnd=1, stop_check=stop_check,
    )


def test_relogin_then_success():
    print("[1] 登录失败 → 点「登录」→ 等待复查 → 清单同步成功")
    clean = [LOGIN_BTN, ROW_ACTIVITY]
    frames = [
        [FAIL_MAIN, FAIL_FLASH, LOGIN_BTN],  # 初始复查：命中失败
        clean,                               # 点完登录等待后：失败消失
        clean, clean, clean,                 # 滚动扫描三轮到列表底
    ]
    tmp, state_file, step, calls, patchers = _sync_env(
        frames, step_extra={
            "login_retry_attempts": 3,
            "login_button_text": "登录",
            "login_fail_texts": ["服务器登录失败"],
            "login_retry_wait_sec": 20,
        })
    for p in patchers:
        p.start()
    try:
        ok, msg = _run_sync(step)
    finally:
        mock.patch.stopall()
        tmp.cleanup()
    check("返回成功", ok is True, msg)
    check("消息体现清单已同步", "清单已同步" in msg, msg)
    check("点了 1 次登录按钮 (596,364)", calls["clicks"] == [(596, 364)], calls["clicks"])
    check("等待 20s 复查", 20.0 in calls["waits"], calls["waits"])
    check("只滚了一轮标签", calls["click_tab"] == 1, calls["click_tab"])


def test_relogin_exhausted():
    print("[2] 重试用尽仍登录失败 → 明确失败，不再滚四轮空表")
    frames = [[FAIL_MAIN, LOGIN_BTN] for _ in range(8)]
    tmp, state_file, step, calls, patchers = _sync_env(
        frames, step_extra={
            "login_retry_attempts": 2,
            "login_button_text": "登录",
            "login_fail_texts": ["服务器登录失败"],
            "login_retry_wait_sec": 20,
        })
    for p in patchers:
        p.start()
    try:
        ok, msg = _run_sync(step)
        saved = json.loads(state_file.read_text(encoding="utf-8"))["XM:限时活动"]
    finally:
        mock.patch.stopall()
        tmp.cleanup()
    check("返回失败", ok is False, msg)
    check("说明写明已重试 2 次登录", "已重试点击「登录」2 次仍未登录成功" in msg, msg)
    check("失败文案保留游戏服务器登录失败", "游戏服务器登录失败" in msg, msg)
    check("点了 2 次登录", calls["clicks"] == [(596, 364), (596, 364)], calls["clicks"])
    check("没有点标签（不滚空表）", calls["click_tab"] == 0, calls["click_tab"])
    check("扫描 3 次（1 初始 + 2 次复查）", calls["scans"] == 3, calls["scans"])
    check("基线未被覆盖", saved == ["限时活动—鹿铃好礼"], saved)


def test_disabled_keeps_old_behavior():
    print("[3] 未配置 login_retry_attempts → 旧流程零变化")
    frames = [[FAIL_MAIN, LOGIN_BTN, ROW_ACTIVITY],
              [ROW_ACTIVITY], [ROW_ACTIVITY], [ROW_ACTIVITY]]
    tmp, state_file, step, calls, patchers = _sync_env(frames)
    for p in patchers:
        p.start()
    try:
        ok, msg = _run_sync(step)
    finally:
        mock.patch.stopall()
        tmp.cleanup()
    check("返回成功且不触发登录重试", ok is True and "清单已同步" in msg, msg)
    check("没有点登录按钮", calls["clicks"] == [], calls["clicks"])
    check("没有 20s 类重试等待", not any(w >= 10 for w in calls["waits"]), calls["waits"])


def test_enabled_but_no_fail_text():
    print("[4] 配置开启但无失败文字 → 不点登录，直接扫清单")
    clean = [LOGIN_BTN, ROW_ACTIVITY]
    frames = [clean, clean, clean, clean]
    tmp, state_file, step, calls, patchers = _sync_env(
        frames, step_extra={
            "login_retry_attempts": 3,
            "login_button_text": "登录",
            "login_fail_texts": ["服务器登录失败"],
            "login_retry_wait_sec": 20,
        })
    for p in patchers:
        p.start()
    try:
        ok, msg = _run_sync(step)
    finally:
        mock.patch.stopall()
        tmp.cleanup()
    check("同步成功", ok is True and "清单已同步" in msg, msg)
    check("未点击登录", calls["clicks"] == [], calls["clicks"])


def test_fail_text_without_button():
    print("[5] 有失败文字但 OCR 找不到「登录」按钮 → 明确失败不盲点")
    frames = [[FAIL_MAIN, ROW_ACTIVITY]]
    tmp, state_file, step, calls, patchers = _sync_env(
        frames, step_extra={
            "login_retry_attempts": 3,
            "login_button_text": "登录",
            "login_fail_texts": ["服务器登录失败"],
            "login_retry_wait_sec": 20,
        })
    for p in patchers:
        p.start()
    try:
        ok, msg = _run_sync(step)
    finally:
        mock.patch.stopall()
        tmp.cleanup()
    check("返回失败", ok is False, msg)
    check("说明未找到登录按钮", "未找到「登录」按钮" in msg, msg)
    check("没有点击", calls["clicks"] == [], calls["clicks"])
    check("没有点标签", calls["click_tab"] == 0, calls["click_tab"])


def test_stop_during_relogin_wait():
    print("[6] 登录重试等待期间 stop_check → 用户停止")
    frames = [[FAIL_MAIN, LOGIN_BTN] for _ in range(4)]
    tmp, state_file, step, calls, patchers = _sync_env(
        frames, step_extra={
            "login_retry_attempts": 3,
            "login_button_text": "登录",
            "login_fail_texts": ["服务器登录失败"],
            "login_retry_wait_sec": 20,
        })
    for p in patchers:
        p.start()
    try:
        ok, msg = _run_sync(step, stop_check=lambda: len(calls["clicks"]) >= 1)
    finally:
        mock.patch.stopall()
        tmp.cleanup()
    check("返回失败", ok is False, msg)
    check("消息是用户停止", msg == "用户停止", msg)
    check("只点了一次登录就停", calls["clicks"] == [(596, 364)], calls["clicks"])


def test_detection_helpers():
    print("[7] 失败标记 / 登录按钮定位口径")
    fails = tuple(scl._norm_text(x) for x in scl.DEFAULT_LOGIN_FAIL_TEXTS)
    check("默认标记命中「游戏服务器登录失败！」",
          scl._find_login_fail_text([FAIL_MAIN], fails) == FAIL_MAIN["text"])
    check("默认标记命中「[Flash] 服务器登录失败」",
          scl._find_login_fail_text([FAIL_FLASH], fails) == FAIL_FLASH["text"])
    check("正常文字不误报",
          scl._find_login_fail_text(
              [{"text": "游戏数据加载完", "center": [0, 0]}], fails) is None)
    check("OCR 插空格「登 录」也能归一命中",
          scl._find_login_fail_text(
              [{"text": "服务器登 录失败", "center": [0, 0]}], fails) is not None)
    noisy = [
        {"text": "单击前往下载：登录器", "center": [900.0, 800.0]},
        {"text": "登 录", "center": [596.0, 364.0]},
        {"text": "登录", "center": [700.0, 200.0]},
    ]
    picked = scl._find_login_button(noisy, "登录")
    check("整词相等优先于包含，取最靠上", picked is not None
          and picked["center"] == [700.0, 200.0], picked)
    exact_only = [LOGIN_BTN, {"text": "登录助手", "center": [10.0, 20.0]}]
    picked2 = scl._find_login_button(exact_only, "登录")
    check("有整词命中时不被更靠上的包含项带走",
          picked2 is not None and picked2["center"] == [596.0, 364.0], picked2)
    check("无候选返回 None", scl._find_login_button([{"text": "取消", "center": [1, 1]}], "登录") is None)
    check("日志面板「游戏服务器登录失败！」不被当成登录按钮",
          scl._find_login_button([FAIL_MAIN, FAIL_FLASH], "登录") is None)


def test_flow_config_lock():
    print("[8] 双份 flow_configs XM 步骤已配置登录失败重试")
    for name in ("flow_configs.json", "flow_configs.example.json"):
        cfg = json.loads((PROJECT_ROOT / name).read_text(encoding="utf-8"))
        xm = cfg.get("XM") or {}
        step = next(
            (s for s in xm.get("steps", []) if s.get("name") == "同步限时活动勾选"),
            None,
        )
        check(f"{name} 有同步限时活动勾选步骤", step is not None)
        if not step:
            continue
        check(f"{name} action=script_checklist_sync",
              step.get("action") == "script_checklist_sync", step.get("action"))
        check(f"{name} login_retry_attempts>=2",
              int(step.get("login_retry_attempts", 0)) >= 2,
              step.get("login_retry_attempts"))
        check(f"{name} 登录按钮文字=登录",
              step.get("login_button_text") == "登录", step.get("login_button_text"))
        texts = step.get("login_fail_texts") or []
        check(f"{name} 失败标记含服务器登录失败",
              any("服务器登录失败" in str(t) for t in texts), texts)
        check(f"{name} 重试等待 >=10s",
              float(step.get("login_retry_wait_sec", 0)) >= 10,
              step.get("login_retry_wait_sec"))


def test_static_wiring():
    print("[9] 静态：两处接入 + 仍走前台点击防护守卫")
    src_sync = inspect.getsource(scl.sync_checklist)
    check("sync 初始检查登录失败", src_sync.count("_recover_login_failure") >= 2,
          src_sync.count("_recover_login_failure"))
    src_rec = inspect.getsource(scl._recover_login_failure)
    check("重试点击走 _pyautogui_click_guarded",
          "_pyautogui_click_guarded" in src_rec)
    check("等待走可中断 _wait_seconds", "_wait_seconds" in src_rec)
    check("未配置即早退（不产生额外 OCR）",
          "if attempts <= 0:" in src_rec and "return True" in src_rec)
    doc = scl.__doc__ or ""
    check("模块文档记录登录失败重试口径", "游戏服务器登录失败" in doc)


def main():
    test_relogin_then_success()
    test_relogin_exhausted()
    test_disabled_keeps_old_behavior()
    test_enabled_but_no_fail_text()
    test_fail_text_without_button()
    test_stop_during_relogin_wait()
    test_detection_helpers()
    test_flow_config_lock()
    test_static_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
