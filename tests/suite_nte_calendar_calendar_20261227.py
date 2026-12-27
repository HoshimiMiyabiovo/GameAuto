# -*- coding: utf-8 -*-
"""异环版本活动日历解析 / 「限定棋盘借同角色开市预演区间」回归（2026-12-27）。

夹具：`tests/fixtures/nte_calendar_1p6_ocr.json` —— 1.6「绯愿的终幕曲」官方海报
（postId=559868，`bbs-upload.tajiduo.com/20261215/10100006/VV37KIIV31Q17EJ7M4CSV9SQCH6FLL42.jpeg`，
1920×3323）经项目内 onnxocr v6（CUDA）实跑的 171 条 OCR 行，坐标为海报绝对像素，
**未做人工改写**，含真实误读（姬夏→妮夏、绘璃→绘莉、恶心插影→惑心谲影）与噪声
（轴刻度数字、ARC 水印、`绘0`/`完0`/`*4+1` 残片、卡内说明小字）。

覆盖：
[1] 真实夹具解析：24 条条目（4 限定棋盘 + 4 弧盘研募 + 1 限时领取 + 15 活动日历）；
    噪声不进条目；日期挂给同卡最靠上的标题行；重复识别合并。
[2] 借区间：4 张限定棋盘卡全部按同角色「开市预演」补区间
    （流形理论/生命线 → 12.17~01.07，人偶的悖论/惑心谲影 → 01.07~01.28）。
[3] 角色名匹配：两处同错走精确；两处读法不一致走相似兜底；徽标丢 `S ` 前缀按几何位置补；
    徽标缺失/名字对不上/相似度有歧义时**留空不猜**。
[4] 年份：只印「月.日」，比发帖日晚半年以上算次年（12-15 发帖 → 01.07 是次年）。
[5] 在跑统计：12/17 = 10、12/27 = 12、2027-01-10 = 12（与人工读图核对一致）。
[6] 日期行边界：孤立日期行不造条目。
"""

from __future__ import annotations

import io
import json
import sys
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from game_auto.clients import tajiduo_calendar as cal  # noqa: E402

FAILURES = []
BASE = date(2026, 12, 15)        # 帖子 createTime=1797305623026 → 2026-12-15

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "nte_calendar_1p6_ocr.json"
_DOC = json.loads(FIXTURE.read_text(encoding="utf-8"))
OCR_LINES = [{"text": t, "y0": y, "x0": x} for y, x, t in _DOC["lines"]]


def check(label, ok, detail=None):
    if ok:
        print(f"  PASS {label}")
    else:
        print(f"  FAIL {label}  {detail if detail is not None else ''}")
        FAILURES.append(label)


def ln(y, x, text):
    return {"text": text, "y0": float(y), "x0": float(x)}


def _by_title(entries):
    return {e.title: e for e in entries}


def test_parse_real_ocr():
    print("\n[1] 真实 OCR 夹具解析")
    entries = cal.build_calendar(OCR_LINES, BASE)
    boards = {}
    for e in entries:
        boards[e.board] = boards.get(e.board, 0) + 1
    check("条目总数 24", len(entries) == 24, len(entries))
    check("4 个板块齐全",
          boards == {"限定棋盘": 4, "弧盘研募": 4, "限时领取": 1, "活动日历": 15}, boards)

    titles = set(_by_title(entries))
    check("轴刻度/水印/说明小字/残片不进条目",
          not ({"Nitsa", "NEVERNESS", "Ellie", "ARC", "花", "德", "绘0", "完0", "*4+1",
                "轨外之境>", "茶点下面藏着什么？"} & titles), sorted(titles))
    check("标题至少 2 个汉字", all(cal._cjk_count(t) >= 2 for t in titles), sorted(titles))
    check("日期挂给最靠上的标题行（德沃夏克超级杯赛，不是「完0」）",
          "德沃夏克超级杯赛" in titles and "完0" not in titles, sorted(titles))
    check("OCR 漏检的铸心环线卡被切细后找回",
          "铸心环线<轨外之境>" in titles, sorted(titles))

    m = _by_title(entries)
    check("弧盘研募：标题与日期同一行",
          (m["终局特刊"].start, m["终局特刊"].end) == (date(2026, 12, 17), date(2027, 1, 7)),
          (m["终局特刊"].start, m["终局特刊"].end))
    check("限时领取：标题一行 + 日期下一行",
          (m["环期赠礼<七日签到>"].start, m["环期赠礼<七日签到>"].end)
          == (date(2026, 12, 17), date(2027, 1, 28)),
          (m["环期赠礼<七日签到>"].start, m["环期赠礼<七日签到>"].end))
    check("12.11-12.25 卡（铸心环线）区间正确",
          (m["铸心环线<轨外之境>"].start, m["铸心环线<轨外之境>"].end)
          == (date(2026, 12, 11), date(2026, 12, 25)),
          (m["铸心环线<轨外之境>"].start, m["铸心环线<轨外之境>"].end))


def test_borrow_ranges():
    print("\n[2] 限定棋盘借同角色「开市预演」区间")
    entries = cal.build_calendar(OCR_LINES, BASE)
    m = _by_title(entries)
    expect = {
        "流形理论": (date(2026, 12, 17), date(2027, 1, 7), "妮夏"),
        "生命线": (date(2026, 12, 17), date(2027, 1, 7), "伊洛伊"),
        "人偶的悖论": (date(2027, 1, 7), date(2027, 1, 28), "绘莉"),
        "惑心谲影": (date(2027, 1, 7), date(2027, 1, 28), "残虹"),
    }
    for title, (s, e, who) in expect.items():
        got = m[title]
        check(f"{title} 借到 {s}~{e}（角色 {who}，标 borrowed）",
              got.start == s and got.end == e and got.date_source == "borrowed"
              and got.character == who,
              (got.start, got.end, got.date_source, got.character))
    check("没有区间未知的条目", not [x for x in entries if not x.dated],
          [x.title for x in entries if not x.dated])


def test_character_matching():
    print("\n[3] 角色名匹配")
    # 两处同错：徽标与开市预演都读成「妮夏」→ 精确命中
    a = _by_title(cal.build_calendar([
        ln(100, 80, "限定棋盘"), ln(140, 300, "流形理论"), ln(220, 700, "S 妮夏"),
        ln(400, 80, "活动日历"), ln(440, 300, "妮夏开市预演"), ln(470, 300, "12.17-01.07"),
    ], BASE))
    check("两处同错 → 精确匹配借到区间",
          a["流形理论"].date_source == "borrowed" and a["流形理论"].start == date(2026, 12, 17),
          (a["流形理论"].date_source, a["流形理论"].start))

    # 两处读法不一致：徽标「伊洛伊」/ 开市预演「伊浴伊」→ 相似度 0.67 兜底
    b = _by_title(cal.build_calendar([
        ln(100, 80, "限定棋盘"), ln(140, 300, "生命线"), ln(220, 700, "S 伊洛伊"),
        ln(400, 80, "活动日历"), ln(440, 300, "伊浴伊开市预演"), ln(470, 300, "12.17-01.07"),
    ], BASE))
    check("两处读法不一致 → 相似兜底借到区间",
          b["生命线"].date_source == "borrowed" and b["生命线"].start == date(2026, 12, 17),
          (b["生命线"].date_source, b["生命线"].start))

    # 徽标丢了「S 」前缀：裸名字在卡的右下方 → 按几何位置补
    c = _by_title(cal.build_calendar([
        ln(100, 80, "限定棋盘"), ln(140, 300, "流形理论"), ln(220, 700, "妮夏"),
        ln(400, 80, "活动日历"), ln(440, 300, "妮夏开市预演"), ln(470, 300, "12.17-01.07"),
    ], BASE))
    check("徽标丢 `S ` 前缀 → 仍能借到区间",
          c["流形理论"].date_source == "borrowed" and c["流形理论"].character == "妮夏"
          and "妮夏" not in c,
          (c["流形理论"].date_source, c["流形理论"].character, sorted(c)))

    # 角色对不上：卡上是「陌生角色」，开市预演只有姬夏/绘璃 → 留空不猜
    d = _by_title(cal.build_calendar([
        ln(100, 80, "限定棋盘"), ln(140, 300, "某新棋盘"), ln(220, 700, "S 陌生角色"),
        ln(400, 80, "活动日历"), ln(440, 300, "姬夏开市预演"), ln(470, 300, "12.17-01.07"),
        ln(600, 300, "绘璃开市预演"), ln(630, 300, "01.07-01.28"),
    ], BASE))
    check("角色对不上 → 留空标 unknown（不按位置硬配）",
          d["某新棋盘"].start is None and d["某新棋盘"].date_source == "unknown",
          (d["某新棋盘"].start, d["某新棋盘"].date_source))

    # 徽标缺失：限定棋盘卡没有任何角色名 → 留空不崩
    e = _by_title(cal.build_calendar([
        ln(100, 80, "限定棋盘"), ln(140, 300, "无徽标棋盘"),
        ln(400, 80, "活动日历"), ln(440, 300, "姬夏开市预演"), ln(470, 300, "12.17-01.07"),
    ], BASE))
    check("徽标缺失 → 留空不崩", e["无徽标棋盘"].start is None, e["无徽标棋盘"].start)

    # 歧义：角色名与两条开市预演同样相似（无明/无命）→ 不采信
    f = _by_title(cal.build_calendar([
        ln(100, 80, "限定棋盘"), ln(140, 300, "歧义棋盘"), ln(220, 700, "S 无名"),
        ln(400, 80, "活动日历"),
        ln(440, 300, "无明开市预演"), ln(470, 300, "12.17-01.07"),
        ln(600, 300, "无命开市预演"), ln(630, 300, "01.07-01.28"),
    ], BASE))
    check("相似度有歧义 → 留空不猜", f["歧义棋盘"].start is None, f["歧义棋盘"].start)


def test_year_rollover():
    print("\n[4] 年份推算")
    check("12.11 在发帖日之前 → 本年", cal._resolve_date(12, 11, BASE) == date(2026, 12, 11))
    check("01.07 → 次年", cal._resolve_date(1, 7, BASE) == date(2027, 1, 7))
    check("02.25 → 次年", cal._resolve_date(2, 25, BASE) == date(2027, 2, 25))
    check("非法日期返回 None", cal._resolve_date(2, 30, BASE) is None)


def test_active_counts():
    print("\n[5] 在跑统计（口径：start ≤ 当天 ≤ end）")
    entries = cal.build_calendar(OCR_LINES, BASE)

    d27 = cal.active_on(entries, date(2026, 12, 27))
    names27 = {e.title for e in d27}
    check("12/27 在跑 12 条", len(d27) == 12, len(d27))
    check("12/27 中 borrowed 恰为流形理论/生命线",
          {e.title for e in d27 if e.date_source == "borrowed"} == {"流形理论", "生命线"},
          names27)
    check("12/27 含 12.25 起的零度同行与缄默环线、12.21 起的活力煥能",
          {"零度同行", "缄默环线<轨外之境>", "活力煥能"} <= names27, names27)
    check("12/27 不含 12.25 已结束的铸心环线、01.07 才开始的人偶的悖论",
          not ({"铸心环线<轨外之境>", "人偶的悖论"} & names27), names27)

    d17 = cal.active_on(entries, date(2026, 12, 17))
    check("12/17 在跑 10 条", len(d17) == 10, len(d17))
    check("2027-01-10 在跑 12 条",
          len(cal.active_on(entries, date(2027, 1, 10))) == 12,
          len(cal.active_on(entries, date(2027, 1, 10))))

    day = cal.calendar_for_day(entries, date(2026, 12, 27))
    check("calendar_for_day 结构",
          day["day"] == "2026-12-27" and day["active_count"] == 12
          and len(day["active"]) == 12 and day["undated"] == [], day)


def test_pending_date_edge():
    print("\n[6] 日期行边界")
    entries = cal.build_calendar([
        ln(100, 80, "活动日历"),
        ln(140, 300, "有标题的卡"), ln(170, 300, "12.17-01.28"),
        ln(900, 300, "12.20-12.30"),          # 孤立日期行（窗口内无标题）
    ], BASE)
    check("孤立日期行不造条目", [e.title for e in entries] == ["有标题的卡"],
          [e.title for e in entries])


def main():
    test_parse_real_ocr()
    test_borrow_ranges()
    test_character_matching()
    test_year_rollover()
    test_active_counts()
    test_pending_date_edge()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
