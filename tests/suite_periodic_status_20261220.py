"""周期项状态巡检回归（2026-12-20）。

背景：用户定案「如果是交由外部软件执行，应当监控进度，不能说给别人了就不管了
一问三不知」。把月商店/周常交出去（崩铁余烬兑换→三月七、绝区零恶名狩猎→
OneDragon 一条龙）后，调度层只打一行「流程已禁用，跳过」就再无下文，标记不会
更新、报告里也没有这一项 —— 事后完全查不到。新增 runtime/periodic_status.py
+ 批次收尾 `_report_periodic_status`，把四套门控的标记全量读一遍给出状态。

断言：
  1. 月度：本期标记 → done；上期标记 → overdue；无记录 → never；停用 → handoff
  2. 周度：周一 03:59 仍算上一周、04:00 起算本周（游戏周一 04:00 刷新）
  3. N 天周期：阈值内 done、超阈值 overdue
  4. 版本周期：无版本号时按 42 天 CD 兜底判过期
  5. handoff 文案必须带出「最后确认」时间（不能只说已停用）
  6. needs_attention：交接项给两周期宽限，超期才算要提醒
  7. 接线：_periodic_specs 覆盖月/周/版本/间隔四类，run_task_batch 收尾调用巡检

跑法：.venv\\Scripts\\python.exe tests\\suite_periodic_status_20261220.py
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.runtime import periodic_status as ps  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


NOW = datetime(2026, 12, 20, 21, 0)


def _spec(cycle, interval_days=0):
    return ps.PeriodicSpec("FLOW_X", "测试流程", cycle, interval_days=interval_days)


def test_monthly():
    print("[月度]", flush=True)
    spec = _spec(ps.CYCLE_MONTHLY)
    st = ps.evaluate(spec, stored="2026-12", enabled=True, now=NOW)
    check("本期已确认 → done", st.status == ps.STATUS_DONE, st.status)

    st = ps.evaluate(spec, stored="2026-11", enabled=True, now=NOW)
    check("上期标记 → overdue", st.status == ps.STATUS_OVERDUE, st.status)
    check("overdue 文案指出已过几个周期", "已过 1 个周期" in st.detail, st.detail)

    st = ps.evaluate(spec, stored=None, enabled=True, now=NOW)
    check("无记录 → never", st.status == ps.STATUS_NEVER, st.status)

    st = ps.evaluate(spec, stored="2026-11", enabled=False, now=NOW)
    check("停用 → handoff", st.status == ps.STATUS_HANDOFF, st.status)
    check("handoff 带出最后确认时间", "最后确认 2026-11" in st.detail, st.detail)

    st = ps.evaluate(spec, stored="", enabled=False, now=NOW)
    check("停用且无记录 → handoff", st.status == ps.STATUS_HANDOFF, st.status)
    check("停用且无记录要说明无记录", "从无确认记录" in st.detail, st.detail)


def test_weekly_boundary():
    print("[周度 4 小时偏移]", flush=True)
    # 2026-12-21 是周一；03:59 仍算上一周（W51），04:00 起算 W52
    before = datetime(2026, 12, 21, 3, 59)
    after = datetime(2026, 12, 21, 4, 0)
    check("周一 03:59 归上一周", ps.week_period(before).endswith("W51"), ps.week_period(before))
    check("周一 04:00 归本周", ps.week_period(after).endswith("W52"), ps.week_period(after))

    spec = _spec(ps.CYCLE_WEEKLY)
    st = ps.evaluate(spec, stored="2026-W52", enabled=True, now=after)
    check("本周已确认 → done", st.status == ps.STATUS_DONE, st.status)
    st = ps.evaluate(spec, stored="2026-W46", enabled=True, now=NOW)
    check("5 周前的标记 → overdue", st.status == ps.STATUS_OVERDUE, st.status)
    check("周度文案带周期数", "已过 5 个周期" in st.detail, st.detail)


def test_interval():
    print("[N 天周期]", flush=True)
    spec = _spec(ps.CYCLE_INTERVAL, interval_days=7)
    st = ps.evaluate(spec, stored="2026-12-16", enabled=True, now=NOW)
    check("4 天前 → done", st.status == ps.STATUS_DONE, st.status)
    st = ps.evaluate(spec, stored="2026-12-10", enabled=True, now=NOW)
    check("10 天前 → overdue", st.status == ps.STATUS_OVERDUE, st.status)
    check("间隔文案带阈值", "阈值 7 天" in st.detail, st.detail)


def test_version():
    print("[版本周期]", flush=True)
    spec = _spec(ps.CYCLE_VERSION)
    st = ps.evaluate(spec, stored="4.7|2026-12-18", enabled=True, now=NOW)
    check("42 天内 → done", st.status == ps.STATUS_DONE, st.status)
    st = ps.evaluate(spec, stored="4.7|2026-11-01", enabled=True, now=NOW)
    check("超过 42 天 → overdue", st.status == ps.STATUS_OVERDUE, st.status)
    check("版本文案带天数", "49 天前" in st.detail, st.detail)


def test_attention():
    print("[告警口径]", flush=True)
    spec = _spec(ps.CYCLE_WEEKLY)
    fresh = ps.evaluate(spec, stored=ps.week_period(NOW), enabled=False, now=NOW)
    check("刚停用的交接项不刷告警", ps.needs_attention(fresh) is False, fresh.detail)

    stale = ps.evaluate(spec, stored="2026-W46", enabled=False, now=NOW)
    check("停用且 2 个周期以上没确认 → 要提醒", ps.needs_attention(stale) is True, stale.detail)

    never = ps.evaluate(spec, stored=None, enabled=True, now=NOW)
    check("从无记录 → 要提醒", ps.needs_attention(never) is True, never.detail)

    done = ps.evaluate(spec, stored=ps.week_period(NOW), enabled=True, now=NOW)
    check("已确认 → 不提醒", ps.needs_attention(done) is False, done.detail)

    line = ps.format_line(stale)
    check("format_line 带 emoji 与原因", "⏭" in line and "外部脚本" in line, line)


def test_wiring():
    print("[接线]", flush=True)
    try:
        from game_auto.runtime import task_batch_runner as tbr
    except Exception as exc:  # noqa: BLE001 - 缺 GUI 依赖的沙箱直接跳过
        print(f"  SKIP 无法导入 task_batch_runner: {exc}", flush=True)
        return

    check("存在 _periodic_specs", hasattr(tbr, "_periodic_specs"))
    check("存在 _report_periodic_status", hasattr(tbr, "_report_periodic_status"))

    specs = tbr._periodic_specs()
    keys = {s.flow_key for s in specs}
    for expected in (
        "HSR_MONTHLY",          # 崩铁余烬兑换（交三月七）
        "ZZZ_MONTHLY",          # 绝区零信号残响
        "ZZZ_LOGISTICS_MONTHLY",
        "ZZZ_BANGBOO_MONTHLY",
        "NTE_MONTHLY",
        "AZUR_MONTHLY",
        "ZZZ_NOTORIOUS_HUNT",   # 恶名狩猎（交一条龙）
        "HSR_VERSION_SHOP",
        "HSR_VERSION_SIGNIN",
        "WUWA_VERSION_SHOP",
        "NTE_VERSION_SHOP",
        "NTE_VERSION_SIGNIN",
        "EF_WAR_ECHO",
    ):
        check(f"巡检覆盖 {expected}", expected in keys, sorted(keys))

    cycles = {s.flow_key: s.cycle for s in specs}
    check("恶名狩猎按周度判", cycles.get("ZZZ_NOTORIOUS_HUNT") == ps.CYCLE_WEEKLY, cycles.get("ZZZ_NOTORIOUS_HUNT"))
    check("戏言成真按版本判", cycles.get("HSR_VERSION_SHOP") == ps.CYCLE_VERSION, cycles.get("HSR_VERSION_SHOP"))
    check("战争回响按 N 天判", cycles.get("EF_WAR_ECHO") == ps.CYCLE_INTERVAL, cycles.get("EF_WAR_ECHO"))

    src = Path(tbr.__file__).read_text(encoding="utf-8")
    check("批次收尾确实调用了巡检", "_report_periodic_status(controller, report, warnings)" in src)


def main():
    test_monthly()
    test_weekly_boundary()
    test_interval()
    test_version()
    test_attention()
    test_wiring()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
