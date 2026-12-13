"""薅羊毛集合的当日完成度账本（哪个跑成了、哪个还欠着）。

数据流：`background_template_runner.run_wool_flow_background` 每跑完一个子流程
调用 `record()` 落一条（状态 + 时间戳 + 摘要），写 `data/cache/wool_daily_state.json`；
GUI 薅羊毛页 / WebUI 读同一个文件渲染「今日状态」，重跑入口按 `pending_keys()`
只挑没跑成的项。

不变量：
- **账本按自然日换页**：文件里带 `date`，日期不是今天一律当空账本读（不自动
  改写文件，写由 `record()` 负责）——跨过 0 点后昨天的 ✅ 不会挡住今天的重跑。
- **只有 `ok` 算完成**：`skipped`（客户端更新中）与 `failed`/`stopped` 都要补跑。
  跳过不是失败，但也绝不能当成功挡住重跑（否则当天签到直接丢，见 #694）。
- **读失败一律当"没有账本"**（宁可多跑一次），不让损坏的 json 卡住集合。

并发：集合层是单线程顺序执行，`record()` 仍持模块锁读-改-写，避免 GUI 侧
同时读时读到半截；写盘用 `settings.manager.atomic_write_json` 原子替换。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from ..settings.paths import CACHE_DIR

LOGGER = logging.getLogger("GameAutomation")

STATE_PATH = CACHE_DIR / "wool_daily_state.json"

# 子流程状态（写进账本的值，UI 与重跑判定都按这四个走）
STATUS_OK = "ok"            # 流程自己判定成功（含幂等「今日已领」）
STATUS_FAILED = "failed"    # 真失败
STATUS_SKIPPED = "skipped"  # 客户端/游戏更新中，需补跑
STATUS_STOPPED = "stopped"  # 用户停止，未启动

# 需要重跑的状态集合：除了 ok 以外全都要重来
PENDING_STATUSES = frozenset({STATUS_FAILED, STATUS_SKIPPED, STATUS_STOPPED})

_LOCK = threading.Lock()


def today_key(now: Optional[float] = None) -> str:
    """当日键（YYYY-MM-DD，本机时区）。"""
    return time.strftime("%Y-%m-%d", time.localtime(now if now is not None else time.time()))


def _state_path(path: Optional[Path] = None) -> Path:
    """账本路径解析：显式 path > 环境变量 > 生产默认。

    `GAMEAUTO_WOOL_STATE_PATH` 是测试注入缝：tests/test_suites.py 给每个套件
    子进程指到 tmp_path，套件直跑由 isolate_wool_state.install() 设置；生产环境
    不设置该变量，行为与之前完全一致。
    """
    if path is not None:
        return Path(path)
    override = os.environ.get("GAMEAUTO_WOOL_STATE_PATH", "").strip()
    if override:
        return Path(override)
    return STATE_PATH


def empty_state(date: Optional[str] = None) -> Dict[str, object]:
    return {"date": date or today_key(), "flows": {}}


def load_state(
    path: Optional[Path] = None,
    date: Optional[str] = None,
) -> Dict[str, object]:
    """读当日账本。文件缺失/损坏/是旧日期的，都返回空账本。"""
    target = _state_path(path)
    day = date or today_key()
    try:
        with open(target, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return empty_state(day)
    except (OSError, ValueError) as exc:
        LOGGER.debug("[薅羊毛] 读当日账本失败(%s): %s", target, exc)
        return empty_state(day)
    if not isinstance(data, dict) or str(data.get("date") or "") != day:
        return empty_state(day)
    flows = data.get("flows")
    return {"date": day, "flows": dict(flows) if isinstance(flows, dict) else {}}


def save_state(state: Dict[str, object], path: Optional[Path] = None) -> bool:
    """原子写账本；失败只告警不抛（账本丢了最多多跑一遍，不该打断集合）。"""
    target = _state_path(path)
    try:
        from ..settings.manager import atomic_write_json

        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(target, state)
        return True
    except Exception as exc:  # noqa: BLE001 - 账本是辅助数据，写失败不影响主流程
        LOGGER.warning("[薅羊毛] 写当日账本失败(%s): %s", target, exc)
        return False


def record(
    results: Dict[str, str],
    path: Optional[Path] = None,
    date: Optional[str] = None,
    messages: Optional[Dict[str, str]] = None,
) -> Dict[str, object]:
    """把本轮每个子流程的结论并进当日账本，返回最新账本。

    results: `{flow_key: STATUS_*}`；messages: `{flow_key: 摘要}`（可选，供 UI 显示原因）。
    未出现在 results 里的项保持原样（partial run 不会抹掉别的项的结论）。
    """
    day = date or today_key()
    stamp = time.time()
    with _LOCK:
        state = load_state(path, day)
        flows = dict(state.get("flows") or {})
        for key, status in (results or {}).items():
            entry = dict(flows.get(str(key)) or {})
            entry["status"] = str(status)
            entry["ts"] = stamp
            if messages and str(key) in messages:
                entry["message"] = str(messages[str(key)])[:300]
            else:
                entry.pop("message", None)
            flows[str(key)] = entry
        state["date"] = day
        state["flows"] = flows
        save_state(state, path)
        return state


def statuses(path: Optional[Path] = None, date: Optional[str] = None) -> Dict[str, str]:
    """`{flow_key: status}`（只含今天有结论的项）。"""
    flows = load_state(path, date).get("flows") or {}
    out = {}
    for key, entry in dict(flows).items():
        status = str((entry or {}).get("status") or "")
        if status:
            out[str(key)] = status
    return out


def done_keys(path: Optional[Path] = None, date: Optional[str] = None) -> List[str]:
    """今天已经跑成的项（重跑时该跳过）。"""
    return [k for k, s in statuses(path, date).items() if s == STATUS_OK]


def pending_keys(
    keys: Optional[Iterable[str]] = None,
    path: Optional[Path] = None,
    date: Optional[str] = None,
) -> List[str]:
    """今天还欠着的项（失败/更新跳过/被停止）。

    keys 给定时按给定顺序过滤（保持集合的执行顺序），只返回其中的欠账项；
    没给则按账本顺序返回全部欠账项。
    """
    table = statuses(path, date)
    pending = {k for k, s in table.items() if s in PENDING_STATUSES}
    if keys is None:
        return [k for k in table if k in pending]
    return [str(k) for k in keys if str(k) in pending]


def is_done(key: str, path: Optional[Path] = None, date: Optional[str] = None) -> bool:
    return statuses(path, date).get(str(key)) == STATUS_OK
