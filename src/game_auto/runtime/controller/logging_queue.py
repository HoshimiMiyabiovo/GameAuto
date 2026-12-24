"""GameAutomation 异步日志队列与消费线程哨兵守护。"""

from __future__ import annotations

import logging
import os
import queue
import sys
import threading
from logging.handlers import QueueHandler, QueueListener, TimedRotatingFileHandler
from typing import Optional

from ...services.logging_setup import OwnedTimedRotatingFileHandler
from ...settings import BACKUP_COUNT, LOG_FILE

# 日志队列化：GameAutomation logger 只挂 QueueHandler，写盘/转发由
# QueueListener 消费线程执行。E 盘/USB 盘 IO 卡住时仅消费线程阻塞，
# 任务线程的 logger.* 调用只是内存入队，永不钉死在坏盘上
# （2026-10-15 蓝屏复盘：同步写盘把任务线程挂到系统崩溃）。
_LOG_LISTENER = None
_LOG_LISTENER_ATEXIT = False
# 格式器提为模块常量：_rebuild_log_queue 与 _init_logger 共用，避免两处漂移
_LOG_FORMATTER = logging.Formatter(
    '[%(asctime)s.%(msecs)03d] [%(levelname)-8s] %(name)s:%(funcName)s:%(lineno)d - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
# 重建互斥 + 哨兵（2026-12-06 断流事故）：QueueListener 消费线程停止后业务
# 线程入队即返回、一切照常跑，文件日志静默丢失（当天 18:03:49 起 30+ 分钟
# 零写入，OCR 快照/sqlite 落库全正常，排查被日志骗了两轮）。哨兵线程周期
# 检查消费线程存活，死亡即自动重挂。
_LOG_QUEUE_LOCK = threading.Lock()
_LOG_GUARD: Optional[threading.Thread] = None
_LOG_GUARD_STOP = threading.Event()


def _file_log_disabled() -> bool:
    """测试子进程禁文件日志（GAMEAUTO_LOG_FILE_DISABLED / pytest 环境兜底）。"""
    return (
        os.environ.get("GAMEAUTO_LOG_FILE_DISABLED", "").strip().lower() in ("1", "true", "yes")
        or bool(os.environ.get("PYTEST_CURRENT_TEST"))
    )


def _rebuild_log_queue(logger: logging.Logger) -> None:
    """原子重建日志队列（QueueHandler + QueueListener + file/console）。

    2026-12-06 事故：旧实现先 stop 旧 listener、移除旧 QueueHandler，再构造新
    file handler——WebUI 懒初始化（state.get_controller 首次调用）等路径二次
    执行 _init_logger 时，构造中途失败（文件被瞬时占用等）会让旧 listener 已停、
    新 handler 没挂上 → 永久断流。现改为先构造全部新对象，成功后才替换旧件；
    构造失败抛异常时旧 listener 继续服务，日志不断流。
    """
    global _LOG_LISTENER
    # 同步门面模块符号，兼容直接读取 ac._LOG_LISTENER 的测试
    with _LOG_QUEUE_LOCK:
        preserved = [
            h for h in logger.handlers[:]
            if h.__class__.__name__ in ("WebLogHandler", "UILogHandler")
        ]
        # 1) 先构造新组件——此时旧 listener 仍在服务，构造失败即抛、不断流
        new_file: Optional[TimedRotatingFileHandler] = None
        if not _file_log_disabled():
            os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
            from ...settings.manager import get_log_config
            backup_count = max(0, int(get_log_config().get("backup_count", BACKUP_COUNT) or 0))
            # 提权进程新建的日志文件默认属 Administrators 组；handler 重写 _open，
            # 创建/轮转时自动把所有者归给当前登录用户并授予完全控制。
            new_file = OwnedTimedRotatingFileHandler(
                LOG_FILE, when='midnight', interval=1, backupCount=backup_count, encoding='utf-8'
            )
            new_file.setFormatter(_LOG_FORMATTER)
        console = logging.StreamHandler()
        console.setFormatter(_LOG_FORMATTER)
        new_queue: "queue.Queue" = queue.Queue(-1)
        new_qh = QueueHandler(new_queue)
        listener_handlers = [h for h in (new_file, console, *preserved) if h is not None]
        new_listener = QueueListener(
            new_queue, *listener_handlers, respect_handler_level=True,
        )
        # 2) 构造全部成功，才替换旧件：停旧 listener、移除旧 QueueHandler、
        #    close 旧 listener 持有的 file 流（旧实现从不 close，每次重建泄漏一个）
        old_listener = _LOG_LISTENER
        _LOG_LISTENER = None
        if old_listener is not None:
            try:
                old_listener.stop()
            except Exception:  # noqa: BLE001 - 日志设施自身失败
                # 旧 listener 线程可能已自行结束/队列已关；失败不影响下面重挂
                # （移除 handler + close 旧流 + 起新 listener）。这里不写日志：
                # 拆件期间 logger 状态未就绪，写入可能丢失或再次抛错。
                pass
        for h in logger.handlers[:]:
            if h.__class__.__name__ in ("WebLogHandler", "UILogHandler"):
                continue
            logger.removeHandler(h)
        if old_listener is not None:
            for h in getattr(old_listener, "handlers", []) or []:
                try:
                    h.close()
                except Exception:  # noqa: BLE001 - 日志设施自身失败
                    # 流可能已被 listener 线程关过或已断开，close 抛错无影响：
                    # 旧句柄不再被引用，会随 GC 释放。这里同样不写日志：旧件已拆、
                    # 新 logger 还没挂上，写了也可能丢或再抛。
                    pass
        logger.addHandler(new_qh)
        new_listener.start()
        _LOG_LISTENER = new_listener


def _log_listener_alive() -> bool:
    """哨兵判活：消费线程还在即认为可用（拿不到引用时不误判）。

    CPython ≥3.13 的 QueueListener 把消费线程存 `_thread`（`_monitor` 是
    推送方法本身）；旧版本 `_monitor` 直接是线程对象。两者都防御。
    """
    listener = _LOG_LISTENER
    if listener is None:
        return False
    monitor = getattr(listener, "_thread", None) or getattr(listener, "_monitor", None)
    if monitor is None or not hasattr(monitor, "is_alive"):
        return True
    return bool(monitor.is_alive())


def _ensure_log_guard(logger: logging.Logger) -> None:
    """启动日志哨兵线程（生产文件日志启用时；daemon、进程退出自动消亡）。"""
    global _LOG_GUARD
    if _file_log_disabled() or _LOG_GUARD_STOP.is_set():
        return
    if _LOG_GUARD is not None and _LOG_GUARD.is_alive():
        return
    _LOG_GUARD = threading.Thread(
        target=_log_guard_loop, args=(logger,), name="log-listener-guard", daemon=True
    )
    _LOG_GUARD.start()


def _log_guard_loop(logger: logging.Logger) -> None:
    """日志哨兵主循环：消费线程死亡 → 自动重挂文件日志。

    告警走 stderr 而非 GameAutomation logger——此刻正是日志通道死亡的时刻，
    走正常 logger 会再次静默入队丢失。
    """
    while not _LOG_GUARD_STOP.wait(5.0):
        try:
            if _log_listener_alive():
                continue
            with _LOG_QUEUE_LOCK:
                if _LOG_LISTENER is not None:
                    continue  # 其他线程已并发重建
            print("[日志哨兵] QueueListener 消费线程已停止，自动重挂文件日志",
                  file=sys.stderr, flush=True)
            _rebuild_log_queue(logger)
            print("[日志哨兵] 文件日志已重挂", file=sys.stderr, flush=True)
        except Exception as exc:  # noqa: BLE001 - 哨兵绝不能死
            try:
                print(f"[日志哨兵] 重挂失败: {exc}", file=sys.stderr, flush=True)
            except Exception:  # noqa: BLE001 - 最后一层输出通道也失败
                # pythonw 下 sys.stderr 可能是 None、或控制台句柄已关闭；此时既没有
                # logger（正在修的就是它）也没有 stderr，唯一正确动作是什么都不做。
                pass


def _stop_log_listener():
    global _LOG_LISTENER
    # 同步门面模块符号，兼容直接读取 ac._LOG_LISTENER 的测试
    _LOG_GUARD_STOP.set()
    guard = _LOG_GUARD
    if guard is not None and guard.is_alive():
        guard.join(timeout=2.0)
    listener = _LOG_LISTENER
    _LOG_LISTENER = None
    if listener is not None:
        try:
            listener.stop()
        except Exception:
            # 日志监听器正在退出，不能再写日志：此时写入可能丢失或再抛
            pass



def get_log_listener():
    return _LOG_LISTENER
