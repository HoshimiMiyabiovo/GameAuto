"""抽卡记录的时间排序口径（跨游戏共用）。

为什么单独拎一个模块：hub / hoyo_analysis / luck_analysis / wuwa_analysis
四个地方都要「按真实抽序升序走格」算垫数（出金抽数）。以前各处自己写
`sorted(records, key=lambda r: (str(r["time"]), str(r["record_id"])))`，
只要一个账号里同时存在两种时间写法，整段顺序就会错位。

真库事实（2026-12-18 本机 data/workflow.sqlite3，原神 uid 239636783）：

    ISO 带时区   2026-12-16T20:03:42+08:00   4417 条（官方 API 导出）
    朴素空格     2026-12-16 20:03:42          420 条（UIGF / 老导出）

ASCII 里 ``' '``(0x20) ``< 'T'``(0x54)，所以**同一天**的朴素时间整体排在该日
ISO 时间前面：2026-09-23 那 30 条 ISO 行被排到同日 60 条朴素行之后，于是武器池
「阿莫斯之弓」的垫数被算成 95 抽——武器池硬保底 80，物理不可能；同一天
11:46:51 的提纳里还被排到 11:47:18 的奥黛塔后面。这都是排序键的锅，不是数据。

排序键 = (解析后的时间, 数值化 record_id)：

    - 时间先按 datetime 解析（时区后缀只丢弃不换算，见 parse_record_time）；
    - 同一秒里的连抽靠 record_id 区分，按**数值**比较（字符串比较在位数不同时
      会错，例如无限暖暖的 `_legacy_7` 与 `1000`、以及跨位数流水号）。
     - 2026-12-19 起复合 record_id（终末地/鸣潮/暖暖/异环/蓝原的前缀 + 时间 +
      序位）按「文本段 / 数字段」自然序比：`_2 < _10`、`_91 < _100`、
      `_999 < _1000`，基础 id 排在 `_2` 重复后缀之前。展示层统一先按真实
      抽序升序算垫数/标签，再由 build_high_rarity_records 末尾 reverse 成新→旧。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Tuple

# 覆盖：2026-12-16T20:03:42+08:00 / 2026-12-16 20:03:42 / 2026/12/16 20:03
# / 2026-12-16（只有日期）/ 带毫秒。日期与时间之间允许 T、空格或下划线。
_TIME_RE = re.compile(
    r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})"
    r"(?:[Tt _]+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:\.\d+)?)?"
)

_EPOCH = datetime.min

# 复合 record_id（终末地/鸣潮/暖暖/异环/蓝原前缀 + 时间 + 序位）拆成「文本段/
# 数字段」交替序列，数字段按数值比较：`_2` 在 `_10` 前、`_999` 在 `_1000` 前。
_NATURAL_TOKEN_RE = re.compile(r"(\d+)")


def parse_record_time(value: Any) -> datetime:
    """把各种写法的抽卡时间解析成 naive datetime（当地墙上时间）。

    时区后缀（``+08:00`` / ``Z``）**只丢弃、不换算**：官方接口与 UIGF 导出的
    都是当地墙上时间，界面展示的也是它；换算成 UTC 反而会让日期与游戏内历史
    对不上（跨零点时最明显）。

    解析不出来（空串、脏数据）返回 ``datetime.min``，即排在最前：这类行统计上
    本就是可疑数据，宁可让它落在最早那段，也不要默默算进"最近一金"的垫数。
    """
    text = str(value or "").strip()
    if not text:
        return _EPOCH
    match = _TIME_RE.search(text)
    if not match:
        return _EPOCH
    year, month, day, hour, minute, second = match.groups()
    try:
        return datetime(
            int(year), int(month), int(day),
            int(hour or 0), int(minute or 0), int(second or 0),
        )
    except ValueError:  # 2026-02-31 这类不存在的日期
        return _EPOCH


def record_id_sort_key(value: Any) -> Tuple[Any, ...]:
    """record_id 排序键：纯数字按数值比；带前缀的复合 id 按自然序比。

    为什么不能只比原串：终末地 `..._91` 会排到 `..._100` 后面、蓝原十连
    `..._2` 会排到 `..._10` 后面、暖暖 `..._999` 会排到 `..._1000` 后面——
    同秒批内抽序被打散，垫数跟着错位。复合 id 统一拆成「文本段 / 数字段」
    交替序列，数字段按数值比；纯数字 id（米哈游系）仍走最快的 (0, int)。
    `_legacy_7` 这类非数字开头的 id 排在纯数字之后（原行为）。
    """
    text = str(value or "").strip()
    if not text:
        return (1, (), "")
    if text.isdigit():
        return (0, ((0, int(text)),), text)
    tokens: List[Tuple[int, Any]] = []
    for part in _NATURAL_TOKEN_RE.split(text):
        if not part:
            continue
        tokens.append((0, int(part)) if part.isdigit() else (1, part))
    return (1, tuple(tokens), text)


def time_sort_key(value: Any) -> Tuple[datetime, str]:
    """只按时间排序时的键（附原始串做同秒兜底，保持稳定）。"""
    return (parse_record_time(value), str(value or ""))


def record_sort_key(record: Mapping[str, Any]) -> Tuple[datetime, Tuple[Any, ...]]:
    return (
        parse_record_time(record.get("time", "")),
        record_id_sort_key(record.get("record_id", "")),
    )


def sort_records(records: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按真实抽序（升序）返回记录列表；不修改入参。"""
    return sorted(records, key=record_sort_key)


def sort_by_time_attr(records: Iterable[Any], attr: str = "gacha_time_str") -> List[Any]:
    """按对象的时间属性升序排序（鸣潮 `WuwaGachaRecord` 这类非 dict 记录）。"""
    return sorted(records, key=lambda item: time_sort_key(getattr(item, attr, "")))
