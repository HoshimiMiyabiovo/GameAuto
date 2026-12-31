"""任务级进程管家门面（2026-12-24 拆分后的瘦编排入口）。

具体职责已拆至 `runtime/controller/` 子包：
- `logging_queue.py`     —— 异步日志队列与哨兵守护
- `process_probe.py`     —— 进程/窗口探测与前台激活
- `cleanup.py`           —— 残留清理、强杀、收尾与启动器扫尾
- `launch.py`            —— 有界启动器拉起、前置流程与配置选择
- `module_mode.py`       —— ok-ww / ok-hna / ok-sp headless runner 会话
- `monitor.py`           —— 运行期监控、AP 守卫挂载与退出报告
- `evidence.py`          —— 监控/启动/异常取证
- `post_launch_hooks.py` —— 启动后接管钩子注册表

单任务运行期状态与监控器生命周期由 `runtime/task_run.py`（`TaskRun` /
`TaskOutcome`）独立承载；本文件只保留进程级对象、兼容属性层、钩子转发、
结局判定与 `execute_task_outcome` / `execute_task` 主骨架。
"""

import atexit
import logging
import os
import subprocess  # noqa: F401 - 供测试 patch 门面
import time
from logging.handlers import TimedRotatingFileHandler  # noqa: F401 - 供测试 patch 门面
from typing import Any, Dict, List, Optional, Tuple

import psutil  # noqa: F401 - 供测试 patch 门面
import pyautogui  # noqa: F401 - 供测试 patch 门面
import win32gui  # noqa: F401 - 供测试 patch 门面
import win32process  # noqa: F401 - 供测试 patch 门面

from .controller.cleanup import CleanupMixin
from .controller.evidence import EvidenceMixin, _brief_flow_failure  # noqa: F401 - 兼容重导出
from .controller.launch import (  # noqa: F401 - 兼容重导出
    CREATE_NEW_CONSOLE,
    LAUNCH_CALL_TIMEOUT_SEC,
    LaunchMixin,
    _build_launcher_command,
    _call_with_timeout,
    _shell_execute,
    clear_motw_marker,
)
from .controller.logging_queue import (  # noqa: F401 - 兼容重导出
    _LOG_FORMATTER,
    _LOG_GUARD_STOP,
    _LOG_LISTENER,
    _LOG_LISTENER_ATEXIT,
    _LOG_QUEUE_LOCK,
    _ensure_log_guard,
    _file_log_disabled,
    _log_guard_loop,
    _log_listener_alive,
    _rebuild_log_queue,
    _stop_log_listener,
    get_log_listener as _get_log_listener,
)
from .controller.module_mode import ModuleModeMixin
from .controller.monitor import (  # noqa: F401 - 兼容重导出
    AP_POPUP_GUARD_ENABLED,
    AZUR_ACTIVITY_PROBE_ENABLED,
    GAME_EXIT_REPORT_GRACE_SEC,
    MonitorMixin,
)
from .controller.post_launch_hooks import (  # noqa: F401 - 兼容重导出
    POST_LAUNCH_HOOKS,
    POST_LAUNCH_HOOK_STAGES,
    get_post_launch_hook,
    register_post_launch_hook,
    run_post_launch_hooks,
)
from .controller.process_probe import (  # noqa: F401 - 兼容重导出
    SCRIPT_ENGINE_MISSING_GRACE_SEC,
    WRAPPER_PROCESS_NAMES,
    ProcessProbeMixin,
)
from .foreground_flow_runner import (  # noqa: F401 - 兼容重导出/测试 patch
    _clear_parked_failsafe_cursor,
    _pyautogui_click_guarded,
    run_flow,
)
from .ok_ww_log_monitor import run_nte_post_launch_ocr_click  # noqa: F401 - 供钩子经门面读取
from .process_supervisor import ProcessSnapshot, ProcessSupervisor
from .script_error_log_monitor import build_script_error_watchers  # noqa: F401 - 供监控经门面读取
from .task_run import (
    ApPopupGuardMonitor,
    BetterGIStallMonitor,
    TaskOutcome,
    TaskRun,
)
from .window_detector import WindowDetector  # noqa: F401 - 供探测经门面读取
from ..services import script_activity
from ..services.utils import get_saved_script_choice
from ..settings import (
    CHECK_INTERVAL,  # noqa: F401 - 供监控经门面读取
    DEBUG_MODE,
    GAME_CLOSE_GRACE_SEC,  # noqa: F401 - 供监控经门面读取
    MIN_RUN_TIME,
    POST_CLOSE_LAUNCHER_WAIT,  # noqa: F401 - 供清理经门面读取
    get_app_config,
    get_app_display_name,
    get_script_display_name,
    resolve_app_key,
    resolve_game_key,  # noqa: F401 - 供取证经门面读取
)
from ..settings.discovery import remember_process_snapshot

# 游戏更新中跳过哨兵：等待游戏进程时检测到官方启动器在更新（如异环），
# 不等超时直接结束本轮。task_batch_runner 认这个字符串记为 skipped（不失败、不重试）。
GAME_UPDATING_SKIP = "游戏更新中，跳过"

# 报告里算"收干净了"的任务状态：skipped（已跳过/暂不支持）与 success/already
# 一样不作为未完成项——团队口径里跳过项不进失败明细（05-daily-progress）。
_REPORT_FINISHED_STATUSES = ("success", "already", "skipped")


def _unfinished_task_names(report: Optional[Dict]) -> List[str]:
    """报告里"没收干净"的任务名（供收工文案带上明细项数）。

    只做展示：层 2 的成败结论一律走 `GameDailyRecord.completion_state()`
    （关键任务口径），这里数的是明细条数，不参与任何判定。
    """
    names: List[str] = []
    for item in (report or {}).get("tasks") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "pending").strip() in _REPORT_FINISHED_STATUSES:
            continue
        name = str(item.get("task_name") or item.get("task_key") or "").strip()
        names.append(name or "未命名任务")
    return names



class AutomationController(
    ProcessProbeMixin,
    CleanupMixin,
    LaunchMixin,
    ModuleModeMixin,
    MonitorMixin,
    EvidenceMixin,
):
    def __init__(self):
        self.logger = self._init_logger()
        # 批次级停止标志：只由 run_task_batch 入口清除，execute_task 只读不写
        # （2026-11-04 事故：重试进 execute_task 时清标志导致"关不掉、还在开脚本"）。
        self.stop_current_task = False
        # 当前正在执行的单任务状态容器（2026-12-24 拆分）：
        # 进程级对象（logger / 心跳实例 / stop_current_task）留在本类；
        # 全部任务级状态（看门狗/跳过标志、脚本 PID、进程快照、模块会话、
        # AP 守卫、BetterGI/暖暖监控、退出报告、module_info）收进 TaskRun，
        # 每次 execute_task_outcome 新建、结束整体丢弃。
        self._current_run: Optional[TaskRun] = None
        # 任务线程心跳看门狗：任务线程卡死（IO 挂起/死锁）时留现场并止损。
        # 与 hang_watchdog（只盯主线程）互补，见 services/task_heartbeat_watchdog。
        from ..services.task_heartbeat_watchdog import TaskHeartbeatWatchdog
        from ..settings.paths import WATCHDOG_TASK_LOG_FILE
        self._heartbeat = TaskHeartbeatWatchdog(
            self.logger,
            WATCHDOG_TASK_LOG_FILE,
            stall_timeout=float(
                get_app_config("_global").get("task_heartbeat_timeout_sec", 600)
                or 600
            ),
        )
        self.logger.info("键盘检测与快捷键监听功能已禁用")

    # ------------------------------------------------------------------
    # TaskRun 访问与兼容属性层
    #
    # 控制器上原先的任务级属性统一转发到 self._run()：host.py 与既有
    # 测试（包括 __new__ 绕过构造的桩）零改动照常工作；新任务开始时
    # 换新 TaskRun，任务结束时置回 None，跨任务残留从结构上消失。
    # ------------------------------------------------------------------
    def _batch_stop_requested(self) -> bool:
        return bool(getattr(self, "stop_current_task", False))

    def _run(self) -> TaskRun:
        run = getattr(self, "_current_run", None)
        if run is None:
            run = TaskRun(
                stop_batch_check=self._batch_stop_requested,
                logger=getattr(self, "logger", None),
                idle=True,
            )
            self._current_run = run
        return run

    def open_task_run(self, app_name: str = "") -> TaskRun:
        """为一次任务执行新建独立 TaskRun（调用方负责在 finally 里 close）。"""
        return TaskRun(
            app_name,
            stop_batch_check=self._batch_stop_requested,
            logger=getattr(self, "logger", None),
        )

    @property
    def watchdog_aborted_task(self) -> bool:
        return bool(self._run().watchdog_aborted)

    @watchdog_aborted_task.setter
    def watchdog_aborted_task(self, value: bool) -> None:
        self._run().watchdog_aborted = bool(value)

    @property
    def skip_current_task(self) -> bool:
        return bool(self._run().skip_requested)

    @skip_current_task.setter
    def skip_current_task(self, value: bool) -> None:
        self._run().skip_requested = bool(value)

    @property
    def active_bettergi_monitor(self):
        mon = self._run().get_monitor("bettergi")
        if isinstance(mon, BetterGIStallMonitor):
            return mon.raw
        return mon

    @active_bettergi_monitor.setter
    def active_bettergi_monitor(self, value) -> None:
        run = self._run()
        if value is None:
            run.detach("bettergi", stop=False)
            return
        # 兼容外部直接挂原始 BetterGILogMonitor（owned=False，由挂载方负责 stop）
        if not isinstance(value, BetterGIStallMonitor) and callable(getattr(value, "poll_stall", None)):
            adapter = BetterGIStallMonitor(value)
        else:
            adapter = value
        run.attach(adapter, name="bettergi", owned=False)

    @property
    def last_module_task_info(self) -> Dict:
        return self._run().module_info

    @last_module_task_info.setter
    def last_module_task_info(self, value) -> None:
        self._run().module_info = dict(value) if isinstance(value, dict) else {}

    @property
    def _module_session(self):
        return self._run().module_session

    @_module_session.setter
    def _module_session(self, value) -> None:
        self._run().module_session = value

    @property
    def _module_task_thread(self):
        return self._run().module_task_thread

    @_module_task_thread.setter
    def _module_task_thread(self, value) -> None:
        self._run().module_task_thread = value

    @property
    def _module_task_result(self):
        return self._run().module_task_result

    @_module_task_result.setter
    def _module_task_result(self, value) -> None:
        self._run().module_task_result = value

    @property
    def _module_display(self) -> Optional[str]:
        return self._run().module_display

    @_module_display.setter
    def _module_display(self, value: Optional[str]) -> None:
        self._run().module_display = value

    @property
    def _module_game_launch_owned(self) -> Optional[bool]:
        return self._run().module_game_launch_owned

    @_module_game_launch_owned.setter
    def _module_game_launch_owned(self, value: Optional[bool]) -> None:
        self._run().module_game_launch_owned = value

    @property
    def _game_exit_report_snapshot(self) -> Optional[Dict]:
        return self._run().exit_report

    @_game_exit_report_snapshot.setter
    def _game_exit_report_snapshot(self, value: Optional[Dict]) -> None:
        self._run().exit_report = value

    @property
    def _last_launch_pid(self) -> Optional[int]:
        return self._run().last_launch_pid

    @_last_launch_pid.setter
    def _last_launch_pid(self, value: Optional[int]) -> None:
        self._run().last_launch_pid = value

    @property
    def _ap_popup_guard(self):
        mon = self._run().get_monitor("ap_popup_guard")
        if isinstance(mon, ApPopupGuardMonitor):
            return mon.guard
        return mon

    @_ap_popup_guard.setter
    def _ap_popup_guard(self, value) -> None:
        run = self._run()
        if value is None:
            run.detach("ap_popup_guard", stop=False)
            return
        adapter = value if isinstance(value, ApPopupGuardMonitor) else ApPopupGuardMonitor(value)
        run.attach(adapter, name="ap_popup_guard", owned=False)

    def _task_abort_requested(self) -> bool:
        """当前任务是否该退出（委托给当前 TaskRun.abort_requested）。

        整批 stop、本任务看门狗止损、本任务 Agent 跳过三者任一成立即退出；
        批次调度层只读 stop_current_task，因此看门狗/跳过不会连坐后续任务。
        """
        run = getattr(self, "_current_run", None)
        if run is not None:
            return run.abort_requested()
        # 兼容直接调未绑类方法的 SimpleNamespace 测试桩
        return bool(
            getattr(self, "stop_current_task", False)
            or getattr(self, "watchdog_aborted_task", False)
            or getattr(self, "skip_current_task", False)
        )

    def _init_logger(self):
        logger = logging.getLogger("GameAutomation")
        logger.setLevel(logging.DEBUG if DEBUG_MODE else logging.INFO)
        logger.propagate = False

        # 原子重建队列：构造失败时旧 listener 继续服务，绝不断流
        # （旧实现先停旧 listener 再构造新件，WebUI 懒初始化等二次执行路径
        # 构造失败即永久断流——2026-12-06 事故，见 _rebuild_log_queue）。
        # 旧 handler 清理（保留 WebUI / QML 的内存转发 handler，避免初始化时
        # 清掉导致日志不可见）已并入 _rebuild_log_queue 的替换段。
        global _LOG_LISTENER, _LOG_LISTENER_ATEXIT
        _rebuild_log_queue(logger)
        _LOG_LISTENER = _get_log_listener()
        _ensure_log_guard(logger)
        if not _LOG_LISTENER_ATEXIT:
            atexit.register(_stop_log_listener)
            _LOG_LISTENER_ATEXIT = True

        return logger

    def _watchdog_beat(self) -> None:
        """任务线程心跳统一出口（06-robustness：长等待循环每轮必须打心跳）。

        防御式取 _heartbeat：测试套件用 __new__ 绕过 __init__ 构造桩实例
        （suite_wuwa_window_wait / suite_baijing_fitting 直调
        _wait_game_window_ready），此时静默跳过——桩场景没有看门狗可喂。
        """
        heartbeat = getattr(self, "_heartbeat", None)
        if heartbeat is not None:
            heartbeat.beat()


    def _resolve_script_choice(self, app_name: str, config: dict, script_choice: Optional[str]) -> Optional[str]:
        if script_choice:
            return script_choice
        if "launcher_options" not in config:
            return None
        saved_choice = get_saved_script_choice(app_name)
        if saved_choice and any(opt.get("name") == saved_choice for opt in config.get("launcher_options", [])):
            return saved_choice
        return None


    def _run_post_launch_hooks(
        self,
        config: dict,
        launch_config: dict,
        game_display: str,
        script_display: str,
        script_pid: Optional[int],
        *,
        launch_started_at: float,
        runtime_processes: Dict[str, ProcessSnapshot],
        app_name: str = "",
    ) -> Optional[Tuple[bool, str, int]]:
        """委托给 `controller.post_launch_hooks` 注册表分发启动后接管钩子。"""
        return run_post_launch_hooks(
            self,
            config,
            launch_config,
            game_display,
            script_display,
            script_pid,
            launch_started_at=launch_started_at,
            runtime_processes=runtime_processes,
            app_name=app_name,
        )

    def _settle_task_result(
        self,
        app_name: str,
        config: dict,
        game_display: str,
        script_display: str,
        monitor_result: bool,
        duration: int,
        end_reason: str,
        periodic_direct: bool = False,
    ) -> Tuple[bool, str, int]:
        """把监控阶段的结果判定成 execute_task 的最终三元组，并打「任务结束」横幅。

        模块模式的成败来自 runner 的 task 返回值；普通模式按时长 + 脚本日志复核判定，
        状态文案按 end_reason 映射。只读任务级停止/止损标志，不动任何进程与标志。

        三层口径（2026-12-17 定案，别再往这里塞第四种判据）：
          层 1 脚本收尾 —— `_monitor_game` 只用「本次报告是否存在且新鲜」放行，
                 `game_exited_unconfirmed` 只在这种真无报告的情况出现；
          层 2 日常结论 —— 由 `completion_state()` 在展示层/日志复核层裁决，
                 本方法不重新实现；
          层 3 明细 —— 有本次报告时一律按收工处理（success=True），未完成项
                 只写进 message 与明细行，不把流程结论写成 failed。

        `periodic_direct=True`（2026-12-27）是调度层专用 ok-ef 单任务
        （WarEchoDirect / MaterialDispatchDirect）：不产日常报告，收工凭据是脚本日志
        的 SUCCESS/FAIL 结果标记（调度层 `_verify_interval_flow_result` 复核），
        所以这里不要求日常报告、也不拿 MIN_RUN_TIME 卡它——只要求脚本自己正常
        关游戏退出（game_exited）；标记 FAIL/缺失由复核层如实判失败。
        """
        # 模块模式下结果来自 runner 的 task 返回值，不再依赖日志标记和
        # MIN_RUN_TIME；DailyTask 2-4 分钟完成是正常现象。
        if self._module_mode_active(config):
            result = self._module_task_result
            # task.info 快照留给批次层写日报子项（ok-hna DailyItems）——
            # execute_task 的 finally 会把 _module_task_result 清成 None
            self.last_module_task_info = dict(result.info) if result is not None and isinstance(result.info, dict) else {}
            if self._task_abort_requested():
                status = "看门狗止损" if self.watchdog_aborted_task else "用户终止"
            elif monitor_result:
                status = "成功"
            elif result is not None and result.error:
                status = result.error
            else:
                status = "模块任务失败"
            self.logger.info(
                '\n%s\n[%s] 任务结束: %s (模块: %s, 运行时间: %s分%s秒)\n%s',
                '='*40,
                game_display,
                status,
                getattr(result, 'task', script_display),
                duration//60,
                duration%60,
                '='*40,
            )
            return monitor_result and not self._task_abort_requested(), status, duration

        # ok 系日常可能不足 5 分钟；游戏是自己退出时，只接受本次启动后
        # 新写的报告，避免早先的报告把本次短失败误判为成功。
        # 层 1 已经把「本次报告」解析过一次（_monitor_game 写入快照），这里直接
        # 复用：有本次报告就算脚本交了作业，不再要求 is_all_success。
        report = self._take_game_exit_report()
        unfinished = _unfinished_task_names(report)
        script_daily_done = False
        if end_reason == "game_exited" and duration < MIN_RUN_TIME and not periodic_direct:
            script_daily_done = bool(report) or self._script_daily_completed_since(
                app_name, time.time() - duration
            )
            if script_daily_done:
                self.logger.info(
                    '[%s] 脚本日志确认本次日常已完成，运行时间 %ss 不计过短', game_display, duration
                )

        # 直接按 end_reason 映射的状态放一张表：独立 elif 链会把复杂度顶过
        # ruff C901 阈值，新加一个强杀出口就得再挪一次。
        simple_status = {
            "launch_timeout": "启动超时",
            "script_exited": "脚本提前退出",
            "updating": GAME_UPDATING_SKIP,
            "script_error": "脚本报错",
            "ok_script_stall": "脚本报错后停滞（提前强杀）",
            "bettergi_stall": "BetterGI 卡等待主界面（提前强杀）",
            # 2026-12-18：第二遍跑只领委托/派遣，领完即按计划收工（不是失败也不是事故）
            "genshin_retry_claims_done": "重跑只领委托/派遣，已收工（狗粮每天只能捡一次）",
            # 只在"脚本这次根本没交作业"时出现（人肉关游戏/卡更新弹窗）
            "game_exited_unconfirmed": "游戏退出但脚本未确认日常完成",
        }
        if self._task_abort_requested():
            status = "看门狗止损" if self.watchdog_aborted_task else "用户终止"
        elif end_reason in simple_status:
            status = simple_status[end_reason]
        elif not monitor_result:
            status = "超时"
        elif periodic_direct and end_reason == "game_exited":
            # 调度层专用单任务：ok-ef 自己关游戏收工即算交付，SUCCESS/FAIL 由
            # 结果标记复核层判；文案不写「成功」免得与紧接着的复核失败矛盾。
            status = "已收工（调度层单任务，结果由脚本结果标记复核）"
        elif end_reason == "game_exited" and report is not None:
            # 层 3：游戏正常退出 + 有本次报告 = 脚本已收工，成就不再看明细。
            # 未完成项只进 message 与明细行，不把 process 结论写成 failed
            # （旧口径把"游戏退出但未确认"当失败落库，把流程状态污染成产品数据）。
            if unfinished:
                shown = "、".join(unfinished[:5]) + (" 等" if len(unfinished) > 5 else "")
                status = f"已收工（{len(unfinished)} 项未完成：{shown}）"
            else:
                status = "成功"
        elif duration < MIN_RUN_TIME and not script_daily_done:
            status = f"运行时间过短(小于{MIN_RUN_TIME//60}分钟)"
        else:
            status = "成功"

        self.logger.info(
            '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
            '='*40,
            game_display,
            status,
            script_display,
            duration//60,
            duration%60,
            '='*40,
        )
        success = (
            monitor_result
            and (periodic_direct or duration >= MIN_RUN_TIME or script_daily_done)
            and not self._task_abort_requested()
        )
        return success, status, duration

    def execute_task(
        self,
        app_name: str,
        script_choice: str = None,
        *,
        monitors: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str, int]:
        """旧三元组接口，保留兼容；新调用方请走 execute_task_outcome。"""
        return self.execute_task_outcome(app_name, script_choice, monitors=monitors).as_tuple()

    def execute_task_outcome(  # noqa: C901
        self,
        app_name: str,
        script_choice: str = None,
        *,
        monitors: Optional[Dict[str, Any]] = None,
    ) -> TaskOutcome:
        original_app_name = app_name
        app_name = resolve_app_key(app_name)
        config = get_app_config(app_name)
        if not config:
            self.logger.error('无效的应用名称: %s', app_name)
            return TaskOutcome(False, "无效配置", 0)
        if original_app_name != app_name:
            self.logger.info('应用名称已重定向: %s -> %s', original_app_name, app_name)
        game_display = get_app_display_name(app_name)
        script_choice = self._resolve_script_choice(app_name, config, script_choice)
        script_display = get_script_display_name(app_name, script_choice)
        self.logger.info(
            '[任务] enter app=%s display=%s script=%s pid=%s', app_name, game_display, script_display, os.getpid()
        )

        # 每次调用（含重试）新建独立 TaskRun；旧的 idle 占位若被兼容层预置过
        # bettergi 监控（且调用方没经 monitors 传入），按非托管方式沿用到本次。
        prev_run = getattr(self, "_current_run", None)
        legacy_bettergi = None
        if prev_run is not None and prev_run.idle and not (monitors and "bettergi" in monitors):
            legacy_bettergi = prev_run.get_monitor("bettergi")
        run = self.open_task_run(app_name)
        run.config = config
        run.game_display = game_display
        run.script_display = script_display
        run.script_choice = script_choice
        self._current_run = run
        # 模块会话按任务启停，登记为最先压栈的收尾回调（ExitStack 逆序拆：
        # 先拆后挂的监控器/守卫，最后停 runner 会话）
        run.callback(self._stop_module_session)

        # 任务线程心跳看门狗：卡死时 dump 栈 + 置任务级标志 + 杀进程树。
        # 直接读 run.config / run.script_pid / run.runtime_processes，不再依赖闭包。
        def _on_task_stall(task_key: str, task_label: str) -> None:
            self.logger.error(
                '[%s] 任务线程心跳超时，强制结束任务（现场栈已写入 watchdog_task_heartbeat.log）', game_display
            )
            # 只中止本任务：写 stop_current_task 会被批次层当成"用户停止整批"，
            # 导致后面的游戏全部静默不跑（2026-11-16 实跑事故）。
            run.watchdog_aborted = True
            try:
                self._kill_related_processes(
                    run.config, run.script_pid, runtime_processes=run.runtime_processes
                )
            except Exception as exc:
                self.logger.warning('[%s] 看门狗止损杀进程失败: %s', game_display, exc)

        self._heartbeat.start(
            app_name, _on_task_stall, task_label=f"[{game_display}] {script_display}"
        )
        # 把心跳挂进 thread-local：本线程内 run_flow 步骤匹配 / 窗口等待 /
        # 确认策略 / NTE 启动后点击链等长等待循环经 beat_thread_heartbeat()
        # 续命，不用层层透传 watchdog（2026-11-09 审计 P1-2，11-05 异环事故
        # 同族——等待预算 3600s > 心跳阈值 600s 时健康任务被误杀）。
        from ..services.task_heartbeat_watchdog import set_thread_heartbeat
        set_thread_heartbeat(self._heartbeat.beat)

        def _outcome(success: bool, message: str, duration: int) -> TaskOutcome:
            return TaskOutcome(
                bool(success),
                str(message or ""),
                int(duration or 0),
                aborted_by=run.aborted_by(),
                module_info=dict(run.module_info),
            )

        # 配置写守卫（2026-12-27）：任务全程登记「该 app 的脚本任务在跑」，让
        # 一条龙配置页锁写入（ok-hna / ok-sp 这类 python 脚本按进程名认不出来）
        activity_token = script_activity.begin_task(
            app_name, label=f"{game_display} · {script_display}"
        )
        try:
            for mon_name, mon in (monitors or {}).items():
                if mon is not None:
                    run.attach(mon, name=mon_name)
            if legacy_bettergi is not None:
                run.attach(legacy_bettergi, name="bettergi", owned=False)

            self.logger.info('\n%s\n开始执行 [%s] 任务 (脚本: %s)\n%s', '='*40, game_display, script_display, '='*40)
            # 注意：不要在这里重置 stop_current_task（2026-11-04 19:44 事故）。
            # 批次重试会在用户点停止后再次调用 execute_task，重置标志会让
            # 关闭窗口时又启动一次 BetterGI，表现为"关不掉、还在开脚本"。
            # 新批次由 run_task_batch 入口统一清除停止标志。
            if run.abort_requested():
                self.logger.info('[%s] 启动前收到停止请求，直接退出', game_display)
                return _outcome(False, "用户终止", 0)
            _clear_parked_failsafe_cursor(self.logger)

            # 启动前清掉挡路的第三方弹窗（如 MiniMax Code 更新提示）：这类
            # Electron 模态窗会抢前台、让前置流程的 OCR/点击落空（11-16 鸣潮
            # 卡死）。开关+规则全在 app_config.popup_dismiss，默认启用；
            # 工具内部任何异常都吞掉，绝不影响主流程。
            try:
                from ..services.popup_dismisser import dismiss_blocking_popups
                from ..settings.manager import get_popup_dismiss_config
                n = dismiss_blocking_popups(get_popup_dismiss_config(), self.logger)
                if n:
                    self.logger.info('[%s] 启动前清理挡路弹窗 %s 个', game_display, n)
            except Exception as exc:
                self.logger.debug('[%s] 弹窗清理环节跳过: %s', game_display, exc)

            # 终止已有游戏进程
            configured_game_process = self._configured_game_process_name(config)
            if configured_game_process:
                self._kill_processes_by_name(
                    configured_game_process,
                    f"终止已有进程: {configured_game_process}",
                    exact_name=True,
                )
            else:
                raw_game_process = str(config.get("game", {}).get("process_name", "") or "").strip()
                if raw_game_process:
                    self.logger.warning(
                        '[%s] 当前 game.process_name 为包装器进程 %s，跳过启动前清理以避免误杀', game_display, raw_game_process
                    )

            # 终止已有脚本进程与安装目录残留：pyappify 的 pythonw 子进程按名杀不到，
            # 残留会导致 ok-nte 自更新被“仍在运行”挡住。所有脚本任务启动前统一清理。
            self._cleanup_stale_script_before_launch(config, game_display, script_choice)

            # 终末地 ok-ef：每次拉起前同步仓库内自定义任务与登录页兜底模块（2026-12-30，
            # 周年庆典月卡登录页卡死事件）。ok-ef 启动时会加载 ok_tasks 下全部 .py，兜底
            # 随任务模块 import 包到 is_main 上，日常（-t 1）与周期单任务都受益；
            # 同步失败只告警，继续按 ok-ef 目录现有文件执行。
            if app_name == "ArknightsEndfield":
                try:
                    from .task_batch_runner import sync_ok_ef_custom_tasks

                    if not sync_ok_ef_custom_tasks(app_name, self.logger):
                        self.logger.warning(
                            "[%s] 同步 ok-ef 自定义任务/登录页兜底未全部成功，按现有文件继续",
                            game_display,
                        )
                except Exception as exc:  # noqa: BLE001 - 同步失败不能阻断任务启动
                    self.logger.warning(
                        "[%s] 同步 ok-ef 自定义任务/登录页兜底异常（忽略继续）: %s",
                        game_display,
                        exc,
                    )

            prelaunch_ok, prelaunch_message = self._run_prelaunch_flow(config, game_display)
            if not prelaunch_ok:
                self._kill_related_processes(config, include_script=False)
                return _outcome(False, f"前置启动失败: {prelaunch_message}", 0)

            # 拉脚本前先等游戏窗口稳定，防止脚本误判游戏没起而重复启动客户端
            # （只对配了 wait_game_window_before_script 的游戏生效，默认关闭）
            if config.get("wait_game_window_before_script", False):
                wait_sec = int(config.get("game_window_wait_sec", 300))
                window_ready = self._wait_game_window_ready(
                    config, game_display,
                    timeout=wait_sec,
                    min_area=int(config.get("game_window_min_area", 307200)),
                )
                if window_ready is False:
                    return _outcome(False, "用户终止", 0)
                if window_ready is None:
                    # 始终没有窗口 → 不拉脚本空跑；游戏进程保留（可能只是加载慢，
                    # 用户能看到界面），别再像 11-02 那样把正在加载的游戏杀掉。
                    return _outcome(False, (
                        f"游戏窗口未就绪（等 {wait_sec}s），"
                        f"已提前止损（不拉脚本空跑，游戏进程保留）"
                    ), 0)

            if run.abort_requested():
                # 关闭窗口/点停止时，prelaunch 可能已经跑完；绝不在这里再启动脚本
                self.logger.info('[%s] 拉脚本前收到停止请求，不再启动脚本', game_display)
                return _outcome(False, "用户终止", 0)

            # 原神 FufuLauncher.UnlockerIsland 插件注入（默认关闭）：若启用且未配
            # prelaunch_flow，拉 BetterGI 前先以挂起注入方式拉起 YuanShen.exe。
            if app_name == "GenshinImpact" and not config.get("prelaunch_flow"):
                try:
                    from .genshin_unlocker import maybe_prelaunch_for_bettergi

                    maybe_prelaunch_for_bettergi(
                        self,
                        app_name,
                        config,
                        game_display,
                        stop_check=self._task_abort_requested,
                    )
                except Exception as exc:
                    self.logger.warning('[%s] 原神插件预启动异常（交回 BetterGI 启动）: %s', game_display, exc)

            run.launch_started_at = time.time()
            # 生效的 script_choice 可能被默认成第一项，要接住返回值：后面的快照登记与
            # _monitor_game 认的是它。
            launch_config, script_type, script_choice = self._select_launch_config(config, script_choice)
            run.script_choice = script_choice
            if launch_config is None:
                self.logger.error('[%s] 无效脚本配置: %s', game_display, script_choice)
                return _outcome(False, "无效脚本配置", 0)
            launch_success, script_pid = self._launch_normal(
                launch_config,
                script_type,
                launch_started_at=run.launch_started_at,
                game_display=game_display,
            )
            run.script_pid = script_pid

            if not launch_success:
                self.logger.error('[%s] 启动失败', game_display)
                self._kill_related_processes(config, include_script=False, runtime_processes=run.runtime_processes)
                return _outcome(False, "启动失败", 0)

            if script_pid:
                script_snapshot = ProcessSupervisor.snapshot_pid(script_pid)
                # 本轮亲手拉起的那个进程的身份快照（PID + 创建时间 + 进程名）：
                # cleanup_by_pid_only 收尾只认它——PID 被系统回收再分给别的程序时
                # 创建时间对不上，不杀。必须先于下面的"剥包装器"记录：那里换成的是
                # 子进程快照，PID 已经不是 script_pid。
                if script_snapshot is not None:
                    run.runtime_processes["launched"] = script_snapshot
                preferred_script_snapshot = self._log_script_process_context(script_snapshot, run.launch_started_at)
                if preferred_script_snapshot is not None:
                    run.runtime_processes["script"] = preferred_script_snapshot
                    remember_process_snapshot(
                        app_name,
                        "script",
                        preferred_script_snapshot,
                        script_choice=script_choice,
                        logger=self.logger,
                    )

            # 本轮拉起的脚本进程登记给配置写守卫：任务结束后若成孤儿仍能锁住配置
            try:
                for snapshot in run.runtime_processes.values():
                    if isinstance(snapshot, ProcessSnapshot):
                        script_activity.track_process(app_name, snapshot)
                if script_pid:
                    script_activity.track_process(app_name, ProcessSupervisor.snapshot_pid(script_pid))
            except Exception as exc:  # noqa: BLE001 - 守卫登记失败不能拖垮任务
                self.logger.debug("[%s] 登记本轮脚本进程失败（不影响任务）: %s", game_display, exc)

            self._click_game_window_after_launch(launch_config, game_display)

            settled = self._run_post_launch_hooks(
                config,
                launch_config,
                game_display,
                script_display,
                script_pid,
                launch_started_at=run.launch_started_at,
                runtime_processes=run.runtime_processes,
                app_name=app_name,
            )
            if settled is not None:
                return _outcome(*settled)

            # 监控游戏进程 / 模块任务
            if self._module_mode_active(config):
                monitor_result, duration, end_reason = self._monitor_module_task(
                    app_name,
                    config,
                    script_pid,
                    launch_started_at=run.launch_started_at,
                    runtime_processes=run.runtime_processes,
                )
            else:
                monitor_result, duration, end_reason = self._monitor_game(
                    app_name,
                    config,
                    script_pid,
                    launch_started_at=run.launch_started_at,
                    launch_config=launch_config,
                    runtime_processes=run.runtime_processes,
                    script_choice=script_choice,
                )

            ok, status, duration = self._settle_task_result(
                app_name, config, game_display, script_display, monitor_result, duration, end_reason,
                periodic_direct=bool(launch_config.get("_periodic_direct")),
            )
            return _outcome(ok, status, duration)

        except Exception as e:
            self.logger.error('任务执行异常: %s', str(e), exc_info=DEBUG_MODE)  # noqa: TRY400 - 仅调试模式才带堆栈，保持原口径
            return _outcome(False, f"执行异常: {str(e)}", 0)

        finally:
            self._heartbeat.stop()
            # 先摘 thread-local 再收尾：任务线程到此为止，残留回调
            # 可能被线程池复用后的下一个任务误用
            try:
                from ..services.task_heartbeat_watchdog import set_thread_heartbeat
                set_thread_heartbeat(None)
            except Exception as exc:  # noqa: BLE001 - 摘心跳失败不影响收尾
                self.logger.debug("[%s] 清除线程心跳挂载失败: %s", game_display, exc)
            # ExitStack 逆序拆掉全部任务级监控器/守卫与模块 runner 会话
            run.close()
            script_activity.end_task(activity_token)
            if self._current_run is run:
                self._current_run = None
            _elapsed = int(time.time() - run.launch_started_at) if run.launch_started_at else 0
            self.logger.info(
                '[任务] exit app=%s display=%s script=%s duration=%ss', app_name, game_display, script_display, _elapsed
            )
