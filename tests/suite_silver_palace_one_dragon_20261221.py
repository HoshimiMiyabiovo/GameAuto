"""2026-12-21 白银之城「一条龙」接入回归。

背景：GameAuto 的 prelaunch_flow（SilverPalaceLauncher）只把客户端进程点起来，
游戏此时常还停在标题页/着色器编译/加载页；ok-sp 的 OneDragonTask 要求主世界开局
（_ensure_main_world 只等 15s）。12-21 在 module_mode 增加 bootstrap_task：
先让 ok-sp LauncherTask 接管已运行游戏进入主世界，再跑一条龙。

本套件锁住：
1. GameAuto 档案接线（task / bootstrap / close_game / 提权 / 超时）；
2. controller 的 bootstrap 编排（先前置、失败短路、无 bootstrap 兼容、总预算）；
3. ok-sp 工程落盘契约（OneDragonTask 注册为任务页首项、配置默认开关、
   run() 步骤顺序与默认开关、管理员门禁）；
4. 本机 app_config 的 module_mode 路径与默认值合并。
"""

import json
import logging
import os
import re
import sys
import types
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from game_auto.games.silver_palace import PROFILE  # noqa: E402
from game_auto.runtime import automation_controller as ac  # noqa: E402
from game_auto.runtime.okww_module_session import ModuleTaskResult  # noqa: E402

FAILS = []
SKIPS = []
LOG = logging.getLogger("silver_palace_one_dragon")
OKSP_ROOT = PROJECT_ROOT.parent / "autoGame" / "ok-sp"

# 一条龙配置页的步骤开关：默认开（前 6 个是已实机跑通的日常）与 12-21 新增默认关。
DEFAULT_ON = (
    "Run Mall Monthly",
    "Run Todo Daily",
    "Claim Mail",
    "Run Estate",
    "Run Stamina",
    "Run Detective Pass",
)
DEFAULT_OFF = (
    "Run Roam Gifts",
    "Run Sign In",
    "Run Estate Dispatch",
    "Run Stage Plan",
    "Run Active Boost",
    "Run Coffee Workshop",
    "Run Vine Gambit",
    "启用希尔伯特旅馆",
)


def check(name, cond, extra=""):
    if cond:
        print(f"  PASS {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {extra}")


def skip(name, reason):
    SKIPS.append(name)
    print(f"  SKIP {name} ({reason})")


def test_profile():
    print("[1] GameAuto 档案接线")
    app = PROFILE.default_app
    module = app.get("module_mode") or {}
    check("script_name=ok-sp", app.get("script_name") == "ok-sp", app.get("script_name"))
    check("prelaunch_flow=SilverPalaceLauncher",
          app.get("prelaunch_flow") == "SilverPalaceLauncher", app.get("prelaunch_flow"))
    check("task=OneDragonTask", module.get("task") == "OneDragonTask", module.get("task"))
    check("bootstrap_task=LauncherTask（先接管到主世界）",
          module.get("bootstrap_task") == "LauncherTask", module.get("bootstrap_task"))
    check("bootstrap_timeout 覆盖着色器编译/加载（>=900s）",
          isinstance(module.get("bootstrap_timeout"), int) and module["bootstrap_timeout"] >= 900,
          module.get("bootstrap_timeout"))
    check("主任务硬超时 1800s", module.get("timeout") == 1800, module.get("timeout"))
    check("close_game=False（一条龙跑完停在主世界）", module.get("close_game") is False,
          module.get("close_game"))
    check("require_admin=True（整条链提权）", module.get("require_admin") is True,
          module.get("require_admin"))
    check("module_mode 默认仍关闭（按需手开）", module.get("enabled") is False,
          module.get("enabled"))
    check("不写死机器路径",
          not module.get("runtime_root") and not module.get("python_exe")
          and not module.get("script_exe"), module)


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def run_task(self, task, *, timeout, close_game):
        self.calls.append((task, timeout, close_game))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_controller():
    controller = ac.AutomationController.__new__(ac.AutomationController)
    controller.logger = LOG
    controller._module_task_result = None
    return controller


def test_bootstrap_helpers():
    print("[2] _module_bootstrap 配置解析")
    resolve = ac.AutomationController._module_bootstrap
    check("未配置 -> 不启用", resolve({"task": "OneDragonTask"}) == ("", 0.0))
    check("空任务名 -> 不启用", resolve({"bootstrap_task": "  "}) == ("", 0.0))
    check("正常配置", resolve({"bootstrap_task": "LauncherTask", "bootstrap_timeout": "1800"})
          == ("LauncherTask", 1800.0))
    check("缺 timeout -> 0（调用方按主任务预算兜底）",
          resolve({"bootstrap_task": "LauncherTask"}) == ("LauncherTask", 0.0))
    check("坏 timeout -> 0",
          resolve({"bootstrap_task": "LauncherTask", "bootstrap_timeout": "abc"})
          == ("LauncherTask", 0.0))


def test_run_module_task_order():
    print("[3] controller 编排：先 bootstrap 再一条龙")
    controller = make_controller()
    session = FakeSession([
        ModuleTaskResult(task="LauncherTask", success=True, duration=12.0),
        ModuleTaskResult(task="OneDragonTask", success=True, duration=60.0),
    ])
    controller._run_module_task(
        session, "白银之城", "OneDragonTask", 1800, False, "LauncherTask", 1800
    )
    check("调用顺序 LauncherTask -> OneDragonTask",
          [call[0] for call in session.calls] == ["LauncherTask", "OneDragonTask"],
          session.calls)
    check("bootstrap 用独立预算且不关游戏", session.calls[0][1:] == (1800, False), session.calls)
    check("主任务用 1800s 且 close_game=False", session.calls[1][1:] == (1800, False), session.calls)
    check("最终结果记主任务",
          controller._module_task_result.task == "OneDragonTask"
          and controller._module_task_result.success is True,
          controller._module_task_result)


def test_bootstrap_failure_short_circuit():
    print("[4] bootstrap 失败短路：不空跑一条龙")
    controller = make_controller()
    session = FakeSession([
        ModuleTaskResult(task="LauncherTask", success=False, error="等待标题页超时"),
    ])
    controller._run_module_task(
        session, "白银之城", "OneDragonTask", 1800, False, "LauncherTask", 1800
    )
    check("只调用一次（主任务未启动）", len(session.calls) == 1, session.calls)
    result = controller._module_task_result
    check("结果判失败", result.success is False, result)
    check("错误标明前置任务与原因",
          "LauncherTask" in result.error and "等待标题页超时" in result.error, result.error)
    check("结果仍挂主任务名（UI/批次按一条龙收口）", result.task == "OneDragonTask", result.task)


def test_bootstrap_stopped():
    print("[5] bootstrap 被用户停止：按 stopped 传播")
    controller = make_controller()
    session = FakeSession([
        ModuleTaskResult(task="LauncherTask", success=False, stopped=True, error="用户停止"),
    ])
    controller._run_module_task(
        session, "白银之城", "OneDragonTask", 1800, False, "LauncherTask", 1800
    )
    result = controller._module_task_result
    check("stopped=True 传播到结果", result.stopped is True and result.success is False, result)


def test_without_bootstrap_compatible():
    print("[6] 未配置 bootstrap 的游戏行为不变")
    controller = make_controller()
    session = FakeSession([ModuleTaskResult(task="DailyTask", success=True, duration=1.0)])
    controller._run_module_task(session, "鸣潮", "DailyTask", 1800, False)
    check("只调用主任务", [call[0] for call in session.calls] == ["DailyTask"], session.calls)
    check("结果正常", controller._module_task_result.success is True,
          controller._module_task_result)


def test_monitor_timeout_includes_bootstrap():
    print("[7] 模块等待总预算 = bootstrap + 主任务")
    controller = make_controller()
    session = FakeSession([])
    session.is_alive = lambda: True
    session.stop_task = lambda: None
    thread = types.SimpleNamespace(is_alive=lambda: True)
    controller._module_session = session
    controller._module_task_thread = thread
    controller._task_abort_requested = lambda: False
    controller._heartbeat = types.SimpleNamespace(beat=lambda: None)
    controller._configured_game_process_name = lambda config: ""
    controller._stop_module_session = lambda: None
    controller._wait_module_thread = lambda *a, **k: None
    controller._kill_related_processes = lambda *a, **k: None
    config = {
        "module_mode": {
            "enabled": True,
            "task": "OneDragonTask",
            "timeout": 30,
            "bootstrap_task": "LauncherTask",
            "bootstrap_timeout": 20,
            "close_game": False,
        },
        "timeouts": {"monitor": 30},
    }
    clock = {"t": 0.0}

    def fake_time():
        return clock["t"]

    def fake_sleep(_seconds):
        clock["t"] += 10

    with mock.patch.object(ac.time, "time", fake_time), mock.patch.object(
        ac.time, "sleep", fake_sleep
    ):
        ok, duration, reason = controller._monitor_module_task(
            "SilverPalace", config, None, runtime_processes={}
        )
    check("超时按 30+20=50s 而不是 30s", duration == 50, (ok, duration, reason))
    check("超时原因 timeout", ok is False and reason == "timeout", (ok, duration, reason))


def _oksp_source(name):
    return (OKSP_ROOT / name).read_text(encoding="utf-8")


def test_oksp_project():
    print("[8] ok-sp 工程契约（一条龙注册 / 配置 / 顺序）")
    if not (OKSP_ROOT / "config.py").is_file():
        skip("ok-sp 工程契约", f"本机没有 {OKSP_ROOT}")
        return
    config_src = _oksp_source("config.py")
    one_dragon_src = _oksp_source("tasks/one_dragon.py")

    onetime = config_src.split('"onetime_tasks":', 1)
    check("config.py 有 onetime_tasks", len(onetime) == 2)
    if len(onetime) == 2:
        first_match = re.search(
            r'^\s*\[\s*"tasks\.[^"]+"\s*,\s*"[^"]+"\s*\]', onetime[1], re.MULTILINE
        )
        first = first_match.group(0).strip() if first_match else ""
        check("任务页首项是一条龙", first.replace("'", '"') == '["tasks.one_dragon", "OneDragonTask"]',
              first)
    check("config.py 注册 OneDragonTask",
          '"tasks.one_dragon", "OneDragonTask"' in config_src)
    check("OneDragonTask.run 要求管理员", "if not is_admin():" in one_dragon_src)

    run_src = one_dragon_src.split("    def run(self):", 1)
    check("one_dragon.py 有 run()", len(run_src) == 2)
    body = run_src[1].split("\n    def ", 1)[0] if len(run_src) == 2 else ""
    positions = {}
    missing = []
    for key in DEFAULT_ON + DEFAULT_OFF:
        # ok-sp 2026-12 起配置键改中文、英文键退为兼容别名：
        # `_cfg_bool("商城月度采购", "Run Mall Monthly", True)`。英文名仍出现在
        # run() 里作兜底，按它的出现位置判顺序即可。
        needle = f'"{key}"'
        index = body.find(needle)
        positions[key] = index
        if index < 0:
            missing.append(key)
    check("run() 覆盖全部日常/可选步骤开关", not missing, missing)
    sequence = (
        "Run Mall Monthly", "Run Todo Daily", "Run Roam Gifts", "Claim Mail",
        "Run Sign In", "Run Estate", "Run Estate Dispatch", "Run Stage Plan",
        "Run Stamina", "Run Active Boost", "Run Detective Pass", "Run Coffee Workshop",
        "Run Vine Gambit", "启用希尔伯特旅馆",
    )
    order = [positions[key] for key in sequence]
    check("步骤顺序：月购→待办→足迹→邮箱→签到→地产→派遣→阶段→历练→补活跃→侦探→咖啡→红藤→旅馆",
          all(a < b for a, b in zip(order, order[1:])), order)

    cfg_path = OKSP_ROOT / "configs" / "OneDragonTask.json"
    if not cfg_path.is_file():
        skip("OneDragonTask.json", "配置未生成")
        return
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        check("OneDragonTask.json 合法", False, exc)
        return
    check("OneDragonTask.json 是对象", isinstance(cfg, dict), type(cfg))
    # 2026-12 ok-sp 改中文配置键（英文键作兼容兜底）。这里用别名表对应回去；
    # 「默认关」的项在新 schema 里是「实验性项目」列表，关闭态就是不在列表里。
    _ZH_ALIAS = {
        "Run Mall Monthly": "商城月度采购",
        "Run Todo Daily": "待办事项",
        "Claim Mail": "邮箱领取",
        "Run Estate": "城市地产收益",
        "Run Stamina": "历练清体力",
        "Run Detective Pass": "侦探行令",
    }
    for key in DEFAULT_ON:
        zh = _ZH_ALIAS.get(key)
        value = cfg.get(zh) if zh else cfg.get(key)
        check(f"默认开：{key}", value is True, value)
    for key in DEFAULT_OFF:
        zh = _ZH_ALIAS.get(key)
        value = cfg.get(zh) if zh else cfg.get(key)
        check(f"默认关：{key}", value is not True, value)
    _experimental = cfg.get("实验性日常项目"), cfg.get("实验性活动项目")
    check("实验性项目默认不掺进日常",
          all(not item for item in _experimental), _experimental)

    check("OneDragonTask.json 不含本机盘符路径",
          re.search(r"[A-Za-z]:[\\/]", cfg_path.read_text(encoding="utf-8")) is None)


def test_local_app_config():
    print("[9] 本机 app_config（可选）")
    if not (PROJECT_ROOT / "app_config.json").is_file():
        skip("本机 module_mode", "app_config.json 不存在（CI）")
        return
    try:
        from game_auto.settings import manager

        data = manager.load()
    except (OSError, ValueError, ImportError) as exc:
        skip("本机 module_mode", f"读不了 app_config: {exc}")
        return
    app = (data.get("apps") or {}).get("SilverPalace") or {}
    module = app.get("module_mode")
    if not isinstance(module, dict) or not module:
        skip("本机 module_mode", "本机尚未填路径")
        return
    check("runtime_name=ok-sp", module.get("runtime_name") == "ok-sp", module.get("runtime_name"))
    check("runtime_root 指向 ok-sp", "ok-sp" in str(module.get("runtime_root") or "").lower(),
          module.get("runtime_root"))
    check("python_exe 指向 .venv", str(module.get("python_exe") or "").lower().endswith("python.exe"),
          module.get("python_exe"))
    check("enabled 是布尔", isinstance(module.get("enabled"), bool), module.get("enabled"))
    check("本机合并后仍带 bootstrap_task=LauncherTask",
          module.get("bootstrap_task") == "LauncherTask", module.get("bootstrap_task"))
    check("本机合并后 bootstrap_timeout=2100",
          module.get("bootstrap_timeout") == 2100, module.get("bootstrap_timeout"))
    check("本机合并后 task=OneDragonTask", module.get("task") == "OneDragonTask",
          module.get("task"))


def main():
    test_profile()
    test_bootstrap_helpers()
    test_run_module_task_order()
    test_bootstrap_failure_short_circuit()
    test_bootstrap_stopped()
    test_without_bootstrap_compatible()
    test_monitor_timeout_includes_bootstrap()
    test_oksp_project()
    test_local_app_config()
    summary = f"{len(FAILS)} failed, {len(SKIPS)} skipped" if FAILS else f"ALL PASS ({len(SKIPS)} skipped)"
    print(f"\n{'FAILED: ' + ', '.join(FAILS) if FAILS else summary}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
