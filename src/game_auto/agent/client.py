"""Agent 本地网关的 HTTP 客户端（CLI 与 MCP stdio server 共用）。

发现方式：读运行时发现文件（pid/port/token）；pid 已退出时自动清掉过期文件并报错。
协议：所有成功响应 {"ok": true, ...}，失败 {"ok": false, "error": 错误码, "message": 文案}；
HTTP 非 2xx 时把 message/code 转成 AgentClientError 抛出。只允许本机回环 URL。
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from .runtime_info import default_runtime_file, pid_alive, read_runtime_info, remove_runtime_info


class AgentClientError(RuntimeError):
    """客户端可预期的失败（服务未启动/鉴权失败/业务错误）；CLI/MCP 直接展示 message。"""

    def __init__(self, message: str, code: str = "", status: int = 0):
        super().__init__(message)
        self.code = str(code or "")
        self.status = int(status or 0)


def _discover(runtime_file=None) -> Dict[str, Any]:
    info = read_runtime_info(runtime_file)
    if not info:
        raise AgentClientError(
            "未找到 Agent 运行时文件：请确认 Game Auto GUI 正在运行，且 app_config.json 的 agent.enabled=true"
            "（首次开启后需重启 GUI）。"
        )
    pid = info.get("pid")
    if pid is not None and not pid_alive(int(pid)):
        remove_runtime_info(pid=int(pid), path=runtime_file)
        raise AgentClientError(f"Agent 运行时文件已过期（进程 PID={pid} 已退出）：请重启 Game Auto GUI。")
    if not info.get("token"):
        raise AgentClientError("Agent 运行时文件缺少 token（可能已损坏）：请重启 Game Auto GUI。")
    return info


class AgentClient:
    """本地 Agent 网关的薄客户端；实例创建时确定 base_url + token。"""

    def __init__(
        self,
        base_url: Optional[str] = None,
        token: Optional[str] = None,
        runtime_file=None,
        timeout: float = 20.0,
    ):
        self.timeout = float(timeout or 20.0)
        self.runtime_file = runtime_file if runtime_file is not None else default_runtime_file()
        if base_url and token:
            self.base_url = str(base_url).rstrip("/")
            self.token = str(token)
            self.pid: Optional[int] = None
        else:
            info = _discover(runtime_file)
            host = str(info.get("host") or "127.0.0.1")
            port = int(info["port"])
            self.base_url = f"http://{host}:{port}"
            self.token = str(info["token"])
            try:
                self.pid = int(info.get("pid")) if info.get("pid") is not None else None
            except (TypeError, ValueError):
                self.pid = None

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        url = self.base_url + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        data = None
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=float(timeout or self.timeout)) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raw = ""
            try:
                raw = exc.read().decode("utf-8", errors="replace")
            except Exception:
                raw = ""
            parsed: Dict[str, Any] = {}
            try:
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    parsed = loaded
            except (ValueError, TypeError):
                parsed = {}
            message = str(parsed.get("message") or parsed.get("detail") or raw or exc)
            raise AgentClientError(message, code=str(parsed.get("error") or ""), status=int(exc.code or 0)) from exc
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise AgentClientError(f"无法连接 Agent 网关 {self.base_url}: {reason}") from exc
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise AgentClientError(f"Agent 网关返回了非 JSON 响应（HTTP {getattr(resp, 'status', '?')}）") from exc
        if not isinstance(payload, dict):
            raise AgentClientError("Agent 网关响应格式错误（不是 JSON 对象）")
        if not payload.get("ok") and payload.get("error"):
            raise AgentClientError(
                str(payload.get("message") or payload.get("error")),
                code=str(payload.get("error")),
            )
        return payload

    # ── 只读 ──

    def health(self) -> Dict[str, Any]:
        return self._request("GET", "/v1/health")

    def status(self) -> Dict[str, Any]:
        return self._request("GET", "/v1/status")

    def tasks(self) -> Dict[str, Any]:
        return self._request("GET", "/v1/tasks")

    def logs(self, cursor: Optional[int] = None, limit: int = 100, q: str = "") -> Dict[str, Any]:
        return self._request("GET", "/v1/logs", params={"cursor": cursor, "limit": limit, "q": q or None})

    def failures(self, days: int = 7, limit: int = 20, flow: str = "") -> Dict[str, Any]:
        return self._request("GET", "/v1/failures", params={"days": days, "limit": limit, "flow": flow or None})

    def events(self, since: Optional[int] = None, limit: int = 100, timeout: float = 0.0,
               kinds: Optional[List[str]] = None) -> Dict[str, Any]:
        kind_arg = ",".join(str(k) for k in kinds) if kinds else None
        call_timeout = max(self.timeout, float(timeout or 0.0) + 10.0)
        return self._request(
            "GET",
            "/v1/events",
            params={"since": since, "limit": limit, "timeout": timeout, "kinds": kind_arg},
            timeout=call_timeout,
        )

    def screenshot(self, hwnd: Optional[int] = None) -> Dict[str, Any]:
        return self._request("GET", "/v1/screenshot", params={"hwnd": hwnd})

    def ocr(self, hwnd: Optional[int] = None, min_confidence: Optional[float] = None) -> Dict[str, Any]:
        return self._request("GET", "/v1/ocr", params={"hwnd": hwnd, "min_confidence": min_confidence})

    # ── 批次控制 ──

    def run(self, apps: Optional[List[Any]] = None, force_rerun: bool = False) -> Dict[str, Any]:
        body: Dict[str, Any] = {"force_rerun": bool(force_rerun)}
        if apps is not None:
            body["apps"] = apps
        return self._request("POST", "/v1/run", body=body)

    def stop(self) -> Dict[str, Any]:
        return self._request("POST", "/v1/stop", body={})

    def pause(self) -> Dict[str, Any]:
        return self._request("POST", "/v1/pause", body={})

    def resume(self) -> Dict[str, Any]:
        return self._request("POST", "/v1/resume", body={})

    def skip(self) -> Dict[str, Any]:
        return self._request("POST", "/v1/skip", body={})

    # ── 输入 ──

    def acquire_lease(self, ttl_sec: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if ttl_sec is not None:
            body["ttl_sec"] = int(ttl_sec)
        return self._request("POST", "/v1/input/lease", body=body)

    def release_lease(self, lease_id: str) -> Dict[str, Any]:
        return self._request("POST", "/v1/input/release", body={"lease_id": lease_id})

    def click(self, x: float, y: float, lease_id: str, hwnd: Optional[int] = None,
              clicks: int = 1) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/v1/input/click",
            body={"x": x, "y": y, "lease_id": lease_id, "hwnd": hwnd, "clicks": int(clicks)},
        )

    def click_text(self, text: str, lease_id: str, hwnd: Optional[int] = None,
                   min_confidence: Optional[float] = None, clicks: int = 1) -> Dict[str, Any]:
        body: Dict[str, Any] = {"text": text, "lease_id": lease_id, "clicks": int(clicks)}
        if hwnd is not None:
            body["hwnd"] = hwnd
        if min_confidence is not None:
            body["min_confidence"] = float(min_confidence)
        return self._request("POST", "/v1/input/click_text", body=body)

    def key(self, key: str, lease_id: str, hwnd: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"key": key, "lease_id": lease_id}
        if hwnd is not None:
            body["hwnd"] = hwnd
        return self._request("POST", "/v1/input/key", body=body)
