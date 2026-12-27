# -*- coding: utf-8 -*-
"""统一抽卡页回归（2026-11-29）。

覆盖：
1. 异环 NTE_Gacha_Exporter JSON 解析 / 入库字段；
2. 七游戏统一 payload（原神/鸣潮/终末地/异环/暖暖），含垫数、最近获得；
3. 米哈游 webCaches URL 提取；
4. 鸣潮 ELog 解密 / 分享链接解析；
5. 终末地 HGWebview.log token 提取；
6. 图鉴缓存合并、失败回退；
7. GachaView.qml 离屏加载（禁止真实联网）。

跑法：.venv\\Scripts\\python.exe tests\\suite_gacha_hub_20261129.py
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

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


def _row(game, uid, record_id, gacha_type, name, rank, time_text, item_type="", item_id=""):
    return {
        "record_id": record_id,
        "gacha_type": gacha_type,
        "uigf_gacha_type": "",
        "item_id": item_id,
        "name": name,
        "item_type": item_type,
        "rank_type": str(rank),
        "count": 1,
        "time": time_text,
        "lang": "zh-cn",
        "timezone": "UTC+8",
        "raw_json": "{}",
    }


def _save(db, game, uid, rows):
    import_id = db.start_gacha_import({
        "game_code": game,
        "uid": uid,
        "source_path": "suite",
        "source_hash": "",
        "uigf_version": "",
        "export_app": "suite",
        "export_app_version": "",
        "export_timestamp": "",
        "lang": "zh-cn",
        "timezone": "UTC+8",
        "total_records": len(rows),
        "notes": "suite",
    })
    db.upsert_gacha_records(game, uid, import_id, rows)


def test_nte_import():
    print("[1] 异环 JSON 解析")
    from game_auto.gacha.nte_analysis import extract_uid, load_nte_export, nte_to_db_records

    data = {
        "info": {"uid": "900001"},
        "list": [
            {"time": "2026-11-26T10:00:00+08:00", "name": "娜娜莉", "item_id": "char_1",
             "rank_type": 5, "pool_id": "CardPool_1"},
            {"gacha_ts": 1795827645190, "charName": "明音凛", "charId": "char_2",
             "rarity": 4, "pool_type": "standard"},
            {"time": "2026-11-26 10:01:00", "weaponName": "某弧盘", "weaponId": "wpn_1",
             "rank_type": 5, "pool_type": "arc"},
        ],
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "nte.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        records = load_nte_export(str(path))
        check("解析 3 条", len(records) == 3, len(records))
        check("UID 来自 info", extract_uid(records) == "900001", extract_uid(records))
        pools = {(r["gacha_type"], r["item_type"]) for r in records}
        check("池/类型映射", ("限定棋盘", "character") in pools and ("弧盘研募", "weapon") in pools, pools)
        rows = nte_to_db_records(records, "900001")
        check("入库池显示名", rows[0]["gacha_type"] == "限定棋盘", rows[0]["gacha_type"])
        check("入库池类型", rows[0]["uigf_gacha_type"] == "1", rows[0]["uigf_gacha_type"])


def test_hub_payload():
    print("[2] 统一 payload")
    from game_auto.gacha.hub import build_hub_payload
    from game_auto.storage.workflow_db import WorkflowDB

    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "workflow.sqlite3"))
        # 原神：10 抽出金，再 4 抽垫
        rows = []
        for i in range(1, 15):
            rank = 5 if i == 10 else 3
            rows.append(_row("hk4e", "1001", f"h{i}", "301", "测试五星" if rank == 5 else "三星",
                             rank, f"2026-11-01 10:{i:02d}:00", "角色" if rank == 5 else "武器"))
        _save(db, "hk4e", "1001", rows)
        # 鸣潮：5 抽出金，再 3 抽垫
        rows = []
        for i in range(1, 9):
            rank = 5 if i == 5 else 3
            rows.append(_row("wuwa", "2002", f"w{i}", "限定角色池", "共鸣五星" if rank == 5 else "三星",
                             rank, f"2026-11-02 10:{i:02d}:00", "角色" if rank == 5 else "武器"))
        _save(db, "wuwa", "2002", rows)
        # 终末地：4 抽出 6 星，再 2 抽垫
        rows = []
        for i in range(1, 7):
            rank = 6 if i == 4 else 4
            raw = {
                "name": "终末地六星" if rank == 6 else "四星",
                "rarity": rank,
                "pool_id": "special",
                "pool_name": "限定角色池",
                "pool_display": "限定角色池",
                "gacha_ts": f"2026-11-03 10:0{i}:00",
                "gacha_time": f"2026-11-03 10:0{i}:00",
                "is_new": False,
                "seq_id": f"e{i}",
                "category": "character",
            }
            row = _row("endfield", "3003", f"e{i}", "限定角色池", raw["name"], rank,
                       raw["gacha_time"], raw["category"])
            row["raw_json"] = json.dumps(raw, ensure_ascii=False)
            rows.append(row)
        _save(db, "endfield", "3003", rows)
        # 异环：3 抽出金
        rows = []
        for i in range(1, 6):
            rank = 5 if i == 3 else 4
            rows.append(_row("nte", "4004", f"n{i}", "限定棋盘", "异环五星" if rank == 5 else "四星",
                             rank, f"2026-11-04 10:{i:02d}:00", "character" if rank == 5 else "weapon"))
        _save(db, "nte", "4004", rows)
        # 暖暖 pearpal：第 10 抽出 5 星
        nikki_rows = []
        for i, (draw, rank) in enumerate([(1, "4"), (5, "4"), (10, "5")], start=1):
            raw = {
                # pool_cnt 为 0 基池内序位（draw_index = pool_cnt + 1）
                "pool_id": "1", "card_pool_id": "1", "draw_index": draw, "pool_cnt": draw - 1,
                "item_id": f"100{i}", "rarity": rank,
                "times_from_last_five_stars": 9 if rank == "5" else 0,
                "times_from_last_four_stars": 0,
                "outfit_id": "2001", "outfit_name": "测试套装",
                "item_type_label": "连衣裙",
            }
            nikki_rows.append({
                "record_id": f"nk{i}", "gacha_type": "遥远之海", "uigf_gacha_type": "",
                "item_id": f"100{i}", "name": f"部件{i}", "item_type": "dresses",
                "rank_type": rank, "count": 1, "time": "",
                "lang": "zh-cn", "timezone": "UTC+8",
                "raw_json": json.dumps(raw, ensure_ascii=False),
            })
        _save(db, "nikki", "5005", nikki_rows)

        hk = build_hub_payload(db, "hk4e")
        ov = hk.get("overview") or {}
        check("原神 UID/总抽数", hk.get("uid") == "1001" and ov.get("total_pulls") == 14, ov)
        check("原神出金/垫数", ov.get("high_rarity_count") == 1 and ov.get("current_pity") == 4, ov)
        check("原神最近获得", hk.get("recent") and hk["recent"][0]["name"] == "测试五星", hk.get("recent"))
        check("原神卡池统计", hk.get("pools") and hk["pools"][0]["pool_name"] == "角色活动祈愿", hk.get("pools"))

        wuwa = build_hub_payload(db, "wuwa")
        check("鸣潮垫数", wuwa.get("overview", {}).get("current_pity") == 3, wuwa.get("overview"))
        check("鸣潮出金", wuwa.get("recent") and wuwa["recent"][0]["pity"] == 5, wuwa.get("recent"))

        ef = build_hub_payload(db, "endfield")
        check("终末地 6★", ef.get("overview", {}).get("high_rarity_count") == 1, ef.get("overview"))
        check("终末地垫数", ef.get("overview", {}).get("current_pity") == 2, ef.get("overview"))

        nte = build_hub_payload(db, "nte")
        check("异环出金", nte.get("recent") and nte["recent"][0]["name"] == "异环五星", nte.get("recent"))

        nikki = build_hub_payload(db, "nikki")
        # 每池选源后语义：pearpal 池无时间范围 → mixed（见 hub._build_nikki）
        check("暖暖 mixed 模式（pearpal 池无时间范围）", nikki.get("mode") == "mixed", nikki.get("mode"))
        check("暖暖 5★", nikki.get("overview", {}).get("high_rarity_count") == 1, nikki.get("overview"))
        check("暖暖最近获得", nikki.get("recent") and "第 10 抽" in nikki["recent"][0].get("time_label", ""), nikki.get("recent"))

        from game_auto.gacha.hub import build_high_rarity_records

        hk_rows = build_high_rarity_records(db, "hk4e", "1001")
        check("出金明细只含最高星", hk_rows.get("total") == 1 and len(hk_rows.get("records") or []) == 1,
              [row["name"] for row in hk_rows.get("records") or []])
        check("出金明细 pity", hk_rows["records"][0]["pity"] == 10 and hk_rows["records"][0]["is_high"],
              hk_rows["records"][0])
        filtered = build_high_rarity_records(db, "hk4e", "1001", "角色活动祈愿")
        check("出金按卡池过滤", filtered.get("total") == 1, filtered.get("total"))
        wuwa_rows = build_high_rarity_records(db, "wuwa", "2002")
        check("鸣潮出金明细", wuwa_rows.get("total") == 1 and wuwa_rows["records"][0]["pity"] == 5,
              wuwa_rows.get("records"))
        ef_rows = build_high_rarity_records(db, "endfield", "3003")
        check("终末地出金明细", ef_rows.get("total") == 1 and ef_rows["records"][0]["pity"] == 4,
              ef_rows.get("records"))
        nikki_rows = build_high_rarity_records(db, "nikki", "5005")
        check("暖暖摘要仅五星", nikki_rows.get("partial") and len(nikki_rows.get("records") or []) == 1, nikki_rows)


def test_record_tags():
    print("[2.5] 出金记录逐条标签（歪/中 · 欧非 · 双黄）")
    from game_auto.gacha.hub import build_high_rarity_records
    from game_auto.gacha.luck_analysis import judge_up_state, luck_tag_for_pity
    from game_auto.storage.workflow_db import WorkflowDB

    check("歪到常驻", judge_up_state("hk4e", "角色活动祈愿", "角色", "琴") == "lost")
    check("命中UP", judge_up_state("hk4e", "角色活动祈愿", "角色", "玛薇卡") == "up")
    check("武器池不判", judge_up_state("hk4e", "武器活动祈愿", "武器", "琴") == "")
    check("常驻池不判", judge_up_state("hk4e", "常驻祈愿", "角色", "琴") == "")
    check("集录池不判", judge_up_state("hk4e", "集录祈愿", "角色", "琴") == "")
    check("星铁角色池", judge_up_state("hkrpg", "角色活动跃迁", "角色", "瓦尔特") == "lost")
    check("鸣潮限定池", judge_up_state("wuwa", "限定角色池", "角色", "维里奈") == "lost")
    check("鸣潮联动池", judge_up_state("wuwa", "角色联动池", "角色", "安可") == "lost")
    check("绝区零独家频段", judge_up_state("nap", "独家频段", "代理人", "莱卡恩") == "lost")
    check("绝区零括号名", judge_up_state("nap", "独家频段", "代理人", "「11号」") == "lost")
    check("绝区零常驻频段不判", judge_up_state("nap", "常驻频段", "代理人", "莱卡恩") == "")
    check("终末地无卡池名不判", judge_up_state("endfield", "限定角色池", "character", "某角色") == "")
    # 终末地歪/中按真实卡池名查档期表（2026-12-06）：没有常驻名单那套口径，
    # 表里没有的池不判；命中档期表时 ≠当期UP 就是歪。
    check("终末地按档期判歪",
          judge_up_state("endfield", "限定角色池", "character", "余烬", "轻飘飘的信使") == "lost")
    check("终末地未知卡池不判",
          judge_up_state("endfield", "限定角色池", "character", "余烬", "没登记的池") == "")
    check("异环不判", judge_up_state("nte", "限定棋盘", "character", "某角色") == "")

    # 异环弧盘研募口径（2026-12-06）：S 弧盘 60 抽小保底、当期 UP 80 抽大保底，
    # 80 抽前出 S 只有 25% 是 UP。欧非档位必须按 60 算——按 80 算会把 57 抽
    # 标成「正常」，实际离 S 保底只剩 3 抽。官方明细不标 UP，逐条仍不出歪标。
    from game_auto.gacha.hub import _nte_pool_mechanics, _pity_cap

    check("异环弧盘 S 保底 60", _pity_cap("nte", "弧盘研募") == 60, _pity_cap("nte", "弧盘研募"))
    check("异环角色池保持 90", _pity_cap("nte", "限定棋盘") == 90, _pity_cap("nte", "限定棋盘"))
    check("其它武器池仍 80", _pity_cap("wuwa", "限定武器池") == 80)
    arc_meta = _nte_pool_mechanics("弧盘研募")
    check("异环弧盘含歪口径",
          arc_meta.get("up_pity_cap") == 80 and arc_meta.get("mechanic_tag") == "含歪"
          and arc_meta.get("high_noun") == "S 弧盘"
          and "60" in arc_meta.get("mechanic_note", "") and "80" in arc_meta.get("mechanic_note", "")
          and "25%" in arc_meta.get("mechanic_note", ""), arc_meta)

    # 暖暖数据口径特殊（Pearpal 摘要/套装部件机制），逐条标签整体不启用
    from game_auto.gacha.luck_analysis import mark_record_tags

    nikki_rows = [{"pool_name": "我心不落", "pity": 6, "twin": True, "up_state": "up", "luck_tag": "欧"}]
    mark_record_tags(nikki_rows, "nikki", lambda _pool: 20)
    check("暖暖不打标签", nikki_rows[0]["up_state"] == "" and nikki_rows[0]["luck_tag"] == "" and not nikki_rows[0]["twin"])

    # 异环：欧非档位保留（rareCount 垫数真实），双黄停用——官方明细 timeStamp
    # 是服务端批量落账时刻（同一秒两条出金、rareCount=10 物理不可能），≤120s
    # 判定会把批量写库全误标成双黄
    nte_rows = [
        {"pool_name": "弧盘研募", "pity": 40, "time": "2026-11-05 20:04:21", "twin": True},
        {"pool_name": "弧盘研募", "pity": 12, "time": "2026-11-05 20:04:45", "twin": True},
        {"pool_name": "弧盘研募", "pity": 57, "time": "2026-11-06 20:04:00", "twin": True},
        {"pool_name": "弧盘研募", "pity": 38, "time": "2026-11-06 20:05:00", "twin": True},
    ]
    mark_record_tags(nte_rows, "nte", lambda pool: _pity_cap("nte", pool))
    check("异环保留欧非", nte_rows[0]["luck_tag"] == "正常" and nte_rows[1]["luck_tag"] == "欧",
          [r["luck_tag"] for r in nte_rows])
    # 按旧口径 80 会算成「正常」；真实 S 保底 60，57 抽离吃满只剩 3 抽
    check("异环弧盘 57 抽按 60 算非", nte_rows[2]["luck_tag"] == "非", nte_rows[2]["luck_tag"])
    check("异环弧盘 38 抽按 60 算正常", nte_rows[3]["luck_tag"] == "正常", nte_rows[3]["luck_tag"])
    check("异环不判双黄", not nte_rows[0]["twin"] and not nte_rows[1]["twin"],
          [r["twin"] for r in nte_rows])

    # 欧非只留三档（≤56% 欧 / ≤83% 正常 / 其余 非），垫数条与标签共用这套阈值
    check("欧档", luck_tag_for_pity(10, 90) == "欧")
    check("欧档上界", luck_tag_for_pity(50, 90) == "欧", luck_tag_for_pity(50, 90))
    check("正常下界", luck_tag_for_pity(51, 90) == "正常", luck_tag_for_pity(51, 90))
    check("正常上界", luck_tag_for_pity(74, 90) == "正常", luck_tag_for_pity(74, 90))
    check("非下界", luck_tag_for_pity(75, 90) == "非", luck_tag_for_pity(75, 90))
    check("吃满硬保底=非", luck_tag_for_pity(90, 90) == "非", luck_tag_for_pity(90, 90))
    check("鸣潮 80 抽换算", luck_tag_for_pity(66, 80) == "正常" and luck_tag_for_pity(40, 80) == "欧")
    check("终末地 99 抽换算", luck_tag_for_pity(50, 99) == "欧"
          and luck_tag_for_pity(62, 99) == "正常" and luck_tag_for_pity(99, 99) == "非")
    check("非法输入", luck_tag_for_pity(0, 90) == "" and luck_tag_for_pity(10, 0) == "")

    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "workflow.sqlite3"))
        rows = []
        # 301 池时间线（各游戏十连在日志里是同秒批量，见 luck_analysis 注释）：
        #   77 抽垫 → 10:00:00 那发十连：琴 歪（垫 78）+ 5 三星 + 测试UP角色 中
        #   （垫 6，同一发十连 → 双黄对）→ 数日后 20 抽垫 → 莫娜 歪（不双黄）
        seq = []
        for i in range(77):
            seq.append(("三星", 3, "武器", f"2026-11-19 00:{i // 60:02d}:{i % 60:02d}"))
        seq.append(("琴", 5, "角色", "2026-11-20 10:00:00"))
        for _ in range(5):
            seq.append(("三星", 3, "武器", "2026-11-20 10:00:00"))
        seq.append(("测试UP角色", 5, "角色", "2026-11-20 10:00:00"))
        for i in range(20):
            seq.append(("三星", 3, "武器", f"2026-11-24 00:{i // 60:02d}:{i % 60:02d}"))
        seq.append(("莫娜", 5, "角色", "2026-11-25 09:00:00"))
        for idx, (name, rank, item_type, time_text) in enumerate(seq):
            rows.append(_row("hk4e", "7001", f"t{idx}", "301", name, rank, time_text, item_type))
        _save(db, "hk4e", "7001", rows)

        payload = build_high_rarity_records(db, "hk4e", "7001")
        records = payload.get("records") or []
        check("三条出金", len(records) == 3, [r["name"] for r in records])
        by_name = {r["name"]: r for r in records}
        check("琴标歪", by_name["琴"]["up_state"] == "lost")
        check("UP标中", by_name["测试UP角色"]["up_state"] == "up")
        check("莫娜标歪", by_name["莫娜"]["up_state"] == "lost")
        check("双黄成对", by_name["琴"]["twin"] and by_name["测试UP角色"]["twin"] and not by_name["莫娜"]["twin"])
        check("琴非档", by_name["琴"]["luck_tag"] == "非")
        check("UP欧档", by_name["测试UP角色"]["luck_tag"] == "欧")
        check("莫娜欧档", by_name["莫娜"]["luck_tag"] == "欧")
        # 池级歪率：歪→必中→歪，真正打 50/50 的只有 2 金且全歪
        char_stats = (payload.get("pool_stats") or {}).get("角色活动祈愿") or {}
        check("池级歪率分母剔除必中",
              char_stats.get("total") == 3 and char_stats.get("lost") == 2
              and char_stats.get("guaranteed") == 1 and char_stats.get("fifty_fifty_total") == 2
              and char_stats.get("off_rate") == 100.0
              and char_stats.get("state_text") == "大保底·下金必中",
              payload.get("pool_stats"))
        filtered = build_high_rarity_records(db, "hk4e", "7001", "角色活动祈愿")
        check("池过滤标签保留", filtered.get("total") == 3
              and all(r.get("up_state") for r in filtered.get("records") or []),
              [(r["name"], r.get("up_state")) for r in filtered.get("records") or []])
        check("池过滤后仍带歪率汇总",
              (filtered.get("pool_stats") or {}).get("角色活动祈愿", {}).get("off_rate") == 100.0,
              filtered.get("pool_stats"))


def test_hoyo_cache():
    print("[3] 米哈游 webCaches")
    from game_auto.gacha.sync import (
        api_url_from_web_url,
        extract_hoyo_api_url,
        extract_hoyo_api_url_candidates,
    )

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cache = root / "StarRail_Data" / "webCaches" / "2.0.0.0" / "Cache" / "Cache_Data" / "data_2"
        cache.parent.mkdir(parents=True)
        url = (
            "https://webstatic.mihoyo.com/hkrpg/event/e20211215gacha-v2/index.html"
            "?authkey_ver=1&auth_appid=webview_gacha&gacha_id=abc&timestamp=1"
            "&region=prod_gf_cn&lang=zh-cn&authkey=XYZ"
        )
        cache.write_bytes(b"\x00prefix " + url.encode() + b"\x00suffix")
        api = extract_hoyo_api_url(root, "hkrpg")
        check("提取 API URL", api.startswith("https://public-operation-hkrpg.mihoyo.com/"), api)
        check("保留 authkey", "authkey=XYZ" in api, api)
        check("web→api 映射", api_url_from_web_url("nap", "https://webstatic.mihoyo.com/nap/event/e20230424gacha/x?y=1") != "")

        # 2.54+ 新版记录页：URL 落在 data_1、host 换成 act.mihoyo.com、
        # 路径不再带 gacha 字样（e20260928wishrate 系），且带 max_id 分页参数
        fresh = (
            "https://act.mihoyo.com/sr/event/e20260928wishrate-abcdef/index.html"
            "?authkey_ver=1&sign_type=2&auth_appid=webview_gacha&lang=zh-cn&plat_type=pc"
            "&page=1&size=20&max_id=0&game_biz=hkrpg_cn&authkey=FRESH"
        )
        data1 = cache.parent / "data_1"
        data1.write_bytes(b"\x00junk " + fresh.encode() + b"\x00tail")
        os.utime(data1, (time.time() + 10, time.time() + 10))
        api2 = extract_hoyo_api_url(root, "hkrpg")
        check(
            "data_1 新格式可提取",
            api2.startswith("https://public-operation-hkrpg.mihoyo.com/") and "authkey=FRESH" in api2,
            api2,
        )
        check("新格式分页参数剥离", "max_id=" not in api2 and "page=" not in api2, api2)

        # 官方接口直链（缓存里出现过完整 getGachaLog URL）直接作为候选
        direct = (
            "https://public-operation-hkrpg.mihoyo.com/common/hkrpg_gacha_record/api/getGachaLog"
            "?authkey_ver=1&auth_appid=webview_gacha&lang=zh-cn&authkey=XYZ"
            "&gacha_type=1&page=1&size=20&end_id=0"
        )
        data3 = cache.parent / "data_3"
        data3.write_bytes(b"\x00" + direct.encode() + b"\x00")
        os.utime(data3, (time.time() + 20, time.time() + 20))
        candidates = extract_hoyo_api_url_candidates(root, "hkrpg")
        check(
            "接口直链候选",
            candidates and candidates[0].startswith("https://public-operation-hkrpg.mihoyo.com/")
            and "page=" not in candidates[0],
            candidates[:1],
        )

        # badge authKey 等 auth_appid != webview_gacha 的链接不能混进候选
        badge = (
            "https://api-takumi.mihoyo.com/common/badge/v1/login/authKey"
            "?auth_appid=badge&authkey=BADKEY&lang=zh-cn"
        )
        (cache.parent / "data_0").write_bytes(b"\x00" + badge.encode() + b"\x00")
        candidates2 = extract_hoyo_api_url_candidates(root, "hkrpg")
        check("非抽卡 auth_appid 被过滤", all("authkey=BADKEY" not in c for c in candidates2), candidates2)


def test_hoyo_sync_probe():
    print("[3b] 米哈游候选探测")
    from unittest import mock

    import game_auto.gacha.sync as sync_mod

    def _fake_fetch_factory(behavior):
        calls = []

        def fake_fetch(api, game_code, gacha_type, page, end_id):
            calls.append(api)
            mode = behavior(api)
            if mode == "expired":
                raise sync_mod.GachaSyncError(
                    "抽卡链接已过期，请重新打开一次游戏内的抽卡记录页面",
                    need_action="open_gacha_history",
                )
            if mode == "network":
                raise sync_mod.GachaSyncError("网络错误: 模拟断网")
            if page == 1:
                return [{
                    "id": "100", "uid": "9001", "gacha_type": "11",
                    "name": "测试角色", "item_type": "角色", "rank_type": "5",
                    "time": "2026-11-18 21:43:33",
                }]
            return []

        return fake_fetch, calls

    stale_api = (
        "https://public-operation-hkrpg.mihoyo.com/common/hkrpg_gacha_record/api/getGachaLog"
        "?authkey=STALE&auth_appid=webview_gacha&lang=zh-cn&plat_type=pc&game_biz=hkrpg_cn"
    )
    fresh_api = stale_api.replace("STALE", "FRESH")

    # 场景 A：第一枚候选过期 → 自动落到下一枚继续同步
    fetch, calls = _fake_fetch_factory(lambda api: "expired" if "STALE" in api else "ok")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cache = root / "StarRail_Data" / "webCaches" / "2.0.0.0" / "Cache" / "Cache_Data" / "data_2"
        cache.parent.mkdir(parents=True)
        # 同一文件里 offset 大（更新）的放 STALE：验证最新候选过期后
        # 探测会落到旧候选继续，而不是整体报「链接已过期」
        cache.write_bytes(
            b"\x00" + fresh_api.encode() + b"\x00" + stale_api.encode() + b"\x00"
        )
        with mock.patch.object(sync_mod, "_hoyo_fetch_page", fetch), \
                mock.patch.object(sync_mod.time, "sleep", lambda *_: None):
            result = sync_mod.sync_hoyo_gacha("hkrpg", install_root=root)
    check("过期候选自动跳过", result["ok"] and len(result["rows"]) == 1, result.get("warning"))
    check("先试新候选再试旧候选", calls[0] == stale_api and fresh_api in calls, calls[:3])
    check("探测请求计入 requests", result["requests"] >= 2, result["requests"])

    # 场景 B：网络错误不能被候选循环吞掉、换成「过期」话术
    fetch2, _ = _fake_fetch_factory(lambda api: "network")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cache = root / "StarRail_Data" / "webCaches" / "2.0.0.0" / "Cache" / "Cache_Data" / "data_2"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"\x00" + fresh_api.encode() + b"\x00")
        with mock.patch.object(sync_mod, "_hoyo_fetch_page", fetch2), \
                mock.patch.object(sync_mod.time, "sleep", lambda *_: None):
            try:
                sync_mod.sync_hoyo_gacha("hkrpg", install_root=root)
                check("网络错误原样抛出", False, "没有抛异常")
            except sync_mod.GachaSyncError as exc:
                check("网络错误原样抛出", "网络错误" in str(exc), str(exc))


def test_hoyo_cache_shared_read():
    print("[3c] 米哈游缓存共享读 / 读不到要报对原因")
    from unittest import mock

    import game_auto.gacha.sync as sync_mod

    api = (
        "https://public-operation-hkrpg.mihoyo.com/common/hkrpg_gacha_record/api/getGachaLog"
        "?authkey=SHARED&auth_appid=webview_gacha&game_biz=hkrpg_cn"
    )

    def _root(tmp):
        root = Path(tmp)
        cache = root / "StarRail_Data" / "webCaches" / "2.0.0.0" / "Cache" / "Cache_Data"
        cache.mkdir(parents=True)
        (cache / "data_1").write_bytes(b"\x00locked\x00")
        (cache / "data_2").write_bytes(b"\x00free\x00")
        os.utime(cache / "data_1", (time.time() + 10, time.time() + 10))
        return root, cache

    # ① 新文件被占用读不到 → 跳过它继续用旧文件，不能整体失败
    with tempfile.TemporaryDirectory() as tmp:
        root, cache = _root(tmp)

        def fake_read(path):
            if path.name == "data_1":
                raise OSError(13, "sharing violation")
            _ = cache
            return b"\x00" + api.encode() + b"\x00"

        with mock.patch.object(sync_mod, "_read_cache_bytes", fake_read):
            candidates, unreadable = sync_mod._collect_hoyo_candidates(root, "hkrpg")
            picked = sync_mod.extract_hoyo_api_url_candidates(root, "hkrpg")
        check("被占用文件跳过不阻断", picked and "authkey=SHARED" in picked[0], picked[:1])
        check("读不到的文件计数", unreadable == 1, unreadable)
        check("_collect 与 extract 口径一致", candidates == picked, (candidates, picked))

    # ② 全部读不到 → 报「缓存被占用」，不能报成「链接已过期」（否则把用户引去重开页面）
    with tempfile.TemporaryDirectory() as tmp:
        root, _cache = _root(tmp)

        def fail_read(path):
            raise OSError(13, "sharing violation")

        with mock.patch.object(sync_mod, "_read_cache_bytes", fail_read):
            try:
                sync_mod.sync_hoyo_gacha("hkrpg", install_root=root)
                check("全读不到要报占用", False, "没有抛异常")
            except sync_mod.GachaSyncError as exc:
                check("全读不到要报占用", "缓存读不到" in str(exc), str(exc))
                check("全读不到不算过期", "已过期" not in str(exc), str(exc))


def test_hoyo_rate_limit_retry():
    print("[3d] 抽卡接口 2001 退避重试 / 中断要说清停在哪")
    from unittest import mock

    import game_auto.gacha.sync as sync_mod

    api = (
        "https://public-operation-hkrpg.mihoyo.com/common/hkrpg_gacha_record/api/getGachaLog"
        "?authkey=FRESH&auth_appid=webview_gacha&game_biz=hkrpg_cn"
    )

    def _prepare(tmp):
        root = Path(tmp)
        cache = root / "StarRail_Data" / "webCaches" / "2.0.0.0" / "Cache" / "Cache_Data"
        cache.mkdir(parents=True)
        (cache / "data_2").write_bytes(b"\x00" + api.encode() + b"\x00")
        return root

    # ① 前两次 2001，第三次成功 → 换池后仍能把整次同步跑完（不再一刀切 break）
    state = {"limited": 0}

    def fetch_flaky(api_url, game_code, gacha_type, page, end_id):
        if page == 1 and state["limited"] < 2:
            state["limited"] += 1
            raise sync_mod.GachaSyncError("抽卡接口被限流了（visit too frequently）", partial=True)
        if page == 1:
            return [{
                "id": f"{gacha_type}-1", "uid": "9001", "gacha_type": str(gacha_type),
                "name": "测试角色", "item_type": "角色", "rank_type": "5",
                "time": "2026-12-16 20:01:30",
            }]
        return []

    with tempfile.TemporaryDirectory() as tmp:
        root = _prepare(tmp)
        sleeps = []
        with mock.patch.object(sync_mod, "_hoyo_fetch_page", fetch_flaky), \
                mock.patch.object(sync_mod.time, "sleep", lambda sec: sleeps.append(sec)):
            result = sync_mod.sync_hoyo_gacha("hkrpg", install_root=root)
    check("2001 退避后仍成功", result["ok"] and not result["partial"], result.get("warning"))
    check("退避梯度用上", sleeps[:1] == [sync_mod.HOYO_RATE_LIMIT_BACKOFFS[0]], sleeps[:3])
    check("换池有间隔", sync_mod.HOYO_POOL_GAP in sleeps, sleeps[:6])

    # ② 持续 2001 → partial 收尾，并说清停在哪个池、还剩几个池
    def fetch_limited(api_url, game_code, gacha_type, page, end_id):
        if page == 1 and gacha_type != 1:
            raise sync_mod.GachaSyncError("抽卡接口被限流了（visit too frequently）", partial=True)
        if page == 1:
            return [{
                "id": "1-1", "uid": "9001", "gacha_type": "1",
                "name": "测试角色", "item_type": "角色", "rank_type": "5",
                "time": "2026-12-16 20:01:30",
            }]
        return []

    with tempfile.TemporaryDirectory() as tmp:
        root = _prepare(tmp)
        with mock.patch.object(sync_mod, "_hoyo_fetch_page", fetch_limited), \
                mock.patch.object(sync_mod.time, "sleep", lambda *_: None):
            result = sync_mod.sync_hoyo_gacha("hkrpg", install_root=root)
    check("限流中断仍保留已抓数据", result["ok"] and len(result["rows"]) == 1, len(result["rows"]))
    check("中断标明停在哪池", result["partial"] and result["stopped_pool"] == "新手跃迁",
          result.get("stopped_pool"))
    check("中断标明剩余池", result["remaining_pools"] == ["角色活动跃迁", "光锥活动跃迁"],
          result.get("remaining_pools"))


def test_wuwa_log():
    print("[4] 鸣潮日志/链接")
    from game_auto.gacha.sync import (
        ELOG_KEY_EVEN,
        ELOG_KEY_ODD,
        decrypt_elog,
        extract_wuwa_links,
        parse_wuwa_link,
        read_wuwa_logs_text,
    )

    link = (
        "https://aki-gm-resources.aki-game.com/aki/gacha/index.html#/record?"
        "player_id=123&resources_id=pool&svr_id=76402&lang=zh-Hans&record_id=rec"
    )
    plain = ("日志 " + link + " 结束").encode("utf-8")
    encrypted = bytearray(plain)
    for i, value in enumerate(plain):
        # 解密按密文奇偶选 key；两个 key 都是奇数会翻转奇偶，
        # 所以加密时按明文奇偶反选。
        encrypted[i] = value ^ ((ELOG_KEY_EVEN if (value & 1) == 0 else ELOG_KEY_ODD))
    check("ELog 解密往返", decrypt_elog(bytes(encrypted)) == plain)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        logs = root / "Client" / "Saved" / "Logs"
        logs.mkdir(parents=True)
        (logs / "Client.log").write_bytes(b"\xef\xbb\xbf" + plain)
        text, decoded, skipped = read_wuwa_logs_text(root)
        check("明文日志可读", decoded == 1 and skipped == 0, (decoded, skipped))
        links = extract_wuwa_links(text)
        check("提取分享链接", links and links[0] == link, links)
        params = parse_wuwa_link(link)
        check("解析链接参数", params and params["player_id"] == "123" and params["server_id"] == "76402", params)


def test_endfield_log():
    print("[5] 终末地日志 Token")
    from game_auto.gacha.sync import read_endfield_token_from_log

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        log = home / "AppData" / "LocalLow" / "Hypergryph" / "Endfield" / "sdklogs" / "HGWebview.log"
        log.parent.mkdir(parents=True)
        log.write_text(
            "x https://ef-webview.hypergryph.com/page/gacha_char?u8_token=TOKEN123&server=1 y",
            encoding="utf-8",
        )
        auth = read_endfield_token_from_log(home)
        check("日志 token", auth and auth["token"] == "TOKEN123" and auth["provider"] == "hypergryph", auth)


def test_catalog():
    print("[6] 图鉴缓存/回退")
    from game_auto.gacha.catalog import Catalog

    def fake_hoyo():
        return {
            "hk4e": {"by_id": {"15301": {"name": "某某武器", "icon": "https://x/15301.png"}},
                     "by_name": {}, "errors": []},
            "hkrpg": {"by_id": {}, "by_name": {}, "errors": []},
            "nap": {"by_id": {}, "by_name": {}, "errors": []},
        }

    with tempfile.TemporaryDirectory() as tmp:
        cache_dir = Path(tmp)
        catalog = Catalog(cache_dir, fetchers={"hoyo": fake_hoyo}, download_icons=False)
        hit = catalog.lookup("hk4e", "15301", "x")
        check("按 id 查图鉴", hit and hit["name"] == "某某武器", hit)
        payload = {
            "game_code": "hk4e",
            "recent": [{"name": "某某武器", "item_id": "15301"}],
            "pools": [{"high_rarity_history": [{"name": "某某武器", "item_id": "15301"}]}],
            "top_items": [],
        }
        catalog.attach_game(payload)
        check("附加 icon_url", payload["recent"][0].get("icon_url") == "https://x/15301.png", payload["recent"][0])

        # 暖暖头像：URL 由 item_id 直接拼出（gongeo.us CDN），不拉五源元数据
        nikki_payload = {
            "game_code": "nikki",
            "recent": [{"name": "如海不尽", "item_id": "2020200526"}],
            "pools": [],
            "top_items": [],
        }
        catalog.attach_game(nikki_payload)
        check(
            "暖暖头像 URL 拼接",
            nikki_payload["recent"][0].get("icon_url")
            == "https://cdn.gongeo.us/images/items/icons/2020200526.png",
            nikki_payload["recent"][0],
        )
        check("暖暖无 item_id 无图标", catalog.lookup("nikki", "", "如海不尽") is None)

        calls = {"n": 0}

        def counting_fetch():
            calls["n"] += 1
            raise RuntimeError("boom")

        cold = Catalog(cache_dir / "nikki_cold", fetchers={"hoyo": counting_fetch}, download_icons=False)
        cold_payload = {
            "game_code": "nikki",
            "recent": [{"name": "如海不尽", "item_id": "2020200526"}],
            "pools": [],
            "top_items": [],
        }
        cold.attach_game(cold_payload)
        check("暖暖头像不触发五源抓取", calls["n"] == 0, calls)
        check(
            "冷缓存暖暖 icon_url",
            cold_payload["recent"][0].get("icon_url")
            == "https://cdn.gongeo.us/images/items/icons/2020200526.png",
            cold_payload["recent"][0],
        )

        failing = Catalog(cache_dir, fetchers={"hoyo": lambda: (_ for _ in ()).throw(RuntimeError("boom"))})
        restored = failing.load(force=True)
        check("失败回退旧缓存", restored["games"]["hk4e"]["by_id"].get("15301") is not None, restored)

    # 库街区新协议回归：2026-11-29 起旧 JSON body + wikiType 被拒
    # （500「wiki库类型不能为空」），必须 form-urlencoded + wiki_type/source/devcode 头。
    import game_auto.gacha.catalog as catalog_mod

    captured = {"bodies": [], "headers": []}

    class _FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({
                "code": 200,
                "data": {"results": {"records": [
                    {"name": "洛可可", "content": {"contentUrl": "https://x/luokeke.png"}},
                ]}},
            }).encode("utf-8")

    def fake_urlopen(req, timeout=None):
        captured["bodies"].append(req.data.decode("utf-8"))
        # urllib 把请求头首字母规范化（wiki_type -> Wiki_type），比较时统一小写
        captured["headers"].append({key.lower(): value for key, value in req.headers.items()})
        return _FakeResponse()

    old_urlopen = catalog_mod.urlopen
    catalog_mod.urlopen = fake_urlopen
    try:
        wuwa = catalog_mod._fetch_wuwa_icons()
    finally:
        catalog_mod.urlopen = old_urlopen
    check("鸣潮图鉴解析", wuwa["by_name"].get("洛可可", {}).get("icon") == "https://x/luokeke.png", wuwa)
    check("form-urlencoded 参数", any("catalogueId=1105" in body for body in captured["bodies"]), captured["bodies"][:1])
    headers = captured["headers"][0] if captured["headers"] else {}
    check("wiki_type 请求头", headers.get("wiki_type") == "9", headers)
    check("source/devcode 请求头", headers.get("source") == "h5" and len(headers.get("devcode") or "") == 32, headers)

    # 绝区零静态图鉴源偶发返回 gzip 体，_http_text 必须解压后再 json.loads
    import gzip

    check("gzip 响应解压", catalog_mod._decode_body(gzip.compress(b'{"ok":1}'), "gzip") == b'{"ok":1}')
    check("魔数识别 gzip", catalog_mod._decode_body(gzip.compress(b'{"ok":2}'), "") == b'{"ok":2}')


def test_qml_load():
    print("[7] GachaView 离屏加载")
    from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from PySide6.QtWidgets import QApplication

    messages = []

    def handler(mode, ctx, msg):
        messages.append(str(msg))

    qInstallMessageHandler(handler)
    app = QApplication.instance() or QApplication(sys.argv)
    from pyhuskarui.husapp import HusApp
    from game_auto.ui.bridge import UiBridge
    from game_auto.ui.theme import apply_tokens_to_engine
    import game_auto.gacha.catalog as catalog_mod

    class FakeCatalog:
        def attach_game(self, payload):
            payload["catalog"] = {"updated_at": 1, "errors": []}

    old_get = catalog_mod.get_catalog
    catalog_mod.get_catalog = lambda: FakeCatalog()
    try:
        engine = QQmlApplicationEngine()
        HusApp.initialize(engine)
        bridge = UiBridge()
        engine.rootContext().setContextProperty("bridge", bridge)
        apply_tokens_to_engine(engine)
        qml_dir = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
        view_url = QUrl.fromLocalFile(str(qml_dir / "views" / "GachaView.qml")).toString()
        wrapper = QQmlComponent(engine)
        wrapper.setData(
            f"""
            import QtQuick
            import QtQuick.Controls.Basic
            Window {{
                width: 1280; height: 900; visible: true
                Loader {{ anchors.fill: parent; source: "{view_url}" }}
            }}
            """.encode("utf-8"),
            QUrl.fromLocalFile(str(qml_dir)),
        )
        window = wrapper.create()
        check("有根对象", window is not None, wrapper.errorString()[:200] if window is None else "")
        end = time.time() + 3
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        root = window.findChild(QObject, "gachaView") if window is not None else None
        check("抽卡视图已加载", root is not None)
        errors = [
            m for m in messages
            if "GachaView.qml" in m or "ReferenceError" in m or "TypeError" in m or "Cannot assign" in m
        ]
        check("无 QML 错误", not errors, errors[:3])

        # 塞入假卡池并展开，让卡池行内联出金列表真正实例化一次
        root.setProperty("hub", {
            "game_code": "hk4e", "label": "原神", "high_label": "5★",
            "pools": [{
                "pool_name": "测试卡池", "category": "character",
                "total_pulls": 10, "high_rarity_count": 2, "high_rarity_rate": "20%",
                "average_pity": 5, "current_pity": 0, "pity_cap": 90,
                # 异环弧盘研募的机制字段：含歪标 + 60/80 口径说明
                "high_noun": "S 弧盘", "mechanic_tag": "含歪", "up_pity_cap": 80,
                "mechanic_note": "含歪池：S 弧盘 60 抽小保底，当期 UP 80 抽大保底。",
            }],
            "recent": [], "top_items": [], "accounts": [], "games": [],
            "overview": {},
        })
        root.setProperty("recordPayload", {
            "total": 2, "note": "", "truncated": False, "partial": False,
            "pool_stats": {
                "测试卡池": {"total": 2, "up": 1, "lost": 1, "guaranteed": 1,
                             "fifty_fifty_total": 1, "off_rate": 100.0,
                             "off_rate_text": "100.0%", "state_text": "小保底"},
            },
            "records": [
                {"name": "测试五星", "time": "2026-11-01 10:10:00", "time_label": "",
                 "rank": "5", "rank_label": "5★", "is_high": True, "pity": 10,
                 "pool_name": "测试卡池", "category": "character", "item_type": "角色",
                 "item_id": "", "draw_index": 10, "is_new": False,
                 "up_state": "lost", "luck_tag": "非", "twin": False,
                 "icon_url": "", "icon_path": ""},
                {"name": "测试五星二", "time": "2026-11-01 10:11:00", "time_label": "",
                 "rank": "5", "rank_label": "5★", "is_high": True, "pity": 1,
                 "pool_name": "测试卡池", "category": "weapon", "item_type": "武器",
                 "item_id": "", "draw_index": 11, "is_new": False,
                 "up_state": "up", "luck_tag": "欧", "twin": True,
                 "icon_url": "", "icon_path": ""},
            ],
        })
        root.setProperty("expandedPool", "测试卡池")
        end_expand = time.time() + 1.5
        while time.time() < end_expand:
            app.processEvents()
            time.sleep(0.01)
        expand_errors = [
            m for m in messages
            if "GachaView.qml" in m or "ReferenceError" in m or "TypeError" in m or "Cannot assign" in m
        ]
        check("展开区无 QML 错误", len(expand_errors) == len(errors), expand_errors[len(errors):][:3])

        def find_visual(name, node):
            hits = []
            if node is None:
                return hits
            if node.objectName() == name:
                hits.append(node)
            for child in node.childItems():
                hits.extend(find_visual(name, child))
            return hits

        scene = window.contentItem()
        blocks = find_visual("gachaPoolBlock", scene)
        panels = find_visual("gachaPoolPanel", scene)
        gold_rows = find_visual("gachaGoldRow", scene)
        check("卡池行已实例化", len(blocks) == 1 and len(panels) == 1, (len(blocks), len(panels)))
        check("展开高度含出金列表", bool(blocks) and blocks[0].height() > 42,
              blocks[0].height() if blocks else None)
        check("出金行已实例化", len(gold_rows) == 2, len(gold_rows))

        # 垫数条颜色必须随档位单调：欧=绿、非=红。旧实现直接复用标签文字色，
        # 「欧皇」是褐色、比「偏欧」的绿更接近「非」的红（2026-12-08 实测）。
        bars = find_visual("gachaPityBar", scene)
        bar_colors = sorted(bar.property("color").name() for bar in bars)
        check("垫数条按三档取色", bar_colors == ["#16a34a", "#dc2626"], bar_colors)

        # 机制口径必须真的渲染出来：只有「含歪」标 + 60/80 说明同时在场，
        # 12 件 S 弧盘才不会被读成 12 把当期专武。
        stat_tags = find_visual("gachaPoolMechanicTag", scene)
        check("池机制标已渲染", len(stat_tags) == 1 and stat_tags[0].property("visible") is True,
              [tag.property("visible") for tag in stat_tags])
        check("池机制标具备有效 implicitWidth 且无 0 宽塌陷",
              len(stat_tags) == 1 and stat_tags[0].implicitWidth() > 0
              and stat_tags[0].width() >= stat_tags[0].implicitWidth() - 0.5,
              [(round(tag.width(), 1), round(tag.implicitWidth(), 1)) for tag in stat_tags])
        notes = find_visual("gachaPoolMechanicNote", scene)
        note_text = str(notes[0].property("text")) if notes else ""
        check("池机制说明已渲染", len(notes) == 1 and "60 抽" in note_text and "80 抽" in note_text,
              note_text)

        # 蓝色星原：面板必须在真引擎里实例化一次——2026-12-27 起提权抓包入口
        # 已撤下（载荷 AES-GCM 解密不了），现行入口只剩 OCR 与悠悠导入。
        root.setProperty("selectedGame", "azur_promilia")
        root.setProperty("hub", {
            "game_code": "azur_promilia", "label": "蓝色星原", "high_label": "5★",
            "pools": [], "recent": [], "top_items": [], "accounts": [], "games": [],
            "overview": {}, "source_note": "记录来自本地 OCR 读屏采集或悠悠 data.json 导入。",
        })
        app.processEvents()
        errors_azur = [
            m for m in messages
            if "GachaView.qml" in m or "ReferenceError" in m or "TypeError" in m
        ]
        check("蓝原面板无绑定错误", not errors_azur, errors_azur[:3])
        # OCR 读屏采集入口（2026-12-05）：与提权抓包互补的第二条数据源。
        # 按钮被误删/objectName 改动会让入口静默消失，这里锁住它的存在。
        ocr_buttons = find_visual("azurOcrCollectButton", scene)
        check("蓝原 OCR 采集入口存在", len(ocr_buttons) == 1, len(ocr_buttons))
        # 悠悠 data.json 导入入口（2026-12-06）：外部工具产物只读导入，
        # 按钮靠 objectName 锚定，防止改版时被顺手删掉。
        yoyo_buttons = find_visual("azurYoyoImportButton", scene)
        check("蓝原悠悠导入入口存在", len(yoyo_buttons) == 1, len(yoyo_buttons))
        # 外部悠悠采集器（自备 exe，不提供下载）的启停开关与选程序入口
        yoyo_switches = find_visual("azurYoyoSwitch", scene)
        check("蓝原悠悠采集器开关存在", len(yoyo_switches) == 1, len(yoyo_switches))
        yoyo_exe_buttons = find_visual("azurYoyoExeButton", scene)
        check("蓝原悠悠采集器选程序入口存在", len(yoyo_exe_buttons) == 1, len(yoyo_exe_buttons))

        # 已停用的提权抓包槽位：旧 QML/外部调用必须立即拒绝并指向 OCR/悠悠，
        # 不能再拉起 600 秒的提权子进程（2026-12-27 用户实报白等）。
        from game_auto.ui.bridge_views.gacha import GachaView

        toasts: list[str] = []
        stub = object.__new__(GachaView)
        stub._request_toast = lambda msg, _color: toasts.append(msg)
        GachaView.startAzurGachaCapture(stub)
        check("蓝原提权采集槽位立即拒绝并指向 OCR/悠悠",
              len(toasts) == 1 and "OCR" in toasts[0] and "悠悠" in toasts[0], toasts)
        check("拒绝时不创建采集 job", getattr(stub, "_azur_job", None) is None)
    finally:
        catalog_mod.get_catalog = old_get


def main():
    test_nte_import()
    test_hub_payload()
    test_record_tags()
    test_hoyo_cache()
    test_hoyo_sync_probe()
    test_hoyo_cache_shared_read()
    test_hoyo_rate_limit_retry()
    test_wuwa_log()
    test_endfield_log()
    test_catalog()
    test_qml_load()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {', '.join(FAILURES)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
