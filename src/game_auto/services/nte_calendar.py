# -*- coding: utf-8 -*-
"""异环版本活动日历数据源（活动提醒页的补充来源）。

为什么不只用公告：2026-12-27 实测，官方公告流只能覆盖 5 条「进行中」异环活动，
而 1.6 版活动日历海报上当天实际在跑 12 条。日历里的条目（限定棋盘/弧盘研募/
七日签到/开市预演/环线…）大部分**没有独立公告**，只有一张 1920×3323 的长图。

数据链（`clients/tajiduo_calendar.py` 负责）：
    searchPost(keyword=活动日历) → 官方号 uid=10100006 最新一篇 → getPostFull
    → images[0].url → 本模块下载海报 → OCR → 解析 → 借同角色区间

OCR 引擎口径（与 `services/announcement_ocr.py` 的 CPU 口径不同，理由在实测）：
- **优先 runtime 的 onnxocr PP-OCRv6（CUDA）**：与流程判定同一引擎，海报切块后
  24 条条目全召回（12/17、12/27、2027-01-10 分别 10/12/12 条，与人工读图一致）。
- **兜底 RapidOCR（CPU）**：2026-12-27 同一张图实测明显更差——弧盘研募的四个日期
  错位（终局特刊/花礼特刊互换）、4 张限定棋盘卡有 3 张角色对不上导致借不到区间，
  12/27 只数出 9 条。所以 CPU 版只作"引擎起不来也别整源失败"的保险，结果照旧
  落缓存，`ocr_backend` 字段记明用的哪套（便于发现降级）。
- 这是 services 层对 runtime OCR 的唯一例外：依赖倒置，由 ui 层（唯一调用方活动
  刷新）在启动时通过 `register_v6_provider` 注入 runtime 的 v6 引擎提供者，
  services 不直接 import runtime（`suite_module_dependency_guard` 分层约束）；
  只在**新版本海报**时触发一次，全程 try/except 包裹，引擎不可用不影响其它数据源。

成本控制：海报按帖缓存（`data/cache/nte_calendar.json`）。帖号没变就一个 OCR 都
不跑；OCR 失败也只按 `RETRY_FAILED_HOURS` 重试，不会每次刷新都重来（冷加载曾实测
卡 22 分钟，见 runtime/ocr_click_tester 注释）。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..settings.paths import (
    NTE_CALENDAR_CACHE,
    NTE_CALENDAR_POSTER,
    is_production_data_path,
    is_test_process,
)
from . import announcement_ocr

logger = logging.getLogger("GameAutomation.GameActivities")

GAME_NAME = "异环"
SOURCE_KEY = "tajiduo_calendar"
# 与 game_activities.SOURCE_LABELS 同值；这里留常量避免模块级循环导入
SOURCE_LABEL = "塔吉多活动日历"

CACHE_VERSION = 1
# 海报切块：宽两列各 1060（海报 1920 宽，左右各留 200 重叠），纵向 300 高、重叠 100。
# 实测 1060×480 的大块会把左侧深色卡整张漏检（丢了「铸心环线 12.11-12.25」），
# 300 高可全召回；再小收益不大而调用次数翻倍。
TILE_COLS = ((0, 1060), (860, 1920))
TILE_HEIGHT = 300
TILE_OVERLAP = 100
# 解析出的有用条目下限：低于这个数按"识别失败"处理、保留旧缓存并写明原因。
# 目的是别让一次 OCR 掉字把 12 条活动静默变成 3 条（漏卡不会报错是本源已知弱点）。
MIN_DATED_ENTRIES = 8
# 识别失败后的重试间隔（小时）：避免每次活动刷新都重跑一遍冷加载 OCR
RETRY_FAILED_HOURS = 6.0
# 距上次成功超过这个天数就重查一次帖列表（版本内帖号不变，但官方可能补图改期）
REFRESH_AFTER_DAYS = 3.0

_LOCK = threading.RLock()


# ── 缓存读写 ─────────────────────────────────────────────────────

def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _parse_iso(value: Any) -> Optional[datetime]:
    try:
        return datetime.strptime(str(value or ""), "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None


def load_cache(path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    target = path or NTE_CALENDAR_CACHE
    try:
        doc = json.loads(Path(target).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("version") != CACHE_VERSION:
        return None
    return doc


def save_cache(doc: Dict[str, Any], path: Optional[Path] = None) -> bool:
    """原子写缓存；测试进程不写生产数据目录（与活动缓存同约定）。"""
    target = Path(path or NTE_CALENDAR_CACHE)
    if is_test_process() and is_production_data_path(target):
        logger.debug("[异环日历] 测试进程跳过写入生产缓存: %s", target)
        return False
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
        return True
    except OSError as exc:
        logger.warning("[异环日历] 缓存写入失败: %s", exc)
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        return False


# ── OCR ──────────────────────────────────────────────────────────

_V6_ENGINE = None
_V6_STATE: Optional[bool] = None
_V6_PROVIDER: Optional[Callable[[Any], Any]] = None


def register_v6_provider(provider: Optional[Callable[[Any], Any]]) -> None:
    """注入 v6 OCR 引擎提供者（runtime 层由 ui 转交，services 不反向 import runtime）。

    `provider(logger)` 返回引擎或 None；未注册时 `_v6_engine()` 直接退 CPU 兜底。
    重复注册会清掉已缓存的引擎判定，下次识别按新提供者重新解析。
    """
    global _V6_PROVIDER, _V6_ENGINE, _V6_STATE
    _V6_PROVIDER = provider
    _V6_ENGINE = None
    _V6_STATE = None


def _v6_engine():
    """runtime 的 onnxocr v6 单例（与流程判定共用）；不可用返回 None。

    优先复用 runtime 已建好的单例（避免第二套 CUDA session 多吃 ~700MB 显存），
    拿不到再自己建一个 v6 引擎；两者都失败就退 CPU 版。引擎提供者由 ui 层注册
    （`_get_onnxocr_engine` 单例优先、失败自建，逻辑在 ui/bridge_views/activities.py）。
    """
    global _V6_ENGINE, _V6_STATE
    if _V6_STATE is not None:
        return _V6_ENGINE if _V6_STATE else None
    with _LOCK:
        if _V6_STATE is not None:
            return _V6_ENGINE if _V6_STATE else None
        engine = None
        provider = _V6_PROVIDER
        if provider is None:
            logger.debug("[异环日历] 未注册 v6 OCR 引擎提供者，直接退 CPU 兜底")
        else:
            try:
                engine = provider(logger)
            except Exception as exc:  # noqa: BLE001 - 缺依赖/无 CUDA 都走这里
                logger.debug("[异环日历] runtime OCR 引擎不可用: %s", exc)
        _V6_ENGINE = engine
        _V6_STATE = engine is not None
        if engine is None:
            logger.warning("[异环日历] v6 OCR 引擎不可用，海报识别将退 CPU 版（精度明显下降）")
        return _V6_ENGINE


def _tiles(width: int, height: int):
    """按 TILE_* 切块，产出 (x0, y0, x1, y1)：两列（左右各 1060 宽，宽图才有右列）。"""
    cols = [(0, min(TILE_COLS[0][1], width))]
    if width > TILE_COLS[0][1]:
        cols.append((max(0, width - TILE_COLS[1][1]), width))
    rows = []
    y = 0
    while y < height:
        rows.append((y, min(y + TILE_HEIGHT + TILE_OVERLAP, height)))
        y += TILE_HEIGHT
    for x0, x1 in cols:
        for y0, y1 in rows:
            yield x0, y0, x1, y1


def _ocr_with_v6(path: Path) -> Optional[List[Dict[str, Any]]]:
    engine = _v6_engine()
    if engine is None:
        return None
    try:
        import numpy as np
        from PIL import Image

        img = Image.open(path).convert("RGB")
        width, height = img.size
        lines: List[Dict[str, Any]] = []
        for x0, y0, x1, y1 in _tiles(width, height):
            crop = np.asarray(img.crop((x0, y0, x1, y1)))
            results, _timing = engine(crop)
            for box, text, score in results:
                xs = [x0 + float(p[0]) for p in box]
                ys = [y0 + float(p[1]) for p in box]
                lines.append({
                    "text": str(text),
                    "score": float(score),
                    "x0": min(xs), "y0": min(ys),
                    "x1": max(xs), "y1": max(ys),
                })
        return _dedupe_lines(lines)
    except Exception as exc:  # noqa: BLE001 - 引擎/模型/图像任一失败都退兜底
        logger.warning("[异环日历] v6 海报识别失败（%s），退 CPU 兜底", exc)
        return None


def _ocr_with_cpu(path: Path) -> List[Dict[str, Any]]:
    """RapidOCR 兜底：只返回全文行，坐标按行序伪造（借区间能力会退化）。"""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return []
    text = announcement_ocr.ocr_image_text(data)
    lines: List[Dict[str, Any]] = []
    for idx, raw in enumerate(text.splitlines()):
        raw = raw.strip()
        if raw:
            y = float(idx * 40)
            lines.append({"text": raw, "score": 0.0, "x0": 0.0, "y0": y, "x1": 1920.0, "y1": y + 30})
    return lines


def _dedupe_lines(lines: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """重叠切块会把同一行识别两遍：文本相同且中心距 <24px 的只留高分那条。"""
    kept: List[Dict[str, Any]] = []
    for line in sorted(lines, key=lambda d: -float(d.get("score") or 0.0)):
        dup = any(
            k["text"] == line["text"]
            and abs(k["x0"] - line["x0"]) < 24
            and abs(k["y0"] - line["y0"]) < 24
            for k in kept
        )
        if not dup:
            kept.append(line)
    kept.sort(key=lambda d: (d["y0"], d["x0"]))
    return kept


def ocr_poster(path: Path) -> Tuple[List[Dict[str, Any]], str]:
    """海报 OCR，返回 (行, 后端名)。v6 优先，失败退 CPU 版。"""
    lines = _ocr_with_v6(path)
    if lines:
        return lines, "onnxocr_v6"
    return _ocr_with_cpu(path), "rapidocr_cpu"


# ── 抓取 + 解析 + 缓存 ───────────────────────────────────────────

def _entry_to_dict(entry) -> Dict[str, Any]:
    return entry.to_dict()


def _build_doc(latest: Dict[str, Any], lines: Sequence[Dict[str, Any]],
               backend: str, poster_meta: Dict[str, Any],
               now: datetime) -> Dict[str, Any]:
    from ..clients import tajiduo_calendar as kal

    entries = kal.build_calendar(lines, latest["base_date"])
    dated = [e for e in entries if e.dated]
    if len(dated) < MIN_DATED_ENTRIES:
        raise RuntimeError(
            f"海报解析条目过少（{len(dated)} < {MIN_DATED_ENTRIES}），按识别失败处理"
        )
    return {
        "version": CACHE_VERSION,
        "post_id": latest.get("post_id"),
        "subject": latest.get("subject") or "",
        "base_date": latest["base_date"].isoformat(),
        "web_url": latest.get("web_url") or "",
        "image_url": latest.get("image_url") or "",
        "image_sha256": poster_meta.get("sha256") or "",
        "image_bytes": int(poster_meta.get("bytes") or 0),
        "ocr_backend": backend,
        "ocr_line_count": len(lines),
        "entry_count": len(entries),
        "dated_count": len(dated),
        "borrowed_count": sum(1 for e in entries if e.date_source == "borrowed"),
        "parsed_at": _iso(now),
        "entries": [_entry_to_dict(e) for e in entries],
    }


def refresh(now: Optional[datetime] = None, force: bool = False) -> Optional[Dict[str, Any]]:
    """按需刷新日历缓存：帖号没变就不 OCR。

    返回缓存文档（可能是旧的）；拿不到任何数据返回 None。永不抛异常给上层，
    失败原因写进返回文档的 `last_error` 与日志。
    """
    from ..clients import tajiduo_calendar as kal

    now = now or datetime.now()
    with _LOCK:
        cached = load_cache()
        if not force and cached and cached.get("entries"):
            last_checked = (_parse_iso(cached.get("last_checked_at"))
                            or _parse_iso(cached.get("parsed_at")))
            if last_checked and (now - last_checked).total_seconds() < REFRESH_AFTER_DAYS * 86400:
                return cached
            if cached.get("last_error"):
                last_try = _parse_iso(cached.get("last_attempt_at")) or last_checked
                if last_try and (now - last_try).total_seconds() < RETRY_FAILED_HOURS * 3600:
                    return cached

        try:
            latest = kal.latest_calendar_post()
        except Exception as exc:  # noqa: BLE001 - 网络问题不该拖垮活动刷新
            logger.warning("[异环日历] 查询最新日历帖失败: %s", exc)
            return _mark_error(cached, now, f"查询最新日历帖失败: {exc}")

        if not latest:
            return _mark_error(cached, now, "没有找到官方活动日历帖")
        if cached and str(cached.get("post_id")) == str(latest.get("post_id")) \
                and cached.get("entries") and not force:
            # 版本没变：只更新"最近核对时间"，不重跑 OCR
            cached = dict(cached)
            cached["last_checked_at"] = _iso(now)
            cached.pop("last_error", None)
            save_cache(cached)
            return cached

        try:
            logger.info("[异环日历] 新海报《%s》，开始识别（新版本首次会加载 OCR 引擎，可能较慢）",
                        latest.get("subject") or latest.get("post_id"))
            meta = kal.download_poster(latest["image_url"], NTE_CALENDAR_POSTER)
            lines, backend = ocr_poster(Path(NTE_CALENDAR_POSTER))
            if not lines:
                raise RuntimeError("OCR 没读到任何文本（引擎不可用或海报异常）")
            doc = _build_doc(latest, lines, backend, meta, now)
        except Exception as exc:  # noqa: BLE001 - 解析/下载/OCR 失败都保留旧缓存
            logger.warning("[异环日历] 海报解析失败: %s", exc)
            return _mark_error(cached, now, f"海报解析失败: {exc}")

        save_cache(doc)
        logger.info(
            "[异环日历] 《%s》解析完成：%d 条（%d 条有区间，%d 条区间借自开市预演），OCR=%s",
            doc["subject"], doc["entry_count"], doc["dated_count"],
            doc["borrowed_count"], doc["ocr_backend"],
        )
        return doc


def _mark_error(cached: Optional[Dict[str, Any]], now: datetime,
                message: str) -> Optional[Dict[str, Any]]:
    """失败时把原因与尝试时间写回缓存（旧条目保留），便于下次按间隔重试与界面排查。"""
    doc = dict(cached or {"version": CACHE_VERSION, "entries": []})
    doc["last_error"] = message
    doc["last_attempt_at"] = _iso(now)
    save_cache(doc)
    return doc


# ── 对外：活动条目 ───────────────────────────────────────────────

def calendar_rows(today: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """把日历条目转成活动提醒的行（game/title/source/url/start/end/context）。

    区间只有日期粒度（海报印的是 `12.17-01.07`），起点取当天 00:00、截止取
    23:59——宁可晚判"已结束"，也不因为按 04:59 截断而提前把还能做的活动藏掉。
    """
    now = today or datetime.now()
    doc = refresh(now)
    if not doc or not doc.get("entries"):
        return []
    rows: List[Dict[str, Any]] = []
    for entry in doc["entries"]:
        if not isinstance(entry, dict):
            continue
        start = _parse_day(entry.get("start"))
        end = _parse_day(entry.get("end"))
        if end is None or end < now.date():
            continue
        board = str(entry.get("board") or "")
        title = str(entry.get("title") or "").strip()
        if not title:
            continue
        who = str(entry.get("character") or "").strip()
        ctx = f"{board}｜版本活动日历《{doc.get('subject') or ''}》"
        if who:
            ctx += f"（角色：{who}）"
        if entry.get("date_source") == "borrowed":
            ctx += "；区间按同角色「开市预演」补"
        ctx += f"；来源 {SOURCE_LABEL}，日期粒度"
        rows.append({
            "game": GAME_NAME,
            "title": title,
            "source": SOURCE_KEY,
            "url": doc.get("web_url") or "",
            "start": start.strftime("%Y-%m-%d 00:00") if start else "",
            "end": end.strftime("%Y-%m-%d 23:59"),
            "context": ctx,
        })
    return rows


def _parse_day(value: Any) -> Optional[date]:
    try:
        return datetime.strptime(str(value or ""), "%Y-%m-%d").date()
    except ValueError:
        return None


_TOKEN_RE = re.compile(r"[「」『』《》【】<>＜＞\s·\-—_/|()（）]+")


def _norm_title(text: Any) -> str:
    return _TOKEN_RE.sub("", str(text or ""))


def drop_covered_by(calendar_rows_in: Sequence[Dict[str, Any]],
                    other_rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """去掉已被公告覆盖的日历条目（公告那条有精确到分钟的时间，优先它）。

    判定：公告标题规范化后包含日历标题（或反之）且日历标题 ≥3 字。
    实测覆盖例子：公告「「终局特刊」弧盘研募计划即将开启」覆盖日历「终局特刊」。
    """
    others = [_norm_title(r.get("title")) for r in other_rows if isinstance(r, dict)]
    keep: List[Dict[str, Any]] = []
    for row in calendar_rows_in:
        name = _norm_title(row.get("title"))
        if len(name) >= 3 and any(name in o or o in name for o in others if o):
            logger.debug("[异环日历] 「%s」已由公告覆盖，跳过", row.get("title"))
            continue
        keep.append(row)
    return keep


def calendar_status() -> Dict[str, Any]:
    """给界面/日志看的源状态摘要（不含条目正文）。"""
    doc = load_cache() or {}
    return {
        "post_id": doc.get("post_id"),
        "subject": doc.get("subject"),
        "parsed_at": doc.get("parsed_at"),
        "ocr_backend": doc.get("ocr_backend"),
        "entry_count": doc.get("entry_count") or len(doc.get("entries") or []),
        "borrowed_count": doc.get("borrowed_count"),
        "last_error": doc.get("last_error"),
    }
