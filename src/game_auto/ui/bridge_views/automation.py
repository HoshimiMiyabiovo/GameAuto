"""自动化（一条龙）视图：启动/停止、定时任务、更新补跑、薅羊毛。"""

import json
import subprocess
import threading
import time
from typing import ClassVar, Dict, List, Optional

from PySide6.QtCore import Slot

from .common import TONE_DANGER, TONE_RUNNING, TONE_SUCCESS, logger

# ── 一条龙编排（2026-12-12 从本 mixin 抽出）────────────────────────────
# 批次预检/队列/执行在 services/automation_batch.py；日报推迟与关机决策在
# services/post_run.py。这里只保留「事件 → QML/WebUI」的翻译，GUI / WebUI /
# CLI 三个入口复用同一份服务，不再各写一套。
from ...services.automation_batch import BatchOutcome, BatchRunner, QueueItem
from ...services.post_run import (  # noqa: F401 - EMAIL_* 被既有套件从这里导入
    EMAIL_FORCE_AFTER_SEC,
    EMAIL_STUCK_AFTER_SEC,
    FinalizePlan,
    PostRunCoordinator,
)


def _failure_digest_fields(app_key: str, since_ts: float) -> Dict[str, object]:
    """失败任务的人话原因 + 截图（供「上次运行」卡片直接展示，不再让人翻日志）。

    读 flow_failures 里该任务本轮窗口内的记录（services/failure_digest），任何异常
    都只记 debug 返回空——摘要只是锦上添花，不能影响批次收尾上报。
    """
    try:
        from ...services.failure_digest import build_failure_digest

        digest = build_failure_digest(app_key, since_ts=since_ts)
        out: Dict[str, object] = {}
        if digest.get("reason"):
            out["reason"] = digest["reason"]
        if digest.get("shots"):
            out["shots"] = digest["shots"]
        return out
    except Exception as exc:
        logger.debug("[Bridge] 生成失败人话摘要失败(%s): %s", app_key, exc)
        return {}


class _BridgeBatchObserver:
    """把 BatchRunner 的事件翻成 QML 队列/日志与 WebUI 共享状态。"""

    def __init__(self, bridge):
        self.b = bridge

    # ── 队列 ──
    def on_queue(self, items: List[QueueItem]):
        b = self.b
        deferred = [it for it in items if it.state == "已排队（更新）"]
        b._current_run_trace = {
            "started_at": time.strftime("%H:%M"),
            "finished_at": "",
            "trigger": "手动运行",
            "status": "running",
            "items": [],
            "starts": {},
            "wall_starts": {},
        }
        b.emit_event("last_run_summary", data={
            "started_at": b._current_run_trace["started_at"],
            "finished_at": "",
            "trigger": "手动运行",
            "status": "running",
            "items": [],
        })
        b.emit_event("queue_list", items=[
            {
                "app_key": it.app_key,
                "task_name": it.task_name,
                "script_label": it.script_label,
                "state": it.state,
            }
            for it in items
        ])
        if deferred:
            b._request_toast(
                f"{len(deferred)} 个游戏更新中，已从本批剔除并排队补跑", "#b66f1f"
            )
        # 同步到 WebUI 共享状态，保证 WebUI 能看到 GUI 发起的任务
        ws_queue = [
            {
                "app_key": it.app_key,
                "display_name": it.task_name,
                "script_choice": it.script_choice or it.script_label,
                "state": "pending",
            }
            for it in items
        ]
        try:
            from game_auto.ui.webui.state import (
                set_running as _ws_set_running,
                update_queue_state as _ws_upd,
                logger as _ws_logger,
            )
            _ws_set_running(True, queue=ws_queue, source="gui")
            for it in deferred:
                _ws_upd(it.app_key, "skipped", "更新中，已排队补跑")
            _ws_logger.info(
                "[WebUI][运行] GUI 发起任务 %s",
                ", ".join(it.app_key for it in items),
            )
        except Exception as exc:
            logger.warning("[Bridge] 同步 WebUI 任务启动状态失败: %s", exc)

    def on_deferred(self, item: Dict):
        from ...settings import get_app_display_name

        state = item.get("state") or {}
        open_dt = state.get("open_at_dt")
        open_txt = open_dt.strftime("%H:%M") if open_dt else "?"
        display = get_app_display_name(item["app_key"])
        logger.info(
            "[更新预检] %s 维护中，本批不启动，已排队 %s 开服后补跑", display, open_txt
        )
        self.b.emit_event(
            "log", message=f"[更新预检] {display} 维护中，已排队到 {open_txt} 开服后补跑"
        )

    def on_all_deferred(self):
        logger.info("[更新预检] 全部目标游戏均在维护中，本批不启动游戏脚本")
        self.b.emit_event(
            "log", message="[更新预检] 全部目标游戏均在维护中，已全部排队到开服后补跑"
        )

    # ── 单任务 ──
    def on_app_started(self, app_key, script_choice, display_name):
        b = self.b
        trace = getattr(b, "_current_run_trace", None)
        if isinstance(trace, dict):
            trace.setdefault("starts", {})[app_key] = time.monotonic()
            # 失败人话摘要按墙上时钟切窗口查 flow_failures（monotonic 不能和库里的 ts 比）
            trace.setdefault("wall_starts", {})[app_key] = time.time()
        # 批次内「最近任务动静」基准：卡死兜底用它判断批次是否 30 分钟没动静
        b._post_run().note_progress()
        b.emit_event("queue_state", app_key=app_key, state="运行中")
        b.emit_event("queue_list_update", app_key=app_key, state="运行中")
        b.emit_event(
            "status", title="正在运行", body=f"正在执行: {display_name}", tone=TONE_RUNNING
        )
        try:
            from game_auto.ui.webui.state import update_queue_state as _ws_upd
            _ws_upd(app_key, "running", display_name)
        except Exception as exc:
            logger.debug("[Bridge] 同步 WebUI 队列运行状态失败: %s", exc)

    def on_app_finished(self, result):
        b = self.b
        app_key = result.app_key if hasattr(result, "app_key") else ""
        result_state = getattr(result, "state", "")
        if result_state == "skipped":
            ui_state = "已跳过"
        elif result.success:
            ui_state = "已完成"
        else:
            ui_state = "失败"
        b.emit_event("queue_state", app_key=app_key, state=ui_state)
        b.emit_event("queue_list_update", app_key=app_key, state=ui_state)
        trace = getattr(b, "_current_run_trace", None)
        if isinstance(trace, dict):
            starts = trace.get("starts") or {}
            started_mono = starts.pop(app_key, None)
            elapsed_sec = max(0, int(time.monotonic() - started_mono)) if started_mono is not None else 0
            since_ts = float((trace.get("wall_starts") or {}).pop(app_key, 0.0) or 0.0)
            display_name = getattr(result, "display_name", "") or app_key
            try:
                from ...settings import get_app_display_name
                display_name = get_app_display_name(app_key) or display_name
            except Exception as exc:
                logger.debug("[Bridge] 解析显示名失败(%s): %s", app_key, exc)
            item = {
                "app_key": app_key,
                "display_name": display_name,
                "state": ui_state,
                "elapsed_sec": elapsed_sec,
            }
            if ui_state == "失败":
                item.update(_failure_digest_fields(app_key, since_ts))
            trace.setdefault("items", []).append(item)
            b.emit_event("last_run_summary", data={
                "started_at": trace.get("started_at", ""),
                "finished_at": "",
                "trigger": trace.get("trigger", "手动运行"),
                "status": "running",
                "items": list(trace["items"]),
            })
        try:
            from game_auto.ui.webui.state import update_queue_state as _ws_upd
            ws_state = "completed" if result.success else "failed"
            if result_state == "skipped":
                ws_state = "skipped"
            elif result_state == "stopped":
                ws_state = "stopped"
            _ws_upd(app_key, ws_state, getattr(result, "message", ""))
        except Exception as exc:
            logger.debug("[Bridge] 同步 WebUI 队列完成状态失败: %s", exc)
        try:
            b._handle_update_retry_result(result)
        except Exception:
            logger.warning("[更新补跑] 处理任务结果失败", exc_info=True)
        # 实时缓冲单任务报告行：批次中途卡死时 30min 兜发也有内容可发
        b._post_run().buffer_task_lines(getattr(result, "report_lines", None))
        b._post_run().note_progress()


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
        self._start_automation_impl(
            apps_json,
            shutdown_on_finish=shutdown_on_finish,
            email_on_finish=email_on_finish,
            force_rerun=force_rerun,
            single_run=False,
        )

    def _start_automation_impl(
        self,
        apps_json: str,
        *,
        shutdown_on_finish: bool = False,
        email_on_finish: bool = False,
        force_rerun: bool = False,
        single_run: bool = False,
    ):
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
                apps_json, shutdown_on_finish, email_on_finish, force_rerun,
                single_run=single_run,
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
            kwargs={"single_run": bool(single_run)},
            daemon=True,
        ).start()

    def _queue_user_batch(
        self, apps_json: str, shutdown: bool, email: bool, force_rerun: bool,
        *, single_run: bool = False,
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
            "single_run": bool(single_run),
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
        self._start_automation_impl(
            pending.get("apps") or "[]",
            shutdown_on_finish=pending.get("shutdown", False),
            email_on_finish=pending.get("email", False),
            force_rerun=pending.get("force_rerun", False),
            single_run=pending.get("single_run", False),
        )
        return True

    @Slot()
    def stopAutomation(self):
        """请求停止当前自动化任务，并暂停后续自动补跑（直到用户再次点开始）。"""
        first_stop = not getattr(self, "_auto_run_paused", False)
        self._auto_run_paused = True
        # 排队中的定时任务一并取消：停止就应该停下来，不能等本轮结束再自己开。
        # _pending_scheduled 在 Bridge.__init__ 里初始化为 list，clear() 不会抛；
        # 原先包一层 except Exception: pass 只会把「属性缺失/被写坏」这类真 bug 一起吞掉。
        self._pending_scheduled.clear()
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
            from ...settings import get_app_order, manager as cfg_manager
            # 仅保留已知 app_key，并补入缺失项，避免配置被截断导致任务消失
            order_snapshot = get_app_order()
            known = set(order_snapshot)
            cleaned = [k for k in order if k in known]
            for k in order_snapshot:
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

    # ── 周期流程开关（2026-12-12：每月/每周/版本/N 天随日常补跑的可视化开关）──

    @Slot(result=str)
    def getPeriodicFlows(self) -> str:
        """返回全部周期门控流程及当前开关状态。

        JSON 数组：[{"flow_key","label","cycle","game","enabled","close_on_finish",
        "status_icon","status_text","status_kind"}]；
        enabled 语义与调度层一致（app_config 显式开关 → flow_configs.enabled 回落）。
        close_on_finish（2026-12-13）回显该流程的 close_process_on_finish，给 GUI
        「跑完关游戏」开关用；读不到按 False——与 run_flow 里 `cfg.get(
        "close_process_on_finish", False)` 的代码默认值保持一致，别在界面上显示成
        「会关」而实际不关。
        status_*（2026-12-21）：本周期到底做没做。用户问到「这个月买了没 / 这周
        打了没」时，此前只能在运行日志里翻批次收尾那几行；这里复用批次巡检的
        同一套判定（`periodic_status` 读 task_meta 标记 + `external_handoff` 读
        外部工具自己的进度文件），交接出去的项（崩铁余烬→三月七、恶名狩猎→
        OneDragon）用外部实际进度顶替「已停用」。status_kind 只负责配色：ok /
        warn / muted，判定口径不在界面侧重复实现。
        """
        try:
            from ...runtime.task_batch_runner import iter_periodic_flows, periodic_specs_for_ui
            from ...runtime.background_template_runner import is_periodic_flow_enabled
            from ...runtime.foreground_flow_runner import _load_flow_config
            from ...runtime import external_handoff

            specs = {}
            try:
                specs = {spec.flow_key: spec for spec in periodic_specs_for_ui()}
            except Exception as exc:  # noqa: BLE001 - 周期清单读不到就只回显开关
                logger.debug("[Bridge] 读取周期项清单失败: %s", exc)
            # 外部交接项：一次读完，避免逐行重复解析 YAML
            external_map = external_handoff.flow_key_map()
            external_progress = {}
            try:
                external_progress = {p.key: p for p in external_handoff.collect()}
            except Exception as exc:  # noqa: BLE001 - 外部文件千奇百怪，界面不能白屏
                logger.debug("[Bridge] 读取外部交接进度失败: %s", exc)

            rows = []
            for row in iter_periodic_flows():
                # 单条流程读失败不能拖垮整张开关表（缺文件/畸形 JSON 都可能）
                try:
                    flow_cfg = _load_flow_config(row["flow_key"]) or {}
                except Exception as exc:  # noqa: BLE001 - 见上：逐条降级
                    logger.debug("[Bridge] 读取流程 %s 关闭开关失败: %s", row["flow_key"], exc)
                    flow_cfg = {}
                enabled = is_periodic_flow_enabled(row["flow_key"])
                icon, text, kind = self._periodic_status_cells(
                    row["flow_key"], specs, external_map, external_progress, enabled
                )
                rows.append({
                    **row,
                    "enabled": enabled,
                    "close_on_finish": bool(flow_cfg.get("close_process_on_finish", False)),
                    "status_icon": icon,
                    "status_text": text,
                    "status_kind": kind,
                })
            return json.dumps(rows, ensure_ascii=False)
        except Exception as exc:
            logger.warning("[Bridge] 读取周期流程列表失败: %s", exc)
            return "[]"

    @staticmethod
    def _external_status_cells(progress):
        """单条外部交接项的图标、详情与配色 (icon, text, kind)，与批次巡检同源。"""
        from ...runtime import external_handoff

        external_icons = {
            external_handoff.STATUS_DONE: "✅",
            external_handoff.STATUS_PARTIAL: "⚠️",
            external_handoff.STATUS_WAITING: "⏳",
            external_handoff.STATUS_DISABLED: "⏭",
            external_handoff.STATUS_UNKNOWN: "❓",
        }
        if external_handoff.needs_attention(progress):
            kind = "warn"
        else:
            kind = {
                external_handoff.STATUS_DONE: "ok",
                external_handoff.STATUS_WAITING: "muted",
                external_handoff.STATUS_DISABLED: "muted",
            }.get(progress.status, "warn")
        return external_icons.get(progress.status, "•"), progress.detail, kind

    @staticmethod
    def _periodic_status_cells(flow_key, specs, external_map, external_progress, enabled):
        """单条周期流程的进度单元格 (icon, text, kind)。

        判定与批次巡检完全同源：交接出去的项只在「通用判定 == 已停用」时才被
        外部进度顶替——外部文件读不到时仍回落到「已停用 + 最后确认时间」，
        不会把 unknown 伪装成已完成。
        """
        from ...runtime import periodic_status

        periodic_icons = {"done": "✅", "overdue": "⚠️", "handoff": "⏭", "never": "❓"}
        spec = specs.get(flow_key)
        if spec is None:
            return "", "", "muted"
        try:
            from ...settings.paths import WORKFLOW_DB_PATH
            from ...storage.workflow_db import WorkflowDB

            stored = WorkflowDB(str(WORKFLOW_DB_PATH)).get_task_meta(periodic_status.meta_key(spec))
        except Exception as exc:  # noqa: BLE001 - 标记读不到按「从无记录」报，不猜
            logger.debug("[Bridge] 读取周期标记失败(%s): %s", flow_key, exc)
            stored = None
        state = periodic_status.evaluate(spec, stored=stored, enabled=enabled)
        if flow_key in external_map and state.status == periodic_status.STATUS_HANDOFF:
            progress = external_progress.get(external_map[flow_key])
            if progress is not None:
                return AutomationView._external_status_cells(progress)
        kind = {
            periodic_status.STATUS_DONE: "ok",
            periodic_status.STATUS_HANDOFF: "muted",
        }.get(state.status, "warn")
        return periodic_icons.get(state.status, "•"), state.detail, kind

    @Slot(result=str)
    def getExternalPeriodicStatus(self) -> str:
        """返回纯外部脚本负责的周期监控项（白银之城月商店、崩铁/绝区零周常等）。

        仅返回未映射到上方 `getPeriodicFlows()` 开关表的项，避免与崩铁月商店/
        绝区零恶名狩猎两行重复展示。JSON 数组：
        [{"key","label","cycle","status","status_icon","status_text","status_kind","attention"}]。
        """
        try:
            from ...runtime import external_handoff

            mapped_keys = set(external_handoff.flow_key_map().values())
            cycles = external_handoff.cycle_map()
            rows = []
            for progress in external_handoff.collect():
                if progress.key in mapped_keys:
                    continue
                icon, text, kind = self._external_status_cells(progress)
                rows.append({
                    "key": progress.key,
                    "label": progress.label,
                    "cycle": cycles.get(progress.key, "外部"),
                    "status": progress.status,
                    "status_icon": icon,
                    "status_text": text,
                    "status_kind": kind,
                    "attention": external_handoff.needs_attention(progress),
                })
            return json.dumps(rows, ensure_ascii=False)
        except Exception as exc:
            logger.warning("[Bridge] 读取外部脚本周期监控失败: %s", exc)
            return "[]"

    @Slot(str)
    def savePeriodicSwitches(self, switches_json: str):
        """保存周期流程开关。switches_json: [{"flow_key","enabled"}, ...]

        只写显式变化的项到 app_config.periodic_flow_switches（未出现在列表里
        的流程保持回落语义）；锁内原子读改写（同 savePostRunPrefs）。
        """
        try:
            items = json.loads(switches_json)
        except json.JSONDecodeError:
            self._request_toast("参数解析失败", "#b04b44")
            return
        if not isinstance(items, list):
            self._request_toast("参数格式错误", "#b04b44")
            return
        try:
            from ...settings import manager as cfg_manager

            updates: Dict[str, bool] = {}
            for item in items:
                if not isinstance(item, dict):
                    continue
                flow_key = str(item.get("flow_key") or "").strip()
                if flow_key:
                    updates[flow_key] = bool(item.get("enabled"))

            def _apply(root_cfg) -> None:
                merged = dict(root_cfg.get("periodic_flow_switches") or {})
                merged.update(updates)
                root_cfg["periodic_flow_switches"] = merged

            cfg_manager.update_config(_apply)
            self._request_toast(
                f"已保存 {len(updates)} 项周期流程开关", TONE_SUCCESS)
        except Exception as exc:
            logger.warning("[Bridge] 保存周期流程开关失败: %s", exc)
            self._request_toast(f"保存失败: {exc}", "#b04b44")

    @Slot(str)
    def savePeriodicCloseSwitches(self, switches_json: str):
        """保存周期流程的「跑完关游戏」开关（写本地 flow_configs.json）。

        switches_json: [{"flow_key","close_on_finish"}, ...]

        一个开关同时写 close_process_on_finish 与 close_process_on_fail：GUI 语义
        是「这条流程结束后关不关游戏」，成功/失败分开配只会配出「成功关了、失败
        留着」的半吊子状态——2026-12-13 蓝原月商店两个开关都是 false，整晚挂着一个
        AzurPromilia.exe 加一堆重启的 launcher.exe 就是这个后果。

        未知 flow_key 只告警跳过（不凭 GUI 输入往配置里造条目）；读改写全程持
        FLOW_CONFIG_LOCK，与薅羊毛页 / WebUI 共用同一把锁（同 _save_wool_flow_field）。
        """
        try:
            items = json.loads(switches_json)
        except json.JSONDecodeError:
            self._request_toast("参数解析失败", "#b04b44")
            return
        if not isinstance(items, list):
            self._request_toast("参数格式错误", "#b04b44")
            return
        try:
            from ...settings.paths import ensure_flow_config_path, FLOW_CONFIG_LOCK
            from ...settings.manager import atomic_write_json

            path = ensure_flow_config_path()
            changed: List[str] = []
            with FLOW_CONFIG_LOCK:
                with open(path, encoding="utf-8") as f:
                    all_cfg = json.load(f)
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    flow_key = str(item.get("flow_key") or "").strip()
                    if not flow_key:
                        continue
                    section = all_cfg.get(flow_key)
                    if not isinstance(section, dict):
                        logger.warning("[Bridge] 跳过未知流程的关闭开关: %s", flow_key)
                        continue
                    value = bool(item.get("close_on_finish"))
                    section["close_process_on_finish"] = value
                    section["close_process_on_fail"] = value
                    changed.append(flow_key)
                if changed:
                    atomic_write_json(path, all_cfg)
            logger.info("[Bridge] 保存流程「跑完关游戏」开关: %s 项 %s",
                        len(changed), "、".join(changed))
            self._request_toast(f"已保存 {len(changed)} 项关闭设置", TONE_SUCCESS)
        except Exception as exc:
            logger.exception("[Bridge] 保存流程关闭开关失败")
            self._request_toast(f"保存失败: {exc}", "#b04b44")

    # ── 薅羊毛集合 slots ─────────────────────────────────────────

    _WOOL_FLOW_META: ClassVar[Dict[str, str]] = {
        "MINIMAX": "MiniMax Code 每日签到",
        "WORKBUDDY": "WorkBuddy 每日领取",
        "TRAE": "Trae CN 每日签到",
        "QODER": "Qoder 每日积分领取",
        "TELEAGENT": "TeleAgent 每日签到",
        "CODEARTS": "码道Agent Space 每日领取",
        "ASTUDIO": "AStudio 每日福利领取",
        "DUMATE": "DuMate 每日福利",
        "RACCOON": "商汤小浣熊 每日积分",
        "DOUBAOWORK": "豆包工作 每日签到",
        "LINGXI": "灵犀AI助手 每日算力豆",
        "AUTOCLAW": "AutoClaw 每日打开",
        "SCNET": "SCNet 计算服务 每日领取",
        "PHANTHYWORK": "PhanthyWork 每日打开",
        "WPSLINGXI": "WPS 灵犀 每日智点",
    }

    @Slot(result=str)
    def getWoolFlows(self) -> str:
        """返回薅羊毛集合的执行列表（key/名称/启用状态/路径就绪状态）。"""
        import glob as _glob
        import os as _os
        from ...runtime.foreground_flow_runner import _load_flow_config
        from ...runtime.background_template_runner import WOOL_FLOW_KEYS
        from ...services.app_icons import get_icon_uri_for_path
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
                # 缓存键带 wool_ 前缀：子流程 key 与自动化运行页的 app_key 不共用缓存命名空间
                "icon_path": get_icon_uri_for_path(f"wool_{key}", exe),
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
                _ws_set_running_w(
                    True,
                    queue=[{
                        "app_key": "WoolFlow",
                        "display_name": "薅羊毛集合",
                        "script_choice": "",
                        "state": "running",
                    }],
                    source="gui",
                )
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
        single_run: bool = False,
    ):
        """后台执行自动化任务。

        收尾兜底（重要）：邮件与自动关机放在 finally 里，无论任务正常结束、
        失败还是抛出未捕获异常，只要开关打开就必须执行。
        2026-09-29 中午事故：CJ 抛 FailSafeException 穿透 run_task_batch，
        邮件+关机代码在 try 主体里被整体跳过 → 挂机跑完没关机。
        """
        result: Optional[BatchOutcome] = None
        run_error: Optional[Exception] = None
        scheduled_shutdown = False
        batch_generation = getattr(self, "_run_generation", 0)
        try:
            controller = self._get_controller()
            self.emit_event("status", title="正在运行", body="自动化任务已启动", tone=TONE_RUNNING)
            self.emit_event("running", value=True)

            target_apps = [(t["app_key"], t.get("script_choice") or None) for t in targets]
            # 批次开始即起算「最近任务动静」；启动前签到阶段也算动静
            self._post_run().note_progress()

            from ...runtime import task_batch_runner as _tbr  # noqa: F401  注册默认批次执行器

            runner = BatchRunner(
                controller,
                _BridgeBatchObserver(self),
                schedule_retry=getattr(self, "_schedule_update_retry", None),
                preflight=getattr(self, "_split_maintenance_targets", None),
            )
            # 预检、队列、执行、未捕获异常都收进 outcome；finally 只做收尾
            result = runner.run(target_apps, force_rerun=force_rerun, single_run=single_run)
            run_error = result.error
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

            # Agent 暂停（agent.host.pause）走用户停止链路中止本批，但暂停不是收工：
            # 抑制本批的邮件/关机收尾（按代际号匹配，避免误伤 wool 等其他后台流程
            # 留下的旧标记），恢复时新批次会正常收尾。
            suppressed_generation = getattr(self, "_post_run_suppressed_generation", None)
            suppress_post_run = (
                suppressed_generation is not None and suppressed_generation == batch_generation
            )
            if suppress_post_run:
                self._post_run_suppressed_generation = None
            if suppress_post_run:
                logger.info("[暂停] 批次已中止并保留待恢复队列，跳过邮件/关机收尾")
                plan = FinalizePlan()
                scheduled_shutdown = False
            else:
                # 邮件/关机统一延迟到"当天所有批次 + 定时任务 + 更新补跑"结束后
                # 各执行一次：按批次各自发会重复发日报，共享开关也会被后续批次覆盖。
                # 状态机在 services/post_run.py；这里只接处置结果。
                plan = self._post_run().begin(
                    email_on_finish=email_on_finish,
                    shutdown_on_finish=shutdown_on_finish,
                    report=report,
                    warnings=warnings,
                )
                scheduled_shutdown = plan.shutdown_scheduled

            # 收口「上次运行」摘要，供总览仪表盘直接展示
            trace = getattr(self, "_current_run_trace", None)
            if isinstance(trace, dict):
                trace_items = list(trace.get("items") or [])
                has_fail = any(it.get("state") == "失败" for it in trace_items)
                if run_error is not None:
                    final_status = "failed"
                elif has_fail:
                    final_status = "partial"
                else:
                    final_status = "success"
                self.emit_event("last_run_summary", data={
                    "started_at": trace.get("started_at", ""),
                    "finished_at": time.strftime("%H:%M"),
                    "trigger": trace.get("trigger", "手动运行"),
                    "status": final_status,
                    "items": trace_items,
                })
                self._current_run_trace = None

            # 一条龙结束后主动刷新每日进度与总览快照，让首页与 DailyView 立即看到今日记录
            try:
                self.loadDailyProgress()
                if hasattr(self, "loadOverviewSnapshot"):
                    self.loadOverviewSnapshot()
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

    # ── 收尾服务（services/post_run.py）────────────────────────────
    def _post_run(self) -> PostRunCoordinator:
        """懒创建收尾协调器：状态仍在 bridge 字段上，规则在服务里。

        用 lambda 转发而不是直接绑定方法：套件会替换
        ``_send_daily_email_report`` / ``_schedule_shutdown``，协调器每次
        调用必须取最新绑定，否则打桩不生效。
        """
        coord = getattr(self, "_post_run_coord", None)
        if coord is None:
            coord = PostRunCoordinator(
                self,
                email_sender=lambda **kw: self._send_daily_email_report(**kw),
                shutdown_scheduler=lambda: self._schedule_shutdown(),
                toast=lambda msg, color="#2f7d4a": self._request_toast(msg, color),
                pending_provider=lambda: (
                    len(self._unfired_scheduled_today())
                    + len(self._pending_update_retries())
                ),
                is_running=lambda: bool(self._is_running),
                generation=lambda: self._run_generation,
            )
            self._post_run_coord = coord
        return coord

    def _send_pending_email_report(self) -> Optional[threading.Thread]:
        """发送缓冲中的日报（实现在 services/post_run.py）。

        返回发送线程（缓冲为空返回 None）；关机需等它结束后再调度。
        """
        return self._post_run().send_pending()

    def _check_email_stuck(self) -> None:
        """30s tick 的日报卡死兜底（实现在 services/post_run.py）。

        两条触发线：收尾推迟满 30min，或批次中途 30min 无任务动静且缓冲非空。
        """
        self._post_run().check_stuck()

    def _schedule_pending_shutdown(self, generation: Optional[int] = None) -> bool:
        return self._post_run().schedule_pending_shutdown(generation)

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
