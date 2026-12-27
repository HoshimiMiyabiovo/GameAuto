"""游戏运行期监控、AP 弹窗守卫挂载与正常退出报告读取 Mixin。"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, Optional, Tuple

from ..process_supervisor import ProcessSnapshot
from ..task_run import ApPopupGuardMonitor, AzurActivityProbeMonitor
from ._deps import ac

# 蓝色星原（ok-ap）「上限已满」弹窗守卫总开关（2026-12-21，见 runtime/ap_popup_guard）。
# ok-ap 的 claim_home 是白名单式识别，微粒存满时的确认框它不认识 → 空等 20s 超时 →
# 整轮一键日常中止（12-20/12-21 四轮实测）。上游 #41/#359 未修，只能这边点掉。
# 关掉只需把它置 False（守卫完全不挂载，行为回到 12-21 之前）。
AP_POPUP_GUARD_ENABLED = True


# 蓝色星原（ok-ap）日常活跃度旁路读屏探针总开关（2026-12-24，见
# runtime/azur_promilia_activity_probe）。ok-ap 的「每日收菜」日志里没有任何
# 活跃度数值，日报因此看不见「活跃度没满」，这里在监控阶段只读地 OCR 窗口左下角
# 的「X/100 日常活跃度」并落盘（不点任何按钮）。置 False 即完全不挂载。
AZUR_ACTIVITY_PROBE_ENABLED = True


# 游戏进程消失后等脚本把当日报告写完的宽限（秒）。脚本常见收尾顺序是「先关
# 游戏、再写汇总报告」，进程一消失就立刻判"没交作业"会把正常收尾误判成失败
# 并白烧一轮重试；这里只给有界等待，超过仍无报告才按 game_exited_unconfirmed
# 收口（2026-12-17 分层定案配套）。
GAME_EXIT_REPORT_GRACE_SEC = 20


def daily_report_gate_applies(profile, launch_config: Optional[dict]) -> bool:
    """游戏退出时要不要拿「本次新写的日常报告」当收工凭据（2026-12-27）。

    调度层专用单任务方案（`_select_launch_config` 从 periodic_launch_options 选中时
    打标 `_periodic_direct`，如终末地 WarEchoDirect / MaterialDispatchDirect）跑的是
    ok-ef `-t <Task> -e` 单任务：ok-ef 不写日常报告，唯一的收工凭据是脚本日志里
    的 SUCCESS/FAIL 结果标记，由 task_batch_runner._verify_interval_flow_result 复核。
    这里不跳过的话，脚本正常收工也会因「无本次报告」被误判成 game_exited_unconfirmed
    （12-24 战争回响实际 SUCCESS 被判失败、12-27 物资调度 FAIL 归错档）。

    其余走日常报告门控的仍是第三方一条龙脚本：要看 daily_parser 是否存在。
    """
    if launch_config and launch_config.get("_periodic_direct"):
        return False
    return profile is not None and bool(getattr(profile, "daily_parser", ""))



class MonitorMixin:
    """轮询 TaskRun 监控器、脚本报错监控与游戏退出报告门控。"""

    def _game_exit_report_fresh(self, app_name: str, profile, started_at: float) -> Optional[Dict]:
        """层 1：取「本次任务启动后新写」的脚本日常报告（只校验时间新鲜度）。

        返回解析结果 dict（供收尾/明细复用，省一次重复读日志），没有本次报告
        返回 None。**刻意不判 is_all_success**（2026-12-17 分层定案）：

        - 进程消失不等于脚本交了作业：卡更新弹窗被人肉关游戏时脚本根本没写
          本次报告，靠"报告时间晚于本次启动"就能挡住这类假成功，不需要额外
          要求"全部任务成功"。
        - 边角任务（异环影院约会/异象家具、暖暖美鸭梨挖掘）天天失败，把它们
          当成整轮失败的判据会让每次正常收工都触发重试，与 2026-10 定案的
          「边角失败不重试」口径直接冲突。
        - 当天是否完成是另一件事，由 `completion_state()`（层 2）裁决，不能
          拿来当"脚本有没有交作业"的判据（异环活跃度没刷新时会误判 failed）。

        档案没有 daily_parser 的游戏（模块模式/暂无外部脚本）不走这条门控，
        调用方按 `getattr(profile, "daily_parser", "")` 自行跳过。
        """
        if profile is None or not getattr(profile, "daily_parser", ""):
            return None
        try:
            data = profile.latest_daily_log()
        except Exception as exc:
            self.logger.warning('[%s] 读取脚本日常报告失败，按无本次报告处理: %s', app_name, exc)
            return None
        if not data:
            return None
        report_time = str(data.get("report_time") or "").strip()
        if not report_time:
            # 解析器没给时间就是无法确认新鲜度（fail-closed）：空串、只有
            # 时分秒（老格式）都在这里被挡下，不再靠异常穿透到上层。
            # debug 级：宽限轮询里会重复命中，最终由出口那条 ERROR 说明结论。
            self.logger.debug('[%s] 脚本报告缺少时间戳，无法确认是本次产出', app_name)
            return None
        try:
            report_dt = datetime.fromisoformat(report_time)
        except (TypeError, ValueError):
            self.logger.warning(
                '[%s] 脚本报告时间戳无法解析（%s），按无本次报告处理', app_name, report_time
            )
            return None
        if report_dt.timestamp() < float(started_at) - 2.0:
            # 2s 容差：报告写盘与监控起点的时钟毛刺，不能把刚写的报告判成旧的。
            # 用 debug：进程消失后的宽限轮询里会反复命中"只有昨天的报告"。
            self.logger.debug(
                '[%s] 脚本报告（%s）早于本次任务，不当作本次收工凭据', app_name, report_time
            )
            return None
        return data

    def _script_daily_completed_since(self, app_name: str, started_at: float) -> bool:
        """本次启动后新增的脚本日志是否确认日常完成（短时长豁免用）。

        短时长本身不能证明成功；必须同时满足「档案解析器判定完成」和
        「报告时间不早于本次任务」，避免把当天早先的成功报告借给本次失败运行。
        这里**仍要**看 `is_all_success`：短时长豁免的含义是"脚本自己说全跑完了"，
        与游戏退出时"脚本有没有交作业"是两件事（后者见 `_game_exit_report_fresh`）。
        """
        try:
            from ...games import get_profile

            data = self._game_exit_report_fresh(app_name, get_profile(app_name), started_at)
            return bool(data and data.get("is_all_success"))
        except Exception as exc:
            self.logger.warning('[%s] 脚本日志复核失败，按原时长判定: %s', app_name, exc)
            return False


    def _start_ap_popup_guard(self, app_name: str, game_snapshot) -> None:
        """蓝色星原一键日常期间挂「上限已满」确认弹窗守卫。

        只在监控阶段挂载（游戏进程已经起来，窗口才存在）；失败只记日志——守卫是
        锦上添花，绝不能因为它把任务搞挂。守卫经 TaskRun.attach 登记到 ExitStack，
        任务结束时自动卸载；提前卸载走 `_stop_ap_popup_guard`。
        """
        if not ac().AP_POPUP_GUARD_ENABLED or app_name != "AzurPromilia":
            return
        run = self._run()
        if run.get_monitor("ap_popup_guard") is not None:
            return
        try:
            from ..ap_popup_guard import ApPopupGuard

            guard = ApPopupGuard(self.logger)
            game_pid = int(getattr(game_snapshot, "pid", 0) or 0)
            run.attach(ApPopupGuardMonitor(guard, game_pid=game_pid), name="ap_popup_guard")
        except Exception:  # noqa: BLE001 - 守卫挂载失败不影响任务本身
            self.logger.warning("[AP守卫] 挂载失败（任务继续，弹窗不再兜底）", exc_info=True)

    def _stop_ap_popup_guard(self) -> None:
        """摘掉「上限已满」守卫（幂等；没挂过就是空操作）。"""
        run = getattr(self, "_current_run", None)
        if run is None:
            return
        try:
            run.detach("ap_popup_guard", stop=True)
        except Exception:  # noqa: BLE001 - 卸载异常不影响收尾
            self.logger.warning("[AP守卫] 卸载异常（已忽略）", exc_info=True)

    def _start_azur_activity_probe(self, app_name: str, game_snapshot) -> None:
        """蓝色星原一键日常期间旁路读「日常活跃度」（只读，不点不管游戏）。

        ok-ap 的 ClaimDailyTask 从不输出活跃度数值（2026-12-18~24 五天日志同形态：
        只点一次「领取」+ 一次宝箱感叹号），日报因此只能看到"成功"，看不出活跃度
        有没有满。探针在监控阶段轮询游戏窗口左下角那块「X/100 日常活跃度」，
        读到就落盘给 `ok_ap_daily_parser` 补一行「日常活跃」。

        失败只记日志——旁路读数不能把任务搞挂；游戏进程消失线程自己退出。
        """
        if not ac().AZUR_ACTIVITY_PROBE_ENABLED or app_name != "AzurPromilia":
            return
        run = self._run()
        if run.get_monitor("azur_activity_probe") is not None:
            return
        try:
            from ..azur_promilia_activity_probe import AzurActivityProbe

            probe = AzurActivityProbe(self.logger)
            game_pid = int(getattr(game_snapshot, "pid", 0) or 0)
            run.attach(AzurActivityProbeMonitor(probe, game_pid=game_pid), name="azur_activity_probe")
        except Exception:  # noqa: BLE001 - 探针挂载失败不影响任务本身
            self.logger.warning("[AP活跃度] 挂载失败（任务继续，日报不加活跃度行）", exc_info=True)

    def _monitor_game(  # noqa: C901
        self,
        app_name: str,
        config: dict,
        script_pid: Optional[int] = None,
        *,
        launch_started_at: Optional[float] = None,
        launch_config: Optional[dict] = None,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
        script_choice: Optional[str] = None,
    ) -> Tuple[bool, int, str]:
        runtime_processes = runtime_processes if runtime_processes is not None else {}
        # 上一条任务/上一轮重试的报告快照不能借给本次收尾判定
        self._game_exit_report_snapshot = None
        # 游戏收到关闭指令后若优雅关闭过久，超过宽限则强制结束（避免进程在后台残留）。默认开启。
        force_kill_game_on_close = bool(config.get("force_kill_game_on_close", True))
        game_close_grace = max(1, int(config.get("game_close_grace_sec", ac().GAME_CLOSE_GRACE_SEC)))
        launch_started_at = float(launch_started_at or ac().time.time())
        launch_config = launch_config or config
        game_display = ac().get_app_display_name(app_name)
        focus_guard_deadline = ac().time.time() + max(0.0, float(launch_config.get("post_launch_focus_guard_sec", 0) or 0.0))
        focus_retry_interval = max(1.0, float(launch_config.get("post_launch_focus_retry_interval_sec", 2.0) or 2.0))
        last_focus_retry = 0.0

        start_time = ac().time.time()
        # 异环：ok-nte 日志出现更新行时不等超时，直接跳过（更新日等俩小时没意义）
        # 米游三件套：官方公告显示当前在维护窗口内时同样快速跳过；桥接层会按公告
        # 开服时间（+5 分钟）安排动态补跑，不再靠固定 11:05 猜。
        # 更新中快速跳过：异环看 ok-nte 日志更新行 + 官方维护窗口，米游系/鸣潮/
        # 暖暖只看官方公告。策略由 games 注册表的 progress_hint 提供。
        from ...games import get_profile

        progress_hint = None
        profile = get_profile(app_name)
        if profile is not None:
            try:
                progress_hint = profile.build_progress_hint(self.logger)
            except Exception:
                progress_hint = None
        game_snapshot, wait_reason = self._wait_for_game_process_snapshot(
            app_name,
            config,
            launch_config,
            launch_started_at,
            runtime_processes,
            script_choice=script_choice,
            progress_hint=progress_hint,
        )
        if game_snapshot is None:
            if self._task_abort_requested():
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
                return False, 0, "user_stop"
            if wait_reason == "updating":
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
                return False, 0, "updating"
            if wait_reason == "script_exited":
                # 脚本引擎提前退出：真因已定位（引擎没起来），别再报「启动超时」
                # 掩盖现场；直接按脚本早退收口。
                self.logger.error(
                    '[%s] 脚本引擎已提前退出（启动参数或依赖问题），未能拉起游戏进程', game_display
                )
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
                return False, 0, "script_exited"
            configured_name = str(config.get("game", {}).get("process_name", "") or "").strip()
            if configured_name:
                self.logger.error('进程未启动: %s', configured_name)
            else:
                self.logger.error("自动识别游戏进程失败")
            self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
            return False, 0, "launch_timeout"

        if launch_config.get("post_launch_click_game"):
            self._click_game_window_after_launch(
                launch_config,
                game_display,
                preferred_snapshot=game_snapshot,
                click_reason="检测到游戏进程后，再次尝试切回游戏窗口",
            )
        last_log = start_time
        monitor_timeout = config["timeouts"]["monitor"]
        game_closing_since = 0.0
        game_window_seen = False

        # 脚本报错监控：脚本（如 March7th Assistant）任务失败后可能停留在界面不再退出，
        # 若只等游戏退出会空转到监控超时。通过日志关键字提前止损。
        error_watchers = ac().build_script_error_watchers(config, self.logger)
        for watcher in error_watchers:
            self.logger.info(
                '[脚本日志监控] 开始监控 %s 报错日志: %s (关键字: %s)', watcher.name, watcher.log_dir, '、'.join(watcher.error_keywords)
            )

        if launch_config.get("_periodic_direct"):
            self.logger.info(
                '[%s] 调度层专用单任务：不走日常报告门控，结果由脚本结果标记复核', game_display
            )

        # 蓝色星原：收菜「上限已满」确认弹窗由守卫点掉（ok-ap 自己不认这个框，
        # 空等 20s 就会整轮中止）。其它游戏 no-op。
        self._start_ap_popup_guard(app_name, game_snapshot)
        # 蓝色星原：同一时段旁路读「日常活跃度」（只读，供日报补一行）。其它游戏 no-op。
        self._start_azur_activity_probe(app_name, game_snapshot)

        while ac().time.time() - start_time < monitor_timeout:
            if self._task_abort_requested():
                self.logger.info("检测到快捷键终止请求，结束当前任务")
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
                duration = int(ac().time.time() - start_time)
                return False, duration, "user_stop"

            for watcher in error_watchers:
                error_line = watcher.poll_new_errors()
                if error_line:
                    self.logger.error(
                        '[%s] [%s] 检测到脚本报错，提前结束任务: %s', game_display, watcher.name, error_line[:160]
                    )
                    self._capture_monitor_evidence(
                        app_name, game_display, "script_error", start_time,
                        detail=error_line[:160],
                    )
                    self._kill_related_processes(
                        config,
                        script_pid=script_pid,
                        include_game=True,
                        include_script=True,
                        runtime_processes=runtime_processes,
                    )
                    duration = int(ac().time.time() - start_time)
                    return False, duration, "script_error"

            # 统一轮询 TaskRun 上挂载的所有任务级监控器（含 BetterGI 卡等待主界面
            # 停滞检测：2026-12-03 #629，特征行置位 + 日志停滞超阈值即提前强杀，
            # 失败判进统一重试）。
            run = getattr(self, "_current_run", None)
            if run is not None:
                for monitor, abort_reason in run.poll_monitors():
                    end_reason = getattr(monitor, "end_reason", "monitor_abort")
                    label = getattr(monitor, "label", type(monitor).__name__)
                    self.logger.error(
                        '[%s] %s，提前结束任务: %s', game_display, label, abort_reason
                    )
                    self._capture_monitor_evidence(
                        app_name, game_display, end_reason, start_time,
                        detail=abort_reason,
                    )
                    self._kill_related_processes(
                        config,
                        script_pid=script_pid,
                        include_game=True,
                        include_script=True,
                        runtime_processes=runtime_processes,
                    )
                    duration = int(ac().time.time() - start_time)
                    return False, duration, end_reason

            # 原神重跑缩短（2026-12-18 用户口径）：当天已经跑过一遍（首轮失败后的
            # 重试 / 手动再跑），这次只为把委托奖励和探索派遣领掉——狗粮每天只能
            # 捡一次，第二遍跟着捡纯属白等。两项都有结论就立刻收工，成败交给事后
            # _apply_bettergi_verdict（两项都拿到 → 判成功；有跳过项 → 如实失败）。
            # 只打日志、不落失败取证：这是"按计划提前结束"，不是事故现场。
            bettergi_monitor = self.active_bettergi_monitor
            if bettergi_monitor is not None:
                retry_done_reason = bettergi_monitor.poll_retry_claims_done()
                if retry_done_reason:
                    self.logger.info('[%s] %s', game_display, retry_done_reason)
                    self._kill_related_processes(
                        config,
                        script_pid=script_pid,
                        include_game=True,
                        include_script=True,
                        runtime_processes=runtime_processes,
                    )
                    duration = int(ac().time.time() - start_time)
                    return True, duration, "genshin_retry_claims_done"

            current_game = runtime_processes.get("game")
            if current_game and not self._is_pid_running(current_game.pid):
                replacement = ac().ProcessSupervisor.find_process_snapshot(current_game.name, exact_name=True)
                if replacement is not None and replacement.pid != current_game.pid:
                    runtime_processes["game"] = replacement
                    self._log_detected_process("游戏进程", replacement, source="PID切换后重新识别")
                    ac().remember_process_snapshot(app_name, "game", replacement, script_choice=script_choice, logger=self.logger)
                    current_game = replacement

            # 游戏关闭宽限优化：仅当游戏曾可见、当前整个进程族已无可见窗口但进程仍存活时，
            # 才认为收到关闭指令后正在优雅关闭（存盘/清理）。超过宽限仍不退出则强制结束游戏与脚本进程树，
            # 避免进程在后台残留很久。启动期尚未出窗口（game_window_seen=False）不触发，防止误杀正在启动的游戏。
            duration = int(ac().time.time() - start_time)
            if current_game and self._is_pid_running(current_game.pid):
                has_window = self._game_family_has_visible_window(current_game.pid)
                if has_window:
                    if game_closing_since != 0.0:
                        self.logger.info('[%s] 游戏窗口再次出现，取消关闭宽限', game_display)
                    game_closing_since = 0.0
                    game_window_seen = True
                elif game_window_seen and force_kill_game_on_close:
                    if game_closing_since == 0.0:
                        game_closing_since = ac().time.time()
                        self.logger.info(
                            '[%s] 检测到游戏窗口已关闭，进入关闭宽限期 (%ss)，超时将强制结束进程', game_display, game_close_grace
                        )
                    elif ac().time.time() - game_closing_since >= game_close_grace:
                        self.logger.warning(
                            '[%s] 游戏收到关闭指令后超过 %ss 仍未退出，强制结束游戏与脚本进程树', game_display, game_close_grace
                        )
                        self._kill_related_processes(
                            config,
                            script_pid=script_pid,
                            include_game=True,
                            include_script=True,
                            runtime_processes=runtime_processes,
                        )
                        return duration >= ac().MIN_RUN_TIME, duration, "game_closing_forced"

            if current_game and launch_config.get("post_launch_click_game") and ac().time.time() < focus_guard_deadline:
                foreground_pid = self._foreground_window_pid()
                if foreground_pid != current_game.pid and ac().time.time() - last_focus_retry >= focus_retry_interval:
                    self._click_game_window_after_launch(
                        launch_config,
                        game_display,
                        preferred_snapshot=current_game,
                        click_reason="脚本启动后的焦点守护，尝试再次切回游戏窗口",
                    )
                    last_focus_retry = ac().time.time()

            if not current_game or not self._is_pid_running(current_game.pid):
                duration = int(ac().time.time() - start_time)
                # 层 1（2026-12-17 分层定案）：进程消失只校验「本次报告是否存在且
                # 时间新鲜」，不判 is_all_success。人肉关游戏/卡更新弹窗时脚本还没
                # 写本次报告，这一条足以挡住假成功；而边角任务天天失败（异环影院
                # 约会/异象家具、暖暖美鸭梨挖掘），拿"全部任务成功"当门控会把每次
                # 正常收工都判成失败并白烧一轮重试（当天 6 条全被打红）。
                gate_applies = daily_report_gate_applies(profile, launch_config)
                report = (
                    self._game_exit_report_fresh(app_name, profile, start_time)
                    if gate_applies else None
                )
                if gate_applies and report is None:
                    # 脚本常先关游戏再写汇总：宽限内继续等报告落盘，20s 仍没有
                    # 才认定这次没交作业（人肉关游戏/卡更新弹窗就是这种形态）。
                    deadline = ac().time.time() + ac().GAME_EXIT_REPORT_GRACE_SEC
                    while (
                        report is None
                        and ac().time.time() < deadline
                        and not self._task_abort_requested()
                    ):
                        self._watchdog_beat()
                        ac().time.sleep(2.0)
                        report = self._game_exit_report_fresh(app_name, profile, start_time)
                if gate_applies and report is None:
                    self.logger.error(
                        '[%s] 游戏进程已退出，但脚本本次没有产出报告，按未完成收口', game_display
                    )
                    self._capture_monitor_evidence(
                        app_name, game_display, "game_exited_unconfirmed", start_time,
                        detail="游戏进程消失但无本次报告",
                    )
                    self._kill_related_processes(
                        config,
                        script_pid,
                        include_game=False,
                        runtime_processes=runtime_processes,
                    )
                    return False, duration, "game_exited_unconfirmed"
                # 已解析的报告交给 _settle_task_result 复用（层 2/3 的明细与文案），
                # 不再为同一份日志读第二遍。
                self._game_exit_report_snapshot = report
                self.logger.info('游戏进程正常退出 (运行时间: %s分%s秒)', duration//60, duration%60)
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=False,
                    runtime_processes=runtime_processes,
                )
                return True, duration, "game_exited"

            if ac().time.time() - last_log > 300:
                elapsed = int((ac().time.time() - start_time) / 60)
                self.logger.info('游戏运行中 (已运行: %s分钟)', elapsed)
                last_log = ac().time.time()

            # 任务线程心跳：本循环每轮上报，看门狗据此判断任务线程是否卡死
            self._heartbeat.beat()

            ac().time.sleep(ac().CHECK_INTERVAL)
        duration = int(ac().time.time() - start_time)
        self.logger.warning('游戏监控超时 (运行: %s分%s秒)', duration//60, duration%60)
        self._capture_monitor_evidence(app_name, game_display, "timeout", start_time)
        self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
        return False, duration, "timeout"


    def _take_game_exit_report(self) -> Optional[Dict]:
        """取出并清空「本次游戏正常退出」时解析到的脚本报告（无则 None）。

        `_monitor_game` 写、`_settle_task_result` 读：两个出口之间只传这份
        解析结果，避免为同一份日志再读一遍。用 getattr 防御是因为测试桩常用
        `__new__` 绕过 __init__；取完即清，防止重试轮借到上一轮的明细。
        """
        report = getattr(self, "_game_exit_report_snapshot", None)
        self._game_exit_report_snapshot = None
        return report

