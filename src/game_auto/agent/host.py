"""GUI 宿主侧的 Agent 控制实现：把网关请求落到既有 UiBridge/控制器/存储上。

分工：
- 网关（gateway.py）只管 HTTP/鉴权/权限/审计，不认识 Qt 与业务模块；
- 本模块不认识 FastAPI，只提供纯 Python 方法 + EventRing 事件发布；
- Qt 相关的 UI 状态变更不当场从 HTTP 线程直接改：run/stop 通过
  ``bridge.emit_event("agent_run_requested" / "agent_stop_requested", ...)``
  投递到 Qt 主线程，由 bridge._handle_ui_event 调 startAutomation/stopAutomation，
  与 WebUI 镜像 GUI 状态走同一条线程安全通道。

受控重启（reload）：
- 代码变更不走进程内 importlib.reload，而是发 ``agent_reload_requested`` 事件，
  由 Qt 主线程拉起新 GUI（新进程等实例锁）、旧进程正常清理退出；token 会轮换。
- 默认只允许空闲（无运行中任务、无暂停待恢复批次）；force=true 才先走正常停止并等
  安全点。正在处理重启时重复请求返回 conflict；不持久化待重启标记。

暂停语义（stop + 队列快照，而非在流程中途冻结）：
- pause 记下当前批次未完成的目标（app_key + 原始 script_choice），随后走用户停止
  同一条中止链路（controller.stop_current_task → 流程在既有安全点收尾、杀进程树）。
  这样做的好处：所有任务类型（常规/ok 系/standalone/月商店）天然可停，不存在把
  流程 step 超时时钟冻结在暂停里的风险；代价是恢复时被中断的任务从头重跑。
- 中止时把本批的收尾（日报/关机）抑制掉：写 ``bridge._post_run_suppressed_generation``
  为本批代际号；``_run_automation_backend`` 的 finally 按代际号匹配后跳过
  ``_post_run().begin``。代际号保证暂停 wool 等其他后台流程时不会误伤下一批。
- resume 只重排快照里仍处于 pending/running/stopped/failed 的目标（completed/skipped
  不再重跑），通过同一条 agent_run_requested 启动；原批次还在收尾时由 startAutomation
  自己的「运行中排队」机制兜住。

输入干预租赁：
- allow_input=true 才允许申请租约；租约 ttl 默认 input_lease_ttl_sec（5..600 秒），
  过期自动失效；每次点击/按键都要带匹配的 lease_id，且要求自动化当前不在运行
  （先 pause 并等 status.running=false）。输入动作全部委托 desktop.py 的窗口级原语。
"""

from __future__ import annotations

import hmac
import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import desktop, protocol
from .events import EventRing
from .protocol import AgentError

LOGGER = logging.getLogger("GameAutomation.Agent")

_FINAL_QUEUE_STATES = {"completed", "failed", "skipped", "stopped"}


def _default_config_loader() -> Dict[str, Any]:
    from ..settings import manager as cfg_manager

    return protocol.agent_config(cfg_manager.load().get("agent"))


class GuiAgentHost:
    """绑定一个 UiBridge（或测试注入的假 bridge/state）的 Agent 控制实现。"""

    def __init__(
        self,
        bridge=None,
        *,
        state=None,
        db_path: Optional[Path] = None,
        config_loader: Optional[Callable[[], Dict[str, Any]]] = None,
        events: Optional[EventRing] = None,
        log: Optional[logging.Logger] = None,
    ):
        self._bridge = bridge
        self._state = state
        self._db_path = Path(db_path) if db_path is not None else None
        self._config_loader = config_loader or _default_config_loader
        self._events = events or EventRing()
        self._log = log or LOGGER
        self._lock = threading.RLock()
        self._pause_state: Optional[Dict[str, Any]] = None
        self._lease: Optional[Dict[str, Any]] = None
        self._watcher: Optional[threading.Thread] = None
        self._watcher_stop = threading.Event()
        self._watcher_states: Dict[str, str] = {}
        self._watcher_running = False
        self._watcher_started = False
        self._reload_in_progress = False

    # ── 基础设施 ─────────────────────────────────────────────────

    @property
    def events(self) -> EventRing:
        return self._events

    def _config(self) -> Dict[str, Any]:
        try:
            raw = self._config_loader()
        except Exception as exc:
            self._log.warning("[Agent] 读取 agent 配置失败，按默认（最小权限）处理: %s", exc)
            raw = {}
        return protocol.agent_config(raw)

    def _state_obj(self):
        if self._state is not None:
            return self._state
        from ..ui.webui import state as webui_state

        return webui_state

    def _safe_bridge(self):
        if self._bridge is not None:
            return self._bridge
        try:
            from ..ui.bridge import get_active_bridge

            return get_active_bridge()
        except Exception as exc:
            self._log.debug("[Agent] 读取活动 UiBridge 失败: %s", exc)
            return None

    def _bridge_obj(self):
        bridge = self._safe_bridge()
        if bridge is None:
            raise AgentError("unavailable", "GUI 未运行（找不到 UiBridge），Agent 控制不可用")
        return bridge

    def _get_state(self) -> Dict[str, Any]:
        try:
            st = self._state_obj().get_run_status()
        except Exception as exc:
            raise AgentError("internal", f"读取运行状态失败: {exc}") from exc
        return dict(st) if isinstance(st, dict) else {}

    def _is_running(self, bridge=None) -> bool:
        st = self._get_state()
        running = bool(st.get("running"))
        bridge = bridge if bridge is not None else self._safe_bridge()
        if bridge is not None:
            running = running or bool(getattr(bridge, "_is_running", False))
        return running

    def _controllers(self, bridge=None) -> List[Any]:
        out: List[Any] = []
        bridge = bridge if bridge is not None else self._safe_bridge()
        if bridge is not None:
            ctrl = getattr(bridge, "_controller", None)
            if ctrl is not None:
                out.append(ctrl)
        try:
            ws_ctrl = getattr(self._state_obj(), "_controller", None)
        except Exception:
            ws_ctrl = None
        if ws_ctrl is not None and all(ws_ctrl is not c for c in out):
            out.append(ws_ctrl)
        return out

    def _active_controller(self, bridge, st: Dict[str, Any]):
        """当前批次实际使用的控制器：WebUI 发起的批次用 WebUI 侧的控制器。"""
        state = self._state_obj()
        if str(st.get("source") or "") == "webui":
            getter = getattr(state, "get_controller", None)
            if callable(getter):
                try:
                    return getter()
                except Exception as exc:
                    self._log.debug("[Agent] 获取 WebUI 控制器失败: %s", exc)
        ctrl = getattr(bridge, "_controller", None)
        if ctrl is None:
            getter = getattr(bridge, "_get_controller", None)
            if callable(getter):
                try:
                    ctrl = getter()
                except Exception as exc:
                    self._log.debug("[Agent] 初始化 GUI 控制器失败: %s", exc)
        return ctrl

    def _db(self):
        from ..storage.workflow_db import WorkflowDB
        from ..settings.paths import WORKFLOW_DB_PATH

        path = self._db_path if self._db_path is not None else Path(str(WORKFLOW_DB_PATH))
        return WorkflowDB(str(path))

    def _reload_active(self, bridge=None) -> bool:
        """当前是否已有重启请求在处理；bridge 上报拉起失败时允许重试。"""
        with self._lock:
            if not self._reload_in_progress:
                return False
            bridge = bridge if bridge is not None else self._safe_bridge()
            if bridge is not None and bool(getattr(bridge, "_agent_reload_failed", False)):
                self._reload_in_progress = False
                return False
            return True

    # ── 只读查询 ─────────────────────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        bridge = self._safe_bridge()
        st = self._get_state()
        running = bool(st.get("running"))
        bridge_running = bool(getattr(bridge, "_is_running", False)) if bridge is not None else False
        running = running or bridge_running
        controllers = self._controllers(bridge)
        stop_requested = any(bool(getattr(c, "stop_current_task", False)) for c in controllers)
        skip_requested = any(bool(getattr(c, "skip_current_task", False)) for c in controllers)
        with self._lock:
            pause_state = dict(self._pause_state) if self._pause_state else None
            lease = dict(self._lease) if self._lease else None
        now = time.time()
        lease_active = bool(lease and float(lease.get("expires_at") or 0) > now)
        paused = bool(pause_state) and not running
        report = list(st.get("last_report") or [])
        warnings = list(st.get("last_warnings") or [])
        cfg = self._config()
        reloading = self._reload_active(bridge)
        return {
            "api_version": protocol.API_VERSION,
            "pid": os.getpid(),
            "running": running,
            "source": str(st.get("source") or ""),
            "current": st.get("current"),
            "queue": list(st.get("queue") or []),
            "elapsed_sec": int(st.get("elapsed_sec") or 0),
            "elapsed": int(st.get("elapsed_sec") or 0),
            "stop_requested": stop_requested,
            "skip_requested": skip_requested,
            "auto_run_paused": bool(getattr(bridge, "_auto_run_paused", False)) if bridge is not None else False,
            "paused": paused,
            "pause_pending": bool(pause_state) and running,
            "paused_targets": list(pause_state.get("targets") or []) if pause_state else [],
            "last_report": report[-50:],
            "last_report_total": len(report),
            "last_warnings": warnings[-50:],
            "events_cursor": self._events.latest_id(),
            "input_allowed": bool(cfg.get("allow_input", False)),
            "control_allowed": bool(cfg.get("allow_control", True)),
            "reloading": reloading,
            "input_lease": {
                "active": lease_active,
                "expires_at": lease.get("expires_at") if lease_active else None,
                "remaining_sec": max(0, int(float(lease.get("expires_at") or 0) - now)) if lease_active else 0,
            },
            "server_time": now,
        }

    def list_tasks(self) -> List[Dict[str, Any]]:
        from ..settings import (
            get_app_display_name,
            get_app_order,
            get_apps,
            refresh_runtime_config,
        )

        try:
            refresh_runtime_config(force=True)
        except Exception as exc:
            self._log.debug("[Agent] 刷新运行时配置失败（用现有快照）: %s", exc)
        apps = get_apps()
        try:
            prefs = self._db().get_all_app_launch_preferences()
        except Exception as exc:
            raise AgentError("internal", f"读取任务偏好失败: {exc}") from exc
        items: List[Dict[str, Any]] = []
        for idx, app_key in enumerate(get_app_order()):
            cfg = apps.get(app_key) or {}
            pref = prefs.get(app_key) or {}
            items.append({
                "order": idx + 1,
                "app_key": app_key,
                "display_name": get_app_display_name(app_key),
                "enabled": bool(pref.get("enabled", False)),
                "script_choice": str(pref.get("script_choice", "") or ""),
                "task_type": str(cfg.get("task_type", "常规任务")),
                "virtual_task": bool(cfg.get("virtual_task", False)),
                "description": str(cfg.get("description", "") or "")[:200],
            })
        return items

    def get_logs(self, cursor: Optional[int] = None, limit: int = 100, query: str = "") -> Dict[str, Any]:
        state = self._state_obj()
        try:
            lim = max(1, min(int(limit or 100), 500))
        except (TypeError, ValueError):
            lim = 100
        try:
            if cursor is not None:
                lines, next_cursor = state.get_logs_since(max(0, int(cursor)), lim)
            else:
                lines = state.get_recent_logs(lim)
                next_cursor = state.get_log_cursor()
        except Exception as exc:
            raise AgentError("internal", f"读取日志失败: {exc}") from exc
        q = str(query or "").strip()[:80]
        out_lines = list(lines or [])
        if q:
            out_lines = [ln for ln in out_lines if q in str(ln)]
        return {"lines": out_lines, "cursor": int(next_cursor or 0), "count": len(out_lines)}

    def get_failures(self, days: int = 7, limit: int = 20, flow: str = "") -> Dict[str, Any]:
        try:
            d = max(1, min(int(days or 7), 365))
        except (TypeError, ValueError):
            d = 7
        try:
            lim = max(1, min(int(limit or 20), 100))
        except (TypeError, ValueError):
            lim = 20
        db = self._db()
        try:
            rows = db.query_flow_failures(days=d, limit=lim, flow_key=str(flow or ""))
            summary = db.summarize_flow_failures(days=d, group_limit=20)
        except Exception as exc:
            raise AgentError("internal", f"读取失败记录失败: {exc}") from exc
        items: List[Dict[str, Any]] = []
        for row in rows or []:
            item = dict(row)
            ts = item.get("ts") or 0
            try:
                item["time_text"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
            except (TypeError, ValueError, OSError):
                item["time_text"] = ""
            item["ocr_texts"] = list(item.get("ocr_texts") or [])[:10]
            items.append(item)
        return {"days": d, "summary": list(summary or []), "items": items}

    # ── 批次控制 ─────────────────────────────────────────────────

    def _normalize_targets(self, apps: Any) -> List[Dict[str, str]]:
        from ..settings import get_app_order, get_apps, resolve_app_key

        known = get_apps()
        if apps is None:
            try:
                prefs = self._db().get_all_app_launch_preferences()
            except Exception as exc:
                raise AgentError("internal", f"读取任务偏好失败: {exc}") from exc
            out = []
            for key in get_app_order():
                pref = prefs.get(key) or {}
                if pref.get("enabled"):
                    out.append({"app_key": key, "script_choice": str(pref.get("script_choice", "") or "")})
            if not out:
                raise AgentError("bad_request", "未选择任何任务：请传 apps，或先在任务列表勾选启用的任务")
            return out
        if not isinstance(apps, list):
            raise AgentError("bad_request", "apps 必须是 [{app_key, script_choice?}] 数组")
        out = []
        for raw in apps:
            if isinstance(raw, str):
                ak, sc = raw, ""
            elif isinstance(raw, dict):
                ak = str(raw.get("app_key") or "").strip()
                sc = str(raw.get("script_choice") or "")
            else:
                raise AgentError("bad_request", f"apps 元素格式错误: {raw!r}")
            resolved = resolve_app_key(ak)
            if resolved not in known:
                raise AgentError("bad_request", f"未知任务: {ak!r}")
            out.append({"app_key": resolved, "script_choice": sc})
        if not out:
            raise AgentError("bad_request", "未选择任何任务")
        return out

    def run(self, apps: Any = None, force_rerun: bool = False) -> Dict[str, Any]:
        bridge = self._bridge_obj()
        targets = self._normalize_targets(apps)
        with self._lock:
            self._pause_state = None
            self._lease = None
        was_running = self._is_running(bridge)
        bridge.emit_event("agent_run_requested", apps=targets, force_rerun=bool(force_rerun))
        self._events.publish("run_requested", {
            "apps": targets,
            "force_rerun": bool(force_rerun),
            "queued": was_running,
        })
        return {
            "accepted": True,
            "state": "queued" if was_running else "started",
            "queued": was_running,
            "apps": targets,
            "force_rerun": bool(force_rerun),
        }

    def stop(self) -> Dict[str, Any]:
        bridge = self._bridge_obj()
        was_running = self._is_running(bridge)
        with self._lock:
            self._pause_state = None
            self._lease = None
        bridge.emit_event("agent_stop_requested")
        self._events.publish("stop_requested", {"was_running": was_running})
        return {"accepted": True, "was_running": was_running}

    def _snapshot_remaining_targets(self) -> List[Dict[str, str]]:
        st = self._get_state()
        out: List[Dict[str, str]] = []
        for item in st.get("queue") or []:
            if not isinstance(item, dict):
                continue
            state = str(item.get("state") or "").strip().lower()
            if state in ("completed", "skipped"):
                continue
            app_key = str(item.get("app_key") or "").strip()
            if not app_key:
                continue
            out.append({
                "app_key": app_key,
                "script_choice": str(item.get("script_choice") or ""),
            })
        return out

    def pause(self) -> Dict[str, Any]:
        bridge = self._bridge_obj()
        with self._lock:
            if not self._is_running(bridge):
                raise AgentError("not_running", "当前没有运行中的任务，无需暂停")
            if self._pause_state is not None:
                raise AgentError("conflict", "当前已有暂停中的批次，请先 resume 或 stop")
            targets = self._snapshot_remaining_targets()
            if not targets:
                raise AgentError("conflict", "当前运行队列为空，无法暂停")
            self._pause_state = {
                "requested_at": time.time(),
                "targets": targets,
                "stop_observed": False,
            }
            self._lease = None
            generation = getattr(bridge, "_run_generation", None)
            try:
                bridge._post_run_suppressed_generation = generation
            except Exception as exc:
                self._log.debug("[Agent] 标记暂停收尾抑制失败: %s", exc)
        bridge.emit_event("agent_stop_requested")
        self._events.publish("pause_requested", {"targets": targets})
        return {"paused": True, "pausing": True, "targets": targets}

    def _filter_resume_targets(self, targets: List[Dict[str, str]]) -> List[Dict[str, str]]:
        st = self._get_state()
        state_by_key: Dict[str, str] = {}
        for item in st.get("queue") or []:
            if isinstance(item, dict) and item.get("app_key"):
                state_by_key[str(item.get("app_key"))] = str(item.get("state") or "").strip().lower()
        if not state_by_key:
            return [dict(t) for t in targets if t.get("app_key")]
        out = []
        for target in targets:
            ak = str(target.get("app_key") or "")
            if not ak:
                continue
            if state_by_key.get(ak) in ("completed", "skipped"):
                continue
            out.append({"app_key": ak, "script_choice": str(target.get("script_choice") or "")})
        return out

    def resume(self) -> Dict[str, Any]:
        bridge = self._bridge_obj()
        with self._lock:
            pause_state = self._pause_state
            if not pause_state:
                raise AgentError("conflict", "当前没有已暂停的批次可恢复")
            targets = self._filter_resume_targets(list(pause_state.get("targets") or []))
            self._pause_state = None
            self._lease = None
        if not targets:
            self._events.publish("resumed", {"targets": []})
            return {"resumed": True, "targets": [], "state": "nothing_left"}
        was_running = self._is_running(bridge)
        bridge.emit_event("agent_run_requested", apps=targets, force_rerun=False)
        self._events.publish("resumed", {"targets": targets})
        return {
            "resumed": True,
            "targets": targets,
            "state": "queued" if was_running else "started",
        }

    def skip(self) -> Dict[str, Any]:
        bridge = self._bridge_obj()
        st = self._get_state()
        if not self._is_running(bridge):
            raise AgentError("not_running", "当前没有运行中的任务")
        current = st.get("current") or {}
        app_key = str(current.get("app_key") or "") if isinstance(current, dict) else ""
        if not app_key:
            raise AgentError("not_running", "当前没有正在执行的任务可跳过（批次可能还在启动前签到阶段）")
        ctrl = self._active_controller(bridge, st)
        if ctrl is None:
            raise AgentError("not_running", "找不到活动的任务控制器，无法跳过")
        try:
            ctrl.skip_current_task = True
        except Exception as exc:
            raise AgentError("internal", f"设置跳过标志失败: {exc}") from exc
        self._events.publish("skip_requested", {
            "app_key": app_key,
            "display_name": str(current.get("display_name") or ""),
        })
        return {
            "skipping": True,
            "app_key": app_key,
            "display_name": str(current.get("display_name") or ""),
        }

    def request_reload(self, force: bool = False) -> Dict[str, Any]:
        """接受受控重启请求并投递主线程事件；不等待进程退出。

        空闲检查：任务运行中或存在暂停待恢复批次时默认返回 409 automation_running；
        force=true 才清掉暂停快照/输入租约并交给 bridge 先走正常停止链路。
        同一时刻只接受一次请求；bridge 拉起新进程失败后置 _agent_reload_failed，
        下一次请求会清掉卡住的 in-progress 标志。
        """
        bridge = self._bridge_obj()
        with self._lock:
            if self._reload_in_progress:
                if bool(getattr(bridge, "_agent_reload_failed", False)):
                    self._reload_in_progress = False
                else:
                    raise AgentError("conflict", "已有受控重启请求正在处理中，请等待新进程就绪", 409)
            running = self._is_running(bridge)
            paused = self._pause_state is not None
            if (running or paused) and not force:
                raise AgentError(
                    "automation_running",
                    "自动化正在运行或存在暂停待恢复批次：请先停止并等待空闲，或传 force=true 先正常停止再重启",
                    409,
                )
            self._reload_in_progress = True
            # 重启等价于用户关闭再打开 GUI：内存暂停快照与输入租约都保留不下来。
            self._pause_state = None
            self._lease = None
            # 清掉上一次拉起失败的痕迹，避免新请求受理后、bridge 处理事件前被
            # 并发的第二个请求误判为“上一次已失败”而重复受理。
            try:
                bridge._agent_reload_failed = False
            except Exception as exc:
                self._log.debug("[Agent] 清理 reload 失败标记失败: %s", exc)
        try:
            bridge.emit_event("agent_reload_requested", force=bool(force))
        except Exception as exc:
            with self._lock:
                self._reload_in_progress = False
            raise AgentError("internal", f"投递受控重启事件失败: {exc}") from exc
        self._events.publish("reload_requested", {
            "force": bool(force),
            "was_running": bool(running),
            "was_paused": bool(paused),
        })
        return {
            "accepted": True,
            "reloading": True,
            "force": bool(force),
            "was_running": bool(running),
            "was_paused": bool(paused),
            "stopping": bool(running),
            "pid": os.getpid(),
        }

    # ── 截图 / OCR（只读，无需输入租约） ─────────────────────────

    def screenshot(self, hwnd: Optional[int] = None) -> Dict[str, Any]:
        return desktop.capture_window_png(hwnd)

    def ocr(self, hwnd: Optional[int] = None, min_confidence: Optional[float] = None) -> Dict[str, Any]:
        return desktop.ocr_window(hwnd, min_confidence=min_confidence)

    # ── 输入租赁与输入动作 ───────────────────────────────────────

    @staticmethod
    def _as_int(value: Any, name: str) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            raise AgentError("bad_request", f"{name} 必须是整数: {value!r}") from None

    def _require_allow_input(self) -> Dict[str, Any]:
        cfg = self._config()
        if not cfg.get("allow_input", False):
            raise AgentError(
                "input_disabled",
                "输入干预未启用：请先在 app_config.json 设置 agent.allow_input=true 并重启 GUI",
            )
        return cfg

    def acquire_lease(self, ttl_sec: Optional[int] = None) -> Dict[str, Any]:
        cfg = self._require_allow_input()
        default_ttl = int(cfg.get("input_lease_ttl_sec", 120) or 120)
        ttl = default_ttl if ttl_sec is None else self._as_int(ttl_sec, "ttl_sec")
        ttl = max(5, min(ttl, 600))
        now = time.time()
        lease_id = secrets.token_urlsafe(16)
        with self._lock:
            self._lease = {"lease_id": lease_id, "issued_at": now, "expires_at": now + ttl, "ttl_sec": ttl}
        self._events.publish("input_lease_acquired", {"expires_at": now + ttl, "ttl_sec": ttl})
        return {"lease_id": lease_id, "expires_at": now + ttl, "ttl_sec": ttl}

    def release_lease(self, lease_id: Any) -> Dict[str, Any]:
        with self._lock:
            lease = self._lease
            if not lease or not lease_id or not hmac.compare_digest(str(lease_id), str(lease.get("lease_id") or "")):
                raise AgentError("input_locked", "输入租约不存在、已过期或 ID 不匹配")
            self._lease = None
        self._events.publish("input_lease_released", {})
        return {"released": True}

    def _require_lease(self, lease_id: Any) -> Dict[str, Any]:
        self._require_allow_input()
        now = time.time()
        with self._lock:
            lease = self._lease
            if lease is None:
                raise AgentError("input_locked", "需要先申请输入租约（POST /v1/input/lease）")
            if float(lease.get("expires_at") or 0) <= now:
                self._lease = None
                raise AgentError("input_locked", "输入租约已过期，请重新申请")
            if not lease_id or not hmac.compare_digest(str(lease_id), str(lease.get("lease_id") or "")):
                raise AgentError("input_locked", "输入租约 ID 不匹配")
            return dict(lease)

    def _require_automation_idle(self) -> None:
        if self._is_running(self._bridge_obj()):
            raise AgentError(
                "automation_running",
                "自动化正在运行或正在停止：请先 POST /v1/pause，并等 status.running=false 后再干预",
            )

    def input_click(self, x: Any, y: Any, lease_id: Any, hwnd: Optional[int] = None,
                    clicks: Any = 1) -> Dict[str, Any]:
        self._require_lease(lease_id)
        self._require_automation_idle()
        count = self._as_int(clicks if clicks is not None else 1, "clicks")
        try:
            fx, fy = float(x), float(y)
        except (TypeError, ValueError):
            raise AgentError("bad_request", f"点击坐标不是数字: ({x!r}, {y!r})") from None
        result = desktop.click_screen_point(fx, fy, hwnd=hwnd, clicks=count)
        self._events.publish("input_click", {"hwnd": result["hwnd"], "x": result["x"], "y": result["y"]})
        return result

    def input_click_text(self, text: Any, lease_id: Any, hwnd: Optional[int] = None,
                         min_confidence: Any = 0.6, clicks: Any = 1) -> Dict[str, Any]:
        self._require_lease(lease_id)
        self._require_automation_idle()
        count = self._as_int(clicks if clicks is not None else 1, "clicks")
        try:
            threshold = float(min_confidence if min_confidence is not None else 0.6)
        except (TypeError, ValueError):
            raise AgentError("bad_request", f"min_confidence 不是数字: {min_confidence!r}") from None
        result = desktop.click_text(str(text or ""), hwnd=hwnd, min_confidence=threshold, clicks=count)
        self._events.publish("input_click", {
            "hwnd": result["hwnd"],
            "x": result["click"]["x"],
            "y": result["click"]["y"],
            "text": result["matched_text"],
        })
        return result

    def input_key(self, key: Any, lease_id: Any, hwnd: Optional[int] = None) -> Dict[str, Any]:
        self._require_lease(lease_id)
        self._require_automation_idle()
        result = desktop.press_key(str(key or ""), hwnd=hwnd)
        self._events.publish("input_key", {"hwnd": result["hwnd"], "key": result["key"]})
        return result

    # ── 后台 watcher：轮询 WebUI 共享运行态 → 发事件（任务开始/结束/失败） ──

    def start_watcher(self) -> None:
        with self._lock:
            if self._watcher_started:
                return
            self._watcher_started = True
            try:
                st = self._get_state()
            except Exception:
                st = {}
            self._watcher_states = {}
            for item in st.get("queue") or []:
                if isinstance(item, dict) and item.get("app_key"):
                    self._watcher_states[str(item["app_key"])] = str(item.get("state") or "").lower()
            bridge = self._safe_bridge()
            self._watcher_running = bool(
                st.get("running") or (bridge is not None and getattr(bridge, "_is_running", False))
            )
            self._watcher_stop.clear()
            thread = threading.Thread(target=self._watch_loop, name="AgentEventWatcher", daemon=True)
            self._watcher = thread
            thread.start()

    def stop_watcher(self) -> None:
        with self._lock:
            self._watcher_started = False
            self._watcher_stop.set()
            thread = self._watcher
            self._watcher = None
            self._lease = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)

    def _watch_loop(self) -> None:
        while not self._watcher_stop.wait(0.5):
            try:
                self._poll_watch()
            except Exception as exc:
                self._log.debug("[Agent] 事件 watcher 轮询失败: %s", exc)

    def _poll_watch(self) -> None:
        st = self._get_state()
        bridge = self._safe_bridge()
        running = bool(st.get("running"))
        if bridge is not None:
            running = running or bool(getattr(bridge, "_is_running", False))
        items = [it for it in (st.get("queue") or []) if isinstance(it, dict)]
        cur_states: Dict[str, str] = {}
        by_key: Dict[str, Dict[str, Any]] = {}
        for item in items:
            ak = str(item.get("app_key") or "")
            if not ak:
                continue
            cur_states[ak] = str(item.get("state") or "").strip().lower()
            by_key[ak] = item
        with self._lock:
            prev_states = dict(self._watcher_states)
            prev_running = self._watcher_running
            self._watcher_states = cur_states
            self._watcher_running = running
        if running and not prev_running:
            self._events.publish("batch_started", {
                "source": str(st.get("source") or ""),
                "queue": [
                    {"app_key": it.get("app_key"), "display_name": it.get("display_name", ""),
                     "state": it.get("state", "")}
                    for it in items
                ],
            })
        for ak, state in cur_states.items():
            prev = prev_states.get(ak, "")
            item = by_key.get(ak) or {}
            if state == "running" and prev != "running":
                self._events.publish("task_started", {
                    "app_key": ak,
                    "display_name": str(item.get("display_name") or ""),
                    "script_choice": str(item.get("script_choice") or ""),
                })
            if state in _FINAL_QUEUE_STATES and prev not in _FINAL_QUEUE_STATES:
                payload = {
                    "app_key": ak,
                    "display_name": str(item.get("display_name") or ""),
                    "state": state,
                    "message": str(item.get("message") or ""),
                }
                self._events.publish("task_finished", payload)
                if state == "failed":
                    self._events.publish("attention", {
                        "reason": "task_failed",
                        "app_key": ak,
                        "display_name": payload["display_name"],
                        "message": payload["message"],
                    })
        if not running and prev_running:
            self._events.publish("batch_finished", {
                "source": str(st.get("source") or ""),
                "last_report": list(st.get("last_report") or [])[-20:],
                "last_warnings": list(st.get("last_warnings") or [])[-10:],
            })
        self._note_pause_observation(running)

    def _note_pause_observation(self, running: bool) -> None:
        """暂停批次观察：看到 running=false 记为已停并补发 paused 事件；
        已停后又被别的入口启动则暂停态失效并通知订阅者。"""
        event: Optional[Dict[str, Any]] = None
        with self._lock:
            ps = self._pause_state
            if ps is None:
                return
            if not running:
                if ps.get("stop_observed"):
                    return
                ps["stop_observed"] = True
                event = {
                    "paused": True,
                    "targets": [dict(t) for t in (ps.get("targets") or [])],
                }
            elif ps.get("stop_observed"):
                self._pause_state = None
                event = {"paused": False, "reason": "new_batch_started"}
            else:
                return
        if event is not None:
            self._events.publish("paused", event)
