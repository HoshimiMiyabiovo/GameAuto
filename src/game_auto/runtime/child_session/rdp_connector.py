"""无头 RDP 回环连接器：用 mstscax ActiveX 控件把本机登录进子会话。

上游（ok-ww）把 RDP ActiveX 嵌进 Qt 预览界面；本项目当前只需要「把会话建起来、
把 agent 投进去」，画面预览后续可复用 agent 的 frame 命令，所以这里改写为无头版：
- 一个隐藏的顶层 Win32 窗口做容器（AtlAxWinInit + AtlAxWin 子窗口承载控件），
  控件不需要可见也能建立连接；
- 关键属性 ``IMsRdpExtendedSettings.Property['ConnectToChildSession'] = True``：
  告诉 RDP 栈这次 localhost 登录要落到新建的子会话，而不是接管控制台会话——
  整个子会话特性的点睛之笔；
- 凭据走 ClearTextPassword（CredSSP 必须开），证书信任由 win_api 预写 CertHash；
- 事件（OnConnected/OnLoginComplete/OnDisconnected/OnLogonError/OnFatalError）
  经 comtypes 的 GetEvents 收进简单标志位；STA 下事件靠消息泵投递，等待期间
  用 PeekMessage 泵消息（等价于 GUI 消息循环的最小子集）。

重量级依赖 comtypes 在函数内惰性导入；主桌面侧测试/导入本模块不需要 COM。
"""

import ctypes
import threading
import time
from ctypes import wintypes

RDP_CLSID = '{8B918B82-7985-4C24-89DF-C33AD2BBFBCD}'  # MsRdpClient9NotSafeForScripting
WS_CHILD, WS_CLIPCHILDREN = 0x40000000, 0x02000000
# OnLogonError 里 -2 是「信息性」而非失败（上游同口径）
LOGON_INFO_CODES = (-2,)
CONNECT_WAIT_SEC = 45.0

_WM_QUIT = 0x0012
_PM_REMOVE = 0x0001


class RdpError(Exception):
    """RDP 控件创建/连接失败，带 Win32 侧的原始错误码。"""


class _Sink:
    """COM 事件汇：只记录状态标志位，不做任何业务。"""

    def __init__(self, connector):
        self.connector = connector

    def OnConnected(self, *args):
        self.connector._on_connected()

    def OnLoginComplete(self, *args):
        self.connector._on_connected()

    def OnDisconnected(self, this, reason):
        self.connector._on_disconnected(int(reason))

    def OnLogonError(self, this, code):
        if int(code) not in LOGON_INFO_CODES:
            self.connector.last_logon_error = int(code)

    def OnFatalError(self, this, code):
        self.connector._on_disconnected(-1000 - int(code))


class RdpConnector:
    """一次一条连接；复用同一实例重连前必须先 dispose()。"""

    def __init__(self):
        self._hwnd = None
        self._parent_hwnd = None
        self._rdp = None
        self._events = None
        self._event_connection = None
        self.is_connected = False
        self.last_logon_error = None
        self._connected_event = threading.Event()

    # --- 事件回调 ---------------------------------------------------------------

    def _on_connected(self):
        self.is_connected = True
        self._connected_event.set()

    def _on_disconnected(self, reason):
        self.is_connected = False
        self._connected_event.clear()

    # --- 控件宿主 ---------------------------------------------------------------

    def _create_control(self):
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        mstsc = comtypes.client.GetModule(r'C:\Windows\System32\mstscax.dll')
        atl = ctypes.WinDLL('atl')
        atl.AtlAxWinInit()
        parent_hwnd = self._create_hidden_host_window()
        hwnd = ctypes.windll.user32.CreateWindowExW(
            0, 'AtlAxWin', RDP_CLSID, WS_CHILD | WS_CLIPCHILDREN,
            0, 0, 640, 480, wintypes.HWND(parent_hwnd), None, None, None)
        if not hwnd:
            raise RdpError(f'AtlAxWin creation failed (error {ctypes.get_last_error()})')
        unknown = ctypes.POINTER(comtypes.IUnknown)()
        result = atl.AtlAxGetControl(wintypes.HWND(hwnd), ctypes.byref(unknown))
        if result != 0:
            self._destroy_window(hwnd)
            raise RdpError(f'AtlAxGetControl failed: {result:#x}')
        self._hwnd = hwnd
        self._parent_hwnd = parent_hwnd
        try:
            self._rdp = unknown.QueryInterface(mstsc.IMsRdpClient9)
            self._events = _Sink(self)
            self._event_connection = comtypes.client.GetEvents(self._rdp, self._events,
                                                               interface=mstsc.IMsTscAxEvents)
        except Exception as e:
            # 不留半成品控件：下次连接重建一套
            self._event_connection = None
            self._events = None
            self._rdp = None
            self._hwnd = None
            self._parent_hwnd = None
            self._destroy_window(hwnd)
            raise RdpError(f'RDP control init failed: {e}') from e

    def _create_hidden_host_window(self) -> int:
        """隐藏顶层窗口作为 ActiveX 容器（控件不需要可见即可建立连接）。"""
        user32 = ctypes.windll.user32
        WND_CLASS_NAME = 'GameAutoChildSessionHost'

        class WNDCLASS(ctypes.Structure):
            _fields_ = [('style', wintypes.UINT), ('lpfnWndProc', wintypes.WNDPROC),
                        ('cbClsExtra', ctypes.c_int), ('cbWndExtra', ctypes.c_int),
                        ('hInstance', wintypes.HINSTANCE), ('hIcon', wintypes.HANDLE),
                        ('hCursor', wintypes.HANDLE), ('hbrBackground', wintypes.HANDLE),
                        ('lpszMenuName', wintypes.LPCWSTR), ('lpszClassName', wintypes.LPCWSTR)]

        wc = WNDCLASS()
        wc.lpszClassName = WND_CLASS_NAME
        wc.lpfnWndProc = wintypes.WNDPROC(lambda hwnd, msg, wp, lp: ctypes.windll.user32.DefWindowProcW(
            hwnd, msg, wp, lp))
        wc.hInstance = ctypes.windll.kernel32.GetModuleHandleW(None)
        if not user32.RegisterClassW(ctypes.byref(wc)):
            # 已注册（同进程二次连接）不算错误
            if ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                raise RdpError(f'RegisterClassW failed (error {ctypes.get_last_error()})')
        # WS_OVERLAPPED 且从不 ShowWindow：窗口保持隐藏，消息循环仍照常运行
        hwnd = user32.CreateWindowExW(0, WND_CLASS_NAME, 'game_auto child session', 0,
                                      0, 0, 100, 100, None, None, wc.hInstance, None)
        if not hwnd:
            raise RdpError(f'host window creation failed (error {ctypes.get_last_error()})')
        return int(hwnd)

    def _destroy_window(self, hwnd) -> None:
        if hwnd:
            ctypes.windll.user32.DestroyWindow(wintypes.HWND(hwnd))

    # --- 连接 -------------------------------------------------------------------

    def connect_session(self, width: int, height: int, user_name: str | None = None,
                        password: str | None = None) -> None:
        """对本用户的子会话发起 localhost RDP 登录（分辨率 width x height）。

        凭据可省略：省略时走 Windows CredSSP 的自动回环登录（凭据管理器里已存
        TERMSRV/localhost 或同目标凭据时可用）。
        """
        from game_auto.runtime.child_session import win_api
        if self._rdp is None:
            self._create_control()
        rdp = self._rdp
        win_api.ensure_localhost_rdp_cert_trusted()
        import comtypes.client
        mstsc = comtypes.client.GetModule(r'C:\Windows\System32\mstscax.dll')
        rdp.Server = 'localhost'
        rdp.DesktopWidth = int(width)
        rdp.DesktopHeight = int(height)
        try:
            rdp.ColorDepth = 32
        except Exception as e:
            _ = e  # 老控件缺该属性时忽略，用默认色深
        advanced = rdp.AdvancedSettings9
        advanced.SmartSizing = True
        advanced.EnableCredSspSupport = True
        try:
            advanced.AuthenticationLevel = 0
            advanced.RedirectDrives = False
            advanced.RedirectPrinters = False
        except Exception as e:
            _ = e  # 属性集因控件版本而异，逐个容忍
        if user_name and password:
            sep = user_name.find('\\')
            if 0 < sep < len(user_name) - 1:
                try:
                    rdp.Domain = user_name[:sep]
                    rdp.UserName = user_name[sep + 1:]
                except Exception as e:
                    _ = e
                    rdp.UserName = user_name
            else:
                rdp.UserName = user_name
            advanced.ClearTextPassword = password
        rdp.SecuredSettings3.KeyboardHookMode = 1
        rdp.QueryInterface(mstsc.IMsRdpExtendedSettings).Property['ConnectToChildSession'] = True
        try:
            rdp.Connect()
        except Exception as e:
            raise RdpError(f'RDP Connect() failed: {e}') from e

    def _pump_messages(self) -> None:
        """泵一次本线程消息队列（STA 下 ActiveX 事件经消息投递，必须持续泵）。"""
        user32 = ctypes.windll.user32
        msg = wintypes.MSG()
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, _PM_REMOVE):
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
            if msg.message == _WM_QUIT:
                return

    def wait_connected(self, timeout: float = CONNECT_WAIT_SEC) -> bool:
        """等待 OnConnected/OnLoginComplete；期间持续泵消息，超时返回 False。"""
        deadline = time.monotonic() + timeout
        while not self._connected_event.is_set():
            if time.monotonic() >= deadline:
                return False
            self._pump_messages()
            time.sleep(0.05)
        return True

    def disconnect_session(self) -> None:
        if self._rdp is not None and self.is_connected:
            try:
                self._rdp.Disconnect()
            except Exception as e:
                _ = e  # 会话可能已被对端注销，断开失败不阻断清理

    def dispose(self) -> None:
        self.disconnect_session()
        self._event_connection = None
        self._rdp = None
        if self._hwnd:
            self._destroy_window(self._hwnd)
            self._hwnd = None
        self._parent_hwnd = None
        self.is_connected = False
        self._connected_event.clear()
