"""抽卡明细抽序回归：同秒十连按 record_id / 解析时间，不再按角色名（2026-12-19）。

起因：用户拿鸣潮「卡池统计」展开明细截图问「这个竟然不是双黄」——明细里
2026-09-30 20:01 的「心」显示 2 抽（前一条 鉴心 52 抽），主页面同一对却是
11 抽 / 51 抽。核对真库：鉴心在 20:01:30 那一发十连、心在 20:01:55 的下一发，
两金相隔 25 秒本就不是「一发十连两金」（twin=False 正确）；但 `_records_wuwa`
把同秒十连按 `(time, name)` 排序，中文名把十连内部抽序打乱，才算出「2 抽」的
假象（同时主页面走 SQL 的 time 原串排序，ISO 与朴素空格混存时还会把同日排反）。

本套件锁：
1. 鸣潮同秒十连按 record_id 排抽序：鉴心 52 / 心 11，与主页面一致，twin=False；
2. 同一发十连里真的两金（同秒 + 相邻 ≤9 抽）仍然 twin=True；
3. 鸣潮 ISO / 朴素空格混存：解析时间排序，明细与主页面同为 维里奈 1 / 心 4；
4. 原神出金明细（hub._records_hoyo）混合格式排序：蝶变 65 / 阿莫斯 65（不是 35/95）。

跑法：.venv\\Scripts\\python.exe tests\\suite_gacha_wuwa_order_20261219.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.gacha.hub import build_high_rarity_records, build_hub_payload  # noqa: E402
from game_auto.gacha.wuwa_analysis import db_to_wuwa_records  # noqa: E402
from game_auto.gacha.luck_analysis import build_wuwa_luck  # noqa: E402
from game_auto.storage.workflow_db import WorkflowDB  # noqa: E402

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


def _compact(time_text: str) -> str:
    digits = "".join(ch for ch in str(time_text or "") if ch.isdigit())
    return (digits[:8] or "00000000") + "T" + (digits[8:14] or "000000") + "0800"


def _row(game: str, uid: str, record_id: str, gacha_type: str, name: str, rank: int,
         time_text: str, item_type: str = "", item_id: str = "", raw: dict | None = None,
         count: int = 1) -> dict:
    return {
        "record_id": record_id,
        "gacha_type": gacha_type,
        "uigf_gacha_type": "",
        "item_id": item_id,
        "name": name,
        "item_type": item_type,
        "rank_type": str(rank),
        "count": count,
        "time": time_text,
        "lang": "zh-cn",
        "timezone": "UTC+8",
        "raw_json": json.dumps(raw or {}, ensure_ascii=False),
    }


def _wuwa_row(uid: str, name: str, rank: int, resource_id: str, time_text: str,
              pool: str = "限定角色池", raw: dict | None = None) -> dict:
    if raw is None:
        raw = {
            "name": name,
            "item_type": "角色" if rank >= 4 else "武器",
            "rarity": rank,
            "resource_id": resource_id,
            "pool_display": pool,
            "pool_name": "角色精准调谐",
            "sheet_name": "角色活动唤取",
            "time": time_text,
        }
    return _row("wuwa", uid, f"wuwa_{uid}_{_compact(time_text)}_{resource_id}",
                "角色精准调谐", name, rank, time_text,
                item_type=raw.get("item_type", "角色"), item_id=resource_id, raw=raw)


def _save(db: WorkflowDB, game: str, uid: str, rows: list) -> None:
    import_id = db.start_gacha_import({
        "game_code": game, "uid": uid, "source_path": "suite", "source_hash": "",
        "uigf_version": "", "export_app": "suite", "export_app_version": "",
        "export_timestamp": "", "lang": "zh-cn", "timezone": "UTC+8",
        "total_records": len(rows), "notes": "suite",
    })
    db.upsert_gacha_records(game, uid, import_id, rows)


def _wuwa_same_second_fixture(uid: str) -> list:
    rows = []
    # 50 抽前置垫（上一金之后，跨 5 秒一次十连的节奏）
    base = datetime(2026, 9, 29, 19, 0, 0)
    for i in range(50):
        t = (base + timedelta(seconds=i)).strftime("%Y-%m-%d %H:%M:%S")
        rows.append(_wuwa_row(uid, f"狗粮{i}", 3, str(90000 + i), t))
    # 第一发十连 20:01:30：卜灵(4★) → 鉴心(5★, pos2) → 8 把三星
    t1 = "2026-09-30 20:01:30"
    batch1 = [("卜灵", 4, "1107"), ("鉴心", 5, "1301")] + [
        (f"暗夜武器{i}", 3, rid) for i, rid in enumerate(
            ["21010013", "21010023", "21020013", "21020023",
             "21030013", "21030023", "21040013", "21040023"])
    ]
    for name, rank, rid in batch1:
        rows.append(_wuwa_row(uid, name, rank, rid, t1))
    # 第二发十连 20:01:55：炽霞(4★) → 卜灵(4★) → 心(5★, pos3) → 7 把三星
    t2 = "2026-09-30 20:01:55"
    batch2 = [("炽霞", 4, "1202"), ("卜灵", 4, "1107"), ("心", 5, "1311")] + [
        (f"远行武器{i}", 3, rid) for i, rid in enumerate(
            ["21010043", "21020043", "21030043", "21040043",
             "21050043", "21010013", "21020013"])
    ]
    for name, rank, rid in batch2:
        rows.append(_wuwa_row(uid, name, rank, rid, t2))
    return rows


def test_wuwa_same_second_order():
    print("[1] 鸣潮同秒十连抽序（鉴心 52 / 心 11，不再按名字算成 2）")
    uid = "250000000019"
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "workflow.sqlite3"))
        _save(db, "wuwa", uid, _wuwa_same_second_fixture(uid))
        hub = build_hub_payload(db, "wuwa", uid)
        pool = next(p for p in hub["pools"] if p["pool_name"] == "限定角色池")
        history = {(h["name"], h["time"]): h["pity"] for h in pool["high_rarity_history"]}
        check("主页面 鉴心=52 抽", history.get(("鉴心", "2026-09-30 20:01:30")) == 52, history)
        check("主页面 心=11 抽", history.get(("心", "2026-09-30 20:01:55")) == 11, history)
        check("主页面 总抽数 70", hub["overview"]["total_pulls"] == 70, hub["overview"])
        check("主页面 当前垫 7", hub["overview"]["current_pity"] == 7, hub["overview"])
        detail = build_high_rarity_records(db, "wuwa", uid, "限定角色池")
        by_name = {r["name"]: r for r in detail["records"]}
        check("明细只有两金", detail["total"] == 2, detail.get("total"))
        check("明细 心=11 抽（不是 2）", by_name["心"]["pity"] == 11, by_name["心"])
        check("明细 鉴心=52 抽", by_name["鉴心"]["pity"] == 52, by_name["鉴心"])
        check("明细与主页面逐金一致",
              all(history.get((r["name"], r["time"])) == r["pity"] for r in detail["records"]), detail["records"])
        check("心 欧 / 鉴心 正常",
              by_name["心"]["luck_tag"] == "欧" and by_name["鉴心"]["luck_tag"] == "正常",
              {k: v.get("luck_tag") for k, v in by_name.items()})
        check("心 不歪 / 鉴心 歪",
              by_name["心"]["up_state"] == "up" and by_name["鉴心"]["up_state"] == "lost",
              {k: v.get("up_state") for k, v in by_name.items()})
        check("跨十连两金不标双黄", not by_name["心"]["twin"] and not by_name["鉴心"]["twin"],
              {k: v.get("twin") for k, v in by_name.items()})


def test_wuwa_real_twin():
    print("[2] 鸣潮同发十连同秒两金仍标双黄")
    uid = "250000000020"
    t = "2026-10-01 10:00:00"
    rows = [_wuwa_row(uid, f"狗粮{i}", 3, str(1001 + i), t) for i in range(8)]
    rows.append(_wuwa_row(uid, "维里奈", 5, "1301", t))
    rows.append(_wuwa_row(uid, "心", 5, "1311", t))
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "workflow.sqlite3"))
        _save(db, "wuwa", uid, rows)
        detail = build_high_rarity_records(db, "wuwa", uid, "限定角色池")
        by_name = {r["name"]: r for r in detail["records"]}
        check("同发十连两金都标双黄",
              by_name["维里奈"]["twin"] and by_name["心"]["twin"],
              {k: v.get("twin") for k, v in by_name.items()})
        check("同发十连垫数 9 / 1",
              by_name["维里奈"]["pity"] == 9 and by_name["心"]["pity"] == 1,
              {k: v.get("pity") for k, v in by_name.items()})


def test_wuwa_mixed_formats():
    print("[3] 鸣潮 ISO / 朴素时间混存的抽序")
    uid = "250000000021"
    pool_raw = {"pool_display": "限定角色池"}
    rows = [
        _row("wuwa", uid, f"wuwa_{uid}_a1", "角色精准调谐", "维里奈", 5,
             "2026-07-30 20:00:00", "角色", "1104", pool_raw),
    ]
    for i in range(3):
        rows.append(_row("wuwa", uid, f"wuwa_{uid}_b{i}", "角色精准调谐", f"杂兵{i}", 3,
                         "2026-07-30T20:05:00+08:00", "武器", str(21010013 + i), pool_raw))
    rows.append(_row("wuwa", uid, f"wuwa_{uid}_c1", "角色精准调谐", "心", 5,
                     "2026-07-30 20:10:00", "角色", "1311", pool_raw))
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "workflow.sqlite3"))
        _save(db, "wuwa", uid, rows)
        detail = build_high_rarity_records(db, "wuwa", uid, "限定角色池")
        by_name = {r["name"]: r for r in detail["records"]}
        check("明细 维里奈=1 抽", by_name["维里奈"]["pity"] == 1, by_name["维里奈"])
        check("明细 心=4 抽（3 抽 ISO 行在它前面）", by_name["心"]["pity"] == 4, by_name["心"])
        hub = build_hub_payload(db, "wuwa", uid)
        pool = next(p for p in hub["pools"] if p["pool_name"] == "限定角色池")
        hist = {(h["name"], h["time"]): h["pity"] for h in pool["high_rarity_history"]}
        check("主页面与明细同序",
              hist.get(("心", "2026-07-30 20:10:00")) == 4
              and hist.get(("维里奈", "2026-07-30 20:00:00")) == 1, hist)
        # db_to_wuwa_records / build_wuwa_luck 直接入口也按解析时间排
        recs = db_to_wuwa_records(db.get_gacha_records("wuwa", uid))
        check("db_to_wuwa_records 解析时间升序",
              [r.name for r in recs if r.rarity == 5] == ["维里奈", "心"],
              [(r.name, r.time_str) for r in recs if r.rarity == 5])
        luck = build_wuwa_luck(list(reversed(recs)))
        pred = {p["group"]: p for p in luck["prediction"]}
        check("build_wuwa_luck 乱序输入仍得当前垫 0",
              pred["限定角色池"]["current_pity"] == 0, pred["限定角色池"])


def test_hoyo_detail_mixed_formats():
    print("[4] 原神出金明细混合时间格式抽序")
    uid = "250000000031"
    rows = []
    rid = 1000

    def add(name: str, rank: int, time_text: str) -> None:
        nonlocal rid
        rid += 1
        rows.append(_row("hk4e", uid, str(rid), "302", name, rank, time_text, "武器"))

    add("天空之刃", 5, "2026-08-01T10:00:00+08:00")
    for i in range(34):
        add(f"冷刃{i}", 3, "2026-09-23 19:00:00")
    for i in range(30):
        add(f"铁影{i}", 3, "2026-09-23T19:05:00+08:00")
    add("蝶变", 5, "2026-09-23 19:24:20")
    for i in range(64):
        add(f"黎明{i}", 3, "2026-12-16 20:00:00")
    add("阿莫斯之弓", 5, "2026-12-16 20:03:42")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "workflow.sqlite3"))
        _save(db, "hk4e", uid, rows)
        detail = build_high_rarity_records(db, "hk4e", uid, "武器活动祈愿")
        by_name = {r["name"]: r for r in detail["records"]}
        check("原神明细 蝶变=65 抽（不是 35）", by_name["蝶变"]["pity"] == 65, by_name["蝶变"])
        check("原神明细 阿莫斯=65 抽（不是 95）", by_name["阿莫斯之弓"]["pity"] == 65, by_name["阿莫斯之弓"])
        check("原神明细最近一金在最前",
              detail["records"][0]["name"] == "阿莫斯之弓",
              [r["name"] for r in detail["records"]])


def main() -> int:
    test_wuwa_same_second_order()
    test_wuwa_real_twin()
    test_wuwa_mixed_formats()
    test_hoyo_detail_mixed_formats()
    print()
    if FAILURES:
        print("FAILED %d: %s" % (len(FAILURES), ", ".join(FAILURES)))
        return 1
    print(f"ALL PASS ({PASS})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
