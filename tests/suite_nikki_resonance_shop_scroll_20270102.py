"""2027-01-02 无限暖暖「共鸣商店买满重进后移到底部 + 恭喜获得淡入竞态」回归。

背景（失败记录 #1147）：
  1. 2027-01-01 12:53:49 买第 5 个共鸣水晶（1→0）后，12:53:51.040 扫帧时屏幕上已出现
     「恭喜获得」，但右下「空白区域继续」还在淡入未渲染；`_dismiss_continue_screens`
     只扫一眼就返回 0，紧接着 `_buy_one` 复扫限购仍被浮层挡住（1→None），误判
     `unconfirmed`（实际已到账）并跳过写 `monthly_sequence:nikki_resonance_shop`。
  2. 2027-01-02 11:35:41 重跑进入「静谧水滴兑换」，已买满的两件道具在游戏内移到了
     滚动列表底部（首屏第 1 格变成噗灵×2000），`_buy_plan_items` 不翻页直接判
     「未找到」并每日重复报错。

覆盖：
  1. `_dismiss_continue_screens`：见到「恭喜获得」时短等「空白区域继续」淡入、早退与停止；
  2. `_buy_one`：晚到奖励浮层恢复不误判 `unconfirmed`、卡片自身 `已售罄` 标记与跨列/跨行隔离；
  3. `_buy_plan_items` + `scroll_fn`：全售罄移到底部闭环、半买半售罄优先先买当前屏再翻页、
     真实未找到与部分未找到均不写月度标记；
  4. `_grid_changed` / `_make_grid_scroller` / `_drag_grid_vertical` / `_run_resonance_shop`：
     抖动容忍、新增文本/位移检测、滚轮优先→列缝拖动兜底→到底返回 False、异常也松左键、接线验证。

跑法：.venv\\Scripts\\python.exe tests\\suite_nikki_resonance_shop_scroll_20270102.py
"""

from __future__ import annotations

import io
import logging
import sys
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.nikki_calendar as nc  # noqa: E402
import game_auto.runtime.nikki_common as ncommon  # noqa: E402
import game_auto.runtime.nikki_crystal_exchange as nce  # noqa: E402
import game_auto.runtime.nikki_resonance_shop as nrs  # noqa: E402

NK_MODULES = (nc, ncommon, nce, nrs)
RECT = (0, 0, 1920, 1080)
LOGGER = logging.getLogger("test_nikki_resonance_scroll")
LOGGER.addHandler(logging.NullHandler())
FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} :: {detail}")
        FAILURES.append(name)


def _row(text, cx, cy, conf=0.95):
    return {
        "text": text,
        "confidence": conf,
        "center": (cx, cy),
        "box": (cx - 40, cy - 14, cx + 40, cy + 14),
    }


@contextmanager
def _patch(name, *args, **kwargs):
    with ExitStack() as stack:
        stub = args[0] if args else mock.MagicMock(**kwargs)
        for mod in NK_MODULES:
            if hasattr(mod, name):
                stack.enter_context(mock.patch.object(mod, name, stub))
        yield stub


class _FakeTime:
    def __init__(self):
        self.now = 100.0

    def time(self):
        self.now += 0.2
        return self.now

    def sleep(self, seconds):
        self.now += max(0.0, float(seconds))

    def strftime(self, fmt):
        return "2027-01"


def _serene_top_rows(with_items=(), limit_map=None):
    rows = [
        _row("商城", 148, 51, 0.99),
        _row("购物车", 323, 50, 0.99),
        _row("澎湃浪花兑换", 292, 229, 0.99),
        _row("静谧水滴兑换", 292, 351, 0.99),
        _row("万象星实×1250", 1391, 355, 0.99),
        _row("璨光棱镜", 1666, 355, 0.99),
        _row("流辉棱镜", 558, 668, 0.99),
        _row("虹彩棱镜", 835, 668, 0.99),
        _row("噗灵×2000", 558 if not with_items else 1114, 355, 0.99),
        _row("纯真丝线×10", 835 if not with_items else 1391, 355, 0.99),
    ]
    limits = limit_map or {}
    xs = (558, 835)
    for idx, name in enumerate(with_items):
        cx = xs[idx % len(xs)]
        rows.append(_row(name, cx, 355, 1.0))
        if name in limits:
            rows.append(_row(f"本月限购 {limits[name]}/5", cx + 50, 162, 1.0))
    return rows


def _serene_bottom_rows(bottom_items, limit_map):
    rows = [
        _row("商城", 148, 51, 0.99),
        _row("购物车", 323, 50, 0.99),
        _row("疗愈花露", 558, 355, 0.95),
        _row("心碎补丁", 835, 355, 0.95),
    ]
    xs = (558, 835)
    for idx, name in enumerate(bottom_items):
        cx = xs[idx % len(xs)]
        rows.append(_row(name, cx, 668, 1.0))
        rows.append(_row(f"本月限购 {limit_map[name]}/5", cx + 50, 475, 1.0))
    return rows


def test_dismiss_continue_fade_in_race():
    print("[1] _dismiss_continue_screens 淡入等待与早退")
    ft = _FakeTime()
    frames = [
        [_row("恭喜获得", 958, 280), _row("UID 100000001", 69, 1062)],
        [_row("恭喜获得", 960, 279), _row("/ 空白区域继续", 1727, 1037)],
        [_row("噗灵×2000", 558, 355)],
    ]
    idx = {"i": 0}
    clicks = []
    sleeps = []

    def _ocr(_logger, _hwnd, region=None):
        i = min(idx["i"], len(frames) - 1)
        idx["i"] += 1
        return frames[i]

    with _patch("time", ft), \
            _patch("_ocr_full", _ocr), \
            _patch("_sleep", lambda sec, stop_check=None: (sleeps.append(sec) or ft.sleep(sec) or True)), \
            _patch("_click_ratio", lambda _l, _h, frac, _lbl: clicks.append(frac) or True):
        got = ncommon._dismiss_continue_screens(LOGGER, 123, max_rounds=3)
    check("先见恭喜获得后等待空白区域继续并点掉", got == 1 and len(clicks) == 1, (got, clicks))
    check("淡入期间短等使用了 CONTINUE_POLL_INTERVAL",
          ncommon.CONTINUE_POLL_INTERVAL in sleeps, sleeps)

    # 无恭喜获得也无空白区域继续 → 零等待立刻返回 0
    sleeps2 = []
    with _patch("time", ft), \
            _patch("_ocr_full", lambda *a, **k: [_row("噗灵×2000", 558, 355)]), \
            _patch("_sleep", lambda sec, stop_check=None: (sleeps2.append(sec) or True)):
        got2 = ncommon._dismiss_continue_screens(LOGGER, 123, max_rounds=3)
    check("正常商店帧零额外等待直接返回 0", got2 == 0 and not sleeps2, (got2, sleeps2))

    # 恭喜获得自己消失（没出空白区域继续）→ 提前停止等待
    frames3 = [[_row("恭喜获得", 958, 280)], [_row("噗灵×2000", 558, 355)]]
    i3 = {"i": 0}
    with _patch("time", ft), \
            _patch("_ocr_full", lambda *a, **k: frames3[min(i3.__setitem__("i", i3["i"] + 1) or i3["i"] - 1, 1)]), \
            _patch("_sleep", lambda sec, stop_check=None: (ft.sleep(sec) or True)):
        got3 = ncommon._dismiss_continue_screens(LOGGER, 123, max_rounds=2)
    check("恭喜获得消失后提前退出等待并返回 0", got3 == 0 and i3["i"] == 2, (got3, i3))

    # 用户停止 → 立刻退出
    with _patch("time", ft), \
            _patch("_ocr_full", lambda *a, **k: [_row("恭喜获得", 958, 280)]), \
            _patch("_sleep", lambda sec, stop_check=None: False):
        got4 = ncommon._dismiss_continue_screens(LOGGER, 123, stop_check=lambda: False, max_rounds=2)
    check("等待期间收到停止 → 返回 0 不继续等", got4 == 0, got4)


def test_buy_one_late_reward_and_sold_out_markers():
    print("[2] _buy_one 晚到奖励浮层恢复 & 卡片售罄角标")
    ft = _FakeTime()
    # 模拟：确认后 1.0s 时还在过渡帧（未现奖励页），0.8s 后 fresh 扫描正停在「恭喜获得」
    state = {"phase": "grid", "cleared": False}
    clicks = []

    def _ocr(_logger, _hwnd, region=None):
        p = state["phase"]
        if p == "grid":
            return _serene_top_rows(with_items=("共鸣水晶",), limit_map={"共鸣水晶": 1})
        if p == "dialog":
            return [_row("兑换", 961, 226), _row("确认", 955, 789)]
        if p == "confirm_lag":
            state["phase"] = "reward_late"
            return [_row("UID 100000001", 69, 1062)]
        if p == "reward_late":
            return [_row("恭喜获得", 960, 279), _row("/ 空白区域继续", 1727, 1037)]
        return _serene_top_rows()

    def _click(pt):
        clicks.append(pt)
        if state["phase"] == "grid":
            state["phase"] = "dialog"
        elif state["phase"] == "dialog":
            state["phase"] = "confirm_lag"

    def _click_ratio(_l, _h, frac, _lbl):
        if state["phase"] == "reward_late":
            state["phase"] = "after_grid"
            state["cleared"] = True
        return True

    with _patch("time", ft), \
            _patch("_window_rect", lambda _h: RECT), \
            _patch("_ocr_full", _ocr), \
            _patch("_click", _click), \
            _patch("_click_ratio", _click_ratio), \
            _patch("_sleep", lambda sec, stop_check=None: (ft.sleep(sec) or True)):
        out = ncommon._buy_one(LOGGER, 123, "共鸣水晶", grid_frac=nrs.SHOP_GRID_REGION)
    check("晚到奖励浮层被补清并确认为 purchased（不再 misjudge unconfirmed）",
          out["state"] == "purchased" and state["cleared"], (out, state))

    # 卡片直接标「已售罄」且读不到「本月限购 0/5」→ 零点击判 sold_out
    sold_rows = [
        _row("启示水晶", 558, 668, 1.0),
        _row("已售罄", 558, 560, 0.96),
    ]
    sold_clicks = []
    with _patch("_window_rect", lambda _h: RECT), \
            _patch("_ocr_full", lambda *a, **k: sold_rows), \
            _patch("_click", lambda pt: sold_clicks.append(pt)), \
            _patch("_dismiss_continue_screens", lambda *a, **k: 0):
        out_sold = ncommon._buy_one(LOGGER, 123, "启示水晶", grid_frac=nrs.SHOP_GRID_REGION)
    check("同卡「已售罄」文字直接判 sold_out 且不点击",
          out_sold["state"] == "sold_out" and not sold_clicks, (out_sold, sold_clicks))

    # 跨列/跨行邻居的「已售罄」绝不能串卡
    neighbor_col = [_row("启示水晶", 558, 668), _row("已售罄", 835, 560)]
    neighbor_row = [_row("启示水晶", 558, 355), _row("已售罄", 558, 490)]
    check("相邻列「已售罄」不串到当前卡",
          ncommon._has_sold_out_near(neighbor_col, (558, 668), RECT) is None)
    check("下一行「已售罄」不串到当前卡",
          ncommon._has_sold_out_near(neighbor_row, (558, 355), RECT) is None)


def test_buy_plan_with_scroll():
    print("[3] _buy_plan_items 翻页找移到底部的已买完商品")
    plan = {
        "enabled": True,
        "items": [{"name": "启示水晶", "qty": 5}, {"name": "共鸣水晶", "qty": 5}],
    }

    # 场景 A：两件都已买满并移到底部，滚动 1 次后找到两张 0/5 卡片 → 写月度标记
    pos = {"page": 0}
    marks = []
    fails = []
    scroll_calls = []

    def _ocr_a(*a, **k):
        if pos["page"] == 0:
            return _serene_top_rows()
        return _serene_bottom_rows(("启示水晶", "共鸣水晶"), {"启示水晶": 0, "共鸣水晶": 0})

    def _scroll_a(direction):
        scroll_calls.append(direction)
        if pos["page"] < 1:
            pos["page"] += 1
            return True
        return False

    with _patch("_window_rect", lambda _h: RECT), \
            _patch("_ocr_full", _ocr_a), \
            _patch("_dismiss_continue_screens", lambda *a, **k: 0), \
            _patch("_mark_monthly_done", lambda _l, k=None: marks.append(k)), \
            _patch("_record_failure", lambda *a, **k: fails.append(a)):
        summary_a = ncommon._buy_plan_items(
            LOGGER, 123, plan, None, nrs.SHOP_GRID_REGION,
            ncommon.RESONANCE_META_KEY, "共鸣商店", scroll_fn=_scroll_a, max_scrolls=4,
        )
    check("全售罄在底部找到 → 判定均已换完", "均已换完" in summary_a, summary_a)
    check("全售罄在底部找到 → 写入共鸣商店月度标记",
          marks == [ncommon.RESONANCE_META_KEY], marks)
    check("只向下翻 1 次就处理完两件，且无失败记录",
          scroll_calls == [-1] and not fails, (scroll_calls, fails))

    # 场景 B：启示水晶 0/5 在底部、共鸣水晶 1/5 在顶部 → 先买顶部共鸣水晶，再下翻找底部启示水晶
    pos_b = {"page": 0, "gongming": 1}
    marks_b = []
    bought_order = []

    def _ocr_b(*a, **k):
        if pos_b["page"] == 0:
            return _serene_top_rows(with_items=("共鸣水晶",), limit_map={"共鸣水晶": pos_b["gongming"]})
        return _serene_bottom_rows(("启示水晶",), {"启示水晶": 0})

    def _scroll_b(direction):
        if pos_b["page"] < 1:
            pos_b["page"] += 1
            return True
        return False

    def _fake_buy_one_b(_logger, _hwnd, name, stop_check=None, grid_frac=None):
        bought_order.append((pos_b["page"], name))
        if name == "共鸣水晶" and pos_b["page"] == 0:
            if pos_b["gongming"] > 0:
                pos_b["gongming"] -= 1
                return {"state": "purchased", "detail": "1→0", "before": 1, "after": 0}
            return {"state": "sold_out", "detail": "0/5", "before": 0, "after": None}
        if name == "启示水晶" and pos_b["page"] == 1:
            return {"state": "sold_out", "detail": "0/5", "before": 0, "after": None}
        return {"state": "missing", "detail": "not here", "before": None, "after": None}

    with _patch("_window_rect", lambda _h: RECT), \
            _patch("_ocr_full", _ocr_b), \
            _patch("_buy_one", _fake_buy_one_b), \
            _patch("_mark_monthly_done", lambda _l, k=None: marks_b.append(k)):
        summary_b = ncommon._buy_plan_items(
            LOGGER, 123, plan, None, nrs.SHOP_GRID_REGION,
            ncommon.RESONANCE_META_KEY, "共鸣商店", scroll_fn=_scroll_b, max_scrolls=4,
        )
    check("半售罄：先在首屏买完共鸣水晶、再下翻确认启示水晶已买完",
          bought_order[0] == (0, "共鸣水晶") and (1, "启示水晶") in bought_order, bought_order)
    check("半售罄：写入共鸣商店月度标记",
          marks_b == [ncommon.RESONANCE_META_KEY] and "共鸣水晶×1" in summary_b
          and "启示水晶(已买完)" in summary_b,
          (marks_b, summary_b))

    # 场景 C：翻到底后仍未找到 → 报失败，绝不写月度标记
    marks_c = []
    fails_c = []
    scrolls_c = []
    with _patch("_window_rect", lambda _h: RECT), \
            _patch("_ocr_full", lambda *a, **k: _serene_top_rows()), \
            _patch("_dismiss_continue_screens", lambda *a, **k: 0), \
            _patch("_mark_monthly_done", lambda _l, k=None: marks_c.append(k)), \
            _patch("_record_failure", lambda *a, **k: fails_c.append(a)):
        summary_c = ncommon._buy_plan_items(
            LOGGER, 123, plan, None, nrs.SHOP_GRID_REGION,
            ncommon.RESONANCE_META_KEY, "共鸣商店",
            scroll_fn=lambda d: (scrolls_c.append(d) or len(scrolls_c) < 2),
            max_scrolls=4,
        )
    check("真找不到商品（翻到底也无）→ 判失败且不写月度标记",
          "未兑换到任何商品" in summary_c and not marks_c and len(fails_c) == 1,
          (summary_c, marks_c, fails_c))

    # 场景 D：买了部分 + 另一件真未找到（非售罄）→ 不写月度标记
    marks_d = []
    with _patch("_window_rect", lambda _h: RECT), \
            _patch("_ocr_full", lambda *a, **k: _serene_top_rows(with_items=("启示水晶",), limit_map={"启示水晶": 5})), \
            _patch("_buy_one", lambda _l, _h, name, **kw: (
                {"state": "purchased", "before": 5, "after": 4} if name == "启示水晶"
                else {"state": "missing", "before": None, "after": None}
            )), \
            _patch("_mark_monthly_done", lambda _l, k=None: marks_d.append(k)):
        summary_d = ncommon._buy_plan_items(
            LOGGER, 123, plan, None, nrs.SHOP_GRID_REGION,
            ncommon.RESONANCE_META_KEY, "共鸣商店",
            scroll_fn=lambda _d: False, max_scrolls=4,
        )
    check("买到一件但另一件未找到（非售罄）→ 不写月度标记",
          "未写月度标记" in summary_d and not marks_d, (summary_d, marks_d))


def test_grid_scroller_and_wiring():
    print("[4] 网格变化判据、滚轮→列缝拖动兜底与共鸣商店接线")
    region = ncommon._abs_region(RECT, nrs.SHOP_GRID_REGION)
    base_snap = nrs._grid_items_snapshot(_serene_top_rows(), region)
    jitter_snap = nrs._grid_items_snapshot(
        [_row(r["text"], r["center"][0], r["center"][1] + 2) for r in _serene_top_rows()],
        region,
    )
    check("2px 抖动不算翻页", not nrs._grid_changed(base_snap, jitter_snap, 1080))

    shifted_snap = nrs._grid_items_snapshot(
        [_row(r["text"], r["center"][0], r["center"][1] - 120) for r in _serene_top_rows()],
        region,
    )
    check("共有文本纵向位移 ≥4% 窗高算翻页生效",
          nrs._grid_changed(base_snap, shifted_snap, 1080))

    bottom_snap = nrs._grid_items_snapshot(
        _serene_bottom_rows(("启示水晶", "共鸣水晶"), {"启示水晶": 0, "共鸣水晶": 0}),
        region,
    )
    check("底部新商品出现算翻页生效", nrs._grid_changed(base_snap, bottom_snap, 1080))

    # 滚轮生效时不调用拖动
    wheel_calls = []
    drag_calls = []
    ocr_seq = [
        _serene_top_rows(),
        _serene_bottom_rows(("启示水晶", "共鸣水晶"), {"启示水晶": 0, "共鸣水晶": 0}),
    ]
    idx = {"i": 0}
    with _patch("_window_rect", lambda _h: RECT), \
            _patch("_ocr_full", lambda *a, **k: ocr_seq[min(idx.__setitem__("i", idx["i"] + 1) or idx["i"] - 1, len(ocr_seq) - 1)]), \
            mock.patch.object(nrs, "_scroll_grid_wheel", side_effect=lambda *a, **kw: wheel_calls.append(kw.get("direction")) or True), \
            mock.patch.object(nrs, "_drag_grid_vertical", side_effect=lambda *a, **kw: drag_calls.append(kw.get("direction")) or True):
        scroller = nrs._make_grid_scroller(LOGGER, 123)
        moved = scroller(-1)
    check("滚轮有效时只走滚轮、不拖动", moved is True and wheel_calls == [-1] and not drag_calls,
          (moved, wheel_calls, drag_calls))

    # 滚轮无效 → 切列缝拖动，且第二次直接用拖动跳过滚轮；再无变化 → False
    wheel2 = []
    drag2 = []
    top_rows = _serene_top_rows()
    mid_rows = [_row(r["text"], r["center"][0], r["center"][1] - 120) for r in top_rows]
    bot_rows = _serene_bottom_rows(("启示水晶", "共鸣水晶"), {"启示水晶": 0, "共鸣水晶": 0})
    seq2 = [
        top_rows,  # 1st call before
        top_rows,  # 1st call after_wheel (unchanged!)
        mid_rows,  # 1st call after_drag (moved!)
        bot_rows,  # 2nd call before (skip wheel!)
        bot_rows,  # 2nd call after_drag (unchanged -> bottom!)
    ]
    i2 = {"i": 0}

    def _ocr2(*a, **k):
        val = seq2[min(i2["i"], len(seq2) - 1)]
        i2["i"] += 1
        return val

    with _patch("_window_rect", lambda _h: RECT), \
            _patch("_ocr_full", _ocr2), \
            mock.patch.object(nrs, "_scroll_grid_wheel", side_effect=lambda *a, **kw: wheel2.append(1) or True), \
            mock.patch.object(nrs, "_drag_grid_vertical", side_effect=lambda *a, **kw: drag2.append(1) or True):
        scroller2 = nrs._make_grid_scroller(LOGGER, 123)
        step1 = scroller2(-1)
        step2 = scroller2(-1)
    check("滚轮无效切列缝拖动并记忆状态、到底返回 False",
          step1 is True and step2 is False and len(wheel2) == 1 and len(drag2) == 2,
          (step1, step2, wheel2, drag2))

    # _drag_grid_vertical 异常时也保证 mouseUp
    mouse_ops = []
    with _patch("_focus", lambda _h: None), \
            _patch("_sleep", lambda sec, stop_check=None: True), \
            mock.patch("pyautogui.moveTo", side_effect=[None, RuntimeError("drag_err")]), \
            mock.patch("pyautogui.mouseDown", side_effect=lambda: mouse_ops.append("down")), \
            mock.patch("pyautogui.mouseUp", side_effect=lambda: mouse_ops.append("up")):
        with suppress(RuntimeError):
            nrs._drag_grid_vertical(LOGGER, 123, RECT, direction=-1)
    check("_drag_grid_vertical 异常也保证 finally 松开左键", mouse_ops == ["down", "up"], mouse_ops)

    # _run_resonance_shop 正确把 scroll_fn 交给 _buy_plan_items
    captured = {}
    with _patch("_stop", lambda *a: False), \
            _patch("load_resonance_shop_plan", lambda _l: {"enabled": True, "items": [{"name": "启示水晶", "qty": 5}]}), \
            _patch("_monthly_done", lambda *a, **k: False), \
            mock.patch.object(nrs, "_open_shop", return_value=True), \
            mock.patch.object(nrs, "_find_resonance_entry", return_value={"center": (91, 819)}), \
            _patch("_window_rect", lambda _h: RECT), \
            _patch("_click", lambda _p: None), \
            _patch("_sleep", lambda *a, **k: True), \
            _patch("_wait_for", lambda *a, **k: [_row("静谧水滴兑换", 292, 351)]), \
            mock.patch.object(nrs, "_select_serene_tab", return_value=True), \
            _patch("_ocr_full", lambda *a, **k: _serene_top_rows()), \
            _patch("_buy_plan_items", lambda *a, **kw: captured.update(kw) or "ok"):
        res = nrs._run_resonance_shop(LOGGER, 123)
    check("_run_resonance_shop 向 _buy_plan_items 传入 scroll_fn 与 max_scrolls",
          res == "ok" and callable(captured.get("scroll_fn"))
          and captured.get("max_scrolls") == nrs.SHOP_GRID_SCROLL_MAX,
          (res, captured))


def main():
    test_dismiss_continue_fade_in_race()
    test_buy_one_late_reward_and_sold_out_markers()
    test_buy_plan_with_scroll()
    test_grid_scroller_and_wiring()

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
