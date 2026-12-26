"""Windows 会话助手（WTS）：子会话特性开关、会话归属判断、注销。

全部走 ctypes 直接调 wtsapi32/kernel32，不引第三方库；除 enable()（需要管理员）
外都可无提权调用。复刻自上游 ok/child_session/win_api.py。
"""

import ctypes
import hashlib
import os
import sys
import winreg
from ctypes import wintypes

NO_SESSION = 0xFFFFFFFF
_WTS_CONNECT_STATE = 14
_WTS_CLIENT_NAME = 10
_WTS_IS_REMOTE_SESSION = 29
# WTS_CONNECTSTATE_CLASS 枚举值 → 可读名（window_info/状态展示用）
_STATES = ('Active', 'Connected', 'ConnectQuery', 'Shadow', 'Disconnected', 'Idle', 'Listen', 'Reset', 'Down',
           'Init')
BS = chr(92)


def _wts():
    return ctypes.WinDLL('wtsapi32', use_last_error=True)


def _kernel32():
    return ctypes.WinDLL('kernel32', use_last_error=True)


def mstscax_dll_path() -> str:
    """mstscax.dll 的完整路径（RDP ActiveX 控件的 COM 类型库来源）。

    Windows 不一定装在 C 盘，一律从 SystemRoot 环境变量拼（未设置/为空回退
    C:\\Windows）。32 位 Python 跑在 64 位 Windows 上时，System32 会被 WOW64
    重定向到 SysWOW64，拿不到 64 位系统自带的 mstscax.dll——改走同样只对
    32 位进程可见的 Sysnative 别名；32 位 Windows 没有这个别名，仍落回 System32。
    """
    system_root = os.environ.get('SystemRoot') or r'C:\Windows'  # noqa: SIM112 - 测试按 SystemRoot 打桩，Windows 环境变量不区分大小写
    if sys.maxsize < 2**32:  # 32 位解释器
        native = os.path.join(system_root, 'Sysnative')
        if os.path.isdir(native):
            return os.path.join(native, 'mstscax.dll')
    return os.path.join(system_root, 'System32', 'mstscax.dll')


def is_enabled() -> bool:
    """本机是否已开启「子会话」特性（Windows 设置层开关，开启需管理员一次）。"""
    enabled = wintypes.BOOL()
    return bool(_wts().WTSIsChildSessionsEnabled(ctypes.byref(enabled)) and enabled.value)


def enable(enabled: bool = True) -> bool:
    """开启/关闭子会话特性。需要管理员；失败（家庭版/无提权）返回 False。"""
    return bool(_wts().WTSEnableChildSessions(bool(enabled)))


def current_session_id() -> int:
    """当前进程所在会话 id。主桌面交互会话一般是 1，子会话是更大的值。"""
    session = wintypes.DWORD()
    _kernel32().ProcessIdToSessionId(_kernel32().GetCurrentProcessId(), ctypes.byref(session))
    return session.value


def process_session_id(pid: int):
    """pid → 所在会话 id；进程已退出/无权限返回 None。"""
    session = wintypes.DWORD()
    if _kernel32().ProcessIdToSessionId(pid, ctypes.byref(session)):
        return session.value
    return None


def child_session_id():
    """当前（父）会话的子会话 id；没有子会话返回 None。

    WTSGetChildSessionId 只能从父会话侧查询——在子会话里调用恒为 None，
    agent 内判断要走 in_child_session()。
    """
    session = wintypes.ULONG()
    if _wts().WTSGetChildSessionId(ctypes.byref(session)) and session.value != NO_SESSION:
        return session.value
    return None


def _session_info(session: int, info_class: int):
    wts = _wts()
    buf = ctypes.c_void_p()
    size = wintypes.DWORD()
    if not wts.WTSQuerySessionInformationW(None, session, info_class, ctypes.byref(buf), ctypes.byref(size)):
        return None
    try:
        return ctypes.string_at(buf, size.value)
    finally:
        wts.WTSFreeMemory(buf)


def session_state(session: int):
    """会话连接状态的可读名（Active/Disconnected/...）；查询失败返回 None。"""
    raw = _session_info(session, _WTS_CONNECT_STATE)
    if not raw or len(raw) < 4:
        return None
    value = int.from_bytes(raw[:4], 'little')
    return _STATES[value] if value < len(_STATES) else str(value)


def in_child_session():
    """当前进程是否在子会话里，返回 (bool, 原因说明)。

    判据（三缺一都不算）：不是控制台会话 + 是远程会话 + RDP 客户端名就是本机。
    这套组合把「用户自己从别的电脑远程桌面进来」也排除掉了（客户端名是那台电脑）。
    """
    current = current_session_id()
    if current == _kernel32().WTSGetActiveConsoleSessionId():
        return False, 'console session'
    remote = _session_info(current, _WTS_IS_REMOTE_SESSION)
    client = _session_info(current, _WTS_CLIENT_NAME)
    client_name = client.decode('utf-16-le').rstrip('\0') if client else ''
    is_remote = bool(remote and remote[0])
    same_computer = client_name.lower() == os.environ.get('COMPUTERNAME', '').lower()
    return is_remote and same_computer, f'remote={is_remote} client={client_name!r}'


def logoff(session: int, wait: bool = True) -> bool:
    """注销 ``session``。注销的是本用户自己的子会话，不需要管理员。"""
    return bool(_wts().WTSLogoffSession(None, session, bool(wait)))


def is_elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception as e:  # 非预期环境（精简系统缺 shell32 导出等）按未提权处理
        _ = e
        return False


class _USER_INFO_24(ctypes.Structure):
    _fields_ = [('internet_identity', wintypes.BOOL), ('flags', wintypes.DWORD),
                ('internet_provider_name', wintypes.LPWSTR), ('internet_principal_name', wintypes.LPWSTR),
                ('user_sid', ctypes.c_void_p)]


def sign_in_name() -> str:
    """RDP 接受的登录名。

    微软账户必须用 ``MicrosoftAccount\\<邮箱>``（本地名与显示名都会被拒）；
    本地账户用 ``COMPUTERNAME\\user``。NetUserGetInfo level 24 区分两者。
    """
    user = os.environ.get('USERNAME', '')
    netapi = ctypes.WinDLL('netapi32')
    buf = ctypes.c_void_p()
    if netapi.NetUserGetInfo(None, user, 24, ctypes.byref(buf)) == 0 and buf:
        try:
            info = ctypes.cast(buf, ctypes.POINTER(_USER_INFO_24)).contents
            if info.internet_identity and info.internet_principal_name:
                return f'{info.internet_provider_name}{BS}{info.internet_principal_name}'
        finally:
            netapi.NetApiBufferFree(buf)
    return f"{os.environ.get('COMPUTERNAME', '.')}{BS}{user}"


class _CRYPT_INTEGER_BLOB(ctypes.Structure):
    # 与 Windows CRYPT_INTEGER_BLOB 同布局：DWORD cbData 在前、BYTE* pbData 在后
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]


class _CRYPT_ALGORITHM_IDENTIFIER(ctypes.Structure):
    _fields_ = [('pszObjId', ctypes.c_char_p), ('Parameters', _CRYPT_INTEGER_BLOB)]


class _CERT_INFO(ctypes.Structure):
    _fields_ = [
        ('dwVersion', wintypes.DWORD),
        ('SerialNumber', _CRYPT_INTEGER_BLOB),
        ('SignatureAlgorithm', _CRYPT_ALGORITHM_IDENTIFIER),
        ('Issuer', _CRYPT_INTEGER_BLOB),
        ('NotBefore', wintypes.FILETIME),
        ('NotAfter', wintypes.FILETIME),
    ]


class _CERT_CONTEXT(ctypes.Structure):
    _fields_ = [
        ('dwCertEncodingType', wintypes.DWORD),
        ('pbCertEncoded', ctypes.POINTER(ctypes.c_ubyte)),
        ('cbCertEncoded', wintypes.DWORD),
        ('pCertInfo', ctypes.POINTER(_CERT_INFO)),
        ('hCertStore', ctypes.c_void_p),
    ]


_RDP_LOCALHOST_KEY = r'Software\Microsoft\Terminal Server Client\Servers\localhost'


def _latest_rdp_cert_sha256():
    """LocalMachine\\Remote Desktop 证书库里最新（NotAfter 最大）证书的 SHA-256。"""
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    crypt32.CertOpenStore.restype = ctypes.c_void_p
    crypt32.CertOpenStore.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_wchar_p,
    ]
    crypt32.CertEnumCertificatesInStore.restype = ctypes.POINTER(_CERT_CONTEXT)
    crypt32.CertEnumCertificatesInStore.argtypes = [ctypes.c_void_p, ctypes.POINTER(_CERT_CONTEXT)]
    crypt32.CertCloseStore.restype = wintypes.BOOL
    crypt32.CertCloseStore.argtypes = [ctypes.c_void_p, wintypes.BOOL]

    cert_store_prov_system_w = ctypes.c_void_p(10)
    flags = 0x00020000 | 0x00008000  # CERT_SYSTEM_STORE_LOCAL_MACHINE | CERT_STORE_READONLY_FLAG
    store = crypt32.CertOpenStore(cert_store_prov_system_w, 0, None, flags, 'Remote Desktop')
    if not store:
        return None
    best = None
    ctx = None
    try:
        while True:
            ctx = crypt32.CertEnumCertificatesInStore(store, ctx)
            if not ctx:
                break
            cert = ctx.contents
            ft = cert.pCertInfo.contents.NotAfter
            not_after = (ft.dwHighDateTime << 32) | ft.dwLowDateTime
            der = ctypes.string_at(cert.pbCertEncoded, cert.cbCertEncoded)
            digest = hashlib.sha256(der).digest()
            if best is None or not_after > best[0]:
                best = (not_after, digest)
    finally:
        crypt32.CertCloseStore(store, 0)
    return best[1] if best is not None else None


def ensure_localhost_rdp_cert_trusted() -> bool:
    """预信任本机 RDP TLS 证书对 loopback localhost 的校验。

    不预写 CertHash 时 CredSSP 会在无人值守登录处弹证书确认框，子会话启动
    直接卡死——这是第一步就该消掉的交互点。
    """
    try:
        digest = _latest_rdp_cert_sha256()
        if not digest:
            return False
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RDP_LOCALHOST_KEY, 0,
                                winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            try:
                existing, _ = winreg.QueryValueEx(key, 'CertHash')
                if existing == digest:
                    return True
            except FileNotFoundError:
                pass
            winreg.SetValueEx(key, 'CertHash', 0, winreg.REG_BINARY, digest)
            return True
    except OSError:
        # 注册表只读/被策略锁住时静默失败，让上层凭据登录报出更明确的错误
        return False
