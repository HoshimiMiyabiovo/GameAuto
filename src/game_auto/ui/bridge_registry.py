"""GUI UiBridge 全局注册表（独立叶子模块，消除 bridge ↔ webui 循环依赖）。

``ui.bridge`` 在创建 ``UiBridge`` 实例时调用 ``set_active_bridge(self)``；
``ui.webui.api.automation`` 只依赖本模块读取当前活跃 bridge 来镜像队列/停止状态，
不再反向导入 ``ui.bridge``。
"""

from __future__ import annotations

from typing import Any, Optional

_active_bridge: Optional[Any] = None


def set_active_bridge(bridge: Optional[Any]) -> None:
    global _active_bridge
    _active_bridge = bridge


def get_active_bridge() -> Optional[Any]:
    return _active_bridge
