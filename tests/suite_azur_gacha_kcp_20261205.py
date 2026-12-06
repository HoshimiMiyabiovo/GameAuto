"""蓝色星原抽卡采集：KCP 重组 / protobuf 解码 / 卡池映射 回归（2026-12-05）。

覆盖链路里**纯逻辑**的三层，不含真实抓包（那需要管理员驱动，只做离线夹具）：

1. ``azur_promilia_kcp``：KCP 分片重组（乱序、多片消息、重传去重、非 KCP 包跳过）
   与 protobuf wire format 解码（varint / length-delimited / 越界防护）。
2. ``azur_promilia_sync``：``pool_id → category → 分类名`` 两级映射、
   ``rarity_raw → stars`` 口径、未知池/未知产物的降级、合成 record_id 稳定性。
3. ``azur_promilia_capture``：管理员检测、IP 包取 UDP 载荷的边界情况。

未覆盖：WinDivert 真实抓包（需管理员 + 驱动，归实机验证）。

口径说明：夹具里的抽卡记录全部是**编造的假数据**（UID 用 250000000001 这类
明显假值，物品 ID 只借真实 ID 段保证映射命中），不含任何真实账号数据。
"""

from __future__ import annotations

import json
import struct
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.gacha import azur_promilia_capture as cap
from game_auto.gacha import azur_promilia_kcp as kcp
from game_auto.gacha import azur_promilia_sync as sync

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  PASS {name}")
        return
    msg = f"  FAIL {name}" + (f" → {detail}" if detail else "")
    print(msg)
    FAILURES.append(name)


# ---------------------------------------------------------------------------
# 夹具：构造 KCP 包与 protobuf 消息
# ---------------------------------------------------------------------------


def build_kcp(conv: int, sn: int, frg: int, payload: bytes, cmd: int = 81) -> bytes:
    """构造一个 KCP 分片（头部 24 字节 + 载荷）。

    头部字段顺序：conv(I) cmd(B) frg(B) wnd(H) ts(I) sn(I) una(I) len(I)。
    ``cmd`` 默认 81 = PUSH（KCP 规范里就是十进制 81~84，不是 0x51）。
    """
    header = struct.pack(
        "<IBBHIIII", conv, cmd, frg, 512, 0, sn, sn, len(payload),
    )
    return header + payload


def pb_varint(value: int) -> bytes:
    """protobuf varint 编码。"""
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def pb_field(field_no: int, wire_type: int, value) -> bytes:
    """构造单个 protobuf 字段。"""
    out = bytearray()
    out += pb_varint((field_no << 3) | wire_type)
    if wire_type == 0:
        out += pb_varint(int(value))
    elif wire_type == 2:
        data = value if isinstance(value, bytes) else str(value).encode("utf-8")
        out += pb_varint(len(data))
        out += data
    return bytes(out)


def build_record(pool_id: int, item_type: int, item_id: int, ts: int, rid: int,
                 player_id: int = 0) -> bytes:
    """按 KCP 模块登记的字段号拼一条抽卡记录。

    ``player_id`` 是回包自带的玩家 ID（字段 1），落库 uid 的唯一直采来源；
    夹具默认 0 = 不带该字段，用于验证「缺失时不猜」的分支。
    """
    msg = b""
    if player_id:
        msg += pb_field(kcp.RECORD_FIELD_PLAYER_ID, 0, player_id)
    msg += pb_field(kcp.RECORD_FIELD_POOL_ID, 0, pool_id)
    msg += pb_field(kcp.RECORD_FIELD_ITEM_TYPE, 0, item_type)
    msg += pb_field(kcp.RECORD_FIELD_ITEM_ID, 0, item_id)
    msg += pb_field(kcp.RECORD_FIELD_ITEM_NUM, 0, 1)
    msg += pb_field(kcp.RECORD_FIELD_RECORD_ID, 0, rid)
    msg += pb_field(kcp.RECORD_FIELD_GACHA_TIME_RAW, 0, ts)
    return msg


def build_page(records: list[bytes], next_cursor: str, has_more: bool) -> bytes:
    """按分页回包结构拼：字段 21 重复记录 / 30 has_more / 31 next_cursor。"""
    msg = b""
    for record in records:
        msg += pb_field(21, 2, record)
    msg += pb_field(30, 0, 1 if has_more else 0)
    if next_cursor:
        msg += pb_field(31, 2, next_cursor)
    return msg


FAKE_UID = "250000000001"


# ---------------------------------------------------------------------------
# 1. KCP 重组
# ---------------------------------------------------------------------------


def test_kcp_single_fragment() -> None:
    print("\n[1] KCP 单分片消息")
    ra = kcp.KcpReassembler()
    body = b"hello-kcp-payload"
    got = list(ra.feed(build_kcp(conv=7, sn=1, frg=0, payload=body)))
    check("单分片直通", got == [body], f"got={got!r}")
    check("统计 emitted=1", ra.stats["messages_emitted"] == 1)


def test_kcp_multi_fragment_in_order() -> None:
    print("\n[2] KCP 多分片消息（顺序到达）")
    ra = kcp.KcpReassembler()
    part1, part2, part3 = b"AAA", b"BBB", b"CCC"
    # frg 是倒序分片号：3 片消息首片 frg=2，末片 frg=0
    out = list(ra.feed(build_kcp(conv=9, sn=10, frg=2, payload=part1)))
    out += list(ra.feed(build_kcp(conv=9, sn=11, frg=1, payload=part2)))
    out += list(ra.feed(build_kcp(conv=9, sn=12, frg=0, payload=part3)))
    check("三片拼成一条", out == [b"AAABBBCCC"], f"got={out!r}")


def test_kcp_out_of_order() -> None:
    print("\n[3] KCP 乱序到达")
    ra = kcp.KcpReassembler()
    part1, part2 = b"first-", b"second"
    # 先到末片，后到首片
    out = list(ra.feed(build_kcp(conv=11, sn=21, frg=1, payload=part1)))
    check("首片未齐时不交付", out == [], f"got={out!r}")
    out = list(ra.feed(build_kcp(conv=11, sn=22, frg=0, payload=part2)))
    check("补齐后交付完整消息", out == [b"first-second"], f"got={out!r}")


def test_kcp_duplicate_sn() -> None:
    print("\n[4] KCP 重传包去重")
    ra = kcp.KcpReassembler()
    body = b"retransmit-me"
    first = list(ra.feed(build_kcp(conv=3, sn=5, frg=0, payload=body)))
    second = list(ra.feed(build_kcp(conv=3, sn=5, frg=0, payload=body)))
    check("首次交付", first == [body])
    check("重传不重复交付", second == [], f"got={second!r}")
    check("统计 duplicate=1", ra.stats["segments_duplicate"] == 1)


def test_kcp_non_kcp_payload() -> None:
    print("\n[5] 非 KCP / 无载荷包")
    ra = kcp.KcpReassembler()
    check("过短包跳过", list(ra.feed(b"\x00\x01\x02")) == [])
    check("空载荷不产出", list(ra.feed(build_kcp(conv=1, sn=1, frg=0, payload=b""))) == [])
    # len 字段声明超过实长 → 判定非 KCP
    bad = struct.pack("<IBBHIIII", 1, 0x81, 0, 1, 0, 1, 1, 999) + b"x"
    check("长度不符跳过", list(ra.feed(bad)) == [])
    # 两个无效样本计入 non_kcp；空载荷那条算「合法 KCP 但无载荷」，只进 segments_seen
    check("统计 non_kcp=2", ra.stats["segments_non_kcp"] == 2, str(ra.stats))
    check("统计 seen=1（仅空载荷那条）", ra.stats["segments_seen"] == 1, str(ra.stats))
    check("无消息产出", ra.stats["messages_emitted"] == 0)


def test_kcp_conv_isolation() -> None:
    print("\n[6] 不同 conv 不串消息")
    ra = kcp.KcpReassembler()
    out = list(ra.feed(build_kcp(conv=100, sn=1, frg=1, payload=b"A")))
    out += list(ra.feed(build_kcp(conv=200, sn=2, frg=0, payload=b"B")))
    check("各自独立拼装", out == [b"B"], f"got={out!r}")
    out2 = list(ra.feed(build_kcp(conv=100, sn=2, frg=0, payload=b"C")))
    check("conv=100 补其后拼出", out2 == [b"AC"], f"got={out2!r}")


# ---------------------------------------------------------------------------
# 2. protobuf 解码
# ---------------------------------------------------------------------------


def test_pb_varint() -> None:
    print("\n[7] protobuf varint")
    check("单字节", kcp.read_varint(b"\x08", 0) == (8, 1))
    check("多字节 300", kcp.read_varint(b"\xac\x02", 0) == (300, 2))
    try:
        kcp.read_varint(b"\x80", 0)
        check("截断 varint 抛错", False, "未抛异常")
    except kcp.KcpDecodeError:
        check("截断 varint 抛错", True)


def test_pb_decode_record() -> None:
    print("\n[8] 抽卡记录解码")
    msg = build_record(pool_id=1001, item_type=1, item_id=101010, ts=1763000000, rid=88001)
    record = kcp.decode_gacha_record(msg)
    check("解出记录", record is not None)
    if record is None:
        return
    check("pool_id", record.pool_id == "1001", record.pool_id)
    check("item_type", record.item_type == "1", record.item_type)
    check("item_id", record.item_id == "101010", record.item_id)
    check("time_raw", record.gacha_time_raw == 1763000000, str(record.gacha_time_raw))
    check("record_id", record.record_id == "88001", record.record_id)
    check("未带 player_id 时为空", record.player_id == "", record.player_id)

    # 带 player_id：这是落库 uid 的唯一直采来源（抓包侧不读账号配置）
    with_pid = kcp.decode_gacha_record(
        build_record(pool_id=1001, item_type=1, item_id=101010, ts=1763000000,
                     rid=88001, player_id=250000000001)
    )
    check("解出 player_id", with_pid is not None and with_pid.player_id == "250000000001",
          with_pid.player_id if with_pid else "None")
    check("uid 优先级：player_id 压过 fallback",
          sync.resolve_record_uid([with_pid] if with_pid else [], "999") == "250000000001")
    check("uid 缺失时退回 fallback",
          sync.resolve_record_uid([record], "999") == "999")


def test_pb_decode_non_record() -> None:
    print("\n[9] 非抽卡消息不误判")
    # 只有 pool_id 没有产物 → 不是记录
    no_item = pb_field(kcp.RECORD_FIELD_POOL_ID, 0, 1001)
    check("缺产物返回 None", kcp.decode_gacha_record(no_item) is None)
    # 完全无关的消息（登录类）
    other = pb_field(1, 0, 12345) + pb_field(2, 2, b"login")
    check("无关消息返回 None", kcp.decode_gacha_record(other) is None)


def test_pb_bounds() -> None:
    print("\n[10] protobuf 越界防护")
    # 字段声明长度 100 但缓冲只有几个字节
    broken = pb_varint((21 << 3) | 2) + pb_varint(100) + b"xx"
    try:
        kcp.decode_message(broken)
        check("超长声明抛错", False, "未抛异常")
    except kcp.KcpDecodeError:
        check("超长声明抛错", True)
    # 非法 wire type
    bad_wire = pb_varint((5 << 3) | 7)
    try:
        kcp.decode_message(bad_wire)
        check("非法 wire type 抛错", False, "未抛异常")
    except kcp.KcpDecodeError:
        check("非法 wire type 抛错", True)


def test_pb_paginated_reply() -> None:
    print("\n[11] 分页回包解码")
    records = [
        build_record(1001, 1, 101010, 1763000000, 1),
        build_record(1001, 1, 101003, 1763000060, 2),
    ]
    page = build_page(records, next_cursor="cursor-2", has_more=True)
    parsed = kcp.decode_paginated_reply(page)
    check("解出分页", parsed is not None)
    if parsed is None:
        return
    check("记录数 2", len(parsed["records"]) == 2, str(len(parsed["records"])))
    check("has_more", parsed["has_more"] is True)
    check("next_cursor", parsed["next_cursor"] == "cursor-2", parsed["next_cursor"])

    # 末页：has_more=0 且无游标
    last = kcp.decode_paginated_reply(build_page(records[:1], "", False))
    check("末页 has_more=False", last is not None and last["has_more"] is False)


def test_collect_records_dedup() -> None:
    print("\n[12] 批量抽取 + 采集内去重")
    one = build_record(1001, 1, 101010, 1763000000, 1)
    messages = [one, one, build_page([one], "", False)]
    records = kcp.collect_records(messages)
    check("同一条只留一次", len(records) == 1, str(len(records)))


# ---------------------------------------------------------------------------
# 3. 映射与入库
# ---------------------------------------------------------------------------


def test_mapping_loaded() -> None:
    print("\n[13] 映射表完整性")
    mapping = sync.load_mapping()
    check("resource_version", mapping["resource_version"] == "2302423", mapping["resource_version"])
    check("categories 5 项", len(mapping["categories"]) == 5, str(len(mapping["categories"])))
    check("pools 5 项", len(mapping["pools"]) == 5, str(len(mapping["pools"])))
    # 客户端资源侧全量是 103 条，其中 5 条是 `[test]` 前缀的技能承载物
    # （1:16001/17001/18001/19001/199999，标注「不可用」，真实抽卡不会产出），
    # 入库前已剔除，故为 98 条。
    check("items 98 项（已剔除 test 噪声）", len(mapping["items"]) == 98, str(len(mapping["items"])))
    # 角色 23 + 灵子 75
    role_count = sum(1 for key in mapping["items"] if key.startswith("1:"))
    spirit_count = sum(1 for key in mapping["items"] if key.startswith("9:"))
    check("角色 23 条", role_count == 23, str(role_count))
    check("灵子 75 条", spirit_count == 75, str(spirit_count))
    # 不应残留 test 条目
    leftover = [key for key, value in mapping["items"].items() if "test" in str(value.get("name", ""))]
    check("无 test 残留", leftover == [], str(leftover))


def test_pool_category_chain() -> None:
    print("\n[14] 池号 → 分类 两级映射")
    cases = {
        "1001": ("桃笺为契", "弦定观测"),
        "2001": ("绯影入怀", "羁点观测"),
        "8001": ("始源观测", "新手观测"),
        "9001": ("恒常观测", "角色常驻"),
        "10001": ("恒序观测", "灵子常驻"),
    }
    for pool_id, expected in cases.items():
        check(f"pool {pool_id}", sync.resolve_pool(pool_id) == expected, str(sync.resolve_pool(pool_id)))


def test_unknown_pool_degrades() -> None:
    print("\n[15] 未知池降级（不抛异常）")
    name, category = sync.resolve_pool("9999")
    check("池名带编号", name == "卡池 #9999", name)
    check("分类为空", category == "", category)
    # category 未登记的池
    name2, category2 = sync.resolve_pool("7001")
    check("未登记池仍给编号", name2 == "卡池 #7001", name2)


def test_stars_offset() -> None:
    print("\n[16] rarity_raw → stars 口径（恒差 1）")
    # 角色：rarity_raw 3→4 星，4→5 星
    check("角色 4 星", sync.resolve_item("1", "101003")[1] == "4")
    check("角色 5 星", sync.resolve_item("1", "101010")[1] == "5")
    # 灵子：2→3、3→4、4→5
    check("灵子 3 星", sync.resolve_item("9", "10014")[1] == "3")
    check("灵子 4 星", sync.resolve_item("9", "10001")[1] == "4")
    check("灵子 5 星", sync.resolve_item("9", "10021")[1] == "5")
    # 交叉校验：映射表内 stars - rarity_raw 恒为 1
    mapping = sync.load_mapping()
    offsets = {
        int(entry["stars"]) - int(entry["rarity_raw"])
        for entry in mapping["items"].values()
    }
    check("全表偏移恒为 1", offsets == {1}, str(offsets))


def test_unknown_item_degrades() -> None:
    print("\n[17] 未知产物不补数值")
    name, stars, type_name = sync.resolve_item("1", "199999")
    check("名称留空", name == "", name)
    check("星级留空（不补 0）", stars == "", stars)
    # 类型名仍可给出（type 1 = 角色）
    check("类型名保留", type_name == "角色", type_name)


def test_time_format() -> None:
    print("\n[18] 时间格式化")
    check("秒级", sync.format_gacha_time(1763000000) == "2025-11-13 10:13:20", sync.format_gacha_time(1763000000))
    check("毫秒级对齐秒级", sync.format_gacha_time(1763000000000) == "2025-11-13 10:13:20")
    check("0 返回空", sync.format_gacha_time(0) == "")
    check("非法返回空", sync.format_gacha_time("abc") == "")


def test_to_db_record() -> None:
    print("\n[19] 转表结构")
    record = kcp.GachaRecord(
        pool_id="1001", item_type="1", item_id="101010",
        gacha_time_raw=1763000000, record_id="88001",
    )
    row = sync.to_db_record(record, FAKE_UID)
    check("uid", row["uid"] == FAKE_UID)
    check("gacha_type 存展示名", row["gacha_type"] == "桃笺为契", row["gacha_type"])
    check("uigf 存池号", row["uigf_gacha_type"] == "1001", row["uigf_gacha_type"])
    check("name", row["name"] == "涂山小玉", row["name"])
    check("rank_type", row["rank_type"] == "5", row["rank_type"])
    check("item_type", row["item_type"] == "角色", row["item_type"])
    check("timezone", row["timezone"] == "UTC+8")
    raw = json.loads(row["raw_json"])
    check("raw_json 带来源", raw["source"] == "kcp_capture", raw.get("source", ""))
    check("raw_json 带池号", raw["pool_id"] == "1001")


def test_synthetic_record_id_stable() -> None:
    print("\n[20] 无 record_id 时合成 ID 稳定")
    record = kcp.GachaRecord(
        pool_id="1001", item_type="1", item_id="101010",
        gacha_time_raw=1763000000, record_id="",
    )
    first = sync.to_db_record(record, FAKE_UID)["record_id"]
    second = sync.to_db_record(record, FAKE_UID)["record_id"]
    check("两次一致", first == second, f"{first} vs {second}")
    check("带前缀", first.startswith("ap_"), first)
    # 不同 uid 不应撞车
    other = sync.to_db_record(record, "250000000002")["record_id"]
    check("跨 uid 不撞", first != other)


def test_build_rows_dedup() -> None:
    print("\n[21] 批量转换：去重且不按内容误删")
    same = kcp.GachaRecord("1001", "1", "101010", 1763000000, "900")
    # 十连里同一件物品连出两次：record_id 不同 → 必须都保留
    twin_a = kcp.GachaRecord("1001", "1", "101003", 1763000001, "901")
    twin_b = kcp.GachaRecord("1001", "1", "101003", 1763000001, "902")
    rows = sync.build_rows([same, same, twin_a, twin_b], FAKE_UID)
    check("重复 ID 去重", len(rows) == 3, str(len(rows)))
    check("同内容不同 ID 保留", sum(1 for r in rows if r["item_id"] == "101003") == 2)


def test_summarize() -> None:
    print("\n[22] 汇总")
    rows = sync.build_rows(
        [
            kcp.GachaRecord("1001", "1", "101010", 1763000000, "1"),
            kcp.GachaRecord("1001", "1", "101003", 1763000060, "2"),
            kcp.GachaRecord("9999", "1", "999999", 1763000120, "3"),
        ],
        FAKE_UID,
    )
    summary = sync.summarize(rows)
    check("total", summary["total"] == 3, str(summary["total"]))
    check("未知池计数", summary["unknown_pools"] == 1, str(summary["unknown_pools"]))
    check("未知产物计数", summary["unknown_items"] == 1, str(summary["unknown_items"]))
    check("星级分布含 5/4", summary["stars"].get("5") == 1 and summary["stars"].get("4") == 1, str(summary["stars"]))


# ---------------------------------------------------------------------------
# 4. 抓包层边界
# ---------------------------------------------------------------------------


def test_capture_filter_constant() -> None:
    print("\n[23] 过滤器只监听 2001 端口")
    check("端口常量", cap.AZUR_GAME_PORT == 2001, str(cap.AZUR_GAME_PORT))
    check("出向条件", "udp.DstPort == 2001" in cap.AZUR_CAPTURE_FILTER)
    check("入向条件", "udp.SrcPort == 2001" in cap.AZUR_CAPTURE_FILTER)
    check("仅 udp", cap.AZUR_CAPTURE_FILTER.startswith("udp and"))


def test_udp_payload_extract() -> None:
    print("\n[24] 从 IP 包取 UDP 载荷")
    payload = b"kcp-body"
    # IPv4：版本4 IHL=5 → 20 字节头，协议 17=UDP，UDP 头 8 字节
    ipv4 = bytes([0x45, 0x00]) + b"\x00" * 7 + bytes([17]) + b"\x00" * 10 + b"\x00" * 8 + payload
    check("IPv4 取值", cap._udp_payload_from_ip(ipv4) == payload, str(cap._udp_payload_from_ip(ipv4)))
    # 非 UDP（TCP=6）
    tcp = bytes([0x45, 0x00]) + b"\x00" * 7 + bytes([6]) + b"\x00" * 10 + b"\x00" * 8 + payload
    check("TCP 返回空", cap._udp_payload_from_ip(tcp) == b"")
    check("过短返回空", cap._udp_payload_from_ip(b"\x45") == b"")
    # IPv6：40 字节基础头（版本 4bit + 流量类 8bit + 流标签 20bit = 4B，
    # 载荷长度 2B，next header 1B，hop limit 1B，源/目的地址各 16B）
    ipv6_base = bytes([0x60, 0x00, 0x00, 0x00])  # 版本6 + 流量类 + 流标签
    ipv6_base += b"\x00\x00"                     # 载荷长度（解析不校验）
    ipv6_base += bytes([17])                     # next header = UDP
    ipv6_base += b"\x00"                         # hop limit
    ipv6_base += b"\x00" * 32                    # 源地址 16B + 目的地址 16B
    ipv6 = ipv6_base + b"\x00" * 8 + payload      # 8B UDP 头 + 载荷
    check(
        "IPv6 基础头 40 字节", len(ipv6_base) == 40, str(len(ipv6_base)),
    )
    check("IPv6 取值", cap._udp_payload_from_ip(ipv6) == payload, str(cap._udp_payload_from_ip(ipv6)))


def test_capture_requires_admin() -> None:
    print("\n[25] 无管理员权限时明确报错")
    session = cap.AzurCaptureSession(timeout=1)
    original = cap.is_admin
    try:
        cap.is_admin = lambda: False  # type: ignore[assignment]
        try:
            session.start()
            check("应抛 AzurCaptureUnavailable", False, "未抛异常")
        except cap.AzurCaptureUnavailable:
            check("应抛 AzurCaptureUnavailable", True)
    finally:
        cap.is_admin = original
        session.stop()


def test_mapping_error_on_missing_file() -> None:
    print("\n[26] 映射表缺失时明确报错")
    try:
        sync.load_mapping(str(PROJECT_ROOT / "no_such_mapping.json"))
        check("应抛 AzurMappingError", False, "未抛异常")
    except sync.AzurMappingError:
        check("应抛 AzurMappingError", True)
    finally:
        sync.load_mapping.cache_clear()


def main() -> int:
    test_kcp_single_fragment()
    test_kcp_multi_fragment_in_order()
    test_kcp_out_of_order()
    test_kcp_duplicate_sn()
    test_kcp_non_kcp_payload()
    test_kcp_conv_isolation()
    test_pb_varint()
    test_pb_decode_record()
    test_pb_decode_non_record()
    test_pb_bounds()
    test_pb_paginated_reply()
    test_collect_records_dedup()
    test_mapping_loaded()
    test_pool_category_chain()
    test_unknown_pool_degrades()
    test_stars_offset()
    test_unknown_item_degrades()
    test_time_format()
    test_to_db_record()
    test_synthetic_record_id_stable()
    test_build_rows_dedup()
    test_summarize()
    test_capture_filter_constant()
    test_udp_payload_extract()
    test_capture_requires_admin()
    test_mapping_error_on_missing_file()

    print("\n" + "=" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
