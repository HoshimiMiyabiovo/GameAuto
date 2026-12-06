# -*- coding: utf-8 -*-
"""终末地「歪/中」按卡池档期判定回归（2026-12-06）。

背景：终末地此前完全不在歪/中判定表里（UP_JUDGE_SPECS 只有原神/星铁/
绝区零/鸣潮），出金明细一条徽章都不显示，池汇总也没有歪率。终末地又不
能用「常驻名单=歪」：特许寻访的 6★ 池 = 当期 UP + 常驻五人 + 前 3 期 UP，
歪出来的可能是前几期的 UP（如 08-11 晨星于此闪耀 池里的诀），只看常驻
名单会全漏。所以改成按导入记录里的真实卡池名（raw_json.pool_name）查
endfield_banners.json 档期表：≠当期 UP 就是歪，表里没有的池不判。

覆盖：
1. 档期表本身（14 期、池名/池号双键、每条带来源）；
2. judge_up_state 的正反样本（含复刻/辉光/常驻/武器池不判）；
3. mark_record_tags 跑一遍本机真实 11 金序列 → 6 歪 5 中、双黄只在同日同秒；
4. 保底上限 99→80（80 抽吃满=非酋，79 抽=非）；
5. pool_up_stats 的终末地口径（无「必中链」）与文案；
6. GachaView 池汇总行走 summary_text 绑定。

跑法：.venv\\Scripts\\python.exe tests\\suite_endfield_up_banner_20261206.py
"""

import json
import os
import sys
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


# 本机 2026-12-06 真库里的 11 个限定角色池 6★（时间升序、带真实卡池名）
_REAL_SEQUENCE = [
    ("2026-02-07 13:47:01", "余烬", 77, "轻飘飘的信使", "lost"),
    ("2026-02-16 01:08:37", "洁尔佩塔", 58, "轻飘飘的信使", "up"),
    ("2026-04-17 13:46:59", "庄方宜", 29, "春雷动，万物生", "up"),
    ("2026-07-16 11:33:10", "卡缪", 38, "临渊望北", "lost"),
    ("2026-07-16 11:35:02", "卡缪", 80, "临渊望北", "lost"),
    ("2026-07-18 09:20:45", "诀", 29, "临渊望北", "up"),
    ("2026-08-11 08:36:30", "诀", 11, "晨星于此闪耀", "lost"),
    ("2026-08-11 08:38:02", "诀", 79, "晨星于此闪耀", "lost"),
    ("2026-08-11 08:38:50", "梨诺", 41, "晨星于此闪耀", "up"),
    ("2026-10-15 19:49:55", "祀", 1, "万物更新", "up"),
    ("2026-10-15 19:49:55", "别礼", 1, "万物更新", "lost"),
]


def _rows():
    return [
        {
            "name": name,
            "time": time_text,
            "pity": pity,
            "pool_name": "限定角色池",
            "banner_name": banner,
            "item_type": "character",
            "up_state": "",
            "luck_tag": "",
            "twin": False,
        }
        for time_text, name, pity, banner, _expected in _REAL_SEQUENCE
    ]


def test_banner_table():
    print("[1] 档期表")
    from game_auto.gacha.luck_analysis import ENDFIELD_BANNER_FILE, endfield_banner_up

    check("档期表存在", ENDFIELD_BANNER_FILE.exists(), str(ENDFIELD_BANNER_FILE))
    data = json.loads(ENDFIELD_BANNER_FILE.read_text(encoding="utf-8"))
    banners = data.get("banners") or []
    check("14 期特许寻访", len(banners) == 14, len(banners))
    check("每条都有池名/池号/UP/来源",
          all(b.get("pool_name") and b.get("pool_id") and b.get("up") and b.get("source") for b in banners),
          [b for b in banners if not (b.get("pool_name") and b.get("pool_id") and b.get("up") and b.get("source"))])
    ids = [b["pool_id"] for b in banners]
    check("池号不重复", len(ids) == len(set(ids)), ids)
    mapping = endfield_banner_up()
    check("池名池号双键", len(mapping) == 28, len(mapping))
    check("池名命中", mapping.get("临渊望北") == "诀", mapping.get("临渊望北"))
    check("池号命中", mapping.get("special_1_4_2") == "梨诺", mapping.get("special_1_4_2"))
    check("复刻池不进表", "祖泉的新生" not in mapping, "祖泉的新生")
    check("辉光庆典不进表", "辉光庆典" not in mapping, "辉光庆典")


def test_judge():
    print("[2] 歪/中判定（正反样本）")
    from game_auto.gacha.luck_analysis import judge_up_state as judge

    check("常驻五人→歪", judge("endfield", "限定角色池", "character", "余烬", "轻飘飘的信使") == "lost")
    check("当期UP→中", judge("endfield", "限定角色池", "character", "洁尔佩塔", "轻飘飘的信使") == "up")
    check("前3期UP也会歪", judge("endfield", "限定角色池", "character", "诀", "晨星于此闪耀") == "lost")
    check("同池另一次UP算中", judge("endfield", "限定角色池", "character", "诀", "临渊望北") == "up")
    check("歪常驻(卡缪同期)", judge("endfield", "限定角色池", "character", "卡缪", "临渊望北") == "lost")
    check("双黄里的常驻判歪", judge("endfield", "限定角色池", "character", "别礼", "万物更新") == "lost")
    check("双黄里的UP判中", judge("endfield", "限定角色池", "character", "祀", "万物更新") == "up")
    check("按池号也能判", judge("endfield", "限定角色池", "character", "梨诺", "special_1_4_2") == "up")
    # 反向：不该出标签的地方必须留空，避免误标
    check("没卡池名不判", judge("endfield", "限定角色池", "character", "余烬") == "")
    check("未知卡池不判", judge("endfield", "限定角色池", "character", "余烬", "还没登记的池") == "")
    check("复刻池不判", judge("endfield", "复刻角色池", "character", "余烬", "祖泉的新生") == "")
    check("辉光庆典不判", judge("endfield", "辉光庆典", "character", "祀", "辉光庆典") == "")
    check("常驻池不判", judge("endfield", "常驻角色池", "character", "别礼", "基础寻访") == "")
    check("武器不判", judge("endfield", "限定角色池", "weapon", "余烬", "轻飘飘的信使") == "")
    # 其他游戏口径没被带偏
    check("原神口径不变", judge("hk4e", "角色活动祈愿", "角色", "琴") == "lost")
    check("鸣潮口径不变", judge("wuwa", "限定角色池", "角色", "维里奈") == "lost")
    check("异环仍不判", judge("nte", "限定棋盘", "character", "某角色") == "")


def test_mark_tags():
    print("[3] 逐条标签跑真实序列")
    from game_auto.gacha.luck_analysis import mark_record_tags

    rows = _rows()
    mark_record_tags(rows, "endfield", lambda _pool: 80)
    states = [row["up_state"] for row in rows]
    check("逐条歪/中与真值一致", states == [item[4] for item in _REAL_SEQUENCE], states)
    check("歪 6 / 中 5", states.count("lost") == 6 and states.count("up") == 5, states)
    tags = [row["luck_tag"] for row in rows]
    check("80 抽吃满=非酋", tags[4] == "非酋", tags)
    check("79 抽=非（旧 99 上限会错标偏非）", tags[7] == "非", tags)
    check("11 抽=欧皇", tags[6] == "欧皇", tags)
    check("58 抽=偏非", tags[1] == "偏非", tags)
    twins = [row["twin"] for row in rows]
    check("双黄只标同池同秒那对", twins == [False] * 9 + [True, True], twins)

    # 反向：没有 banner_name 的行（旧数据/其他来源）绝不能凭常驻名单瞎标
    legacy = _rows()
    for row in legacy:
        row["banner_name"] = ""
    mark_record_tags(legacy, "endfield", lambda _pool: 80)
    check("无卡池名一律留空", all(row["up_state"] == "" for row in legacy),
          [row["up_state"] for row in legacy])


def test_pity_cap():
    print("[4] 保底上限")
    from game_auto.gacha.hub import GACHA_GAME_DEFS, _pity_cap
    from game_auto.gacha.luck_analysis import luck_tag_for_pity

    check("终末地上限 80", GACHA_GAME_DEFS["endfield"]["pity_cap"] == 80,
          GACHA_GAME_DEFS["endfield"]["pity_cap"])
    check("角色池 _pity_cap=80", _pity_cap("endfield", "限定角色池") == 80)
    check("武器池 _pity_cap=80", _pity_cap("endfield", "限定武器池") == 80)
    check("80 抽=非酋", luck_tag_for_pity(80, 80) == "非酋", luck_tag_for_pity(80, 80))
    check("40 抽=偏欧", luck_tag_for_pity(40, 80) == "偏欧", luck_tag_for_pity(40, 80))
    check("旧 99 口径会错标", luck_tag_for_pity(80, 99) != luck_tag_for_pity(80, 80),
          (luck_tag_for_pity(80, 99), luck_tag_for_pity(80, 80)))


def test_pool_stats():
    print("[5] 池汇总口径与文案")
    from game_auto.gacha.luck_analysis import mark_record_tags, pool_up_stats

    rows = _rows()
    mark_record_tags(rows, "endfield", lambda _pool: 80)
    stats = pool_up_stats(rows, "endfield")["限定角色池"]
    check("总金 11", stats["total"] == 11, stats)
    check("歪 6 中 5", stats["lost"] == 6 and stats["up"] == 5, stats)
    check("歪率 54.5%", stats["off_rate_text"] == "54.5%", stats["off_rate_text"])
    check("终末地没有必中链", stats["guaranteed"] == 0 and stats["fifty_fifty_total"] == 11, stats)
    check("大保底口径文案", stats["state_text"] == "大保底 120 抽·不跨池", stats["state_text"])
    text = stats["summary_text"]
    check("汇总文案带歪率", "歪 6 · 中 5" in text and "54.5%" in text, text)
    check("终末地不写大保底必中", "大保底必中" not in text, text)

    # 米哈游口径不变（必中链、小保底/大保底文案都在）
    hoyo_rows = [
        {"pool_name": "角色活动祈愿", "up_state": "lost"},
        {"pool_name": "角色活动祈愿", "up_state": "up"},
    ]
    hoyo = pool_up_stats(hoyo_rows, "hk4e")["角色活动祈愿"]
    check("原神仍算必中", hoyo["guaranteed"] == 1 and hoyo["fifty_fifty_total"] == 1, hoyo)
    check("原神文案保留必中段", "大保底必中 1" in hoyo["summary_text"], hoyo["summary_text"])


def test_qml_binding():
    print("[6] GachaView 汇总行绑定")
    qml = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "views" / "GachaView.qml").read_text(
        encoding="utf-8"
    )
    check("汇总行优先用 summary_text", "stats.summary_text" in qml, "stats.summary_text")
    check("旧文案仍在（后端旧版本兜底）", "大保底必中" in qml, "大保底必中")


def main():
    test_banner_table()
    test_judge()
    test_mark_tags()
    test_pity_cap()
    test_pool_stats()
    test_qml_binding()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {', '.join(FAILURES)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
