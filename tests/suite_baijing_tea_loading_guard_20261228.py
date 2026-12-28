# -*- coding: utf-8 -*-
"""白荆茶憩「加载小贴士误判角色页 + nudge 失败后休息室全景兜底」回归（2026-12-28 #1092）。

事故（11:24:18~11:24:43，`20261228_112443_BaiJingDaily_午后茶憩_ocr.jpg`）：
1. 点「前往茶憩 → 确定」后进入加载过场，进度 48%，当帧 4 条 OCR：
   中央 logo「白荆廊」+ 底部小贴士「使用位阶等级较高的同调者作为漫巡队长，
   刻印的队长技能等级会更高。」+「48%」+ 角落水印数字。旧 `TEA_SELECT_MARKERS`
   含短词「位阶」，`_ocr_best_match` 子串匹配第 0 秒命中这句小贴士，在加载画面上
   盲点「首个角色卡」(791,450)；加载 8s 后落进休息室全景（未进角色选择页）。
2. `_nudge_into_tea_scene` 返回 False 后，旧兜底只写
   `not (_exit_focus_if_present(...) and _retry_tea_entry_after_focus(...))`：
   休息室全景没有「退出关注」，`_exit_focus_if_present` 返回 False，整段重找入口
   被短路——右下「午后茶憩」(1.00) 明摆着也不点，再干等 10s 落失败 #1092。

修复口径：
- `TEA_SELECT_MARKERS` 去掉裸「位阶」；`_is_tea_select_hit` 非加载帧只认
  「今日可邀份额 / 默契值」或选择页帮助句长片段；`_wait_tea_select_page` 在
  `_wait_page_markers` 命中后再过加载过场闸（logo+百分比 或 小贴士+百分比）。
- 抽出 `_enter_tea_from_rest_room` 供三处共用：初判休息室分支、退出特写后重试、
  nudge_ok=False 且当前已在休息室全景时直接重找右下「午后茶憩」入口。

跑法：.venv\\Scripts\\python.exe tests\\suite_baijing_tea_loading_guard_20261228.py
"""

import io
import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

import game_auto.runtime.baijing_common as bcommon  # noqa: E402
import game_auto.runtime.baijing_daily as bd_facade  # noqa: E402
import game_auto.runtime.baijing_scene as bscene  # noqa: E402
import game_auto.runtime.baijing_task_handlers as bd  # noqa: E402
import game_auto.runtime.baijing_tasklist as btasklist  # noqa: E402

LOG = logging.getLogger("tea-loading-guard-test")
LOG.addHandler(logging.NullHandler())
FAILURES = []

# 坐标为 1920x1080 实帧比例参考；数字水印用明显假值，不照抄实机数字。
LOADING_48_TIP = "使用位阶等级较高的同调者作为漫巡队长，刻印的队长技能等级会更高。"
LOADING_48_FRAME = [
    ("白荆廊", (967, 476), 0.85),
    (LOADING_48_TIP, (954, 1011), 1.00),
    ("48%", (1797, 1023), 0.99),
    ("250000001", (1661, 1068), 1.00),
]
# logo 漏识但加载小贴士与百分比都在的变体
LOADING_NO_LOGO_FRAME = [
    (LOADING_48_TIP, (954, 1011), 1.00),
    ("76%", (1797, 1023), 0.99),
]
# 轮换到一句含「默契值」的假设小贴士 + 百分比 + logo：加载闸也必须拦下
LOADING_TRAP_MARKER_FRAME = [
    ("白荆回廊", (967, 476), 0.92),
    ("与同调者培养默契值可提升茶憩体验", (954, 1011), 0.99),
    ("63%", (1797, 1023), 1.00),
]
SELECT_PAGE_FRAME = [
    ("今日可邀份额 3/3", (350, 120), 0.95),
    ("默契值", (780, 300), 0.96),
    ("同调者位阶达到S2后，可以开始提升技能等级。", (960, 1010), 0.93),
]
SELECT_PAGE_HELP_ONLY_FRAME = [
    ("同调者位阶达到S2后，可以开始提升技能等级。", (960, 1010), 0.93),
]
# 2026-12-28 11:24:43 #1092 失败当帧：休息室「古典余温」全景 14 条 OCR
REST_ROOM_1092_FRAME = [
    ("返回", (192, 50), 1.00),
    ("4010", (665, 55), 1.00),
    ("古典余温", (841, 56), 0.96),
    ("棒球", (1719, 417), 1.00),
    ("HLTH", (1854, 543), 0.76),
    ("飞镖", (1724, 574), 1.00),
    ("台球", (1719, 726), 1.00),
    ("伊琅相思", (243, 924), 1.00),
    ("艾摩诃", (110, 924), 0.97),
    ("白鸟梓", (380, 924), 1.00),
    ("午后茶憩", (1716, 946), 1.00),
    ("拜访他人", (1336, 1003), 1.00),
    ("布置模式", (1482, 1003), 1.00),
    ("250000001", (1660, 1068), 1.00),
]
TEA_ENTRY_XY = (1716, 946)
FIRST_CHAR_XY = (int(0.412 * 1920), int(0.417 * 1080))


def frame_items(pairs):
    out = []
    for t, c, conf in pairs:
        x, y = c
        out.append({"text": t, "confidence": conf, "center": (x, y), "box": (x, y, x + 10, y + 10)})
    return out


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} :: {detail}")
        FAILURES.append(name)


class FakeTime:
    def __init__(self):
        self.t = 0.0

    def time(self):
        return self.t

    def monotonic(self):
        return self.time()

    def sleep(self, s):
        self.t += float(s)


class TeaFlowSim:
    """端到端茶憩状态机：只桩 OCR/点击/时间/窗口，跑真等待、真页面判定、真 nudge。

    mode 流转：
      loading --(加载耗尽 load_deadline_s 后自然结束)--> rest_room（直接落休息室，不出选择页）
      rest_room --(点右下「午后茶憩」)--> select_page --(点首个角色卡)--> scene
      scene --(点「喝茶」)--> summary --(点摘要区退出)--> done
    """

    def __init__(self, load_deadline_s=45.0):
        self.load_deadline_s = load_deadline_s
        self.mode = "loading"
        self.click_events = []     # 按顺序记录所有点击描述，供顺序断言
        self.clicks = []
        self.ratios = []
        self.failures = []
        self.panel_returns = 0
        self.time = FakeTime()
        self._saved = []

    def _set(self, obj, name, value):
        self._saved.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def install(self):
        self._set(bd, "_find_row_button", lambda *a, **k: (1718, 342))
        self._set(bd, "_pyautogui_click_guarded", self._click)
        self._set(bd, "_click_ratio", self._ratio)
        self._set(bd, "_return_to_task_panel", self._return_panel)
        self._set(bd, "_record_step_failure", lambda l, h, s, d: self.failures.append((s, d)))
        for m in (bd, bcommon, bscene, btasklist):
            if hasattr(m, "_ensure_window"):
                self._set(m, "_ensure_window", lambda l, h: h)
            if hasattr(m, "_window_region"):
                self._set(m, "_window_region", lambda h: (0, 0, 1920, 1080))
            if hasattr(m, "time"):
                self._set(m, "time", self.time)
            if hasattr(m, "_sleep"):
                self._set(m, "_sleep", self._sleep)
        self._set(bcommon, "ocr_window_content", lambda l, hwnd=None, region=None: frame_items(self.frame_pairs()))
        self._set(bcommon, "_scene_results", self._scene_results)
        self._set(bd, "_scene_results", self._scene_results)
        if hasattr(bscene, "_scene_results"):
            self._set(bscene, "_scene_results", self._scene_results)

    def restore(self):
        for obj, name, orig in reversed(self._saved):
            setattr(obj, name, orig)
        self._saved.clear()

    def _sleep(self, seconds, stop_check=None):
        self.time.sleep(seconds)
        self._advance_time_based_state()
        return True

    def _advance_time_based_state(self):
        if self.mode == "loading" and self.time.t >= self.load_deadline_s:
            self.mode = "rest_room"

    def _scene_results(self, logger, hwnd=None):
        self._advance_time_based_state()
        return frame_items(self.frame_pairs())

    def frame_pairs(self):
        self._advance_time_based_state()
        if self.mode == "loading":
            return LOADING_48_FRAME
        if self.mode == "rest_room":
            return REST_ROOM_1092_FRAME
        if self.mode == "select_page":
            return SELECT_PAGE_FRAME
        if self.mode == "scene":
            return [("茶憩纪念函", (200, 850), 0.99), ("喝茶", (1701, 946), 0.98)]
        if self.mode == "summary":
            return [("茶憩结束", (960, 300), 1.0), ("点击屏幕继续", (960, 1000), 1.0)]
        return [("主界面", (500, 500), 0.95)]

    def on_point(self, x, y, label=""):
        self._advance_time_based_state()
        if self.mode == "loading":
            # 加载画面上的任何点击都被游戏吞掉（模拟真实加载态），只记录日志供反向核对
            self.click_events.append(("loading_click_ignored", x, y, label))
            return
        if self.mode == "rest_room":
            if abs(x - TEA_ENTRY_XY[0]) < 40 and abs(y - TEA_ENTRY_XY[1]) < 40:
                self.mode = "select_page"
                self.click_events.append(("rest_room_tea_entry", x, y, label))
                return
            self.click_events.append(("rest_room_other_click", x, y, label))
            return
        if self.mode == "select_page":
            if abs(x - FIRST_CHAR_XY[0]) <= 40 and abs(y - FIRST_CHAR_XY[1]) <= 40:
                self.mode = "scene"
                self.click_events.append(("select_first_char", x, y, label))
                return
            if abs(x - 0.827 * 1920) < 30 and abs(y - 0.800 * 1080) < 30:
                self.mode = "scene"
                self.click_events.append(("select_drink_btn", x, y, label))
                return
            self.click_events.append(("select_other_click", x, y, label))
            return
        if self.mode == "scene":
            # 点中「喝茶」文字或对话框推进：简化为一到两次点击后出摘要
            self.mode = "summary"
            self.click_events.append(("drink_to_summary", x, y, label))
            return
        if self.mode == "summary":
            self.mode = "done"
            self.click_events.append(("summary_dismiss", x, y, label))
            return
        self.click_events.append(("after_done_click", x, y, label))

    def _click(self, x, y, *a, **k):
        self.clicks.append((int(x), int(y)))
        self.on_point(int(x), int(y))

    def _ratio(self, logger, hwnd, ratio, label=""):
        self.ratios.append((tuple(ratio), label))
        pt = (int(ratio[0] * 1920), int(ratio[1] * 1080))
        self.on_point(pt[0], pt[1], label=label)
        return pt

    def _return_panel(self, *a, **k):
        self.panel_returns += 1
        return True

    def run(self):
        self.install()
        try:
            with mock.patch("game_auto.runtime.flow_diagnostics.record_failure"):
                return bd._handle_tea_break_task(LOG, 1)
        finally:
            self.restore()


def test_1_markers_and_single_frame_judgement():
    print("[1] TEA_SELECT_MARKERS 收紧 + _is_tea_select_hit 单帧判定")
    check("裸「位阶」不在 TEA_SELECT_MARKERS", "位阶" not in bd.TEA_SELECT_MARKERS, bd.TEA_SELECT_MARKERS)
    check("保留「今日可邀份额 / 默契值 / 同调者位阶」",
          all(m in bd.TEA_SELECT_MARKERS for m in ("今日可邀份额", "默契值", "同调者位阶")),
          bd.TEA_SELECT_MARKERS)
    check("facade 导出的 TEA_SELECT_MARKERS 同步收紧",
          "位阶" not in bd_facade.TEA_SELECT_MARKERS, bd_facade.TEA_SELECT_MARKERS)
    with mock.patch.object(bcommon, "_window_region", return_value=(0, 0, 1920, 1080)):
        f48 = frame_items(LOADING_48_FRAME)
        check("12-28 48% 加载帧判为加载过场", bd._is_loading_transition_frame(LOG, 1, f48) is True)
        check("12-28 48% 加载帧不判角色选择页", bd._is_tea_select_hit(LOG, 1, f48) is False)
        nologo = frame_items(LOADING_NO_LOGO_FRAME)
        check("logo 漏识（小贴士+百分比）也判加载过场", bd._is_loading_transition_frame(LOG, 1, nologo) is True)
        trap = frame_items(LOADING_TRAP_MARKER_FRAME)
        check("加载帧即使小贴士含「默契值」也不判角色页",
              bd._is_tea_select_hit(LOG, 1, trap) is False)
        check("真角色选择页（份额+默契值）判 True",
              bd._is_tea_select_hit(LOG, 1, frame_items(SELECT_PAGE_FRAME)) is True)
        check("真角色选择页仅帮助长句在场也判 True",
              bd._is_tea_select_hit(LOG, 1, frame_items(SELECT_PAGE_HELP_ONLY_FRAME)) is True)
        check("非加载页单独一个「同调者位阶」词不判角色页",
              bd._is_tea_select_hit(LOG, 1, frame_items([("同调者位阶", (500, 300), 0.9)])) is False)
        check("空帧不判角色页", bd._is_tea_select_hit(LOG, 1, []) is False)


def test_2_wait_tea_select_skips_loading_then_accepts_role_page():
    print("[2] _wait_tea_select_page 跳过前段加载帧，等到真角色页才返回 True")
    ft = FakeTime()
    calls = {"n": 0}

    def fake_wait_markers(logger, hwnd, markers, timeout=6.0, stop_check=None):
        calls["n"] += 1
        # 前 3 次模拟旧子串在加载小贴士上误命中（返回 True），第 4 次起真角色页出现
        ft.sleep(1.0)
        return True

    frames = [LOADING_48_FRAME, LOADING_NO_LOGO_FRAME, LOADING_TRAP_MARKER_FRAME, SELECT_PAGE_FRAME]

    def fake_scene_results(logger, hwnd):
        idx = min(calls["n"] - 1, len(frames) - 1)
        return frame_items(frames[idx])

    with mock.patch.object(bd, "time", ft), \
         mock.patch.object(bcommon, "time", ft), \
         mock.patch.object(bd, "_ensure_window", side_effect=lambda l, h: h), \
         mock.patch.object(bd, "_wait_page_markers", side_effect=fake_wait_markers), \
         mock.patch.object(bd, "_scene_results", side_effect=fake_scene_results), \
         mock.patch.object(bd, "_sleep", side_effect=lambda s, stop_check=None: (ft.sleep(s) or True)):
        ok = bd._wait_tea_select_page(LOG, 1, timeout=20.0)
    check("最终等到真角色页返回 True", ok is True, ok)
    check("没有在 48% 加载帧提前返回（轮询 ≥4 次）", calls["n"] >= 4, calls)


def test_3_wait_tea_select_loading_only_times_out_without_role_click():
    print("[3] 全程卡在加载过场：超时返回 False，绝不把加载屏当角色页")
    ft = FakeTime()

    def fake_wait_markers(logger, hwnd, markers, timeout=6.0, stop_check=None):
        ft.sleep(timeout)
        return True

    with mock.patch.object(bd, "time", ft), \
         mock.patch.object(bcommon, "time", ft), \
         mock.patch.object(bd, "_ensure_window", side_effect=lambda l, h: h), \
         mock.patch.object(bd, "_wait_page_markers", side_effect=fake_wait_markers), \
         mock.patch.object(bd, "_scene_results", side_effect=lambda l, h: frame_items(LOADING_48_FRAME)), \
         mock.patch.object(bd, "_sleep", side_effect=lambda s, stop_check=None: (ft.sleep(s) or True)):
        ok = bd._wait_tea_select_page(LOG, 1, timeout=10.0)
    check("加载不结束 → 返回 False", ok is False, ok)
    check("耗时受限于传入 timeout（不叠加超时）", 10.0 <= ft.t <= 15.0, ft.t)


def test_4_e2e_1092_loading_to_rest_room_recovers_via_entry():
    print("[4] 复现 #1092 完整时序（真等待/真判定）：48% 加载不抢点 → 落休息室全景 → 点右下「午后茶憩」→ 喝茶 → 摘要成功")
    # load_deadline_s=30：加载持续 30s（< TEA_SELECT_TIMEOUT_SEC=45s），
    # 随后直接落进休息室全景、不会再出现选择页，靠新兜底/休息室分支进门。
    sim = TeaFlowSim(load_deadline_s=30.0)
    ok = sim.run()
    kinds = [e[0] for e in sim.click_events]
    check("任务返回 True（有茶憩摘要证据）", ok is True, (ok, sim.failures, sim.click_events[:8]))
    loading_bad_clicks = [e for e in sim.click_events if e[0] == "loading_click_ignored" and e[1] != 1718]
    check("加载阶段零盲点「首个角色卡」（除正常任务行「前往」外加载屏零点击）",
          loading_bad_clicks == [], loading_bad_clicks)
    check("加载结束后在休息室点了右下「午后茶憩」OCR 文字",
          "rest_room_tea_entry" in kinds, sim.click_events[:8])
    entry_idx = kinds.index("rest_room_tea_entry") if "rest_room_tea_entry" in kinds else -1
    char_idx = kinds.index("select_first_char") if "select_first_char" in kinds else -1
    check("顺序为：休息室入口 → 首个角色卡 → 喝茶 → 摘要退出",
          0 <= entry_idx < char_idx and "drink_to_summary" in kinds[char_idx:] and "summary_dismiss" in kinds,
          sim.click_events)
    check("最终状态 done", sim.mode == "done", sim.mode)
    check("没有落任何失败记录", sim.failures == [], sim.failures)


def test_5_nudge_false_in_rest_room_direct_entry_not_focus_only():
    print("[5] 已点角色卡但 nudge_ok=False 且当前在休息室全景：直接点右下「午后茶憩」入口恢复（不走特写短路）")
    ft = FakeTime()
    # 状态：role_first_click（初判已点角色卡但误落休息室）→ entry_clicked（休息室兜底已点入口）
    #       → reselected（重进后角色卡已点，进茶憩场景）→ summary → done
    state = {"initial_char_failed": False, "entry_clicked": False, "reselected": False,
             "summary": False, "done": False}
    clicks, ratios, failures = [], [], []

    def fake_wait_markers(logger, hwnd, markers, timeout=6.0, stop_check=None, **k):
        t = tuple(markers)
        if t == tuple(bd.TEA_SELECT_MARKERS):
            if timeout <= 2.5 and state["initial_char_failed"] and not state["entry_clicked"]:
                return False  # nudge 内部 2s 快检：在休息室全景 → False
            ft.sleep(min(0.5, timeout))
            return not state["done"] and not (state["entry_clicked"] and not state["reselected"] and timeout < 1.0)
        if t == tuple(bd.TEA_SCENE_MARKERS):
            # 茶憩场景出现条件：重进后点中角色卡（reselected）
            if state["reselected"] and not state["done"]:
                return True
            ft.sleep(min(timeout, 2.0))
            return False
        if t == tuple(bd.TEA_SUMMARY_MARKERS):
            return state["summary"]
        if t == tuple(bd.TEA_CONFIRM_MARKERS):
            return True
        return False

    def fake_scene_results(logger, hwnd):
        if state["summary"]:
            return frame_items([("茶憩结束", (960, 300), 1.0)])
        if state["reselected"] and not state["done"]:
            return frame_items([("茶憩纪念函", (200, 850), 1.0), ("喝茶", (1701, 946), 1.0)])
        # 其余非场景时刻（含初判点角色卡后、nudge 内、10s 兜底期）画面都是休息室全景
        return frame_items(REST_ROOM_1092_FRAME)

    def fake_ocr_best_match(logger, texts, hwnd, frac_region=None, min_conf=0.5, exclude=()):
        t = tuple(texts)
        if state["done"]:
            return None
        if t == tuple(bd.TEA_CONFIRM_MARKERS):
            return {"text": "是否前往茶憩?", "confidence": 0.96, "center": (952, 477)}
        if t == ("午后茶憩",) and not state["reselected"]:
            return {"text": "午后茶憩", "confidence": 1.0, "center": TEA_ENTRY_XY}
        if any(m in t for m in bd.REST_ROOM_MARKERS) and not state["reselected"]:
            return {"text": "拜访他人", "confidence": 1.0, "center": (1336, 1003)}
        if t == tuple(bd.TEA_DRINK_TEXTS) and state["reselected"] and not state["summary"]:
            return {"text": "喝茶", "confidence": 0.98, "center": (1701, 946)}
        return None

    def fake_click(x, y, *a, **k):
        clicks.append((int(x), int(y)))
        if (int(x), int(y)) == TEA_ENTRY_XY and state["initial_char_failed"] and not state["entry_clicked"]:
            state["entry_clicked"] = True
        elif (int(x), int(y)) == (1701, 946) and state["reselected"] and not state["summary"]:
            state["summary"] = True

    def fake_ratio(logger, hwnd, ratio, label=""):
        ratios.append((tuple(ratio), label))
        pt = (int(ratio[0] * 1920), int(ratio[1] * 1080))
        if label == "首个角色卡":
            if not state["initial_char_failed"]:
                # 首次点角色卡：模拟误点没进场景，落回休息室全景
                state["initial_char_failed"] = True
            elif state["entry_clicked"]:
                # 休息室入口重进后点角色卡 → 真进茶憩场景
                state["reselected"] = True
        elif "摘要" in label and state["summary"]:
            state["summary"] = False
            state["done"] = True
        return pt

    saved = []
    pairs = {
        "_find_row_button": lambda *a, **k: (1718, 342),
        "_pyautogui_click_guarded": fake_click,
        "_click_ratio": fake_ratio,
        "_wait_page_markers": fake_wait_markers,
        "_ocr_best_match": fake_ocr_best_match,
        "_scene_results": fake_scene_results,
        "_return_to_task_panel": lambda *a, **k: True,
        "_record_step_failure": lambda l, h, s, d: failures.append((s, d)),
        "_ensure_window": lambda l, h: h,
        "_window_region": lambda h: (0, 0, 1920, 1080),
        "_sleep": lambda s, stop_check=None: (ft.sleep(s) or True),
        "time": ft,
    }
    for name, val in pairs.items():
        for m in (bd, bcommon, bscene, btasklist):
            if hasattr(m, name):
                saved.append((m, name, getattr(m, name)))
                setattr(m, name, val)
    try:
        with mock.patch("game_auto.runtime.flow_diagnostics.record_failure"):
            ok = bd._handle_tea_break_task(LOG, 1)
    finally:
        for m, name, orig in saved:
            setattr(m, name, orig)

    char_ratio_clicks = [r for r in ratios if r[1] == "首个角色卡"]
    check("首次 nudge 失败后通过休息室入口恢复成功", ok is True, (ok, failures))
    check("点过右下「午后茶憩」文字坐标 (1716, 946)", TEA_ENTRY_XY in clicks, clicks)
    check("点了 2 次首个角色卡（首次误落休息室 + 休息室入口重进后）", len(char_ratio_clicks) == 2, ratios)
    check("点入口发生在两次角色卡之间",
          0 < clicks.index(TEA_ENTRY_XY) and state["reselected"] is True, (clicks, ratios))
    check("没有落失败记录", failures == [], failures)


def test_6_nudge_false_unknown_page_no_blind_click():
    print("[6] nudge_ok=False 且既非休息室全景也非特写：不点入口、不盲点对话框，诚实失败")
    env_ft = FakeTime()
    ratios, failures, ocr_text_calls = [], [], []

    def fake_wait_markers(logger, hwnd, markers, timeout=6.0, stop_check=None, **k):
        t = tuple(markers)
        if t == tuple(bd.TEA_SELECT_MARKERS):
            return timeout > 2.5  # 初判 True（点角色卡），nudge 内 2s 快检 False → nudge_ok=False
        if t in (tuple(bd.TEA_SCENE_MARKERS), tuple(bd.TEA_SUMMARY_MARKERS)):
            return False
        return False

    unknown_frame = frame_items([("某个未知面板", (500, 300), 0.9), ("关闭", (900, 300), 0.9)])

    def fake_ocr_best_match(logger, texts, hwnd, frac_region=None, min_conf=0.5, exclude=()):
        ocr_text_calls.append(tuple(texts))
        return None

    saved = []
    pairs = {
        "_find_row_button": lambda *a, **k: (1718, 342),
        "_pyautogui_click_guarded": lambda *a, **k: None,
        "_click_ratio": lambda l, h, r, label="": ratios.append((tuple(r), label)),
        "_wait_page_markers": fake_wait_markers,
        "_ocr_best_match": fake_ocr_best_match,
        "_scene_results": lambda l, h: unknown_frame,
        "_return_to_task_panel": lambda *a, **k: True,
        "_record_step_failure": lambda l, h, s, d: failures.append((s, d)),
        "_ensure_window": lambda l, h: h,
        "_window_region": lambda h: (0, 0, 1920, 1080),
        "_sleep": lambda s, stop_check=None: (env_ft.sleep(s) or True),
        "time": env_ft,
    }
    for name, val in pairs.items():
        for m in (bd, bcommon, bscene, btasklist):
            if hasattr(m, name):
                saved.append((m, name, getattr(m, name)))
                setattr(m, name, val)
    try:
        ok = bd._handle_tea_break_task(LOG, 1)
    finally:
        for m, name, orig in saved:
            setattr(m, name, orig)

    check("未知页返回 False", ok is False, ok)
    check("落了一条失败证据", len(failures) == 1 and failures[0][0] == "午后茶憩", failures)
    check("未知页没有点「午后茶憩」入口 OCR 查询",
          ("午后茶憩",) not in ocr_text_calls, ocr_text_calls)
    labels = [label for _, label in ratios]
    check("未知页没有盲点对话框", not any("对话框" in l for l in labels), labels)
    check("未知页没有比例盲点休息室立牌卡", not any("立牌卡" in l for l in labels), labels)


def test_7_rest_room_markers_still_exclude_entry_alone():
    print("[7] 休息室判定仍只认「拜访他人/布置模式」，任务列表里的「午后茶憩」不误判")
    task_list_frame = frame_items([
        ("午后茶憩 (0/1)", (600, 350), 1.0),
        ("前往", (1718, 342), 1.0),
        ("累计活跃度", (585, 356), 1.0),
    ])
    rest_only_entry = frame_items([("午后茶憩", TEA_ENTRY_XY, 1.0)])
    with mock.patch.object(bcommon, "_window_region", return_value=(0, 0, 1920, 1080)), \
         mock.patch.object(bscene, "_ocr_best_match", wraps=bcommon._ocr_best_match), \
         mock.patch.object(bcommon, "ocr_window_content", return_value=task_list_frame):
        check("任务列表帧 _in_rest_room 为 False", bscene._in_rest_room(LOG, 1) is False)
    with mock.patch.object(bcommon, "_window_region", return_value=(0, 0, 1920, 1080)), \
         mock.patch.object(bcommon, "ocr_window_content", return_value=rest_only_entry):
        check("仅「午后茶憩」四字（无拜访他人/布置模式）不判休息室",
              bscene._in_rest_room(LOG, 1) is False)


def main():
    test_1_markers_and_single_frame_judgement()
    test_2_wait_tea_select_skips_loading_then_accepts_role_page()
    test_3_wait_tea_select_loading_only_times_out_without_role_click()
    test_4_e2e_1092_loading_to_rest_room_recovers_via_entry()
    test_5_nudge_false_in_rest_room_direct_entry_not_focus_only()
    test_6_nudge_false_unknown_page_no_blind_click()
    test_7_rest_room_markers_still_exclude_entry_alone()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
