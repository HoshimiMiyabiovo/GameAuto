# -*- coding: utf-8 -*-
"""蓝色星原「最近获得」头像图鉴回归（2026-12-27）。

起因：用户拿蓝色星原抽卡页「最近获得」截图问头像来源——涂山小玉 / 红宝石都只显示
绿色圆形首字（涂 / 红）。根因不是图片加载失败，而是 `gacha/catalog.py` 的 fetcher、
`_empty`/`_merge`、`lookup` 里根本没有 `azur_promilia` 分支，`icon_url`/`icon_path`
从未被填充。

本套件锁（全离线打桩，不访问外网）：
1. BWIKI `action=ask` 角色 + 灵子查询解析 `Id`/`名称`/`图片`，分页与请求头（带 Referer）正确；
2. HTTP 567 风控限流触发退避重试后成功；4xx（非 429）不重试；
3. `imageinfo` 批量解析处理 `normalized`/`redirects`/下划线与空格差异，返回 URL 精确挂回原文件；
4. 补漏只从映射表 `1:`（角色）类型取缺失 ID 拼角色头像文件名去 imageinfo 验证：SMW 未单列的
   199002 补上、灵子 `9:` 不拼角色文件名、imageinfo 查无图的 999999 不写入 by_id；
5. `Catalog` 对 `azur_promilia` 的 `_merge` 保留旧数据合并新数据、`lookup` 按 id 优先按名兜底
   （同名「星临者」两个不同 item_id 各取各的头像），失败回退旧缓存且不抛错；
6. 24h 内旧缓存缺少 `azur_promilia` 桶时只补抓蓝原一个源，不全量重抓其他源，失败 5 分钟节流；
7. `hub.build_hub_payload` → `Catalog.attach_game` 端到端给 `recent` 与 `records` 挂上
   `icon_url` / `icon_path`（灵子 5 位 ID 与角色 6 位 ID 都支持）。

跑法：.venv\\Scripts\\python.exe tests\\suite_gacha_catalog_azur_20261227.py
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import urllib.error
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

import game_auto.gacha.azur_promilia_sync as azur_sync_mod  # noqa: E402
import game_auto.gacha.catalog as catalog_mod  # noqa: E402
import game_auto.gacha.hub as hub_mod  # noqa: E402
from game_auto.gacha.catalog import Catalog  # noqa: E402

FAILURES: list[str] = []
FAKE_UID = "250000000001"


def check(name: str, cond: bool, detail: object = "") -> None:
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class _FakeResp:
    def __init__(self, payload: dict, encoding: str = "") -> None:
        self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.headers = {"Content-Encoding": encoding} if encoding else {}

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *_args: object) -> bool:
        return False

    def read(self) -> bytes:
        return self._body


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(catalog_mod.AZUR_WIKI_API, code, f"HTTP {code}", {}, None)


def _patch_urlopen(fake):
    old_urlopen = catalog_mod.urlopen
    old_sleep = catalog_mod.time.sleep
    sleeps: list[float] = []
    catalog_mod.urlopen = fake
    catalog_mod.time.sleep = lambda sec: sleeps.append(sec)
    return old_urlopen, old_sleep, sleeps


def _restore_urlopen(old_urlopen, old_sleep) -> None:
    catalog_mod.urlopen = old_urlopen
    catalog_mod.time.sleep = old_sleep


def _patch_mapping(mapping: dict):
    old = azur_sync_mod.load_mapping
    azur_sync_mod.load_mapping = lambda path=None: mapping
    return old


def _restore_mapping(old) -> None:
    azur_sync_mod.load_mapping = old


def test_smw_and_headers() -> None:
    print("[1] BWIKI SMW 角色/灵子抓取与请求头、分页")
    captured = []

    def fake_urlopen(req, timeout=None):
        parsed = urlparse(req.full_url)
        params = parse_qs(parsed.query)
        headers = {k.lower(): v for k, v in req.headers.items()}
        captured.append((params, headers))
        action = params.get("action", [""])[0]
        query = params.get("query", [""])[0]
        if action == "ask" and "分类:角色" in query:
            import re as _re
            m = _re.search(r"\|offset=(\d+)", query)
            offset = int(m.group(1)) if m else 0
            # 模拟 50 条首页 + 1 条次页，验证分页真的翻到 offset=50
            if offset == 0:
                results = {
                    f"角色{i:03d}": {"printouts": {"Id": [f"20{i:04d}"], "名称": [f"角色{i:03d}"]}}
                    for i in range(50)
                }
            elif offset == 50:
                results = {"涂山小玉": {"printouts": {"Id": ["101010"], "名称": ["涂山小玉"]}}}
            else:
                results = {}
            return _FakeResp({"query": {"results": results}})
        if action == "ask" and "分类:灵子" in query:
            results = {
                "修行中": {
                    "printouts": {
                        "Id": ["10021"],
                        "名称": ["修行中"],
                        "图片": ["tex_icon_soulessenceb_101008_021.png"],
                    }
                }
            }
            return _FakeResp({"query": {"results": results}})
        if action == "query" and params.get("prop") == ["imageinfo"]:
            titles = params["titles"][0].split("|")
            pages = {}
            for idx, t in enumerate(titles):
                pages[str(idx + 1)] = {
                    "title": t.replace("File:", "文件:"),
                    "imageinfo": [{"url": f"https://patchwiki.biligame.com/images/{idx}.png"}],
                }
            return _FakeResp({"query": {"pages": pages}})
        raise AssertionError(f"unexpected request: {req.full_url}")

    old_mapping = _patch_mapping({"items": {"1:101010": {"name": "涂山小玉"}}})
    old_urlopen, old_sleep, _ = _patch_urlopen(fake_urlopen)
    try:
        data = catalog_mod._fetch_azur_promilia_icons()
    finally:
        _restore_urlopen(old_urlopen, old_sleep)
        _restore_mapping(old_mapping)

    asks = [params for params, _ in captured if params.get("action") == ["ask"]]
    check("角色 SMW 触发两页查询", any("|offset=50" in p.get("query", [""])[0] for p in asks),
          [p.get("query") for p in asks])
    check("角色与灵子分类都查了",
          any("分类:角色" in p.get("query", [""])[0] for p in asks)
          and any("分类:灵子" in p.get("query", [""])[0] for p in asks))
    check("灵子查询带 ?图片 字段", any("分类:灵子" in p.get("query", [""])[0] and "?图片" in p.get("query", [""])[0] for p in asks))
    check("涂山小玉按 id 解析到头像",
          data["by_id"].get("101010", {}).get("name") == "涂山小玉"
          and data["by_id"]["101010"]["icon"].startswith("https://"), data["by_id"].get("101010"))
    check("灵子修行中解析到图标", data["by_id"].get("10021", {}).get("name") == "修行中")
    headers = captured[0][1]
    check("请求带 Referer", headers.get("referer") == catalog_mod.AZUR_WIKI_ORIGIN, headers)
    check("请求带 UA", bool(headers.get("user-agent")))


def test_rate_limit_retry_and_imageinfo_mapping() -> None:
    print("[2] HTTP 567 退避重试 + imageinfo 文件名/重定向精确回映射 + 补漏过滤")
    calls = {"imageinfo": 0}
    requested_titles: list[str] = []

    def fake_urlopen(req, timeout=None):
        params = parse_qs(urlparse(req.full_url).query)
        if params.get("action") == ["ask"]:
            if "分类:角色" in params.get("query", [""])[0]:
                # SMW 只列 199001（男女主合页），199002 只能由映射表补漏进来
                return _FakeResp({"query": {"results": {
                    "涂山小玉": {"printouts": {"Id": ["101010"], "名称": ["涂山小玉"]}},
                    "星临者": {"printouts": {"Id": ["199001"], "名称": ["星临者"]}},
                }}})
            return _FakeResp({"query": {"results": {
                "修行中": {"printouts": {"Id": ["10021"], "名称": ["修行中"],
                                           "图片": ["tex_icon_soulessenceb_101008_021.png"]}},
            }}})
        # imageinfo 第一次抛 567，第二次成功
        titles = params["titles"][0].split("|")
        requested_titles.extend(titles)
        calls["imageinfo"] += 1
        if calls["imageinfo"] == 1:
            raise _http_error(567)
        pages = {}
        norm = []
        redirects = []
        for idx, raw in enumerate(titles):
            # 模拟 MediaWiki：前缀规范化 + 部分文件走重定向到另一个文件名
            norm_title = raw.replace("File:Tex", "文件:Tex").replace("_", " ")
            norm.append({"from": raw, "to": norm_title})
            final_title = norm_title
            if "199001" in raw:
                final_title = "文件:Tex icon hero m 199001_alt.png"
                redirects.append({"from": norm_title, "to": final_title})
            # 999999 模拟 BWIKI 上不存在的头像文件（imageinfo 为空）
            if "999999" not in raw:
                pages[str(100 + idx)] = {
                    "title": final_title,
                    "imageinfo": [{"url": f"https://patchwiki.biligame.com/images/{idx}.png"}],
                }
        return _FakeResp({"query": {"normalized": norm, "redirects": redirects, "pages": pages}})

    fake_mapping = {"items": {
        "1:101010": {"name": "涂山小玉"},
        "1:199001": {"name": "星临者"},
        "1:199002": {"name": "星临者"},
        "1:999999": {"name": "不存在角色"},
        "9:10021": {"name": "修行中"},
    }}
    old_mapping = _patch_mapping(fake_mapping)
    old_urlopen, old_sleep, sleeps = _patch_urlopen(fake_urlopen)
    try:
        data = catalog_mod._fetch_azur_promilia_icons()
        # 非重试型 4xx（如 403）直接抛出、不重试
        single_calls = {"n": 0}

        def fail_403(req, timeout=None):
            single_calls["n"] += 1
            raise _http_error(403)

        catalog_mod.urlopen = fail_403
        raised = False
        try:
            catalog_mod._azur_wiki_get({"action": "ask"}, retries=3)
        except urllib.error.HTTPError as exc:
            raised = exc.code == 403
        finally:
            catalog_mod.urlopen = fake_urlopen
    finally:
        _restore_urlopen(old_urlopen, old_sleep)
        _restore_mapping(old_mapping)

    check("567 触发一次退避后成功", calls["imageinfo"] == 2 and any(s >= 0.8 for s in sleeps), (calls, sleeps))
    check("403 不进入风控重试", raised and single_calls["n"] == 1, (raised, single_calls))
    by_id = data["by_id"]
    check("涂山小玉头像解析成功", by_id.get("101010", {}).get("icon", "").startswith("https://"), by_id)
    check("星临者 199001 走重定向到自己的目标图而非别人的图",
          by_id.get("199001", {}).get("icon") != by_id.get("199002", {}).get("icon")
          and bool(by_id.get("199001", {}).get("icon"))
          and bool(by_id.get("199002", {}).get("icon")), by_id)
    check("灵子修行中按图片字段拿到图标",
          by_id.get("10021", {}).get("name") == "修行中"
          and by_id["10021"]["icon"].startswith("https://"), by_id.get("10021"))
    check("同名条目 by_name 有兜底", bool((data["by_name"].get("星临者") or {}).get("icon")))
    check("映射表补漏合页角色 199002（SMW 只列 199001，199002 文件存在则补上）",
          by_id.get("199002", {}).get("icon", "").startswith("https://")
          and by_id.get("199002", {}).get("name") == "星临者", by_id.get("199002"))
    check("补漏候选含 199002（证明不是 SMW 直接返回的）",
          any("199002" in t and "hero" in t for t in requested_titles), requested_titles[:5])
    check("灵子 9: 不被补漏拼成角色头像文件名",
          not any("hero m 10021" in t for t in requested_titles), requested_titles)
    check("imageinfo 无图的 999999 补漏不盲拼 URL、不入库",
          "999999" not in by_id and not any("999999" in n for n in data["by_name"]), by_id.get("999999"))
    check("全链路成功不记 errors", not data.get("errors"), data.get("errors"))


def test_fetch_failure_keeps_errors_not_raise() -> None:
    print("[3] 蓝原列表全失败只记 errors 不抛异常")

    def boom(req, timeout=None):
        raise urllib.error.URLError("network down")

    old_mapping = _patch_mapping({"items": {}})
    old_urlopen, old_sleep, _ = _patch_urlopen(boom)
    try:
        data = catalog_mod._fetch_azur_promilia_icons()
    finally:
        _restore_urlopen(old_urlopen, old_sleep)
        _restore_mapping(old_mapping)
    check("失败返回空字典表结构", data["by_id"] == {} and data["by_name"] == {}, data)
    check("角色与灵子错误都记录", len(data["errors"]) >= 2, data["errors"])


def test_lookup_and_merge() -> None:
    print("[4] lookup 按 id 优先、按名兜底、同名多 id 区分 + _merge 保留旧缓存")
    with tempfile.TemporaryDirectory() as tmp:
        fetch_result = {
            "by_id": {
                "101010": {"name": "涂山小玉", "icon": "https://cdn/101010.png"},
                "103002": {"name": "红宝石", "icon": "https://cdn/103002.png"},
                "199001": {"name": "星临者", "icon": "https://cdn/199001.png"},
                "199002": {"name": "星临者", "icon": "https://cdn/199002.png"},
                "10021": {"name": "修行中", "icon": "https://cdn/10021.png"},
            },
            "by_name": {
                "涂山小玉": {"name": "涂山小玉", "icon": "https://cdn/101010.png"},
                "红宝石": {"name": "红宝石", "icon": "https://cdn/103002.png"},
                "星临者": {"name": "星临者", "icon": "https://cdn/199001.png"},
                "修行中": {"name": "修行中", "icon": "https://cdn/10021.png"},
            },
            "errors": [],
        }
        cat = Catalog(Path(tmp), fetchers={"azur_promilia": lambda: fetch_result}, download_icons=False)
        check("涂山小玉按 id+类型查到头像",
              (cat.lookup("azur_promilia", "101010", "涂山小玉", "角色") or {}).get("icon") == "https://cdn/101010.png")
        check("红宝石（角色）查到头像而非当武器",
              (cat.lookup("azur_promilia", "103002", "红宝石", "角色") or {}).get("icon") == "https://cdn/103002.png")
        check("灵子修行中（item_type=灵子）查到图标",
              (cat.lookup("azur_promilia", "10021", "修行中", "灵子") or {}).get("icon") == "https://cdn/10021.png")
        check("同名星临者按 item_id 区分男女主",
              (cat.lookup("azur_promilia", "199002", "星临者", "角色") or {}).get("icon") == "https://cdn/199002.png")
        check("缺 item_id 时按名兜底",
              (cat.lookup("azur_promilia", "", "修行中", "灵子") or {}).get("icon") == "https://cdn/10021.png")
        check("未知 id 未知名字返回 None", cat.lookup("azur_promilia", "999999", "不存在", "角色") is None)

        # _merge：刷新只回新角色，旧灵子与旧角色不丢
        old = cat.load(force=True)
        partial = {"by_id": {"101014": {"name": "兰香子", "icon": "https://cdn/101014.png"}},
                   "by_name": {"兰香子": {"name": "兰香子", "icon": "https://cdn/101014.png"}},
                   "errors": []}
        merged = cat._merge(old, {"azur_promilia": partial})
        az = merged["games"]["azur_promilia"]
        check("_merge 新旧蓝原条目并集",
              "101010" in az["by_id"] and "101014" in az["by_id"] and "10021" in az["by_id"], list(az["by_id"]))

        # 抓取抛错时回退旧缓存
        cat.fetchers = {"azur_promilia": lambda: (_ for _ in ()).throw(RuntimeError("boom"))}
        restored = cat.load(force=True)
        check("蓝原抓取失败回退旧缓存",
              (restored["games"]["azur_promilia"]["by_id"].get("101010") or {}).get("name") == "涂山小玉")


def test_missing_bucket_refresh_in_fresh_ttl() -> None:
    print("[5] TTL 内旧缓存缺蓝原桶：只补蓝原源、不全量重抓五源、5 分钟节流")
    with tempfile.TemporaryDirectory() as tmp:
        cache_dir = Path(tmp)
        # 预写一份 10 分钟前生成、没有 azur_promilia 桶的旧 meta.json
        old_meta = {
            "updated_at": int(catalog_mod.time.time()) - 600,
            "games": {"hk4e": {"by_id": {"15301": {"name": "旧武器", "icon": "https://x/old.png"}}, "by_name": {}}},
            "errors": [],
        }
        (cache_dir / "meta.json").write_text(json.dumps(old_meta, ensure_ascii=False), encoding="utf-8")
        calls = {"hoyo": 0, "azur": 0}

        def count_hoyo():
            calls["hoyo"] += 1
            raise AssertionError("不该为了补蓝原去重抓 hoyo")

        def count_azur():
            calls["azur"] += 1
            return {"by_id": {"101010": {"name": "涂山小玉", "icon": "https://cdn/101010.png"}},
                    "by_name": {}, "errors": []}

        cat = Catalog(cache_dir, fetchers={"hoyo": count_hoyo, "azur_promilia": count_azur}, download_icons=False)
        hit = cat.lookup("azur_promilia", "101010", "涂山小玉", "角色")
        check("缺桶旧缓存补刷后立即可查头像", hit and hit["icon"] == "https://cdn/101010.png", hit)
        check("只调用了蓝原源，未触发其他源全量刷新", calls == {"hoyo": 0, "azur": 1}, calls)

        # 补刷成功后已写盘：新实例命中蓝原桶，不再重复补抓
        cat_reloaded = Catalog(cache_dir, fetchers={"hoyo": count_hoyo, "azur_promilia": count_azur},
                               download_icons=False)
        reloaded = cat_reloaded.load()
        check("补刷结果已持久化，新实例不再补抓",
              (reloaded["games"]["azur_promilia"]["by_id"].get("101010") or {}).get("name") == "涂山小玉"
              and calls == {"hoyo": 0, "azur": 1}, (calls, reloaded["games"].get("azur_promilia")))

        # 若蓝原抓取失败，TTL 内 5 分钟内不再反复联网
        fail_calls = {"n": 0}

        def fail_azur():
            fail_calls["n"] += 1
            return {"by_id": {}, "by_name": {}, "errors": ["蓝原: boom"]}

        (cache_dir / "meta.json").write_text(json.dumps(old_meta, ensure_ascii=False), encoding="utf-8")
        cat2 = Catalog(cache_dir, fetchers={"hoyo": count_hoyo, "azur_promilia": fail_azur}, download_icons=False)
        outs = [cat2.load() for _ in range(3)]
        check("补刷失败不污染旧缓存（旧 hk4e 保留、蓝原为空）",
              all("101010" not in (o.get("games", {}).get("azur_promilia", {}).get("by_id") or {})
                  and (o.get("games", {}).get("hk4e", {}).get("by_id") or {}).get("15301")
                  for o in outs), [o.get("games") for o in outs])
        check("补刷失败 5 分钟内节流只试一次", fail_calls["n"] == 1, fail_calls)


class _FakeDB:
    def get_gacha_records(self, game_code: str, uid: str):
        return [
            {"item_id": "101010", "item_type": "角色", "name": "涂山小玉", "rank_type": "5",
             "count": 1, "record_id": "r2_6", "gacha_type": "弦定观测", "uigf_gacha_type": "category:1",
             "time": "2026-11-28 10:23:00", "import_id": 1, "id": 2},
            {"item_id": "103002", "item_type": "角色", "name": "红宝石", "rank_type": "5",
             "count": 1, "record_id": "r1_10", "gacha_type": "新手观测", "uigf_gacha_type": "category:8",
             "time": "2026-11-28 10:22:00", "import_id": 1, "id": 1},
            {"item_id": "10021", "item_type": "灵子", "name": "修行中", "rank_type": "5",
             "count": 1, "record_id": "r0_1", "gacha_type": "恒序观测", "uigf_gacha_type": "category:10",
             "time": "2026-11-27 09:00:00", "import_id": 1, "id": 3},
        ]

    def get_latest_gacha_import(self, game_code: str, uid: str):
        return {"imported_at": "2026-11-28 10:23:00"}


def test_hub_end_to_end_icons() -> None:
    print("[6] hub.build_hub_payload → Catalog.attach_game 端到端拿到 icon_path")
    png_bytes = _make_tiny_png()
    with tempfile.TemporaryDirectory() as tmp:
        cat = Catalog(
            Path(tmp),
            fetchers={"azur_promilia": lambda: {
                "by_id": {
                    "101010": {"name": "涂山小玉", "icon": "https://cdn.example/101010.png"},
                    "103002": {"name": "红宝石", "icon": "https://cdn.example/103002.png"},
                    "10021": {"name": "修行中", "icon": "https://cdn.example/10021.png"},
                },
                "by_name": {},
                "errors": [],
            }},
        )
        old_urlopen = catalog_mod.urlopen
        catalog_mod.urlopen = lambda req, timeout=None: _BytesResp(png_bytes)
        try:
            payload = hub_mod.build_hub_payload(_FakeDB(), "azur_promilia", FAKE_UID, catalog=cat)
            recs = hub_mod.build_high_rarity_records(_FakeDB(), "azur_promilia", FAKE_UID, catalog=cat)
        finally:
            catalog_mod.urlopen = old_urlopen

    recent = payload.get("recent") or []
    check("蓝原 recent 有 3 条", len(recent) == 3, [r.get("name") for r in recent])
    check("涂山小玉/红宝石 recent 都有本地 icon_path",
          all(r.get("icon_path", "").startswith("file:") for r in recent[:2]),
          [(r.get("name"), r.get("icon_path")) for r in recent])
    check("灵子记录也有 icon_path", any(r.get("name") == "修行中" and r.get("icon_path") for r in recent))
    check("出金明细 records 同样挂上 icon_path",
          recs.get("records") and all(r.get("icon_path", "").startswith("file:") for r in recs["records"]),
          recs.get("records"))


class _BytesResp:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.headers: dict = {}

    def __enter__(self) -> "_BytesResp":
        return self

    def __exit__(self, *_args: object) -> bool:
        return False

    def read(self) -> bytes:
        return self._data


def _make_tiny_png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (64, 64), (200, 120, 160, 255)).save(buf, format="PNG")
    return buf.getvalue()


def main() -> int:
    test_smw_and_headers()
    test_rate_limit_retry_and_imageinfo_mapping()
    test_fetch_failure_keeps_errors_not_raise()
    test_lookup_and_merge()
    test_missing_bucket_refresh_in_fresh_ttl()
    test_hub_end_to_end_icons()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {', '.join(FAILURES)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
