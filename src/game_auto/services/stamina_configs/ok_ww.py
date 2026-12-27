"""鸣潮 ok-ww 每日体力任务配置（JSON）。

配置文件：<ok-ww 根>/data/apps/ok-ww/working/configs/DailyTask.json
只暴露 DailyTask 里的刷本目标/序号/材料/梦魇巢穴开关；其余任务配置不动。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .base import APP_CONFIG_FILE, FieldSpec, JsonConfigAdapter, script_root


class OkWwConfigAdapter(JsonConfigAdapter):
    game_key = "wuwa"
    display_name = "鸣潮 / ok-ww"
    app_key = "WutheringWaves"
    primary_file = "daily"
    script_process_names = ("ok-ww.exe",)
    game_process_names = ("Wuthering Waves.exe",)

    def _resolve_files(self) -> Dict[str, Path]:
        root = script_root(self.app_config, self.app_key)
        return {
            "daily": root / "data" / "apps" / "ok-ww" / "working" / "configs" / "DailyTask.json"
        }

    def _fields(self, data: Dict[str, Any]) -> List[FieldSpec]:
        fields: List[FieldSpec] = [
            # 模块模式（headless runner）的「跑完关游戏」：app_config 里 module_mode.close_game，
            # 缺省即代码默认值 True（controller 读 get("close_game", True)），所以 default=True。
            FieldSpec(
                "module_close_game", "跑完关游戏（模块模式）", "bool", APP_CONFIG_FILE,
                ("apps", self.app_key, "module_mode", "close_game"),
                help="ok-ww 模块 runner 跑完一条龙后是否关闭游戏（app_config module_mode.close_game，缺省开）",
                group="onedragon", default=True,
            ),
            FieldSpec(
                "use_echo_box", "一条龙「无音区用共鸣箱」", "bool", "daily",
                ("Use Echo Box for Daily Echo",),
                help="DailyTask.json 的同名开关（无音区每日回声用共鸣箱）",
                group="onedragon",
            ),
            FieldSpec(
                "additional_tasks", "一条龙附加任务（逗号分隔）", "list", "daily",
                ("Additional Tasks to Run After Daily Task",),
                help="每日任务跑完再跑的附加任务名（ok-ww 任务表里的英文名）；留空=不附加",
                options=("Check Weekly Garden", "Merge Echo If discarded > 1000"),
                group="onedragon",
            ),
        ]
        fields += [
            FieldSpec(
                "which_to_farm", "每日刷什么", "str", "daily", ("Which to Farm",),
                help="ok-ww DailyTask 的三种每日目标；切换后只显示相关参数",
                allow_empty=False,
                options=("Tacet Suppression", "Forgery Challenge", "Simulation Challenge"),
                option_labels=(
                    "无音区（Tacet Suppression）",
                    "锻造挑战（Forgery Challenge）",
                    "模拟领域（Simulation Challenge）",
                ),
            ),
            FieldSpec(
                "tacet_index", "无音区序号", "int", "daily",
                ("Which Tacet Suppression to Farm",), min_value=0, max_value=99,
                help="选「无音区」时生效；游戏 F2 列表里从 1 开始数",
                options=tuple(str(i) for i in range(1, 11)),
                depends_on=("which_to_farm", ("Tacet Suppression",)),
            ),
            FieldSpec(
                "forgery_index", "锻造挑战序号", "int", "daily",
                ("Which Forgery Challenge to Farm",), min_value=0, max_value=99,
                help="选「锻造挑战」时生效；游戏 F2 列表里从 1 开始数",
                options=tuple(str(i) for i in range(1, 11)),
                depends_on=("which_to_farm", ("Forgery Challenge",)),
            ),
            FieldSpec(
                "material", "模拟领域材料", "str", "daily",
                ("Material Selection",), allow_empty=False,
                help="选「模拟领域」时生效",
                options=("Resonator EXP", "Weapon EXP", "Shell Credit"),
                option_labels=(
                    "角色经验（Resonator EXP）",
                    "武器经验（Weapon EXP）",
                    "贝币（Shell Credit）",
                ),
                depends_on=("which_to_farm", ("Simulation Challenge",)),
            ),
            FieldSpec(
                "nightmare_nest", "顺便刷梦魇巢穴", "bool", "daily",
                ("Farm Nightmare Nest for Daily Echo",),
                help="勾选后每日任务会额外刷梦魇巢穴（每日回响）",
            ),
        ]
        return fields
