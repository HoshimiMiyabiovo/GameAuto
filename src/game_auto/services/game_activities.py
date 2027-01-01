# -*- coding: utf-8 -*-
"""各游戏官方公告活动时间抓取与缓存（活动提醒页的数据源）。

数据流：
    fetch_all(force) ── 各游戏 fetcher（独立 try，失败不影响其他游戏）
        ├─ 米哈游三款：米游社版区公告列表（翻页）→ getPostFull 正文 → 正则提取时间区间
        ├─ 无限暖暖：官网 /api/news 列表 → SSR 详情页正文 → 正则提取；
        │   正文没有日期（3.1 起活动说明把时间写进长图）时对内容图走 RapidOCR 兜底
        ├─ 终末地：鹰角 bulletin 列表 → /api/bulletin/{cid} 详情正文 → 正则提取
        │   （详情拉取失败时回退列表 brief 摘要，能提多少算多少）
        ├─ 异环：塔吉多社区官方账号流（免登录，正文全文内嵌）→ 正则提取
        │   ＋ 版本活动日历海报（services/nte_calendar.py：OCR 海报 → 精确区间，
        │     补公告流漏掉的无公告活动）
        ├─ 鸣潮：库洛官网 CMS（内容说明/活动开启）→ 文字正则提取，
        │   文字命不中的长图走 RapidOCR（CPU）兜底（services/announcement_ocr.py）
        ├─ 蓝色星原：蛮啾客户端内置公告接口（/version/client/v1_0/announce，
        │   client_sign=sha256(请求体JSON+launchSecret)，固定参数组）→ 取活动
        │   tab 的公告正文静态 HTML（patch CDN）→ 文本正则提取
        └─ 白银之城：乐元素官网 CMS（/server/index.php 免登录：
            /home/news_list?lang=zh-cn&type=events → /home/news_detail 正文 HTML）
            → 文本正则提取；列表按 publish_date 过滤 45 天外旧公告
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
- 终末地 bulletin 列表的 brief 只有约 100 字且在句中截断，时间对常被截掉右半边
  （2026-12-31 实测），不能当正文用；详情正文要从 /api/bulletin/{cid} 单独取
  （data.data 是富文本 HTML）。详情失败才回退 brief，仍解析不出的条目丢弃——
  宁缺毋滥（定案口径：数据缺乏可靠依据宁可不做）。
- 终末地的活动时间大量写成「<日期时间> - 版本更新维护前」（2027-01-01 实测
  当前版本在跑的分拣/寻访/赛季活动全被漏掉）：先把窗内正文收齐（带发布日期），
  抽出公告里全部维护开始时刻与版本开启日，逐条按发布日定相对截止——发布日之后
  有公告的维护时刻取最近一个（精确），否则取研发通讯的版本开启日（当日 04:00
  保守），都没有时按「本版本维护日 + 43 天」估算并标 end_estimated（官方
  2026-03-12~2027-01-07 七段间隔 36~49 天、均值 43 天；版本开启后 32~38 天
  内通常没有下个版本公告，用户 2027-01-01 确认接受 ±1 周误差的估算兜底，
  界面标「版本更新维护前（预计）」，官方公告出来后自动改用确切日期）。
  标注「发放时间」的邮件发放窗口（如感恩答谢邮件 12/12~12/14 实际发完、却写
  「- 版本更新维护前」）不是活动，即使相对截止可换算也一律跳过。
- 鸣潮/绝区零大量公告正文是长图，文字提取天然拿不到；OCR 兜底是后续独立
  增量（详见 docs/changelog 2026-12-05），本模块不掺图片逻辑。
- 异环公告主阵地是塔吉多社区而不是官网：官网 gameevent 频道只有线下/
  周边活动且条目极少（2026-12-05 实测仅 4 条），游戏内活动
  （卡池/环线/研募）都发在官方账号流里。塔吉多 API 与米游社同构但接口
  族不同，详见 fetch_nte 注释。
- 鸣潮 CMS（库洛 CDN）免登录无风控：「X.X版本内容说明」正文是整版本
  活动时间表（实测 7~17 个时间对，主要数据源）；「全平台活动开启」
  正文只有一张长图 → RapidOCR（CPU）兜底，详见 fetch_wuwa 注释。
- 蓝色星原公告接口靠客户端签名（client_sign=sha256(请求体原文+launchSecret)）
  与固定参数组（zoneId=22/serverId=3/channel=C000/buildPipe=1/subChannel=SC000）；
  实测空 subChannel 少 2 条资讯、换 serverId/channel 返回空 data（2027-01-01）。
  正文时间常带「（UTC+8）」时区注记（括号里含数字，_PAIR_SLASH 的注记分组不认），
  解析前必须先剥掉；「开服后/版本维护后」起点由 [^0-9]{0,6} 吃掉、起点落当日
  00:00（不是真实开服/维护时刻）；「商店上新说明」只有折扣/在售时间，按标题跳过；
  接口字段 endTime 与正文截止并不总是同一口径，起止一律以正文「活动时间」为准。
"""

import contextlib
import hashlib
import html as html_lib
import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import httpx

from ..settings.paths import (
    GAME_ACTIVITIES_CACHE,
    GAME_ACTIVITIES_STATE_FILE,
    is_production_data_path,
    is_test_process,
)
from .announcement_ocr import ocr_image_text
from .file_ownership import ensure_owner_full_control

logger = logging.getLogger("GameAutomation.GameActivities")

# 缓存新鲜窗口（小时）：48h 内直接用缓存不重复抓（活动周期以周计，6h 太短；
# 也作为非米游社来源的逐游戏新鲜期，米游社三款另按 MIYOUSHO_GAME_FRESH_HOURS）
CACHE_FRESH_HOURS = 48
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
# ── 2026-12-26 智能补抓与排序修复 ──
# 米游社单款游戏成功后的新鲜窗口（小时）：活动不会瞬间结束，24h 内已抓成功
# 的游戏直接跳过沿用缓存，把请求额度留给上次失败/被风控的游戏（如绝区零）。
MIYOUSHO_GAME_FRESH_HOURS = 24.0
# 米游社帖最大发布年限（天）：对齐暖暖/终末地/异环/鸣潮的 45 天窗口，防止
# 置顶或陈年旧帖白耗 getPostFull 请求额度。
MIYOUSHO_POST_MAX_AGE_DAYS = 45
# 缓存文档里的字段名（QML 仅只读展示冷却提示与来源时间）
COOLDOWN_UNTIL_KEY = "miyousho_cooldown_until"
COOLDOWN_REASON_KEY = "miyousho_cooldown_reason"
POST_INDEX_KEY = "miyousho_posts"
GAME_FETCHED_AT_KEY = "game_fetched_at"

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
MIYOUSHO_GAME_NAMES = frozenset(name for name, _, _ in MIYOUSHO_GAMES)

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
# 跨游戏连发计数：fetch_all 运行期间设为 0，让原神/崩铁/绝区零共用同一个
# MIYOUSHO_BURST_SIZE 暂停节拍（否则每款归零，跨款可连发 30+ 条撞 1034）；
# 单函数独立调用时保持 None，退回局部计数。
_ROUND_MIYOUSHO_FETCHED: Optional[int] = None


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
# 起点时间允许带秒（异环官方帖实测写法「2026/11/27 5:00:00 - 2026/12/11 4:59」）；
# 起点后允许无时刻/空格的「（服务器时间）」注记（终末地公告实测：时间在括号前）、
# 分隔符前允许 0 个字符（「2027年1月11日4:00至2027年2月22日4:00」终末地研发通讯实测）
_PAIR_SLASH = re.compile(
    r"(\d{4})[/.\-年](\d{1,2})[/.\-月](\d{1,2})日?\s*"
    r"(?:(\d{1,2}):(\d{2})(?::\d{2})?)?"
    r"(?:\s*[（(][^0-9（()）]{1,12}[）)])?\s*[^0-9]{0,6}[-~～至到—–]\s*"
    r"(\d{4})[/.\-年](\d{1,2})[/.\-月](\d{1,2})日?\s*(\d{1,2}):(\d{2})"
)
# 「12月5日 10:00 - 12月25日 23:59」（不带年份，跨年按候选年推断；起点允许带秒）
_PAIR_CN = re.compile(
    r"(\d{1,2})月(\d{1,2})日\s*(?:(\d{1,2}):(\d{2})(?::\d{2})?)?\s*[^0-9]{0,4}[-~～至到—–]\s*"
    r"(\d{1,2})月(\d{1,2})日\s*(\d{1,2}):(\d{2})"
)
# 「11月12日～12月21日」（无年份无时刻，鸣潮全平台活动长图 OCR 实测写法）：
# 起止都只到日粒度，截止按活动惯例取 23:59；终点「日」后禁止数字/「时」防吃下一字段
_PAIR_CN_LOOSE = re.compile(
    r"(\d{1,2})月(\d{1,2})日\s*[-~～至到—–]\s*(\d{1,2})月(\d{1,2})日(?![\d时])"
)
# 「3.4版本更新后 ~ 2027/01/12 03:59」「服务器开放后 ~ 2027年1月4日 11:59:59」
# 「1.0版本更新后 ~ 2027年1月25日5:59:59（UTC+8）」：起点是版本/开服描述
# （可含版本号数字），只取右侧截止；不吞「开服后」——带前置日期的
# 「2026年11月26日 开服后 - …」由 _PAIR_SLASH 处理，重复匹配会多出一条空起点条目
_PAIR_OPEN_END = re.compile(
    r".{0,15}(?:版本更新|版本开启|服务器开放)[后後]\s*[^0-9]{0,4}[-~～至到—–]\s*"
    r"(\d{4})[/\.\-年](\d{1,2})[/\.\-月](\d{1,2})日?\s*(\d{1,2}):(\d{2})"
)
# 终末地「2026/12/16 12:00（服务器时间） - 版本更新维护前」：截止是相对表述，
# 需要外部给出下一次版本更新时刻（relative_end）才能换算成具体日期；
# 日期/括号注记/分隔符写法和 _PAIR_SLASH 对齐
_PAIR_REL_END = re.compile(
    r"(\d{4})[/.\-年](\d{1,2})[/.\-月](\d{1,2})日?\s*"
    r"(?:(\d{1,2}):(\d{2}))?"
    r"(?:\s*[（(][^0-9（()）]{1,12}[）)])?\s*"
    r"[-~～至到—–]\s*(?:下次)?版本更新维护前"
)
# 「发放时间：<日期> - 版本更新维护前」是邮件发放窗口而不是活动（实际邮件
# 可能几天内就发完，如感恩答谢 12/12~12/14），命中该标签的相对截止跳过
_REL_END_SKIP_LABEL = "发放时间"
_REL_END_LABEL_WINDOW = 16


def _parse_time_pairs(text: str, today: datetime,  # noqa: C901
                      relative_end: Optional[datetime] = None,
                      relative_estimated: bool = False) -> List[Dict[str, Any]]:
    """从纯文本提取时间区间。

    返回 [{"start": datetime|None, "end": datetime, "raw": str, "pos": int}]。
    区间跨度超过 400 天视为误匹配丢弃（公告不会有活动开一整年多）。
    `relative_end` 是「版本更新维护前」的换算截止（官方公布的维护时刻/版本开启日，
    或按平均版本周期估算的兜底日期）：给出时才解析这类相对截止；None 时维持
    旧口径直接跳过。`relative_estimated=True` 时相对条目带 estimated=True，
    供上层写 end_estimated 标记并在界面标注「预计」。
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
        # 「2026年12月16日版本更新后 — 2027年1月6日03:49」带前置日期时交给
        # _PAIR_SLASH 出带起点条目，这里跳过避免重复补一条空起点条目
        prefix = re.split(r"版本更新|版本开启|服务器开放", m.group(0), maxsplit=1)[0]
        if re.search(r"\d{4}\s*[/.\-年]\s*\d{1,2}\s*[/.\-月]\s*\d{1,2}",
                     prefix):
            continue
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

    if relative_end is not None:
        for m in _PAIR_REL_END.finditer(text):
            prefix = text[max(0, m.start() - _REL_END_LABEL_WINDOW):m.start()]
            if _REL_END_SKIP_LABEL in prefix:
                continue
            try:
                start = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                 int(m.group(4)) if m.group(4) else 0,
                                 int(m.group(5)) if m.group(5) else 0)
            except ValueError:
                continue
            if start <= relative_end and (relative_end - start).total_seconds() < 400 * 86400:
                out.append({"start": start, "end": relative_end,
                            "raw": m.group(0), "pos": m.start(),
                            "estimated": bool(relative_estimated)})

    return out


def _strip_html(s: str) -> str:
    """米游社/暖暖公告富文本转纯文本（<br>/段落保留为换行便于阅读与断句）。"""
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</?(?:p|div|li|h[1-6]|tr)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html_lib.unescape(s)
    s = s.replace("\xa0", " ")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


# 摘录断句边界：标题符号/换行/中文句末标点
_SECTION_MARK_RE = re.compile(r"[▌〓■◆✦▸]")
_SENTENCE_END_CHARS = frozenset("。！？；")
_EXCERPT_BEFORE_MAX = 140
_EXCERPT_AFTER_MAX = 200
_EXCERPT_TOTAL_MAX = 320
# 鸣潮「活动块 + 时间行」式向前回溯上限（活动说明一般百余字）
_EXCERPT_PRECEDING_MAX = 260
_WUWA_ACT_HEADING_RE = re.compile(r"(?m)^\s*\[([^\[\]\n]{2,20})\]\s*[^\n]{0,10}活动")
_WUWA_ACT_INLINE_RE = re.compile(r"\[([^\[\]\n]{2,20})\][^\n]{0,8}活动")


def _clean_excerpt_text(raw: str) -> str:
    """清洗缓存/原始摘录里的 HTML 实体与冗余空白，保留自然换行。"""
    if not raw:
        return ""
    s = html_lib.unescape(str(raw)).replace("\xa0", " ")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    lines = [ln.strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln).strip()


def _excerpt_left_bound(text: str, pos: int) -> int:
    """向左寻找最近的小节标记或句末边界，避免把上一阶段串进来。"""
    left_floor = max(0, pos - _EXCERPT_BEFORE_MAX)
    if left_floor <= 0:
        return 0
    prefix = text[left_floor:pos]
    sec_matches = list(_SECTION_MARK_RE.finditer(prefix))
    if sec_matches:
        return left_floor + sec_matches[-1].start()
    for idx in range(len(prefix) - 1, -1, -1):
        if prefix[idx] == "\n" or prefix[idx] in _SENTENCE_END_CHARS:
            cand = left_floor + idx + 1
            if cand <= pos - 6:
                return cand
    return left_floor


def _excerpt_right_bound(text: str, time_end: int) -> int:
    """向右停在下一个小节标记前或句末标点处，避免半个词截断。"""
    n = len(text)
    right_ceil = min(n, time_end + _EXCERPT_AFTER_MAX)
    if right_ceil >= n:
        return n
    suffix = text[time_end:right_ceil]
    m_sec = _SECTION_MARK_RE.search(suffix)
    if m_sec and m_sec.start() > 4:
        return time_end + m_sec.start()
    for idx, ch in enumerate(suffix):
        if ch in _SENTENCE_END_CHARS:
            return time_end + idx + 1
    nl = suffix.find("\n")
    if nl >= 4:
        return time_end + nl
    for idx in range(len(suffix) - 1, -1, -1):
        if suffix[idx] in " ，,、）)】":
            return time_end + idx + (0 if suffix[idx] in " ，,、" else 1)
    return right_ceil


def _extract_excerpt(text: str, pos: int, raw_len: int) -> str:
    """按句末/段落/小节标记干净截取时间区间上下文（避免半个词截断）。"""
    n = len(text)
    if n == 0:
        return ""
    time_end = min(n, pos + raw_len)
    start = _excerpt_left_bound(text, pos)
    end = _excerpt_right_bound(text, time_end)
    excerpt = _clean_excerpt_text(text[start:end])
    if len(excerpt) > _EXCERPT_TOTAL_MAX:
        trimmed = excerpt[:_EXCERPT_TOTAL_MAX]
        best_cut = -1
        for idx in range(len(trimmed) - 1, _EXCERPT_TOTAL_MAX // 2, -1):
            if trimmed[idx] in "。！？；\n ，,、）)】":
                best_cut = idx + (0 if trimmed[idx] in " \n，,、" else 1)
                break
        excerpt = (trimmed[:best_cut] if best_cut > 0 else trimmed).rstrip() + "…"
    excerpt = excerpt.lstrip("，,、：:·•> ")
    if end < n and excerpt and excerpt[-1] not in "。！？；）)】…":
        excerpt += "…"
    return excerpt


def _extract_excerpt_preceding(text: str, pos: int, raw_len: int) -> str:
    """鸣潮公告版式摘录：时间行写在活动块（[活动名]+说明）之后，取之前那块。

    仅当时间所在行以分节标记（「✦活动时间：」这类）开头时生效，其余版式退回
    `_extract_excerpt`。往回收集到上一个分节行 / 【小节】 / 空行为止，摘录即
    「[活动名] 分类活动 + 说明 + ✦活动时间：...」，不再串进下一个活动。
    """
    n = len(text)
    if n == 0:
        return ""
    line_start = text.rfind("\n", 0, pos) + 1
    if not _SECTION_MARK_RE.match(text[line_start:line_start + 1]):
        return _extract_excerpt(text, pos, raw_len)
    nl = text.find("\n", pos + raw_len)
    line_end = n if nl < 0 else nl
    block_start = line_start
    cursor = line_start
    floor = max(0, line_start - _EXCERPT_PRECEDING_MAX)
    while cursor > floor:
        prev_nl = text.rfind("\n", 0, cursor - 1)
        prev_start = 0 if prev_nl < 0 else prev_nl + 1
        if prev_start <= floor:
            break
        prev_line = text[prev_start:cursor - 1].strip()
        if (not prev_line or _SECTION_MARK_RE.match(prev_line)
                or prev_line.startswith("【")):
            break
        block_start = prev_start
        cursor = prev_start
    excerpt = _clean_excerpt_text(text[block_start:line_end])
    if len(excerpt) > _EXCERPT_TOTAL_MAX:
        excerpt = excerpt[-_EXCERPT_TOTAL_MAX:]
        cut = excerpt.find("\n")
        if 0 <= cut < len(excerpt) - 1:
            excerpt = excerpt[cut + 1:]
        excerpt = excerpt.lstrip()
    return excerpt


def _extract_activity_name(excerpt: str) -> str:
    """从活动块摘录里取 [活动名]（鸣潮同公告逐活动拆条用）；没有返回空串。"""
    txt = _clean_excerpt_text(excerpt)
    if not txt:
        return ""
    m = _WUWA_ACT_HEADING_RE.search(txt) or _WUWA_ACT_INLINE_RE.search(txt)
    return m.group(1).strip() if m else ""


def _extract_future(text: str, today: datetime,
                    relative_end: Optional[datetime] = None, *,
                    relative_estimated: bool = False,
                    preceding_block: bool = False,
                    with_activity_name: bool = False) -> List[Dict[str, Any]]:
    """提取截止在今天及以后的时间区间，去重并附干净断句上下文。

    `relative_end` 透传给 _parse_time_pairs：终末地「版本更新维护前」相对截止的
    换算依据（官方日期或按均值估算的兜底日期）；None 时不解析相对截止。
    `relative_estimated`：relative_end 为估算值时置 True，命中的条目写
    `end_estimated=True`（界面据此标注「预计」）。
    `preceding_block=True`：时间行归属它前面的活动块（鸣潮 CMS 版式，时间写在
    [活动名]+说明之后），摘录取活动块 + 时间行本身而不是下一块。
    `with_activity_name=True`：从摘录提取 [活动名] 写入 activity_name，供缓存
    合并与同公告拆条使用。
    """
    seen: Dict[tuple, Dict[str, Any]] = {}
    for item in _parse_time_pairs(text, today, relative_end=relative_end,
                                  relative_estimated=relative_estimated):
        if item["end"] < today:
            continue
        if preceding_block:
            ctx = _extract_excerpt_preceding(text, item["pos"], len(item["raw"]))
        else:
            ctx = _extract_excerpt(text, item["pos"], len(item["raw"]))
        act_name = _extract_activity_name(ctx) if with_activity_name else ""
        # 同一时间串可能属于不同活动（同公告里两个活动同起止），按活动名区分；
        # 其余来源不带活动名，等价于旧的按 raw 去重。
        dedup_key = (item["raw"], act_name)
        if dedup_key in seen:
            continue
        row: Dict[str, Any] = {
            "start": item["start"].strftime("%Y-%m-%d %H:%M") if item["start"] else "",
            "end": item["end"].strftime("%Y-%m-%d %H:%M"),
            "context": ctx,
        }
        if item.get("estimated"):
            row["end_estimated"] = True
        if act_name:
            row["activity_name"] = act_name
        seen[dedup_key] = row
    return list(seen.values())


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


def _game_fresh_hours(label: str) -> float:
    """按游戏返回新鲜期：米游社限流敏感取 24h，其余免风控源取 48h。"""
    if label in MIYOUSHO_GAME_NAMES:
        return MIYOUSHO_GAME_FRESH_HOURS
    return float(CACHE_FRESH_HOURS)


def _game_fetched_at(doc: Optional[Dict[str, Any]], label: str) -> Optional[datetime]:
    """读取某个游戏最近一次完整成功抓取时间（兼容无 game_fetched_at 的老缓存）。"""
    if not doc:
        return None
    per_game = doc.get(GAME_FETCHED_AT_KEY)
    if isinstance(per_game, dict) and label in per_game:
        return _parse_iso(per_game.get(label))
    # 兼容迁移前落盘的缓存（如 2026-12-26T00:28:52 原神/崩铁 ok、绝区零风控）：
    # 仅当旧 sources 明确为 ok 时回退用全局 fetched_at。
    sources = doc.get("sources") or {}
    if sources.get(label) == "ok":
        return _parse_iso(doc.get("fetched_at"))
    return None


def _game_is_fresh(doc: Optional[Dict[str, Any]], label: str, today: datetime) -> bool:
    """某游戏上次结果是否为 ok 且仍在自身新鲜期内（智能补抓据此跳过）。"""
    if not doc:
        return False
    sources = doc.get("sources") or {}
    if sources.get(label) != "ok":
        return False
    last_ok = _game_fetched_at(doc, label)
    if last_ok is None:
        return False
    return (today - last_ok).total_seconds() < _game_fresh_hours(label) * 3600


def _miyoushe_list_page(client: httpx.Client, gid: int, forum_id: int,
                        last_id: Optional[str]) -> tuple:
    """米游社版区帖子列表一页；返回 (posts, last_id)。

    sort_type=2 按最新发帖排序：sort_type=1（最新回复）会把几年前被路人回复的
    漫画/公测预告顶回前两页，2026-12-26 实测原神 21 次正文请求里有 13+ 条是
    陈年老帖，白白耗光 IP 请求额度。
    """
    params = {"forum_id": forum_id, "gids": gid, "sort_type": 2,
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

    global _ROUND_MIYOUSHO_FETCHED
    prev_index = _ROUND_POST_INDEX.get(name) or {}
    # 保留仍在复用期内的历史指纹，防止帖子短暂掉出前两页又回流时重复拉正文；
    # 过期指纹自动淘汰，缓存体积不会无限增长。
    new_index: Dict[str, Dict[str, Any]] = {}
    for pid, meta in prev_index.items():
        if not isinstance(meta, dict):
            continue
        checked = _parse_iso(meta.get("checked"))
        if checked is not None and (today - checked) < timedelta(days=MIYOUSHO_POST_REVISIT_DAYS):
            new_index[pid] = meta
    rows: List[Dict[str, Any]] = []
    fetched = 0
    age_cutoff = today - timedelta(days=MIYOUSHO_POST_MAX_AGE_DAYS)
    try:
        for pid, p in posts.items():
            title = str(p.get("title") or p.get("subject") or "").strip()
            digest = _post_digest(p)
            prev = prev_index.get(pid) or {}
            # 跳过超过 45 天的老帖（如置顶公告），与其余四款数据源保持同口径
            ct = p.get("created_at")
            if ct:
                try:
                    if datetime.fromtimestamp(int(ct)) < age_cutoff:
                        continue
                except (TypeError, ValueError, OSError, OverflowError):
                    pass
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
            if _ROUND_MIYOUSHO_FETCHED is not None:
                _ROUND_MIYOUSHO_FETCHED += 1
                burst_count = _ROUND_MIYOUSHO_FETCHED
            else:
                burst_count = fetched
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
            if burst_count % MIYOUSHO_BURST_SIZE == 0:
                logger.info("[Activities] 米游社本轮已抓 %d 条正文（当前 %s），停 %.0fs 避开连发风控",
                            burst_count, name, MIYOUSHO_BURST_PAUSE)
                time.sleep(MIYOUSHO_BURST_PAUSE)
    finally:
        # 即便中途撞 1034 熔断，也保留本轮已成功抓到的帖指纹，避免下一轮重复请求
        _ROUND_POST_INDEX[name] = new_index
    return rows


# ── 无限暖暖（叠纸官网，SSR 详情页；无文字时间时长图 OCR 兜底） ──

# 3.1 版本起官网活动说明正文只写「活动期间」，每个活动的开放时间放在长图里
# （2027-01-01 实测 3.1 活动说明 5 张内容图，3 张含 5 个限时活动 + 1 个永久玩法）；
# 与鸣潮同口径：OCR 用 CPU RapidOCR，单轮最多识别 N 张内容图（导航静态图排除）
NIKKI_MAX_OCR_IMAGES = 6
# 只抓 45 天内的资讯：更早的版本活动必然已结束（与其余免风控源同口径）
NIKKI_MAX_AGE_DAYS = 45
# OCR 写法「2027年1月6日3.1版本更新后\n2027年1月28日03：49（UTC+8）」：
# 左侧日期是版本更新日（开服时刻官方未公布，条目 start 留空），OCR 会把分隔符
# 认成「一」、把冒号认成全角；「版本更新后永久开放」没有截止日期，不匹配
_NIKKI_OCR_RANGE_RE = re.compile(
    r"(\d{4})年(\d{1,2})月(\d{1,2})日[^\n]{0,24}?版本更新后[^\n]{0,8}\n?\s*"
    r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2})[:：](\d{2})"
)
# 正文小标题「「校对昨日之声」限时风物任务」「「音浪！跟着节奏出发」限时玩法」：
# 抓引号里的活动名，供 OCR 时间段按标题配对（避免把 OCR 错字带进界面）
_NIKKI_ACT_TITLE_RE = re.compile(r"「([^」\n]{2,24})」\s*(?:限时|玩法|活动)")
_NIKKI_CONTENT_IMG_RE = re.compile(r'<img[^>]+src="(https?://[^"]+)"')


def _nikki_content_images(html_text: str) -> List[str]:
    """详情页内容图（排除 _next/static 站点导航图标），保持正文出现顺序。"""
    return [
        u for u in _NIKKI_CONTENT_IMG_RE.findall(html_text or "")
        if "/_next/static/" not in u
    ]


def _nikki_activity_titles(text: str) -> List[str]:
    """从正文抽取活动小标题（引号内活动名），按出现顺序去重。"""
    out: List[str] = []
    for m in _NIKKI_ACT_TITLE_RE.finditer(text or ""):
        name = m.group(1).strip()
        if name and name not in out:
            out.append(name)
    return out


def _nikki_match_ocr_title(block: str, titles: List[str]) -> str:
    """把 OCR 活动块匹配到正文小标题：字符重合率 ≥0.5 取最优（容忍 OCR 个别错字）。"""
    tail = re.sub(r"\s+", "", block or "")[-200:]
    if not tail:
        return ""
    best, best_score = "", 0.0
    for title in titles:
        chars = set(re.sub(r"\s+", "", title))
        if not chars:
            continue
        score = sum(1 for ch in chars if ch in tail) / len(chars)
        if score > best_score:
            best, best_score = title, score
    return best if best_score >= 0.5 else ""


def _extract_nikki_ocr_rows(ocr_text: str, titles: List[str], news_title: str,
                            url: str, today: datetime) -> List[Dict[str, Any]]:
    """从单张长图 OCR 文本提取带活动名的限时条目（3.1 活动说明版式）。"""
    rows: List[Dict[str, Any]] = []
    prev_end = 0
    for m in _NIKKI_OCR_RANGE_RE.finditer(ocr_text or ""):
        try:
            start = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            end = datetime(int(m.group(4)), int(m.group(5)), int(m.group(6)),
                           int(m.group(7)), int(m.group(8)))
        except ValueError:
            continue
        block = ocr_text[prev_end:m.start()]
        prev_end = m.end()
        # 版本更新日还没到的活动（下个版本的活动说明提前发布）不提前上提醒页：
        # 只列当前版本进行中的活动，等版本更新当天再纳入
        if start > today:
            continue
        if end < today or (end - start).total_seconds() >= 400 * 86400:
            continue
        act_name = _nikki_match_ocr_title(block, titles)
        ctx = _clean_excerpt_text(f"{block}\n{m.group(0)}")
        if len(ctx) > _EXCERPT_TOTAL_MAX:
            ctx = ctx[-_EXCERPT_TOTAL_MAX:]
        rows.append({
            "game": "无限暖暖",
            "title": news_title,
            "activity_name": act_name,
            "source": "nikki_official_ocr",
            "url": url,
            # 官方只写「<日期>版本更新后」，开服时刻以维护公告为准，
            # 起点留空（与鸣潮「版本更新后」条目同口径，界面显示详见公告正文）
            "start": "",
            "end": end.strftime("%Y-%m-%d %H:%M"),
            "context": ctx,
        })
    return rows


# 官网分页资讯接口（/api/news?offset=&limit=）每页条数/翻页上限：45 天窗口内
# 约 30~40 条公告，2 页 30 条足够覆盖，避免漏掉被 5 条快讯挤下去的当期活动说明
NIKKI_LIST_PAGE_SIZE = 30
NIKKI_MAX_LIST_PAGES = 2
# 活动提醒类正文版式「「盗心奇幻夜」 ● 活动时间：…」：按「活动名 + 活动时间」拆条
_NIKKI_TEXT_HEADING_RE = re.compile(r"「([^」\n]{2,24})」[^「」\n]{0,24}?活动时间")


def _nikki_parse_publish(item: Dict[str, Any]) -> Optional[datetime]:
    """资讯发布时间：兼容 ISO 字符串与秒/毫秒时间戳。"""
    raw = item.get("publish_time")
    if isinstance(raw, (int, float)):
        try:
            ts = float(raw)
            if ts > 1e12:
                ts /= 1000.0
            return datetime.fromtimestamp(ts)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        return datetime.strptime(str(raw or "")[:10], "%Y-%m-%d")
    except ValueError:
        return None


def _extract_nikki_text_rows(text: str, news_title: str, url: str,
                             today: datetime) -> List[Dict[str, Any]]:
    """正文提时间：多活动「活动开启提醒」按活动名拆条，并过滤未到开启日的条目。"""
    headings = list(_NIKKI_TEXT_HEADING_RE.finditer(text or ""))
    rows: List[Dict[str, Any]] = []
    if headings:
        for idx, h in enumerate(headings):
            stop = headings[idx + 1].start() if idx + 1 < len(headings) else len(text)
            seg = text[h.start():stop]
            for iv in _extract_future(seg, today):
                rows.append({
                    "game": "无限暖暖",
                    "title": news_title,
                    "activity_name": h.group(1).strip(),
                    "source": "nikki_official",
                    "url": url,
                    **iv,
                })
    else:
        for iv in _extract_future(text, today):
            rows.append({
                "game": "无限暖暖",
                "title": news_title,
                "source": "nikki_official",
                "url": url,
                **iv,
            })
    kept: List[Dict[str, Any]] = []
    for row in rows:
        start_s = str(row.get("start") or "")
        if start_s:
            try:
                if datetime.strptime(start_s, "%Y-%m-%d %H:%M") > today:
                    continue  # 下个版本/尚未开启的活动不提前上提醒页
            except ValueError:
                pass
        kept.append(row)
    return kept


def fetch_nikki(client: httpx.Client, today: datetime) -> List[Dict[str, Any]]:
    """无限暖暖：官网分页资讯列表（45 天窗口）+ SSR 详情页正文提取。

    /api/news 默认只返回最新 5 条快讯，当期版本活动开启提醒/活动说明会被新
    PV 挤出前 5；改用分页参数（offset/limit，响应 data.data 列表）翻页取
    45 天内资讯，避免在跑活动被截断。
    正文文字命不中时间时（3.1 起活动说明把时间写进长图），对详情页内容图走
    RapidOCR 兜底：按正文引号小标题匹配活动名，解析「<日期>版本更新后 →
    <日期>时:分」区间；永久开放无截止日期的、版本更新日还没到的都不收。
    """
    cutoff = today - timedelta(days=NIKKI_MAX_AGE_DAYS)
    items: List[Dict[str, Any]] = []
    seen_ids = set()
    for page in range(NIKKI_MAX_LIST_PAGES):
        r = client.get(
            "https://infinitynikki.nuanpaper.com/api/news",
            params={"offset": page * NIKKI_LIST_PAGE_SIZE,
                    "limit": NIKKI_LIST_PAGE_SIZE}).json()
        data = r.get("data") or {}
        batch = data.get("data") if isinstance(data.get("data"), list) \
            else data.get("allNews") or []
        if not batch:
            break
        stop = False
        for it in batch:
            if not isinstance(it, dict):
                continue
            pub = _nikki_parse_publish(it)
            if pub is not None and pub < cutoff:
                stop = True
                break
            nid = it.get("id")
            if nid in seen_ids:
                continue
            seen_ids.add(nid)
            items.append(it)
        if stop or len(batch) < NIKKI_LIST_PAGE_SIZE:
            break
    rows: List[Dict[str, Any]] = []
    ocr_budget = NIKKI_MAX_OCR_IMAGES
    for it in items:
        nid = it.get("id")
        title = str(it.get("title") or "").strip()
        if _nikki_parse_publish(it) is None:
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
        url = f"https://infinitynikki.nuanpaper.com/news/{nid}"
        hits = _extract_nikki_text_rows(t, title, url, today)
        if hits:
            rows.extend(hits)
            continue
        titles = _nikki_activity_titles(t)
        for img_url in _nikki_content_images(html):
            if ocr_budget <= 0:
                break
            ocr_budget -= 1
            try:
                img_resp = client.get(img_url)
                data = getattr(img_resp, "content", b"") or b""
            except Exception as exc:  # noqa: BLE001 - 单图失败不影响其余
                logger.debug("[Activities] 暖暖长图 %s 下载失败: %s", img_url, exc)
                continue
            ocr_text = ocr_image_text(data)
            if not ocr_text:
                continue
            rows.extend(_extract_nikki_ocr_rows(ocr_text, titles, title, url, today))
    return rows


# ── 终末地（鹰角官网公告） ───────────────────────────────────────

ENDFIELD_BULLETIN_API = "https://web-news.hypergryph.com/api/bulletin"
# 详情正文逐条请求间隔（秒）：列表 2 页里 45 天内的条目约 10~15 条，缓和连发
ENDFIELD_DETAIL_GAP = 0.3
# 下一次版本更新时刻的公告来源（2027-01-01 实测）：
# - 《版本预下载与更新预告》《版本更新说明》：「版本维护时间 2026/11/25 06:00」
#   「更新维护时间 2026/11/25 06:00 - 2026/11/25 12:00（UTC+8）」→ 精确维护开始时刻；
# - 《版本研发通讯》：「2.0版本「苍白的终结者」也将于2027年1月7日开启」→ 只有日期。
_ENDFIELD_MAINT_RE = re.compile(
    r"(?:版本维护时间|更新维护时间)\s*[:：]?\s*"
    r"(\d{4})[/.\-年](\d{1,2})[/.\-月](\d{1,2})日?\s*(\d{1,2}):(\d{2})"
)
_ENDFIELD_VERSION_OPEN_RE = re.compile(
    r"版本[^。；\n]{0,24}?于\s*(\d{4})年(\d{1,2})月(\d{1,2})日\s*(?:开启|上线)"
)
# 只有版本日期没有维护时刻时按服务器每日 04:00 刷新点保守截止（同期公告实测：
# 「理智补给」「新版本导览预约」都写 2027/01/07 04:00 截止，宁可早 2 小时结束，
# 也不把已结束的活动挂到停服之后）
ENDFIELD_VERSION_DAY_CUTOFF_HOUR = 4
# 下一版本公告（研发通讯/更新预告）还没发布时的兜底估算周期（天）：官方
# 2026-03-12 ~ 2027-01-07 共 8 个维护日，七段间隔 36/49/41/48/43/41/43 天，
# 均值与中位数均为 43 天（最短 36 / 最长 49，单段偏离最多 7 天）。版本开启后
# 32~38 天内通常没有下个版本日期，这段时间按「本版本维护日 + 43 天」估算，
# 条目带 end_estimated 标记、界面标注「版本更新维护前（预计）」，官方公告发布
# 后改用确切维护时刻/开启日（2027-01-01 与用户确认的口径，接受 ±1 周误差）。
ENDFIELD_VERSION_CYCLE_DAYS = 43


def _extract_endfield_version_times(texts: List[str]) -> tuple:
    """从终末地公告正文抽出全部维护开始时刻与版本开启日（版本日按 04:00 折算）。

    返回 (maint_times, open_dates)，均为 datetime 列表（含已过去的，供按公告
    发布日判断「它说的下一次维护」是哪一次）。
    """
    maint: List[datetime] = []
    opens: List[datetime] = []
    for text in texts:
        if not text:
            continue
        for m in _ENDFIELD_MAINT_RE.finditer(text):
            try:
                maint.append(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                      int(m.group(4)), int(m.group(5))))
            except ValueError:
                continue
        for m in _ENDFIELD_VERSION_OPEN_RE.finditer(text):
            try:
                opens.append(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                      ENDFIELD_VERSION_DAY_CUTOFF_HOUR))
            except ValueError:
                continue
    return maint, opens


def _resolve_endfield_next_update(texts: List[str], today: datetime) -> Optional[datetime]:
    """从终末地公告正文里找下一次版本更新时刻；只认公告明示的未来时间。

    维护时间（精确时刻）与版本开启日期（当日 04:00 保守换算）分两组候选：
    有未来维护时间就用它（最接近「版本更新维护前」的字面含义）；否则退回
    版本开启日期；都没有返回 None。
    """
    maint, opens = _extract_endfield_version_times(texts)
    fut_maint = [dt for dt in maint if dt > today]
    if fut_maint:
        return min(fut_maint)
    fut_open = [dt for dt in opens if dt > today]
    return min(fut_open) if fut_open else None


def _resolve_endfield_entry_boundary(pub: datetime, maint_times: List[datetime],
                                     open_dates: List[datetime]) -> tuple:
    """单条终末地公告的「版本更新维护前」截止：(boundary, estimated)。

    以公告发布日 pub 为界，按优先级：
    1. 发布日之后已有公告的维护开始时刻 → 取最近一个（确切时刻，非估算）；
    2. 否则有研发通讯的版本开启日 → 取最近一个（当日 04:00，非估算）；
    3. 否则按「本版本维护日（pub 之前最近一次维护）+ 43 天」估算（estimated=True）；
    4. 连本版本维护日都没有 → (None, False)，调用方照旧跳过相对截止。
    以上一版本旧公告在新版本维护公告出现后取到那次真实维护（步骤 1），不会
    被算成「最新维护 + 43 天」而拖到再下一个版本。
    """
    after_maint = [m for m in maint_times if m > pub]
    if after_maint:
        return min(after_maint), False
    after_open = [d for d in open_dates if d > pub]
    if after_open:
        return min(after_open), False
    before = [m for m in maint_times if m <= pub]
    if not before:
        return None, False
    return max(before) + timedelta(days=ENDFIELD_VERSION_CYCLE_DAYS), True


def fetch_endfield(client: httpx.Client, today: datetime) -> List[Dict[str, Any]]:
    """终末地：bulletin 列表 → /api/bulletin/{cid} 详情正文提取时间区间。

    列表项自带的 brief 已被截到约 100 字且常断在时间对中间（2026-12-31 实测
    「开放时间2026/12/…」「2026/12/23 12:00 - 版本更新维护前」），必须再取
    详情正文（data.data 为富文本 HTML，_strip_html 转纯文本）。单条详情抓取
    失败回退该条 brief，正文里仍解析不出完整时间对的条目丢弃（宁缺毋滥）。

    当前版本活动普遍把截止写成「<日期时间> - 版本更新维护前」（2027-01-01
    实测在跑的分拣/寻访/赛季活动全漏）：先收齐窗内正文（带发布日期），抽全
    维护时刻/版本开启日，再逐条用 _resolve_endfield_entry_boundary 定相对截止：
    官方公告优先；下一版本公告还没发时按「本版本维护日 + 43 天」估算并标
    end_estimated（界面显示「版本更新维护前（预计）」）。
    """
    params = {"lang": "zh-cn", "code": "endfield_web"}
    entries: List[Dict[str, Any]] = []
    for page in (1, 2):
        r = client.get(ENDFIELD_BULLETIN_API,
                       params={**params, "page": page, "pageSize": 20}).json()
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
            text = ""
            try:
                detail = client.get(f"{ENDFIELD_BULLETIN_API}/{cid}", params=params).json()
                text = _strip_html(str((detail.get("data") or {}).get("data") or ""))
            except Exception as exc:
                logger.debug("[Activities] 终末地详情 %s 抓取失败，回退摘要: %s", cid, exc)
            if not text.strip():
                text = str(it.get("brief") or "")
            entries.append({"cid": cid, "title": title, "pub": pub, "text": text})
            time.sleep(ENDFIELD_DETAIL_GAP)

    maint_times, open_dates = _extract_endfield_version_times([e["text"] for e in entries])
    rows: List[Dict[str, Any]] = []
    estimated_entries = 0
    for e in entries:
        boundary, estimated = _resolve_endfield_entry_boundary(
            e["pub"], maint_times, open_dates)
        if estimated:
            estimated_entries += 1
        for iv in _extract_future(e["text"], today, relative_end=boundary,
                                  relative_estimated=estimated):
            rows.append({
                "game": "终末地",
                "title": e["title"],
                "source": "endfield_official",
                "url": f"https://endfield.hypergryph.com/news/detail/{e['cid']}",
                **iv,
            })
    if estimated_entries:
        logger.info("[Activities] 终末地 %d 条公告的「版本更新维护前」按均值 %d 天估算"
                    "版本更新日（界面标「预计」，官方公告发布后自动改用确切日期）",
                    estimated_entries, ENDFIELD_VERSION_CYCLE_DAYS)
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

    # 补充：版本活动日历（官方海报 OCR）。日历里超过一半的活动没有独立公告，
    # 只靠上面这条公告流会漏（2026-12-27 实测：公告 5 条 vs 日历 12 条）。
    # 日历失败不影响公告条目，也不改变本源的成败口径。
    try:
        from . import nte_calendar

        cal_rows = nte_calendar.drop_covered_by(nte_calendar.calendar_rows(today), rows)
        if cal_rows:
            logger.info("[Activities] 异环活动日历补充 %d 条（已排除公告覆盖项）", len(cal_rows))
        rows.extend(cal_rows)
    except Exception as exc:  # noqa: BLE001 - 日历是增量增强，不能拖垮公告抓取
        logger.warning("[Activities] 异环活动日历不可用，跳过: %s", exc)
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
      版式是每个活动一行「[活动名]分类活动 + 说明 + ✦活动时间」（时间写在活动
      之后），所以摘录取时间行之前的活动块，并把 [活动名] 写进 activity_name
      按活动拆成独立条目（否则整篇只会聚成一张多阶段卡、同截止的还会互吞）；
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
        hits = _extract_future(_strip_html(content), today,
                               preceding_block=True, with_activity_name=True)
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


# ── 蓝色星原：旅谣（客户端内置公告接口 + 官方静态正文页） ─────────

AZUR_ANNOUNCE_API = (
    "https://prod-version-all-p3-cn.manjuu.com/version/client/v1_0/announce"
)
# 字段顺序即签名原文顺序（服务端对 JSON 原文+launchSecret 做 sha256），不能重排；
# 参数值来自客户端日志与 launcher 渠道配置，实测空 subChannel 少 2 条资讯、
# 换 serverId/channel 返回空 data（2027-01-01）。
AZUR_ANNOUNCE_BODY = {
    "zoneId": 22,
    "serverId": 3,
    "channel": "C000",
    "buildPipe": 1,
    "subChannel": "SC000",
}
# 客户端 resources.assets 内嵌的 launchSecret（客户端常量，不是账号凭据）
AZUR_LAUNCH_SECRET = "abc123456"
AZUR_DETAIL_BASE = "https://prod-patch-all-p3-cn.manjuu.com/"
# 公告列表 tabId：0=活动，1=公告（维护/处罚），2=资讯；只抓活动 tab
AZUR_ACTIVITY_TAB_ID = 0
AZUR_DETAIL_GAP = 0.2
# 正文页逐条抓取上限（活动 tab 实测约 18 条，留裕量防接口异常返回海量条目）
AZUR_MAX_DETAILS = 40
# 时区注记括号里含数字（UTC+8），_PAIR_SLASH 的 [^0-9] 注记分组匹配不到，先剥掉
_AZUR_TZ_NOTE_RE = re.compile(r"[（(]\s*UTC\s*[+＋]\s*\d{1,2}\s*[）)]", re.I)
# 商店上新只有「折扣时间/在售时间」，不是玩法活动
_AZUR_SHOP_TITLE_RE = re.compile(r"^商店上新")
# 正文里转义过的 <mj ...> 富文本标记在 html.unescape 后变字面文本，需再去掉
_MJ_TAG_RE = re.compile(r"</?mj[^>]*>", re.I)


def azur_client_sign(body_json: str) -> str:
    """蓝色星原公告接口签名：sha256(请求体 JSON 原文 + launchSecret) 小写十六进制。"""
    return hashlib.sha256((body_json + AZUR_LAUNCH_SECRET).encode("utf-8")).hexdigest()


def _clean_azur_detail_text(html_text: str) -> str:
    """蓝色星原公告正文 HTML → 纯文本，并剥掉 <mj> 标记与（UTC+8）时区注记。"""
    text = _strip_html(html_text)
    text = _MJ_TAG_RE.sub(" ", text)
    text = _AZUR_TZ_NOTE_RE.sub("", text)
    return re.sub(r"[ \t]{2,}", " ", text)


def fetch_azur_promilia(client: httpx.Client, today: datetime) -> List[Dict[str, Any]]:
    """蓝色星原：旅谣：客户端内置公告接口取活动列表 → 正文静态 HTML 提取时间区间。

    接口与坑（2027-01-01 实测）：
    - POST /version/client/v1_0/announce，请求体必须带固定参数组（见 AZUR_ANNOUNCE_BODY），
      头部 client_sign = sha256(请求体 JSON 原文 + AZUR_LAUNCH_SECRET)；参数不对时
      服务端返回 code 0 但 data 为空对象，这里按接口异常处理（宁可标 failed 送空结果）；
    - 只取 tabId=0（活动）且 hide=False 的公告；tabId=1 是维护/处罚公告、2 是资讯；
    - 正文页是 patch CDN 上的公开静态 HTML，内容是 &lt;mj ...&gt; 转义富文本，
      时间写法「2027年1月1日 4:00（UTC+8） - 2027年2月16日 3:59（UTC+8）」
      需先剥时区注记才匹配 _PAIR_SLASH；「开服后/版本维护后」起点落当日 00:00；
    - 「商店上新说明」只有折扣/在售时间，按标题跳过；
    - 单条正文抓取失败只记 debug 跳过，不拖垮其余条目（宁缺毋滥）。
    """
    body_json = json.dumps(AZUR_ANNOUNCE_BODY, separators=(",", ":"))
    headers = {
        "User-Agent": "BestHTTP/2 v2.7.0",
        "Content-Type": "application/json",
        "client_sign": azur_client_sign(body_json),
    }
    try:
        resp = client.post(AZUR_ANNOUNCE_API, content=body_json.encode("utf-8"),
                           headers=headers)
        resp.raise_for_status()
        payload = resp.json()
    except Exception as exc:  # noqa: BLE001 - 统一转成带来源名的失败，由 fetch_all 记 failed
        raise RuntimeError(f"蓝色星原公告接口请求失败: {exc}") from exc
    if not isinstance(payload, dict) or int(payload.get("code") or 0) != 0:
        raise RuntimeError(
            f"蓝色星原公告接口返回错误: {str(payload)[:120]}"
        )
    data = payload.get("data")
    if not isinstance(data, dict) or "infos" not in data:
        raise RuntimeError("蓝色星原公告接口返回结构异常（data.infos 缺失，参数或接口变更）")
    infos = data.get("infos") or []

    rows: List[Dict[str, Any]] = []
    fetched_details = 0
    for info in infos:
        if not isinstance(info, dict) or info.get("hide"):
            continue
        try:
            tab_id = int(info.get("tabId"))
        except (TypeError, ValueError):
            continue
        if tab_id != AZUR_ACTIVITY_TAB_ID:
            continue
        metas = info.get("meta") or []
        meta = metas[0] if isinstance(metas, list) and metas and isinstance(metas[0], dict) else {}
        title = str(meta.get("title") or "").strip()
        content = str(meta.get("content") or "").strip().lstrip("/")
        if not title or not content or _AZUR_SHOP_TITLE_RE.search(title):
            continue
        if fetched_details >= AZUR_MAX_DETAILS:
            break
        fetched_details += 1
        url = AZUR_DETAIL_BASE + content
        try:
            detail = _http_get_retry(client, url)
            raw = getattr(detail, "content", None)
            html_text = (raw.decode("utf-8", "replace")
                         if isinstance(raw, (bytes, bytearray))
                         else str(getattr(detail, "text", "") or ""))
        except Exception as exc:  # noqa: BLE001 - 单篇失败不影响其余活动
            logger.debug("[Activities] 蓝色星原公告正文 %s 抓取失败: %s", content, exc)
            continue
        text = _clean_azur_detail_text(html_text)
        for iv in _extract_future(text, today):
            rows.append({
                "game": "蓝色星原：旅谣",
                "title": title,
                "source": "azur_promilia_official",
                "url": url,
                **iv,
            })
        time.sleep(AZUR_DETAIL_GAP)
    return rows


# ── 白银之城（乐元素官网 CMS：活动列表 + 详情正文） ─────────────

SILVER_PALACE_API_BASE = "https://silverpalace.leyuansu.com/server/index.php"
SILVER_PALACE_LANG = "zh-cn"
# 官网「新闻」页签：events=活动、news=新闻、announcements=公告；只抓活动
SILVER_PALACE_ACTIVITY_TYPE = "events"
SILVER_PALACE_PAGE_SIZE = 20
# 活动 tab 实测约 9 条（1 页）；给 4 页裕量防接口异常返回海量条目
SILVER_PALACE_MAX_PAGES = 4
SILVER_PALACE_DETAIL_URL = "https://silverpalace.leyuansu.com/zh-cn/newsDetail?id={}"
# 与其它免风控源同口径：只抓 45 天内发布的公告，更早的版本活动必然已结束
SILVER_PALACE_POST_MAX_AGE_DAYS = 45
SILVER_PALACE_DETAIL_GAP = 0.2


def _silver_palace_publish_time(item: Dict[str, Any]) -> Optional[datetime]:
    """列表项发布时间：publish_date（YYYY-MM-DD）优先，缺失回退 show_time 秒级时间戳。"""
    raw = str(item.get("publish_date") or "").strip()
    if raw:
        try:
            return datetime.strptime(raw[:10], "%Y-%m-%d")
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(int(item.get("show_time") or 0))
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def fetch_silver_palace(client: httpx.Client, today: datetime) -> List[Dict[str, Any]]:
    """白银之城：官网 CMS 活动列表 → 详情正文 HTML 提取时间区间。

    结构与坑（2027-01-01 实测）：
    - GET {base}/home/news_list?lang=zh-cn&type=events&page=&size= 免登录，
      返回 code=0 + data.list（id/title/category/publish_date/show_time）；
      type=events 是官网「活动」页签（news=新闻、announcements=公告）；
    - GET {base}/home/news_detail?id= 正文是 HTML（<p>/<h1>/<li>），
      时间写法「◆ 2026年12月31日 4:00:00（服务器时间） ~ 2027年1月14日 3:59:59（服务器时间）」
      与「◆ 服务器开放后 ~ 2027年1月4日 11:59:59（服务器时间）」；
    - 列表按 publish_date 过滤 45 天外旧公告：老测试活动的「1月13日」
      无年份写法会被 _PAIR_CN 落到今年而误报成当下活动；
    - 「版本日历」正文只有海报图（无文字时间），本函数不 OCR（宁缺毋滥）；
    - 单条详情失败只记 debug 跳过；列表接口 code 非 0 / 结构异常抛错标 failed。
    """
    rows: List[Dict[str, Any]] = []
    seen_ids = set()
    cutoff = today - timedelta(days=SILVER_PALACE_POST_MAX_AGE_DAYS)
    detail_fetched = 0
    headers = {"Referer": "https://silverpalace.leyuansu.com/"}
    for page in range(1, SILVER_PALACE_MAX_PAGES + 1):
        try:
            resp = _http_get_retry(
                client, SILVER_PALACE_API_BASE + "/home/news_list",
                {"lang": SILVER_PALACE_LANG, "type": SILVER_PALACE_ACTIVITY_TYPE,
                 "page": page, "size": SILVER_PALACE_PAGE_SIZE},
                headers=headers)
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001 - 统一转成带来源名的失败
            raise RuntimeError(f"白银之城官网列表请求失败: {exc}") from exc
        if not isinstance(payload, dict) or int(payload.get("code") or 0) != 0:
            raise RuntimeError(f"白银之城官网接口返回错误: {str(payload)[:120]}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("白银之城官网接口返回结构异常（data 缺失）")
        items = data.get("list") or []
        for it in items:
            if not isinstance(it, dict):
                continue
            sid = str(it.get("id") or "").strip()
            if not sid or sid in seen_ids:
                continue
            seen_ids.add(sid)
            category = str(it.get("category") or "").strip()
            if category and category != SILVER_PALACE_ACTIVITY_TYPE:
                continue
            pub = _silver_palace_publish_time(it)
            if pub is not None and pub < cutoff:
                continue
            title = str(it.get("title") or "").strip()
            try:
                detail = _http_get_retry(
                    client, SILVER_PALACE_API_BASE + "/home/news_detail",
                    {"id": sid}, headers=headers)
                dpayload = detail.json()
            except Exception as exc:  # noqa: BLE001 - 单篇失败不影响其余活动
                logger.debug("[Activities] 白银之城公告 %s 正文获取失败: %s", sid, exc)
                continue
            if not isinstance(dpayload, dict) or int(dpayload.get("code") or 0) != 0:
                logger.debug("[Activities] 白银之城公告 %s 返回异常: %s",
                             sid, str(dpayload)[:120])
                continue
            content = str((dpayload.get("data") or {}).get("content") or "")
            if not content.strip():
                continue
            detail_fetched += 1
            text = _strip_html(content)
            for iv in _extract_future(text, today):
                rows.append({
                    "game": "白银之城",
                    "title": title,
                    "source": "silver_palace_official",
                    "url": SILVER_PALACE_DETAIL_URL.format(sid),
                    **iv,
                })
            time.sleep(SILVER_PALACE_DETAIL_GAP)
        try:
            total_page = int(data.get("total_page") or 1)
        except (TypeError, ValueError):
            total_page = 1
        if page >= total_page or not items:
            break
    if detail_fetched:
        logger.debug("[Activities] 白银之城拉取正文 %d 条，提取活动 %d 条",
                     detail_fetched, len(rows))
    return rows


# ── 聚合与缓存 ───────────────────────────────────────────────────

def _fetch_all_unlocked(force: bool, today: datetime,
                        skip_fresh_games: bool = False) -> Dict[str, Any]:
    """fetch_all 的实际实现（调用方持模块锁）。返回缓存文档结构。

    `force` 只跳过全局"新鲜窗口"这一层，跳不过风控冷却：1034 是 IP 级持久状态，
    冷却期内发请求既拿不到数据、又把冷却续上（2026-12-24 复盘）。
    `skip_fresh_games=True` 时开启按游戏智能补抓：跳过近期已成功源（米游社 24h、
    其余 48h），并把从未成功/上次成功最久的游戏排在米游社队列最前面，避免绝区零
    永远排在最后挨 1034。
    """
    cached_doc = load_cache()
    if not force and cached_doc and _cache_is_fresh(cached_doc, today):
        return cached_doc

    if miyousho_in_cooldown(cached_doc, today):
        logger.info("[Activities] 米游社风控冷却中（至 %s），本轮不发请求，直接回缓存",
                    (cached_doc or {}).get(COOLDOWN_UNTIL_KEY))
        return cached_doc

    # 初始化各游戏最近成功时间（兼容没有 game_fetched_at 字段的老缓存）
    all_labels = [name for name, _, _ in MIYOUSHO_GAMES] + [
        "无限暖暖", "终末地", "异环", "鸣潮", "蓝色星原：旅谣", "白银之城",
    ]
    game_fetched_at: Dict[str, str] = {}
    for lbl in all_labels:
        prev_ok = _game_fetched_at(cached_doc, lbl)
        if prev_ok is not None:
            game_fetched_at[lbl] = _iso(prev_ok)

    # 智能跳过判定：跳过仍在新鲜期内且上次状态为 ok 的源
    skipped_fresh: set = set()
    if skip_fresh_games and cached_doc:
        for lbl in all_labels:
            if _game_is_fresh(cached_doc, lbl, today):
                skipped_fresh.add(lbl)
        if len(skipped_fresh) == len(all_labels):
            logger.info(
                "[Activities] 全部数据源均在新鲜期内（米游社 %.0fh / 其他 %dh），本轮不发请求，沿用缓存",
                MIYOUSHO_GAME_FRESH_HOURS, CACHE_FRESH_HOURS,
            )
            return cached_doc

    global _ROUND_POST_INDEX, _ROUND_MIYOUSHO_FETCHED
    _ROUND_POST_INDEX = {
        k: dict(v) for k, v in ((cached_doc or {}).get(POST_INDEX_KEY) or {}).items()
        if isinstance(v, dict)
    }
    _ROUND_MIYOUSHO_FETCHED = 0

    client = _get_client()
    activities: List[Dict[str, Any]] = []
    sources: Dict[str, str] = {}
    # 风控按 IP 生效：任一米哈游游戏触发 1034 后，其余待抓米哈游游戏直接跳过
    # （列表接口虽未封，正文接口必触发，再打只会加深冷却）
    miyousho_risk = False
    cooldown_until: Optional[datetime] = None

    # 米游社队列按「上次成功时间升序（从未成功最优先，平手保持原顺序）」动态排列，
    # 避免固定排在末尾的绝区零长期拿不到请求额度。
    ordered_miyousho = sorted(
        enumerate(MIYOUSHO_GAMES),
        key=lambda item: (_game_fetched_at(cached_doc, item[1][0]) or datetime.min, item[0]),
    )
    tasks = [
        (lambda _n=name, _g=gid, _f=fid: fetch_miyousho_game(client, _n, _g, _f, today), name)
        for _, (name, gid, fid) in ordered_miyousho
    ] + [
        (lambda: fetch_nikki(client, today), "无限暖暖"),
        (lambda: fetch_endfield(client, today), "终末地"),
        (lambda: fetch_nte(client, today), "异环"),
        (lambda: fetch_wuwa(client, today), "鸣潮"),
        (lambda: fetch_azur_promilia(client, today), "蓝色星原：旅谣"),
        (lambda: fetch_silver_palace(client, today), "白银之城"),
    ]
    try:
        for fn, label in tasks:
            if label in skipped_fresh:
                sources[label] = "ok"
                last_ok = _game_fetched_at(cached_doc, label)
                age_h = (today - last_ok).total_seconds() / 3600 if last_ok else 0.0
                logger.info("[Activities] %s 距上次成功 %.1fh（< %.0fh），本轮跳过沿用缓存",
                            label, age_h, _game_fresh_hours(label))
                continue
            if miyousho_risk and label in MIYOUSHO_GAME_NAMES:
                sources[label] = "skipped: 米游社风控熔断（同 IP）"
                logger.warning("[Activities] %s 因米游社风控跳过", label)
                continue
            try:
                rows = fn()
                activities.extend(rows)
                sources[label] = "ok"
                game_fetched_at[label] = _iso(today)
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
    finally:
        _ROUND_MIYOUSHO_FETCHED = None

    # 按截止时间升序（最紧急排最前），起点为空的排同截止时间最后。
    # 合并旧缓存：风控/失败/智能跳过轮的残缺结果不覆盖上一轮的好数据（只增不减），
    # 再按当前时间滤掉已过期条目。
    old_acts = (load_cache() or {}).get("activities") or []
    # 合并键含 activity_name + start + end：同一篇公告里不同活动、或同截止不同
    # 起点的区间不再互相覆盖（旧键 (game, title, end) 会把它们吃掉）
    merged: Dict[tuple, Dict[str, Any]] = {}
    for a in old_acts + activities:
        merged[(a.get("game"), a.get("title"), a.get("activity_name") or "",
                a.get("start"), a.get("end"))] = a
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
    if game_fetched_at:
        doc[GAME_FETCHED_AT_KEY] = game_fetched_at
    # 帖指纹索引：只保留本轮活跃及复用期内的帖，避免缓存文档无限增长
    index = {k: v for k, v in _ROUND_POST_INDEX.items() if v}
    if index:
        doc[POST_INDEX_KEY] = index
    # 风控轮写冷却终点；没风控就不带该字段（自然清掉上一轮的冷却）
    if miyousho_risk and cooldown_until is not None:
        doc[COOLDOWN_UNTIL_KEY] = _iso(cooldown_until)
        doc[COOLDOWN_REASON_KEY] = "米游社 1034 风控（IP 级冷却），期内不发请求"
    _atomic_write_json(GAME_ACTIVITIES_CACHE, doc, "活动缓存")
    return doc


_FETCH_LOCK = threading.Lock()
_STATE_LOCK = threading.RLock()

# ── 活动强提醒配置与持久化状态 ─────────────────────────────────
DEFAULT_REMIND_DAYS = 3
MIN_REMIND_DAYS = 1
MAX_REMIND_DAYS = 30
URGENT_HOURS = 24.0
_COMMUNITY_TITLE_RE = re.compile(
    r"【有奖活动】|征集|话题活动|话题讨论|有奖话题|创作激励"
)
# 明显非游戏内玩法/活动的商业/宣发噪音帖
_NOISE_TITLE_RE = re.compile(
    r"礼包.*上[架新]|限时上架|商城上新|商品上新|周边上新|米游币兑换中心"
    r"|展示视频|角色展示|音擎展示|演示视频|动画短片|角色\s*PV|前瞻特别节目"
)
SOURCE_LABELS: Dict[str, str] = {
    "miyoushe": "米游社官方公告",
    "nikki_official": "无限暖暖官网",
    "endfield_official": "终末地官网",
    "tajiduo_official": "塔吉多官方社区",
    "tajiduo_calendar": "塔吉多活动日历",
    "wuwa_cms": "鸣潮官网",
    "wuwa_cms_ocr": "鸣潮官网（长图识别）",
    "azur_promilia_official": "蓝色星原官方公告",
    "silver_palace_official": "白银之城官网",
    "nikki_official_ocr": "无限暖暖官网（长图识别）",
}
_GENERIC_GROUP_URLS = frozenset({"https://www.tajiduo.com/", "https://www.tajiduo.com"})
_STAGE_SKIP_WORDS = frozenset({
    "更新及补偿说明", "参与条件", "活动时间", "活动奖励", "活动内容", "活动期间",
    "预约时间", "公布时间", "游玩时间", "更新时", "物理", "火", "冰", "雷", "风", "量子", "虚数",
})
_STAGE_PROSE_PREFIXES = ("拥有", "接受", "获得", "通过", "完成", "参与", "可获", "即可", "点击")


def source_label(source: Any) -> str:
    """将内部来源标识映射为面向用户的中文标签。"""
    key = str(source or "").strip()
    if not key:
        return "官方公告"
    return SOURCE_LABELS.get(key, key)


def _find_end_pos_in_text(text: str, end_str: str) -> int:
    """在摘录文本里定位当前阶段截止日期出现的位置（兼容斜杠/中文/带0不带0）。"""
    if not text or not end_str or len(end_str) < 10:
        return -1
    y, mo, da = end_str[0:4], int(end_str[5:7]), int(end_str[8:10])
    pats = [
        rf"{y}[/\.\-年]0?{mo}[/\.\-月]0?{da}",
        rf"0?{mo}月0?{da}日",
    ]
    for p in pats:
        m = re.search(p, text)
        if m:
            return m.start()
    return -1


def extract_stage_label(context: str, fallback: str = "", end_str: str = "") -> str:
    """从阶段上下文中提取简短可读的阶段/子活动名称（优先贴近截止日期前的标题）。"""
    txt = _clean_excerpt_text(context)
    if not txt:
        return fallback
    end_pos = _find_end_pos_in_text(txt, end_str)
    scoped = txt[:end_pos + 16] if end_pos > 0 else txt

    # 1) 优先看紧贴截止时间前 40 字的明确阶段词（处理「整体活动时间 / 紊乱爆发期」并存）
    stage_kw_re = (
        r"(预约阶段|名单公布|游玩阶段|畅行券权益|「畅行券」权益说明"
        r"|投稿征集阶段|作品投稿期|紊乱爆发期|整体活动时间|开奖时间|领取时间)"
    )
    near_left = txt[max(0, end_pos - 48):end_pos + 4] if end_pos > 0 else scoped
    named = re.findall(stage_kw_re, near_left) or re.findall(stage_kw_re, scoped)
    if named:
        return named[-1].replace("「畅行券」权益说明", "畅行券权益")

    # 2) 优先识别「末日幻影•兵锋仙客 / 虚构叙事•… / 混沌回忆•…」类玩法名
    mode_hits = re.findall(
        r"(?:末日幻影|虚构叙事|混沌回忆)\s*[·•]\s*[\u4e00-\u9fa5A-Za-z0-9]{1,10}",
        scoped,
    )
    if mode_hits:
        return mode_hits[-1].strip()

    # 3) 其次看 ■ / ▌ / [活动名] / • 标题（高置信度小节标记）
    high_conf_pats = (
        re.compile(r"▌\s*([^\s●•\n]{2,18})"),
        re.compile(r"■\s*([^\s●•\n]{2,18})"),
        re.compile(r"\[([^\]]{2,16})\](?:七日签到|休闲|限时|版本)?活动"),
        re.compile(r"•\s*([\u4e00-\u9fa5「」：:·•！!]{2,16})"),
    )
    for pat in high_conf_pats:
        hits = []
        for m in pat.finditer(scoped):
            lbl = m.group(1).strip(" ：:●•▌■【】[]")
            if lbl and lbl not in _STAGE_SKIP_WORDS and not lbl.startswith(_STAGE_PROSE_PREFIXES):
                hits.append(lbl)
        if hits:
            return hits[-1]

    return fallback


def is_noise_activity(item: Dict[str, Any]) -> bool:
    """是否属于礼包上架 / 米游币兑换 / 展示视频等非玩法噪音帖。"""
    title = str((item or {}).get("title") or "")
    return bool(_NOISE_TITLE_RE.search(title))


def _activity_group_key(item: Dict[str, Any]) -> tuple:
    """同公告同活动聚合键：游戏 + 标题 + [活动名]（有独立文章链接时含链接）。

    同一篇公告按 [活动名] 拆出的活动 activity_name 不同 → 各自独立成卡；
    无 activity_name 的来源（米游社/异环等）仍按整篇公告聚合多阶段。
    """
    game = str((item or {}).get("game") or "").strip()
    title = str((item or {}).get("title") or "").strip()
    url = str((item or {}).get("url") or "").strip()
    act_name = str((item or {}).get("activity_name") or "").strip()
    if url and url not in _GENERIC_GROUP_URLS:
        return (game, url, title, act_name)
    return (game, "", title, act_name)


def group_activities(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """将同一篇公告拆出的多个时间段合并为一条，阶段列表挂在 stages 字段。

    规则：
    - 分组键含 activity_name：同一公告按 [活动名] 拆出的不同活动各自成组，
      无 activity_name 的来源（米游社/异环等）仍按整篇公告聚合；
    - 组内按 (end, start) 升序排列，去掉完全相同的 (start, end) 重复阶段
      （同一对时刻估算/官方并存时优先官方那条）；
    - 顶层 key/start/end/context/stage_label 取首个未忽略阶段（全忽略时取首个）；
    - end_estimated（终末地按均值估算的预计截止）随阶段与顶层一并下发；
    - is_ignored 仅当组内所有阶段均已忽略时为 True，便于忽略阶段 1 后自动推进阶段 2。
    """
    buckets: Dict[tuple, List[Dict[str, Any]]] = {}
    order: List[tuple] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        gk = _activity_group_key(raw)
        if gk not in buckets:
            buckets[gk] = []
            order.append(gk)
        buckets[gk].append(raw)

    grouped: List[Dict[str, Any]] = []
    for gk in order:
        raw_list = buckets[gk]
        dedup: Dict[tuple, Dict[str, Any]] = {}
        for row in raw_list:
            pair = (str(row.get("start") or ""), str(row.get("end") or ""))
            prev = dedup.get(pair)
            replace = (
                prev is None
                or (row.get("is_ignored") is False and prev.get("is_ignored"))
                or (not prev.get("is_ignored") and not row.get("is_ignored")
                    and prev.get("end_estimated") and not row.get("end_estimated"))
            )
            if replace:
                dedup[pair] = row
        sorted_rows = sorted(
            dedup.values(),
            key=lambda r: (str(r.get("end") or "9999"), str(r.get("start") or "9999")),
        )
        stages: List[Dict[str, Any]] = []
        used_labels: Dict[str, int] = {}
        for idx, row in enumerate(sorted_rows, 1):
            base_lbl = str(row.get("stage_label") or "").strip() or extract_stage_label(
                str(row.get("context") or ""),
                fallback=f"阶段 {idx}" if len(sorted_rows) > 1 else "",
                end_str=str(row.get("end") or ""),
            )
            if base_lbl:
                cnt = used_labels.get(base_lbl, 0) + 1
                used_labels[base_lbl] = cnt
                lbl = f"{base_lbl} ({cnt})" if cnt > 1 else base_lbl
            else:
                lbl = ""
            stages.append({
                "key": str(row.get("key") or activity_key(row)),
                "start": str(row.get("start") or ""),
                "end": str(row.get("end") or ""),
                "context": _clean_excerpt_text(str(row.get("context") or "")),
                "stage_label": lbl,
                "is_ignored": bool(row.get("is_ignored", False)),
                "end_estimated": bool(row.get("end_estimated", False)),
            })
        active_stages = [s for s in stages if not s["is_ignored"]]
        primary = active_stages[0] if active_stages else stages[0]
        base = dict(sorted_rows[0])
        base["key"] = primary["key"]
        base["start"] = primary["start"]
        base["end"] = primary["end"]
        base["context"] = primary["context"]
        base["stage_label"] = primary["stage_label"]
        base["end_estimated"] = primary["end_estimated"]
        base["source_label"] = str(base.get("source_label") or source_label(base.get("source")))
        base["is_ignored"] = not bool(active_stages)
        base["stages"] = stages
        base["stage_count"] = len(stages)
        base["active_stage_count"] = len(active_stages)
        base["all_keys"] = [s["key"] for s in stages]
        grouped.append(base)

    grouped.sort(key=lambda a: (str(a.get("end") or "9999"), str(a.get("start") or "9999")))
    return grouped


def _atomic_write_json(path, payload: Dict[str, Any], label: str) -> bool:
    """原子写盘 JSON，遵守测试进程拒写生产数据目录与属主归还约定。"""
    if is_test_process() and is_production_data_path(path):
        logger.debug("[Activities] 测试进程跳过写入生产文件: %s", path)
        return False
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        ensure_owner_full_control(path)
        return True
    except OSError as exc:
        logger.warning("[Activities] %s写入失败: %s", label, exc)
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        return False


def fetch_all(force: bool = False, today: Optional[datetime] = None,
              skip_fresh_games: bool = False) -> Dict[str, Any]:
    """抓取游戏活动并写缓存（阻塞数分钟，调用方必须放后台线程）。

    force=False 时缓存新鲜（≤CACHE_FRESH_HOURS）直接返回缓存，不联网。
    skip_fresh_games=True 时启用智能补抓：按游戏跳过新鲜期内已成功源（米游社 24h、
    其他 48h），并优先抓取从未成功或最久未成功的米游社游戏。
    任何游戏的抓取失败不影响其他游戏（结果里 sources 标记失败原因）。
    """
    today = today or datetime.now()
    with _FETCH_LOCK:
        return _fetch_all_unlocked(force, today, skip_fresh_games=skip_fresh_games)


def load_cache() -> Optional[Dict[str, Any]]:
    """读取本地缓存文档；缺失或损坏返回 None（损坏时顺手删掉坏文件）。"""
    try:
        if not GAME_ACTIVITIES_CACHE.exists():
            return None
        return json.loads(GAME_ACTIVITIES_CACHE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("[Activities] 活动缓存读取失败，忽略: %s", exc)
        if not (is_test_process() and is_production_data_path(GAME_ACTIVITIES_CACHE)):
            with contextlib.suppress(OSError):
                GAME_ACTIVITIES_CACHE.unlink(missing_ok=True)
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
    """从缓存文档里挑出将在 hours 小时内截止的活动。"""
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


def activity_key(item: Dict[str, Any]) -> str:
    """生成活动唯一稳定键（与 fetch_all 去重五元组一一对应）。"""
    game = str((item or {}).get("game") or "").strip()
    title = str((item or {}).get("title") or "").strip()
    act_name = str((item or {}).get("activity_name") or "").strip()
    start = str((item or {}).get("start") or "").strip()
    end = str((item or {}).get("end") or "").strip()
    raw = f"{game}\u001f{title}\u001f{act_name}\u001f{start}\u001f{end}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def is_community_activity(item: Dict[str, Any]) -> bool:
    """是否属于社区有奖征集 / 话题讨论类帖子（供过滤开关使用）。"""
    title = str((item or {}).get("title") or "")
    return bool(_COMMUNITY_TITLE_RE.search(title))


def _clamp_remind_days(days: Any) -> int:
    try:
        val = int(days)
    except (TypeError, ValueError):
        return DEFAULT_REMIND_DAYS
    return max(MIN_REMIND_DAYS, min(MAX_REMIND_DAYS, val))


def _default_reminder_state() -> Dict[str, Any]:
    return {
        "remind_days": DEFAULT_REMIND_DAYS,
        "exclude_community": True,
        "exclude_noise": True,
        "ignored": {},
        "snoozed_date": "",
        "snoozed_keys": [],
        "snoozed_urgent_keys": [],
    }


def _normalize_reminder_state(raw: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now()
    base = _default_reminder_state()
    if not isinstance(raw, dict):
        return base
    base["remind_days"] = _clamp_remind_days(raw.get("remind_days"))
    base["exclude_community"] = bool(raw.get("exclude_community", True))
    base["exclude_noise"] = bool(raw.get("exclude_noise", True))
    base["snoozed_date"] = str(raw.get("snoozed_date") or "")[:10]
    base["snoozed_keys"] = [str(k) for k in (raw.get("snoozed_keys") or []) if str(k)]
    base["snoozed_urgent_keys"] = [
        str(k) for k in (raw.get("snoozed_urgent_keys") or []) if str(k)
    ]

    # 过期超过 2 天的忽略记录自动清理，防止状态文件无限膨胀
    prune_before = now - timedelta(days=2)
    ignored_out: Dict[str, Dict[str, str]] = {}
    raw_ignored = raw.get("ignored")
    if isinstance(raw_ignored, dict):
        for k, meta in raw_ignored.items():
            key = str(k or "").strip()
            if not key or not isinstance(meta, dict):
                continue
            end_str = str(meta.get("end") or "").strip()
            if end_str:
                try:
                    if datetime.strptime(end_str, "%Y-%m-%d %H:%M") < prune_before:
                        continue
                except ValueError:
                    pass
            ignored_out[key] = {
                "game": str(meta.get("game") or ""),
                "title": str(meta.get("title") or ""),
                "end": end_str,
                "ignored_at": str(meta.get("ignored_at") or ""),
            }
    base["ignored"] = ignored_out
    return base


def load_reminder_state(now: Optional[datetime] = None) -> Dict[str, Any]:
    """读取提醒偏好、单条忽略列表与今日已阅标记。"""
    with _STATE_LOCK:
        if not GAME_ACTIVITIES_STATE_FILE.exists():
            return _default_reminder_state()
        try:
            raw = json.loads(GAME_ACTIVITIES_STATE_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("[Activities] 提醒状态读取失败，回退默认: %s", exc)
            return _default_reminder_state()
        return _normalize_reminder_state(raw, now=now)


def save_reminder_state(state: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """归一化并原子写入提醒状态文件。"""
    with _STATE_LOCK:
        normalized = _normalize_reminder_state(state, now=now)
        _atomic_write_json(GAME_ACTIVITIES_STATE_FILE, normalized, "活动提醒状态")
        return normalized


def set_reminder_preferences(
    remind_days: Optional[int] = None,
    exclude_community: Optional[bool] = None,
    exclude_noise: Optional[bool] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """更新提醒天数、社区帖或商业噪音过滤开关。"""
    with _STATE_LOCK:
        st = load_reminder_state(now=now)
        if remind_days is not None:
            st["remind_days"] = _clamp_remind_days(remind_days)
        if exclude_community is not None:
            st["exclude_community"] = bool(exclude_community)
        if exclude_noise is not None:
            st["exclude_noise"] = bool(exclude_noise)
        return save_reminder_state(st, now=now)


def ignore_activity(item_or_key: Any, doc: Optional[Dict[str, Any]] = None,
                    now: Optional[datetime] = None) -> Dict[str, Any]:
    """将单条活动记为已处理/忽略（不再出现在提醒与角标里）。"""
    now = now or datetime.now()
    with _STATE_LOCK:
        st = load_reminder_state(now=now)
        meta: Dict[str, str] = {}
        if isinstance(item_or_key, dict):
            key = str(item_or_key.get("key") or activity_key(item_or_key))
            meta = {
                "game": str(item_or_key.get("game") or ""),
                "title": str(item_or_key.get("title") or ""),
                "end": str(item_or_key.get("end") or ""),
            }
        else:
            key = str(item_or_key or "").strip()
            src_doc = doc if doc is not None else load_cache()
            for a in (src_doc or {}).get("activities") or []:
                if activity_key(a) == key:
                    meta = {
                        "game": str(a.get("game") or ""),
                        "title": str(a.get("title") or ""),
                        "end": str(a.get("end") or ""),
                    }
                    break
        if not key:
            return st
        st["ignored"][key] = {
            "game": meta.get("game", ""),
            "title": meta.get("title", ""),
            "end": meta.get("end", ""),
            "ignored_at": _iso(now),
        }
        return save_reminder_state(st, now=now)


def unignore_activity(key: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """取消忽略某条活动，使其恢复提醒。"""
    clean = str(key or "").strip()
    with _STATE_LOCK:
        st = load_reminder_state(now=now)
        if clean in st["ignored"]:
            st["ignored"].pop(clean, None)
            return save_reminder_state(st, now=now)
        return st


def clear_ignored_activities(now: Optional[datetime] = None) -> Dict[str, Any]:
    """清空所有已忽略活动记录。"""
    with _STATE_LOCK:
        st = load_reminder_state(now=now)
        if st["ignored"]:
            st["ignored"] = {}
            return save_reminder_state(st, now=now)
        return st


def _format_remaining_label(hours_left: float) -> str:
    if hours_left <= 0:
        return "已截止"
    if hours_left <= URGENT_HOURS:
        return "1 小时内截止" if hours_left < 1.0 else f"{round(hours_left)} 小时后截止"
    return f"{math.ceil(hours_left / 24.0)} 天后截止"


def build_activity_reminder_payload(
    doc: Optional[Dict[str, Any]],
    state: Optional[Dict[str, Any]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """根据活动缓存与用户提醒状态，计算弹窗/角标/横幅/日报共用的临期清单。"""
    now = now or datetime.now()
    st = _normalize_reminder_state(state, now=now) if state is not None else load_reminder_state(now=now)
    remind_days = st["remind_days"]
    exclude_community = st["exclude_community"]
    exclude_noise = st["exclude_noise"]
    ignored = st["ignored"]
    horizon = now + timedelta(days=remind_days)

    raw_candidates: List[Dict[str, Any]] = []
    community_hidden_count = 0
    noise_hidden_count = 0
    for a in (doc or {}).get("activities") or []:
        try:
            end = datetime.strptime(str(a.get("end") or ""), "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        if not (now <= end <= horizon):
            continue
        key = activity_key(a)
        if key in ignored:
            continue
        community = is_community_activity(a)
        if exclude_community and community:
            community_hidden_count += 1
            continue
        noise = is_noise_activity(a)
        if exclude_noise and noise:
            noise_hidden_count += 1
            continue
        raw_candidates.append({
            **a,
            "key": key,
            "is_community": community,
            "is_noise": noise,
            "is_ignored": False,
        })

    # 同公告多阶段只提醒最早临期那一阶段，避免同一篇帖子在角标/弹窗里刷屏
    grouped_candidates = group_activities(raw_candidates)
    items: List[Dict[str, Any]] = []
    for g in grouped_candidates:
        end = datetime.strptime(str(g.get("end") or ""), "%Y-%m-%d %H:%M")
        hours_left = (end - now).total_seconds() / 3600.0
        tier = "urgent" if hours_left <= URGENT_HOURS else "soon"
        items.append({
            "key": g["key"],
            "game": str(g.get("game") or ""),
            "title": str(g.get("title") or ""),
            "activity_name": str(g.get("activity_name") or ""),
            "start": str(g.get("start") or ""),
            "end": str(g.get("end") or ""),
            "url": str(g.get("url") or ""),
            "context": str(g.get("context") or ""),
            "source_label": str(g.get("source_label") or source_label(g.get("source"))),
            "stage_label": str(g.get("stage_label") or ""),
            "stage_count": int(g.get("stage_count") or 1),
            "end_estimated": bool(g.get("end_estimated")),
            "tier": tier,
            "hours_left": round(hours_left, 1),
            "remaining_text": _format_remaining_label(hours_left),
            "is_community": bool(g.get("is_community")),
        })

    items.sort(key=lambda it: (it["end"], it["game"], it["title"]))
    urgent_count = sum(1 for it in items if it["tier"] == "urgent")
    soon_count = len(items) - urgent_count

    today_key = now.strftime("%Y-%m-%d")
    snoozed_today = (st["snoozed_date"] == today_key)
    snoozed_keys = set(st["snoozed_keys"])
    snoozed_urgent = set(st["snoozed_urgent_keys"])
    unacked = [
        it for it in items
        if (not snoozed_today)
        or (it["key"] not in snoozed_keys)
        or (it["tier"] == "urgent" and it["key"] not in snoozed_urgent)
    ]
    should_popup = bool(unacked)
    popup_sig = "|".join(f"{it['key']}:{it['tier']}" for it in items)

    parts = []
    if urgent_count > 0:
        parts.append(f"{urgent_count} 项 24h 内截止")
    if soon_count > 0:
        parts.append(f"{soon_count} 项 {remind_days} 天内截止")
    summary_text = "、".join(parts)
    if items:
        first = items[0]
        label = first["title"]
        if first.get("activity_name"):
            label = f"{first['activity_name']}·{label}"
        summary_text += f"（最近：{first['game']}「{label[:14]}」{first['remaining_text']}）"

    return {
        "remind_days": remind_days,
        "exclude_community": exclude_community,
        "exclude_noise": exclude_noise,
        "total_alert_count": len(items),
        "urgent_count": urgent_count,
        "soon_count": soon_count,
        "snoozed_today": snoozed_today,
        "should_popup": should_popup,
        "popup_sig": popup_sig,
        "ignored_count": len(ignored),
        "community_hidden_count": community_hidden_count,
        "noise_hidden_count": noise_hidden_count,
        "fetched_at": str((doc or {}).get("fetched_at") or ""),
        "summary_text": summary_text,
        "items": items,
    }


def snooze_reminder_today(doc: Optional[Dict[str, Any]] = None,
                          now: Optional[datetime] = None) -> Dict[str, Any]:
    """将当前所有临期活动标记为「今日已阅」（次日或跨入 24h 紧急期再弹）。"""
    now = now or datetime.now()
    src_doc = doc if doc is not None else load_cache()
    with _STATE_LOCK:
        st = load_reminder_state(now=now)
        payload = build_activity_reminder_payload(src_doc, state=st, now=now)
        st["snoozed_date"] = now.strftime("%Y-%m-%d")
        st["snoozed_keys"] = [it["key"] for it in payload["items"]]
        st["snoozed_urgent_keys"] = [
            it["key"] for it in payload["items"] if it["tier"] == "urgent"
        ]
        return save_reminder_state(st, now=now)


def enrich_activities_doc(
    doc: Optional[Dict[str, Any]],
    state: Optional[Dict[str, Any]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """为 QML 视图补充活动 key、中文来源、阶段聚合、过滤标记与提醒配置，不改动磁盘缓存。"""
    now = now or datetime.now()
    st = _normalize_reminder_state(state, now=now) if state is not None else load_reminder_state(now=now)
    base_doc = dict(doc or {})
    ignored = st["ignored"]
    enriched_raw: List[Dict[str, Any]] = []
    for a in base_doc.get("activities") or []:
        if not isinstance(a, dict):
            continue
        item = dict(a)
        key = activity_key(item)
        item["key"] = key
        item["context"] = _clean_excerpt_text(str(item.get("context") or ""))
        item["source_label"] = source_label(item.get("source"))
        item["is_community"] = is_community_activity(item)
        item["is_noise"] = is_noise_activity(item)
        item["is_ignored"] = key in ignored
        enriched_raw.append(item)
    base_doc["raw_activity_count"] = len(enriched_raw)
    base_doc["activities"] = group_activities(enriched_raw)
    base_doc["reminder_config"] = {
        "remind_days": st["remind_days"],
        "exclude_community": st["exclude_community"],
        "exclude_noise": st["exclude_noise"],
    }
    base_doc["ignored_items"] = sorted(
        [{"key": k, **v} for k, v in ignored.items()],
        key=lambda x: (str(x.get("end") or "9999"), str(x.get("game") or ""), str(x.get("title") or "")),
    )
    return base_doc
