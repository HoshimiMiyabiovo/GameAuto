"""蓝色星原：悠悠（yoyo-gate）data.json 导入回归（2026-12-06）。

覆盖三个已知坑：

1. 十连共用一个 ``record_id``，必须合成 ``record_id_reward_index``；
2. 文件只有 ``category``，池名只能回到分类级；
3. 没有名字/星级，按映射表回填，未知物品不伪造星级。

另加数据库往返：同一文件导入两次只更新、不翻倍。

测试全部用假数据 + 临时 DB，不读真实账号，也不依赖外部采集器。
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.gacha import azur_promilia_yoyo as Y  # noqa: E402
from game_auto.gacha.azur_promilia_sync import format_gacha_time, load_mapping  # noqa: E402
from game_auto.storage.workflow_db import WorkflowDB  # noqa: E402

FAILURES: list[str] = []
FAKE_UID = "250000000001"
TS = 1795832613


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  PASS {name}")
    else:
        FAILURES.append(name)
        print(f"  FAIL {name}  {detail}")


def _payload() -> dict:
    ten = []
    for index in range(10, 0, -1):
        if index == 10:
            item_type, item_id = 1, 101010  # 5★
        elif index % 2 == 0:
            item_type, item_id = 1, 101003
        else:
            item_type, item_id = 9, 10060
        ten.append({
            "record_id": "1001",
            "category": 1,
            "item_id": item_id,
            "item_type": item_type,
            "reward_index": index,
            "gacha_time_raw": TS,
            "time": "2026-11-28T10:23:33+08:00",
        })
    return {
        "format": "yoyo-data",
        "schema_version": 2,
        "account": {"uid": FAKE_UID, "nickname": "tester", "level": 26},
        "gacha": ten + [
            {"record_id": "2002", "category": 8, "item_id": 103002, "item_type": 1,
             "reward_index": 1, "gacha_time_raw": TS - 10, "time": ""},
            {"record_id": "2002", "category": 8, "item_id": 101007, "item_type": 1,
             "reward_index": 2, "gacha_time_raw": TS - 10, "time": ""},
            {"record_id": "3003", "category": 9, "item_id": 999999, "item_type": 1,
             "reward_index": 1, "gacha_time_raw": TS - 20, "time": ""},
            {"record_id": "4004", "category": 9, "item_id": 101003, "item_type": 1,
             "gacha_time_raw": TS - 30, "time": ""},
            {"record_id": "5005", "category": 9, "item_id": 101003, "item_type": 1,
             "reward_index": 1, "gacha_time_raw": TS - 30, "time": ""},
            {"record_id": "5005", "category": 9, "item_id": 101003, "item_type": 1,
             "reward_index": 1, "gacha_time_raw": TS - 30, "time": ""},
        ],
    }


def _write(tmp: Path, payload: dict) -> Path:
    path = tmp / "data.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_validation(tmp: Path) -> None:
    bad = _payload()
    bad["format"] = "other"
    try:
        Y.load_yoyo_data(_write(tmp, bad))
        check("拒绝非 yoyo-data", False)
    except Y.YoyoDataError:
        check("拒绝非 yoyo-data", True)

    bad = _payload()
    del bad["account"]["uid"]
    try:
        Y.load_yoyo_data(_write(tmp, bad))
        check("拒绝缺 uid", False)
    except Y.YoyoDataError:
        check("拒绝缺 uid", True)


def test_rows() -> None:
    mapping = load_mapping()
    uid, rows = Y.build_rows(_payload(), mapping)
    check("uid", uid == FAKE_UID, uid)
    check("总行数（含去重）", len(rows) == 15, str(len(rows)))
    ids = [row["record_id"] for row in rows]
    check("十连不被压成一条", "1001_10" in ids and "1001_1" in ids, str(ids[:3]))
    check("合成键唯一", len(ids) == len(set(ids)))
    check("缺 reward_index 默认 1", "4004_1" in ids)
    check("同键去重", ids.count("5005_1") == 1, str(ids.count("5005_1")))

    by_id = {row["record_id"]: row for row in rows}
    cat = mapping["categories"]
    check("分类 1 池名", by_id["1001_10"]["gacha_type"] == cat["1"], by_id["1001_10"]["gacha_type"])
    check("分类 8 池名", by_id["2002_1"]["gacha_type"] == cat["8"])
    check("分类 9 池名", by_id["3003_1"]["gacha_type"] == cat["9"])
    check("分类号写入 uigf 字段", by_id["2002_1"]["uigf_gacha_type"] == "category:8")

    hero = mapping["items"]["1:101010"]
    check("五星名字回填", by_id["1001_10"]["name"] == hero["name"])
    check("五星星级回填", by_id["1001_10"]["rank_type"] == str(hero["stars"]))
    check("角色类型名", by_id["1001_10"]["item_type"] == mapping["item_type_names"]["1"])
    check("灵子类型名", by_id["1001_1"]["item_type"] == mapping["item_type_names"]["9"])

    unknown = by_id["3003_1"]
    check("未知物品给可读名字", unknown["name"] == "未知 #999999", unknown["name"])
    check("未知物品不伪造星级", unknown["rank_type"] == "", unknown["rank_type"])

    check("时间格式统一", bool(re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", by_id["1001_10"]["time"])),
          by_id["1001_10"]["time"])
    check("时间与 sync 口径一致", by_id["1001_10"]["time"] == format_gacha_time(TS))
    raw = json.loads(by_id["1001_10"]["raw_json"])
    check("raw 记录来源", raw["source"] == "yoyo_gate")
    check("raw 保留原始 record_id", raw["record_id"] == "1001")
    check("raw 保留 reward_index", raw["reward_index"] == 10)
    times = [row["time"] for row in rows]
    check("按时间升序", times == sorted(times))


def test_db_roundtrip(tmp: Path) -> None:
    path = _write(tmp, _payload())
    db = WorkflowDB(str(tmp / "workflow.sqlite3"))
    uid, stats, total = Y.import_yoyo_file(db, path)
    check("首次导入条数", total == 15 and stats["inserted_count"] == 15, str(stats))
    check("首次无更新", stats["updated_count"] == 0, str(stats))
    check("库内条数", db.get_gacha_record_count("azur_promilia", uid) == 15)

    uid2, stats2, _ = Y.import_yoyo_file(db, path)
    check("重复导入 uid 不变", uid2 == uid)
    check("重复导入不翻倍", db.get_gacha_record_count("azur_promilia", uid) == 15)
    check("重复导入只更新", stats2["inserted_count"] == 0 and stats2["updated_count"] == 15, str(stats2))

    latest = db.get_latest_gacha_import("azur_promilia", uid)
    check("导入批次来源", (latest or {}).get("export_app") == "yoyo-gate", str(latest))

    empty = _payload()
    empty["gacha"] = []
    try:
        Y.import_yoyo_file(db, _write(tmp, empty))
        check("空记录明确报错", False)
    except Y.YoyoDataError:
        check("空记录明确报错", True)


def main() -> int:
    print("=== 蓝色星原悠悠 data.json 导入回归 ===")
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        test_validation(tmp)
        test_rows()
        test_db_roundtrip(tmp)
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
