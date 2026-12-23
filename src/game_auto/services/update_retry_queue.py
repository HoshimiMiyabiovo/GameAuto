"""更新补跑队列（`data/cache/update_retries.json`）：纯计算 + 文件读改写。

## 为什么要搬出来

排队规则原先长在 ``ui/bridge_views/scheduler.py::_schedule_update_retry``，
用 bridge 的实例状态（``_update_retry_lock`` / ``UPDATE_RETRY_FILE``）与模块
全局，于是**只有 GUI 宿主能写队列**：WebUI / CLI 的开批前维护预检
（``services/automation_batch.py::split_maintenance_targets``）把维护中的游戏
从本批剔除后只弹一句提示，不会像 GUI 那样排到开服后自动补跑——同一个预检，
三个入口三种结果。

现在按「规则 / IO」两层拆开，三个入口注入同一份实现：

- **纯函数**（无 IO、无全局状态、可单测）
  - ``compute_maintenance_due(info, now)``：维护信息 → 应补跑的 ``due`` 时刻；
  - ``build_maintenance_entry(app_key, script_choice, info, now)``：入参
    ``app_key`` / ``script_choice`` / 维护信息，返回完整队列条目（含 ``due_at``）；
  - ``merge_entry(items, entry, now)``：把条目并进队列快照；
  - ``parse_entry_dt`` / ``retry_scheduled_date``：条目的时间解析与归日。
- **文件读写**：``load_entries`` / ``save_entries`` / ``enqueue_maintenance_retry``
  / ``make_preflight_scheduler``。队列路径与锁**可注入**——GUI 传自己的
  ``UPDATE_RETRY_FILE`` 与实例锁（既有套件会 patch 那个模块级常量），
  WebUI / CLI 用默认值（本模块的进程内锁）。

## 不变量（2026-10-21 / 2026-11-11 定案，改动前先读 07-operations）

- ``due = max(公告开服 + OPEN_BUFFER_MIN, now + MIN_LEAD_MIN)``：预检发生在开服
  之后时立刻排会和正在跑的批次撞车，所以留 5 分钟前置量。
- 条目的 ``date`` 一律写**应执行日**（``due_at`` 的日期），不是创建日：跨日补跑
  靠它判「哪天该跑」，历史事故（邮件/关机被无限推迟 + 次日永不触发）见
  ``docs/conventions/07-operations.md``。
- 写盘顺手清掉应执行日已过的残留，别让它挂着挡 ``_has_unfired_scheduled_today``。
- 条目**只在创建它的那个 GUI 会话内有效**（2026-12-17 用户口径，见
  ``split_stale_session_entries``）：执行侧按 ``created_at`` 与会话起点比对，
  跨 GUI 重启 / 跨开机的一律丢弃，不许「关了程序/重启电脑还自己补跑」。
  因此 ``created_at`` 记的是**最后一次排队**的时刻（``merge_entry`` 刷新），
  不是首次创建：本会话重新排一次，就属于本会话。

## 边界：排队 ≠ 触发

到点起批仍由常开 GUI 的 30s 定时器（``SchedulerView._check_update_retries``）
负责，**本模块不拉起任何任务**。所以 WebUI / CLI 落下的条目，要等 GUI 在同一
应执行日内运行才会被执行；没有 GUI 时条目留在文件里，过期后被下次写入或
``_check_update_retries`` 清掉。客户端自身更新（``CLIENT_UPDATING_SKIP``）的
固定延迟重排来自任务结果、只在 GUI 宿主里发生，不在这里。
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import game_update_calendar as _calendar
from .game_update_calendar import CN_TZ, OPEN_BUFFER_MIN
from .file_ownership import ensure_owner_full_control

logger = logging.getLogger("GameAutomation.Services.UpdateRetryQueue")

# 与 GUI 历史口径一致：单条目最多补跑 3 次
DEFAULT_MAX_ATTEMPTS = 3
# 排队时刻与 now 之间的最小前置量（见模块 docstring）
MIN_LEAD_MIN = 5

# 进程内串行化：同一时刻可能有任务线程（结果回收）与 30s 定时器读写队列。
# 宿主注入自己的锁时优先用宿主的（GUI 那侧与 _check_update_retries 共用一把）。
_QUEUE_LOCK = threading.RLock()

# 与 services.automation_batch.RetryScheduler 同一个签名
RetryScheduler = Callable[[str, Optional[str], Dict[str, Any]], None]


def _resolve_path(path: Optional[Any]) -> Path:
    """队列文件路径：调用方注入优先，缺省回落到日历模块的常量。

    按调用时刻读 ``_calendar.UPDATE_RETRY_FILE``（而不是本模块 import 时绑定），
    套件把日历模块的常量指到临时目录后仍然生效。
    """
    return Path(path) if path is not None else Path(_calendar.UPDATE_RETRY_FILE)


def parse_entry_dt(value: Any) -> Optional[datetime]:
    """解析条目里的时间串；无时区按 ``CN_TZ`` 补齐，解析失败返回 None。

    历史条目时间串由本仓库写入（``isoformat(timespec="seconds")``），但手工
    编辑/旧版本可能留下坏值，一律按「解析不出来」处理，不让脏数据抛异常。
    """
    try:
        dt = datetime.fromisoformat(str(value or ""))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=CN_TZ)


def retry_scheduled_date(entry: Optional[Dict[str, Any]]) -> str:
    """条目「该在哪天执行」——以 ``due_at`` 的日期为准，兼容只有 ``date`` 的旧条目。

    2026-11-11 事故：旧代码一律拿 ``date == today`` 过滤，而 ``date`` 历史上存的是
    **创建日**、``due_at`` 常指向次日，于是创建当天被算成「今天还有补跑没跑」（日报
    与关机被无限推迟），到了真正该执行的那天又因日期不匹配永不触发。
    """
    entry = entry or {}
    due = parse_entry_dt(entry.get("due_at"))
    if due is not None:
        return due.astimezone(CN_TZ).strftime("%Y-%m-%d")
    return str(entry.get("date") or "")


def split_stale_session_entries(
    items: List[Dict[str, Any]],
    session_start: datetime,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """按「GUI 会话」切一刀：只保留本会话内创建的条目，返回 ``(保留, 丢弃)``。

    ## 为什么要这一刀（2026-12-17 用户口径）

    补跑条目的含义是「这一轮维护/客户端更新，过一会儿再跑」，它的生命周期
    **不该超过创建它的那个 GUI 会话**。而队列是磁盘文件
    （``data/cache/update_retries.json``），于是出现两种离谱情况：

    ① 用户点停止（暂停自动补跑）→ 关掉 GUI 图清净 → 重开 GUI：暂停标志复位、
       队列还在，30 秒后又把整批（异环 + 整组羊毛）重跑一遍；
    ② 干脆重启电脑：队列文件照样在，开机两分钟后把几个小时前的补跑兑现。

    用户定性：「这个标记应该只存活到 GUI 关闭，哪有电脑都重启了还补跑」。
    所以执行侧（GUI 30 秒定时器 / 收尾判定）只承认
    ``created_at >= 本进程会话起点`` 的条目，更早的一律丢弃并记账。

    代价（有意为之）：WebUI / CLI 在 GUI 没开时排下的队，等 GUI 起来后也不再
    自动执行——它们本来就是"等 GUI 在同一应执行日内运行"的辅助路径，跨会话
    自觉开跑才是那个 bug。``created_at`` 缺失/解析失败按遗留处理（fail-safe：
    宁可丢一条自动补跑，也不替用户自作主张）。

    两个返回列表都是新列表，不修改入参。
    """
    kept: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    for entry in items or []:
        if not isinstance(entry, dict):
            continue
        created = parse_entry_dt(entry.get("created_at"))
        if created is not None and created >= session_start:
            kept.append(entry)
        else:
            dropped.append(entry)
    return kept, dropped


def compute_maintenance_due(
    info: Optional[Dict[str, Any]],
    now: Optional[datetime] = None,
) -> Optional[datetime]:
    """纯函数：维护信息 → 该补跑的 ``due`` 时刻；拿不到开服时间返回 None。

    ``info`` 是 ``game_update_calendar.get_maintenance_state`` 的返回值（含
    ``open_at_dt``）——也是 ``split_maintenance_targets`` 交给 ``schedule_retry``
    的第三个参数。时间比较前统一补时区，避免 naive/aware 混比抛 TypeError。
    """
    info = info or {}
    open_at = info.get("open_at_dt")
    if open_at is None:
        return None
    if open_at.tzinfo is None:
        open_at = open_at.replace(tzinfo=CN_TZ)
    now = now or datetime.now(CN_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=CN_TZ)
    return max(
        open_at + timedelta(minutes=OPEN_BUFFER_MIN),
        now + timedelta(minutes=MIN_LEAD_MIN),
    )


def build_maintenance_entry(
    app_key: str,
    script_choice: Optional[str],
    info: Optional[Dict[str, Any]],
    now: Optional[datetime] = None,
    *,
    due: Optional[datetime] = None,
    source: str = "maintenance",
) -> Optional[Dict[str, Any]]:
    """纯函数：构造一条维护补跑条目（不读不写文件）。

    返回的 dict 就是 ``update_retries.json`` 里的元素：``due_at`` 为应补跑时刻、
    ``date`` 为应执行日、``attempt``/``max_attempts`` 为尝试次数水位。
    ``app_key`` 为空或拿不到开服时间时返回 None——宁可不排队，也不要塞一条
    「不知道什么时候该跑」的死条目。
    """
    app_key = str(app_key or "")
    if not app_key:
        return None
    info = info or {}
    now = now or datetime.now(CN_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=CN_TZ)
    due = due or compute_maintenance_due(info, now)
    if due is None:
        return None
    open_at = info.get("open_at_dt")
    if open_at is not None and open_at.tzinfo is None:
        open_at = open_at.replace(tzinfo=CN_TZ)
    now_iso = now.isoformat(timespec="seconds")
    return {
        "app_key": app_key,
        "script_choice": script_choice,
        # 应执行日（不是创建日）：跨日补跑靠它归日
        "date": due.astimezone(CN_TZ).strftime("%Y-%m-%d"),
        "attempt": 0,
        "max_attempts": DEFAULT_MAX_ATTEMPTS,
        "created_at": now_iso,
        "due_at": due.isoformat(timespec="seconds"),
        "open_at": open_at.isoformat(timespec="seconds") if open_at is not None else "",
        "version": str(info.get("version") or ""),
        "title": str(info.get("title") or ""),
        "source": str(source or "maintenance"),
        "last_seen_at": now_iso,
    }


def merge_entry(
    items: List[Dict[str, Any]],
    entry: Dict[str, Any],
    now: Optional[datetime] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """纯函数：把新条目并进队列快照，返回 ``(新快照, 实际写入的条目)``。

    三条规则：
    1. 先丢掉应执行日已过的残留（不清理就会一直挡邮件/关机收尾）；
    2. 同一 ``app_key`` 且**应执行日相同** → 复用旧条目，保留 ``attempt`` /
       ``max_attempts``（重复排队不重置已用掉的尝试次数），但 ``created_at``
       一律刷新成**本次排队时刻**——会话围栏按它判生死，沿用旧值会让「本会话
       刚重排的队」立刻被自己的围栏判成上一会话遗留（2026-12-23 事故：
       崩铁 07:37 排队 → 07:37:51 GUI 重启 → 07:37:54 新会话重新排队，
       created_at 仍是 07:37:15 → 被丢弃，11:05 补跑整天没执行）；
    3. 跨日另起一条（否则次日的补跑会被今天那条的尝试水位顶掉）。
    """
    now = now or datetime.now(CN_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=CN_TZ)
    today = now.strftime("%Y-%m-%d")
    app_key = str(entry.get("app_key") or "")
    due_day = retry_scheduled_date(entry)
    kept = [
        e for e in (items or [])
        if isinstance(e, dict) and retry_scheduled_date(e) >= today
    ]
    target = next(
        (
            e for e in kept
            if str(e.get("app_key") or "") == app_key
            and retry_scheduled_date(e) == due_day
        ),
        None,
    )
    if target is None:
        # 新条目：带上创建水位字段，后续重排不再覆盖它们
        target = {
            k: entry[k]
            for k in ("app_key", "script_choice", "date", "attempt", "max_attempts", "created_at")
            if k in entry
        }
        kept.append(target)
    target.update({
        k: v for k, v in entry.items()
        if k not in ("attempt", "max_attempts", "created_at")
    })
    # 会话围栏的判定依据：这次排队发生在哪个会话，就记哪个时刻
    target["created_at"] = str(
        entry.get("created_at") or now.isoformat(timespec="seconds")
    )
    return kept, target


def load_entries(path: Optional[Any] = None) -> List[Dict[str, Any]]:
    """读队列文件；文件缺失/损坏一律当空队列（队列是辅助数据，坏了大不了多跑一遍）。"""
    queue_path = _resolve_path(path)
    try:
        if queue_path.exists():
            data = json.loads(queue_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [e for e in data if isinstance(e, dict)]
    except (OSError, ValueError) as exc:
        logger.warning("[更新补跑] 读取队列失败: %s", exc)
    return []


def save_entries(items: List[Dict[str, Any]], path: Optional[Any] = None) -> bool:
    """原子写队列文件（tmp + replace）；失败只告警并返回 False。

    写盘失败不上抛：调用方是任务线程/定时器，队列写不进去不该把批次带崩。
    """
    queue_path = _resolve_path(path)
    try:
        queue_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = queue_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(list(items), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(queue_path)
        ensure_owner_full_control(queue_path)
        return True
    except OSError as exc:
        logger.warning("[更新补跑] 保存队列失败: %s", exc)
        return False


def enqueue_maintenance_retry(
    app_key: str,
    script_choice: Optional[str],
    info: Optional[Dict[str, Any]],
    *,
    path: Optional[Any] = None,
    now: Optional[datetime] = None,
    source: str = "maintenance",
    lock: Optional[Any] = None,
    log: Optional[logging.Logger] = None,
) -> Optional[Dict[str, Any]]:
    """把维护中的游戏排到「公告开服 + OPEN_BUFFER_MIN」补跑，返回写入的条目。

    ``lock`` 允许宿主注入自己的锁：GUI 传实例锁，使这次读改写与
    ``_check_update_retries`` / ``_remove_update_retry`` 的读改写互斥；WebUI /
    CLI 不传则用本模块的进程内锁。拿不到开服时间时返回 None 且不落盘。
    """
    log = log or logger
    now = now or datetime.now(CN_TZ)
    entry = build_maintenance_entry(app_key, script_choice, info, now, source=source)
    if entry is None:
        return None
    guard = lock if lock is not None else _QUEUE_LOCK
    with guard:
        items, merged = merge_entry(load_entries(path), entry, now)
        save_entries(items, path)
    due = parse_entry_dt(entry.get("due_at"))
    open_at = parse_entry_dt(entry.get("open_at"))
    log.info(
        "[更新补跑] %s 已排队：%s 补跑（公告开服 %s，%s）",
        entry["app_key"],
        due.astimezone(CN_TZ).strftime("%H:%M") if due else "?",
        open_at.astimezone(CN_TZ).strftime("%H:%M") if open_at else "?",
        entry.get("version") or "",
    )
    return merged


def make_preflight_scheduler(
    *,
    path: Optional[Any] = None,
    source: str = "preflight",
    lock: Optional[Any] = None,
    log: Optional[logging.Logger] = None,
) -> RetryScheduler:
    """给 ``split_maintenance_targets`` / ``BatchRunner`` 注入的排队回调。

    签名对齐 ``services.automation_batch.RetryScheduler``：
    ``(app_key, script_choice, info) -> None``。GUI / WebUI / CLI 各取一份，
    区别只在 ``path`` / ``lock`` / ``source``（写日志时能看出是谁排的队）。
    """

    def schedule(app_key: str, script_choice: Optional[str], info: Dict[str, Any]) -> None:
        enqueue_maintenance_retry(
            app_key,
            script_choice,
            info,
            path=path,
            source=source,
            lock=lock,
            log=log,
        )

    return schedule
