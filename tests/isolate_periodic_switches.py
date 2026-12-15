"""把本机 app_config.json 的周期流程开关挡在套件之外（2026-12-14）。

背景：`background_template_runner.is_periodic_flow_enabled` 三级回落的第一级读
`app_config.periodic_flow_switches`（GUI「随日常自动执行」卡片写入），优先级高于
第二级 `flow_configs.json` 的 `enabled`。调度类套件原本只打桩第二级（把 flow
配置假成 enabled=false/true），本机 GUI 开关写过显式值就会把桩短路——2026-12-14
全量回归里 5 个套件因此变红（崩铁月度交接 / 崩铁版本商店 / 月度调度 / 周流程
禁用 / 绝区零恶名狩猎）。

做法：只在测试进程内包装 `settings.manager.load`，返回的配置副本里剔除
`periodic_flow_switches`，让 `is_periodic_flow_enabled` 回落到「flow_configs /
default」级，套件结果不再受本机个人开关影响。生产进程不调用，行为不变。
（套件里显式 `patch.object(manager, "load", ...)` 时照常覆盖本垫片。）

用法（套件在 sys.path 插好之后调用，幂等）：

    from isolate_periodic_switches import install as _install_periodic_switches
    _install_periodic_switches()
"""

from __future__ import annotations

_installed = False


def install() -> None:
    """屏蔽本机 app_config.periodic_flow_switches（幂等）。"""
    global _installed
    if _installed:
        return
    from game_auto.settings import manager as cfg_manager

    orig_load = cfg_manager.load

    def _load_without_periodic_switches(*args, **kwargs):
        cfg = orig_load(*args, **kwargs)
        if isinstance(cfg, dict) and "periodic_flow_switches" in cfg:
            cfg = dict(cfg)
            cfg.pop("periodic_flow_switches", None)
        return cfg

    cfg_manager.load = _load_without_periodic_switches
    _installed = True
