"""默认配置。

游戏身份与默认项（DEFAULT_APPS / app_key 别名 / game_key 映射）统一由
``game_auto.games`` 注册表按插件模块惰性生成，这里只保留注册表以外的全局默认值
（qbittorrent、脚本安装器、白荆有猫兑换、暖暖晶石/共鸣商店清单、游戏截图、原神解帧、Agent）。

惰性初始化约定（2026-12-25）：
- 导入 ``settings.defaults`` 自身**不会**立刻触发 ``games`` 插件扫描；
- 首次读取 ``DEFAULT_APPS`` / ``DEFAULT_APP_ORDER`` / ``GAME_KEYS`` 等属性或调用
  ``get_default_apps()`` 时才查询注册表并缓存到模块全局，彻底消除配置层与游戏插件
  注册表之间的导入顺序敏感性。
"""

from __future__ import annotations

import copy
import threading
from typing import Any, Dict, List

_DEFAULTS_LOCK = threading.RLock()
_GAME_DEFAULTS_LOADED = False

_GAME_DERIVED_ATTRS = frozenset({
    "DEFAULT_APP_ORDER",
    "APP_KEY_ALIASES",
    "GAME_KEYS",
    "APP_KEY_TO_GAME_KEY",
    "GAME_KEY_TO_SIGN_SECTION",
    "DEFAULT_APPS",
})


def _ensure_game_defaults() -> None:
    """首次访问游戏衍生默认项时从 games 注册表构建并写入模块全局。"""
    global _GAME_DEFAULTS_LOADED
    if _GAME_DEFAULTS_LOADED:
        return
    with _DEFAULTS_LOCK:
        if _GAME_DEFAULTS_LOADED:
            return
        from ..games import (
            aliases_map,
            app_key_to_game_key,
            game_key_display_names,
            game_key_to_sign_section,
            iter_profiles,
        )

        profiles = iter_profiles()
        g = globals()
        g["DEFAULT_APP_ORDER"] = [p.app_key for p in profiles]
        g["APP_KEY_ALIASES"] = aliases_map()
        # ── 标准 game_key 体系 ──────────────────────────────────────────
        # 内部统一使用小写式 game_key（如 "genshin", "nikki", "endfield"），
        # 与 APPS 字典的大驼峰式 app_key（如 "GenshinImpact"）通过映射表互转。
        g["GAME_KEYS"] = game_key_display_names()
        g["APP_KEY_TO_GAME_KEY"] = app_key_to_game_key()
        g["GAME_KEY_TO_SIGN_SECTION"] = game_key_to_sign_section()
        g["DEFAULT_APPS"] = {
            p.app_key: copy.deepcopy(p.default_app) for p in profiles
        }
        _GAME_DEFAULTS_LOADED = True


def __getattr__(name: str) -> Any:
    if name in _GAME_DERIVED_ATTRS:
        _ensure_game_defaults()
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def get_default_app_order() -> List[str]:
    _ensure_game_defaults()
    return list(globals()["DEFAULT_APP_ORDER"])


def get_default_apps() -> Dict[str, Dict]:
    _ensure_game_defaults()
    return copy.deepcopy(globals()["DEFAULT_APPS"])


DEFAULT_QBITTORRENT: Dict[str, str] = {
    "path": "",
    "process_name": "qbittorrent.exe",
}


# 第三方脚本自动安装配置（services/script_tool_installer.py 消费）：
# install_root 空 = 用 paths.SCRIPT_TOOLS_DEFAULT_DIR（<项目>/data/script_tools）；
# overrides 按 ScriptToolSpec.tool_key 覆盖单个工具的安装目录
# （2026-11-03 定案：默认跟项目走、全局根可改、每工具可单独自定义）。
DEFAULT_SCRIPT_TOOLS: Dict = {
    "install_root": "",
    "overrides": {},
}


# app_config.json 的 agent 段默认值。enabled 默认关闭；allow_input 还要再开一道闸
# （截图/OCR 只读，点击/按键必须在 allow_input=true 且持有未过期的输入租约时才放行）。
DEFAULT_AGENT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "port": 60172,
    "allow_control": True,
    "allow_input": False,
    "input_lease_ttl_sec": 120,
}


# 白荆回廊「有猫零售 · 有猫兑换 · 小猫礼品」每月购买（2026-11-01 定案清单）
DEFAULT_BAIJING_CAT_EXCHANGE: Dict = {
    "enabled": True,
    "tab": "小猫礼品",
    "items": [
        {"name": "同调线索", "qty": 5},
        {"name": "一刹闪回", "qty": 5},
        {"name": "心迹", "qty": 1},
    ],
}


# 无限暖暖「晶石兑换」每月兑换抽卡道具（2026-11-01 定案）
DEFAULT_NIKKI_CRYSTAL_EXCHANGE: Dict = {
    "enabled": True,
    "items": [
        {"name": "共鸣水晶", "qty": 3},
        {"name": "启示水晶", "qty": 3},
    ],
}


# 无限暖暖「商城 → 共鸣商店 → 静谧水滴兑换」每月兑换（2026-11-01 定案）
DEFAULT_NIKKI_RESONANCE_SHOP: Dict = {
    "enabled": True,
    "items": [
        {"name": "启示水晶", "qty": 5},
        {"name": "共鸣水晶", "qty": 5},
    ],
}


def prune_retired_launcher_options(config: Dict) -> bool:
    """就地剔除已退役且 launcher 为空的启动方案；返回是否有改动。

    契约：
    - 只剔除 launcher 为空的项；用户填过路径的旧方案保留，不误删可用配置；
    - 同步清掉 ``_discovery.launcher_options`` 下对应缓存，避免脚本管理页
      仍按旧方案解析到路径；
    - 幂等；config/apps 结构不符时原样返回 False。
    """
    apps = config.get("apps")
    if not isinstance(apps, dict):
        return False
    from ..games import iter_profiles

    changed = False
    for profile in iter_profiles():
        retired = set(profile.retired_launcher_options)
        if not retired:
            continue
        app_cfg = apps.get(profile.app_key)
        if not isinstance(app_cfg, dict):
            continue
        options = app_cfg.get("launcher_options")
        if not isinstance(options, list):
            continue
        kept = [
            option for option in options
            if not (
                isinstance(option, dict)
                and option.get("name") in retired
                and not str(option.get("launcher") or "").strip()
            )
        ]
        if len(kept) == len(options):
            continue
        app_cfg["launcher_options"] = kept
        discovery = app_cfg.get("_discovery")
        if isinstance(discovery, dict):
            cached = discovery.get("launcher_options")
            if isinstance(cached, dict):
                for name in retired:
                    cached.pop(name, None)
        changed = True
    return changed


# 全局热键游戏截图（2026-11-10）：GUI 启动即常驻待命，按热键截当前前台窗口。
DEFAULT_GAME_SHOT: Dict = {
    "enabled": True,
    "hotkey": "ctrl+alt+s",
    "game_window_only": False,
    "capture": "window",
    "format": "png",
    "jpeg_quality": 90,
    "max_width": 0,
    "sound": True,
    "toast": True,
    "min_interval_sec": 0.8,
}


# 原神帧率解锁配置（2026-12-23）：默认关闭，避免影响既有启动行为。
DEFAULT_GENSHIN_UNLOCKER: Dict = {
    "enabled": False,
    "mode": "external",            # external | island_lite | fufu_plugin
    "dll_path": "",                # 仅 fufu_plugin 模式：空 = 自动探测本机 DLL
    "fps_unlock": True,            # 解锁帧率限制
    "target_fps": 120,             # 目标帧率（30~360）
    "power_save": False,           # 仅 external 模式：窗口失焦时降帧至 10 FPS
    "prevent_detection_popup": True,  # island_lite / fufu_plugin：解帧防弹窗
    "vsync_override": True,        # island_lite / fufu_plugin：禁用垂直同步
    "disable_char_fade": True,     # 仅 fufu_plugin 模式：反角色虚化
    "remove_team_anim": True,      # island_lite / fufu_plugin：移除队伍打开加载条
    "game_args": "",               # 可选附加启动参数（如 -popupwindow）
}


# 蓝色星原外部悠悠采集器（yoyo-gate）：本仓不提供下载 / 不分发，用户自备 exe。
# 开关（启停）是运行态，不落配置；这里只保存用户选定的程序路径。
DEFAULT_AZUR_YOYO: Dict[str, str] = {
    "exe_path": "",
}
