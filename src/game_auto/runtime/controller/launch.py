"""有界启动器拉起、MOTW 清理、前置流程与启动配置选择 Mixin。"""

from __future__ import annotations

import ctypes
import os
import subprocess
import threading
from typing import Dict, List, Optional, Tuple

from ._deps import ac

def clear_motw_marker(path: str) -> bool:
    """清除单个文件的 MOTW（Mark of the Web）Zone.Identifier 备用数据流。

    Windows 给从网络下载的文件打上 Zone.Identifier ADS；ShellExecuteW 拉起这类
    可执行文件时弹「打开文件 - 安全警告」，必须有人点「运行」才继续。无人值守
    的一条龙里没人点，ShellExecuteW 会一直阻塞——2026-11-16 鸣潮实测挂 2351 秒
    后返回 SE_ERR_ACCESS_DENIED(5)，整批被拖垮。gameauto 本身是管理员进程，
    删这个 ADS 不需要额外提权，启动前顺手清掉即可。

    只处理传入的目标文件：pyappify 壳内部再拉起的 pythonw 不经过 ShellExecuteW、
    不会弹这个窗，没必要递归改整个第三方脚本目录（避免动到用户数据）。

    Args:
        path: 待启动文件（exe/bat/cmd/py）的完整路径。

    Returns:
        bool: 确实删掉了一个 Zone.Identifier 返回 True；本来就没有、路径不存在、
        或非 Windows 返回 False。异常一律吞掉——这是兜底加固，失败必须继续走
        原启动链路，绝不能因为清标记失败就阻断任务。
    """
    if not path or os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.kernel32.DeleteFileW(f"{path}:Zone.Identifier"))
    except Exception:
        # 清 MOTW 基础设施失败不能写日志（可能正是日志通道出问题），静默降级
        return False


# 启动调用超时（2026-11-26 实跑事故）：启动调用本身可能被系统级弹窗卡死，
# 一旦卡住不只是这一个游戏失败——整个批次都停在这一行里。11-26 无限暖暖
# 的 run_one_dragon.bat 走 ShellExecuteW 挂了 3 小时 05 分才返回 5（拒绝访问），
# 期间后续白荆/薅羊毛/CJ 与 10:01 的定时任务一个都没跑。
# 现在：.bat/.cmd 改走 cmd /c 直连 CreateProcess（不经 shell 关联，没弹窗），
# 且所有启动调用统一套有界等待，超时按「启动失败」收口、后续任务继续。
LAUNCH_CALL_TIMEOUT_SEC = 60.0

# 直接 CreateProcess 拉 cmd/python 时单独开窗：原先 ShellExecuteW 会给第三方
# 脚本弹一个控制台窗口（用户靠它看脚本输出），GUI 进程（pythonw）派生控制台
# 程序时窗口归属不稳定，显式开新控制台保持原观感。
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)


def _build_launcher_command(
    launcher: str, params: List[str], hidden: bool = False
) -> Tuple[str, List[str], int]:
    """把配置里的启动器规整成 (kind, argv, creationflags)。

    kind:
      - "process"：argv 直接交给 ac().subprocess.Popen（.exe / .bat / .cmd / .py）；
      - "shell"：只有 .lnk、网址等确实需要 shell 关联的目标才回退 ShellExecuteW。

    .bat/.cmd 必须经 cmd /c：CreateProcess 不能直接执行批处理；而让批处理走
    ShellExecuteW 就等于把启动权交回 shell 关联——附件管理器/提权弹窗一出现
    就会无限期阻塞（见 LAUNCH_CALL_TIMEOUT_SEC 的事故记录）。cmd /c 不经过
    附件管理器，没有这个对话框。

    Args:
        launcher: 启动器完整路径（.exe/.bat/.cmd/.py，或 .lnk/网址）。
        params: 传给启动器的参数列表（保持顺序）。
        hidden: True 时不开控制台窗口（special 启动器语义，旧行为是 CREATE_NO_WINDOW）。

    Returns:
        (kind, argv, creationflags)；kind=="shell" 时 argv 为空、调用方改用
        ShellExecuteW 并自行判断返回码。
    """
    if isinstance(params, str):
        params = [params]
    name = os.path.basename(str(launcher or "")).lower()
    args = [str(p) for p in (params or [])]
    flags = subprocess.CREATE_NO_WINDOW if hidden else CREATE_NEW_CONSOLE
    if name.endswith((".bat", ".cmd")):
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        return "process", [comspec, "/c", str(launcher), *args], flags
    if name.endswith(".py"):
        import sys as _sys
        return "process", [str(_sys.executable), str(launcher), *args], flags
    if name.endswith(".exe"):
        return "process", [str(launcher), *args], (subprocess.CREATE_NO_WINDOW if hidden else 0)
    # .lnk / 网址 / 无扩展名：只能交给 shell 关联（仍然套超时，不许阻塞任务线程）
    return "shell", [], 0


def _call_with_timeout(fn, timeout: float) -> Tuple[bool, object, Optional[BaseException]]:
    """在旁路 daemon 线程里执行可能永久阻塞的调用，最多等 timeout 秒。

    Win32 的 ShellExecuteW / CreateProcess 都可能因为系统弹窗、被挂起的会话
    长时间不返回；这类调用绝不能跑在任务线程上，否则一个调用就拖死整批任务。
    超时后本函数立刻返回，调用线程留在后台（daemon，不拖住进程退出），
    迟到的返回值由调用方丢弃并记日志。

    Returns:
        (finished, value, error)：finished=False 表示超时；否则 value 是 fn 的
        返回值、error 是它抛出的异常（二选一）。
    """
    box: Dict[str, object] = {}
    done = threading.Event()

    def _runner():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - 由调用方按启动失败收口
            box["error"] = exc
        finally:
            done.set()

    threading.Thread(target=_runner, name="launch-call", daemon=True).start()
    finished = done.wait(max(0.1, float(timeout or 0.1)))
    return finished, box.get("value"), box.get("error")


def _shell_execute(launcher: str, param_str: str, exe_dir: str) -> int:
    """ShellExecuteW 薄封装（测试可打桩；返回码语义同 Win32，<=32 即失败）。"""
    return int(
        ctypes.windll.shell32.ShellExecuteW(None, "open", launcher, param_str, exe_dir, 1)
    )



class LaunchMixin:
    """负责拉起启动器/前置流程/等待初始化，不管监控循环与结算。"""

    def _run_prelaunch_flow(self, config: dict, game_display: str) -> Tuple[bool, str]:
        flow_key = config.get("prelaunch_flow")
        if not flow_key:
            return True, ""

        self.logger.info('[%s] 执行前置启动流程: %s', game_display, flow_key)
        try:
            ok, msg = ac().run_flow(self.logger, flow_key, stop_check=self._task_abort_requested)
        except Exception as exc:  # noqa: BLE001 - 留证后原样抛，任务级照旧收口
            # 2026-12-13 通用取证口径：异常退出必须先留证；此处窗口通常还活着。
            from ..evidence_guard import record_exception

            record_exception(self.logger, flow_key, f"前置流程 {flow_key}", exc)
            raise
        if ok:
            self.logger.info('[%s] 前置启动流程完成: %s', game_display, msg)
        else:
            self.logger.error('[%s] 前置启动流程失败: %s', game_display, msg)
        return ok, msg


    def _interruptible_initial_wait(self, seconds: float) -> None:
        """启动后的初始化等待：分片睡眠、每片查停止标志并打心跳。

        initial_wait 默认 20s，旧实现裸 time.sleep——用户点停止最长多等
        20s+，且整段不打心跳（2026-11-09 审计 P2）。
        """
        remaining = max(0.0, float(seconds))
        while remaining > 0:
            if self._task_abort_requested():
                self.logger.info("[启动] 初始化等待期间收到停止请求，提前结束等待")
                return
            self._watchdog_beat()
            ac().time.sleep(min(0.5, remaining))
            remaining -= 0.5

    def _start_launcher(
        self,
        launcher: str,
        params: List[str],
        exe_dir: str,
        script_type: str = "",
        hidden: bool = False,
    ) -> bool:
        """拉起启动器本体，返回是否启动成功。

        两条通道：subprocess.Popen（.exe/.bat/.cmd/.py，走 CreateProcess）和
        ShellExecuteW（.lnk/网址）。两者都放进 _call_with_timeout 等结果——
        Win32 启动调用被系统弹窗挂住时既不抛异常也不返回，只能靠旁路线程 +
        超时收口，否则任务线程会一直钉在这一行（11-26 无限暖暖 3 小时实锤）。

        超时返回 False：调用方按本任务启动失败处理，批次继续跑后面的游戏。
        旁路线程留在后台（daemon），万一它后来真拉起了程序，只影响这一个游戏，
        不会再把整批拖住。
        """
        if isinstance(params, str):  # 配置里个别旧条目把参数写成整串
            params = [params]
        params = [str(p) for p in (params or [])]
        # 每次调用先清：拿不到 PID 的通道（ShellExecuteW）/ 失败的调用不能沿用上一次的值
        self._last_launch_pid = None
        kind, argv, creationflags = ac()._build_launcher_command(launcher, params, hidden)
        timeout = float(ac().LAUNCH_CALL_TIMEOUT_SEC)
        if kind == "shell":
            param_str = " ".join(f'"{p}"' if " " in p else p for p in params) if params else ""

            def call():
                return ac()._shell_execute(str(launcher), param_str, exe_dir)
        else:

            def call():
                return ac().subprocess.Popen(
                    argv, cwd=exe_dir, close_fds=True, creationflags=creationflags
                )

        finished, value, error = ac()._call_with_timeout(call, timeout)
        if not finished:
            # 超时：不再等这个调用。给出可执行的排障提示（弹窗/提权框/会话被挂起）。
            self.logger.error(
                "[启动] %s 启动调用 %.0f 秒未返回（疑似系统安全警告/提权弹窗挂住），"
                "按启动失败处理并继续后续任务",
                script_type or "启动器",
                timeout,
            )
            self.logger.error("[启动] 卡住的启动器: %s", launcher)
            return False
        if error is not None:
            self.logger.error('启动进程失败: %s', error)
            return False
        if kind == "shell":
            if int(value or 0) <= 32:
                self.logger.error('ShellExecuteW 失败 (错误码: %s)', value)
                return False
            self.logger.info('程序通过 ShellExecuteW 启动成功 (工作目录: %s)', exe_dir)
            return True
        self.logger.info(
            '程序通过 CreateProcess 启动成功 (PID=%s, 工作目录: %s)', getattr(value, 'pid', '?'), exe_dir
        )
        created_pid = getattr(value, "pid", None)
        self._last_launch_pid = created_pid if isinstance(created_pid, int) and created_pid > 0 else None
        return True

    def _launch_normal(
        self,
        config: dict,
        script_type: str,
        *,
        launch_started_at: Optional[float] = None,
        game_display: str = "",
    ) -> Tuple[bool, Optional[int]]:
        if self._module_mode_active(config):
            return self._start_module_session(config, game_display, launch_started_at)
        script_pid = None
        try:
            start_time = float(launch_started_at or ac().time.time())
            if "launcher_options" in config:
                launcher = config.get("launcher", config["launcher_options"][0]["launcher"])
                params = config.get("launcher_params", config["launcher_options"][0]["launcher_params"])
            else:
                launcher = config["launcher"]
                params = config.get("launcher_params", [])

            self.logger.debug('启动程序: %s %s (类型: %s)', launcher, params, script_type)

            # 启动前摘掉 MOTW：带 Zone.Identifier 的可执行文件经 ShellExecuteW
            # 拉起时会弹「打开文件 - 安全警告」，无人值守没人点「运行」就一直
            # 阻塞（11-16 鸣潮挂 39 分钟后返回 5 的根因）。管理员进程删 ADS
            # 无需提权；失败不阻断启动，原链路照走。
            if ac().clear_motw_marker(launcher):
                self.logger.info('[启动] 已清除 launcher 的 MOTW 标记: %s', launcher)

            exe_dir = os.path.dirname(launcher)
            self.logger.debug('启动工作目录: %s', exe_dir)

            # 启动器一律有界拉起（见 _start_launcher）：.exe 走 CreateProcess，
            # .bat/.cmd 走 cmd /c（不再经 ShellExecuteW 的 shell 关联），
            # .lnk/网址才回退 ShellExecuteW。任何一个调用超过
            # ac().LAUNCH_CALL_TIMEOUT_SEC 就按启动失败收口，批次继续往后跑。
            if not self._start_launcher(launcher, params or [], exe_dir, script_type):
                return False, None

            launcher_name = os.path.basename(launcher)
            launcher_stem = os.path.splitext(launcher_name)[0]
            is_script_file = launcher_name.lower().endswith((".bat", ".cmd", ".py"))
            # cleanup_by_pid_only：本轮进程只认自己刚拉起的那个 PID（CreateProcess
            # 返回值），不走下面的按名发现——通用名靠不住：launcher.exe 是子串匹配，
            # 会命中同时在跑的别的游戏启动器（蓝原 launcher.exe / WuwaLauncher.exe），
            # 把人家记成本任务的脚本 PID，收尾连坐杀整棵树。拿不到 PID（.lnk 走
            # ShellExecuteW）就不猜：宁可不杀，也不认错。
            by_pid_only = self._cleanup_by_pid_only(config)
            if by_pid_only:
                launched_pid = getattr(self, "_last_launch_pid", None)
                if launched_pid is None:
                    self.logger.warning(
                        "启动器未经 CreateProcess 拉起，拿不到 PID；cleanup_by_pid_only "
                        "不按名认领进程，收尾只处理游戏进程"
                    )
                else:
                    script_pid = launched_pid
                    snapshot = ac().ProcessSupervisor.snapshot_pid(launched_pid)
                    if snapshot is not None:
                        self.logger.info(
                            '脚本进程启动成功（本轮拉起的 PID）: %s', ac().ProcessSupervisor.describe_process(snapshot)
                        )
                    else:
                        self.logger.info('脚本进程启动成功 PID: %s（拉起后已退出）', script_pid)
            while not by_pid_only and ac().time.time() - start_time < 10:
                if self._task_abort_requested():
                    # 用户停止：不再空等进程发现窗口（最多 10s+20s initial_wait），
                    # 脚本已拉起的收尾交给调用方的既有停止链路
                    self.logger.info("[启动] 等待脚本进程期间收到停止请求，提前结束启动等待")
                    break
                if is_script_file:
                    # 仅接受 launch 之后新出现、且命令行含启动器名的 cmd/python——
                    # 旧口径裸抓 cmd.exe/python.exe 只按创建时间过滤，用户此刻
                    # 恰好新开任意终端会被当脚本 PID 记下、收尾连坐杀整棵子树
                    # （2026-11-09 审计 P2）
                    proc = self._find_script_wrapper_process(launcher_stem, start_time)
                    if proc is not None:
                        script_pid = proc.pid
                        snapshot = ac().ProcessSupervisor.snapshot_pid(script_pid)
                        if snapshot is not None:
                            self.logger.info(
                                '脚本子进程启动成功 (类型: %s): %s', script_type, ac().ProcessSupervisor.describe_process(snapshot)
                            )
                        else:
                            self.logger.info('脚本子进程启动成功 PID: %s (类型: %s)', script_pid, script_type)
                        break
                else:
                    if proc := ac().ProcessSupervisor.find_process(launcher_name):
                        script_pid = proc.pid
                        snapshot = ac().ProcessSupervisor.snapshot_process(proc)
                        if snapshot is not None:
                            self.logger.info('脚本进程启动成功: %s', ac().ProcessSupervisor.describe_process(snapshot))
                        else:
                            self.logger.info('脚本进程启动成功 PID: %s', script_pid)
                        break
                ac().time.sleep(0.5)
            if not script_pid and not by_pid_only:
                self.logger.warning("未找到精确脚本进程 PID，将继续但终止时使用通用匹配")

            if config.get("post_launch_click_before_wait") and game_display:
                early_delay = max(0.2, float(config.get("post_launch_click_initial_delay_sec", 1.5) or 1.5))
                self.logger.info('[%s] 脚本刚启动，%.1f 秒后提前切回游戏窗口', game_display, early_delay)
                ac().time.sleep(early_delay)
                self._click_game_window_after_launch(
                    config,
                    game_display,
                    click_reason="脚本刚启动，提前尝试点回游戏窗口",
                )

            initial_wait = config.get("initial_wait", 20)
            self.logger.debug('程序已启动，等待 %s 秒初始化', initial_wait)
            self._interruptible_initial_wait(float(initial_wait))
            return True, script_pid
        except Exception as e:
            self.logger.error('启动失败: %s', str(e), exc_info=ac().DEBUG_MODE)  # noqa: TRY400 - 仅调试模式才带堆栈，保持原口径
            return False, None


    def _launch_special(self, config: dict) -> Tuple[bool, Optional[int]]:
        """special 类型启动器：与 _launch_normal 共用 _start_launcher 的有界启动。

        2026-11-18 修可移植性：旧实现 `ac().subprocess.Popen(f'cmd /c start "" "{path}"',
        shell=True)` 把路径裸插进 cmd 命令行——路径里的 `&`、`^` 等 cmd 元字符
        （Windows 目录名合法！）会被 shell 解释成命令拼接/转义，轻则启动失败、
        重则注入执行。现在走列表参数的 CreateProcess（不经 shell、无元字符
        问题，且与 11-16 的 MOTW 教训对齐：CreateProcess 不经过附件管理器），
        .lnk 等必须 shell 关联的目标才回退 ShellExecuteW。

        2026-11-26 起同一套有界等待：启动调用被系统弹窗挂住时按启动失败收口，
        不再把任务线程和整批任务一起钉死。special 启动器要保持「不起控制台」
        的旧观感，hidden=True。
        """
        launcher = config["launcher"]
        params = config.get("launcher_params", []) or []
        try:
            self.logger.debug('启动特殊程序: %s %s', launcher, params)
            if ac().clear_motw_marker(launcher):
                self.logger.info('[启动] 已清除特殊程序的 MOTW 标记: %s', launcher)
            exe_dir = os.path.dirname(launcher)
            if not self._start_launcher(
                launcher, list(params), exe_dir, "特殊程序", hidden=True
            ):
                return False, None
        except Exception as e:
            self.logger.error('特殊程序启动失败: %s', str(e), exc_info=ac().DEBUG_MODE)  # noqa: TRY400 - 仅调试模式才带堆栈，保持原口径
            return False, None
        start_time = ac().time.time()
        timeout = config['timeouts']['launch']

        while ac().time.time() - start_time < timeout:
            if pid := ac().WindowDetector.find_window_process(config["launcher_profile"]["window_title"]):
                self.logger.info('窗口检测成功 PID: %s', pid)
                return True, pid
            for pattern in config["launcher_profile"]["process_patterns"]:
                if proc := ac().ProcessSupervisor.find_process(pattern["name"], pattern.get("cmdline")):
                    self.logger.info('进程匹配成功 PID: %s', proc.pid)
                    return True, proc.pid

            elapsed = int(ac().time.time() - start_time)
            remaining = timeout - elapsed
            self.logger.debug('等待目标程序启动... (已等待: %ss, 剩余: %ss)', elapsed, remaining)
            ac().time.sleep(ac().CHECK_INTERVAL)

            if self._task_abort_requested():
                self.logger.info("检测到终止请求，停止启动过程")
                return False, None
        self.logger.warning('未检测到目标窗口或进程 (等待超时: %s秒)', timeout)
        return False, None


    @staticmethod
    def _select_launch_config(
        config: dict,
        script_choice: Optional[str],
    ) -> Tuple[Optional[dict], str, Optional[str]]:
        """挑出本次启动实际使用的配置，返回 (launch_config, script_type, script_choice)。

        - 没配 launcher_options：原样返回 (config, type, script_choice)。
        - 配了 launcher_options：用选中的选项覆盖 launcher / launcher_params（选项带
          script_process_name 时一并覆盖）合成一份临时配置，不改原 config。
          script_choice 为空时默认取第一项——生效值随返回值带回，后面的快照登记与
          _monitor_game 认的是它，调用方必须接住。
        - launcher_options 里找不到时再查 periodic_launch_options：调度层专用方案
          （如终末地战争回响 / 物资调度全买）不进 GUI「启动方式」下拉，只能由周期流程点名。
          这类方案跑的是 ok-ef `-t <Task> -e` 单任务，不产日常报告、只落
          `...Result:SUCCESS/FAIL` 结果标记，所以合成配置打 `_periodic_direct=True`：
          `_monitor_game` 据此跳过日常报告门控（2026-12-27），结果由调度层按标记复核。
        - 两处都对不上：返回 (None, "", script_choice)，由调用方记日志并收口。
        """
        script_type = config.get("type", "normal")
        if "launcher_options" not in config:
            return config, script_type, script_choice
        if not script_choice:
            script_choice = config["launcher_options"][0]["name"]
        script_config = next((opt for opt in config["launcher_options"] if opt["name"] == script_choice), None)
        from_periodic = False
        if not script_config:
            script_config = next(
                (opt for opt in config.get("periodic_launch_options") or []
                 if isinstance(opt, dict) and opt.get("name") == script_choice),
                None,
            )
            from_periodic = script_config is not None
        if not script_config:
            return None, "", script_choice
        launch_config = {**config, "launcher": script_config["launcher"], "launcher_params": script_config["launcher_params"]}
        if "script_process_name" in script_config:
            launch_config["script_process_name"] = script_config["script_process_name"]
        if from_periodic:
            launch_config["_periodic_direct"] = True
        return launch_config, script_config["type"], script_choice

