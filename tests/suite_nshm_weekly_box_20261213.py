# -*- coding: utf-8 -*-
"""逆水寒手游「每周风云宝箱」回归（2026-12-13 建立，看板左侧箱子）。

用户 12-13 口径：「逆水寒日课页面，左边风云宝箱。每周日点那个宝箱，开启五次，再开
五箱直到不足五箱，那就开一箱，没有箱子就退出。左下角还有一排福袋随便点一个福袋图标，
随后右上角就解锁了。小图标都点一下，esc 返回日课页面。此外，逆水寒执行过程中遇到不
认识的界面/无法操作的未知节点可尝试 esc 回主界面。」

本套件覆盖 `runtime/nshm_daily.py` 里的判据与编排，**全部打桩**：不读
flow_configs.json、不碰真实窗口/OCR/鼠标键盘、不写生产库。帧里文字与坐标按
1919×1079 实机手采帧落在屏幕坐标上（已用 onnxocr v6 在帧上实跑核对过：

- 面板 OCR：「本周开宝次数：0」/(「开启」+「五次」两框)/「已拥有风云宝箱:15」/
  「风云宝箱获取途径：」/「本周解锁宝箱15/15，上限最多累积至30」/袋下「4800」…
- 浮层 OCR：「风云宝箱：13」/「恭喜获得」/「退出」「再开一箱」「再开五箱」）。

1. 判页：面板专属标记 ≥2；入口标签「本周风云宝箱」与面板标题「风云宝箱」都不作
   判据；开箱结果浮层从面板判据里排出（浮层盖着面板时顶部次数行仍可能被读到）；
2. 入口：点「本周风云宝箱」标签正下方 0.177×窗高 的箱子；下方长句
   「本周风云宝箱与风云礼袋」不会被当成入口；认不到标签退回实测比例；
3. 读数：已拥有箱数（半角/全角冒号）、浮层右上角剩余箱数（区域限定把面板
   「已拥有风云宝箱」挡在外面）、本周开宝次数、看板箱数角标；
4. 按钮：面板「开启五次/开启一次」被 OCR 拆成两框也能定位；浮层「退出」先于
   「再开五箱」判（「退出」短，不会被前缀撞上）；
5. 礼袋：优先按袋下数字定位（数字每帧整体漂移十几像素），认不到退实测四点；
   「7500」那颗风云令累积大图标不当作袋子；
6. 主路：15 箱 → 开启五次 → 再开五箱 ×2 → 剩 0 → 退出 → 开宝次数 0→15 →
   福袋 4 个 + 开宝奖励 3 个（弹恭喜获得）→ ESC 回日课页面；
7. 不足五箱：4 箱 → 开启一次 → 再开一箱 ×3 → 退出；
8. 诚实失败：点了开箱按钮但既没结果浮层、也没涨次数/箱数归 0 → 失败且取证；
   点箱子后认不出面板 → ESC 兜底后仍认不出 → 失败；
9. 本周已空：0 箱、福袋/图标都没弹层 → 成功但**不算收益**；
10. 开关与异常兜底；11. 接线（排在看板后、风云狂欢礼前；收益进 did_anything）。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_weekly_box_20261213.py
"""

import logging
import os
import sys
import types
from pathlib import Path

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from game_auto.runtime import nshm_daily as nd  # noqa: E402
from game_auto.runtime import (  # noqa: E402
    nshm_daily_board as nd_board,
    nshm_daily_common as nd_common,
    nshm_daily_weekly_box as nd_weekly_box,
)

_OWNERS = {
    "_youli": nd_common, "_scan": nd_common, "read_board": nd_board,
    "box_entry_point": nd_weekly_box,
}

FAILURES = []
LOG = logging.getLogger("nshm_weekly_box_test")
LOG.setLevel(logging.CRITICAL)

REGION = (0, 0, 1919, 1079)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


def ocr(text, cx, cy, w=40, h=20, conf=0.95):
    """伪造一条 OCR 结果（box 是截图局部坐标，center 是屏幕绝对坐标）。"""
    return {
        "text": text,
        "confidence": conf,
        "box": (int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)),
        "center": (int(cx), int(cy)),
    }


def _frac(x, y, text, w=40, h=20):
    return ocr(text, x * REGION[2], y * REGION[3], w, h)


# ── 实机帧文字（按 1919×1079 手采截图的 OCR 结果落点）──────────────────────

def board_frame():
    """青崖书看板：左侧「本周风云宝箱」标签 + 下方箱子 + 箱数角标 15。"""
    return [
        _frac(0.06, 0.06, "青崖书", 90, 40),
        _frac(0.36, 0.18, "活力"),
        _frac(0.36, 0.46, "推荐"),
        _frac(0.167, 0.152, "本周风云宝箱", 150, 30),
        _frac(0.169, 0.431, "本周风云宝箱与风云礼袋", 220, 28),
        _frac(0.169, 0.460, "均已解锁至上限", 160, 28),
        _frac(0.48, 0.60, "游历", 80, 40),
        _frac(0.48, 0.84, "日课点进度", 120, 30),
        _frac(0.203, 0.371, "15", 44, 26),
    ]


def board_tab_frame():
    """看板左栏停在「秘境宝库」页签（12-15 手控：领完 100 日课点后自动切过去）：
    没有「本周风云宝箱」标签，底部有「风云令 / 秘境宝库」两个页签。"""
    return [
        _frac(0.06, 0.06, "青崖书", 90, 40),
        _frac(0.36, 0.18, "活力"),
        _frac(0.36, 0.46, "推荐"),
        _frac(0.126, 0.743, "风云令", 60, 26),
        _frac(0.214, 0.743, "秘境宝库", 100, 26),
        _frac(0.169, 0.27, "秘境宝库", 120, 30),
        _frac(0.169, 0.527, "打开", 60, 26),
        _frac(0.48, 0.60, "游历", 80, 40),
        _frac(0.48, 0.84, "日课点进度", 120, 30),
    ]


def panel_frame(owned=15, times=0, with_buttons=True):
    """风云宝箱面板：顶部次数行 / 已拥有箱数 / 获取途径 / 两颗按钮 / 袋下数字。"""
    items = [
        _frac(0.815, 0.050, f"本周开宝次数：{times}", 190, 26),
        _frac(0.609, 0.271, f"已拥有风云宝箱:{owned}", 190, 26),
        _frac(0.149, 0.349, "风云宝箱获取途径：", 210, 26),
        _frac(0.224, 0.498, "本周解锁宝箱15/15，上限最多累积至30", 420, 26),
        _frac(0.196, 0.909, "4800", 70, 26),
        _frac(0.273, 0.909, "5100", 70, 26),
        _frac(0.351, 0.909, "5400", 70, 26),
        _frac(0.430, 0.909, "5700", 70, 26),
        _frac(0.852, 0.904, "奖励预览", 120, 26),
    ]
    if with_buttons:
        # 实测 OCR 把按钮拆成「开启」+「五次/一次」两个框
        items.extend([
            _frac(0.896, 0.612, "开启", 60, 26),
            _frac(0.896, 0.643, "五次", 60, 26),
            _frac(0.825, 0.740, "开启", 60, 26),
            _frac(0.827, 0.770, "一次", 60, 26),
        ])
    return items


def overlay_frame(remaining=13, times=5, readable=True):
    """开箱结果浮层： congratulations + 三颗按钮 + 右上角剩余箱数。"""
    items = [
        _frac(0.517, 0.335, "恭喜获得", 160, 40),
        _frac(0.281, 0.911, "退出", 90, 30),
        _frac(0.465, 0.912, "再开一箱", 150, 30),
        _frac(0.684, 0.912, "再开五箱", 150, 30),
    ]
    if readable:
        items.append(_frac(0.841, 0.124, f"风云宝箱：{remaining}", 150, 30))
    if times is not None:
        items.append(_frac(0.815, 0.050, f"本周开宝次数：{times}", 190, 26))
    return items


def popup_frame(owned=0, times=15):
    """领奖浮层：面板 + 恭喜获得（点福袋/开宝奖励时出现）。"""
    return panel_frame(owned=owned, times=times) + [
        _frac(0.517, 0.335, "恭喜获得", 160, 40),
        _frac(0.50, 0.88, "点击空白处关闭界面", 260, 34),
    ]


def unknown_frame():
    """不认识的界面（用户口径里「遇到不认识的界面/无法操作的未知节点」）。"""
    return [
        _frac(0.5, 0.5, "未知界面", 160, 40),
        _frac(0.5, 0.6, "请重新登录", 160, 40),
    ]


def _fake_youli(**overrides):
    """nshm_youli 的最小替身：文本/判词/点击/等待/收尾这几样。"""
    calls = {"click_frac": [], "click_screen": [], "escape": 0, "sleep": 0.0,
             "dismiss": 0, "back": 0, "record_failure": []}

    def _texts(results):
        return [nd._norm(str(r.get("text") or "")) for r in (results or [])
                if float(r.get("confidence") or 0) >= 0.5]

    def _is_qingyashu_page(results):
        texts = _texts(results)
        return ("青崖书" in texts and any(w in texts for w in ("推荐", "日课点进度")))

    fake = types.SimpleNamespace(
        FLOW_KEY="NSHM_DAILY",
        CHAIN_TIMEOUT_SEC=300.0,
        REWARD_POPUP_TEXTS=("恭喜获得", "获得物品"),
        BLANK_CLOSE_TEXTS=("点击空白",),
        _norm=lambda t: "".join(str(t or "").split()).lower(),
        _texts=_texts,
        _count_markers=lambda ts, ws: sum(1 for w in ws
                                          if any(nd._norm(w) in t for t in ts)),
        _hit=lambda ts, ws: any(any(nd._norm(w) in t for t in ts) for w in ws),
        _is_qingyashu_page=_is_qingyashu_page,
        _is_main_world=lambda results: any(
            nd._norm("跳跃") in t for t in _texts(results)),
        _rect=lambda hwnd: REGION,
        _stopped=lambda chk: bool(chk and chk()),
        _sleep=lambda sec, chk=None: (calls.__setitem__("sleep", calls["sleep"] + sec), True)[1],
        _click_frac=lambda logger, rect, frac: (calls["click_frac"].append(tuple(frac)), True)[1],
        _click_screen=lambda logger, center: (
            calls["click_screen"].append(tuple(center)), True)[1],
        _press_escape=lambda logger: calls.__setitem__("escape", calls["escape"] + 1),
        _dismiss_popups=lambda logger, hwnd, stop_check: calls.__setitem__(
            "dismiss", calls["dismiss"] + 1),
        _back_to_main_world=lambda logger, hwnd, stop_check: (
            calls.__setitem__("back", calls["back"] + 1), (True, "已回大世界", []))[1],
        _find_point=lambda results, words, rect=None, region_frac=None: None,
        _record_failure=lambda logger, hwnd, stage, detail, results, **kw: calls[
            "record_failure"].append(stage),
    )
    for key, value in overrides.items():
        setattr(fake, key, value)
    return fake, calls


# ── 1. 判页 ───────────────────────────────────────────────────────────────

def test_page_judgement():
    print("[1] 风云宝箱面板 / 开箱结果浮层判据")
    fake, _calls = _fake_youli()
    orig = nd_common._youli
    nd_common._youli = lambda: fake
    try:
        check("面板判 True", nd._is_box_page(panel_frame()) is True)
        check("开箱浮层判 True", nd._is_box_result_page(overlay_frame()) is True)
        check("浮层不判成面板（浮层盖着面板，次数行仍可能被读到）",
              nd._is_box_page(overlay_frame()) is False)
        check("面板不判成浮层", nd._is_box_result_page(panel_frame()) is False)
        check("青崖书看板不判成面板", nd._is_box_page(board_frame()) is False)
        check("单靠「风云宝箱」四个字不判面板",
              nd._is_box_page([_frac(0.128, 0.054, "风云宝箱")]) is False)
        check("单靠「本周风云宝箱」不判面板",
              nd._is_box_page([_frac(0.167, 0.152, "本周风云宝箱")]) is False)
        check("「本周风云宝箱与风云礼袋」长句不判面板",
              nd._is_box_page([_frac(0.169, 0.431, "本周风云宝箱与风云礼袋")]) is False)
        check("单个专属词不判面板",
              nd._is_box_page([_frac(0.815, 0.050, "本周开宝次数：0")]) is False)
        check("单靠「恭喜获得」不判浮层（通用领奖词会串拍照/赠礼浮层）",
              nd._is_box_result_page([_frac(0.517, 0.335, "恭喜获得")]) is False)
        check("面板上的按钮字不会被当成浮层",
              nd._is_box_result_page([_frac(0.896, 0.643, "五次"),
                                      _frac(0.896, 0.612, "开启")]) is False)
    finally:
        nd_common._youli = orig


# ── 2. 入口 ───────────────────────────────────────────────────────────────

def test_entry_point():
    print("[2] 入口（标签 → 左侧箱子）")
    pt = nd_weekly_box.box_entry_point(board_frame(), REGION)
    check("认到标签时落在标签正下方 0.177×窗高",
          abs(pt[0] - 0.167) < 0.01 and abs(pt[1] - (0.152 + 0.177)) < 0.01, pt)
    check("箱子与标签确实不是同一个点（点标签打不开面板）",
          abs(pt[1] - 0.152) > 0.1, pt)
    fallback = nd_weekly_box.box_entry_point([], REGION)
    check("认不到标签退回实测比例", fallback == nd.BOX_ENTRY_POINT_FRAC, fallback)
    check("兜底比例在左侧（x<0.3、y 0.2~0.45）",
          fallback[0] < 0.3 and 0.2 < fallback[1] < 0.45, fallback)
    check("下方「本周风云宝箱与风云礼袋」不被当入口（纵向带外）",
          nd_weekly_box.box_entry_point([_frac(0.169, 0.431, "本周风云宝箱与风云礼袋")], REGION)
          == nd.BOX_ENTRY_POINT_FRAC)
    check("右侧「风云狂欢礼」标签不算风云宝箱入口（横向带外）",
          nd_weekly_box.box_entry_point([_frac(0.882, 0.152, "本周风云宝箱")], REGION)
          == nd.BOX_ENTRY_POINT_FRAC)
    check("纵向不会溢出窗口",
          nd_weekly_box.box_entry_point([_frac(0.167, 0.95, "本周风云宝箱")], REGION)[1] <= 0.995)


# ── 3. 读数 ───────────────────────────────────────────────────────────────

def test_counts():
    print("[3] 箱数 / 次数 / 角标")
    check("「已拥有风云宝箱:15」→ 15",
          nd.box_owned_count(panel_frame(owned=15)) == 15)
    check("全角冒号「已拥有风云宝箱：0」→ 0",
          nd.box_owned_count(panel_frame(owned=0)) == 0)
    check("「风云宝箱获取途径」不会被读成箱数",
          nd.box_owned_count([_frac(0.149, 0.349, "风云宝箱获取途径：")]) is None)
    check("「本周开宝次数：29」→ 29",
          nd.box_open_times(panel_frame(times=29), REGION) == 29)
    check("浮层「风云宝箱：13」→ 13",
          nd.box_remaining_count(overlay_frame(remaining=13), REGION) == 13)
    check("面板「已拥有风云宝箱:15」不被当成浮层剩余箱数（区域限定）",
          nd.box_remaining_count(panel_frame(owned=15), REGION) is None)
    check("「风云宝箱：0」→ 0（真读到 0 箱才是开完的硬证据）",
          nd.box_remaining_count(overlay_frame(remaining=0), REGION) == 0)
    check("浮层没写剩余箱数 → None",
          nd.box_remaining_count(overlay_frame(readable=False), REGION) is None)
    check("看板箱数角标「15」→ 15",
          nd.box_badge(board_frame(), REGION) == 15)
    check("别的区域的数字不当箱数角标",
          nd.box_badge([_frac(0.271, 0.909, "4800", 70, 26)], REGION) is None)


# ── 4. 按钮 ───────────────────────────────────────────────────────────────

def test_buttons():
    print("[4] 按钮定位")
    state, pt = nd.box_open_button(panel_frame(with_buttons=True), REGION)
    check("「开启五次」被拆成两框也能认出 five", state == "five", state)
    check("五次按钮点击点落在面板右侧、" "开启 与 五次 两框之间",
          pt is not None and pt[0] > 0.85 and 0.60 < pt[1] < 0.67, pt)
    check("「开启一次」认成 one",
          nd.box_open_button(panel_frame(with_buttons=False) + [
              _frac(0.825, 0.740, "开启", 60, 26),
              _frac(0.827, 0.770, "一次", 60, 26),
          ], REGION)[0] == "one")
    check("两颗按钮都没字 → unknown",
          nd.box_open_button(panel_frame(with_buttons=False), REGION)
          == ("unknown", None))
    check("浮层「退出」先判，不会被「再开…」撞上",
          nd.box_result_button(overlay_frame(), REGION)[0] == "exit")
    check("浮层「再开五箱」→ five",
          nd.box_result_button([
              _frac(0.684, 0.912, "再开五箱", 150, 30),
          ], REGION)[0] == "five")
    check("浮层「再开一箱」→ one",
          nd.box_result_button([
              _frac(0.465, 0.912, "再开一箱", 150, 30),
          ], REGION)[0] == "one")


# ── 5. 礼袋与小图标点位 ───────────────────────────────────────────────────

def test_bag_points():
    print("[5] 福袋点位")
    pts = nd.box_bag_points(panel_frame(), REGION)
    check("按袋下数字定位出 4 个点", len(pts) == 4, pts)
    check("数字中心上提 0.049×窗高落到袋上",
          all(abs(p[1] - (0.909 - 0.049)) < 0.005 for p in pts), pts)
    check("从左到右排序",
          [round(p[0], 3) for p in pts]
          == sorted(round(p[0], 3) for p in pts), pts)
    check("「7500」（风云令累积大图标）不当袋子",
          all(p[0] > 0.15 for p in pts), pts)
    fallback = nd.box_bag_points([], REGION)
    check("认不到数字退回实测四点", fallback == list(nd.BOX_BAG_POINTS_FRAC), fallback)
    check("实测四点都是四个且 y 在袋子行",
          len(fallback) == 4 and all(abs(p[1] - 0.8601) < 0.01 for p in fallback))


# ── 6. 编排（主路 / 不足五箱 / 诚实失败 / 已空）──────────────────────────

def _install_flow_harness(*, owned=15, times=0, entry_opens=True, entry_unknown=False,
                          stuck_open=False, remaining_unreadable=False,
                          times_stuck=False,
                          bag_popups=True, icon_popups=True, tab_switch=False):
    """把 `_run_weekly_box_flow` 的外部依赖换成状态机桩。"""
    fake, calls = _fake_youli()
    saved = {}
    st = {
        "on_panel": False, "overlay": False, "popup": False,
        "owned": owned, "times": times, "remaining": owned,
        "entry_opens": entry_opens, "stuck_open": stuck_open,
        "unknown": False, "times_stuck": times_stuck,
        "remaining_unreadable": remaining_unreadable,
        "bag_popups": bag_popups, "icon_popups": icon_popups,
        "bag_clicks": 0, "icon_clicks": 0, "five_clicks": 0, "one_clicks": 0,
        "exit_clicks": 0, "panel_opens": 0, "tab_switched": False,
    }

    def put(name, fn):
        mod = _OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    def frame():
        if st["unknown"]:
            return unknown_frame()
        if st["popup"]:
            return popup_frame(owned=st["owned"], times=st["times"])
        if st["overlay"]:
            return overlay_frame(remaining=st["remaining"], times=st["times"],
                                 readable=not st["remaining_unreadable"])
        if st["on_panel"]:
            return panel_frame(owned=st["owned"], times=st["times"])
        return board_frame()

    put("_youli", lambda: fake)

    def fake_read_board(logger, hwnd):
        if tab_switch and not st["tab_switched"]:
            return {
                "results": board_tab_frame(), "image": None, "region": REGION,
                "cards": nd.build_cards([""] * 5, [120.0] * 5), "is_board": True,
            }
        return {
            "results": board_frame(), "image": None, "region": REGION,
            "cards": nd.build_cards([""] * 5, [120.0] * 5), "is_board": True,
        }

    put("read_board", fake_read_board)
    if tab_switch:
        fake._find_point = lambda results, words, rect=None, region_frac=None: (
            {"center": (242, 802)} if "风云令" in "".join(words) else None)

        def fake_tab_click(logger, center):
            st["tab_switched"] = True
            calls["click_screen"].append(tuple(center))
            return True

        fake._click_screen = fake_tab_click
    put("_scan", lambda logger, hwnd: (frame(), None, REGION))
    fake._wait_page = lambda logger, hwnd, predicate, stop_check, timeout: (
        bool(predicate(frame())), frame())

    def fake_click(logger, rect, frac):
        calls["click_frac"].append(tuple(frac))
        x, y = float(frac[0]), float(frac[1])
        if not st["on_panel"] and not st["overlay"]:
            if abs(y - nd.BOX_ENTRY_POINT_FRAC[1]) < 0.05 and x < 0.3:
                st["on_panel"] = st["entry_opens"]
                if entry_unknown:
                    st["unknown"] = True
            return True
        if st["overlay"]:
            if x < 0.35:                        # 退出
                st["exit_clicks"] += 1
                st["overlay"] = False
                st["on_panel"] = True
            elif x > 0.55:                      # 再开五箱
                st["five_clicks"] += 1
                if st["remaining"] >= 5:
                    st["remaining"] -= 5
                    st["owned"] = st["remaining"]
                    st["times"] += 5
            else:                               # 再开一箱
                st["one_clicks"] += 1
                if st["remaining"] >= 1:
                    st["remaining"] -= 1
                    st["owned"] = st["remaining"]
                    st["times"] += 1
            return True
        if y < 0.2:                             # 右上角开宝奖励图标
            st["icon_clicks"] += 1
            if st["icon_popups"]:
                st["popup"] = True
            return True
        if y > 0.8:                             # 左下福袋
            st["bag_clicks"] += 1
            if st["bag_popups"]:
                st["popup"] = True
            return True
        # 面板两颗开箱按钮
        st["panel_opens"] += 1
        if st["stuck_open"] or st["owned"] <= 0:
            return True
        if y < 0.70:
            st["five_clicks_panel"] = st.get("five_clicks_panel", 0) + 1
            n = min(5, st["owned"])
        else:
            st["one_clicks_panel"] = st.get("one_clicks_panel", 0) + 1
            n = 1
        st["owned"] -= n
        if not st["times_stuck"]:
            st["times"] += n
        st["remaining"] = st["owned"]
        st["overlay"] = True
        return True

    fake._click_frac = fake_click

    def fake_dismiss(logger, hwnd, stop_check):
        calls["dismiss"] += 1
        st["popup"] = False
        return None

    fake._dismiss_popups = fake_dismiss

    # ESC 关面板回日课页面（真实实机口径：风云宝箱面板按一次 ESC 就退回青崖书）
    fake._press_escape = lambda logger: (
        calls.__setitem__("escape", calls["escape"] + 1),
        st.__setitem__("on_panel", False),
        st.__setitem__("overlay", False),
        st.__setitem__("popup", False))[0]

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return st, calls, restore


def test_flow_main():
    print("[6] 主路：15 箱 → 开五次/再开五箱 → 退出 → 福袋 + 开宝奖励 → ESC")
    st, calls, restore = _install_flow_harness(owned=15, times=0)
    try:
        ok, msg, gained = nd._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功", ok is True, msg)
    check("算收益", gained is True, msg)
    check("只手开一次（开启五次）", st["panel_opens"] == 1, st["panel_opens"])
    check("再开五箱点了 2 次（10→5→0）", st["five_clicks"] == 2, st["five_clicks"])
    check("没点过「再开一箱」", st["one_clicks"] == 0, st["one_clicks"])
    check("剩 0 箱才点「退出」", st["exit_clicks"] == 1, st["exit_clicks"])
    check("开宝次数 0→15", st["times"] == 15, st["times"])
    check("福袋 4 个都点了", st["bag_clicks"] == 4, st["bag_clicks"])
    check("开宝奖励小图标 3 个都点了", st["icon_clicks"] == 3, st["icon_clicks"])
    check("福袋/图标弹了领奖浮层并关掉（至少 7 次）",
          calls["dismiss"] >= 7, calls["dismiss"])
    check("收尾 ESC 1 次回日课页面", calls["escape"] == 1, calls["escape"])
    check("摘要写明开箱个数与次数变化", "开箱 15 个" in msg and "0→15" in msg, msg)
    check("摘要写明福袋与开宝奖励", "福袋 4 个" in msg and "开宝奖励小图标 3 个" in msg, msg)
    check("摘要写明 ESC 回日课页面", "ESC 回日课页面" in msg, msg)


def test_flow_partial():
    print("[6b] 不足五箱：4 箱 → 开启一次 → 再开一箱 ×3 → 退出")
    st, calls, restore = _install_flow_harness(owned=4, times=20)
    try:
        ok, msg, gained = nd._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功且算收益", ok is True and gained is True, msg)
    check("走的是「开启一次」（不是五次）",
          st.get("one_clicks_panel") == 1 and st.get("five_clicks_panel", 0) == 0,
          st)
    check("再开一箱点了 3 次（3→2→1→0）", st["one_clicks"] == 3, st["one_clicks"])
    check("没点「再开五箱」", st["five_clicks"] == 0, st["five_clicks"])
    check("次数 20→24", st["times"] == 24, st["times"])


def test_flow_already_done():
    print("[6c] 本周已空：0 箱、福袋/图标都没弹层 → 成功但不算收益")
    st, calls, restore = _install_flow_harness(
        owned=0, times=29, bag_popups=False, icon_popups=False)
    try:
        ok, msg, gained = nd._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功", ok is True, msg)
    check("不算收益（空跑不能写成有收益）", gained is False, msg)
    check("0 箱时一个开箱按钮都不点", st["panel_opens"] == 0, st["panel_opens"])
    check("福袋/图标仍然各点一遍（用户口径「小图标都点一下」）",
          st["bag_clicks"] == 4 and st["icon_clicks"] == 3,
          (st["bag_clicks"], st["icon_clicks"]))
    check("摘要点明本周已开完", "本周风云宝箱已开完" in msg, msg)


def test_flow_empty_no_boxes():
    print("[6d] 0 箱空态（12-15 实机：已拥有 0 / 本周开宝次数 0）→ 跳过福袋与小图标")
    st, calls, restore = _install_flow_harness(owned=0, times=0)
    try:
        ok, msg, gained = nd._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功", ok is True, msg)
    check("不算收益", gained is False, msg)
    check("一个开箱按钮都不点", st["panel_opens"] == 0, st["panel_opens"])
    check("不把 300/600/900/1200 风云令里程碑数字当福袋点",
          st["bag_clicks"] == 0, st["bag_clicks"])
    check("不点只会弹物品说明的开宝奖励小图标", st["icon_clicks"] == 0, st["icon_clicks"])
    check("摘要点明无箱可开、跳过福袋/小图标",
          "无箱可开" in msg and "跳过福袋/开宝奖励小图标" in msg, msg)


def test_flow_tab_switch():
    print("[6e] 看板左栏停在秘境宝库页签 → 点「风云令」页签切回再进箱子面板")
    st, calls, restore = _install_flow_harness(owned=15, times=0, tab_switch=True)
    try:
        ok, msg, gained = nd._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功且算收益", ok is True and gained is True, msg)
    check("先点了「风云令」页签切回",
          st["tab_switched"] is True and (242, 802) in calls["click_screen"], calls["click_screen"])
    check("切回后正常开箱（15 箱）", st["times"] == 15, st["times"])


def test_flow_honest_failures():
    print("[7] 诚实失败")
    # 7a 点箱子落到不认识的界面 → ESC 兜底后仍认不出 → 失败并取证
    st, calls, restore = _install_flow_harness(entry_opens=False, entry_unknown=True)
    try:
        ok, msg, gained = nd._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("认不出面板 → 失败", ok is False and gained is False, msg)
    check("失败文案点明面板标记", "风云宝箱面板" in msg, msg)
    check("未知页面按用户口径 ESC 兜底（最多 2 次）",
          calls["escape"] == nd.BOX_ESC_RECOVER_TRIES, calls["escape"])
    check("失败先取证", "进风云宝箱" in calls["record_failure"], calls["record_failure"])

    # 7b 点了开箱按钮但既没出浮层、也没涨次数/箱数归 0 → 失败
    st2, calls2, restore2 = _install_flow_harness(stuck_open=True)
    try:
        ok2, msg2, gained2 = nd._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore2()
    check("按钮点了没反应 → 失败", ok2 is False and gained2 is False, msg2)
    check("失败文案点明「没出开箱结果浮层」", "开箱结果浮层" in msg2, msg2)
    check("失败也先取证", "开启风云宝箱" in calls2["record_failure"],
          calls2["record_failure"])

    # 7c 浮层没写剩余箱数、次数也没涨 → 先点退出收口，再按「没涨」如实失败
    st3, calls3, restore3 = _install_flow_harness(
        remaining_unreadable=True, times_stuck=True)
    try:
        ok3, msg3, gained3 = nd._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore3()
    check("箱数读不到 + 次数没涨 → 失败", ok3 is False and gained3 is False, msg3)
    check("先把浮层「退出」点掉（不盲开）", st3["exit_clicks"] == 1,
          st3["exit_clicks"])
    check("失败文案点明「本周开宝次数」没涨", "本周开宝次数" in msg3, msg3)


def test_flow_disabled_and_exception():
    print("[8] 开关与异常兜底")
    st, calls, restore = _install_flow_harness()
    try:
        ok, msg, gained = nd._do_weekly_box(
            LOG, 777, {"weekly_box": {"enabled": False}}, REGION, None, None)
    finally:
        restore()
    check("weekly_box.enabled=false → 跳过且不失败", ok is True and gained is False, msg)
    check("跳过时一下都不点", calls["click_frac"] == [], calls["click_frac"])

    st2, calls2, restore2 = _install_flow_harness()
    saved = nd_weekly_box.box_entry_point

    def boom(*_a, **_k):
        raise RuntimeError("模拟入口解析炸了")

    nd_weekly_box.box_entry_point = boom
    try:
        raised = None
        try:
            ok2, msg2, gained2 = nd._do_weekly_box(LOG, 777, {}, REGION, None, None)
        except Exception as exc:  # noqa: BLE001 - 这里就是要证明它不该抛
            raised = exc
            ok2, msg2, _gained2 = True, "", True
    finally:
        nd_weekly_box.box_entry_point = saved
        restore2()
    check("子流程异常不抛出 _do_weekly_box", raised is None, raised)
    check("异常转成失败文案", ok2 is False and "风云宝箱子流程异常" in msg2, msg2)
    check("异常也先取证",
          any("异常" in str(s) for s in calls2["record_failure"]),
          calls2["record_failure"])


# ── 9. 接线 ───────────────────────────────────────────────────────────────

def test_wiring():
    print("[9] 接线")
    runtime_dir = PROJECT_ROOT / "src" / "game_auto" / "runtime"
    daily_src = (runtime_dir / "nshm_daily.py").read_text(encoding="utf-8")
    box_src = (runtime_dir / "nshm_daily_weekly_box.py").read_text(encoding="utf-8")
    check("看板有风云宝箱入口函数", "def _do_weekly_box(" in box_src)
    check("风云宝箱排在风云狂欢礼之前、五卡轮转之前",
          0 <= daily_src.find("box_ok, box_detail, box_gained = weekly_box._do_weekly_box(")
          < daily_src.find(
              "carnival_ok, carnival_detail, carnival_gained = carnival._do_carnival_gift(")
          < daily_src.find("board_mod.plan_next_action("))
    check("风云宝箱失败不阻断五卡（只记摘要）",
          "风云宝箱{'完成' if box_ok else '失败'}" in daily_src)
    check("收益口径含风云宝箱", "box_gained" in daily_src)
    check("未知界面 ESC 兜底已定义", "def _escape_recover(" in box_src)
    check("判据函数已定义", "def _is_box_page(" in box_src
          and "def _is_box_result_page(" in box_src)
    check("取证仍走统一入口",
          "record_flow_failure" not in daily_src
          and "record_flow_failure" not in box_src)

    import suite_page_judgement_policy as policy
    check("风云宝箱面板判页已登记",
          ("nshm_daily_weekly_box.py", "_is_box_page") in policy.REGISTRY)
    check("开箱结果浮层判页已登记",
          ("nshm_daily_weekly_box.py", "_is_box_result_page") in policy.REGISTRY)

    import json
    example = json.loads((PROJECT_ROOT / "flow_configs.example.json").read_text(encoding="utf-8"))
    steps = (example.get("NSHM_DAILY") or {}).get("steps") or []
    check("示例配置仍是看板动作（风云宝箱不需要新增步骤/流程键）",
          steps and steps[0].get("action") == "nshm_daily", steps[:1])


def main():
    test_page_judgement()
    test_entry_point()
    test_counts()
    test_buttons()
    test_bag_points()
    test_flow_main()
    test_flow_partial()
    test_flow_already_done()
    test_flow_empty_no_boxes()
    test_flow_tab_switch()
    test_flow_honest_failures()
    test_flow_disabled_and_exception()
    test_wiring()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项:")
        for item in FAILURES:
            print("  -", item)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
