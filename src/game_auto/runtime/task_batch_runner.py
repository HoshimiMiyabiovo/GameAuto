"""任务批次编排与事后判定（一条龙的大脑）。

一条龙（run_task_batch）把用户勾选的应用按顺序串行执行，每个应用经过：
  1. 预检：跳过今日已完成（_is_game_script_done_today，standalone 任务豁免、
     手动"强制重跑"勾选可无视）→ 维护窗口跳过（GAME_UPDATING_SKIP）；
  2. 前置流程：XM/白荆周常等挂在指定游戏之前/之后（xm_enabled/cj_enabled）；
  3. _run_single_task：真正启动游戏与脚本（execute_task），跑完后：
     - BetterGI 日志摘要（原神）、whimbox 任务摘要（暖暖）生成报告行；
     - 事后判定三兄弟：_apply_bettergi_verdict（原神双向）/
       _apply_starrail_score_verdict（崩铁超时兜底）/
       _apply_zzz_activity_verdict（绝区零超时兜底）；
     - 事后日志复核 _verify_script_log_result：success→failed 改判（永不反向），
       终末地/异环合并 API 关键计数兜底；
     - record_script_run 落库（script_ 前缀，"今日已完成跳过"的数据源）；
     - _auto_query_daily_progress 查便笺 API 补数据。
  4. 统一重试：首轮失败项等 8 秒重试一次（user 停止/FailSafe 除外）；
      断线类失败（取证截图 OCR 命中断线弹窗关键词，2026-12-05 #662）先等
      网络恢复再重试，到上限未恢复则跳过该项（runtime/network_recovery.py）。
      原神重跑缩短（2026-12-18）：当天已经跑过一遍的原神，重跑只等「委托奖励 /
      探索派遣」，两项有结论就立刻杀进程收工——狗粮每天只能捡一次，第二遍
      跟着捡纯属白跑；成败仍由 `_apply_bettergi_verdict` 事后判定。

**收敛兜底铁律**：邮件、自动关机、每日进度刷新、WebUI 状态复位全部必须放在
调用方（bridge._run_automation_backend）的 finally 里——任何任务内未捕获异常
都会穿透 run_task_batch（2026-09-29 事故：挂机整夜没关机没发邮件）。

**FailSafe 契约**：pyautogui 触碰屏幕角落的紧急停止被 _pyautogui_click_guarded
转成 FailSafeAborted 抛出，本层收口成 should_stop_batch=True——优雅终止整批、
不重试不继续，绝不裸抛 traceback。

**看门狗契约（2026-11-16）**：任务线程心跳超时是单任务级事故，
`AutomationController.watchdog_aborted_task` 只让当前任务的等待循环退出；
批次停止仍只认 `stop_current_task`（用户主动停止/FailSafe）。任务返回后
`_settle_watchdog_abort` 把看门狗止损收口成"本任务失败"，后续任务和统一
重试照常进行，绝不让一个卡死的游戏带崩整批。

关键数据结构：TaskAppResult（单任务结果，state: success/failed/skipped/warning）、
TaskBatchHooks（bridge 注入的进度回调）、TaskBatchResult（report 行 + warnings）。
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import time
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..games import iter_profiles
from . import endfield_material_dispatch, endfield_war_echo, external_handoff, periodic_status
from .automation_controller import GAME_UPDATING_SKIP
from .skip_signals import is_updating_skip
from .background_template_runner import (
    is_interval_flow_due,
    is_monthly_flow_done,
    is_periodic_flow_enabled,
    is_weekly_flow_done,
    mark_interval_flow_done,
    run_azur_monthly_background,
    run_cj_background,
    run_genshin_monthly_background,
    run_hsr_monthly_background,
    run_hsr_version_shop_background,
    run_hsr_version_signin_background,
    run_nte_monthly_background,
    run_nte_version_shop_background,
    run_nte_version_signin_background,
    run_wool_background,
    run_wool_flow_background,
    run_wuwa_version_shop_background,
    run_xm_background,
    run_zzz_bangboo_monthly_background,
    run_zzz_logistics_monthly_background,
    run_zzz_monthly_background,
    run_zzz_notorious_hunt_background,
)
from .bettergi_log_monitor import BetterGIDailyRewardSummary, format_bettergi_daily_reward_summary, start_bettergi_log_monitor
from .foreground_flow_runner import FailSafeAborted
from .network_recovery import recover_network_before_retry
from .ok_ww_log_monitor import OkScriptAttemptResult, run_ok_script_once
from .process_supervisor import ProcessSupervisor
from .task_run import (
    ABORT_SKIP,
    ABORT_WATCHDOG,
    BetterGIStallMonitor,
    CompletionLogMonitor,
    run_task_with_outcome,
)
from .whimbox_log_monitor import format_whimbox_task_summary, start_infinity_nikki_log_monitor
from ..settings import (
    MIN_RUN_TIME,
    QBITTORRENT,
    get_app_config,
    get_app_display_name,
    get_script_display_name,
    refresh_runtime_config,
    resolve_game_key,
)
from ..settings.discovery import prepare_app_for_runtime
from ..settings.paths import WORKFLOW_DB_PATH
from ..services.automation_batch import TaskBatchHooks, register_batch_executor
from ..services.file_ownership import ensure_owner_full_control
from ..services.daily_progress_tracker import get_tracker
from ..services.launch_task_catalog import is_standalone_task
from ..services.startup_sign_runner import run_startup_sign_tasks
from ..services.utils import format_duration, get_saved_script_choice


def _interruptible_sleep(controller, seconds: float, step: float = 1.0):
    """可被 stop_current_task 中断的睡眠，每 step 秒检查一次停止标志。"""
    while seconds > 0 and not controller.stop_current_task:
        time.sleep(min(step, seconds))
        seconds -= step


def _runner_stop_check(controller):
    """给月商店/周常/版本商店 runner 的停止回调（2026-12-12）。

    这三类流程过去调 `runner(controller.logger)` 就没了，runner 内部
    `run_flow(logger, flow_key)` 拿到 stop_check=None —— 流程一旦开始，
    GUI/WebUI 点停止完全无效，必须等流程自己跑完（月商店要开客户端、
    走商店、购买、关客户端，几分钟起步），表现为「怎么点都停不了」。

    口径与任务层一致：用户停止（stop_current_task）和心跳看门狗止损
    都算；测试桩常用 __new__/SimpleNamespace 绕过构造，拿不到方法时
    退回只读 stop_current_task，绝不让 AttributeError 打断批次。
    """
    fn = getattr(controller, "_task_abort_requested", None)
    if callable(fn):
        return fn
    return lambda: bool(getattr(controller, "stop_current_task", False))


def _manages_task_run(controller) -> bool:
    """控制器是否自带 TaskRun 生命周期（True = 批次层不再碰任务级属性）。"""
    return callable(getattr(controller, "execute_task_outcome", None))


def _settle_watchdog_abort(
    controller,
    success: bool,
    message: str,
    *,
    aborted_by: Optional[str] = None,
):
    """任务已退出后收口看门狗止损：只判死本任务，不扩散到整批。

    2026-11-16 实跑事故：看门狗原先直接写批次级 stop_current_task，
    这里便把鸣潮算作 stopped（用户终止）并静默 break，后面 6 个游戏全没跑。
    新链路看 `TaskOutcome.aborted_by == "watchdog"`（不再清控制器属性）；
    旧替身无 `execute_task_outcome` 时仍按 `watchdog_aborted_task` 兜底。
    """
    triggered = aborted_by == ABORT_WATCHDOG
    if not triggered and aborted_by is None and not _manages_task_run(controller):
        triggered = bool(getattr(controller, "watchdog_aborted_task", False))
        if triggered:
            controller.watchdog_aborted_task = False
    if not triggered:
        return success, message
    controller.logger.warning(
        "[一条龙] 当前任务被心跳看门狗止损，按本任务失败处理；后续任务继续"
    )
    message = str(message or "")
    # execute_task 在任务级中止时可能返回"用户终止"，那是看门狗触发的，
    # 不能让下面的 stopped 判定再次把这个任务当成用户停止。
    message = message.replace("用户终止", "看门狗止损").replace("快捷键", "看门狗止损")
    if "看门狗止损" not in message:
        message = f"{message}（任务线程心跳超时，看门狗止损）"
    return False, message


def _is_game_script_done_today(app_key: str) -> bool:
    """检查今日该游戏的脚本任务是否已全部成功。

    只看 script_ 前缀任务（不看 sign_）。如果今日有 script_ 任务且全部
    success/already，返回 True；否则（有 failed 或无记录）返回 False。

    2026-10-24 修正：脚本行 success ≠ 当日已完成。白荆回廊把部分完成
    （如 1/15 任务、活跃度 5/100）也记 success（10-20 设计：避免失败重试），
    曾导致手动运行被"今日脚本任务已全部成功"跳过（实际远未完成）。
    现在脚本成功之外还要求关键指标确认完成（completion_state=completed）；
    unknown（关键计数未刷新，如官方 API 没给数）信任脚本结果，维持旧行为。
    """
    try:
        game_key = resolve_game_key(app_key)
        if not game_key:
            return False
        tracker = get_tracker(WORKFLOW_DB_PATH)
        snapshot = tracker.load_today()
        for game in snapshot.games:
            if game.game_key != game_key:
                continue
            script_tasks = [t for t in game.tasks if t.task_key.startswith("script_")]
            if not script_tasks:
                return False
            if not all(t.status in ("success", "already") for t in script_tasks):
                return False
            # 脚本成功 ≠ 当日完成：关键指标未满（白荆 1/15、活跃度 5/100）
            # 或有关键失败时视为未完成，允许手动/补跑重新执行
            return game.completion_state() in ("completed", "unknown")
        return False
    except Exception:
        return False


def _has_script_run_today(app_key: str) -> bool:
    """今日该游戏的脚本是否已经跑过一遍（成功/失败都算）。

    2026-12-18 原神重跑缩短的触发条件之一。判据刻意用「今天已经跑过」而不是
    「这次是不是统一重试」：首轮失败后的统一重试、GUI「只重跑未完成」、定时
    补跑、手动再点一次，对游戏来说都是当天的第二遍，走同一套缩短逻辑。
    只读当日进度表（script_ 前缀行），任何异常按"没跑过"处理（保持旧行为）。
    """
    try:
        game_key = resolve_game_key(app_key)
        if not game_key:
            return False
        snapshot = get_tracker(WORKFLOW_DB_PATH).load_today()
        for game in snapshot.games:
            if game.game_key != game_key:
                continue
            return any(t.task_key.startswith("script_") for t in game.tasks)
        return False
    except Exception:
        return False


def _is_genshin_second_pass(app_key: str, retry_pass: bool = False) -> bool:
    """本次原神运行是否是当天的第二遍（→ 只领委托/派遣，领完直接收工）。

    2026-12-18 用户定案：「原神第一遍失败，重跑领完委托/派遣不管失败与否直接杀。
    狗粮一天不能捡两次，第二遍纯白跑。」`retry_pass` 由统一重试显式传入，
    进度表判据兜住当天其它入口的第二次运行。
    """
    if app_key != "GenshinImpact":
        return False
    return bool(retry_pass) or _has_script_run_today(app_key)


# 每月商店流程：月初随对应游戏的日常一起跑，用户不必再单独勾
# HsrMonthlyFlow / ZzzMonthlyFlow / GenshinMonthlyFlow。
# 成功后 background runner 写 monthly_flow:<FLOW>=YYYY-MM，当月不再重复；
# 失败不写标记，下一次批次自动重试（与白荆每周序列、暖暖晶石兑换同一套语义）。
_MONTHLY_FLOW_BY_APP: Dict[str, Tuple[str, str]] = {
    p.app_key: (p.monthly_flow, p.monthly_label)
    for p in iter_profiles() if p.monthly_flow
}

# 流程 key → 后台执行入口（加新游戏时两处一起加，别在 if/elif 里漏分支）
_MONTHLY_RUNNERS: Dict[str, Callable[..., Tuple[bool, str]]] = {
    "HSR_MONTHLY": run_hsr_monthly_background,
    "ZZZ_MONTHLY": run_zzz_monthly_background,
    "GENSHIN_MONTHLY": run_genshin_monthly_background,
    "NTE_MONTHLY": run_nte_monthly_background,
    "AZUR_MONTHLY": run_azur_monthly_background,
}

# 2026-11-06 定案：一个游戏可以有多条**互相独立**的每月任务。
# 绝区零的信号残响与后勤商店都是月度刷新，旧配置把 7 步串成一条 run_flow，
# 步骤3失败会直接 return False，步骤4-7（后勤商店）连跑都跑不到；而且整条流程
# 只有 monthly_flow:ZZZ_MONTHLY 一个标记，一个失败下月两条都得重来。
# 这里保持主映射「一个 app 一条主流程」不变（其它三个游戏零影响），把附加的
# 独立月流程单独挂出来：独立 flow_key、独立 monthly_flow:<KEY> 门控、独立 runner，
# 主流程失败/已完成都不影响附加流程执行。
_EXTRA_MONTHLY_FLOWS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    # 2026-11-15 加第 2 条：邦布币商店（信源清单→邦布币，买满邦布券）。
    # 邦布券买满后卡片整卡消失，与信号残响共用流程+标记会让重跑永远卡死在
    # 先跑的那步（11-06 后勤拆分同因），故独立 flow_key / 标记 / runner。
    "ZenlessZoneZero": (
        ("ZZZ_LOGISTICS_MONTHLY", "绝区零后勤商店"),
        ("ZZZ_BANGBOO_MONTHLY", "绝区零邦布币商店"),
    ),
}
_EXTRA_MONTHLY_RUNNERS: Dict[str, Callable[..., Tuple[bool, str]]] = {
    "ZZZ_LOGISTICS_MONTHLY": run_zzz_logistics_monthly_background,
    "ZZZ_BANGBOO_MONTHLY": run_zzz_bangboo_monthly_background,
}

# 本批次已检查过月商店的游戏（批次开始时清空）。
# 用来在收尾时补跑「当天没进批次、但本月还没买」的月商店，避免同一个批次里
# 对同一个游戏重复启动客户端。
_MONTHLY_CHECKED: set = set()


def _run_pending_monthly_flow(
    controller, app_key: str, *, _override=None
) -> Optional[Tuple[str, bool]]:
    """该游戏本月还没买月商店时补跑一次，返回 (报告行, 是否成功)。

    已买过、或该游戏没有月商店流程时返回 None（只读一次 task_meta，零成本）。
    刻意排在该游戏的日常任务之后：日常脚本退出时游戏已关，月度流程自己
    启动客户端，不抢窗口；月初第一次批次多一次启动，当月其余日子不触发。

    `_override=(flow_key, label, runners)` 供 `_run_extra_monthly_flows` 复用同一套
    enabled / 维护 / 月度标记检查去跑「附加的独立月流程」；不传时行为与旧版一致。
    """
    if controller.stop_current_task:
        return None
    if _override is None:
        entry = _MONTHLY_FLOW_BY_APP.get(app_key)
        if entry is None:
            return None
        flow_key, label = entry
        runners = _MONTHLY_RUNNERS
    else:
        flow_key, label, runners = _override
    # 2026-11-04：某游戏的每月事项交给外部脚本（如崩铁交给三月七）时，
    # flow_configs 里把该流程设 enabled=false。这里提前跳过：否则 run_flow
    # 会返回「流程已禁用」，被 _append_monthly_report 当成失败写一行 ❌，
    # 且因为不写月度标记，收尾补漏每批次都会再试一次。
    # 2026-12-12：开关升级为 is_periodic_flow_enabled（app_config GUI 开关
    # 优先，回落 flow_configs.enabled，兼容外部脚本接管语义）。
    if not is_periodic_flow_enabled(flow_key):
        controller.logger.info("[%s] 流程已禁用，跳过（本月由外部脚本负责）", label)
        return None
    if is_monthly_flow_done(flow_key):
        return None

    # 维护/更新窗口内不启动客户端：月度采购可以顺延到下一次批次，
    # 别在关服时把 launcher 白开一遍（也不写标记，下次自动重试）。
    try:
        from ..services.game_update_calendar import get_maintenance_state

        maintenance = get_maintenance_state(app_key)
    except Exception as exc:  # noqa: BLE001 - 日历模块不可用就当没维护，不影响采购
        controller.logger.debug("[%s] 维护状态检查失败: %s", label, exc)
        maintenance = None
    if maintenance:
        controller.logger.info("[%s] 游戏维护中，本月采购顺延到下次批次", label)
        return None

    controller.logger.info("[%s] 本月还没买，随日常自动补跑一次", label)
    runner = runners.get(flow_key)
    if runner is None:
        controller.logger.warning("[%s] 没有对应的执行入口（flow_key=%s），跳过", label, flow_key)
        return None
    try:
        ok, msg = runner(controller.logger, stop_check=_runner_stop_check(controller))
    except Exception as exc:  # noqa: BLE001 - 月商店失败不能拖垮当天一条龙
        controller.logger.warning("[%s] 执行异常: %s", label, exc)
        return (f"{label:20} ❌ 执行异常: {exc}", False)
    return (f"{label:20} {'✅' if ok else '❌'} {msg}", ok)


def _emit_monthly_line(controller, one, report: List[str], warnings: List[str]) -> None:
    line, ok = one
    # 2026-11-04：结果行同步进 runner 日志——以前只有邮件日报里有，
    # 11-03 崩铁 0/5 那种事日志里全程无痕，只能靠用户看邮件才发现。
    log_fn = controller.logger.info if ok else controller.logger.warning
    log_fn("[月商店] %s", line)
    report.append(line)
    if not ok:
        warnings.append(line)


def _run_extra_monthly_flows(
    controller, app_key: str, report: List[str], warnings: List[str]
) -> None:
    """跑该游戏附加的独立月流程（2026-11-06：绝区零后勤商店）。

    每条附加流程走自己的 `monthly_flow:<KEY>` 标记与 runner；主流程失败、
    已完成、被禁用都不会阻断这里，反之亦然。`_MONTHLY_CHECKED` 仍按 app 记，
    收尾补漏不会重复触发。
    """
    for flow_key, label in _EXTRA_MONTHLY_FLOWS.get(app_key, ()):
        if controller.stop_current_task:
            return
        one = _run_pending_monthly_flow(
            controller, app_key,
            _override=(flow_key, label, _EXTRA_MONTHLY_RUNNERS),
        )
        if one is not None:
            _emit_monthly_line(controller, one, report, warnings)


def _append_monthly_report(
    controller, app_key: str, report: List[str], warnings: List[str]
) -> None:
    """跑月商店并把结果写进批次报告/警告（供 run_task_batch 的两条出口复用）。"""
    # 记下"本批次已检查过这个游戏的月商店"，收尾补漏时不再重复查。
    _MONTHLY_CHECKED.add(app_key)
    monthly = _run_pending_monthly_flow(controller, app_key)
    if monthly is not None:
        _emit_monthly_line(controller, monthly, report, warnings)
    # 主流程本月已完成（monthly is None）或失败时，附加的独立月流程照样要跑。
    # 旧版这里直接 return，正是「一个失败另一个连跑都跑不到」的调度侧原因之一。
    _run_extra_monthly_flows(controller, app_key, report, warnings)


def _sweep_pending_monthly_flows(
    controller, report: List[str], warnings: List[str]
) -> None:
    """批次收尾补漏：把当天没在批次里、但本月还没买月商店的游戏补跑一次。

    2026-11-02 实锤的洞：月流程只在「该游戏当天在批次里」时触发（_append_monthly_report
    在每个 app 的日常之后调用）。10:18 那批跑到原神时被 GUI 中途退出打断，之后 11:20 /
    17:26 两批都没带原神 → GENSHIN_MONTHLY 一次都没触发，11 月星尘兑换到月底都没买；
    原神当天只有米游社签到记录（启动前签到走的是另一条路，与批次 app 列表无关），
    所以「进度里有原神」并不代表月流程跑过。

    月初「自动随日常跑」要真正成立，就不能依赖用户每次都勾上那个游戏：这里统一
    把当月没买过的月商店补一遍，已买过的只读一次标记直接返回（零窗口操作）。
    """
    if controller.stop_current_task:
        return
    pending = [app_key for app_key in _MONTHLY_FLOW_BY_APP if app_key not in _MONTHLY_CHECKED]
    if not pending:
        return
    controller.logger.info(
        "[一条龙] 收尾补跑本月未买的月商店：%s", "、".join(pending)
    )
    for app_key in pending:
        if controller.stop_current_task:
            controller.logger.info("[一条龙] 收尾补跑月商店期间用户已请求停止，中止")
            return
        _append_monthly_report(controller, app_key, report, warnings)


# ---------------------------------------------------------------------------
# 每周流程（2026-11-01）：绝区零恶名狩猎，每周三次。
#
# 和月商店同一套思路：该游戏日常跑完后，本周还没跑过就补跑一次。打几次由流程
# 自己读「本周核心材料掉落次数 N/3」决定（用户已手动打过就自动少打或不打），
# 跑完写 weekly_flow:<FLOW>=YYYY-Www 标记；失败不写标记，下次批次自动重试。
# 周口径见 background_template_runner.weekly_flow_week_key（周一 04:00 刷新）。
# ---------------------------------------------------------------------------
_WEEKLY_FLOW_BY_APP: Dict[str, Tuple[str, str]] = {
    "ZenlessZoneZero": ("ZZZ_NOTORIOUS_HUNT", "绝区零恶名狩猎"),
}

_WEEKLY_RUNNERS: Dict[str, Callable[..., Tuple[bool, str]]] = {
    "ZZZ_NOTORIOUS_HUNT": run_zzz_notorious_hunt_background,
}


def _run_pending_weekly_flow(controller, app_key: str) -> Optional[Tuple[str, bool]]:
    """该游戏本周还没跑每周流程时补跑一次，返回 (报告行, 是否成功)。

    本周已跑过、该游戏没有每周流程、或游戏维护中时返回 None（零成本）。
    """
    entry = _WEEKLY_FLOW_BY_APP.get(app_key)
    if entry is None or controller.stop_current_task:
        return None
    flow_key, label = entry

    # 2026-11-11 起恶名狩猎交回 OneDragon 一条龙，本项目的 ZZZ_NOTORIOUS_HUNT
    # 整段停用。必须在调度层短路：只靠 run_flow 里的 enabled 检查会返回
    # 「流程已禁用」被计成失败，每批次都往报告里塞一条 ❌ 并反复重试。
    # 2026-12-12：开关升级为 is_periodic_flow_enabled（GUI 开关优先）。
    if not is_periodic_flow_enabled(flow_key):
        controller.logger.info("[%s] 流程已禁用，跳过（本周由外部脚本负责）", label)
        return None

    if is_weekly_flow_done(flow_key):
        return None

    try:
        from ..services.game_update_calendar import get_maintenance_state

        maintenance = get_maintenance_state(app_key)
    except Exception as exc:  # noqa: BLE001 - 日历模块不可用就当没维护
        controller.logger.debug("[%s] 维护状态检查失败: %s", label, exc)
        maintenance = None
    if maintenance:
        controller.logger.info("[%s] 游戏维护中，本周挑战顺延到下次批次", label)
        return None

    controller.logger.info("[%s] 本周还没打，随日常自动补跑一次", label)
    runner = _WEEKLY_RUNNERS.get(flow_key)
    if runner is None:
        controller.logger.warning("[%s] 没有对应的执行入口（flow_key=%s），跳过", label, flow_key)
        return None
    try:
        ok, msg = runner(controller.logger, stop_check=_runner_stop_check(controller))
    except Exception as exc:  # noqa: BLE001 - 每周流程失败不能拖垮当天一条龙
        controller.logger.warning("[%s] 执行异常: %s", label, exc)
        return (f"{label:20} ❌ 执行异常: {exc}", False)
    return (f"{label:20} {'✅' if ok else '❌'} {msg}", ok)


def _append_weekly_report(
    controller, app_key: str, report: List[str], warnings: List[str]
) -> None:
    """跑每周流程并把结果写进批次报告/警告（两条出口共用）。"""
    weekly = _run_pending_weekly_flow(controller, app_key)
    if weekly is None:
        return
    line, ok = weekly
    report.append(line)
    if not ok:
        warnings.append(line)


# ── 版本周期流程（崩铁戏言成真，42 天/版本更新对齐，2026-11-12）────────
# 与附加月流程同构：每条流程独立 flow_key、独立 `version_cycle:<KEY>` 标记、
# 独立成败；主流程（月商店/周常）失败、已完成、被禁用都不会阻断这里。
# 门控本体在 background_template_runner._run_version_cycle_flow（版本号变化
# 才跑 + 未开服顺延 + 日历不可用 42 天 CD 兜底），本层只管 enabled 短路、
# 维护顺延与调度接线。
_EXTRA_VERSION_CYCLE_FLOWS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    # 2026-12-24 定案：崩铁版本七日签到（主世界 F1 旅情事记 → 巡星之礼送十连），
    # 开服第 7 天起自动领满（open_delay_days=6），与戏言成真各自独立标记。
    "HonkaiStarRail": (
        ("HSR_VERSION_SHOP", "崩铁戏言成真商店"),
        ("HSR_VERSION_SIGNIN", "崩铁版本七日签到"),
    ),
    # 2026-12-06 定案：鸣潮海市兑换（残振珊瑚 → 浮金波纹/铸潮波纹各买满 7）
    # 限购次数随新版本重置，与自然月无关，同样走版本周期门控。
    "WutheringWaves": (("WUWA_VERSION_SHOP", "鸣潮海市兑换"),),
    # 2026-12-20 定案：异环猎人交易所随版本刷新货架（页头倒计时 ~42 天），环石 /
    # 三重钥匙 / 材料自选箱逐卡买空。与 NTE_MONTHLY（集市兑换 → 迷迭兑换，自然月）
    # 互不影响：各自标记、各自成败。
    # 2026-12-24 定案：异环版本七日签到（主世界 F4 活动 → 环期赠礼送十连），
    # 开服第 7 天起自动领满（open_delay_days=6），与猎人交易所各自独立标记。
    "NevernessToEverness": (
        ("NTE_VERSION_SHOP", "异环猎人交易所"),
        ("NTE_VERSION_SIGNIN", "异环版本七日签到"),
    ),
}
_EXTRA_VERSION_CYCLE_RUNNERS: Dict[str, Callable[..., Tuple[bool, str]]] = {
    "HSR_VERSION_SHOP": run_hsr_version_shop_background,
    "HSR_VERSION_SIGNIN": run_hsr_version_signin_background,
    "WUWA_VERSION_SHOP": run_wuwa_version_shop_background,
    "NTE_VERSION_SHOP": run_nte_version_shop_background,
    "NTE_VERSION_SIGNIN": run_nte_version_signin_background,
}

# 本批次已检查过版本商店的游戏（批次开始时清空，收尾补漏不再重复触发）。
_VERSION_CYCLE_CHECKED: set = set()


def _run_pending_version_cycle_flow(
    controller, app_key: str, flow_key: str, label: str
) -> Optional[Tuple[str, bool]]:
    """版本商店到期时补跑一次，返回 (报告行, 是否成功)；不到期/禁用返回 None。"""
    if controller.stop_current_task:
        return None
    # enabled=false 在调度层短路（恶名狩猎同款）：只靠 run_flow 的检查会把
    # 「流程已禁用」计成失败写 ❌，且不写标记导致每批次重试。
    # 2026-12-12：开关升级为 is_periodic_flow_enabled（GUI 开关优先）。
    if not is_periodic_flow_enabled(flow_key):
        controller.logger.info("[%s] 流程已禁用，跳过", label)
        return None
    # 维护/更新窗口内不启动客户端（镜像月商店口径）：新版本的采购顺延到
    # 开服后的下一次批次，标记不写、自动重试。
    try:
        from ..services.game_update_calendar import get_maintenance_state

        maintenance = get_maintenance_state(app_key)
    except Exception as exc:  # noqa: BLE001 - 日历模块不可用就当没维护
        controller.logger.debug("[%s] 维护状态检查失败: %s", label, exc)
        maintenance = None
    if maintenance:
        controller.logger.info("[%s] 游戏维护中，版本商店顺延到下次批次", label)
        return None
    controller.logger.info("[%s] 版本商店到期，随日常自动补跑一次", label)
    runner = _EXTRA_VERSION_CYCLE_RUNNERS.get(flow_key)
    if runner is None:
        controller.logger.warning("[%s] 没有对应的执行入口（flow_key=%s），跳过", label, flow_key)
        return None
    try:
        ok, msg = runner(controller.logger, stop_check=_runner_stop_check(controller))
    except Exception as exc:  # noqa: BLE001 - 版本商店失败不能拖垮当天一条龙
        controller.logger.warning("[%s] 执行异常: %s", label, exc)
        return (f"{label:20} ❌ 执行异常: {exc}", False)
    return (f"{label:20} {'✅' if ok else '❌'} {msg}", ok)


def _run_extra_version_cycle_flows(
    controller, app_key: str, report: List[str], warnings: List[str]
) -> None:
    """跑该游戏的版本周期流程（崩铁戏言成真）。

    `_VERSION_CYCLE_CHECKED` 仍按 app 记，收尾补漏不会重复触发。
    """
    _VERSION_CYCLE_CHECKED.add(app_key)
    for flow_key, label in _EXTRA_VERSION_CYCLE_FLOWS.get(app_key, ()):
        if controller.stop_current_task:
            return
        one = _run_pending_version_cycle_flow(controller, app_key, flow_key, label)
        if one is not None:
            _emit_monthly_line(controller, one, report, warnings)


def _sweep_pending_version_cycle_flows(
    controller, report: List[str], warnings: List[str]
) -> None:
    """批次收尾补漏：当天没进批次的游戏，版本商店到期也要补跑（同月商店补漏口径）。

    2026-11-02 月商店的洞在版本周期同样成立：流程只在「该游戏当天在批次里」
    时触发，用户没勾/批次被打断就永远轮不到。已购过的只读一次标记直接返回
    （零窗口操作）。
    """
    if controller.stop_current_task:
        return
    pending = [
        app_key for app_key in _EXTRA_VERSION_CYCLE_FLOWS
        if app_key not in _VERSION_CYCLE_CHECKED
    ]
    if not pending:
        return
    controller.logger.info(
        "[一条龙] 收尾补跑到期的版本商店：%s", "、".join(pending)
    )
    for app_key in pending:
        if controller.stop_current_task:
            controller.logger.info("[一条龙] 收尾补跑版本商店期间用户已请求停止，中止")
            return
        _run_extra_version_cycle_flows(controller, app_key, report, warnings)


# ── N 天周期流程（2026-12-12）：终末地战争回响三档 ─────────────────────────
# 与月度/每周/版本周期同构，interval_flow 纯函数是「距上次成功 ≥ N 天」的门控；
# 但战争回响 2026-12-19 起改成**按赛季轮换周对齐**（runtime/endfield_war_echo：
# 森空岛 warEchoes 当周星级未满、且距换批还有 20 分钟以上才跑），N 天只作降级
# 兜底——读不到周状态时用 7 天：赛季里每周换一批三关，≥7 天的采样不会整轮漏掉，
# 只是可能拖到换批前一天（原先是 14 天，等于隔一周打一次，整轮漏）。
# 任务内部按星级跳过已通关的档，重复执行无副作用；执行走 ok-ef 的调度层专用
# 方案 WarEchoDirect（app_config 的 periodic_launch_options，不进 GUI「启动
# 方式」下拉；ok-ef.exe -t WarEchoBothTask -e，类名匹配对任务列表排序免疫）。
# 成功后写 interval_flow:<KEY>=YYYY-MM-DD 与 war_echo_week:<KEY>=<周身份>；
# 失败不写标记，下次批次自动重试。
# 2026-12-15：任务扩成普通/困难/残酷三档（3 星），结算后自检目标星级全亮，
# 并在 ok-ef 日志落 WarEchoBothTask:WarEchoResult:SUCCESS/FAIL 标记；
# 调度层只认本次运行时间点之后的 SUCCESS 标记才写标记——ok-ef 单次任务失败时
# 仍以 0 退出并打「Successfully Executed Task」，不能只看进程正常退出。
_INTERVAL_FLOW_BY_APP: Dict[str, Tuple[str, str, int, str]] = {
    "ArknightsEndfield": ("EF_WAR_ECHO", "终末地战争回响三档", 7, "WarEchoDirect"),
}

# 同一游戏可挂多条 N 天/周门控流程（仿「附加月度/附加版本周期」的既有做法）。
# 终末地物资调度全买：清空溢出调度券前 48 小时（周一 04:00 前的周末）跑一次，
# 向上游 ok-ef 的 `MaterialDispatchBuyAllTask` 下单；门控在
# runtime/endfield_material_dispatch.evaluate_gate，成功后写周标记 + 间隔标记。
_EXTRA_INTERVAL_FLOWS: Dict[str, List[Tuple[str, str, int, str]]] = {
    "ArknightsEndfield": [
        ("EF_MATERIAL_DISPATCH", "终末地物资调度全买", 7, "MaterialDispatchDirect"),
    ],
}

# 走「按周对齐」门控的流程（其余仍纯 N 天）。GUI 周期文案显示「每周」：
# EF_WAR_ECHO 看赛季轮换周（endfield_war_echo.evaluate_gate），
# EF_MATERIAL_DISPATCH 看清空前 48 小时窗口（endfield_material_dispatch.evaluate_gate）。
_WEEK_GATED_INTERVAL_FLOWS = frozenset({"EF_WAR_ECHO", "EF_MATERIAL_DISPATCH"})


# 本批次已检查过周期流程的游戏（批次开始时清空，收尾补漏不再重复触发）。
_INTERVAL_CHECKED: set = set()

_WAR_ECHO_RESULT_PREFIX = "WarEchoBothTask:WarEchoResult:"
_MATERIAL_DISPATCH_RESULT_PREFIX = "MaterialDispatchBuyAllTask:MaterialDispatchResult:"
_WAR_ECHO_RESULT_RE = re.compile(re.escape(_WAR_ECHO_RESULT_PREFIX) + r"(SUCCESS|FAIL)")
_RESULT_PREFIX_BY_FLOW = {
    "EF_WAR_ECHO": _WAR_ECHO_RESULT_PREFIX,
    "EF_MATERIAL_DISPATCH": _MATERIAL_DISPATCH_RESULT_PREFIX,
}
_LOG_LINE_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
# 仓库内规范版本：ok-ef 工作目录里的 ok_tasks 虽然升级免疫，但过去只存在本机、
# 不进版本库；改为仓库存一份，调度前自动同步到 ok-ef 工作目录（2026-12-15）。
_WAR_ECHO_TASK_SOURCE = (
    Path(__file__).resolve().parents[3] / "tools" / "ok_ef_tasks" / "war_echo_both_task.py"
)
_MATERIAL_DISPATCH_TASK_SOURCE = (
    Path(__file__).resolve().parents[3] / "tools" / "ok_ef_tasks" / "material_dispatch_buy_all_task.py"
)
# 登录活动页兜底辅助模块（周年庆典月卡全屏页，2026-12-30）：随两份自定义任务一起同步，
# 任务模块 import 时把兜底包到 GameFlowMixin.is_main 上（上游 DailyTask 也受益）。
_ENDFIELD_LOGIN_GUARD_SOURCE = (
    Path(__file__).resolve().parents[3] / "tools" / "ok_ef_tasks" / "endfield_login_guard.py"
)
_ENDFIELD_LOGIN_GUARD_NAME = "endfield_login_guard.py"
# ok-ef 插件包 id：与 tools/ok_ef_tasks/build_plugin.py 打出的 manifest.json 的 file_name
# 必须一致，也是 ok-script 解包目录 working/ok_import/<id>/ 的名字。
OK_EF_PLUGIN_ID = "gameauto_endfield"


def _ok_ef_plugin_folder(root: Path, plugin_id: str = OK_EF_PLUGIN_ID) -> Optional[Path]:
    """ok-ef 已装同 id 插件时返回插件目录，没装返回 None。

    ok-script 把 GitHub Release 装下来的插件解到 `working/ok_import/<file_name>/`
    （`manifest.json` 在包根，`scan_import_folders()` 按这一层扫），同目录
    `.ok-plugin-source.json` 记 {repository, tag, asset_name} 供插件自动更新比对版本。

    为什么调度层要知道这件事（2026-12-27 方案 C）：装了插件后任务由插件 manifest.tasks
    提供，若再往 `ok_tasks/` 写裸 py，同一类名会被加载两份（插件一次 + 自定义扫描一次）。
    """
    folder = Path(root) / "data" / "apps" / "ok-ef" / "working" / "ok_import" / plugin_id
    manifest = folder / "manifest.json"
    if not manifest.is_file():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    declared = str(data.get("file_name") or "").strip()
    if declared and declared != plugin_id:
        return None
    return folder


def _ok_ef_install_root(app_key: str) -> Path:
    """从 app_config 的 ok-ef 启动器路径推导安装根目录（launcher 的上级）。"""
    cfg = get_app_config(app_key) or {}
    launcher = str(((cfg.get("_discovery") or {}).get("launcher") or cfg.get("launcher") or "")).strip()
    if not launcher:
        for opt in cfg.get("periodic_launch_options") or []:
            if isinstance(opt, dict) and str(opt.get("launcher") or "").strip():
                launcher = str(opt["launcher"]).strip()
                break
    if not launcher:
        return Path()
    try:
        return Path(launcher).resolve().parent
    except OSError:
        return Path(launcher).parent


def _sync_ok_ef_custom_task(
    app_key: str,
    logger,
    *,
    source: Optional[Path],
    default_source: Path,
    target_name: str,
    label: str,
    install_root: Optional[Path] = None,
    extras: Optional[List[Tuple[Path, str]]] = None,
) -> Optional[Path]:
    """把仓库内自定义 ok-ef 任务同步到 `working/ok_tasks/`（通用实现）。

    返回目标路径；源文件/安装目录缺失或写入失败返回 None（只告警，不抛异常）。
    内容相同不重写（避免无谓落盘）；先写 .tmp 再 replace，避免半截文件被 ok-ef 加载。
    ``extras`` 是任务模块依赖的辅助文件 ``[(源路径, 目标文件名)]``（如登录页兜底模块），
    与主任务一起写进同一 ok_tasks 目录；辅助文件缺失/写入失败只告警，不否定主任务同步。

    装了同 id 插件（方案 C，2026-12-27）时**不写裸 py**，返回插件目录：任务已由
    `ok_import/<id>/manifest.json` 的 tasks 提供，再写一份会让同类名被加载两次。
    """
    root = Path(install_root) if install_root is not None else _ok_ef_install_root(app_key)
    if not str(root) or str(root) == ".":
        if logger is not None:
            logger.warning("[%s] 无法从配置推导 ok-ef 安装目录", label)
        return None
    plugin = _ok_ef_plugin_folder(root)
    if plugin is not None:
        if logger is not None:
            logger.info(
                "[%s] ok-ef 已装插件 %s（%s），跳过写裸 py，避免同名任务双份加载",
                label,
                OK_EF_PLUGIN_ID,
                plugin,
            )
        return plugin
    source_path = Path(source) if source is not None else default_source
    if not source_path.is_file():
        if logger is not None:
            logger.warning("[%s] 仓库内自定义任务不存在: %s", label, source_path)
        return None
    target = root / "data" / "apps" / "ok-ef" / "working" / "ok_tasks" / target_name
    try:
        data = source_path.read_bytes()
        if not (target.is_file() and target.read_bytes() == data):
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(target)
            ensure_owner_full_control(target)
            if logger is not None:
                logger.info("[%s] 已同步自定义 ok-ef 任务: %s", label, target)
    except OSError as exc:
        if logger is not None:
            logger.warning("[%s] 同步自定义 ok-ef 任务失败: %s", label, exc)
        return None
    for extra_source, extra_name in extras or ():
        _sync_ok_ef_extra_file(target.parent, extra_source, extra_name, logger, label)
    return target


def _sync_ok_ef_extra_file(
    target_dir: Path, source: Path, name: str, logger, label: str
) -> Optional[Path]:
    """同步自定义任务的辅助文件到 ok_tasks（内容相同不重写；失败只告警返回 None）。"""
    source_path = Path(source)
    if not source_path.is_file():
        if logger is not None:
            logger.warning("[%s] 仓库内 ok-ef 辅助文件不存在: %s", label, source_path)
        return None
    target = target_dir / name
    try:
        data = source_path.read_bytes()
        if target.is_file() and target.read_bytes() == data:
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        ensure_owner_full_control(target)
    except OSError as exc:
        if logger is not None:
            logger.warning("[%s] 同步 ok-ef 辅助文件失败: %s", label, exc)
        return None
    if logger is not None:
        logger.info("[%s] 已同步 ok-ef 辅助文件: %s", label, target)
    return target


def _ensure_ok_ef_war_echo_task(
    app_key: str, logger=None, *, source: Optional[Path] = None, install_root: Optional[Path] = None
) -> Optional[Path]:
    """把仓库内 war_echo_both_task.py（+ 登录页兜底模块）同步到 ok-ef 的 working/ok_tasks/。"""
    return _sync_ok_ef_custom_task(
        app_key,
        logger,
        source=source,
        default_source=_WAR_ECHO_TASK_SOURCE,
        target_name="war_echo_both_task.py",
        label="战争回响",
        install_root=install_root,
        extras=[(_ENDFIELD_LOGIN_GUARD_SOURCE, _ENDFIELD_LOGIN_GUARD_NAME)],
    )


def _ensure_ok_ef_material_dispatch_task(
    app_key: str, logger=None, *, source: Optional[Path] = None, install_root: Optional[Path] = None
) -> Optional[Path]:
    """把仓库内 material_dispatch_buy_all_task.py（+ 登录页兜底模块）同步到 ok-ef 的 working/ok_tasks/。"""
    return _sync_ok_ef_custom_task(
        app_key,
        logger,
        source=source,
        default_source=_MATERIAL_DISPATCH_TASK_SOURCE,
        target_name="material_dispatch_buy_all_task.py",
        label="物资调度",
        install_root=install_root,
        extras=[(_ENDFIELD_LOGIN_GUARD_SOURCE, _ENDFIELD_LOGIN_GUARD_NAME)],
    )


def sync_ok_ef_custom_tasks(app_key: str, logger=None) -> bool:
    """启动任何终末地 ok-ef 任务前同步仓库内自定义任务与登录页兜底（幂等）。

    ok-ef 启动时会加载 ok_tasks 下全部 .py，登录页兜底随任务模块 import 生效，
    所以日常（-t 1，上游 DailyTask）和周期单任务都需要先把最新文件放进 ok_tasks。
    任一同步失败返回 False（调用方只告警，不阻断启动）。
    """
    if app_key != "ArknightsEndfield":
        return True
    war = _ensure_ok_ef_war_echo_task(app_key, logger)
    material = _ensure_ok_ef_material_dispatch_task(app_key, logger)
    return war is not None and material is not None


def _ok_ef_log_dir_for(app_key: str) -> str:
    """取 ok-ef 日志目录：优先顶层 ok_script_log_monitor.log_dir，再回落 _discovery。"""
    cfg = get_app_config(app_key) or {}
    direct = cfg.get("ok_script_log_monitor")
    if isinstance(direct, dict) and str(direct.get("log_dir") or "").strip():
        return str(direct["log_dir"]).strip()
    monitors = ((cfg.get("_discovery") or {}).get("monitors") or {})
    if isinstance(monitors, dict):
        for name, mon in monitors.items():
            if not isinstance(mon, dict):
                continue
            log_dir = str(mon.get("log_dir") or "").strip()
            if log_dir and ("ok-script" in str(name) or "ok-script" in str(mon.get("file_pattern") or "")):
                return log_dir
    return ""


def _read_ok_ef_result_since(log_dir: str, since_ts: float, marker_prefix: str) -> Optional[str]:
    """读 ok-ef 日志中 since_ts 之后最后一条结果标记（SUCCESS/FAIL/None）。

    ok-ef 的 -e 单次任务无论成功失败都会以 0 退出并打印 Successfully Executed Task，
    所以必须以任务自己落的结果标记为准；时间过滤防止旧运行的 SUCCESS 冒充本次。
    marker_prefix 形如 `WarEchoBothTask:WarEchoResult:`。
    """
    if not log_dir:
        return None
    try:
        log_dir_path = Path(log_dir)
    except (TypeError, ValueError):
        return None
    if not log_dir_path.is_dir():
        return None
    marker_re = re.compile(re.escape(marker_prefix) + r"(SUCCESS|FAIL)")
    result: Optional[str] = None
    files = []
    for path in log_dir_path.glob("ok-script*.log"):
        try:
            if path.stat().st_mtime >= since_ts - 5:
                files.append(path)
        except OSError:
            continue
    for path in sorted(files, key=lambda p: p.stat().st_mtime):
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for line in lines:
            match = marker_re.search(line)
            if not match:
                continue
            ts_match = _LOG_LINE_TS_RE.match(line)
            if ts_match:
                try:
                    ts = datetime.strptime(ts_match.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
                except ValueError:
                    ts = None
                if ts is not None and ts < since_ts - 2:
                    continue
            result = match.group(1)
    return result


def _read_war_echo_result_since(log_dir: str, since_ts: float) -> Optional[str]:
    """读战争回响结果标记（保留旧入口名，套件与既有调用点兼容）。"""
    return _read_ok_ef_result_since(log_dir, since_ts, _WAR_ECHO_RESULT_PREFIX)


def _verify_interval_flow_result(
    app_key: str, flow_key: str, since_ts: float, logger
) -> Optional[str]:
    """周期流程结果复核：返回失败原因字符串则改判失败，None 表示通过。

    覆盖终末地两条自定义 ok-ef 任务：EF_WAR_ECHO（战争回响三档）与
    EF_MATERIAL_DISPATCH（物资调度全买）。必须读到本次运行的 SUCCESS 标记；
    没有标记或 FAIL 都按失败处理，不写本周/间隔标记、下批重试。
    """
    marker_prefix = _RESULT_PREFIX_BY_FLOW.get(flow_key)
    if not marker_prefix:
        return None
    log_dir = _ok_ef_log_dir_for(app_key)
    marker = _read_ok_ef_result_since(log_dir, since_ts, marker_prefix)
    if marker == "SUCCESS":
        return None
    if marker == "FAIL":
        if flow_key == "EF_WAR_ECHO":
            return "战争回响任务报告失败（目标档位星级未全亮）"
        return "物资调度全买任务报告失败（仍有未买完的目标道具）"
    logger.warning("[%s] 未读到周期流程结果标记（log_dir=%s）", app_key, log_dir or "<空>")
    if flow_key == "EF_WAR_ECHO":
        return "未读到战争回响结果标记（无法确认星级）"
    return "未读到物资调度结果标记（无法确认已全买）"


def iter_periodic_flows() -> List[Dict[str, str]]:
    """聚合全部周期门控流程（GUI「随日常自动执行」开关列表的数据源）。

    顺序固定：主月度 → 附加月度 → 每周 → 版本周期 → N 天周期；每条带
    flow_key / label / cycle / game（display_name）。新增周期流程只要挂进
    对应映射，这里自动收录，GUI 不用改。
    """
    from ..settings import get_app_display_name

    rows: List[Dict[str, str]] = []
    for app_key, (flow_key, label) in _MONTHLY_FLOW_BY_APP.items():
        rows.append({
            "flow_key": flow_key, "label": label, "cycle": "每月",
            "game": get_app_display_name(app_key),
        })
    for app_key, extras in _EXTRA_MONTHLY_FLOWS.items():
        game = get_app_display_name(app_key)
        for flow_key, label in extras:
            rows.append({
                "flow_key": flow_key, "label": label, "cycle": "每月",
                "game": game,
            })
    for app_key, (flow_key, label) in _WEEKLY_FLOW_BY_APP.items():
        rows.append({
            "flow_key": flow_key, "label": label, "cycle": "每周",
            "game": get_app_display_name(app_key),
        })
    for app_key, extras in _EXTRA_VERSION_CYCLE_FLOWS.items():
        game = get_app_display_name(app_key)
        for flow_key, label in extras:
            rows.append({
                "flow_key": flow_key, "label": label, "cycle": "版本",
                "game": game,
            })
    for app_key, (flow_key, label, days, _choice) in _INTERVAL_FLOW_BY_APP.items():
        cycle = "每周" if flow_key in _WEEK_GATED_INTERVAL_FLOWS else f"每{days}天"
        rows.append({
            "flow_key": flow_key, "label": label, "cycle": cycle,
            "game": get_app_display_name(app_key),
        })
    for app_key, extras in _EXTRA_INTERVAL_FLOWS.items():
        game = get_app_display_name(app_key)
        for flow_key, label, days, _choice in extras:
            cycle = "每周" if flow_key in _WEEK_GATED_INTERVAL_FLOWS else f"每{days}天"
            rows.append({
                "flow_key": flow_key, "label": label, "cycle": cycle,
                "game": game,
            })
    return rows


def _interval_flow_due_now(
    controller, app_key: str, flow_key: str, interval_days: int
) -> Tuple[bool, Optional[Any]]:
    """这一刻要不要跑该周期流程（返回 (是否到期, 当周状态)）。

    按周对齐的流程先问各自门控：
    - EF_WAR_ECHO → endfield_war_echo.evaluate_gate（当周是否满星 / 本周是否已打过 /
      离换批还剩多久）；拿不到周数据返回 None，回落 N 天口径；
    - EF_MATERIAL_DISPATCH → endfield_material_dispatch.evaluate_gate（清空溢出调度券
      前的 48 小时周末窗口 + 本期是否已买完）；门控自身异常也回落 N 天。
    两条路都不会整轮漏，只是精度不同，所以门控自身异常也只降级不抛出。
    """
    if flow_key == "EF_MATERIAL_DISPATCH":
        try:
            gate = endfield_material_dispatch.evaluate_gate(flow_key, app_key)
        except Exception as exc:  # noqa: BLE001 - 门控异常按 N 天兜底，不阻断当天批次
            controller.logger.warning("[%s] 周末采购门控判定异常，回落 N 天口径: %s", flow_key, exc)
            gate = None
        if gate is not None:
            due, reason, identity = gate
            if due:
                controller.logger.info("[%s] 本轮待跑：%s", flow_key, reason)
            else:
                controller.logger.info("[%s] 本轮不跑：%s", flow_key, reason)
            return due, identity
        controller.logger.info("[%s] 未拿到周末采购门控结论，回落每 %s 天口径", flow_key, interval_days)
    elif flow_key in _WEEK_GATED_INTERVAL_FLOWS:
        try:
            gate = endfield_war_echo.evaluate_gate(flow_key, app_key)
        except Exception as exc:  # noqa: BLE001 - 门控异常按 N 天兜底，不阻断当天批次
            controller.logger.warning("[%s] 周门控判定异常，回落 N 天口径: %s", flow_key, exc)
            gate = None
        if gate is not None:
            due, reason, week_state = gate
            if due:
                controller.logger.info("[%s] 本轮待跑：%s", flow_key, reason)
            else:
                controller.logger.info("[%s] 本轮不跑：%s", flow_key, reason)
            return due, week_state
        controller.logger.info("[%s] 未拿到周门控结论，回落每 %s 天口径", flow_key, interval_days)
    return is_interval_flow_due(flow_key, interval_days), None


def _interval_entries_for(app_key: str) -> List[Tuple[str, str, int, str]]:
    """该游戏的全部 N 天/周门控流程：主映射在前，附加映射按声明顺序在后。"""
    entries = []
    main = _INTERVAL_FLOW_BY_APP.get(app_key)
    if main is not None:
        entries.append(main)
    entries.extend(_EXTRA_INTERVAL_FLOWS.get(app_key, []))
    return entries


def _run_pending_interval_flow(
    controller, app_key: str, entry: Optional[Tuple[str, str, int, str]] = None
) -> Optional[Tuple[str, bool]]:
    """该游戏的周期流程到期时补跑一次，返回 (报告行, 是否成功)。

    entry 缺省时取主映射（单测/旧调用兼容）；附加流程由 _append_interval_report
    显式传入自己的 entry。
    未到期、无映射、用户请求停止、维护窗口内都返回 None（零窗口操作）。
    """
    if controller.stop_current_task:
        return None
    if entry is None:
        entry = _INTERVAL_FLOW_BY_APP.get(app_key)
    if entry is None:
        return None
    flow_key, label, interval_days, script_choice = entry
    # GUI 开关（is_periodic_flow_enabled）优先，回落 flow_configs（战回无
    # flow_configs 条目时按 default=True）。
    if not is_periodic_flow_enabled(flow_key):
        controller.logger.info("[%s] 流程已禁用，跳过", label)
        return None
    due, week_state = _interval_flow_due_now(controller, app_key, flow_key, interval_days)
    if not due:
        return None

    # 维护/更新窗口内不启动客户端（镜像月商店口径）：顺延到开服后的下一次
    # 批次，标记不写、自动重试。
    try:
        from ..services.game_update_calendar import get_maintenance_state

        maintenance = get_maintenance_state(app_key)
    except Exception as exc:  # noqa: BLE001 - 日历模块不可用就当没维护
        controller.logger.debug("[%s] 维护状态检查失败: %s", label, exc)
        maintenance = None
    if maintenance:
        controller.logger.info("[%s] 游戏维护中，周期流程顺延到下次批次", label)
        return None

    controller.logger.info(
        "[%s] 周期已到，随日常自动补跑一次（启动方案 %s）", label, script_choice
    )
    sync_task = None
    if flow_key == "EF_WAR_ECHO":
        sync_task = _ensure_ok_ef_war_echo_task
    elif flow_key == "EF_MATERIAL_DISPATCH":
        sync_task = _ensure_ok_ef_material_dispatch_task
    if sync_task is not None and sync_task(app_key, controller.logger) is None:
        controller.logger.warning("[%s] 未能同步 ok-ef 自定义任务，按 ok-ef 目录现有任务文件执行", label)
    started_at = time.time()
    try:
        ok, msg, _duration = controller.execute_task(app_key, script_choice)
    except Exception as exc:  # noqa: BLE001 - 周期流程失败不能拖垮当天一条龙
        controller.logger.warning("[%s] 执行异常: %s", label, exc)
        return (f"{label:20} ❌ 执行异常: {exc}", False)
    if ok:
        verify_msg = _verify_interval_flow_result(app_key, flow_key, started_at, controller.logger)
        if verify_msg:
            controller.logger.warning("[%s] 结果复核未通过: %s", label, verify_msg)
            return (f"{label:20} ❌ {verify_msg}（下次运行重试）", False)
        mark_interval_flow_done(flow_key)
        if week_state is not None:
            # 周标记是"本期已做过"的唯一依据：换期/换批后身份变化，自然重新参与调度。
            try:
                if flow_key == "EF_WAR_ECHO":
                    endfield_war_echo.mark_week_done(
                        flow_key, endfield_war_echo.week_identity(week_state)
                    )
                elif flow_key == "EF_MATERIAL_DISPATCH":
                    endfield_material_dispatch.mark_week_done(flow_key, str(week_state))
            except Exception as exc:  # noqa: BLE001 - 标记写失败只影响下周去重
                controller.logger.warning("[%s] 写本周标记失败: %s", label, exc)
        return (f"{label:20} ✅ {msg}", True)
    # execute_task 走脚本报错止损（ok-ef 日志监控命中 FAIL 标记提前结束）时只回
    # 「脚本报错」；这里再读一次本次结果标记，把周期报告说清是任务自己判 FAIL
    # （2026-12-27 #1073：不能让失败只剩笼统的「脚本报错」/归错成 game_exited_unconfirmed）。
    marker_prefix = _RESULT_PREFIX_BY_FLOW.get(flow_key)
    if marker_prefix:
        marker = _read_ok_ef_result_since(
            _ok_ef_log_dir_for(app_key), started_at, marker_prefix
        )
        if marker == "FAIL":
            reason = (
                "战争回响任务报告失败（目标档位星级未全亮）"
                if flow_key == "EF_WAR_ECHO"
                else "物资调度全买任务报告失败（仍有未买完的目标道具）"
            )
            return (f"{label:20} ❌ {reason}（下次运行重试）", False)
    return (f"{label:20} ❌ {msg}（下次运行重试）", False)


def _append_interval_report(
    controller, app_key: str, report: List[str], warnings: List[str]
) -> None:
    """跑该游戏全部到期的 N 天/周门控流程并写进批次报告/警告（两条出口共用）。"""
    _INTERVAL_CHECKED.add(app_key)
    for entry in _interval_entries_for(app_key):
        one = _run_pending_interval_flow(controller, app_key, entry)
        if one is not None:
            _emit_monthly_line(controller, one, report, warnings)


def _sweep_pending_interval_flows(
    controller, report: List[str], warnings: List[str]
) -> None:
    """批次收尾补漏：当天没进批次的游戏，周期到期也要补跑（同月商店补漏口径）。"""
    if controller.stop_current_task:
        return
    pending = [k for k in _INTERVAL_FLOW_BY_APP if k not in _INTERVAL_CHECKED]
    if not pending:
        return
    controller.logger.info("[一条龙] 收尾补跑到期的周期流程：%s", "、".join(pending))
    for app_key in pending:
        if controller.stop_current_task:
            controller.logger.info("[一条龙] 收尾补跑周期流程期间用户已请求停止，中止")
            return
        _append_interval_report(controller, app_key, report, warnings)


# ---------------------------------------------------------------------------
# 周期项状态巡检（2026-12-20）：交出去的活也要有人报账。
#
# 用户原话「如果是交由外部软件执行，应当监控进度，不能说给别人了就不管了一问三不知」。
# 崩铁余烬兑换（HSR_MONTHLY → 三月七）、绝区零恶名狩猎（ZZZ_NOTORIOUS_HUNT → OneDragon
# 一条龙）在调度层都是「流程已禁用，跳过」一行 info 就完了，标记不会更新、报告里也没有
# 这一项 —— 于是过几周谁都答不出「到底做没做」。这里在批次收尾把四套门控
# （monthly / weekly / version / interval）的标记全量读一遍，给每一项一个明确状态：
#   已确认 / 本期未确认 / 已停用（外部负责 + 最后确认时间）/ 从无记录。
# 只读标记、不启动客户端、不写库，任何异常都吞掉（巡检不能拖垮批次收尾）。
# ---------------------------------------------------------------------------
def _periodic_specs() -> List[periodic_status.PeriodicSpec]:
    """当前接线的全部周期项（顺序即报告顺序：月 → 周 → 版本 → 间隔）。"""
    specs: List[periodic_status.PeriodicSpec] = []
    for _app_key, (flow_key, label) in _MONTHLY_FLOW_BY_APP.items():
        specs.append(periodic_status.PeriodicSpec(flow_key, label, periodic_status.CYCLE_MONTHLY))
    for _app_key, extras in _EXTRA_MONTHLY_FLOWS.items():
        for flow_key, label in extras:
            specs.append(periodic_status.PeriodicSpec(flow_key, label, periodic_status.CYCLE_MONTHLY))
    for _app_key, (flow_key, label) in _WEEKLY_FLOW_BY_APP.items():
        specs.append(periodic_status.PeriodicSpec(flow_key, label, periodic_status.CYCLE_WEEKLY))
    for _app_key, extras in _EXTRA_VERSION_CYCLE_FLOWS.items():
        for flow_key, label in extras:
            specs.append(periodic_status.PeriodicSpec(flow_key, label, periodic_status.CYCLE_VERSION))
    for _app_key, (flow_key, label, days, _choice) in _INTERVAL_FLOW_BY_APP.items():
        specs.append(
            periodic_status.PeriodicSpec(
                flow_key, label, periodic_status.CYCLE_INTERVAL, interval_days=days
            )
        )
    for _app_key, extras in _EXTRA_INTERVAL_FLOWS.items():
        for flow_key, label, days, _choice in extras:
            specs.append(
                periodic_status.PeriodicSpec(
                    flow_key, label, periodic_status.CYCLE_INTERVAL, interval_days=days
                )
            )
    # 同一 flow_key 可能既在主映射又在附加映射里（历史遗留），去重保序
    seen = set()
    unique: List[periodic_status.PeriodicSpec] = []
    for spec in specs:
        if spec.flow_key in seen:
            continue
        seen.add(spec.flow_key)
        unique.append(spec)
    return unique


def periodic_specs_for_ui() -> List[periodic_status.PeriodicSpec]:
    """GUI 用的周期项清单（2026-12-21）。

    与批次巡检**同一份定义**（`_periodic_specs()`）：界面上显示的周期与报告里
    巡检的周期必须是同一批，否则会出现「报告里有、界面没有」的假象。这里只做
    公开别名，不复制映射表。
    """
    return _periodic_specs()


def _report_periodic_status(
    controller, report: List[str], warnings: List[str]
) -> None:
    """批次收尾打印周期项状态；超期/无记录的进 warnings 与报告。

    外部脚本接管的项（崩铁余烬兑换→三月七、绝区零恶名狩猎→OneDragon）不再
    只报「已停用/最后确认」：`external_handoff` 会直接读外部工具自己的进度文件，
    用一个独立的 ✅/⚠️/❓ 行替换通用 handoff 行，并**每天进报告**（不只是告警时），
    这样「交给别人了」也能随时答出「本期做没做、做到几分」。
    """
    try:
        from ..storage.workflow_db import WorkflowDB

        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        lines: List[str] = []
        external_flows = set(external_handoff.flow_key_map())
        for spec in _periodic_specs():
            try:
                stored = db.get_task_meta(periodic_status.meta_key(spec))
            except Exception as exc:  # noqa: BLE001 - 单项读不到不拖垮整轮巡检
                controller.logger.debug("[周期巡检] 读取标记失败(%s): %s", spec.flow_key, exc)
                stored = None
            try:
                enabled = is_periodic_flow_enabled(spec.flow_key)
            except Exception:  # noqa: BLE001 - 开关读不到按"启用"判，宁可多报一行
                enabled = True
            state = periodic_status.evaluate(spec, stored=stored, enabled=enabled)
            if spec.flow_key in external_flows and state.status == periodic_status.STATUS_HANDOFF:
                # 外部监控行会给出实际进度，别再用「已停用、最后确认…」占一行
                continue
            line = periodic_status.format_line(state)
            lines.append(line)
            if periodic_status.needs_attention(state):
                controller.logger.warning("[周期巡检] %s", line)
                warnings.append(line)
                report.append(f"周期巡检{'':12}{line}")
            else:
                controller.logger.info("[周期巡检] %s", line)
        try:
            for progress in external_handoff.collect():
                line = external_handoff.format_line(progress)
                lines.append(line)
                # 交接项每天报账：不能因为「本期正常」就把这一行吞掉
                report.append(f"周期巡检{'':12}{line}")
                if external_handoff.needs_attention(progress):
                    controller.logger.warning("[周期巡检] %s", line)
                    warnings.append(line)
                else:
                    controller.logger.info("[周期巡检] %s", line)
        except Exception as exc:  # noqa: BLE001 - 外部监控坏了也不能丢通用巡检行
            controller.logger.warning("[周期巡检] 外部交接监控异常跳过: %s", exc, exc_info=True)
        if lines:
            controller.logger.info("[周期巡检] 共 %d 项周期流程/外部交接，状态如下：", len(lines))
    except Exception as exc:  # noqa: BLE001 - 巡检失败绝不影响批次结果
        controller.logger.warning("[周期巡检] 整体异常跳过（不影响批次结果）: %s", exc, exc_info=True)


@dataclass
class TaskAppResult:
    """单个应用的执行结果（_run_single_task 产出，run_task_batch 汇总上报）。

    state 五态：success / failed / skipped（维护跳过、今日已完成跳过、用户终止）
    / warning（运行时长不足 MIN_RUN_TIME 但脚本正常退出）/ stopped。
    should_stop_batch=True 表示发生不可恢复事件（FailSafe 紧急停止），整批终止。
    report_lines 是该任务的明细行（邮件正文与 UI 报告共用）。
    """
    app_key: str
    script_choice: Optional[str]
    effective_script_choice: Optional[str]
    display_name: str
    script_name: str
    label: str
    success: bool
    message: str
    duration: int
    time_str: str
    state: str
    report_lines: List[str] = field(default_factory=list)
    ok_script_attempt: Optional[OkScriptAttemptResult] = None
    bettergi_summary: Optional[BetterGIDailyRewardSummary] = None
    whimbox_lines: List[str] = field(default_factory=list)
    should_stop_batch: bool = False


@dataclass
class _TaskExecution:
    """单任务"执行"阶段的产物（`_execute_task_stage` 返回，内部用）。

    把"跑"和"判定/落库"分开：本结构只承载执行期产物，不含任何结论性归约。
    abort_result 非空表示 FailSafeAborted 已在此收口成"终止整批"的结果行，
    主流程应立即原样返回它，不再往后走判定与落库。
    """
    success: bool = False
    message: str = ""
    duration: int = 0
    ok_script_attempt: Optional[OkScriptAttemptResult] = None
    bettergi_summary: Optional[BetterGIDailyRewardSummary] = None
    whimbox_lines: List[str] = field(default_factory=list)
    abort_result: Optional[TaskAppResult] = None
    aborted_by: Optional[str] = None
    module_info: Dict[str, Any] = field(default_factory=dict)


# TaskBatchHooks 定义已下沉至 services.automation_batch（此处已在顶部导入并保持同名导出）


@dataclass
class TaskBatchResult:
    """整批执行结果：report 为汇总报告行（邮件/UI 共用），warnings 为非致命提示，
    startup_lines 为启动前签到的输出段。"""
    report: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    startup_lines: List[str] = field(default_factory=list)


def _apply_bettergi_verdict(success: bool, message: str, summary, stop_requested: bool) -> Tuple[bool, str]:
    """原神最终判定以 BetterGI 日志为准（2026-10-24 定案，双向覆盖）。

    监控跟踪的两项是「委托奖励」与「探索派遣」（BetterGILogMonitor._process_line）：
    - 日志未确认全部完成 → 失败（与旧口径一致，只降不升，避免超时漏判半途任务）；
    - 日志已确认全部完成 → 覆盖超时/退出异常等一票否决：BetterGI 实际已把委托
      奖励、探索派遣做完，监控超时只是收尾被杀——判成功，天然不触发统一重试；
    - 用户主动停止时不做任何覆盖，保持原判；
    - 监控不可用（None）保持旧的 fail-closed：成功也改判"日志监控不可用"。
    米游社便笺（每日委托计数）不再作为原神判定依据——cookie 过期时它整月无数据，
    曾把判定退化成"BetterGI 脚本行说了算"（2026-10-24 排查结论）。
    """
    if stop_requested:
        return success, message
    if summary is None:
        return False, "BetterGI 日志监控不可用"
    if not summary.all_completed:
        return False, summary.failure_message()
    if not success:
        return True, "BetterGI 日志确认今日委托奖励与探索派遣已完成"
    return success, message


def _apply_starrail_score_verdict(success: bool, message: str, logger, stop_requested: bool) -> Tuple[bool, str]:
    """崩铁（March7th）超时兜底：实训分数已达标的运行不再按超时一票否决。

    2026-10-24 定案，口径与原神 `_apply_bettergi_verdict` 对齐：
    March7th 日志里的「当前累计分数：X/500」达到上限即当日实训（活跃度）拿满，
    超时只是收尾被杀——改判成功，天然不触发统一重试。分数没达标/读不到时
    保持原判（部分完成的重试仍有意义；分数行只在跑到实训检查时才出现）。
    仅在 script=March7th 时启用（StarRailOneDragon 无此日志）。
    """
    if stop_requested or success:
        return success, message
    try:
        from ..services.starrail_daily_parser import parse_latest_starrail_log
        data = parse_latest_starrail_log()
        if not data:
            return success, message
        for t in data.get("tasks") or []:
            if str(t.get("task_name") or "") != "活跃度":
                continue
            extra = t.get("extra") or {}
            try:
                cur, total = int(extra.get("current")), int(extra.get("total"))
            except (TypeError, ValueError):
                continue
            if total > 0 and cur >= total:
                logger.info("[星铁] 实训分数已达 %s/%s，超时运行改判成功", cur, total)
                return True, "March7th 日志确认实训分数已达标"
    except Exception as exc:
        logger.debug("[星铁] 实训分数兜底判定跳过: %s", exc)
    return success, message


def _apply_zzz_activity_verdict(success: bool, message: str, logger, stop_requested: bool) -> Tuple[bool, str]:
    """绝区零（OneDragon）超时兜底：活跃度已满的运行不再按超时一票否决。

    2026-10-24 定案，口径与原神/崩铁对齐：OneDragon 日志里「活跃度奖励」
    节点的「活跃度已满」即当日活跃度拿满（等价于崩铁的分数达标），超时只是
    收尾被杀——改判成功，天然不触发统一重试。仅认「活跃度已满」这个显式信号
    （「日常奖励领取成功」可能是中途领箱，活跃度未必满）。日志未满/读不到时
    保持原判。OneDragon 只打枚举状态不打数值，因此没有崩铁那样的三态百分比。
    """
    if stop_requested or success:
        return success, message
    try:
        from ..services.zzz_daily_parser import parse_latest_zzz_log
        data = parse_latest_zzz_log()
        if not data:
            return success, message
        for t in data.get("tasks") or []:
            if str(t.get("task_name") or "") != "活跃度奖励":
                continue
            if t.get("status") == "success" and str(t.get("message") or "") == "活跃度已满":
                logger.info("[绝区零] 活跃度已满，超时运行改判成功")
                return True, "OneDragon 日志确认活跃度已满"
            break
    except Exception as exc:
        logger.debug("[绝区零] 活跃度兜底判定跳过: %s", exc)
    return success, message


def _load_api_key_progress_tasks(game_key: str, logger) -> List[Dict[str, Any]]:
    """从每日进度表取今天 API 侧的关键进度任务（命中 KEY_PROGRESS_TASKS 的非脚本项）。

    供事后日志复核合并进脚本记录：终末地的整体完成以查询接口的日活跃为准
    （定案口径），⭐送礼 等边角脚本任务失败不应改判整轮失败。
    读不到（无记录/查询异常）时返回空表，复核退回纯脚本口径，保留兜底改判能力。
    """
    from ..services.daily_progress_tracker import KEY_PROGRESS_TASKS

    names = KEY_PROGRESS_TASKS.get(game_key) or ()
    if not names:
        return []
    try:
        snapshot = get_tracker(WORKFLOW_DB_PATH).load_today()
    except Exception as exc:
        logger.warning("[日志复核] 读取 %s API 关键进度任务失败: %s", game_key, exc)
        return []
    for game in snapshot.games:
        if game.game_key != game_key:
            continue
        merged: List[Dict[str, Any]] = []
        for t in game.tasks:
            if (t.task_name or t.task_key) not in names or t.source == "script":
                continue
            merged.append({
                "task_key": t.task_key,
                "task_name": t.task_name,
                "status": t.status,
                "message": t.message,
                "extra": dict(t.extra or {}),
            })
        return merged
    return []


def _verify_script_log_result(app_key: str, effective_script_choice: Optional[str],
                              display_name: str, logger) -> Optional[str]:
    """事后日志复核：只做 success→failed 改判，不做反向；无当日日志时保持原判。

    覆盖：绝区零 OneDragon / 星铁 March7th / 鸣潮 ok-ww / 终末地 ok-ef / 异环 ok-nte /
    无限暖暖 whimbox（关键判定=朝夕心愿）。
    判定口径与展示卡片一致：走 GameDailyRecord.completion_state()，
    关键任务（如异环"日常领取"）说了算，而不是"有任何失败就全盘失败"——
    否则边角任务（如异象家具）一挂就会触发整轮重试，而领取类任务不可重入，
    重跑反而把已领取项全判失败（2026-10-03 事故）。
    无任务可判时沿用旧逻辑（parser 自带的 is_all_success）。
    终末地/鸣潮额外把当日 API 侧关键进度（日活跃/今日活跃）合并进记录，
    前提是复核前已查过 API（见 _auto_query_daily_progress 的预查询）。
    返回失败原因字符串则改判，返回 None 保持原判。
    """
    try:
        from ..games import get_profile
        from ..services.daily_progress_tracker import (
            KEY_STATUS_TASKS, DailyTaskRecord, GameDailyRecord,
        )

        profile = get_profile(app_key)
        if profile is None or not profile.daily_parser:
            return None
        # 崩铁只校验 March7th 日志；StarRailOneDragon 无对应日志文件，不误判
        if profile.verify_scripts and (effective_script_choice or "") not in profile.verify_scripts:
            return None
        data = profile.latest_daily_log()
        if data is None:
            return None
        # 复核口径：并入 API 关键计数（日活跃/今日活跃）。返回 True 表示
        # 「活跃度已满」等显式信号说了算，直接保持原判（异环 dayvalue 兜底）。
        if profile.augment_verify(data, _load_api_key_progress_tasks, logger):
            return None
        tag = profile.daily_tool
        tasks = data.get("tasks") or []
        if not tasks:
            # 解析不到任何任务：沿用 parser 自带结论（fail-closed，不 silent 成功）
            if data.get("is_all_success", False):
                return None
            errs = [str(e) for e in (data.get("errors") or []) if str(e).strip()]
            return "；".join(errs) if errs else f"{tag} 未正常结束"
        rec = GameDailyRecord(
            game_key=str(data.get("game_key") or ""),
            game_name=str(data.get("game_name") or ""),
            tasks=[DailyTaskRecord(
                task_key=str(t.get("task_key") or t.get("task_name") or ""),
                task_name=str(t.get("task_name") or t.get("task_key") or ""),
                source="script",
                status=str(t.get("status") or "pending"),
                message=str(t.get("message") or ""),
                extra=dict(t.get("extra") or {}),
            ) for t in tasks if isinstance(t, dict)],
            errors=list(data.get("errors") or []),
        )
        # 无限暖暖：KEY_STATUS_TASKS["nikki"]="朝夕心愿" 是 2026-10-06 定案的
        # 复核核心依据。但 completion_state() 只裁决 success/failed 二态：脚本被
        # 更新弹窗打断时 whimbox 没有汇总块，parser 给的是 pending（2026-11-13 实锤
        # 朝夕心愿 100/500 + 7 项 pending），会 break 到计数口径返回 "pending"；
        # 而本函数只在 == "failed" 时改判，于是「核心任务根本没做完」被静默当成
        # 成功、也不进统一重试。这里补上第三态：关键任务存在但状态不是
        # success/already/skipped 一律改判失败。只限暖暖——异环/绝区零的
        # KEY_STATUS 任务是领取类，pending 时贸然重跑会撞「已领取不可重入」
        # （2026-10-03 事故），它们继续走原 completion_state 口径。
        if profile.game_key == "nikki":
            key_names = KEY_STATUS_TASKS.get("nikki") or ()
            for t in rec.tasks:
                if (t.task_name or t.task_key) not in key_names:
                    continue
                if t.status in ("success", "already", "skipped"):
                    return None
                extra = t.extra if isinstance(t.extra, dict) else {}
                cur, total = extra.get("current"), extra.get("total")
                progress = f"（{cur}/{total}）" if cur is not None and total else ""
                return f"{tag} 朝夕心愿未完成{progress}（状态 {t.status}）"

        if rec.completion_state() != "failed":
            return None
        errs = [str(e) for e in (data.get("errors") or []) if str(e).strip()]
        return "；".join(errs) if errs else f"{tag} 未正常结束"
    except Exception as exc:
        logger.warning("[%s] 日志复核异常跳过: %s", display_name, exc, exc_info=True)
        return None


def ensure_qbittorrent_running(controller) -> bool:
    """确保 qBittorrent 在运行（下载类任务依赖；已运行返回 False）。

    未配置/路径失效时静默跳过——它不是所有批次的硬依赖。
    """
    # 2026-10-24 修正：path 为空（默认值，用户未配置）时 Popen([""]) 抛
    # WinError 87 参数错误，每个批次都刷一条 ERROR——未配置就直接跳过
    qbt_path = str(QBITTORRENT.get("path") or "").strip()
    if not qbt_path:
        controller.logger.debug("qBittorrent 未配置路径，跳过启动")
        return False
    if not ProcessSupervisor.find_process(QBITTORRENT["process_name"]):
        controller.logger.info("启动 qBittorrent...")
        try:
            subprocess.Popen(
                [qbt_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            controller.logger.info("qBittorrent 启动成功")
            return True
        except Exception as exc:
            controller.logger.error('qBittorrent 启动失败: %s', str(exc), exc_info=True)
            return False
    controller.logger.debug("qBittorrent 已在运行")
    return True


# API 权威的游戏：官方活跃度是每日完成的核心口径。这些游戏在日志复核前
# 必须先查一次 API，否则复核时数据库里没有当天 API 任务，日志里的边角失败
# 会把「日活跃 100/100」的当天判死（2026-10-31 终末地实锤）。
API_PROGRESS_GAMES = frozenset({"wuwa", "endfield", "nte"})


def _should_auto_query_api_progress(state: str, game_key: str, stopped: bool = False) -> bool:
    """任务结束后是否查询每日 API。

    success 一律查；failed/warning 只查 API 权威的游戏（鸣潮/终末地/异环）；
    skipped（维护跳过等）与用户停止不查，避免写入过期快照。
    """
    if stopped:
        return False
    if state == "success":
        return True
    return state in ("failed", "warning") and game_key in API_PROGRESS_GAMES


def _auto_query_daily_progress(controller, game_key: str, display_name: str) -> None:
    """一条龙跑完后，自动查询该游戏的每日数据并写入每日进度表。

    只查刚跑完的这一个游戏，不整批全量查询，避免无谓的接口调用。
    任何异常都不影响主流程——一条龙已经跑完，结果不受影响。
    """
    try:
        from ..clients.daily_checker import check_games_progress
        from ..settings import manager as cfg_manager

        config = cfg_manager.load(force=True)
        tracker = get_tracker(str(WORKFLOW_DB_PATH))
        result = check_games_progress(config, game_keys=[game_key], tracker=tracker)

        for game in result.games:
            if game.errors:
                controller.logger.info("[任务] %s 每日数据未取到：%s",
                                       display_name, "; ".join(map(str, game.errors)))
            else:
                done = sum(1 for t in game.tasks if t.is_completed)
                controller.logger.info(
                    "[任务] %s 每日数据已自动填入：%s（%d/%d 项完成）",
                    display_name, game.game_name, done, len(game.tasks))
    except Exception as exc:  # noqa: BLE001 - 自动查询失败绝不能影响主流程
        controller.logger.warning("[任务] %s 自动查询每日数据失败: %s", display_name, exc)


def _record_module_daily_items(tracker, game_key: str, game_name: str, items, logger) -> int:
    """把 ok-script 模块任务透传的子项结果逐条写入 daily_progress。

    ok-hna 的 DailyActivityTask.run() 会把精力作战/每日目标/今日活跃/里程碑/
    帮会助力/邮件等子项写进 task.info['DailyItems']，runner 原样透传
    （ModuleTaskResult.info），controller 在 execute_task 收尾时快照到
    last_module_task_info。子项结构与 record_task 对齐：
    {"key", "name", "status", "message", "current", "total"}，
    current/total 落 extra_json（对齐鸣潮「今日活跃 100/100」的展示口径）。

    覆盖语义与脚本重跑一致：failed/skipped 子项不覆盖当天已有的
    success/already 行（16:49 失败轮打了 6 场、18:25 成功轮体力耗尽没打，
    当天口径应保留「打 6 轮」的真实历史）；success 子项正常覆盖。
    任何异常只告警，不影响主流程。
    """
    recorded = 0
    if not isinstance(items, list):
        return recorded
    for item in items:
        if not isinstance(item, dict):
            continue
        # key 是 (date, game, task_key) UPSERT 主键的一部分，缺失一律跳过，
        # 不用 name 兜底——防第三方工程的任意文本混进 task_key
        key = str(item.get("key") or "").strip()
        if not key:
            continue
        status = str(item.get("status") or "success").strip()
        extra: dict = {}
        if item.get("current") is not None:
            extra["current"] = item["current"]
        if item.get("total") is not None:
            extra["total"] = item["total"]
        try:
            tracker.record_task(
                game_key=game_key,
                game_name=game_name,
                task_key=key,
                task_name=str(item.get("name") or key),
                status=status,
                source="script",
                message=str(item.get("message") or ""),
                extra=extra or None,
                protect_statuses=("success", "already") if status in ("failed", "skipped") else None,
            )
            recorded += 1
        except Exception as exc:  # noqa: BLE001 - 单个子项失败不拖垮其余
            logger.warning("[任务] %s 子项 %s 落库失败: %s", game_name, key, exc)
    return recorded


def _all_wool_subflows_skipped(message: str) -> bool:
    """WoolFlow 汇总消息里是否「每个真正跑过的子流程都是更新跳过」。

    汇总格式见 `run_wool_flow_background`：`MINIMAX ✅ DUMATE ⏭ 客户端更新中，跳过`。
    只有全部子流程都标 ⏭ 才算整批跳过；出现任何 ✅/❌ 都说明流程本身跑得动，
    不该把整批改写状态（部分成功的批次仍要让失败项照常重试与取证）。

    没有子流程执行（全禁用/未到刷新时间）时消息不含 ✅/❌/⏭ 子项，返回 False，
    由上游按原有「已跳过」成功口径处理。
    """
    text = str(message or "")
    if not is_updating_skip(text):
        return False
    # 逐个查 ✅ / ❌ 标记：任一存在即"有子流程跑过且成功/失败"
    if "✅" in text or "❌" in text:
        return False
    return "⏭" in text


def _is_module_mode(app_config: Dict[str, Any]) -> bool:
    """是否模块模式脚本（ok-ww / ok-hna / ok-sp）。

    模块模式（ok-ww / ok-hna / ok-sp runner）的结论来自 runner 的 task 返回值，
    所以既不用日志标记复核，也不吃 MIN_RUN_TIME 的短时长 warning。
    ok-ef/ok-nte 等走日志标记的脚本不在此列（script_name 不在白名单里）。
    """
    _module_mode_cfg = app_config.get("module_mode")
    return (
        isinstance(_module_mode_cfg, dict)
        and bool(_module_mode_cfg.get("enabled"))
        and str(app_config.get("script_name") or "") in ("ok-ww", "ok-hna", "ok-sp")
    )


def _maintenance_skip_result(
    controller,
    app_key: str,
    script_choice: Optional[str],
    effective_script_choice: Optional[str],
) -> Optional[TaskAppResult]:
    """官方公告维护窗口内先别启动：返回 skipped 结果，否则返回 None。

    快速记 skipped，桥接层会按公告开服时间自动补跑。比让 launcher/脚本白等
    5~60 分钟再失败更稳，也不会留下半开的启动器。standalone 任务没有维护窗口
    概念，直接放过。
    """
    if is_standalone_task(app_key):
        return None
    try:
        from ..services.game_update_calendar import get_maintenance_state
        _maint = get_maintenance_state(app_key)
    except Exception:
        _maint = None
    if not _maint:
        return None
    display_name = get_app_display_name(app_key)
    script_name = get_script_display_name(app_key, effective_script_choice)
    label = f"{display_name}({script_name})"
    open_dt = _maint.get("open_at_dt")
    open_txt = open_dt.strftime("%H:%M") if open_dt else "?"
    message = f"游戏维护中，预计 {open_txt} 开服（{_maint.get('version') or '版本更新'}）"
    controller.logger.info("[%s] %s，跳过本次启动并安排补跑", display_name, message)
    return TaskAppResult(
        app_key=app_key,
        script_choice=script_choice,
        effective_script_choice=effective_script_choice,
        display_name=display_name,
        script_name=script_name,
        label=label,
        success=False,
        message=message,
        duration=0,
        time_str="0秒",
        state="skipped",
        report_lines=[f"{label:20} ⏭️ {message}"],
        should_stop_batch=False,
    )


def _dispatch_standalone_flow(controller, app_key: str) -> Tuple[bool, str]:
    """跑 standalone 集合类任务（XMFlow/WoolFlow/QoderFlow/CJFlow）。

    停止回调一律走 controller.stop_current_task，保证用户点停止能立刻透进
    流程内部（2026-12-11 事故：wool 集合内部此前不响应停止）。
    FailSafeAborted 不在这里接：由 `_execute_task_stage` 收口成"终止整批"。
    """
    if app_key == "XMFlow":
        return run_xm_background(
            controller.logger,
            stop_check=lambda: controller.stop_current_task,
        )
    if app_key == "WoolFlow":
        # skip_done_today（2026-12-12）：批次统一重试再进集合时只补跑
        # 没跑成的项——当日已经 ✅ 的子流程不再重签一遍。
        return run_wool_background(
            controller.logger,
            stop_check=lambda: controller.stop_current_task,
            skip_done_today=True,
        )
    if app_key == "QoderFlow":
        return run_wool_flow_background(
            controller.logger,
            ["QODER"],
            stop_check=lambda: controller.stop_current_task,
        )
    # 只剩 CJFlow；每月商店已改为随对应游戏自动补跑，不再有独立任务
    return run_cj_background(
        controller.logger,
        stop_check=lambda: controller.stop_current_task,
    )


def _failsafe_task_result(
    controller,
    app_key: str,
    script_choice: Optional[str],
    display_name: str,
    exc: BaseException,
    duration: int,
) -> TaskAppResult:
    """pyautogui 紧急停止（鼠标被放到屏幕角落）的收口结果。

    视为用户想停：优雅失败 + should_stop_batch=True，让 run_task_batch 不重试、
    不跑后续任务，绝不裸抛 traceback。
    """
    controller.logger.warning("[%s] %s", display_name, exc)
    return TaskAppResult(
        app_key=app_key,
        script_choice=script_choice,
        effective_script_choice=script_choice,
        display_name=display_name,
        script_name=app_key,
        label=display_name,
        success=False,
        message=str(exc),
        duration=duration,
        time_str=time.strftime("%H:%M:%S"),
        state="failed",
        report_lines=[f"⏹ {exc}"],
        should_stop_batch=True,
    )


def _run_monitored_stage(
    controller, app_key: str, app_config: Dict[str, Any], script_choice: Optional[str],
    *, retry_short_circuit: bool = False,
) -> _TaskExecution:
    """常规脚本（原神 BetterGI/崩铁 March7th/绝区零 OneDragon/暖暖 whimbox）。

    监控 start() 含初始化（读现有日志/建快照），异常绝不能穿透烧掉整批
    ——旧代码这两处裸露在 try 外，_matching_files 竞态炸掉就是整批不跑
    （2026-11-09 审计 P2-1）。启动失败降级为"监控不可用"：原神走
    fail-closed 判定（log_found=False），暖暖走 monitor 超时兜底。

    retry_short_circuit=True（原神当天第二遍跑）时给 monitor 打开缩短模式：
    委托奖励/探索派遣一有结论就结束任务，不再等一条龙把狗粮跑完。
    """
    bettergi_monitor = None
    nikki_completion_monitor = None
    monitors: Dict[str, Any] = {}
    if app_key == "GenshinImpact":
        try:
            bettergi_monitor = start_bettergi_log_monitor(app_config, controller.logger)
        except Exception as exc:
            controller.logger.error('[GI监控] BetterGI 日志监控启动失败（按监控不可用处理）: %s', exc, exc_info=True)
            bettergi_monitor = None
        if bettergi_monitor is not None:
            if retry_short_circuit:
                bettergi_monitor.retry_short_circuit = True
                controller.logger.info(
                    "[GI监控] 今日已是第二遍跑：只等委托奖励/探索派遣，两项有结论即收工"
                    "（狗粮每天只能捡一次，第二遍不产出）"
                )
            # 通过 monitors 参数交给 TaskRun 生命周期统一挂载/轮询/逆序拆除，
            # 不再直接写 controller.active_bettergi_monitor，也不再两侧各清一次。
            monitors["bettergi"] = BetterGIStallMonitor(bettergi_monitor)
    if app_key == "InfinityNikki":
        try:
            nikki_completion_monitor = start_infinity_nikki_log_monitor(
                app_config,
                controller.logger,
                stop_game_on_completion=True,
            )
        except Exception as exc:
            controller.logger.error('[CJ流程] 奇想盒日志监控启动失败（完成回调不可用）: %s', exc, exc_info=True)
            nikki_completion_monitor = None
        if nikki_completion_monitor is not None:
            monitors["nikki_completion"] = CompletionLogMonitor(
                nikki_completion_monitor, settle_timeout=3.5
            )

    outcome = run_task_with_outcome(
        controller,
        app_key,
        script_choice,
        monitors=monitors or None,
    )

    # 摘要必须在 monitor.stop() 之后取（run_task_with_outcome 返回前 ExitStack 已拆完）；
    # 暖暖的 CompletionLogMonitor.stop() 已先等过 wait_for_task_results(3.5)。
    bettergi_summary = None
    if app_key == "GenshinImpact":
        bettergi_summary = bettergi_monitor.build_summary() if bettergi_monitor is not None else None
    whimbox_lines: List[str] = []
    if app_key == "InfinityNikki":
        whimbox_lines = format_whimbox_task_summary(nikki_completion_monitor)
    return _TaskExecution(
        success=outcome.success,
        message=outcome.message,
        duration=outcome.duration,
        bettergi_summary=bettergi_summary,
        whimbox_lines=whimbox_lines,
        aborted_by=outcome.aborted_by,
        module_info=dict(outcome.module_info),
    )


def _execute_task_stage(
    controller,
    app_key: str,
    app_config: Dict[str, Any],
    script_choice: Optional[str],
    display_name: str,
    *,
    retry_short_circuit: bool = False,
) -> _TaskExecution:
    """单任务的"执行"阶段：standalone / ok 脚本 / 常规脚本三选一。

    只负责跑，不做判定也不落库（那些在 `_apply_post_verdicts` /
    `_classify_task_state` / `_persist_task_outcome` 里）。FailSafeAborted 只在
    standalone 分支收口——其余分支原本就不接它，保持语义不变。
    """
    if is_standalone_task(app_key):
        started_at = time.time()
        try:
            success, message = _dispatch_standalone_flow(controller, app_key)
        except FailSafeAborted as exc:
            return _TaskExecution(abort_result=_failsafe_task_result(
                controller, app_key, script_choice, display_name, exc,
                max(int(time.time() - started_at), 1),
            ))
        duration = max(int(time.time() - started_at), 1)
        if not message:
            message = f"{display_name}执行完成"
        return _TaskExecution(success=success, message=message, duration=duration)

    if app_config.get("ok_script_log_monitor") or app_config.get("ok_ww_log_monitor"):
        # OK 系列（ok-ww / ok-ef）：只跑一次，不内部重试。
        # 重试统一由 run_task_batch 的失败重试逻辑处理。
        ok_script_attempt = run_ok_script_once(
            controller,
            app_config,
            script_choice=script_choice,
            app_key=app_key,
        )
        return _TaskExecution(
            success=ok_script_attempt.success,
            message=ok_script_attempt.message,
            duration=ok_script_attempt.duration,
            ok_script_attempt=ok_script_attempt,
            aborted_by=getattr(ok_script_attempt, "aborted_by", None),
            module_info=dict(getattr(ok_script_attempt, "module_info", None) or {}),
        )

    return _run_monitored_stage(
        controller, app_key, app_config, script_choice,
        retry_short_circuit=retry_short_circuit,
    )


def _apply_post_verdicts(
    controller,
    app_key: str,
    effective_script_choice: Optional[str],
    success: bool,
    message: str,
    bettergi_summary: Optional[BetterGIDailyRewardSummary],
    *,
    aborted_by: Optional[str] = None,
) -> Tuple[bool, str]:
    """跑完后的事后判定三兄弟 + 看门狗收口（只改判，不落库）。

    看门狗止损在单任务层收口：ok 脚本分支和常规分支都会走到这里。优先看
    `TaskOutcome.aborted_by`；stop_current_task（用户停止整批）不动——见
    `_settle_watchdog_abort` 的 2026-11-16 事故记录。
    """
    success, message = _settle_watchdog_abort(
        controller, success, message, aborted_by=aborted_by
    )
    _stopped = bool(controller.stop_current_task)
    if app_key == "GenshinImpact":
        success, message = _apply_bettergi_verdict(
            success, message, bettergi_summary, _stopped)
    if (app_key == "HonkaiStarRail"
            and (effective_script_choice or "") == "March7th"):
        success, message = _apply_starrail_score_verdict(
            success, message, controller.logger, _stopped)
    if app_key == "ZenlessZoneZero":
        success, message = _apply_zzz_activity_verdict(
            success, message, controller.logger, _stopped)
    return success, message


def _classify_task_state(
    *,
    label: str,
    success: bool,
    message: str,
    duration: int,
    time_str: str,
    app_config: Dict[str, Any],
    module_mode: bool,
    stopped: bool,
) -> Tuple[str, List[str]]:
    """把执行结果归约成 state + 报告行（纯判定，无副作用）。

    优先级就是 if/elif 的顺序，改之前先想清楚：
    用户停止 > 游戏更新跳过 > 薅羊毛整批更新跳过 > 失败 > 短时长 warning > 成功。
    """
    report_lines: List[str] = []
    if stopped:
        state = "stopped"
        report_lines.append(f"{label:20} ⚠️ {message} (运行: {time_str})")
    elif message == GAME_UPDATING_SKIP:
        # 游戏更新中：跳过而非失败，不计入失败统计、不触发统一重试
        state = "skipped"
        report_lines.append(f"{label:20} ⏭️ {message}")
    elif is_updating_skip(message) and _all_wool_subflows_skipped(message):
        # 薅羊毛整批都因客户端/游戏在更新而没跑成（2026-12-07 #694）：
        # 同样是外部原因，记 skipped 而非 failed。必须整批都跳过才算——
        # 混合结果（一半 ✅ 一半 ⏭）已经说明流程跑得通，归为成功侧，
        # 部分子流程改天再补，不能因为一个 ⏭ 把整批刷成失败。
        state = "skipped"
        report_lines.append(f"{label:20} ⏭️ {message}")
    elif not success:
        state = "failed"
        if "超时" in message:
            report_lines.append(f"{label:20} ❌ 失败: {message} (运行: {time_str}) [已终止进程]")
        else:
            report_lines.append(f"{label:20} ❌ 失败: {message} (运行: {time_str})")
    elif (
        duration < MIN_RUN_TIME
        and not app_config.get("skip_min_run_warning")
        and not module_mode
    ):
        state = "warning"
        report_lines.append(f"{label:20} ⚠️ 警告: {message} (仅运行: {time_str})")
    else:
        state = "success"
        report_lines.append(f"{label:20} ✅ 成功 (运行: {time_str})")
    return state, report_lines


def _record_script_failure_evidence(
    controller,
    *,
    app_key: str,
    script_name: str,
    message: str,
    duration: int,
    started_at: float,
    ok_script_attempt: Optional[OkScriptAttemptResult],
) -> None:
    """纯取证旁路：复用同轮带图取证并落一条 flow_failures 记录，永不向外抛异常。"""
    try:
        from .flow_diagnostics import latest_failure_evidence, record_failure

        game_key = resolve_game_key(app_key)
        evidence = None
        if started_at and float(started_at) > 0:
            evidence = latest_failure_evidence(
                controller.logger,
                game_key=game_key,
                flow_key=app_key,
                since_ts=max(0.0, float(started_at) - 1.0),
            )
        _fail_reason = str(ok_script_attempt.failure_reason) if ok_script_attempt else ""
        _extra = {
            "duration_sec": int(duration or 0),
            "ok_script_failure_reason": _fail_reason,
            "kind": "script_task",
        }
        if evidence:
            _extra["reused_evidence_id"] = evidence.get("id")
        record_failure(
            controller.logger,
            flow_key=app_key,
            step=script_name,
            error=f"{message}" + (f"｜{_fail_reason}" if _fail_reason else ""),
            game_key=game_key,
            save_image=False,
            reuse_evidence=evidence,
            extra=_extra,
        )
    except Exception as exc:
        controller.logger.debug("[%s] 记录脚本失败诊断异常: %s", script_name, exc)


def _persist_task_outcome(
    controller,
    *,
    app_key: str,
    script_name: str,
    display_name: str,
    state: str,
    message: str,
    duration: int,
    ok_script_attempt: Optional[OkScriptAttemptResult],
    started_at: float = 0.0,
    module_info: Optional[Dict[str, Any]] = None,
) -> None:
    """失败取证 + 每日进度落库（CLI/QML/Flet 通用，避免只在 Flet 里记录）。

    两段都自带 try/except：取证和落库是旁路，绝不能因为 SQLite 忙或诊断模块
    出错把已经跑完的任务判死。
    """
    # 失败取证（结构化落库，供事后聚合分析"哪一步最常失败"）。
    # 这里拿不到窗口句柄（脚本层失败多为进程/接口层且进程已清），不能现拍截图；
    # 改为复用同轮流程内趁窗口活着落下的带图取证（如逆水寒 NSHM_DAILY /
    # NSHM_BATTLE_PASS / 登录接管），否则汇总行永远「无截图」，顶端聚合把已经
    # 有图的失败也显示成「无截图」（2026-12-14 用户质询：逆水寒失败一张图没有）。
    if state == "failed":
        _record_script_failure_evidence(
            controller,
            app_key=app_key,
            script_name=script_name,
            message=message,
            duration=duration,
            started_at=started_at,
            ok_script_attempt=ok_script_attempt,
        )

    # 记录脚本执行结果到每日进度表
    try:
        from ..services.daily_progress_tracker import get_tracker
        from ..settings.paths import WORKFLOW_DB_PATH

        _tracker = get_tracker(str(WORKFLOW_DB_PATH))
        # 映射 state → record_script_run status
        _progress_status_map = {
            "success": "success",
            "failed": "failed",
            "stopped": "skipped",
            "warning": "skipped",  # 运行时间过短，记为跳过
            "skipped": "skipped",  # 游戏更新中 / 薅羊毛整批更新跳过（外部原因，非失败）
        }
        # 模块任务子项明细（ok-hna / ok-sp DailyItems），优先取随 TaskOutcome 返回的
        # module_info；仅当控制器未实现 execute_task_outcome（旧测试替身）时回退读属性。
        if module_info:
            _module_info = module_info
        elif not _manages_task_run(controller):
            _module_info = getattr(controller, "last_module_task_info", None)
        else:
            _module_info = None
        _module_items = _module_info.get("DailyItems") if isinstance(_module_info, dict) else None

        _script_msg = message
        if state == "success" and isinstance(_module_items, list) and _module_items:
            _unfinished = [
                str(it.get("name") or it.get("key") or "").strip()
                for it in _module_items
                if isinstance(it, dict) and str(it.get("status") or "").strip() in ("failed", "pending")
            ]
            _unfinished = [u for u in _unfinished if u]
            if _unfinished:
                _shown = "、".join(_unfinished[:3]) + (" 等" if len(_unfinished) > 3 else "")
                _script_msg = f"已收工（{len(_unfinished)} 项未完成：{_shown}）"

        _progress_status = _progress_status_map.get(state, "failed")
        _tracker.record_script_run(
            game_key=resolve_game_key(app_key),
            game_name=display_name,
            script_name=script_name,
            status=_progress_status,
            message=_script_msg,
        )
        if isinstance(_module_items, list) and _module_items:
            _recorded = _record_module_daily_items(
                _tracker, resolve_game_key(app_key), display_name,
                _module_items, controller.logger)
            controller.logger.info("[任务] %s 每日子项已落库 %d/%d 条",
                                   display_name, _recorded, len(_module_items))
    except Exception as _exc:
        controller.logger.warning("[任务] 记录每日进度失败: %s", _exc)


def _run_single_task(
    controller,
    app_key: str,
    script_choice: Optional[str],
    *,
    retry_pass: bool = False,
) -> TaskAppResult:
    """执行单个应用并产出结果行（run_task_batch 的核心编排点）。

    本函数只负责**顺序**，各阶段细节在对应 helper 里：
      1. 预检：维护窗口 → `_maintenance_skip_result`（skipped 直接返回）；
      2. 名字解析 + prepare_app_for_runtime；
      3. 执行：`_execute_task_stage`
         ——standalone 集合类 / ok 系脚本（只跑一次）/ 常规脚本（monitor +
         execute_task），FailSafeAborted 在那里收口成 should_stop_batch；
      4. 事后判定：`_apply_post_verdicts`（看门狗收口 + 三兄弟改判）；
      5. 前置 API 查询 → 日志复核 → `_classify_task_state` 归约 → 报告明细行；
      6. 落库：`_persist_task_outcome`（失败取证 + record_script_run）；
      7. 补查 API → 组装 TaskAppResult。

    两条顺序约束不可调换：前置 API 查询必须在日志复核之前（复核要拿当天最新
    活跃度，否则鸣潮/终末地/异环的边角失败会把整轮判死）；补查必须靠
    `_api_progress_queried` 去重。任何分支都不允许抛异常穿透整批。

    本函数只管单个任务：重聚（CJ）前台流程、统一重试、月商店/周常/版本商店
    补跑全在 `run_task_batch` 里，别在这里加回"单任务内触发别的流程"。

    retry_pass=True 由统一重试传入（原神据此认定"当天第二遍"）。
    """
    # 旧测试替身（无 TaskRun）仍需由批次层清理残留的任务级属性；
    # 真 AutomationController 每次执行新建 TaskRun，批次层不碰这些属性。
    _legacy_ctrl = not _manages_task_run(controller)
    if _legacy_ctrl:
        controller.last_module_task_info = {}
        controller.skip_current_task = False
    effective_script_choice = script_choice or get_saved_script_choice(app_key)
    _maintenance_result = _maintenance_skip_result(
        controller, app_key, script_choice, effective_script_choice)
    if _maintenance_result is not None:
        return _maintenance_result

    if not is_standalone_task(app_key) and prepare_app_for_runtime(app_key, effective_script_choice, controller.logger):
        refresh_runtime_config(force=True)

    app_config = get_app_config(app_key)
    display_name = get_app_display_name(app_key)
    script_name = get_script_display_name(app_key, effective_script_choice)
    label = f"{display_name}({script_name})"

    # 原神第二遍跑（首轮失败后的重试 / 当天第二次运行）：只等委托奖励与探索派遣，
    # 两项一有结论就杀进程收工——狗粮一天只能捡一次，第二遍跟着捡纯白等
    # （2026-12-18 用户口径）。其它游戏此值为 False，零行为变化。
    _second_pass = _is_genshin_second_pass(app_key, retry_pass)
    if _second_pass:
        controller.logger.info(
            "[%s] 今日已是第二遍跑：只领委托奖励/探索派遣，领完即收工"
            "（狗粮每天只能捡一次，第二遍不产出）", display_name)

    _task_started_at = time.time()
    _execution = _execute_task_stage(
        controller, app_key, app_config, script_choice, display_name,
        retry_short_circuit=_second_pass,
    )
    if _execution.abort_result is not None:
        return _execution.abort_result
    _aborted_by = _execution.aborted_by
    _legacy_skip = _legacy_ctrl and bool(getattr(controller, "skip_current_task", False))
    if _aborted_by == ABORT_SKIP or _legacy_skip:
        # Agent 跳过当前任务：任务体已经被 _task_abort_requested 中止到安全点，
        # 这里不走事后判定/失败取证，只落一条 skipped 记录并让批次继续下一个任务。
        if _legacy_ctrl:
            controller.skip_current_task = False
            controller.watchdog_aborted_task = False
        _skip_duration = max(int(getattr(_execution, "duration", 0) or 0), 0)
        _skip_msg = "已跳过当前任务（Agent 请求）"
        controller.logger.info("[%s] %s，继续执行后续任务", display_name, _skip_msg)
        _persist_task_outcome(
            controller,
            app_key=app_key,
            script_name=script_name,
            display_name=display_name,
            state="skipped",
            message=_skip_msg,
            duration=_skip_duration,
            ok_script_attempt=None,
            started_at=_task_started_at,
        )
        return TaskAppResult(
            app_key=app_key,
            script_choice=script_choice,
            effective_script_choice=effective_script_choice,
            display_name=display_name,
            script_name=script_name,
            label=label,
            success=False,
            message=_skip_msg,
            duration=_skip_duration,
            time_str=format_duration(_skip_duration),
            state="skipped",
            report_lines=[f"{label:20} ⏭️ {_skip_msg}"],
            should_stop_batch=False,
        )
    success, message, duration = _execution.success, _execution.message, _execution.duration
    ok_script_attempt = _execution.ok_script_attempt
    bettergi_summary = _execution.bettergi_summary
    whimbox_lines = _execution.whimbox_lines

    success, message = _apply_post_verdicts(
        controller,
        app_key,
        effective_script_choice,
        success,
        message,
        bettergi_summary,
        aborted_by=_aborted_by,
    )

    # 官方 API 是每日完成的核心口径：在日志复核之前先查一次，确保
    # _load_api_key_progress_tasks 拿到的是当天最新活跃度，而不是空库。
    # 这样鸣潮/终末地/异环 API 已满时，日志里的边角失败不会把整轮判死。
    _resolved_game_key = resolve_game_key(app_key)
    _api_progress_queried = False
    if (
        _resolved_game_key in API_PROGRESS_GAMES
        and message != GAME_UPDATING_SKIP
        and not controller.stop_current_task
    ):
        _auto_query_daily_progress(controller, _resolved_game_key, display_name)
        _api_progress_queried = True

    # 事后日志复核（绝区零/星铁March7th/鸣潮/终末地/异环）：日志显示没跑完则改判失败；
    # 无当日日志时保持原判。只做 success→failed，不做反向。放在全部分支之后，
    # ok 脚本分支（elif）和常规分支（else）都能覆盖到。
    # 模块模式（ok-ww / ok-hna runner）的结论来自 runner 的 task 返回值，
    # 不再用日志标记复核。
    _module_mode = _is_module_mode(app_config)
    if success and not controller.stop_current_task and not _module_mode:
        _verify_msg = _verify_script_log_result(
            app_key, effective_script_choice, display_name, controller.logger)
        if _verify_msg:
            success = False
            message = _verify_msg
            controller.logger.warning("[%s] 日志复核不通过，改判失败: %s", display_name, message)

    time_str = format_duration(duration)
    stopped = controller.stop_current_task or "用户终止" in message or "快捷键" in message
    state, report_lines = _classify_task_state(
        label=label,
        success=success,
        message=message,
        duration=duration,
        time_str=time_str,
        app_config=app_config,
        module_mode=_module_mode,
        stopped=stopped,
    )

    # 报告明细行：脚本失败原因（ok 系脚本带结构化原因）、原神每日奖励摘要、
    # 暖暖子流程行——都只影响报告文本，不影响 state。
    if ok_script_attempt is not None and not success and ok_script_attempt.failure_reason:
        report_lines.append(f"  失败原因：{ok_script_attempt.failure_reason}")

    if app_key == "GenshinImpact":
        report_lines.extend(format_bettergi_daily_reward_summary(bettergi_summary))
        if _second_pass:
            report_lines.append(
                "  重跑缩短：本次只认委托奖励/探索派遣，两项有结论即结束"
                "（狗粮每天只能捡一次，第二遍不产出）"
            )

    if app_key == "InfinityNikki":
        report_lines.extend(whimbox_lines)

    _persist_task_outcome(
        controller,
        app_key=app_key,
        script_name=script_name,
        display_name=display_name,
        state=state,
        message=message,
        duration=duration,
        ok_script_attempt=ok_script_attempt,
        started_at=_task_started_at,
        module_info=_execution.module_info,
    )

    # 脚本状态与 API 进度分开看：成功必查；鸣潮/终末地/异环即使脚本
    # 失败或短时长 warning 也要查，否则真实活跃度会整天空白。
    # 复核前已经查过的不重复请求；用户终止或维护跳过不查，避免过期快照。
    if (
        not _api_progress_queried
        and _should_auto_query_api_progress(state, _resolved_game_key, stopped)
    ):
        _auto_query_daily_progress(controller, _resolved_game_key, display_name)

    return TaskAppResult(
        app_key=app_key,
        script_choice=script_choice,
        effective_script_choice=effective_script_choice,
        display_name=display_name,
        script_name=script_name,
        label=label,
        success=success,
        message=message,
        duration=duration,
        time_str=time_str,
        state=state,
        report_lines=report_lines,
        ok_script_attempt=ok_script_attempt,
        bettergi_summary=bettergi_summary,
        whimbox_lines=whimbox_lines,
        should_stop_batch=stopped,
    )


def _select_retry_candidates(app_results: List["TaskAppResult"]) -> List["TaskAppResult"]:
    """统一重试的入选口径（纯函数，便于回归）。

    `state == "failed"` 才重试；用户终止 / FailSafe 熔断（should_stop_batch）
    一律不重试——那是人叫停，重跑只会再撞一次。

    2026-12-29 起 standalone 独立流程（XMFlow / WoolFlow / QoderFlow）也入选：
    XM 当天 07:39 因点击防护拒点失败后，被这里的 `not is_standalone_task(...)`
    挡在统一重试之外，当天再没跑过（失败记录 #1108）。它们是**不启游戏**的
    虚拟任务，重跑各自幂等（XM 重入「进入脱机」、Wool 逐站「已领取」识别、
    Qoder skip_if_done），代价只是多一轮耗时；「整批更新跳过」的羊毛是
    state="skipped"（见 _progress_status_map），天然不在这里。CJFlow 排在批次
    末尾由 run_cj_background 单独执行，本就不进 app_results。
    """
    return [
        r for r in app_results
        if r.state == "failed" and not r.should_stop_batch
    ]


def run_task_batch(  # noqa: C901
    controller,
    target_apps: List[Tuple[str, Optional[str]]],
    *,
    xm_enabled: bool = False,
    cj_enabled: bool = False,
    hooks: Optional[TaskBatchHooks] = None,
    inter_task_delay_sec: float = 20.0,
    force_rerun: bool = False,
    single_run: bool = False,
) -> TaskBatchResult:
    """串行执行一批应用的每日任务（一条龙主入口）。

    controller: automation_controller 实例——提供 execute_task/stop_current_task/
    logger，是本模块与进程管理的唯一接口。
    target_apps: (app_key, script_choice) 列表，script_choice=None 时用上次保存的选择。
    force_rerun: True 时无视"今日已完成"跳过（手动勾选强制重跑）；
                 False 时按 _is_game_script_done_today 跳过已完成游戏（定时补跑模式）。
    single_run: True 时为「运行单项」模式，只跑 target_apps 本身，不附带触发
                目标游戏或其它游戏的月/周/版本/周期补跑流程。
    返回 TaskBatchResult.report 为按行格式化的执行报告（邮件/UI 共用此文本）。
    失败项统一重试一次（force 停止/FailSafeAborted 除外）——重试前冷却 20 秒并
    清理残留启动器窗口。
    """
    hooks = hooks or TaskBatchHooks()
    report: List[str] = []
    warnings: List[str] = []
    app_results: List[TaskAppResult] = []

    # 修复：每次新批次开始时清除上一次手动停止（stopAutomation）遗留的停止标志。
    # 否则同一会话复用的 controller 会带着 stop_current_task=True 进入新批次，
    # 在下方 controller.stop_current_task 检查时直接返回空批次，表现为"刚启动就自动停止"；
    # 完整重启程序会新建 controller 从而恢复，历史上即"重启程序恢复"。
    controller.stop_current_task = False
    # 真 AutomationController 的看门狗/跳过标志由 TaskRun 自己管生命周期，
    # 批次层不负责清；旧替身仍按原契约清一次遗留标志。
    if not _manages_task_run(controller):
        controller.watchdog_aborted_task = False
        controller.skip_current_task = False

    # 新批次开始：本批次已检查过周期流程的游戏清空（收尾补漏要用）。
    _MONTHLY_CHECKED.clear()
    _VERSION_CYCLE_CHECKED.clear()
    _INTERVAL_CHECKED.clear()

    has_regular_tasks = any(not is_standalone_task(app_key) for app_key, _ in target_apps)
    if has_regular_tasks:
        ensure_qbittorrent_running(controller)

    startup_lines = run_startup_sign_tasks([app_key for app_key, _ in target_apps])
    if startup_lines:
        report.extend(startup_lines)
        if hooks.on_startup_lines is not None:
            hooks.on_startup_lines(startup_lines)

    standalone_xm_selected = any(app_key == "XMFlow" for app_key, _ in target_apps)
    standalone_cj_selected = any(app_key == "CJFlow" for app_key, _ in target_apps)
    xm_result = {"ok": None, "msg": ""}
    nikki_selected = any(app_key == "InfinityNikki" for app_key, _ in target_apps)
    cj_should_run = cj_enabled and nikki_selected and not standalone_cj_selected
    xm_enabled = xm_enabled and not standalone_xm_selected

    if controller.stop_current_task:
        controller.logger.info("[一条龙] 启动前签到期间用户已请求停止，跳过所有任务")
        return TaskBatchResult(report=report, warnings=warnings, startup_lines=startup_lines)

    for index, (app_key, script_choice) in enumerate(target_apps):
        if controller.stop_current_task:
            controller.logger.info("[一条龙] 用户已请求停止，终止后续任务")
            break

        display_name = get_app_display_name(app_key)
        effective_script_choice = script_choice or get_saved_script_choice(app_key)
        script_name = get_script_display_name(app_key, effective_script_choice)

        if hooks.on_before_app is not None:
            hooks.on_before_app(app_key, display_name, script_name)

        # 跳过今日脚本任务已全部成功的游戏（只对非 standalone 任务生效）
        if not force_rerun and not is_standalone_task(app_key) and _is_game_script_done_today(app_key):
            controller.logger.info("[%s] 今日脚本任务已全部成功，跳过", display_name)
            report.append(f"{display_name:20} ⏭️ 今日已完成，跳过")
            skip_result = TaskAppResult(
                app_key=app_key,
                script_choice=script_choice,
                effective_script_choice=effective_script_choice,
                display_name=display_name,
                script_name=script_name,
                label=f"{display_name}({script_name})",
                success=True,
                message="今日已完成，跳过",
                duration=0,
                time_str="0秒",
                state="skipped",
            )
            app_results.append(skip_result)
            if hooks.on_after_app is not None:
                hooks.on_after_app(skip_result)
            if not single_run:
                # 日常已完成也要检查月商店：月初前几天补跑时，日常早就跑过了，
                # 不能因为"今日已完成"把当月采购一起跳过。
                _append_monthly_report(controller, app_key, report, warnings)
                # 每周流程（恶名狩猎）同理：今日已完成也可能本周还没打。
                _append_weekly_report(controller, app_key, report, warnings)
                # 版本周期流程（崩铁戏言成真）同理：版本刚更新时日常往往已完成。
                _run_extra_version_cycle_flows(controller, app_key, report, warnings)
                # N 天周期流程（终末地战争回响三档）同理：日常已跳过也可能周期已到。
                _append_interval_report(controller, app_key, report, warnings)
            if index < len(target_apps) - 1:
                _interruptible_sleep(controller, inter_task_delay_sec)
            continue

        if app_key == "GenshinImpact" and xm_enabled and xm_result["ok"] is None:
            controller.logger.info("[XM流程] 在原神前执行 XM 前台流程")
            ok, msg = run_xm_background(
                controller.logger,
                stop_check=lambda: controller.stop_current_task,
            )
            xm_result["ok"] = ok
            xm_result["msg"] = msg
            if not ok:
                warnings.append(msg or "XM 前台流程失败")
            # 与同文件 _interruptible_sleep 口径一致：停止时不再硬睡 5s
            _interruptible_sleep(controller, 5)

        result = _run_single_task(controller, app_key, script_choice)
        # 首轮只记录不重试：失败项统一在批量结束后重试一次（见下方统一重试）
        app_results.append(result)
        report.extend(result.report_lines)

        if hooks.on_after_app is not None:
            hooks.on_after_app(result)

        if result.should_stop_batch:
            break

        if not single_run:
            # 日常跑完再补月商店：此时游戏已被脚本关闭，月度流程自己启动客户端；
            # 本月已买过则只读一次标记直接返回，不产生任何窗口操作。
            _append_monthly_report(controller, app_key, report, warnings)
            # 每周三次的恶名狩猎（每周只跑一次，内部打满当周次数）
            _append_weekly_report(controller, app_key, report, warnings)
            # 版本周期流程（崩铁戏言成真）：版本刚更新、日常照常跑完之后顺手买。
            _run_extra_version_cycle_flows(controller, app_key, report, warnings)
            # N 天周期流程（终末地战争回响三档）：14 天轮换，到期随日常补跑。
            _append_interval_report(controller, app_key, report, warnings)

        if index < len(target_apps) - 1:
            # 任务间隔冷却：期间持续清理刚结束任务弹出的残留启动器，避免干扰下一个脚本
            controller._cooldown_before_next_task(app_key, inter_task_delay_sec)

    if cj_should_run and not controller.stop_current_task:
        controller.logger.info("[CJ流程] 开始执行重聚前台流程（排在最后）")
        if hooks.on_before_cj is not None:
            hooks.on_before_cj()
        ok, msg = run_cj_background(
            controller.logger,
            stop_check=lambda: controller.stop_current_task,
        )
        if not ok:
            warnings.append(msg or "重聚前台流程失败")
        else:
            report.append(f"{'重聚前台流程':20} ✅ 成功")

    # 统一重试：日常任务失败就重试一次（启动失败/超时/内容没做完都算失败，
    # 不失败不可能日常成功）。入选口径见 _select_retry_candidates（用户终止/
    # FailSafe 熔断不管；standalone 独立流程 2026-12-29 起也重试）。
    # 关机/邮件在 run_task_batch 返回之后，天然在重试之后。
    retry_candidates = _select_retry_candidates(app_results)
    if retry_candidates and not controller.stop_current_task:
        controller.logger.info(
            "[一条龙] 首轮失败 %d 项（%s），8 秒后统一重试一次",
            len(retry_candidates),
            "、".join(r.display_name for r in retry_candidates),
        )
        report.append(f"—— 统一重试（{len(retry_candidates)} 项） ——")
        _interruptible_sleep(controller, 8)
        for r in retry_candidates:
            if controller.stop_current_task:
                controller.logger.info("[一条龙] 重试期间用户请求停止，剩余不再重试")
                break
            # 断线恢复策略（2026-12-05 #662 终末地掉线事故拍板）：取证截图 OCR
            # 命中断线弹窗关键词的失败，先等网络恢复再重试——游戏与脚本在监控
            # script_error 出口已强制关闭，旧口径盲等 8 秒就重启，网络没恢复
            # 时必然再挂。到上限仍未恢复则跳过该项；非断线失败返回 None，
            # 维持 8 秒后直接重试的既有口径。
            recovery = recover_network_before_retry(
                controller.logger,
                r.app_key,
                r.duration,
                stop_check=lambda: controller.stop_current_task,
            )
            if recovery is False:
                controller.logger.warning(
                    "[%s] 断线类失败且网络未恢复，本轮不再重试", r.display_name
                )
                report.append(f"{r.display_name:20} ⚠️ 断线类失败且网络未恢复，本轮不再重试")
                continue
            if recovery is True:
                report.append(f"{r.display_name:20} 🔌 断线类失败，网络已恢复，执行重试")
            controller.logger.info("[%s] 统一重试开始", r.display_name)
            if hooks.on_before_app is not None:
                hooks.on_before_app(r.app_key, r.display_name, r.script_name)
            # 重试显式带 retry_pass：原神据此认定"当天第二遍"，只等委托/派遣，
            # 领完直接杀（狗粮一天只能捡一次，第二遍纯白跑——2026-12-18 用户口径）。
            new_result = _run_single_task(controller, r.app_key, r.script_choice, retry_pass=True)
            if new_result.state == "success":
                new_result.report_lines.insert(0, f"{r.display_name:20} ℹ️ 首次失败后重试成功")
            report.extend(new_result.report_lines)
            if hooks.on_after_app is not None:
                hooks.on_after_app(new_result)
            # 用重试结果替换首轮结果，供调用方做最终统计
            # 结果对象可能已被并发清理，找不到就保留原批次结果
            with contextlib.suppress(ValueError):
                app_results[app_results.index(r)] = new_result

    if not single_run:
        # 收尾补跑月商店：当天没进批次的游戏（用户没勾/批次被打断）也要在本月内买过。
        # 放在统一重试之后，避免和重试里的日常抢窗口。
        _sweep_pending_monthly_flows(controller, report, warnings)
        # 收尾补跑版本周期流程（崩铁戏言成真）：同口径，当天没进批次也要补。
        _sweep_pending_version_cycle_flows(controller, report, warnings)
        # 收尾补跑 N 天周期流程（终末地战争回响三档）：同口径，当天没进批次也要补。
        _sweep_pending_interval_flows(controller, report, warnings)
        # 周期项状态巡检：交出去的活（崩铁余烬→三月七、恶名狩猎→一条龙）也要报账，
        # 否则停用之后标记永远不动，问「做没做」谁都答不出（2026-12-20 用户定案）。
        _report_periodic_status(controller, report, warnings)

    # 批次结束卸载 OCR 引擎归还显存：与 ok-ww（鸣潮）/ok-ef 等独立 GPU 进程
    # 错峰，避免两个 CUDA 进程叠加撞显存墙。下次批次首次 OCR 自动重建。
    try:
        from .ocr_click_tester import _release_onnxocr_engine

        if _release_onnxocr_engine:
            _release_onnxocr_engine(controller.logger)
    except Exception as exc:
        controller.logger.debug('[批次收尾] OCR 引擎释放异常（不影响结果）: %s', exc)

    return TaskBatchResult(report=report, warnings=warnings, startup_lines=startup_lines)


def _registered_batch_executor(controller, target_apps, **kwargs) -> TaskBatchResult:
    """动态解析模块全局 run_task_batch，兼容测试对 task_batch_runner.run_task_batch 的打桩。"""
    return run_task_batch(controller, target_apps, **kwargs)


register_batch_executor(_registered_batch_executor)
