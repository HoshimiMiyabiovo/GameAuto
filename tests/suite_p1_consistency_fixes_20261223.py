# -*- coding: utf-8 -*-
"""数据一致性与实锤 P1 Bug 修复回归（2026-12-23）。

覆盖：
1. 16 处配置写入收敛到 `settings.manager.update_config` 锁内（行为并发不互相覆盖 + 全库无回退旁路）；
2. `ui/webui/state.py::_get_log_file_path()` 在 `log.dir` 为绝对路径时不再丢弃 `log.dir`；
3. `tools/genshin_island_lite/island_lite.cpp` 使用宽字符 Win32 API 读取 `config.ini`；
4. GUI 退出停止并回收 WebUI 独立控制器（不触发懒创建）、CLI `finally` 调 `shutdown_module_runtime()`。

跑法：.venv\\Scripts\\python.exe tests\\suite_p1_consistency_fixes_20261223.py
"""

from __future__ import annotations

import ast
import inspect
import io
import shutil
import sys
import tempfile
import threading
import types
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES: list[str] = []


def check(label: str, ok: bool, detail=None) -> None:
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  <- {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _sandbox_manager():
    from game_auto.settings import manager as m

    tmp = Path(tempfile.mkdtemp(prefix="ga_p1_cfg_"))
    orig_file, orig_cache = m._CONFIG_FILE, m._cache
    m._CONFIG_FILE = tmp / "app_config.json"
    m._cache = None
    m._CONFIG_FILE.write_text("{}", encoding="utf-8")
    return m, tmp, (orig_file, orig_cache)


def _restore_manager(m, state) -> None:
    m._CONFIG_FILE, m._cache = state


def test_config_writes_use_update_config() -> None:
    print("[1] 配置写入收敛到 update_config 锁（行为 + AST 扫描）")
    from game_auto.clients import tajiduo_sign, wuwa_kujiequ_adb
    from game_auto.services import credential_store
    from game_auto.storage.workflow_db import WorkflowDB

    m, tmp, saved_state = _sandbox_manager()
    orig_db = credential_store._db
    try:
        # 1a. persist_tajiduo_token 与其它段并发 update_config 不互相覆盖
        errors: list[Exception] = []
        barrier = threading.Barrier(2)

        def writer_other() -> None:
            try:
                barrier.wait(timeout=5)
                for i in range(15):
                    m.update_config(lambda c, i=i: c.__setitem__(f"other_{i}", i))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        def writer_tajiduo() -> None:
            try:
                barrier.wait(timeout=5)
                for i in range(15):
                    tajiduo_sign.persist_tajiduo_token(f"tok_{i}", f"rf_{i}", "250000000001")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        t1 = threading.Thread(target=writer_other)
        t2 = threading.Thread(target=writer_tajiduo)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        cfg = m.load(force=True)
        check("并发写零异常", not errors, errors[:2])
        check("其它段更新全部保留", all(cfg.get(f"other_{i}") == i for i in range(15)))
        tj = cfg.get("tajiduo_sign") or {}
        check("塔吉多 token/refresh_token 落盘未丢",
              str(tj.get("token", "")).startswith("tok_")
              and str(tj.get("refresh_token", "")).startswith("rf_"), tj)

        # 1b. credential_store 迁移 persist=True 不覆盖无关配置
        credential_store._db = WorkflowDB(str(tmp / "wf.sqlite3"))
        m.update_config(lambda c: c.update({
            "concurrent_keep": "yes",
            "wuwa_kujiequ": {"profile": {"token": "old_tok", "did": "old_did", "role_id": "1001"}},
            "nikki": {"momo_token": "old_momo", "crystal_exchange": {"enabled": True}},
        }))
        stale_cfg = m.load(force=True)
        m.update_config(lambda c: c.__setitem__("written_after_load", 42))
        moved_w = credential_store.migrate_wuwa_secrets_from_config(stale_cfg, persist=True)
        moved_n = credential_store.migrate_nikki_gacha_secrets_from_config(stale_cfg, persist=True)
        live = m.load(force=True)
        check("wuwa/nikki 迁移返回 True", moved_w and moved_n)
        check("迁移不覆盖迁移期间并发写入的其它字段",
              live.get("written_after_load") == 42 and live.get("concurrent_keep") == "yes", live)
        check("wuwa profile 密钥已剔除且 role_id 保留",
              "token" not in (live.get("wuwa_kujiequ") or {}).get("profile", {})
              and (live.get("wuwa_kujiequ") or {}).get("profile", {}).get("role_id") == "1001")
        check("nikki 密钥已剔除且业务配置保留",
              "momo_token" not in (live.get("nikki") or {})
              and (live.get("nikki") or {}).get("crystal_exchange", {}).get("enabled") is True)

        # 1c. wuwa_kujiequ_adb.apply_capture_to_store 走 update_config 不覆盖无关段
        cap = wuwa_kujiequ_adb.KujiequAdbCapture(
            token="adb_tok", did="adb_did", user_id="100000001",
            role_id="100000002", role_name="测试角色",
        )
        m.update_config(lambda c: c.__setitem__("adb_keep", "ok"))
        res_wuwa = wuwa_kujiequ_adb.apply_capture_to_store(cap)
        live2 = m.load(force=True)
        check("ADB 落盘保留无关段", live2.get("adb_keep") == "ok")
        check("ADB 落盘返回非密钥角色信息",
              (res_wuwa.get("profile") or {}).get("role_id") == "100000002"
              and "token" not in (res_wuwa.get("profile") or {}))
    finally:
        credential_store._db = orig_db
        _restore_manager(m, saved_state)
        shutil.rmtree(tmp, ignore_errors=True)

    # 1d. AST 扫描：活跃包与迁移脚本中不再存在绕开 update_config 的 .save(cfg) 或 config_path 直写
    bypass_hits: list[str] = []
    targets = list((PROJECT_ROOT / "src" / "game_auto").rglob("*.py"))
    targets.append(PROJECT_ROOT / "tools" / "migrate_data_layout_20261029.py")
    skip_suffixes = {
        "settings/manager.py",
        "ui/flet_app.py",
        "ui/automation.py",
    }
    for path in targets:
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        if any(rel.endswith(s) for s in skip_suffixes) or "/ui/flet/" in rel:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "save":
                owner = func.value.id if isinstance(func.value, ast.Name) else ""
                if owner in {"cfg_manager", "cm", "_cm", "manager"}:
                    bypass_hits.append(f"{rel}:{node.lineno} {owner}.save()")
            elif isinstance(func, ast.Name) and func.id == "atomic_write_json":
                if node.args and isinstance(node.args[0], ast.Name) and node.args[0].id in {"config_path", "APP_CONFIG_PATH"}:
                    bypass_hits.append(f"{rel}:{node.lineno} atomic_write_json({node.args[0].id})")
    check("活跃源码与迁移脚本零 bypass 配置写入", not bypass_hits, bypass_hits)


def test_webui_log_path_resolution() -> None:
    print("[2] WebUI state._get_log_file_path 绝对路径保留")
    from game_auto.settings import manager as cfg_manager
    from game_auto.settings.paths import BASE_DIR
    from game_auto.ui.webui import state

    orig_cache = dict(state._log_file_cache)
    try:
        cases = [
            ({"dir": "data/logs", "file": "auto_runner.log"}, BASE_DIR / "data/logs" / "auto_runner.log"),
            ({"dir": r"D:\CustomLogs\game_auto", "file": "auto_runner.log"},
             Path(r"D:\CustomLogs\game_auto") / "auto_runner.log"),
            ({"dir": "data/logs", "file": r"E:\OnlyFile\custom.log"}, Path(r"E:\OnlyFile\custom.log")),
            ({"dir": r"D:\CustomLogs", "file": r"E:\Override\a.log"}, Path(r"E:\Override\a.log")),
        ]
        for cfg_val, expected in cases:
            state._log_file_cache.clear()
            with mock.patch.object(cfg_manager, "get_log_config", return_value=cfg_val):
                got = state._get_log_file_path()
            check(f"log={cfg_val} -> {expected}", got == expected, f"got={got}")
    finally:
        state._log_file_cache.clear()
        state._log_file_cache.update(orig_cache)


def test_island_lite_unicode_api() -> None:
    print("[3] island_lite.cpp 使用宽字符 Win32 API 读 config.ini")
    cpp_path = PROJECT_ROOT / "tools" / "genshin_island_lite" / "island_lite.cpp"
    src = cpp_path.read_text(encoding="utf-8")
    check("使用 std::wstring 存路径", "std::wstring g_dllDir;" in src and "std::wstring g_configPath;" in src)
    check("使用 GetModuleFileNameW", "GetModuleFileNameW(" in src and "GetModuleFileNameA(" not in src)
    check("使用 GetFileAttributesExW", "GetFileAttributesExW(" in src and "GetFileAttributesExA(" not in src)
    check("使用 GetPrivateProfileIntW", "GetPrivateProfileIntW(" in src and "GetPrivateProfileIntA(" not in src)


def test_gui_and_cli_exit_cleanup() -> None:
    print("[4] GUI 退出清理 WebUI 控制器 + CLI finally 调 shutdown_module_runtime")
    from game_auto.app import cli, gui
    from game_auto.ui.webui import state

    # 4a. peek_controller 不触发懒创建
    orig_ctrl = state._controller
    try:
        state._controller = None
        check("未初始化时 peek_controller 返回 None", state.peek_controller() is None)
        check("peek_controller 不触发懒初始化", state._controller is None)
        sentinel = object()
        state._controller = sentinel
        check("已初始化时 peek_controller 返回原实例", state.peek_controller() is sentinel)
    finally:
        state._controller = orig_ctrl

    # 4b. gui._launch_qml_ui 内部 _cleanup_on_quit 接线了 WebUI 独立控制器
    gui_src = inspect.getsource(gui._launch_qml_ui)
    check("GUI 退出清理调 peek_controller", "peek_controller" in gui_src)
    check("GUI 退出等待检查 WebUI 运行状态", "_webui_is_running()" in gui_src)
    check("GUI 退出对 WebUI 控制器调 shutdown_module_runtime",
          "ws_ctrl.shutdown_module_runtime()" in gui_src)

    # 4c. cli.main 即使 BatchRunner 抛异常也在 finally 调 shutdown_module_runtime
    fake_ctrl = mock.MagicMock()
    fake_ctrl.logger = mock.MagicMock()
    fake_ctrl.logger.handlers = []

    class BoomRunner:
        def __init__(self, *a, **kw):
            pass

        def run(self, *a, **kw):
            raise RuntimeError("boom")

    orig_argv = list(sys.argv)
    try:
        sys.argv = ["cli.py", "GenshinImpact"]
        with mock.patch.object(cli, "require_admin"), \
             mock.patch.object(cli, "acquire_instance_lock", return_value=0), \
             mock.patch.object(cli, "warn_once_at_startup"), \
             mock.patch("game_auto.services.file_ownership.start_ownership_repair_async"), \
             mock.patch.object(cli, "run_full_dependency_check",
                               return_value=types.SimpleNamespace(errors=[])), \
             mock.patch.object(cli, "AutomationController", return_value=fake_ctrl), \
             mock.patch.object(cli, "BatchRunner", BoomRunner), \
             mock.patch.object(cli.ctypes.windll.user32, "MessageBoxW", return_value=1):
            cli.main()
        check("CLI 异常路径 finally 调 _cleanup_key_listener",
              fake_ctrl._cleanup_key_listener.called)
        check("CLI 异常路径 finally 调 shutdown_module_runtime",
              fake_ctrl.shutdown_module_runtime.called)
    finally:
        sys.argv = orig_argv


def main() -> int:
    test_config_writes_use_update_config()
    test_webui_log_path_resolution()
    test_island_lite_unicode_api()
    test_gui_and_cli_exit_cleanup()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
