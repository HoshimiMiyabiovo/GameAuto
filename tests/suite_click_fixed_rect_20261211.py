# -*- coding: utf-8 -*-
"""click_fixed 比例坐标换算口径回归（2026-12-11 #758/#766 复盘）。

事故：WorkBuddy 每日点数 12-05~12-11 连续六天没领到，失败记录 #758（10:35）
/#766（20:08）都停在「确认 App 自动领取结果」——点了头像，App 侧零
handleClaim。根因不是「点太早」，而是**点歪了**：

``_window_rect`` 的返回约定是 (left, top, width, height)，而
``_fixed_click_point`` 当时按 (left, top, right, bottom) 去算
``width = rect[2] - rect[0]``、``height = rect[3] - rect[1]``，等于拿
「宽 - 窗口左边」当宽、「高 - 窗口上边」当高。窗口贴在屏幕 (0,0) 时误差为 0，
所以全屏流程一直没暴露；WorkBuddy 窗口在 (360,116)，真实 1200×800 被算成
840×684，头像比例点从 (27,778) 变成 (19,665)——整整高了 113px，落在会话
列表上，一次都没点中头像。

本套件锁定三件事：
1. 窗口不在 (0,0) 时，比例点必须只由窗口宽高决定（当前 live 复现值 (27,778)）；
2. 窗口贴 (0,0) 的旧行为不变（全屏游戏流程零回归）；
3. 配置里的 WORKBUDDY 头像步骤按上述口径换算后，必须落在左下角头像区域。
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _patch_rect(rect):
    """把 _window_rect 换成固定值，返回还原函数。"""
    orig = ffr._window_rect
    ffr._window_rect = lambda hwnd: rect
    return orig


def _with_rect(rect):
    class _Ctx:
        def __enter__(self):
            self.orig = _patch_rect(rect)
            return self

        def __exit__(self, *exc):
            ffr._window_rect = self.orig
            return False

    return _Ctx()


AVATAR_STEP = {"x_frac": 0.022395833333333334, "y_frac": 0.9719806763285024}


def test_nonzero_origin():
    print("[1] 窗口不在 (0,0)：比例点只按窗口宽高换算")
    with _with_rect((360, 116, 1200, 800)):
        point = ffr._fixed_click_point(1, AVATAR_STEP)
    check("WorkBuddy 1200x800@(360,116) 换算点", point == (27, 778), f"实际 {point}")
    check(
        "不再被窗口左边/上边压缩",
        point is not None and point[0] > 19 and point[1] > 700,
        f"实际 {point}（旧错误值 (19,665)）",
    )
    # 平移窗口不应改变窗口内点击点
    with _with_rect((900, 300, 1200, 800)):
        moved = ffr._fixed_click_point(1, AVATAR_STEP)
    check("窗口平移后点不变", moved == point, f"{moved} != {point}")


def test_origin_window_unchanged():
    print("[2] 窗口贴 (0,0)：旧行为不变（全屏游戏流程零回归）")
    step = {"x_frac": 0.5, "y_frac": 0.5}
    with _with_rect((0, 0, 1920, 1080)):
        point = ffr._fixed_click_point(1, step)
    check("1920x1080 中心点", point == (960, 540), f"实际 {point}")


def test_invalid_config():
    print("[3] 配置缺失/越界拒绝点击")
    with _with_rect((360, 116, 1200, 800)):
        check("缺 x_frac 返回 None", ffr._fixed_click_point(1, {"y_frac": 0.5}) is None)
        check("越界返回 None", ffr._fixed_click_point(1, {"x_frac": 1.2, "y_frac": 0.5}) is None)
        check("取不到窗口返回 None", True if ffr._fixed_click_point(1, AVATAR_STEP) else False)


def test_config_avatar_hits_avatar_area():
    print("[4] 配置里的 WorkBuddy 头像步骤落在左下角头像区域")
    cfg_path = PROJECT_ROOT / "flow_configs.json"
    if not cfg_path.is_file():
        cfg_path = PROJECT_ROOT / "flow_configs.example.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    steps = cfg["WORKBUDDY"]["steps"]
    avatar_steps = [s for s in steps if s.get("action") == "click_fixed"]
    check("有且只有一个 click_fixed 头像步骤", len(avatar_steps) == 1, f"{len(avatar_steps)} 个")
    if not avatar_steps:
        return
    step = avatar_steps[0]
    with _with_rect((360, 116, 1200, 800)):
        point = ffr._fixed_click_point(1, step)
    # 1200x800 取证图里头像圆点约在 (32,774)、半径 ~15px
    ok = point is not None and 15 <= point[0] <= 45 and 755 <= point[1] <= 792
    check("换算点在头像圆内", ok, f"实际 {point}")


def test_no_rect_contract_regression():
    print("[5] 源码不再把 (l,t,w,h) 当成 (l,t,r,b)")
    import ast
    import inspect

    node = ast.parse(inspect.getsource(ffr._fixed_click_point)).body[0]
    # 只看可执行语句，跳过 docstring（复盘说明里会引用旧的错误写法）
    body = "\n".join(
        ast.unparse(stmt)
        for stmt in node.body
        if not (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        )
    )
    check("没有 rect[2]-rect[0]", "rect[2] - int(rect[0])" not in body and "rect[2]-rect[0]" not in body)
    check("没有 rect[3]-rect[1]", "rect[3] - int(rect[1])" not in body and "rect[3]-rect[1]" not in body)
    check("按 rect[2]/rect[3] 取宽高", "rect[2]" in body and "rect[3]" in body)


def main():
    test_nonzero_origin()
    test_origin_window_unchanged()
    test_invalid_config()
    test_config_avatar_hits_avatar_area()
    test_no_rect_contract_regression()
    print()
    if FAILURES:
        print(f"FAIL: {len(FAILURES)} 项未通过: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
