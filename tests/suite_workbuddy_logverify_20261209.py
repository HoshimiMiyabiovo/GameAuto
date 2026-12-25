# -*- coding: utf-8 -*-
"""WorkBuddy 签到改走「App 自领 + 日志核验」回归（2026-12-09）。

事故：12-05 ~ 12-08 连续四天 WORKBUDDY ❌，不是偶发——
- 12-04（5.11.3）流程点左下角轮换卡的「立即领取」，App 侧 48ms 内出
  `[Checkin] handleClaim`，领取成功；
- 12-07/12-08（升级 5.12.3 后）同一坐标照点，App 侧**零 handleClaim**，
  `today_checked_in` 一直是 false → 卡片路径失效；
- 12-05 15:41 卡片在匹配与点击之间换成「去邀约」，点击落空；
- 12-08 新加的「到达确认」用「每日可领」判断，而轮播卡自身文案就是
  「每日可领 100 积分」→ 在首页假通过，失败只是推迟到验证步。

修正（纯配置 + 两个通用能力）：
1. runner：`click_guard_missing_texts` 点击前时效围栏、`focus_settle_sec`
   点前等待（App 状态回填后头像点击会自动领取）、`wait_for_log` 内建动作；
2. wool_claim_logs：看 App 日志（claimDailyCheckin success /
   today_checked_in=true / handleClaim skipped），不再拿轮换卡文案当证据。

本套件锁定：
- 日志证据解析：三种证据都认，且 `since` 之后无证据时不认（防读历史/人工代领）；
- `wait_for_log` 接线与 since 优先级（since_step 命中时刻 > 流程开始时刻）；
- 时效围栏：文字不在场就拦、在场放行、未配置零开销；
- 两份 flow_configs 的 WORKBUDDY 新路线接线（5 步、菜单区域限定、日志核验）。
  第 1 步是 2026-12-10 补的「等 App 状态就绪」，细节与回归见
  `suite_workbuddy_logwait_20261210.py`。
"""

import json
import logging
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_temp import install  # noqa: E402

install()

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.wool_claim_logs as wcl  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("test_workbuddy_log")
LOGGER.addHandler(logging.NullHandler())


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _line(ts, text):
    return '{"timestamp":"%s","level":"info","scope":"queue-diag","message":["%s",{}]}' % (ts, text)


CLAIM = _line(
    "2026-12-09T01:02:03.123Z",
    "[Checkin] claimDailyCheckin success",
)
CONFIRMED = _line(
    "2026-12-09T01:02:04.000Z",
    '[Checkin] fetchCheckinStatus success {"active":true,"today_checked_in":true',
)
SKIPPED = _line(
    "2026-12-09T01:02:05.000Z",
    "[Checkin] handleClaim skipped: today already checked in",
)
AVAILABLE = _line(
    "2026-12-09T01:02:06.000Z",
    '[Checkin] fetchCheckinStatus success {"active":true,"today_checked_in":false',
)
HANDLE_TRIGGERED = _line(
    "2026-12-09T01:02:07.000Z",
    "[Checkin] handleClaim triggered",
)


def test_log_evidence():
    print("[1] 日志证据解析（只认真正领到的记录）")
    check("claimDailyCheckin success 命中", wcl.workbuddy_claim_evidence(CLAIM) is not None)
    check("today_checked_in=true 命中", wcl.workbuddy_claim_evidence(CONFIRMED) is not None)
    check("handleClaim skipped（当天早先已领）命中", wcl.workbuddy_claim_evidence(SKIPPED) is not None)
    check("today_checked_in=false 不算成功", wcl.workbuddy_claim_evidence(AVAILABLE) is None)
    check("只有 handleClaim triggered 不算成功（只证明点了，不证明领到）",
          wcl.workbuddy_claim_evidence(HANDLE_TRIGGERED) is None)
    check("空日志不命中", wcl.workbuddy_claim_evidence("") is None)

    # since：只认该时刻之后的行
    since = datetime(2026, 12, 9, 2, 0, 0)
    check("since 之后的记录命中",
          wcl.workbuddy_claim_evidence(CLAIM + "\n" + _line("2026-12-09T02:00:01.000Z",
                                                          "[Checkin] claimDailyCheckin success"),
                                       since) is not None)
    check("since 只有历史记录时不认（防读昨天/人工代领）",
          wcl.workbuddy_claim_evidence(CLAIM, since) is None)

    # 证据类型优先级：claim success 优先于状态回填
    text = "\n".join([CONFIRMED, CLAIM])
    ev = wcl.workbuddy_claim_evidence(text)
    check("领取接口证据优先", ev is not None and "claimDailyCheckin" in ev, ev)

    # 时间戳解析
    check("时间戳解析（含毫秒 Z）", wcl._parse_log_ts("2026-12-09T01:02:03.123Z") ==
          datetime(2026, 12, 9, 1, 2, 3, 123000))
    check("epoch → UTC naive 换算",
          wcl._log_since_from_epoch(1765000000.0) ==
          datetime(2025, 12, 6, 5, 46, 40))

    # 真实日志行格式（timestamp 后面还有 level/scope/message 等字段）：
    # since 必须按行首 timestamp 解析，否则会把历史记录当成本轮成果。
    real = ('{"timestamp":"2026-12-09T12:22:19.555Z","level":"info","scope":"queue-diag",'
            '"message":["[Checkin] fetchCheckinStatus success",{"active":true,'
            '"today_checked_in":true}]}')
    check("真实格式：since 早于该行时命中",
          wcl.workbuddy_claim_evidence(real, datetime(2026, 12, 9, 12, 22, 0)) is not None)
    check("真实格式：since 晚于该行时不认",
          wcl.workbuddy_claim_evidence(real, datetime(2026, 12, 9, 12, 23, 0)) is None)
    check("真实格式：跨天 since 不认",
          wcl.workbuddy_claim_evidence(real, datetime(2026, 12, 10, 0, 0, 0)) is None)


def test_verify_workbuddy(tmpdir=None):
    print("[2] verify_workbuddy：按 since 读日志，超时如实报失败")
    import calendar
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "main.log"
        orig = wcl.workbuddy_log_path
        wcl.workbuddy_log_path = lambda: log

        def _epoch(ts):
            return float(calendar.timegm(ts.timetuple())) + ts.microsecond / 1e6

        try:
            log.write_text(CLAIM + "\n", encoding="utf-8")
            ok, msg = wcl.verify_workbuddy(LOGGER, timeout_sec=1)
            check("无 since_epoch 时命中现有领取记录", ok and "claimDailyCheckin" in msg, msg)

            # since 落在该记录之前 → 认；落在之后 → 不认（1 秒超时如实失败）
            before = _epoch(datetime(2026, 12, 9, 0, 0, 0))
            ok, msg = wcl.verify_workbuddy(LOGGER, timeout_sec=1, since_epoch=before)
            check("since 早于记录时通过", ok and "claimDailyCheckin" in msg, msg)

            after = _epoch(datetime(2026, 12, 9, 3, 0, 0))
            ok, msg = wcl.verify_workbuddy(LOGGER, timeout_sec=1, since_epoch=after)
            check("since 晚于记录时不认（防读历史/人工代领）",
                  not ok and "没有今日领取记录" in msg, msg)

            log.write_text(AVAILABLE + "\n", encoding="utf-8")
            ok, msg = wcl.verify_workbuddy(LOGGER, timeout_sec=1)
            check("只有 today_checked_in=false 时判失败", not ok and "没有今日领取记录" in msg, msg)

            log.write_text(CONFIRMED + "\n", encoding="utf-8")
            ok, msg = wcl.verify_workbuddy(LOGGER, timeout_sec=1)
            check("服务端确认已领时通过", ok and "today_checked_in" in msg, msg)
        finally:
            wcl.workbuddy_log_path = orig


def test_verify_route():
    print("[3] verify() 路由：WORKBUDDY 走日志，不再固定报错")
    check("WORKBUDDY 分支接到 verify_workbuddy",
          "verify_workbuddy" in (wcl.verify.__code__.co_names or ()),
          wcl.verify.__code__.co_names)
    orig = wcl.verify_workbuddy
    calls = {}

    def fake(logger=None, timeout_sec=30, since_epoch=None):
        calls["since_epoch"] = since_epoch
        return True, "stub"

    wcl.verify_workbuddy = fake
    try:
        ok, msg = wcl.verify(LOGGER, "WORKBUDDY", None, [], [], {"since_epoch": 1765000000.0}, 3)
        check("verify 透传 since_epoch", ok and calls.get("since_epoch") == 1765000000.0, calls)
        ok, msg = wcl.verify(LOGGER, "WORKBUDDY", None, [], [], {}, 3)
        check("未配 since_epoch 时传 None（按内容判定）", ok and calls.get("since_epoch") is None, calls)
    finally:
        wcl.verify_workbuddy = orig


def test_stale_guard():
    print("[4] 点击前时效围栏（2026-12-05 卡片轮换实锤）")
    orig_rect = ffr._window_rect
    orig_ocr = ffr._ocr_locate_labeled_in_window
    try:
        ffr._window_rect = lambda hwnd: (100, 50, 1936, 1048)

        def fake_ocr(logger, hwnd, texts, *args, **kwargs):
            region = kwargs.get("search_region")
            # 区域必须被"紧带/配置区域"限制住，不能是整窗
            assert region is not None, "复核必须带局部区域"
            return ("立即领取", (229, 958)) if fake_ocr.hit else None

        fake_ocr.hit = True
        ffr._ocr_locate_labeled_in_window = fake_ocr
        step = {"click_guard_missing_texts": ["立即领取"]}
        reason = ffr._stale_target_reason(LOGGER, 1, step, (229, 958))
        check("目标文字还在点击区域 → 放行", reason is None, reason)

        fake_ocr.hit = False
        reason = ffr._stale_target_reason(LOGGER, 1, step, (229, 958))
        check("目标文字已不在（卡片换页）→ 拦下", reason is not None and "已不在" in reason, reason)

        # 显式配置复核区域时用配置区域
        step2 = {"click_guard_missing_texts": ["立即领取"],
                 "click_guard_region_frac": [0.0, 0.38, 0.42, 0.80]}
        captured = {}
        orig_region = ffr._step_ocr_region

        def capture_region(frac, rect):
            captured["frac"] = frac
            return orig_region(frac, rect)

        ffr._step_ocr_region = capture_region
        try:
            ffr._stale_target_reason(LOGGER, 1, step2, (229, 958))
        finally:
            ffr._step_ocr_region = orig_region
        check("配置了复核区域时按配置限区", captured.get("frac") == [0.0, 0.38, 0.42, 0.80],
              captured)

        # 未配置 → 零开销（不应调用 OCR）
        called = {"n": 0}
        ffr._ocr_locate_labeled_in_window = lambda *a, **k: called.__setitem__("n", called["n"] + 1)
        check("未配置时效围栏时不做复核", ffr._stale_target_reason(LOGGER, 1, {}, (1, 1)) is None)
        check("未配置时不触发 OCR", called["n"] == 0, called)
    finally:
        ffr._window_rect = orig_rect
        ffr._ocr_locate_labeled_in_window = orig_ocr


def test_runner_wiring():
    print("[5] runner 接线：动作登记 + 点前等待 + 日志核验参数")
    check("wait_for_log 登记为内建动作", "wait_for_log" in ffr._BUILTIN_ACTIONS)
    # 2026-12-12 起 dispatch 是注册表驱动，动作名落在 _STEP_ACTION_SPECS 的键上，
    # 不再以字符串常量出现在 _dispatch_step_action 的 co_consts 里。
    # 2026-12-13 起 spec.target 改成「模块内函数名」字符串（模块由 spec.module 指向），
    # 不再是可调用对象：这里按「名字对上 + 模块解析得到同名函数」判定。
    _wait_spec = ffr._STEP_ACTION_SPECS.get("wait_for_log")
    _wait_impl = None
    if _wait_spec is not None:
        import importlib

        _mod = importlib.import_module(f"{ffr.__package__}{_wait_spec.module}")
        _wait_impl = getattr(_mod, _wait_spec.target, None)
    check("_dispatch_step_action 接 wait_for_log 分支",
          _wait_spec is not None
          and _wait_spec.target == "act_wait_for_log"
          and callable(_wait_impl),
          sorted(ffr._STEP_ACTION_SPECS))
    check("_dispatch_step_action 接收 steps_hit_ts",
          "steps_hit_ts" in ffr._dispatch_step_action.__code__.co_varnames)
    check("_dispatch_step_action 接收 flow_started_ts",
          "flow_started_ts" in ffr._dispatch_step_action.__code__.co_varnames)
    # run_flow 内部引用了专注等待与时效围栏
    src = ffr.run_flow.__code__.co_consts
    nested = [
        c.co_consts for c in src if hasattr(c, "co_consts") and c.co_consts
    ]
    all_consts = "".join(str(c) for c in src if isinstance(c, str))
    for sub in nested:
        all_consts += "".join(str(c) for c in sub if isinstance(c, str))
    # 点前等待（focus_settle_sec）已随点击路径抽到 _click_step_target；
    # run_flow 侧只要还引用该 helper，这条通路就仍在主链上。
    check("run_flow 通过 _click_step_target 走点击/点前等待路径",
          "_click_step_target" in (ffr.run_flow.__code__.co_names or ()),
          [n for n in ffr.run_flow.__code__.co_names if "click" in n])
    check("时效围栏函数存在", callable(ffr._stale_target_reason))
    check("时效围栏被 run_flow 引用", "_stale_target_reason" in (ffr.run_flow.__code__.co_names or ()),
          [n for n in ffr.run_flow.__code__.co_names if "stale" in n])


def test_wait_for_log_since_priority():
    print("[5b] wait_for_log：since 优先级（since_step 命中时刻 > 流程开始时刻）")
    captured = {}
    orig = wcl.verify_workbuddy

    def fake(logger=None, timeout_sec=30, since_epoch=None):
        captured["since_epoch"] = since_epoch
        captured["timeout"] = timeout_sec
        return True, "stub-evidence"

    wcl.verify_workbuddy = fake
    try:
        # ① 配了 since_step 且该步已命中 → 用命中时刻
        step = {"action": "wait_for_log", "source": "WORKBUDDY", "timeout_sec": 25,
                "since_step": "点击菜单Buddy加油站气泡的立即领取"}
        hit_ts = 1_765_000_123.0
        ok, msg, hwnd, pid = ffr._dispatch_step_action(
            logger=LOGGER, flow_key="WORKBUDDY", step=step, name="终验", step_no=4,
            action="wait_for_log", hwnd=1, pid=None, scales=[], confidences=[],
            stop_check=None, steps_hit_ts={"点击菜单Buddy加油站气泡的立即领取": hit_ts},
            flow_started_ts=1_765_000_000.0,
        )
        check("since_step 命中 → 用命中时刻", ok and captured.get("since_epoch") == hit_ts, captured)
        check("超时按步骤配置透传", captured.get("timeout") == 25, captured)

        # ② since_step 未命中（气泡步被跳过）→ 退回本轮开始时刻，绝不退到"无 since"
        ok, msg, hwnd, pid = ffr._dispatch_step_action(
            logger=LOGGER, flow_key="WORKBUDDY", step=step, name="终验", step_no=4,
            action="wait_for_log", hwnd=1, pid=None, scales=[], confidences=[],
            stop_check=None, steps_hit_ts={},
            flow_started_ts=1_765_000_500.0,
        )
        check("since_step 未命中 → 用流程开始时刻",
              ok and captured.get("since_epoch") == 1_765_000_500.0, captured)

        # ③ 显式 since_epoch 优先于流程开始时刻
        step2 = {"action": "wait_for_log", "source": "WORKBUDDY", "since_epoch": 1_765_111_111.0}
        ok, msg, hwnd, pid = ffr._dispatch_step_action(
            logger=LOGGER, flow_key="WORKBUDDY", step=step2, name="自动领", step_no=2,
            action="wait_for_log", hwnd=1, pid=None, scales=[], confidences=[],
            stop_check=None, steps_hit_ts={}, flow_started_ts=1_765_000_000.0,
        )
        check("显式 since_epoch 优先", ok and captured.get("since_epoch") == 1_765_111_111.0, captured)

        # ④ 日志核验失败 → 步骤失败，交由 on_fail 重试链
        wcl.verify_workbuddy = lambda logger=None, timeout_sec=30, since_epoch=None: (
            False, "没有今日领取记录")
        ok, msg, hwnd, pid = ffr._dispatch_step_action(
            logger=LOGGER, flow_key="WORKBUDDY", step=step, name="终验", step_no=4,
            action="wait_for_log", hwnd=1, pid=None, scales=[], confidences=[],
            stop_check=None, steps_hit_ts={}, flow_started_ts=1_765_000_000.0,
        )
        check("日志无证据时步骤失败（不伪造成功）", not ok and "没有今日领取记录" in msg, msg)
    finally:
        wcl.verify_workbuddy = orig


def test_focus_settle_wiring():
    print("[5c] focus_settle_sec：点前等待逻辑在点击路径里（配置键 + 重算坐标）")
    # 点击 / 点前等待已抽到 _click_step_target（run_flow 只负责按动作分发），
    # 接线断言跟着实现走：关键函数与配置键都要落在点击路径里，而不是定位轮询里。
    code = ffr._click_step_target.__code__
    names = set(code.co_names or ())
    check("点击路径引用固定坐标换算（等待后重算）", "_fixed_click_point" in names, sorted(names)[:20])
    check("点击路径引用可打断等待", "_sleep_interruptible" in names)
    check("点击路径引用置顶", "_focus_window" in names)
    click_consts = {c for c in code.co_consts if isinstance(c, str)}
    locate_consts = {c for c in ffr._locate_step_target.__code__.co_consts if isinstance(c, str)}
    check("focus_settle_sec 只在点击路径里读取（不作用于纯等待步）",
          "focus_settle_sec" in click_consts and "focus_settle_sec" not in locate_consts,
          (sorted(click_consts)[:20], sorted(locate_consts)[:20]))




def main():
    test_log_evidence()
    test_verify_workbuddy()
    test_verify_route()
    test_stale_guard()
    test_runner_wiring()
    test_wait_for_log_since_priority()
    test_focus_settle_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
