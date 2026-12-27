"""异环 ok-nte 每日活跃/体力任务配置（JSON）。

配置文件：data/apps/ok-nte/working/configs/DailyRoutineTaskConfigs.json
一条龙 DailyRoutineTask 使用这里的 daily_anomaly 配置耗尽体力目标。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .base import FieldSpec, JsonConfigAdapter, script_root


class OkNteConfigAdapter(JsonConfigAdapter):
    game_key = "nte"
    display_name = "异环 / ok-nte"
    app_key = "NevernessToEverness"
    primary_file = "routine"
    script_process_names = ("ok-nte.exe",)
    game_process_names = ("HTGame.exe",)

    def _resolve_files(self) -> Dict[str, Path]:
        root = script_root(self.app_config, self.app_key)
        configs = root / "data" / "apps" / "ok-nte" / "working" / "configs"
        files = {"routine": configs / "DailyRoutineTaskConfigs.json"}
        daily = configs / "DailyTask.json"
        if daily.is_file():
            files["daily"] = daily
        return files

    def _fields(self, data: Dict[str, Any]) -> List[FieldSpec]:
        prefix = ("daily_anomaly",)
        fields: List[FieldSpec] = []
        if "daily" in self._files:
            # 一条龙（DailyTask）的总开关/领取开关：默认值取脚本当前配置，不存在的键不生成
            daily = data.get("daily") or {}
            if "Exit After Task" in daily:
                fields.append(FieldSpec(
                    "exit_after_task", "跑完关游戏（Exit After Task）", "bool", "daily",
                    ("Exit After Task",),
                    help="ok-nte 一条龙结束后退出游戏/脚本", group="onedragon",
                ))
            claim = (data.get("routine") or {}).get("daily_claim")
            if isinstance(claim, dict):
                for key, label in (
                    ("邮件", "领取邮件"),
                    ("活跃度奖励", "领取活跃度奖励"),
                    ("环期任务奖励", "领取环期任务奖励"),
                ):
                    if key in claim:
                        fields.append(FieldSpec(
                            "daily_claim_" + {"邮件": "mail", "活跃度奖励": "activity",
                                             "环期任务奖励": "period"}[key],
                            f"一条龙「{label}」", "bool", "routine", ("daily_claim", key),
                            help="ok-nte 一条龙 DailyClaimTask 的领取开关", group="onedragon",
                        ))
        fields += [
            FieldSpec(
                "stamina_cost", "目标消耗体力", "int", "routine",
                prefix + ("目标消耗体力",), min_value=0, max_value=999,
            ),
            FieldSpec(
                "task_type", "任务类型", "str", "routine",
                prefix + ("任务类型",), allow_empty=False,
                options=("经验与甲硬币", "异能升级材料", "弧盘突破材料", "空幕"),
            ),
            FieldSpec(
                "reward_target", "具体奖励目标", "str", "routine",
                prefix + ("具体奖励目标",), allow_empty=False,
                help="仅「经验与甲硬币」任务使用",
                options=("角色经验", "弧盘经验", "甲硬币"),
            ),
            FieldSpec(
                "material_index", "异能材料序号", "int", "routine",
                prefix + ("异能材料序号",), min_value=1, max_value=5,
                options=tuple(str(i) for i in range(1, 6)),
            ),
            FieldSpec(
                "disc_index", "弧盘材料序号", "int", "routine",
                prefix + ("弧盘材料序号",), min_value=1, max_value=5,
                options=tuple(str(i) for i in range(1, 6)),
            ),
            FieldSpec(
                "hollow_index", "空幕序号", "int", "routine",
                prefix + ("空幕序号",), min_value=1, max_value=6,
                options=tuple(str(i) for i in range(1, 7)),
            ),
        ]
        return fields
