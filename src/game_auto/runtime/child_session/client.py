"""宿主侧与子会话 agent 的 TCP 客户端。

按需连接/断线重连；令牌来自 agent 写的状态文件（protocol.agent_file）。
所有调用线程安全（RLock 串行化），frame() 返回 (h, w, 3) 的 RGB ndarray。
复刻自上游 client.py。
"""

import socket
import threading
import time

from game_auto.runtime.child_session import protocol
from game_auto.runtime.child_session.protocol import AgentError

CONNECT_TIMEOUT = 3
CALL_TIMEOUT = 15


class AgentClient:
    """单个项目的 agent 连接（线程安全、按需重连）。"""

    def __init__(self, project_dir: str):
        self.project_dir = project_dir
        self._lock = threading.RLock()
        self._sock = None
        self._reader = None
        self._agent = None
        self.last_error = None

    def agent_info(self):
        """agent 的状态文件（port/pid/session/elevated），agent 未启动返回 None。"""
        return protocol.read_json(protocol.agent_file(self.project_dir))

    def close(self):
        with self._lock:
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
            self._sock = None
            self._reader = None
            self._agent = None

    def _connect(self):
        info = self.agent_info()
        if not info or not info.get('port'):
            raise AgentError('child-session agent is not running')
        if self._sock is not None and self._agent == (info.get('pid'), info.get('port')):
            return
        self.close()
        try:
            sock = socket.create_connection((protocol.HOST, int(info['port'])), timeout=CONNECT_TIMEOUT)
        except OSError as e:
            raise AgentError(f'cannot reach the child-session agent: {e}') from e
        sock.settimeout(CALL_TIMEOUT)
        reader = sock.makefile('rb')
        protocol.send_message(sock, {'cmd': 'hello', 'token': info.get('token'),
                                     'version': protocol.PROTOCOL_VERSION})
        reply, _ = protocol.read_message(reader)
        if reply.get('error'):
            sock.close()
            raise AgentError(reply['error'])
        self._sock, self._reader = sock, reader
        self._agent = (info.get('pid'), info.get('port'))

    def request(self, cmd: str, **kwargs):
        """发一条命令并等回复，返回 (reply, payload)；连接类异常自动重试一次。"""
        with self._lock:
            for attempt in (1, 2):
                try:
                    self._connect()
                    protocol.send_message(self._sock, dict(kwargs, cmd=cmd))
                    reply, payload = protocol.read_message(self._reader)
                    break
                except (OSError, ConnectionError, ValueError) as e:
                    self.close()
                    if attempt == 2:
                        self.last_error = str(e)
                        raise AgentError(f'child-session agent call {cmd} failed: {e}') from e
            if reply.get('error'):
                self.last_error = reply['error']
                raise AgentError(reply['error'])
            self.last_error = None
            return reply, payload

    def call(self, cmd: str, **kwargs) -> dict:
        return self.request(cmd, **kwargs)[0]

    def try_call(self, cmd: str, **kwargs):
        """不抛版调用：agent 不在线/命令失败返回 None（探测场景用）。"""
        try:
            return self.call(cmd, **kwargs)
        except AgentError:
            return None

    def frame(self):
        """当前游戏帧；agent 没给帧（窗口不存在/截屏失败）返回 None。"""
        reply, payload = self.request('frame')
        if not payload:
            return None
        import numpy as np
        return np.frombuffer(payload, np.uint8).reshape(reply['h'], reply['w'], 3)

    def wait_until_reachable(self, timeout: float, exit_event=None, cancelled=None) -> bool:
        """轮询 ping 直到 agent 应答；超时/取消返回 False（启动后等待就绪用）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if (exit_event is not None and exit_event.is_set()) or (cancelled and cancelled()):
                return False
            if self.try_call('ping') is not None:
                return True
            time.sleep(1)
        return False
