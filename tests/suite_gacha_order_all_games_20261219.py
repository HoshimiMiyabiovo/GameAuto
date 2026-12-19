# -*- coding: utf-8 -*-
"""抽卡抽序跨游戏回归（2026-12-19）。

起因：用户报「抽卡排序全都是 bug，无限暖暖、原神、鸣潮全都是 bug，其他的还有没有」。
原神 / 鸣潮的抽序已在 suite_gacha_record_order_20261218 / suite_gacha_wuwa_order_20261219
锁住；本套件补其余游戏与 2026-12-18/19 改动留下的残余：

1. record_id 自然序：复合 id 的数字段按数值比（_2 < _10、_91 < _100、_999 < _1000），
   纯数字与非数字（_legacy_7）原有语义不变；
2. 终末地：同毫秒十连的 seqId 91..100 按数值排（旧原串把 100 排最前），6★ 垫数不再错;
3. 蓝色星原：十连 record_id 尾号 1..10 按数值排（旧原串 1,10,2,...）；
4. 无限暖暖：出金明细「有时间的新→旧在前、无时间的 pearpal 摘要在后」，
   摘要按池序分组、池内 draw_index 倒序（旧实现 165 条无时间老池顶在最上面）；
5. 鸣潮：同秒重复物品的 `_2` 后缀排在基础 id 之后（旧键把 _2 排到最前）；
6. 绝区零：没有保底预测常量时歪率卡仍统计 5★（2026-12-18 的 group_code in models
   门禁把 ZZZ 的 up_luck 打成恒 0，suite_gacha_luck_20261027 四连红）。

跑法：.venv\\Scripts\\python.exe tests\\suite_gacha_order_all_games_20261219.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

PASS = 0
FAILURES = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAILURES.append(name)
        print(f"  [FAIL] {name}  {detail}")


def _save(db, game: str, uid: str, rows: list) -> None:
    import_id = db.start_gacha_import({
        "game_code": game, "uid": uid, "source_path": "suite", "source_hash": "",
        "uigf_version": "", "export_app": "suite", "export_app_version": "",
        "export_timestamp": "", "lang": "zh-cn", "timezone": "UTC+8",
        "total_records": len(rows), "notes": "suite",
    })
    db.upsert_gacha_records(game, uid, import_id, rows)


def test_record_id_natural_key():
    print("[1] record_id 自然序")
    from game_auto.gacha.record_order import record_id_sort_key

    check("纯数字 999 < 1000", record_id_sort_key("999") < record_id_sort_key("1000"))
    check("非数字排最后", record_id_sort_key("1000") < record_id_sort_key("_legacy_7"))
    check("空 id 一致", record_id_sort_key("") == record_id_sort_key(None))
    check("复合 id 尾号 2 < 10", record_id_sort_key("ap_1_2") < record_id_sort_key("ap_1_10"))
    check("复合 id 尾号 91 < 100",
          record_id_sort_key("endfield_1_1700_91") < record_id_sort_key("endfield_1_1700_100"))
    check("复合 id 尾号 999 < 1000",
          record_id_sort_key("nikki_1_77_999") < record_id_sort_key("nikki_1_77_1000"))
    check("重复后缀排在基础 id 之后",
          record_id_sort_key("wuwa_1_t_21030013") < record_id_sort_key("wuwa_1_t_21030013_2"))
    check("反例守卫：旧原串会把 10 排在 2 前",
          "ap_1_10" < "ap_1_2" and "endfield_1_1700_100" < "endfield_1_1700_91")


def test_endfield_numeric_seq():
    print("[2] 终末地 seqId 数值抽序")
    from game_auto.gacha.endfield_analysis import (
        _sort_records,
        build_pool_analysis,
        db_to_endfield_records,
        load_records_from_dict,
    )

    base = {
        "name": "狗粮", "rarity": 4, "pool_id": "p1", "pool_name": "某一期",
        "pool_display": "限定角色池", "gacha_ts": "1793413215652",
        "gacha_time": "2026-10-31 10:20:15", "is_new": False, "category": "character",
    }
    records = [dict(base, seq_id=str(seq)) for seq in range(91, 101)]
    records[-1]["rarity"] = 6
    records[-1]["name"] = "余烬"

    ordered = _sort_records(records)
    check("seqId 91..100 数值升序",
          [r["seq_id"] for r in ordered] == [str(s) for s in range(91, 101)],
          [r["seq_id"] for r in ordered])
    pool = build_pool_analysis(records)["限定角色池"]
    check("6★ 在批末 → 垫数=10（旧串序会算成 1）",
          pool["six_star_list"][0]["pity"] == 10, str(pool["six_star_list"]))

    api_data = {
        "character": {"E_CharacterGachaPoolType_Special": [
            {
                "charName": r["name"], "rarity": r["rarity"], "poolId": r["pool_id"],
                "poolName": r["pool_name"], "gachaTs": int(r["gacha_ts"]),
                "isNew": False, "seqId": int(r["seq_id"]),
            }
            for r in reversed(records)
        ]},
        "weapon": {},
    }
    loaded = load_records_from_dict(api_data)
    check("load_records_from_dict 也按数值 seqId 排",
          loaded[-1]["seq_id"] == "100" and loaded[-1]["name"] == "余烬",
          [r["seq_id"] for r in loaded])
    db_rows = [{"record_id": f"endfield_1_{r['gacha_ts']}_{r['seq_id']}",
                "raw_json": json.dumps(r, ensure_ascii=False)} for r in reversed(records)]
    check("db_to_endfield_records 也按数值 seqId 排",
          db_to_endfield_records(db_rows)[-1]["seq_id"] == "100")


def test_azur_build_rows_numeric_tail():
    print("[3] 蓝色星原十连 record_id 尾号 1..10")
    from game_auto.gacha.azur_promilia_kcp import GachaRecord
    from game_auto.gacha.azur_promilia_sync import build_rows

    records = [
        GachaRecord(
            pool_id="1001", item_type="1", item_id="101003",
            gacha_time_raw=1795946324, record_id=f"batchX_{i}", item_num=1,
            category="1", player_id="250000000099",
        )
        for i in (10, 2, 1, 9, 8, 7, 6, 5, 4, 3)
    ]
    rows = build_rows(records, "250000000099")
    check("build_rows 按 _1.._10 数值序",
          [r["record_id"] for r in rows] == [f"batchX_{i}" for i in range(1, 11)],
          [r["record_id"] for r in rows])


def test_nikki_detail_untimed_last():
    print("[4] 无限暖暖出金明细：有时间在前、pearpal 摘要垫底")
    from game_auto.gacha.hub import build_high_rarity_records
    from game_auto.storage.workflow_db import WorkflowDB

    def tlog(seq: int, time_text: str, name: str, rank: str) -> dict:
        return {
            "record_id": f"nikki_250000000077_84_{seq}",
            "gacha_type": "若见沐光之窗", "uigf_gacha_type": "", "item_id": "1020410118",
            "name": name, "item_type": "outfit", "rank_type": rank, "count": 1,
            "time": time_text, "lang": "zh-cn", "timezone": "UTC+8",
            "raw_json": json.dumps(
                {"pool_id": "84", "item_id": "1020410118", "time": time_text}, ensure_ascii=False),
        }

    def pearpal(pool_id: str, pool_cnt: int, name: str, rank: str = "5") -> dict:
        return {
            "record_id": f"nikki_250000000077_{pool_id}_pearpal_{pool_cnt + 1}",
            "gacha_type": "旧池", "uigf_gacha_type": "", "item_id": f"9{pool_cnt}",
            "name": name, "item_type": "outfit", "rank_type": rank, "count": 1,
            "time": "", "lang": "zh-cn", "timezone": "UTC+8",
            "raw_json": json.dumps({
                "pool_id": pool_id, "card_pool_id": pool_id, "pool_cnt": pool_cnt,
                "draw_index": pool_cnt + 1, "result": f"9{pool_cnt}",
                "item_id": f"9{pool_cnt}", "rarity": rank,
                "times_from_last_five_stars": 0, "times_from_last_four_stars": 0,
            }, ensure_ascii=False),
        }

    rows = [
        tlog(999, "2026-01-01 10:00:00", "乙", "5"),
        tlog(1000, "2026-01-01 10:00:05", "甲", "5"),
        pearpal("1", 9, "旧池老"),
        pearpal("1", 29, "旧池新"),
        pearpal("60", 1, "更后池"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "workflow.sqlite3"))
        _save(db, "nikki", "250000000077", rows)
        payload = build_high_rarity_records(db, "nikki", "250000000077")
        got = payload["records"]
        check("明细共 5 条", len(got) == 5, str(len(got)))
        check("有时间的按解析时间倒序在前",
              [r["name"] for r in got[:2]] == ["甲", "乙"],
              [r["name"] for r in got])
        check("无时间的 pearpal 摘要在最后",
              all(r["time"] == "" for r in got[2:]), [r["time"] for r in got])
        check("摘要在后段按池序分组、池内 draw_index 倒序",
              [r["item_id"] for r in got[2:]] == ["929", "99", "91"],
              [(r["item_id"], r["pool_name"], r["draw_index"]) for r in got[2:]])
        old = sorted(rows, key=lambda row: (str(row["time"] or "9999"), 0))
        old_names = [r["name"] for r in list(reversed(old)) if r["rank_type"] == "5"]
        check("反例守卫：旧排序把无时间摘要顶到最前",
              old_names.index("旧池新") < old_names.index("甲"), str(old_names))


def test_wuwa_duplicate_suffix():
    print("[5] 鸣潮同秒重复物品 _2 后缀序")
    from game_auto.gacha.wuwa_analysis import WuwaGachaRecord, sort_wuwa_records

    def rec(rid: str, name: str) -> WuwaGachaRecord:
        return WuwaGachaRecord(
            name=name, item_type="武器", rarity=3, time_str="2026-01-01 10:00:00",
            quantity=1, resource_id="21030013", pool_name="角色精准调谐",
            pool_display="限定角色池", sheet_name="角色活动唤取",
            gacha_time_str="2026-01-01 10:00:00", record_id=rid,
        )

    recs = [
        rec("wuwa_250000000088_20260101T1000000800_21030013_2", "重复"),
        rec("wuwa_250000000088_20260101T1000000800_21030013", "首件"),
    ]
    ordered = sort_wuwa_records(recs)
    check("基础 id 在 _2 之前", [r.name for r in ordered] == ["首件", "重复"],
          [r.name for r in ordered])


def test_nap_luck_card():
    print("[6] 绝区零歪率卡不再恒为 0")
    from game_auto.gacha.luck_analysis import build_hoyo_luck

    nap_recs = [
        {"time": "2026-01-01 10:00:00", "name": "雅", "rank_type": "4",
         "gacha_type": "2", "item_type": "代理人", "count": 1, "record_id": "1"},
        {"time": "2026-01-02 10:00:00", "name": "「11号」", "rank_type": "4",
         "gacha_type": "2", "item_type": "代理人", "count": 1, "record_id": "2"},
    ]
    luck = build_hoyo_luck(nap_recs, "nap")
    up_luck = luck.get("up_luck") or {}
    check("绝区零 up_luck 有统计",
          up_luck.get("total_5star") == 2 and up_luck.get("up_count") == 1
          and up_luck.get("lost_count") == 1, str(up_luck))
    check("绝区零 headline 只给歪率",
          (luck.get("headline") or {}).get("off_rate_text") == "50.0%", str(luck.get("headline")))


def main() -> int:
    test_record_id_natural_key()
    test_endfield_numeric_seq()
    test_azur_build_rows_numeric_tail()
    test_nikki_detail_untimed_last()
    test_wuwa_duplicate_suffix()
    test_nap_luck_card()
    print()
    if FAILURES:
        print("FAILED %d: %s" % (len(FAILURES), ", ".join(FAILURES)))
        return 1
    print(f"ALL PASS ({PASS})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
