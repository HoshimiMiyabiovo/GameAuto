"""抽卡记录自动取数。

三条来源，全部只读本机文件 + 调官方同源接口，不抓包、不逆向二进制：

1. 米哈游三款：游戏 webCaches 里的抽卡记录页 URL → getGachaLog 分页
2. 鸣潮：Client*.log（ELog XOR）里的分享链接 → gacha/record/query
3. 终末地：HGWebview.log 里的 ef-webview 链接 → record/char + record/weapon

所有函数只返回标准化记录 / 摘要；落库由 bridge 负责。测试可只调纯解析函数。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .record_order import sort_records
import contextlib

LOGGER = logging.getLogger("GameAutomation")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
CN_TZ = timezone(timedelta(hours=8))
REQUEST_GAP = 0.4
# 米哈游抽卡分页间隔（2026-12 起与 REQUEST_GAP 分开）。
# nap 新版记录页（e20230424gacha-v3）每页只回 5 条，单次全量同步的请求数
# 比旧版 20 条/页多一个量级；沿用 0.4s 连发几次就吃 2001
# 「visit too frequently」，一次同步直接变 partial。统一 3s（落在 2~4s 区间），
# 别为了快改回 0.4——限流冷却 10 分钟起步，比慢一点亏得多。
HOYO_PAGE_GAP = 3.0
# 池与池之间的间隔：原来只有「同一池翻页」之间 sleep，换池是连着发的。
# 2026-12-18 实测点一次同步在 1 秒内连打「探 key→常驻→角色活动」三个请求，
# 第三个直接 2001 visit too frequently，整次同步因此中断在角色活动池之前。
HOYO_POOL_GAP = 3.0
# 2001 的退避梯度：单请求级别重试，仍限流才把 partial 上报给上层。
# 只重试同一个请求，不换 key（换 key 只会扩大限流面）。
HOYO_RATE_LIMIT_BACKOFFS = (20.0, 60.0, 180.0)
# 单池翻页上限：旧实现是 200 页 × 20 条 = 4000 条；v3 每页 5 条，换算成 800 页
# 保持同样的上限口径。真正防的是服务端忽略 end_id 时原地打转（另有「整页重复」
# 终止条件兜底），正常账号翻不到这里。
HOYO_MAX_PAGES = 800

# 池名只用于日志/提示，猜不出的一律回退成「池 <类型号>」
HOYO_POOL_LABELS = {
    "hk4e": {100: "新手祈愿", 200: "常驻祈愿", 301: "角色活动", 302: "武器活动",
             400: "集录祈愿", 500: "角色活动2"},
    "hkrpg": {1: "常驻跃迁", 2: "新手跃迁", 11: "角色活动跃迁", 12: "光锥活动跃迁"},
    "nap": {1: "常驻频段", 2: "独家频段", 3: "音擎频段", 5: "邦布频段"},
}


def hoyo_pool_label(game_code: str, gacha_type: Any) -> str:
    labels = HOYO_POOL_LABELS.get(game_code) or {}
    try:
        key = int(gacha_type)
    except (TypeError, ValueError):
        return f"池 {gacha_type}"
    return labels.get(key) or f"池 {key}"

# game_key -> app_key（app_config.json 的 apps 键）
HOYO_APP_KEYS = {
    "hk4e": "GenshinImpact",
    "hkrpg": "HonkaiStarRail",
    "nap": "ZenlessZoneZero",
}
HOYO_GAMES = {
    "hk4e": {
        "types": (100, 200, 301, 302, 400, 500),
        "cache_dirs": ("YuanShen_Data/webCaches", "GenshinImpact_Data/webCaches"),
        "prefixes": (
            ("https://webstatic.mihoyo.com/hk4e/event/e20190909gacha",
             "https://public-operation-hk4e.mihoyo.com/gacha_info/api/getGachaLog"),
            ("https://gs.hoyoverse.com/genshin/event/e20190909gacha",
             "https://public-operation-hk4e-sg.hoyoverse.com/gacha_info/api/getGachaLog"),
        ),
    },
    "hkrpg": {
        "types": (1, 2, 11, 12),
        "cache_dirs": ("StarRail_Data/webCaches",),
        "prefixes": (
            ("https://webstatic.mihoyo.com/hkrpg/event/e20211215gacha",
             "https://public-operation-hkrpg.mihoyo.com/common/hkrpg_gacha_record/api/getGachaLog"),
            ("https://gs.hoyoverse.com/hkrpg/event/e20211215gacha",
             "https://public-operation-hkrpg-sg.hoyoverse.com/common/hkrpg_gacha_record/api/getGachaLog"),
        ),
    },
    "nap": {
        "types": (1, 2, 3, 5, 102, 103),
        "cache_dirs": ("ZenlessZoneZero_Data/webCaches",),
        "prefixes": (
            # 2026-12 起抽卡记录页迁到 gacha-v3，接口换成公共域的 getGachaLogV3
            # （每页固定回 5 条）。必须排在旧的 e20230424gacha 前缀前面：
            # startswith 匹配，".../e20230424gacha-v3/..." 同样会被短前缀命中。
            ("https://webstatic.mihoyo.com/nap/event/e20230424gacha-v3",
             "https://public-operation-common.mihoyo.com/common/gacha_record/api/getGachaLogV3"),
            ("https://webstatic.mihoyo.com/nap/event/e20230424gacha",
             "https://public-operation-nap.mihoyo.com/common/gacha_record/api/getGachaLog"),
            ("https://gs.hoyoverse.com/nap/event/e20230424gacha",
             "https://public-operation-nap-sg.hoyoverse.com/common/gacha_record/api/getGachaLog"),
        ),
    },
}


class GachaSyncError(RuntimeError):
    def __init__(self, message: str, *, need_action: str = "", partial: bool = False):
        super().__init__(message)
        self.need_action = need_action
        self.partial = partial


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = Request(url, data=data, method=method)
    req.add_header("User-Agent", UA)
    req.add_header("Accept", "application/json")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except HTTPError as exc:
        raw = exc.read()
        try:
            return json.loads(raw)
        except Exception:
            raise GachaSyncError(f"HTTP {exc.code}: {raw[:200].decode(errors='replace')}") from exc
    except URLError as exc:
        raise GachaSyncError(f"网络错误: {exc}") from exc


def find_game_install_root(game_key: str) -> Optional[Path]:
    """从 app_config.json 的 game.exe_path / _discovery 反推安装根目录。"""
    app_key = HOYO_APP_KEYS.get(game_key) or {
        "wuwa": "WutheringWaves",
        "endfield": "ArknightsEndfield",
        "nte": "NevernessToEverness",
        "nikki": "InfinityNikki",
    }.get(game_key, "")
    if not app_key:
        return None
    try:
        from ..settings import manager as cfg_manager
        cfg = cfg_manager.load(force=True)
    except Exception:
        return None
    app = (cfg.get("apps") or {}).get(app_key) or {}
    game = app.get("game") if isinstance(app.get("game"), dict) else {}
    discovery = app.get("_discovery") if isinstance(app.get("_discovery"), dict) else {}
    exe = str(game.get("exe_path") or discovery.get("game_exe_path") or "").strip()
    if not exe:
        return None
    path = Path(exe)
    return path.parent if path.name else None


# ── 米哈游：webCaches → API URL ────────────────────────────────

# 缓存字节流里的 URL 形态：可打印 ASCII 连续段（[!-z] 即 0x21~0x7A，
# 与 HoYo.Gacha 的口径一致），authkey/mihoyo 域名等条件在翻译层再过滤。
_HOYO_URL_RE = re.compile(rb"https://[!-z]+")
# 候选上限：正常情况缓存里只有 1~2 枚 key，活动页多几枚，封顶防异常缓存拖慢探测。
_CANDIDATE_LIMIT = 8

# Windows 共享读常量：GENERIC_READ / FILE_SHARE_READ|WRITE|DELETE / OPEN_EXISTING
_WIN_GENERIC_READ = 0x80000000
_WIN_FILE_SHARE_ALL = 0x01 | 0x02 | 0x04
_WIN_OPEN_EXISTING = 3
_WIN_FILE_ATTRIBUTE_NORMAL = 0x80


def _read_cache_bytes(file_path: Path) -> bytes:
    """读 Chromium blockfile；Windows 下必须带 DELETE 共享，否则游戏开着读不到。

    游戏运行时会以 FILE_SHARE_DELETE 打开 blockfile，而 Python 的 open()
    只申请共享读写、不申请删除共享 → CreateFileW 直接拒绝（PermissionError）。
    2026-12-18 实测：原神开着时当前版本目录 4 个 data_* 读 60 次 100% 失败，
    ACL 是 Users FullControl（不是权限问题）；补上 FILE_SHARE_DELETE 后立刻
    可读，且能读到当次页面新写入的 authkey。
    """
    if os.name != "nt":
        return file_path.read_bytes()
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    handle = kernel32.CreateFileW(
        str(file_path), _WIN_GENERIC_READ, _WIN_FILE_SHARE_ALL, None,
        _WIN_OPEN_EXISTING, _WIN_FILE_ATTRIBUTE_NORMAL, None,
    )
    invalid = ctypes.c_void_p(-1).value
    if not handle or handle == invalid:
        raise OSError(ctypes.get_last_error(), f"CreateFileW 失败: {file_path}")
    try:
        chunks: List[bytes] = []
        buffer = ctypes.create_string_buffer(1 << 20)
        read = wintypes.DWORD(0)
        while kernel32.ReadFile(
            wintypes.HANDLE(handle), buffer, len(buffer), ctypes.byref(read), None
        ):
            if read.value == 0:
                break
            chunks.append(buffer.raw[: read.value])
        return b"".join(chunks)
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(handle))


def _cache_files(install_root: Path, game_code: str) -> List[Path]:
    """收集各版本目录下全部 Chromium blockfile（data_0~data_4），按 mtime 新→旧。

    旧版只扫 data_2；崩铁 2.54+ 实测把记录页带 authkey 的 URL 写进了
    data_1（no-store 只是不缓存响应体，URL 作为 entry key 仍会落盘），
    所以必须把整个 Cache_Data 目录纳入。
    """
    files: List[Tuple[float, Path]] = []
    for relative in HOYO_GAMES[game_code]["cache_dirs"]:
        root = install_root / relative
        if not root.is_dir():
            continue
        for entry in root.iterdir():
            if not entry.is_dir():
                continue
            cache_data = entry / "Cache" / "Cache_Data"
            if not cache_data.is_dir():
                continue
            for data_file in cache_data.glob("data_*"):
                if not data_file.is_file():
                    continue
                with contextlib.suppress(OSError):
                    files.append((data_file.stat().st_mtime, data_file))
    files.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in files]


def api_url_from_web_url(game_code: str, web_url: str) -> str:
    for web_prefix, api in HOYO_GAMES[game_code]["prefixes"]:
        if web_url.startswith(web_prefix):
            query = web_url[len(web_prefix):]
            index = query.find("?")
            if index >= 0:
                return api + query[index:]
    if "/api/getGachaLog" in web_url:
        return web_url
    return ""


def _hoyo_url_to_api(game_code: str, url: str) -> str:
    """把缓存里的带 authkey 链接翻译成本游戏 getGachaLog API 地址；翻译不了返回空串。

    三种形态：
    ① 已是官方接口直链（缓存里抓到过 getGachaLog 完整 URL）；
    ② 旧版记录页（webstatic/gs 的 e20211215gacha 系列，走前缀映射）；
    ③ 新版记录页（2026-09 换 UI 后页面迁到 act.mihoyo.com/sr/event/xxx，
       路径随活动变化，只能按「米哈游域名 + auth_appid=webview_gacha」兜底识别；
       新端点 getBlindBoxLog 与 getGachaLog 共用同一枚 webview_gacha authkey，
       key 有效时用 getGachaLog 端点仍能拉全量记录）。
    """
    if "/api/getGachaLog" in url:
        return clean_hoyo_api_url(url)
    mapped = api_url_from_web_url(game_code, url)
    if mapped:
        return mapped
    from urllib.parse import parse_qsl, urlsplit

    parts = urlsplit(url)
    if "authkey=" not in parts.query:
        return ""
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    if query.get("auth_appid") != "webview_gacha":
        # badge authKey 等其他 auth_appid 的 key 不是抽卡 key，过滤掉
        return ""
    # 海外域名换海外端点；prefixes 元组约定 CN 在前、oversea 在后
    prefixes = HOYO_GAMES[game_code]["prefixes"]
    api = prefixes[-1][1] if "hoyoverse.com" in parts.netloc.lower() else prefixes[0][1]
    return clean_hoyo_api_url(f"{api}?{parts.query}")


def _collect_hoyo_candidates(install_root: Path, game_code: str) -> Tuple[List[str], int]:
    """提取候选，并返回「读不到的缓存文件数」供上层区分「没有 key」和「读不了」。

    读不到通常意味着游戏正把 blockfile 锁到我们抢不到（共享模式不兼容、
    杀软扫描等）。这时候回退到的老 key 多半已过期，报「链接已过期」会
    把用户引到错误方向，所以要单独计数。
    """
    files = _cache_files(install_root, game_code)
    if not files:
        raise GachaSyncError(
            "没有找到游戏网页缓存，请先在游戏里打开一次「抽卡记录」页面",
            need_action="open_gacha_history",
        )
    candidates: List[str] = []
    seen: set = set()
    unreadable = 0
    for file_path in files:
        try:
            buffer = _read_cache_bytes(file_path)
        except OSError:
            unreadable += 1
            continue
        hits: List[Tuple[int, str]] = []
        for match in _HOYO_URL_RE.finditer(buffer):
            url = match.group(0).decode("utf-8", errors="ignore")
            if "authkey=" in url and ("mihoyo.com" in url or "hoyoverse.com" in url):
                hits.append((match.start(), url))
        hits.sort(key=lambda item: -item[0])
        for _offset, url in hits:
            api = _hoyo_url_to_api(game_code, url)
            if api and api not in seen:
                seen.add(api)
                candidates.append(api)
                if len(candidates) >= _CANDIDATE_LIMIT:
                    return candidates, unreadable
    return candidates, unreadable


def extract_hoyo_api_url_candidates(install_root: Path, game_code: str) -> List[str]:
    """从缓存文件提取全部可翻译的抽卡 API 候选，按新鲜度排序去重。

    排序口径：文件 mtime 新→旧，同文件内 offset 大→小（Chromium 追加写，
    越靠后越新）。返回的是 clean 过的 API 地址，仍可能含过期 key，
    由 sync_hoyo_gacha 逐个探测挑选。authkey 原文永不进日志（02 篇红线）。
    """
    candidates, unreadable = _collect_hoyo_candidates(install_root, game_code)
    if not candidates:
        if unreadable:
            raise GachaSyncError(
                f"抽卡记录页的缓存读不到（{unreadable} 个文件被占用），"
                "请再点一次同步；仍失败就关掉游戏再同步",
                need_action="open_gacha_history",
            )
        raise GachaSyncError(
            "缓存里没有找到抽卡链接，请重新打开游戏抽卡记录页面",
            need_action="open_gacha_history",
        )
    return candidates


def extract_hoyo_api_url(install_root: Path, game_code: str) -> str:
    """兼容入口：返回最优候选（不联网验证，探测由 sync_hoyo_gacha 负责）。"""
    return extract_hoyo_api_url_candidates(install_root, game_code)[0]


def clean_hoyo_api_url(raw: str) -> str:
    from urllib.parse import parse_qsl, urlencode as _urlencode, urlsplit, urlunsplit

    parts = urlsplit(raw)
    query = [
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
        # max_id 是新版记录页（getBlindBoxLog）的分页参数，getGachaLog 不认，一并剥离
        if key not in ("gacha_type", "real_gacha_type", "page", "size", "end_id", "max_id")
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, _urlencode(query), parts.fragment))


def _hoyo_fetch_page(api: str, game_code: str, gacha_type: int, page: int, end_id: str) -> List[Dict[str, Any]]:
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode as _urlencode

    parts = urlsplit(api)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    if game_code == "nap":
        query["real_gacha_type"] = str(gacha_type)
    else:
        query["gacha_type"] = str(gacha_type)
    query["page"] = str(page)
    query["size"] = "20"
    query["end_id"] = str(end_id)
    url = urlunsplit((parts.scheme, parts.netloc, parts.path, _urlencode(query), parts.fragment))
    payload = _http_json(url, headers={"Referer": "https://webstatic.mihoyo.com/"})
    code = payload.get("retcode")
    message = str(payload.get("message") or "")
    if code != 0:
        if code == 2001 or re.search(r"visit too frequently|too many requests|请求过于频繁", message, re.I):
            raise GachaSyncError(
                "抽卡接口被限流了（visit too frequently）。等十来分钟再同步，重复点只会让冷却更长。",
                partial=True,
            )
        if code in (-100, -101, 10001):
            raise GachaSyncError(
                "抽卡链接已过期，请重新打开一次游戏内的抽卡记录页面",
                need_action="open_gacha_history",
            )
        raise GachaSyncError(message or f"抽卡接口错误 {code}")
    return list((payload.get("data") or {}).get("list") or [])


def _hoyo_fetch_page_retrying(
    api: str, game_code: str, gacha_type: int, page: int, end_id: str,
) -> List[Dict[str, Any]]:
    """2001 限流时退避重试同一个请求；梯度用完仍限流才把 partial 抛给上层。

    原来 2001 一到就整次同步 break，后面所有池都轮不到；而增量同步每次都
    从头翻，于是有新增记录的池永远排不上（2026-12-18：常驻池烧完 2 个请求
    就被限流，角色活动池的 12-16 新记录一直同步不到）。这里只重试同一请求，
    不换 key——换 key 只会扩大限流面。
    """
    last_exc: Optional[GachaSyncError] = None
    for delay in (0.0,) + tuple(HOYO_RATE_LIMIT_BACKOFFS):
        if delay:
            LOGGER.info("[抽卡] 接口限流，%.0fs 后重试同一请求（%s 第 %d 页）", delay, gacha_type, page)
            time.sleep(delay)
        try:
            return _hoyo_fetch_page(api, game_code, gacha_type, page, end_id)
        except GachaSyncError as exc:
            if not exc.partial:
                raise
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    return []


def sync_hoyo_gacha(  # noqa: C901
    game_code: str,
    install_root: Optional[Path] = None,
    known_latest_by_type: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """抓米哈游抽卡记录：webCaches 里的 authkey → getGachaLog(V3) 分页。

    known_latest_by_type：{gacha_type: 库里该池最新记录时间}，GUI 同步时由
    bridge 从 DB 取。某页整页都不晚于该池最新时间就停翻，避免每次增量同步
    都把 6 个月历史重拉一遍（nap v3 每页 5 条，全量是几百个请求）。
    不传 = 一直翻到空页 / 整页都是重复 id 为止。
    """
    if game_code not in HOYO_GAMES:
        raise GachaSyncError(f"不支持的游戏: {game_code}")
    root = install_root or find_game_install_root(game_code)
    if root is None:
        raise GachaSyncError("没有找到游戏安装目录，请先在「路径配置」里检测游戏")
    types = HOYO_GAMES[game_code]["types"]
    # 缓存里可能同时躺着新旧格式、多枚历史 key（webview 活动页也带同源
    # authkey），逐个探测到 retcode=0 为止。限流(partial)和网络类错误
    # (need_action 为空)不能吞掉换 key——换 key 重试只会加重限流/掩盖真因。
    candidates, unreadable = _collect_hoyo_candidates(root, game_code)
    if not candidates:
        if unreadable:
            raise GachaSyncError(
                f"抽卡记录页的缓存读不到（{unreadable} 个文件被占用），"
                "请再点一次同步；仍失败就关掉游戏再同步",
                need_action="open_gacha_history",
            )
        raise GachaSyncError(
            "缓存里没有找到抽卡链接，请重新打开游戏抽卡记录页面",
            need_action="open_gacha_history",
        )
    api = ""
    first: List[Dict[str, Any]] = []
    probe_requests = 0
    for index, candidate in enumerate(candidates):
        if index:
            # 候选之间也要留间隔：原来连着打，几枚候选就能自己把自己限流
            time.sleep(HOYO_POOL_GAP)
        try:
            first = _hoyo_fetch_page_retrying(candidate, game_code, types[0], 1, "0")
        except GachaSyncError as exc:
            probe_requests += 1
            if exc.partial or not exc.need_action:
                raise
            continue
        api = candidate
        probe_requests += 1
        break
    if not api:
        if unreadable:
            raise GachaSyncError(
                f"候选链接全过期，而且有 {unreadable} 个缓存文件读不到（可能被游戏占用）；"
                "请关掉游戏再同步一次",
                need_action="open_gacha_history",
            )
        raise GachaSyncError(
            "抽卡链接已过期，请重新打开一次游戏内的抽卡记录页面",
            need_action="open_gacha_history",
        )
    uid = str(first[0].get("uid") or "") if first else ""
    if not uid:
        # 新账号第一页可能为空：再试一个类型拿 uid
        for gacha_type in types[1:]:
            probe = _hoyo_fetch_page_retrying(api, game_code, gacha_type, 1, "0")
            if probe:
                uid = str(probe[0].get("uid") or "")
                break
    if not uid:
        raise GachaSyncError(
            "最近六个月内没有抽卡记录，或抽卡链接已过期；请重新打开游戏抽卡记录页面",
            need_action="open_gacha_history",
        )

    rows: List[Dict[str, Any]] = []
    seen: set = set()
    requests = probe_requests  # 候选探测阶段已经花掉的请求数
    partial = False
    warning = ""
    stopped_pool = ""
    remaining_pools: List[str] = []
    latest_by_type = {str(key): str(value) for key, value in (known_latest_by_type or {}).items() if value}
    for index, gacha_type in enumerate(types):
        if index:
            # 换池必须留间隔：池内翻页有 HOYO_PAGE_GAP，池间原来是 0，
            # 一次同步前 3 个请求会挤在 1 秒内直接吃 2001。
            time.sleep(HOYO_POOL_GAP)
        page = 1
        end_id = "0"
        seeded = first if index == 0 else []
        # 该池的增量边界：整页都 <= 这个时间就说明已翻到库里有记录的地方，收工。
        cutoff = latest_by_type.get(str(gacha_type), "").replace("T", " ").replace("Z", "")[:19]
        while page <= HOYO_MAX_PAGES:
            try:
                items = seeded if page == 1 and seeded else _hoyo_fetch_page_retrying(
                    api, game_code, gacha_type, page, end_id
                )
            except GachaSyncError as exc:
                if exc.partial:
                    partial = True
                    warning = str(exc)
                    stopped_pool = hoyo_pool_label(game_code, gacha_type)
                    remaining_pools = [
                        hoyo_pool_label(game_code, rest) for rest in types[index + 1:]
                    ]
                    break
                raise
            requests += 1
            if not items:
                break
            added = 0
            for item in items:
                record_id = str(item.get("id") or "")
                if not record_id or record_id in seen:
                    continue
                seen.add(record_id)
                added += 1
                rows.append({
                    "record_id": record_id,
                    "uid": str(item.get("uid") or uid),
                    "gacha_type": str(item.get("gacha_type") or gacha_type),
                    "uigf_gacha_type": str(item.get("gacha_type") or gacha_type),
                    "item_id": str(item.get("item_id") or ""),
                    "name": str(item.get("name") or ""),
                    "item_type": str(item.get("item_type") or ""),
                    "rank_type": str(item.get("rank_type") or ""),
                    "count": 1,
                    "time": str(item.get("time") or "").replace("T", " ").replace("Z", ""),
                    "lang": "zh-cn",
                    "timezone": "UTC+8",
                    "raw_json": json.dumps(item, ensure_ascii=False),
                })
            last_id = str(items[-1].get("id") or "")
            if not last_id:
                break
            # 终止条件①：整页都是已见过的 id。服务端忽略 end_id 时会原地打转，
            # 只靠「翻到空页」会一直翻到 HOYO_MAX_PAGES 白烧请求。
            if added == 0:
                break
            # 终止条件②：增量同步，整页都不晚于库里该池最新记录 → 后面只有历史。
            # 不能再拿「一页不足 20 条」当终点：nap v3 每页只回 5 条，
            # 旧写法第一页就收工，只剩 5 条（2026-12-07 实测丢记录）。
            if cutoff and all(
                str(item.get("time") or "").replace("T", " ").replace("Z", "")[:19] <= cutoff
                for item in items
            ):
                break
            end_id = last_id
            page += 1
            if page <= HOYO_MAX_PAGES:
                time.sleep(HOYO_PAGE_GAP)
        if partial:
            break
    if not rows:
        if partial:
            raise GachaSyncError(
                f"抽卡接口限流，一条记录都没取到（停在{stopped_pool or '首页'}）。"
                "过十来分钟再同步一次。",
                partial=True,
            )
        raise GachaSyncError(
            "抽卡链接可用，但最近没有可读取的记录",
            need_action="open_gacha_history",
        )
    # 统一抽序口径（解析时间 + record_id 自然序），别按原串：米哈游/鸣潮
    # record_id 跨位数或时间写法混存时原串排序会乱。
    rows = sort_records(rows)
    return {
        "ok": True,
        "game": game_code,
        "uid": uid,
        "rows": rows,
        "requests": requests,
        "partial": partial,
        "warning": warning,
        "stopped_pool": stopped_pool,
        "remaining_pools": remaining_pools,
    }


# ── 鸣潮：ELog 解密 + 分享链接 ─────────────────────────────────

ELOG_KEY_EVEN = 0xA5
ELOG_KEY_ODD = 0xEF
WUWA_LINK_RE = re.compile(
    r"https://aki-gm-resources(?:-oversea)?\.aki-game\.(?:net|com)/aki/gacha/index\.html#/record[^\s\"']*"
)
WUWA_QUERY_API = "https://gmserver-api.aki-game2.com/gacha/record/query"
WUWA_QUERY_API_OVERSEA = "https://gmserver-api-oversea.aki-game.net/gacha/record/query"
WUWA_POOL_NAMES = {
    1: "角色活动", 2: "武器活动", 3: "角色常驻", 4: "武器常驻",
    5: "新手唤取", 6: "新手自选", 7: "感恩定向唤取", 8: "角色新旅",
    9: "武器新旅", 10: "角色联动唤取", 11: "武器联动唤取",
}
# 入库用的大类池名，与 wuwa_analysis.SHEET_POOL_MAP 的值保持一致
WUWA_POOL_DISPLAY = {
    1: "限定角色池", 2: "限定武器池", 3: "常驻角色池", 4: "常驻武器池",
    5: "新手池", 6: "新手自选池", 7: "感恩定向唤取", 8: "角色新旅池",
    9: "武器新旅池", 10: "角色联动池", 11: "武器联动池",
}
# 与 wuwa_analysis.SHEET_POOL_MAP 的键一致，导出 xlsx 时用
WUWA_POOL_SHEETS = {
    1: "角色活动唤取", 2: "武器活动唤取", 3: "角色常驻唤取", 4: "武器常驻唤取",
    5: "新手唤取", 6: "新手自选唤取", 7: "新手自选唤取（感恩定向唤取）",
    8: "角色新旅唤取", 9: "武器新旅唤取", 10: "角色联动唤取", 11: "武器联动唤取",
}
_WUWA_TIME_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})")


def wuwa_time_compact(time_text: str) -> str:
    """把接口时间压成与 pool.json 导入一致的业务键片段。

    2026-07-30 20:17:42 和 2026-07-30T20:17:42+08:00 都得到
    20260730T2017420800，保证两条导入路径生成的 record_id 能对上。
    """
    match = _WUWA_TIME_RE.search(str(time_text or ""))
    if not match:
        return "".join(ch for ch in str(time_text or "") if ch.isdigit())
    year, month, day, hour, minute, second = match.groups()
    return f"{year}{month}{day}T{hour}{minute}{second}0800"


def wuwa_logs_dir(install_root: Path) -> Path:
    return install_root / "Client" / "Saved" / "Logs"


def decrypt_elog(buffer: bytes) -> bytes:
    out = bytearray(len(buffer))
    for index, value in enumerate(buffer):
        out[index] = value ^ (ELOG_KEY_ODD if (value & 1) == 0 else ELOG_KEY_EVEN)
    return bytes(out)


def read_wuwa_logs_text(install_root: Path) -> Tuple[str, int, int]:
    directory = wuwa_logs_dir(install_root)
    if not directory.is_dir():
        raise GachaSyncError(
            "没有找到鸣潮客户端日志目录（先在游戏里打开一次「抽卡记录」页面）",
            need_action="open_wuwa_share",
        )
    logs = sorted(
        (path for path in directory.iterdir() if re.match(r"^Client.*\.log$", path.name, re.I)),
        key=lambda path: path.name,
    )
    if not logs:
        raise GachaSyncError("鸣潮日志目录里没有 Client 日志文件", need_action="open_wuwa_share")
    parts: List[str] = []
    decoded = 0
    skipped = 0
    for path in logs:
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            text = raw.decode("utf-8", errors="replace")
        else:
            text = decrypt_elog(raw).decode("utf-8", errors="replace")
            if "\ufffd" in text:
                skipped += 1
                continue
        decoded += 1
        parts.append(text)
    return "\n".join(parts), decoded, skipped


def extract_wuwa_links(text: str) -> List[str]:
    return [match.group(0) for match in WUWA_LINK_RE.finditer(text or "")]


def parse_wuwa_link(url: str) -> Optional[Dict[str, Any]]:
    hash_index = url.find("#")
    if hash_index < 0:
        return None
    query = re.sub(r"^/record\??", "", url[hash_index:].lstrip("#"))
    from urllib.parse import parse_qs

    params = {key: values[0] for key, values in parse_qs(query).items() if values}
    player_id = params.get("player_id")
    resources_id = params.get("resources_id")
    server_id = params.get("svr_id")
    record_id = params.get("record_id")
    if not (player_id and resources_id and server_id and record_id):
        return None
    return {
        "player_id": player_id,
        "resources_id": resources_id,
        "server_id": server_id,
        "record_id": record_id,
        "lang": params.get("lang") or "zh-Hans",
        "oversea": "-oversea.aki-game" in url,
    }


def query_wuwa_pool(base_url: str, params: Dict[str, Any], pool_type: int) -> List[Dict[str, Any]]:
    body = {
        "playerId": params["player_id"],
        "cardPoolId": params["resources_id"],
        "cardPoolType": pool_type,
        "serverId": params["server_id"],
        "languageCode": params.get("lang") or "zh-Hans",
        "recordId": params["record_id"],
    }
    payload = _http_json(base_url, method="POST", body=body, timeout=20)
    if not isinstance(payload, dict) or payload.get("code") != 0:
        raise GachaSyncError(
            f"鸣潮抽卡接口异常（{WUWA_POOL_NAMES.get(pool_type, pool_type)}）："
            f"{(payload or {}).get('message') or '未知错误'}"
        )
    return list(payload.get("data") or [])


def sync_wuwa_gacha(
    install_root: Optional[Path] = None,
    manual_link: str = "",
) -> Dict[str, Any]:
    root = install_root or find_game_install_root("wuwa")
    text = ""
    decoded = skipped = 0
    if root is not None:
        try:
            text, decoded, skipped = read_wuwa_logs_text(root)
        except GachaSyncError:
            if not manual_link:
                raise
    params = None
    manual = str(manual_link or "").strip()
    if manual and re.match(r"^https?://", manual, re.I):
        params = parse_wuwa_link(manual)
    if params is None:
        links = extract_wuwa_links(text)
        for link in reversed(links):
            params = parse_wuwa_link(link)
            if params:
                break
    if params is None:
        if decoded == 0 and skipped > 0:
            raise GachaSyncError(
                "这份客户端日志解不开（游戏可能换了加密 key），请手动粘贴分享链接",
                need_action="manual_link",
            )
        raise GachaSyncError(
            "没有在日志里找到抽卡分享链接。请打开鸣潮 → 抽卡记录 → 右上角分享 → 复制链接，再回来同步。",
            need_action="open_wuwa_share",
        )
    base = WUWA_QUERY_API_OVERSEA if params.get("oversea") else WUWA_QUERY_API
    rows: List[Dict[str, Any]] = []
    per_pool: List[Dict[str, Any]] = []
    seq_by_key: Dict[Tuple[str, str], int] = {}
    requests = 0
    for pool_type in range(1, 12):
        items = query_wuwa_pool(base, params, pool_type)
        requests += 1
        for item in items:
            time_text = str(item.get("time") or "")
            resource_id = str(item.get("resourceId") or "")
            compact = wuwa_time_compact(time_text)
            # 业务键与 pool.json 路径一致；同一时刻抽到同名同品质物品时
            # 用 _2/_3 后缀区分，避免 ON CONFLICT 把第二件覆盖掉。
            key = (compact, resource_id)
            seq = seq_by_key.get(key, 0) + 1
            seq_by_key[key] = seq
            record_id = f"wuwa_{params['player_id']}_{compact}_{resource_id}"
            if seq > 1:
                record_id += f"_{seq}"
            pool_display = WUWA_POOL_DISPLAY.get(pool_type, f"卡池{pool_type}")
            pool_name = str(item.get("cardPoolType") or WUWA_POOL_NAMES.get(pool_type, ""))
            raw = dict(item)
            raw["pool_name"] = pool_name
            raw["pool_display"] = pool_display
            raw["sheet_name"] = WUWA_POOL_SHEETS.get(pool_type, "")
            rows.append({
                "record_id": record_id,
                "uid": str(params["player_id"]),
                "gacha_type": pool_name or WUWA_POOL_NAMES.get(pool_type, f"卡池{pool_type}"),
                "uigf_gacha_type": str(pool_type),
                "item_id": resource_id,
                "name": str(item.get("name") or ""),
                "item_type": "武器" if str(item.get("resourceType")) == "2" else "角色",
                "rank_type": str(item.get("qualityLevel") or ""),
                "count": 1,
                "time": time_text,
                "lang": "zh-cn",
                "timezone": "UTC+8",
                "raw_json": json.dumps(raw, ensure_ascii=False),
            })
        per_pool.append({"type": pool_type, "name": WUWA_POOL_NAMES.get(pool_type, ""), "count": len(items)})
        time.sleep(REQUEST_GAP)
    uid = str(params["player_id"])
    rows = sort_records(rows)
    warning = ""
    if not rows:
        warning = "11 个卡池都是空的：可能分享链接已过期，或这个账号还没有唤取记录，请重新分享一次"
    return {
        "ok": True,
        "game": "wuwa",
        "uid": uid,
        "rows": rows,
        "requests": requests,
        "pools": per_pool,
        "warning": warning,
    }


# ── 终末地：HGWebview.log → u8_token ───────────────────────────

ENDFIELD_LOG_PATHS = (
    ("hypergryph", "AppData/LocalLow/Hypergryph/Endfield/sdklogs/HGWebview.log"),
    ("gryphline", "AppData/LocalLow/Gryphline/Endfield/sdklogs/HGWebview.log"),
)
ENDFIELD_LINK_RE = re.compile(
    r"https://ef-webview\.(?:hypergryph|gryphline)\.com/page/gacha_[^\s\"']+"
)
ENDFIELD_CHAR_POOLS = (
    ("E_CharacterGachaPoolType_Special", "限定角色池"),
    ("E_CharacterGachaPoolType_Rerun", "重构角色池"),
    ("E_CharacterGachaPoolType_Joint", "辉光庆典"),
    ("E_CharacterGachaPoolType_Standard", "常驻角色池"),
    ("E_CharacterGachaPoolType_Beginner", "新手池"),
)
ENDFIELD_WEAPON_POOLS = (
    ("E_WeaponGachaPoolType_Special", "限定武器池"),
    ("E_WeaponGachaPoolType_Standard", "常驻武器池"),
    ("E_WeaponGachaPoolType_Rerun", "重构武器池"),
)


def endfield_log_paths(home: Optional[Path] = None) -> List[Tuple[str, Path]]:
    base = Path(home) if home else Path.home()
    return [(provider, base / relative) for provider, relative in ENDFIELD_LOG_PATHS]


def read_endfield_token_from_log(home: Optional[Path] = None) -> Optional[Dict[str, str]]:
    for provider, path in endfield_log_paths(home):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line in reversed(text.splitlines()):
            match = ENDFIELD_LINK_RE.search(line)
            if not match:
                continue
            from urllib.parse import parse_qs, urlsplit

            parts = urlsplit(match.group(0))
            query = {key: values[0] for key, values in parse_qs(parts.query).items() if values}
            token = query.get("u8_token")
            if not token:
                continue
            return {
                "provider": provider,
                "token": token,
                "server_id": query.get("server") or query.get("server_id") or "1",
            }
    return None


def normalize_endfield_time(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.isdigit():
        number = int(raw)
        if len(raw) == 13:
            stamp = number / 1000.0
        elif len(raw) == 10:
            stamp = float(number)
        else:
            return raw
        try:
            return datetime.fromtimestamp(stamp, CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return raw
    return raw.replace("T", " ").replace("Z", "")


def query_endfield_uid(provider: str, token: str, server_id: str) -> str:
    url = f"https://u8.{provider}.com/game/role/v1/query_role_list"
    payload = _http_json(url, method="POST", body={"token": token, "serverId": server_id}, timeout=20)
    if isinstance(payload, dict) and payload.get("status") == 0:
        return str((payload.get("data") or {}).get("uid") or "")
    return ""


def _fetch_endfield_pool(
    provider: str,
    token: str,
    server_id: str,
    pool_type: str,
    pool_name: str,
    index: int,
    mode: str,
) -> List[Dict[str, Any]]:
    endpoint = "weapon" if mode == "weapon" else "char"
    rows: List[Dict[str, Any]] = []
    seq_id = ""
    for _page in range(100):
        query = {
            "lang": "zh-cn",
            "token": token,
            "server_id": server_id,
            "pool_type": pool_type,
        }
        if seq_id:
            query["seq_id"] = seq_id
        url = f"https://ef-webview.{provider}.com/api/record/{endpoint}?" + urlencode(query)
        payload = _http_json(url, timeout=30)
        if not isinstance(payload, dict) or payload.get("code") != 0:
            raise GachaSyncError(
                f"终末地抽卡接口错误（{pool_name}）：{(payload or {}).get('msg') or '未知错误'}"
            )
        items = list((payload.get("data") or {}).get("list") or [])
        if not items:
            break
        for item in items:
            if str(item.get("kind") or "").startswith("gift"):
                continue
            is_weapon = mode == "weapon"
            rows.append({
                "record_id": str(item.get("seqId") or ""),
                "name": str((item.get("weaponName") if is_weapon else item.get("charName")) or ""),
                "time": normalize_endfield_time(item.get("gachaTs")),
                "item_id": str((item.get("weaponId") if is_weapon else item.get("charId")) or ""),
                "item_type": "weapon" if is_weapon else "character",
                "rank_type": str(item.get("rarity") or ""),
                "gacha_type": pool_name,
                "uigf_gacha_type": str(100 + index + 1) if is_weapon else str(index + 1),
                "pool_type": pool_type,
            })
        if not (payload.get("data") or {}).get("hasMore"):
            break
        seq_id = str(items[-1].get("seqId") or "")
        if not seq_id:
            break
    return rows


def sync_endfield_gacha_from_log(home: Optional[Path] = None) -> Dict[str, Any]:
    auth = read_endfield_token_from_log(home)
    if not auth:
        raise GachaSyncError(
            "HGWebview.log 里没有终末地抽卡 Token。请先在游戏里打开一次抽卡记录页面；"
            "若仍没有，请使用下方手动 Token/UID 同步。",
            need_action="open_endfield_gacha",
        )
    provider = auth["provider"]
    token = auth["token"]
    server_id = str(auth.get("server_id") or "1")
    uid = query_endfield_uid(provider, token, server_id)
    rows: List[Dict[str, Any]] = []
    requests = 0
    pools: List[Dict[str, Any]] = []
    for index, (pool_type, pool_name) in enumerate(ENDFIELD_CHAR_POOLS):
        batch = _fetch_endfield_pool(provider, token, server_id, pool_type, pool_name, index, "char")
        requests += 1
        rows.extend(batch)
        pools.append({"name": pool_name, "count": len(batch), "mode": "char"})
        time.sleep(REQUEST_GAP)
    for index, (pool_type, pool_name) in enumerate(ENDFIELD_WEAPON_POOLS):
        try:
            batch = _fetch_endfield_pool(provider, token, server_id, pool_type, pool_name, index, "weapon")
        except GachaSyncError as exc:
            LOGGER.warning("[终末地抽卡] 武器池同步失败，跳过: %s", exc)
            continue
        requests += 1
        rows.extend(batch)
        pools.append({"name": pool_name, "count": len(batch), "mode": "weapon"})
        time.sleep(REQUEST_GAP)
    rows = [row for row in rows if row.get("record_id") and row.get("time")]
    rows = sort_records(rows)
    if not rows:
        raise GachaSyncError("Token 可用，但最近没有可读取的终末地寻访记录")
    return {
        "ok": True,
        "game": "endfield",
        "uid": uid,
        "rows": rows,
        "requests": requests,
        "pools": pools,
    }
