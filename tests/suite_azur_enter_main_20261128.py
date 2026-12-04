"""蓝色星原 ok-ap 进主世界移植回归（2026-11-28，纯合成画面与 mock）。"""

from __future__ import annotations

import logging
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.games import get_profile
from game_auto.runtime import azur_promilia_launcher as azur
from game_auto.runtime.foreground_flow_runner import _BUILTIN_ACTIONS, _dispatch_step_action

LOGGER = logging.getLogger("azur-enter-main-test")


def _common_patches(stack: ExitStack, *, process_name=azur.GAME_PROCESS):
    stack.enter_context(patch.object(azur, "_hwnd_pid", return_value=1234))
    stack.enter_context(patch.object(azur, "_process_name", return_value=process_name))
    stack.enter_context(patch.object(azur, "_window_alive", return_value=True))
    # 2026-12-02 窗口重抓口径：入口句柄失效/进程不符时会按进程名枚举重抓，
    # 打桩成「无候选窗口 + 游戏进程未运行」，让旧用例继续走快速失败路径。
    stack.enter_context(patch.object(azur, "_iter_game_windows", return_value=[]))
    stack.enter_context(patch.object(azur, "_game_process_running", return_value=False))
    stack.enter_context(patch.object(azur, "_window_region", return_value=(0, 0, 960, 540)))
    stack.enter_context(patch.object(azur, "_focus"))
    stack.enter_context(patch.object(azur, "_heartbeat"))
    stack.enter_context(patch.object(azur, "_sleep", return_value=True))
    stack.enter_context(patch.object(azur, "_press_escape", return_value=True))
    stack.enter_context(patch.object(azur, "_click", return_value=True))
    # 2026-12-04 标题页/空转熔断：默认关掉，避免测试去跑真实 OCR 与真实截屏。
    stack.enter_context(patch.object(azur, "_click_title_entry", return_value=False))
    stack.enter_context(patch.object(azur, "_frame_signature", return_value=None))


def test_templates_and_action_registration():
    expected = {
        "char_button.png": (23, 31),
        "menu_backpack.png": (18, 23),
        "shop_check.png": (40, 39),
        "active_daily_check.png": (39, 26),
        "big_month_card_check.png": (67, 69),
        "login_out.png": (29, 25),
        "confirm_button.png": (24, 21),
        "confirm_button_2.png": (23, 20),
        "confirm_button_3.png": (24, 19),
        "claim_popup.png": (49, 32),
    }
    for filename, size in expected.items():
        with Image.open(Path(azur.TEMPLATE_DIR) / filename) as image:
            assert image.size == size, (filename, image.size)
    assert "azur_enter_main" in _BUILTIN_ACTIONS

    profile = get_profile("AzurPromilia")
    assert profile is not None
    # "--headless" 而非 "-h"：ok-script 的 ok/util/logger.py 有一个默认
    # add_help=True 的 argparse 会把 "-h" 当成 --help 抢先消费并 SystemExit(0)，
    # 脚本在 import 阶段就退（2026-11-29 实跑空等 600s 记「启动超时」）。
    assert profile.default_app["launcher_params"] == ["-t", "DailyTask", "--headless", "-e"]
    assert "prelaunch_flow" not in profile.default_app


def test_white_mask_matches_main_icon_and_rejects_blank_frame():
    shot = Image.new("RGB", (960, 540), (18, 24, 32))
    with Image.open(azur.MAIN_TEMPLATE) as template:
        icon = template.convert("RGB").resize((12, 16), Image.Resampling.LANCZOS)
    shot.paste(icon, (916, 22))

    with patch.object(azur, "_window_region", return_value=(0, 0, 960, 540)), patch(
        "game_auto.runtime.ocr_click_tester.grab_screen",
        side_effect=lambda region: shot.crop((region[0], region[1], region[0] + region[2], region[1] + region[3])),
    ):
        hit = azur._match_template(1, azur.MAIN_TEMPLATE, azur.MAIN_ROI, [0.5], 0.80, "white")
        assert hit is not None and hit[2] >= 0.80, hit
        assert 910 <= hit[0] <= 940 and 15 <= hit[1] <= 50, hit

    blank = Image.new("RGB", (960, 540), (18, 24, 32))
    with patch.object(azur, "_window_region", return_value=(0, 0, 960, 540)), patch(
        "game_auto.runtime.ocr_click_tester.grab_screen",
        side_effect=lambda region: blank.crop((region[0], region[1], region[0] + region[2], region[1] + region[3])),
    ):
        assert azur._match_template(1, azur.MAIN_TEMPLATE, azur.MAIN_ROI, [0.5], 0.80, "white") is None


def test_already_in_main_requires_two_consecutive_hits():
    with ExitStack() as stack:
        _common_patches(stack)
        match = stack.enter_context(
            patch.object(azur, "_match_template", return_value=(920, 30, 0.99))
        )
        subpage = stack.enter_context(patch.object(azur, "_known_subpage"))
        popup = stack.enter_context(patch.object(azur, "_handle_popup"))
        escape = stack.enter_context(patch.object(azur, "_press_escape"))
        ok, message, _, _ = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert ok and message == "已进入主世界"
        assert match.call_count == 2
        subpage.assert_not_called()
        popup.assert_not_called()
        escape.assert_not_called()


def test_known_subpage_uses_escape_before_popup_handling():
    with ExitStack() as stack:
        _common_patches(stack)
        stack.enter_context(patch.object(azur, "_match_template", side_effect=[None, (920, 30, 0.99), (920, 30, 0.99)]))
        stack.enter_context(patch.object(azur, "_known_subpage", side_effect=["商店", None]))
        popup = stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        escape = stack.enter_context(patch.object(azur, "_press_escape"))
        ok, _, _, _ = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert ok
        escape.assert_called_once_with(LOGGER, 1)
        popup.assert_not_called()


def test_login_popup_clicks_window_center_only_before_first_main():
    with patch.object(azur, "_window_region", return_value=(10, 20, 960, 540)), patch.object(
        azur, "_match_template", return_value=(930, 520, 0.95)
    ) as match, patch.object(azur, "_click") as click:
        assert azur._handle_popup(LOGGER, 1, [1.0], 0.80, logged_in=False) is True
        click.assert_called_once_with(1, (490, 290))
        assert match.call_args.args[1] == azur.LOGIN_TEMPLATE

    with patch.object(azur, "_match_template", return_value=None) as match, patch.object(
        azur, "_click"
    ) as click:
        assert azur._handle_popup(LOGGER, 1, [1.0], 0.80, logged_in=True) is False
        assert all(call.args[1] != azur.LOGIN_TEMPLATE for call in match.call_args_list)
        click.assert_not_called()


def test_confirm_and_claim_popups_use_distinct_actions():
    with patch.object(azur, "_match_template", side_effect=[None, (300, 200, 0.93)]) as match, patch.object(
        azur, "_click"
    ) as click:
        assert azur._handle_popup(LOGGER, 1, [1.0], 0.80, logged_in=True) is True
        click.assert_called_once_with(1, (300, 200, 0.93))
        assert match.call_args_list[1].args[1].endswith("confirm_button_2.png")

    with patch.object(azur, "_window_region", return_value=(0, 0, 960, 540)), patch.object(
        azur, "_match_template", side_effect=[None, None, None, (480, 270, 0.99)]
    ), patch.object(azur, "_click") as click:
        assert azur._handle_popup(LOGGER, 1, [1.0], 0.80, logged_in=True) is True
        expected = (int(960 * azur.CLAIM_CLOSE_RATIO[0]), int(540 * azur.CLAIM_CLOSE_RATIO[1]))
        click.assert_called_once_with(1, expected)
        assert expected[1] > 450


def test_unknown_page_uses_escape_then_main():
    with ExitStack() as stack:
        _common_patches(stack)
        stack.enter_context(patch.object(azur, "_match_template", side_effect=[None, (920, 30, 0.99), (920, 30, 0.99)]))
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        escape = stack.enter_context(patch.object(azur, "_press_escape"))
        ok, _, _, _ = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert ok
        escape.assert_called_once_with(LOGGER, 1)


def test_timeout_returns_failure_without_fake_success():
    with ExitStack() as stack:
        _common_patches(stack)
        stack.enter_context(patch.object(azur, "_match_template", return_value=None))
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        stack.enter_context(patch.object(azur.time, "monotonic", side_effect=[0.0, 0.0, 2.0]))
        ok, message, _, _ = azur.enter_main_interface(LOGGER, 1, {"timeout_sec": 1}, [1.0], [0.8])
        assert not ok and "超时" in message


def test_stop_and_wrong_process_do_not_click_or_press_keys():
    with ExitStack() as stack:
        _common_patches(stack)
        match = stack.enter_context(patch.object(azur, "_match_template"))
        escape = stack.enter_context(patch.object(azur, "_press_escape"))
        ok, message, _, _ = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8], stop_check=lambda: True)
        assert not ok and "停止" in message
        match.assert_not_called()
        escape.assert_not_called()

    with ExitStack() as stack:
        _common_patches(stack, process_name="notepad.exe")
        match = stack.enter_context(patch.object(azur, "_match_template"))
        escape = stack.enter_context(patch.object(azur, "_press_escape"))
        ok, message, _, _ = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert not ok and "窗口进程不是" in message
        match.assert_not_called()
        escape.assert_not_called()


def test_esc_can_be_disabled_for_loading_screens():
    with ExitStack() as stack:
        _common_patches(stack)
        stack.enter_context(patch.object(azur, "_match_template", side_effect=[None, (920, 30, 0.99), (920, 30, 0.99)]))
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        escape = stack.enter_context(patch.object(azur, "_press_escape"))
        ok, _, _, _ = azur.enter_main_interface(LOGGER, 1, {"esc": False}, [1.0], [0.8])
        assert ok
        escape.assert_not_called()


def test_click_converts_nonzero_window_coords_and_honors_block():
    with patch.object(azur, "_window_region", return_value=(10, 20, 960, 540)), patch(
        "game_auto.runtime.foreground_flow_runner._click_window_local", return_value=True
    ) as click:
        assert azur._click(1, (300, 400)) is True
        click.assert_called_once_with(1, 290, 380)

    with patch.object(azur, "_window_region", return_value=(10, 20, 960, 540)), patch(
        "game_auto.runtime.foreground_flow_runner._click_window_local", return_value=False
    ):
        assert azur._click(1, (300, 400)) is False

    with patch.object(azur, "_window_region", return_value=(10, 20, 960, 540)), patch.object(
        azur, "_match_template", return_value=(930, 520, 0.95)
    ), patch.object(azur, "_click", return_value=False):
        assert azur._handle_popup(LOGGER, 1, [1.0], 0.80, logged_in=False) is False


def test_escape_is_blocked_when_game_is_not_foreground():
    with patch.object(azur, "_foreground_ready", side_effect=[False, False]), patch.object(
        azur, "_focus"
    ), patch("game_auto.runtime.foreground_flow_runner.press_key_scancode") as press:
        assert azur._press_escape(LOGGER, 1) is False
        press.assert_not_called()

    with patch.object(azur, "_foreground_ready", return_value=True), patch(
        "game_auto.runtime.foreground_flow_runner.press_key_scancode"
    ) as press:
        assert azur._press_escape(LOGGER, 1) is True
        press.assert_called_once_with("escape")


def test_subpage_matching_never_falls_back_to_full_window():
    with patch.object(azur, "_match_template", return_value=None) as match:
        assert azur._known_subpage(LOGGER, 1, [1.0], 0.80) is None
        assert match.call_count == len(azur.SUBPAGE_TEMPLATES)
        for call in match.call_args_list:
            filename = Path(call.args[1]).name
            assert call.args[2] == azur.SUBPAGE_ROIS[filename]
            assert call.args[2] != (0.0, 0.0, 1.0, 1.0)


def test_dispatch_updates_window_and_propagates_failure():
    kwargs = dict(
        logger=LOGGER,
        flow_key="AZUR_TEST",
        step={},
        name="进入主世界",
        step_no=1,
        action="azur_enter_main",
        hwnd=1,
        pid=111,
        scales=[1.0],
        confidences=[0.8],
        stop_check=None,
    )
    with patch(
        "game_auto.runtime.azur_promilia_launcher.enter_main_interface",
        return_value=(True, "已进入主世界", 2, 222),
    ):
        assert _dispatch_step_action(**kwargs) == (True, "", 2, 222)

    with patch(
        "game_auto.runtime.azur_promilia_launcher.enter_main_interface",
        return_value=(False, "等待主世界超时", 1, 111),
    ):
        ok, message, _, _ = _dispatch_step_action(**kwargs)
        assert not ok and "等待主世界超时" in message


def main():
    tests = [value for name, value in globals().items() if name.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"ALL PASS ({len(tests)} 组)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
