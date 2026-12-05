# -*- coding: utf-8 -*-
"""薅羊毛流程配置：仓库契约 vs 本机个人偏好的判定口径（2026-12-03）。

背景（为什么补这个口径）
------------------------
`flow_configs.json` 是**本机个人文件**（.gitignore），GUI「薅羊毛」页往里写的
就是两个个人开关：

- `enabled`——这个羊毛流程要不要跑（`saveWoolFlowEnabled` / WebUI `/flows/{key}/toggle`）
- `close_process_on_finish` / `close_process_on_fail`——跑完要不要把目标程序关掉
  （`saveWoolFlowCloseOnFinish`）

用户随时可勾选/取消。本机实测 9 个羊毛流程里 8 个是
`close_process_on_finish=true`（11-19 的备份里就是如此），是长期一致的个人偏好，
不是某一条配错。

旧写法把这两个个人开关的值在**本机文件上也**当契约断言，于是用户一勾选，
仓库套件就红：`suite_dumate_wool_20261117` / `suite_raccoon_wool_20261122`
从 12-02 起长期挂红（changelog 当时记为「本来就红」）。这种红灯没有工程含义，
是噪声不是回归——回归要看的是**代码行为**和**入库契约**。

口径（本仓库统一）
------------------
- `flow_configs.example.json`（入库）= **仓库契约**：默认值必须安全，**继续严格断言**；
- `flow_configs.json`（本机）= **个人偏好**：**只锁「开关字段存在」**，值不判红，
  改为打印当前值 + 后果 WARN。

**例外**：宿主类应用（如豆包工作 DoubaoWork）那里 close 开关是**安全闸**不是偏好——
置 true 会让收尾按进程名把宿主一起杀掉——套件应当继续对本机值严格断言。

用法（每个套件自带 `check()`，本模块只给判定与文案）::

    for text, ok in personal_switch_checks(name, flow):
        check(text, ok)
    report_personal_switches(name, flow, close_consequence="…")
"""

from __future__ import annotations

#: GUI 写到本机文件的个人开关（值由用户决定，仓库套件不判红）
PERSONAL_SWITCH_FIELDS = ("enabled", "close_process_on_finish", "close_process_on_fail")


def personal_switch_checks(label: str, flow: dict) -> list[tuple[str, bool]]:
    """本机个人开关的断言清单：只锁「字段存在」，不锁值。

    返回 [(文案, 是否成立)]，交给套件自己的 `check()` 打印。
    """
    return [
        (f"{label}: enabled 标志存在（本机为用户 GUI 偏好，不锁值）", "enabled" in flow),
        (f"{label}: close 标志存在（本机为用户 GUI 偏好，不锁值）",
         "close_process_on_finish" in flow and "close_process_on_fail" in flow),
    ]


def report_personal_switches(label: str, flow: dict, *, close_consequence: str = "") -> None:
    """打印本机个人开关的当前值与后果（只报告，不判红）。

    `close_consequence` 写这个流程特有的后果（如「用户日常在用，关掉会打断窗口」）。
    """
    values = "  ".join(f"{f}={flow.get(f)!r}" for f in PERSONAL_SWITCH_FIELDS)
    print(f"  INFO {label}: 个人开关（GUI 可改，不判红）  {values}")
    if flow.get("close_process_on_finish") is True or flow.get("close_process_on_fail") is True:
        names = "、".join(flow.get("window_process_names") or []) or "目标程序"
        detail = (
            f"集合收尾 `_close_wool_flow` → `close_flow_processes` 会**按进程名**"
            f"（{names}）批量清理该程序的**全部实例**；当前进程祖先链由 "
            f"`_protected_pids` 兜底，用户自己另外开的实例不兜底"
        )
        if close_consequence:
            detail += f"；{close_consequence}"
        print(f"  WARN {label}: 「完成后关闭」开着 → {detail}")


def setup_wizard_flow_exe_checks(project_root, keys) -> list[tuple[str, bool]]:
    """GUI 路径配置页「薅羊毛集合」分组覆盖全部羊毛流程（仓库契约，2026-12-05）。

    背景：TELEAGENT/CODEARTS/ASTUDIO/DUMATE 四个流程接入时漏了向导页条目，
    集合 10 个流程在「路径配置」页只能配 6 个，想改路径只能手改 app_config.json。
    断言随 `WOOL_FLOW_KEYS` 增长自动收紧——以后新接羊毛流程，向导页不同步就挂红。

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
