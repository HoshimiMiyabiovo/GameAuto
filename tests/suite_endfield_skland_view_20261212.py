# -*- coding: utf-8 -*-
"""终末地森空岛数据中心：快照构建 + QML 面板回归（2026-12-12）。

背景：card/detail 一次返回 detail 下 17 个块（便笺/体力/干员/帝江号/地区建设/
成就/赛季/签到），旧页面只展示了 5 个数，用户反馈"信息量太少还不好用"。本次把
这些块整理成 build_endfield_snapshot() 的快照，并新增 EndfieldSklandPanel.qml
分区渲染；8 个入口按钮在有快照时改为页内切分区（不再发网络请求）。

本套件锁两件事：
1. 快照构建：字段映射、排序、百分比、降级（空/脏数据不抛异常）、raw 瘦身；
   **不锁文案/日志措辞**，只锁结构与数值语义。
2. QML：离屏真实实例化 EndfieldCenterView（带 stub bridge），逐分区切一遍，
   要求无 QML 报错、面板高度随分区变化、没有快照时按钮回退到协议终端。

跑法：.venv\\Scripts\\python.exe tests\\suite_endfield_skland_view_20261212.py
（脚本自己设 QT_QPA_PLATFORM=offscreen，不弹窗、不联网）

⚠️ 桩数据一律假账号（250000000001 / 测试干员），不抄实机截图里的真实 UID/昵称。
"""

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as install_sandbox_temp  # noqa: E402

install_sandbox_temp()

from game_auto.clients.skendfield_data import (  # noqa: E402
    build_endfield_snapshot,
    slim_card_detail_raw,
)

QML_DIR = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


# ── 桩数据（全部假值）──────────────────────────────────────────────
CARD = {
    "detail": {
        "base": {
            "serverName": "测试服",
            "roleId": "250000000001",
            "name": "测试干员",
            "createTime": "1735689600",
            "lastLoginTime": "1735693200",
            "exp": 1234,
            "level": 45,
            "worldLevel": 5,
            "avatarUrl": "",
            "charNum": 3,
            "weaponNum": 4,
            "docNum": 5,
            "mainMission": {"id": "m1", "description": "第一章·测试"},
        },
        "dungeon": {"curStamina": "120", "maxStamina": "240", "maxTs": "1797040000"},
        "dailyMission": {"dailyActivation": 80, "maxDailyActivation": 100},
        "weeklyMission": {"score": 6, "total": 10},
        "bpSystem": {"curLevel": 12, "maxLevel": 60},
        "credit": {"count": 255, "total": 300, "hasToday": False, "nextRefreshTs": "1797105600"},
        "currentTs": "1797038800",
        "chars": [
            {
                "id": "c-low", "level": 20, "evolvePhase": 1, "potentialLevel": 0,
                "ownTs": "1735690000",
                "charData": {"name": "测试四星", "rarity": {"value": "4", "key": "rarity_4"},
                             "profession": {"value": "术师"}, "property": {"value": "火焰"}},
                "weapon": {"level": 20, "weaponData": {"name": "测试剑", "rarity": {"value": "4"}}},
            },
            {
                "id": "c-top", "level": 90, "evolvePhase": 4, "potentialLevel": 3,
                "ownTs": "1735690100",
                "charData": {"name": "测试六星", "rarity": {"value": "6", "key": "rarity_6"},
                             "profession": {"value": "突击"}, "property": {"value": "寒冷"}},
                "weapon": {"level": 90, "weaponData": {"name": "测试巨剑", "rarity": {"value": "6"}}},
                # 帝江号舱室只给 charId，名字靠这些节点 id 反查（见 _resolve_space_char_names）
                "talent": {"attrNodes": ["chr_0001_test_3"],
                           "latestSpaceshipSkillNodes": ["spaceship_skill_chr_0001_test_2_2"]},
            },
            {
                "id": "c-mid", "level": 55, "evolvePhase": 2, "potentialLevel": 1,
                "ownTs": "1735690200",
                "charData": {"name": "测试五星", "rarity": {"value": "5", "key": "rarity_5"},
                             "profession": {"value": "辅助"}, "property": {"value": "雷电"}},
                "weapon": {"level": 55, "weaponData": {"name": "测试杖", "rarity": {"value": "5"}}},
            },
        ],
        "achieve": {
            "count": 12,
            "achieveMedals": [
                {"obtainTs": "1735691000", "isPlated": False, "level": 1,
                 "achievementData": {"name": "测试奖章甲", "cateName": "章节奖章"}},
                {"obtainTs": "1735692000", "isPlated": True, "level": 1,
                 "achievementData": {"name": "测试奖章乙", "cateName": "技艺奖章"}},
                {"obtainTs": "1735693000", "isPlated": False, "level": 1,
                 "achievementData": {"name": "测试奖章丙", "cateName": "技艺奖章"}},
            ],
        },
        "spaceShip": {
            "rooms": [
                {"type": 2, "level": 3, "chars": [
                    {"charId": "chr_0001_test", "avatarUrl": ""},     # 能反查到名字
                    {"charId": "chr_9999_ghost", "avatarUrl": ""},    # 认不出来的要显示"未知干员"
                    {"charId": "chr_0001_tes", "avatarUrl": ""},      # 前缀相似但不是一个干员，不许误认
                ]},
                {"type": 0, "level": 5, "chars": []},
            ],
        },
        "domain": [
            {
                "domainId": "domain_1",
                "name": "测试地区",
                "level": 5,
                "settlements": [
                    {"name": "据点甲", "level": 4, "remainMoney": "500000",
                     "moneyMax": "2000000", "isFinalMaxLevel": True},
                ],
                "levels": [
                    {"levelId": "m1", "name": "地图甲",
                     "trchestCount": {"count": 2, "total": 10},
                     "puzzleCount": {"count": 1, "total": 5},
                     "blackboxCount": {"count": 3, "total": 3},
                     "trstarCount": {"count": 0, "total": 0}},
                    {"levelId": "m2", "name": "地图乙",
                     "trchestCount": {"count": 4, "total": 10},
                     "puzzleCount": {"count": 4, "total": 5},
                     "blackboxCount": {"count": 0, "total": 0},
                     "trstarCount": {"count": 0, "total": 0}},
                ],
            },
        ],
        "warEchoes": {
            "seasons": [
                {"name": "测试赛季", "stars": 6, "endTs": "1797393600",
                 "weeks": [{"name": "第1周", "stars": 2,
                            "dungeonGroups": [{"name": "关卡甲"}, {"name": "关卡乙"}]}]},
            ],
        },
        "indieHard": {
            "indieHardGroups": [
                {"name": "测试挑战", "activityName": "活动甲", "isInActivity": True,
                 "activityEndTs": "1797969600",
                 "dungeonGroups": [{"dungeons": [{"isPass": True}, {"isPass": False}]}]},
            ],
        },
    },
}

ATTENDANCE = {
    "code": 0,
    "data": {
        "currentTs": "1797038803",
        "hasToday": True,
        "calendar": [
            {"awardId": "a1", "done": True, "available": False},
            {"awardId": "a2", "done": True, "available": False},
            {"awardId": "a3", "done": False, "available": False},
        ],
        "resourceInfoMap": {
            "a1": {"name": "测试道具", "count": 2},
            "a2": {"name": "测试货币", "count": 80},
        },
    },
}


def test_snapshot():
    print("[1] 快照构建")
    snap = build_endfield_snapshot(CARD, attendance=ATTENDANCE,
                                   sign={"date": "2026-12-12", "status": "success"})

    check("profile 取到昵称/等级/世界等级",
          snap["profile"]["name"] == "测试干员"
          and snap["profile"]["level"] == 45
          and snap["profile"]["world_level"] == 5,
          str(snap["profile"]))
    check("profile 含区服与创建时间文案",
          snap["profile"]["server"] == "测试服" and bool(snap["profile"]["created_text"]),
          str(snap["profile"]))

    keys = [m["key"] for m in snap["metrics"]]
    check("指标卡顺序：今日进度优先", keys[:2] == ["daily", "weekly"], str(keys))
    check("指标卡覆盖体力/电台/信用点/成就/干员/世界等级",
          all(k in keys for k in ("stamina", "battle_pass", "credit", "achieve", "chars", "world")),
          str(keys))
    daily_metric = snap["metrics"][0]
    check("每日活跃未完成时 tone=warn 且 pct=80",
          daily_metric["value"] == "80 / 100"
          and daily_metric["tone"] == "warn"
          and daily_metric["pct"] == 80.0, str(daily_metric))

    stamina = snap["stamina"]
    check("体力：非满且给回满倒计时",
          stamina["cur"] == 120 and stamina["total"] == 240
          and stamina["full"] is False and stamina["recover_text"] == "20分",
          str(stamina))

    chars = snap["chars"]
    check("干员按稀有度从高到低排序",
          [c["name"] for c in chars["items"]] == ["测试六星", "测试五星", "测试四星"],
          str([c["name"] for c in chars["items"]]))
    check("干员稀有度分布",
          [(r["label"], r["count"]) for r in chars["rarity"]] == [("6★", 1), ("5★", 1), ("4★", 1)],
          str(chars["rarity"]))
    check("干员平均等级与精英化人数",
          chars["avg_level"] == 55.0 and chars["max_evolve"] == 4 and chars["elite_num"] == 1,
          f"avg={chars['avg_level']} elite={chars['elite_num']}")

    ship = snap["spaceship"]
    check("帝江号舱室数与派驻人数",
          ship["room_count"] == 2 and ship["char_count"] == 3,
          str(ship))
    check("帝江号派驻干员名字由天赋/技能节点反查",
          ship["rooms"][0]["chars"][0] == "测试六星",
          str(ship["rooms"][0]["chars"]))
    check("认不出来的 charId 标未知而不是瞎猜",
          ship["rooms"][0]["chars"][1:] == ["未知干员", "未知干员"]
          and ship["unknown_ids"] == ["chr_9999_ghost", "chr_0001_tes"],
          str(ship["unknown_ids"]))
    check("空舱室保留占位（未派驻）",
          ship["rooms"][1]["char_count"] == 0 and ship["rooms"][1]["chars"] == [],
          str(ship["rooms"][1]))

    domain = snap["domains"][0]
    explore = {e["key"]: (e["cur"], e["total"]) for e in domain["explore"]}
    check("地区探索度按地图汇总（星标 total=0 不出条）",
          explore == {"trchestCount": (6, 20), "puzzleCount": (5, 10), "blackboxCount": (3, 3)},
          str(explore))
    settle = domain["settlements"][0]
    check("据点资金换算百分比",
          settle["money"] == 500000 and settle["money_pct"] == 25.0 and settle["max_level"] is True,
          str(settle))
    check("逐图进度只保留有 total 的项",
          [len(m["parts"]) for m in domain["maps"]] == [3, 2],
          str([[p["label"] for p in m["parts"]] for m in domain["maps"]]))

    achieve = snap["achieve"]
    check("成就计数/分类/最近获得排序",
          achieve["count"] == 12
          and [c["name"] for c in achieve["categories"]] == ["技艺奖章", "章节奖章"]
          and achieve["recent"][0]["name"] == "测试奖章丙"
          and achieve["plated"] == 1, str(achieve))

    season = snap["season"]
    check("赛季取当季/当周",
          season["seasons"][0]["name"] == "测试赛季"
          and season["seasons"][0]["week"] == "第1周"
          and season["seasons"][0]["stars"] == 6,
          str(season["seasons"]))
    check("独立硬核按 isPass 统计通关数",
          season["indie"][0]["passed"] == 1 and season["indie"][0]["total"] == 2,
          str(season["indie"]))

    att = snap["attendance"]
    check("签到：今日已签 + 前缀奖励推断",
          att["has_today"] is True and att["cycle_done"] == 2 and att["cycle_total"] == 3
          and att["latest_reward"] == "测试货币 ×80",
          str(att))
    check("签到：下一格奖励取不到就留空（不瞎猜）", att["next_reward"] == "", str(att))
    check("本地签到状态并入快照", snap["sign"]["status"] == "success", str(snap["sign"]))


def test_snapshot_degrade():
    print("[2] 快照降级（脏/空数据不抛异常）")
    empty = build_endfield_snapshot({})
    check("空 data 返回完整骨架", isinstance(empty, dict) and empty["metrics"] == []
          and empty["chars"]["items"] == [] and empty["domains"] == [], str(empty.keys()))
    junk = build_endfield_snapshot({"detail": {"base": "not-a-dict", "chars": "nope",
                                               "domain": [None, 1, {}], "achieve": []}})
    check("字段类型错乱也不崩", junk["profile"]["name"] == "" and junk["domains"] == [])
    no_att = build_endfield_snapshot(CARD)
    check("未拉签到日历时不报 ok", no_att["attendance"]["ok"] is False
          and no_att["attendance"]["marks"] == [], str(no_att["attendance"]))


def test_slim_raw():
    print("[3] raw 瘦身")
    raw = {"detail": {"chars": [{"charData": {
        "name": "测试六星",
        "skills": [{"name": "技能甲", "desc": "很长的技能描述" * 50,
                    "descLevelParams": {"1": {"params": {"atk": "1"}}}}],
        "abilityTalents": [{"name": "天赋甲", "desc": "很长的天赋描述" * 50}],
    }, "weapon": {"weaponData": {"name": "测试巨剑", "description": "很长的武器介绍" * 50}}}]}}
    slim = slim_card_detail_raw(raw)
    entry = slim["detail"]["chars"][0]
    skill = entry["charData"]["skills"][0]
    check("技能保留名字、裁掉长描述与等级参数",
          skill.get("name") == "技能甲" and "desc" not in skill and "descLevelParams" not in skill,
          str(skill.keys()))
    check("武器保留名字、裁掉介绍",
          entry["weapon"]["weaponData"].get("name") == "测试巨剑"
          and "description" not in entry["weapon"]["weaponData"])
    check("瘦身显著缩小体积",
          len(json.dumps(slim, ensure_ascii=False)) * 3 < len(json.dumps(raw, ensure_ascii=False)),
          f"{len(json.dumps(slim))} vs {len(json.dumps(raw))}")
    check("非预期结构原样返回", slim_card_detail_raw({"a": 1}) == {"a": 1})


# ── QML 离屏实例化 ────────────────────────────────────────────────
STUB_CALLS = []


def build_qml_env():
    from PySide6.QtCore import QObject, Property, Signal, Slot, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickView
    from pyhuskarui.husapp import HusApp
    import pyhuskarui.qml_rc  # noqa: F401  编译资源必须在 HusApp 之前导入
    import pyhuskarui.resources_rc  # noqa: F401
    import pyhuskarui.shaders_rc  # noqa: F401

    messages = []

    class StubBridge(QObject):
        credentialsChanged = Signal(str)
        endfieldQueryResultChanged = Signal(str)

        def __init__(self):
            super().__init__()
            self._running = False

        @Property(bool, constant=False)
        def isRunning(self):
            return self._running

        @Slot()
        def loadCredentials(self):
            STUB_CALLS.append("loadCredentials")

        @Slot()
        def loadEndfieldSklandCache(self):
            STUB_CALLS.append("loadEndfieldSklandCache")

        @Slot()
        def queryEndfieldSkland(self):
            STUB_CALLS.append("queryEndfieldSkland")

        @Slot(str, str, str)
        def saveCredential(self, category, key, value):
            STUB_CALLS.append(f"saveCredential:{category}.{key}")

        @Slot(str, str, bool)
        def saveCredentialBool(self, category, key, value):
            STUB_CALLS.append(f"saveCredentialBool:{category}.{key}")

        @Slot()
        def runSkendfieldSign(self):
            STUB_CALLS.append("runSkendfieldSign")

        @Slot()
        def openSklandLoginPage(self):
            STUB_CALLS.append("openSklandLoginPage")

        @Slot(str)
        def fetchSklandToken(self, browser):
            STUB_CALLS.append(f"fetchSklandToken:{browser}")

        @Slot(str)
        def queryEndfieldCenter(self, query_type):
            STUB_CALLS.append(f"queryEndfieldCenter:{query_type}")

    qInstallMessageHandler(lambda mode, ctx, msg: messages.append(msg))
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    view = QQuickView()
    HusApp.initialize(view.engine())
    view.engine().addImportPath(str(QML_DIR))
    view.engine().addImportPath(str(QML_DIR / "components"))
    bridge = StubBridge()
    view.engine().rootContext().setContextProperty("bridge", bridge)
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setSource(QUrl_from_file(QML_DIR / "views" / "EndfieldCenterView.qml"))
    return app, view, bridge, messages


def QUrl_from_file(path):
    from PySide6.QtCore import QUrl
    return QUrl.fromLocalFile(str(path))


def pump(app, ms=80):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.004)


def test_qml():
    print("[4] QML：离屏实例化 + 分区切换")
    # 不用 QMetaObject.invokeMethod：QML 的 JS 函数参数是 QVariant 语义，
    # PySide6 已不导出 QVariant；QQmlExpression 直接在 root 作用域求值更稳。
    from PySide6.QtQml import QQmlContext, QQmlExpression
    from PySide6.QtQuick import QQuickItem

    app, view, bridge, messages = build_qml_env()
    view.setWidth(1180)
    view.setHeight(900)
    view.show()
    pump(app, 200)

    load_errors = [e.toString() for e in view.errors()]
    check("视图无编译错误", not load_errors, str(load_errors[:3]))
    root = view.rootObject()
    check("rootObject 已创建", root is not None)
    if root is None:
        return

    snap = build_endfield_snapshot(CARD, attendance=ATTENDANCE,
                                   sign={"date": "2026-12-12", "status": "success"})
    result = {
        "query_type": "skland",
        "success": True,
        "message": "",
        "cached_at": 1797038800,
        "data": {
            "uid": "250000000001",
            "role_name": "测试干员",
            "server_name": "测试服",
            "daily": {"current": 80, "total": 100},
            "extras": {},
            "snapshot": snap,
            "raw_keys": ["base", "chars"],
            "raw": slim_card_detail_raw(CARD),
        },
    }
    root.setProperty("queryResult", result)
    pump(app, 200)

    check("hasSnapshot 识别成功", bool(root.property("hasSnapshot")))
    panel = root.findChild(QQuickItem, "efSklandPanel")
    check("面板实例存在（objectName=efSklandPanel）", panel is not None)
    if panel is None:
        return

    def call_pick_section(section, proto_type):
        expr = QQmlExpression(QQmlContext(view.engine().rootContext()), root,
                              f"pickSection('{section}', '{proto_type}')")
        expr.evaluate()
        return not expr.hasError()

    heights = {}
    for section in ("overview", "chars", "spaceship", "domain", "achieve", "season", "sign"):
        check(f"pickSection({section}) 可调用", call_pick_section(section, ""))
        pump(app, 90)
        heights[section] = panel.property("implicitHeight")
        check(f"分区 {section} 高度 > 0", (heights[section] or 0) > 0, str(heights[section]))

    check("有快照时切分区不发协议查询",
          not any(str(c).startswith("queryEndfieldCenter:") for c in STUB_CALLS),
          str(STUB_CALLS))
    # 3 名干员 = 3 行 40px + 汇总行 + 头部，明显高于单行空态/签到区
    check("干员分区把列表真正铺开（高度 > 3 行）",
          heights.get("chars", 0) > 180,
          f"chars={heights.get('chars')}")

    # 无快照时应回退到协议终端查询
    STUB_CALLS.clear()
    root.setProperty("queryResult", {})
    pump(app, 120)
    call_pick_section("chars", "search_chars")
    pump(app, 120)
    check("无快照时回退协议终端（search_chars）",
          "queryEndfieldCenter:search_chars" in STUB_CALLS, str(STUB_CALLS))
    check("无快照时切分区仍生效", root.property("efSection") == "chars",
          str(root.property("efSection")))

    bad = [m for m in messages
           if "Unable to assign" in m or "ReferenceError" in m or "is not defined" in m
           or "TypeError" in m or "Cannot assign" in m or "Non-existent" in m]
    check("控制台无 QML 绑定/引用错误", not bad, str(bad[:4]))


def main():
    test_snapshot()
    test_snapshot_degrade()
    test_slim_raw()
    try:
        test_qml()
    except ImportError as exc:  # 没有 PySide6 的环境跳过 QML 段（纯逻辑段仍然有效）
        print(f"  SKIP QML 段（缺 PySide6/pyhuskarui）: {exc}")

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
