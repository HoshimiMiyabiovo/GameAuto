# -*- coding: utf-8 -*-
"""逆水寒「活动宣传弹窗（新活动速递）」识别与关闭（2026-12-27 实机事故）。

事故现场（data/logs/auto_runner.log 12-27 14:28:55~14:29:24、14:44:13~14:46）：
新活动「最美的相逢·2027 国风虚拟演唱会」——点「游历」卡进模块后游戏弹「新活动
速递」宣传窗（奖励预览 / 立即参与 / 下次更新前不再弹出 + 右上菱形 ✕），盖住游历
地图中央。旧代码：
  - `_is_module_open` / `_is_youli_page` 只看背景文字（左下页签、底部行囊设置/
    奖励领取）→ 判「已进入游历/小镇模块」，没意识到中央被挡；
  - `_locate_marker` 彩色模板匹配不到 → 报「彩色模板未命中」（把被挡住报成找不到）；
  - `_dismiss_popups` 只认「恭喜获得/点击空白」，`_recover_to_main_world` 只关领奖浮层；
  - 弹窗一直留在屏上，同一帧连带把 100 进度 / 周活跃奖励 / 探域寻珍 / 收尾读板全带红。
当天 14:28、14:44 两次启动同因失败，重试无效。

夹具（3 张实机失败帧，onnxocr v6 离线识别，1920x1080，三帧 OCR 结果完全同形）：
  data/artifacts/flow_failures/20261227_142859_NSHM_DAILY_打开任务.jpg
  data/artifacts/flow_failures/20261227_142859_NSHM_DAILY_游历一趟.jpg
  data/artifacts/flow_failures/20261227_144420_NSHM_DAILY_打开任务.jpg
几何实测（1920x1080 帧像素分析）：
  - 「下次更新前不再弹出」文字框 [1472,933,1762,973]；左侧勾选框环 1426~1460 x
    935~969，中心 (1443,952) = 文字框左缘 -29px；
  - 右上菱形 ✕ 暗色框 1692~1746 x 146~199，中心 (1719,172)（比例 0.8958,0.1593）。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_activity_popup_20261227.py
"""

import sys
from pathlib import Path
from unittest import mock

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


# ── 2026-12-27 14:28:59 实机失败帧 OCR（onnxocr v6 全量 26 项）───────────────
# (text, conf, box(窗口局部), center(屏幕绝对))
POPUP_FRAME = [
    ("足迹", 0.999, (1410, 32, 1490, 75), (1450, 53)),
    ("游历", 0.999, (162, 36, 258, 73), (210, 54)),
    ("玩法补领", 1.0, (1592, 34, 1746, 75), (1669, 54)),
    ("新", 1.0, (1494, 109, 1621, 222), (1557, 165)),
    ("最美的相逢2027", 0.998, (246, 185, 456, 218), (351, 201)),
    ("演唱会", 1.0, (242, 238, 356, 282), (299, 260)),
    ("新活动速递", 0.998, (1638, 218, 1720, 630), (1679, 424)),
    ("洛天依联动", 1.0, (302, 421, 454, 455), (378, 438)),
    ("洛天依联动", 1.0, (210, 472, 392, 514), (301, 493)),
    ("离线交", 1.0, (18, 490, 104, 526), (61, 508)),
    ("最美的相逢", 1.0, (1190, 548, 1562, 623), (1376, 585)),
    ("2027国风虚拟演唱会", 1.0, (878, 627, 1566, 701), (1222, 664)),
    ("夜郎西探索", 1.0, (300, 653, 452, 687), (376, 670)),
    ("夜郎西探索", 0.999, (210, 707, 390, 748), (300, 727)),
    ("江湖千面，不如见你一面", 1.0, (1252, 713, 1578, 746), (1415, 729)),
    ("立即参与", 1.0, (1530, 810, 1676, 852), (1603, 831)),
    ("奖励预览", 1.0, (520, 818, 650, 860), (585, 839)),
    ("浊气退退退", 1.0, (298, 889, 452, 923), (375, 906)),
    ("绝品食物积攒", 0.999, (902, 925, 1098, 971), (1000, 948)),
    ("下次更新前不再弹出", 0.999, (1472, 933, 1762, 973), (1617, 953)),
    ("直接领奖", 1.0, (934, 962, 1084, 1009), (1009, 985)),
    ("+4.50/天", 0.998, (1618, 977, 1744, 1012), (1681, 994)),
    ("历", 0.999, (160, 979, 196, 1018), (178, 998)),
    ("+11.4万/天", 0.975, (1614, 1024, 1764, 1060), (1689, 1042)),
    ("行囊设置", 1.0, (1118, 1020, 1266, 1069), (1192, 1044)),
    ("奖励领取", 1.0, (1342, 1020, 1516, 1068), (1429, 1044)),
]


def _rows(spec):
    """(text, conf, box, center) → 模块 OCR 结果结构。"""
    return [
        {"text": t, "confidence": c, "box": list(b), "center": tuple(p)}
        for t, c, b, p in spec
    ]


def _frame(texts):
    """快速构造无弹窗的合成帧（沿用 suite_nshm_youli_20261214 的实机文字清单）。"""
    return [
        {"text": t, "confidence": 0.95, "box": [0, i * 30, 200, 28],
         "center": (W // 2, 60 + i * 30)}
        for i, t in enumerate(texts)
    ]


# 2026-12-14 实机游历页文字清单（suite_nshm_youli_20261214.YOULI_TEXTS）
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


class _Logger:
    def __init__(self):
        self.lines = []

    def _log(self, msg, *args):
        self.lines.append(msg % args if args else str(msg))

    info = debug = warning = error = _log


def _in_immediate_join(center):
    """点击是否落在「立即参与」按钮框 [1530,810,1676,852]（±3 容差）。"""
    x, y = center
    return 1530 - 3 <= x <= 1676 + 3 and 810 - 3 <= y <= 852 + 3


# ── [1] 三张实机失败帧：判成活动弹窗，旧判据也确实会放行 ─────────────────────

def test_real_failure_frames():
    print("[1] 实机失败帧判据（3 张 12-27 取证帧同形）")
    rows = _rows(POPUP_FRAME)
    check("实机帧 → _is_activity_popup=True", ny._is_activity_popup(rows))
    check("实机帧 → classify_page=activity_popup",
          ny.classify_page(rows) == "activity_popup", ny.classify_page(rows))
    check("page_label 中文是「活动弹窗」", ny.page_label(rows) == "活动弹窗")
    # 这就是当天被骗过去的原因：背景页签 + 底部按钮仍在，旧判据照样判「在游历页」
    check("旧判据 _is_module_open 在弹窗帧上照样 True（所以入口以为是游历页）",
          ny._is_module_open(rows, RECT))
    check("旧判据 _is_youli_page 在弹窗帧上照样 True",
          ny._is_youli_page(rows))
    check("弹窗关闭复核：特征字还在 → 未清", not ny._activity_popup_cleared(rows))

    # 没有活动弹窗的正常页面不得误判
    for name, texts in (("游历页", YOULI_TEXTS), ("青崖书", QINGYASHU_TEXTS),
                        ("主世界", MAIN_TEXTS)):
        check(f"{name} → 不判活动弹窗", not ny._is_activity_popup(_frame(texts)))


# ── [2] 判据阈值：标题单词即认，内容词必须 ≥2 ───────────────────────────────

def test_activity_popup_threshold():
    print("[2] 活动弹窗判据阈值（防单词误判）")
    one = _frame(["奖励预览"])
    check("只读到一个内容词「奖励预览」不算弹窗", not ny._is_activity_popup(one))
    only_join = _frame(["立即参与"])
    check("只读到「立即参与」不算弹窗", not ny._is_activity_popup(only_join))
    check("关闭复核更严：剩一个「立即参与」也算没关干净",
          not ny._activity_popup_cleared(only_join))
    check("关闭复核更严：只剩「下次更新前不再弹出」也算没关干净",
          not ny._activity_popup_cleared(_frame(["下次更新前不再弹出"])))
    title = _frame(["新活动速递"])
    check("标题「新活动速递」一个就够判弹窗", ny._is_activity_popup(title))
    two = _frame(["奖励预览", "立即参与"])
    check("两个内容词 ≥2 也判弹窗", ny._is_activity_popup(two))
    check("正常游历页 → 关闭复核通过", ny._activity_popup_cleared(_frame(YOULI_TEXTS)))


# ── [3] 实测坐标：勾选框 (1443,952) / ✕ (1720,172) ────────────────────────────

def test_geometry():
    print("[3] 实测坐标（20261227_142859 帧像素分析）")
    rows = _rows(POPUP_FRAME)
    cb = ny._find_point(rows, (ny.ACTIVITY_POPUP_CHECKBOX_TEXT,), RECT)
    check("实机帧里能找到「下次更新前不再弹出」文字", cb is not None)
    pt = ny._activity_checkbox_point(cb, RECT)
    check("勾选框中心 ≈(1443,952)（文字框左缘-29px，y 对齐文字中心）",
          pt is not None and abs(pt[0] - 1443) <= 2 and abs(pt[1] - 952) <= 2, pt)
    xpt = ny._frac_center(RECT, ny.ACTIVITY_POPUP_CLOSE_FRAC)
    check("✕ 比例点击点 ≈(1720,172)",
          abs(xpt[0] - 1720) <= 1 and abs(xpt[1] - 172) <= 1, xpt)
    # 没 box（只有 center）时也要落到勾选框附近，不落到「立即参与」
    cb_nobox = {"text": ny.ACTIVITY_POPUP_CHECKBOX_TEXT, "confidence": 0.99,
                "center": (1617, 953)}
    pt2 = ny._activity_checkbox_point(cb_nobox, RECT)
    check("OCR 缺 box 时按文字中心-174px 兜底 ≈(1443,953)",
          abs(pt2[0] - 1443) <= 2 and abs(pt2[1] - 953) <= 2, pt2)
    check("所有关闭动作都不落在「立即参与」按钮框内",
          not _in_immediate_join(pt) and not _in_immediate_join(xpt))


# ── [4] 关闭流程：勾选框 → ✕ → OCR 复核消失 ─────────────────────────────────

def test_dismiss_success():
    print("[4] 关闭成功（勾选框 + 点 ✕ + OCR 复核关键字消失）")
    logger = _Logger()
    rows = _rows(POPUP_FRAME)
    youli = _frame(YOULI_TEXTS)
    st = {"checked": False, "closed": False, "clicks": [], "ocr_calls": 0}

    def fake_click(lg, center):
        st["clicks"].append((round(center[0]), round(center[1])))
        if abs(center[0] - 1443) <= 2 and abs(center[1] - 952) <= 2:
            st["checked"] = True
        if abs(center[0] - 1720) <= 2 and abs(center[1] - 172) <= 2 and st["checked"]:
            st["closed"] = True
        return True

    def fake_ocr(lg, hw):
        st["ocr_calls"] += 1
        return list(youli) if st["closed"] else list(rows)

    orig = (ny._click_screen, ny._ocr, ny._sleep, ny._stopped, ny._rect)
    ny._click_screen = fake_click
    ny._ocr = fake_ocr
    ny._sleep = lambda sec, stop_check=None: True
    ny._stopped = lambda stop_check=None: False
    ny._rect = lambda hw: RECT
    try:
        ok, detail, last = ny._dismiss_activity_popup(logger, 1, None, results=rows)
    finally:
        ny._click_screen, ny._ocr, ny._sleep, ny._stopped, ny._rect = orig

    text = "\n".join(logger.lines)
    cb_idx = [i for i, c in enumerate(st["clicks"]) if abs(c[0] - 1443) <= 2]
    x_idx = [i for i, c in enumerate(st["clicks"]) if abs(c[0] - 1720) <= 2]
    check("关闭成功返回 True", ok is True, detail)
    check("详情写明「活动弹窗已关闭」+ OCR 复核", "活动弹窗已关闭" in detail and "复核" in detail, detail)
    check("先勾「下次更新前不再弹出」再点 ✕（顺序正确）",
          st["checked"] and st["closed"] and cb_idx and x_idx and cb_idx[0] < x_idx[0],
          st["clicks"])
    check("点 ✕ 只点 1 次（关掉即停）",
          sum(1 for c in st["clicks"] if abs(c[0] - 1720) <= 2) == 1, st["clicks"])
    check("没有任何点击落进「立即参与」按钮框",
          not any(_in_immediate_join(c) for c in st["clicks"]), st["clicks"])
    check("日志留痕：勾选 + 点 ✕ + OCR 复核",
          "活动弹窗：勾" in text and "点右上角 ✕" in text and "活动弹窗已关闭" in text, text)
    check("返回的是关掉后的新帧（分类回到游历页）",
          ny.classify_page(last) == "youli", ny.classify_page(last))


# ── [5] 关不掉必须报红：不点「立即参与」、不无限重试 ─────────────────────────

def test_dismiss_failure_closes_red():
    print("[5] 关不掉如实报红（不点「立即参与」，重试有上限）")
    logger = _Logger()
    rows = _rows(POPUP_FRAME)
    clicks = []
    orig = (ny._click_screen, ny._ocr, ny._sleep, ny._stopped, ny._rect)
    ny._click_screen = lambda lg, c: clicks.append((round(c[0]), round(c[1]))) or True
    ny._ocr = lambda lg, hw: list(rows)       # 点了也不消失
    ny._sleep = lambda sec, stop_check=None: True
    ny._stopped = lambda stop_check=None: False
    ny._rect = lambda hw: RECT
    try:
        ok, detail, last = ny._dismiss_activity_popup(logger, 1, None, results=rows)
    finally:
        ny._click_screen, ny._ocr, ny._sleep, ny._stopped, ny._rect = orig

    check("关不掉返回 False", ok is False, detail)
    check("失败文案点名「活动弹窗未关掉」+ 不点「立即参与」",
          "活动弹窗未关掉" in detail and "不点「立即参与」" in detail, detail)
    x_clicks = [c for c in clicks if abs(c[0] - 1720) <= 2 and abs(c[1] - 172) <= 2]
    check("✕ 重试次数 = ACTIVITY_POPUP_DISMISS_LIMIT（有熔断）",
          len(x_clicks) == ny.ACTIVITY_POPUP_DISMISS_LIMIT, x_clicks)
    check("全程没有点「立即参与」",
          not any(_in_immediate_join(c) for c in clicks), clicks)
    check("返回当帧仍是活动弹窗（供调用方取证）",
          ny._is_activity_popup(last))


def test_checkbox_text_missing_falls_back_to_ratio():
    print("[5b] OCR 漏读勾选文案：按实测比例点勾选框，仍能关掉")
    logger = _Logger()
    rows = [r for r in _rows(POPUP_FRAME) if "下次更新前不再弹出" not in r["text"]]
    youli = _frame(YOULI_TEXTS)
    st = {"closed": False, "clicks": []}

    def fake_click(lg, center):
        st["clicks"].append((round(center[0]), round(center[1])))
        if abs(center[0] - 1720) <= 2 and abs(center[1] - 172) <= 2:
            st["closed"] = True
        return True

    orig = (ny._click_screen, ny._ocr, ny._sleep, ny._stopped, ny._rect)
    ny._click_screen = fake_click
    ny._ocr = lambda lg, hw: list(youli) if st["closed"] else list(rows)
    ny._sleep = lambda sec, stop_check=None: True
    ny._stopped = lambda stop_check=None: False
    ny._rect = lambda hw: RECT
    try:
        ok, detail, _last = ny._dismiss_activity_popup(logger, 1, None, results=rows)
    finally:
        ny._click_screen, ny._ocr, ny._sleep, ny._stopped, ny._rect = orig
    text = "\n".join(logger.lines)
    check("漏读文案时仍能关掉", ok is True and "活动弹窗已关闭" in detail, detail)
    check("兜底按实测比例点勾选框 (1443,952)",
          any(abs(c[0] - 1443) <= 2 and abs(c[1] - 952) <= 2 for c in st["clicks"]),
          st["clicks"])
    check("日志注明按实测比例兜底", "按实测比例点勾选框" in text, text)
    check("仍不点「立即参与」",
          not any(_in_immediate_join(c) for c in st["clicks"]), st["clicks"])


def test_no_popup_does_nothing():
    print("[5c] 没有弹窗：零点击、零日志、直接放行")
    logger = _Logger()
    clicks = []
    orig = ny._click_screen
    ny._click_screen = lambda lg, c: clicks.append(c) or True
    try:
        ok, detail, _last = ny._dismiss_activity_popup(
            logger, 1, None, results=_frame(YOULI_TEXTS))
    finally:
        ny._click_screen = orig
    check("无弹窗 → (True, '', frame)", ok is True and detail == "", detail)
    check("无弹窗 → 一次点击都不发", clicks == [], clicks)
    check("无弹窗 → 一条日志都不打", logger.lines == [], logger.lines)


# ── [6] _wait_page 等页途中撞见活动弹窗：自动关掉再继续等 ────────────────────

def test_wait_page_dismisses_activity_popup():
    print("[6] _wait_page 等页途中撞见活动弹窗 → 关掉再判页")
    logger = _Logger()
    rows = _rows(POPUP_FRAME)
    youli = _frame(YOULI_TEXTS)
    st = {"checked": False, "closed": False, "clicks": [], "ocr": 0}

    def fake_ocr(lg, hw):
        st["ocr"] += 1
        return list(youli) if st["closed"] else list(rows)

    def fake_click(lg, center):
        st["clicks"].append((round(center[0]), round(center[1])))
        if abs(center[0] - 1443) <= 2 and abs(center[1] - 952) <= 2:
            st["checked"] = True
        if abs(center[0] - 1720) <= 2 and abs(center[1] - 172) <= 2 and st["checked"]:
            st["closed"] = True
        return True

    orig = (ny._click_screen, ny._ocr, ny._sleep, ny._stopped, ny._rect)
    ny._click_screen = fake_click
    ny._ocr = fake_ocr
    ny._sleep = lambda sec, stop_check=None: True
    ny._stopped = lambda stop_check=None: False
    ny._rect = lambda hw: RECT
    try:
        # 谓词只认「游历收益」：弹窗帧背景里没有这个词，关掉后才命中（模拟等某页）
        ok, last = ny._wait_page(
            logger, 1, lambda r: ny._hit(ny._texts(r), ("游历收益",)),
            None, 5.0, what="游历页",
        )
    finally:
        ny._click_screen, ny._ocr, ny._sleep, ny._stopped, ny._rect = orig

    check("等待在弹窗关掉后命中谓词", ok is True, ok)
    check("等页过程中确实点了勾选框 + ✕",
          st["checked"] and st["closed"], st["clicks"])
    check("等待返回的是关掉后的游历页帧", not ny._is_activity_popup(last))


# ── [7] 接线：run_youli_daily / run_youli_visit / claim_town_once ────────────

def test_run_youli_daily_wiring_behavior():
    print("[7] run_youli_daily 行为：弹窗关得掉 → 继续游历；关不掉 → 报红且不往下走")
    logger = _Logger()
    rows = _rows(POPUP_FRAME)
    youli = _frame(YOULI_TEXTS)

    def scenario(closeable):
        st = {"checked": False, "closed": False, "clicks": [], "visit": 0}

        def fake_click(lg, center):
            st["clicks"].append((round(center[0]), round(center[1])))
            if abs(center[0] - 1443) <= 2 and abs(center[1] - 952) <= 2:
                st["checked"] = True
            if (closeable and abs(center[0] - 1720) <= 2
                    and abs(center[1] - 172) <= 2 and st["checked"]):
                st["closed"] = True
            return True

        def fake_ocr(lg, hw):
            return list(youli) if st["closed"] else list(rows)

        def fake_visit(*a, **k):
            st["visit"] += 1
            return True, "游历完成", ny.TASK_DONE

        patches = [
            mock.patch.object(ny, "_rect", lambda _h: RECT),
            mock.patch.object(ny, "_ensure_main_world", lambda *a, **k: (True, "已在大世界", [])),
            mock.patch.object(ny, "_open_qingyashu", lambda *a, **k: (True, "青崖书已打开", [])),
            mock.patch.object(ny, "_open_youli_page",
                              lambda *a, **k: (True, "已进入游历/小镇模块", list(rows))),
            mock.patch.object(ny, "run_youli_visit", fake_visit),
            mock.patch.object(ny, "_back_to_main_world", lambda *a, **k: (True, "已回大世界", [])),
            mock.patch.object(ny, "_click_screen", fake_click),
            mock.patch.object(ny, "_ocr", fake_ocr),
            mock.patch.object(ny, "_sleep", lambda sec, stop_check=None: True),
            mock.patch.object(ny, "_stopped", lambda stop_check=None: False),
            mock.patch.object(ny, "_record_failure",
                              lambda lg, hw, stage, detail, results, extra=None:
                              st.setdefault("fail_stages", []).append(stage)),
        ]
        # 该用例不经过 run_flow，直接读模块默认/显式参数即可
        try:
            for p in patches:
                p.start()
            ok, msg = ny.run_youli_daily(logger, 0, {"timeout_sec": 60})
        finally:
            for p in reversed(patches):
                p.stop()
        return ok, msg, st

    ok1, msg1, st1 = scenario(closeable=True)
    check("弹窗关得掉 → 日课整体成功", ok1 is True, msg1)
    check("关掉弹窗后继续走 run_youli_visit", st1["visit"] == 1, st1["visit"])
    check("关闭动作：勾选框 + ✕", st1["checked"] and st1["closed"], st1["clicks"])
    check("全程不点「立即参与」",
          not any(_in_immediate_join(c) for c in st1["clicks"]), st1["clicks"])

    ok2, msg2, st2 = scenario(closeable=False)
    check("弹窗关不掉 → 日课如实失败", ok2 is False and "活动弹窗未关掉" in msg2, msg2)
    check("关不掉时不进游历事件（不带着弹窗瞎点）", st2["visit"] == 0, st2["visit"])
    check("关不掉时取证阶段是「关闭活动弹窗」",
          "关闭活动弹窗" in st2.get("fail_stages", []), st2.get("fail_stages"))
    check("关不掉时也不点「立即参与」",
          not any(_in_immediate_join(c) for c in st2["clicks"]), st2["clicks"])


def test_other_entry_wiring_source():
    print("[7b] 接线（游历一趟 / 小镇一趟 / 等页 都走同一套活动弹窗关闭）")
    src = (PROJECT_ROOT / "src/game_auto/runtime/nshm_youli.py").read_text(encoding="utf-8")
    wait_body = src.split("def _wait_page(")[1].split("\ndef _recover_to_main_world(")[0]
    check("_wait_page 认活动弹窗并调用 _dismiss_activity_popup",
          "_is_activity_popup(last)" in wait_body
          and "_dismiss_activity_popup(" in wait_body)
    visit_body = src.split("def run_youli_visit(")[1].split("\ndef claim_town_once(")[0]
    check("run_youli_visit 在找标记前关弹窗",
          "_dismiss_activity_popup(" in visit_body
          and visit_body.index("_dismiss_activity_popup(") < visit_body.index("run_youli_task("))
    town_body = src.split("def claim_town_once(")[1].split("\ndef load_daily_step(")[0]
    check("claim_town_once 在切页签前关弹窗",
          "_dismiss_activity_popup(" in town_body
          and town_body.index("_dismiss_activity_popup(") < town_body.index("_switch_to_town("))
    daily_body = src.split("def run_youli_daily(")[1]
    check("run_youli_daily 在进游历前关弹窗、关不掉取证并收口",
          "_dismiss_activity_popup(" in daily_body
          and '"关闭活动弹窗"' in daily_body
          and daily_body.index("_dismiss_activity_popup(") < daily_body.index("run_youli_visit("))
    check("关闭动作里没有任何地方点「立即参与」的落点",
          "ACTIVITY_POPUP_IMMEDIATE" not in src)
    check("classify_page 把活动弹窗排在领奖浮层之前",
          src.index('return "activity_popup"') < src.index('return "reward_popup"'))


def test_existing_suite_compat():
    print("[8] 兼容：旧的口径未被动过（领奖浮层 / 游历页 / 模块入口判据）")
    popup = _frame(["恭喜获得", "点击空白处关闭界面"])
    check("领奖浮层仍判 reward_popup（不被活动弹窗抢走）",
          ny.classify_page(popup) == "reward_popup", ny.classify_page(popup))
    check("领奖浮层不被当成活动弹窗", not ny._is_activity_popup(popup))
    check("游历页仍判 youli", ny.classify_page(_frame(YOULI_TEXTS)) == "youli")
    check("青崖书仍判 qingyashu", ny.classify_page(_frame(QINGYASHU_TEXTS)) == "qingyashu")
    check("PAGE_LABELS 新增 activity_popup", ny.PAGE_LABELS.get("activity_popup") == "活动弹窗")


def main():
    test_real_failure_frames()
    test_activity_popup_threshold()
    test_geometry()
    test_dismiss_success()
    test_dismiss_failure_closes_red()
    test_checkbox_text_missing_falls_back_to_ratio()
    test_no_popup_does_nothing()
    test_wait_page_dismisses_activity_popup()
    test_run_youli_daily_wiring_behavior()
    test_other_entry_wiring_source()
    test_existing_suite_compat()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
