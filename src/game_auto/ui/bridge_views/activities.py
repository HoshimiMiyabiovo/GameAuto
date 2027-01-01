"""活动提醒视图的后台逻辑：抓取/缓存/强提醒。

数据来源与限速约定见 services/game_activities.py 模块头注释。
本 mixin 负责：
1. loadGameActivities：切到活动页时先把缓存（含 key/过滤/忽略标记）灌给 QML；
2. refreshGameActivities：用户点刷新 / 启动自动刷新入口，后台线程抓全量；
3. 启动 1s 缓存预热 + 20s 静默补抓 + 强提醒弹窗/侧栏角标/首页横幅状态同步
   （支持单条忽略、今日已阅、天数阈值与社区征集帖过滤）。
"""

import json
import threading
from datetime import datetime
from typing import Optional

from PySide6.QtCore import Slot

from ...services.game_activities import (
    CACHE_FRESH_HOURS,
    COOLDOWN_UNTIL_KEY,
    MIYOUSHO_GAME_FRESH_HOURS,
    build_activity_reminder_payload,
    clear_ignored_activities,
    enrich_activities_doc,
    fetch_all,
    ignore_activity,
    load_cache,
    miyousho_in_cooldown,
    set_reminder_preferences,
    snooze_reminder_today,
    unignore_activity,
)
from .common import logger

# 异环活动日历的海报 OCR 优先用 runtime 的 PP-OCRv6（CUDA）。services 层不能反向
# import runtime（分层守卫），由这里——活动刷新的唯一调用方——把 runtime 引擎提供者
# 注入给 services.nte_calendar：先复用流程判定已建的单例，没有再自建 v6。
from ...services import nte_calendar as _nte_calendar


def _provide_nte_calendar_v6_engine(engine_logger):
    engine = None
    try:
        from ...runtime import ocr_click_tester

        getter = getattr(ocr_click_tester, "_get_onnxocr_engine", None)
        if callable(getter):
            engine = getter(engine_logger)
    except Exception:  # noqa: BLE001 - 复用单例失败就自建，v6 引擎加载失败最终退 CPU
        engine = None
    if engine is not None:
        return engine
    from ...runtime.onnxocr_precision import build_onnxocr_engine

    return build_onnxocr_engine("v6", logger=engine_logger)


_nte_calendar.register_v6_provider(_provide_nte_calendar_v6_engine)

# 自动刷新延迟：启动 20s 后跑（错开首屏渲染与网络预检）
AUTO_REFRESH_DELAY_MS = 20_000


def _source_needs_retry(value) -> bool:
    """某个游戏的 sources 标记是否值得再抓一轮。

    ok=成功；`risk-controlled:` 与「米游社风控熔断」是 IP 级已知状态，要等
    冷却而不是重试——把它当脏就是自持循环（2026-12-24 复盘：每天开机必撞）；
    其余 `failed:` 才算真失败，才值得重抓。
    """
    text = str(value or "")
    if text.startswith("ok"):
        return False
    return not (text.startswith("risk-controlled") or "风控熔断" in text)


class ActivitiesViewMixin:
    """活动提醒页（ActivitiesView.qml）与全局强提醒的 bridge 实现。"""

    def _set_game_activities(self, doc: dict):
        """把缓存文档补全 key/过滤/忽略元数据后推给 QML（Qt 信号跨线程自动排队）。"""
        enriched = enrich_activities_doc(doc or {})
        self._game_activities_json = json.dumps(enriched, ensure_ascii=False)
        sig = getattr(self, "gameActivitiesChanged", None)
        if sig is not None:
            sig.emit(self._game_activities_json)

    def _apply_activity_reminder_payload(
        self,
        doc: Optional[dict] = None,
        allow_popup: bool = False,
        force_popup: bool = False,
        sync_prompted: bool = False,
        now: Optional[datetime] = None,
    ) -> dict:
        """计算临期活动提醒载荷，刷新角标/横幅属性，并在满足条件时弹出强提醒。"""
        src_doc = doc if doc is not None else load_cache()
        payload = build_activity_reminder_payload(src_doc, now=now)
        payload_json = json.dumps(payload, ensure_ascii=False)
        self._activity_reminder_json = payload_json
        self._activity_alert_count = int(payload.get("total_alert_count") or 0)
        self._activity_urgent_count = int(payload.get("urgent_count") or 0)
        self._activity_soon_count = int(payload.get("soon_count") or 0)
        sig_changed = getattr(self, "activityReminderChanged", None)
        if sig_changed is not None:
            sig_changed.emit(payload_json)

        sig = str(payload.get("popup_sig") or "")
        prev_sig = getattr(self, "_activity_prompted_sig", None)
        if sync_prompted and prev_sig is not None:
            # 用户主动处理条目或调整条件后同步当前会话基线，避免下轮静默刷新重复弹窗
            self._activity_prompted_sig = sig

        modal_sig = getattr(self, "activityReminderModalRequested", None)
        if force_popup:
            if payload.get("total_alert_count", 0) > 0:
                self._activity_prompted_sig = sig
                if modal_sig is not None:
                    modal_sig.emit(payload_json)
            elif hasattr(self, "_request_toast"):
                self._request_toast("当前提醒窗口内没有待处理活动", "#2563eb")
        elif allow_popup and payload.get("should_popup"):
            cur_view = str(getattr(self, "_current_view", "") or "")
            if cur_view not in ("activities", "setup_wizard") and sig and sig != prev_sig:
                self._activity_prompted_sig = sig
                logger.info(
                    "[Bridge] 触发活动强提醒弹窗：%d 项临期（24h内 %d 项，%d天内 %d 项）",
                    payload["total_alert_count"],
                    payload["urgent_count"],
                    payload["remind_days"],
                    payload["soon_count"],
                )
                if modal_sig is not None:
                    modal_sig.emit(payload_json)
        return payload

    def _sync_activity_views(self, doc: Optional[dict] = None, sync_prompted: bool = True):
        """活动忽略/配置变更后同步刷新活动页与全局提醒摘要。"""
        cur_doc = doc if doc is not None else (load_cache() or {})
        self._set_game_activities(cur_doc)
        self._apply_activity_reminder_payload(
            doc=cur_doc,
            allow_popup=False,
            sync_prompted=sync_prompted,
        )

    # ── QML 入口 ─────────────────────────────────────────────────

    @Slot()
    def loadGameActivities(self):
        """进页面：有缓存立即回显；无缓存/过期则顺带触发后台刷新。"""
        doc = load_cache()
        if doc:
            self._set_game_activities(doc)
            self._apply_activity_reminder_payload(doc=doc, allow_popup=False)
        else:
            self.refreshGameActivities()

    @Slot()
    def refreshGameActivities(self):
        """智能补抓（跳过近期已成功源，优先补抓失败/最久源；重入直接忽略）。"""
        self._start_activities_refresh(manual=True)

    @Slot()
    def loadActivityReminder(self):
        """刷新临期活动角标与首页提醒条（不强制弹窗）。"""
        self._apply_activity_reminder_payload(allow_popup=False)

    @Slot()
    def openActivityReminderModal(self):
        """由用户主动打开活动强提醒弹窗（如点首页提醒条的「弹窗查看」）。"""
        self._apply_activity_reminder_payload(force_popup=True)

    @Slot()
    def snoozeActivityReminderToday(self):
        """弹窗点「今日已阅」：当天不再自动弹当前这批（次日或进 24h 紧急期再弹）。"""
        doc = load_cache() or {}
        snooze_reminder_today(doc=doc)
        self._apply_activity_reminder_payload(
            doc=doc, allow_popup=False, sync_prompted=True
        )
        logger.info("[Bridge] 活动强提醒已标记「今日已阅」")

    @Slot(str)
    def ignoreActivity(self, key: str):
        """单条活动标为「已处理/忽略」，不再出现在提醒与角标中。"""
        doc = load_cache() or {}
        ignore_activity(key, doc=doc)
        self._sync_activity_views(doc=doc, sync_prompted=True)
        logger.info("[Bridge] 已忽略活动提醒 key=%s", key)

    @Slot(str)
    def unignoreActivity(self, key: str):
        """恢复单条被忽略的活动提醒。"""
        unignore_activity(key)
        self._sync_activity_views(sync_prompted=True)
        logger.info("[Bridge] 已恢复活动提醒 key=%s", key)

    @Slot()
    def clearIgnoredActivities(self):
        """恢复全部被忽略的活动。"""
        clear_ignored_activities()
        self._sync_activity_views(sync_prompted=True)
        logger.info("[Bridge] 已清空忽略的活动提醒")

    @Slot(int)
    def setActivityRemindDays(self, days: int):
        """设置活动提醒窗口天数（1~30 天，默认 3 天）。"""
        set_reminder_preferences(remind_days=days)
        self._sync_activity_views(sync_prompted=True)
        logger.info("[Bridge] 活动提醒窗口调整为 %s 天", days)

    @Slot(bool)
    def setActivityExcludeCommunity(self, exclude: bool):
        """设置是否过滤「【有奖活动】/征集/话题」类社区帖。"""
        set_reminder_preferences(exclude_community=bool(exclude))
        self._sync_activity_views(sync_prompted=True)
        logger.info("[Bridge] 社区征集帖过滤开关=%s", bool(exclude))

    @Slot(bool)
    def setActivityExcludeNoise(self, exclude: bool):
        """设置是否过滤礼包上架/米游币兑换/展示视频等非活动噪音帖。"""
        set_reminder_preferences(exclude_noise=bool(exclude))
        self._sync_activity_views(sync_prompted=True)
        logger.info("[Bridge] 非活动噪音帖过滤开关=%s", bool(exclude))

    @Slot(str)
    def ignoreActivityGroup(self, keys_json: str):
        """将同一篇公告下的多个阶段一次性标为已处理（JSON 数组字符串）。"""
        try:
            raw_keys = json.loads(keys_json or "[]")
        except json.JSONDecodeError:
            raw_keys = []
        keys = [str(k).strip() for k in raw_keys if str(k).strip()]
        if not keys:
            return
        doc = load_cache() or {}
        for k in keys:
            ignore_activity(k, doc=doc)
        self._sync_activity_views(doc=doc, sync_prompted=True)
        logger.info("[Bridge] 已批量忽略活动组 %d 个阶段", len(keys))

    @Slot(str)
    def openActivityUrl(self, url: str):
        """用系统默认浏览器安全打开活动公告链接（只放行 http/https）。"""
        clean = str(url or "").strip()
        if not clean.startswith(("http://", "https://")):
            return
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl(clean))
        except Exception as exc:
            logger.warning("[Bridge] 打开活动链接失败: %s", exc)

    def _start_activities_refresh(self, manual: bool = False):
        """在后台线程触发智能补抓（重入直接忽略）。"""
        if getattr(self, "_activities_refreshing", False):
            logger.debug("[Bridge] 活动抓取已在进行，忽略本次请求")
            return
        self._activities_refreshing = True
        self._activities_last_request_ts = datetime.now().strftime("%H:%M:%S")
        threading.Thread(
            target=self._refresh_activities_backend,
            kwargs={"manual": manual},
            daemon=True,
        ).start()

    # ── 后台实现 ─────────────────────────────────────────────────

    def _refresh_activities_backend(self, manual: bool = False):
        """后台智能补抓活动，完成后视情况推送强提醒或状态 toast。

        每游戏抓取失败已在 fetch_all 内部隔离（sources 标记），这里只兜
        整体异常。
        """
        before = load_cache() or {}
        prev_fetched_at = before.get("fetched_at")
        prev_cooldown = before.get(COOLDOWN_UNTIL_KEY)
        try:
            doc = fetch_all(force=True, skip_fresh_games=True)
        except Exception as exc:
            logger.exception("[Bridge] 活动抓取整体失败")
            self.emit_event(
                "toast",
                message=f"活动数据刷新失败: {exc}",
                color="#b04b44",
            )
            self._activities_refreshing = False
            self._activities_last_request_ts = ""
            return

        # 区分四类结果：冷却拦截 / 全部新鲜跳过 / 本轮刚撞风控 / 正常或部分完成，
        # 避免把"本轮刚撞 1034"误报成"本轮不发请求"（2026-12-26 日志复盘）。
        doc = doc or {}
        self._set_game_activities(doc)
        now = datetime.now()
        in_cooldown = miyousho_in_cooldown(doc, now)
        unchanged = bool(prev_fetched_at) and doc.get("fetched_at") == prev_fetched_at
        just_risk_controlled = in_cooldown and doc.get(COOLDOWN_UNTIL_KEY) != prev_cooldown
        act_count = len(doc.get("activities") or [])
        if unchanged and in_cooldown:
            until_str = str(doc.get(COOLDOWN_UNTIL_KEY) or "")
            logger.info(
                "[Bridge] 米游社风控冷却中（至 %s），本轮沿用缓存 %d 条、不发请求",
                until_str, act_count,
            )
            if manual:
                hhmm = until_str[11:16] if len(until_str) >= 16 else until_str
                self.emit_event(
                    "toast",
                    message=f"米游社风控冷却中（至 {hhmm}），本轮暂不发请求",
                    color="#d97706",
                )
        elif unchanged:
            logger.info(
                "[Bridge] 各数据源均在新鲜期内（米游社 %.0fh / 其他 %dh），本轮沿用缓存 %d 条、不发请求",
                MIYOUSHO_GAME_FRESH_HOURS, CACHE_FRESH_HOURS, act_count,
            )
            if manual:
                self.emit_event(
                    "toast",
                    message=f"各数据源近期均已抓过（米游社 {int(MIYOUSHO_GAME_FRESH_HOURS)}h / 其他 {CACHE_FRESH_HOURS}h），无需重复抓取",
                    color="#2563eb",
                )
        elif just_risk_controlled:
            logger.warning(
                "[Bridge] 活动抓取部分完成（本轮触发米游社风控，冷却至 %s）：%d 条（来源 %s）",
                doc.get(COOLDOWN_UNTIL_KEY), act_count, doc.get("sources"),
            )
        else:
            logger.info(
                "[Bridge] 活动抓取完成：%d 条（来源 %s）",
                act_count, doc.get("sources"),
            )
        self._activities_refreshing = False
        self._activities_last_manual = bool(manual)
        self._maybe_remind_ending_soon(doc)

    def _maybe_remind_ending_soon(self, doc: dict):
        """在主线程刷新临期活动提醒与按需弹出强提醒窗口。"""
        allow_popup = not bool(getattr(self, "_activities_last_manual", False))
        self._activities_last_manual = False
        if threading.current_thread() is not threading.main_thread() and hasattr(self, "emit_event"):
            self.emit_event("activity_reminder_sync", doc=doc, allow_popup=allow_popup)
            return
        self._apply_activity_reminder_payload(doc=doc, allow_popup=allow_popup)

    def _bootstrap_activity_reminder(self):
        """启动 1s 入口：先按本地缓存点亮角标/横幅，满足条件立即强提醒。"""
        doc = load_cache()
        if doc:
            self._set_game_activities(doc)
            self._apply_activity_reminder_payload(doc=doc, allow_popup=True)
        else:
            self._apply_activity_reminder_payload(doc={}, allow_popup=False)

    def _auto_refresh_activities(self):
        """启动延迟入口：缓存不新鲜（跨天/超窗）才后台智能补抓，避免每次启动都打接口。"""
        doc = load_cache()
        if doc and not self._cache_stale_for_auto(doc):
            self._set_game_activities(doc)
            self._activities_last_manual = False
            self._maybe_remind_ending_soon(doc)
            return
        self._start_activities_refresh(manual=False)

    @staticmethod
    def _cache_stale_for_auto(doc: dict) -> bool:
        """启动自动刷新的判定：缓存缺 fetched_at 或抓取日不是今天或带真失败源。

        只判「日期不同」而非小时数——启动场景下昨天的数据也要重抓（活动
        截止状态会变），凌晨跑批的机器才依赖 48h 新鲜窗口由 fetch_all 兜底。

        2026-12-24：米游社 1034 是 IP 级持久状态，不能当"失败需重试"——
        risk-controlled /「米游社风控熔断」标记不算脏，冷却期直接判新鲜。
        否则每次开机都为一轮注定撞墙的全量抓取买单（复盘：每天稳定撞两次）。
        """
        fetched = str(doc.get("fetched_at") or "")[:10]
        if fetched != datetime.now().strftime("%Y-%m-%d"):
            return True
        if miyousho_in_cooldown(doc, datetime.now()):
            return False
        sources = doc.get("sources") or {}
        return any(_source_needs_retry(v) for v in sources.values())
