# -*- coding: utf-8 -*-
"""异环「游戏名片」数据中心：快照构建 + raw 瘦身 + QML 分区面板回归（2026-12-12）。

背景：塔吉多 H5 游戏名片（roleHome + 6 个详情端点）一次返回猎人/鉴定/大亨等级、
角色练度、城市探索、成就、房产、载具、抽卡，旧页面只取了 5 个便笺数值。本次新增
clients/nte_data.build_nte_snapshot() 把原始响应整理成 QML 直接渲染的快照，塔吉多页
加「异环角色数据」卡 + NteProfilePanel.qml 八分区渲染。

本套件锁三件事：
1. 快照构建：字段映射、排序、百分比夹取、角色→房产名字解析、降级（空/脏数据
   不抛异常、骨架完整）；**不锁文案/日志措辞**，只锁结构与数值语义。
2. slim_nte_raw：技能长描述/属性全表裁掉、体积显著缩小、面板要的字段保留。
   （异环术语按官方/社区口径：suit = 空幕、suit_level = 混频等级、awaken = 觉醒、
   likeability = 羁遇；rarity_label 展示等级是 S/A/B，键仍是 orange/purple/blue。）
3. QML：离屏真实实例化 TajiduoView（stub bridge），灌入快照切 8 个分区，要求
   无 QML 报错、每分区 implicitHeight > 0、控制台无绑定/引用错误、空态不崩。

跑法：.venv\\Scripts\\python.exe tests\\suite_nte_profile_20261212.py
（脚本自己设 QT_QPA_PLATFORM=offscreen，不弹窗、不联网）

⚠️ 桩数据一律假账号（250000000001 / 测试角色），不抄实机截图里的真实 UID/昵称。
"""

import json
import os
import re
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

# 本套件不建临时目录，因此不装 tests/sandbox_temp 垫片：install() 会探测 TEMP
# 是否可写，某些机器上 TEMP 是指向离线路径的重定向、mkstemp 会卡死（2026-12-12
# 本机实测），而这里没有任何 tempfile 目录 API 调用。以后加了临时目录用例再按
# docs/conventions/01-workflow.md 的约定接 install()。

from game_auto.clients.nte_data import (  # noqa: E402
    build_nte_snapshot,
    format_nte_profile_report,
    slim_nte_raw,
)

QML_DIR = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
FAILURES = []
NTE_SECTIONS = ("overview", "chars", "areas", "achieve", "estate", "vehicles", "gacha", "raw")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


# ── 桩数据（全部假值）──────────────────────────────────────────────
# roleHome 的汇总值故意与详情端点不一致，用来锁「详情优先、缺失回退」的口径。
ROLE_HOME = {
    "rolename": "测试角色",
    "lev": 42,
    "worldlevel": 3,
    "tycoonLevel": 4,
    "roleloginDays": 88,
    "charidCnt": 3,
    "servername": "测试服",
    "roleid": "250000000001",
    "userid": "900000000000",
    "avatar": "Fashion_Test",
    "dayvalue": 60,
    "staminaValue": "120",
    "staminaMaxValue": "240",
    "citystaminaValue": 30,
    "citystaminaMaxValue": 100,
    "achieveProgress": {"achievementCnt": 99, "total": 999},
    "areaProgress": [
        {"id": "a1", "name": "测试城区", "progress": 3, "total": 10},
        {"id": "a3", "name": "测试区三", "progress": 7, "total": 8},
    ],
    "realestate": {"ownCnt": 1, "total": 9, "showName": "回退主宅"},
    "vehicle": {"ownCnt": 0, "total": 9, "showName": "回退主车"},
    "characters": [
        {"id": "c1", "name": "测试甲", "alev": 60, "quality": "ITEM_QUALITY_ORANGE"},
    ],
}

CHARACTERS = [
    {
        "id": "c1",
        "name": "测试甲",
        "alev": "60",
        "quality": "ITEM_QUALITY_ORANGE",
        "elementType": "CHARACTER_ELEMENT_TYPE_COSMOS",
        "groupType": "CHARACTER_GROUP_TYPE_ALPHA",
        "awakenLev": "2",
        "likeabilitylev": "3",
        "slev": 4,
        "fork": {"name": "测试弧盘", "alev": "5", "quality": "ITEM_QUALITY_PURPLE"},
        "suit": {"name": "测试空幕", "core": [{"id": 1}, {"id": 2}], "pie": [{"id": 3}]},
        "properties": [
            {"id": "hpmax", "value": "12000"},
            {"id": "atk", "value": "850.5"},
            {"id": "def", "value": "300"},
            {"id": "crit", "value": "15%"},
            {"id": "unknownprop", "value": "x"},
        ],
        "skills": [{"name": "技能甲", "desc": "很长的技能描述" * 80}],
    },
    {
        "id": "c2",
        "name": "测试乙",
        "alev": 20,
        "quality": "ITEM_QUALITY_PURPLE",
        "elementType": "CHARACTER_ELEMENT_TYPE_NATURE",
        "groupType": "CHARACTER_GROUP_TYPE_BETA",
        "awakenLev": 0,
        "likeabilitylev": 0,
    },
    {
        "id": "c3",
        "name": "测试丙",
        "alev": 80,
        "quality": "ITEM_QUALITY_ORANGE",
        "elementType": "CHARACTER_ELEMENT_TYPE_COSMOS",
        "groupType": "CHARACTER_GROUP_TYPE_ALPHA",
        "awakenLev": 6,
        "likeabilitylev": 1,
    },
]

ACHIEVEMENTS = {
    "achievementCnt": 10,
    "total": 20,
    "goldUmdCnt": 2,
    "silverUmdCnt": 3,
    "bronzeUmdCnt": 0,
    "detail": [
        {"id": "cat1", "name": "章节成就", "progress": "5", "total": "10"},
        {"id": "cat-overflow", "name": "超界分类", "progress": 15, "total": 10},
        {"id": "cat-empty", "name": "空分类", "progress": 3, "total": 0},
    ],
}

AREAS = [
    {
        "id": "a1", "name": "测试城区", "progress": 5, "total": 10,
        "detail": [
            {"id": "d1", "name": "细节一", "progress": 2, "total": 4},
            {"id": "d2", "name": "无总量", "progress": 0, "total": 0},
        ],
    },
    {"id": "a2", "progress": "12", "total": "10"},
    {"id": "a3", "progress": 0},
]

REALESTATE = {
    "ownCnt": 2,
    "total": 3,
    "showName": "测试主宅",
    "showId": "est-main",
    "detail": [
        {"id": "e1", "name": "测试宅一", "own": True,
         "fdetail": [{"own": True}, {"own": False}, {"own": True}],
         "chars": "[\"c1\",\"c3\",\"c-ghost\"]"},
        {"id": "e2", "name": "测试宅二", "own": False,
         "fdetail": [{"own": True}], "chars": "[]"},
        {"id": "e3", "name": "测试宅三", "own": True,
         "fdetail": [], "chars": "not-json"},
    ],
}

VEHICLES = {
    "ownCnt": 1,
    "total": 2,
    "showName": "测试主车",
    "showId": "veh-main",
    "detail": [
        {"id": "v1", "name": "测试载具", "own": True,
         "base": [{"name": "速度", "value": "120"}],
         "advanced": [{"name": "加速", "value": "3", "max": "5"}]},
        {"id": "v2", "name": "测试载具乙", "own": False, "base": []},
    ],
}

GACHA = {
    "luckTitle": "测试欧皇",
    "gachaDetails": [
        {"tab": "限定卡池", "drawCount": 120, "rareCount": 3,
         "average": "40", "m": 90, "playerOver": "0.5"},
        {"tab": "常驻卡池", "drawCount": 80, "rareCount": 2,
         "average": "40", "m": 80, "playerOver": "1.0"},
        {"tab": "神秘卡池", "drawCount": 10, "rareCount": 0,
         "average": "", "m": 0, "playerOver": ""},
    ],
}

SIGN = {"date": "2026-12-12", "status": "success", "message": "测试签到成功"}
FETCHED_AT = 1797048000.0

SNAPSHOT_KEYS = {
    "profile", "metrics", "daily", "weekly_copies", "stale_note",
    "stamina", "city_stamina", "achievements",
    "areas", "characters", "realestate", "vehicles", "gacha", "sign",
    "generated_text", "fetched_at", "warnings", "raw",
}


def build_stub_snapshot(**kwargs):
    """本套件统一入口：假数据 + 固定抓取时间，避免各处重复堆参。"""
    params = dict(
        home=ROLE_HOME, characters=CHARACTERS, achievements=ACHIEVEMENTS,
        areas=AREAS, realestate=REALESTATE, vehicles=VEHICLES, gacha=GACHA,
        sign=SIGN, fetched_at=FETCHED_AT, warnings=["characters 查询失败"],
    )
    params.update(kwargs)
    return build_nte_snapshot(**params)


def test_snapshot():
    print("[1] 快照构建")
    snap = build_stub_snapshot()

    prof = snap["profile"]
    check("profile 猎人/鉴定/大亨等级与活跃天数",
          prof["name"] == "测试角色" and prof["level"] == 42
          and prof["level_label"] == "猎人等级"
          and prof["world_level"] == 3 and prof["world_level_label"] == "鉴定等级"
          and prof["tycoon_level"] == 4 and prof["login_days"] == 88,
          str(prof))
    check("profile 角色 ID / 区服 / 头像资源拼 URL",
          prof["role_id"] == "250000000001" and prof["account_uid"] == "900000000000"
          and prof["server"] == "测试服" and prof["char_count"] == 3
          and prof["avatar_url"].endswith("/avatar/square/Fashion_Test.PNG"),
          str(prof))

    keys = [m["key"] for m in snap["metrics"]]
    check("指标卡顺序固定（每日活跃/体力/都市活力/周本在前）",
          keys[:4] == ["daily", "stamina", "city_stamina", "week_copies"], str(keys))
    check("指标卡覆盖角色/探索/成就/资产/抽卡/活跃天数（按 key 查，不锁条数）",
          {"daily", "stamina", "city_stamina", "week_copies", "achieve", "chars",
           "area", "estate", "vehicle", "gacha", "login_days"}.issubset(set(keys)),
          str(keys))
    metrics = {m["key"]: m for m in snap["metrics"]}
    check("每日活跃 60/100 → pct 60 + warn",
          metrics["daily"]["value"] == "60 / 100" and metrics["daily"]["pct"] == 60.0
          and metrics["daily"]["tone"] == "warn", str(metrics["daily"]))
    check("体力/都市活力未满时 tone=info 且 pct 正确",
          metrics["stamina"]["pct"] == 50.0 and metrics["stamina"]["tone"] == "info"
          and metrics["city_stamina"]["pct"] == 30.0, str(metrics["stamina"]))
    check("周本次数缺失时显示「待同步」而不是 0/3",
          metrics["week_copies"]["value"] == "待同步"
          and metrics["week_copies"]["pct"] == 0.0
          and metrics["week_copies"]["tone"] == "muted"
          and metrics["week_copies"]["hint"], str(metrics["week_copies"]))
    check("成就指标带奖章摘要（铜 0 不显示）",
          metrics["achieve"]["value"] == "10 / 20" and metrics["achieve"]["pct"] == 50.0
          and metrics["achieve"]["hint"] == "金 2 · 银 3", str(metrics["achieve"]))
    check("角色指标带稀有度与平均等级",
          metrics["chars"]["value"] == "3"
          and metrics["chars"]["hint"] == "S 2 · A 1 · 平均 Lv.53.3",
          str(metrics["chars"]))
    check("城市探索指标按分区求和（22 / 28）",
          metrics["area"]["value"] == "22 / 28" and metrics["area"]["pct"] == 78.6,
          str(metrics["area"]))
    check("房产/载具指标带展示名",
          metrics["estate"]["value"] == "2 / 3" and metrics["estate"]["pct"] == 66.7
          and metrics["estate"]["hint"] == "测试主宅"
          and metrics["vehicle"]["value"] == "1 / 2"
          and metrics["vehicle"]["hint"] == "测试主车",
          f"{metrics['estate']} / {metrics['vehicle']}")
    check("抽卡指标带合计与欧皇度",
          metrics["gacha"]["value"] == "210 抽"
          and metrics["gacha"]["hint"] == "金 5 · 测试欧皇", str(metrics["gacha"]))
    check("活跃天数指标走 muted 档",
          metrics["login_days"]["value"] == "88"
          and metrics["login_days"]["tone"] == "muted", str(metrics["login_days"]))

    check("daily/stamina/city_stamina 明细块",
          snap["daily"] == {"cur": 60, "total": 100, "pct": 60.0}
          and snap["stamina"]["full"] is False
          and snap["city_stamina"]["pct"] == 30.0, str(snap["stamina"]))

    ach = snap["achievements"]
    check("成就：计数/百分比/金银铜奖章",
          ach["count"] == 10 and ach["total"] == 20 and ach["pct"] == 50.0
          and [(m["key"], m["label"], m["count"]) for m in ach["medals"]]
          == [("gold", "金", 2), ("silver", "银", 3), ("bronze", "铜", 0)],
          str(ach["medals"]))
    check("成就分类：total<=0 丢弃、超界进度夹到 total",
          [(c["name"], c["cur"], c["total"], c["pct"]) for c in ach["categories"]]
          == [("章节成就", 5, 10, 50.0), ("超界分类", 10, 10, 100.0)],
          str(ach["categories"]))

    areas = snap["areas"]
    check("城市探索：明细优先 + 回退 roleHome + 名字兜底 id",
          [(a["name"], a["cur"], a["total"], a["pct"]) for a in areas["items"]]
          == [("测试城区", 5, 10, 50.0), ("a2", 10, 10, 100.0), ("测试区三", 7, 8, 87.5)],
          str([(a["name"], a["cur"], a["total"]) for a in areas["items"]]))
    check("城市探索：分区小格只保留有 total 的项",
          [d["name"] for d in areas["items"][0]["details"]] == ["细节一"],
          str(areas["items"][0]["details"]))
    check("城市探索汇总 = 各分区之和",
          areas["cur"] == 22 and areas["total"] == 28 and areas["pct"] == 78.6,
          f"{areas['cur']}/{areas['total']}")
    check("地区图片走 /area/small/{id}.png",
          areas["items"][0]["image"].endswith("/area/small/a1.png"),
          areas["items"][0]["image"])

    chars = snap["characters"]
    check("角色按等级从高到低排序",
          [c["name"] for c in chars["items"]] == ["测试丙", "测试甲", "测试乙"],
          str([c["name"] for c in chars["items"]]))
    check("角色汇总：人数/均级/最高级",
          chars["count"] == 3 and chars["avg_level"] == 53.3 and chars["max_level"] == 80,
          f"{chars['count']} / {chars['avg_level']} / {chars['max_level']}")
    check("角色稀有度分布（展示等级 S 在前 A 在后，键仍 orange/purple）",
          [(r["label"], r["count"]) for r in chars["rarity"]] == [("S", 2), ("A", 1)]
          and [r["key"] for r in chars["rarity"]] == ["orange", "purple"],
          str(chars["rarity"]))
    check("角色元素分布（多者在前）",
          [(e["label"], e["count"]) for e in chars["elements"]] == [("光", 2), ("灵", 1)],
          str(chars["elements"]))

    c1 = chars["items"][1]
    check("角色名片：觉醒/羁遇/弧盘/空幕（suit_level 即混频等级）",
          c1["awaken"] == 2 and c1["likeability"] == 3
          and c1["fork_name"] == "测试弧盘" and c1["fork_level"] == 5
          and c1["fork_rarity"] == "purple" and c1["fork_rarity_label"] == "A"
          and c1["suit_name"] == "测试空幕" and c1["suit_pieces"] == 3
          and c1["suit_level"] == 4, str(c1))
    check("主属性按展示顺序挑选（未知属性丢弃）",
          [(p["name"], p["value"]) for p in c1["main_props"]]
          == [("生命值", "12000"), ("攻击力", "850.5"),
              ("防御力", "300"), ("暴击率", "15%")],
          str(c1["main_props"]))
    check("角色资源 URL：列表头像走 tall、详情立绘单独给 detail_url",
          c1["avatar_url"].endswith("/character/tall/c1.PNG")
          and c1["tall_url"].endswith("/character/tall/c1.PNG")
          and c1["detail_url"].endswith("/character/detail/c1.png")
          and c1["element_icon"].endswith(
              "/character/element/CHARACTER_ELEMENT_TYPE_COSMOS.PNG")
          and c1["group_icon"].endswith(
              "/character/group/CHARACTER_GROUP_TYPE_ALPHA.PNG"),
          str([c1["avatar_url"], c1["detail_url"], c1["element_icon"]]))

    estate = snap["realestate"]
    check("房产：own/total/展示名",
          estate["own"] == 2 and estate["total"] == 3
          and estate["show_name"] == "测试主宅" and estate["show_id"] == "est-main",
          str({k: estate[k] for k in ("own", "total", "show_name", "show_id")}))
    check("房产排序：已拥有在前、家具多者在前",
          [i["name"] for i in estate["items"]] == ["测试宅一", "测试宅三", "测试宅二"],
          str([i["name"] for i in estate["items"]]))
    first = estate["items"][0]
    check("房产家具收集率",
          first["furniture_own"] == 2 and first["furniture_total"] == 3
          and first["furniture_pct"] == 66.7, str(first))
    check("房产 chars 字符串解析 + 角色名反查（未知 id 原样保留）",
          first["chars"] == ["c1", "c3", "c-ghost"]
          and first["char_names"] == ["测试甲", "测试丙", "c-ghost"],
          str(first["char_names"]))
    check("非法 chars JSON / 空数组降级为空列表",
          estate["items"][1]["chars"] == [] and estate["items"][1]["char_names"] == []
          and estate["items"][2]["chars"] == [], str(estate["items"][1:]))
    check("房产图片走 /realestate/detail/{id}.png",
          first["image"].endswith("/realestate/detail/e1.png"), first["image"])

    veh = snap["vehicles"]
    check("载具：own/total/展示名",
          veh["own"] == 1 and veh["total"] == 2 and veh["show_name"] == "测试主车",
          str({k: veh[k] for k in ("own", "total", "show_name")}))
    check("载具排序：已拥有在前",
          [i["name"] for i in veh["items"]] == ["测试载具", "测试载具乙"],
          str([i["name"] for i in veh["items"]]))
    v1 = veh["items"][0]
    check("载具基础/改装数值",
          v1["base"] == [{"name": "速度", "value": "120"}]
          and v1["advanced"] == [{"name": "加速", "value": "3", "max": "5"}], str(v1))
    check("载具图片沿用官方 verhicle 拼写",
          v1["image"].endswith("/verhicle/wide/v1.png"), v1["image"])

    gacha = snap["gacha"]
    check("抽卡池：tab 映射显示名 / 未知池原样",
          [p["name"] for p in gacha["pools"]] == ["限定棋盘", "标准棋盘", "神秘卡池"],
          str([p["name"] for p in gacha["pools"]]))
    check("抽卡池：抽数/出金/平均/保底/欧皇度",
          gacha["pools"][0]["draws"] == 120 and gacha["pools"][0]["rares"] == 3
          and gacha["pools"][0]["average"] == "40"
          and gacha["pools"][0]["pity_cap"] == 90
          and gacha["pools"][0]["player_over"] == "0.5", str(gacha["pools"][0]))
    check("抽卡合计 = 各池之和 + 欧皇称号",
          gacha["total_draws"] == 210 and gacha["total_rares"] == 5
          and gacha["luck_title"] == "测试欧皇", str(gacha))

    check("周本次数块：缺失时 available=False / cur=0 / total=3",
          snap["weekly_copies"] == {"available": False, "cur": 0, "total": 3},
          str(snap["weekly_copies"]))
    check("官方 H5 脚注原样透出为 stale_note",
          snap["stale_note"] == "所有数据以当日 0 点读取值为准", str(snap["stale_note"]))
    check("本地签到状态并入快照",
          snap["sign"] == {"date": "2026-12-12", "status": "success",
                           "message": "测试签到成功"}, str(snap["sign"]))
    check("warnings 透传", snap["warnings"] == ["characters 查询失败"], str(snap["warnings"]))
    check("fetched_at 透传、时间串可读",
          snap["fetched_at"] == FETCHED_AT
          and re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$",
                       snap["generated_text"]) is not None, snap["generated_text"])
    raw = snap["raw"]
    check("快照自带瘦身 raw（角色不含技能/属性全表）",
          raw["roleHome"]["rolename"] == "测试角色"
          and raw["characters"][0]["id"] == "c1"
          and "skills" not in raw["characters"][0]
          and "properties" not in raw["characters"][0],
          str(sorted(raw["characters"][0].keys())))

    report = format_nte_profile_report(snap)
    check("摘要文本按角色/汇总/资产三行",
          isinstance(report, list) and len(report) == 3
          and "猎人 Lv.42" in report[0]
          and "成就 10/20" in report[1] and "探索 22/28" in report[1]
          and "房产 2/3" in report[2] and "抽卡 210 抽" in report[2], str(report))


def test_snapshot_degrade():
    print("[2] 快照降级（空/脏数据不抛异常，骨架完整）")
    empty = build_nte_snapshot({})
    check("空 {} 返回完整骨架", set(empty.keys()) == SNAPSHOT_KEYS,
          str(sorted(empty.keys())))
    check("空快照各分区块都是空值形态",
          empty["profile"]["name"] == "" and empty["characters"]["items"] == []
          and empty["areas"]["items"] == [] and empty["areas"]["cur"] == 0
          and empty["realestate"]["items"] == [] and empty["vehicles"]["items"] == []
          and empty["gacha"]["pools"] == [] and empty["warnings"] == []
          and empty["weekly_copies"] == {"available": False, "cur": 0, "total": 3}
          and {"daily", "week_copies", "login_days"}.issubset(
              {m["key"] for m in empty["metrics"]}),
          str({k: empty[k] for k in ("areas", "gacha")}))
    check("空快照指标全 0 且有文案可渲染",
          empty["metrics"][0]["value"] == "0 / 100"
          and all(isinstance(m.get("label"), str) and m["label"]
                  for m in empty["metrics"]), str(empty["metrics"][0]))

    junk = build_nte_snapshot(
        "not-a-dict",
        characters=["nope", 42, None, {"id": "c-x"}],
        achievements=123,
        areas=[None, 1, "x", {"id": "a-x"}],
        realestate={"detail": "nope", "ownCnt": "abc"},
        vehicles={"detail": [None, {"id": "v-x"}]},
        gacha={"gachaDetails": "nope"},
        sign=None,
        warnings=None,
    )
    check("顶层/分区字段类型错乱不崩且骨架完整", set(junk.keys()) == SNAPSHOT_KEYS)
    check("脏数据只保留可用条目、缺字段落默认值",
          [c["name"] for c in junk["characters"]["items"]] == ["c-x"]
          and [a["name"] for a in junk["areas"]["items"]] == ["a-x"]
          and junk["realestate"]["items"] == []
          and [v["name"] for v in junk["vehicles"]["items"]] == ["v-x"]
          and junk["gacha"]["pools"] == []
          and junk["sign"] == {"date": "", "status": "", "message": ""},
          str(junk["characters"]["items"]))
    check("脏 achievements 的分类列表降级为空",
          junk["achievements"]["categories"] == []
          and junk["achievements"]["count"] == 0, str(junk["achievements"]))

    bad_ach = build_nte_snapshot({}, achievements={"detail": [None, "x", {"progress": 1}]})
    check("成就分类非 dict 条目跳过、缺 total 丢弃",
          bad_ach["achievements"]["categories"] == [],
          str(bad_ach["achievements"]["categories"]))

    odd_gacha = build_nte_snapshot({}, gacha={"gachaDetails": [None, {"tab": "", "drawCount": "x"}]})
    check("抽卡脏条目：空 tab 落「未知卡池」、非法抽数落 0",
          [p["name"] for p in odd_gacha["gacha"]["pools"]] == ["未知卡池"]
          and odd_gacha["gacha"]["pools"][0]["draws"] == 0,
          str(odd_gacha["gacha"]["pools"]))

    fallback = build_nte_snapshot({"characters": [
        {"id": "ch1", "name": "回退角色", "alev": 30, "quality": "ITEM_QUALITY_PURPLE"}]})
    check("characters 明细缺失时回退 roleHome.characters",
          [c["name"] for c in fallback["characters"]["items"]] == ["回退角色"]
          and fallback["characters"]["count"] == 1,
          str(fallback["characters"]["items"]))

    home_only = build_nte_snapshot({
        "realestate": {"ownCnt": 2, "total": 5, "showName": "回退宅"},
        "vehicle": {"ownCnt": 3, "total": 6, "showName": "回退车"},
    })
    check("房产/载具汇总在详情缺失时回退 roleHome",
          home_only["realestate"]["own"] == 2 and home_only["realestate"]["show_name"] == "回退宅"
          and home_only["vehicles"]["own"] == 3
          and home_only["vehicles"]["show_name"] == "回退车",
          str(home_only["realestate"]))

    no_avatar = build_nte_snapshot({"avatar": "None", "rolename": None, "lev": "abc"})
    check("avatar=None 字面量不拼 URL、非法等级回落 0",
          no_avatar["profile"]["avatar_url"] == ""
          and no_avatar["profile"]["name"] == ""
          and no_avatar["profile"]["level"] == 0, str(no_avatar["profile"]))

    week_ok = build_nte_snapshot({"weekcopiesremainCnt": "2"})
    check("周本次数有值时不落「待同步」",
          week_ok["weekly_copies"] == {"available": True, "cur": 2, "total": 3}
          and {m["key"]: m for m in week_ok["metrics"]}["week_copies"]["value"] == "2 / 3"
          and {m["key"]: m for m in week_ok["metrics"]}["week_copies"]["tone"] == "info"
          and {m["key"]: m for m in week_ok["metrics"]}["week_copies"]["pct"] == 66.7,
          str(week_ok["weekly_copies"]))

    over = build_nte_snapshot({"dayvalue": 150})
    check("百分比夹到 100（cur > total）",
          over["daily"]["pct"] == 100.0 and over["daily"]["cur"] == 150,
          str(over["daily"]))

    odd = build_nte_snapshot({}, characters=[
        {"id": "cx", "alev": 5, "quality": "ITEM_QUALITY_GOLD",
         "elementType": "CHARACTER_ELEMENT_TYPE_NEW", "properties": "nope"}])
    item = odd["characters"]["items"][0]
    check("未识别元素只脱前缀、未识别品质落 muted",
          item["element_label"] == "NEW" and item["rarity"] == "muted"
          and item["rarity_label"] == "" and item["name"] == "cx"
          and item["main_props"] == [], str(item))

    empty_report = format_nte_profile_report({})
    check("空快照摘要不崩、不写 None",
          isinstance(empty_report, list) and len(empty_report) == 2
          and all(isinstance(line, str) and "None" not in line for line in empty_report),
          str(empty_report))


def test_slim_raw():
    print("[3] raw 瘦身")
    long_desc = "很长的技能描述" * 120
    raw_chars = []
    for i in range(3):
        raw_chars.append({
            "id": f"c{i}", "name": f"测试角色{i}", "alev": 50 + i,
            "quality": "ITEM_QUALITY_ORANGE",
            "elementType": "CHARACTER_ELEMENT_TYPE_COSMOS",
            "groupType": "CHARACTER_GROUP_TYPE_ALPHA",
            "awakenLev": 3, "likeabilitylev": 2,
            "fork": {"name": "测试弧盘", "alev": 4, "quality": "ITEM_QUALITY_PURPLE",
                     "description": long_desc},
            "suit": {"name": "测试空幕", "core": [{"id": 1}, {"id": 2}],
                     "pie": [{"id": 3}], "desc": long_desc},
            "skills": [{"name": f"技能{i}", "desc": long_desc,
                        "descLevelParams": {"1": long_desc}}],
            "properties": [{"id": f"p{n}", "value": long_desc} for n in range(20)],
        })
    # roleHome 是原样透传的汇总（真实响应里只嵌少量角色字段），不能拿整包
    # characters 塞进去比体积，否则 slim 反而被它撑大。
    raw_home = {"rolename": "测试角色", "lev": 42}
    slim = slim_nte_raw(home=raw_home, characters=raw_chars,
                        achievements=ACHIEVEMENTS, areas=AREAS,
                        realestate=REALESTATE, vehicles=VEHICLES)

    check("slim 只输出 6 个分区键",
          set(slim.keys()) == {"roleHome", "characters", "achieveProgress",
                               "areaProgress", "realestate", "vehicles"},
          str(sorted(slim.keys())))
    check("roleHome 原样保留、其他分区透传",
          slim["roleHome"]["rolename"] == "测试角色"
          and slim["areaProgress"] == AREAS
          and slim["realestate"] == REALESTATE, str(slim["roleHome"].keys()))
    entry = slim["characters"][0]
    check("角色保留面板字段（id/名字/等级/品质/元素/分组/觉醒/好感）",
          entry["id"] == "c0" and entry["name"] == "测试角色0" and entry["alev"] == 50
          and entry["quality"] == "ITEM_QUALITY_ORANGE"
          and entry["elementType"] == "CHARACTER_ELEMENT_TYPE_COSMOS"
          and entry["groupType"] == "CHARACTER_GROUP_TYPE_ALPHA"
          and entry["awakenLev"] == 3 and entry["likeabilitylev"] == 2, str(entry))
    check("技能长描述 / 属性全表 / 套装说明裁掉",
          "skills" not in entry and "properties" not in entry
          and "description" not in entry["fork"]
          and "desc" not in entry["suit"], str(sorted(entry.keys())))
    check("弧盘只留 name/alev/quality，空幕只留 name/pieces",
          entry["fork"] == {"name": "测试弧盘", "alev": 4, "quality": "ITEM_QUALITY_PURPLE"}
          and entry["suit"] == {"name": "测试空幕", "pieces": 3}, str(entry["suit"]))
    slim_size = len(json.dumps(slim, ensure_ascii=False))
    raw_size = len(json.dumps(raw_chars, ensure_ascii=False))
    check("瘦身至少缩小到 1/3 以下", slim_size * 3 < raw_size,
          f"raw={raw_size} slim={slim_size}")

    junk = slim_nte_raw(home="x", characters="y", achievements=1, areas=2,
                        realestate=3, vehicles=4)
    check("非法入参降级成空分区不抛异常",
          junk["roleHome"] == {} and junk["characters"] == []
          and junk["areaProgress"] == [] and junk["achieveProgress"] == {}
          and junk["realestate"] == {} and junk["vehicles"] == {}, str(junk))


# ── QML 离屏实例化 ────────────────────────────────────────────────
STUB_CALLS = []
BAD_QML_TOKENS = ("Unable to assign", "ReferenceError", "TypeError",
                  "is not defined", "Cannot assign", "Non-existent",
                  "Cannot read property", "Binding loop")


def build_qml_env():
    from PySide6.QtCore import QObject, Property, Signal, Slot, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickView
    from pyhuskarui.husapp import HusApp
    import pyhuskarui.qml_rc  # noqa: F401  编译资源必须在 HusApp 之前导入
    import pyhuskarui.resources_rc  # noqa: F401
    import pyhuskarui.shaders_rc  # noqa: F401
    from PySide6.QtCore import QUrl

    messages = []

    class StubBridge(QObject):
        credentialsChanged = Signal(str)
        tajiduoDailyChanged = Signal(str)
        nteProfileChanged = Signal(str)

        def __init__(self):
            super().__init__()
            self._running = False

        @Property(bool, constant=False)
        def isRunning(self):
            return self._running

        @Slot()
        def loadCredentials(self):
            STUB_CALLS.append("loadCredentials")

        @Slot(str, str, str)
        def saveCredential(self, category, key, value):
            STUB_CALLS.append(f"saveCredential:{category}.{key}")

        @Slot(str, str, bool)
        def saveCredentialBool(self, category, key, value):
            STUB_CALLS.append(f"saveCredentialBool:{category}.{key}")

        @Slot(str)
        def sendTajiduoSmsCode(self, phone):
            STUB_CALLS.append("sendTajiduoSmsCode")

        @Slot(str, str)
        def runTajiduoSmsLogin(self, phone, code):
            STUB_CALLS.append("runTajiduoSmsLogin")

        @Slot(str, str)
        def runTajiduoPasswordLogin(self, phone, password):
            STUB_CALLS.append("runTajiduoPasswordLogin")

        @Slot()
        def runTajiduoSign(self):
            STUB_CALLS.append("runTajiduoSign")

        @Slot()
        def queryTajiduoDaily(self):
            STUB_CALLS.append("queryTajiduoDaily")

        @Slot()
        def queryNteProfile(self):
            STUB_CALLS.append("queryNteProfile")

        @Slot()
        def loadNteProfileCache(self):
            STUB_CALLS.append("loadNteProfileCache")

    qInstallMessageHandler(lambda mode, ctx, msg: messages.append(msg))
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    view = QQuickView()
    HusApp.initialize(view.engine())
    view.engine().addImportPath(str(QML_DIR))
    view.engine().addImportPath(str(QML_DIR / "components"))
    bridge = StubBridge()
    view.engine().rootContext().setContextProperty("bridge", bridge)
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setSource(QUrl.fromLocalFile(str(QML_DIR / "views" / "TajiduoView.qml")))
    return app, view, bridge, messages


def pump(app, ms=80):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.004)


def find_texts(root):
    """面板里的所有文本（含 Loader 加载出来的），用来断言空态/raw/失败提示。"""
    from PySide6.QtQuick import QQuickItem

    texts = []
    for item in [root] + root.findChildren(QQuickItem):
        try:
            value = item.property("text")
        except Exception:  # noqa: BLE001 - 个别 wrapper 没有 text 属性
            continue
        if isinstance(value, str) and value:
            texts.append(value)
    return texts


def test_qml():
    print("[4] QML：离屏实例化 + 8 分区切换")
    from PySide6.QtQml import QQmlContext, QQmlExpression
    from PySide6.QtQuick import QQuickItem

    app, view, bridge, messages = build_qml_env()
    view.setWidth(1180)
    view.setHeight(900)
    view.show()
    pump(app, 220)

    load_errors = [e.toString() for e in view.errors()]
    check("视图无编译错误", not load_errors, str(load_errors[:3]))
    root = view.rootObject()
    check("rootObject 已创建", root is not None)
    if root is None:
        return

    check("进入视图时拉了名片缓存",
          "loadNteProfileCache" in STUB_CALLS, str(STUB_CALLS[:6]))
    check("分区默认在总览", root.property("nteSection") == "overview",
          str(root.property("nteSection")))

    panel = root.findChild(QQuickItem, "nteProfilePanel")
    check("面板实例存在（objectName=nteProfilePanel）", panel is not None)
    if panel is None:
        return

    def call_pick(section):
        expr = QQmlExpression(QQmlContext(view.engine().rootContext()), root,
                              f"pickNteSection('{section}')")
        expr.evaluate()
        return not expr.hasError()

    snapshot = build_stub_snapshot()
    result = {
        "ok": True,
        "success": True,
        "message": "；".join(format_nte_profile_report(snapshot)),
        "warnings": [],
        "cached_at": FETCHED_AT,
        "data": {
            "role_id": snapshot["profile"]["role_id"],
            "role_name": snapshot["profile"]["name"],
            "server_name": snapshot["profile"]["server"],
            "snapshot": snapshot,
        },
    }
    root.setProperty("profileResult", result)
    pump(app, 260)

    check("灌入快照后 hasSnapshot=True", bool(root.property("hasSnapshot")),
          str(root.property("hasSnapshot")))
    # property var 取回来是 QJSValue（不是 Python dict），按 JS 对象接口读
    panel_snap = panel.property("snap")
    try:
        panel_name = panel_snap.property("profile").property("name").toString()
    except Exception:  # noqa: BLE001 - 取不到就是接线不对，下面 check 直接红
        panel_name = ""
    check("面板拿到的是快照本体（profile.name 对齐）",
          panel_name == "测试角色", repr(panel_snap)[:80])
    check("未切到 raw 分区时不做 JSON.stringify",
          not any("roleHome" in t for t in find_texts(root)), "raw 提前渲染了")

    STUB_CALLS.clear()
    heights = {}
    for section in NTE_SECTIONS:
        check(f"pickNteSection({section}) 可调用", call_pick(section))
        pump(app, 130)
        check(f"root.nteSection 切到 {section}",
              root.property("nteSection") == section, str(root.property("nteSection")))
        check(f"面板 section 跟随 {section}",
              panel.property("section") == section, str(panel.property("section")))
        heights[section] = panel.property("implicitHeight") or 0
        check(f"分区 {section} 高度 > 0", heights[section] > 0, str(heights[section]))

    check("分区切换不发网络请求",
          not any(str(c).startswith(("queryNteProfile", "queryTajiduoDaily"))
                  for c in STUB_CALLS), str(STUB_CALLS))
    check("总览把指标网格铺开（高度 > 60）", heights.get("overview", 0) > 60,
          f"overview={heights.get('overview')}")
    check("角色分区把列表铺开（3 行，高度 > 150）", heights.get("chars", 0) > 150,
          f"chars={heights.get('chars')}")
    check("探索/成就/房产/载具/抽卡分区都渲染出内容",
          all(heights.get(s, 0) > 0
              for s in ("areas", "achieve", "estate", "vehicles", "gacha")),
          str(heights))
    check("原始数据分区切到 raw 后才 stringify 出 JSON",
          any("roleHome" in t for t in find_texts(root)), "raw 没渲染")

    # 空态：清掉结果后不允许崩，也不允许残留旧数据
    root.setProperty("profileResult", {})
    pump(app, 140)
    call_pick("overview")
    pump(app, 140)
    check("清空结果后 hasSnapshot=False", not bool(root.property("hasSnapshot")))
    check("空态显示「暂无数据」提示",
          any("暂无" in t for t in find_texts(root)),
          str([t for t in find_texts(root) if "暂无" in t][:2]))
    check("空态面板高度仍 > 0", (panel.property("implicitHeight") or 0) > 0,
          str(panel.property("implicitHeight")))
    for section in NTE_SECTIONS:
        call_pick(section)
        pump(app, 70)
        check(f"空快照切 {section} 不崩且高度 > 0",
              (panel.property("implicitHeight") or 0) > 0
              and panel.property("section") == section,
              f"{section}={panel.property('implicitHeight')}")

    # 失败态：红色提示要显示后端 message，不能是 undefined
    call_pick("overview")
    root.setProperty("profileResult", {"ok": False, "success": False,
                                       "message": "测试失败：令牌过期", "data": None})
    pump(app, 160)
    check("失败态 hasSnapshot=False", not bool(root.property("hasSnapshot")))
    check("失败态显示后端 message",
          any("测试失败：令牌过期" in t for t in find_texts(root)),
          str([t for t in find_texts(root) if "测试失败" in t][:1]))

    bad = [m for m in messages if any(token in m for token in BAD_QML_TOKENS)]
    check("控制台无 QML 绑定/引用错误", not bad, str(bad[:4]))


def main():
    test_snapshot()
    test_snapshot_degrade()
    test_slim_raw()
    try:
        test_qml()
    except ImportError as exc:  # 没有 PySide6 的环境跳过 QML 段（纯逻辑段仍然有效）
        print(f"  SKIP QML 段（缺 PySide6/pyhuskarui）: {exc}")
    except Exception as exc:  # noqa: BLE001 - 离屏环境异常要记成失败，不能静默 PASS
        import traceback
        traceback.print_exc()
        print(f"  FAIL QML 段异常: {exc!r}")
        FAILURES.append("QML 段异常")

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项 -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)   # Qt 退出时线程/引擎清理会卡住，直接走
