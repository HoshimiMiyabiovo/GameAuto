# -*- coding: utf-8 -*-
"""白荆回廊回声猎区 boss：已打过后的每日「快速降噪」扫荡 + 返回 OCR 修复（2026-12-27）。

事故（用户 12-27 23:32 实拍两张）：「不协和音·鱼叉将军」面板显示 50 级已完成、
本期最高分贝 19687、今日降噪分贝 0，右下「快速降噪 / 重新降噪」都在场；旧闸门
把「重新降噪/快速降噪在场」一律当「本期已打过，只领奖励」skip，扫荡一次没点。
同日 13:32 日志还暴露 UI 改版后「返回」被挪到最左（x≈0.05），旧比例兜底
0.101 点到按钮外 → 阶梯领完「未能回到猎区地图，跳过左下奖励领取」还判 failed。

本套件锁：
[1] 今日降噪分贝读取：与本期最高分贝双列并排不串列；合条/千分位逗号；
[2] 闸门：今日分贝已 > 0 → 幂等跳过不重点；无快速降噪 → skipped 只领奖励；
    今日 0 + 快速降噪 → 点 OCR center → 结算/总结/回面板 → 今日分贝 > 0 = swept；
    直接回面板刷新 / 扫荡后回地图重开面板 两条落点都验到账；
[3] 确认弹窗（确认+取消 同帧）点「确认」；弹窗反复最多点两次不死循环；
[4] 点完 10s 今日分贝仍为 0 → 当帧重新定位重点一次（只一次），仍 0 → 落
    flow_failures「俱乐部回声猎区:boss快速降噪」报 failed，不假成功；
[5] 返回按钮：面板帧 OCR「返回」(x≈95) 优先点击成功且不走旧比例兜底；
    认不到才走比例兜底；boss 链路 swept 计入 success 且 swept=True。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_baijing_echo_boss_quick_sweep_20261227.py -q
"""

import io
import logging
import sys
import unittest.mock as mock
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.baijing_echo as bd  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  <- {detail}" if not ok and detail is not None else ""))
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


def fake_clock():
    ft = FakeTime()
    return (
        ft,
        mock.patch.object(bd, "time", ft),
        mock.patch.object(bd, "_sleep", lambda s, stop_check=None: (ft.sleep(s) or True)),
    )


def logger():
    return logging.getLogger("suite_baijing_echo_boss_quick_sweep")


def panel_frame(today="0", top="19687"):
    """2026-12-27 用户实拍转录（1919x1079）：已完成面板 + 快速降噪/重新降噪 + 两个分贝。"""
    return [
        {"text": "不协和音·鱼叉将军", "confidence": 1.0, "center": (754, 695)},
        {"text": "已完成", "confidence": 1.0, "center": (845, 742)},
        {"text": "快速降噪", "confidence": 1.0, "center": (1390, 945)},
        {"text": "重新降噪", "confidence": 1.0, "center": (1728, 944)},
        {"text": "本期最高分贝", "confidence": 1.0, "center": (1559, 580)},
        {"text": top, "confidence": 1.0, "center": (1561, 618)},
        {"text": "今日降噪分贝", "confidence": 1.0, "center": (1766, 580)},
        {"text": today, "confidence": 1.0, "center": (1768, 620)},
        {"text": "个人声量奖励", "confidence": 1.0, "center": (180, 240)},
    ]


def map_frame():
    return [
        {"text": "回声猎区", "confidence": 1.0, "center": (313, 231)},
        {"text": "重置时间剩余5天", "confidence": 1.0, "center": (312, 326)},
        {"text": "猎区累计分贝奖励", "confidence": 1.0, "center": (209, 1015)},
    ]


def result_frame():
    return [
        {"text": "作战完成", "confidence": 1.0, "center": (1450, 260)},
        {"text": "有效分贝：", "confidence": 1.0, "center": (1250, 505)},
        {"text": "总分贝", "confidence": 1.0, "center": (1440, 755)},
    ]


def summary_frame(with_back=False):
    items = [
        {"text": "出战队伍", "confidence": 1.0, "center": (175, 224)},
        {"text": "本轮分贝", "confidence": 1.0, "center": (1090, 845)},
        {"text": "重新降噪", "confidence": 1.0, "center": (1440, 948)},
    ]
    if with_back:
        items.append({"text": "返回", "confidence": 1.0, "center": (95, 50)})
    return items


def confirm_dialog_frame():
    return [
        {"text": "快速降噪", "confidence": 1.0, "center": (960, 450)},
        {"text": "确认", "confidence": 1.0, "center": (1196, 683)},
        {"text": "取消", "confidence": 1.0, "center": (762, 683)},
    ]


def run_sweep(frames, panel=None, stop_check=None, failures=None, open_panel_ok=True):
    """跑一遍 _echo_boss_quick_sweep（帧序列打桩），返回 (status, detail, clicks, ratios)。"""
    clicks, ratios = [], []
    failure_kw = (
        {"side_effect": lambda *a, **k: failures.append(a)}
        if failures is not None else {"return_value": None}
    )
    ft, p_time, p_sleep = fake_clock()
    with p_time, p_sleep, \
         mock.patch.object(bd, "_scene_results", side_effect=list(frames)), \
         mock.patch.object(bd, "_pyautogui_click_guarded",
                           side_effect=lambda *a: clicks.append(a)), \
         mock.patch.object(bd, "_click_ratio",
                           side_effect=lambda lg, hw, ratio, label="":
                               ratios.append(label) or True), \
         mock.patch.object(bd, "_record_step_failure", **failure_kw), \
         mock.patch.object(bd, "_echo_boss_open_panel", return_value=open_panel_ok):
        status, detail = bd._echo_boss_quick_sweep(
            logger(), 1, panel if panel is not None else panel_frame(), stop_check
        )
    return status, detail, clicks, ratios


def test_read_today_score():
    print("[1] 今日降噪分贝读取（与本期最高分贝双列并排不串列）")
    frame = panel_frame()
    check("今日降噪分贝 0 / 本期最高分贝 19687 各读各的",
          bd._echo_read_today_score(frame) == 0 and bd._echo_read_top_score(frame) == 19687,
          (bd._echo_read_today_score(frame), bd._echo_read_top_score(frame)))

    # 今日值缺失：隔壁本期值 dx≈200 在 80 窗口外，不串
    no_today_val = [it for it in frame if it["text"] != "0"]
    check("今日值缺失不串读隔壁本期最高分贝",
          bd._echo_read_today_score(no_today_val) is None,
          bd._echo_read_today_score(no_today_val))

    merged = [it for it in frame if it["text"] != "今日降噪分贝"]
    merged.append({"text": "今日降噪分贝：19875", "confidence": 0.95, "center": (1766, 580)})
    check("label 与数字合条 → 正则直读",
          bd._echo_read_today_score(merged) == 19875, bd._echo_read_today_score(merged))

    comma = panel_frame(today="19,875")
    check("千分位逗号（19,875）→ 19875",
          bd._echo_read_today_score(comma) == 19875, bd._echo_read_today_score(comma))

    check("面板没有今日降噪分贝字样 → None",
          bd._echo_read_today_score([{"text": "不协和音", "confidence": 1.0, "center": (1, 1)}])
          is None)


def test_gate_cases():
    print("[2] 闸门：已降噪幂等跳过 / 无快速降噪跳过 / 今日 0 → 扫荡并验到账")
    # a) 今日降噪分贝已是正数 → 跳过、零点击
    status, detail, clicks, _ = run_sweep([], panel=panel_frame(today="19875"))
    check("今日已降噪 → skipped 且不点快速降噪",
          status == "skipped" and "今日已降噪" in detail and clicks == [], (status, detail, clicks))

    # b) 面板只有重新降噪 → skipped 只领奖励
    no_quick = [it for it in panel_frame() if it["text"] != "快速降噪"]
    status, detail, clicks, _ = run_sweep([], panel=no_quick)
    check("无快速降噪 → skipped 只领奖励且零点击",
          status == "skipped" and "已打过" in detail and clicks == [], (status, detail, clicks))

    # c) 今日 0 → 点快速降噪 → 结算页 → 总结页（带 OCR 返回）→ 回面板今日 19875 = swept
    status, detail, clicks, ratios = run_sweep(
        [result_frame(), summary_frame(with_back=True), panel_frame(today="19875")]
    )
    check("扫荡成功 → swept 且 detail 带今日降噪分贝 19875",
          status == "swept" and "19875" in detail, (status, detail))
    check("第一下点的是 OCR「快速降噪」center (1390,945)",
          clicks and clicks[0] == (1390, 945), clicks)
    check("结算页按 boss 战同款点空白",
          "回声猎区快速降噪结算页点空白" in ratios, ratios)
    check("总结页「返回」走 OCR center (95,50)，不走旧比例兜底",
          (95, 50) in clicks
          and not any("总结页点返回" in r for r in ratios), (clicks, ratios))

    # d) 扫荡直接留在面板刷新数字（无结算页）
    status, detail, clicks, _ = run_sweep([panel_frame(today="19875")])
    check("面板原地刷新今日分贝 → swept",
          status == "swept" and clicks == [(1390, 945)], (status, detail, clicks))

    # e) 扫荡后直接回地图 → 重开面板读到今日分贝更新 = swept
    status, detail, clicks, _ = run_sweep([map_frame(), panel_frame(today="19875")])
    check("扫荡回地图 → 重开面板验到账 swept",
          status == "swept" and "19875" in detail, (status, detail))


def test_confirm_dialog():
    print("[3] 确认弹窗：点确认后照常扫荡成功；弹窗反复只点两次")
    status, detail, clicks, _ = run_sweep(
        [confirm_dialog_frame(), panel_frame(today="19875")]
    )
    check("确认框点 (1196,683) 后 swept",
          status == "swept" and (1196, 683) in clicks, (status, detail, clicks))

    failures = []
    status, detail, clicks, _ = run_sweep(
        [confirm_dialog_frame()] * 200, failures=failures
    )
    confirm_clicks = sum(1 for c in clicks if c == (1196, 683))
    check("弹窗反复最多点「确认」%d 次" % bd.ECHO_BOSS_QUICK_CONFIRM_MAX,
          confirm_clicks == bd.ECHO_BOSS_QUICK_CONFIRM_MAX, confirm_clicks)
    check("确认后始终不收敛 → failed 并落取证",
          status == "failed" and len(failures) == 1
          and failures[0][2] == "俱乐部回声猎区:boss快速降噪", (status, failures))


def test_retry_and_failure():
    print("[4] 点完 10s 分贝仍 0 → 重新定位重点一次；仍 0 报 failed 落证据")
    failures = []
    status, detail, clicks, _ = run_sweep(
        [panel_frame(today="0")] * 80, failures=failures
    )
    quick_clicks = [c for c in clicks if c == (1390, 945)]
    check("「快速降噪」共点两次（首次 + 到点重定位补点一次）",
          len(quick_clicks) == 2, clicks)
    check("分贝始终 0 → failed 且说明未更新",
          status == "failed" and "未更新" in detail, (status, detail))
    check("失败落 flow_failures step 正确",
          len(failures) == 1 and failures[0][2] == "俱乐部回声猎区:boss快速降噪", failures)

    # 回地图重开面板失败 → failed（无法验证到账，不假成功）
    failures = []
    status, detail, _, _ = run_sweep([map_frame()], failures=failures, open_panel_ok=False)
    check("回地图重开面板失败 → failed 落证据",
          status == "failed" and "重开 boss 面板失败" in detail
          and len(failures) == 1, (status, detail, failures))


def test_click_back_and_wiring():
    print("[5] 返回 OCR 优先 / 比例兜底；boss 链路 swept 计入 success")
    clicks, ratios = [], []
    with mock.patch.object(bd, "_pyautogui_click_guarded",
                           side_effect=lambda *a: clicks.append(a)), \
         mock.patch.object(bd, "_click_ratio",
                           side_effect=lambda lg, hw, ratio, label="":
                               ratios.append((ratio, label)) or True):
        ok = bd._echo_click_back(logger(), 1, summary_frame(with_back=True), "测试返回")
    check("OCR 命中「返回」→ 点 (95,50)、返回 True、不走比例兜底",
          ok is True and clicks == [(95, 50)] and ratios == [], (ok, clicks, ratios))

    clicks, ratios = [], []
    with mock.patch.object(bd, "_pyautogui_click_guarded",
                           side_effect=lambda *a: clicks.append(a)), \
         mock.patch.object(bd, "_click_ratio",
                           side_effect=lambda lg, hw, ratio, label="":
                               ratios.append((ratio, label)) or True):
        ok = bd._echo_click_back(logger(), 1, summary_frame(with_back=False), "测试返回")
    check("未读到「返回」→ 退回实测比例兜底 0.101",
          ok is False and clicks == [] and ratios == [(bd.ECHO_BOSS_BACK_FALLBACK, "测试返回")],
          (ok, clicks, ratios))

    # 接线：swept + 阶梯 + 回图（补点返回）+ 分贝奖励 → success & swept=True
    with mock.patch.object(bd, "_echo_boss_fight",
                           return_value=("swept", "boss：本期已打过，快速降噪完成（今日降噪分贝 19875）")), \
         mock.patch.object(bd, "_echo_boss_claim_ladder",
                           return_value=(5, "声量阶梯点击 5 档")), \
         mock.patch.object(bd, "_scene_results", return_value=panel_frame()), \
         mock.patch.object(bd, "_echo_click_back", return_value=True), \
         mock.patch.object(bd, "_echo_wait_map",
                           side_effect=[(False, [], ""), (True, map_frame(), "2026-12-31")]), \
         mock.patch.object(bd, "_echo_map_rewards_claim",
                           return_value=(True, "猎区累计分贝奖励已一键领取")), \
         mock.patch.object(bd, "_record_step_failure", return_value=None):
        out = bd._echo_boss_and_map_rewards(logger(), 1)
    check("swept 链路 status=success 且 swept=True",
          out["status"] == "success" and out["swept"] is True and out["fought"] is False, out)
    check("detail 串起扫荡/阶梯/分贝奖励",
          "快速降噪完成" in out["detail"] and "声量阶梯" in out["detail"]
          and "一键领取" in out["detail"], out["detail"])


def main():
    test_read_today_score()
    test_gate_cases()
    test_confirm_dialog()
    test_retry_and_failure()
    test_click_back_and_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
