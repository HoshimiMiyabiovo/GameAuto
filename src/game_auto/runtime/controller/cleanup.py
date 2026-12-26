"""残留清理、进程树强杀、游戏收尾（关/最小化）与启动器扫尾 Mixin。"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from ..process_supervisor import ProcessSnapshot
from ._deps import ac


class CleanupMixin:
    """所有清理/关闭/强杀逻辑集中在此，遵循 pid-only 与归属三态口径。"""

    @staticmethod
    def _cleanup_by_pid_only(config: dict) -> bool:
        """该游戏的收尾是否只按 PID 清理（app 配置 cleanup_by_pid_only，默认关）。

        打开后，凡是由 launcher / script_process_name 文件名**推导**出来的按名杀
        一律不做（收尾的启动器主进程与脚本名兜底、启动前预清理、收尾轮询扫杀的
        候选名），只杀本轮亲手拉起且身份核对得上的 PID 及其子树。给启动器文件名
        是通用名的游戏用（白银之城 / 逆水寒的根 stub 都叫 Launcher.exe，按名杀
        会连坐蓝原、鸣潮的启动器）。显式点名的 cleanup_processes /
        cleanup_cmd_patterns / close_launcher_processes 与"游戏目录内"的窗口兜底
        不受影响——那是明确点名或本游戏安装目录的范围，仍是漏杀时的补刀口。
        """
        return bool((config or {}).get("cleanup_by_pid_only", False))

    @staticmethod
    def _is_owned_pid_alive(pid: Optional[int], snapshot: Optional[ProcessSnapshot]) -> bool:
        """cleanup_by_pid_only 的身份核对：PID 仍是启动时登记的那个进程才返回 True。

        只凭 PID 不够——stub 型启动器（根 Launcher.exe 拉起真启动器后秒退）的任务
        能跑半小时，期间系统可能把 PID 回收分给别的程序，收尾照 PID 杀就是误杀。
        所以三样都要对上：PID 存活、创建时间与登记值一致（留 2 秒容差：创建时间
        基于系统时钟，任务期间 NTP / 手动校时会让两次读取有少量偏差）、进程名
        一致。登记快照缺失同样不认：宁可不杀，也不认错。
        """
        if pid is None or snapshot is None or snapshot.pid != pid or not snapshot.create_time:
            return False
        try:
            proc = ac().psutil.Process(pid)
            if not proc.is_running() or proc.status() == ac().psutil.STATUS_ZOMBIE:
                return False
            if abs(float(proc.create_time()) - float(snapshot.create_time)) > 2.0:
                return False
            return (proc.name() or "").strip().lower() == (snapshot.name or "").strip().lower()
        except (ac().psutil.NoSuchProcess, ac().psutil.AccessDenied, ac().psutil.ZombieProcess):
            return False

    def _kill_processes_by_name(
        self,
        process_name: str,
        reason: str,
        *,
        exact_name: bool = True,
        skip_pids: Optional[set] = None,
        cmd_pattern: Optional[str] = None,
    ):
        if not process_name:
            return

        skip_pids = skip_pids or set()
        matched = ac().ProcessSupervisor.find_processes(process_name, cmd_pattern, exact_name=exact_name)
        if not matched:
            return

        for proc in matched:
            if proc.pid in skip_pids:
                continue
            try:
                proc_name = proc.name()
            except ac().psutil.NoSuchProcess:
                continue
            self.logger.info('%s: %s (PID: %s)', reason, proc_name, proc.pid)
            ac().ProcessSupervisor.safe_kill_process(proc.pid)

    def _script_install_roots(self, config: dict, script_choice: Optional[str] = None) -> List[str]:
        """收集脚本安装目录，用于启动前清掉包装器/子进程残留。"""
        exes: List[str] = []
        discovery = config.get("_discovery") if isinstance(config.get("_discovery"), dict) else {}
        for value in (
            config.get("script_exe_path"),
            config.get("launcher"),
            discovery.get("script_exe_path"),
            discovery.get("launcher"),
        ):
            if value:
                exes.append(str(value))
        for option in config.get("launcher_options") or []:
            if not isinstance(option, dict):
                continue
            if script_choice and option.get("name") != script_choice:
                continue
            for key in ("launcher", "script_exe_path"):
                if option.get(key):
                    exes.append(str(option[key]))

        roots: List[str] = []
        for exe in exes:
            path = ac().os.path.abspath(exe)
            root = path if ac().os.path.isdir(path) else ac().os.path.dirname(path)
            # 防御：拒绝盘符根/过短路径，避免把整个盘当安装目录清
            if not root or len(Path(root).parts) < 2:
                continue
            if root not in roots:
                roots.append(root)
        return roots

    def _kill_processes_under_roots(
        self,
        roots: List[str],
        reason: str,
        *,
        skip_pids: Optional[set] = None,
    ) -> List[int]:
        """终止可执行文件位于指定安装目录下的进程（含 pythonw 等子进程）。"""
        if not roots:
            return []
        skip_pids = set(skip_pids or ())
        norm_roots = []
        for root in roots:
            try:
                norm_roots.append(ac().os.path.normcase(ac().os.path.abspath(root)).rstrip("\\") + "\\")
            except OSError:
                continue
        if not norm_roots:
            return []

        killed: List[int] = []
        for proc in ac().psutil.process_iter(["pid", "name", "exe"]):
            try:
                info = proc.info or {}
                pid = info.get("pid")
                exe = str(info.get("exe") or "")
                if not pid or pid in skip_pids or not exe:
                    continue
                norm_exe = ac().os.path.normcase(ac().os.path.abspath(exe))
                if not any(norm_exe.startswith(root) for root in norm_roots):
                    continue
            except (ac().psutil.Error, OSError):
                continue
            self.logger.info('%s: %s (PID: %s, %s)', reason, info.get('name'), pid, exe)
            ac().ProcessSupervisor.safe_kill_process(pid)
            killed.append(pid)
            skip_pids.add(pid)
        return killed

    def _cleanup_stale_script_before_launch(
        self,
        config: dict,
        game_display: str,
        script_choice: Optional[str] = None,
    ):
        """所有脚本任务启动前统一清一次：进程名 + 启动器 + 安装目录内残留。"""
        skip_pids = {ac().os.getpid()}
        try:
            for parent in ac().psutil.Process(ac().os.getpid()).parents():
                skip_pids.add(parent.pid)
        except (ac().psutil.Error, OSError):
            pass

        script_process_name = str(config.get("script_process_name", "") or "").strip()
        if script_process_name and self._cleanup_by_pid_only(config):
            # 只按 PID 的游戏启动前没有"本轮进程"可认：script_process_name 多半是
            # 路径发现从 stub 型启动器回写的通用名（launcher.exe），按名清会扫到
            # 别的游戏正在跑的启动器。
            self.logger.info(
                '[%s] cleanup_by_pid_only：跳过按名清理脚本进程 %s', game_display, script_process_name
            )
        elif script_process_name and not self._is_wrapper_process_name(script_process_name):
            self._kill_processes_by_name(
                script_process_name,
                f"终止已有脚本进程: {script_process_name}",
                exact_name=True,
                skip_pids=skip_pids,
            )
        elif script_process_name:
            self.logger.warning(
                '[%s] 脚本进程 %s 为包装器进程，跳过按名清理以免误杀', game_display, script_process_name
            )

        # 启动器与附加清理清单（cleanup_processes / cleanup_cmd_patterns）
        self._kill_related_processes(config, None, include_game=False, include_script=False)

        roots = self._script_install_roots(config, script_choice)
        killed = self._kill_processes_under_roots(
            roots, f"[{game_display}] 终止脚本安装目录残留进程", skip_pids=skip_pids
        )
        self.logger.info(
            '[%s] 启动前清理完成: 安装目录 %s，额外终止 %s 个进程', game_display, roots or '无', len(killed)
        )
        if killed:
            ac().time.sleep(0.5)


    def _kill_related_processes(
        self,
        config: dict,
        script_pid: Optional[int] = None,
        *,
        include_game: bool = True,
        include_script: bool = True,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ):
        runtime_processes = runtime_processes or {}
        by_pid_only = self._cleanup_by_pid_only(config)
        game_process = self._configured_game_process_name(config)
        game_snapshot = runtime_processes.get("game")
        script_snapshot = runtime_processes.get("script")
        killed_pids = set()

        if (
            include_game
            and game_snapshot is not None
            and game_snapshot.pid != ac().os.getpid()
            and not self._is_wrapper_snapshot(game_snapshot)
        ):
            # PID-only 模式连游戏快照也要核对身份：进程退出后 PID 可能已被回收
            game_alive = (
                self._is_owned_pid_alive(game_snapshot.pid, game_snapshot)
                if by_pid_only else self._is_pid_running(game_snapshot.pid)
            )
            if game_alive:
                self.logger.info('强制终止自动识别游戏进程: %s', ac().ProcessSupervisor.describe_process(game_snapshot))
                ac().ProcessSupervisor.safe_kill_process(game_snapshot.pid)
                killed_pids.add(game_snapshot.pid)
        elif include_game and game_snapshot is not None and self._is_wrapper_snapshot(game_snapshot):
            self.logger.warning(
                '检测到包装器被标记为游戏进程，跳过回收以避免误杀: %s',
                ac().ProcessSupervisor.describe_process(game_snapshot),
            )

        if include_game and game_process:
            self._kill_processes_by_name(
                game_process,
                f"强制终止游戏进程: {game_process}",
                exact_name=True,
                skip_pids=killed_pids,
            )

        if include_script and script_pid:
            current_pid = ac().os.getpid()
            if script_pid == current_pid:
                self.logger.warning('检测到脚本PID与当前主进程相同，跳过终止以防程序退出 (PID: %s)', script_pid)
            elif by_pid_only:
                # 只杀本轮亲手拉起、且身份核对得上的那个进程（runtime_processes
                # ["launched"] 是 execute_task 在启动后立刻记下的身份快照）。
                if self._is_owned_pid_alive(script_pid, runtime_processes.get("launched")):
                    self.logger.info('强制终止本轮拉起的进程 PID: %s (PID-only)', script_pid)
                    ac().ProcessSupervisor.safe_kill_process(script_pid)
                else:
                    self.logger.info(
                        'PID-only：本轮拉起的进程 PID %s 已退出或身份不符，不做按名补杀', script_pid
                    )
            else:
                self.logger.info('强制终止脚本进程 PID: %s', script_pid)
                ac().ProcessSupervisor.safe_kill_process(script_pid)

        # 额外杀 launcher 主进程（彻底清理）
        if "launcher" in config and not by_pid_only:
            launcher_name = ac().os.path.basename(config["launcher"])
            self._kill_processes_by_name(
                launcher_name,
                f"额外终止启动器主进程: {launcher_name}",
                exact_name=True,
                skip_pids={ac().os.getpid(), *killed_pids},
            )

        for process_name in config.get("cleanup_processes", []):
            self._kill_processes_by_name(
                process_name,
                f"终止附加清理进程: {process_name}",
                exact_name=True,
                skip_pids={ac().os.getpid(), *killed_pids},
            )

        # 按命令行补刀：包装器提前退出后，按名杀不到真正的引擎子进程
        # （如 ok-nte.exe 包装器死后残留的 pythonw 引擎），用 {name, cmdline} 精确匹配。
        # 自身进程永远跳过（skip_pids 含 ac().os.getpid()），cmdline 必须带任务特征串，
        # 禁止只写 pythonw.exe 这种裸名。
        for pattern in config.get("cleanup_cmd_patterns", []) or []:
            if not isinstance(pattern, dict):
                continue
            name = str(pattern.get("name") or "").strip()
            cmd = str(pattern.get("cmdline") or "").strip()
            if not name or not cmd:
                continue
            self._kill_processes_by_name(
                name,
                f"终止附加清理进程(命令行匹配 {cmd}): {name}",
                exact_name=True,
                skip_pids={ac().os.getpid(), *killed_pids},
                cmd_pattern=cmd,
            )

        # special 类型处理
        if config.get("type") == "special":
            for pattern in config.get("launcher_profile", {}).get("process_patterns", []):
                self._kill_processes_by_name(
                    pattern["name"],
                    f"强制终止启动器进程: {pattern['name']}",
                    exact_name=False,
                )
        # normal 类型处理（PID-only 模式跳过：这个脚本名同样是从 launcher 文件名
        # 或路径发现回写的 script_process_name 推出来的，不是本轮进程的身份）
        elif include_script and config.get("type") in {"normal", "script"} and not by_pid_only:
            script_name = config.get("script_process_name", ac().os.path.basename(config.get("launcher", "")))
            if script_snapshot is not None and script_snapshot.name:
                script_name = script_snapshot.name
            self._kill_processes_by_name(
                script_name,
                f"强制终止脚本进程: {script_name}",
                exact_name=True,
                skip_pids={ac().os.getpid(), *killed_pids},
            )

        # close_game=False 时游戏进程不进按名/按快照强杀列表，但收尾仍要处理残留窗口：
        # 2026-12-22 用户口径「一条龙打完就关」——本轮由 GameAuto 自己拉起的客户端跑完
        # 就关掉（12-22 白银之城 PID 18868 从 12:04:42 全屏占到 12:32:27，把崩铁
        # 12:17:53 的整屏取证拍成了白银之城）；用户自己的实例不动。
        if not include_game:
            self._settle_leftover_game_window(config, runtime_processes)

        # 收尾阶段扫杀游戏关闭后弹出的原生启动器/更新窗（其进程不在游戏树内，会干扰下一个脚本）。
        # 放在关闭游戏之后：客户端关掉才可能弹启动器/更新窗。
        self._sweep_post_close_launcher(config, runtime_processes)

    def _settle_leftover_game_window(
        self,
        config: dict,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> None:
        """收尾处理 close_game=False 遗留的游戏客户端。

        **2026-12-22 用户口径「一条龙打完就关」**：`close_game=False` 原本是「跑完
        停在主世界让用户接着玩」，但 GameAuto 自己经启动器拉起的客户端全屏占着前台
        会污染下一个任务的整屏取证（12-22 崩铁 12:17:53 拍到的就是白银之城，崩铁
        游戏 12:17:30 已自行退出）。所以按归属分开处理：

        * ``game_owned is True``（本轮 GameAuto 拉起）→ **关闭**（含子进程树），
          用户想玩再自己启动即可；
        * ``game_owned is False``（任务开始时游戏已在跑，用户自己的实例）→ 不动，
          既不杀进程也不动窗口；
        * 其余（归属未知，如 script_starts_game 交给脚本拉起）或关闭失败 → 退回
          最小化，只回收前台占用。
        """
        runtime_processes = runtime_processes or {}
        snapshot = runtime_processes.get("game")
        if snapshot is None or not snapshot.pid:
            return
        owned = runtime_processes.get("game_owned")
        if owned is False:
            self.logger.info(
                "任务开始时游戏已由用户启动，收尾保持不动: %s",
                ac().ProcessSupervisor.describe_process(snapshot),
            )
            return
        if owned is True and self._close_owned_game_client(config, snapshot):
            return
        # 归属未知或关闭没成功：至少把前台让出来（不杀进程，保留「停在主世界」语义）
        self._minimize_leftover_game_window(config, runtime_processes)

    def _close_owned_game_client(
        self,
        config: dict,
        snapshot: Optional[ProcessSnapshot],
    ) -> bool:
        """关闭本轮由 GameAuto 拉起的游戏客户端（含子进程树）。成功/已退出返回 True。

        认领口径与最小化一致：PID + 进程名双重核对，能用创建时间再核一次，PID 被
        系统回收给别人时绝不动手。关闭走 ``ac().ProcessSupervisor.safe_kill_process``
        （先温和再强杀，与 close_game=True 的既有收尾同一条路径）。
        """
        if snapshot is None or not snapshot.pid:
            return False
        game_name = self._configured_game_process_name(config)
        if not game_name:
            return False
        try:
            proc = ac().psutil.Process(int(snapshot.pid))
        except (ac().psutil.NoSuchProcess, ac().psutil.ZombieProcess):
            return True  # 已经自己退了，等于关掉了
        except ac().psutil.AccessDenied:
            self.logger.warning("关闭游戏客户端被拒绝访问: PID=%s", snapshot.pid)
            return False
        try:
            if not proc.is_running():
                return True
            if (proc.name() or "").strip().lower() != game_name.strip().lower():
                self.logger.warning(
                    "PID %s 已是别的进程（%s），不按 PID 关闭游戏客户端",
                    snapshot.pid,
                    proc.name(),
                )
                return False
            if snapshot.create_time:
                try:
                    if abs(float(proc.create_time()) - float(snapshot.create_time)) > 1.0:
                        self.logger.warning(
                            "PID %s 创建时间与快照不符（PID 被回收），不关闭", snapshot.pid
                        )
                        return False
                except (ac().psutil.Error, OSError, TypeError, ValueError):
                    pass
        except (ac().psutil.NoSuchProcess, ac().psutil.ZombieProcess):
            return True

        self.logger.info(
            "关闭本轮拉起的游戏客户端（一条龙跑完就关，不再留在前台）: %s",
            ac().ProcessSupervisor.describe_process(snapshot),
        )
        try:
            ac().ProcessSupervisor.safe_kill_process(int(snapshot.pid))
        except Exception as exc:  # noqa: BLE001 - 关闭失败要退回最小化，不能中断收尾
            self.logger.warning("关闭游戏客户端异常: %s", exc)
            return False
        if self._is_pid_running(int(snapshot.pid)):
            self.logger.warning(
                "游戏客户端关闭后仍存活（PID=%s），退回最小化", snapshot.pid
            )
            return False
        return True

    def _minimize_leftover_game_window(
        self,
        config: dict,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> int:
        """把残留的游戏窗口最小化（归属未知或关闭失败时的兜底）。

        **为什么还要最小化**：``close_game=False`` 的游戏本应留在主世界，但归属确认
        不了（例如游戏是脚本自己拉起）或关闭没成功时，它若全屏占着前台，下一个任务
        的整屏取证就会拍到它的画面（12-22 崩铁取证拍到的就是白银之城）。最小化只
        回收前台占用，不动游戏状态。

        **只动快照里的那个**：按 PID 认领（对照 runtime_processes["game"] 快照的
        进程名与创建时间），PID 被系统回收给别人时不动。
        """
        runtime_processes = runtime_processes or {}
        snapshot = runtime_processes.get("game")
        if snapshot is None or not snapshot.pid:
            return 0
        game_name = self._configured_game_process_name(config)
        if not game_name:
            return 0
        try:
            proc = ac().psutil.Process(int(snapshot.pid))
            if not proc.is_running():
                return 0
            if (proc.name() or "").strip().lower() != game_name.strip().lower():
                # PID 已被系统回收给别的程序：不认，按名杀/最小化都可能误伤
                return 0
        except (ac().psutil.NoSuchProcess, ac().psutil.AccessDenied, ac().psutil.ZombieProcess):
            return 0

        minimized = 0
        try:
            import win32con

            target_pid = int(snapshot.pid)
            for _area, hwnd, pid in self._visible_window_candidates():
                if pid != target_pid:
                    continue
                try:
                    if ac().win32gui.IsIconic(hwnd):
                        continue
                    ac().win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                    minimized += 1
                except Exception as exc:  # noqa: BLE001 - 单个窗口失败不影响其余
                    self.logger.debug("最小化残留游戏窗口失败: %s", exc)
        except Exception as exc:  # noqa: BLE001 - 无窗口库/枚举失败时静默跳过
            self.logger.debug("最小化残留游戏窗口异常（已忽略）: %s", exc)
            return 0

        if minimized:
            self.logger.info(
                "最小化残留游戏窗口（%s，按配置保留游戏进程）: %d 个", game_name, minimized
            )
        return minimized

    def _sweep_post_close_launcher(
        self,
        config: dict,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> int:
        """游戏关闭后某些游戏会重新弹出原生启动器/更新窗，该进程不在游戏进程树内，
        若残留会抢焦点/挡点击，干扰下一个脚本。此处统一扫杀这类残留窗口与进程。

        持续轮询 wait 秒（默认 ac().POST_CLOSE_LAUNCHER_WAIT），覆盖'游戏关掉后过几秒才弹窗'的延迟场景。
        命中信号（任一即杀）：
        1) 配置里的启动器主进程名（config.launcher / launcher_options[*].launcher）与显式 close_launcher_processes；
        2) 与游戏 exe 同目录、且进程名含 launcher 的兄弟进程；
        3) 与游戏 exe 同目录、且非游戏/非脚本/非包装器的可见窗口（兜底：任意残留启动器/更新窗）。
        """
        if not config.get("sweep_post_close_launcher", True):
            return 0
        wait = float(config.get("post_close_launcher_wait", ac().POST_CLOSE_LAUNCHER_WAIT))
        deadline = ac().time.time() + max(0.0, wait)
        total = 0
        while ac().time.time() < deadline:
            total += self._sweep_post_close_launcher_once(config, runtime_processes)
            if ac().time.time() < deadline:
                ac().time.sleep(1)
        return total

    def _sweep_post_close_launcher_once(  # noqa: C901
        self,
        config: dict,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> int:
        """单次扫杀：按候选名/同目录窗口清掉残留启动器，返回本次杀死数量。
        供收尾阶段持续轮询与任务间隔冷却期复用。"""
        if not config.get("sweep_post_close_launcher", True):
            return 0

        runtime_processes = runtime_processes or {}
        game_snap = runtime_processes.get("game")
        game_exe = (getattr(game_snap, "exe_path", None)
                    or (config.get("game") or {}).get("exe_path")
                    or "")
        game_dir = ac().os.path.dirname(game_exe).lower() if game_exe else ""
        game_name = (game_snap.name if game_snap else "") or self._configured_game_process_name(config)
        game_name = (game_name or "").lower()
        script_snap = runtime_processes.get("script")
        script_name = (script_snap.name if script_snap else "") or config.get("script_process_name", "")
        script_name = (script_name or "").lower()

        candidate_names: set = set()
        by_pid_only = self._cleanup_by_pid_only(config)
        # cleanup_by_pid_only：不从 launcher / launcher_options 的文件名推候选——通用名
        # （launcher.exe）会扫到别的游戏正在跑的启动器。显式 close_launcher_processes
        # 与下面"游戏目录内"两路（兄弟进程 / 可见窗口）是明确点名或本游戏安装目录的
        # 范围，照旧；但目录里扫出来的 launcher 文件名（逆水寒 game\Launcher.exe 也是
        # 通用名）同样不能拿去全机按名杀——2026-12-15 实跑实测：预清理的这次扫杀把
        # .temp 里的同名 launcher.exe 当残留杀了。PID-only 下改成只清 exe 路径确实在
        # 游戏目录内的同名进程。
        launcher_sources: List = []
        if not by_pid_only:
            launcher_sources = [config.get("launcher")] + [
                o.get("launcher") for o in config.get("launcher_options", []) or []
            ]
        for src in launcher_sources:
            if src:
                b = ac().os.path.basename(str(src)).strip().lower()
                if b:
                    candidate_names.add(b)
        for p in config.get("close_launcher_processes", []) or []:
            if p:
                candidate_names.add(str(p).strip().lower())
        dir_launcher_names: set = set()
        if game_dir and ac().os.path.isdir(game_dir):
            try:
                for fn in ac().os.listdir(game_dir):
                    fl = fn.lower()
                    if "launcher" in fl and fl.endswith(".exe"):
                        dir_launcher_names.add(fl)
            except OSError:
                # 游戏目录不可读时保留已有候选，跳过目录扫描
                pass
        if not by_pid_only:
            candidate_names.update(dir_launcher_names)

        # 既无候选名又无游戏目录可扫，直接返回避免空转
        if not candidate_names and not game_dir:
            return 0

        myself = ac().os.getpid()
        killed: set = set()

        # 1) 按候选名杀残留启动器进程
        for name in list(candidate_names):
            try:
                snap = ac().ProcessSupervisor.find_process_snapshot(name, exact_name=True)
            except Exception:
                snap = None
            if snap and snap.pid != myself and not self._is_wrapper_snapshot(snap):
                self.logger.info('收尾阶段终止残留启动器进程: %s', ac().ProcessSupervisor.describe_process(snap))
                ac().ProcessSupervisor.safe_kill_process(snap.pid)
                killed.add(snap.pid)

        # 1b) PID-only：游戏目录里的 launcher 文件名只清 exe 在本目录内的同名进程
        if by_pid_only and dir_launcher_names:
            for proc in ac().psutil.process_iter(["pid", "name", "exe"]):
                try:
                    info = proc.info or {}
                    pid = info.get("pid")
                    pname = str(info.get("name") or "").lower()
                    ppath = str(info.get("exe") or "")
                    if not pid or pid == myself or pid in killed:
                        continue
                    if pname not in dir_launcher_names or not ppath:
                        continue
                    if ac().os.path.dirname(ac().os.path.abspath(ppath)).lower() != game_dir:
                        continue
                except (ac().psutil.Error, OSError):
                    continue
                if self._is_wrapper_process_name(pname):
                    continue
                self.logger.info('收尾阶段终止游戏目录残留启动器: %s (PID: %s, %s)', pname, pid, ppath)
                ac().ProcessSupervisor.safe_kill_process(pid)
                killed.add(pid)

        # 2) 枚举游戏目录下的可见窗口（兜底：任意启动器/更新窗）
        if game_dir:
            for _, _hwnd, pid in self._visible_window_candidates():
                if pid in killed or pid == myself:
                    continue
                try:
                    proc = ac().psutil.Process(pid)
                    pname = proc.name()
                    ppath = proc.exe() or ""
                except (ac().psutil.NoSuchProcess, ac().psutil.AccessDenied):
                    continue
                if self._is_wrapper_process_name(pname):
                    continue
                if game_name and pname.lower() == game_name:
                    continue
                if script_name and pname.lower() == script_name:
                    continue
                if ac().os.path.dirname(ppath).lower() == game_dir:
                    self.logger.info('收尾阶段关闭游戏目录残留窗口(启动器): %s (PID: %s)', pname, pid)
                    ac().ProcessSupervisor.safe_kill_process(pid)
                    killed.add(pid)

        return len(killed)

    def _cleanup_key_listener(self) -> None:
        """CLI 收尾：停掉可能挂在控制器上的键盘监听（热键/紧急停止钩子）。

        2026-12-25 controller 拆成 `runtime/controller/*` 后，监听器不再由控制器
        自己创建，但 `app/cli.py` 的 finally 仍按老契约调用本方法（有套件锁定
        这个调用）。这里按「有就停、没有就跳过」收口：既不会因为方法缺失让
        finally 抛 AttributeError 盖掉真正的退出原因，也不会假装清理了东西。
        """
        listener = getattr(self, "_key_listener", None)
        if listener is None:
            return
        try:
            listener.stop()
        except Exception as exc:  # pragma: no cover - 监听器已停/已释放
            self.logger.warning("[退出] 停止键盘监听异常: %s", exc)
        finally:
            self._key_listener = None

    def _cooldown_before_next_task(self, app_key: str, delay_sec: float) -> None:
        """上一个游戏任务收尾后、下一个脚本启动前的静默冷却期。

        在等待期间持续监测并按名/同目录窗口清掉慢关游戏弹出的启动器，
        避免其抢焦点/挡点击干扰下一个脚本；用户请求停止则提前结束。
        """
        if delay_sec <= 0:
            return

        app_cfg = ac().get_app_config(app_key)
        self.logger.info('[%s] 任务间隔冷却 %s 秒，期间持续清理残留启动器窗口', app_key, int(delay_sec))
        elapsed = 0.0
        while elapsed < delay_sec:
            if self._task_abort_requested():
                self.logger.info('[%s] 冷却期间用户请求停止，提前结束间隔', app_key)
                break
            self._sweep_post_close_launcher_once(app_cfg, {})
            ac().time.sleep(1)
            elapsed += 1.0

