"""蓝色星原每月流程必须经官方启动器启动（2026-12-03 用户口径）。

背景：`AZUR_MONTHLY` 旧配置是 `exe_from_game: AzurPromilia` → 直拉游戏本体
`AzurPromilia_Game/AzurPromilia.exe`。2026-12-03 实跑（21:05 PID=31208）与 11:41
那次一样，游戏只跑到 renderer 初始化就 `MJUnionSDK: game quitting`（Player.log
全长 393 行、从未进登录页），`azur_enter_main` 当场判「游戏进程已退出」，月商店
失败。用户明确要求：**必须用官方启动器启动，不能直接拉游戏本体**。

本套件锁住三件事：
1) `_resolve_exe_path` 的 `exe_from_official_launcher` 取值口径（优先
   `official_launcher`，回落 `_discovery.official_launcher`），且优先级高于
   `exe_from_game`，缺失时给可操作告警后继续走后面的解析级；
2) `flow_configs` 两份配置都必须是官方启动器 + 四步链路；
3) `launcher.exe` 是通用启动器进程名，归属校验必须要求标题命中「蓝色星原」，
   否则会把别的游戏的启动器窗口接管过来（2026-11-02 暖暖/鸣潮实锤）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402

PASSED = []
FAILED = []


def check(name, ok, detail=""):
    if ok:
        PASSED.append(name)
        print(f"  PASS {name}" + (f"  [{detail}]" if detail else ""))
    else:
        FAILED.append(name)
        print(f"  FAIL {name}" + (f"  [{detail}]" if detail else ""))


def _fake_apps(official: str, discovery_value: str = ""):
    app = {"official_launcher": official, "launcher": r"E:\somewhere\ok-ap.exe"}
    if discovery_value:
        app["_discovery"] = {"official_launcher": discovery_value}
    return {"AzurPromilia": app}


def test_resolve_official_launcher():
    print("[1] _resolve_exe_path 官方启动器解析")
    launcher = str(PROJECT_ROOT)  # 用一个必然存在的路径当哨兵
    with patch.dict("game_auto.settings.APPS", _fake_apps(launcher), clear=False):
        got = ffr._resolve_exe_path({"exe_from_official_launcher": "AzurPromilia"}, "T")
    check("official_launcher 字段被取用", got == launcher, got)

    with patch.dict("game_auto.settings.APPS", _fake_apps("", discovery_value=launcher), clear=False):
        got = ffr._resolve_exe_path({"exe_from_official_launcher": "AzurPromilia"}, "T")
    check("回落 _discovery.official_launcher", got == launcher, got)


def test_official_launcher_beats_game_exe():
    print("[2] 官方启动器优先于 exe_from_game")
    launcher = str(PROJECT_ROOT)
    apps = _fake_apps(launcher)
    apps["AzurPromilia"]["_discovery"] = {
        "game_exe_path": r"D:\Program Files\Game\AzurPromilia\AzurPromilia_Game\AzurPromilia.exe"
    }
    with patch.dict("game_auto.settings.APPS", apps, clear=False):
        got = ffr._resolve_exe_path(
            {"exe_from_official_launcher": "AzurPromilia", "exe_from_game": "AzurPromilia"}, "T"
        )
    check("不会退回直拉游戏本体", got == launcher, got)


def test_missing_official_launcher_warns_and_falls_through():
    print("[3] 启动器未配置时不静默直拉本体")
    logs = []

    class _Log:
        def warning(self, msg):
            logs.append(str(msg))

        def info(self, msg):
            logs.append(str(msg))

    apps = {"AzurPromilia": {"official_launcher": "", "launcher": ""}}
    with patch.dict("game_auto.settings.APPS", apps, clear=False):
        got = ffr._resolve_exe_path(
            {"exe_from_official_launcher": "AzurPromilia", "exe_path": ""}, "AZUR_MONTHLY", _Log()
        )
    check("无可用路径返回 None（不猜）", got is None, got)
    check("告警指向路径配置页",
          any("official_launcher" in m and "路径配置" in m for m in logs), logs)


def _load_example(key):
    with open(PROJECT_ROOT / "flow_configs.example.json", encoding="utf-8") as fh:
        return json.load(fh).get(key) or {}


def test_flow_config_uses_official_launcher():
    print("[4] 两份 flow_configs 都走官方启动器")
    for name in ("flow_configs.json", "flow_configs.example.json"):
        path = PROJECT_ROOT / name
        if not path.is_file():
            check(f"{name} 存在", False)
            continue
        with open(path, encoding="utf-8") as fh:
            cfg = (json.load(fh) or {}).get("AZUR_MONTHLY") or {}
        check(f"{name} 声明 exe_from_official_launcher",
              cfg.get("exe_from_official_launcher") == "AzurPromilia", cfg.get("exe_from_official_launcher"))
        check(f"{name} 不再直拉游戏本体",
              not cfg.get("exe_from_game") and not cfg.get("exe_path") and not cfg.get("exe_glob"),
              {"exe_from_game": cfg.get("exe_from_game"), "exe_path": cfg.get("exe_path"),
               "exe_glob": cfg.get("exe_glob")})
        steps = cfg.get("steps") or []
        check(f"{name} 四步链路",
              [s.get("action") for s in steps]
              == ["click_template", "wait_process", "azur_enter_main", "monthly_exchange"],
              [s.get("action") for s in steps])
        if len(steps) >= 2:
            check(f"{name} 先点「启动游戏」",
                  "启动游戏" in (steps[0].get("target_text") or []), steps[0].get("target_text"))
            check(f"{name} 启动器按钮可缺席（已登录直接进游戏）",
                  steps[0].get("optional_if_missing") is True)
            check(f"{name} 等游戏本体进程并切窗口",
                  steps[1].get("process_name") == "AzurPromilia.exe"
                  and steps[1].get("switch_window_to_process") is True)
        # launcher.exe 是通用启动器进程名，**禁止**进 window_process_names：
        # close_flow_processes 会按名兜底清理，把本机其他游戏的启动器一起杀掉
        # （2026-12-03 探针实锤误杀 5 个）。启动器窗口靠启动 PID 快路径定位。
        check(f"{name} window_process_names 不含通用 launcher.exe",
              "launcher.exe" not in (cfg.get("window_process_names") or []),
              cfg.get("window_process_names"))
        check(f"{name} 仍能接管游戏本体窗口",
              "AzurPromilia.exe" in (cfg.get("window_process_names") or []),
              cfg.get("window_process_names"))
        check(f"{name} 关闭时不按名兜底清理（防误杀别家启动器）",
              cfg.get("close_process_on_fail") is False
              and cfg.get("close_process_on_finish") is False,
              {"fail": cfg.get("close_process_on_fail"),
               "finish": cfg.get("close_process_on_finish")})


def test_launcher_window_needs_title_ownership():
    print("[5] launcher.exe 是通用名，必须靠标题认领")
    check("launcher.exe 在通用启动器名单", "launcher.exe" in ffr.GENERIC_LAUNCHER_PROCESS_NAMES)
    with patch.object(ffr, "_process_name_of", return_value="launcher.exe"):
        check("标题不命中 → 不认领", ffr._is_window_owned(1, False, ["蓝色星原"]) is False)
        check("标题命中 → 认领", ffr._is_window_owned(1, True, ["蓝色星原"]) is True)
    with patch.object(ffr, "_process_name_of", return_value="azurpromilia.exe"):
        check("游戏专属进程名不要求标题", ffr._is_window_owned(1, False, ["蓝色星原"]) is True)


def test_example_has_no_machine_paths():
    print("[6] example 配置不带本机绝对路径")
    cfg = _load_example("AZUR_MONTHLY")
    hits = []

    def walk(node):
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str) and (":\\" in node or ":/" in node) and "assets/" not in node:
            hits.append(node)

    walk(cfg)
    check("无盘符路径", not hits, hits)


def main():
    test_resolve_official_launcher()
    test_official_launcher_beats_game_exe()
    test_missing_official_launcher_warns_and_falls_through()
    test_flow_config_uses_official_launcher()
    test_launcher_window_needs_title_ownership()
    test_example_has_no_machine_paths()
    print("-" * 60)
    if FAILED:
        print(f"FAILED {len(FAILED)}: {FAILED}")
        return 1
    print(f"ALL PASS ({len(PASSED)} 项)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
