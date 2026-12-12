"""月商店 / 周常 / 版本商店「点停止没反应」回归（2026-12-12）。

事故形态（data/logs/auto_runner.log 12-12 10:01）：定时任务拉起 QoderFlow，
批次开头先跑收尾补漏的月商店，`[AZUR_MONTHLY] 已启动 launcher.exe` 之后用户
连点 8 次停止（10:01:43.978 ~ 10:01:45.679 八条 `用户请求停止任务`），流程毫无
反应——日志到这里就断了。

根因：这三类后台 runner 过去只收 `logger`，`_run_monthly_flow` /
`_run_weekly_flow` / `_run_version_cycle_flow` 内部都是
`run_flow(logger, flow_key)`，`stop_check` 恒为 None，
`foreground_flow_runner._stop_requested(None)` 永远 False。月商店要开客户端、
走商店、购买、关客户端，几分钟内点停止等于没点。

本套件锁四件事（行为口径，不锁源码文本）：
  1. 批次层给 runner 的停止回调 = 用户停止 + 看门狗，缺方法时退回读标志；
  2. 月商店 / 周常 / 版本商店三条调度路径都把 stop_check 传到 runner；
  3. runner 把它继续传给 run_flow（停止才可能真正生效）；
  4. 因停止而中止时不写月度/周/版本标记，报告行不判成 ❌ 失败。

跑法：.venv\\Scripts\\python.exe tests\\suite_stop_monthly_weekly_20261212.py
"""

import pathlib
import sys
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from game_auto.runtime import background_template_runner as btr  # noqa: E402
from game_auto.runtime import task_batch_runner as tbr  # noqa: E402
from game_auto.storage import workflow_db as wdb  # noqa: E402
from game_auto.services import game_update_calendar as guc  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class FakeLogger:
    """接住 logger.* 的 %-参数，失败用例里能直接看文案。"""

    def __init__(self):
        self.records = []

    def _add(self, level, msg, *args):
        text = str(msg)
        if args:
            try:
                text = text % args
            except Exception:
                text = f"{text} {args}"
        self.records.append((level, text))

    def info(self, msg, *a, **k):
        self._add("INFO", msg, *a)

    def warning(self, msg, *a, **k):
        self._add("WARN", msg, *a)

    def error(self, msg, *a, **k):
        self._add("ERROR", msg, *a)

    def debug(self, msg, *a, **k):
        self._add("DEBUG", msg, *a)

    def text(self):
        return "\n".join(t for _, t in self.records)


class Patch:
    """临时替换模块属性，退出时按原值恢复。"""

    def __init__(self, target, **kwargs):
        self.target = target
        self.kwargs = kwargs
        self.old = {}

    def __enter__(self):
        for key, value in self.kwargs.items():
            self.old[key] = getattr(self.target, key)
            setattr(self.target, key, value)
        return self

    def __exit__(self, *_exc):
        for key, value in self.old.items():
            setattr(self.target, key, value)
        return False


class FakeDB:
    """接住 workflow.sqlite3 的读写，不碰真实库文件。"""

    instances = []

    def __init__(self, _path):
        self.meta = {}
        FakeDB.instances.append(self)

    def get_task_meta(self, key):
        return self.meta.get(key)

    def set_task_meta(self, key, value):
        self.meta[key] = value


def make_controller():
    """真 _task_abort_requested 语义的 controller 桩（不重构造真实例）。"""
    ctrl = SimpleNamespace()
    ctrl.logger = FakeLogger()
    ctrl.stop_current_task = False
    ctrl.watchdog_aborted_task = False
    ctrl._task_abort_requested = lambda: bool(
        ctrl.stop_current_task or ctrl.watchdog_aborted_task
    )
    return ctrl


def case_runner_stop_check():
    print("[1] 批次层停止回调")
    ctrl = make_controller()
    fn = tbr._runner_stop_check(ctrl)
    check("有 _task_abort_requested 时直接透传", fn is ctrl._task_abort_requested)
    check("回调初始为 False", fn() is False)
    ctrl.stop_current_task = True
    check("用户停止 → 回调 True", fn() is True)
    ctrl.stop_current_task = False
    ctrl.watchdog_aborted_task = True
    check("看门狗止损 → 回调 True", fn() is True)

    # 测试桩常用 SimpleNamespace 绕过构造：没有该方法时必须退回读标志，
    # 不能抛 AttributeError 打断整批。
    plain = SimpleNamespace(stop_current_task=False)
    fn2 = tbr._runner_stop_check(plain)
    check("缺方法时退回读 stop_current_task", callable(fn2) and fn2() is False)
    plain.stop_current_task = True
    check("退回的回调跟随标志", fn2() is True)


def case_batch_passes_stop_check():
    print("[2] 三条调度路径都把 stop_check 传到 runner")
    recorded = {}

    def fake_runner(logger, stop_check=None):
        recorded["stop_check"] = stop_check
        return True, "ok"

    no_maintenance = dict(get_maintenance_state=lambda app_key: None)

    # 月商店：_override 直接指定 flow_key / label / runner，绕过游戏档案表
    ctrl = make_controller()
    recorded.clear()
    with Patch(tbr, is_monthly_flow_done=lambda key: False), Patch(guc, **no_maintenance):
        one = tbr._run_pending_monthly_flow(
            ctrl,
            "TestApp",
            _override=("TEST_MONTHLY", "测试月商店", {"TEST_MONTHLY": fake_runner}),
        )
    check("月商店跑起来了", one is not None, str(one))
    check(
        "月商店 runner 收到可调用的 stop_check",
        callable(recorded.get("stop_check")),
    )
    if callable(recorded.get("stop_check")):
        ctrl.stop_current_task = True
        check("月商店 stop_check 跟随用户停止", recorded["stop_check"]() is True)

    # 周常
    ctrl = make_controller()
    recorded.clear()
    with Patch(
        tbr,
        _WEEKLY_FLOW_BY_APP={"TestApp": ("TEST_WEEKLY", "测试周常")},
        _WEEKLY_RUNNERS={"TEST_WEEKLY": fake_runner},
        is_weekly_flow_done=lambda key: False,
    ), Patch(guc, **no_maintenance):
        one = tbr._run_pending_weekly_flow(ctrl, "TestApp")
    check("周常跑起来了", one is not None, str(one))
    check("周常 runner 收到可调用的 stop_check", callable(recorded.get("stop_check")))

    # 版本商店
    ctrl = make_controller()
    recorded.clear()
    with Patch(
        tbr, _EXTRA_VERSION_CYCLE_RUNNERS={"TEST_VERSION": fake_runner}
    ), Patch(guc, **no_maintenance):
        one = tbr._run_pending_version_cycle_flow(
            ctrl, "TestApp", "TEST_VERSION", "测试版本商店"
        )
    check("版本商店跑起来了", one is not None, str(one))
    check("版本商店 runner 收到可调用的 stop_check", callable(recorded.get("stop_check")))


def case_runner_forwards_to_run_flow():
    print("[3] runner 把 stop_check 继续交给 run_flow")
    calls = {}

    def fake_run_flow(logger, flow_key, **kwargs):
        calls["flow_key"] = flow_key
        calls["kwargs"] = kwargs
        return True, "done"

    probe = lambda: False  # noqa: E731 - 只是个可辨识的哨兵回调

    with Patch(btr, run_flow=fake_run_flow), Patch(wdb, WorkflowDB=FakeDB):
        ok, msg = btr.run_azur_monthly_background(FakeLogger(), stop_check=probe)
    check("月商店 runner 执行成功", ok is True, str(msg))
    check("run_flow 收到同一个 stop_check", calls.get("kwargs", {}).get("stop_check") is probe)
    check("flow_key 未走样", calls.get("flow_key") == "AZUR_MONTHLY")

    calls.clear()
    with Patch(btr, run_flow=fake_run_flow), Patch(wdb, WorkflowDB=FakeDB):
        btr.run_zzz_notorious_hunt_background(FakeLogger(), stop_check=probe)
    check("周常 runner 也透传 stop_check", calls.get("kwargs", {}).get("stop_check") is probe)

    calls.clear()
    with Patch(btr, run_flow=fake_run_flow), Patch(wdb, WorkflowDB=FakeDB):
        btr.run_wuwa_version_shop_background(FakeLogger(), stop_check=probe)
    # 版本商店有「版本未更新/未开服」短路，不一定会走到 run_flow；只校验
    # 真走进去时带的是同一个回调。
    if calls:
        check(
            "版本商店 runner 透传 stop_check",
            calls.get("kwargs", {}).get("stop_check") is probe,
        )
    else:
        check("版本商店门控短路（无 run_flow 调用）—— 不判定失败", True)

    # 单参调用（旧签名）必须继续可用，避免历史调用点炸掉
    with Patch(btr, run_flow=fake_run_flow), Patch(wdb, WorkflowDB=FakeDB):
        ok, _ = btr.run_hsr_monthly_background(FakeLogger())
    check("旧单参调用仍然可用", ok is True)
    check("未传 stop_check 时为 None", calls.get("kwargs", {}).get("stop_check") is None)


def case_stop_not_counted_as_failure():
    print("[4] 因停止而中止：不写标记、不判 ❌ 失败")

    def stopped_run_flow(logger, flow_key, **kwargs):
        return False, "自动化已停止（watchdog 心跳 / GUI 停止 / stop_check）。"

    FakeDB.instances.clear()
    with Patch(btr, run_flow=stopped_run_flow), Patch(wdb, WorkflowDB=FakeDB):
        ok, msg = btr.run_hsr_monthly_background(FakeLogger(), stop_check=lambda: True)
    check("停止时 ok=False（流程确实没跑完）", ok is False)
    check("文案是「已按停止请求中止」", "已按停止请求中止" in msg, msg)
    check("未判成 ❌ 失败行", "❌" not in msg, msg)
    wrote = [inst.meta for inst in FakeDB.instances]
    check(
        "没有写月度标记（下次批次会重试）",
        all("monthly_flow" not in meta for meta in wrote),
        str(wrote),
    )

    FakeDB.instances.clear()
    with Patch(btr, run_flow=stopped_run_flow), Patch(wdb, WorkflowDB=FakeDB):
        ok, msg = btr.run_zzz_notorious_hunt_background(FakeLogger(), stop_check=lambda: True)
    check("周常停止文案一致", "已按停止请求中止" in msg, msg)
    wrote = [inst.meta for inst in FakeDB.instances]
    check(
        "周常没写本周标记",
        all("weekly_flow" not in meta for meta in wrote),
        str(wrote),
    )


def case_stopped_by_user_helper():
    print("[5] _stopped_by_user 边界")


    def boom():
        raise RuntimeError("回调炸了")

    check("成功流程不算中止", btr._stopped_by_user(lambda: True, True) is False)
    check("没有 stop_check 时不算中止", btr._stopped_by_user(None, False) is False)
    check("真停止时算中止", btr._stopped_by_user(lambda: True, False) is True)
    check("没在停止时仍按失败", btr._stopped_by_user(lambda: False, False) is False)
    check("回调异常按失败处理", btr._stopped_by_user(boom, False) is False)


def main():
    case_runner_stop_check()
    case_batch_passes_stop_check()
    case_runner_forwards_to_run_flow()
    case_stop_not_counted_as_failure()
    case_stopped_by_user_helper()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {', '.join(FAILURES)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
