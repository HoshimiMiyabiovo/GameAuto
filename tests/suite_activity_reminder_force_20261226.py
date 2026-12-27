# -*- coding: utf-8 -*-
"""活动强提醒（弹窗 / 侧栏角标 / 首页横幅 / 邮件日报 / 忽略与已阅）回归（2026-12-26）。

覆盖：
1. 社区帖识别、活动唯一 key、天数窗口分层与过滤（services/game_activities.py）；
2. 单条忽略/恢复、今日已阅（同日不弹 / 跨入 24h 紧急期再弹 / 新活动再弹 / 次日再弹）；
3. 生产写守卫：测试进程不改写生产 data/cache/game_activities_state.json；
4. 邮件日报（build_daily_report + _send_daily_email_report）附带临期活动汇总；
5. ActivitiesViewMixin 槽与会话去重；
6. QML 离屏全链路（Main 弹窗 + 侧栏角标 + AutomationView 横幅 + ActivitiesView 控件，零 QML 报错）。

跑法：.venv\\Scripts\\python.exe tests\\suite_activity_reminder_force_20261226.py
"""

import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def main():
    from game_auto.services import email_reporter as er
    from game_auto.services import game_activities as ga
    from game_auto.ui.bridge_backends import daily_progress as dp_backend

    temp_root = PROJECT_ROOT / ".temp"
    temp_root.mkdir(parents=True, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="ga_act_force_", dir=str(temp_root))
    try:
        return _run_checks(er, ga, dp_backend, tmpdir)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _run_checks(er, ga, dp_backend, tmpdir):
    cache_path = Path(tmpdir) / "game_activities.json"
    state_path = Path(tmpdir) / "game_activities_state.json"

    now = datetime(2026, 12, 26, 9, 0, 0)
    fmt = "%Y-%m-%d %H:%M"
    doc = {
        "fetched_at": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "sources": {"原神": "ok", "崩坏：星穹铁道": "ok"},
        "activities": [
            {
                "game": "原神",
                "title": "「详寻殊异之理」活动：差异校对挑战",
                "source": "miyoushe",
                "url": "https://www.miyoushe.com/ys/article/1001",
                "start": "2026-12-18 10:00",
                "end": (now + timedelta(hours=12)).strftime(fmt),
                "context": "活动时间",
            },
            {
                "game": "崩坏：星穹铁道",
                "title": "「列车贪吃派对（测试版）」预约阶段",
                "source": "miyoushe",
                "url": "https://www.miyoushe.com/sr/article/1002",
                "start": "",
                "end": (now + timedelta(hours=36)).strftime(fmt),
                "context": "预约阶段",
            },
            {
                "game": "原神",
                "title": "【有奖活动】「冬宫侍影」达妮卡绘画征集活动开启！",
                "source": "miyoushe",
                "url": "https://www.miyoushe.com/ys/article/1003",
                "start": "2026-12-08 00:00",
                "end": (now + timedelta(hours=50)).strftime(fmt),
                "context": "绘画征集",
            },
            {
                "game": "鸣潮",
                "title": "「归于暮乡的旧痂」版本常驻活动",
                "source": "wuwa_cms",
                "url": "https://mc.kurogames.com/main/news/detail/1004",
                "start": "2026-12-20 04:00",
                "end": (now + timedelta(days=5)).strftime(fmt),
                "context": "长周期活动",
            },
            {
                "game": "原神",
                "title": "已结束旧活动",
                "source": "miyoushe",
                "url": "",
                "start": "",
                "end": (now - timedelta(hours=1)).strftime(fmt),
                "context": "过期",
            },
        ],
    }

    # ── 1) 社区帖识别、key 稳定性与窗口分层 ──
    print("[1] 社区帖识别与提醒窗口分层")
    k_a1 = ga.activity_key(doc["activities"][0])
    k_a2 = ga.activity_key(dict(doc["activities"][0], context="改上下文不影响key"))
    k_b = ga.activity_key(doc["activities"][1])
    check("同一活动 key 稳定", k_a1 == k_a2 and len(k_a1) == 16)
    check("不同活动 key 区分", k_a1 != k_b)
    check("社区征集识别命中", ga.is_community_activity(doc["activities"][2]) is True)
    check("话题活动识别命中", ga.is_community_activity({"title": "7.3版本第一期话题活动开启"}) is True)
    check("游戏内挑战不误判社区帖", ga.is_community_activity(doc["activities"][0]) is False)
    check("米游币兑换不误判社区帖",
          ga.is_community_activity({"title": "【米游币兑换中心】原神商品上新！"}) is False)

    p_default = ga.build_activity_reminder_payload(
        doc, state={"remind_days": 3, "exclude_community": False}, now=now
    )
    check("默认 3 天命中 3 项（1 紧急 + 2 临近）",
          p_default["total_alert_count"] == 3
          and p_default["urgent_count"] == 1
          and p_default["soon_count"] == 2
          and p_default["should_popup"] is True,
          f"got {p_default}")

    p_1d = ga.build_activity_reminder_payload(
        doc, state={"remind_days": 1, "exclude_community": False}, now=now
    )
    check("1 天窗口仅命中 24h 紧急项",
          p_1d["total_alert_count"] == 1 and p_1d["urgent_count"] == 1)

    p_7d = ga.build_activity_reminder_payload(
        doc, state={"remind_days": 7, "exclude_community": False}, now=now
    )
    check("7 天窗口纳入 5 天后截止项", p_7d["total_alert_count"] == 4)

    p_no_comm = ga.build_activity_reminder_payload(
        doc, state={"remind_days": 3, "exclude_community": True}, now=now
    )
    check("屏蔽社区帖后剩 2 项且统计隐藏数",
          p_no_comm["total_alert_count"] == 2 and p_no_comm["community_hidden_count"] == 1)

    # ── 2) 单条忽略 + 今日已阅 + 次日/跨入 24h 再弹 + 写守卫 ──
    print("[2] 忽略与今日已阅状态机")
    check("生产路径被测试守卫拦截",
          ga._atomic_write_json(ga.GAME_ACTIVITIES_STATE_FILE, {"remind_days": 3}, "守卫测试") is False)

    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "GAME_ACTIVITIES_STATE_FILE", state_path):
        cache_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        # 本段验证忽略与已阅状态机（含社区帖），显式关闭默认的社区帖屏蔽
        ga.set_reminder_preferences(exclude_community=False, now=now)

        # 忽略第 2 项（崩铁预约）
        ga.ignore_activity(k_b, doc=doc, now=now)
        p_ign = ga.build_activity_reminder_payload(doc, now=now)
        check("忽略后临期数量减 1 且该项消失",
              p_ign["total_alert_count"] == 2
              and all(it["key"] != k_b for it in p_ign["items"]))
        enriched = ga.enrich_activities_doc(doc, now=now)
        check("enrich 输出已忽略清单与活动标记",
              len(enriched["ignored_items"]) == 1
              and enriched["ignored_items"][0]["key"] == k_b)

        # 恢复并测试「今日已阅」
        ga.unignore_activity(k_b, now=now)
        ga.snooze_reminder_today(doc=doc, now=now)
        p_same_day = ga.build_activity_reminder_payload(doc, now=now + timedelta(hours=3))
        check("今日已阅后同日不自动弹窗但角标计数仍保留",
              p_same_day["should_popup"] is False
              and p_same_day["snoozed_today"] is True
              and p_same_day["total_alert_count"] == 3)

        # 推进 14 小时：第 2 项（原本 +36h）现在只剩 22h，跨入 24h 紧急期！
        later_same_day = now + timedelta(hours=14)  # 2026-12-26 23:00，同一天
        p_escalated = ga.build_activity_reminder_payload(doc, now=later_same_day)
        check("跨入 24h 紧急期当天再次触发强弹窗",
              p_escalated["should_popup"] is True and p_escalated["urgent_count"] == 1,
              f"got {p_escalated}")

        # 新活动到达同样触发再次弹窗
        doc_new = json.loads(json.dumps(doc))
        doc_new["activities"].append({
            "game": "绝区零",
            "title": "新发布限时活动",
            "source": "miyoushe",
            "url": "",
            "start": "",
            "end": (now + timedelta(hours=40)).strftime(fmt),
            "context": "new",
        })
        p_new_act = ga.build_activity_reminder_payload(doc_new, now=now + timedelta(hours=2))
        check("同日新发现临期活动触发强弹窗", p_new_act["should_popup"] is True)

        # 次日自动恢复弹窗
        next_day = now + timedelta(days=1)
        p_next_day = ga.build_activity_reminder_payload(doc, now=next_day)
        check("次日重置已阅标记再次弹窗",
              p_next_day["should_popup"] is True and p_next_day["snoozed_today"] is False)

        # 过期 3 天的忽略记录自动清理
        st_old = {
            "remind_days": 3,
            "exclude_community": False,
            "ignored": {
                "dead_old": {"game": "A", "title": "旧", "end": "2026-12-20 10:00", "ignored_at": ""},
                "still_active": {"game": "B", "title": "新", "end": "2026-12-28 10:00", "ignored_at": ""},
            },
        }
        norm_st = ga._normalize_reminder_state(st_old, now=now)
        check("过期忽略项自动清理",
              "dead_old" not in norm_st["ignored"] and "still_active" in norm_st["ignored"])

    # ── 3) 邮件日报附加即将截止活动 ──
    print("[3] 邮件日报附加即将截止活动")
    _, body_plain = er.build_daily_report(
        automation_report=["✅ 原神: 完成"],
        automation_warnings=[],
        automation_total=1,
        automation_success=1,
        automation_failed=0,
        daily_snapshot=None,
    )
    check("未传临期活动时不输出活动段落", "[即将截止的活动]" not in body_plain)

    _, body_with_act = er.build_daily_report(
        automation_report=["✅ 原神: 完成"],
        automation_warnings=[],
        automation_total=1,
        automation_success=1,
        automation_failed=0,
        daily_snapshot=None,
        upcoming_activities=p_default["items"],
        remind_days=3,
    )
    check("传入临期活动时输出分段与 24h 标记",
          "[即将截止的活动]（3 天内，共 3 项）" in body_with_act
          and "❗ [24h内] 原神「「详寻殊异之理」活动：差异校对挑战」" in body_with_act
          and "⏰ [临近] 崩坏：星穹铁道「「列车贪吃派对（测试版）」预约阶段」" in body_with_act,
          body_with_act)

    sent_payload = {}

    class _FakeBridge:
        def _refresh_daily_snapshot_for_report(self, tracker_factory):
            return None, True

        def _request_toast(self, msg, color):
            pass

    def _fake_send(cfg, subj, body):
        sent_payload["subject"] = subj
        sent_payload["body"] = body
        return True, ""

    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "GAME_ACTIVITIES_STATE_FILE", state_path), \
         mock.patch.object(er, "is_email_configured", return_value=True), \
         mock.patch.object(er, "load_email_config",
                           return_value=er.EmailConfig("smtp.example.com", 465, True, "a@b.com", "pw", ["u@b.com"])), \
         mock.patch.object(er, "send_email", side_effect=_fake_send):
        cache_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        state_path.unlink(missing_ok=True)
        ga.ignore_activity(k_b, doc=doc, now=datetime.now())
        # 让 doc 截止时间相对真实 datetime.now() 也落在 3 天内，确保 _send_daily_email_report 读到
        real_now = datetime.now()
        live_doc = json.loads(json.dumps(doc))
        live_doc["activities"][0]["end"] = (real_now + timedelta(hours=10)).strftime(fmt)
        live_doc["activities"][1]["end"] = (real_now + timedelta(hours=30)).strftime(fmt)
        live_doc["activities"][2]["end"] = (real_now + timedelta(hours=40)).strftime(fmt)
        live_doc["activities"][3]["end"] = (real_now + timedelta(days=5)).strftime(fmt)
        live_doc["activities"][4]["end"] = (real_now - timedelta(hours=1)).strftime(fmt)
        cache_path.write_text(json.dumps(live_doc, ensure_ascii=False), encoding="utf-8")
        # 按 live_doc 的新 key 忽略第 2 项（显式关闭默认社区帖屏蔽以核对共 2 项）
        state_path.unlink(missing_ok=True)
        ga.set_reminder_preferences(exclude_community=False, now=real_now)
        live_kb = ga.activity_key(live_doc["activities"][1])
        ga.ignore_activity(live_kb, doc=live_doc, now=real_now)
        ok_send, err_send = dp_backend._send_daily_email_report(_FakeBridge(), ["✅ ok"], [])
    check("发日报自动附带未忽略的临期活动",
          ok_send and "[即将截止的活动]（3 天内，共 2 项）" in sent_payload.get("body", "")
          and "列车贪吃派对" not in sent_payload.get("body", ""),
          f"ok={ok_send} err={err_send} body={sent_payload.get('body', '')}")

    # ── 4) QML 离屏全链路（Main 弹窗 + 侧栏角标 + 首页横幅 + ActivitiesView 控件）──
    print("[4] QML 离屏全链路（零报错）")
    import time as _time
    from PySide6.QtCore import QObject, QUrl, QtMsgType, qInstallMessageHandler
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtWidgets import QApplication
    from pyhuskarui.husapp import HusApp
    from game_auto.ui.bridge import UiBridge
    from game_auto.ui.theme import apply_tokens_to_engine

    def _find_visual(win, name):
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

    def _pump(app_obj, seconds=0.05):
        deadline = _time.time() + seconds
        while _time.time() < deadline:
            app_obj.processEvents()
            _time.sleep(0.005)

    def _wait_visual(app_obj, win, name, timeout=5.0):
        deadline = _time.time() + timeout
        while _time.time() < deadline:
            app_obj.processEvents()
            hit = _find_visual(win, name)
            if hit is not None:
                return hit
            _time.sleep(0.01)
        return _find_visual(win, name)

    qml_errors = []

    def _msg_handler(mode, ctx, msg):
        text = str(msg or "")
        # 过滤字体回退噪声，捕捉任何 QML 编译/绑定/引用错误
        if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            if ("activities" in text.lower()
                    or "activity" in text.lower()
                    or "referenceerror" in text.lower()
                    or "typeerror" in text.lower()
                    or "unable to assign" in text.lower()
                    or "cannot assign" in text.lower()):
                qml_errors.append(text)

    qInstallMessageHandler(_msg_handler)
    app = QApplication.instance() or QApplication(sys.argv)

    # 初始化 state 为 exclude_community=False，以便下面验证 3 -> 2 的开关切换
    state_path.write_text(
        json.dumps({"remind_days": 3, "exclude_community": False, "exclude_noise": True}, ensure_ascii=False),
        encoding="utf-8",
    )
    live_doc["activities"][0]["end"] = (datetime.now() + timedelta(hours=10)).strftime(fmt)
    live_doc["activities"][1]["end"] = (datetime.now() + timedelta(hours=30)).strftime(fmt)
    live_doc["activities"][2]["end"] = (datetime.now() + timedelta(hours=40)).strftime(fmt)
    live_doc["activities"][3]["end"] = (datetime.now() + timedelta(days=5)).strftime(fmt)
    live_doc["activities"][4]["end"] = (datetime.now() - timedelta(hours=1)).strftime(fmt)
    cache_path.write_text(json.dumps(live_doc, ensure_ascii=False), encoding="utf-8")

    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "GAME_ACTIVITIES_STATE_FILE", state_path):
        from game_auto.ui.bridge_views import activities as bridge_act

        with mock.patch.object(bridge_act, "load_cache", side_effect=ga.load_cache):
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

            # 触发启动 1s 预热，并等待异步 AutomationView Loader 就绪
            bridge._bootstrap_activity_reminder()
            banner = _wait_visual(app, root, "activityAlertBanner", timeout=5.0)
            nav_badge = _wait_visual(app, root, "activitiesNavBadge", timeout=3.0)
            modal = _wait_visual(app, root, "activityReminderModal", timeout=3.0)

            check("弹窗自动打开", bool(root.property("activityModalOpen")) is True)
            check("角标计数等于 3（1 紧急 + 2 临近）",
                  bridge.activityAlertCount == 3
                  and bridge.activityUrgentCount == 1
                  and bridge.activitySoonCount == 2,
                  f"counts=({bridge.activityAlertCount},{bridge.activityUrgentCount},{bridge.activitySoonCount})")

            check("侧栏角标可见", nav_badge is not None and bool(nav_badge.property("visible")) is True)
            check("首页提醒条可见", banner is not None and bool(banner.property("visible")) is True)
            check("强提醒弹窗可见", modal is not None and bool(modal.property("visible")) is True)

            # 在弹窗内点「今日已阅」
            bridge.snoozeActivityReminderToday()
            root.setProperty("activityModalOpen", False)
            _pump(app)
            check("今日已阅后角标与横幅仍保持可见",
                  bool(nav_badge.property("visible")) is True and bool(banner.property("visible")) is True)

            # 同批再次自动检测不重复弹
            bridge._maybe_remind_ending_soon(live_doc)
            _pump(app)
            check("今日已阅后同批不重复弹窗", bool(root.property("activityModalOpen")) is False)

            # 手动点「弹窗查看」可主动弹出
            bridge.openActivityReminderModal()
            _pump(app)
            check("手动弹窗查看可再次打开弹窗", bool(root.property("activityModalOpen")) is True)

            # 过滤社区帖：3 -> 2
            bridge.setActivityExcludeCommunity(True)
            _pump(app)
            check("开启社区帖屏蔽后角标降为 2", bridge.activityAlertCount == 2)

            # 逐条忽略剩余 2 项：角标归零、弹窗自动关闭、横幅隐藏
            bridge.ignoreActivity(ga.activity_key(live_doc["activities"][0]))
            bridge.ignoreActivity(ga.activity_key(live_doc["activities"][1]))
            _pump(app)
            check("全部忽略后角标归零且弹窗自动关闭",
                  bridge.activityAlertCount == 0
                  and bool(root.property("activityModalOpen")) is False
                  and bool(nav_badge.property("visible")) is False
                  and bool(banner.property("visible")) is False,
                  f"count={bridge.activityAlertCount} modal={root.property('activityModalOpen')} badge={nav_badge.property('visible')} banner={banner.property('visible')}")

            # 切到活动页并加载，验证页内控件无报错
            bridge.switchView("activities")
            end_t = _time.time() + 6.0
            while _time.time() < end_t:
                app.processEvents()
                if bool(root.property("activitiesEverLoaded")):
                    break
                _time.sleep(0.01)
            check("ActivitiesView 加载完成", bool(root.property("activitiesEverLoaded")) is True)
            check("ActivitiesView 天数与屏蔽控件存在",
                  root.findChild(QObject, "remindDaysSelect") is not None
                  and root.findChild(QObject, "excludeCommunityCheck") is not None)

            # 调大天数窗口到 7 天，并恢复忽略项
            bridge.setActivityRemindDays(7)
            bridge.clearIgnoredActivities()
            _pump(app)
            check("7 天窗口+恢复忽略后计数回到 3（社区仍屏蔽）",
                  bridge.activityAlertCount == 3, f"got {bridge.activityAlertCount}")

            # ── 按游戏筛选 + 数据源胶囊联动 + 关键词搜索（含简称别名）──
            def _qval(v):
                return v.toVariant() if hasattr(v, "toVariant") else v

            act_root = root.findChild(QObject, "activitiesRoot")
            search_input = root.findChild(QObject, "activitySearchInput")
            game_flow = _wait_visual(app, root, "gameFilterFlow", timeout=3.0)
            src_ys = _wait_visual(app, root, "sourcePill_原神", timeout=2.0)
            game_pill_ww = _wait_visual(app, root, "gameFilterPill_鸣潮", timeout=2.0)
            check("ActivitiesView 按游戏筛选与搜索控件就绪",
                  act_root is not None
                  and search_input is not None
                  and game_flow is not None
                  and src_ys is not None
                  and game_pill_ww is not None)

            avail = _qval(act_root.property("availableGames")) or []
            check("availableGames 合并来源与活动游戏并按固定顺序排列",
                  avail == ["原神", "崩坏：星穹铁道", "鸣潮"],
                  f"got {avail}")

            # 仅按游戏筛选：原神（社区帖屏蔽下共 2 条：1 条紧急 + 1 条已结束旧活动）
            act_root.toggleGameFilter("原神")
            _pump(app)
            ys_items = _qval(act_root.property("filteredActivities")) or []
            ys_urg = _qval(act_root.property("urgencySummary")) or {}
            ys_gdata = _qval(act_root.property("gameFilterData")) or {}
            check("切换按游戏筛选仅保留原神活动且紧急度分面联动",
                  act_root.property("gameFilter") == "原神"
                  and len(ys_items) == 2
                  and all(it.get("game") == "原神" for it in ys_items)
                  and ys_urg.get("total") == 2
                  and ys_urg.get("urgent") == 1
                  and ys_gdata.get("total") == 4,
                  f"items={ys_items} urg={ys_urg} gdata={ys_gdata}")

            # 再次点击同游戏取消筛选
            act_root.toggleGameFilter("原神")
            _pump(app)
            check("再次切换同游戏恢复全部",
                  act_root.property("gameFilter") == "all"
                  and len(_qval(act_root.property("filteredActivities")) or []) == 4)

            # 关键词搜索（含简称别名：「星铁」命中「崩坏：星穹铁道」）
            search_input.setProperty("text", "星铁")
            _pump(app)
            sr_items = _qval(act_root.property("filteredActivities")) or []
            check("关键词搜索支持游戏别名匹配崩坏：星穹铁道",
                  act_root.property("searchQuery") == "星铁"
                  and len(sr_items) == 1
                  and sr_items[0].get("game") == "崩坏：星穹铁道",
                  f"got {sr_items}")

            # 无匹配结果后 resetFilters() 一次性清空三类筛选
            search_input.setProperty("text", "绝对不会命中的关键词xyz")
            act_root.toggleGameFilter("鸣潮")
            act_root.setProperty("urgencyFilter", "urgent")
            _pump(app)
            check("空命中组合筛选返回空列表",
                  len(_qval(act_root.property("filteredActivities")) or []) == 0)
            act_root.resetFilters()
            _pump(app)
            check("resetFilters 清空游戏/紧急度/搜索词并恢复全部",
                  act_root.property("gameFilter") == "all"
                  and act_root.property("urgencyFilter") == "all"
                  and act_root.property("searchQuery") == ""
                  and search_input.property("text") == ""
                  and len(_qval(act_root.property("filteredActivities")) or []) == 4)

            # 已忽略视图下同样支持按游戏筛选
            bridge.ignoreActivity(ga.activity_key(live_doc["activities"][0]))
            _pump(app)
            act_root.setProperty("urgencyFilter", "ignored")
            act_root.toggleGameFilter("原神")
            _pump(app)
            check("已忽略列表支持按原神筛选",
                  len(_qval(act_root.property("filteredActivities")) or []) == 1)
            act_root.toggleGameFilter("鸣潮")
            _pump(app)
            check("已忽略列表切到无忽略游戏为空",
                  len(_qval(act_root.property("filteredActivities")) or []) == 0)
            act_root.resetFilters()
            bridge.clearIgnoredActivities()
            _pump(app)

            check("QML 运行期零相关警告/错误", qml_errors == [], f"errors={qml_errors}")

            engine.deleteLater()
            del engine

    print()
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
