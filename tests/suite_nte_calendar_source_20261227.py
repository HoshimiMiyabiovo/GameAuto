# -*- coding: utf-8 -*-
"""异环活动日历数据源（services/nte_calendar.py）回归（2026-12-27）。

覆盖：
[1] 接线锁：`SOURCE_LABELS` 有 `tajiduo_calendar`、`fetch_nte` 真的去取日历并把
    公告覆盖项剔掉、缓存路径常量落在 data/cache、模块内标签与映射表同值。
[2] 日历条目 → 活动行：日期粒度取 `00:00`/`23:59`、已结束条目剔除、
    context 带板块与「区间借自开市预演」说明、空 url 不崩。
[3] 缓存与节流：帖号没变不重跑 OCR；3 天内不重查帖列表；解析失败保留旧条目并
    记 `last_error`、且 `RETRY_FAILED_HOURS` 内不再重试；条目数低于下限按失败处理。
[4] 公告覆盖去重：公告标题包含日历标题 → 丢日历条目；短标题不参与覆盖判定。
[5] OCR 后端：v6 返回 None 时回落 CPU 版，并按后端名记录。
"""

from __future__ import annotations

import io
import sys
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.services.game_activities as ga  # noqa: E402
import game_auto.services.nte_calendar as nc  # noqa: E402
from game_auto.settings import paths as settings_paths  # noqa: E402

FAILURES = []
NOW = datetime(2026, 12, 27, 10, 0)


def check(label, ok, detail=None):
    if ok:
        print(f"  PASS {label}")
    else:
        print(f"  FAIL {label}  {detail if detail is not None else ''}")
        FAILURES.append(label)


def _doc(entries, post_id=559868, subject="1.6版本「绯愿的终幕曲」活动日历现已发布！"):
    return {
        "version": nc.CACHE_VERSION,
        "post_id": post_id,
        "subject": subject,
        "base_date": "2026-12-15",
        "web_url": f"https://webstatic.tajiduo.com/bbs/post-detail/index.html?postId={post_id}",
        "image_url": "https://bbs-upload.tajiduo.com/x.jpeg",
        "ocr_backend": "onnxocr_v6",
        "parsed_at": NOW.strftime("%Y-%m-%dT%H:%M:%S"),
        "last_checked_at": NOW.strftime("%Y-%m-%dT%H:%M:%S"),
        "entries": entries,
    }


def _entry(title, start, end, board="04 活动日历", character="", date_source="printed"):
    return {"board": board, "title": title, "start": start, "end": end,
            "date_source": date_source, "character": character}


def test_wiring():
    print("\n[1] 接线锁")
    check("SOURCE_LABELS 有塔吉多活动日历",
          ga.SOURCE_LABELS.get(nc.SOURCE_KEY) == "塔吉多活动日历",
          ga.SOURCE_LABELS.get(nc.SOURCE_KEY))
    check("模块内标签与映射表同值", ga.SOURCE_LABELS[nc.SOURCE_KEY] == nc.SOURCE_LABEL,
          (nc.SOURCE_LABEL, ga.SOURCE_LABELS.get(nc.SOURCE_KEY)))
    check("source_label() 认这个来源",
          ga.source_label(nc.SOURCE_KEY) == "塔吉多活动日历", ga.source_label(nc.SOURCE_KEY))

    src = Path(ga.__file__).read_text(encoding="utf-8")
    check("fetch_nte 里接了日历", "nte_calendar.calendar_rows" in src)
    check("fetch_nte 里剔了公告覆盖项", "nte_calendar.drop_covered_by" in src)
    check("日历失败被 try/except 包住", "异环活动日历不可用" in src)

    check("缓存路径在 data/cache",
          settings_paths.NTE_CALENDAR_CACHE.name == "nte_calendar.json"
          and settings_paths.NTE_CALENDAR_CACHE.parent.name == "cache",
          settings_paths.NTE_CALENDAR_CACHE)
    check("海报缓存路径在 data/cache",
          settings_paths.NTE_CALENDAR_POSTER.parent.name == "cache",
          settings_paths.NTE_CALENDAR_POSTER)


def test_rows_mapping():
    print("\n[2] 日历条目 → 活动行")
    entries = [
        _entry("流形理论", "2026-12-17", "2027-01-07", board="01 限定棋盘",
               character="妮夏", date_source="borrowed"),
        _entry("铸心环线<轨外之境>", "2026-12-11", "2026-12-25"),
        _entry("零度同行", "2026-12-25", "2027-01-28"),
    ]
    with patch.object(nc, "refresh", lambda now=None, force=False: _doc(entries)):
        rows = nc.calendar_rows(NOW)

    check("已结束条目被剔除（铸心环线 12-25 截止）",
          [r["title"] for r in rows] == ["流形理论", "零度同行"], [r["title"] for r in rows])
    first = rows[0]
    check("起点取 00:00、截止取 23:59",
          first["start"] == "2026-12-17 00:00" and first["end"] == "2027-01-07 23:59",
          (first["start"], first["end"]))
    check("game/source 正确", first["game"] == "异环" and first["source"] == nc.SOURCE_KEY,
          (first["game"], first["source"]))
    check("url 指向帖子 web 页", "postId=559868" in first["url"], first["url"])
    check("context 带板块与借区间说明",
          "01 限定棋盘" in first["context"] and "开市预演" in first["context"]
          and "妮夏" in first["context"] and nc.SOURCE_LABEL in first["context"],
          first["context"])

    no_url = _doc([_entry("无链接活动", "2026-12-20", "2027-01-01")])
    no_url["web_url"] = ""
    with patch.object(nc, "refresh", lambda now=None, force=False: no_url):
        rows2 = nc.calendar_rows(NOW)
    check("空 url 不崩", len(rows2) == 1 and rows2[0]["url"] == "", rows2)


def test_cache_and_throttle():
    print("\n[3] 缓存与节流")
    entries = [_entry(f"活动{i}", "2026-12-17", "2027-01-07") for i in range(nc.MIN_DATED_ENTRIES)]
    fresh = _doc(entries)

    calls = {"ocr": 0, "latest": 0}

    def fake_ocr(_path):
        calls["ocr"] += 1
        return [], "onnxocr_v6"

    with patch.object(nc, "load_cache", lambda path=None: dict(fresh, parsed_at="2026-12-26T00:00:00")), \
            patch.object(nc, "save_cache", lambda doc, path=None: True), \
            patch.object(nc, "ocr_poster", fake_ocr), \
            patch.object(nc, "latest_calendar_post", None, create=True):
        doc = nc.refresh(NOW)
        check("3 天内直接用缓存（不查帖不 OCR）",
              doc is not None and calls["ocr"] == 0, calls)

    # 帖号相同 → 只更新核对时间，不 OCR
    latest = {"post_id": 559868, "subject": fresh["subject"], "base_date": date(2026, 12, 15),
              "image_url": "u", "web_url": "w"}
    saved = {}
    with patch.object(nc, "load_cache",
                      lambda path=None: dict(fresh, parsed_at="2026-12-01T00:00:00",
                                             last_checked_at="2026-12-01T00:00:00")), \
            patch.object(nc, "save_cache", lambda doc, path=None: saved.update(doc) or True), \
            patch.object(nc, "ocr_poster", fake_ocr):
        import game_auto.clients.tajiduo_calendar as kal
        with patch.object(kal, "latest_calendar_post", lambda: latest):
            doc = nc.refresh(NOW)
    check("帖号没变 → 不 OCR 且更新 last_checked_at",
          calls["ocr"] == 0 and saved.get("last_checked_at") == NOW.strftime("%Y-%m-%dT%H:%M:%S"),
          (calls, saved.get("last_checked_at")))

    # 解析失败 → 保留旧条目 + last_error，且 6h 内不再重试
    fail_saved = {}
    with patch.object(nc, "load_cache",
                      lambda path=None: dict(fresh, parsed_at="2026-12-01T00:00:00",
                                             last_checked_at="2026-12-01T00:00:00")), \
            patch.object(nc, "save_cache", lambda doc, path=None: fail_saved.update(doc) or True), \
            patch.object(nc, "ocr_poster", lambda _p: ([], "onnxocr_v6")):
        import game_auto.clients.tajiduo_calendar as kal
        with patch.object(kal, "latest_calendar_post", lambda: dict(latest, post_id=999)), \
                patch.object(kal, "download_poster", lambda url, dest: {"sha256": "x", "bytes": 1}):
            doc = nc.refresh(NOW)
    check("OCR 空 → 保留旧条目并记 last_error",
          doc and doc.get("last_error") and len(doc.get("entries") or []) == len(entries),
          (doc or {}).get("last_error"))

    again = {"ocr": 0}
    with patch.object(nc, "load_cache", lambda path=None: dict(fail_saved)), \
            patch.object(nc, "save_cache", lambda doc, path=None: True), \
            patch.object(nc, "ocr_poster", lambda _p: (again.update(ocr=again["ocr"] + 1), ([], "x"))[1]):
        nc.refresh(NOW)
    check("失败后 RETRY_FAILED_HOURS 内不再重试", again["ocr"] == 0, again)

    # 条目数低于下限 → 判失败
    thin_saved = {}
    with patch.object(nc, "load_cache",
                      lambda path=None: dict(fresh, parsed_at="2026-12-01T00:00:00",
                                             last_checked_at="2026-12-01T00:00:00")), \
            patch.object(nc, "save_cache", lambda doc, path=None: thin_saved.update(doc) or True), \
            patch.object(nc, "ocr_poster", lambda _p: ([{"text": "x", "score": 1.0, "x0": 0,
                                                        "y0": 0, "x1": 1, "y1": 1}], "onnxocr_v6")):
        import game_auto.clients.tajiduo_calendar as kal
        with patch.object(kal, "latest_calendar_post", lambda: dict(latest, post_id=888)), \
                patch.object(kal, "download_poster", lambda url, dest: {"sha256": "x", "bytes": 1}), \
                patch.object(kal, "build_calendar", lambda lines, base: []):
            doc = nc.refresh(NOW)
    check("解析条目过少 → 判失败（写下限提示）",
          "过少" in str((doc or {}).get("last_error") or ""), (doc or {}).get("last_error"))


def test_drop_covered():
    print("\n[4] 公告覆盖去重")
    cal_rows = [
        {"game": "异环", "title": "终局特刊"},
        {"game": "异环", "title": "流形理论"},
        {"game": "异环", "title": "七日签到"},
    ]
    ann_rows = [{"game": "异环", "title": "「终局特刊」弧盘研募计划即将开启！"}]
    kept = nc.drop_covered_by(cal_rows, ann_rows)
    check("公告标题包含日历标题 → 丢日历条目",
          [r["title"] for r in kept] == ["流形理论", "七日签到"], [r["title"] for r in kept])
    kept2 = nc.drop_covered_by([{"title": "七日"}, {"title": "环期赠礼<七日签到>"}],
                               [{"title": "环期赠礼七日签到活动开启"}])
    check("短标题(<3字)不参与覆盖判定", [r["title"] for r in kept2] == ["七日"],
          [r["title"] for r in kept2])
    check("无公告时不删任何条目", len(nc.drop_covered_by(cal_rows, [])) == 3)


def test_ocr_backend():
    print("\n[5] OCR 后端回落")
    with patch.object(nc, "_ocr_with_v6", lambda _p: None), \
            patch.object(nc, "_ocr_with_cpu", lambda _p: [{"text": "x", "score": 0, "x0": 0,
                                                          "y0": 0, "x1": 1, "y1": 1}]):
        lines, backend = nc.ocr_poster(Path("dummy.jpg"))
    check("v6 不可用 → 退 CPU 并如实记后端名",
          backend == "rapidocr_cpu" and len(lines) == 1, (backend, len(lines)))
    with patch.object(nc, "_ocr_with_v6",
                      lambda _p: [{"text": "y", "score": 1.0, "x0": 0, "y0": 0, "x1": 1, "y1": 1}]), \
            patch.object(nc, "_ocr_with_cpu", lambda _p: ([], "")):
        _lines, backend2 = nc.ocr_poster(Path("dummy.jpg"))
    check("v6 可用 → 用 v6", backend2 == "onnxocr_v6", backend2)


def main():
    test_wiring()
    test_rows_mapping()
    test_cache_and_throttle()
    test_drop_covered()
    test_ocr_backend()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
