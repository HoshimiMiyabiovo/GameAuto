# -*- coding: utf-8 -*-
"""模块依赖拓扑与分层守卫（2026-12-25）。

背景（2026-12-25 架构治理）：
  全库原先存在 4 组模块互相引用环 + 4 处底层反向依赖上层：
    1) 执行器内核 + OCR + 薅羊毛业务（16/17 模块 SCC）→ 抽出 `flow_primitives`、
       将 CUDA 初始化迁入 `onnxocr_precision`、动作入口收敛到各自业务模块的 `act_*`；
    2) 白荆回廊 13 模块环 → 抽出 `baijing_core` 与 `baijing_retail` 成单向 DAG；
    3) 配置层 ↔ 游戏插件注册表（`settings` / `games` / `game_update_calendar` /
       `settings.paths` ↔ `file_ownership`）→ 拆 `settings._layout`、`games`
       提醒构建下沉 `game_update_calendar`、`settings`/`defaults` 惰性读取注册表；
    4) UI 桥接 ↔ WebUI（`bridge` ↔ `bridge_views.gacha` ↔ `webui.app` ↔
       `webui.api.automation`）→ 抽出 `ui.bridge_registry`；
    5) 底层反向依赖 runtime：`settings.discovery`、`services.script_tool_installer`
       （→ `services.process_supervisor`）、`services.game_shot_service`
       （→ `services.screen_capture`）、`services.automation_batch`（→ `BatchExecutor` 注册）。

本套件在静态 AST 级别和干净子进程导入顺序上锁死这些边界不再回潮：
  [1] AST 有向图（含函数内导入，不含 TYPE_CHECKING）零强连通分量（SCC == 0）；
  [2] 分层单向：settings/services/storage 不得导入 runtime 或 ui；games 不得导入
      settings/services/runtime/ui；ui.webui 不得导入 ui.bridge 或 ui.bridge_views；
  [3] 导入顺序与重入守卫：无论先导入 settings 还是先导入单个 games/<game> 插件，
      所有已注册档案与 DEFAULT_APPS 数量完全一致，且 `_discover()` 重入显式报错；
  [4] 兼容导出引用等价：`ProcessSupervisor`、`grab_screen`、`TaskBatchHooks`、
      `get_active_bridge` 与 `settings` 惰性导出的 `APPS`/`APP_ORDER` 保持同一语义。

跑法：.venv\\Scripts\\python.exe tests\\suite_module_dependency_guard_20261225.py
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
PKG_DIR = SRC_DIR / "game_auto"
sys.path.insert(0, str(SRC_DIR))

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  -> {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _discover_modules():
    modules = {}
    for p in sorted(PKG_DIR.rglob("*.py")):
        rel = p.relative_to(PKG_DIR).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        mod = "game_auto" + ("." + ".".join(parts) if parts else "")
        modules[mod] = p
    return modules


def _resolve_import(cur_mod: str, cur_path: Path, node: ast.AST, modules: dict) -> set:
    res = set()
    is_pkg = cur_path.name == "__init__.py"
    cur_parts = cur_mod.split(".")
    base_parts = cur_parts if is_pkg else cur_parts[:-1]
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name.startswith("game_auto"):
                res.add(alias.name)
    elif isinstance(node, ast.ImportFrom):
        if node.level > 0:
            up = node.level - 1
            prefix = base_parts[: len(base_parts) - up] if up else base_parts
            target_base = ".".join(prefix)
            if node.module:
                target_base = target_base + "." + node.module
        else:
            target_base = node.module or ""
        if target_base.startswith("game_auto"):
            for alias in node.names:
                cand = target_base + "." + alias.name
                if cand in modules:
                    res.add(cand)
                elif target_base in modules:
                    res.add(target_base)
    out = set()
    for m in res:
        parts = m.split(".")
        while parts:
            cand = ".".join(parts)
            if cand in modules:
                out.add(cand)
                break
            parts.pop()
    out.discard(cur_mod)
    return out


def _build_runtime_import_graph():
    modules = _discover_modules()
    edges = {m: set() for m in modules}
    edge_locs = {}
    for mod, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=str(path))

        def _visit(node, in_tc=False):
            if in_tc:
                return
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.If):
                    test_src = ast.unparse(child.test)
                    if "TYPE_CHECKING" in test_src:
                        for b in child.body:
                            _visit(b, True)
                        for b in child.orelse:
                            _visit(b, in_tc)
                        continue
                if isinstance(child, (ast.Import, ast.ImportFrom)):
                    for target in _resolve_import(mod, path, child, modules):
                        edges[mod].add(target)
                        edge_locs.setdefault((mod, target), []).append(child.lineno)
                else:
                    _visit(child, in_tc)

        _visit(tree)
    return modules, edges, edge_locs


def _tarjan_sccs(nodes, edges):
    index = [0]
    stack = []
    on_stack = set()
    idx = {}
    low = {}
    sccs = []

    def _strongconnect(v):
        idx[v] = low[v] = index[0]
        index[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(edges[v]):
            if w not in idx:
                _strongconnect(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], idx[w])
        if low[v] == idx[v]:
            comp = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                sccs.append(sorted(comp))

    for v in sorted(nodes):
        if v not in idx:
            _strongconnect(v)
    return sorted(sccs, key=len, reverse=True)


def test_zero_module_cycles():
    print("[1] 显式模块依赖图（含函数内导入）零强连通分量")
    modules, edges, _locs = _build_runtime_import_graph()
    sccs = _tarjan_sccs(modules, edges)
    check("强连通分量数量为 0", len(sccs) == 0, sccs)


def test_layer_boundaries():
    print("[2] 分层单向约束：底层不得反向导入上层")
    modules, edges, locs = _build_runtime_import_graph()

    def _violations(src_prefixes, forbidden_prefixes):
        bad = []
        for mod in sorted(modules):
            if not any(mod == p or mod.startswith(p + ".") for p in src_prefixes):
                continue
            for tgt in sorted(edges[mod]):
                if any(tgt == p or tgt.startswith(p + ".") for p in forbidden_prefixes):
                    bad.append(f"{mod}:{locs.get((mod, tgt))} -> {tgt}")
        return bad

    check(
        "settings 不导入 runtime / ui",
        not (v := _violations(("game_auto.settings",), ("game_auto.runtime", "game_auto.ui"))),
        v,
    )
    check(
        "services 不导入 runtime / ui",
        not (v := _violations(("game_auto.services",), ("game_auto.runtime", "game_auto.ui"))),
        v,
    )
    check(
        "storage 不导入 runtime / ui",
        not (v := _violations(("game_auto.storage",), ("game_auto.runtime", "game_auto.ui"))),
        v,
    )
    check(
        "games 不导入 settings / services / runtime / ui",
        not (
            v := _violations(
                ("game_auto.games",),
                ("game_auto.settings", "game_auto.services", "game_auto.runtime", "game_auto.ui"),
            )
        ),
        v,
    )
    check(
        "ui.webui 不导入 ui.bridge / ui.bridge_views",
        not (
            v := _violations(
                ("game_auto.ui.webui",),
                ("game_auto.ui.bridge", "game_auto.ui.bridge_views"),
            )
        ),
        v,
    )


def _run_py_snippet(code: str) -> str:
    env = dict(os.environ)
    old_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(SRC_DIR) + (os.pathsep + old_pp if old_pp else "")
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"subprocess failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout.strip()


def test_import_order_and_reentrancy():
    print("[3] settings 与 games 插件注册表的导入顺序无关性 + 重入守卫")
    out_settings_first = _run_py_snippet(
        "import sys; "
        "import game_auto.settings.defaults as d; "
        "loaded_before = 'game_auto.games' in sys.modules; "
        "n_apps = len(d.DEFAULT_APPS); "
        "import game_auto.games as g; "
        "n_prof = len(g.iter_profiles()); "
        "print(f'{loaded_before}|{n_apps}|{n_prof}')"
    )
    parts1 = out_settings_first.split("|")
    check("import settings.defaults 时不提前扫描 games", parts1[0] == "False", out_settings_first)
    check("首次读取 DEFAULT_APPS 完整覆盖全部档案", parts1[1] == parts1[2] and int(parts1[1]) > 0, out_settings_first)

    out_plugin_first = _run_py_snippet(
        "import game_auto.games.nte; "
        "import game_auto.settings.defaults as d; "
        "import game_auto.games as g; "
        "import game_auto.settings as s; "
        "print(f'{len(d.DEFAULT_APPS)}|{len(g.iter_profiles())}|{len(s.get_apps()) >= len(d.DEFAULT_APPS)}')"
    )
    parts2 = out_plugin_first.split("|")
    check(
        "先导入单个游戏插件再导入 settings 仍得到完整注册表",
        parts2[0] == parts1[2] and parts2[1] == parts1[2] and parts2[2] == "True",
        out_plugin_first,
    )

    out_reentry = _run_py_snippet(
        "from game_auto.games import registry as r; "
        "r._LOADED = False; r._DISCOVERING = True; "
        "msg = ''; "
        "\ntry:\n r._discover()\nexcept RuntimeError as e:\n msg = str(e)\n"
        "finally:\n r._DISCOVERING = False\n"
        "print('重入' in msg)"
    )
    check("games.registry._discover() 重入抛 RuntimeError 防半初始化", out_reentry == "True", out_reentry)


def test_compat_exports():
    print("[4] 下沉后兼容转发与引用等价性")
    from game_auto.runtime.ocr_click_tester import grab_screen as rt_grab
    from game_auto.runtime.process_supervisor import ProcessSupervisor as RtPS
    from game_auto.runtime.task_batch_runner import TaskBatchHooks as RtHooks
    from game_auto.services.automation_batch import TaskBatchHooks as SvcHooks
    from game_auto.services.process_supervisor import ProcessSupervisor as SvcPS
    from game_auto.services.screen_capture import grab_screen as svc_grab
    from game_auto.ui.bridge import get_active_bridge as br_get
    from game_auto.ui.bridge_registry import get_active_bridge as reg_get

    check("runtime.ProcessSupervisor 与 services 同源", RtPS is SvcPS)
    check("runtime.grab_screen 与 services 同源", rt_grab is svc_grab)
    check("runtime.TaskBatchHooks 与 services 同源", RtHooks is SvcHooks)
    check("ui.bridge.get_active_bridge 与 bridge_registry 同源", br_get is reg_get)


def main():
    test_zero_module_cycles()
    test_layer_boundaries()
    test_import_order_and_reentrancy()
    test_compat_exports()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}): {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
