"""终末地 ok-ef 体力刷本配置（JSON）。

配置文件：
- data/apps/ok-ef/working/configs/DailyBattleTask.json（刷哪个本/档位/次数/队伍）
- data/apps/ok-ef/working/configs/DailyTask.json（战斗任务里是否启用「刷体力」）
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List

from .base import FieldSpec, JsonConfigAdapter, script_root

LOGGER = logging.getLogger("GameAutomation.StaminaConfig")

STAMINA_TASK_NAME = "刷体力"

# ok-ef DailyTask.json 的任务分组里可开关的常见子任务（2026-12-21 实盘核对）。
# 每组是「列表成员开关」：勾选=把任务名写进该组列表，取消=从列表移除。
# 「刷体力」已有独立的 enable_stamina 字段，这里不重复。
ONEDRAGON_TASKS = (
    ("帝江号任务", "送礼", "帝江号"),
    ("帝江号任务", "帝江号收菜", "帝江号"),
    ("其他任务", "收邮件", "其他"),
    ("其他任务", "清理基质", "其他"),
    ("其他任务", "转交运送委托", "其他"),
    ("其他任务", "地区建设", "其他"),
    ("其他任务", "环境监测", "其他"),
    ("其他任务", "造装备", "其他"),
    ("其他任务", "收信用", "其他"),
    ("其他任务", "买信用商店", "其他"),
    ("战斗任务", "演算", "战斗"),
    ("奖励任务", "活动奖励", "奖励"),
    ("奖励任务", "日常奖励", "奖励"),
    ("农牧任务", "农牧相关", "农牧"),
)
ONEDRAGON_TASK_KEY_PREFIX = "ef_task:"

# 需要额外提醒的开关：这两个在 ok-ef 里默认关闭（清理基质会分解库存不可回滚）。
ONEDRAGON_TASK_NOTES = {
    "清理基质": "重点：分解未上锁武器基质，库存不可回滚；ok-ef 默认关闭",
    "环境监测": "逐观察点拍照，需地图导航；ok-ef 默认关闭",
}


class OkEfConfigAdapter(JsonConfigAdapter):
    game_key = "endfield"
    display_name = "终末地 / ok-ef"
    app_key = "ArknightsEndfield"
    primary_file = "battle"
    extra_process_names = ("ok-ef.exe", "Endfield.exe")

    def _resolve_files(self) -> Dict[str, Path]:
        root = script_root(self.app_config, self.app_key)
        base = root / "data" / "apps" / "ok-ef" / "working" / "configs"
        return {
            "battle": base / "DailyBattleTask.json",
            "daily": base / "DailyTask.json",
        }

    def _stage_options(self) -> tuple:
        """从 ok-ef 自己的 world_map.json 读副本名，避免硬编码落后于脚本版本。"""
        world = self._files["battle"].parent.parent / "assets" / "data" / "world_map.json"
        try:
            data = json.loads(world.read_text(encoding="utf-8-sig"))
            stages = data.get("stages_dict") or {}
            names: List[str] = []
            for value in stages.values():
                if isinstance(value, list):
                    names.extend(str(x) for x in value)
                elif isinstance(value, dict):
                    names.extend(str(x) for x in value)
            if names:
                return tuple(dict.fromkeys(names))
        except Exception as exc:
            LOGGER.debug("[刷本配置] 读取 ok-ef 关卡选项失败，使用内置列表: %s", exc)
        return (
            "D96钢", "超距辉映管", "快子遴捡晶格", "象限拟合液", "三相纳米片",
            "枢纽区", "源石研究园", "试验园区", "矿脉源区", "供能高地",
        )

    def _fields(self, data: Dict[str, Any]) -> List[FieldSpec]:
        fields: List[FieldSpec] = [
            FieldSpec(
                "exit_after_task", "跑完关游戏（Exit After Task）", "bool", "daily",
                ("Exit After Task",),
                help="ok-ef 一条龙结束后退出游戏/脚本（DailyTask.json 的 Exit After Task）",
                group="onedragon",
            ),
        ]
        for group_name, task_name, short in ONEDRAGON_TASKS:
            fields.append(FieldSpec(
                f"{ONEDRAGON_TASK_KEY_PREFIX}{group_name}:{task_name}",
                f"一条龙「{task_name}」",
                "bool", "daily", (group_name,),
                help=f"ok-ef DailyTask 的「{group_name}」列表成员开关（{short}类）"
                + (f"；{ONEDRAGON_TASK_NOTES[task_name]}" if task_name in ONEDRAGON_TASK_NOTES else ""),
                group="onedragon",
            ))
        fields += [
            FieldSpec(
                "enable_stamina", "启用「刷体力」任务", "bool", "daily",
                ("战斗任务",), help="对应 DailyTask.json 战斗任务列表里的「刷体力」",
            ),
            FieldSpec(
                "stamina_instance", "体力本", "str", "battle", ("体力本",),
                help="来自 ok-ef 的 world_map 副本表", allow_empty=False,
                options=self._stage_options(),
            ),
            FieldSpec(
                "stamina_tier", "奖励档位", "str", "battle",
                ("体力本奖励档位",), help="保持当前 / 低阶 / 高阶",
                allow_empty=False,
                options=("保持当前", "低阶", "高阶"),
            ),
            FieldSpec(
                "use_limited_stamina", "消耗限时体力药", "bool", "battle",
                ("消耗限时体力药",),
            ),
            FieldSpec(
                "extra_farm_count", "刷完后继续次数", "int", "battle",
                ("体力刷完后继续刷取次数",), min_value=0, max_value=999,
            ),
            FieldSpec(
                "team", "指定队伍编号", "str", "battle",
                ("指定的队伍编号",), help="不换队伍 / 1-5",
                allow_empty=False,
                options=("不换队伍", "1", "2", "3", "4", "5"),
            ),
        ]
        return fields

    def _read_value(self, data: Dict[str, Any], spec: FieldSpec) -> Any:
        if spec.key == "enable_stamina":
            tasks = (data.get("daily") or {}).get("战斗任务") or []
            return STAMINA_TASK_NAME in [str(x) for x in tasks]
        if spec.key.startswith(ONEDRAGON_TASK_KEY_PREFIX):
            _, group_name, task_name = spec.key.split(":", 2)
            tasks = (data.get("daily") or {}).get(group_name) or []
            return task_name in [str(x) for x in tasks]
        return super()._read_value(data, spec)

    def _apply(self, data: Dict[str, Any], spec: FieldSpec, value: Any) -> None:
        if spec.key == "enable_stamina":
            daily = data.get("daily")
            if not isinstance(daily, dict):
                raise KeyError("DailyTask.json 根节点不是对象")
            tasks = daily.setdefault("战斗任务", [])
            if not isinstance(tasks, list):
                raise TypeError("战斗任务 不是列表")
            tasks[:] = [x for x in tasks if str(x) != STAMINA_TASK_NAME]
            if value:
                tasks.append(STAMINA_TASK_NAME)
            return
        if spec.key.startswith(ONEDRAGON_TASK_KEY_PREFIX):
            _, group_name, task_name = spec.key.split(":", 2)
            daily = data.get("daily")
            if not isinstance(daily, dict):
                raise KeyError("DailyTask.json 根节点不是对象")
            tasks = daily.setdefault(group_name, [])
            if not isinstance(tasks, list):
                raise TypeError(f"{group_name} 不是列表")
            tasks[:] = [x for x in tasks if str(x) != task_name]
            if value:
                tasks.append(task_name)
            return
        super()._apply(data, spec, value)
