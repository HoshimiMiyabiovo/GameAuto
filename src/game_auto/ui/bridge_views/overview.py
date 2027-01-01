"""总览仪表盘视图（OverviewViewMixin）：本地只读聚合、单项/未完成运行与一键签到。

设计约束：
- `loadOverviewSnapshot()` 只读本地 DB / 缓存 / 配置，严禁触发任何网络请求
  （维护状态必须传 `refresh_if_stale=False`；脚本版本只读缓存文件或内存快照）。
- 仅向下依赖 `services/`、`games`、`settings`、`runtime/`，避免导入环。
- 后台运行统一复用 `self._run_lock` + `self._run_generation` 持有者校验。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Slot

from .common import TONE_DANGER, TONE_RUNNING, TONE_SUCCESS, logger


def _extract_progress_text(record: Any) -> str:
    """从 GameDailyRecord 关键任务里提取 X/Y 进度文字。"""
    from ...services.daily_progress_tracker import KEY_PROGRESS_TASKS

    names = KEY_PROGRESS_TASKS.get(record.game_key) or ()
    tasks = getattr(record, "tasks", None) or []
    for want in names:
        for task in tasks:
            if (getattr(task, "task_name", "") or getattr(task, "task_key", "")) != want:
                continue
            extra = getattr(task, "extra", None)
            if not isinstance(extra, dict) or extra.get("stale"):
                continue
            cur = extra.get("current")
            total = extra.get("total")
            if cur is not None and total:
                return f"{cur}/{total}"
    return ""


def _state_label(state: str) -> str:
    return {
        "completed": "今日已完成",
        "failed": "上次失败",
        "pending": "待执行",
        "unknown": "未刷新",
    }.get(state, "待执行")


def _compute_next_schedule(tasks: List[Dict[str, Any]], now_dt: datetime) -> Dict[str, Any]:
    """计算最近一次即将触发的启用定时任务。"""
    enabled = [t for t in tasks if isinstance(t, dict) and t.get("enabled")]
    now_hm = now_dt.strftime("%H:%M")
    candidates = []
    for task in enabled:
        t_str = str(task.get("time") or "").strip()
        if len(t_str) != 5 or t_str[2] != ":":
            continue
        is_today = t_str >= now_hm and task.get("last_fired_date") != now_dt.strftime("%Y-%m-%d")
        sort_key = (0 if is_today else 1, t_str)
        day_label = "今天" if is_today else "明天"
        raw_name = str(task.get("name") or "").strip()
        clean_name = raw_name.split("@")[0].strip() if "@" in raw_name else raw_name
        candidates.append((sort_key, f"{day_label} {t_str}", clean_name or f"定时 {t_str}"))
    if not candidates:
        return {
            "next_label": "未安排",
            "next_name": "还没有启用中的定时运行",
            "enabled_count": len(enabled),
        }
    candidates.sort(key=lambda x: x[0])
    _, label, name = candidates[0]
    return {
        "next_label": label,
        "next_name": name,
        "enabled_count": len(enabled),
    }


def _seed_failure_fields(app_key: str, date_key: str) -> Dict[str, Any]:
    """今日历史里的失败项：补一句人话原因 + 当轮失败截图（读 flow_failures，失败静默）。

    和实时运行（bridge_views/automation.py `_failure_digest_fields`）共用
    services/failure_digest：重启后卡片种子里同样能直接看到「WHY + 看截图」。
    """
    try:
        start_ts = datetime.strptime(str(date_key or ""), "%Y-%m-%d").timestamp()
        from ...services.failure_digest import build_failure_digest

        digest = build_failure_digest(app_key, since_ts=start_ts, until_ts=start_ts + 86399.0)
        out: Dict[str, Any] = {}
        if digest.get("reason"):
            out["reason"] = digest["reason"]
        if digest.get("shots"):
            out["shots"] = digest["shots"]
        return out
    except Exception as exc:
        logger.debug("[Overview] 生成今日失败摘要失败(%s): %s", app_key, exc)
        return {}


def _seed_last_run_from_today(today_games: Any, date_key: str) -> Optional[Dict[str, Any]]:
    """当会话尚无运行记录时，用今日 daily_progress 里的 script_ 行构造初始摘要。"""
    records = list(today_games.values()) if isinstance(today_games, dict) else list(today_games or [])
    items = []
    for record in records:
        tasks = getattr(record, "tasks", None) or []
        script_tasks = [t for t in tasks if str(getattr(t, "task_key", "")).startswith("script_")]
        if not script_tasks:
            continue
        latest = script_tasks[-1]
        st = getattr(latest, "status", "")
        if st in ("success", "already"):
            ui_state = "已完成"
        elif st == "failed":
            ui_state = "失败"
        elif st == "skipped":
            ui_state = "已跳过"
        else:
            ui_state = "待执行"
        item = {
            "app_key": record.game_key,
            "display_name": record.game_name or record.game_key,
            "state": ui_state,
            "elapsed_sec": 0,
        }
        if ui_state == "失败":
            item.update(_seed_failure_fields(record.game_key, date_key))
        items.append(item)
    if not items:
        return None
    has_fail = any(it["state"] == "失败" for it in items)
    return {
        "started_at": date_key,
        "finished_at": "",
        "trigger": "今日历史记录",
        "status": "partial" if has_fail else "success",
        "items": items,
    }


class OverviewViewMixin:
    """总览仪表盘数据聚合与快捷运行槽。"""

    def _collect_today_daily_summary(
        self, app_order: List[str], saved_prefs: Dict[str, Dict[str, Any]]
    ):
        from ...games import get_profile
        from ...services.daily_progress_tracker import get_tracker
        from ...settings.paths import WORKFLOW_DB_PATH

        tracker = get_tracker(WORKFLOW_DB_PATH)
        snapshot = tracker.load_today()
        raw_games = snapshot.games or []
        today_games = raw_games if isinstance(raw_games, dict) else {
            g.game_key: g for g in raw_games if getattr(g, "game_key", "")
        }

        app_states: Dict[str, Dict[str, str]] = {}
        enabled_games = 0
        completed = 0
        failed = 0
        pending = 0

        for app_key in app_order:
            pref = saved_prefs.get(app_key) or {}
            is_enabled = bool(pref.get("enabled", False))
            profile = get_profile(app_key)
            game_key = profile.game_key if profile else ""
            record = today_games.get(game_key) if game_key else None

            if record is not None:
                st = record.completion_state()
                prog_text = _extract_progress_text(record)
            else:
                st = "not_started"
                prog_text = ""

            app_states[app_key] = {
                "state": st,
                "label": _state_label(st) if st != "not_started" else "待执行",
                "progress_text": prog_text,
            }

            if profile is not None and is_enabled:
                enabled_games += 1
                if st == "completed":
                    completed += 1
                elif st == "failed":
                    failed += 1
                else:
                    pending += 1

        summary = {
            "date_key": snapshot.date_key,
            "enabled_games": enabled_games,
            "completed": completed,
            "failed": failed,
            "pending": pending,
            "app_states": app_states,
        }
        return summary, today_games, snapshot.date_key

    def _collect_maintenance_summary(self, app_order: List[str], now_dt: datetime) -> Dict[str, Any]:
        from ...services.game_update_calendar import OPEN_BUFFER_MIN, get_update_info

        by_app: Dict[str, Dict[str, Any]] = {}
        for app_key in app_order:
            try:
                # 严禁联网：必须传 refresh_if_stale=False
                info = get_update_info(app_key, now=now_dt, refresh_if_stale=False)
            except Exception as exc:
                logger.debug("[Overview] 读取维护缓存失败(%s): %s", app_key, exc)
                continue
            if not info:
                continue
            start_dt = info.get("maintenance_start_dt")
            open_dt = info.get("open_at_dt")
            if not start_dt or not open_dt:
                continue
            open_buffered = open_dt + timedelta(minutes=OPEN_BUFFER_MIN)
            if start_dt <= now_dt < open_buffered:
                by_app[app_key] = {
                    "in_maintenance": True,
                    "open_at": open_dt.strftime("%H:%M"),
                }

        pending_retries: List[Dict[str, Any]] = []
        if hasattr(self, "_pending_update_retries"):
            try:
                for entry in self._pending_update_retries():
                    if isinstance(entry, dict):
                        pending_retries.append({
                            "app_key": str(entry.get("app_key") or ""),
                            "due_at": str(entry.get("due_at") or ""),
                            "reason": str(entry.get("reason") or ""),
                        })
            except Exception as exc:
                logger.debug("[Overview] 读取待补跑队列失败: %s", exc)

        return {"by_app": by_app, "pending_retries": pending_retries}

    def _collect_periodic_summary(self) -> Dict[str, Any]:
        total = 0
        done = 0
        attention = 0
        pending_by_game: Dict[str, List[str]] = {}

        try:
            flows = json.loads(self.getPeriodicFlows() or "[]")
        except Exception as exc:
            logger.debug("[Overview] 解析周期流程摘要失败: %s", exc)
            flows = []
        for row in flows if isinstance(flows, list) else []:
            if not row.get("enabled"):
                continue
            total += 1
            kind = row.get("status_kind")
            if kind == "ok":
                done += 1
            elif kind == "warn":
                attention += 1
                game_name = str(row.get("game") or "").strip()
                if game_name:
                    pending_by_game.setdefault(game_name, []).append(str(row.get("label") or ""))

        try:
            ext_items = json.loads(self.getExternalPeriodicStatus() or "[]")
        except Exception as exc:
            logger.debug("[Overview] 解析外部周期监控摘要失败: %s", exc)
            ext_items = []
        for row in ext_items if isinstance(ext_items, list) else []:
            total += 1
            kind = row.get("status_kind")
            if kind == "ok":
                done += 1
            elif kind == "warn":
                attention += 1

        return {
            "total": total,
            "done": done,
            "attention": attention,
            "pending_by_game": pending_by_game,
        }

    def _count_cached_script_updates(self) -> int:
        """只读内存快照或本地缓存，严禁联网检查更新。"""
        raw = str(getattr(self, "_script_versions_json", "") or "")
        if raw and raw != "[]":
            try:
                rows = json.loads(raw)
                if isinstance(rows, list):
                    return sum(1 for r in rows if isinstance(r, dict) and r.get("has_update"))
            except json.JSONDecodeError:
                logger.debug("[Overview] 解析内存脚本版本快照失败")
        try:
            from ...services.script_version_check import CACHE_FILE

            if CACHE_FILE.is_file():
                data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
                repos = data.get("repos") if isinstance(data, dict) else {}
                return sum(
                    1 for entry in (repos or {}).values()
                    if isinstance(entry, dict) and entry.get("has_update")
                )
        except Exception as exc:
            logger.debug("[Overview] 读取脚本版本缓存失败: %s", exc)
        return 0

    def _collect_health_checks(
        self, sched_enabled_count: int, pending_retry_count: int
    ) -> List[Dict[str, str]]:
        checks: List[Dict[str, str]] = []

        if not self._check_email_configured():
            checks.append({
                "id": "email_missing",
                "tone": "info",
                "title": "尚未配置邮件日报",
                "detail": "开启邮件推送后，每轮结束可自动发送进度与临期活动。",
                "action_label": "去配置",
                "action_type": "open_email_dialog",
                "target": "",
            })

        update_count = self._count_cached_script_updates()
        if update_count > 0:
            checks.append({
                "id": "script_updates",
                "tone": "warning",
                "title": f"{update_count} 个第三方脚本有新版本",
                "detail": "可在脚本管理页查看版本说明并一键更新。",
                "action_label": "去更新",
                "action_type": "switch_view",
                "target": "tool_manager",
            })

        try:
            setup_items = json.loads(self.getSetupItems() or "[]")
            missing_req = sum(
                1 for it in setup_items
                if isinstance(it, dict) and it.get("required") and not str(it.get("current_value") or "").strip()
            )
        except Exception as exc:
            logger.debug("[Overview] 统计缺失必配路径失败: %s", exc)
            missing_req = 0
        if missing_req > 0:
            checks.append({
                "id": "missing_paths",
                "tone": "warning",
                "title": f"有 {missing_req} 项必配路径尚未设置",
                "detail": "请前往路径配置补齐脚本或工程根目录。",
                "action_label": "去设置",
                "action_type": "switch_view",
                "target": "setup_wizard",
            })

        if sched_enabled_count == 0:
            checks.append({
                "id": "no_schedule",
                "tone": "info",
                "title": "没有启用中的定时计划",
                "detail": "可设置每天自动启动一条龙的时间。",
                "action_label": "去添加",
                "action_type": "open_schedule_modal",
                "target": "",
            })

        if pending_retry_count > 0:
            checks.append({
                "id": "pending_retries",
                "tone": "warning",
                "title": f"有 {pending_retry_count} 项维护补跑等待中",
                "detail": "将在预计开服时间后自动补跑。",
                "action_label": "查看",
                "action_type": "switch_view",
                "target": "run_console",
            })

        return checks[:4]

    def _collect_wool_summary(self) -> Dict[str, int]:
        try:
            from ...runtime import wool_progress
            from ...runtime.background_template_runner import pending_wool_keys

            state = wool_progress.load_state()
            flows = state.get("flows") if isinstance(state, dict) else {}
            done_count = sum(
                1 for v in (flows or {}).values()
                if isinstance(v, dict) and v.get("status") in ("success", "already")
            )
            pending_count = len(pending_wool_keys())
            return {"pending_count": pending_count, "done_count": done_count}
        except Exception as exc:
            logger.debug("[Overview] 读取薅羊毛当日进度失败: %s", exc)
            return {"pending_count": 0, "done_count": 0}

    def _build_overview_snapshot(self) -> tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        from ...services.game_update_calendar import CN_TZ
        from ...settings import get_app_order

        now_dt = datetime.now(CN_TZ)
        app_order = list(get_app_order())
        try:
            saved_prefs = self._get_preference_db().get_all_app_launch_preferences()
        except Exception as exc:
            logger.warning("[Overview] 读取启动偏好失败: %s", exc)
            saved_prefs = {}

        today_daily, today_games, date_key = self._collect_today_daily_summary(app_order, saved_prefs)
        maintenance = self._collect_maintenance_summary(app_order, now_dt)
        periodic = self._collect_periodic_summary()
        try:
            sched_tasks = self._load_scheduled_tasks()
        except Exception as exc:
            logger.debug("[Overview] 读取定时任务失败: %s", exc)
            sched_tasks = []
        schedule = _compute_next_schedule(sched_tasks, now_dt)
        schedule["pending_retry_count"] = len(maintenance["pending_retries"])
        checks = self._collect_health_checks(
            schedule["enabled_count"], schedule["pending_retry_count"]
        )
        wool = self._collect_wool_summary()

        seed_last_run = None
        if str(getattr(self, "_last_run_summary_json", "{}") or "{}") in ("", "{}"):
            seed_last_run = _seed_last_run_from_today(today_games, date_key)

        snapshot = {
            "updated_at": now_dt.strftime("%H:%M"),
            "today_daily": today_daily,
            "maintenance": maintenance,
            "periodic": periodic,
            "schedule": schedule,
            "checks": checks,
            "wool": wool,
        }
        return snapshot, seed_last_run

    @Slot()
    def loadOverviewSnapshot(self):
        """异步汇总总览仪表盘所需的本地数据（不发任何网络请求）。"""
        def _worker():
            try:
                snapshot, seed_last_run = self._build_overview_snapshot()
                self.emit_event("overview_snapshot", data=snapshot)
                if seed_last_run is not None:
                    self.emit_event("last_run_summary", data=seed_last_run)
            except Exception as exc:
                logger.warning("[Overview] 汇总总览数据失败: %s", exc, exc_info=True)

        threading.Thread(target=_worker, daemon=True).start()

    @Slot(str, str, bool)
    def runSingleApp(self, app_key: str, script_choice: str = "", force_rerun: bool = False):
        """单跑指定应用或虚拟任务（复用队列与安全护栏，不触发附带周期流程与跨游戏收尾补跑）。"""
        key = str(app_key or "").strip()
        if not key:
            self._request_toast("未指定要运行的应用", "#b66f1f")
            return
        payload = [{"app_key": key, "script_choice": str(script_choice or "")}]
        self._start_automation_impl(
            json.dumps(payload, ensure_ascii=False),
            shutdown_on_finish=False,
            email_on_finish=False,
            force_rerun=bool(force_rerun),
            single_run=True,
        )

    @Slot(bool, bool)
    def runPendingApps(self, email_on_finish: bool = False, shutdown_on_finish: bool = False):
        """运行全部已启用项，自动跳过今日已完成任务（force_rerun=False）。"""
        try:
            apps = json.loads(getattr(self, "_app_list_json", "[]") or "[]")
        except json.JSONDecodeError:
            apps = []
        targets = [
            {"app_key": a["app_key"], "script_choice": a.get("script_choice") or ""}
            for a in apps
            if isinstance(a, dict) and a.get("enabled") and a.get("app_key")
        ]
        if not targets:
            self._request_toast("没有已启用的任务可补跑", "#b66f1f")
            return
        self.startAutomation(
            json.dumps(targets, ensure_ascii=False),
            bool(shutdown_on_finish),
            bool(email_on_finish),
            False,
        )

    @Slot()
    def runAllStartupSign(self):
        """一键执行启动前全部签到（米游社 / 库街区 / 塔吉多 / 森空岛）。"""
        with self._run_lock:
            if self._is_running:
                self.emit_event("toast", message="有任务正在运行，请先等待完成", color="#b66f1f")
                return
            self._is_running = True
            self._run_generation += 1
            sign_gen = self._run_generation
        self.isRunningChanged.emit(True)
        threading.Thread(target=self._run_all_sign_backend, args=(sign_gen,), daemon=True).start()

    def _run_all_sign_backend(self, sign_gen: int):
        try:
            from ...services.startup_sign_runner import run_startup_sign_tasks
            from ...settings import get_app_order

            self.emit_event("status", title="正在运行", body="正在执行全部社区签到…", tone=TONE_RUNNING)
            lines = run_startup_sign_tasks(get_app_order())
            for line in lines:
                self.emit_event("log", message=line)
            summary = f"已完成签到检查（{len(lines)} 条结果）" if lines else "没有可执行的签到项（请检查凭据与开关）"
            self.emit_event("status", title="运行结束", body=summary, tone=TONE_SUCCESS)
            self.emit_event("toast", message=summary, color="#2f7d4a" if lines else "#b66f1f")
            self.loadDailyProgress()
            self.loadOverviewSnapshot()
        except Exception as exc:
            logger.error("[Overview] 一键全部签到失败: %s", exc, exc_info=True)
            self.emit_event("status", title="运行失败", body=str(exc), tone=TONE_DANGER)
            self.emit_event("toast", message=f"签到失败: {exc}", color="#b04b44")
        finally:
            with self._run_lock:
                is_owner = self._run_generation == sign_gen
                if is_owner:
                    self._is_running = False
            if is_owner:
                self.isRunningChanged.emit(False)
