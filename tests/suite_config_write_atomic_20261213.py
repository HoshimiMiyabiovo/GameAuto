# -*- coding: utf-8 -*-
"""app_config 写路径原子性回归（2026-12-13 审计 P1）。

背景：2026-11-09 已把大部分写路径收敛到 `manager.update_config(mutator)`，
但仍有几处 `load() → 改 → save()` 两段式：安装器后台线程、路径发现的
进程快照回写、启动前路径补齐、路径向导保存。两次持锁之间会放锁，后写者用
旧快照整文档覆盖先写者的结果。

本套件锁四组行为：
1. `register_launcher_path` 双写正式字段与 `_discovery` 缓存；
2. `remember_process_snapshot` 按 option 分桶写脚本/游戏快照，包装器忽略；
3. `prepare_app_for_runtime`：探测期间其它线程的写入不被整文档覆盖
   （旧实现 `cm.save(config)` 会丢掉 concurrent_marker，本组是直接证据）；
4. `saveSetupPaths` 的 launcher / qbittorrent / flow_exe / module_mode 分支。

跑法：python tests\\suite_config_write_atomic_20261213.py
     （pytest 由 tests/test_suites.py 子进程执行）
"""

import io
import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _sandbox_manager():
    """把 manager 指到临时文件并清缓存，返回 (manager 模块, 临时目录)。"""
    from game_auto.settings import manager as m
    tmp = Path(tempfile.mkdtemp(prefix="ga_cfg_atomic_"))
    m._CONFIG_FILE = tmp / "app_config.json"
    m._cache = None
    return m, tmp


def _raw(m):
    return json.loads(m._CONFIG_FILE.read_text(encoding="utf-8"))


def _reset(m, seed):
    m._cache = None
    m._CONFIG_FILE.write_text(json.dumps(seed, ensure_ascii=False), encoding="utf-8")


def test_register_launcher_path():
    print("[1] register_launcher_path：正式字段 + 缓存双写")
    m, tmp = _sandbox_manager()
    try:
        _reset(m, {"apps": {"FixtureApp": {}}})
        from game_auto.services import script_tool_installer as sti
        with patch("game_auto.settings.refresh_runtime_config", lambda **kw: None):
            sti.register_launcher_path("FixtureApp", "optA", "X:/labs/launcher.exe")
            sti.register_launcher_path("FixtureApp", "", "X:/labs/top.exe")
        app = _raw(m)["apps"]["FixtureApp"]
        check("option launcher 落正式字段",
              app["launcher_options"][0]["launcher"] == "X:/labs/launcher.exe", app)
        check("option launcher 落 _discovery 分桶",
              app["_discovery"]["launcher_options"]["optA"]["launcher"] == "X:/labs/launcher.exe",
              app.get("_discovery"))
        check("无 option 时写顶层 launcher + 缓存",
              app["launcher"] == "X:/labs/top.exe"
              and app["_discovery"]["launcher"] == "X:/labs/top.exe", app)
    finally:
        m._cache = None
        shutil.rmtree(tmp, ignore_errors=True)


def test_remember_process_snapshot():
    print("[2] remember_process_snapshot：脚本/游戏快照回写")
    m, tmp = _sandbox_manager()
    try:
        from game_auto.runtime.process_supervisor import ProcessSnapshot
        from game_auto.settings import discovery as disc

        _reset(m, {"apps": {"FixtureApp": {
            "launcher_options": [{"name": "optA"}],
            "game": {},
        }}})
        script_snap = ProcessSnapshot(pid=1, name="script.exe", exe_path="X:/labs/script.exe")
        changed = disc.remember_process_snapshot(
            "FixtureApp", "script", script_snap, script_choice="optA")
        app = _raw(m)["apps"]["FixtureApp"]
        check("脚本快照返回有变更", changed is True, changed)
        check("脚本快照写 option 正式字段",
              app["launcher_options"][0]["script_process_name"] == "script.exe", app)
        check("脚本快照写 option 缓存",
              app["_discovery"]["launcher_options"]["optA"]["script_process_name"] == "script.exe"
              and app["_discovery"]["launcher_options"]["optA"]["launcher"] == "X:/labs/script.exe",
              app.get("_discovery"))

        before = _raw(m)
        wrapper = ProcessSnapshot(pid=2, name="python.exe", exe_path="X:/labs/python.exe")
        ignored = disc.remember_process_snapshot("FixtureApp", "script", wrapper)
        check("包装器进程忽略且不落盘", ignored is False and _raw(m) == before, ignored)

        game_snap = ProcessSnapshot(pid=3, name="Game.exe", exe_path="X:/labs/Game.exe")
        game_changed = disc.remember_process_snapshot("FixtureApp", "game", game_snap)
        app = _raw(m)["apps"]["FixtureApp"]
        check("游戏快照返回有变更", game_changed is True, game_changed)
        check("游戏快照写正式字段与缓存",
              app["game"]["process_name"] == "Game.exe"
              and app["_discovery"]["game_process_name"] == "Game.exe"
              and app["_discovery"]["game_exe_path"] == "X:/labs/Game.exe",
              app)
    finally:
        m._cache = None
        shutil.rmtree(tmp, ignore_errors=True)


def test_prepare_app_for_runtime_preserves_concurrent_write():
    print("[3] prepare_app_for_runtime：探测期间并发写入不丢")
    m, tmp = _sandbox_manager()
    try:
        from game_auto.settings import discovery as disc

        launcher = tmp / "Launcher.exe"
        launcher.write_text("x", encoding="utf-8")
        log_dir = tmp / "logs"
        log_dir.mkdir()
        _reset(m, {"apps": {"FixtureApp": {
            "enabled": True,
            "launcher": str(launcher),
            "ok_ww_log_monitor": {"file_pattern": "*.log", "log_dir": str(log_dir)},
        }}})

        original = disc._discover_launcher_path

        def spy(*args, **kwargs):
            # 模拟探测进行时另一线程写入无关段：旧实现 save(旧快照) 会把它覆盖掉
            m.update_config(lambda cfg: cfg.__setitem__("concurrent_marker", "keep"))
            return original(*args, **kwargs)

        with patch.object(disc, "_discover_launcher_path", spy):
            changed = disc.prepare_app_for_runtime("FixtureApp", None)

        cfg = _raw(m)
        app = cfg["apps"]["FixtureApp"]
        check("首次探测返回有变更", changed is True, changed)
        check("并发写入的顶层段保留", cfg.get("concurrent_marker") == "keep",
              cfg.get("concurrent_marker"))
        check("启动器缓存已回写",
              app["_discovery"]["launcher"] == str(launcher), app.get("_discovery"))
        check("监控日志目录缓存已回写",
              app["_discovery"]["monitors"]["ok_ww_log_monitor"]["log_dir"] == str(log_dir),
              app.get("_discovery"))
        check("应用自身的无关键保留", app.get("enabled") is True, app.get("enabled"))
        check("第二次探测无变更、不重复落盘",
              disc.prepare_app_for_runtime("FixtureApp", None) is False)
    finally:
        m._cache = None
        shutil.rmtree(tmp, ignore_errors=True)


def test_save_setup_paths():
    print("[4] saveSetupPaths：各分支锁内写入")
    try:
        from game_auto.ui.bridge_views import setup as setup_mod
    except ModuleNotFoundError as exc:
        print(f"  SKIP PySide6 不可用（{exc}）")
        return

    m, tmp = _sandbox_manager()
    try:
        _reset(m, {"apps": {"FixtureApp": {}}})
        payload = json.dumps([
            {"app_key": "FixtureApp", "field": "launcher", "value": "X:/labs/setup.exe"},
            {"app_key": "", "field": "qbittorrent.path", "value": "X:/labs/qb"},
            {"app_key": "", "field": "flow_exe.WOOL", "value": "X:/labs/wool.exe"},
            {"app_key": "FixtureApp", "field": "module_mode.runtime_root", "value": "X:/labs/ok"},
            {"app_key": "FixtureApp", "field": "launcher_options[0].launcher",
             "value": "X:/labs/opt0.exe"},
        ])

        class FakeView:
            def _request_toast(self, *args, **kwargs):
                pass

        with patch("game_auto.settings.refresh_runtime_config", lambda **kw: None):
            saved = setup_mod.SetupWizardView.saveSetupPaths(FakeView(), payload)

        cfg = _raw(m)
        app = cfg["apps"]["FixtureApp"]
        check("保存返回 True", saved is True, saved)
        check("setup_completed 置位", cfg.get("setup_completed") is True, cfg.get("setup_completed"))
        check("launcher 双写",
              app["launcher"] == "X:/labs/setup.exe"
              and app["_discovery"]["launcher"] == "X:/labs/setup.exe", app)
        check("qbittorrent / flow_exe 分支",
              cfg["qbittorrent"]["path"] == "X:/labs/qb"
              and cfg["flow_exe_paths"]["WOOL"] == "X:/labs/wool.exe", cfg.get("flow_exe_paths"))
        check("module_mode 分支不碰 _discovery",
              app["module_mode"]["runtime_root"] == "X:/labs/ok"
              and "module_mode" not in app.get("_discovery", {}), app.get("module_mode"))
        check("launcher_options 分支双写",
              app["launcher_options"][0]["launcher"] == "X:/labs/opt0.exe"
              and app["_discovery"]["launcher_options"]["option_0"]["launcher"]
              == "X:/labs/opt0.exe", app)
    finally:
        m._cache = None
        shutil.rmtree(tmp, ignore_errors=True)


def test_prod_config_write_blocked_in_test_process():
    print("[5] 测试进程拒写生产 app_config.json / .bak")
    from game_auto.runtime.process_supervisor import ProcessSnapshot
    from game_auto.settings import discovery as disc
    from game_auto.settings import manager as m
    from game_auto.settings.paths import APP_CONFIG_PATH, is_production_config_path

    bak_path = Path(f"{APP_CONFIG_PATH}.bak")
    if not APP_CONFIG_PATH.exists():
        print("  SKIP 未找到生产 app_config.json")
        return

    old_file, old_cache = m._CONFIG_FILE, m._cache
    orig_bytes = APP_CONFIG_PATH.read_bytes()
    orig_mtime = APP_CONFIG_PATH.stat().st_mtime_ns
    orig_bak_bytes = bak_path.read_bytes() if bak_path.exists() else None
    orig_bak_mtime = bak_path.stat().st_mtime_ns if bak_path.exists() else None
    try:
        m._CONFIG_FILE = APP_CONFIG_PATH
        m._cache = None
        check("识别生产配置与 .bak",
              is_production_config_path(APP_CONFIG_PATH)
              and is_production_config_path(bak_path))
        m.update_config(lambda cfg: cfg.__setitem__("__test_probe__", "bad"))
        m.save(m.load())
        m.atomic_write_json(APP_CONFIG_PATH, {"__test_probe__": "bad"})
        m.atomic_write_json(bak_path, {"__test_probe__": "bad"})
        snap = ProcessSnapshot(pid=9, name="AzurPromilia.exe", exe_path="C:/fake/AzurPromilia.exe")
        changed = disc.remember_process_snapshot("AzurPromilia", "game", snap)
        check("remember_process_snapshot 拒写并返回 False", changed is False, changed)
        check("生产 app_config.json 未被改动",
              APP_CONFIG_PATH.read_bytes() == orig_bytes
              and APP_CONFIG_PATH.stat().st_mtime_ns == orig_mtime)
        if orig_bak_bytes is not None:
            check("生产 app_config.json.bak 未被改动",
                  bak_path.read_bytes() == orig_bak_bytes
                  and bak_path.stat().st_mtime_ns == orig_bak_mtime)
    finally:
        m._CONFIG_FILE = old_file
        m._cache = old_cache


def main():
    test_register_launcher_path()
    test_remember_process_snapshot()
    test_prepare_app_for_runtime_preserves_concurrent_write()
    test_save_setup_paths()
    test_prod_config_write_blocked_in_test_process()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
