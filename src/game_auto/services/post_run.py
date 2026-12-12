"""一条龙收尾的应用服务：日报缓冲/推迟/兜发 + 自动关机决策。

原先这套状态机全部长在 ``ui/bridge_views/automation.py`` 的 QML mixin 里
（2h 强制发送、30min 卡死兜发、关机等发信、代际号防串台）。WebUI/CLI 想
复用只能整段复制，所以实际谁都没复制——WebUI 跑完不发日报，CLI 跑完不
关机，行为三份各不相同。

现在规则归这里，宿主只提供状态槽和 IO：

  state             持有 ``_email_*`` / ``_shutdown_*`` 字段的对象（UiBridge）
  email_sender      (report, warnings) -> (ok, error)
  shutdown_scheduler() -> bool            真正调用 shutdown /s
  toast(message, color)
  pending_provider() -> int               当天仍未执行的定时任务/更新补跑数
  is_running() -> bool, generation() -> int

状态仍然放在宿主上：这些字段是纯数据槽，且 GUI 退出清理与 30s tick 都在
读它们；把状态机单独搬走比连字段一起搬更不容易丢日报。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

# ── 日报推迟上限（2026-12-02）────────────────────────────────────────────
# 背景：日报统一推迟到「当天所有批次 + 定时任务 + 更新补跑」结束后发送，
# 但待发报告只存内存，批次被补跑卡住时收尾永远到不了，程序一关报告全丢。
# 两道保险：
#   1) 收尾推迟满 FORCE(2h) 仍没等到全部结束 → 先发缓冲；
#   2) 批次运行中推迟满 STUCK(30min)（批次卡在收尾补跑等内部步骤）→
#      30s tick 里兜发。
# 关机不参与强制发送，仍按原逻辑等全部任务结束。
EMAIL_FORCE_AFTER_SEC = 2 * 3600
EMAIL_STUCK_AFTER_SEC = 30 * 60

logger = logging.getLogger("GameAutomation.Services.PostRun")


@dataclass
class FinalizePlan:
    """批次收尾后的处置结果，供宿主决定要不要提示。"""

    pending_total: int = 0
    deferred: bool = False
    forced_sent: bool = False
    shutdown_scheduled: bool = False


class PostRunCoordinator:
    """邮件缓冲与关机调度的状态机；不持有 UI，也不直接调系统命令。"""

    def __init__(
        self,
        state,
        *,
        email_sender: Callable[[list, list], tuple],
        shutdown_scheduler: Callable[[], bool],
        toast: Callable[..., None],
        pending_provider: Callable[[], int],
        is_running: Callable[[], bool],
        generation: Callable[[], int],
        log: Optional[logging.Logger] = None,
    ):
        self.s = state
        self._email_sender = email_sender
        self._shutdown_scheduler = shutdown_scheduler
        self._toast = toast
        self._pending_provider = pending_provider
        self._is_running = is_running
        self._generation = generation
        self.log = log or logger

    # ── 批次内进度 ───────────────────────────────────────────────

    def note_progress(self) -> None:
        """记录最近一次任务开始/结束时间，卡死兜底靠它判断批次还有没有动静。"""
        self.s._email_last_progress_ts = time.time()

    def buffer_task_lines(self, lines) -> None:
        """单任务结束时就把报告行灌进日报缓冲（批次中途卡死也有内容可发）。"""
        lines = list(lines or [])
        if not lines:
            return
        with self.s._email_send_lock:
            self.s._email_report.extend(lines)

    # ── 收尾 ─────────────────────────────────────────────────────

    def begin(self, *, email_on_finish: bool, shutdown_on_finish: bool,
              report, warnings) -> FinalizePlan:
        """批次收尾：登记待发/待关机，再决定现在收尾还是继续等后续任务。"""
        plan = FinalizePlan()
        if email_on_finish:
            self.s._email_pending = True
        if self.s._email_pending:
            # 与 hook 实时缓冲/兜发清空共用一把锁：extend 与「复制后清空」
            # 交错时行可能丢进旧列表（2026-12-03 起所有缓冲写入统一上锁）
            with self.s._email_send_lock:
                self.s._email_report.extend(report)
                self.s._email_warnings.extend(warnings)
        if shutdown_on_finish:
            self.s._shutdown_pending = True

        pending_total = self._pending_provider()
        plan.pending_total = pending_total
        if pending_total:
            if self.s._email_pending or self.s._shutdown_pending:
                plan.deferred = True
                self.s._shutdown_deferred = self.s._shutdown_pending
                # 2026-12-02：推迟满上限就先发掉已累积的日报，不再无限等。
                now_ts = time.time()
                if self.s._email_pending and self.s._email_deferred_since is None:
                    self.s._email_deferred_since = now_ts
                deferred_age = (
                    now_ts - self.s._email_deferred_since
                    if self.s._email_deferred_since is not None
                    else 0.0
                )
                if self.s._email_pending and deferred_age >= EMAIL_FORCE_AFTER_SEC:
                    self.log.info(
                        "[收尾] 日报已推迟 %.0f 分钟（超过 %d 分钟上限），先发送已累积的报告，不再等待剩余 %d 个任务",
                        deferred_age / 60.0,
                        EMAIL_FORCE_AFTER_SEC // 60,
                        pending_total,
                    )
                    self._toast(
                        f"日报推迟已超 {EMAIL_FORCE_AFTER_SEC // 60} 分钟，先发送已累积的日报",
                        "#b66f1f",
                    )
                    self.send_pending()
                    plan.forced_sent = True
                else:
                    self.log.info(
                        "[收尾] 还有 %d 个定时任务/更新补跑未执行，邮件/关机推迟到全部结束",
                        pending_total,
                    )
                    self._toast(
                        f"还有{pending_total}个定时任务/更新补跑未执行，邮件/关机将等全部结束后统一处理",
                        "#b66f1f",
                    )
                return plan

        plan.shutdown_scheduled = self.finalize()
        return plan

    def finalize(self) -> bool:
        """当天全部任务结束后统一收尾：发送缓冲日报、最多调度一次关机。"""
        email_thread = self.send_pending()
        if not self.s._shutdown_pending:
            return False
        if email_thread is not None:
            self.log.info("[收尾] 日报正在发送，发信完成后再调度关机")
            return False
        return self.schedule_pending_shutdown()

    # ── 日报发送 ─────────────────────────────────────────────────

    def send_pending(self) -> Optional[threading.Thread]:
        """发送缓冲中的日报（有内容才发，发完清空缓冲）。

        防重复改为缓冲驱动：报告只在批次收尾 extend 一次、发送后立即清空、
        加锁防止收尾与兜底并发双发。发送失败的内容放回缓冲等下一次重试。
        """
        with self.s._email_send_lock:
            if not self.s._email_report and not self.s._email_warnings:
                return None
            report = list(dict.fromkeys(self.s._email_report))
            warnings = list(dict.fromkeys(self.s._email_warnings))
            self.s._email_pending = False
            self.s._email_report = []
            self.s._email_warnings = []
            self.s._email_deferred_since = None
            self.s._email_sent_date = time.strftime("%Y-%m-%d")
        generation = self._generation()
        self.log.info("[收尾] 发送日报（累积报告 %d 行）", len(report))

        def _send_email_async(report=report, warnings=warnings):
            try:
                email_ok, email_error = self._email_sender(
                    automation_report=report,
                    automation_warnings=warnings,
                )
                if not email_ok:
                    self.s._email_sent_date = ""
                    self._toast(f"邮件发送失败：{email_error}", "#b66f1f")
                    self.log.warning("[收尾] 邮件发送失败: %s", email_error)
                    with self.s._email_send_lock:
                        self.s._email_report = report + list(self.s._email_report)
                        self.s._email_warnings = warnings + list(self.s._email_warnings)
            except Exception:
                self.s._email_sent_date = ""
                with self.s._email_send_lock:
                    self.s._email_report = report + list(self.s._email_report)
                    self.s._email_warnings = warnings + list(self.s._email_warnings)
                self.log.exception("[收尾] 邮件发送异常")
            finally:
                # 发信前会实时刷新进度（最长 120s），关机必须等它结束，
                # 否则 60 秒关机可能抢在日报发出之前。
                # 推迟上限兜发时可能仍有任务没跑完——未全部结束就不放行
                # 推迟的关机，保持推迟等下一次正常收尾。
                try:
                    remaining = self._pending_provider()
                except Exception:
                    remaining = 0
                if remaining:
                    self.log.info(
                        "[收尾] 日报已先发，仍有 %d 个定时任务/更新补跑未结束，关机继续推迟",
                        remaining,
                    )
                    self.s._shutdown_deferred = self.s._shutdown_pending
                else:
                    self.schedule_pending_shutdown(generation)

        email_thread = threading.Thread(target=_send_email_async, daemon=True)
        email_thread.start()
        # GUI 退出清理按这个句柄做有界等待（os._exit 会跳过 daemon 线程）
        self.s._active_email_thread = email_thread
        return email_thread

    def check_stuck(self) -> None:
        """日报卡死兜底：推迟满 30 分钟先发，两条触发线。

        ①收尾推迟态：批次已到收尾、因定时任务/更新补跑未结束而推迟，
          推迟满 30min 兜发。
        ②批次中途卡死：批次卡在批次内部时收尾永远到不了，缓冲与推迟状态
          全没建立；判据改用任务动静——距最近一次任务开始/结束满 30 分钟
          且缓冲非空就兜发（正文标注部分日报，收尾时续报补全量）。
        """
        if not self._is_running():
            return
        deferred_ts = self.s._email_deferred_since
        if deferred_ts is not None and self.s._email_pending:
            age = time.time() - deferred_ts
            if age < EMAIL_STUCK_AFTER_SEC:
                return
            buffered = len(self.s._email_report) + len(self.s._email_warnings)
            self.log.info(
                "[收尾] 批次仍在运行且日报已推迟 %.0f 分钟（超过 %d 分钟兜底线），先发送缓冲中的 %d 行报告",
                age / 60.0,
                EMAIL_STUCK_AFTER_SEC // 60,
                buffered,
            )
            self._toast(
                f"批次疑似卡住，日报推迟已超 {EMAIL_STUCK_AFTER_SEC // 60} 分钟，先发送已累积的日报",
                "#b66f1f",
            )
            self.send_pending()
            return
        # 批次中途卡死：无推迟状态时看「最近任务动静」，缓冲非空才发
        progress_ts = self.s._email_last_progress_ts
        if progress_ts is None or not (self.s._email_report or self.s._email_warnings):
            return
        age = time.time() - progress_ts
        if age < EMAIL_STUCK_AFTER_SEC:
            return
        buffered = len(self.s._email_report) + len(self.s._email_warnings)
        self.log.info(
            "[收尾] 批次 %.0f 分钟无任务开始/结束事件（疑似卡住），先发送缓冲中的 %d 行部分日报",
            age / 60.0,
            buffered,
        )
        self._toast(
            f"批次 {EMAIL_STUCK_AFTER_SEC // 60} 分钟无任务动静（疑似卡住），先发送部分日报",
            "#b66f1f",
        )
        with self.s._email_send_lock:
            self.s._email_report.insert(0, "⏳ 部分日报：批次仍在运行，收尾后另有完整日报")
        self.send_pending()

    # ── 关机 ─────────────────────────────────────────────────────

    def schedule_pending_shutdown(self, generation: Optional[int] = None) -> bool:
        if not self.s._shutdown_pending:
            return False
        if generation is not None and generation != self._generation():
            self.log.info("[收尾] 新一轮任务已启动，取消旧批次的推迟关机")
            self.s._shutdown_pending = False
            self.s._shutdown_deferred = False
            return False
        if self.s._shutdown_deferred:
            self.log.info("[收尾] 推迟的关机现在执行（定时任务/更新补跑已全部结束）")
        self.s._shutdown_pending = False
        self.s._shutdown_deferred = False
        if self.s._shutdown_scheduled:
            return True
        if self._shutdown_scheduler():
            self._toast("任务已完成，60 秒后将自动关机。", "#b66f1f")
            return True
        self.log.warning("[收尾] 自动关机调度失败，请检查权限或系统设置")
        return False

    def clear_shutdown_pending(self) -> None:
        """新一轮启动/用户取消时清掉待关机意图（以最新意图为准）。"""
        self.s._shutdown_pending = False
        self.s._shutdown_deferred = False

    def mark_shutdown_unscheduled(self) -> None:
        self.s._shutdown_scheduled = False
