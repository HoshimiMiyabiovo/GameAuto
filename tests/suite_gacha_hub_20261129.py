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
                "pool_id": "1", "card_pool_id": "1", "draw_index": draw, "pool_cnt": draw,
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
        check("暖暖 pearpal 模式", nikki.get("mode") == "pearpal", nikki.get("mode"))
        check("暖暖 5★", nikki.get("overview", {}).get("high_rarity_count") == 1, nikki.get("overview"))
        check("暖暖最近获得", nikki.get("recent") and "第 10 抽" in nikki["recent"][0].get("time_label", ""), nikki.get("recent"))


def test_hoyo_cache():
    print("[3] 米哈游 webCaches")
    from game_auto.gacha.sync import api_url_from_web_url, extract_hoyo_api_url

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

        failing = Catalog(cache_dir, fetchers={"hoyo": lambda: (_ for _ in ()).throw(RuntimeError("boom"))})
        restored = failing.load(force=True)
        check("失败回退旧缓存", restored["games"]["hk4e"]["by_id"].get("15301") is not None, restored)


def test_qml_load():
    print("[7] GachaView 离屏加载")
    from PySide6.QtCore import QUrl, qInstallMessageHandler
    from PySide6.QtQml import QQmlApplicationEngine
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
        engine.load(QUrl.fromLocalFile(str(qml_dir / "views" / "GachaView.qml")))
        roots = engine.rootObjects()
        check("有根对象", bool(roots), len(roots))
        end = time.time() + 3
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        errors = [
            m for m in messages
            if "GachaView.qml" in m or "ReferenceError" in m or "TypeError" in m or "Cannot assign" in m
        ]
        check("无 QML 错误", not errors, errors[:3])
    finally:
        catalog_mod.get_catalog = old_get


def main():
    test_nte_import()
    test_hub_payload()
    test_hoyo_cache()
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
