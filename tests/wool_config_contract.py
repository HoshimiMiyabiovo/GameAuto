# -*- coding: utf-8 -*-
"""薅羊毛流程的**代码接线**契约（2026-12-10 起只保留源码侧检查）。

背景：`flow_configs.json` / `flow_configs.example.json` 属运行时可改数据，
用户随时会改步骤、键值、开关；套件不再对配置内容（含双份一致性、个人开关）
做 FAIL 断言（口径见 docs/conventions/01-workflow.md）。本模块只保留与
**源码接线**相关的检查：配置内容变了不会红，代码漏接才会红。

用法（每个套件自带 `check()`）::

    for text, ok in setup_wizard_flow_exe_checks(PROJECT_ROOT, WOOL_FLOW_KEYS):
        check(text, ok)
"""

from __future__ import annotations


def setup_wizard_flow_exe_checks(project_root, keys) -> list[tuple[str, bool]]:
    """GUI 路径配置页「薅羊毛集合」分组覆盖全部羊毛流程（源码接线检查）。

    背景：TELEAGENT/CODEARTS/ASTUDIO/DUMATE 四个流程接入时漏了向导页条目，
    集合 10 个流程在「路径配置」页只能配 6 个，想改路径只能手改 app_config.json。
    断言随 `WOOL_FLOW_KEYS` 增长自动收紧——以后新接羊毛流程，向导页不同步就挂红。
    只读 `ui/bridge_views/setup.py` 源码里的键名，不读任何配置文件。

    参数
    ----
    project_root: 仓库根（Path），用于定位 src/game_auto/ui/bridge_views/setup.py
    keys: `WOOL_FLOW_KEYS` 全量列表

    返回 [(文案, 是否成立)]，交给套件自己的 `check()` 打印。
    """
    setup_src = (project_root / "src" / "game_auto" / "ui" / "bridge_views" / "setup.py").read_text(
        encoding="utf-8"
    )
    missing = [key for key in keys if f'"flow_exe.{key}"' not in setup_src]
    label = "、".join(missing) if missing else "无"
    return [
        (f"GUI 路径配置页覆盖全部羊毛流程（{len(keys)} 个；缺: {label}）", not missing),
    ]
