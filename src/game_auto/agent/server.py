"""Agent 网关宿主：GUI 进程启动时按配置拉起本地网关并写运行时发现文件。

生命周期：
- 仅当 app_config.json 的 agent.enabled=true（并重启 GUI）才启动；端口默认 60172，
  可在 agent.port 修改。端口被占用时 fail-closed 记 warning 并返回 None，不抢端口。
- 启动时生成一次性随机 token，写到运行时发现文件（含 pid/port/token）；
  token 不写日志。退出时（atexit / GUI 收尾）删除发现文件。
- 网关跑在 daemon 线程（uvicorn），服务器只绑 127.0.0.1；日志环复用
  ui.webui.state.ensure_log_handler()（与 WebUI 同一份内存日志环，未配 WebUI 账号也有日志）。
- 测试可注入 host_factory / runtime_file / port / token 绕开真实配置与固定端口。
"""

from __future__ import annotations

import atexit
import logging
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from . import gateway, protocol, runtime_info
from .host import GuiAgentHost

LOGGER = logging.getLogger("GameAutomation.Agent")

_lock = threading.RLock()
_state: Dict[str, Any] = {"thread": None, "host": None, "info": None, "runtime_file": None}
_atexit_registered = False


def _port_connectable(port: int) -> bool:
    try:
        with socket.create_connection((runtime_info.DEFAULT_HOST, int(port)), timeout=0.3):
            return True
    except OSError:
        return False


def _port_available(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((runtime_info.DEFAULT_HOST, int(port)))
            return True
    except OSError:
        return False


def start_agent_gateway(
    bridge=None,
    *,
    config: Optional[Dict[str, Any]] = None,
    runtime_file: Any = None,
    port: Optional[int] = None,
    token: Optional[str] = None,
    audit_path: Any = None,
    host_factory: Optional[Callable[[], Any]] = None,
    wait_ready_sec: float = 3.0,
) -> Optional[Dict[str, Any]]:
    """按配置启动本地 Agent 网关；禁用/端口被占/启动失败返回 None。"""
    global _atexit_registered
    with _lock:
        existing_thread = _state.get("thread")
        if existing_thread is not None and existing_thread.is_alive():
            return dict(_state.get("info") or {}) or None
        if config is None:
            try:
                from ..settings import manager as cfg_manager

                raw_cfg = cfg_manager.load().get("agent")
            except Exception as exc:
                LOGGER.warning("[Agent] 读取 agent 配置失败，按未启用处理: %s", exc)
                raw_cfg = None
            cfg = protocol.agent_config(raw_cfg)
        else:
            cfg = protocol.agent_config(config)
        if not cfg.get("enabled"):
            LOGGER.debug("[Agent] 未启用（app_config.json agent.enabled=false），跳过启动")
            return None
        used_port = int(port if port is not None else cfg.get("port", 60172))
        if not _port_available(used_port):
            LOGGER.warning("[Agent] 端口 %s 已被占用，Agent 网关拒绝启动（fail-closed）", used_port)
            return None
        tok = str(token or runtime_info.generate_token())
        try:
            host = host_factory() if host_factory is not None else GuiAgentHost(
                bridge=bridge, config_loader=lambda: cfg,
            )
            app = gateway.create_app(host, token=tok, config=cfg, audit_path=audit_path)
        except Exception as exc:
            LOGGER.error("[Agent] 构造网关失败: %s", exc, exc_info=True)
            return None
        try:
            from ..ui.webui.state import ensure_log_handler

            ensure_log_handler()
        except Exception as exc:
            LOGGER.warning("[Agent] 挂接内存日志环失败（/v1/logs 仍可回落文件）: %s", exc)

        def _serve() -> None:
            try:
                import uvicorn

                server = uvicorn.Server(uvicorn.Config(
                    app,
                    host=runtime_info.DEFAULT_HOST,
                    port=used_port,
                    log_level="warning",
                    access_log=False,
                ))
                # 不能在这里拿 _lock：start_agent_gateway 启动期间持有 _lock 等端口就绪，
                # 子线程再抢同一把锁会死锁；dict 赋值在 GIL 下原子，直接写槽位。
                _state["uvicorn_server"] = server
                server.run()
            except Exception as exc:
                LOGGER.error("[Agent] 网关服务异常退出: %s", exc, exc_info=True)

        thread = threading.Thread(target=_serve, name="AgentGateway", daemon=True)
        info = {
            "pid": os.getpid(),
            "host": runtime_info.DEFAULT_HOST,
            "port": used_port,
            "token": tok,
            "api_version": protocol.API_VERSION,
            "created_at": time.time(),
        }
        target_runtime = Path(runtime_file) if runtime_file is not None else runtime_info.default_runtime_file()
        try:
            host.start_watcher()
            thread.start()
            deadline = time.time() + max(0.2, float(wait_ready_sec))
            while time.time() < deadline and not _port_connectable(used_port):
                if not thread.is_alive():
                    break
                time.sleep(0.05)
            if not _port_connectable(used_port):
                LOGGER.error("[Agent] 网关线程未能监听 127.0.0.1:%s，放弃本次启动", used_port)
                stale_server = _state.get("uvicorn_server")
                if stale_server is not None:
                    try:
                        stale_server.should_exit = True
                    except Exception as exc:
                        LOGGER.debug("[Agent] 通知未就绪的 uvicorn server 退出失败: %s", exc)
                _state["uvicorn_server"] = None
                try:
                    host.stop_watcher()
                except Exception as exc:
                    LOGGER.debug("[Agent] 启动未就绪后停止 host watcher 失败: %s", exc)
                return None
            runtime_info.write_runtime_info(info, target_runtime)
        except Exception as exc:
            LOGGER.error("[Agent] 启动网关失败: %s", exc, exc_info=True)
            try:
                host.stop_watcher()
            except Exception as exc2:
                LOGGER.debug("[Agent] 启动失败后停止 host watcher 失败: %s", exc2)
            return None
        _state.update({
            "thread": thread,
            "host": host,
            "info": info,
            "runtime_file": target_runtime,
        })
        if not _atexit_registered:
            _atexit_registered = True
            atexit.register(stop_agent_gateway)
        LOGGER.info("[Agent] 本地 Agent 控制面已启动 http://%s:%s（仅回环，Bearer token）",
                    runtime_info.DEFAULT_HOST, used_port)
        return dict(info)


def stop_agent_gateway() -> None:
    """停止宿主侧状态并删除发现文件（uvicorn 线程是 daemon，进程退出即结束）。"""
    with _lock:
        info = _state.get("info")
        host = _state.get("host")
        runtime_file = _state.get("runtime_file")
        server = _state.get("uvicorn_server")
        thread = _state.get("thread")
        pid = int(info.get("pid")) if isinstance(info, dict) and info.get("pid") else os.getpid()
        _state.update({"thread": None, "host": None, "info": None, "runtime_file": None, "uvicorn_server": None})
    if server is not None:
        try:
            server.should_exit = True
        except Exception as exc:
            LOGGER.debug("[Agent] 停止 uvicorn server 失败: %s", exc)
    if thread is not None and thread.is_alive():
        thread.join(timeout=3.0)
    if host is not None:
        try:
            host.stop_watcher()
        except Exception as exc:
            LOGGER.debug("[Agent] 停止 host 失败: %s", exc)
    if runtime_file is not None:
        runtime_info.remove_runtime_info(pid=pid, path=runtime_file)


def agent_gateway_info() -> Optional[Dict[str, Any]]:
    """当前进程内网关信息副本（不含 token 的脱敏版供 UI/诊断读取）。"""
    with _lock:
        info = _state.get("info")
        if not isinstance(info, dict):
            return None
        return {k: v for k, v in info.items() if k != "token"}
