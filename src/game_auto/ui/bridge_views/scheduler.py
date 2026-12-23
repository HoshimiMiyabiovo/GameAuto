"""定时启动（scheduled_tasks）与更新补跑队列。"""

import json
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from PySide6.QtCore import Slot

from ...services.game_update_calendar import (
    CN_TZ,
    OPEN_BUFFER_MIN,
    UPDATE_RETRY_FILE,
    get_maintenance_state,
    get_update_info,
)
# 排队规则（due 计算 / 条目构造 / 读改写）在 services/update_retry_queue，
# 与 WebUI / CLI 共用一份；这里只负责注入宿主 IO（队列路径、实例锁）。
from ...services.update_retry_queue import (
    enqueue_maintenance_retry,
    load_entries as load_retry_entries,
    parse_entry_dt as _parse_queue_dt,
    retry_scheduled_date as _queue_scheduled_date,
    save_entries as save_retry_entries,
    split_stale_session_entries as _split_stale_session_entries,
)
from .common import logger
from ...runtime.skip_signals import CLIENT_UPDATING_SKIP


# 程序启动后的补跑宽限：启动瞬间立刻跑“更新补跑”会把刚打开的界面直接占住
# （2026-11-26：每次重启程序都先跑异环补跑，用户点的批次一直排不上队）。
# 宽限期内补跑不自动开跑，让用户有机会点自己的一条龙。
UPDATE_RETRY_STARTUP_GRACE_SEC = 120.0
_BOOT_MONOTONIC = time.monotonic()

# GUI 会话起点：更新补跑条目只在**创建它的那个会话**里有效（2026-12-17 用户口径
# 「这个标记应该只存活到 GUI 关闭，哪有电脑都重启了还补跑」）。执行侧按
# `created_at >= RETRY_SESSION_STARTED_AT` 过滤，更早的条目丢弃并记账——
# 否则磁盘上的队列会让补跑跨 GUI 重启、跨开关机自己复活：
# 12-17 实测 19:47:40 跑一批 → 19:48:18 GUI 重启 → 19:50:18 又跑一批（异环重开）。
# 规则本体在 `services/update_retry_queue.split_stale_session_entries`。
RETRY_SESSION_STARTED_AT = datetime.now(CN_TZ)

# 客户端自身更新（无公告可查）的补跑延迟：首次 20 分钟，之后逐次翻倍（见
# `_schedule_client_update_retry`）。773MB 实测量级 ~10 分钟，留一倍余量；
# 上限 2 小时避免慢速网络把条目拖到深夜。
CLIENT_UPDATE_RETRY_DELAY_MIN = 20
CLIENT_UPDATE_RETRY_DELAY_MAX_MIN = 120


class SchedulerView:
    """每 30s 检查定时任务，并按公告开服时间安排更新补跑。"""
    # ═══════════ 定时启动（scheduled_tasks） ═══════════

    _SCHED_TIME_RE = None  # 惰性编译，见 _valid_sched_time

    @staticmethod
    def _valid_sched_time(time_str: str) -> bool:
        """校验 HH:MM 格式（00:00 ~ 23:59）。"""
        import re
        return bool(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", (time_str or "").strip()))

    @staticmethod
    def _normalize_sched_time(time_str: str) -> str:
        """宽松归一化：接受 "7:30" / "07:3" / 带空格，统一成 "HH:MM"；非法返回 ""。"""
        import re
        s = (time_str or "").strip().replace("：", ":").replace("．", ":").replace(".", ":")
        m = re.fullmatch(r"(\d{1,2})\s*:\s*(\d{1,2})", s)
        if not m:
            return ""
        try:
            h, mi = int(m.group(1)), int(m.group(2))
        except ValueError:
            return ""
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"
        return ""

    def _load_scheduled_tasks(self) -> List[Dict]:
        from ...settings import manager as cfg_manager
        # 2026-11-09：配置写路径已全部收敛进 manager 锁内（update_config），
        # 进程内缓存与磁盘保持一致，不再需要 force=True 每 30s 全量重读 +
        # DPAPI 解密（审计 P2-6）。跨进程写（settings_gui）只动 qbittorrent/
        # log/global 段，不碰 scheduled_tasks。
        cfg = cfg_manager.load()
        tasks = cfg.get("scheduled_tasks") or []
        return tasks if isinstance(tasks, list) else []

    def _save_scheduled_tasks(self, tasks: List[Dict]) -> bool:
        from ...settings import manager as cfg_manager
        try:
            # 锁内原子读改写：30s 定时器与签到回写等并发写者不再互相覆盖
            def _apply(root_cfg) -> None:
                root_cfg["scheduled_tasks"] = tasks
            cfg_manager.update_config(_apply)
            return True
        except Exception as exc:
            logger.exception("[Bridge] 保存定时任务失败")
            self._request_toast(f"保存定时任务失败: {exc}", "#b04b44")
            return False

    @Slot(result=str)
    def getScheduledTasks(self) -> str:
        """返回定时任务列表 JSON。"""
        try:
            tasks = self._load_scheduled_tasks()
        except Exception:
            tasks = []
        return json.dumps(tasks, ensure_ascii=False)

    @Slot(str, result=bool)
    def addScheduledTask(self, task_json: str) -> bool:
        """新增定时任务。task_json: {"name","time","apps":[{"app_key","script_choice"}],"enabled"}"""
        try:
            task = json.loads(task_json or "{}")
        except json.JSONDecodeError:
            self._request_toast("定时任务参数解析失败", "#b04b44")
            return False

        time_str = self._normalize_sched_time(str(task.get("time") or ""))
        apps = task.get("apps") or []
        if not time_str:
            self._request_toast("时间格式不对，随便写就行（如 7:30 / 07:30）", "#b66f1f")
            return False
        apps_clean = [
            {"app_key": str(a.get("app_key") or ""), "script_choice": a.get("script_choice") or None}
            for a in apps if isinstance(a, dict) and a.get("app_key")
        ]
        if not apps_clean:
            self._request_toast("请至少选择一个任务", "#b66f1f")
            return False

        # 同一时间+同一组任务的重复项直接拒绝，防止连点产生重复条目
        app_keys = sorted(a["app_key"] for a in apps_clean)
        for t in self._load_scheduled_tasks():
            if t.get("time") == time_str and sorted(
                    a.get("app_key") for a in (t.get("apps") or [])) == app_keys:
                self._request_toast("该任务在此时段已有定时配置", "#b66f1f")
                return False

        tasks = self._load_scheduled_tasks()
        new_task = {
            "id": f"st-{int(time.time() * 1000)}",
            "name": str(task.get("name") or "").strip() or f"定时 {time_str}",
            "time": time_str,
            "apps": apps_clean,
            "enabled": bool(task.get("enabled", True)),
            # True = 仅补跑今日未完成的任务；到点时已成功的游戏由
            # run_task_batch 的“今日已完成”检查跳过（force_rerun=False）。
            "skip_if_done_today": bool(task.get("skip_if_done_today", False)),
            "last_fired_date": "",
        }
        tasks.append(new_task)
        if not self._save_scheduled_tasks(tasks):
            return False
        self.scheduledTasksChanged.emit(self.getScheduledTasks())
        self._request_toast(f"定时任务已添加：每天 {time_str}", "#2f7d4a")
        return True

    @Slot(str)
    def removeScheduledTask(self, task_id: str):
        tasks = self._load_scheduled_tasks()
        tasks = [t for t in tasks if t.get("id") != task_id]
        if self._save_scheduled_tasks(tasks):
            self.scheduledTasksChanged.emit(self.getScheduledTasks())

    @Slot(str, bool)
    def toggleScheduledTask(self, task_id: str, enabled: bool):
        tasks = self._load_scheduled_tasks()
        for t in tasks:
            if t.get("id") == task_id:
                t["enabled"] = bool(enabled)
                break
        if self._save_scheduled_tasks(tasks):
            self.scheduledTasksChanged.emit(self.getScheduledTasks())

    def _check_scheduled_tasks(self):
        """每 30s 由 QTimer 调用；到点且今天未触发过的任务启动一次。"""
        if getattr(self, "_auto_run_paused", False):
            # 用户已主动停止：不再自动拉起定时任务，直到手动点"开始"
            return
        try:
            today = time.strftime("%Y-%m-%d")
            now_hm = time.strftime("%H:%M")
            tasks = self._load_scheduled_tasks()
            dirty = False
            pending_retry_keys = {
                str(e.get("app_key") or "") for e in self._pending_update_retries()
            }
            for task in tasks:
                if not task.get("enabled"):
                    continue
                if str(task.get("time")) != now_hm:
                    continue
                if task.get("last_fired_date") == today:
                    continue
                fired_task = task
                apps = task.get("apps") or []
                if pending_retry_keys:
                    remaining = [
                        a for a in apps
                        if str(a.get("app_key") or "") not in pending_retry_keys
                    ]
                    if len(remaining) != len(apps):
                        logger.info(
                            "[定时任务] %s: %d 个任务由更新补跑接管，跳过固定补跑",
                            task.get("name") or task.get("id"), len(apps) - len(remaining),
                        )
                        if not remaining:
                            task["last_fired_date"] = today
                            dirty = True
                            continue
                        fired_task = dict(task)
                        fired_task["apps"] = remaining
                # 无论是否真的启动，当天都只触发一次（避免 30s 窗口内重复）
                task["last_fired_date"] = today
                dirty = True
                self._fire_scheduled_task(fired_task)
            if dirty:
                self._save_scheduled_tasks(tasks)
                self.scheduledTasksChanged.emit(self.getScheduledTasks())
            self._check_update_retries()
        except Exception:
            logger.exception("[Bridge] 定时任务检查失败")

    def _unfired_scheduled_today(self) -> List[Dict]:
        """今天仍会执行的定时任务（含排队中的），用于邮件/关机让路计数。"""
        out: List[Dict] = [dict(p) for p in self._pending_scheduled]
        try:
            today = time.strftime("%Y-%m-%d")
            now_hm = time.strftime("%H:%M")
            seen = {p.get("id") for p in out}
            for t in self._load_scheduled_tasks():
                if not t.get("enabled") or t.get("last_fired_date") == today:
                    continue
                if t.get("id") in seen:
                    continue
                # _check_scheduled_tasks 只在整分钟匹配时触发；已过点的任务
                # 不会再运行，不能让它永久阻塞邮件/关机收尾。
                if str(t.get("time") or "") < now_hm:
                    continue
                out.append(t)
        except Exception as exc:
            logger.debug("[Bridge] 读取今日已触发定时任务失败: %s", exc)
        return out

    def _has_unfired_scheduled_today(self) -> bool:
        """今天是否还有启用但未执行的定时任务/更新补跑（含排队中的）。"""
        return bool(self._unfired_scheduled_today()) or bool(self._pending_update_retries())

    def _fire_scheduled_task(self, task: Dict):
        name = task.get("name") or task.get("id")
        apps = task.get("apps") or []
        skip_if_done = bool(task.get("skip_if_done_today", False))
        logger.info(
            "[定时任务] 到点触发: %s (每天 %s, %d 个任务, 仅补跑未完成=%s)",
            name, task.get("time"), len(apps), skip_if_done,
        )
        if self._is_running:
            # 改为排队：本轮结束后自动执行，不再直接跳过
            if not any(p.get("id") == task.get("id") for p in self._pending_scheduled):
                self._pending_scheduled.append(dict(task))
                logger.info("[定时任务] %s：当前有任务在运行，已排队等本轮结束", name)
            self._request_toast(f"定时任务 {name} 到点，当前有任务在运行，结束后自动执行", "#b66f1f")
            return
        apps_json = json.dumps(apps, ensure_ascii=False)
        # 邮件/关机跟随"完成后操作"全局偏好（定时跑完自动关机的常见用法）
        email_on_finish, shutdown_on_finish = False, False
        try:
            prefs = json.loads(self.loadPostRunPrefs() or "{}")
            # 任务级覆盖：Qoder 10:01 等补跑任务可只跑不重复发邮件；
            # 关机仍跟随全局意图，避免补跑后不关机。
            email_on_finish = bool(task.get("email_on_finish", prefs.get("email")))
            shutdown_on_finish = bool(task.get("shutdown_on_finish", prefs.get("shutdown")))
        except Exception as exc:
            logger.debug("[Bridge] 读取定时任务偏好失败: %s", exc)
        # 仅补跑模式：到点后交给 run_task_batch 按“今日脚本任务已完成”逐游戏跳过；
        # 普通模式保持旧行为（force_rerun=True，用户手动改过配置也强制重跑）。
        self.startAutomation(
            apps_json, shutdown_on_finish, email_on_finish, force_rerun=not skip_if_done
        )
        suffix = "，已完成的游戏会跳过" if skip_if_done else ""
        self._request_toast(
            f"定时任务 {name} 已启动（每天 {task.get('time')}）{suffix}", "#2f7d4a"
        )

    def _prefetch_update_calendar(self):
        """GUI 启动时后台预热公告日历，避免首次维护检查阻塞任务线程。"""
        try:
            from ...services.game_update_calendar import refresh_all
            refresh_all()
        except Exception:
            logger.debug("[更新日历] 后台预取失败", exc_info=True)

    def _load_update_retries(self) -> List[Dict]:
        """读队列快照；路径用本模块的 ``UPDATE_RETRY_FILE``（套件会 patch 它）。

        读写实现统一在 ``services/update_retry_queue``（与 WebUI / CLI 共用），
        这里不再自带一份 JSON 解析/原子写。
        """
        return load_retry_entries(path=UPDATE_RETRY_FILE)

    def _save_update_retries(self, items: List[Dict]) -> None:
        """原子写队列（实现见 ``services/update_retry_queue.save_entries``）。"""
        save_retry_entries(items, path=UPDATE_RETRY_FILE)

    def _retry_session_started_at(self) -> datetime:
        """本次 GUI 会话起点（按调用时刻读模块常量，套件可 patch 它）。"""
        return RETRY_SESSION_STARTED_AT

    def _fence_retry_session(self, items: List[Dict]) -> tuple:
        """丢掉上一次 GUI 会话遗留的补跑条目，返回 ``(保留条目, 丢弃条目列表)``。

        规则本体（时间比较 + fail-safe 口径）在
        ``services/update_retry_queue.split_stale_session_entries``，这里只负责
        记账：丢了哪几条要能在日志里查到，别让用户以为补跑凭空消失。

        **同一条丢弃只记一次**（2026-12-23）：本方法被 30 秒定时器链路上的多个
        调用点反复执行，而丢弃只在读路径上过滤、落盘由调用方决定；批次在跑 /
        用户停过时 ``_check_update_retries`` 一路早退，死条目整天留在文件里，
        于是同一行日志一天刷了 611 遍（崩铁 07:38→19:48）。计数与耗时没问题，
        但日志该一条就够——按「丢弃条目指纹」去重。
        """
        kept, dropped = _split_stale_session_entries(items, self._retry_session_started_at())
        if dropped:
            sig = tuple(
                f"{e.get('app_key') or '?'}@{e.get('created_at') or '?'}" for e in dropped
            )
            if getattr(self, "_fence_logged_sig", None) != sig:
                logger.info(
                    "[更新补跑] 放弃 %d 条上次会话遗留的补跑（补跑不跨 GUI 会话/开关机复活）: %s",
                    len(dropped),
                    ", ".join(str(e.get("app_key") or "?") for e in dropped),
                )
                self._fence_logged_sig = sig
        return kept, dropped

    @staticmethod
    def _parse_retry_dt(value) -> Optional[datetime]:
        """条目时间串 → 带时区 datetime（实现见 services/update_retry_queue）。"""
        return _parse_queue_dt(value)

    def _retry_scheduled_date(self, entry: Dict) -> str:
        """条目「该在哪天执行」：以 due_at 的日期为准，兼容只有 date 的旧条目。

        历史 bug（11-10/11-11 连续两天）：``date`` 存的是**创建当天**，而
        ``due_at`` 常指向公告开服的**次日**。旧代码一律拿 ``date == today``
        过滤，于是跨日条目在创建当天被当成"今天还有补跑没执行"，把日报邮件
        和自动关机无限推迟；到了真正该执行的那天，又因日期不匹配永远不触发。
        规则本体在 ``services/update_retry_queue.retry_scheduled_date``。
        """
        return _queue_scheduled_date(entry)

    def _pending_update_retries(self, now: Optional[datetime] = None) -> List[Dict]:
        now = now or datetime.now(CN_TZ)
        today = now.strftime("%Y-%m-%d")
        with self._update_retry_lock:
            items = self._load_update_retries()
            # 会话围栏：上一次 GUI 会话（含上一次开机）排下的补跑不算数。
            # 2026-12-23：丢弃必须就地落盘，不能只在这里过滤——落盘那一路
            # （_check_update_retries）前面有 paused / running / 启动宽限三个
            # 早退，批次一跑就是几小时，死条目会整天躺在文件里刷日志。
            items, _dropped = self._fence_retry_session(items)
            if _dropped:
                self._save_update_retries(items)
        out: List[Dict] = []
        for e in items:
            if self._retry_scheduled_date(e) != today:
                continue
            attempt = int(e.get("attempt") or 0)
            max_attempts = int(e.get("max_attempts") or 3)
            if attempt >= max_attempts:
                continue
            due = self._parse_retry_dt(e.get("due_at"))
            if due is None:
                continue
            out.append(e)
        out.sort(key=lambda e: str(e.get("due_at") or ""))
        return out

    def _has_pending_update_retry(self, app_key: str) -> bool:
        return any(str(e.get("app_key") or "") == str(app_key) for e in self._pending_update_retries())

    def _split_maintenance_targets(self, target_apps: List[tuple]) -> tuple:
        """开批前预检：维护中的游戏从本批剔除，并按公告开服时间排队补跑。

        规则在 ``services/automation_batch.py``，这里只注入宿主 IO：
        维护状态用本模块的全局引用（套件会 patch 它），排队写更新补跑队列。
        返回 (runnable, deferred)；预检异常时按正常启动处理，避免公告接口
        故障把整批游戏误判成维护中。
        """
        from ...services.automation_batch import split_maintenance_targets

        schedule_retry = None
        if hasattr(self, "_schedule_update_retry"):
            def schedule_retry(app_key, script_choice, info):
                self._schedule_update_retry(
                    app_key, script_choice, info, source="preflight"
                )

        result = split_maintenance_targets(
            target_apps,
            schedule_retry=schedule_retry,
            maintenance_state=get_maintenance_state,
            log=logger,
        )
        return result.runnable, result.deferred

    def _fallback_update_open(self, app_key: str, now: datetime) -> Optional[datetime]:
        """无公告时按常规维护窗口给出兜底开服时间（窗口来自游戏档案）。"""
        from ...games import get_profile

        profile = get_profile(app_key)
        window = profile.update_window if profile else ()
        if not window:
            return None
        start_s, end_s = window
        now_s = now.strftime("%H:%M")
        if not (start_s <= now_s <= end_s):
            return None
        h, m = map(int, end_s.split(":"))
        return now.replace(hour=h, minute=m, second=0, microsecond=0)

    def _schedule_update_retry(
        self,
        app_key: str,
        script_choice,
        info: Dict,
        source: str = "",
        now: Optional[datetime] = None,
    ) -> Optional[Dict]:
        """把因维护跳过的游戏排到公告开服时间 + 5 分钟。

        规则（due 计算、条目构造、复用/过期清理、原子写盘）全部在
        ``services/update_retry_queue``，WebUI / CLI 的开批前预检也注入同一份。
        这里只注入宿主 IO：队列路径用本模块的 ``UPDATE_RETRY_FILE``（套件会
        patch 这个模块级常量）、锁用实例锁（与 ``_check_update_retries`` 的
        读改写互斥）。返回实际写入的条目，拿不到开服时间时为 None。
        """
        return enqueue_maintenance_retry(
            app_key,
            script_choice,
            info,
            path=UPDATE_RETRY_FILE,
            now=now,
            source=source or "maintenance",
            lock=self._update_retry_lock,
            log=logger,
        )

    def _schedule_client_update_retry(
        self,
        app_key: str,
        script_choice,
        message: str,
        now: Optional[datetime] = None,
    ) -> None:
        """客户端自身下载更新导致跳过的补跑：按固定短延迟重排（无公告可查）。

        为什么不用公告开服时间：搭子/羊毛类客户端不在更新日历里，
        `get_update_info` 返回 None，走公告分支等于把排队整个丢掉。
        这里给固定延迟（`CLIENT_UPDATE_RETRY_DELAY_MIN`），多次尝试逐步拉长，
        给几百 MB 的下载留出时间；次日条目照旧按 due_at 的日期归日。
        """
        app_key = str(app_key or "")
        if not app_key:
            return
        now = now or datetime.now(CN_TZ)
        today = now.strftime("%Y-%m-%d")
        with self._update_retry_lock:
            # 会话围栏先行：上一次会话的条目不能被当成"本条已有条目"继续续命
            items, _fenced = self._fence_retry_session(self._load_update_retries())
            items = [e for e in items
                     if self._retry_scheduled_date(e) >= today]
            entry = next(
                (e for e in items
                 if str(e.get("app_key") or "") == app_key
                 and e.get("kind") == "client_update"),
                None,
            )
            attempt = int(entry.get("attempt") or 0) if entry else 0
            # 首次 20 分钟，之后每次翻倍（20/40/80min），封顶 2 小时：
            # 更新下载 773MB 实测约 10 分钟量级，20 分钟足够；翻倍是给
            # 慢速网络/安装重启留余量，又不至于把一天拖没。
            delay_min = min(
                CLIENT_UPDATE_RETRY_DELAY_MIN * (2 ** attempt),
                CLIENT_UPDATE_RETRY_DELAY_MAX_MIN,
            )
            due = now + timedelta(minutes=delay_min)
            due_day = due.astimezone(CN_TZ).strftime("%Y-%m-%d")
            if entry is None:
                entry = {
                    "app_key": app_key,
                    "script_choice": script_choice,
                    "kind": "client_update",
                    "date": due_day,
                    "attempt": 0,
                    "max_attempts": 3,
                    "created_at": now.isoformat(timespec="seconds"),
                }
                items.append(entry)
            entry.update({
                "script_choice": script_choice,
                "date": due_day,
                "due_at": due.isoformat(timespec="seconds"),
                "source": str(message or "客户端更新中")[:200],
                "last_seen_at": now.isoformat(timespec="seconds"),
            })
            self._save_update_retries(items)
        logger.info(
            "[更新补跑] %s 客户端更新中，已排队 %s 补跑（第 %d 次）",
            app_key, due.strftime("%H:%M"), int(entry.get("attempt") or 0) + 1,
        )

    def _remove_update_retry(self, app_key: str, reason: str = "") -> None:
        app_key = str(app_key or "")
        if not app_key:
            return
        with self._update_retry_lock:
            items = self._load_update_retries()
            # 补跑已完成/终止：该 app 的排队全部清掉（含跨日、旧格式残留），
            # 不再按日期挑，避免"删了今天的、明天的死条目还挂着挡收尾"。
            new_items = [e for e in items if str(e.get("app_key") or "") != app_key]
            if len(new_items) != len(items):
                self._save_update_retries(new_items)
                if reason:
                    logger.info("[更新补跑] %s 移除队列：%s", app_key, reason)

    def _handle_update_retry_result(self, result, now: Optional[datetime] = None) -> None:
        """根任务结果更新补跑队列：成功移除，维护跳过/失败按公告重排。

        两类「更新跳过」要分开排队（2026-12-07 #694）：

        - 游戏维护（`GAME_UPDATING_SKIP`）：有官方公告开服时间，排到开服 +5min；
        - 客户端自身下载更新（`CLIENT_UPDATING_SKIP`）：没有任何公告可查
          （搭子这类桌面客户端不在更新日历里），按固定短延迟重排——更新
          动辄几百 MB，20 分钟后一般已下完并提示重启，此时补跑才有意义。
          绝不能去问 `get_update_info`：它查不到会直接 return，等于排队丢失。
        """
        try:
            app_key = str(getattr(result, "app_key", "") or "")
            if not app_key:
                return
            state = str(getattr(result, "state", "") or "")
            message = str(getattr(result, "message", "") or "")
            success = bool(getattr(result, "success", False)) or state in ("success", "already")
            now = now or datetime.now(CN_TZ)
            today = now.strftime("%Y-%m-%d")
            # 客户端更新跳过要看 message 而不是 state：WoolFlow 是聚合任务，
            # 「MINIMAX ✅ DUMATE ⏭ 客户端更新中」这种混合批次整体记 success，
            # 但被跳过的那一项仍需要补跑（否则当天的签到就永远丢了）。
            client_updating = CLIENT_UPDATING_SKIP in message
            update_skip = state == "skipped" and any(k in message for k in ("更新", "维护"))
            with self._update_retry_lock:
                items = self._load_update_retries()
            entry = next(
                (e for e in items
                 if str(e.get("app_key") or "") == app_key
                 and self._retry_scheduled_date(e) == today),
                None,
            )
            if client_updating:
                attempt = int(entry.get("attempt") or 0) if entry else 0
                max_attempts = int(entry.get("max_attempts") or 3) if entry else 3
                if attempt < max_attempts:
                    self._schedule_client_update_retry(
                        app_key, getattr(result, "script_choice", None), message, now=now,
                    )
                else:
                    self._remove_update_retry(app_key, f"客户端更新补跑次数用尽（{attempt}）")
                return
            if success or (state == "skipped" and not update_skip):
                if entry is not None:
                    self._remove_update_retry(app_key, "已完成/无需补跑")
                return
            if state not in ("failed", "skipped"):
                return
            info = get_update_info(app_key, now=now)
            open_dt = info.get("open_at_dt") if info else None
            # 没有公告（接口失败/公告未发布）→ 当前若在常规维护窗口内，
            # 用窗口结束时间兜底；有精确公告时一律以公告时间为准。
            if open_dt is None:
                fallback_open = self._fallback_update_open(app_key, now)
                if fallback_open is not None:
                    info = {
                        "version": (info or {}).get("version") or "",
                        "title": (info or {}).get("title") or "维护窗口兜底",
                        "open_at_dt": fallback_open,
                        "open_at": fallback_open.isoformat(timespec="seconds"),
                    }
                    open_dt = fallback_open
            if not info or open_dt is None:
                if entry is not None:
                    self._remove_update_retry(app_key, "无法获取公告开服时间")
                return
            open_at = info["open_at_dt"]
            attempt = int(entry.get("attempt") or 0) if entry else 0
            max_attempts = int(entry.get("max_attempts") or 3) if entry else 3
            # 首次维护跳过 → 按开服时间排队；补跑失败 → 再给几次机会（最多 3 次）
            retryable = update_skip or (state == "failed" and entry is not None)
            if not retryable and now < open_at + timedelta(minutes=OPEN_BUFFER_MIN):
                retryable = True
            if retryable and attempt < max_attempts:
                self._schedule_update_retry(
                    app_key, getattr(result, "script_choice", None), info,
                    source=message or state, now=now,
                )
                return
            self._remove_update_retry(app_key, f"重试结束（{state}）")
        except Exception:
            logger.warning("[更新补跑] 处理任务结果失败", exc_info=True)

    def _check_update_retries(self, now: Optional[datetime] = None) -> None:
        """每 30s 由定时器调用：到点的更新补跑启动一批。

        ``now`` 可注入，便于跨日回归测试（定时器调用时不传）。
        """
        if getattr(self, "_auto_run_paused", False):
            return
        if self._is_running:
            return
        # 启动宽限：刚打开程序先别抢跑补跑，用户此刻点的批次优先
        if time.monotonic() - _BOOT_MONOTONIC < UPDATE_RETRY_STARTUP_GRACE_SEC:
            return
        now = now or datetime.now(CN_TZ)
        today = now.strftime("%Y-%m-%d")
        with self._update_retry_lock:
            items = self._load_update_retries()
            total_before = len(items)
            # 会话围栏（2026-12-17）：上一次 GUI 会话 / 上一次开机留下的补跑
            # 一律不兑现——补跑只在创建它的那个会话里活着。
            items, fenced = self._fence_retry_session(items)
            # 应执行日已过的残留直接丢弃，不再挂在文件里
            fresh = [e for e in items if self._retry_scheduled_date(e) >= today]
            changed = fenced or len(fresh) != len(items)
            if changed:
                # 计数按「进来多少条、还剩多少条」算：围栏已从 items 里摘掉丢弃
                # 条目，再拿 len(items) 相减会算出「清理 0 条」，误导现场排查
                removed = total_before - len(fresh)
                if removed:
                    logger.info("[更新补跑] 清理 %d 条过期/跨会话队列", removed)
                items = fresh
            due = []
            for e in items:
                if self._retry_scheduled_date(e) != today:
                    continue
                attempt = int(e.get("attempt") or 0)
                max_attempts = int(e.get("max_attempts") or 3)
                if attempt >= max_attempts:
                    continue
                due_at = self._parse_retry_dt(e.get("due_at"))
                if due_at is not None and due_at <= now:
                    due.append(e)
            if not due:
                if changed:
                    self._save_update_retries(items)
                return
            apps = []
            seen = set()
            for e in due:
                e["attempt"] = int(e.get("attempt") or 0) + 1
                e["last_fired_at"] = now.isoformat(timespec="seconds")
                app_key = str(e.get("app_key") or "")
                if app_key and app_key not in seen:
                    seen.add(app_key)
                    apps.append({"app_key": app_key, "script_choice": e.get("script_choice")})
            self._save_update_retries(items)
        if not apps:
            return
        try:
            prefs = json.loads(self.loadPostRunPrefs() or "{}")
        except Exception:
            prefs = {}
        logger.info("[更新补跑] 到点执行: %s", ", ".join(a["app_key"] for a in apps))
        self.startAutomation(
            json.dumps(apps, ensure_ascii=False),
            bool(prefs.get("shutdown")),
            bool(prefs.get("email")),
            force_rerun=False,
        )

    @Slot(bool, bool)
    def savePostRunPrefs(self, email_on_finish: bool, shutdown_on_finish: bool):
        """保存"完成后操作"偏好到 app_config.json（锁内原子读改写）。"""
        try:
            from ...settings import manager as cfg_manager

            def _apply(root_cfg) -> None:
                root_cfg["post_run"] = {
                    "email_on_finish": bool(email_on_finish),
                    "shutdown_on_finish": bool(shutdown_on_finish),
                }
            cfg_manager.update_config(_apply)
        except Exception as exc:
            logger.warning("[Bridge] 保存完成后操作偏好失败: %s", exc)
