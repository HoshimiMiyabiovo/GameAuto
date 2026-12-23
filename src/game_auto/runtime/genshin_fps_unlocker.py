"""原神自研帧率解锁宿主模块（``WH_GETMESSAGE`` Stub DLL + 共享内存）。

原理参考 MIT 开源项目 ``34736384/genshin-fps-unlock``（``IpcService.cs`` +
``UnlockerStub/dllmain.cpp``）：
- 宿主创建命名共享内存 ``Local\\GameAutoGenshinFpsStub_v1``（48 字节 IPC 头）；
- ``LoadLibraryW`` 加载自研 ``tools/genshin_fps_stub/GameAutoFpsStub.dll`` 取 ``WndProc``；
- 对目标 ``YuanShen.exe`` 的 ``UnityWndClass`` 窗口线程安装 ``WH_GETMESSAGE`` 钩子，
  并投递 ``WM_NULL`` 立即触发系统把 DLL 映射进游戏进程；
- DLL 内自固定（``LdrAddRefDll``）、扫描 ``il2cpp`` 定位 ``targetFrameRate`` 全局量，
  每 62ms 写目标帧率并递增 ``Heartbeat``；宿主看到 ``STATUS_READY`` 后立刻
  ``UnhookWindowsHookEx``。

与旧外部 ``WriteProcessMemory`` 方案的区别：
- 不依赖外部进程 ``OpenProcess(PROCESS_VM_WRITE)``，可绕开新版反作弊对外部句柄的拦截；
- 游戏可由本工具启动，也可先由 BetterGI / 官方启动器启动后再附加；
- 零联网、零 UID/封禁鉴权、零阻塞弹窗；全部错误经共享内存 ``ErrorCode`` 回传。

不变量与坑：
- **IPC 结构体布局**：与 ``tools/genshin_fps_stub/fps_stub.cpp`` 的 ``IPCData`` 逐字节对齐
  （48 字节，`struct` 格式 ``<iiiBB2xIiIIQQ``）。
- **64 位指针安全**：``ctypes`` 调用 ``LoadLibraryW`` / ``GetProcAddress`` /
  ``SetWindowsHookExW`` / ``UnhookWindowsHookEx`` 均显式声明 ``argtypes`` 与 ``restype``。
- **钩子必摘除**：无论成功/超时/异常，``finally`` 内一定执行 ``UnhookWindowsHookEx``。
- **宿主不会误跑解帧线程**：Stub 的 ``DllMain`` 会校验当前进程名是否为
  ``YuanShen.exe`` / ``GenshinImpact.exe``，Python 宿主加载它只取 ``WndProc`` 地址。
"""

from __future__ import annotations

import ctypes
import logging
import mmap
import struct
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..settings.paths import BASE_DIR

LOGGER = logging.getLogger("GameAutomation")

# 默认自研 Stub DLL 路径（由 tools/genshin_fps_stub/build.bat 编译）
DEFAULT_STUB_DLL_PATH = BASE_DIR / "tools" / "genshin_fps_stub" / "GameAutoFpsStub.dll"

# 共享内存契约（与 fps_stub.cpp 严格一致）
SHARED_MEMORY_NAME = r"Local\GameAutoGenshinFpsStub_v1"
SHARED_MEMORY_SIZE = 4096
IPC_STRUCT_FMT = "<iiiBB2xIiIIQQ"
IPC_STRUCT_SIZE = struct.calcsize(IPC_STRUCT_FMT)
assert IPC_STRUCT_SIZE == 48, f"IPCData 大小必须为 48 字节，当前 {IPC_STRUCT_SIZE}"

# Status 枚举
STATUS_NONE = 0
STATUS_ERROR = 1
STATUS_READY = 2
STATUS_EXITED = 3

# ErrorCode 枚举 → 中文说明
ERROR_CODE_MESSAGES: Dict[int, str] = {
    0: "",
    1: "目标进程不是 YuanShen.exe / GenshinImpact.exe",
    2: "DLL 内 OpenFileMappingW 打开共享内存失败",
    3: "DLL 内 MapViewOfFile 映射共享内存失败",
    4: "未在主模块中找到 il2cpp 节",
    5: "未匹配到 targetFrameRate 特征码（可能随游戏版本变更）",
    6: "解析到的 targetFrameRate 地址不可写",
}

# 目标帧率范围
ABSOLUTE_MIN_FPS = 10
ABSOLUTE_MAX_FPS = 1000
STUB_READY_TIMEOUT_SEC = 20.0
WINDOW_WAIT_TIMEOUT_SEC = 120.0

# Win32 常量
_WH_GETMESSAGE = 3
_WM_NULL = 0x0000
_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# PE 离线特征码辅助（供测试/诊断复用）
_PATTERN_SET_FPS_CALL = b"\xB9\x3C\x00\x00\x00\xE8"
_IMAGE_SCN_MEM_WRITE = 0x80000000
_MAX_JMP_HOPS = 8
_SCAN_CHUNK_SIZE = 16 * 1024 * 1024


@dataclass(frozen=True)
class PESection:
    name: str
    virtual_address: int
    virtual_size: int
    raw_address: int
    raw_size: int
    characteristics: int

    @property
    def is_writable(self) -> bool:
        return bool(self.characteristics & _IMAGE_SCN_MEM_WRITE)


def parse_pe_sections(exe_path: str | Path) -> List[PESection]:
    """解析 PE64/PE32 节表。"""
    path = Path(exe_path)
    with path.open("rb") as fh:
        dos = fh.read(64)
        if len(dos) < 64 or dos[:2] != b"MZ":
            raise ValueError(f"不是有效的 PE 文件: {path}")
        pe_off = struct.unpack_from("<I", dos, 0x3C)[0]
        fh.seek(pe_off)
        pe = fh.read(24)
        if len(pe) < 24 or pe[:4] != b"PE\x00\x00":
            raise ValueError(f"PE 签名无效: {path}")
        n_sections = struct.unpack_from("<H", pe, 6)[0]
        opt_size = struct.unpack_from("<H", pe, 20)[0]
        fh.seek(pe_off + 24 + opt_size)
        sections: List[PESection] = []
        for _ in range(n_sections):
            entry = fh.read(40)
            if len(entry) < 40:
                break
            name = entry[:8].rstrip(b"\x00").decode("ascii", errors="replace")
            vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", entry, 8)
            chars = struct.unpack_from("<I", entry, 36)[0]
            sections.append(PESection(name, vaddr, vsize, raddr, rsize, chars))
        return sections


def _rva_to_file_offset(sections: List[PESection], rva: int) -> Optional[int]:
    for sec in sections:
        span = max(sec.virtual_size, sec.raw_size)
        if sec.virtual_address <= rva < sec.virtual_address + span:
            delta = rva - sec.virtual_address
            if delta < sec.raw_size:
                return sec.raw_address + delta
            return None
    return None


def _find_section_by_rva(sections: List[PESection], rva: int) -> Optional[PESection]:
    for sec in sections:
        span = max(sec.virtual_size, sec.raw_size)
        if sec.virtual_address <= rva < sec.virtual_address + span:
            return sec
    return None


def _read_rva(fh, sections: List[PESection], rva: int, size: int) -> Optional[bytes]:
    off = _rva_to_file_offset(sections, rva)
    if off is None:
        return None
    fh.seek(off)
    data = fh.read(size)
    return data if len(data) == size else None


def find_target_fps_rva(exe_path: str | Path, *, use_cache: bool = True) -> Optional[int]:
    """离线诊断：在 ``YuanShen.exe`` 磁盘映像中定位 ``targetFrameRate`` 全局变量 RVA。"""
    del use_cache  # 运行时由 Stub DLL 在内存直接扫描，此处不再落盘缓存
    path = Path(exe_path)
    if not path.is_file():
        return None
    try:
        sections = parse_pe_sections(path)
    except (OSError, ValueError) as exc:
        LOGGER.warning("[原神解帧] 解析 PE 节表失败 (%s): %s", path, exc)
        return None

    il2cpp = next((s for s in sections if s.name == "il2cpp"), None)
    if il2cpp is None:
        return None

    scan_len = min(il2cpp.raw_size, il2cpp.virtual_size) if il2cpp.virtual_size else il2cpp.raw_size
    pat_len = len(_PATTERN_SET_FPS_CALL)
    overlap = pat_len - 1

    with path.open("rb") as fh:
        hit_rvas: List[int] = []
        offset = 0
        tail = b""
        fh.seek(il2cpp.raw_address)
        while offset < scan_len:
            to_read = min(_SCAN_CHUNK_SIZE, scan_len - offset)
            chunk = fh.read(to_read)
            if not chunk:
                break
            buf = tail + chunk
            base_offset = offset - len(tail)
            pos = 0
            while True:
                idx = buf.find(_PATTERN_SET_FPS_CALL, pos)
                if idx == -1:
                    break
                hit_rvas.append(il2cpp.virtual_address + base_offset + idx)
                pos = idx + 1
            tail = buf[-overlap:] if len(buf) >= overlap else buf
            offset += len(chunk)

        for hit_rva in hit_rvas:
            rip = hit_rva + 5
            call_bytes = _read_rva(fh, sections, rip, 5)
            if not call_bytes or call_bytes[0] != 0xE8:
                continue
            disp = struct.unpack_from("<i", call_bytes, 1)[0]
            cur = rip + disp + 5
            first_bytes = _read_rva(fh, sections, cur, 1)
            if not first_bytes or first_bytes[0] != 0xE9:
                continue

            for _ in range(_MAX_JMP_HOPS):
                inst = _read_rva(fh, sections, cur, 8)
                if not inst:
                    break
                if inst[0] in (0xE8, 0xE9):
                    hop_disp = struct.unpack_from("<i", inst, 1)[0]
                    cur = cur + hop_disp + 5
                    continue
                if inst[0:2] == b"\x89\x0D" and inst[6] == 0xC3:
                    var_disp = struct.unpack_from("<i", inst, 2)[0]
                    target_rva = cur + var_disp + 6
                    target_sec = _find_section_by_rva(sections, target_rva)
                    if target_sec is not None and target_sec.is_writable:
                        return target_rva
                break
    return None


def resolve_stub_dll_path() -> Optional[Path]:
    """返回自研 ``GameAutoFpsStub.dll`` 路径；不存在返回 ``None``。"""
    if DEFAULT_STUB_DLL_PATH.is_file():
        return DEFAULT_STUB_DLL_PATH
    return None


# ── IPC 编解码（与 fps_stub.cpp 逐字节对齐） ──────────────────────────────

def pack_ipc(
    *,
    status: int = 0,
    error_code: int = 0,
    target_fps: int = 120,
    power_save: bool = False,
    stop_flag: bool = False,
    heartbeat: int = 0,
    applied_fps: int = 0,
    game_pid: int = 0,
    fps_var_addr: int = 0,
    fps_var_rva: int = 0,
) -> bytes:
    return struct.pack(
        IPC_STRUCT_FMT,
        int(status),
        int(error_code),
        int(target_fps),
        1 if power_save else 0,
        1 if stop_flag else 0,
        int(heartbeat),
        int(applied_fps),
        int(game_pid),
        0,
        int(fps_var_addr),
        int(fps_var_rva),
    )


def unpack_ipc(data: bytes) -> Dict[str, int]:
    (
        status,
        error_code,
        target_fps,
        power_save,
        stop_flag,
        heartbeat,
        applied_fps,
        game_pid,
        _reserved2,
        fps_var_addr,
        fps_var_rva,
    ) = struct.unpack_from(IPC_STRUCT_FMT, data, 0)
    return {
        "status": status,
        "error_code": error_code,
        "target_fps": target_fps,
        "power_save": power_save,
        "stop_flag": stop_flag,
        "heartbeat": heartbeat,
        "applied_fps": applied_fps,
        "game_pid": game_pid,
        "fps_var_addr": fps_var_addr,
        "fps_var_rva": fps_var_rva,
    }


# ── Win32 API 绑定（64 位指针安全） ──────────────────────────────────────

if sys.platform == "win32":
    from ctypes import wintypes

    _ENUM_WINDOWS_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    def _configure_win32_apis(kernel32, user32) -> None:
        kernel32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.BOOL,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOW),
            ctypes.POINTER(_PROCESS_INFORMATION),
        ]
        kernel32.CreateProcessW.restype = wintypes.BOOL

        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE

        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL

        kernel32.LoadLibraryW.argtypes = [wintypes.LPCWSTR]
        kernel32.LoadLibraryW.restype = ctypes.c_void_p

        kernel32.FreeLibrary.argtypes = [ctypes.c_void_p]
        kernel32.FreeLibrary.restype = wintypes.BOOL

        kernel32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        kernel32.GetProcAddress.restype = ctypes.c_void_p

        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        user32.EnumWindows.argtypes = [_ENUM_WINDOWS_PROC, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL

        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int

        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD

        user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p

        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL

        user32.PostThreadMessageW.argtypes = [
            wintypes.DWORD,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.PostThreadMessageW.restype = wintypes.BOOL


def _load_win32_apis():
    if sys.platform != "win32":
        raise OSError("WH_GETMESSAGE 解帧仅支持 Windows")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    _configure_win32_apis(kernel32, user32)
    return kernel32, user32


def _find_unity_window_and_thread(user32, pid: int) -> Tuple[int, int]:
    """查找目标 PID 的 ``UnityWndClass`` 窗口句柄与 UI 线程 ID。"""
    found = [0, 0]

    def _cb(hwnd, _lparam):
        win_pid = wintypes.DWORD(0)
        tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
        if int(win_pid.value) != int(pid) or not tid:
            return True
        buf = ctypes.create_unicode_buffer(64)
        if user32.GetClassNameW(hwnd, buf, 64) > 0 and buf.value == "UnityWndClass":
            found[0] = int(hwnd)
            found[1] = int(tid)
            return False
        return True

    user32.EnumWindows(_ENUM_WINDOWS_PROC(_cb), 0)
    return found[0], found[1]


def _is_pid_alive(kernel32, pid: int) -> bool:
    if pid <= 0:
        return False
    h = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return int(code.value) == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(h)


class StubFpsUnlocker:
    """``WH_GETMESSAGE`` + 共享内存帧率解锁宿主。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wait_thread: Optional[threading.Thread] = None
        self._shm: Optional[mmap.mmap] = None
        self._stub_module: Optional[int] = None
        self._pid: int = 0
        self._target_fps: int = 120
        self._power_save: bool = False
        self._attaching: bool = False
        self._last_error: str = ""
        self._logger: logging.Logger = LOGGER

    def _ensure_shm(self) -> mmap.mmap:
        with self._lock:
            if self._shm is None:
                self._shm = mmap.mmap(
                    -1,
                    SHARED_MEMORY_SIZE,
                    tagname=SHARED_MEMORY_NAME,
                    access=mmap.ACCESS_WRITE,
                )
            return self._shm

    def _read_ipc(self) -> Optional[Dict[str, int]]:
        with self._lock:
            shm = self._shm
        if shm is None:
            return None
        try:
            shm.seek(0)
            return unpack_ipc(shm.read(IPC_STRUCT_SIZE))
        except Exception:
            return None

    def _write_settings_locked(self, target_fps: int, power_save: bool, stop_flag: bool = False) -> None:
        if self._shm is None:
            return
        fps = max(ABSOLUTE_MIN_FPS, min(ABSOLUTE_MAX_FPS, int(target_fps)))
        self._shm.seek(8)
        self._shm.write(struct.pack("<iBB", fps, 1 if power_save else 0, 1 if stop_flag else 0))

    def _reset_header_for_attach(self, target_fps: int, power_save: bool) -> None:
        shm = self._ensure_shm()
        with self._lock:
            fps = max(ABSOLUTE_MIN_FPS, min(ABSOLUTE_MAX_FPS, int(target_fps)))
            shm.seek(0)
            shm.write(pack_ipc(target_fps=fps, power_save=power_save))

    def update_settings(
        self,
        *,
        target_fps: Optional[int] = None,
        power_save: Optional[bool] = None,
    ) -> None:
        with self._lock:
            if target_fps is not None:
                self._target_fps = max(ABSOLUTE_MIN_FPS, min(ABSOLUTE_MAX_FPS, int(target_fps)))
            if power_save is not None:
                self._power_save = bool(power_save)
            if self._shm is not None:
                self._write_settings_locked(self._target_fps, self._power_save, stop_flag=False)

    def stop(self) -> None:
        """通知已注入的 Stub DLL 线程退出并停止等待线程。"""
        self._stop_event.set()
        thread = self._wait_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        with self._lock:
            self._wait_thread = None
            self._attaching = False
            if self._shm is not None:
                self._write_settings_locked(self._target_fps, self._power_save, stop_flag=True)

    def status(self) -> Dict[str, Any]:
        ipc = self._read_ipc()
        with self._lock:
            attaching = self._attaching
            last_error = self._last_error
            target_fps = self._target_fps
            power_save = self._power_save
            pid = self._pid

        stub_path = resolve_stub_dll_path()
        ready = bool(ipc and ipc["status"] == STATUS_READY)
        if ipc and ipc["status"] == STATUS_ERROR and not last_error:
            last_error = ERROR_CODE_MESSAGES.get(ipc["error_code"], f"Stub 错误码 {ipc['error_code']}")
        rva = ipc["fps_var_rva"] if ipc else 0
        return {
            "backend": "wh_getmessage_stub",
            "stub_dll_found": stub_path is not None,
            "stub_dll_path": str(stub_path) if stub_path else "",
            "running": ready,
            "attaching": attaching,
            "pid": (ipc["game_pid"] if ipc and ipc["game_pid"] else pid),
            "rva_hex": f"0x{rva:x}" if rva else "",
            "target_fps": target_fps,
            "power_save": power_save,
            "write_count": ipc["heartbeat"] if ipc else 0,
            "last_written_fps": ipc["applied_fps"] if ipc else 0,
            "last_error": last_error,
        }

    def _set_error(self, msg: str) -> None:
        with self._lock:
            self._last_error = msg
        self._logger.warning("[原神解帧] %s", msg)

    def attach_pid(
        self,
        pid: int,
        exe_path: str | Path = "",
        *,
        target_fps: int = 120,
        power_save: bool = False,
        logger: Optional[logging.Logger] = None,
    ) -> Tuple[bool, str]:
        """对已在运行的 ``YuanShen.exe`` 安装 ``WH_GETMESSAGE`` 钩子并等待 Stub 就绪。"""
        del exe_path  # Stub 在目标进程内存内直接扫描 il2cpp
        log = logger or LOGGER
        self._logger = log
        if sys.platform != "win32":
            return False, "WH_GETMESSAGE 解帧仅支持 Windows"
        if pid <= 0:
            return False, "无效的进程 PID"

        stub_path = resolve_stub_dll_path()
        if stub_path is None:
            msg = f"未找到自研 Stub DLL: {DEFAULT_STUB_DLL_PATH}（请运行 tools/genshin_fps_stub/build.bat 编译）"
            self._set_error(msg)
            return False, msg

        with self._lock:
            self._pid = int(pid)
            self._target_fps = max(ABSOLUTE_MIN_FPS, min(ABSOLUTE_MAX_FPS, int(target_fps)))
            self._power_save = bool(power_save)
            self._last_error = ""
            self._attaching = True

        kernel32, user32 = _load_win32_apis()
        try:
            self._ensure_shm()
            cur_ipc = self._read_ipc()
            if cur_ipc and cur_ipc["status"] == STATUS_READY and cur_ipc["game_pid"] == int(pid):
                self.update_settings(target_fps=target_fps, power_save=power_save)
                return True, f"Stub 已在运行 (PID={pid}, RVA=0x{cur_ipc['fps_var_rva']:x})"

            self._reset_header_for_attach(target_fps, power_save)

            # 等 UnityWndClass 出现（由附加按钮直接调用时通常已在场）
            _hwnd, thread_id = _find_unity_window_and_thread(user32, pid)
            if not thread_id:
                msg = f"未找到 PID={pid} 的 UnityWndClass 游戏窗口（请等游戏画面出现后重试）"
                self._set_error(msg)
                return False, msg

            if not self._stub_module:
                h_mod = kernel32.LoadLibraryW(str(stub_path.resolve()))
                if not h_mod:
                    err = ctypes.get_last_error()
                    msg = f"LoadLibraryW(GameAutoFpsStub.dll) 失败 (err={err})"
                    self._set_error(msg)
                    return False, msg
                self._stub_module = int(h_mod)

            wnd_proc = kernel32.GetProcAddress(self._stub_module, b"WndProc")
            if not wnd_proc:
                msg = "未能解析 GameAutoFpsStub.dll 的导出函数 WndProc"
                self._set_error(msg)
                return False, msg

            hook = user32.SetWindowsHookExW(_WH_GETMESSAGE, wnd_proc, self._stub_module, thread_id)
            if not hook:
                err = ctypes.get_last_error()
                msg = f"SetWindowsHookExW(WH_GETMESSAGE) 失败 (err={err})，请确认本程序与游戏均为管理员权限"
                self._set_error(msg)
                return False, msg

            try:
                user32.PostThreadMessageW(thread_id, _WM_NULL, 0, 0)
                deadline = time.time() + STUB_READY_TIMEOUT_SEC
                while time.time() < deadline:
                    if self._stop_event.is_set():
                        return False, "已取消等待"
                    ipc = self._read_ipc()
                    if ipc:
                        if ipc["status"] == STATUS_READY:
                            log.info(
                                "[原神解帧] Stub 就绪: PID=%s RVA=0x%x addr=0x%x target=%s",
                                pid,
                                ipc["fps_var_rva"],
                                ipc["fps_var_addr"],
                                self._target_fps,
                            )
                            return True, f"Stub 已就绪 (PID={pid}, RVA=0x{ipc['fps_var_rva']:x})"
                        if ipc["status"] == STATUS_ERROR:
                            err_msg = ERROR_CODE_MESSAGES.get(
                                ipc["error_code"], f"Stub 错误码 {ipc['error_code']}"
                            )
                            self._set_error(err_msg)
                            return False, err_msg
                    if not _is_pid_alive(kernel32, pid):
                        msg = "游戏进程已退出"
                        self._set_error(msg)
                        return False, msg
                    # 持续轻轻唤醒一次消息队列，确保钩子触发
                    user32.PostThreadMessageW(thread_id, _WM_NULL, 0, 0)
                    time.sleep(0.25)

                msg = f"等待 Stub 就绪超时 ({int(STUB_READY_TIMEOUT_SEC)}s)——可能被安全软件或反作弊拦截"
                self._set_error(msg)
                return False, msg
            finally:
                user32.UnhookWindowsHookEx(hook)
        finally:
            with self._lock:
                self._attaching = False

    def start_and_launch(
        self,
        exe_path: str | Path,
        *,
        target_fps: int = 120,
        power_save: bool = False,
        game_args: str = "",
        logger: Optional[logging.Logger] = None,
    ) -> Tuple[Optional[int], bool, str]:
        """启动 ``YuanShen.exe``，并在后台等待窗口就绪后自动经 ``WH_GETMESSAGE`` 挂载 Stub。"""
        log = logger or LOGGER
        self._logger = log
        self.stop()

        exe = Path(exe_path)
        if sys.platform != "win32":
            return None, False, "WH_GETMESSAGE 解帧仅支持 Windows"
        if not exe.is_file():
            return None, False, f"游戏程序不存在: {exe}"
        stub_path = resolve_stub_dll_path()
        if stub_path is None:
            return None, False, f"未找到自研 Stub DLL: {DEFAULT_STUB_DLL_PATH}"

        kernel32, user32 = _load_win32_apis()
        args = str(game_args or "").strip()
        cmd_line = f'"{exe}" {args}' if args else f'"{exe}"'
        cmd_buf = ctypes.create_unicode_buffer(cmd_line)
        si = _STARTUPINFOW()
        si.cb = ctypes.sizeof(_STARTUPINFOW)
        pi = _PROCESS_INFORMATION()
        created = kernel32.CreateProcessW(
            str(exe),
            cmd_buf,
            None,
            None,
            False,
            0,
            None,
            str(exe.parent),
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not created:
            err = ctypes.get_last_error()
            return None, False, f"CreateProcessW 失败 (err={err})"
        pid = int(pi.dwProcessId)
        if pi.hThread:
            kernel32.CloseHandle(pi.hThread)
        if pi.hProcess:
            kernel32.CloseHandle(pi.hProcess)

        self._stop_event.clear()
        with self._lock:
            self._pid = pid
            self._target_fps = max(ABSOLUTE_MIN_FPS, min(ABSOLUTE_MAX_FPS, int(target_fps)))
            self._power_save = bool(power_save)
            self._last_error = ""
            self._attaching = True

        def _watch_and_attach() -> None:
            try:
                deadline = time.time() + WINDOW_WAIT_TIMEOUT_SEC
                while not self._stop_event.is_set() and time.time() < deadline:
                    if not _is_pid_alive(kernel32, pid):
                        self._set_error("游戏进程提前退出，取消挂载 Stub")
                        return
                    _hwnd, tid = _find_unity_window_and_thread(user32, pid)
                    if tid:
                        self.attach_pid(
                            pid,
                            target_fps=self._target_fps,
                            power_save=self._power_save,
                            logger=log,
                        )
                        return
                    self._stop_event.wait(1.0)
                if not self._stop_event.is_set():
                    self._set_error(f"等待 UnityWndClass 游戏窗口超时 ({int(WINDOW_WAIT_TIMEOUT_SEC)}s)")
            finally:
                with self._lock:
                    self._attaching = False

        thread = threading.Thread(
            target=_watch_and_attach,
            name=f"genshin-fps-stub-attach-{pid}",
            daemon=True,
        )
        self._wait_thread = thread
        thread.start()
        return pid, True, f"已启动游戏 (PID={pid})，等待窗口出现后挂载 WH_GETMESSAGE Stub"


# 进程级单例
_ACTIVE_UNLOCKER = StubFpsUnlocker()


def get_active_unlocker() -> StubFpsUnlocker:
    return _ACTIVE_UNLOCKER


def start_fps_unlock_for_launch(
    exe_path: str | Path,
    *,
    target_fps: int = 120,
    power_save: bool = False,
    game_args: str = "",
    logger: Optional[logging.Logger] = None,
) -> Tuple[Optional[int], bool, str]:
    return _ACTIVE_UNLOCKER.start_and_launch(
        exe_path,
        target_fps=target_fps,
        power_save=power_save,
        game_args=game_args,
        logger=logger,
    )


def attach_fps_unlock_to_pid(
    pid: int,
    exe_path: str | Path = "",
    *,
    target_fps: int = 120,
    power_save: bool = False,
    logger: Optional[logging.Logger] = None,
) -> Tuple[bool, str]:
    return _ACTIVE_UNLOCKER.attach_pid(
        pid,
        exe_path,
        target_fps=target_fps,
        power_save=power_save,
        logger=logger,
    )


def stop_active_unlocker() -> None:
    _ACTIVE_UNLOCKER.stop()


def get_external_status() -> Dict[str, Any]:
    return _ACTIVE_UNLOCKER.status()


def probe_exe_fps_rva(
    exe_path: str | Path,
    *,
    use_cache: bool = True,
    on_found: Optional[Callable[[int], None]] = None,
) -> Optional[int]:
    rva = find_target_fps_rva(exe_path, use_cache=use_cache)
    if rva is not None and on_found is not None:
        on_found(rva)
    return rva
