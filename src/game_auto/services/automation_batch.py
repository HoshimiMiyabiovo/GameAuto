"""一条龙批次的应用服务：维护预检 → 队列 → 执行 → 结果。

这套编排原先长在 ``ui/bridge_views/automation.py::_run_automation_backend``
里，GUI / WebUI / CLI 各写一份：GUI 有维护预检但 WebUI 直接起批、CLI 又
只调 ``run_task_batch``。改一处漏两处，也没有任何一处能整体复用。

现在三个入口都走这里，UI 只负责把 observer 事件翻译成界面动作
（QML emit、WebUI 共享状态、控制台输出）。本模块不 import Qt、不写 WebUI
状态、不碰邮件与关机——那些是宿主自己的收尾策略（见 ``post_run``）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("GameAutomation.Services.AutomationBatch")

Target = Tuple[str, Optional[str]]
RetryScheduler = Callable[[str, Optional[str], Dict[str, Any]], None]
BatchExecutor = Callable[..., Any]

_default_batch_executor: Optional[BatchExecutor] = None


def register_batch_executor(executor: BatchExecutor) -> None:
    """由 runtime 层（task_batch_runner）在导入时注册实际批次执行器（依赖倒置）。"""
    global _default_batch_executor
    _default_batch_executor = executor


@dataclass
class TaskBatchHooks:
    """批次执行进度回调契约（QML/WebUI/CLI 实时刷新用，全部可选）。

    定义在服务层，供 BatchRunner 与 runtime.task_batch_runner 共同消费，
    避免 services -> runtime 反向依赖。
    """

    on_startup_lines: Optional[Callable[[List[str]], None]] = None
    on_before_app: Optional[Callable[[str, str, str], None]] = None
    on_before_ok_retry: Optional[Callable[..., None]] = None
    on_after_app: Optional[Callable[[Any], None]] = None
    on_before_cj: Optional[Callable[[], None]] = None


@dataclass
class PreflightResult:
    """开批前维护预检结果。"""

    runnable: List[Target] = field(default_factory=list)
    deferred: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def deferred_keys(self) -> set:
        return {d["app_key"] for d in self.deferred}


@dataclass
class QueueItem:
    """统一的队列项：QML 与 WebUI 各自取自己需要的字段。"""

    app_key: str
    display_name: str
    script_label: str
    state: str = "待执行"
    # 原始脚本选择（如 ok-ww / March7th）：script_label 是给人看的显示名，
    # Agent 暂停后恢复/快照重排要用原始值，不能拿显示名回填 script_choice。
    script_choice: str = ""

    @property
    def task_name(self) -> str:
        return f"{self.display_name}({self.script_label})"

    def as_dict(self) -> Dict[str, str]:
        return {
            "app_key": self.app_key,
            "display_name": self.display_name,
            "script_label": self.script_label,
            "script_choice": self.script_choice,
            "task_name": self.task_name,
            "state": self.state,
        }


@dataclass
class BatchOutcome:
    """一批任务的执行结果；error 非空表示批次中途抛出未捕获异常。"""

    targets: List[Target] = field(default_factory=list)
    runnable: List[Target] = field(default_factory=list)
    deferred: List[Dict[str, Any]] = field(default_factory=list)
    queue: List[QueueItem] = field(default_factory=list)
    report: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    error: Optional[BaseException] = None


def split_maintenance_targets(
    target_apps: List[Target],
    *,
    schedule_retry: Optional[RetryScheduler] = None,
    maintenance_state: Optional[Callable[[str], Optional[Dict]]] = None,
    log: Optional[logging.Logger] = None,
) -> PreflightResult:
    """维护中的游戏从本批剔除，并按公告开服时间排队补跑。

    ``schedule_retry`` 由宿主注入（登记到更新补跑队列）；缺省时不排队，
    只把状态报给调用方。GUI / WebUI / CLI 三个入口都注入
    ``services/update_retry_queue.make_preflight_scheduler``——规则只有一份，
    差别仅在队列路径、锁与日志里的来源标记。``maintenance_state`` 允许宿主
    注入自己的查询函数（便于打桩与缓存），缺省走公告日历。预检异常按
    “正常启动”处理，避免公告接口故障把整批游戏误判成维护中。
    """
    from .launch_task_catalog import is_standalone_task
    from .game_update_calendar import get_maintenance_state as _default_state

    get_maintenance_state = maintenance_state or _default_state
    log = log or logger
    result = PreflightResult()
    for app_key, script_choice in target_apps:
        if is_standalone_task(app_key):
            result.runnable.append((app_key, script_choice))
            continue
        try:
            state = get_maintenance_state(app_key)
        except Exception:
            log.warning(
                "[更新预检] 检查 %s 维护状态失败，按正常启动处理",
                app_key, exc_info=True,
            )
            state = None
        if not state:
            result.runnable.append((app_key, script_choice))
            continue
        if schedule_retry is not None:
            try:
                schedule_retry(app_key, script_choice, state)
            except Exception:
                log.warning("[更新预检] %s 排队补跑失败", app_key, exc_info=True)
        result.deferred.append({
            "app_key": app_key,
            "script_choice": script_choice,
            "state": state,
        })
    return result


def build_queue_items(target_apps: List[Target], deferred_keys: set) -> List[QueueItem]:
    """按本批目标构造队列；被预检剔除的标成“已排队（更新）”。"""
    from ..settings import get_app_display_name, get_script_display_name

    items: List[QueueItem] = []
    for app_key, script_choice in target_apps:
        items.append(QueueItem(
            app_key=app_key,
            display_name=get_app_display_name(app_key),
            script_label=get_script_display_name(app_key, script_choice),
            state="已排队（更新）" if app_key in deferred_keys else "待执行",
            script_choice=str(script_choice or ""),
        ))
    return items


class BatchRunner:
    """执行一次一条龙批次；进度只通过 observer 上报。

    observer 方法全部可选：
      on_queue(items)                         队列已构建
      on_deferred(item)                       某个游戏维护中、已排队
      on_all_deferred()                       本批全部在维护中，未起任何脚本
      on_startup_lines(lines)                 启动前签到阶段输出
      on_app_started(app_key, script_choice, display_name)
      on_app_finished(result)                 单个游戏结束（TaskAppResult）
    """

    def __init__(
        self,
        controller,
        observer=None,
        *,
        schedule_retry: Optional[RetryScheduler] = None,
        preflight: Optional[Callable[[List[Target]], tuple]] = None,
        batch_executor: Optional[BatchExecutor] = None,
        log: Optional[logging.Logger] = None,
    ):
        self._controller = controller
        self._observer = observer
        self._schedule_retry = schedule_retry
        # 宿主可注入自己的预检钩子（GUI 需要保留可打桩的 _split_maintenance_targets）
        self._preflight_override = preflight
        self._batch_executor = batch_executor
        self._log = log or logger

    def _emit(self, name: str, *args) -> None:
        fn = getattr(self._observer, name, None) if self._observer is not None else None
        if fn is None:
            return
        try:
            fn(*args)
        except Exception:
            self._log.warning("[批次] observer.%s 失败", name, exc_info=True)

    def preflight(self, targets: List[Target]) -> PreflightResult:
        if self._preflight_override is not None:
            runnable, deferred = self._preflight_override(targets)
            return PreflightResult(list(runnable), list(deferred))
        return split_maintenance_targets(
            targets, schedule_retry=self._schedule_retry, log=self._log
        )

    def run(
        self,
        targets: List[Target],
        *,
        force_rerun: bool = False,
        xm_enabled: bool = False,
        cj_enabled: bool = False,
        single_run: bool = False,
    ) -> BatchOutcome:
        executor = self._batch_executor or _default_batch_executor
        if executor is None:
            raise RuntimeError("尚未注册批次执行器（请先由上层入口加载 runtime.task_batch_runner 或注入 batch_executor）")

        outcome = BatchOutcome(targets=list(targets))
        pre = self.preflight(targets)
        outcome.runnable = pre.runnable
        outcome.deferred = pre.deferred
        outcome.queue = build_queue_items(targets, pre.deferred_keys)

        self._emit("on_queue", outcome.queue)
        for item in pre.deferred:
            self._emit("on_deferred", item)
        if not pre.runnable:
            self._emit("on_all_deferred")

        def on_before_app(app_key, script_choice, display_name):
            self._emit("on_app_started", app_key, script_choice, display_name)

        def on_after_app(result):
            self._emit("on_app_finished", result)

        hooks = TaskBatchHooks(
            on_startup_lines=lambda lines: self._emit("on_startup_lines", lines),
            on_before_app=on_before_app,
            on_after_app=on_after_app,
        )
        # 只在开关真的打开时才传 xm/cj：既有的批次桩函数只认
        # (controller, targets, hooks, force_rerun) 四个参数。
        kwargs: Dict[str, Any] = dict(hooks=hooks, force_rerun=force_rerun)
        if xm_enabled:
            kwargs["xm_enabled"] = True
        if cj_enabled:
            kwargs["cj_enabled"] = True
        if single_run:
            kwargs["single_run"] = True
        try:
            batch = executor(
                self._controller, pre.runnable, **kwargs
            )
        except Exception as exc:
            outcome.error = exc
            self._log.exception("[批次] 自动化执行失败")
            return outcome

        outcome.report = list(getattr(batch, "report", None) or [])
        outcome.warnings = list(getattr(batch, "warnings", None) or [])
        return outcome
