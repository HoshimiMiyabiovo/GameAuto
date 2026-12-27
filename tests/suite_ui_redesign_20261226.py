# -*- coding: utf-8 -*-
"""三期 UI 全面借鉴改造回归（2026-12-26）。

覆盖：
1. OverviewViewMixin：
   - loadOverviewSnapshot() 离线汇总（强制验证不触发网络 refresh_if_stale=False、
     输出 KPI/维护态/周期/定时/建议检查/初始上次运行摘要）；
   - runSingleApp() / runPendingApps() 正确拼装目标调用 startAutomation；
2. QML 离屏全链路（Main.qml + 分层侧栏 + Ctrl+K CommandPalette + AutomationView
   总览仪表盘 + RunConsoleView 运行控制台 + StaminaConfigView 主从分栏与已修改标记 +
   ActivitiesView 主从详情面板）：零编译/引用/类型错误。

跑法：.venv\\Scripts\\python.exe tests\\suite_ui_redesign_20261226.py
"""

import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def test_overview_mixin():
    print("[1] OverviewViewMixin 离线聚合与快捷运行")
    from game_auto.services import game_update_calendar as guc
    from game_auto.services.daily_progress_tracker import (
        DailyProgressSnapshot,
        DailyTaskRecord,
        GameDailyRecord,
    )
    from game_auto.ui.bridge_views.overview import OverviewViewMixin

    now_dt = datetime.now(guc.CN_TZ)
    refresh_flags = []

    class _FakeDB:
        def get_all_app_launch_preferences(self):
            return {
                "GenshinImpact": {"enabled": True, "script_choice": ""},
                "HonkaiStarRail": {"enabled": True, "script_choice": "march7th"},
                "ZenlessZoneZero": {"enabled": False, "script_choice": ""},
            }

    class _FakeTracker:
        def __init__(self, _path):
            pass

        def load_today(self):
            return DailyProgressSnapshot(
                date_key=now_dt.strftime("%Y-%m-%d"),
                games=[
                    GameDailyRecord(
                        game_key="genshin",
                        game_name="原神",
                        tasks=[
                            DailyTaskRecord(
                                task_key="每日委托",
                                task_name="每日委托",
                                source="community",
                                status="success",
                                extra={"current": 4, "total": 4},
                            ),
                            DailyTaskRecord(
                                task_key="script_genshin",
                                task_name="脚本执行",
                                source="script",
                                status="success",
                            ),
                        ],
                    ),
                ],
            )

    class _FakeBridge(OverviewViewMixin):
        def __init__(self):
            self.events = []
            self.started = []
            self._last_run_summary_json = "{}"
            self._script_versions_json = json.dumps([
                {"repo": "example/a", "has_update": True},
                {"repo": "example/b", "has_update": False},
            ])
            self._app_list_json = json.dumps([
                {"app_key": "GenshinImpact", "enabled": True, "script_choice": ""},
                {"app_key": "HonkaiStarRail", "enabled": True, "script_choice": "march7th"},
                {"app_key": "ZenlessZoneZero", "enabled": False, "script_choice": ""},
            ], ensure_ascii=False)

        def _get_preference_db(self):
            return _FakeDB()

        def _check_email_configured(self):
            return False

        def _load_scheduled_tasks(self):
            return []

        def _pending_update_retries(self):
            return [{"app_key": "HonkaiStarRail", "due_at": "12:05", "reason": "维护"}]

        def getPeriodicFlows(self):
            return json.dumps([
                {"flow_key": "HSR_MONTHLY", "label": "余烬兑换", "game": "崩铁", "enabled": True, "status_kind": "ok"},
                {"flow_key": "ZZZ_MONTHLY", "label": "哨站兑换", "game": "绝区零", "enabled": True, "status_kind": "warn"},
            ], ensure_ascii=False)

        def getExternalPeriodicStatus(self):
            return json.dumps([
                {"key": "oksp_mall", "label": "白银之城月购", "status_kind": "ok"},
            ], ensure_ascii=False)

        def getSetupItems(self):
            return json.dumps([
                {"required": True, "current_value": ""},
                {"required": False, "current_value": ""},
            ])

        def emit_event(self, kind, **payload):
            self.events.append((kind, payload))

        def startAutomation(self, apps_json, shutdown=False, email=False, force_rerun=False):
            self.started.append((json.loads(apps_json), shutdown, email, force_rerun))

        def _start_automation_impl(
            self, apps_json, *, shutdown_on_finish=False, email_on_finish=False,
            force_rerun=False, single_run=False,
        ):
            self.started.append((
                json.loads(apps_json), shutdown_on_finish, email_on_finish, force_rerun, single_run
            ))

        def _request_toast(self, msg, color="#2f7d4a"):
            pass

    def _fake_get_update_info(app_key, *, now=None, refresh_if_stale=True):
        refresh_flags.append(refresh_if_stale)
        if app_key == "HonkaiStarRail":
            return {
                "maintenance_start_dt": now_dt - timedelta(minutes=30),
                "open_at_dt": now_dt + timedelta(minutes=60),
            }
        return None

    fake = _FakeBridge()
    with mock.patch("game_auto.services.daily_progress_tracker.get_tracker", return_value=_FakeTracker(None)), \
         mock.patch.object(guc, "get_update_info", side_effect=_fake_get_update_info), \
         mock.patch("game_auto.settings.get_app_order", return_value=["GenshinImpact", "HonkaiStarRail", "ZenlessZoneZero"]):
        snapshot, seed = fake._build_overview_snapshot()

    check("维护态查询全部强制 refresh_if_stale=False（零联网）",
          refresh_flags and all(f is False for f in refresh_flags), str(refresh_flags))
    td = snapshot["today_daily"]
    check("今日完成度计数正确（2 已启用：1 完成 / 1 待执行）",
          td["enabled_games"] == 2 and td["completed"] == 1 and td["pending"] == 1, str(td))
    check("原神状态含 X/Y 进度文本",
          td["app_states"]["GenshinImpact"]["state"] == "completed"
          and td["app_states"]["GenshinImpact"]["progress_text"] == "4/4",
          str(td["app_states"]["GenshinImpact"]))
    check("崩铁命中本地维护窗口",
          snapshot["maintenance"]["by_app"]["HonkaiStarRail"]["in_maintenance"] is True,
          str(snapshot["maintenance"]))
    check("周期任务统计合并外部监控（2/3 完成）",
          snapshot["periodic"]["total"] == 3 and snapshot["periodic"]["done"] == 2,
          str(snapshot["periodic"]))
    check("建议检查最多 4 条且含邮件/脚本更新/缺失路径/定时",
          len(snapshot["checks"]) == 4
          and any(c["id"] == "email_missing" for c in snapshot["checks"])
          and any(c["id"] == "script_updates" for c in snapshot["checks"])
          and any(c["id"] == "missing_paths" for c in snapshot["checks"]),
          str(snapshot["checks"]))
    check("会话为空时从今日历史记录种子化上次运行摘要",
          seed is not None and len(seed["items"]) == 1 and seed["items"][0]["state"] == "已完成",
          str(seed))

    fake.runSingleApp("GenshinImpact", "bettergi", True)
    fake.runPendingApps(True, False)
    check("runSingleApp 传递单目标、force_rerun 与 single_run=True",
          fake.started[0] == ([{"app_key": "GenshinImpact", "script_choice": "bettergi"}], False, False, True, True),
          str(fake.started))
    check("runPendingApps 仅选已启用项且 force_rerun=False",
          fake.started[1] == ([
              {"app_key": "GenshinImpact", "script_choice": ""},
              {"app_key": "HonkaiStarRail", "script_choice": "march7th"},
          ], False, True, False),
          str(fake.started))


def test_save_preferences_sync():
    print("[1b] _save_preferences_backend 保存后同步刷新")
    from game_auto.ui.bridge_backends.daily_progress import _save_preferences_backend
    saved_prefs = []
    refreshed = []

    class _FakeSaveDB:
        def save_app_launch_preference(self, app_key, enabled, script_choice, is_default):
            saved_prefs.append((app_key, enabled, script_choice))

    class _FakeSaveBridge:
        def _get_preference_db(self):
            return _FakeSaveDB()

        def _load_app_list_backend(self):
            refreshed.append("app_list")

        def loadOverviewSnapshot(self):
            refreshed.append("overview")

        def emit_event(self, kind, **payload):
            refreshed.append(kind)

    _save_preferences_backend(
        _FakeSaveBridge(),
        [{"app_key": "GenshinImpact", "enabled": False, "script_choice": ""}],
    )
    check("_save_preferences_backend 保存后同步刷新 app_list 与 overview",
          saved_prefs == [("GenshinImpact", False, "")]
          and "app_list" in refreshed and "overview" in refreshed and "toast" in refreshed,
          f"saved={saved_prefs} refreshed={refreshed}")


def _verify_automation_selection_qml(engine, bridge, reorder_btn, _wait_visual, _pump):
    """验证总览页预览开关、编辑按钮文案与 syncAppListFromModel 回写。"""
    from PySide6.QtQml import QQmlEngine, QQmlExpression

    av_root = _wait_visual("automationOverviewRoot")
    if av_root is None:
        check("automationOverviewRoot 就绪", False)
        return
    # 等异步 loadAppList 完成并完成绑定求值，避免与假数据注入竞态
    end = time.time() + 4.0
    while time.time() < end:
        _pump(0.05)
        if bridge.appListJson not in ("", "[]") and str(reorder_btn.property("text")):
            break
    btn_text = str(reorder_btn.property("text")) if reorder_btn is not None else ""
    check("编辑按钮文案明确提示排序与启动方式", btn_text == "排序与启动方式", repr(btn_text))

    fake_apps = [
        {"app_key": "GenshinImpact", "display_name": "原神", "enabled": True, "script_choice": "", "order": 1},
        {"app_key": "HonkaiStarRail", "display_name": "崩铁", "enabled": True, "script_choice": "", "order": 2},
        {"app_key": "ZenlessZoneZero", "display_name": "绝区零", "enabled": False, "script_choice": "", "order": 3},
    ]
    bridge.appListChanged.emit(json.dumps(fake_apps, ensure_ascii=False))
    _pump(0.15)
    cb_gs = _wait_visual("previewCheck_GenshinImpact", timeout=2.0)
    cb_zzz = _wait_visual("previewCheck_ZenlessZoneZero", timeout=2.0)
    check("预览模式全部任务原位渲染勾选框",
          cb_gs is not None and bool(cb_gs.property("checked")) is True
          and cb_zzz is not None and bool(cb_zzz.property("checked")) is False)

    av_ctx = QQmlEngine.contextForObject(av_root) or engine.rootContext()
    with mock.patch.object(bridge, "saveLaunchPreferences") as save_mock, \
         mock.patch.object(bridge, "loadOverviewSnapshot"):
        QQmlExpression(av_ctx, av_root, "toggleAppEnabled('GenshinImpact', false)").evaluate()
        _pump(0.1)
        cb_gs_after = _wait_visual("previewCheck_GenshinImpact", timeout=1.0)
        enabled_after = av_root.property("enabledApps")
        if hasattr(enabled_after, "toVariant"):
            enabled_after = enabled_after.toVariant()
        pending = int(av_root.property("pendingDraftChanges") or 0)
        hint = _wait_visual("selectionDraftHint", timeout=1.0)
        save_btn = _wait_visual("saveDefaultSelectionBtn", timeout=1.0)
        restore_btn = _wait_visual("restoreDefaultSelectionBtn", timeout=1.0)
        check("取消勾选后原位保留未勾选行且 enabledApps 同步减少",
              cb_gs_after is not None and bool(cb_gs_after.property("checked")) is False
              and isinstance(enabled_after, list) and [a["app_key"] for a in enabled_after] == ["HonkaiStarRail"],
              f"cb={cb_gs_after is not None} enabled={enabled_after}")
        check("预览页取消勾选只改本次草稿，不触发保存偏好",
              save_mock.call_count == 0 and pending == 1,
              f"save_calls={save_mock.call_count} pending={pending}")
        check("草稿态显示临时修改提示与保存/还原按钮",
              hint is not None and bool(hint.property("visible"))
              and save_btn is not None and bool(save_btn.property("visible"))
              and restore_btn is not None and bool(restore_btn.property("visible")),
              f"hint={hint is not None} save={save_btn is not None} restore={restore_btn is not None}")

        QQmlExpression(av_ctx, av_root, "setAllAppsEnabled(false)").evaluate()
        _pump(0.1)
        pending_all_off = int(av_root.property("pendingDraftChanges") or 0)
        check("「清空」只改本次草稿，不触发保存偏好",
              save_mock.call_count == 0 and pending_all_off == 2,
              f"save_calls={save_mock.call_count} pending={pending_all_off}")

        QQmlExpression(av_ctx, av_root, "restoreDefaultSelection()").evaluate()
        _pump(0.1)
        pending_restored = int(av_root.property("pendingDraftChanges") or 0)
        enabled_restored = av_root.property("enabledApps")
        if hasattr(enabled_restored, "toVariant"):
            enabled_restored = enabled_restored.toVariant()
        check("「还原默认」恢复已保存勾选并清零草稿",
              pending_restored == 0 and save_mock.call_count == 0
              and isinstance(enabled_restored, list)
              and [a["app_key"] for a in enabled_restored] == ["GenshinImpact", "HonkaiStarRail"],
              f"pending={pending_restored} save_calls={save_mock.call_count} enabled={enabled_restored}")

        QQmlExpression(av_ctx, av_root, "toggleAppEnabled('GenshinImpact', false)").evaluate()
        _pump(0.05)
        QQmlExpression(av_ctx, av_root, "saveDefaultSelection()").evaluate()
        _pump(0.1)
        saved_prefs = json.loads(save_mock.call_args[0][0]) if save_mock.call_count == 1 else []
        check("只有点「保存为默认勾选」才调用 saveLaunchPreferences 且带上草稿状态",
              save_mock.call_count == 1
              and [(p.get("app_key"), bool(p.get("enabled"))) for p in saved_prefs]
              == [("GenshinImpact", False), ("HonkaiStarRail", True), ("ZenlessZoneZero", False)],
              f"save_calls={save_mock.call_count} prefs={saved_prefs}")

        av_root.setProperty("reorderMode", True)
        _pump(0.05)
        expr2 = QQmlExpression(
            av_ctx, av_root,
            "(function(){ taskListModel.setProperty(2, 'enabled', true); syncAppListFromModel(); })()"
        )
        expr2.evaluate()
        if expr2.hasError():
            print("  EXPR ERR:", expr2.error().toString())
        _pump(0.1)
        enabled_after2 = av_root.property("enabledApps")
        if hasattr(enabled_after2, "toVariant"):
            enabled_after2 = enabled_after2.toVariant()
        check("编辑模式 syncAppListFromModel 同步新勾选到 enabledApps",
              isinstance(enabled_after2, list)
              and [a["app_key"] for a in enabled_after2] == ["HonkaiStarRail", "ZenlessZoneZero"],
              str(enabled_after2))
    av_root.setProperty("reorderMode", False)
    _pump(0.05)


def _verify_command_palette_qml(root, _wait_visual, _pump):
    """验证侧栏 Ctrl+K 搜索触发条与命令面板检索。"""
    search_trigger = _wait_visual("sidebarSearchTrigger")
    palette = _wait_visual("commandPalette")
    check("侧栏 Ctrl+K 搜索触发条与命令面板存在", search_trigger is not None and palette is not None)
    if palette is None:
        return
    root.setProperty("commandPaletteOpen", True)
    _pump(0.1)
    check("打开命令面板后可见", bool(palette.property("visible")) is True)
    palette.setProperty("query", "qiandao")
    _pump(0.1)
    entries = palette.property("filteredEntries")
    if hasattr(entries, "toVariant"):
        entries = entries.toVariant()
    check("命令面板搜索 qiandao 命中签到操作",
          bool(entries) and any("签到" in str(e.get("title", "")) for e in entries),
          str(entries))
    root.setProperty("commandPaletteOpen", False)
    _pump(0.05)


def _verify_subview_switches_qml(app, root, bridge, _wait_visual, _pump):
    """验证 RunConsoleView 与 StaminaConfigView 切换及跨页深链。"""
    bridge.switchView("run_console")
    end_rc = time.time() + 6.0
    while time.time() < end_rc:
        app.processEvents()
        if bool(root.property("runConsoleEverLoaded")):
            break
        time.sleep(0.01)
    rc_root = _wait_visual("runConsoleRoot")
    rc_filter = _wait_visual("runConsoleLogFilter")
    check("RunConsoleView 切换加载成功",
          rc_root is not None and rc_filter is not None and bool(root.property("runConsoleEverLoaded")) is True,
          f"root={rc_root is not None} filter={rc_filter is not None} ever={root.property('runConsoleEverLoaded')}")

    bridge.switchView("stamina_config")
    end_sc = time.time() + 6.0
    while time.time() < end_sc:
        app.processEvents()
        if bool(root.property("staminaConfigEverLoaded")):
            break
        time.sleep(0.01)
    sc_root = _wait_visual("staminaConfigRoot")
    sc_search = _wait_visual("staminaSearchInput")
    check("StaminaConfigView 主从筛选框就绪", sc_root is not None and sc_search is not None)
    root.openStaminaConfigFor("", 1)
    _pump(0.25)
    check("openStaminaConfigFor('', 1) 切到周期流程页签",
          sc_root is not None and int(sc_root.property("pageTab")) == 1,
          f"pageTab={sc_root.property('pageTab') if sc_root is not None else None} pending={root.property('pendingStaminaTab')}")
    if sc_root is not None:
        sc_root.setProperty("pageTab", 0)
        _pump(0.1)


def test_qml_redesign():
    print("[2] QML 离屏全链路验证（分层侧栏 / Ctrl+K / 总览 / 控制台 / 主从配置 / 活动详情）")
    from PySide6.QtCore import QObject, QUrl, QtMsgType, qInstallMessageHandler
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtWidgets import QApplication
    from pyhuskarui.husapp import HusApp
    from game_auto.ui.bridge import UiBridge
    from game_auto.ui.theme import apply_tokens_to_engine

    qml_errors = []

    def _msg_handler(mode, ctx, msg):
        text = str(msg or "")
        if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            low = text.lower()
            if any(k in low for k in (
                "referenceerror", "typeerror", "unable to assign", "cannot assign",
                "syntax error", "is not a type", "cannot load library",
                "commandpalette", "statuspill", "segmentedbar", "runconsoleview",
                "automationview", "staminaconfigview", "activitiesview",
            )):
                qml_errors.append(text)

    qInstallMessageHandler(_msg_handler)
    app = QApplication.instance() or QApplication(sys.argv)
    engine = QQmlApplicationEngine()
    HusApp.initialize(engine)
    bridge = UiBridge()
    engine.rootContext().setContextProperty("bridge", bridge)
    apply_tokens_to_engine(engine)
    qml_dir = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
    engine.addImportPath(str(qml_dir))
    engine.load(QUrl.fromLocalFile(str(qml_dir / "Main.qml")))
    root = engine.rootObjects()[0] if engine.rootObjects() else None
    check("Main.qml 加载成功", root is not None)
    if root is None:
        return

    def _find_visual(win, name):
        found = win.findChild(QObject, name)
        if found is not None:
            return found

        def _walk(item):
            if isinstance(item, QQuickItem):
                if item.objectName() == name:
                    return item
                for ch in item.childItems():
                    hit = _walk(ch)
                    if hit is not None:
                        return hit
            return None
        return _walk(win.contentItem()) if hasattr(win, "contentItem") else None

    def _pump(seconds=0.1):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def _wait_visual(name, timeout=6.0):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            hit = _find_visual(root, name)
            if hit is not None:
                return hit
            time.sleep(0.01)
        return _find_visual(root, name)

    # 1. 侧栏搜索框与 Ctrl+K 命令面板
    _verify_command_palette_qml(root, _wait_visual, _pump)

    # 2. 总览仪表盘
    hero = _wait_visual("overviewHeroCard")
    preview = _wait_visual("overviewRunPreviewCard")
    last_run = _wait_visual("lastRunCard")
    quick = _wait_visual("quickLaunchCard")
    checks = _wait_visual("healthChecksCard")
    reorder_btn = _wait_visual("toggleReorderModeBtn")
    check("总览仪表盘核心卡片就绪",
          all(x is not None for x in (hero, preview, last_run, quick, checks, reorder_btn)))
    _verify_automation_selection_qml(engine, bridge, reorder_btn, _wait_visual, _pump)

    # 3-4. 独立运行控制台视图 & 主从分栏「一条龙配置」页
    _verify_subview_switches_qml(app, root, bridge, _wait_visual, _pump)

    _verify_activities_detail_qml(bridge, _wait_visual, _pump)

    check("QML 运行期零错误/警告", qml_errors == [], str(qml_errors[:5]))
    engine.deleteLater()
    del engine


def _verify_activities_detail_qml(bridge, _wait_visual, _pump):
    """专项与活动页 Master-Detail 离屏验证。"""
    now_s = datetime.now()
    fmt = "%Y-%m-%d %H:%M"
    fake_doc = {
        "fetched_at": now_s.strftime("%Y-%m-%dT%H:%M:%S"),
        "sources": {"原神": "ok", "鸣潮": "ok"},
        "activities": [
            {
                "key": "fake_k1",
                "game": "原神",
                "title": "测试活动甲",
                "source": "miyoushe",
                "url": "https://example.com/1",
                "start": now_s.strftime(fmt),
                "end": (now_s + timedelta(hours=12)).strftime(fmt),
                "context": "测试摘录甲",
                "is_community": False,
                "is_ignored": False,
            },
            {
                "key": "fake_k2",
                "game": "鸣潮",
                "title": "测试活动乙",
                "source": "wuwa_cms",
                "url": "https://example.com/2",
                "start": now_s.strftime(fmt),
                "end": (now_s + timedelta(days=5)).strftime(fmt),
                "context": "测试摘录乙",
                "is_community": False,
                "is_ignored": False,
            },
        ],
        "ignored_items": [],
        "reminder_config": {"remind_days": 3, "exclude_community": False},
    }
    bridge.switchView("activities")
    act_root = _wait_visual("activitiesRoot")
    check("ActivitiesView 加载成功", act_root is not None)
    if act_root is None:
        return
    # 等待异步 loadGameActivities() 完成回灌，再灌入测试文档避免被真实缓存覆盖
    _pump(0.4)
    act_root.setProperty("doc", fake_doc)
    _pump(0.15)
    detail_panel = _wait_visual("activityDetailPanel")
    check("ActivitiesView 详情面板可见",
          detail_panel is not None and bool(detail_panel.property("visible")) is True)
    act_root.setProperty("selectedActivityIndex", 1)
    _pump(0.1)
    sel = act_root.property("selectedActivity")
    if hasattr(sel, "toVariant"):
        sel = sel.toVariant()
    check("切换活动索引后详情指向测试活动乙",
          isinstance(sel, dict) and sel.get("title") == "测试活动乙",
          str(sel))


def main():
    test_overview_mixin()
    test_save_preferences_sync()
    test_qml_redesign()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
