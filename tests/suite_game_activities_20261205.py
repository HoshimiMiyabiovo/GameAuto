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


def _run_split_merge_checks(ga, tmpdir, today):
    """[3b] 合并键含 start + activity_name：同公告不同活动不互吞、各自成组。"""
    cache_path = Path(tmpdir) / "game_activities_two.json"

    def fake_ok(name):
        end = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d %H:%M")
        return lambda client, t: [{
            "game": name, "title": f"{name}活动", "source": "stub",
            "url": "", "start": "2026-12-01 00:00", "end": end, "context": "x",
        }]

    def _wuwa_two_acts(client, t):
        end = (datetime.now() + timedelta(days=20)).strftime("%Y-%m-%d %H:%M")
        return [
            {"game": "鸣潮", "title": "版本内容说明（桩）", "activity_name": "活动甲",
             "source": "wuwa_cms", "url": ga.WUWA_DETAIL_URL.format(1),
             "start": "2026-12-10 10:00", "end": end, "context": "甲"},
            {"game": "鸣潮", "title": "版本内容说明（桩）", "activity_name": "活动乙",
             "source": "wuwa_cms", "url": ga.WUWA_DETAIL_URL.format(1),
             "start": "2026-12-12 10:00", "end": end, "context": "乙"},
        ]

    # 独立缓存文件：上一段风控轮写了冷却期，同一文件会直接回缓存不再抓
    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game",
                           side_effect=lambda client, name, gid, fid, t: fake_ok(name)(client, t)), \
         mock.patch.object(ga, "fetch_nikki", return_value=[]), \
         mock.patch.object(ga, "fetch_endfield", return_value=[]), \
         mock.patch.object(ga, "fetch_nte", return_value=[]), \
         mock.patch.object(ga, "fetch_wuwa", side_effect=_wuwa_two_acts), \
         mock.patch.object(ga, "fetch_azur_promilia", return_value=[]), \
         mock.patch.object(ga, "fetch_silver_palace", return_value=[]):
        result = ga.fetch_all(force=True, today=today)
    wuwa_rows = [a for a in result["activities"] if a.get("game") == "鸣潮"]
    check("合并键保留同截止不同活动",
          len(wuwa_rows) == 2
          and {a.get("activity_name") for a in wuwa_rows} == {"活动甲", "活动乙"}
          and len({ga.activity_key(a) for a in wuwa_rows}) == 2,
          f"got {wuwa_rows}")
    grouped = ga.group_activities(wuwa_rows)
    check("同公告不同活动各自成组（不再折成一张多阶段卡）",
          len(grouped) == 2 and all(g.get("stage_count") == 1 for g in grouped),
          f"got {grouped}")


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


def _run_endfield_relative_checks(today):
    """[1e] 终末地「版本更新维护前」相对截止换算（罐头，时间为编造值）。"""
    from game_auto.services import game_activities as ga

    print("[1e] 终末地「版本更新维护前」相对截止换算")

    check("相对截止无版本边界时不解析",
          ga._extract_future("活动时间：2026/12/03 12:00（服务器时间） - 版本更新维护前",
                             today) == [])

    boundary = datetime(2027, 1, 7, 4, 0)
    rel_text = (
        "6.「假活动甲」· 活动时间：2026/12/03 12:00（服务器时间） - 版本更新维护前\n"
        "7.「假活动乙」· 活动时间：2026/12/04 12:00 - 下次版本更新维护前\n"
        "· 发放时间：2026/12/01 12:00（服务器时间）- 版本更新维护前\n"
        "· 补偿发放时间：2026/12/02 12:00 - 版本更新维护前"
    )
    r = ga._extract_future(rel_text, today, relative_end=boundary)
    check("相对截止按版本边界换算（含下次/跳过发放时间）",
          len(r) == 2
          and r[0]["start"] == "2026-12-03 12:00" and r[0]["end"] == "2027-01-07 04:00"
          and r[1]["start"] == "2026-12-04 12:00" and r[1]["end"] == "2027-01-07 04:00"
          and all("版本更新维护前" in x["context"] for x in r),
          f"got {r}")
    r = ga._extract_future("活动时间：2026/12/03 12:00 - 版本更新维护前", today,
                           relative_end=datetime(2026, 12, 1, 4, 0))
    check("版本边界早于起点时丢弃", r == [], f"got {r}")

    check("仅研发通讯版本开启日按当日 04:00 换算",
          ga._resolve_endfield_next_update(
              ["更新维护时间 2026/11/25 06:00 - 2026/11/25 12:00（UTC+8）",
               "2.0版本「假版本名」也将于2027年1月7日开启"], today)
          == datetime(2027, 1, 7, 4, 0))
    check("未来维护时间（精确）优先于版本开启日",
          ga._resolve_endfield_next_update(
              ["版本维护时间 2027/01/06 06:00 - 2027/01/06 12:00（UTC+8）",
               "2.0版本「假版本名」也将于2027年1月7日开启"], today)
          == datetime(2027, 1, 6, 6, 0))
    check("没有未来版本信息返回 None",
          ga._resolve_endfield_next_update(
              ["更新维护时间 2026/11/25 06:00 - 2026/11/25 12:00（UTC+8）",
               "活动时间：2026/12/03 12:00 - 版本更新维护前"], today) is None)

    # ── 兜底估算：下一版本公告发布前按「本版本维护日 + 43 天」估算并标预计 ──
    m_prev = datetime(2026, 11, 25, 6, 0)
    check("无官方日期时按上次维护 + 43 天估算（标 estimated）",
          ga._resolve_endfield_entry_boundary(
              datetime(2026, 12, 16, 12, 0), [m_prev], [])
          == (datetime(2027, 1, 7, 6, 0), True))
    check("已有未来维护时刻时用官方值不估算",
          ga._resolve_endfield_entry_boundary(
              datetime(2026, 12, 16, 12, 0), [m_prev, datetime(2027, 1, 7, 6, 0)], [])
          == (datetime(2027, 1, 7, 6, 0), False))
    check("新版本公告发布后的公告按新维护日 + 43 天估算",
          ga._resolve_endfield_entry_boundary(
              datetime(2027, 1, 8, 9, 0), [m_prev, datetime(2027, 1, 7, 6, 0)], [])
          == (datetime(2027, 2, 19, 6, 0), True))
    check("连维护日都没有时边界为 None",
          ga._resolve_endfield_entry_boundary(datetime(2026, 12, 16), [], [])
          == (None, False))
    r = ga._extract_future("活动时间：2026/12/04 12:00 - 版本更新维护前", today,
                           relative_end=datetime(2027, 1, 7, 6, 0),
                           relative_estimated=True)
    check("估算相对截止条目带 end_estimated",
          len(r) == 1 and r[0].get("end_estimated") is True, f"got {r}")
    r = ga._extract_future("活动时间：2026/12/04 12:00 - 版本更新维护前", today,
                           relative_end=datetime(2027, 1, 7, 4, 0))
    check("官方相对截止条目不标 end_estimated",
          len(r) == 1 and not r[0].get("end_estimated"), f"got {r}")

    class _FakeEfResp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeEfClient:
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

    base_items = [
        _ef_item("9101", "「假研发通讯」版本前瞻", 2),
        _ef_item("9102", "「假版本说明」活动一览", 5),
    ]
    base_details = {
        "9101": {"code": 0, "data": {"data":
                 "<p>2.0版本「假版本名」也将于2027年1月7日开启</p>"}},
        "9102": {"code": 0, "data": {"data":
                 "<p>开放时间：2026/12/03 12:00（服务器时间） - 版本更新维护前</p>"
                 "<p>· 发放时间：2026/12/01 12:00（服务器时间）- 版本更新维护前</p>"}},
    }
    with mock.patch.object(ga.time, "sleep", lambda *_a, **_k: None):
        rows_day = ga.fetch_endfield(_FakeEfClient(base_items, base_details), today)
    rel_rows = [r for r in rows_day if r["title"] == "「假版本说明」活动一览"]
    check("终末地相对截止按研发通讯开启日换算、发放时间不算活动",
          len(rel_rows) == 1
          and rel_rows[0]["start"] == "2026-12-03 12:00"
          and rel_rows[0]["end"] == "2027-01-07 04:00"
          and "版本更新维护前" in rel_rows[0]["context"]
          and not [r for r in rows_day if r["title"].startswith("「假研发通讯」")],
          f"got {rows_day}")

    maint_items = base_items + [_ef_item("9103", "「假维护预告」版本预下载", 1)]
    maint_details = dict(base_details)
    maint_details["9103"] = {"code": 0, "data": {"data":
                             "<p>版本维护时间 2027/01/06 06:00 - 2027/01/06 12:00（UTC+8）</p>"}}
    with mock.patch.object(ga.time, "sleep", lambda *_a, **_k: None):
        rows_maint = ga.fetch_endfield(_FakeEfClient(maint_items, maint_details), today)
    maint_rows = [r for r in rows_maint if r["title"] == "「假版本说明」活动一览"]
    check("终末地相对截止改用未来维护时间（精确时刻）",
          len(maint_rows) == 1 and maint_rows[0]["end"] == "2027-01-06 06:00",
          f"got {rows_maint}")

    detail_cids = []
    ef_client = _FakeEfClient(maint_items, maint_details)
    with mock.patch.object(ga.time, "sleep", lambda *_a, **_k: None):
        ga.fetch_endfield(ef_client, today)
    detail_cids = [u.rsplit("/", 1)[-1] for u, _ in ef_client.calls
                   if u != ga.ENDFIELD_BULLETIN_API]
    check("相对截止改造后仍只对 45 天内条目拉详情",
          detail_cids == ["9101", "9102", "9103"], f"got {detail_cids}")

    # 兜底估算端到端：窗内只有本版本维护说明（无下个版本公告）→ 维护日 + 43 天
    est_items = [
        _ef_item("9104", "「假维护说明」当前版本", 10),
        _ef_item("9105", "「假分拣活动」相对截止", 3),
    ]
    est_details = {
        "9104": {"code": 0, "data": {"data":
                 "<p>更新维护时间 2026/11/25 06:00 - 2026/11/25 12:00（UTC+8）</p>"}},
        "9105": {"code": 0, "data": {"data":
                 "<p>活动时间：2026/12/03 12:00（服务器时间） - 版本更新维护前</p>"
                 "<p>· 发放时间：2026/12/01 12:00（服务器时间）- 版本更新维护前</p>"}},
    }
    with mock.patch.object(ga.time, "sleep", lambda *_a, **_k: None):
        rows_est = ga.fetch_endfield(_FakeEfClient(est_items, est_details), today)
    est_rows = [r for r in rows_est if r["title"] == "「假分拣活动」相对截止"]
    check("终末地无新版本公告时按维护日 + 43 天估算并标预计",
          len(est_rows) == 1
          and est_rows[0]["end"] == "2027-01-07 06:00"
          and est_rows[0].get("end_estimated") is True
          and "版本更新维护前" in est_rows[0]["context"],
          f"got {rows_est}")

    est_open_items = est_items + [_ef_item("9106", "「假研发通讯」版本前瞻", 1)]
    est_open_details = dict(est_details)
    est_open_details["9106"] = {"code": 0, "data": {"data":
                              "<p>2.0版本「假版本名」也将于2027年1月7日开启</p>"}}
    with mock.patch.object(ga.time, "sleep", lambda *_a, **_k: None):
        rows_open = ga.fetch_endfield(_FakeEfClient(est_open_items, est_open_details), today)
    open_rows = [r for r in rows_open if r["title"] == "「假分拣活动」相对截止"]
    check("终末地官方版本开启日出现后改用确切日期且不标预计",
          len(open_rows) == 1
          and open_rows[0]["end"] == "2027-01-07 04:00"
          and not open_rows[0].get("end_estimated"),
          f"got {rows_open}")

    grouped_est = ga.group_activities([
        {"game": "终末地", "title": "「假分拣活动」", "url": "https://x/fake",
         "start": "2026-12-03 12:00", "end": "2027-01-07 06:00",
         "context": "x", "end_estimated": True},
    ])
    check("阶段聚合下发 end_estimated",
          len(grouped_est) == 1 and grouped_est[0].get("end_estimated") is True
          and grouped_est[0]["stages"][0].get("end_estimated") is True,
          f"got {grouped_est}")


def _run_nikki_ocr_checks(today):
    """[1h] 无限暖暖 fetch_nikki 长图 OCR 兜底（详情页/图片全罐头）。"""
    from game_auto.services import game_activities as ga

    print("[1h] 无限暖暖 fetch_nikki（长图 OCR 兜底）")

    class _FakeNikkiResp:
        def __init__(self, payload=None, text="", content=b""):
            self._payload = payload
            self.text = text
            self.content = content

        def json(self):
            return self._payload

    news_html = (
        "<html><body>"
        "<p><strong>「假风物任务」限时风物任务</strong></p><p>活动期间完成委托。</p>"
        "<p><strong>「假逸事任务」限时逸事任务活动</strong></p><p>活动期间参与逸事。</p>"
        "<p><strong>「假出刊玩法」限时玩法</strong></p><p>活动期间帮助报社出刊。</p>"
        "<p><strong>「假永久玩法」玩法</strong></p><p>永久开放玩法。</p>"
        '<img src="https://assets.nuanpaper.com/nikkiweb/_next/static/media/nav.png">'
        '<img src="https://webstatic.papegames.com/act/fake1.png">'
        '<img src="https://webstatic.papegames.com/act/fake2.png">'
        "</body></html>"
    )
    text_html = (
        "<html><body><p>领取时间：2026年12月5日 10:00 ~ 2027年1月6日 03:49（UTC+8）</p>"
        '<img src="https://webstatic.papegames.com/act/should_not_ocr.png">'
        "</body></html>"
    )

    class _FakeNikkiClient:
        def __init__(self):
            self.calls = []

        def get(self, url, params=None, headers=None):
            self.calls.append(url)
            if url.endswith("/api/news"):
                return _FakeNikkiResp(payload={"data": {"allNews": [
                    {"id": 9901, "title": "《无限暖暖》假版本 | 活动说明",
                     "publish_time": today.strftime("%Y-%m-%dT04:00:00.000Z")},
                    {"id": 9902, "title": "《无限暖暖》假领奖公告",
                     "publish_time": today.strftime("%Y-%m-%dT05:00:00.000Z")},
                ]}})
            if url.endswith("/news/9901"):
                return _FakeNikkiResp(text=news_html)
            if url.endswith("/news/9902"):
                return _FakeNikkiResp(text=text_html)
            if "webstatic.papegames.com" in url:
                return _FakeNikkiResp(content=b"fake-image")
            raise AssertionError(f"unexpected url: {url}")

    ocr_pages = [
        "无限暖暖\n活动说明\n限时风物任务「假风物任务\n活动时间：\n"
        "2026年11月6日3.1版本更新后\n2026年12月28日03：49（UTC+8）\n"
        "限时逸事任务活动「假逸事任务\n活动时间\n"
        "2026年11月6日3.1版本更新后\n2026年12月28日03:49（UTC+8）",
        "推演！假出刊玩法\n活动时间：\n2026年11月6日3.1版本更新后一\n"
        "2026年12月28日03:49（UTC+8）\n争锋！！假永久玩法\n活动时间：\n"
        "2026年11月6日3.1版本更新后永久开放",
    ]
    fake = _FakeNikkiClient()
    with mock.patch.object(ga, "ocr_image_text",
                           side_effect=ocr_pages) as ocr_mock:
        rows = ga.fetch_nikki(fake, today)

    ocr_rows = [r for r in rows if r["source"] == "nikki_official_ocr"]
    text_rows = [r for r in rows if r["source"] == "nikki_official"]
    check("暖暖长图 OCR 拆出 3 个限时活动（永久开放不收）",
          len(ocr_rows) == 3
          and [r["activity_name"] for r in ocr_rows]
          == ["假风物任务", "假逸事任务", "假出刊玩法"],
          f"got {ocr_rows}")
    check("暖暖 OCR 区间（版本更新后起点留空、全角冒号容错）",
          all(r["start"] == ""
              and r["end"] == "2026-12-28 03:49"
              and r["game"] == "无限暖暖"
              and r["url"].endswith("/news/9901")
              and ga.source_label(r["source"]) == "无限暖暖官网（长图识别）"
              for r in ocr_rows),
          f"got {ocr_rows}")
    future_rows = ga._extract_nikki_ocr_rows(
        "活动时间：\n2027年1月6日3.1版本更新后\n2027年1月28日03:49（UTC+8）",
        ["假未来活动"], "x", "https://x", today)
    check("暖暖下个版本活动未到开启日不提前上提醒页",
          future_rows == [], f"got {future_rows}")
    check("暖暖正文有时间时不走 OCR，静态导航图不识别",
          len(text_rows) == 1
          and text_rows[0]["end"] == "2027-01-06 03:49"
          and ocr_mock.call_count == 2,
          f"ocr_calls={ocr_mock.call_count} text_rows={text_rows}")

    # OCR 不可用：不炸，只剩正文条目
    fake2 = _FakeNikkiClient()
    with mock.patch.object(ga, "ocr_image_text", return_value=""):
        rows2 = ga.fetch_nikki(fake2, today)
    check("暖暖 OCR 不可用不影响正文条目",
          len(rows2) == 1 and rows2[0]["source"] == "nikki_official",
          f"got {rows2}")

    # 3.0「活动开启提醒」正文版式：破折号分隔符 + 按「活动名」拆条、无重复空起点条目
    sp_text = (
        "「假活动甲」 ● 活动时间：2026年11月27日版本更新后 — 2027年1月6日03:49（UTC+8）"
        " ● 活动规则：说明甲。 "
        "「假活动乙」 ● 活动时间：2026年12月1日04:00 — 2027年1月6日03:49（UTC+8）"
        " ● 活动规则：说明乙。"
    )
    sp_rows = ga._extract_nikki_text_rows(sp_text, "活动开启提醒", "https://x", today)
    check("暖暖活动提醒正文按活动名拆条（em dash 区间）",
          len(sp_rows) == 2
          and [r["activity_name"] for r in sp_rows] == ["假活动甲", "假活动乙"]
          and sp_rows[0]["start"] == "2026-11-27 00:00"
          and sp_rows[1]["start"] == "2026-12-01 04:00"
          and all(r["end"] == "2027-01-06 03:49" for r in sp_rows),
          f"got {sp_rows}")


def _run_azur_checks(today):
    """[1f] 蓝色星原 fetch_azur_promilia（内置公告接口 + 正文页罐头；id/哈希全假值）。"""
    import hashlib

    from game_auto.services import game_activities as ga

    print("[1f] 蓝色星原 fetch_azur_promilia（内置公告接口罐头）")

    class _FakeAzurResp:
        def __init__(self, payload=None, content=b""):
            self.status_code = 200
            self._payload = payload
            self.content = content

        def raise_for_status(self):
            pass

        def json(self):
            return self._payload

    class _FakeAzurClient:
        """post 返回公告列表罐头；get 按正文相对路径返回 HTML 或抛错。"""

        def __init__(self, payload, details):
            self._payload = payload
            self._details = details
            self.post_calls = []
            self.get_calls = []

        def post(self, url, content=None, headers=None):
            self.post_calls.append((url, content, dict(headers or {})))
            return _FakeAzurResp(payload=self._payload)

        def get(self, url, params=None, headers=None):
            self.get_calls.append(url)
            key = url[len(ga.AZUR_DETAIL_BASE):]
            val = self._details.get(key)
            if isinstance(val, Exception):
                raise val
            if isinstance(val, bytes):
                return _FakeAzurResp(content=val)
            return _FakeAzurResp(content=(val or "").encode("utf-8"))

    def _info(iid, title, content, tab=0, hide=False):
        return {"id": iid, "tabId": tab, "hide": hide,
                "meta": [{"title": title, "content": content, "language": "chs"}]}

    payload = {"api": "AnnounceV1", "code": 0, "message": "OK", "data": {"infos": [
        _info(1, "「假活动甲」活动说明", "project-3/announcement/fake1/index.html"),
        _info(2, "「假活动乙」活动说明", "project-3/announcement/fake2/index.html"),
        _info(3, "「假开服活动」活动说明", "project-3/announcement/fake3/index.html"),
        _info(4, "商店上新说明01/01", "project-3/announcement/fake4/index.html"),
        _info(5, "隐藏活动", "project-3/announcement/fake5/index.html", hide=True),
        _info(6, "维护公告", "project-3/announcement/fake6/index.html", tab=1),
        _info(7, "「假纯图公告」", "project-3/announcement/fake7/index.html"),
        _info(8, "「假正文失败」", "project-3/announcement/fake8/index.html"),
    ]}}
    details = {
        "project-3/announcement/fake1/index.html":
            "<p>&lt;mj mj=&#34;bg:1&#34;&gt;「假活动甲」活动说明&lt;/mj&gt;</p>"
            "<p>▶ 活动时间 2027年1月1日 4:00（UTC+8） - 2027年2月16日 3:59（UTC+8）</p>",
        "project-3/announcement/fake2/index.html":
            "<p>▶ 活动时间 2026年12月17日 版本维护后 - 2027年1月5日 3:59（UTC+8）</p>",
        "project-3/announcement/fake3/index.html":
            "<p>▶ 活动时间 2026年11月26日 开服后 - 2027年1月5日 3:59（UTC+8）</p>",
        "project-3/announcement/fake4/index.html":
            "<p>● 折扣时间：2027年1月1日 4:00（UTC+8） - 2027年1月5日 3:59（UTC+8）</p>",
        "project-3/announcement/fake5/index.html":
            "<p>▶ 活动时间 2027年1月1日 4:00（UTC+8） - 2027年2月1日 3:59（UTC+8）</p>",
        "project-3/announcement/fake6/index.html":
            "<p>▶ 活动时间 2027年1月1日 4:00（UTC+8） - 2027年2月1日 3:59（UTC+8）</p>",
        "project-3/announcement/fake7/index.html":
            '<p><img src="project-3/announcement/fake7/x.png"></p>',
        "project-3/announcement/fake8/index.html": RuntimeError("正文 500（桩）"),
    }
    fake = _FakeAzurClient(payload, details)
    with mock.patch.object(ga.time, "sleep", lambda *_a, **_k: None):
        rows = ga.fetch_azur_promilia(fake, today)

    az = {r["title"]: r for r in rows}
    check("蓝色星原正文时间区间（剥 UTC+8 注记后匹配）",
          len(rows) == 3
          and az.get("「假活动甲」活动说明", {}).get("start") == "2027-01-01 04:00"
          and az.get("「假活动甲」活动说明", {}).get("end") == "2027-02-16 03:59",
          f"got {rows}")
    check("蓝色星原「版本维护后」起点落当日 00:00",
          az.get("「假活动乙」活动说明", {}).get("start") == "2026-12-17 00:00"
          and az.get("「假活动乙」活动说明", {}).get("end") == "2027-01-05 03:59",
          f"got {rows}")
    check("蓝色星原「开服后」起点落当日 00:00",
          az.get("「假开服活动」活动说明", {}).get("start") == "2026-11-26 00:00"
          and az.get("「假开服活动」活动说明", {}).get("end") == "2027-01-05 03:59",
          f"got {rows}")
    check("蓝色星原跳过商店上新/隐藏/非活动 tab/纯图/正文失败",
          all(t not in az for t in (
              "商店上新说明01/01", "隐藏活动", "维护公告",
              "「假纯图公告」", "「假正文失败」"))
          and len(fake.get_calls) == 5,
          f"titles={list(az)} get_calls={len(fake.get_calls)}")
    check("蓝色星原条目字段（game/source/url/source_label）",
          all(r["game"] == "蓝色星原：旅谣"
              and r["source"] == "azur_promilia_official"
              and r["url"].startswith(ga.AZUR_DETAIL_BASE)
              and ga.source_label(r["source"]) == "蓝色星原官方公告"
              for r in rows),
          f"got {rows}")

    check("蓝色星原请求体与签名口径",
          len(fake.post_calls) == 1
          and fake.post_calls[0][0] == ga.AZUR_ANNOUNCE_API
          and fake.post_calls[0][1] == json.dumps(
              ga.AZUR_ANNOUNCE_BODY, separators=(",", ":")).encode("utf-8")
          and fake.post_calls[0][2].get("client_sign") == hashlib.sha256(
              (json.dumps(ga.AZUR_ANNOUNCE_BODY, separators=(",", ":"))
               + ga.AZUR_LAUNCH_SECRET).encode("utf-8")).hexdigest()
          and fake.post_calls[0][2].get("User-Agent") == "BestHTTP/2 v2.7.0"
          and ga.AZUR_ANNOUNCE_BODY.get("zoneId") == 22
          and ga.AZUR_ANNOUNCE_BODY.get("serverId") == 3
          and ga.AZUR_ANNOUNCE_BODY.get("channel") == "C000"
          and ga.AZUR_ANNOUNCE_BODY.get("subChannel") == "SC000",
          f"got {fake.post_calls}")

    # 接口错误 / data 缺 infos（参数不对时服务端 code=0 但 data={}）要显式失败
    class _ErrAzurClient:
        def __init__(self, payload):
            self._payload = payload

        def post(self, url, content=None, headers=None):
            return _FakeAzurResp(payload=self._payload)

    err_cases = [
        ("接口 code 非 0 抛错",
         {"api": "AnnounceV1", "code": 150002, "message": "签名错误"}),
        ("data 缺 infos 抛错（参数不对返回空对象）",
         {"api": "AnnounceV1", "code": 0, "message": "OK", "data": {}}),
    ]
    for label, err_payload in err_cases:
        raised = False
        try:
            ga.fetch_azur_promilia(_ErrAzurClient(err_payload), today)
        except RuntimeError:
            raised = True
        check(label, raised)


def _run_silver_palace_checks(today):
    """[1g] 白银之城 fetch_silver_palace（官网 CMS 罐头；id/字段全假值）。"""
    from game_auto.services import game_activities as ga

    print("[1g] 白银之城 fetch_silver_palace（官网 CMS 罐头）")

    class _FakeSpResp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self._payload

    def _sp_item(sid, title, days_ago, category="events"):
        pub = today - timedelta(days=days_ago)
        return {"id": sid, "title": title, "category": category,
                "publish_date": pub.strftime("%Y-%m-%d"),
                "show_time": int(pub.timestamp())}

    list_items = [
        _sp_item("56001", "「假活动甲」活动说明", 1),
        _sp_item("56002", "「假服务器开放」限时独白", 3),
        _sp_item("56003", "「假版本更新后」限时剧目", 2),
        _sp_item("56004", "「假超窗旧活动」", 50),
        _sp_item("56005", "「假纯图公告」", 1),
        _sp_item("56006", "「假正文失败」", 1),
        _sp_item("56007", "「假非活动分类」", 1, category="news"),
    ]
    details = {
        "56001": {"code": 0, "data": {"content":
                  "<p>◇【开放时间】</p><p>◆ 2026年12月31日 4:00:00（服务器时间） ~ "
                  "2027年1月14日 3:59:59（服务器时间）</p>"}},
        "56002": {"code": 0, "data": {"content":
                  "<p>◆ 服务器开放后 ~ 2027年1月4日 11:59:59（服务器时间）</p>"}},
        "56003": {"code": 0, "data": {"content":
                  "<p>◆ 1.0版本更新后 ~ 2027年1月25日5:59:59（UTC+8）</p>"}},
        "56005": {"code": 0, "data": {"content":
                  '<p>版本日历</p><p><img src="https://x/fake.png"></p>'}},
        "56006": RuntimeError("详情 500（桩）"),
    }

    class _FakeSpClient:
        """get 按 news_list / news_detail 路由罐头；记录调用参数。"""

        def __init__(self, items, details):
            self._items = items
            self._details = details
            self.calls = []

        def get(self, url, params=None, headers=None):
            p = dict(params or {})
            self.calls.append((url, p, dict(headers or {})))
            if url.endswith("/home/news_list"):
                return _FakeSpResp({"code": 0, "desc": "ok",
                                    "data": {"list": self._items, "total_page": 1}})
            if url.endswith("/home/news_detail"):
                val = self._details.get(p.get("id"))
                if isinstance(val, Exception):
                    raise val
                return _FakeSpResp(val if val is not None else {"code": 0, "data": {}})
            raise AssertionError(f"unexpected url: {url}")

    fake = _FakeSpClient(list_items, details)
    with mock.patch.object(ga.time, "sleep", lambda *_a, **_k: None):
        rows = ga.fetch_silver_palace(fake, today)

    sp = {r["title"]: r for r in rows}
    check("白银之城正文时间区间（中文带秒 + 服务器时间注记）",
          len(rows) == 3
          and sp.get("「假活动甲」活动说明", {}).get("start") == "2026-12-31 04:00"
          and sp.get("「假活动甲」活动说明", {}).get("end") == "2027-01-14 03:59",
          f"got {rows}")
    check("白银之城「服务器开放后」起点为空",
          sp.get("「假服务器开放」限时独白", {}).get("start") == ""
          and sp.get("「假服务器开放」限时独白", {}).get("end") == "2027-01-04 11:59",
          f"got {rows}")
    check("白银之城「版本更新后」起点为空（UTC+8 注记不影响截止）",
          sp.get("「假版本更新后」限时剧目", {}).get("start") == ""
          and sp.get("「假版本更新后」限时剧目", {}).get("end") == "2027-01-25 05:59",
          f"got {rows}")
    check("白银之城过滤 45 天外/非活动分类/纯图/正文失败",
          all(t not in sp for t in ("「假超窗旧活动」", "「假非活动分类」",
                                    "「假纯图公告」", "「假正文失败」")),
          f"titles={list(sp)}")
    detail_ids = [p.get("id") for u, p, _ in fake.calls
                  if u.endswith("/home/news_detail")]
    check("白银之城只对 45 天内活动拉详情（跳过非 events 分类）",
          detail_ids == ["56001", "56002", "56003", "56005", "56006"],
          f"got {detail_ids}")
    list_calls = [p for u, p, _ in fake.calls if u.endswith("/home/news_list")]
    check("白银之城列表请求参数（lang=zh-cn / type=events / 分页）",
          len(list_calls) == 1
          and list_calls[0].get("lang") == "zh-cn"
          and list_calls[0].get("type") == "events"
          and list_calls[0].get("page") == 1
          and list_calls[0].get("size") == ga.SILVER_PALACE_PAGE_SIZE,
          f"got {list_calls}")
    check("白银之城条目字段（game/source/url/source_label）",
          all(r["game"] == "白银之城"
              and r["source"] == "silver_palace_official"
              and r["url"].startswith("https://silverpalace.leyuansu.com/zh-cn/newsDetail?id=")
              and ga.source_label(r["source"]) == "白银之城官网"
              for r in rows)
          and sp.get("「假活动甲」活动说明", {}).get("url", "").endswith("id=56001"),
          f"got {rows}")
    check("白银之城礼包上新归为噪音",
          ga.is_noise_activity({"title": "特惠礼包上新一览"}) is True)

    class _ErrSpClient:
        def __init__(self, payload):
            self._payload = payload

        def get(self, url, params=None, headers=None):
            return _FakeSpResp(self._payload)

    err_cases = [
        ("接口 code 非 0 抛错", {"code": -403, "desc": "forbidden", "data": ""}),
        ("data 缺失抛错", {"code": 0, "desc": "ok", "data": None}),
    ]
    for label, err_payload in err_cases:
        raised = False
        try:
            ga.fetch_silver_palace(_ErrSpClient(err_payload), today)
        except RuntimeError:
            raised = True
        check(f"白银之城{label}", raised)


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
    check("新鲜窗口：米游社 24h、其余 48h",
          ga._game_fresh_hours("原神") == ga.MIYOUSHO_GAME_FRESH_HOURS
          and ga._game_fresh_hours("鸣潮") == 48.0
          and ga.CACHE_FRESH_HOURS == 48,
          f"got 原神={ga._game_fresh_hours('原神')} 鸣潮={ga._game_fresh_hours('鸣潮')}")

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
                 # 鸣潮版式：活动名 + 说明在前，✦活动时间 在后；两个活动同起止
                 "articleContent": "<p>【版本活动】：</p>"
                                   "<p>[旧梦回廊]休闲活动</p><p>在旧梦里走一圈。</p>"
                                   "<p>✦活动时间：3.8版本更新后 ~ 2026年12月21日11:59</p>"
                                   "<p>[潮音演练]战斗活动</p><p>协同作战，连结共鸣。</p>"
                                   "<p>✦活动时间：2026/12/03 10:00 - 2026/12/17 03:59</p>"
                                   "<p>[回声签到]七日签到活动</p><p>每日登录领取奖励。</p>"
                                   "<p>✦活动时间：2026/12/03 10:00 - 2026/12/17 03:59</p>"},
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

    _wm = _wrow(wuwa_rows, "「旧梦凋零的百合」")
    check("内容说明文字条目（按 [活动名] 拆条，同起止不同活动都保留）",
          len(_wm) == 3
          and {x.get("activity_name") for x in _wm} == {"旧梦回廊", "潮音演练", "回声签到"}
          and any(x["end"] == "2026-12-21 11:59" and x["start"] == ""
                  for x in _wm)
          and sum(1 for x in _wm
                  if x["end"] == "2026-12-17 03:59" and x["start"] == "2026-12-03 10:00") == 2,
          f"got {wuwa_rows}")
    _old = [x for x in _wm if x.get("activity_name") == "旧梦回廊"]
    check("时间归属取时间行之前的活动块（不串下一个活动）",
          len(_old) == 1
          and "[旧梦回廊]" in _old[0]["context"]
          and "在旧梦里走一圈" in _old[0]["context"]
          and "✦活动时间" in _old[0]["context"]
          and "潮音演练" not in _old[0]["context"],
          f"got {_old}")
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
          all(r["source"] != "wuwa_cms_ocr" for r in wuwa_rows2) and len(wuwa_rows2) == 4,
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
    _run_endfield_relative_checks(today)
    _run_azur_checks(today)
    _run_silver_palace_checks(today)
    _run_nikki_ocr_checks(today)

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
         mock.patch.object(ga, "fetch_wuwa", side_effect=fake_ok("鸣潮")), \
         mock.patch.object(ga, "fetch_azur_promilia",
                           side_effect=fake_ok("蓝色星原：旅谣")), \
         mock.patch.object(ga, "fetch_silver_palace",
                           side_effect=fake_ok("白银之城")):
        result = ga.fetch_all(force=True, today=today)

    check("失败游戏标记 failed", str(result["sources"].get("无限暖暖", "")).startswith("failed"))
    check("成功游戏标记 ok", result["sources"].get("原神") == "ok")
    check("终末地标记 ok", result["sources"].get("终末地") == "ok")
    check("异环标记 ok", result["sources"].get("异环") == "ok")
    check("鸣潮标记 ok", result["sources"].get("鸣潮") == "ok")
    check("蓝色星原标记 ok", result["sources"].get("蓝色星原：旅谣") == "ok")
    check("白银之城标记 ok", result["sources"].get("白银之城") == "ok")
    games = [a["game"] for a in result["activities"]]
    check("失败游戏无条目混入", "无限暖暖" not in games, f"got {games}")
    check("异环条目混入聚合", "异环" in games, f"got {games}")
    check("鸣潮条目混入聚合", "鸣潮" in games, f"got {games}")
    check("蓝色星原条目混入聚合", "蓝色星原：旅谣" in games, f"got {games}")
    check("白银之城条目混入聚合", "白银之城" in games, f"got {games}")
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
         mock.patch.object(ga, "fetch_wuwa", return_value=[]), \
         mock.patch.object(ga, "fetch_azur_promilia", return_value=[]), \
         mock.patch.object(ga, "fetch_silver_palace", return_value=[]):
        result2 = ga.fetch_all(force=True, today=today)
    merged_titles = [a["title"] for a in result2["activities"]]
    check("风控轮合并保留旧条目", "原神活动" in merged_titles and "终末地活动" in merged_titles,
          f"got {merged_titles}")
    check("风控轮来源标记", str(result2["sources"].get("原神", "")).startswith("risk-controlled"))

    # 合并键含 start + activity_name：同公告同截止、不同起点的活动不再互相覆盖
    _run_split_merge_checks(ga, tmpdir, today)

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
