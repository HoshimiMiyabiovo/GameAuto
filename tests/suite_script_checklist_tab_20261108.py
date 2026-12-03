"""清单同步标签匹配 + 滚动复核回归（2026-11-08 建；2026-12-02 改滚动复核）。

背景：XM 步骤 6「同步限时活动勾选」2026-11-08 首跑失败「未找到标签页
Unity」——onnxocr v6 把 "Unity" 稳定拆成 "Uni ty"（11-07 10:37 conf 0.78 /
11-08 08:17 conf 0.96 两天取证一致），`_click_tab` 原始子串匹配
`"unity" in "uni ty"` 落空。当帧取证里其余标签全部命中（Flash 1.00 等）。

2026-11-29 #542 曾把「点击后立即 OCR 不到任务行」判成点击被吞，加了
「点击后必须立即可见任务行」的复核；2026-12-02 复核纠正：Unity 页签的任务行
（限时活动）在清单底部，初始视口只有日常行（11-07 交互记录：滚 20+ 格才到），
点击本身一直有效（11-29 单次点击后的失败帧列表即 Unity 内容）。现在复核口径 =
点标签 → 滚回顶部 → 滚动整份清单扫描，滚动中发现 row_prefix 行才算切换成功；
整份清单滚到底仍无行才重试点击，重试耗尽判失败。

断言（mock `_ocr_scan`，点击打桩 `_pyautogui_click_guarded`）：
  1. 实锤复现：OCR 给 "Uni ty" 也能命中并点击（2026-11-08 事故帧坐标，只点一次）
  2. 精确文本 "Unity" 仍命中（无回归）
  3. 多个候选取 y 最小（标签栏在窗口顶部，列表正文里的同名串不误点）
  4. 无匹配 → (False, msg) 且不点击
  5. stop_check 命中 → (False, 用户停止) 且不点击
  6. 静态：匹配走 `_norm_text` 归一化；滚动复核/列表签名实现存在（防退化）
  7. `_list_signature` 取样带：列表行计入，日志面板/账号栏/状态栏/标签栏不计入
  8. 滚动复核全链：前几轮只有日常行、滚动后出现任务行 → 成功并写基线
  9. 整表滚完仍无任务行 → 重试点击耗尽判失败且不写基线
 10. 像素定位（2026-12-03 起）：蓝色实心方块 → 已勾选（中心落在方块内）
 11. 像素定位：深灰描边空心框 → 未勾选
 12. 像素定位：立绘蓝色碎片（偏离行中心）不误判成已勾选
 13. 静态：点击坐标来自 `_locate_checkbox`，不再有「3% 窗宽」固定偏移

跑法：.venv\\Scripts\\python.exe tests/suite_script_checklist_tab_20261108.py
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


# 2026-11-08 08:17 事故帧的标签栏 OCR（截取相关区域），"Uni ty" 为实锤原文
ACCIDENT_FRAME_RESULTS = [
    {"text": "XXM Seer脱机日常", "confidence": 0.96, "center": [576.0, 255.0], "box": [0, 0, 10, 10]},
    {"text": "Flash", "confidence": 1.00, "center": [716.0, 283.0], "box": [0, 0, 10, 10]},
    {"text": "Uni ty", "confidence": 0.96, "center": [765.0, 284.0], "box": [0, 0, 10, 10]},
    {"text": "精灵因子", "confidence": 1.00, "center": [821.0, 284.0], "box": [0, 0, 10, 10]},
    {"text": "巅峰圣战", "confidence": 1.00, "center": [879.0, 283.0], "box": [0, 0, 10, 10]},
    {"text": "扩展中心", "confidence": 1.00, "center": [958.0, 280.0], "box": [0, 0, 10, 10]},
]

REGION = (100, 50, 500, 300)  # (left, top, width, height)


def _patch_click_env(results):
    """打桩 `_ocr_scan`（只给标签帧）与点击，返回点击记录列表。"""
    clicks = []

    def fake_click(x, y, **kwargs):
        clicks.append((x, y))

    scl._ocr_scan = lambda logger, hwnd=None, **kwargs: (results, None, REGION)
    ffr._pyautogui_click_guarded = fake_click
    scl.time.sleep = lambda *_a, **_k: None
    return clicks


def _row(text, y):
    return {
        "text": text, "confidence": 0.9,
        "box": (220, y, 430, y + 20), "center": (325, y + 10),
    }


def test_ocr_split_repro():
    print("[1] 实锤复现：'Uni ty' 命中并点击一次，不再做「点击后立即可见」复核")
    clicks = _patch_click_env(list(ACCIDENT_FRAME_RESULTS))
    ok, msg = scl._click_tab(logging.getLogger("test"), 1234, "Unity")
    check("匹配成功", ok is True, msg)
    check("点击了 Unity 标签位置 (765, 284)，且只点一次", clicks == [(765, 284)], clicks)


def test_exact_text_still_hits():
    print("[2] 精确文本 'Unity' 仍命中（无回归）")
    results = [{"text": "Unity", "confidence": 0.99, "center": [760.0, 280.0], "box": [0, 0, 10, 10]}]
    clicks = _patch_click_env(results)
    ok, msg = scl._click_tab(logging.getLogger("test"), 1234, "Unity")
    check("匹配成功", ok is True, msg)
    check("点击 (760, 280)", clicks == [(760, 280)], clicks)


def test_topmost_y_wins():
    print("[3] 多候选取 y 最小（正文里的同名串不误点）")
    results = list(ACCIDENT_FRAME_RESULTS) + [{
        "text": "unity模式说明", "confidence": 0.90,
        "center": [400.0, 500.0], "box": [0, 0, 10, 10],
    }]
    clicks = _patch_click_env(results)
    ok, msg = scl._click_tab(logging.getLogger("test"), 1234, "Unity")
    check("匹配成功", ok is True, msg)
    check("点了顶部标签 (765, 284) 而非正文 (400, 500)", clicks == [(765, 284)], clicks)


def test_no_match_fails_without_click():
    print("[4] 无匹配 → (False, msg) 且不点击")
    clicks = _patch_click_env([{"text": "Flash", "confidence": 1.00,
                                "center": [716.0, 283.0], "box": [0, 0, 10, 10]}])
    ok, msg = scl._click_tab(logging.getLogger("test"), 1234, "Unity")
    check("返回 False", ok is False)
    check("消息含未找到标签页", "未找到标签页" in msg, msg)
    check("没有点击", clicks == [], clicks)


def test_stop_check_aborts():
    print("[5] stop_check 命中 → (False, 用户停止) 且不点击")
    clicks = _patch_click_env(list(ACCIDENT_FRAME_RESULTS))
    ok, msg = scl._click_tab(
        logging.getLogger("test"), 1234, "Unity", stop_check=lambda: True,
    )
    check("返回 False", ok is False, msg)
    check("消息是用户停止", msg == "用户停止", msg)
    check("没有点击", clicks == [], clicks)


def test_static_normalized_match():
    print("[6] 静态：匹配归一化 + 滚动复核实现（防退化）")
    src_tab = inspect.getsource(scl._click_tab)
    check("_click_tab 匹配走 _norm_text 归一化", "_norm_text" in src_tab)
    check("_click_tab 不再要求点击后复核行", "_row_prefix_index" not in src_tab)
    src_sync = inspect.getsource(scl.sync_checklist)
    check("sync 滚动找行（_scroll_list_to_top）", "_scroll_list_to_top" in src_sync)
    check("sync 用列表签名做到底判定", "_list_signature" in src_sync and "nochange" in src_sync)
    check("零行不再直接失败（无 empty_rounds 早退）", "empty_rounds" not in src_sync)
    check("重试覆盖 settle 阶梯", "settle_ladder" in src_sync)


def test_list_signature_band():
    print("[7] _list_signature 取样带：只计列表名称列")
    results = [
        _row("日常一", 40),                                            # 列表行 ✓
        _row("限时活动—测试活动", 120),                                # 列表行 ✓
        {"text": "[07:29:38]加载中", "confidence": 0.9,
         "box": (260, 100, 480, 120), "center": (370, 110)},          # 日志面板 x0=260 > 0.45W
        {"text": "用户信息", "confidence": 1.0,
         "box": (40, 100, 160, 120), "center": (100, 110)},           # 左账号栏 x0 < 0.18W
        {"text": "单击获取：今日奖励", "confidence": 1.0,
         "box": (200, 275, 460, 290), "center": (330, 282)},          # 底部状态栏 y 超界
        {"text": "Flash", "confidence": 1.0,
         "box": (200, 8, 260, 28), "center": (230, 18)},              # 顶部标签栏 y 超界
    ]
    sig = scl._list_signature(results, REGION)
    check("只保留列表行", sig == ("日常一", "限时活动—测试活动"), sig)


def _sync_env(scans, *, attempts=None, state_rows='{"XM:限时活动": []}'):
    """搭 sync_checklist 的桩：扫描序列 (results, region) 逐次返回（耗尽后复用最后一个）。"""
    from PIL import Image

    image = Image.new("RGB", (REGION[2], REGION[3]), "white")
    calls = {"click_tab": 0, "scans": 0}
    state = {"scans": list(scans), "last": scans[-1] if scans else ([], REGION)}

    def fake_scan(logger, hwnd=None, **kwargs):
        calls["scans"] += 1
        if state["scans"]:
            state["last"] = state["scans"].pop(0)
        results, region = state["last"]
        return results, image, region

    def fake_click_tab(*_a, **_k):
        calls["click_tab"] += 1
        return True, "已点击标签 Unity"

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
    if attempts is not None:
        step["tab_click_attempts"] = attempts
    patchers = [
        mock.patch.object(scl, "STATE_FILE", state_file),
        mock.patch.object(scl, "_click_tab", side_effect=fake_click_tab),
        mock.patch.object(scl, "_scroll_list_to_top", return_value=True),
        mock.patch.object(scl, "_ocr_scan", side_effect=fake_scan),
        mock.patch.object(scl.time, "sleep"),
        mock.patch.object(scl.pyautogui, "scroll"),
        mock.patch("win32api.SetCursorPos"),
        mock.patch.object(scl.win32gui, "SetForegroundWindow"),
        mock.patch.object(
            scl, "_locate_checkbox",
            side_effect=lambda _shot, box: (
                box[0] + 8, (box[1] + box[3]) // 2, True),
        ),
    ]
    return tmp, state_file, step, image, calls, patchers


def test_scroll_verification_pass():
    print("[8] 滚动复核全链：日常行在前、滚动后出现任务行 → 成功写基线")
    daily_a = [_row("日常一", 40), _row("日常二", 70)]
    daily_b = [_row("日常二", 40), _row("日常三", 70)]
    with_rows = [_row("日常三", 40), _row("☑ 限时活动—测试活动", 120)]
    scans = [
        (daily_a, REGION),
        (daily_b, REGION),
        (with_rows, REGION),
        (with_rows, REGION),
        (with_rows, REGION),
    ]
    tmp, state_file, step, image, calls, patchers = _sync_env(scans)
    for p in patchers:
        p.start()
    try:
        ok, msg = scl.sync_checklist(
            logger=logging.getLogger("test"), flow_key="XM", step=step,
            hwnd=1, stop_check=None,
        )
        saved = json.loads(state_file.read_text(encoding="utf-8"))["XM:限时活动"]
    finally:
        mock.patch.stopall()
        tmp.cleanup()
    check("滚动中找到任务行 → 判成功", ok is True, msg)
    check("消息体现同步成功", "清单已同步" in msg, msg)
    check("只点一次标签（pass 内不再重点）", calls["click_tab"] == 1, calls)
    check("基线写入限时活动行", saved == ["限时活动—测试活动"], saved)


def test_scroll_verification_retry_exhausted():
    print("[9] 整表滚完仍无任务行 → 重试点击耗尽判失败且不写基线")
    daily = [_row("日常一", 40), _row("日常二", 70)]
    scans = [(daily, REGION)]
    tmp, state_file, step, image, calls, patchers = _sync_env(
        scans, attempts=2, state_rows='{"XM:限时活动": ["限时活动—旧活动"]}')
    for p in patchers:
        p.start()
    try:
        ok, msg = scl.sync_checklist(
            logger=logging.getLogger("test"), flow_key="XM", step=step,
            hwnd=1, stop_check=None,
        )
        saved = json.loads(state_file.read_text(encoding="utf-8"))["XM:限时活动"]
    finally:
        mock.patch.stopall()
        tmp.cleanup()
    check("返回 False", ok is False, msg)
    check("失败消息写明滚动整份清单仍未出现", "滚动整份清单后仍未出现" in msg, msg)
    check("按 tab_click_attempts 重试点击 2 次", calls["click_tab"] == 2, calls)
    check("每个 pass 滚到底才重试（每 pass 3 次扫描）", calls["scans"] == 6, calls)
    check("失败不覆盖原基线", saved == ["限时活动—旧活动"], saved)


def _canvas(w=200, h=80):
    from PIL import Image

    return Image.new("RGB", (w, h), "white")


def _draw_checked_box(image, x0, y0, size=14):
    from PIL import ImageDraw

    ImageDraw.Draw(image).rectangle(
        (x0, y0, x0 + size - 1, y0 + size - 1), fill=(20, 110, 200))


def _draw_hollow_box(image, x0, y0, size=14):
    from PIL import ImageDraw

    ImageDraw.Draw(image).rectangle(
        (x0, y0, x0 + size - 1, y0 + size - 1), outline=(110, 110, 110))


def test_locate_checkbox_checked_pixels():
    print("[10] 像素定位：蓝色实心方块 → 已勾选，中心落在方块内")
    image = _canvas()
    # 2026-12-03 实锤几何：OCR 把复选框并入词框，文本左缘≈方块左缘+2
    _draw_checked_box(image, 30, 20, 14)
    located = scl._locate_checkbox(image, (32, 18, 150, 40))
    check("已勾选检出", located is not None and located[2] is True, located)
    if located:
        check("中心 x 落在方块内 (30..43)", 30 <= located[0] <= 43, located)
        check("中心 y 接近行中心 29", abs(located[1] - 29) <= 3, located)


def test_locate_checkbox_hollow_pixels():
    print("[11] 像素定位：深灰描边空心框 → 未勾选，中心落在方框内")
    image = _canvas()
    _draw_hollow_box(image, 30, 22, 14)
    located = scl._locate_checkbox(image, (36, 20, 150, 42))  # 文本在方块右侧
    check("未勾选检出", located is not None and located[2] is False, located)
    if located:
        check("中心 x 落在方框内 (30..43)", 30 <= located[0] <= 43, located)


def test_locate_checkbox_ignores_art_fragments():
    print("[12] 像素定位：立绘蓝色碎片（偏离行中心）不误判成已勾选")
    image = _canvas()
    from PIL import ImageDraw

    # 行文本左侧上方一块 13x22 蓝色碎片（2026-12-02 帧里角色立绘的真实形态）
    ImageDraw.Draw(image).rectangle((5, 2, 17, 23), fill=(30, 110, 200))
    _draw_hollow_box(image, 30, 22, 14)
    located = scl._locate_checkbox(image, (36, 20, 150, 42))  # 行中心 y≈31
    check("碎片不误判成已勾选", located is not None and located[2] is False, located)


def test_static_no_fixed_offset():
    print("[13] 静态：点击坐标来自像素定位，不再用固定窗宽偏移")
    src_sync = inspect.getsource(scl.sync_checklist)
    check("sync 走 _locate_checkbox", "_locate_checkbox" in src_sync)
    check("不再有 3% 窗宽偏移", "0.03" not in src_sync)
    check("点击后复核带重试", "_VERIFY_ATTEMPTS" in src_sync)
    check("定位失败不盲点（暂缓/失败路径）", "未能确认勾选状态" in src_sync)
    src_loc = inspect.getsource(scl._locate_checkbox)
    check("定位器同时识别蓝框与空心框", "blue" in src_loc and "gray" in src_loc)


def main():
    test_ocr_split_repro()
    test_exact_text_still_hits()
    test_topmost_y_wins()
    test_no_match_fails_without_click()
    test_stop_check_aborts()
    test_static_normalized_match()
    test_list_signature_band()
    test_scroll_verification_pass()
    test_scroll_verification_retry_exhausted()
    test_locate_checkbox_checked_pixels()
    test_locate_checkbox_hollow_pixels()
    test_locate_checkbox_ignores_art_fragments()
    test_static_no_fixed_offset()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
