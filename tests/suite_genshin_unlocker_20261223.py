"""原神 FufuLauncher.UnlockerIsland 插件集成纯逻辑回归（2026-12-23）。

覆盖：
1. 默认配置与边界规范化（target_fps 钳位、类型转换、空路径）。
2. config.ini 解析与原地更新：只改 5 个目标段，保留其余段、注释与 CRLF 换行；
   缺失段补在 `[DEV]` 之前；无变化返回 changed=False；首次改写生成备份。
3. DLL 路径解析：显式文件 / 插件目录 / 启动器目录 / 空值自动探测（临时夹具）。
4. `should_use_for_exe` 与失败路径（缺 DLL / 体积过小）无副作用返回。
5. Windows x64 `ctypes` 注入 API 签名声明检查（`restype` 为指针/句柄，防 64 位截断）。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.runtime import genshin_fps_unlocker as gfu  # noqa: E402
from game_auto.runtime import genshin_unlocker as gu  # noqa: E402
from game_auto.settings import defaults as cfg_defaults  # noqa: E402
from game_auto.settings import manager as cfg_manager  # noqa: E402

SAMPLE_INI = (
    "[General]\r\n"
    "Name = FufuLauncher-Plugin\r\n"
    "File = FufuLauncher.UnlockerIsland.dll\r\n"
    "\r\n"
    "[FpsUnlock]\r\n"
    "Name = 解锁帧率限制\r\n"
    "Type = bool\r\n"
    "Value = 0\r\n"
    "\r\n"
    "[TargetFps]\r\n"
    "Name = 目标帧率\r\n"
    "Type = int\r\n"
    "Value = 60\r\n"
    "\r\n"
    "[PreventDetectionPopup]\r\n"
    "Name = 解帧防弹窗\r\n"
    "Type = bool\r\n"
    "Value = 0\r\n"
    "\r\n"
    "[DisableFog]\r\n"
    "Name = 禁用雾气效果\r\n"
    "Type = bool\r\n"
    "Value = 1\r\n"
    "\r\n"
    "[HideUID]\r\n"
    "Name = 隐藏右下角UID\r\n"
    "Type = bool\r\n"
    "Value = 1\r\n"
    "\r\n"
    "[DEV]\r\n"
    "Name = 开发者选项\r\n"
    "Type = string\r\n"
    "Value = 普通用户无法使用\r\n"
)


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _make_temp_dir() -> Path:
    # 放 .temp 而非 data/cache：避开 is_production_data_path 写保护，验证备份链路
    base = PROJECT_ROOT / ".temp"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="ga_unlocker_", dir=str(base)))


def test_defaults_and_normalize() -> None:
    d = cfg_defaults.DEFAULT_GENSHIN_UNLOCKER
    _assert(d["enabled"] is False, "默认必须关闭")
    _assert(cfg_manager._default_config()["genshin_unlocker"] == d, "manager 默认段未接线")

    norm_low = gu.normalize_config({"target_fps": 5, "dll_path": ' "X:\\fake\\a.dll" '})
    _assert(norm_low["target_fps"] == gu.MIN_TARGET_FPS, f"低帧率未钳位: {norm_low}")
    _assert(norm_low["dll_path"] == r"X:\fake\a.dll", f"引号未去除: {norm_low}")

    norm_high = gu.normalize_config({"target_fps": 9999})
    _assert(norm_high["target_fps"] == gu.MAX_TARGET_FPS, f"高帧率未钳位: {norm_high}")

    norm_bad = gu.normalize_config({"target_fps": "oops", "mode": "unknown_mode", "power_save": 1})
    _assert(norm_bad["target_fps"] == 120, f"非法帧率未回退默认: {norm_bad}")
    _assert(norm_bad["mode"] == "external", f"非法模式未回退 external: {norm_bad}")
    _assert(norm_bad["power_save"] is True, f"power_save 类型未规范化: {norm_bad}")

    norm_fufu = gu.normalize_config({"mode": "fufu_plugin"})
    _assert(norm_fufu["mode"] == "fufu_plugin", f"合法模式被覆盖: {norm_fufu}")

    norm_lite = gu.normalize_config({"mode": "island_lite", "vsync_override": 0})
    _assert(norm_lite["mode"] == "island_lite", f"island_lite 模式被覆盖: {norm_lite}")
    _assert(norm_lite["vsync_override"] is False, f"vsync_override 未规范化: {norm_lite}")


def test_ini_sync_preserves_other_sections_and_inserts_before_dev() -> None:
    tmp = _make_temp_dir()
    try:
        ini = tmp / "config.ini"
        ini.write_bytes(SAMPLE_INI.encode("utf-8"))
        cfg = gu.normalize_config({
            "enabled": True,
            "fps_unlock": True,
            "target_fps": 240,
            "prevent_detection_popup": True,
            "disable_char_fade": True,
            "remove_team_anim": False,
        })
        changed, updated = gu.sync_plugin_config_ini(ini, cfg, backup=False)
        _assert(changed is True, "首次同步应有变更")
        _assert(
            set(updated) == set(gu.MANAGED_INI_SECTIONS.keys()),
            f"更新段集合异常: {updated}",
        )

        raw = ini.read_bytes().decode("utf-8")
        _assert("\r\n" in raw, "应保留 CRLF 换行")
        _assert(raw.index("[DisableCharFade]") < raw.index("[DEV]"), "缺失段应插在 [DEV] 之前")
        _assert(raw.index("[RemoveTeamAnim]") < raw.index("[DEV]"), "缺失段应插在 [DEV] 之前")
        _assert(raw.index("[VSync]") < raw.index("[DEV]"), "缺失段应插在 [DEV] 之前")

        vals = gu.parse_plugin_ini_values(ini)
        _assert(vals["FpsUnlock"] == "1", vals)
        _assert(vals["TargetFps"] == "240", vals)
        _assert(vals["PreventDetectionPopup"] == "1", vals)
        _assert(vals["VSync"] == "1", vals)
        _assert(vals["DisableCharFade"] == "1", vals)
        _assert(vals["RemoveTeamAnim"] == "0", vals)
        # 未管理的段必须原样保留
        _assert(vals["DisableFog"] == "1", f"DisableFog 被改动: {vals}")
        _assert(vals["HideUID"] == "1", f"HideUID 被改动: {vals}")
        _assert(vals["DEV"] == "普通用户无法使用", f"DEV 被改动: {vals}")

        # 幂等：再同步一次无变更
        changed2, updated2 = gu.sync_plugin_config_ini(ini, cfg, backup=False)
        _assert(changed2 is False and updated2 == [], f"幂等失败: {changed2}, {updated2}")

        # 备份路径测试（指向临时目录，不写生产 data/cache/config_backups）
        backup_dir = tmp / "backups"
        cfg2 = gu.normalize_config({**cfg, "target_fps": 144})
        with mock.patch.object(gu, "CONFIG_BACKUP_DIR", backup_dir):
            changed3, updated3 = gu.sync_plugin_config_ini(ini, cfg2, backup=True)
        _assert(changed3 is True and updated3 == ["TargetFps"], f"单键变更异常: {changed3}, {updated3}")
        backups = list(backup_dir.glob("fufu_plugin_config_*.ini"))
        _assert(len(backups) == 1, f"未生成备份: {backups}")
        _assert(gu.parse_plugin_ini_values(backups[0])["TargetFps"] == "240", "备份应为改前内容")
    finally:
        for p in sorted(tmp.rglob("*"), reverse=True):
            try:
                if p.is_file():
                    p.unlink()
                else:
                    p.rmdir()
            except OSError:
                pass
        try:
            tmp.rmdir()
        except OSError:
            pass


def test_resolve_dll_and_should_use() -> None:
    tmp = _make_temp_dir()
    try:
        plugin_dir = tmp / "FufuLauncher" / "Plugins" / "FuFuPlugin"
        plugin_dir.mkdir(parents=True)
        dll = plugin_dir / gu.PLUGIN_DLL_NAME
        dll.write_bytes(b"X" * (gu.MIN_DLL_SIZE_BYTES + 128))

        # 显式文件路径 / 插件目录 / 启动器根目录三种传法都能解析
        _assert(gu.resolve_dll_path({"dll_path": str(dll)}) == dll, "文件路径解析失败")
        _assert(gu.resolve_dll_path({"dll_path": str(plugin_dir)}) == dll, "插件目录解析失败")
        _assert(
            gu.resolve_dll_path({"dll_path": str(tmp / "FufuLauncher")}) == dll,
            "启动器根目录解析失败",
        )
        _assert(
            gu.resolve_dll_path({"dll_path": str(tmp / "missing.dll")}) is None,
            "显式不存在路径不应静默回退",
        )

        # should_use_for_exe 门控
        _assert(
            gu.should_use_for_exe(r"C:\fake\YuanShen.exe", {"enabled": True}) is True,
            "启用且为 YuanShen.exe 应返回 True",
        )
        _assert(
            gu.should_use_for_exe(r"C:\fake\YuanShen.exe", {"enabled": False}) is False,
            "关闭时应返回 False",
        )
        _assert(
            gu.should_use_for_exe(r"C:\fake\BetterGI.exe", {"enabled": True}) is False,
            "非 YuanShen.exe 应返回 False",
        )

        # 体积过小 / 文件缺失拦截
        tiny = tmp / "tiny.dll"
        tiny.write_bytes(b"small")
        fake_exe = tmp / "YuanShen.exe"
        fake_exe.write_bytes(b"MZ")
        pid, ok, msg = gu.launch_exe_with_dll(fake_exe, tiny)
        _assert(pid is None and ok is False and "体积异常" in msg, f"小体积 DLL 未拦截: {pid}, {ok}, {msg}")

        pid2, ok2, msg2 = gu.launch_genshin_with_unlocker(
            fake_exe,
            cfg={"enabled": True, "mode": "fufu_plugin", "dll_path": str(tmp / "nope.dll")},
        )
        _assert(pid2 is None and ok2 is False and "未找到" in msg2, f"缺失 DLL 未拦截: {msg2}")
    finally:
        for p in sorted(tmp.rglob("*"), reverse=True):
            try:
                if p.is_file():
                    p.unlink()
                else:
                    p.rmdir()
            except OSError:
                pass
        try:
            tmp.rmdir()
        except OSError:
            pass


def test_win32_ctypes_pointer_safety() -> None:
    if sys.platform != "win32":
        return
    import ctypes

    k32 = gu._load_kernel32()
    _assert(k32.VirtualAllocEx.restype is ctypes.c_void_p, "VirtualAllocEx restype 必须为 c_void_p")
    _assert(k32.GetProcAddress.restype is ctypes.c_void_p, "GetProcAddress restype 必须为 c_void_p")
    _assert(k32.GetModuleHandleW.restype is ctypes.c_void_p, "GetModuleHandleW restype 必须为 c_void_p")
    _assert(k32.CreateRemoteThread.restype is not None, "CreateRemoteThread restype 不能为空")
    _assert(os.path.basename(gu.resolve_plugin_config_path(Path("X:/p/a.dll"))) == "config.ini", "ini 路径错误")


def _build_synthetic_pe(
    *,
    target_var_init: int = -1,
    writable_data: bool = True,
) -> bytes:
    """构造最小 PE64 夹具：.text / .data / il2cpp，含 1 个诱饵命中与 1 个合法目标命中。"""
    import struct

    buf = bytearray(0x4000)
    # DOS header + e_lfanew = 0x80
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x80)
    # PE header (COFF)
    buf[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", buf, 0x84, 0x8664, 3, 0, 0, 0, 0xF0, 0x22)
    # Optional header magic PE32+
    struct.pack_into("<H", buf, 0x98, 0x20B)

    def _write_sec(idx: int, name: bytes, vaddr: int, vsize: int, raddr: int, rsize: int, chars: int) -> None:
        off = 0x188 + idx * 40
        buf[off:off + len(name)] = name
        struct.pack_into("<IIII", buf, off + 8, vsize, vaddr, rsize, raddr)
        struct.pack_into("<I", buf, off + 36, chars)

    data_chars = 0xC0000040 if writable_data else 0x40000040
    _write_sec(0, b".text", 0x1000, 0x1000, 0x1000, 0x1000, 0x60000020)
    _write_sec(1, b".data", 0x2000, 0x1000, 0x2000, 0x1000, data_chars)
    _write_sec(2, b"il2cpp", 0x3000, 0x1000, 0x3000, 0x1000, 0x60000020)

    # .data[0x120] (RVA 0x2120) = targetFrameRate 全局 int32
    struct.pack_into("<i", buf, 0x2120, target_var_init)

    # .text[0x100] (RVA 0x1100) = 诱饵函数（push rbp ...）
    buf[0x1100:0x1108] = bytes.fromhex("55 41 57 41 56 41 55 41")
    # .text[0x200] (RVA 0x1200) = 合法 setter: mov [rip+disp32], ecx; ret
    setter_rva = 0x1200
    target_rva = 0x2120
    disp_var = target_rva - (setter_rva + 6)
    buf[setter_rva:setter_rva + 7] = b"\x89\x0D" + struct.pack("<i", disp_var) + b"\xC3"

    # il2cpp[0x100] (RVA 0x3100) = 诱饵 thunk -> RVA 0x1100
    buf[0x3100] = 0xE9
    struct.pack_into("<i", buf, 0x3101, 0x1100 - (0x3100 + 5))
    # il2cpp[0x120] (RVA 0x3120) = 合法 thunk -> RVA 0x1200
    buf[0x3120] = 0xE9
    struct.pack_into("<i", buf, 0x3121, 0x1200 - (0x3120 + 5))

    # il2cpp[0x200] (RVA 0x3200): mov ecx, 60; call 0x3100 (诱饵)
    buf[0x3200:0x3206] = b"\xB9\x3C\x00\x00\x00\xE8"
    struct.pack_into("<i", buf, 0x3206, 0x3100 - (0x3205 + 5))
    # il2cpp[0x300] (RVA 0x3300): mov ecx, 60; call 0x3120 (合法)
    buf[0x3300:0x3306] = b"\xB9\x3C\x00\x00\x00\xE8"
    struct.pack_into("<i", buf, 0x3306, 0x3120 - (0x3305 + 5))
    return bytes(buf)


def test_external_pe_scanner_and_guards() -> None:
    tmp = _make_temp_dir()
    try:
        good_exe = tmp / "good.exe"
        good_exe.write_bytes(_build_synthetic_pe(target_var_init=-1, writable_data=True))
        rva = gfu.find_target_fps_rva(good_exe, use_cache=False)
        _assert(rva == 0x2120, f"合成 PE 解析 RVA 错误: {rva}")

        ro_exe = tmp / "readonly.exe"
        ro_exe.write_bytes(_build_synthetic_pe(target_var_init=-1, writable_data=False))
        rva_ro = gfu.find_target_fps_rva(ro_exe, use_cache=False)
        _assert(rva_ro is None, f"只读 .data 节不应通过校验: {rva_ro}")

        # 外部模式无需 DLL 即可校验入口参数
        pid, ok, msg = gu.launch_genshin_with_unlocker(
            good_exe,
            cfg={"enabled": True, "mode": "external", "fps_unlock": False},
        )
        _assert(pid is None and ok is False and "未勾选" in msg, f"未勾选解帧未拦截: {msg}")
    finally:
        for p in sorted(tmp.rglob("*"), reverse=True):
            try:
                if p.is_file():
                    p.unlink()
                else:
                    p.rmdir()
            except OSError:
                pass
        try:
            tmp.rmdir()
        except OSError:
            pass


def test_external_win32_ctypes_pointer_safety() -> None:
    if sys.platform != "win32":
        return
    import ctypes

    k32, user32 = gfu._load_win32_apis()
    _assert(k32.LoadLibraryW.restype is ctypes.c_void_p, "LoadLibraryW restype 须为 c_void_p")
    _assert(k32.GetProcAddress.restype is ctypes.c_void_p, "GetProcAddress restype 须为 c_void_p")
    _assert(user32.SetWindowsHookExW.restype is ctypes.c_void_p, "SetWindowsHookExW restype 须为 c_void_p")
    _assert(user32.UnhookWindowsHookEx.argtypes[0] is ctypes.c_void_p, "UnhookWindowsHookEx 参数须为 c_void_p")

    # IPC 结构体 48 字节往返校验（与 fps_stub.cpp static_assert 一致）
    _assert(gfu.IPC_STRUCT_SIZE == 48, f"IPC_STRUCT_SIZE 应为 48，实际 {gfu.IPC_STRUCT_SIZE}")
    raw = gfu.pack_ipc(
        status=gfu.STATUS_READY,
        error_code=0,
        target_fps=144,
        power_save=True,
        stop_flag=False,
        heartbeat=7,
        applied_fps=144,
        game_pid=4321,
        fps_var_addr=0x7FF600001234,
        fps_var_rva=0x5428C9C,
    )
    unpacked = gfu.unpack_ipc(raw)
    _assert(unpacked["status"] == gfu.STATUS_READY, unpacked)
    _assert(unpacked["target_fps"] == 144 and unpacked["power_save"] == 1, unpacked)
    _assert(unpacked["heartbeat"] == 7 and unpacked["game_pid"] == 4321, unpacked)
    _assert(unpacked["fps_var_rva"] == 0x5428C9C, unpacked)
    _assert(unpacked["fps_var_addr"] == 0x7FF600001234, unpacked)

    # 若已编译 GameAutoFpsStub.dll，核验其导出 WndProc 且宿主 LoadLibraryW 不崩溃
    stub = gfu.resolve_stub_dll_path()
    if stub is not None:
        h = k32.LoadLibraryW(str(stub.resolve()))
        _assert(bool(h), f"LoadLibraryW 失败: {ctypes.get_last_error()}")
        try:
            wp = k32.GetProcAddress(h, b"WndProc")
            _assert(bool(wp), "GameAutoFpsStub.dll 缺少导出函数 WndProc")
        finally:
            k32.FreeLibrary(h)
    else:
        print("  SKIP 未找到 GameAutoFpsStub.dll（可运行 tools/genshin_fps_stub/build.bat 编译）")


def test_live_yuanshen_rva_scan_optional() -> None:
    """本机若登记了 YuanShen.exe，做一次只读磁盘 RVA 解析核对；未登记则 SKIP。"""
    exe_path = ""
    try:
        app_cfg = cfg_manager.get_app("GenshinImpact") or {}
        exe_path = str(
            (app_cfg.get("game") or {}).get("exe_path")
            or (app_cfg.get("_discovery") or {}).get("game_exe_path")
            or ""
        ).strip()
    except Exception:
        exe_path = ""
    exe_path = os.environ.get("GAMEAUTO_YUANSHEN_EXE", exe_path)
    if not exe_path or not os.path.isfile(exe_path):
        print("  SKIP 未找到本机 YuanShen.exe（跳过实机只读特征扫描）")
        return
    rva = gfu.find_target_fps_rva(exe_path, use_cache=False)
    _assert(rva is not None and rva > 0, "本机 YuanShen.exe 未能解析 targetFrameRate RVA")
    print(f"  INFO 本机 YuanShen.exe targetFrameRate RVA = 0x{rva:x}")


def test_island_lite_offline_contract_and_dll() -> None:
    """核验自研离线内联 DLL（island_lite）无联网鉴权、导出正常且缺失时优雅拦截。"""
    src_path = PROJECT_ROOT / "tools" / "genshin_island_lite" / "island_lite.cpp"
    _assert(src_path.is_file(), f"缺少源码: {src_path}")
    src = src_path.read_text(encoding="utf-8")
    # 剥离注释后检查不含任何联网/鉴权/强退调用
    import re
    code_only = re.sub(r"//.*", "", src)
    for banned in ("wininet", "InternetOpen", "fufu.skin", "Unlock.json", "dialog.json", "uids.json", "TerminateProcess", "heartbeat.log"):
        _assert(banned not in code_only, f"island_lite.cpp 不得包含联网/鉴权逻辑: {banned}")
    _assert("hk_OpenTeam" in code_only and "LoadingDuration" in code_only, "缺少去队伍加载条实现")
    _assert("hk_GetFrameCount" in code_only and "hk_ChangeFOV" in code_only, "缺少解帧/防弹窗钩子")

    # 缺失 DLL 时应优雅拦截返回明确错误
    with mock.patch.object(gu, "ISLAND_LITE_DLL_PATH", PROJECT_ROOT / ".temp" / "missing_island_lite.dll"):
        pid, ok, msg = gu.launch_genshin_with_unlocker(
            PROJECT_ROOT / "YuanShen.exe",
            cfg={"enabled": True, "mode": "island_lite"},
        )
        _assert(pid is None and ok is False and "GameAutoIslandLite.dll" in msg, f"缺失拦截异常: {msg}")

    if sys.platform != "win32":
        return
    import ctypes
    dll = gu.resolve_island_lite_dll_path()
    if dll is None:
        print("  SKIP 未找到 GameAutoIslandLite.dll（可运行 tools/genshin_island_lite/build.bat 编译）")
        return
    k32 = gu._load_kernel32()
    k32.LoadLibraryW.argtypes = [ctypes.c_wchar_p]
    k32.LoadLibraryW.restype = ctypes.c_void_p
    k32.FreeLibrary.argtypes = [ctypes.c_void_p]
    k32.FreeLibrary.restype = ctypes.c_int
    h = k32.LoadLibraryW(str(dll.resolve()))
    _assert(bool(h), f"LoadLibraryW GameAutoIslandLite.dll 失败: {ctypes.get_last_error()}")
    try:
        fn_addr = k32.GetProcAddress(h, b"GameAutoIslandLiteVersion")
        _assert(bool(fn_addr), "GameAutoIslandLite.dll 缺少导出 GameAutoIslandLiteVersion")
        ver_fn = ctypes.CFUNCTYPE(ctypes.c_char_p)(fn_addr)
        _assert(ver_fn() == b"1.0.0-offline", f"版本标识异常: {ver_fn()}")
    finally:
        k32.FreeLibrary(h)


def test_maybe_prelaunch_stops_fast() -> None:
    """等待窗口期间收到 stop_check=True 时走 _sleep 秒级返回 False，不裸睡。"""
    import logging
    import time
    import types

    tmp = _make_temp_dir()
    try:
        fake_exe = tmp / "YuanShen.exe"
        fake_exe.write_bytes(b"MZ")
        ctrl = types.SimpleNamespace(
            logger=logging.getLogger("test-genshin-unlocker"),
            _find_visible_window_by_pid=lambda pid: None,
        )
        calls = {"n": 0}

        def _flip_stop() -> bool:
            calls["n"] += 1
            return calls["n"] > 1

        from game_auto.runtime import process_supervisor as ps

        with mock.patch.object(gu, "_get_effective_config", return_value=gu.normalize_config({"enabled": True})), \
                mock.patch.object(ps.ProcessSupervisor, "find_process_snapshot", return_value=None), \
                mock.patch.object(gu, "launch_genshin_with_unlocker", return_value=(4321, True, "ok")):
            t0 = time.time()
            ok = gu.maybe_prelaunch_for_bettergi(
                ctrl,
                "GenshinImpact",
                {"game": {"exe_path": str(fake_exe)}},
                "原神",
                stop_check=_flip_stop,
            )
            elapsed = time.time() - t0
        _assert(ok is False, f"收到停止应返回 False，实际 {ok}")
        _assert(elapsed < 0.8, f"等待期间应秒级响应停止，实际耗时 {elapsed:.2f}s")
    finally:
        for p in sorted(tmp.rglob("*"), reverse=True):
            try:
                if p.is_file():
                    p.unlink()
                else:
                    p.rmdir()
            except OSError:
                pass
        try:
            tmp.rmdir()
        except OSError:
            pass


def test_inject_remote_mem_lifetime_on_timeout() -> None:
    """等待超时/异常时不释放 remote_mem（防目标进程 UAF）；未建线程或正常结束才释放。"""
    if sys.platform != "win32":
        return
    import ctypes
    import types

    def _make_fake_k32(*, create_handle=777, wait_rc=0, wait_exc=None, exit_code=0x1000):
        calls = {"free": [], "close": []}

        def _get_exit_code(_th, out_ptr):
            out_ptr._obj.value = exit_code
            return True

        def _wait(_th, _timeout):
            if wait_exc is not None:
                raise wait_exc
            return wait_rc

        k32 = types.SimpleNamespace(
            VirtualAllocEx=lambda *_a: 0x200000,
            WriteProcessMemory=lambda *_a: True,
            GetModuleHandleW=lambda _name: 0x100000,
            GetProcAddress=lambda _mod, _sym: 0x100100,
            CreateRemoteThread=lambda *_a: create_handle,
            WaitForSingleObject=_wait,
            GetExitCodeThread=_get_exit_code,
            CloseHandle=lambda h: calls["close"].append(h) or True,
            VirtualFreeEx=lambda h, addr, sz, ft: calls["free"].append((h, addr, sz, ft)) or True,
        )
        return k32, calls

    dll = Path("X:/fake/plugin.dll")
    # 1) 等待超时（WAIT_TIMEOUT = 0x102）：不得释放 remote_mem
    k32_to, calls_to = _make_fake_k32(wait_rc=0x102)
    ok_to, msg_to = gu.inject_dll_into_process(k32_to, 123, dll)
    _assert(ok_to is False and "超时" in msg_to, f"超时应失败: {ok_to}, {msg_to}")
    _assert(calls_to["close"] == [777], f"超时仍须关闭线程句柄: {calls_to}")
    _assert(calls_to["free"] == [], f"超时禁止释放 remote_mem (UAF 风险): {calls_to}")

    # 2) 等待抛异常：同样不得释放 remote_mem
    k32_ex, calls_ex = _make_fake_k32(wait_exc=RuntimeError("wait boom"))
    raised = False
    try:
        gu.inject_dll_into_process(k32_ex, 123, dll)
    except RuntimeError:
        raised = True
    _assert(raised and calls_ex["close"] == [777] and calls_ex["free"] == [],
            f"等待异常不应释放 remote_mem: {raised}, {calls_ex}")

    # 3) 线程正常完成：应关闭句柄并释放 remote_mem
    k32_ok, calls_ok = _make_fake_k32(wait_rc=0, exit_code=0x5555)
    ok_done, _msg_done = gu.inject_dll_into_process(k32_ok, 123, dll)
    _assert(ok_done is True and calls_ok["close"] == [777] and len(calls_ok["free"]) == 1,
            f"正常完成后应释放 remote_mem: {ok_done}, {calls_ok}")

    # 4) CreateRemoteThread 失败：线程未启动，应释放 remote_mem
    k32_cf, calls_cf = _make_fake_k32(create_handle=0)
    with mock.patch.object(ctypes, "get_last_error", return_value=5):
        ok_cf, _msg_cf = gu.inject_dll_into_process(k32_cf, 123, dll)
    _assert(ok_cf is False and calls_cf["close"] == [] and len(calls_cf["free"]) == 1,
            f"未创建线程时应释放 remote_mem: {ok_cf}, {calls_cf}")


def main() -> int:
    tests = [
        test_defaults_and_normalize,
        test_ini_sync_preserves_other_sections_and_inserts_before_dev,
        test_resolve_dll_and_should_use,
        test_win32_ctypes_pointer_safety,
        test_inject_remote_mem_lifetime_on_timeout,
        test_external_pe_scanner_and_guards,
        test_external_win32_ctypes_pointer_safety,
        test_island_lite_offline_contract_and_dll,
        test_maybe_prelaunch_stops_fast,
        test_live_yuanshen_rva_scan_optional,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"ALL PASS ({len(tests)}/{len(tests)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
