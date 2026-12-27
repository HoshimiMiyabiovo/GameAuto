"""进程内「GameAuto 正在跑哪个游戏的脚本任务」共享登记表（服务层，零 runtime 依赖）。

为什么需要它（2026-12-27）
--------------------------
刷本 / 一条龙配置页写入前的进程守卫原先把配置里的所有相关 exe（脚本 + 游戏 +
启动器）一视同仁地按名字扫进程，结果「只开着游戏、脚本根本没跑」也拒绝保存。
改成 B 口径后：只锁「脚本在跑」。但 ok-hna / ok-sp 这类脚本本体跑在 python 里，
按进程名认不出来，所以由运行时在 `execute_task_outcome` 期间在这里登记
`begin_task` / `end_task`，并把本轮亲手拉起的脚本 / 模块 runner 进程快照登记
`track_process`；服务层（stamina_configs）按 app_key 查
「GameAuto 任务是否正在跑」与「本轮进程是否还活着」。

分层：本模块只依赖标准库（`psutil` 惰性导入），runtime 可以导入 services，
services 不能导入 runtime（suite_module_dependency_guard_20261225 会卡）。
"""

from __future__ import annotations

import itertools
import threading
from typing import Any, Dict, List, Tuple

_LOCK = threading.Lock()
_TOKENS = itertools.count(1)
# token -> (app_key, label)
_ACTIVE: Dict[int, Tuple[str, str]] = {}
# app_key -> [ProcessSnapshot, ...]（本轮由 GameAuto 拉起的脚本/runner 进程）
_TRACKED: Dict[str, List[Any]] = {}
_MAX_TRACKED_PER_APP = 8


def _key(app_key: Any) -> str:
    return str(app_key or "").strip()


def begin_task(app_key: Any, label: str = "") -> int:
    """登记一次正在执行的 GameAuto 任务；返回值传给 `end_task` 注销。

    支持同 app_key 重入 / 重试（按 token 计数），空 app_key 也返回 token（不参与查询）。
    """
    key = _key(app_key)
    token = next(_TOKENS)
    with _LOCK:
        _ACTIVE[token] = (key, str(label or key))
    return token


def end_task(token: Any) -> None:
    """注销 `begin_task` 返回的 token（幂等；未知 token 忽略）。"""
    try:
        key = int(token)
    except (TypeError, ValueError):
        return
    with _LOCK:
        _ACTIVE.pop(key, None)


def track_process(app_key: Any, snapshot: Any) -> None:
    """登记本轮 GameAuto 拉起的脚本 / runner 进程快照（None / 无效快照忽略）。"""
    key = _key(app_key)
    if not key or snapshot is None or not getattr(snapshot, "pid", None):
        return
    pid = getattr(snapshot, "pid", 0)
    created = float(getattr(snapshot, "create_time", 0.0) or 0.0)
    with _LOCK:
        items = _TRACKED.setdefault(key, [])
        for old in items:
            if getattr(old, "pid", None) != pid:
                continue
            old_created = float(getattr(old, "create_time", 0.0) or 0.0)
            if abs(old_created - created) < 1.0:
                return
        items.append(snapshot)
        if len(items) > _MAX_TRACKED_PER_APP:
            del items[: len(items) - _MAX_TRACKED_PER_APP]


def _snapshot_alive(snapshot: Any) -> bool:
    """进程是否仍是登记时那个（PID + 创建时间对得上，防 PID 复用误锁）。"""
    try:
        import psutil
    except Exception:
        return False
    try:
        pid = int(getattr(snapshot, "pid", 0) or 0)
        if pid <= 0:
            return False
        proc = psutil.Process(pid)
        if not proc.is_running():
            return False
        try:
            if proc.status() == psutil.STATUS_ZOMBIE:
                return False
        except Exception:
            pass  # 权限不足读不到状态时按存活处理（宁可错锁）
        expected = float(getattr(snapshot, "create_time", 0.0) or 0.0)
        if expected:
            actual = float(proc.create_time() or 0.0)
            if actual and abs(actual - expected) > 1.0:
                return False
        return True
    except Exception:
        return False


def busy_reason(app_key: Any) -> str:
    """该 app 的脚本任务是否正在跑；在跑返回原因文案，否则返回空串。

    顺序：① GameAuto 正在执行该游戏的任务（任何脚本类型，含 python 跑的
    ok-hna / ok-sp）→ ② 本轮拉起的脚本 / runner 进程还活着（任务异常结束但
    脚本成孤儿时仍锁）。
    """
    key = _key(app_key)
    if not key:
        return ""
    with _LOCK:
        labels = [label for k, label in _ACTIVE.values() if k == key]
        snaps = list(_TRACKED.get(key) or [])
    if labels:
        return f"GameAuto 正在运行「{labels[-1]}」任务，请先等待结束或停止后再改配置"
    if not snaps:
        return ""
    alive = [s for s in snaps if _snapshot_alive(s)]
    if len(alive) != len(snaps):
        alive_ids = {id(s) for s in alive}
        dead_ids = {id(s) for s in snaps if id(s) not in alive_ids}
        with _LOCK:
            cur = _TRACKED.get(key) or []
            kept = [s for s in cur if id(s) not in dead_ids]
            if kept:
                _TRACKED[key] = kept
            else:
                _TRACKED.pop(key, None)
    if alive:
        snap = alive[0]
        name = str(getattr(snap, "name", "") or "脚本进程")
        return f"{name}（PID {snap.pid}）仍在运行，请先关闭脚本再改配置"
    return ""


def reset() -> None:
    """清空全部登记（仅测试用）。"""
    with _LOCK:
        _ACTIVE.clear()
        _TRACKED.clear()
