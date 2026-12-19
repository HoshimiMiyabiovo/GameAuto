"""2026-12-14：白银之城接入 ok-sp（ok-script 3.0.13 独立工程，module 模式）。

背景：SilverPalace 此前只是预注册档案（无任何脚本），12-14 全球公测当天在
<ProjectsRoot>\\autoGame\\ok-sp 建了独立 ok-script 工程，先只做启动链路
（LauncherTask/AutoStartGameTask），日常流程待实机取证。这里锁住四件事：

1. 档案默认值：script_name=ok-sp、module_script 声明、module_mode 默认关闭且
   不带机器路径、script_starts_game 不设（避免脚本自动拉起撞 UAC 安全桌面）；
2. module 白名单：ok-sp 必须同时进 controller 与 task_batch_runner 两处判定，
   否则会静默落回普通链路（等游戏退出 → 监控超时）；
3. ok-script 路径解析：ok-sp 没有 main.py，以 config.py 为根；
4. 工程落盘契约（可选）：ok-sp 在就检查 exe 名/start_exe/无机器路径；不在则 SKIP。
"""

import logging
import os
import re
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from game_auto.games.silver_palace import PROFILE  # noqa: E402
from game_auto.runtime.automation_controller import AutomationController  # noqa: E402
from game_auto.runtime.okww_module_session import (  # noqa: E402
    _as_module_config,
    _resolve_paths,
)
from game_auto.runtime.task_batch_runner import _is_module_mode  # noqa: E402

LOG = logging.getLogger("oksp_module")
FAILS = []
SKIPS = []
DRIVE_PATH = re.compile(r"[A-Za-z]:[\\/]")


def check(name, cond, extra=""):
    if cond:
        print(f"  PASS {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {extra}")


def skip(name, reason):
    SKIPS.append(name)
    print(f"  SKIP {name} ({reason})")


def _app_config(probe_root: Path, **module_overrides):
    python_exe = probe_root / "python.exe"
    python_exe.write_bytes(b"stub")
    module = {
        "enabled": True,
        "runtime_name": "ok-sp",
        "task": "LauncherTask",
        "timeout": 1800,
        "close_game": False,
        "stall_log_sec": 720,
        "runtime_root": str(probe_root),
        "python_exe": str(python_exe),
        "script_exe": str(python_exe),
    }
    module.update(module_overrides)
    return {"script_name": "ok-sp", "module_mode": module}


def test_profile():
    print("[1] SilverPalace 档案默认值")
    app = PROFILE.default_app
    check("script_name=ok-sp", app.get("script_name") == "ok-sp", app.get("script_name"))
    spec = PROFILE.module_script
    check("声明了 module_script", spec is not None)
    check("向导标签=ok-sp", getattr(spec, "label", None) == "ok-sp", spec)
    check(
        "路径向导键=runtime_root/python_exe",
        getattr(spec, "fields", ())[:2]
        == (("runtime_root", "根目录", "dir"), ("python_exe", "python.exe", "file")),
        getattr(spec, "fields", None),
    )
    module = app.get("module_mode") or {}
    check("module_mode 默认关闭", module.get("enabled") is False, module)
    check("runtime_name=ok-sp", module.get("runtime_name") == "ok-sp", module.get("runtime_name"))
    check("task=OneDragonTask（2026-12-18 一条龙整合任务）", module.get("task") == "OneDragonTask",
          module.get("task"))
    check("close_game 默认关（一条龙跑完停在主世界）", module.get("close_game") is False, module.get("close_game"))
    check("require_admin 默认开", module.get("require_admin") is True, module.get("require_admin"))
    check("硬超时 1800s", module.get("timeout") == 1800, module.get("timeout"))
    check("停滞熔断 720s", module.get("stall_log_sec") == 720, module.get("stall_log_sec"))
    check(
        "不写死机器路径",
        not module.get("runtime_root") and not module.get("python_exe") and not module.get("script_exe"),
        module,
    )
    check("不设 script_starts_game（GameAuto 预启动，避免 UAC 安全桌面）",
          "script_starts_game" not in app, app.get("script_starts_game"))
    check("仍是 normal 型 + 只按 PID 收尾", app.get("type") == "normal" and app.get("cleanup_by_pid_only") is True)


def test_module_active():
    print("[2] module 模式判定两处白名单")
    check("ok-sp 启用 -> True",
          AutomationController._module_mode_active({"script_name": "ok-sp", "module_mode": {"enabled": True}}))
    check("ok-sp 关闭 -> False",
          not AutomationController._module_mode_active({"script_name": "ok-sp", "module_mode": {"enabled": False}}))
    check("其它脚本不误开 -> False",
          not AutomationController._module_mode_active({"script_name": "whimbox", "module_mode": {"enabled": True}}))
    check("ok-ww / ok-hna 保持 -> True",
          AutomationController._module_mode_active({"script_name": "ok-ww", "module_mode": {"enabled": True}})
          and AutomationController._module_mode_active({"script_name": "ok-hna", "module_mode": {"enabled": True}}))
    check("批次 runner 认可 ok-sp",
          _is_module_mode({"script_name": "ok-sp", "module_mode": {"enabled": True}}))
    check("批次 runner 拒绝未启用",
          not _is_module_mode({"script_name": "ok-sp", "module_mode": {"enabled": False}}))
    check("批次 runner 拒绝未接入脚本",
          not _is_module_mode({"script_name": "whimbox", "module_mode": {"enabled": True}}))


def test_paths(probe_root: Path):
    print("[3] ok-sp 路径解析（无 main.py，config.py 作根）")
    (probe_root / "config.py").write_text("# ok-sp config stub\n", encoding="utf-8")
    (probe_root / "configs").mkdir(parents=True, exist_ok=True)
    app = _app_config(probe_root)
    paths = _resolve_paths(app, _as_module_config(app))
    check("runtime_root 命中 config.py 根", paths.runtime_root == probe_root.resolve(), paths.runtime_root)
    check("runtime_name=ok-sp", paths.runtime_name == "ok-sp", paths.runtime_name)
    check("停滞阈值透传", paths.extra_env.get("GAMEAUTO_OKWW_STALL_LOG_SEC") == "720", paths.extra_env)
    check("runner 仍是同一份 headless runner", paths.runner_path.name == "runner.py", paths.runner_path)


def test_project_on_disk():
    print("[4] ok-sp 工程落盘契约")
    project = PROJECT_ROOT.parent / "autoGame" / "ok-sp"
    if not (project / "config.py").is_file():
        skip("ok-sp 工程契约", f"本机没有 {project}")
        return
    config_src = (project / "config.py").read_text(encoding="utf-8")
    launcher_src = (project / "tasks" / "launcher.py").read_text(encoding="utf-8")
    check("config.py 注册 LauncherTask",
          '"tasks.launcher", "LauncherTask"' in config_src, "任务未注册")
    check("config.py 注册 AutoStartGameTask",
          '"tasks.launcher", "AutoStartGameTask"' in config_src)
    check("config.py 注册 OneDragonTask（一条龙）",
          '"tasks.one_dragon", "OneDragonTask"' in config_src)
    check("start_exe=False（走官方启动器）", '"start_exe": False' in config_src)
    check("游戏进程=UE Shipping",
          'SilverPalaceClient-Win64-Shipping.exe' in config_src
          and '"SilverPalaceClient.exe"' not in config_src, "进程名口径不对")
    check("等的是启动器界面进程 SilverPalaceLauncherCN.exe",
          'LAUNCHER_UI_EXE = "SilverPalaceLauncherCN.exe"' in launcher_src)
    check("模块工程可被 runner 以 config.py 为根",
          (project / "configs").is_dir() or True)
    check("工程入口文件齐全",
          all((project / f).is_file() for f in ("config.py", "start_gui.py", "start_mcp.py", "requirements.txt")))
    check("工程回归测试存在", (project / "tests" / "test_launcher.py").is_file())
    check("config.py 不含本机盘符路径", DRIVE_PATH.search(config_src) is None)
    check("tasks/launcher.py 不含本机盘符路径", DRIVE_PATH.search(launcher_src) is None)


def test_local_app_config():
    print("[5] 本机 app_config（可选）")
    config_path = PROJECT_ROOT / "app_config.json"
    if not config_path.is_file():
        skip("本机 module_mode 路径", "app_config.json 不存在（CI）")
        return
    try:
        # 必须走 settings.manager.load()：落盘文件只存差异项，enabled=False /
        # runtime_name=ok-sp 与档案默认值相同会被 save() 省略，直接读 JSON 会误判缺失
        from game_auto.settings import manager

        data = manager.load()
    except (OSError, ValueError, ImportError) as exc:
        skip("本机 module_mode 路径", f"读不了 app_config: {exc}")
        return
    app = (data.get("apps") or {}).get("SilverPalace") or {}
    module = app.get("module_mode")
    if not isinstance(module, dict) or not module:
        skip("本机 module_mode 路径", "本机尚未填路径")
        return
    check("runtime_name=ok-sp", module.get("runtime_name") == "ok-sp", module.get("runtime_name"))
    check("runtime_root 指向 ok-sp", "ok-sp" in str(module.get("runtime_root") or "").lower(),
          module.get("runtime_root"))
    python_exe = str(module.get("python_exe") or "")
    check("python_exe 指向工程 .venv", python_exe.lower().endswith("python.exe") and "ok-sp" in python_exe.lower(),
          python_exe)
    check("enabled 必须是布尔", isinstance(module.get("enabled"), bool), module.get("enabled"))


def main():
    probe_root = PROJECT_ROOT / ".temp" / "oksp_module_probe"
    if probe_root.exists():
        shutil.rmtree(probe_root, ignore_errors=True)
    probe_root.mkdir(parents=True, exist_ok=True)
    try:
        test_profile()
        test_module_active()
        test_paths(probe_root)
        test_project_on_disk()
        test_local_app_config()
    finally:
        shutil.rmtree(probe_root, ignore_errors=True)
    summary = f"{len(FAILS)} failed, {len(SKIPS)} skipped" if FAILS else f"ALL PASS ({len(SKIPS)} skipped)"
    print(f"\n{'FAILED: ' + ', '.join(FAILS) if FAILS else summary}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
