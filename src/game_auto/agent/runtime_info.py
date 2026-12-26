"""Agent 运行时发现文件：GUI 启动网关时写 pid/port/token，CLI/MCP 客户端读取。

文件不属于持久凭据：进程退出（或下次启动）即失效，token 每次启动随机生成。
默认放 %LOCALAPPDATA%/game_auto/agent-runtime.json（用户作用域，不写仓库 data/），
可用环境变量 GAMEAUTO_AGENT_RUNTIME_FILE 覆盖（测试/多实例排查用）。
注意：ASCII/Windows 路径一律用 Path 推导或环境变量拼，不在源码里写本机绝对路径。
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional
import contextlib

LOGGER = logging.getLogger("GameAutomation.Agent")
RUNTIME_FILE_ENV = "GAMEAUTO_AGENT_RUNTIME_FILE"
DEFAULT_HOST = "127.0.0.1"


def default_runtime_file() -> Path:
    override = str(os.environ.get(RUNTIME_FILE_ENV, "") or "").strip()
    if override:
        return Path(override)
    base = str(os.environ.get("LOCALAPPDATA", "") or "").strip() or tempfile.gettempdir()
    return Path(base) / "game_auto" / "agent-runtime.json"


def generate_token() -> str:
    """生成一次性 Agent 会话 token（URL 安全字符，>= 32 字节熵）。"""
    return secrets.token_urlsafe(32)


def write_runtime_info(info: Dict[str, Any], path: Optional[Path] = None) -> Path:
    """原子写入发现文件；由提权进程落盘后把属主归还当前登录用户（CLI 普通权限可读）。"""
    target = Path(path) if path is not None else default_runtime_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = dict(info)
    data.setdefault("host", DEFAULT_HOST)
    data.setdefault("created_at", time.time())
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        try:
            from ..services.file_ownership import ensure_owner_full_control

            ensure_owner_full_control(tmp)
            ensure_owner_full_control(target.parent)
        except Exception as exc:
            LOGGER.debug("[Agent] 归还发现文件属主失败（不阻断写入）: %s", exc)
        os.replace(tmp, target)
    except Exception:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    return target


def read_runtime_info(path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """读取发现文件；不存在/损坏/结构不对返回 None。"""
    target = Path(path) if path is not None else default_runtime_file()
    try:
        with open(target, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        port = int(data.get("port"))
    except (TypeError, ValueError):
        return None
    if not (1 <= port <= 65535):
        return None
    return data


def remove_runtime_info(pid: Optional[int] = None, path: Optional[Path] = None) -> None:
    """删除发现文件；给了 pid 时只在文件属主 pid 匹配时删（防误删新实例写的文件）。"""
    target = Path(path) if path is not None else default_runtime_file()
    try:
        if pid is not None:
            with open(target, encoding="utf-8") as fh:
                data = json.load(fh)
            try:
                file_pid = int(data.get("pid"))
            except (TypeError, ValueError, AttributeError):
                file_pid = -1
            if file_pid != int(pid):
                return
        target.unlink()
    except (OSError, ValueError):
        return


def pid_alive(pid: int) -> bool:
    """pid 对应进程是否仍存活（psutil 缺失时保守返回 True，让客户端直接试连）。"""
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    try:
        import psutil

        return bool(psutil.pid_exists(pid_int))
    except Exception:
        return True
