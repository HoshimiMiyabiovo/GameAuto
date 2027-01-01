# -*- coding: utf-8 -*-
"""一条龙配置页收口回归（2026-12-21）。

背景：用户要求「一条龙配置统一放『一条龙配置』页，月商店配置也搬过去，
自动化主页只留开启/顺序/启动方式/运行选项」。

锁定：
1. FieldSpec 新增 group/default 与 app_config 伪文件读写（走 settings.manager.update_config）；
2. 各适配器的一条龙字段（group=onedragon）读取/写入：BetterGI 全量任务+完成操作、
   绝区零 OneDragon _group.yml app_list、崩铁 March7th 白名单开关、终末地 ok-ef 任务分组 → 列表成员、
   鸣潮 ok-ww module_mode.close_game、异环 ok-nte、无限暖暖 whimbox、蓝色星原 ok-ap、
   因缘精灵 ok-hna（DailyActivityTask + WelfareTask + module_mode.close_game）；
3. QML 离屏：StaminaConfigView 有「游戏一条龙配置 / 随日常自动执行」两页签，
   字段按分组标题渲染，周期流程卡在新页面渲染且切换开关能走通 bridge 保存槽；
   AutomationView 不再挂周期卡；
4. Main.qml 侧栏菜单改名「一条龙配置」；
5. 白银之城 ok-sp 适配器（2026-12-21 补）：module_mode.runtime_root 路径解析、
   14 个一条龙步骤开关（group=onedragon，缺键按 ok-sp 默认值回显）、历练分类/副本/难度/
   倍率/场次/预算/预留/队列/清空体力（group=stamina）、module_mode.close_game 缺省 False；
   2026-12-28 起历练字段读写 StaminaTask.json 中文键（难度仍在 OneDragonTask.json），
   写入时清理 OneDragonTask.json 残留的旧英文训练键。

全部用临时目录合成配置，不碰真实脚本配置/真实 app_config（app_config 写入用假 update_config 截获）。
跑法：.venv\\Scripts\\python.exe tests\\suite_onedragon_config_page_20261221.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from sandbox_temp import install  # noqa: E402

install()

from game_auto.services.stamina_configs.registry import ADAPTER_CLASSES  # noqa: E402
from game_auto.services.stamina_configs import base as stamina_base  # noqa: E402
from game_auto.services.stamina_configs.base import (  # noqa: E402
    APP_CONFIG_FILE,
    ConfigError,
    FieldSpec,
)
from game_auto.services.stamina_configs.bettergi import BetterGIConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.march7th import (  # noqa: E402
    March7thConfigAdapter,
    ONEDRAGON_TOGGLES as M7_TOGGLES,
)
from game_auto.services.stamina_configs.ok_ap import OkApConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.ok_ef import OkEfConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.ok_hna import OkHnaConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.ok_nte import OkNteConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.ok_sp import (  # noqa: E402
    OkSpConfigAdapter,
    ONEDRAGON_SWITCHES as OKSP_SWITCHES,
    TRAINING_CATEGORY_OPTIONS as OKSP_TRAINING_CATEGORY_OPTIONS,
)
from game_auto.services.stamina_configs.ok_ww import OkWwConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.whimbox import WhimboxConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.zzz_one_dragon import (  # noqa: E402
    ZzzOneDragonConfigAdapter,
)

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_json(path: Path, data) -> Path:
    return _write(path, json.dumps(data, ensure_ascii=False, indent=2))


def _fields_by_key(obj):
    return {f["key"]: f for f in obj["fields"]}


def _patch_backup(tmp: Path):
    stamina_base.CONFIG_BACKUP_DIR = tmp / "backups"


# ── [1] FieldSpec group / default ──────────────────────────────────────
def test_field_spec_group_default():
    print("[1] FieldSpec group / default")
    plain = FieldSpec("k", "标签", "bool", "f", ("a",))
    check("group 默认 stamina", plain.group == "stamina", plain.group)
    check("to_dict 带 group", plain.to_dict().get("group") == "stamina", plain.to_dict())
    marked = FieldSpec("k2", "标签2", "bool", APP_CONFIG_FILE, ("x",), group="onedragon", default=True)
    d = marked.to_dict()
    check("to_dict group=onedragon / file=伪文件",
          d.get("group") == "onedragon" and d.get("file") == APP_CONFIG_FILE, d)
    check("default 生效", marked.default is True)


# ── [2] BetterGI：全量一条龙任务 + 完成后操作 ───────────────────────────
def test_bettergi(tmp: Path):
    print("[2] BetterGI 一条龙任务全量 + CompletionAction")
    _patch_backup(tmp)
    path = _write_json(tmp / "bg" / "onedragon.json", {
        "TaskDefinitions": {
            "u-mail": "领取邮件", "u-domain": "自动秘境", "u-dog": "狗粮",
        },
        "TaskEnabledList": {"u-mail": True, "u-domain": False, "u-dog": True},
        "CompletionAction": "关闭游戏和软件",
        "DomainName": "荒坠的圣迹",
    })
    adapter = BetterGIConfigAdapter(app_config={}, files={"onedragon": path})
    adapter.running_reason = lambda: ""
    obj = adapter.read()
    by_key = _fields_by_key(obj)
    check("三个任务字段都生成（不再只有体力相关的 4 个）",
          all(k in by_key for k in ("task:u-mail", "task:u-domain", "task:u-dog")),
          sorted(by_key)[:8])
    check("任务字段归 onedragon 组",
          all(by_key[k]["group"] == "onedragon" for k in ("task:u-mail", "task:u-domain", "task:u-dog")))
    check("任务标签带中文任务名", "领取邮件" in by_key["task:u-mail"]["label"], by_key["task:u-mail"]["label"])
    check("完成操作也归 onedragon 组", by_key["completion_action"]["group"] == "onedragon")
    check("完成操作是 5 项下拉",
          set(by_key["completion_action"]["options"]) == {"无", "关闭游戏", "关闭软件", "关闭游戏和软件", "关机"},
          by_key["completion_action"]["options"])
    check("读值正确", obj["values"]["task:u-domain"] is False
          and obj["values"]["task:u-mail"] is True
          and obj["values"]["completion_action"] == "关闭游戏和软件", obj["values"])
    check("刷本字段仍在 stamina 组", by_key["domain_name"]["group"] == "stamina")

    adapter.write({"task:u-domain": True, "completion_action": "关闭游戏"})
    saved = json.loads(path.read_text(encoding="utf-8"))
    check("任务开关写入 TaskEnabledList",
          saved["TaskEnabledList"]["u-domain"] is True and saved["TaskEnabledList"]["u-mail"] is True)
    check("完成操作写入", saved["CompletionAction"] == "关闭游戏", saved["CompletionAction"])
    try:
        adapter.write({"completion_action": "不存在的动作"})
        check("非法完成操作被拒绝", False)
    except ConfigError:
        check("非法完成操作被拒绝", True)


# ── [3] 绝区零 OneDragon：_group.yml app_list 开关 ─────────────────────
ZZZ_CHARGE = """\
use_coupon: true # 卡券注释
plan_list:
- tab_name: 训练
  category_name: 实战模拟室
  mission_type_name: 基础材料
  mission_name: 调查专项
  level: 默认等级
  auto_battle_config: 全配队通用
  plan_times: 1
  card_num: '3'
  predefined_team_idx: 0
  notorious_hunt_buff_num: 1
"""

ZZZ_GROUP = """\
# 一条龙任务组注释
app_list:
- app_id: redemption_code
  enabled: true
- app_id: email
  enabled: true
- app_id: coffee
  enabled: false
"""


def test_zzz_group(tmp: Path):
    print("[3] 绝区零 OneDragon _group.yml 一条龙任务开关")
    _patch_backup(tmp)
    charge = _write(tmp / "zzz" / "charge_plan.yml", ZZZ_CHARGE)
    group = _write(tmp / "zzz" / "_group.yml", ZZZ_GROUP)
    adapter = ZzzOneDragonConfigAdapter(app_config={}, files={"charge": charge, "group": group})
    adapter.running_reason = lambda: ""
    obj = adapter.read()
    by_key = _fields_by_key(obj)
    key = "onedragon_app:"
    check("三个应用开关生成", all(key + a in by_key for a in ("redemption_code", "email", "coffee")))
    check("归 onedragon 组", by_key[key + "email"]["group"] == "onedragon")
    check("中文标签来自 OneDragon APP_NAME", by_key[key + "email"]["label"] == "一条龙「邮件」"
          and by_key[key + "coffee"]["label"] == "一条龙「咖啡店」",
          (by_key[key + "email"]["label"], by_key[key + "coffee"]["label"]))
    check("读值正确", obj["values"][key + "email"] is True and obj["values"][key + "coffee"] is False)

    adapter.write({key + "coffee": True, key + "email": False})
    text = group.read_text(encoding="utf-8")
    check("_group.yml 注释保留", "# 一条龙任务组注释" in text)
    check("开关已写入", "app_id: coffee\n  enabled: true" in text and "app_id: email\n  enabled: false" in text, text)
    check("未改的项保持", "app_id: redemption_code\n  enabled: true" in text)
    check("charge 文件未被改动", charge.read_text(encoding="utf-8") == ZZZ_CHARGE)


# ── [4] 崩铁 March7th：白名单 一条龙 开关 ─────────────────────────────
def test_march7th(tmp: Path):
    print("[4] 崩铁 March7th 一条龙任务开关白名单")
    _patch_backup(tmp)
    lines = ["# March7th 合成配置"]
    for key, _label in M7_TOGGLES:
        lines.append(f"{key}: true # {key}")
    lines += [
        "power_enable: true",
        "power_plan_keep: false",
        "instance_type: 侵蚀隧洞",
        "tp_before_instance: false",
        "instance_team_enable: true",
        "instance_team_number: '6'",
        "echo_of_war_enable: true",
        "echo_of_war_start_day_of_week: 1",
        "use_fuel: false",
        "use_reserved_trailblaze_power: false",
        "merge_immersifier: false",
        "merge_immersifier_limit: '8'",
    ]
    config = _write(tmp / "m7" / "config.yaml", "\n".join(lines) + "\n")
    adapter = March7thConfigAdapter(app_config={}, files={"config": config})
    adapter.running_reason = lambda: ""
    obj = adapter.read()
    by_key = _fields_by_key(obj)
    check("白名单开关全部生成", all(k in by_key for k, _ in M7_TOGGLES),
          [k for k, _ in M7_TOGGLES if k not in by_key][:3])
    check("归 onedragon 组", all(by_key[k]["group"] == "onedragon" for k, _ in M7_TOGGLES))
    check("读取值正确", obj["values"]["daily_enable"] is True and obj["values"]["currencywars_enable"] is True)
    adapter.write({"currencywars_enable": False})
    text = config.read_text(encoding="utf-8")
    check("写入且行内注释保留",
          "currencywars_enable: false # currencywars_enable" in text, text[:200])
    check("其它开关保持", "daily_enable: true # daily_enable" in text)


# ── [5] 终末地 ok-ef：DailyTask 分组成员 + Exit After Task ────────────
def test_ok_ef(tmp: Path):
    print("[5] 终末地 ok-ef 一条龙任务分组开关 + Exit After Task")
    _patch_backup(tmp)
    daily = _write_json(tmp / "ef" / "DailyTask.json", {
        "帝江号任务": ["送礼", "帝江号收菜"],
        "其他任务": ["收邮件", "地区建设"],
        "战斗任务": ["刷体力"],
        "奖励任务": ["日常奖励"],
        "农牧任务": ["农牧相关"],
        "Exit After Task": True,
    })
    battle = _write_json(tmp / "ef" / "DailyBattleTask.json", {
        "体力本": "枢纽区", "体力本奖励档位": "低阶", "消耗限时体力药": False,
        "体力刷完后继续刷取次数": 0, "指定的队伍编号": "不换队伍",
    })
    adapter = OkEfConfigAdapter(app_config={}, files={"daily": daily, "battle": battle})
    adapter.running_reason = lambda: ""
    obj = adapter.read()
    by_key = _fields_by_key(obj)
    check("Exit After Task 归 onedragon", by_key["exit_after_task"]["group"] == "onedragon")
    check("读 Exit After Task", obj["values"]["exit_after_task"] is True)
    k_on = "ef_task:其他任务:收邮件"
    k_off = "ef_task:其他任务:造装备"
    check("在列表的任务读 True", obj["values"][k_on] is True)
    check("不在列表的任务读 False", obj["values"][k_off] is False)
    check("刷体力独立字段仍在", "enable_stamina" in by_key and by_key["enable_stamina"]["group"] == "stamina")
    adapter.write({k_on: False, k_off: True, "exit_after_task": False})
    saved = json.loads(daily.read_text(encoding="utf-8"))
    check("列表成员移除", saved["其他任务"] == ["地区建设", "造装备"], saved["其他任务"])
    check("Exit After Task 写入", saved["Exit After Task"] is False)


# ── [6] 无限暖暖 whimbox：步骤开关（字符串 true/false）+ auto_close_game ─
def test_whimbox(tmp: Path):
    print("[6] 无限暖暖 whimbox 一条龙步骤开关")
    _patch_backup(tmp)
    config = _write_json(tmp / "nikki" / "config.json", {
        "OneDragonDefaultSteps": {
            "step_dig": {"value": "true", "description": "美鸭梨挖掘"},
            "step_energy_allocation": {"value": "false", "description": "体力分配与朝夕心愿"},
        },
        "OneDragon": {
            "auto_close_game": {"value": ["关闭游戏"], "description": "一条龙结束后关闭"},
            "energy_cost": {"value": "素材激化幻境", "description": "默认消耗体力的幻境"},
        },
    })
    adapter = WhimboxConfigAdapter(app_config={}, files={"config": config})
    adapter.running_reason = lambda: ""
    obj = adapter.read()
    by_key = _fields_by_key(obj)
    check("步骤开关归 onedragon", by_key["od_step:step_dig"]["group"] == "onedragon")
    check("标签用 description", by_key["od_step:step_dig"]["label"] == "一条龙「美鸭梨挖掘」",
          by_key["od_step:step_dig"]["label"])
    check("字符串 true/false 读成 bool",
          obj["values"]["od_step:step_dig"] is True and obj["values"]["od_step:step_energy_allocation"] is False,
          obj["values"])
    check("auto_close_game 归 onedragon 且为 list", by_key["auto_close_game"]["group"] == "onedragon"
          and by_key["auto_close_game"]["kind"] == "list")
    adapter.write({"od_step:step_dig": False, "auto_close_game": ["关闭游戏", "关闭奇想盒"]})
    saved = json.loads(config.read_text(encoding="utf-8"))
    dig = saved["OneDragonDefaultSteps"]["step_dig"]
    check("步骤写回字符串 false 且保留 description",
          dig["value"] == "false" and dig["description"] == "美鸭梨挖掘", dig)
    check("auto_close_game 写回列表",
          saved["OneDragon"]["auto_close_game"]["value"] == ["关闭游戏", "关闭奇想盒"],
          saved["OneDragon"]["auto_close_game"])


# ── [7] 异环 ok-nte / 蓝色星原 ok-ap 一条龙开关 ────────────────────────
def test_nte_and_ap(tmp: Path):
    print("[7] 异环 ok-nte / 蓝色星原 ok-ap 一条龙开关")
    _patch_backup(tmp)
    routine = _write_json(tmp / "nte" / "DailyRoutineTaskConfigs.json", {
        "daily_anomaly": {
            "目标消耗体力": 180, "任务类型": "异能升级材料", "具体奖励目标": "甲硬币",
            "异能材料序号": 5, "弧盘材料序号": 1, "空幕序号": 2,
        },
        "daily_claim": {"邮件": True, "活跃度奖励": True, "环期任务奖励": False},
    })
    daily = _write_json(tmp / "nte" / "DailyTask.json", {"Exit After Task": True})
    nte = OkNteConfigAdapter(app_config={}, files={"routine": routine, "daily": daily})
    nte.running_reason = lambda: ""
    obj = nte.read()
    by_key = _fields_by_key(obj)
    check("ok-nte Exit After Task / 三个领取开关归 onedragon",
          all(by_key[k]["group"] == "onedragon" for k in (
              "exit_after_task", "daily_claim_mail", "daily_claim_activity", "daily_claim_period")),
          sorted(k for k, v in by_key.items() if v["group"] == "onedragon"))
    check("ok-nte 读值", obj["values"]["exit_after_task"] is True
          and obj["values"]["daily_claim_mail"] is True
          and obj["values"]["daily_claim_period"] is False, obj["values"])
    nte.write({"daily_claim_mail": False, "exit_after_task": False})
    saved = json.loads(routine.read_text(encoding="utf-8"))
    check("ok-nte 领取开关写入", saved["daily_claim"]["邮件"] is False)
    check("ok-nte Exit After Task 写入", json.loads(daily.read_text(encoding="utf-8"))["Exit After Task"] is False)

    ap_daily = _write_json(tmp / "ap" / "DailyTask.json", {
        "家园每日": False, "委托每日": True, "每日收菜": True,
        "一键家园订单": False, "更新背包库存": False,
    })
    commission = _write_json(tmp / "ap" / "CommissionDailyTask.json", {
        "选择委托": "银光闪闪", "使用游戏内自动战斗": True,
    })
    ap = OkApConfigAdapter(app_config={}, files={"daily": ap_daily, "commission": commission})
    ap.running_reason = lambda: ""
    obj = ap.read()
    by_key = _fields_by_key(obj)
    check("ok-ap 四个一条龙开关归 onedragon",
          all(by_key[k]["group"] == "onedragon" for k in (
              "home_daily", "daily_harvest", "home_orders", "update_inventory")))
    check("ok-ap 读值", obj["values"]["home_daily"] is False and obj["values"]["daily_harvest"] is True)
    ap.write({"home_daily": True})
    check("ok-ap 开关写入",
          json.loads(ap_daily.read_text(encoding="utf-8"))["家园每日"] is True)


# ── [8] 模块模式跑完关游戏（app_config module_mode.close_game）─────────
def test_module_close_game(tmp: Path):
    print("[8] 鸣潮 / 因缘精灵 module_mode.close_game（app_config 字段）")
    _patch_backup(tmp)
    ww_daily = _write_json(tmp / "ww" / "DailyTask.json", {
        "Which to Farm": "Tacet Suppression",
        "Which Tacet Suppression to Farm": 1,
        "Which Forgery Challenge to Farm": 2,
        "Material Selection": "Shell Credit",
        "Farm Nightmare Nest for Daily Echo": True,
        "Use Echo Box for Daily Echo": False,
        "Additional Tasks to Run After Daily Task": [],
        "Exit After Task": False,
    })
    app_cfg = {"apps": {"WutheringWaves": {"module_mode": {"enabled": True}}}}
    adapter = OkWwConfigAdapter(app_config=app_cfg, files={"daily": ww_daily})
    adapter.running_reason = lambda: ""
    obj = adapter.read()
    by_key = _fields_by_key(obj)
    field = by_key["module_close_game"]
    check("close_game 字段落在 app_config 伪文件且归 onedragon",
          field["file"] == APP_CONFIG_FILE and field["group"] == "onedragon", field)
    check("缺省键按代码默认 True 回显", obj["values"]["module_close_game"] is True,
          obj["values"].get("module_close_game"))

    captured = {}

    def fake_update(mutator):
        root = {"apps": {"WutheringWaves": {"module_mode": {"enabled": True}}}}
        mutator(root)
        captured["root"] = root

    from game_auto.settings import manager as cfg_manager

    with patch.object(cfg_manager, "update_config", fake_update):
        res = adapter.write({"module_close_game": False})
    check("update_config 被调用一次", "root" in captured)
    check("close_game 写入 False",
          captured.get("root", {}).get("apps", {}).get("WutheringWaves", {})
          .get("module_mode", {}).get("close_game") is False, captured)
    check("只写 app_config 时不产生脚本文件备份", res.get("backups") == [], res)

    # 因缘精灵：module_close_game + DailyActivityTask/WelfareTask 开关
    root_dir = tmp / "hna"
    daily = _write_json(root_dir / "configs" / "DailyActivityTask.json", {
        "消耗精力作战": True, "体力耗尽模式": False, "耗尽模式最大轮数": 20,
        "体力材料": "勤劳致富的仙令", "最多战斗次数": 6, "作战轮数": 1,
        "作战等待秒数": 600, "日常后执行领取福利": True,
    })
    welfare = _write_json(root_dir / "configs" / "WelfareTask.json", {
        "领取战令奖励": True, "领取邮件附件": True,
    })
    hna_cfg = {"apps": {"NexusAnima": {"module_mode": {
        "enabled": True, "runtime_root": str(root_dir), "close_game": True,
    }}}}
    hna = OkHnaConfigAdapter(app_config=hna_cfg)
    hna.running_reason = lambda: ""
    obj = hna.read()
    by_key = _fields_by_key(obj)
    check("ok-hna close_game 回显 True（显式键）", obj["values"]["module_close_game"] is True)
    check("ok-hna 福利开关归 onedragon",
          all(by_key[k]["group"] == "onedragon" for k in (
              "welfare_after_daily", "welfare_battle_pass", "welfare_mail")),
          sorted(k for k, v in by_key.items() if v["group"] == "onedragon"))
    check("ok-hna 读值", obj["values"]["welfare_after_daily"] is True)

    captured.clear()

    def fake_update_hna(mutator):
        root = {"apps": {"NexusAnima": {"module_mode": {
            "enabled": True, "runtime_root": str(root_dir), "close_game": True,
        }}}}
        mutator(root)
        captured["root"] = root

    with patch.object(cfg_manager, "update_config", fake_update_hna):
        hna.write({"module_close_game": False, "welfare_after_daily": False})
    check("ok-hna close_game 写入 False",
          captured.get("root", {}).get("apps", {}).get("NexusAnima", {})
          .get("module_mode", {}).get("close_game") is False, captured)
    check("ok-hna 福利开关写入",
          json.loads(daily.read_text(encoding="utf-8"))["日常后执行领取福利"] is False)
    check("ok-hna welfare 文件存在但没动",
          json.loads(welfare.read_text(encoding="utf-8"))["领取战令奖励"] is True)


# ── [8b] 白银之城 ok-sp：一条龙开关 + 历练配置 + close_game ───────────
def test_ok_sp(tmp: Path):
    print("[8b] 白银之城 ok-sp 一条龙 / 历练配置")
    _patch_backup(tmp)
    root = tmp / "oksp"
    one_dragon = _write_json(root / "configs" / "OneDragonTask.json", {
        "Run Mall Monthly": True,
        "Run Todo Daily": True,
        "Claim Mail": True,
        "Run Estate": True,
        "Run Stamina": True,
        "Run Detective Pass": True,
        "Run Roam Gifts": False,
        "Run Sign In": False,
        "Run Estate Dispatch": False,
        "Run Stage Plan": False,
        "Run Active Boost": False,
        "Run Coffee Workshop": False,
        "Run Vine Gambit": False,
        "启用希尔伯特旅馆": False,
        "Training Difficulty": "auto",
        "Dungeon Timeout": 600,
    })
    stamina = _write_json(root / "configs" / "StaminaTask.json", {
        "历练分类": "培养目标",
        "培养目标材料范围": "全部材料",
        "日常筹备副本": "实战锻炼",
        "潜质探索副本": "燃烧实验",
        "行装整顿副本": "狼王的狩猎",
        "手法积累副本": "英雄的道路",
        "重案回顾副本": "永恒与瞬息",
        "领奖倍率": "单倍 (30精力)",
        "清空体力": True,
        "最大场次": 1,
        "精力预算": 0,
        "预留精力": 0,
        "副本内自动战斗": True,
        "高级选项": True,
        "多副本队列": "",
        "结算直接再来一次": True,
        "未解锁自动换本": True,
    })
    cfg = {"apps": {"SilverPalace": {"module_mode": {
        "enabled": True, "runtime_root": str(root), "task": "OneDragonTask",
    }}}}
    adapter = OkSpConfigAdapter(app_config=cfg)
    adapter.running_reason = lambda: ""
    obj = adapter.read()
    by_key = _fields_by_key(obj)

    check("适配器已注册 silver_palace",
          any(cls.game_key == "silver_palace" for cls in ADAPTER_CLASSES))
    check("主文件解析为 configs/OneDragonTask.json",
          Path(obj["primary_file"]).name == "OneDragonTask.json"
          and Path(obj["primary_file"]).parent.name == "configs", obj["primary_file"])
    check("两个配置文件分别解析（OneDragonTask / StaminaTask）",
          Path(obj["files"]["one_dragon"]).name == "OneDragonTask.json"
          and Path(obj["files"]["stamina"]).name == "StaminaTask.json", obj["files"])
    expected_od = ["od_" + jk.lower().replace(" ", "_") for jk, _l, _d in OKSP_SWITCHES]
    check("14 个一条龙步骤开关都生成",
          all(k in by_key for k in expected_od),
          [k for k in expected_od if k not in by_key][:4])
    check("一条龙步骤开关归 onedragon 组",
          all(by_key[k]["group"] == "onedragon" for k in expected_od))
    check("module_close_game 在 app_config 伪文件且归 onedragon、缺省 False",
          by_key["module_close_game"]["file"] == APP_CONFIG_FILE
          and by_key["module_close_game"]["group"] == "onedragon"
          and obj["values"]["module_close_game"] is False,
          (by_key["module_close_game"], obj["values"].get("module_close_game")))
    stamina_keys = ("training_category", "training_dungeon", "training_difficulty",
                    "training_multiplier", "training_drain_all", "training_max_runs",
                    "training_stamina_budget", "training_reserve_stamina", "training_queue",
                    "fight_in_dungeon")
    check("历练字段都生成且归 stamina 组",
          all(k in by_key and by_key[k]["group"] == "stamina" for k in stamina_keys),
          [k for k in stamina_keys if k not in by_key or by_key[k]["group"] != "stamina"])
    check("历练字段落点：只难度在 OneDragonTask，其余全在 StaminaTask.json",
          by_key["training_difficulty"]["file"] == "one_dragon"
          and all(by_key[k]["file"] == "stamina" for k in stamina_keys if k != "training_difficulty"),
          {k: by_key[k]["file"] for k in stamina_keys})
    check("读值正确（OneDragonTask 开关 + StaminaTask 中文键）",
          obj["values"]["od_run_mall_monthly"] is True
          and obj["values"]["od_run_roam_gifts"] is False
          and obj["values"]["training_category"] == "培养目标"
          and obj["values"]["training_dungeon"] == "实战锻炼"
          and obj["values"]["training_multiplier"] == "single"
          and obj["values"]["training_drain_all"] is True
          and obj["values"]["training_max_runs"] == 1
          and obj["values"]["training_difficulty"] == "auto"
          and len(by_key["training_dungeon"]["options"]) == 21
          and any(lbl == "日常筹备 / 实战锻炼" for lbl in by_key["training_dungeon"]["option_labels"])
          and len(by_key["training_category"]["options"]) == 6
          and "培养目标" in by_key["training_category"]["options"]
          and by_key["training_dungeon"]["depends_on"] == {
              "key": "training_category", "values": list(OKSP_TRAINING_CATEGORY_OPTIONS)},
          (obj["values"].get("od_run_mall_monthly"), obj["values"].get("training_category"),
           obj["values"].get("training_multiplier"), by_key["training_dungeon"].get("depends_on")))

    # 缺键按 ok-sp 默认值回显（StaminaTask.json 空对象也走默认值）
    sparse = tmp / "oksp_sparse"
    _write_json(sparse / "configs" / "OneDragonTask.json", {"Run Sign In": True})
    _write_json(sparse / "configs" / "StaminaTask.json", {})
    sparse_adapter = OkSpConfigAdapter(app_config={"apps": {"SilverPalace": {"module_mode": {
        "runtime_root": str(sparse),
    }}}})
    sparse_adapter.running_reason = lambda: ""
    sparse_obj = sparse_adapter.read()
    check("缺键回显代码默认值（Claim Mail=True / Run Sign In 读 True / 历练默认）",
          sparse_obj["values"]["od_claim_mail"] is True
          and sparse_obj["values"]["od_run_sign_in"] is True
          and sparse_obj["values"]["od_run_stage_plan"] is False
          and sparse_obj["values"]["training_category"] == "日常筹备"
          and sparse_obj["values"]["training_dungeon"] == "实战锻炼"
          and sparse_obj["values"]["training_multiplier"] == "single"
          and sparse_obj["values"]["training_drain_all"] is False
          and sparse_obj["values"]["fight_in_dungeon"] is True,
          sparse_obj["values"])
    missing_stamina = tmp / "oksp_missing_stamina"
    _write_json(missing_stamina / "configs" / "OneDragonTask.json", {"Run Sign In": True})
    try:
        OkSpConfigAdapter(app_config={"apps": {"SilverPalace": {"module_mode": {
            "runtime_root": str(missing_stamina)}}}}).read()
        check("缺 StaminaTask.json 时明确报错", False)
    except ConfigError as exc:
        check("缺 StaminaTask.json 时明确报错", "StaminaTask.json" in str(exc), str(exc))

    res = adapter.write({
        "od_run_sign_in": True, "od_run_mall_monthly": False,
        "training_category": "潜质探索", "training_dungeon": "燃烧实验",
        "training_difficulty": "3", "training_multiplier": "double",
        "training_drain_all": False,
        "training_max_runs": 2, "training_stamina_budget": 90,
        "training_reserve_stamina": 30, "training_queue": "实战锻炼x2",
        "fight_in_dungeon": False,
    })
    saved = json.loads(one_dragon.read_text(encoding="utf-8"))
    saved_stamina = json.loads(stamina.read_text(encoding="utf-8"))
    check("一条龙开关写入 OneDragonTask.json",
          saved["Run Sign In"] is True and saved["Run Mall Monthly"] is False)
    check("历练字段写入 StaminaTask.json 中文键",
          saved_stamina["历练分类"] == "潜质探索" and saved_stamina["潜质探索副本"] == "燃烧实验"
          and saved_stamina["领奖倍率"] == "双倍 (60精力)" and saved_stamina["清空体力"] is False
          and saved_stamina["最大场次"] == 2 and saved_stamina["精力预算"] == 90
          and saved_stamina["预留精力"] == 30 and saved_stamina["多副本队列"] == "实战锻炼x2"
          and saved_stamina["副本内自动战斗"] is False, saved_stamina)
    check("难度仍写 OneDragonTask.json 的 Training Difficulty", saved["Training Difficulty"] == "3")
    check("历练字段不再写 OneDragonTask.json 旧英文键",
          not any(k in saved for k in ("Training Category", "Training Dungeon", "Training Multiplier",
                                       "Training Max Runs", "Training Stamina Budget",
                                       "Training Reserve Stamina", "Training Queue",
                                       "Fight In Dungeon")), sorted(saved))
    check("未触碰的键保持原值（两文件）",
          saved["Dungeon Timeout"] == 600 and saved["Run Todo Daily"] is True
          and saved_stamina["日常筹备副本"] == "实战锻炼"
          and saved_stamina["结算直接再来一次"] is True
          and saved_stamina["高级选项"] is True
          and saved_stamina["未解锁自动换本"] is True,
          (saved.get("Dungeon Timeout"), saved_stamina))
    check("写文件有备份（StaminaTask + OneDragonTask）",
          len(res.get("backups") or []) == 2
          and any("StaminaTask.json" in b for b in res["backups"])
          and any("OneDragonTask.json" in b for b in res["backups"]), res)
    reloaded = adapter.read()
    check("写入后按新分类读回（潜质探索 / 燃烧实验 / double）",
          reloaded["values"]["training_category"] == "潜质探索"
          and reloaded["values"]["training_dungeon"] == "燃烧实验"
          and reloaded["values"]["training_multiplier"] == "double",
          (reloaded["values"].get("training_category"), reloaded["values"].get("training_dungeon")))

    # 旧 OneDragonTask.json 残留英文训练键会被清理（否则一条龙 host.config 优先会盖掉 StaminaTask）
    legacy_root = tmp / "oksp_legacy"
    legacy_od = _write_json(legacy_root / "configs" / "OneDragonTask.json", {
        "Run Stamina": True,
        "Training Category": "潜质探索",
        "Training Dungeon": "燃烧实验",
        "Training Multiplier": "double",
        "Claim Reward Multiplier": 2,
        "Training Drain All": True,
        "Training Max Runs": 2,
        "Training Stamina Budget": 90,
        "Training Reserve Stamina": 30,
        "Training Queue": "实战锻炼x2",
        "Fight In Dungeon": True,
        "Training Difficulty": "auto",
        "Dungeon Timeout": 600,
    })
    legacy_stamina = _write_json(legacy_root / "configs" / "StaminaTask.json", {
        "历练分类": "日常筹备", "日常筹备副本": "实战锻炼", "领奖倍率": "单倍 (30精力)",
    })
    legacy_adapter = OkSpConfigAdapter(app_config={"apps": {"SilverPalace": {"module_mode": {
        "runtime_root": str(legacy_root),
    }}}})
    legacy_adapter.running_reason = lambda: ""
    legacy_res = legacy_adapter.write({"training_multiplier": "auto"})
    legacy_saved_od = json.loads(legacy_od.read_text(encoding="utf-8"))
    legacy_saved_stamina = json.loads(legacy_stamina.read_text(encoding="utf-8"))
    check("旧 OneDragonTask 英文训练键写入时被清理",
          not any(k in legacy_saved_od for k in ("Training Category", "Training Dungeon",
                                                 "Training Multiplier", "Claim Reward Multiplier",
                                                 "Training Drain All", "Training Max Runs",
                                                 "Training Stamina Budget",
                                                 "Training Reserve Stamina", "Training Queue",
                                                 "Fight In Dungeon")), legacy_saved_od)
    check("清理只删旧训练键，步骤开关/难度/其余键保留",
          legacy_saved_od["Run Stamina"] is True and legacy_saved_od["Training Difficulty"] == "auto"
          and legacy_saved_od["Dungeon Timeout"] == 600, legacy_saved_od)
    check("旧键清理与 StaminaTask 写入各自有备份",
          legacy_saved_stamina["领奖倍率"] == "自动 (优先双倍)"
          and len(legacy_res.get("backups") or []) == 2, (legacy_saved_stamina, legacy_res))

    # 非法值 / 未知字段拒绝，且两文件都不被改动
    before_od = one_dragon.read_text(encoding="utf-8")
    before_stamina = stamina.read_text(encoding="utf-8")
    for values, label in (
        ({"training_category": "不存在的分类"}, "下拉外分类被拒绝"),
        ({"training_category": "潜质探索", "training_dungeon": "实战锻炼"}, "副本与分类不匹配被拒绝"),
        ({"training_difficulty": "7"}, "越界难度被拒绝"),
        ({"training_multiplier": "triple"}, "非法倍率被拒绝"),
        ({"training_max_runs": 9}, "场次越界被拒绝"),
        ({"training_stamina_budget": 241}, "预算越界被拒绝"),
        ({"training_goal_fallback": "不存在的副本"}, "非法培养目标兜底副本被拒绝"),
        ({"od_not_exist": True}, "未知字段被拒绝"),
    ):
        try:
            adapter.write(values)
            check(label, False)
        except ConfigError:
            check(label, one_dragon.read_text(encoding="utf-8") == before_od
                  and stamina.read_text(encoding="utf-8") == before_stamina)

    # 培养目标无副本时兜底：写 StaminaTask.json「无目标兜底副本」，缺键回显「自动」，不受分类隐藏限制
    check("培养目标兜底字段在 stamina 组、常显、写 StaminaTask.json 且默认自动",
          by_key.get("training_goal_fallback", {}).get("file") == "stamina"
          and by_key.get("training_goal_fallback", {}).get("depends_on") is None
          and obj["values"].get("training_goal_fallback") == "自动 (队列或日常筹备副本)"
          and "仅跳过 (不兜底)" in by_key["training_goal_fallback"]["options"]
          and len(by_key["training_goal_fallback"]["options"]) == 23,
          by_key.get("training_goal_fallback"))
    adapter.write({
        "training_category": "培养目标",
        "training_goal_fallback": "日常筹备 / 实战锻炼",
    })
    fb_stamina = json.loads(stamina.read_text(encoding="utf-8"))
    check("培养目标兜底写入 StaminaTask.json 中文键",
          fb_stamina.get("历练分类") == "培养目标"
          and fb_stamina.get("无目标兜底副本") == "日常筹备 / 实战锻炼"
          and adapter.read()["values"]["training_goal_fallback"] == "日常筹备 / 实战锻炼",
          fb_stamina)
    adapter.write({"training_goal_fallback": "自动 (队列或日常筹备副本)"})

    # module_close_game 走 update_config 锁内写，不产生脚本文件备份
    captured = {}
    from game_auto.settings import manager as cfg_manager

    def fake_update(mutator):
        root_cfg = {"apps": {"SilverPalace": {"module_mode": {
            "enabled": True, "runtime_root": str(root), "task": "OneDragonTask",
        }}}}
        mutator(root_cfg)
        captured["root"] = root_cfg

    with patch.object(cfg_manager, "update_config", fake_update):
        res2 = adapter.write({"module_close_game": True})
    check("close_game 写入走 update_config",
          captured.get("root", {}).get("apps", {}).get("SilverPalace", {})
          .get("module_mode", {}).get("close_game") is True, captured)
    check("只写 app_config 时不产生文件备份", res2.get("backups") == [], res2)
    check("一条龙/历练文件未被 close_game 改动",
          json.loads(one_dragon.read_text(encoding="utf-8"))["Run Todo Daily"] is True
          and json.loads(stamina.read_text(encoding="utf-8"))["领奖倍率"] == "双倍 (60精力)")

    # 缺 runtime_root 明确报错；运行中拒绝写入
    try:
        OkSpConfigAdapter(app_config={"apps": {"SilverPalace": {}}}).read()
        check("缺少 runtime_root 时明确报错", False)
    except ConfigError as exc:
        check("缺少 runtime_root 时明确报错", "runtime_root" in str(exc), str(exc))
    check("游戏本体进程归入 game_process_names（只开着游戏不锁）",
          "SilverPalaceClient-Win64-Shipping.exe" in OkSpConfigAdapter.game_process_names
          and "SilverPalaceClient-Win64-Shipping.exe" not in OkSpConfigAdapter.script_process_names)
    blocked = OkSpConfigAdapter(app_config=cfg)
    blocked.running_reason = lambda: "SilverPalaceClient-Win64-Shipping.exe 正在运行"
    before = one_dragon.read_text(encoding="utf-8")
    before_st = stamina.read_text(encoding="utf-8")
    try:
        blocked.write({"od_run_sign_in": False})
        check("运行中拒绝写入", False)
    except ConfigError:
        check("运行中拒绝写入",
              one_dragon.read_text(encoding="utf-8") == before
              and stamina.read_text(encoding="utf-8") == before_st)


# ── [9] QML 离屏：页签、分组标题、周期流程卡接线 ───────────────────────
DEMO_CONFIGS = [{
    "game_key": "demo_game",
    "display_name": "演示 / demo",
    "app_key": "Demo",
    "files": {},
    "primary_file": "",
    "fields": [
        {"key": "od_a", "label": "一条龙「演示任务」", "kind": "bool", "file": "demo",
         "group": "onedragon", "help": "一条龙开关", "min": None, "max": None,
         "allow_empty": True, "options": [], "option_labels": [], "depends_on": None, "readonly": False},
        {"key": "stamina_a", "label": "演示刷本项", "kind": "bool", "file": "demo",
         "group": "stamina", "help": "刷本开关", "min": None, "max": None,
         "allow_empty": True, "options": [], "option_labels": [], "depends_on": None, "readonly": False},
    ],
    "values": {"od_a": True, "stamina_a": False},
    "running": "",
}]

DEMO_FLOWS = [{
    "flow_key": "FLOW_A", "label": "演示月商店", "cycle": "每月", "game": "演示",
    "enabled": True, "close_on_finish": True,
}]


def _walk_items(item, out, seen=None, depth=0):
    """按可视化树收集轻量信息（递归层级有限，避免 Repeater 内部循环）。"""
    if item is None or depth > 10:
        return
    if seen is None:
        seen = []
    if any(item is s for s in seen):
        return
    seen.append(item)
    try:
        out.append({
            "cls": item.metaObject().className().split("_")[0],
            "name": item.objectName(),
            "text": item.property("text") if item.property("text") is not None else "",
            "visible": bool(item.property("visible")),
            "childItems": item.childItems(),
        })
    except Exception:
        pass
    try:
        for child in item.childItems():
            _walk_items(child, out, seen, depth + 1)
    except Exception:
        pass


def test_qml_view():
    print("[9] QML 离屏：一条龙配置页页签/分组/周期流程卡")
    try:
        from PySide6.QtCore import Property, QObject, QTimer, QUrl, Slot
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
        from pyhuskarui.husapp import HusApp
    except ImportError as exc:
        print(f"  SKIP QML 离屏（PySide6/pyhuskarui 不可用: {exc}）")
        return

    class _Bridge(QObject):
        def __init__(self):
            super().__init__()
            self.saved = []

        @Property(bool, constant=True)
        def isRunning(self):
            return False

        @Slot(result=str)
        def getStaminaConfigs(self):
            return json.dumps(DEMO_CONFIGS, ensure_ascii=False)

        @Slot(str, str, result=str)
        def saveStaminaConfig(self, game_key, values_json):
            return json.dumps({"ok": True})

        @Slot(str, result=str)
        def openStaminaConfigFile(self, game_key):
            return ""

        @Slot(result=str)
        def getPeriodicFlows(self):
            return json.dumps(DEMO_FLOWS, ensure_ascii=False)

        @Slot(str)
        def savePeriodicSwitches(self, payload):
            self.saved.append(("enabled", payload))

        @Slot(str)
        def savePeriodicCloseSwitches(self, payload):
            self.saved.append(("close", payload))

    app = QGuiApplication.instance() or QGuiApplication([])
    engine = QQmlApplicationEngine()
    HusApp.initialize(engine)
    bridge = _Bridge()
    engine.rootContext().setContextProperty("bridge", bridge)
    qml = """
import QtQuick
import QtQuick.Controls.Basic
Window {
  width: 1200; height: 800; visible: true
  Loader { anchors.fill: parent; source: "file:///%s" }
}
""" % (PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "views" /
       "StaminaConfigView.qml").as_posix()
    comp = QQmlComponent(engine)
    comp.setData(qml.encode("utf-8"), QUrl.fromLocalFile(
        str(PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "_onedragon_page_test.qml")))
    obj = comp.create()
    check("QML 无语法错误", not comp.isError(), [e.toString() for e in comp.errors()][:3])
    if obj is None:
        return

    result = {}

    def inspect():
        root = obj.findChild(QObject, "staminaConfigRoot")
        check("根节点存在", root is not None)
        if root is None:
            app.quit()
            return
        check("页签属性 pageTab 默认 0", root.property("pageTab") == 0, root.property("pageTab"))
        check("两个页签按钮存在",
              obj.findChild(QObject, "staminaTabGames") is not None
              and obj.findChild(QObject, "staminaTabPeriodic") is not None)
        card_list = obj.findChild(QObject, "staminaCardList")
        check("卡片 ListView 存在", card_list is not None)
        if card_list is not None:
            check("只渲染当前 1 张卡", card_list.property("count") == 1, card_list.property("count"))
            content = card_list.property("contentItem")
            nodes = []
            _walk_items(content, nodes)
            visible_texts = [n["text"] for n in nodes
                             if n["cls"] == "HusText" and n["visible"] and isinstance(n["text"], str)]
            check("分组标题「一条龙任务」可见", "一条龙任务" in visible_texts, visible_texts[:8])
            check("分组标题「刷本 / 体力配置」可见", "刷本 / 体力配置" in visible_texts, visible_texts[:8])
            # 2026-12-22 视觉改版：onedragon 分组内自动去掉重复的「一条龙「...」」前缀
            check("一条龙字段标签可见", "演示任务" in visible_texts, visible_texts[:8])
            check("刷本字段标签可见", "演示刷本项" in visible_texts, visible_texts[:8])

        cards = [c for c in obj.findChildren(QObject)
                 if "PeriodicFlowSwitchesCard" in c.metaObject().className()]
        check("周期流程卡存在（已迁入本页）", len(cards) == 1, len(cards))
        if cards:
            card = cards[0]
            check("周期卡渲染 1 行开关", card.property("renderedCount") == 1,
                  card.property("renderedCount"))
            check("页签 0 时周期卡不可见", not bool(card.property("visible")))
            root.setProperty("pageTab", 1)
            app.processEvents()
            check("切到页签 1 后周期卡可见", bool(card.property("visible")))
            # 卡片开关 → savePeriodicSwitches / savePeriodicCloseSwitches 槽
            hit = card.setSwitch("FLOW_A", False)
            app.processEvents()
            check("切换启用开关发出信号", bool(hit))
            hit2 = card.setCloseSwitch("FLOW_A", False)
            app.processEvents()
            check("切换跑完关游戏发出信号", bool(hit2))
            saved = list(bridge.saved)
            check("bridge.savePeriodicSwitches 收到 payload",
                  any(k == "enabled" and json.loads(p).pop()["enabled"] is False for k, p in saved), saved)
            check("bridge.savePeriodicCloseSwitches 收到 payload",
                  any(k == "close" and json.loads(p).pop()["close_on_finish"] is False for k, p in saved), saved)
        app.quit()

    QTimer.singleShot(900, inspect)
    app.exec()

    views = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "views"
    auto_qml = (views / "AutomationView.qml").read_text(encoding="utf-8")
    main_qml = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "Main.qml").read_text(encoding="utf-8")
    check("自动化主页不再挂周期流程卡", "PeriodicFlowSwitchesCard" not in auto_qml)
    check("侧栏菜单改名「一条龙配置」", 'key: "stamina_config"' in main_qml and "一条龙配置" in main_qml
          and "脚本刷本配置" not in main_qml)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="onedragon_cfg_"))
    try:
        test_field_spec_group_default()
        test_bettergi(tmp)
        test_zzz_group(tmp)
        test_march7th(tmp)
        test_ok_ef(tmp)
        test_whimbox(tmp)
        test_nte_and_ap(tmp)
        test_module_close_game(tmp)
        test_ok_sp(tmp)
        test_qml_view()
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
