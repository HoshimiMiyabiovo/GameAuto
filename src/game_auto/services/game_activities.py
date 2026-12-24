# -*- coding: utf-8 -*-
"""各游戏官方公告活动时间抓取与缓存（活动提醒页的数据源）。

数据流：
    fetch_all(force) ── 各游戏 fetcher（独立 try，失败不影响其他游戏）
        ├─ 米哈游三款：米游社版区公告列表（翻页）→ getPostFull 正文 → 正则提取时间区间
        ├─ 无限暖暖：官网 /api/news 列表 → SSR 详情页正文 → 正则提取
        ├─ 终末地：鹰角 bulletin 列表 → brief 摘要提取（详情正文不可得，能提多少算多少）
        ├─ 异环：塔吉多社区官方账号流（免登录，正文全文内嵌）→ 正则提取
        └─ 鸣潮：库洛官网 CMS（内容说明/活动开启）→ 文字正则提取，
           文字命不中的长图走 RapidOCR（CPU）兜底（services/announcement_ocr.py）
    → 聚合（只保留截止时间在今天及以后的条目）→ data/cache/game_activities.json

不变量与坑（2026-12-05 实测，别重复踩）：
- 米游社限流极敏感：getPostFull 约 30 连发触发 429，持续高频升级为 1034 风控
  （整 IP 冷却 1~2 小时）。因此请求间隔 ≥0.75s 且带 429 指数退避；三页列表 +
  全量正文的完整抓取约 2~4 分钟，调用方必须放后台线程。
- **风控靠冷却止住、不靠重试（2026-12-24 复盘）**：此前每开一次 GUI 就
  `force=True` 全量抓一轮（早/晚各一次、每轮 60 连发），而
  `_cache_stale_for_auto` 又把 `sources` 里的 risk-controlled/skipped 当成
  "失败需重试"，于是形成「今天风控 → 明天照样全量重抓 → 继续风控」的自持循环
  （12-12~12-24 每天稳定撞两次，首撞都在当天第一轮）。现在四件事：
  ① 风控时把 `miyousho_cooldown_until`（+2h）写进缓存，冷却期内 fetch_all
     即使 force 也直接回缓存、一个请求都不发；
  ② `sources` 里风控/熔断标记不算"脏"，同日有缓存就不重抓（见 bridge mixin）；
  ③ 已抓过正文的帖子按「标题+摘要」指纹短期复用，只有新帖/标题变化才 getPostFull；
  ④ 页数降到 2 页、间隔 1.75s、每 20 条停 45s（更像真人翻页）。
- 米游社 forum_id 是全站共享 ID：原神 28 / 崩铁 53 / 绝区零 58（gids 只是过滤参数）。
  单页上限 20 条，翻页靠响应里的 last_id 游标。
- 公告正文里常见「X版本更新后 ~ 2027/01/12 03:59」写法：起点不是日期，
  提取截止时间时直接抓右侧完整日期，起点留空（start=None）。
- 终末地 bulletin API 的 brief 约 200 字且在句中截断，时间对经常被截掉右半边——
  解析不出的条目直接丢弃，宁缺毋滥（定案口径：数据缺乏可靠依据宁可不做）。
- 鸣潮/绝区零大量公告正文是长图，文字提取天然拿不到；OCR 兜底是后续独立
  增量（详见 docs/changelog 2026-12-05），本模块不掺图片逻辑。
- 异环公告主阵地是塔吉多社区而不是官网：官网 gameevent 频道只有线下/
  周边活动且条目极少（2026-12-05 实测仅 4 条），游戏内活动
  （卡池/环线/研募）都发在官方账号流里。塔吉多 API 与米游社同构但接口
  族不同，详见 fetch_nte 注释。
- 鸣潮 CMS（库洛 CDN）免登录无风控：「X.X版本内容说明」正文是整版本
  活动时间表（实测 7~17 个时间对，主要数据源）；「全平台活动开启」
  正文只有一张长图 → RapidOCR（CPU）兜底，详见 fetch_wuwa 注释。
"""

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import httpx

from ..settings.paths import GAME_ACTIVITIES_CACHE
from .announcement_ocr import ocr_image_text
from .file_ownership import ensure_owner_full_control

logger = logging.getLogger("GameAutomation.GameActivities")

# 缓存新鲜窗口：6 小时内直接用缓存，不重复抓（活动数据一天变一次足够）
CACHE_FRESH_HOURS = 6
# 米游社正文请求间隔（秒）：0.22s 在 30+ 连发后触发 429；0.75s 仍会在
# "每天两轮全量抓取"的节奏下被 IP 级 1034 盯上（2026-12-24 复盘），
# 放缓到 1.5~2s 区间取 1.75
MIYOUSHO_REQUEST_GAP = 1.75
# 米游社公告区翻页页数：2 页 × 20 条 = 40 条，覆盖当前版本活动帖；
# 3 页时每轮 60 条正文让连发量翻倍，是 1034 的放大器（2026-12-24 降到 2 页）
MIYOUSHO_MAX_PAGES = 2
# 连发节流：每抓 N 条正文就停 M 秒，打断"一分钟内数十次详情请求"的机器节奏
MIYOUSHO_BURST_SIZE = 20
MIYOUSHO_BURST_PAUSE = 45.0
# 1034 风控后整 IP 冷却时长（小时）：米游社实测 1~2 小时，取上限
# 以免下一轮正好撞在恢复边缘、把冷却重新续上
MIYOUSHO_RISK_COOLDOWN_HOURS = 2.0
# 已抓过正文的帖子复用期（天）：标题+摘要没变就不重复请求正文。
# 活动条目由 fetch_all 的"合并旧缓存、只增不减"保留，所以复用不会丢数据；
# 3 天覆盖公告改期的常见窗口，又不至于让时间表更新漏太久
MIYOUSHO_POST_REVISIT_DAYS = 3
# 缓存文档里的字段名（QML 不读，只有本模块与 bridge mixin 用）
COOLDOWN_UNTIL_KEY = "miyousho_cooldown_until"
COOLDOWN_REASON_KEY = "miyousho_cooldown_reason"
POST_INDEX_KEY = "miyousho_posts"

_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Referer": "https://www.miyoushe.com/",
}

# 米哈游三款：gid（米游社游戏 ID）与公告版区 forum_id（全站共享 ID）
MIYOUSHO_GAMES = [
    ("原神", 2, 28),
    ("崩坏：星穹铁道", 6, 53),
    ("绝区零", 8, 58),
]

# 米游社风控码：HTTP 200 + 业务 retcode=1034（2026-12-05 实测）。IP 级冷却
# 1~2 小时，重试无效且继续打请求会加深风控——检测到必须立即熔断该游戏。
MIYOUSHO_RISK_RETCODE = 1034


class MiyoushoRiskControl(RuntimeError):
    """米游社风控（retcode=1034）：应当立即放弃本次抓取剩余请求。"""


_CACHED_CLIENT: Optional[httpx.Client] = None
_CLIENT_LOCK = threading.Lock()

# 本轮米游社帖指纹索引（{游戏名: {post_id: {"digest", "title", "checked"}}}）。
# 由 _fetch_all_unlocked 在持 _FETCH_LOCK 时装载与回收，fetch_miyousho_game
# 只在锁内读写它——保持"函数签名不变"，套件里按 5 个位置参数打桩仍然有效。
_ROUND_POST_INDEX: Dict[str, Dict[str, Dict[str, Any]]] = {}


def _iso(dt: datetime) -> str:
    """缓存文档里所有时刻的统一写法。"""
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _parse_iso(text: Any) -> Optional[datetime]:
    """解析缓存里的 ISO 时刻；缺字段/坏值返回 None（视作"没有限制"）。"""
    try:
        return datetime.strptime(str(text or ""), "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None


def miyousho_in_cooldown(doc: Optional[Dict[str, Any]],
                        now: Optional[datetime] = None) -> bool:
    """缓存文档是否处于米游社风控冷却期（冷却期内一个请求都不发）。

    公开给 `ui/bridge_views/activities.py` 用：自动刷新判定必须把"已知风控"
    和"真失败"分开——风控是 IP 级持久状态，拿它当重试理由就是自持循环
    （2026-12-24 复盘）。
    """
    if not doc:
        return False
    until = _parse_iso(doc.get(COOLDOWN_UNTIL_KEY))
    if until is None:
        return False
    return (now or datetime.now()) < until

def _get_client() -> httpx.Client:
    """进程内共享一个 httpx.Client（连接池复用，带重定向跟随）。"""
    global _CACHED_CLIENT
    with _CLIENT_LOCK:
        if _CACHED_CLIENT is None:
            _CACHED_CLIENT = httpx.Client(
                headers=_HTTP_HEADERS, timeout=20.0, follow_redirects=True
            )
        return _CACHED_CLIENT


# ── 时间解析 ─────────────────────────────────────────────────────

# 「2026/11/11 12:00 - 2026/12/22 15:00」「2026年11月11日 - 2026.12.22 15:00」等；
# 起点时间允许带秒（异环官方帖实测写法「2026/11/27 5:00:00 - 2026/12/11 4:59」）
_PAIR_SLASH = re.compile(
    r"(\d{4})[/.\-年](\d{1,2})[/.\-月](\d{1,2})日?\s*"
    r"(?:(\d{1,2}):(\d{2})(?::\d{2})?)?\s*[^0-9]{1,6}[-~～至到]\s*"
    r"(\d{4})[/.\-年](\d{1,2})[/.\-月](\d{1,2})日?\s*(\d{1,2}):(\d{2})"
)
# 「12月5日 10:00 - 12月25日 23:59」（不带年份，跨年按候选年推断；起点允许带秒）
_PAIR_CN = re.compile(
    r"(\d{1,2})月(\d{1,2})日\s*(?:(\d{1,2}):(\d{2})(?::\d{2})?)?\s*[^0-9]{0,4}[-~～至到]\s*"
    r"(\d{1,2})月(\d{1,2})日\s*(\d{1,2}):(\d{2})"
)
# 「11月12日～12月21日」（无年份无时刻，鸣潮全平台活动长图 OCR 实测写法）：
# 起止都只到日粒度，截止按活动惯例取 23:59；终点「日」后禁止数字/「时」防吃下一字段
_PAIR_CN_LOOSE = re.compile(
    r"(\d{1,2})月(\d{1,2})日\s*[-~～至到]\s*(\d{1,2})月(\d{1,2})日(?![\d时])"
)
# 「3.4版本更新后 ~ 2027/01/12 03:59」：起点是版本描述（可含版本号数字），只取右侧截止
_PAIR_OPEN_END = re.compile(
    r".{0,15}版本更新[后後]\s*[^0-9]{0,4}[-~～至到]\s*"
    r"(\d{4})[/\.\-年](\d{1,2})[/\.\-月](\d{1,2})日?\s*(\d{1,2}):(\d{2})"
)


def _parse_time_pairs(text: str, today: datetime) -> List[Dict[str, Any]]:
    """从纯文本提取时间区间。

    返回 [{"start": datetime|None, "end": datetime, "raw": str, "pos": int}]。
    区间跨度超过 400 天视为误匹配丢弃（公告不会有活动开一整年多）。
    """
    out: List[Dict[str, Any]] = []

    for m in _PAIR_SLASH.finditer(text):
        try:
            end = datetime(int(m.group(6)), int(m.group(7)), int(m.group(8)),
                           int(m.group(9)), int(m.group(10)))
            start = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                             int(m.group(4)) if m.group(4) else 0)
        except ValueError:
            continue
        if (end - start).total_seconds() < 400 * 86400:
            out.append({"start": start, "end": end, "raw": m.group(0), "pos": m.start()})

    for m in _PAIR_CN.finditer(text):
        try:
            m1, d1, m2, d2 = int(m.group(1)), int(m.group(2)), int(m.group(5)), int(m.group(6))
        except ValueError:
            continue
        cand = []
        for y in (today.year - 1, today.year, today.year + 1):
            try:
                e = datetime(y, m2, d2, int(m.group(7)), int(m.group(8)))
                s = datetime(y, m1, d1,
                             int(m.group(3)) if m.group(3) else 0,
                             int(m.group(4)) if m.group(4) else 0)
            except ValueError:
                continue
            if e >= today and (e - s).total_seconds() < 200 * 86400:
                cand.append((s, e))
        if cand:
            # 取起点最接近今天的候选组合（避免去年同月日误挂到今年）
            s, e = min(cand, key=lambda p: abs((p[0] - today).days))
            # 无依据的「同月日跳年」丢弃：无年份文本只在当年或跨年形态
            # 有效，推到明年同月日（如 OCR 把 21 误读成 2）必是噪声
            if e.year > today.year and s.year == e.year:
                continue
            out.append({"start": s, "end": e, "raw": m.group(0), "pos": m.start()})

    for m in _PAIR_OPEN_END.finditer(text):
        try:
            end = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                           int(m.group(4)), int(m.group(5)))
        except ValueError:
            continue
        if end >= today:
            out.append({"start": None, "end": end, "raw": m.group(0), "pos": m.start()})

    for m in _PAIR_CN_LOOSE.finditer(text):
        try:
            m1, d1, m2, d2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        except ValueError:
            continue
        cand = []
        for y in (today.year - 1, today.year, today.year + 1):
            try:
                cand.append(datetime(y, m2, d2, 23, 59))
            except ValueError:
                continue
        cand = [e for e in cand if e >= today]
        if not cand:
            continue
        e = min(cand)  # 最近的未来候选年
        try:
            s = datetime(e.year, m1, d1)
            if s > e:  # 跨年区间（如 12月30日~1月5日）起点在前一年
                s = s.replace(year=e.year - 1)
        except ValueError:
            continue
        # 同月日跳年丢弃：与 _PAIR_CN 同规则，防 OCR 误读（21→2）推到明年
        if e.year > today.year and s.year == e.year:
            continue
        if (e - s).total_seconds() < 200 * 86400:
            out.append({"start": s, "end": e, "raw": m.group(0), "pos": m.start()})

    return out


def _strip_html(s: str) -> str:
    """米游社/暖暖公告富文本转纯文本（<br> 保留为换行便于阅读）。"""
    s = re.sub(r"<br\s*/?>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"&nbsp;?", " ", s)
    s = re.sub(r"&[a-z]+;", " ", s)
    return s


def _extract_future(text: str, today: datetime) -> List[Dict[str, Any]]:
    """提取截止在今天及以后的时间区间，去重并附上下文（供人工核对活动名）。"""
    seen: Dict[str, Dict[str, Any]] = {}
    for item in _parse_time_pairs(text, today):
        seen.setdefault(item["raw"], item)
    out = []
    for item in seen.values():
        if item["end"] >= today:
            sp = max(0, item["pos"] - 70)
            ctx = re.sub(r"\s+", " ", text[sp:item["pos"] + len(item["raw"]) + 10])
            out.append({
                "start": item["start"].strftime("%Y-%m-%d %H:%M") if item["start"] else "",
                "end": item["end"].strftime("%Y-%m-%d %H:%M"),
                "context": ctx[:130],
            })
    return out


# ── 米哈游三款（米游社公告） ─────────────────────────────────────

def _http_get_retry(client: httpx.Client, url: str, params: Optional[dict] = None,
                    max_retry: int = 3, headers: Optional[dict] = None) -> httpx.Response:
    """带 429 退避重试的 GET：等待 15s→30s→60s。其余状态码直接 raise_for_status。"""
    wait = 15.0
    for attempt in range(max_retry + 1):
        resp = client.get(url, params=params, headers=headers)
        if resp.status_code == 429:
            if attempt == max_retry:
                raise RuntimeError(f"429 限流，重试 {max_retry} 次仍失败")
            logger.warning("[Activities] 429 限流，等待 %.0fs 后重试", wait)
            time.sleep(wait)
            wait *= 2
            continue
        resp.raise_for_status()
        return resp
    raise RuntimeError("unreachable")  # 循环内必然 return/raise，防御分支


def _miyoushe_list_page(client: httpx.Client, gid: int, forum_id: int,
                        last_id: Optional[str]) -> tuple:
    """米游社版区帖子列表一页；返回 (posts, last_id)。"""
    params = {"forum_id": forum_id, "gids": gid, "sort_type": 1,
              "is_good": "false", "page_size": 20}
    if last_id:
        params["last_id"] = last_id
    rd = (_http_get_retry(client, "https://bbs-api.miyoushe.com/post/wapi/getForumPostList",
                          params).json().get("data") or {})
    return (rd.get("posts") or rd.get("list") or []), rd.get("last_id")


def _post_digest(p: Dict[str, Any]) -> str:
    """列表项的内容指纹：标题 + 摘要前 120 字。

    列表接口自带摘要，不需要正文就能判断"这帖变没变"——只有新帖或标题/摘要
    变化才值得再拉一次 getPostFull（2026-12-24 降请求量的主要手段）。
    """
    title = str(p.get("title") or p.get("subject") or "").strip()
    digest = str(p.get("content") or p.get("pre") or "")[:120]
    return f"{title}\u0001{digest}"


def _post_reusable(prev: Optional[Dict[str, Any]], digest: str, today: datetime) -> bool:
    """上一轮抓过的同一帖是否还能复用（指纹没变且在复用期内）。"""
    if not prev or not digest:
        return False
    if str(prev.get("digest") or "") != digest:
        return False
    checked = _parse_iso(prev.get("checked"))
    if checked is None:
        return False
    return (today - checked) < timedelta(days=MIYOUSHO_POST_REVISIT_DAYS)


def fetch_miyousho_game(client: httpx.Client, name: str, gid: int, forum_id: int,
                        today: datetime) -> List[Dict[str, Any]]:
    """一款米哈游游戏：公告区翻 2 页 + 增量抓正文提取时间区间。

    增量口径（2026-12-24）：帖子指纹（标题+摘要）在 MIYOUSHO_POST_REVISIT_DAYS
    内没变就不重复请求正文——活动条目由 fetch_all 的"合并旧缓存、只增不减"
    保留，所以复用不丢数据，却能把每轮几十次正文请求压到只剩新帖/改过的帖。
    指纹索引经模块级 `_ROUND_POST_INDEX` 与 fetch_all 交换，函数签名保持不变
    （套件里按 5 个位置参数打桩仍然有效）。

    节流：正文间隔 MIYOUSHO_REQUEST_GAP，每 MIYOUSHO_BURST_SIZE 条停
    MIYOUSHO_BURST_PAUSE 秒。必须放后台线程调用。
    """
    posts: Dict[str, Dict[str, Any]] = {}
    last_id = None
    for _ in range(MIYOUSHO_MAX_PAGES):
        items, last_id = _miyoushe_list_page(client, gid, forum_id, last_id)
        for it in items:
            p = it.get("post") or {}
            if p.get("post_id"):
                posts[str(p["post_id"])] = p
        if not last_id or not items:
            break
        time.sleep(0.5)

    prev_index = _ROUND_POST_INDEX.get(name) or {}
    new_index: Dict[str, Dict[str, Any]] = {}
    rows: List[Dict[str, Any]] = []
    fetched = 0
    for pid, p in posts.items():
        title = str(p.get("title") or p.get("subject") or "").strip()
        digest = _post_digest(p)
        prev = prev_index.get(pid) or {}
        if _post_reusable(prev, digest, today):
            # 指纹没变：复用上一轮的正文结论（条目仍在缓存里），跳过请求
            new_index[pid] = prev
            continue
        try:
            rr = _http_get_retry(client, f"https://bbs-api.miyoushe.com/post/wapi/getPostFull?post_id={pid}")
            payload = rr.json()
            # 风控（1034）是 HTTP 200 + 业务码的形态：不熔断的话会把剩余帖子
            # 全部烧在无效请求上，并进一步加深风控（2026-12-05 实测教训）
            if int(payload.get("retcode") or 0) == MIYOUSHO_RISK_RETCODE:
                raise MiyoushoRiskControl(
                    "米游社风控(1034)，IP 冷却约 1~2 小时，本次放弃该游戏剩余帖子")
            body = ((payload.get("data") or {}).get("post") or {}).get("post", {}).get("content") or ""
        except MiyoushoRiskControl:
            raise
        except Exception as exc:
            # 单帖失败只丢这一帖（常见：正文被删/临时网络抖动），不影响其余帖子；
            # 不写指纹，下一轮会重试（别把"没抓到"记成"已抓过"）
            logger.debug("[Activities] 米游社帖 %s 正文获取失败: %s", pid, exc)
            if prev:
                new_index[pid] = prev
            continue
        new_index[pid] = {"digest": digest, "title": title, "checked": _iso(today)}
        fetched += 1
        txt = _strip_html(body)
        for iv in _extract_future(txt, today):
            rows.append({
                "game": name,
                "title": title,
                "source": "miyoushe",
                "url": f"https://www.miyoushe.com/sr/article/{pid}" if gid == 6 else
                       f"https://www.miyoushe.com/zzz/article/{pid}" if gid == 8 else
                       f"https://www.miyoushe.com/ys/article/{pid}",
                **iv,
            })
        time.sleep(MIYOUSHO_REQUEST_GAP)
        if fetched % MIYOUSHO_BURST_SIZE == 0:
            logger.info("[Activities] 米游社 %s 已抓 %d 条正文，停 %.0fs 避开连发风控",
                        name, fetched, MIYOUSHO_BURST_PAUSE)
            time.sleep(MIYOUSHO_BURST_PAUSE)
    _ROUND_POST_INDEX[name] = new_index
    return rows


# ── 无限暖暖（叠纸官网，SSR 详情页） ─────────────────────────────

def fetch_nikki(client: httpx.Client, today: datetime) -> List[Dict[str, Any]]:
    """无限暖暖：官网新闻列表（固定返回最新 5 条）+ SSR 详情页正文提取。

    /api/news 的 pageSize 参数被服务端忽略且翻页重复返回同页，近期公告
    超出 5 条时靠列表本身的新鲜度保证（活动提醒不需要历史公告）。
    """
    r = client.get("https://infinitynikki.nuanpaper.com/api/news",
                   params={"page": 1, "pageSize": 30}).json()
    items = (r.get("data") or {}).get("allNews") or []
    rows: List[Dict[str, Any]] = []
    for it in items:
        nid = it.get("id")
        title = str(it.get("title") or "").strip()
        pt = str(it.get("publish_time") or "")[:10]
        # 只抓 45 天内的公告：更早的版本活动必然已结束
        try:
            if datetime.strptime(pt, "%Y-%m-%d") < today - timedelta(days=45):
                continue
        except ValueError:
            continue
        try:
            html = client.get(f"https://infinitynikki.nuanpaper.com/news/{nid}").text
        except Exception as exc:
            logger.debug("[Activities] 暖暖详情 %s 抓取失败: %s", nid, exc)
            continue
        t = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.S)
        t = re.sub(r"<style[^>]*>.*?</style>", " ", t, flags=re.S)
        t = re.sub(r"<[^>]+>", " ", t)
        t = re.sub(r"\s+", " ", t)
        for iv in _extract_future(t, today):
            rows.append({
                "game": "无限暖暖",
                "title": title,
                "source": "nikki_official",
                "url": f"https://infinitynikki.nuanpaper.com/news/{nid}",
                **iv,
            })
    return rows


# ── 终末地（鹰角官网公告） ───────────────────────────────────────

def fetch_endfield(client: httpx.Client, today: datetime) -> List[Dict[str, Any]]:
    """终末地：bulletin 列表 brief 摘要提取。

    鹰角官网详情页是 SPA（bulletin API 无正文字段），brief 约 200 字且句中
    截断——时间对被截掉右半边时该条丢弃，宁缺毋滥。
    """
    rows: List[Dict[str, Any]] = []
    for page in (1, 2):
        r = client.get("https://web-news.hypergryph.com/api/bulletin",
                       params={"lang": "zh-cn", "code": "endfield_web",
                               "page": page, "pageSize": 20}).json()
        items = (r.get("data") or {}).get("list") or []
        for it in items:
            title = str(it.get("title") or "").strip()
            cid = it.get("cid")
            dt = it.get("displayTime") or 0
            try:
                pub = datetime.fromtimestamp(int(dt))
            except (TypeError, ValueError, OSError):
                continue
            if pub < today - timedelta(days=45):
                continue
            brief = str(it.get("brief") or "")
            for iv in _extract_future(brief, today):
                rows.append({
                    "game": "终末地",
                    "title": title,
                    "source": "endfield_official",
                    "url": f"https://endfield.hypergryph.com/news/detail/{cid}",
                    **iv,
                })
    return rows


# ── 异环（塔吉多社区官方账号流） ─────────────────────────────────

TAJIDUO_API = "https://bbs-api.tajiduo.com"
# 官方账号「异环」（全站唯一官方发帖号，2026-12-05 从推荐流反查确认）
TAJIDUO_OFFICIAL_UID = "10100006"
# 翻页页数：6 页 × 20 帖 ≈ 120 帖，覆盖约一个半版本周期（45 天过滤后有效约 70 帖）
TAJIDUO_MAX_PAGES = 6
TAJIDUO_REQUEST_GAP = 0.35


def fetch_nte(client: httpx.Client, today: datetime) -> List[Dict[str, Any]]:
    """异环：塔吉多官方账号「异环」的帖子流，免登录、正文全文内嵌。

    接口要点（2026-12-05 实测）：
    - GET /bbs/api/getUserPostList?uid=<官方uid>&count=20，无需登录头；
    - page 参数无效（恒返回首页），翻页游标是响应里的 version 字段，
      回传 ?version=<上次响应的 version> 取下一页，hasMore=false 停止
      （lastId 是「从该帖起」的含头起始定位，不适合做游标）；
    - 帖子无 title 字段，标题取正文第一个非空行（[图片] 占位行跳过）；
    - 正文是纯文本（[图片] 占位长图）：文字型公告的时间区间可直接提取，
      纯长图公告拿不到（与绝区零/鸣潮同形态，OCR 兜底是后续独立增量）。
    """
    posts: Dict[Any, Dict[str, Any]] = {}
    version: Optional[str] = None
    for _ in range(TAJIDUO_MAX_PAGES):
        params: Dict[str, str] = {"uid": TAJIDUO_OFFICIAL_UID, "count": "20"}
        if version:
            params["version"] = version
        payload = _http_get_retry(
            client, f"{TAJIDUO_API}/bbs/api/getUserPostList", params).json()
        data = payload.get("data") or {}
        batch = data.get("posts") or []
        for item in batch:
            p = item.get("post") or item
            if p.get("postId") is not None:
                posts[p["postId"]] = p
        version = data.get("version")
        if not data.get("hasMore") or not version or not batch:
            break
        time.sleep(TAJIDUO_REQUEST_GAP)

    rows: List[Dict[str, Any]] = []
    for p in posts.values():
        content = str(p.get("content") or "")
        ct = p.get("createTime") or 0
        try:
            pub = datetime.fromtimestamp(int(ct) / 1000)
        except (TypeError, ValueError, OSError, OverflowError):
            continue
        # 只看 45 天内的帖子：更早的版本活动必然已结束
        if pub < today - timedelta(days=45):
            continue
        title = next(
            (ln.strip() for ln in content.splitlines()
             if ln.strip() and ln.strip() != "[图片]"),
            "",
        )[:60]
        txt = content.replace("[图片]", " ")
        for iv in _extract_future(txt, today):
            rows.append({
                "game": "异环",
                "title": title,
                "source": "tajiduo_official",
                # 塔吉多帖子只有 App 端，无 Web 分享页（2026-12-05 实测
                # webstatic/www 下的候选路径均 404），来源页给社区首页
                "url": "https://www.tajiduo.com/",
                **iv,
            })
    return rows


# ── 鸣潮（库洛官网 CMS + 长图 OCR 兜底） ─────────────────────────

WUWA_CMS_BASE = (
    "https://media-cdn-mingchao.kurogame.com/akiwebsite/website2.0/json/G152/zh/"
)
WUWA_REFERER = "https://mc.kurogames.com/"
WUWA_DETAIL_URL = "https://mc.kurogames.com/main/news/detail/{}"
# 45 天窗口内公告/活动类文章通常 3 篇（内容说明/维护预告/全平台活动开启），
# 上限 6 留裕量（临时说明类公告可能多几篇）
WUWA_MAX_ARTICLES = 6
# OCR 成本 ~10~15s/图（CPU），只对文字命不中的文章做，全局封顶防爆
WUWA_MAX_OCR_IMAGES = 4


def fetch_wuwa(client: httpx.Client, today: datetime) -> List[Dict[str, Any]]:
    """鸣潮：库洛官网 CMS（ArticleMenu.json → article/<id>.json），免登录无风控。

    结构与坑（2026-12-05 实测）：
    - menu 199 条无序，必须按 createTime 降序自排；menu 自带的
      articleContent 是空壳（~20 字符），正文必须逐篇拉 article/<id>.json；
    - type=51 是 PV/资讯（无活动时间）直接跳过，52=公告（内容说明/
      维护预告），53=活动（全平台活动开启）；
    - 「X.X版本内容说明」正文是整版本活动时间表（实测 7~17 个时间对，
      写法「✦活动时间：3.8版本更新后 ~ 2026年12月21日11:59」）——主要数据源；
    - type=53 全平台活动正文只有一张长图（各平台时间/规则全在图里）：
      文字命不中时走 RapidOCR（CPU）兜底，识别「11月12日～12月21日」
      这类无年份无时刻写法（截止按惯例取 23:59，见 _PAIR_CN_LOOSE）；
    - 图片/JSON 都是 media-cdn 直链免登录，请求带库洛官网 Referer。
    """
    menu = _http_get_retry(client, WUWA_CMS_BASE + "ArticleMenu.json",
                           headers={"Referer": WUWA_REFERER}).json()
    items = sorted(
        menu or [],
        key=lambda a: (str(a.get("createTime") or ""), int(a.get("articleId") or 0)),
        reverse=True,
    )
    rows: List[Dict[str, Any]] = []
    ocr_budget = WUWA_MAX_OCR_IMAGES
    checked = 0
    for it in items:
        try:
            ct = datetime.strptime(str(it.get("createTime"))[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if ct < today - timedelta(days=45):
            break  # 已按时间降序，后面更老
        try:
            atype = int(it.get("articleType") or 0)
        except (TypeError, ValueError):
            continue
        if atype not in (52, 53):
            continue
        checked += 1
        if checked > WUWA_MAX_ARTICLES:
            break
        aid = it.get("articleId")
        title = str(it.get("articleTitle") or "").strip()
        try:
            d = _http_get_retry(client, f"{WUWA_CMS_BASE}article/{aid}.json",
                                headers={"Referer": WUWA_REFERER}).json()
        except Exception as exc:  # noqa: BLE001 - 单篇失败不影响其余
            logger.debug("[Activities] 鸣潮文章 %s 拉取失败: %s", aid, exc)
            continue
        content = str(d.get("articleContent") or "")
        hits = _extract_future(_strip_html(content), today)
        for iv in hits:
            rows.append({
                "game": "鸣潮",
                "title": title,
                "source": "wuwa_cms",
                "url": WUWA_DETAIL_URL.format(aid),
                **iv,
            })
        time.sleep(0.3)
        if hits or ocr_budget <= 0:
            continue
        # 文字命不中 → 长图 OCR 兜底（图片 media-cdn 直链免登录）
        for img_url in re.findall(r'<img[^>]+src="(https?://[^"]+)"', content)[:2]:
            if ocr_budget <= 0:
                break
            ocr_budget -= 1
            try:
                data = _http_get_retry(client, img_url,
                                       headers={"Referer": WUWA_REFERER}).content
            except Exception as exc:  # noqa: BLE001
                logger.debug("[Activities] 鸣潮图 %s 下载失败: %s", img_url, exc)
                continue
            ocr_text = ocr_image_text(data)
            if not ocr_text:
                continue
            for iv in _extract_future(ocr_text, today):
                rows.append({
                    "game": "鸣潮",
                    "title": title,
                    "source": "wuwa_cms_ocr",
                    "url": WUWA_DETAIL_URL.format(aid),
                    **iv,
                })
            time.sleep(0.3)
    return rows


# ── 聚合与缓存 ───────────────────────────────────────────────────

def _fetch_all_unlocked(force: bool, today: datetime) -> Dict[str, Any]:
    """fetch_all 的实际实现（调用方持模块锁）。返回缓存文档结构。

    `force` 只跳过"新鲜窗口"这一层，跳不过风控冷却：1034 是 IP 级持久状态，
    冷却期内发请求既拿不到数据、又把冷却续上（2026-12-24 复盘）。
    """
    if not force:
        cached = load_cache()
        if cached and _cache_is_fresh(cached, today):
            return cached

    cached_doc = load_cache()
    if miyousho_in_cooldown(cached_doc, today):
        logger.info("[Activities] 米游社风控冷却中（至 %s），本轮不发请求，直接回缓存",
                    (cached_doc or {}).get(COOLDOWN_UNTIL_KEY))
        return cached_doc

    global _ROUND_POST_INDEX
    _ROUND_POST_INDEX = {
        k: dict(v) for k, v in ((cached_doc or {}).get(POST_INDEX_KEY) or {}).items()
        if isinstance(v, dict)
    }

    client = _get_client()
    activities: List[Dict[str, Any]] = []
    sources: Dict[str, str] = {}
    # 风控按 IP 生效：任一米哈游游戏触发 1034 后，其余米哈游游戏直接跳过
    # （列表接口虽未封，正文接口必触发，再打只会加深冷却）
    miyousho_risk = False
    cooldown_until: Optional[datetime] = None

    tasks = (
        (lambda: fetch_miyousho_game(client, "原神", 2, 28, today), "原神"),
        (lambda: fetch_miyousho_game(client, "崩坏：星穹铁道", 6, 53, today), "崩坏：星穹铁道"),
        (lambda: fetch_miyousho_game(client, "绝区零", 8, 58, today), "绝区零"),
        (lambda: fetch_nikki(client, today), "无限暖暖"),
        (lambda: fetch_endfield(client, today), "终末地"),
        (lambda: fetch_nte(client, today), "异环"),
        (lambda: fetch_wuwa(client, today), "鸣潮"),
    )
    for fn, label in tasks:
        if miyousho_risk and label in ("原神", "崩坏：星穹铁道", "绝区零"):
            sources[label] = "skipped: 米游社风控熔断（同 IP）"
            logger.warning("[Activities] %s 因米游社风控跳过", label)
            continue
        try:
            rows = fn()
            activities.extend(rows)
            sources[label] = "ok"
            logger.info("[Activities] %s 抓取成功：%d 条活动", label, len(rows))
        except MiyoushoRiskControl as exc:
            # 风控熔断：记下冷却终点写进缓存，冷却期内连 force 刷新也不再发请求
            miyousho_risk = True
            cooldown_until = today + timedelta(hours=MIYOUSHO_RISK_COOLDOWN_HOURS)
            sources[label] = f"risk-controlled: {exc}"
            logger.warning("[Activities] %s 触发米游社风控熔断（冷却至 %s）: %s",
                           label, _iso(cooldown_until), exc)
            time.sleep(0.5)
            continue
        except Exception as exc:
            # 单游戏失败不拖垮整体：缓存里记失败原因，页面可见
            sources[label] = f"failed: {exc}"
            logger.warning("[Activities] %s 抓取失败: %s", label, exc)
        time.sleep(0.5)

    # 按截止时间升序（最紧急排最前），起点为空的排同截止时间最后。
    # 合并旧缓存：风控/失败轮的残缺结果不覆盖上一轮的好数据（只增不减），
    # 再按当前时间滤掉已过期条目。
    old_acts = (load_cache() or {}).get("activities") or []
    merged: Dict[tuple, Dict[str, Any]] = {}
    for a in old_acts + activities:
        merged[(a.get("game"), a.get("title"), a.get("end"))] = a
    now = datetime.now()

    def _still_valid(a: Dict[str, Any]) -> bool:
        try:
            return datetime.strptime(a["end"], "%Y-%m-%d %H:%M") >= now
        except (KeyError, TypeError, ValueError):
            return False

    activities = [a for a in merged.values() if _still_valid(a)]
    activities.sort(key=lambda a: (a["end"], a["start"] or "9999"))
    doc: Dict[str, Any] = {
        "fetched_at": _iso(today),
        "sources": sources,
        "activities": activities,
    }
    # 帖指纹索引：只保留本轮列表里出现过的帖，避免缓存文档无限增长
    index = {k: v for k, v in _ROUND_POST_INDEX.items() if v}
    if index:
        doc[POST_INDEX_KEY] = index
    # 风控轮写冷却终点；没风控就不带该字段（自然清掉上一轮的冷却）
    if miyousho_risk and cooldown_until is not None:
        doc[COOLDOWN_UNTIL_KEY] = _iso(cooldown_until)
        doc[COOLDOWN_REASON_KEY] = "米游社 1034 风控（IP 级冷却），期内不发请求"
    try:
        GAME_ACTIVITIES_CACHE.parent.mkdir(parents=True, exist_ok=True)
        GAME_ACTIVITIES_CACHE.write_text(
            json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        ensure_owner_full_control(GAME_ACTIVITIES_CACHE)
    except OSError as exc:
        logger.warning("[Activities] 活动缓存写入失败: %s", exc)
    return doc


_FETCH_LOCK = threading.Lock()


def fetch_all(force: bool = False, today: Optional[datetime] = None) -> Dict[str, Any]:
    """抓取全部游戏活动并写缓存（阻塞数分钟，调用方必须放后台线程）。

    force=False 时缓存新鲜（≤CACHE_FRESH_HOURS）直接返回缓存，不联网。
    任何游戏的抓取失败不影响其他游戏（结果里 sources 标记失败原因）。
    """
    today = today or datetime.now()
    with _FETCH_LOCK:
        return _fetch_all_unlocked(force, today)


def load_cache() -> Optional[Dict[str, Any]]:
    """读取本地缓存文档；缺失或损坏返回 None（损坏时顺手删掉坏文件）。"""
    try:
        if not GAME_ACTIVITIES_CACHE.exists():
            return None
        return json.loads(GAME_ACTIVITIES_CACHE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("[Activities] 活动缓存读取失败，忽略: %s", exc)
        try:
            GAME_ACTIVITIES_CACHE.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def _cache_is_fresh(doc: Dict[str, Any], today: datetime) -> bool:
    """缓存是否还在新鲜窗口内。"""
    try:
        fetched = datetime.strptime(str(doc.get("fetched_at") or ""), "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return (today - fetched).total_seconds() < CACHE_FRESH_HOURS * 3600


def filter_ending_soon(doc: Dict[str, Any], hours: float = 24.0,
                       now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """从缓存文档里挑出将在 hours 小时内截止的活动（toast 提醒用）。"""
    now = now or datetime.now()
    out = []
    for a in doc.get("activities") or []:
        try:
            end = datetime.strptime(a["end"], "%Y-%m-%d %H:%M")
        except (KeyError, ValueError):
            continue
        if now <= end <= now + timedelta(hours=hours):
            out.append(a)
    return out
