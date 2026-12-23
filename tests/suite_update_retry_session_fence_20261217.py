"""更新补跑「会话围栏」回归（2026-12-17）。

事故（用户原话）：「这个标记应该只存活到 GUI 关闭，哪有电脑都重启了还补跑」。

现象链条（`data/logs/auto_runner.log` 实锤）：
  - 19:47:40 `[更新补跑] 到点执行: NevernessToEverness, WoolFlow`（异环被强杀重开）
  - 19:48:18 `[Bridge] Initialized`（用户关掉 GUI 想停）
  - 19:50:18 又一批同样的补跑（宽限期一过就自己起来）
队列落在磁盘（`data/cache/update_retries.json`）上，于是补跑能跨 GUI 重启、
甚至跨开关机自己复活；`attempt` 用尽的死条目还要挂到隔天才被清。

修法：执行侧只承认 `created_at >= 本次 GUI 会话起点` 的条目，其余丢弃并记账
（`services/update_retry_queue.split_stale_session_entries` +
`scheduler.RETRY_SESSION_STARTED_AT`）。代价是有意接受的：WebUI / CLI 在
GUI 没开时排的队，等 GUI 起来后不再自动执行。

跑法：.venv\\Scripts\\python.exe tests\\suite_update_retry_session_fence_20261217.py
"""

import json
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()

from game_auto.ui.bridge_views import scheduler as sched  # noqa: E402
from game_auto.services import update_retry_queue as queue  # noqa: E402

FAILURES = []
CN = timezone(timedelta(hours=8))
# 时钟全部相对"真今天"推导，避免写死日期后隔天必挂（沿用 11-11 套件先例）
TODAY = datetime.now(CN).strftime("%Y-%m-%d")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _at(hm: str, day: str = None) -> datetime:
    return datetime.fromisoformat(f"{day or TODAY}T{hm}:00+08:00")


def _entry(app="WutheringWaves", created="09:20", attempt=0, day=None):
    return {
        "app_key": app,
        "script_choice": None,
        "date": day or TODAY,
        "attempt": attempt,
        "max_attempts": 3,
        "created_at": f"{day or TODAY}T{created}:00+08:00",
        "due_at": f"{day or TODAY}T11:05:00+08:00",
        "open_at": f"{day or TODAY}T11:00:00+08:00",
        "version": "3.8",
        "title": "《鸣潮》3.8版本更新维护预告",
    }


def _probe(tmp: Path, entries, session_start=None):
    """最小宿主：只带真正被调用到的属性（同 11-11 套件写法）。"""
    sched.UPDATE_RETRY_FILE = tmp / "update_retries.json"
    sched.UPDATE_RETRY_FILE.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    # 启动宽限单独覆盖，别把它和会话围栏混在一起测
    sched._BOOT_MONOTONIC = time.monotonic() - sched.UPDATE_RETRY_STARTUP_GRACE_SEC - 1
    # 会话起点默认 = 13:00（晚于 created 09:20 → 条目属于"上一次会话"）
    sched.RETRY_SESSION_STARTED_AT = session_start or _at("13:00")
    p = object.__new__(sched.SchedulerView)
    p._update_retry_lock = threading.Lock()
    p._is_running = False
    p._auto_run_paused = False
    p.started = []
    p.startAutomation = lambda *a, **k: p.started.append((a, k))
    p.loadPostRunPrefs = lambda: "{}"
    return p


def _read(tmp: Path):
    return json.loads((tmp / "update_retries.json").read_text(encoding="utf-8"))


def test_old_session_not_fired():
    print("[1] 上一次 GUI 会话留下的补跑不再兑现（异环重开事故）")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        p = _probe(tmp, [_entry()])            # 09:20 创建，会话 13:00 才开始
        p._check_update_retries(now=_at("19:50"))
        check("不触发任何批次", p.started == [], p.started)
        check("条目被清出队列", _read(tmp) == [], _read(tmp))


def test_same_session_fired():
    print("[2] 本会话内排的补跑照旧触发（围栏不能把功能关死）")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        p = _probe(tmp, [_entry(created="18:00")], session_start=_at("13:00"))
        p._check_update_retries(now=_at("19:50"))
        check("到点触发一次", len(p.started) == 1, p.started)
        check("触发的是本条目 app",
              "WutheringEverness" in str(p.started[0][0][0]) or
              "WutheringWaves" in str(p.started[0][0][0]), p.started)
        items = _read(tmp)
        check("触发后 attempt+1", items and items[0]["attempt"] == 1, items)


def test_cross_reboot_shape():
    print("[3] 跨开机：created_at 远早于会话起点（含昨天）一律丢弃")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        yesterday = (datetime.now(CN) - timedelta(days=1)).strftime("%Y-%m-%d")
        stale = _entry(day=yesterday, created="23:40")
        # 应执行日 = 今天（模拟跨日补跑在开机后复活）
        stale["due_at"] = f"{TODAY}T11:05:00+08:00"
        p = _probe(tmp, [stale], session_start=_at("08:00"))
        p._check_update_retries(now=_at("09:00"))
        check("开机后不补跑昨天排的队", p.started == [], p.started)
        check("队列被清空", _read(tmp) == [], _read(tmp))


def test_pending_and_finish_gate():
    print("[4] 遗留条目也不再算待执行（不挡日报邮件/关机收尾）")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        p = _probe(tmp, [_entry()])
        check("旧会话条目不进 pending", p._pending_update_retries(now=_at("19:55")) == [])
        p2 = _probe(tmp, [_entry(created="18:00")], session_start=_at("13:00"))
        check("本会话条目仍进 pending",
              len(p2._pending_update_retries(now=_at("19:55"))) == 1)


def test_broken_created_at():
    print("[5] created_at 缺失/损坏按遗留处理（fail-safe）")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        broken = _entry()
        broken.pop("created_at")
        p = _probe(tmp, [broken], session_start=_at("13:00"))
        p._check_update_retries(now=_at("19:50"))
        check("没有创建时间的条目不触发", p.started == [], p.started)
        check("坏条目被清出队列", _read(tmp) == [], _read(tmp))

        junk = _entry()
        junk["created_at"] = "昨天下午"
        p2 = _probe(tmp, [junk], session_start=_at("13:00"))
        p2._check_update_retries(now=_at("19:50"))
        check("时间串解析失败的条目不触发", p2.started == [], p2.started)


def test_pure_split():
    print("[6] 纯函数 split_stale_session_entries：边界与不改入参")
    now = _at("13:00")
    keep = _entry(app="A", created="13:00")      # 恰好等于会话起点 → 保留
    stale = _entry(app="B", created="12:59")
    items = [keep, stale]
    kept, dropped = queue.split_stale_session_entries(items, now)
    check("边界（created == 会话起点）保留", kept == [keep], kept)
    check("早一秒丢弃", dropped == [stale], dropped)
    check("入参未被修改", items == [keep, stale])
    check("空队列不炸", queue.split_stale_session_entries([], now) == ([], []))
    check("非 dict 元素忽略",
          queue.split_stale_session_entries(["junk"], now) == ([], []))


def test_schedule_client_update_fences():
    print("[7] 客户端更新重排不会给上次会话的条目续命")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        p = _probe(tmp, [_entry(app="WoolFlow", created="09:00")], session_start=_at("13:00"))
        p._schedule_client_update_retry(
            "WoolFlow", None, "DUMATE 客户端更新中，跳过", now=_at("19:00")
        )
        items = _read(tmp)
        check("只留下本会话新排的一条", len(items) == 1, items)
        check("attempt 从 0 起算（旧条目不续命）", items[0]["attempt"] == 0, items)
        check("due_at 往后推了 20 分钟",
              items[0]["due_at"] == _at("19:20").isoformat(timespec="seconds"),
              items[0]["due_at"])


def test_requeue_refreshes_created_at():
    print("[9] 本会话重新排队不被自己的围栏丢弃（2026-12-23 崩铁事故）")
    info = {"open_at_dt": _at("11:00"), "version": "4.8", "title": "4.8 版本更新"}
    # 实况：07:37:15 上一会话排的队 → 07:37:51 GUI 重启 → 07:37:54 新会话的
    # 开批前预检又排一次（同 app / 同应执行日，走 merge 复用）
    stale = _entry(app="HonkaiStarRail", created="07:30")
    entry = queue.build_maintenance_entry("HonkaiStarRail", None, info, _at("07:37"))
    kept, merged = queue.merge_entry([stale], entry, _at("07:37"))
    check("复用同一条（不叠两份）", len(kept) == 1, kept)
    check("created_at 刷新成本次排队时刻",
          merged["created_at"] == _at("07:37").isoformat(timespec="seconds"), merged)
    still, dropped = queue.split_stale_session_entries(kept, _at("07:35"))
    check("新会话重排的条目不再被判遗留",
          len(still) == 1 and dropped == [], (still, dropped))
    # 对照：没人重排的旧条目照样丢弃（围栏不能被修穿）。注意 merge 是就地复用
    # 旧条目对象，对照样本必须重新造一份，别拿被改过的 stale。
    still2, dropped2 = queue.split_stale_session_entries(
        [_entry(app="HonkaiStarRail", created="07:30")], _at("07:35")
    )
    check("未重排的旧条目仍被丢弃", still2 == [] and len(dropped2) == 1, (still2, dropped2))


def test_pending_persists_drop_and_logs_once():
    print("[10] 遗留条目在 pending 读路径就地清出队列，同一批只记一次日志")
    import logging

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        p = _probe(tmp, [_entry()], session_start=_at("13:00"))
        records = []

        class _Collect(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        handler = _Collect()
        old_level = sched.logger.level
        sched.logger.addHandler(handler)
        sched.logger.setLevel(logging.INFO)
        try:
            check("旧会话条目不进 pending",
                  p._pending_update_retries(now=_at("19:55")) == [])
            check("丢弃就地落盘（文件被清空）", _read(tmp) == [], _read(tmp))
            # 同样一批再喂一遍：即使落盘失败/文件被别的进程写回，也只记一次
            sched.UPDATE_RETRY_FILE.write_text(
                json.dumps([_entry()], ensure_ascii=False), encoding="utf-8"
            )
            p._pending_update_retries(now=_at("19:56"))
            hits = [m for m in records if "上次会话遗留的补跑" in m]
            check("同一批丢弃只记一次日志", len(hits) == 1, hits)
        finally:
            sched.logger.removeHandler(handler)
            sched.logger.setLevel(old_level)


def test_static():
    print("[8] 静态：执行侧接线 + 不变量写进文档")
    sch = (PROJECT_ROOT / "src/game_auto/ui/bridge_views/scheduler.py").read_text(encoding="utf-8")
    qsrc = (PROJECT_ROOT / "src/game_auto/services/update_retry_queue.py").read_text(encoding="utf-8")
    doc = (PROJECT_ROOT / "docs/conventions/07-operations/scheduling.md").read_text(encoding="utf-8")
    check("scheduler 有会话起点常量", "RETRY_SESSION_STARTED_AT = datetime.now(CN_TZ)" in sch)
    check("scheduler 调用了围栏", sch.count("_fence_retry_session(") >= 4, sch.count("_fence_retry_session("))
    check("_check_update_retries 消费围栏结果", "items, fenced = self._fence_retry_session(items)" in sch)
    check("_pending_update_retries 也过滤", "items, _dropped = self._fence_retry_session(items)" in sch)
    check("纯函数在 services 层", "def split_stale_session_entries(" in qsrc)
    check("文档记录了会话口径", "补跑不跨 GUI 会话" in doc or "会话围栏" in doc)


def main():
    original_file = sched.UPDATE_RETRY_FILE
    try:
        test_old_session_not_fired()
        test_same_session_fired()
        test_cross_reboot_shape()
        test_pending_and_finish_gate()
        test_broken_created_at()
        test_pure_split()
        test_schedule_client_update_fences()
        test_requeue_refreshes_created_at()
        test_pending_persists_drop_and_logs_once()
    finally:
        sched.UPDATE_RETRY_FILE = original_file
    test_static()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
