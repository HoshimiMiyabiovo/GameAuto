# -*- coding: utf-8 -*-
"""逆水寒「风云宝箱 · 开宝奖励小图标」亮度闸回归（2026-12-27 建立）。

用户 12-27 口径（附 1915×1076 实机帧）：「这个也可以领」——帧上本周开宝次数 25、
已拥有风云宝箱 0，右上三颗开宝奖励小图标里前两颗盖着「已领」，第三颗（开宝 24 次解锁）
带白色光晕。当天四轮实跑的日志却是：

    开宝前「本周开宝次数」=25 → 已拥有 0 个，不再点开箱按钮
    → 风云宝箱无收益（…福袋 4 个（未见领取反馈）；开宝奖励小图标 3 个…）

也就是三颗图标都点了、一个「恭喜获得」都没弹。同帧量出来的灰度：

    第三颗（可领）  198~205 均值 / 36~46% 亮像素
    前两颗（已领）   97~107 均值 /  0~ 2% 亮像素

所以本套件锁死改后的口径：
1. 亮度闸：`box_reward_icon_lit` / `box_reward_icon_targets` —— 只点 ≥160 的（可领），
   亮的在前、右边先点；**截图/亮度量不到时退回老口径「三颗都点一下」**（不静默失效）；
2. 顺序：**先点亮的图标、再点礼袋**——已领/未解锁的图标与礼袋点开只弹物品说明，
   先点它们会把后面那颗真可领的挡在弹层下面；
3. 到账证据两条：弹领奖浮层，**或**该图标光晕熄灭（亮度掉回暗档）；
4. 点完仍亮 → 只补点一次，仍无反馈就如实写「到账 0 颗」，不算收益也不算失败；
5. 三颗全暗 → 一颗都不点；空态（0 箱 0 次）→ 整段跳过（沿用 12-15 口径）。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_box_reward_icon_20261227.py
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

from PIL import Image, ImageDraw  # noqa: E402

from game_auto.runtime import nshm_daily as nd  # noqa: E402
from game_auto.runtime import (  # noqa: E402
    nshm_daily_board as nd_board,
    nshm_daily_common as nd_common,
    nshm_daily_weekly_box as nd_box,
)

FAILURES = []
LOG = logging.getLogger("nshm_box_reward_icon_test")
LOG.setLevel(logging.CRITICAL)

REGION = (0, 0, 1919, 1079)
ICON_POINTS = nd_box.BOX_REWARD_ICON_POINTS_FRAC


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


def _frac(x, y, text, w=40, h=20):
    return ocr(text, x * REGION[2], y * REGION[3], w, h)


# ── 帧文字（按 12-27 实机帧落点）──────────────────────────────────────────

def board_frame():
    return [
        _frac(0.06, 0.06, "青崖书", 90, 40),
        _frac(0.36, 0.18, "活力"),
        _frac(0.36, 0.46, "推荐"),
        _frac(0.167, 0.152, "本周风云宝箱", 150, 30),
        _frac(0.169, 0.431, "本周风云宝箱与风云礼袋", 220, 28),
        _frac(0.48, 0.60, "游历", 80, 40),
        _frac(0.48, 0.84, "日课点进度", 120, 30),
    ]


def panel_frame(owned=0, times=25):
    """12-27 实机帧：本周开宝次数 25、已拥有风云宝箱 0、四个礼袋数字 6600~7500。"""
    return [
        _frac(0.815, 0.050, f"本周开宝次数：{times}", 190, 26),
        _frac(0.609, 0.271, f"已拥有风云宝箱:{owned}", 190, 26),
        _frac(0.149, 0.349, "风云宝箱获取途径：", 210, 26),
        _frac(0.224, 0.498, "本周解锁宝箱15/15，上限最多累积至30", 420, 26),
        _frac(0.196, 0.884, "6600", 70, 24),
        _frac(0.273, 0.884, "6900", 70, 24),
        _frac(0.351, 0.884, "7200", 70, 24),
        _frac(0.430, 0.884, "7500", 70, 24),
        _frac(0.896, 0.612, "开启", 60, 26),
        _frac(0.896, 0.643, "五次", 60, 26),
        _frac(0.825, 0.740, "开启", 60, 26),
        _frac(0.827, 0.770, "一次", 60, 26),
    ]


def popup_frame(owned=0, times=25):
    return panel_frame(owned=owned, times=times) + [
        _frac(0.517, 0.335, "恭喜获得", 160, 40),
        _frac(0.50, 0.88, "点击空白处关闭界面", 260, 34),
    ]


def make_image(lit):
    """按「哪几颗亮」造一张截图：亮的格子填 210（实测 198~205）、暗的填 100（97~107）。

    格子形状与 `BOX_REWARD_ICON_CELL_HALF` 完全一致，`_mean_brightness` 取到的就是填进去的值。
    """
    img = Image.new("L", (REGION[2], REGION[3]), 40)
    draw = ImageDraw.Draw(img)
    hw, hh = nd_box.BOX_REWARD_ICON_CELL_HALF
    for point, on in zip(ICON_POINTS, lit, strict=True):
        cx, cy = point[0] * REGION[2], point[1] * REGION[3]
        x0, y0 = cx - hw * REGION[2], cy - hh * REGION[3]
        x1, y1 = cx + hw * REGION[2], cy + hh * REGION[3]
        draw.rectangle([x0, y0, x1, y1], fill=210 if on else 100)
    return img


# ── nshm_youli 最小替身 ────────────────────────────────────────────────────

def _fake_youli():
    calls = {"click_frac": [], "escape": 0, "dismiss": 0, "back": 0, "record_failure": []}

    def _texts(results):
        return [nd._norm(str(r.get("text") or "")) for r in (results or [])
                if float(r.get("confidence") or 0) >= 0.5]

    fake = types.SimpleNamespace(
        FLOW_KEY="NSHM_DAILY",
        REWARD_POPUP_TEXTS=("恭喜获得", "获得物品"),
        BLANK_CLOSE_TEXTS=("点击空白",),
        _norm=lambda t: "".join(str(t or "").split()).lower(),
        _texts=_texts,
        _count_markers=lambda ts, ws: sum(1 for w in ws if any(nd._norm(w) in t for t in ts)),
        _hit=lambda ts, ws: any(any(nd._norm(w) in t for t in ts) for w in ws),
        _is_qingyashu_page=lambda results: (
            "青崖书" in _texts(results) and any(w in _texts(results)
                                              for w in ("推荐", "日课点进度"))),
        _is_main_world=lambda results: any(nd._norm("跳跃") in t for t in _texts(results)),
        _stopped=lambda chk: bool(chk and chk()),
        _sleep=lambda sec, chk=None: True,
        _press_escape=lambda logger: calls.__setitem__("escape", calls["escape"] + 1),
        _click_screen=lambda logger, center: True,
        _find_point=lambda results, words, rect=None, region_frac=None: None,
        _record_failure=lambda logger, hwnd, stage, detail, results, **kw: calls[
            "record_failure"].append(stage),
        _back_to_main_world=lambda logger, hwnd, stop_check: (
            calls.__setitem__("back", calls["back"] + 1), (True, "已回大世界", []))[1],
    )
    return fake, calls


# ── 1. 亮度闸纯函数 ───────────────────────────────────────────────────────

def test_brightness_gate():
    print("[1] 亮度闸：亮的才算可领，量不到退回老口径")
    bright = make_image((False, False, True))
    dark = make_image((False, False, False))
    firsts = [nd_box.box_reward_icon_lit(bright, REGION, pt) for pt in ICON_POINTS]
    check("暗格子读数落在 97~107 档", 95 <= firsts[0] <= 110, firsts[0])
    check("亮格子读数落在 198~215 档", 195 <= firsts[2] <= 215, firsts[2])
    check("阈值 160 落在两档中间",
          firsts[0] < nd_box.BOX_REWARD_ICON_LIT_MIN < firsts[2],
          (firsts[0], nd_box.BOX_REWARD_ICON_LIT_MIN, firsts[2]))

    targets, lit = nd_box.box_reward_icon_targets(bright, REGION)
    check("只留亮的那颗", targets == [ICON_POINTS[2]], targets)
    check("返回点前灰度供事后比对", lit.get(ICON_POINTS[2]) is not None, lit)

    check("三颗全暗 → 一颗都不点",
          nd_box.box_reward_icon_targets(dark, REGION)[0] == [], None)

    targets, lit = nd_box.box_reward_icon_targets(None, REGION)
    check("截图拿不到 → 三颗都要（不静默失效）", len(targets) == 3, targets)
    check("拿不到亮度时按从右往左点", [round(p[0], 4) for p in targets]
          == sorted([round(p[0], 4) for p in ICON_POINTS], reverse=True), targets)
    check("拿不到亮度时全为 None", all(v is None for v in lit.values()), lit)

    both = make_image((True, False, True))
    order = nd_box.box_reward_icon_targets(both, REGION)[0]
    check("两颗都亮 → 亮的在前、右边先点",
          [round(p[0], 4) for p in order] == [round(ICON_POINTS[2][0], 4),
                                              round(ICON_POINTS[0][0], 4)], order)


# ── 2~7. 流程 ─────────────────────────────────────────────────────────────

def _install_harness(*, owned=0, times=25, lit=(False, False, True),
                     icon_popups=True, dim_after_click=False, image_ok=True):
    fake, calls = _fake_youli()
    saved = {}
    st = {
        "on_panel": False, "popup": False, "lit": list(lit),
        "owned": owned, "times": times, "icon_clicks": 0, "bag_clicks": 0,
        "clicks": [],
    }

    def put(name, fn):
        mod = nd_common if name in ("_youli", "_scan") else nd_board
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    def frame():
        if st["popup"]:
            return popup_frame(owned=st["owned"], times=st["times"])
        if st["on_panel"]:
            return panel_frame(owned=st["owned"], times=st["times"])
        return board_frame()

    def scan(logger, hwnd):
        return frame(), (make_image(st["lit"]) if image_ok else None), REGION

    put("_youli", lambda: fake)
    put("_scan", scan)
    put("read_board", lambda logger, hwnd: {
        "results": board_frame(), "image": None, "region": REGION,
        "cards": nd.build_cards([""] * 5, [120.0] * 5), "is_board": True,
    })
    fake._wait_page = lambda logger, hwnd, predicate, stop_check, timeout: (
        bool(predicate(frame())), frame())

    def fake_click(logger, rect, point):
        x, y = float(point[0]), float(point[1])
        calls["click_frac"].append((x, y))
        st["clicks"].append(("icon" if y < 0.2 else
                             "bag" if y > 0.8 else
                             "panel" if st["on_panel"] else "entry", x, y))
        if not st["on_panel"] and not st["popup"]:
            if x < 0.3 and abs(y - nd_box.BOX_ENTRY_POINT_FRAC[1]) < 0.06:
                st["on_panel"] = True
            return True
        if y < 0.2:                                   # 右上开宝奖励小图标
            st["icon_clicks"] += 1
            idx = min(range(3), key=lambda i: abs(ICON_POINTS[i][0] - x))
            if icon_popups:
                st["popup"] = True
            elif dim_after_click:
                st["lit"][idx] = False
            return True
        if y > 0.8:                                   # 左下风云礼袋
            st["bag_clicks"] += 1
            return True
        return True

    fake._click_frac = fake_click

    def fake_dismiss(logger, hwnd, stop_check):
        calls["dismiss"] += 1
        st["popup"] = False

    fake._dismiss_popups = fake_dismiss
    fake._press_escape = lambda logger: (
        calls.__setitem__("escape", calls["escape"] + 1),
        st.__setitem__("on_panel", False),
        st.__setitem__("popup", False))[0]

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return st, calls, restore


def test_flow_only_lit_icon():
    print("[2] 12-27 实机态：25 次 / 0 箱 / 只第三颗亮 → 只点那一颗并领到")
    st, calls, restore = _install_harness()
    try:
        ok, msg, gained = nd_box._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功", ok is True, msg)
    check("算收益（真领到浮层）", gained is True, msg)
    check("只点了 1 次图标（不再盲点两颗已领的）", st["icon_clicks"] == 1, st["icon_clicks"])
    check("点的是最右那颗（开宝 24 次解锁）",
          any(abs(x - ICON_POINTS[2][0]) < 1e-3 for (k, x, _y) in st["clicks"] if k == "icon"),
          st["clicks"])
    check("礼袋仍照点 4 个", st["bag_clicks"] == 4, st["bag_clicks"])
    check("领奖浮层关掉 1 次", calls["dismiss"] == 1, calls["dismiss"])
    check("摘要写明亮 1/3 颗、到账 1 颗",
          "亮 1/3 颗" in msg and "到账 1 颗" in msg, msg)
    check("0 箱时一个开箱按钮都不点（本周开宝次数 25 不是 0）",
          all(k != "panel" for (k, _x, _y) in st["clicks"]), st["clicks"])


def test_flow_glow_off():
    print("[3] 不弹浮层但光晕熄灭 → 也算到账（有的奖励直接进背包）")
    st, calls, restore = _install_harness(icon_popups=False, dim_after_click=True)
    try:
        ok, msg, gained = nd_box._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功且算收益", ok is True and gained is True, msg)
    check("只点 1 次（光晕熄灭就不再补点）", st["icon_clicks"] == 1, st["icon_clicks"])
    check("摘要写到账 1 颗", "到账 1 颗" in msg, msg)


def test_flow_stays_lit():
    print("[4] 点完仍亮 → 只补点一次，仍无反馈 → 到账 0 颗（不算收益、不失败）")
    st, calls, restore = _install_harness(icon_popups=False, dim_after_click=False)
    try:
        ok, msg, gained = nd_box._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("仍然成功收口", ok is True, msg)
    check("不算收益（没证据就是没领到）", gained is False, msg)
    check("补点一次共 2 次（不无限连点）", st["icon_clicks"] == 2, st["icon_clicks"])
    check("摘要写「点 2 次、到账 0 颗」",
          "点 2 次" in msg and "到账 0 颗" in msg, msg)
    check("没落失败取证", calls["record_failure"] == [], calls["record_failure"])


def test_flow_all_dark():
    print("[5] 三颗全暗（本周都领过了）→ 一颗都不点")
    st, calls, restore = _install_harness(lit=(False, False, False))
    try:
        ok, msg, gained = nd_box._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功", ok is True, msg)
    check("不算收益", gained is False, msg)
    check("图标一次都不点（点开只会弹物品说明挡住后面）",
          st["icon_clicks"] == 0, st["icon_clicks"])
    check("礼袋照点 4 个", st["bag_clicks"] == 4, st["bag_clicks"])
    check("摘要写「亮 0/3 颗」", "亮 0/3 颗" in msg, msg)


def test_flow_no_image():
    print("[6] 截图拿不到 → 退回老口径「三颗都点一下」，文案也照旧")
    st, calls, restore = _install_harness(image_ok=False)
    try:
        ok, msg, gained = nd_box._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("三颗都点", st["icon_clicks"] == 3, st["icon_clicks"])
    check("成功且算收益（弹了浮层）", ok is True and gained is True, msg)
    check("摘要退回老文案「开宝奖励小图标 3 个」", "开宝奖励小图标 3 个" in msg, msg)


def test_flow_icon_before_bags():
    print("[7] 顺序：亮的图标在前、礼袋在后（免得物品说明挡住真可领的）")
    st, calls, restore = _install_harness(icon_popups=True)
    try:
        nd_box._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    kinds = [k for (k, _x, _y) in st["clicks"]]
    first_icon = kinds.index("icon") if "icon" in kinds else -1
    first_bag = kinds.index("bag") if "bag" in kinds else -1
    check("图标点击发生在第一个礼袋之前",
          first_icon >= 0 and first_bag > first_icon, kinds)


def test_flow_empty_state():
    print("[8] 空态（0 箱 0 次）→ 整段跳过，沿用 12-15 口径")
    st, calls, restore = _install_harness(owned=0, times=0, lit=(False, False, False))
    try:
        ok, msg, gained = nd_box._do_weekly_box(LOG, 777, {}, REGION, None, None)
    finally:
        restore()
    check("成功但不算收益", ok is True and gained is False, msg)
    check("图标/礼袋一颗都不点",
          st["icon_clicks"] == 0 and st["bag_clicks"] == 0,
          (st["icon_clicks"], st["bag_clicks"]))
    check("摘要写明跳过", "跳过福袋/开宝奖励小图标" in msg, msg)


def main():
    test_brightness_gate()
    test_flow_only_lit_icon()
    test_flow_glow_off()
    test_flow_stays_lit()
    test_flow_all_dark()
    test_flow_no_image()
    test_flow_icon_before_bags()
    test_flow_empty_state()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项:")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
