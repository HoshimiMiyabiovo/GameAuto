# -*- coding: utf-8 -*-
r"""米哈游抽卡分页回归（2026-12-08）。

背景：ZZZ 2026-12 抽卡记录页迁到 e20230424gacha-v3 / getGachaLogV3，
接口每页固定只回 5 条。旧实现用「一页不足 20 条就收工」判断到底，
第一页就停，GUI 同步只能拿到 5 条记录（2026-12-07 实机踩到）。

本套件锁住四件事：
1. gacha-v3 页面 / getGachaLogV3 直链都能映射到公共域 v3 端点；
2. 分页以「空页 / 整页都是重复 id」为终点，不再按 20 条判断；
3. 增量边界（known_latest_by_type）生效：整页不晚于库里最新时间就停翻；
4. 页间隔走 HOYO_PAGE_GAP（2~4s），别再退回 0.4s 吃 2001 限流。

跑法：.venv\Scripts\python.exe tests\suite_hoyo_v3_paging_20261208.py
"""

import sys
import tempfile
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


NAV_URL = (
    "https://webstatic.mihoyo.com/nap/event/e20230424gacha-v3/index.html"
    "?authkey_ver=1&sign_type=2&auth_appid=webview_gacha&gacha_id=abc&timestamp=1&authkey=TESTKEY&lang=zh-cn"
)


def _make_root(tmp, url=NAV_URL):
    root = Path(tmp)
    cache = root / "ZenlessZoneZero_Data" / "webCaches" / "2.56.0.0" / "Cache" / "Cache_Data" / "data_2"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"\x00prefix " + url.encode() + b"\x00suffix")
    return root


def _items(start_id, count, gacha_type="1", time_text="2026-12-01 12:00:00"):
    return [
        {
            "id": str(start_id + index),
            "uid": "250000000001",
            "gacha_type": gacha_type,
            "name": "测试道具",
            "item_type": "音擎",
            "rank_type": "2",
            "time": time_text,
        }
        for index in range(count)
    ]


def test_v3_mapping():
    print("[1] gacha-v3 页面 / 接口映射")
    from game_auto.gacha.sync import _hoyo_url_to_api, api_url_from_web_url

    api = api_url_from_web_url("nap", NAV_URL)
    check(
        "v3 页面映射到 getGachaLogV3",
        api.startswith("https://public-operation-common.mihoyo.com/common/gacha_record/api/getGachaLogV3?"),
        api,
    )
    check("v3 映射保留 authkey", "authkey=TESTKEY" in api, api)

    old = api_url_from_web_url(
        "nap",
        "https://webstatic.mihoyo.com/nap/event/e20230424gacha/index.html?authkey=TESTKEY&lang=zh-cn",
    )
    check(
        "旧版记录页仍走旧端点",
        old.startswith("https://public-operation-nap.mihoyo.com/common/gacha_record/api/getGachaLog?"),
        old,
    )

    direct = (
        "https://public-operation-common.mihoyo.com/common/gacha_record/api/getGachaLogV3"
        "?authkey=TESTKEY&lang=zh-cn&page=1&size=20&end_id=0"
    )
    api2 = _hoyo_url_to_api("nap", direct)
    check(
        "v3 接口直链可识别",
        api2.startswith("https://public-operation-common.mihoyo.com/common/gacha_record/api/getGachaLogV3?"),
        api2,
    )
    check("直链分页参数被剥离", "page=" not in api2 and "end_id=" not in api2, api2)


def test_v3_short_page_paging():
    print("[2] 5 条/页也要继续翻")
    import game_auto.gacha.sync as sync_mod

    pages = {
        1: _items(1000, 5),
        2: _items(2000, 5),
        3: _items(3000, 5),
    }
    calls = []

    def fake_fetch(api, game_code, gacha_type, page, end_id):
        calls.append((str(gacha_type), page))
        if str(gacha_type) != "1":
            return []
        return pages.get(page, [])

    with tempfile.TemporaryDirectory() as tmp:
        root = _make_root(tmp)
        with mock.patch.object(sync_mod, "_hoyo_fetch_page", fake_fetch), \
                mock.patch.object(sync_mod.time, "sleep", lambda *_: None):
            result = sync_mod.sync_hoyo_gacha("nap", install_root=root)

    check("五条一页翻满三页", len(result["rows"]) == 15, len(result["rows"]))
    check("翻页未按不足 20 条提前收工", ("1", 3) in calls, calls)
    check("空页终止", ("1", 4) in calls, calls)
    check("请求数含探测", result["requests"] == 10, result["requests"])


def test_duplicate_page_guard():
    print("[3] 整页重复 id 时停翻（防死循环）")
    import game_auto.gacha.sync as sync_mod

    same = _items(5000, 5)
    calls = []

    def fake_fetch(api, game_code, gacha_type, page, end_id):
        calls.append((str(gacha_type), page))
        return list(same) if str(gacha_type) == "1" else []

    with tempfile.TemporaryDirectory() as tmp:
        root = _make_root(tmp)
        with mock.patch.object(sync_mod, "_hoyo_fetch_page", fake_fetch), \
                mock.patch.object(sync_mod.time, "sleep", lambda *_: None):
            result = sync_mod.sync_hoyo_gacha("nap", install_root=root)

    check("重复 id 只保留一份", len(result["rows"]) == 5, len(result["rows"]))
    check("重复页出现后立即停", ("1", 2) in calls and ("1", 3) not in calls, calls)
    check("没有翻到页数上限", result["requests"] < 15, result["requests"])


def test_incremental_cutoff():
    print("[4] 增量边界：整页不晚于库里最新时间就停")
    import game_auto.gacha.sync as sync_mod

    calls = []

    def fake_fetch(api, game_code, gacha_type, page, end_id):
        calls.append((str(gacha_type), page))
        if str(gacha_type) != "5":
            return []
        # 该池第一页就全是旧记录（早于 2026-08-02），翻下去没有意义
        return _items(7000, 5, gacha_type="5", time_text="2026-07-01 08:00:00")

    with tempfile.TemporaryDirectory() as tmp:
        root = _make_root(tmp)
        with mock.patch.object(sync_mod, "_hoyo_fetch_page", fake_fetch), \
                mock.patch.object(sync_mod.time, "sleep", lambda *_: None):
            result = sync_mod.sync_hoyo_gacha(
                "nap",
                install_root=root,
                known_latest_by_type={"5": "2026-08-02 00:45:18"},
            )

    check("边界页仍被采集", len(result["rows"]) == 5, len(result["rows"]))
    check("边界命中后不再翻页", ("5", 2) not in calls, calls)


def test_page_gap():
    print("[5] 页间隔落在 2~4s")
    import game_auto.gacha.sync as sync_mod

    sleeps = []

    def fake_fetch(api, game_code, gacha_type, page, end_id):
        if str(gacha_type) != "1":
            return []
        return _items(9000 + page * 100, 5) if page <= 2 else []

    with tempfile.TemporaryDirectory() as tmp:
        root = _make_root(tmp)
        with mock.patch.object(sync_mod, "_hoyo_fetch_page", fake_fetch), \
                mock.patch.object(sync_mod.time, "sleep", sleeps.append):
            sync_mod.sync_hoyo_gacha("nap", install_root=root)

    gaps = [value for value in sleeps if value >= 1]
    check("页间隔使用 HOYO_PAGE_GAP", bool(gaps) and all(abs(g - sync_mod.HOYO_PAGE_GAP) < 1e-6 for g in gaps), gaps)
    check("页间隔在 2~4s", 2.0 <= sync_mod.HOYO_PAGE_GAP <= 4.0, sync_mod.HOYO_PAGE_GAP)


def main():
    test_v3_mapping()
    test_v3_short_page_paging()
    test_duplicate_page_guard()
    test_incremental_cutoff()
    test_page_gap()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {', '.join(FAILURES)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
