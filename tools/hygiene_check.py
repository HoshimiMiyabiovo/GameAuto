# -*- coding: utf-8 -*-
"""仓库卫生与文档铁律机器化检查（pre-commit / CI / pytest 共用唯一真值）。

背景：文字铁律（禁 .bak_*、禁本机盘符绝对路径、禁 f-string 日志、changelog 保持
简短）写在文档里仍会反复复发。本脚本把这些规则下沉为零第三方依赖的静态闸门：

1. bak        —— 禁止提交 `*.bak` / `*.bak_*`；`--check-worktree-bak` 同时扫工作区
                 代码/文档/测试/脚本目录与根目录（放行程序恢复契约 `app_config.json.bak`）。
2. paths      —— 禁止在 `docs/`、`tests/`、`AGENTS.md`、`README.md` 写入本机盘符
                 绝对路径或 `file:///` URI（允许合成夹具与显式 `hygiene: allow-path`）。
3. safe-log   —— 禁止 `safe_log` / `safe_debug` / `safe_warning` 等旁路日志使用 f-string
                 （标准 `logger`/`LOGGER`/`log` 由 `pyproject.toml` 的 ruff `G004` 拦截）。
4. changelog  —— `docs/changelog/YYYY-MM.md` 单条 bullet 控制在 1~2 行、<= 280 字符；
                 长篇事故复盘放入 `docs/notes/incidents/` 后用链接引用。

用法：
    python tools/hygiene_check.py                     # 检查全仓（CI / pytest 默认）
    python tools/hygiene_check.py --staged            # 检查 git 暂存区 + 工作区 .bak_*（pre-commit）
    python tools/hygiene_check.py --check-worktree-bak
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 允许的文档/根文件扫描范围（本机盘符路径检查）
PATH_SCAN_DIRS = ("docs", "tests")
PATH_SCAN_FILES = ("AGENTS.md", "README.md")
PATH_SCAN_SUFFIXES = {".md", ".py", ".txt"}

# 工作区 .bak 扫描范围（不含 data/backups、data/cache/config_backups、.venv 等）
WORKTREE_BAK_DIRS = ("src", "tests", "docs", "tools", "scripts")
WORKTREE_ROOT_ALLOWED_BAK = {"app_config.json.bak"}

# safe_log 族函数名 -> 消息参数位置（args 下标）
SAFE_LOG_MSG_INDEX = {
    "safe_log": 2,
    "safe_debug": 1,
    "safe_warning": 1,
    "safe_info": 1,
    "safe_error": 1,
}

# changelog 条目上限：鼓励 "一条一两行做了什么"，长复盘链到 docs/notes/incidents/
CHANGELOG_MAX_CHARS = 280
CHANGELOG_MAX_LINES = 2

# 单行豁免标记（仅用于规则文档本身列举反例，禁止滥用）
ALLOW_PATH_MARKER = "hygiene: allow-path"
ALLOW_CHANGELOG_MARKER = "hygiene: allow-long"

# 合法的非本机路径前缀（URI scheme）
_URI_PREFIX_RE = re.compile(r"(?:https?|qrc|file|ftp|mailto|app|ws|wss):$", re.I)
# Windows 盘符绝对路径（排除前面紧跟标识符字符，避免匹配 fooC:\ 或 regex）
_DRIVE_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z]):[\\/]+([^\s`\"')\]>]{0,80})")
# 明确可辨的合成测试夹具（与 01-workflow 约定一致）
_FAKE_PATH_RE = re.compile(
    r"^(?:"
    r"[A-Z]:[\\/]+labs(?:[\\/]|$)|"
    r"[A-Z]:[\\/]+fake(?:[\\/]|$)|"
    r"C:[\\/]+tools(?:[\\/]|$)|"
    r"D:[\\/]+libs(?:[\\/]|$)|"
    r"E:[\\/]+a[\\/]+b(?:[\\/]|$)"
    r")",
    re.I,
)
# tests/ 内常见的非本机合成路径/负样本（不含真实开发机目录或用户目录）
_REAL_LOCAL_IN_TESTS_RE = re.compile(
    r"(?:"
    r"[A-Z]:[\\/]+Users[\\/]+(?!Public|Default|RUNNER~1)[^\\/]+|"
    r"[A-Z]:[\\/]+GithubProject\b|"
    r"[A-Z]:[\\/]+Program Files\b|"
    r"[A-Z]:[\\/]+AppData\b|"
    r"[A-Z]:[\\/]+down[\\/]|"
    r"[A-Z]:[\\/]+backup[\\/]|"
    r"[A-Z]:[\\/]+[^\\/\s]*新建文件夹|"
    r"Pictures[\\/]+Screenshots"
    r")",
    re.I,
)
_FILE_DRIVE_URI_RE = re.compile(r"file:///[A-Za-z]:", re.I)
# 明显指向本机开发目录/真实安装位置的路径（文档严格模式）
_REAL_LOCAL_HINT_RE = re.compile(
    r"[\\/]+(?:"
    r"Users[\\/]+(?!Public|Default|RUNNER~1)|"
    r"GithubProject|Program Files|ProgramData|AppData|"
    r"down[\\/]|backup[\\/]|新建文件夹|AutoClaw|PhanthyWork|GitHub CLI|Seed_OB_Prod"
    r")",
    re.I,
)
_BAK_NAME_RE = re.compile(r"\.bak($|_)", re.I)


def _git_lines(args: list[str]) -> list[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _iter_tracked_files() -> list[str]:
    return _git_lines(["ls-files"])


def _iter_staged_files() -> list[str]:
    return _git_lines(["diff", "--cached", "--name-only", "--diff-filter=ACMR"])


def _is_bak_name(name: str) -> bool:
    return bool(_BAK_NAME_RE.search(name))


def check_bak_paths(rel_paths: list[str], *, check_worktree: bool) -> list[str]:
    issues: list[str] = []
    for rel in rel_paths:
        if _is_bak_name(Path(rel).name):
            issues.append(f"[bak] 禁止提交备份文件: {rel}（改前快照交给 git，本机留档放 data/backups/）")

    if check_worktree:
        for entry in sorted(ROOT.iterdir()):
            if entry.is_file() and _is_bak_name(entry.name) and entry.name not in WORKTREE_ROOT_ALLOWED_BAK:
                issues.append(
                    f"[bak] 根目录发现备份残留: {entry.name}（移入 data/backups/ 或删除）"
                )
        for dirname in WORKTREE_BAK_DIRS:
            base = ROOT / dirname
            if not base.exists():
                continue
            for path in sorted(base.rglob("*")):
                if path.is_file() and _is_bak_name(path.name):
                    rel = path.relative_to(ROOT).as_posix()
                    issues.append(
                        f"[bak] 代码/文档目录发现备份残留: {rel}（移入 data/backups/ 或删除）"
                    )
    return issues


def _is_allowed_drive_match(rel: str, line: str, start: int, match_text: str) -> bool:
    prefix = line[max(0, start - 8):start]
    if _URI_PREFIX_RE.search(prefix):
        return True
    if _REAL_LOCAL_HINT_RE.search(match_text):
        return False
    return bool(_FAKE_PATH_RE.match(match_text))


def _should_scan_for_paths(rel: str) -> bool:
    norm = rel.replace("\\", "/")
    if _is_bak_name(Path(norm).name):
        return False
    if norm in PATH_SCAN_FILES:
        return True
    if any(norm.startswith(d + "/") for d in PATH_SCAN_DIRS):
        if norm.startswith("docs/refs/"):
            return False
        return Path(norm).suffix.lower() in PATH_SCAN_SUFFIXES
    return False


def check_local_paths(rel_paths: list[str]) -> list[str]:
    issues: list[str] = []
    for rel in rel_paths:
        norm = rel.replace("\\", "/")
        if not _should_scan_for_paths(norm):
            continue
        path = ROOT / norm
        if not path.is_file():
            continue
        is_test_py = norm.startswith("tests/") and norm.endswith(".py")
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if ALLOW_PATH_MARKER in line:
                continue
            # 跳过纯正则表达式定义行里的字符类示例（如 r"[A-Za-z]:[\\/]"）
            if "[A-Za-z]:" in line:
                continue
            if is_test_py:
                if _FILE_DRIVE_URI_RE.search(line):
                    issues.append(f"[path] {norm}:{lineno} 禁止 file:/// 本机盘符 URI")
                    continue
                m_real = _REAL_LOCAL_IN_TESTS_RE.search(line)
                if m_real:
                    issues.append(
                        f"[path] {norm}:{lineno} 疑似本机绝对路径: {m_real.group(0)[:80]}"
                        "（改用 __file__ / 环境变量 / 假值 X:\\labs\\...）"
                    )
                continue
            if "file:///" in line.lower():
                issues.append(f"[path] {norm}:{lineno} 禁止 file:/// 本机 URI")
                continue
            for m in _DRIVE_PATH_RE.finditer(line):
                full = m.group(0)
                if not _is_allowed_drive_match(norm, line, m.start(), full):
                    issues.append(
                        f"[path] {norm}:{lineno} 疑似本机盘符绝对路径: {full[:80]}"
                        "（改用 __file__ / 环境变量 / 占位符 <盘符>:\\）"
                    )
                    break
    return issues


def _should_scan_for_safe_log(rel: str) -> bool:
    norm = rel.replace("\\", "/")
    if not norm.endswith(".py"):
        return False
    if norm.startswith("tools/flet/") or norm.startswith("src/onnxocr/"):
        return False
    return norm.startswith("src/game_auto/") or norm.startswith("tools/")


def check_safe_log_fstrings(rel_paths: list[str]) -> list[str]:
    issues: list[str] = []
    for rel in rel_paths:
        norm = rel.replace("\\", "/")
        if not _should_scan_for_safe_log(norm):
            continue
        path = ROOT / norm
        if not path.is_file():
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=norm)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.id
                if isinstance(func, ast.Name)
                else (func.attr if isinstance(func, ast.Attribute) else None)
            )
            if name not in SAFE_LOG_MSG_INDEX:
                continue
            idx = SAFE_LOG_MSG_INDEX[name]
            if len(node.args) > idx and isinstance(node.args[idx], ast.JoinedStr):
                issues.append(
                    f"[safe-log] {norm}:{node.lineno} {name}() 禁止使用 f-string，改用 %s 延迟格式化"
                )
    return issues


def check_changelog_lengths(rel_paths: list[str]) -> list[str]:
    issues: list[str] = []
    for rel in rel_paths:
        norm = rel.replace("\\", "/")
        if not (norm.startswith("docs/changelog/") and norm.endswith(".md")):
            continue
        if _is_bak_name(Path(norm).name):
            continue
        path = ROOT / norm
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        i = 0
        while i < len(lines):
            line = lines[i]
            if not line.startswith("- "):
                i += 1
                continue
            start_line = i + 1
            block_lines = [line]
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if nxt == "" or nxt.startswith("- ") or nxt.startswith("#") or nxt.startswith(">"):
                    break
                block_lines.append(nxt)
                i += 1
            joined = "\n".join(block_lines)
            if ALLOW_CHANGELOG_MARKER in joined:
                continue
            # 去掉 markdown 链接目标 URL，只计可见正文长度，鼓励外链到 incidents
            visible = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", joined)
            if len(block_lines) > CHANGELOG_MAX_LINES:
                issues.append(
                    f"[changelog] {norm}:{start_line} 条目超过 {CHANGELOG_MAX_LINES} 行"
                    f"（实际 {len(block_lines)} 行）：请压缩为 1~2 行并链到 docs/notes/incidents/"
                )
            elif len(visible) > CHANGELOG_MAX_CHARS:
                issues.append(
                    f"[changelog] {norm}:{start_line} 条目可见长度 {len(visible)} > {CHANGELOG_MAX_CHARS} 字符"
                    "：请压缩为 1~2 行并链到 docs/notes/incidents/"
                )
    return issues


def run_checks(*, staged: bool, check_worktree_bak: bool, skip_changelog: bool = False) -> list[str]:
    rel_paths = _iter_staged_files() if staged else _iter_tracked_files()
    issues: list[str] = []
    issues.extend(check_bak_paths(rel_paths, check_worktree=check_worktree_bak))
    issues.extend(check_local_paths(rel_paths))
    issues.extend(check_safe_log_fstrings(rel_paths))
    if not skip_changelog:
        issues.extend(check_changelog_lengths(rel_paths))
    return issues


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="仓库卫生与文档铁律静态闸门")
    ap.add_argument("--staged", action="store_true", help="仅检查 git 暂存区文件（pre-commit 用）")
    ap.add_argument(
        "--check-worktree-bak",
        action="store_true",
        help="额外扫描工作区根目录与 src/tests/docs/tools/scripts 中的 .bak / .bak_* 残留",
    )
    ap.add_argument(
        "--skip-changelog",
        action="store_true",
        help="跳过 changelog 条目长度检查（仅调试用）",
    )
    args = ap.parse_args(argv)

    issues = run_checks(
        staged=args.staged,
        check_worktree_bak=args.check_worktree_bak,
        skip_changelog=args.skip_changelog,
    )
    if issues:
        print(f"[FAIL] hygiene_check 发现 {len(issues)} 项违规：")
        for item in issues:
            print("  - " + item)
        return 1
    scope = "staged" if args.staged else "repo"
    print(f"[OK] hygiene_check ({scope}) 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
