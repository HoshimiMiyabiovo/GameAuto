# -*- coding: utf-8 -*-
"""鸣潮游戏内「更新完成，游戏即将重启。」模态框点击与窗口重接管回归（2026-12-26）。

事故：2026-12-26 #1051，WUWA_VERSION_SHOP 在步骤 6 只等「正在下载」消失而漏掉
「补丁合成进度49%」，放行进步骤 7「主世界就绪（ESC 唤出终端）」后补丁合成到
100% 在游戏主窗内弹出「提示：更新完成，游戏即将重启。 / 确认」。旧流程没有处理
该弹窗，ESC×12 全被吞掉判失败。

本补丁：新增 ``_handle_wuwa_game_restart_modal`` 与
``_wait_restarted_process_window``，由 ``handle_game_restart_modal`` 控制；命中
后 exact 点「确认」，等旧窗口销毁（或新 PID 窗口先出现）并按目标游戏进程名
重新接管（避免误接管仍在后台存活的 ``launcher_main.exe``），在
``_act_press_key``、``_act_wait_text_absent``、``_locate_step_target`` 三处接线。

本套件锁（纯行为，不读仓库配置）：
[1] ``_wait_restarted_process_window``：旧窗销毁→新 PID 窗口重接管、跳过小闪屏、
    新进程先起直接切换、旧窗未关不误报、缺目标进程名快速返回、stop_check 中断、
    自动从 old_pid 推导进程名。
[2] ``_handle_wuwa_game_restart_modal``：启动器进程跳过、无弹窗零动作、
    命中 exact 点「确认」并重接管、缺「确认」不盲点、点击被拦不空等重启。
[3] ``_act_press_key``：中途弹窗→点确认→接管新窗口并重置按键重试→ESC 成功、
    未重启时不往弹窗盲按、重启次数超上限止损。
[4] ``_act_wait_text_absent``：等待期间弹窗→清零 absent_streak 并切换新窗口继续等。
[5] ``_locate_step_target``：仅 ``handle_game_restart_modal`` 开启且非内建动作时触发。

跑法：.venv\\Scripts\\python.exe tests\\suite_wuwa_game_restart_modal_20261226.py
"""

import io
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _logger():
    log = logging.getLogger("test_wuwa_game_restart_modal")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def test_wait_restarted_window():
    print("[1] _wait_restarted_process_window：旧窗销毁/新 PID/闪屏/超时/停止")
    logger = _logger()

    # 1a 旧窗先死 → 新 PID 出现（跳过小闪屏 → 接管主窗）
    dead_seq = [False, True, True]
    win_by_pid = {200: 2001}
    full_size = {2001: True}
    with mock.patch.object(ffr, "_window_is_dead",
                           side_effect=lambda h: dead_seq.pop(0) if h == 1001 and dead_seq else (h == 1001)), \
         mock.patch.object(ffr, "_find_process_by_exact_name",
                           side_effect=[None, SimpleNamespace(pid=200)]), \
         mock.patch.object(ffr, "_find_window_by_pid",
                           side_effect=lambda p: win_by_pid.get(p)), \
         mock.patch.object(ffr, "_is_full_size_flow_window",
                           side_effect=lambda h: full_size.get(h, False)), \
         mock.patch.object(ffr, "_sleep_interruptible", return_value=True), \
         mock.patch.object(ffr, "_heartbeat_beat"), \
         mock.patch.object(ffr.time, "sleep"):
        res = ffr._wait_restarted_process_window(
            logger, "WUWA_VERSION_SHOP",
            old_hwnd=1001, old_pid=100,
            process_name="Client-Win64-Shipping.exe",
            exit_wait_sec=10, restart_wait_sec=30, settle_sec=0.1,
        )
    check("1a 旧窗销毁后接管新 PID 主窗", res == (2001, 200), res)

    # 1b 旧窗仍在但新 PID 主窗已先出现（并过滤掉小闪屏）
    with mock.patch.object(ffr, "_window_is_dead", return_value=False), \
         mock.patch.object(ffr, "_find_process_by_exact_name",
                           return_value=SimpleNamespace(pid=200)), \
         mock.patch.object(ffr, "_find_window_by_pid", return_value=2002), \
         mock.patch.object(ffr, "_is_full_size_flow_window", side_effect=[False, True]), \
         mock.patch.object(ffr, "_sleep_interruptible", return_value=True), \
         mock.patch.object(ffr, "_heartbeat_beat"), \
         mock.patch.object(ffr.time, "sleep"):
        res = ffr._wait_restarted_process_window(
            logger, "WUWA_VERSION_SHOP",
            old_hwnd=1001, old_pid=100,
            process_name="Client-Win64-Shipping.exe",
            exit_wait_sec=10, restart_wait_sec=30, settle_sec=0.1,
        )
    check("1b 跳过小闪屏后接管新 PID 先起的主窗", res == (2002, 200), res)

    # 1c 旧窗一直未关（exit_wait_sec=0）→ 返回 None 不误报
    with mock.patch.object(ffr, "_window_is_dead", return_value=False), \
         mock.patch.object(ffr, "_find_process_by_exact_name", return_value=None), \
         mock.patch.object(ffr, "_heartbeat_beat"):
        res = ffr._wait_restarted_process_window(
            logger, "WUWA_VERSION_SHOP",
            old_hwnd=1001, old_pid=100,
            process_name="Client-Win64-Shipping.exe",
            exit_wait_sec=0, restart_wait_sec=0, settle_sec=0,
        )
    check("1c 旧窗未关返回 None", res is None, res)

    # 1d process_name 为空时从 old_pid 推导进程名
    seen_names = []
    with mock.patch.object(ffr, "_process_name_of", return_value="client-win64-shipping.exe"), \
         mock.patch.object(ffr, "_window_is_dead", side_effect=lambda h: h == 1001), \
         mock.patch.object(ffr, "_find_process_by_exact_name",
                           side_effect=lambda n: seen_names.append(n) or SimpleNamespace(pid=300)), \
         mock.patch.object(ffr, "_find_window_by_pid", return_value=3001), \
         mock.patch.object(ffr, "_is_full_size_flow_window", return_value=True), \
         mock.patch.object(ffr, "_heartbeat_beat"), \
         mock.patch.object(ffr.time, "sleep"):
        res = ffr._wait_restarted_process_window(
            logger, "WUWA_VERSION_SHOP",
            old_hwnd=1001, old_pid=100,
            process_name="",
            exit_wait_sec=10, restart_wait_sec=30, settle_sec=0,
        )
    check("1d 未传 process_name 时从 old_pid 推导",
          res == (3001, 300) and seen_names == ["client-win64-shipping.exe"], (res, seen_names))

    # 1e 既无 process_name 也取不到 old_pid 进程名 → 立即返回 None
    with mock.patch.object(ffr, "_process_name_of", return_value=""):
        res = ffr._wait_restarted_process_window(
            logger, "WUWA_VERSION_SHOP", old_hwnd=1001, old_pid=None, process_name=""
        )
    check("1e 无目标进程名返回 None", res is None, res)

    # 1f stop_check 立即中断
    with mock.patch.object(ffr, "_window_is_dead", return_value=True), \
         mock.patch.object(ffr, "_stop_requested", return_value=True):
        res = ffr._wait_restarted_process_window(
            logger, "WUWA_VERSION_SHOP",
            old_hwnd=1001, old_pid=100,
            process_name="Client-Win64-Shipping.exe",
            exit_wait_sec=10, restart_wait_sec=30, settle_sec=0,
        )
    check("1f 用户停止返回 None", res is None, res)


def test_handle_restart_modal():
    print("[2] _handle_wuwa_game_restart_modal：检测/exact 点确认/防误点/跳过启动器")
    logger = _logger()

    # 2a 启动器进程直接跳过，不做 OCR
    with mock.patch.object(ffr, "_process_name_of", return_value="launcher_main.exe"), \
         mock.patch.object(ffr, "_ocr_locate_in_window") as ocr:
        res = ffr._handle_wuwa_game_restart_modal(logger, 500, 50, "WUWA_VERSION_SHOP")
    check("2a 启动器进程跳过零 OCR",
          res == (False, 500, 50, False) and not ocr.called, (res, ocr.called))

    # 2b 无弹窗 → False 且不找/不点「确认」
    with mock.patch.object(ffr, "_process_name_of", return_value="client-win64-shipping.exe"), \
         mock.patch.object(ffr, "_window_is_dead", return_value=False), \
         mock.patch.object(ffr, "_ocr_locate_in_window", return_value=None), \
         mock.patch.object(ffr, "_ocr_locate_labeled_in_window") as confirm_ocr, \
         mock.patch.object(ffr, "_click_window_local") as click:
        res = ffr._handle_wuwa_game_restart_modal(logger, 1001, 100, "WUWA_VERSION_SHOP")
    check("2b 无弹窗返回 False 且零确认/点击",
          res == (False, 1001, 100, False) and not confirm_ocr.called and not click.called, res)

    # 2c 命中弹窗 → exact 点「确认」→ 重启接管返回新 hwnd/pid
    with mock.patch.object(ffr, "_process_name_of", return_value="client-win64-shipping.exe"), \
         mock.patch.object(ffr, "_window_is_dead", return_value=False), \
         mock.patch.object(ffr, "_ocr_locate_in_window", return_value=(944, 517)), \
         mock.patch.object(ffr, "_ocr_locate_labeled_in_window",
                           return_value=("确认", (1260, 676))) as confirm_ocr, \
         mock.patch.object(ffr, "_click_window_local", return_value=True) as click, \
         mock.patch.object(ffr, "_wait_restarted_process_window",
                           return_value=(2001, 200)) as wait_restart:
        res = ffr._handle_wuwa_game_restart_modal(
            logger, 1001, 100, "WUWA_VERSION_SHOP",
            restart_process_name="Client-Win64-Shipping.exe",
        )
    check("2c 命中并重接管返回新 hwnd/pid", res == (True, 2001, 200, True), res)
    check("2c 确认按钮用 exact 精确匹配",
          confirm_ocr.call_args.kwargs.get("match_mode") == "exact"
          and confirm_ocr.call_args.args[2] == ["确认"], confirm_ocr.call_args)
    check("2c 点击落在游戏窗口「确认」局部坐标",
          click.call_args.args == (1001, 1260, 676)
          and click.call_args.kwargs.get("background") is False, click.call_args)
    check("2c 重启等待使用目标进程名",
          wait_restart.call_args.kwargs.get("process_name") == "Client-Win64-Shipping.exe",
          wait_restart.call_args)

    # 2d OCR 未找到「确认」 → 不盲点、不等待重启
    with mock.patch.object(ffr, "_process_name_of", return_value="client-win64-shipping.exe"), \
         mock.patch.object(ffr, "_window_is_dead", return_value=False), \
         mock.patch.object(ffr, "_ocr_locate_in_window", return_value=(944, 517)), \
         mock.patch.object(ffr, "_ocr_locate_labeled_in_window", return_value=None), \
         mock.patch.object(ffr, "_click_window_local") as click, \
         mock.patch.object(ffr, "_wait_restarted_process_window") as wait_restart:
        res = ffr._handle_wuwa_game_restart_modal(logger, 1001, 100, "WUWA_VERSION_SHOP")
    check("2d 缺「确认」不盲点",
          res == (True, 1001, 100, False) and not click.called and not wait_restart.called, res)

    # 2e 点击被防护闸拦下 → 不空等重启
    with mock.patch.object(ffr, "_process_name_of", return_value="client-win64-shipping.exe"), \
         mock.patch.object(ffr, "_window_is_dead", return_value=False), \
         mock.patch.object(ffr, "_ocr_locate_in_window", return_value=(944, 517)), \
         mock.patch.object(ffr, "_ocr_locate_labeled_in_window", return_value=("确认", (1260, 676))), \
         mock.patch.object(ffr, "_click_window_local", return_value=False), \
         mock.patch.object(ffr, "_wait_restarted_process_window") as wait_restart:
        res = ffr._handle_wuwa_game_restart_modal(logger, 1001, 100, "WUWA_VERSION_SHOP")
    check("2e 点击被拦不空等重启",
          res == (True, 1001, 100, False) and not wait_restart.called, res)


def test_press_key_integration():
    print("[3] _act_press_key：中途重启后切新窗口继续按 ESC")
    step = {
        "name": "主世界就绪（ESC 唤出终端）",
        "action": "press_key",
        "key": "escape",
        "verify_texts": ["商城", "终端"],
        "verify_timeout_sec": 0.05,
        "max_attempts": 2,
        "switch_window_to_process_on_appear": "Client-Win64-Shipping.exe",
    }
    ctx = ffr._StepActionContext(
        logger=_logger(),
        flow_key="WUWA_VERSION_SHOP",
        step=step,
        name=step["name"],
        step_no=7,
        hwnd=1001,
        pid=100,
        scales=[1.0],
        confidences=[0.9],
        stop_check=None,
        flow_cfg={"handle_game_restart_modal": True},
    )

    # 3a 第 1 轮未见终端；第 2 轮先命中弹窗→重启接管 2001/200 并重置 attempt→新窗口按 ESC 见到终端
    modal_seq = [
        (False, 1001, 100, False),
        (True, 2001, 200, True),
        (False, 2001, 200, False),
    ]
    focused = []
    ocr_hwnds = []

    def fake_ocr(logger, hwnd, texts, *a, **k):
        ocr_hwnds.append(hwnd)
        return (500, 500) if hwnd == 2001 else None

    with mock.patch.object(ffr, "_handle_wuwa_game_restart_modal",
                           side_effect=lambda *a, **k: modal_seq.pop(0)), \
         mock.patch.object(ffr, "_focus_window", side_effect=lambda h: focused.append(h)), \
         mock.patch.object(ffr, "press_key_scancode") as press, \
         mock.patch.object(ffr, "_ocr_locate_in_window", side_effect=fake_ocr), \
         mock.patch.object(ffr.time, "sleep"):
        ok, msg, new_hwnd, new_pid = ffr._act_press_key(ctx)
    check("3a 重启接管后成功唤出终端", ok is True and new_hwnd == 2001 and new_pid == 200,
          (ok, msg, new_hwnd, new_pid))
    check("3a 切换新窗口后重新 focus 且后续 OCR 针对新窗口",
          2001 in focused and 2001 in ocr_hwnds, (focused, ocr_hwnds))
    check("3a 按了 2 次 ESC（弹窗那轮没盲按）", press.call_count == 2, press.call_count)

    # 3b 弹窗出现但未完成重启 → 不往弹窗里盲按 ESC
    with mock.patch.object(ffr, "_handle_wuwa_game_restart_modal",
                           return_value=(True, 1001, 100, False)), \
         mock.patch.object(ffr, "_focus_window"), \
         mock.patch.object(ffr, "press_key_scancode") as press, \
         mock.patch.object(ffr, "_sleep_interruptible", return_value=True):
        ok, msg, new_hwnd, new_pid = ffr._act_press_key(ctx)
    check("3b 弹窗未消时不盲按 ESC", ok is False and press.call_count == 0, (ok, press.call_count))

    # 3c 反复重启超过 max_game_restarts 上限 → 止损失败
    ctx_limit = ffr._StepActionContext(**{**ctx.__dict__, "step": {**step, "max_game_restarts": 1}})
    with mock.patch.object(ffr, "_handle_wuwa_game_restart_modal",
                           side_effect=[(True, 2001, 200, True), (True, 3001, 300, True)]), \
         mock.patch.object(ffr, "_focus_window"), \
         mock.patch.object(ffr, "press_key_scancode"):
        ok, msg, new_hwnd, new_pid = ffr._act_press_key(ctx_limit)
    check("3c 重启次数超上限止损",
          ok is False and "超过上限" in msg and new_hwnd == 3001, (ok, msg, new_hwnd))


def test_wait_text_absent_integration():
    print("[4] _act_wait_text_absent：弹窗期间清零 absent_streak 并接管新窗口")
    step = {
        "name": "等待游戏内资源下载完成",
        "action": "wait_text_absent",
        "target_text": "正在下载",
        "absent_confirm_rounds": 2,
        "poll_interval_sec": 1,
        "timeout_sec": 60,
    }
    ctx = ffr._StepActionContext(
        logger=_logger(),
        flow_key="WUWA_VERSION_SHOP",
        step=step,
        name=step["name"],
        step_no=6,
        hwnd=1001,
        pid=100,
        scales=[1.0],
        confidences=[0.9],
        stop_check=None,
        flow_cfg={"handle_game_restart_modal": True},
    )
    # 轮 1: 无弹窗 + 未见「正在下载」(streak=1)
    # 轮 2: 命中弹窗重启接管 2001/200 (streak 清零!)
    # 轮 3: 无弹窗 + 未见「正在下载」(streak=1)
    # 轮 4: 无弹窗 + 未见「正在下载」(streak=2 → 放行)
    modal_seq = [
        (False, 1001, 100, False),
        (True, 2001, 200, True),
        (False, 2001, 200, False),
        (False, 2001, 200, False),
    ]
    ocr_hwnds = []

    def fake_ocr(logger, hwnd, texts, *a, **k):
        ocr_hwnds.append(hwnd)
        return None

    with mock.patch.object(ffr, "_handle_wuwa_game_restart_modal",
                           side_effect=lambda *a, **k: modal_seq.pop(0)), \
         mock.patch.object(ffr, "_window_rect", return_value=(0, 0, 1920, 1080)), \
         mock.patch.object(ffr, "_focus_window"), \
         mock.patch.object(ffr, "_ocr_locate_in_window", side_effect=fake_ocr), \
         mock.patch.object(ffr.time, "sleep"):
        ok, msg, new_hwnd, new_pid = ffr._act_wait_text_absent(ctx)
    check("4 弹窗清零连续计次并在新窗口重新确认 2 轮后放行",
          ok is True and new_hwnd == 2001 and new_pid == 200 and ocr_hwnds == [1001, 2001, 2001],
          (ok, msg, new_hwnd, new_pid, ocr_hwnds))


def test_locate_step_wiring():
    print("[5] _locate_step_target 接线：仅开关开启且非内建动作时触发")
    step = {
        "name": "登录页确认（点击连接）",
        "action": "click_template",
        "template": "assets/templates/wuwa/login_click_connect.png",
        "target_text": "点击连接",
        "switch_window_to_process_on_appear": "Client-Win64-Shipping.exe",
        "timeout_sec": 10,
    }
    patches = [
        mock.patch.object(ffr, "_stop_requested", return_value=False),
        mock.patch.object(ffr, "_heartbeat_beat"),
        mock.patch.object(ffr, "_follow_process_window", return_value=None),
        mock.patch.object(ffr, "_refresh_flow_window", side_effect=lambda pid, current_hwnd, **k: current_hwnd),
        mock.patch.object(ffr, "_recover_flow_window", return_value=(None, None)),
        mock.patch.object(ffr, "_window_available_for_ocr", return_value=True),
        mock.patch.object(ffr, "_focus_window"),
        mock.patch.object(ffr, "_locate_template_in_window", return_value=(100, 100)),
    ]
    for enabled in (True, False):
        cfg = {"handle_game_restart_modal": True} if enabled else {}
        spec = ffr._parse_step_spec(
            step, cfg, "WUWA_VERSION_SHOP", 4, 4,
            flow_ocr_match_mode="exact", flow_ocr_debug=False, flow_enable_ocr=True,
        )
        regions = {4: (1, 2, 3, 4)}
        with mock.patch.object(ffr, "_handle_wuwa_game_restart_modal",
                               return_value=(True, 2001, 200, True)) as guard:
            for p in patches:
                p.start()
            try:
                res = ffr._locate_step_target(
                    _logger(), "WUWA_VERSION_SHOP", cfg, spec,
                    hwnd=1001, pid=100,
                    window_title_keywords=["鸣潮"],
                    window_process_names=["launcher_main.exe"],
                    step_local_region=regions,
                    scales=[1.0], confidences=[0.9],
                    stop_check=None,
                )
            finally:
                for p in patches:
                    p.stop()
        check(f"5 开关={enabled} 守卫调用次数", guard.call_count == int(enabled), guard.call_count)
        if enabled:
            check("5 开启时更新 hwnd/pid 并清 local_region",
                  res.hwnd == 2001 and res.pid == 200 and 4 not in regions, (res, regions))
        else:
            check("5 关闭时保持原 hwnd/pid", res.hwnd == 1001 and res.pid == 100, res)


def main():
    test_wait_restarted_window()
    test_handle_restart_modal()
    test_press_key_integration()
    test_wait_text_absent_integration()
    test_locate_step_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
