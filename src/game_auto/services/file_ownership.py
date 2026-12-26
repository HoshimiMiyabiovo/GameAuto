# -*- coding: utf-8 -*-
"""保存文件时把所有者归还给当前登录用户的权限修复（Windows）。

背景：项目以管理员（UAC 提权）运行时，进程令牌的默认所有者是
BUILTIN\\Administrators，于是它落盘的 app_config.json / 日志 / 证据图 /
workflow.sqlite3 等都变成管理员组所有。之后普通权限的编辑器、资源管理器、
同步工具或用户本人操作这些文件时会遇到改不动、删不掉、提示需要管理员权限
等问题。本模块在保存文件后把所有者改成**当前交互登录用户**，并给该用户
显式授予完全控制；GUI/CLI 启动时还会后台扫一遍已有文件，把历史上管理员
跑出来的文件一并修正。

关键约定：
- 目标用户取**活动交互会话**的用户（WTSEnumerateSessions +
  WTSQuerySessionInformation），而不是当前进程令牌用户：用计划任务/SYSTEM 启动时
  令牌用户是 SYSTEM，真正该拿到文件所有权的是当时坐在桌面前的登录用户。
  进程自己就在交互会话里（正常提权启动）时优先取该会话的用户；取不到会话用户
  时回退当前进程用户（getpass.getuser）。
- 只用 ctypes 调 Win32 API（不依赖 pywin32、不起子进程）；修改前先尝试打开令牌里的
  SeTakeOwnershipPrivilege / SeRestorePrivilege（UAC 提权令牌默认持有但未启用）。
- **永不向保存链路抛异常**：ensure_owner_full_control 失败只返回 False 并按错误码
  节流记一条 warning（例如 FAT32/exFAT 盘不支持 ACL、被安全软件拦截），保存本身
  必须照常成功。
- 所有者已经是登录用户时直接返回 True，不重复改 DACL：本项目文件都从仓库/运行时
  目录继承用户完全控制，重复写 DACL 没收益，还会让非提权进程在 ACL 受限环境下
  无谓失败。其余情况（提权进程新落盘的文件所有者为 Administrators）改所有者 +
  合并一条显式「登录用户完全控制」ACE，目录用可继承 ACE。
- 非 Windows 平台一律 no-op（返回 False），测试/CI 不依赖本模块生效。

数据流：
    settings.manager.atomic_write_json / logging handler / 图片与缓存保存点 ...
        └─ ensure_owner_full_control(path)
              ├─ get_logged_in_user()  → 'DOMAIN\\user'（lru_cache）
              ├─ LookupAccountNameW    → SID（进程内缓存）
              └─ GetNamedSecurityInfoW / SetNamedSecurityInfoW /
                 SetEntriesInAclW      → 所有者归用户 + 显式 (F) ACE
    app.gui / app.cli 启动
        └─ start_ownership_repair_async()
              └─ repair_existing_ownership() 后台线程修历史文件（仅所有者不符才改）
"""
from __future__ import annotations

import ctypes
import functools
import getpass
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

LOGGER = logging.getLogger("GameAutomation")

# Win32 常量（值取自 winnt.h / accctrl.h / wtsapi32.h）
_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x00000001
_DACL_SECURITY_INFORMATION = 0x00000004
_TOKEN_ADJUST_PRIVILEGES = 0x0020
_TOKEN_QUERY = 0x0008
_SE_PRIVILEGE_ENABLED = 0x00000002
_GRANT_ACCESS = 1
_NO_INHERITANCE = 0
_SUB_CONTAINERS_AND_OBJECTS_INHERIT = 0x3
_FILE_ALL_ACCESS = 0x001F01FF
_TRUSTEE_IS_SID = 0
_TRUSTEE_IS_USER = 1
_WTS_CURRENT_SERVER_HANDLE = None
_WTS_ACTIVE = 0
_WTS_CONNECTED = 1
_WTS_USER_NAME = 5
_WTS_DOMAIN_NAME = 7

if os.name == "nt":
    from ctypes import wintypes

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)

    class _WTS_SESSION_INFO_W(ctypes.Structure):
        _fields_ = [
            ("SessionId", wintypes.DWORD),
            ("pWinStationName", wintypes.LPWSTR),
            ("State", ctypes.c_int),
        ]

    class _LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class _LUID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Luid", _LUID), ("Attributes", wintypes.DWORD)]

    class _TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", _LUID_AND_ATTRIBUTES * 1)]

    class _TRUSTEE_W(ctypes.Structure):
        _fields_ = [
            ("pMultipleTrustee", ctypes.c_void_p),
            ("MultipleTrusteeOperation", ctypes.c_int),
            ("TrusteeForm", ctypes.c_int),
            ("TrusteeType", ctypes.c_int),
            ("ptstrName", ctypes.c_void_p),
        ]

    class _EXPLICIT_ACCESS_W(ctypes.Structure):
        _fields_ = [
            ("grfAccessPermissions", wintypes.DWORD),
            ("grfAccessMode", ctypes.c_int),
            ("grfInheritance", wintypes.DWORD),
            ("Trustee", _TRUSTEE_W),
        ]

    # 全部显式声明 argtypes/restype：64 位下指针/句柄按默认 c_int 传会被截断
    _advapi32.LookupAccountNameW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
    ]
    _advapi32.LookupAccountNameW.restype = wintypes.BOOL
    _advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ]
    _advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.SetEntriesInAclW.argtypes = [
        wintypes.ULONG, ctypes.POINTER(_EXPLICIT_ACCESS_W), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _advapi32.SetEntriesInAclW.restype = wintypes.DWORD
    _advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _advapi32.EqualSid.restype = wintypes.BOOL
    _advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _advapi32.OpenProcessToken.restype = wintypes.BOOL
    _advapi32.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_LUID)]
    _advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
    _advapi32.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(_TOKEN_PRIVILEGES),
        wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
    ]
    _advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.GetCurrentProcessId.restype = wintypes.DWORD
    _kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
    _wtsapi32.WTSEnumerateSessionsW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_WTS_SESSION_INFO_W)), ctypes.POINTER(wintypes.DWORD),
    ]
    _wtsapi32.WTSEnumerateSessionsW.restype = wintypes.BOOL
    _wtsapi32.WTSQuerySessionInformationW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD),
    ]
    _wtsapi32.WTSQuerySessionInformationW.restype = wintypes.BOOL
    _wtsapi32.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    _wtsapi32.WTSFreeMemory.restype = None

_SID_CACHE: Dict[str, bytes] = {}
_SID_LOCK = threading.Lock()
_PRIVILEGES_READY = False
_PRIVILEGE_LOCK = threading.Lock()
_WARNED_KEYS: set = set()
_WARN_LOCK = threading.Lock()
_REPAIR_STARTED = False
_REPAIR_LOCK = threading.Lock()


def _warn_once(key: str, message: str, *args: Any) -> bool:
    """同类失败每进程只提示一次（避免每次保存刷屏）；返回本次是否真的打了 warning。"""
    with _WARN_LOCK:
        if key in _WARNED_KEYS:
            return False
        _WARNED_KEYS.add(key)
    LOGGER.warning(message, *args)
    return True


def _format_win_error(code: int) -> str:
    try:
        return ctypes.FormatError(code).strip() or f"错误码 {code}"
    except Exception:  # 格式化系统错误文案失败时退回数字
        return f"错误码 {code}"


def _query_session_text(session_id: int, info_class: int) -> str:
    """查询 WTS 会话的字符串信息（用户名/域）；失败返回空串。"""
    buffer = ctypes.c_void_p()
    size = wintypes.DWORD()
    if not _wtsapi32.WTSQuerySessionInformationW(
        _WTS_CURRENT_SERVER_HANDLE, session_id, info_class, ctypes.byref(buffer), ctypes.byref(size)
    ):
        return ""
    try:
        if not buffer.value or size.value <= 0:
            return ""
        return ctypes.wstring_at(buffer.value)
    finally:
        _wtsapi32.WTSFreeMemory(buffer)


def _account_for_session(session_id: int) -> Optional[str]:
    """会话号 → DOMAIN\\user；空用户/系统账户返回 None。"""
    user = _query_session_text(session_id, _WTS_USER_NAME).strip()
    if not user:
        return None
    if user.upper() in ("SYSTEM", "LOCAL SERVICE", "NETWORK SERVICE"):
        return None
    domain = _query_session_text(session_id, _WTS_DOMAIN_NAME).strip()
    return f"{domain}\\{user}" if domain else user


def _active_session_account() -> Optional[str]:
    """找当前登录用户（DOMAIN\\user）：优先本进程所在交互会话，其次活动/已连接会话。

    - 进程自己就在交互会话（SessionId != 0，正常 UAC 提权/普通启动）时直接取该
      会话用户——多会话（控制台 + RDP）下谁拉起进程就归谁，不会被会话号更小的
      另一个会话抢走；
    - 进程在会话 0（计划任务/SYSTEM/服务）时枚举会话：优先 Active，其次 Connected，
      跳过系统账户（登录界面空用户 / SYSTEM）。
    """
    current_session = wintypes.DWORD(0)
    if _kernel32.ProcessIdToSessionId(_kernel32.GetCurrentProcessId(), ctypes.byref(current_session)) and current_session.value != 0:
        account = _account_for_session(int(current_session.value))
        if account:
            return account
    session_info = ctypes.POINTER(_WTS_SESSION_INFO_W)()
    count = wintypes.DWORD()
    if not _wtsapi32.WTSEnumerateSessionsW(
        _WTS_CURRENT_SERVER_HANDLE, 0, 1, ctypes.byref(session_info), ctypes.byref(count)
    ):
        return None
    candidates: List[tuple] = []
    try:
        for index in range(count.value):
            info = session_info[index]
            if info.SessionId == 0:
                continue
            if info.State == _WTS_ACTIVE:
                candidates.append((0, info.SessionId))
            elif info.State == _WTS_CONNECTED:
                candidates.append((1, info.SessionId))
    finally:
        _wtsapi32.WTSFreeMemory(session_info)
    for _, session_id in sorted(candidates):
        account = _account_for_session(int(session_id))
        if account:
            return account
    return None


@functools.lru_cache(maxsize=1)
def get_logged_in_user() -> Optional[str]:
    """返回当前交互登录用户（DOMAIN\\user）；取不到时回退当前进程用户，再失败返回 None。

    lru_cache：一次进程内用户不变；测试可调用 get_logged_in_user.cache_clear() 重置。
    """
    if os.name != "nt":
        return None
    account = ""
    try:
        account = _active_session_account() or ""
    except Exception as exc:  # 会话枚举基础设施失败：走进程用户兜底，不影响保存
        LOGGER.debug("[文件所有者] 查询交互登录会话失败，回退进程用户: %s", exc)
    if not account:
        try:
            account = getpass.getuser() or ""
        except Exception as exc:  # 环境变量缺失等
            LOGGER.debug("[文件所有者] 取进程用户名失败: %s", exc)
        if not account:
            account = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    return account or None


def _lookup_account_name_sid(account: str) -> Optional[bytes]:
    """LookupAccountNameW：账户名 → SID 字节串；解析失败返回 None。"""
    sid_size = wintypes.DWORD(0)
    domain_size = wintypes.DWORD(0)
    sid_use = wintypes.DWORD(0)
    _advapi32.LookupAccountNameW(
        None, account, None, ctypes.byref(sid_size), None, ctypes.byref(domain_size), ctypes.byref(sid_use)
    )
    if sid_size.value == 0:
        return None
    sid_buf = (ctypes.c_byte * sid_size.value)()
    domain_buf = ctypes.create_unicode_buffer(domain_size.value + 1)
    ok = _advapi32.LookupAccountNameW(
        None, account, sid_buf, ctypes.byref(sid_size), domain_buf, ctypes.byref(domain_size), ctypes.byref(sid_use)
    )
    if not ok:
        return None
    return bytes(sid_buf)


def _lookup_sid_bytes(account: str) -> Optional[bytes]:
    """账户名 → SID 字节串（带进程内缓存）；带域前缀失败时再试裸用户名。"""
    with _SID_LOCK:
        cached = _SID_CACHE.get(account)
    if cached is not None:
        return cached
    names = [account]
    if "\\" in account:
        bare = account.rsplit("\\", 1)[-1]
        if bare and bare not in names:
            names.append(bare)
    for name in names:
        sid = _lookup_account_name_sid(name)
        if sid is not None:
            with _SID_LOCK:
                _SID_CACHE[account] = sid
            return sid
    return None


def _sid_handle(sid_bytes: bytes) -> tuple:
    """把 SID 字节串包成 (缓冲区, c_void_p)；缓冲区必须活到本次 API 调用结束。"""
    buf = (ctypes.c_byte * len(sid_bytes)).from_buffer_copy(sid_bytes)
    return buf, ctypes.cast(buf, ctypes.c_void_p)


def _ensure_owner_privileges() -> None:
    """启用 SeTakeOwnershipPrivilege / SeRestorePrivilege（每进程一次）。

    提权管理员令牌默认持有这两个特权但处于禁用态，不改所有者到他人名下会
    得到 ERROR_INVALID_OWNER / ERROR_PRIVILEGE_NOT_HELD。非管理员令牌缺该特权
    （AdjustTokenPrivileges 返回 ERROR_NOT_ALL_ASSIGNED=1300），这里静默跳过——
    所有者已是登录用户的普通文件无需特权也会走提前返回分支。
    """
    global _PRIVILEGES_READY
    if _PRIVILEGES_READY:
        return
    with _PRIVILEGE_LOCK:
        if _PRIVILEGES_READY:
            return
        token = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(
            _kernel32.GetCurrentProcess(), _TOKEN_ADJUST_PRIVILEGES | _TOKEN_QUERY, ctypes.byref(token)
        ):
            LOGGER.debug("[文件所有者] OpenProcessToken 失败 err=%s", ctypes.get_last_error())
            return
        try:
            for name in ("SeTakeOwnershipPrivilege", "SeRestorePrivilege"):
                luid = _LUID()
                if not _advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                    continue
                privileges = _TOKEN_PRIVILEGES()
                privileges.PrivilegeCount = 1
                privileges.Privileges[0].Luid = luid
                privileges.Privileges[0].Attributes = _SE_PRIVILEGE_ENABLED
                if not _advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(privileges), 0, None, None):
                    LOGGER.debug("[文件所有者] 启用特权 %s 失败 err=%s", name, ctypes.get_last_error())
            _PRIVILEGES_READY = True
        finally:
            _kernel32.CloseHandle(token)


def _owner_matches(path: str, sid_ptr: Any) -> Optional[bool]:
    """当前所有者是否目标 SID；True/False，查询本身失败返回 None。"""
    owner = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    err = _advapi32.GetNamedSecurityInfoW(
        path, _SE_FILE_OBJECT, _OWNER_SECURITY_INFORMATION,
        ctypes.byref(owner), None, None, None, ctypes.byref(sd),
    )
    if err != 0:
        return None
    try:
        if not owner.value:
            return None
        return bool(_advapi32.EqualSid(owner, sid_ptr))
    finally:
        if sd.value:
            _kernel32.LocalFree(sd)


def _apply_owner_and_acl(path: str, sid_ptr: Any, is_dir: bool) -> int:
    """改所有者 + 合并「登录用户完全控制」ACE；返回 Win32 错误码，0 = 成功。"""
    # 1) 改所有者：从 Administrators/SYSTEM 名下取回需要 SeTakeOwnership/SeRestore
    err = _advapi32.SetNamedSecurityInfoW(
        path, _SE_FILE_OBJECT, _OWNER_SECURITY_INFORMATION, sid_ptr, None, None, None
    )
    if err != 0:
        return err
    # 2) 在原 DACL 上合并显式 ACE（保留原有继承与其它主体，重复 ACE 由
    #    SetEntriesInAcl 自动合并）；目录用可继承 ACE，后续落入该目录的文件自带用户完全控制
    dacl = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    err = _advapi32.GetNamedSecurityInfoW(
        path, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION,
        None, None, ctypes.byref(dacl), None, ctypes.byref(sd),
    )
    if err != 0:
        return err
    new_acl = ctypes.c_void_p()
    try:
        explicit = _EXPLICIT_ACCESS_W()
        explicit.grfAccessPermissions = _FILE_ALL_ACCESS
        explicit.grfAccessMode = _GRANT_ACCESS
        explicit.grfInheritance = _SUB_CONTAINERS_AND_OBJECTS_INHERIT if is_dir else _NO_INHERITANCE
        explicit.Trustee.pMultipleTrustee = None
        explicit.Trustee.MultipleTrusteeOperation = 0
        explicit.Trustee.TrusteeForm = _TRUSTEE_IS_SID
        explicit.Trustee.TrusteeType = _TRUSTEE_IS_USER
        explicit.Trustee.ptstrName = sid_ptr
        err = _advapi32.SetEntriesInAclW(1, ctypes.byref(explicit), dacl, ctypes.byref(new_acl))
        if err != 0:
            return err
        return int(_advapi32.SetNamedSecurityInfoW(
            path, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION, None, None, new_acl, None
        ))
    finally:
        if new_acl.value:
            _kernel32.LocalFree(new_acl)
        if sd.value:
            _kernel32.LocalFree(sd)


def _fix_path_with_sid(sid: tuple, path: str, is_dir: bool) -> bool:
    """修正单个路径；已归属登录用户直接成功，失败按错误码节流告警。"""
    _, sid_ptr = sid
    try:
        if _owner_matches(path, sid_ptr) is True:
            return True
        err = _apply_owner_and_acl(path, sid_ptr, is_dir)
        if err == 0:
            return True
        first = _warn_once(
            f"acl:{err}",
            "[文件所有者] 修正 %s 失败（WinError %s）：%s；后续同类失败只记 debug",
            path, err, _format_win_error(err),
        )
        if not first:
            LOGGER.debug("[文件所有者] 修正 %s 失败 err=%s", path, err)
        return False
    except Exception as exc:  # ctypes 参数/环境异常不向保存链路扩散
        LOGGER.debug("[文件所有者] 修正 %s 异常: %s", path, exc)
        return False


def ensure_owner_full_control(path: Any, user: Optional[str] = None, *, recursive: bool = False) -> bool:
    """把 path 的所有者改为当前登录用户并授予其完全控制；**永不抛异常**。

    参数：
        path: 已落盘的文件或目录（不存在的路径直接返回 False）。
        user: 可选的 'DOMAIN\\user' 或用户名覆盖；默认 get_logged_in_user()。
        recursive: 目录时是否递归处理子项（默认 False，只处理目录本身）。
    返回：
        True 表示已是登录用户所有、或本次修正成功；False 表示无法修正（非 Windows、
        找不到用户/SID、Win32 调用失败等）。结果不影响调用方保存文件。
    """
    if os.name != "nt":
        return False
    try:
        target = Path(os.fspath(path))
        if not target.exists():
            return False
        account = user or get_logged_in_user()
        if not account:
            _warn_once("no-user", "[文件所有者] 取不到当前登录用户，跳过所有权修正")
            return False
        sid_bytes = _lookup_sid_bytes(account)
        if sid_bytes is None:
            _warn_once(f"sid:{account}", "[文件所有者] 无法解析登录用户 %s 的 SID，跳过所有权修正", account)
            return False
        _ensure_owner_privileges()
        sid = _sid_handle(sid_bytes)
        is_dir = target.is_dir()
        abs_path = os.path.abspath(str(target))
        if not recursive or not is_dir:
            return _fix_path_with_sid(sid, abs_path, is_dir)
        ok = _fix_path_with_sid(sid, abs_path, True)
        for dirpath, dirnames, filenames in os.walk(abs_path):
            for name in dirnames:
                if not _fix_path_with_sid(sid, os.path.join(dirpath, name), True):
                    ok = False
            for name in filenames:
                if not _fix_path_with_sid(sid, os.path.join(dirpath, name), False):
                    ok = False
        return ok
    except Exception as exc:  # 保存链路兜底：权限修复失败绝不能把文件保存带崩
        LOGGER.warning("[文件所有者] 修正 %s 异常: %s", path, exc, exc_info=True)
        return False


def _default_repair_targets() -> List[Path]:
    """默认存量修复范围：配置 + 本应用会写入的运行数据目录 + 点击序列。

    data/okww、data/reference、data/models 等第三方/素材大目录（okww 就有 3 万+文件）
    不扫：逐项改所有者会拖慢启动，安装器装完会自己递归修。
    """
    from ..settings import _layout as _paths

    targets: List[Path] = [
        _paths.APP_CONFIG_PATH,
        Path(str(_paths.APP_CONFIG_PATH) + ".bak"),
        _paths.FLOW_CONFIG_PATH,
    ]
    for name in ("logs", "artifacts", "cache", "backups", "tmp"):
        targets.append(_paths.DATA_DIR / name)
    for name in ("workflow.sqlite3", "workflow.sqlite3-wal", "workflow.sqlite3-shm"):
        targets.append(_paths.DATA_DIR / name)
    # 受保护序列备份 .protected_backup 在 CLICK_SEQUENCES_DIR 子目录里，随目录一起扫
    targets.append(_paths.CLICK_SEQUENCES_DIR)
    return targets


def _visit_repair_entry(sid: tuple, path: str, is_dir: bool, stats: Dict[str, int]) -> None:
    stats["scanned"] += 1
    try:
        _, sid_ptr = sid
        if _owner_matches(path, sid_ptr) is True:
            return
        err = _apply_owner_and_acl(path, sid_ptr, is_dir)
        if err == 0:
            stats["fixed"] += 1
            return
        if err == 2:  # ERROR_FILE_NOT_FOUND：扫描期间被清理的临时文件，不算失败
            return
        stats["failed"] += 1
        first = _warn_once(
            f"acl:{err}",
            "[文件所有者] 修正 %s 失败（WinError %s）：%s；后续同类失败只记 debug",
            path, err, _format_win_error(err),
        )
        if not first:
            LOGGER.debug("[文件所有者] 修正 %s 失败 err=%s", path, err)
    except Exception as exc:
        stats["failed"] += 1
        LOGGER.debug("[文件所有者] 扫描 %s 异常: %s", path, exc)


def repair_existing_ownership(
    paths: Optional[Sequence[Any]] = None,
    *,
    extra_paths: Optional[Sequence[Any]] = None,
) -> Dict[str, int]:
    """扫已有文件：所有者不是登录用户的才修正（GUI/CLI 启动时后台调用）。

    paths 给定时只扫这些路径；否则扫 _default_repair_targets()。返回
    {'scanned': 扫描条目数, 'fixed': 修正成功数, 'failed': 修正失败数}。
    任何异常都不上抛（存量修复只是兜底，不能影响启动）。
    """
    stats = {"scanned": 0, "fixed": 0, "failed": 0}
    if os.name != "nt":
        return stats
    try:
        account = get_logged_in_user()
        if not account:
            return stats
        sid_bytes = _lookup_sid_bytes(account)
        if sid_bytes is None:
            return stats
        _ensure_owner_privileges()
        sid = _sid_handle(sid_bytes)
        targets: List[Any] = list(paths) if paths is not None else _default_repair_targets()
        if extra_paths:
            targets.extend(extra_paths)
        for raw in targets:
            try:
                target = Path(os.fspath(raw))
            except TypeError:
                continue
            if not target.exists():
                continue
            if target.is_file():
                _visit_repair_entry(sid, os.path.abspath(str(target)), False, stats)
            elif target.is_dir():
                root = os.path.abspath(str(target))
                _visit_repair_entry(sid, root, True, stats)
                for dirpath, dirnames, filenames in os.walk(root):
                    for name in dirnames:
                        _visit_repair_entry(sid, os.path.join(dirpath, name), True, stats)
                    for name in filenames:
                        _visit_repair_entry(sid, os.path.join(dirpath, name), False, stats)
    except Exception as exc:  # 启动后台任务：任何失败只记日志
        LOGGER.warning("[文件所有者] 存量修复异常: %s", exc, exc_info=True)
        return stats
    if stats["fixed"] or stats["failed"]:
        LOGGER.info(
            "[文件所有者] 存量文件修正完成：扫描 %s，修正 %s，失败 %s（目标用户 %s）",
            stats["scanned"], stats["fixed"], stats["failed"], get_logged_in_user(),
        )
    else:
        LOGGER.debug("[文件所有者] 存量文件无需修正：扫描 %s", stats["scanned"])
    return stats


def start_ownership_repair_async() -> Optional[threading.Thread]:
    """GUI/CLI 启动边界调用：后台线程修历史文件（幂等，重复调用只起一次）。

    测试进程（is_test_process）直接返回 None，避免套件改生产文件权限。
    """
    global _REPAIR_STARTED
    if os.name != "nt":
        return None
    try:
        from ..settings._layout import is_test_process

        if is_test_process():
            return None
    except Exception:
        return None
    with _REPAIR_LOCK:
        if _REPAIR_STARTED:
            return None
        _REPAIR_STARTED = True
    try:
        thread = threading.Thread(target=repair_existing_ownership, name="FileOwnerRepair", daemon=True)
        thread.start()
        return thread
    except Exception as exc:  # 起线程失败（极端）不能影响启动
        LOGGER.debug("[文件所有者] 启动后台存量修复失败: %s", exc)
        return None
