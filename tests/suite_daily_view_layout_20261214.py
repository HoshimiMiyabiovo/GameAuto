# -*- coding: utf-8 -*-
"""每日进度页宽屏多列布局回归（2026-12-14，2026-12-17 随下半区重排更新）。

锁定：
1. 宽屏（视图宽 1647 ≈ 1920 窗口）游戏结果卡按 3 列铺开、列宽一致、列间
   估算高度均衡；中宽（1127）2 列、窄窗口（587）1 列，窗口缩放可即时响应；
2. 完成率统计 / 历史回看都是全宽卡上下排（不再半宽并排 + 等高把短的一侧
   拉成大片白板），统计行宽屏 3 列 / 窄屏 1 列，历史回看游戏按列铺开，
   默认日期（昨天）到达后自动回看；
3. 三张 HusCard 标题（完成率统计 / 历史回看 / 最近失败记录）真实渲染——
   HusCard.title 只在默认 contentItem 的 titleDelegate 里渲染，自定义
   contentItem 会把标题整块替换掉（2026-12-17 截图事故）；
4. 最近失败记录明细多列铺开（2 条失败并排 2 列）；
5. 离屏实例化全程无 QML 报错/递归重排/Binding loop 警告；
6. buildStatusText 汇总口径（占位卡/完成/失败/未完成计数）未被改版破坏。

跑法：.venv\\Scripts\\python.exe tests\\suite_daily_view_layout_20261214.py
"""

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


def _t(name, status="success", msg="", cur=None, tot=None, **kw):
    d = {"task_key": name, "task_name": name, "status": status, "message": msg}
    if cur is not None:
        d["current"] = cur
        d["total"] = tot
    d.update(kw)
    return d


GAMES = [
    {
        "game_key": "endfield", "game_name": "终末地", "completion_state": "failed",
        "progress_percent": 100, "progress_source": "script", "uid": "100000001",
        "tasks": [t for t in (
            [_t(f"任务{i}", msg="成功") for i in range(15)]
            + [_t("体力", cur=71, tot=360, msg="71/360"),
               _t("日活跃", cur=100, tot=100, msg="100/100")]
        )],
        "errors": ["造装备: 未找到制作按钮，任务失败"],
    },
    {
        "game_key": "genshin", "game_name": "原神", "completion_state": "completed",
        "progress_percent": 100, "progress_source": "script", "uid": "100000002",
        "tasks": [_t("签到", status="already", msg="签到成功。", is_sign_task=True),
                  _t("每日委托奖励", msg="领取成功"),
                  _t("探索派遣", msg="已完成")],
        "errors": [],
    },
    {
        "game_key": "honkai_sr", "game_name": "崩坏：星穹铁道", "completion_state": "completed",
        "progress_percent": 100, "progress_source": "script", "uid": "100000003",
        "tasks": [_t("签到", status="already", msg="签到成功。", is_sign_task=True),
                  _t("副本战斗（开拓力）", msg="已结算"),
                  _t("每日实训", msg="每日实训已完成"),
                  _t("邮件", msg="邮件奖励已领取"),
                  _t("余烬兑换", status="skipped", msg="本月份额已用完"),
                  _t("活跃度", cur=500, tot=500, msg="500/500")],
        "errors": [],
    },
    {
        "game_key": "yinyuan", "game_name": "因缘精灵", "completion_state": "completed",
        "progress_percent": 100, "progress_source": "script", "uid": "100000004",
        "tasks": [_t("ok-hna", msg="成功"),
                  _t("今日活跃", cur=500, tot=500, msg="500/500"),
                  _t("帮会助力/战令", msg="奖励页+任务页一键领取完成"),
                  _t("每日目标", msg="领取 3 条")],
        "errors": [],
    },
    {
        "game_key": "zzz", "game_name": "绝区零", "completion_state": "completed",
        "progress_percent": 100, "progress_source": "activity", "uid": "100000005",
        "tasks": [_t("签到", status="already", msg="签到成功。", is_sign_task=True),
                  _t("活跃度", cur=100, tot=100, msg="100/100"),
                  _t("丽都周纪", msg="已完成")],
        "errors": [],
    },
    {
        "game_key": "wuwa", "game_name": "鸣潮", "completion_state": "pending",
        "progress_percent": 60, "progress_source": "script", "uid": "100000006",
        "tasks": [_t("签到", status="already", msg="签到成功。", is_sign_task=True),
                  _t("活跃度", cur=0, tot=100, msg="未采集", extra={"stale": True}),
                  _t("每日委派", status="pending", msg="等待执行"),
                  _t("凝素领域", status="pending", msg="等待执行")],
        "errors": [],
    },
    {
        "game_key": "nikki", "game_name": "无限暖暖", "completion_state": "completed",
        "progress_percent": 100, "progress_source": "script", "uid": "100000007",
        "tasks": [_t("签到", status="already", msg="签到成功。", is_sign_task=True),
                  _t("每日祈愿", msg="已完成")],
        "errors": [],
    },
    {
        "game_key": "baijing", "game_name": "白荆回廊", "completion_state": "pending",
        "progress_percent": 15, "progress_source": "activity", "uid": "100000008",
        "tasks": [_t("签到", status="already", msg="签到成功。", is_sign_task=True),
                  _t("活跃度", cur=15, tot=100, msg="活跃度 15/100"),
                  _t("日常任务", cur=2, tot=15, msg="日常任务 2/15"),
                  _t("联合训练场", status="pending", msg="待执行")],
        "errors": [],
    },
]

PROGRESS = {"date_key": "2026-12-13", "games": GAMES}

STATS = {
    "ok": True, "days": 30, "date_from": "2026-11-14", "date_to": "2026-12-13",
    "stats": [
        {"game_key": g["game_key"], "game_name": g["game_name"],
         "completion_rate": 100, "days_recorded": 30, "days_completed": 30, "days_unknown": 0}
        for g in GAMES
    ],
}

HISTORY = {
    "ok": True, "date_key": "2026-12-12", "message": "",
    "games": [
        {"game_key": "genshin", "game_name": "原神", "completion_state": "completed",
         "progress_percent": 100, "tasks": [{"task_name": "每日委托奖励", "total": 4, "message": "4/4"}]},
        {"game_key": "baijing", "game_name": "白荆回廊", "completion_state": "pending",
         "progress_percent": 40, "tasks": [{"task_name": "活跃度", "total": 100, "message": "40/100"}]},
    ],
}

FAILURES_MOCK = {
    "days": 7, "error": "",
    "summary": [
        {"flow_key": "GENSHIN_DAILY", "step": "识别委托按钮", "fail_count": 3, "has_image": True},
        {"flow_key": "EF_DAILY", "step": "造装备", "fail_count": 2, "has_image": True},
    ],
    "items": [
        {"time_text": "2026-12-13 08:12", "flow_key": "EF_DAILY", "step": "造装备",
         "game_key": "endfield", "error": "未找到制作按钮，任务失败",
         "ocr_texts": ["帝江号", "装备制作"], "image_url": "", "hwnd": 0},
        {"time_text": "2026-12-12 21:40", "flow_key": "GENSHIN_DAILY", "step": "识别委托按钮",
         "game_key": "genshin", "error": "模板匹配超时（8s）",
         "ocr_texts": ["每日委托", "领取奖励"], "image_url": "", "hwnd": 0},
    ],
}


def build_qml_env():
    from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickView
    from pyhuskarui.husapp import HusApp
    import pyhuskarui.qml_rc  # noqa: F401
    import pyhuskarui.resources_rc  # noqa: F401
    import pyhuskarui.shaders_rc  # noqa: F401

    messages = []

    class StubBridge(QObject):
        dailyProgressChanged = Signal(str)
        dailyDatesChanged = Signal(str)
        dailyHistoryChanged = Signal(str)
        dailyStatsChanged = Signal(str)
        flowFailuresChanged = Signal(str)
        statusTitleChanged = Signal()

        def __init__(self):
            super().__init__()
            self.history_requested = []

        @Property(str, notify=statusTitleChanged)
        def statusTone(self):
            return "idle"

        @Slot()
        def loadDailyProgress(self):
            pass

        @Slot()
        def loadDailyDates(self):
            pass

        @Slot(int)
        def loadDailyStats(self, days):
            pass

        @Slot(int)
        def loadRecentFlowFailures(self, days):
            pass

        @Slot(str)
        def checkDailyProgress(self, keys):
            pass

        @Slot(str)
        def loadDailyHistory(self, date):
            self.history_requested.append(date)

        @Slot(str)
        def openBaijingVerifyImage(self, url):
            pass

        @Slot(str)
        def openFlowFailureImage(self, url):
            pass

        @Slot()
        def openFlowFailureDir(self):
            pass

    qInstallMessageHandler(lambda mode, ctx, msg: messages.append(str(msg)))
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    view = QQuickView()
    HusApp.initialize(view.engine())
    qml_dir = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
    view.engine().addImportPath(str(qml_dir))
    view.engine().addImportPath(str(qml_dir / "components"))
    bridge = StubBridge()
    view.engine().rootContext().setContextProperty("bridge", bridge)
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setSource(QUrl.fromLocalFile(str(qml_dir / "views" / "DailyView.qml")))
    return app, view, bridge, messages


def pump(app, ms=250):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.004)


def scene_rect(item):
    from PySide6.QtCore import QPointF
    pt = item.mapToScene(QPointF(0, 0))
    return pt.x(), pt.y(), item.width(), item.height()


def visible_children(item):
    # Qt 6 Repeater 生成的列/卡片在 childItems() 里（QObject children() 查不到），
    # 过滤掉 0x0 的 QQuickRepeater 与不可见项。
    return [c for c in item.childItems()
            if c.isVisible() and c.width() > 0 and c.height() > 0]


def columns_of(grid):
    cols = visible_children(grid)
    cols.sort(key=lambda c: scene_rect(c)[0])
    return cols


def distinct_x(item):
    xs = []
    for c in visible_children(item):
        x = round(scene_rect(c)[0])
        if x not in xs:
            xs.append(x)
    return sorted(xs)


def collect_texts(item):
    out = []
    try:
        t = item.property("text")
        if isinstance(t, str) and t:
            out.append(t)
    except Exception:
        pass
    for ch in item.childItems():
        out.extend(collect_texts(ch))
    return out


def check_filter_pills(root, label, min_count=4):
    from PySide6.QtQuick import QQuickItem
    row = root.findChild(QQuickItem, "dailyFilterRow")
    if row is None:
        check(f"{label}：筛选栏存在", False, "dailyFilterRow 不存在")
        return
    # 排除 Repeater 占位节点，但不过滤 0 宽 Rectangle，以便真抓到 0 宽塌陷
    pills = [c for c in row.childItems()
             if c.isVisible() and "Repeater" not in c.metaObject().className()]
    pills.sort(key=lambda c: scene_rect(c)[0])
    check(f"{label}：筛选胶囊数量 ≥ {min_count}", len(pills) >= min_count, f"实际 {len(pills)}")
    if not pills:
        return
    sized_ok = all(
        p.implicitWidth() > 0 and p.implicitHeight() >= 20
        and p.width() >= p.implicitWidth() - 0.5
        and p.height() >= p.implicitHeight() - 0.5
        for p in pills
    )
    check(f"{label}：筛选胶囊具备有效 implicitSize 且未被压成 0 宽", sized_ok,
          f"sizes={[(round(p.width(),1), round(p.implicitWidth(),1), round(p.height(),1), round(p.implicitHeight(),1)) for p in pills]}")
    rects = [scene_rect(p) for p in pills]
    no_overlap = all(rects[i][0] + rects[i][2] <= rects[i + 1][0] + 0.5
                     for i in range(len(rects) - 1))
    check(f"{label}：相邻筛选胶囊无重叠", no_overlap,
          f"rects={[(round(x,1), round(w,1)) for x, y, w, h in rects]}")


def check_row_badges(root, label):
    # 验证卡片标题/任务行内的「流程」「附属」「仅展示」小标都具备有效 implicitWidth 且未被压成 0 宽
    bad = []
    found = set()

    def walk(item):
        try:
            t = item.property("text")
            if isinstance(t, str) and t in ("流程", "附属", "仅展示") and item.isVisible():
                badge = item.parentItem()
                if badge is not None and badge.isVisible():
                    found.add(t)
                    if badge.implicitWidth() <= 0 or badge.width() < badge.implicitWidth() - 0.5:
                        bad.append((t, round(badge.width(), 1), round(badge.implicitWidth(), 1)))
        except Exception:
            pass
        for ch in item.childItems():
            walk(ch)

    walk(root)
    check(f"{label}：卡片行内小标已渲染（流程/附属/仅展示）",
          {"流程", "附属", "仅展示"}.issubset(found), f"found={sorted(found)}")
    check(f"{label}：卡片行内小标具备有效 implicitWidth 且无 0 宽塌陷", not bad, f"bad={bad}")


def check_result_grid(root, expected_cols):
    from PySide6.QtQuick import QQuickItem
    grid = root.findChild(QQuickItem, "dailyResultsGrid")
    if grid is None:
        check(f"{expected_cols} 列：结果网格存在", False, "dailyResultsGrid 不存在")
        return
    cols = columns_of(grid)
    check(f"{expected_cols} 列：列数匹配", len(cols) == expected_cols,
          f"实际 {len(cols)} 列, 期望 {expected_cols}")
    if len(cols) != expected_cols:
        return
    widths = [scene_rect(c)[2] for c in cols]
    check(f"{expected_cols} 列：各列等宽", max(widths) - min(widths) <= 1.5,
          f"widths={widths}")
    cards_by_col = []
    for i, c in enumerate(cols):
        cards = visible_children(c)
        cards_by_col.append(cards)
        check(f"{expected_cols} 列：第 {i + 1} 列非空", len(cards) >= 1, f"cards={len(cards)}")
        cw = scene_rect(c)[2]
        cx = scene_rect(c)[0]
        ok_width = all(abs(scene_rect(card)[2] - cw) <= 1.5 for card in cards)
        ok_right = all(scene_rect(card)[0] + scene_rect(card)[2] <= cx + cw + 1.5 for card in cards)
        check(f"{expected_cols} 列：第 {i + 1} 列卡片撑满列宽且不出界", ok_width and ok_right,
              f"cw={cw} cards={[scene_rect(card) for card in cards]}")
    total_cards = sum(len(c) for c in cards_by_col)
    check(f"{expected_cols} 列：卡片总数 = 游戏数", total_cards == len(GAMES),
          f"{total_cards} vs {len(GAMES)}")
    if all(cards_by_col):
        bottoms = [max(scene_rect(card)[1] + scene_rect(card)[3] for card in cards)
                   for cards in cards_by_col]
        check(f"{expected_cols} 列：列间估算高度均衡（底部差 ≤ 240px）",
              max(bottoms) - min(bottoms) <= 240, f"bottoms={bottoms}")


def test_qml_offscreen():
    print("== QML 离屏实例化与响应式布局 ==")
    try:
        from PySide6.QtQuick import QQuickItem
        from PySide6.QtQml import QQmlEngine, QQmlExpression
    except ImportError as exc:
        print(f"  SKIP QML 离屏（PySide6/pyhuskarui 不可用: {exc}）")
        return

    try:
        app, view, bridge, messages = build_qml_env()
    except ImportError as exc:
        print(f"  SKIP QML 离屏（PySide6/pyhuskarui 不可用: {exc}）")
        return

    view.setWidth(1647)
    view.setHeight(955)
    view.show()
    pump(app, 350)

    root = view.rootObject()
    check("rootObject 已创建", root is not None)
    if root is None:
        print("  messages:", messages[:8])
        return

    root.setProperty("progressData", PROGRESS)
    root.setProperty("statsData", STATS)
    root.setProperty("historyData", HISTORY)
    root.setProperty("failuresData", FAILURES_MOCK)
    pump(app, 500)

    bad = [m for m in messages if any(k in m for k in (
        "TypeError", "ReferenceError", "Unable to assign", "recursive rearrange",
        "Binding loop", "is not a function", "Cannot assign", "is not defined"))]
    check("QML 无报错 / 递归重排 / Binding loop 警告", not bad, "; ".join(bad[:4]))

    # 汇总口径仍在 QML 侧（buildStatusText）
    expr = QQmlExpression(QQmlEngine.contextForObject(root), root, "buildStatusText()")
    status_txt = expr.evaluate() if not expr.hasError() else ""
    if isinstance(status_txt, tuple):
        status_txt = status_txt[0]
    check("buildStatusText 口径保持",
          status_txt == "2026-12-13 记录：8 款游戏，5 完成，1 失败，2 未完成",
          f"实际={status_txt!r}")

    # 宽屏 1647 → 3 列
    check_result_grid(root, 3)
    check_filter_pills(root, "宽屏 1647 初始")

    # 切换筛选态触发加粗与重排，胶囊仍不应塌陷或重叠
    for flt in ("completed", "failed", "pending", "all"):
        root.setProperty("statusFilter", flt)
        pump(app, 100)
        check_filter_pills(root, f"切换筛选 {flt}")

    # 默认日期到达后自动回看（卡片不留成空壳）
    import json as _json
    bridge.dailyDatesChanged.emit(_json.dumps(
        {"ok": True, "dates": ["2026-12-13", "2026-12-12"]}, ensure_ascii=False))
    pump(app, 150)
    check("日期列表到达后自动回看默认日期（昨天）",
          bridge.history_requested == ["2026-12-12"],
          f"requested={bridge.history_requested}")

    # 统计 / 历史回看：全宽上下排、各自按内容收缩（不再半宽并排等高拉出白板）
    stats = root.findChild(QQuickItem, "dailyStatsCard")
    hist = root.findChild(QQuickItem, "dailyHistoryCard")
    check("统计/历史两张信息卡存在", stats is not None and hist is not None)
    if stats is not None and hist is not None:
        sx, sy, sw, sh = scene_rect(stats)
        hx, hy, hw, hh = scene_rect(hist)
        check("统计/历史宽屏全宽上下排（同宽、历史在统计下方）",
              abs(sx - hx) <= 1.5 and abs(sw - hw) <= 1.5 and abs(sw - 1647) <= 2
              and hy > sy + sh - 2,
              f"stats=({sx:.0f},{sy:.0f},{sw:.0f},{sh:.0f}) hist=({hx:.0f},{hy:.0f},{hw:.0f},{hh:.0f})")
        check("历史回看按内容收缩、不被拉到与统计卡等高",
              hh < sh, f"stats_h={sh:.0f} hist_h={hh:.0f}")

    # 卡标题必须真渲染（HusCard.title 在自定义 contentItem 下不生效，2026-12-17）
    all_texts = collect_texts(root)
    for title in ("完成率统计", "历史回看", "最近失败记录"):
        check(f"卡片标题渲染：{title}", any(t == title for t in all_texts))

    # 统计行宽屏 3 列铺开；历史回看 2 款游戏铺成 2 列
    stats_grid = root.findChild(QQuickItem, "dailyStatsGrid")
    check("统计网格存在", stats_grid is not None)
    if stats_grid is not None:
        check("统计行宽屏 3 列铺开", len(distinct_x(stats_grid)) == 3,
              f"x={distinct_x(stats_grid)}")
    hist_grid = root.findChild(QQuickItem, "dailyHistoryGrid")
    check("历史回看网格存在", hist_grid is not None)
    if hist_grid is not None:
        check("历史回看 2 款游戏铺成 2 列", len(distinct_x(hist_grid)) == 2,
              f"x={distinct_x(hist_grid)}")

    # 失败明细多列铺开（2 条并排 2 列）
    fail_grid = root.findChild(QQuickItem, "dailyFailureGrid")
    check("失败明细网格存在", fail_grid is not None)
    if fail_grid is not None:
        fcols = columns_of(fail_grid)
        check("失败明细 2 条铺成 2 列", len(fcols) == 2, f"实际 {len(fcols)} 列")
        if len(fcols) == 2:
            r0 = scene_rect(visible_children(fcols[0])[0]) if visible_children(fcols[0]) else None
            r1 = scene_rect(visible_children(fcols[1])[0]) if visible_children(fcols[1]) else None
            check("失败明细两张卡左右并排、顶部对齐",
                  r0 is not None and r1 is not None and abs(r0[1] - r1[1]) <= 1.5 and r0[0] < r1[0],
                  f"r0={r0} r1={r1}")

    # 中宽 1127 → 2 列；统计行仍 3 列
    view.setWidth(1127)
    pump(app, 400)
    check_result_grid(root, 2)
    if stats_grid is not None:
        check("统计行中宽 1127 仍 3 列铺开", len(distinct_x(stats_grid)) == 3,
              f"x={distinct_x(stats_grid)}")

    # 窄窗口 587 → 1 列，统计行收成 1 列，统计/历史仍全宽上下排
    view.setWidth(587)
    pump(app, 400)
    check_result_grid(root, 1)
    if stats is not None and hist is not None:
        sx, sy, sw, sh = scene_rect(stats)
        hx, hy, hw, hh = scene_rect(hist)
        check("统计/历史窄屏全宽上下排", abs(sw - hw) <= 1.5 and hy > sy + sh - 2,
              f"stats=({sw:.0f},{sy:.0f},{sh:.0f}) hist=({hw:.0f},{hy:.0f})")
    if stats_grid is not None:
        check("统计行窄屏收成 1 列", len(distinct_x(stats_grid)) == 1,
              f"x={distinct_x(stats_grid)}")

    # 拉回宽屏仍恢复 3 列（绑定可逆，不是一次性）
    view.setWidth(1647)
    pump(app, 400)
    check_result_grid(root, 3)
    check_filter_pills(root, "拉回宽屏 1647")

    # 含独立流程项时（5 枚胶囊 + 流程/附属/仅展示小标）再次验证无塌陷无重叠
    games_with_wf = list(GAMES) + [
        {"game_key": "wf_demo", "game_name": "示例独立流程", "is_workflow": True,
         "completion_state": "completed", "progress_percent": 100,
         "tasks": [_t("执行", msg="成功")], "errors": []},
    ]
    root.setProperty("progressData", {"date_key": "2026-12-23", "games": games_with_wf})
    pump(app, 300)
    check_filter_pills(root, "含独立流程 5 胶囊", min_count=5)
    check_row_badges(root, "含独立流程")

    bad_end = [m for m in messages if any(k in m for k in (
        "TypeError", "ReferenceError", "Unable to assign", "recursive rearrange",
        "Binding loop", "is not a function", "Cannot assign", "is not defined"))]
    check("缩放往返全程无 QML 警告", not bad_end, "; ".join(bad_end[:4]))
    view.close()


def main():
    test_qml_offscreen()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
