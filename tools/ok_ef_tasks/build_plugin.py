# -*- coding: utf-8 -*-
"""把仓库内 ok-ef 自定义任务打成 ok-script 插件包（2026-12-27，方案 C）。

为什么要有这个脚本：三份自定义任务原来只躺在 ok-ef 的 `working/ok_tasks/`（裸 .py），
改成插件分发后 ok-ef 能自己按 GitHub Release 比对版本、自动提示更新，别人也能用同一个
安装入口（插件页填仓库地址）装上。仓库仍是唯一源码真相，`GameAuto` 调度层在开跑前
照旧可直接写裸 py——但装了同 id 插件就跳过（见 runtime/task_batch_runner.py 的
`_ok_ef_plugin_folder`），否则同一类名会被加载两份。

包格式（对齐 ok-script 的 ok/core/script_packager.py + ok/core/plugins.py）：

    gameauto_endfield-<version>.zip
    ├── manifest.json    {"file_name": "gameauto_endfield",
    │                     "script_name": "GameAuto 终末地扩展",
    │                     "version": "<version>",
    │                     "tasks": [["<模块>", "<类名>"], ...]}
    ├── material_dispatch_buy_all_task.py
    └── war_echo_both_task.py

- `file_name` 是包 id（也是解包目录 `working/ok_import/<id>/` 的名字），必须是合法标识符；
- `tasks` 每项是 `[模块名, 类名]`，模块名可带点、类名必须是标识符（ok-script 校验同款）；
- `version` 必须能被 ok/util/version.py 的 compare_versions 解析（`1.0.0` / `v1.0.0` /
  `2026.12.27` 可以，`2026-12-27` 不行——连字符会被当 pre/post 分隔符）；
- 资产名以 `.zip` 或 `.okscript` 结尾，发布在 GitHub Release 上，ok-ef 用匿名 GET 拉取，
  **所以仓库必须公开**。

用法：

    python tools/ok_ef_tasks/build_plugin.py --version 1.0.0
    python tools/ok_ef_tasks/build_plugin.py --version 1.0.0 --output-dir dist
    python tools/ok_ef_tasks/build_plugin.py --version 1.0.0 --check-only

发布（走 GitHub Actions，不需要本机凭据 / gh）：

    git tag v1.0.0 && git push origin v1.0.0

推送 tag 后 `.github/workflows/okef-plugin-release.yml` 会重跑本脚本出包、回读校验 zip，
并建 GitHub Release 挂上资产（也可在 Actions 页 workflow_dispatch 手填 version）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Iterable, List, Sequence, Tuple

PLUGIN_ID = "gameauto_endfield"
SCRIPT_NAME = "GameAuto 终末地扩展"
MANIFEST_NAME = "manifest.json"

# 打进插件的任务：[[模块名, 类名]]。类名是 GameAuto 调度层 `-t <类名>` 的契约，改名会断。
DEFAULT_TASKS: Tuple[Tuple[str, str], ...] = (
    ("material_dispatch_buy_all_task", "MaterialDispatchBuyAllTask"),
    ("war_echo_both_task", "WarEchoBothTask"),
)
# 可选任务：文件不在本目录时打包会直接报错，故默认不打包，确认要发版时再 --with-moon-axis。
MOON_AXIS_TASK = ("moon_axis_task", "MoonAxisTask")
# 任务模块依赖的辅助文件（不是任务入口，不进 manifest.tasks）：
# endfield_login_guard.py 给 GameFlowMixin.is_main 装「周年庆典月卡」登录页兜底，
# 由 war_echo_both_task / material_dispatch_buy_all_task 在 import 时调用。
EXTRA_FILES: Tuple[str, ...] = ("endfield_login_guard.py",)

PACKAGE_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
# 与 ok/util/version.py 的 _VERSION 同构的宽松校验：只判断「会不会被 compare_versions 拒」，
# 不做完整排序；宁可提前报错，也不发一个 ok-ef 判不出新旧的 tag。
VERSION_RE = re.compile(
    r"^v?(?:(?P<epoch>[0-9]+)!)?"
    r"(?P<release>[0-9]+(?:\.[0-9]+)*)"
    r"(?:[-_.]?(?P<pre>alpha|beta|preview|pre|rc|a|b|c)[-_.]?(?P<pre_number>[0-9]+)?)?"
    r"(?:(?:-(?P<post_number>[0-9]+))|"
    r"(?:[-_.]?(?P<post>post|rev|r)[-_.]?(?P<post_label_number>[0-9]+)?))?"
    r"(?:[-_.]?(?P<dev>dev)[-_.]?(?P<dev_number>[0-9]+)?)?"
    r"(?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?$",
    re.IGNORECASE | re.ASCII,
)


def _task_list(with_moon_axis: bool = False) -> List[Tuple[str, str]]:
    tasks = list(DEFAULT_TASKS)
    if with_moon_axis:
        tasks.append(MOON_AXIS_TASK)
    return tasks


def build_manifest(
    version: str,
    plugin_id: str = PLUGIN_ID,
    script_name: str = SCRIPT_NAME,
    tasks: Sequence[Sequence[str]] = DEFAULT_TASKS,
) -> dict:
    """构造 manifest.json 内容（不碰文件系统，便于单测）。"""
    return {
        "file_name": plugin_id,
        "script_name": script_name,
        "version": version,
        "tasks": [list(task) for task in tasks],
    }


def validate_manifest(manifest: dict) -> dict:
    """按 ok-script `validate_plugin_manifest` 的规则校验，非法抛 ValueError。

    与上游的三条硬规则一致：file_name 合法、version 可比较、tasks 每项是 [模块, 类名]。
    """
    if not isinstance(manifest, dict):
        raise ValueError("manifest 必须是对象")
    plugin_id = manifest.get("file_name")
    if not isinstance(plugin_id, str) or not PACKAGE_ID_RE.match(plugin_id):
        raise ValueError(f"manifest.file_name 非法: {plugin_id!r}")
    for field in ("script_name", "version"):
        if not isinstance(manifest.get(field), str):
            raise ValueError(f"manifest.{field} 必须是字符串")
    if not VERSION_RE.match(manifest["version"].strip()):
        raise ValueError(
            f"manifest.version 无法被 ok-ef compare_versions 解析: {manifest['version']!r}"
            "（用 1.0.0 / v1.0.0 / 2026.12.27 这类，别用 2026-12-27）"
        )
    tasks = manifest.get("tasks")
    if not isinstance(tasks, list):
        raise ValueError("manifest.tasks 必须是列表")
    for entry in tasks:
        if (
            not isinstance(entry, (list, tuple))
            or len(entry) != 2
            or not all(isinstance(part, str) for part in entry)
            or not all(part.isidentifier() for part in entry[0].split("."))
            or not entry[1].isidentifier()
        ):
            raise ValueError(f"manifest.tasks 每项必须是 [模块名, 类名]: {entry!r}")
    return manifest


def build_plugin(
    version: str,
    source_dir: Path | None = None,
    output_dir: Path | None = None,
    plugin_id: str = PLUGIN_ID,
    tasks: Iterable[Sequence[str]] = DEFAULT_TASKS,
) -> Path:
    """把任务源码 + manifest 打成一个 zip，返回产物路径。"""
    source = Path(source_dir) if source_dir is not None else Path(__file__).resolve().parent
    out_dir = Path(output_dir) if output_dir is not None else source
    tasks = [list(task) for task in tasks]
    manifest = validate_manifest(build_manifest(version, plugin_id, SCRIPT_NAME, tasks))

    missing = [f"{module}.py" for module, _cls in tasks if not (source / f"{module}.py").is_file()]
    missing += [name for name in EXTRA_FILES if not (source / name).is_file()]
    if missing:
        raise FileNotFoundError(f"任务源码缺失，无法打包: {', '.join(missing)}")

    out_dir.mkdir(parents=True, exist_ok=True)
    archive = out_dir / f"{plugin_id}-{manifest['version']}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        for module, _cls in tasks:
            zf.write(source / f"{module}.py", arcname=f"{module}.py")
        for name in EXTRA_FILES:
            zf.write(source / name, arcname=name)
    return archive


def inspect_plugin(archive: Path) -> dict:
    """回读 zip 校验：manifest 合法、声明的任务文件都在包里（发版前一键自检）。"""
    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        if MANIFEST_NAME not in names:
            raise ValueError(f"包里没有 {MANIFEST_NAME}")
        manifest = validate_manifest(json.loads(zf.read(MANIFEST_NAME).decode("utf-8")))
        missing = [f"{module}.py" for module, _cls in manifest["tasks"] if f"{module}.py" not in names]
        missing += [name for name in EXTRA_FILES if name not in names]
        if missing:
            raise ValueError(f"包里缺任务文件: {', '.join(missing)}")
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="打 ok-script 插件包（终末地扩展）")
    parser.add_argument("--version", required=True, help="插件版本，如 1.0.0 / v1.0.0 / 2026.12.27")
    parser.add_argument("--output-dir", default="", help="产物目录（默认与源码同目录）")
    parser.add_argument("--source-dir", default="", help="任务源码目录（默认本脚本所在目录）")
    parser.add_argument("--plugin-id", default=PLUGIN_ID, help=f"包 id（默认 {PLUGIN_ID}）")
    parser.add_argument(
        "--with-moon-axis",
        action="store_true",
        help="一并打包月咒轴战斗（需先把 moon_axis_task.py 收进本目录）",
    )
    parser.add_argument("--check-only", action="store_true", help="只校验不写包")
    args = parser.parse_args(argv)

    source = Path(args.source_dir) if args.source_dir else Path(__file__).resolve().parent
    out_dir = Path(args.output_dir) if args.output_dir else source
    tasks = _task_list(args.with_moon_axis)
    try:
        manifest = validate_manifest(
            build_manifest(args.version, args.plugin_id, SCRIPT_NAME, tasks)
        )
        if args.check_only:
            missing = [
                f"{module}.py" for module, _cls in manifest["tasks"]
                if not (source / f"{module}.py").is_file()
            ]
            missing += [name for name in EXTRA_FILES if not (source / name).is_file()]
            if missing:
                raise FileNotFoundError(f"任务源码缺失: {', '.join(missing)}")
            print(f"manifest OK: {json.dumps(manifest, ensure_ascii=False)}")
            return 0
        archive = build_plugin(args.version, source, out_dir, args.plugin_id, tasks)
        inspect_plugin(archive)
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    size_kb = archive.stat().st_size / 1024
    print(f"built {archive} ({size_kb:.1f} KB)")
    ver = manifest["version"].lstrip("v")
    print("next: git tag v%s && git push origin v%s  (Actions 自动建 release)" % (ver, ver))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
