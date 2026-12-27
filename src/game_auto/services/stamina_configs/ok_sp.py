"""白银之城 ok-sp 一条龙配置（JSON）。

ok-sp 是独立 ok-script 3.0.13 工程（`<ProjectsRoot>\\autoGame\\ok-sp`），
不在 pyappify 的 data/apps 下；配置文件：
- `<module_mode.runtime_root>/configs/OneDragonTask.json`

一条龙（OneDragonTask）的步骤开关、历练（刷本/体力）参数都在这一份 JSON 里；
模块 runner 的「跑完关游戏」落在 app_config 的 module_mode.close_game。

字段对齐 ok-sp `tasks/one_dragon.py` 的 ONEDRAGON_DEFAULT_CONFIG（2026-12-21 实盘配置
读取）与 `tasks/training_plan.py` / `tasks/training_dungeons.py` 的历练配置常量；
脚本改常量名/增删关卡时同步这里。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .base import APP_CONFIG_FILE, ConfigError, FieldSpec, JsonConfigAdapter, app_section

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
TRAINING_DUNGEON_OPTIONS = tuple(name for _cat, names in TRAINING_DUNGEONS for name in names)
TRAINING_DUNGEON_LABELS = tuple(
    f"{cat} / {name}" for cat, names in TRAINING_DUNGEONS for name in names
)
# 历练难度：auto=最高已解锁，或 1-6（ok-sp normalize_difficulty 支持 "1"~"6"/"一阶"~"六阶"）。
TRAINING_DIFFICULTY_OPTIONS = ("auto", "1", "2", "3", "4", "5", "6")
TRAINING_DIFFICULTY_LABELS = ("自动（最高已解锁）", "一阶", "二阶", "三阶", "四阶", "五阶", "六阶")
TRAINING_MULTIPLIER_OPTIONS = ("single", "double", "auto")
TRAINING_MULTIPLIER_LABELS = ("单倍 x1", "双倍 x2（不够就停）", "自动（够双倍才双倍）")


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
        return {"one_dragon": Path(str(root_value)) / "configs" / "OneDragonTask.json"}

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
                "training_category", "历练分类", "str", "one_dragon",
                ("Training Category",), allow_empty=False,
                help="进哪个分类的历练页（改分类/副本/预算/倍率/队列任一项即走增强历练链路）",
                options=TRAINING_CATEGORY_OPTIONS, default="日常筹备",
            ),
            FieldSpec(
                "training_dungeon", "历练副本", "str", "one_dragon",
                ("Training Dungeon",), allow_empty=False,
                help="目标副本名（须属于所选分类）",
                options=TRAINING_DUNGEON_OPTIONS, option_labels=TRAINING_DUNGEON_LABELS,
                default="实战锻炼",
            ),
            FieldSpec(
                "training_difficulty", "历练难度", "str", "one_dragon",
                ("Training Difficulty",), allow_empty=False,
                help="auto=最高已解锁；选具体阶数需开启脚本里的难度切换（未实机取证前保持 auto/沿用当前）",
                options=TRAINING_DIFFICULTY_OPTIONS, option_labels=TRAINING_DIFFICULTY_LABELS,
                default="auto",
            ),
            FieldSpec(
                "training_multiplier", "领奖倍率", "str", "one_dragon",
                ("Training Multiplier",), allow_empty=False,
                help="single=单倍 x1；double=双倍 x2（不够就停、不降级）；auto=余额与预算都够双倍才双倍",
                options=TRAINING_MULTIPLIER_OPTIONS, option_labels=TRAINING_MULTIPLIER_LABELS,
                default="single",
            ),
            FieldSpec(
                "training_max_runs", "最大场次", "int", "one_dragon",
                ("Training Max Runs",), min_value=1, max_value=8,
                help="1-8 场；多场（>1）必须填精力预算，否则脚本判非法不发输入",
                default=1,
            ),
            FieldSpec(
                "training_stamina_budget", "精力预算", "int", "one_dragon",
                ("Training Stamina Budget",), min_value=0, max_value=240,
                help="本轮精力预算（包含首场，0-240）；仅单场时可为 0（不设预算上限）",
                default=0,
            ),
            FieldSpec(
                "training_reserve_stamina", "预留精力", "int", "one_dragon",
                ("Training Reserve Stamina",), min_value=0, max_value=240,
                help="每场领奖后余额必须 >= 预留，否则停止（0-240）",
                default=0,
            ),
            FieldSpec(
                "training_queue", "历练队列（可留空）", "str", "one_dragon",
                ("Training Queue",), allow_empty=True,
                help="最多 8 项、每项 1-8 场，如「实战锻炼x2;动机分析x1」或「行装整顿/狼王的狩猎x2」",
                default="",
            ),
            FieldSpec(
                "fight_in_dungeon", "副本内驱动自动战斗", "bool", "one_dragon",
                ("Fight In Dungeon",),
                help="关闭时只等副本倒计时结束回主世界（用于只验证流程）",
                default=True,
            ),
        ]
        return fields
