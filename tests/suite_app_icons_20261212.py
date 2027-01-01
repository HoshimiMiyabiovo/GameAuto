# -*- coding: utf-8 -*-
"""任务图标抽取回归（2026-12-12）。

背景：自动化运行页每行原本只画一个首字色块，17 个任务全靠猜。改成从本机登记的
exe 里抽游戏图标（`services/app_icons.py`），抽不到才回退首字。

本套件锁定：
1. 图标源优先级：游戏本体 exe 排在脚本 exe 之前（拿脚本图标当游戏图标会误导）；
2. 独立流程（XM / 重聚 / Qoder）改走顶层 flow_exe_paths；
3. 通配符路径能解析、缺失路径不抛异常；无任何源时返回空串（界面回退首字）；
4. 圆角蒙版：四角透明、中心不透明；
5. 真机 exe 能抽出图标并按签名落缓存，二次调用复用缓存不重抽（依赖系统自带的
   shell32.dll，取不到就 SKIP——外部文件不是回归契约）；
6. 没有 exe 的聚合任务（薅羊毛集合）走仓库内置图标 `assets/icons/`，同样圆角化落缓存；
7. 薅羊毛子流程按登记路径取图标：`.lnk` 快捷方式先解析到目标 exe 再抽。

跑法：.venv\\Scripts\\python.exe tests\\suite_app_icons_20261212.py
"""

import os
import shutil
import struct
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.services import app_icons  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def test_source_priority():
    print("[1] 图标源优先级")
    cfg = {
        "game": {"exe_path": "X:\\labs\\game\\game.exe"},
        "launcher": "X:\\labs\\script\\runner.exe",
        "_discovery": {
            "game_exe_path": "X:\\labs\\game\\game.exe",
            "script_exe_path": "X:\\labs\\script\\runner.exe",
        },
        "launcher_options": [{"name": "opt", "launcher": "X:\\labs\\opt\\opt.exe"}],
    }
    sources = app_icons.iter_icon_sources("FakeGame", cfg, {})
    check("游戏本体排第一", sources[0] == "X:\\labs\\game\\game.exe", sources[:2])
    check("脚本 exe 排在游戏之后", sources.index("X:\\labs\\script\\runner.exe") > 0)
    check("启动方案也纳入", "X:\\labs\\opt\\opt.exe" in sources)
    check("无配置返回空列表", app_icons.iter_icon_sources("FakeGame", {}, {}) == [])


def test_standalone_flow_sources():
    print("[2] 独立流程走 flow_exe_paths")
    flows = {"XM": "X:\\labs\\xm\\xm.exe", "QODER": "X:\\labs\\qoder\\qoder.exe"}
    check("XMFlow 命中 XM", app_icons.iter_icon_sources("XMFlow", {}, flows) == ["X:\\labs\\xm\\xm.exe"])
    check("QoderFlow 命中 QODER", app_icons.iter_icon_sources("QoderFlow", {}, flows) == ["X:\\labs\\qoder\\qoder.exe"])
    check("未登记的聚合流程无源", app_icons.iter_icon_sources("WoolFlow", {}, flows) == [])


def test_resolve_existing():
    print("[3] 路径解析")
    tmp = PROJECT_ROOT / ".temp" / "app_icons_suite"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        target = tmp / "fake_game.exe"
        target.write_bytes(b"MZ")
        check("存在的文件能解析", app_icons.resolve_existing(str(target)) == target)
        check("缺失文件返回 None", app_icons.resolve_existing(str(tmp / "nope.exe")) is None)
        check("通配符能解析", app_icons.resolve_existing(str(tmp / "fake_*.exe")) == target)
        check("空串返回 None", app_icons.resolve_existing("") is None)
        from unittest.mock import patch

        with patch.dict(os.environ, {"GA_TEST_ICON_DIR": str(tmp)}):
            check("已定义环境变量可 expandvars 解析",
                  app_icons.resolve_existing(r"%GA_TEST_ICON_DIR%\fake_game.exe") == target)
        check("未展开 %VAR% 返回 None（不落相对路径）",
              app_icons.resolve_existing(r"%GA_NONEXISTENT_VAR_XYZ%\fake_game.exe") is None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_no_source_returns_empty():
    print("[4] 无图标源时降级")
    check("返回空串", app_icons.get_app_icon_uri("FakeGame", {}, {}) == "")
    check("路径不存在也返回空串",
          app_icons.get_app_icon_uri("FakeGame", {"launcher": "X:\\labs\\missing.exe"}, {}) == "")


def test_round_corners():
    print("[5] 圆角蒙版")
    from PIL import Image

    image = Image.new("RGBA", (64, 64), (10, 200, 120, 255))
    rounded = app_icons.round_corners(image)
    check("尺寸不变", rounded.size == (64, 64))
    check("四角透明", rounded.getpixel((0, 0))[3] == 0 and rounded.getpixel((63, 0))[3] == 0)
    check("中心不透明", rounded.getpixel((32, 32))[3] == 255)
    check("颜色保留", rounded.getpixel((32, 32))[:3] == (10, 200, 120))


def test_extract_and_cache():
    print("[6] 真机 exe 抽图标 + 缓存复用")
    system_root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT") or ""
    candidate = Path(system_root) / "System32" / "shell32.dll" if system_root else None
    if candidate is None or not candidate.is_file():
        print(f"  SKIP 找不到系统 shell32.dll（{candidate}）")
        return
    cache_dir = PROJECT_ROOT / ".temp" / "app_icons_suite_cache"
    shutil.rmtree(cache_dir, ignore_errors=True)
    original = app_icons.ICON_DIR
    app_icons.ICON_DIR = cache_dir
    try:
        uri = app_icons.get_app_icon_uri("SuiteProbe", {"launcher": str(candidate)}, {})
        check("返回 file URI", uri.startswith("file:///"), uri[:40])
        files = list(cache_dir.glob("SuiteProbe-*.png"))
        check("落了一个缓存文件", len(files) == 1, [f.name for f in files])
        if files:
            from PIL import Image

            with Image.open(files[0]) as cached:
                check("缓存是正方形 PNG", cached.size == (app_icons.ICON_SIZE, app_icons.ICON_SIZE))
            mtime = files[0].stat().st_mtime_ns
            again = app_icons.get_app_icon_uri("SuiteProbe", {"launcher": str(candidate)}, {})
            check("二次调用 URI 不变", again == uri)
            check("二次调用不重抽", files[0].stat().st_mtime_ns == mtime)
    finally:
        app_icons.ICON_DIR = original
        shutil.rmtree(cache_dir, ignore_errors=True)


def test_bundled_fallback():
    print("[7] 无 exe 的聚合任务走仓库内置图标")
    bundled = app_icons.bundled_icon_path("WoolFlow")
    check("薅羊毛集合登记了内置图标", bundled is not None and bundled.is_file(), str(bundled))
    check("未登记的任务没有内置图标", app_icons.bundled_icon_path("FakeGame") is None)
    if bundled is None:
        return
    cache_dir = PROJECT_ROOT / ".temp" / "app_icons_suite_bundled"
    shutil.rmtree(cache_dir, ignore_errors=True)
    original = app_icons.ICON_DIR
    app_icons.ICON_DIR = cache_dir
    try:
        uri = app_icons.get_app_icon_uri("WoolFlow", {}, {})
        check("返回 file URI", uri.startswith("file:///"), uri[:40])
        files = list(cache_dir.glob("WoolFlow-*.png"))
        check("落了一个缓存文件", len(files) == 1, [f.name for f in files])
        if files:
            from PIL import Image

            with Image.open(files[0]) as cached:
                check("缓存是正方形 PNG", cached.size == (app_icons.ICON_SIZE, app_icons.ICON_SIZE))
                check("四角已透明", cached.convert("RGBA").getpixel((0, 0))[3] == 0)
    finally:
        app_icons.ICON_DIR = original
        shutil.rmtree(cache_dir, ignore_errors=True)


def _make_lnk(target: Path) -> bytes:
    """造一个最小 .lnk：只带 LinkInfo（ANSI LocalBasePath），够解析器取目标。"""
    header = bytearray(0x4C)
    struct.pack_into("<I", header, 0, 0x4C)
    struct.pack_into("<I", header, 0x14, 0x02)  # HasLinkInfo，无 IDList
    local = str(target).encode("mbcs") + b"\x00"
    suffix = b"\x00"
    info = bytearray(28)
    struct.pack_into("<I", info, 0, 28 + len(local) + len(suffix))
    struct.pack_into("<I", info, 4, 0x1C)  # 无 Unicode 偏移
    struct.pack_into("<I", info, 8, 0x01)  # VolumeIDAndLocalBasePath
    struct.pack_into("<I", info, 16, 28)   # LocalBasePathOffset
    struct.pack_into("<I", info, 24, 28 + len(local))
    return bytes(header) + bytes(info) + local + suffix


def test_path_icon_with_shortcut():
    print("[8] 按登记路径取图标（薅羊毛子流程）")
    check("空路径返回空串", app_icons.get_icon_uri_for_path("wool_NONE", "") == "")
    check("缺失路径返回空串",
          app_icons.get_icon_uri_for_path("wool_NONE", "X:\\labs\\missing.exe") == "")

    tmp = PROJECT_ROOT / ".temp" / "app_icons_suite_lnk"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        target = tmp / "fake_target.exe"
        target.write_bytes(b"MZ")
        lnk = tmp / "fake_shortcut.lnk"
        lnk.write_bytes(_make_lnk(target))
        check("快捷方式能解析到目标", app_icons.shortcut_target(lnk) == target)
        check("非快捷方式返回 None", app_icons.shortcut_target(target) is None)
        garbage = tmp / "garbage.lnk"
        garbage.write_bytes(b"not a shell link")
        check("坏文件返回 None", app_icons.shortcut_target(garbage) is None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    system_root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT") or ""
    candidate = Path(system_root) / "System32" / "shell32.dll" if system_root else None
    if candidate is None or not candidate.is_file():
        print(f"  SKIP 找不到系统 shell32.dll（{candidate}）")
        return
    cache_dir = PROJECT_ROOT / ".temp" / "app_icons_suite_path"
    shutil.rmtree(cache_dir, ignore_errors=True)
    original = app_icons.ICON_DIR
    app_icons.ICON_DIR = cache_dir
    try:
        uri = app_icons.get_icon_uri_for_path("wool_PROBE", str(candidate))
        check("按路径返回 file URI", uri.startswith("file:///"), uri[:40])
        check("缓存落在该 key 下", len(list(cache_dir.glob("wool_PROBE-*.png"))) == 1)
    finally:
        app_icons.ICON_DIR = original
        shutil.rmtree(cache_dir, ignore_errors=True)


def main():
    test_source_priority()
    test_standalone_flow_sources()
    test_resolve_existing()
    test_no_source_returns_empty()
    test_round_corners()
    test_extract_and_cache()
    test_bundled_fallback()
    test_path_icon_with_shortcut()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
