# -*- coding: utf-8 -*-
"""TeleAgent 每日签到回归（2026-11-14）。

背景：TeleAgent（电信星辰超级智能体，Electron，F:\\Program Files\\teleagent）
每日可领 100 积分。定案：并入薅羊毛集合调度（WOOL_FLOW_KEYS 追加）、
跑完关进程、入口「点击左下角头像/用户名」进用户面板（面板含积分福利社块）。
两张截图实测两态：未领 = 面板内「立即领取 >」；已领 = 「今日已领 ✓ +
已领 N 天/累计 100积分」。TeleAgent 无本地领取日志 → 成败核验 OCR
「今日已领」fail-closed（MINIMAX 弃假阳性模板同款思路）。

本套件锁：
[1] 接线锁：WOOL_FLOW_KEYS 含 TELEAGENT（GUI 薅羊毛页 / WebUI /flows /
    WoolFlow 集合全自动获得）、两处显示名 meta、WoolFlow friendly_note、
    本机 flow_exe_paths 路径映射（存在才查）。

（2026-12-10 定案：flow_configs 属运行时可改数据，套件不再对步骤名/键值/
双份配置漂移做断言；原 [1] flow_configs 静态断言整段移除。）

2026-12-01 追加（#589 实锤）：月初登录弹「积分到账 3000 积分 / 月度积分赠礼 已到账」整屏模态，
遮罩吃掉点 user_ 的点击、面板从未打开，步骤 5/6 找不到字整条失败。修法 = 独立一步「关闭积分
到账弹窗」（只点「开心收下」，optional 12s，刻意不配区域闸：按钮在窗口正中）+ 等主界面/等用户
面板配 dismiss_texts，等待途中命中就点掉再继续等（不算步骤命中、不吃重试）。

2026-12-08 追加（#719 实锤）：更新弹窗「检测到当前有可更新版本，是否更新？」在主界面就绪约
17s 后才弹，晚于步骤 2 的 3s 窗口，且正好盖住左下角 user_——步骤 4 的扫描区只剩弹窗三行字，
两轮都找不到 user_ 整条失败。修法 = 步骤 4 也配 dismiss_texts「忽略」（本步区域已覆盖该按钮），
等待途中先点掉弹窗再继续找 user_；仍只忽略不更新。（该配置断言已按 2026-12-10 口径移除。）

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_teleagent_sign_20261114.py -q
（经 tests/test_suites.py 子进程跑；直接文件调用有 stdout 包装 capture 老毛病）
"""

import io
import json
import os
import sys
import glob as _glob
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.services.launch_task_catalog as catalog  # noqa: E402
from wool_config_contract import setup_wizard_flow_exe_checks  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def test_wiring():
    print("[1] 接线锁：WOOL_FLOW_KEYS / 显示名 meta / friendly_note / 路径映射")
    check("WOOL_FLOW_KEYS 含 TELEAGENT", "TELEAGENT" in btr.WOOL_FLOW_KEYS, btr.WOOL_FLOW_KEYS)
    # 显示名 meta 两处（稳定配置键接线锚，01-workflow 例外条款允许）
    gui_src = (PROJECT_ROOT / "src/game_auto/ui/bridge_views/automation.py").read_text(encoding="utf-8")
    check("GUI _WOOL_FLOW_META 含 TELEAGENT",
          '"TELEAGENT": "TeleAgent 每日签到"' in gui_src)
    webui_src = (PROJECT_ROOT / "src/game_auto/ui/webui/api/wool.py").read_text(encoding="utf-8")
    # 折叠空白后再比：只锁「键与显示名都在」，不锁冒号后的空格/换行排版
    check("WebUI meta 含 TELEAGENT",
          '"TELEAGENT": "TeleAgent 每日签到"' in " ".join(webui_src.split()))
    note = str(catalog.STANDALONE_TASK_APPS.get("WoolFlow", {}).get("friendly_note") or "")
    check("WoolFlow friendly_note 提及 TeleAgent", "TeleAgent" in note, note)
    # 本机路径映射（app_config.json 不入库，存在才查）
    app_cfg_path = PROJECT_ROOT / "app_config.json"
    if app_cfg_path.exists():
        app_cfg = json.loads(app_cfg_path.read_text(encoding="utf-8"))
        exe = str((app_cfg.get("flow_exe_paths") or {}).get("TELEAGENT") or "")
        check("flow_exe_paths.TELEAGENT 已配", bool(exe), exe)
        if exe:
            ready = bool(os.path.exists(exe) or _glob.glob(exe))
            check("TeleAgent.exe 路径实际存在", ready, exe)
    # 2026-12-05 补锁：GUI 路径配置页必须覆盖全部羊毛流程——TELEAGENT 等四个流程
    # 接入时漏了向导条目，路径只能手改 app_config.json（setup_wizard_flow_exe_checks
    # 随 WOOL_FLOW_KEYS 增长自动收紧）
    for text, ok in setup_wizard_flow_exe_checks(PROJECT_ROOT, btr.WOOL_FLOW_KEYS):
        check(text, ok)


def main():
    test_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
