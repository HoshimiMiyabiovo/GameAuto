"""Agent 控制面协议常量：默认配置、权限范围、统一错误类型。

本模块刻意保持零项目内依赖（settings.manager 会反过来导入 DEFAULT_AGENT_CONFIG
作为默认配置段），不要在顶层 import runtime/ui/settings。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

API_VERSION = "1"
API_PREFIX = "/v1"

# app_config.json 的 agent 段默认值。enabled 默认关闭；allow_input 还要再开一道闸
# （截图/OCR 只读，点击/按键必须在 allow_input=true 且持有未过期的输入租约时才放行）。
DEFAULT_AGENT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "port": 60172,
    "allow_control": True,
    "allow_input": False,
    "input_lease_ttl_sec": 120,
}

# 权限范围：网关按动作检查配置开关。
SCOPE_READ = "read"
SCOPE_CONTROL = "control"
SCOPE_INPUT = "input"

_HTTP_STATUS_BY_CODE: Dict[str, int] = {
    "bad_request": 400,
    "unauthorized": 401,
    "forbidden": 403,
    "input_disabled": 403,
    "input_locked": 403,
    "input_blocked": 409,
    "not_found": 404,
    "text_not_found": 404,
    "no_game_window": 409,
    "window_unavailable": 409,
    "not_running": 409,
    "conflict": 409,
    "automation_running": 409,
    "capture_failed": 500,
    "ocr_failed": 500,
    "input_failed": 500,
    "unavailable": 503,
    "internal": 500,
}


class AgentError(Exception):
    """可预期的 Agent 控制面错误：网关按 code 映射 HTTP 状态并回 JSON 信封。"""

    def __init__(self, code: str, message: str, http_status: Optional[int] = None):
        super().__init__(message)
        self.code = str(code or "internal")
        self.message = str(message or "")
        self.http_status = int(http_status or _HTTP_STATUS_BY_CODE.get(self.code, 400))


def agent_config(raw: Any = None) -> Dict[str, Any]:
    """把 app_config.json 的 agent 段归一化成带默认值的 dict（类型错误回退默认）。"""
    cfg = dict(DEFAULT_AGENT_CONFIG)
    if isinstance(raw, dict):
        for key in cfg:
            if key in raw:
                cfg[key] = raw[key]
    cfg["enabled"] = bool(cfg.get("enabled", False))
    try:
        cfg["port"] = int(cfg.get("port", DEFAULT_AGENT_CONFIG["port"]))
    except (TypeError, ValueError):
        cfg["port"] = DEFAULT_AGENT_CONFIG["port"]
    if not (1024 <= cfg["port"] <= 65535):
        cfg["port"] = DEFAULT_AGENT_CONFIG["port"]
    cfg["allow_control"] = bool(cfg.get("allow_control", True))
    cfg["allow_input"] = bool(cfg.get("allow_input", False))
    try:
        ttl = int(cfg.get("input_lease_ttl_sec", DEFAULT_AGENT_CONFIG["input_lease_ttl_sec"]))
    except (TypeError, ValueError):
        ttl = DEFAULT_AGENT_CONFIG["input_lease_ttl_sec"]
    cfg["input_lease_ttl_sec"] = max(5, min(ttl, 600))
    return cfg
