# -*- coding: utf-8 -*-
"""刷本配置第三期（蓝色星原 ok-ap / 因缘精灵 ok-hna）回归（2026-12-05）。

全部用临时目录里的合成配置，不碰真实脚本配置。锁定：
1. ok-ap 从 app_config 的 launcher 推 pyappify 布局，读 DailyTask +
   CommissionDailyTask 两个文件；委托目标下拉与脚本关卡表一致；
2. ok-hna 从 module_mode.runtime_root 推 configs/DailyActivityTask.json，
   缺少 runtime_root 时明确报错而不是猜路径；
3. 写入只改白名单字段、写前备份、未知字段/非法枚举/越界 int/运行中一律拒绝；
4. 注册表包含两个新适配器。

跑法：.venv\\Scripts\\python.exe tests\\suite_stamina_configs_okap_okhna_20261205.py
"""

import json
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()

from game_auto.services.stamina_configs import base as stamina_base  # noqa: E402
from game_auto.services.stamina_configs.base import ConfigError  # noqa: E402
from game_auto.services.stamina_configs.ok_ap import (  # noqa: E402
    COMMISSION_OPTIONS,
    OkApConfigAdapter,
)
from game_auto.services.stamina_configs.ok_hna import (  # noqa: E402
    MATERIAL_OPTIONS,
    OkHnaConfigAdapter,
)
from game_auto.services.stamina_configs.registry import ADAPTER_CLASSES  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
    return path


def test_ok_ap(tmp: Path):
    print("[1] 蓝色星原 ok-ap 读取/写入/校验")
    root = tmp / "okap"
    base = root / "data" / "apps" / "ok-ap" / "working" / "configs"
    daily = _write(base / "DailyTask.json", {
        "多账户模式": False,
        "账号列表": "\n",
        "家园每日": True,
        "委托每日": True,
        "每日收菜": True,
        "生成汇总文件": True,
        "自动打开汇总文件": False,
    })
    commission = _write(base / "CommissionDailyTask.json", {
        "选择委托": "银光闪闪",
        "使用游戏内自动战斗": False,
    })
    app_cfg = {"apps": {"AzurPromilia": {"launcher": str(root / "ok-ap.exe")}}}
    adapter = OkApConfigAdapter(app_config=app_cfg)
    adapter.running_reason = lambda: ""
    obj = adapter.read()
    values = obj["values"]
    check("路径按 pyappify 布局解析", Path(obj["files"]["daily"]) == daily, obj["files"])
    check("读取委托每日开关", values.get("enable_commission") is True, values)
    check("读取委托目标", values.get("commission") == "银光闪闪", values)
    check("读取游戏内自动战斗", values.get("use_game_auto_combat") is False, values)
    target_field = next(f for f in obj["fields"] if f["key"] == "commission")
    check("委托下拉含脚本全部 20 个关卡", len(target_field["options"]) == 20,
          len(target_field["options"]))
    check("委托下拉与 ok-ap 关卡表一致",
          set(target_field["options"]) == set(COMMISSION_OPTIONS), target_field["options"])
    check("下拉标签带分组与当前值",
          any("武备获取" in label and "苍雷之卫" in label
              for label in target_field["option_labels"]), target_field["option_labels"])

    stamina_base.CONFIG_BACKUP_DIR = tmp / "backups_okap"
    result = adapter.write({
        "enable_commission": False,
        "commission": "苍雷之卫",
        "use_game_auto_combat": True,
    })
    saved_daily = json.loads(daily.read_text(encoding="utf-8-sig"))
    saved_commission = json.loads(commission.read_text(encoding="utf-8-sig"))
    check("写入成功", result.get("ok") is True, result)
    check("已备份", bool(result.get("backups")) and all(
        Path(p).is_file() for p in result["backups"]), result.get("backups"))
    check("委托每日已关闭", saved_daily.get("委托每日") is False, saved_daily)
    check("同文件无关字段保持原样",
          saved_daily.get("家园每日") is True and saved_daily.get("每日收菜") is True,
          saved_daily)
    check("委托目标已写入", saved_commission.get("选择委托") == "苍雷之卫", saved_commission)
    check("自动战斗开关已写入", saved_commission.get("使用游戏内自动战斗") is True,
          saved_commission)

    try:
        adapter.write({"not_a_field": 1})
        check("未知字段被拒绝", False)
    except ConfigError:
        check("未知字段被拒绝", True)
    try:
        adapter.write({"commission": "不存在的委托"})
        check("下拉外的委托被拒绝", False)
    except ConfigError:
        check("下拉外的委托被拒绝", True)

    adapter.running_reason = lambda: "ok-ap.exe 正在运行"
    before = daily.read_text(encoding="utf-8")
    try:
        adapter.write({"enable_commission": True})
        check("运行中拒绝写入", False)
    except ConfigError:
        check("运行中拒绝写入", daily.read_text(encoding="utf-8") == before)

    try:
        OkApConfigAdapter(app_config={"apps": {"AzurPromilia": {}}}).read()
        check("缺少 launcher 时报错", False)
    except ConfigError:
        check("缺少 launcher 时报错", True)


def test_ok_hna(tmp: Path):
    print("[2] 因缘精灵 ok-hna 读取/写入/校验")
    root = tmp / "okhna"
    daily = _write(root / "configs" / "DailyActivityTask.json", {
        "消耗精力作战": True,
        "体力耗尽模式": True,
        "耗尽模式最大轮数": 20,
        "体力材料": "勤劳致富的仙令",
        "最多战斗次数": 6,
        "作战轮数": 1,
        "作战等待秒数": 600,
        "日常后领取福利": True,
    })
    app_cfg = {"apps": {"NexusAnima": {
        "launcher": str(tmp / "Nexus Anima" / "NexusAnima.exe"),
        "module_mode": {"enabled": True, "runtime_root": str(root)},
    }}}
    adapter = OkHnaConfigAdapter(app_config=app_cfg)
    adapter.running_reason = lambda: ""
    obj = adapter.read()
    values = obj["values"]
    check("路径按 module_mode.runtime_root 解析", Path(obj["files"]["daily"]) == daily,
          obj["files"])
    check("读取消耗精力作战", values.get("enable_stamina_battle") is True, values)
    check("读取体力耗尽模式", values.get("exhaust_mode") is True, values)
    check("读取体力材料", values.get("material") == "勤劳致富的仙令", values)
    check("读取耗尽最大轮数", values.get("exhaust_max_rounds") == 20, values)
    check("读取最多战斗次数", values.get("max_battle_count") == 6, values)
    check("读取作战轮数", values.get("battle_rounds") == 1, values)
    check("读取作战等待秒数", values.get("battle_wait_seconds") == 600, values)
    material_field = next(f for f in obj["fields"] if f["key"] == "material")
    check("体力材料下拉与 ok-hna 常量一致",
          tuple(material_field["options"]) == MATERIAL_OPTIONS, material_field["options"])

    stamina_base.CONFIG_BACKUP_DIR = tmp / "backups_okhna"
    result = adapter.write({
        "enable_stamina_battle": False,
        "exhaust_max_rounds": 5,
        "material": "炼心",
        "battle_rounds": 2,
    })
    saved = json.loads(daily.read_text(encoding="utf-8-sig"))
    check("写入成功", result.get("ok") is True, result)
    check("已备份", bool(result.get("backups")) and all(
        Path(p).is_file() for p in result["backups"]), result.get("backups"))
    check("只改目标值",
          saved.get("消耗精力作战") is False and saved.get("耗尽模式最大轮数") == 5
          and saved.get("体力材料") == "炼心" and saved.get("作战轮数") == 2, saved)
    check("无关字段保持原样",
          saved.get("日常后领取福利") is True and saved.get("体力耗尽模式") is True, saved)

    for key, bad in (("exhaust_max_rounds", 61), ("max_battle_count", 0),
                     ("battle_wait_seconds", 60)):
        try:
            adapter.write({key: bad})
            check(f"越界 int 被拒绝（{key}={bad}）", False)
        except ConfigError:
            check(f"越界 int 被拒绝（{key}={bad}）", True)
    try:
        adapter.write({"material": "不存在的材料"})
        check("下拉外的材料被拒绝", False)
    except ConfigError:
        check("下拉外的材料被拒绝", True)

    try:
        OkHnaConfigAdapter(app_config={"apps": {"NexusAnima": {}}}).read()
        check("缺少 runtime_root 时明确报错", False)
    except ConfigError as exc:
        check("缺少 runtime_root 时明确报错", "runtime_root" in str(exc), str(exc))

    adapter.running_reason = lambda: "NexusAnima.exe 正在运行"
    before = daily.read_text(encoding="utf-8")
    try:
        adapter.write({"enable_stamina_battle": True})
        check("运行中拒绝写入", False)
    except ConfigError:
        check("运行中拒绝写入", daily.read_text(encoding="utf-8") == before)


def test_registry():
    print("[3] 注册表")
    keys = {cls.game_key for cls in ADAPTER_CLASSES}
    check("注册表含 10 个适配器", len(ADAPTER_CLASSES) == 10, str(keys))
    check("注册 azur_promilia", "azur_promilia" in keys)
    check("注册 nexus_anima", "nexus_anima" in keys)


def main():
    with tempfile.TemporaryDirectory() as temp:
        tmp = Path(temp)
        test_ok_ap(tmp)
        test_ok_hna(tmp)
        test_registry()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
