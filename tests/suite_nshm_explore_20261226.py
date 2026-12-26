# -*- coding: utf-8 -*-
"""逆水寒手游「探域寻珍」回归（2026-12-26 建立）。

用户 12-26 口径：「逆水寒日课页面，探域寻珍达到了8/8的节点，点一下，再点击领取即可。」
两张 1919×1079 实机截图经 onnxocr v6 核对：
- 看板：右下角「探域寻珍」标签中心 (0.7384, 0.8309)，进度角标「8/8」中心 (0.7566, 0.9458)
  （conf 0.998；4/8 时在 (0.7379, 0.9476)，conf 0.992）。
- 探域寻珍页面：左上标题「探域寻珍」、地图规则「起点」「每达7000」「每达500」
  「自动解锁」「关隘」、4/8 节点「已领」、8/8 节点「可领取」气泡中心 (0.6991, 0.2034)
  （conf 1.000），下方节点宝箱底座中心约 (0.686, 0.350)。

本套件覆盖 `runtime/nshm_daily_explore.py` 的判据与编排，全部打桩：不读 flow_configs.json、
不碰真实窗口/OCR/鼠标键盘、不写生产库；`GAMEAUTO_NSHM_REAL_FRAMES=1` 时可追加真机参考帧回放。

跑法：.venv\\Scripts\\python.exe tests\\suite_nshm_explore_20261226.py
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
    nshm_daily_carnival as nd_carnival,
    nshm_daily_common as nd_common,
    nshm_daily_explore as nd_explore,
    nshm_daily_favor as nd_favor,
    nshm_daily_moments as nd_moments,
    nshm_daily_photo as nd_photo,
    nshm_daily_progress as nd_progress,
    nshm_daily_town as nd_town,
    nshm_daily_weekly_activity as nd_weekly_activity,
    nshm_daily_weekly_box as nd_weekly_box,
    nshm_daily_youli as nd_youli,
)

_OWNERS = {
    "_youli": nd_common, "_scan": nd_common, "_click_frac": nd_common,
    "_sleep": nd_common, "_press_escape": nd_common,
    "read_board": nd_board, "_ensure_board": nd_board, "_claim_one": nd_board,
    "_refresh_card": nd_board, "_claim_progress_100": nd_progress,
    "_do_weekly_box": nd_weekly_box, "_do_carnival_gift": nd_carnival,
    "_do_weekly_activity": nd_weekly_activity, "_do_explore": nd_explore,
    "_do_youli": nd_youli, "_do_town": nd_town, "_do_moments": nd_moments,
    "_do_favor": nd_favor, "_do_photo": nd_photo,
}

FAILURES = []
LOG = logging.getLogger("nshm_explore_test")
LOG.setLevel(logging.CRITICAL)

REGION = (0, 0, 1919, 1079)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


def ocr(text, cx, cy, w=40, h=20, conf=0.95):
    return {
        "text": text,
        "confidence": conf,
        "box": (int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)),
        "center": (int(cx), int(cy)),
    }


def _frac(x, y, text, w=60, h=28, conf=0.99):
    return ocr(text, x * REGION[2], y * REGION[3], w, h, conf=conf)


def board_frame(progress="8/8", *, label_text="探域寻珍", badge_x=0.7566):
    """青崖书看板底栏实机框快照（含周活跃奖励与风云狂欢礼作互斥干扰）。"""
    items = [
        _frac(0.1100, 0.0542, "青崖书", 140, 50),
        _frac(0.3319, 0.1307, "活力"),
        _frac(0.1678, 0.1497, "本周风云宝箱", 200, 38),
        _frac(0.3340, 0.4495, "推荐"),
        _frac(0.1344, 0.8346, "日课点进度>", 180, 30),
        _frac(0.2819, 0.8327, "周活跃奖励", 160, 34),
        _frac(0.5972, 0.9467, "600/500", 140, 34),
        _frac(0.6592, 0.9476, "500", 70, 34),
        _frac(0.8640, 0.8318, "风云狂欢礼", 170, 38),
        _frac(0.9030, 0.9430, "5/1", 60, 30),
    ]
    if label_text:
        items.append(_frac(0.7384, 0.8309, label_text, 140, 34))
    if progress is not None:
        items.append(_frac(badge_x, 0.9458, progress, 62, 28, conf=0.998))
    return items


def explore_frame(*, claimable=True, four_claimed=True):
    """探域寻珍页面实机框快照（依据 1919×1079 实帧 OCR 输出）。"""
    items = [
        _frac(0.6425, 0.0751, "紫气东来，鹤鸣", 160, 26),
        _frac(0.2251, 0.2340, "探域寻珍。", 680, 190, conf=0.93),
        _frac(0.2006, 0.3726, "每周风云宝箱/风云礼袋开启次数达到24", 500, 32),
        _frac(0.1959, 0.4106, "和获得周活全部奖励时，都可自动解锁", 500, 32),
        _frac(0.1959, 0.4495, "一个【关隘】，解锁四个和八个【关隘", 500, 32),
        _frac(0.1391, 0.4889, "时可获得丰厚奖励。", 260, 26),
        _frac(0.3801, 0.4527, "起点", 120, 60),
        _frac(0.0928, 0.5876, "风云令", 120, 44),
        _frac(0.1063, 0.6478, "每达7000", 140, 32),
        _frac(0.0943, 0.7414, "周活跃", 120, 38),
        _frac(0.1032, 0.8054, "每达500", 130, 32),
        _frac(0.7186, 0.2739, "武蕴提升", 120, 32),
        _frac(0.6274, 0.4328, "纹玉(限)", 110, 38),
        _frac(0.7337, 0.4328, "罗彩加速", 110, 32),
        _frac(0.9153, 0.6001, "纹玉(限)", 110, 38),
        _frac(0.8499, 0.7683, "内功提升", 120, 32),
        _frac(0.9369, 0.7674, "罗彩加速", 120, 32),
    ]
    if claimable:
        items.append(_frac(0.6991, 0.2034, "可领取", 100, 42, conf=1.0))
    else:
        items.append(_frac(0.6900, 0.3500, "已领", 60, 30, conf=0.99))
    if four_claimed:
        items.append(_frac(0.9098, 0.6932, "已领", 56, 30, conf=0.993))
    else:
        items.append(_frac(0.9150, 0.5460, "可领取", 100, 42, conf=1.0))
    return items


def _fake_youli():
    calls = {"click_frac": [], "escape": 0, "sleep": 0.0, "dismiss": 0,
             "back": 0, "record_failure": []}

    def _texts(results):
        return [nd._norm(str(r.get("text") or "")) for r in (results or [])
                if float(r.get("confidence") or 0) >= 0.5]

    def _is_qingyashu_page(results):
        ts = _texts(results)
        return "青崖书" in ts and any(w in ts for w in ("活力", "推荐", "日课点进度"))

    fake = types.SimpleNamespace(
        REWARD_POPUP_TEXTS=("恭喜获得", "获得物品"),
        BLANK_CLOSE_TEXTS=("点击空白",),
        _norm=lambda t: "".join(str(t or "").split()).lower(),
        _texts=_texts,
        _count_markers=lambda ts, ws: sum(1 for w in ws if any(nd._norm(w) in t for t in ts)),
        _hit=lambda ts, ws: any(any(nd._norm(w) in t for t in ts) for w in ws),
        _is_qingyashu_page=_is_qingyashu_page,
        _is_main_world=lambda results: any(nd._norm("跳跃") in t for t in _texts(results)),
        _rect=lambda hwnd: REGION,
        _stopped=lambda chk: bool(chk and chk()),
        _sleep=lambda sec, chk=None: (calls.__setitem__("sleep", calls["sleep"] + sec), True)[1],
        _click_frac=lambda logger, rect, frac: (calls["click_frac"].append(tuple(frac)), True)[1],
        _press_escape=lambda logger: calls.__setitem__("escape", calls["escape"] + 1),
        _dismiss_popups=lambda logger, hwnd, stop_check: calls.__setitem__(
            "dismiss", calls["dismiss"] + 1),
        _back_to_main_world=lambda logger, hwnd, stop_check: (
            calls.__setitem__("back", calls["back"] + 1), (True, "已回大世界", []))[1],
        _record_failure=lambda logger, hwnd, stage, detail, results, **kw: calls[
            "record_failure"].append(stage),
    )
    return fake, calls


def _install_explore_harness(*, progress="8/8", entry_opens=True, entry_unknown=False,
                             claimable=True, four_claimed=True, click_mode="bubble",
                             popup_on_claim=True, stuck_claim=False, fail_click=False,
                             fail_exit_esc=False, exit_close_btn_works=True,
                             esc_drops_to_main=False, no_region=False):
    """把 `_run_explore_flow` 的外部依赖换成状态机桩。"""
    fake, calls = _fake_youli()
    saved = {}
    st = {
        "scene": "board",
        "popup": False,
        "claimable": claimable,
        "four_claimed": four_claimed,
        "ensure_board_calls": 0,
    }

    def put(name, fn):
        mod = _OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    def current_frame():
        if st["scene"] == "board":
            return board_frame(progress=progress)
        if st["scene"] == "explore":
            items = explore_frame(claimable=st["claimable"], four_claimed=st["four_claimed"])
            if st["popup"]:
                items = items + [
                    _frac(0.50, 0.30, "恭喜获得", 180, 40),
                    _frac(0.50, 0.88, "点击空白处关闭界面", 260, 36),
                ]
            return items
        if st["scene"] == "main":
            return [_frac(0.10, 0.80, "跳跃"), _frac(0.15, 0.80, "冲刺")]
        return [_frac(0.50, 0.50, "未知动画帧")]

    def fake_scan(logger, hwnd):
        if no_region:
            return current_frame(), None, None
        return current_frame(), None, REGION

    def fake_read_board(logger, hwnd):
        return {
            "results": board_frame(progress=progress),
            "image": None,
            "region": None if no_region else REGION,
            "cards": nd.build_cards([""] * 5, [120.0] * 5),
            "is_board": True,
        }

    def fake_ensure_board(logger, hwnd, step, stop_check):
        st["ensure_board_calls"] += 1
        st["scene"] = "board"
        return True, "青崖书已打开"

    def fake_wait(logger, hwnd, predicate, stop_check, timeout, what=""):
        frame = current_frame()
        return bool(predicate(frame)), frame

    def fake_click(logger, rect, frac):
        calls["click_frac"].append(tuple(frac))
        if fail_click:
            return False
        fx, fy = float(frac[0]), float(frac[1])
        if st["scene"] == "board":
            entry = nd_explore.explore_entry_point(board_frame(progress=progress), REGION)
            if abs(fx - entry[0]) < 0.05 and abs(fy - entry[1]) < 0.05:
                if entry_opens:
                    st["scene"] = "explore"
                elif entry_unknown:
                    st["scene"] = "unknown"
            return True
        if st["scene"] == "explore":
            if st["popup"]:
                return True
            if abs(fx - nd_explore.EXPLORE_CLOSE_BTN_FRAC[0]) < 0.04 and abs(
                fy - nd_explore.EXPLORE_CLOSE_BTN_FRAC[1]
            ) < 0.04:
                if exit_close_btn_works:
                    st["scene"] = "board"
                return True
            if stuck_claim:
                return True
            # 8/8 节点判定：bubble 在 (0.6991, 0.2034)，chest 在 (0.6861, 0.3504)
            hit_bubble = abs(fx - 0.6991) < 0.03 and abs(fy - 0.2034) < 0.03
            chest = nd_explore.explore_chest_point((0.6991, 0.2034))
            hit_chest = abs(fx - chest[0]) < 0.03 and abs(fy - chest[1]) < 0.03
            should_claim = (
                (click_mode == "bubble" and hit_bubble)
                or (click_mode == "chest" and hit_chest)
            )
            if should_claim and st["claimable"]:
                st["claimable"] = False
                if popup_on_claim:
                    st["popup"] = True
                return True
            # 4/8 节点（若测试未领态）
            if st["four_claimed"] is False:
                hit_4_b = abs(fx - 0.9150) < 0.03 and abs(fy - 0.5460) < 0.03
                chest4 = nd_explore.explore_chest_point((0.9150, 0.5460))
                hit_4_c = abs(fx - chest4[0]) < 0.03 and abs(fy - chest4[1]) < 0.03
                if (click_mode == "bubble" and hit_4_b) or (click_mode == "chest" and hit_4_c):
                    st["four_claimed"] = True
                    if popup_on_claim:
                        st["popup"] = True
                    return True
        return True

    def fake_escape(logger):
        calls["escape"] += 1
        if st["scene"] == "unknown":
            st["scene"] = "board"
        elif st["scene"] == "explore" and not fail_exit_esc:
            st["scene"] = "main" if esc_drops_to_main else "board"

    def fake_dismiss(logger, hwnd, stop_check):
        calls["dismiss"] += 1
        st["popup"] = False
        return current_frame()

    fake._wait_page = fake_wait
    fake._dismiss_popups = fake_dismiss
    put("_youli", lambda: fake)
    put("_scan", fake_scan)
    put("_click_frac", fake_click)
    put("_press_escape", fake_escape)
    put("_sleep", lambda sec, chk=None: (calls.__setitem__("sleep", calls["sleep"] + sec), True)[1])
    put("read_board", fake_read_board)
    put("_ensure_board", fake_ensure_board)

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return st, calls, restore


# ── 1. 判页互斥 ───────────────────────────────────────────────────────────

def test_page_judgement():
    print("[1] 探域寻珍页面判据")
    fake, _ = _fake_youli()
    orig = nd_common._youli
    nd_common._youli = lambda: fake
    try:
        check("探域寻珍实机帧判 True", nd_explore._is_explore_page(explore_frame()) is True)
        check("已领完帧（无「可领取」无「武蕴提升」）仍判 True",
              nd_explore._is_explore_page(explore_frame(claimable=False)) is True)
        check("青崖书看板（含「探域寻珍」「本周风云宝箱」）不判成探域寻珍页",
              nd_explore._is_explore_page(board_frame()) is False)
        check("单靠「探域寻珍」标题不判 True",
              nd_explore._is_explore_page([_frac(0.225, 0.234, "探域寻珍")]) is False)
        check("单个专属词不判 True",
              nd_explore._is_explore_page([_frac(0.38, 0.45, "起点")]) is False)
        check("单行同时含「解锁四个和八个」「关隘」不重复计数成 2",
              nd_explore._is_explore_page(
                  [_frac(0.20, 0.45, "一个【关隘】，解锁四个和八个【关隘")]) is False)
        check("风云狂欢礼面板（含「获得7000风云令」）不串页",
              nd_explore._is_explore_page([
                  _frac(0.50, 0.16, "本周已获得升级次数3/5"),
                  _frac(0.50, 0.20, "获得7000风云令(0/1)"),
                  _frac(0.16, 0.54, "当前礼包"),
              ]) is False)
    finally:
        nd_common._youli = orig


# ── 2. 进度角标解析 ───────────────────────────────────────────────────────

def test_badge():
    print("[2] 进度角标解析")
    check("「8/8」→ (8, 8)",
          nd_explore.explore_badge(board_frame(progress="8/8"), REGION) == (8, 8))
    check("「4/8」→ (4, 8)",
          nd_explore.explore_badge(board_frame(progress="4/8", badge_x=0.7379), REGION) == (4, 8))
    check("「5/8」→ (5, 8)",
          nd_explore.explore_badge(board_frame(progress="5/8"), REGION) == (5, 8))
    check("左侧「600/500」与右侧「5/1」都不串读",
          nd_explore.explore_badge(board_frame(progress=None), REGION) is None)
    check("低置信度不算",
          nd_explore.explore_badge([_frac(0.7566, 0.9458, "8/8", conf=0.2)], REGION) is None)
    check("region=None → None", nd_explore.explore_badge(board_frame(), None) is None)


# ── 3. 入口定位 ───────────────────────────────────────────────────────────

def test_entry_point():
    print("[3] 入口定位")
    pt = nd_explore.explore_entry_point(board_frame(), REGION)
    check("认到「探域寻珍」落到标签下方箱子",
          abs(pt[0] - 0.7384) < 0.005 and abs(pt[1] - (0.8309 + 0.065)) < 0.005, pt)
    pt_sym = nd_explore.explore_entry_point(board_frame(label_text="探域寻珍≥"), REGION)
    check("带「≥」后缀也能认出入口",
          abs(pt_sym[0] - 0.7384) < 0.005, pt_sym)
    fb = nd_explore.explore_entry_point(explore_frame(), REGION)
    check("别的页面上的「探域寻珍」标题不认作入口（退回实测比例）",
          fb == nd_explore.EXPLORE_ENTRY_POINT_FRAC, fb)
    check("region=None 退回实测比例",
          nd_explore.explore_entry_point(board_frame(), None) == nd_explore.EXPLORE_ENTRY_POINT_FRAC)


# ── 4. 可领取气泡与宝箱底座点位 ───────────────────────────────────────────

def test_claim_points():
    print("[4] 可领取气泡与宝箱底座点位")
    pts = nd_explore.explore_claim_points(explore_frame(claimable=True, four_claimed=True), REGION)
    check("实机帧只认出 1 个「可领取」", len(pts) == 1, pts)
    if pts:
        check("气泡中心命中 (0.6991, 0.2034)",
              abs(pts[0][0] - 0.6991) < 1e-3 and abs(pts[0][1] - 0.2034) < 1e-3, pts[0])
        chest = nd_explore.explore_chest_point(pts[0])
        check("下方宝箱底座落在 (0.6861, 0.3504)",
              abs(chest[0] - 0.6861) < 1e-3 and abs(chest[1] - 0.3504) < 1e-3, chest)
    check("全已领时返回空列表",
          nd_explore.explore_claim_points(explore_frame(claimable=False, four_claimed=True), REGION)
          == [])
    multi = nd_explore.explore_claim_points(
        explore_frame(claimable=True, four_claimed=False), REGION)
    check("两个可领节点按从左到右排序",
          len(multi) == 2 and multi[0][0] < multi[1][0], multi)
    noise = [
        _frac(0.6991, 0.2034, "不可领取", 120, 36),
        _frac(0.6991, 0.2034, "已领取", 100, 36),
        _frac(0.6991, 0.2034, "点击此处可领取奖励", 200, 36),
        _frac(0.2000, 0.2034, "可领取", 100, 36),
        _frac(0.6991, 0.2034, "可领取", 100, 36, conf=0.2),
    ]
    check("「不可领取」「已领取」长句、区域外、低置信度全部排除",
          nd_explore.explore_claim_points(noise, REGION) == [],
          nd_explore.explore_claim_points(noise, REGION))
    check("宝箱底座坐标钳位不越界",
          nd_explore.explore_chest_point((0.001, 0.99)) == (0.005, 0.995))


# ── 5. 主路与兜底 ─────────────────────────────────────────────────────────

def test_flow_main_and_chest_fallback():
    print("[5] 主路：8/8 点入 → 点「可领取」直接到账（弹窗/气泡消失）")
    st, calls, restore = _install_explore_harness(click_mode="bubble", popup_on_claim=True)
    try:
        ok, msg, gained = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("气泡直接领取：成功且算收益", ok is True and gained is True, msg)
    check("点了入口 1 次 + 可领取 1 次", len(calls["click_frac"]) == 2, calls["click_frac"])
    check("弹出领奖浮层并关闭", calls["dismiss"] == 1, calls["dismiss"])
    check("ESC 退回青崖书看板", calls["escape"] == 1 and st["scene"] == "board", (calls, st))
    check("无失败取证", calls["record_failure"] == [], calls["record_failure"])

    st2, calls2, restore2 = _install_explore_harness(click_mode="bubble", popup_on_claim=False)
    try:
        ok2, msg2, gained2 = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore2()
    check("无弹窗但气泡消失：同样确认到账", ok2 is True and gained2 is True, msg2)
    check("只点 1 次可领取", len(calls2["click_frac"]) == 2, calls2["click_frac"])

    print("[6] 气泡无响应兜底：点完气泡没变化 → 补点一次下方宝箱底座到账")
    st3, calls3, restore3 = _install_explore_harness(click_mode="chest", popup_on_claim=True)
    try:
        ok3, msg3, gained3 = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore3()
    check("宝箱底座兜底成功并算收益", ok3 is True and gained3 is True, msg3)
    check("共点击 3 次（入口 + 气泡 + 宝箱底座）", len(calls3["click_frac"]) == 3, calls3["click_frac"])
    check("点击次数写明 2 次（气泡+宝箱）", "到账 1 个" in msg3 and "点击 2 次" in msg3, msg3)


# ── 7. 跳过场景 ───────────────────────────────────────────────────────────

def test_flow_skips():
    print("[7] 跳过场景：未满 8/8 / 读不到进度 / 已全部「已领」")
    for label, kwargs in (
        ("4/8 未满跳过", {"progress": "4/8"}),
        ("5/8 未满跳过", {"progress": "5/8"}),
        ("角标读不到跳过", {"progress": None}),
    ):
        st, calls, restore = _install_explore_harness(**kwargs)
        try:
            ok, msg, gained = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
        finally:
            restore()
        check(f"{label}：ok=True 且不算收益", ok is True and gained is False, msg)
        check(f"{label}：一下都不点", calls["click_frac"] == [], calls["click_frac"])
        check(f"{label}：无失败取证", calls["record_failure"] == [], calls["record_failure"])

    st4, calls4, restore4 = _install_explore_harness(progress="8/8", claimable=False)
    try:
        ok4, msg4, gained4 = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore4()
    check("8/8 但页面已全领：ok=True 且不算收益", ok4 is True and gained4 is False, msg4)
    check("只点 1 次入口进入查看后直接 ESC 回看板",
          len(calls4["click_frac"]) == 1 and calls4["escape"] == 1 and st4["scene"] == "board",
          (calls4, st4))
    check("摘要写明已领完", "已领完" in msg4, msg4)


# ── 8. 诚实失败与收尾恢复 ─────────────────────────────────────────────────

def test_flow_honest_failures_and_recovery():
    print("[8] 诚实失败与收尾恢复")
    # 8a 气泡与宝箱底座都点不动 → 如实失败 + 取证 + 退回看板
    st, calls, restore = _install_explore_harness(stuck_claim=True)
    try:
        ok, msg, gained = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("气泡和宝箱都点不动 → 失败", ok is False and gained is False, msg)
    check("只尝试 1 轮（入口 + 气泡 + 宝箱 = 3 次，不无限连点）",
          len(calls["click_frac"]) == 3, calls["click_frac"])
    check("失败先取证（探域寻珍领取）", "探域寻珍领取" in calls["record_failure"],
          calls["record_failure"])
    check("失败后仍退回青崖书看板", st["scene"] == "board", st["scene"])

    # 8b 点入口没进到探域寻珍页 → ESC 兜底并取证 + 回看板
    st2, calls2, restore2 = _install_explore_harness(entry_opens=False, entry_unknown=True)
    try:
        ok2, msg2, gained2 = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore2()
    check("进不去探域寻珍 → 失败", ok2 is False and gained2 is False, msg2)
    check("失败先取证（进探域寻珍）", "进探域寻珍" in calls2["record_failure"],
          calls2["record_failure"])
    check("未知页面 ESC 兜底", calls2["escape"] >= 1, calls2["escape"])

    # 8c 点击被前台闸拦
    st3, calls3, restore3 = _install_explore_harness(fail_click=True)
    try:
        ok3, msg3, gained3 = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore3()
    check("点击失败 → 失败并取证",
          ok3 is False and gained3 is False and "进探域寻珍" in calls3["record_failure"],
          (ok3, msg3, calls3["record_failure"]))

    # 8d ESC 两次仍停探域寻珍 → 点右上角 X 成功退回
    st4, calls4, restore4 = _install_explore_harness(fail_exit_esc=True, exit_close_btn_works=True)
    try:
        ok4, msg4, gained4 = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore4()
    check("ESC 失效时右上角 X 兜底退回看板",
          ok4 is True and gained4 is True and st4["scene"] == "board", (ok4, msg4, st4))
    check("确实点过右上角 X",
          any(abs(f[0] - nd_explore.EXPLORE_CLOSE_BTN_FRAC[0]) < 1e-4 for f in calls4["click_frac"]),
          calls4["click_frac"])

    # 8e ESC 失效且 X 也失效 → 诚实失败并取证
    st5, calls5, restore5 = _install_explore_harness(fail_exit_esc=True, exit_close_btn_works=False)
    try:
        ok5, msg5, gained5 = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore5()
    check("关闭失败 → 如实失败并取证",
          ok5 is False and gained5 is False and "探域寻珍收尾" in calls5["record_failure"],
          (ok5, msg5, calls5["record_failure"]))

    # 8f ESC 退太远落回大世界 → 调用 _ensure_board 重开青崖书
    st6, calls6, restore6 = _install_explore_harness(esc_drops_to_main=True)
    try:
        ok6, msg6, gained6 = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
    finally:
        restore6()
    check("退到大世界后自动 _ensure_board 回到看板",
          ok6 is True and gained6 is True and st6["ensure_board_calls"] == 1
          and st6["scene"] == "board", (ok6, msg6, st6))

    # 8g 用户停止
    st7, calls7, restore7 = _install_explore_harness()
    try:
        ok7, msg7, gained7 = nd_explore._do_explore(LOG, 777, {}, REGION, lambda: True, None)
    finally:
        restore7()
    check("stop_check=True → 用户停止",
          ok7 is False and msg7 == "用户停止" and gained7 is False, msg7)
    check("停止时不点", calls7["click_frac"] == [], calls7["click_frac"])


# ── 9. 开关与异常兜底 ─────────────────────────────────────────────────────

def test_disabled_and_exception():
    print("[9] 开关与异常兜底")
    st, calls, restore = _install_explore_harness()
    try:
        ok, msg, gained = nd_explore._do_explore(
            LOG, 777, {"explore": {"enabled": False}}, REGION, None, None)
    finally:
        restore()
    check("explore.enabled=false → 跳过且不算收益", ok is True and gained is False, msg)
    check("跳过时一下都不点", calls["click_frac"] == [], calls["click_frac"])

    st2, calls2, restore2 = _install_explore_harness()
    saved_fn = nd_explore.explore_badge

    def boom(*_a, **_k):
        raise RuntimeError("模拟探域寻珍角标解析炸了")

    nd_explore.explore_badge = boom
    try:
        raised = None
        try:
            ok2, msg2, gained2 = nd_explore._do_explore(LOG, 777, {}, REGION, None, None)
        except Exception as exc:  # noqa: BLE001
            raised = exc
            ok2, msg2, gained2 = True, "", True
    finally:
        nd_explore.explore_badge = saved_fn
        restore2()
    check("异常不抛出 _do_explore", raised is None, raised)
    check("异常转成失败文案",
          ok2 is False and gained2 is False and "探域寻珍子流程异常" in msg2, msg2)
    check("异常先取证",
          any("异常" in str(s) for s in calls2["record_failure"]), calls2["record_failure"])


# ── 10. 看板编排接线与策略登记 ────────────────────────────────────────────

def _install_board_harness(*, explore_result):
    fake, calls = _fake_youli()
    order = []
    saved = {}
    board = {
        "results": board_frame("8/8"), "image": None, "region": REGION,
        "cards": nd.build_cards(["竞技", "", "", "", ""], [120.0] * 5, [False] * 5),
        "is_board": True,
    }

    def put(name, fn):
        mod = _OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    put("_youli", lambda: fake)
    put("_ensure_board", lambda logger, hwnd, step, stop_check: (
        order.append("board"), (True, "青崖书已打开"))[1])
    put("read_board", lambda logger, hwnd: (order.append("read"), board)[1])
    put("_do_weekly_box", lambda logger, hwnd, step, rect, stop_check, deadline=None: (
        order.append("weekly_box"), (True, "本周风云宝箱已开完", False))[1])
    put("_do_carnival_gift", lambda logger, hwnd, step, rect, stop_check, deadline=None: (
        order.append("carnival"), (True, "本周风云狂欢礼已领完", False))[1])
    put("_claim_one", lambda logger, hwnd, rect, card, stop_check: (
        order.append(f"claim{card['slot']}"), (False, "不可领"))[1])
    put("_refresh_card", lambda logger, hwnd, rect, card, stop_check: (
        order.append(f"refresh{card['slot']}"), (False, "卡名没变", ""))[1])
    put("_claim_progress_100", lambda logger, hwnd, rect, stop_check: (
        order.append("progress100"), (True, "100 进度奖励已领取"))[1])
    put("_do_weekly_activity", lambda logger, hwnd, step, rect, stop_check, deadline=None: (
        order.append("weekly_activity"), (True, "周活跃奖励未见可领取节点", False))[1])
    put("_do_explore", lambda logger, hwnd, step, rect, stop_check, deadline=None: (
        order.append("explore"), explore_result)[1])

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return order, calls, restore


def test_wiring():
    print("[10] 看板编排接线与页面策略登记")
    order, calls, restore = _install_board_harness(
        explore_result=(True, "已领取探域寻珍 8/8 奖励（到账 1 个，点击 1 次）", True))
    try:
        ok, msg = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 4})
    finally:
        restore()
    check("探域寻珍排在周活跃奖励之后、收尾 read_board 之前",
          "weekly_activity" in order and "explore" in order
          and order.index("weekly_activity") < order.index("explore")
          and order[-1] == "read", order)
    check("探域寻珍收益计入 did_anything（卡片无收益仍判完成）",
          ok is True and msg.startswith("日课完成"), msg)
    check("摘要带探域寻珍完成", "探域寻珍完成（已领取探域寻珍 8/8" in msg, msg)
    check("收尾照常回大世界", calls["back"] == 1, calls)

    # 跳过不算收益
    _o2, _c2, restore2 = _install_board_harness(
        explore_result=(True, "探域寻珍进度 4/8，未达 8/8，跳过", False))
    try:
        ok2, msg2 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 4})
    finally:
        restore2()
    check("探域寻珍未达跳过不算收益 → 零收益仍判未完成",
          ok2 is False and msg2.startswith("日课未完成"), msg2)

    # 失败记入未完成原因
    _o3, calls3, restore3 = _install_board_harness(
        explore_result=(False, "点了 2 次探域寻珍领取，既没出领奖浮层、「可领取」气泡也没消失", False))
    try:
        ok3, msg3 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 4})
    finally:
        restore3()
    check("探域寻珍失败 → 整轮判未完成",
          ok3 is False and msg3.startswith("日课未完成"), msg3)
    check("摘要写探域寻珍失败", "探域寻珍失败（点了 2 次探域寻珍领取" in msg3, msg3)
    check("失败后照常回大世界", calls3["back"] == 1, calls3)

    import suite_page_judgement_policy as policy
    check("探域寻珍判页已登记到策略表",
          ("nshm_daily_explore.py", "_is_explore_page") in policy.REGISTRY)


# ── 11. 真机帧回放（显式开关）──────────────────────────────────────────────

def test_real_frames():
    print("[11] 真机帧回放：真实 OCR 引擎 + data/artifacts 参考帧")
    if os.environ.get("GAMEAUTO_NSHM_REAL_FRAMES") != "1":
        print("  SKIP 未设置 GAMEAUTO_NSHM_REAL_FRAMES=1（默认快回归不付引擎冷启动成本）")
        return
    ref_dir = PROJECT_ROOT / "data" / "artifacts"
    board_name = "ref_nshm_explore_board_20261226.png"
    page_name = "ref_nshm_explore_page_20261226.png"
    missing = [n for n in (board_name, page_name) if not (ref_dir / n).is_file()]
    if missing:
        print(f"  SKIP 参考帧不在 {ref_dir}：{missing}")
        return
    import numpy as np
    from PIL import Image

    from game_auto.runtime import ocr_click_tester as oct

    engine = oct._get_onnxocr_engine(LOG)
    if engine is None:
        print("  SKIP onnxocr v6 引擎不可用")
        return

    def ocr_file(name):
        image = Image.open(ref_dir / name).convert("RGB")
        result, _ = engine(np.asarray(image))
        raw = []
        for box, text, conf in result:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            raw.append({
                "text": text, "confidence": float(conf),
                "box": (min(xs), min(ys), max(xs), max(ys)),
                "center": ((min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2),
            })
        return raw, (0, 0, image.width, image.height)

    b_raw, b_reg = ocr_file(board_name)
    check("真实帧·看板不判成探域寻珍页", nd_explore._is_explore_page(b_raw) is False)
    check("真实帧·看板认出 8/8 角标",
          nd_explore.explore_badge(b_raw, b_reg) == (8, 8),
          nd_explore.explore_badge(b_raw, b_reg))
    ep = nd_explore.explore_entry_point(b_raw, b_reg)
    check("真实帧·入口点击点落在探域寻珍箱子内",
          0.70 < ep[0] < 0.78 and 0.87 < ep[1] < 0.93, ep)

    p_raw, p_reg = ocr_file(page_name)
    check("真实帧·探域寻珍页判 True", nd_explore._is_explore_page(p_raw) is True)
    pts = nd_explore.explore_claim_points(p_raw, p_reg)
    check("真实帧·探域寻珍页认出 1 个可领取气泡", len(pts) == 1, pts)
    if pts:
        check("真实帧·可领取在 8/8 节点上方",
              abs(pts[0][0] - 0.699) < 0.02 and abs(pts[0][1] - 0.203) < 0.02, pts[0])


def main():
    test_page_judgement()
    test_badge()
    test_entry_point()
    test_claim_points()
    test_flow_main_and_chest_fallback()
    test_flow_skips()
    test_flow_honest_failures_and_recovery()
    test_disabled_and_exception()
    test_wiring()
    test_real_frames()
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
