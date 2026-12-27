"""蓝色星原：悠悠采集器（外部 yoyo-gate）启停与 data.json 监视。

本仓不下载、不分发 yoyo-gate；用户自行获取可执行文件（推荐 gate/build 里的
``yoyo-gate-inner.exe``）后在抽卡页选定。本模块只做三件小事：

1. 校验用户选择的 exe（存在 + .exe）；
2. 以管理员身份经 ``ShellExecuteExW(runas)`` 拉起（WinDivert / 驱动需要提权）；
3. 监视程序目录的 ``data.json``：连续两轮快照一致才算稳定，交给桥接层调用
   ``azur_promilia_yoyo.import_yoyo_file`` 入库（避免读到写了一半的 JSON）。

不变量与坑：
- 启动前先拍基线：启动前就存在的旧 ``data.json`` 不会被当成本次采集自动导入；
- 只按自己拉起的 PID 结束进程，**不按进程名扫杀**（用户可能自己另开了窗口）；
- 本模块不碰 Qt、不读配置、不写库，便于纯逻辑回归（启动/结束/存活查询可注入）。
"""

from __future__ import annotations

import ctypes
import logging
import os
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

LOGGER = logging.getLogger("GameAutomation")

DATA_FILE_NAME = "data.json"
# 同一快照连续看到几轮才交出：桥接层约 0.8s 轮询一次，两轮≈0.8s 稳定窗口
STABLE_POLLS = 2

_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_ERROR_CANCELLED = 1223


class AzurYoyoError(RuntimeError):
    """外挂采集器配置/启动失败（消息可直接展示给用户）。"""


def validate_exe(path: str) -> Path:
    """校验用户自备的采集器可执行文件，返回规范化绝对路径。

    失败模式：空路径 / 后缀不是 .exe / 文件不存在 → :class:`AzurYoyoError`。
    """
    raw = str(path or "").strip().strip('"')
    if not raw:
        raise AzurYoyoError(
            "未选择悠悠采集器程序（本程序不提供下载，请自行获取 yoyo-gate-inner.exe）"
        )
    exe = Path(raw)
    if exe.suffix.lower() != ".exe":
        raise AzurYoyoError(f"悠悠采集器程序必须是 .exe：{exe.name}")
    if not exe.is_file():
        raise AzurYoyoError(f"找不到悠悠采集器程序：{exe}")
    return exe.resolve()


def data_candidates(exe_path: str | Path) -> List[Path]:
    """采集器可能写出 ``data.json`` 的位置（去重保序）。

    上游 ``yoyo-gate-inner.exe`` 在启动工作目录落 ``data.json``；我们把工作目录
    固定为 exe 所在目录，所以当前只需要看 exe 同目录。保留函数是为了以后有
    其它候选位置时不必改调用方与回归夹具。
    """
    exe = Path(str(exe_path))
    out: List[Path] = []
    seen = set()
    for candidate in (exe.parent / DATA_FILE_NAME,):
        key = str(candidate).lower()
        if key not in seen:
            seen.add(key)
            out.append(candidate)
    return out


def _snapshot(path: Path) -> Optional[Tuple[int, int]]:
    """文件快照 (mtime_ns, size)；不存在或空文件返回 None（不交给 JSON 解析）。"""
    try:
        info = path.stat()
    except OSError:
        return None
    if not path.is_file() or info.st_size <= 0:
        return None
    return (int(info.st_mtime_ns), int(info.st_size))


def execute_exe_runas(exe_path: str, workdir: str) -> Tuple[bool, int, str]:
    """用 ``ShellExecuteExW(runas)`` 以管理员身份拉起采集器。

    返回 ``(ok, pid, 错误文案)``。用户取消 UAC（ERROR_CANCELLED=1223）不是异常，
    而是可读失败；必须带 ``SEE_MASK_NOCLOSEPROCESS`` 才能拿 PID——拿不到句柄按
    失败处理（否则界面会显示运行中却没有进程可跟踪/可停止）。
    """
    if os.name != "nt":
        return False, 0, "悠悠采集器仅支持 Windows"
    try:
        from ctypes import wintypes

        class _ShellExecuteInfoW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("fMask", wintypes.ULONG),
                ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR),
                ("lpFile", wintypes.LPCWSTR),
                ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR),
                ("nShow", ctypes.c_int),
                ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p),
                ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD),
                ("hIcon", wintypes.HANDLE),
                ("hProcess", wintypes.HANDLE),
            ]

        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        shell32.ShellExecuteExW.restype = wintypes.BOOL
        shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfoW)]
        kernel32.GetProcessId.restype = wintypes.DWORD
        kernel32.GetProcessId.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        info = _ShellExecuteInfoW()
        info.cbSize = ctypes.sizeof(_ShellExecuteInfoW)
        info.fMask = _SEE_MASK_NOCLOSEPROCESS
        info.lpVerb = "runas"
        info.lpFile = str(exe_path)
        info.lpParameters = ""
        info.lpDirectory = str(workdir)
        info.nShow = 1
        if not shell32.ShellExecuteExW(ctypes.byref(info)):
            err = ctypes.get_last_error()
            if err == _ERROR_CANCELLED:
                return False, 0, "已取消 UAC 提权，未启动悠悠采集器"
            return False, 0, f"启动悠悠采集器失败（ShellExecuteExW 错误码 {err}）"
        if not info.hProcess:
            return False, 0, "悠悠采集器已启动但未返回进程句柄，无法跟踪运行状态"
        try:
            pid = int(kernel32.GetProcessId(info.hProcess))
        finally:
            kernel32.CloseHandle(info.hProcess)
        return True, pid, ""
    except Exception as exc:  # noqa: BLE001 - 启动链异常要转成用户可读失败
        return False, 0, f"启动悠悠采集器异常：{exc}"


def pid_alive(pid: int) -> bool:
    """进程是否仍在运行；权限受限（AccessDenied）时按「仍在运行」保守处理。"""
    if pid <= 0:
        return False
    try:
        import psutil
    except ImportError:
        return False
    try:
        if not psutil.pid_exists(pid):
            return False
        proc = psutil.Process(pid)
        try:
            return bool(proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE)
        except psutil.AccessDenied:
            return True
        except psutil.NoSuchProcess:
            return False
    except Exception:  # noqa: BLE001 - psutil 查询失败按未运行，避免开关卡在运行态
        return False


def terminate_pid(pid: int) -> Tuple[bool, str]:
    """结束自己拉起的采集器进程（只按 PID，不按进程名扫杀）。"""
    if pid <= 0:
        return True, ""
    try:
        import psutil
    except ImportError:
        return False, "缺少 psutil，无法结束悠悠采集器"
    try:
        proc = psutil.Process(pid)
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except psutil.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        return True, ""
    except psutil.NoSuchProcess:
        return True, ""
    except Exception as exc:  # noqa: BLE001 - 权限不足要如实告诉用户手动关窗口
        return False, f"无法结束悠悠采集器（可能权限不足，请在采集器窗口手动关闭）：{exc}"


class AzurYoyoRunner:
    """一次悠悠采集会话：拉起外挂、监视 data.json、按 PID 停止。

    ``poll_new_data`` 需要调用方周期性轮询（桥接层约 0.8s 一次）；文件稳定两轮
    才返回，交出去后由调用方 ``mark_data_handled`` 推进基线，避免重复导入。
    依赖可注入以便回归（launcher / pid_alive / terminator）。
    """

    def __init__(
        self,
        exe_path: str,
        *,
        launcher: Optional[Callable[[str, str], Tuple[bool, int, str]]] = None,
        is_alive: Optional[Callable[[int], bool]] = None,
        terminator: Optional[Callable[[int], Tuple[bool, str]]] = None,
    ) -> None:
        self.exe_path = str(validate_exe(exe_path))
        self._launcher = launcher or execute_exe_runas
        self._is_alive = is_alive or pid_alive
        self._terminator = terminator or terminate_pid
        self.pid = 0
        self._baseline: Dict[str, Optional[Tuple[int, int]]] = {}
        self._seen: Dict[str, Tuple[Tuple[int, int], int]] = {}
        self._started_at = 0.0

    @property
    def running(self) -> bool:
        return bool(self.pid) and bool(self._is_alive(self.pid))

    def start(self) -> Tuple[bool, str]:
        """拍基线后拉起采集器；返回 (ok, 失败说明)。"""
        if self.running:
            return False, "悠悠采集器已在运行"
        candidates = data_candidates(self.exe_path)
        self._baseline = {str(path): _snapshot(path) for path in candidates}
        self._seen = {}
        ok, pid, msg = self._launcher(self.exe_path, str(Path(self.exe_path).parent))
        if not ok:
            return False, msg
        self.pid = int(pid)
        self._started_at = time.time()
        return True, ""

    def stop(self) -> Tuple[bool, str]:
        """结束自己拉起的进程；返回 (ok, 失败说明)。"""
        if not self.pid:
            return True, ""
        ok, msg = self._terminator(int(self.pid))
        if ok:
            self.pid = 0
        return ok, msg

    def poll_new_data(self) -> Optional[Path]:
        """返回本次新写入且已稳定的 ``data.json`` 路径；否则 None。"""
        for path in data_candidates(self.exe_path):
            key = str(path)
            snapshot = _snapshot(path)
            if snapshot is None or snapshot == self._baseline.get(key):
                self._seen.pop(key, None)
                continue
            previous = self._seen.get(key)
            count = previous[1] + 1 if previous is not None and previous[0] == snapshot else 1
            self._seen[key] = (snapshot, count)
            if count >= STABLE_POLLS:
                return path
        return None

    def mark_data_handled(self, path: str | Path) -> None:
        """已导入/已明确失败：把当前快照记为基线，同一份文件不再重复处理。"""
        target = Path(path)
        key = str(data_candidates(self.exe_path)[0]) if target.name != DATA_FILE_NAME else str(target)
        self._baseline[key] = _snapshot(target)
        self._seen.pop(key, None)
