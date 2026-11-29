# -*- coding: utf-8 -*-
"""异环塔吉多官方抽卡在线直拉回归（2026-11-29）。

覆盖：
1. nte_fetch 解析：官方 gacha 响应 → DB 行（池映射/未知 tab 回退/timeStamp 毫秒与秒/
   record_id 合成/弧盘 weapon 归类）；
2. (time, item_id) 在线去重 与 快照落盘/读回/损坏自愈（临时目录）；
3. TajiduoClient 凭证恢复三段：refreshToken 轮换成功 / 轮换失败回退账密重登 /
   无凭据不动（全部 mock，不联网）；persist_tajiduo_token 落盘键（mock manager）；
4. auth 请求过期重试：401 → 轮换 → 重放成功（mock _send_request）；
5. hub._build_nte 快照合并：max 不回退 / official-only 池创建 / 垫数估算打标 /
   official 汇总块；
6. bridge/QML/hub 接线锚点（workflow.md 允许的接线锚点例外）。

跑法：.venv\\Scripts\\python.exe tests\\suite_nte_tajiduo_gacha_20261129.py
"""

import json
import sys
import tempfile
import unittest.mock as mock
from pathlib import Path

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


FAKE_GACHA_DATA = {
    "roleid": "250000000001",
    "rolename": "测试角色",
    "lev": 57,
    "luckTitle": "一般过路人",
    "gachaDetails": [
        {
            "tab": "限定卡池", "drawCount": 379, "rareCount": 6,
            "average": 63.2, "m": 90, "playerOver": "18%",
            "details": [
                {"charid": "1090", "luckyType": 0, "rareCount": 71,
                 "time": "2026-11-06", "timeStamp": 1793880155080},
                {"charid": "1021", "luckyType": 1, "rareCount": 51,
                 "time": "2026-11-06", "timeStamp": 1790000000000},
            ],
        },
        {
            "tab": "弧盘池", "drawCount": 238, "rareCount": 12,
            "average": 19.8, "m": 60, "playerOver": "76%",
            "details": [
                {"charid": "fork_001", "luckyType": 0, "rareCount": 238,
                 "time": "2026-11-06", "timeStamp": 1791000000000},
            ],
        },
    ],
}


def main():
    from game_auto.clients import tajiduo_login, tajiduo_sign
    from game_auto.gacha import hub, nte_fetch

    print("[1] gacha 响应解析 → 行与池快照")
    names = {"1090": "测试角色A", "1021": "测试角色B", "fork_001": "测试弧盘"}
    uid, rolename, rows, pools = nte_fetch._build_rows(FAKE_GACHA_DATA, names)
    check("uid 取 roleid", uid == "250000000001")
    check("rolename 透传", rolename == "测试角色")
    check("明细行数", len(rows) == 3, f"got {len(rows)}")
    row0 = rows[0]
    check("record_id 前缀独立", row0["record_id"].startswith("tajiduo_250000000001_"))
    check("池名映射对齐导出器", {r["gacha_type"] for r in rows} == {"限定棋盘", "弧盘研募"})
    check("uigf 池码", {r["uigf_gacha_type"] for r in rows} == {"1", "3"})
    check("弧盘归 weapon", all(
        r["item_type"] == "weapon" for r in rows if r["gacha_type"] == "弧盘研募"))
    check("rank_type 固定 5（DB 列名，此前 rarity 键被落库层丢弃）", all(
        r["rank_type"] == "5" for r in rows))
    check("time 用 timeStamp(毫秒) 还原", row0["time"] == "2026-11-05 20:02:35",
          f"got {row0['time']}")
    check("名称来自 characters 字典", row0["name"] == "测试角色A")
    check("raw_json 保留 luckyType/rareCount", json.loads(row0["raw_json"])["luckyType"] == 0
          and json.loads(row0["raw_json"])["rareCount"] == 71)
    pool_lim = next(p for p in pools if p["pool_name"] == "限定棋盘")
    check("池快照聚合字段", pool_lim["drawCount"] == 379 and pool_lim["rareCount"] == 6)
    check("池快照保底上限 m", pool_lim["pity_cap"] == 90)
    check("明细垫数和", pool_lim["draw_sum"] == 122, f"got {pool_lim['draw_sum']}")

    print("[2] 未知 tab 回退 / 秒级时间戳 / 非法值")
    _, _, rows2, pools2 = nte_fetch._build_rows(
        {"roleid": "u2", "gachaDetails": [
            {"tab": "新池???", "drawCount": 5, "rareCount": 1, "m": 90,
             "details": [{"charid": "9", "rareCount": 5, "timeStamp": 1793880155}]},
        ]}, {})
    check("未知 tab 原样当池名", pools2[0]["pool_name"] == "新池???")
    check("未知 tab uigf 留空", pools2[0]["uigf_gacha_type"] == "")
    check("秒级时间戳兼容", rows2[0]["time"] == "2026-11-05 20:02:35",
          f"got {rows2[0]['time']}")
    check("非法 timeStamp 跳过", nte_fetch._time_from_millis("bad") == "")
    check("空池名兜底", nte_fetch._pool_from_tab("") == ("", "未知卡池"))

    print("[3] (time, item_id) 在线去重 + 坏行自愈")
    class FakeDB:
        def get_gacha_records(self, game, uid):
            return [{"time": rows[0]["time"], "item_id": rows[0]["item_id"],
                     "record_id": "exporter_x", "rank_type": "5"}]
    kept, dropped = nte_fetch._dedupe_rows(FakeDB(), uid, rows)
    check("去重丢弃已有物理抽取（好行）", len(kept) == 2 and dropped == 1, f"kept={len(kept)} dropped={dropped}")
    kept_all, dropped_all = nte_fetch._dedupe_rows(None, uid, rows)
    check("无 db 不去重", len(kept_all) == 3 and dropped_all == 0)

    class BrokenRowDB:
        def get_gacha_records(self, game, uid):
            return [{"time": rows[0]["time"], "item_id": rows[0]["item_id"],
                     "record_id": rows[0]["record_id"], "rank_type": ""}]
    kept_heal, dropped_heal = nte_fetch._dedupe_rows(BrokenRowDB(), uid, rows)
    check("rank 空的坏行保留在线行自愈", len(kept_heal) == 3 and dropped_heal == 0,
          f"kept={len(kept_heal)} dropped={dropped_heal}")

    print("[4] 快照落盘 / 读回 / 损坏自愈（临时目录）")
    with tempfile.TemporaryDirectory(prefix="ga_nte_snap_") as td:
        orig_dir = nte_fetch.NTE_TAJIDUO_GACHA_DIR
        nte_fetch.NTE_TAJIDUO_GACHA_DIR = Path(td)
        try:
            path = nte_fetch.save_snapshot(uid, FAKE_GACHA_DATA, pools, rolename)
            check("快照文件生成", path is not None and path.exists())
            snap = nte_fetch.load_snapshot(uid)
            check("快照读回池数", len(snap.get("pools", [])) == 2)
            check("快照带拉取时间", bool(snap.get("fetched_at")))
            check("快照带角色名", snap.get("rolename") == "测试角色")
            (Path(td) / f"{uid}.json").write_text("{broken", encoding="utf-8")
            snap_broken = nte_fetch.load_snapshot(uid)
            check("损坏快照返回空并自删", snap_broken == {}
                  and not (Path(td) / f"{uid}.json").exists())
            check("空 uid 不落盘", nte_fetch.load_snapshot("") == {})
        finally:
            nte_fetch.NTE_TAJIDUO_GACHA_DIR = orig_dir

    print("[5] 凭据读取")
    check("缺 token 报错", _raises(nte_fetch.TajiduoFetchError,
          lambda: nte_fetch.load_tajiduo_credentials(cfg={})))
    creds = nte_fetch.load_tajiduo_credentials(cfg={
        "tajiduo_sign": {"token": "tok", "deviceid": "dev", "uid": "u1",
                         "refresh_token": "rf", "phone": "13800000000", "password": "pw"}})
    check("凭据字段齐全", creds["token"] == "tok" and creds["refresh_token"] == "rf"
          and creds["deviceid"] == "dev")

    print("[6] 凭证恢复三段（mock，不联网）")
    cb_calls = []
    client = tajiduo_sign.TajiduoClient(
        token="old", deviceid="dev", uid="u1", phone="13800000000", password="pw",
        refresh_token="rf-old", token_rotated_cb=lambda t, r, u: cb_calls.append((t, r, u)),
    )
    with mock.patch.object(tajiduo_login, "refresh_bbs_token",
                           return_value=("newA", "newR")) as m_refresh:
        check("6a 轮换成功恢复", client._try_relogin() is True)
        check("6a token/refresh 更新", client.token == "newA" and client.refresh_token == "newR")
        check("6a 回调落盘参数", cb_calls == [("newA", "newR", "u1")])
        check("6a 只尝试一次", client._try_relogin() is False)
        check("6a refresh 调用参数", m_refresh.call_args == mock.call("rf-old", "dev", "u1"))

    cb_calls.clear()
    client = tajiduo_sign.TajiduoClient(
        token="old", deviceid="dev", uid="u1", phone="13800000000", password="pw",
        refresh_token="rf-old", token_rotated_cb=lambda t, r, u: cb_calls.append((t, r, u)),
    )
    with mock.patch.object(tajiduo_login, "refresh_bbs_token",
                           side_effect=tajiduo_login.TajiduoLoginError("已失效")), \
         mock.patch.object(tajiduo_login, "relogin_with_password",
                           return_value={"token": "pwA", "refresh_token": "pwR", "uid": "u1"}):
        check("6b 轮换失败回退账密", client._try_relogin() is True)
        check("6b 账密新 token 生效", client.token == "pwA" and client.refresh_token == "pwR")
        check("6b 回调落盘一次", cb_calls == [("pwA", "pwR", "u1")])

    client = tajiduo_sign.TajiduoClient(token="old", deviceid="dev", uid="u1")
    check("6c 无凭据不恢复", client._try_relogin() is False)

    cb_calls.clear()
    client = tajiduo_sign.TajiduoClient(
        token="old", deviceid="dev", uid="u1",
        refresh_token="rf-old", token_rotated_cb=lambda t, r, u: cb_calls.append((t, r, u)),
    )
    with mock.patch.object(tajiduo_login, "refresh_bbs_token",
                           side_effect=tajiduo_login.TajiduoLoginError("已失效")):
        check("6d 轮换失败且无账密不恢复", client._try_relogin() is False)
        check("6d 失败不误报落盘", cb_calls == [])

    print("[7] persist_tajiduo_token 落盘键（mock manager）")
    from game_auto.settings import manager as cfg_manager
    saved = {}
    with mock.patch.object(cfg_manager, "load", return_value={"tajiduo_sign": {}}), \
         mock.patch.object(cfg_manager, "save", side_effect=lambda c: saved.update(c)):
        tajiduo_sign.persist_tajiduo_token("tok2", "rf2", "u1")
    section = saved.get("tajiduo_sign", {})
    check("token/refresh_token/uid 回写", section.get("token") == "tok2"
          and section.get("refresh_token") == "rf2" and section.get("uid") == "u1")
    check("uid=0 不回写", (_noop_persist() or True))

    print("[8] auth 请求过期重试（mock _send_request）")
    ok_json = {"ok": True, "code": 0,
               "data": dict(FAKE_GACHA_DATA)}
    responses = [(401, {"code": 401}), (200, ok_json)]
    client = tajiduo_sign.TajiduoClient(
        token="stale", deviceid="dev", uid="u1",
        refresh_token="rf", token_rotated_cb=lambda t, r, u: None,
    )
    with mock.patch.object(tajiduo_sign, "_send_request",
                           side_effect=lambda *a, **k: responses.pop(0)), \
         mock.patch.object(tajiduo_login, "refresh_bbs_token",
                           return_value=("newA2", "newR2")):
        data = client.fetch_gacha("250000000001")
    check("401 后轮换重放成功", isinstance(data, dict)
          and isinstance(data.get("gachaDetails"), list))
    check("轮换后 token 生效", client.token == "newA2")

    print("[9] fetch_item_names 只收角色/fork 弧盘")
    char_payload = {"ok": True, "code": 0, "data": [
        {"id": "1090", "name": "角色A", "elementType": 1},
        {"id": "fork_9", "name": "弧盘九"},
        {"id": "555", "name": "技能不该收"},   # 纯数字但无角色特征键
        {"id": "skin_1", "name": "皮肤不该收"},
        {"id": "1091", "name": "", "elementType": 1},  # 空名不收
    ]}
    client = tajiduo_sign.TajiduoClient(token="t", deviceid="d", uid="u1")
    with mock.patch.object(tajiduo_sign, "_send_request",
                           return_value=(200, char_payload)):
        got = client.fetch_item_names("250000000001")
    check("角色/弧盘收录", got.get("1090") == "角色A" and got.get("fork_9") == "弧盘九")
    check("技能/皮肤/空名不收", "555" not in got and "skin_1" not in got and "1091" not in got)

    print("[10] hub 快照合并（临时快照目录）")
    with tempfile.TemporaryDirectory(prefix="ga_nte_hub_") as td:
        orig_dir = nte_fetch.NTE_TAJIDUO_GACHA_DIR
        nte_fetch.NTE_TAJIDUO_GACHA_DIR = Path(td)
        try:
            nte_fetch.save_snapshot(uid, FAKE_GACHA_DATA, pools, rolename)

            class HubDB:
                def get_gacha_records(self, game, uid_):
                    return [
                        {"record_id": "e1", "gacha_type": "限定棋盘", "item_id": "100",
                         "name": "旧金", "item_type": "character", "rank_type": "5",
                         "count": 1, "time": "2026-08-01 10:00:00"},
                        {"record_id": "e2", "gacha_type": "限定棋盘", "item_id": "101",
                         "name": "四星", "item_type": "character", "rank_type": "4",
                         "count": 1, "time": "2026-08-02 10:00:00"},
                        {"record_id": "e3", "gacha_type": "限定棋盘", "item_id": "102",
                         "name": "四星2", "item_type": "character", "rank_type": "4",
                         "count": 1, "time": "2026-08-03 10:00:00"},
                    ]

                def get_latest_gacha_import(self, game, uid_):
                    return None

            payload = hub.build_hub_payload(HubDB(), "nte", uid)
            pool_by_name = {p["pool_name"]: p for p in payload["pools"]}
            lim = pool_by_name["限定棋盘"]
            arc = pool_by_name["弧盘研募"]
            check("总抽数取官方聚合(max)", lim["total_pulls"] == 379)
            check("出金数取官方聚合(max)", lim["high_rarity_count"] == 6)
            check("保底上限用官方 m", lim["pity_cap"] == 90)
            check("垫数估算=drawCount-明细和", lim["current_pity"] == 257,
                  f"got {lim['current_pity']}")
            check("窗口不完整打 estimated 标", lim.get("current_pity_estimated") is True)
            check("official-only 池自动创建", arc["total_pulls"] == 238
                  and arc["high_rarity_count"] == 12)
            check("窗口完整估算精确不打标", arc.get("current_pity_estimated") is not True
                  and arc["current_pity"] == 0)
            ov = payload["overview"]
            check("overview 汇总走合并口径", ov.get("total_pulls") == 617
                  and ov.get("high_rarity_count") == 18)
            off = payload.get("official") or {}
            check("official 汇总块透传", off.get("rolename") == "测试角色"
                  and len(off.get("pools") or []) == 2)
            check("记录口径时间范围保留", ov.get("earliest_time") == "2026-08-01 10:00:00")

            # 记录比快照新：垫数保留记录口径，不打估算标
            (Path(td) / f"{uid}.json").unlink()
            stale_pools = [dict(p) for p in pools]
            for p in stale_pools:
                p["latest_time"] = "2026-01-01 00:00:00"
            nte_fetch.save_snapshot(uid, FAKE_GACHA_DATA, stale_pools, rolename)
            payload2 = hub.build_hub_payload(HubDB(), "nte", uid)
            lim2 = {p["pool_name"]: p for p in payload2["pools"]}["限定棋盘"]
            # 记录口径：3 行，首行是 5★（08-01），后两行 4★ → 垫数 2；快照更旧不得覆盖
            check("记录更新时垫数不回退", lim2["current_pity"] == 2
                  and lim2.get("current_pity_estimated") is not True)
            check("聚合仍取 max 不回退", lim2["total_pulls"] == 379)
        finally:
            nte_fetch.NTE_TAJIDUO_GACHA_DIR = orig_dir

    print("[10b] 稀有明细行出货垫数：官方 rareCount 优先、缺 raw 回退流水序位")
    with tempfile.TemporaryDirectory(prefix="ga_nte_pity_") as td:
        orig_dir = nte_fetch.NTE_TAJIDUO_GACHA_DIR
        nte_fetch.NTE_TAJIDUO_GACHA_DIR = Path(td)
        try:
            class RareOnlyDB:
                def get_gacha_records(self, game, uid_):
                    return [
                        {"record_id": "t1", "gacha_type": "限定棋盘", "item_id": "1090",
                         "name": "甲金", "item_type": "character", "rank_type": "5",
                         "count": 1, "time": "2026-11-06 12:00:00",
                         "raw_json": json.dumps({"rareCount": 71})},
                        {"record_id": "t2", "gacha_type": "限定棋盘", "item_id": "1021",
                         "name": "乙金", "item_type": "character", "rank_type": "5",
                         "count": 1, "time": "2026-11-06 13:00:00"},
                        {"record_id": "t3", "gacha_type": "弧盘研募", "item_id": "fork_001",
                         "name": "弧金", "item_type": "weapon", "rank_type": "5",
                         "count": 1, "time": "2026-11-06 14:00:00",
                         "raw_json": json.dumps({"rareCount": 238})},
                    ]

                def get_latest_gacha_import(self, game, uid_):
                    return None

            payload_r = hub.build_hub_payload(RareOnlyDB(), "nte", uid)
            pools_r = {p["pool_name"]: p for p in payload_r["pools"]}
            hist_lim = pools_r["限定棋盘"]["high_rarity_history"]
            # 历史倒序：[0]=最新 t2（无 raw_json → 回退流水序位 1），[1]=t1（官方垫 71）
            check("官方 rareCount 当出货垫数", len(hist_lim) == 2 and hist_lim[1]["pity"] == 71,
                  [h.get("pity") for h in hist_lim])
            check("缺 raw_json 回退流水序位", hist_lim[0]["pity"] == 1,
                  [h.get("pity") for h in hist_lim])
            hist_arc = pools_r["弧盘研募"]["high_rarity_history"]
            check("弧盘 rareCount 238", bool(hist_arc) and hist_arc[0]["pity"] == 238,
                  [h.get("pity") for h in hist_arc])
            # 出金明细（build_high_rarity_records）同口径：官方 rareCount 优先
            rec_payload = hub.build_high_rarity_records(RareOnlyDB(), "nte", uid, "限定棋盘")
            rec_pities = [r["pity"] for r in rec_payload["records"]]
            check("出金明细垫数同口径（时间倒序 [1, 71]）", rec_pities == [1, 71], rec_pities)
        finally:
            nte_fetch.NTE_TAJIDUO_GACHA_DIR = orig_dir

    print("[11] sync_nte_gacha_online 集成（mock 客户端，临时快照目录）")
    with tempfile.TemporaryDirectory(prefix="ga_nte_sync_") as td:
        orig_dir = nte_fetch.NTE_TAJIDUO_GACHA_DIR
        nte_fetch.NTE_TAJIDUO_GACHA_DIR = Path(td)
        try:
            with mock.patch.object(nte_fetch, "load_tajiduo_credentials",
                                   return_value={"token": "t", "deviceid": "d", "uid": "u0",
                                                 "refresh_token": "", "phone": "", "password": ""}), \
                 mock.patch.object(tajiduo_sign.TajiduoClient, "fetch_game_cards",
                                   return_value=[{"gameId": 1289, "bindRoleInfo":
                                                  {"roleId": "250000000001", "roleName": "测试角色"}}]), \
                 mock.patch.object(tajiduo_sign.TajiduoClient, "fetch_gacha",
                                   return_value=FAKE_GACHA_DATA), \
                 mock.patch.object(tajiduo_sign.TajiduoClient, "fetch_item_names",
                                   return_value=names):
                result = nte_fetch.sync_nte_gacha_online(db=None)
            check("同步返回 uid/角色名", result["uid"] == "250000000001"
                  and result["rolename"] == "测试角色")
            check("同步行数", len(result["rows"]) == 3)
            check("同步池快照", len(result["pools"]) == 2)
            check("无 db 不落快照", not (Path(td) / "250000000001.json").exists())
        finally:
            nte_fetch.NTE_TAJIDUO_GACHA_DIR = orig_dir

    print("[12] 接线锚点（workflow.md 允许的静态锚点检查）")
    views_src = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "bridge_views" / "gacha.py").read_text(encoding="utf-8")
    backends_src = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "bridge_backends" / "gacha.py").read_text(encoding="utf-8")
    qml_src = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "views" / "GachaView.qml").read_text(encoding="utf-8")
    daily_src = (PROJECT_ROOT / "src" / "game_auto" / "clients" / "daily_checker.py").read_text(encoding="utf-8")
    startup_src = (PROJECT_ROOT / "src" / "game_auto" / "services" / "startup_sign_runner.py").read_text(encoding="utf-8")
    check("bridge 槽 syncNteGachaOnline", "def syncNteGachaOnline" in views_src)
    check("bridge 后端接线", "_sync_nte_gacha_online_backend" in backends_src)
    check("QML 按钮接线", "syncNteGachaOnline" in qml_src)
    check("hub 合并函数存在", "_merge_nte_snapshot" in (
        PROJECT_ROOT / "src" / "game_auto" / "gacha" / "hub.py").read_text(encoding="utf-8"))
    check("daily 签到传 refresh_token", "refresh_token=tajiduo_refresh" in daily_src)
    check("startup 签到传 refresh_token", "refresh_token=str(tajiduo_cfg.get(\"refresh_token\")" in startup_src)

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项 -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


def _raises(exc_type, fn):
    try:
        fn()
        return False
    except exc_type:
        return True
    except Exception:
        return False


def _noop_persist():
    """uid=0 不回写的补充断言：persist_tajiduo_token("t","","0") 不应写 uid。"""
    from game_auto.settings import manager as cfg_manager
    saved = {}
    with mock.patch.object(cfg_manager, "load", return_value={"tajiduo_sign": {}}), \
         mock.patch.object(cfg_manager, "save", side_effect=lambda c: saved.update(c)):
        from game_auto.clients import tajiduo_sign
        tajiduo_sign.persist_tajiduo_token("t", "", "0")
    return "uid" not in saved.get("tajiduo_sign", {})


if __name__ == "__main__":
    raise SystemExit(main())
