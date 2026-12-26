# -*- coding: utf-8 -*-
"""逆水寒手游「周活跃奖励」回归（2026-12-15 建立）。

用户 12-15 口径：「每天日课领完可以领周活跃奖励，一天 100，一周最多 500」。
两张 1919×1079 手采帧（已存 `data/artifacts/ref_nshm_weekly_activity_claimable_20261215.png`
与 `ref_nshm_weekly_activity_claimed_20261215.png`）：青崖书看板底部「周活跃奖励」进度条
（100/200/300/400/500 五个节点），可领节点图标上方挂「可领取」气泡（实帧 OCR 中心
(723,882)，conf 1.00）；领完气泡消失、图标上叠「已领」（OCR 实帧只读出半边「领」）。

本套件覆盖 `runtime/nshm_daily.py` 的判据与编排，**全部打桩**：不读 flow_configs.json、
不碰真实窗口/OCR/鼠标键盘、不写生产库。

1. 可领点纯函数：只认区域内的「可领取」气泡（含半边「可领」）、点击点落在气泡正下方
   奖励图标上、多节点按 x 排序；「已领/已领取」、低置信度、区域外文字不算；
2. 主路：点一个可领节点 → 气泡消失 = 到账 → 成功且算收益；
3. 多节点：100/200/300 按从左到右依次领掉；
4. 领奖浮层：点完弹出「恭喜获得」→ 关浮层算到账；
5. 空态：看板读得到「周活跃奖励」但无「可领取」→ 成功但不算收益（不放水）；
6. 诚实失败：气泡点了不消失 / 点击被闸拦 / 截不到窗口 / 看板没读到「周活跃奖励」
   → 如实失败并取证，同一节点不连点；标签晚一拍出现要等一拍；用户停止不点；
7. 开关与异常兜底：`weekly_activity.enabled=false` 跳过；子流程异常不抛出且取证；
8. 看板编排接线：排在 100 进度之后；收益计入 `did_anything`；空态不把死掉的日课写成
   成功；失败只写摘要不阻断回大世界；
9. 真机帧回放（显式开关）：`GAMEAUTO_NSHM_REAL_FRAMES=1` 时用真实 OCR 引擎跑两张
   参考帧，默认跳过（不付引擎冷启动成本，CI 也没有未入库的截图）。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_weekly_activity_20261215.py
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
    "_do_youli": nd_youli,
    "_do_town": nd_town, "_do_moments": nd_moments, "_do_favor": nd_favor,
    "_do_photo": nd_photo,
    "weekly_activity_claim_points": nd_weekly_activity,
}

FAILURES = []
LOG = logging.getLogger("nshm_weekly_activity_test")
LOG.setLevel(logging.CRITICAL)

REGION = (0, 0, 1919, 1079)

# 实机 12-15 帧：各节点「可领取」气泡中心 x（1919×1079 像素）；100 为实帧实测 (723,882)，
# 其余按节点间距 139px 递推。
NODE_BUBBLE_X = {100: 723, 200: 863, 300: 1002, 400: 1140, 500: 1279}
BUBBLE_Y = 882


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


def board_frame(bubbles=(), *, label=True):
    """青崖书看板底部的 OCR 结果（按实机帧的坐标/字号；可指定哪些节点挂「可领取」）。"""
    items = []
    if label:
        items.append(ocr("周活跃奖励", 531, 898, 186, 33, conf=1.0))
    items.append(ocr("日课点进度>", 262, 896, 192, 35, conf=0.93))
    for value, cx in ((100, 709), (200, 850), (300, 988), (400, 1127), (500, 1265)):
        items.append(ocr(str(value), cx, 1022, 69, 39, conf=1.0))
    items.append(ocr("探域寻珍", 1436, 896, 182, 35, conf=1.0))
    items.append(ocr("风云狂欢礼", 1658, 898, 178, 41, conf=1.0))
    for value in bubbles:
        value = int(value)
        items.append(ocr("可领取", NODE_BUBBLE_X[value], BUBBLE_Y, 102, 35, conf=1.0))
    return items


def _fake_youli():
    """`nshm_daily` 依赖的游历侧最小替身：文本/判词/点击/等待/取证。"""
    calls = {"click_frac": [], "sleep": 0.0, "dismiss": 0, "record_failure": [],
             "back": 0, "escape": 0}

    def _texts(results):
        return [nd._norm(str(r.get("text") or "")) for r in (results or [])
                if float(r.get("confidence") or 0) >= 0.5]

    fake = types.SimpleNamespace(
        REWARD_POPUP_TEXTS=("恭喜获得", "获得物品"),
        BLANK_CLOSE_TEXTS=("点击空白",),
        _norm=lambda t: "".join(str(t or "").split()).lower(),
        _texts=_texts,
        _count_markers=lambda ts, ws: sum(1 for w in ws
                                          if any(nd._norm(w) in t for t in ts)),
        _hit=lambda ts, ws: any(any(nd._norm(w) in t for t in ts) for w in ws),
        _rect=lambda hwnd: REGION,
        _stopped=lambda check: bool(check and check()),
        _sleep=lambda sec, check=None: (calls.__setitem__("sleep", calls["sleep"] + sec), True)[1],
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


def _install_activity_harness(*, bubbles=("100",), popup=False, bubble_stuck=False,
                              fail_click=False, no_region=False, label_seen=True,
                              label_missing_scans=0, collapsed=False):
    """把 `_run_weekly_activity_flow` 的外部依赖换成状态机桩。

    状态：`st["bubbles"]` 是当前还挂着「可领取」气泡的节点；点中对应图标后气泡消失
    （`bubble_stuck=True` 时不消失，模拟点了没到账）；`popup=True` 时点完先弹领奖浮层，
    由 `_dismiss_popups` 关掉。
    """
    fake, calls = _fake_youli()
    saved = {}
    st = {"bubbles": [int(b) for b in bubbles], "popup": False, "label_seen": label_seen,
          "label_missing_left": int(label_missing_scans)}

    def put(name, fn):
        mod = _OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    def frame():
        if collapsed:
            # 2026-12-15 11:34 实跑帧：折叠态只有「140/200 即将领取」，无「周活跃奖励」标签
            return board_frame((), label=False) + [
                ocr("即将领取", 1120, 896, 120, 32, conf=0.92),
                ocr("140/200", 1090, 900, 90, 30, conf=0.92),
            ]
        label_ok = st["label_seen"]
        if st["label_missing_left"] > 0:
            st["label_missing_left"] -= 1
            label_ok = False
        items = board_frame(st["bubbles"], label=label_ok)
        if st["popup"]:
            items = items + [
                ocr("恭喜获得", 960, 300, 200, 40, conf=1.0),
                ocr("点击空白处关闭界面", 960, 950, 260, 36, conf=1.0),
            ]
        return items

    def fake_scan(logger, hwnd):
        if no_region:
            return frame(), None, None
        return frame(), None, REGION

    put("_scan", fake_scan)

    def fake_click(logger, rect, frac):
        calls["click_frac"].append(tuple(frac))
        if fail_click:
            return False
        if st["popup"]:
            return True
        target = None
        for value, bx in NODE_BUBBLE_X.items():
            if value in st["bubbles"] and abs(
                    frac[0] - bx / REGION[2]) <= nd.WEEKLY_ACTIVITY_NODE_MATCH_DX:
                target = value
                break
        if target is None:
            return True
        if bubble_stuck:
            return True
        st["bubbles"].remove(target)
        if popup:
            st["popup"] = True
        return True

    fake._click_frac = fake_click

    def fake_dismiss(logger, hwnd, stop_check):
        calls["dismiss"] += 1
        st["popup"] = False
        return None

    fake._dismiss_popups = fake_dismiss
    put("_youli", lambda: fake)

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return st, calls, restore


# ── 1. 可领点判定 ─────────────────────────────────────────────────────────

def test_claim_points():
    print("[1] 可领点判定（实帧 OCR 坐标）")
    claimable = board_frame(("100",))
    pts = nd_weekly_activity.weekly_activity_claim_points(claimable, REGION)
    check("可领帧认出 1 个节点", len(pts) == 1, pts)
    if pts:
        px, py = pts[0]
        check("x 落在气泡中心（0.3768）", abs(px - 723 / 1919) < 1e-3, px)
        check("y = 气泡中心下移 WEEKLY_ACTIVITY_ICON_DY（落在奖励图标上）",
              abs((py - 882 / 1079) - nd.WEEKLY_ACTIVITY_ICON_DY) < 1e-3, py)
        check("点击点在气泡下方、节点数字上方", 882 / 1079 < py < 1022 / 1079, py)
    claimed = board_frame(()) + [ocr("领", 727, 947, 28, 26, conf=1.0)]
    check("已领帧（气泡消失、只剩半边『领』）→ 没有可领点",
          nd_weekly_activity.weekly_activity_claim_points(claimed, REGION) == [],
          nd_weekly_activity.weekly_activity_claim_points(claimed, REGION))
    multi = board_frame(("100", "300", "500"))
    mpts = nd_weekly_activity.weekly_activity_claim_points(multi, REGION)
    check("多节点按 x 从左到右",
          len(mpts) == 3 and mpts[0][0] < mpts[1][0] < mpts[2][0], mpts)
    half = [ocr("可领", 723, 882, 60, 35, conf=0.9)]
    check("OCR 只读出半边『可领』也认",
          len(nd_weekly_activity.weekly_activity_claim_points(half, REGION)) == 1, half)
    outside = [
        ocr("可领取", int(0.20 * 1919), 882, 102, 35),
        ocr("可领取", int(0.78 * 1919), 882, 102, 35),
        ocr("可领取", 723, 882, 102, 35, conf=0.2),
        ocr("已领取", 723, 882, 102, 35),
        ocr("领取经营收益", 723, 882, 150, 35),
        ocr("可领取", 723, int(0.50 * 1079), 102, 35),
    ]
    check("区域外/低置信度/已领取/正文描述都不算可领",
          nd_weekly_activity.weekly_activity_claim_points(outside, REGION) == [],
          nd_weekly_activity.weekly_activity_claim_points(outside, REGION))
    check("region=None → 空", nd_weekly_activity.weekly_activity_claim_points(claimable, None) == [])
    clamp = nd_weekly_activity.weekly_activity_claim_points(
        [ocr("可领取", 723, int(0.99 * 1079), 102, 35)], REGION)
    check("y 不溢出窗口", bool(clamp) and clamp[0][1] <= 0.995, clamp)


# ── 2. 主路 ───────────────────────────────────────────────────────────────

def test_flow_main():
    print("[2] 主路：点可领节点 → 气泡消失到账")
    st, calls, restore = _install_activity_harness(bubbles=("100",))
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功且算收益", ok is True and gained is True, msg)
    check("只点一次", len(calls["click_frac"]) == 1, calls["click_frac"])
    if calls["click_frac"]:
        fx, fy = calls["click_frac"][0]
        check("点在气泡正下方的奖励图标上",
              abs(fx - 723 / 1919) < 1e-3
              and abs(fy - (882 / 1079 + nd.WEEKLY_ACTIVITY_ICON_DY)) < 1e-3, (fx, fy))
    check("没弹浮层不调关浮层", calls["dismiss"] == 0, calls["dismiss"])
    check("摘要写领取节点数与点击次数",
          "已领取周活跃奖励 1 个节点" in msg and "点击 1 次" in msg, msg)
    check("没有误落失败取证", calls["record_failure"] == [], calls["record_failure"])
    check("节点气泡已消失（状态机确实领掉）", st["bubbles"] == [], st["bubbles"])


# ── 3. 多节点 ─────────────────────────────────────────────────────────────

def test_flow_multiple():
    print("[3] 多节点：按左到右依次领掉")
    st, calls, restore = _install_activity_harness(bubbles=("100", "200", "300"))
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功且算收益", ok is True and gained is True, msg)
    check("三个节点各点一次", len(calls["click_frac"]) == 3, calls["click_frac"])
    xs = [f[0] for f in calls["click_frac"]]
    check("点击顺序从左到右", xs == sorted(xs), xs)
    check("摘要 3 个节点", "已领取周活跃奖励 3 个节点" in msg, msg)
    check("气泡全部清空", st["bubbles"] == [], st["bubbles"])


# ── 4. 领奖浮层 ───────────────────────────────────────────────────────────

def test_flow_popup():
    print("[4] 领奖浮层：关掉浮层算到账")
    st, calls, restore = _install_activity_harness(bubbles=("100", "200"), popup=True)
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功且算收益", ok is True and gained is True, msg)
    check("两次领取各弹一次浮层并关掉", calls["dismiss"] == 2, calls["dismiss"])
    check("两个节点都点过", len(calls["click_frac"]) == 2, calls["click_frac"])
    check("摘要 2 个节点", "已领取周活跃奖励 2 个节点" in msg, msg)


# ── 5. 空态 ───────────────────────────────────────────────────────────────

def test_flow_none_claimable():
    print("[5] 空态：无「可领取」不点也不算收益")
    st, calls, restore = _install_activity_harness(bubbles=())
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("不失败", ok is True, msg)
    check("不算收益", gained is False, msg)
    check("一下都不点", calls["click_frac"] == [], calls["click_frac"])
    check("没落失败取证", calls["record_failure"] == [], calls["record_failure"])
    check("摘要写明未见可领取", "未见可领取" in msg, msg)

    # 折叠态（2026-12-15 11:34 实跑）：没「周活跃奖励」标签、只有「140/200 即将领取」
    # ——未到可领档，跳过：不算失败，也不算收益
    st, calls, restore = _install_activity_harness(bubbles=(), collapsed=True)
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("折叠态（即将领取）→ 跳过不失败", ok is True, msg)
    check("折叠态不算收益", gained is False, msg)
    check("折叠态一下都不点", calls["click_frac"] == [], calls["click_frac"])
    check("折叠态不落失败取证", calls["record_failure"] == [], calls["record_failure"])
    check("摘要点明折叠态", "折叠态" in msg, msg)


# ── 6. 诚实失败 ───────────────────────────────────────────────────────────

def test_flow_honest_failures():
    print("[6] 诚实失败")
    # 6a 点了气泡不消失（没到账）→ 失败，且同一节点不连点
    st, calls, restore = _install_activity_harness(bubbles=("100",), bubble_stuck=True)
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("点了没到账 → 失败", ok is False and gained is False, msg)
    check("失败文案点明没出浮层、气泡没消失",
          "没出领奖浮层" in msg and "没消失" in msg, msg)
    check("同一节点只点一次（不连点）", len(calls["click_frac"]) == 1, calls["click_frac"])
    check("失败先取证", "周活跃奖励领取" in calls["record_failure"], calls["record_failure"])

    # 6b 点击被前台归属闸拦
    st, calls, restore = _install_activity_harness(bubbles=("100",), fail_click=True)
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("点击失败 → 失败", ok is False and gained is False, msg)
    check("文案点明点击失败", "点可领取节点失败" in msg, msg)
    check("也落取证", "周活跃奖励领取" in calls["record_failure"], calls["record_failure"])

    # 6c 截不到窗口
    st, calls, restore = _install_activity_harness(bubbles=("100",), no_region=True)
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("截不到窗口 → 失败", ok is False and gained is False, msg)
    check("文案点明截不到窗口", "截不到窗口" in msg, msg)
    check("落取证", "读周活跃奖励" in calls["record_failure"], calls["record_failure"])

    # 6d 看板没读到「周活跃奖励」标签（不在看板/版式变了）→ 失败，不盲点
    st, calls, restore = _install_activity_harness(bubbles=(), label_seen=False)
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("没读到周活跃奖励标签 → 失败", ok is False and gained is False, msg)
    check("文案点明没读到周活跃奖励", "没读到「周活跃奖励」" in msg, msg)
    check("不点任何地方", calls["click_frac"] == [], calls["click_frac"])
    check("落取证", "读周活跃奖励" in calls["record_failure"], calls["record_failure"])

    # 6e 标签晚一拍出现（刚关完 100 进度弹出/动画）→ 等一拍后照常领
    st, calls, restore = _install_activity_harness(
        bubbles=("100",), label_missing_scans=1)
    try:
        ok, msg, gained = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("标签晚一拍出现仍能领到", ok is True and gained is True, msg)
    check("为此等过一拍", calls["sleep"] >= nd.PAGE_SETTLE_SEC, calls["sleep"])

    # 6f 用户停止
    st, calls, restore = _install_activity_harness(bubbles=("100",))
    try:
        ok, msg, gained = nd._do_weekly_activity(
            LOG, 777, {}, REGION, lambda: True, None)
    finally:
        restore()
    check("stop_check=True → 用户停止",
          ok is False and msg == "用户停止" and gained is False, msg)
    check("停止时不点", calls["click_frac"] == [], calls["click_frac"])


# ── 7. 开关与异常兜底 ─────────────────────────────────────────────────────

def test_flow_disabled_and_exception():
    print("[7] 开关与异常兜底")
    st, calls, restore = _install_activity_harness(bubbles=("100",))
    try:
        ok, msg, gained = nd._do_weekly_activity(
            LOG, 777, {"weekly_activity": {"enabled": False}}, REGION, None, None)
    finally:
        restore()
    check("weekly_activity.enabled=false → 跳过且不失败",
          ok is True and gained is False, msg)
    check("跳过时一下都不点", calls["click_frac"] == [], calls["click_frac"])

    st, calls, restore = _install_activity_harness(bubbles=("100",))
    saved_fn = nd_weekly_activity.weekly_activity_claim_points

    def boom(*_a, **_k):
        raise RuntimeError("模拟可领点解析炸了")

    nd_weekly_activity.weekly_activity_claim_points = boom
    try:
        raised = None
        try:
            ok2, msg2, gained2 = nd._do_weekly_activity(LOG, 777, {}, REGION, None, None)
        except Exception as exc:  # noqa: BLE001 - 这里就是要证明它不该抛
            raised = exc
            ok2, msg2, gained2 = True, "", True
    finally:
        nd_weekly_activity.weekly_activity_claim_points = saved_fn
        restore()
    check("子流程异常不抛出 _do_weekly_activity", raised is None, raised)
    check("异常转成失败文案", ok2 is False and gained2 is False
          and "周活跃奖励子流程异常" in msg2, msg2)
    check("异常也先取证", any("异常" in str(s) for s in calls["record_failure"]),
          calls["record_failure"])


# ── 8. 看板编排接线 ───────────────────────────────────────────────────────

def _install_board_harness(*, titles=("竞技", "", "", "", ""), claim_ok=False,
                           weekly_result=(True, "周活跃奖励未见可领取节点（今日未到 100 或已领）",
                                          False)):
    """把 `run_daily_board` 的外部动作全换成记录桩。"""
    fake, calls = _fake_youli()
    order = []
    saved = {}
    board = {
        "results": board_frame(()), "image": None, "region": REGION,
        "cards": nd.build_cards(list(titles), [120.0] * 5, [False] * 5),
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
        order.append("weekly_box"), (True, "本周风云宝箱已开完（无箱可开）", False))[1])
    put("_do_carnival_gift", lambda logger, hwnd, step, rect, stop_check, deadline=None: (
        order.append("carnival"), (True, "本周风云狂欢礼已领完（按钮「已领取」）", False))[1])
    put("_claim_one", lambda logger, hwnd, rect, card, stop_check: (
        order.append(f"claim{card['slot']}"), (claim_ok, "已点领取"))[1])
    put("_do_youli", lambda logger, hwnd, step, stop_check: (
        order.append("youli"), (True, "游历完成"))[1])
    put("_do_town", lambda logger, hwnd, step, rect, stop_check: (
        order.append("town"), (True, "小镇完成"))[1])
    put("_do_moments", lambda logger, hwnd, step, rect, stop_check: (
        order.append("moments"), (True, "朋友圈完成"))[1])
    put("_do_favor", lambda logger, hwnd, step, rect, stop_check: (
        order.append("favor"), (True, "好感度完成"))[1])
    put("_do_photo", lambda logger, hwnd, step, rect, stop_check: (
        order.append("photo"), (True, "拍照完成"))[1])
    put("_refresh_card", lambda logger, hwnd, rect, card, stop_check: (
        order.append(f"refresh{card['slot']}"), (False, "卡名没变", ""))[1])
    put("_claim_progress_100", lambda logger, hwnd, rect, stop_check: (
        order.append("progress100"), (True, "100 进度奖励已领取"))[1])
    put("_do_weekly_activity",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (
            order.append("weekly_activity"), weekly_result)[1])
    put("_do_explore",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (
            order.append("explore"), (True, "探域寻珍进度 4/8，未达 8/8，跳过", False))[1])

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return order, calls, restore


def test_wiring():
    print("[8] 看板编排接线")
    # 8a 排在 100 进度之后；周活跃奖励真领到 = 收益，计入完成判定
    order, calls, restore = _install_board_harness(
        weekly_result=(True, "已领取周活跃奖励 1 个节点（点击 1 次）", True))
    try:
        ok, msg = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 4})
    finally:
        restore()
    check("周活跃奖励排在 100 进度之后",
          "progress100" in order and "weekly_activity" in order
          and order.index("progress100") < order.index("weekly_activity"), order)
    check("周活跃奖励之后照常回大世界", calls["back"] == 1, calls)
    check("摘要写周活跃奖励完成",
          "周活跃奖励完成" in msg and "已领取周活跃奖励 1 个节点" in msg, msg)
    check("周活跃奖励收益计入完成判定（卡片无收益也判完成）",
          ok is True and msg.startswith("日课完成"), msg)

    # 8b 空态（领到 0 个）不能把死掉的日课写成成功
    order2, _c2, restore2 = _install_board_harness(
        weekly_result=(True, "周活跃奖励未见可领取节点（今日未到 100 或已领）", False))
    try:
        ok2, msg2 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 4})
    finally:
        restore2()
    check("周活跃奖励未领到不算收益 → 零收益仍判失败",
          ok2 is False and msg2.startswith("日课未完成"), msg2)
    check("摘要仍写周活跃奖励结果",
          "周活跃奖励完成（周活跃奖励未见可领取节点" in msg2, msg2)

    # 8c 周活跃奖励失败 → 整轮如实判未完成（2026-12-15 收口改严：失败不能被别的收益盖掉）
    order3, calls3, restore3 = _install_board_harness(
        titles=("小镇", "", "", "", ""),
        weekly_result=(False, "点了 1 次可领取节点，既没出领奖浮层、「可领取」气泡也没消失",
                       False))
    try:
        ok3, msg3 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 4})
    finally:
        restore3()
    check("周活跃奖励失败 → 整轮判未完成（小镇成功也不能盖掉）",
          ok3 is False and msg3.startswith("日课未完成"), msg3)
    check("摘要写周活跃奖励失败",
          "周活跃奖励失败（点了 1 次可领取节点" in msg3, msg3)
    check("失败后照常回大世界", calls3["back"] == 1, calls3)
    check("失败不抛异常", isinstance(ok3, bool), ok3)


# ── 9. 真机帧回放（显式开关）──────────────────────────────────────────────

def test_real_frames():
    print("[9] 真机帧回放：真实 OCR 引擎 + data/artifacts 参考帧")
    if os.environ.get("GAMEAUTO_NSHM_REAL_FRAMES") != "1":
        print("  SKIP 未设置 GAMEAUTO_NSHM_REAL_FRAMES=1（默认快回归不付引擎冷启动成本）")
        return
    ref_dir = PROJECT_ROOT / "data" / "artifacts"
    claimable_name = "ref_nshm_weekly_activity_claimable_20261215.png"
    claimed_name = "ref_nshm_weekly_activity_claimed_20261215.png"
    missing = [n for n in (claimable_name, claimed_name) if not (ref_dir / n).is_file()]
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

    def points_for(name):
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
        return nd_weekly_activity.weekly_activity_claim_points(raw, (0, 0, image.width, image.height))

    pts = points_for(claimable_name)
    check("真实帧·可领帧认出 1 个可领节点", len(pts) == 1, pts)
    if pts:
        check("真实帧·点击点在 100 节点（x≈0.377、y≈0.875）",
              abs(pts[0][0] - 0.3768) < 0.02 and abs(pts[0][1] - 0.8754) < 0.02, pts[0])
    claimed_pts = points_for(claimed_name)
    check("真实帧·已领帧没有可领节点", claimed_pts == [], claimed_pts)


def main():
    test_claim_points()
    test_flow_main()
    test_flow_multiple()
    test_flow_popup()
    test_flow_none_claimable()
    test_flow_honest_failures()
    test_flow_disabled_and_exception()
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
