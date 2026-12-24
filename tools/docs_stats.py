# -*- coding: utf-8 -*-
"""文档数字口径的唯一来源：从代码实时统计，回写/校验文档里的统计块（2026-12-21）。

背景：`docs/项目说明文档.md`、`docs/code-wiki/*` 里长期手抄"13 个游戏档案 / 32 条
流程 / 221 条清单 / bridge.py 1016 行"这类数字，代码一动就漂，靠人回改必然漏
（2026-12-21 一次审计就有 7 处过时）。改成：文档只留一个标记块，数字由本脚本
从代码实时算出；套件 `tests/suite_docs_stats.py` 做漂移闸门，数字变了不更新文档
就红。

用法（仓库根执行）：

    python tools/docs_stats.py            # 打印统计块（不写文件）
    python tools/docs_stats.py --check    # 校验文档里的块与实时统计是否一致
    python tools/docs_stats.py --write    # 用实时统计覆盖文档里的块

文档侧的标记（一字不差，脚本按字面匹配）：

    <!-- docs-stats:begin -->
    ...
    <!-- docs-stats:end -->

只统计"能静态数出来"的东西（文件数、JSON 键数、AST 里的字面量、CREATE TABLE
次数），不 import 项目模块——避免把 PySide6/onnxruntime 拖进来导致换台机器跑不了。
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BEGIN = "<!-- docs-stats:begin -->"
END = "<!-- docs-stats:end -->"

# 允许出现统计块的文档（相对仓库根）
# 统计块只放在这一处：其它文档一律引用 §16，避免三份数字各自漂
TARGETS = (
    "docs/项目说明文档.md",
)


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _py_files(base: Path, pattern: str = "*.py"):
    return sorted(p for p in base.glob(pattern) if p.is_file())


def _count_lines(paths) -> int:
    total = 0
    for p in paths:
        try:
            total += len(_read(p).splitlines())
        except OSError:
            continue
    return total


def _ast_find_literal(path: Path, name: str):
    """取模块级 `name = <字面量>` 的值（支持 list/tuple/dict 常量）。"""
    tree = ast.parse(_read(path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    try:
                        return ast.literal_eval(node.value)
                    except ValueError:
                        pass
        elif isinstance(node, ast.AnnAssign):
            target = node.target
            if isinstance(target, ast.Name) and target.id == name:
                try:
                    return ast.literal_eval(node.value)
                except ValueError:
                    pass
    return None


def _count_call_nodes(path: Path, func_name: str) -> int:
    tree = ast.parse(_read(path))
    n = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == func_name:
                n += 1
    return n


# --------------------------------------------------------------------------- #
# 各项统计（每项返回字符串，正文/表格与来源说明一一对应）
# --------------------------------------------------------------------------- #
def stat_games() -> str:
    files = _py_files(ROOT / "src/game_auto/games")
    return str(sum(1 for f in files if "@staticmethod" not in f.name and _count_call_nodes(f, "register")))


def stat_script_tools() -> str:
    total = 0
    for f in _py_files(ROOT / "src/game_auto/games"):
        total += _count_call_nodes(f, "ScriptToolSpec")
    return str(total)


def stat_flows() -> str:
    data = json.loads(_read(ROOT / "flow_configs.example.json"))
    return str(len(data))


def stat_wool_flows() -> str:
    keys = _ast_find_literal(ROOT / "src/game_auto/runtime/flow_config_schema.py", "WOOL_FLOW_KEYS")
    if keys is None:
        # 兼容 `WOOL_FLOW_KEYS = list(...)` 之类：退回数顶层字符串常量
        src = _read(ROOT / "src/game_auto/runtime/flow_config_schema.py")
        block = re.search(r"WOOL_FLOW_KEYS[^\n]*=[^\n]*\n((?:\s+\"[^\"]+\",?\n)+)", src)
        keys = re.findall(r"\"([^\"]+)\"", block.group(1)) if block else []
    return str(len(keys))


def stat_standalone_tasks() -> str:
    data = _ast_find_literal(ROOT / "src/game_auto/services/launch_task_catalog.py", "STANDALONE_TASK_APPS")
    if data is None:
        return "?"
    return str(len(data))


def stat_daily_parsers() -> str:
    return str(len(_py_files(ROOT / "src/game_auto/services", "*_daily_parser.py")))


def stat_log_monitors() -> str:
    return str(len(_py_files(ROOT / "src/game_auto/runtime", "*_log_monitor.py")))


def stat_db_tables() -> str:
    return str(len(re.findall(r"CREATE TABLE", _read(ROOT / "src/game_auto/storage/workflow_db.py"))))


def stat_qml() -> str:
    base = ROOT / "src/game_auto/ui/qml"
    files = sorted(p for p in base.rglob("*.qml") if p.is_file())
    views = [p for p in files if p.parent.name == "views"]
    main = _read(base / "Main.qml")
    loaders = len(re.findall(r'^\s*Loader\s*\{', main, re.M))
    return f"{len(files)} 个文件 / {len(views)} 个视图 / 主窗 {loaders} 个 Loader"


def stat_bridge() -> str:
    path = ROOT / "src/game_auto/ui/bridge.py"
    text = _read(path)
    lines = len(text.splitlines())
    signals = len(re.findall(r"^\s*\w+\s*=\s*Signal\(", text, re.M))
    slots = len(re.findall(r"^\s*@Slot", text, re.M))
    mixin_slots = 0
    for p in _py_files(ROOT / "src/game_auto/ui/bridge_views"):
        mixin_slots += len(re.findall(r"^\s*@Slot", _read(p), re.M))
    return f"{lines} 行 / {signals} 个 Signal / {slots} 个 @Slot（mixin 再 {mixin_slots} 个）"


def stat_suites() -> str:
    return str(len(_py_files(ROOT / "tests", "suite_*.py")))


def stat_ci_list() -> str:
    # 清单末尾有 "> AI生成" 之类的非条目行，按"是否 .py"过滤，别把说明文字数进去
    lines = [line.strip() for line in _read(ROOT / "tests/ci_suites.txt").splitlines() if line.strip()]
    entries = [line for line in lines if not line.startswith(("!", "#")) and ".py" in line]
    exclude = [line for line in lines if line.startswith("!") and ".py" in line]
    return f"{len(entries)} include + {len(exclude)} exclude"


def stat_src_size() -> str:
    files = sorted(p for p in (ROOT / "src/game_auto").rglob("*.py") if p.is_file())
    return f"{len(files)} 个 .py / 约 {_count_lines(files) // 1000}k 行"


def collect() -> list[tuple[str, str, str]]:
    """返回 [(指标, 当前值, 取值来源)]，顺序即文档表格顺序。"""
    return [
        ("游戏档案", stat_games(), "`src/game_auto/games/*.py` 的 `register()` 调用数"),
        ("第三方脚本工具登记", stat_script_tools(), "`games/*.py` 的 `ScriptToolSpec(...)` 实例数"),
        ("视觉流程（example）", stat_flows(), "`flow_configs.example.json` 顶层键数"),
        ("薅羊毛子流程", stat_wool_flows(), "`runtime/flow_config_schema.WOOL_FLOW_KEYS`"),
        ("独立虚拟任务", stat_standalone_tasks(), "`services/launch_task_catalog.STANDALONE_TASK_APPS`"),
        ("日志解析器", stat_daily_parsers(), "`services/*_daily_parser.py` 文件数"),
        ("日志监控器", stat_log_monitors(), "`runtime/*_log_monitor.py` 文件数"),
        ("WorkflowDB 表", stat_db_tables(), "`storage/workflow_db.py` 的 `CREATE TABLE` 次数"),
        ("QML", stat_qml(), "`ui/qml/**/*.qml`"),
        ("UiBridge", stat_bridge(), "`ui/bridge.py` + `ui/bridge_views/*.py`"),
        ("回归套件", stat_suites(), "`tests/suite_*.py` 文件数"),
        ("CI 清单", stat_ci_list(), "`tests/ci_suites.txt` 有效行"),
        ("src 规模", stat_src_size(), "`src/game_auto/**/*.py`"),
    ]


def render() -> str:
    rows = collect()
    out = [
        "| 指标 | 当前值 | 取值来源 |",
        "|---|---|---|",
    ]
    for name, value, source in rows:
        out.append(f"| {name} | {value} | {source} |")
    return "\n".join(out)


def block(with_markers: bool = True) -> str:
    body = render()
    if not with_markers:
        return body
    return (
        f"{BEGIN}\n"
        "<!-- 本块由 tools/docs_stats.py --write 生成，勿手工改；数字过时说明没人跑它 -->\n"
        f"{body}\n"
        f"{END}"
    )


def _extract(text: str) -> str | None:
    start = text.find(BEGIN)
    end = text.find(END)
    if start < 0 or end < 0 or end < start:
        return None
    return text[start:end + len(END)]


def check(quiet: bool = False) -> list[str]:
    """返回不一致的文档列表；空列表=全部一致。"""
    problems = []
    for rel in TARGETS:
        path = ROOT / rel
        if not path.exists():
            continue
        current = _extract(_read(path))
        if current is None:
            if not quiet:
                print(f"[SKIP] {rel} 没有统计块标记")
            continue
        if current.strip() != block().strip():
            problems.append(rel)
    return problems


def write_blocks() -> list[str]:
    changed = []
    for rel in TARGETS:
        path = ROOT / rel
        if not path.exists():
            continue
        text = _read(path)
        current = _extract(text)
        if current is None:
            continue
        new_text = text.replace(current, block())
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")
            changed.append(rel)
    return changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="文档数字口径实时统计")
    ap.add_argument("--check", action="store_true", help="校验文档统计块（默认行为）")
    ap.add_argument("--write", action="store_true", help="用实时统计覆盖文档统计块")
    args = ap.parse_args(argv)

    if args.write:
        changed = write_blocks()
        print("[OK] 已更新: " + (", ".join(changed) if changed else "（无变化）"))
        return 0

    if args.check:
        problems = check()
        if problems:
            print("[FAIL] 统计块过时，跑 `python tools/docs_stats.py --write` 更新：")
            for rel in problems:
                print("   - " + rel)
            return 1
        print("[OK] 文档统计块与代码一致")
        return 0

    print(block(with_markers=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
