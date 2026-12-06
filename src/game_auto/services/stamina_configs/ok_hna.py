"""因缘精灵 ok-hna 日常活跃/精力作战配置（JSON）。

ok-hna 是独立 ok-script 工程，不在 pyappify 的 data/apps 下；配置文件：
- <module_mode.runtime_root>/configs/DailyActivityTask.json
一条龙 DailyActivityTask 用它决定「消耗精力作战」打什么材料、打几轮，
体力耗尽模式则不看日常进度、体力够一次就打一次。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .base import ConfigError, FieldSpec, JsonConfigAdapter, app_section

# 与 ok-hna tasks/daily.py 的 SHOP_TASK_TITLES 对齐（2026-12-05 实盘读取）。
MATERIAL_OPTIONS = (
    "勤劳致富的仙令",
    "熟能生巧的缘宝",
    "磨炼心志的砺砂",
    "炼心",
    "锻形",
    "聚意",
    "凝魂",
)


class OkHnaConfigAdapter(JsonConfigAdapter):
    game_key = "nexus_anima"
    display_name = "因缘精灵 / ok-hna"
    app_key = "NexusAnima"
    primary_file = "daily"
    extra_process_names = ("NexusAnima.exe",)

    def _resolve_files(self) -> Dict[str, Path]:
        app = app_section(self.app_config, self.app_key)
        module = app.get("module_mode") if isinstance(app.get("module_mode"), dict) else {}
        root_value = (module or {}).get("runtime_root")
        if not root_value:
            raise ConfigError(
                "app_config.json 中 apps.NexusAnima.module_mode.runtime_root 未配置"
            )
        return {"daily": Path(str(root_value)) / "configs" / "DailyActivityTask.json"}

    def _fields(self, data: Dict[str, Any]) -> List[FieldSpec]:
        return [
            FieldSpec(
                "enable_stamina_battle", "启用「消耗精力作战」", "bool", "daily",
                ("消耗精力作战",),
                help="日常目标里有「消耗精力」时，前往勤劳是福打一场",
            ),
            FieldSpec(
                "exhaust_mode", "体力耗尽模式", "bool", "daily",
                ("体力耗尽模式",),
                help="不看日常进度，剩余体力够一次作战就继续打，直到不足为止",
            ),
            FieldSpec(
                "material", "体力材料", "str", "daily",
                ("体力材料",), allow_empty=False,
                help="在勤劳是福里打哪个精力任务；找不到时退回当前页签第一项",
                options=MATERIAL_OPTIONS,
            ),
            FieldSpec(
                "exhaust_max_rounds", "耗尽模式最大轮数", "int", "daily",
                ("耗尽模式最大轮数",), min_value=1, max_value=60,
                help="防止体力读数异常时无限开战",
            ),
            FieldSpec(
                "max_battle_count", "最多战斗次数", "int", "daily",
                ("最多战斗次数",), min_value=1, max_value=10,
                help="单场挑战次数上限；默认 6 次（20 精力/次刚好凑满 120）",
            ),
            FieldSpec(
                "battle_rounds", "作战轮数", "int", "daily",
                ("作战轮数",), min_value=1, max_value=3,
                help="非耗尽模式下最多连打几轮，通常一轮就够",
            ),
            FieldSpec(
                "battle_wait_seconds", "作战等待秒数", "int", "daily",
                ("作战等待秒数",), min_value=120, max_value=1200,
                help="点「开始对决」后等待结算的最长秒数",
            ),
        ]
