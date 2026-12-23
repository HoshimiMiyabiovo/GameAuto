"""启动批处理 dry-run 行为回归（2026-12-22）。

只通过 `cmd /d /c` + `GAME_AUTO_DRY_RUN=1` 观察真实批处理输出与文件编码，
不锁源码写法。覆盖：
- 仓库内启动脚本无 UTF-8 BOM、纯 ASCII、CRLF；
- 从仓库外的 CWD 启动 GUI/CLI/兼容 Flet 入口，解析出的路径与 CWD 都是仓库根；
- Flet 命名入口只启动维护中的 `game_auto.app.gui`，不再碰 `game_auto.ui.flet_app`；
- 打开项目目录入口 dry-run 解析到仓库根；
- GUI/CLI 共用 `_launcher_common.bat`（PYTHONPATH/提权模板只留一份）。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NUL_REDIRECT_STDERR = b""
COMMON_LAUNCHER = r"scripts\launchers\_launcher_common.bat"
GUI_LAUNCHER = r"scripts\launchers\start_gui_admin.bat"
CLI_LAUNCHER = r"scripts\launchers\start_cli_admin.bat"
OPEN_LAUNCHER = r"scripts\launchers\open_project_home.bat"

GUI_ENTRIES = (
    "00_START_HERE_GUI_ADMIN.bat",
    r"scripts\start\00_START_GUI_ADMIN.bat",
    GUI_LAUNCHER,
)
CLI_ENTRIES = (
    r"scripts\start\00_START_CLI_ADMIN.bat",
    CLI_LAUNCHER,
)
FLET_COMPAT_ENTRIES = (
    "00_START_HERE_FLET_ADMIN.bat",
    r"scripts\start\00_START_FLET_ADMIN.bat",
)
OPEN_ENTRIES = (
    r"scripts\start\10_OPEN_PROJECT_HOME.bat",
    OPEN_LAUNCHER,
)


def _dry_run(relative_script: str) -> tuple[dict[str, str], str]:
    script = PROJECT_ROOT / relative_script
    assert script.is_file(), f"missing batch script: {relative_script}"
    env = dict(os.environ, GAME_AUTO_DRY_RUN="1")
    proc = subprocess.run(
        ["cmd", "/d", "/c", str(script)],
        cwd=str(PROJECT_ROOT.parent),  # 故意从仓库上一级启动，暴露错误依赖调用方 CWD 的写法
        env=env,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (
        f"{relative_script} exit={proc.returncode}: {proc.stderr!r}"
    )
    assert proc.stderr == NUL_REDIRECT_STDERR, (
        f"{relative_script} stderr not empty: {proc.stderr!r}"
    )
    text = proc.stdout.decode("ascii")
    kv: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key in {"MODE", "PACKAGE_DIR", "PROJECT_DIR", "CWD", "OPEN_DIR", "COMMAND"}:
            kv[key] = value
    return kv, text


def check_batch_encoding() -> None:
    scripts = [
        PROJECT_ROOT / rel
        for rel in (*GUI_ENTRIES, *CLI_ENTRIES, *FLET_COMPAT_ENTRIES, *OPEN_ENTRIES)
    ]
    scripts.append(PROJECT_ROOT / COMMON_LAUNCHER)
    assert scripts, "no batch scripts found"
    for script in scripts:
        raw = script.read_bytes()
        rel = script.relative_to(PROJECT_ROOT).as_posix()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM in {rel}"
        assert raw.decode("ascii"), f"non-ASCII batch content in {rel}"
        assert raw.count(b"\n") == raw.count(b"\r\n"), f"non-CRLF line ending in {rel}"


def check_gui_entries() -> None:
    root_str = str(PROJECT_ROOT)
    for rel in GUI_ENTRIES:
        kv, _ = _dry_run(rel)
        assert kv.get("MODE") == "GUI", (rel, kv)
        assert kv.get("PACKAGE_DIR") == root_str, (rel, kv)
        assert kv.get("PROJECT_DIR") == root_str, (rel, kv)
        assert kv.get("CWD") == root_str, (rel, kv)
        assert kv.get("COMMAND", "").endswith("-m game_auto.app.gui"), (rel, kv)


def check_cli_entries() -> None:
    root_str = str(PROJECT_ROOT)
    for rel in CLI_ENTRIES:
        kv, _ = _dry_run(rel)
        assert kv.get("MODE") == "CLI", (rel, kv)
        assert kv.get("PACKAGE_DIR") == root_str, (rel, kv)
        assert kv.get("PROJECT_DIR") == root_str, (rel, kv)
        assert kv.get("CWD") == root_str, (rel, kv)
        assert kv.get("COMMAND", "").endswith("-m game_auto.app.cli"), (rel, kv)


def check_flet_compatibility_entries() -> None:
    for rel in FLET_COMPAT_ENTRIES:
        kv, text = _dry_run(rel)
        assert "unmaintained" in text, (rel, text)
        assert kv.get("MODE") == "GUI", (rel, kv)
        assert kv.get("PROJECT_DIR") == str(PROJECT_ROOT), (rel, kv)
        assert kv.get("CWD") == str(PROJECT_ROOT), (rel, kv)
        assert kv.get("COMMAND", "").endswith("-m game_auto.app.gui"), (rel, kv)
        assert "game_auto.ui.flet_app" not in kv.get("COMMAND", ""), (rel, kv)


def check_shared_launch_body() -> None:
    common = (PROJECT_ROOT / COMMON_LAUNCHER).read_text(encoding="ascii")
    assert "PYTHONPATH=%PACKAGE_DIR%\\src" in common, "shared body lost PYTHONPATH setup"
    assert common.count("Start-Process") == 1, "self-elevation must live in shared body once"
    assert "-Verb RunAs" in common, "shared body lost UAC self-elevation"
    assert "-m %GAME_AUTO_LAUNCH_MODULE%" in common, "shared body lost module launch"
    for rel in (GUI_LAUNCHER, CLI_LAUNCHER):
        text = (PROJECT_ROOT / rel).read_text(encoding="ascii")
        assert "_launcher_common.bat" in text, f"{rel} does not call the shared body"
        assert "PYTHONPATH" not in text, f"{rel} duplicates PYTHONPATH setup"
        assert "Start-Process" not in text, f"{rel} duplicates self-elevation"


def check_open_home_entries() -> None:
    for rel in OPEN_ENTRIES:
        kv, _ = _dry_run(rel)
        assert kv.get("MODE") == "OPEN_PROJECT_HOME", (rel, kv)
        assert kv.get("OPEN_DIR") == str(PROJECT_ROOT), (rel, kv)


def main() -> int:
    if sys.platform != "win32":
        print("SKIP: Windows cmd batch test")
        return 0
    checks = (
        ("batch encoding (ASCII/no BOM/CRLF)", check_batch_encoding),
        ("GUI entries resolve repo root", check_gui_entries),
        ("CLI entries resolve repo root", check_cli_entries),
        ("Flet compatibility entries start QML GUI", check_flet_compatibility_entries),
        ("open-home entries resolve repo root", check_open_home_entries),
        ("GUI/CLI share one launch body", check_shared_launch_body),
    )
    failures: list[str] = []
    for label, fn in checks:
        try:
            fn()
        except (AssertionError, OSError, UnicodeError, subprocess.SubprocessError) as exc:
            failures.append(f"{label}: {exc!r}")
            print(f"FAIL {label}: {exc!r}")
        else:
            print(f"PASS {label}")
    if failures:
        print(f"FAIL {len(failures)} group(s)")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
