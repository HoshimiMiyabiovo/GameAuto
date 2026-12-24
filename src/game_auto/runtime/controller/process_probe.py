"""进程/窗口探测、脚本包装器剥离、等待就绪与启动后窗口激活 Mixin。"""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple

from ..process_supervisor import ProcessSnapshot
from ._deps import ac

WRAPPER_PROCESS_NAMES = {
    "cmd.exe",
    "conhost.exe",
    "explorer.exe",
    "powershell.exe",
    "pwsh.exe",
    "python.exe",
    "pythonw.exe",
}

# 游戏更新中跳过哨兵：等待游戏进程时检测到官方启动器在更新（如异环），

# 脚本早退快速失败：pyappify 系脚本（ok-ap/ok-ww/ok-ef/ok-nte）的包装器
# 进程活着不代表引擎活着——引擎（pythonw）在 import 阶段就退时（参数被内部
# argparse 抢占、依赖缺失等），包装器照旧存活，GameAuto 只能干等
# timeouts.launch（600s）才记「启动超时」。这里给一个「引擎该出现却没出现」
# 的宽限窗口：超窗即判定脚本已死，立刻收口，别把 10 分钟烧在等一个不会来的进程上。
SCRIPT_ENGINE_MISSING_GRACE_SEC = 90


class ProcessProbeMixin:
    """只做探测、等待与前台激活，不负责杀进程或收尾。"""

    def _is_wrapper_process_name(self, name: str) -> bool:
        return str(name or "").strip().lower() in WRAPPER_PROCESS_NAMES

    def _is_wrapper_snapshot(self, snapshot: Optional[ProcessSnapshot]) -> bool:
        if snapshot is None:
            return False
        if self._is_wrapper_process_name(snapshot.name):
            return True
        return self._is_wrapper_process_name(os.path.basename(str(snapshot.exe_path or "")))


    def _configured_game_process_name(self, config: dict) -> str:
        game_cfg = config.get("game")
        if not isinstance(game_cfg, dict):
            return ""

        configured_name = str(game_cfg.get("process_name", "") or "").strip()
        if configured_name and not self._is_wrapper_process_name(configured_name):
            return configured_name

        exe_name = os.path.basename(str(game_cfg.get("exe_path", "") or "").strip())
        if exe_name and not self._is_wrapper_process_name(exe_name):
            return exe_name

        return ""

    def _foreground_window_pid(self) -> Optional[int]:
        try:
            hwnd = ac().win32gui.GetForegroundWindow()
            if not hwnd:
                return None
            _, pid = ac().win32process.GetWindowThreadProcessId(hwnd)
            return pid or None
        except Exception:
            return None

    def _find_visible_window_by_pid(self, pid: Optional[int]) -> Optional[int]:
        if not pid:
            return None
        for _, hwnd, candidate_pid in self._visible_window_candidates():
            if candidate_pid == pid:
                return hwnd
        return None

    def _game_family_has_visible_window(self, root_pid: Optional[int]) -> bool:
        """判断游戏进程及其全部子进程是否仍拥有可见窗口。

        仅当整个进程族都没有可见窗口时，才认为游戏已进入关闭/退出流程
        （避免把'主进程无窗口但子进程持窗'的正常游戏误判为已关闭）。
        """
        if not root_pid:
            return False
        visible_pids = {pid for _, _, pid in self._visible_window_candidates()}
        try:
            root = ac().psutil.Process(root_pid)
            family_pids = {root.pid, *(child.pid for child in root.children(recursive=True))}
        except (ac().psutil.NoSuchProcess, ac().psutil.AccessDenied):
            return False
        return bool(family_pids & visible_pids)

    def _activate_window(self, hwnd: int) -> bool:
        activation_errors: List[str] = []

        try:
            if ac().win32gui.IsIconic(hwnd):
                ac().win32gui.ShowWindow(hwnd, 9)
        except Exception as exc:
            activation_errors.append(f"ShowWindow: {exc}")

        for action_name, action in (
            ("BringWindowToTop", ac().win32gui.BringWindowToTop),
            ("SetForegroundWindow", ac().win32gui.SetForegroundWindow),
            ("SetActiveWindow", ac().win32gui.SetActiveWindow),
        ):
            try:
                action(hwnd)
            except Exception as exc:
                activation_errors.append(f"{action_name}: {exc}")

        try:
            foreground_hwnd = ac().win32gui.GetForegroundWindow()
        except Exception:
            foreground_hwnd = None

        activated = foreground_hwnd == hwnd
        if activation_errors and not activated:
            self.logger.debug('窗口激活未完全成功 HWND=%s: %s', hwnd, '; '.join(activation_errors))
        return activated

    def _is_pid_running(self, pid: int) -> bool:
        try:
            proc = ac().psutil.Process(pid)
            return proc.is_running() and proc.status() != ac().psutil.STATUS_ZOMBIE
        except (ac().psutil.NoSuchProcess, ac().psutil.AccessDenied):
            return False

    def _log_detected_process(self, role: str, snapshot: Optional[ProcessSnapshot], *, source: str = ""):
        if snapshot is None:
            return
        suffix = f" [来源: {source}]" if source else ""
        self.logger.info('%s识别结果%s: %s', role, suffix, ac().ProcessSupervisor.describe_process(snapshot))

    def _collect_process_family_snapshots(self, root_pid: Optional[int]) -> List[ProcessSnapshot]:
        if not root_pid:
            return []

        snapshots: List[ProcessSnapshot] = []
        try:
            root = ac().psutil.Process(root_pid)
            for proc in [root, *root.children(recursive=True)]:
                snapshot = ac().ProcessSupervisor.snapshot_process(proc)
                if snapshot is not None:
                    snapshots.append(snapshot)
        except (ac().psutil.NoSuchProcess, ac().psutil.AccessDenied):
            return []

        snapshots.sort(key=lambda item: item.create_time, reverse=True)
        return snapshots

    def _log_script_process_context(
        self,
        script_snapshot: Optional[ProcessSnapshot],
        launch_started_at: float,
    ) -> Optional[ProcessSnapshot]:
        self._log_detected_process("脚本进程", script_snapshot, source="启动后识别")
        if script_snapshot is None:
            return None

        if not self._is_wrapper_snapshot(script_snapshot):
            return script_snapshot

        descendants = []
        preferred_snapshot = None
        for snapshot in self._collect_process_family_snapshots(script_snapshot.pid):
            if snapshot.pid == script_snapshot.pid or snapshot.pid == os.getpid():
                continue
            if snapshot.create_time and snapshot.create_time < launch_started_at - 2:
                continue
            descendants.append(ac().ProcessSupervisor.describe_process(snapshot))
            if preferred_snapshot is None and not self._is_wrapper_snapshot(snapshot):
                preferred_snapshot = snapshot

        if descendants:
            self.logger.info('脚本入口进程为包装器，当前子进程: %s', '; '.join(descendants[:5]))

        if preferred_snapshot is None:
            self.logger.warning("脚本入口进程仍是包装器，跳过将包装器当作脚本本体")
            return None

        return preferred_snapshot

    def _visible_window_candidates(self) -> List[tuple[int, int, int]]:
        candidates: List[tuple[int, int, int]] = []

        def callback(hwnd, _):
            if not ac().win32gui.IsWindowVisible(hwnd):
                return
            try:
                left, top, right, bottom = ac().win32gui.GetWindowRect(hwnd)
                if right <= left or bottom <= top:
                    return
                _, pid = ac().win32process.GetWindowThreadProcessId(hwnd)
                if not pid or pid == os.getpid():
                    return
                area = (right - left) * (bottom - top)
            except Exception:
                return

            candidates.append((area, hwnd, pid))

        ac().win32gui.EnumWindows(callback, None)
        candidates.sort(reverse=True)
        return candidates

    def _detect_game_process_snapshot(
        self,
        configured_name: str,
        launch_started_at: float,
        *,
        script_snapshot: Optional[ProcessSnapshot] = None,
        launcher_name: str = "",
    ) -> Optional[ProcessSnapshot]:
        preferred_name = str(configured_name or "").strip().lower()
        script_name = (script_snapshot.name.lower() if script_snapshot and script_snapshot.name else "")
        launcher_name = str(launcher_name or "").strip().lower()
        best_snapshot = None
        best_score = None
        for area, _, pid in self._visible_window_candidates():
            snapshot = ac().ProcessSupervisor.snapshot_pid(pid)
            if snapshot is None or snapshot.pid == os.getpid():
                continue

            name_lower = snapshot.name.lower()
            if preferred_name and name_lower == preferred_name:
                return snapshot
            if snapshot.create_time and snapshot.create_time < launch_started_at - 2:
                continue
            if self._is_wrapper_snapshot(snapshot):
                continue
            if script_name and name_lower == script_name:
                continue
            if launcher_name and name_lower == launcher_name:
                continue

            score = (
                area,
                snapshot.create_time,
            )
            if best_score is None or score > best_score:
                best_score = score
                best_snapshot = snapshot

        return best_snapshot

    @staticmethod
    def _script_engine_patterns(config: dict) -> List[Tuple[str, str]]:
        """从 cleanup_cmd_patterns 提取脚本引擎的 (进程名, 命令行特征) 列表。

        cleanup_cmd_patterns 记的是「包装器退出后按名杀不到的真实引擎子进程」
        （ok 系为 pythonw.exe + 任务特征串），正好就是判断脚本是否真的活着的
        依据。返回空列表表示该应用没声明引擎特征，不做早退判定。
        """
        patterns: List[Tuple[str, str]] = []
        for pattern in config.get("cleanup_cmd_patterns", []) or []:
            if not isinstance(pattern, dict):
                continue
            name = str(pattern.get("name") or "").strip()
            cmd = str(pattern.get("cmdline") or "").strip()
            if name and cmd:
                patterns.append((name, cmd))
        return patterns

    def _wait_for_game_process_snapshot(
        self,
        app_name: str,
        config: dict,
        launch_config: dict,
        launch_started_at: float,
        runtime_processes: Dict[str, ProcessSnapshot],
        script_choice: Optional[str] = None,
        progress_hint=None,
    ) -> Tuple[Optional[ProcessSnapshot], str]:
        """等待游戏进程，返回 (snapshot, reason)。

        双预算：平时按 timeouts.launch 找进程；progress_hint 命中（更新中）时
        改按 timeouts.update 等更新结束（更新完游戏出来照常跑，不跳过）。
        更新行超过 180 秒没再出现视为更新停滞，回到 launch 预算收尾。
        reason ""=正常，"updating"=更新预算也耗尽，调用方记跳过而非失败，
        "script_exited"=脚本引擎提前退出（引擎始终没出现），快速失败而非等满预算。
        """
        game_cfg = config.get("game") if isinstance(config.get("game"), dict) else {}
        raw_configured_name = str(game_cfg.get("process_name", "") or "").strip()
        raw_game_exe = str(game_cfg.get("exe_path", "") or "").strip()
        configured_name = self._configured_game_process_name(config)
        timeout = int(config["timeouts"]["launch"])
        update_timeout = int((config.get("timeouts") or {}).get("update", 0) or 0)
        start = ac().time.time()

        if raw_configured_name and not configured_name:
            self.logger.warning(
                '[%s] 当前 game.process_name 为包装器进程 %s，本轮忽略该配置并改用真实游戏识别',
                app_name,
                raw_configured_name,
            )
        elif raw_configured_name and configured_name and configured_name.lower() != raw_configured_name.lower():
            self.logger.warning(
                '[%s] 当前 game.process_name 为包装器进程 %s，本轮改用 game.exe_path 推导出的精确进程名 %s',
                app_name,
                raw_configured_name,
                configured_name,
            )
        elif not raw_configured_name and raw_game_exe and configured_name:
            self.logger.info('[%s] 未配置 game.process_name，本轮改用 game.exe_path 推导出的精确进程名 %s', app_name, configured_name)

        if not configured_name:
            self.logger.error('[%s] 未配置可精确识别的游戏进程名，已禁用未知窗口/未知进程兜底', app_name)
            return None, ""

        self.logger.info('等待游戏进程启动: %s (超时: %s秒)', configured_name, timeout)

        last_log = 0.0
        polls = 0
        last_update_seen = 0.0
        updating_announced = False
        # 脚本引擎早退检测：pyappify 系脚本的包装器（ok-ap.exe 等）活着不代表
        # 引擎活着。引擎（pythonw）在 import 阶段就退时——最典型的是参数被脚本
        # 内部的 argparse 抢先消费（2026-11-29 ok-ap 的 -h 被 logger.py 的
        # 独立 argparse 当成 --help，脚本 SystemExit(0) 秒退）——包装器照旧存活，
        # 引擎却永远不会出现，游戏也永远不会被拉起。这里按 cleanup_cmd_patterns
        # 声明的真实引擎特征做存活判定，超过宽限窗口仍未见引擎即判脚本已死。
        engine_patterns = self._script_engine_patterns(config)
        engine_missing_since = 0.0
        while True:
            now = ac().time.time()
            if self._task_abort_requested():
                return None, ""

            snapshot = ac().ProcessSupervisor.find_process_snapshot(configured_name, exact_name=True)

            if snapshot is not None:
                runtime_processes["game"] = snapshot
                self._log_detected_process("游戏进程", snapshot, source="精确进程名")
                ac().remember_process_snapshot(app_name, "game", snapshot, script_choice=script_choice, logger=self.logger)
                return snapshot, ""

            # 脚本引擎早退 → 快速失败：引擎该在启动后很快出现（pyappify 拉起
            # pythonw 通常在 1~2 秒内），宽限窗口内一直没出现说明脚本已经死了，
            # 等下去只会白烧 timeouts.launch（600s）再报「启动超时」，掩盖真因。
            if engine_patterns:
                engine_alive = any(
                    ac().ProcessSupervisor.find_process(name, cmd_pattern=cmd) is not None
                    for name, cmd in engine_patterns
                )
                if engine_alive:
                    engine_missing_since = 0.0
                elif not engine_missing_since:
                    engine_missing_since = now
                elif now - engine_missing_since >= ac().SCRIPT_ENGINE_MISSING_GRACE_SEC:
                    self.logger.error(
                        '[%s] 脚本引擎进程始终未出现（%s），判定脚本已提前退出，不再等待游戏进程 %s（已浪费 %ss）',
                        app_name,
                        engine_patterns,
                        configured_name,
                        int(now - start),
                    )
                    return None, "script_exited"

            # 更新感知：约每 10 秒查一次。更新中则按 update 预算等（等完照常跑日常），
            # 更新行停滞超 180 秒则回到 launch 预算收尾；update 未配置才直接跳过。
            polls += 1
            if progress_hint is not None and polls % 5 == 0:
                try:
                    if progress_hint():
                        last_update_seen = now
                        if update_timeout <= 0:
                            self.logger.warning('[%s] 检测到游戏正在更新，跳过本次等待', app_name)
                            return None, "updating"
                        if not updating_announced:
                            self.logger.info(
                                '[%s] 游戏正在更新，按更新预算等待（最长 %s 分钟），更新完继续跑', app_name, update_timeout // 60)
                            updating_announced = True
                except Exception as exc:
                    self.logger.debug("[%s] 检查更新状态失败: %s", app_name, exc)

            updating = last_update_seen and (now - last_update_seen) <= 180
            limit = update_timeout if updating else timeout
            if now - start >= limit:
                break

            elapsed = int(now - start)
            remaining = int(limit - (now - start))
            if ac().time.time() - last_log >= 2:
                if updating:
                    self.logger.debug('等待游戏更新完成... (已等待: %ss，更新预算剩余: %ss)', elapsed, remaining)
                else:
                    self.logger.debug('等待游戏进程中... (已等待: %ss, 剩余: %ss)', elapsed, remaining)
                last_log = ac().time.time()
            # 任务线程心跳：这里是「等游戏进程 / 等版本更新」的长轮询，必须和
            # _monitor_game 主循环一样每轮上报。2026-11-05 异环更新补跑连撞
            # 3 次 600s：timeouts.launch=600、update=7200 都不短于全局心跳阈值
            # 600s，而本循环以前不打心跳 → 看门狗把正常轮询当成死锁，10 分钟就
            # 强杀，补跑队列 attempt 1/2/3 各白烧一次（现场栈停在 ac().time.sleep(2)）。
            self._heartbeat.beat()
            ac().time.sleep(2)

        # 预算耗尽时如果更新行还新鲜（超大更新超过 update 上限），记跳过而非失败，
        # 免得失败重试再烧几个小时
        if last_update_seen and (ac().time.time() - last_update_seen) <= 180:
            self.logger.warning('[%s] 更新预算耗尽仍未见游戏进程，本次跳过', app_name)
            return None, "updating"
        self.logger.warning('未检测到目标游戏进程 (等待超时: %s秒)', timeout)
        return None, ""


    def _find_visible_window_by_process_names(self, process_names: List[str]) -> Optional[int]:
        names = {(name or "").strip().lower() for name in process_names if str(name).strip()}
        if not names:
            return None

        candidates = []
        for area, hwnd, pid in self._visible_window_candidates():
            try:
                proc_name = ac().psutil.Process(pid).name().lower()
            except (ac().psutil.NoSuchProcess, ac().psutil.AccessDenied):
                continue
            if proc_name in names:
                candidates.append((area, hwnd))
        if not candidates:
            return None

        candidates.sort(reverse=True)
        return candidates[0][1]

    def _game_related_pids(self, proc_name: str) -> List[int]:
        """游戏进程及其子进程 PID（UE 游戏窗口可能由子进程持有，只匹配主进程名会漏）。"""
        wanted = str(proc_name or "").strip().lower()
        if not wanted:
            return []
        pids: List[int] = []
        for proc in ac().psutil.process_iter(["name"]):
            if (proc.info.get("name") or "").strip().lower() != wanted:
                continue
            pids.append(proc.pid)
            try:
                pids.extend(child.pid for child in proc.children(recursive=True))
            except (ac().psutil.NoSuchProcess, ac().psutil.AccessDenied):
                continue
        return pids

    def _find_visible_windows_for_pids(self, pids: List[int]) -> List[Tuple[int, int]]:
        """返回这些 PID 的可见顶层窗口 [(area, hwnd)]，面积从大到小。"""
        wanted = set(pids)
        if not wanted:
            return []
        return [(area, hwnd) for area, hwnd, pid in self._visible_window_candidates() if pid in wanted]

    def _wait_game_window_ready(self, config: dict, game_display: str,
                                timeout: int = 300, min_area: int = 307200) -> Optional[bool]:
        """拉脚本前等游戏窗口就绪（防脚本误判游戏没起而重复启动客户端）。

        返回值（三态）：
          True  = 可以拉脚本（窗口已稳定；或窗口已出现但仍在加载抖动）
          False = 用户停止
          None  = 超时且从未出现游戏窗口 / 进程已退出 → 不拉脚本

        2026-11-02 17:54 事故：鸣潮 17:54:02 进程已起，120s 后仍判「窗口未就绪」
        并把正在加载的游戏直接杀掉。旧判据只认主进程名下的可见窗口、且要求尺寸
        连续 2 轮完全不变——加载中切分辨率就会一直抖。现在：
          - 默认等 300s；只要看到过游戏窗口就放行（加载抖动不再算失败）；
          - 窗口按进程树匹配（UE 游戏窗口可能由子进程持有）；
          - 每 15s 打一条诊断（进程数/窗口数/最大面积），超时时能直接定位；
          - 超时不杀游戏进程（用户可能正看着加载），只拒绝拉脚本。
        """
        proc_name = self._configured_game_process_name(config)
        if not proc_name:
            return True
        timeout = max(5, int(timeout))
        self.logger.info('[%s] 等游戏窗口就绪再拉脚本（防重复启动客户端，超时%ss）', game_display, timeout)
        deadline = ac().time.time() + timeout
        last_key = None
        stable = 0
        window_seen = False
        last_report = 0.0
        last_state = ""
        while ac().time.time() < deadline:
            if self._task_abort_requested():
                return False
            # 长等待循环必须每轮打心跳（06-robustness 口径）：等预算
            # game_window_wait_sec 默认 300s，叠加 prelaunch 可超看门狗阈值
            self._watchdog_beat()
            pids = self._game_related_pids(proc_name)
            windows = self._find_visible_windows_for_pids(pids)
            key = None
            biggest = None
            if windows:
                area, hwnd = max(windows)
                biggest = (hwnd, area)
                if not window_seen:
                    self.logger.info(
                        '[%s] 游戏窗口已出现（%spx² @ hwnd=%s），等尺寸稳定', game_display, area, hwnd
                    )
                # 任意可见窗口都算「游戏已经在显示」：超时后据此放行拉脚本，
                # 不再把加载中的游戏判死。
                window_seen = True
                if area >= max(1, int(min_area)):
                    try:
                        left, top, right, bottom = ac().win32gui.GetWindowRect(hwnd)
                        key = (hwnd, left, top, right, bottom)
                    except Exception:
                        key = None
            if key is not None:
                if key == last_key:
                    stable += 1
                    if stable >= 2:
                        self.logger.info('[%s] 游戏窗口已稳定，可以拉脚本了', game_display)
                        return True
                else:
                    stable = 0
                last_key = key
            else:
                stable = 0
                last_key = None
            now = ac().time.time()
            if now - last_report >= 15:
                last_report = now
                if biggest:
                    state = f"窗口 {biggest[1]}px² 未达阈值 {int(min_area)}px²"
                elif pids:
                    state = f"进程 {len(pids)} 个但无可见窗口"
                else:
                    state = "游戏进程尚未出现"
                if state != last_state:
                    self.logger.info(
                        '[%s] 等待窗口就绪: %s（剩余 %ss）', game_display, state, int(deadline - now)
                    )
                    last_state = state
            ac().time.sleep(1.0)
        pids = self._game_related_pids(proc_name)
        if not pids:
            self.logger.error(
                '[%s] 游戏进程 %s 已退出且窗口始终未就绪，提前止损（不再拉脚本空跑）', game_display, proc_name
            )
            return None
        if window_seen:
            self.logger.warning(
                '[%s] 游戏窗口已出现但 %ss 内尺寸仍在变化（可能在加载），继续拉脚本（脚本会自己等加载完成）', game_display, timeout
            )
            return True
        self.logger.error(
            '[%s] 游戏进程在但 %ss 内从未出现可见窗口，提前止损（不拉脚本空跑；游戏进程保留，不主动结束）', game_display, timeout
        )
        return None

    def _find_best_visible_window(self, ignored_names: Optional[set] = None) -> Optional[int]:
        ignored_names = {str(name).strip().lower() for name in (ignored_names or set()) if str(name).strip()}
        for _, hwnd, pid in self._visible_window_candidates():
            snapshot = ac().ProcessSupervisor.snapshot_pid(pid)
            if snapshot is None:
                continue
            if snapshot.name.lower() in ignored_names:
                continue
            return hwnd
        return None

    def _click_game_window_after_launch(
        self,
        config: dict,
        game_display: str,
        *,
        preferred_snapshot: Optional[ProcessSnapshot] = None,
        click_reason: str = "脚本启动后尝试点回游戏窗口，避免脚本遮挡",
    ):
        if not config.get("post_launch_click_game"):
            return

        raw_process_names = config.get("post_launch_click_process_names") or [config.get("game", {}).get("process_name", "")]
        process_names = [
            str(name).strip()
            for name in raw_process_names
            if str(name).strip() and not self._is_wrapper_process_name(str(name).strip())
        ]
        timeout = max(1.0, float(config.get("post_launch_click_timeout", 8)))
        end_time = ac().time.time() + timeout
        hwnd = None
        ignored_names = {
            str(config.get("script_process_name", "") or "").strip().lower(),
            os.path.basename(str(config.get("launcher", "") or "")).strip().lower(),
            *WRAPPER_PROCESS_NAMES,
        }

        self.logger.info('[%s] %s', game_display, click_reason)
        while ac().time.time() < end_time:
            if preferred_snapshot is not None and not self._is_wrapper_snapshot(preferred_snapshot):
                hwnd = self._find_visible_window_by_pid(preferred_snapshot.pid)
            if not hwnd and process_names:
                hwnd = self._find_visible_window_by_process_names(process_names)
            if not hwnd:
                hwnd = self._find_best_visible_window(ignored_names)
            if hwnd:
                break
            ac().time.sleep(0.4)

        if not hwnd:
            self.logger.warning('[%s] 未找到可点击的游戏窗口，跳过防遮挡点击', game_display)
            return

        try:
            left, top, right, bottom = ac().win32gui.GetWindowRect(hwnd)
            click_x = left + max(1, (right - left) // 2)
            click_y = top + max(1, (bottom - top) // 2)
            original_pos = None

            try:
                original_pos = ac().pyautogui.position()
            except Exception:
                original_pos = None

            activated = self._activate_window(hwnd)
            ac().time.sleep(0.35)
            ac()._pyautogui_click_guarded(click_x, click_y)

            if original_pos is not None:
                ac().pyautogui.moveTo(original_pos.x, original_pos.y, duration=0)

            if not activated and preferred_snapshot is not None:
                self.logger.warning('[%s] 置前游戏窗口未确认成功，但已尝试直接点击窗口中心', game_display)
            self.logger.info('[%s] 已点击游戏窗口中心，防止脚本界面遮挡', game_display)
        except Exception as e:
            self.logger.warning('[%s] 防遮挡点击失败: %s', game_display, str(e))


    def _find_script_wrapper_process(self, launcher_stem: str, start_time: float):
        """在 cmd.exe / python.exe / pythonw.exe 里找命令行含启动器名的新进程。

        cmdline 匹配用正则（cleanup_cmd_patterns 同款语义）：.bat/.cmd 的真实
        载体是 `cmd /c 路径\\xxx.bat`，xxx 必含启动器 stem，本机其他终端/
        编译任务不会有。找不到返回 None。
        """
        import re as _re
        pattern = _re.escape(launcher_stem) if launcher_stem else None
        if not pattern:
            return None
        for name in ("cmd.exe", "python.exe", "pythonw.exe"):
            for proc in ac().ProcessSupervisor.find_processes(name, exact_name=True):
                try:
                    if proc.create_time() < start_time - 1:
                        continue
                    cmdline = " ".join(proc.cmdline() or [])
                except Exception:  # noqa: BLE001 - 权限不足/进程已退出都跳过
                    continue
                if _re.search(pattern, cmdline, _re.IGNORECASE):
                    return proc
        return None

