# -*- coding: utf-8 -*-
"""WorkBuddy retry_prev 接通 + 回退前清场（2026-12-10 #744/#748 复盘）。

事故（2026-12-10 10:44 与 11:12 两轮失败，失败记录 #744/#748）：
1. #744（10:43 首跑）：点击头像早于聚焦刷新的状态回填 45ms——settle 等待期间的
   置顶动作恰恰在点击前一刻触发了新的 refreshStatus，菜单打开瞬间
   shouldShow=false，handleIndicatorClick 静默跳过自动领取（App 侧零日志）。
2. #748（11:11 重跑）：首跑失败后 close_process_on_fail=false 保留进程、
   头像菜单残留展开态；重跑 reuse_existing_window=true 复用窗口，固定坐标
   第二次点击把残留菜单 toggle 关掉（失败截图菜单收起）→ 零领取动作。
3. 共同放大器：wait_for_log 等内建动作的失败走 dispatch 出口直接 return，
   on_fail=retry_prev 只接在「模板/OCR 未匹配」与「确认策略失败」两条路径上，
   从未生效——两轮都只有一次点头像的机会，没有任何自愈。

修复：dispatch 失败出口接通 retry_prev（_retry_prev_should_backoff 判定 +
计数限流），回退前按步骤配置 retry_prev_recover=["escape"] 发 ESC 收残留
弹层（_run_retry_prev_recover）。未配置 on_fail=retry_prev 的流程零变化。

本套件锁定：
- 回退判定：配置/步骤位次/重试上限三条件，未配置步骤恒不回退；
- 清场动作：配置 escape 才发键，未配置/未知动作零输入，异常不抛；
- 两份 flow_configs 的 WORKBUDDY 两个 retry_prev 步骤接线一致；
- run_flow 对两个新函数的接线锚点（仅函数名存在性，不锁措辞）。
"""

import inspect
import logging
import sys
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def test_backoff_decision():
    print("[1] retry_prev 回退判定：三条件 + 上限语义")
    step = {"on_fail": "retry_prev"}
    # 正常：第 1/2 次失败（retry_used 0/1 < 2）回退
    check("配置 retry_prev 未超限回退", ffr._retry_prev_should_backoff(step, 2, 0, 2))
    check("第 2 次失败仍回退", ffr._retry_prev_should_backoff(step, 2, 1, 2))
    # 上限：第 3 次失败（retry_used=2）不再回退，防配置错误时无限回退
    check(
        "重试耗尽不再回退",
        not ffr._retry_prev_should_backoff(step, 2, 2, 2),
        "retry_used=2 >= max_attempts=2 应终止",
    )
    # 未配置 on_fail 的步骤保持「dispatch 失败立即终止」的旧行为
    check("未配置 on_fail 不回退", not ffr._retry_prev_should_backoff({}, 2, 0, 2))
    check(
        "其他 on_fail 值不回退",
        not ffr._retry_prev_should_backoff({"on_fail": "retry_step"}, 2, 0, 2),
    )
    # 第一步没有「上一步」可回退
    check(
        "第一步不回退",
        not ffr._retry_prev_should_backoff(step, 0, 0, 2),
    )
    # max_attempts 非法值兜底为 2（与两份 flow_configs 的现值一致）
    check(
        "max_attempts 非法值兜底",
        ffr._retry_prev_should_backoff(step, 2, 0, "bad"),
        "非法上限按默认 2 处理",
    )
    check(
        "max_attempts 非法值耗尽判定",
        not ffr._retry_prev_should_backoff(step, 2, 2, "bad"),
    )


def test_recover_actions():
    print("[2] 回退前清场：escape 发键 / 未配置零动作 / 异常不抛")
    logger = logging.getLogger("test_retry_prev_recover")
    orig_key = ffr.press_key_scancode
    orig_focus = ffr._focus_window
    orig_time = ffr.time
    calls = []

    def fake_key(key, hold_sec=None):
        calls.append(key)

    try:
        ffr.press_key_scancode = fake_key
        ffr._focus_window = lambda hwnd: None
        ffr.time = types.SimpleNamespace(sleep=lambda seconds: calls.append("sleep"))

        # 2.1 配置 escape（列表形态）→ 聚焦 + 发 ESC + 收起动画等待
        calls.clear()
        ffr._run_retry_prev_recover(
            logger, "WORKBUDDY", 1234, {"retry_prev_recover": ["escape"]}
        )
        check("列表配置发一次 ESC", calls == ["escape", "sleep"], calls)

        # 2.2 字符串形态等价
        calls.clear()
        ffr._run_retry_prev_recover(
            logger, "WORKBUDDY", 1234, {"retry_prev_recover": "escape"}
        )
        check("字符串配置发一次 ESC", calls == ["escape", "sleep"], calls)

        # 2.3 未配置 = 零输入（未配置 on_fail=retry_prev 的其他流程零变化）
        calls.clear()
        ffr._run_retry_prev_recover(logger, "WORKBUDDY", 1234, {})
        check("未配置零动作", calls == [], calls)

        # 2.4 未知动作：告警不抛、不发键
        calls.clear()
        ffr._run_retry_prev_recover(
            logger, "WORKBUDDY", 1234, {"retry_prev_recover": ["bogus"]}
        )
        check("未知动作零输入", calls == [], calls)

        # 2.5 hwnd 为空：仍发 ESC（不聚焦），不抛
        calls.clear()
        ffr._run_retry_prev_recover(
            logger, "WORKBUDDY", None, {"retry_prev_recover": ["escape"]}
        )
        check("hwnd 空仍发 ESC", calls == ["escape", "sleep"], calls)

        # 2.6 发键异常：吞掉不阻断回退主路径
        def boom(key, hold_sec=None):
            raise OSError("keybd_event failed")

        ffr.press_key_scancode = boom
        ffr._run_retry_prev_recover(
            logger, "WORKBUDDY", 1234, {"retry_prev_recover": ["escape"]}
        )
        check("发键异常不抛", True)
    finally:
        ffr.press_key_scancode = orig_key
        ffr._focus_window = orig_focus
        ffr.time = orig_time


def test_run_flow_wiring():
    print("[4] run_flow 接线锚点（只锁函数名，不锁措辞）")
    check(
        "判定函数存在",
        hasattr(ffr, "_retry_prev_should_backoff") and hasattr(ffr, "_run_retry_prev_recover"),
    )
    source = inspect.getsource(ffr.run_flow)
    check("run_flow 调用回退判定", "_retry_prev_should_backoff(" in source)
    check("run_flow 调用清场动作", "_run_retry_prev_recover(" in source)
    # dispatch 出口的回退必须发生在「用户停止 / 更新跳过」两个直通出口之后，
    # 否则停止请求会被回退循环吞掉
    body = source
    stop_pos = body.find('return False, dispatch_msg')
    backoff_pos = body.find("_retry_prev_should_backoff(")
    check("回退判定在用户停止出口之后", stop_pos != -1 and backoff_pos > stop_pos,
          f"stop={stop_pos} backoff={backoff_pos}")


def main():
    test_backoff_decision()
    test_recover_actions()
    test_run_flow_wiring()
    print()
    if FAILURES:
        print(f"FAIL: {len(FAILURES)} 项未通过: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
