"""宿主与子会话 agent 之间的线协议 + 共享状态文件。

数据流：同一 Windows 用户下主桌面会话与子会话共用 %LOCALAPPDATA%，以项目目录
哈希为键放两份 JSON——agent 启动后写 ``<key>.agent.json``（端口/令牌/pid/会话），
宿主在连接前写 ``<key>.config.json``（游戏窗口识别条件、需清理的自启应用）。

线格式：每个请求一行 JSON；每个回复一行 JSON，``len>0`` 时紧跟那么多的二进制
载荷（截屏帧，RGB）。连接后的第一个请求必须是带令牌的 ``hello``，否则 agent
断开——防止本机其它进程探测出端口后直接调用。
"""

import hashlib
import json
import os
import socket
import tempfile

from ...services.file_ownership import ensure_owner_full_control

PROTOCOL_VERSION = 1
HOST = '127.0.0.1'


class AgentError(Exception):
    """agent 回了错误，或根本连不上。宿主侧调用方据此决定重试/降级。"""


def state_dir() -> str:
    """宿主与 agent 共享的状态目录（%LOCALAPPDATA%\\game_auto\\child_session）。"""
    # 与上游 ok-script 的目录分家：两边（ok-ww 副本 + 本项目）同时存在时互不干扰
    base = os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()
    path = os.path.join(base, 'game_auto', 'child_session')
    os.makedirs(path, exist_ok=True)
    return path


def project_key(project_dir: str) -> str:
    """项目目录 → 12 位十六进制键；normcase 保证盘符大小写/斜杠方向不影响结果。"""
    normalized = os.path.normcase(os.path.abspath(project_dir))
    return hashlib.sha1(normalized.encode('utf-8')).hexdigest()[:12]


def agent_file(project_dir: str) -> str:
    return os.path.join(state_dir(), f'{project_key(project_dir)}.agent.json')


def config_file(project_dir: str) -> str:
    return os.path.join(state_dir(), f'{project_key(project_dir)}.config.json')


def read_json(path: str):
    """读 JSON；文件缺失/损坏一律返回 None（调用方按未初始化处理，不上抛）。"""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_json(path: str, data) -> None:
    """原子写：同目录临时文件 + os.replace，两个会话并发写不会留下半个文件。"""
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    ensure_owner_full_control(path)


def send_message(sock: socket.socket, message: dict, payload: bytes = None) -> None:
    """发送一条请求；带载荷时把长度塞进 JSON 头，载荷原样拼在行后。"""
    if payload:
        message = dict(message, len=len(payload))
    data = json.dumps(message, ensure_ascii=False).encode('utf-8') + b'\n'
    sock.sendall(data + payload if payload else data)


def read_message(reader):
    """从二进制文件对象读一条回复，返回 (message, payload)。

    载荷可能一次读不满，循环补齐到声明的 len；中途断流按连接断开处理。
    """
    line = reader.readline()
    if not line:
        raise ConnectionError('agent closed the connection')
    message = json.loads(line)
    length = int(message.get('len') or 0)
    payload = b''
    while len(payload) < length:
        chunk = reader.read(length - len(payload))
        if not chunk:
            raise ConnectionError('agent closed the connection during a payload')
        payload += chunk
    return message, payload
