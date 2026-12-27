"""抽卡图鉴（名称 + 头像）与本地图片缓存。

各游戏的名称/头像都在这里补齐（暖暖只有文字图鉴层，头像 URL 由
item_id 直接拼出，不需要元数据抓取）：
  - 原神/星铁/绝区零：米哈游官方活动配置接口（按 item_id）
  - 原神补名字头像：米游社观测枢（抽卡记录 item_id 为空时按名字兜底）
  - 鸣潮：库街区 WIKI 图鉴（接口失败则无头像，不影响页面）
  - 终末地：官网干员页 + 社区武器表
  - 异环：NTE_Gacha_Exporter 名称表 + 官网立绘/头像
  - 无限暖暖：gongeo.us CDN 部件图标（与名称/星级同源的社区数据站）
  - 蓝色星原：BWIKI（wiki.biligame.com/ap）角色方形头像 + 灵子图鉴图标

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
import urllib.error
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
# 异环官方静态素材 CDN（塔吉多名片 H5 bundle 的 Ne 常量，2026-12-27 实测 200）：
# 角色方形头像 200×200 `/character/tall/<数字id>.PNG`（注意大写后缀），
# 弧盘图标 256×256 `/character/fork/<fork_xxx>.png`（小写后缀）。
# 官网 role-tab 页签只覆盖部分老角色，环世全鉴对新角色/新弧盘收录滞后
# （1.6 妮夏 / e8=Q# / 静候彩铃三处同时缺图），官方 CDN 按 item_id 直接拼、随版本同步。
NTE_ASSET_BASE = "https://webstatic.tajiduo.com/bbs/yh-game-records-web-source"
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
# 蓝色星原 BWIKI：抽卡记录是原生 UI，没有官方图鉴接口；BWIKI 的「角色」与「灵子」
# 两个分类都带 SMW `Id` 属性（与客户端 item_id 一致），可批量反查图标 URL。
# 角色方形头像文件名固定为 `Tex icon hero m <id>.png`（336×336 左右方图，不是
# hero_l 竖版立绘或 hero_get 大图）；灵子文件名取灵子图鉴页的 `图片` 字段。
AZUR_WIKI_API = "https://wiki.biligame.com/ap/api.php"
AZUR_WIKI_ORIGIN = "https://wiki.biligame.com/ap/"
AZUR_HERO_ICON_FILE = "Tex icon hero m {item_id}.png"
AZUR_IMAGEINFO_BATCH = 50  # MediaWiki 匿名查询 titles 单次上限 50
AZUR_HERO_ITEM_TYPE = "1"  # azur_promilia_mapping.json item_type_names：1=角色，9=灵子
# TTL 内旧缓存缺桶时允许单独补抓的源：只列新增源，避免老源偶发空桶导致每次进页面都绕开 24h TTL 重试
LAZY_BACKFILL_SOURCES = ("azur_promilia",)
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


def _azur_wiki_get(params: Dict[str, Any], timeout: int = 20, retries: int = 3) -> Dict[str, Any]:
    """BWIKI api.php GET：带 Referer，对 429/503/567 风控限流做退避重试。

    BWIKI 对密集请求会返回 HTTP 567（非标准状态码，2026-12-27 实测），
    因此必须带 Referer、控制批量与间隔，不能逐条请求 Special:FilePath。
    """
    url = AZUR_WIKI_API + "?" + urllib.parse.urlencode(params)
    last_exc: Optional[Exception] = None
    for attempt in range(max(1, retries)):
        if attempt:
            time.sleep(0.8 * attempt)
        try:
            req = Request(url, headers={
                "User-Agent": UA,
                "Referer": AZUR_WIKI_ORIGIN,
                "Accept": "application/json,text/plain,*/*",
            })
            with urlopen(req, timeout=timeout) as resp:
                raw = _decode_body(resp.read(), resp.headers.get("Content-Encoding") or "")
                return json.loads(raw.decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code not in (429, 503, 567) or attempt + 1 >= retries:
                raise
        except Exception as exc:
            last_exc = exc
            if attempt + 1 >= retries:
                raise
    raise RuntimeError(f"BWIKI 请求失败: {last_exc}")


def _azur_smw_printouts(query: str, page_size: int = 50) -> List[Dict[str, Any]]:
    """SMW ``action=ask`` 分页拉取，返回每项的 printouts 字典列表。"""
    out: List[Dict[str, Any]] = []
    offset = 0
    base_query = re.sub(r"\|(?:limit|offset)=\d+", "", query)
    while True:
        data = _azur_wiki_get({
            "action": "ask",
            "query": f"{base_query}|limit={page_size}|offset={offset}",
            "format": "json",
        })
        results = ((data or {}).get("query") or {}).get("results") or {}
        if not isinstance(results, dict) or not results:
            break
        for item in results.values():
            if isinstance(item, dict):
                po = item.get("printouts")
                out.append(po if isinstance(po, dict) else {})
        if len(results) < page_size:
            break
        offset += page_size
        time.sleep(0.2)
    return out


def _azur_file_key(title: Any) -> str:
    """把 MediaWiki 文件标题规范成可比对的键（去 `File:`/`文件:` 前缀、空格转下划线、小写）。"""
    text = str(title or "").strip()
    for prefix in ("文件:", "File:", "file:"):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    return text.replace(" ", "_").lower()


def _azur_resolve_file_urls(filenames: List[str]) -> Dict[str, str]:
    """批量 `action=query&prop=imageinfo` 解析文件名 → 真实 URL。

    返回键为传入文件名的规范化形式（`_azur_file_key`），只包含有图的条目。
    内部沿 `normalized` → `redirects` 把返回页面映射回请求文件名，避免同批
    多个文件互相错配。
    """
    out: Dict[str, str] = {}
    for start in range(0, len(filenames), AZUR_IMAGEINFO_BATCH):
        batch = filenames[start:start + AZUR_IMAGEINFO_BATCH]
        titles = "|".join("File:" + fn for fn in batch)
        data = _azur_wiki_get({
            "action": "query",
            "titles": titles,
            "prop": "imageinfo",
            "iiprop": "url",
            "redirects": "1",
            "format": "json",
        })
        query = (data or {}).get("query") or {}
        chain = {_azur_file_key(fn): _azur_file_key(fn) for fn in batch}
        for step_key in ("normalized", "redirects"):
            for entry in query.get(step_key) or []:
                if not isinstance(entry, dict):
                    continue
                src, dst = _azur_file_key(entry.get("from")), _azur_file_key(entry.get("to"))
                for orig in chain:
                    if chain[orig] == src:
                        chain[orig] = dst
        pages = query.get("pages") or {}
        page_list = pages.values() if isinstance(pages, dict) else pages
        url_by_page_key: Dict[str, str] = {}
        for page in page_list:
            if not isinstance(page, dict):
                continue
            info = (page.get("imageinfo") or [{}])[0]
            if isinstance(info, dict) and info.get("url"):
                url_by_page_key[_azur_file_key(page.get("title"))] = str(info["url"])
        for orig, target in chain.items():
            if target in url_by_page_key:
                out[orig] = url_by_page_key[target]
        if start + AZUR_IMAGEINFO_BATCH < len(filenames):
            time.sleep(0.2)
    return out


def _azur_first_printout(po: Dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = po.get(key)
        if isinstance(value, list) and value:
            return str(value[0] or "").strip()
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _fetch_azur_promilia_icons() -> Dict[str, Any]:
    """蓝色星原 BWIKI 图鉴：返回 {"by_id", "by_name", "errors"}。

    角色与灵子的数字 ID 段不重叠（角色 6 位 101xxx、灵子 5 位 10xxx），
    所以可同时放进 ``by_id`` 供按 ``item_id`` 查询；``by_name`` 按名兜底
    （OCR 链路或缺 item_id 时可用）。同名冲突不覆盖先写入的条目。
    """
    out: Dict[str, Any] = {"by_id": {}, "by_name": {}, "errors": []}
    heroes: List[Dict[str, str]] = []
    spirits: List[Dict[str, str]] = []

    try:
        for po in _azur_smw_printouts("[[分类:角色]]|?id|?名称"):
            item_id = _azur_first_printout(po, "Id", "id")
            name = _azur_first_printout(po, "名称")
            if item_id.isdigit():
                heroes.append({"item_id": item_id, "name": name, "file": AZUR_HERO_ICON_FILE.format(item_id=item_id)})
    except Exception as exc:  # noqa: BLE001 - 角色失败不拖累灵子抓取
        out["errors"].append(f"蓝原角色列表: {exc}")

    # 补漏：映射表内置了客户端全量角色 ID，但 BWIKI 对男女主等合页角色只在页面
    # SMW 里登记一个 `Id`（如「星临者」页只登记 199001，漏了 199002）。角色方形
    # 头像文件名规则固定为 `Tex icon hero m <id>.png`，这里只补「映射表有、SMW
    # 没单列」的角色 ID 进 imageinfo 候选——必须真实解析出 URL 才入表，不盲拼。
    known_hero_ids = {h["item_id"] for h in heroes}
    try:
        from .azur_promilia_sync import load_mapping

        for key, entry in (load_mapping().get("items") or {}).items():
            if not str(key).startswith(f"{AZUR_HERO_ITEM_TYPE}:") or not isinstance(entry, dict):
                continue
            item_id = str(key.split(":", 1)[1]).strip()
            if item_id.isdigit() and item_id not in known_hero_ids:
                heroes.append({
                    "item_id": item_id,
                    "name": str(entry.get("name") or "").strip(),
                    "file": AZUR_HERO_ICON_FILE.format(item_id=item_id),
                })
                known_hero_ids.add(item_id)
    except Exception as exc:  # noqa: BLE001 - 映射表读取失败只跳过补漏，不影响 BWIKI 主流程
        safe_debug(LOGGER, "[图鉴] 蓝原角色映射表补漏跳过: %s", exc)

    time.sleep(0.2)
    try:
        for po in _azur_smw_printouts("[[分类:灵子]]|?id|?名称|?图片"):
            item_id = _azur_first_printout(po, "Id", "id")
            name = _azur_first_printout(po, "名称")
            icon_file = _azur_first_printout(po, "图片")
            if item_id.isdigit() and icon_file:
                spirits.append({"item_id": item_id, "name": name, "file": icon_file})
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"蓝原灵子列表: {exc}")

    # 先按文件名去重再解析 URL，避免重复文件名触发同批 key 歧义
    all_files = list(dict.fromkeys([h["file"] for h in heroes] + [s["file"] for s in spirits]))
    try:
        urls = _azur_resolve_file_urls(all_files) if all_files else {}
    except Exception as exc:  # noqa: BLE001
        urls = {}
        out["errors"].append(f"蓝原图标解析: {exc}")

    for item in heroes + spirits:
        icon = urls.get(_azur_file_key(item["file"]), "")
        if not icon:
            continue
        entry = {"name": item["name"], "icon": icon.replace("http:", "https:")}
        out["by_id"][item["item_id"]] = entry
        if entry["name"]:
            out["by_name"].setdefault(entry["name"], entry)
    return out


_DEFAULT_FETCHERS: Dict[str, Callable[[], Any]] = {
    "hoyo": _fetch_hoyo_metadata,
    "genshin_icons": _fetch_genshin_observatory,
    "wuwa_icons": _fetch_wuwa_icons,
    "endfield": _fetch_endfield_meta,
    "nte": _fetch_nte_meta,
    "azur_promilia": _fetch_azur_promilia_icons,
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
    if key == "azur_promilia":
        return bool(value.get("by_id"))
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
                "azur_promilia": {"by_id": {}, "by_name": {}},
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
        # 终末地 / 异环 / 蓝色星原：请求失败时保留旧数据
        for key in ("endfield", "nte", "azur_promilia"):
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
        now = time.time()
        if cached and not force and now - int(cached.get("updated_at") or 0) < TTL:
            # 新增图鉴源后旧缓存 TTL 尚未到期：只给缓存里缺失的源桶补抓一次并合并，
            # 不为补一个源去全量重抓其他五个源。
            cached_games = cached.get("games") or {}
            missing = [
                key for key in self.fetchers
                if key in LAZY_BACKFILL_SOURCES and not (cached_games.get(key) or {}).get("by_id")
            ]
            if not missing or now - self._last_attempt < 300:
                self._memory = cached
                return cached
            self._last_attempt = now
            fresh: Dict[str, Any] = {}
            for key in missing:
                try:
                    fresh[key] = self.fetchers[key]()
                except Exception as exc:  # noqa: BLE001
                    fresh.setdefault("errors", []).append(f"{key}: {exc}")
            if any(_has_data(key, fresh.get(key)) for key in missing):
                merged = self._merge(cached, fresh)
                self._write_cache(merged)
                self._memory = merged
                return merged
            self._memory = cached
            return cached
        # 上次刷新失败（或刚试过）时，5 分钟内不再反复联网；
        # 否则每个出金条目 lookup 都会触发一轮全源抓取。
        if cached and not force and now - self._last_attempt < 300:
            self._memory = cached
            return cached
        self._last_attempt = now
        fresh = {"errors": []}
        with ThreadPoolExecutor(max_workers=len(self.fetchers) or 1) as pool:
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
        self._write_cache(merged)
        self._memory = merged
        return merged

    def _write_cache(self, merged: Dict[str, Any]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.meta_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.meta_path)
            ensure_owner_full_control(self.meta_path)
        except Exception as exc:  # noqa: BLE001
            safe_debug(LOGGER, "[GachaCatalog] 缓存写入失败: %s", exc)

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
            return self._lookup_nte(game, item_id, name, candidates)
        elif game_code == "azur_promilia":
            return self._lookup_azur_promilia(game, item_id, name)
        return candidates[0] if candidates else None

    @staticmethod
    def _lookup_nte(
        game: Dict[str, Any],
        item_id: str,
        name: str,
        candidates: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """异环头像：图鉴有图优先（任一有图候选），无图按官方 CDN 拼兜底。

        - ``items[id]`` 与 ``by_name[name]`` 经 meta.json 序列化往返后是不同 dict，
          只取 ``candidates[0]`` 会在 id 条目 icon 为空时漏掉 by_name 已有的图；
        - 官方 CDN 规则与导出器 ``core.json`` 类别一一对应：纯数字 id 为角色，
          ``fork_`` 前缀为弧盘（骰子/时装/滑翔翼等非抽卡 ID 两者皆不命中，不乱拼）；
        - 该兜底在 lookup 内完成、不依赖 24h 元数据 TTL，老缓存无需强制刷新即可生效。
        """
        with_icon = next((c for c in candidates if c.get("icon")), None)
        if with_icon:
            return with_icon
        icon = ""
        if item_id.startswith("fork_") and re.fullmatch(r"fork_[A-Za-z0-9_]+", item_id):
            icon = f"{NTE_ASSET_BASE}/character/fork/{item_id}.png"
        elif item_id.isdigit():
            icon = f"{NTE_ASSET_BASE}/character/tall/{item_id}.PNG"
        if icon:
            return {"name": (candidates[0].get("name") if candidates else "") or name, "icon": icon}
        return candidates[0] if candidates else None

    @staticmethod
    def _lookup_azur_promilia(game: Dict[str, Any], item_id: str, name: str) -> Optional[Dict[str, Any]]:
        """蓝原按 ID 优先、按名兜底（角色 6 位 ID 与灵子 5 位 ID 段不重叠）。

        若同名多 ID（如男女主「星临者」199001/199002 同有头像），名字命中只作
        次选——优先返回按 `item_id` 精确命中的头像。
        """
        by_id = (game.get("by_id") or {}).get(item_id) if item_id else None
        by_name = (game.get("by_name") or {}).get(name) if name else None
        if by_id and (not name or not by_id.get("name") or by_id.get("name") == name):
            return by_id
        return by_name or by_id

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
        # 暖暖头像不依赖元数据（lookup 里已直接拼 URL）：不联网刷新图鉴表，
        # 只读已有缓存供「图鉴更新」指标卡显示
        meta = (self._memory or self._read_cache() or {}) if game_code == "nikki" else self.load()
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
