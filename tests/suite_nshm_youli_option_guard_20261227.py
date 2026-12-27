# -*- coding: utf-8 -*-
"""逆水寒游历剧情「选项识别 + 点错页面立即熔断」（2026-12-27 实机事故 #1075）。

事故现场（data/logs/auto_runner.log 17:33:17~17:36:09）：
  剧情推进到「出示物品」交付页（标题「出示物品」/ 1.7亿 / 378.9万 / 2000/2000 /
  「赔偿2000交子给樊掌柜」/ 按钮「出示」）。旧 `_find_option` 兜底是「x ≥ 0.55 的
  最上面一条 OCR 文本」，不排除货币/数值、也不排除顶部资源栏 → 把右上角铜钱余额
  「378.9万」@ (1773,55) 当选项 4 点掉，打开「纹玉寄售」面板（OCR 47~53 个文本
  区域），`_advance_dialogue` 没有页面归属校验，在寄售页中央盲点 120 次才熔断。

修法（A + B）：
  A1. `_find_option` 过滤：纯数值/货币文本（378.9万 / 1.7亿 / 2000/2000 / 39）与
      顶部资源栏（y < OPTION_Y_MIN_FRAC）一律不认；
  B.  `_find_option` 优先级：短按钮白名单（出示…）> 右下角按钮区短按钮 >
      option_texts（只作补充）> 旧右栏兜底；
  A2. `_advance_dialogue` 点过选项后做页面归属校验：命中交易/商城 UI 专属词或
      OCR 区域数 ≥ 30（正常剧情帧 5~9 个）→ 立即判失败并拿当帧取证，不盲点。
  C.  停在寄售/交易页兑底（用户 2026-12-27 口径「停在寄售/交易页就按 ESC 回退」）：
      `_is_consign_page`（寄售专属词 ≥2）→ `_advance_dialogue` 先按 ESC 回退（上限
      `CONSIGN_ESC_LIMIT=3`），退回剧情/出示物品就继续；退不掉才熔断判失败并拿当帧
      取证。其它非剧情页（中性 30+ 区域页面等）仍立即熔断。

夹具：
  - SHOW_ITEM_FRAME：data/artifacts/flow_failures/20261227_173615_NSHM_DAILY_
    游历后回看板_ocr.jpg / #1077 实机失败帧 OCR 7 项（坐标取 DB 落库原值）；
  - CONSIGNMENT_TEXTS：#1075 实机失败帧落库 OCR 前 20 条（寄售页）；
  - 其余为基于上述实帧的合成帧（顶部资源栏 / 纯数值 / 普通选项 / 32 项中性页面）。

跑法（系统 Python；本机 .venv 损坏）：
  python tests/suite_nshm_youli_option_guard_20261227.py
"""

import sys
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


def _rows(spec):
    """(text, conf, box(窗口局部), center(屏幕绝对)) → 模块 OCR 结果结构。"""
    return [
        {"text": t, "confidence": c, "box": list(b), "center": tuple(p)}
        for t, c, b, p in spec
    ]


def _row(text, conf, center, box=None):
    box = box or [center[0] - 80, center[1] - 20, 160, 40]
    return {"text": text, "confidence": conf, "box": list(box), "center": tuple(center)}


# ── 2026-12-27 17:36:15 实机失败帧 #1077（onnxocr v6 全量 7 项，坐标 DB 原值）──
SHOW_ITEM_FRAME = _rows([
    ("4", 0.61, (20, 30, 70, 80), (102, 58)),
    ("出示物品", 1.00, (180, 25, 350, 80), (261, 57)),
    ("1.7亿", 0.99, (1540, 25, 1660, 80), (1596, 56)),
    ("378.9万", 1.00, (1710, 25, 1860, 80), (1773, 55)),
    ("2000/2000", 1.00, (1530, 810, 1700, 860), (1613, 838)),
    ("赔偿2000交子给樊掌柜", 1.00, (1470, 870, 1780, 920), (1613, 895)),
    ("出示", 1.00, (1565, 945, 1680, 990), (1620, 962)),
])
BTN_CENTER = (1620, 962)
CURRENCY_CENTER = (1773, 55)

# ── 2026-12-27 17:36:09 实机失败帧 #1075 落库 OCR 前 20 条（寄售页）───────────
CONSIGNMENT_TEXTS = [
    "安可", "378.9万", "21.3万", "39", "1", "2", "寄售汇率", "我的寄售", "X",
    "纹玉寄售", "纹玉购买", "数据实时刷新中", "汇率设置", "当前最低汇率377", "X",
    "O", "376", "十", "汇率（纹玉/铜钱）", "剩余纹玉",
]


def _consignment_frame():
    """#1075 落库 20 条文本铺到整屏（坐标只需可定位，漂移判据看词与区域数）。"""
    out = []
    for i, t in enumerate(CONSIGNMENT_TEXTS):
        col, row = i % 4, i // 4
        out.append(_row(t, 0.98, (120 + col * 460, 90 + row * 150)))
    return out


SHOP_WORDS = ("寄售汇率", "我的寄售", "纹玉寄售", "汇率设置")


def _story_frame(option_text="乖乖赔钱", option_center=None, extra=()):
    """剧情页合成帧：正文 + 右上角货币（与实机同形）+ 右侧普通选项。"""
    oc = option_center or (int(W * 0.70), int(H * 0.50))
    rows = [
        _row("樊楼醇醪", 0.98, (316, 174)),
        _row("你在汴京城内闲逛，忽然看到樊楼里有一个熟悉的身影", 0.99, (920, 896)),
        _row("1.7亿", 0.99, (1596, 56)),
        _row("378.9万", 1.00, CURRENCY_CENTER),
    ]
    if option_text:
        rows.append(_row(option_text, 0.96, oc))
    rows.extend(extra)
    return rows


SETTLE_FRAME = [
    _row("恭喜获得", 0.99, (900, 300)),
    _row("点击空白区域关闭界面", 0.99, (960, 860)),
]

YOULI_FRAME = [
    _row(t, 0.95, (200 + (i % 3) * 500, 150 + (i // 3) * 120))
    for i, t in enumerate([
        "游历", "风雅宋", "离线交互", "玩法补领", "前往航海", "行囊设置",
        "奖励领取", "游历收益", "绝品食物积攒", "直接领奖", "小镇",
    ])
]

NEUTRAL_32_FRAME = [
    _row(f"项目{i}", 0.95, (120 + (i % 4) * 440, 100 + (i // 4) * 110))
    for i in range(32)
]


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
    import time

    return ny._advance_dialogue(
        logger, 1, dict(step or {"max_clicks": 40}), None, RECT, time.time() + budget)


# ── [1] 实机失败帧：选项识别不再挑中右上角余额 ───────────────────────────────

def test_real_failure_frame_option():
    print("[1] 实机失败帧 #1077：_find_option 挑「出示」不挑「378.9万」")
    opt = ny._find_option(SHOW_ITEM_FRAME, RECT)
    check("实机帧取到选项（不是 None）", opt is not None)
    check("挑中的是「出示」按钮", opt is not None and opt["text"] == "出示",
          None if opt is None else opt["text"])
    check("点击落点是「出示」OCR 框中心 (1620,962)",
          opt is not None and tuple(opt["center"]) == BTN_CENTER,
          None if opt is None else opt["center"])
    check("右上角货币「378.9万」不再被当成选项",
          opt is not None and tuple(opt["center"]) != CURRENCY_CENTER)


# ── [2] 数值 / 货币 / 顶部资源栏过滤（A1）────────────────────────────────────

def test_numeric_and_top_hud_filtered():
    print("[2] A1 过滤：纯数值/货币、顶部资源栏不当选项")
    top_only = [_row("1.7亿", 0.99, (1596, 56)), _row("378.9万", 1.00, (1773, 55))]
    check("顶部两个货币余额 → 一个都不认", ny._find_option(top_only, RECT) is None,
          ny._find_option(top_only, RECT))
    mid_numeric = [
        _row("2000/2000", 1.00, (1613, 838)),
        _row("39", 1.00, (1700, 500)),
        _row("376", 0.99, (1650, 620)),
    ]
    check("中右部的纯数值/比例（2000/2000、39、376）→ 不认",
          ny._find_option(mid_numeric, RECT) is None,
          ny._find_option(mid_numeric, RECT))
    top_text = [_row("活动公告", 0.98, (1760, 50))]
    check("顶部资源栏的非数值文字（y=50）→ 不认",
          ny._find_option(top_text, RECT) is None)
    normal = _story_frame("要不要听下去", (int(W * 0.85), 520))
    opt = ny._find_option(normal, RECT)
    check("普通右栏选项仍能命中", opt is not None and opt["text"] == "要不要听下去",
          None if opt is None else opt["text"])


# ── [3] 选项优先级（B）：短按钮白名单 / 右下角按钮区 / option_texts 补充 ──────

def test_option_priority():
    print("[3] B 优先级：白名单 > 右下按钮区 > option_texts > 右栏兜底")
    # 3a. 普通长选项 vs 右下「出示」→ 出示优先
    frame = _story_frame("过去和追命打个招呼", (int(W * 0.70), 480), extra=[
        _row("赔偿2000交子给樊掌柜", 1.0, (1613, 895)),
        _row("出示", 1.0, BTN_CENTER),
    ])
    opt = ny._find_option(frame, RECT)
    check("右下短按钮「出示」优先于普通长选项",
          opt is not None and opt["text"] == "出示", None if opt is None else opt["text"])

    # 3b. 白名单短词（不在右下按钮区，在中右）也优先于普通选项
    frame = _story_frame("上前询问", (int(W * 0.85), 420), extra=[
        _row("提交", 0.98, (int(W * 0.80), 600)),
    ])
    opt = ny._find_option(frame, RECT)
    check("短按钮白名单「提交」优先于普通选项",
          opt is not None and opt["text"] == "提交", None if opt is None else opt["text"])

    # 3c. 右下说明句（11 字）不算按钮，仍认短按钮「出示」
    frame = [
        _row("2000/2000", 1.0, (1613, 838)),
        _row("赔偿2000交子给樊掌柜", 1.0, (1613, 895)),
        _row("出示", 1.0, BTN_CENTER),
    ]
    opt = ny._find_option(frame, RECT)
    check("右下长说明句不当按钮（取「出示」）",
          opt is not None and opt["text"] == "出示", None if opt is None else opt["text"])

    # 3d. 右下角按钮区的短文本（不在白名单）优先于上方普通选项
    frame = _story_frame("上前询问", (int(W * 0.70), 420), extra=[
        _row("作答", 0.97, (int(W * 0.84), 900)),
    ])
    opt = ny._find_option(frame, RECT)
    check("右下按钮区短按钮「作答」优先于普通选项",
          opt is not None and opt["text"] == "作答", None if opt is None else opt["text"])

    # 3e. option_texts 只作补充：普通文本选项按配置命中
    frame = _story_frame(None, extra=[_row("来都来了", 0.95, (int(W * 0.80), 400))])
    check("未配 option_texts 时按右栏兜底命中「来都来了」",
          (ny._find_option(frame, RECT) or {}).get("text") == "来都来了")
    check("配了 option_texts 且屏上没有该文本 → 不退回通用兜底",
          ny._find_option(frame, RECT, ["跳下去"]) is None)
    frame2 = _story_frame("来都来了", (int(W * 0.80), 400), extra=[
        _row("跳下去", 0.95, (int(W * 0.80), 620)),
    ])
    opt = ny._find_option(frame2, RECT, ["跳下去"])
    check("配了 option_texts 时按配置命中「跳下去」",
          opt is not None and opt["text"] == "跳下去", None if opt is None else opt["text"])


# ── [4] 点过选项后页面漂移 → 立即熔断并拿当帧取证（A2）──────────────────────

def test_drift_to_consignment_real_frame():
    print("[4] 点过选项后漂到寄售页（#1075 实机 OCR 文本）→ 立刻失败不盲点")
    consign = _consignment_frame()
    logger = _Logger()
    clicks = []
    frames = [_story_frame(), _story_frame(), consign]

    def scenario(h):
        res = _advance(logger)
        clicks.extend(h.clicks)
        return res
    ok, detail, results = _run(frames, scenario)
    check("返回失败", not ok, detail)
    check("文案点名「非剧情页」", "非剧情页" in detail, detail)
    check("文案点名点过的选项「乖乖赔钱」", "乖乖赔钱" in detail, detail)
    check("文案点名寄售界面词", any(w in detail for w in SHOP_WORDS), detail)
    check("返回的取证帧就是寄售页当帧", results and any(
        r["text"] == "寄售汇率" for r in results), results[:3])
    check("只点了 1 次选项 + 1 次中央，没有继续盲点", len(clicks) == 2, clicks)
    check("点选项落在「乖乖赔钱」位置，不是右上角余额",
          len(clicks) >= 2 and clicks[1] != CURRENCY_CENTER, clicks)


def test_drift_by_region_count_only():
    print("[4b] 无界面词、但 OCR 区域数 ≥30（中性页面）→ 同样立刻失败")
    logger = _Logger()
    clicks = []
    frames = [_story_frame(), _story_frame(), NEUTRAL_32_FRAME]

    def scenario(h):
        res = _advance(logger)
        clicks.extend(h.clicks)
        return res
    ok, detail, results = _run(frames, scenario)
    check("返回失败", not ok, detail)
    check("文案写明 OCR 文本区域数 ≥30",
          "OCR 文本区域 32 个" in detail and "非剧情页" in detail, detail)
    check("没有继续盲点（总点击 2 次）", len(clicks) == 2, clicks)


def test_normal_story_and_youli_not_false_positive():
    print("[4c] 正常剧情继续 / 回到游历页：不误报漂移")
    logger = _Logger()
    frames = [_story_frame(), _story_frame(), [_row("樊掌柜：多谢少侠", 0.98, (800, 500))],
              SETTLE_FRAME]

    def scenario(h):
        return _advance(logger)
    ok, detail, _res = _run(frames, scenario)
    check("选项后仍是低区域数剧情帧 → 继续推进到结算",
          ok and "结算提示" in detail, detail)

    logger2 = _Logger()
    frames2 = [_story_frame(), _story_frame(), YOULI_FRAME]
    ok2, detail2, _res2 = _run(frames2, lambda h: _advance(logger2))
    check("选项后回到游历页 → 正常收手",
          ok2 and "已回游历页" in detail2, detail2)


def test_show_item_after_option_not_flagged():
    print("[4d] 选项后出现「出示物品」交付页：不被漂移判据误杀，正常点「出示」")
    logger = _Logger()
    clicks = []
    frames = [_story_frame(), _story_frame(), SHOW_ITEM_FRAME, SETTLE_FRAME]

    def scenario(h):
        res = _advance(logger)
        clicks.extend(h.clicks)
        return res
    ok, detail, _res = _run(frames, scenario)
    check("点过选项 → 出示物品 → 结算：成功收手",
          ok and "结算提示" in detail, detail)
    check("中途点了「出示」按钮中心", BTN_CENTER in clicks, clicks)
    check("没有点过右上角货币", CURRENCY_CENTER not in clicks, clicks)


def test_is_consign_page_and_classify():
    print("[5] 寄售/交易页判据 + classify_page")
    consign = _consignment_frame()
    check("#1075 实机寄售帧 → _is_consign_page", ny._is_consign_page(consign))
    check("classify_page → consign",
          ny.classify_page(consign) == "consign", ny.classify_page(consign))
    check("page_label 中文是「寄售/交易页」", ny.page_label(consign) == "寄售/交易页")
    check("剧情帧不判寄售页", not ny._is_consign_page(_story_frame()))
    check("出示物品帧不判寄售页", not ny._is_consign_page(SHOW_ITEM_FRAME))
    check("游历页不判寄售页", not ny._is_consign_page(YOULI_FRAME))
    check("只有单个「寄售」词不判（防误伤）",
          not ny._is_consign_page([_row("寄售", 0.98, (900, 300))]))


def test_consign_esc_recovers_to_show_item():
    print("[5b] 停在寄售页 → 按 ESC 回退 → 出示物品 → 点「出示」→ 结算（回退成功）")
    logger = _Logger()
    consign = _consignment_frame()
    frames = [_story_frame(), _story_frame(), consign, SHOW_ITEM_FRAME, SETTLE_FRAME]

    def scenario(h):
        res = _advance(logger)
        return res, list(h.clicks), list(h.keys)
    (ok, detail, _res), clicks, keys = _run(frames, scenario)
    check("按 ESC 退出寄售后继续把游历做完（结算提示已关闭）",
          ok and "结算提示" in detail, detail)
    check("只按了 1 次 ESC 就退出寄售页", keys.count("escape") == 1, keys)
    check("退出后点的是「出示」按钮中心", BTN_CENTER in clicks, clicks)
    check("没有点过右上角余额", CURRENCY_CENTER not in clicks, clicks)


def test_consign_esc_recovers_without_prior_option():
    print("[5c] 还没点过选项就停在寄售页 → 同样按 ESC 回退（不要求 option_clicks>0）")
    logger = _Logger()
    consign = _consignment_frame()
    frames = [consign, SETTLE_FRAME]

    def scenario(h):
        res = _advance(logger)
        return res, list(h.keys), list(h.clicks)
    (ok, detail, _res), keys, clicks = _run(frames, scenario)
    check("ESC 回退后看到结算提示，正常收手", ok and "结算提示" in detail, detail)
    check("按了 1 次 ESC", keys.count("escape") == 1, keys)


def test_consign_esc_limit_breaker():
    print("[5d] 寄售页 ESC 退不掉 → 有上限熔断（不无限按 ESC、不盲点）")
    logger = _Logger()
    consign = _consignment_frame()

    def scenario(h):
        res = _advance(logger)
        return res, list(h.keys), list(h.clicks)
    (ok, detail, results), keys, clicks = _run([consign], scenario)
    check("ESC 到上限后如实失败", not ok, detail)
    check("失败文案点名寄售/交易页 + ESC 次数",
          "寄售/交易页" in detail and f"按 ESC {ny.CONSIGN_ESC_LIMIT} 次" in detail, detail)
    check("ESC 次数 = CONSIGN_ESC_LIMIT（有熔断）",
          keys.count("escape") == ny.CONSIGN_ESC_LIMIT, keys)
    check("全程没有盲点（0 次点击）", clicks == [], clicks)
    check("返回的取证帧就是寄售页当帧",
          results and any(r["text"] == "寄售汇率" for r in results))


def test_wait_page_consign_esc_fallback():
    print("[5e] _wait_page 等页途中停在寄售页 → 先按 ESC 回退再接着等")
    logger = _Logger()
    consign = _consignment_frame()
    frames = [consign, YOULI_FRAME]

    def scenario(h):
        ok, _res = ny._wait_page(logger, 1, ny._is_youli_page, None, 5.0, what="游历页")
        return ok, list(h.keys)
    ok, keys = _run(frames, scenario)
    check("ESC 回退后等到游历页", ok is True, ok)
    check("等页途中按了 1 次 ESC", keys.count("escape") == 1, keys)


def main():
    test_real_failure_frame_option()
    test_numeric_and_top_hud_filtered()
    test_option_priority()
    test_drift_to_consignment_real_frame()
    test_drift_by_region_count_only()
    test_normal_story_and_youli_not_false_positive()
    test_show_item_after_option_not_flagged()
    test_is_consign_page_and_classify()
    test_consign_esc_recovers_to_show_item()
    test_consign_esc_recovers_without_prior_option()
    test_consign_esc_limit_breaker()
    test_wait_page_consign_esc_fallback()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
