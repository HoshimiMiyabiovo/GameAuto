# -*- coding: utf-8 -*-
"""逆水寒日课 #1132 两处收口修复回归（2026-12-31 21:58 失败 / 22:17 重试成功）。

事故现场（flow_failures #1132，20261231_215856_NSHM_DAILY_日课整体_ocr.jpg）：
  1) 朋友圈子任务：全服页第 1 条 163→113、第 2 条 161→40「未见变化」，第 2 下点完
     OCR 文本从 60+ 掉到 20 条——点开的是帖子/浮层，不是点赞；旧代码照样按「已点 2 次」
     收工，青崖书「朋友圈」卡始终没变可领（亮 147.5 / 无「已领」水印），日课点停在 80。
  2) 收尾无条件点 100 节点：日课点 80 时点它弹的是奖励「物品说明」浮层
     （「80纹玉(绑) / 货币 / 等级 1 / 可获得80纹玉(绑)，更有机会获得 / 重要江湖传闻。」
     ——没有「恭喜获得 / 点击空白处关闭界面」），旧 `_claim_progress_100` 只认领奖浮层，
     浮层不关，盖住看板中间两张卡（board_cards slot1/2 亮度 11.5/7.9 被 <140 兜底
     误当已领）。
  22:17 统一重试成功：21:59 的「回赞」给个人主页点了 2 个赞（个人主页互动）→ 22:17
  看板「朋友圈」卡变可领 → 领 → 100 节点真的弹「恭喜获得」→ 日课完成。

修法：
  - `nshm_daily_progress._claim_progress_100`：点完不是领奖浮层但命中 `ITEM_DETAIL_TEXTS`
    → `_dismiss_item_detail` 点空白（关不掉再 ESC）关掉浮层，仍回「未领到」并把原因写清。
  - `nshm_daily_moments._click_like_posts`：每次点完 `_is_moments_page` 复核，不在朋友圈页
    → ESC 退回、这一下不计点赞；读不到画面/回不到朋友圈页如实收口。

夹具：本机 21:58:56 失败帧落库的 ocr_texts（54 项里摘录物品说明浮层措辞与看板文字）
与 12-15 手采帧里朋友圈页签/动作条计数框的坐标。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_daily_1132_20261231.py
"""

import logging
import os
import sys
import types
from pathlib import Path

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_daily_board as nd_board  # noqa: E402
from game_auto.runtime import nshm_daily_common as nd_common  # noqa: E402
from game_auto.runtime import nshm_daily_moments as nd_moments  # noqa: E402
from game_auto.runtime import nshm_daily_progress as nd_progress  # noqa: E402

W, H = 1920, 1080
REGION = (0, 0, W, H)
FAILURES = []
LOG = logging.getLogger("nshm_daily_1132_test")
LOG.setLevel(logging.CRITICAL)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


def ocr(text, cx, cy, w=40, h=20, conf=0.95):
    """伪造一条 OCR 结果（box 是窗口局部坐标 x0,y0,x1,y1，center 是屏幕绝对坐标）。"""
    return {
        "text": text,
        "confidence": conf,
        "box": (int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)),
        "center": (int(cx), int(cy)),
    }


def _norm(text):
    return "".join(str(text or "").split()).lower()


def _texts(results):
    return [_norm(r.get("text") or "") for r in (results or [])
            if float(r.get("confidence") or 0) >= 0.5]


def _hit(texts, words):
    return any(any(_norm(w) in t for t in texts) for w in words)


def _count_markers(texts, words):
    return sum(1 for w in words if any(_norm(w) in t for t in texts))


def _fake_youli():
    """nshm_youli 的最小替身：判词 / 文本 / 点击 / ESC / 领奖浮层。"""
    calls = {"escape": 0, "dismiss": 0, "click_screen": [], "clicks": []}
    fake = types.SimpleNamespace(
        REWARD_POPUP_TEXTS=("恭喜获得",),
        BLANK_CLOSE_TEXTS=("点击空白",),
        _norm=_norm,
        _texts=_texts,
        _hit=_hit,
        _count_markers=_count_markers,
        _rect=lambda hwnd: REGION,
        _stopped=lambda stop_check: bool(stop_check and stop_check()),
        _press_escape=lambda logger: calls.__setitem__("escape", calls["escape"] + 1),
        _click_screen=lambda logger, center: (
            calls["click_screen"].append(tuple(center)), True)[1],
        _click_frac=lambda logger, rect, frac: (
            calls["clicks"].append((round(float(frac[0]), 4), round(float(frac[1]), 4))),
            True)[1],
        _dismiss_popups=lambda logger, hwnd, stop_check: calls.__setitem__(
            "dismiss", calls["dismiss"] + 1),
    )
    return fake, calls


def _install_harness(frames):
    """patch nshm_daily_common 的扫描/睡眠 + `_youli` 替身；返回 (calls, restore, fake)。"""
    fake, calls = _fake_youli()
    seq = {"i": 0}
    saved = {"youli": nd_common._youli, "scan": nd_common._scan, "sleep": nd_common._sleep}

    def fake_scan(logger, hwnd):
        idx = min(seq["i"], len(frames) - 1)
        seq["i"] += 1
        return list(frames[idx]), None, REGION

    nd_common._youli = lambda: fake
    nd_common._scan = fake_scan
    nd_common._sleep = lambda seconds, stop_check=None: True

    def restore():
        nd_common._youli = saved["youli"]
        nd_common._scan = saved["scan"]
        nd_common._sleep = saved["sleep"]
    return calls, restore, fake


# ── 1. 100 节点「物品说明」浮层（#1132 实机文本）────────────────────────────────
PROGRESS_NODE_FRAME = [
    ocr("日课点进度", 200, 905),
    ocr("80", 760, 1021),
    ocr("100", 910, 1021),
    ocr("当前", 245, 1021),
]
# #1132 失败帧落库文本摘录：物品说明浮层措辞（没有恭喜获得/点击空白） + 底下的看板文字
ITEM_DETAIL_FRAME = [
    ocr("青崖书", 110, 60),
    ocr("推荐", 640, 500),
    ocr("80纹玉(绑)", 1040, 268),
    ocr("货币", 1040, 312),
    ocr("等级1", 1250, 268),
    ocr("可获得80纹玉(绑)，更有机会获得", 1100, 425),
    ocr("重要江湖传闻。", 980, 465),
    ocr("日课点进度", 200, 905),
    ocr("100", 910, 1021),
]
REWARD_FRAME = [
    ocr("恭喜获得", 960, 300, 200, 40),
    ocr("点击空白处关闭界面", 960, 950, 260, 36),
]


def test_progress_item_detail_closed():
    print("[1] 100 节点点出「物品说明」浮层（#1132）：判未领到 + 点空白关掉")
    frames = [PROGRESS_NODE_FRAME, ITEM_DETAIL_FRAME, PROGRESS_NODE_FRAME]
    calls, restore, _fake = _install_harness(frames)
    try:
        ok, msg = nd_progress._claim_progress_100(LOG, 777, REGION, None)
    finally:
        restore()
    node_pt = nd_progress.progress_100_point(PROGRESS_NODE_FRAME, REGION)
    check("未领到（False）", ok is False, msg)
    check("文案点明是物品说明浮层、不是领奖浮层",
          "物品说明浮层" in msg and "不是领奖浮层" in msg, msg)
    check("文案写明物品说明浮层已关闭", "物品说明浮层已关闭" in msg, msg)
    check("先点 100 节点（OCR 100 上提一颗菱形）",
          bool(calls["clicks"]) and node_pt is not None
          and calls["clicks"][0] == (round(node_pt[0], 4), round(node_pt[1], 4)),
          (calls["clicks"], node_pt))
    check("再点空白关浮层（ITEM_DETAIL_BLANK_POINT_FRAC=(0.08, 0.5)）",
          len(calls["clicks"]) == 2
          and calls["clicks"][1] == nd_progress.ITEM_DETAIL_BLANK_POINT_FRAC,
          calls["clicks"])
    check("没走领奖浮层的 _dismiss_popups", calls["dismiss"] == 0, calls["dismiss"])
    check("没按 ESC（点空白就关掉了）", calls["escape"] == 0, calls["escape"])


def test_progress_item_detail_esc_fallback():
    print("[1b] 点空白没关掉 → 改按 ESC 关掉（仍判未领到）")
    frames = [PROGRESS_NODE_FRAME, ITEM_DETAIL_FRAME, ITEM_DETAIL_FRAME,
              PROGRESS_NODE_FRAME]
    calls, restore, _fake = _install_harness(frames)
    try:
        ok, msg = nd_progress._claim_progress_100(LOG, 777, REGION, None)
    finally:
        restore()
    check("仍判未领到（False）", ok is False, msg)
    check("点空白后仍见浮层 → ESC 1 次", calls["escape"] == 1, calls["escape"])
    check("ESC 后确认关掉", "物品说明浮层已关闭" in msg, msg)


def test_progress_item_detail_stuck():
    print("[1c] 点空白 + ESC 都关不掉 → 如实写「没关掉」（结论不变）")
    frames = [PROGRESS_NODE_FRAME, ITEM_DETAIL_FRAME, ITEM_DETAIL_FRAME,
              ITEM_DETAIL_FRAME]
    calls, restore, _fake = _install_harness(frames)
    try:
        ok, msg = nd_progress._claim_progress_100(LOG, 777, REGION, None)
    finally:
        restore()
    check("仍判未领到（False）", ok is False, msg)
    check("文案写「物品说明浮层没关掉」", "物品说明浮层没关掉" in msg, msg)
    check("试过 ESC 兜底", calls["escape"] == 1, calls["escape"])


def test_progress_reward_popup_unchanged():
    print("[1d] 真领奖浮层口径不变：恭喜获得 → 已领取 + _dismiss_popups")
    frames = [PROGRESS_NODE_FRAME, REWARD_FRAME]
    calls, restore, _fake = _install_harness(frames)
    try:
        ok, msg = nd_progress._claim_progress_100(LOG, 777, REGION, None)
    finally:
        restore()
    check("领到（True）", ok is True and "已领取" in msg, msg)
    check("走了 _dismiss_popups 1 次", calls["dismiss"] == 1, calls["dismiss"])
    check("只点过 100 节点 1 次（没多点空白）", len(calls["clicks"]) == 1, calls["clicks"])
    check("没按 ESC", calls["escape"] == 0, calls["escape"])


def test_progress_100_blocker():
    print("[1e] 100 节点闸：看板还有未领卡（只做了 80）就不去点 100 节点（#1132）")
    titles = ["游历", "拍照", "小镇", "朋友圈", "好感度"]
    pending_board = {
        "is_board": True,
        "cards": nd_board.build_cards(titles, [120.0, 120.0, 120.0, 147.5, 120.0]),
    }
    reason = nd_progress.progress_100_blocker(pending_board)
    check("看板还有未领卡 → 给出拦截原因且点名卡名",
          reason is not None and "朋友圈" in reason, reason)
    done_board = {"is_board": True, "cards": nd_board.build_cards(titles, [120.0] * 5)}
    check("五张卡全已领（日课点 = 100）→ 放行（None）",
          nd_progress.progress_100_blocker(done_board) is None)
    check("看板读不到 / 不是看板 → 不拦（None）",
          nd_progress.progress_100_blocker(None) is None
          and nd_progress.progress_100_blocker({"is_board": False, "cards": []}) is None)


# ── 2. 朋友圈点赞点完复核页归属（#1132）───────────────────────────────────────
MOMENTS_MARKERS = [
    ocr("猜你喜欢", 700, 60),
    ocr("全服", 900, 60),
    ocr("本服", 1050, 60),
    ocr("按热度", 1700, 120),
]
LIKE_COUNT_1 = (438, 571)
LIKE_COUNT_2 = (438, 760)


def _moments_frame():
    return MOMENTS_MARKERS + [ocr("163", *LIKE_COUNT_1), ocr("161", *LIKE_COUNT_2)]


def _switch_frame():
    """点开帖子/浮层后的另一页（没有朋友圈页签/排序词；#1132 实跑此帧 20 条 vs 原 60+）。"""
    return [ocr("帖子详情", 900, 100), ocr("评论", 600, 800), ocr("发送", 1700, 1000)]


def test_like_click_page_switch():
    print("[2] 朋友圈全服第 2 条点开别的页面（#1132）：ESC 退回、这一下不计点赞")
    frames = [_moments_frame(), _moments_frame(), _switch_frame(), _moments_frame()]
    calls, restore, _fake = _install_harness(frames)
    try:
        clicks, details = nd_moments._click_like_posts(LOG, 777, REGION, None)
    finally:
        restore()
    text = "；".join(details)
    check("只计 1 次点赞（第 2 下不算）", clicks == 1, details)
    check("说明写明第 2 条点开别的页面、ESC 退回",
          "第2条点开了别的页面" in text and "ESC" in text, text)
    check("按了 1 次 ESC 退回", calls["escape"] == 1, calls["escape"])
    check("确实点了两个锚点（点下去才发现跳页）", len(calls["clicks"]) == 2, calls["clicks"])


def test_like_click_scan_lost():
    print("[2b] 点完读不到画面 → 如实收口（不瞎计）")
    frames = [_moments_frame(), _moments_frame(), []]
    calls, restore, _fake = _install_harness(frames)
    try:
        clicks, details = nd_moments._click_like_posts(LOG, 777, REGION, None)
    finally:
        restore()
    text = "；".join(details)
    check("只计 1 次", clicks == 1, details)
    check("说明写明读不到画面", "读不到画面" in text, text)
    check("没按 ESC", calls["escape"] == 0, calls["escape"])


def test_like_click_esc_fails():
    print("[2c] ESC 后回不到朋友圈页 → 收口")
    frames = [_moments_frame(), _moments_frame(), _switch_frame(), _switch_frame()]
    calls, restore, _fake = _install_harness(frames)
    try:
        clicks, details = nd_moments._click_like_posts(LOG, 777, REGION, None)
    finally:
        restore()
    text = "；".join(details)
    check("仍只计 1 次点赞", clicks == 1, details)
    check("说明写明回不到朋友圈页", "回不到朋友圈页" in text, text)
    check("按了 1 次 ESC", calls["escape"] == 1, calls["escape"])


def test_do_moments_switches_tab():
    print("[2d] _do_moments：全服只点成 1 次 → 切本服补满 → 成功（#1132 全流程）")
    frames = [
        _moments_frame(),  # 全服：切页签后的重扫
        _moments_frame(),  # 全服：_click_like_posts 起手
        _moments_frame(),  # 全服：第 1 条点完（仍在朋友圈页）
        _switch_frame(),   # 全服：第 2 条点开别的页面
        _moments_frame(),  # 全服：ESC 退回
        _moments_frame(),  # 本服：切页签后的重扫
        _moments_frame(),  # 本服：_click_like_posts 起手
        _moments_frame(),  # 本服：第 1 条点完
        _moments_frame(),  # 本服：第 2 条点完
    ]
    calls, restore, fake = _install_harness(frames)
    fake._wait_page = lambda log, hwnd, predicate, stop_check, timeout: (
        True, _moments_frame())
    fake._find_point = lambda results, words, rect=None, region_frac=None: {
        "center": (461, 45)}
    saved_boards = nd_board.read_board
    nd_board.read_board = lambda log, hwnd: {
        "cards": [{"slot": 3, "title": "朋友圈", "box": (0.68, 0.49, 0.80, 0.75)}]}
    try:
        ok, msg = nd_moments._do_moments(LOG, 777, {}, REGION, None)
    finally:
        nd_board.read_board = saved_boards
        restore()
    check("朋友圈成功（True）", ok is True, msg)
    check("一共计 3 次点赞（全服 1 + 本服 2）", "点赞点击 3 次" in msg, msg)
    check("失败那下写明「第2条点开了别的页面」", "第2条点开了别的页面" in msg, msg)
    check("ESC 2 次（退回朋友圈页 1 + 收口 1）", calls["escape"] == 2, calls["escape"])
    check("两个页签都切过：全服 → 本服",
          len(calls["click_screen"]) == 2
          and calls["click_screen"][0] == (461, 45)
          and calls["click_screen"][1] == (461, 45), calls["click_screen"])
    check("点过 5 下：进朋友圈卡 1 + 全服 2 锚 + 本服 2 锚",
          len(calls["clicks"]) == 5, calls["clicks"])


def main():
    test_progress_item_detail_closed()
    test_progress_item_detail_esc_fallback()
    test_progress_item_detail_stuck()
    test_progress_reward_popup_unchanged()
    test_progress_100_blocker()
    test_like_click_page_switch()
    test_like_click_scan_lost()
    test_like_click_esc_fails()
    test_do_moments_switches_tab()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
