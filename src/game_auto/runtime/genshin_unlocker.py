"""原神 FufuLauncher.UnlockerIsland 注入集成（解帧 / 反虚化 / 移除队伍加载条）。

数据流：
``app_config.genshin_unlocker`` → :func:`resolve_dll_path` 定位本机已安装的
``FufuLauncher.UnlockerIsland.dll`` → :func:`sync_plugin_config_ini` 只改写
插件同目录 ``config.ini`` 中的五个目标段（保留其余全部配置与注释） →
:func:`launch_exe_with_dll` 以 ``CREATE_SUSPENDED`` 拉起 ``YuanShen.exe``、
``VirtualAllocEx + WriteProcessMemory + CreateRemoteThread(LoadLibraryW)`` 注入
DLL 后再 ``ResumeThread``。

参考实现（``data/backups/FufuLauncher_src``）：
- ``Services/Backpack/Launch/GameLaunchService.Inject.cs``
- ``Services/Backpack/Launch/GameLaunchService.Native.cs``
- ``Plugins/FuFuPlugin/config.ini``

不变量与坑：
- **不随仓库分发闭源 DLL**：本模块只复用用户本机已安装的
  ``FufuLauncher.UnlockerIsland.dll``（并留在原目录，避免破坏其旁边的
  ``uids.json`` / ``heartbeat.log``）。
- **必须先注入再恢复主线程**：``FufuLauncher.UnlockerIsland.dll`` 无导出函数
  （纯 ``DllMain`` 初始化），且游戏反作弊启动后会阻止外部进程注入，因此走
  ``CREATE_SUSPENDED`` + ``LoadLibraryW`` + ``ResumeThread`` 链路。
- **64 位指针安全**：``ctypes`` 调用 Win32 句柄/远程地址 API 时必须显式声明
  ``argtypes`` 与 ``restype = wintypes.LPVOID / wintypes.HANDLE``，否则默认
  ``c_int`` 会截断 64 位地址导致远程线程崩溃。
- **只动目标 5 个段**：``FpsUnlock`` / ``TargetFps`` / ``PreventDetectionPopup`` /
  ``DisableCharFade`` / ``RemoveTeamAnim``；其余如 ``HideUID`` / ``DisableFog`` 等
  保持原样，首次改写前备份到 ``data/cache/config_backups/``。
- **提权落盘归属**：写完 ``config.ini`` 后调用 ``ensure_owner_full_control``。
- **失败不砖化日常**：DLL 缺失或注入失败时返回明确错误并允许调用方回退普通启动；
  注入失败路径立即 ``TerminateProcess`` 清理挂起进程，绝不留僵尸 ``YuanShen.exe``。
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import string
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..services.file_ownership import ensure_owner_full_control
from ..settings.defaults import DEFAULT_GENSHIN_UNLOCKER
from ..settings.paths import BASE_DIR, CONFIG_BACKUP_DIR

LOGGER = logging.getLogger("GameAutomation")


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

PLUGIN_DLL_NAME = "FufuLauncher.UnlockerIsland.dll"
PLUGIN_CONFIG_NAME = "config.ini"
PLUGIN_REL_PATH = Path("Plugins") / "FuFuPlugin" / PLUGIN_DLL_NAME
ISLAND_LITE_DLL_NAME = "GameAutoIslandLite.dll"
ISLAND_LITE_DLL_PATH = BASE_DIR / "tools" / "genshin_island_lite" / ISLAND_LITE_DLL_NAME
GENSHIN_EXE_NAME = "yuanshen.exe"

# FufuLauncher 校验 DLL 损坏的最小体积阈值（10 KB）
MIN_DLL_SIZE_BYTES = 10 * 1024
# CreateRemoteThread 等待 LoadLibraryW 完成超时（毫秒，对齐 FufuLauncher）
INJECT_WAIT_TIMEOUT_MS = 10_000
# 目标帧率安全范围
MIN_TARGET_FPS = 30
MAX_TARGET_FPS = 360

# Win32 常量
_CREATE_SUSPENDED = 0x00000004
_MEM_COMMIT_RESERVE = 0x00003000
_MEM_RELEASE = 0x00008000
_PAGE_READWRITE = 0x04
_WAIT_OBJECT_0 = 0x00000000

# 本模块负责管理的 config.ini 段名 → (配置键, 类型, 中文说明)
MANAGED_INI_SECTIONS: Dict[str, Tuple[str, str, str]] = {
    "FpsUnlock": ("fps_unlock", "bool", "解锁帧率限制"),
    "TargetFps": ("target_fps", "int", "目标帧率"),
    "PreventDetectionPopup": ("prevent_detection_popup", "bool", "解帧防弹窗"),
    "VSync": ("vsync_override", "bool", "禁用垂直同步"),
    "DisableCharFade": ("disable_char_fade", "bool", "反角色虚化"),
    "RemoveTeamAnim": ("remove_team_anim", "bool", "移除队伍打开加载条"),
}

_SECTION_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*$")
_VALUE_RE = re.compile(r"^(\s*Value\s*=\s*)(.*)$", re.IGNORECASE)


_VALID_MODES = ("external", "island_lite", "fufu_plugin")


def normalize_config(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """合并默认值并规范化字段类型/范围，不修改传入字典。"""
    cfg = dict(DEFAULT_GENSHIN_UNLOCKER)
    if isinstance(raw, dict):
        for key in DEFAULT_GENSHIN_UNLOCKER:
            if key in raw:
                cfg[key] = raw[key]
    cfg["enabled"] = bool(cfg.get("enabled", False))
    mode = str(cfg.get("mode") or "external").strip().lower()
    cfg["mode"] = mode if mode in _VALID_MODES else "external"
    cfg["dll_path"] = str(cfg.get("dll_path") or "").strip().strip('"')
    cfg["fps_unlock"] = bool(cfg.get("fps_unlock", True))
    cfg["power_save"] = bool(cfg.get("power_save", False))
    cfg["prevent_detection_popup"] = bool(cfg.get("prevent_detection_popup", True))
    cfg["vsync_override"] = bool(cfg.get("vsync_override", True))
    cfg["disable_char_fade"] = bool(cfg.get("disable_char_fade", True))
    cfg["remove_team_anim"] = bool(cfg.get("remove_team_anim", True))
    cfg["game_args"] = str(cfg.get("game_args") or "").strip()
    try:
        fps = int(cfg.get("target_fps", 120))
    except (TypeError, ValueError):
        fps = 120
    cfg["target_fps"] = max(MIN_TARGET_FPS, min(MAX_TARGET_FPS, fps))
    return cfg


def _get_effective_config(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if cfg is not None:
        return normalize_config(cfg)
    from ..settings.manager import get_genshin_unlocker_config

    return normalize_config(get_genshin_unlocker_config())


def _candidate_dll_paths() -> List[Path]:
    """构造 FufuLauncher.UnlockerIsland.dll 自动探测候选路径（无写死个人盘符）。"""
    candidates: List[Path] = []
    seen = set()

    def _add(p: Path) -> None:
        norm = os.path.normcase(str(p))
        if norm not in seen:
            seen.add(norm)
            candidates.append(p)

    # 1) 环境变量常见根目录
    for env_key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env_key)
        if not base:
            continue
        root = Path(base)
        for sub in (
            Path("芙芙启动器") / "FufuLauncher",
            Path("FufuLauncher"),
        ):
            _add(root / sub / PLUGIN_REL_PATH)

    # 2) Windows 盘符下的常见 Program Files 安装位置
    if sys.platform == "win32":
        for letter in string.ascii_uppercase:
            drive = Path(f"{letter}:\\")
            if not drive.exists():
                continue
            for pf_name in ("Program Files", "Program Files (x86)"):
                pf = drive / pf_name
                if not pf.is_dir():
                    continue
                for sub in (
                    Path("芙芙启动器") / "FufuLauncher",
                    Path("FufuLauncher"),
                ):
                    _add(pf / sub / PLUGIN_REL_PATH)

    return candidates


def discover_dll_path() -> Optional[Path]:
    """自动探测本机已安装的 FufuLauncher.UnlockerIsland.dll。"""
    for candidate in _candidate_dll_paths():
        try:
            if candidate.is_file() and candidate.stat().st_size >= MIN_DLL_SIZE_BYTES:
                return candidate
        except OSError:
            continue
    return None


def resolve_dll_path(cfg: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    """优先使用配置里的 ``dll_path``（文件或插件/启动器目录），为空时自动探测。"""
    eff = _get_effective_config(cfg)
    raw_path = eff["dll_path"]
    if raw_path:
        p = Path(raw_path)
        if p.is_file():
            return p
        if p.is_dir():
            for rel in (
                PLUGIN_DLL_NAME,
                Path("FuFuPlugin") / PLUGIN_DLL_NAME,
                PLUGIN_REL_PATH,
                Path("FufuLauncher") / PLUGIN_REL_PATH,
            ):
                candidate = p / rel
                if candidate.is_file():
                    return candidate
        return None
    return discover_dll_path()


def resolve_island_lite_dll_path() -> Optional[Path]:
    """返回自研离线内联 DLL（``GameAutoIslandLite.dll``）路径；未编译返回 ``None``。"""
    if ISLAND_LITE_DLL_PATH.is_file() and ISLAND_LITE_DLL_PATH.stat().st_size >= MIN_DLL_SIZE_BYTES:
        return ISLAND_LITE_DLL_PATH
    return None


def resolve_plugin_config_path(dll_path: Path) -> Path:
    """插件 config.ini 与 DLL 位于同一目录。"""
    return Path(dll_path).parent / PLUGIN_CONFIG_NAME


def _detect_encoding_and_read(path: Path) -> Tuple[str, str]:
    """读取 ini 原文并返回 ``(text, encoding)``，兼容 UTF-8 / UTF-8-BOM / GBK。"""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def parse_plugin_ini_values(ini_path: Path) -> Dict[str, str]:
    """解析 plugin config.ini 中各段的 ``Value`` 字段（段名大小写保留，查找忽略大小写）。"""
    path = Path(ini_path)
    if not path.is_file():
        return {}
    text, _ = _detect_encoding_and_read(path)
    values: Dict[str, str] = {}
    current: Optional[str] = None
    for line in text.splitlines():
        sec_m = _SECTION_RE.match(line)
        if sec_m:
            current = sec_m.group(1).strip()
            continue
        if current is None:
            continue
        val_m = _VALUE_RE.match(line)
        if val_m:
            values[current] = val_m.group(2).strip()
    return values


def _desired_ini_values(cfg: Dict[str, Any]) -> Dict[str, str]:
    return {
        "FpsUnlock": "1" if cfg["fps_unlock"] else "0",
        "TargetFps": str(int(cfg["target_fps"])),
        "PreventDetectionPopup": "1" if cfg["prevent_detection_popup"] else "0",
        "VSync": "1" if cfg["vsync_override"] else "0",
        "DisableCharFade": "1" if cfg["disable_char_fade"] else "0",
        "RemoveTeamAnim": "1" if cfg["remove_team_anim"] else "0",
    }


def _backup_plugin_ini(ini_path: Path) -> Optional[Path]:
    """首次修改前备份外部插件 config.ini 到 data/cache/config_backups/。"""
    if not ini_path.is_file():
        return None
    try:
        from ..settings.paths import is_production_data_path, is_test_process

        if is_test_process() and is_production_data_path(CONFIG_BACKUP_DIR):
            return None
        CONFIG_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d")
        backup_path = CONFIG_BACKUP_DIR / f"fufu_plugin_config_{stamp}.ini"
        if not backup_path.exists():
            shutil.copy2(ini_path, backup_path)
            ensure_owner_full_control(backup_path)
        return backup_path
    except Exception as exc:
        LOGGER.debug("[原神插件] 备份 config.ini 失败: %s", exc)
        return None


def _atomic_write_text(path: Path, content: str, encoding: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=".tmp_",
        suffix=path.suffix or ".ini",
    )
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        ensure_owner_full_control(tmp_path)
        os.replace(tmp_path, str(path))
        ensure_owner_full_control(path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def sync_plugin_config_ini(
    ini_path: Path,
    cfg: Optional[Dict[str, Any]] = None,
    *,
    backup: bool = True,
) -> Tuple[bool, List[str]]:
    """把目标 5 项配置同步到插件 ``config.ini``，保留其余全部段、键与换行符。

    返回 ``(changed, updated_sections)``；文件不存在时创建只含目标 5 段的最小文件。
    """
    eff = _get_effective_config(cfg)
    desired = _desired_ini_values(eff)
    desired_lower = {k.lower(): (k, v) for k, v in desired.items()}
    path = Path(ini_path)

    if path.is_file():
        original, encoding = _detect_encoding_and_read(path)
        newline = "\r\n" if "\r\n" in original else "\n"
        has_trailing_nl = original.endswith(("\r\n", "\n"))
        lines = original.splitlines()
    else:
        original = ""
        encoding = "utf-8"
        newline = "\r\n"
        has_trailing_nl = True
        lines = []

    updated_sections: List[str] = []
    seen_sections = set()
    new_lines: List[str] = []
    current_key_lower: Optional[str] = None
    current_value_written = False

    def _flush_missing_value() -> None:
        nonlocal current_value_written
        if current_key_lower in desired_lower and not current_value_written:
            sec_name, target_val = desired_lower[current_key_lower]
            new_lines.append(f"Value = {target_val}")
            updated_sections.append(sec_name)
            current_value_written = True

    for line in lines:
        sec_m = _SECTION_RE.match(line)
        if sec_m:
            _flush_missing_value()
            sec_name = sec_m.group(1).strip()
            current_key_lower = sec_name.lower()
            current_value_written = False
            if current_key_lower in desired_lower:
                seen_sections.add(current_key_lower)
            new_lines.append(line)
            continue

        if current_key_lower in desired_lower:
            val_m = _VALUE_RE.match(line)
            if val_m and not current_value_written:
                sec_name, target_val = desired_lower[current_key_lower]
                old_val = val_m.group(2).strip()
                if old_val != target_val:
                    new_lines.append(f"{val_m.group(1)}{target_val}")
                    updated_sections.append(sec_name)
                else:
                    new_lines.append(line)
                current_value_written = True
                continue

        new_lines.append(line)

    _flush_missing_value()

    # 若原 config.ini 缺少目标段，补在末尾（若存在 [DEV] 则插在 [DEV] 之前以对齐芙芙启动器分区）
    missing_sections = [
        (sec_name, target_val)
        for sec_lower, (sec_name, target_val) in desired_lower.items()
        if sec_lower not in seen_sections
    ]
    if missing_sections:
        insert_idx = len(new_lines)
        for idx, line in enumerate(new_lines):
            sec_m = _SECTION_RE.match(line)
            if sec_m and sec_m.group(1).strip().lower() == "dev":
                insert_idx = idx
                break
        block: List[str] = []
        for sec_name, target_val in missing_sections:
            _, val_type, label = MANAGED_INI_SECTIONS[sec_name]
            if (insert_idx > 0 and new_lines[insert_idx - 1].strip()) or block:
                block.append("")
            block.extend([
                f"[{sec_name}]",
                f"Name = {label}",
                f"Type = {val_type}",
                f"Value = {target_val}",
            ])
            updated_sections.append(sec_name)
        if insert_idx < len(new_lines):
            block.append("")
        new_lines[insert_idx:insert_idx] = block

    rendered = newline.join(new_lines)
    if has_trailing_nl and rendered:
        rendered += newline

    if path.is_file() and rendered == original:
        return False, []

    if backup and path.is_file():
        _backup_plugin_ini(path)
    _atomic_write_text(path, rendered, encoding)
    return True, updated_sections


def should_use_for_exe(exe_path: str, cfg: Optional[Dict[str, Any]] = None) -> bool:
    """判断给定可执行文件是否应走原神插件注入启动。"""
    if not exe_path:
        return False
    if os.path.basename(str(exe_path)).strip().lower() != GENSHIN_EXE_NAME:
        return False
    return _get_effective_config(cfg)["enabled"]


# ── Win32 挂起创建 + LoadLibraryW 远程线程注入 ──────────────────────────

if sys.platform == "win32":
    from ctypes import wintypes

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

    def _configure_kernel32(kernel32) -> None:
        """为 64 位 Windows 显式声明句柄/指针参数与返回类型，防止地址截断。"""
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

        kernel32.VirtualAllocEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.c_size_t,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        kernel32.VirtualAllocEx.restype = ctypes.c_void_p

        kernel32.VirtualFreeEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.c_size_t,
            wintypes.DWORD,
        ]
        kernel32.VirtualFreeEx.restype = wintypes.BOOL

        kernel32.WriteProcessMemory.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        kernel32.WriteProcessMemory.restype = wintypes.BOOL

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p

        kernel32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        kernel32.GetProcAddress.restype = ctypes.c_void_p

        kernel32.CreateRemoteThread.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.CreateRemoteThread.restype = wintypes.HANDLE

        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD

        kernel32.GetExitCodeThread.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeThread.restype = wintypes.BOOL

        kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
        kernel32.ResumeThread.restype = wintypes.DWORD

        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL

        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL


def _load_kernel32():
    if sys.platform != "win32":
        raise OSError("DLL 注入仅支持 Windows")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _configure_kernel32(kernel32)
    return kernel32


def inject_dll_into_process(kernel32, h_process: int, dll_path: Path) -> Tuple[bool, str]:
    """向已创建（通常挂起）的目标进程注入 DLL（LoadLibraryW 远程线程）。"""
    payload = (str(Path(dll_path).resolve()) + "\0").encode("utf-16le")
    remote_mem = kernel32.VirtualAllocEx(
        h_process, None, len(payload), _MEM_COMMIT_RESERVE, _PAGE_READWRITE
    )
    if not remote_mem:
        return False, f"VirtualAllocEx 失败 (err={ctypes.get_last_error()})"

    thread_handle = None
    thread_created = False
    wait_completed = False
    try:
        written = ctypes.c_size_t(0)
        ok = kernel32.WriteProcessMemory(
            h_process, remote_mem, payload, len(payload), ctypes.byref(written)
        )
        if not ok:
            return False, f"WriteProcessMemory 失败 (err={ctypes.get_last_error()})"

        h_k32 = kernel32.GetModuleHandleW("kernel32.dll")
        load_library_w = kernel32.GetProcAddress(h_k32, b"LoadLibraryW") if h_k32 else None
        if not load_library_w:
            return False, f"GetProcAddress(LoadLibraryW) 失败 (err={ctypes.get_last_error()})"

        tid = wintypes.DWORD(0)
        thread_handle = kernel32.CreateRemoteThread(
            h_process, None, 0, load_library_w, remote_mem, 0, ctypes.byref(tid)
        )
        if not thread_handle:
            return False, f"CreateRemoteThread 失败 (err={ctypes.get_last_error()})"
        thread_created = True

        wait_rc = kernel32.WaitForSingleObject(thread_handle, INJECT_WAIT_TIMEOUT_MS)
        if wait_rc != _WAIT_OBJECT_0:
            return False, f"等待注入线程超时或失败 (wait={wait_rc})"
        wait_completed = True

        exit_code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeThread(thread_handle, ctypes.byref(exit_code)):
            return False, f"GetExitCodeThread 失败 (err={ctypes.get_last_error()})"
        if exit_code.value == 0:
            return False, "LoadLibraryW 返回 NULL（DLL 加载失败或被拦截）"
        return True, f"注入成功 (module=0x{exit_code.value:x})"
    finally:
        if thread_handle:
            kernel32.CloseHandle(thread_handle)
        # 远程线程已启动但未确认退出（超时或等待抛异常）时，线程可能仍在读取
        # remote_mem，此时释放会在目标进程制造 UAF。
        if not thread_created or wait_completed:
            kernel32.VirtualFreeEx(h_process, remote_mem, 0, _MEM_RELEASE)


def launch_exe_with_dll(
    exe_path: str | Path,
    dll_path: str | Path,
    game_args: str = "",
    work_dir: Optional[str | Path] = None,
) -> Tuple[Optional[int], bool, str]:
    """以挂起模式拉起游戏进程、注入 DLL、恢复主线程。

    返回 ``(pid, ok, message)``。注入失败时立即终止挂起进程并关闭句柄。
    """
    exe = Path(exe_path)
    dll = Path(dll_path)
    if sys.platform != "win32":
        return None, False, "DLL 注入仅支持 Windows"
    if not exe.is_file():
        return None, False, f"游戏程序不存在: {exe}"
    if not dll.is_file():
        return None, False, f"插件 DLL 不存在: {dll}"
    try:
        dll_size = dll.stat().st_size
    except OSError as exc:
        return None, False, f"无法读取插件 DLL: {exc}"
    if dll_size < MIN_DLL_SIZE_BYTES:
        return None, False, f"插件 DLL 体积异常 ({dll_size} bytes)，疑似损坏"

    cwd = str(Path(work_dir) if work_dir else exe.parent)
    args = str(game_args or "").strip()
    cmd_line = f'"{exe}" {args}' if args else f'"{exe}"'
    cmd_buf = ctypes.create_unicode_buffer(cmd_line)

    kernel32 = _load_kernel32()
    si = _STARTUPINFOW()
    si.cb = ctypes.sizeof(_STARTUPINFOW)
    pi = _PROCESS_INFORMATION()

    created = kernel32.CreateProcessW(
        str(exe),
        cmd_buf,
        None,
        None,
        False,
        _CREATE_SUSPENDED,
        None,
        cwd,
        ctypes.byref(si),
        ctypes.byref(pi),
    )
    if not created:
        err = ctypes.get_last_error()
        return None, False, f"CreateProcessW 失败 (err={err})"

    try:
        injected, inject_msg = inject_dll_into_process(kernel32, pi.hProcess, dll)
        if not injected:
            kernel32.TerminateProcess(pi.hProcess, 1)
            return None, False, inject_msg
        if kernel32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
            err = ctypes.get_last_error()
            kernel32.TerminateProcess(pi.hProcess, 1)
            return None, False, f"ResumeThread 失败 (err={err})"
        return int(pi.dwProcessId), True, inject_msg
    finally:
        if pi.hThread:
            kernel32.CloseHandle(pi.hThread)
        if pi.hProcess:
            kernel32.CloseHandle(pi.hProcess)


def launch_genshin_with_unlocker(
    exe_path: str | Path,
    logger: Optional[logging.Logger] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[int], bool, str]:
    """按 ``mode`` 启动 ``YuanShen.exe``（external=纯自研外部解帧，fufu_plugin=DLL 注入）。"""
    log = logger or LOGGER
    eff = _get_effective_config(cfg)
    if eff["mode"] == "external":
        from .genshin_fps_unlocker import start_fps_unlock_for_launch

        if not eff["fps_unlock"]:
            return None, False, "未勾选「解锁帧率限制」，无需启动外部解帧"
        pid, ok, msg = start_fps_unlock_for_launch(
            exe_path,
            target_fps=eff["target_fps"],
            power_save=eff["power_save"],
            game_args=eff["game_args"],
            logger=log,
        )
        if ok:
            log.info("[原神解帧] 外部解帧已启动 (PID=%s, target=%s, power_save=%s)",
                     pid, eff["target_fps"], eff["power_save"])
        else:
            log.warning("[原神解帧] 外部解帧启动失败: %s", msg)
        return pid, ok, msg

    if eff["mode"] == "island_lite":
        dll_path = resolve_island_lite_dll_path()
        if dll_path is None:
            msg = (
                f"未找到自研离线插件 {ISLAND_LITE_DLL_NAME}"
                "（请运行 tools/genshin_island_lite/build.bat 编译）"
            )
            log.warning("[原神内联] %s", msg)
            return None, False, msg
        ini_path = resolve_plugin_config_path(dll_path)
        try:
            changed, updated = sync_plugin_config_ini(ini_path, eff, backup=False)
            if changed:
                log.info(
                    "[原神内联] 已同步 config.ini (%s): %s",
                    ini_path,
                    ", ".join(updated),
                )
        except Exception as exc:
            log.warning("[原神内联] 同步 config.ini 失败（将继续尝试注入）: %s", exc)
        log.info(
            "[原神内联] 正在注入启动 YuanShen.exe "
            "(fps=%s/%s, 防弹窗=%s, 关VSync=%s, 移除队伍条=%s)",
            eff["fps_unlock"],
            eff["target_fps"],
            eff["prevent_detection_popup"],
            eff["vsync_override"],
            eff["remove_team_anim"],
        )
        pid, ok, msg = launch_exe_with_dll(exe_path, dll_path, game_args=eff["game_args"])
        if ok:
            log.info("[原神内联] 启动并注入成功 (PID=%s): %s", pid, msg)
        else:
            log.warning("[原神内联] 启动或注入失败: %s", msg)
        return pid, ok, msg

    dll_path = resolve_dll_path(eff)
    if dll_path is None:
        msg = (
            f"未找到 {PLUGIN_DLL_NAME}（请确认已安装芙芙启动器，或在配置中指定 dll_path）"
        )
        log.warning("[原神插件] %s", msg)
        return None, False, msg

    ini_path = resolve_plugin_config_path(dll_path)
    try:
        changed, updated = sync_plugin_config_ini(ini_path, eff, backup=True)
        if changed:
            log.info(
                "[原神插件] 已同步 config.ini (%s): %s",
                ini_path,
                ", ".join(updated),
            )
    except Exception as exc:
        log.warning("[原神插件] 同步 config.ini 失败（将继续尝试注入）: %s", exc)

    log.info(
        "[原神插件] 正在注入启动 YuanShen.exe (fps=%s/%s, 防弹窗=%s, 反虚化=%s, 移除队伍条=%s)",
        eff["fps_unlock"],
        eff["target_fps"],
        eff["prevent_detection_popup"],
        eff["disable_char_fade"],
        eff["remove_team_anim"],
    )
    pid, ok, msg = launch_exe_with_dll(exe_path, dll_path, game_args=eff["game_args"])
    if ok:
        log.info("[原神插件] 启动并注入成功 (PID=%s): %s", pid, msg)
    else:
        log.warning("[原神插件] 启动或注入失败: %s", msg)
    return pid, ok, msg


def get_status(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """供 GUI / 诊断使用的插件与自研解帧状态快照（无副作用）。"""
    from .genshin_fps_unlocker import get_external_status

    eff = _get_effective_config(cfg)
    dll_path = resolve_dll_path(eff)
    island_lite_dll = resolve_island_lite_dll_path()
    ini_path = resolve_plugin_config_path(dll_path) if dll_path else None
    ini_values = parse_plugin_ini_values(ini_path) if ini_path and ini_path.is_file() else {}
    return {
        **eff,
        "dll_found": dll_path is not None,
        "resolved_dll_path": str(dll_path) if dll_path else "",
        "island_lite_dll_found": island_lite_dll is not None,
        "island_lite_dll_path": str(island_lite_dll) if island_lite_dll else "",
        "ini_path": str(ini_path) if ini_path else "",
        "ini_exists": bool(ini_path and ini_path.is_file()),
        "ini_values": {k: ini_values.get(k, "") for k in MANAGED_INI_SECTIONS},
        "external": get_external_status(),
    }


def maybe_prelaunch_for_bettergi(
    controller,
    app_name: str,
    config: Dict[str, Any],
    game_display: str,
    *,
    stop_check: Optional[Callable[[], bool]] = None,
) -> bool:
    """原神一条龙启动 BetterGI 前，按配置先用解帧/注入方式拉起 YuanShen.exe。

    返回 True 表示已成功拉起（或无需介入）；失败只记警告并交回 BetterGI 自行启动，
    避免因异常阻断日常。
    """
    if app_name != "GenshinImpact":
        return True
    if config.get("prelaunch_flow"):
        return True  # 前置流程（如 GenshinLauncher）走 foreground_flow_runner 分支
    eff = _get_effective_config()
    if not eff["enabled"]:
        return True
    exe_path = str(
        (config.get("game") or {}).get("exe_path")
        or (config.get("_discovery") or {}).get("game_exe_path")
        or ""
    ).strip()
    if not exe_path or not os.path.isfile(exe_path):
        controller.logger.warning(
            "[%s] 已启用原神解帧，但未配置有效 YuanShen.exe 路径，交回 BetterGI 启动",
            game_display,
        )
        return True

    from .process_supervisor import ProcessSupervisor

    existing = ProcessSupervisor.find_process_snapshot("YuanShen.exe", exact_name=True)
    if existing is not None:
        if eff["mode"] == "external" and eff["fps_unlock"]:
            from .genshin_fps_unlocker import attach_fps_unlock_to_pid

            attach_fps_unlock_to_pid(
                existing.pid,
                exe_path,
                target_fps=eff["target_fps"],
                power_save=eff["power_save"],
                logger=controller.logger,
            )
        return True

    pid, ok, msg = launch_genshin_with_unlocker(exe_path, logger=controller.logger, cfg=eff)
    if not ok or not pid:
        controller.logger.warning(
            "[%s] 原神解帧启动失败（%s），交回 BetterGI 自行启动", game_display, msg
        )
        return False

    # 稍等窗口出现再放 BetterGI 接管，避免 BetterGI 误判未启动而拉第二个客户端
    wait_deadline = time.time() + 45.0
    while time.time() < wait_deadline:
        if stop_check and stop_check():
            return False
        if controller._find_visible_window_by_pid(pid):
            controller.logger.info("[%s] 原神游戏窗口已就绪 (PID=%s)", game_display, pid)
            return True
        if not _sleep(1.0, stop_check):
            return False
    controller.logger.info(
        "[%s] 原神游戏进程已启动 (PID=%s)，继续启动 BetterGI", game_display, pid
    )
    return True
