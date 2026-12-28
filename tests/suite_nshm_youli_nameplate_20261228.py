# -*- coding: utf-8 -*-
"""逆水寒游历「右侧角色名牌被当选项」修复回归（2026-12-28 实机事故 #1096/#1097）。

事故现场（data/logs/auto_runner.log 13:08:33~13:09:53）：
  杭州 · 念平安对话停在分支选项「供灯一盏」@ (1250, 475)（窗口比例 0.651, 0.440），
  右侧立绘脚下的角色名牌「凤栖梧」@ (1511, 818)（比例 0.787, 0.757）只有 3 个字、
  正好落进右下按钮区短文本闸门 (x≥0.55, y≥0.70, ≤6 字) → `_find_option` 第 2 档
  把名牌当选项点了 12 次（画面一字不变）→「剧情选项已点 12 次仍没走到结算（防
  无限点选项熔断）」。真选项「供灯一盏」一直在右栏第 4 档兜底里没被选到；同一帧
  连带把「游历一趟」子任务也判失败（#1097）。

修法（两层）：
  A. `_is_character_nameplate`：右半屏（x≥0.70）+ 短文本（≤5 字）+ 紧贴台词行上方
     （台词行 = ≥8 字、x 0.25~0.65、y≥0.55 的长句；读不到台词行时固定带 0.68~0.80）
     的候选在 `_find_option` 第 0 步过滤 → 直接轮到真选项「供灯一盏」。
  B. `_advance_dialogue` 点过选项后若画面文本指纹没变（`_same_frame_texts` 去噪
     单字后比重合度，容忍 OCR 6/7 抖动）→ 该候选记进 `ineffective_options`
     不再回点、换下一个候选；所有候选都不生效时由 STALL_LIMIT 熔断（不原地
     同坐标点 12 次）。

夹具：
  - REAL_FRAME：#1096 实机失败帧 OCR（onnxocr v6 对原图复跑结果，坐标取实图）：
    7 / 杭州 / ：念平安 / 供灯一盏 / 凤栖梧 / 台词 / 回顾；
  - 其余为基于该帧的合成帧（无名牌固定带 / 无台词兜底 / 假候选换点 / 全无效熔断）。

跑法（系统 Python）：
  python tests/suite_nshm_youli_nameplate_20261228.py
"""

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_youli as ny  # noqa: E402

W, H = 1920, 1080
RECT = (0, 0, W, H)
FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _row(text, conf, center, box=None):
    box = box or [center[0] - 80, center[1] - 20, 160, 40]
    return {"text": text, "confidence": conf, "box": list(box), "center": tuple(center)}


# ── #1096 实机失败帧 OCR（onnxocr v6 复跑原图，坐标实图）──────────────────────
OPTION_TEXT = "供灯一盏"
OPTION_CENTER = (1250, 475)     # 真选项（比例 0.651, 0.440）
NAMEPLATE_TEXT = "凤栖梧"
NAMEPLATE_CENTER = (1511, 818)  # 右侧立绘脚下的角色名牌（比例 0.787, 0.757）
DIALOGUE_TEXT = "（半信半疑）只要五百文？那替我供一盏试试。"

REAL_FRAME = [
    _row("7", 0.52, (40, 40)),
    _row("杭州", 1.00, (236, 117)),
    _row("：念平安", 0.97, (294, 173)),
    _row(OPTION_TEXT, 1.00, OPTION_CENTER),
    _row(NAMEPLATE_TEXT, 1.00, NAMEPLATE_CENTER),
    _row(DIALOGUE_TEXT, 1.00, (954, 896)),
    _row("回顾", 1.00, (150, 995)),
]

SETTLE_FRAME = [
    _row("恭喜获得", 0.99, (900, 300)),
    _row("点击空白区域关闭界面", 0.99, (960, 860)),
]

# 假候选「管家」在右栏上方（y=0.30，不在名牌带/按钮区里）→ 第 4 档 y 最小先被选中；
# 点它没反应 → `ineffective_options` 拉黑 → 换真选项「供灯一盏」。
FAKE_FRAME = [
    _row("杭州", 1.00, (236, 117)),
    _row("：念平安", 0.97, (294, 173)),
    _row("管家", 0.99, (1632, 324)),
    _row(OPTION_TEXT, 1.00, OPTION_CENTER),
    _row(DIALOGUE_TEXT, 1.00, (954, 896)),
    _row("回顾", 1.00, (150, 995)),
    _row(NAMEPLATE_TEXT, 1.00, NAMEPLATE_CENTER),
]
FAKE_CENTER = (1632, 324)


class _Logger:
    def __init__(self):
        self.lines = []

    def _log(self, msg, *args):
        self.lines.append(msg % args if args else str(msg))

    info = debug = warning = error = _log


class Harness:
    """把 `_advance_dialogue` 的 IO 全部换掉：OCR 按脚本出帧，点击/按键只记录。"""

    def __init__(self, frames):
        self.frames = list(frames)
        self.index = 0
        self.clicks = []
        self.keys = []
        self._orig = {}

    def _ocr(self, logger, hwnd):
        if not self.frames:
            return []
        frame = self.frames[min(self.index, len(self.frames) - 1)]
        self.index += 1
        return [dict(r) for r in frame]

    def patch(self):
        orig = self._orig
        for name in ("_ocr", "_rect", "_click_screen", "_press_escape", "_press_key",
                     "_sleep", "_beat_heartbeat", "_record_failure"):
            orig[name] = getattr(ny, name)
        ny._ocr = self._ocr
        ny._rect = lambda hwnd: RECT
        ny._click_screen = lambda logger, center: self.clicks.append(
            (round(float(center[0])), round(float(center[1])))) or True
        ny._press_escape = lambda logger: self.keys.append("escape")
        ny._press_key = lambda logger, key: self.keys.append(key) or True
        ny._sleep = lambda seconds, stop_check=None: True
        ny._beat_heartbeat = lambda: None
        ny._record_failure = lambda *a, **k: None
        return self

    def unpatch(self):
        for name, fn in self._orig.items():
            setattr(ny, name, fn)


def _run(frames, fn):
    h = Harness(frames).patch()
    try:
        return fn(h)
    finally:
        h.unpatch()


def _advance(logger, step=None, budget=60.0):
    return ny._advance_dialogue(
        logger, 1, dict(step or {"max_clicks": 40}), None, RECT, time.time() + budget)


# ── [1] 实机失败帧：名牌被几何过滤，直接选到真选项 ───────────────────────────

def test_real_frame_picks_option_not_nameplate():
    print("[1] 实机帧 #1096：_find_option 选「供灯一盏」不选「凤栖梧」")
    opt = ny._find_option(REAL_FRAME, RECT)
    check("取到选项（不是 None）", opt is not None)
    check("挑中的是「供灯一盏」", opt is not None and opt["text"] == OPTION_TEXT,
          None if opt is None else opt["text"])
    check("落点是「供灯一盏」OCR 框中心",
          opt is not None and tuple(opt["center"]) == OPTION_CENTER,
          None if opt is None else opt["center"])
    check("没有挑中右侧角色名牌「凤栖梧」",
          opt is not None and tuple(opt["center"]) != NAMEPLATE_CENTER)

    # 台词行有没有被正确识别（用于动态定名牌带）
    dy = ny._dialogue_line_y(REAL_FRAME, RECT)
    check("识别到台词行 y≈0.830", dy is not None and abs(dy - 0.830) < 0.02, dy)
    check("名牌「凤栖梧」判为立绘角色名牌",
          ny._is_character_nameplate(NAMEPLATE_TEXT, ny._local_frac(NAMEPLATE_CENTER, RECT), dy))
    check("真选项「供灯一盏」不判名牌（y 在带外）",
          not ny._is_character_nameplate(OPTION_TEXT, ny._local_frac(OPTION_CENTER, RECT), dy))


def test_nameplate_filtered_without_dialogue_line():
    print("[1b] 读不到台词行时按固定带 0.68~0.80 兜底，同样不选名牌")
    no_line = [r for r in REAL_FRAME if r["text"] != DIALOGUE_TEXT]
    check("无台词行 → _dialogue_line_y 为 None", ny._dialogue_line_y(no_line, RECT) is None)
    opt = ny._find_option(no_line, RECT)
    check("仍挑中「供灯一盏」", opt is not None and opt["text"] == OPTION_TEXT,
          None if opt is None else opt["text"])
    check("名牌「凤栖梧」仍被固定带过滤",
          ny._is_character_nameplate(
              NAMEPLATE_TEXT, ny._local_frac(NAMEPLATE_CENTER, RECT), None))


def test_existing_behaviors_not_broken():
    print("[1c] 既有选项语义不被名牌闸门误伤")
    # 右下按钮区短文本「作答」（y=0.833，在台词同高，不在名牌带）
    frame = [
        _row("台词一句比较长的对话内容在这里显示", 0.99, (920, 896)),
        _row("上前询问", 0.97, (0.70 * W, 420)),
        _row("作答", 0.97, (0.84 * W, 900)),
    ]
    opt = ny._find_option(frame, RECT)
    check("右下按钮区短文本「作答」仍优先于普通选项",
          opt is not None and opt["text"] == "作答", None if opt is None else opt["text"])
    # 白名单「出示」优先
    frame2 = [
        _row("台词一句比较长的对话内容在这里显示", 0.99, (920, 896)),
        _row("过去和追命打个招呼", 0.97, (0.70 * W, 480)),
        _row("出示", 1.00, (1620, 962)),
    ]
    opt2 = ny._find_option(frame2, RECT)
    check("白名单「出示」优先", opt2 is not None and opt2["text"] == "出示",
          None if opt2 is None else opt2["text"])
    # option_texts 的「跳下去」@ y0.574 不被名牌带误排
    frame3 = [
        _row("台词一句比较长的对话内容在这里显示", 0.99, (920, 896)),
        _row("来都来了", 0.95, (0.80 * W, 400)),
        _row("跳下去", 0.95, (0.80 * W, 620)),
    ]
    opt3 = ny._find_option(frame3, RECT, ["跳下去"])
    check("option_texts「跳下去」(y=0.574) 不被名牌带误排",
          opt3 is not None and opt3["text"] == "跳下去", None if opt3 is None else opt3["text"])
    # 旧普通右栏选项仍能选中
    frame4 = [
        _row("台词一句比较长的对话内容在这里显示", 0.99, (920, 896)),
        _row("要不要听下去", 0.95, (0.85 * W, 520)),
    ]
    opt4 = ny._find_option(frame4, RECT)
    check("普通右栏选项「要不要听下去」仍能命中",
          opt4 is not None and opt4["text"] == "要不要听下去",
          None if opt4 is None else opt4["text"])


def test_frame_same_helper():
    print("[2] `_same_frame_texts`：容忍 OCR 6/7 噪声抖动，台词换句判变化")
    base = [r["text"] for r in REAL_FRAME]
    without_noise = base[1:]  # 少一个噪声单字 "7"
    check("6/7 区域（少噪声单字）→ 判同一画面", ny._same_frame_texts(base, without_noise))
    changed = [t if t != DIALOGUE_TEXT else "（半信半疑）只要五百文？那替我供一盏。" for t in base]
    check("台词换了一句 → 判画面已变", not ny._same_frame_texts(base, changed))


# ── [3] 真机流程复现：点真选项 → 结算成功（不再点名牌）────────────────────────

def test_advance_real_frame_success():
    print("[3] 实机帧流程：停住后点「供灯一盏」→ 结算成功")
    logger = _Logger()
    frames = [REAL_FRAME, REAL_FRAME, SETTLE_FRAME]

    def scenario(h):
        res = _advance(logger)
        return res, list(h.clicks)
    (ok, detail, _res), clicks = _run(frames, scenario)
    check("返回成功（结算提示已关闭）", ok and "结算提示" in detail, detail)
    check("点了「供灯一盏」中心", OPTION_CENTER in clicks, clicks)
    check("从未点过角色名牌「凤栖梧」", NAMEPLATE_CENTER not in clicks, clicks)
    check("原文案选项次数为 1", "选项 1 次" in detail, detail)


def test_advance_blacklists_ineffective_candidate():
    print("[4] 候选点击无变化（非名牌带假候选）→ 拉黑换下一个候选，不原地重复点")
    logger = _Logger()
    # 循环节奏：f1 中心点 → f1 选假「管家」→ f1 主 OCR + 确认 OCR（同帧）判无效
    # → 换选「供灯一盏」→ 结算帧成功
    frames = [FAKE_FRAME, FAKE_FRAME, FAKE_FRAME, FAKE_FRAME, SETTLE_FRAME]

    def scenario(h):
        res = _advance(logger)
        return res, list(h.clicks)
    (ok, detail, _res), clicks = _run(frames, scenario)
    check("最终走到结算成功", ok and "结算提示" in detail, detail)
    check("假候选「管家」只被点 1 次（不原地点 12 次）", clicks.count(FAKE_CENTER) == 1, clicks)
    check("随后换点了真选项「供灯一盏」", clicks.count(OPTION_CENTER) == 1, clicks)
    check("选项计数 2 次（含一次无效试错）", "选项 2 次" in detail, detail)
    check("日志写明「候选不生效」", any("不再回点" in s for s in logger.lines), logger.lines)


def test_advance_all_candidates_ineffective_breaker():
    print("[5] 所有候选点了都没变化 → STALL_LIMIT 熔断，不原地同坐标点 12 次")
    logger = _Logger()
    only_fake = [r for r in FAKE_FRAME if r["text"] != OPTION_TEXT]
    frames = [only_fake] * 8

    def scenario(h):
        res = _advance(logger)
        return res, list(h.clicks)
    (ok, detail, _res), clicks = _run(frames, scenario)
    check("如实失败（不假成功）", not ok, detail)
    check("失败文案是画面连续无变化 / 找不到选项",
          ("找不到选项" in detail) or ("画面连续" in detail), detail)
    check("假候选只被点 1 次（不反复点同一坐标）", clicks.count(FAKE_CENTER) == 1, clicks)
    check("没有触发「防无限点选项熔断 12 次」文案",
          "剧情选项已点 12 次" not in detail, detail)


def main():
    test_real_frame_picks_option_not_nameplate()
    test_nameplate_filtered_without_dialogue_line()
    test_existing_behaviors_not_broken()
    test_frame_same_helper()
    test_advance_real_frame_success()
    test_advance_blacklists_ineffective_candidate()
    test_advance_all_candidates_ineffective_breaker()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
