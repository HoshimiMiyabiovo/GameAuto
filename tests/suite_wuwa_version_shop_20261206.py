# -*- coding: utf-8 -*-
"""鸣潮「海市兑换 → 残振珊瑚」随版本买满折扣抽卡道具（2026-12-06）。

背景（2026-12-06 截图 + 定案）：海市兑换的残振珊瑚页有三件 -46% 抽卡道具，
只买两件**金色限定**——浮金波纹（角色活动唤取）+ 铸潮波纹（武器活动唤取），
单价 70（原价 128）、每件限购 7，买满共 980 珊瑚；唤声涡纹是常驻唤取道具不买。

为什么不是 monthly_flow：该商店「部分商品限购次数将随新版本更新重置」，与自然月
无关。一个月里跨一次版本时，月度标记会把新版本的份额误判成「本月已买」；一个月
两个版本时月度标记又只买一次。故复用崩铁「戏言成真」的 version_cycle 门控（更新
日历版本号变化才跑、未开服顺延、日历不可用 42 天 CD 兜底）。

本套件锁：
[1] 「限购：x/7」剩余数解析：新增 pattern 命中，且「不限购」不会误命中；
[2] 日历读取按 app_key 通用化：鸣潮传 WutheringWaves（在日历映射表里），
    崩铁旧入口 _fetch_hsr_update_info 仍走 HonkaiStarRail；
[3] runner 端到端（临时库）：版本变化→跑→写 version_cycle 标记；同版本→跳过；
[4] 接线：WutheringWaves → WUWA_VERSION_SHOP 注册表与 runner 映射，
    且 run_wuwa_version_shop_background 把 app_key 透传给版本周期门控。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_wuwa_version_shop_20261206.py -q
（经 tests/test_suites.py 子进程跑）
"""

import io
import logging
import sys
import tempfile
import unittest.mock as mock
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402

FAILURES = []
RUN_DAY = date(2026, 12, 22)          # 4.0「永明的烬焰」开服日（注入时钟，标记日期可断言）
OPEN_PAST = "2026-12-22T11:05:00+08:00"
OPEN_FUTURE = "2026-12-31T11:05:00+08:00"


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)



def _remain(text):
    from game_auto.runtime.zzz_monthly_shop import _REMAIN_PATTERNS

    for pat in _REMAIN_PATTERNS:
        m = pat.search(text)
        if m:
            return int(m.group(1))
    return None


def test_limit_pattern():
    print("[1] 「限购：x/7」剩余数解析（新增 pattern）")
    check("限购：7/7 → 7", _remain("限购：7/7") == 7, _remain("限购：7/7"))
    check("限购: 0/7 → 0", _remain("限购: 0/7") == 0, _remain("限购: 0/7"))
    check("限购 3/7（OCR 掉冒号）→ 3", _remain("限购 3/7") == 3, _remain("限购 3/7"))
    check("本月限购：5/5 仍走旧口径 → 5", _remain("本月限购：5/5") == 5, _remain("本月限购：5/5"))
    check("「不限购」不误命中", _remain("不限购") is None)
    check("「限购次数随新版本更新重置」不误命中", _remain("部分商品限购次数将随新版本更新重置") is None)


def test_calendar_key_generic():
    print("[2] 日历读取按 app_key 通用化")
    seen = []

    def fake_get_update_info(app_key, **kwargs):
        seen.append(app_key)
        return {"version": "4.0", "open_at": OPEN_PAST}

    with mock.patch("game_auto.services.game_update_calendar.get_update_info",
                    side_effect=fake_get_update_info):
        info = btr._fetch_update_info("WutheringWaves")
        hsr = btr._fetch_hsr_update_info()
    check("鸣潮返回透传", info == {"version": "4.0", "open_at": OPEN_PAST}, info)
    check("鸣潮传 app_key=WutheringWaves", seen[:1] == ["WutheringWaves"], seen)
    check("崩铁旧入口仍传 HonkaiStarRail", seen[1:] == ["HonkaiStarRail"], seen)
    check("崩铁返回值透传", hsr == {"version": "4.0", "open_at": OPEN_PAST})
    from game_auto.services.game_update_calendar import APP_KEY_TO_GAME

    check("WutheringWaves 在日历映射表里（传解析 key 'wuwa' 会恒 None）",
          "WutheringWaves" in APP_KEY_TO_GAME and APP_KEY_TO_GAME["WutheringWaves"] == "wuwa",
          APP_KEY_TO_GAME.get("WutheringWaves"))


def _run_flow_env(tmp: Path, run_flow_result, update_info):
    import game_auto.settings.paths as paths_mod

    calls = {"run_flow": 0}

    def fake_run_flow(*a, **k):
        calls["run_flow"] += 1
        return tuple(run_flow_result)

    with mock.patch.object(btr, "run_flow", side_effect=fake_run_flow), \
         mock.patch.object(paths_mod, "WORKFLOW_DB_PATH", tmp / "workflow.sqlite3"):
        ok, msg = btr._run_version_cycle_flow(
            logging.getLogger("suite"), "WUWA_VERSION_SHOP", "鸣潮海市兑换",
            update_info=update_info, now=datetime(2026, 12, 22, 12, 0, 0),
            app_key="WutheringWaves",
        )
    import game_auto.storage.workflow_db as wdb

    db = wdb.WorkflowDB(str(tmp / "workflow.sqlite3"))
    stored = db.get_task_meta("version_cycle:WUWA_VERSION_SHOP")
    return ok, msg, stored, calls["run_flow"]


def test_runner_end_to_end():
    print("[3] runner 端到端（临时库）：版本变化跑/同版本跳过/失败不写标记")
    info = {"version": "4.0", "open_at": OPEN_PAST}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        ok, msg, stored, n = _run_flow_env(tmp, (True, "残振珊瑚 浮金波纹: 买满（1 轮），铸潮波纹: 买满（1 轮）"), info)
        check("首跑到期执行", ok and n == 1, (ok, n))
        check("成功写标记 版本|日期", stored == f"4.0|{RUN_DAY.isoformat()}", stored)
        ok2, msg2, stored2, n2 = _run_flow_env(tmp, (True, "再次购买"), info)
        check("同版本二次 → 跳过且不启动客户端", ok2 and n2 == 0 and "已购" in msg2, (ok2, n2, msg2))
        ok3, msg3, stored3, n3 = _run_flow_env(tmp, (True, "买满"), {"version": "4.1", "open_at": OPEN_PAST})
        check("下个版本 → 再次到期执行", ok3 and n3 == 1 and stored3 == f"4.1|{RUN_DAY.isoformat()}", (ok3, n3, stored3))
        ok4, msg4, stored4, n4 = _run_flow_env(
            tmp, (True, "x"), {"version": "4.1", "open_at": OPEN_FUTURE})
        check("同版本再次跳过（未开服分支不参与）", ok4 and n4 == 0, (ok4, n4, msg4))


def test_delegation():
    print("[4] run_wuwa_version_shop_background 门控参数透传")
    captured = {}

    def fake_cycle(logger, flow_key, label, **kwargs):
        captured.update({"flow_key": flow_key, "label": label, **kwargs})
        return True, "ok"

    with mock.patch.object(btr, "_run_version_cycle_flow", side_effect=fake_cycle):
        ok, msg = btr.run_wuwa_version_shop_background(logging.getLogger("suite"))
    check("返回透传", ok is True and msg == "ok")
    check("flow_key=WUWA_VERSION_SHOP", captured.get("flow_key") == "WUWA_VERSION_SHOP", captured)
    check("label=鸣潮海市兑换", captured.get("label") == "鸣潮海市兑换", captured)
    check("app_key=WutheringWaves（日历按注册表 app_key 取）",
          captured.get("app_key") == "WutheringWaves", captured)


def test_switch_window_wait():
    print("[5] 切锚窗口等待：默认 45s / 可放宽 / 不超步骤超时")
    from game_auto.runtime.foreground_flow_runner import _switch_window_wait_sec

    check("未配 switch_window_timeout_sec → 45s（旧行为不变）",
          _switch_window_wait_sec({}, 600) == 45, _switch_window_wait_sec({}, 600))
    check("配 180s → 180s（客户端窗口晚出现）",
          _switch_window_wait_sec({"switch_window_timeout_sec": 180}, 600) == 180,
          _switch_window_wait_sec({"switch_window_timeout_sec": 180}, 600))
    check("步骤 timeout 更短时以步骤为准 → 120s",
          _switch_window_wait_sec({"switch_window_timeout_sec": 180}, 120) == 120,
          _switch_window_wait_sec({"switch_window_timeout_sec": 180}, 120))
    check("配置过小也至少等 5s",
          _switch_window_wait_sec({"switch_window_timeout_sec": 1}, 600) == 5,
          _switch_window_wait_sec({"switch_window_timeout_sec": 1}, 600))
    check("步骤 timeout 过小也至少 5s",
          _switch_window_wait_sec({}, 1) == 5, _switch_window_wait_sec({}, 1))


def test_wiring():
    print("[6] 调度接线静态锁")
    check("注册表：WutheringWaves → WUWA_VERSION_SHOP",
          tbr._EXTRA_VERSION_CYCLE_FLOWS.get("WutheringWaves")
          == (("WUWA_VERSION_SHOP", "鸣潮海市兑换"),),
          tbr._EXTRA_VERSION_CYCLE_FLOWS.get("WutheringWaves"))
    check("runner 映射指向新入口",
          tbr._EXTRA_VERSION_CYCLE_RUNNERS.get("WUWA_VERSION_SHOP")
          is btr.run_wuwa_version_shop_background)
    check("崩铁版本商店未被挤掉",
          tbr._EXTRA_VERSION_CYCLE_FLOWS.get("HonkaiStarRail")
          == (("HSR_VERSION_SHOP", "崩铁戏言成真商店"),))
    check("meta 键格式",
          btr.version_cycle_meta_key("WUWA_VERSION_SHOP") == "version_cycle:WUWA_VERSION_SHOP")
    src = (PROJECT_ROOT / "src/game_auto/runtime/task_batch_runner.py").read_text(encoding="utf-8")
    check("日常跑完出口已接（两处出口共用同一函数）",
          src.count("_run_extra_version_cycle_flows(controller, app_key, report, warnings)") >= 2)
    check("收尾补漏已接", "_sweep_pending_version_cycle_flows(controller, report, warnings)" in src)
    check("批次清场已接", "_VERSION_CYCLE_CHECKED.clear()" in src)


def test_select_tab_dynamic_priority():
    print("[7] _select_tab 内容校验模式：OCR 优先 → 中点 → 固定坐标兜底")
    import game_auto.runtime.foreground_flow_runner as ffr
    import game_auto.runtime.monthly_exchange as mx

    step = {
        "tab_between_texts": ["余波珊瑚", "聆听星声"],
        "tab_point_frac": [0.4346, 0.1603],
        "tab_content_markers": ["调频仪", "高级共鸣促剂", "中频蚀语声核"],
    }
    log = logging.getLogger("suite")

    # (a) 4 页签联动期：OCR 命中右移后的「残振珊瑚」，忽略旧的 3 页签固定坐标
    clicks_list = []

    def _rec_click(_hwnd, x, y, clicks=1):
        del clicks
        clicks_list.append((x, y))

    with mock.patch.object(mx, "_content_markers_present", side_effect=[None, "调频仪"]), \
         mock.patch.object(mx, "_locate_ocr", return_value=(1153, 163)), \
         mock.patch.object(mx, "_frac_point", return_value=(834, 173)) as frac_mock, \
         mock.patch.object(mx, "_sleep", return_value=True), \
         mock.patch.object(ffr, "_click_window_local", side_effect=_rec_click):
        ok, msg = mx._select_tab(log, 1, step, "海市兑换", "残振珊瑚", "", (), (), None)
    check("OCR 命中直接点新位置而非旧固定坐标", ok and clicks_list == [(1153, 163)] and frac_mock.call_count == 0,
          (ok, msg, clicks_list, frac_mock.call_count))

    # (b) OCR 认错目标页签文字 → 用相邻页签中点
    clicks_list.clear()

    def _ocr_between(_log, _hwnd, text, _timeout, _stop):
        return {"余波珊瑚": (835, 165), "聆听星声": (1473, 163)}.get(text)

    with mock.patch.object(mx, "_content_markers_present", side_effect=[None, "调频仪"]), \
         mock.patch.object(mx, "_locate_ocr", side_effect=_ocr_between), \
         mock.patch.object(mx, "_frac_point", return_value=(834, 173)) as frac_mock, \
         mock.patch.object(mx, "_sleep", return_value=True), \
         mock.patch.object(ffr, "_click_window_local", side_effect=_rec_click):
        ok, msg = mx._select_tab(log, 1, step, "海市兑换", "残振珊瑚", "", (), (), None)
    check("目标 OCR 失配 → 落相邻中点 (1154, 164)", ok and clicks_list == [(1154, 164)] and frac_mock.call_count == 0,
          (ok, msg, clicks_list, frac_mock.call_count))

    # (c) OCR 与中点都失配 → 回退 tab_point_frac（兼容异环「迷迭兑换」→「迷送兑换」）
    clicks_list.clear()
    with mock.patch.object(mx, "_content_markers_present", side_effect=[None, "资深猎人攻略"]), \
         mock.patch.object(mx, "_locate_ocr", return_value=None), \
         mock.patch.object(mx, "_frac_point", return_value=(846, 172)) as frac_mock, \
         mock.patch.object(mx, "_sleep", return_value=True), \
         mock.patch.object(ffr, "_click_window_local", side_effect=_rec_click):
        ok, msg = mx._select_tab(
            log, 1, {"tab_point_frac": [0.441, 0.16], "tab_content_markers": ["资深猎人攻略"]},
            "迷迭兑换", "迷迭兑换", "", (), (), None,
        )
    check("OCR/中点全失配 → 回退固定比例坐标", ok and clicks_list == [(846, 172)] and frac_mock.call_count == 1,
          (ok, msg, clicks_list, frac_mock.call_count))


def main():
    test_limit_pattern()
    test_calendar_key_generic()
    test_runner_end_to_end()
    test_delegation()
    test_switch_window_wait()
    test_wiring()
    test_select_tab_dynamic_priority()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
