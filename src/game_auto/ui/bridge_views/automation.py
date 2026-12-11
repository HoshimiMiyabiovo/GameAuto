"""自动化（一条龙）视图：启动/停止、定时任务、更新补跑、薅羊毛。"""

import json
import logging
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Slot

from ...services.game_update_calendar import (
    CN_TZ,
    OPEN_BUFFER_MIN,
    UPDATE_RETRY_FILE,
    get_maintenance_state,
    get_update_info,
)
from .common import TONE_DANGER, TONE_INFO, TONE_RUNNING, TONE_SUCCESS, TONE_WARNING, logger

# ── 日报推迟上限（2026-12-02）────────────────────────────────────────────
# 背景：日报统一推迟到「当天所有批次 + 定时任务 + 更新补跑」结束后发送，
# 但待发报告只存内存（bridge._email_report），批次被补跑卡住时收尾永远到
# 不了，程序一关报告全丢——当天日报彻底丢失的形态（2026-12-02 异环启动器
# 卡死 40+ 分钟实锤）。两道保险：
#   1) 收尾推迟满 FORCE(2h) 仍没等到全部结束 → 先发缓冲；
#   2) 批次运行中推迟满 STUCK(30min)（批次卡在收尾补跑等内部步骤）→
#      30s tick 里兜发。
# 关机不参与强制发送，仍按原逻辑等全部任务结束。
EMAIL_FORCE_AFTER_SEC = 2 * 3600
EMAIL_STUCK_AFTER_SEC = 30 * 60


class AutomationView:
    """任务批处理、定时启动与更新补跑。"""
    # ── Automation slots ──────────────────────────────────────────

    @Slot()
    def loadAppList(self):
        """加载应用列表，更新 appListJson 属性。"""
        threading.Thread(target=self._load_app_list_backend, daemon=True).start()

    @Slot(str, bool, bool, bool)
    def startAutomation(self, apps_json: str, shutdown_on_finish: bool = False, email_on_finish: bool = False, force_rerun: bool = False):
        """启动自动化任务。apps_json: [{"app_key":"genshin","script_choice":"ok"}, ...]
        shutdown_on_finish: True 时，当天所有定时任务/更新补跑结束后 60 秒关机
        email_on_finish: True 时，当天所有任务结束后统一发送一封每日进度邮件
        force_rerun: True 时，跳过"今日已完成"检查，强制重新执行所有任务
        """
        try:
            targets = json.loads(apps_json)
        except json.JSONDecodeError:
            self._request_toast("参数解析失败", "#b04b44")
            return
        if not targets:
            self._request_toast("请先勾选至少一个任务", "#b66f1f")
            return
        # 同步占位：running 事件要等主线程处理，仅靠 _is_running 拦不住同一
        # 30s tick 内"定时任务 + 更新补跑"的两次启动。
        with self._run_lock:
            if self._is_running:
                busy = True
            else:
                busy = False
                self._is_running = True
                self._run_generation += 1
                # 审计 P1-4：WebUI 共享状态此前要等后台线程跑到 backend 里才
                # 置位，中间隔着秒级维护预检——这段时间 WebUI /run 的空闲检查
                # 仍会通过，双通道并发双开。现在锁内同步占位（队列细节由
                # backend 稍后覆盖），失败只降级不阻断本批。
                try:
                    from game_auto.ui.webui.state import set_running as _ws_set_running_early
                    _ws_set_running_early(True, source="gui")
                except Exception as exc:
                    logger.debug("[Bridge] 提前同步 WebUI 运行状态失败: %s", exc)
        if busy:
            # 2026-11-26 实跑事故：用户点的批次正撞上异环更新补跑（单 app、动辄
            # 20 分钟），旧实现只弹一句「已有任务在运行中」就丢掉请求，用户以为
            # 「补跑怎么又只有异环」。现在排队，当前批次结束后立刻接着跑。
            self._queue_user_batch(
                apps_json, shutdown_on_finish, email_on_finish, force_rerun
            )
            return
        # 用户手动点"开始"→解除停止闸门，恢复定时任务/更新补跑的自动触发
        self._auto_run_paused = False
        if not shutdown_on_finish:
            self._shutdown_pending = False
            self._shutdown_deferred = False
        # 新任务开始时清空旧日志，避免多任务日志混杂导致时间错乱
        self.clearLog()
        self.isRunningChanged.emit(True)
        threading.Thread(
            target=self._run_automation_backend,
            args=(targets, force_rerun, bool(email_on_finish), bool(shutdown_on_finish)),
            daemon=True,
        ).start()

    def _queue_user_batch(
        self, apps_json: str, shutdown: bool, email: bool, force_rerun: bool
    ) -> None:
        """用户点开始时已有批次在跑：把这次请求排进队列，结批后自动开始。

        只保留最后一次点击（用户连点两下以最新勾选为准），避免跑完一批又跑
        一批旧选择。日志留一行，事后能从 auto_runner.log 看出「用户点了但被排
        队」，而不是凭空消失。
        """
        self._pending_user_batch = {
            "apps": apps_json,
            "shutdown": bool(shutdown),
            "email": bool(email),
            "force_rerun": bool(force_rerun),
        }
        logger.info("[Bridge] 已有任务运行中，用户批次已排队（结批后自动开始）: %s", apps_json)
        self._request_toast("当前任务运行中，这批已排队：本轮结束后自动开始", "#b66f1f")

    def _take_pending_user_batch(self):
        """取出并清空排队的用户批次（没有则返回 None）。"""
        pending = getattr(self, "_pending_user_batch", None)
        self._pending_user_batch = None
        return pending

    def _drain_pending_user_batch(self) -> bool:
        """结批后启动排队的用户批次；有排队的返回 True。

        返回 True 时调用方应跳过「排队中的定时任务」——用户手动点的批次优先。
        """
        pending = self._take_pending_user_batch()
        if not pending:
            return False
        logger.info("[Bridge] 上轮结束，执行排队的用户批次")
        self.startAutomation(
            pending.get("apps") or "[]",
            pending.get("shutdown", False),
            pending.get("email", False),
            pending.get("force_rerun", False),
        )
        return True

    @Slot()
    def stopAutomation(self):
        """请求停止当前自动化任务，并暂停后续自动补跑（直到用户再次点开始）。"""
        first_stop = not getattr(self, "_auto_run_paused", False)
        self._auto_run_paused = True
        # 排队中的定时任务一并取消：停止就应该停下来，不能等本轮结束再自己开
        try:
            self._pending_scheduled.clear()
        except Exception:
            pass
        if self._controller:
            self._controller.stop_current_task = True
            logger.info("[Bridge] 用户请求停止任务（已暂停定时任务/更新补跑）")
            if first_stop:
                self._request_toast("正在停止当前任务，并暂停后续自动补跑", "#b66f1f")
        else:
            self._request_toast("没有运行中的任务", "#6d6257")
        # 同步停止 WebUI 侧控制器，保证 WebUI 发起的任务也能被 GUI 停止
        try:
            from game_auto.ui.webui.state import get_controller as _ws_get_ctrl
            try:
                _ws_ctrl = _ws_get_ctrl()
                if _ws_ctrl is not None:
                    _ws_ctrl.stop_current_task = True
            except Exception as exc:
                logger.debug("[Bridge] 同步 WebUI 控制器停止标志失败: %s", exc)
        except Exception as exc:
            logger.debug("[Bridge] 停止 WebUI 侧任务失败: %s", exc)
        try:
            from game_auto.ui.webui.state import update_queue_state, get_run_status
            st = get_run_status()
            cur = st.get("current") or {}
            if cur.get("app_key"):
                update_queue_state(cur["app_key"], "stopped", "用户停止")
        except Exception as exc:
            logger.debug("[Bridge] 标记 WebUI 队列停止状态失败: %s", exc)

    @Slot()
    def cancelShutdown(self):
        """取消已计划的自动关机（shutdown /a）。"""
        self._shutdown_pending = False
        self._shutdown_deferred = False
        if not self._shutdown_scheduled:
            return
        try:
            completed = subprocess.run(
                ["shutdown", "/a"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                capture_output=True,
                timeout=10,
            )
            rc = completed.returncode
        except Exception as exc:
            logger.warning("[Bridge] 调用 shutdown /a 失败: %s", exc)
            self._request_toast(f"取消关机失败: {exc}", "#b04b44")
            return
        self._shutdown_scheduled = False
        logger.info("[Bridge] 用户已取消自动关机 (rc=%s)", rc)
        self._request_toast("已取消自动关机", "#2f7d4a")

    @Slot(str)
    def saveLaunchPreferences(self, prefs_json: str):
        """保存启动偏好。prefs_json: [{"app_key":"genshin","enabled":true,"script_choice":"ok"}, ...]"""
        try:
            prefs = json.loads(prefs_json)
        except json.JSONDecodeError:
            self._request_toast("参数解析失败", "#b04b44")
            return
        threading.Thread(
            target=self._save_preferences_backend,
            args=(prefs,),
            daemon=True,
        ).start()

    @Slot()
    def reloadConfig(self):
        """重新读取配置文件并刷新应用列表。"""
        threading.Thread(target=self._load_app_list_backend, daemon=True).start()

    @Slot(str)
    def reorderApps(self, order_json: str):
        """保存任务显示/执行顺序。order_json: app_key 数组（按新顺序）。

        复用既有 app_config.json 的 app_order 持久化机制，刷新运行时配置后重载列表；
        enabled/script_choice 来自 DB 偏好，重载后会保留。
        """
        try:
            order = json.loads(order_json)
        except json.JSONDecodeError:
            self._request_toast("排序参数解析失败", "#b04b44")
            return
        if not isinstance(order, list) or not all(isinstance(k, str) for k in order):
            self._request_toast("排序参数格式错误", "#b04b44")
            return
        try:
            from ...settings import APP_ORDER, manager as cfg_manager
            # 仅保留已知 app_key，并补入缺失项，避免配置被截断导致任务消失
            known = set(APP_ORDER)
            cleaned = [k for k in order if k in known]
            for k in APP_ORDER:
                if k not in cleaned:
                    cleaned.append(k)
            cfg_manager.update_app_order(cleaned)
            self._request_toast("任务顺序已保存", "#2f7d4a")
            # 刷新并重载列表（异步，避免阻塞 UI 线程）
            threading.Thread(target=self._load_app_list_backend, daemon=True).start()
        except Exception as exc:
            logger.exception("[Bridge] 保存任务顺序失败")
            self._request_toast(f"保存顺序失败: {exc}", "#b04b44")

    @Slot(result=str)
    def loadPostRunPrefs(self) -> str:
        """加载"完成后操作"的持久化偏好。返回 JSON: {"email":bool,"shutdown":bool}"""
        try:
            from ...settings import manager as cfg_manager
            cfg = cfg_manager.load()
            prefs = cfg.get("post_run") or {}
            return json.dumps({
                "email": bool(prefs.get("email_on_finish", False)),
                "shutdown": bool(prefs.get("shutdown_on_finish", False)),
            }, ensure_ascii=False)
        except Exception:
            return '{"email":false,"shutdown":false}'

    # ── 薅羊毛集合 slots ─────────────────────────────────────────

    _WOOL_FLOW_META = {
        "MINIMAX": "MiniMax Code 每日签到",
        "WORKBUDDY": "WorkBuddy 每日领取",
        "TRAE": "Trae CN 每日签到",
        "QODER": "Qoder 每日积分领取",
        "TELEAGENT": "TeleAgent 每日签到",
        "CODEARTS": "码道Agent Space 每日领取",
        "ASTUDIO": "AStudio 每日福利领取",
        "DUMATE": "DuMate 每日福利",
        "RACCOON": "商汤小浣熊 每日积分",
        "DOUBAOWORK": "豆包工作 每日打开",
        "LINGXI": "灵犀AI助手 每日算力豆",
    }

    @Slot(result=str)
    def getWoolFlows(self) -> str:
        """返回薅羊毛集合的执行列表（key/名称/启用状态/路径就绪状态）。"""
        import glob as _glob
        import os as _os
        from ...runtime.foreground_flow_runner import _load_flow_config
        from ...runtime.background_template_runner import WOOL_FLOW_KEYS
        from ...settings import manager as cm

        overrides = cm.load().get("flow_exe_paths") or {}
        flows = []
        for key in WOOL_FLOW_KEYS:
            cfg = _load_flow_config(key) or {}
            exe = str(overrides.get(key) or "").strip()
            exe_ready = bool(exe) and bool(
                _os.path.exists(exe) or _glob.glob(exe)
            )
            flows.append({
                "key": key,
                "name": self._WOOL_FLOW_META.get(key, key),
                "enabled": bool(cfg.get("enabled", True)),
                "close_on_finish": bool(cfg.get("close_process_on_finish", True)),
                "exe_ready": exe_ready,
                "exe_path": exe,
            })
        return json.dumps(flows, ensure_ascii=False)

    def _save_wool_flow_field(self, flow_key: str, field: str, value: bool, log_label: str):
        """写本地 flow_configs.json 中薅羊毛子流程的布尔字段（读改写全程持锁）。"""
        try:
            from ...settings.paths import ensure_flow_config_path, FLOW_CONFIG_LOCK
            from ...settings.manager import atomic_write_json
            path = ensure_flow_config_path()
            with FLOW_CONFIG_LOCK:
                with open(path, encoding="utf-8") as f:
                    all_cfg = json.load(f)
                section = all_cfg.get(flow_key)
                if not isinstance(section, dict):
                    self.emit_event("toast", message=f"未知流程: {flow_key}", color="#b04b44")
                    return
                section[field] = bool(value)
                atomic_write_json(path, all_cfg)
            logger.info("[Bridge] 薅羊毛流程 %s %s: %s", flow_key, log_label, value)
        except Exception as exc:
            logger.exception("[Bridge] 保存薅羊毛流程%s失败", log_label)
            self.emit_event("toast", message=f"保存失败: {exc}", color="#b04b44")

    @Slot(str, bool)
    def saveWoolFlowEnabled(self, flow_key: str, enabled: bool):
        """切换薅羊毛子流程的启用状态（写 flow_configs.json 的 enabled）。"""
        self._save_wool_flow_field(flow_key, "enabled", enabled, "启用状态")

    @Slot(str, bool)
    def saveWoolFlowCloseOnFinish(self, flow_key: str, close_on_finish: bool):
        """切换「任务完成后关闭程序」（写 flow_configs.json 的 close_process_on_finish）。"""
        self._save_wool_flow_field(flow_key, "close_process_on_finish", close_on_finish, "完成后关闭")

    @Slot()
    def runWoolCollection(self):
        """运行薅羊毛集合（后台线程，仅执行启用的子流程）。

        当日已经 ✅ 的子流程不再重跑（2026-12-12）：一个项挂了，二次运行只补
        没跑成的那些，不用把十来个已签到的再走一遍。

        审计 P1-4 同款修复：旧实现「无锁查 _is_running → spawn 线程 → 线程内
        才置位」，双击（或与正式批次）都能穿过检查；finally 又无条件清
        isRunning，wool 先结束会把正在跑的批次"关掉"。现在锁内进入即占位 +
        代际号持有者校验，只有自己仍是最新一轮时才复位。
        """
        self._start_wool_run(None, "薅羊毛集合")

    @Slot()
    def runWoolFailedOnly(self):
        """只重跑今天没跑成的项（真失败 / 客户端更新跳过 / 被停止）。

        清单来自当日账本 `runtime/wool_progress.py`；今天没有欠账就只弹一条
        提示，不空跑一遍集合。
        """
        from ...runtime.background_template_runner import pending_wool_keys

        try:
            keys = pending_wool_keys()
        except Exception as exc:  # noqa: BLE001 - 账本读失败按"无欠账"提示，不误启动
            logger.warning("[Bridge] 读薅羊毛待补跑项失败: %s", exc)
            keys = []
        if not keys:
            self.emit_event("toast", message="今天没有要重跑的项（都已成功或已禁用）", color="#2f7d4a")
            return
        self._start_wool_run(keys, f"重跑未完成项（{len(keys)} 项）")

    @Slot(str)
    def runWoolSingle(self, flow_key: str):
        """单跑一个薅羊毛子流程（手工点某一项失败/想验一项时用）。"""
        from ...runtime.background_template_runner import WOOL_FLOW_KEYS

        key = str(flow_key or "").strip().upper()
        if key not in WOOL_FLOW_KEYS:
            self.emit_event("toast", message=f"未知流程: {flow_key}", color="#b04b44")
            return
        self._start_wool_run([key], f"单跑 {key}")

    @Slot(result=str)
    def getWoolDailyState(self) -> str:
        """今日各子流程结论（JSON）：{date, flows:{KEY:{status,ts,message}}, pending:[KEY]}。"""
        from ...runtime import wool_progress
        from ...runtime.background_template_runner import pending_wool_keys

        try:
            state = wool_progress.load_state()
            flows = state.get("flows") or {}
            try:
                pending = pending_wool_keys()
            except Exception as exc:  # noqa: BLE001 - 挑项失败就只少个数字，不挡显示
                logger.debug("[Bridge] 挑薅羊毛待补跑项失败: %s", exc)
                pending = []
            return json.dumps(
                {
                    "date": state.get("date") or "",
                    "flows": flows,
                    "pending": pending,
                },
                ensure_ascii=False,
            )
        except Exception as exc:  # noqa: BLE001 - UI 显示用，读不到就当没有账本
            logger.debug("[Bridge] 读薅羊毛当日账本失败: %s", exc)
            return '{"date":"","flows":{},"pending":[]}'

    def _start_wool_run(self, flow_keys, title: str):
        """锁内占位 + 起后台线程（代际号持有者校验见 _run_wool_backend）。"""
        with self._run_lock:
            if self._is_running:
                self.emit_event("toast", message="有任务正在运行，请先等待完成", color="#b66f1f")
                return
            self._is_running = True
            self._run_generation += 1
            wool_generation = self._run_generation
        self.isRunningChanged.emit(True)
        threading.Thread(
            target=self._run_wool_backend,
            args=(wool_generation, flow_keys, title),
            daemon=True,
        ).start()

    def _run_wool_backend(self, wool_generation: int, flow_keys=None, title: str = "薅羊毛集合"):
        try:
            self.emit_event("status", title="正在运行", body=f"{title}执行中", tone=TONE_RUNNING)
            # isRunning 属性与 _is_running 同源：runWoolCollection 已在锁内置位并
            # 发过 isRunningChanged，这里不再重复置位（双击竞态的根因就是置位太晚）
            try:
                from game_auto.ui.webui.state import set_running as _ws_set_running_w, logger as _ws_logger_w
                _ws_set_running_w(True, queue=[{"app_key": "WoolFlow", "display_name": "薅羊毛集合", "script_choice": "", "state": "running"}], source="gui")
                _ws_logger_w.info("[WebUI][运行] GUI 发起薅羊毛")
            except Exception as exc:
                logger.debug("[Bridge] 同步 WebUI 薅羊毛启动状态失败: %s", exc)
            from ...runtime.background_template_runner import (
                run_wool_background,
                run_wool_flow_background,
            )
            # 停止链路（2026-12-11 事故）：wool 集合此前不传 stop_check，点停止
            # 后集合与子流程都感知不到，一直跑到集合末尾。这里读主 controller 的
            # 停止标志——stopAutomation 写的就是它，同进程直接可读。
            stop_check = lambda: bool(getattr(self._controller, "stop_current_task", False))  # noqa: E731
            if flow_keys:
                # 显式给了子流程清单（只重跑未完成项 / 单跑一项）：按清单执行，
                # 不套 skip_done_today——用户点名要跑的项即使今天成功过也要跑。
                ok, msg = run_wool_flow_background(
                    logger, list(flow_keys), stop_check=stop_check
                )
            else:
                # 整集合：当日已成功的不再重跑，只补没跑成的项（2026-12-12）。
                ok, msg = run_wool_background(
                    logger, stop_check=stop_check, skip_done_today=True
                )
            for line in msg.split("；"):
                if line.strip():
                    self.emit_event("log", message=line)
            self.emit_event(
                "status",
                title="运行结束",
                body=f"{title}完成" if ok else f"{title}有失败项",
                tone=TONE_SUCCESS if ok else TONE_DANGER,
            )
            self.emit_event(
                "toast",
                message=f"{title}全部成功" if ok else f"{title}有失败项，详见日志",
                color="#2f7d4a" if ok else "#b04b44",
            )
            try:
                from game_auto.ui.webui.state import release_running as _ws_release_w2, set_last_result as _ws_set_last_w2
                _ws_set_last_w2([msg], [])
                _ws_release_w2("gui")
            except Exception as exc:
                logger.debug("[Bridge] 同步 WebUI 薅羊毛结果失败: %s", exc)
        except Exception as exc:
            logger.exception("[Bridge] 薅羊毛集合执行失败")
            self.emit_event("status", title="运行失败", body=str(exc), tone=TONE_DANGER)
            self.emit_event("toast", message=f"薅羊毛集合失败: {exc}", color="#b04b44")
            try:
                from game_auto.ui.webui.state import release_running as _ws_release_w3, set_last_result as _ws_set_last_w3
                _ws_set_last_w3([f"薅羊毛失败: {exc}"], [])
                _ws_release_w3("gui")
            except Exception as sync_exc:
                logger.debug("[Bridge] 同步 WebUI 薅羊毛失败状态失败: %s", sync_exc)
        finally:
            # 持有者校验复位（审计 P1-4）：若 wool 期间有新批次启动（代际号已
            # 前进），绝不把别人的运行态清掉——旧实现无条件清 isRunning，
            # wool 先结束会把正在跑的批次"关掉"
            with self._run_lock:
                is_owner = self._run_generation == wool_generation
                if is_owner:
                    self._is_running = False
            if is_owner:
                self.isRunningChanged.emit(False)
            try:
                from game_auto.ui.webui.state import release_running as _ws_release_w4
                # 仅当 WebUI 运行态仍归属本 GUI 会话时才清（source=webui 的
                # 批次不受影响）
                _ws_release_w4("gui")
            except Exception as exc:
                logger.debug("[Bridge] 复位 WebUI 运行状态失败: %s", exc)

    def _run_automation_backend(
        self,
        targets: List[Dict],
        force_rerun: bool = False,
        email_on_finish: bool = False,
        shutdown_on_finish: bool = False,
    ):
        """后台执行自动化任务。

        收尾兜底（重要）：邮件与自动关机放在 finally 里，无论任务正常结束、
        失败还是抛出未捕获异常，只要开关打开就必须执行。
        2026-09-29 中午事故：CJ 抛 FailSafeException 穿透 run_task_batch，
        邮件+关机代码在 try 主体里被整体跳过 → 挂机跑完没关机。
        """
        result = None
        run_error: Optional[Exception] = None
        scheduled_shutdown = False
        try:
            controller = self._get_controller()
            self.emit_event("status", title="正在运行", body="自动化任务已启动", tone=TONE_RUNNING)
            self.emit_event("running", value=True)

            target_apps = [(t["app_key"], t.get("script_choice") or None) for t in targets]
            from ...settings import get_app_display_name, get_script_display_name

            # 开批前预检：公告维护窗口内的游戏不启动脚本，直接从本批剔除，
            # 按公告开服时间排队补跑；其余游戏照常执行。
            runnable_apps, deferred_apps = self._split_maintenance_targets(target_apps)
            deferred_keys = {d["app_key"] for d in deferred_apps}
            for d in deferred_apps:
                display = get_app_display_name(d["app_key"])
                open_dt = d["state"].get("open_at_dt")
                open_txt = open_dt.strftime("%H:%M") if open_dt else "?"
                logger.info(
                    "[更新预检] %s 维护中，本批不启动，已排队 %s 开服后补跑",
                    display, open_txt,
                )
                self.emit_event(
                    "log",
                    message=f"[更新预检] {display} 维护中，已排队到 {open_txt} 开服后补跑",
                )
            if deferred_apps:
                self._request_toast(
                    f"{len(deferred_apps)} 个游戏更新中，已从本批剔除并排队补跑",
                    "#b66f1f",
                )
            if not runnable_apps:
                logger.info("[更新预检] 全部目标游戏均在维护中，本批不启动游戏脚本")
                self.emit_event(
                    "log",
                    message="[更新预检] 全部目标游戏均在维护中，已全部排队到开服后补跑",
                )

            # 构建队列列表
            queue_items = []
            for app_key, script_choice in target_apps:
                display = get_app_display_name(app_key)
                script_label = get_script_display_name(app_key, script_choice)
                queue_items.append({
                    "app_key": app_key,
                    "task_name": f"{display}({script_label})",
                    "script_label": script_label,
                    "state": "已排队（更新）" if app_key in deferred_keys else "待执行",
                })
            self.emit_event("queue_list", items=queue_items)
            # 同步到 WebUI 共享状态，保证 WebUI 能看到 GUI 发起的任务
            try:
                from game_auto.ui.webui.state import set_running as _ws_set_running, update_queue_state as _ws_upd, set_last_result as _ws_set_last, logger as _ws_logger
                # 转换为 WebUI 队列格式
                ws_queue = []
                for it in queue_items:
                    ws_queue.append({
                        "app_key": it["app_key"],
                        "display_name": it["task_name"],
                        "script_choice": it.get("script_label", ""),
                        "state": "pending",
                    })
                _ws_set_running(True, queue=ws_queue, source="gui")
                for app_key in deferred_keys:
                    _ws_upd(app_key, "skipped", "更新中，已排队补跑")
                _ws_logger.info("[WebUI][运行] GUI 发起任务 %s", ", ".join([q["app_key"] for q in ws_queue]))
            except Exception as exc:
                logger.debug("[Bridge] 同步 WebUI 任务启动状态失败: %s", exc)

            from ...runtime.task_batch_runner import run_task_batch, TaskBatchHooks

            def on_before_app(app_key, script_choice, display_name):
                # 批次内「最近任务动静」基准（2026-12-03）：卡死兜底用它判断
                # 批次是否 30 分钟没有任何任务开始/结束事件
                self._email_last_progress_ts = time.time()
                self.emit_event("queue_state", app_key=app_key, state="运行中")
                self.emit_event("queue_list_update", app_key=app_key, state="运行中")
                self.emit_event("status", title="正在运行",
                                body=f"正在执行: {display_name}",
                                tone=TONE_RUNNING)
                try:
                    from game_auto.ui.webui.state import update_queue_state as _ws_upd2
                    _ws_upd2(app_key, "running", display_name)
                except Exception as exc:
                    logger.debug("[Bridge] 同步 WebUI 队列运行状态失败: %s", exc)

            def on_after_app(result):
                app_key = result.app_key if hasattr(result, "app_key") else ""
                result_state = getattr(result, "state", "")
                if result_state == "skipped":
                    ui_state = "已跳过"
                elif result.success:
                    ui_state = "已完成"
                else:
                    ui_state = "失败"
                self.emit_event("queue_state", app_key=app_key, state=ui_state)
                self.emit_event("queue_list_update", app_key=app_key, state=ui_state)
                try:
                    from game_auto.ui.webui.state import update_queue_state as _ws_upd3
                    # 映射到 WebUI 状态
                    ws_state = "completed" if result.success else "failed"
                    if result_state == "skipped":
                        ws_state = "skipped"
                    elif result_state == "stopped":
                        ws_state = "stopped"
                    _ws_upd3(app_key, ws_state, getattr(result, "message", ""))
                except Exception as exc:
                    logger.debug("[Bridge] 同步 WebUI 队列完成状态失败: %s", exc)
                try:
                    self._handle_update_retry_result(result)
                except Exception:
                    logger.warning("[更新补跑] 处理任务结果失败", exc_info=True)
                # 实时缓冲单任务报告行（2026-12-03）：旧实现报告只在批次收尾
                # finally 一次性灌入，批次中途卡死（如异环启动器）时缓冲恒为空，
                # 30min 兜发根本无内容可发（当天日报再丢的根因）。现在每个任务
                # 结束就把它的 report_lines 灌入日报缓冲；批次正常收尾时整批
                # report 会再次 extend，重复行由发送时的 dict.fromkeys 去重。
                task_lines = list(getattr(result, "report_lines", None) or [])
                if task_lines:
                    with self._email_send_lock:
                        self._email_report.extend(task_lines)
                self._email_last_progress_ts = time.time()

            hooks = TaskBatchHooks(
                on_before_app=on_before_app,
                on_after_app=on_after_app,
            )

            # 批次开始即起算「最近任务动静」；启动前签到阶段也算动静
            self._email_last_progress_ts = time.time()
            result = run_task_batch(
                controller,
                runnable_apps,
                hooks=hooks,
                force_rerun=force_rerun,
            )
        except Exception as exc:
            run_error = exc
            logger.exception("[Bridge] 自动化执行失败")
        finally:
            # 一条龙：邮件和关机是两个独立动作；邮件异步发送不阻塞 UI。
            # 无论上面成功、失败还是异常，这里都要执行（收尾兜底）。
            report = list(result.report) if result is not None else []
            warnings = list(result.warnings) if result is not None else []
            if run_error is not None:
                report = report + [f"❌ 任务异常中断（收尾兜底已执行）: {run_error}"]

            for line in report:
                self.emit_event("log", message=line)
            for warning in warnings:
                self.emit_event("log", message=f"[警告] {warning}")

            # 邮件/关机统一延迟到"当天所有批次 + 定时任务 + 更新补跑"结束后
            # 各执行一次：按批次各自发会重复发日报，共享开关也会被后续批次覆盖。
            if email_on_finish:
                self._email_pending = True
            if self._email_pending:
                # 与 hook 实时缓冲/兜发清空共用一把锁：extend 与「复制后清空」
                # 交错时行可能丢进旧列表（2026-12-03 起所有缓冲写入统一上锁）
                with self._email_send_lock:
                    self._email_report.extend(report)
                    self._email_warnings.extend(warnings)
            if shutdown_on_finish:
                self._shutdown_pending = True

            pending_total = (
                len(self._unfired_scheduled_today())
                + len(self._pending_update_retries())
            )
            if pending_total:
                if self._email_pending or self._shutdown_pending:
                    self._shutdown_deferred = self._shutdown_pending
                    # 2026-12-02：推迟满上限就先发掉已累积的日报，不再无限等。
                    now_ts = time.time()
                    if self._email_pending and self._email_deferred_since is None:
                        self._email_deferred_since = now_ts
                    deferred_age = (
                        now_ts - self._email_deferred_since
                        if self._email_deferred_since is not None
                        else 0.0
                    )
                    if self._email_pending and deferred_age >= EMAIL_FORCE_AFTER_SEC:
                        logger.info(
                            "[Bridge] 日报已推迟 %.0f 分钟（超过 %d 分钟上限），先发送已累积的报告，不再等待剩余 %d 个任务",
                            deferred_age / 60.0,
                            EMAIL_FORCE_AFTER_SEC // 60,
                            pending_total,
                        )
                        self._request_toast(
                            f"日报推迟已超 {EMAIL_FORCE_AFTER_SEC // 60} 分钟，先发送已累积的日报",
                            "#b66f1f",
                        )
                        self._send_pending_email_report()
                    else:
                        logger.info(
                            "[Bridge] 还有 %d 个定时任务/更新补跑未执行，邮件/关机推迟到全部结束",
                            pending_total,
                        )
                        self.emit_event(
                            "toast",
                            message=f"还有{pending_total}个定时任务/更新补跑未执行，邮件/关机将等全部结束后统一处理",
                            color="#b66f1f",
                        )
            else:
                if self._finalize_run_actions():
                    scheduled_shutdown = True

            # 一条龙结束后主动刷新每日进度，让 DailyView 立即看到今日记录
            try:
                self.loadDailyProgress()
            except Exception:
                logger.debug("[Bridge] 结束后刷新每日进度失败", exc_info=True)

            # 同步最终报告到 WebUI 共享状态
            try:
                from game_auto.ui.webui.state import set_running as _ws_set_running2, set_last_result as _ws_set_last2
                _ws_set_last2(report, warnings)
                _ws_set_running2(False)
            except Exception as exc:
                logger.debug("[Bridge] 同步 WebUI 任务结果失败: %s", exc)
            self.emit_event("finished", toast=True, shutdown_scheduled=scheduled_shutdown)
            if run_error is not None:
                self.emit_event("status", title="运行失败", body=str(run_error), tone=TONE_DANGER)
                self.emit_event("toast", message=f"执行失败: {run_error}", color="#b04b44")

    def _send_pending_email_report(self) -> Optional[threading.Thread]:
        """发送缓冲中的日报（有内容才发，发完清空缓冲）。

        2026-12-02 从 _finalize_run_actions 拆出：收尾路径（全部任务结束）、
        推迟上限（推迟满 2h）、卡死兜底（30s tick 里推迟满 30min）三处都需要
        在不动关机逻辑的前提下单独触发发送。

        防重复改为缓冲驱动：报告只在批次收尾 extend 一次、发送后立即清空、
        加锁防止收尾与兜底并发双发，同一批内容天然不会被发两次。旧行为是
        按 _email_sent_date 拦截——当天已发过就整批丢弃，后跑批次的报告
        永远发不出去；现在当天后续批次若有新报告会补一封续报。

        返回发送线程（缓冲为空返回 None）；关机需等它结束后再调度。
        """
        with self._email_send_lock:
            if not self._email_report and not self._email_warnings:
                return None
            report = list(dict.fromkeys(self._email_report))
            warnings = list(dict.fromkeys(self._email_warnings))
            self._email_pending = False
            self._email_report = []
            self._email_warnings = []
            self._email_deferred_since = None
            self._email_sent_date = time.strftime("%Y-%m-%d")
        generation = self._run_generation
        logger.info("[Bridge] 发送日报（累积报告 %d 行）", len(report))

        def _send_email_async(report=report, warnings=warnings):
            try:
                email_ok, email_error = self._send_daily_email_report(
                    automation_report=report,
                    automation_warnings=warnings,
                )
                if not email_ok:
                    self._email_sent_date = ""
                    self._request_toast(f"邮件发送失败：{email_error}", "#b66f1f")
                    logger.warning("[Bridge] 邮件发送失败: %s", email_error)
                    with self._email_send_lock:
                        # 发送失败的内容放回缓冲，等下一次收尾/兜底触发重试，
                        # 不再像旧实现那样直接丢掉
                        self._email_report = report + list(self._email_report)
                        self._email_warnings = warnings + list(self._email_warnings)
            except Exception:
                self._email_sent_date = ""
                with self._email_send_lock:
                    self._email_report = report + list(self._email_report)
                    self._email_warnings = warnings + list(self._email_warnings)
                logger.exception("[Bridge] 邮件发送异常")
            finally:
                # 发信前会实时刷新进度（最长 120s），关机必须等它结束，
                # 否则 60 秒关机可能抢在日报发出之前。
                # 2026-12-02：推迟上限兜发（满 2h/卡死 30min）时可能仍有
                # 定时任务/更新补跑没跑完，发完信要重新检查——未全部结束
                # 就不放行推迟的关机，保持推迟等下一次正常收尾。
                try:
                    remaining = (
                        len(self._unfired_scheduled_today())
                        + len(self._pending_update_retries())
                    )
                except Exception:
                    remaining = 0
                if remaining:
                    logger.info(
                        "[Bridge] 日报已先发，仍有 %d 个定时任务/更新补跑未结束，关机继续推迟",
                        remaining,
                    )
                    self._shutdown_deferred = self._shutdown_pending
                else:
                    self._schedule_pending_shutdown(generation)

        email_thread = threading.Thread(target=_send_email_async, daemon=True)
        email_thread.start()
        # GUI 退出清理按这个句柄做有界等待（os._exit 会跳过 daemon 线程）
        self._active_email_thread = email_thread
        return email_thread

    def _check_email_stuck(self) -> None:
        """日报卡死兜底（2026-12-02/12-03）：推迟满 30 分钟先发，两条触发线。

        ①收尾推迟态（2026-12-02）：批次已到收尾、因定时任务/更新补跑未结束
        而推迟（_email_deferred_since 已记录），推迟满 30min 兜发。

        ②批次中途卡死（2026-12-03 补）：批次卡在批次内部（如异环启动器
        「等待开始游戏」70 分钟）时，_run_automation_backend 的 finally 永远
        到不了，缓冲与推迟状态全都没建立——2026-12-02 版对此场景完全失明，
        12-03 日报再丢一次。判据改用任务动静：距最近一次任务开始/结束
        （on_before_app/on_after_app 刷新 _email_last_progress_ts）满
        EMAIL_STUCK_AFTER_SEC 且缓冲非空 → 兜发缓冲内容并在正文标注部分
        日报，批次收尾时续报补全量。正常长任务（>30min 无任务切换）会多收
        一封部分日报，属「宁可早发也不丢」的可接受代价。
        """
        if not self._is_running:
            return
        deferred_ts = self._email_deferred_since
        if deferred_ts is not None and self._email_pending:
            age = time.time() - deferred_ts
            if age < EMAIL_STUCK_AFTER_SEC:
                return
            buffered = len(self._email_report) + len(self._email_warnings)
            logger.info(
                "[Bridge] 批次仍在运行且日报已推迟 %.0f 分钟（超过 %d 分钟兜底线），先发送缓冲中的 %d 行报告",
                age / 60.0,
                EMAIL_STUCK_AFTER_SEC // 60,
                buffered,
            )
            self._request_toast(
                f"批次疑似卡住，日报推迟已超 {EMAIL_STUCK_AFTER_SEC // 60} 分钟，先发送已累积的日报",
                "#b66f1f",
            )
            self._send_pending_email_report()
            return
        # 批次中途卡死：无推迟状态时看「最近任务动静」，缓冲非空才发
        progress_ts = self._email_last_progress_ts
        if progress_ts is None or not (self._email_report or self._email_warnings):
            return
        age = time.time() - progress_ts
        if age < EMAIL_STUCK_AFTER_SEC:
            return
        buffered = len(self._email_report) + len(self._email_warnings)
        logger.info(
            "[Bridge] 批次 %.0f 分钟无任务开始/结束事件（疑似卡住），先发送缓冲中的 %d 行部分日报",
            age / 60.0,
            buffered,
        )
        self._request_toast(
            f"批次 {EMAIL_STUCK_AFTER_SEC // 60} 分钟无任务动静（疑似卡住），先发送部分日报",
            "#b66f1f",
        )
        with self._email_send_lock:
            self._email_report.insert(0, "⏳ 部分日报：批次仍在运行，收尾后另有完整日报")
        self._send_pending_email_report()

    def _finalize_run_actions(self) -> bool:
        """当天全部任务结束后统一收尾：发送缓冲日报、最多调度一次关机。"""
        email_thread = self._send_pending_email_report()
        if not self._shutdown_pending:
            return False
        if email_thread is not None:
            logger.info("[Bridge] 日报正在发送，发信完成后再调度关机")
            return False
        return self._schedule_pending_shutdown()

    def _schedule_pending_shutdown(self, generation: Optional[int] = None) -> bool:
        if not self._shutdown_pending:
            return False
        if generation is not None and generation != self._run_generation:
            logger.info("[Bridge] 新一轮任务已启动，取消旧批次的推迟关机")
            self._shutdown_pending = False
            self._shutdown_deferred = False
            return False
        if self._shutdown_deferred:
            logger.info("[Bridge] 推迟的关机现在执行（定时任务/更新补跑已全部结束）")
        self._shutdown_pending = False
        self._shutdown_deferred = False
        if self._shutdown_scheduled:
            return True
        if self._schedule_shutdown():
            self._request_toast("任务已完成，60 秒后将自动关机。", "#b66f1f")
            return True
        logger.warning("[Bridge] 自动关机调度失败，请检查权限或系统设置")
        return False

    def _schedule_shutdown(self, delay_sec: int = 60) -> bool:
        """调用 Windows shutdown 计划 60 秒后关机；成功返回 True。"""
        try:
            # 用 subprocess.run 替代 os.system：
            # 1) CREATE_NO_WINDOW 避免弹出 cmd.exe 黑框抢焦点
            # 2) subprocess 等待子进程期间释放 GIL，os.system 不释放，会卡住 UI 线程
            completed = subprocess.run(
                # /f 强制结束未响应程序，避免弹窗阻塞无人值守关机
                ["shutdown", "/s", "/f", "/t", str(int(delay_sec))],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                capture_output=True,
                timeout=10,
            )
            rc = completed.returncode
        except Exception as exc:
            logger.warning("[Bridge] 调用 shutdown /s 失败: %s", exc)
            return False
        # shutdown 返回 0 表示成功提交，1116/1190 表示已存在计划
        if rc not in (0, 1116, 1190):
            logger.warning("[Bridge] shutdown /s 返回非预期 rc=%s", rc)
            return False
        self._shutdown_scheduled = True
        self.shutdownScheduledChanged.emit()
        logger.info("[Bridge] 已计划 %s 秒后自动关机 (rc=%s)", delay_sec, rc)
        return True
