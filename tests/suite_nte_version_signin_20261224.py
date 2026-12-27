# -*- coding: utf-8 -*-
"""回归：异环「F4 活动 → 环期赠礼」版本七日签到（2026-12-24）。

背景（2026-12-24 用户需求 + 2 张实机截图）：
异环每个版本更新后，主世界按 F4 打开「活动」→ 左栏「限时 → 环期赠礼」有累计
签到 7 天送十连（1+1+2+1+1+1+3 = 10 颗红骰子）。版本更新后第 7 天开始领即可
（`open_delay_days=6`：开服当天算第 1 天，第 7 个自然日放行）。

本套件锁：
  [1] 实帧 OCR 快照矩阵：主世界 / 环期赠礼页 / 其他活动页签 / 获得物品浮层 / 商城首页 互斥
      （快照来自 2026-12-24 实机截图的 onnxocr v6 识别结果，已剔除账号 UID）
  [2] 卡片按钮解析（实帧）：已领取 4、可领取 3，顺序为上→下、左→右
  [3] HUD F4 图标 & 关闭 X 定位 & 左侧栏入口定位（含归一化）
  [4] 状态机正路径：主世界按 F4 → 切「环期赠礼」→ 连领 3 张（含晚到的「获得物品」浮层）→
      7/7 全「已领取」→ 点 X 关闭回主世界
  [5] 打开兜底：登录奖励浮层先关 / 第 2 次改点右上角 F4 图标
  [6] 边界与诚实失败：未领满 7 天（只领到 6/7）→ 返回 False 且不关闭活动页；左栏找不到入口 →
      False；浮层关不掉 → False；点击防护拦截 → False；按钮点击无变化 → 重试一次后 False；
      用户停止 → False
  [7] 版本延迟门控 `open_delay_days=6`：12-17 开服 → 12-17~12-22 顺延、12-23 起放行；
      普通版本商店（open_delay_days=0）行为不变；naive/aware 混比不丢顺延
  [8] 接线：动作白名单 / 执行规格（keyword-only）/ 版本周期注册表 / runner / meta 键 /
      GUI 开关列表
  [9] runner 端到端（临时 SQLite 库）：未满第 7 天顺延不写标记；第 7 天成功写标记；
      未领满返回 False 不写标记；同版本跳过

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_nte_version_signin_20261224.py -q
"""

import inspect
import logging
import sys
import tempfile
import unittest.mock as mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402
import game_auto.runtime.nte_version_signin as vs  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402

FAILURES = []
LOG = logging.getLogger("nte_signin_test")
LOG.addHandler(logging.NullHandler())

RECT = (0, 0, 1919, 1079)


def check(label, cond, detail=""):
    if cond:
        print(f"  PASS {label}")
    else:
        print(f"  FAIL {label} — {detail}")
        FAILURES.append(label)


def _res(frame):
    return [{"text": t, "confidence": c, "center": (x, y)} for t, c, x, y in frame]


# ── 实帧 OCR 快照（已剔除 UID）───────────────────────────────────────────
MAIN_WORLD = [
    ("F2", 1.0, 1439, 88), ("F4", 1.0, 1606, 88), ("ESC", 1.0, 1859, 89),
    ("浮游小姐10320号", 1.0, 1151, 459), ("Enter", 1.0, 100, 1011),
    ("70", 1.0, 786, 1014), ("17620/+20233", 0.932, 961, 1015),
]

EVENT_SIGNIN_4_3 = [
    ("活动", 1.0, 147, 59), ("X", 0.951, 1832, 61),
    ("环期赠礼", 0.999, 1703, 200), ("限时", 0.999, 136, 199),
    ("NEW", 1.0, 78, 249), ("环期赠礼", 1.0, 199, 281),
    ("34天7小时", 1.0, 1749, 275), ("签到领取奖励", 1.0, 1769, 339),
    ("「开市预演」", 0.967, 199, 380), ("昔日旧影", 0.998, 201, 582),
    ("已领取", 1.0, 1148, 642), ("已领取", 1.0, 1325, 642), ("已领取", 1.0, 1503, 642),
    ("已领取", 1.0, 1147, 920), ("可领取", 1.0, 1326, 919), ("可领取", 1.0, 1503, 919),
    ("可领取", 1.0, 1734, 903),
    ("异象竞逐", 0.996, 201, 681), ("活力焕能", 0.992, 200, 782),
]

EVENT_OTHER_TAB = [
    ("活动", 1.0, 147, 59), ("X", 0.951, 1832, 61),
    ("限时", 0.999, 136, 199), ("环期赠礼", 1.0, 199, 281),
    ("「开市预演」", 0.967, 199, 380), ("限时挑战", 0.99, 1500, 260),
    ("可领取", 1.0, 1400, 880),  # 别的活动页也有「可领取」，但右侧无环期赠礼/签到领取奖励
]

REWARD_POPUP = [
    ("获得物品", 1.0, 960, 260), ("质感骰子", 1.0, 960, 520),
    ("点击空白区域关闭", 1.0, 960, 860),
    # 模糊背景残留活动标题也必须被优先判为 reward
    ("活动", 0.7, 147, 59), ("环期赠礼", 0.6, 1703, 200),
]

# 2026-12-26 实机 #1052 月卡领奖浮层 OCR 快照（已剔除 UID）
MONTHLY_CARD_POPUP = [
    ("异晶开采凭证", 1.0, 956, 140), ("剩余天数：53天", 1.0, 957, 195),
    ("CETAIN", 0.86, 952, 710), ("ANOMALY HUNTERS GUILD", 0.99, 961, 928),
    ("点击领取今日奖励", 1.0, 961, 972),
    # 模糊背景残留活动标题也必须被优先判为 monthly_card
    ("活动", 0.6, 147, 59),
]

MONTHLY_CARD_FADE_IN = [
    ("晶开采凭证", 1.0, 986, 140), ("CPERMIT", 0.96, 1058, 302),
    ("ANOMALY HUNTERS GUILD", 0.99, 960, 928),
]

SHOP_MONTHLY_CARD_PAGE = [
    ("商城", 1.0, 148, 58), ("异晶开采凭证", 1.0, 956, 140),
    ("剩余天数：53天", 1.0, 957, 195), ("购买", 1.0, 1500, 900),
]

SHOP_HOME = [
    ("商城", 1.0, 148, 58), ("X", 0.983, 1832, 62),
    ("热销推荐", 1.0, 173, 217), ("集市兑换", 0.998, 175, 610),
    ("猎人交易所", 1.0, 186, 707), ("购买", 1.0, 657, 864),
]


def _make_signin_frame(claimed_count: int, claimable_count: int):
    slots = [
        (1148, 642), (1325, 642), (1503, 642),
        (1147, 920), (1326, 919), (1503, 919),
        (1734, 903),
    ]
    rows = [
        ("活动", 1.0, 147, 59), ("X", 0.951, 1832, 61),
        ("限时", 0.999, 136, 199), ("环期赠礼", 1.0, 199, 281),
        ("环期赠礼", 0.999, 1703, 200), ("签到领取奖励", 1.0, 1769, 339),
    ]
    idx = 0
    for _ in range(claimed_count):
        x, y = slots[idx]
        rows.append(("已领取", 1.0, x, y))
        idx += 1
    for _ in range(claimable_count):
        x, y = slots[idx]
        rows.append(("可领取", 1.0, x, y))
        idx += 1
    return _res(rows)


def _fake_clock():
    state = {"t": 1000.0}

    def fake_time():
        return state["t"]

    def fake_sleep(sec, stop_check=None):
        if stop_check is not None and stop_check():
            return False
        state["t"] += max(float(sec), 0.1)
        return True

    return fake_time, fake_sleep


def test_frame_matrix():
    print("[1] 实帧 OCR 快照矩阵")
    check("主世界 → 空", vs._classify_frame(_res(MAIN_WORLD), RECT) == "")
    check("环期赠礼页 → signin", vs._classify_frame(_res(EVENT_SIGNIN_4_3), RECT) == "signin")
    check("其他活动页签 → event（不误判 signin）", vs._classify_frame(_res(EVENT_OTHER_TAB), RECT) == "event")
    check("获得物品浮层 → reward（压过背景活动标题）", vs._classify_frame(_res(REWARD_POPUP), RECT) == "reward")
    check("月卡领奖浮层 → monthly_card（压过背景活动标题）",
          vs._classify_frame(_res(MONTHLY_CARD_POPUP), RECT) == "monthly_card")
    check("月卡淡入帧 → monthly_card",
          vs._classify_frame(_res(MONTHLY_CARD_FADE_IN), RECT) == "monthly_card")
    check("商城月卡购买页（无 CTA / 无页脚英文）→ 不误判 monthly_card",
          vs._classify_frame(_res(SHOP_MONTHLY_CARD_PAGE), RECT) == "")
    check("商城首页 → 空", vs._classify_frame(_res(SHOP_HOME), RECT) == "")
    with mock.patch.object(vs, "_rect_of", return_value=RECT):
        check("_is_event_page 在签到页为 True", vs._is_event_page(LOG, 1, _res(EVENT_SIGNIN_4_3)) is True)
        check("_is_event_page 在其他活动页为 True", vs._is_event_page(LOG, 1, _res(EVENT_OTHER_TAB)) is True)
        check("_is_signin_page 在其他活动页为 False", vs._is_signin_page(LOG, 1, _res(EVENT_OTHER_TAB)) is False)
        check("_is_signin_page 在浮层页为 False", vs._is_signin_page(LOG, 1, _res(REWARD_POPUP)) is False)
        check("_is_event_page 在月卡浮层为 False", vs._is_event_page(LOG, 1, _res(MONTHLY_CARD_POPUP)) is False)
        check("_is_event_page 在主世界为 False", vs._is_event_page(LOG, 1, _res(MAIN_WORLD)) is False)


def test_parsers():
    print("[2] 卡片按钮与元素定位")
    cards = vs._card_buttons(_res(EVENT_SIGNIN_4_3), RECT)
    check("已领取 4 张", len(cards["claimed"]) == 4, cards["claimed"])
    check("可领取 3 张", len(cards["claimable"]) == 3, cards["claimable"])
    check("可领取顺序：row2 第2张 → 第3张 → 7 DAY 大卡",
          [(r.x, r.y) for r in cards["claimable"]] == [(1326, 919), (1503, 919), (1734, 903)],
          [(r.x, r.y) for r in cards["claimable"]])

    # [3] HUD F4 / 关闭 X / 左侧栏
    print("[3] HUD F4 / 关闭 X / 左侧栏")
    f4_xy = vs._find_hud_f4_icon(_res(MAIN_WORLD), RECT)
    check("HUD F4 图标在文字上方", f4_xy is not None and f4_xy[0] == 1606 and f4_xy[1] < 88, f4_xy)
    close_xy = vs._find_close_button(_res(EVENT_SIGNIN_4_3), RECT)
    check("关闭 X 命中右上按钮", close_xy == (1832, 61), close_xy)
    close_fb = vs._find_close_button(_res(MAIN_WORLD), RECT)
    check("关闭 X 漏识回退实测比例", close_fb == (int(1919 * 0.955), int(1079 * 0.057)), close_fb)
    entry = vs._find_sidebar_text(_res(EVENT_OTHER_TAB), RECT, "环期赠礼")
    check("左侧栏命中环期赠礼", entry is not None and (entry.x, entry.y) == (199, 281), entry)
    check("右侧标题不会误当左栏入口",
          vs._find_sidebar_text(_res([("环期赠礼", 1.0, 1703, 200)]), RECT, "环期赠礼") is None)


def test_happy_path_with_late_popup():
    print("[4] 正路径：F4 → 切页签 → 连领 3 张（含晚到浮层）→ 关闭")
    fake_time, fake_sleep = _fake_clock()
    state = {"page": "main", "claimed": 4, "claimable": 3, "popup_after": 0, "events": []}

    def fake_ocr(_logger, _hwnd):
        if state["popup_after"] > 0:
            state["popup_after"] -= 1
            if state["popup_after"] == 0:
                return _res(REWARD_POPUP)
        if state["page"] == "main":
            return _res(MAIN_WORLD)
        if state["page"] == "event":
            return _res(EVENT_OTHER_TAB)
        return _make_signin_frame(state["claimed"], state["claimable"])

    def fake_f4(_hwnd):
        state["events"].append("f4")
        state["page"] = "event"

    def fake_click(_logger, _hwnd, point, what, _label=vs.DEFAULT_LABEL):
        state["events"].append(f"click:{what}")
        if what == "「环期赠礼」入口":
            state["page"] = "signin"
        elif what == "「可领取」" and state["claimable"] > 0:
            state["claimed"] += 1
            state["claimable"] -= 1
            # 模拟 12-20 教训：第 1 次领取后浮层延迟 2 帧才渲染
            if state["claimed"] == 5:
                state["popup_after"] = 2
        elif what == "活动页关闭「X」":
            state["page"] = "main"
        return True

    def fake_dismiss(_logger, _hwnd, _label):
        state["events"].append("dismiss_popup")
        return True

    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", side_effect=fake_ocr), \
            mock.patch.object(vs, "_press_f4", side_effect=fake_f4), \
            mock.patch.object(vs, "_click_point", side_effect=fake_click), \
            mock.patch.object(vs, "_dismiss_reward_popup", side_effect=fake_dismiss), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {}, scales=None, confidences=None)

    check("正路径返回 True", ok is True, msg)
    check("文案含 7/7 与本次新领 3 次", "7/7" in msg and "3" in msg, msg)
    check("按过 F4", "f4" in state["events"], state["events"])
    check("切过「环期赠礼」", "click:「环期赠礼」入口" in state["events"], state["events"])
    check("捕获并关掉了晚到的「获得物品」浮层", "dismiss_popup" in state["events"], state["events"])
    check("最后点了关闭 X 回主世界", state["page"] == "main" and state["events"][-1] == "click:活动页关闭「X」",
          state["events"])


def test_open_fallbacks():
    print("[5] 打开兜底：登录浮层先关 / 第 2 次改点右上角 F4 图标")
    fake_time, fake_sleep = _fake_clock()
    state = {"phase": "reward", "actions": []}

    def fake_ocr(_logger, _hwnd):
        if state["phase"] == "reward":
            return _res(REWARD_POPUP)
        if state["phase"] == "main":
            return _res(MAIN_WORLD)
        return _make_signin_frame(7, 0)

    def fake_dismiss(_logger, _hwnd, _label):
        state["actions"].append("dismiss")
        state["phase"] = "main"
        return True

    def fake_f4(_hwnd):
        state["actions"].append("f4_key")
        # 模拟第 1 次按键被吞，留在 main

    def fake_click(_logger, _hwnd, point, what, _label=vs.DEFAULT_LABEL):
        state["actions"].append(f"click:{what}")
        if what == "右上角 F4 图标":
            state["phase"] = "signin"
        elif what == "活动页关闭「X」":
            state["phase"] = "main"
        return True

    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", side_effect=fake_ocr), \
            mock.patch.object(vs, "_press_f4", side_effect=fake_f4), \
            mock.patch.object(vs, "_click_point", side_effect=fake_click), \
            mock.patch.object(vs, "_dismiss_reward_popup", side_effect=fake_dismiss), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {}, scales=None, confidences=None)

    check("兜底打开并确认已领满 7/7", ok is True and "7/7" in msg, msg)
    check("顺序：先关浮层 → 按键 F4 → 点 HUD F4 图标",
          state["actions"][:3] == ["dismiss", "f4_key", "click:右上角 F4 图标"], state["actions"])

    # 5b. 2026-12-26 #1052 实机复现：按 F4 等待期间弹出月卡领奖浮层（淡入帧→完整帧）→
    # 点「点击领取今日奖励」→ 再出「获得物品」浮层 → 关闭 → 不占用 F4 次数并重开活动页
    state2 = {"phase": "main", "f4_count": 0, "actions": [], "fade_once": True}

    def fake_ocr2(_logger, _hwnd):
        if state2["phase"] == "monthly_card":
            if state2["fade_once"]:
                state2["fade_once"] = False
                return _res(MONTHLY_CARD_FADE_IN)
            return _res(MONTHLY_CARD_POPUP)
        if state2["phase"] == "reward":
            return _res(REWARD_POPUP)
        if state2["phase"] == "main":
            return _res(MAIN_WORLD)
        return _make_signin_frame(7, 0)

    def fake_f4_2(_hwnd):
        state2["f4_count"] += 1
        state2["actions"].append(f"f4_{state2['f4_count']}")
        if state2["f4_count"] == 1:
            state2["phase"] = "monthly_card"
        else:
            state2["phase"] = "signin"

    def fake_click2(_logger, _hwnd, point, what, _label=vs.DEFAULT_LABEL):
        state2["actions"].append(f"click:{what}@{point}")
        if what == f"「{vs.MONTHLY_CARD_CTA_TEXT}」":
            state2["phase"] = "reward"
        elif what == "活动页关闭「X」":
            state2["phase"] = "main"
        return True

    def fake_dismiss2(_logger, _hwnd, _label):
        state2["actions"].append("dismiss_reward")
        state2["phase"] = "main"
        return True

    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", side_effect=fake_ocr2), \
            mock.patch.object(vs, "_press_f4", side_effect=fake_f4_2), \
            mock.patch.object(vs, "_click_point", side_effect=fake_click2), \
            mock.patch.object(vs, "_dismiss_reward_popup", side_effect=fake_dismiss2), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {}, scales=None, confidences=None)

    check("月卡浮层（淡入→完整→获得物品）关闭后成功进签到页", ok is True and "7/7" in msg, (ok, msg, state2["actions"]))
    check("点的是「点击领取今日奖励」OCR 坐标 (961, 972)",
          f"click:「{vs.MONTHLY_CARD_CTA_TEXT}」@(961, 972)" in state2["actions"], state2["actions"])
    check("随后关闭了「获得物品」浮层", "dismiss_reward" in state2["actions"], state2["actions"])
    check("月卡关掉后第 2 次重按 F4（未耗尽重试）", state2["f4_count"] == 2, state2["actions"])

    # 5c. 月卡领奖浮层点不动 / 被点击防护拦截 → 诚实失败
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_res(MONTHLY_CARD_POPUP)), \
            mock.patch.object(vs, "_click_point", return_value=False), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("月卡浮层点击失败返回 False", ok is False and "月卡" in msg, msg)


def test_failures_and_guards():
    print("[6] 边界与诚实失败")
    fake_time, fake_sleep = _fake_clock()

    # 6a. 未领满 7 天（只解锁了 6 天）→ False 且不关闭活动页
    closed = {"n": 0}
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_make_signin_frame(6, 0)), \
            mock.patch.object(vs, "_close_event_page", side_effect=lambda *a, **k: closed.__setitem__("n", 1)), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("6/7 未领满返回 False", ok is False and "6/7" in msg, msg)
    check("未领满不关闭活动页（保留取证现场）", closed["n"] == 0, closed)

    # 6b. 左栏找不到入口
    no_tab_event = _res([("活动", 1.0, 147, 59), ("限时", 0.999, 136, 199), ("昔日旧影", 0.99, 201, 582)])
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=no_tab_event), \
            mock.patch.object(vs, "_click_point", return_value=True), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("左栏缺「环期赠礼」返回 False", ok is False and "环期赠礼" in msg, msg)

    # 6c. 浮层关不掉
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_res(REWARD_POPUP)), \
            mock.patch.object(vs, "_dismiss_reward_popup", return_value=False), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("登录浮层关不掉返回 False", ok is False and "浮层" in msg, msg)

    # 6d. 点击防护拦截
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_make_signin_frame(6, 1)), \
            mock.patch.object(vs, "_click_point", return_value=False), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("点击防护拦截返回 False", ok is False and "点击防护" in msg, msg)

    # 6e. 点击「可领取」无变化 → 重试一次后失败
    clicks = {"n": 0}
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_make_signin_frame(6, 1)), \
            mock.patch.object(vs, "_click_point", side_effect=lambda *a, **k: clicks.__setitem__("n", clicks["n"] + 1) or True), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("状态无变化重试一次后返回 False", ok is False and clicks["n"] == 2 and "未变化" in msg, (ok, clicks, msg))

    # 6f. 用户停止
    ok, msg = vs.claim_version_signin(LOG, 1234, {}, stop_check=lambda: True)
    check("用户停止立即返回 False", ok is False and "停止" in msg, msg)


def test_open_delay_days():
    print("[7] open_delay_days 延迟门控")
    info = {"version": "1.6", "open_at": "2026-12-17T11:00:00+08:00"}
    tz = timezone(timedelta(hours=8))

    check("delay=0 开服后 10 分钟即放行",
          btr._version_shop_open(info, now=datetime(2026, 12, 17, 11, 10, tzinfo=tz), open_delay_days=0) is True)
    check("delay=6 开服当天（第 1 天）顺延",
          btr._version_shop_open(info, now=datetime(2026, 12, 17, 20, 0, tzinfo=tz), open_delay_days=6) is False)
    check("delay=6 第 6 天（12-22）仍顺延",
          btr._version_shop_open(info, now=datetime(2026, 12, 22, 23, 59, tzinfo=tz), open_delay_days=6) is False)
    check("delay=6 第 7 天（12-23 早晨批次）放行",
          btr._version_shop_open(info, now=datetime(2026, 12, 23, 8, 0, tzinfo=tz), open_delay_days=6) is True)
    check("delay=6 第 8 天（12-24）放行",
          btr._version_shop_open(info, now=datetime(2026, 12, 24, 22, 25, tzinfo=tz), open_delay_days=6) is True)
    check("naive/aware 混比不丢顺延语义",
          btr._version_shop_open(info, now=datetime(2026, 12, 20, 12, 0), open_delay_days=6) is False)


def test_wiring_and_runner():
    print("[8] 接线")
    import game_auto.runtime.foreground_flow_runner as ffr

    check("动作在内建白名单", "nte_version_signin" in schema.BUILTIN_ACTIONS)
    spec = ffr._STEP_ACTION_SPECS.get("nte_version_signin")
    check("执行规格指向 nte_version_signin.claim_version_signin",
          spec is not None and spec.module == ".nte_version_signin" and spec.target == "claim_version_signin", spec)
    params = inspect.signature(vs.claim_version_signin).parameters
    check("scales/confidences/stop_check 为 keyword-only",
          all(params[n].kind is inspect.Parameter.KEYWORD_ONLY for n in ("scales", "confidences", "stop_check")))
    check("注册表包含 NTE_VERSION_SIGNIN",
          ("NTE_VERSION_SIGNIN", "异环版本七日签到") in tbr._EXTRA_VERSION_CYCLE_FLOWS.get("NevernessToEverness", ()))
    check("runner 映射指向新入口",
          tbr._EXTRA_VERSION_CYCLE_RUNNERS.get("NTE_VERSION_SIGNIN") is btr.run_nte_version_signin_background)
    rows = [r for r in tbr.iter_periodic_flows() if r["flow_key"] == "NTE_VERSION_SIGNIN"]
    check("GUI 周期开关列表收录",
          rows == [{"flow_key": "NTE_VERSION_SIGNIN", "label": "异环版本七日签到", "cycle": "版本", "game": "异环"}], rows)

    print("[9] runner 端到端（临时库）")
    import game_auto.settings.paths as paths_mod
    import game_auto.storage.workflow_db as wdb

    info = {"version": "1.6", "open_at": "2026-12-17T11:00:00+08:00"}
    temp_root = PROJECT_ROOT / ".temp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(temp_root)) as td:
        db_path = Path(td) / "workflow.sqlite3"
        calls = {"n": 0}

        def _run_case(now_dt, flow_ret):
            calls["n"] = 0

            def fake_run_flow(*a, **k):
                calls["n"] += 1
                return flow_ret

            with mock.patch.object(btr, "run_flow", side_effect=fake_run_flow), \
                    mock.patch.object(paths_mod, "WORKFLOW_DB_PATH", db_path):
                ok, msg = btr._run_version_cycle_flow(
                    LOG, "NTE_VERSION_SIGNIN", "异环版本七日签到",
                    update_info=info, now=now_dt,
                    app_key="NevernessToEverness", open_delay_days=6,
                )
            stored = wdb.WorkflowDB(str(db_path)).get_task_meta("version_cycle:NTE_VERSION_SIGNIN")
            return ok, msg, stored, calls["n"]

        ok, msg, stored, n = _run_case(datetime(2026, 12, 22, 10, 0), (True, "ok"))
        check("第 6 天顺延且不调 run_flow、不写标记", ok is True and "第 7 天" in msg and n == 0 and stored is None,
              (ok, msg, n, stored))
        ok, msg, stored, n = _run_case(datetime(2026, 12, 23, 10, 0), (False, "未领满 6/7"))
        check("第 7 天未领满不写标记", ok is False and n == 1 and stored is None, (ok, msg, n, stored))
        ok, msg, stored, n = _run_case(datetime(2026, 12, 24, 10, 0), (True, "已领满 7/7"))
        check("第 8 天领满写版本标记", ok is True and n == 1 and stored == "1.6|2026-12-24", (ok, msg, n, stored))
        ok, msg, stored, n = _run_case(datetime(2026, 12, 25, 10, 0), (True, "ok"))
        check("同版本已领满则跳过", ok is True and n == 0 and "1.6" in msg, (ok, msg, n))

    # 验证 run_nte_version_signin_background 透传 open_delay_days=6 与正确 app_key
    captured = {}

    def fake_cycle(logger, flow_key, label, **kwargs):
        captured.update({"flow_key": flow_key, "label": label, **kwargs})
        return True, "ok"

    with mock.patch.object(btr, "_run_version_cycle_flow", side_effect=fake_cycle):
        btr.run_nte_version_signin_background(LOG)
    check("run_nte_version_signin_background 透传参数",
          captured.get("flow_key") == "NTE_VERSION_SIGNIN"
          and captured.get("app_key") == "NevernessToEverness"
          and captured.get("open_delay_days") == 6, captured)


def main():
    test_frame_matrix()
    test_parsers()
    test_happy_path_with_late_popup()
    test_open_fallbacks()
    test_failures_and_guards()
    test_open_delay_days()
    test_wiring_and_runner()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
