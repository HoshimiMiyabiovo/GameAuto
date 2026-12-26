from __future__ import annotations

import threading
from typing import ClassVar, Dict, List

from fastapi import APIRouter, Request

from game_auto.settings import get_app_display_name, get_app_order, get_apps, refresh_runtime_config
from game_auto.settings.paths import WORKFLOW_DB_PATH
from game_auto.ui.webui.state import (
    get_controller,
    get_run_status,
    release_running,
    set_last_result,
    set_running,
    logger,
    try_acquire_running,
    update_queue_state,
)

router = APIRouter(prefix="/api/apps", tags=["automation"])


class WebBatchObserver:
    """把 BatchRunner 事件同步到 WebUI 队列，并镜像一份给 GUI。

    WebUI 原先在 ``_bg`` 里自己写了一份 hooks（和 GUI 的 on_before_app /
    on_after_app 各写各的），维护预检也完全没做。现在批次编排走同一个
    ``BatchRunner``，这里只保留「WebUI 状态怎么更新」。
    """

    _WS_STATE: ClassVar[Dict[str, str]] = {
        "success": "completed",
        "failed": "failed",
        "skipped": "skipped",
        "stopped": "stopped",
        "warning": "completed",
    }
    _GUI_STATE: ClassVar[Dict[str, str]] = {
        "completed": "已完成",
        "failed": "失败",
        "pending": "待执行",
        "skipped": "跳过",
    }

    def on_queue(self, items):
        # try_acquire_running 已按全量目标占位；预检剔除的在这里改标 skipped
        for it in items:
            if it.state.startswith("已排队"):
                update_queue_state(it.app_key, "skipped", "更新中，已排队补跑")

    def on_deferred(self, item):
        """预检剔除项：把「几点自动补跑」写进队列状态与 GUI 日志。

        WebUI 以前只把维护中的游戏标成 skipped，用户看不出会不会自动补跑；
        现在排队落盘与 GUI 同一份规则（``services/update_retry_queue``），
        这里把 due 时间报出来。
        """
        from game_auto.services.update_retry_queue import compute_maintenance_due

        ak = str(item.get("app_key") or "")
        due = compute_maintenance_due(item.get("state"))
        when = due.strftime("%H:%M") if due else "开服后"
        update_queue_state(ak, "skipped", f"{when} 自动补跑")
        logger.info("[WebUI][运行] %s 维护中，已排队 %s 补跑", ak, when)
        self._mirror_gui("log", message=f"[更新预检] {ak} 维护中，已排队到 {when} 补跑")

    def on_app_started(self, app_key, script_choice, display_name):
        update_queue_state(app_key, "running", display_name)
        logger.info("[WebUI][运行] 正在执行 %s", display_name)
        self._mirror_gui("queue_state", app_key=app_key, state="运行中")
        self._mirror_gui("queue_list_update", app_key=app_key, state="运行中")
        self._mirror_gui(
            "status", title="正在运行", body=f"正在执行: {display_name}", tone="running"
        )

    def on_app_finished(self, res):
        ak = getattr(res, "app_key", "") or ""
        st = getattr(res, "state", "")
        ws_state = self._WS_STATE.get(
            st, "completed" if getattr(res, "success", False) else "failed"
        )
        update_queue_state(ak, ws_state, getattr(res, "message", ""))
        q_state = self._GUI_STATE.get(ws_state, "已停止")
        self._mirror_gui("queue_state", app_key=ak, state=q_state)
        self._mirror_gui("queue_list_update", app_key=ak, state=q_state)

    @staticmethod
    def _mirror_gui(kind, **payload):
        try:
            from game_auto.ui.bridge_registry import get_active_bridge
            br = get_active_bridge()
            if br is not None:
                br.emit_event(kind, **payload)
        except Exception as exc:
            logger.debug("[WebUI] 同步 GUI 队列状态失败: %s", exc)

def _load_apps():
    refresh_runtime_config(force=True)
    from game_auto.storage.workflow_db import WorkflowDB
    db = WorkflowDB(str(WORKFLOW_DB_PATH))
    prefs = db.get_all_app_launch_preferences()
    order = get_app_order()
    apps = get_apps()
    items = []
    for idx, app_key in enumerate(order):
        cfg = apps.get(app_key, {})
        items.append({
            "order": idx + 1,
            "app_key": app_key,
            "display_name": get_app_display_name(app_key),
            "enabled": bool(prefs.get(app_key, {}).get("enabled", False)),
            "script_choice": prefs.get(app_key, {}).get("script_choice", ""),
            "launcher_labels": [o.get("display_name", o.get("name","")) for o in cfg.get("launcher_options", [])],
            "launcher_values": [o.get("name","") for o in cfg.get("launcher_options", [])],
            "task_type": cfg.get("task_type", "常规任务"),
            "description": cfg.get("description", ""),
        })
    return items

@router.get("")
def list_apps():
    return {"apps": _load_apps()}

@router.post("/prefs")
def save_prefs(payload: dict):
    prefs = payload.get("prefs") or []
    if not isinstance(prefs, list):
        return {"ok": False, "error": "prefs 必须是列表"}
    known_apps = get_apps()
    from game_auto.storage.workflow_db import WorkflowDB
    db = WorkflowDB(str(WORKFLOW_DB_PATH))
    ignored = []
    for p in prefs:
        if not isinstance(p, dict):
            continue
        ak = p.get("app_key")
        if not isinstance(ak, str) or ak not in known_apps:
            ignored.append(ak)
            continue
        db.save_app_launch_preference(ak, bool(p.get("enabled")), str(p.get("script_choice") or ""), False)
    if ignored:
        logger.warning("[WebUI][偏好] 忽略未知 app_key: %s", ignored)
    return {"ok": True}

@router.post("/reorder")
def reorder(payload: dict):
    order = payload.get("order") or []
    from game_auto.settings import manager as cfg_manager
    order_snapshot = get_app_order()
    known = set(order_snapshot)
    cleaned = [k for k in order if k in known]
    for k in order_snapshot:
        if k not in cleaned:
            cleaned.append(k)
    cfg_manager.update_app_order(cleaned)
    return {"ok": True, "order": cleaned}

@router.get("/status")
def status(request: Request):
    from fastapi.responses import JSONResponse as _JR
    import hashlib, json as _json
    ctrl = get_controller()
    st = get_run_status()
    stop_req = bool(getattr(ctrl, "stop_current_task", False))
    try:
        from game_auto.ui.bridge_registry import get_active_bridge
        br = get_active_bridge()
        if (
            br is not None
            and getattr(br, "_controller", None) is not None
            and bool(getattr(br._controller, "stop_current_task", False))
        ):
            stop_req = True
    except Exception as exc:
        logger.debug("[WebUI] 读取共享控制器停止标志失败: %s", exc)
    etag_base = {
        "running": st.get("running", False),
        "stop_requested": stop_req,
        "queue": st.get("queue", []),
        "current": st.get("current"),
        "source": st.get("source", ""),
        "last_report": st.get("last_report", []),
    }
    etag = hashlib.md5(_json.dumps(etag_base, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    req_etag = request.headers.get("if-none-match") if request else None
    # 运行中 elapsed 每秒变化，不走 304 以保证时长实时；空闲时才 304 节省传输
    if not st.get("running") and req_etag and req_etag == etag:
        return _JR(status_code=304, content=None, headers={"ETag": etag})
    payload = {
        "running": st.get("running", False),
        "stop_requested": stop_req,
        "last": st,
        "queue": st.get("queue", []),
        "current": st.get("current"),
        "elapsed_sec": st.get("elapsed_sec", 0),
        "source": st.get("source", ""),
    }
    return _JR(content=payload, headers={"ETag": etag, "Cache-Control": "no-cache"})

@router.post("/run")
def run(payload: dict):
    apps = payload.get("apps")  # [{"app_key":..., "script_choice":...}]
    force = bool(payload.get("forceRerun"))
    # 若未指定 apps，则用已启用的偏好
    if not apps:
        items = _load_apps()
        apps = [{"app_key": it["app_key"], "script_choice": it["script_choice"]} for it in items if it["enabled"]]
    if not apps:
        return {"ok": False, "error": "未选择任何任务"}
    # 校验
    target = []
    known_apps = get_apps()
    for it in apps:
        ak = it.get("app_key")
        if ak in known_apps:
            target.append((ak, it.get("script_choice") or None))
    if not target:
        return {"ok": False, "error": "无有效任务"}

    ctrl = get_controller()
    # 构建队列用于 WebUI 实时展示（包含显示名与状态）
    queue = []
    for ak, sc in target:
        queue.append({
            "app_key": ak,
            "display_name": get_app_display_name(ak),
            "script_choice": sc or "",
            "state": "pending",
        })
    # 后台任务体：先定义再引用（run 函数体内 Thread target 需要名字已绑定）
    def _bg():
        try:
            from game_auto.runtime import task_batch_runner as _tbr  # noqa: F401  注册默认批次执行器
            from game_auto.services.automation_batch import BatchRunner
            from game_auto.services.update_retry_queue import make_preflight_scheduler

            runner = BatchRunner(
                ctrl,
                WebBatchObserver(),
                # 维护中的游戏与 GUI 一样排进补跑队列（2026-12-12）：此前只有
                # GUI 注入排队回调，WebUI 把维护项剔除后只弹提示、当天就漏了。
                # 到点起批仍由常开 GUI 的 30s 定时器负责。
                schedule_retry=make_preflight_scheduler(source="webui-preflight"),
            )
            outcome = runner.run(target, force_rerun=force)
            if outcome.error is not None:
                logger.exception("[WebUI] 任务异常", exc_info=outcome.error)
                set_last_result([f"执行异常: {outcome.error}"], [])
            else:
                set_last_result(outcome.report, outcome.warnings)
                for line in outcome.report:
                    logger.info("[WebUI] %s", line)
        except Exception as exc:
            logger.exception("[WebUI] 任务异常")
            set_last_result([f"执行异常: {exc}"], [])
        finally:
            set_running(False)
            logger.info("[WebUI][运行] 任务结束")
            try:
                from game_auto.ui.bridge_registry import get_active_bridge
                br = get_active_bridge()
                if br is not None:
                    br.emit_event("finished", toast=True)
            except Exception as exc:
                logger.debug("[WebUI] 通知 GUI 任务结束失败: %s", exc)

    # 锁内原子「检查空闲→置运行」（审计 P1-4：旧 check-then-act 在 uvicorn
    # 线程池下两并发请求都能通过检查 → 双批任务抢前台/重复签到）。
    # 校验在前、抢占在后，尽量缩短持有窗口；抢占后后台线程起来前的
    # 异常路径必须归还，否则运行态永久卡死。
    if not try_acquire_running("webui", queue=queue):
        return {"ok": False, "error": "已有任务运行中"}
    try:
        try:
            _notify_gui_run_started(queue)
        except Exception as exc:
            logger.debug("[WebUI] 同步 GUI 运行状态失败: %s", exc)
        logger.info("[WebUI][运行] 发起任务 %s", ", ".join([f"{a[0]}:{a[1] or ''}" for a in target]))
        threading.Thread(target=_bg, daemon=True).start()
    except Exception:
        release_running("webui")
        raise
    return {"ok": True, "started": [f"{a[0]}:{a[1] or ''}" for a in target]}


def _notify_gui_run_started(queue: List[Dict]) -> None:
    """同步到 GUI 桥接（若 GUI 正在运行，前端可实时看到 WebUI 发起的队列）。"""
    from game_auto.ui.bridge_registry import get_active_bridge
    br = get_active_bridge()
    if br is not None:
        # 将 WebUI 队列映射为 Bridge 的 queue_list 格式
        q_items = []
        for q in queue:
            q_items.append({
                "app_key": q["app_key"],
                "task_name": f"{q['display_name']}({q['script_choice'] or ''})".strip("()"),
                "script_label": q["script_choice"],
                "state": "待执行",
            })
        br.emit_event("queue_list", items=q_items)
        br.emit_event("running", value=True)
        br.emit_event("status", title="正在运行", body="WebUI 发起任务", tone="running")

@router.post("/stop")
def stop():
    ctrl = get_controller()
    ctrl.stop_current_task = True
    # 同时停止 GUI 侧控制器（同进程双控制器场景）
    try:
        from game_auto.ui.bridge_registry import get_active_bridge
        br = get_active_bridge()
        if br is not None and getattr(br, "_controller", None) is not None:
            try:
                br._controller.stop_current_task = True
            except Exception as exc:
                logger.debug("[WebUI] 同步 GUI 控制器停止标志失败: %s", exc)
            # 若共享状态仍为 running，也标记为停止
            try:
                from game_auto.ui.webui.state import update_queue_state
                # 将当前运行项标记为 stopped
                from game_auto.ui.webui.state import get_run_status
                st = get_run_status()
                cur = st.get("current") or {}
                if cur.get("app_key"):
                    update_queue_state(cur["app_key"], "stopped", "用户停止")
            except Exception as exc:
                logger.debug("[WebUI] 标记队列停止状态失败: %s", exc)
    except Exception as exc:
        logger.debug("[WebUI] 停止 GUI 侧控制器失败: %s", exc)
    logger.info("[WebUI][运行] 收到停止请求")
    return {"ok": True}

@router.get("/logs")
def logs(limit: int = 100, q: str = "", login_only: bool = False, since: int = 0):
    limit = max(1, min(int(limit), 500))
    if login_only:
        from game_auto.ui.webui.state import get_login_logs
        data = get_login_logs(limit)
        if q:
            q = q[:80]
            data = [line for line in data if q in line]
        return {"logs": data}
    if since and not q:
        from game_auto.ui.webui.state import get_logs_since
        data, cursor = get_logs_since(int(since), limit)
        return {"logs": data, "cursor": cursor}
    from game_auto.ui.webui.state import get_recent_logs, get_log_cursor
    data = get_recent_logs(limit)
    if q:
        q = q[:80]
        data = [line for line in data if q in line]
        return {"logs": data}
    return {"logs": data, "cursor": get_log_cursor()}
