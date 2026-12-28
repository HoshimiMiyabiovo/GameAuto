"""单任务运行期状态 `TaskRun`、任务级监控器协议与 `TaskOutcome` 返回值。

为什么有这个模块（2026-12-24）
------------------------------
`AutomationController` 过去把两类生命周期不同的状态都挂在 `self` 上：

- **进程级**：logger / 日志队列、心跳看门狗实例、模块 runner 孤儿回收、
  批次级停止标志 `stop_current_task`（由 `run_task_batch` 入口清）；
- **任务级**：看门狗止损 / Agent 跳过标志、脚本 PID、进程快照、模块会话、
  AP 弹窗守卫、BetterGI / 暖暖日志监控、游戏退出报告、模块子项快照……

任务级状态分别由控制器、批次层、Agent host 三方挂载/清理，口径各不相同：
看门狗标志控制器置位、批次层清；BetterGI 监控批次层挂、两边 finally 各清
一次；`last_module_task_info` 跨任务残留曾把因缘精灵的子项复制到 6 个游戏
（2026-12-07）。本模块把任务级状态收进一个对象，**每次 execute_task 调用
（含重试）新建一个，结束即整体丢弃**，从结构上消除跨任务污染。

数据流
------
- 控制器 `open_task_run()` 建 `TaskRun` 并挂为当前任务；执行链所有任务级
  读写都落在它上面（控制器上同名属性只是转发的兼容层）。
- 监控器经 `TaskRun.attach()` 注册进 `ExitStack`，任务结束按挂载逆序自动
  `stop()`——谁接手谁拆，调用方不再各自 finally 清理。
- 任务结局以 `TaskOutcome` 交回调用方：`aborted_by` / `module_info` 跟着
  返回值走，批次层不再事后读控制器属性。

不变量
------
- 批次级停止只读不写：`TaskRun` 通过回调读 `stop_current_task`，永不改它
  （2026-11-04 / 11-16 两次事故：任务层写批次标志会连坐整批）。
- `stop()` 一律幂等：任务结束、提前 `detach()`、兜底 `close()` 可能各调一次。
"""

from __future__ import annotations

import threading
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Protocol, Tuple, runtime_checkable

# aborted_by 取值。优先级 skip > watchdog > user 与旧批次层判定顺序一致：
# 旧 _run_single_task 先看跳过标志（记 skipped），再走 _settle_watchdog_abort
# （看门狗止损即使用户同时点了停止也要收口成本任务失败），批次停止最后。
ABORT_SKIP = "skip"
ABORT_WATCHDOG = "watchdog"
ABORT_USER = "user"


@runtime_checkable
class TaskMonitor(Protocol):
    """任务级监控器协议：start / poll / stop。

    - `start()`：挂载时由 `TaskRun.attach` 调用；返回 `False` 表示没挂上
      （不注册、不会再 stop），其余返回值一律视为挂载成功。必须幂等。
    - `poll()`：监控循环每轮调用；返回非空字符串 = 要求提前结束任务的原因，
      `None` = 无事。不需要轮询的监控器（自带后台线程的守卫）直接返回 None。
    - `stop()`：任务结束时按挂载逆序调用。必须幂等、不抛异常（抛了也只记日志）。

    可选属性 `end_reason` / `label`：`poll()` 命中时监控层据此写结束原因与日志。
    """

    def start(self) -> Any: ...

    def poll(self) -> Optional[str]: ...

    def stop(self) -> None: ...


@dataclass(frozen=True)
class TaskOutcome:
    """一次 execute_task 的完整结局（替代散落在控制器属性上的事后状态）。

    aborted_by: None / "skip"（Agent 跳过）/ "watchdog"（心跳看门狗止损）/
    "user"（批次级停止）。module_info: 模块任务 task.info 快照（ok-hna
    DailyItems 等子项），只属于本次任务。
    """

    success: bool
    message: str
    duration: int
    aborted_by: Optional[str] = None
    module_info: Dict[str, Any] = field(default_factory=dict)

    def as_tuple(self) -> Tuple[bool, str, int]:
        """旧三元组接口 `(success, message, duration)`。"""
        return self.success, self.message, self.duration


class _MonitorEntry:
    __slots__ = ("name", "monitor", "owned", "stopped")

    def __init__(self, name: str, monitor: Any, owned: bool):
        self.name = name
        self.monitor = monitor
        self.owned = owned
        self.stopped = False


class TaskRun:
    """单次任务执行期的全部任务级状态。

    `idle=True` 是占位实例：测试桩（`__new__` 绕过构造）或任务间隙有人写
    控制器上的任务级属性时惰性建出，下一个任务开始即被丢弃，不跨任务存活。
    """

    def __init__(
        self,
        app_name: str = "",
        *,
        stop_batch_check: Optional[Callable[[], bool]] = None,
        logger: Any = None,
        idle: bool = False,
    ):
        self.app_name = app_name
        self.idle = idle
        self.logger = logger
        self._stop_batch_check = stop_batch_check or (lambda: False)

        # ---- 任务身份与执行期产物（execute_task 填写）----
        self.config: Dict[str, Any] = {}
        self.game_display = ""
        self.script_display = ""
        self.script_choice: Optional[str] = None
        # 看门狗回调读这三项止损/算时长，不再依赖 execute_task 帧内闭包与 locals()
        self.script_pid: Optional[int] = None
        self.launch_started_at: Optional[float] = None
        self.runtime_processes: Dict[str, Any] = {}

        # ---- 任务级中止标志（批次级 stop 由回调读，不存这里）----
        self.watchdog_aborted = False
        self.skip_requested = False

        # ---- 阶段间交接 ----
        # _monitor_game 写、_settle_task_result 读的「本次游戏退出报告」
        self.exit_report: Optional[Dict[str, Any]] = None
        # _start_launcher 经 CreateProcess 拿到的 PID（pid-only 清理只认它）
        self.last_launch_pid: Optional[int] = None

        # ---- 模块模式（ok-ww / ok-hna runner，按任务启停）----
        self.module_session: Any = None
        self.module_task_thread: Optional[threading.Thread] = None
        self.module_task_result: Any = None
        self.module_display: Optional[str] = None
        # 三态：True=本轮 GameAuto 拉起 / False=用户自己的实例 / None=未知
        self.module_game_launch_owned: Optional[bool] = None
        self.module_info: Dict[str, Any] = {}

        self._stack = ExitStack()
        self._monitors: Dict[str, _MonitorEntry] = {}
        self._lock = threading.Lock()
        self._closed = False

    # ------------------------------------------------------------------
    # 中止判定
    # ------------------------------------------------------------------
    def batch_stop_requested(self) -> bool:
        try:
            return bool(self._stop_batch_check())
        except Exception:  # noqa: BLE001 - 回调坏了按未停止处理，不能打断任务链
            return False

    def abort_requested(self) -> bool:
        """整批 stop、本任务看门狗、本任务 skip 三者任一成立即中止。"""
        return bool(self.watchdog_aborted or self.skip_requested or self.batch_stop_requested())

    def aborted_by(self) -> Optional[str]:
        if self.skip_requested:
            return ABORT_SKIP
        if self.watchdog_aborted:
            return ABORT_WATCHDOG
        if self.batch_stop_requested():
            return ABORT_USER
        return None

    # ------------------------------------------------------------------
    # 监控器生命周期
    # ------------------------------------------------------------------
    def attach(self, monitor: Any, name: Optional[str] = None, *, owned: bool = True) -> bool:
        """挂载监控器：调 `start()`，成功则登记并把 `stop()` 推进 ExitStack。

        owned=False 只登记供 `get_monitor` / `poll_monitors` 使用、不负责 stop——
        仅给控制器兼容层的旧式外部挂载（调用方自己 stop）用。同名旧条目先拆掉。
        `start()` 抛异常原样上抛，由调用方决定是否吞掉。
        """
        if self._closed:
            raise RuntimeError("TaskRun 已结束，不能再挂载监控器")
        started = monitor.start() if owned else True
        if started is False:
            return False
        key = name or f"monitor-{id(monitor)}"
        self.detach(key)
        entry = _MonitorEntry(key, monitor, owned)
        with self._lock:
            self._monitors[key] = entry
        if owned:
            self._stack.callback(self._stop_entry, entry)
        return True

    def detach(self, name: str, *, stop: bool = True) -> bool:
        """提前摘掉一个监控器（stop=True 时立即 stop；ExitStack 里的回调随之空转）。"""
        with self._lock:
            entry = self._monitors.pop(name, None)
        if entry is None:
            return False
        if stop and entry.owned:
            self._stop_entry(entry)
        else:
            entry.stopped = True
        return True

    def get_monitor(self, name: str) -> Any:
        with self._lock:
            entry = self._monitors.get(name)
        if entry is None or entry.stopped:
            return None
        return entry.monitor

    def active_monitors(self) -> List[Any]:
        with self._lock:
            return [e.monitor for e in self._monitors.values() if not e.stopped]

    def poll_monitors(self) -> Iterator[Tuple[Any, str]]:
        """逐个 poll 活动监控器，产出 (monitor, reason)；单个 poll 异常只记 debug。"""
        for monitor in self.active_monitors():
            poll = getattr(monitor, "poll", None)
            if not callable(poll):
                continue
            try:
                reason = poll()
            except Exception as exc:  # noqa: BLE001 - 单个监控器坏了不能拖垮监控循环
                self._log("debug", "[任务监控] %s poll 异常（忽略）: %s", type(monitor).__name__, exc)
                continue
            if reason:
                yield monitor, str(reason)

    def callback(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """登记任务结束时要跑的收尾回调（与监控器同一个 ExitStack、同一逆序）。"""

        def _safe() -> None:
            try:
                fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - 收尾回调失败不能挡住其余收尾
                self._log("warning", "[任务收尾] %s 失败: %s", getattr(fn, "__name__", fn), exc, exc_info=True)

        self._stack.callback(_safe)

    def close(self) -> None:
        """按挂载逆序拆掉全部监控器与收尾回调（幂等）。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._stack.close()

    @property
    def closed(self) -> bool:
        return self._closed

    # ------------------------------------------------------------------
    def _stop_entry(self, entry: _MonitorEntry) -> None:
        if entry.stopped:
            return
        entry.stopped = True
        try:
            entry.monitor.stop()
        except Exception as exc:  # noqa: BLE001 - 卸载异常不影响其余收尾
            self._log("warning", "[任务监控] %s 卸载异常（已忽略）: %s", entry.name, exc, exc_info=True)

    def _log(self, level: str, msg: str, *args: Any, **kwargs: Any) -> None:
        from ..services.safe_log import safe_log

        safe_log(self.logger, level, msg, *args, **kwargs)


# ----------------------------------------------------------------------
# 现有监控对象 → TaskMonitor 适配器
# ----------------------------------------------------------------------
class BetterGIStallMonitor:
    """BetterGI 日志监控适配器：poll() = 卡等待主界面停滞裁决（仅原神）。

    工厂 `start_bettergi_log_monitor` 交出来时已经 start()，这里 start 不再
    重放历史日志。原始对象经 `.raw` 暴露（重跑缩短 / 摘要要用）。
    """

    end_reason = "bettergi_stall"
    label = "BetterGI 等待主界面停滞"

    def __init__(self, raw: Any):
        self.raw = raw

    def start(self) -> bool:
        return True

    def poll(self) -> Optional[str]:
        poll_stall = getattr(self.raw, "poll_stall", None)
        return poll_stall() if callable(poll_stall) else None

    def stop(self) -> None:
        self.raw.stop()


class CompletionLogMonitor:
    """完成标记日志监控适配器（无限暖暖奇想盒 / ok 系脚本）：自带后台线程。

    stop 前先等一小段任务摘要（`wait_for_task_results`），否则子流程行会丢——
    与旧批次层 finally 的 3.5s 口径一致。

    poll：raw 若声明 `restart_requested_event`（OkScriptErrorMonitor 判定「报错后
    停滞」、要求终止脚本与游戏以便重试），返回原因让 `_monitor_game` 立刻走提前
    结束分支并统一清进程；完成标记已置位时返回 None（脚本已完成，不做停滞收口）。
    无限暖暖的 FileCompletionMonitor 没有该事件，poll 恒为 None。
    """

    end_reason = "ok_script_stall"
    label = "脚本报错后停滞"

    def __init__(self, raw: Any, *, settle_timeout: float = 3.5):
        self.raw = raw
        self.settle_timeout = float(settle_timeout)

    def start(self) -> bool:
        return True

    def poll(self) -> Optional[str]:
        event = getattr(self.raw, "restart_requested_event", None)
        if event is None or not event.is_set():
            return None
        completed = getattr(self.raw, "completed_event", None)
        if completed is not None and completed.is_set():
            return None
        return str(getattr(self.raw, "failure_reason", "") or "脚本报错后停滞")

    def stop(self) -> None:
        wait = getattr(self.raw, "wait_for_task_results", None)
        if callable(wait) and self.settle_timeout > 0:
            wait(timeout=self.settle_timeout)
        self.raw.stop()


class ApPopupGuardMonitor:
    """蓝色星原「上限已满」弹窗守卫适配器：start 拉起守卫线程，stop 卸载。"""

    def __init__(self, guard: Any, *, game_pid: int = 0):
        self.guard = guard
        self.game_pid = int(game_pid or 0)

    def start(self) -> bool:
        return bool(self.guard.start(game_pid=self.game_pid))

    def poll(self) -> Optional[str]:
        return None

    def stop(self) -> None:
        self.guard.stop()


class AzurActivityProbeMonitor:
    """蓝色星原「日常活跃度」旁路读屏探针适配器：start 拉起线程，stop 出结论。

    与 ApPopupGuardMonitor 同形：探针自带线程、不参与 poll；stop 时把
    「读到多少 / 没读到」写进主日志（未满用 WARNING），并已落盘给日报用。
    """

    def __init__(self, probe: Any, *, game_pid: int = 0):
        self.probe = probe
        self.game_pid = int(game_pid or 0)

    def start(self) -> bool:
        return bool(self.probe.start(game_pid=self.game_pid))

    def poll(self) -> Optional[str]:
        return None

    def stop(self) -> None:
        self.probe.stop()


# ----------------------------------------------------------------------
# 调用方助手（批次层 / ok 脚本层用；兼容只实现三元组接口的测试替身）
# ----------------------------------------------------------------------
def run_task_with_outcome(
    controller: Any,
    app_key: str,
    script_choice: Optional[str] = None,
    *,
    monitors: Optional[Mapping[str, Any]] = None,
) -> TaskOutcome:
    """执行一次任务并拿到 `TaskOutcome`；监控器交给任务生命周期统一拆除。

    控制器实现了 `execute_task_outcome` 时走它（监控器挂进 TaskRun）；
    只实现三元组 `execute_task` 的替身则在这里自己按逆序 stop 监控器，
    保证「交出去的监控器一定被拆」的契约不因替身失效。
    """
    monitors = dict(monitors or {})
    fn = getattr(controller, "execute_task_outcome", None)
    if callable(fn):
        try:
            return fn(app_key, script_choice, monitors=monitors)
        except BaseException:
            # 正常路径由 TaskRun.close 拆；异常穿透时兜底再拆一次（stop 幂等）
            _stop_all(controller, monitors)
            raise
    try:
        success, message, duration = controller.execute_task(app_key, script_choice)
    finally:
        _stop_all(controller, monitors)
    return TaskOutcome(bool(success), str(message or ""), int(duration or 0))


def _stop_all(controller: Any, monitors: Mapping[str, Any]) -> None:
    from ..services.safe_log import safe_log

    for name, monitor in reversed(list(monitors.items())):
        try:
            monitor.stop()
        except Exception as exc:  # noqa: BLE001 - 兜底卸载失败只记日志
            safe_log(getattr(controller, "logger", None), "warning",
                     "[任务监控] %s 兜底卸载异常: %s", name, exc)
