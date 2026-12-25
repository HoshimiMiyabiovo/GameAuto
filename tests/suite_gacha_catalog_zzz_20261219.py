# -*- coding: utf-8 -*-
"""绝区零图鉴头像回归（2026-12-19）。

起因：用户拿绝区零抽卡页「最近获得」截图问「这是什么鬼」——3.4（2026-12-02）新出的
挽昼 / 蜃炎梦火 / 星韵流彩 / 梦游布 只显示首字色块（图鉴里没这几条），
旧卡（柳 / 菲欧妮 / 涅槃初翎）都有圆头像。

根因：`catalog._fetch_hoyo_metadata` 抓的是 Starward 旧路径
`starward-static.scighost.com/metadata/v1/zzz/ZZZGachaInfo.nap_cn.zh-cn.json`
（206 条，停在 3.1-2）；Starward 现行源是 `game-assets/zzz/gacha/...`（212 条，
含 3.4 全部新物品与头像 URL）。

本套件锁：
1. 绝区零图鉴先打现行 game-assets 源，解析出 4 个 3.4 新物品及头像 URL；
2. 现行源失败时退旧源（旧源还有旧条目的图，至少不全空）；
3. 全失败时 errors 记主源+兜底源、不抛错；
4. 元数据缺新代理人时，按 item_type=代理人 + item_id 拼 role_square_avatar URL 兜底；
   音擎/邦布/缺 item_id 不瞎拼；元数据有图优先；
5. attach_game 把 item_type 透给 lookup。

跑法：.venv\\Scripts\\python.exe tests\\suite_gacha_catalog_zzz_20261219.py
"""

import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

import game_auto.gacha.catalog as catalog_mod  # noqa: E402
from game_auto.gacha.catalog import Catalog, ZZZ_GACHA_INFO_URLS  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


_ZZZ_34_ITEMS = [
    {"id": 1601, "name": "挽昼", "icon": "https://act-webstatic.mihoyo.com/game_record/zzzv2/role_square_avatar/role_square_avatar_1601.png"},
    {"id": 14160, "name": "蜃炎梦火", "icon": "https://act-webstatic.mihoyo.com/darkmatter/nap/item_icon_14160.png"},
    {"id": 14166, "name": "星韵流彩", "icon": "https://act-webstatic.mihoyo.com/darkmatter/nap/item_icon_14166.png"},
    {"id": 54024, "name": "梦游布", "icon": "https://act-webstatic.mihoyo.com/darkmatter/nap/item_icon_54024.png"},
]
_ZZZ_OLD_ITEMS = [
    {"id": 1221, "name": "柳", "icon": "https://act-webstatic.mihoyo.com/game_record/zzzv2/role_square_avatar/role_square_avatar_1221.png"},
]


def _run_with_fake_http(fake):
    old = catalog_mod._http_json
    catalog_mod._http_json = fake
    try:
        return catalog_mod._fetch_hoyo_metadata()
    finally:
        catalog_mod._http_json = old


def test_primary_source():
    print("[1] 现行 game-assets 源解析 3.4 新物品")
    urls = []

    def fake(url, timeout=20):
        urls.append(url)
        if "game-assets" in url:
            return {"retcode": 0, "data": {"list": list(_ZZZ_34_ITEMS)}}
        raise RuntimeError("不该回落到旧源")

    games = _run_with_fake_http(fake)
    nap_urls = [u for u in urls if "starward-static" in u]
    check("首选是 game-assets 现行源", nap_urls == [ZZZ_GACHA_INFO_URLS[0]], nap_urls)
    nap = games.get("nap") or {}
    by_id = nap.get("by_id") or {}
    for item in _ZZZ_34_ITEMS:
        hit = by_id.get(str(item["id"])) or {}
        check(f"3.4 物品 {item['name']} 有 id/名/图",
              hit.get("name") == item["name"] and hit.get("icon") == item["icon"], hit)
    check("3.4 物品按名字也能查", (nap.get("by_name") or {}).get("梦游布", {}).get("icon") == _ZZZ_34_ITEMS[3]["icon"])
    check("主源成功不记 errors", not nap.get("errors"), nap.get("errors"))


def test_legacy_fallback():
    print("[2] 主源失败退旧源")
    urls = []

    def fake(url, timeout=20):
        urls.append(url)
        if "game-assets" in url:
            raise RuntimeError("timeout")
        return {"retcode": 0, "data": {"list": list(_ZZZ_OLD_ITEMS)}}

    games = _run_with_fake_http(fake)
    nap_urls = [u for u in urls if "starward-static" in u]
    check("主源炸了会试旧源", nap_urls == list(ZZZ_GACHA_INFO_URLS), nap_urls)
    nap = games.get("nap") or {}
    check("旧源条目仍可用", (nap.get("by_id") or {}).get("1221", {}).get("name") == "柳")
    check("回退成功不记 errors", not nap.get("errors"), nap.get("errors"))


def test_all_fail_reports():
    print("[3] 两源全失败只记错误不抛")
    errors = []

    def fake(url, timeout=20):
        errors.append(url)
        raise RuntimeError("boom")

    games = _run_with_fake_http(fake)
    nap_urls = [u for u in errors if "starward-static" in u]
    check("两个源都试过", nap_urls == list(ZZZ_GACHA_INFO_URLS) and len(ZZZ_GACHA_INFO_URLS) == 2, nap_urls)
    nap_errors = (games.get("nap") or {}).get("errors") or []
    text = " | ".join(nap_errors)
    check("errors 同时带主源与兜底源", "主源" in text and "兜底源" in text and "绝区零" in text, nap_errors)


def test_lookup_fallback():
    print("[4] 代理人头像按 item_id 拼 URL 兜底")
    with tempfile.TemporaryDirectory() as tmp:
        cat = Catalog(Path(tmp), fetchers={"hoyo": lambda: {"nap": {"by_id": {}, "by_name": {}, "errors": []}}},
                      download_icons=False)
        hit = cat.lookup("nap", "1601", "挽昼", "代理人")
        expect_avatar = (
            "https://act-webstatic.mihoyo.com/game_record/zzzv2/role_square_avatar/"
            "role_square_avatar_1601.png"
        )
        check("缺图鉴的代理人拼 role_square_avatar", hit and hit["icon"] == expect_avatar, hit)
        check("音擎缺图鉴不乱拼", cat.lookup("nap", "14160", "蜃炎梦火", "音擎") is None)
        check("邦布缺图鉴不乱拼", cat.lookup("nap", "54024", "梦游布", "邦布") is None)
        check("代理人非数字 id 不乱拼", cat.lookup("nap", "abc", "某人", "代理人") is None)
        check("不传 item_type 不乱拼", cat.lookup("nap", "1601", "挽昼") is None)

    with tempfile.TemporaryDirectory() as tmp:
        cat = Catalog(Path(tmp), fetchers={"hoyo": lambda: {
            "nap": {"by_id": {}, "by_name": {"挽昼": {"name": "挽昼", "icon": "https://meta/1601.png"}}, "errors": []},
        }}, download_icons=False)
        hit = cat.lookup("nap", "1601", "挽昼", "代理人")
        check("元数据有图优先于拼 URL", hit and hit["icon"] == "https://meta/1601.png", hit)


def test_attach_passes_item_type():
    print("[5] attach_game 透传 item_type")
    with tempfile.TemporaryDirectory() as tmp:
        cat = Catalog(Path(tmp), fetchers={"hoyo": lambda: {
            "nap": {"by_id": {}, "by_name": {}, "errors": []},
        }}, download_icons=False)
        payload = {
            "game_code": "nap",
            "recent": [
                {"name": "挽昼", "item_id": "1601", "item_type": "代理人"},
                {"name": "梦游布", "item_id": "54024", "item_type": "邦布"},
            ],
            "pools": [],
            "top_items": [],
        }
        cat.attach_game(payload)
        expect_avatar = (
            "https://act-webstatic.mihoyo.com/game_record/zzzv2/role_square_avatar/"
            "role_square_avatar_1601.png"
        )
        check("代理人拿到兜底 icon_url", payload["recent"][0].get("icon_url") == expect_avatar,
              payload["recent"][0])
        check("邦布不误挂代理人头像", not payload["recent"][1].get("icon_url"), payload["recent"][1])


def main():
    test_primary_source()
    test_legacy_fallback()
    test_all_fail_reports()
    test_lookup_fallback()
    test_attach_passes_item_type()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {', '.join(FAILURES)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
