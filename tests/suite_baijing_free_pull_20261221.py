"""白荆回廊「精神深潜」最底部「海域同游」每日首次免费单抽回归测试（2026-12-21）。

纯 mock，不连游戏。覆盖：
  1. 重复执行防护：今日已 success/already 或 meta ok → 直接 already，不进页面
  2. 页面判据双证据：_gacha_page_confirmed / _sea_banner_confirmed 正负样本
  3. 列表滚动到底：_scroll_banner_list_to_bottom 直到 OCR 签名不变才停（含 PostMessage 兜底）
  4. 最底下「记忆烙痕」选取：多个「记忆烙痕」同屏时必选 y 最大者，忽略右侧正文
  5. 免费安全闸门：
     - 非「海域同游」页面 → unsafe，绝不点击
     - 「海域同游」但无「每日首次免费」/「无消耗」→ already，绝不点击
     - 只有「潜航十次」→ unsafe，绝不点击
     - 正常免费态 → ready，只返回左侧「潜航一次」
  6. _wait_skip_and_confirm：OCR SKIP → 确认；动画标记兜底比例 SKIP → 确认；超时返回 False
  7. run_baijing_free_pull 全链路：主界面 → 精神深潜 → 滚到底 → 最底记忆烙痕 → 确认海域同游
     → 免费闸门 → 潜航一次 → SKIP → 确认 → 返回主界面（成功写 meta）；以及已抽过/错池拒点
  8. run_baijing_daily_vision_flow 接线：记录 daily_free_pull 与 extra.free_pull
"""

import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_common as bcommon  # noqa: E402
import game_auto.runtime.baijing_daily as bdaily  # noqa: E402
import game_auto.runtime.baijing_free_pull as bfp  # noqa: E402

LOG = logging.getLogger("test_baijing_free_pull")
FAILURES = []
WIN = (0, 0, 1920, 1080)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class _FakeClock:
    def __init__(self, step=1.0):
        self.t = 0.0
        self.step = step

    def time(self):
        cur = self.t
        self.t += self.step
        return cur

    def sleep(self, _s):
        pass


def _sea_frame(*, free_tag=True, free_cost=True, single_btn=True, ten_btn=True):
    items = [
        {"text": "返回", "center": (210, 52), "confidence": 0.99},
        {"text": "今日次数上限: 0/2000", "center": (575, 52), "confidence": 0.95},
        {"text": "SSR必得", "center": (130, 500), "confidence": 0.95},
        {"text": "记忆烙痕", "center": (190, 520), "confidence": 0.98},
        {"text": "记忆烙痕", "center": (190, 690), "confidence": 0.98},
        {"text": "记忆烙痕", "center": (190, 800), "confidence": 0.99},
        {"text": "海域同游", "center": (1690, 735), "confidence": 0.99},
        {
            "text": "使用友情勋章换取同游券进行共鸣；最高可获得SR记忆烙痕",
            "center": (1280, 835),
            "confidence": 0.92,
        },
    ]
    if free_tag:
        items.append({"text": "每日首次免费！", "center": (1325, 900), "confidence": 0.96})
    if free_cost:
        items.append({"text": "无消耗", "center": (1380, 1005), "confidence": 0.95})
    if single_btn:
        items.append({"text": "潜航一次", "center": (1185, 985), "confidence": 0.99})
    if ten_btn:
        items.append({"text": "潜航十次", "center": (1600, 985), "confidence": 0.99})
    return items


def _other_banner_frame():
    return [
        {"text": "返回", "center": (210, 52), "confidence": 0.99},
        {"text": "今日次数上限: 0/2000", "center": (575, 52), "confidence": 0.95},
        {"text": "限时精选", "center": (140, 390), "confidence": 0.96},
        {"text": "记忆烙痕", "center": (190, 420), "confidence": 0.98},
        {"text": "定向共鸣", "center": (1710, 710), "confidence": 0.98},
        {"text": "云端来信", "center": (1710, 770), "confidence": 0.98},
        {"text": "共鸣一次", "center": (1185, 985), "confidence": 0.99},
        {"text": "共鸣十次", "center": (1600, 985), "confidence": 0.99},
    ]


def _main_frame():
    return [
        {"text": "活动总览", "center": (1720, 210), "confidence": 0.99},
        {"text": "战术刻印", "center": (920, 1008), "confidence": 0.98},
        {"text": "精神深潜", "center": (1105, 1008), "confidence": 0.99},
        {"text": "有猫零售", "center": (1368, 1008), "confidence": 0.98},
    ]


def test_repeat_guard():
    print("[1] 重复执行防护")
    for label, status, meta in (
        ("今日 success", "success", False),
        ("今日 already", "already", False),
        ("meta ok（覆盖失败记录）", "failed", True),
    ):
        with (
            mock.patch.object(bfp, "_ensure_window", return_value=123),
            mock.patch.object(bfp, "_today_free_pull_status", return_value=status),
            mock.patch.object(bfp, "_free_pull_marked_done", return_value=meta),
            mock.patch.object(bfp, "_ensure_main_ui") as m_main,
        ):
            res = bfp.run_baijing_free_pull(LOG, 123)
        check(label + " → already 且不导航", res["status"] == "already" and not m_main.called, res)

    with (
        mock.patch.object(bfp, "_ensure_window", return_value=123),
        mock.patch.object(bfp, "_today_free_pull_status", return_value=None),
        mock.patch.object(bfp, "_free_pull_marked_done", return_value=False),
        mock.patch.object(bfp, "_ensure_main_ui", return_value=False) as m_main,
    ):
        res = bfp.run_baijing_free_pull(LOG, 123)
    check("无记录且无 meta 会尝试进主界面", res["status"] == "skipped" and m_main.called, res)


def test_page_confirmations():
    print("[2] 双证据页面判据")
    with mock.patch.object(bcommon, "_window_region", return_value=WIN):
        check("抽卡页(云端来信)命中", bfp._gacha_page_confirmed(LOG, 123, _other_banner_frame()))
        check("抽卡页(海域同游)命中", bfp._gacha_page_confirmed(LOG, 123, _sea_frame()))
        check("主界面不误判为抽卡页", not bfp._gacha_page_confirmed(LOG, 123, _main_frame()))
        check("海域同游双证据命中", bfp._sea_banner_confirmed(LOG, 123, _sea_frame()))
        check("云端来信不误判为海域同游", not bfp._sea_banner_confirmed(LOG, 123, _other_banner_frame()))
        only_title = [{"text": "海域同游", "center": (1690, 735), "confidence": 0.99}]
        check("仅标题海域同游无辅证不命中", not bfp._sea_banner_confirmed(LOG, 123, only_title))


def test_pick_bottom_memory_banner():
    print("[3] 必选最底下「记忆烙痕」卡池")
    frame = [
        {"text": "记忆烙痕", "center": (190, 420), "confidence": 0.99},  # 限时精选
        {"text": "记忆烙痕", "center": (190, 560), "confidence": 0.99},  # SSR必得
        {"text": "记忆烙痕", "center": (190, 700), "confidence": 0.99},  # 倒数第二
        {"text": "记忆烙痕", "center": (190, 812), "confidence": 0.92},  # 最底下（置信度略低但仍在）
        {"text": "最高可获得SR记忆烙痕", "center": (1280, 950), "confidence": 0.99},  # 右侧干扰
    ]
    with mock.patch.object(bcommon, "_window_region", return_value=WIN):
        hit = bfp._pick_bottom_memory_banner(123, frame)
    check("选中左侧 y 最大条目(812)且忽略右侧(950)", hit is not None and hit["center"] == (190, 812), hit)


def test_scroll_banner_list_to_bottom():
    print("[4] 左侧卡池列表滚到底校验")
    top_frame = [
        {"text": "记忆烙痕", "center": (190, 420), "confidence": 0.98},
        {"text": "同调者", "center": (190, 520), "confidence": 0.98},
    ]
    mid_frame = [
        {"text": "记忆烙痕", "center": (190, 620), "confidence": 0.98},
        {"text": "同调者", "center": (190, 720), "confidence": 0.98},
    ]
    bottom_frame = _sea_frame()
    seq = iter([top_frame, mid_frame, bottom_frame, bottom_frame, bottom_frame])
    wheels = []

    def fake_ocr(_l, _h):
        try:
            return next(seq)
        except StopIteration:
            return bottom_frame

    with (
        mock.patch.object(bcommon, "_window_region", return_value=WIN),
        mock.patch.object(bfp, "time", _FakeClock()),
        mock.patch.object(bfp, "_scene_results", side_effect=fake_ocr),
        mock.patch.object(bfp, "_wheel_real", side_effect=lambda _l, _h, x, y, n: wheels.append(("real", x, y, n)) or True),
        mock.patch.object(bfp, "_wheel_post", side_effect=lambda _l, _h, x, y, n: wheels.append(("post", x, y, n)) or True),
    ):
        final = bfp._scroll_banner_list_to_bottom(LOG, 123)
    check("最终返回底部帧", final == bottom_frame, len(final))
    check("真实滚轮 3 次 + 到底后 PostMessage 兜底 1 次", [w[0] for w in wheels] == ["real", "real", "real", "post"], wheels)
    check("滚轮方向向下且落在左侧列表区域", all(w[3] < 0 and 50 < w[1] < 365 for w in wheels), wheels)


def test_free_single_pull_safety_gates():
    print("[5] 严格免费单抽安全闸门")
    with mock.patch.object(bcommon, "_window_region", return_value=WIN):
        st, btn = bfp._evaluate_free_single_pull(LOG, 123, _sea_frame(free_tag=True, free_cost=True))
        check("免费态返回 ready 且命中左侧潜航一次", st == "ready" and btn and btn["center"] == (1185, 985), (st, btn))

        st, btn = bfp._evaluate_free_single_pull(LOG, 123, _sea_frame(free_tag=False, free_cost=True))
        check("仅无消耗标记也允许 ready", st == "ready" and btn and btn["center"] == (1185, 985), (st, btn))

        st, btn = bfp._evaluate_free_single_pull(LOG, 123, _sea_frame(free_tag=False, free_cost=False))
        check("无免费标记但有潜航一次 → already 不点击", st == "already" and btn is None, (st, btn))

        st, btn = bfp._evaluate_free_single_pull(LOG, 123, _sea_frame(free_tag=True, free_cost=True, single_btn=False))
        check("仅潜航十次 → unsafe 绝不点击", st == "unsafe" and btn is None, (st, btn))

        st, btn = bfp._evaluate_free_single_pull(LOG, 123, _other_banner_frame())
        check("错池(云端来信) → unsafe 绝不点击", st == "unsafe" and btn is None, (st, btn))

        wrong_zone = _sea_frame(free_tag=True, free_cost=True, single_btn=False)
        wrong_zone.append({"text": "潜航一次", "center": (1620, 985), "confidence": 0.99})
        st, btn = bfp._evaluate_free_single_pull(LOG, 123, wrong_zone)
        check("潜航一次落在右侧十连区 → unsafe", st == "unsafe" and btn is None, (st, btn))


def test_wait_skip_and_confirm():
    print("[6] SKIP 与确认结算")
    clicks = []
    frames = iter([
        [{"text": "滑动轨迹开始深潜...", "center": (350, 120), "confidence": 0.95},
         {"text": "SKIP", "center": (1785, 60), "confidence": 0.98}],
        [{"text": "确认", "center": (960, 985), "confidence": 0.99}],
    ])
    with (
        mock.patch.object(bcommon, "_window_region", return_value=WIN),
        mock.patch.object(bfp, "time", _FakeClock()),
        mock.patch.object(bfp, "_ensure_window", return_value=123),
        mock.patch.object(bfp, "_scene_results", side_effect=lambda _l, _h: next(frames)),
        mock.patch.object(bfp, "_pyautogui_click_guarded", side_effect=lambda x, y, *a, **k: clicks.append((x, y))),
        mock.patch.object(bfp, "_dismiss_overlay", return_value=False),
    ):
        ok = bfp._wait_skip_and_confirm(LOG, 123, timeout=10.0)
    check("先点 SKIP 再点确认返回 True", ok is True and clicks == [(1785, 60), (960, 985)], (ok, clicks))

    # SKIP 漏识但出现深潜动画特征 → 走比例兜底点右上 SKIP
    ratio_clicks = []
    clicks2 = []
    frames2 = iter([
        [{"text": "滑动轨迹开始深潜...", "center": (350, 120), "confidence": 0.95}],
        [{"text": "确认", "center": (960, 985), "confidence": 0.99}],
    ])
    with (
        mock.patch.object(bcommon, "_window_region", return_value=WIN),
        mock.patch.object(bfp, "time", _FakeClock()),
        mock.patch.object(bfp, "_ensure_window", return_value=123),
        mock.patch.object(bfp, "_scene_results", side_effect=lambda _l, _h: next(frames2)),
        mock.patch.object(bfp, "_pyautogui_click_guarded", side_effect=lambda x, y, *a, **k: clicks2.append((x, y))),
        mock.patch.object(bfp, "_click_ratio", side_effect=lambda _l, _h, r, lbl="": ratio_clicks.append(r)),
        mock.patch.object(bfp, "_dismiss_overlay", return_value=False),
    ):
        ok2 = bfp._wait_skip_and_confirm(LOG, 123, timeout=10.0)
    check("动画漏识 SKIP 走比例兜底后仍点确认", ok2 and ratio_clicks == [bfp.GACHA_SKIP_FALLBACK] and clicks2 == [(960, 985)], (ok2, ratio_clicks, clicks2))


def test_full_happy_path_and_already():
    print("[7] run_baijing_free_pull 全链路")
    actions = []
    marked = []
    sea = _sea_frame(free_tag=True, free_cost=True)

    with (
        mock.patch.object(bcommon, "_window_region", return_value=WIN),
        mock.patch.object(bfp, "time", _FakeClock()),
        mock.patch.object(bfp, "_ensure_window", return_value=123),
        mock.patch.object(bfp, "_today_free_pull_status", return_value=None),
        mock.patch.object(bfp, "_free_pull_marked_done", return_value=False),
        mock.patch.object(bfp, "_ensure_main_ui", return_value=True),
        mock.patch.object(bfp, "_open_gacha_page", side_effect=lambda *a, **k: actions.append("open") or True),
        mock.patch.object(bfp, "_select_bottom_sea_banner", side_effect=lambda *a, **k: actions.append("select") or (True, sea)),
        mock.patch.object(bfp, "_pyautogui_click_guarded", side_effect=lambda x, y, *a, **k: actions.append(("click", x, y))),
        mock.patch.object(bfp, "_wait_skip_and_confirm", side_effect=lambda *a, **k: actions.append("skip_confirm") or True),
        mock.patch.object(bfp, "_leave_gacha_page", side_effect=lambda *a, **k: actions.append("leave") or True),
        mock.patch.object(bfp, "_mark_free_pull_done", side_effect=lambda _l: marked.append(True)),
        mock.patch.object(bfp, "_record_step_failure") as m_fail,
    ):
        res = bfp.run_baijing_free_pull(LOG, 123)
    check("全链路返回 success 且 pulled=True", res["status"] == "success" and res["pulled"] is True, res)
    check("动作顺序正确", actions == ["open", "select", ("click", 1185, 985), "skip_confirm", "leave"], actions)
    check("写入完成 meta 且无失败取证", len(marked) == 1 and not m_fail.called, (marked, m_fail.called))

    # 无免费标记 → 不点单抽、记 already、写 meta、返回主界面
    actions2 = []
    marked2 = []
    sea_used = _sea_frame(free_tag=False, free_cost=False)
    with (
        mock.patch.object(bcommon, "_window_region", return_value=WIN),
        mock.patch.object(bfp, "time", _FakeClock()),
        mock.patch.object(bfp, "_ensure_window", return_value=123),
        mock.patch.object(bfp, "_today_free_pull_status", return_value=None),
        mock.patch.object(bfp, "_free_pull_marked_done", return_value=False),
        mock.patch.object(bfp, "_ensure_main_ui", return_value=True),
        mock.patch.object(bfp, "_open_gacha_page", return_value=True),
        mock.patch.object(bfp, "_select_bottom_sea_banner", return_value=(True, sea_used)),
        mock.patch.object(bfp, "_pyautogui_click_guarded", side_effect=lambda x, y, *a, **k: actions2.append((x, y))),
        mock.patch.object(bfp, "_leave_gacha_page", side_effect=lambda *a, **k: actions2.append("leave") or True),
        mock.patch.object(bfp, "_mark_free_pull_done", side_effect=lambda _l: marked2.append(True)),
    ):
        res2 = bfp.run_baijing_free_pull(LOG, 123)
    check("今日已抽过 → already 且零点击抽卡按钮", res2["status"] == "already" and actions2 == ["leave"], (res2, actions2))
    check("今日已抽过同步写 meta", len(marked2) == 1, marked2)


def test_daily_flow_wiring():
    print("[8] run_baijing_daily_vision_flow 接线")
    order = []
    recorded = {}

    def fake_record(_logger, task_key, name, status, message, extra=None):
        recorded[task_key] = {"name": name, "status": status, "message": message, "extra": extra}

    summary = {
        "claim_all": 1, "claim": 0, "goto_seen": 0, "rounds": 1,
        "scanned": 1, "tasks_total": 1, "done": 1,
        "activity_earned": 100, "activity_max": 100, "activity_catalog": 100,
        "activity_total": 100, "activity_source": "game_panel",
        "states": {"login": {"done": True}},
    }
    pull_res = {"status": "success", "pulled": True, "detail": "ok"}

    with (
        mock.patch.object(bdaily, "_sleep", return_value=True),
        mock.patch.object(bdaily, "_ensure_window", return_value=123),
        mock.patch.object(bdaily, "_focus_game_window"),
        mock.patch.object(bdaily, "detect_baijing_main_ui", return_value=(True, "ok")),
        mock.patch.object(bdaily, "open_daily_task_list", return_value=True),
        mock.patch.object(bdaily, "process_task_list", return_value=summary),
        mock.patch.object(bdaily, "_claim_weekly_rewards", return_value=True),
        mock.patch.object(bdaily, "_claim_leaf_vein_rewards", return_value=True),
        mock.patch.object(bdaily, "close_task_list", return_value=True),
        mock.patch.object(bdaily, "claim_club_daily_reward", return_value={"status": "already", "detail": "ok"}),
        mock.patch.object(
            bdaily,
            "buy_daily_free_gift_pack",
            side_effect=lambda *a, **k: order.append("gift") or {"status": "already", "purchased": False, "detail": "ok", "attempts": 0},
        ),
        mock.patch.object(
            bdaily,
            "run_baijing_free_pull",
            side_effect=lambda *a, **k: order.append("free_pull") or dict(pull_res),
        ),
        mock.patch.object(
            bdaily,
            "claim_daily_mail",
            side_effect=lambda *a, **k: order.append("mail")
            or {"status": "already", "claimed": False, "detail": "ok", "returned_main": True},
        ),
        mock.patch.object(bdaily, "_record_baijing_task", side_effect=fake_record),
        mock.patch.object(bdaily, "_record_step_failure"),
    ):
        ok = bdaily.run_baijing_daily_vision_flow(LOG, 123)
    check("日常流程返回 True", ok is True, ok)
    check("顺序 gift -> free_pull -> mail", order == ["gift", "free_pull", "mail"], order)
    check("落库 daily_free_pull 任务", recorded.get("daily_free_pull", {}).get("status") == "success", recorded.get("daily_free_pull"))
    check("daily extra 带 free_pull", (recorded.get("daily", {}).get("extra") or {}).get("free_pull") == pull_res, recorded.get("daily"))


def main():
    test_repeat_guard()
    test_page_confirmations()
    test_pick_bottom_memory_banner()
    test_scroll_banner_list_to_bottom()
    test_free_single_pull_safety_gates()
    test_wait_skip_and_confirm()
    test_full_happy_path_and_already()
    test_daily_flow_wiring()
    if FAILURES:
        print(f"\nFAIL ({len(FAILURES)}): {FAILURES}")
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
