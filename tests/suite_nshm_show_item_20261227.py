# -*- coding: utf-8 -*-
"""逆水寒游历剧情「出示物品」交付界面（2026-12-27 实机事故 #1075~#1079）。

事故现场（data/logs/auto_runner.log 17:33:17~17:36:38）：
游历事件对话选项依次点了「过去和追命打个招呼」→「顺势和追命比试一下」→
「乖乖赔钱」后，游戏弹出「出示物品」界面（左上标题 + 右下道具 2000/2000 +
「赔偿2000交子给樊掌柜」+ 金色「出示」按钮）。旧代码：
  - `_advance_dialogue` 只认结算浮层/游历页/右侧选项列 → 中央连点推不动（这屏不吃
    中央点击，也不吃 ESC）；画面停住后 `_find_option` 把右上角货币 HUD「378.9万」
    误当对话选项点掉 → 打开「纹玉寄售」面板 → 连点 120 次熔断（#1075/#1076）；
  - 之后 `_recover_to_main_world` ESC 2 次：第一下关掉寄售面板露出「出示物品」，
    第二下 ESC 无效 → 「ESC 2 次画面未变化（仍不在主世界）」（#1077）；
  - 这一屏还留在场上，战令前置检查（#1078）与回赞定位主世界（#1079）一起失败，
    整条逆水寒链路全挂。
修法：识别「标题 出示物品 AND 整串按钮 出示」→ 点 OCR 框中心的「出示」：
  - `_advance_dialogue` 里拦在「停住找选项」之前，点完继续推进剧情；
  - `_recover_to_main_world` 的未知页面兜底里点「出示」后重新判页，不再停手。

夹具（实机失败帧 OCR，1920x1080，onnxocr v6 共 7 项）：
  data/artifacts/flow_failures/20261227_173615_NSHM_DAILY_游历后回看板_ocr.jpg
  文本：出示物品 / 1.7亿 / 378.9万 / 2000/2000 / 赔偿2000交子给樊掌柜 / 出示 / N

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_show_item_20261227.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_like_back as lb  # noqa: E402
from game_auto.runtime import nshm_youli as ny  # noqa: E402

W, H = 1920, 1080
RECT = (0, 0, W, H)
FAILURES = []
BTN_CENTER = (1632, 980)     # 金色「出示」按钮文字框中心（窗口绝对像素）
CURRENCY_TOP_RIGHT = (1760, 50)   # 右上角货币 HUD「378.9万」——绝不能点它


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


# ── 2026-12-27 17:36:15 实机失败帧 OCR（onnxocr v6 全量 7 项）────────────────
# (text, conf, box(窗口局部), center(屏幕绝对))
SHOW_ITEM_FRAME = [
    ("出示物品", 1.0, (150, 20, 350, 75), (247, 55)),
    ("1.7亿", 0.99, (1470, 20, 1590, 75), (1530, 50)),
    ("378.9万", 1.0, (1690, 20, 1830, 75), CURRENCY_TOP_RIGHT),
    ("2000/2000", 1.0, (1500, 770, 1680, 815), (1590, 792)),
    ("赔偿2000交子给樊掌柜", 1.0, (1450, 860, 1780, 900), (1615, 880)),
    ("出示", 1.0, (1570, 955, 1695, 1005), BTN_CENTER),
    ("N", 0.97, (8, 0, 24, 22), (16, 11)),
]


def _rows(spec, conf_override=None):
    """(text, conf, box, center) → 模块 OCR 结果结构。"""
    return [
        {"text": t, "confidence": (conf_override if conf_override is not None else c),
         "box": list(b), "center": tuple(p)}
        for t, c, b, p in spec
    ]


def _frame(texts):
    """快速构造合成帧（沿用 suite_nshm_activity_popup_20261227 的实机文字清单）。"""
    return [
        {"text": t, "confidence": 0.95, "box": [0, i * 30, 200, 28],
         "center": (W // 2, 60 + i * 30)}
        for i, t in enumerate(texts)
    ]


YOULI_TEXTS = [
    "游历", "风雅宋", "离线交互", "玩法补领", "前往航海", "行囊设置",
    "奖励领取", "游历收益", "绝品食物积攒", "直接领奖", "小镇",
]
QINGYASHU_TEXTS = [
    "青崖书", "殊途同归", "本周风云宝箱", "风云令", "秘境宝库", "活力",
    "当前活力", "段位", "推荐", "探索", "游历", "身份", "创意工坊", "副本",
    "日课点进度", "周课点进度", "探域寻珍",
]
MAIN_TEXTS = ["跳跃", "空格", "冲刺", "左Shift", "上马", "承影", "日课"]
SETTLE_TEXTS = ["恭喜获得", "点击空白区域关闭界面"]
DIALOGUE_TEXTS = ["樊掌柜：多谢少侠仗义疏财", "点击继续"]
SHOP_PANEL_TEXTS = ["纹玉寄售", "寄售汇率", "我的寄售", "纹玉购买", "寄售记录"]


class _Logger:
    def __init__(self):
        self.lines = []

    def _log(self, msg, *args):
        self.lines.append(msg % args if args else str(msg))

    info = debug = warning = error = _log


# ── [1] 实机失败帧：判成出示物品界面 + 不误伤别的页 ─────────────────────────

def test_real_failure_frame():
    print("[1] 实机失败帧判据（#1077 帧 OCR 7 项）")
    rows = _rows(SHOW_ITEM_FRAME)
    check("实机帧 → _is_show_item_page=True", ny._is_show_item_page(rows))
    check("实机帧 → classify_page=show_item",
          ny.classify_page(rows) == "show_item", ny.classify_page(rows))
    check("page_label 中文是「出示物品界面」", ny.page_label(rows) == "出示物品界面")
    btn = ny._show_item_button(rows)
    check("按钮取到的是「出示」自己的 OCR 框中心",
          btn is not None and tuple(btn["center"]) == BTN_CENTER,
          None if btn is None else btn.get("center"))
    check("按钮不是标题「出示物品」、不是说明行",
          btn is not None and btn["text"] == "出示", None if btn is None else btn["text"])

    # 没有这屏的页面不得误判
    for name, texts in (("游历页", YOULI_TEXTS), ("青崖书", QINGYASHU_TEXTS),
                        ("主世界", MAIN_TEXTS), ("对话", DIALOGUE_TEXTS),
                        ("寄售面板", SHOP_PANEL_TEXTS)):
        check(f"{name} → 不判出示物品界面", not ny._is_show_item_page(_frame(texts)))


def test_threshold():
    print("[2] 判据阈值：标题 + 整串按钮双证据，缺一不认")
    check("只有标题「出示物品」→ 不认",
          not ny._is_show_item_page(_frame(["出示物品", "1.7亿", "378.9万"])))
    check("只有按钮「出示」→ 不认",
          not ny._is_show_item_page(_frame(["出示", "赔偿2000交子给樊掌柜"])))
    check("标题 + 说明行（无独立按钮）→ 不认",
          not ny._is_show_item_page(_frame(["出示物品", "赔偿2000交子给樊掌柜", "2000/2000"])))
    check("标题里的「出示」不能当按钮", ny._show_item_button(_frame(["出示物品"])) is None)
    check("「请出示证件」这类长串不算按钮",
          ny._show_item_button(_frame(["请出示证件"])) is None)
    low = _rows([r for r in SHOW_ITEM_FRAME if r[0] != "出示"]) + [
        {"text": "出示", "confidence": 0.3, "box": [1570, 955, 1695, 1005],
         "center": BTN_CENTER},
    ]
    check("按钮置信度 <0.5 不算证据", not ny._is_show_item_page(low))
    # 领奖浮层/活动弹窗不被抢走
    check("领奖浮层仍判 reward_popup",
          ny.classify_page(_frame(SETTLE_TEXTS)) == "reward_popup")


def test_classify_order_compat():
    print("[2b] 兼容：既有页面判据未被动过")
    check("鸟瞰游历页仍判 youli", ny.classify_page(_frame(YOULI_TEXTS)) == "youli")
    check("青崖书仍判 qingyashu", ny.classify_page(_frame(QINGYASHU_TEXTS)) == "qingyashu")
    check("主世界仍判 main_world", ny.classify_page(_frame(MAIN_TEXTS)) == "main_world")
    check("PAGE_LABELS 新增 show_item", ny.PAGE_LABELS.get("show_item") == "出示物品界面")
    src = (PROJECT_ROOT / "src/game_auto/runtime/nshm_youli.py").read_text(encoding="utf-8")
    check("classify_page 把 show_item 排在青崖书之前",
          src.index('return "show_item"') < src.index('return "qingyashu"'))


# ── [3] _advance_dialogue：停住后先认出示物品、点「出示」，不再误点 HUD ──────

def test_advance_dialogue_clicks_show_item():
    print("[3] _advance_dialogue：认出「出示物品」→ 点 OCR 框中心「出示」→ 继续推进到结算")
    logger = _Logger()
    rows = _rows(SHOW_ITEM_FRAME)
    settle = _frame(SETTLE_TEXTS)
    st = {"presented": False, "clicks": [], "first_clicks": []}

    def fake_ocr(lg, hw):
        if st["presented"]:
            return list(settle)
        return list(rows)

    def fake_click(lg, center):
        st["clicks"].append((round(center[0]), round(center[1])))
        if abs(center[0] - BTN_CENTER[0]) <= 2 and abs(center[1] - BTN_CENTER[1]) <= 2:
            st["first_clicks"].append(st["clicks"][-1])
            st["presented"] = True
        return True

    orig = (ny._ocr, ny._click_screen, ny._sleep, ny._stopped, ny._rect)
    ny._ocr = fake_ocr
    ny._click_screen = fake_click
    ny._sleep = lambda sec, stop_check=None: True
    ny._stopped = lambda stop_check=None: False
    ny._rect = lambda hw: RECT
    try:
        ok, detail, _res = ny._advance_dialogue(
            logger, 1, {"max_clicks": 10}, None, RECT, __import__("time").time() + 60)
    finally:
        ny._ocr, ny._click_screen, ny._sleep, ny._stopped, ny._rect = orig

    text = "\n".join(logger.lines)
    check("点掉「出示」后走到结算（成功收手）", ok is True and "结算提示" in detail, detail)
    check("点击落在「出示」按钮中心", len(st["first_clicks"]) >= 1 and
          st["first_clicks"][0][0] == BTN_CENTER[0] and st["first_clicks"][0][1] == BTN_CENTER[1],
          st["first_clicks"])
    check("第一下就是点「出示」（没有先点屏幕中央空耗时）",
          st["clicks"] and st["clicks"][0][0] == BTN_CENTER[0]
          and st["clicks"][0][1] == BTN_CENTER[1], st["clicks"][:3])
    check("全程没有点过右上角货币 HUD「378.9万」",
          not any(abs(c[0] - CURRENCY_TOP_RIGHT[0]) <= 5 and abs(c[1] - CURRENCY_TOP_RIGHT[1]) <= 5
                  for c in st["clicks"]), st["clicks"])
    check("日志留痕「出示物品」界面 + 点「出示」",
          "「出示物品」界面" in text and "点「出示」" in text, text)


def test_advance_dialogue_show_item_click_limit():
    print("[3b] _advance_dialogue：点「出示」有上限（点不动不无限点）")
    logger = _Logger()
    rows = _rows(SHOW_ITEM_FRAME)
    clicks = []

    orig = (ny._ocr, ny._click_screen, ny._sleep, ny._stopped, ny._rect)
    ny._ocr = lambda lg, hw: list(rows)     # 点了也不离开这一屏
    ny._click_screen = lambda lg, center: clicks.append(
        (round(center[0]), round(center[1]))) or True
    ny._sleep = lambda sec, stop_check=None: True
    ny._stopped = lambda stop_check=None: False
    ny._rect = lambda hw: RECT
    try:
        ok, detail, _res = ny._advance_dialogue(
            logger, 1, {"max_clicks": 50}, None, RECT, __import__("time").time() + 60)
    finally:
        ny._ocr, ny._click_screen, ny._sleep, ny._stopped, ny._rect = orig

    check("点不掉如实失败（不拿中央连点/选项硬耗）", ok is False, detail)
    check("失败文案点名「出示物品」界面 + 点了 3 次",
          "「出示物品」界面已点" in detail and f"{ny.SHOW_ITEM_CLICK_LIMIT} 次" in detail, detail)
    check("点击次数 = SHOW_ITEM_CLICK_LIMIT（有熔断）",
          len(clicks) == ny.SHOW_ITEM_CLICK_LIMIT, clicks)
    check("所有点击都落在「出示」按钮中心（不点 HUD）",
          all(c == list(BTN_CENTER) or (c[0] == BTN_CENTER[0] and c[1] == BTN_CENTER[1])
              for c in clicks), clicks)


def test_advance_dialogue_source_order():
    print("[3c] 顺序锚点：出示物品处理排在「停住找选项」之前")
    src = (PROJECT_ROOT / "src/game_auto/runtime/nshm_youli.py").read_text(encoding="utf-8")
    body = src.split("def _advance_dialogue(")[1].split("\ndef ")[0]
    step_body = src.split("def _step_show_item_in_dialogue(")[1].split("\ndef ")[0]
    check("_advance_dialogue 调用了 _is_show_item_page / _step_show_item_in_dialogue",
          "_is_show_item_page(" in body and "_step_show_item_in_dialogue(" in body)
    check("_step_show_item_in_dialogue 用 _show_item_button 定位按钮",
          "_show_item_button(" in step_body)
    check("出示物品在 _find_option 之前处理（不会再把 HUD 当选项点掉）",
          body.index("_is_show_item_page(") < body.index("_find_option("))

# ── [4] _recover_to_main_world：出示物品点「出示」后重新判页 ────────────────

def _recovery_harness(state, on_ocr, on_click, on_escape):
    """临时打桩归位状态机用到的模块 IO；返回 restore 函数。"""
    orig = (ny._ocr, ny._click_screen, ny._press_escape, ny._sleep, ny._stopped, ny._rect)
    ny._ocr = on_ocr
    ny._click_screen = on_click
    ny._press_escape = on_escape
    ny._sleep = lambda sec, stop_check=None: True
    ny._stopped = lambda stop_check=None: False
    ny._rect = lambda hw: RECT

    def restore():
        ny._ocr, ny._click_screen, ny._press_escape, ny._sleep, ny._stopped, ny._rect = orig
    return restore


def test_recover_click_then_main():
    print("[4] 归位起点就是「出示物品」→ 点「出示」→ 直接回主世界（零 ESC）")
    logger = _Logger()
    st = {"phase": "show_item", "clicks": [], "keys": []}
    rows = _rows(SHOW_ITEM_FRAME)

    def fake_ocr(lg, hw):
        if st["phase"] == "show_item":
            return list(rows)
        return _frame(MAIN_TEXTS)

    def fake_click(lg, center):
        st["clicks"].append((round(center[0]), round(center[1])))
        if st["phase"] == "show_item" and abs(center[0] - BTN_CENTER[0]) <= 2 \
                and abs(center[1] - BTN_CENTER[1]) <= 2:
            st["phase"] = "main"
        return True

    restore = _recovery_harness(st, fake_ocr, fake_click,
                                lambda lg: st["keys"].append("escape"))
    try:
        ok, detail, _res = ny._ensure_main_world(logger, 1, None)
    finally:
        restore()
    check("点「出示」后回到主世界", ok is True and "主世界" in detail, detail)
    check("没有按 ESC（这屏 ESC 没用，不盲按）", st["keys"] == [], st["keys"])
    check("点击落在「出示」按钮中心", st["clicks"] == [(BTN_CENTER[0], BTN_CENTER[1])],
          st["clicks"])
    check("日志留痕「出示物品」界面挡在归位路上",
          any("「出示物品」界面" in ln for ln in logger.lines), logger.lines)


def test_recover_replays_1227_incident():
    print("[4b] 复盘 12-27 现场：寄售面板 → ESC → 出示物品 → 点「出示」→ 对话 → ESC → 主世界")
    logger = _Logger()
    st = {"phase": "shop", "clicks": [], "keys": []}
    rows = _rows(SHOW_ITEM_FRAME)
    frames = {
        "shop": _frame(SHOP_PANEL_TEXTS),
        "show_item": rows,
        "dialogue": _frame(DIALOGUE_TEXTS),
        "main": _frame(MAIN_TEXTS),
    }

    def fake_ocr(lg, hw):
        return list(frames[st["phase"]])

    def fake_escape(lg):
        st["keys"].append("escape")
        if st["phase"] == "shop":
            st["phase"] = "show_item"      # 第一下 ESC 关掉寄售，露出底下的出示物品
        elif st["phase"] == "dialogue":
            st["phase"] = "main"

    def fake_click(lg, center):
        st["clicks"].append((round(center[0]), round(center[1])))
        if st["phase"] == "show_item" and abs(center[0] - BTN_CENTER[0]) <= 2 \
                and abs(center[1] - BTN_CENTER[1]) <= 2:
            st["phase"] = "dialogue"       # 点「出示」→ 剧情继续
        return True

    restore = _recovery_harness(st, fake_ocr, fake_click, fake_escape)
    try:
        ok, detail, _res = ny._ensure_main_world(logger, 1, None)
    finally:
        restore()
    check("不再卡死在「ESC 2 次画面未变化」，最终回到主世界",
          ok is True and "回到" in detail, detail)
    check("先 ESC 关寄售 → 点「出示」→ 再 ESC 回主世界（顺序正确）",
          st["keys"] == ["escape", "escape"] and st["clicks"]
          and st["clicks"][-1][0] == BTN_CENTER[0] and st["clicks"][-1][1] == BTN_CENTER[1],
          (st["keys"], st["clicks"]))
    check("点过「出示」", (BTN_CENTER[0], BTN_CENTER[1]) in st["clicks"], st["clicks"])


def test_recover_show_item_unclosable():
    print("[4c] 「出示物品」点不掉 → 有上限、如实失败（不再「ESC 2 次画面未变化」）")
    logger = _Logger()
    st = {"clicks": [], "keys": []}
    rows = _rows(SHOW_ITEM_FRAME)

    restore = _recovery_harness(
        st,
        lambda lg, hw: list(rows),
        lambda lg, center: st["clicks"].append((round(center[0]), round(center[1]))) or True,
        lambda lg: st["keys"].append("escape"),
    )
    try:
        ok, detail, _res = ny._ensure_main_world(logger, 1, None)
    finally:
        restore()
    check("点不掉 → 如实失败", ok is False, detail)
    check("失败文案点名「出示物品」+ 点了几次",
          "「出示物品」界面点了" in detail and f"{ny.SHOW_ITEM_CLICK_LIMIT} 次" in detail, detail)
    check("「出示」点击次数 = SHOW_ITEM_CLICK_LIMIT（有熔断）",
          len(st["clicks"]) == ny.SHOW_ITEM_CLICK_LIMIT, st["clicks"])
    check("没有对这张屏盲按 ESC（一次都不按）", st["keys"] == [], st["keys"])
    check("所有点击都在「出示」按钮中心",
          all(c == (BTN_CENTER[0], BTN_CENTER[1]) for c in st["clicks"]), st["clicks"])


def test_recover_like_back_ports():
    print("[4d] 回赞归位 ports 同步接入出示物品（不再被同一屏连坐）")
    ports = lb._recovery_ports()
    check("ports 含 is_show_item / click_show_item",
          "is_show_item" in ports and "click_show_item" in ports, list(ports))
    rows = _rows(SHOW_ITEM_FRAME)
    check("lb._is_show_item_frame 在实机帧上命中", lb._is_show_item_frame(rows))
    check("lb._is_show_item_frame 在游历页不误判", not lb._is_show_item_frame(_frame(YOULI_TEXTS)))


def main():
    test_real_failure_frame()
    test_threshold()
    test_classify_order_compat()
    test_advance_dialogue_show_item_click_limit()
    test_advance_dialogue_clicks_show_item()
    test_advance_dialogue_source_order()
    test_recover_click_then_main()
    test_recover_replays_1227_incident()
    test_recover_show_item_unclosable()
    test_recover_like_back_ports()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
