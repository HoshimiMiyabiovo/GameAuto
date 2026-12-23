# -*- coding: utf-8 -*-
"""绝区零启动方案回归（OneDragonDirect 直连 + OneDragonBat 退役）。

背景：2026-11-07 把 ZZZ 日常一条龙从 ScriptChainer 中间壳改为直拉
OneDragon-Launcher.exe -o -c（OneDragon 原生 CLI 一条龙模式）。首次只改了
本机 app_config.json（gitignore 不入库），换机 clone 后 games/zzz.py 的
default_app 模板里没有这个选项 → GUI 下拉只有 Bat/ScriptChainer 两项，
左右脑不一致。本 suite 锁住「模板层也有 OneDragonDirect」，防回退。

2026-12-12 补：OneDragonBat 自直连上线后无人使用、launcher 一直为空，
却仍被路径配置向导按必填项列出（只差它一项，永远显示 10/11）。模板删除该项，
配置加载/保存时再按 GameProfile.retired_launcher_options 剔除老配置里的
空路径项；用户真填过 bat 路径的保留。

覆盖：
1. games/zzz.py default_app 模板含 OneDragonDirect，且不再含 OneDragonBat；
   结构完整（type=normal、params=[-o,-c]、script_process_name=pythonw.exe）；
2. pythonw.exe 在 automation_controller.WRAPPER_PROCESS_NAMES（收尾按包装器
   处理，不误杀其他 pythonw）；
3. -o / -c 是 OneDragon 原生参数（exe_launcher.py 的 argparse 定义；
   仅设 GAMEAUTO_ONEDRAGON_SRC=<OneDragon 根目录> 时核对第三方源码，否则 SKIP）；
4. manager.load() 加载合成旧配置：空路径 Bat 被剔除、填过路径的保留
   （不读本机 app_config.json，配置内容不参与回归断言）；
5. 退役清理只删空路径项，同步清 discovery 缓存，且幂等；
6. apply_runtime_config 给旧配置补回 Direct，同时收敛退役项；
7. 路径配置向导不再输出 OneDragon Bat 行（无 PySide6 时 SKIP）。

跑法：.venv\\Scripts\\python.exe tests\\suite_zzz_direct_launcher_20261107.py
"""

import copy
import json
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def test_template_has_direct_option():
    print("[1] games/zzz.py default_app 模板含 OneDragonDirect、不含退役 Bat")
    from game_auto.games.zzz import PROFILE

    opts = {o["name"]: o for o in PROFILE.default_app["launcher_options"]}
    check("模板不含已退役 OneDragonBat", "OneDragonBat" not in opts, list(opts))
    check("模板含 OneDragonScriptChainer（保留）", "OneDragonScriptChainer" in opts)
    check("模板含 OneDragonDirect", "OneDragonDirect" in opts, list(opts))
    if "OneDragonDirect" not in opts:
        return
    d = opts["OneDragonDirect"]
    check("Direct type=normal", d.get("type") == "normal", d.get("type"))
    check("Direct params=[-o, -c]", d.get("launcher_params") == ["-o", "-c"],
          d.get("launcher_params"))
    check("Direct script_process_name=pythonw.exe",
          d.get("script_process_name") == "pythonw.exe", d.get("script_process_name"))


def test_pythonw_is_wrapper():
    print("[2] pythonw.exe 是包装器进程（收尾不按名误杀）")
    from game_auto.runtime.automation_controller import WRAPPER_PROCESS_NAMES

    check("pythonw.exe ∈ WRAPPER_PROCESS_NAMES", "pythonw.exe" in WRAPPER_PROCESS_NAMES,
          sorted(WRAPPER_PROCESS_NAMES))


def test_onedragon_native_args():
    print("[3] -o / -c 是 OneDragon 原生 CLI 参数")
    src_root = os.environ.get("GAMEAUTO_ONEDRAGON_SRC", "").strip()
    if not src_root:
        print("  SKIP 未设置 GAMEAUTO_ONEDRAGON_SRC（第三方源码目录，非本仓库契约）")
        return
    root = Path(src_root) / "src" / "one_dragon" / "launcher"
    exe_launcher = root / "exe_launcher.py"
    launcher_base = root / "launcher_base.py"
    if not exe_launcher.exists() or not launcher_base.exists():
        print(f"  SKIP 该目录下无 OneDragon 源码: {root}")
        return
    text = (exe_launcher.read_text(encoding="utf-8")
            + launcher_base.read_text(encoding="utf-8"))
    check("exe_launcher 定义 -o/--onedragon", '"--onedragon"' in text and '"-o"' in text)
    check("launcher_base 定义 -c/--close-game", '"--close-game"' in text and '"-c"' in text)


def test_local_config_loads_without_retired_option():
    print("[4] manager.load() 加载合成旧配置（空路径 Bat 被剔除，不读本机配置）")
    from game_auto.settings import manager as cm

    orig_file = cm._CONFIG_FILE
    orig_cache = cm._cache
    fd, tmp_name = tempfile.mkstemp(prefix="ga_zzz_direct_", suffix=".json")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(json.dumps({
            "apps": {
                "ZenlessZoneZero": {
                    "launcher_options": [
                        {"name": "OneDragonBat", "launcher": "", "launcher_params": []},
                        {"name": "OneDragonScriptChainer",
                         "launcher": r"E:\labs\chain\Runner.exe",
                         "launcher_params": ["--chain", "1"]},
                    ],
                }
            }
        }, ensure_ascii=False), encoding="utf-8")
        cm._CONFIG_FILE = tmp_path
        cm._cache = None
        cfg = cm.load(force=True)
    finally:
        cm._CONFIG_FILE = orig_file
        cm._cache = orig_cache
        try:
            tmp_path.unlink()
        except OSError:
            pass

    z = (cfg.get("apps") or {}).get("ZenlessZoneZero") or {}
    opts = z.get("launcher_options") or []
    names = [o.get("name") for o in opts]
    check("空路径 OneDragonBat 被剔除", "OneDragonBat" not in names, names)
    chain = next((o for o in opts if o.get("name") == "OneDragonScriptChainer"), {})
    check("旧配置里填过的 Chainer 路径保留",
          chain.get("launcher") == r"E:\labs\chain\Runner.exe", chain.get("launcher"))


def test_prune_only_empty_retired_options():
    print("[5] 退役清理：空路径剔除、填过路径保留、缓存同步")
    from game_auto.settings import manager as cm
    from game_auto.settings.defaults import prune_retired_launcher_options

    cfg = copy.deepcopy(cm._default_config())
    z = cfg["apps"]["ZenlessZoneZero"]
    z["launcher_options"] = [
        {"name": "OneDragonBat", "launcher": "", "launcher_params": []},
        {"name": "OneDragonScriptChainer", "launcher": r"E:\labs\chain\Runner.exe",
         "launcher_params": ["--chain", "1"]},
    ]
    z["_discovery"] = {
        "launcher_options": {
            "OneDragonBat": {"launcher": ""},
            "OneDragonScriptChainer": {"launcher": r"E:\labs\chain\Runner.exe"},
        }
    }
    changed = prune_retired_launcher_options(cfg)
    names = [o["name"] for o in z["launcher_options"]]
    check("空路径 Bat 被剔除", changed and "OneDragonBat" not in names, names)
    check("Chainer 保留", names == ["OneDragonScriptChainer"], names)
    check("Bat 的 discovery 缓存清掉",
          "OneDragonBat" not in z["_discovery"]["launcher_options"],
          z["_discovery"]["launcher_options"])
    check("Chainer 的 discovery 缓存保留",
          "OneDragonScriptChainer" in z["_discovery"]["launcher_options"])
    check("幂等（再跑无改动）", prune_retired_launcher_options(cfg) is False)

    cfg2 = copy.deepcopy(cm._default_config())
    z2 = cfg2["apps"]["ZenlessZoneZero"]
    z2["launcher_options"] = [
        {"name": "OneDragonBat", "launcher": r"E:\labs\onedragon.bat", "launcher_params": []},
    ]
    changed2 = prune_retired_launcher_options(cfg2)
    check("填过路径的 Bat 保留",
          not changed2 and [o["name"] for o in z2["launcher_options"]] == ["OneDragonBat"],
          z2["launcher_options"])


def test_apply_runtime_config_backfills_new_options():
    print("[6] apply_runtime_config 给旧配置补回 Direct 并收敛退役项")
    from game_auto.settings import apply_runtime_config, refresh_runtime_config
    from game_auto.settings import manager as cm

    old_cfg = copy.deepcopy(cm._default_config())
    old_cfg["apps"]["ZenlessZoneZero"]["launcher_options"] = [
        {"name": "OneDragonBat", "launcher": "", "launcher_params": []},
        {"name": "OneDragonScriptChainer", "launcher": r"E:\labs\chain\Runner.exe",
         "launcher_params": ["--chain", "1"]},
    ]
    merged = cm._merge_defaults(cm._default_config(), old_cfg)
    merged_names = [o["name"] for o in merged["apps"]["ZenlessZoneZero"]["launcher_options"]]
    check("裸 _merge_defaults 会丢 Direct（复现盲区）",
          "OneDragonDirect" not in merged_names, merged_names)

    try:
        runtime = apply_runtime_config(old_cfg)
        opts = runtime["apps"]["ZenlessZoneZero"]["launcher_options"]
        names = [o["name"] for o in opts]
        check("补回 OneDragonDirect", "OneDragonDirect" in names, names)
        check("空路径 Bat 被剔除", "OneDragonBat" not in names, names)
        chain = next(o for o in opts if o["name"] == "OneDragonScriptChainer")
        check("旧路径保留（不被模板空 launcher 覆盖）",
              chain.get("launcher") == r"E:\labs\chain\Runner.exe", chain.get("launcher"))
    finally:
        # apply_runtime_config 会原地替换全局 APPS，测完恢复本机配置
        refresh_runtime_config(force=True)


def test_setup_wizard_hides_retired_option():
    print("[7] 路径配置向导不再输出 OneDragonBat")
    try:
        from game_auto.ui.bridge_views.setup import SetupWizardView
    except ImportError as exc:
        print(f"  SKIP 没有 PySide6（{exc}）")
        return
    items = json.loads(SetupWizardView().getSetupItems())
    zzz = [it for it in items if it.get("app_key") == "ZenlessZoneZero"]
    labels = [it.get("label") for it in zzz]
    check("向导含直连方案", "OneDragon 一条龙（直连）" in labels, labels)
    check("向导不含 Bat", "OneDragon Bat" not in labels, labels)


def main():
    test_template_has_direct_option()
    test_pythonw_is_wrapper()
    test_onedragon_native_args()
    test_local_config_loads_without_retired_option()
    test_prune_only_empty_retired_options()
    test_apply_runtime_config_backfills_new_options()
    test_setup_wizard_hides_retired_option()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
