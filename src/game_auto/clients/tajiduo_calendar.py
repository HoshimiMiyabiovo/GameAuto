"""塔吉多（异环社区）版本活动日历：抓帖 → 海报 OCR 文本 → 结构化条目。

## 数据链（2026-12-27 实测，全程匿名可读，不需要 token）

1. `GET /bbs/api/searchPost?communityId=2&keyword=活动日历`
   → 官方号（uid=10100006）每版本发一篇「X.Y版本「…」活动日历现已发布！」；
2. `GET /bbs/api/getPostFull?postId=<id>` → `data.post.images[0].url`
   （1920×3323 JPEG 海报，正文只有 3 段引言，**没有任何日期文字**）；
3. 海报 OCR 后的文本行交给本模块 `parse_calendar_lines` 解析。

> 只抓第 1/2 步拿不到日程：正文与 `images` 里没有日期，1.6 版实测返回体
> 1883 字节，全部信息就是标题 + 一张图。日程必须从海报里读。

## 海报结构（1.6「绯愿的终幕曲」1920×3323 实测）

左侧竖栏 4 个板块锚点（x≈80，OCR 可整词命中）：

| 板块 | 卡片是否印日期 | 说明 |
|---|---|---|
| 01 限定棋盘 | **不印** | 横幅标题 + 右侧「S 角色名」徽标，区间只在时间轴上 |
| 02 弧盘研募 | 印 | `终局特刊12.17-01.07`，标题与日期同一行 |
| 03 限时领取 | 印 | `环期赠礼<七日签到>` 标题行、`12.17-01.28` 下一行 |
| 04 活动日历 | 印 | `妮夏开市预演` 标题行、区间下一行 |

**01 的区间不在图上**，按用户口径借同角色「〈角色〉开市预演」（04 板块）的区间：
本版本 4 张限定棋盘卡 ↔ 4 条开市预演一一对应（姬夏↔流形理论、伊洛伊↔生命线、
绘璃↔人偶的悖论、残虹↔惑心谲影）。

## OCR 实测的两个坑（解析里已处理）

1. **同一个角色名在徽标与开市预演里常常错得一样**：v6 实测把「姬夏」两处都读成
   「妮夏」、「绘璃」两处都读成「绘莉」，所以先按名字精确匹配（命中率最高），
   对不上再走相似度兜底；仍对不上就留空标 `unknown`，**不猜、不按卡片顺序硬配**。
2. 日期只印「月.日」，年份靠发帖时间推：比发帖日晚 6 个月以上算次年
   （12-15 发帖 → `12.17` 是本年、`01.07` 是次年）。
"""

from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlencode

LOGGER = logging.getLogger("GameAutomation")

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
OFFICIAL_UID = "10100006"          # 塔吉多异环官方号（活动日历帖的发布者）
CALENDAR_KEYWORD = "活动日历"
COMMUNITY_ID = "2"                 # 异环社区

BOARD_LABELS: Tuple[str, ...] = ("限定棋盘", "弧盘研募", "限时领取", "活动日历")
BORROW_BOARD = "限定棋盘"           # 唯一不印日期的板块
PREVIEW_BOARD = "活动日历"
PREVIEW_SUFFIX = "开市预演"

RAIL_MAX_X = 200                   # 板块锚点钉在左侧竖栏（实测 x≈80）；卡片内同名标签 x>400
ANCHOR_Y_TOL = 25                  # 卡片顶部可能略高于锚点行
PENDING_DATE_MAX_DY = 110          # 日期行挂到上方标题行的最大纵距
BADGE_MAX_DY = 150                 # 「S 角色名」徽标相对卡片标题的最大纵距
BADGE_MAX_DX = 600                 # 徽标在标题右侧同卡内（实测 Δx 380~450）
MERGE_MAX_DY = 60                  # 同区间近似条目的合并纵距（卡片行距实测 ≥110）
FUZZY_MIN_RATIO = 0.6              # 角色名相似度兜底阈值
FUZZY_MIN_MARGIN = 0.2             # 最优与次优的最小差距，否则视为有歧义不采信
YEAR_ROLLOVER_DAYS = 182           # 比发帖日晚半年以上 → 次年

_DATE_RE = re.compile(
    r"(\d{1,2})\s*[./．]\s*(\d{1,2})\s*[-–—~～至]\s*(\d{1,2})\s*[./．]\s*(\d{1,2})"
)
_BADGE_RE = re.compile(r"^(?:S|SR|SSR)\s*([\u4e00-\u9fff]{2,4})$")
_BARE_NAME_RE = re.compile(r"^([\u4e00-\u9fff]{2,4})$")
_CJK_RE = re.compile(r"^[\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9·<>（）()「」·]{1,}$")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class CalendarEntry:
    """海报上的一条活动。"""

    board: str
    title: str
    start: Optional[date] = None
    end: Optional[date] = None
    date_source: str = "unknown"      # printed / borrowed / unknown
    character: str = ""               # 限定棋盘卡的角色名（来自「S 角色名」徽标）
    y: float = 0.0                    # 仅供调试：OCR 纵坐标
    x: float = 0.0                    # 仅供调试：OCR 横坐标（配徽标用）

    @property
    def dated(self) -> bool:
        return self.start is not None and self.end is not None

    def active_on(self, day: date) -> bool:
        return bool(self.dated and self.start <= day <= self.end)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "board": self.board,
            "title": self.title,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "date_source": self.date_source,
            "character": self.character,
        }


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _norm(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _resolve_date(month: int, day: int, base: date) -> Optional[date]:
    """把海报上的「月.日」按发帖时间补上年份；非法月日返回 None。"""
    for year in (base.year, base.year + 1):
        try:
            cand = date(year, month, day)
        except ValueError:
            return None
        if (cand - base).days >= -YEAR_ROLLOVER_DAYS:
            return cand
    return None


def _clean_title(raw: str) -> str:
    return _norm(raw).strip("|-–—、·:：/\\")


def _cjk_count(text: str) -> int:
    return len(_CJK_CHAR_RE.findall(text or ""))


def _is_card_title(text: str) -> bool:
    """卡片标题：至少 2 个汉字，排除板块标签/徽标/拉丁水印/编号残片。

    汉字下限 2 是实测必需：细粒度切块 OCR 会产 `绘0`、`*4+1`、`完0`、`德` 这类
    单汉字+符号残片，放进来会把真标题的日期抢走。
    """
    if not text or any(lbl in text for lbl in BOARD_LABELS):
        return False
    if _BADGE_RE.match(text):
        return False
    if _cjk_count(text) < 2:
        return False
    return bool(_CJK_RE.match(text))


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------

def _normalize_lines(lines: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        (line for line in (lines or []) if isinstance(line, dict) and _norm(line.get("text"))),
        key=lambda line: (float(line.get("y0", 0.0)), float(line.get("x0", 0.0))),
    )


def _board_anchors(ordered: Sequence[Dict[str, Any]]) -> List[Tuple[float, str]]:
    """左侧竖栏的板块锚点（限定棋盘/弧盘研募/限时领取/活动日历），按 y 升序。"""
    anchors: List[Tuple[float, str]] = []
    for line in ordered:
        if float(line.get("x0", 0.0)) >= RAIL_MAX_X:
            continue
        text = _norm(line.get("text"))
        for label in BOARD_LABELS:
            if label in text:
                anchors.append((float(line.get("y0", 0.0)), label))
                break
    anchors.sort()
    return anchors


def _board_of(anchors: Sequence[Tuple[float, str]], y: float) -> Optional[str]:
    found = None
    for ay, label in anchors:
        if ay <= y + ANCHOR_Y_TOL:
            found = label
        else:
            break
    return found


def _split_lines(
    ordered: Sequence[Dict[str, Any]],
    anchors: Sequence[Tuple[float, str]],
    base_date: date,
) -> Tuple[List[CalendarEntry], List[CalendarEntry], List[Tuple[str, float, date, date]]]:
    """按板块把 OCR 行拆成：带日期/待挂日期的条目、限定棋盘卡、只有日期的行。"""
    entries: List[CalendarEntry] = []
    cards: List[CalendarEntry] = []          # 限定棋盘（带位置，后面配徽标）
    pending: List[Tuple[str, float, date, date]] = []   # 只有日期、没有标题的行

    for line in ordered:
        text = _norm(line.get("text"))
        y = float(line.get("y0", 0.0))
        board = _board_of(anchors, y)
        if board is None:
            continue
        m = _DATE_RE.search(text)
        if not m:
            # 左侧竖栏（x<RAIL_MAX_X）只放板块锚点，永远不会是卡片标题；这里必须挡掉
            # 锚点被误读成「限的颈取」这类残片，否则它会被当成一张卡并抢到日期。
            if _is_card_title(text) and float(line.get("x0", 0.0)) >= RAIL_MAX_X:
                # 标题独占一行、日期在下一行（02/03/04 常见），先建条目等挂日期
                card = CalendarEntry(board, text, y=y, x=float(line.get("x0", 0.0)))
                entries.append(card)
                if board == BORROW_BOARD:
                    cards.append(card)
            continue
        start = _resolve_date(int(m.group(1)), int(m.group(2)), base_date)
        end = _resolve_date(int(m.group(3)), int(m.group(4)), base_date)
        if not (start and end):
            LOGGER.debug("[异环日历] 非法日期行忽略: %s", text)
            continue
        title = _clean_title(text[: m.start()] + text[m.end():])
        if _cjk_count(title) >= 2:
            entries.append(CalendarEntry(board, title, start, end, "printed", y=y))
        elif title:
            # 日期行里带着 OCR 残片（实测 `*4+112.17-01.07`）：日期已在别处出现过，整行丢弃
            LOGGER.debug("[异环日历] 日期行残片忽略: %s", text)
        else:
            pending.append((board, y, start, end))
    return entries, cards, pending


def _attach_pending_dates(
    entries: List[CalendarEntry],
    pending: Sequence[Tuple[str, float, date, date]],
) -> None:
    """把只有日期的行挂给同板块上方窗口里**最靠上**的标题条目。

    卡片版式固定为「标题(最上) → 说明小字 → 日期」，取最靠上才能避开说明小字
    （实测按「最近」会挂成「茶点下面藏着什么」「完0」这种副标题/残片）。
    """
    for board, y, start, end in pending:
        cands = [
            e for e in entries
            if e.board == board and not e.dated and 0 <= y - e.y <= PENDING_DATE_MAX_DY
        ]
        if not cands:
            LOGGER.debug("[异环日历] 孤立日期行 %s~%s（%s）无标题，忽略", start, end, board)
            continue
        target = min(cands, key=lambda e: e.y)
        target.start, target.end, target.date_source = start, end, "printed"


def parse_calendar_lines(
    lines: Sequence[Dict[str, Any]],
    base_date: date,
) -> List[CalendarEntry]:
    """把海报 OCR 行（`{text, y0, x0[, score]}`）解析成活动条目。

    - 印了日期的板块：标题与日期同行或日期在下一行（纵距 ≤ PENDING_DATE_MAX_DY）；
    - 限定棋盘：只收卡标题 + 「S 角色名」徽标，日期留空（由 `borrow_ranges` 填）；
    - 其余板块里拿不到日期的行按噪声丢弃（02/03/04 每张卡都印日期）。
    """
    if isinstance(base_date, datetime):
        base_date = base_date.date()

    ordered = _normalize_lines(lines)
    anchors = _board_anchors(ordered)
    entries, cards, pending = _split_lines(ordered, anchors, base_date)
    _attach_pending_dates(entries, pending)

    # 02/03/04 的卡都印日期：剩下没日期的同板块条目是 OCR 噪声/重复识别
    kept = [e for e in entries if e.board == BORROW_BOARD or e.dated]
    if len(kept) != len(entries):
        LOGGER.debug("[异环日历] 丢弃 %d 行无日期条目（非限定棋盘板块）", len(entries) - len(kept))

    _attach_characters(ordered, cards)
    kept = [e for e in kept if e.title]
    return _merge_duplicates(kept)


def _merge_duplicates(entries: List[CalendarEntry]) -> List[CalendarEntry]:
    """同板块、同区间、纵向紧邻的近似条目合并（切块重叠会把同一张卡识别两遍）。

    实测重复形态：`绘莉开市预演` 与 `绘0`（纵距 3px）、`终局特刊12.17-01.07` 与
    `*4+112.17-01.07`（纵距 20px）。保留汉字更多的那个标题。
    """
    out: List[CalendarEntry] = []
    for e in sorted(entries, key=lambda x: x.y):
        dup = None
        for k in out:
            if k.board != e.board or not (k.dated and e.dated):
                continue
            if (k.start, k.end) != (e.start, e.end):
                continue
            if abs(k.y - e.y) > MERGE_MAX_DY:
                continue
            dup = k
            break
        if dup is None:
            out.append(e)
            continue
        if _cjk_count(e.title) > _cjk_count(dup.title):
            dup.title = e.title
        LOGGER.debug("[异环日历] 合并重复条目：「%s」≈「%s」", e.title, dup.title)
    return out


def _attach_characters(lines: Sequence[Dict[str, Any]], cards: List[CalendarEntry]) -> None:
    """把「S 角色名」徽标配到同一张限定棋盘卡上（徽标在卡片标题右下方）。

    细粒度切块时 OCR 经常把 `S ` 前缀丢掉（实测同一张卡一次读成 `S 妮夏`、一次读成
    `妮夏`），因此裸的 2~4 字中文行只要落在「某张卡标题的右下方」（纵距 ≤ BADGE_MAX_DY、
    横距 ≤ BADGE_MAX_DX）就按徽标处理，从条目里摘掉并记到该卡角色名上。
    """
    # 1) 带 S/SR/SSR 前缀的徽标
    for ln in lines:
        badge = _BADGE_RE.match(_norm(ln.get("text")))
        if not badge:
            continue
        y = float(ln.get("y0", 0.0))
        x = float(ln.get("x0", 0.0))
        best, best_key = None, None
        for card in cards:
            dy = y - card.y
            dx = x - card.x
            if not (0 <= dy <= BADGE_MAX_DY and 0 <= dx <= BADGE_MAX_DX):
                continue
            key = (dy, dx)
            if best_key is None or key < best_key:
                best, best_key = card, key
        if best is not None and not best.character:
            best.character = badge.group(1)
            LOGGER.debug("[异环日历] 限定棋盘「%s」配角色 %s", best.title, best.character)

    # 2) 丢了 S 前缀的裸名字：只有当它落在更靠上/靠左的那张卡右下方时才算徽标
    for cand in sorted(cards, key=lambda c: c.y):
        if not _BARE_NAME_RE.match(cand.title) or cand.dated or cand.character:
            continue
        host = None
        host_key = None
        for card in cards:
            if card is cand:
                continue
            dy = cand.y - card.y
            dx = cand.x - card.x
            if not (1 <= dy <= BADGE_MAX_DY and 0 <= dx <= BADGE_MAX_DX):
                continue
            key = (dy, dx)
            if host_key is None or key < host_key:
                host, host_key = card, key
        if host is None or host.character:
            continue
        host.character = cand.title
        LOGGER.debug("[异环日历] 裸名字徽标「%s」归到卡「%s」", cand.title, host.title)
        cand.character = cand.title
        cand.title = ""          # 标记为已并入宿主卡，解析末尾按空标题剔除


def _preview_characters(entries: Sequence[CalendarEntry]) -> List[Tuple[str, CalendarEntry]]:
    """从「〈角色〉开市预演」里取出角色名 → 条目。"""
    out: List[Tuple[str, CalendarEntry]] = []
    for e in entries:
        if e.board != PREVIEW_BOARD or not e.dated:
            continue
        if PREVIEW_SUFFIX not in e.title:
            continue
        name = _clean_title(e.title.replace(PREVIEW_SUFFIX, ""))
        if name:
            out.append((name, e))
    return out


def borrow_ranges(entries: List[CalendarEntry]) -> List[CalendarEntry]:
    """把限定棋盘卡的区间补成同角色「开市预演」的区间（就地修改并返回）。

    匹配顺序：精确同名 → 相似度兜底（≥ FUZZY_MIN_RATIO 且明显优于次优）。
    OCR 会把同一角色名在两处错成一样（实测姬夏→妮夏、绘璃→绘莉），精确匹配
    通常直接命中；兜底只处理两处读法不一致的情况。都对不上就保留空日期并
    标 `unknown` —— 宁可少一条，也不按卡片顺序硬配。
    """
    previews = _preview_characters(entries)
    for card in entries:
        if card.board != BORROW_BOARD or card.dated:
            continue
        if not card.character:
            LOGGER.warning("[异环日历] 限定棋盘「%s」未识别到角色徽标，区间留空", card.title)
            continue
        name = card.character
        exact = [e for n, e in previews if n == name]
        if len(exact) == 1:
            target = exact[0]
        else:
            scored = sorted(((_similar(name, n), n, e) for n, e in previews),
                            key=lambda t: t[0], reverse=True)
            target = None
            if scored:
                best_ratio, best_name, best_entry = scored[0]
                second = scored[1][0] if len(scored) > 1 else 0.0
                if best_ratio >= FUZZY_MIN_RATIO and best_ratio - second >= FUZZY_MIN_MARGIN:
                    LOGGER.info("[异环日历] 角色名相似兜底：「%s」→「%s」(%.2f)",
                                name, best_name, best_ratio)
                    target = best_entry
                else:
                    LOGGER.warning("[异环日历] 限定棋盘「%s」角色「%s」与开市预演对不上"
                                   "（最优 %.2f / 次优 %.2f），区间留空",
                                   card.title, name, best_ratio, second)
        if target is None:
            continue
        card.start, card.end = target.start, target.end
        card.date_source = "borrowed"
    return entries


def build_calendar(lines: Sequence[Dict[str, Any]], base_date: date) -> List[CalendarEntry]:
    """解析 + 借区间，得到可用的活动列表。"""
    return borrow_ranges(parse_calendar_lines(lines, base_date))


def active_on(entries: Iterable[CalendarEntry], day: date) -> List[CalendarEntry]:
    return [e for e in entries if e.active_on(day)]


def format_entries(entries: Sequence[CalendarEntry]) -> List[str]:
    rows = []
    for e in entries:
        span = f"{e.start:%m.%d}~{e.end:%m.%d}" if e.dated else "区间未知"
        mark = "" if e.date_source == "printed" else f"（{e.date_source}）"
        rows.append(f"[{e.board}] {e.title}  {span}{mark}")
    return rows


# ---------------------------------------------------------------------------
# 网络：取最新一篇官方活动日历帖（匿名可读）
# ---------------------------------------------------------------------------

def _anon_headers() -> Dict[str, str]:
    from .tajiduo_sign import APP_VER, UA, _make_ds

    return {
        "Accept": "application/json, text/plain, */*",
        "User-Agent": UA,
        "appversion": APP_VER,
        "platform": "ios",
        "uid": "0",
        "deviceid": "",
        "ds": _make_ds(),
    }


def _get(path: str, query: Optional[Dict[str, str]] = None, timeout: int = 20) -> Any:
    from .tajiduo_sign import API, _is_ok, _send_request

    url = API + path + ("?" + urlencode(query) if query else "")
    _code, body = _send_request(url, "GET", _anon_headers(), None, timeout)
    return body if _is_ok(body) else None


def search_calendar_posts(count: int = 20) -> List[Dict[str, Any]]:
    """按关键词搜活动日历帖，只留官方号，按发帖时间倒序。"""
    body = _get("/bbs/api/searchPost", {
        "communityId": COMMUNITY_ID,
        "keyword": CALENDAR_KEYWORD,
        "page": "1",
        "count": str(count),
    })
    posts = ((body or {}).get("data") or {}).get("posts") or []
    mine = [p for p in posts if str(p.get("uid")) == OFFICIAL_UID]
    mine.sort(key=lambda p: int(p.get("createTime") or 0), reverse=True)
    return mine


def fetch_post_full(post_id: Any) -> Dict[str, Any]:
    body = _get("/bbs/api/getPostFull", {"postId": str(post_id)})
    return ((body or {}).get("data") or {}).get("post") or {}


def latest_calendar_post() -> Optional[Dict[str, Any]]:
    """最新官方活动日历帖：帖号、标题、发帖日期、海报 URL 与尺寸。"""
    posts = search_calendar_posts()
    for p in posts:
        post = fetch_post_full(p.get("postId"))
        images = post.get("images") or []
        if not images:
            continue
        first = images[0] or {}
        create_ms = int(post.get("createTime") or p.get("createTime") or 0)
        base = (datetime.fromtimestamp(create_ms / 1000).date()
                if create_ms else date.today())
        return {
            "post_id": post.get("postId") or p.get("postId"),
            "subject": post.get("subject") or p.get("subject") or "",
            "base_date": base,
            "image_url": first.get("url") or "",
            "image_width": first.get("width"),
            "image_height": first.get("height"),
            "web_url": f"https://webstatic.tajiduo.com/bbs/post-detail/index.html"
                       f"?postId={post.get('postId') or p.get('postId')}",
        }
    return None


def calendar_for_day(entries: Sequence[CalendarEntry], day: date) -> Dict[str, Any]:
    """某天的概览：在跑条目 + 未填区间的条目数（便于上游区分「没活动」和「没解析出来」）。"""
    live = active_on(entries, day)
    return {
        "day": day.isoformat(),
        "active": [e.to_dict() for e in live],
        "active_count": len(live),
        "undated": [e.to_dict() for e in entries if not e.dated],
    }


def download_poster(url: str, dest: Any, timeout: int = 60) -> Dict[str, Any]:
    """下载海报到本机（避免每轮重复取 4.7MB），返回字节数与 sha256。"""
    import hashlib
    from pathlib import Path
    from urllib.request import Request, urlopen

    from .tajiduo_sign import H5_ORIGIN, UA

    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    req = Request(url, headers={"User-Agent": UA, "Referer": H5_ORIGIN + "/"})
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 固定社区域名
        data = resp.read()
    if len(data) < 1024:
        raise RuntimeError(f"海报下载异常（{len(data)} 字节）: {url}")
    tmp = target.with_suffix(target.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(target)
    return {"path": str(target), "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}
