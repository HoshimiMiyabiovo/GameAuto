# -*- coding: utf-8 -*-
"""逆水寒手游「每周风云狂欢礼」回归（2026-12-18 建立）。

用户 12-18 口径：「逆水寒任务，每周日日课界面看到右下角 5/1，点一下风云狂欢礼那个
箱子，升级五次，最后变为领取。领完两次 esc 回主界面。」本套件覆盖
`runtime/nshm_daily.py` 里的判据与编排，**全部打桩**：不读 flow_configs.json、不碰
真实窗口/OCR/鼠标键盘、不写生产库。

1. 判页：面板专属标记 ≥2 才判 `_is_carnival_page`；青崖书看板（右下角入口就写着
   「风云狂欢礼」这五个字）**不**判成面板，单词裸判被拦住；
2. 角标：右下角「5/1」解析成 (升级次数, 可领次数)；左边「探域寻珍 4/8」被 x 区域
   挡在外面，不会被当成风云狂欢礼的角标；
3. 入口：点「风云狂欢礼」标签正下方 0.083×窗高 的箱子；认不到标签退回实测比例；
4. 按钮状态：升级礼包 / 领取 / 已领取（终态**先于**「领取」判，否则「已领取」里含
   「领取」会被当成还能再领）/ 认不出；
5. 编排主路：读看板 → 点箱子 → 升级点到按钮变「领取」→ 领取 → ESC 两次 → 回大世界；
   点击数由按钮文案驱动（不是写死 5 次：本次只有 3 次可升就点 3 次）；
6. 领两次：按钮还是「领取」就继续领，上限 `CARNIVAL_CLAIM_TIMES`；
7. 诚实失败：按钮一直不变 → 升满熔断如实失败；点了「领取」既没浮层也没变「已领取」
   → 如实失败；按钮文案一次都读不出 → 短轮询重扫后仍读不出才只盲点一次再如实失败；
   升级后淡入帧按钮区漏识但下一帧完整（2026-12-17 #872）→ 重扫拿到 locked 按未开放
   跳过、不判红；每条失败都先取证；
8. 异常兜底：子流程抛异常不冲出 `_do_carnival_gift`（否则看板五卡与 100 进度全丢）；
9. 接线：`run_daily_board` 在五卡轮转**之前**调它、`carnival.enabled=false` 可关、
   页面判据已登记到 `tests/suite_page_judgement_policy.py`。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_carnival_20261218.py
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
)

_OWNERS = {
    "_youli": nd_common, "_scan": nd_common, "read_board": nd_board,
    "carnival_button": nd_carnival,
}

FAILURES = []
LOG = logging.getLogger("nshm_carnival_test")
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


# ── 实机帧文字（按 1919×1079 手采截图的比例落到屏幕坐标）────────────────────

def _frac(x, y, text, w=40, h=20):
    return ocr(text, x * REGION[2], y * REGION[3], w, h)


def board_frame():
    """青崖书看板：右下角「风云狂欢礼」标签 + 箱子下方角标「5/1」。"""
    return [
        _frac(0.06, 0.06, "青崖书", 90, 40),
        _frac(0.36, 0.18, "活力"),
        _frac(0.36, 0.46, "推荐"),
        _frac(0.48, 0.60, "游历", 80, 40),
        _frac(0.48, 0.84, "日课点进度", 120, 30),
        _frac(0.79, 0.84, "探域寻珍", 110, 30),
        _frac(0.79, 0.94, "4/8", 50, 24),
        _frac(0.882, 0.837, "风云狂欢礼", 150, 34),
        _frac(0.903, 0.943, "5/1", 50, 24),
    ]


def panel_frame(button="升级礼包", count=5):
    """风云狂欢礼面板：顶部次数行 / 左侧当前礼包 / 中段概率奖励 / 右下按钮。"""
    return [
        _frac(0.50, 0.16, f"本周已获得升级次数{count} / 5", 300, 40),
        _frac(0.09, 0.57, "当前礼包", 110, 30),
        _frac(0.16, 0.68, "概率获得以下奖励", 220, 30),
        _frac(0.784, 0.706, button, 160, 40),
    ]


def popup_frame(button="领取"):
    """领奖浮层：面板 + 「获得奖励 / 点击空白处关闭界面」。"""
    return panel_frame(button) + [
        _frac(0.50, 0.30, "获得奖励", 160, 40),
        _frac(0.50, 0.88, "点击空白处关闭界面", 260, 36),
    ]


def _fake_youli(**overrides):
    """nshm_youli 的最小替身：文本/判词/点击/等待/收尾这几样。"""
    calls = {"click_frac": [], "escape": 0, "sleep": 0.0, "dismiss": 0,
             "back": 0, "record_failure": []}

    def _texts(results):
        return [nd._norm(str(r.get("text") or "")) for r in (results or [])
                if float(r.get("confidence") or 0) >= 0.5]

    fake = types.SimpleNamespace(
        FLOW_KEY="NSHM_DAILY",
        CHAIN_TIMEOUT_SEC=300.0,
        REWARD_POPUP_TEXTS=("恭喜获得", "获得奖励"),
        BLANK_CLOSE_TEXTS=("点击空白",),
        _norm=lambda t: "".join(str(t or "").split()).lower(),
        _texts=_texts,
        _count_markers=lambda ts, ws: sum(1 for w in ws
                                          if any(nd._norm(w) in t for t in ts)),
        _hit=lambda ts, ws: any(any(nd._norm(w) in t for t in ts) for w in ws),
        _rect=lambda hwnd: REGION,
        _stopped=lambda chk: bool(chk and chk()),
        _sleep=lambda sec, chk=None: (calls.__setitem__("sleep", calls["sleep"] + sec), True)[1],
        _click_frac=lambda logger, rect, frac: (calls["click_frac"].append(tuple(frac)), True)[1],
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
    print("[1] 风云狂欢礼面板判据")
    fake, _calls = _fake_youli()
    orig = nd_common._youli
    nd_common._youli = lambda: fake
    try:
        check("面板判 True", nd._is_carnival_page(panel_frame()) is True)
        check("按钮变「领取」后仍判 True（升级礼包标记消失也不塌）",
              nd._is_carnival_page(panel_frame(button="领取")) is True)
        check("只一个专属词不判 True",
              nd._is_carnival_page([_frac(0.50, 0.16, "本周已获得升级次数5 / 5")]) is False)
        check("青崖书看板（右下角写着「风云狂欢礼」）不判成面板",
              nd._is_carnival_page(board_frame()) is False)
        check("单靠「风云狂欢礼」五个字不判 True",
              nd._is_carnival_page([_frac(0.882, 0.837, "风云狂欢礼")]) is False)
        check("角标「5/1」不参与判页",
              nd._is_carnival_page([_frac(0.903, 0.943, "5/1")]) is False)
    finally:
        nd_common._youli = orig


# ── 2. 角标 ───────────────────────────────────────────────────────────────

def test_badge():
    print("[2] 看板右下角角标")
    check("「5/1」→ (5, 1)", nd.carnival_badge(board_frame(), REGION) == (5, 1),
          nd.carnival_badge(board_frame(), REGION))
    just_badge = [_frac(0.903, 0.943, "15/15", 60, 24)]
    check("「15/15」也能认（周内两次数都满）",
          nd.carnival_badge(just_badge, REGION) == (15, 15),
          nd.carnival_badge(just_badge, REGION))
    check("左边「探域寻珍 4/8」不算风云狂欢礼的角标",
          nd.carnival_badge([_frac(0.79, 0.94, "4/8", 50, 24)], REGION) is None,
          nd.carnival_badge([_frac(0.79, 0.94, "4/8", 50, 24)], REGION))
    check("没有 N/M 形态 → None",
          nd.carnival_badge([_frac(0.90, 0.90, "风云狂欢礼")], REGION) is None)
    check("低置信度不算",
          nd.carnival_badge([_frac(0.903, 0.943, "5/1", 50, 24)], REGION) == (5, 1)
          and nd.carnival_badge([ocr("5/1", 1733, 1017, conf=0.2)], REGION) is None)
    check("区域限定：右半屏以外同形态文字不算",
          nd.carnival_badge([_frac(0.20, 0.94, "5/1", 50, 24)], REGION) is None)


# ── 3. 入口点 ─────────────────────────────────────────────────────────────

def test_entry_point():
    print("[3] 入口（标签 → 箱子）")
    pt = nd.carnival_entry_point(board_frame(), REGION)
    check("认到标签时落在标签正下方 0.083×窗高",
          abs(pt[0] - 0.882) < 0.01 and abs(pt[1] - (0.837 + 0.083)) < 0.01, pt)
    check("箱子与标签确实不是同一个点（点标签打不开面板）",
          abs(pt[1] - 0.837) > 0.05, pt)
    fallback = nd.carnival_entry_point([], REGION)
    check("认不到标签退回实测比例", fallback == nd.CARNIVAL_ENTRY_POINT_FRAC, fallback)
    check("兜底比例在右下角（x>0.85 且 y>0.85）",
          fallback[0] > 0.85 and fallback[1] > 0.85, fallback)
    check("别的页面上的「风云狂欢礼」标题不算看板入口（区域外）",
          nd.carnival_entry_point([_frac(0.10, 0.10, "风云狂欢礼", 150, 34)], REGION)
          == nd.CARNIVAL_ENTRY_POINT_FRAC)
    check("纵向不会溢出窗口",
          nd.carnival_entry_point([_frac(0.882, 0.96, "风云狂欢礼")], REGION)[1] <= 0.995)


# ── 4. 按钮状态 ───────────────────────────────────────────────────────────

def test_button_state():
    print("[4] 按钮状态机")
    check("「升级礼包」→ upgrade",
          nd_carnival.carnival_button(panel_frame(button="升级礼包"), REGION)[0] == "upgrade")
    check("「升级礼包」的状态带点击点（点在按钮上）",
          nd_carnival.carnival_button(panel_frame(button="升级礼包"), REGION)[1] is not None
          and abs(nd_carnival.carnival_button(panel_frame(button="升级礼包"), REGION)[1][0] - 0.784) < 0.01)
    check("「领取」→ claim",
          nd_carnival.carnival_button(panel_frame(button="领取"), REGION)[0] == "claim")
    check("「已领取」→ done（不能被当成还能领）",
          nd_carnival.carnival_button(panel_frame(button="已领取"), REGION)[0] == "done")
    check("「已结束」→ done",
          nd_carnival.carnival_button(panel_frame(button="已结束"), REGION)[0] == "done")
    check("「周六05：00开放领取」→ locked（不能把里面的「领取」当按钮）",
          nd_carnival.carnival_button([_frac(0.80, 0.72, "周六05：00开放领取", 220, 34)], REGION)[0]
          == "locked")
    check("「按钮暂不可用」→ locked",
          nd_carnival.carnival_button([_frac(0.84, 0.66, "按钮暂不可用", 160, 34)], REGION)[0]
          == "locked")
    check("这块区域没字 → unknown",
          nd_carnival.carnival_button([_frac(0.50, 0.16, "本周已获得升级次数5 / 5")], REGION)
          == ("unknown", None))
    check("面板中段的奖励名不会被当按钮",
          nd_carnival.carnival_button([_frac(0.16, 0.68, "概率获得以下奖励"),
                              _frac(0.30, 0.70, "升级石")], REGION)[0] == "unknown",
          nd_carnival.carnival_button([_frac(0.16, 0.68, "概率获得以下奖励"),
                              _frac(0.30, 0.70, "升级石")], REGION))


# ── 5. 编排 ───────────────────────────────────────────────────────────────

def _install_carnival_harness(*, upgrades=5, claims=1, claims_cap_two=False,
                              button_stuck=False, button_invisible=False,
                              claim_unverified=False, upgrade_cap=None,
                              upgrade_anim_frames=0, locked=False,
                              partial_after_upgrade=False,
                              locked_after_upgrade=False):
    """把 `_run_carnival_flow` 的外部依赖换成状态机桩。"""
    fake, calls = _fake_youli()
    saved = {}
    st = {"on_panel": False, "popup": False, "upgrades_left": upgrades,
          "claims_left": claims, "button": "升级礼包", "upgrade_clicks": 0,
          "claim_clicks": 0, "anim_left": 0, "anim_forever": False,
          "partial_pending": False, "upgrade_locked": False}

    def put(name, fn):
        mod = _OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    def partial_frame():
        # 2026-12-17 11:46:59 #872 实机帧（升级动画结束后的淡入帧）：正文 9 框齐全，
        # 含次数行 3/5 / 当前礼包 / 6 个礼包名，右下按钮区整块漏识。
        return [
            _frac(0.50, 0.155, "本周已获得升级次数3/5", 300, 40),
            _frac(0.499, 0.200, "达到100周课点(1/1)达到300周课点(1/1)获得2500风云令(0/1)", 600, 30),
            _frac(0.16, 0.546, "当前礼包", 110, 30),
            _frac(0.46, 0.593, "宗师狂欢礼", 120, 26),
            _frac(0.31, 0.593, "琉璃狂欢礼", 120, 26),
            _frac(0.037, 0.593, "欢礼", 60, 26),
            _frac(0.158, 0.593, "琼玉狂欢礼", 120, 26),
            _frac(0.766, 0.593, "盖世狂欢礼", 120, 26),
            _frac(0.916, 0.593, "无双狂欢礼", 120, 26),
        ]

    def frame():
        if not st["on_panel"]:
            return board_frame()
        if locked:
            # 2026-12-15 11:12 实跑帧：本周升级次数 2/5，按钮位是「按钮暂不可用」
            # +「周六05：00开放领取」
            return [
                _frac(0.50, 0.16, "本周已获得升级次数2 / 5", 300, 40),
                _frac(0.09, 0.57, "当前礼包", 110, 30),
                _frac(0.16, 0.68, "概率获得以下奖励", 220, 30),
                _frac(0.84, 0.66, "按钮暂不可用", 160, 34),
                _frac(0.80, 0.72, "周六05：00开放领取", 220, 34),
            ]
        if st["upgrade_locked"]:
            # 2026-12-17 11:46 第 2 轮：升级一次后按钮变「暂不可用」、本周 3/5
            return [
                _frac(0.50, 0.155, "本周已获得升级次数3/5", 300, 40),
                _frac(0.16, 0.546, "当前礼包", 110, 30),
                _frac(0.16, 0.68, "概率获得以下奖励", 220, 30),
                _frac(0.84, 0.66, "按钮暂不可用", 160, 34),
                _frac(0.80, 0.72, "周六05：00开放领取", 220, 34),
            ]
        button = "领取" if st["upgrades_left"] <= 0 else "升级礼包"
        if button_invisible:
            return [_frac(0.50, 0.16, "本周已获得升级次数5 / 5"),
                    _frac(0.09, 0.57, "当前礼包"),
                    _frac(0.16, 0.68, "概率获得以下奖励")]
        if st["button"] == "已领取":
            return panel_frame(button="已领取")
        if st["popup"]:
            return popup_frame(button=button)
        return panel_frame(button=button)

    def fake_scan(logger, hwnd):
        return frame(), None, REGION

    put("_youli", lambda: fake)
    put("read_board", lambda logger, hwnd: {
        "results": board_frame(), "image": None, "region": REGION,
        "cards": nd.build_cards([""] * 5, [120.0] * 5), "is_board": True,
    })
    put("_scan", fake_scan)

    def _anim_frame():
        # 实机 2026-12-14 07:23:23：点完「升级礼包」+1.8s 的全屏金色开箱动画，
        # 整屏只有「AR」「4」两个噪声框（面板被盖住，判页必假）。
        return [_frac(0.05, 0.10, "AR", 30, 20), _frac(0.49, 0.83, "4", 20, 20)]

    def fake_wait(logger, hwnd, predicate, stop_check, timeout):
        # 真 _wait_page 是轮询：动画期间每 0.6s 扫一帧都判不出页面。桩里把
        # upgrade_anim_frames 理解为「这几帧都是动画」，吃完后按真页面判。
        if st["anim_forever"]:
            return False, _anim_frame()
        if st["anim_left"] > 0:
            st["anim_left"] = 0
        if st["partial_pending"]:
            # 2026-12-17 #872：淡入帧已带「本周已获得升级次数3/5」+「当前礼包」，
            # 真 _wait_page 的判页标记 ≥2 会提前放行，但按钮区一个字都没认出来。
            st["partial_pending"] = False
            items = partial_frame()
            return bool(predicate(items)), items
        items = frame()
        return bool(predicate(items)), items

    fake._wait_page = fake_wait

    entry_pt = nd.CARNIVAL_ENTRY_POINT_FRAC

    def fake_click(logger, rect, frac):
        calls["click_frac"].append(tuple(frac))
        if not st["on_panel"]:
            if abs(frac[0] - nd.carnival_entry_point(board_frame(), REGION)[0]) < 0.05:
                st["on_panel"] = True
            return True
        if locked:
            return True
        if st["popup"]:
            return True
        if button_invisible:
            return True
        if st["upgrades_left"] > 0:
            # button_stuck：按钮点了不生效（文案永远停在「升级礼包」），用来测熔断
            st["upgrade_clicks"] += 1
            if not button_stuck:
                st["upgrades_left"] -= 1
                if locked_after_upgrade:
                    st["upgrade_locked"] = True
            if partial_after_upgrade:
                st["partial_pending"] = True
            if upgrade_anim_frames < 0:
                st["anim_forever"] = True
            elif upgrade_anim_frames > 0:
                st["anim_left"] = upgrade_anim_frames
            return True
        if st["button"] == "已领取":
            return True
        # 按钮此时应为「领取」
        st["claim_clicks"] += 1
        if claim_unverified:
            return True
        st["popup"] = True
        st["claims_left"] -= 1
        return True

    fake._click_frac = fake_click

    def fake_dismiss(logger, hwnd, stop_check):
        calls["dismiss"] += 1
        if st["popup"]:
            st["popup"] = False
            if st["claims_left"] <= 0:
                st["button"] = "已领取"
        return None

    fake._dismiss_popups = fake_dismiss

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return st, calls, entry_pt, restore


def test_flow_main():
    print("[5] 主路：升级到变「领取」→ 领取 → ESC 两次")
    st, calls, entry_pt, restore = _install_carnival_harness()
    try:
        ok, msg, gained = nd._do_carnival_gift(
            LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功", ok is True, msg)
    check("算收益", gained is True, msg)
    check("先点箱子入口（右下角，不是标签）",
          calls["click_frac"] and abs(calls["click_frac"][0][1] - entry_pt[1]) < 0.05,
          calls["click_frac"])
    check("升级点了 5 次（做到按钮变「领取」为止）",
          st["upgrade_clicks"] == 5, st["upgrade_clicks"])
    check("领取点了 1 次", st["claim_clicks"] == 1, st["claim_clicks"])
    check("收尾 ESC 两次", calls["escape"] == 2, calls["escape"])
    check("收尾回大世界走 _back_to_main_world", calls["back"] == 1, calls["back"])
    check("摘要写明升级次数与领取次数",
          "升级 5 次" in msg and "领取 1 次" in msg, msg)
    check("摘要写明 ESC 两次回主界面", "ESC 2 次回主界面" in msg, msg)


def test_flow_locked_not_open():
    print("[5c] 按钮暂不可用/开放领取：未开放跳过（2026-12-15 实跑）")
    st, calls, _pt, restore = _install_carnival_harness(locked=True)
    try:
        ok, msg, gained = nd._do_carnival_gift(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("未开放不算失败", ok is True, msg)
    check("未开放不算收益", gained is False, msg)
    check("不点升级/领取（只点入口箱子）", len(calls["click_frac"]) == 1, calls["click_frac"])
    check("不落失败取证", calls["record_failure"] == [], calls["record_failure"])
    check("仍 ESC 两次收尾回主界面", calls["escape"] == 2 and calls["back"] == 1, calls)
    check("摘要点明暂不可用/跳过", "暂不可用" in msg, msg)


def test_flow_upgrade_count_driven_by_button():
    print("[5b] 升级次数由按钮文案驱动（不是写死 5 次）")
    st, calls, _pt, restore = _install_carnival_harness(upgrades=3)
    try:
        ok, msg, gained = nd._do_carnival_gift(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("只升了 3 次就转领取", st["upgrade_clicks"] == 3, st["upgrade_clicks"])
    check("仍算成功并拿到收益", ok is True and gained is True, msg)
    check("摘要写 3 次（不是口径里的 5 次）", "升级 3 次" in msg, msg)


def test_flow_claim_twice():
    print("[6] 领两次（按钮还是「领取」就继续领）")
    st, calls, _pt, restore = _install_carnival_harness(claims=2)
    try:
        ok, msg, gained = nd._do_carnival_gift(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("领了两次", st["claim_clicks"] == 2, st["claim_clicks"])
    check("成功且算收益", ok is True and gained is True, msg)
    check("摘要写领取 2 次", "领取 2 次" in msg, msg)
    check("两次领完只 ESC 两次（没有多按）", calls["escape"] == 2, calls["escape"])


def test_flow_upgrade_animation_settle():
    print("[6b] 升级动画/「升级成功」过后面板才回来（2026-12-14 实机 #807）")
    # 实机：07:23:21 点「升级礼包」→ +1.8s 整屏金色开箱动画（只有 AR/4 两个噪声框）
    # → +2.4s「升级成功」→ 约 +3~4s 面板回来。旧实现点完 1.2s 就判页 → 判「不在面板」
    # 并落 #807。现在等 12s 面板回来（fake_wait 先喂 3 帧动画再给面板）。
    st, calls, _pt, restore = _install_carnival_harness(upgrade_anim_frames=3)
    try:
        ok, msg, gained = nd._do_carnival_gift(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("动画演完面板回来后照常升级 5 次", st["upgrade_clicks"] == 5, st["upgrade_clicks"])
    check("没把动画帧判成「不在面板」", ok is True and gained is True, msg)
    check("动画期间不额外乱点（入口 1 + 升级 5 + 领取 1）",
          len(calls["click_frac"]) == 7, len(calls["click_frac"]))
    check("没有误落失败取证", calls["record_failure"] == [], calls["record_failure"])


def test_flow_upgrade_animation_never_ends():
    print("[6c] 动画一直不结束 → 12s 后如实失败（不无限等、不盲点）")
    st, calls, _pt, restore = _install_carnival_harness(upgrade_anim_frames=-1)
    try:
        ok, msg, gained = nd._do_carnival_gift(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("如实失败", ok is False and gained is False, msg)
    check("失败文案写明没回到面板", "没回到风云狂欢礼面板" in msg, msg)
    check("只点了一次升级就停手", st["upgrade_clicks"] == 1, st["upgrade_clicks"])
    check("失败也先取证", "风云狂欢礼升级" in calls["record_failure"],
          calls["record_failure"])


def test_flow_post_upgrade_partial_frame_settles():
    print("[6d] 升级后淡入帧按钮区整块漏识 → 短轮询重扫拿到 locked，不判红（2026-12-17 #872）")
    st, calls, _pt, restore = _install_carnival_harness(
        partial_after_upgrade=True, locked_after_upgrade=True)
    try:
        ok, msg, gained = nd._do_carnival_gift(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("不算失败", ok is True, msg)
    check("不算收益（只是升级后暂不可用，没领到）", gained is False, msg)
    check("漏识帧不触发盲点/二次升级（入口 1 + 升级 1 = 2 次点击）",
          st["upgrade_clicks"] == 1 and len(calls["click_frac"]) == 2,
          calls["click_frac"])
    check("不落失败取证", calls["record_failure"] == [], calls["record_failure"])
    check("仍 ESC 两次收尾回主界面", calls["escape"] == 2 and calls["back"] == 1, calls)
    check("摘要写明升级次数与升级后暂不可用/跳过领取",
          "升级 1 次" in msg and "暂不可用" in msg and "跳过领取" in msg, msg)


def test_flow_honest_failures():
    print("[7] 诚实失败")
    # 7a 按钮一直不变成「领取」→ 升满熔断后如实失败
    st, calls, _pt, restore = _install_carnival_harness(button_stuck=True)
    try:
        ok, msg, gained = nd._do_carnival_gift(
            LOG, 777, {"carnival": {"upgrade_times": 3}}, REGION, None, None)
    finally:
        restore()
    check("按钮不变成「领取」→ 失败", ok is False and gained is False, msg)
    check("失败文案点明次数与「领取」", "3 次" in msg and "领取" in msg, msg)
    check("点满熔断上限就停（3 次）", st["upgrade_clicks"] == 3, st["upgrade_clicks"])
    check("失败也先取证", "风云狂欢礼升级" in calls["record_failure"],
          calls["record_failure"])

    # 7b 点了「领取」既没浮层也没变「已领取」→ 如实失败
    st2, calls2, _pt2, restore2 = _install_carnival_harness(claim_unverified=True)
    try:
        ok2, msg2, gained2 = nd._do_carnival_gift(LOG, 777, {}, REGION, None, None)
    finally:
        restore2()
    check("领取没证据 → 失败", ok2 is False and gained2 is False, msg2)
    check("失败文案点明「既没出领奖浮层也没变成已领取」",
          "没出领奖浮层" in msg2 and "已领取" in msg2, msg2)
    check("领取失败也取证", "风云狂欢礼领取" in calls2["record_failure"],
          calls2["record_failure"])

    # 7c 按钮文案一次都读不出 → 盲点一次后如实失败，不无限空点
    st3, calls3, _pt3, restore3 = _install_carnival_harness(button_invisible=True)
    try:
        ok3, msg3, gained3 = nd._do_carnival_gift(LOG, 777, {}, REGION, None, None)
    finally:
        restore3()
    check("按钮读不出 → 失败", ok3 is False and gained3 is False, msg3)
    check("文案读不出的失败文案", "按钮文案读不出" in msg3, msg3)
    check("只盲点一次（入口 + 1 次按钮）", len(calls3["click_frac"]) == 2,
          calls3["click_frac"])
    check("盲点后仍按口径 ESC 两次收尾", calls3["escape"] == 2, calls3["escape"])


def test_flow_disabled_and_exception():
    print("[8] 开关与异常兜底")
    st, calls, _pt, restore = _install_carnival_harness()
    try:
        ok, msg, gained = nd._do_carnival_gift(
            LOG, 777, {"carnival": {"enabled": False}}, REGION, None, None)
    finally:
        restore()
    check("carnival.enabled=false → 跳过且不失败", ok is True and gained is False, msg)
    check("跳过时一下都不点", calls["click_frac"] == [], calls["click_frac"])

    st2, calls2, _pt2, restore2 = _install_carnival_harness()
    saved = nd_carnival.carnival_button

    def boom(*_a, **_k):
        raise RuntimeError("模拟按钮状态解析炸了")

    nd_carnival.carnival_button = boom
    try:
        raised = None
        try:
            ok2, msg2, _gained2 = nd._do_carnival_gift(LOG, 777, {}, REGION, None, None)
        except Exception as exc:  # noqa: BLE001 - 这里就是要证明它不该抛
            raised = exc
            ok2, msg2, _gained2 = True, "", True
    finally:
        nd_carnival.carnival_button = saved
        restore2()
    check("子流程异常不抛出 _do_carnival_gift", raised is None, raised)
    check("异常转成失败文案", ok2 is False and "风云狂欢礼子流程异常" in msg2, msg2)
    check("异常也先取证",
          any("异常" in str(s) for s in calls2["record_failure"]),
          calls2["record_failure"])


# ── 9. 接线 ───────────────────────────────────────────────────────────────

def test_wiring():
    print("[9] 接线")
    runtime_dir = PROJECT_ROOT / "src" / "game_auto" / "runtime"
    daily_src = (runtime_dir / "nshm_daily.py").read_text(encoding="utf-8")
    carnival_src = (runtime_dir / "nshm_daily_carnival.py").read_text(encoding="utf-8")
    check("看板有风云狂欢礼入口函数", "def _do_carnival_gift(" in carnival_src)
    check("看板编排调用风云狂欢礼（打开看板之后、五卡轮转之前）",
          0 <= daily_src.find("carnival._do_carnival_gift(")
          < daily_src.find("board_mod.plan_next_action("))
    check("风云狂欢礼失败不阻断五卡（只记摘要）",
          "风云狂欢礼{'完成' if carnival_ok else '失败'}" in daily_src)
    check("收益口径含风云狂欢礼", "carnival_gained" in daily_src)
    check("判据函数已定义", "def _is_carnival_page(" in carnival_src)
    check("按钮状态机已定义", "def carnival_button(" in carnival_src)
    check("角标解析已定义", "def carnival_badge(" in carnival_src)
    check("入口点已定义", "def carnival_entry_point(" in carnival_src)
    check("取证仍走统一入口",
          "record_flow_failure" not in daily_src
          and "record_flow_failure" not in carnival_src)

    import suite_page_judgement_policy as policy
    check("风云狂欢礼判页已登记",
          ("nshm_daily_carnival.py", "_is_carnival_page") in policy.REGISTRY)

    import json
    example = json.loads((PROJECT_ROOT / "flow_configs.example.json").read_text(encoding="utf-8"))
    steps = (example.get("NSHM_DAILY") or {}).get("steps") or []
    check("示例配置仍是看板动作（风云狂欢礼不需要新增步骤/流程键）",
          steps and steps[0].get("action") == "nshm_daily", steps[:1])


def main():
    test_page_judgement()
    test_badge()
    test_entry_point()
    test_button_state()
    test_flow_main()
    test_flow_locked_not_open()
    test_flow_upgrade_count_driven_by_button()
    test_flow_claim_twice()
    test_flow_upgrade_animation_settle()
    test_flow_upgrade_animation_never_ends()
    test_flow_post_upgrade_partial_frame_settles()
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
