"""更新补跑队列（服务层）回归（2026-12-12）。

背景：排队规则原先生长在 ``ui/bridge_views/scheduler.py::_schedule_update_retry``
里，依赖 bridge 的实例锁与模块全局，于是只有 GUI 宿主能写
``data/cache/update_retries.json``——WebUI / CLI 的开批前维护预检把维护中的
游戏剔除后只弹提示，不会像 GUI 那样排到开服后自动补跑。现在规则搬到
``services/update_retry_queue``：纯函数算 due / 造条目 / 合并快照，配合可注入
路径与锁的文件读写，三个入口各注入一份。

纯逻辑 + 临时目录，不联网、不动真实队列；GUI 转发段用 ``__new__`` 绕过
QApplication。断言：

  1. due 计算：开服已过 → now+5min；开服未来 → 开服 +5min；无开服时间 → None
  2. 条目构造：date 写应执行日（跨日不写创建日）；坏输入返回 None 而不是脏条目
  3. 合并快照：过期清理 / 同 app 同应执行日复用且保留 attempt / 跨日另起一条
  4. 落盘：写文件、同 app 重复排队仍一条、注入的锁真的用上
  5. 预检接线：``make_preflight_scheduler`` 注入后维护项进队列文件
  6. GUI 转发：``_schedule_update_retry`` 写 patch 后的模块级队列文件
  7. 三入口接线锚点：WebUI / CLI 源码里确实注入了同一个 scheduler

跑法：.venv\\Scripts\\python.exe tests\\suite_update_retry_queue_20261212.py
"""

import json
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.services import update_retry_queue as q  # noqa: E402
from game_auto.services.automation_batch import split_maintenance_targets  # noqa: E402

FAILURES = []

# 时区钉死 +08:00：业务口径一律 CN_TZ，用本地时区会让 CI 的 UTC 钟差一天
_CN = timezone(timedelta(hours=8))

# 日期随真实当天推导（同 suite_update_retry_crossday 口径）：写死某天到次日必挂
TODAY = datetime.now(_CN).strftime("%Y-%m-%d")
TOMORROW = (datetime.now(_CN) + timedelta(days=1)).strftime("%Y-%m-%d")
YESTERDAY = (datetime.now(_CN) - timedelta(days=1)).strftime("%Y-%m-%d")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def at(day: str, hm: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{hm}:00+08:00")


def state(open_at: datetime, version: str = "3.8") -> dict:
    return {
        "under_maintenance": True,
        "version": version,
        "title": "更新维护",
        "open_at": open_at.isoformat(timespec="seconds"),
        "open_at_dt": open_at,
    }


def read_queue(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_due():
    print("[1] due 计算：开服已过 / 开服未来 / 无开服时间")
    now = at(TODAY, "12:00")
    passed = q.compute_maintenance_due(state(at(TODAY, "11:00")), now)
    check("开服已过 → now+5min（不与正在跑的批次撞车）",
          passed == now + timedelta(minutes=q.MIN_LEAD_MIN), passed)
    future = q.compute_maintenance_due(state(at(TODAY, "18:00")), now)
    check("开服未来 → 开服 +5min",
          future == at(TODAY, "18:05"), future)
    check("无开服时间 → None", q.compute_maintenance_due({}, now) is None)
    check("info 为 None → None", q.compute_maintenance_due(None, now) is None)
    # naive 开服时间（无时区）按 CN 补齐，且不因 naive/aware 混比抛 TypeError；
    # 日期从 TODAY 推导，不写死某天（换日跑也不会红）
    naive = {"open_at_dt": at(TODAY, "11:00").replace(tzinfo=None)}
    check("naive 开服时间不抛、按 CN 补时区",
          q.compute_maintenance_due(naive, now) == now + timedelta(minutes=q.MIN_LEAD_MIN))


def test_entry():
    print("[2] 条目构造：date 写应执行日、坏输入返回 None")
    now = at(TODAY, "12:00")
    entry = q.build_maintenance_entry("WutheringWaves", "ok-ww", state(at(TODAY, "11:00")), now,
                                      source="preflight")
    check("due_at / date 对齐", entry["due_at"] == at(TODAY, "12:05").isoformat(timespec="seconds")
          and entry["date"] == TODAY, entry)
    check("attempt 从 0 起、上限 3", entry["attempt"] == 0 and entry["max_attempts"] == 3, entry)
    check("带上来源与版本", entry["source"] == "preflight" and entry["version"] == "3.8", entry)
    check("保留脚本选择", entry["script_choice"] == "ok-ww", entry)

    # 跨日：深夜排队、公告开服在次日 —— date 必须是次日（11-11 事故的根因）
    cross = q.build_maintenance_entry("GenshinImpact", None,
                                      state(at(TOMORROW, "06:00")), at(TODAY, "23:00"))
    check("跨日条目 date=应执行日", cross["date"] == TOMORROW, cross)

    check("app_key 空 → None",
          q.build_maintenance_entry("", None, state(at(TODAY, "11:00")), now) is None)
    check("无开服时间 → None",
          q.build_maintenance_entry("GenshinImpact", None, {}, now) is None)


def test_merge():
    print("[3] 合并快照：过期清理 / 同日复用 / 跨日另起")
    now = at(TODAY, "12:00")
    stale = {"app_key": "Other", "date": YESTERDAY,
             "due_at": f"{YESTERDAY}T11:05:00+08:00", "attempt": 1}
    same_day = {"app_key": "WutheringWaves", "date": TODAY,
                "due_at": f"{TODAY}T09:05:00+08:00", "attempt": 2,
                "max_attempts": 3, "created_at": f"{TODAY}T08:00:00+08:00"}
    entry = q.build_maintenance_entry("WutheringWaves", None,
                                      state(at(TODAY, "11:00")), now)
    kept, merged = q.merge_entry([stale, dict(same_day)], entry, now)
    check("过期残留被清掉", [e["app_key"] for e in kept] == ["WutheringWaves"], kept)
    check("同 app 同日复用旧条目", len(kept) == 1 and merged is kept[0], kept)
    check("保留已用掉的 attempt", merged["attempt"] == 2, merged)
    # 2026-12-23 改口径：created_at 是「这次排队发生在哪个会话」的凭据，重复排队
    # 必须刷新。沿用 08:00 会让新会话刚重排的队立刻被会话围栏判成上一会话遗留
    # （崩铁 11:05 补跑整天没执行、日志刷 611 遍）。
    check("created_at 刷新成本次排队时刻",
          merged["created_at"] == entry["created_at"] != same_day["created_at"],
          (merged.get("created_at"), entry.get("created_at")))
    check("attempt 水位不被刷新覆盖", merged["attempt"] == same_day["attempt"], merged)
    check("due_at 更新成新计算值",
          merged["due_at"] == entry["due_at"], merged)

    cross_old = {"app_key": "WutheringWaves", "date": TOMORROW,
                 "due_at": f"{TOMORROW}T11:05:00+08:00", "attempt": 2}
    kept2, merged2 = q.merge_entry([dict(cross_old)], entry, now)
    check("跨日不合并（另起一条）", len(kept2) == 2, kept2)
    check("新条目 attempt 独立从 0 起",
          merged2["attempt"] == 0 and merged2["date"] == TODAY, merged2)


def test_persist():
    print("[4] 落盘：写文件 / 重复排队仍一条 / 注入的锁真的用上")
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "update_retries.json"
        info = state(at(TODAY, "11:00"), version="3.8")
        held = []

        class TrackingLock:
            def __enter__(self):
                held.append("in")

            def __exit__(self, *exc):
                held.append("out")
                return False

        guard = TrackingLock()
        first = q.enqueue_maintenance_retry("WutheringWaves", None, info,
                                            path=path, now=at(TODAY, "12:00"), lock=guard)
        check("注入的锁被用于读改写", held == ["in", "out"], held)
        check("返回写入的条目", first is not None and first["app_key"] == "WutheringWaves", first)
        items = read_queue(path)
        check("文件里有一条", len(items) == 1, items)
        check("due_at 落盘", items[0]["due_at"] == at(TODAY, "12:05").isoformat(timespec="seconds"),
              items[0])

        q.enqueue_maintenance_retry("WutheringWaves", "ok-ww", info,
                                    path=path, now=at(TODAY, "12:10"))
        items = read_queue(path)
        check("重复排队仍只有一条", len(items) == 1, items)
        check("脚本选择被刷新", items[0]["script_choice"] == "ok-ww", items[0])

        no_open = q.enqueue_maintenance_retry("GenshinImpact", None, {}, path=path,
                                              now=at(TODAY, "12:10"))
        check("无开服时间不落盘", no_open is None and len(read_queue(path)) == 1)

        broken = Path(td) / "broken.json"
        broken.write_text("{ not a list", encoding="utf-8")
        check("损坏文件当空队列", q.load_entries(broken) == [])


def test_preflight_integration():
    print("[5] 预检接线：注入 scheduler 后维护项进队列")
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "update_retries.json"
        checked = []

        def fake_state(app_key):
            checked.append(app_key)
            if app_key == "ZenlessZoneZero":
                return state(at(TODAY, "11:00"))
            return None

        result = split_maintenance_targets(
            [("ZenlessZoneZero", None), ("WutheringWaves", "ok-ww"), ("XMFlow", None)],
            schedule_retry=q.make_preflight_scheduler(path=path, source="webui-preflight"),
            maintenance_state=fake_state,
        )
        check("维护项不进本批",
              [k for k, _ in result.runnable] == ["WutheringWaves", "XMFlow"], result.runnable)
        check("维护项进 deferred",
              [d["app_key"] for d in result.deferred] == ["ZenlessZoneZero"], result.deferred)
        check("独立流程不查维护状态", "XMFlow" not in checked, checked)
        items = read_queue(path)
        check("队列已落盘", len(items) == 1 and items[0]["app_key"] == "ZenlessZoneZero", items)
        check("来源标记写的是注入方", items[0]["source"] == "webui-preflight", items[0])


def test_gui_delegation():
    print("[6] GUI 转发：_schedule_update_retry 写模块级队列文件")
    try:
        from game_auto.ui.bridge_views import scheduler as sched
    except ImportError as exc:  # 缺 PySide6 时跳过而不是判红
        print(f"  SKIP 无 PySide6: {exc}")
        return
    original = sched.UPDATE_RETRY_FILE
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td) / "update_retries.json"
        sched.UPDATE_RETRY_FILE = tmp_path
        try:
            probe = object.__new__(sched.SchedulerView)
            probe._update_retry_lock = threading.Lock()
            info = state(at(TODAY, "11:00"))
            probe._schedule_update_retry("WutheringWaves", None, info,
                                         source="preflight", now=at(TODAY, "12:00"))
            items = read_queue(tmp_path)
            check("GUI 侧也落到 patch 后的路径",
                  len(items) == 1 and items[0]["app_key"] == "WutheringWaves", items)
            check("GUI 侧 due 与共用规则一致",
                  items[0]["due_at"] == at(TODAY, "12:05").isoformat(timespec="seconds"), items[0])
            check("应执行日归一",
                  probe._retry_scheduled_date(items[0]) == TODAY, items[0])
            check("旧格式仍按 date 判日",
                  probe._retry_scheduled_date({"date": TODAY}) == TODAY)
        finally:
            sched.UPDATE_RETRY_FILE = original


def test_wiring_anchors():
    print("[7] 三入口接线锚点：WebUI / CLI 注入同一份 scheduler")
    webui = (PROJECT_ROOT / "src/game_auto/ui/webui/api/automation.py").read_text(encoding="utf-8")
    cli = (PROJECT_ROOT / "src/game_auto/app/cli.py").read_text(encoding="utf-8")
    sched_src = (PROJECT_ROOT / "src/game_auto/ui/bridge_views/scheduler.py").read_text(encoding="utf-8")
    check("WebUI 注入 make_preflight_scheduler", "make_preflight_scheduler" in webui)
    check("CLI 注入 make_preflight_scheduler", "make_preflight_scheduler" in cli)
    check("GUI 委托 enqueue_maintenance_retry", "enqueue_maintenance_retry" in sched_src)
    check("WebUI 观察者会报补跑时间", "compute_maintenance_due" in webui)


def main():
    test_due()
    test_entry()
    test_merge()
    test_persist()
    test_preflight_integration()
    test_gui_delegation()
    test_wiring_anchors()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
