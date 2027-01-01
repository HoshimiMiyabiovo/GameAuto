# -*- coding: utf-8 -*-
"""「上次运行」卡片失败人话原因 + 看截图 回归（2027-01-01）。

背景：用户贴出「上次运行 · 部分失败」卡片问「日志谁看得懂？」「你倒是把卡片改了啊」——
失败行只显示一个「失败」，原因得自己去翻 auto_runner.log。现在失败行直接写人话
（聚合任务每站一行）并给出当轮失败截图入口。

覆盖：
1. humanize_failure：滑块 / 公告弹窗 / N 秒内未见 / 找不到 / 超时 / 兜底 的人话映射；
2. build_failure_digest + WorkflowDB.query_flow_failures_between：临时库构造
   WoolFlow 聚合行 + 子站带图记录 → 每个失败站一行人话 + 截图文件；
   单游戏失败、窗口外为空、空 app_key / 库路径异常都不抛；
3. 今日历史种子 _seed_last_run_from_today：失败项带 reason/shots，已完成项不带；
4. _BridgeBatchObserver.on_app_finished：实时运行失败项带 reason/shots；
5. QML 离屏：注入 last_run_summary 后 lastRunReason_WoolFlow / lastRunShot_WoolFlow_*
   渲染出人话与截图按钮，且零 QML 错误。

跑法：.venv\\Scripts\\python.exe tests\\suite_last_run_reason_20270101.py
"""

from __future__ import annotations

import contextlib
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FAILURES = []
DAY_KEY = "2033-05-18"  # 假日期，远离真实运行日

_MINIMAX_ERR = (
    "[MINIMAX] 步骤失败: 日志确认签到 (MiniMax 有 signin/config+status，但始终没有 "
    "signin/claim；公告弹窗（更新已来/立即体验）仍在场，遮罩把点击吞了)"
)
_RACCOON_ERR = (
    "[RACCOON] 步骤失败: 领取每日积分（含安全验证交接） (点击「领取积分」后弹出了"
    "安全验证（阿里云滑块），等 60s 内未检测到到账)"
)
_WPSLINGXI_ERR = (
    "[WPSLINGXI] 步骤失败: 领取 WPS 灵犀每日智点 (「灵犀成长计划」页 30s 内未见"
    "「每日登录奖励」可领/已领状态（未登录/页面未加载/活动下线都可能）)"
)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _day_base() -> float:
    return time.mktime(time.strptime(DAY_KEY, "%Y-%m-%d")) + 3600.0


def _tmp_db_path(tag: str) -> Path:
    base = PROJECT_ROOT / ".temp"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"last_run_reason_{tag}_{os.getpid()}_{int(time.time() * 1000)}.sqlite3"


def _cleanup(path: Path) -> None:
    for sfx in ("", "-wal", "-shm"):
        with contextlib.suppress(Exception):
            Path(str(path) + sfx).unlink()


def _seed_db(db_path: Path) -> float:
    """写一组和 2027-01-01 实机同构的记录：WoolFlow 聚合行 + 3 个失败子站 + 1 个单游戏失败。"""
    from game_auto.storage.workflow_db import WorkflowDB

    base = _day_base()
    db = WorkflowDB(str(db_path))
    # 窗口外的旧 RACCOON 记录（duration 窗口外，不能当成这轮子站明细）
    db.record_flow_failure(dict(
        ts=base - 1800, date_key=DAY_KEY, flow_key="RACCOON", game_key="", step="旧记录",
        error="[RACCOON] 步骤失败: 旧记录 (已到账)", image_path="stale.jpg",
    ))
    db.record_flow_failure(dict(
        ts=base + 100, date_key=DAY_KEY, flow_key="MINIMAX", game_key="", step="日志确认签到",
        error=_MINIMAX_ERR, image_path="minimax_ocr.jpg",
    ))
    db.record_flow_failure(dict(
        ts=base + 200, date_key=DAY_KEY, flow_key="RACCOON", game_key="",
        step="领取每日积分（含安全验证交接）", error=_RACCOON_ERR, image_path="raccoon_ocr.jpg",
    ))
    db.record_flow_failure(dict(
        ts=base + 300, date_key=DAY_KEY, flow_key="WPSLINGXI", game_key="",
        step="领取 WPS 灵犀每日智点", error=_WPSLINGXI_ERR, image_path="wpslingxi_ocr.jpg",
    ))
    db.record_flow_failure(dict(
        ts=base + 700, date_key=DAY_KEY, flow_key="WoolFlow", game_key="WoolFlow",
        step="薅羊毛集合流程",
        error="MINIMAX ❌ WORKBUDDY ✅ TRAE ✅ RACCOON ❌ DOUBAOWORK ✅ WPSLINGXI ❌",
        image_path="",
        extra={"duration_sec": 650, "kind": "script_task"},
    ))
    # 聚合行之后的下一轮记录（聚合行 +2s 之后的窗口外，不能顶替这轮子站明细）
    db.record_flow_failure(dict(
        ts=base + 720, date_key=DAY_KEY, flow_key="RACCOON", game_key="", step="下一轮",
        error="[RACCOON] 步骤失败: 下一轮 (弹出了安全验证（滑块）)", image_path="next.jpg",
    ))
    db.record_flow_failure(dict(
        ts=base + 900, date_key=DAY_KEY, flow_key="WutheringWaves", game_key="wuwa",
        step="ok-ww", error="Daily Task: Please start in game world and in team!",
        image_path="",
    ))
    return base


def test_humanize_failure():
    print("[1] humanize_failure 人话映射")
    from game_auto.services.failure_digest import humanize_failure

    check("滑块验证",
          humanize_failure("RACCOON", "领取每日积分（含安全验证交接）", _RACCOON_ERR)
          == "弹出了滑块验证，要你手动拖一下",
          humanize_failure("RACCOON", "领取每日积分（含安全验证交接）", _RACCOON_ERR))
    mm = humanize_failure("MINIMAX", "日志确认签到", _MINIMAX_ERR)
    check("公告弹窗带弹窗名",
          "公告弹窗关不掉" in mm and "更新已来/立即体验" in mm, mm)
    check("30s 内未见 → 等了 30 秒没等到锚点",
          humanize_failure("WPSLINGXI", "领取 WPS 灵犀每日智点", _WPSLINGXI_ERR)
          == "等了 30 秒，没等到「每日登录奖励」",
          humanize_failure("WPSLINGXI", "领取 WPS 灵犀每日智点", _WPSLINGXI_ERR))
    r40 = humanize_failure(
        "RACCOON", "领取每日积分", "左下角 40s 内未发现「今日积分待领取」卡片，无法确认已领取状态"
    )
    check("40s 内未发现 → 等了 40 秒没等到锚点", r40 == "等了 40 秒，没等到「今日积分待领取」", r40)
    check("未匹配模板 → 没找到按钮",
          humanize_failure("SCNET", "等待 SCNet 主界面", "未匹配模板/OCR（超过重试上限）")
          == "页面上没找到要点的按钮")
    check("超时 → 等超时了", humanize_failure("GenshinImpact", "timeout", "等待超时") == "等超时了")
    check("不认识的报错兜底成「卡在步骤名」",
          humanize_failure("wuwa", "ok-ww", "Daily Task: Please start in game world")
          == "卡在「ok-ww」")
    check("空报错也给步骤名兜底",
          humanize_failure("WoolFlow", "薅羊毛集合流程", "") == "卡在「薅羊毛集合流程」")


def test_digest_with_temp_db():
    print("[2] build_failure_digest（临时库）")
    from game_auto.services.failure_digest import build_failure_digest

    db_path = _tmp_db_path("digest")
    try:
        base = _seed_db(db_path)
        with mock.patch("game_auto.settings.paths.WORKFLOW_DB_PATH", str(db_path)):
            # 2a. 区间查询：只回 [since, until] 内的行，按 ts 倒序
            from game_auto.storage.workflow_db import WorkflowDB
            rows = WorkflowDB(str(db_path)).query_flow_failures_between(base, base + 250)
            check("query_flow_failures_between 只回区间内且倒序",
                  [r["flow_key"] for r in rows] == ["RACCOON", "MINIMAX"],
                  str([(r["flow_key"], r["ts"] - base) for r in rows]))
            check("query_flow_failures_between 解码 extra/ocr_texts",
                  isinstance(rows[0].get("extra"), dict) and isinstance(rows[0].get("ocr_texts"), list))

            # 2b. 薅羊毛聚合：每个失败站一行人话 + 对应当轮截图
            d = build_failure_digest("WoolFlow", since_ts=base, until_ts=base + 1000)
            lines = str(d.get("reason") or "").splitlines()
            check("聚合失败出 3 行（MINIMAX / RACCOON / WPSLINGXI）",
                  len(lines) == 3
                  and lines[0].startswith("MINIMAX：")
                  and lines[1].startswith("RACCOON：")
                  and lines[2].startswith("WPSLINGXI："),
                  str(lines))
            check("聚合原因是人话不是原始报错",
                  "公告弹窗关不掉" in lines[0] and "滑块验证" in lines[1]
                  and "等了 30 秒，没等到「每日登录奖励」" in lines[2], str(lines))
            shots = d.get("shots") or []
            check("截图按站点给出且取当轮记录（不是旧/下一轮）",
                  [(s.get("label"), s.get("image")) for s in shots]
                  == [
                      ("MINIMAX", "minimax_ocr.jpg"),
                      ("RACCOON", "raccoon_ocr.jpg"),
                      ("WPSLINGXI", "wpslingxi_ocr.jpg"),
                  ],
                  str(shots))

            # 2c. 单游戏失败：最新一条归属记录 + 无人话截图时不带 shots
            w = build_failure_digest("wuwa", since_ts=base, until_ts=base + 1000)
            check("单游戏失败兜底到「卡在 ok-ww」",
                  w == {"reason": "卡在「ok-ww」"}, str(w))

            # 2d. 窗口外 / 空 key / 无记录 → 空 dict，不抛
            check("窗口外返回空",
                  build_failure_digest("WoolFlow", since_ts=base + 5000, until_ts=base + 6000) == {})
            check("空 app_key 返回空", build_failure_digest("", since_ts=base) == {})
            check("无记录任务返回空",
                  build_failure_digest("genshin", since_ts=base, until_ts=base + 1000) == {})
    finally:
        _cleanup(db_path)

    # 2e. 库路径异常（父路径是文件）→ 吞掉返回空
    bad = PROJECT_ROOT / ".temp" / f"last_run_reason_notadir_{os.getpid()}.tmp"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("x", encoding="utf-8")
    try:
        with mock.patch("game_auto.settings.paths.WORKFLOW_DB_PATH", str(bad / "sub.sqlite3")):
            check("库路径异常时返回空且不抛",
                  build_failure_digest("WoolFlow", since_ts=_day_base()) == {})
    finally:
        with contextlib.suppress(Exception):
            bad.unlink()


def test_seed_last_run():
    print("[3] 今日历史种子 _seed_last_run_from_today")
    from game_auto.services.daily_progress_tracker import DailyTaskRecord, GameDailyRecord
    from game_auto.ui.bridge_views.overview import _seed_last_run_from_today

    db_path = _tmp_db_path("seed")
    try:
        _seed_db(db_path)
        wool = GameDailyRecord(
            game_key="WoolFlow", game_name="薅羊毛集合",
            tasks=[DailyTaskRecord(
                task_key="script_薅羊毛集合流程", task_name="薅羊毛集合流程",
                source="script", status="failed", message="MINIMAX ❌ RACCOON ❌ WPSLINGXI ❌",
            )],
        )
        ok = GameDailyRecord(
            game_key="genshin", game_name="原神",
            tasks=[DailyTaskRecord(
                task_key="script_原神", task_name="原神", source="script",
                status="success", message="",
            )],
        )
        with mock.patch("game_auto.settings.paths.WORKFLOW_DB_PATH", str(db_path)):
            seed = _seed_last_run_from_today({"WoolFlow": wool, "genshin": ok}, DAY_KEY)
        items = {it["app_key"]: it for it in (seed or {}).get("items", [])}
        wool_item = items.get("WoolFlow") or {}
        ok_item = items.get("genshin") or {}
        check("种子失败项带人话原因与 3 张截图",
              wool_item.get("state") == "失败"
              and "MINIMAX：" in str(wool_item.get("reason") or "")
              and len(wool_item.get("shots") or []) == 3,
              str(wool_item))
        check("种子已完成项不带 reason/shots",
              ok_item.get("state") == "已完成" and "reason" not in ok_item and "shots" not in ok_item,
              str(ok_item))
        check("种子状态仍按失败数判 partial",
              (seed or {}).get("status") == "partial", str((seed or {}).get("status")))
    finally:
        _cleanup(db_path)


def test_observer_finish():
    print("[4] _BridgeBatchObserver.on_app_finished 实时失败条目")
    from game_auto.ui.bridge_views.automation import _BridgeBatchObserver

    class _Coord:
        def note_progress(self):
            pass

        def buffer_task_lines(self, lines):
            pass

    class _Bridge:
        def __init__(self):
            self.events = []
            self._current_run_trace = {
                "started_at": "18:00", "finished_at": "", "trigger": "手动运行",
                "status": "running", "items": [], "starts": {}, "wall_starts": {},
            }

        def emit_event(self, kind, **payload):
            self.events.append((kind, payload))

        def _post_run(self):
            return _Coord()

        def _handle_update_retry_result(self, result):
            pass

    db_path = _tmp_db_path("observer")
    try:
        base = _seed_db(db_path)
        b = _Bridge()
        obs = _BridgeBatchObserver(b)
        with mock.patch("game_auto.settings.paths.WORKFLOW_DB_PATH", str(db_path)), \
             mock.patch("game_auto.settings.get_app_display_name", lambda k: "薅羊毛集合"), \
             mock.patch("game_auto.services.failure_digest.time",
                        SimpleNamespace(time=lambda: base + 1000.0)):
            obs.on_app_started("WoolFlow", "", "薅羊毛集合")
            b._current_run_trace["wall_starts"]["WoolFlow"] = base - 1.0
            obs.on_app_finished(SimpleNamespace(
                app_key="WoolFlow", state="failed", success=False,
                display_name="薅羊毛集合", message="MINIMAX ❌ RACCOON ❌ WPSLINGXI ❌",
                report_lines=[],
            ))
            obs.on_app_started("genshin", "", "原神")
            b._current_run_trace["wall_starts"]["genshin"] = base - 1.0
            obs.on_app_finished(SimpleNamespace(
                app_key="genshin", state="success", success=True,
                display_name="原神", message="", report_lines=[],
            ))
        items = {it["app_key"]: it for it in b._current_run_trace["items"]}
        wool_item = items.get("WoolFlow") or {}
        ok_item = items.get("genshin") or {}
        check("实时失败项带 reason + shots",
              "MINIMAX：" in str(wool_item.get("reason") or "")
              and len(wool_item.get("shots") or []) == 3,
              str(wool_item))
        check("实时成功项不带 reason",
              ok_item.get("state") == "已完成" and "reason" not in ok_item, str(ok_item))
        summaries = [p["data"] for k, p in b.events if k == "last_run_summary"]
        check("last_run_summary 事件里带上了 reason",
              bool(summaries) and any("reason" in it for it in summaries[-1].get("items", [])),
              str(summaries[-1] if summaries else None))
    finally:
        _cleanup(db_path)


def test_qml_last_run_card():
    print("[5] QML 离屏：失败行人话 + 看截图按钮")
    try:
        from PySide6.QtCore import QObject, QUrl, QtMsgType, qInstallMessageHandler
        from PySide6.QtQml import QQmlApplicationEngine
        from PySide6.QtQuick import QQuickItem
        from PySide6.QtWidgets import QApplication
        from pyhuskarui.husapp import HusApp
        from game_auto.ui.bridge import UiBridge
        from game_auto.ui.theme import apply_tokens_to_engine
    except ImportError as exc:
        print(f"  SKIP QML 离屏（PySide6/pyhuskarui 不可用: {exc}）")
        return

    qml_errors = []

    def _msg_handler(mode, ctx, msg):
        text = str(msg or "")
        if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            low = text.lower()
            if any(k in low for k in (
                "referenceerror", "typeerror", "unable to assign", "cannot assign",
                "syntax error", "is not a type", "cannot load library",
                "automationview", "lastrun",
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

    def _find_visual(name):
        found = root.findChild(QObject, name)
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
        return _walk(root.contentItem()) if hasattr(root, "contentItem") else None

    def _pump(seconds=0.1):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    card = _find_visual("lastRunCard")
    end = time.time() + 6.0
    while time.time() < end and card is None:
        app.processEvents()
        time.sleep(0.01)
        card = _find_visual("lastRunCard")
    check("上次运行卡片就绪", card is not None)
    _pump(0.5)  # 先让启动期的 overview 异步快照回灌完，再注入测试摘要
    bridge.emit_event("last_run_summary", data={
        "started_at": "18:00",
        "finished_at": "18:11",
        "trigger": "手动运行",
        "status": "partial",
        "items": [
            {
                "app_key": "WoolFlow", "display_name": "薅羊毛集合", "state": "失败",
                "elapsed_sec": 701,
                "reason": "MINIMAX：「更新已来/立即体验」公告弹窗关不掉，把点击挡住了\n"
                          "RACCOON：弹出了滑块验证，要你手动拖一下",
                "shots": [
                    {"label": "MINIMAX", "image": "20270101_180114_ocr.jpg"},
                    {"label": "RACCOON", "image": "20270101_180737_ocr.jpg"},
                ],
            },
            {
                "app_key": "genshin", "display_name": "原神", "state": "已完成",
                "elapsed_sec": 120,
            },
        ],
    })
    _pump(0.3)
    reason = _find_visual("lastRunReason_WoolFlow")
    rtext = str(reason.property("text") or "") if reason is not None else ""
    check("失败行渲染出人话原因（两站）",
          reason is not None and "MINIMAX：" in rtext and "RACCOON：" in rtext, rtext)
    check("原因行可见", reason is not None and bool(reason.property("visible")) is True)
    shot0 = _find_visual("lastRunShot_WoolFlow_0")
    shot1 = _find_visual("lastRunShot_WoolFlow_1")
    check("失败行给出截图按钮（MINIMAX / RACCOON）",
          shot0 is not None and shot1 is not None,
          f"shot0={shot0 is not None} shot1={shot1 is not None}")
    if shot0 is not None and shot1 is not None:
        check("截图按钮文案带站点名",
              "MINIMAX 截图" in str(shot0.property("text") or "")
              and "RACCOON 截图" in str(shot1.property("text") or ""),
              f"{shot0.property('text')} / {shot1.property('text')}")
    done_reason = _find_visual("lastRunReason_genshin")
    check("已完成行不显示原因文本",
          done_reason is None or bool(done_reason.property("visible")) is False)
    check("QML 运行期零错误/警告", qml_errors == [], str(qml_errors[:5]))
    engine.deleteLater()
    del engine


def main() -> int:
    test_humanize_failure()
    test_digest_with_temp_db()
    test_seed_last_run()
    test_observer_finish()
    test_qml_last_run_card()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
