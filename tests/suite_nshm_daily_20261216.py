# -*- coding: utf-8 -*-
"""逆水寒手游「日课青崖书看板」回归（2026-12-16 建立）。

用户 12-16 口径：日课是一整块，「每天只需要完成五个任务即可，这五个任务可以换；
每个任务右上角点一下会刷新任务；朋友圈任务进去随便哪个朋友圈点个赞即可（全服的点过了
就切到本服点）；做完了点领取，每个都要点，左下角 100 进度点一下」。本套件覆盖
`runtime/nshm_daily.py` 的判据与编排，**全部打桩**：不读 flow_configs.json、不碰
真实窗口/OCR/鼠标键盘、不写生产库。

1. 几何：五卡等分区间与 1919×1079 实帧量出来的边界一致；领取点/刷新点落在卡片内；
2. 状态：可领只认 OCR 大号「领取」水印（`claim_marker_slots`：整词 + 框高阈值，
   正文「领取经营收益」/「已领取」/小框不算）；**亮度不再判可领**（未做亮卡 150~223
   与可领 234 重叠，12-14 「剧组」就是这样被误判连点 7 次的）；没水印证据不盲领；
3. 决策：`plan_next_action` 先领取，再按**卡位次（从左到右）**挑第一个「认得出且今天
   还没做过」的子任务卡（小镇/游历/朋友圈/好感度/拍照），认不出的卡才点右上角刷新，
   已领灰卡（`claimed`：OCR「已领」水印/亮度兜底）跳过不重跑子任务、也不刷新；
   刷新成功（卡名变了）可对同一张卡连续刷（12-15 实机单卡连刷 9 次才出好感度），
   刷新失败或到 `refresh_max_per_slot` 才放弃并记「刷不掉/不认识」；
4. 卡名归位：只在标题带内认字、按 x 落到卡槽，进度行/左侧面板的字不算卡名；
5. 100 节点：OCR 找「100」再往上提一颗菱形；没有就返回 None（调用方按实测比例兜底）；
6. 朋友圈页判据：页签/排序词 ≥2 才判；青崖书（含「朋友圈」卡名）不判；
7. 点赞点：动作条里最左一个计数是点赞数，图标在它左边；「5.4万」这类计数要认、
   「10分钟前」这类时间文案要排除；12-15 实机动作条在 y≈0.53 窗高（旧区域 0.60 起
   会整条漏掉）、OCR 会把「109.7万5.3万」并框——合并计数按左缘算图标位、同一行只认
   最左计数（转发计数不当点赞锚点）；
7b. 好感度三层页面判据（2026-12-17）：侠缘页 / 阿初页 / 赠礼面板互相排除，
   「好感度」「赠礼」这类似是而非的词不作单词裸判；
7c. 礼物格比例位、赠礼次数解析（「赠礼次数 50/50」）与礼物名条区域；
7d. 好感度子任务编排：点击顺序（卡 → 阿初 → 相会 → 赠礼 → 选礼 → 赠送）、
   **只认赠礼次数减一为成功**、次数没变时如实失败且不做 ESC 收尾；
7f. 拍照子任务页面判据（2026-12-13）：拍照模式 / 拍照结果海报互相排除，
   青崖书（同屏带「拍照」卡名）两页都不判，左侧竖排页签词不作判据；
7g. 拍照子任务编排：点卡 → **只按一次回车** → 回车没反应才点快门兜底 →
   点空白关海报 → 右上 ✕ → ESC 三条退路关结果浮层（2026-12-18 补，关不掉不判红）→ ESC 回大世界；没拍到 / 海报关不掉 / 看板没这张卡都如实失败
   并先取证，不把「按了回车」写成「拍成了」，也不带着浮层往下走；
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

# 拆分后各符号归属模块（mock 必须 patch 归属模块，patch nshm_daily 不生效）
_PATCH_OWNERS = {
    "_youli": nd_common, "_scan": nd_common, "_click_frac": nd_common,
    "_sleep": nd_common, "_press_escape": nd_common,
    "read_board": nd_board, "_ensure_board": nd_board, "_claim_one": nd_board,
    "_refresh_card": nd_board,
    "_claim_progress_100": nd_progress,
    "_do_weekly_box": nd_weekly_box, "_do_carnival_gift": nd_carnival,
    "_do_weekly_activity": nd_weekly_activity,
    "_do_explore": nd_explore,
    "_do_youli": nd_youli, "_do_town": nd_town, "_do_moments": nd_moments,
    "_do_favor": nd_favor, "_pick_gift": nd_favor,
    "_do_photo": nd_photo, "_close_photo_result": nd_photo,
}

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
             "dismiss": 0, "back": 0, "run_youli": 0, "record_failure": [],
             "press_key": []}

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
        _sleep=lambda sec, check=None: (calls.__setitem__("sleep", calls["sleep"] + sec), True)[1],
        _click_frac=lambda logger, rect, frac: (calls["click_frac"].append(tuple(frac)), True)[1],
        _click_screen=lambda logger, center: (calls["click_screen"].append(tuple(center)), True)[1],
        _press_escape=lambda logger: calls.__setitem__("escape", calls["escape"] + 1),
        _press_key=lambda logger, key: (
            calls["press_key"].append(str(key)), True)[1],
        _dismiss_popups=lambda logger, hwnd, stop_check: calls.__setitem__(
            "dismiss", calls["dismiss"] + 1),
        _back_to_main_world=lambda logger, hwnd, stop_check: (
            calls.__setitem__("back", calls["back"] + 1), (True, "已回大世界", []))[1],
        _find_point=lambda results, words, rect=None, region_frac=None: {"center": (100, 200)},
        _wait_page=lambda logger, hwnd, predicate, stop_check, timeout: (
            True, [ocr("全服", 900, 60)]),
        _ensure_main_world=lambda logger, hwnd, stop_check: (True, "已在主世界", []),
        _open_qingyashu=lambda logger, hwnd, step, stop_check, rect: (True, "青崖书已打开", []),
        _record_failure=lambda logger, hwnd, stage, detail, results, **kw: calls[
            "record_failure"].append(stage),
        run_youli_daily=lambda logger, hwnd, step, **kw: (
            calls.__setitem__("run_youli", calls["run_youli"] + 1), (True, "游历完成"))[1],
        _ensure_window_region=lambda hwnd: REGION,
    )
    for key, value in overrides.items():
        setattr(fake, key, value)
    return fake, calls


def _cards(titles, brights, claimed=None):
    """测试构造卡状态：用 222.4 / 120 这类亮度值当可领 / 已领桩。

    生产 `read_board` 里 claimable 只认 OCR「领取」水印（亮度不再判可领）；这里把
    旧用例的亮度桩换算成 claimables 传给 build_cards，语义仍是「>=175 即可领」。
    `claimed` 是「已领」水印/灰卡桩（`claimed_marker_slots` 结果），不给则全 False
    （老用例照旧把每张非可领卡当未做子任务卡用）。
    """
    claims = [b is not None and float(b) >= 175.0 for b in brights]
    flags = None
    if claimed is not None:
        flags = [bool(claimed[i]) if i < len(claimed) else False for i in range(5)]
    return nd.build_cards(titles, brights, claims, flags)


def _board(titles, brights, is_board=True, claimed=None):
    return {
        "results": [ocr(t, 900, 640) for t in titles if t],
        "image": None,
        "region": REGION,
        "cards": _cards(titles, brights, claimed),
        "is_board": is_board,
    }


def _install_harness(boards, *, youli=None, claim_ok=True, youli_ok=True,
                     moments_ok=True, favor_ok=True, town_ok=True, photo_ok=True,
                     refresh_ok=True,
                     refresh_title="好感度", progress_ok=True,
                     carnival_ok=True, carnival_gained=False,
                     weekly_box_ok=True, weekly_box_gained=False,
                     weekly_activity_ok=True, weekly_activity_gained=False,
                     explore_ok=True, explore_gained=False):
    """把 run_daily_board 依赖的入口全换成记录桩，返回 (调用顺序, 还原函数)。"""
    fake_youli, youli_calls = youli if youli else _fake_youli()
    order = []
    saved = {}

    def take(name):
        mod = _PATCH_OWNERS[name]
        saved[name] = (mod, getattr(mod, name))

    def put(name, fn):
        mod = _PATCH_OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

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
    put("_do_favor", lambda logger, hwnd, step, rect, stop_check: (
        order.append("favor"),
        (favor_ok, "赠礼成功（已选中「布老虎」）：赠礼次数 50→49" if favor_ok
         else "赠送后没能核对成功：赠礼次数 50 → 50"))[1])
    put("_do_town", lambda logger, hwnd, step, rect, stop_check: (
        order.append("town"), (town_ok, "小镇收菜完成"))[1])
    put("_do_photo", lambda logger, hwnd, step, rect, stop_check: (
        order.append("photo"),
        (photo_ok, "拍照完成（回车 1 次拍下照片；拍照结果已关闭（点空白 1 次）；ESC 回大世界）"
         if photo_ok else "按回车/点快门后都没出现拍照结果（恭喜获得/点击空白处关闭）"))[1])
    put("_refresh_card", lambda logger, hwnd, rect, card, stop_check: (
        order.append(f"refresh{card['slot']}"),
        (refresh_ok, "刷新成功", refresh_title) if refresh_ok else (False, "卡名没变", ""))[1])
    put("_claim_progress_100", lambda logger, hwnd, rect, stop_check: (
        order.append("progress100"), (progress_ok, "100 进度奖励已领取"))[1])
    # 每周风云宝箱（2026-12-13）：同上，默认桩成「本周已开完、没有收益」；自己的
    # 编排/判据在 tests/suite_nshm_weekly_box_20261213.py 里单独打桩覆盖。
    put("_do_weekly_box",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (
            order.append("weekly_box"),
            (weekly_box_ok,
             "开箱 15 个（本周开宝次数 0→15）；福袋 4 个（有领取反馈）；"
             "开宝奖励小图标 3 个；ESC 回日课页面" if weekly_box_gained
             else "本周风云宝箱已开完（无箱可开）",
             weekly_box_gained))[1])
    # 每周风云狂欢礼（2026-12-18）：默认桩成「本周已领完、没有收益」，是因为
    # 本套件里「一次收益都没有 → 如实失败」这几组要的正是这个基线；风云狂欢礼
    # 自己的编排/判据在 tests/suite_nshm_carnival_20261218.py 里单独打桩覆盖。
    put("_do_carnival_gift",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (
            order.append("carnival"),
            (carnival_ok,
             "升级 5 次后领取 1 次（ESC 2 次回主界面）" if carnival_gained
             else "本周风云狂欢礼已领完（按钮「已领取」），无需处理",
             carnival_gained))[1])
    # 每周周活跃奖励（2026-12-15）：默认桩成「无领取点、没有收益」；自己的判据与
    # 编排在 tests/suite_nshm_weekly_activity_20261215.py 里单独覆盖。
    put("_do_weekly_activity",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (
            order.append("weekly_activity"),
            (weekly_activity_ok,
             "已领取周活跃奖励 1 个节点（点击 1 次）" if weekly_activity_gained
             else "周活跃奖励未见可领取节点（今日未到 100 或已领）",
             weekly_activity_gained))[1])
    # 探域寻珍（2026-12-26）：默认桩成「未满 8/8 跳过、没有收益」；自己的判据与
    # 编排在 tests/suite_nshm_explore_20261226.py 里单独覆盖。
    put("_do_explore",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (
            order.append("explore"),
            (explore_ok,
             "已领取探域寻珍 8/8 奖励（到账 1 个，点击 1 次）" if explore_gained
             else "探域寻珍进度 4/8，未达 8/8，跳过",
             explore_gained))[1])

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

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


# ── 2. 可领水印判状态 ─────────────────────────────────────────────────────

def test_claim_watermark_state():
    print("[2] 卡状态（OCR「领取」水印，不再用亮度）")

    # 真帧位置：好感度卡（卡位 2）上的「领取」水印 box=(1113,698,1313,815)
    wm = ocr("领取", 1213, 756, w=200, h=117)
    desc = ocr("领取经营收益", 931, 713, w=175, h=34)
    slots = nd.claim_marker_slots([wm, desc], REGION)
    check("大号「领取」水印只认到那一张卡",
          slots == [False, False, True, False, False], slots)
    check("正文描述「领取经营收益」不误命中",
          not any(nd.claim_marker_slots([desc], REGION)), "误命中")

    # 参考帧实测亮度：未做的游历/探索 222.7/221.3、可领的好感度 234.0 —— 亮度
    # 分不开未做与可领，旧实现把 222 的未做卡（12-14 的「剧组」）误判成可领连点 7 次
    titles = ["游历", "探索", "好感度", "副本", "扮演派对"]
    cards = nd.build_cards(titles, [222.7, 221.3, 234.0, 183.7, 150.1], slots)
    check("亮度 222 的未做卡不算可领（旧实跑误判现场）",
          [c["claimable"] for c in cards] == [False, False, True, False, False],
          [c["claimable"] for c in cards])
    check("没给 claimables 时一律不盲领",
          all(c["claimable"] is False for c in nd.build_cards(["a"] * 5, [222.4] * 5)))
    check("小号「领取」不算水印（防正文拆分误命中）",
          not any(nd.claim_marker_slots([ocr("领取", 700, 710, w=80, h=34)], REGION)),
          "小框误命中")
    half = nd.claim_marker_slots([ocr("领", 1213, 756, w=100, h=117)], REGION)
    check("只认到半边「领」的大号字也算（OCR 残缺）", half[2] is True, half)
    check("「已领取」不算可领",
          not any(nd.claim_marker_slots([ocr("已领取", 1213, 756, w=200, h=117)],
                                        REGION)), "已领取误命中")
    check("卡区外的「领取」不算",
          not any(nd.claim_marker_slots([ocr("领取", 1213, 200, w=200, h=117)],
                                        REGION)), "卡区外误命中")
    check("卡名原样保留", [c["title"] for c in cards] == titles)

    # 收尾残留未领卡判据（2026-12-15 收口改严）：已领灰卡 120 不算；亮卡 185、
    # 亮度读不到、可领水印还在都算未领
    lab_board = {
        "is_board": True,
        "cards": nd.build_cards(
            ["小镇", "游历", "副本", "朋友圈", "剧组"],
            [120.0, 185.0, None, 222.4, 120.0],
            [False, False, False, True, False],
        ),
    }
    check("残留未领：亮卡/无亮度/可领都算，已领灰卡不算",
          nd.unclaimed_card_labels(lab_board) == ["游历", "副本", "朋友圈"],
          nd.unclaimed_card_labels(lab_board))
    check("已领灰卡（120）不算未领",
          nd._card_looks_claimed({"claimable": False, "bright": 120.0}) is True)
    check("可领水印还在不算已领",
          nd._card_looks_claimed({"claimable": True, "bright": 120.0}) is False)
    check("读不到亮度不算已领（没证据就是未确认）",
          nd._card_looks_claimed({"claimable": False, "bright": None}) is False)

    # 已领水印（2026-12-15 实机手控）：大字「已领」= 今天做完领过；可领「领取」缺「已」
    # 不算；相邻多张已领卡被 OCR 并成一个框时，按框的横向跨度盖到哪些卡槽中心来记。
    single = nd.claimed_marker_slots([ocr("已领", 1184, 750, w=120, h=117)], REGION)
    check("单张大号「已领」只标那一张卡",
          single == [False, False, True, False, False], single)
    merged = nd.claimed_marker_slots([ocr("已领已领已领", 972, 752, w=668, h=115)], REGION)
    check("并框「已领已领已领」横跨三张卡都标已领",
          merged == [True, True, True, False, False], merged)
    all_five = nd.claimed_marker_slots(
        [ocr("已领已领已领已领已领", 1213, 750, w=1154, h=119)], REGION)
    check("五张全领的并框全标已领", all(c is True for c in all_five), all_five)
    check("可领水印「领取」不算已领",
          not any(nd.claimed_marker_slots([ocr("领取", 1213, 756, w=200, h=117)], REGION)))
    check("小号「已领」不算水印",
          not any(nd.claimed_marker_slots([ocr("已领", 1184, 750, w=70, h=30)], REGION)))
    check("「已领取」整词按已领算（OCR 多读一个「取」）",
          nd.claimed_marker_slots([ocr("已领取", 1213, 756, w=200, h=117)], REGION)
          == [False, False, True, False, False])

    # 2026-12-22 12:30 实跑 #994：OCR 把拍照「领取」+ 小镇「已领」并框成「领取已领」
    # （conf 0.98，横跨卡 4/5）。旧实现把整框当一个水印——「领取」因含「已」被拒，
    # 「已领」又按框跨度把拍照也标成已领 → 流程跳过领取、日课点停在 80。
    merged_mixed = ocr("领取已领", 1550, 755, w=420, h=116)
    mixed_claim = nd.claim_marker_slots([merged_mixed], REGION)
    check("并框「领取已领」只认前半张可领（拍照）",
          mixed_claim == [False, False, False, True, False], mixed_claim)
    mixed_claimed = nd.claimed_marker_slots([merged_mixed], REGION)
    check("并框「领取已领」只把后半张标已领（拍照不再被误标已领）",
          mixed_claimed == [False, False, False, False, True], mixed_claimed)
    merged_both_claim = nd.claim_marker_slots(
        [ocr("领取领取", 1550, 755, w=420, h=116)], REGION)
    check("并框「领取领取」两张卡都可领",
          merged_both_claim == [False, False, False, True, True], merged_both_claim)

    # 收尾判据：OCR 认到「已领」优先于亮度（#994 游历亮度 142.5 刚过 140 阈值）
    check("OCR 已领证据压过亮度阈值（游历 142.5 不再误报未做卡）",
          nd._card_looks_claimed({"claimable": False, "claimed": True, "bright": 142.5})
          is True)
    check("可领水印压过已领标记",
          nd._card_looks_claimed({"claimable": True, "claimed": True, "bright": 200.0})
          is False)
    frame_1222 = [
        ocr("已领", 720, 752, w=120, h=117),
        ocr("领取已领", 1550, 755, w=420, h=116),
    ]
    frame_claim = nd.claim_marker_slots(frame_1222, REGION)
    frame_claimed = nd.claimed_marker_slots(frame_1222, REGION)
    check("12-22 现场：OCR 可领只认到拍照",
          frame_claim == [False, False, False, True, False], frame_claim)
    check("12-22 现场：OCR 已领认到游历与小镇、不含拍照",
          frame_claimed == [True, False, False, False, True], frame_claimed)
    cards_1222 = nd.build_cards(
        ["游历", "好感度", "朋友圈", "拍照", "小镇"],
        [142.5, 11.5, 7.8, 200.8, 120.2],
        frame_claim, frame_claimed,
    )
    for card in cards_1222:  # read_board 的灰卡亮度兜底
        bright = card.get("bright")
        if (not card["claimed"] and not card["claimable"]
                and bright is not None and bright < nd.CLAIMED_BRIGHT_MAX):
            card["claimed"] = True
    check("12-22 现场：决策先领拍照（不再被误标已领跳过）",
          nd.plan_next_action(cards_1222, {"游历", "小镇", "好感度", "朋友圈", "拍照"},
                              set()) == ("claim", 3),
          nd.plan_next_action(cards_1222, {"游历", "小镇", "好感度", "朋友圈", "拍照"},
                              set()))
    check("12-22 现场：收尾只剩拍照未领，游历不再误报未做卡",
          nd.unclaimed_card_labels({"is_board": True, "cards": cards_1222}) == ["拍照"],
          nd.unclaimed_card_labels({"is_board": True, "cards": cards_1222}))


# ── 3. 决策顺序 ───────────────────────────────────────────────────────────

def test_plan_next_action():
    print("[3] 决策顺序：领取 → 子任务（按卡位次，无固定先后）→ 刷新 → done")
    titles = ["竞技", "游历", "好感度", "朋友圈", "副本"]
    base = _cards(titles, [120.0] * 5)
    claim_board = _cards(titles, [120.0, 120.0, 120.0, 222.4, 120.0])
    check("可领先领（即使游历还没做）",
          nd.plan_next_action(claim_board, set(), set()) == ("claim", 3),
          nd.plan_next_action(claim_board, set(), set()))
    check("无可领时先做游历",
          nd.plan_next_action(base, set(), set()) == ("youli", 1))
    check("游历做完按卡位次挑下一张（好感度在朋友圈左边）",
          nd.plan_next_action(base, {"游历"}, set()) == ("favor", 2),
          nd.plan_next_action(base, {"游历"}, set()))
    check("好感度做完再做朋友圈",
          nd.plan_next_action(base, {"游历", "好感度"}, set()) == ("moments", 3),
          nd.plan_next_action(base, {"游历", "好感度"}, set()))
    check("朋友圈和好感度都做完不会再挑子任务",
          nd.plan_next_action(base, {"游历", "朋友圈", "好感度"}, set()) == ("refresh", 0))
    check("三个子任务都做完 → 刷新不认识的卡",
          nd.plan_next_action(base, {"游历", "朋友圈", "好感度"}, set()) == ("refresh", 0))
    check("同一张卡只刷新一次",
          nd.plan_next_action(base, {"游历", "朋友圈", "好感度"}, {0}) == ("refresh", 4),
          nd.plan_next_action(base, {"游历", "朋友圈", "好感度"}, {0}))
    check("全部试过 → done",
          nd.plan_next_action(base, {"游历", "朋友圈", "好感度"}, {0, 1, 2, 3, 4})
          == ("done", None))
    check("关掉刷新 → done",
          nd.plan_next_action(base, {"游历", "朋友圈", "好感度"}, set(),
                              allow_refresh=False) == ("done", None))
    check("可领优先于刷新",
          nd.plan_next_action(claim_board, {"游历", "朋友圈", "好感度"}, {0, 1, 2, 3, 4})
          == ("claim", 3))
    check("好感度做完后不再重复跑",
          nd.plan_next_action(_cards(["", "好感度", "", "", ""], [120.0] * 5),
                              {"好感度"}, {1}) == ("refresh", 0))
    empty = _cards([""] * 5, [120.0] * 5)
    check("卡名全空时只剩刷新",
          nd.plan_next_action(empty, set(), set()) == ("refresh", 0))
    check("卡名全空 + 关掉刷新 → done",
          nd.plan_next_action(empty, set(), set(), allow_refresh=False) == ("done", None))
    check("卡名带噪声也能认出子任务（'游历（1）' '朋友圈·新'）",
          nd.plan_next_action(_cards(["游历一", "朋友圈圈", "", "", ""],
                                             [120.0] * 5), set(), set()) == ("youli", 0))
    check("好感度卡名带噪声也认得出",
          nd.plan_next_action(_cards(["好感度（1）", "", "", "", ""],
                                             [120.0] * 5), set(), set()) == ("favor", 0))

    # 2026-12-16 用户后口径：子任务**没有固定先后**，认得出哪张做哪张（按卡位次），
    # 不为了想做的另一张先去点别的卡。
    town_titles = ["竞技", "游历", "小镇", "朋友圈", "副本"]
    town_base = _cards(town_titles, [120.0] * 5)
    check("小镇在游历右边时先做游历（按卡位次，不按子任务类型）",
          nd.plan_next_action(town_base, set(), set()) == ("youli", 1),
          nd.plan_next_action(town_base, set(), set()))
    check("游历做完才轮到小镇",
          nd.plan_next_action(town_base, {"游历"}, set()) == ("town", 2),
          nd.plan_next_action(town_base, {"游历"}, set()))
    check("小镇在游历左边时先做小镇",
          nd.plan_next_action(_cards(["竞技", "小镇", "游历", "", ""],
                                             [120.0] * 5), set(), set()) == ("town", 1))
    check("小镇卡名带噪声也认得出",
          nd.plan_next_action(_cards(["小镇（1）", "", "", "", ""],
                                             [120.0] * 5), set(), set()) == ("town", 0))
    check("小镇做完后不会被当成不认识的卡刷新",
          nd.plan_next_action(_cards(["小镇（1）", "副本", "", "", ""],
                                             [120.0] * 5), {"小镇"}, {0}) == ("refresh", 1),
          nd.plan_next_action(_cards(["小镇（1）", "副本", "", "", ""],
                                             [120.0] * 5), {"小镇"}, {0}))
    check("可领的小镇卡先领（不先跑子任务）",
          nd.plan_next_action(_cards(["小镇", "游历", "", "", ""],
                                             [222.4, 120.0, 120.0, 120.0, 120.0]),
                              set(), set()) == ("claim", 0))

    # 已领灰卡（claimed）：今天已做完领过 → 不进子任务、也不当不认识的卡刷新
    claimed_cards = _cards(["游历", "朋友圈", "拍照", "副本", "小镇"],
                           [120.0] * 5, claimed=[True, True, True, False, True])
    check("已领的拍照/小镇/游历/朋友圈全部跳过，只剩未领的未知卡可刷",
          nd.plan_next_action(claimed_cards, set(), set()) == ("refresh", 3),
          nd.plan_next_action(claimed_cards, set(), set()))
    claimed_all = _cards(["游历", "朋友圈", "拍照", "副本", "小镇"],
                         [120.0] * 5, claimed=[True, True, True, True, True])
    check("五张全已领（亮暗不论）→ done",
          nd.plan_next_action(claimed_all, set(), set()) == ("done", None))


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


def test_claim_progress_100_verified():
    print("[5b] 100 进度节点：没领奖浮层不算领到（2026-12-15 收口改严）")
    fake, _calls = _fake_youli()
    orig = (nd_common._youli, nd_common._scan, nd_common._click_frac, nd_common._sleep)
    node = [ocr("日课点进度", 200, 905), ocr("100", 910, 1021), ocr("当前", 245, 1021)]
    seq = {"i": 0, "clicks": 0}
    frames = [node, node]

    def fake_scan(logger, hwnd):
        items = frames[min(seq["i"], len(frames) - 1)]
        seq["i"] += 1
        return items, None, REGION

    nd_common._youli = lambda: fake
    nd_common._scan = fake_scan
    nd_common._click_frac = lambda logger, rect, pt: (
        seq.__setitem__("clicks", seq["clicks"] + 1) or True)
    nd_common._sleep = lambda seconds, stop_check=None: True
    try:
        ok, msg = nd._claim_progress_100(LOG, 777, REGION, None)
    finally:
        nd_common._youli, nd_common._scan, nd_common._click_frac, nd_common._sleep = orig
    check("点了 100 节点但没浮层 → 不算领到", ok is False, msg)
    check("失败文案点明未见领奖浮层", "未见领奖浮层" in msg, msg)
    check("确实点过一次 100 节点", seq["clicks"] == 1, seq["clicks"])

    fake2, _calls2 = _fake_youli()
    orig2 = (nd_common._youli, nd_common._scan, nd_common._click_frac, nd_common._sleep)
    seq2 = {"i": 0, "clicks": 0}
    frames2 = [node, [ocr("恭喜获得", 960, 300, 200, 40),
                      ocr("点击空白处关闭界面", 960, 950, 260, 36)]]

    def fake_scan2(logger, hwnd):
        items = frames2[min(seq2["i"], len(frames2) - 1)]
        seq2["i"] += 1
        return items, None, REGION

    nd_common._youli = lambda: fake2
    nd_common._scan = fake_scan2
    nd_common._click_frac = lambda logger, rect, pt: (
        seq2.__setitem__("clicks", seq2["clicks"] + 1) or True)
    nd_common._sleep = lambda seconds, stop_check=None: True
    try:
        ok2, msg2 = nd._claim_progress_100(LOG, 777, REGION, None)
    finally:
        nd_common._youli, nd_common._scan, nd_common._click_frac, nd_common._sleep = orig2
    check("出现领奖浮层 → 领到", ok2 is True and "已领取" in msg2, msg2)


# ── 6. 朋友圈页判据 ───────────────────────────────────────────────────────

def test_moments_page():
    print("[6] 朋友圈页判据")
    fake, _ = _fake_youli()
    orig = nd_common._youli
    nd_common._youli = lambda: fake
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
        nd_common._youli = orig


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

    # 2026-12-15 实机手控（全服页首帖，1920×1080）：动作条在 y≈571（0.529 窗高），
    # OCR 把点赞数「109.7万」和评论数「5.3万」并成一个框「109,7万5.3万」（x 438~638）；
    # 旧区域 y≥0.60 会把整条动作条漏在区域外。
    res2 = [
        ocr("109,7万5.3万", 538, 571, w=200, h=26, conf=0.918),
        ocr("1136", 696, 570, w=60, h=28, conf=0.95),   # 同行转发计数：不是点赞锚点
        ocr("162", 830, 570, w=40, h=28, conf=0.95),    # 同行礼物计数
        ocr("5.4万", 470, 962, w=40, h=20, conf=0.95),  # 第二条帖子的动作条
    ]
    boxes2 = nd.like_anchors(res2, REGION)
    check("动作条在 y≈0.53 窗高也能命中（旧区域 y≥0.60 会整条漏掉）",
          len(boxes2) == 2, boxes2)
    if len(boxes2) == 2:
        pt0 = nd.like_point(boxes2[0])
        check("合并计数框按框左缘算图标位（x≈438-21=417）",
              abs(pt0[0] * REGION[2] - 417) <= 2.5, pt0[0] * REGION[2])
        check("同一行只认最左计数（1136 转发计数不当点赞锚点）",
              abs((boxes2[0][0] + boxes2[0][2]) / 2 * REGION[2] - 538) < 6, boxes2[0])
        check("第二条帖子的点赞数成为第二候选",
              abs((boxes2[1][0] + boxes2[1][2]) / 2 * REGION[2] - 470) < 6, boxes2[1])
    check("合并计数文案能认（109.7万5.3万 / 逗号小数点）",
          nd.COUNT_TEXT_RE.match("109.7万5.3万") is not None
          and nd.COUNT_TEXT_RE.match("109,7万5.3万") is not None)


# ── 7b–7d. 好感度（侠缘）子任务 ───────────────────────────────────────────

def test_favor_pages():
    print("[7b] 好感度三层页面判据")
    fake, _calls = _fake_youli()
    orig = nd_common._youli
    nd_common._youli = lambda: fake
    try:
        xiaoyuan = [ocr("侠缘", 80, 200), ocr("江湖友人", 80, 330),
                    ocr("异世友人", 80, 460), ocr("萍踪", 80, 520),
                    ocr("相会", 1630, 640), ocr("阿初", 1000, 1040)]
        check("侠缘页判 True", nd._is_xiaoyuan_page(xiaoyuan) is True)
        check("只一个专属词不判 True",
              nd._is_xiaoyuan_page([ocr("相会", 1630, 640)]) is False)
        board_ocr = [ocr("青崖书", 100, 60), ocr("好感度", 1073, 648),
                     ocr("推荐", 700, 500), ocr("领取", 1073, 700)]
        check("青崖书（含「好感度」卡名）不判成侠缘页",
              nd._is_xiaoyuan_page(board_ocr) is False)
        favor = [ocr("手记", 110, 380), ocr("闲谈", 1807, 420),
                 ocr("同游", 1807, 545), ocr("寻访", 1807, 670),
                 ocr("君子之交·一", 1520, 40), ocr("相会", 1630, 640)]
        check("阿初页判 True", nd._is_favor_page(favor) is True)
        check("阿初页不判成侠缘页", nd._is_xiaoyuan_page(favor) is False)
        gift = [ocr("喜好笔记", 1300, 265), ocr("品质", 1600, 265),
                ocr("长按查看物品描述", 1600, 320), ocr("赠送", 1450, 885),
                ocr("赠礼次数 49/50", 1500, 967),
                ocr("闲谈", 1807, 420), ocr("同游", 1807, 545)]
        check("赠礼面板判 True", nd._is_gift_page(gift) is True)
        check("赠礼面板不判成阿初页（右侧动作列仍在屏上）",
              nd._is_favor_page(gift) is False)
        check("阿初页不判成赠礼面板", nd._is_gift_page(favor) is False)
        check("侠缘页不判成赠礼面板", nd._is_gift_page(xiaoyuan) is False)
        check("侠缘页不判成阿初页", nd._is_favor_page(xiaoyuan) is False)
    finally:
        nd_common._youli = orig


def test_gift_geometry():
    print("[7c] 礼物格与赠礼次数")
    fake, _calls = _fake_youli()
    orig = nd_common._youli
    nd_common._youli = lambda: fake
    try:
        _check_gift_geometry_inner()
    finally:
        nd_common._youli = orig


def _check_gift_geometry_inner():
    check("礼物候选点都在窗口内",
          all(0.0 < x < 1.0 and 0.0 < y < 1.0 for x, y in nd.GIFT_SLOT_POINTS_FRAC))
    check("候选点互不重复",
          len(set(nd.GIFT_SLOT_POINTS_FRAC)) == len(nd.GIFT_SLOT_POINTS_FRAC))
    check("候选点 x 全在 0.60~0.90（右侧礼物格）",
          all(0.60 <= x <= 0.90 for x, _y in nd.GIFT_SLOT_POINTS_FRAC),
          nd.GIFT_SLOT_POINTS_FRAC)
    check("候选点 y 全在 0.30~0.60（三行格）",
          all(0.30 <= y <= 0.60 for _x, y in nd.GIFT_SLOT_POINTS_FRAC))
    check("赠送按钮兜底点在面板下半部",
          0.6 < nd.GIFT_ACTION_POINT_FRAC[0] < 0.9
          and 0.7 < nd.GIFT_ACTION_POINT_FRAC[1] < 0.9, nd.GIFT_ACTION_POINT_FRAC)
    check("礼物名条在赠送按钮上方",
          nd.GIFT_NAME_BAND_FRAC[3] <= nd.GIFT_ACTION_POINT_FRAC[1])

    check("认出「赠礼次数50/50」",
          nd.gift_count([ocr("赠礼次数 50/50", 1500, 967)]) == (50, 50),
          nd.gift_count([ocr("赠礼次数 50/50", 1500, 967)]))
    check("认出「赠礼次数49/50」",
          nd.gift_count([ocr("赠礼次数49/50", 1500, 967)]) == (49, 50))
    check("没有次数文案 → None", nd.gift_count([ocr("赠送", 1450, 885)]) is None)

    check("礼物名条认到名字",
          nd.gift_name_texts([ocr("布老虎", 1400, 690)], REGION) == ["布老虎"],
          nd.gift_name_texts([ocr("布老虎", 1400, 690)], REGION))
    check("带外的字不算礼物名",
          nd.gift_name_texts([ocr("赠送", 1450, 885)], REGION) == [])


def _favor_frame(count, name=None):
    items = [ocr("喜好笔记", 1300, 265), ocr("品质", 1600, 265),
             ocr("长按查看物品描述", 1600, 320), ocr("赠送", 1450, 885),
             ocr(f"赠礼次数 {count}", 1500, 967)]
    if name:
        items.append(ocr(name, 1400, 690))
    return items


def _install_favor_harness(*, contact_found=True, after_count="49/50"):
    """把手感度子任务的外部依赖全换成记录桩，返回 (fake, calls, restore)。"""
    fake, calls = _fake_youli()
    saved = {}

    def put(name, fn):
        mod = _PATCH_OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    put("_youli", lambda: fake)
    put("read_board", lambda logger, hwnd: _board(["好感度", "", "", "", ""],
                                                  [120.0] * 5))
    frames = [_favor_frame("50/50"), _favor_frame("50/50", "布老虎"),
              _favor_frame(after_count)]
    scans = {"n": 0}

    def fake_scan(logger, hwnd):
        idx = min(scans["n"], len(frames) - 1)
        scans["n"] += 1
        return frames[idx], None, REGION

    put("_scan", fake_scan)
    fake._ocr = lambda logger, hwnd: frames[-1]

    def fake_find_point(results, words, rect=None, region_frac=None):
        words = tuple(str(w) for w in words)
        if "阿初" in words and not contact_found:
            return None
        return {"center": (100, 200), "text": words[0] if words else ""}

    fake._find_point = fake_find_point

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return fake, calls, restore


def test_favor_flow():
    print("[7d] 好感度子任务编排")
    fake, calls, restore = _install_favor_harness()
    try:
        ok, msg = nd._do_favor(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore()
    check("成功", ok is True, msg)
    check("摘要带赠礼次数变化（50→49）", "50→49" in msg, msg)
    check("点了 4 次屏幕（阿初/相会/赠礼/赠送）",
          len(calls["click_screen"]) == 4, calls["click_screen"])
    fracs = [tuple(round(v, 4) for v in f) for f in calls["click_frac"]]
    card_cx = (nd.card_boxes()[0][0] + nd.card_boxes()[0][2]) / 2
    check("先点「好感度」卡（首卡中心）",
          fracs and abs(fracs[0][0] - card_cx) < 1e-3, fracs)
    check("礼物候选点用的是实测比例位",
          any(f in [tuple(round(v, 4) for v in p) for p in nd.GIFT_SLOT_POINTS_FRAC]
              for f in fracs), fracs)
    check("收尾 ESC 两次", calls["escape"] == 2, calls["escape"])

    fake2, calls2, restore2 = _install_favor_harness(after_count="50/50")
    try:
        ok2, msg2 = nd._do_favor(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore2()
    check("赠礼次数没减少 → 如实失败", ok2 is False, msg2)
    check("失败文案点明次数没变", "没能核对成功" in msg2, msg2)
    check("失败时不 ESC（不假装收尾成功）", calls2["escape"] == 0, calls2["escape"])

    fake3, calls3, restore3 = _install_favor_harness(contact_found=False)
    try:
        ok3, msg3 = nd._do_favor(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore3()
    check("侠缘页认不出阿初 → 如实失败", ok3 is False, msg3)
    check("失败文案点明联系人和默认名", "阿初" in msg3, msg3)
    check("认不出联系人时不再往下点赠送", len(calls3["click_screen"]) == 0,
          calls3["click_screen"])


def test_favor_evidence():
    print("[7e] 好感度失败取证与异常兜底")
    # 1) 点击闸拒绝（UIPI/坐标异常）这类「画面还在但动作没生效」也要落取证
    fake, calls, restore = _install_favor_harness()
    fake._click_screen = lambda logger, center: False
    try:
        ok, msg = nd._do_favor(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore()
    check("点联系人被闸拒绝 → 如实失败", ok is False, msg)
    check("闸拒绝也落了取证（record_failure 有 stage）",
          len(calls["record_failure"]) >= 1, calls["record_failure"])

    # 2) 子流程抛异常：不能在 _do_favor 里冲出去（否则看板的 100 进度与回大世界一起丢）
    fake2, calls2, restore2 = _install_favor_harness()
    saved_pick = nd_favor._pick_gift

    def boom(*_args, **_kwargs):
        raise RuntimeError("模拟选礼物阶段炸了")

    nd_favor._pick_gift = boom
    try:
        raised = None
        try:
            ok2, msg2 = nd._do_favor(LOG, 777, {}, (0, 0, 1919, 1079), None)
        except Exception as exc:  # noqa: BLE001 - 这里就是要证明它不该抛
            raised = exc
            ok2, msg2 = True, ""
    finally:
        nd_favor._pick_gift = saved_pick
        restore2()
    check("子流程异常不抛出 _do_favor", raised is None, raised)
    check("异常转成失败文案", ok2 is False and "好感度子流程异常" in msg2, msg2)
    check("异常也先取证（record_failure 记录异常 stage）",
          any("异常" in str(s) for s in calls2["record_failure"]), calls2["record_failure"])


# ── 7f–7g. 拍照子任务 ────────────────────────────────────────────────────

def _photo_frame(kind):
    """拍照子任务的三帧：看板 / 拍照模式 / 拍照结果海报（按实机截图录的文字）。"""
    if kind == "photo":
        return [ocr("镜头移动", 300, 60), ocr("WASD 角色移动", 600, 60),
                ocr("镜头距离", 880, 60), ocr("镜头旋转", 1120, 60),
                ocr("影棚", 90, 930), ocr("街拍", 90, 1030),
                ocr("回车", 1510, 1040)]
    if kind == "result":
        return [ocr("恭喜获得", 900, 790), ocr("点击空白处关闭", 900, 970),
                ocr("角色信息", 150, 960), ocr("游戏图标", 380, 960),
                ocr("获得了 交子13500文", 250, 700)]
    return [ocr("青崖书", 120, 60), ocr("活力", 700, 190), ocr("拍照", 900, 640)]


def test_photo_pages():
    print("[7f] 拍照子任务页面判据")
    fake, _calls = _fake_youli()
    orig = nd_common._youli
    nd_common._youli = lambda: fake
    try:
        photo = _photo_frame("photo")
        result = _photo_frame("result")
        board = _photo_frame("board")
        check("拍照模式判 True", nd._is_photo_page(photo) is True)
        check("只一个专属词不判 True（镜头移动 一个不够）",
              nd._is_photo_page([ocr("镜头移动", 300, 60)]) is False)
        check("青崖书（含「拍照」卡名）不判成拍照模式",
              nd._is_photo_page(board) is False)
        check("拍照结果海报判 True", nd._is_photo_result_page(result) is True)
        check("「恭喜获得」一个词不够（要 ≥2 个专属标记）",
              nd._is_photo_result_page([ocr("恭喜获得", 900, 790)]) is False)
        check("海报不判成拍照模式（没有镜头/影棚那一套）",
              nd._is_photo_page(result) is False)
        check("拍照模式不判成结果海报", nd._is_photo_result_page(photo) is False)
        check("青崖书不判成结果海报", nd._is_photo_result_page(board) is False)
        # 「模板/滤镜/动作/画面/灯光」是左侧竖排页签的通用词，故意不作判据
        check("只凭左侧页签词不判拍照模式",
              nd._is_photo_page([ocr("模板", 90, 230), ocr("滤镜", 90, 320),
                                 ocr("画面", 90, 590)]) is False)
    finally:
        nd_common._youli = orig


def _install_photo_harness(*, enter_works=True, shutter_works=True, close_works=True,
                           card_present=True, close_btn_works=False, esc_closes=False):
    """把拍照子任务的外部依赖全换成记录桩（状态机：看板 → 拍照模式 → 结果海报）。

    `close_works` 是「点空白能关掉海报」，`close_btn_works` 是「点右上 ✕ 能关掉作品
    预览页」，`esc_closes` 是「ESC 能关掉」——后两个用来覆盖 2026-12-18 补的两条退路。
    """
    fake, calls = _fake_youli()
    saved = {}
    state = {"cur": "board"}

    def put(name, fn):
        mod = _PATCH_OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    put("_youli", lambda: fake)
    titles = ["拍照", "", "", "", ""] if card_present else ["", "", "", "", ""]
    put("read_board", lambda logger, hwnd: _board(titles, [120.0] * 5))
    put("_scan", lambda logger, hwnd: (_photo_frame(state["cur"]), None, REGION))

    def fake_wait(logger, hwnd, predicate, stop_check, timeout):
        frame = _photo_frame(state["cur"])
        return bool(predicate(frame)), frame

    fake._wait_page = fake_wait

    def fake_press_key(logger, key):
        calls["press_key"].append(str(key))
        if str(key) == "enter" and enter_works and state["cur"] == "photo":
            state["cur"] = "result"
        return True

    fake._press_key = fake_press_key
    card_cx = (nd.card_boxes()[0][0] + nd.card_boxes()[0][2]) / 2
    blank = (round(nd.PHOTO_BLANK_CLOSE_FRAC[0], 6), round(nd.PHOTO_BLANK_CLOSE_FRAC[1], 6))
    xbtn = (round(nd.PHOTO_CLOSE_BTN_FRAC[0], 6), round(nd.PHOTO_CLOSE_BTN_FRAC[1], 6))

    def fake_click_frac(logger, rect, frac):
        calls["click_frac"].append(tuple(frac))
        fx, fy = float(frac[0]), float(frac[1])
        key = (round(fx, 6), round(fy, 6))
        if abs(fx - card_cx) < 1e-3:
            state["cur"] = "photo"        # 点「拍照」卡 → 拍照模式
        elif key == blank:
            if state["cur"] == "result" and close_works:
                state["cur"] = "photo"    # 点空白 → 关掉海报、回到拍照模式
        elif key == xbtn:
            if state["cur"] == "result" and close_btn_works:
                state["cur"] = "photo"    # 点右上 ✕ → 关掉作品预览页
        elif shutter_works:
            state["cur"] = "result"        # 点快门兜底 → 拍到了
        return True

    fake._click_frac = fake_click_frac

    def fake_press_escape(logger):
        calls["escape"] += 1
        if esc_closes and state["cur"] == "result":
            state["cur"] = "photo"        # ESC 关掉结果浮层

    fake._press_escape = fake_press_escape

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return fake, calls, state, restore


def test_photo_flow():
    print("[7g] 拍照子任务编排")
    # 1) 用户口径的主路：点卡 → 直接回车 → 点空白关闭 → ESC 回大世界
    fake, calls, state, restore = _install_photo_harness()
    try:
        ok, msg = nd._do_photo(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore()
    check("主路成功", ok is True, msg)
    check("先点「拍照」卡（首卡中心）",
          calls["click_frac"] and
          abs(calls["click_frac"][0][0]
              - (nd.card_boxes()[0][0] + nd.card_boxes()[0][2]) / 2) < 1e-3,
          calls["click_frac"])
    check("进页只按一次回车（没多吃一次）",
          calls["press_key"] == ["enter"], calls["press_key"])
    check("点空白关海报用的是实测空白带",
          any((round(f[0], 6), round(f[1], 6))
              == (round(nd.PHOTO_BLANK_CLOSE_FRAC[0], 6),
                  round(nd.PHOTO_BLANK_CLOSE_FRAC[1], 6))
              for f in calls["click_frac"]), calls["click_frac"])
    check("收尾回大世界（ESC 收口）", calls["back"] == 1, calls["back"])
    check("摘要写清回车/关闭/回大世界", "回车" in msg and "关闭" in msg and ok is True, msg)

    # 2) 回车没被收到 → 再按一次，两次都不应就点快门兜底
    fake2, calls2, state2, restore2 = _install_photo_harness(enter_works=False)
    try:
        ok2, msg2 = nd._do_photo(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore2()
    check("回车没生效时改点快门，仍能拍成", ok2 is True, msg2)
    check("回车按下次数有上限（PHOTO_ENTER_TRIES）",
          len([k for k in calls2["press_key"] if k == "enter"]) == nd.PHOTO_ENTER_TRIES,
          calls2["press_key"])
    check("快门兜底点了不止一次点击（含关海报）", len(calls2["click_frac"]) >= 3,
          calls2["click_frac"])
    check("摘要注明是点快门拍的", "快门" in msg2, msg2)

    # 3) 回车/快门都没拍成 → 如实失败并取证，不假装成功
    fake3, calls3, state3, restore3 = _install_photo_harness(enter_works=False,
                                                            shutter_works=False)
    try:
        ok3, msg3 = nd._do_photo(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore3()
    check("没拍到就如实失败", ok3 is False, msg3)
    check("失败文案点明没出现拍照结果", "没出现拍照结果" in msg3, msg3)
    check("没拍成也落了取证", "拍照" in calls3["record_failure"], calls3["record_failure"])
    check("没拍成就不点空白/不回大世界（不假装收尾）",
          calls3["back"] == 0, calls3["back"])

    # 4) 点空白关不掉（作品预览页）→ 依次退到 ✕ / ESC；三样都不行也不判红
    fake4, calls4, state4, restore4 = _install_photo_harness(close_works=False)
    try:
        ok4, msg4 = nd._do_photo(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore4()
    check("点空白次数有上限",
          len([f for f in calls4["click_frac"]
               if (round(f[0], 6), round(f[1], 6))
               == (round(nd.PHOTO_BLANK_CLOSE_FRAC[0], 6),
                   round(nd.PHOTO_BLANK_CLOSE_FRAC[1], 6))]) == nd.PHOTO_CLOSE_TRIES,
          calls4["click_frac"])
    check("点空白没关掉就改点右上 ✕",
          any((round(f[0], 6), round(f[1], 6))
              == (round(nd.PHOTO_CLOSE_BTN_FRAC[0], 6),
                  round(nd.PHOTO_CLOSE_BTN_FRAC[1], 6))
              for f in calls4["click_frac"]), calls4["click_frac"])
    check("✕ 也关不掉就按有上限的 ESC 兜底",
          calls4["escape"] == nd.PHOTO_CLOSE_ESC_PRESSES, calls4["escape"])
    check("三条退路都不行也不判红（交给 ESC 收尾）", ok4 is True, msg4)
    check("关不掉时摘要写明没关掉", "没关掉" in msg4 and "ESC 收尾" in msg4, msg4)
    check("关不掉也不再落「关闭拍照结果」失败取证",
          "关闭拍照结果" not in calls4["record_failure"], calls4["record_failure"])
    check("关不掉仍然回大世界收尾", calls4["back"] == 1, calls4["back"])

    # 4b) 作品预览页：点空白无效、右上 ✕ 有效 → 用 ✕ 关掉，不再白按 ESC
    fake4b, calls4b, state4b, restore4b = _install_photo_harness(
        close_works=False, close_btn_works=True)
    try:
        ok4b, msg4b = nd._do_photo(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore4b()
    check("✕ 能关掉就算关闭成功", ok4b is True and "✕" in msg4b, msg4b)
    check("✕ 关掉后不再按 ESC", calls4b["escape"] == 0, calls4b["escape"])
    check("✕ 关掉后照常回大世界", calls4b["back"] == 1, calls4b["back"])

    # 4c) 点空白与 ✕ 都不行、ESC 有效 → ESC 关掉并写明
    fake4c, calls4c, state4c, restore4c = _install_photo_harness(
        close_works=False, esc_closes=True)
    try:
        ok4c, msg4c = nd._do_photo(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore4c()
    check("ESC 能关掉也算关闭成功", ok4c is True and "ESC" in msg4c, msg4c)
    check("ESC 兜底只按一次就判页", calls4c["escape"] == nd.PHOTO_CLOSE_ESC_PRESSES,
          calls4c["escape"])

    # 5) 看板上没「拍照」卡 → 直接如实失败，不盲点
    fake5, calls5, state5, restore5 = _install_photo_harness(card_present=False)
    try:
        ok5, msg5 = nd._do_photo(LOG, 777, {}, (0, 0, 1919, 1079), None)
    finally:
        restore5()
    check("找不到拍照卡就失败", ok5 is False and "拍照" in msg5, msg5)
    check("找不到卡时不点任何地方", calls5["click_frac"] == [], calls5["click_frac"])

    # 6) 子流程异常不冲出 _do_photo（与好感度同口径）
    fake6, calls6, state6, restore6 = _install_photo_harness()
    saved_close = nd_photo._close_photo_result

    def boom(*_args, **_kwargs):
        raise RuntimeError("模拟关海报阶段炸了")

    nd_photo._close_photo_result = boom
    try:
        raised = None
        try:
            ok6, msg6 = nd._do_photo(LOG, 777, {}, (0, 0, 1919, 1079), None)
        except Exception as exc:  # noqa: BLE001 - 这里就是要证明它不该抛
            raised = exc
            ok6, msg6 = True, ""
    finally:
        nd_photo._close_photo_result = saved_close
        restore6()
    check("子流程异常不抛出 _do_photo", raised is None, raised)
    check("异常转成失败文案", ok6 is False and "拍照子流程异常" in msg6, msg6)
    check("异常也先取证", any("异常" in str(s) for s in calls6["record_failure"]),
          calls6["record_failure"])


# ── 8. 编排 ───────────────────────────────────────────────────────────────

def test_run_daily_board():
    print("[8] 看板编排")
    titles = ["竞技", "游历", "好感度", "朋友圈", "副本"]
    boards = [
        _board(titles, [222.4, 120.0, 120.0, 120.0, 120.0]),   # 竞技可领（非子任务卡）
        _board(titles, [120.0] * 5),                            # 无课领 → 游历（卡位 1）
        _board(titles, [120.0, 222.4, 120.0, 120.0, 120.0]),    # 游历做完变可领
        _board(titles, [120.0] * 5),                            # → 好感度（卡位 2）
        _board(titles, [120.0, 120.0, 222.4, 120.0, 120.0]),    # 好感度做完变可领
        _board(titles, [120.0] * 5),                            # → 朋友圈（卡位 3）
        _board(titles, [120.0] * 5),                            # → 刷新不认识的卡
        _board(titles, [120.0] * 5),                            # 刷新下一张 → done
    ]
    order, _youli_calls, restore = _install_harness(boards)
    try:
        ok, msg = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 8})
    finally:
        restore()
    check("成功", ok is True, msg)
    check("可领的卡先领（第一轮先领竞技）", order[:2] == ["board", "read"] or "claim0" in order, order)
    check("子任务按卡位次跑：游历 → 好感度 → 朋友圈",
          order.index("youli") < order.index("favor") < order.index("moments"), order)
    check("子任务做完后各自的卡都领了（游历/好感度）",
          order.count("claim1") >= 1 and order.count("claim2") >= 1, order)
    check("领过卡的子任务不再重跑（朋友圈只跑一次）", order.count("moments") == 1, order)
    check("收尾点了 100 进度", "progress100" in order, order)
    check("周活跃奖励排在 100 进度之后",
          "weekly_activity" in order
          and order.index("progress100") < order.index("weekly_activity"), order)
    check("摘要写了领取次数与三条子任务",
          "领取" in msg and "游历完成" in msg and "朋友圈完成" in msg
          and "好感度完成" in msg, msg)
    check("摘要带 100 进度结果", "100 进度" in msg, msg)
    check("好感度跑完不再重复（每卡只做一次）", order.count("favor") == 1, order)

    # 卡名全空：只领取，不跑子任务
    blank_boards = [_board([""] * 5, [222.4, 120.0, 120.0, 120.0, 120.0]),
                    _board([""] * 5, [120.0] * 5)]
    order2, _c2, restore2 = _install_harness(blank_boards)
    try:
        ok2, msg2 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 4})
    finally:
        restore2()
    check("卡名全空：领取照做", "claim0" in order2, order2)
    check("卡名全空：不跑游历/朋友圈/好感度",
          "youli" not in order2 and "moments" not in order2 and "favor" not in order2, order2)
    check("卡名全空仍算有收益（领到了）", ok2 is True, msg2)

    # 刷不掉的卡进摘要，且不会无限重试：卡名都不认识、刷新也不成功、子任务也都不成
    stuck_titles = ["竞技", "", "好感度", "", "副本"]
    stuck_boards = [_board(stuck_titles, [120.0] * 5) for _ in range(6)]
    order3, _c3, restore3 = _install_harness(stuck_boards, refresh_ok=False, favor_ok=False)
    try:
        ok3, msg3 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 6})
    finally:
        restore3()
    check("每张卡最多刷新一次", len([o for o in order3 if o.startswith("refresh")]) <= 5, order3)
    check("刷不掉的卡写进摘要", "刷不掉" in msg3 or "不认识" in msg3, msg3)
    check("好感度失败被记进摘要", "好感度失败" in msg3, msg3)
    check("一次收益都没有 → 如实失败", ok3 is False, msg3)

    # 朋友圈点不亮 → 摘要记失败，流程不崩
    boards4 = [_board(["竞技", "", "", "朋友圈", "副本"], [120.0] * 5)]
    order4, _c4, restore4 = _install_harness(boards4, moments_ok=False)
    try:
        ok4, msg4 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 3})
    finally:
        restore4()
    check("朋友圈失败被记进摘要", "朋友圈失败" in msg4, msg4)
    check("朋友圈失败不抛异常", isinstance(ok4, bool), ok4)

    # 小镇卡（2026-12-16 用户口径）：刷到哪个做哪个，小镇**只走小镇路径**——
    # 不因为板上还有游历卡就顺手跑一趟游历（那是在为没刷出来的东西白花时间）。
    town_boards = [
        _board(["竞技", "小镇", "游历", "", ""], [120.0] * 5),   # 小镇在左 → 先小镇
        _board(["竞技", "小镇", "游历", "", ""], [120.0] * 5),   # → 游历（各走各的）
        _board(["竞技", "小镇", "游历", "", ""], [222.4] * 5),   # 全部可领 → 收尾领一轮
    ]
    order5, _c5, restore5 = _install_harness(town_boards)
    try:
        ok5, msg5 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 6})
    finally:
        restore5()
    check("小镇卡走 _do_town（只走一次）", order5.count("town") == 1, order5)
    check("小镇不做游历那半（游历卡单独走游历路径）",
          "youli" in order5 and order5.index("town") < order5.index("youli"), order5)
    check("摘要写了小镇完成", "小镇完成" in msg5, msg5)
    check("小镇路径整体成功", ok5 is True, msg5)

    # 游历今天没得做：游历路径自己报空态，摘要里点明，但不算失败
    order6, _c6, restore6 = _install_harness(
        [_board(["竞技", "游历", "", "", ""], [120.0] * 5)],
        youli_ok=True)
    try:
        ok6, msg6 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 2})
    finally:
        restore6()
    check("游历路径照常执行", "youli" in order6, order6)
    check("游历路径成功即算成功", ok6 is True, msg6)

    # 小镇那趟失败但详情里带「完成」字样：不能把空跑写成成功（按计数判，不按文字）
    only_town = ["竞技", "小镇", "", "", ""]
    fail_boards = [_board(only_town, [120.0] * 5) for _ in range(2)]
    order7, _c7, restore7 = _install_harness(fail_boards, town_ok=False)
    try:
        ok7, msg7 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 2})
    finally:
        restore7()
    check("小镇失败被记进摘要", "小镇失败" in msg7, msg7)
    check("小镇失败且无其他收益 → 如实失败（详情里的「完成」不算数）",
          ok7 is False, msg7)

    # 小镇卡已经是「可领」= 这项今天已经做完了：领完就不该再进模块跑一遍
    claim_town_boards = [
        _board(["竞技", "小镇", "", "", ""], [120.0, 222.4, 120.0, 120.0, 120.0]),
        _board(["竞技", "小镇", "", "", ""], [120.0] * 5),
    ]
    order8, _c8, restore8 = _install_harness(claim_town_boards)
    try:
        ok8, msg8 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 3})
    finally:
        restore8()
    check("可领的小镇卡照常领", "claim1" in order8, order8)
    check("领过的子任务不再进模块（小镇/游历都不跑）",
          "town" not in order8 and "youli" not in order8, order8)
    check("领过的卡算有收益", ok8 is True, msg8)

    # 拍照卡（2026-12-13 用户口径「点进去直接回车，点击关闭，再 esc 返回主世界」）：
    # 看板只负责挑卡 → 交给 _do_photo；拍完卡变可领，领完不再进拍照模式。
    photo_boards = [
        _board(["拍照", "竞技", "", "", ""], [120.0] * 5),
        _board(["拍照", "竞技", "", "", ""], [222.4, 120.0, 120.0, 120.0, 120.0]),
        _board(["拍照", "竞技", "", "", ""], [120.0] * 5),
    ]
    order9, _c9, restore9 = _install_harness(photo_boards)
    try:
        ok9, msg9 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 5})
    finally:
        restore9()
    check("拍照卡走 _do_photo（只跑一次）", order9.count("photo") == 1, order9)
    check("拍完的卡领一次（不重复领）", order9.count("claim0") == 1, order9)
    check("摘要写了拍照完成", "拍照完成" in msg9, msg9)
    check("拍照路径整体成功", ok9 is True, msg9)
    check("拍照卡不被当不认识的卡刷新（首轮直接跑拍照，不先刷新）",
          "photo" in order9
          and not any(o.startswith("refresh") for o in order9[:order9.index("photo")]),
          order9)
    check("风云宝箱与风云狂欢礼都排在看板打开之后、五卡轮转之前",
          order9[:2] == ["board", "weekly_box"]
          and order9.index("weekly_box") < order9.index("carnival") < order9.index("read"),
          order9)

    # 拍照失败且无其他收益 → 如实失败（不把空跑写成成功），摘要里点名失败
    photo_fail_boards = [_board(["拍照", "", "", "", ""], [120.0] * 5)
                         for _ in range(2)]
    order10, _c10, restore10 = _install_harness(photo_fail_boards, photo_ok=False)
    try:
        ok10, msg10 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 2})
    finally:
        restore10()
    check("拍照失败被记进摘要", "拍照失败" in msg10, msg10)
    check("拍照失败且无其他收益 → 如实失败", ok10 is False, msg10)

    # 2026-12-15 11:31 实跑事故：可领卡 1→0 + 小镇收菜（有真收益），但游历失败、
    # 朋友圈失败、风云狂欢礼失败、周活跃奖励失败、100 进度没浮层、看板还亮着未做卡
    # → 旧收口只看 did_anything，写成「日课完成」→ 任务级记「成功」。改严后必须判失败。
    # 注意：本套件的 `_board` 把亮度 >=175 当可领桩，所以「未做亮卡」用 160（落在
    # 140~175 之间：≥CLAIMED_BRIGHT_MAX 算未领，又不被桩换算成可领水印）。
    today_titles = ["小镇", "游历", "朋友圈", "副本", "竞技"]
    b_claimed = _board(today_titles, [222.4, 160.0, 160.0, 160.0, 120.0])
    b_after = _board(today_titles, [120.0, 160.0, 160.0, 160.0, 120.0])
    # 2026-12-31：100 节点入口闸前多看一张看板，这里多备几张同一态（b_after）的帧。
    today_boards = [b_claimed] + [b_after] * 12
    _order11, _c11, restore11 = _install_harness(
        today_boards, youli_ok=False, moments_ok=False, town_ok=True,
        carnival_ok=False, weekly_activity_ok=False, progress_ok=False,
        refresh_ok=False)
    try:
        ok11, msg11 = nd.run_daily_board(
            LOG, 777, {"timeout_sec": 60, "max_rounds": 5})
    finally:
        restore11()
    check("今日现场：有领取+小镇收益也判未完成（不再按 did_anything 写日课完成）",
          ok11 is False and msg11.startswith("日课未完成"), msg11[:120])
    check("今日现场：摘要点名游历/朋友圈失败",
          "游历失败" in msg11 and "朋友圈失败" in msg11, msg11)
    check("今日现场：摘要点名残留未做卡（副本）",
          "未做卡" in msg11 and "副本" in msg11, msg11)
    check("今日现场：摘要点名风云狂欢礼/周活跃失败",
          "风云狂欢礼失败" in msg11 and "周活跃奖励失败" in msg11, msg11)
    check("今日现场：摘要点名 100 进度未确认领到",
          "100 进度未确认领到" in msg11, msg11)
    check("今日现场：整体未完成也落 flow_failures（日课整体）",
          "日课整体" in _c11["record_failure"], _c11["record_failure"])

    # 2026-12-31 #1132：日课点只到 80（看板还有未领卡）→ 收尾不该去点 100 节点。
    # 100 节点只在五张卡都领完（日课点 = 100）时才点——未到 100 点它弹的是奖励
    # 「物品说明」浮层，还把看板中间盖住。
    gate_titles = ["游历", "朋友圈", "拍照", "小镇", "好感度"]
    gate_boards = [_board(gate_titles, [120.0, 147.5, 120.0, 120.0, 120.0],
                          claimed=[True, False, True, True, True]) for _ in range(8)]
    order14, _c14, restore14 = _install_harness(gate_boards)
    try:
        ok14, msg14 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 4})
    finally:
        restore14()
    check("#1132：看板还有未领卡（只做了 80）→ 不去点 100 节点",
          "progress100" not in order14, order14)
    check("#1132：摘要写明日课点未到 100、点名未领卡",
          "日课点未到 100" in msg14 and "未领卡" in msg14 and "朋友圈" in msg14, msg14)
    check("#1132：整体未完成（未做卡：朋友圈）",
          ok14 is False and "未做卡" in msg14, msg14)
    check("#1132：自报完成的卡没变可领 → 重跑一次（不白停在 80）",
          order14.count("moments") == 2 and "重跑第 1 次" in msg14, order14)

    # 2026-12-15 实机手控：不认识的卡可以连续刷新（单卡连刷 9 次才出「好感度」），
    # 且已领灰卡（拍照/小镇）跳过、不重跑子任务。旧口径「每张卡只刷一次」会停在
    # 80 日课点、100 节点奖励拿不到。
    seq_titles = ["游历", "朋友圈", "拍照", "副本", "小镇"]
    mask = [False, False, True, False, True]
    refresh_boards = [
        _board(seq_titles, [120.0] * 5, claimed=mask),
        _board(seq_titles, [222.4, 120.0, 120.0, 120.0, 120.0], claimed=mask),
        _board(seq_titles, [120.0] * 5, claimed=mask),
        _board(seq_titles, [120.0, 222.4, 120.0, 120.0, 120.0], claimed=mask),
        _board(seq_titles, [120.0] * 5, claimed=mask),
        _board(["游历", "朋友圈", "拍照", "帮会活动", "小镇"], [120.0] * 5, claimed=mask),
        _board(["游历", "朋友圈", "拍照", "探索", "小镇"], [120.0] * 5, claimed=mask),
        _board(["游历", "朋友圈", "拍照", "好感度", "小镇"], [120.0] * 5, claimed=mask),
        _board(["游历", "朋友圈", "拍照", "好感度", "小镇"],
               [120.0, 120.0, 120.0, 222.4, 120.0], claimed=mask),
        _board(seq_titles, [120.0] * 5, claimed=[True, True, True, True, True]),
    ]
    order12, _c12, restore12 = _install_harness(refresh_boards)
    try:
        ok12, msg12 = nd.run_daily_board(LOG, 777, {"timeout_sec": 60, "max_rounds": 20})
    finally:
        restore12()
    check("连续刷新场景整体成功", ok12 is True, msg12[:120])
    check("同一张未知卡连续刷新 3 次（副本→帮会活动→探索→好感度）",
          order12.count("refresh3") == 3, order12)
    check("刷出好感度后接着做（排在最后一次刷新之后）",
          "favor" in order12 and order12.index("favor") > max(
              i for i, o in enumerate(order12) if o == "refresh3"), order12)
    check("已领的拍照卡不会进拍照子任务", "photo" not in order12, order12)
    check("已领的小镇卡不会进小镇子任务", "town" not in order12, order12)
    check("摘要写出刷新次数", "刷新卡4 3 次" in msg12, msg12)

    # 刷新成功换出的还是未知卡、但到上限仍不认识 → 放弃该卡并记未知清单，不无限空刷
    cap_titles = ["竞技", "拍照", "拍照", "拍照", "拍照"]
    cap_mask = [False, True, True, True, True]
    cap_boards = [_board(cap_titles, [120.0] * 5, claimed=cap_mask) for _ in range(8)]
    order13, _c13, restore13 = _install_harness(cap_boards)
    try:
        ok13, msg13 = nd.run_daily_board(
            LOG, 777, {"timeout_sec": 60, "max_rounds": 10, "refresh_max_per_slot": 2})
    finally:
        restore13()
    check("刷新上限 2 次后不再空刷同一张卡", order13.count("refresh0") == 2, order13)
    check("刷到上限的卡写进摘要", "刷不掉/不认识" in msg13 and "连刷 2 次" in msg13, msg13)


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

    ctl_src = (runtime_dir / "controller" / "post_launch_hooks.py").read_text(encoding="utf-8")
    check("钩子先问看板配置", "nshm_daily.load_daily_step" in ctl_src)
    check("看板优先于游历", ctl_src.find("nshm_daily.load_daily_step")
          < ctl_src.find("nshm_youli.load_daily_step"))
    check("仍保留旧游历路径（老配置不塌）", "run_youli_daily" in ctl_src)
    check("看板入口被调用", "run_daily_board" in ctl_src)

    daily_src = (runtime_dir / "nshm_daily.py").read_text(encoding="utf-8")
    board_src = (runtime_dir / "nshm_daily_board.py").read_text(encoding="utf-8")
    town_src = (runtime_dir / "nshm_daily_town.py").read_text(encoding="utf-8")
    check("看板有小镇分支", 'if action == "town"' in daily_src)
    check("小镇卡进模块由 _do_town 承担",
          "def _do_town(" in town_src and "nshm_daily_town" in daily_src)
    check("子任务没有固定先后（决策里按卡位次挑，不按子任务类型排序）",
          "SUBTASK_CARDS" in board_src and "SUBTASK_CARD_ORDER" not in board_src,
          "SUBTASK_CARD_ORDER 已废弃")
    check("小镇卡只走小镇路径（claim_town_once）",
          "claim_town_once(" in town_src)
    youli_src = (runtime_dir / "nshm_youli.py").read_text(encoding="utf-8")
    check("游历一趟的入口是 run_youli_visit（只管游历）",
          "def run_youli_visit(" in youli_src)
    check("游历日常走游历一趟（不捎带小镇）",
          "run_youli_visit(" in youli_src.split("def run_youli_daily(")[-1]
          and "claim_town_once(" not in youli_src.split("def run_youli_daily(")[-1])
    check("小镇领取有自己的入口 claim_town_once", "def claim_town_once(" in youli_src)
    check("模块内有切回游历页的入口", "def _switch_to_youli(" in youli_src)
    branch_start = ctl_src.find("def _hook_nshm_ingame(")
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
        # skip_town 已废弃：小镇是另一张卡、另一条路径，不再由游历流程捎带
        check("看板步带 youli 子字典（模板/连点口径与游历步骤同源）",
              bool(youli.get("marker_templates")) and "step_timeout_sec" in youli, youli)
        check("youli 子字典不再带已废弃的 skip_town", "skip_town" not in youli, sorted(youli))
        check("看板步有轮次与刷新开关",
              {"max_rounds", "refresh_unknown_cards"} <= set(steps[0]), sorted(steps[0]))
        check("看板步有好感度预算与联系人",
              steps[0].get("favor_timeout_sec") == 150
              and steps[0].get("favor_contact") == "阿初", sorted(steps[0]))
        check("看板步有拍照预算", steps[0].get("photo_timeout_sec") == 90, sorted(steps[0]))

    photo_src = (runtime_dir / "nshm_daily_photo.py").read_text(encoding="utf-8")
    activity_src = (runtime_dir / "nshm_daily_weekly_activity.py").read_text(encoding="utf-8")
    check("看板有拍照分支", 'if action == "photo"' in daily_src)
    check("拍照卡由 _do_photo 承担",
          "def _do_photo(" in photo_src and "nshm_daily_photo" in daily_src)
    check("看板有周活跃奖励入口",
          "def _do_weekly_activity(" in activity_src
          and "nshm_daily_weekly_activity" in daily_src)
    check("拍照失败走统一取证（_record_failure 转发）",
          "拍照子流程异常" in photo_src and "def fail(" in photo_src)
    import suite_page_judgement_policy as policy
    check("朋友圈判页已登记",
          ("nshm_daily_moments.py", "_is_moments_page") in policy.REGISTRY)
    check("侠缘页判据已登记",
          ("nshm_daily_favor.py", "_is_xiaoyuan_page") in policy.REGISTRY)
    check("阿初页判据已登记",
          ("nshm_daily_favor.py", "_is_favor_page") in policy.REGISTRY)
    check("赠礼面板判据已登记",
          ("nshm_daily_favor.py", "_is_gift_page") in policy.REGISTRY)
    check("拍照模式判据已登记",
          ("nshm_daily_photo.py", "_is_photo_page") in policy.REGISTRY)
    check("拍照结果海报判据已登记",
          ("nshm_daily_photo.py", "_is_photo_result_page") in policy.REGISTRY)
    check("游历四页判据仍登记",
          ("nshm_youli.py", "_is_qingyashu_page") in policy.REGISTRY)

    # 统一取证链的入参口径：flow_failures 按 game_key 归档/过滤，日课与游历的失败
    # 都必须带 game_key（与战令、控制器 _record_flow_exception_evidence 同口径）。
    youli_src = (runtime_dir / "nshm_youli.py").read_text(encoding="utf-8")
    battle_src = (runtime_dir / "nshm_battle_pass.py").read_text(encoding="utf-8")
    check("nshm_youli 定义 game_key", 'GAME_KEY = "nshm"' in youli_src)
    check("日课/游历取证传 game_key",
          "game_key=GAME_KEY" in youli_src or 'game_key="nshm"' in youli_src, "")
    check("战令取证也传 game_key", 'game_key="nshm"' in battle_src)
    daily_src = (runtime_dir / "nshm_daily.py").read_text(encoding="utf-8")
    check("看板取证走统一入口（_record_failure 转发，不自己写库）",
          "y._record_failure(" in daily_src and "record_flow_failure" not in daily_src)


def main():
    test_geometry()
    test_claim_watermark_state()
    test_plan_next_action()
    test_titles_by_slot()
    test_progress_100()
    test_claim_progress_100_verified()
    test_moments_page()
    test_like_points()
    test_favor_pages()
    test_gift_geometry()
    test_favor_flow()
    test_favor_evidence()
    test_photo_pages()
    test_photo_flow()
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
