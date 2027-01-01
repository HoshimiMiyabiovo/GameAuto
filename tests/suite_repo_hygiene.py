# -*- coding: utf-8 -*-
"""仓库卫生与文档铁律闸门套件（2027-01-01）。

把原本只写在 AGENTS.md / 01-workflow.md 里的文字铁律机器化验证：
1. 规则逻辑正/反例（.bak / 本机盘符路径 / safe_log f-string / changelog 长度上限）
2. 当前仓库全量通过 `tools/hygiene_check.py`（CI 与 pre-commit 共用同一份脚本）
3. `pyproject.toml` 启用 `G004` 且 `.githooks/pre-commit`、`.pre-commit-config.yaml` 就位

跑法：python tests\\suite_repo_hygiene.py
"""

import importlib.util
import io
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES: list[str] = []


def check(label: str, ok: bool, detail=None) -> None:
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  <- {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _load_hygiene():
    spec = importlib.util.spec_from_file_location("hygiene_check", PROJECT_ROOT / "tools/hygiene_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_unit_rules(mod) -> None:
    print("[1] 规则正/反例")
    old_root = mod.ROOT
    tmp_dir = Path(tempfile.mkdtemp(prefix="ga_hygiene_"))
    try:
        mod.ROOT = tmp_dir
        os.makedirs(tmp_dir / "docs/changelog", exist_ok=True)
        os.makedirs(tmp_dir / "src/game_auto", exist_ok=True)
        os.makedirs(tmp_dir / "tests", exist_ok=True)

        # bak 规则
        bak_bad = mod.check_bak_paths(["src/a.py.bak_20270101_test", "docs/x.md.bak"], check_worktree=False)
        check("拦截 .bak / .bak_* 入库", len(bak_bad) == 2, bak_bad)
        (tmp_dir / "app_config.json.bak").write_text("{}", encoding="utf-8")
        (tmp_dir / "src/game_auto/foo.py.bak_tmp").write_text("", encoding="utf-8")
        wt_bad = mod.check_bak_paths([], check_worktree=True)
        check("工作区扫描放行 app_config.json.bak 且拦 src 下 .bak_*",
              len(wt_bad) == 1 and "foo.py.bak_tmp" in wt_bad[0], wt_bad)

        # 路径规则（合成假值构造真实风格样本，不写本机真路径）
        sample_real = "F:" + "\\Program Files\\SomeTool\\app.exe"
        sample_fake = "X:" + "\\labs\\game\\app.exe"
        sample_uri = "file" + ":///x:/repo/a.py"
        (tmp_dir / "docs/bad_path.md").write_text(
            f"真实示例 {sample_real}\n"
            f"链接 {sample_uri}\n"
            f"占位 <盘符>:\\data\\x\n"
            f"允许 {sample_fake}\n"
            f"豁免 {sample_real} <!-- {mod.ALLOW_PATH_MARKER} -->\n",
            encoding="utf-8",
        )
        p_issues = mod.check_local_paths(["docs/bad_path.md"])
        check("拦截真实盘符路径与 file:///，放行假值/占位符/豁免",
              len(p_issues) == 2 and any(":1 " in s for s in p_issues) and any(":2 " in s for s in p_issues),
              p_issues)

        # safe_log f-string 规则
        (tmp_dir / "src/game_auto/log_sample.py").write_text(
            "def f(logger, x):\n"
            "    safe_debug(logger, f'bad {x}')\n"
            "    safe_log(logger, 20, f'bad {x}')\n"
            "    safe_warning(logger, 'ok %s', x)\n",
            encoding="utf-8",
        )
        l_issues = mod.check_safe_log_fstrings(["src/game_auto/log_sample.py"])
        check("拦截 safe_debug/safe_log f-string，放行 %s",
              len(l_issues) == 2, l_issues)

        # changelog 长度规则
        long_text = "- fix(demo): " + "字" * (mod.CHANGELOG_MAX_CHARS + 20)
        ok_text = "- fix(demo): 简短摘要，详见 [复盘](../notes/incidents/" + "x" * 300 + ".md)"
        multiline = "- fix(demo): line1\n  line2\n  line3"
        (tmp_dir / "docs/changelog/2027-01.md").write_text(
            f"## 2027-01-01\n{long_text}\n{ok_text}\n\n{multiline}\n",
            encoding="utf-8",
        )
        c_issues = mod.check_changelog_lengths(["docs/changelog/2027-01.md"])
        check("拦截超长/超行 changelog，外链 URL 不计入可见长度",
              len(c_issues) == 2, c_issues)
    finally:
        mod.ROOT = old_root
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_repo_config() -> None:
    print("[2] 门禁接线")
    pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    check("pyproject.toml 启用 G004", '"G004"' in pyproject)
    check(".githooks/pre-commit 存在", (PROJECT_ROOT / ".githooks/pre-commit").is_file())
    check(".pre-commit-config.yaml 存在", (PROJECT_ROOT / ".pre-commit-config.yaml").is_file())
    wf = (PROJECT_ROOT / ".github/workflows/regression.yml").read_text(encoding="utf-8")
    check("CI regression.yml 接线 hygiene_check.py", "tools/hygiene_check.py" in wf)


def test_repo_clean(mod) -> None:
    print("[3] 当前仓库全量卫生检查")
    issues = mod.run_checks(staged=False, check_worktree_bak=False)
    check("全仓 tracked 文件通过 hygiene_check", not issues, issues[:10])


def main() -> int:
    mod = _load_hygiene()
    test_unit_rules(mod)
    test_repo_config()
    test_repo_clean(mod)
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
