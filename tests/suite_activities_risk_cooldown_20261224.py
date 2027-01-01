# -*- coding: utf-8 -*-
"""活动抓取的米游社风控冷却 / 增量复用 / 降速回归（2026-12-24）。

背景（12-24 复盘）：12-12~12-24 每天稳定撞两次 1034——早上开机、晚上开界面
各一轮 `force=True` 全量抓取，每轮 60 条 getPostFull 连发，首撞都在当天第一轮；
而 `_cache_stale_for_auto` 又把 sources 里的 risk-controlled/skipped 当成
"失败需重试"，于是「今天风控 → 下次启动照样全量重抓 → 继续风控」自持循环。

本套件锁四件事：
① 风控把冷却终点写进缓存，冷却期内 force 也一个请求都不发；
② 风控/熔断标记不算"脏"，冷却期内自动刷新不重抓；真 failed 仍算脏；
③ 帖指纹（标题+摘要）在复用期内不重复 getPostFull；
④ 页数 / 间隔 / 连发暂停 / 冷却时长的常量口径。

跑法：.venv\\Scripts\\python.exe tests\\suite_activities_risk_cooldown_20261224.py
全程打桩不联网，缓存指向 .temp 临时文件（不碰生产 data/cache）。
"""

import atexit
import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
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


def main():
    from game_auto.services import game_activities as ga

    today = datetime(2026, 12, 24, 9, 0, 0)
    tmpdir = tempfile.mkdtemp(prefix="ga_activities_risk_", dir=str(PROJECT_ROOT / ".temp"))
    # 工作区卫生：本套件自建的临时目录收尾即删（断言中断也走 atexit）
    atexit.register(shutil.rmtree, tmpdir, ignore_errors=True)
    cache_path = Path(tmpdir) / "game_activities.json"

    def write_doc(doc):
        cache_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    # ── 1) 常量口径（页数/间隔/连发暂停/冷却时长）──
    print("[1] 常量口径")
    check("页数降到 2 页", ga.MIYOUSHO_MAX_PAGES == 2, f"got {ga.MIYOUSHO_MAX_PAGES}")
    check("正文间隔 >=1.5s", ga.MIYOUSHO_REQUEST_GAP >= 1.5,
          f"got {ga.MIYOUSHO_REQUEST_GAP}")
    check("连发暂停落在 30~60s", 30 <= ga.MIYOUSHO_BURST_PAUSE <= 60,
          f"got {ga.MIYOUSHO_BURST_PAUSE}")
    check("风控冷却 2 小时", ga.MIYOUSHO_RISK_COOLDOWN_HOURS == 2.0,
          f"got {ga.MIYOUSHO_RISK_COOLDOWN_HOURS}")
    check("复用期为正", ga.MIYOUSHO_POST_REVISIT_DAYS >= 1,
          f"got {ga.MIYOUSHO_POST_REVISIT_DAYS}")

    # ── 2) 冷却判定边界 ──
    print("[2] 冷却判定")
    check("无文档不算冷却", ga.miyousho_in_cooldown(None, today) is False)
    check("缺字段不算冷却", ga.miyousho_in_cooldown({}, today) is False)
    check("未知时刻不算冷却",
          ga.miyousho_in_cooldown({ga.COOLDOWN_UNTIL_KEY: "not-a-time"}, today) is False)
    check("未到期算冷却",
          ga.miyousho_in_cooldown(
              {ga.COOLDOWN_UNTIL_KEY: ga._iso(today + timedelta(minutes=30))}, today) is True)
    check("已到期不算冷却",
          ga.miyousho_in_cooldown(
              {ga.COOLDOWN_UNTIL_KEY: ga._iso(today - timedelta(minutes=1))}, today) is False)

    # ── 3) 冷却期内 force 刷新：一个请求都不发，直接回缓存 ──
    print("[3] 冷却期内零请求")
    cooling_doc = {
        "fetched_at": ga._iso(today),
        "sources": {"原神": "risk-controlled: 米游社风控(1034)（桩）"},
        ga.COOLDOWN_UNTIL_KEY: ga._iso(today + timedelta(hours=1)),
        ga.COOLDOWN_REASON_KEY: "米游社 1034 风控（桩）",
        "activities": [{
            "game": "原神", "title": "冷却前抓到的活动", "source": "miyoushe",
            "url": "", "start": "", "end": "2026-12-30 03:59", "context": "桩",
        }],
    }
    write_doc(cooling_doc)
    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game") as m_miy, \
         mock.patch.object(ga, "fetch_nikki") as m_nikki, \
         mock.patch.object(ga, "fetch_wuwa") as m_wuwa, \
         mock.patch.object(ga, "fetch_azur_promilia") as m_azur, \
         mock.patch.object(ga, "fetch_silver_palace") as m_sp, \
         mock.patch.object(ga.time, "sleep"):
        cooled = ga.fetch_all(force=True, today=today)
    check("冷却期内不发米游社请求", m_miy.call_count == 0, f"got {m_miy.call_count}")
    check("冷却期内整体不发请求",
          m_nikki.call_count == 0 and m_wuwa.call_count == 0
          and m_azur.call_count == 0 and m_sp.call_count == 0,
          f"nikki={m_nikki.call_count} wuwa={m_wuwa.call_count} "
          f"azur={m_azur.call_count} sp={m_sp.call_count}")
    check("冷却期内返回缓存原文",
          [a["title"] for a in cooled["activities"]] == ["冷却前抓到的活动"])
    check("冷却期内不改写缓存 fetched_at",
          json.loads(cache_path.read_text(encoding="utf-8"))["fetched_at"] == ga._iso(today))

    # ── 4) 冷却到期后恢复抓取 ──
    print("[4] 冷却到期恢复")
    expired_doc = dict(cooling_doc)
    expired_doc[ga.COOLDOWN_UNTIL_KEY] = ga._iso(today - timedelta(minutes=1))
    write_doc(expired_doc)
    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game", return_value=[]) as m_miy2, \
         mock.patch.object(ga, "fetch_nikki", return_value=[]), \
         mock.patch.object(ga, "fetch_endfield", return_value=[]), \
         mock.patch.object(ga, "fetch_nte", return_value=[]), \
         mock.patch.object(ga, "fetch_wuwa", return_value=[]), \
         mock.patch.object(ga, "fetch_azur_promilia", return_value=[]), \
         mock.patch.object(ga, "fetch_silver_palace", return_value=[]), \
         mock.patch.object(ga.time, "sleep"):
        doc4 = ga.fetch_all(force=True, today=today)
    check("冷却到期后恢复三款米哈游抓取", m_miy2.call_count == 3, f"got {m_miy2.call_count}")
    check("无风控轮自然清掉冷却字段", ga.COOLDOWN_UNTIL_KEY not in doc4,
          f"got {doc4.get(ga.COOLDOWN_UNTIL_KEY)}")

    # ── 5) 风控轮写冷却终点并落盘，紧接着的一轮被死死拦住 ──
    print("[5] 风控写冷却 → 下一轮零请求")
    cache_path.unlink(missing_ok=True)
    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game",
                           side_effect=ga.MiyoushoRiskControl("风控（桩）")), \
         mock.patch.object(ga, "fetch_nikki", return_value=[]), \
         mock.patch.object(ga, "fetch_endfield", return_value=[]), \
         mock.patch.object(ga, "fetch_nte", return_value=[]), \
         mock.patch.object(ga, "fetch_wuwa", return_value=[]), \
         mock.patch.object(ga, "fetch_azur_promilia", return_value=[]), \
         mock.patch.object(ga, "fetch_silver_palace", return_value=[]), \
         mock.patch.object(ga.time, "sleep"):
        doc5 = ga.fetch_all(force=True, today=today)
    expected_until = ga._iso(today + timedelta(hours=2))
    check("风控轮写冷却终点", doc5.get(ga.COOLDOWN_UNTIL_KEY) == expected_until,
          f"got {doc5.get(ga.COOLDOWN_UNTIL_KEY)}")
    check("风控轮写冷却原因", bool(doc5.get(ga.COOLDOWN_REASON_KEY)))
    on_disk = json.loads(cache_path.read_text(encoding="utf-8"))
    check("冷却终点已落盘", on_disk.get(ga.COOLDOWN_UNTIL_KEY) == expected_until,
          f"got {on_disk.get(ga.COOLDOWN_UNTIL_KEY)}")
    check("崩铁/绝区零标记熔断跳过",
          str(doc5["sources"].get("崩坏：星穹铁道", "")).startswith("skipped"),
          f"got {doc5['sources']}")

    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game") as m_after, \
         mock.patch.object(ga, "fetch_nikki") as m_after_nikki, \
         mock.patch.object(ga, "fetch_azur_promilia") as m_after_azur, \
         mock.patch.object(ga, "fetch_silver_palace") as m_after_sp, \
         mock.patch.object(ga.time, "sleep"):
        doc5b = ga.fetch_all(force=True, today=today + timedelta(minutes=30))
    check("冷却期内下一轮零请求",
          m_after.call_count == 0 and m_after_nikki.call_count == 0
          and m_after_azur.call_count == 0 and m_after_sp.call_count == 0,
          f"miy={m_after.call_count} nikki={m_after_nikki.call_count} "
          f"azur={m_after_azur.call_count} sp={m_after_sp.call_count}")
    check("冷却期内下一轮沿用缓存", doc5b.get(ga.COOLDOWN_UNTIL_KEY) == expected_until)

    # ── 6) 增量复用：同标题+摘要不重复抓正文，标题变化才重抓 ──
    print("[6] 帖指纹增量复用")
    page = ([
        {"post": {"post_id": "1001", "subject": "活动公告A", "content": "摘要A"}},
        {"post": {"post_id": "1002", "subject": "活动公告B", "content": "摘要B"}},
    ], None)
    body = "活动时间：2026/12/20 10:00 ~ 2027/01/10 03:59"

    def fake_full(url, *args, **kwargs):
        resp = mock.MagicMock()
        resp.json.return_value = {
            "retcode": 0, "data": {"post": {"post": {"content": body}}}}
        return resp

    ga._ROUND_POST_INDEX = {}
    with mock.patch.object(ga, "_miyoushe_list_page", return_value=page), \
         mock.patch.object(ga, "_http_get_retry", side_effect=fake_full) as m_full1, \
         mock.patch.object(ga.time, "sleep"):
        rows1 = ga.fetch_miyousho_game(None, "原神", 2, 28, today)
    check("首轮抓全部正文", m_full1.call_count == 2 and len(rows1) == 2,
          f"calls={m_full1.call_count} rows={len(rows1)}")
    check("首轮写入帖指纹", set(ga._ROUND_POST_INDEX.get("原神") or {}) == {"1001", "1002"},
          f"got {ga._ROUND_POST_INDEX.get('原神')}")

    with mock.patch.object(ga, "_miyoushe_list_page", return_value=page), \
         mock.patch.object(ga, "_http_get_retry", side_effect=fake_full) as m_full2, \
         mock.patch.object(ga.time, "sleep"):
        rows2 = ga.fetch_miyousho_game(None, "原神", 2, 28, today)
    check("指纹未变不重抓正文", m_full2.call_count == 0, f"calls={m_full2.call_count}")
    check("复用轮不产新条目（旧条目由缓存合并保留）", rows2 == [], f"got {rows2}")
    check("复用轮保留原指纹",
          (ga._ROUND_POST_INDEX.get("原神") or {}).get("1002", {}).get("checked") == ga._iso(today))

    changed = ([
        {"post": {"post_id": "1001", "subject": "活动公告A", "content": "摘要A"}},
        {"post": {"post_id": "1002", "subject": "活动公告B（改期）", "content": "摘要B2"}},
    ], None)
    with mock.patch.object(ga, "_miyoushe_list_page", return_value=changed), \
         mock.patch.object(ga, "_http_get_retry", side_effect=fake_full) as m_full3, \
         mock.patch.object(ga.time, "sleep"):
        rows3 = ga.fetch_miyousho_game(None, "原神", 2, 28, today)
    check("标题/摘要变化才重抓", m_full3.call_count == 1 and len(rows3) == 1,
          f"calls={m_full3.call_count} rows={len(rows3)}")

    # 复用期外（超过 MIYOUSHO_POST_REVISIT_DAYS）必须重抓，避免时间表长期滞后
    later = today + timedelta(days=ga.MIYOUSHO_POST_REVISIT_DAYS + 1)
    with mock.patch.object(ga, "_miyoushe_list_page", return_value=changed), \
         mock.patch.object(ga, "_http_get_retry", side_effect=fake_full) as m_full4, \
         mock.patch.object(ga.time, "sleep"):
        ga.fetch_miyousho_game(None, "原神", 2, 28, later)
    check("复用期外重新抓取", m_full4.call_count == 2, f"calls={m_full4.call_count}")

    # ── 7) 连发节流：每 20 条正文后插入一次长暂停 ──
    print("[7] 连发节流")
    many = ([
        {"post": {"post_id": str(3000 + i), "subject": f"公告{i}", "content": f"摘要{i}"}}
        for i in range(ga.MIYOUSHO_BURST_SIZE + 1)
    ], None)
    sleeps = []
    ga._ROUND_POST_INDEX = {}
    with mock.patch.object(ga, "_miyoushe_list_page", return_value=many), \
         mock.patch.object(ga, "_http_get_retry", side_effect=fake_full), \
         mock.patch.object(ga.time, "sleep", side_effect=lambda sec: sleeps.append(sec)):
        ga.fetch_miyousho_game(None, "原神", 2, 28, today)
    check("每 N 条插入一次长暂停", sleeps.count(ga.MIYOUSHO_BURST_PAUSE) == 1,
          f"sleeps={sleeps}")
    check("正文间隔用新口径", ga.MIYOUSHO_REQUEST_GAP in sleeps, f"sleeps={sleeps}")

    # ── 8) bridge 自动刷新判定：风控不算脏、真失败算脏、冷却期不重抓 ──
    print("[8] 自动刷新判定")
    from game_auto.ui.bridge_views.activities import ActivitiesViewMixin

    now_str = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    doc_risk_only = {
        "fetched_at": now_str,
        "sources": {
            "原神": "risk-controlled: 米游社风控(1034)（桩）",
            "崩坏：星穹铁道": "skipped: 米游社风控熔断（同 IP）",
            "绝区零": "skipped: 米游社风控熔断（同 IP）",
            "无限暖暖": "ok",
        },
    }
    check("风控/熔断标记不算脏",
          ActivitiesViewMixin._cache_stale_for_auto(doc_risk_only) is False)
    doc_real_fail = {"fetched_at": now_str, "sources": {"无限暖暖": "failed: 网络（桩）"}}
    check("真失败仍算脏",
          ActivitiesViewMixin._cache_stale_for_auto(doc_real_fail) is True)
    check("跨天算脏",
          ActivitiesViewMixin._cache_stale_for_auto(
              {"fetched_at": "2026-12-23T09:00:00", "sources": {}}) is True)
    doc_cooling = {
        "fetched_at": now_str,
        "sources": {"无限暖暖": "failed: 网络（桩）"},
        ga.COOLDOWN_UNTIL_KEY: (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"),
    }
    check("冷却期内不因失败重抓",
          ActivitiesViewMixin._cache_stale_for_auto(doc_cooling) is False)

    # ── 9) fetch_miyousho_game 仍是 5 参数签名（旧套件按位置参数打桩）──
    print("[9] 签名兼容")
    cache_path.unlink(missing_ok=True)
    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game",
                           side_effect=lambda client, name, gid, fid, t: []) as m_sig, \
         mock.patch.object(ga, "fetch_nikki", return_value=[]), \
         mock.patch.object(ga, "fetch_endfield", return_value=[]), \
         mock.patch.object(ga, "fetch_nte", return_value=[]), \
         mock.patch.object(ga, "fetch_wuwa", return_value=[]), \
         mock.patch.object(ga, "fetch_azur_promilia", return_value=[]), \
         mock.patch.object(ga, "fetch_silver_palace", return_value=[]), \
         mock.patch.object(ga.time, "sleep"):
        ga.fetch_all(force=True, today=today)
    check("5 参数打桩仍可用", m_sig.call_count == 3, f"got {m_sig.call_count}")

    # ── 10) 智能补抓：兼容无 game_fetched_at 老缓存，跳过原神/崩铁直抓绝区零 ──
    print("[10] 智能补抓与老缓存兼容")
    three_h_ago = ga._iso(today - timedelta(hours=3))
    future_end = (datetime.now() + timedelta(days=20)).strftime("%Y-%m-%d %H:%M")
    legacy_doc = {
        "fetched_at": three_h_ago,
        "sources": {
            "原神": "ok",
            "崩坏：星穹铁道": "ok",
            "绝区零": "risk-controlled: 米游社风控(1034)（桩）",
            "无限暖暖": "ok",
            "终末地": "ok",
            "异环": "ok",
            "鸣潮": "ok",
            "蓝色星原：旅谣": "ok",
            "白银之城": "ok",
        },
        "activities": [{
            "game": "原神", "title": "原神既有活动", "source": "miyoushe",
            "url": "", "start": "", "end": future_end, "context": "桩",
        }],
    }
    write_doc(legacy_doc)
    called_games = []

    def _fake_miy(client, name, gid, fid, t):
        called_games.append(name)
        return [{
            "game": name, "title": f"{name}新活动", "source": "miyoushe",
            "url": "", "start": "", "end": future_end, "context": "桩",
        }]

    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game", side_effect=_fake_miy), \
         mock.patch.object(ga, "fetch_nikki", return_value=[]) as m_n10, \
         mock.patch.object(ga, "fetch_endfield", return_value=[]) as m_e10, \
         mock.patch.object(ga, "fetch_nte", return_value=[]) as m_t10, \
         mock.patch.object(ga, "fetch_wuwa", return_value=[]) as m_w10, \
         mock.patch.object(ga, "fetch_azur_promilia", return_value=[]) as m_a10, \
         mock.patch.object(ga, "fetch_silver_palace", return_value=[]) as m_s10, \
         mock.patch.object(ga.time, "sleep"):
        doc10 = ga.fetch_all(force=True, today=today, skip_fresh_games=True)
    check("仅抓取绝区零", called_games == ["绝区零"], f"got {called_games}")
    check("其余新鲜源均跳过",
          m_n10.call_count == 0 and m_e10.call_count == 0
          and m_t10.call_count == 0 and m_w10.call_count == 0
          and m_a10.call_count == 0 and m_s10.call_count == 0)
    check("跳过源保持 ok 不误标红",
          doc10["sources"].get("原神") == "ok" and doc10["sources"].get("崩坏：星穹铁道") == "ok")
    check("绝区零更新为 ok 且写入成功时间",
          doc10["sources"].get("绝区零") == "ok"
          and (doc10.get(ga.GAME_FETCHED_AT_KEY) or {}).get("绝区零") == ga._iso(today))
    check("原神保留旧成功时间",
          (doc10.get(ga.GAME_FETCHED_AT_KEY) or {}).get("原神") == three_h_ago)
    titles10 = {a["title"] for a in doc10["activities"]}
    check("智能补抓保留既有条目并合入新条目",
          {"原神既有活动", "绝区零新活动"}.issubset(titles10), f"got {titles10}")

    # ── 11) 全部新鲜跳过：零请求且不改写 fetched_at ──
    print("[11] 全部新鲜跳过")
    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game") as m_m11, \
         mock.patch.object(ga, "fetch_nikki") as m_n11, \
         mock.patch.object(ga, "fetch_azur_promilia") as m_a11, \
         mock.patch.object(ga, "fetch_silver_palace") as m_s11, \
         mock.patch.object(ga.time, "sleep"):
        doc11 = ga.fetch_all(force=True, today=today + timedelta(hours=1), skip_fresh_games=True)
    check("全部新鲜时零请求",
          m_m11.call_count == 0 and m_n11.call_count == 0 and m_a11.call_count == 0
          and m_s11.call_count == 0)
    check("全部新鲜时不改写 fetched_at", doc11.get("fetched_at") == ga._iso(today))

    # ── 12) 米游社动态优先级排序：最久未成功/从未成功排最前 ──
    print("[12] 动态优先级排序")
    stale_doc = {
        "fetched_at": ga._iso(today - timedelta(hours=25)),
        "sources": {"原神": "ok", "崩坏：星穹铁道": "ok", "绝区零": "ok"},
        ga.GAME_FETCHED_AT_KEY: {
            "原神": ga._iso(today - timedelta(hours=26)),
            "崩坏：星穹铁道": ga._iso(today - timedelta(hours=25)),
            "绝区零": ga._iso(today - timedelta(hours=30)),
        },
        "activities": [],
    }
    write_doc(stale_doc)
    order12 = []
    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "fetch_miyousho_game",
                           side_effect=lambda c, n, g, f, t: order12.append(n) or []), \
         mock.patch.object(ga, "fetch_nikki", return_value=[]), \
         mock.patch.object(ga, "fetch_endfield", return_value=[]), \
         mock.patch.object(ga, "fetch_nte", return_value=[]), \
         mock.patch.object(ga, "fetch_wuwa", return_value=[]), \
         mock.patch.object(ga, "fetch_azur_promilia", return_value=[]), \
         mock.patch.object(ga, "fetch_silver_palace", return_value=[]), \
         mock.patch.object(ga.time, "sleep"):
        ga.fetch_all(force=True, today=today, skip_fresh_games=True)
    check("最久未成功者排最前",
          order12 == ["绝区零", "原神", "崩坏：星穹铁道"], f"got {order12}")

    # ── 13) sort_type=2 + 45 天发布时间过滤 ──
    print("[13] 最新发帖排序与 45 天过滤")
    captured_params = {}

    def _fake_list_get(client, url, params=None, **kwargs):
        captured_params.update(params or {})
        resp = mock.MagicMock()
        resp.json.return_value = {"data": {"list": [], "last_id": None}}
        return resp

    with mock.patch.object(ga, "_http_get_retry", side_effect=_fake_list_get):
        ga._miyoushe_list_page(None, 2, 28, None)
    check("列表请求使用 sort_type=2（最新发帖）",
          captured_params.get("sort_type") == 2, f"got {captured_params}")

    old_ts = int((today - timedelta(days=60)).timestamp())
    fresh_ts = int((today - timedelta(days=3)).timestamp())
    mixed_page = ([
        {"post": {"post_id": "2001", "subject": "陈年老帖", "content": "x", "created_at": old_ts}},
        {"post": {"post_id": "2002", "subject": "近期新帖", "content": "y", "created_at": fresh_ts}},
        {"post": {"post_id": "2003", "subject": "无时间戳桩帖", "content": "z"}},
    ], None)
    ga._ROUND_POST_INDEX = {}
    with mock.patch.object(ga, "_miyoushe_list_page", return_value=mixed_page), \
         mock.patch.object(ga, "_http_get_retry", side_effect=fake_full) as m_age, \
         mock.patch.object(ga.time, "sleep"):
        ga.fetch_miyousho_game(None, "原神", 2, 28, today)
    check("跳过 45 天前老帖仅拉新帖与无时间戳帖", m_age.call_count == 2, f"calls={m_age.call_count}")

    # ── 14) 中途风控保留指纹 + 历史指纹不截断 + 跨游戏连发暂停 ──
    print("[14] 指纹持久化与跨游戏连发节流")
    keep_recent = ga._iso(today - timedelta(days=1))
    drop_expired = ga._iso(today - timedelta(days=ga.MIYOUSHO_POST_REVISIT_DAYS + 1))
    ga._ROUND_POST_INDEX = {"原神": {
        "9001": {"digest": "d1", "title": "仍新鲜的离页帖", "checked": keep_recent},
        "9002": {"digest": "d2", "title": "已过期的旧帖", "checked": drop_expired},
    }}
    risk_page = ([
        {"post": {"post_id": "9101", "subject": "先成功", "content": "a"}},
        {"post": {"post_id": "9102", "subject": "触发风控", "content": "b"}},
    ], None)
    call_seq = {"n": 0}

    def _risk_on_second(url, *args, **kwargs):
        call_seq["n"] += 1
        resp = mock.MagicMock()
        if call_seq["n"] == 2:
            resp.json.return_value = {"retcode": ga.MIYOUSHO_RISK_RETCODE}
        else:
            resp.json.return_value = {"retcode": 0, "data": {"post": {"post": {"content": body}}}}
        return resp

    risk_raised = False
    with mock.patch.object(ga, "_miyoushe_list_page", return_value=risk_page), \
         mock.patch.object(ga, "_http_get_retry", side_effect=_risk_on_second), \
         mock.patch.object(ga.time, "sleep"):
        try:
            ga.fetch_miyousho_game(None, "原神", 2, 28, today)
        except ga.MiyoushoRiskControl:
            risk_raised = True
    idx14 = ga._ROUND_POST_INDEX.get("原神") or {}
    check("触发 1034 仍抛风控异常", risk_raised)
    check("熔断前已抓新帖指纹已保留", "9101" in idx14, f"got {list(idx14)}")
    check("仍在复用期的离页指纹已保留", "9001" in idx14, f"got {list(idx14)}")
    check("过期指纹已自动淘汰", "9002" not in idx14, f"got {list(idx14)}")

    # 跨游戏连发：原神 12 条 + 崩铁 10 条（共 22 条，MIYOUSHO_BURST_SIZE=20）→ 恰好暂停 1 次
    cache_path.unlink(missing_ok=True)
    sleeps14 = []

    def _fake_list_by_gid(client, gid, fid, last_id):
        if gid == 2:
            return ([{"post": {"post_id": f"1{i:02d}", "subject": f"g{i}", "content": "a"}}
                     for i in range(12)], None)
        if gid == 6:
            return ([{"post": {"post_id": f"2{i:02d}", "subject": f"h{i}", "content": "b"}}
                     for i in range(10)], None)
        return ([], None)

    with mock.patch.object(ga, "GAME_ACTIVITIES_CACHE", cache_path), \
         mock.patch.object(ga, "_miyoushe_list_page", side_effect=_fake_list_by_gid), \
         mock.patch.object(ga, "_http_get_retry", side_effect=fake_full), \
         mock.patch.object(ga, "fetch_nikki", return_value=[]), \
         mock.patch.object(ga, "fetch_endfield", return_value=[]), \
         mock.patch.object(ga, "fetch_nte", return_value=[]), \
         mock.patch.object(ga, "fetch_wuwa", return_value=[]), \
         mock.patch.object(ga, "fetch_azur_promilia", return_value=[]), \
         mock.patch.object(ga, "fetch_silver_palace", return_value=[]), \
         mock.patch.object(ga.time, "sleep", side_effect=lambda s: sleeps14.append(s)):
        ga.fetch_all(force=True, today=today)
    check("跨游戏累计满 20 条插入 1 次长暂停",
          sleeps14.count(ga.MIYOUSHO_BURST_PAUSE) == 1, f"count={sleeps14.count(ga.MIYOUSHO_BURST_PAUSE)}")
    check("fetch_all 收尾复位跨游戏计数", ga._ROUND_MIYOUSHO_FETCHED is None)

    # ── 15) bridge 日志与 toast 分流（不再把刚撞风控误报为未发请求）──
    print("[15] Bridge 四类结果日志/toast")
    from game_auto.ui.bridge_views import activities as bridge_act

    class _DummyBridge(ActivitiesViewMixin):
        def __init__(self):
            self.toasts = []
            self._activities_refreshing = True
            self._activities_last_request_ts = "00:00:00"

        def _set_game_activities(self, doc):
            pass

        def _maybe_remind_ending_soon(self, doc):
            pass

        def emit_event(self, kind, **kwargs):
            if kind == "toast":
                self.toasts.append(kwargs.get("message", ""))

    # (a) 全部新鲜跳过（manual=True 发 toast，manual=False 不发）
    fresh_doc = {"fetched_at": "2026-12-26T00:28:52", "sources": {"原神": "ok"}, "activities": []}
    b_man = _DummyBridge()
    with mock.patch.object(bridge_act, "load_cache", return_value=fresh_doc), \
         mock.patch.object(bridge_act, "fetch_all", return_value=fresh_doc):
        b_man._refresh_activities_backend(manual=True)
    check("全部新鲜手动刷新弹提示 toast", any("无需重复抓取" in m for m in b_man.toasts), f"got {b_man.toasts}")
    b_auto = _DummyBridge()
    with mock.patch.object(bridge_act, "load_cache", return_value=fresh_doc), \
         mock.patch.object(bridge_act, "fetch_all", return_value=fresh_doc):
        b_auto._refresh_activities_backend(manual=False)
    check("全部新鲜自动刷新不弹打扰 toast", b_auto.toasts == [], f"got {b_auto.toasts}")

    # (b) 本轮刚触发 1034：warning 日志明确说「本轮触发米游社风控」
    now_dt = datetime.now()
    after_risk = {
        "fetched_at": ga._iso(now_dt),
        ga.COOLDOWN_UNTIL_KEY: ga._iso(now_dt + timedelta(hours=2)),
        "sources": {"绝区零": "risk-controlled: 1034"},
        "activities": [],
    }
    b_risk = _DummyBridge()
    with mock.patch.object(bridge_act, "load_cache", return_value=fresh_doc), \
         mock.patch.object(bridge_act, "fetch_all", return_value=after_risk), \
         mock.patch.object(bridge_act.logger, "warning") as m_warn:
        b_risk._refresh_activities_backend(manual=True)
    check("刚触发风控时日志如实记为 warning",
          m_warn.call_count == 1 and "本轮触发米游社风控" in m_warn.call_args[0][0],
          f"calls={m_warn.call_args_list}")

    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
