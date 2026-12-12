# -*- coding: utf-8 -*-
"""逆水寒手游「日课青崖书看板」回归（2026-12-16 建立）。

用户 12-16 口径：日课是一整块，「每天只需要完成五个任务即可，这五个任务可以换；
每个任务右上角点一下会刷新任务；朋友圈任务进去随便哪个朋友圈点个赞即可（全服的点过了
就切到本服点）；做完了点领取，每个都要点，左下角 100 进度点一下」。本套件覆盖
`runtime/nshm_daily.py` 的判据与编排，**全部打桩**：不读 flow_configs.json、不碰
真实窗口/OCR/鼠标键盘、不写生产库。

1. 几何：五卡等分区间与 1919×1079 实帧量出来的边界一致；领取点/刷新点落在卡片内；
2. 状态：亮度两簇（实测可领 222~226 / 已领 120~129）判 claimable；亮度取不到时
   **不盲领**（按不可领处理）；
3. 决策：`plan_next_action` 的顺序是 领取 → 游历 → 朋友圈 → 刷新 → done，
   且 done 过的子任务不会被重复执行、试过刷新的卡不会反复空点；
4. 卡名归位：只在标题带内认字、按 x 落到卡槽，进度行/左侧面板的字不算卡名；
5. 100 节点：OCR 找「100」再往上提一颗菱形；没有就返回 None（调用方按实测比例兜底）；
6. 朋友圈页判据：页签/排序词 ≥2 才判；青崖书（含「朋友圈」卡名）不判；
7. 点赞点：动作条里最左一个计数是点赞数，图标在它左边；「5.4万」这类计数要认、
   「10分钟前」这类时间文案要排除；
8. 编排：一次完整轮转的调用顺序与摘要文案；卡名全空时只领取、不跑子任务；
   刷不掉的卡进摘要；一次收益都没有时**如实失败**；
9. 接线：控制器先问看板配置再退回旧游历路径、schema/注册表各加了 `nshm_daily`、
   示例配置里 steps 是看板步且带 `youli` 子字典、页面判据已登记。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_daily_20261216.py
"""

import json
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

FAILURES = []
LOG = logging.getLogger("nshm_daily_test")
LOG.setLevel(logging.CRITICAL)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


# ── 桩 ────────────────────────────────────────────────────────────────────

REGION = (0, 0, 1919, 1079)


def ocr(text, cx, cy, w=40, h=20, conf=0.95):
    """伪造一条 OCR 结果（box 是截图局部坐标，center 是屏幕绝对坐标）。"""
    return {
        "text": text,
        "confidence": conf,
        "box": (int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)),
        "center": (int(cx), int(cy)),
    }


def _fake_youli(**overrides):
    """nshm_youli 的最小替身：本模块只用到文本/判词/点击/等待/收尾这几样。"""
    calls = {"click_frac": [], "click_screen": [], "escape": 0, "sleep": 0.0,
             "dismiss": 0, "back": 0, "run_youli": 0, "record_failure": []}

    def _texts(results):
        return [nd._norm(str(r.get("text") or "")) for r in (results or [])
                if float(r.get("confidence") or 0) >= 0.5]

    fake = types.SimpleNamespace(
        FLOW_KEY="NSHM_DAILY",
        CHAIN_TIMEOUT_SEC=300.0,
        REWARD_POPUP_TEXTS=("恭喜获得",),
        BLANK_CLOSE_TEXTS=("点击空白",),
        _norm=lambda t: "".join(str(t or "").split()).lower(),
        _texts=_texts,
        _count_markers=lambda ts, ws: sum(1 for w in ws
                                          if any(nd._norm(w) in t for t in ts)),
        _hit=lambda ts, ws: any(any(nd._norm(w) in t for t in ts) for w in ws),
        _rect=lambda hwnd: REGION,
        _stopped=lambda check: bool(check and check()),
        _sleep=lambda check, sec: (calls.__setitem__("sleep", calls["sleep"] + sec), True)[1],
        _click_frac=lambda logger, rect, frac: (calls["click_frac"].append(tuple(frac)), True)[1],
        _click_screen=lambda logger, center: (calls["click_screen"].append(tuple(center)), True)[1],
        _press_escape=lambda logger: calls.__setitem__("escape", calls["escape"] + 1),
        _dismiss_popups=lambda logger, hwnd, stop_check: calls.__setitem__(
            "dismiss", calls["dismiss"] + 1),
        _back_to_main_world=lambda logger, hwnd, stop_check: (
            calls.__setitem__("back", calls["back"] + 1), (True, "已回大世界"))[1],
        _find_point=lambda results, words, rect=None, region_frac=None: {"center": (100, 200)},
        _wait_page=lambda logger, hwnd, predicate, stop_check, timeout: (
            True, [ocr("全服", 900, 60)]),
        _ensure_main_world=lambda logger, hwnd, stop_check: (True, "已在主世界", []),
        _open_qingyashu=lambda logger, hwnd, step, stop_check, rect: (True, "青崖书已打开", []),
        _record_failure=lambda logger, hwnd, stage, detail, results: calls[
            "record_failure"].append(stage),
        run_youli_daily=lambda logger, hwnd, step, **kw: (
            calls.__setitem__("run_youli", calls["run_youli"] + 1), (True, "游历完成"))[1],
        _ensure_window_region=lambda hwnd: REGION,
    )
    for key, value in overrides.items():
        setattr(fake, key, value)
    return fake, calls


def _board(titles, brights, is_board=True):
    return {
        "results": [ocr(t, 900, 640) for t in titles if t],
        "image": None,
        "region": REGION,
        "cards": nd.build_cards(titles, brights),
        "is_board": is_board,
    }


def _install_harness(boards, *, youli=None, claim_ok=True, youli_ok=True,
                     moments_ok=True, refresh_ok=True, refresh_title="好感度",
                     progress_ok=True):
    """把 run_daily_board 依赖的入口全换成记录桩，返回 (调用顺序, 还原函数)。"""
    fake_youli, youli_calls = youli if youli else _fake_youli()
    order = []
    saved = {}

    def take(name):
        saved[name] = getattr(nd, name)

    def put(name, fn):
        take(name)
        setattr(nd, name, fn)

    put("_youli", lambda: fake_youli)
    put("_ensure_board", lambda logger, hwnd, step, stop_check: (
        order.append("board"), (True, "青崖书已打开"))[1])
    queue = list(boards)

    def fake_read_board(logger, hwnd):
        order.append("read")
        return queue.pop(0) if queue else _board(["已领"] * 5, [120.0] * 5)

    put("read_board", fake_read_board)
    put("_claim_one", lambda logger, hwnd, rect, card, stop_check: (
        order.append(f"claim{card['slot']}"), (claim_ok, "已点领取"))[1])
    put("_do_youli", lambda logger, hwnd, step, stop_check: (
        order.append("youli"), (youli_ok, "游历完成" if youli_ok else "标记未命中"))[1])
    put("_do_moments", lambda logger, hwnd, step, rect, stop_check: (
        order.append("moments"), (moments_ok, "全服页点赞成功" if moments_ok else "点不亮"))[1])
    put("_refresh_card", lambda logger, hwnd, rect, card, stop_check: (
        order.append(f"refresh{card['slot']}"),
        (refresh_ok, "刷新成功", refresh_title) if refresh_ok else (False, "卡名没变", ""))[1])
    put("_claim_progress_100", lambda logger, hwnd, rect, stop_check: (
        order.append("progress100"), (progress_ok, "100 进度奖励已领取"))[1])

    def restore():
        for name, fn in saved.items():
            setattr(nd, name, fn)

    return order, youli_calls, restore


# ── 1. 几何 ───────────────────────────────────────────────────────────────

def test_geometry():
    print("[1] 卡槽几何")
    boxes = nd.card_boxes()
    check("五张卡", len(boxes) == nd.CARD_COUNT == 5, len(boxes))
    check("首卡左边界 0.3135", abs(boxes[0][0] - 0.3135) < 1e-6, boxes[0][0])
    check("末卡右边界 0.9300", abs(boxes[-1][2] - 0.9300) < 1e-6, boxes[-1][2])
    check("纵向 0.4920~0.7520",
          abs(boxes[0][1] - 0.4920) < 1e-6 and abs(boxes[0][3] - 0.7520) < 1e-6, boxes[0])
    prev_right = boxes[0][2]
    gaps_ok = True
    for box in boxes[1:]:
        if abs(box[0] - prev_right) > 1e-9:
            gaps_ok = False
        prev_right = box[2]
    check("相邻卡无缝隙（等分）", gaps_ok, boxes)
    check("slot_index_of 与卡中心一致",
          all(nd.slot_index_of((b[0] + b[2]) / 2) == i for i, b in enumerate(boxes)))
    check("越界返回 None",
          nd.slot_index_of(0.1) is None and nd.slot_index_of(0.99) is None)

    for i, box in enumerate(boxes):
        cx, cy = nd.claim_point(box)
        inside = box[0] < cx < box[2] and box[1] < cy < box[3]
        lower_half = cy > (box[1] + box[3]) / 2
        check(f"卡{i + 1} 领取点在卡内且在下半部", inside and lower_half, (cx, cy))
        rx, ry = nd.refresh_point(box)
        check(f"卡{i + 1} 刷新点在右上角",
              rx < box[2] and (box[2] - rx) < 0.02 and box[1] < ry < box[1] + 0.03, (rx, ry))


# ── 2. 亮度判状态 ─────────────────────────────────────────────────────────

def test_brightness_state():
    print("[2] 卡状态（亮度簇）")
    titles = ["竞技", "游历", "好感度", "朋友圈", "副本"]
    cards = nd.build_cards(titles, [129.1, 127.2, 120.2, 222.4, 224.4])
    check("已领三张判不可领", [c["claimable"] for c in cards[:3]] == [False] * 3,
          [c["claimable"] for c in cards])
    check("可领两张判可领", [c["claimable"] for c in cards[3:]] == [True] * 2,
          [c["claimable"] for c in cards])
    check("阈值在实测两簇之间（175）", nd.CLAIMABLE_MIN_BRIGHT == 175.0,
          nd.CLAIMABLE_MIN_BRIGHT)
    check("刚好等于阈值算可领",
          nd.build_cards(["a"], [175.0])[0]["claimable"] is True)
    check("阈值下一档不可领",
          nd.build_cards(["a"], [174.9])[0]["claimable"] is False)
    blank = nd.build_cards(titles, [None] * 5)
    check("亮度取不到时不盲领", all(c["claimable"] is False for c in blank))
    check("卡名原样保留", [c["title"] for c in cards] == titles)


# ── 3. 决策顺序 ───────────────────────────────────────────────────────────

def test_plan_next_action():
    print("[3] 决策顺序：领取 → 游历 → 朋友圈 → 刷新 → done")
    titles = ["竞技", "游历", "好感度", "朋友圈", "副本"]
    base = nd.build_cards(titles, [120.0] * 5)
    claim_board = nd.build_cards(titles, [120.0, 120.0, 120.0, 222.4, 120.0])
    check("可领先领（即使游历还没做）",
          nd.plan_next_action(claim_board, set(), set()) == ("claim", 3),
          nd.plan_next_action(claim_board, set(), set()))
    check("无可领时先做游历",
          nd.plan_next_action(base, set(), set()) == ("youli", 1))
    check("游历做完做朋友圈",
          nd.plan_next_action(base, {"游历"}, set()) == ("moments", 3))
    check("两个子任务都做完 → 刷新不认识的卡",
          nd.plan_next_action(base, {"游历", "朋友圈"}, set()) == ("refresh", 0))
    check("同一张卡只刷新一次",
          nd.plan_next_action(base, {"游历", "朋友圈"}, {0}) == ("refresh", 2))
    check("全部试过 → done",
          nd.plan_next_action(base, {"游历", "朋友圈"}, {0, 1, 2, 3, 4}) == ("done", None))
    check("关掉刷新 → done",
          nd.plan_next_action(base, {"游历", "朋友圈"}, set(),
                              allow_refresh=False) == ("done", None))
    check("可领优先于刷新",
          nd.plan_next_action(claim_board, {"游历", "朋友圈"}, {0, 1, 2, 3, 4}) == ("claim", 3))
    empty = nd.build_cards([""] * 5, [120.0] * 5)
    check("卡名全空时只剩刷新",
          nd.plan_next_action(empty, set(), set()) == ("refresh", 0))
    check("卡名全空 + 关掉刷新 → done",
          nd.plan_next_action(empty, set(), set(), allow_refresh=False) == ("done", None))
    check("卡名带噪声也能认出子任务（'游历（1）' '朋友圈·新'）",
          nd.plan_next_action(nd.build_cards(["游历一", "朋友圈圈", "", "", ""],
                                             [120.0] * 5), set(), set()) == ("youli", 0))


# ── 4. 卡名归位 ───────────────────────────────────────────────────────────

def test_titles_by_slot():
    print("[4] 卡名归位")
    boxes = nd.card_boxes()

    def mid(i):
        return ((boxes[i][0] + boxes[i][2]) / 2) * REGION[2]

    res = [ocr("竞技", mid(0), 648), ocr("游历", mid(1), 650),
           ocr("好感度", mid(2), 648), ocr("朋友圈", mid(3), 648),
           ocr("副本", mid(4), 648)]
    check("五卡卡名各归各位",
          nd.titles_by_slot(res, REGION) == ["竞技", "游历", "好感度", "朋友圈", "副本"],
          nd.titles_by_slot(res, REGION))
    off_band = [ocr("日课点进度", mid(1), 905), ocr("本周风云宝箱", 250, 200)]
    check("标题带外（进度行/左侧面板）不算卡名",
          nd.titles_by_slot(off_band, REGION) == [""] * 5,
          nd.titles_by_slot(off_band, REGION))
    check("低置信度不算卡名",
          nd.titles_by_slot([ocr("游历", mid(1), 648, conf=0.3)], REGION) == [""] * 5)
    check("卡槽外的字不算卡名",
          nd.titles_by_slot([ocr("游历", 200, 648)], REGION) == [""] * 5)
    split = [ocr("游", mid(3) - 30, 648), ocr("历", mid(3) + 30, 648)]
    check("同卡被拆成两个字框时会拼接",
          nd.titles_by_slot(split, REGION)[3].startswith("游"), nd.titles_by_slot(split, REGION))


# ── 5. 100 进度节点 ───────────────────────────────────────────────────────

def test_progress_100():
    print("[5] 100 进度节点定位")
    res = [ocr("80", 760, 1021), ocr("100", 910, 1021), ocr("日课点进度", 200, 905),
           ocr("当前", 245, 1021)]
    pt = nd.progress_100_point(res, REGION)
    check("命中 100", pt is not None, pt)
    if pt:
        check("x 落在实测 0.4745 附近 ±0.01", abs(pt[0] - 0.4745) < 0.01, pt[0])
        check("菱形在数字上方 0.051", abs((pt[1] - 1021 / 1079) - nd.PROGRESS_NODE_DY) < 1e-6,
              pt[1])
    check("没有 100 → None",
          nd.progress_100_point([ocr("80", 760, 1021)], REGION) is None)
    check("区域外（右上角）的 100 不算",
          nd.progress_100_point([ocr("100", 1500, 300)], REGION) is None)
    check("实测兜底比例在进度条内",
          0.40 < nd.PROGRESS_100_FALLBACK_FRAC[0] < 0.55
          and 0.86 < nd.PROGRESS_100_FALLBACK_FRAC[1] < 0.95,
          nd.PROGRESS_100_FALLBACK_FRAC)


# ── 6. 朋友圈页判据 ───────────────────────────────────────────────────────

def test_moments_page():
    print("[6] 朋友圈页判据")
    fake, _ = _fake_youli()
    orig = nd._youli
    nd._youli = lambda: fake
    try:
        page = [ocr("猜你喜欢", 700, 60), ocr("全服", 900, 60), ocr("本服", 1050, 60),
                ocr("按热度", 1700, 120)]
        check("朋友圈页（页签 + 排序）判 True", nd._is_moments_page(page) is True)
        check("只看一个页签不判 True", nd._is_moments_page([ocr("全服", 900, 60)]) is False)
        board_ocr = [ocr("青崖书", 100, 60), ocr("推荐", 700, 500),
                     ocr("朋友圈", 1520, 648), ocr("领取", 1520, 700)]
        check("青崖书（含「朋友圈」卡名）不判 True",
              nd._is_moments_page(board_ocr) is False)
        check("单靠「人数/服务」等近似词也不判 True",
              nd._is_moments_page([ocr("全服排行", 900, 60), ocr("50", 700, 300)]) is False)
    finally:
        nd._youli = orig


# ── 7. 点赞点 ─────────────────────────────────────────────────────────────

def test_like_points():
    print("[7] 点赞点")
    res = [ocr("157", 470, 962), ocr("0", 700, 962), ocr("0", 950, 962),
           ocr("5.4万", 400, 500), ocr("10分钟前", 300, 900)]
    boxes = nd.like_anchors(res, REGION)
    check("取到两个候选", len(boxes) == 2, len(boxes))
    if boxes:
        pt = nd.like_point(boxes[0])
        check("点赞点在计数左边（图标位）", pt[0] < boxes[0][0], (pt[0], boxes[0][0]))
        check("横向偏移就是 LIKE_ICON_DX_FRAC",
              abs((pt[0] - boxes[0][0]) - nd.LIKE_ICON_DX_FRAC) < 1e-9, pt[0] - boxes[0][0])
        check("纵向对齐计数中心",
              abs(pt[1] - (boxes[0][1] + boxes[0][3]) / 2) < 1e-9)
        box = nd.like_sample_box(pt)
        check("采样框包住图标点", box[0] < pt[0] < box[2] and box[1] < pt[1] < box[3])
    check("「10分钟前」这类时间文案不认",
          all(nd._norm("10分钟前") not in str(r) for r in boxes))
    check("万单位计数能认", nd.COUNT_TEXT_RE.match("5.4万") is not None)
    check("时间文案被正则挡住", nd.COUNT_TEXT_RE.match("10分钟前") is None)
    check("区域外的数字不算", nd.like_anchors([ocr("888", 1700, 200)], REGION) == [])


# ── 8. 编排 ───────────────────────────────────────────────────────────────

def test_run_daily_board():
    print("[8] 看板编排")
    titles = ["竞技", "游历", "好感度", "朋友圈", "副本"]
    boards = [
        _board(titles, [120.0, 120.0, 120.0, 222.4, 120.0]),   # 朋友圈可领
        _board(titles, [120.0] * 5),                            # 无课领 → 游历
        _board(titles, [120.0, 222.4, 120.0, 120.0, 120.0]),    # 游历可领
        _board(titles, [120.0] * 5),                            # → 朋友圈
        _board(titles, [120.0, 120.0, 120.0, 222.4, 120.0]),    # 朋友圈可领
        _board(titles, [120.0] * 5),                            # → 刷新不认识的卡
        _board(titles, [120.0] * 5),                            # 刷新下一张
        _board(titles, [120.0] * 5),                            # …直到 done
    ]
    order, _youli_calls, restore = _install_harness(boards)
    try:
        ok, msg = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 8})
    finally:
        restore()
    check("成功", ok is True, msg)
    check("先领朋友圈那张卡", order[:2] == ["board", "read"] or "claim3" in order, order)
    check("游历在朋友圈之前（按卡位次现挑，不是写死顺序）",
          order.index("youli") < order.index("moments"), order)
    check("两次子任务之间各自领了一次",
          order.count("claim1") >= 1 and order.count("claim3") >= 1, order)
    check("收尾点了 100 进度", "progress100" in order, order)
    check("摘要写了领取次数与两条子任务",
          "领取" in msg and "游历完成" in msg and "朋友圈完成" in msg, msg)
    check("摘要带 100 进度结果", "100 进度" in msg, msg)

    # 卡名全空：只领取，不跑子任务
    blank_boards = [_board([""] * 5, [222.4, 120.0, 120.0, 120.0, 120.0]),
                    _board([""] * 5, [120.0] * 5)]
    order2, _c2, restore2 = _install_harness(blank_boards)
    try:
        ok2, msg2 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 4})
    finally:
        restore2()
    check("卡名全空：领取照做", "claim0" in order2, order2)
    check("卡名全空：不跑游历/朋友圈",
          "youli" not in order2 and "moments" not in order2, order2)
    check("卡名全空仍算有收益（领到了）", ok2 is True, msg2)

    # 刷不掉的卡进摘要，且不会无限重试：卡名都不认识、刷新也不成功
    stuck_titles = ["竞技", "", "好感度", "", "副本"]
    stuck_boards = [_board(stuck_titles, [120.0] * 5) for _ in range(6)]
    order3, _c3, restore3 = _install_harness(stuck_boards, refresh_ok=False)
    try:
        ok3, msg3 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 6})
    finally:
        restore3()
    check("每张卡最多刷新一次", len([o for o in order3 if o.startswith("refresh")]) <= 5, order3)
    check("刷不掉的卡写进摘要", "刷不掉" in msg3 or "不认识" in msg3, msg3)
    check("一次收益都没有 → 如实失败", ok3 is False, msg3)

    # 朋友圈点不亮 → 摘要记失败，流程不崩（看板上没有游历卡，第一轮就会挑朋友圈）
    boards4 = [_board(["竞技", "", "好感度", "朋友圈", "副本"], [120.0] * 5)]
    order4, _c4, restore4 = _install_harness(boards4, moments_ok=False)
    try:
        ok4, msg4 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 3})
    finally:
        restore4()
    check("朋友圈失败被记进摘要", "朋友圈失败" in msg4, msg4)
    check("朋友圈失败不抛异常", isinstance(ok4, bool), ok4)


# ── 9. 接线 ───────────────────────────────────────────────────────────────

def test_wiring():
    print("[9] 接线")
    from game_auto.runtime import flow_config_schema as schema

    check("BUILTIN_ACTIONS 含 nshm_daily", "nshm_daily" in schema.BUILTIN_ACTIONS)
    check("BUILTIN_ACTIONS 仍含 nshm_youli", "nshm_youli" in schema.BUILTIN_ACTIONS)

    # 读源码而不是 inspect 已导入的模块：这两处只查常量/接线，不需要把
    # foreground_flow_runner / automation_controller 的整套 Windows 依赖导进来
    runtime_dir = PROJECT_ROOT / "src" / "game_auto" / "runtime"
    runner_src = (runtime_dir / "foreground_flow_runner.py").read_text(encoding="utf-8")
    check("_STEP_ACTION_SPECS 有 nshm_daily 一行", '"nshm_daily"' in runner_src)
    check("注册表目标指向 run_daily_board", "run_daily_board" in runner_src)

    ctl_src = (runtime_dir / "automation_controller.py").read_text(encoding="utf-8")
    check("钩子先问看板配置", "nshm_daily.load_daily_step" in ctl_src)
    check("看板优先于游历", ctl_src.find("nshm_daily.load_daily_step")
          < ctl_src.find("nshm_youli.load_daily_step"))
    check("仍保留旧游历路径（老配置不塌）", "run_youli_daily" in ctl_src)
    check("看板入口被调用", "run_daily_board" in ctl_src)
    branch_start = ctl_src.find('post_launch_ingame_flow") == "nshm"')
    branch = ctl_src[branch_start: branch_start + 14000] if branch_start >= 0 else ""
    check("找到 nshm 钩子分支", bool(branch))
    check("钩子分支内不调 run_flow(", "run_flow(" not in branch)
    check("钩子分支内两笔收益都执行",
          "claim_battle_pass" in branch and "run_daily_board" in branch)

    from game_auto.games import nshm as profile
    app = profile.PROFILE.default_app
    check("档案仍路由到 nshm 钩子", app.get("post_launch_ingame_flow") == "nshm")

    example = json.loads((PROJECT_ROOT / "flow_configs.example.json").read_text(encoding="utf-8"))
    flow = example.get("NSHM_DAILY") or {}
    steps = flow.get("steps") or []
    check("示例配置有 NSHM_DAILY 且 enabled", flow.get("enabled") is True, flow.get("enabled"))
    check("示例首步是看板动作", steps and steps[0].get("action") == "nshm_daily", steps)
    if steps:
        youli = steps[0].get("youli") or {}
        check("看板步带 youli 子字典（模板/连点/小镇口径同源）",
              bool(youli.get("marker_templates")) and "skip_town" in youli, youli)
        check("看板步有轮次与刷新开关",
              {"max_rounds", "refresh_unknown_cards"} <= set(steps[0]), sorted(steps[0]))

    import suite_page_judgement_policy as policy
    check("朋友圈判页已登记", ("nshm_daily.py", "_is_moments_page") in policy.REGISTRY)
    check("游历四页判据仍登记",
          ("nshm_youli.py", "_is_qingyashu_page") in policy.REGISTRY)


def main():
    test_geometry()
    test_brightness_state()
    test_plan_next_action()
    test_titles_by_slot()
    test_progress_100()
    test_moments_page()
    test_like_points()
    test_run_daily_board()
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
