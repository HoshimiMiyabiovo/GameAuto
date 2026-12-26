"""类型检查增量门禁（2026-11-30）。

全库注解率约 75%，直接开 mypy 会成百上千条飘红（含大量第三方库缺 stub），一次性清零
不现实。本脚本把"当前水位"钉进 `.github/typecheck_baseline.json`，门禁只判断
**有没有变差**：新增错误一律拦下，修掉的会自动腾出余量。

三个子命令：
    --update     跑 mypy，把真实结果回写基线（**唯一**允许改数字的方式，别手写）
    --check      跑 mypy，与基线比对（CI 用；退出码 1 表示变差）
    --print      只打印当前基线与配置，不跑 mypy（排查配置用）

基线为 null 时视为"尚未标定"，--check 只报告不阻断，避免首次接入就全网飘红。

用法（在仓库根执行）：
    .venv\\Scripts\\python.exe tools\\typecheck_gate.py --check
    .venv\\Scripts\\python.exe tools\\typecheck_gate.py --update

与 ruff 的分工：ruff 管语法级错误（E9/F821 等窄规则集），本脚本只管类型。
两者都只在 CI 跑，本地不强制——配置口径见 docs/conventions/01-workflow.md。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = REPO_ROOT / ".github" / "typecheck_baseline.json"

# 与 pyproject.toml 的 [tool.ruff] exclude 保持同口径：vendored 第三方、参考项目副本、
# 本地证据与旧界面不参与类型检查，否则只会引入永远修不掉的噪音。
TYPECHECK_TARGETS = ["src/game_auto"]

# mypy 汇总行形如 "Found 123 errors in 45 files (checked 200 source files)"
_FOUND_RE = re.compile(r"^Found (\d+) errors? in (\d+) files?", re.MULTILINE)
# 明细行形如 "src\\game_auto\\runtime\\foo.py:12: error: ... [attr-defined]"
_DETAIL_RE = re.compile(r"^(?P<file>[^:\n]+\.py):\d+: error:")


def load_baseline() -> dict[str, Any]:
    if not BASELINE_PATH.exists():
        return {"tool": "mypy", "errors": None, "files": {}, "allow_failure": True}
    try:
        return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"[typecheck] 基线文件读不出来：{BASELINE_PATH}（{exc}）") from exc


def run_mypy() -> tuple[int, dict[str, int], str]:
    """跑 mypy，返回 (总数, 按文件计数, 原始输出)。

    mypy 未安装时给出明确指引后退出 2——CI 里属配置问题，不该被当成"类型变差"。
    """
    cmd = [sys.executable, "-m", "mypy", *TYPECHECK_TARGETS, "--pretty=false", "--no-error-summary"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        raise SystemExit("[typecheck] 找不到 Python 解释器，无法运行 mypy") from None

    output = (proc.stdout or "") + (proc.stderr or "")
    if "No module named mypy" in output or "No module named 'mypy'" in output:
        print(
            "[typecheck] 未安装 mypy。安装：\n"
            "    .venv\\Scripts\\python.exe -m pip install -r requirements-dev.txt\n"
            "（本地沙箱装不上时走 CI：.github/workflows/typecheck.yml）",
            file=sys.stderr,
        )
        # 退出码 2 = 环境问题，与 1（类型变差）区分开，避免 CI 把缺工具误判成类型回归
        raise SystemExit(2)

    per_file: dict[str, int] = {}
    for line in output.splitlines():
        match = _DETAIL_RE.match(line.strip())
        if not match:
            continue
        # 统一成仓库相对的 POSIX 路径，基线跨平台可比
        rel = match.group("file").replace("\\", "/")
        per_file[rel] = per_file.get(rel, 0) + 1

    # mypy 退出码：0 无错、1 有错、2 内部错误/配置错误
    if proc.returncode == 2:
        print(f"[typecheck] mypy 配置或内部错误（退出码 2）：\n{output[-4000:]}", file=sys.stderr)
        raise SystemExit(2)

    total = sum(per_file.values())
    if not per_file:
        # 明细行解析不到时回退到汇总行，防止格式变动导致误判为"零错误"
        found = _FOUND_RE.search(output)
        if found:
            total = int(found.group(1))
    return total, dict(sorted(per_file.items())), output


def cmd_update() -> int:
    total, per_file, output = run_mypy()
    baseline = load_baseline()
    baseline.update(
        {
            "tool": "mypy",
            "errors": total,
            "files": per_file,
            "updated_at": __import__("datetime").date.today().isoformat(),
        }
    )
    BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
    BASELINE_PATH.write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[typecheck] 基线已更新：{total} 个错误，涉及 {len(per_file)} 个文件 → {BASELINE_PATH}")
    if total and not per_file:
        print("[typecheck] 警告：拿到总数但没解析出按文件明细，检查 mypy 输出格式是否变化")
        print(output[-2000:])
    return 0


def cmd_check() -> int:
    baseline = load_baseline()
    base_total = baseline.get("errors")
    base_files: dict[str, int] = baseline.get("files") or {}
    allow_failure = bool(baseline.get("allow_failure", True))

    total, per_file, output = run_mypy()

    # 基线未标定：只报告，不阻断（首次接入不至于把所有人都卡死）
    if base_total is None:
        print(f"[typecheck] 基线尚未标定，当前 mypy 报 {total} 个错误。")
        print("[typecheck] 标定方式：python tools/typecheck_gate.py --update")
        print("[typecheck] 标定前不阻断构建。")
        return 0

    regressions: list[str] = []
    for file_name, count in per_file.items():
        allowed = base_files.get(file_name, 0)
        if count > allowed:
            regressions.append(f"  {file_name}: {allowed} → {count}（+{count - allowed}）")

    delta = total - int(base_total)
    print(f"[typecheck] 当前 {total} 个错误 / 基线 {int(base_total)} 个 / 差值 {delta:+d}")

    if not regressions and delta <= 0:
        if delta < 0:
            print(f"[typecheck] 比基线少了 {-delta} 个错误，可以把基线调低：python tools/typecheck_gate.py --update")
        else:
            print("[typecheck] 与基线持平，通过。")
        return 0

    print("[typecheck] 检测到类型错误变差：")
    for item in regressions or ["  （按文件未定位到增量，但总数变多）"]:
        print(item)
    if not regressions:
        print(output[-4000:])
    print("[typecheck] 修掉新增错误后重跑；确属误报请在配置里收窄范围而不是改基线数字。")
    return 0 if allow_failure else 1


def cmd_print() -> int:
    baseline = load_baseline()
    print(f"基线文件：{BASELINE_PATH}")
    print(f"检查范围：{', '.join(TYPECHECK_TARGETS)}")
    print(f"当前水位：{baseline.get('errors')}（None 表示未标定）")
    print(f"阻断构建：{'否（allow_failure=true）' if baseline.get('allow_failure', True) else '是'}")
    files = baseline.get("files") or {}
    if files:
        print(f"涉及文件：{len(files)} 个，最多的 10 个：")
        for name, count in list(files.items())[:10]:
            print(f"  {count:>4}  {name}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="mypy 增量类型门禁：只拦新增错误，不要求历史清零。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="与基线比对（CI 用），变差时退出码 1")
    group.add_argument("--update", action="store_true", help="跑 mypy 并把结果回写基线")
    group.add_argument("--print", dest="do_print", action="store_true", help="只打印基线与配置")
    args = parser.parse_args(argv)

    if args.do_print:
        return cmd_print()
    if args.update:
        return cmd_update()
    return cmd_check()


if __name__ == "__main__":
    raise SystemExit(main())
