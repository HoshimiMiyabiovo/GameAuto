"""蓝色星原：旅谣 的 KCP 报文重组与 protobuf 解析（纯协议层，无抓包依赖）。

职责边界
--------
本模块只做两件事，**不碰网卡、不碰驱动、不碰文件系统**：

1. **KCP 重组**：游戏抽卡记录走 KCP over UDP（服务端口 2001）。KCP 是把不可靠
   UDP 包装成可靠有序字节流的协议，同一个会话里每个 UDP 载荷都是一段带
   ``conv`` 会话号与 ``sn`` 序号的 KCP 分片，重组后才能得到应用层字节流。
2. **protobuf 解码**：重组出的字节流里是游戏自己的 protobuf 消息。抽卡历史回包
   的字段名已从客户端二进制里核对过（见下），这里按通用 wire format 解码，
   **不需要也不应该生成 .proto 代码**——字段号才是稳定契约，字段名只是可读性。

现状（2026-12-27）：线上 ``manjuu/gate/v3`` 载荷是 AES-GCM 密文，本模块的
protobuf 解码只对明文夹具/历史样本有效，真实流量重组出来也解不出记录。
抓包链路保留作协议诊断；抽卡页取数走 OCR 读屏与悠悠 data.json 导入。

为什么手写 KCP 而不引三方库
--------------------------
Python 生态里的 kcp 包大多绑定 asyncio 且只支持「主动建立连接」，而这里需要的
是**被动旁路重组**：从网卡上看到谁在跑 KCP 就跟着重放它的分片，不参与握手、
不发任何包。手写解码只依赖 ``struct``，无新增依赖、无后台协程，也便于在离线
抓包里回归测试。

协议事实（2026-12-05 从客户端二进制静态核对）
--------------------------------------------
- KCP 包头固定 24 字节：``conv(I) cmd(B) frg(B) wnd(H) ts(I) sn(I) una(I) len(I)``，
  小端。``len`` 是紧随其后的载荷长度。
- ``cmd`` 只有 4 个有载荷的命令需要收：``81``(PUSH) / ``82``(ACK) / ``83``(WASK) /
  ``84``(WINS)？——实际只有 PUSH 带业务载荷，ACK 的 ``len`` 是 0，
  所以统一按 ``len`` 读、``len == 0`` 跳过即可，不必枚举 cmd。
- ``frg`` 是**倒序分片号**：一条消息被切成 N 片时，第 1 片 ``frg = N-1``，
  最后一片 ``frg = 0``。收齐 ``frg`` 从 N-1 递减到 0 才算一条完整消息。
- KCP 的 ``sn`` 单调递增，乱序要用 ``sn`` 排序而不是到达顺序。

服务端回包与登录预热
--------------------
抽卡历史不是一次给全的：客户端登录后才会按 ``category`` 逐页拉取
（``cursor`` / ``select_num`` 分页，``next_cursor`` / ``has_more`` 判续）。
因此**必须在抓到登录阶段会话的前提下**才能取到完整历史，这也是原工具
标注数据来源可信度（``verified_from_current_official_session`` 等）的原因。

这个模块只负责「给一段已切好的 UDP 载荷序列，还你一批已解码的消息」，
抓包与生命周期管理在 ``azur_promilia_capture.py``。
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

# KCP 包头：conv(4) cmd(1) frg(1) wnd(2) ts(4) sn(4) una(4) len(4)，小端，共 24 字节
KCP_HEADER = struct.Struct("<IBBHIIII")
KCP_HEADER_SIZE = KCP_HEADER.size  # 24

# 单条 KCP 消息的载荷上限。游戏侧 MTU 通常在 1200~1400，这里给足余量；
# 超过基本可以判定是错位解析（端口撞车 / 非 KCP 流量），直接丢弃而不是
# 让缓冲区无界增长。
MAX_KCP_PAYLOAD = 64 * 1024

# 单会话最大乱序缓存片数。KCP 窗口一般不超过 256，给 1024 已经是病态余量；
# 触发上限说明会话号撞车或长尾丢包，清空比继续攒更安全。
MAX_PENDING_FRAGS = 1024

# 残片等待上限（秒）。采样从会话中途开始时，第一条消息的前几片必然缺失，
# KCP 不会为历史分片重传；等太久会把队首堵死。KCP 正常重传在几百毫秒到
# 数秒内完成，给 8 秒既覆盖重传又不会白等。
STALE_PENDING_SEC = 8.0


class KcpDecodeError(ValueError):
    """KCP / protobuf 解码失败。调用方按「跳过这段载荷」处理，不要中断采集。"""


# ---------------------------------------------------------------------------
# KCP 报文
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KcpSegment:
    """一个 KCP 分片。字段语义见 KCP 规范（ikcp.c 的 IKCP_OVERHEAD 结构）。"""

    conv: int
    cmd: int
    frg: int
    wnd: int
    ts: int
    sn: int
    una: int
    payload: bytes


def parse_segment(data: bytes) -> Optional[KcpSegment]:
    """解析单个 UDP 载荷为一个 KCP 分片。

    返回 ``None`` 表示「这条载荷不是 KCP」——端口 2001 偶尔也会有非 KCP 流量
    （探测包、其他协议串端口），静默跳过比抛异常更合适。

    失败模式：包长不足 24 字节、``len`` 与实长不符、载荷超限 → 返回 ``None``。
    """
    if len(data) < KCP_HEADER_SIZE:
        return None
    conv, cmd, frg, wnd, ts, sn, una, length = KCP_HEADER.unpack_from(data, 0)
    if length > MAX_KCP_PAYLOAD:
        return None
    if KCP_HEADER_SIZE + length > len(data):
        return None
    return KcpSegment(
        conv=conv,
        cmd=cmd,
        frg=frg,
        wnd=wnd,
        ts=ts,
        sn=sn,
        una=una,
        payload=data[KCP_HEADER_SIZE:KCP_HEADER_SIZE + length],
    )


@dataclass
class _ConvState:
    """单个 KCP 会话（conv）的重组状态。"""

    # 乱序缓存：sn -> (frg, payload)。按 sn 排序取出后才能拼消息。
    pending: Dict[int, Tuple[int, bytes]] = field(default_factory=dict)
    # 已交付到的 sn，用于丢弃重复包（KCP 会重传，同 sn 可能来多次）
    delivered_sn: int = -1
    # 对端确认号（una）看到的最大值：旁路观察常从会话中途开始，靠它把
    # 窗口下界直接推过去，否则永远等不到「从 0 连续」
    una_seen: int = 0
    # 已见最大 sn，用于诊断与判断是否还有未到的尾巴
    max_sn_seen: int = 0
    # 缓存首片的写入时刻（单调时钟）。KCP 会重传缺片，但如果一片长期等不到，
    # 说明是采样起步时的一半消息或真实丢包，必须超时清理，否则这段残片会
    # 永久占住队首、挡住后续消息交付。
    pending_since: float = 0.0


class KcpReassembler:
    """按会话号把 KCP 分片重组成应用层消息字节串。

    用法（离线、被动，全程不发包）::

        ra = KcpReassembler()
        for udp_payload in payloads:
            for message in ra.feed(udp_payload):
                handle(message)

    不变量：
    - 同一个 ``conv`` 的分片才能拼在一起；``conv`` 不同视为不同会话。
    - 消息边界由 ``frg`` 递减到 0 判定，**不靠长度猜**。
    - 重复的 ``sn``（重传）只交付一次。
    """

    def __init__(self) -> None:
        self._convs: Dict[int, _ConvState] = {}
        # 诊断计数，供采集层写日志（不参与协议逻辑）
        self.stats: Dict[str, int] = {
            "segments_seen": 0,
            "segments_non_kcp": 0,
            "segments_duplicate": 0,
            "messages_emitted": 0,
            "frags_dropped": 0,
        }

    def feed(self, udp_payload: bytes) -> Iterator[bytes]:
        """喂一个 UDP 载荷，产出本次能拼出的完整消息（可能 0 条或多条）。"""
        seg = parse_segment(udp_payload)
        if seg is None:
            self.stats["segments_non_kcp"] += 1
            return
        # 只认 KCP 的四种控制命令：81 PUSH / 82 ACK / 83 WASK / 84 WINS。
        # 注意是**十进制** 81，不是 0x51——KCP 规范里 cmd 取值就是 81~84。
        # 端口上会混进别的协议（实测有 cmd=167 的流量），不校验的话
        # conv 会撞车、frg/sn 全乱。
        if seg.cmd not in (81, 82, 83, 84):
            self.stats["segments_non_kcp"] += 1
            return
        self.stats["segments_seen"] += 1
        yield from self._accept(seg)

    def _accept(self, seg: KcpSegment) -> Iterator[bytes]:
        state = self._convs.setdefault(seg.conv, _ConvState())

        # ACK 包没有业务载荷，但它的 sn/una 对推进窗口至关重要：
        # 会话开头会有一批纯 ACK，若不当回事，后面的 PUSH 永远「接不上号」。
        if not seg.payload:
            state.max_sn_seen = max(state.max_sn_seen, seg.sn)
            self._advance_by_una(state, seg.una)
            yield from self._drain(state)
            return

        # 重传包：sn 已越过窗口下界就直接丢，避免同一条记录算两遍
        if seg.sn <= state.delivered_sn:
            self.stats["segments_duplicate"] += 1
            return

        state.max_sn_seen = max(state.max_sn_seen, seg.sn)
        state.una_seen = max(state.una_seen, seg.una)
        if not state.pending:
            # 队列从空变为非空：记住这一轮等待的起点，供超时清理判断
            state.pending_since = time.monotonic()
        state.pending[seg.sn] = (seg.frg, seg.payload)
        if len(state.pending) > MAX_PENDING_FRAGS:
            # 会话号撞车或长尾丢包：清空重来，比无限攒内存安全
            state.pending.clear()
            self.stats["frags_dropped"] += 1
            return

        self._advance_by_una(state, seg.una)
        self._expire_stale(state)
        yield from self._drain(state)

    def _expire_stale(self, state: _ConvState) -> None:
        """清理长期等不齐的残片。

        采样往往从会话中途开始，第一条消息多半是「半截」的——它的前几片
        在我们开始抓包之前就过去了。KCP 不会为这些历史分片重传，若一直等
        就会永久堵在队首。超过 ``STALE_PENDING_SEC`` 仍拼不成，就整段丢弃。
        """
        if not state.pending or not state.pending_since:
            return
        if time.monotonic() - state.pending_since < STALE_PENDING_SEC:
            return
        dropped = len(state.pending)
        state.pending.clear()
        state.pending_since = 0.0
        self.stats["frags_dropped"] += dropped

    def _advance_by_una(self, state: _ConvState, una: int) -> None:
        """按对端确认号 ``una`` 推进窗口下界。

        KCP 的 ``una`` 表示「该序号之前的分片，接收方已全部确认」。旁路场景下
        我们可能从会话中途开始观察，最早看到的 sn 远大于 0；此时若死等
        「从 0 开始连续」，就永远交付不出任何消息（真机实测：1050 个分片、
        0 条记录）。用 una 把下界直接推过去，才跟得上真实会话。
        """
        if una <= state.delivered_sn:
            return
        # 只更新窗口下界这个"标尺"，**不在这里删分片**。
        # 删分片必须交给 _drain 按"这段到底还能不能拼成一条消息"来判断：
        # 无条件删 sn < una 会把一条多片消息的前半截清掉，导致交付残包
        # （真机测试表现为只收到最后一片 "CCC"）。
        state.delivered_sn = una - 1

    def _drain(self, state: _ConvState) -> Iterator[bytes]:
        """按 sn 顺序尝试拼出完整消息。

        只在「sn 连续且 frg 从高到低收齐」时交付；中间断号且对端已确认
        越过该断点时，丢掉落单分片继续前进，避免一条永久缺片卡死整个会话。
        """
        while state.pending:
            sns = sorted(state.pending)
            base = sns[0]

            frags: List[Tuple[int, bytes]] = []
            cursor = base
            while cursor in state.pending:
                frags.append(state.pending[cursor])
                cursor += 1

            first_frg = frags[0][0]
            if first_frg >= len(frags):
                # 首片之前还有缺片（正常现象：分片可能乱序到达，先到的往往是
                # 中间片或末片）。这里**必须等**，不能因为 una 越过就清掉——
                # una 只说明对端确认了它的接收进度，不代表我们这侧的分片
                # 已经无用（真机回归：过早清理导致只交付末尾残片）。
                return

            used = frags[: first_frg + 1]
            if used[-1][0] != 0:
                return  # 末片还没到，等

            if [fr for fr, _ in used] != list(range(first_frg, -1, -1)):
                # frg 不连续：这段确实有洞，丢弃避免拼出脏数据
                for offset in range(len(used)):
                    state.pending.pop(base + offset, None)
                self.stats["frags_dropped"] += 1
                continue

            message = b"".join(payload for _, payload in used)
            for offset in range(len(used)):
                state.pending.pop(base + offset, None)
            state.delivered_sn = max(state.delivered_sn, base + len(used) - 1)
            self.stats["messages_emitted"] += 1
            yield message

    def reset(self) -> None:
        """丢弃全部会话状态（采集停止/重连时调用）。"""
        self._convs.clear()


# ---------------------------------------------------------------------------
# protobuf 解码（wire format 子集）
# ---------------------------------------------------------------------------

# protobuf wire type：0=varint 1=fixed64 2=length-delimited 5=fixed32
_WIRE_VARINT = 0
_WIRE_FIXED64 = 1
_WIRE_LEN = 2
_WIRE_FIXED32 = 5


def read_varint(data: bytes, pos: int) -> Tuple[int, int]:
    """读一个 varint，返回 (值, 新位置)。"""
    result = 0
    shift = 0
    start = pos
    while True:
        if pos >= len(data):
            raise KcpDecodeError(f"varint 越界（起始 offset={start}，缓冲长={len(data)}）")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise KcpDecodeError(f"varint 过长（起始 offset={start}）")


def decode_message(data: bytes) -> Dict[int, List[object]]:
    """把一段 protobuf 消息解成 ``{字段号: [值, ...]}``。

    只做结构解码，不认字段名——字段号才是跨版本稳定的契约。
    - varint → ``int``
    - length-delimited → ``bytes``（是否为嵌套消息由上层按字段号决定）
    - fixed32/fixed64 → ``int``

    失败模式：任何越界/非法 wire type 抛 :class:`KcpDecodeError`，不会返回半截数据。
    """
    fields: Dict[int, List[object]] = {}
    pos = 0
    size = len(data)
    while pos < size:
        key, pos = read_varint(data, pos)
        field_no = key >> 3
        wire_type = key & 0x07
        if field_no == 0:
            raise KcpDecodeError(f"非法字段号 0（offset={pos}）")
        if wire_type == _WIRE_VARINT:
            value, pos = read_varint(data, pos)
        elif wire_type == _WIRE_LEN:
            length, pos = read_varint(data, pos)
            if length < 0 or pos + length > size:
                raise KcpDecodeError(
                    f"字段 {field_no} 声明长度 {length} 超出缓冲（offset={pos}, 总长={size}）"
                )
            value = data[pos:pos + length]
            pos += length
        elif wire_type == _WIRE_FIXED64:
            if pos + 8 > size:
                raise KcpDecodeError(f"字段 {field_no} fixed64 越界")
            value = struct.unpack_from("<Q", data, pos)[0]
            pos += 8
        elif wire_type == _WIRE_FIXED32:
            if pos + 4 > size:
                raise KcpDecodeError(f"字段 {field_no} fixed32 越界")
            value = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        else:
            # 3/4 是已废弃的 group，6/7 未定义；真实游戏流量不会出现
            raise KcpDecodeError(f"不支持的 wire type {wire_type}（字段 {field_no}）")
        fields.setdefault(field_no, []).append(value)
    return fields


def as_int(value: object, default: int = 0) -> int:
    """取 varint/fixed 字段为 int，容忍 ``bytes``（少数实现会用 length-delimited 包整数）。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, (bytes, bytearray)):
        try:
            return int(bytes(value).decode("ascii") or "0")
        except (UnicodeDecodeError, ValueError):
            return default
    return default


def as_text(value: object, default: str = "") -> str:
    """取 length-delimited 字段为 str；非 UTF-8 时退回 latin-1 保底，不抛异常。"""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        try:
            return bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return bytes(value).decode("latin-1", errors="replace")
    return default


def iter_length_delimited(fields: Dict[int, List[object]], field_no: int) -> Iterator[bytes]:
    """迭代某个字段的全部 length-delimited 值（repeated 字段展开）。"""
    for value in fields.get(field_no, ()):
        if isinstance(value, (bytes, bytearray)):
            yield bytes(value)


@dataclass
class GachaRecord:
    """一条已解码的抽卡记录（尚未做卡池映射）。

    ``item_type`` / ``item_id`` 组成映射表里的 ``"type:id"`` 键；
    ``rarity_raw`` 是服务端的 0 基稀有度，``stars = rarity_raw + 1``（见映射表口径）。

    ``player_id``
        抽卡回包自带的玩家 ID（字段 1）。它是**落库 uid 的唯一直采来源**：
        抓包链路不读账号配置，没有它就只能由操作者手工补 uid。同一个会话里
        每条记录都带同一个值，取第一个非空即可。
    """

    pool_id: str
    item_type: str
    item_id: str
    gacha_time_raw: int
    record_id: str = ""
    item_num: int = 1
    category: str = ""
    player_id: str = ""
    raw: Dict[str, object] = field(default_factory=dict)


# 从客户端二进制里核对到的抽卡回包字段名（顺序即字段登记顺序）。
# 这里保留字段号→名字的映射用于诊断日志；解码本身不依赖名字。
# **不要**把它当成完整 .proto：只登记已实测确认过的字段。
KNOWN_RECORD_FIELDS = (
    "player_id", "global_zone_id", "server_id", "time_zone_raw",
    "item_type", "item_id", "item_num", "item_num_present",
    "record_id", "reward_items", "pool_id", "gacha_time_raw",
)

# 单条记录的字段号（按上述顺序 1..N）。**若游戏改协议，这里必须同步**，
# 且要配合 tests/suite_azur_gacha_kcp_*.py 的夹具一起改。
RECORD_FIELD_PLAYER_ID = 1
RECORD_FIELD_POOL_ID = 11
RECORD_FIELD_ITEM_TYPE = 5
RECORD_FIELD_ITEM_ID = 6
RECORD_FIELD_ITEM_NUM = 7
RECORD_FIELD_RECORD_ID = 9
RECORD_FIELD_GACHA_TIME_RAW = 12
RECORD_FIELD_CATEGORY = 20


def decode_gacha_record(payload: bytes) -> Optional[GachaRecord]:
    """把一条消息尝试解成抽卡记录。

    返回 ``None`` 表示「这条消息不是抽卡记录」（可能是登录、心跳、其他业务），
    调用方据此跳过——游戏同一条连接上跑着几十种消息，不能见到就报错。
    """
    try:
        fields = decode_message(payload)
    except KcpDecodeError:
        return None
    if RECORD_FIELD_POOL_ID not in fields:
        return None
    item_type = _first_int(fields, RECORD_FIELD_ITEM_TYPE)
    item_id = _first_int(fields, RECORD_FIELD_ITEM_ID)
    if item_type is None or item_id is None:
        return None
    return GachaRecord(
        pool_id=str(_first_int(fields, RECORD_FIELD_POOL_ID) or ""),
        item_type=str(item_type),
        item_id=str(item_id),
        gacha_time_raw=_first_int(fields, RECORD_FIELD_GACHA_TIME_RAW) or 0,
        record_id=str(_first_int(fields, RECORD_FIELD_RECORD_ID) or ""),
        item_num=_first_int(fields, RECORD_FIELD_ITEM_NUM) or 1,
        category=str(_first_int(fields, RECORD_FIELD_CATEGORY) or ""),
        player_id=str(_first_int(fields, RECORD_FIELD_PLAYER_ID) or ""),
        raw={str(k): v for k, v in fields.items()},
    )


def _first_int(fields: Dict[int, List[object]], field_no: int) -> Optional[int]:
    values = fields.get(field_no)
    if not values:
        return None
    if isinstance(values[0], (bytes, bytearray)):
        # 嵌套消息：不在本层取值
        return None
    return as_int(values[0])


def decode_paginated_reply(payload: bytes) -> Optional[Dict[str, object]]:
    """尝试把一条消息解成抽卡历史的分页回包。

    返回 ``{"records": [...], "next_cursor": str, "has_more": bool}``；
    不含分页关键字段时返回 ``None``。

    ``next_cursor`` / ``has_more`` 是从客户端二进制里核对到的分页契约：
    服务端按 category 逐页给，游标不前进就说明到底了（原工具专门有个
    ``nonzero_cursor_exercised`` 校验来防「以为翻完了其实没有」）。
    """
    try:
        fields = decode_message(payload)
    except KcpDecodeError:
        return None
    has_more_values = fields.get(30)
    if has_more_values is None:
        return None
    records = [
        record
        for record in (decode_gacha_record(chunk) for chunk in iter_length_delimited(fields, 21))
        if record is not None
    ]
    next_cursor = ""
    if 31 in fields:
        raw_cursor = fields[31][0]
        next_cursor = as_text(raw_cursor) if isinstance(raw_cursor, (bytes, bytearray)) else str(raw_cursor)
    return {
        "records": records,
        "next_cursor": next_cursor,
        "has_more": bool(as_int(has_more_values[0])),
    }


def collect_records(messages: Iterable[bytes]) -> List[GachaRecord]:
    """从一批已重组消息里抽出所有抽卡记录（含分页回包内嵌的记录）。"""
    out: List[GachaRecord] = []
    seen: set = set()
    for message in messages:
        page = decode_paginated_reply(message)
        candidates = page["records"] if page else []
        if not candidates:
            single = decode_gacha_record(message)
            candidates = [single] if single else []
        for record in candidates:
            key = (record.record_id, record.pool_id, record.item_id, record.gacha_time_raw)
            if key in seen:
                continue
            seen.add(key)
            out.append(record)
    return out
