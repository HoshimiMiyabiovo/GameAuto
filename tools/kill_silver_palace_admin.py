# -*- coding: utf-8 -*-
"""强杀卡死的白银之城（Silver Palace）进程（自动 UAC 提权）。

为什么需要提权
--------------
白银之城启动链整条提权（版本目录里的 ``SilverPalaceLauncherCN.exe`` 清单
requireAdministrator，见 ``games/silver_palace.py``），普通权限的 taskkill
会「拒绝访问」。安装根的 stub 叫通用名 ``Launcher.exe``，**不能**按这个名字
通杀（会连坐蓝原 / 鸣潮 / 逆水寒同名的启动器），所以只认白银之城自己的
进程名和安装路径特征，命中后强制结束整棵进程树。

用法（任意目录）::

    python tools/kill_silver_palace_admin.py            # 自动 UAC 提权并强杀
    python tools/kill_silver_palace_admin.py --dry-run  # 只列出目标，不杀
    python tools/kill_silver_palace_admin.py --no-elevate  # 禁止提权，仅当前权限执行

提权后的进程是新控制台，父进程读不到它的 stdout，所以子进程把结果写进
临时 JSON 文件，父进程轮询读回再打印（与 tools/azur_capture_elevated.py
同一套文件握手）。
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import ctypes.wintypes as wintypes
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# 白银之城已知进程（小写）：
#   SilverPalaceClient-Win64-Shipping.exe  UE 客户端本体（游戏进程）
#   SilverPalaceClient.exe                 UE 引导程序
#   SilverPalaceLauncherCN.exe             真启动器（requireAdministrator，窗口「白银之城」）
#   SilverPalaceMonitorCN.exe              真启动器子进程（Qt 监控）
# 故意不列 Launcher.exe：通用文件名，别的游戏启动器也叫这个。
TARGET_NAMES = frozenset(
    {
        "silverpalaceclient-win64-shipping.exe",
        "silverpalaceclient.exe",
        "silverpalacelaunchercn.exe",
        "silverpalacemonitorcn.exe",
    }
)
# 安装目录 / 可执行文件名都带 SilverPalace 或 Silver Palace（兜底未知辅助进程）
PATH_HINTS = ("silverpalace", "silver palace")

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _iter_processes() -> list[dict]:
    """用 tasklist 枚举 PID + 进程名（不依赖 psutil）。"""
    try:
        cp = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            timeout=15,
            creationflags=NO_WINDOW,
        )
    except Exception:
        return []
    text = cp.stdout.decode("oem", errors="replace")
    rows: list[dict] = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 2:
            continue
        name, pid_s = row[0].strip(), row[1].strip()
        if not name or not pid_s.isdigit():
            continue
        rows.append({"pid": int(pid_s), "name": name})
    return rows


def _exe_path(pid: int) -> str:
    """取进程完整路径；非管理员查提权进程会失败，返回空串。"""
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        _kernel32.CloseHandle(handle)


def _window_info(pid: int) -> tuple[str, bool]:
    """返回该 PID 的可见顶层窗口标题与是否「未响应」。"""
    user32 = ctypes.windll.user32
    found = {"title": "", "hung": False}
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not user32.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, buf, 512)
        if not buf.value:
            return True
        found["title"] = buf.value
        found["hung"] = bool(user32.IsHungAppWindow(hwnd))
        return False

    try:
        user32.EnumWindows(enum_proc(_cb), 0)
    except Exception:
        pass
    return found["title"], found["hung"]


def _is_target(pid: int, name: str, exe: str) -> bool:
    if name.lower() in TARGET_NAMES:
        return True
    if exe:
        exe_l = exe.lower().replace("/", "\\")
        if any(hint in exe_l for hint in PATH_HINTS):
            return True
    return False


def find_targets(include_exe: bool = True) -> list[dict]:
    me = os.getpid()
    targets: list[dict] = []
    for proc in _iter_processes():
        pid = proc["pid"]
        if pid in (0, 4, me):
            continue
        # 提权后的子进程按名称命中已足够；路径只作兜底
        exe = _exe_path(pid) if include_exe else ""
        if not _is_target(pid, proc["name"], exe):
            continue
        title, hung = _window_info(pid)
        targets.append(
            {
                "pid": pid,
                "name": proc["name"],
                "exe": exe,
                "title": title,
                "hung": hung,
            }
        )
    return targets


def _kill_pid(pid: int) -> tuple[bool, str]:
    """taskkill /F /T：强杀 + 连同子进程树。"""
    try:
        cp = subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            timeout=20,
            creationflags=NO_WINDOW,
        )
    except Exception as exc:
        return False, str(exc)
    if cp.returncode == 0:
        return True, ""
    msg = (cp.stderr or cp.stdout or b"").decode("oem", errors="replace").strip()
    return False, msg or f"taskkill 返回 {cp.returncode}"


def _wait_gone(timeout: float) -> list[dict]:
    deadline = time.time() + timeout
    remaining = find_targets()
    while remaining and time.time() < deadline:
        time.sleep(0.3)
        remaining = find_targets()
    return remaining


def run_kill(dry_run: bool) -> dict:
    admin = is_admin()
    before = find_targets()
    result: dict = {
        "ok": True,
        "dry_run": dry_run,
        "admin": admin,
        "found": before,
        "killed": [],
        "remaining": [],
        "errors": [],
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if dry_run:
        return result

    errors: dict[int, str] = {}
    for target in before:
        ok, err = _kill_pid(target["pid"])
        if ok:
            result["killed"].append(target)
        elif err:
            errors[target["pid"]] = f"PID {target['pid']} {target['name']}: {err}"

    remaining = _wait_gone(3.0)
    if remaining:
        # 第一轮没死透（或枚举后新冒出来的）再补一刀
        for target in remaining:
            ok, err = _kill_pid(target["pid"])
            if ok and target not in result["killed"]:
                result["killed"].append(target)
            elif err:
                errors[target["pid"]] = f"PID {target['pid']} {target['name']}: {err}"
        remaining = _wait_gone(2.0)

    # 初始目标里若有没进 killed 但已消失的，也补记进 killed（说明已死）
    remaining_pids = {t["pid"] for t in remaining}
    for target in before:
        if target["pid"] not in remaining_pids and target not in result["killed"]:
            result["killed"].append(target)

    result["remaining"] = remaining
    # 进程树整体强杀时子进程可能先被父进程连带杀掉，taskkill 对已消失的 PID
    # 会报「没有找到进程」——只有最终仍残留的进程才把错误亮出来
    result["errors"] = [errors[t["pid"]] for t in remaining if t["pid"] in errors]
    result["ok"] = not remaining
    return result


def _describe(target: dict) -> str:
    bits = [f"PID {target['pid']}", target["name"]]
    if target.get("title"):
        bits.append(f"窗口「{target['title']}」")
    if target.get("hung"):
        bits.append("未响应")
    if target.get("exe"):
        bits.append(target["exe"])
    return " | ".join(bits)


def _print_report(result: dict) -> None:
    if result.get("dry_run"):
        found = result.get("found") or []
        print(f"[dry-run] 当前权限：{'管理员' if result.get('admin') else '普通用户'}")
        if not found:
            print("未发现白银之城相关进程。")
            return
        print(f"发现 {len(found)} 个白银之城相关进程（未结束）：")
        for target in found:
            print("  - " + _describe(target))
        return

    killed = result.get("killed") or []
    remaining = result.get("remaining") or []
    errors = result.get("errors") or []
    if killed:
        print(f"已强杀 {len(killed)} 个进程：")
        for target in killed:
            print("  - " + _describe(target))
    else:
        print("没有发现需要强杀的白银之城进程。")
    if remaining:
        print(f"仍有 {len(remaining)} 个进程残留：")
        for target in remaining:
            print("  - " + _describe(target))
    for err in errors:
        print("  ! " + err)
    if result.get("ok"):
        print("完成：白银之城相关进程已全部结束。")
    else:
        print("未完成：仍有残留进程（可能被反作弊驱动/安全软件保护），请手动处理。")


def _quote(text: str) -> str:
    return '"' + text.replace('"', '\\"') + '"'


def _elevate_and_run(wait_sec: float) -> int:
    script = str(Path(__file__).resolve())
    fd, result_path = tempfile.mkstemp(prefix="ga_kill_sp_", suffix=".json")
    os.close(fd)
    try:
        os.unlink(result_path)
    except OSError:
        pass

    params = f"{_quote(script)} --elevated --result {_quote(result_path)}"
    shell32 = ctypes.windll.shell32
    shell32.ShellExecuteW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    # nShowCmd=0：提权子进程的控制台隐藏，结果靠文件回传
    ret = shell32.ShellExecuteW(None, "runas", sys.executable, params, str(Path(script).parent), 0)
    code = int(ret) if ret is not None else 0
    if code <= 32:
        print(
            f"提权启动失败（ShellExecuteW 返回 {code}）："
            "可能点了 UAC 取消，或被安全策略拦截。"
        )
        return 1

    print("已请求 UAC 提权，等待管理员进程强杀白银之城……")
    deadline = time.time() + wait_sec
    path = Path(result_path)
    while time.time() < deadline:
        if path.exists() and path.stat().st_size > 0:
            try:
                result = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                time.sleep(0.2)
                continue
            try:
                path.unlink()
            except OSError:
                pass
            _print_report(result)
            return 0 if result.get("ok") else 1
        time.sleep(0.2)

    print(f"等待提权进程结果超时（{wait_sec:.0f}s）：UAC 可能还没确认，或提权进程被拦截。")
    try:
        path.unlink()
    except OSError:
        pass
    return 1


def _write_result(path: str, result: dict) -> None:
    try:
        Path(path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # 结果文件写失败不影响强杀本身
        print(f"[warn] 写入结果文件失败: {exc}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="强杀卡死的白银之城（Silver Palace）进程（自动 UAC 提权）")
    parser.add_argument("--dry-run", action="store_true", help="只列出目标进程，不结束")
    parser.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--result", default="", help=argparse.SUPPRESS)
    parser.add_argument("--no-elevate", action="store_true", help="不提权，直接用当前权限执行")
    parser.add_argument("--wait", type=float, default=60.0, help="等待提权进程结果的秒数（默认 60）")
    args = parser.parse_args(argv)

    if args.elevated:
        try:
            result = run_kill(dry_run=False)
        except Exception as exc:  # 兜底：结果文件要写，父进程才不会空等
            result = {
                "ok": False,
                "dry_run": False,
                "admin": is_admin(),
                "found": [],
                "killed": [],
                "remaining": [],
                "errors": [f"脚本异常: {exc}"],
            }
        if args.result:
            _write_result(args.result, result)
        _print_report(result)
        return 0 if result.get("ok") else 1

    if args.dry_run or is_admin() or args.no_elevate:
        result = run_kill(dry_run=args.dry_run)
        _print_report(result)
        if args.dry_run:
            return 0
        return 0 if result.get("ok") else 1

    return _elevate_and_run(args.wait)


if __name__ == "__main__":
    sys.exit(main())
