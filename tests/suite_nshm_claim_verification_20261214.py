# -*- coding: utf-8 -*-
"""逆水寒手游「日课领取必须验到账」回归（2026-12-14 建立）。

## 事故背景（本套件锁的就是这一天）

2026-12-14 12:51 那条日课：`_claim_one` 只保证「点下去了」就返回 True，同一张
「剧组」卡被连点 7 次（每次 ESC → F1 重开 → 再点同一坐标），`claims` 于是记成 7；
收口 `did_anything = claims > 0 or ...` 被这个**点击计数**骗过，返回
`(True, "日课完成：领取 7 次…")`，任务级状态「成功」。而游戏里日课点 0/100、
五张推荐卡一张没做、风云狂欢礼 0/1 ——空跑被写成了完成。

## 现在锁什么

1. `_claim_one` 只有「出现领奖浮层」或「重读看板该卡变灰」才算领到；点了没到账、
   把卡片点开、读不到看板都如实返回 False（旧实现在这三种情况下都返回 True）；
2. 点了没到账的卡位次进 `stuck_slots`：`plan_next_action` 不再选它、收尾也不补领，
   所以同一张卡一轮只尝试一次（旧实现会一直回点到轮次上限）；
3. 看板指纹 `_board_snapshot` 前后一样 → 作废 `claims`（「点了 N 次」不是收益）；
4. 摘要口径：零收益写「日课未完成（…）」并按 ERROR 打，**不再出现**「日课完成」。

全部打桩：不碰窗口/OCR/鼠标键盘、不读 flow_configs.json、不写生产库。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_claim_verification_20261214.py
"""

import logging
import os
import sys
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
}

FAILURES = []
LOG = logging.getLogger("nshm_claim_verify_test")
LOG.setLevel(logging.CRITICAL)

REGION = (0, 0, 1919, 1079)
BRIGHT_CLAIMABLE = 222.4   # 桩值：测试里 >=175 当可领（生产只认 OCR「领取」水印）
BRIGHT_CLAIMED = 120.0     # 桩值：已领灰卡


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


# ── 桩 ────────────────────────────────────────────────────────────────────

def _board(titles, brights, is_board=True):
    """构造一份看板读数（cards 走真实 build_cards）。

    生产 claimable 只认 OCR「领取」水印（亮度不再判可领）；本套件用 222.4/120 这类
    亮度值当「可领/已领」桩，换算成 claimables 后传给 build_cards。
    """
    claims = [b is not None and float(b) >= 175.0 for b in brights]
    return {
        "results": [],
        "image": None,
        "region": REGION,
        "cards": nd.build_cards(titles, brights, claims),
        "is_board": is_board,
    }


def _board_stuck_court():
    """12-14 实跑现场：第 1 张卡是「剧组」，旧亮度判据误判成可领，点完一点变化都没有。"""
    return _board(["剧组", "", "", "", ""], [BRIGHT_CLAIMABLE] + [BRIGHT_CLAIMED] * 4)


class FakeYouli:
    """`nshm_daily` 依赖的游历侧接口（只实现被调用的那几个）。"""

    REWARD_POPUP_TEXTS = ("恭喜获得", "获得物品")

    def __init__(self):
        self.dismiss = 0
        self.failures = []
        self.escapes = 0

    # 判据/文案
    def _texts(self, results):
        return [str((item or {}).get("text") or "") for item in (results or [])]

    def _hit(self, texts, words):
        return any(str(w) in str(t) for t in (texts or []) for w in (words or ()))

    # 停止判定：与生产 nshm_youli._stopped 同口径（回调异常按「未停止」处理）
    def _stopped(self, stop_check):
        try:
            return bool(stop_check and stop_check())
        except Exception:  # noqa: BLE001 - stop_check 是外部注入
            return False

    # 窗口与收尾
    def _rect(self, hwnd):
        return (0, 0, 1919, 1079)

    def _dismiss_popups(self, logger, hwnd, stop_check):
        self.dismiss += 1

    def _record_failure(self, logger, hwnd, step, detail, results=None, **kwargs):
        self.failures.append((step, detail))

    def _back_to_main_world(self, logger, hwnd, stop_check):
        return True, "已回大世界", []


def _install(*, boards, claim_result=None, frames=None, claimable_forever=False,
             subtask_ok=True):
    """把 `run_daily_board` / `_claim_one` 的外部依赖全换掉，返回 (状态, 还原)。

    claim_result: 直接替换 `_claim_one` 的桩（None 表示用真实实现）。
    frames: `_scan` 依次返回的 OCR 结果列表（None 表示始终空帧）。
    claimable_forever: `read_board` 永远返回同一份可领看板（模拟「点完状态不变」）。
    """
    fake = FakeYouli()
    state = {"claims": 0, "scans": 0, "escapes": 0, "reads": 0}
    saved = {}
    queue = list(boards)

    def put(name, fn):
        mod = _OWNERS[name]
        saved[name] = (mod, getattr(mod, name))
        setattr(mod, name, fn)

    put("_youli", lambda: fake)

    def fake_scan(logger, hwnd):
        state["scans"] += 1
        if not frames:
            return [], None, REGION
        idx = min(state["scans"] - 1, len(frames) - 1)
        return frames[idx], None, REGION

    put("_scan", fake_scan)

    def fake_read_board(logger, hwnd):
        state["reads"] += 1
        if claimable_forever:
            return _board_stuck_court()
        return queue.pop(0) if queue else _board([""] * 5, [BRIGHT_CLAIMED] * 5)

    put("read_board", fake_read_board)
    put("_click_frac", lambda logger, rect, pt: True)
    put("_sleep", lambda seconds, stop_check=None: True)

    def fake_escape(logger):
        state["escapes"] += 1

    put("_press_escape", fake_escape)
    put("_ensure_board", lambda logger, hwnd, step, stop_check: (True, "青崖书已打开"))
    put("_do_weekly_box",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (True, "本周已开完", False))
    put("_do_carnival_gift",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (True, "本周已领完", False))
    put("_claim_progress_100",
        lambda logger, hwnd, rect, stop_check: (True, "已点 100 进度节点（未见领奖浮层）"))
    put("_do_weekly_activity",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (
            True, "周活跃奖励未见可领取节点（今日未到 100 或已领）", False))
    put("_do_explore",
        lambda logger, hwnd, step, rect, stop_check, deadline=None: (
            True, "探域寻珍进度 4/8，未达 8/8，跳过", False))
    put("_do_youli", lambda logger, hwnd, step, stop_check: (subtask_ok, "游历完成"))
    put("_do_town", lambda logger, hwnd, step, rect, stop_check: (subtask_ok, "小镇完成"))
    put("_do_moments", lambda logger, hwnd, step, rect, stop_check: (subtask_ok, "朋友圈完成"))
    put("_do_favor", lambda logger, hwnd, step, rect, stop_check: (subtask_ok, "好感度完成"))
    put("_do_photo", lambda logger, hwnd, step, rect, stop_check: (subtask_ok, "拍照完成"))
    put("_refresh_card",
        lambda logger, hwnd, rect, card, stop_check: (False, "卡名没变", ""))
    if claim_result is not None:
        def fake_claim(logger, hwnd, rect, card, stop_check):
            state["claims"] += 1
            return claim_result(logger, hwnd, rect, card, stop_check)

        put("_claim_one", fake_claim)
    else:
        real_claim = nd_board._claim_one

        def counting_claim(logger, hwnd, rect, card, stop_check):
            state["claims"] += 1
            return real_claim(logger, hwnd, rect, card, stop_check)

        put("_claim_one", counting_claim)

    def restore():
        for name, (mod, fn) in saved.items():
            setattr(mod, name, fn)

    return fake, state, restore


# ── 1. _claim_one 的到账判据 ───────────────────────────────────────────────

def test_claim_needs_evidence():
    print("[1] _claim_one 必须验到账")

    # 1a 出现领奖浮层 → 成功，并关掉浮层
    frame = [{"text": "恭喜获得", "box": (100, 100, 200, 140), "confidence": 0.99}]
    fake, state, restore = _install(boards=[_board_stuck_court()], frames=[frame])
    try:
        ok, msg = nd._claim_one(LOG, 777, REGION, _board_stuck_court()["cards"][0], None)
    finally:
        restore()
    check("浮层出现 → 成功", ok is True, msg)
    check("成功文案点明凭据是浮层", "领奖浮层" in msg, msg)
    check("浮层被关掉一次", fake.dismiss == 1, fake.dismiss)

    # 1b 没有浮层，但重读看板这张卡变灰了 → 成功
    fake, state, restore = _install(
        boards=[_board(["剧组", "", "", "", ""],
                       [BRIGHT_CLAIMED] * 5)])
    try:
        ok, msg = nd._claim_one(LOG, 777, REGION, _board_stuck_court()["cards"][0], None)
    finally:
        restore()
    check("无浮层但卡片变灰 → 成功", ok is True, msg)
    check("成功文案点明凭据是卡片变灰", "变灰" in msg, msg)

    # 1c 没有浮层、卡片仍是可领（12-14 的现场）→ 失败（旧实现在这里返回 True）
    fake, state, restore = _install(boards=[_board_stuck_court()])
    try:
        ok, msg = nd._claim_one(LOG, 777, REGION, _board_stuck_court()["cards"][0], None)
    finally:
        restore()
    check("点了没到账 → 失败", ok is False, msg)
    check("失败文案点明卡片仍是可领", "仍是可领" in msg, msg)

    # 1d 点到了卡片主体、进到子任务页 → 失败并 ESC 回看板
    fake, state, restore = _install(boards=[_board([""] * 5, [BRIGHT_CLAIMED] * 5,
                                                   is_board=False)])
    try:
        ok, msg = nd._claim_one(LOG, 777, REGION, _board_stuck_court()["cards"][0], None)
    finally:
        restore()
    check("把卡片点开 → 失败", ok is False, msg)
    check("失败文案点明进到子任务页", "子任务页" in msg, msg)
    check("点开后 ESC 一次回看板", state["escapes"] == 1, state["escapes"])

    # 1e 读不到看板 → 失败（不猜）
    fake, state, restore = _install(boards=[None])
    try:
        ok, msg = nd._claim_one(LOG, 777, REGION, _board_stuck_court()["cards"][0], None)
    finally:
        restore()
    check("读不到看板 → 失败", ok is False, msg)
    check("失败文案点明无法确认", "无法确认" in msg, msg)


# ── 2. 同一张卡不再被反复回点 ───────────────────────────────────────────────

def test_no_repeat_click_loop():
    print("[2] 点不动同一张卡（12-14 连点 7 次）")
    fake, state, restore = _install(boards=[_board_stuck_court()], claimable_forever=True)
    try:
        ok, msg = nd.run_daily_board(
            LOG, 777, {"timeout_sec": 60, "max_rounds": 6, "max_claim_rounds": 2})
    finally:
        restore()
    check("整体判失败", ok is False, msg)
    check("同一张卡只尝试一次（不连点）", state["claims"] == 1, state["claims"])
    check("走满轮次后也没回到这张卡", state["reads"] >= 2, state["reads"])
    check("摘要以「日课未完成」开头", msg.startswith("日课未完成"), msg[:60])
    check("摘要点名未到账的卡", "未到账" in msg and "剧组" in msg, msg)
    check("摘要不再出现「日课完成」", "日课完成" not in msg, msg)
    check("零收益落 flow_failures（日课整体）",
          any(step == "日课整体" for step, _ in fake.failures), fake.failures)


# ── 3. 正常到账仍然判完成 ───────────────────────────────────────────────────

def test_verified_claim_succeeds():
    print("[3] 真领到了就判完成")
    frame = [{"text": "恭喜获得", "box": (100, 100, 200, 140), "confidence": 0.99}]
    boards = [_board_stuck_court(),
              _board(["剧组", "", "", "", ""], [BRIGHT_CLAIMED] * 5)]
    fake, state, restore = _install(boards=boards, frames=[frame])
    try:
        ok, msg = nd.run_daily_board(
            LOG, 777, {"timeout_sec": 60, "max_rounds": 4, "max_claim_rounds": 1})
    finally:
        restore()
    check("成功", ok is True, msg)
    check("摘要写「领取到账 1 次」", "领取到账 1 次" in msg, msg)
    check("摘要带可领卡变化 1→0", "可领卡 1→0" in msg, msg)
    check("成功摘要以「日课完成（」开头", msg.startswith("日课完成（"), msg[:60])


# ── 4. 看板指纹双闸 ───────────────────────────────────────────────────────

def test_snapshot_gate():
    print("[4] 看板指纹双闸")

    # 4a 指纹精确口径：亮度档 //20、可领位、is_board
    snap_bright = nd._board_snapshot(_board(["a", "", "", "", ""],
                                            [BRIGHT_CLAIMABLE] + [BRIGHT_CLAIMED] * 4))
    snap_grey = nd._board_snapshot(_board(["a", "", "", "", ""], [BRIGHT_CLAIMED] * 5))
    check("可领 → 已领 指纹不同", snap_bright != snap_grey, (snap_bright, snap_grey))
    check("可领张数 1", nd._claimable_count(snap_bright) == 1, snap_bright)
    check("已领张数 0", nd._claimable_count(snap_grey) == 0, snap_grey)
    jitter = nd._board_snapshot(_board(["a", "", "", "", ""],
                                       [BRIGHT_CLAIMABLE + 2.0] + [BRIGHT_CLAIMED - 3.0] * 4))
    check("同状态亮度抖动几个像素不换档", jitter == snap_bright, (jitter, snap_bright))
    check("不在看板上 → 空指纹（不参与比较）",
          nd._board_snapshot(_board([""] * 5, [BRIGHT_CLAIMED] * 5, is_board=False)) == ())
    check("board None → 空指纹", nd._board_snapshot(None) == ())

    # 4b 「点了就算」的旧行为回归：claims 涨了但看板一点没变 → 不许判成功
    fake, state, restore = _install(
        boards=[_board_stuck_court()], claimable_forever=True,
        claim_result=lambda logger, hwnd, rect, card, stop_check: (True, "已点领取"))
    try:
        ok, msg = nd.run_daily_board(
            LOG, 777, {"timeout_sec": 60, "max_rounds": 3, "max_claim_rounds": 1})
    finally:
        restore()
    check("claims>0 但指纹不变 → 判失败", ok is False, msg)
    check("确实点过（点击计数有涨）", state["claims"] >= 1, state["claims"])
    check("摘要写可领卡 1→1", "可领卡 1→1" in msg, msg)
    check("摘要写明看板状态无变化", "看板状态无变化" in msg, msg)
    check("摘要不再出现「日课完成」", "日课完成" not in msg, msg)

    # 4c 指纹不变但子任务有硬证据 → 仍然成功（闸门只管领取）
    fake, state, restore = _install(
        boards=[_board(["游历", "", "", "", ""], [BRIGHT_CLAIMED] * 5)],
        claimable_forever=False, subtask_ok=True)
    try:
        ok, msg = nd.run_daily_board(
            LOG, 777, {"timeout_sec": 60, "max_rounds": 3, "max_claim_rounds": 1})
    finally:
        restore()
    check("子任务成功仍判完成（不被指纹闸误杀）", ok is True, msg)
    check("摘要带游历完成", "游历完成" in msg, msg)


# ── 5. plan_next_action 的 skip_slots ────────────────────────────────────

def test_skip_slots():
    print("[5] plan_next_action 跳过没到账的卡")
    cards = _board_stuck_court()["cards"]
    action, slot = nd.plan_next_action(cards, [], [])
    check("默认仍选可领卡", (action, slot) == ("claim", 0), (action, slot))
    action2, slot2 = nd.plan_next_action(cards, [], [], skip_slots=[0])
    check("跳过后不再返回这张卡", action2 != "claim", (action2, slot2))
    action3, slot3 = nd.plan_next_action(cards, [], [], allow_refresh=False, skip_slots=[0])
    check("关掉刷新 → 直接 done", (action3, slot3) == ("done", None), (action3, slot3))


def main():
    test_claim_needs_evidence()
    test_no_repeat_click_loop()
    test_verified_claim_succeeds()
    test_snapshot_gate()
    test_skip_slots()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项")
        for item in FAILURES:
            print(" -", item)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
