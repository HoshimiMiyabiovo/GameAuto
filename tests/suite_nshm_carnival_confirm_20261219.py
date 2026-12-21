# -*- coding: utf-8 -*-
"""逆水寒手游「风云狂欢礼」领取确认框回归（2026-12-19 建立，#912）。

用户 12-19 口径：取证图 `20261219_134357_NSHM_DAILY_风云狂欢礼领取_ocr.jpg` 里那个
「本周可获取的礼包升级次数未达上限，是否确认领取当前礼包？」是游戏的防呆确认框，
**应该取消**；并补充「应该是周一四点重置」。据此选 B 方案：

- 面板顶部「本周已获得升级次数 N/M」没满 → 不领（点了就弹框，框里按「取消」）；
- 只有**升满 M/M** 或**周日整天 / 周一 04:00 前**（本周最后一次能领，`is_claim_tail_window`）
  才点「确定」，免得整周礼包作废。

本套件全部打桩：不读 flow_configs.json、不碰真实窗口/OCR/鼠标键盘、不写生产库。

1. 次数行解析：实帧「本周已获得升级次数3/5」（无空格）→ (3, 5)；「5 / 5」→ (5, 5)；
   区域外 / 低置信 / 没有这行 → None；
2. 确认框识别：**靠正文**（是否确认领取当前礼包 / 升级次数未达上限），返回取消与确定
   两个窗口比例点（认不到按钮文字退实测 (0.355,0.523)/(0.612,0.523)）；
   只有「取消 / 确定」两个词、没有正文 → None（别的面板也长这两个词，不能乱点）；
3. 尾声窗口：周日整天 True、周一 03:59 True、周一 04:00 起 False、周六/平日 False；
4. 编排：非尾声 + 3/5 → 一次都不点「领取」，按「成功但无收益」收口并照常 ESC 两次回
   大世界（#912 的反例是提前 return，把确认框留在屏上）；
5. 编排：尾声（周日）+ 3/5 → 点「领取」→ 认到确认框 → 点「确定」→ 领奖浮层 → 记 1 次
   收益；升满 5/5 → 不弹框也照常领；
6. 编排：确认框突然出现但这一帧读到 3/5（上一帧读到 5/5）→ 按 ESC 取消，不点确定；
7. 诚实失败仍在：点「领取」既没浮层也没变「已领取」（且不是跳过）→ 如实失败取证。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_carnival_confirm_20261219.py
"""

import datetime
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
)

_OWNERS = {
    "_youli": nd_common, "_scan": nd_common, "read_board": nd_board,
    "is_claim_tail_window": nd_carnival,
}

FAILURES = []
LOG = logging.getLogger("nshm_carnival_confirm_test")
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


def _frac(x, y, text, w=40, h=20, conf=0.95):
    return ocr(text, x * REGION[2], y * REGION[3], w, h, conf)


# ── 实机帧（#912 取证图 1919×1079）────────────────────────────────────────

def board_frame():
    """青崖书看板：右下角「风云狂欢礼」入口。"""
    return [
        _frac(0.06, 0.06, "青崖书", 90, 40),
        _frac(0.36, 0.46, "推荐"),
        _frac(0.882, 0.837, "风云狂欢礼", 150, 34),
        _frac(0.903, 0.943, "5/1", 50, 24),
    ]


def panel_frame(count=3, total=5, button="领取"):
    return [
        _frac(0.50, 0.118, f"本周已获得升级次数{count}/{total}", 320, 34),
        _frac(0.50, 0.161, "达到100周课点(1/1)达到300周课点(1/1)获得2500风云令(0/1)", 620, 28),
        _frac(0.09, 0.546, "当前礼包", 110, 30),
        _frac(0.16, 0.68, "概率获得以下奖励", 220, 30),
        _frac(0.87, 0.765, button, 160, 40),
    ]


def dialog_frame(count=3, total=5):
    """确认框：面板压暗 + 「提示」+ 两行正文 + 「Esc 取消」「空格 确定」。"""
    return panel_frame(count, total) + [
        _frac(0.28, 0.272, "提示", 90, 40),
        _frac(0.50, 0.410, "本周可获取的礼包升级次数未达上限", 420, 34),
        _frac(0.50, 0.462, "是否确认领取当前礼包？", 320, 34),
        _frac(0.355, 0.523, "Esc 取消", 150, 34),
        _frac(0.612, 0.523, "空格 确定", 150, 34),
    ]


def popup_frame(count=3, total=5, button="已领取"):
    return panel_frame(count, total, button=button) + [
        _frac(0.50, 0.30, "恭喜获得", 160, 40),
        _frac(0.50, 0.88, "点击空白处关闭界面", 260, 36),
    ]


# ── 1. 次数行 ─────────────────────────────────────────────────────────────

def test_upgrade_count():
    print("[1] 顶部「本周已获得升级次数 N/M」解析")
    check("实帧「本周已获得升级次数3/5」→ (3, 5)",
          nd.carnival_upgrade_count(panel_frame(3, 5), REGION) == (3, 5),
          nd.carnival_upgrade_count(panel_frame(3, 5), REGION))
    check("带空格「本周已获得升级次数 5 / 5」→ (5, 5)",
          nd.carnival_upgrade_count(
              [_frac(0.50, 0.118, "本周已获得升级次数 5 / 5", 320, 34)], REGION) == (5, 5))
    check("没有这行 → None",
          nd.carnival_upgrade_count([_frac(0.16, 0.68, "概率获得以下奖励")], REGION) is None)
    check("区域外的同形态文字不算（中段奖励名里的 3/5）",
          nd.carnival_upgrade_count(
              [_frac(0.50, 0.80, "本周已获得升级次数3/5", 320, 34)], REGION) is None)
    check("低置信度不算",
          nd.carnival_upgrade_count(
              [_frac(0.50, 0.118, "本周已获得升级次数3/5", 320, 34, conf=0.2)],
              REGION) is None)


# ── 2. 确认框 ─────────────────────────────────────────────────────────────

def test_confirm_dialog():
    print("[2] 领取确认框识别")
    frame = dialog_frame(3, 5)
    got = nd.carnival_claim_confirm(frame, REGION)
    check("实帧确认框认出来了", isinstance(got, dict), got)
    if isinstance(got, dict):
        check("「取消」点落在左侧按钮附近",
              abs(got["cancel"][0] - 0.355) < 0.03 and abs(got["cancel"][1] - 0.523) < 0.03,
              got["cancel"])
        check("「确定」点落在右侧按钮附近",
              abs(got["ok"][0] - 0.612) < 0.03 and abs(got["ok"][1] - 0.523) < 0.03,
              got["ok"])
        check("确定在取消右边（别把两个按钮点反）", got["ok"][0] > got["cancel"][0])
    no_body = [_frac(0.355, 0.523, "取消", 90, 34), _frac(0.612, 0.523, "确定", 90, 34)]
    check("只有「取消/确定」没有正文 → None（不能凭这两个词乱点）",
          nd.carnival_claim_confirm(no_body, REGION) is None)
    body_only = [_frac(0.50, 0.410, "本周可获取的礼包升级次数未达上限", 420, 34),
                 _frac(0.50, 0.462, "是否确认领取当前礼包？", 320, 34)]
    fallback = nd.carnival_claim_confirm(body_only, REGION)
    check("正文在、按钮文字漏识 → 用实测比例兜底",
          isinstance(fallback, dict)
          and fallback["cancel"] == nd.CARNIVAL_CONFIRM_CANCEL_POINT_FRAC
          and fallback["ok"] == nd.CARNIVAL_CONFIRM_OK_POINT_FRAC, fallback)
    check("「本周已获得升级次数」那行不算确认框正文（面板本身就有）",
          nd.carnival_claim_confirm(panel_frame(3, 5), REGION) is None)
    check("低置信度的正文不认",
          nd.carnival_claim_confirm(
              [_frac(0.50, 0.410, "是否确认领取当前礼包？", 320, 34, conf=0.2)],
              REGION) is None)


# ── 3. 尾声窗口 ───────────────────────────────────────────────────────────

def test_tail_window():
    print("[3] 「本周最后一次能领」窗口（重置周一 04:00）")
    cases = [
        (datetime.datetime(2026, 12, 20, 0, 0), True, "周日 00:00"),
        (datetime.datetime(2026, 12, 20, 23, 59), True, "周日 23:59"),
        (datetime.datetime(2026, 12, 21, 3, 59), True, "周一 03:59（重置前）"),
        (datetime.datetime(2026, 12, 21, 4, 0), False, "周一 04:00（已重置）"),
        (datetime.datetime(2026, 12, 19, 13, 43), False, "周六 13:43（#912 当时）"),
        (datetime.datetime(2026, 12, 24, 12, 0), False, "周四"),
    ]
    for now, want, label in cases:
        got = nd.is_claim_tail_window(now)
        check(f"{label} → {want}", got is want, got)
    check("无参调用返回 bool（不抛异常）", isinstance(nd.is_claim_tail_window(), bool))


# ── 4-7. 编排 ────────────────────────────────────────────────────────────

def _fake_youli(**overrides):
    calls = {"click_frac": [], "escape": 0, "dismiss": 0, "back": 0, "record_failure": []}

    def _texts(results):
        return [nd._norm(str(r.get("text") or "")) for r in (results or [])
                if float(r.get("confidence") or 0) >= 0.5]

    fake = types.SimpleNamespace(
        REWARD_POPUP_TEXTS=("恭喜获得", "获得奖励"),
        BLANK_CLOSE_TEXTS=("点击空白",),
        _norm=lambda t: "".join(str(t or "").split()).lower(),
        _texts=_texts,
        _count_markers=lambda ts, ws: sum(1 for w in ws
                                          if any(nd._norm(w) in t for t in ts)),
        _hit=lambda ts, ws: any(any(nd._norm(w) in t for t in ts) for w in ws),
        _rect=lambda hwnd: REGION,
        _stopped=lambda chk: bool(chk and chk()),
        _sleep=lambda sec, chk=None: True,
        _dismiss_popups=lambda logger, hwnd, stop_check: calls.__setitem__(
            "dismiss", calls["dismiss"] + 1),
        _back_to_main_world=lambda logger, hwnd, stop_check: (
            calls.__setitem__("back", calls["back"] + 1), (True, "已回大世界", []))[1],
        _press_escape=lambda logger: calls.__setitem__("escape", calls["escape"] + 1),
        _record_failure=lambda logger, hwnd, stage, detail, results, **kw: calls[
            "record_failure"].append(stage),
    )
    for key, value in overrides.items():
        setattr(fake, key, value)
    return fake, calls


def _install_harness(*, count_before=3, count_after=3, total=5, tail=False,
                     dialog=True, claim_lands=True, keep_claim_after_popup=False,
                     drop_count_after_claim=False):
    """`_run_carnival_flow` 的状态机桩：看板 → 面板（按钮就是「领取」）→ 确认框。"""
    fake, calls = _fake_youli()
    saved = {}
    st = {"on_panel": False, "dialog": False, "popup": False, "button": "领取",
          "claim_clicks": 0, "ok_clicks": 0, "cancel_clicks": 0}

    def put(name, fn):
        mod = _OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    def frame():
        if not st["on_panel"]:
            return board_frame()
        count = count_after if st["claim_clicks"] else count_before
        if st["popup"]:
            items = popup_frame(count, total, button=st["button"])
        elif st["dialog"]:
            items = dialog_frame(count_after, total)
        else:
            items = panel_frame(count, total, button=st["button"])
        if drop_count_after_claim and st["claim_clicks"] >= 1:
            # 领完面板重绘、次数行漏读：不能让「跳过」把已经到手的收益改写成空跑
            items = [i for i in items if "本周已获得升级次数" not in i["text"]]
        return items

    put("_youli", lambda: fake)
    put("read_board", lambda logger, hwnd: {
        "results": board_frame(), "image": None, "region": REGION,
        "cards": nd.build_cards([""] * 5, [120.0] * 5), "is_board": True,
    })
    put("_scan", lambda logger, hwnd: (frame(), None, REGION))
    put("is_claim_tail_window", lambda now=None: tail)
    fake._wait_page = lambda logger, hwnd, predicate, stop_check, timeout: (
        bool(predicate(frame())), frame())

    def fake_click(logger, rect, frac):
        calls["click_frac"].append((round(frac[0], 4), round(frac[1], 4)))
        if not st["on_panel"]:
            st["on_panel"] = True
            return True
        if st["dialog"]:
            if abs(frac[0] - nd.CARNIVAL_CONFIRM_OK_POINT_FRAC[0]) < 0.03:
                st["ok_clicks"] += 1
                st["dialog"] = False
                if claim_lands:
                    st["popup"] = True
                    if not keep_claim_after_popup:
                        st["button"] = "已领取"
            elif abs(frac[0] - nd.CARNIVAL_CONFIRM_CANCEL_POINT_FRAC[0]) < 0.03:
                st["cancel_clicks"] += 1
                st["dialog"] = False
            return True
        # 面板上的「领取」
        st["claim_clicks"] += 1
        if not claim_lands:
            return True
        if dialog:
            st["dialog"] = True
        else:
            st["popup"] = True
            if not keep_claim_after_popup:
                st["button"] = "已领取"
        return True

    fake._click_frac = fake_click

    def fake_escape(logger):
        calls["escape"] += 1
        if st["dialog"]:
            st["dialog"] = False
            st["cancel_clicks"] += 1

    fake._press_escape = fake_escape

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return st, calls, restore


def _run(step_carnival=None):
    return nd._run_carnival_flow(
        LOG, 1234, {"carnival": dict(step_carnival or {})}, REGION, lambda: False)


def test_flow_skip_when_unfilled():
    print("[4] 次数没满 + 非尾声 → 一次都不点「领取」")
    st, calls, restore = _install_harness(count_before=3, count_after=3, tail=False)
    try:
        ok, detail, gained = _run()
    finally:
        restore()
    check("按成功收口（不是失败）", ok is True, (ok, detail))
    check("不算收益", gained is False, gained)
    check("说明里写清 3/5 未满", "3/5" in detail and "未满" in detail, detail)
    check("一次都没点「领取」", st["claim_clicks"] == 0, st["claim_clicks"])
    check("没点确认框「确定」", st["ok_clicks"] == 0, st["ok_clicks"])
    check("照常 ESC 两次回主界面（没把框留在屏上）", calls["escape"] == 2, calls["escape"])
    check("回了大世界", calls["back"] == 1, calls["back"])
    check("没写失败记录", calls["record_failure"] == [], calls["record_failure"])


def test_flow_tail_confirm():
    print("[5] 尾声（周日）+ 3/5 → 点「领取」→ 确定 → 到账")
    st, calls, restore = _install_harness(count_before=3, count_after=3, tail=True)
    try:
        ok, detail, gained = _run()
    finally:
        restore()
    check("按成功收口", ok is True, (ok, detail))
    check("记了收益", gained is True, gained)
    check("点了 1 次「领取」", st["claim_clicks"] == 1, st["claim_clicks"])
    check("点了 1 次确认框「确定」", st["ok_clicks"] == 1, st["ok_clicks"])
    check("没点过「取消」", st["cancel_clicks"] == 0, st["cancel_clicks"])
    check("说明写领取 1 次", "领取 1 次" in detail, detail)


def test_flow_full_no_dialog():
    print("[5b] 已升满 5/5 → 不弹框也照常领")
    st, calls, restore = _install_harness(count_before=5, count_after=5, tail=False,
                                          dialog=False)
    try:
        ok, detail, gained = _run()
    finally:
        restore()
    check("按成功收口", ok is True, (ok, detail))
    check("记了收益", gained is True, gained)
    check("点了 1 次「领取」", st["claim_clicks"] == 1, st["claim_clicks"])
    check("没碰确认框", st["ok_clicks"] == 0 and st["cancel_clicks"] == 0,
          (st["ok_clicks"], st["cancel_clicks"]))


def test_flow_dialog_cancel():
    print("[6] 确认框弹出来但这一帧只有 3/5 → 按取消，不点确定")
    st, calls, restore = _install_harness(count_before=5, count_after=3, tail=False,
                                          dialog=True)
    try:
        ok, detail, gained = _run()
    finally:
        restore()
    check("按成功收口（主动不领不是失败）", ok is True, (ok, detail))
    check("不算收益", gained is False, gained)
    check("点了 1 次「领取」", st["claim_clicks"] == 1, st["claim_clicks"])
    check("点了「取消」（ESC 快捷键）", st["cancel_clicks"] == 1, st["cancel_clicks"])
    check("没点「确定」", st["ok_clicks"] == 0, st["ok_clicks"])
    check("说明里点了 3/5 未满", "3/5" in detail and "取消" in detail, detail)
    check("照常 ESC 两次回主界面（加上取消那一次共 3 次）", calls["escape"] == 3,
          calls["escape"])
    check("回了大世界", calls["back"] == 1, calls["back"])


def test_flow_unreadable_count():
    print("[6b] 次数行读不出 + 非尾声 → 保守不领")
    fake_panel = [f for f in panel_frame(3, 5) if "本周已获得升级次数" not in f["text"]]
    st, calls, restore = _install_harness()
    try:
        nd_common._scan = lambda logger, hwnd: (
            (board_frame() if not st["on_panel"] else fake_panel), None, REGION)
        ok, detail, gained = _run()
    finally:
        restore()
    check("按成功收口", ok is True, (ok, detail))
    check("不算收益", gained is False, gained)
    check("一次都没点「领取」", st["claim_clicks"] == 0, st["claim_clicks"])
    check("说明里点明次数行读不出", "读不出" in detail, detail)


def test_flow_keeps_earned_claim():
    print("[6c] 领到一次后次数行漏读 → 保留收益，不改写成「跳过」")
    st, calls, restore = _install_harness(count_before=5, count_after=5, tail=False,
                                          dialog=False, keep_claim_after_popup=True,
                                          drop_count_after_claim=True)
    try:
        ok, detail, gained = _run()
    finally:
        restore()
    check("按成功收口", ok is True, (ok, detail))
    check("保留收益（不被「跳过」改写成空跑）", gained is True, (gained, detail))
    check("说明写领取 1 次", "领取 1 次" in detail, detail)
    check("说明里没有「未满/取消」字样", "未满" not in detail and "取消" not in detail, detail)


def test_flow_still_fails_honestly():
    print("[7] 点了领取既没浮层也没变「已领取」→ 仍如实失败")
    st, calls, restore = _install_harness(count_before=5, count_after=5, tail=False,
                                          dialog=False, claim_lands=False)
    try:
        ok, detail, gained = _run()
    finally:
        restore()
    check("判失败", ok is False, (ok, detail))
    check("不算收益", gained is False, gained)
    check("先取证", "风云狂欢礼领取" in calls["record_failure"], calls["record_failure"])


def main():
    test_upgrade_count()
    test_confirm_dialog()
    test_tail_window()
    test_flow_skip_when_unfilled()
    test_flow_tail_confirm()
    test_flow_full_no_dialog()
    test_flow_dialog_cancel()
    test_flow_unreadable_count()
    test_flow_keeps_earned_claim()
    test_flow_still_fails_honestly()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}")
        for item in FAILURES:
            print("  -", item)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
