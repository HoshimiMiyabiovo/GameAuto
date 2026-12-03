"""蓝色星原窗口重抓回归（2026-12-02，#607/#620，纯 mock 不碰真实窗口）。

口径：进程存在 ≠ 窗口存在。AZUR_MONTHLY 拉起游戏后 run_flow 按启动 PID 抓到的
常是引导期临时窗口，Unity 起真窗口/换进程承载时它会被关掉——句柄失效不再直接
判「游戏窗口已关闭」，按进程名在预算内重抓可见窗口继续恢复；进程持续缺席超过
宽限才判退出。
"""

from __future__ import annotations

import logging
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import azur_promilia_launcher as azur

LOGGER = logging.getLogger("azur-window-refind-test")


def test_entry_reacquires_window_when_handle_dead():
    """入口句柄已失效：按进程名重抓到真窗口后继续恢复主世界。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(azur, "_hwnd_pid", return_value=1234))
        stack.enter_context(patch.object(azur, "_process_name", return_value=azur.GAME_PROCESS))
        # 调用序：入口判活×3（快路径/误接管分支/原因分支，全 False→失效）→ 循环 3 轮(True)
        stack.enter_context(
            patch.object(azur, "_window_alive", side_effect=[False, False, False, True, True, True])
        )
        stack.enter_context(patch.object(azur, "_window_region", return_value=(0, 0, 960, 540)))
        stack.enter_context(patch.object(azur, "_focus"))
        stack.enter_context(patch.object(azur, "_heartbeat"))
        stack.enter_context(patch.object(azur, "_sleep", return_value=True))
        stack.enter_context(patch.object(azur, "_press_escape", return_value=True))
        stack.enter_context(patch.object(azur, "_iter_game_windows", return_value=[(77, 555, 1920, 1080)]))
        stack.enter_context(
            patch.object(azur, "_match_template", side_effect=[None, (920, 30, 0.99), (920, 30, 0.99)])
        )
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        stack.enter_context(patch.object(azur.time, "monotonic", return_value=0.0))
        ok, message, hwnd, pid = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert ok and message == "已进入主世界", (ok, message)
        assert hwnd == 77 and pid == 555, (hwnd, pid)


def test_entry_fails_fast_when_wrong_process_and_game_not_running():
    """句柄活着但进程不对、游戏进程也没在跑：快速失败，不进入重抓等待。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(azur, "_hwnd_pid", return_value=1234))
        stack.enter_context(patch.object(azur, "_process_name", return_value="notepad.exe"))
        stack.enter_context(patch.object(azur, "_window_alive", return_value=True))
        enum_mock = stack.enter_context(patch.object(azur, "_iter_game_windows", return_value=[]))
        proc_mock = stack.enter_context(patch.object(azur, "_game_process_running", return_value=False))
        hwnd, pid, reason = azur._ensure_game_window(LOGGER, 1, 120.0, None, 15.0)
        assert hwnd is None and pid is None
        assert "窗口进程不是" in reason and "游戏进程未运行" in reason, reason
        enum_mock.assert_not_called()  # 快速失败路径不做窗口枚举
        proc_mock.assert_called_once()


def test_entry_waits_for_window_while_process_running():
    """进程在、窗口还没出（引导期）：预算内轮询，窗口出现即接管。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(azur, "_window_alive", return_value=False))
        stack.enter_context(
            patch.object(azur, "_iter_game_windows", side_effect=[[], [(99, 777, 1920, 1080)]])
        )
        stack.enter_context(patch.object(azur, "_game_process_running", return_value=True))
        stack.enter_context(patch.object(azur, "_sleep", return_value=True))
        stack.enter_context(patch.object(azur, "_heartbeat"))
        stack.enter_context(patch.object(azur.time, "monotonic", side_effect=[0.0, 5.0]))
        hwnd, pid, reason = azur._ensure_game_window(LOGGER, 1, 120.0, None, 15.0)
        assert hwnd == 99 and pid == 777 and reason == "", (hwnd, pid, reason)


def test_process_absent_beyond_grace_reports_exit():
    """进程持续缺席超过宽限：判「游戏进程已退出」，不空等整个预算。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(azur, "_window_alive", return_value=False))
        stack.enter_context(patch.object(azur, "_iter_game_windows", return_value=[]))
        stack.enter_context(patch.object(azur, "_game_process_running", return_value=False))
        stack.enter_context(patch.object(azur, "_sleep", return_value=True))
        stack.enter_context(patch.object(azur, "_heartbeat"))
        stack.enter_context(patch.object(azur.time, "monotonic", side_effect=[0.0, 0.0, 30.0]))
        hwnd, _, reason = azur._ensure_game_window(LOGGER, 1, 120.0, None, 15.0)
        assert hwnd is None
        assert "游戏进程已退出" in reason, reason


def test_budget_exhausted_with_process_alive_reports_window_timeout():
    """进程一直在但窗口始终没出现：预算耗尽报「等待游戏窗口超时」。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(azur, "_window_alive", return_value=False))
        stack.enter_context(patch.object(azur, "_iter_game_windows", return_value=[]))
        stack.enter_context(patch.object(azur, "_game_process_running", return_value=True))
        stack.enter_context(patch.object(azur, "_sleep", return_value=True))
        stack.enter_context(patch.object(azur, "_heartbeat"))
        stack.enter_context(patch.object(azur.time, "monotonic", side_effect=[0.0, 0.0, 200.0]))
        hwnd, _, reason = azur._ensure_game_window(LOGGER, 1, 120.0, None, 15.0)
        assert hwnd is None
        assert "等待游戏窗口超时" in reason and "进程仍在运行" in reason, reason


def test_midloop_handle_death_refinds_and_recovers():
    """恢复循环中句柄失效（引导窗口被 Unity 关掉）：重抓后继续，不再判死。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(azur, "_hwnd_pid", return_value=1234))
        stack.enter_context(patch.object(azur, "_process_name", return_value=azur.GAME_PROCESS))
        # 调用序：入口快路径(True) → 循环第 1 轮(False→重抓，重抓内部再判 3 次 False)
        # → 重抓后 3 轮(True)
        stack.enter_context(
            patch.object(
                azur, "_window_alive",
                side_effect=[True, False, False, False, True, True, True, True],
            )
        )
        stack.enter_context(patch.object(azur, "_window_region", return_value=(0, 0, 960, 540)))
        stack.enter_context(patch.object(azur, "_focus"))
        stack.enter_context(patch.object(azur, "_heartbeat"))
        stack.enter_context(patch.object(azur, "_sleep", return_value=True))
        stack.enter_context(patch.object(azur, "_press_escape", return_value=True))
        stack.enter_context(patch.object(azur, "_iter_game_windows", return_value=[(77, 555, 1920, 1080)]))
        stack.enter_context(
            patch.object(azur, "_match_template", side_effect=[None, (920, 30, 0.99), (920, 30, 0.99)])
        )
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        stack.enter_context(patch.object(azur.time, "monotonic", return_value=0.0))
        ok, message, hwnd, pid = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert ok and message == "已进入主世界", (ok, message)
        assert hwnd == 77 and pid == 555, (hwnd, pid)


def test_refind_budget_step_option_honored():
    """step 的 window_refind_sec 传入重抓预算（入口与循环内重抓共用）。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(azur, "_hwnd_pid", return_value=1234))
        stack.enter_context(patch.object(azur, "_process_name", return_value=azur.GAME_PROCESS))
        stack.enter_context(patch.object(azur, "_window_alive", side_effect=[True, False, True, True]))
        stack.enter_context(patch.object(azur, "_window_region", return_value=(0, 0, 960, 540)))
        stack.enter_context(patch.object(azur, "_focus"))
        stack.enter_context(patch.object(azur, "_heartbeat"))
        stack.enter_context(patch.object(azur, "_sleep", return_value=True))
        ensure_mock = stack.enter_context(
            patch.object(azur, "_ensure_game_window", side_effect=[(1, 1234, ""), (77, 555, "")])
        )
        stack.enter_context(
            patch.object(azur, "_match_template", side_effect=[None, (920, 30, 0.99), (920, 30, 0.99)])
        )
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        stack.enter_context(patch.object(azur.time, "monotonic", return_value=0.0))
        ok, _, hwnd, pid = azur.enter_main_interface(
            LOGGER, 1, {"window_refind_sec": 5}, [1.0], [0.8]
        )
        assert ok and hwnd == 77 and pid == 555
        assert ensure_mock.call_count == 2
        for call in ensure_mock.call_args_list:
            assert call.args[2] == 5.0, call.args


def test_healthy_handle_takes_fast_path_without_enumeration():
    """传入句柄健康：原样接手，全程不碰窗口枚举（既有健康路径零行为变化）。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(azur, "_hwnd_pid", return_value=1234))
        stack.enter_context(patch.object(azur, "_process_name", return_value=azur.GAME_PROCESS))
        stack.enter_context(patch.object(azur, "_window_alive", return_value=True))
        stack.enter_context(patch.object(azur, "_window_region", return_value=(0, 0, 960, 540)))
        stack.enter_context(patch.object(azur, "_focus"))
        stack.enter_context(patch.object(azur, "_heartbeat"))
        stack.enter_context(patch.object(azur, "_sleep", return_value=True))
        enum_mock = stack.enter_context(patch.object(azur, "_iter_game_windows", return_value=[]))
        proc_mock = stack.enter_context(patch.object(azur, "_game_process_running", return_value=False))
        stack.enter_context(
            patch.object(azur, "_match_template", side_effect=[(920, 30, 0.99), (920, 30, 0.99)])
        )
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        ok, message, hwnd, pid = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert ok and message == "已进入主世界" and hwnd == 1 and pid == 1234
        enum_mock.assert_not_called()
        proc_mock.assert_not_called()


def test_iter_game_windows_filters_and_sorts():
    """枚举过滤：只留进程匹配、可见、非零尺寸、非最小化的窗口，按面积降序。"""
    fake_windows = [
        # (hwnd, pid, name, visible, rect, expect_kept)
        (10, 1, azur.GAME_PROCESS, True, (0, 0, 1920, 1080), True),      # 主窗口
        (11, 2, azur.GAME_PROCESS, True, (0, 0, 500, 400), True),        # 引导小窗
        (12, 3, "notepad.exe", True, (0, 0, 1920, 1080), False),         # 进程不符
        (13, 4, azur.GAME_PROCESS, False, (0, 0, 1920, 1080), False),    # 不可见
        (14, 5, azur.GAME_PROCESS, True, (0, 0, 0, 0), False),           # 零尺寸
        (15, 6, azur.GAME_PROCESS, True, (-32000, -32000, -31800, -31840), False),  # 最小化占位
    ]
    name_by_pid = {item[1]: item[2] for item in fake_windows}
    rect_by_hwnd = {item[0]: item[4] for item in fake_windows}
    visible_by_hwnd = {item[0]: item[3] for item in fake_windows}
    pid_by_hwnd = {item[0]: item[1] for item in fake_windows}

    import win32gui
    import win32process

    with ExitStack() as stack:
        stack.enter_context(
            patch.object(azur, "_process_name", side_effect=lambda pid: name_by_pid[pid].lower())
        )
        stack.enter_context(patch.object(win32gui, "IsWindow", return_value=True))
        stack.enter_context(
            patch.object(win32gui, "IsWindowVisible", side_effect=lambda h: visible_by_hwnd[h])
        )
        stack.enter_context(patch.object(win32gui, "GetWindowRect", side_effect=lambda h: rect_by_hwnd[h]))
        stack.enter_context(
            patch.object(
                win32process,
                "GetWindowThreadProcessId",
                side_effect=lambda h: (0, pid_by_hwnd[h]),
            )
        )
        stack.enter_context(
            patch.object(
                win32gui,
                "EnumWindows",
                side_effect=lambda callback, extra: ([callback(h, extra) for h in pid_by_hwnd] and True),
            )
        )
        windows = azur._iter_game_windows()
    kept = [item for item in fake_windows if item[5]]
    assert [w[0] for w in windows] == [item[0] for item in kept], windows
    assert windows[0][0] == 10 and windows[0][2] == 1920  # 面积大的主窗口排前


def main():
    tests = [value for name, value in globals().items() if name.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"ALL PASS ({len(tests)} 组)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
