"""Agent 事件环：内存有界事件流 + 长轮询等待。

游标是单调递增的事件 id（不是缓冲区下标）：事件环满后旧事件被顶掉，
客户端拿旧 cursor 回来只会拿到仍留在环里的较新事件，不会错位重放。
事件 kind 约定：batch_started / task_started / task_finished / batch_finished /
attention / run_requested / stop_requested / pause_requested / paused / resumed /
skip_requested / reload_requested / input_lease_acquired / input_lease_released /
input_click / input_key。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Set

DEFAULT_MAX_EVENTS = 500


class EventRing:
    """线程安全的有界事件环；publish 唤醒所有长轮询等待者。"""

    def __init__(self, max_events: int = DEFAULT_MAX_EVENTS):
        self._events: Deque[Dict[str, Any]] = deque(maxlen=max(1, int(max_events)))
        self._cond = threading.Condition(threading.Lock())
        self._next_id = 1

    def publish(self, kind: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """追加一条事件并返回副本；超过容量的最旧事件自动淘汰。"""
        with self._cond:
            event = {
                "id": self._next_id,
                "ts": time.time(),
                "kind": str(kind),
                "data": dict(data or {}),
            }
            self._next_id += 1
            self._events.append(event)
            self._cond.notify_all()
            return dict(event)

    def latest_id(self) -> int:
        with self._cond:
            return int(self._next_id - 1)

    @staticmethod
    def _filter_kinds(events: List[Dict[str, Any]], kinds: Optional[Set[str]]) -> List[Dict[str, Any]]:
        if not kinds:
            return events
        return [ev for ev in events if ev.get("kind") in kinds]

    def _collect_locked(self, base: int, limit: int, kinds: Optional[Set[str]]) -> List[Dict[str, Any]]:
        picked = [ev for ev in self._events if int(ev.get("id", 0)) > base]
        picked = self._filter_kinds(picked, kinds)
        if limit > 0:
            picked = picked[:limit]
        return [dict(ev) for ev in picked]

    def query(self, since: Optional[int] = None, limit: int = 100,
              kinds: Optional[Set[str]] = None) -> Dict[str, Any]:
        """非阻塞查询。since=None 表示只取当前游标不返回历史（用于"从现在开始等"）。"""
        lim = max(1, int(limit or 100))
        with self._cond:
            if since is None:
                return {"events": [], "cursor": int(self._next_id - 1), "timed_out": False}
            base = max(0, int(since))
            events = self._collect_locked(base, lim, kinds)
            cursor = max([base] + [int(ev["id"]) for ev in events])
            return {"events": events, "cursor": cursor, "timed_out": False}

    def wait(self, since: Optional[int] = None, timeout: float = 25.0, limit: int = 100,
             kinds: Optional[Set[str]] = None) -> Dict[str, Any]:
        """阻塞等待 id>since 的匹配事件，最多 timeout 秒；超时返回空 events + timed_out。"""
        lim = max(1, int(limit or 100))
        wait_sec = max(0.0, min(float(timeout or 0.0), 30.0))
        deadline = time.time() + wait_sec
        with self._cond:
            base = int(self._next_id - 1) if since is None else max(0, int(since))
            while True:
                events = self._collect_locked(base, lim, kinds)
                now = time.time()
                if events or now >= deadline:
                    cursor = max([base] + [int(ev["id"]) for ev in events])
                    return {"events": events, "cursor": cursor, "timed_out": not bool(events)}
                self._cond.wait(timeout=min(0.5, max(0.01, deadline - now)))
