"""路径自动发现与缓存（"配置自动填空"器）。

解决的核心问题：项目要启动多款游戏与第三方自动化脚本（BetterGI/ok-ww/ok-ef/
whimbox/March7th…），每个都有启动器路径、游戏进程名、日志目录要配——本模块在
任务启动前（prepare_app_for_runtime，由 automation_controller 调用）自动
找出、验证、缓存这些路径，游戏搬家/更新导致路径失效时自愈。

**四层解析瀑布**（_discover_launcher_path，按可靠性递减）：
  1. 配置里已有且文件存在的路径 → 直接用；
  2. `_discovery` 缓存（app_config.json 每个应用下的隐藏键）命中 → 用缓存；
  3. 目标进程正在运行 → 从运行进程抓真实 exe 路径（最准，比扫盘优先）；
  4. 全盘文件搜索（_search_file_by_names）：候选名 × 搜索根（_search_roots），
     限深 FILE_SEARCH_DEPTH 层、跳过 .git/.venv/node_modules。

**进程快照回写**：任务实际跑起来后 remember_process_snapshot 把真实进程名与
exe 路径写回缓存，越用越准。**包装器识别**：第三方脚本常用 bat/python 外壳
拉起真身，WRAPPER_PROCESS_NAMES 列出必须忽略的外壳名——否则 python.exe
会被缓存成"脚本进程"，后续进程匹配/清理全部错位（日志里的
"脚本入口进程为包装器"警告即来源于此）。

**缓存位置与回读**：全部结果存 app_config.json 各应用配置的 `_discovery` 键
（对 UI 不可见的下划线开头键），apply_runtime_discovery 在配置加载时把缓存
回填到正式字段（launcher/game.process_name/log_dir 等）。

**安全边界**：全盘搜索只读（os.walk，不打开文件内容）；写回的路径会被
当作可执行文件启动——因此不要导入来路不明的 app_config.json 覆盖这些字段。
"""

from __future__ import annotations

import copy
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Iterable, List, Optional, Tuple

from . import manager as cm
from .paths import BASE_DIR, is_production_config_path, is_test_process

if TYPE_CHECKING:
    from ..services.process_supervisor import ProcessSnapshot


DISCOVERY_KEY = "_discovery"
# 日志监控器配置键：_ensure_monitor_log_dirs 只为这些键自动找 log_dir
#
# starrail_daily_log_monitor（崩铁三月七）2026-12-22 纳入：三月七 12-19 升级到
# v2026.12.16 后把设置/记录搬进 userdata/，日志目录从 <根>/logs 迁到
# <根>/userdata/logs，旧路径整个消失。此前该键不在本表里 → 发现层从不修它的
# log_dir → app_config 里一直存着失效路径 → 崩铁日报解析器找不到当天日志 →
# 监控判「游戏退出但脚本没交作业」，实际当天日常全部跑完（12-22 误判）。
MONITOR_CONFIG_KEYS = (
    "bettergi_log_monitor",
    "ok_script_log_monitor",
    "ok_ww_log_monitor",
    "whimbox_log_monitor",
    "starrail_daily_log_monitor",
)
# 已知"外壳"进程：第三方脚本用它们拉起真身（bat→cmd、py→python），
# 缓存进程名/路径时必须跳过，否则真进程定位与清理全部错位
WRAPPER_PROCESS_NAMES = {
    "cmd.exe",
    "conhost.exe",
    "explorer.exe",
    "powershell.exe",
    "pwsh.exe",
    "python.exe",
    "pythonw.exe",
}
LOG_DIR_NAMES = ("log", "logs")
FILE_SEARCH_DEPTH = 4   # 全盘找 exe 的最大深度（相对搜索根）

# 未命中负缓存：候选名集合 -> 最近一次全盘扫空的 monotonic 时间。
# TTL 内重复未命中直接返回空串，不再每次任务启动都重扫四盘（审计 P2）。
_SEARCH_MISS_CACHE: dict = {}
_SEARCH_MISS_TTL_SEC = 600.0
DIR_SEARCH_DEPTH = 3    # 找日志目录的最大深度（相对基准目录）


def _as_str(value: object) -> str:
    return str(value or "").strip()


def _existing_file(path_value: object) -> str:
    """路径存在且是文件则原样返回，否则空串（空/失效路径统一归零）。"""
    path_str = _as_str(path_value)
    if not path_str:
        return ""
    path = Path(path_str)
    return str(path) if path.is_file() else ""


def _existing_dir(path_value: object) -> str:
    """路径存在且是目录则原样返回，否则空串。"""
    path_str = _as_str(path_value)
    if not path_str:
        return ""
    path = Path(path_str)
    return str(path) if path.is_dir() else ""


def _is_wrapper_process_name(name_value: object) -> bool:
    return _as_str(name_value).lower() in WRAPPER_PROCESS_NAMES


def _is_wrapper_process_path(path_value: object) -> bool:
    """路径的文件名部分是否属于已知外壳进程。"""
    path_str = _as_str(path_value)
    if not path_str:
        return False
    return Path(path_str).name.lower() in WRAPPER_PROCESS_NAMES


def _sanitize_process_cache(cache: Dict, *, include_game: bool = True):
    """从一份 _discovery 缓存里剔除外壳进程的 script/game 名与路径（缓存自净）。"""
    if _is_wrapper_process_name(cache.get("script_process_name")):
        cache.pop("script_process_name", None)
    if _is_wrapper_process_path(cache.get("script_exe_path")):
        cache.pop("script_exe_path", None)

    if not include_game:
        return

    if _is_wrapper_process_name(cache.get("game_process_name")):
        cache.pop("game_process_name", None)
    if _is_wrapper_process_path(cache.get("game_exe_path")):
        cache.pop("game_exe_path", None)


def _sanitize_runtime_process_overrides(app_cfg: Dict):
    """应用正式字段（script_process_name/game.process_name/exe_path）中的外壳覆盖同样剔除。

    用户手填了 python.exe 之类的值时，这里会在配置加载阶段静默清掉并依赖缓存重建。
    """
    if _is_wrapper_process_name(app_cfg.get("script_process_name")):
        app_cfg.pop("script_process_name", None)

    game_cfg = app_cfg.get("game")
    if isinstance(game_cfg, dict):
        if _is_wrapper_process_name(game_cfg.get("process_name")):
            game_cfg.pop("process_name", None)
        if _is_wrapper_process_path(game_cfg.get("exe_path")):
            game_cfg.pop("exe_path", None)

    discovery = _target_discovery_cache(app_cfg, None, create=False)
    if discovery:
        _sanitize_process_cache(discovery)

        option_map = discovery.get("launcher_options")
        if isinstance(option_map, dict):
            for option_cache in option_map.values():
                if isinstance(option_cache, dict):
                    _sanitize_process_cache(option_cache, include_game=False)


def _set_if_changed(parent: Dict, key: str, value: object) -> bool:
    """赋值并返回是否真的发生变化（无变化不触发配置落盘）。"""
    if parent.get(key) == value:
        return False
    parent[key] = value
    return True


def _log(logger, level: str, message: str):
    """logger 可能为 None（调用方未传），按级别字符串安全转发。"""
    if logger is None:
        return
    log_func = getattr(logger, level, None)
    if callable(log_func):
        log_func(message)


def _version_dir_key(name: str) -> Tuple[int, ...]:
    """把「1.1.1.7」这类版本目录名转成可比较的整数元组；非版本目录返回空元组。"""
    parts = _as_str(name).split(".")
    if len(parts) < 2:
        return ()
    numbers: List[int] = []
    for part in parts:
        if not part.isdigit():
            return ()
        numbers.append(int(part))
    return tuple(numbers)


def _resolve_version_dir_launcher(launcher_path: str) -> str:
    """启动器在版本目录里时（如 `<安装根>/1.1.1.7/`），自动迁移到最新的同级版本目录。

    2026-12-03 事故背景：白荆回廊启动器装在 `<安装根>/1.1.1.7/Seed_OB_Prod.exe`，
    目录名就是客户端版本号，维护更新后会出现 `1.1.1.8` 之类的新目录，旧路径
    要么失效、要么拉起过期客户端（还得再更新一遍）。这里按「同级兄弟目录里
    版本号最大且含同名 exe 的那个」自愈；找不到就原样返回，绝不返回空路径
    把已有配置搞坏。

    只在父目录里找兄弟目录，不做全盘扫描——版本目录必然与旧目录同级。
    """
    path_str = _as_str(launcher_path)
    if not path_str:
        return ""

    launcher = Path(path_str)
    exe_name = launcher.name
    version_dir = launcher.parent
    if not exe_name or not _version_dir_key(version_dir.name):
        # 不在版本目录里，不需要迁移
        return path_str

    install_root = version_dir.parent
    candidates: List[Tuple[Tuple[int, ...], Path]] = []
    try:
        for sibling in install_root.iterdir():
            if not sibling.is_dir():
                continue
            key = _version_dir_key(sibling.name)
            if key and (sibling / exe_name).is_file():
                candidates.append((key, sibling))
    except OSError:
        return path_str

    if not candidates:
        return path_str

    candidates.sort(key=lambda item: item[0], reverse=True)
    newest_path = candidates[0][1] / exe_name
    return str(newest_path) if str(newest_path) != path_str else path_str


def _search_roots(hints: Iterable[object]) -> List[Path]:
    """构建全盘搜索根（去重、必须真实存在）。

    覆盖范围是刻意选的：项目自身及上级 → 系统程序目录 → 用户目录
    （桌面/下载/文档是游戏压缩包最常落的地方）→ 四个盘根 → 最后是调用方
    提示路径（已配置/已缓存的路径及其盘符，优先级最高放末尾但命中最快）。
    """
    roots: List[Path] = []
    seen: set[str] = set()

    def add(path_value: object):
        path_str = _as_str(path_value)
        if not path_str:
            return
        path = Path(path_str)
        candidates = [path]
        if path.suffix:
            candidates.append(path.parent)
        if path.anchor:
            candidates.append(Path(path.anchor))
        for candidate in candidates:
            key = str(candidate).lower()
            if key in seen or not candidate.exists():
                continue
            seen.add(key)
            roots.append(candidate)

    add(BASE_DIR)
    add(BASE_DIR.parent)
    for env_name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "USERPROFILE"):
        add(os.environ.get(env_name, ""))
    home = Path.home()
    add(home)
    add(home / "Desktop")
    add(home / "Downloads")
    add(home / "Documents")
    for drive in ("C:\\", "D:\\", "E:\\", "F:\\"):
        add(drive)
    for hint in hints:
        add(hint)
    return roots


def _search_file_by_names(file_names: Iterable[str], hints: Iterable[object]) -> str:
    """按候选文件名全盘搜索，返回第一个命中的完整路径（无则空串）。

    只匹配文件名（大小写不敏感），不读内容；os.walk 限深 FILE_SEARCH_DEPTH，
    跳过隐藏目录与 .git/.venv/node_modules。搜索根顺序即命中优先级。

    未命中负缓存（2026-11-09 审计 P2）：脚本被卸载/路径失效时第 1-3 层瀑布
    全 miss，此前每次任务启动前都同步重扫四个盘根（HDD 数十秒到分钟）。
    未命中结果按"候选名集合"缓存 `_SEARCH_MISS_TTL_SEC`，期内直接返回空串；
    用户手动改路径走的是第 1-2 层显式配置，不受缓存影响，装回脚本后 TTL
    到期自动恢复发现能力。
    """
    targets = {name.lower() for name in file_names if _as_str(name)}
    if not targets:
        return ""

    cache_key = ",".join(sorted(targets))
    now = time.monotonic()
    cached_ts = _SEARCH_MISS_CACHE.get(cache_key)
    if cached_ts is not None and now - cached_ts < _SEARCH_MISS_TTL_SEC:
        return ""
    _SEARCH_MISS_CACHE.pop(cache_key, None)

    ignored_dirs = {".git", ".venv", "node_modules"}
    for root in _search_roots(hints):
        if root.is_file() and root.name.lower() in targets:
            return str(root)

        try:
            for current_root, dirnames, filenames in os.walk(root, topdown=True):
                current_path = Path(current_root)
                depth = max(0, len(current_path.parts) - len(root.parts))
                if depth >= FILE_SEARCH_DEPTH:
                    dirnames[:] = []
                else:
                    dirnames[:] = [
                        name for name in dirnames if not name.startswith(".") and name.lower() not in ignored_dirs
                    ]
                for filename in filenames:
                    if filename.lower() in targets:
                        return str(current_path / filename)
        except OSError:
            continue
    _SEARCH_MISS_CACHE[cache_key] = now
    return ""


def _resolve_launcher_option(app_cfg: Dict, script_choice: Optional[str]) -> Optional[Dict]:
    """按名字选 launcher_options 中的一项；未指定名字时退回第一项，无选项返回 None。"""
    options = app_cfg.get("launcher_options") or []
    if not isinstance(options, list) or not options:
        return None

    chosen_name = _as_str(script_choice)
    if chosen_name:
        for option in options:
            if isinstance(option, dict) and _as_str(option.get("name")) == chosen_name:
                return option

    for option in options:
        if isinstance(option, dict):
            return option
    return None


def _target_discovery_cache(app_cfg: Dict, option_name: Optional[str], *, create: bool = False) -> Dict:
    """定位/创建 _discovery 缓存字典；option_name 非空时按启动器选项分桶（多脚本互不污染）。"""
    discovery = app_cfg.get(DISCOVERY_KEY)
    if not isinstance(discovery, dict):
        if not create:
            return {}
        discovery = {}
        app_cfg[DISCOVERY_KEY] = discovery

    if option_name:
        option_map = discovery.get("launcher_options")
        if not isinstance(option_map, dict):
            if not create:
                return {}
            option_map = {}
            discovery["launcher_options"] = option_map
        cache = option_map.get(option_name)
        if isinstance(cache, dict):
            return cache
        if not create:
            return {}
        cache = {}
        option_map[option_name] = cache
        return cache

    return discovery


def _monitor_cache(app_cfg: Dict, monitor_key: str, *, create: bool = False) -> Dict:
    """定位/创建 _discovery.monitors 下某个监控器的缓存子字典。"""
    discovery = _target_discovery_cache(app_cfg, None, create=create)
    if not discovery and not create:
        return {}
    monitors = discovery.get("monitors")
    if not isinstance(monitors, dict):
        if not create:
            return {}
        monitors = {}
        discovery["monitors"] = monitors
    cache = monitors.get(monitor_key)
    if isinstance(cache, dict):
        return cache
    if not create:
        return {}
    cache = {}
    monitors[monitor_key] = cache
    return cache


def _candidate_launcher_names(app_cfg: Dict, target_cfg: Dict, target_cache: Dict) -> List[str]:
    """汇总启动器的候选文件名：配置路径文件名、缓存、脚本名加 .exe/.bat/.cmd 扩展。"""
    names: List[str] = []

    def add(name_value: object):
        name = _as_str(name_value)
        if name and name not in names:
            names.append(name)

    for value in (
        target_cfg.get("launcher"),
        target_cache.get("launcher"),
        target_cfg.get("script_process_name"),
        target_cache.get("script_process_name"),
        target_cache.get("script_exe_path"),
    ):
        string_value = _as_str(value)
        if string_value:
            add(Path(string_value).name)

    for base in (_as_str(app_cfg.get("script_name")), _as_str(target_cfg.get("display_name"))):
        if not base:
            continue
        if Path(base).suffix:
            add(Path(base).name)
            continue
        for ext in (".exe", ".bat", ".cmd"):
            add(f"{base}{ext}")
    return names


def _search_running_launcher(target_cfg: Dict, target_cache: Dict) -> Optional[ProcessSnapshot]:
    """瀑布第 3 层：目标进程正在运行时直接抓其 exe 路径（比扫盘准）。"""
    candidate_names: List[str] = []
    for value in (
        target_cfg.get("script_process_name"),
        target_cache.get("script_process_name"),
        target_cfg.get("launcher"),
        target_cache.get("script_exe_path"),
    ):
        name = Path(_as_str(value)).name
        if name and name.lower() not in WRAPPER_PROCESS_NAMES and name not in candidate_names:
            candidate_names.append(name)

    from ..services.process_supervisor import ProcessSupervisor

    for name in candidate_names:
        snapshot = ProcessSupervisor.find_process_snapshot(name, exact_name=True)
        if snapshot is not None and _existing_file(snapshot.exe_path):
            return snapshot
    return None


def _remember_launcher(target_cfg: Dict, target_cache: Dict, launcher_path: str) -> bool:
    """把发现的启动器路径回写正式配置与缓存，返回是否有变更。"""
    changed = False
    if launcher_path:
        target_cfg["launcher"] = launcher_path
        changed |= _set_if_changed(target_cache, "launcher", launcher_path)
    return changed


def _discover_launcher_path(app_key: str, app_cfg: Dict, target_cfg: Dict, option_name: Optional[str], logger) -> Tuple[str, bool]:
    """解析启动器路径——四层瀑布（见模块 docstring），返回 (路径, 是否有变更)。

    target_cfg 是"本次要启动的目标"：选择了 launcher_option（如崩铁的
    March7th/StarRailOneDragon 双脚本）时是选项自身的配置，否则是应用配置。
    缓存键随 option_name 分桶，两个脚本的发现结果互不污染。
    """
    target_cache = _target_discovery_cache(app_cfg, option_name, create=True)
    changed = False

    # 第 1 层：配置路径已是有效文件（权威来源，用户手填或上次回写）
    current_launcher = _existing_file(target_cfg.get("launcher"))
    if current_launcher:
        # 启动器在版本目录里时，优先迁移到最新的同级版本目录：
        # 游戏维护更新会换目录名（1.1.1.7 → 1.1.1.8），旧目录里的启动器
        # 要么已被清掉、要么拉起的是过期客户端（2026-12-03 白荆维护日）。
        moved_launcher = _resolve_version_dir_launcher(current_launcher)
        if moved_launcher and moved_launcher != current_launcher and _existing_file(moved_launcher):
            _log(
                logger,
                "info",
                f"[路径发现] {app_key} 启动器已随版本目录迁移: {current_launcher} -> {moved_launcher}",
            )
            current_launcher = moved_launcher
            changed |= _remember_launcher(target_cfg, target_cache, current_launcher)
        changed |= _remember_launcher(target_cfg, target_cache, current_launcher)
        script_process_name = _as_str(target_cfg.get("script_process_name"))
        if script_process_name:
            changed |= _set_if_changed(target_cache, "script_process_name", script_process_name)
        return current_launcher, changed

    cached_launcher = _existing_file(target_cache.get("launcher"))
    if cached_launcher:
        moved_cached = _resolve_version_dir_launcher(cached_launcher)
        if moved_cached and moved_cached != cached_launcher and _existing_file(moved_cached):
            _log(
                logger,
                "info",
                f"[路径发现] {app_key} 启动器缓存已随版本目录迁移: {cached_launcher} -> {moved_cached}",
            )
            cached_launcher = moved_cached
            changed |= _remember_launcher(target_cfg, target_cache, cached_launcher)
        target_cfg["launcher"] = cached_launcher
        _log(logger, "info", f"[路径发现] {app_key} 启动器命中缓存: {cached_launcher}")
        return cached_launcher, changed

    # 第 1 层补充：配置路径已失效，但它原本在版本目录里 → 先在同级找新版本目录。
    # 游戏维护更新删掉旧目录时，Step 1 的 `_existing_file` 直接归零；此时若
    # 直接跳到全盘搜索，既慢又可能命中别的副本（2026-12-03 白荆维护日）。
    for stale in (target_cfg.get("launcher"), target_cache.get("launcher")):
        migrated = _resolve_version_dir_launcher(_as_str(stale))
        if migrated and migrated != _as_str(stale) and _existing_file(migrated):
            _log(
                logger,
                "info",
                f"[路径发现] {app_key} 旧版本目录已失效，迁移到同级新版本: {migrated}",
            )
            changed |= _remember_launcher(target_cfg, target_cache, migrated)
            return migrated, changed

    cached_script_exe = _existing_file(target_cache.get("script_exe_path"))
    if cached_script_exe and Path(cached_script_exe).name.lower() not in WRAPPER_PROCESS_NAMES:
        target_cfg["launcher"] = cached_script_exe
        changed |= _set_if_changed(target_cache, "launcher", cached_script_exe)
        _log(logger, "info", f"[路径发现] {app_key} 启动器改用缓存脚本路径: {cached_script_exe}")
        return cached_script_exe, changed

    running_snapshot = _search_running_launcher(target_cfg, target_cache)
    if running_snapshot is not None:
        changed |= _set_if_changed(target_cache, "script_process_name", running_snapshot.name)
        changed |= _set_if_changed(target_cache, "script_exe_path", running_snapshot.exe_path)
        if Path(running_snapshot.exe_path).name.lower() not in WRAPPER_PROCESS_NAMES:
            changed |= _set_if_changed(target_cache, "launcher", running_snapshot.exe_path)
            target_cfg["launcher"] = running_snapshot.exe_path
            if running_snapshot.name:
                target_cfg["script_process_name"] = running_snapshot.name
            _log(logger, "info", f"[路径发现] {app_key} 启动器命中运行中进程: {running_snapshot.exe_path}")
            return running_snapshot.exe_path, changed

    candidate_names = _candidate_launcher_names(app_cfg, target_cfg, target_cache)
    hint_paths = [
        target_cfg.get("launcher"),
        target_cache.get("launcher"),
        target_cache.get("script_exe_path"),
        app_cfg.get("launcher"),
    ]
    discovered = _search_file_by_names(candidate_names, hint_paths)
    if discovered:
        changed |= _remember_launcher(target_cfg, target_cache, discovered)
        _log(logger, "info", f"[路径发现] {app_key} 启动器自动识别成功: {discovered}")
        return discovered, changed

    _log(logger, "warning", f"[路径发现] {app_key} 启动器未识别到可用路径，候选名: {', '.join(candidate_names) or '无'}")
    return "", changed


def _monitor_base_directories(path_values: Iterable[object]) -> List[Path]:
    """从已知路径推导日志搜索基准：路径自身（或父目录）+ 父 + 祖父，去重。"""
    bases: List[Path] = []
    seen: set[str] = set()

    def add(path_value: object):
        path_str = _as_str(path_value)
        if not path_str:
            return
        path = Path(path_str)
        directory = path if path.is_dir() else path.parent
        if not directory.exists():
            return
        candidates = [directory]
        if directory.parent.exists():
            candidates.append(directory.parent)
        if directory.parent.exists() and directory.parent.parent.exists():
            candidates.append(directory.parent.parent)

        for candidate in candidates:
            key = str(candidate).lower()
            if key in seen:
                continue
            seen.add(key)
            bases.append(candidate)

    for value in path_values:
        add(value)
    return bases


def _discover_log_dir_near_paths(file_pattern: str, path_values: Iterable[object]) -> str:
    """在启动器/脚本路径附近找日志目录（log/ 或 logs/，限深 DIR_SEARCH_DEPTH）。

    判定标准：目录里能 glob 到 file_pattern 的才算命中；有兜底 fallback
    （目录存在但还没产出日志时先用着，等日志出现监控器自然开始读）。
    """
    fallback = ""
    ignored_dirs = {".git", ".venv", "node_modules"}

    for base_dir in _monitor_base_directories(path_values):
        for name in LOG_DIR_NAMES:
            candidate = base_dir / name
            if candidate.is_dir():
                try:
                    if any(candidate.glob(file_pattern)):
                        return str(candidate)
                except OSError:
                    # 无权限/目录损坏时跳过该候选，继续搜索下一个
                    pass
                if not fallback:
                    fallback = str(candidate)

        try:
            for current_root, dirnames, _ in os.walk(base_dir, topdown=True):
                current_path = Path(current_root)
                depth = max(0, len(current_path.parts) - len(base_dir.parts))
                if depth >= DIR_SEARCH_DEPTH:
                    dirnames[:] = []
                else:
                    dirnames[:] = [
                        name for name in dirnames if not name.startswith(".") and name.lower() not in ignored_dirs
                    ]
                if current_path.name.lower() not in LOG_DIR_NAMES:
                    continue
                try:
                    if any(current_path.glob(file_pattern)):
                        return str(current_path)
                except OSError:
                    # 无权限/目录损坏时保持 fallback，继续遍历
                    pass
                if not fallback:
                    fallback = str(current_path)
        except OSError:
            continue

    return fallback


def _ensure_monitor_log_dirs(app_key: str, app_cfg: Dict, launcher_paths: Iterable[object], logger) -> bool:
    """为 MONITOR_CONFIG_KEYS 里的监控器补齐 log_dir：现有配置 > 缓存 > 按启动器路径自动发现。"""
    changed = False
    discovery = _target_discovery_cache(app_cfg, None, create=True)
    extra_paths = [
        discovery.get("launcher"),
        discovery.get("script_exe_path"),
        discovery.get("game_exe_path"),
        *launcher_paths,
    ]

    for monitor_key in MONITOR_CONFIG_KEYS:
        monitor_cfg = app_cfg.get(monitor_key)
        if not isinstance(monitor_cfg, dict):
            continue

        cache = _monitor_cache(app_cfg, monitor_key, create=True)
        current_log_dir = _existing_dir(monitor_cfg.get("log_dir"))
        if current_log_dir:
            changed |= _set_if_changed(cache, "log_dir", current_log_dir)
            continue

        cached_log_dir = _existing_dir(cache.get("log_dir"))
        if cached_log_dir:
            monitor_cfg["log_dir"] = cached_log_dir
            _log(logger, "info", f"[路径发现] {app_key} {monitor_key} 日志目录命中缓存: {cached_log_dir}")
            continue

        file_pattern = _as_str(monitor_cfg.get("file_pattern")) or "*"
        discovered_log_dir = _discover_log_dir_near_paths(file_pattern, extra_paths)
        if discovered_log_dir:
            monitor_cfg["log_dir"] = discovered_log_dir
            changed |= _set_if_changed(cache, "log_dir", discovered_log_dir)
            _log(logger, "info", f"[路径发现] {app_key} {monitor_key} 日志目录自动识别成功: {discovered_log_dir}")
            continue

        _log(logger, "warning", f"[路径发现] {app_key} {monitor_key} 日志目录未识别到可用路径")

    return changed


def _apply_cached_discovery(app_cfg: Dict):
    """配置加载时把 _discovery 缓存回填到正式字段（launcher/进程名/log_dir），不落盘。"""
    discovery = _target_discovery_cache(app_cfg, None, create=False)
    if discovery:
        cached_launcher = _existing_file(discovery.get("launcher"))
        if cached_launcher and not _existing_file(app_cfg.get("launcher")):
            app_cfg["launcher"] = cached_launcher

        cached_script_name = _as_str(discovery.get("script_process_name"))
        if cached_script_name and not _is_wrapper_process_name(cached_script_name) and not app_cfg.get("launcher_options"):
            app_cfg["script_process_name"] = cached_script_name

        cached_game_name = _as_str(discovery.get("game_process_name"))
        if cached_game_name and not _is_wrapper_process_name(cached_game_name):
            game_cfg = app_cfg.get("game")
            if not isinstance(game_cfg, dict):
                game_cfg = {}
                app_cfg["game"] = game_cfg
            game_cfg["process_name"] = cached_game_name

        cached_game_exe = _existing_file(discovery.get("game_exe_path"))
        if cached_game_exe and not _is_wrapper_process_path(cached_game_exe):
            game_cfg = app_cfg.get("game")
            if not isinstance(game_cfg, dict):
                game_cfg = {}
                app_cfg["game"] = game_cfg
            game_cfg["exe_path"] = cached_game_exe

    for option in app_cfg.get("launcher_options") or []:
        if not isinstance(option, dict):
            continue
        option_name = _as_str(option.get("name"))
        option_cache = _target_discovery_cache(app_cfg, option_name, create=False)
        if not option_cache:
            continue

        cached_launcher = _existing_file(option_cache.get("launcher"))
        if cached_launcher and not _existing_file(option.get("launcher")):
            option["launcher"] = cached_launcher

        cached_script_name = _as_str(option_cache.get("script_process_name"))
        if cached_script_name and not _is_wrapper_process_name(cached_script_name):
            option["script_process_name"] = cached_script_name

    for monitor_key in MONITOR_CONFIG_KEYS:
        monitor_cfg = app_cfg.get(monitor_key)
        if not isinstance(monitor_cfg, dict):
            continue
        cache = _monitor_cache(app_cfg, monitor_key, create=False)
        cached_log_dir = _existing_dir(cache.get("log_dir"))
        if cached_log_dir and not _existing_dir(monitor_cfg.get("log_dir")):
            monitor_cfg["log_dir"] = cached_log_dir


def apply_runtime_discovery(runtime_config: Dict) -> Dict:
    """对 runtime_config 里全部应用批量执行缓存回填（settings/manager 加载后调用）。"""
    apps = runtime_config.get("apps")
    if not isinstance(apps, dict):
        return runtime_config
    for app_cfg in apps.values():
        if isinstance(app_cfg, dict):
            _sanitize_runtime_process_overrides(app_cfg)
            _apply_cached_discovery(app_cfg)
    return runtime_config


# ── 探测结果写回（锁外探测 → 锁内合并） ──────────────────────────────
#
# 发现流程要扫盘/枚举进程（慢），不能整段持有 manager 锁；但读完快照后直接
# save 又是两段式，会整文档覆盖探测期间 GUI/安装线程写进去的其它段。做法是
# 在快照上照常探测，然后只把「发现流程会改写的字段」按叶子合并进
# update_config 的锁内最新配置（2026-12-13 审计 P1）。

# 发现流程可能改写的字段白名单。新增回写字段时必须同步登记，否则只在快照里
# 生效、不会落盘。
_APP_DISCOVERY_KEYS = ("launcher", "script_process_name")
_GAME_DISCOVERY_KEYS = ("process_name", "exe_path")
_OPTION_DISCOVERY_KEYS = ("launcher", "script_process_name", "script_exe_path")
_DISCOVERY_SCALAR_KEYS = (
    "launcher",
    "script_process_name",
    "script_exe_path",
    "game_process_name",
    "game_exe_path",
)


def _changed_fields(before: object, after: object, keys: Iterable[str]) -> Dict:
    """取 after 中相对 before 发生变化的白名单字段；缺失/非 dict 按空处理。"""
    if not isinstance(after, dict):
        return {}
    before_dict = before if isinstance(before, dict) else {}
    return {
        key: copy.deepcopy(after[key])
        for key in keys
        if key in after and after.get(key) != before_dict.get(key)
    }


def _options_by_name(app_cfg: Dict) -> Dict[str, Dict]:
    """launcher_options 按 name 建索引；未命名项不参与发现回写。"""
    options = app_cfg.get("launcher_options")
    if not isinstance(options, list):
        return {}
    return {
        _as_str(option.get("name")): option
        for option in options
        if isinstance(option, dict) and _as_str(option.get("name"))
    }


def _collect_discovery_patch(before_app: Dict, after_app: Dict) -> Dict:
    """对比探测前后的应用配置，返回只含发现流程改写字段的补丁。

    补丁按目标位置分组（app / game / monitors / options / discovery…），
    写回时逐叶子合并，避免用探测期的旧快照整段覆盖并发写入。
    """
    patch: Dict = {}

    app_fields = _changed_fields(before_app, after_app, _APP_DISCOVERY_KEYS)
    if app_fields:
        patch["app"] = app_fields

    game_fields = _changed_fields(
        before_app.get("game"), after_app.get("game"), _GAME_DISCOVERY_KEYS
    )
    if game_fields:
        patch["game"] = game_fields

    for monitor_key in MONITOR_CONFIG_KEYS:
        fields = _changed_fields(
            before_app.get(monitor_key), after_app.get(monitor_key), ("log_dir",)
        )
        if fields:
            patch.setdefault("monitors", {})[monitor_key] = fields

    before_options = _options_by_name(before_app)
    option_fields: Dict[str, Dict] = {}
    for name, option in _options_by_name(after_app).items():
        fields = _changed_fields(before_options.get(name), option, _OPTION_DISCOVERY_KEYS)
        if fields:
            option_fields[name] = fields
    if option_fields:
        patch["options"] = option_fields

    before_discovery = before_app.get(DISCOVERY_KEY)
    after_discovery = after_app.get(DISCOVERY_KEY)
    discovery_fields = _changed_fields(
        before_discovery, after_discovery, _DISCOVERY_SCALAR_KEYS
    )
    if discovery_fields:
        patch["discovery"] = discovery_fields

    if isinstance(after_discovery, dict):
        before_option_map = (
            before_discovery.get("launcher_options")
            if isinstance(before_discovery, dict)
            else None
        )
        after_option_map = after_discovery.get("launcher_options")
        option_map_fields: Dict[str, Dict] = {}
        if isinstance(after_option_map, dict):
            for name, cache in after_option_map.items():
                before_cache = (
                    before_option_map.get(name)
                    if isinstance(before_option_map, dict)
                    else None
                )
                fields = _changed_fields(before_cache, cache, _OPTION_DISCOVERY_KEYS)
                if fields:
                    option_map_fields[str(name)] = fields
        if option_map_fields:
            patch["discovery_options"] = option_map_fields

        before_monitors = (
            before_discovery.get("monitors")
            if isinstance(before_discovery, dict)
            else None
        )
        after_monitors = after_discovery.get("monitors")
        monitor_cache_fields: Dict[str, Dict] = {}
        if isinstance(after_monitors, dict):
            for monitor_key, cache in after_monitors.items():
                before_cache = (
                    before_monitors.get(monitor_key)
                    if isinstance(before_monitors, dict)
                    else None
                )
                fields = _changed_fields(before_cache, cache, ("log_dir",))
                if fields:
                    monitor_cache_fields[str(monitor_key)] = fields
        if monitor_cache_fields:
            patch["discovery_monitors"] = monitor_cache_fields

    return patch


def _ensure_dict(parent: Dict, key: str) -> Dict:
    """取/建子字典；值不是 dict 时替换成空 dict（与发现流程的 create 语义一致）。"""
    value = parent.get(key)
    if not isinstance(value, dict):
        value = {}
        parent[key] = value
    return value


def _apply_discovery_patch(app_cfg: Dict, patch: Dict) -> None:
    """把 _collect_discovery_patch 的补丁合并进锁内最新配置（只动白名单叶子）。"""
    app_fields = patch.get("app")
    if isinstance(app_fields, dict):
        app_cfg.update(app_fields)

    game_fields = patch.get("game")
    if isinstance(game_fields, dict):
        _ensure_dict(app_cfg, "game").update(game_fields)

    monitor_fields = patch.get("monitors")
    if isinstance(monitor_fields, dict):
        for monitor_key, fields in monitor_fields.items():
            if isinstance(fields, dict):
                _ensure_dict(app_cfg, str(monitor_key)).update(fields)

    option_fields = patch.get("options")
    if isinstance(option_fields, dict):
        # 按 name 重新定位：探测期间 launcher_options 可能被 GUI 增删/重排
        options = _options_by_name(app_cfg)
        for name, fields in option_fields.items():
            option = options.get(str(name))
            if isinstance(option, dict) and isinstance(fields, dict):
                option.update(fields)

    discovery_fields = patch.get("discovery")
    if isinstance(discovery_fields, dict):
        _ensure_dict(app_cfg, DISCOVERY_KEY).update(discovery_fields)

    option_map_fields = patch.get("discovery_options")
    if isinstance(option_map_fields, dict):
        option_map = _ensure_dict(_ensure_dict(app_cfg, DISCOVERY_KEY), "launcher_options")
        for name, fields in option_map_fields.items():
            if isinstance(fields, dict):
                _ensure_dict(option_map, str(name)).update(fields)

    monitor_cache_fields = patch.get("discovery_monitors")
    if isinstance(monitor_cache_fields, dict):
        monitors = _ensure_dict(_ensure_dict(app_cfg, DISCOVERY_KEY), "monitors")
        for monitor_key, fields in monitor_cache_fields.items():
            if isinstance(fields, dict):
                _ensure_dict(monitors, str(monitor_key)).update(fields)


def prepare_app_for_runtime(app_key: str, script_choice: Optional[str] = None, logger=None) -> bool:
    """任务启动前的总入口：解析启动器路径 + 补齐日志目录（automation_controller 调用）。

    返回是否有任何配置变更（有则已锁内合并落盘）。
    抛异常或 app 不存在返回 False——调用方按"路径未变"继续，不应因此中断任务。
    """
    config = cm.load(force=True)
    apps = config.get("apps")
    if not isinstance(apps, dict):
        return False

    app_cfg = apps.get(app_key)
    if not isinstance(app_cfg, dict):
        return False

    # before 只用于对比"这次探测改了什么"，不参与落盘
    before_app = copy.deepcopy(app_cfg)
    _apply_cached_discovery(app_cfg)
    option_cfg = _resolve_launcher_option(app_cfg, script_choice)
    option_name = _as_str(option_cfg.get("name")) if isinstance(option_cfg, dict) else None
    target_cfg = option_cfg if isinstance(option_cfg, dict) else app_cfg

    launcher_path = _discover_launcher_path(
        app_key, app_cfg, target_cfg, option_name, logger
    )[0]
    _ensure_monitor_log_dirs(app_key, app_cfg, [launcher_path], logger)

    patch = _collect_discovery_patch(before_app, app_cfg)
    if not patch:
        return False

    def _mutate(cfg: Dict) -> None:
        fresh_apps = cfg.get("apps")
        if not isinstance(fresh_apps, dict):
            return
        fresh_app = fresh_apps.get(app_key)
        if isinstance(fresh_app, dict):
            _apply_discovery_patch(fresh_app, patch)

    # 上面的扫盘/进程枚举都在锁外；只有补丁合并这一段进 manager 锁，
    # 不会覆盖探测期间其它线程/安装器写入的配置段。
    cm.update_config(_mutate)
    return True


def _apply_process_snapshot(
    app_cfg: Dict,
    role: str,
    snapshot: ProcessSnapshot,
    option_name: Optional[str],
) -> bool:
    """把进程快照写进 app_cfg 的正式字段与 _discovery 缓存，返回缓存是否有变化。

    同一份逻辑先在探测快照上跑一遍判断"有没有值得落盘的变更"，再在
    update_config 的锁内最新配置上重放——不能把探测期的整份配置写回去。
    """
    changed = False
    if role == "game":
        cache = _target_discovery_cache(app_cfg, None, create=True)
        changed |= _set_if_changed(cache, "game_process_name", snapshot.name)
        if snapshot.exe_path:
            changed |= _set_if_changed(cache, "game_exe_path", snapshot.exe_path)
        game_cfg = app_cfg.get("game")
        if isinstance(game_cfg, dict):
            game_cfg["process_name"] = snapshot.name
    else:
        cache = _target_discovery_cache(app_cfg, option_name, create=True)
        changed |= _set_if_changed(cache, "script_process_name", snapshot.name)
        if snapshot.exe_path:
            changed |= _set_if_changed(cache, "script_exe_path", snapshot.exe_path)
            if Path(snapshot.exe_path).name.lower() not in WRAPPER_PROCESS_NAMES:
                changed |= _set_if_changed(cache, "launcher", snapshot.exe_path)

        option_cfg = _resolve_launcher_option(app_cfg, option_name)
        target_cfg = option_cfg if isinstance(option_cfg, dict) else app_cfg
        target_cfg["script_process_name"] = snapshot.name
    return changed


def remember_process_snapshot(
    app_key: str,
    role: str,
    snapshot: Optional[ProcessSnapshot],
    *,
    script_choice: Optional[str] = None,
    logger=None,
) -> bool:
    """把任务实际运行时的进程快照写回 _discovery 缓存（automation_controller 调用）。

    role="game" 记游戏进程（Endfield.exe/YuanShen.exe…），否则记脚本进程。
    返回是否有变更（有变更才会触发配置落盘）。包装器进程（python/cmd 外壳）
    直接忽略——剥洋葱找到真身后这里拿到的就是真身。
    """
    if snapshot is None:
        return False

    from ..services.process_supervisor import ProcessSupervisor

    config = cm.load(force=True)
    apps = config.get("apps")
    if not isinstance(apps, dict):
        return False

    app_cfg = apps.get(app_key)
    if not isinstance(app_cfg, dict):
        return False

    if _is_wrapper_process_name(snapshot.name) or _is_wrapper_process_path(snapshot.exe_path):
        _log(
            logger,
            "warning",
            f"[路径发现] {app_key} 忽略包装器{role}进程缓存: "
            f"{ProcessSupervisor.describe_process(snapshot)}",
        )
        return False

    option_name: Optional[str] = None
    if role != "game":
        option_cfg = _resolve_launcher_option(app_cfg, script_choice)
        option_name = _as_str(option_cfg.get("name")) if isinstance(option_cfg, dict) else None

    # 先在探测快照上判断是否有缓存变化：没有就不写盘（与旧口径一致）
    if not _apply_process_snapshot(app_cfg, role, snapshot, option_name):
        return False

    if is_test_process() and is_production_config_path(cm._CONFIG_FILE):
        _log(
            logger,
            "warning",
            f"[路径发现] 测试进程跳过回写生产配置 {app_key} 的{role}进程缓存",
        )
        return False

    def _mutate(cfg: Dict) -> None:
        fresh_apps = cfg.get("apps")
        if not isinstance(fresh_apps, dict):
            return
        fresh_app = fresh_apps.get(app_key)
        if isinstance(fresh_app, dict):
            _apply_process_snapshot(fresh_app, role, snapshot, option_name)

    # 锁内只重放这一次快照写入，不整文档覆盖并发写者
    cm.update_config(_mutate)
    _log(
        logger,
        "info",
        f"[路径发现] {app_key} 已回写{role}进程缓存: "
        f"{ProcessSupervisor.describe_process(snapshot)}",
    )
    return True
