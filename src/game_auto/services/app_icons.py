"""任务图标：按 app_config 登记的本机 exe 抽取图标并缓存成 PNG。

为什么抽本机 exe 而不是联网下图：每个任务的游戏本体 / 启动器路径本来就登记在
``app_config.json``（``game.exe_path`` / ``_discovery.game_exe_path`` / ``launcher``），
图标就在这些 exe 的资源段里——离线可用、不会随官网改版失效，也不必为十几个任务
维护一堆图源 URL。独立流程（XM / 重聚 / Qoder）没有 apps 配置，走顶层
``flow_exe_paths`` 登记的可执行文件；连 exe 都没有的聚合任务（薅羊毛集合）用仓库
内置图标 ``assets/icons/``。

产出口径：
- 图标按「exe 路径 + 修改时间 + 大小」签名缓存，签名变了才重抽；
- 统一缩放成正方形并做圆角透明处理（QML 的 ``clip`` 只裁矩形，圆角靠这里预先
  做好，界面侧不必加遮罩 effect）；
- 任何一步失败都返回空串，界面侧回退到首字徽标，绝不让任务列表因图标报错。

本模块只依赖 ctypes + Pillow，可在后台线程调用（不碰 Qt）。
"""

from __future__ import annotations

import ctypes
import glob
import hashlib
import logging
import os
import re
import struct
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from ..settings.paths import ASSETS_DIR, CACHE_DIR
from .file_ownership import ensure_owner_full_control

LOGGER = logging.getLogger("GameAutomation")

ICON_DIR = CACHE_DIR / "app_icons"
# 落盘尺寸：界面显示 28px，2x/4x 屏放大后仍清晰；再大只会白占缓存
ICON_SIZE = 128
# 圆角比例（与 QML 侧 28px 盒子 radius 8 对应：8 / 28 ≈ 0.29，取略方一点更好看）
CORNER_RATIO = 0.26

# 独立流程没有 apps 配置，图标改从顶层 flow_exe_paths 取
STANDALONE_EXE_KEYS: Dict[str, str] = {
    "XMFlow": "XM",
    "CJFlow": "CJ",
    "QoderFlow": "QODER",
}

# 没有对应 exe 的聚合任务用仓库内置图标（assets/icons/），随代码一起入库
BUNDLED_ICON_DIR = ASSETS_DIR / "icons"
BUNDLED_ICON_FILES: Dict[str, str] = {
    "WoolFlow": "wool_flow.png",
}

_DI_NORMAL = 0x0003
_DIB_RGB_COLORS = 0
_BI_RGB = 0

# .lnk（MS-SHLLINK）解析用常量：快捷方式自身没有图标资源，得先拿到目标 exe
_LNK_HEADER_SIZE = 0x4C
_LNK_FLAG_HAS_TARGET_ID_LIST = 0x01
_LNK_FLAG_HAS_LINK_INFO = 0x02
_LNK_FLAG_VOLUME_AND_LOCAL_BASE = 0x01
# LinkInfoHeaderSize 达到 0x24 才有 Unicode 版 LocalBasePath 偏移
_LNK_LINK_INFO_UNICODE_HEADER = 0x24

_LOCK = threading.Lock()


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def _load_win32():
    """按需加载并声明 Win32 签名；非 Windows 环境直接返回 None。"""
    if os.name != "nt":
        return None
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    # PrivateExtractIconsW 由 user32 导出（不是 shell32），能按任意尺寸取图标
    user32.PrivateExtractIconsW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.UINT),
        wintypes.UINT, wintypes.UINT,
    ]
    user32.PrivateExtractIconsW.restype = wintypes.UINT
    shell32.ExtractIconExW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int,
        ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.HICON), wintypes.UINT,
    ]
    shell32.ExtractIconExW.restype = wintypes.UINT

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]

    user32.DrawIconEx.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON,
        ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HBRUSH, wintypes.UINT,
    ]
    user32.DrawIconEx.restype = wintypes.BOOL
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.DestroyIcon.restype = wintypes.BOOL
    return shell32, gdi32, user32


_WIN32 = _load_win32()


def iter_icon_sources(
    app_key: str,
    app_cfg: Optional[Dict] = None,
    flow_exe_paths: Optional[Dict[str, str]] = None,
) -> List[str]:
    """按优先级列出该任务可能带图标的本机文件（未解析通配符、未判存在）。

    顺序：游戏本体 exe → 启动器 → 脚本 exe → 启动方案里的启动器 → 独立流程登记的
    exe。游戏本体排最前，是因为第三方脚本（BetterGI / ok-ww 之类）的图标是脚本
    自己的，拿它当游戏图标会误导。
    """
    cfg = app_cfg or {}
    discovery = cfg.get("_discovery") or {}
    game = cfg.get("game") or {}
    candidates: List[Optional[str]] = [
        game.get("exe_path"),
        discovery.get("game_exe_path"),
        cfg.get("launcher"),
        discovery.get("launcher"),
        discovery.get("script_exe_path"),
    ]
    for option in cfg.get("launcher_options") or []:
        if isinstance(option, dict):
            candidates.append(option.get("launcher"))
    flow_key = STANDALONE_EXE_KEYS.get(app_key)
    if flow_key and flow_exe_paths:
        candidates.append(flow_exe_paths.get(flow_key))
    return [str(c) for c in candidates if c]


_UNEXPANDED_ENV_RE = re.compile(r"%[A-Za-z_][A-Za-z0-9_()]*%")


def resolve_existing(path_or_pattern: str) -> Optional[Path]:
    """把配置里的路径（可含 ``*`` 通配与环境变量）解析成真实存在的文件。"""
    if not path_or_pattern:
        return None
    expanded = os.path.expandvars(str(path_or_pattern).strip())
    if not expanded or _UNEXPANDED_ENV_RE.search(expanded):
        return None
    if any(ch in expanded for ch in "*?"):
        try:
            matches = sorted(glob.glob(expanded))
        except Exception:  # noqa: BLE001 - 非法模式直接放弃该候选
            return None
        for match in matches:
            candidate = Path(match)
            if candidate.is_file():
                return candidate
        return None
    candidate = Path(expanded)
    return candidate if candidate.is_file() else None


def _read_cstring(buf: bytes, offset: int, unicode_: bool) -> str:
    if offset <= 0 or offset >= len(buf):
        return ""
    if unicode_:
        end = offset
        while end + 1 < len(buf) and buf[end:end + 2] != b"\x00\x00":
            end += 2
        return buf[offset:end].decode("utf-16-le", errors="ignore")
    end = buf.find(b"\x00", offset)
    if end < 0:
        end = len(buf)
    return buf[offset:end].decode("mbcs", errors="ignore")


def shortcut_target(path: Path) -> Optional[Path]:
    """读 .lnk 的本地目标路径（LinkInfo.LocalBasePath）；解析不出返回 None。"""
    try:
        data = path.read_bytes()
    except OSError as exc:
        LOGGER.debug("[AppIcon] 快捷方式读取失败（%s）: %s", path, exc)
        return None
    if len(data) < _LNK_HEADER_SIZE or struct.unpack_from("<I", data, 0)[0] != _LNK_HEADER_SIZE:
        return None

    flags = struct.unpack_from("<I", data, 0x14)[0]
    offset = _LNK_HEADER_SIZE
    if flags & _LNK_FLAG_HAS_TARGET_ID_LIST:
        offset += 2 + struct.unpack_from("<H", data, offset)[0]
    if not flags & _LNK_FLAG_HAS_LINK_INFO:
        return None

    info_size = struct.unpack_from("<I", data, offset)[0]
    info = data[offset:offset + info_size]
    if len(info) < 28 or not struct.unpack_from("<I", info, 8)[0] & _LNK_FLAG_VOLUME_AND_LOCAL_BASE:
        return None
    header_size = struct.unpack_from("<I", info, 4)[0]
    local_base = ""
    if header_size >= _LNK_LINK_INFO_UNICODE_HEADER:
        local_base = _read_cstring(info, struct.unpack_from("<I", info, 28)[0], True)
    if not local_base:
        local_base = _read_cstring(info, struct.unpack_from("<I", info, 16)[0], False)
    target = resolve_existing(local_base)
    return target


def _extract_hicon(path: Path, size: int) -> int:
    """取指定尺寸的 HICON；按尺寸抽取失败时退回系统大/小图标。"""
    shell32, _gdi32, user32 = _WIN32
    hicon = wintypes.HICON()
    icon_id = wintypes.UINT()
    count = user32.PrivateExtractIconsW(
        str(path), 0, size, size, ctypes.byref(hicon), ctypes.byref(icon_id), 1, 0
    )
    if count and hicon.value:
        return hicon.value
    large = wintypes.HICON()
    small = wintypes.HICON()
    if shell32.ExtractIconExW(str(path), 0, ctypes.byref(large), ctypes.byref(small), 1):
        if large.value:
            return large.value
        if small.value:
            return small.value
    return 0


def _render_hicon(hicon: int, size: int):
    """把 HICON 画进 32bpp 顶向下 DIB，返回 RGBA 图像。"""
    from PIL import Image

    _shell32, gdi32, user32 = _WIN32
    info = _BITMAPINFO()
    info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    info.bmiHeader.biWidth = size
    info.bmiHeader.biHeight = -size  # 负值 = 顶向下，行序与 PIL 一致
    info.bmiHeader.biPlanes = 1
    info.bmiHeader.biBitCount = 32
    info.bmiHeader.biCompression = _BI_RGB

    bits = ctypes.c_void_p()
    hdc = gdi32.CreateCompatibleDC(None)
    if not hdc:
        return None
    hbmp = gdi32.CreateDIBSection(
        None, ctypes.byref(info), _DIB_RGB_COLORS, ctypes.byref(bits), None, 0
    )
    if not hbmp or not bits:
        gdi32.DeleteDC(hdc)
        return None
    previous = gdi32.SelectObject(hdc, hbmp)
    try:
        user32.DrawIconEx(hdc, 0, 0, hicon, size, size, 0, None, _DI_NORMAL)
        buffer = ctypes.string_at(bits, size * size * 4)
    finally:
        gdi32.SelectObject(hdc, previous)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc)
    return Image.frombuffer("RGBA", (size, size), buffer, "raw", "BGRA", 0, 1).copy()


def _to_square(image, size: int):
    """居中裁成正方形并缩放到 size。"""
    from PIL import Image

    width, height = image.size
    if width != height:
        side = min(width, height)
        left = (width - side) // 2
        top = (height - side) // 2
        image = image.crop((left, top, left + side, top + side))
    if image.size != (size, size):
        image = image.resize((size, size), Image.LANCZOS)
    return image


def extract_icon_image(path: Path, size: int = ICON_SIZE):
    """抽图标并规整成正方形 RGBA；失败返回 None。"""
    if _WIN32 is None:
        return None

    hicon = _extract_hicon(path, size)
    if not hicon:
        return None
    _shell32, _gdi32, user32 = _WIN32
    try:
        image = _render_hicon(hicon, size)
    finally:
        user32.DestroyIcon(hicon)
    if image is None:
        return None

    # 老式图标写进 DIB 后 alpha 全 0：按不透明处理，否则整块透明看不见
    if image.getchannel("A").getextrema() == (0, 0):
        image.putalpha(255)
    return _to_square(image, size)


def load_bundled_image(path: Path, size: int = ICON_SIZE):
    """读仓库内置图标（assets/icons/）并规整成正方形 RGBA；失败返回 None。"""
    from PIL import Image

    try:
        with Image.open(path) as image:
            return _to_square(image.convert("RGBA"), size)
    except Exception as exc:  # noqa: BLE001 - 坏图只降级成首字徽标
        LOGGER.debug("[AppIcon] 内置图标读取失败（%s）: %s", path, exc)
        return None


def round_corners(image, ratio: float = CORNER_RATIO):
    """给图标套圆角透明蒙版（4 倍超采样，边缘才不锯齿）。"""
    from PIL import Image, ImageDraw

    size = image.size[0]
    scale = 4
    mask = Image.new("L", (size * scale, size * scale), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle(
        (0, 0, size * scale - 1, size * scale - 1),
        radius=int(size * scale * ratio),
        fill=255,
    )
    mask = mask.resize((size, size), Image.LANCZOS)
    rounded = image.convert("RGBA")
    rounded.putalpha(Image.composite(rounded.getchannel("A"), Image.new("L", image.size, 0), mask))
    return rounded


def _signature(path: Path) -> str:
    stat = path.stat()
    raw = f"{path}|{stat.st_mtime_ns}|{stat.st_size}|{ICON_SIZE}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _cache_target(app_key: str, path: Path) -> Path:
    return ICON_DIR / f"{app_key}-{_signature(path)}.png"


def _drop_stale(app_key: str, keep: Path) -> None:
    for old in ICON_DIR.glob(f"{app_key}-*.png"):
        if old != keep:
            try:
                old.unlink()
            except OSError:
                LOGGER.debug("[AppIcon] 旧缓存删除失败: %s", old)


def bundled_icon_path(app_key: str) -> Optional[Path]:
    """该任务是否有仓库内置图标；有则返回存在的文件路径。"""
    name = BUNDLED_ICON_FILES.get(app_key)
    if not name:
        return None
    candidate = BUNDLED_ICON_DIR / name
    return candidate if candidate.is_file() else None


def _cached_icon(app_key: str, source: Path, loader) -> str:
    """按签名落缓存并返回 URI；抽图失败返回空串（调用方继续试下一个源）。"""
    with _LOCK:
        target = _cache_target(app_key, source)
        if not target.is_file():
            image = loader(source)
            if image is None:
                return ""
            ICON_DIR.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".png.tmp")
            round_corners(image).save(tmp, format="PNG")
            tmp.replace(target)
            ensure_owner_full_control(target)
            _drop_stale(app_key, target)
        return target.resolve().as_uri()


def get_app_icon_uri(
    app_key: str,
    app_cfg: Optional[Dict] = None,
    flow_exe_paths: Optional[Dict[str, str]] = None,
) -> str:
    """返回该任务图标的 ``file:///`` URI；没有可用图标时返回空串。"""
    for source in iter_icon_sources(app_key, app_cfg, flow_exe_paths):
        path = resolve_existing(source)
        if path is None:
            continue
        try:
            uri = _cached_icon(app_key, path, extract_icon_image)
        except Exception as exc:  # noqa: BLE001 - 图标失败只降级，不影响任务列表
            LOGGER.debug("[AppIcon] %s 抽图标失败（%s）: %s", app_key, path, exc)
            continue
        if uri:
            return uri
    bundled = bundled_icon_path(app_key)
    if bundled is not None:
        try:
            return _cached_icon(app_key, bundled, load_bundled_image)
        except Exception as exc:  # noqa: BLE001 - 同上
            LOGGER.debug("[AppIcon] %s 内置图标失败（%s）: %s", app_key, bundled, exc)
    return ""


def get_icon_uri_for_path(cache_key: str, path_or_pattern: str) -> str:
    """给一个显式登记的可执行文件路径取图标 URI（薅羊毛子流程这类没有 apps 配置的任务）。

    ``cache_key`` 只用于缓存文件名，与 app_config 的 app_key 无关；``.lnk`` 快捷方式
    自身没有图标资源，先解析到目标 exe 再抽。
    """
    path = resolve_existing(path_or_pattern)
    if path is None:
        return ""
    target = path
    if path.suffix.lower() == ".lnk":
        target = shortcut_target(path)
        if target is None:
            return ""
    try:
        return _cached_icon(cache_key, target, extract_icon_image)
    except Exception as exc:  # noqa: BLE001 - 图标失败只降级，不影响列表
        LOGGER.debug("[AppIcon] %s 抽图标失败（%s）: %s", cache_key, target, exc)
        return ""


def build_icon_map(
    app_order: Iterable[str],
    apps: Dict[str, Dict],
    flow_exe_paths: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """批量取图标：``{app_key: file:///...}``，没有图标的 key 不入表。"""
    icons: Dict[str, str] = {}
    for app_key in app_order:
        uri = get_app_icon_uri(app_key, apps.get(app_key) or {}, flow_exe_paths)
        if uri:
            icons[app_key] = uri
    return icons
