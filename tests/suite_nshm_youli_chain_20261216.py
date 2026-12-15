# -*- coding: utf-8 -*-
"""逆水寒「日课游历 → 战令」串跑回归（2026-12-16 建立）。

用户在 12-16 定下口径：游历是日课的一个分支，**排在战令之前**。这条链接进
`AutomationController._run_post_launch_hooks` 的 `nshm` 分支后，同一个任务里
按「登录接管 → 游历 → 战令」串行。本套件覆盖这条链的编排与归因：

1. `nshm_youli.load_daily_step`：从流程配置里挑 `action == nshm_youli` 那一步
   并返回副本；流程缺失 / `enabled: false` / 没有该步骤 / 读取抛异常 一律返回
   None（调用方据此跳过，不当失败）；
2. 顺序：先游历后战令，两条共用同一个窗口句柄，都拿得到停止回调，成功也清进程；
3. 预算：步骤没写 `timeout_sec` 时用 `CHAIN_TIMEOUT_SEC` 兜底并回写进步骤，
   写了就透传、写坏值回落默认；`CHAIN_TIMEOUT_SEC` 必须低于任务心跳 600s 阈值
   （否则串跑会把任务判成卡死）；战令预算仍走 `post_launch_ingame_flow_timeout`；
4. 归因：游历失败仍继续领战令、状态写「游历失败(...)」；战令单独失败写
   「战令领取失败(...)」；两条都失败用「；」连起来；状态行不带 OCR 摘要；
   游历抛异常被收成失败而不是炸掉战令；
5. 跳过：`NSHM_DAILY` 未配置/被禁用时不调游历，整体按战令判定；
6. 停止：用户停止 / 看门狗止损 的收口，其它游戏的 `post_launch_ingame_flow`
   不受影响（返回 None 进监控）；
7. 心跳：`nshm_youli._sleep`（模块唯一的等待打点处）期间会续任务心跳，
   且仍能被停止标志打断；
8. 看板链：`NSHM_DAILY` 配了 `nshm_daily` 时先跑看板再领战令，共用 hwnd；
   看板预算兜底/透传/坏值回落，失败/异常不拦战令，状态写「日课失败(...)」，
   没有看板步骤时退回旧游历路径；
9. 回赞链：`NSHM_LIKE_BACK` 配了 `nshm_like_back` 时排在战令之后，共用 hwnd；
   预算默认/透传/坏值回落，失败/异常不连坐前两条，未配置/禁用跳过且整体成功；
10. 默认配置仍把逆水寒路由进这条链。

全部打桩：不读 `flow_configs.json`（配置内容不参与回归断言）、不碰真实窗口 /
OCR / 鼠标键盘，也不写生产库。
"""

import logging
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_youli as yo  # noqa: E402

FAILURES = []
# 失败路径上模块会打 WARNING/ERROR，断言看的是返回值与状态文案，不让这些日志
# 经 lastResort 处理器刷到 stderr 淹没 PASS/FAIL
LOG = logging.getLogger("nshm_youli_chain_test")
LOG.setLevel(logging.CRITICAL)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


# ── 桩 ────────────────────────────────────────────────────────────────────


def _install(*, youli_step=None, youli_result=None, pass_result=None, hwnd=777,
             board_step=None, board_result=None, like_step=None, like_result=None):
    """把钩子依赖的入口换成桩，返回 (调用记录, 还原函数)。

    youli_step / board_step / like_step 为 None 表示「流程未配置」（对应
    `load_*_step` 回 None）；board_step 非空时钩子优先走日课看板，旧游历路径
    不应再被调用。结果传 Exception 时对应桩会抛出，用来验异常收口。
    """
    from game_auto.runtime import nshm_battle_pass as bp
    from game_auto.runtime import nshm_daily as nd
    from game_auto.runtime import nshm_launcher as nl
    from game_auto.runtime import nshm_like_back as lb

    youli_result = (True, "游历完成：小镇收菜完成") if youli_result is None else youli_result
    pass_result = (True, "战令领取完成：已回主世界") if pass_result is None else pass_result
    like_result = (
        (True, "回赞完成：今日 4 条，新回赞 4 条，已赞跳过 0 条")
        if like_result is None else like_result
    )
    calls = {"order": [], "youli": None, "pass": None, "load": 0,
             "board": None, "board_load": 0, "like": None, "like_load": 0}

    def fake_load(logger=None):
        calls["load"] += 1
        return None if youli_step is None else dict(youli_step)

    def fake_board_load(logger=None):
        calls["board_load"] += 1
        return None if board_step is None else dict(board_step)

    def fake_like_load(logger=None):
        calls["like_load"] += 1
        return None if like_step is None else dict(like_step)

    def fake_board(logger, hwnd_=0, step=None, *, scales=None, confidences=None,
                   stop_check=None):
        calls["order"].append("board")
        calls["board"] = {
            "hwnd": hwnd_,
            "step": dict(step or {}),
            "has_stop": callable(stop_check),
        }
        if isinstance(board_result, Exception):
            raise board_result
        return board_result if board_result is not None else (True, "日课完成：领取 3 次")

    def fake_youli(logger, hwnd_=0, step=None, *, scales=None, confidences=None, stop_check=None):
        calls["order"].append("youli")
        calls["youli"] = {
            "hwnd": hwnd_,
            "step": dict(step or {}),
            "has_stop": callable(stop_check),
        }
        if isinstance(youli_result, Exception):
            raise youli_result
        return youli_result

    def fake_pass(logger, hwnd_=0, *, stop_check=None, timeout_sec=0.0):
        calls["order"].append("pass")
        calls["pass"] = {
            "hwnd": hwnd_,
            "timeout": timeout_sec,
            "has_stop": callable(stop_check),
        }
        if isinstance(pass_result, Exception):
            raise pass_result
        return pass_result

    def fake_like(logger, hwnd_=0, step=None, *, scales=None, confidences=None,
                  stop_check=None):
        calls["order"].append("like")
        calls["like"] = {
            "hwnd": hwnd_,
            "step": dict(step or {}),
            "has_stop": callable(stop_check),
        }
        if isinstance(like_result, Exception):
            raise like_result
        return like_result

    orig = (yo.load_daily_step, yo.run_youli_daily, bp.claim_battle_pass,
            nl.find_game_window, nd.load_daily_step, nd.run_daily_board,
            lb.load_like_back_step, lb.run_like_back)
    yo.load_daily_step = fake_load
    yo.run_youli_daily = fake_youli
    bp.claim_battle_pass = fake_pass
    nl.find_game_window = lambda: hwnd
    # 看板步骤默认打成未配置：既有「游历 → 战令」用例继续走 else 分支的旧路径，
    # 也避免真读 flow_configs.json 触发 OCR。看板链用例显式传 board_step。
    nd.load_daily_step = fake_board_load
    nd.run_daily_board = fake_board
    # 回赞同理默认打成未配置：既有「日课 → 战令」用例不额外进回赞，避免读
    # 本机 flow_configs.json 触发真实 OCR；回赞链用例显式传 like_step。
    lb.load_like_back_step = fake_like_load
    lb.run_like_back = fake_like

    def restore():
        (yo.load_daily_step, yo.run_youli_daily, bp.claim_battle_pass,
         nl.find_game_window, nd.load_daily_step, nd.run_daily_board,
         lb.load_like_back_step, lb.run_like_back) = orig

    return calls, restore


def _bare_controller(hook_calls, *, abort=False, watchdog=False):
    """__new__ 出来的控制器桩：只带启动后钩子用到的属性/方法。"""
    from game_auto.runtime.automation_controller import AutomationController

    def kill(*_args, **_kwargs):
        hook_calls["killed"] = hook_calls.get("killed", 0) + 1

    ctl = AutomationController.__new__(AutomationController)
    ctl.logger = LOG
    ctl.watchdog_aborted_task = watchdog
    ctl._task_abort_requested = lambda: abort
    ctl._kill_related_processes = kill
    return ctl


def _run_hook(launch_cfg=None, hook_calls=None, **flags):
    launch_cfg = launch_cfg if launch_cfg is not None else {"post_launch_ingame_flow": "nshm"}
    hook_calls = hook_calls if hook_calls is not None else {}
    return _bare_controller(hook_calls, **flags)._run_post_launch_hooks(
        {}, launch_cfg, "逆水寒手游", "默认脚本", 4242,
        launch_started_at=time.time() - 1, runtime_processes={},
    )


# ── 1. 步骤参数读取 ───────────────────────────────────────────────────────


def test_load_daily_step():
    print("[1] load_daily_step：只认 nshm_youli 那一步")
    from game_auto.runtime import foreground_flow_runner as ffr

    check("流程键是 NSHM_DAILY", yo.FLOW_KEY == "NSHM_DAILY", yo.FLOW_KEY)
    check("动作名是 nshm_youli", yo.DAILY_ACTION == "nshm_youli", yo.DAILY_ACTION)

    configs = {
        "ok": {
            "enabled": True,
            "steps": [
                {"name": "等主世界", "action": "wait_template", "template": "x.png"},
                {"name": "日课游历", "action": "nshm_youli", "timeout_sec": 123,
                 "marker_point_fracs": [[0.3, 0.4]]},
            ],
        },
        "disabled": {"enabled": False, "steps": [{"action": "nshm_youli"}]},
        "no_step": {"enabled": True, "steps": [{"action": "press_key", "key": "f1"}]},
        "no_steps": {"enabled": True},
    }
    orig = ffr._load_flow_config
    try:
        ffr._load_flow_config = lambda key: configs["ok"]
        step = yo.load_daily_step(LOG)
        check("挑出 nshm_youli 步骤",
              step is not None and step.get("action") == yo.DAILY_ACTION, step)
        check("步骤参数原样带出",
              step.get("timeout_sec") == 123
              and step.get("marker_point_fracs") == [[0.3, 0.4]], step)
        step["timeout_sec"] = 999
        check("返回副本（改它不影响配置）",
              configs["ok"]["steps"][1]["timeout_sec"] == 123,
              configs["ok"]["steps"][1])

        for name in ("disabled", "no_step", "no_steps"):
            ffr._load_flow_config = lambda key, _n=name: configs[_n]
            got = yo.load_daily_step(LOG)
            check(f"{name} → None", got is None, got)

        ffr._load_flow_config = lambda key: None
        check("流程未配置 → None", yo.load_daily_step(LOG) is None)

        def boom(key):
            raise RuntimeError("配置损坏")

        ffr._load_flow_config = boom
        check("读取异常 → None（不抛、不炸任务）", yo.load_daily_step(LOG) is None)
        check("不传 logger 也能跑", yo.load_daily_step() is None)
    finally:
        ffr._load_flow_config = orig


# ── 2. 顺序 ───────────────────────────────────────────────────────────────


def test_order():
    print("[2] 顺序：先游历后战令，共用同一窗口句柄")
    calls, restore = _install(youli_step={"name": "日课游历", "action": "nshm_youli"}, hwnd=1234)
    try:
        hc = {}
        success, status, _duration = _run_hook(hook_calls=hc)
        check("两条都成功 → (True, 成功)",
              success is True and status == "成功", (success, status))
        check("游历在战令之前", calls["order"] == ["youli", "pass"], calls["order"])
        check("两条拿到同一个 hwnd",
              calls["youli"]["hwnd"] == 1234 and calls["pass"]["hwnd"] == 1234, calls)
        check("游历拿到步骤参数",
              calls["youli"]["step"].get("action") == yo.DAILY_ACTION, calls["youli"])
        check("两条都拿得到停止回调",
              calls["youli"]["has_stop"] and calls["pass"]["has_stop"], calls)
        check("成功也收尾清进程", hc.get("killed") == 1, hc)
    finally:
        restore()


# ── 3. 预算 ───────────────────────────────────────────────────────────────


def test_budget():
    print("[3] 预算：游历兜底值与战令预算各归各")
    check("CHAIN_TIMEOUT_SEC 是正数", yo.CHAIN_TIMEOUT_SEC > 0, yo.CHAIN_TIMEOUT_SEC)
    check("CHAIN_TIMEOUT_SEC 低于任务心跳 600s",
          yo.CHAIN_TIMEOUT_SEC < 600, yo.CHAIN_TIMEOUT_SEC)

    calls, restore = _install(youli_step={"action": "nshm_youli"})
    try:
        _run_hook({"post_launch_ingame_flow": "nshm",
                   "post_launch_ingame_flow_timeout": 180})
        check("没写 timeout_sec → 用 CHAIN_TIMEOUT_SEC 兜底",
              calls["youli"]["step"].get("timeout_sec") == yo.CHAIN_TIMEOUT_SEC,
              calls["youli"])
        check("战令预算仍走 post_launch_ingame_flow_timeout",
              calls["pass"]["timeout"] == 180.0, calls["pass"])
    finally:
        restore()

    calls, restore = _install(youli_step={"action": "nshm_youli", "timeout_sec": 45})
    try:
        _run_hook()
        check("写了 timeout_sec → 原值透传（可单次放量）",
              calls["youli"]["step"].get("timeout_sec") == 45.0, calls["youli"])
    finally:
        restore()

    calls, restore = _install(youli_step={"action": "nshm_youli", "timeout_sec": "坏值"})
    try:
        _run_hook()
        check("写坏值 → 回落默认值而不是抛",
              calls["youli"]["step"].get("timeout_sec") == yo.CHAIN_TIMEOUT_SEC,
              calls["youli"])
    finally:
        restore()


# ── 4. 归因 ───────────────────────────────────────────────────────────────


def test_failure_attribution():
    print("[4] 归因：游历失败不拦战令，状态逐条写")

    calls, restore = _install(
        youli_step={"action": "nshm_youli"},
        youli_result=(False, "未配置任务标记定位通道（当前页面：游历页；OCR: 行囊设置…）"),
    )
    try:
        hc = {}
        success, status, _duration = _run_hook(hook_calls=hc)
        check("游历失败 → 整体失败", success is False, (success, status))
        check("仍然继续领战令", calls["order"] == ["youli", "pass"], calls["order"])
        check("状态写「游历失败(原因)」", status.startswith("游历失败("), status)
        check("战令没失败就不写战令", "战令领取失败" not in status, status)
        check("状态行不带 OCR 摘要", "当前页面" not in status, status)
        check("失败也清进程", hc.get("killed") == 1, hc)
    finally:
        restore()

    calls, restore = _install(
        youli_step={"action": "nshm_youli"},
        pass_result=(False, "按 F4 ×3 后未出现战令页（当前页面：主世界；OCR: 跳跃…）"),
    )
    try:
        success, status, _duration = _run_hook()
        check("只有战令失败 → 状态写「战令领取失败(原因)」",
              success is False and status.startswith("战令领取失败("), (success, status))
        check("不把游历成功写进状态", "游历失败" not in status, status)
        check("状态行不带 OCR 摘要", "当前页面" not in status, status)
    finally:
        restore()

    calls, restore = _install(
        youli_step={"action": "nshm_youli"},
        youli_result=(False, "青崖书没打开（当前页面：主世界）"),
        pass_result=(False, "战令页没打开（当前页面：主世界）"),
    )
    try:
        success, status, _duration = _run_hook()
        check("两条都失败 → 逐条归因、用「；」连接",
              success is False and "游历失败" in status and "战令领取失败" in status
              and "；" in status, (success, status))
    finally:
        restore()

    calls, restore = _install(
        youli_step={"action": "nshm_youli"},
        youli_result=RuntimeError("OCR 引擎挂了"),
    )
    try:
        success, status, _duration = _run_hook()
        check("游历抛异常 → 收成失败，不炸掉后面的战令",
              success is False and "游历流程异常" in status
              and calls["order"] == ["youli", "pass"], (success, status, calls["order"]))
    finally:
        restore()


# ── 5. 跳过 ───────────────────────────────────────────────────────────────


def test_skip_when_unconfigured():
    print("[5] 流程未配置 → 跳过游历、战令照领")
    calls, restore = _install(youli_step=None)
    try:
        hc = {}
        success, status, _duration = _run_hook(hook_calls=hc)
        check("整体按战令判定为成功",
              success is True and status == "成功", (success, status))
        check("没有调用游历", calls["order"] == ["pass"], calls["order"])
        check("读配置的动作只做了一次", calls["load"] == 1, calls["load"])
        check("跳过也清进程", hc.get("killed") == 1, hc)
    finally:
        restore()

    calls, restore = _install(youli_step=None, pass_result=(False, "战令页没打开（当前页面"))
    try:
        success, status, _duration = _run_hook()
        check("跳过游历但战令失败 → 仍按失败收口",
              success is False and status.startswith("战令领取失败("), (success, status))
    finally:
        restore()


# ── 6. 停止 ───────────────────────────────────────────────────────────────


def test_stop():
    print("[6] 停止收口，其它游戏不受影响")
    calls, restore = _install(youli_step={"action": "nshm_youli"})
    try:
        success, status, _duration = _run_hook(abort=True)
        check("用户停止 → (False, 用户终止)",
              success is False and status == "用户终止", (success, status))
        success, status, _duration = _run_hook(abort=True, watchdog=True)
        check("看门狗止损 → (False, 看门狗止损)",
              success is False and status == "看门狗止损", (success, status))
    finally:
        restore()

    calls, restore = _install(youli_step={"action": "nshm_youli"})
    try:
        settled = _run_hook({"post_launch_ingame_flow": "something-else"}, {}, abort=True)
        check("其它游戏返回 None 进监控",
              settled is None and not calls["order"] and calls["load"] == 0,
              (settled, calls["order"], calls["load"]))
    finally:
        restore()


# ── 7. 心跳 ───────────────────────────────────────────────────────────────


def test_sleep_heartbeat():
    print("[7] 游历等待期间续任务心跳，且仍可被停止打断")
    beats = {"n": 0}
    orig_beat = yo._beat_heartbeat
    yo._beat_heartbeat = lambda: beats.__setitem__("n", beats["n"] + 1)
    try:
        ok = yo._sleep(0.3)
        check("_sleep 睡完返回 True", ok is True, ok)
        check("等待期间打了心跳", beats["n"] > 0, beats["n"])

        beats["n"] = 0
        hits = {"n": 0}

        def stop_after_two():
            hits["n"] += 1
            return hits["n"] > 2

        started = time.time()
        ok = yo._sleep(30.0, stop_after_two)
        elapsed = time.time() - started
        check("收到停止立即返回 False", ok is False, ok)
        check("没有把 30s 睡满", elapsed < 5.0, f"{elapsed:.2f}s")
    finally:
        yo._beat_heartbeat = orig_beat

    from game_auto.services import task_heartbeat_watchdog as hb

    seen = {"n": 0}
    hb.set_thread_heartbeat(lambda: seen.__setitem__("n", seen["n"] + 1))
    try:
        yo._beat_heartbeat()
        check("真实心跳透传到 thread-local 回调", seen["n"] == 1, seen["n"])
    finally:
        hb.set_thread_heartbeat(None)
    # 未武装看门狗（非任务线程）时不该抛
    try:
        yo._beat_heartbeat()
        check("未挂心跳回调时是空操作", True)
    except Exception as exc:  # noqa: BLE001 - 断言用
        check("未挂心跳回调时是空操作", False, exc)


# ── 8. 看板链 ─────────────────────────────────────────────────────────────


def test_board_chain():
    print("[8] 日课看板链：看板在战令之前，失败不连坐")
    from game_auto.runtime import nshm_daily as nd
    calls, restore = _install(
        board_step={"name": "日课看板", "action": "nshm_daily", "timeout_sec": 120},
        youli_step={"action": "nshm_youli"},  # 有旧步骤也不该走
        hwnd=4321,
    )
    try:
        hc = {}
        success, status, _duration = _run_hook(hook_calls=hc)
        check("看板成功 + 战令成功 → 成功",
              success is True and status == "成功", (success, status))
        check("先看板后战令", calls["order"] == ["board", "pass"], calls["order"])
        check("看板与战令共用一个 hwnd",
              calls["board"]["hwnd"] == 4321 and calls["pass"]["hwnd"] == 4321, calls)
        check("看板拿到步骤参数与停止回调",
              calls["board"]["step"].get("action") == "nshm_daily"
              and calls["board"]["has_stop"], calls["board"])
        check("看板预算原值透传",
              calls["board"]["step"].get("timeout_sec") == 120.0, calls["board"])
        check("有看板步骤时不走旧游历", "youli" not in calls["order"], calls["order"])
        check("成功也清进程", hc.get("killed") == 1, hc)
    finally:
        restore()

    calls, restore = _install(board_step={"action": "nshm_daily"})
    try:
        _run_hook()
        check("看板没写 timeout_sec → CHAIN_TIMEOUT_SEC 兜底",
              calls["board"]["step"].get("timeout_sec") == nd.CHAIN_TIMEOUT_SEC,
              calls["board"])
    finally:
        restore()

    calls, restore = _install(board_step={"action": "nshm_daily", "timeout_sec": "坏值"})
    try:
        _run_hook()
        check("看板写坏预算 → 回落默认值而不是抛",
              calls["board"]["step"].get("timeout_sec") == nd.CHAIN_TIMEOUT_SEC,
              calls["board"])
    finally:
        restore()

    calls, restore = _install(
        board_step={"action": "nshm_daily"},
        board_result=(False, "青崖书没打开（当前页面：主世界；OCR: 跳跃…）"),
    )
    try:
        success, status, _duration = _run_hook()
        check("看板失败仍继续领战令",
              calls["order"] == ["board", "pass"], calls["order"])
        check("看板失败 → 整体失败、状态写「日课失败(原因)」",
              success is False and status.startswith("日课失败("), (success, status))
        check("看板失败不冒充游历失败", "游历失败" not in status, status)
        check("状态行不带 OCR 摘要", "当前页面" not in status, status)
    finally:
        restore()

    calls, restore = _install(
        board_step={"action": "nshm_daily"},
        board_result=RuntimeError("OCR 引擎挂了"),
    )
    try:
        success, status, _duration = _run_hook()
        check("看板抛异常 → 收成失败，不炸掉后面的战令",
              success is False and "日课看板异常" in status
              and calls["order"] == ["board", "pass"],
              (success, status, calls["order"]))
    finally:
        restore()

    calls, restore = _install(
        board_step={"action": "nshm_daily"},
        board_result=(False, "青崖书没打开"),
        pass_result=(False, "战令页没打开"),
    )
    try:
        success, status, _duration = _run_hook()
        check("看板与战令都失败 → 逐条归因、用「；」连接",
              success is False and "日课失败" in status and "战令领取失败" in status
              and "；" in status, (success, status))
    finally:
        restore()

    calls, restore = _install(board_step=None,
                              youli_step={"action": "nshm_youli"})
    try:
        _run_hook()
        check("看板未配置 → 退回旧游历路径",
              calls["order"] == ["youli", "pass"], calls["order"])
        check("看板配置只问一次", calls["board_load"] == 1, calls["board_load"])
    finally:
        restore()

    calls, restore = _install(board_step={"action": "nshm_daily"})
    try:
        success, status, _duration = _run_hook(abort=True)
        check("看板链用户停止 → (False, 用户终止)",
              success is False and status == "用户终止", (success, status))
    finally:
        restore()


# ── 9. 回赞链 ─────────────────────────────────────────────────────────────


def test_like_back_chain():
    print("[10] 回赞链：排在战令之后，失败不连坐")
    from game_auto.runtime import nshm_like_back as lb

    check("回赞默认预算低于任务心跳 600s",
          0 < lb.DEFAULT_TIMEOUT_SEC < 600, lb.DEFAULT_TIMEOUT_SEC)

    calls, restore = _install(
        board_step={"action": "nshm_daily"},
        like_step={"name": "回赞", "action": "nshm_like_back", "timeout_sec": 88},
        hwnd=5555,
    )
    try:
        hc = {}
        success, status, _duration = _run_hook(hook_calls=hc)
        check("日课 + 战令 + 回赞都成功 → 成功",
              success is True and status == "成功", (success, status))
        check("顺序：看板 → 战令 → 回赞",
              calls["order"] == ["board", "pass", "like"], calls["order"])
        check("回赞与前面共用 hwnd、拿到步骤参数与停止回调",
              calls["like"]["hwnd"] == 5555
              and calls["like"]["step"].get("action") == "nshm_like_back"
              and calls["like"]["step"].get("timeout_sec") == 88.0
              and calls["like"]["has_stop"], calls["like"])
        check("回赞配置只问一次", calls["like_load"] == 1, calls["like_load"])
        check("三链成功也清进程", hc.get("killed") == 1, hc)
    finally:
        restore()

    calls, restore = _install(like_step={"action": "nshm_like_back"})
    try:
        _run_hook()
        check("回赞没写 timeout_sec → DEFAULT_TIMEOUT_SEC 兜底",
              calls["like"]["step"].get("timeout_sec") == lb.DEFAULT_TIMEOUT_SEC,
              calls["like"])
    finally:
        restore()

    calls, restore = _install(like_step={"action": "nshm_like_back", "timeout_sec": "坏值"})
    try:
        _run_hook()
        check("回赞写坏预算 → 回落默认值而不是抛",
              calls["like"]["step"].get("timeout_sec") == lb.DEFAULT_TIMEOUT_SEC,
              calls["like"])
    finally:
        restore()

    calls, restore = _install(
        board_step={"action": "nshm_daily"},
        like_step={"action": "nshm_like_back"},
        like_result=(False, "点头像 2 次都没弹出「进入个人主页」"),
    )
    try:
        success, status, _duration = _run_hook()
        check("回赞失败 → 整体失败、前两条仍跑完",
              success is False and calls["order"] == ["board", "pass", "like"],
              (success, status, calls["order"]))
        check("状态写「回赞失败(原因)」", status.startswith("回赞失败("), status)
        check("回赞失败不冒充日课/战令失败",
              "日课失败" not in status and "战令领取失败" not in status, status)
    finally:
        restore()

    calls, restore = _install(
        board_step={"action": "nshm_daily"},
        like_step={"action": "nshm_like_back"},
        like_result=RuntimeError("OCR 引擎挂了"),
    )
    try:
        success, status, _duration = _run_hook()
        check("回赞抛异常 → 收成失败不炸收口",
              success is False and "回赞异常" in status
              and calls["order"] == ["board", "pass", "like"],
              (success, status, calls["order"]))
    finally:
        restore()

    calls, restore = _install(like_step=None, board_step={"action": "nshm_daily"})
    try:
        success, status, _duration = _run_hook()
        check("回赞未配置/被禁用 → 跳过且整体成功",
              success is True and status == "成功"
              and calls["order"] == ["board", "pass"], (success, status, calls["order"]))
        check("跳过也问过一次配置", calls["like_load"] == 1, calls["like_load"])
    finally:
        restore()


# ── 10. 默认配置 ──────────────────────────────────────────────────────────


def test_profile_defaults():
    print("[9] 默认配置仍把逆水寒路由进这条链")
    from game_auto.settings.defaults import DEFAULT_APPS

    app = DEFAULT_APPS.get("Nshm") or {}
    check("post_launch_ingame_flow == nshm",
          app.get("post_launch_ingame_flow") == "nshm", app.get("post_launch_ingame_flow"))
    check("登录接管仍在（先登录再游历）",
          app.get("post_launch_ensure_main") == "nshm", app.get("post_launch_ensure_main"))
    timeout = app.get("post_launch_ingame_flow_timeout")
    check("战令预算仍是数字", isinstance(timeout, (int, float)), timeout)
    check("结论不按运行时长判", app.get("skip_min_run_warning") is True,
          app.get("skip_min_run_warning"))


def main():
    test_load_daily_step()
    test_order()
    test_budget()
    test_failure_attribution()
    test_skip_when_unconfigured()
    test_stop()
    test_sleep_heartbeat()
    test_board_chain()
    test_like_back_chain()
    test_profile_defaults()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
