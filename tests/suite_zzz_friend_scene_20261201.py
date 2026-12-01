# -*- coding: utf-8 -*-
"""ZZZ 好友页场景登记 回归（2026-12-01 09:08:59 实跑取证）。

背景：ZZZ_LOGISTICS_MONTHLY 步骤 3「点击后勤商店」模板误命中好友入口
（历史成功坐标 (1360,597)，本次命中 (1629,770)），confirm_type=none 未拦住，
点击后停在手机「我的好友」页；步骤 4 等「哨站后勤」页签 6 分钟超时（#575），
紧接着邦布币流程进来仍在同一页，场景校正 2 轮 unknown 直接失败（#576/#577）。
用户 12-01 拍板：好友页登记进场景表，这页按 ESC 就退回大世界。

覆盖：
  [1] 好友页认领 → 扫描码 ESC → OCR 复核页签词消失 → 下一轮认出大世界
  [2] ESC 两次仍未退出 → 落失败取证（绝不假成功）
  [3] 词表隔离：功能菜单帧/丽都城募帧/大世界帧不触发好友规则
  [4] 接线静态：规则在 unknown 计数前、词表有取证出处、只按 ESC 不点坐标

跑法：.venv\\Scripts\\python.exe -m pytest tests/suite_zzz_friend_scene_20261201.py -q
"""

import io
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from game_auto.runtime import flow_diagnostics as fd  # noqa: E402
from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402
from game_auto.runtime import zzz_scene as zs  # noqa: E402

FAILURES = []
LOG = __import__("logging").getLogger("zzz_friend_test")
LOG.addHandler(__import__("logging").NullHandler())


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} — {detail}", flush=True)
        FAILURES.append(name)


def _rows(*pairs):
    return [
        {"text": t, "confidence": c, "center": (x, y), "box": [x - 40, y - 15, x + 40, y + 15]}
        for t, c, x, y in pairs
    ]


# 2026-12-01 09:08:59 失败帧 OCR（flow_failures #575/#576/#577 逐行转录）
FRIEND_ROWS = _rows(
    ("我的好友", 1.00, 1212, 51), ("添加好友", 1.00, 1463, 50), ("寻找好友", 1.00, 1713, 51),
    ("好友数量5/60", 1.00, 188, 149), ("黑名单", 1.00, 1719, 148),
    ("飘·在线", 0.87, 277, 231), ("神探·前7%", 0.98, 286, 264),
    ("yun云帆船离线『最后登录:今日内』", 0.94, 395, 356),
)
ZZZ_WORLD_ROWS = _rows(("星期四", 0.95, 1800, 80))
ZZZ_MENU_ROWS = _rows(
    ("更多", 1.00, 100, 900), ("助战编队", 1.00, 200, 900), ("邮件", 1.00, 300, 900),
    ("丽都城募", 1.00, 400, 900), ("调频", 1.00, 500, 900),
)
CITY_FUND_ROWS = _rows(
    ("选择奖励", 1.00, 305, 50), ("兑换商店", 1.00, 528, 50),
    ("等级回馈", 1.00, 1283, 50), ("城募赠礼", 1.00, 1727, 51),
)


class FriendMachine:
    """状态机：friends →（ESC）→ world；esc_works=False 时 ESC 不生效。"""

    def __init__(self, esc_works=True):
        self.state = "friends"
        self.esc_works = esc_works
        self.clicks = []
        self.escapes = []
        self.ocr_calls = 0

    def rows(self, logger, hwnd=None, **kwargs):
        self.ocr_calls += 1
        return {"friends": FRIEND_ROWS, "world": ZZZ_WORLD_ROWS}[self.state]

    def template(self, hwnd, template_path, scales, confidences, use_color=False):
        return None  # 好友页不走模板通道

    def click(self, x, y):
        self.clicks.append((int(x), int(y)))

    def escape(self, key, **kwargs):
        self.escapes.append(key)
        if self.state == "friends" and self.esc_works:
            self.state = "world"


def _harness(machine):
    failures = []
    patches = [
        mock.patch.object(zs, "ocr_window_content", side_effect=machine.rows),
        mock.patch.object(zs, "_process_age_sec", return_value=99999.0),
        mock.patch.object(ffr, "_locate_template_in_window", side_effect=machine.template),
        mock.patch.object(ffr, "_pyautogui_click_guarded", side_effect=machine.click),
        mock.patch.object(ffr, "press_key_scancode", side_effect=machine.escape),
        mock.patch.object(fd, "record_failure",
                          side_effect=lambda logger, fk, step, err, **k: failures.append((fk, step, err))),
        mock.patch.object(zs.time, "sleep", lambda *_: None),
        mock.patch("game_auto.runtime.ocr_click_tester._ensure_window_region",
                   lambda hwnd: (0, 0, 1920, 1080)),
    ]
    for p in patches:
        p.start()
    try:
        ok, msg = zs.ensure_main_world(LOG, hwnd=12345, stop_check=lambda: False,
                                       scales=[1.0], confidences=[0.88],
                                       flow_key="ZZZ_BANGBOO_MONTHLY",
                                       context="回放测试")
    finally:
        mock.patch.stopall()
    return ok, msg, failures


def test_friend_page_esc_exit():
    print("[1] 好友页 → 扫描码 ESC → 大世界")
    m = FriendMachine(esc_works=True)
    ok, msg, failures = _harness(m)
    check("回大世界", ok is True and msg == "大世界", f"ok={ok} msg={msg}")
    check("按了一次 ESC", m.escapes == ["escape"], m.escapes)
    check("不点任何坐标（好友页只按 ESC）", m.clicks == [], m.clicks)
    check("零失败取证", not failures, failures)


def test_friend_page_esc_stuck():
    print("[2] ESC 两次仍未退出 → 落取证失败")
    m = FriendMachine(esc_works=False)
    ok, msg, failures = _harness(m)
    check("判定失败", ok is False, f"ok={ok} msg={msg}")
    check("按了两次 ESC", m.escapes == ["escape", "escape"], m.escapes)
    check("不盲点其它坐标", m.clicks == [], m.clicks)
    check("落失败取证一次", len(failures) == 1, failures)
    check("失败原因写明好友页", failures and "好友页" in failures[0][2], failures)


def test_marker_isolation():
    print("[3] 词表隔离")
    menu_hits = zs._count_markers([r["text"] for r in ZZZ_MENU_ROWS], zs.FRIEND_MARKERS)
    fund_hits = zs._count_markers([r["text"] for r in CITY_FUND_ROWS], zs.FRIEND_MARKERS)
    world_hits = zs._count_markers([r["text"] for r in ZZZ_WORLD_ROWS], zs.FRIEND_MARKERS)
    check("功能菜单帧不触发好友规则", menu_hits < 2, menu_hits)
    check("丽都城募帧不触发好友规则", fund_hits < 2, fund_hits)
    check("大世界帧不触发好友规则", world_hits < 2, world_hits)
    friend_hits = zs._count_markers([r["text"] for r in FRIEND_ROWS], zs.FRIEND_MARKERS)
    check("失败帧命中好友规则（≥2 词）", friend_hits >= 2, friend_hits)


def test_wiring_static():
    print("[4] 接线静态")
    zs_src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "zzz_scene.py").read_text(encoding="utf-8")
    check("好友页规则在 unknown 计数前",
          zs_src.index("_count_markers(texts, FRIEND_MARKERS) >= 2")
          < zs_src.index("unknown_streak += 1"))
    check("好友词表有取证出处（我的好友/添加好友/黑名单）",
          all(w in zs.FRIEND_MARKERS for w in ("我的好友", "添加好友", "黑名单")))
    check("退出走 ESC（扫描码），不点坐标",
          "好友页按 ESC 退出" in zs_src and "_exit_friend_page" in zs_src)
    check("ESC 后 OCR 复核页签词消失才认退出",
          "_count_markers(_texts(results), FRIEND_MARKERS) < 2" in zs_src)


def main():
    test_friend_page_esc_exit()
    test_friend_page_esc_stuck()
    test_marker_isolation()
    test_wiring_static()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
