# -*- coding: utf-8 -*-
"""鸣潮启动器主窗标题变「库洛游戏」导致前置流程 0 秒失败（2026-12-19）。

事故：12-19 11:51 鸣潮任务起官方启动器后，主窗由 launcher_main.exe 持有、标题是
「库洛游戏」，旧关键词表只有 wuthering/waves/鸣潮/launcher → `_find_window_by_filters`
按归属校验把它当成「别人家的启动器」反复跳过（日志原文
``窗口归属不符已跳过: 进程='launcher_main.exe' 标题='库洛游戏'``），45 秒后报
「[WuwaLauncher] 未找到窗口」→ 前置启动失败 → ``exit ... duration=0s``，游戏一次都
没起来；12-18 11:36 同因失败过一回。

本套件锁三件事：
[1] 两份 flow_configs 的 WuwaLauncher / WUWA_VERSION_SHOP 关键词表都含「库洛」；
[2] ``_matches_window_keywords``：标题「库洛游戏」在旧表下不命中、补上「库洛」后命中；
[3] ``_is_window_owned``：launcher_main.exe 属通用启动器名，必须靠标题认领——
    「补关键词」是必需修复，不是可选装饰。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_wuwa_launcher_kuro_title_20261219.py -q
"""

import io
import json
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.foreground_flow_runner as fg  # noqa: E402

FAILURES = []

KURO_TITLE = "库洛游戏"          # 现场标题（_window_title 返回小写，中文不受影响）
OLD_WUWA_KW = ["wuthering", "waves", "鸣潮", "launcher"]
FIXED_WUWA_KW = OLD_WUWA_KW + ["库洛"]


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  <- {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def test_config_keywords():
    print("[1] 两份 flow_configs 的关键词表都含「库洛」")
    for name in ("flow_configs.example.json", "flow_configs.json"):
        path = PROJECT_ROOT / name
        if not path.exists():
            # 本机 flow_configs.json 是 gitignore 的个人文件，CI 上没有：契约以 example 为准
            print(f"  SKIP {name} 不存在")
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for flow in ("WuwaLauncher", "WUWA_VERSION_SHOP"):
            kws = (data.get(flow) or {}).get("window_title_keywords") or []
            check(f"{name} {flow} 含「库洛」", "库洛" in kws, kws)
            check(f"{name} {flow} 仍保留「鸣潮」", "鸣潮" in kws, kws)


def test_matches_kuro_title():
    print("[2] 标题匹配：旧表漏、新表中")
    with mock.patch.object(fg, "_window_title", return_value=KURO_TITLE):
        check("旧表不认「库洛游戏」", fg._matches_window_keywords(1, OLD_WUWA_KW) is False)
        check("补「库洛」后认「库洛游戏」", fg._matches_window_keywords(1, FIXED_WUWA_KW) is True)
    with mock.patch.object(fg, "_window_title", return_value="wuthering waves"):
        check("英文标题仍命中 wuthering", fg._matches_window_keywords(2, FIXED_WUWA_KW) is True)
    with mock.patch.object(fg, "_window_title", return_value="鸣潮"):
        check("游戏本体标题「鸣潮」仍命中", fg._matches_window_keywords(3, FIXED_WUWA_KW) is True)


def test_generic_launcher_needs_title():
    print("[3] 归属校验：通用启动器名必须靠标题认领")
    with mock.patch.object(fg, "_process_name_of", return_value="launcher_main.exe"):
        check("launcher_main.exe 标题不命中 → 不认这个窗口",
              fg._is_window_owned(42, False, OLD_WUWA_KW) is False)
        check("标题命中后放行", fg._is_window_owned(42, True, FIXED_WUWA_KW) is True)
    with mock.patch.object(fg, "_process_name_of", return_value="xstarter.exe"):
        check("专属进程名（xstarter.exe）不要求标题命中",
              fg._is_window_owned(43, False, ["无限暖暖"]) is True)


def main():
    test_config_keywords()
    test_matches_kuro_title()
    test_generic_launcher_needs_title()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
