"""蓝色星原：旅谣 抽卡历史页的 OCR 版面解析（纯逻辑，不截图、不点击、不联网）。

为什么要有这条路
----------------
协议侧（``azur_promilia_kcp``）能重组 KCP、能解 protobuf，但**载荷是
AES-GCM 密文**，解密要自己握手并伪造客户端登录（见
``docs/notes/azur-promilia-handshake-feasibility-20261205.md``）。而抽卡历史
是**游戏原生 UI**，本来就以明文渲染在屏幕上——OCR 读屏是零协议风险的路子。

本模块只负责「一帧 OCR 结果 → 一批抽卡记录」这一件事：

    截图/OCR（调用方用 ocr_click_tester._ocr_scan）
        → parse_history_frame()  ← 本模块
             → GachaRecord（与 KCP 链路同一个 dataclass）
                  → azur_promilia_sync.build_rows() → 入库

复用 ``GachaRecord`` 而不是另造结构，是为了让入库、映射、统计三条下游
完全共用：OCR 与抓包只是两个数据源，落库口径必须一致。

版面为什么不能写死坐标
----------------------
抽卡记录页随分辨率/窗口尺寸/UI 版本变化，写死像素必然碎。这里只依赖
**三个相对稳定的语义线索**：

1. **物品名**：映射表里有 98 条产物名（角色 23 + 灵子 75），OCR 出来的
   文本只要等于其中之一（或与之高度相似）就算命中一件产物。这是唯一
   可靠的定位锚点——不依赖颜色、不依赖图标模板。
2. **星级**：不靠 OCR 认颜色/星星图标，而是**从映射表反查**（名字唯一）。
   唯一的重名是「星临者」（两个 ID 同为 4 星），取先登记的那条即可。
3. **时间**：记录行右侧通常有「YYYY-MM-DD HH:MM:SS」或「MM-DD HH:MM」，
   用正则从整帧里捞，再按 y 坐标绑到最近的行。

也就是说：**一行 = 一个物品名 + 同一水平带里的时间**。竖排卡片、横排
列表都能这么配，只要「名字与时间在同一行高度」成立。

做不到的时候怎么办
------------------
- 一帧里认不出任何已知物品名 → 返回空列表，调用方按「这屏没数据 / 不是
  记录页」处理，**不猜**。
- 时间缺失 → 该条 ``gacha_time_raw=0``，入库时 ``time`` 为空串。这比编一个
  时间诚实（``format_gacha_time`` 对 0 返回空串，是既有契约）。
- 名字近似匹配只在「编辑距离 ≤ 1 且长度 ≥ 3」时接受，且必须唯一命中；
  两个候选都近似时放弃该条，避免把「佩佩」认成「芃芃」这类错配。

顺序与去重
----------
抽卡记录页通常**新的在上**（倒序）。本模块不做顺序假设，只按时间排序输出；
同一帧内按「物品名 + 时间 + 行 y」去重，跨帧去重交给上层（翻页时会重叠）。

与翻页的关系
------------
翻页时相邻两屏必然有重叠行。上层用 ``record_key()`` 做跨帧去重；
本模块只保证「同一帧内不重复」。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .azur_promilia_kcp import GachaRecord
from .azur_promilia_sync import load_mapping
from .record_order import parse_record_time

LOGGER = logging.getLogger("GameAutomation")

# 时间戳形态（记录页实测写法）：
#   2026-12-05 21:03:11 / 2026/12/05 21:03 / 12-05 21:03
# 只认「有月份和日」的，避免把「21:03」这种孤立时间当记录时间。
_TIME_PATTERNS = (
    re.compile(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?"),
    re.compile(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)"),
)

# 名字近似匹配的阈值。编辑距离 1 对 2~3 字的名字太宽松（「佩佩」↔「芃芃」
# 距离就是 1），所以 2 字名要求完全相等，3 字及以上才允许 1 个字的偏差。
_FUZZY_MIN_LEN = 3
_FUZZY_MAX_DISTANCE = 1

# 一行内「名字」与「时间」的纵向容差（占该帧高度的比例）。记录行高度通常
# 在窗口高度的 4%~8%，取 3% 能容忍 OCR 框抖动又不跨行。
_ROW_BAND_RATIO = 0.03


@dataclass(frozen=True)
class HistoryRow:
    """一帧里解析出的一条抽卡记录（尚未映射成入库行）。

    ``stars`` 来自映射表反查，**不是**从画面上认的；``item_type``/``item_id``
    是映射表里的键，保证与抓包链路落库后完全同构。

    ``pool_label`` 由采集层在收录时补上（解析阶段还没有池信息——一行记录
    本身不带池标记），用于跨池翻页后仍能正确归属。
    """

    name: str
    item_type: str
    item_id: str
    stars: str
    time_text: str = ""
    gacha_time_raw: int = 0
    y: int = 0
    pool_label: str = ""

    def record_key(self) -> Tuple[str, str, str, str]:
        """跨帧去重键：池名 + 名字 + 时间 + 星级。

        不用 y 坐标——翻页后同一行会跑到不同高度，用坐标去重会把同一抽
        算成两条。带池名是因为不同池里可能出现同名同时间的行（不同池的
        十连时间是独立下发的），不带池会把它们误并成一条。
        """
        return (self.pool_label, self.name, self.time_text, self.stars)


def _build_name_index() -> Dict[str, Tuple[str, str, str]]:
    """物品名 → (item_type, item_id, stars)。

    重名（映射表里只有「星临者」两个 ID）取**先登记的**那条：两者同星级
    同类型，落库后统计口径一致，差异只在 item_id，不影响任何分析。
    """
    index: Dict[str, Tuple[str, str, str]] = {}
    try:
        items = load_mapping().get("items") or {}
    except Exception as exc:  # noqa: BLE001 - 映射表坏了由调用方报错，这里不抛
        LOGGER.warning("[蓝色星原OCR] 映射表加载失败，物品名索引为空: %s", exc)
        return index
    for key, entry in items.items():
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        item_type, _, item_id = str(key).partition(":")
        if not item_type or not item_id:
            continue
        index.setdefault(name, (item_type, item_id, str(entry.get("stars") or "")))
    return index


def _edit_distance(a: str, b: str, limit: int = 2) -> int:
    """带提前退出的 Levenshtein 距离（只用来判 ≤1，不必求精确大值）。"""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


def match_item_name(text: str, index: Optional[Dict[str, Tuple[str, str, str]]] = None):
    """把一段 OCR 文本匹配成映射表里的产物，返回 ``(name, entry)`` 或 ``None``。

    匹配顺序：完全相等 → 去空格后相等 → 被包含（OCR 常把名字和前后缀粘在
    一起，如「获得 佩佩」）→ 近似（编辑距离 ≤1，仅 ≥3 字）。**近似必须唯一**：
    两个候选都近似时返回 None，宁可漏一条也不要把名字认错（认错会落到
    另一个 item_id，统计直接错位）。
    """
    if index is None:
        index = _build_name_index()
    raw = str(text or "").strip()
    if not raw or not index:
        return None
    if raw in index:
        return raw, index[raw]

    compact = re.sub(r"\s+", "", raw)
    if compact in index:
        return compact, index[compact]

    # 被包含：取最长的那个候选，避免「小玉」同时命中「涂山小玉」和别的短名
    contained = [name for name in index if len(name) >= 2 and name in compact]
    if contained:
        best = max(contained, key=len)
        return best, index[best]

    if len(compact) >= _FUZZY_MIN_LEN:
        near = [
            name for name in index
            if len(name) >= _FUZZY_MIN_LEN
            and _edit_distance(compact, name, _FUZZY_MAX_DISTANCE) <= _FUZZY_MAX_DISTANCE
        ]
        if len(near) == 1:
            return near[0], index[near[0]]
        if len(near) > 1:
            LOGGER.debug("[蓝色星原OCR] 「%s」近似命中多个候选 %s，放弃该条", raw, near)
    return None


def parse_time_text(text: str, now: Optional[datetime] = None) -> Tuple[str, int]:
    """从一段文本里抽记录时间，返回 ``(规范化文本, 时间戳秒)``。

    只有月日没有年份时按 ``now`` 推断：**晚于当前时间就退到上一年**
    （抽卡记录不会来自未来，跨年时 12-31 在 1 月 1 日看应属于去年）。
    解析不出来返回 ``("", 0)`` —— 时间未知比编一个诚实。
    """
    raw = str(text or "")
    if not raw:
        return "", 0
    reference = now or datetime.now()

    for pattern in _TIME_PATTERNS:
        match = pattern.search(raw)
        if not match:
            continue
        groups = match.groups()
        try:
            if len(groups) == 6 and groups[2]:
                year, month, day, hour, minute, second = groups
            elif len(groups) == 6:
                year, month, day, hour, minute = groups[:5]
                second = "0"
            else:  # 5 组：月-日 时:分[:秒]，年份待推断
                month, day, hour, minute = groups[:4]
                second = groups[4] if len(groups) > 4 and groups[4] else "0"
                year = str(reference.year)
                candidate = _safe_datetime(year, month, day, hour, minute, second)
                if candidate is None:
                    continue
                if candidate > reference:
                    candidate = _safe_datetime(
                        str(int(year) - 1), month, day, hour, minute, second
                    )
                if candidate is None:
                    continue
                return _format_dt(candidate), int(candidate.timestamp())
            candidate = _safe_datetime(year, month, day, hour, minute, second)
            if candidate is None:
                continue
            return _format_dt(candidate), int(candidate.timestamp())
        except (TypeError, ValueError):
            continue
    return "", 0


def _safe_datetime(year, month, day, hour, minute, second) -> Optional[datetime]:
    try:
        return datetime(
            int(year), int(month), int(day),
            int(hour), int(minute), int(second or 0),
        )
    except (TypeError, ValueError):
        return None


def _format_dt(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _box_center_y(item: Dict) -> Optional[int]:
    center = item.get("center")
    if isinstance(center, (list, tuple)) and len(center) >= 2:
        try:
            return int(center[1])
        except (TypeError, ValueError):
            return None
    box = item.get("box")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            return int((int(box[1]) + int(box[3])) / 2)
        except (TypeError, ValueError):
            return None
    return None


def _box_height(item: Dict) -> int:
    box = item.get("box")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            return max(1, int(box[3]) - int(box[1]))
        except (TypeError, ValueError):
            return 0
    return 0


def frame_height_of(results: Sequence[Dict]) -> int:
    """从 OCR 结果反推帧高（取所有框的最大 y）。只用于算行带容差。"""
    bottom = 0
    for item in results or []:
        box = item.get("box")
        if isinstance(box, (list, tuple)) and len(box) == 4:
            try:
                bottom = max(bottom, int(box[3]))
            except (TypeError, ValueError):
                continue
    return bottom


def parse_history_frame(
    results: Sequence[Dict],
    *,
    frame_height: Optional[int] = None,
    offset_y: int = 0,
    now: Optional[datetime] = None,
    name_index: Optional[Dict[str, Tuple[str, str, str]]] = None,
) -> List[HistoryRow]:
    """把一帧 OCR 结果解析成抽卡记录行（按 y 从上到下）。

    参数：
        results: ``_ocr_scan`` / ``ocr_window_content`` 的输出，每项含
            ``text`` / ``center``（屏幕绝对坐标）/ 可选 ``box``。
        frame_height: 帧高，用于算行带容差；缺省从结果里反推。
        offset_y: 截图区域相对窗口的 y 偏移；仅用于把 ``y`` 归一化到窗口
            坐标系（同一次采集内保持稳定即可，不影响解析本身）。
        now: 推断无年份时间时的参考时刻（测试注入用）。
        name_index: 物品名索引，缺省从映射表构建（每次重建有 IO，批量
            调用时由上层传入复用）。

    返回 ``HistoryRow`` 列表；一帧认不出任何产物时返回空列表。

    失败模式：结构异常的 OCR 项（没有 text/center）直接跳过，不抛异常——
    一行坏数据不该让整屏作废。
    """
    index = name_index if name_index is not None else _build_name_index()
    if not results or not index:
        return []

    height = frame_height if frame_height and frame_height > 0 else frame_height_of(results)
    if height <= 0:
        height = 1000  # 反推不出就退回一个保守容差，不因此放弃解析
    band = max(8, int(height * _ROW_BAND_RATIO))

    # 先收集「时间」候选与「物品」候选，再按 y 绑定：
    # 不能边遍历边配对——OCR 返回顺序与版面顺序无关。
    times: List[Tuple[int, str, int]] = []   # (y, 文本, 时间戳)
    items: List[Tuple[int, str, Tuple[str, str, str]]] = []  # (y, 名字, entry)
    for item in results:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        y = _box_center_y(item)
        if y is None:
            continue
        matched = match_item_name(text, index)
        if matched:
            name, entry = matched
            items.append((y - offset_y, name, entry))
            continue
        time_text, stamp = parse_time_text(text, now=now)
        if stamp or time_text:
            times.append((y - offset_y, time_text, stamp))

    if not items:
        return []

    items.sort(key=lambda entry: entry[0])
    rows: List[HistoryRow] = []
    seen = set()
    for y, name, entry in items:
        item_type, item_id, stars = entry
        # 时间绑定：取纵向最近的候选，且必须在 ±band 内；已被别的行用掉的
        # 时间不再复用（同一行只有一个时间，复用说明版面判断错了）。
        best_time = ("", 0)
        best_delta = None
        for time_y, time_text, stamp in times:
            delta = abs(time_y - y)
            if delta > band:
                continue
            if best_delta is None or delta < best_delta:
                best_delta = delta
                best_time = (time_text, stamp)
        key = (name, best_time[0], stars, y)
        if key in seen:
            continue
        seen.add(key)
        rows.append(HistoryRow(
            name=name,
            item_type=item_type,
            item_id=item_id,
            stars=stars,
            time_text=best_time[0],
            gacha_time_raw=best_time[1],
            y=y,
        ))
    return rows


def rows_to_records(
    rows: Iterable[HistoryRow],
    *,
    pool_id: str,
    category: str = "",
) -> List[GachaRecord]:
    """把解析出的行转成 ``GachaRecord``，与抓包链路下游完全同构。

    ``pool_id`` 由上层按「当前选中的卡池标签」给定——记录页一次只显示一个
    卡池，页面上不会逐条标池号。``record_id`` 留空，让
    ``azur_promilia_sync._synthetic_record_id`` 用「池+产物+时间」生成稳定
    合成 ID，重复采集不会翻倍。

    ⚠️ ``player_id`` 恒为空：OCR 读不到账号 ID。上层必须自己给 uid
    （账号配置或用户输入），**不要**指望这里能反推。
    """
    records: List[GachaRecord] = []
    for row in rows:
        records.append(GachaRecord(
            pool_id=str(pool_id or ""),
            item_type=row.item_type,
            item_id=row.item_id,
            gacha_time_raw=int(row.gacha_time_raw or 0),
            record_id="",
            item_num=1,
            category=str(category or ""),
            player_id="",
            raw={
                "source": "ocr",
                "name": row.name,
                "stars": row.stars,
                "time_text": row.time_text,
            },
        ))
    return records


def dedupe_rows(rows: Iterable[HistoryRow]) -> List[HistoryRow]:
    """跨帧去重（按 ``record_key`` 保留首次出现），并按时间升序返回。

    翻页时相邻两屏有重叠，这一步把重叠行吃掉。时间缺失的行（``""``）
    排在最前——它们无法定位先后，放最后会让「最新一抽」判断错位。
    """
    seen = set()
    unique: List[HistoryRow] = []
    for row in rows:
        key = row.record_key()
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    # 空时间（OCR 没读到时刻）落到最早，与 record_order 的「无时间排最前、
    # 展示层反转后垫底」口径一致；有时间的按解析后的时刻排。
    unique.sort(key=lambda item: (parse_record_time(getattr(item, "time_text", "")), item.name))
    return unique


def summarize_frame(rows: Sequence[HistoryRow]) -> Dict[str, object]:
    """一帧解析结果的简报，供日志与 UI 进度展示（不含任何账号信息）。"""
    stars: Dict[str, int] = {}
    missing_time = 0
    for row in rows:
        if row.stars:
            stars[row.stars] = stars.get(row.stars, 0) + 1
        if not row.time_text:
            missing_time += 1
    return {
        "rows": len(rows),
        "stars": stars,
        "missing_time": missing_time,
    }
