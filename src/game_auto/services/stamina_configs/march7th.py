"""崩铁 March7th Assistant 体力刷本配置（config.yaml，YAML 保注释）。

配置文件：<March7th 根>/config.yaml
路径来源：app_config.apps.HonkaiStarRail.launcher_options 里名字/路径含 March7th
的启动器（_discovery.launcher_options 兜底），不写死盘符。

白名单覆盖：
- 一条龙任务开关（2026-12-21 新增，group=onedragon）：每日实训/每日材料/领取奖励/
  邮件/派遣/助战/无名勋礼/兑换码/活动/货币战争/周常深渊/余烬兑换等常用的 `*_enable`；
  不暴露画质、热键、通知、更新、循环运行等脚本自身运行参数（改坏会直接影响脚本行为）。
- 清体力相关键：总开关 / 执行后保留计划 / 副本类型 / 各类型副本名与连续次数；
  自动切队伍、历战余响、燃料/后备开拓力、沉浸器合成。
**不暴露 power_plan（[类型, 名称, 次数] 三元组列表）**：结构复杂，改坏会
让一条龙计划执行异常；需要时在脚本自己的 UI 里配，或用 power_plan_keep 控制保留。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .base import ConfigError, FieldSpec
from .yaml_adapter import YamlConfigAdapter

LOGGER = logging.getLogger("GameAutomation.StaminaConfig")

INSTANCE_TYPES: Tuple[str, ...] = ("拟造花萼（金）", "拟造花萼（赤）", "凝滞虚影", "侵蚀隧洞", "饰品提取")
ECHO_TYPE = "历战余响"
DAY_OPTIONS = tuple(str(i) for i in range(1, 8))
DAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
TEAM_OPTIONS = tuple(str(i) for i in range(1, 11))
TEAM_LABELS = tuple(f"队伍 {i}" for i in range(1, 11))
IMMERSIFIER_LIMIT_OPTIONS = tuple(str(i) for i in range(0, 9))

# 一条龙任务开关白名单（键均在实盘 config.yaml 里存在，2026-12-21 核对）。
# 只够常用的「日常/活动/周常/兑换/奖励」类；画质/热键/通知/更新这些不改。
ONEDRAGON_TOGGLES: Tuple[Tuple[str, str], ...] = (
    ("daily_enable", "每日实训"),
    ("daily_material_enable", "每日材料"),
    ("reward_enable", "领取奖励"),
    ("reward_mail_enable", "领取邮件"),
    ("reward_dispatch_enable", "委托派遣"),
    ("reward_assist_enable", "助战奖励"),
    ("reward_quest_enable", "任务奖励"),
    ("reward_srpass_enable", "无名勋礼"),
    ("reward_redemption_code_enable", "兑换码"),
    ("activity_enable", "活动任务"),
    ("activity_dailycheckin_enable", "活动每日签到"),
    ("currencywars_enable", "货币战争"),
    ("weekly_divergent_enable", "差分宇宙"),
    ("universe_enable", "模拟宇宙"),
    ("forgottenhall_enable", "忘却之庭"),
    ("purefiction_enable", "虚构叙事"),
    ("apocalyptic_enable", "末日幻影"),
    ("asset_manager_enable", "资源管理"),
    ("asset_self_molding_resin_enable", "自塑尘脂"),
    ("asset_ember_special_pass_enable", "余烬兑换·专票"),
    ("asset_ember_regular_pass_enable", "余烬兑换·普票"),
    ("asset_ember_tracks_of_destiny_enable", "余烬兑换·命途"),
)


def _menu_label(name: str, desc: str) -> str:
    """下拉显示名：副本名 + 产出/推荐角色，过长截断避免弹层过宽。"""
    desc = (desc or "").strip()
    if not desc:
        return name
    if len(desc) > 24:
        desc = f"{desc[:24]}…"
    return f"{name}（{desc}）"


def _name_choices(
    entries: List[Tuple[str, str]], current: str
) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """把名单外的当前值补进选项，保证旧配置仍可回显并保存。

    名单文件缺失时返回空选项（退回手填），不能把"当前值"当成唯一合法值。
    """
    if not entries:
        return (), ()
    names = [name for name, _ in entries]
    labels = [_menu_label(name, desc) for name, desc in entries]
    if current and current not in names:
        names.insert(0, current)
        labels.insert(0, f"{current}（当前配置）")
    return tuple(names), tuple(labels)


def load_instance_menu(config_path: Optional[Path]) -> Dict[str, List[Tuple[str, str]]]:
    """读取 March7th 自带的副本名单（assets/config/instance_names.json）。

    返回 {副本类型: [(副本名, 说明), ...]}，顺序与脚本内一致；文件缺失或
    解析失败返回空表，字段退回手填，避免配置页整体不可用。
    """
    if config_path is None:
        return {}
    # March7th 新版把配置移到 <根>/userdata/config.yaml（脚本自带提示文件写着）
    config_dir = Path(config_path).parent
    install_root = config_dir.parent if config_dir.name.lower() == "userdata" else config_dir
    menu_path = install_root / "assets" / "config" / "instance_names.json"
    try:
        data = json.loads(menu_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        LOGGER.debug("[刷本配置] 读取崩铁副本名单失败，副本名改用手填: %s", exc)
        return {}
    if not isinstance(data, dict):
        return {}
    menu: Dict[str, List[Tuple[str, str]]] = {}
    for instance, items in data.items():
        if not isinstance(items, dict):
            continue
        entries = [(str(name), str(desc)) for name, desc in items.items()]
        if entries:
            menu[str(instance)] = entries
    return menu


def _current_instance_name(data: Dict[str, Any], instance: str) -> str:
    """读取当前配置里的副本名，用于把名单外的旧值补进下拉。"""
    node = data.get("config")
    names = node.get("instance_names") if isinstance(node, dict) else None
    if not isinstance(names, dict):
        return ""
    return str(names.get(instance) or "").strip()


def find_march7th_root(app_config: Dict[str, Any]) -> Path:
    """从 app_config 的启动器选项里找 March7th 安装目录。"""
    apps = app_config.get("apps") if isinstance(app_config, dict) else {}
    app = (apps or {}).get("HonkaiStarRail")
    if not isinstance(app, dict):
        raise ConfigError("app_config.json 缺少 apps.HonkaiStarRail")
    candidates: List[Any] = list(app.get("launcher_options") or [])
    discovery = app.get("_discovery") if isinstance(app.get("_discovery"), dict) else {}
    options = discovery.get("launcher_options")
    if isinstance(options, dict):
        candidates.extend(options.values())
    elif isinstance(options, list):
        candidates.extend(options)
    for opt in candidates:
        if not isinstance(opt, dict):
            continue
        launcher = str(opt.get("launcher") or opt.get("script_exe_path") or "")
        if "march7th" not in f"{opt.get('name') or ''}{launcher}".lower() or not launcher:
            continue
        path = Path(launcher)
        return path.parent if path.suffix else path
    raise ConfigError("app_config.json 的 apps.HonkaiStarRail 没有 March7th 启动器路径")


class March7thConfigAdapter(YamlConfigAdapter):
    game_key = "honkai_sr"
    display_name = "崩铁 / March7th"
    app_key = "HonkaiStarRail"
    primary_file = "config"
    script_process_names = ("March7th Assistant.exe",)
    game_process_names = ("StarRail.exe",)

    def _resolve_files(self) -> Dict[str, Path]:
        root = find_march7th_root(self.app_config)
        # 新版 March7th 把 config.yaml 移到 userdata/ 下；旧版在根目录。
        # 两份都在时优先 userdata（新版结构就是脚本真读的那份）。
        for cand in (root / "userdata" / "config.yaml", root / "config.yaml"):
            if cand.is_file():
                return {"config": cand}
        return {"config": root / "config.yaml"}

    def _fields(self, data: Dict[str, Any]) -> List[FieldSpec]:
        fields: List[FieldSpec] = [
            FieldSpec(
                key, f"一条龙「{label}」", "bool", "config", (key,),
                help="March7th 一条龙任务开关（对应脚本 UI 的任务勾选）",
                group="onedragon",
            )
            for key, label in ONEDRAGON_TOGGLES
        ]
        fields += [
            FieldSpec("power_enable", "启用清体力", "bool", "config", ("power_enable",),
                      help="关闭后一条龙的清体力与历战余响会跳过"),
            FieldSpec("power_plan_keep", "执行后保留体力计划", "bool", "config", ("power_plan_keep",),
                      help="关闭时按剩余次数更新并删除已完成计划"),
            FieldSpec("instance_type", "副本类型", "str", "config", ("instance_type",),
                      allow_empty=False, options=INSTANCE_TYPES,
                      help="决定下面哪一组副本名/次数生效"),
        ]
        menu = load_instance_menu(self._files.get("config"))
        echo_names, echo_labels = _name_choices(
            menu.get(ECHO_TYPE) or [], _current_instance_name(data, ECHO_TYPE))
        for instance in INSTANCE_TYPES:
            entries = menu.get(instance) or []
            names, labels = _name_choices(entries, _current_instance_name(data, instance))
            fields.append(FieldSpec(
                f"name:{instance}", f"{instance} 副本名", "str", "config",
                ("instance_names", instance),
                help=("下拉选择；「无」表示不刷该类型" if entries
                      else "与脚本内副本名一致；「无」表示不刷该类型"),
                options=names,
                option_labels=labels,
                depends_on=("instance_type", (instance,)),
            ))
            fields.append(FieldSpec(
                f"count:{instance}", f"{instance} 连续次数", "int", "config",
                ("instance_names_challenge_count", instance),
                min_value=0, max_value=99,
                help="每轮连续挑战次数",
                depends_on=("instance_type", (instance,)),
            ))
        fields += [
            FieldSpec("tp_before_instance", "进本前先传送", "bool", "config", ("tp_before_instance",),
                      help="开启后先传送到任意锚点再进本"),
            FieldSpec("instance_team_enable", "自动切换队伍", "bool", "config", ("instance_team_enable",)),
            FieldSpec("instance_team_number", "队伍编号", "str", "config", ("instance_team_number",),
                      allow_empty=False, options=TEAM_OPTIONS, option_labels=TEAM_LABELS,
                      depends_on=("instance_team_enable", ("True", "true", "1"))),
            FieldSpec("echo_of_war_enable", "启用历战余响", "bool", "config", ("echo_of_war_enable",),
                      help="体力优先完成 3 次历战余响"),
            FieldSpec("echo_of_war_start_day_of_week", "历战余响开始日", "int", "config",
                      ("echo_of_war_start_day_of_week",), min_value=1, max_value=7,
                      options=DAY_OPTIONS, option_labels=DAY_LABELS,
                      help="该天起的一周内执行历战余响"),
            FieldSpec(f"name:{ECHO_TYPE}", "历战余响副本名", "str", "config",
                      ("instance_names", ECHO_TYPE),
                      help=("下拉选择；「无」表示不刷该类型"
                            if echo_names else "与脚本内副本名一致；「无」表示不刷该类型"),
                      options=echo_names, option_labels=echo_labels),
            FieldSpec(f"count:{ECHO_TYPE}", "历战余响次数", "int", "config",
                      ("instance_names_challenge_count", ECHO_TYPE), min_value=0, max_value=99),
            FieldSpec("use_fuel", "使用燃料", "bool", "config", ("use_fuel",),
                      help="清体力时是否消耗燃料补充开拓力"),
            FieldSpec("use_reserved_trailblaze_power", "使用后备开拓力", "bool", "config",
                      ("use_reserved_trailblaze_power",)),
            FieldSpec("merge_immersifier", "优先合成沉浸器", "bool", "config", ("merge_immersifier",)),
            FieldSpec("merge_immersifier_limit", "沉浸器上限", "str", "config",
                      ("merge_immersifier_limit",), options=IMMERSIFIER_LIMIT_OPTIONS,
                      help="合成沉浸器时的保留上限"),
        ]
        return fields
