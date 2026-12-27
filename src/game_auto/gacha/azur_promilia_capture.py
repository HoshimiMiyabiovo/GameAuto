"""蓝色星原：旅谣 本地抓包采集（WinDivert 旁路，需管理员权限）。

现状（2026-12-27）：线上载荷是 AES-GCM 密文，本模块只做旁路转发与 KCP
重组，没有解密层，采集结果记录数恒为 0；抽卡页已停用该入口，当前取数走
OCR 读屏采集与悠悠 data.json 导入。

为什么必须用驱动
----------------
游戏抽卡记录走 **KCP over UDP，服务端口 2001**，不是 HTTPS。没有 TLS 可解，
也没有官方开放接口，只能在内核转发路径上旁路看一眼。WinDivert 是这条路线上
成本最低的选择：它由官方签名驱动完成抓包/再注入，用户态只读过滤器表达式。

关键约束（都是踩过或核对过的事实，改代码前先看）
------------------------------------------------
- **必须管理员**：加载 ``WinDivert64.sys`` 需要提权。没有权限时
  :class:`AzurCaptureUnavailable` 会被抛出，调用方据此提示，不要重试刷屏。
- **必须「再放行」**：WinDivert 语义是「拦截 → 交给你 → 你决定是否送回」。
  读到的包如果忘了 ``send()``，玩家的游戏会直接掉线。本模块统一在
  ``finally`` 里回注，任何异常路径都不允许把包吞掉。
- **只监听 UDP 2001**：过滤器表达式写死端口，避免把整机流量拉进 Python
  处理（性能与隐私双重原因）。改动端口请同步 ``AZUR_CAPTURE_FILTER``。
- **不参与握手**：纯旁路观察，不伪造包、不改包内容，因此不会干扰游戏判定。
- **只抓「官方会话」**：抽卡历史要靠登录态会话拉取，所以采集必须覆盖一次
  完整的「启动游戏 → 进抽卡记录页」流程，而不是随便抓几秒。

本模块只负责「把 UDP 载荷交给 :class:`~game_auto.gacha.azur_promilia_kcp.KcpReassembler`」，
映射与落库在 ``azur_promilia_sync.py``。
"""

from __future__ import annotations

import ctypes
import logging
import os
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from ..services.safe_log import safe_warning
from .azur_promilia_kcp import GachaRecord, KcpReassembler, collect_records

LOGGER = logging.getLogger("GameAutomation")

# 游戏 UDP 服务端口（抽卡/大厅业务都在这条 KCP 连接上）。
# 与客户端二进制里的过滤器表达式一致：
#   udp and ((outbound and udp.DstPort == 2001) or (inbound and udp.SrcPort == 2001))
AZUR_GAME_PORT = 2001
AZUR_CAPTURE_FILTER = (
    f"udp and ((outbound and udp.DstPort == {AZUR_GAME_PORT}) "
    f"or (inbound and udp.SrcPort == {AZUR_GAME_PORT}))"
)

# 驱动/库文件名：与官方发行包一致，安装目录下需要这两个文件。
WINDIVERT_DLL = "WinDivert.dll"
WINDIVERT_SYS = "WinDivert64.sys"

# 单次采集的默认上限。抽卡历史翻页通常几十秒内完成；给 10 分钟是为了覆盖
# 「启动器更新 → 登录 → 进记录页」的完整链路，超时即收，避免挂死。
DEFAULT_CAPTURE_TIMEOUT = 600.0

# 读包线程的轮询间隔。WinDivert 的 recv 是阻塞的，这里用短超时轮询以便
# 响应 stop 事件；太小会空转烧 CPU，太大则停止指令滞后。
RECV_TIMEOUT_MS = 200


class AzurCaptureError(RuntimeError):
    """抓包链路错误基类。"""


class AzurCaptureUnavailable(AzurCaptureError):
    """环境不满足采集条件（无驱动、非管理员、端口被占等）。

    这类错误**重试没有意义**，调用方应直接提示用户，不要再循环。
    """


def is_admin() -> bool:
    """当前进程是否具备管理员权限（Windows）。非 Windows 一律 False。"""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def load_divert(dll_path: Optional[str] = None) -> object:
    """加载并绑定 WinDivert 的 C 接口，返回可调用的句柄封装。

    失败模式：
    - DLL 缺失 / 位数不符 → :class:`AzurCaptureUnavailable`
    - 无管理员权限 → :class:`AzurCaptureUnavailable`（驱动层会拒绝打开）

    说明：优先用 ``pydivert``（若已安装），否则直接用 ctypes 绑 ``WinDivert.dll``。
    ctypes 路径不依赖第三方包，方便本机零安装验证。
    """
    try:
        import pydivert  # type: ignore
    except ImportError:
        pydivert = None
    if pydivert is not None:
        return _PyDivertBackend(pydivert, dll_path)
    return _CtypesBackend(dll_path)


class _CtypesBackend:
    """ctypes 直连 WinDivert.dll 的最小实现（只用到 Open/Recv/Send/Close）。"""

    def __init__(self, dll_path: Optional[str] = None) -> None:
        if os.name != "nt":
            raise AzurCaptureUnavailable("WinDivert 仅支持 Windows")
        candidate = dll_path or WINDIVERT_DLL
        try:
            self._dll = ctypes.WinDLL(candidate)
        except OSError as exc:
            raise AzurCaptureUnavailable(
                f"加载 {candidate} 失败：{exc}。请把 WinDivert.dll 与 "
                f"{WINDIVERT_SYS} 放到程序目录，并以管理员身份运行。"
            ) from exc
        self._dll.WinDivertOpen.restype = ctypes.c_void_p
        self._dll.WinDivertOpen.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int16, ctypes.c_uint64]
        self._dll.WinDivertRecv.restype = ctypes.c_int
        self._dll.WinDivertSend.restype = ctypes.c_int
        self._dll.WinDivertClose.restype = ctypes.c_int
        self._handle: Optional[int] = None
        self._lock = threading.Lock()

    def open(self, filt: str) -> None:
        # layer=0 表示 WINDIVERT_LAYER_NETWORK
        handle = self._dll.WinDivertOpen(filt.encode("ascii"), 0, 0, 0)
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise AzurCaptureUnavailable(
                "WinDivertOpen 失败。常见原因：当前进程不是管理员，"
                "或 WinDivert64.sys 未随 WinDivert.dll 一起放置。"
            )
        self._handle = handle

    def recv(self, timeout_ms: int) -> Optional[bytes]:
        """读一个包；超时返回 ``None``。

        读到的包保留在 WinDivert 内部队列里，必须随后 ``send`` 回去，
        否则游戏收不到——见 :meth:`recv_and_forward`。
        """
        raise AzurCaptureError("ctypes 后端请使用 recv_and_forward（需要回注）")

    def recv_and_forward(self, timeout_ms: int) -> Optional[bytes]:
        """读一个包并**立即回注**，返回其 UDP 载荷（非 UDP 返回空 bytes）。

        这里把「recv + send」绑成一个原子步骤，是为了从结构上保证：
        没有任何代码路径可以「读了不回」，玩家的连接不会被我们掐断。
        """
        if self._handle is None:
            raise AzurCaptureError("WinDivert 未打开")
        buf = ctypes.create_string_buffer(65535)
        addr = ctypes.create_string_buffer(64)
        recv_len = ctypes.c_uint(0)
        with self._lock:
            ok = self._dll.WinDivertRecv(
                ctypes.c_void_p(self._handle), buf, ctypes.c_uint(len(buf)),
                ctypes.byref(addr), ctypes.byref(recv_len),
            )
            if not ok:
                # 0 表示超时/无包可读，不是错误
                return None
            payload = _udp_payload_from_ip(buf.raw[: recv_len.value])
            send_len = ctypes.c_uint(0)
            self._dll.WinDivertSend(
                ctypes.c_void_p(self._handle), buf, recv_len,
                ctypes.byref(addr), ctypes.byref(send_len),
            )
        return payload

    def close(self) -> None:
        if self._handle is not None:
            self._dll.WinDivertClose(ctypes.c_void_p(self._handle))
            self._handle = None


class _PyDivertBackend:
    """pydivert 后端。

    注意 API 事实（pydivert 2.x）：``WinDivert.recv(bufsize=1500)`` 是**纯阻塞**的，
    没有 timeout 参数，也没有 ``WinDivertRecvEx`` 超时路径。所以「可停止」不能靠
    接收超时实现，只能：

    - 起一个专用线程跑阻塞 ``recv``，主线程只从队列取包；
    - 停止时先 ``close()`` 句柄，让阻塞中的 ``recv`` 抛错退出，再 join。

    这样既能及时响应停止，也不会把「没包」误判成故障。
    """

    def __init__(self, pydivert_module: object, dll_path: Optional[str] = None) -> None:
        self._pydivert = pydivert_module
        self._dll_path = dll_path
        self._handle = None
        self._thread: Optional[threading.Thread] = None
        self._queue: "queue.Queue[Optional[bytes]]" = queue.Queue(maxsize=4096)
        self._stop = threading.Event()

    def open(self, filt: str) -> None:
        try:
            if self._dll_path:
                self._handle = self._pydivert.WinDivert(  # type: ignore[attr-defined]
                    filt, dll=self._dll_path
                )
            else:
                self._handle = self._pydivert.WinDivert(filt)  # type: ignore[attr-defined]
            self._handle.open()
        except Exception as exc:  # pydivert 抛的异常类型不统一
            raise AzurCaptureUnavailable(
                f"WinDivert 打开失败：{exc}。请确认已用管理员权限运行，"
                f"且 {WINDIVERT_DLL} / {WINDIVERT_SYS} 存在。"
            ) from exc
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._pump, name="PyDivertPump", daemon=True,
        )
        self._thread.start()

    def _pump(self) -> None:
        """阻塞收包线程：收到就回注并把载荷塞队列。

        回注（``send``）紧跟 ``recv`` 在同一线程完成，从结构上保证不会
        「读了不回」把玩家的连接掐断。
        """
        handle = self._handle
        if handle is None:
            return
        send_failed_logged = False
        while not self._stop.is_set():
            try:
                packet = handle.recv()
            except Exception:
                # 停止时 close() 会让 recv 抛错；其余异常也只退出本线程，
                # 由主循环发现线程结束并收尾，不在这里重试以免空转。
                return
            try:
                payload = bytes(packet.payload) if getattr(packet, "udp", None) else b""
            finally:
                try:
                    handle.send(packet)
                except Exception as exc:
                    # 正常停止时句柄已关，回注失败属预期；运行中回注失败只记首条，
                    # 避免每包刷屏，也避免静默吞掉「驱动/句柄坏了」的线索。
                    if not self._stop.is_set() and not send_failed_logged:
                        send_failed_logged = True
                        safe_warning(
                            LOGGER,
                            "[蓝原抓包] 报文回注失败（后续同类不再记；请检查 WinDivert 句柄/驱动）: %s",
                            exc,
                        )
            try:
                # 队列满说明消费端跟不上，丢包比无限堆内存安全
                self._queue.put_nowait(payload)
            except queue.Full:
                continue

    def recv_and_forward(self, timeout_ms: int) -> Optional[bytes]:
        """从队列取一个载荷；``timeout_ms`` 内无包返回 ``None``（正常情况，非错误）。"""
        try:
            return self._queue.get(timeout=timeout_ms / 1000.0)
        except queue.Empty:
            return None

    def close(self) -> None:
        self._stop.set()
        handle = self._handle
        if handle is not None:
            try:
                handle.close()
            finally:
                self._handle = None
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5.0)
            self._thread = None


def _udp_payload_from_ip(packet: bytes) -> bytes:
    """从 IPv4/IPv6 原始包里取出 UDP 载荷。

    返回 ``b""`` 表示「不是我们关心的 UDP 载荷」，调用方据此跳过。

    注意：这里刻意不校验 checksum、不做 IP 分片重组——WinDivert 在网络层
    给出的包已经是重组后的完整报文，游戏侧 MTU 也不会触发分片。
    """
    if len(packet) < 20:
        return b""
    version = packet[0] >> 4
    if version == 4:
        ihl = (packet[0] & 0x0F) * 4
        if ihl < 20 or len(packet) < ihl + 8:
            return b""
        if packet[9] != 17:  # 17 = UDP
            return b""
        return packet[ihl + 8:]
    if version == 6:
        # IPv6 基础头固定 40 字节（无扩展头），next header 在偏移 6；
        # 再跳过 8 字节 UDP 头
        if len(packet) < 48 or packet[6] != 17:
            return b""
        return packet[48:]
    return b""


@dataclass
class CaptureResult:
    """一次采集的结果。"""

    records: List[GachaRecord] = field(default_factory=list)
    # 采集诊断，写日志用（不含包内容，避免把业务数据落盘）
    stats: dict = field(default_factory=dict)
    # 是否因为超时/外部停止而提前结束
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.records)


class AzurCaptureSession:
    """一次 WinDivert 采集会话。

    典型用法::

        session = AzurCaptureSession()
        session.start()                       # 抛 AzurCaptureUnavailable 表示环境不满足
        input("请在游戏里打开抽卡记录页，完成后回车…")
        result = session.stop()

    线程模型：``start()`` 起一个读包线程，``stop()`` 置位停止事件并 join。
    读包线程**只做**「取载荷 → 喂重组器」，不碰数据库、不写文件，避免在
    高频回调里做慢操作。
    """

    def __init__(self, timeout: float = DEFAULT_CAPTURE_TIMEOUT) -> None:
        self.timeout = float(timeout)
        self._reassembler = KcpReassembler()
        self._backend: Optional[object] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._messages: List[bytes] = []
        self._error: Optional[BaseException] = None
        self._started_at = 0.0
        # 是否因到达采集上限而自动停止（区分「用户主动停」与「跑满超时」）
        self._timed_out_flag = False

    # ── 生命周期 ─────────────────────────────────────────────

    def start(self) -> None:
        """打开驱动并开始抓包。环境不满足时抛 :class:`AzurCaptureUnavailable`。"""
        if self._thread is not None:
            raise AzurCaptureError("采集已在进行中")
        if not is_admin():
            raise AzurCaptureUnavailable(
                "蓝色星原抽卡采集需要管理员权限（加载 WinDivert 内核驱动）。"
                "请以管理员身份重启 GameAuto 后重试。"
            )
        backend = load_divert()
        backend.open(AZUR_CAPTURE_FILTER)  # type: ignore[attr-defined]
        self._backend = backend
        self._stop_event.clear()
        self._error = None
        self._messages = []
        self._reassembler.reset()
        self._started_at = time.monotonic()
        self._thread = threading.Thread(
            target=self._run, name="AzurGachaCapture", daemon=True,
        )
        self._thread.start()
        LOGGER.info(
            "[蓝色星原抽卡] 采集已启动：filter=%s timeout=%.0fs",
            AZUR_CAPTURE_FILTER, self.timeout,
        )

    def stop(self) -> CaptureResult:
        """停止采集并返回结果（可重复调用，第二次返回空结果）。"""
        self._stop_event.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5.0)
            self._thread = None
        backend = self._backend
        if backend is not None:
            try:
                backend.close()  # type: ignore[attr-defined]
            except Exception as exc:  # 关闭失败不影响结果交付
                LOGGER.debug("[蓝色星原抽卡] 关闭 WinDivert 失败：%s", exc)
            self._backend = None
        records = collect_records(self._messages)
        result = CaptureResult(
            records=records,
            stats=dict(self._reassembler.stats),
            timed_out=bool(self._timed_out_flag),
        )
        LOGGER.info(
            "[蓝色星原抽卡] 采集结束：消息 %d 条 / 记录 %d 条 / 统计 %s",
            len(self._messages), len(records), result.stats,
        )
        return result

    # ── 读包线程 ─────────────────────────────────────────────

    def _run(self) -> None:
        deadline = self._started_at + self.timeout
        while not self._stop_event.is_set():
            if time.monotonic() >= deadline:
                self._timed_out_flag = True
                LOGGER.warning("[蓝色星原抽卡] 达到采集上限 %.0fs，自动停止", self.timeout)
                break
            backend = self._backend
            if backend is None:
                break
            try:
                payload = backend.recv_and_forward(RECV_TIMEOUT_MS)  # type: ignore[attr-defined]
            except Exception as exc:  # 读包异常不允许打穿线程，否则采集静默失效
                self._error = exc
                LOGGER.warning("[蓝色星原抽卡] 读包异常，采集终止：%s", exc)
                break
            if not payload:
                continue
            for message in self._reassembler.feed(payload):
                self._messages.append(message)
                # 单次采集的消息量不大（抽卡历史几十页），但仍设上限防内存无界
                if len(self._messages) > 20000:
                    LOGGER.warning("[蓝色星原抽卡] 消息数超过上限，提前收尾")
                    self._stop_event.set()
                    return


def capture_once(
    timeout: float = DEFAULT_CAPTURE_TIMEOUT,
    stop_check: Optional[Callable[[], bool]] = None,
) -> CaptureResult:
    """便捷入口：起采集 → 轮询 ``stop_check`` → 收结果。

    ``stop_check`` 为真即停止（GUI 用它接「用户点了完成」按钮）；不传则跑满
    ``timeout``。这条路径供 CLI/无 UI 场景使用。
    """
    session = AzurCaptureSession(timeout=timeout)
    session.start()
    try:
        while not session._stop_event.is_set():  # noqa: SLF001 - 同模块自用
            if stop_check is not None and stop_check():
                break
            if session._thread is None or not session._thread.is_alive():
                break
            time.sleep(0.2)
    finally:
        # 不能在 finally 里 return：会吞掉循环里抛出的异常；先停采集再把结果返回
        result = session.stop()
    return result
