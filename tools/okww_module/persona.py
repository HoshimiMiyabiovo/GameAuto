"""Axis-transparent input jitter for ok-ww combat attack fill.

This module is loaded *inside* the ok-ww runtime process by
``tools/okww_module/runner.py``.  It monkey-patches ok-ww's own input layer so
that attack-fill clicks are not perfectly periodic, **without changing the
rotation timeline**:

* The mean click cadence stays at ok-ww's native rate (no CPS cap, no
  slow-down).  Every jitter sample is signed (``-jitter..+jitter``) and lands in a
  running ledger, so the cumulative deviation from the native schedule can
  never exceed ``max_debt_ms`` (default 30 ms).  That is what keeps buff
  windows and the axis clock aligned: 拟人靠"不规则"，不靠"变慢"。
* Only attack-fill clicks are touched.  State-gated loops (skill release
  ``click_resonance``, ``click_echo``, ``click_liberation``, char switch
  ``switch_next_char``, retry helpers ``wait_until`` / ``click_with_interval``) are
  excluded by a frame whitelist/blacklist; those steps own the axis clock and
  must never be delayed.
* ``check_interval`` (ok-script's rate gate) gets the same signed jitter, so
  ``normal_attack_until_can_switch`` style loops stay mean-preserving too.

Config (``data/okww/persona.json``, see ``tools/okww_module/persona.example.json``)::

    {
      "enabled": true,
      "jitter": 0.12,          # ±12% of the native gap, zero-mean
      "max_debt_ms": 30,       # |cumulative deviation| cap
      "base_interval": 0.1,    # ok-ww native attack-fill gap
      "jitter_interval_gate": true
    }

Missing file / ``enabled=false`` = the plugin installs nothing at all (default
off).  After enabling, run one real rotation and compare the axis timestamps
before/after: total drift must stay in single-digit ms.
"""

from __future__ import annotations

import functools
import json
import logging
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("game_auto.okww.persona")
_ACTIVE: Optional["PersonaJitter"] = None

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "jitter": 0.12,
    "max_debt_ms": 30.0,
    "base_interval": 0.1,
    "jitter_interval_gate": True,
}

# 普攻填充：只允许这些函数发出的中心左键被抖。
FILL_FUNCTIONS = frozenset({
    "continues_normal_attack",
    "normal_attack",
    "normal_attack_until_can_switch",
    "continues_click_until",
})

# 状态门控循环：命中即放弃抖动（这些循环的节奏就是轴的时间基准）。
STATE_FUNCTIONS = frozenset({
    "click_resonance",
    "click_echo",
    "click_liberation",
    "click_with_interval",
    "switch_next_char",
    "wait_until",
    "wait_scene",
    "perform_intro",
    "send_resonance_key",
    "send_echo_key",
    "send_liberation_key",
})

_FRAME_SCAN_DEPTH = 10


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class PersonaSettings:
    enabled: bool = True
    jitter: float = 0.12
    max_debt_ms: float = 30.0
    base_interval: float = 0.1
    jitter_interval_gate: bool = True
    seed: Optional[int] = None

    @property
    def max_debt(self) -> float:
        return max(0.0, float(self.max_debt_ms)) / 1000.0

    @property
    def fill_functions(self) -> frozenset:
        return FILL_FUNCTIONS


def settings_from_dict(data: Optional[Dict[str, Any]]) -> PersonaSettings:
    data = data if isinstance(data, dict) else {}
    raw_seed = data.get("seed")
    return PersonaSettings(
        enabled=bool(data.get("enabled", True)),
        jitter=_clamp(float(data.get("jitter", DEFAULT_CONFIG["jitter"])), 0.0, 0.5),
        max_debt_ms=_clamp(float(data.get("max_debt_ms", DEFAULT_CONFIG["max_debt_ms"])), 0.0, 500.0),
        base_interval=_clamp(float(data.get("base_interval", DEFAULT_CONFIG["base_interval"])), 0.02, 0.5),
        jitter_interval_gate=bool(data.get("jitter_interval_gate", True)),
        seed=int(raw_seed) if raw_seed not in (None, "") else None,
    )


def load_settings(path: Optional[str]) -> PersonaSettings:
    if not path:
        return PersonaSettings(enabled=False)
    config_path = Path(path)
    if not config_path.is_file():
        logger.info("persona config not found, plugin stays off: %s", config_path)
        return PersonaSettings(enabled=False)
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - a bad config must not break automation
        logger.warning("persona config read failed (%s), plugin stays off: %s", exc, config_path)
        return PersonaSettings(enabled=False)
    settings = settings_from_dict(raw)
    logger.info(
        "persona config loaded: enabled=%s jitter=%.3f max_debt_ms=%.0f base=%.3fs gate=%s",
        settings.enabled,
        settings.jitter,
        settings.max_debt_ms,
        settings.base_interval,
        settings.jitter_interval_gate,
    )
    return settings


def _frame_context() -> str:
    """返回当前输入调用所处的上下文：'fill' / 'state' / ''。

    从内向外扫栈：先命中状态门控函数就判 state（即使外层是 continues_normal_attack，
    例如 click_resonance_if_ready 分支），先命中普攻填充函数才判 fill。
    """
    try:
        frame = sys._getframe(2)
    except ValueError:
        return ""
    for _ in range(_FRAME_SCAN_DEPTH):
        if frame is None:
            break
        name = frame.f_code.co_name
        if name in STATE_FUNCTIONS:
            return "state"
        if name in FILL_FUNCTIONS:
            return "fill"
        frame = frame.f_back
    return ""


class PersonaJitter:
    """Zero-mean cadence jitter with a bounded phase ledger."""

    def __init__(self, settings: PersonaSettings, *, rng: Optional[random.Random] = None):
        self.settings = settings
        self._rng = rng or random.Random(settings.seed)
        self.debt = 0.0          # 累计额外时间；正 = 比原生慢，负 = 允许还账
        self.credit = 0.0        # 待还的"欠债"（来自负样本），在后续 sleep 里扣掉
        self.clicks = 0
        self.jittered = 0
        self.added_sec = 0.0
        self.repaid_sec = 0.0
        self.gate_calls = 0
        self.peak_debt = 0.0

    # ------------------------------------------------------------------ 判定
    def should_jitter(self, *, x: int, y: int, name: Optional[str], key: str, move: bool) -> bool:
        if not self.settings.enabled:
            return False
        # BaseWWTask.click 会把中心点击换成真实坐标，所以必须在包装层看原始入参：
        # x/y = -1 且无 name、左键、不移动 = 普攻填充点击。
        if x != -1 or y != -1:
            return False
        if name or move or key != "left":
            return False
        return _frame_context() == "fill"

    # ------------------------------------------------------------------ 预算
    def _draw_extra(self) -> float:
        jitter = self.settings.jitter
        if jitter <= 0:
            return 0.0
        cap = self.settings.max_debt
        raw = self._rng.uniform(-jitter, jitter) * self.settings.base_interval
        # 债务上限：正/负样本都夹在 ±cap 内，保证"欠的"能还上、"多的"不再叠加。
        return _clamp(raw, -cap - self.debt, cap - self.debt)

    def apply_click(self) -> None:
        """在原始 click 返回后调用：要么补睡，要么记账等到下次 sleep 还。"""
        if not self.settings.enabled:
            return
        self.clicks += 1
        extra = self._draw_extra()
        if extra > 0:
            time.sleep(extra)
            self.debt += extra
            self.added_sec += extra
            self.jittered += 1
        elif extra < 0:
            # 不能凭空"快进"：把欠的时间记成 credit，由后续 sleep 抵扣。
            self.credit += -extra
            self.debt += extra
            self.jittered += 1
        self.peak_debt = max(self.peak_debt, abs(self.debt))
        if abs(self.debt) > self.settings.max_debt * 1.5:
            # 理论不可达（样本与 credit 均已夹取）；兜底防漂移。
            logger.warning("persona ledger out of bound (%.4fs), reset", self.debt)
            self.debt = 0.0
            self.credit = 0.0

    def adjust_sleep(self, timeout: float) -> float:
        """普攻填充里的 sleep：把已记账的欠账在这里真正还掉（不再重复记账）。"""
        if not self.settings.enabled or self.credit <= 0 or timeout <= 0:
            return timeout
        spend = min(self.credit, timeout)
        # debt 在 apply_click 里已经记过这笔负样本，这里只兑现，不再重复加减。
        self.credit -= spend
        self.repaid_sec += spend
        return timeout - spend

    def adjust_interval(self, interval: float) -> float:
        """ok-script 的 check_interval 门槛：同样的零均值抖动。"""
        if not self.settings.enabled or interval <= 0:
            return interval
        if not self.settings.jitter_interval_gate:
            return interval
        if _frame_context() != "fill":
            return interval
        jitter = self.settings.jitter
        if jitter <= 0:
            return interval
        self.gate_calls += 1
        cap = self.settings.max_debt
        raw = self._rng.uniform(-jitter, jitter) * interval
        raw = _clamp(raw, -cap - self.debt, cap - self.debt)
        self.debt += raw
        return max(0.0, interval + raw)

    # ------------------------------------------------------------------ 指标
    def snapshot(self) -> Dict[str, Any]:
        return {
            "clicks": self.clicks,
            "jittered": self.jittered,
            "added_ms": round(self.added_sec * 1000.0, 1),
            "repaid_ms": round(self.repaid_sec * 1000.0, 1),
            "debt_ms": round(self.debt * 1000.0, 1),
            "peak_debt_ms": round(self.peak_debt * 1000.0, 1),
            "gate_calls": self.gate_calls,
            "jitter": self.settings.jitter,
            "max_debt_ms": self.settings.max_debt_ms,
        }


def get_jitter(task) -> Optional[PersonaJitter]:
    return getattr(task, "_gameauto_persona", None)


def install(
    config_path: Optional[str],
    *,
    logger_override=None,
    rng: Optional[random.Random] = None,
) -> Optional[PersonaSettings]:
    """Patch ok-ww input paths.  Returns None when the plugin is off."""
    global logger, _ACTIVE
    if logger_override is not None:
        logger = logger_override

    settings = load_settings(config_path)
    if not settings.enabled:
        logger.info("persona plugin disabled (no config or enabled=false)")
        return None
    return install_with_settings(settings, rng=rng)


def install_with_settings(
    settings: PersonaSettings,
    *,
    rng: Optional[random.Random] = None,
) -> PersonaSettings:
    global _ACTIVE
    _ACTIVE = PersonaJitter(settings, rng=rng)

    from src.task import BaseWWTask  # type: ignore[import-not-found]

    task_cls = BaseWWTask.BaseWWTask
    if getattr(task_cls, "_gameauto_persona_installed", False):
        return settings

    original_click = task_cls.click
    original_sleep = task_cls.sleep
    original_check_interval = task_cls.check_interval

    def _task_jitter(task) -> Optional[PersonaJitter]:
        jitter = getattr(task, "_gameauto_persona", None)
        if jitter is None:
            jitter = _ACTIVE
            if jitter is not None:
                task._gameauto_persona = jitter
        return jitter

    @functools.wraps(original_click)
    def persona_click(self, x=-1, y=-1, move_back=False, name=None, interval=-1, move=False,
                      down_time=0.01, after_sleep=0, key="left"):
        jitter = _task_jitter(self)
        jittered = jitter is not None and jitter.should_jitter(
            x=x, y=y, name=name, key=key, move=move
        )
        result = original_click(
            self, x, y, move_back, name, interval, move, down_time, after_sleep, key
        )
        # 被 check_interval 拒掉的点击（返回 False）没有真的发出去，不能算一次填充：
        # 否则会在"空转"轮次里白白记账/补睡，等于偷偷降频。
        if jittered and result:
            jitter.apply_click()
        return result

    @functools.wraps(original_sleep)
    def persona_sleep(self, timeout):
        jitter = _task_jitter(self)
        # 只抵扣"普攻填充自己的间隔睡眠"（约 base_interval 量级）；更长的
        # after_sleep/动画等待一律不动，免得把别的时序也改了。
        if jitter is not None and jitter.credit > 0 and _frame_context() == "fill":
            base = jitter.settings.base_interval
            timeout = float(timeout)
            if abs(timeout - base) <= base * 0.5:
                timeout = jitter.adjust_sleep(timeout)
        return original_sleep(self, timeout)

    @functools.wraps(original_check_interval)
    def persona_check_interval(self, interval):
        jitter = _task_jitter(self)
        if jitter is not None and interval > 0:
            interval = jitter.adjust_interval(float(interval))
        return original_check_interval(self, interval)

    task_cls.click = persona_click
    task_cls.sleep = persona_sleep
    task_cls.check_interval = persona_check_interval
    task_cls._gameauto_persona_installed = True

    logger.info(
        "persona installed: jitter=%.3f max_debt_ms=%.0f base=%.3fs gate=%s",
        settings.jitter,
        settings.max_debt_ms,
        settings.base_interval,
        settings.jitter_interval_gate,
    )
    return settings


def task_metrics(task) -> Dict[str, Any]:
    jitter = getattr(task, "_gameauto_persona", None)
    return jitter.snapshot() if jitter is not None else {}
