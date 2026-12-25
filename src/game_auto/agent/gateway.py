"""Agent 本地 HTTP 网关（FastAPI）：鉴权、权限范围、审计、事件长轮询、路由到 host。

安全边界：
- 只绑 127.0.0.1（由 server.py 启动 uvicorn 时保证）；中间件再校验来源地址/Host 头是
  回环、拒绝带 Origin 的浏览器请求（防 DNS rebinding / 本机网页偷调）。
- 除鉴权失败/内部错误外，所有响应都是 JSON 信封：成功 {"ok": true, ...}，
  失败 {"ok": false, "error": code, "message": ...}；错误码→HTTP 状态映射在 protocol.py。
- token 只从 Authorization: Bearer 头（兼容 X-Agent-Token）取，不接受 query 参数，
  审计日志也不记录 token 与请求体（只记 method/path/query 摘要/状态/耗时）。
- 权限分三档：read（状态/日志/失败/事件/任务列表/截图/OCR 永远允许）、control
  （run/stop/pause/resume/skip/reload 受 agent.allow_control 控制）、input（租约与点击/
  按键受 agent.allow_input 控制，host 里还有租约与自动化空闲校验）。
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Annotated, Any, Dict, Optional

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .protocol import (
    API_PREFIX,
    API_VERSION,
    SCOPE_CONTROL,
    SCOPE_INPUT,
    SCOPE_READ,
    AgentError,
    agent_config,
)

LOGGER = logging.getLogger("GameAutomation.Agent")

_LOOPBACK_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}


def _host_header_hostname(value: str) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("["):
        return text[1:].split("]", 1)[0]
    if ":" in text:
        return text.rsplit(":", 1)[0]
    return text


class AuditWriter:
    """JSONL 审计日志追加器；写失败只告警一次，绝不影响主请求。"""

    def __init__(self, path: Any = None):
        self._path = Path(path) if path is not None else None
        self._lock = threading.Lock()
        self._warned = False

    def _resolve_path(self) -> Optional[Path]:
        if self._path is not None:
            return self._path
        try:
            from ..settings.paths import LOG_DIR

            return Path(LOG_DIR) / "agent_audit.jsonl"
        except Exception:
            return None

    def write(self, record: Dict[str, Any]) -> None:
        path = self._resolve_path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(record, ensure_ascii=False, default=str)
            with self._lock:
                is_new = not path.exists()
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                if is_new:
                    from ..services.file_ownership import ensure_owner_full_control

                    ensure_owner_full_control(path)
        except Exception as exc:
            if not self._warned:
                self._warned = True
                LOGGER.warning("[Agent] 审计日志写入失败（后续同类失败不再刷屏）: %s", exc)


def create_app(
    host,
    *,
    token: str,
    config: Optional[Dict[str, Any]] = None,
    audit_path: Any = None,
    enforce_loopback: bool = True,
    log: Optional[logging.Logger] = None,
) -> FastAPI:
    """构造 Agent 网关应用。host 需提供 host.py 里的同名方法与 ``host.events``。"""
    cfg = agent_config(config)
    auth_token = str(token or "")
    if not auth_token:
        raise ValueError("Agent 网关必须配置非空 token")
    audit = AuditWriter(audit_path)
    app_log = log or LOGGER
    app = FastAPI(title="GameAuto Agent Gateway", version=API_VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.agent_host = host
    app.state.agent_config = cfg

    def _check_security(request: Request) -> None:
        if enforce_loopback:
            client = getattr(request, "client", None)
            client_host = str(getattr(client, "host", "") or "")
            if client_host not in ("127.0.0.1", "::1", "localhost"):
                raise AgentError("forbidden", "仅允许本机回环访问", 403)
            host_name = _host_header_hostname(request.headers.get("host", ""))
            if host_name not in _LOOPBACK_HOSTNAMES:
                raise AgentError("forbidden", f"Host 头不是回环地址: {host_name!r}", 403)
            if request.headers.get("origin"):
                raise AgentError("forbidden", "不接受浏览器跨源请求（禁止带 Origin 头）", 403)
        auth = str(request.headers.get("authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            presented = auth[7:].strip()
        else:
            presented = str(request.headers.get("x-agent-token") or "").strip()
        if not presented or not hmac.compare_digest(presented, auth_token):
            raise AgentError("unauthorized", "缺少或无效的 Agent token", 401)

    @app.middleware("http")
    async def _security_and_audit(request: Request, call_next):
        started = time.time()
        status = 500
        if request.url.path.startswith(API_PREFIX + "/") or request.url.path == API_PREFIX:
            try:
                _check_security(request)
            except AgentError as exc:
                status = exc.http_status
                audit.write({
                    "ts": time.time(),
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "ok": False,
                    "error": exc.code,
                    "duration_ms": round((time.time() - started) * 1000, 1),
                    "client": str(getattr(getattr(request, "client", None), "host", "") or ""),
                })
                return JSONResponse(
                    status_code=exc.http_status,
                    content={"ok": False, "error": exc.code, "message": exc.message},
                )
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            if request.url.path.startswith(API_PREFIX + "/") or request.url.path == API_PREFIX:
                query = {
                    str(k): (str(v)[:120] if isinstance(v, str) else v)
                    for k, v in request.query_params.items()
                }
                audit.write({
                    "ts": time.time(),
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "ok": status < 400,
                    "duration_ms": round((time.time() - started) * 1000, 1),
                    "client": str(getattr(getattr(request, "client", None), "host", "") or ""),
                    "query": query,
                })

    @app.exception_handler(AgentError)
    async def _agent_error_handler(_request: Request, exc: AgentError):
        return JSONResponse(
            status_code=exc.http_status,
            content={"ok": False, "error": exc.code, "message": exc.message},
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(_request: Request, _exc: RequestValidationError):
        # FastAPI 默认返回 422 + {"detail": ...}，与本网关统一信封不一致。
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "bad_request", "message": "请求参数格式错误"},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error_handler(_request: Request, exc: StarletteHTTPException):
        status = int(exc.status_code or 500)
        if status == 404:
            code = "not_found"
        elif status < 500:
            code = "bad_request"
        else:
            code = "internal"
        return JSONResponse(
            status_code=status,
            content={"ok": False, "error": code, "message": str(exc.detail or "请求失败")},
        )

    @app.exception_handler(Exception)
    async def _unhandled_error_handler(request: Request, exc: Exception):
        app_log.exception("[Agent] 处理请求异常 %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": "internal", "message": "内部错误"},
        )

    def _require_control() -> None:
        if not cfg.get("allow_control", True):
            raise AgentError("forbidden", "控制类操作未启用（app_config.json agent.allow_control=false）", 403)

    def _require_input() -> None:
        if not cfg.get("allow_input", False):
            raise AgentError(
                "input_disabled",
                "输入干预未启用（app_config.json agent.allow_input=true 并重启 GUI 后可用）",
            )

    # ── 只读 ──

    @app.get(API_PREFIX + "/health")
    def health():
        return {
            "ok": True,
            "api_version": API_VERSION,
            "pid": os.getpid(),
            "scopes": {
                SCOPE_READ: True,
                SCOPE_CONTROL: bool(cfg.get("allow_control", True)),
                SCOPE_INPUT: bool(cfg.get("allow_input", False)),
            },
        }

    @app.get(API_PREFIX + "/status")
    def status():
        return {"ok": True, **host.get_status()}

    @app.get(API_PREFIX + "/tasks")
    def tasks():
        return {"ok": True, "tasks": host.list_tasks()}

    @app.get(API_PREFIX + "/logs")
    def logs(cursor: Optional[int] = None, limit: int = 100, q: str = ""):
        return {"ok": True, **host.get_logs(cursor=cursor, limit=limit, query=q)}

    @app.get(API_PREFIX + "/failures")
    def failures(days: int = 7, limit: int = 20, flow: str = ""):
        return {"ok": True, **host.get_failures(days=days, limit=limit, flow=flow)}

    @app.get(API_PREFIX + "/events")
    def events(since: Optional[int] = None, limit: int = 100, timeout: float = 0.0, kinds: str = ""):
        kind_set = {k.strip() for k in str(kinds or "").split(",") if k.strip()} or None
        lim = max(1, min(int(limit or 100), 500))
        try:
            wait_sec = max(0.0, min(float(timeout or 0.0), 30.0))
        except (TypeError, ValueError):
            wait_sec = 0.0
        ring = host.events
        if wait_sec > 0:
            result = ring.wait(since=since, timeout=wait_sec, limit=lim, kinds=kind_set)
        else:
            result = ring.query(since=since, limit=lim, kinds=kind_set)
        return {"ok": True, **result}

    @app.get(API_PREFIX + "/screenshot")
    def screenshot(hwnd: Optional[int] = None):
        return {"ok": True, **host.screenshot(hwnd=hwnd)}

    @app.get(API_PREFIX + "/ocr")
    def ocr(hwnd: Optional[int] = None, min_confidence: Optional[float] = None):
        return {"ok": True, **host.ocr(hwnd=hwnd, min_confidence=min_confidence)}

    # ── 批次控制 ──

    @app.post(API_PREFIX + "/run")
    def run(payload: Annotated[Optional[Dict[str, Any]], Body()] = None):
        _require_control()
        data = payload or {}
        if not isinstance(data, dict):
            raise AgentError("bad_request", "请求体必须是 JSON 对象")
        return {
            "ok": True,
            **host.run(apps=data.get("apps"), force_rerun=bool(data.get("force_rerun", False))),
        }

    @app.post(API_PREFIX + "/stop")
    def stop():
        _require_control()
        return {"ok": True, **host.stop()}

    @app.post(API_PREFIX + "/pause")
    def pause():
        _require_control()
        return {"ok": True, **host.pause()}

    @app.post(API_PREFIX + "/resume")
    def resume():
        _require_control()
        return {"ok": True, **host.resume()}

    @app.post(API_PREFIX + "/skip")
    def skip():
        _require_control()
        return {"ok": True, **host.skip()}

    @app.post(API_PREFIX + "/reload")
    def reload(payload: Annotated[Optional[Dict[str, Any]], Body()] = None):
        """受控重启：异步投递主线程，立即返回 accepted/reloading；token 会轮换。"""
        _require_control()
        data = payload or {}
        if not isinstance(data, dict):
            raise AgentError("bad_request", "请求体必须是 JSON 对象")
        return {"ok": True, **host.request_reload(force=bool(data.get("force", False)))}

    # ── 输入租约与干预 ──

    @app.post(API_PREFIX + "/input/lease")
    def acquire_lease(payload: Annotated[Optional[Dict[str, Any]], Body()] = None):
        _require_input()
        data = payload or {}
        if not isinstance(data, dict):
            raise AgentError("bad_request", "请求体必须是 JSON 对象")
        return {"ok": True, **host.acquire_lease(ttl_sec=data.get("ttl_sec"))}

    @app.post(API_PREFIX + "/input/release")
    def release_lease(payload: Annotated[Optional[Dict[str, Any]], Body()] = None):
        _require_input()
        data = payload or {}
        if not isinstance(data, dict):
            raise AgentError("bad_request", "请求体必须是 JSON 对象")
        return {"ok": True, **host.release_lease(data.get("lease_id"))}

    @app.post(API_PREFIX + "/input/click")
    def input_click(payload: Annotated[Optional[Dict[str, Any]], Body()] = None):
        _require_input()
        data = payload or {}
        if not isinstance(data, dict):
            raise AgentError("bad_request", "请求体必须是 JSON 对象")
        result = host.input_click(
            x=data.get("x"),
            y=data.get("y"),
            lease_id=data.get("lease_id"),
            hwnd=data.get("hwnd"),
            clicks=data.get("clicks", 1),
        )
        return {"ok": True, **result}

    @app.post(API_PREFIX + "/input/click_text")
    def input_click_text(payload: Annotated[Optional[Dict[str, Any]], Body()] = None):
        _require_input()
        data = payload or {}
        if not isinstance(data, dict):
            raise AgentError("bad_request", "请求体必须是 JSON 对象")
        result = host.input_click_text(
            text=data.get("text"),
            lease_id=data.get("lease_id"),
            hwnd=data.get("hwnd"),
            min_confidence=data.get("min_confidence", 0.6),
            clicks=data.get("clicks", 1),
        )
        return {"ok": True, **result}

    @app.post(API_PREFIX + "/input/key")
    def input_key(payload: Annotated[Optional[Dict[str, Any]], Body()] = None):
        _require_input()
        data = payload or {}
        if not isinstance(data, dict):
            raise AgentError("bad_request", "请求体必须是 JSON 对象")
        result = host.input_key(key=data.get("key"), lease_id=data.get("lease_id"), hwnd=data.get("hwnd"))
        return {"ok": True, **result}

    return app
