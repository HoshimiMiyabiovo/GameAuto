"""2026-12-04 #652 补漏：第三方挡路弹窗的「流程中途复检」回归。

问题：dismiss_blocking_popups 只在批次启动前跑一次，可 MiniMax 那张公告卡是
启动**后**十几秒才渲染出来的（11:29:46 启动、11:30:01 扫不到、11:30:12 已在场），
启动前那一次永远错过 → 遮罩压住签到按钮。

现在的口径（foreground_flow_runner._dismiss_external_popups）：
  - 每个步骤开始前按 app_config.popup_dismiss.recheck_sec 节流复检（默认 20s）；
  - 配置没开/没规则 → 零开销直接返回，连窗口枚举都不做；
  - 规则若命中当前流程自己驱动的应用（window_title_keywords / window_process_names）
    → 跳过该规则，绝不自伤（不能在 MINIMAX 流程里把 MiniMax Code 最小化）。

跑法：.venv\\Scripts\\python.exe tests\\suite_popup_dismiss_recheck_20261204.py
"""

import io
import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES = []

CONF = {
    "enabled": True,
    "recheck_sec": 20,
    "rules": [{"title_contains": ["MiniMax"], "action": "minimize"}],
}
MINIMAX_CFG = {"window_process_names": ["MiniMax Code.exe"], "window_title_keywords": []}
WUWA_CFG = {"window_process_names": ["Client-Win64-Shipping.exe"], "window_title_keywords": ["鸣潮"]}


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _logger():
    lg = logging.getLogger("test_popup_recheck")
    lg.setLevel(logging.DEBUG)
    if not lg.handlers:
        lg.addHandler(logging.NullHandler())
    return lg


def main():
    from game_auto.runtime import foreground_flow_runner as ffr
    from game_auto.services import popup_dismisser as pd
    from game_auto.settings import manager as settings_manager

    src = Path(ffr.__file__).read_text(encoding="utf-8")
    check("步骤循环里确实调了复检", "_dismiss_external_popups(logger, flow_key, cfg)" in src)

    print("[1] 自伤闸：规则命中的是不是当前流程自己的窗口")
    check("MINIMAX 流程 + MiniMax 规则 → 属于自己",
          ffr._flow_owns_window(MINIMAX_CFG, ["MiniMax"]) is True)
    check("鸣潮流程 + MiniMax 规则 → 不是自己",
          ffr._flow_owns_window(WUWA_CFG, ["MiniMax"]) is False)
    check("空流程配置 → 不判为自己", ffr._flow_owns_window({}, ["MiniMax"]) is False)
    check("大小写/前后缀不敏感（minimax vs MiniMax Code）",
          ffr._flow_owns_window({"window_process_names": ["minimax code.exe"]}, ["MiniMax"]) is True)

    print("[2] 节流：recheck_sec 内只复检一次")
    ffr._LAST_EXTERNAL_POPUP_CHECK.clear()
    with mock.patch.object(settings_manager, "get_popup_dismiss_config", return_value=CONF), \
            mock.patch.object(pd, "dismiss_blocking_popups", return_value=1) as dismiss:
        first = ffr._dismiss_external_popups(_logger(), "WUWA", WUWA_CFG, now=1000.0)
        after_first = dismiss.call_count
        throttled = ffr._dismiss_external_popups(_logger(), "WUWA", WUWA_CFG, now=1010.0)
        after_throttled = dismiss.call_count
        later = ffr._dismiss_external_popups(_logger(), "WUWA", WUWA_CFG, now=1025.0)
        after_later = dismiss.call_count
    check("首次复检执行了", first == 1 and after_first == 1, (first, after_first))
    check("20s 内被节流（不重复枚举窗口）", throttled == 0 and after_throttled == 1, (throttled, after_throttled))
    check("过了 20s 再复检", later == 1 and after_later == 2, (later, after_later))

    print("[3] 自伤闸：MINIMAX 流程里不会把 MiniMax Code 最小化")
    ffr._LAST_EXTERNAL_POPUP_CHECK.clear()
    with mock.patch.object(settings_manager, "get_popup_dismiss_config", return_value=CONF), \
            mock.patch.object(pd, "dismiss_blocking_popups", return_value=1) as dismiss:
        n = ffr._dismiss_external_popups(_logger(), "MINIMAX", MINIMAX_CFG, now=2000.0)
    check("返回 0（规则被自己流程过滤掉）", n == 0, n)
    check("压根没调用清理函数", dismiss.call_count == 0, dismiss.call_count)

    print("[4] 配置没开 → 零开销")
    ffr._LAST_EXTERNAL_POPUP_CHECK.clear()
    with mock.patch.object(settings_manager, "get_popup_dismiss_config",
                           return_value={"enabled": False, "rules": CONF["rules"]}), \
            mock.patch.object(pd, "dismiss_blocking_popups", return_value=1) as dismiss:
        n = ffr._dismiss_external_popups(_logger(), "WUWA", WUWA_CFG, now=3000.0)
    check("返回 0", n == 0, n)
    check("没调用清理函数", dismiss.call_count == 0, dismiss.call_count)

    print("[5] 配置缺失 / 清理抛异常都不阻断流程")
    ffr._LAST_EXTERNAL_POPUP_CHECK.clear()
    with mock.patch.object(settings_manager, "get_popup_dismiss_config", return_value={}):
        check("空配置返回 0", ffr._dismiss_external_popups(_logger(), "WUWA", WUWA_CFG, now=4000.0) == 0)
    ffr._LAST_EXTERNAL_POPUP_CHECK.clear()
    with mock.patch.object(settings_manager, "get_popup_dismiss_config", return_value=CONF), \
            mock.patch.object(pd, "dismiss_blocking_popups", side_effect=RuntimeError("boom")):
        check("清理抛异常 → 吞掉返回 0",
              ffr._dismiss_external_popups(_logger(), "WUWA", WUWA_CFG, now=5000.0) == 0)

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
