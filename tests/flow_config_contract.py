# -*- coding: utf-8 -*-
"""flow_configs 双份配置的比对口径（本机运行配置 vs 入库模板）。

背景（2026-12-05）：
`flow_configs.json` 在 .gitignore 里，是**本机运行配置**——`exe_path` 这类字段
必须写真实绝对路径，否则起不来游戏；`flow_configs.example.json` 是**入库模板**，
路径字段一律写 `<ProgramFiles>` 之类占位，避免把用户机器路径提交进仓库。
2026-12-05 529cee0 把模板里的真实路径换成占位后，三处「两份配置完全一致」的整
字典断言（suite_confirm_button_guard_20261107 / suite_failure_evidence_cookie_
20261104 / suite_nte_reward_popup_20261105）结构性变红——模板与本机从此不可能
相等，那是尺子量错了，不是配置有错。

口径：
1. 想校验「运行时契约」是否同步（steps / enabled / 开关 / 阈值 / 验证规则）：
   先用 `strip_machine_paths()` 去掉机器相关字段再比整字典；
2. 想校验「模板写占位、本机写真实路径」这条形态约束：
   用 `example_placeholder_problems()` / `local_path_problems()`（防真实路径
   回写模板泄漏隐私，也防本机写成相对路径起不来）。
   CI 没有本机配置，regression.yml 会把 example 复制成 flow_configs.json，
   此时本机字段全是占位——`local_path_problems()` 接受占位，不会误红。

用法（与 tests/wool_config_contract.py 同款：直接 import，不注册进清单）：:

    from flow_config_contract import (
        example_placeholder_problems, local_path_problems, strip_machine_paths,
    )

    check("两份配置契约一致（忽略本机路径字段）",
          all(strip_machine_paths(a[k]) == strip_machine_paths(b[k]) for k in keys))
    check("模板路径字段一律占位", not example_placeholder_problems(b), example_placeholder_problems(b))
    check("本机路径字段是绝对路径", not local_path_problems(a), local_path_problems(a))
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Tuple

# 每台机器都不一样、且 example 必须写占位的字段（新增同类字段时只改这里）。
MACHINE_PATH_KEYS = ("exe_path", "working_dir")

PLACEHOLDER_PREFIX = "<"

_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _walk(cfg: Any, prefix: str = "") -> List[Tuple[str, Any]]:
    """递归展开 flow 配置，产出 (点号路径, 值)（只下钻 dict/list）。"""
    out: List[Tuple[str, Any]] = []
    if isinstance(cfg, dict):
        for key, value in cfg.items():
            dotted = f"{prefix}.{key}" if prefix else str(key)
            out.append((dotted, value))
            out.extend(_walk(value, dotted))
    elif isinstance(cfg, list):
        for idx, value in enumerate(cfg):
            out.extend(_walk(value, f"{prefix}[{idx}]"))
    return out


def machine_path_items(cfg: Any) -> List[Tuple[str, str]]:
    """列出配置里所有机器相关路径字段：[(点号路径, 字符串值)]。"""
    items: List[Tuple[str, str]] = []
    for dotted, value in _walk(cfg):
        leaf = dotted.rsplit(".", 1)[-1].split("[")[0]
        if leaf in MACHINE_PATH_KEYS and isinstance(value, str) and value.strip():
            items.append((dotted, value))
    return items


def strip_machine_paths(cfg: Any) -> Any:
    """深拷贝并剔除所有层级的机器相关路径字段，用于「运行时契约」整字典比对。"""
    clone = copy.deepcopy(cfg)

    def _prune(node: Any) -> None:
        if isinstance(node, dict):
            for key in list(node.keys()):
                if key in MACHINE_PATH_KEYS:
                    node.pop(key, None)
                else:
                    _prune(node[key])
        elif isinstance(node, list):
            for item in node:
                _prune(item)

    _prune(clone)
    return clone


def is_placeholder_path(value: str) -> bool:
    """模板占位路径：以 `<` 开头（如 `<ProgramFiles>\\Game\\...`）。"""
    return str(value or "").strip().startswith(PLACEHOLDER_PREFIX)


def is_absolute_path(value: str) -> bool:
    """Windows 绝对路径：盘符开头（`E:\\...` / `E://...`）或 UNC（`\\\\host\\share`）。"""
    text = str(value or "").strip()
    return bool(_WIN_ABS_RE.match(text)) or text.startswith("\\\\")


def example_placeholder_problems(example_cfg: Any) -> List[Tuple[str, str]]:
    """模板里必须全部是占位路径；返回不合规项。"""
    return [(k, v) for k, v in machine_path_items(example_cfg) if not is_placeholder_path(v)]


def local_path_problems(local_cfg: Any) -> List[Tuple[str, str]]:
    """本机配置必须是绝对路径（CI 用 example 复制的占位也放行）；返回不合规项。"""
    return [
        (k, v)
        for k, v in machine_path_items(local_cfg)
        if not (is_absolute_path(v) or is_placeholder_path(v))
    ]
