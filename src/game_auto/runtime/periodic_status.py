"""周期项状态巡检：把活交给外部脚本之后，也要能回答「到底做没做」。

背景（2026-12-20 用户定案，原话「不能说给别人了就不管了一问三不知」）：
把月商店/周常交出去（崩铁余烬兑换→三月七、绝区零恶名狩猎→OneDragon 一条龙）后，
调度层只打一行「流程已禁用，跳过（由外部脚本负责）」就再无下文——调度不跑，
标记不写，报告里也没有这一项，过几周问「买了吗/打了吗」就完全答不出。
交接不等于免责：至少要说清「最后一次确认是什么时候」「本期超期没有」。

本模块只做纯计算，不碰 IO、不点游戏、不写库：
    spec   = PeriodicSpec(flow_key, label, cycle, interval_days=..., …)
    state  = evaluate(spec, stored=<task_meta 原值>, enabled=<流程开关>)
    line   = format_line(state)

标记键一律复用 `runtime/periodic_keys.py` 里那几个 `*_meta_key()`，本模块不自己
拼 key（全库唯一口径，别再造第二份；`background_template_runner` 从同一处 import
再导出，`external_handoff` 也用同一份周键）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

from . import periodic_keys

# 周期类型：与 background_template_runner / task_batch_runner 的四套门控一一对应
CYCLE_MONTHLY = "monthly"    # 自然月 YYYY-MM（周一无关）
CYCLE_WEEKLY = "weekly"      # ISO 周，周一 04:00 刷新
CYCLE_VERSION = "version"    # 版本号变化，≥42 天 CD 兜底
CYCLE_INTERVAL = "interval"  # 距上次成功 ≥N 天

# 状态码
STATUS_DONE = "done"          # 本期已确认
STATUS_OVERDUE = "overdue"    # 本期未确认（有历史记录，但已过期）
STATUS_HANDOFF = "handoff"    # 流程停用：本期由外部脚本负责，本项目只保留最后确认时间
STATUS_NEVER = "never"        # 从无任何确认记录

# 版本周期没有版本号可读时的兜底 CD（与版本周期门控同口径）
VERSION_CD_DAYS = periodic_keys.VERSION_CYCLE_CD_DAYS
# 交接项「这么久没更新就该提醒一句」的阈值（周期数）
_HANDOFF_ALERT_CYCLES = 2


@dataclass(frozen=True)
class PeriodicSpec:
    """一个周期项的静态身份（流程 key + 展示名 + 周期类型）。"""

    flow_key: str
    label: str
    cycle: str
    interval_days: int = 0


@dataclass(frozen=True)
class PeriodicState:
    """一次巡检的结论。"""

    spec: PeriodicSpec
    status: str
    stored: str = ""
    period: str = ""       # 本期键（YYYY-MM / YYYY-Www / 日期），version 周期留空
    age_days: Optional[int] = None
    detail: str = ""


def month_period(now: Optional[datetime] = None) -> str:
    """本期自然月键（YYYY-MM）。"""
    return (now or datetime.now()).strftime("%Y-%m")


def week_period(now: Optional[datetime] = None) -> str:
    """本期的 ISO 周键，**整体后移 4 小时**。

    绝区零是周一 04:00 刷新：周一 01:00 跑的时候游戏里还是上一周，
    不后移就会把标记写到新的一周。口径与门控侧**同一份实现**
    （periodic_keys.weekly_flow_week_key），不存在两处漂移。
    """
    return periodic_keys.weekly_flow_week_key(now)


def meta_key(spec: PeriodicSpec) -> str:
    """该周期项在 workflow.sqlite3 的 task_meta 键（复用门控侧同一份实现）。"""
    if spec.cycle == CYCLE_MONTHLY:
        return periodic_keys.monthly_flow_meta_key(spec.flow_key)
    if spec.cycle == CYCLE_WEEKLY:
        return periodic_keys.weekly_flow_meta_key(spec.flow_key)
    if spec.cycle == CYCLE_VERSION:
        return periodic_keys.version_cycle_meta_key(spec.flow_key)
    return periodic_keys.interval_flow_meta_key(spec.flow_key)


def _parse_stored_date(stored: str) -> Optional[date]:
    """从标记值里抠出日期：支持 `YYYY-MM-DD`、`<版本>|YYYY-MM-DD`。"""
    text = (stored or "").strip()
    if not text:
        return None
    tail = text.split("|")[-1].strip()[:10]
    try:
        return date.fromisoformat(tail)
    except ValueError:
        return None


def _period_start(cycle: str, stored: str, now: datetime) -> Optional[date]:
    """该标记所属周期的起始日（用于算「多久没更新」）。

    月/周标记本身不带日期，只能按周期键反推：月 → 该月 1 号；
    周 → 该 ISO 周的周一。反推失败返回 None（age 就报不出来，不硬猜）。
    """
    text = (stored or "").strip()
    if cycle == CYCLE_MONTHLY and len(text) == 7 and text[4] == "-":
        try:
            year, month = int(text[:4]), int(text[5:7])
            return date(year, month, 1)
        except ValueError:
            return None
    if cycle == CYCLE_WEEKLY and "-W" in text:
        try:
            year_s, week_s = text.split("-W", 1)
            return date.fromisocalendar(int(year_s), int(week_s), 1)
        except (ValueError, TypeError):
            return None
    return None


def _age_days(spec: PeriodicSpec, stored: str, now: datetime) -> Optional[int]:
    """距最后确认过去多少天（算不出就 None）。"""
    if spec.cycle in (CYCLE_VERSION, CYCLE_INTERVAL):
        stamp = _parse_stored_date(stored)
    else:
        stamp = _period_start(spec.cycle, stored, now)
    if stamp is None:
        return None
    return max((now.date() - stamp).days, 0)


def _cycle_count(spec: PeriodicSpec, stored: str, now: datetime) -> Optional[int]:
    """距最后确认过了几个周期（月/周）；算不出返回 None。"""
    start = _period_start(spec.cycle, stored, now)
    if start is None:
        return None
    if spec.cycle == CYCLE_MONTHLY:
        return (now.year - start.year) * 12 + (now.month - start.month)
    if spec.cycle == CYCLE_WEEKLY:
        today = now.date()
        return max((today - start).days // 7, 0)
    return None


def evaluate(
    spec: PeriodicSpec,
    *,
    stored: Optional[str],
    enabled: bool,
    now: Optional[datetime] = None,
) -> PeriodicState:
    """判定一个周期项此刻的状态（纯函数，无 IO）。"""
    now = now or datetime.now()
    stored = (stored or "").strip()

    if spec.cycle == CYCLE_MONTHLY:
        period = month_period(now)
        current = stored == period
    elif spec.cycle == CYCLE_WEEKLY:
        period = week_period(now)
        current = stored == period
    elif spec.cycle == CYCLE_INTERVAL:
        period = now.strftime("%Y-%m-%d")
        stamp = _parse_stored_date(stored)
        days = spec.interval_days or 0
        current = bool(stamp) and days > 0 and (now.date() - stamp).days < days
    else:  # CYCLE_VERSION：版本号由调用方决定，这里只按 42 天兜底算「够不够旧」
        period = ""
        stamp = _parse_stored_date(stored)
        current = bool(stamp) and (now.date() - stamp).days < VERSION_CD_DAYS

    age = _age_days(spec, stored, now)

    if not enabled:
        # 停用 ≠ 没做过：把最后确认时间摆出来，别让「已停用」变成黑箱
        detail = (
            f"流程已停用，由外部脚本负责；最后确认 {stored}"
            if stored
            else "流程已停用，由外部脚本负责；本项目从无确认记录"
        )
        return PeriodicState(spec, STATUS_HANDOFF, stored, period, age, detail)

    if not stored:
        return PeriodicState(spec, STATUS_NEVER, stored, period, age, "从无确认记录")

    if current:
        return PeriodicState(
            spec, STATUS_DONE, stored, period, age, f"{stored} 已确认"
        )

    if spec.cycle == CYCLE_VERSION:
        detail = f"版本可能已变化（最后确认 {stored}，{age} 天前）" if age is not None else f"最后确认 {stored}"
    elif spec.cycle == CYCLE_INTERVAL:
        detail = f"距上次成功 {age} 天（阈值 {spec.interval_days} 天）"
    else:
        cycles = _cycle_count(spec, stored, now)
        detail = (
            f"本期 {period} 未确认（最后确认 {stored}，已过 {cycles} 个周期）"
            if cycles is not None
            else f"本期 {period} 未确认（最后确认 {stored}）"
        )
    return PeriodicState(spec, STATUS_OVERDUE, stored, period, age, detail)


def needs_attention(state: PeriodicState) -> bool:
    """这条状态是否值得进报告/告警。

    交接项给两周期宽限：刚停用那几周还天天刷「外部负责」只是噪音，
    连续两个周期没确认才算「真的没人管」。
    """
    if state.status in (STATUS_OVERDUE, STATUS_NEVER):
        return True
    if state.status == STATUS_HANDOFF:
        if not state.stored:
            return True
        cycles = _cycle_count(state.spec, state.stored, datetime.now())
        if cycles is not None:
            return cycles >= _HANDOFF_ALERT_CYCLES
        if state.age_days is not None:
            return state.age_days >= _HANDOFF_ALERT_CYCLES * VERSION_CD_DAYS
    return False


_ICONS = {
    STATUS_DONE: "✅",
    STATUS_OVERDUE: "⚠️",
    STATUS_HANDOFF: "⏭",
    STATUS_NEVER: "❓",
}


def format_line(state: PeriodicState) -> str:
    """一行人类可读状态（日志与批次报告共用同一文案）。"""
    icon = _ICONS.get(state.status, "•")
    return f"{state.spec.label}：{icon} {state.detail}"


__all__ = [
    "CYCLE_MONTHLY",
    "CYCLE_WEEKLY",
    "CYCLE_VERSION",
    "CYCLE_INTERVAL",
    "STATUS_DONE",
    "STATUS_OVERDUE",
    "STATUS_HANDOFF",
    "STATUS_NEVER",
    "VERSION_CD_DAYS",
    "PeriodicSpec",
    "PeriodicState",
    "month_period",
    "week_period",
    "meta_key",
    "evaluate",
    "needs_attention",
    "format_line",
]
