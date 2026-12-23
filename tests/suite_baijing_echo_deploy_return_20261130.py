# -*- coding: utf-8 -*-
"""白荆回廊回声猎区：战斗退回布阵页不再空等 480s（2026-11-30 #560）。

现场：节点 B 开战约 2 分钟后角色阵亡、游戏回到布阵页（不是「任务失败+推荐您」
战败页），旧 `_echo_wait_battle_settled` 把 deploy 当"还在打"，空等到 480s 超时
才报「战斗未收敛」，随后布阵页也没登记场景，拟合回归/角色试玩/外勤赠礼全被拖挂。
补丁：战斗开始后离开过布阵页又回去 = 本轮没打赢，立即判失败；开场 30s 仍停在
布阵页 = 根本没开打，也立即判失败。正常胜利回图路径不变。

跑法：.venv\\Scripts\\python.exe tests\\suite_baijing_echo_deploy_return_20261130.py
"""

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_echo as be  # noqa: E402
import game_auto.runtime.baijing_fitting as bf  # noqa: E402

LOG = logging.getLogger("echo-deploy-return-test")
FAILS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  PASS {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {extra}")


class FakeTime:
    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += float(s)


def _run(pages, deadline_sec=480.0, map_ok=True):
    fake = FakeTime()
    seq = list(pages)
    state = {"i": 0}

    def page_now(logger, hwnd):
        i = min(state["i"], len(seq) - 1)
        state["i"] += 1
        return seq[i], [{"text": f"page={seq[i]}", "confidence": 0.9, "center": (0, 0)}]

    saved = (be.time, be._sleep, bf._page_now, be._echo_map_confirmed, be._echo_result_frame,
             be._echo_defeat_frame)
    be.time = fake
    be._sleep = lambda s, stop_check=None: (fake.sleep(s) or True)
    bf._page_now = page_now
    be._echo_map_confirmed = lambda items: map_ok and "page=map" in str(items)
    be._echo_result_frame = lambda items: False
    be._echo_defeat_frame = lambda items: False
    try:
        ok, reason, _items = be._echo_wait_battle_settled(
            LOG, 1, None, fake.time() + deadline_sec
        )
    finally:
        (be.time, be._sleep, bf._page_now, be._echo_map_confirmed,
         be._echo_result_frame, be._echo_defeat_frame) = saved
    return ok, reason, fake.t - 1000.0


def test_battle_back_to_deploy_fails_fast():
    print("[1] 开战后回到布阵页：立即判失败，不空等 480s")
    ok, reason, elapsed = _run(["battle", "deploy"])
    check("判失败", ok is False, ok)
    check("原因带「布阵页」", "布阵页" in reason, reason)
    check("秒级返回（<60s）", elapsed < 60, elapsed)


def test_stuck_deploy_from_start_fails():
    print("[2] 一直停在布阵页：30s 后判未开打，不空等 480s")
    ok, reason, elapsed = _run(["deploy"])
    check("判失败", ok is False, ok)
    check("原因带「布阵页」", "布阵页" in reason, reason)
    check("30s 过线即收（<60s）", elapsed < 60, elapsed)


def test_victory_to_map_still_ok():
    print("[3] 正常打赢回猎区地图：路径不变")
    ok, reason, elapsed = _run(["battle", "map"])
    check("判成功", ok is True, ok)
    check("原因 map", reason == "map", reason)


def main():
    test_battle_back_to_deploy_fails_fast()
    test_stuck_deploy_from_start_fails()
    test_victory_to_map_still_ok()
    print(f"\n{'FAILED: ' + ', '.join(FAILS) if FAILS else 'ALL PASS'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
