# -*- coding: utf-8 -*-
"""暖暖抽卡真实抽序回归（2026-11-29）。

背景：tlog 返回行序为「批间新→旧、批内保持开抽顺序」，即真实抽序；此前
(time, item_id) 重排把同秒十连内部顺序打散，垫数与游戏内官方页对不上
（池 77 官方垫 9，重排后算成 16）。另有 record_id 字典序跨位数乱序
（997~999 被排到 1000 后）同秒批被打散的问题。

覆盖：
1. _normalize_pool_rows 稳定时间序：同秒批内保持文件序（= API 行序）；
2. nikki_record_sort_key 数值序号键：999→1000 跨位数不乱序；
3. 合并文档（pulls + pearpal）解析与 DB 记录生成；
4. hub 每池选源：raw/pearpal 混合装配，垫数与官方口径一致；
5. _read_store_file 兼容合并文档缓存。

跑法：.venv\\Scripts\\python.exe tests\\suite_nikki_draw_order_20261129.py
"""

import json
import sys
import tempfile
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


# ── 测试夹具 ────────────────────────────────────────────────────

# 真实抽序（旧→新）为基准，文件/API 序 = 整列反转（新→旧，同秒批内也是
# 后抽在前——与游戏内「共鸣详情」显示逐行一致，2026-11-29 官方截图实证）。
# 结构（物品 ID 用假 ID，hub 侧用 DB rank_type 判定）：
# 批 A(T1) 10 抽无五星；批 B(T2) 10 抽，五星在开抽序第 7 位（=第 17 抽）；
# 批 C(T3) 10 抽无五星；批 D(T4) 10 抽，两个五星在开抽序第 2/9 位
# （=第 32/39 抽）；其后 2 条单抽（第 41/42 抽）→ 垫 3。
TRUE_ORDER = (
    [("2026-10-25 17:35:15", 100 + i) for i in range(10)]
    + [("2026-10-25 17:35:35", 200 + i) for i in range(6)]
    + [("2026-10-25 17:35:35", 299)]
    + [("2026-10-25 17:35:35", 200 + i) for i in range(6, 9)]
    + [("2026-10-25 17:36:02", 300 + i) for i in range(10)]
    + [("2026-10-25 17:36:48", 400), ("2026-10-25 17:36:48", 498)]
    + [("2026-10-25 17:36:48", 400 + i) for i in range(2, 8)]
    + [("2026-10-25 17:36:48", 499), ("2026-10-25 17:36:48", 408)]
    + [("2026-10-25 18:00:01", 500), ("2026-10-25 18:00:02", 501)]
)
# 文件/API 序 = 真序整列反转
FILE_ROWS = list(reversed(TRUE_ORDER))
FIVE_IDS = {"299", "498", "499"}


def _gap_report(rows):
    """按分析口径（整列反转 = 真实抽序）计算五星位置/间隔/垫数。"""
    from game_auto.gacha.nikki_resonance_analysis import _normalize_pool_rows

    ordered = _normalize_pool_rows(rows)
    five_pos = [i + 1 for i, (_, item) in enumerate(ordered) if str(item) in FIVE_IDS]
    gaps = [five_pos[0]] + [five_pos[i] - five_pos[i - 1] for i in range(1, len(five_pos))]
    return ordered, five_pos, gaps, len(ordered) - five_pos[-1]


def main():
    from game_auto.gacha.nikki_resonance_analysis import (
        nikki_record_sort_key,
        nikki_to_db_records,
    )
    from game_auto.gacha.nikki_resonance_fetch import _read_store_file

    print("[1] _normalize_pool_rows 整列反转=真实抽序（核心回归）")
    ordered, five_pos, gaps, pity = _gap_report(FILE_ROWS)
    check("总抽数", len(ordered) == 42, f"实际 {len(ordered)}")
    check("时间升序", [r[0] for r in ordered] == sorted(r[0] for r in ordered))
    check("反转复现真序", ordered == TRUE_ORDER, "反转结果与真序不一致")
    check("五星位置=真实抽序", five_pos == [17, 32, 39], f"实际 {five_pos}")
    check("间隔", gaps == [17, 15, 7], f"实际 {gaps}")
    check("垫数", pity == 3, f"实际 {pity}")
    # 同秒批内：文件序是「后抽在前」，反转后必须恢复开抽顺序（五星在第 7 位）
    batch_b = [item for t, item in ordered if t == "2026-10-25 17:35:35"]
    check("批内反转复原（批 B）", batch_b[6] == 299 and batch_b[:3] == [200, 201, 202], f"实际 {batch_b[:8]}")
    # 回归守卫：旧「稳定排序保留文件序」做法会把五星排到第 13 位
    from game_auto.gacha.nikki_resonance_analysis import _normalize_pool_rows as _npr
    stale = sorted([list(r) for r in FILE_ROWS], key=lambda r: r[0])
    stale_pos = [i + 1 for i, r in enumerate(stale) if str(r[1]) in FIVE_IDS]
    check("旧做法确实会错位（守卫有意义）", stale_pos != [17, 32, 39], f"旧做法 {stale_pos}")


    print("[2] nikki_record_sort_key 数值序号键")
    scrambled = []
    for idx in list(range(997, 1007)):
        scrambled.append({
            "record_id": f"nikki_1_77_{idx}",
            "time": "2026-10-25 17:39:57",
            "item_id": str(600 + idx - 997),
        })
    ordered_ids = [r["item_id"] for r in sorted(scrambled, key=nikki_record_sort_key)]
    check("999→1000 跨位数不乱序", ordered_ids == [str(600 + i) for i in range(10)], f"实际 {ordered_ids}")
    check("非数字尾号排最前", nikki_record_sort_key({"record_id": "legacy_x", "time": "t"})[1] == -1)

    print("[3] 合并文档解析与 DB 记录")
    with tempfile.TemporaryDirectory(prefix="ga_nikki_order_") as td:
        store = Path(td) / "gacha-records-1.json"
        pearpal = {
            "59": [
                {"card_pool_id": "59", "pool_cnt": 0, "result": "9001",
                 "times_from_last_five_stars": 0, "times_from_last_four_stars": 0, "rarity": "5"},
                {"card_pool_id": "59", "pool_cnt": 143, "result": "9002",
                 "times_from_last_five_stars": 16, "times_from_last_four_stars": 8, "rarity": "5"},
            ],
        }
        store.write_text(json.dumps({
            "profile": {"label": "test"},
            "pulls": {"77": [[r[0], r[1]] for r in FILE_ROWS]},
            "pearpal": pearpal,
        }, ensure_ascii=False), encoding="utf-8")

        # 缓存读取兼容合并文档
        store_data = _read_store_file(store)
        check("_read_store_file 解包 pulls", len(store_data.get("77", [])) == 42)

        from game_auto.gacha.nikki_resonance_analysis import load_resonance_document
        document = load_resonance_document(str(store))
        check("records_by_pool 非空", bool(document["records_by_pool"].get("77")))
        check("pearpal_by_pool 非空", bool(document["pearpal_by_pool"].get("59")))

        db_records = nikki_to_db_records(document, "1")
        raw_rows = [r for r in db_records if "_pearpal_" not in r["record_id"]]
        pp_rows = [r for r in db_records if "_pearpal_" in r["record_id"]]
        check("raw 记录数", len(raw_rows) == 42, f"实际 {len(raw_rows)}")
        check("pearpal 记录数", len(pp_rows) == 2, f"实际 {len(pp_rows)}")
        check("raw 记录按时间升序写入", [r["time"] for r in raw_rows] == sorted(r["time"] for r in raw_rows))
        check("pearpal 记录带池内序位", pp_rows[0]["raw_json"].find('"pool_cnt": 0') >= 0)

    print("[4] hub 每池选源（raw + pearpal 混合）")
    with tempfile.TemporaryDirectory(prefix="ga_nikki_order_") as td:
        from game_auto.gacha.hub import build_hub_payload
        from game_auto.storage.workflow_db import WorkflowDB

        db = WorkflowDB(str(Path(td) / "wf.sqlite3"))
        import_id = db.start_gacha_import({
            "game_code": "nikki", "uid": "1", "source_path": "test",
            "source_hash": "", "total_records": 0,
        })
        records = []
        # 池 77：raw 逐抽行（同秒批，五星在开抽序第 7 位）→ 垫数按真实抽序
        ordinal = 0
        for t, item in TRUE_ORDER:
            ordinal += 1
            records.append({
                "record_id": f"nikki_1_77_{ordinal}",
                "gacha_type": "如果爱上一朵花",
                "uigf_gacha_type": "",
                "item_id": str(item),
                "name": f"物品{item}",
                "item_type": "套装",
                "rank_type": "5" if str(item) in FIVE_IDS else "",
                "count": 1,
                "time": t,
                "lang": "zh-cn",
                "timezone": "UTC+8",
                "raw_json": json.dumps({"pool_id": "77", "item_id": str(item), "time": t}, ensure_ascii=False),
            })
        # 池 59：只有 pearpal 事件（老池，tlog 已清）→ 144 抽 / 垫 1
        # （pool_cnt 为 0 基池内序位：末五星在 142 → 第 143 抽，末尾 1 抽 4★）
        for cnt, rarity in ((0, "5"), (10, "4"), (142, "5"), (143, "4")):
            records.append({
                "record_id": f"nikki_1_59_pearpal_{cnt + 1}",
                "gacha_type": "往复于栖骨之畔",
                "uigf_gacha_type": "",
                "item_id": f"90{cnt}",
                "name": f"摘要{cnt}",
                "item_type": "套装",
                "rank_type": rarity,
                "count": 1,
                "time": "",
                "lang": "zh-cn",
                "timezone": "UTC+8",
                "raw_json": json.dumps({
                    "pool_id": "59", "card_pool_id": "59", "pool_cnt": cnt,
                    "result": f"90{cnt}", "item_id": f"90{cnt}", "rarity": rarity,
                    "times_from_last_five_stars": 0, "times_from_last_four_stars": 0,
                    "draw_index": cnt + 1,
                }, ensure_ascii=False),
            })
        # 池 1：raw 逐抽行只有 3 条，但 pearpal 生命周期序位到 804 → 选 pearpal
        for i in range(3):
            records.append({
                "record_id": f"nikki_1_1_{i + 1}",
                "gacha_type": "遥远之海",
                "uigf_gacha_type": "",
                "item_id": f"70{i}",
                "name": f"常驻{i}",
                "item_type": "套装",
                "rank_type": "",
                "count": 1,
                "time": f"2026-07-01 00:00:0{i}",
                "lang": "zh-cn",
                "timezone": "UTC+8",
                "raw_json": json.dumps({"pool_id": "1", "item_id": f"70{i}", "time": f"2026-07-01 00:00:0{i}"}, ensure_ascii=False),
            })
        for cnt, rarity in ((500, "5"), (803, "4")):
            records.append({
                "record_id": f"nikki_1_1_pearpal_{cnt + 1}",
                "gacha_type": "遥远之海",
                "uigf_gacha_type": "",
                "item_id": f"80{cnt}",
                "name": f"常驻摘要{cnt}",
                "item_type": "套装",
                "rank_type": rarity,
                "count": 1,
                "time": "",
                "lang": "zh-cn",
                "timezone": "UTC+8",
                "raw_json": json.dumps({
                    "pool_id": "1", "card_pool_id": "1", "pool_cnt": cnt,
                    "result": f"80{cnt}", "item_id": f"80{cnt}", "rarity": rarity,
                    "times_from_last_five_stars": 0, "times_from_last_four_stars": 0,
                    "draw_index": cnt + 1,
                }, ensure_ascii=False),
            })
        db.delete_gacha_records_by_uid("nikki", "1")
        db.upsert_gacha_records("nikki", "1", import_id, records)

        payload = build_hub_payload(db, "nikki", "1")
        pools = {pool["pool_name"]: pool for pool in payload["pools"]}
        check("三个池都在", set(pools) == {"如果爱上一朵花", "往复于栖骨之畔", "遥远之海"}, f"实际 {list(pools)}")
        pool77 = pools["如果爱上一朵花"]
        check("池77 总抽数", pool77["total_pulls"] == 42, f"实际 {pool77['total_pulls']}")
        check("池77 五星数", pool77["high_rarity_count"] == 3, f"实际 {pool77['high_rarity_count']}")
        check("池77 垫数按真实抽序", pool77["current_pity"] == 3, f"实际 {pool77['current_pity']}")
        check(
            "池77 五星位置",
            [item["draw_index"] for item in pool77["high_rarity_history"]] == [17, 32, 39],
            f"实际 {[item['draw_index'] for item in pool77['high_rarity_history']]}",
        )
        pool59 = pools["往复于栖骨之畔"]
        check("池59 pearpal 总抽数", pool59["total_pulls"] == 144, f"实际 {pool59['total_pulls']}")
        check("池59 垫数", pool59["current_pity"] == 1, f"实际 {pool59['current_pity']}")
        pool1 = pools["遥远之海"]
        check("池1 pearpal 覆盖面更广时接管", pool1["total_pulls"] == 804, f"实际 {pool1['total_pulls']}")
        check("混合模式标记", payload.get("mode") == "mixed", f"实际 {payload.get('mode')}")

    print("[5] pearpal 事件归一化")
    from game_auto.gacha.nikki_resonance_fetch import normalize_pearpal_events
    normalized = normalize_pearpal_events({
        "info_from_self": {"gacha_list": [
            {"card_pool_id": "59", "pool_cnt": 8, "result": "1", "rarity": "5",
             "times_from_last_five_stars": 7, "times_from_last_four_stars": 0},
            {"card_pool_id": "999", "pool_cnt": 0, "result": "2", "rarity": "5",
             "times_from_last_five_stars": 0, "times_from_last_four_stars": 0},
            {"card_pool_id": "59", "pool_cnt": 0, "result": "3", "rarity": "5",
             "times_from_last_five_stars": 0, "times_from_last_four_stars": 0},
        ]},
    })
    check("未知池号剔除", set(normalized) == {"59"})
    check("按 pool_cnt 排序", [r["pool_cnt"] for r in normalized["59"]] == [0, 8])

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项 -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
