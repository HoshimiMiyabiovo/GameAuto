# -*- coding: utf-8 -*-
"""抽卡记录「抽序 / 垫数」回归（2026-12-18）。

起因：原神抽卡页「最近获得」把武器池阿莫斯之弓写成 95 抽，且 2026-08-12 的
提纳里（11:46:51）排在奥黛塔（11:47:18）**上面**（同一份列表里 11:46 排在
11:47 之上）。武器池硬保底 80，95 抽物理不可能 —— 又一次「排序键错 → 垫数
跟着错」，与 2026-11-29 无限暖暖那次的毛病同族（见 docs/changelog/2026-11.md）。

真库根因（本机 data/workflow.sqlite3，hk4e uid 239636783）：
    官方导出 / HoYo.Gacha.v1.db   2026-12-16T20:03:42+08:00   4417 条
    webcache 在线同步             2026-12-16 20:03:42          420 条
四处 `sorted(key=str(time))` 用原串比大小，ASCII ' '(0x20) < 'T'(0x54)，同一天的
朴素写法整体排到 ISO 写法前面 —— 2026-09-23 那 30 条 ISO 行被挪到该日 60 条朴素
行之后，于是蝶变少算 30 抽（65→35）、阿莫斯之弓多算 30 抽（65→95）。

本套件锁：
1. record_order 的解析/排序键（含 +08:00、Z、脏数据、跨位数 record_id）；
2. 混合格式夹具下 hoyo_analysis 的垫数回到真值，且**不再超硬保底**；
3. 旧字符串排序确实会得 95 抽（反例守卫，防止将来又改回去）；
4. hub._build_hoyo 端到端：最近获得按时间倒序、垫数不超上限；
5. luck_analysis 走格同口径（武器池当前垫数与池卡一致）。

跑法：.venv\\Scripts\\python.exe tests\\suite_gacha_record_order_20261218.py
"""

import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.gacha import luck_analysis  # noqa: E402
from game_auto.gacha.hoyo_analysis import build_high_rarity_history  # noqa: E402
from game_auto.gacha.record_order import (  # noqa: E402
    parse_record_time,
    record_id_sort_key,
    sort_records,
)

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


# ── 夹具：复刻 2026-09-23 / 2026-12-16 的混合时间格式错位 ──────────────
def _row(record_id, gacha_type, name, rank, time_text, item_type="武器", count=1):
    return {
        "record_id": str(record_id),
        "gacha_type": gacha_type,
        "uigf_gacha_type": gacha_type,
        "item_id": "",
        "name": name,
        "item_type": item_type,
        "rank_type": str(rank),
        "count": count,
        "time": time_text,
        "lang": "zh-cn",
        "timezone": "UTC+8",
        "raw_json": "{}",
    }


def _build_fixture():
    """武器池(302)夹具，真实时间轴：

    2026-08-01 旧金「天空之刃」 → 2026-09-23 19:00 的 34 抽（朴素写法）
    → 2026-09-23T19:05 的 30 抽（ISO 写法，比上面更晚）
    → 2026-09-23 19:24 蝶变 → 2026-12-16 20:00 的 64 抽 → 20:03 阿莫斯之弓

    真值：蝶变 65 抽、阿莫斯 65 抽（垫数含该金本身那一抽）。旧字符串排序会把
    30 条 ISO 行挪到蝶变之后，得到蝶变 35 / 阿莫斯 95（95 > 80 硬保底）。
    这两个数字与本机真库同日两次出金完全一致，才拿它当夹具。
    """
    rows = []
    rid = 1000
    rows.append(_row(rid, "302", "天空之刃", 5, "2026-08-01T10:00:00+08:00"))
    for _ in range(34):
        rid += 1
        rows.append(_row(rid, "302", "冷刃", 3, "2026-09-23 19:00:00"))
    for _ in range(30):
        rid += 1
        rows.append(_row(rid, "302", "铁影阔剑", 3, "2026-09-23T19:05:00+08:00"))
    rid += 1
    rows.append(_row(rid, "302", "蝶变", 5, "2026-09-23 19:24:20"))
    for _ in range(64):
        rid += 1
        rows.append(_row(rid, "302", "黎明神剑", 3, "2026-12-16 20:00:00"))
    rid += 1
    rows.append(_row(rid, "302", "阿莫斯之弓", 5, "2026-12-16 20:03:42"))
    return rows


def _pity_by_name(records):
    """用当前（修复后）口径算武器池每金的垫数。"""
    return {item["name"]: item["pity"] for item in build_high_rarity_history(records, "hk4e")}


def _legacy_pity_by_name(records):
    """旧口径（时间原串 + record_id 原串）算垫数——反例守卫用。"""
    counters = {}
    out = {}
    for record in sorted(records, key=lambda r: (str(r["time"]), str(r["record_id"]))):
        group = str(record["gacha_type"])
        counters[group] = counters.get(group, 0) + int(record["count"] or 1)
        if record["rank_type"] != "5":
            continue
        out[record["name"]] = counters[group]
        counters[group] = 0
    return out


# ── 1. record_order 解析与排序键 ────────────────────────────────────
def test_parse_record_time():
    print("[1] 时间解析")
    cases = {
        "2026-12-16T20:03:42+08:00": datetime(2026, 12, 16, 20, 3, 42),
        "2026-12-16 20:03:42": datetime(2026, 12, 16, 20, 3, 42),
        "2026-12-16T20:03:42Z": datetime(2026, 12, 16, 20, 3, 42),
        "2026/12/16 20:03:42": datetime(2026, 12, 16, 20, 3, 42),
        "2026-12-16 20:03": datetime(2026, 12, 16, 20, 3, 0),
        "2026-12-16": datetime(2026, 12, 16),
    }
    for text, expected in cases.items():
        got = parse_record_time(text)
        check(f"解析 {text}", got == expected, f"got={got} want={expected}")
    # 两种写法必须解析到同一时刻，否则排序还会错位
    check(
        "ISO 与朴素写法同刻",
        parse_record_time("2026-09-23T19:05:00+08:00") == parse_record_time("2026-09-23 19:05:00"),
    )
    check("空串落最小时间", parse_record_time("") == datetime.min)
    check("脏数据落最小时间", parse_record_time("不是时间") == datetime.min)
    check("不存在的日期落最小时间", parse_record_time("2026-02-31 10:00:00") == datetime.min)


def test_record_id_key():
    print("[2] record_id 排序键")
    check("1000 排在 999 之后", record_id_sort_key("999") < record_id_sort_key("1000"))
    check("非数字排最后", record_id_sort_key("1000") < record_id_sort_key("_legacy_7"))
    check("空 id 不炸", record_id_sort_key("") == record_id_sort_key(None))


# ── 3. 混合格式下的抽序与垫数 ───────────────────────────────────────
def test_mixed_format_order():
    print("[3] 混合时间格式的抽序")
    rows = _build_fixture()
    ordered = sort_records(rows)
    names = [r["name"] for r in ordered]
    check("ISO 行排在蝶变之前", names.index("铁影阔剑") < names.index("蝶变"))
    check("蝶变之后才是 12 月的抽", names.index("蝶变") < names.index("阿莫斯之弓"))
    check(
        "整体按真实时间升序",
        all(
            parse_record_time(ordered[i]["time"]) <= parse_record_time(ordered[i + 1]["time"])
            for i in range(len(ordered) - 1)
        ),
    )

    pity = _pity_by_name(rows)
    check("蝶变垫数=65（不是 35）", pity.get("蝶变") == 65, f"got={pity.get('蝶变')}")
    check("阿莫斯之弓垫数=65（不是 95）", pity.get("阿莫斯之弓") == 65, f"got={pity.get('阿莫斯之弓')}")
    check("武器池无金超硬保底 80", all(v <= 80 for v in pity.values()), f"pities={pity}")

    # 反例守卫：旧口径确实会算出 95 —— 证明这条断言挡的是真 bug
    legacy = _legacy_pity_by_name(rows)
    check("旧字符串排序复现 95 抽", legacy.get("阿莫斯之弓") == 95, f"legacy={legacy}")
    check("旧字符串排序会把蝶变算成 35", legacy.get("蝶变") == 35, f"legacy={legacy}")


def test_history_order_and_display():
    print("[4] 出金历史倒序 + 时间字段")
    rows = _build_fixture()
    history = build_high_rarity_history(rows, "hk4e")
    check("最近一金在最前", history[0]["name"] == "阿莫斯之弓", f"got={history[0]['name']}")
    check("历史按时间倒序", history[0]["time"] == "2026-12-16 20:03:42")
    check("历史条数=3", len(history) == 3, f"got={len(history)}")


# ── 5. hub 端到端（假 DB，不碰真库）─────────────────────────────────
class _FakeDB:
    def __init__(self, rows):
        self.rows = rows

    def get_gacha_records(self, game_code, uid):
        return list(self.rows)

    def get_latest_gacha_import(self, game_code, uid):
        return None

    def get_gacha_accounts(self, game_code):
        return [{"uid": "100000001"}]

    def get_gacha_record_count(self, game_code, uid):
        return len(self.rows)


def test_hub_payload():
    print("[5] hub._build_hoyo 端到端")
    from game_auto.gacha import hub

    rows = _build_fixture()
    payload = hub._build_hoyo(_FakeDB(rows), "hk4e", "100000001")
    recent = payload["recent"]
    check("最近获得首条=阿莫斯之弓", recent and recent[0]["name"] == "阿莫斯之弓")
    check("最近获得垫数=65", recent and recent[0]["pity"] == 65, f"got={recent[0]['pity'] if recent else None}")
    check(
        "最近获得按时间倒序",
        all(recent[i]["time"] >= recent[i + 1]["time"] for i in range(len(recent) - 1)),
    )
    weapon_pool = next((p for p in payload["pools"] if p["pool_name"] == "武器活动祈愿"), None)
    check("武器池存在且上限 80", weapon_pool is not None and weapon_pool["pity_cap"] == 80)
    check("武器池历史垫数不超上限", weapon_pool is not None
          and all(item["pity"] <= weapon_pool["pity_cap"] for item in weapon_pool["high_rarity_history"]))
    check("武器池当前垫数=0（最后一条就是金）", weapon_pool is not None and weapon_pool["current_pity"] == 0)


def test_luck_consistent():
    print("[6] luck_analysis 同口径")
    rows = _build_fixture()
    luck = luck_analysis.build_hoyo_luck(rows, "hk4e")
    weapon_row = next((r for r in luck["prediction"] if r["group"] == "302"), None)
    check("武器池预测行存在", weapon_row is not None)
    check("武器池当前垫数=0", weapon_row is not None and weapon_row["current_pity"] == 0,
          f"got={weapon_row.get('current_pity') if weapon_row else None}")
    check("硬保底上界=80（距下一金）", weapon_row is not None and weapon_row["worst_case"] == 80,
          f"got={weapon_row.get('worst_case') if weapon_row else None}")


def main():
    test_parse_record_time()
    test_record_id_key()
    test_mixed_format_order()
    test_history_order_and_display()
    test_hub_payload()
    test_luck_consistent()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {', '.join(FAILURES)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
