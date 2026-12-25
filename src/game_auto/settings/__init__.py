"""运行时配置门面（惰性初始化，解除与 games 注册表的包级导入顺序耦合）。

初始化约定（2026-12-25）：
- 导入 ``game_auto.settings`` 或其子模块（如 ``settings.paths`` / ``settings.manager``）
  在包顶层只建立轻量路径常量与锁对象，**不会**立刻扫描 ``games`` 插件或读取磁盘；
- 首次通过 ``get_apps()`` / ``get_app_order()`` / ``resolve_*`` 或直接读取模块全局
  ``APPS`` / ``APP_ORDER`` / ``QBITTORRENT`` / ``SCRIPT_TOOLS`` 时，在 ``_RUNTIME_LOCK``
  内完成首次合并并固定同一全局容器引用（后续 ``refresh_runtime_config`` 仍原地替换内容）。
"""

from __future__ import annotations

import copy
import threading
from typing import Any, Dict, List, Optional

from ._layout import (
    LOG_DIR as PROJECT_LOG_DIR,
    LOG_FILE as PROJECT_LOG_FILE,
    WORKFLOW_DB_PATH as PROJECT_WORKFLOW_DB_PATH,
)

LOG_DIR = str(PROJECT_LOG_DIR)
LOG_FILE = str(PROJECT_LOG_FILE)
WORKFLOW_DB_PATH = str(PROJECT_WORKFLOW_DB_PATH)

MIN_RUN_TIME = 300
CHECK_INTERVAL = 10
# 游戏收到关闭指令后，进程仍在优雅关闭（存盘/清理）的宽限秒数。
GAME_CLOSE_GRACE_SEC = 20
# 游戏关闭后某些游戏会重新弹出原生启动器/更新窗，收尾阶段扫杀它的轮询等待秒数。
POST_CLOSE_LAUNCHER_WAIT = 4
DEBUG_MODE = True
# 0 = 永久保留历史日志（TimedRotatingFileHandler 在 backupCount<=0 时不删除旧文件）
BACKUP_COUNT = 0

_APP_ORDER: List[str] = []
_QBITTORRENT: Dict[str, str] = {}
_SCRIPT_TOOLS: Dict = {}
_APPS: Dict[str, Dict] = {}
_RUNTIME_INITIALIZED = False

# 运行时配置全局的唯一读写锁（2026-12-12 审计收口）：
# 锁顺序：本锁可包住 settings.manager._CONFIG_LOCK（刷新内调 cm.load），反向不允许。
_RUNTIME_LOCK = threading.RLock()

_RUNTIME_GLOBAL_ATTRS = {
    "APP_ORDER": _APP_ORDER,
    "QBITTORRENT": _QBITTORRENT,
    "SCRIPT_TOOLS": _SCRIPT_TOOLS,
    "APPS": _APPS,
}

_DEFAULTS_REEXPORT_ATTRS = frozenset({
    "APP_KEY_ALIASES",
    "DEFAULT_APPS",
    "DEFAULT_APP_ORDER",
    "DEFAULT_QBITTORRENT",
    "DEFAULT_SCRIPT_TOOLS",
    "GAME_KEYS",
    "APP_KEY_TO_GAME_KEY",
    "prune_retired_launcher_options",
})


def _bind_runtime_globals() -> None:
    g = globals()
    for attr_name, container in _RUNTIME_GLOBAL_ATTRS.items():
        g[attr_name] = container


def _ensure_runtime_loaded() -> None:
    if _RUNTIME_INITIALIZED:
        return
    with _RUNTIME_LOCK:
        if not _RUNTIME_INITIALIZED:
            from . import manager as _cm

            _apply_runtime_config_locked(_cm.load(force=False))


def __getattr__(name: str) -> Any:
    if name in _RUNTIME_GLOBAL_ATTRS:
        _ensure_runtime_loaded()
        return _RUNTIME_GLOBAL_ATTRS[name]
    if name in _DEFAULTS_REEXPORT_ATTRS:
        from . import defaults as _defaults

        val = getattr(_defaults, name)
        globals()[name] = val
        return val
    if name == "cm":
        from . import manager as _cm

        globals()["cm"] = _cm
        return _cm
    if name == "apply_runtime_discovery":
        from .discovery import apply_runtime_discovery as _ard

        globals()["apply_runtime_discovery"] = _ard
        return _ard
    if name == "merge_launch_apps":
        from ..services.launch_task_catalog import merge_launch_apps as _mla

        globals()["merge_launch_apps"] = _mla
        return _mla
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def apply_runtime_config(config: Optional[Dict] = None) -> Dict:
    """把「模板 + 用户配置 + 插件任务」合并进全局 APPS/APP_ORDER 并返回该配置。"""
    with _RUNTIME_LOCK:
        return _apply_runtime_config_locked(config)


def _apply_runtime_config_locked(config: Optional[Dict] = None) -> Dict:
    global _RUNTIME_INITIALIZED
    from . import defaults as _defaults
    from . import manager as _cm
    from .discovery import apply_runtime_discovery
    from ..services.launch_task_catalog import merge_launch_apps

    default_app_order = _defaults.get_default_app_order()
    default_apps = _defaults.get_default_apps()

    runtime_config = copy.deepcopy(config or _cm.load())
    # 调用方显式传入的配置也要收敛一次退役方案（cm.load() 已做，幂等）
    _defaults.prune_retired_launcher_options(runtime_config)
    runtime_config = apply_runtime_discovery(runtime_config)
    cfg_order = list(runtime_config.get("app_order") or default_app_order)
    cfg_apps = copy.deepcopy(runtime_config.get("apps") or default_apps)
    # 补入 DEFAULT_APPS 中存在但 app_config.json 中缺失的新游戏
    for app_key, app_cfg in default_apps.items():
        if app_key not in cfg_apps:
            cfg_apps[app_key] = copy.deepcopy(app_cfg)
        if app_key not in cfg_order:
            cfg_order.append(app_key)
    # 补入每个应用 launcher_options 里新增的选项
    for app_key, app_cfg in default_apps.items():
        tmpl_opts = app_cfg.get("launcher_options")
        if not tmpl_opts:
            continue
        cfg_opts = cfg_apps.setdefault(app_key, {}).setdefault("launcher_options", [])
        cfg_names = {o.get("name") for o in cfg_opts if isinstance(o, dict)}
        for tmpl_opt in tmpl_opts:
            if isinstance(tmpl_opt, dict) and tmpl_opt.get("name") not in cfg_names:
                cfg_opts.append(copy.deepcopy(tmpl_opt))
    app_order, apps = merge_launch_apps(cfg_order, cfg_apps)
    # 已下线任务：彻底移除归龙潮，避免旧配置残留仍显示
    apps.pop("GuiLongChao", None)
    if "GuiLongChao" in app_order:
        app_order = [k for k in app_order if k != "GuiLongChao"]
    qbittorrent = runtime_config.get("qbittorrent") or _defaults.DEFAULT_QBITTORRENT
    script_tools = runtime_config.get("script_tools") or _defaults.DEFAULT_SCRIPT_TOOLS

    runtime_config["app_order"] = list(app_order)
    runtime_config["apps"] = copy.deepcopy(apps)

    _APP_ORDER[:] = list(app_order)

    # deepcopy 先行、clear+update 相邻：模块全局 dict 是被各处 `from ... import
    # APPS` 持引用消费的，不能整体换引用，只能原地替换。把耗时的深拷贝放
    # clear 之前，把"读者可能看到空/半新 dict"的窗口压到两条相邻 C 级 dict
    # 操作之间（2026-11-09 审计 P2；此前 deepcopy 在 clear 之后，空窗秒级）。
    new_apps = copy.deepcopy(apps)
    new_qbt = copy.deepcopy(qbittorrent)
    new_st = copy.deepcopy(script_tools)

    _QBITTORRENT.clear()
    _QBITTORRENT.update(new_qbt)

    _SCRIPT_TOOLS.clear()
    _SCRIPT_TOOLS.update(new_st)

    _APPS.clear()
    _APPS.update(new_apps)

    _RUNTIME_INITIALIZED = True
    _bind_runtime_globals()
    return runtime_config


def refresh_runtime_config(force: bool = False) -> Dict:
    """从 app_config 重读并刷新全局；force 跳过 manager 缓存。"""
    with _RUNTIME_LOCK:
        from . import manager as _cm

        return _apply_runtime_config_locked(_cm.load(force=force))


def get_apps() -> Dict[str, Dict]:
    """返回 APPS 的一致性快照（深拷贝）。"""
    with _RUNTIME_LOCK:
        _ensure_runtime_loaded()
        return copy.deepcopy(_APPS)


def get_app_order() -> List[str]:
    """返回 APP_ORDER 的一致性快照（新列表）。"""
    with _RUNTIME_LOCK:
        _ensure_runtime_loaded()
        return list(_APP_ORDER)


def get_app_config(app_key: str) -> Dict:
    """返回单个应用的配置快照（深拷贝）；不存在时返回空 dict。"""
    with _RUNTIME_LOCK:
        _ensure_runtime_loaded()
        cfg = _APPS.get(app_key)
        return copy.deepcopy(cfg) if isinstance(cfg, dict) else {}


def get_app_display_name(app_key: str) -> str:
    with _RUNTIME_LOCK:
        _ensure_runtime_loaded()
        app_key = resolve_app_key(app_key)
        cfg = _APPS.get(app_key, {})
        return cfg.get("display_name", app_key)


def get_script_display_name(app_key: str, script_choice: Optional[str] = None) -> str:
    with _RUNTIME_LOCK:
        _ensure_runtime_loaded()
        app_key = resolve_app_key(app_key)
        cfg = _APPS.get(app_key, {})
        if script_choice:
            for key in ("launcher_options", "periodic_launch_options"):
                opt = next(
                    (o for o in cfg.get(key) or [] if o.get("name") == script_choice),
                    None,
                )
                if opt:
                    return opt.get("display_name", opt["name"])
        return cfg.get("script_name", "默认脚本")


def resolve_app_key(app_key: str) -> str:
    """将历史 key / 大小写变体统一解析为当前标准 key。"""
    with _RUNTIME_LOCK:
        _ensure_runtime_loaded()
        from . import defaults as _defaults

        aliases = _defaults.APP_KEY_ALIASES
        if app_key in _APPS:
            return app_key
        if app_key in aliases:
            return aliases[app_key]
        lowered = str(app_key).lower()
        if lowered in aliases:
            return aliases[lowered]
        return app_key


def resolve_game_key(any_key: str) -> str:
    """将任意 key（大驼峰 app_key、小写 game_key、别名）统一解析为小写式 game_key。"""
    from . import defaults as _defaults

    game_keys = _defaults.GAME_KEYS
    app_to_game = _defaults.APP_KEY_TO_GAME_KEY
    if any_key in game_keys:
        return any_key
    if any_key in app_to_game:
        return app_to_game[any_key]
    resolved_app_key = resolve_app_key(any_key)
    if resolved_app_key in app_to_game:
        return app_to_game[resolved_app_key]
    return any_key
