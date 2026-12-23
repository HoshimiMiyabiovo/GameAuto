# -*- coding: utf-8 -*-
"""白荆回廊回声猎区 boss：动态档位 + 开打后自动编队确认（2026-12-13，#773）。

事故：12-04~12-12 每天点「开始降噪」→「作战开始」后，画面一直挂着
「编队成员数量不足，是否自动编队？」确认框，旧代码只在「等编队页失败」分支
处理它 → 每天干等 20~30s 判 unknown，boss 一次没真正开打；12-13 档位变成
60000~40000，写死的 9000~1000 一个不匹配，第一次走到阶梯领取就报 #773。
本套件锁：

[1] 档位解析：4~6 位纯数字 + 最左金额列；奖励数量 120/60、当前 71489、
    右侧本期分贝都不算档位（12-13 实拍坐标）；
[2] 顶档：≥3 档才认，取最大值；不足 3 档返回 None（宁打不误判满）；
[3] 分数闸门：71489 ≥ 60000 → skipped；30000 < 60000 → 继续开打；阶梯
    读不到 → 不启用分数闸门、按开打处理；
[4] 开打等待：作战开始后弹自动编队 → 点确认 → 进战斗；确认后回编队页补点
    一次作战开始；弹窗反复只确认一次，不死循环（失败落 flow_failures）；
[5] 阶梯领取：60000~40000 五档按 y 序点图标（偏移 +118,+20）。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_baijing_echo_boss_dynamic_20261213.py -q
"""

import io
import contextlib
import logging
import sys
import unittest.mock as mock
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.baijing_echo as bd  # noqa: E402
import game_auto.runtime.baijing_fitting as bfit  # noqa: E402

FAILURES = []
AMOUNT_REGION = (0, 302, 192, 907)


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


class FakeTime:
    """单调假时钟：time() 每次 +0.05、sleep 按参数推进（防等待循环真转）。"""

    def __init__(self):
        self.t = 1000.0

    def time(self):
        self.t += 0.05
        return self.t

    def sleep(self, s):
        self.t += float(s)



@contextlib.contextmanager
def _fake_bd_time():
    """假时钟需同时接管模块 _sleep（2026-12-23：睡眠已改走可中断契约）。"""
    ft = FakeTime()
    with mock.patch.object(bd, "time", ft),             mock.patch.object(bd, "_sleep",
                              lambda s, stop_check=None: (ft.sleep(s) or True)):
        yield ft


def logger():
    return logging.getLogger("suite_baijing_echo_boss_dynamic")
def ladder_items(score="71489"):
    """2026-12-13 实拍转录：档位 60000~40000、奖励数量 120/60、当前 71489。"""
    return [
        {"text": "不协和音·鱼叉将军", "confidence": 1.0, "center": (754, 695)},
        {"text": "开始降噪", "confidence": 1.0, "center": (1392, 946)},
        {"text": "个人声量奖励", "confidence": 1.0, "center": (180, 240)},
        {"text": "本期最高分贝", "confidence": 1.0, "center": (1559, 580)},
        {"text": score, "confidence": 1.0, "center": (1558, 618)},
        {"text": "今日降噪分贝", "confidence": 1.0, "center": (1766, 580)},
        {"text": "0", "confidence": 1.0, "center": (1768, 620)},
        {"text": "·当前：71489", "confidence": 0.98, "center": (156, 915)},
        {"text": "120", "confidence": 0.97, "center": (264, 343)},
        {"text": "60", "confidence": 1.0, "center": (265, 590)},
        {"text": "60000", "confidence": 1.0, "center": (139, 324)},
        {"text": "55000", "confidence": 1.0, "center": (143, 449)},
        {"text": "50000", "confidence": 1.0, "center": (144, 572)},
        {"text": "45000", "confidence": 1.0, "center": (144, 695)},
        {"text": "40000", "confidence": 1.0, "center": (143, 818)},
    ]


def dialog_frame():
    """空编队确认框（11-14 实拍，12-12 每天卡在这里）。"""
    return [
        {"text": "自动编队确认", "confidence": 1.0, "center": (582, 311)},
        {"text": "编队成员数量不足，是否自动编队？", "confidence": 0.98, "center": (951, 477)},
        {"text": "取消", "confidence": 1.0, "center": (762, 683)},
        {"text": "确认", "confidence": 1.0, "center": (1196, 683)},
    ]


def run_boss_fight(panel, pages=None, page_return=None, failures=None):
    """跑一遍 _echo_boss_fight（面板→闸门→开打→收敛全打桩），回状态与点击。"""
    title = {"center": (837, 543), "text": "不协和音·鱼叉将军", "confidence": 1.0}
    fight = {"center": (1392, 946), "text": "开始降噪", "confidence": 1.0}
    confirm = {"center": (1196, 683), "text": "确认", "confidence": 1.0}
    clicks, labels = [], []
    page_kw = {"side_effect": pages} if pages is not None else {"return_value": page_return}
    record_kw = (
        {"side_effect": lambda *a, **k: failures.append(a)}
        if failures is not None else {"return_value": None}
    )
    with _fake_bd_time(), \
         mock.patch.object(bd, "_echo_wait_map",
                           return_value=(True, [], "2026-12-13")), \
         mock.patch.object(bd, "_abs_region", return_value=AMOUNT_REGION), \
         mock.patch.object(bd, "_ocr_best_match", side_effect=[title, fight]), \
         mock.patch.object(bd, "_pick_result", return_value=confirm), \
         mock.patch.object(bd, "_pyautogui_click_guarded",
                           side_effect=lambda *a: clicks.append(a)), \
         mock.patch.object(bd, "_click_ratio", return_value=True), \
         mock.patch.object(bd, "_scene_results", return_value=panel), \
         mock.patch.object(bd, "_record_step_failure", **record_kw), \
         mock.patch.object(bfit, "_wait_page", return_value=(True, "team", [])), \
         mock.patch.object(bfit, "_click",
                           side_effect=lambda lg, hw, p, label:
                               labels.append(label) or True), \
         mock.patch.object(bfit, "_page_now", **page_kw), \
         mock.patch.object(bd, "_echo_boss_wait_settled",
                           return_value=(True, "boss_panel", [])):
        status, detail = bd._echo_boss_fight(logger(), 1)
    return status, detail, clicks, labels
def test_read_ladder_tiers():
    print("[1] 档位解析：只认最左金额列的 4~6 位纯数字")
    items = ladder_items()
    tiers = bd._echo_read_ladder_tiers(items, AMOUNT_REGION)
    check("五档金额全部读到（60000~40000）",
          [t[0] for t in tiers] == [60000, 55000, 50000, 45000, 40000], tiers)
    check("按 y 升序", [t[2] for t in tiers] == sorted(t[2] for t in tiers), tiers)
    check("奖励数量 120/60 不算档位",
          all(t[0] not in (120, 60) for t in tiers), tiers)
    check("当前 71489 不算档位", all(t[0] != 71489 for t in tiers), tiers)
    check("右侧本期最高分贝不在金额列",
          all(t[1] <= AMOUNT_REGION[2] for t in tiers), tiers)
    check("窗口失效（region=None）不猜",
          bd._echo_read_ladder_tiers(items, None) == [], None)

    split = [it for it in items if "当前" not in str(it["text"])]
    split += [
        {"text": "·当前：", "confidence": 1.0, "center": (150, 880)},
        {"text": "71489", "confidence": 1.0, "center": (210, 880)},
    ]
    tiers2 = bd._echo_read_ladder_tiers(split, (0, 302, 240, 907))
    check("当前值被拆条时按邻近剔除", all(t[0] != 71489 for t in tiers2), tiers2)


def test_top_tier():
    print("[2] 顶档：≥3 档才认，取最大值")
    tiers = bd._echo_read_ladder_tiers(ladder_items(), AMOUNT_REGION)
    check("五档 → 顶档 60000", bd._echo_boss_top_tier(tiers) == 60000, tiers)
    three = [(40000, 0, 0), (45000, 0, 1), (50000, 0, 2)]
    check("三档 → 取最大 50000", bd._echo_boss_top_tier(three) == 50000, three)
    check("不足三档 → None（宁打不误判满）",
          bd._echo_boss_top_tier([(60000, 0, 0), (55000, 0, 1)]) is None, None)
    check("空档位 → None", bd._echo_boss_top_tier([]) is None, None)


def test_gate_dynamic():
    print("[3] 分数闸门按面板实际顶档，不再写死 9000")
    status, detail, _, _ = run_boss_fight(ladder_items("71489"), pages=[("battle", [])])
    check("71489 ≥ 60000 → skipped",
          status == "skipped" and "60000" in detail, (status, detail))

    status, detail, _, _ = run_boss_fight(ladder_items("30000"), pages=[("battle", [])])
    check("30000 < 60000 → 继续开打", status == "fought", (status, detail))

    no_tiers = [it for it in ladder_items("71489")
                if str(it["text"]) not in {"60000", "55000", "50000", "45000", "40000"}]
    status, detail, _, _ = run_boss_fight(no_tiers, pages=[("battle", [])])
    check("阶梯读不到 → 不按分数跳过，按开打处理",
          status == "fought", (status, detail))
def test_autoteam_after_start():
    print("[4] 作战开始后弹自动编队 → 点确认 → 进战斗")
    status, detail, clicks, labels = run_boss_fight(
        ladder_items("0"), pages=[("unknown", dialog_frame()), ("battle", [])])
    check("确认后开打成功", status == "fought", (status, detail))
    check("确认按钮点击 OCR center", (1196, 683) in clicks, clicks)
    check("未回编队页时作战开始只点一次",
          sum(1 for x in labels if x.startswith("作战开始")) == 1, labels)

    status, detail, clicks, labels = run_boss_fight(
        ladder_items("0"),
        pages=[("unknown", dialog_frame()), ("team", []), ("battle", [])])
    check("确认后回编队页 → 补点作战开始并开打", status == "fought", (status, detail))
    check("作战开始共点两次（首次 + 补点）",
          sum(1 for x in labels if x.startswith("作战开始")) == 2, labels)

    failures = []
    status, detail, clicks, labels = run_boss_fight(
        ladder_items("0"),
        page_return=("unknown", dialog_frame()), failures=failures)
    check("弹窗反复只确认一次，不死循环",
          status == "failed" and sum(1 for c in clicks if c == (1196, 683)) == 1,
          (status, clicks))
    check("失败原因如实报未进布阵/战斗", "未进布阵/战斗" in detail, detail)
    check("失败落 flow_failures（boss开打）",
          len(failures) == 1 and failures[0][2] == "俱乐部回声猎区:boss开打", failures)


def test_ladder_claim_dynamic():
    print("[5] 阶梯领取：60000~40000 按 y 序点图标")
    clicks = []
    with _fake_bd_time(), \
         mock.patch.object(bd, "_abs_region", return_value=AMOUNT_REGION), \
         mock.patch.object(bd, "_scene_results", return_value=ladder_items()), \
         mock.patch.object(bd, "_pyautogui_click_guarded",
                           side_effect=lambda *a: clicks.append(a)):
        clicked, detail = bd._echo_boss_claim_ladder(logger(), 1)
    check("五档全部点击", clicked == 5, (clicked, detail))
    check("坐标 = 金额 + (+118,+20)，按 y 序",
          clicks == [(257, 344), (261, 469), (262, 592), (262, 715), (261, 838)], clicks)


def main():
    test_read_ladder_tiers()
    test_top_tier()
    test_gate_dynamic()
    test_autoteam_after_start()
    test_ladder_claim_dynamic()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())



