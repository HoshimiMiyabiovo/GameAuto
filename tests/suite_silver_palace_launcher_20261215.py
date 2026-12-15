"""2026-12-15：白银之城启动器「开始游戏」接管（实机截图定标）。

背景：用户发来官方启动器就绪界面截图（1285x714，存档
data/artifacts/ref_silver_palace_launcher_20261215.png）：右下角金色按钮
「开始游戏」矩形 (988,551)-(1229,610)，onnxocr v6 文字框
(1083,566)-(1173,593) conf 1.00。此前档案只有启动配置、没有前置流程：
GameAuto 拉起 Launcher.exe 后没人点「开始游戏」，模块模式的游戏窗口检查
永远等不到 SilverPalaceClient-Win64-Shipping.exe。

本套件锁住：
1. 档案 default_app 接 prelaunch_flow=SilverPalaceLauncher，其余契约不回归；
2. flow_configs 双份（example + 本机存在时）配置一致且能过 schema 校验；
3. 模板资产裁区与参考截图匹配位置；
4. exe_from_app=SilverPalace 解析到 apps.SilverPalace.launcher；
5. 流程窗口用专属进程名 SilverPalaceLauncherCN.exe，不碰通用 launcher.exe。
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from PIL import Image  # noqa: E402

from game_auto.games.silver_palace import PROFILE  # noqa: E402
from game_auto.runtime import flow_config_schema as schema  # noqa: E402
from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402

FLOW_KEY = "SilverPalaceLauncher"
TEMPLATE_REL = r"assets/templates\白银之城-开始游戏.png"
TEMPLATE_PATH = PROJECT_ROOT / "assets" / "templates" / "白银之城-开始游戏.png"
REF_PATH = PROJECT_ROOT / "data" / "artifacts" / "ref_silver_palace_launcher_20261215.png"
GAME_EXE = "SilverPalaceClient-Win64-Shipping.exe"
LAUNCHER_UI_EXE = "SilverPalaceLauncherCN.exe"

FAILS = []
SKIPS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  PASS {name}" + (f"  [{extra}]" if extra else ""))
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {extra}")


def skip(name, reason):
    SKIPS.append(name)
    print(f"  SKIP {name} ({reason})")


def load_flows():
    example = json.loads((PROJECT_ROOT / "flow_configs.example.json").read_text(encoding="utf-8"))
    local_path = PROJECT_ROOT / "flow_configs.json"
    local = None
    if local_path.is_file():
        local = json.loads(local_path.read_text(encoding="utf-8"))
    return example, local


def test_profile():
    print("[1] SilverPalace 档案接线")
    app = PROFILE.default_app
    check("prelaunch_flow=SilverPalaceLauncher",
          app.get("prelaunch_flow") == FLOW_KEY, app.get("prelaunch_flow"))
    check("仍是 normal + ok-sp",
          app.get("type") == "normal" and app.get("script_name") == "ok-sp")
    check("cleanup_by_pid_only 仍开", app.get("cleanup_by_pid_only") is True)
    check("不设 script_starts_game", "script_starts_game" not in app)
    module = app.get("module_mode") or {}
    check("module_mode 默认仍关且 require_admin",
          module.get("enabled") is False and module.get("require_admin") is True)
    check("game 进程仍是 Shipping",
          (app.get("game") or {}).get("process_name") == GAME_EXE)


def test_flow_configs():
    print("[2] flow_configs 双份配置")
    example, local = load_flows()
    targets = [("example", example)]
    if local is None:
        skip("本地 flow_configs.json", "不存在（CI）")
    else:
        targets.append(("local", local))
    for label, flows in targets:
        cfg = flows.get(FLOW_KEY)
        check(f"{label}: 有 {FLOW_KEY}", isinstance(cfg, dict))
        if not isinstance(cfg, dict):
            continue
        check(f"{label}: enabled", cfg.get("enabled") is True)
        check(f"{label}: exe_from_app=SilverPalace",
              cfg.get("exe_from_app") == "SilverPalace", cfg.get("exe_from_app"))
        check(f"{label}: 窗口进程专属名",
              cfg.get("window_process_names") == [LAUNCHER_UI_EXE], cfg.get("window_process_names"))
        check(f"{label}: 不用通用 launcher.exe 名",
              "launcher.exe" not in [str(n).lower() for n in cfg.get("window_process_names") or []])
        check(f"{label}: 标题关键词命中白银之城",
              "白银之城" in (cfg.get("window_title_keywords") or []))
        check(f"{label}: 复用已开启动器", cfg.get("reuse_existing_window") is True)
        check(f"{label}: OCR 兜底开", cfg.get("enable_ocr_fallback") is True)
        check(f"{label}: 关闭不清启动器",
              cfg.get("close_process_on_finish") is False and cfg.get("close_process_on_fail") is False)
        steps = cfg.get("steps") or []
        check(f"{label}: 两步", len(steps) == 2, len(steps))
        if len(steps) >= 2:
            s0, s1 = steps[0], steps[1]
            check(f"{label}: 步骤1 click_template", s0.get("action") == "click_template")
            check(f"{label}: 步骤1 模板路径",
                  s0.get("template") == TEMPLATE_REL, s0.get("template"))
            check(f"{label}: 步骤1 target_text=开始游戏", s0.get("target_text") == "开始游戏")
            check(f"{label}: 步骤1 超时 180s×3",
                  s0.get("timeout_sec") == 180 and s0.get("max_attempts") == 3)
            check(f"{label}: 步骤2 wait_process 客户端",
                  s1.get("action") == "wait_process" and s1.get("process_name") == GAME_EXE)
            check(f"{label}: 步骤2 超时 900s", s1.get("timeout_sec") == 900)
        issues = schema.validate_flow_config(cfg, FLOW_KEY)
        errs = schema.errors(issues)
        check(f"{label}: schema 无 error", errs == [], " | ".join(str(i) for i in errs))
    if local is not None and isinstance(example.get(FLOW_KEY), dict):
        check("双份配置一致", example[FLOW_KEY] == local.get(FLOW_KEY))


def test_template():
    print("[3] 模板与 OCR 记忆")
    check("模板文件存在", TEMPLATE_PATH.is_file())
    if not TEMPLATE_PATH.is_file():
        return
    with Image.open(TEMPLATE_PATH) as im:
        check("模板尺寸 246x64", im.size == (246, 64), im.size)
    check("OCR 记忆登记",
          ffr.TEXT_TEMPLATE_OCR_MEMORY.get(TEMPLATE_PATH.name) == ("开始游戏",),
          ffr.TEXT_TEMPLATE_OCR_MEMORY.get(TEMPLATE_PATH.name))
    if not REF_PATH.is_file():
        skip("参考截图模板匹配", "data/artifacts 参考图不在（CI 或未存档）")
        return
    with Image.open(REF_PATH) as ref, Image.open(TEMPLATE_PATH) as tpl:
        pt = ffr._match_template_cv2_once(ref.convert("RGB"), tpl, [0.9, 0.86, 0.82])
    check("参考图命中模板", pt is not None)
    if pt is not None:
        check("命中中心 (1109,581)", abs(pt[0] - 1109) <= 2 and abs(pt[1] - 581) <= 2, pt)


def test_exe_resolution(probe_root):
    print("[4] exe_from_app=SilverPalace 解析")
    stub = probe_root / "Launcher.exe"
    stub.write_bytes(b"stub")
    with patch.dict("game_auto.settings.APPS", {"SilverPalace": {"launcher": str(stub)}}, clear=False):
        got = ffr._resolve_exe_path({"exe_from_app": "SilverPalace"}, FLOW_KEY)
    check("解析到 apps.SilverPalace.launcher", got == str(stub), got)

    logs = []

    class _Log:
        def warning(self, msg, *args, **kwargs):
            logs.append(str(msg) % args if args else str(msg))

        def info(self, msg, *args, **kwargs):
            logs.append(str(msg) % args if args else str(msg))

    with patch.dict("game_auto.settings.APPS", {"SilverPalace": {"launcher": ""}}, clear=False):
        got = ffr._resolve_exe_path({"exe_from_app": "SilverPalace"}, FLOW_KEY, _Log())
    check("未配置 launcher 返回 None", got is None, got)
    check("告警指向路径配置页", any("路径配置" in m for m in logs), logs)


def test_window_ownership():
    print("[5] 启动器窗口归属")
    with patch.object(ffr, "_process_name_of", return_value=LAUNCHER_UI_EXE.lower()):
        check("专属进程名不要求标题命中",
              ffr._is_window_owned(1, False, ["白银之城"]) is True)
    check("SilverPalaceLauncherCN 不在通用启动器名单",
          LAUNCHER_UI_EXE.lower() not in ffr.GENERIC_LAUNCHER_PROCESS_NAMES)


def main():
    probe_root = PROJECT_ROOT / ".temp" / "silver_palace_launcher_probe"
    if probe_root.exists():
        shutil.rmtree(probe_root, ignore_errors=True)
    probe_root.mkdir(parents=True, exist_ok=True)
    try:
        test_profile()
        test_flow_configs()
        test_template()
        test_exe_resolution(probe_root)
        test_window_ownership()
    finally:
        shutil.rmtree(probe_root, ignore_errors=True)
    summary = f"{len(FAILS)} failed, {len(SKIPS)} skipped" if FAILS else f"ALL PASS ({len(SKIPS)} skipped)"
    print(f"\n{'FAILED: ' + ', '.join(FAILS) if FAILS else summary}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
