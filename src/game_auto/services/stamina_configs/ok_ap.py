"""蓝色星原 ok-ap 委托刷本配置（JSON）。

pyappify 安装布局下的两个文件：
- data/apps/ok-ap/working/configs/DailyTask.json
  「委托每日」是一键日常里唯一消耗体力的子任务。
- data/apps/ok-ap/working/configs/CommissionDailyTask.json
  「选择委托」决定刷哪个本，「使用游戏内自动战斗」决定由脚本打还是游戏托管。

ok-ap 的委托每日会一直刷到剩余体力不足一次（单次 30/40 体力），
所以这里不暴露次数，只暴露目标与开打方式。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .base import FieldSpec, JsonConfigAdapter, script_root

# 与 ok-ap working/src/tasks/onetime/commission_daily_task.py 的
# COMMISSION_NAME_KEYS 对齐（2026-12-05 实盘读取）。脚本改关卡名时同步这里。
COMMISSION_GROUPS = (
    ("每日委托-基础材料", ("银光闪闪", "结晶萃取", "千锤百炼")),
    ("每日委托-首领挑战", (
        "无惧之战砧", "凋零的挽歌", "温和的雷鸣",
        "深巢梦魇", "林间幻梦", "吞噬之渊", "焚灼之域",
    )),
    ("每日委托-武备获取", (
        "苍雷之卫", "烈炎之佑", "常青之庇", "湍流之守", "丘薮之陲",
        "长风之护", "厚岩之盾", "严寒之屏", "日月之捍", "急炽之御",
    )),
)
COMMISSION_OPTIONS = tuple(
    name for _group, names in COMMISSION_GROUPS for name in names
)
COMMISSION_LABELS = tuple(
    f"{group} / {name}" for group, names in COMMISSION_GROUPS for name in names
)


class OkApConfigAdapter(JsonConfigAdapter):
    game_key = "azur_promilia"
    display_name = "蓝色星原 / ok-ap"
    app_key = "AzurPromilia"
    primary_file = "commission"
    script_process_names = ("ok-ap.exe",)
    game_process_names = ("AzurPromilia.exe",)

    def _resolve_files(self) -> Dict[str, Path]:
        root = script_root(self.app_config, self.app_key)
        base = root / "data" / "apps" / "ok-ap" / "working" / "configs"
        return {
            "daily": base / "DailyTask.json",
            "commission": base / "CommissionDailyTask.json",
        }

    def _fields(self, data: Dict[str, Any]) -> List[FieldSpec]:
        fields: List[FieldSpec] = [
            FieldSpec(
                "home_daily", "一条龙「家园每日」", "bool", "daily", ("家园每日",),
                help="ok-ap DailyTask.json 的家园每日任务开关", group="onedragon",
            ),
            FieldSpec(
                "daily_harvest", "一条龙「每日收菜」", "bool", "daily", ("每日收菜",),
                help="ok-ap DailyTask.json 的每日收菜开关", group="onedragon",
            ),
            FieldSpec(
                "home_orders", "一条龙「一键家园订单」", "bool", "daily", ("一键家园订单",),
                help="ok-ap DailyTask.json 的一键家园订单开关", group="onedragon",
            ),
            FieldSpec(
                "update_inventory", "一条龙「更新背包库存」", "bool", "daily", ("更新背包库存",),
                help="ok-ap DailyTask.json 的更新背包库存开关", group="onedragon",
            ),
        ]
        fields += [
            FieldSpec(
                "enable_commission", "启用「委托每日」", "bool", "daily",
                ("委托每日",),
                help="ok-ap 一键日常里消耗体力刷委托的开关；关闭后日常不刷本",
            ),
            FieldSpec(
                "commission", "委托目标", "str", "commission",
                ("选择委托",), allow_empty=False,
                help="单次消耗 30 体力（基础材料/首领挑战）或 40 体力（武备获取）",
                options=COMMISSION_OPTIONS,
                option_labels=COMMISSION_LABELS,
            ),
            FieldSpec(
                "use_game_auto_combat", "使用游戏内自动战斗", "bool", "commission",
                ("使用游戏内自动战斗",),
                help="关闭时由 ok-ap 自己打；开启后交给游戏内自动战斗并领取奖励",
            ),
        ]
        return fields
