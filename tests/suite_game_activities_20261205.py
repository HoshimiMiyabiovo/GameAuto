# -*- coding: utf-8 -*-
"""活动提醒功能回归（2026-12-05）。

覆盖 services/game_activities.py（时间解析/缓存/聚合隔离/紧急过滤）与
ActivitiesView.qml 的接线（Main.qml 菜单/Loader/桥接信号）。

跑法：.venv\\Scripts\\python.exe tests\\suite_game_activities_20261205.py
QML 部分自设 QT_QPA_PLATFORM=offscreen，不弹窗；网络相关全部打桩，离线可跑。
"""

import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
# tests/ 目录入路径 + 装 mkdtemp 权限垫片（沙箱 DACL 假红，见 suite_sandbox_temp_shim_20261122）
sys.path.insert(0, str(PROJECT_ROOT / "tests"))
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _run_endfield_checks(today):
    """[1d] 终末地 fetch_endfield（bulletin 详情正文罐头；cid 全假值）。"""
    from game_auto.services import game_activities as ga

    print("[1d] 终末地 fetch_endfield（bulletin 详情正文罐头）")

    class _FakeEfResp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeEfClient:
        """列表接口返回罐头条目，详情接口按 cid 返回正文 HTML 或抛错。"""

        def __init__(self, items, details):
            self._items = items
            self._details = details
            self.calls = []

        def get(self, url, params=None, headers=None):
            p = dict(params or {})
            self.calls.append((url, p))
            if url == ga.ENDFIELD_BULLETIN_API:
                page = int(p.get("page") or 1)
                return _FakeEfResp({"code": 0, "data": {
                    "list": self._items if page == 1 else []}})
            m = re.search(r"/api/bulletin/(\d+)$", url)
            if m:
                val = self._details.get(m.group(1))
                if isinstance(val, Exception):
                    raise val
                return _FakeEfResp(val if val is not None else {"code": 0, "data": {}})
            raise AssertionError(f"unexpected url: {url}")

    def _ef_item(cid, title, days_ago, brief=""):
        return {"cid": cid, "title": title, "brief": brief,
                "displayTime": int((today - timedelta(days=days_ago)).timestamp())}

    ef_items = [
        # brief 截断（到「版本更新维护前」没有截止日期），详情正文有完整时间对
        _ef_item("9001", "「详情正文」活动说明", 2,
                 "「详情正文」活动说明▼//活动时间2026/12/20 12:00（服务器时间） - 版本更新维护前"),
        # 详情接口异常 → 回退 brief 解析
        _ef_item("9002", "「详情失败」回退摘要", 3,
                 "活动时间：2026/12/25 10:00 - 2027/01/02 23:59"),
        # 45 天外 → 不拉详情、无条目
        _ef_item("9003", "「超窗旧活动」", 50,
                 "活动时间：2026/11/01 10:00 - 2027/01/10 23:59"),
        # 详情正文只有图片 → 无条目
        _ef_item("9004", "「纯图公告」", 1, "只有文字，没有时间"),
        # brief 与详情正文时间对不一致 → 以详情正文为准（中文「至」无空格写法）
        _ef_item("9005", "「正文优先」活动", 4,
                 "活动时间：2026/12/01 00:00 - 2027/01/01 00:00"),
    ]
    ef_details = {
        "9001": {"code": 0, "data": {"data":
                 "<p>活动时间</p><p>2026/12/20 12:00（服务器时间） - 2027/01/05 04:00</p>"}},
        "9002": RuntimeError("详情接口 500（桩）"),
        "9004": {"code": 0, "data": {"data":
                 '<p><img src="https://web.hycdn.cn/fake.png"></p>'}},
        "9005": {"code": 0, "data": {"data":
                 "<p>开放时间</p><p>2026年12月22日4:00至2027年1月3日4:00（服务器时间）</p>"}},
    }
    ef = _FakeEfClient(ef_items, ef_details)
    with mock.patch.object(ga.time, "sleep", lambda *_a, **_k: None):
        ef_rows = ga.fetch_endfield(ef, today)

    def _ef_row(prefix):
        return [r for r in ef_rows if r["title"].startswith(prefix)]

    check("终末地详情正文提取时间对",
          len(_ef_row("「详情正文」")) == 1
          and _ef_row("「详情正文」")[0]["start"] == "2026-12-20 12:00"
          and _ef_row("「详情正文」")[0]["end"] == "2027-01-05 04:00",
          f"got {ef_rows}")
    check("终末地详情失败回退 brief",
          len(_ef_row("「详情失败」")) == 1
          and _ef_row("「详情失败」")[0]["end"] == "2027-01-02 23:59",
          f"got {ef_rows}")
    check("终末地详情正文优先于 brief（中文至无空格）",
          len(_ef_row("「正文优先」")) == 1
          and _ef_row("「正文优先」")[0]["start"] == "2026-12-22 04:00"
          and _ef_row("「正文优先」")[0]["end"] == "2027-01-03 04:00",
          f"got {ef_rows}")
    check("终末地 45 天外与纯图公告无条目",
          not _ef_row("「超窗旧活动」") and not _ef_row("「纯图公告」"),
          f"got {ef_rows}")
    check("终末地条目字段（game/source/url）",
          all(r["game"] == "终末地" and r["source"] == "endfield_official"
              and r["url"].startswith("https://endfield.hypergryph.com/news/detail/")
              for r in ef_rows),
          f"got {ef_rows}")
    detail_cids = [u.rsplit("/", 1)[-1] for u, _ in ef.calls
                   if u != ga.ENDFIELD_BULLETIN_API]
    check("终末地只对 45 天内条目拉详情",
          detail_cids == ["9001", "9002", "9004", "9005"], f"got {detail_cids}")
    check("终末地详情请求带 code=endfield_web",
          all(p.get("code") == "endfield_web" and p.get("lang") == "zh-cn"
              for u, p in ef.calls if u != ga.ENDFIELD_BULLETIN_API),
          f"got {ef.calls}")


def main():
    today = datetime(2026, 12, 5, 16, 0, 0)

    from game_auto.services import game_activities as ga

    # ── 1) 时间区间解析（罐头：文本来自真实公告风格，时间为编造值）──
    print("[1] 时间区间解析")
    cases = [
        ("米游社标准区间", "整体活动时间： 2026/11/30 10:00 ~ 2026/12/14 03:59", 1, "2026-12-14 03:59"),
        ("中文月日带年", "活动时间： 2026年12月4日-2026年12月6日23:59", 1, "2026-12-06 23:59"),
        ("版本更新后起点", "活动时间 / 3.4版本更新后~2027/01/12 03:59（服务器时间）", 1, "2027-01-12 03:59"),
        ("跨年中文区间", "领取时间：2026年12月5日 10:00 ~ 2027年1月6日 03:49", 1, "2027-01-06 03:49"),
        ("双倍掉落区间", "▌活动时间 2026/11/23 04:00 - 2026/12/07 03:59", 1, "2026-12-07 03:59"),
        ("中文至无空格", "「每周事务」将于2027年1月11日4:00至2027年2月22日4:00（服务器时间）开放限时活动", 1, "2027-02-22 04:00"),
    ]
    for name, text, n, end_prefix in cases:
        r = ga._extract_future(text, today)
        check(name, len(r) == n and r and r[0]["end"].startswith(end_prefix),
              f"got {[(x['start'], x['end']) for x in r]}")

    check("已过期区间被过滤",
          ga._extract_future("活动时间：2026/10/01 10:00 ~ 2026/11/05 23:59", today) == [])
    check("无时间文本返回空",
          ga._extract_future("亲爱的旅行者，活动详情请看图片。", today) == [])

    # ── 1b) 异环 fetch_nte（塔吉多官方流罐头，游标翻页；postId 全假值）──
    print("[1b] 异环 fetch_nte（塔吉多罐头）")

    class _FakeResp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self._payload

    def _nte_post(pid, content, days_ago, imgs=0):
        return {"post": {
            "postId": pid,
            "content": content,
            "createTime": int((today - timedelta(days=days_ago)).timestamp() * 1000),
            "images": [{"url": "https://bbs-upload.tajiduo.com/x.jpg"}] * imgs,
        }}

    page0 = {
        "retcode": 0, "msg": "ok",
        "data": {
            "hasMore": True,
            "version": "1790000000000",
            "posts": [
                # 开放式区间（版本更新后起点）→ start 为空
                _nte_post(550001,
                          "「电子人之梦」限定棋盘即将开启！\n活动时间：1.6版本更新后~2027/01/12 05:59",
                          days_ago=1),
                # 标准区间 + 首行当标题
                _nte_post(550002,
                          "亲爱的乘客，特别路线「云集环线」即将开放\n"
                          "2026/11/27 5:00:00 - 2026/12/20 4:59",
                          days_ago=2, imgs=1),
                # 纯图片短帖 → 提不到时间，无条目
                _nte_post(550003, "\n[图片]\n[图片]\n", days_ago=1, imgs=2),
            ],
        },
    }
    page1 = {
        "retcode": 0, "msg": "ok",
        "data": {
            "hasMore": False,
            "posts": [
                # 跨页重复帖（游标语义下偶发）→ 去重
                _nte_post(550001, page0["data"]["posts"][0]["post"]["content"], days_ago=1),
                # 发布时间 50 天前但截止时间在未来 → 按 createTime 过滤
                _nte_post(550004,
                          "老活动 2026/11/01 10:00 - 2027/02/01 23:59",
                          days_ago=50),
                # 无年份中文区间（官方帖实测写法）
                _nte_post(550005, "联名活动 12月10日 5:00 - 12月25日 23:59", days_ago=3),
            ],
        },
    }

    class _FakeTajiduoClient:
        """按 version 游标返回罐头页，记录调用参数供断言。"""

        def __init__(self, pages):
            self._pages = pages  # {None: page0, "1790000000000": page1}
            self.calls = []

        def get(self, url, params=None, headers=None):
            p = dict(params or {})
            self.calls.append((url, p))
            key = p.get("version") or None
            return _FakeResp(self._pages.get(key, {"retcode": 0, "data": {}}))

    fake = _FakeTajiduoClient({None: page0, "1790000000000": page1})
    # 日历海报源是独立的生产数据源（由 suite_nte_calendar_source_20261227 覆盖），
    # 这里只验公告流解析，打桩为空避免读到本机 data/cache 或触发联网/OCR。
    from game_auto.services import nte_calendar

    with mock.patch.object(nte_calendar, "calendar_rows", lambda *_a, **_kw: []):
        nte_rows = ga.fetch_nte(fake, today)

    def _row_of(rows, pid_title_prefix):
        return [r for r in rows if r["title"].startswith(pid_title_prefix)]

    check("开放式区间条目（版本更新后起点）",
          len(_row_of(nte_rows, "「电子人之梦」")) == 1
          and _row_of(nte_rows, "「电子人之梦」")[0]["start"] == ""
          and _row_of(nte_rows, "「电子人之梦」")[0]["end"] == "2027-01-12 05:59",
          f"got {nte_rows}")
    check("标准区间条目（标题取首行）",
          len(_row_of(nte_rows, "亲爱的乘客")) == 1
          and _row_of(nte_rows, "亲爱的乘客")[0]["end"] == "2026-12-20 04:59",
          f"got {[r['title'] for r in nte_rows]}")
    check("无年份中文区间条目",
          len(_row_of(nte_rows, "联名活动")) == 1
          and _row_of(nte_rows, "联名活动")[0]["end"] == "2026-12-25 23:59",
          f"got {nte_rows}")
    check("纯图片短帖无条目", all(r["title"] != "" for r in nte_rows))
    check("45 天外帖子被过滤", not _row_of(nte_rows, "老活动"))
    check("跨页重复帖去重", len(nte_rows) == 3, f"got {len(nte_rows)}")
    check("条目字段（game/source/url）",
          all(r["game"] == "异环" and r["source"] == "tajiduo_official"
              and r["url"] == "https://www.tajiduo.com/" for r in nte_rows))
    check("游标翻页：首页不带 version",
          fake.calls[0][0] == f"{ga.TAJIDUO_API}/bbs/api/getUserPostList"
          and fake.calls[0][1].get("uid") == ga.TAJIDUO_OFFICIAL_UID
          and "version" not in fake.calls[0][1],
          f"got {fake.calls[0]}")
    check("游标翻页：第二页带 version 且 hasMore=false 停止",
          fake.calls[1][1].get("version") == "1790000000000" and len(fake.calls) == 2,
          f"got {fake.calls}")

    # 空 data 容错：无 data 字段时返回空列表不炸
    empty = _FakeTajiduoClient({None: {"retcode": 0, "msg": "ok"}})
    with mock.patch.object(nte_calendar, "calendar_rows", lambda *_a, **_kw: []):
        check("空响应容错返回空", ga.fetch_nte(empty, today) == [])

    # ── 1c) 鸣潮 fetch_wuwa（库洛 CMS 罐头 + OCR 桩；articleId 全假值）──
    print("[1c] 鸣潮 fetch_wuwa（库洛 CMS 罐头）")

    class _FakeWuwaResp:
        def __init__(self, payload=None, content=b""):
            self.status_code = 200
            self._payload = payload
            self.content = content

        def raise_for_status(self):
            pass

        def json(self):
            return self._payload

    class _FakeWuwaClient:
        """按 URL 路由罐头：menu / article/<id>.json / 图片字节；记录调用。"""

        def __init__(self, menu, articles, images):
            self._menu = menu
            self._articles = articles
            self._images = images
            self.calls = []

        def get(self, url, params=None, headers=None):
            self.calls.append((url, dict(headers or {})))
            if url.endswith("ArticleMenu.json"):
                return _FakeWuwaResp(payload=self._menu)
            m = re.search(r"article/(\d+)\.json", url)
            if m:
                aid = int(m.group(1))
                return _FakeWuwaResp(payload=self._articles.get(
                    aid, {"articleContent": ""}))
            return _FakeWuwaResp(content=self._images.get(url, b""))

    def _wuwa_item(aid, atype, ct_str, title):
        return {"articleId": aid, "articleType": atype,
                "createTime": ct_str, "articleTitle": title,
                "articleContent": ""}  # menu 自带正文是空壳（实测）

    menu_canned = [
        # type=53 全平台活动：正文只有长图 → OCR 路径
        _wuwa_item(700001, 53, "2026-12-01 10:00:00", "《鸣潮》3.8版本全平台活动开启！（桩）"),
        # type=52 内容说明：正文含时间表 → 主要数据源
        _wuwa_item(700002, 52, "2026-11-30 18:00:00", "「旧梦凋零的百合」3.8版本内容说明（桩）"),
        # type=52 维护预告（未来窗口）
        _wuwa_item(700003, 52, "2026-11-25 09:00:00", "《鸣潮》3.8版本更新维护预告（桩）"),
        # 45 天窗外的活动（cutoff=2026-10-21）→ 不拉
        _wuwa_item(700005, 53, "2026-10-20 09:00:00", "《鸣潮》3.7版本全平台活动开启！（桩）"),
        # type=51 PV → 不拉
        _wuwa_item(700004, 51, "2026-11-09 19:43:28", "《鸣潮》共鸣者PV（桩）"),
    ]
    articles_canned = {
        700001: {"articleId": 700001, "articleTitle": menu_canned[0]["articleTitle"],
                 "articleContent": '<p><img src="https://media-cdn-mingchao.kurogame.com/fake/path-img.jpg"></p>'},
        700002: {"articleId": 700002, "articleTitle": menu_canned[1]["articleTitle"],
                 "articleContent": "<p>✦活动时间：3.8版本更新后 ~ 2026年12月21日11:59</p><br>"
                                   "<p>✦限时活动：2026/12/03 10:00 - 2026/12/17 03:59</p>"},
        700003: {"articleId": 700003, "articleTitle": menu_canned[2]["articleTitle"],
                 "articleContent": "<p>将于2026年12月26日 06:00 - 2026年12月26日 11:00 进行停服维护</p>"},
    }
    images_canned = {"https://media-cdn-mingchao.kurogame.com/fake/path-img.jpg": b"\x89PNG-fake"}

    def _mk_wuwa_client():
        return _FakeWuwaClient(menu_canned, articles_canned, images_canned)

    OCR_STUB_TEXT = "3.8版本创作激励活动开启\n11月12日～12月21日\n11月12日~12月22日"
    with mock.patch.object(ga, "ocr_image_text", return_value=OCR_STUB_TEXT):
        wc = _mk_wuwa_client()
        wuwa_rows = ga.fetch_wuwa(wc, today)

    def _wrow(rows, prefix):
        return [r for r in rows if r["title"].startswith(prefix)]

    check("内容说明文字条目（开放式+标准区间）",
          len(_wrow(wuwa_rows, "「旧梦凋零的百合」")) == 2
          and any(x["end"] == "2026-12-21 11:59" and x["start"] == ""
                  for x in _wrow(wuwa_rows, "「旧梦凋零的百合」"))
          and any(x["end"] == "2026-12-17 03:59"
                  for x in _wrow(wuwa_rows, "「旧梦凋零的百合」")),
          f"got {wuwa_rows}")
    check("维护预告未来窗口条目",
          len(_wrow(wuwa_rows, "《鸣潮》3.8版本更新维护预告")) == 1
          and _wrow(wuwa_rows, "《鸣潮》3.8版本更新维护预告")[0]["end"] == "2026-12-26 11:00",
          f"got {wuwa_rows}")
    check("长图 OCR 条目（宽松区间 23:59）",
          len(_wrow(wuwa_rows, "《鸣潮》3.8版本全平台活动开启")) == 2
          and {x["end"] for x in _wrow(wuwa_rows, "《鸣潮》3.8版本全平台活动开启")}
          == {"2026-12-21 23:59", "2026-12-22 23:59"}
          and {x["source"] for x in _wrow(wuwa_rows, "《鸣潮》3.8版本全平台活动开启")}
          == {"wuwa_cms_ocr"},
          f"got {wuwa_rows}")
    check("条目字段（game/url）",
          all(r["game"] == "鸣潮"
              and r["url"] == ga.WUWA_DETAIL_URL.format(int(re.search(r"detail/(\d+)", r["url"]).group(1)))
              for r in wuwa_rows))
    fetched_articles = {int(m.group(1)) for u, _ in wc.calls
                        for m in [re.search(r"article/(\d+)\.json", u)] if m}
    check("只拉 45 天内 52/53 类文章",
          fetched_articles == {700001, 700002, 700003}, f"got {fetched_articles}")
    check("CMS 请求带库洛 Referer",
          all(h.get("Referer") == ga.WUWA_REFERER for _, h in wc.calls),
          f"got {wc.calls[0]}")

    # OCR 引擎不可用：该篇无条目，其余不受影响
    with mock.patch.object(ga, "ocr_image_text", return_value=""):
        wc2 = _mk_wuwa_client()
        wuwa_rows2 = ga.fetch_wuwa(wc2, today)
    check("OCR 不可用时无 OCR 条目且不炸",
          all(r["source"] != "wuwa_cms_ocr" for r in wuwa_rows2) and len(wuwa_rows2) == 3,
          f"got {len(wuwa_rows2)}")

    # "版本更新后"条目起点为空字符串（QML 显示成「版本更新后」）
    r = ga._extract_future("3.4版本更新后~2027/01/12 03:59", today)
    check("版本更新后条目 start 为空", r and r[0]["start"] == "", f"got {r}")

    # 无年份无时刻宽松区间（鸣潮 OCR 长图实测写法「11月12日～12月21日」）
    r = ga._extract_future("3.8版本创作激励活动开启 11月12日～12月21日", today)
    check("宽松月日区间（截止取 23:59）",
          len(r) == 1 and r[0]["end"] == "2026-12-21 23:59"
          and r[0]["start"] == "2026-11-12 00:00",
          f"got {[(x['start'], x['end']) for x in r]}")
    # 跨年宽松区间（起点落前一年）
    r = ga._extract_future("活动期 12月28日~1月5日，欢迎参与", today)
    check("跨年宽松区间起点归前一年",
          len(r) == 1 and r[0]["end"] == "2027-01-05 23:59"
          and r[0]["start"] == "2026-12-28 00:00",
          f"got {[(x['start'], x['end']) for x in r]}")
    # 带年份带时刻的文本不被宽松正则重复匹配（只有精确条目）
    r = ga._extract_future("2026年12月20日04:00 ~ 2027年01月10日03:59", today)
    check("带时刻文本不产生宽松重复条目", len(r) == 1, f"got {r}")
    # OCR 误读噪声治理：无年份同月日跳年（21→2 误读）不推到明年
    r = ga._extract_future("11月12日~12月2日 创作激励", today)
    check("同月日跳年噪声丢弃", r == [], f"got {r}")
    # 噪声治理不影响真实跨年宽松区间
    r = ga._extract_future("12月28日~1月5日，欢迎参与", today)
    check("跨年宽松区间仍保留", len(r) == 1 and r[0]["end"] == "2027-01-05 23:59", f"got {r}")

    _run_endfield_checks(today)

    # ── 2) 缓存 round-trip（临时文件，不碰生产缓存）──
    print("[2] 缓存读写")
    tmpdir = tempfile.mkdtemp(prefix="ga_activities_suite_", dir=str(PROJECT_ROOT / ".temp"))
    cache_path = Path(tmpdir) / "game_activities.json"
    doc = {
        "fetched_at": "2026-12-05T16:00:00",
        "sources": {"原神": "ok"},
        "activities": [{
            "game": "原神", "title": "测试活动A", "source": "miyoushe",
            "url": "", "start": "2026-11-30 10:00", "end": "2026-12-14 03:59",
            "context": "活动时间 2026/11/30 10:00 ~ 2026/12/14 03:59",
        }],
    }
    cache_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path):
        loaded = ga.load_cache()
        check("缓存回读一致", loaded == doc)
        check("新鲜缓存判定", ga._cache_is_fresh(loaded, today))
        stale = dict(doc)
        stale["fetched_at"] = "2026-12-01T00:00:00"
        check("过期缓存判定", not ga._cache_is_fresh(stale, today))

    # ── 3) fetch_all 失败隔离与排序（各 fetcher 打桩，不联网）──
    print("[3] fetch_all 聚合")
    def _mk_client():
        return mock.MagicMock()

    def fake_ok(name):
        # 截止时间必须相对"真实当前时钟"取未来：_fetch_all_unlocked 的
        # _still_valid 用 datetime.now() 过滤，写死日期会让套件随日历腐烂
        # （2026-12-24 实测：写死 12-20 后本段三条断言全红，与代码改动无关）
        future_end = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d %H:%M")
        return lambda client, t: [{
            "game": name, "title": f"{name}活动", "source": "stub",
            "url": "", "start": "2026-12-01 00:00", "end": future_end,
            "context": "x",
        }]

    def fake_boom(client, t):
        raise RuntimeError("网络风暴（桩）")

    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game",
                           side_effect=lambda client, name, gid, fid, t: fake_ok(name)(client, t)), \
         mock.patch.object(ga, "fetch_nikki", side_effect=fake_boom), \
         mock.patch.object(ga, "fetch_endfield", side_effect=fake_ok("终末地")), \
         mock.patch.object(ga, "fetch_nte", side_effect=fake_ok("异环")), \
         mock.patch.object(ga, "fetch_wuwa", side_effect=fake_ok("鸣潮")):
        result = ga.fetch_all(force=True, today=today)

    check("失败游戏标记 failed", str(result["sources"].get("无限暖暖", "")).startswith("failed"))
    check("成功游戏标记 ok", result["sources"].get("原神") == "ok")
    check("终末地标记 ok", result["sources"].get("终末地") == "ok")
    check("异环标记 ok", result["sources"].get("异环") == "ok")
    check("鸣潮标记 ok", result["sources"].get("鸣潮") == "ok")
    games = [a["game"] for a in result["activities"]]
    check("失败游戏无条目混入", "无限暖暖" not in games, f"got {games}")
    check("异环条目混入聚合", "异环" in games, f"got {games}")
    check("鸣潮条目混入聚合", "鸣潮" in games, f"got {games}")
    check("缓存文件已写盘", cache_path.exists() and json.loads(
        cache_path.read_text(encoding="utf-8"))["fetched_at"] == "2026-12-05T16:00:00")

    # 排序：截止时间升序（最紧急在前）
    ends = [a["end"] for a in result["activities"]]
    check("按截止时间升序", ends == sorted(ends), f"got {ends}")

    # 合并不倒退：上一轮有数据、本轮抓空（风控场景），缓存里旧条目应保留
    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game", side_effect=ga.MiyoushoRiskControl("熔断（桩）")), \
         mock.patch.object(ga, "fetch_nikki", side_effect=fake_boom), \
         mock.patch.object(ga, "fetch_endfield", return_value=[]), \
         mock.patch.object(ga, "fetch_nte", return_value=[]), \
         mock.patch.object(ga, "fetch_wuwa", return_value=[]):
        result2 = ga.fetch_all(force=True, today=today)
    merged_titles = [a["title"] for a in result2["activities"]]
    check("风控轮合并保留旧条目", "原神活动" in merged_titles and "终末地活动" in merged_titles,
          f"got {merged_titles}")
    check("风控轮来源标记", str(result2["sources"].get("原神", "")).startswith("risk-controlled"))

    # ── 4) 24 小时内截止过滤（toast 提醒用）──
    print("[4] 紧急过滤")
    doc2 = {"activities": [
        {"game": "A", "title": "明天截止", "end": "2026-12-06 10:00"},
        {"game": "B", "title": "一周后截止", "end": "2026-12-12 10:00"},
        {"game": "C", "title": "已截止", "end": "2026-12-05 10:00"},
    ]}
    soon = ga.filter_ending_soon(doc2, hours=24.0, now=today)
    check("只保留 24h 内截止", [a["title"] for a in soon] == ["明天截止"],
          f"got {[a['title'] for a in soon]}")

    # ── 5) QML 接线（离屏，真实 UiBridge；不触发网络——
    #    loadGameActivities 走缓存回显分支，需要真实缓存文件存在；
    #    若生产缓存不存在，View 的空态也能验证加载）──
    print("[5] QML 接线（离屏）")
    from PySide6.QtCore import QUrl, qInstallMessageHandler
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtWidgets import QApplication

    qInstallMessageHandler(lambda mode, ctx, msg: None)  # 屏蔽字体等噪声
    app = QApplication.instance() or QApplication(sys.argv)
    from pyhuskarui.husapp import HusApp
    from game_auto.ui.bridge import UiBridge
    from game_auto.ui.theme import apply_tokens_to_engine

    engine = QQmlApplicationEngine()
    HusApp.initialize(engine)
    bridge = UiBridge()
    engine.rootContext().setContextProperty("bridge", bridge)
    apply_tokens_to_engine(engine)
    qml_dir = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
    engine.addImportPath(str(qml_dir))
    engine.load(QUrl.fromLocalFile(str(qml_dir / "Main.qml")))
    root = engine.rootObjects()[0] if engine.rootObjects() else None
    check("Main.qml 加载", root is not None)
    if root is None:
        print("FAILED: QML 没加载起来")
        return 1

    bridge.switchView("activities")

    def ever():
        return bool(root.property("activitiesEverLoaded"))

    end = __import__("time").time() + 6.0
    while __import__("time").time() < end:
        app.processEvents()
        if ever():
            break
    check("activities 视图经 Loader 加载", ever())

    # 切到活动页后 loadGameActivities 被调用（真实 UiBridge）：
    # 断言 gameActivitiesJson 是合法 JSON（无缓存时为 {}）
    payload = json.loads(bridge.gameActivitiesJson or "{}")
    check("gameActivitiesJson 可解析", isinstance(payload, dict))

    engine.deleteLater()
    del engine

    # 收尾：临时目录清理（套件自建，工作区卫生）
    import shutil
    shutil.rmtree(tmpdir, ignore_errors=True)

    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项失败: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
