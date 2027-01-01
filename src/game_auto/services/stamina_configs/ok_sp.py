"""白银之城 ok-sp 一条龙配置（JSON）。

ok-sp 是独立 ok-script 3.0.13 工程（`<ProjectsRoot>\\autoGame\\ok-sp`），
不在 pyappify 的 data/apps 下；配置文件：
- `<module_mode.runtime_root>/configs/OneDragonTask.json`：一条龙步骤开关；
- `<module_mode.runtime_root>/configs/StaminaTask.json`：历练（刷本/体力）中文配置。

2026-12-28：ok-sp 的历练配置已迁到独立任务卡片 StaminaTask 的中文键（ok-sp GUI
「历练清体力」写的就是这份），一条龙跑「历练清体力」时由 ok-sp `tasks/ui_config.py`
的 `stamina_config_to_runtime(StaminaTask.config)` 转成运行时键。OneDragonTask.json
里若残留旧英文训练键（`Training Multiplier` / `Training Category` …），ok-sp
`merged_task_config` 按「host.config 优先」会反过来盖住 StaminaTask 的中文值，所以：
- 历练字段统一读写 `StaminaTask.json` 的中文键（与 ok-sp GUI 同一配置源）；
- 写入成功后清掉 `OneDragonTask.json` 里遗留的旧英文训练键（见 `LEGACY_ONEDRAGON_TRAINING_KEYS`）。
例外：「历练难度」在 StaminaTask 中文配置里没有对应项（`stamina_config_to_runtime`
不转换它），仍写 `OneDragonTask.json` 的 `Training Difficulty`。

模块 runner 的「跑完关游戏」落在 app_config 的 module_mode.close_game。

字段对齐 ok-sp `tasks/one_dragon.py` 的 ONEDRAGON_DEFAULT_CONFIG（2026-12-21 实盘配置
读取）、`tasks/stamina.py` 的 STAMINA_UI_DEFAULT_CONFIG（2026-12-28 读取）与
`tasks/ui_config.py` 的枚举映射；脚本改常量名/增删关卡时同步这里。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from .base import APP_CONFIG_FILE, LOGGER, ConfigError, FieldSpec, JsonConfigAdapter, app_section

# 一条龙步骤开关：(OneDragonTask.json 键, 中文名, 代码默认值)。
# 默认值抄自 ok-sp tasks/one_dragon.py 的 ONEDRAGON_DEFAULT_CONFIG，
# 配置文件缺键时按它回显（勿改）。
ONEDRAGON_SWITCHES = (
    ("Run Mall Monthly", "商城月度采购", True),
    ("Run Todo Daily", "待办领取", True),
    ("Claim Mail", "邮箱领取", True),
    ("Run Estate", "城市地产", True),
    ("Run Stamina", "清体力（历练）", True),
    ("Run Detective Pass", "侦探行令", True),
    ("Run Roam Gifts", "漫游足迹礼盒", False),
    ("Run Sign In", "活动签到", False),
    ("Run Estate Dispatch", "一键派遣", False),
    ("Run Stage Plan", "阶段计划", False),
    ("Run Active Boost", "补活跃", False),
    ("Run Coffee Workshop", "咖啡工坊", False),
    ("Run Vine Gambit", "红藤秘弈", False),
    ("启用希尔伯特旅馆", "希尔伯特旅馆", False),
)

# 历练分类/副本名单：抄自 ok-sp tasks/training_dungeons.py（2026-12-21）。
TRAINING_DUNGEONS = (
    ("日常筹备", ("实战锻炼", "动机分析", "资金筹集")),
    ("潜质探索", ("燃烧实验", "凝结实验", "电激实验", "重力实验", "辐射实验", "纯化实验", "腐化实验")),
    ("行装整顿", ("狼王的狩猎", "督察的管制", "乱党的骚动", "滚石的炮火")),
    ("手法积累", ("英雄的道路", "护卫的刚韧", "凶手的执意", "亡者的谕示", "救星的援手", "证人的裁决")),
    ("重案回顾", ("永恒与瞬息",)),
)
TRAINING_CATEGORY_OPTIONS = tuple(cat for cat, _names in TRAINING_DUNGEONS)
# 「培养目标」是 ok-sp 历练分类下拉的第一项（本次机器 StaminaTask.json 当前值），
# 其余 5 个分类才是具体副本分类。
TRAINING_GOAL_CATEGORY = "培养目标"
TRAINING_CATEGORY_UI_OPTIONS = (TRAINING_GOAL_CATEGORY,) + TRAINING_CATEGORY_OPTIONS
TRAINING_DUNGEON_OPTIONS = tuple(name for _cat, names in TRAINING_DUNGEONS for name in names)
TRAINING_DUNGEON_LABELS = tuple(
    f"{cat} / {name}" for cat, names in TRAINING_DUNGEONS for name in names
)
# ok-sp tasks/training_goal.py GOAL_FALLBACK_LABELS：培养目标无可刷体力副本时的兜底目标。
# 「自动」用 StaminaTask 已配的基础目标副本（日常筹备副本等，默认实战锻炼）或队列清体力。
TRAINING_GOAL_FALLBACK_AUTO_LABEL = "自动 (队列或日常筹备副本)"
TRAINING_GOAL_FALLBACK_NONE_LABEL = "仅跳过 (不兜底)"
TRAINING_GOAL_FALLBACK_OPTIONS = (
    TRAINING_GOAL_FALLBACK_AUTO_LABEL,
    *TRAINING_DUNGEON_LABELS,
    TRAINING_GOAL_FALLBACK_NONE_LABEL,
)
# ok-sp 的 StaminaTask.json 按分类各存一个副本键（tasks/ui_config.py TRAINING_CATEGORY_DUNGEON_KEYS）。
TRAINING_DUNGEON_KEYS = {
    "日常筹备": "日常筹备副本",
    "潜质探索": "潜质探索副本",
    "行装整顿": "行装整顿副本",
    "手法积累": "手法积累副本",
    "重案回顾": "重案回顾副本",
}
# 历练难度：auto=最高已解锁，或 1-6（ok-sp normalize_difficulty 支持 "1"~"6"/"一阶"~"六阶"）。
TRAINING_DIFFICULTY_OPTIONS = ("auto", "1", "2", "3", "4", "5", "6")
TRAINING_DIFFICULTY_LABELS = ("自动（最高已解锁）", "一阶", "二阶", "三阶", "四阶", "五阶", "六阶")
# 界面/接口沿用 single/double/auto；落盘转 StaminaTask.json 的中文值，从盘上读时反向转回。
TRAINING_MULTIPLIER_OPTIONS = ("single", "double", "auto")
TRAINING_MULTIPLIER_LABELS = ("单倍 x1", "双倍 x2（不够就停）", "自动（够双倍才双倍）")
STAMINA_MULTIPLIER_TO_INTERNAL = {
    "单倍 (30精力)": "single",
    "双倍 (60精力)": "double",
    "自动 (优先双倍)": "auto",
    "single": "single",
    "double": "double",
    "auto": "auto",
    "1": "single",
    "2": "double",
}
STAMINA_MULTIPLIER_TO_UI = {
    "single": "单倍 (30精力)",
    "double": "双倍 (60精力)",
    "auto": "自动 (优先双倍)",
}
# 已迁到 StaminaTask.json 的旧 OneDragonTask 英文训练键（名单对齐 ok-sp
# tasks/ui_config.py `_migrate_stamina_json`）。OneDragonTask 里残留这些键时，
# ok-sp 一条龙 `merged_task_config` 会让 host.config（OneDragonTask）覆盖 StaminaTask
# 的中文值，所以由本适配器写入成功后清掉；Training Difficulty 不在此列（仍由本适配器使用）。
LEGACY_ONEDRAGON_TRAINING_KEYS = (
    "Training Category",
    "Training Dungeon",
    "Training Follow Goal",
    "Training Goal Scope",
    "Training Multiplier",
    "Claim Reward Multiplier",
    "Training Drain All",
    "Training Max Runs",
    "Max Dungeon Runs",
    "Training Stamina Budget",
    "Training Reserve Stamina",
    "Training Queue",
    "Training Repeat In Place",
    "Fight In Dungeon",
    "Training Goal Fallback",
)


def _training_dungeon_category(category: Any) -> str:
    """副本归属分类：培养目标/未知分类按「日常筹备」处理（对齐 ok-sp resolve_stamina_dungeon）。"""
    text = str(category or "").strip()
    return text if text in TRAINING_DUNGEON_KEYS else "日常筹备"


def _default_dungeon(category: str) -> str:
    names = dict(TRAINING_DUNGEONS).get(_training_dungeon_category(category)) or ()
    return names[0] if names else "实战锻炼"


def _ascii_snake(json_key: str) -> str:
    """把 OneDragonTask 的英文键名转成稳定的字段 key 片段。"""
    return json_key.lower().replace(" ", "_")


class OkSpConfigAdapter(JsonConfigAdapter):
    game_key = "silver_palace"
    display_name = "白银之城 / ok-sp"
    app_key = "SilverPalace"
    primary_file = "one_dragon"
    # ok-sp 脚本本体跑在自己的 .venv python 里，认不出进程名：靠 GameAuto 任务登记锁
    script_process_names = ()
    game_process_names = ("SilverPalaceClient-Win64-Shipping.exe",)

    def _resolve_files(self) -> Dict[str, Path]:
        app = app_section(self.app_config, self.app_key)
        module = app.get("module_mode") if isinstance(app.get("module_mode"), dict) else {}
        root_value = (module or {}).get("runtime_root")
        if not root_value:
            raise ConfigError(
                "app_config.json 中 apps.SilverPalace.module_mode.runtime_root 未配置"
            )
        configs = Path(str(root_value)) / "configs"
        return {
            "one_dragon": configs / "OneDragonTask.json",
            "stamina": configs / "StaminaTask.json",
        }

    def _fields(self, data: Dict[str, Any]) -> List[FieldSpec]:
        fields: List[FieldSpec] = [
            # 模块 runner 的「跑完关游戏」：app_config module_mode.close_game。
            # ok-sp 档案默认 False（一条龙跑完停在主世界），缺键按 False 回显。
            # 2026-12-22 归属口径：False 只管「用户自己开着的实例」——本轮由 GameAuto
            # 经启动器拉起的客户端收尾一律关闭（见 controller._settle_leftover_game_window）。
            FieldSpec(
                "module_close_game", "跑完关游戏（模块模式）", "bool", APP_CONFIG_FILE,
                ("apps", self.app_key, "module_mode", "close_game"),
                help=(
                    "ok-sp 模块 runner 跑完一条龙后是否关闭游戏（module_mode.close_game，"
                    "缺省关）；关时本轮由 GameAuto 自己拉起的客户端仍会跑完就关，只有你手动"
                    "开着、被任务接管的实例保留不动"
                ),
                group="onedragon", default=False,
            ),
        ]
        for json_key, label, default in ONEDRAGON_SWITCHES:
            fields.append(FieldSpec(
                "od_" + _ascii_snake(json_key), f"一条龙「{label}」", "bool", "one_dragon",
                (json_key,), help=f"ok-sp OneDragonTask 的 {json_key} 开关",
                group="onedragon", default=default,
            ))
        fields += [
            FieldSpec(
                "training_category", "历练分类", "str", "stamina",
                ("历练分类",), allow_empty=False,
                help="StaminaTask.json 的历练分类：培养目标（自动跟随当前培养目标）或 5 个分类之一",
                options=TRAINING_CATEGORY_UI_OPTIONS, default="日常筹备",
            ),
            FieldSpec(
                "training_dungeon", "历练副本", "str", "stamina",
                ("日常筹备副本",),  # 实际按当前分类读写 <分类>副本（见 _read_value/_apply）
                allow_empty=False,
                help="目标副本名（须属于当前分类；培养目标模式下不生效，按日常筹备读写）",
                options=TRAINING_DUNGEON_OPTIONS, option_labels=TRAINING_DUNGEON_LABELS,
                depends_on=("training_category", TRAINING_CATEGORY_OPTIONS),
                default="实战锻炼",
            ),
            FieldSpec(
                "training_goal_fallback", "培养目标无副本时兜底", "str", "stamina",
                ("无目标兜底副本",), allow_empty=False,
                help=(
                    "历练分类为「培养目标」且当前目标没有可消耗精力的副本（如只剩采集/大世界击败）时："
                    "选「自动」则回退刷已配置的各分类基础副本（默认日常筹备/实战锻炼，或队列）清空体力；"
                    "也可直接指定固定副本，或选「仅跳过」不刷"
                ),
                options=TRAINING_GOAL_FALLBACK_OPTIONS,
                default=TRAINING_GOAL_FALLBACK_AUTO_LABEL,
            ),
            FieldSpec(
                "training_difficulty", "历练难度", "str", "one_dragon",
                ("Training Difficulty",), allow_empty=False,
                help=(
                    "auto=最高已解锁；选具体阶数需开启脚本里的难度切换（未实机取证前保持 "
                    "auto/沿用当前）；仍落 OneDragonTask.json（StaminaTask 中文配置无难度项）"
                ),
                options=TRAINING_DIFFICULTY_OPTIONS, option_labels=TRAINING_DIFFICULTY_LABELS,
                default="auto",
            ),
            FieldSpec(
                "training_multiplier", "领奖倍率", "str", "stamina",
                ("领奖倍率",), allow_empty=False,
                help=(
                    "写 StaminaTask.json 的中文「领奖倍率」（与 ok-sp GUI 同一份）：single=单倍 x1；"
                    "double=双倍 x2（不够就停、不降级）；auto=余额与预算都够双倍才双倍"
                ),
                options=TRAINING_MULTIPLIER_OPTIONS, option_labels=TRAINING_MULTIPLIER_LABELS,
                default="single",
            ),
            FieldSpec(
                "training_drain_all", "清空体力", "bool", "stamina",
                ("清空体力",),
                help="打到不能打为止（忽略最大场次与精力预算；仍遵守领奖倍率、预留精力与周本奖励次数上限）",
                default=False,
            ),
            FieldSpec(
                "training_max_runs", "最大场次", "int", "stamina",
                ("最大场次",), min_value=1, max_value=8,
                help="1-8 场；多场（>1）且未开清空体力时必须填精力预算，否则脚本判非法不发输入",
                default=1,
            ),
            FieldSpec(
                "training_stamina_budget", "精力预算", "int", "stamina",
                ("精力预算",), min_value=0, max_value=240,
                help="本轮精力预算（包含首场，0-240）；仅单场或清空体力时可为 0",
                default=0,
            ),
            FieldSpec(
                "training_reserve_stamina", "预留精力", "int", "stamina",
                ("预留精力",), min_value=0, max_value=240,
                help="每场领奖后余额必须 >= 预留，否则停止（0-240）",
                default=0,
            ),
            FieldSpec(
                "training_queue", "历练队列（可留空）", "str", "stamina",
                ("多副本队列",), allow_empty=True,
                help=(
                    "最多 8 项、每项 1-8 场，如「实战锻炼x2;动机分析x1」或「行装整顿/狼王的狩猎x2」；"
                    "需 StaminaTask.json「高级选项」为 true 才生效"
                ),
                default="",
            ),
            FieldSpec(
                "fight_in_dungeon", "副本内驱动自动战斗", "bool", "stamina",
                ("副本内自动战斗",),
                help="关闭时只等副本倒计时结束回主世界（用于只验证流程）",
                default=True,
            ),
        ]
        return fields

    def _read_value(self, data: Dict[str, Any], spec: FieldSpec) -> Any:
        if spec.file == "stamina":
            stamina = data.get("stamina") if isinstance(data.get("stamina"), dict) else {}
            if spec.key == "training_category":
                raw = str(stamina.get("历练分类") or "").strip()
                if raw in TRAINING_CATEGORY_UI_OPTIONS:
                    return raw
                raise KeyError("历练分类")
            if spec.key == "training_dungeon":
                category = _training_dungeon_category(stamina.get("历练分类"))
                raw = str(stamina.get(TRAINING_DUNGEON_KEYS[category]) or "").strip()
                return raw or _default_dungeon(category)
            if spec.key == "training_multiplier":
                raw = str(stamina.get("领奖倍率") or "").strip()
                if raw in STAMINA_MULTIPLIER_TO_INTERNAL:
                    return STAMINA_MULTIPLIER_TO_INTERNAL[raw]
                raise KeyError("领奖倍率")
            if spec.key == "training_goal_fallback":
                raw = str(stamina.get("无目标兜底副本") or "").strip()
                if raw in ("auto", "自动", ""):
                    return TRAINING_GOAL_FALLBACK_AUTO_LABEL
                if raw in ("none", "skip"):
                    return TRAINING_GOAL_FALLBACK_NONE_LABEL
                if raw in TRAINING_GOAL_FALLBACK_OPTIONS:
                    return raw
                compact = raw.replace(" ", "").replace("／", "/")
                for cat, names in TRAINING_DUNGEONS:
                    for name in names:
                        if compact in (f"{cat}/{name}", name):
                            return f"{cat} / {name}"
                return TRAINING_GOAL_FALLBACK_AUTO_LABEL
        return super()._read_value(data, spec)

    def _apply(self, data: Dict[str, Any], spec: FieldSpec, value: Any) -> None:
        if spec.file == "stamina":
            stamina = data.get("stamina")
            if not isinstance(stamina, dict):
                raise TypeError("StaminaTask.json 不是 JSON 对象")
            if spec.key == "training_multiplier":
                stamina["领奖倍率"] = STAMINA_MULTIPLIER_TO_UI[value]
                return
            if spec.key == "training_dungeon":
                category = _training_dungeon_category(stamina.get("历练分类"))
                names = dict(TRAINING_DUNGEONS).get(category, ())
                if value not in names:
                    raise ConfigError(
                        f"{spec.label}「{value}」不属于分类「{category}」，可选: {', '.join(names)}"
                    )
                stamina[TRAINING_DUNGEON_KEYS[category]] = value
                return
        super()._apply(data, spec, value)

    def write(self, values: Dict[str, Any]) -> Dict[str, Any]:
        # 同批改分类与副本时先落分类，副本才能按新分类校验并写到对应的 <分类>副本 键
        if isinstance(values, dict) and "training_category" in values and "training_dungeon" in values:
            values = {"training_category": values["training_category"], **values}
        result = super().write(values)
        self._strip_legacy_onedragon_training_keys(result)
        return result

    def _strip_legacy_onedragon_training_keys(self, result: Dict[str, Any]) -> None:
        """清理 OneDragonTask.json 里残留的旧英文训练键，保证只有 StaminaTask 一份历练配置源。"""
        path = self._files.get("one_dragon")
        if path is None or not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            return
        if not isinstance(data, dict):
            return
        legacy = [key for key in LEGACY_ONEDRAGON_TRAINING_KEYS if key in data]
        if not legacy:
            return
        backup = self._backup(path)
        for key in legacy:
            data.pop(key, None)
        self._write_json(path, data)
        result.setdefault("backups", []).append(backup)
        LOGGER.info("[刷本配置] %s 清理 OneDragonTask.json 旧历练键: %s", self.display_name, ", ".join(legacy))
