"""宿主侧的 agent 配套：配置同步、自启快捷方式、登录自启项闸门。

- agent 配置（游戏窗口识别条件、需清理的自启应用、是否提权）由宿主在连接前
  写进协议状态文件，agent 在子会话里启动时第一时间读到；
- 启动文件夹快捷方式是 agent 的兜底自启（注册表 Run 曾在部分机器上被子会话
  登录动作清掉，上游实测后改用快捷方式；本项目同样以快捷方式为准）；
- StartupAppsLogonGuard：子会话登录的瞬间临时禁用 HKCU/HKLM Run 自启项，
  超时/restore()/进程退出时恢复——QQ/微信这类常驻自启不该在子会话里再登一份。
"""

import atexit
import os
import sys
import threading
import winreg

from game_auto.runtime.child_session import protocol
from game_auto.services.file_ownership import ensure_owner_full_control

RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
DEFAULT_RESOLUTION = (1920, 1080)
# 子会话里只浪费内存、甚至二次登录账号的常见自启应用（可由设置覆盖）
DEFAULT_CLOSE_APPS = ['QQ.exe', 'QQMusic.exe', 'WeChat.exe', 'Weixin.exe', 'OneDrive.exe', 'Discord.exe',
                      'Telegram.exe']


def project_dir() -> str:
    """本项目安装根（src/game_auto/runtime/child_session/host.py → 仓库根 game_auto）。

    层级：child_session →(1) runtime →(2) game_auto 包 →(3) src →(4) 仓库根。
    上游 ok-ww 的包布局少一层（ok/child_session → ok → 仓库根），移植时层级变了。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, '..', '..', '..', '..'))


def _settings_path() -> str:
    return os.path.join(protocol.state_dir(), 'settings.json')


_SETTINGS_LOCK = threading.Lock()
_SETTINGS_DEFAULTS = {
    'close_apps': list(DEFAULT_CLOSE_APPS),
    'elevate': True,
    'view_only': True,
    'auto_connect': True,
    'resolution': list(DEFAULT_RESOLUTION),
}


def settings():
    """子会话设置（state_dir/settings.json），带默认值合并；读失败按默认处理。"""
    data = protocol.read_json(_settings_path()) or {}
    merged = dict(_SETTINGS_DEFAULTS)
    for key, value in data.items():
        merged[key] = value
    return merged


def update_settings(**changes) -> dict:
    """持锁更新设置并落盘，返回合并后的完整设置。"""
    with _SETTINGS_LOCK:
        data = protocol.read_json(_settings_path()) or {}
        data.update(changes)
        protocol.write_json(_settings_path(), data)
        return settings()


def sync_agent_config(windows_config: dict) -> dict:
    """把宿主的应用配置 + 用户设置合并成 agent 配置并写入状态文件。"""
    current = settings()
    return write_agent_config(project_dir(), windows_config, current.get('close_apps'),
                              current.get('elevate', True))


def _pythonw() -> str:
    """pythonw.exe 路径（无控制台运行 agent）；当前解释器无对应文件时退回自身。"""
    executable = sys.executable
    folder, name = os.path.split(executable)
    if name.lower() == 'python.exe':
        candidate = os.path.join(folder, 'pythonw.exe')
        if os.path.exists(candidate):
            return candidate
    return executable


def agent_script() -> str:
    # realpath：项目可能经符号链接访问，启动列表里的快捷方式也必须指向真实路径
    return os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'agent.py'))


def autostart_name(project: str) -> str:
    return f'game-auto-child-session-{protocol.project_key(project)}'


def autostart_arguments(project: str) -> str:
    return f'"{agent_script()}" --project "{project}"'


def autostart_command(project: str) -> str:
    return f'"{_pythonw()}" {autostart_arguments(project)}'


def startup_folder() -> str:
    from win32com.shell import shell, shellcon
    return shell.SHGetFolderPath(0, shellcon.CSIDL_STARTUP, None, 0)


def shortcut_path(project: str) -> str:
    return os.path.join(startup_folder(), f'{autostart_name(project)}.lnk')


def _wscript_shell():
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()  # 状态刷新可能跑在 worker 线程，COM 需按线程初始化
    return win32com.client.Dispatch('WScript.Shell')


def autostart_value(project: str):
    """已安装快捷方式的命令行；不存在返回 None，损坏返回空串。"""
    path = shortcut_path(project)
    if not os.path.exists(path):
        return None
    link = _wscript_shell().CreateShortcut(path)
    try:
        return f'"{link.TargetPath}" {link.Arguments}'
    except Exception as e:
        _ = e  # 快捷方式指向的目标被移动/删除时读不出字段
        return ''


def is_autostart_installed(project: str) -> bool:
    """快捷方式存在且指向本版本 agent 时为 True（旧版本残留会返回 False 触发重写）。"""
    return autostart_value(project) == autostart_command(project)


def _remove_legacy_run_entry(project: str) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, autostart_name(project))
    except OSError:
        pass  # 没有旧注册表项属正常（清理历史遗留路径）


def install_autostart(project: str) -> None:
    """安装/刷新自启快捷方式；agent 在非子会话里启动会立即退出，常驻无害。"""
    path = shortcut_path(project)
    link = _wscript_shell().CreateShortcut(path)
    link.TargetPath = _pythonw()
    link.Arguments = autostart_arguments(project)
    link.WorkingDirectory = project
    link.Description = 'game_auto child session agent (exits outside a child session)'
    link.Save()
    ensure_owner_full_control(path)
    _remove_legacy_run_entry(project)


def remove_autostart(project: str) -> bool:
    """删除自启快捷方式与历史 Run 项；无残留返回 False。"""
    _remove_legacy_run_entry(project)
    try:
        os.remove(shortcut_path(project))
        return True
    except OSError:
        return False


def window_spec(windows_config: dict) -> dict:
    """应用配置里 ``windows`` 段中 agent 需要找游戏窗口的部分（其余不下发）。"""
    windows_config = windows_config or {}
    exe = windows_config.get('exe') or []
    return {
        'exe': [exe] if isinstance(exe, str) else list(exe),
        'hwnd_class': windows_config.get('hwnd_class'),
        'title': windows_config.get('title') if isinstance(windows_config.get('title'), str) else None,
    }


def write_agent_config(project: str, windows_config: dict, close_apps, elevate: bool = True) -> dict:
    data = {
        'window': window_spec(windows_config),
        'close_apps': [str(name) for name in (close_apps or []) if str(name).strip()],
        'elevate': bool(elevate),
    }
    protocol.write_json(protocol.config_file(project), data)
    return data


_EXPLORER_POLICIES_KEY = r'Software\Microsoft\Windows\CurrentVersion\Policies\Explorer'


class StartupAppsLogonGuard:
    """子会话登录期间临时禁用 HKCU/HKLM Run 自启项。

    生效窗口：构造 → timeout 秒后自动恢复 / 显式 restore() / 进程退出（atexit）。
    只动这两个 Disable*Run 策略值，恢复时精确还原旧值（含「原本不存在」）。
    """

    def __init__(self, timeout: float = 15.0):
        self._lock = threading.Lock()
        self._saved: list[tuple[int, str, object]] = []
        self._restored = False
        self._timer: threading.Timer | None = None
        self._apply(winreg.HKEY_CURRENT_USER, 'DisableCurrentUserRun')
        self._apply(winreg.HKEY_LOCAL_MACHINE, 'DisableLocalMachineRun')
        atexit.register(self.restore)
        if timeout > 0:
            self._timer = threading.Timer(timeout, self.restore)
            self._timer.daemon = True
            self._timer.start()

    def _apply(self, root: int, value_name: str) -> None:
        try:
            with winreg.CreateKeyEx(root, _EXPLORER_POLICIES_KEY, 0,
                                    winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                try:
                    previous, _ = winreg.QueryValueEx(key, value_name)
                except FileNotFoundError:
                    previous = None
                self._saved.append((root, value_name, previous))
                winreg.SetValueEx(key, value_name, 0, winreg.REG_DWORD, 1)
        except OSError:
            # HKLM 需要提权；拿不到时该处保持原状（只挡得住 HKCU 侧自启）
            pass

    def restore(self) -> None:
        with self._lock:
            if self._restored:
                return
            self._restored = True
            timer = self._timer
            self._timer = None
            saved = list(self._saved)
            self._saved.clear()
        if timer is not None:
            timer.cancel()
        try:
            atexit.unregister(self.restore)
        except Exception as e:
            _ = e  # atexit 已执行过（解释器退出中）时注销失败，无需处理
        for root, value_name, previous in saved:
            try:
                with winreg.OpenKey(root, _EXPLORER_POLICIES_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                    if previous is None:
                        try:
                            winreg.DeleteValue(key, value_name)
                        except FileNotFoundError:
                            pass
                    else:
                        winreg.SetValueEx(key, value_name, 0, winreg.REG_DWORD, int(previous))
            except OSError:
                pass  # 恢复失败只影响自启项多禁用一会儿，不抛给主流程
