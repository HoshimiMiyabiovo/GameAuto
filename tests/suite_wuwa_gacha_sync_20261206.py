"""鸣潮日志同步的 record_id / 池名回归（gacha/sync.py，2026-12-06）。

背景：日志同步曾用 `wuwa_<uid>_<时间>_<池>_<物品>_<序号>` 生成 record_id，
而 pool.json 导入用 `wuwa_<uid>_<时间>_<物品>`，两条路径对不上，同一抽卡
会被记两遍；raw_json 又直接存接口原文，缺 pool_display，页面出现空池名。

覆盖：
- 两种时间格式压成同一业务键片段
- 同步生成的 record_id 与 pool.json 路径完全一致，同一时刻同名物品用 _2 区分
- raw_json 注入 pool_display / pool_name / sheet_name
- 同一批记录重复导入幂等（inserted=0，总数不变）

运行: python tests/suite_wuwa_gacha_sync_20261206.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()

from game_auto.gacha import sync  # noqa: E402
from game_auto.gacha.wuwa_analysis import (  # noqa: E402
    WuwaGachaRecord,
    build_wuwa_overview,
    db_to_wuwa_records,
    wuwa_pool_json_to_db_records,
)
from game_auto.storage.workflow_db import WorkflowDB  # noqa: E402

PASS = 0
FAIL = []

MANUAL_LINK = (
    "https://aki-gm-resources.aki-game.com/aki/gacha/index.html#/record"
    "?svr_id=76402e5b&player_id=1&resources_id=pool&record_id=rec&lang=zh-Hans"
)


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL.append(name)
        print(f"  [FAIL] {name}  {detail}")


def _fake_pool(base_url, params, pool_type):
    if pool_type == 1:
        return [
            {"cardPoolType": "角色精准调谐", "resourceId": 1311, "qualityLevel": 5,
             "resourceType": "角色", "name": "心", "count": 1, "time": "2026-09-30 20:01:55"},
            {"cardPoolType": "角色精准调谐", "resourceId": 21010013, "qualityLevel": 3,
             "resourceType": "武器", "name": "暗夜长刃·玄明", "count": 1, "time": "2026-09-30 20:01:55"},
            {"cardPoolType": "角色精准调谐", "resourceId": 21010013, "qualityLevel": 3,
             "resourceType": "武器", "name": "暗夜长刃·玄明", "count": 1, "time": "2026-09-30 20:01:55"},
        ]
    if pool_type == 4:
        return [
            {"cardPoolType": "武器调谐（常驻池）", "resourceId": 21020015, "qualityLevel": 5,
             "resourceType": "武器", "name": "相位涟漪", "count": 1, "time": "2026-06-10 16:47:05"},
        ]
    return []


def test_time_compact():
    print("[1] 时间压缩")
    plain = sync.wuwa_time_compact("2026-07-30 20:17:42")
    iso = sync.wuwa_time_compact("2026-07-30T20:17:42+08:00")
    check("两种格式得到同一片段", plain == iso == "20260730T2017420800", f"{plain} / {iso}")
    check("空值不炸", sync.wuwa_time_compact("") == "", sync.wuwa_time_compact(""))


def test_sync_rows():
    print("[2] 同步行生成")
    original = sync.query_wuwa_pool
    sync.query_wuwa_pool = _fake_pool
    try:
        with tempfile.TemporaryDirectory() as tmp:
            res = sync.sync_wuwa_gacha(install_root=Path(tmp) / "nope", manual_link=MANUAL_LINK)
    finally:
        sync.query_wuwa_pool = original

    rows = res["rows"]
    ids = [r["record_id"] for r in rows]
    check("拿到 4 条", len(rows) == 4, len(rows))
    check("record_id 与 pool.json 规则一致",
          "wuwa_1_20260930T2001550800_1311" in ids, ids)
    check("同名同刻第二件带 _2 后缀",
          "wuwa_1_20260930T2001550800_21010013_2" in ids, ids)
    check("同名同刻不覆盖第一条",
          "wuwa_1_20260930T2001550800_21010013" in ids, ids)

    char_row = next(r for r in rows if r["item_id"] == "1311")
    raw = json.loads(char_row["raw_json"])
    check("raw 注入 pool_display", raw.get("pool_display") == "限定角色池", raw.get("pool_display"))
    check("raw 注入 pool_name", raw.get("pool_name") == "角色精准调谐", raw.get("pool_name"))
    check("raw 注入 sheet_name", raw.get("sheet_name") == "角色活动唤取", raw.get("sheet_name"))
    check("gacha_type 用官方池名", char_row["gacha_type"] == "角色精准调谐", char_row["gacha_type"])

    const_rows = [r for r in rows if r["uigf_gacha_type"] == "4"]
    check("常驻武器池映射正确",
          len(const_rows) == 1 and json.loads(const_rows[0]["raw_json"])["pool_display"] == "常驻武器池",
          const_rows)

    # 两条导入路径对同一次抽卡必须给出同一个 id
    pool_record = WuwaGachaRecord(
        name="心", item_type="角色", rarity=5, time_str="2026-09-30T20:01:55+08:00",
        quantity=1, resource_id="1311", pool_name="角色精准调谐",
        pool_display="限定角色池", sheet_name="角色活动唤取",
        gacha_time_str="2026-09-30T20:01:55+08:00",
    )
    pool_id = wuwa_pool_json_to_db_records([pool_record], "1")[0]["record_id"]
    check("与 pool.json 路径 record_id 对齐", pool_id == "wuwa_1_20260930T2001550800_1311", pool_id)
    return rows


def test_idempotent(rows):
    print("[3] 重复导入幂等")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "workflow.sqlite3"))
        meta = {
            "game_code": "wuwa", "uid": "1", "source_path": "client-log:share-link",
            "source_hash": "", "uigf_version": "", "export_app": "Wuwa share link",
            "export_app_version": "", "export_timestamp": "", "lang": "zh-cn",
            "timezone": "UTC+8", "total_records": len(rows), "notes": "",
        }
        first = db.upsert_gacha_records("wuwa", "1", db.start_gacha_import(meta), rows)
        second = db.upsert_gacha_records("wuwa", "1", db.start_gacha_import(meta), rows)
        check("首次全部新增", first["inserted_count"] == 4, first)
        check("再次同步零新增", second["inserted_count"] == 0, second)
        check("总数没有被放大", db.get_gacha_record_count("wuwa", "1") == 4,
              db.get_gacha_record_count("wuwa", "1"))

        overview = build_wuwa_overview(db_to_wuwa_records(db.get_gacha_records("wuwa", "1")))
        check("池名没有空键", "" not in overview["pool_counts"], overview["pool_counts"])
        check("限定角色池 3 抽", overview["pool_counts"].get("限定角色池") == 3,
              overview["pool_counts"])


def main():
    test_time_compact()
    rows = test_sync_rows()
    test_idempotent(rows)
    print()
    if FAIL:
        print(f"FAILED {len(FAIL)}: {', '.join(FAIL)}")
        return 1
    print(f"ALL PASS ({PASS})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
