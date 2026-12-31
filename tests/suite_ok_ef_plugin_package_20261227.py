# -*- coding: utf-8 -*-
"""ok-ef 插件化分发回归（2026-12-27，方案 C）。

背景：三份终末地自定义任务原来只存在于 ok-ef 的 `working/ok_tasks/`（裸 .py），
GameAuto 在周期流程前同步。改成 ok-script 插件包分发后，ok-ef 能按 GitHub Release
自动更新；但装插件与写裸 py 并存会让同一类名被加载两份，所以调度层要能识别
「已装同 id 插件」并跳过写入。

锁定：
1. 打包器 manifest 规则（file_name / version 可比较 / tasks=[模块,类名]）；
2. 打包产物结构：manifest.json + 声明的任务文件，回读自检通过；
3. 类名契约：manifest 里声明的类名与仓库任务源码里的类名、调度层 `-t` 用的一致；
4. 版本口径：`1.0.0` / `v1.0.0` / `2026.12.27` 可发，`2026-12-27` / `latest` 必须拒；
5. 方案 C 检测：装了 `ok_import/<id>/manifest.json` 就跳过写裸 py（返回插件目录），
   没装则照旧同步（内容相同不重写）。

跑法：.venv/Scripts/python.exe tests/suite_ok_ef_plugin_package_20261227.py
"""

import ast
import json
import sys
import tempfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))
sys.path.insert(0, str(PROJECT_ROOT / "tools" / "ok_ef_tasks"))

from sandbox_temp import install  # noqa: E402

install()

import game_auto.runtime.task_batch_runner as tbr  # noqa: E402

FAILURES = []
TASKS_DIR = PROJECT_ROOT / "tools" / "ok_ef_tasks"


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


def _load_builder():
    """按文件路径加载打包脚本（tools/ 不是包，直接 import 会撞名）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ok_ef_build_plugin", TASKS_DIR / "build_plugin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# 1. manifest 规则
# ---------------------------------------------------------------------------
def test_manifest_rules():
    print("== manifest 规则 ==")
    bp = _load_builder()
    manifest = bp.validate_manifest(bp.build_manifest("1.0.0"))
    check("默认 manifest 合法",
          manifest["file_name"] == bp.PLUGIN_ID
          and manifest["version"] == "1.0.0"
          and manifest["tasks"] == [list(t) for t in bp.DEFAULT_TASKS], manifest)
    check("包 id 与调度层常量一致", bp.PLUGIN_ID == tbr.OK_EF_PLUGIN_ID, (bp.PLUGIN_ID, tbr.OK_EF_PLUGIN_ID))

    for version in ("1.0.0", "v1.2.3", "2026.12.27", "2.0.0rc1"):
        good = True
        try:
            bp.validate_manifest(bp.build_manifest(version))
        except ValueError:
            good = False
        check(f"版本 {version} 可发", good)
    for version in ("2026-12-27", "latest", "", "1.0.0 测试"):
        rejected = False
        try:
            bp.validate_manifest(bp.build_manifest(version))
        except ValueError:
            rejected = True
        check(f"版本 {version!r} 被拒", rejected)

    for bad in (
        {"file_name": "bad/id", "script_name": "x", "version": "1.0.0", "tasks": []},
        {"file_name": "ok", "script_name": "x", "version": "1.0.0", "tasks": [["mod"]]},
        {"file_name": "ok", "script_name": "x", "version": "1.0.0", "tasks": [["mod", "not a class"]]},
        {"file_name": "ok", "script_name": 1, "version": "1.0.0", "tasks": []},
    ):
        rejected = False
        try:
            bp.validate_manifest(bad)
        except ValueError:
            rejected = True
        check(f"非法 manifest 被拒: {bad.get('file_name')}/{bad.get('tasks')}", rejected)


# ---------------------------------------------------------------------------
# 2. 打包与回读
# ---------------------------------------------------------------------------
def test_build_archive():
    print("== 打包与回读 ==")
    bp = _load_builder()
    tmp = Path(tempfile.mkdtemp(prefix="ga_okef_plugin_"))
    for module, _cls in bp.DEFAULT_TASKS:
        (tmp / f"{module}.py").write_text("# stub\nclass X:\n    pass\n", encoding="utf-8")
    for extra in bp.EXTRA_FILES:
        (tmp / extra).write_text("# stub\ndef install_login_guard():\n    return True\n", encoding="utf-8")
    archive = bp.build_plugin("1.0.0", source_dir=tmp, output_dir=tmp / "dist")
    check("产物命名 <id>-<version>.zip",
          archive.name == f"{bp.PLUGIN_ID}-1.0.0.zip" and archive.is_file(), str(archive))
    manifest = bp.inspect_plugin(archive)
    check("回读 manifest 合法", manifest["version"] == "1.0.0", manifest)
    import zipfile

    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
    check("包内含 manifest.json 与声明的任务文件",
          names == {"manifest.json"} | {f"{m}.py" for m, _ in bp.DEFAULT_TASKS} | set(bp.EXTRA_FILES),
          names)
    check("包内带登录页兜底模块（周年庆典月卡）",
          bp.EXTRA_FILES == ("endfield_login_guard.py",)
          and "endfield_login_guard.py" in names
          and (TASKS_DIR / "endfield_login_guard.py").is_file(),
          (bp.EXTRA_FILES, names))

    missing_ok = False
    try:
        bp.build_plugin("1.0.0", source_dir=tmp, output_dir=tmp / "dist2",
                        tasks=[["no_such_module", "NoSuchTask"]])
    except FileNotFoundError:
        missing_ok = True
    check("缺源码时拒绝打包", missing_ok)

    rc_ok = bp.main(["--version", "1.1.0", "--source-dir", str(tmp),
                     "--output-dir", str(tmp / "dist3"), "--check-only"])
    check("--check-only 通过返回 0", rc_ok == 0, rc_ok)
    rc_bad = bp.main(["--version", "2026-12-27", "--source-dir", str(tmp)])
    check("非法版本 CLI 返回 1", rc_bad == 1, rc_bad)


# ---------------------------------------------------------------------------
# 3. 与真实任务的契约
# ---------------------------------------------------------------------------
def test_task_contract():
    print("== 插件任务与仓库源码契约 ==")
    bp = _load_builder()

    def classes_of(path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        return {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}

    for module, cls_name in bp.DEFAULT_TASKS:
        source = TASKS_DIR / f"{module}.py"
        check(f"{module}.py 存在", source.is_file(), str(source))
        if source.is_file():
            check(f"{module}.py 定义了 {cls_name}", cls_name in classes_of(source))
    check("manifest 声明的任务都来自仓库目录",
          {module for module, _ in bp.DEFAULT_TASKS}
          == {"material_dispatch_buy_all_task", "war_echo_both_task"},
          bp.DEFAULT_TASKS)
    check("月咒轴默认不进包（需 --with-moon-axis）",
          bp.MOON_AXIS_TASK not in bp.DEFAULT_TASKS
          and bp.MOON_AXIS_TASK in bp._task_list(with_moon_axis=True))


# ---------------------------------------------------------------------------
# 4. 方案 C：装了插件就跳过写裸 py
# ---------------------------------------------------------------------------
def test_plugin_detection_skips_sync():
    print("== 方案 C：已装插件则跳过写裸 py ==")
    root = Path(tempfile.mkdtemp(prefix="ga_okef_install_"))
    plugin_folder = root / "data" / "apps" / "ok-ef" / "working" / "ok_import" / tbr.OK_EF_PLUGIN_ID
    source = TASKS_DIR / "material_dispatch_buy_all_task.py"
    target = root / "data" / "apps" / "ok-ef" / "working" / "ok_tasks" / source.name

    check("未装插件 → 检测为空", tbr._ok_ef_plugin_folder(root) is None)

    plugin_folder.mkdir(parents=True)
    (plugin_folder / "manifest.json").write_text(
        json.dumps({"file_name": tbr.OK_EF_PLUGIN_ID, "script_name": "x", "version": "1.0.0"}),
        encoding="utf-8",
    )
    check("装了插件 → 检测到目录", tbr._ok_ef_plugin_folder(root) == plugin_folder)

    got = tbr._ensure_ok_ef_material_dispatch_task(
        "ArknightsEndfield", None, source=source, install_root=root)
    check("已装插件 → 返回插件目录", got == plugin_folder, str(got))
    check("已装插件 → 不写裸 py", not target.is_file(), str(target))

    # 插件目录在但 manifest 坏/包 id 不符 → 视为没装，照旧同步
    (plugin_folder / "manifest.json").write_text("{ not json", encoding="utf-8")
    check("manifest 坏 → 视为没装", tbr._ok_ef_plugin_folder(root) is None)
    plugin_folder.joinpath("manifest.json").write_text(
        json.dumps({"file_name": "someone_else"}), encoding="utf-8")
    check("包 id 不符 → 视为没装", tbr._ok_ef_plugin_folder(root) is None)

    got2 = tbr._ensure_ok_ef_material_dispatch_task(
        "ArknightsEndfield", None, source=source, install_root=root)
    check("未装插件 → 照旧写入 ok_tasks", got2 == target and target.is_file(), str(got2))
    first = target.stat().st_mtime_ns
    got3 = tbr._ensure_ok_ef_material_dispatch_task(
        "ArknightsEndfield", None, source=source, install_root=root)
    check("内容相同不重写", got3 == target and target.stat().st_mtime_ns == first)


# ---------------------------------------------------------------------------
# 5. 发版流水线（方案 D：GitHub Actions，本机零凭据）
# ---------------------------------------------------------------------------
def test_release_workflow():
    print("== 发版流水线 ==")
    workflow = PROJECT_ROOT / ".github" / "workflows" / "okef-plugin-release.yml"
    check("workflow 文件存在", workflow.is_file(), str(workflow))
    if not workflow.is_file():
        return
    text = workflow.read_text(encoding="utf-8")
    check("打 tag 触发（v*）", 'tags:' in text and '- "v*"' in text, text[:200])
    check("发版用仓库自带 GITHUB_TOKEN（contents: write）",
          "contents: write" in text, "")
    check("出包调用打包脚本", "tools/ok_ef_tasks/build_plugin.py --version" in text, "")
    check("上传 dist/*.zip", "files: dist/*.zip" in text, "")
    check("用 action-gh-release 建 release", "softprops/action-gh-release" in text, "")
    check("预发布版本标 prerelease", "prerelease:" in text and "contains(" in text, "")
    check("产物留档 artifact", "actions/upload-artifact" in text, "")
    check("版本号从 tag 去 v 前缀", "-replace '^[vV]'" in text, "")


def main():
    test_manifest_rules()
    test_build_archive()
    test_task_contract()
    test_plugin_detection_skips_sync()
    test_release_workflow()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
