"""蓝色星原（ok-ap）日常活跃度的旁路读数落盘。

为什么需要这一层
----------------
ok-ap 的「每日收菜」（`ClaimDailyTask`）进到 `page_active` 后只按固定坐标点
一次「领取」+ 一次宝箱感叹号，日志里**没有任何活跃度数值**（2026-12-18/19/22/23/24
五天日志同形态：`left_click active_daily_claim_task` + `left_click
active_daily_exclamation_mark` 各一条）。所以「活跃度没满」在日报里永远看不见，
ok-ap 汇总里也只有成功/失败/跳过三类任务。

读数来源是 `runtime/azur_promilia_activity_probe`（ok-ap 跑的时候旁路截屏 + OCR
窗口左下角那块「60/100 日常活跃度」，不点不管游戏）。本模块只做落盘与读取：

- 写入：探针每读到一个更大的值就覆盖写 `data/azur_activity/<date_key>.json`；
- 读取：`services/ok_ap_daily_parser` 把当天的值补成一行「日常活跃」任务。

日期口径与每日进度一致（`RESET_HOUR=4`，凌晨 4 点前算前一天）；跨天读不到就是
「今天没读到」，不猜、不沿用昨天的值——宁可没有这一行，也不给假数值。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

from ..settings.paths import DATA_DIR
from .utils import today_key

LOGGER = logging.getLogger("GameAutomation")

RESET_HOUR = 4
# 落盘目录（测试 patch 这个模块级名字即可改写到临时目录）
RECORD_DIR = DATA_DIR / "azur_activity"
# 补进日报的任务名（与 ok-ap 的 3 个子任务并列展示）
TASK_NAME = "日常活跃"


def _date_key(date_key: str = "") -> str:
    return str(date_key or "").strip() or today_key(RESET_HOUR)


def record_path(date_key: str = "") -> Path:
    """当天读数文件路径。"""
    return RECORD_DIR / f"{_date_key(date_key)}.json"


def write_record(
    current: int,
    total: int,
    *,
    raw: str = "",
    source: str = "screen_ocr",
    date_key: str = "",
    max_samples: int = 8,
) -> Optional[Path]:
    """写当天读数；参数非法或写盘失败返回 None（旁路数据不许打断任务）。

    同一天多次写入时保留最早与最新各若干条采样，便于事后复核「领之前/领之后」。
    """
    try:
        cur_i, total_i = int(current), int(total)
    except (TypeError, ValueError):
        return None
    if total_i <= 0 or cur_i < 0 or cur_i > total_i:
        LOGGER.debug("[AP活跃度] 读数非法，不落盘: %s/%s", current, total)
        return None
    path = record_path(date_key)
    payload: Dict[str, Any] = {
        "date_key": _date_key(date_key),
        "game_key": "azur_promilia",
        "task_name": TASK_NAME,
        "current": cur_i,
        "total": total_i,
        "source": str(source or "screen_ocr"),
        "raw": str(raw or ""),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "updated_ts": time.time(),
        "samples": [],
    }
    previous = load_record(date_key, max_age_sec=None)
    if previous:
        try:
            if int(previous.get("current") or 0) > cur_i:
                # 当天活跃度只涨不跌：拿更小的值覆盖等于把已有证据弄丢
                # （多轮重跑/误读到别的页面都会走到这里），保留旧值。
                LOGGER.debug(
                    "[AP活跃度] 已有更高读数 %s/%s，忽略本次 %s/%s",
                    previous.get("current"), previous.get("total"), cur_i, total_i,
                )
                return record_path(date_key)
        except (TypeError, ValueError):
            pass
        samples = list(previous.get("samples") or [])
        samples.append({
            "at": payload["updated_at"],
            "current": cur_i,
            "total": total_i,
        })
        payload["samples"] = samples[-max(1, int(max_samples)):]
        payload["first_at"] = str(previous.get("first_at") or previous.get("updated_at") or "")
        payload["first_current"] = previous.get("first_current", previous.get("current"))
    else:
        payload["samples"] = [{"at": payload["updated_at"], "current": cur_i, "total": total_i}]
        payload["first_at"] = payload["updated_at"]
        payload["first_current"] = cur_i
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        LOGGER.debug("[AP活跃度] 落盘失败（忽略）: %s", exc)
        return None
    return path


def load_record(
    date_key: str = "",
    *,
    max_age_sec: Optional[float] = 24 * 3600,
) -> Optional[Dict[str, Any]]:
    """读当天读数；文件缺失/损坏/超龄都返回 None（fail-open，日报只是少一行）。"""
    path = record_path(date_key)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if str(data.get("date_key") or "") != _date_key(date_key):
        return None
    try:
        current = int(data.get("current"))
        total = int(data.get("total"))
    except (TypeError, ValueError):
        return None
    if total <= 0 or current < 0 or current > total:
        return None
    if max_age_sec is not None:
        try:
            age = time.time() - float(data.get("updated_ts") or 0.0)
        except (TypeError, ValueError):
            age = 0.0
        if age > float(max_age_sec):
            # 落盘时间对不上（时钟改动/旧文件残留）：当没读到，不拿它冒充今天的数
            LOGGER.debug("[AP活跃度] 读数超龄，忽略: %s", path.name)
            return None
    data["current"] = current
    data["total"] = total
    return data


def describe(record: Dict[str, Any]) -> str:
    """一句人话：``60/100（未满，差 40）`` / ``100/100（已满）``。"""
    current = int(record.get("current") or 0)
    total = int(record.get("total") or 0)
    if total <= 0:
        return f"{current}/?"
    if current >= total:
        return f"{current}/{total}（已满）"
    return f"{current}/{total}（未满，差 {total - current}）"
