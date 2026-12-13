"""子会话门面：GUI/CLI 调子会话的唯一入口。

把「检测环境 → 开启特性 → 凭据 → RDP 回环建会话 → 投 agent → 等就绪 →
按需换窗口目标 → 注销」整条链收敛到这里；上层不直接碰 launcher/rdp_connector。

用法（宿主侧，任意线程均可，COM 初始化由连接器自理）::

    from game_auto.runtime.child_session import facade

    info = facade.detect_environment()
    if not info['feature_enabled']:
        facade.enable_feature()          # 需管理员，通常重启后生效
    facade.save_credentials(facade.sign_in_name(), '<Windows 密码>')
    ctl = facade.get_controller()
    ctl.start(window_config={'exe': ['Client-Win64-Shipping.exe']})
    ctl.set_window_config({'exe': ['别的游戏.exe']})   # 换游戏目标
    ctl.stop()

要求：Windows 专业版/企业版/教育版（家庭版不能做 RDP 主机）、账户有密码
（空密码账户 Windows 默认拒绝 RDP 登录）。
"""

import os
import threading
import time

from game_auto.runtime.child_session import client, credentials, host, launcher, win_api

AGENT_WAIT_SEC = 60.0
SESSION_ID_WAIT_SEC = 20.0


class ChildSessionError(Exception):
    """子会话启动链路失败，message 直接面向上层展示。"""


def project_dir() -> str:
    return host.project_dir()


def sign_in_name() -> str:
    return win_api.sign_in_name()


def save_credentials(user_name: str, password: str) -> None:
    credentials.save(user_name, password)


def forget_credentials() -> bool:
    return credentials.forget()


def enable_feature() -> bool:
    """开启 Windows 子会话特性；需要管理员，失败（家庭版/无提权）返回 False。"""
    return win_api.enable()


def detect_environment() -> dict:
    """环境自检（GUI 检测页/一键修复的数据源）。每项失败都给出可读的修复建议。"""
    info = {
        'project_dir': project_dir(),
        'sign_in_name': sign_in_name(),
        'feature_enabled': False,
        'credentials_ready': False,
        'rdp_host_ready': False,
        'agent_running': False,
        'child_session_id': None,
        'problem': None,
    }
    info['feature_enabled'] = win_api.is_enabled()
    if not info['feature_enabled']:
        info['problem'] = 'child_sessions_disabled'
        return info
    info['credentials_ready'] = credentials.exists()
    if not info['credentials_ready']:
        info['problem'] = 'credentials_missing'
    info['rdp_host_ready'] = _rdp_stack_available()
    if not info['rdp_host_ready'] and info['problem'] is None:
        info['problem'] = 'rdp_host_unavailable'
    session = win_api.child_session_id()
    info['child_session_id'] = session
    ctl = get_controller()
    if session is not None and ctl.client.try_call('ping') is not None:
        info['agent_running'] = True
    return info


def _rdp_stack_available() -> bool:
    """mstscax.dll + comtypes 是否可用（缺失时提示先运行 setup_deps.bat）。"""
    if not os.path.exists(r'C:\Windows\System32\mstscax.dll'):
        return False
    try:
        import comtypes  # noqa: F401  仅探测可导入性
        return True
    except ImportError:
        return False


class ChildSessionController:
    """一次「连接 → 运行 → 注销」生命周期的持有者（线程安全）。"""

    def __init__(self, project_dir: str | None = None):
        self.project_dir = project_dir or host.project_dir()
        self._lock = threading.RLock()
        self._connector = None
        self._guard = None
        self._client = client.AgentClient(self.project_dir)

    @property
    def client(self) -> client.AgentClient:
        return self._client

    def start(self, resolution=None, user_name=None, password=None, window_config=None,
              elevate=None) -> dict:
        """整链启动：RDP 回环建子会话 → 投 agent → 等就绪 → 下发窗口目标。

        user_name/password 缺省时读凭据管理器；两者都没有抛 ChildSessionError
        （GUI 应先走 save_credentials 收集密码）。返回最终环境状态 dict。
        """
        with self._lock:
            if self._connector is not None and self._connector.is_connected:
                return detect_environment()
            if not win_api.is_enabled():
                raise ChildSessionError('子会话特性未开启：先以管理员运行 enable_feature() 并重启电脑')
            saved = credentials.load_for_connect()
            if saved is None:
                if not (user_name and password):
                    raise ChildSessionError('缺少 Windows 账户密码（子会话 RDP 登录需要；PIN 不行）')
                saved = (user_name, password)
            settings = host.settings()
            if elevate is None:
                elevate = bool(settings.get('elevate', True))
            host.sync_agent_config(window_config or {})
            # agent 现在由宿主直投，清掉旧版启动文件夹快捷方式避免双开
            host.remove_autostart(self.project_dir)
            self._guard = host.StartupAppsLogonGuard()

            from game_auto.runtime.child_session.rdp_connector import RdpConnector
            width, height = resolution or tuple(settings.get('resolution') or host.DEFAULT_RESOLUTION)
            self._connector = RdpConnector()
            try:
                self._connector.connect_session(width, height, saved[0], saved[1])
                if not self._connector.wait_connected():
                    reason = f'logon_error={self._connector.last_logon_error}' if \
                        self._connector.last_logon_error else 'timeout'
                    raise ChildSessionError(f'RDP 回环登录未完成（{reason}）；'
                                            '请检查账户密码（非 PIN）或按 FAQ 处理 Microsoft 账户登录')
            except Exception:
                self._release_locks()
                raise

            session_id = self._wait_child_session_id()
            if self._client.try_call('ping') is None:
                ok, msg = launcher.launch_agent_in_session(session_id, self.project_dir, elevate=elevate)
                if not ok:
                    self._release_locks()
                    raise ChildSessionError(f'agent 投递失败：{msg}')
            if not self._client.wait_until_reachable(AGENT_WAIT_SEC):
                self._release_locks()
                raise ChildSessionError('agent 已投递但未在超时内就绪（详见 data/logs/child_session_agent.log）')
            return detect_environment()

    def _wait_child_session_id(self) -> int:
        deadline = time.monotonic() + SESSION_ID_WAIT_SEC
        while time.monotonic() < deadline:
            session = win_api.child_session_id()
            if session is not None:
                return session
            time.sleep(0.4)
        raise ChildSessionError('RDP 已连上但 Windows 未报告子会话 id（子会话特性可能未完全生效）')

    def set_window_config(self, windows_config: dict) -> None:
        """切换 agent 找的游戏窗口（换游戏时调用），同时更新状态文件与运行中的 agent。"""
        host.sync_agent_config(windows_config or {})
        self._client.try_call('configure', window=host.window_spec(windows_config or {}))

    def frame(self):
        """当前游戏帧（RGB ndarray）；agent 未就绪/窗口不存在返回 None。"""
        return self._client.frame()

    def status(self) -> dict:
        """agent 报告的窗口/会话状态快照（供 GUI 展示）。"""
        info = self._client.try_call('window_info') or {}
        info['connected'] = bool(self._connector is not None and self._connector.is_connected)
        info['child_session_id'] = win_api.child_session_id()
        return info

    def stop(self, logoff_session: bool = True) -> None:
        """断开 RDP 并（默认）注销子会话——子会话里跑着的游戏会一并关闭。"""
        with self._lock:
            self._connector_disconnect()
            if logoff_session:
                session = win_api.child_session_id()
                if session is not None:
                    win_api.logoff(session, wait=False)
            self._release_locks()

    def _connector_disconnect(self):
        if self._connector is not None:
            self._connector.dispose()
            self._connector = None

    def _release_locks(self):
        self._connector_disconnect()
        if self._guard is not None:
            self._guard.restore()
            self._guard = None


_CONTROLLER: ChildSessionController | None = None
_CONTROLLER_LOCK = threading.Lock()


def get_controller() -> ChildSessionController:
    """进程级单例：GUI 各视图/批处理共用同一条连接与客户端。"""
    global _CONTROLLER
    with _CONTROLLER_LOCK:
        if _CONTROLLER is None:
            _CONTROLLER = ChildSessionController()
        return _CONTROLLER
