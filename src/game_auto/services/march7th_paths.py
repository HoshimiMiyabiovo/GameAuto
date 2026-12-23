"""三月七（March7th Assistant）安装根与日志目录解析。

**为什么单独一个模块**：三月七 2026-12-19 升级到 v2026.12.16 后把设置、账号、
记录整体搬进了 userdata/，日志目录也从 <根>/logs 变成 <根>/userdata/logs
（旧的 logs/ 目录整个消失）。凡是把三月七安装根路径写死在配置里的地方，
升级后都会指向不存在的目录。本模块按"安装根 + 目录约定"实时解析，
让调用方不必关心三月七换没换版本。

**为什么放在 services/ 而不是 runtime/**：services/starrail_daily_parser.py
（崩铁日报解析）与 runtime/external_handoff.py（三月七月商店/周常交接巡检）
都要用同一份解析口径。runtime 可以依赖 services，反向不行——放 services/
两层都能引，不会形成循环依赖。

**根目录怎么定**（优先级从高到低）：
1. 环境变量 GAMEAUTO_MARCH7TH_ROOT（显式覆盖，测试与多版本并存用）；
2. app_config.json 里 HonkaiStarRail 的 March7th 启动器路径的父目录
   （launcher_options + _discovery.launcher_options 两处都找，
   兼容只填了其中之一的配置）。

日志目录在安装根下按 userdata/logs -> logs 的顺序取第一个存在的：
前者是 12-19 之后的新布局，后者是旧布局（保留是为了没升级的老安装）。
刻意**不**用 discovery 的通用"按 log/logs 名搜索"——那会命中三月七自带的
3rdparty/Auto_Simulated_Universe/logs（游戏本体日志），拿到的不是脚本日志。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple

LOGGER = logging.getLogger("GameAutomation")

# 环境变量：显式指定三月七安装根（多版本并存 / 测试用）
ROOT_ENV_VAR = "GAMEAUTO_MARCH7TH_ROOT"

# app_config 里的应用键与启动器选项名
APP_KEY = "HonkaiStarRail"
LAUNCHER_OPTION_NAME = "March7th"

# 三月七安装根下的日志目录候选（新布局 -> 旧布局）
LOG_DIR_CANDIDATES = ("userdata/logs", "logs")


def _iter_option_paths(app_cfg: Dict) -> Iterable[Tuple[Dict, Path]]:
    """遍历 launcher_options + _discovery.launcher_options 里的所有路径。

    两处配置都可能填（launcher_options 是手工列出，_discovery 是路径向导发现），
    三月七与 OneDragon 等外部工具根目录解析共用这一份口径。
    """
    seen = set()
    options = []
    raw_options = app_cfg.get("launcher_options")
    if isinstance(raw_options, list):
        options.extend(o for o in raw_options if isinstance(o, dict))
    discovery = app_cfg.get("_discovery")
    if isinstance(discovery, dict):
        discovered = discovery.get("launcher_options")
        if isinstance(discovered, dict):
            options.extend(o for o in discovered.values() if isinstance(o, dict))
    for opt in options:
        for field in ("launcher", "script_exe_path", "exe_path"):
            raw = opt.get(field)
            if not raw:
                continue
            path = Path(str(raw))
            if str(path) in seen:
                continue
            seen.add(str(path))
            yield opt, path


def _launcher_root(path: Path) -> Path:
    """launcher/exe 路径 -> 安装根目录。"""
    if path.suffix.lower() in (".exe", ".bat", ".cmd", ".lnk", ".py"):
        return path.parent
    return path if path.is_dir() else path.parent


def _read_app_config() -> Dict:
    """经 settings.manager 读取 apps 段（读不到返回空 dict）。

    统一走配置入口，才能拿到 .bak 损坏恢复、默认值合并与退役项剔除、
    缓存/读锁，以及测试里对 manager 的桩隔离；不自己拼路径直读 JSON。
    """
    try:
        from ..settings import manager as cfg_manager

        data = cfg_manager.load()
    except Exception as exc:  # noqa: BLE001 - 配置读坏按无配置处理，不阻断解析
        LOGGER.warning("[march7th] 读取 app_config 失败: %s", exc)
        return {}
    apps = data.get("apps") if isinstance(data, dict) else None
    return apps if isinstance(apps, dict) else {}


def resolve_root() -> Optional[Path]:
    """三月七安装根目录；找不到返回 None。

    优先环境变量，其次 app_config 里 March7th 启动器路径的父目录。
    """
    env = os.environ.get(ROOT_ENV_VAR)
    if env:
        return Path(env)
    app_cfg = _read_app_config().get(APP_KEY) or {}
    lowered = LAUNCHER_OPTION_NAME.lower()
    for opt, path in _iter_option_paths(app_cfg):
        name = str(opt.get("name") or "").lower()
        display = str(opt.get("display_name") or "").lower()
        raw = str(path).lower()
        if name == lowered or lowered in display or lowered in raw:
            root = _launcher_root(path)
            if root.is_dir():
                return root
    return None


def resolve_log_dir() -> Optional[Path]:
    """三月七脚本日志目录；找不到返回 None。

    安装根下按 userdata/logs -> logs 取第一个存在的目录。
    """
    root = resolve_root()
    if root is None:
        return None
    for relative in LOG_DIR_CANDIDATES:
        candidate = root / relative
        if candidate.is_dir():
            return candidate
    return None


__all__ = [
    "APP_KEY",
    "LOG_DIR_CANDIDATES",
    "ROOT_ENV_VAR",
    "_iter_option_paths",
    "_launcher_root",
    "resolve_log_dir",
    "resolve_root",
]
