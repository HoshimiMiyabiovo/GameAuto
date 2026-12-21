# -*- coding: utf-8 -*-
"""永不抛异常的日志调用封装（日志设施 / 取证旁路专用）。

## 为什么需要

- 失败取证（``flow_diagnostics.record_failure`` 等）有「永不抛异常」铁律：
  诊断自己炸了不能掩盖原始错误，也不能打断看门狗强杀 / 收尾 / 批次续跑。
- 但日志设施在本项目真坏过：12-06 ``auto_runner.log`` 静默断流 30+ 分钟
  （QueueListener 线程死亡）、pythonw 下 ``sys.stderr`` 可能是 ``None``、
  Qt 对象回收后日志 handler 回调抛错。logger 自己抛异常时再写日志只会递归。
- 于是调用点到处手写 ``try: logger.debug(...) / except Exception: pass``：
  样板重复、原因注释容易漏（2026-12-21 审计：src 里 12 处这种嵌套样板，
  3 处无注释）。

统一入口：``safe_debug`` / ``safe_warning`` / ``safe_log``。吞掉日志调用自身的
所有异常并返回 ``False``（成功发出返回 ``True``），调用方不用再包 try/except。
只用于「日志写不进去也不能影响主流程」的旁路 / 诊断位置；普通业务日志照旧
直接调 logger（那边失败应该暴露出来）。
"""

from __future__ import annotations

import logging
from typing import Any, Optional

__all__ = ["safe_log", "safe_debug", "safe_warning"]


def safe_log(
    logger: Optional[logging.Logger],
    level: str,
    msg: Any,
    *args: Any,
    **kwargs: Any,
) -> bool:
    """按级别名（``debug``/``warning``/...）调用 logger；失败一律静默返回 False。

    ``logger`` 为 None、没有该级别方法、或方法本身抛异常（含 handler emit
    抛错、格式化参数不匹配等）都不会向外抛。msg 与 args 原样转发，保持
    日志的延迟格式化（``%s`` 占位）语义不变。
    """
    if logger is None:
        return False
    try:
        getattr(logger, level)(msg, *args, **kwargs)
        return True
    except Exception:
        # 日志设施自身失败时无声退出：再记录只会在同一个坏 logger 上递归
        return False


def safe_debug(
    logger: Optional[logging.Logger],
    msg: Any,
    *args: Any,
    **kwargs: Any,
) -> bool:
    """``safe_log(logger, "debug", ...)`` 的便捷包装。"""
    return safe_log(logger, "debug", msg, *args, **kwargs)


def safe_warning(
    logger: Optional[logging.Logger],
    msg: Any,
    *args: Any,
    **kwargs: Any,
) -> bool:
    """``safe_log(logger, "warning", ...)`` 的便捷包装。"""
    return safe_log(logger, "warning", msg, *args, **kwargs)
