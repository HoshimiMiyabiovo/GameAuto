"""蓝色星原标题页兜底 + 子页两帧确认 + 空转熔断回归（2026-12-04，#651）。

背景：2026-12-04 11:13 月商店经官方启动器拉起游戏后，游戏停在标题页
「开始旅程」，`azur_enter_main` 没有标题页分支；同时 12×13 的
`commission_check.png` 在标题页底部合规文字/动态背景上刷出 0.83~1.06 的
假阳性，把标题页认成「委托子页」，于是 900s 里只顾按 ESC（标题页不吃 ESC），
最后记「等待主世界超时（900s）」，本月星轨兑换没买。

本套件覆盖三处修复：①标题页 OCR 点击；②子页两帧同位置确认 + 分数上限
+ 表内阈值直接生效；③连续 ESC 且画面无变化时提前失败取证。
"""

from __future__ import annotations

import json
import logging
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import azur_promilia_launcher as azur

LOGGER = logging.getLogger("azur-titlepage-test")


def _common_patches(stack: ExitStack):
    stack.enter_context(patch.object(azur, "_hwnd_pid", return_value=1234))
    stack.enter_context(patch.object(azur, "_process_name", return_value=azur.GAME_PROCESS))
    stack.enter_context(patch.object(azur, "_window_alive", return_value=True))
    stack.enter_context(patch.object(azur, "_iter_game_windows", return_value=[]))
    stack.enter_context(patch.object(azur, "_game_process_running", return_value=False))
    stack.enter_context(patch.object(azur, "_window_region", return_value=(0, 0, 1920, 1080)))
    stack.enter_context(patch.object(azur, "_focus"))
    stack.enter_context(patch.object(azur, "_heartbeat"))
    stack.enter_context(patch.object(azur, "_sleep", return_value=True))
    stack.enter_context(patch.object(azur, "_press_escape", return_value=True))
    stack.enter_context(patch.object(azur.time, "monotonic", return_value=0.0))


def test_title_page_clicked_before_escape():
    """未识别页面先尝试标题页「开始旅程」，点到就不按 ESC。"""
    with ExitStack() as stack:
        _common_patches(stack)
        stack.enter_context(
            patch.object(azur, "_match_template", side_effect=[None, (920, 30, 0.99), (920, 30, 0.99)])
        )
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        title = stack.enter_context(patch.object(azur, "_click_title_entry", return_value=True))
        escape = stack.enter_context(patch.object(azur, "_press_escape"))
        ok, message, _, _ = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert ok and message == "已进入主世界", (ok, message)
        title.assert_called_once()
        escape.assert_not_called()


def test_title_entry_uses_ocr_point_and_window_local_click():
    """标题页命中走窗口局部坐标点击（OCR 返回的就是局部坐标）。"""
    with patch.object(azur, "_title_entry_hit", return_value=("开始旅程", (955, 883))), patch.object(
        azur, "_click_local", return_value=True
    ) as click:
        assert azur._click_title_entry(LOGGER, 1, azur.TITLE_ENTRY_TEXTS) is True
        click.assert_called_once_with(1, (955, 883))

    with patch.object(azur, "_title_entry_hit", return_value=None), patch.object(
        azur, "_click_local"
    ) as click:
        assert azur._click_title_entry(LOGGER, 1, azur.TITLE_ENTRY_TEXTS) is False
        click.assert_not_called()

    with patch.object(azur, "_title_entry_hit", return_value=("开始旅程", (955, 883))), patch.object(
        azur, "_click_local", return_value=False
    ), patch.object(azur, "_match_template", return_value=None):
        assert azur._click_title_entry(LOGGER, 1, azur.TITLE_ENTRY_TEXTS) is False


def test_title_texts_come_from_step():
    """step.title_texts 可覆盖默认词表（版本改了文案只改配置）。"""
    with ExitStack() as stack:
        _common_patches(stack)
        stack.enter_context(patch.object(azur, "_match_template", return_value=None))
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        title = stack.enter_context(patch.object(azur, "_click_title_entry", return_value=False))
        stack.enter_context(patch.object(azur, "_press_escape", return_value=True))
        stack.enter_context(patch.object(azur, "_frame_signature", return_value=None))
        # 只跑一轮就靠 time 退出：monotonic 第二次调用已经越过 deadline
        stack.enter_context(patch.object(azur.time, "monotonic", side_effect=[0.0, 0.0, 999.0]))
        ok, message, _, _ = azur.enter_main_interface(
            LOGGER, 1, {"timeout_sec": 5, "title_texts": ["进入游戏"]}, [1.0], [0.8]
        )
        assert not ok and "超时" in message
        assert title.call_args.args[2] == ["进入游戏"], title.call_args


def test_title_check_can_be_disabled():
    with ExitStack() as stack:
        _common_patches(stack)
        stack.enter_context(patch.object(azur, "_match_template", return_value=None))
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        title = stack.enter_context(patch.object(azur, "_click_title_entry", return_value=False))
        stack.enter_context(patch.object(azur, "_frame_signature", return_value=None))
        stack.enter_context(patch.object(azur.time, "monotonic", side_effect=[0.0, 0.0, 999.0]))
        azur.enter_main_interface(LOGGER, 1, {"timeout_sec": 5, "title_check": False}, [1.0], [0.8])
        title.assert_not_called()


def _fake_matches(hits_by_name):
    def fake(hwnd, template_path, roi, scales, threshold, mask_mode=None):
        for needle, hits in hits_by_name.items():
            if needle in str(template_path):
                return hits.pop(0) if isinstance(hits, list) else hits
        return None

    return fake


def test_subpage_needs_two_frames_at_same_position():
    """首帧命中只算候选，下一帧同位置才认领（#651 的假阳性就是位置来回跳）。"""
    state = {"hit": None}
    hits = [(606, 1021, 0.93), (608, 1019, 0.92)]
    with patch.object(azur, "_match_template", side_effect=_fake_matches({"commission_check": hits})):
        assert azur._known_subpage(LOGGER, 1, [1.0], 0.80, state) is None
        assert state["hit"][0] == "委托"
        assert azur._known_subpage(LOGGER, 1, [1.0], 0.80, state) == "委托"


def test_subpage_jittering_position_is_rejected_forever():
    state = {"hit": None}
    hits = [(606, 1021, 0.83), (780, 1041, 0.92), (730, 1063, 0.90), (682, 1041, 0.84)]
    with patch.object(azur, "_match_template", side_effect=_fake_matches({"commission_check": hits})):
        assert [azur._known_subpage(LOGGER, 1, [1.0], 0.80, state) for _ in range(4)] == [None] * 4


def test_subpage_rejects_mask_degenerate_score():
    """掩膜匹配会冒出 >1 的分数（实测 1.06），这种一律当噪声。"""
    state = {"hit": None}
    with patch.object(
        azur, "_match_template", side_effect=_fake_matches({"active_daily_check": (846, 85, 1.06)})
    ) as match:
        assert azur._known_subpage(LOGGER, 1, [1.0], 0.80, state) is None
        assert azur._known_subpage(LOGGER, 1, [1.0], 0.80, state) is None
        assert state["hit"] is None
        commission_calls = [
            call for call in match.call_args_list if "commission_check" in str(call.args[1])
        ]
        assert commission_calls


def test_subpage_page_threshold_is_not_capped_by_step_threshold():
    """表里的 0.90 必须真正生效，不能再被 step 的 0.80 用 min() 压回。"""
    with patch.object(azur, "_match_template", return_value=None) as match:
        azur._known_subpage(LOGGER, 1, [1.0], 0.80, {"hit": None})
    commission = [c for c in match.call_args_list if "commission_check" in str(c.args[1])]
    assert commission and commission[0].args[4] == 0.90, commission[0].args


def test_stall_guard_fails_fast_when_frame_frozen():
    """连续 8 次 ESC 画面一点没变：提前失败取证，而不是空耗 timeout。"""
    frozen = np.zeros(azur.STALL_FRAME_SIZE, dtype=np.uint8)
    with ExitStack() as stack:
        _common_patches(stack)
        stack.enter_context(patch.object(azur, "_match_template", return_value=None))
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        stack.enter_context(patch.object(azur, "_click_title_entry", return_value=False))
        escape = stack.enter_context(patch.object(azur, "_press_escape", return_value=True))
        stack.enter_context(patch.object(azur, "_frame_signature", return_value=frozen))
        ok, message, _, _ = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert not ok
        assert "画面无变化" in message, message
        assert escape.call_count == azur.STALL_ESC_LIMIT, escape.call_count


def test_stall_guard_keeps_going_when_frame_changes():
    """画面在动（转场/加载）就重置计数，不误杀。"""
    frames = iter([np.zeros(azur.STALL_FRAME_SIZE, dtype=np.uint8), np.full(azur.STALL_FRAME_SIZE, 255, np.uint8)])
    with ExitStack() as stack:
        _common_patches(stack)
        stack.enter_context(
            patch.object(azur, "_match_template", side_effect=[None] * 8 + [(920, 30, 0.99), (920, 30, 0.99)])
        )
        stack.enter_context(patch.object(azur, "_known_subpage", return_value=None))
        stack.enter_context(patch.object(azur, "_handle_popup", return_value=False))
        stack.enter_context(patch.object(azur, "_click_title_entry", return_value=False))
        escape = stack.enter_context(patch.object(azur, "_press_escape", return_value=True))
        stack.enter_context(
            patch.object(azur, "_frame_signature", side_effect=lambda hwnd: next(frames))
        )
        ok, message, _, _ = azur.enter_main_interface(LOGGER, 1, {}, [1.0], [0.8])
        assert ok and message == "已进入主世界", (ok, message)
        assert escape.call_count == 8, escape.call_count


def test_frame_unchanged_unit():
    a = np.zeros(azur.STALL_FRAME_SIZE, dtype=np.uint8)
    b = np.zeros(azur.STALL_FRAME_SIZE, dtype=np.uint8)
    b[0, :] = 255  # 只有 1/36 行变化，低于 5% 阈值
    c = np.full(azur.STALL_FRAME_SIZE, 255, dtype=np.uint8)
    assert azur._frame_unchanged(a, b) is True
    assert azur._frame_unchanged(a, c) is False
    assert azur._frame_unchanged(None, a) is False
    assert azur._frame_unchanged(a, None) is False


def test_azur_monthly_entry_step_timeout_shortened_and_synced():
    """步骤 3 的 900s → 240s，本地与 example 两份配置必须一致。"""
    local = json.loads((PROJECT_ROOT / "flow_configs.json").read_text(encoding="utf-8"))
    example = json.loads((PROJECT_ROOT / "flow_configs.example.json").read_text(encoding="utf-8"))
    local_step = local["AZUR_MONTHLY"]["steps"][2]
    example_step = example["AZUR_MONTHLY"]["steps"][2]
    assert local_step["action"] == "azur_enter_main"
    assert local_step["timeout_sec"] == 240, local_step["timeout_sec"]
    assert local_step == example_step


def test_title_texts_and_stall_constants_are_wired():
    assert "开始旅程" in azur.TITLE_ENTRY_TEXTS
    assert azur.SUBPAGE_CONFIRM_TOLERANCE_PX >= 1
    assert azur.STALL_ESC_LIMIT >= 2
    thresholds = {item[0]: item[3] for item in azur.SUBPAGE_TEMPLATES}
    assert thresholds["委托"] >= 0.88, thresholds
    assert thresholds["日常活跃"] >= 0.86, thresholds


def main():
    tests = [value for name, value in globals().items() if name.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"ALL PASS ({len(tests)} 组)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
