# -*- coding: utf-8 -*-
"""异环「最近获得」官方 CDN 头像/弧盘图标兜底回归（2026-12-27）。

起因：用户拿异环抽卡页「最近获得」截图反馈「这一批也没有图像」——12 张卡片里
`e8=Q#`（弧盘）、`妮夏`（限定角色）、`静候彩铃`（弧盘）只显示首字色块，其余
弧盘（wiki.mysqil.com）和角色（官网 role-tab）正常。

根因：异环图鉴只从三处取图标——导出器名称表只有名字没有图标 URL、官网 CSS
`role-tab` 只覆盖部分老角色（妮夏不在 `NTE_SLUG_NAMES`/官网页签里）、环世全鉴
`/weapons /characters` 尚未收录 1.6 新角色/新弧盘。这三项在 `meta.json` 里
`icon=""`，QML `RoundedIcon` 拿不到 `icon_url`/`icon_path` 就退回首字。

修复：接入塔吉多官方名片 H5 bundle 使用的静态素材 CDN（`NTE_ASSET_BASE`）：
  - 角色（纯数字 item_id）：`/character/tall/<id>.PNG`（大写后缀，200×200 方图）
  - 弧盘（`fork_` 前缀 item_id）：`/character/fork/<id>.png`（小写后缀，256×256 方图）
在 `lookup` 内按 item_id 兜底，不依赖 24h 元数据 TTL；图鉴已有图标优先。

本套件全离线打桩，不访问外网、不写生产库与生产缓存。
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

import game_auto.gacha.catalog as catalog_mod  # noqa: E402
import game_auto.gacha.hub as hub_mod  # noqa: E402
from game_auto.gacha.catalog import Catalog, NTE_ASSET_BASE  # noqa: E402

FAILURES = []
FAKE_UID = "250000009999"


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class _NoNetworkCatalog(Catalog):
    def _network_forbidden(self, *args, **kwargs):
        raise AssertionError("本用例不应触发图鉴元数据联网抓取")

    def load(self, force: bool = False):
        cached = self._memory or self._read_cache()
        if cached is None:
            return self._empty()
        return cached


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
    Image.new("RGBA", (64, 64), (80, 140, 200, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _write_cache(cache_dir: Path, nte: dict) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": int(time.time()),
        "games": {"nte": nte},
        "errors": [],
    }
    (cache_dir / "meta.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_lookup_official_cdn_fallback() -> None:
    print("[1] 缺图条目按 item_id 拼官方 CDN（角色 .PNG 大写 / 弧盘 .png 小写），不受 TTL 限制")
    with tempfile.TemporaryDirectory() as tmp:
        cache_dir = Path(tmp)
        # 模拟 24h TTL 内、修复前写入的旧缓存：三项 icon 均为空串
        _write_cache(cache_dir, {
            "items": {
                "1078": {"name": "妮夏", "icon": "", "rarity": 5},
                "fork_nitsa": {"name": "e8=Q#", "icon": "", "rarity": 5},
                "fork_elyms": {"name": "静候彩铃", "icon": "", "rarity": 5},
                "DiceNormal": {"name": "捏造骰子", "icon": "", "rarity": 3},
            },
            "by_name": {
                "妮夏": {"name": "妮夏", "icon": ""},
                "e8=Q#": {"name": "e8=Q#", "icon": ""},
            },
        })
        cat = _NoNetworkCatalog(cache_dir, fetchers={}, download_icons=False)
        cases = [
            ("1078", "妮夏", "character", f"{NTE_ASSET_BASE}/character/tall/1078.PNG"),
            ("fork_nitsa", "e8=Q#", "weapon", f"{NTE_ASSET_BASE}/character/fork/fork_nitsa.png"),
            ("fork_elyms", "静候彩铃", "weapon", f"{NTE_ASSET_BASE}/character/fork/fork_elyms.png"),
        ]
        for item_id, name, item_type, expected in cases:
            hit = cat.lookup("nte", item_id, name, item_type)
            check(f"{name} 拿到官方 CDN 图标", bool(hit) and hit.get("icon") == expected, hit)
            check(f"{name} 兜底名称正确", bool(hit) and hit.get("name") == name, hit)

        # 非角色/非弧盘 ID 不乱拼
        for item_id, name in (("DiceNormal", "捏造骰子"), ("Fashion_1075_x", "时装"), ("", "无名")):
            hit = cat.lookup("nte", item_id, name)
            check(f"非角色/弧盘 ID {item_id!r} 不拼 CDN", not (hit or {}).get("icon"), hit)


def test_lookup_priority_and_by_name() -> None:
    print("[2] 图鉴已有图优先；items 无图但 by_name 有图时不错过")
    with tempfile.TemporaryDirectory() as tmp:
        cache_dir = Path(tmp)
        _write_cache(cache_dir, {
            "items": {
                "1003": {"name": "早雾", "icon": "", "rarity": 5},
                "fork_old": {"name": "旧弧盘", "icon": "https://wiki.example/old.webp"},
            },
            "by_name": {
                "早雾": {"name": "早雾", "icon": "https://yh.wanmei.com/role-tab-zaowu.png"},
                "fork_old": {"name": "fork_old_by_name", "icon": "https://wiki.example/byname.webp"},
            },
        })
        cat = _NoNetworkCatalog(cache_dir, fetchers={}, download_icons=False)

        hit = cat.lookup("nte", "1003", "早雾", "character")
        check("items 空图回退 by_name 已有图（而非直接拼 CDN）",
              hit and hit.get("icon") == "https://yh.wanmei.com/role-tab-zaowu.png", hit)

        hit2 = cat.lookup("nte", "fork_old", "旧弧盘", "weapon")
        check("items 有图优先于 by_name 与 CDN",
              hit2 and hit2.get("icon") == "https://wiki.example/old.webp", hit2)


class _FakeNteDB:
    def get_gacha_records(self, game_code: str, uid: str):
        assert game_code == "nte"
        base = [
            ("1078", "妮夏", "限定棋盘", "1", "character"),
            ("1090", "曳尔沐", "限定棋盘", "1", "character"),
            ("1003", "早雾", "标准棋盘", "2", "character"),
            ("fork_nitsa", "e8=Q#", "弧盘研募", "3", "weapon"),
            ("fork_elyms", "静候彩铃", "弧盘研募", "3", "weapon"),
            ("fork_jingmotingyuan", "茶花会", "弧盘研募", "3", "weapon"),
        ]
        rows = []
        for i, (item_id, name, pool, uigf, itype) in enumerate(base):
            rows.append({
                "item_id": item_id, "name": name, "gacha_type": pool,
                "uigf_gacha_type": uigf, "item_type": itype, "rank_type": "5",
                "count": 1, "record_id": f"fake_{i}", "raw_json": "{}",
                "time": f"2026-12-17 19:{55 - i:02d}:00",
            })
        return rows

    def get_latest_gacha_import(self, game_code: str, uid: str):
        return {"imported_at": "2026-12-17 19:55:20"}


def test_hub_end_to_end_icons() -> None:
    print("[3] hub.build_hub_payload / build_high_rarity_records → attach_game 全部落本地头像")
    with tempfile.TemporaryDirectory() as tmp:
        cache_dir = Path(tmp)
        _write_cache(cache_dir, {
            "items": {
                "1090": {"name": "曳尔沐", "icon": f"{NTE_ASSET_BASE}/character/tall/1090.PNG"},
            },
            "by_name": {
                "茶花会": {"name": "茶花会", "icon": "https://wiki.example/chahua.webp"},
            },
        })
        cat = _NoNetworkCatalog(cache_dir, fetchers={}, download_icons=True)
        png_bytes = _make_tiny_png()
        requested: list[str] = []

        def fake_urlopen(req, timeout=None):
            requested.append(req.full_url)
            return _BytesResp(png_bytes)

        old_urlopen = catalog_mod.urlopen
        old_snap = hub_mod._load_nte_snapshot
        catalog_mod.urlopen = fake_urlopen
        hub_mod._load_nte_snapshot = lambda uid: {}
        try:
            payload = hub_mod.build_hub_payload(_FakeNteDB(), "nte", FAKE_UID, catalog=cat)
            recs = hub_mod.build_high_rarity_records(_FakeNteDB(), "nte", FAKE_UID, catalog=cat)
            # 第二次装配应全部命中本地文件缓存，不再重复下载
            requested.clear()
            hub_mod.build_hub_payload(_FakeNteDB(), "nte", FAKE_UID, catalog=cat)
        finally:
            catalog_mod.urlopen = old_urlopen
            hub_mod._load_nte_snapshot = old_snap

        recent = payload.get("recent") or []
        check("recent 有数据", len(recent) == 6, len(recent))
        from urllib.parse import unquote, urlparse

        def _local_exists(uri: str) -> bool:
            parsed = urlparse(uri)
            return parsed.scheme == "file" and Path(unquote(parsed.path.lstrip("/"))).is_file()

        check("recent 全部带 icon_url 且本地 icon_path 文件存在",
              all(r.get("icon_url") and _local_exists(r.get("icon_path", "")) for r in recent),
              [(r.get("name"), r.get("icon_url"), r.get("icon_path")) for r in recent])
        by_name = {r["name"]: r for r in recent}
        check("妮夏走官方 tall CDN", by_name["妮夏"]["icon_url"].endswith("/character/tall/1078.PNG"))
        check("e8=Q# 走官方 fork CDN", by_name["e8=Q#"]["icon_url"].endswith("/character/fork/fork_nitsa.png"))
        check("静候彩铃走官方 fork CDN", by_name["静候彩铃"]["icon_url"].endswith("/character/fork/fork_elyms.png"))
        check("已有 wiki 图的茶花会优先保留 wiki 图", by_name["茶花会"]["icon_url"] == "https://wiki.example/chahua.webp")
        check("出金明细 records 同样全部有本地头像",
              len(recs.get("records") or []) == 6
              and all(r.get("icon_path", "").startswith("file:") for r in recs["records"]))
        check("第二次装配命中本地图标缓存（0 次重复下载）", requested == [], requested)


def main() -> int:
    test_lookup_official_cdn_fallback()
    test_lookup_priority_and_by_name()
    test_hub_end_to_end_icons()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {', '.join(FAILURES)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
