"""清单同步 `_click_tab` 标签匹配归一化回归（2026-11-08；2026-11-29 增复核）。

背景：XM 步骤 6「同步限时活动勾选」2026-11-08 首跑失败「未找到标签页
Unity」——onnxocr v6 把 "Unity" 稳定拆成 "Uni ty"（11-07 10:37 conf 0.78 /
11-08 08:17 conf 0.96 两天取证一致），`_click_tab` 原始子串匹配
`"unity" in "uni ty"` 落空。当帧取证里其余标签全部命中（Flash 1.00 等）。

2026-11-29 #542 增补：XM 2.6.8 登录后 ~11s 点 Unity 被吞（取证截图界面仍停
Flash 页，3 轮 OCR 0 行），`_click_tab` 改为「点击后复核切换真成功（OCR 出现
row_prefix 任务行），失败重试最多 3 次」，返回 (bool, msg)。

断言（mock `_ocr_scan`，点击打桩 `_pyautogui_click_guarded`）：
  1. 实锤复现：OCR 给 "Uni ty" 也能命中并点击（2026-11-08 事故帧坐标），复核通过
  2. 精确文本 "Unity" 仍命中（无回归）
  3. 多个候选取 y 最小（标签栏在窗口顶部，列表正文里的同名串不误点）
  4. 无匹配 → (False, msg) 且不点击
  5. 静态：匹配走 `_norm_text` 归一化（防退回原始子串匹配）+ 复核关键词在源码
  6. 复核 3 次均未见任务行 → 重试耗尽判失败，共点击 3 次
  7. 第 1 次复核失败、第 2 次通过 → 共点击 2 次判成功
  8. stop_check 命中 → (False, "用户停止") 且不点击

跑法：.venv\\Scripts\\python.exe -m pytest tests/suite_script_checklist_tab_20261108.py -q
"""

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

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

# 复核帧里出现的任务行（只有 Unity 标签页才有「限时活动」前缀行）
VERIFY_ROW = {
    "text": "限时活动—测试活动", "confidence": 0.95,
    "center": [400.0, 500.0], "box": [0, 0, 10, 10],
}


def _patch_env(results, verify_results=None, verify_after_miss=0):
    """打桩 _ocr_scan（按 06-robustness 惯例）与点击/睡眠，返回点击记录列表。

    第 1 次 OCR = 标签帧（results）；之后均为复核帧：
    - verify_results 非 None → 恒返回它（测重试耗尽）
    - verify_after_miss=N → 前 N 次复核返回标签帧（无行），之后返回 results + 任务行
    - 其余 → results + [VERIFY_ROW]（复核必过）
    """
    clicks = []
    state = {"scan_no": 0, "verify_no": 0}

    def fake_ocr_scan(logger, hwnd=None, **kwargs):
        state["scan_no"] += 1
        if state["scan_no"] == 1:
            return results, None, (0, 0, 1200, 800)
        state["verify_no"] += 1
        if verify_results is not None:
            return verify_results, None, (0, 0, 1200, 800)
        if state["verify_no"] <= verify_after_miss:
            return results, None, (0, 0, 1200, 800)
        return results + [dict(VERIFY_ROW)], None, (0, 0, 1200, 800)

    def fake_click(x, y, **kwargs):
        clicks.append((x, y))

    scl._ocr_scan = fake_ocr_scan
    ffr._pyautogui_click_guarded = fake_click
    scl.time.sleep = lambda *_a, **_k: None
    return clicks


def test_ocr_split_repro():
    print("[1] 实锤复现：'Uni ty' 命中并按事故帧坐标点击，复核通过")
    clicks = _patch_env(list(ACCIDENT_FRAME_RESULTS))
    ok, msg = scl._click_tab(__import__("logging").getLogger("test"), 1234, "Unity", "限时活动")
    check("匹配成功且复核通过", ok is True, msg)
    check("点击了 Unity 标签位置 (765, 284)", clicks == [(765, 284)], clicks)


def test_exact_text_still_hits():
    print("[2] 精确文本 'Unity' 仍命中（无回归）")
    results = [{"text": "Unity", "confidence": 0.99, "center": [760.0, 280.0], "box": [0, 0, 10, 10]}]
    clicks = _patch_env(results)
    ok, msg = scl._click_tab(__import__("logging").getLogger("test"), 1234, "Unity", "限时活动")
    check("匹配成功", ok is True, msg)
    check("点击 (760, 280)", clicks == [(760, 280)], clicks)


def test_topmost_y_wins():
    print("[3] 多候选取 y 最小（正文里的同名串不误点）")
    results = list(ACCIDENT_FRAME_RESULTS) + [
        {"text": "unity模式说明", "confidence": 0.90, "center": [400.0, 500.0], "box": [0, 0, 10, 10]},
    ]
    clicks = _patch_env(results)
    ok, msg = scl._click_tab(__import__("logging").getLogger("test"), 1234, "Unity", "限时活动")
    check("匹配成功", ok is True, msg)
    check("点了顶部标签 (765, 284) 而非正文 (400, 500)", clicks == [(765, 284)], clicks)


def test_no_match_fails_without_click():
    print("[4] 无匹配 → (False, msg) 且不点击")
    clicks = _patch_env([{"text": "Flash", "confidence": 1.00, "center": [716.0, 283.0], "box": [0, 0, 10, 10]}])
    ok, msg = scl._click_tab(__import__("logging").getLogger("test"), 1234, "Unity", "限时活动")
    check("返回 False", ok is False)
    check("消息含未找到标签页", "未找到标签页" in msg, msg)
    check("没有点击", clicks == [], clicks)


def test_normalized_match_in_source():
    print("[5] 静态：匹配走 _norm_text 归一化 + 复核逻辑在源码（防退化）")
    src = inspect.getsource(scl._click_tab)
    check("实现包含 _norm_text 归一化", "_norm_text" in src)
    check("实现包含点击后复核", "_row_prefix_index" in src and "复核" in src)
    check("实现包含重试上限", "max_attempts" in src)


def test_verify_exhausted_fails():
    print("[6] 复核 4 次均未见任务行 → 重试耗尽判失败")
    frame = list(ACCIDENT_FRAME_RESULTS)
    clicks = _patch_env(frame, verify_results=list(frame))
    ok, msg = scl._click_tab(__import__("logging").getLogger("test"), 1234, "Unity", "限时活动")
    check("返回 False", ok is False, msg)
    check("共点击 4 次", len(clicks) == 4, clicks)
    check("失败消息含切换失败", "仍未切换" in msg, msg)


def test_verify_retry_second_click_passes():
    print("[7] 第 1 次复核失败、第 2 次通过 → 共点击 2 次判成功")
    clicks = _patch_env(list(ACCIDENT_FRAME_RESULTS), verify_after_miss=1)
    ok, msg = scl._click_tab(__import__("logging").getLogger("test"), 1234, "Unity", "限时活动")
    check("返回 True", ok is True, msg)
    check("共点击 2 次", len(clicks) == 2, clicks)


def test_stop_check_aborts():
    print("[8] stop_check 命中 → (False, 用户停止) 且不点击")
    clicks = _patch_env(list(ACCIDENT_FRAME_RESULTS))
    ok, msg = scl._click_tab(
        __import__("logging").getLogger("test"), 1234, "Unity", "限时活动",
        stop_check=lambda: True,
    )
    check("返回 False", ok is False, msg)
    check("消息是用户停止", msg == "用户停止", msg)
    check("没有点击", clicks == [], clicks)


def test_graded_settle_20261130():
    print("[9] 2026-11-30 #556：重试间隔逐次加长 + 步骤级可配置")
    check("默认间隔阶梯 1.5→6→12→18s",
          scl.TAB_CLICK_SETTLE_SECS == (1.5, 6.0, 12.0, 18.0), scl.TAB_CLICK_SETTLE_SECS)
    sig = inspect.signature(scl._click_tab)
    check("默认最多 4 次点击", sig.parameters["max_attempts"].default == 4)
    check("支持 settle_secs 覆盖", "settle_secs" in sig.parameters)
    src = inspect.getsource(scl._click_tab)
    check("区分点击被吞/切错页", "点击疑似被吞" in src and "画面已变化" in src)
    check("截图前后文字签名对比", "before_sig" in src and "after_sig" in src)
    sync_src = inspect.getsource(scl.sync_checklist)
    check("步骤可配 tab_click_attempts", "tab_click_attempts" in sync_src)
    check("步骤可配 tab_settle_secs", "tab_settle_secs" in sync_src)
    # 自定义节奏：每次点击后只等 1 tick，仍能走满 4 次
    frame = list(ACCIDENT_FRAME_RESULTS)
    clicks = _patch_env(frame, verify_results=list(frame))
    ok, msg = scl._click_tab(
        __import__("logging").getLogger("test"), 1234, "Unity", "限时活动",
        settle_secs=(0.25,),
    )
    check("自定义间隔仍 4 次后失败", ok is False and len(clicks) == 4, (ok, clicks))


def main():
    test_ocr_split_repro()
    test_exact_text_still_hits()
    test_topmost_y_wins()
    test_no_match_fails_without_click()
    test_normalized_match_in_source()
    test_verify_exhausted_fails()
    test_verify_retry_second_click_passes()
    test_stop_check_aborts()
    test_graded_settle_20261130()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
