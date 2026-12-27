"""ok-ww / ok-hna / ok-sp headless module runner 会话管理 Mixin。"""

from __future__ import annotations

import ctypes
import os
import threading
from typing import Dict, Optional, Tuple

from ..process_supervisor import ProcessSnapshot, ProcessSupervisor
from ..task_run import TaskRun
from ...services import script_activity
from ._deps import ac


class ModuleModeMixin:
    """按任务启停 headless ok-script runner，并在退出时清理孤儿进程。"""

    @staticmethod
    def _module_mode_config(config: dict) -> dict:
        raw = config.get("module_mode")
        if isinstance(raw, dict):
            return raw
        if raw is True:
            return {"enabled": True}
        return {}

    @classmethod
    def _module_mode_active(cls, config: dict) -> bool:
        """模块模式只对已接入的 ok-script 工程生效（ok-ww / ok-hna / ok-sp）。"""
        return bool(cls._module_mode_config(config).get("enabled")) and str(
            config.get("script_name") or ""
        ) in ("ok-ww", "ok-hna", "ok-sp")

    @staticmethod
    def _module_bootstrap(module_cfg: dict) -> Tuple[str, float]:
        """模块主任务前的可选启动前置任务（如 ok-sp 一条龙前的 LauncherTask）。

        GameAuto 的 prelaunch_flow 只保证客户端进程出现，游戏可能还停在标题页/
        着色器编译/加载页；前置任务负责把游戏接管到主世界，避免主任务首帧空等。
        返回 ``(task_name, timeout_sec)``；未配置时任务名为空、超时为 0。
        """
        task = str(module_cfg.get("bootstrap_task") or "").strip()
        if not task:
            return "", 0.0
        try:
            timeout = float(module_cfg.get("bootstrap_timeout") or 0)
        except (TypeError, ValueError):
            timeout = 0.0
        return task, max(0.0, timeout)

    @staticmethod
    def _is_admin_process() -> bool:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def _cleanup_stale_module_runners(self) -> None:
        """清掉上一次异常退出残留的 ok-ww module runner（python.exe）。"""
        current_pid = None
        if self._module_session is not None:
            try:
                current_pid = self._module_session.pid
            except Exception:
                current_pid = None
        for proc in ac().psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                pid = int(proc.info.get("pid") or 0)
            except Exception:
                continue
            if pid == os.getpid() or pid == current_pid:
                continue
            cmdline = " ".join(str(part) for part in (proc.info.get("cmdline") or []))
            if "okww_module" not in cmdline or "runner.py" not in cmdline:
                continue
            self.logger.warning("[模块] 清理残留 runner: PID=%s", pid)
            try:
                ac().ProcessSupervisor.safe_kill_process(pid)
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("[模块] 清理残留 runner 失败: %s", exc)

    def _on_module_event(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        name = str(event.get("event") or "")
        display = getattr(self, "_module_display", None) or "模块"
        if name == "task_started":
            self.logger.info("[%s] 模块任务开始: %s", display, event.get("task"))
        elif name == "task_finished":
            self.logger.info(
                "[%s] 模块任务结束: %s success=%s stopped=%s duration=%ss error=%s",
                display,
                event.get("task"),
                event.get("success"),
                event.get("stopped"),
                event.get("duration"),
                str(event.get("error") or "")[:200],
            )

    def _ensure_game_running_for_module(self, config: dict, game_display: str) -> bool:
        """模块模式启动前检查游戏是否在跑。

        默认由 GameAuto 预启动游戏并等窗口就绪：ok 框架的 TaskExecutor 在
        task.run() 之前就要拿一帧，游戏没窗口且启动交互是前台型（Pynput）时
        next_frame 会永久阻塞，脚本的启动任务根本轮不到执行（11-29/11-30
        因缘精灵连续 12 分钟停滞实锤）。

        app 配置 `script_starts_game: true` 时跳过预启动，交给脚本自己拉起
        （ok-hna 的 AutoStartGameTask/LauncherTask 走官方启动器）。前提是脚本
        启动阶段的 interaction 不能有前台门禁（ok-hna 已在 config.py 启动时把
        devices.json 的交互重置为 PostMessage），否则仍会卡在取首帧。
        """
        game_name = self._configured_game_process_name(config)
        if not game_name:
            self._module_game_launch_owned = None
            return True
        if ac().ProcessSupervisor.find_process_snapshot(game_name, exact_name=True) is not None:
            # 用户自己的实例：收尾一律不动（见 _settle_leftover_game_window）
            self._module_game_launch_owned = False
            self.logger.info("[%s] 游戏已在运行，模块任务直接接管", game_display)
            return True
        if config.get("script_starts_game"):
            # 由脚本自己拉：拉起方不是 GameAuto，归属未知 → 收尾退回最小化
            self._module_game_launch_owned = None
            self.logger.info(
                "[%s] 游戏未运行；script_starts_game=true，交由脚本的启动前置任务"
                "（ok-hna AutoStartGameTask/LauncherTask）经启动器拉起", game_display)
            return True
        launcher = str(config.get("launcher") or "").strip()
        if not launcher:
            self.logger.error(
                "[%s] 模块任务需要先启动游戏，但应用配置没有 launcher 路径", game_display)
            return False
        self.logger.info(
            "[%s] 模块模式先启动游戏: %s（runner 在任务开始前等首帧，不能交给脚本自己拉）",
            game_display, launcher)
        if ac().clear_motw_marker(launcher):
            self.logger.info("[启动] 已清除 launcher 的 MOTW 标记: %s", launcher)
        if not self._start_launcher(
            launcher, config.get("launcher_params") or [], os.path.dirname(launcher), "游戏"
        ):
            return False
        launch_timeout = int(float(config.get("timeouts", {}).get("launch", 300) or 300))
        ready = self._wait_game_window_ready(
            config, game_display, timeout=launch_timeout)
        if ready is not True:
            self.logger.error(
                "[%s] 游戏窗口未就绪（%s），模块任务不启动，避免 runner 空等首帧卡死",
                game_display, "用户停止" if ready is False else "超时",
            )
            return False
        # 客户端是本轮由 GameAuto 拉起的 → 记下归属，收尾按「一条龙打完就关」处理
        self._module_game_launch_owned = True
        self.logger.info(
            "[%s] 游戏客户端由 GameAuto 本轮拉起，收尾按本轮归属处理（关闭而非留前台）",
            game_display)
        return True

    def _start_module_session(
        self,
        config: dict,
        game_display: str,
        launch_started_at: Optional[float] = None,
    ) -> Tuple[bool, Optional[int]]:
        """启动常驻 headless ok-script runner，并异步执行模块任务。

        ok-ww 跑 DailyTask，ok-hna 跑 DailyActivityTask（含启动/日常/福利）；
        只有 app_config 的 module_mode.enabled=true 时才会走到这里。runner
        独立进程运行，game_auto 继续负责看门狗、停止键和进程收尾。
        """
        from ..okww_module_session import OkwwModuleSession

        self._cleanup_stale_module_runners()
        module_cfg = self._module_mode_config(config)
        task_name = str(module_cfg.get("task") or "DailyTask")
        script_label = str(config.get("script_name") or "module")
        self._module_display = f"{game_display}({script_label})"
        if bool(module_cfg.get("require_admin")) and not self._is_admin_process():
            self.logger.error(
                "[%s] 需要管理员权限（游戏以管理员运行，ok-hna 的 Pynput 输入需要同级完整性）；"
                "请用管理员启动 GameAuto 后再跑",
                self._module_display,
            )
            return False, None
        timeout = float(
            module_cfg.get("timeout")
            or config.get("timeouts", {}).get("monitor", 1800)
            or 1800
        )
        close_game = bool(module_cfg.get("close_game", True))
        bootstrap_task, bootstrap_timeout = self._module_bootstrap(module_cfg)

        self._module_game_launch_owned = None
        if not self._ensure_game_running_for_module(config, game_display):
            return False, None

        session = None
        try:
            session = OkwwModuleSession.from_app_config(
                config, event_callback=self._on_module_event
            )
            session.start(stop_check=self._task_abort_requested)
        except Exception as exc:  # noqa: BLE001
            self.logger.error(
                "[%s] 模块 runner 启动失败: %s", self._module_display, exc, exc_info=True
            )
            if session is not None:
                try:
                    self.logger.error("[%s] runner 日志尾部:\n%s", self._module_display, session.log_tail(30))  # noqa: TRY400 - 记录 runner 日志尾部，不是异常堆栈
                except Exception as exc:  # noqa: BLE001 - 取证失败不能覆盖真正的启动错误
                    # 读日志尾部只是附加证据，失败（文件被删/编码坏）不该让上面那条
                    # "启动失败" 变成另一条无关异常。
                    self.logger.debug("[%s] runner 日志尾部读取失败: %s", self._module_display, exc)
                try:
                    session.stop()
                except Exception as exc:  # noqa: BLE001 - 启动失败后的清理兜底
                    self.logger.debug("[%s] 启动失败后停止 runner 会话失败: %s", self._module_display, exc)
            return False, None

        self._module_session = session
        self._module_task_result = None
        # 配置写守卫（2026-12-27）：模块 runner 就是 ok-ww / ok-hna / ok-sp 的脚本本体
        try:
            script_activity.track_process(
                getattr(self._run(), "app_name", ""),
                ProcessSupervisor.snapshot_pid(session.pid),
            )
        except Exception as exc:  # noqa: BLE001 - 守卫登记失败不能拖垮模块任务
            self.logger.debug("[%s] 登记模块 runner 进程失败（不影响任务）: %s", self._module_display, exc)
        self.logger.info(
            "[%s] 模块 runner 已启动 (PID=%s, task=%s, timeout=%ss, close_game=%s, bootstrap=%s)",
            self._module_display,
            session.pid,
            task_name,
            timeout,
            close_game,
            f"{bootstrap_task}({int(bootstrap_timeout)}s)" if bootstrap_task else "无",
        )

        # 和旧链路一样，先切回游戏窗口，再给 runner 一点初始化时间。
        self._click_game_window_after_launch(
            config,
            game_display,
            click_reason="模块 runner 启动后切回游戏窗口",
        )
        initial_wait = max(0.0, float(config.get("initial_wait", 5) or 0))
        if initial_wait:
            deadline = ac().time.time() + initial_wait
            while ac().time.time() < deadline:
                if self._task_abort_requested():
                    self.logger.info("[%s] 模块 runner 初始化等待中收到停止请求", game_display)
                    try:
                        session.stop()
                    except Exception as exc:  # noqa: BLE001 - 收到停止请求后的清理兜底
                        self.logger.debug("[%s] 初始化等待中停止 runner 会话失败: %s", game_display, exc)
                    self._module_session = None
                    return False, None
                ac().time.sleep(min(0.5, max(0.0, deadline - ac().time.time())))

        target_run = self._run()
        thread = threading.Thread(
            target=self._run_module_task,
            args=(
                session,
                game_display,
                task_name,
                timeout,
                close_game,
                bootstrap_task,
                bootstrap_timeout,
            ),
            kwargs={"run": target_run},
            name="okww-module-task",
            daemon=True,
        )
        self._module_task_thread = thread
        thread.start()
        return True, session.pid

    def _run_module_task(
        self,
        session,
        game_display: str,
        task_name: str,
        timeout: float,
        close_game: bool,
        bootstrap_task: str = "",
        bootstrap_timeout: float = 0.0,
        *,
        run: Optional[TaskRun] = None,
    ) -> None:
        from ..okww_module_session import ModuleTaskResult

        started = ac().time.time()
        result = None
        if bootstrap_task:
            bootstrap_started = ac().time.time()
            bootstrap_budget = bootstrap_timeout or timeout
            self.logger.info(
                "[%s] 模块启动前置任务开始: %s（最多 %ss）",
                game_display,
                bootstrap_task,
                int(bootstrap_budget),
            )
            try:
                bootstrap = session.run_task(
                    bootstrap_task, timeout=bootstrap_budget, close_game=False
                )
            except Exception as exc:  # noqa: BLE001
                # 启动前置异常与主任务同口径：先留失败取证，再按失败收口。
                from ..evidence_guard import record_exception

                record_exception(
                    self.logger, game_display, f"模块启动前置任务 {bootstrap_task}", exc
                )
                self.logger.error(
                    "[%s] 模块启动前置任务异常: %s", game_display, exc, exc_info=True
                )
                result = ModuleTaskResult(
                    task=task_name,
                    success=False,
                    error=(
                        f"启动前置任务 {bootstrap_task} 异常: "
                        f"{type(exc).__name__}: {exc}"
                    ),
                    duration=ac().time.time() - started,
                )
            else:
                if not getattr(bootstrap, "success", False):
                    result = ModuleTaskResult(
                        task=task_name,
                        success=False,
                        stopped=bool(getattr(bootstrap, "stopped", False)),
                        error=(
                            f"启动前置任务 {bootstrap_task} 失败: "
                            f"{getattr(bootstrap, 'error', '') or '未知原因'}"
                        ),
                        duration=ac().time.time() - started,
                    )
                else:
                    self.logger.info(
                        "[%s] 模块启动前置任务完成: %s (%.1fs)，开始主任务 %s",
                        game_display,
                        bootstrap_task,
                        ac().time.time() - bootstrap_started,
                        task_name,
                    )
        if result is None:
            try:
                result = session.run_task(task_name, timeout=timeout, close_game=close_game)
            except Exception as exc:  # noqa: BLE001
                # 2026-12-13 通用取证口径：模块任务异常也要先留证，不能只落一行日志。
                from ..evidence_guard import record_exception

                record_exception(self.logger, game_display, f"模块任务 {task_name}", exc)
                result = ModuleTaskResult(
                    task=task_name,
                    success=False,
                    error=f"{type(exc).__name__}: {exc}",
                    duration=ac().time.time() - started,
                )
                self.logger.error("[%s] 模块任务异常: %s", game_display, exc, exc_info=True)
        # 写回启动本线程时的那个 TaskRun，防止超时放弃后卡住的旧线程覆盖下一个任务的结果
        if run is not None:
            run.module_task_result = result
        else:
            self._module_task_result = result
        if result.success:
            metrics = result.persona if isinstance(result.persona, dict) else {}
            extra = ""
            if metrics.get("jittered"):
                extra = (
                    f", 拟人抖动 {metrics.get('jittered', 0)} 次"
                    f"（峰值相位 {metrics.get('peak_debt_ms', 0)}ms）"
                )
            self.logger.info(
                "[%s] 模块任务成功: %s (%.1fs%s)",
                game_display,
                result.task,
                result.duration,
                extra,
            )
        else:
            self.logger.warning(
                "[%s] 模块任务失败: %s (%.1fs) %s",
                game_display,
                result.task,
                result.duration,
                result.error[:300],
            )

    def _wait_module_thread(self, timeout: float = 30.0) -> None:
        thread = self._module_task_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(timeout)))

    def _stop_module_session(self) -> None:
        session = self._module_session
        self._module_session = None
        if session is None:
            return
        try:
            session.stop()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("[模块] 停止模块 runner 失败: %s", exc)

    def shutdown_module_runtime(self) -> None:
        """退出时显式回收 ok-ww 常驻 module runner（2026-11-16 退出漏杀实锤）。

        runner 设计为常驻等待重连，控制端（GUI）退出后它不会自杀——退出钩子
        只置 stop_current_task 的话，空闲 runner 会变成无窗口的后台 python
        一直挂着（内存百 MB 级），被中断会话的启动器也可能一起残留。
        这里显式：①停当前会话（shutdown 请求 + 进程树回收）；②扫杀历史
        异常退出留下的孤儿 runner。quit 路径，任何异常都只记日志不抛。
        """
        try:
            self._stop_module_session()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("[模块] 退出回收 module 会话异常: %s", exc)
        try:
            self._cleanup_stale_module_runners()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("[模块] 退出清理残留 runner 异常: %s", exc)

    def _monitor_module_task(
        self,
        app_name: str,
        config: dict,
        script_pid: Optional[int],
        *,
        launch_started_at: Optional[float] = None,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> Tuple[bool, int, str]:
        """等待模块任务结束；失败/超时/用户停止都做完整收尾。"""
        runtime_processes = runtime_processes if runtime_processes is not None else {}
        game_display = ac().get_app_display_name(app_name)
        module_cfg = self._module_mode_config(config)
        timeout = float(
            module_cfg.get("timeout")
            or config.get("timeouts", {}).get("monitor", 1800)
            or 1800
        )
        close_game = bool(module_cfg.get("close_game", True))
        bootstrap_task, bootstrap_timeout = self._module_bootstrap(module_cfg)
        if bootstrap_task:
            # 模块等待总预算 = 启动前置 + 主任务；否则前置还没跑完就被判超时强杀。
            timeout += bootstrap_timeout
        start = ac().time.time()

        game_name = self._configured_game_process_name(config)
        if game_name:
            snapshot = ac().ProcessSupervisor.find_process_snapshot(game_name, exact_name=True)
            if snapshot is not None:
                runtime_processes["game"] = snapshot
                # 归属：True=本轮 GameAuto 拉起 / False=用户自己开着的 / None=未知。
                # 收尾 _settle_leftover_game_window 据此决定关闭还是不动。
                runtime_processes["game_owned"] = getattr(
                    self, "_module_game_launch_owned", None
                )
                self._log_detected_process("游戏进程", snapshot, source="模块任务")
            elif config.get("script_starts_game"):
                self.logger.info(
                    "[%s] 游戏进程尚不存在（script_starts_game=true，由脚本启动任务拉起）: %s",
                    game_display,
                    game_name,
                )
            else:
                self.logger.error(
                    "[%s] 模块任务开始前未找到游戏进程: %s",
                    game_display,
                    game_name,
                )

        while True:
            duration = int(ac().time.time() - start)
            if self._task_abort_requested():
                self.logger.info("[%s] 收到停止请求，结束模块任务", game_display)
                session = self._module_session
                if session is not None:
                    try:
                        session.stop_task()
                    except Exception as exc:
                        self.logger.warning("[%s] 停止模块任务失败: %s", game_display, exc)
                self._wait_module_thread(30)
                self._stop_module_session()
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=close_game,
                    runtime_processes=runtime_processes,
                )
                return False, duration, "user_stop"

            thread = self._module_task_thread
            if thread is None or not thread.is_alive():
                result = self._module_task_result
                if result is None:
                    self.logger.error("[%s] 模块任务线程结束但没有结果", game_display)
                    self._stop_module_session()
                    self._kill_related_processes(
                        config,
                        script_pid,
                        include_game=close_game,
                        runtime_processes=runtime_processes,
                    )
                    return False, duration, "module_error"

                success = bool(result.success) and not result.stopped
                end_reason = "module_done" if success else (
                    "user_stop" if result.stopped else "module_error"
                )
                self.logger.info(
                    "[%s] 模块任务收尾: success=%s reason=%s duration=%.1fs",
                    game_display,
                    success,
                    end_reason,
                    result.duration or duration,
                )
                self._stop_module_session()
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=close_game,
                    runtime_processes=runtime_processes,
                )
                return success, int(result.duration or duration), end_reason

            session = self._module_session
            if session is not None and not session.is_alive():
                self.logger.error(
                    "[%s] 模块 runner 意外退出，提前结束任务\n%s",
                    game_display,
                    session.log_tail(30),
                )
                self._stop_module_session()
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=close_game,
                    runtime_processes=runtime_processes,
                )
                return False, duration, "module_crashed"

            if duration >= timeout:
                self.logger.warning(
                    "[%s] 模块任务超时 (%ss)，强制停止", game_display, int(timeout)
                )
                if session is not None:
                    try:
                        session.stop_task()
                    except Exception as exc:  # noqa: BLE001 - 超时后仍要继续强杀收尾
                        # 停任务请求失败不影响下面 _stop_module_session 的强杀；
                        # 但要留痕，否则「超时了但任务还活着」查不出是这步没生效。
                        self.logger.debug("[%s] 超时后停止任务请求失败: %s", game_display, exc)
                self._wait_module_thread(30)
                self._stop_module_session()
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=close_game,
                    runtime_processes=runtime_processes,
                )
                return False, duration, "timeout"

            self._heartbeat.beat()
            ac().time.sleep(1)

