# -*- coding: utf-8 -*-
"""回归：布阵页形态切换（攻击 → 防御，2026-12-05 用户口径）。

用户提供两张 1919x1079 布阵页截图：站位的 03 号角色头像正上方有一枚蓝紫发光
六边形图标，图标下方文字「攻击」（橙红）↔「防御」（蓝），点图标即切换；用户
要求「下次开打前点一下那个图标，就变成防御形态了」。E 节点四连秒败的根因之一
是只部署 1 人站不住（11-14 取证），防御形态是实测解法。

本套件锁的是**不误点**这一侧：
- 顶栏 y≈51 也有「攻击/防御」属性标签，区域过滤漏了就会对着顶栏瞎点；
- 形态读不出来时必须不点（盲点会切错形态，比不切更坏）；
- 已是防御时幂等不点；
- 点击后未翻转才补点，且有上限。

跑法：.venv\\Scripts\\python.exe tests\\suite_baijing_echo_form_20261205.py
"""

import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_echo as be  # noqa: E402

LOG = logging.getLogger("echo-form-test")
FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


# ── 用户截图（2026-12-05）实测坐标，1919x1079 ─────────────────────────
# 顶栏属性标签（同名，必须被区域过滤排掉）
TOP_BAR = [
    {"text": "体质", "confidence": 1.0, "center": (987, 51)},
    {"text": "防御", "confidence": 1.0, "center": (1183, 51)},
    {"text": "攻击", "confidence": 1.0, "center": (1379, 51)},
]
# 站位形态徽标文字：攻击形态图实测 (503, 873)，防御形态图实测 (503, 874)
FORM_ATTACK = {"text": "攻击", "confidence": 1.0, "center": (503, 873)}
FORM_DEFENSE = {"text": "防御", "confidence": 1.0, "center": (503, 874)}
DEPLOY_EXTRA = [
    {"text": "开始战斗", "confidence": 1.0, "center": (1746, 980)},
    {"text": "1/1", "confidence": 1.0, "center": (197, 77)},
    {"text": "D5", "confidence": 1.0, "center": (403, 76)},
]

# 1920x1080 窗口在屏幕原点时的绝对判定区（与生产 _abs_region 换算一致）
REGION_FULL = (0, 0, 1920, 1080)
FORM_REGION_ABS = (
    int(0.18 * 1920), int(0.72 * 1080),
    int(0.40 * 1920) - int(0.18 * 1920), int(0.90 * 1080) - int(0.72 * 1080),
)


# 转阶段布阵页取证帧（12-01 #581 原样摘录，阶段指示「2/2」= 第 2 阶段待打）
DEPLOY_FRAME_2_2 = TOP_BAR + [
    {"text": "1/1", "confidence": 1.0, "center": (349, 76)},
    {"text": "2/2", "confidence": 1.0, "center": (197, 77)},
    {"text": "意识幻城", "confidence": 1.0, "center": (194, 122)},
    {"text": "开始战斗", "confidence": 1.0, "center": (1746, 980)},
]


def test_read_form_region_filter():
    print("[1] 形态读取：区域过滤把顶栏同名标签排掉，只认头像行")
    f = be._echo_read_form
    attack_frame = TOP_BAR + [FORM_ATTACK] + DEPLOY_EXTRA
    defense_frame = TOP_BAR + [FORM_DEFENSE] + DEPLOY_EXTRA
    check("攻击形态帧 → attack", f(attack_frame, FORM_REGION_ABS) == "attack",
          f(attack_frame, FORM_REGION_ABS))
    check("防御形态帧 → defense", f(defense_frame, FORM_REGION_ABS) == "defense",
          f(defense_frame, FORM_REGION_ABS))
    check("只有顶栏标签（头像被遮）→ unknown，不是 attack",
          f(TOP_BAR + DEPLOY_EXTRA, FORM_REGION_ABS) == "unknown",
          f(TOP_BAR + DEPLOY_EXTRA, FORM_REGION_ABS))
    check("空帧/None → unknown", f([], FORM_REGION_ABS) == "unknown"
          and f(None, FORM_REGION_ABS) == "unknown")


def test_read_form_degenerate():
    print("[2] 形态读取退化：同帧两形态取最左，低置信度不认")
    f = be._echo_read_form
    both = [
        {"text": "防御", "confidence": 1.0, "center": (430, 874)},
        {"text": "攻击", "confidence": 1.0, "center": (503, 873)},
    ]
    check("两形态同帧 → 取最左（防御）", f(both, FORM_REGION_ABS) == "defense",
          f(both, FORM_REGION_ABS))
    low = [{"text": "攻击", "confidence": 0.30, "center": (503, 873)}]
    check("低置信度不认 → unknown", f(low, FORM_REGION_ABS) == "unknown",
          f(low, FORM_REGION_ABS))


def test_form_center():
    print("[3] 形态文字中心：区域内命中返回坐标，区域外/未命中返回 None")
    f = be._echo_form_center
    attack_frame = TOP_BAR + [FORM_ATTACK] + DEPLOY_EXTRA
    check("攻击文字中心 = (503,873)",
          f(attack_frame, "攻击", FORM_REGION_ABS) == (503, 873),
          f(attack_frame, "攻击", FORM_REGION_ABS))
    check("顶栏「攻击」不会被当成目标（区域外）",
          f(TOP_BAR, "攻击", FORM_REGION_ABS) is None,
          f(TOP_BAR, "攻击", FORM_REGION_ABS))
    check("未命中返回 None", f(DEPLOY_EXTRA, "攻击", FORM_REGION_ABS) is None)


class FakeTime:
    """脚本化时钟：time() 每次前进 step 秒；sleep 只记账。"""

    def __init__(self, step=0.5):
        self.t = 0.0
        self.step = step
        self.sleeps = []

    def time(self):
        self.t += self.step
        return self.t

    def sleep(self, s):
        self.sleeps.append(float(s))
        self.t += float(s)


def _run_switch(frames, stop_after=None):
    """按帧脚本跑 _echo_switch_defense_form；frames 为每次 OCR 返回的 list。"""
    seq = list(frames)
    holder = {"last": frame or [] for frame in []}
    holder["last"] = seq[-1] if seq else []
    clicks = []

    def fake_scene(logger, hwnd):
        if seq:
            holder["last"] = seq.pop(0)
        return holder["last"]

    ft = FakeTime()
    with patch.object(be, "_scene_results", fake_scene), \
         patch.object(be, "_abs_region",
                      side_effect=lambda hwnd, frac: FORM_REGION_ABS if frac == be.ECHO_FORM_REGION else (0, 0, 1920, 1080)), \
         patch.object(be, "_pyautogui_click_guarded",
                      side_effect=lambda x, y: clicks.append((int(x), int(y)))), \
         patch.object(be, "time", ft):
        status = be._echo_switch_defense_form(LOG, "hwnd-stub", None)
    return status, clicks, ft


def test_switch_attack_to_defense():
    print("[4] 攻击 → 点图标（文字上方 42px）→ 读到防御，返回 switched")
    attack_frame = TOP_BAR + [FORM_ATTACK] + DEPLOY_EXTRA
    defense_frame = TOP_BAR + [FORM_DEFENSE] + DEPLOY_EXTRA
    # 帧序：①判形态（attack）②取点击坐标（仍 attack）③点完复读（defense）
    status, clicks, _ft = _run_switch([attack_frame, attack_frame, defense_frame])
    check("返回 switched", status == "switched", status)
    check("点击 1 次", len(clicks) == 1, clicks)
    check("点在文字上方（图标位置）(503,831)", clicks and clicks[0] == (503, 831), clicks)


def test_switch_already_defense():
    print("[5] 已是防御 → 幂等不点")
    defense_frame = TOP_BAR + [FORM_DEFENSE] + DEPLOY_EXTRA
    status, clicks, _ft = _run_switch([defense_frame])
    check("返回 already", status == "already", status)
    check("零点击", clicks == [], clicks)


def test_switch_no_evidence():
    print("[6] 读不到形态（只有顶栏同名标签）→ 不盲点，返回 failed")
    status, clicks, _ft = _run_switch([TOP_BAR + DEPLOY_EXTRA])
    check("返回 failed", status == "failed", status)
    check("零点击（禁盲点）", clicks == [], clicks)


def test_switch_click_ineffective():
    print("[7] 点了没翻转 → 补点一次后仍失败，点击有上限")
    attack_frame = TOP_BAR + [FORM_ATTACK] + DEPLOY_EXTRA
    status, clicks, _ft = _run_switch([attack_frame])
    check("返回 failed", status == "failed", status)
    check("补点总数 = 上限 2 次", len(clicks) == be.ECHO_FORM_SWITCH_MAX_ATTEMPTS, clicks)


def test_switch_stop_check():
    print("[8] 用户停止后不再点")
    attack_frame = TOP_BAR + [FORM_ATTACK] + DEPLOY_EXTRA
    clicks = []
    with patch.object(be, "_scene_results", lambda *a, **k: attack_frame), \
         patch.object(be, "_abs_region",
                      side_effect=lambda hwnd, frac: FORM_REGION_ABS if frac == be.ECHO_FORM_REGION else (0, 0, 1920, 1080)), \
         patch.object(be, "_pyautogui_click_guarded",
                      side_effect=lambda x, y: clicks.append((x, y))), \
         patch.object(be, "time", FakeTime()):
        status = be._echo_switch_defense_form(LOG, "hwnd-stub", stop_check=lambda: True)
    check("返回 failed", status == "failed", status)
    check("零点击", clicks == [], clicks)


def test_wired_before_battle_start():
    print("[9] 接线：首次开打前切形态；转阶段重开不切（用户 2026-12-05 口径）")
    check("模块暴露 _echo_switch_defense_form",
          hasattr(be, "_echo_switch_defense_form"))
    check("常量齐全", hasattr(be, "ECHO_FORM_REGION")
          and hasattr(be, "ECHO_FORM_ICON_OFFSET_Y")
          and hasattr(be, "ECHO_FORM_SWITCH_MAX_ATTEMPTS"))
    # 切换失败不拦开打：用桩跑 deploy_and_start，确认切换 failed 仍点「开始战斗」
    calls = {"switch": 0, "start": 0}

    def fake_switch(logger, hwnd, stop_check=None):
        calls["switch"] += 1
        return "failed"

    def fake_click(logger, hwnd, point, label):
        if "开始战斗" in label:
            calls["start"] += 1
        return True

    def fake_page_now(logger, hwnd):
        return "battle", []

    import game_auto.runtime.baijing_fitting as bf

    with patch.object(be, "_echo_switch_defense_form", fake_switch), \
         patch.object(bf, "_wait_deploy_settled", return_value=True), \
         patch.object(bf, "_click", fake_click), \
         patch.object(bf, "_page_now", fake_page_now), \
         patch.object(be, "time", FakeTime()):
        ok, why, page, _items = be._echo_deploy_and_start(LOG, "hwnd-stub", None)
    check("首次开打：切换被调用 1 次", calls["switch"] == 1, calls)
    check("切换失败仍按原形态开打", ok is True and calls["start"] >= 1, (ok, why, calls))

    # 转阶段重开（switch_form=False）必须不切形态
    calls2 = {"switch": 0, "start": 0}

    def fake_switch2(logger, hwnd, stop_check=None):
        calls2["switch"] += 1
        return "switched"

    def fake_click2(logger, hwnd, point, label):
        if "开始战斗" in label:
            calls2["start"] += 1
        return True

    with patch.object(be, "_echo_switch_defense_form", fake_switch2), \
         patch.object(bf, "_wait_deploy_settled", return_value=True), \
         patch.object(bf, "_click", fake_click2), \
         patch.object(bf, "_page_now", fake_page_now), \
         patch.object(be, "time", FakeTime()):
        ok2, why2, _p, _i = be._echo_deploy_and_start(
            LOG, "hwnd-stub", None, switch_form=False)
    check("转阶段重开：零形态切换", calls2["switch"] == 0, calls2)
    check("转阶段重开仍正常开打", ok2 is True and calls2["start"] >= 1, (ok2, why2, calls2))


def test_phase_restart_skips_form_switch():
    print("[10] 端到端：读「2/2」转阶段重开时不得调用形态切换")
    switches = {"n": 0}

    def fake_switch(logger, hwnd, stop_check=None):
        switches["n"] += 1
        return "switched"

    seq = [
        ("unknown", [{"text": "战斗中", "confidence": 1.0, "center": (960, 540)}]),
        ("deploy", DEPLOY_FRAME_2_2),
        ("unknown", [{"text": "战斗中", "confidence": 1.0, "center": (960, 540)}]),
        ("map", [{"text": "猎区地图", "confidence": 1.0, "center": (960, 300)}]),
    ]
    import game_auto.runtime.baijing_fitting as bf

    def fake_page_now(logger, hwnd):
        assert seq, "页面脚本耗尽"
        return seq.pop(0)

    ft = FakeTime()
    with patch.object(be, "_echo_switch_defense_form", fake_switch), \
         patch.object(bf, "_page_now", fake_page_now), \
         patch.object(bf, "_wait_deploy_settled", return_value=True), \
         patch.object(bf, "_click", return_value=True), \
         patch.object(be, "_echo_map_confirmed",
                      side_effect=lambda items: any(
                          "猎区地图" in str(it.get("text") or "") for it in items or [])), \
         patch.object(be, "time", ft):
        ok, reason, _items = be._echo_wait_battle_settled(
            LOG, "hwnd-stub", None, ft.time() + 100.0)
    check("转阶段后成功回地图", ok is True and reason == "map", (ok, reason))
    check("转阶段重开未切形态", switches["n"] == 0, switches)


def main():
    test_read_form_region_filter()
    test_read_form_degenerate()
    test_form_center()
    test_switch_attack_to_defense()
    test_switch_already_defense()
    test_switch_no_evidence()
    test_switch_click_ineffective()
    test_switch_stop_check()
    test_wired_before_battle_start()
    test_phase_restart_skips_form_switch()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
