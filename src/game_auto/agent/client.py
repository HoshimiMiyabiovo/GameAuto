"""Agent 本地网关的 HTTP 客户端（CLI 与 MCP stdio server 共用）。

发现方式：读运行时发现文件（pid/port/token）；pid 已退出时自动清掉过期文件并报错。
协议：所有成功响应 {"ok": true, ...}，失败 {"ok": false, "error": 错误码, "message": 文案}；
HTTP 非 2xx 时把 message/code 转成 AgentClientError 抛出。只允许本机回环 URL。
受控重启（reload）：POST 立即返回 accepted/reloading，token 会轮换；``reload(wait=True)``
轮询发现文件（pid/token 变化 + /v1/health 恢复）并切换本实例地址/token，超时抛
``reload_timeout``。CLI/MCP 使用等待模式，不复用旧 token。
"""

from __future__ import annotations

import json
import socket
import time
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

    def reload(
        self,
        force: bool = False,
        *,
        wait: bool = False,
        timeout: float = 45.0,
        poll_interval: float = 0.5,
    ) -> Dict[str, Any]:
        """请求受控重启；wait=True 时等待新网关恢复并切换到新 pid/token。

        直接 HTTP 语义是先返回 ``accepted/reloading``；轮询等待只发生在调用方，
        用于满足“重启后 token 换新、不复用旧 token”的约定。
        """
        old_token = self.token
        old_pid = self.pid
        current = read_runtime_info(self.runtime_file)
        if current and str(current.get("token") or "") == old_token:
            try:
                old_pid = int(current.get("pid"))
            except (TypeError, ValueError):
                pass
        accepted = self._request("POST", "/v1/reload", body={"force": bool(force)})
        if not wait or not accepted.get("reloading"):
            return accepted
        return self._wait_for_relaunch(accepted, old_pid, old_token, timeout=timeout, poll_interval=poll_interval)

    def _wait_for_relaunch(
        self,
        accepted: Dict[str, Any],
        old_pid: Optional[int],
        old_token: str,
        *,
        timeout: float,
        poll_interval: float,
    ) -> Dict[str, Any]:
        timeout_sec = max(0.1, float(timeout or 0.0))
        poll_sec = max(0.05, float(poll_interval or 0.5))
        started_at = time.monotonic()
        deadline = started_at + timeout_sec
        last_error = ""
        while True:
            info = read_runtime_info(self.runtime_file)
            if info:
                new_token = str(info.get("token") or "")
                try:
                    new_pid = int(info.get("pid"))
                except (TypeError, ValueError):
                    new_pid = 0
                if (
                    new_token
                    and new_token != old_token
                    and new_pid > 0
                    and (old_pid is None or new_pid != old_pid)
                    and pid_alive(new_pid)
                ):
                    host = str(info.get("host") or "127.0.0.1")
                    port = int(info["port"])
                    trial = AgentClient(
                        base_url=f"http://{host}:{port}",
                        token=new_token,
                        runtime_file=self.runtime_file,
                        timeout=max(0.5, min(3.0, timeout_sec)),
                    )
                    try:
                        health = trial.health()
                    except AgentClientError as exc:
                        last_error = str(exc)
                    else:
                        self.base_url = trial.base_url
                        self.token = new_token
                        self.pid = new_pid
                        return {
                            **accepted,
                            "old_pid": old_pid,
                            "new_pid": new_pid,
                            "health": health,
                            "waited_sec": round(time.monotonic() - started_at, 1),
                        }
            now = time.monotonic()
            if now >= deadline:
                break
            time.sleep(min(poll_sec, max(0.01, deadline - now)))
        detail = f"（最后一次健康检查错误: {last_error}）" if last_error else ""
        raise AgentClientError(
            f"已接受受控重启，但 {timeout_sec:g}s 内未等到新网关就绪"
            f"（旧 PID={old_pid}，token 已轮换）{detail}",
            code="reload_timeout",
        )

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
