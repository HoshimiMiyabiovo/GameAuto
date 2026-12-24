"""活动提醒视图的后台逻辑：抓取/缓存/提醒。

数据来源与限速约定见 services/game_activities.py 模块头注释。
本 mixin 只做三件事：
1. loadGameActivities：切到活动页时先把缓存灌给 QML（无缓存则触发刷新）；
2. refreshGameActivities：用户点刷新 / 启动自动刷新入口，后台线程抓全量；
3. 启动后 20s 的静默自动刷新 + 「24 小时内截止」toast 提醒（每天至多一次，
   去重记录在缓存文档的 last_reminder_date）。
"""

import json
import threading
from datetime import datetime

from PySide6.QtCore import Slot

from ...services.game_activities import (
    COOLDOWN_UNTIL_KEY,
    filter_ending_soon,
    fetch_all,
    load_cache,
    miyousho_in_cooldown,
)
from ...services.file_ownership import ensure_owner_full_control
from .common import logger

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
    if text.startswith("risk-controlled") or "风控熔断" in text:
        return False
    return True


class ActivitiesViewMixin:
    """活动提醒页（ActivitiesView.qml）的 bridge 实现。"""

    def _set_game_activities(self, doc: dict):
        """把缓存文档序列化后推给 QML（线程内调用，Qt 信号跨线程自动排队）。"""
        self._game_activities_json = json.dumps(doc or {}, ensure_ascii=False)
        self.gameActivitiesChanged.emit(self._game_activities_json)

    # ── QML 入口 ─────────────────────────────────────────────────

    @Slot()
    def loadGameActivities(self):
        """进页面：有缓存立即回显；无缓存/过期则顺带触发后台刷新。"""
        doc = load_cache()
        if doc:
            self._set_game_activities(doc)
        else:
            self.refreshGameActivities()

    @Slot()
    def refreshGameActivities(self):
        """强制抓取（完整跑一轮约 2~4 分钟，放后台线程；重入直接忽略）。"""
        if getattr(self, "_activities_refreshing", False):
            logger.debug("[Bridge] 活动抓取已在进行，忽略本次请求")
            return
        self._activities_refreshing = True
        self._activities_last_request_ts = datetime.now().strftime("%H:%M:%S")
        threading.Thread(target=self._refresh_activities_backend, daemon=True).start()

    # ── 后台实现 ─────────────────────────────────────────────────

    def _refresh_activities_backend(self):
        """后台抓取全量活动，完成后视情况发「即将截止」toast。

        每游戏抓取失败已在 fetch_all 内部隔离（sources 标记），这里只兜
        整体异常；toast 每天至多一次（last_reminder_date 去重），避免每次
        进页面都弹。
        """
        try:
            doc = fetch_all(force=True)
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

        # 冷却期回退时 fetch_all 只回缓存（一个请求都没发），日志必须说实话，
        # 否则复盘时会把"沿用缓存"读成"又抓了一轮"
        doc = doc or {}
        self._set_game_activities(doc)
        if miyousho_in_cooldown(doc, datetime.now()):
            logger.info(
                "[Bridge] 米游社风控冷却中（至 %s），本轮沿用缓存 %d 条、不发请求",
                doc.get(COOLDOWN_UNTIL_KEY), len(doc.get("activities") or []),
            )
        else:
            logger.info(
                "[Bridge] 活动抓取完成：%d 条（来源 %s）",
                len(doc.get("activities") or []), doc.get("sources"),
            )
        self._activities_refreshing = False
        self._maybe_remind_ending_soon(doc)

    def _maybe_remind_ending_soon(self, doc: dict):
        """24 小时内截止的活动 toast 提醒，每天只提醒一次。"""
        today_key = datetime.now().strftime("%Y-%m-%d")
        if str(doc.get("last_reminder_date") or "") == today_key:
            return
        ending = filter_ending_soon(doc, hours=24.0)
        if not ending:
            return
        doc["last_reminder_date"] = today_key
        # 把去重标记写回缓存（失败不影响提醒，下次多弹一次可接受）
        try:
            from ...settings.paths import GAME_ACTIVITIES_CACHE

            GAME_ACTIVITIES_CACHE.write_text(
                json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
            ensure_owner_full_control(GAME_ACTIVITIES_CACHE)
        except OSError:
            logger.debug("[Bridge] 活动提醒去重标记写入失败", exc_info=True)

        names = "、".join(f"{a['game']}「{a['title'][:14]}」" for a in ending[:3])
        more = f" 等 {len(ending)} 个" if len(ending) > 3 else ""
        self.emit_event(
            "toast",
            message=f"⚠ {len(ending)} 个活动 24 小时内截止：{names}{more}",
            color="#b04b44",
        )

    def _auto_refresh_activities(self):
        """启动延迟入口：缓存不新鲜（跨天/超窗）才后台抓，避免每次启动都打接口。"""
        doc = load_cache()
        if doc and not self._cache_stale_for_auto(doc):
            self._set_game_activities(doc)
            self._maybe_remind_ending_soon(doc)
            return
        self.refreshGameActivities()

    @staticmethod
    def _cache_stale_for_auto(doc: dict) -> bool:
        """启动自动刷新的判定：缓存缺 fetched_at 或抓取日不是今天或带真失败源。

        只判「日期不同」而非小时数——启动场景下昨天的数据也要重抓（活动
        截止状态会变），凌晨跑批的机器才依赖 6h 新鲜窗口由 fetch_all 兜底。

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
