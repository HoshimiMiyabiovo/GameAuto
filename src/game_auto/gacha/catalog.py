"""抽卡图鉴（名称 + 头像）与本地图片缓存。

七个游戏的名称/头像都在这里补齐（暖暖只有文字图鉴层，头像 URL 由
item_id 直接拼出，不需要元数据抓取）：
  - 原神/星铁/绝区零：米哈游官方活动配置接口（按 item_id）
  - 原神补名字头像：米游社观测枢（抽卡记录 item_id 为空时按名字兜底）
  - 鸣潮：库街区 WIKI 图鉴（接口失败则无头像，不影响页面）
  - 终末地：官网干员页 + 社区武器表
  - 异环：NTE_Gacha_Exporter 名称表 + 官网立绘/头像
  - 无限暖暖：gongeo.us CDN 部件图标（与名称/星级同源的社区数据站）

铁律：元数据表（名称/图标 URL）24 小时刷新，抓取失败一律回退旧缓存；头像下载失败只影响图片，不让抽卡页报错。
图标文件按 URL 哈希落盘、长期复用不重下（2026-11-29 定案：已上线物品的图不会变，
文件在就直接用，只有缺失才重新下载）；以 file:/// URI 交给 QML，避免 QML 每次走网络。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import re
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.request import Request, urlopen

from ..services.file_ownership import ensure_owner_full_control
from ..services.safe_log import safe_debug

LOGGER = logging.getLogger("GameAutomation")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
TTL = 24 * 60 * 60
DOWNLOAD_LIMIT = 240

ENDFIELD_OPERATOR_PAGE = "https://endfield.hypergryph.com/operator"
ENDFIELD_ITEM_CDN = "https://gcore.jsdelivr.net/gh/BoxCatTeam/endfield-cat-metadata@master"
NTE_MAIN_PAGE = "https://yh.wanmei.com/main.html"
# 名称表 CDN 多镜像：cdn.jsdelivr.net 在部分网络下被重置（2026-11-29 实测 SSL EOF/
# WinError 10054），fastly/gcore 镜像同仓库同内容，逐个试到通为止
NTE_MAPS_HOSTS = ("cdn.jsdelivr.net", "fastly.jsdelivr.net", "gcore.jsdelivr.net")
NTE_MAPS_PATH = "gh/Anong0u0/NTE_Gacha_Exporter@main/crates/nte-assets/resources/maps/"
# 环世全鉴（wiki.mysqil.com）：武器（弧盘）没有官网页签图，物品图标只能靠它——
# /weapons /characters 列表页静态可解析，img alt 即物品名
NTE_WIKI_BASE = "https://wiki.mysqil.com"
# 无限暖暖部件头像：gongeo.us CDN（名称/星级同源的 dastrokes/gongeo.us-nikki-tracker
# imageProvider 同款路径），URL 由 item_id 直接拼出、无需联网拉元数据；
# 新部件未上架 CDN 时下载失败，自动退回文字头像。
NIKKI_ICON_CDN = "https://cdn.gongeo.us/images/items/icons"
# 绝区零图鉴：Starward 现行静态源是 game-assets 路径；旧的 metadata/v1/zzz 停在
# 3.1-2（206 条），3.4（2026-12-02）新出的 挽昼/蜃炎梦火/星韵流彩/梦游布 全缺，
# 「最近获得」只能显示首字色块。老路径留着当兜底（新源偶发失败时至少还有旧图）。
ZZZ_GACHA_INFO_URLS = (
    "https://starward-static.scighost.com/game-assets/zzz/gacha/ZZZGachaInfo.nap_cn.zh-cn.json",
    "https://starward-static.scighost.com/metadata/v1/zzz/ZZZGachaInfo.nap_cn.zh-cn.json",
)
# 绝区零代理人方形头像 URL 由 item_id 直接拼出（1401/1601 等实测 200），
# 图鉴元数据滞后于卡池时用它兜底（仅 item_type=代理人 才拼，音擎/邦布不是这个路径）。
ZZZ_SQUARE_AVATAR_URL = (
    "https://act-webstatic.mihoyo.com/game_record/zzzv2/role_square_avatar/"
    "role_square_avatar_{item_id}.png"
)
ENDFIELD_SLUG_ALIAS = {
    "azrila": "alesh",
    "aglina": "gilberta",
    "laevat": "laevatain",
    "wulfa": "wulfgard",
    "pograni": "pogranichnik",
}
NTE_SLUG_NAMES = {
    "mingyin": "明音凛", "heiyu": "黑羽", "zero-male": "伊洛伊", "zero-female": "伊洛伊",
    "canhong": "残虹", "lingke": "灵可", "zhenhong": "真红", "yi": "翳", "an": "安魂曲",
    "ka": "卡厄斯", "xun": "浔", "nanally": "娜娜莉", "mint": "薄荷", "xiaozhi": "小吱",
    "jiuyuan": "九原", "hasuoer": "哈索尔", "baicang": "白藏", "fadiya": "法帝娅",
    "yem": "曳尔沐", "zaowu": "早雾",
    "dfde": "达芙蒂尔", "zaowu": "早雾",
}


def _decode_body(raw: bytes, encoding: str = "") -> bytes:
    """服务端偶发返回压缩体却不带/带错 Content-Encoding（绝区零星穹静态站实测）。"""
    lowered = (encoding or "").lower()
    try:
        if lowered == "gzip" or raw[:2] == b"\x1f\x8b":
            return gzip.decompress(raw)
        if lowered == "br":
            try:
                import brotli
            except ImportError:
                return raw
            return brotli.decompress(raw)
    except Exception as exc:  # noqa: BLE001 - 解压失败按原文解码，由上层 JSON 解析报错
        # 上层 JSON 报错只能看出"不是 JSON"，看不出是解压失败；这里补一条 debug 留痕
        safe_debug(LOGGER, "[图鉴] 响应体解压失败，按原文解码（encoding=%s）: %s", encoding or "-", exc)
    return raw


def _http_text(url: str, timeout: int = 20) -> str:
    req = Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json"})
    with urlopen(req, timeout=timeout) as resp:
        raw = _decode_body(resp.read(), resp.headers.get("Content-Encoding") or "")
        return raw.decode("utf-8", errors="replace")


def _http_json(url: str, timeout: int = 20) -> Any:
    return json.loads(_http_text(url, timeout=timeout))


def _collect_icon_entries(node: Any, out: Dict[str, Dict[str, Any]], depth: int = 0) -> None:
    """递归收集 title/name + icon 字段；结构改版时尽量不失效。"""
    if depth > 12:
        return
    if isinstance(node, list):
        for item in node:
            _collect_icon_entries(item, out, depth + 1)
        return
    if not isinstance(node, dict):
        return
    name = node.get("title") or node.get("name") or node.get("itemName") or node.get("item_name")
    icon = (
        node.get("icon") or node.get("iconUrl") or node.get("icon_url")
        or node.get("image") or node.get("cover") or node.get("pic")
    )
    if isinstance(name, str) and isinstance(icon, str) and name.strip() and icon.startswith("http"):
        out.setdefault(name.strip(), {"name": name.strip(), "icon": icon})
    for value in node.values():
        if isinstance(value, (list, dict)):
            _collect_icon_entries(value, out, depth + 1)


def _fetch_hoyo_metadata() -> Dict[str, Dict[str, Any]]:
    """原神/星铁/绝区零官方图鉴：id -> {name, icon}。"""
    games: Dict[str, Dict[str, Any]] = {}

    def _add(game: str, item_id: Any, name: Any, icon: Any) -> None:
        if item_id in (None, "") or not name:
            return
        bucket = games.setdefault(game, {"by_id": {}, "by_name": {}, "errors": []})
        entry = {"name": str(name), "icon": str(icon or "").replace("http:", "https:")}
        bucket["by_id"][str(item_id)] = entry
        bucket["by_name"].setdefault(str(name), entry)

    try:
        data = _http_json("https://api-takumi.mihoyo.com/event/platsimulator/config?gids=2&game=hk4e")
        if data.get("retcode") == 0:
            for item in (data.get("data") or {}).get("all_avatar") or []:
                _add("hk4e", item.get("id"), item.get("name"), item.get("icon"))
            for item in (data.get("data") or {}).get("all_weapon") or []:
                _add("hk4e", item.get("id"), item.get("name"), item.get("icon"))
    except Exception as exc:
        games.setdefault("hk4e", {"by_id": {}, "by_name": {}, "errors": []})["errors"].append(f"原神: {exc}")

    try:
        data = _http_json("https://api-takumi.mihoyo.com/event/rpgsimulator/config?game=hkrpg")
        if data.get("retcode") == 0:
            for item in (data.get("data") or {}).get("avatar") or []:
                _add("hkrpg", item.get("item_id"), item.get("item_name"), item.get("new_icon_url") or item.get("icon_url"))
            for item in (data.get("data") or {}).get("equipment") or []:
                _add("hkrpg", item.get("item_id"), item.get("item_name"), item.get("new_icon_url") or item.get("icon_url"))
    except Exception as exc:
        games.setdefault("hkrpg", {"by_id": {}, "by_name": {}, "errors": []})["errors"].append(f"星铁: {exc}")

    nap_errors: List[str] = []
    for index, url in enumerate(ZZZ_GACHA_INFO_URLS):
        try:
            data = _http_json(url)
            if data.get("retcode") != 0:
                raise RuntimeError(data.get("message") or f"retcode={data.get('retcode')}")
            items = (data.get("data") or {}).get("list") or []
            if not items:
                raise RuntimeError("图鉴列表为空")
            for item in items:
                _add("nap", item.get("id"), item.get("name"), item.get("icon"))
            break
        except Exception as exc:  # noqa: BLE001 - 主源失败退老源，全失败按原口径记 errors
            nap_errors.append(f"{'主源' if index == 0 else '兜底源'}: {exc}")
    else:
        games.setdefault("nap", {"by_id": {}, "by_name": {}, "errors": []})["errors"].append(
            f"绝区零: {'; '.join(nap_errors)}"
        )
    return games


def _fetch_genshin_observatory() -> Dict[str, Dict[str, Any]]:
    """米游社观测枢：名字 -> 图标（原神 item_id 为空时兜底）。"""
    result: Dict[str, Dict[str, Any]] = {"character": {}, "weapon": {}, "errors": []}
    for channel, key in ((25, "character"), (5, "weapon")):
        try:
            data = _http_json(
                "https://api-takumi-static.mihoyo.com/common/blackboard/ys_obc/v1/home/content/list"
                f"?app_sn=ys_obc&channel_id={channel}"
            )
            if data.get("retcode") != 0:
                raise RuntimeError(data.get("message") or "retcode != 0")
            _collect_icon_entries(data.get("data", {}).get("list"), result[key])
        except Exception as exc:
            result["errors"].append(f"观测枢 {key}: {exc}")
    return result


WUWA_WIKI_PAGE = "https://api.kurobbs.com/wiki/core/catalogue/item/getPage"
# 鸣潮 WIKI 分类 ID：共鸣者 / 武器 / 声骸 / 合鸣效果 / 武器投影。
# 列表接口只取第一页（pageSize=100），共鸣者 60+ 条够用；武器/声骸按需扩展。
WUWA_WIKI_CATEGORIES = (1105, 1106, 1107, 1219, 1315)


def _kurobbs_post(path: str, data: Dict[str, Any], timeout: int = 20) -> Any:
    """库街区 WIKI 无鉴权接口：form-urlencoded + 固定请求头。

    必备三项：wiki_type=9（鸣潮）、source=h5、devcode=32 位十六进制。
    缺任意一项都会返回 500「wiki库类型不能为空」（2026-11-29 实测）。
    """
    req = Request(
        "https://api.kurobbs.com" + path,
        data=urllib.parse.urlencode(data).encode("utf-8"),
        method="POST",
        headers={
            "User-Agent": UA,
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "Accept": "application/json",
            "source": "h5",
            "wiki_type": "9",
            "devcode": uuid.uuid4().hex,
        },
    )
    with urlopen(req, timeout=timeout) as resp:
        result = json.loads(resp.read())
    code = result.get("code", result.get("status"))
    if code != 200:
        raise RuntimeError(result.get("msg") or result.get("message") or f"code {code}")
    return result.get("data")


def _fetch_wuwa_icons() -> Dict[str, Any]:
    """库街区鸣潮 WIKI：名字 -> 头像（词条卡片封面）。"""
    out: Dict[str, Any] = {"by_name": {}, "errors": []}
    for category_id in WUWA_WIKI_CATEGORIES:
        try:
            data = _kurobbs_post(
                "/wiki/core/catalogue/item/getPage",
                {"catalogueId": category_id, "pageNo": 1, "pageSize": 100},
            )
            records = (((data or {}).get("results") or {}).get("records") or [])
            for record in records:
                if not isinstance(record, dict):
                    continue
                name = str(record.get("name") or "").strip()
                content = record.get("content") or {}
                icon = str(content.get("contentUrl") or "") if isinstance(content, dict) else ""
                if name and icon.startswith("http"):
                    out["by_name"].setdefault(name, {"name": name, "icon": icon})
            time.sleep(0.05)  # 无鉴权接口轻限速
        except Exception as exc:  # noqa: BLE001 - 单分类失败不影响其他分类
            out["errors"].append(f"库街区分类 {category_id}: {exc}")
    if not out["by_name"] and not out["errors"]:
        out["errors"].append("库街区: 分类列表为空")
    return out


def _fetch_endfield_meta() -> Dict[str, Any]:
    """终末地：官网干员 + 社区武器表。"""
    out: Dict[str, Any] = {"by_slug": {}, "by_name": {}, "weapons": {}, "errors": []}
    try:
        html = _http_text(ENDFIELD_OPERATOR_PAGE, timeout=30)
        pattern = re.compile(
            r'OperatorItem_image__[A-Za-z0-9_]+" data-key="([^"]+)" '
            r'style="background-image:url\((https://[^)]+)\)"></div>'
            r'<div class="OperatorItem_contentBlock__[A-Za-z0-9_]+" data-rarity="(\d)">'
            r'<div class="OperatorItem_name__[A-Za-z0-9_]+">'
            r'<span class="OperatorItem_nameText__[A-Za-z0-9_]+"[^>]*>([^<]+)'
        )
        for match in pattern.finditer(html):
            slug, icon, rarity, name = match.group(1), match.group(2), match.group(3), match.group(4).strip()
            item = {"name": name, "icon": icon, "rarity": int(rarity or 0), "slug": slug}
            out["by_slug"][slug] = item
            out["by_name"].setdefault(name, item)
        if not out["by_slug"]:
            out["errors"].append("终末地官网干员页没有解析到数据")
    except Exception as exc:
        out["errors"].append(f"终末地官网: {exc}")

    try:
        data = _http_json(f"{ENDFIELD_ITEM_CDN}/locale/zh-CN/weapon.json", timeout=30)
        for item in data if isinstance(data, list) else []:
            item_id = str(item.get("itemid") or "")
            if not item_id.startswith("wpn_"):
                continue
            entry = {
                "name": str(item.get("name") or "").strip(),
                "icon": f"{ENDFIELD_ITEM_CDN}/images/weapon/icon/{item_id}.png",
                "rarity": int(item.get("rarity") or 0),
            }
            out["weapons"][item_id] = entry
            if entry["name"]:
                out["by_name"].setdefault(entry["name"], entry)
    except Exception as exc:
        out["errors"].append(f"终末地武器表: {exc}")
    return out


def _fetch_nte_wiki_icons() -> Dict[str, str]:
    """环世全鉴物品图标表：名字 → 图标 URL（/weapons /characters 列表页）。

    列表页是静态 HTML，每块 `<a href="/weapons/<slug>"...><img src=... alt=名字>`；
    未收录的新物品自然缺席（调用方按名字挂图标，缺席即退回文字头像）。
    """
    out: Dict[str, str] = {}
    for path in ("/weapons", "/characters"):
        try:
            html = _http_text(f"{NTE_WIKI_BASE}{path}", timeout=30)
        except Exception:
            continue
        prefix = path.strip("/")
        for match in re.finditer(
                rf'<a href="/{prefix}/[a-z0-9-]+"[^>]*>.*?<img src="(/images/[^"]+\.webp)" alt="([^"]+)"',
                html, re.S):
            name = str(match.group(2) or "").strip()
            if name and name not in out:
                out[name] = NTE_WIKI_BASE + match.group(1)
    return out


def _fetch_nte_meta() -> Dict[str, Any]:
    """异环：导出器名称表 + 官网圆形头像 + 环世全鉴物品图标。"""
    out: Dict[str, Any] = {"items": {}, "by_name": {}, "errors": []}
    # 即使导出器名称表拉不到，也先用 slug→中文名对照占位，官网 CSS 能单独补头像
    for name in set(NTE_SLUG_NAMES.values()):
        out["by_name"].setdefault(name, {"name": name, "icon": ""})
    core: Dict[str, Any] = {}
    locale: Dict[str, Any] = {}
    maps_errors: List[str] = []
    for host in NTE_MAPS_HOSTS:
        base = f"https://{host}/{NTE_MAPS_PATH}"
        try:
            core = _http_json(f"{base}core.json", timeout=30)
            locale = _http_json(f"{base}locales/zh-CN.json", timeout=30)
            break
        except Exception as exc:
            maps_errors.append(f"{host.split('.')[0]}: {exc}")
    else:
        out["errors"].extend(f"异环名称表({err})" for err in maps_errors)
    try:
        locale_items = locale.get("items") or {}
        for item_id, item in (core.get("items") or {}).items():
            name = str((locale_items.get(item_id) or {}).get("name") or "").replace("·", "·")
            name = re.sub(r"^[^·]*·", "", name).strip()
            if not name:
                continue
            # 复用占位条目（slug 对照先注册过同名 by_name）：items/by_name 必须
            # 指向同一对象，否则后续 role-tab/wiki 按名字补的图标到不了 items，
            # lookup 先按 id 命中就丢头像（2026-11-29 明音凛等角色踩坑）。
            entry = out["by_name"].setdefault(
                name, {"name": name, "icon": "", "rarity": int((item or {}).get("rarity") or 0)})
            entry["name"] = name
            entry.setdefault("rarity", int((item or {}).get("rarity") or 0))
            out["items"][str(item_id)] = entry
        if not out["items"]:
            out["errors"].append("异环名称表为空")
    except Exception as exc:
        out["errors"].append(f"异环名称表: {exc}")

    # 官网头像：CSS 里的 role-tab 精灵图，按 slug→中文名对照补
    try:
        html = _http_text(NTE_MAIN_PAGE, timeout=30)
        css_urls = re.findall(r'<link[^>]*href="(https://yh\.wanmei\.com/style/[^"]+\.css)"', html)
        css_url = next((url for url in css_urls if re.search(r"/style/main\d+\.css$", url)), css_urls[0] if css_urls else "")
        if css_url:
            css = _http_text(css_url, timeout=30)
            tabs = {}
            for match in re.finditer(r"\.role-tab-([a-z0-9-]+)\s+p\s*\{[^}]*url\((https://[^)]+)\)", css):
                tabs.setdefault(match.group(1), match.group(2))
            for slug, name in NTE_SLUG_NAMES.items():
                target = out["by_name"].get(name)
                if target and not target.get("icon") and tabs.get(slug):
                    target["icon"] = tabs[slug]
    except Exception as exc:
        out["errors"].append(f"异环官网: {exc}")

    # 环世全鉴物品图标：官网 role-tab 只有角色页签，弧盘（武器）只能靠它；
    # img alt 即物品名，按名字挂到 by_name（与 items 条目同对象，一起生效）。
    # wiki 未收录的新物品不报错，退回文字头像。
    try:
        wiki_icons = _fetch_nte_wiki_icons()
        for name, icon in wiki_icons.items():
            entry = out["by_name"].setdefault(name, {"name": name, "icon": ""})
            if not entry.get("icon"):
                entry["icon"] = icon
    except Exception as exc:
        out["errors"].append(f"异环wiki: {exc}")
    return out


_DEFAULT_FETCHERS: Dict[str, Callable[[], Any]] = {
    "hoyo": _fetch_hoyo_metadata,
    "genshin_icons": _fetch_genshin_observatory,
    "wuwa_icons": _fetch_wuwa_icons,
    "endfield": _fetch_endfield_meta,
    "nte": _fetch_nte_meta,
}


def _has_data(key: str, value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    if key == "hoyo":
        return any(
            bool((value.get(game) or {}).get("by_id") or (value.get(game) or {}).get("by_name"))
            for game in ("hk4e", "hkrpg", "nap")
        )
    if key == "genshin_icons":
        return bool(value.get("character") or value.get("weapon"))
    if key == "wuwa_icons":
        return bool(value.get("by_name"))
    if key == "endfield":
        return bool(value.get("by_slug") or value.get("by_name") or value.get("weapons"))
    if key == "nte":
        icons = (value.get("by_name") or {}).values()
        return bool(value.get("items")) or any(item.get("icon") for item in icons)
    return bool(value)


class Catalog:
    def __init__(
        self,
        cache_dir: Path,
        *,
        fetchers: Optional[Dict[str, Callable[[], Any]]] = None,
        download_icons: bool = True,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.meta_path = self.cache_dir / "meta.json"
        self.icon_dir = self.cache_dir / "icons"
        self.fetchers = dict(_DEFAULT_FETCHERS if fetchers is None else fetchers)
        self.download_icons = download_icons
        self._memory: Optional[Dict[str, Any]] = None
        self._icon_failures: set = set()
        self._last_attempt = 0.0

    # ── 缓存 ──
    def _empty(self) -> Dict[str, Any]:
        return {
            "updated_at": 0,
            "games": {
                "hk4e": {"by_id": {}, "by_name": {}},
                "hkrpg": {"by_id": {}, "by_name": {}},
                "nap": {"by_id": {}, "by_name": {}},
                "wuwa": {"by_name": {}},
                "endfield": {"by_slug": {}, "by_name": {}, "weapons": {}},
                "nte": {"items": {}, "by_name": {}},
            },
            "errors": [],
        }

    def _read_cache(self) -> Optional[Dict[str, Any]]:
        try:
            raw = json.loads(self.meta_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            base = self._empty()
            base.update(raw)
            games = base.setdefault("games", {})
            for key, value in self._empty()["games"].items():
                merged = dict(value)
                merged.update(games.get(key) or {})
                games[key] = merged
            return base
        except Exception:
            return None

    def _merge(self, old: Dict[str, Any], fresh: Dict[str, Any]) -> Dict[str, Any]:
        result = self._empty()
        result["updated_at"] = int(time.time())
        result["errors"] = list(fresh.get("errors") or [])
        games = result["games"]
        hoyo = fresh.get("hoyo") or {}
        for key in ("hk4e", "hkrpg", "nap"):
            new_game = hoyo.get(key) or {}
            old_game = (old.get("games") or {}).get(key) or {}
            games[key] = {
                "by_id": {**old_game.get("by_id", {}), **new_game.get("by_id", {})},
                "by_name": {**old_game.get("by_name", {}), **new_game.get("by_name", {})},
            }
        # 原神观测枢按名字补头像
        genshin_icons = fresh.get("genshin_icons") or {}
        if genshin_icons:
            for name, entry in (genshin_icons.get("character") or {}).items():
                games["hk4e"]["by_name"].setdefault(name, entry)
            for name, entry in (genshin_icons.get("weapon") or {}).items():
                games["hk4e"]["by_name"].setdefault(name, entry)
            result["errors"].extend(genshin_icons.get("errors") or [])
        # 鸣潮
        wuwa = fresh.get("wuwa_icons") or {}
        games["wuwa"]["by_name"] = {
            **((old.get("games") or {}).get("wuwa", {}).get("by_name", {})),
            **(wuwa.get("by_name") or {}),
        }
        result["errors"].extend(wuwa.get("errors") or [])
        # 终末地 / 异环：请求失败时保留旧数据
        for key in ("endfield", "nte"):
            old_game = (old.get("games") or {}).get(key) or {}
            new_game = fresh.get(key) or {}
            merged = dict(old_game)
            for field, value in new_game.items():
                if field == "errors":
                    continue
                if isinstance(value, dict) and isinstance(merged.get(field), dict):
                    merged[field] = {**merged[field], **value}
                elif value:
                    merged[field] = value
            games[key] = merged
            result["errors"].extend(new_game.get("errors") or [])
        return result

    def load(self, force: bool = False) -> Dict[str, Any]:
        cached = self._memory or self._read_cache()
        if cached and not force and time.time() - int(cached.get("updated_at") or 0) < TTL:
            self._memory = cached
            return cached
        # 上次刷新失败（或刚试过）时，5 分钟内不再反复联网；
# 否则每个出金条目 lookup 都会触发一轮 5 源抓取。
        if cached and not force and time.time() - self._last_attempt < 300:
            self._memory = cached
            return cached
        self._last_attempt = time.time()
        fresh: Dict[str, Any] = {"errors": []}
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = {pool.submit(fetcher): key for key, fetcher in self.fetchers.items()}
            for future in as_completed(futures):
                key = futures[future]
                try:
                    fresh[key] = future.result()
                except Exception as exc:  # noqa: BLE001
                    fresh["errors"].append(f"{key}: {exc}")
        merged = self._merge(cached or self._empty(), fresh)
        success = any(_has_data(key, fresh.get(key)) for key in self.fetchers)
        # 一个来源都没成功：保留旧缓存；没有旧缓存也不写 24h 空缓存，下次还会重试
        if not success:
            if cached:
                return cached
            merged["updated_at"] = 0
            self._memory = merged
            return merged
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.meta_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.meta_path)
            ensure_owner_full_control(self.meta_path)
        except Exception as exc:  # noqa: BLE001
            LOGGER.debug("[GachaCatalog] 缓存写入失败: %s", exc)
        self._memory = merged
        return merged

    # ── 查询 / 附加 ──
    def lookup(self, game_code: str, item_id: str, name: str, item_type: str = "") -> Optional[Dict[str, Any]]:
        item_id = str(item_id or "")
        name = str(name or "")
        item_type = str(item_type or "")
        if game_code == "nikki":
            # 暖暖部件头像 URL 由 item_id 直接拼出，不必为头像拉五源元数据
            if re.fullmatch(r"\d{10}", item_id):
                return {"name": name, "icon": f"{NIKKI_ICON_CDN}/{item_id}.png"}
            return None
        meta = self.load()
        games = meta.get("games") or {}
        game = games.get(game_code) or {}
        candidates: List[Dict[str, Any]] = []
        if game_code in ("hk4e", "hkrpg", "nap"):
            if item_id and item_id in (game.get("by_id") or {}):
                candidates.append(game["by_id"][item_id])
            if name and name in (game.get("by_name") or {}):
                candidates.append(game["by_name"][name])
            if game_code == "nap":
                # 图鉴滞后时代理人头像仍可由 item_id 拼出（元数据优先，没图才拼）
                with_icon = next((c for c in candidates if c.get("icon")), None)
                if with_icon:
                    return with_icon
                if item_type == "代理人" and item_id.isdigit():
                    return {"name": name, "icon": ZZZ_SQUARE_AVATAR_URL.format(item_id=item_id)}
                return candidates[0] if candidates else None
        elif game_code == "wuwa":
            if name and name in (game.get("by_name") or {}):
                candidates.append(game["by_name"][name])
        elif game_code == "endfield":
            slug = re.sub(r"^chr_\d+_", "", item_id)
            for candidate in (
                (game.get("by_slug") or {}).get(slug),
                (game.get("by_slug") or {}).get(ENDFIELD_SLUG_ALIAS.get(slug, "")),
                (game.get("by_name") or {}).get(name),
                (game.get("weapons") or {}).get(item_id),
            ):
                if candidate:
                    candidates.append(candidate)
                    break
        elif game_code == "nte":
            if item_id and item_id in (game.get("items") or {}):
                candidates.append(game["items"][item_id])
            if name and name in (game.get("by_name") or {}):
                candidates.append(game["by_name"][name])
        return candidates[0] if candidates else None

    @staticmethod
    def _square_crop(data: bytes) -> bytes:
        """竖版立绘裁成上部正方形（圆形头像要露脸，默认居中裁剪只到身体）。

        宽高比接近 1 的图原样返回；Pillow 不可用/解码失败也原样返回，
        保证头像功能不因裁剪增强而整体失效。
        """
        try:
            import io

            from PIL import Image

            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                if width <= 0 or height <= width * 1.15:
                    return data
                side = width
                cropped = image.crop(((width - side) // 2, 0, (width - side) // 2 + side, side))
                if cropped.mode not in ("RGB", "RGBA"):
                    cropped = cropped.convert("RGBA")
                buffer = io.BytesIO()
                cropped.save(buffer, format="PNG")
                return buffer.getvalue()
        except Exception:  # noqa: BLE001 - 裁剪失败保留原图
            return data

    def _icon_path(self, url: str) -> str:
        if not self.download_icons or not url or url in self._icon_failures:
            return ""
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
        suffix = ".png"
        lowered = url.lower().split("?")[0]
        for candidate in (".webp", ".jpg", ".jpeg", ".png"):
            if lowered.endswith(candidate):
                suffix = candidate
                break
        target = self.icon_dir / f"{digest}{suffix}"
        # 长期缓存：已上线物品的图不会变，文件在即复用，不随 24h 元数据刷新重下
        if target.is_file() and target.stat().st_size > 0:
            return target.resolve().as_uri()
        try:
            self.icon_dir.mkdir(parents=True, exist_ok=True)
            req = Request(url, headers={"User-Agent": UA})
            with urlopen(req, timeout=15) as resp:
                data = resp.read()
            if len(data) < 100:
                raise ValueError("图标内容过小")
            data = self._square_crop(data)
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(target)
            ensure_owner_full_control(target)
            return target.resolve().as_uri()
        except Exception:
            self._icon_failures.add(url)
            return ""

    def attach_game(self, payload: Dict[str, Any]) -> None:
        game_code = str(payload.get("game_code") or "")
        items: List[Dict[str, Any]] = []
        items.extend(payload.get("recent") or [])
        items.extend(payload.get("top_items") or [])
        items.extend(payload.get("records") or [])
        for pool in payload.get("pools") or []:
            items.extend(pool.get("high_rarity_history") or [])
        seen_ids = set()
        unique: List[Dict[str, Any]] = []
        for item in items:
            key = id(item)
            if key in seen_ids:
                continue
            seen_ids.add(key)
            unique.append(item)
        icon_jobs: Dict[str, str] = {}
        for item in unique:
            hit = self.lookup(
                game_code, str(item.get("item_id") or ""), str(item.get("name") or ""),
                str(item.get("item_type") or ""),
            )
            if not hit:
                continue
            if not item.get("name") and hit.get("name"):
                item["name"] = hit["name"]
            icon_url = str(hit.get("icon") or "")
            if icon_url:
                item["icon_url"] = icon_url
                icon_jobs.setdefault(icon_url, "")
        if icon_jobs:
            with ThreadPoolExecutor(max_workers=6) as pool:
                futures = {pool.submit(self._icon_path, url): url for url in list(icon_jobs)[:DOWNLOAD_LIMIT]}
                for future in as_completed(futures):
                    url = futures[future]
                    try:
                        icon_jobs[url] = future.result()
                    except Exception:
                        icon_jobs[url] = ""
            for item in unique:
                url = str(item.get("icon_url") or "")
                if url and icon_jobs.get(url):
                    item["icon_path"] = icon_jobs[url]
        if game_code == "nikki":
            # 暖暖头像不依赖五源元数据（lookup 里已直接拼 URL）：不联网刷新
            # 图鉴表，只读已有缓存供「图鉴更新」指标卡显示
            meta = self._memory or self._read_cache() or {}
        else:
            meta = self.load()
        payload["catalog"] = {
            "updated_at": int(meta.get("updated_at") or 0),
            "errors": list(meta.get("errors") or [])[:8],
        }


_catalog_singleton: Optional[Catalog] = None


def get_catalog() -> Catalog:
    global _catalog_singleton
    if _catalog_singleton is None:
        from ..settings.paths import CACHE_DIR
        _catalog_singleton = Catalog(CACHE_DIR / "gacha_catalog")
    return _catalog_singleton
