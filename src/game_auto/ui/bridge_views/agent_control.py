"""Agent 控制面的受控重启编排（必须运行在 Qt 主线程）。

流程：
- 网关线程只把 ``agent_reload_requested`` 事件投递到 UiBridge；本 mixin 在主线程
  处理。默认要求空闲，force=true 时先调既有 stopAutomation 并在安全点等旧批次停下。
- 先 ``QTimer.singleShot`` 短延迟，确保 HTTP 响应已经返回调用方；随后
  ``services.relaunch.spawn_relaunch_process()`` 拉起等实例锁的新 GUI，再
  ``QApplication.quit()`` 走 gui._cleanup_on_quit 的既有清理（停热键/看门狗、
  复位置顶、日志落盘、释放实例锁）并 os._exit。
- 拉起新进程失败：不退出，不重试，清掉 pending 并置 failed 供 host 解除
  “重启处理中”占位；同一时刻只接受一次请求（host 校验 + pending 双保险）。
"""

from __future__ import annotations

import time

from PySide6.QtCore import QTimer

from .common import logger


class AgentControlView:
    """UiBridge 的 Agent 重启事件处理。"""

    def _agent_reload_webui_running(self) -> bool:
        """WebUI 发起的批次在共享运行态里，不在 bridge._is_running 上。"""
        try:
            from ..webui import state as webui_state

            status = webui_state.get_run_status()
            return bool((status or {}).get("running"))
        except Exception as exc:
            logger.debug("[Agent] 读取 WebUI 运行态失败: %s", exc)
            return False

    def _agent_reload_is_idle(self) -> bool:
        return not bool(getattr(self, "_is_running", False)) and not self._agent_reload_webui_running()

    def _begin_agent_reload(self, force: bool = False) -> None:
        """主线程入口：验证/停止旧批次并安排退出重建。"""
        if getattr(self, "_agent_reload_pending", False):
            logger.warning("[Agent] 已有受控重启在处理中，忽略重复事件")
            return
        from ...services import relaunch as relaunch_mod

        self._agent_reload_pending = True
        self._agent_reload_failed = False
        self._agent_reload_wait_deadline = None
        logger.info("[Agent] 收到受控重启请求（force=%s）", bool(force))

        idle = self._agent_reload_is_idle()
        if not force and not idle:
            # host 已做空闲校验，这里是第二道防线（例如事件到达前刚好启动了新批次）。
            logger.warning("[Agent] 非空闲状态收到非强制重启，取消本次重启")
            self._agent_reload_pending = False
            self._agent_reload_failed = True
            return
        # 从这里起确认要重启：丢弃排队中的用户批次/定时任务；正常 stop 也会清
        # _pending_scheduled，这里主动清掉避免 force 等待期间 finished 又把它们拉起来。
        try:
            self._pending_scheduled.clear()
        except Exception as exc:
            logger.debug("[Agent] 清空排队定时任务失败: %s", exc)
        self._pending_user_batch = None
        if force and not idle:
            try:
                self.stopAutomation()
            except Exception:
                logger.exception("[Agent] 受控重启前停止任务失败，取消本次重启")
                self._agent_reload_pending = False
                self._agent_reload_failed = True
                return
            logger.info("[Agent] force=true：已请求停止当前批次，等待安全点后再重启")
            self._agent_reload_wait_deadline = time.monotonic() + float(relaunch_mod.RELAUNCH_STOP_TIMEOUT_SEC)
            QTimer.singleShot(relaunch_mod.RELAUNCH_STOP_POLL_MS, self._poll_agent_reload_ready)
            return
        # 空闲：延迟 500ms 让 HTTP 响应先写完，再拉起新进程/退出。
        QTimer.singleShot(relaunch_mod.RELAUNCH_DELAY_MS, self._finish_agent_reload)

    def _poll_agent_reload_ready(self) -> None:
        if not getattr(self, "_agent_reload_pending", False):
            return
        from ...services import relaunch as relaunch_mod

        if not self._agent_reload_is_idle():
            deadline = getattr(self, "_agent_reload_wait_deadline", None)
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                # 任务卡死不响应 stopAutomation 时不能无限等：取消本次重启并置
                # failed，让 host 的 _reload_in_progress 能在下次请求时复位。
                self._agent_reload_pending = False
                self._agent_reload_failed = True
                self._agent_reload_wait_deadline = None
                timeout_sec = float(relaunch_mod.RELAUNCH_STOP_TIMEOUT_SEC)
                logger.warning(
                    "[Agent] 受控重启等待旧批次停止超时（%gs），已取消本次重启并释放重启占位",
                    timeout_sec,
                )
                try:
                    self._request_toast(
                        f"受控重启失败：等待任务停止超过 {timeout_sec:g}s，已取消（可稍后重试）",
                        "#b04b44",
                    )
                except Exception as exc:
                    logger.debug("[Agent] 重启超时提示发送失败: %s", exc)
                return
            delay_ms = int(relaunch_mod.RELAUNCH_STOP_POLL_MS)
            if deadline is not None:
                delay_ms = max(1, min(delay_ms, int(max(0.0, deadline - now) * 1000) or 1))
            QTimer.singleShot(delay_ms, self._poll_agent_reload_ready)
            return
        self._agent_reload_wait_deadline = None

        logger.info("[Agent] 旧批次已到安全点，准备退出重建")
        QTimer.singleShot(relaunch_mod.RELAUNCH_DELAY_MS, self._finish_agent_reload)

    def _finish_agent_reload(self) -> None:
        """拉起等锁新进程；成功则退出旧进程走既有清理，失败则保留旧进程。"""
        if not getattr(self, "_agent_reload_pending", False):
            return
        from ...services import relaunch as relaunch_mod

        try:
            wait_sec = relaunch_mod.DEFAULT_LOCK_WAIT_SEC
            email_thread = getattr(self, "_active_email_thread", None)
            is_alive = getattr(email_thread, "is_alive", None)
            if callable(is_alive) and is_alive():
                # 旧进程退出清理会等日报线程最多 150s；这里同步放宽新进程等锁上限。
                wait_sec = relaunch_mod.MAX_LOCK_WAIT_SEC
            proc = relaunch_mod.spawn_relaunch_process(wait_sec=wait_sec)
        except Exception:
            self._agent_reload_pending = False
            self._agent_reload_failed = True
            logger.exception("[Agent] 受控重启拉起新进程失败，取消本次重启")
            try:
                self._request_toast("受控重启失败：无法启动新进程，请查看日志", "#b04b44")
            except Exception as exc:
                logger.debug("[Agent] 重启失败提示发送失败: %s", exc)
            return
        logger.info(
            "[Agent] 受控重启：已拉起新进程 PID=%s，本进程开始退出清理并释放实例锁",
            getattr(proc, "pid", None),
        )
        try:
            from PySide6.QtWidgets import QApplication

            QApplication.quit()
        except Exception:
            logger.exception("[Agent] 通知 Qt 退出失败；新进程等待实例锁超时后会自行退出")
