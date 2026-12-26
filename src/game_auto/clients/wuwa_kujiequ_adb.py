"""通过 ADB 从库街区 APP 抓取登录 Token / Did。

两条路径（按优先级）：

【主路径】adb backup 提取（库街区 4.0.0+ 唯一可用方式）
2026-12 库街区 4.0.0 起关闭了 WebView 的 setWebContentsDebuggingEnabled，
`/proc/net/unix` 里不再出现 `webview_devtools_remote_*` socket，CDP 抓取失效。
而 App 的 targetSdk 仍是 30，`adb backup` 仍可导出其私有数据（无需 root），
登录态保存在 `apps/com.kurogame.kjq/f/mmkv/user_data`（MMKV 存储）里：
该文件内嵌多个历史 JWT，按 payload 的 `created`（毫秒时间戳）取最新那个即可。
参考：https://github.com/mxyooR/Kuro_login （方法三：从应用备份中提取 Token）

【回退路径】WebView CDP 抓取（仅对旧版 App / 仍开着 WebView 调试的版本有效）
1. adb shell cat /proc/net/unix 找到 com.kurogame.kjq 进程对应的
   `@webview_devtools_remote_<pid>` 抽象 unix socket
2. adb forward tcp:<port> localabstract:webview_devtools_remote_<pid>
3. 访问 http://localhost:<port>/json 拿可调试页面列表，选中"养成计算器"页面
4. 通过 CDP Runtime.evaluate 执行 JS，读取 localStorage 里的
   `mc-growth-simulator-user-info` 与 `mc-growth-simulator-role-info`
5. 解析出 token / did / userId / roleId / roleName
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import logging
import os
import re
import shutil
import socket
import struct
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.request
import uuid
import zlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import wuwa_kujiequ

LOGGER = logging.getLogger("GameAutomation")

KUJIEQU_PACKAGE = "com.kurogame.kjq"
WEBVIEW_SOCKET_RE = re.compile(r"@webview_devtools_remote_(\d+)")
CDP_FORWARD_PORT = 9222
ADB_TIMEOUT = 10.0
CDP_HTTP_TIMEOUT = 5.0
CDP_WS_TIMEOUT = 15.0

# adb backup 提取相关
BACKUP_MMKV_USER_DATA = "apps/com.kurogame.kjq/f/mmkv/user_data"
ADB_BACKUP_TIMEOUT = 300.0
JWT_RE = re.compile(rb"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")


class KujiequAdbError(RuntimeError):
    """库街区 ADB 抓取流程错误。"""


@dataclass
class KujiequAdbCapture:
    """从库街区 APP 抓取到的完整凭据快照。"""
    token: str
    did: str
    user_id: str = ""
    role_id: str = ""
    role_name: str = ""
    role_info: Dict[str, Any] = field(default_factory=dict)
    user_info: Dict[str, Any] = field(default_factory=dict)


def find_adb() -> str:
    """查找 adb.exe 路径。

    优先 shutil.which("adb")；其次尝试 Windows 常见解压目录与项目内置搜索路径。
    """
    candidate = shutil.which("adb") or shutil.which("adb.exe")
    if candidate:
        return candidate

    candidates: List[str] = []
    user_profile = os.environ.get("USERPROFILE") or os.environ.get("HOME") or ""
    if user_profile:
        candidates.append(
            os.path.join(user_profile, "Downloads",
                         "platform-tools-latest-windows", "platform-tools", "adb.exe")
        )
    candidates.extend([
        r"C:\platform-tools\adb.exe",
        r"C:\Program Files\platform-tools\adb.exe",
        r"C:\Program Files (x86)\platform-tools\adb.exe",
    ])

    for path in candidates:
        if path and os.path.exists(path):
            return path
    raise KujiequAdbError(
        "未找到 adb.exe。请将 Android platform-tools 解压目录加入 PATH，"
        "或解压到 C:\\platform-tools。"
    )


def _run_adb(adb_path: str, args: List[str], timeout: float = ADB_TIMEOUT) -> str:
    """执行 adb 命令并返回 stdout。"""
    cmd = [adb_path] + args
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        raise KujiequAdbError(f"adb 命令超时: {' '.join(cmd)}") from exc
    except FileNotFoundError as exc:
        raise KujiequAdbError(f"找不到 adb 可执行文件: {adb_path}") from exc
    if result.returncode != 0:
        err = (result.stderr or "").strip()
        raise KujiequAdbError(f"adb 命令失败 [{result.returncode}]: {err}")
    return result.stdout or ""


def _adb_shell(adb_path: str, serial: Optional[str], shell_cmd: str,
               timeout: float = ADB_TIMEOUT) -> str:
    args: List[str] = []
    if serial:
        args += ["-s", serial]
    args += ["shell", shell_cmd]
    return _run_adb(adb_path, args, timeout=timeout)


def list_devices(adb_path: str) -> List[str]:
    """列出处于 device 状态的设备序列号。"""
    out = _run_adb(adb_path, ["devices"])
    serials: List[str] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


def _find_kujiequ_pid(adb_path: str, serial: Optional[str]) -> Optional[str]:
    """通过 `ps -A` 找 com.kurogame.kjq 进程的 PID。"""
    out = _adb_shell(adb_path, serial, f"ps -A | grep {KUJIEQU_PACKAGE}")
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1] == KUJIEQU_PACKAGE:
            return parts[1]
    return None


def find_webview_socket(adb_path: str, serial: Optional[str]
                        ) -> Tuple[str, str]:
    """扫描 /proc/net/unix 找到 com.kurogame.kjq 进程对应的 webview 调试 socket。

    返回 (pid, socket_name)，例如 ("12899", "webview_devtools_remote_12899")。
    """
    out = _adb_shell(adb_path, serial, "cat /proc/net/unix")
    socket_pids = set(WEBVIEW_SOCKET_RE.findall(out))
    if not socket_pids:
        raise KujiequAdbError(
            "未找到 WebView 调试 socket，请确认已在库街区 APP 打开'养成计算器'页面"
        )

    kujiequ_pid = _find_kujiequ_pid(adb_path, serial)
    target_pid: Optional[str] = None
    if kujiequ_pid:
        for pid in socket_pids:
            if pid == kujiequ_pid:
                target_pid = pid
                break
    if target_pid is None:
        # 退而求其次：取第一个 webview socket（多 WebView 应用场景下不安全，
        # 但单 APP 场景下能 work）
        target_pid = next(iter(socket_pids))
        if kujiequ_pid:
            raise KujiequAdbError(
                f"库街区进程 PID={kujiequ_pid} 与 WebView socket PID 不匹配，"
                f"扫描到的 socket PIDs={sorted(socket_pids)}；"
                f"请确认 APP 内'养成计算器'页面处于打开状态"
            )

    return target_pid, f"webview_devtools_remote_{target_pid}"


def forward_cdp(adb_path: str, serial: Optional[str], socket_name: str,
                port: int = CDP_FORWARD_PORT) -> None:
    args: List[str] = []
    if serial:
        args += ["-s", serial]
    args += ["forward", f"tcp:{port}", f"localabstract:{socket_name}"]
    _run_adb(adb_path, args)
    # 清理残留的旧 forward（保险措施）
    # adb forward --remove tcp:<port> 会在重新 forward 时自动覆盖


def list_cdp_pages(port: int = CDP_FORWARD_PORT) -> List[Dict[str, Any]]:
    """GET http://localhost:<port>/json 返回可调试页面列表。"""
    url = f"http://localhost:{port}/json"
    try:
        with urllib.request.urlopen(url, timeout=CDP_HTTP_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise KujiequAdbError(
            f"无法访问 CDP HTTP 端口 {port}: {exc.reason}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise KujiequAdbError(f"CDP /json 返回非 JSON: {exc}") from exc
    if not isinstance(data, list):
        raise KujiequAdbError("CDP /json 返回格式异常")
    return data


def find_growth_calculator_page(pages: List[Dict[str, Any]]) -> Dict[str, Any]:
    """从 CDP 页面列表里挑出养成计算器页面。"""
    for page in pages:
        if not isinstance(page, dict):
            continue
        url = str(page.get("url") or "")
        title = str(page.get("title") or "")
        if "growth-calculator" in url or "养成计算器" in title:
            ws = page.get("webSocketDebuggerUrl")
            if ws:
                return page
    raise KujiequAdbError(
        "未找到'养成计算器' WebView 页面，请在库街区 APP 内进入养成计算器后重试"
    )


# ── 纯标准库 WebSocket 客户端（够用即可，不追求 RFC 6455 全特性） ─────


def _ws_handshake(host: str, port: int, path: str) -> socket.socket:
    """HTTP 升级握手，返回已升级的 socket。

    注意：**不要发送 Origin 头**。Chrome 111+ / 新版 Android WebView 会对
    WebSocket 升级做 Origin 校验，带 `http://host:port` 这类 Origin 会被直接
    拒绝（HTTP 403），而 CDP 官方前端用的是 `devtools://devtools`。非浏览器
    客户端（pychrome 等）的通行做法是完全省略 Origin —— 缺省时不会被拦截。
    """
    sock = socket.create_connection((host, port), timeout=CDP_HTTP_TIMEOUT)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"\r\n"
        )
        sock.sendall(req.encode("ascii"))

        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
        status_line = buf.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
        if " 101 " not in status_line and not status_line.endswith(" 101"):
            sock.close()
            raise KujiequAdbError(f"WebSocket 握手失败: {status_line}")
        return sock
    except Exception:
        sock.close()
        raise


def _ws_send_text(sock: socket.socket, text: str) -> None:
    """发送 WebSocket 文本帧（客户端必须 mask）。"""
    data = text.encode("utf-8")
    length = len(data)
    mask_key = os.urandom(4)  # 随机掩码

    header = bytearray()
    header.append(0x81)  # FIN=1, opcode=1 (text)

    if length < 126:
        header.append(0x80 | length)  # mask=1
    elif length < 65536:
        header.append(0x80 | 126)
        header += struct.pack(">H", length)
    else:
        header.append(0x80 | 127)
        header += struct.pack(">Q", length)
    header += mask_key

    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
    sock.sendall(bytes(header) + masked)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            break
        buf += chunk
    return bytes(buf)


def _ws_recv_message(sock: socket.socket, timeout: float = CDP_WS_TIMEOUT
                     ) -> Optional[str]:
    """接收一个完整 WebSocket 消息（处理分片与控制帧），返回文本。"""
    sock.settimeout(timeout)
    fragments: List[str] = []
    while True:
        header = _recv_exact(sock, 2)
        if len(header) < 2:
            break
        b1, b2 = header[0], header[1]
        fin = (b1 & 0x80) != 0
        opcode = b1 & 0x0F
        masked = (b2 & 0x80) != 0
        length = b2 & 0x7F

        if length == 126:
            length = struct.unpack(">H", _recv_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack(">Q", _recv_exact(sock, 8))[0]

        mask_key = b""
        if masked:
            mask_key = _recv_exact(sock, 4)

        payload = _recv_exact(sock, length) if length else b""
        if masked and mask_key:
            payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))

        if opcode == 0x8:  # close
            break
        if opcode == 0x9:  # ping -> pong
            sock.sendall(bytes([0x8A, len(payload)]) + payload)
            continue
        if opcode == 0xA:  # pong
            continue
        # text (0x1) or continuation (0x0)
        fragments.append(payload.decode("utf-8", errors="replace"))
        if fin:
            break
    return "".join(fragments) if fragments else None


def cdp_runtime_eval(ws_url: str, expression: str,
                     timeout: float = CDP_WS_TIMEOUT) -> Dict[str, Any]:
    """通过 CDP Runtime.evaluate 在页面里执行 JS 表达式。"""
    m = re.match(r"ws://([^:/]+):(\d+)(/.*)?", ws_url)
    if not m:
        raise KujiequAdbError(f"无效的 WebSocket URL: {ws_url}")
    host = m.group(1)
    port = int(m.group(2))
    path = m.group(3) or "/"

    sock = _ws_handshake(host, port, path)
    try:
        msg = json.dumps({
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": False,
            },
        })
        _ws_send_text(sock, msg)
        # 收到第一条消息即返回（CDP page-level socket 不会主动推送其他事件）
        text = _ws_recv_message(sock, timeout=timeout)
        if not text:
            raise KujiequAdbError("CDP 返回空响应")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise KujiequAdbError(f"CDP 返回非 JSON: {text[:200]}") from exc
    finally:
        try:
            sock.close()
        except Exception as exc:
            LOGGER.debug("[库街区ADB] 关闭 socket 失败: %s", exc)


# ── 主流程 ──────────────────────────────────────────────────────────


_LOCAL_STORAGE_EXPR = """
(function () {
    try {
        var ui_raw = localStorage.getItem('mc-growth-simulator-user-info') || '{}';
        var ri_raw = localStorage.getItem('mc-growth-simulator-role-info') || '{}';
        var ui = JSON.parse(ui_raw);
        var ri = JSON.parse(ri_raw);
        return JSON.stringify({
            user_info: ui,
            role_info: ri,
            location: location.href
        });
    } catch (e) {
        return JSON.stringify({ error: String(e) });
    }
})()
""".strip()


def _parse_capture(payload: Dict[str, Any]) -> KujiequAdbCapture:
    """从 Runtime.evaluate 返回里解析 token/did。"""
    result_obj = (payload or {}).get("result", {}) or {}
    if "exceptionDetails" in result_obj:
        exc = result_obj["exceptionDetails"]
        raise KujiequAdbError(
            f"页面 JS 执行异常: {exc.get('text') or exc.get('exception', {}).get('description')}"
        )
    value = (result_obj.get("result", {}) or {}).get("value")
    if not value:
        raise KujiequAdbError(f"CDP 返回中没有 value 字段: {payload}")

    try:
        data = json.loads(value) if isinstance(value, str) else value
    except json.JSONDecodeError as exc:
        raise KujiequAdbError(f"页面返回非 JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise KujiequAdbError("页面返回结构异常")

    if data.get("error"):
        raise KujiequAdbError(f"页面 JS 抛错: {data['error']}")

    ui = data.get("user_info") or {}
    ri = data.get("role_info") or {}
    token = str(ui.get("token") or "").strip()
    did = str(ui.get("did") or "").strip()
    user_id = str(ui.get("userId") or "").strip()
    role_id = str(ri.get("roleId") or "").strip()
    role_name = str(ri.get("roleName") or "").strip()

    if not token or not did:
        raise KujiequAdbError(
            "localStorage 中未找到 token / did，请确认库街区 APP 已登录账号"
        )

    return KujiequAdbCapture(
        token=token,
        did=did,
        user_id=user_id,
        role_id=role_id,
        role_name=role_name,
        role_info=ri if isinstance(ri, dict) else {},
        user_info=ui if isinstance(ui, dict) else {},
    )


# ── 主路径：adb backup 提取（4.0.0+）────────────────────────────────


class _ZlibStream:
    """把 zlib 压缩字节流包装成文件对象，供 tarfile 流式读取。

    用流式解压而不是一次性 zlib.decompress，避免 400MB+ 备份全量驻留内存。
    """

    _CHUNK = 1 << 20

    def __init__(self, data: bytes):
        self._data = data
        self._pos = 0
        self._decomp = zlib.decompressobj()
        self._buf = bytearray()

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            while self._pos < len(self._data):
                chunk = self._data[self._pos:self._pos + self._CHUNK]
                self._pos += len(chunk)
                self._buf += self._decomp.decompress(chunk)
            self._buf += self._decomp.flush()
            out = bytes(self._buf)
            self._buf.clear()
            return out
        while len(self._buf) < size and self._pos < len(self._data):
            chunk = self._data[self._pos:self._pos + self._CHUNK]
            self._pos += len(chunk)
            self._buf += self._decomp.decompress(chunk)
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out


def _extract_mmkv_user_data(backup_path: str) -> bytes:
    """解析 Android Backup (.ab) 并返回 apps/com.kurogame.kjq/f/mmkv/user_data 内容。"""
    with open(backup_path, "rb") as fh:
        raw = fh.read()
    parts = raw.split(b"\n", 4)
    if len(parts) < 5 or not parts[0].startswith(b"ANDROID BACKUP"):
        raise KujiequAdbError("备份文件不是有效的 Android Backup（.ab）格式")
    compressed = parts[2].decode(errors="replace").strip()
    encryption = parts[3].decode(errors="replace").strip()
    if encryption != "none":
        raise KujiequAdbError(f"备份已加密（{encryption}），无法解析")
    body = parts[4]
    stream = _ZlibStream(body) if compressed == "1" else io.BytesIO(body)
    try:
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for member in tar:
                if member.name == BACKUP_MMKV_USER_DATA and member.isfile():
                    fh = tar.extractfile(member)
                    return fh.read() if fh else b""
    except tarfile.TarError as exc:
        raise KujiequAdbError(f"备份内容解包失败（可能不完整）: {exc}") from exc
    raise KujiequAdbError(
        f"备份包里找不到 {BACKUP_MMKV_USER_DATA}，请确认库街区 App 已登录后重试"
    )


def _decode_jwt_payload(jwt_bytes: bytes) -> Dict[str, Any]:
    """解码 JWT 的 payload 段（不校验签名，仅用于按 created 挑最新）。"""
    parts = jwt_bytes.split(b".")
    if len(parts) < 2:
        return {}
    pad = b"=" * (-len(parts[1]) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(parts[1] + pad))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def pick_newest_kujiequ_token(user_data: bytes) -> Tuple[str, str]:
    """从 MMKV user_data 里挑出最新的库街区登录 token。

    文件里会并存多个历史 JWT（App 每次登录/续签追加一个），
    按 payload.created（毫秒时间戳）取最大的即当前有效 token。

    Returns:
        (token, user_id)
    """
    candidates: List[Tuple[int, bytes, Dict[str, Any]]] = []
    seen = set()
    for match in JWT_RE.finditer(user_data):
        jwt = match.group(0)
        if jwt in seen:
            continue
        seen.add(jwt)
        payload = _decode_jwt_payload(jwt)
        created = payload.get("created")
        if not isinstance(created, (int, float)):
            continue
        candidates.append((int(created), jwt, payload))
    if not candidates:
        raise KujiequAdbError(
            "user_data 里没有找到库街区 token（JWT），请确认库街区 App 已登录"
        )
    candidates.sort(key=lambda item: item[0])
    created, jwt, payload = candidates[-1]
    token = jwt.decode("ascii")
    user_id = str(payload.get("userId") or "").strip()
    LOGGER.info(
        "[库街区ADB] 提取到最新 token: len=%d created=%s userId=%s 候选=%d",
        len(token), created, user_id, len(candidates),
    )
    return token, user_id


def capture_kujiequ_token_from_backup(
    adb_path: Optional[str] = None,
    serial: Optional[str] = None,
    progress_cb=None,
) -> KujiequAdbCapture:
    """通过 `adb backup` 从库街区 App 的 MMKV 数据里提取 token（4.0.0+ 主路径）。

    流程：
    1. `adb backup -noapk -noshared -f <tmp>.ab com.kurogame.kjq`
       （App targetSdk=30，无需 root；手机上可能弹确认框，不弹则会自动继续）
    2. 解包 .ab → apps/com.kurogame.kjq/f/mmkv/user_data
    3. 取 MMKV 里 created 最新的 JWT 作为 token
    4. 用 token 调官方角色接口校验并补全 user_id / role_id / role_name
    5. `finally` 里删除临时备份与服务端数据（含 token，绝不留存）

    did（设备标识）不是 token 的一部分：沿用数据库里已有的 did，没有则生成
    新的 uuid4（与 login_with_code 的做法一致）。
    """

    def _notify(msg: str) -> None:
        LOGGER.info("[库街区ADB] %s", msg)
        if progress_cb:
            try:
                progress_cb(msg)
            except Exception as exc:
                LOGGER.debug("[库街区ADB] 进度回调失败: %s", exc)

    if adb_path is None:
        adb_path = find_adb()
    _notify(f"adb 路径: {adb_path}")

    if serial is None:
        serials = list_devices(adb_path)
        if not serials:
            raise KujiequAdbError(
                "未检测到 ADB 设备，请确认手机已通过 USB 或无线调试连接并授权此电脑"
            )
        serial = serials[0]
        if len(serials) > 1:
            _notify(f"检测到多台设备，使用第一台: {serial}")
    _notify(f"使用设备: {serial}")

    tmp_dir = tempfile.mkdtemp(prefix="kjq_backup_")
    backup_path = os.path.join(tmp_dir, "kjq.ab")
    try:
        args = ["-s", serial] if serial else []
        args += ["backup", "-noapk", "-noshared", "-f", backup_path, KUJIEQU_PACKAGE]
        _notify("正在备份库街区 App 数据（约 1-2 分钟，手机可能弹确认框）...")
        try:
            result = subprocess.run(
                [adb_path] + args,
                capture_output=True,
                text=True,
                timeout=ADB_BACKUP_TIMEOUT,
                encoding="utf-8",
                errors="replace",
            )
        except subprocess.TimeoutExpired as exc:
            raise KujiequAdbError("adb backup 超时（手机可能停在备份确认弹窗）") from exc

        if not os.path.exists(backup_path) or os.path.getsize(backup_path) == 0:
            err = (result.stderr or result.stdout or "").strip()
            raise KujiequAdbError(f"adb backup 未生成备份文件: {err[:200]}")

        size_mb = os.path.getsize(backup_path) / (1024 * 1024)
        _notify(f"备份完成（{size_mb:.0f} MB），正在解析登录态...")
        user_data = _extract_mmkv_user_data(backup_path)
        token, user_id = pick_newest_kujiequ_token(user_data)
    finally:
        # 备份文件里有 token，无论成败都要删干净
        shutil.rmtree(tmp_dir, ignore_errors=True)

    did = ""
    try:
        from ..services import credential_store

        did = credential_store.get_secret(credential_store.WUWA_CATEGORY, "did") or ""
    except Exception as exc:
        LOGGER.debug("[库街区ADB] 读取已有 did 失败: %s", exc)
    if not did:
        did = uuid.uuid4().hex

    role_id = ""
    role_name = ""
    _notify("已提取 token，正在校验并补全角色信息...")
    try:
        roles = wuwa_kujiequ.list_roles_by_token(token, is_web=False)
        if roles:
            role_id = str(roles[0].get("role_id") or "")
            role_name = str(roles[0].get("role_name") or "")
            user_id = str(roles[0].get("user_id") or "") or user_id
    except Exception as exc:
        # token 校验失败也先返回，让上层决定是否使用（常见原因是 App 登录已失效）
        LOGGER.warning("[库街区ADB] token 校验/角色信息补全失败: %s", exc)

    capture = KujiequAdbCapture(
        token=token,
        did=did,
        user_id=user_id,
        role_id=role_id,
        role_name=role_name,
    )
    _notify(
        f"抓取成功: userId={capture.user_id} roleId={capture.role_id} "
        f"roleName={capture.role_name}"
    )
    return capture


def capture_kujiequ_token_auto(
    adb_path: Optional[str] = None,
    serial: Optional[str] = None,
    port: int = CDP_FORWARD_PORT,
    progress_cb=None,
) -> KujiequAdbCapture:
    """抓取统一入口：优先 adb backup（4.0.0+），失败再回退 WebView CDP。"""
    backup_err: Optional[Exception] = None
    try:
        return capture_kujiequ_token_from_backup(
            adb_path=adb_path, serial=serial, progress_cb=progress_cb,
        )
    except Exception as exc:
        backup_err = exc
        LOGGER.warning("[库街区ADB] adb backup 方式失败: %s，尝试回退 CDP", exc)
    try:
        return capture_kujiequ_token(
            adb_path=adb_path, serial=serial, port=port, progress_cb=progress_cb,
        )
    except Exception as exc:
        raise KujiequAdbError(
            f"备份提取失败（{backup_err}）；CDP 回退也失败（{exc}）"
        ) from exc


def capture_kujiequ_token(
    adb_path: Optional[str] = None,
    serial: Optional[str] = None,
    port: int = CDP_FORWARD_PORT,
    progress_cb=None,
) -> KujiequAdbCapture:
    """从库街区 APP 通过 ADB + CDP 抓取 token / did。

    Args:
        adb_path: adb.exe 路径；为 None 时自动查找
        serial: 设备序列号；为 None 时自动选第一台
        port: CDP forward 端口，默认 9222
        progress_cb: 可选回调 (msg: str) -> None，用于 UI 进度提示

    Returns:
        KujiequAdbCapture: 含 token / did / userId / roleId / roleName
    """

    def _notify(msg: str) -> None:
        LOGGER.info("[库街区ADB] %s", msg)
        if progress_cb:
            try:
                progress_cb(msg)
            except Exception as exc:
                LOGGER.debug("[库街区ADB] 进度回调失败: %s", exc)

    if adb_path is None:
        adb_path = find_adb()
    _notify(f"adb 路径: {adb_path}")

    if serial is None:
        serials = list_devices(adb_path)
        if not serials:
            raise KujiequAdbError(
                "未检测到 ADB 设备，请确认手机已通过 USB 数据线连接、"
                "USB 调试已开启并已授权此电脑"
            )
        serial = serials[0]
        if len(serials) > 1:
            _notify(f"检测到多台设备，使用第一台: {serial}")
    _notify(f"使用设备: {serial}")

    # 启动 adb server（如果未启动）
    # server 已运行时会快速返回
    with contextlib.suppress(KujiequAdbError):
        _run_adb(adb_path, ["start-server"])

    pid, socket_name = find_webview_socket(adb_path, serial)
    _notify(f"WebView socket: {socket_name} (PID={pid})")

    forward_cdp(adb_path, serial, socket_name, port=port)
    _notify(f"已 forward 到本地端口 {port}")

    pages = list_cdp_pages(port=port)
    page = find_growth_calculator_page(pages)
    ws_url = page["webSocketDebuggerUrl"]
    _notify("找到养成计算器页面，正在读取 localStorage")

    response = cdp_runtime_eval(ws_url, _LOCAL_STORAGE_EXPR)
    capture = _parse_capture(response)
    _notify(
        f"抓取成功: userId={capture.user_id} roleId={capture.role_id} "
        f"roleName={capture.role_name}"
    )
    return capture


def apply_capture_to_store(capture: KujiequAdbCapture) -> Dict[str, Any]:
    """把抓取结果落盘：token/did 加密写入数据库，角色信息写回 app_config.json。

    token / did 属于密钥，走 services.credential_store（DPAPI 密文存
    workflow_db 的 credentials 表）；配置文件只保留 roles / user_id /
    role_id / role_name 等非密钥字段，避免密钥散落在配置文件里、
    再被凭据推送回灌到 QML 输入框。

    Args:
        capture: 抓取到的凭据

    Returns:
        更新后的 wuwa_kujiequ 子配置 dict（不含 token/did）
    """
    from ..services import credential_store

    # 1) 密钥加密入库
    credential_store.set_secret(
        credential_store.WUWA_CATEGORY, "token", capture.token,
    )
    credential_store.set_secret(
        credential_store.WUWA_CATEGORY, "did", capture.did,
    )

    # 2) 非密钥信息写回配置（锁内原子读改写）
    from ..settings import manager as cfg_manager

    wuwa_cfg: Dict[str, Any] = {}

    def _apply(cfg: Dict[str, Any]) -> None:
        nonlocal wuwa_cfg
        cur = dict(cfg.get("wuwa_kujiequ") or {})

        # profile
        profile = dict(cur.get("profile") or {})
        profile.update({
            "is_web": False,
            "user_id": capture.user_id,
            "role_id": capture.role_id,
            "role_name": capture.role_name,
        })
        # 旧版本曾把密钥写在 config 里，这里显式清掉（新值已入库）
        profile.pop("token", None)
        profile.pop("did", None)
        cur["profile"] = profile

        # roles 列表（同步更新或新增第一条）
        roles = list(cur.get("roles") or [])
        if capture.user_id and capture.role_id:
            new_role = {
                "user_id": capture.user_id,
                "role_id": capture.role_id,
                "role_name": capture.role_name,
            }
            # 替换 user_id 相同的项，否则前插
            replaced = False
            for i, r in enumerate(roles):
                if r.get("user_id") == capture.user_id:
                    roles[i] = new_role
                    replaced = True
                    break
            if not replaced:
                roles.insert(0, new_role)
        cur["roles"] = roles

        cfg["wuwa_kujiequ"] = cur
        wuwa_cfg = cur

    cfg_manager.update_config(_apply)
    LOGGER.info(
        "[库街区ADB] token/did 已加密入库，角色信息写回配置 (userId=%s roleId=%s)",
        capture.user_id, capture.role_id,
    )
    return wuwa_cfg


def grab_and_persist(
    adb_path: Optional[str] = None,
    serial: Optional[str] = None,
    port: int = CDP_FORWARD_PORT,
    progress_cb=None,
) -> Tuple[KujiequAdbCapture, "wuwa_kujiequ.WuwaKujiequProfile"]:
    """一步式：抓取（优先 adb backup，回退 CDP）+ 加密入库 + 返回可直接用于签到的 profile。

    Returns:
        (capture, profile) — capture 是原始抓取结果，profile 是构造好的
        clients.wuwa_kujiequ.WuwaKujiequProfile 对象，可直接传给 perform_sign / fetch_*
    """
    capture = capture_kujiequ_token_auto(
        adb_path=adb_path, serial=serial, port=port, progress_cb=progress_cb,
    )
    apply_capture_to_store(capture)
    profile = wuwa_kujiequ.profile_from_dict({
        "token": capture.token,
        "did": capture.did,
        "is_web": False,
        "user_id": capture.user_id,
        "role_id": capture.role_id,
        "role_name": capture.role_name,
    })
    if profile is None:
        raise KujiequAdbError("构造 WuwaKujiequProfile 失败")
    return capture, profile
