# -*- coding: utf-8 -*-
"""回归：崩铁「F1 旅情事记 → 巡星之礼」版本七日签到（2026-12-24）。

背景（2026-12-24 用户需求 + 2 张实机截图）：
崩铁每个版本更新后，主世界按 F1 打开「旅情事记 / 活动札记」→ 左栏「巡星之礼」
有累计签到 7 天送十连活动。版本更新后第 7 天开始领即可（`open_delay_days=6`：
开服当天算第 1 天，第 7 个自然日放行）。

本套件锁：
  [1] 实帧 OCR 快照矩阵：主世界 / 巡星之礼页（2 领取 + 5 待签到）/ 7/7 已领取 /
      其他活动札记页签 / 获得物品浮层 / 商店页 互斥（快照来自 2026-12-24 实机
      截图的 ppocrv6 识别结果，已剔除账号 UID）
  [2] 卡片按钮解析（实帧）：领取 2、待签到 5、已领取 0，顺序为上→下、左→右
  [3] 关闭 × 定位（OCR 优先 + 1919x1079 实测比例回退）& 左侧栏入口定位
  [4] 状态机正路径：主世界按 F1 → 切「巡星之礼」→ 连领 2 张（含晚到「获得物品」
      浮层）→ 7/7 全「已领取」→ 点 × 关闭回主世界
  [5] 打开兜底：登录奖励浮层先关 / 非主世界先按 ESC 再按 F1
  [6] 边界与诚实失败：仍有「待签到」（2/7）→ False 且不关闭旅情事记；6/7 未领满 →
      False；左栏找不到入口但帧太薄 → False；浮层关不掉 → False；点击防护拦截 →
      False；点击「领取」无变化 → 重试一次后 False；用户停止 → False
  [7] 版本延迟门控 `open_delay_days=6`：4.8 于 12-23 开服 → 12-23~12-28 顺延、
      12-29 起放行
  [8] 接线：动作白名单 / 执行规格（keyword-only）/ 版本周期注册表 / runner /
      GUI 周期开关列表
  [9] runner 端到端（临时 SQLite 库）：未满第 7 天顺延不写标记；第 7 天未领满
      不写标记；领满写标记；同版本跳过
  [10] 实图参考帧主界面模板分离度（文件存在才测，缺文件 SKIP）
  [11] 入口缺失分支（2026-12-29 实帧：领满七天后卡片退场）——正样本 12-29 帧、
      负样本（签到页/浮层/主世界/薄帧/左栏仍挂着入口）、端到端「视为完成 + 取证
      一次 + 关页面 + 不点领取」，以及「首帧缺失但第二帧回到签到页」不当完成

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_hsr_version_signin_20261224.py -q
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
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from isolate_periodic_switches import install as _install_periodic_switches  # noqa: E402
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
_install_periodic_switches()
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402
import game_auto.runtime.hsr_version_signin as vs  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402

FAILURES = []
LOG = logging.getLogger("hsr_signin_test")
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
    ("朝露公馆", 1.0, 99, 26), ("43ms", 1.0, 1844, 94),
    ("状态效果", 1.0, 1813, 242), ("另一个，同一个", 0.999, 144, 292),
    ("和大家聊聊接下来的行程", 1.0, 192, 330),
    ("请前往星穹列车-观景车厢", 0.999, 232, 368),
    ("货币战争", 1.0, 1264, 612), ("Enter", 1.0, 115, 976),
]

EVENT_SIGNIN_2_5 = [
    ("旅情事记", 1.0, 141, 49), ("活动札记", 0.999, 153, 77),
    ("奖励进度：", 0.999, 455, 66), ("0%", 0.859, 525, 67),
    ("活动说明", 1.0, 1784, 140), ("巡星之礼", 1.0, 1727, 196),
    ("巡星之礼", 1.0, 101, 252), ("37天5小时", 0.954, 1767, 253),
    ("开拓任务", 1.0, 102, 347), ("第1天", 1.0, 1051, 417),
    ("第2天", 1.0, 1216, 415), ("第3天", 1.0, 1382, 416),
    ("相乐园游梦记", 1.0, 142, 443), ("第7天", 1.0, 1586, 448),
    ("领取", 1.0, 1062, 597), ("领取", 1.0, 1228, 596),
    ("待签到", 1.0, 1380, 597),
    ("锋芒崭露", 0.999, 101, 636),
    ("第4天", 1.0, 1051, 657), ("第5天", 1.0, 1216, 657), ("第6天", 1.0, 1380, 657),
    ("异相仲裁", 0.999, 101, 732), ("货币战争·入画奇航", 0.998, 146, 828),
    ("待签到", 1.0, 1050, 839), ("待签到", 1.0, 1216, 839),
    ("待签到", 1.0, 1381, 839), ("待签到", 1.0, 1584, 839),
    ("差分宇宙·乐园漫记", 0.996, 145, 924),
]

EVENT_OTHER_TAB = [
    ("旅情事记", 1.0, 141, 49), ("活动札记", 0.999, 153, 77),
    ("奖励进度：", 0.999, 455, 66), ("巡星之礼", 1.0, 101, 252),
    ("开拓任务", 1.0, 102, 347), ("限时活动", 0.99, 1500, 220),
    ("领取", 1.0, 1400, 760),  # 其他页签也有「领取」，但右侧无「巡星之礼」标题
]

REWARD_POPUP = [
    ("获得物品", 1.0, 960, 260), ("星轨专票", 1.0, 960, 520),
    ("点击空白处关闭", 1.0, 960, 860),
    # 模糊背景残留标题也必须被优先判为 reward
    ("旅情事记", 0.7, 141, 49), ("巡星之礼", 0.6, 1727, 196),
]

SHOP_HOME = [
    ("商店", 1.0, 148, 58), ("常驻商店", 0.99, 455, 72),
    ("兑换商店", 0.998, 175, 420), ("戏言成真", 1.0, 1160, 169),
]

# 2026-12-29 实帧（flow_failures #1109 / #1115 的 ocr_texts，已剔除 UID）：
# 领满七天后「巡星之礼」整个从「活动札记」左栏退场，整列上移一格——开拓任务顶到
# 原「巡星之礼」的 (106,251)，右栏内容是「开拓任务」详情，卡片区无任何状态按钮。
EVENT_AFTER_SIGNIN_GONE = [
    ("旅情事记", 1.0, 140, 51), ("活动札记", 1.0, 151, 74),
    ("奖励进度：", 1.0, 450, 66), ("24%", 1.0, 520, 66),
    ("第五幕·第九节", 0.97, 1752, 189), ("来自胶卷的旅客", 1.0, 1641, 231),
    ("开拓任务", 1.0, 106, 251), ("开拓任务开启", 1.0, 1738, 292),
    ("相乐园游梦记", 1.0, 140, 345),
    ("终末幻影再度到访，命运的胁迫如影随形。异象深处，", 1.0, 1583, 340),
    ("另一片银河的旅者正期盼着你的到来...", 1.0, 1515, 366),
    ("列车贪吃派对（测试版）", 1.0, 136, 444), ("锋芒崭露", 1.0, 100, 540),
    ("末日幻影", 1.0, 100, 634), ("货币战争·入画奇航", 0.99, 146, 731),
    ("差分宇宙·乐园漫记", 0.98, 144, 827),
    ("可提前解锁", 1.0, 1443, 918), ("立即解锁", 1.0, 1671, 980),
]


def _make_signin_frame(claimed_count: int, claimable_count: int, pending_count: int = 0):
    slots = [
        (1062, 597), (1228, 596), (1380, 597),
        (1050, 839), (1216, 839), (1381, 839),
        (1584, 839),
    ]
    rows = [
        ("旅情事记", 1.0, 141, 49), ("活动札记", 0.999, 153, 77),
        ("奖励进度：", 0.999, 455, 66),
        ("巡星之礼", 1.0, 101, 252), ("巡星之礼", 1.0, 1727, 196),
        ("活动说明", 1.0, 1784, 140),
    ]
    idx = 0
    for _ in range(claimed_count):
        x, y = slots[idx]
        rows.append(("已领取", 1.0, x, y))
        idx += 1
    for _ in range(claimable_count):
        x, y = slots[idx]
        rows.append(("领取", 1.0, x, y))
        idx += 1
    for _ in range(pending_count):
        x, y = slots[idx]
        rows.append(("待签到", 1.0, x, y))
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
    check("巡星之礼页(2领+5待) → signin", vs._classify_frame(_res(EVENT_SIGNIN_2_5), RECT) == "signin")
    check("巡星之礼页(7/7已领) → signin", vs._classify_frame(_make_signin_frame(7, 0, 0), RECT) == "signin")
    check("其他活动札记页签 → event（不误判 signin）", vs._classify_frame(_res(EVENT_OTHER_TAB), RECT) == "event")
    check("获得物品浮层 → reward（压过背景标题）", vs._classify_frame(_res(REWARD_POPUP), RECT) == "reward")
    check("商店首页 → 空", vs._classify_frame(_res(SHOP_HOME), RECT) == "")
    with mock.patch.object(vs, "_rect_of", return_value=RECT):
        check("_is_event_page 在签到页为 True", vs._is_event_page(LOG, 1, _res(EVENT_SIGNIN_2_5)) is True)
        check("_is_event_page 在其他活动页为 True", vs._is_event_page(LOG, 1, _res(EVENT_OTHER_TAB)) is True)
        check("_is_signin_page 在其他活动页为 False", vs._is_signin_page(LOG, 1, _res(EVENT_OTHER_TAB)) is False)
        check("_is_signin_page 在浮层页为 False", vs._is_signin_page(LOG, 1, _res(REWARD_POPUP)) is False)
        check("_is_event_page 在主世界为 False", vs._is_event_page(LOG, 1, _res(MAIN_WORLD)) is False)


def test_parsers():
    print("[2] 卡片按钮解析与元素定位")
    cards = vs._card_buttons(_res(EVENT_SIGNIN_2_5), RECT)
    check("领取 2 张", len(cards["claimable"]) == 2, cards["claimable"])
    check("待签到 5 张", len(cards["pending"]) == 5, cards["pending"])
    check("已领取 0 张", len(cards["claimed"]) == 0, cards["claimed"])
    check("领取顺序：第1天 → 第2天",
          [(r.x, r.y) for r in cards["claimable"]] == [(1062, 597), (1228, 596)],
          [(r.x, r.y) for r in cards["claimable"]])
    check("待签到顺序：row1 第3天 → row2 第4~7天",
          [(r.x, r.y) for r in cards["pending"]]
          == [(1380, 597), (1050, 839), (1216, 839), (1381, 839), (1584, 839)],
          [(r.x, r.y) for r in cards["pending"]])

    print("[3] 关闭 × / 左侧栏")
    close_fb = vs._find_close_button(_res(EVENT_SIGNIN_2_5), RECT)
    check("关闭 × 漏识回退 1919x1079 实测比例",
          close_fb == (int(1919 * 0.970), int(1079 * 0.061)), close_fb)
    close_ocr = vs._find_close_button(_res([("×", 0.96, 1860, 65)]), RECT)
    check("关闭 × 命中右上 OCR 字符", close_ocr == (1860, 65), close_ocr)
    entry = vs._find_sidebar_text(_res(EVENT_OTHER_TAB), RECT, "巡星之礼")
    check("左侧栏命中巡星之礼", entry is not None and (entry.x, entry.y) == (101, 252), entry)
    check("右侧标题不会误当左栏入口",
          vs._find_sidebar_text(_res([("巡星之礼", 1.0, 1727, 196)]), RECT, "巡星之礼") is None)


def test_happy_path_with_late_popup():
    print("[4] 正路径：F1 → 切页签 → 连领 2 张（含晚到浮层）→ 7/7 关闭")
    fake_time, fake_sleep = _fake_clock()
    state = {"page": "main", "claimed": 5, "claimable": 2, "popup_after": 0, "events": []}

    def fake_ocr(_logger, _hwnd):
        if state["popup_after"] > 0:
            state["popup_after"] -= 1
            if state["popup_after"] == 0:
                return _res(REWARD_POPUP)
        if state["page"] == "main":
            return _res(MAIN_WORLD)
        if state["page"] == "event":
            return _res(EVENT_OTHER_TAB)
        return _make_signin_frame(state["claimed"], state["claimable"], 0)

    def fake_f1(_hwnd):
        state["events"].append("f1")
        state["page"] = "event"

    def fake_click(_logger, _hwnd, point, what, _label=vs.DEFAULT_LABEL):
        state["events"].append(f"click:{what}")
        if what == "「巡星之礼」入口":
            state["page"] = "signin"
        elif what == "「领取」" and state["claimable"] > 0:
            state["claimed"] += 1
            state["claimable"] -= 1
            if state["claimed"] == 6:
                state["popup_after"] = 2
        elif what == "旅情事记关闭「×」":
            state["page"] = "main"
        return True

    def fake_dismiss(_logger, _hwnd, _label, _stop_check=None):
        state["events"].append("dismiss_popup")
        return True

    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", side_effect=fake_ocr), \
            mock.patch.object(vs, "_press_f1", side_effect=fake_f1), \
            mock.patch.object(vs, "_click_point", side_effect=fake_click), \
            mock.patch.object(vs, "_dismiss_reward_popup", side_effect=fake_dismiss), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {}, scales=None, confidences=None)

    check("正路径返回 True", ok is True, msg)
    check("文案含 7/7 与本次新领 2 次", "7/7" in msg and "2" in msg, msg)
    check("按过 F1", "f1" in state["events"], state["events"])
    check("切过「巡星之礼」", "click:「巡星之礼」入口" in state["events"], state["events"])
    check("捕获并关掉了晚到的「获得物品」浮层", "dismiss_popup" in state["events"], state["events"])
    check("最后点了关闭 × 回主世界",
          state["page"] == "main" and state["events"][-1] == "click:旅情事记关闭「×」",
          state["events"])


def test_open_fallbacks():
    print("[5] 打开兜底：登录浮层先关 / 非主世界先 ESC 再 F1")
    fake_time, fake_sleep = _fake_clock()
    state = {"phase": "reward", "actions": []}

    def fake_ocr(_logger, _hwnd):
        if state["phase"] == "reward":
            return _res(REWARD_POPUP)
        if state["phase"] == "shop":
            return _res(SHOP_HOME)
        return _make_signin_frame(7, 0, 0)

    def fake_dismiss(_logger, _hwnd, _label, _stop_check=None):
        state["actions"].append("dismiss")
        state["phase"] = "shop"
        return True

    def fake_esc(_hwnd):
        state["actions"].append("esc")

    def fake_f1(_hwnd):
        state["actions"].append("f1")
        if "esc" in state["actions"]:
            state["phase"] = "signin"

    def fake_click(_logger, _hwnd, point, what, _label=vs.DEFAULT_LABEL):
        state["actions"].append(f"click:{what}")
        if what == "旅情事记关闭「×」":
            state["phase"] = "main"
        return True

    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", side_effect=fake_ocr), \
            mock.patch.object(vs, "_is_main_world", return_value=False), \
            mock.patch.object(vs, "_press_escape", side_effect=fake_esc), \
            mock.patch.object(vs, "_press_f1", side_effect=fake_f1), \
            mock.patch.object(vs, "_click_point", side_effect=fake_click), \
            mock.patch.object(vs, "_dismiss_reward_popup", side_effect=fake_dismiss), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {}, scales=None, confidences=None)

    check("兜底打开并确认已领满 7/7", ok is True and "7/7" in msg, msg)
    check("顺序：先关浮层 → F1 → ESC → F1",
          state["actions"][:4] == ["dismiss", "f1", "esc", "f1"], state["actions"])


def test_failures_and_guards():
    print("[6] 边界与诚实失败")
    fake_time, fake_sleep = _fake_clock()

    # 6a. 仍有待签到（已领 2 + 待签到 5）→ False 且不关闭旅情事记
    closed = {"n": 0}
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_make_signin_frame(2, 0, 5)), \
            mock.patch.object(vs, "_close_event_page", side_effect=lambda *a, **k: closed.__setitem__("n", 1)), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("仍有 5 天待签到返回 False", ok is False and "5 天待签到" in msg and "2/7" in msg, msg)
    check("未领满不关闭旅情事记（保留取证现场）", closed["n"] == 0, closed)

    # 6b. 无待签到但已领取只有 6/7（防 OCR 漏识误判完成）
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_make_signin_frame(6, 0, 0)), \
            mock.patch.object(vs, "_close_event_page", side_effect=lambda *a, **k: closed.__setitem__("n", 1)), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("6/7 未领满返回 False", ok is False and "6/7" in msg, msg)

    # 6c. 左栏找不到入口，但帧太薄（左栏只读出 1 条）→ 不认「入口缺失」，诚实失败
    no_tab_event = _res([("旅情事记", 1.0, 141, 49), ("活动札记", 0.999, 153, 77), ("开拓任务", 1.0, 102, 347)])
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=no_tab_event), \
            mock.patch.object(vs, "_click_point", return_value=True), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("左栏缺「巡星之礼」且帧太薄返回 False", ok is False and "巡星之礼" in msg, msg)
    check("帧太薄不当成「已领满下架」", "视为完成" not in msg, msg)

    # 6d. 浮层关不掉
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_res(REWARD_POPUP)), \
            mock.patch.object(vs, "_dismiss_reward_popup", return_value=False), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("登录浮层关不掉返回 False", ok is False and "浮层" in msg, msg)

    # 6e. 点击防护拦截
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_make_signin_frame(6, 1, 0)), \
            mock.patch.object(vs, "_click_point", return_value=False), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("点击防护拦截返回 False", ok is False and "点击防护" in msg, msg)

    # 6f. 点击「领取」无变化 → 重试一次后失败
    clicks = {"n": 0}
    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", return_value=_make_signin_frame(6, 1, 0)), \
            mock.patch.object(
                vs, "_click_point",
                side_effect=lambda *a, **k: clicks.__setitem__("n", clicks["n"] + 1) or True,
            ), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("状态无变化重试一次后返回 False", ok is False and clicks["n"] == 2 and "未变化" in msg, (ok, clicks, msg))

    # 6g. 用户停止
    ok, msg = vs.claim_version_signin(LOG, 1234, {}, stop_check=lambda: True)
    check("用户停止立即返回 False", ok is False and "停止" in msg, msg)


def test_entry_absent_branch():
    print("[11] 入口缺失分支（2026-12-29 实帧：领满七天后卡片退场）")
    frame = _res(EVENT_AFTER_SIGNIN_GONE)
    check("12-29 实帧仍判旅情事记页 → event", vs._classify_frame(frame, RECT) == "event")
    check("12-29 实帧判入口缺失", vs._signin_entry_absent(frame, RECT) is True)

    thin = _res([("旅情事记", 1.0, 141, 49), ("活动札记", 0.999, 153, 77),
                 ("开拓任务", 1.0, 102, 347)])
    check("薄帧（左栏只读出 1 条）不判缺失", vs._signin_entry_absent(thin, RECT) is False)
    check("左栏仍挂「巡星之礼」不判缺失",
          vs._signin_entry_absent(_res(EVENT_OTHER_TAB), RECT) is False)
    check("签到页（有卡片状态）不判缺失",
          vs._signin_entry_absent(_res(EVENT_SIGNIN_2_5), RECT) is False)
    check("「获得物品」浮层不判缺失",
          vs._signin_entry_absent(_res(REWARD_POPUP), RECT) is False)
    check("主世界不判缺失", vs._signin_entry_absent(_res(MAIN_WORLD), RECT) is False)
    no_cards = [row for row in EVENT_AFTER_SIGNIN_GONE] + [("待签到", 1.0, 1050, 839)]
    check("卡片区还有状态按钮时不判缺失（退回切页签流程）",
          vs._signin_entry_absent(_res(no_cards), RECT) is False)

    # 端到端：08:38 那种帧 → 视为完成、取证一次、关页面、从不点「领取」
    fake_time, fake_sleep = _fake_clock()
    state = {"page": "event", "events": []}
    evidence = []

    def fake_ocr(_logger, _hwnd):
        return _res(MAIN_WORLD) if state["page"] == "main" else frame

    def fake_click(_logger, _hwnd, point, what, _label=vs.DEFAULT_LABEL):
        state["events"].append(f"click:{what}")
        if what == "旅情事记关闭「×」":
            state["page"] = "main"
        return True

    def fake_capture(_logger, _hwnd, **kwargs):
        evidence.append(kwargs.get("stage"))
        return None

    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", side_effect=fake_ocr), \
            mock.patch.object(vs, "_click_point", side_effect=fake_click), \
            mock.patch.object(vs, "capture_shop_evidence", side_effect=fake_capture), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {}, scales=None, confidences=None)

    check("入口缺失返回 True（让门控写版本标记）", ok is True, msg)
    check("文案写明视为完成", "视为完成" in msg and "巡星之礼" in msg, msg)
    check("只取证一次，且标记为「入口缺失」", evidence == ["入口缺失"], evidence)
    check("收尾关掉旅情事记回主世界", state["page"] == "main", state)
    check("没有误点任何「领取」",
          not any("领取" in e for e in state["events"]), state["events"])

    # 反例：首帧像「缺失」但第二帧回到签到页 → 不认，按原有失败口径返回
    seq = {"n": 0}

    def flaky_ocr(_logger, _hwnd):
        seq["n"] += 1
        return frame if seq["n"] == 1 else _res(EVENT_SIGNIN_2_5)

    with mock.patch.object(vs, "_rect_of", return_value=RECT), \
            mock.patch.object(vs, "_ocr", side_effect=flaky_ocr), \
            mock.patch.object(vs, "_click_point", return_value=True), \
            mock.patch.object(vs, "capture_shop_evidence"), \
            mock.patch.object(vs, "_sleep", side_effect=fake_sleep), \
            mock.patch.object(vs.time, "time", side_effect=fake_time):
        ok, msg = vs.claim_version_signin(LOG, 1234, {})
    check("首帧巧合不当完成（第二帧不是缺失即让路）",
          ok is False and "视为完成" not in msg, (ok, msg))

    ok, msg = vs.claim_version_signin(LOG, 1234, {}, stop_check=lambda: True)
    check("入口缺失支路也尊重用户停止", ok is False and "停止" in msg, msg)


def test_open_delay_days():
    print("[7] open_delay_days 延迟门控（崩铁 4.8：12-23 开服）")
    info = {"version": "4.8", "open_at": "2026-12-23T11:00:00+08:00"}
    tz = timezone(timedelta(hours=8))

    check("delay=6 开服当天（第 1 天）顺延",
          btr._version_shop_open(info, now=datetime(2026, 12, 23, 20, 0, tzinfo=tz), open_delay_days=6) is False)
    check("delay=6 第 6 天（12-28）仍顺延",
          btr._version_shop_open(info, now=datetime(2026, 12, 28, 23, 59, tzinfo=tz), open_delay_days=6) is False)
    check("delay=6 第 7 天（12-29 早晨批次）放行",
          btr._version_shop_open(info, now=datetime(2026, 12, 29, 8, 0, tzinfo=tz), open_delay_days=6) is True)
    check("delay=6 第 8 天（12-30）放行",
          btr._version_shop_open(info, now=datetime(2026, 12, 30, 12, 0, tzinfo=tz), open_delay_days=6) is True)


def test_wiring_and_runner():
    print("[8] 接线")
    import game_auto.runtime.foreground_flow_runner as ffr

    check("动作在内建白名单", "hsr_version_signin" in schema.BUILTIN_ACTIONS)
    spec = ffr._STEP_ACTION_SPECS.get("hsr_version_signin")
    check("执行规格指向 hsr_version_signin.claim_version_signin",
          spec is not None and spec.module == ".hsr_version_signin" and spec.target == "claim_version_signin", spec)
    params = inspect.signature(vs.claim_version_signin).parameters
    check("scales/confidences/stop_check 为 keyword-only",
          all(params[n].kind is inspect.Parameter.KEYWORD_ONLY for n in ("scales", "confidences", "stop_check")))
    check("注册表包含 HSR_VERSION_SIGNIN",
          ("HSR_VERSION_SIGNIN", "崩铁版本七日签到") in tbr._EXTRA_VERSION_CYCLE_FLOWS.get("HonkaiStarRail", ()))
    check("runner 映射指向新入口",
          tbr._EXTRA_VERSION_CYCLE_RUNNERS.get("HSR_VERSION_SIGNIN") is btr.run_hsr_version_signin_background)
    rows = [r for r in tbr.iter_periodic_flows() if r["flow_key"] == "HSR_VERSION_SIGNIN"]
    check("GUI 周期开关列表收录",
          rows == [{"flow_key": "HSR_VERSION_SIGNIN", "label": "崩铁版本七日签到", "cycle": "版本", "game": "崩坏：星穹铁道"}], rows)

    print("[9] runner 端到端（临时库）")
    import game_auto.settings.paths as paths_mod
    import game_auto.storage.workflow_db as wdb

    info = {"version": "4.8", "open_at": "2026-12-23T11:00:00+08:00"}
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
                    LOG, "HSR_VERSION_SIGNIN", "崩铁版本七日签到",
                    update_info=info, now=now_dt,
                    app_key="HonkaiStarRail", open_delay_days=6,
                )
            stored = wdb.WorkflowDB(str(db_path)).get_task_meta("version_cycle:HSR_VERSION_SIGNIN")
            return ok, msg, stored, calls["n"]

        ok, msg, stored, n = _run_case(datetime(2026, 12, 28, 10, 0), (True, "ok"))
        check("第 6 天顺延且不调 run_flow、不写标记",
              ok is True and "第 7 天" in msg and n == 0 and stored is None, (ok, msg, n, stored))
        ok, msg, stored, n = _run_case(datetime(2026, 12, 29, 10, 0), (False, "仍有 1 天待签到"))
        check("第 7 天未领满不写标记",
              ok is False and n == 1 and stored is None, (ok, msg, n, stored))
        ok, msg, stored, n = _run_case(datetime(2026, 12, 30, 10, 0), (True, "已领满 7/7"))
        check("第 8 天领满写版本标记",
              ok is True and n == 1 and stored == "4.8|2026-12-30", (ok, msg, n, stored))
        ok, msg, stored, n = _run_case(datetime(2026, 12, 31, 10, 0), (True, "ok"))
        check("同版本已领满则跳过", ok is True and n == 0 and "4.8" in msg, (ok, msg, n))

    captured = {}

    def fake_cycle(logger, flow_key, label, **kwargs):
        captured.update({"flow_key": flow_key, "label": label, **kwargs})
        return True, "ok"

    with mock.patch.object(btr, "_run_version_cycle_flow", side_effect=fake_cycle):
        btr.run_hsr_version_signin_background(LOG)
    check("run_hsr_version_signin_background 透传参数",
          captured.get("flow_key") == "HSR_VERSION_SIGNIN"
          and captured.get("app_key") == "HonkaiStarRail"
          and captured.get("open_delay_days") == 6, captured)


def test_real_template_separation():
    print("[10] 实图参考帧主界面模板分离度")
    ref_main = PROJECT_ROOT / "data" / "artifacts" / "ref_hsr_main_20261224.png"
    ref_signin = PROJECT_ROOT / "data" / "artifacts" / "ref_hsr_version_signin_20261224.png"
    tpl_path = Path(vs.MAIN_TEMPLATE)
    if not (ref_main.is_file() and ref_signin.is_file() and tpl_path.is_file()):
        print("  SKIP 缺少参考图或模板文件")
        return
    import cv2
    import numpy as np

    tpl = cv2.imdecode(np.fromfile(str(tpl_path), dtype=np.uint8), cv2.IMREAD_COLOR)
    main_img = cv2.imdecode(np.fromfile(str(ref_main), dtype=np.uint8), cv2.IMREAD_COLOR)
    signin_img = cv2.imdecode(np.fromfile(str(ref_signin), dtype=np.uint8), cv2.IMREAD_COLOR)
    main_score = float(cv2.minMaxLoc(cv2.matchTemplate(main_img, tpl, cv2.TM_CCOEFF_NORMED))[1])
    signin_score = float(cv2.minMaxLoc(cv2.matchTemplate(signin_img, tpl, cv2.TM_CCOEFF_NORMED))[1])
    check("主世界命中崩铁-主界面模板 ≥0.9", main_score >= 0.9, f"{main_score:.4f}")
    check("巡星之礼页不命中崩铁-主界面模板 ≤0.6", signin_score <= 0.6, f"{signin_score:.4f}")


def main():
    test_frame_matrix()
    test_parsers()
    test_happy_path_with_late_popup()
    test_open_fallbacks()
    test_failures_and_guards()
    test_entry_absent_branch()
    test_open_delay_days()
    test_wiring_and_runner()
    test_real_template_separation()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
