"""蓝色星原抽卡 OCR 链路回归（2026-12-05）。

覆盖「截图 → 版面解析 → 场景识别 → 翻页 → 入库」这条纯本地链路。
协议侧（kcp/sync）与编排侧（job/hub）已有各自套件，本套件只锁 OCR 这层
新增的判定与接线：

1. **版面解析**（``gacha.azur_promilia_ocr``）：物品名匹配（精确/包含/近似）、
   星级来自映射表而非画面、时间解析（含跨年推断）、名称与时间按行带绑定、
   缺时间不编造、跨帧去重。
2. **场景识别**（``runtime.azur_promilia_ocr_collect``）：双证据闸——只有
   标题没有产物、只有产物没有标题都必须判 False（防止把主世界 HUD 当记录页
   写进库，这是静默污染数据）。
3. **池标签判定**：多标签同屏时取高亮（置信度最高）那个；分不出选中态时
   返回空串而不是猜（用错池号会让垫数跨池串味）。
4. **翻页与去重**：重叠行只算一条；连续无变化判定到底；滚动方向为负（向下）。
5. **入库**：端到端写临时库，幂等（第二次全 updated），来源标记为 ocr。

**不碰真实屏幕**：OCR 与滚动全部打桩，进程内不发任何输入。
夹具用明显假的 uid（250000000001）。
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.gacha import azur_promilia_ocr as O  # noqa: E402
from game_auto.runtime import azur_promilia_ocr_collect as C  # noqa: E402
from game_auto.storage.workflow_db import WorkflowDB  # noqa: E402

FAILURES: list[str] = []
FAKE_UID = "250000000001"


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  PASS {name}")
    else:
        FAILURES.append(name)
        print(f"  FAIL {name}  {detail}")


def _item(text, y, conf=0.94, x=300):
    return {
        "text": text,
        "confidence": conf,
        "center": (x, y),
        "box": (x - 40, y - 15, x + 40, y + 15),
    }


def _frame(lines, *, title="观测历史", pools=(), pool_conf=0.95, other_conf=0.62):
    """构造一帧模拟 OCR 结果。"""
    results = []
    if title:
        results.append(_item(title, 60, conf=0.95, x=400))
    for index, (name, conf) in enumerate(pools):
        results.append(_item(name, 100, conf=conf, x=300 + 200 * index))
    y = 200
    for name, time_text in lines:
        results.append(_item(name, y))
        if time_text:
            results.append(_item(time_text, y + 1, conf=0.90, x=900))
        y += 100
    return results


# ---------------------------------------------------------------------------
# 1. 版面解析
# ---------------------------------------------------------------------------


def test_name_index() -> None:
    print("[1] 物品名索引与匹配")
    index = O._build_name_index()
    check("索引覆盖映射表全部产物", len(index) >= 90, str(len(index)))

    hit = O.match_item_name("涂山小玉", index)
    check("精确匹配", hit is not None and hit[0] == "涂山小玉" and hit[1][2] == "5", str(hit))

    hit2 = O.match_item_name("获得 佩佩", index)
    check("包含匹配（OCR 粘连前后缀）", hit2 is not None and hit2[0] == "佩佩", str(hit2))

    hit3 = O.match_item_name("乱码xyz", index)
    check("无关文本不匹配", hit3 is None, str(hit3))

    # 2 字名不做模糊：佩佩/芃芃 编辑距离为 1，模糊会张冠李戴
    hit4 = O.match_item_name("艽艽", index)
    check("2 字名不模糊匹配", hit4 is None, str(hit4))

    # 3 字以上允许 1 字偏差
    hit5 = O.match_item_name("涂山小 玉", index)
    check("3 字以上允许 1 字偏差", hit5 is not None and hit5[0] == "涂山小玉", str(hit5))


def test_time_parse() -> None:
    print("[2] 时间解析")
    text, stamp = O.parse_time_text("2026-12-05 21:03:11")
    check("完整时间", text == "2026-12-05 21:03:11" and stamp > 0, f"{text} {stamp}")

    text2, stamp2 = O.parse_time_text("2026/12/05 21:03")
    check("斜杠+无秒", text2 == "2026-12-05 21:03:00" and stamp2 > 0, text2)

    text3, _ = O.parse_time_text("佩佩")
    check("无时间返回空", text3 == "", text3)

    # 跨年推断：1 月 1 日看 12-31，应归到上一年
    ref = datetime(2027, 1, 1, 10, 0, 0)
    text4, stamp4 = O.parse_time_text("12-31 23:00", now=ref)
    check("跨年推断到上一年", text4.startswith("2026-12-31"), text4)
    check("跨年时间戳正确", stamp4 == int(datetime(2026, 12, 31, 23, 0, 0).timestamp()), str(stamp4))

    # 未来时间同样归上一年
    text5, _ = O.parse_time_text("12-05 21:00", now=datetime(2026, 12, 5, 20, 0, 0))
    check("晚于当前时刻退回上一年", text5.startswith("2025-12-05"), text5)


def test_frame_parse() -> None:
    print("[3] 一帧版面解析")
    results = _frame([
        ("涂山小玉", "2026-12-05 21:03:11"),
        ("寒悠悠", "2026-12-05 20:58:02"),
    ])
    rows = O.parse_history_frame(results, frame_height=900)
    check("解析出 2 条", len(rows) == 2, str(len(rows)))
    check("星级来自映射表（5星）", rows[0].stars == "5", rows[0].stars)
    check("时间按行绑定", rows[0].time_text == "2026-12-05 21:03:11", rows[0].time_text)
    check("第二条时间正确", rows[1].time_text == "2026-12-05 20:58:02", rows[1].time_text)
    check("item_type/item_id 与映射同构",
          rows[0].item_type == "1" and rows[0].item_id == "101010",
          f"{rows[0].item_type}:{rows[0].item_id}")

    # 缺时间的行不能被编造时间
    results2 = _frame([("往事", ""), ("寒悠悠", "2026-12-05 20:58:02")])
    rows2 = O.parse_history_frame(results2, frame_height=900)
    missing = [r for r in rows2 if r.name == "往事"]
    check("缺时间不编造", bool(missing) and missing[0].time_text == "" and missing[0].gacha_time_raw == 0,
          str(missing))

    # 时间离得太远不该被绑到这一行
    far = [
        _item("涂山小玉", 200),
        _item("2026-12-05 21:03:11", 600, conf=0.9, x=900),
    ]
    rows3 = O.parse_history_frame(far, frame_height=900)
    check("超出行带的时间不绑定", bool(rows3) and rows3[0].time_text == "", str(rows3))

    # 空帧
    check("空结果返回空列表", O.parse_history_frame([], frame_height=900) == [])


def test_dedupe() -> None:
    print("[4] 跨帧去重")
    a = O.HistoryRow("涂山小玉", "1", "101010", "5", "2026-12-05 21:03:11", 1, 200, "桃笺为契")
    b = O.HistoryRow("涂山小玉", "1", "101010", "5", "2026-12-05 21:03:11", 1, 320, "桃笺为契")
    c = O.HistoryRow("寒悠悠", "1", "101003", "4", "2026-12-05 20:58:02", 2, 400, "桃笺为契")
    rows = O.dedupe_rows([a, b, c])
    check("同名同时间跨屏去重", len(rows) == 2, str(len(rows)))
    check("去重后按时间升序", rows[0].name == "寒悠悠", rows[0].name)

    # 不同池的同名同时间行不能合并
    d = O.HistoryRow("涂山小玉", "1", "101010", "5", "2026-12-05 21:03:11", 1, 200, "绯影入怀")
    rows2 = O.dedupe_rows([a, d])
    check("不同池不误合并", len(rows2) == 2, str(len(rows2)))


# ---------------------------------------------------------------------------
# 2. 场景识别（双证据闸）
# ---------------------------------------------------------------------------


def test_scene_gate() -> None:
    print("[5] 场景识别双证据")
    good = _frame([("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")])
    det = C.detect_history_page(good, frame_height=900)
    check("标题+产物齐 → 判定为记录页", det.is_history, det.reason)

    hud = [_item("涂山小玉", 200), _item("寒悠悠", 300)]
    det2 = C.detect_history_page(hud, frame_height=900)
    check("只有产物没标题 → 拒绝", not det2.is_history, det2.reason)

    loading = [_item("观测历史", 60, conf=0.95, x=400)]
    det3 = C.detect_history_page(loading, frame_height=900)
    check("只有标题没产物 → 拒绝（可能加载中）", not det3.is_history, det3.reason)

    det4 = C.detect_history_page([], frame_height=900)
    check("空帧 → 拒绝", not det4.is_history, det4.reason)

    # 单条产物不够（HISTORY_MIN_ITEMS=2）
    one = _frame([("涂山小玉", "2026-12-05 21:03:11")])
    det5 = C.detect_history_page(one, frame_height=900)
    check("产物不足 2 条 → 拒绝", not det5.is_history, det5.reason)

    # 低置信度标题不算
    low_title = _frame([("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")])
    low_title[0] = _item("观测历史", 60, conf=0.30, x=400)
    det6 = C.detect_history_page(low_title, frame_height=900)
    check("低置信度标题不算证据", not det6.is_history, det6.reason)


def test_pool_label() -> None:
    print("[6] 卡池标签判定")
    frame = _frame(
        [("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")],
        pools=[("桃笺为契", 0.95), ("绯影入怀", 0.62), ("恒常观测", 0.60)],
    )
    det = C.detect_history_page(frame, frame_height=900)
    check("多标签取高亮选中态", det.pool_label == "桃笺为契", det.pool_label)

    ambiguous = _frame(
        [("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")],
        pools=[("桃笺为契", 0.90), ("绯影入怀", 0.88)],
    )
    det2 = C.detect_history_page(ambiguous, frame_height=900)
    check("分不出选中态 → 不猜池", det2.pool_label == "", det2.pool_label)

    labels = C.pool_label_map()
    check("池名表覆盖映射表 5 个池", len(labels) == 5, str(labels))
    check("池名 → 池号", C.resolve_pool_by_label("桃笺为契", labels) == "1001", "")
    check("查不到返回空串", C.resolve_pool_by_label("不存在的池", labels) == "", "")
    check("池号 → 大类", C.resolve_pool_category("2001") == "2", "")


# ---------------------------------------------------------------------------
# 3. 翻页采集
# ---------------------------------------------------------------------------


def _driver(screens, start=0):
    state = {"i": start, "scrolls": []}

    def scan():
        return screens[min(state["i"], len(screens) - 1)], 900

    def scroll(ticks):
        state["scrolls"].append(ticks)
        state["i"] = min(state["i"] + 1, len(screens) - 1)
        return True

    return scan, scroll, state


def test_paging_and_dedupe() -> None:
    print("[7] 翻页采集与重叠去重")
    s1 = _frame([("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")],
                pools=[("桃笺为契", 0.95)])
    s2 = _frame([("寒悠悠", "2026-12-05 20:58:02"), ("往事", "2026-12-05 20:41:00")],
                pools=[("桃笺为契", 0.95)])
    scan, scroll, state = _driver([s1, s2, s2])
    collector = C.OcrHistoryCollector(1, ocr_scan=scan, scroll_fn=scroll)
    det = collector.prepare()
    check("prepare 认到记录页", det.is_history, det.reason)

    collector.scroll_all_pages()
    result = collector.result()
    names = sorted(record.raw["name"] for record in result.records)
    check("重叠行只算一条", len(result.records) == 3, str(names))
    need = {"往事", "寒悠悠", "涂山小玉"}
    check("三条产物正确", set(names) == need and len(names) == len(need), str(set(names)))
    check("滚动方向向下（负数）", all(t < 0 for t in state["scrolls"]), str(state["scrolls"]))
    check("池号正确映射", {r.pool_id for r in result.records} == {"1001"}, "")
    check("池计数按去重后算", result.pools.get("桃笺为契") == 3, str(result.pools))


def test_paging_static_stop() -> None:
    print("[8] 翻页到底判定")
    s1 = _frame([("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")],
                pools=[("桃笺为契", 0.95)])
    # 只有一屏，之后永远不变
    scan, scroll, state = _driver([s1])
    collector = C.OcrHistoryCollector(1, ocr_scan=scan, scroll_fn=scroll)
    collector.prepare()
    collector.scroll_all_pages()
    result = collector.result()
    check("不变即到底，记录数不膨胀", len(result.records) == 2, str(len(result.records)))
    check("到底后停止翻页", len(state["scrolls"]) <= C.SCROLL_STATIC_STREAK_LIMIT,
          str(state["scrolls"]))


def test_unlabeled_pool_not_misattributed() -> None:
    print("[9] 无池标签的行不被塞进别的池")
    # 第一屏有池标签，第二屏没有（例如翻页后标签被滚出视野）
    s1 = _frame([("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")],
                pools=[("桃笺为契", 0.95)])
    s2 = _frame([("往事", "2026-12-05 20:41:00"), ("诺诺", "2026-12-05 20:30:00")],
                pools=[])
    scan, scroll, _ = _driver([s1, s2, s2])
    collector = C.OcrHistoryCollector(1, ocr_scan=scan, scroll_fn=scroll)
    collector.prepare()
    collector.scroll_all_pages()
    result = collector.result()
    # s2 的行没有池标签，不能被兜底写进「桃笺为契」——宁可跳过也不串池
    names = {record.raw["name"] for record in result.records}
    check("有标签的池照常入库", {"涂山小玉", "寒悠悠"} <= names, str(names))
    check("无标签屏的行不串进别的池", "往事" not in names and "诺诺" not in names, str(names))
    check("pools 与 records 对齐",
          sum(result.pools.values()) == len(result.records), str(result.pools))


def test_single_pool_fallback() -> None:
    print("[10] 单池时无标签行兜底")
    # 全程只有一屏、标签区被滚掉但正文是同一池的记录：应兜底归入该池
    s1 = _frame([("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")],
                pools=[("桃笺为契", 0.95)])
    scan, scroll, _ = _driver([s1])
    collector = C.OcrHistoryCollector(1, ocr_scan=scan, scroll_fn=scroll)
    collector.prepare()
    collector.scroll_all_pages()
    result = collector.result()
    check("单池采集正常入库", len(result.records) == 2, str(len(result.records)))
    check("单池池号正确", {r.pool_id for r in result.records} == {"1001"}, "")


def test_paging_stop_check() -> None:
    print("[11] 可中断")
    s1 = _frame([("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")],
                pools=[("桃笺为契", 0.95)])
    scan, scroll, _state = _driver([s1])
    collector = C.OcrHistoryCollector(1, ocr_scan=scan, scroll_fn=scroll,
                                      stop_check=lambda: True)
    det = collector.prepare()
    check("prepare 在停止状态下仍能识别（只读）", det.is_history, det.reason)
    collector.scroll_all_pages()
    check("停止后不再翻页", collector._pages == 0, str(collector._pages))


def test_not_history_aborts() -> None:
    print("[12] 非记录页不进数据")
    hud = [_item("涂山小玉", 200), _item("寒悠悠", 300)]
    scan, scroll, _ = _driver([hud])
    collector = C.OcrHistoryCollector(1, ocr_scan=scan, scroll_fn=scroll)
    det = collector.prepare()
    check("HUD 不认作记录页", not det.is_history, det.reason)
    check("HUD 不产生记录", collector.result().records == [], "")


# ---------------------------------------------------------------------------
# 4. 入库
# ---------------------------------------------------------------------------


def test_end_to_end_import() -> None:
    print("[13] 端到端入库")
    s1 = _frame([("涂山小玉", "2026-12-05 21:03:11"), ("寒悠悠", "2026-12-05 20:58:02")],
                pools=[("桃笺为契", 0.95)])
    s2 = _frame([("寒悠悠", "2026-12-05 20:58:02"), ("往事", "2026-12-05 20:41:00")],
                pools=[("桃笺为契", 0.95)])

    temp_dir = Path(tempfile.mkdtemp(dir=str(PROJECT_ROOT / ".temp")))
    db_path = temp_dir / "azur_ocr.sqlite3"
    try:
        db = WorkflowDB(str(db_path))
        scan, scroll, _ = _driver([s1, s2, s2])
        outcome = C.collect_and_import(
            1, uid=FAKE_UID, db=db, ocr_scan=scan, scroll_fn=scroll
        )
        check("入库成功", bool(outcome.get("ok")), str(outcome.get("error")))
        check("入库 3 条", int(outcome.get("total") or 0) == 3, str(outcome.get("total")))
        check("成功时 error 为空", outcome.get("error") == "", str(outcome.get("error")))

        rows = db.get_gacha_records("azur_promilia", FAKE_UID)
        check("库里有 3 行", len(rows) == 3, str(len(rows)))
        check("uid 正确落库", all(row["uid"] == FAKE_UID for row in rows), "")
        check("池号落库", {row["uigf_gacha_type"] for row in rows} == {"1001"}, "")
        check("来源标记为 ocr",
              all('"source": "ocr"' in (row.get("raw_json") or "") for row in rows),
              str([row.get("raw_json") for row in rows][:1]))
        check("星级落库", {row["name"]: row["rank_type"] for row in rows}.get("涂山小玉") == "5", "")

        # 幂等：再跑一次不翻倍
        scan2, scroll2, _ = _driver([s1, s2, s2])
        outcome2 = C.collect_and_import(
            1, uid=FAKE_UID, db=db, ocr_scan=scan2, scroll_fn=scroll2
        )
        check("重复导入不新增", int(outcome2.get("inserted") or 0) == 0, str(outcome2))
        check("重复导入走更新", int(outcome2.get("updated") or 0) == 3, str(outcome2))
        check("总行数不翻倍", len(db.get_gacha_records("azur_promilia", FAKE_UID)) == 3, "")
    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


def test_missing_uid() -> None:
    print("[14] 缺 uid 拒写")
    outcome = C.collect_and_import(1, uid="   ", db=None)
    check("缺 uid 直接失败", not outcome.get("ok"), str(outcome))
    check("给出可读原因", "uid" in str(outcome.get("error") or ""), str(outcome.get("error")))


def main() -> int:
    print("=== 蓝色星原抽卡 OCR 链路回归 ===")
    test_name_index()
    test_time_parse()
    test_frame_parse()
    test_dedupe()
    test_scene_gate()
    test_pool_label()
    test_paging_and_dedupe()
    test_paging_static_stop()
    test_unlabeled_pool_not_misattributed()
    test_single_pool_fallback()
    test_paging_stop_check()
    test_not_history_aborts()
    test_end_to_end_import()
    test_missing_uid()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
