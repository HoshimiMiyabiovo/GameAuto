"""外部脚本交接进度监控（2026-12-20）。

用户定案：「如果是交由外部软件执行，应当监控进度，不能说给别人了就不管了
一问三不知」。`periodic_status` 只能读本项目自己的 `task_meta` 标记，交接出去
的两项永远停在「最后确认 W46 / 从无确认记录」——不是没做，是本项目没去看。

本模块只读外部工具自己的状态文件，不启动、不点击、不写任何东西：

1. 崩铁每月商店（三月七小助手）：
   `<March7th>/userdata/config.yaml` 的四个「上次成功」时间戳
   （星轨专票 / 星轨通票 / 命运的足迹 / 自塑尘脂）。
   时间戳落在本月 = 本月已买；落在上月 = 本月未确认。
2. 绝区零恶名狩猎（OneDragon 一条龙）：
   `<OneDragon>/config/01/app_run_record/notorious_hunt.yml` 的
   `left_times`（每周 3 次，剩余次数）、`dt`（最近运行日期）、`run_status`。
   `3 - left_times` = 本周已完成次数；`dt` 不在本周 = 本周还没开跑。
3. 崩铁货币战争周常（三月七）：`config.yaml` 的 `currencywars_enable` +
   `currencywars_timestamp`（上次完成积分奖励时间），按周刷新。
4. 崩铁历战余响周常（三月七，每周 3 次周本）：`echo_of_war_enable` +
   `echo_of_war_timestamp`（上次完成 3 次的时间），按周刷新。
5. 绝区零丽都周纪（OneDragon，每周积分上限 8000）：
   `app_run_record/ridu_weekly.yml` 的 `dt` + `run_status`，按周刷新。
6. 白银之城每月商店（ok-sp 一条龙内嵌月度检测，每月 1 号刷新，买满审视弹/解谜弹）：
   `<ok-sp>/configs/OneDragonTask.json`（开关「商城月度采购」/ 兼容旧键 `Run Mall Monthly`）、
   `<ok-sp>/configs/mall-monthly-state.json`（`purchased_month` + `updated_at`）与
   `<ok-sp>/configs/daily-pending.json`（`ActionJournal` 未核验购买记录）。

**只报证据，不猜**：文件缺失、字段缺失、日期解析失败都返回 unknown，
不会把「读不到」写成「已完成」；外部工具开关关闭单独报 disabled。
路径从 `app_config.json` 解析（`March7th` / `OneDragonDirect` launcher 与
`SilverPalace.module_mode.runtime_root`），也支持环境变量 `GAMEAUTO_MARCH7TH_ROOT` /
`GAMEAUTO_ONEDRAGON_ROOT` / `GAMEAUTO_OKSP_ROOT` 显式覆盖。
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..services.march7th_paths import _iter_option_paths, _launcher_root
from ..services.safe_log import safe_debug
from .periodic_keys import weekly_flow_week_key

LOGGER = logging.getLogger("GameAutomation")

# 外部进度状态（与 periodic_status 的状态码刻意分开：这里描述的是外部工具，
# 不是本项目的门控标记）
STATUS_DONE = "done"
STATUS_PARTIAL = "partial"
STATUS_WAITING = "waiting"
STATUS_DISABLED = "disabled"
STATUS_UNKNOWN = "unknown"

# 交接项 → 外部监控 key（_report_periodic_status 用它替换通用 handoff 行）
_FLOW_KEY_MAP: Dict[str, str] = {
    "HSR_MONTHLY": "hsr_march7th",
    "ZZZ_NOTORIOUS_HUNT": "zzz_onedragon",
}

# 三月七的四个崩铁月事项：(配置前缀, 展示名, 所属链路)
_M7_ITEMS: Tuple[Tuple[str, str, str], ...] = (
    ("asset_ember_special_pass", "星轨专票", "余烬兑换"),
    ("asset_ember_regular_pass", "星轨通票", "余烬兑换"),
    ("asset_ember_tracks_of_destiny", "命运的足迹", "余烬兑换"),
    ("asset_self_molding_resin", "自塑尘脂", "每月合成"),
)

_ICONS = {
    STATUS_DONE: "✅",
    STATUS_PARTIAL: "⚠️",
    STATUS_WAITING: "⏳",
    STATUS_DISABLED: "⏭",
    STATUS_UNKNOWN: "❓",
}

_ONEDRAGON_TOTAL = 3
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_OKSP_MALL_ITEMS_LABEL = "审视弹、解谜弹"
_OKSP_MALL_ACTION_NAMES = {
    "buy_audit": "审视弹",
    "buy_puzzle": "解谜弹",
}
_OKSP_MALL_SWITCH_KEYS = ("商城月度采购", "Run Mall Monthly")
_EXTERNAL_CYCLES: Dict[str, str] = {
    "hsr_march7th": "每月",
    "zzz_onedragon": "每周",
    "hsr_currencywars": "每周",
    "hsr_echo_of_war": "每周",
    "zzz_ridu_weekly": "每周",
    "sp_oksp_monthly": "每月",
}


@dataclass(frozen=True)
class ExternalProgress:
    """一个外部交接项的当前进度。"""

    key: str
    label: str
    status: str
    detail: str
    source: str = ""
    attention: bool = False


def flow_key_map() -> Dict[str, str]:
    """本项目 flow_key → 外部监控 key（供巡检替换 handoff 行）。"""
    return dict(_FLOW_KEY_MAP)


def cycle_map() -> Dict[str, str]:
    """外部监控 key → 刷新周期标签（供 GUI 与巡检展示共用单一真相）。"""
    return dict(_EXTERNAL_CYCLES)


def format_line(progress: ExternalProgress) -> str:
    """一行人类可读进度（日志与批次报告共用）。"""
    icon = _ICONS.get(progress.status, "•")
    return f"{progress.label}：{icon} {progress.detail}"


def needs_attention(progress: ExternalProgress) -> bool:
    """这条外部进度是否值得进 warnings / 告警。"""
    if progress.status in (STATUS_PARTIAL, STATUS_UNKNOWN):
        return True
    return progress.attention


def collect(now: Optional[datetime] = None) -> List[ExternalProgress]:
    """读取全部外部交接项；任何异常都收口成 unknown，绝不向上抛。"""
    now = now or datetime.now()
    readers = (
        ("hsr_march7th", "崩铁每月商店（三月七）", read_march7th_monthly),
        ("zzz_onedragon", "绝区零恶名狩猎（OneDragon）", read_onedragon_notorious),
        ("hsr_currencywars", "崩铁货币战争周常（三月七）", read_march7th_currencywars),
        ("hsr_echo_of_war", "崩铁历战余响周常（三月七）", read_march7th_echo_of_war),
        ("zzz_ridu_weekly", "绝区零丽都周纪（OneDragon）", read_onedragon_ridu_weekly),
        ("sp_oksp_monthly", "白银之城每月商店（ok-sp）", read_oksp_monthly),
    )
    out: List[ExternalProgress] = []
    for key, label, reader in readers:
        try:
            out.append(reader(now))
        except Exception as exc:  # noqa: BLE001 - 外部文件千奇百怪，巡检不能拖垮批次
            out.append(
                ExternalProgress(
                    key=key,
                    label=label,
                    status=STATUS_UNKNOWN,
                    detail=f"读取异常: {exc}",
                    attention=True,
                )
            )
    return out


# ── 路径解析 ─────────────────────────────────────────────────────────────


def _app_config(app_key: str) -> Dict:
    """取 app_config 里的单个应用配置；GUI 未加载时回退直接读 JSON。"""
    try:
        from ..settings import get_app_config

        cfg = get_app_config(app_key)
        if cfg:
            return cfg
    except Exception as exc:  # noqa: BLE001 - 巡检不依赖 GUI 运行时
        # 回退直读 JSON 前留痕：否则配置读坏会被静默当成"没配这个应用"
        safe_debug(
            LOGGER,
            "[交接巡检] get_app_config 失败，回退直读 app_config.json（app=%s）: %s",
            app_key, exc,
        )
    try:
        from ..settings.paths import APP_CONFIG_PATH

        data = json.loads(APP_CONFIG_PATH.read_text(encoding="utf-8-sig"))
        apps = data.get("apps") if isinstance(data, dict) else None
        cfg = (apps or {}).get(app_key)
        return cfg if isinstance(cfg, dict) else {}
    except Exception as exc:  # noqa: BLE001 - 配置文件缺失/损坏按无配置处理
        safe_debug(
            LOGGER,
            "[交接巡检] 直读 app_config.json 失败，按无配置处理（app=%s）: %s",
            app_key, exc,
        )
        return {}


def resolve_march7th_root() -> Optional[Path]:
    """三月七安装根目录：app_config 的 March7th launcher 或环境变量。

    口径实现在 services/march7th_paths.py（崩铁日报解析共用同一份），
    这里保留薄转发以维持既有调用方与 __all__ 导出不变。
    """
    from ..services.march7th_paths import resolve_root

    return resolve_root()


def resolve_onedragon_root() -> Optional[Path]:
    """OneDragon 安装根目录：app_config 的 OneDragonDirect launcher 或环境变量。"""
    env = os.environ.get("GAMEAUTO_ONEDRAGON_ROOT")
    if env:
        return Path(env)
    cfg = _app_config("ZenlessZoneZero")
    for opt, path in _iter_option_paths(cfg):
        name = str(opt.get("name") or "").lower()
        raw = str(path).lower()
        if name == "onedragondirect" or raw.endswith("onedragon-launcher.exe") or raw.endswith("one_dragon.bat"):
            root = _launcher_root(path)
            if root.is_dir():
                return root
    return None


def resolve_oksp_root() -> Optional[Path]:
    """ok-sp 工程根目录：环境变量或 app_config 的 SilverPalace.module_mode.runtime_root。"""
    env = os.environ.get("GAMEAUTO_OKSP_ROOT")
    if env:
        return Path(env)
    cfg = _app_config("SilverPalace")
    module = cfg.get("module_mode") if isinstance(cfg.get("module_mode"), dict) else {}
    raw = str((module or {}).get("runtime_root") or "").strip()
    if not raw:
        return None
    root = Path(raw)
    return root if root.is_dir() else None


# ── 通用读取 ─────────────────────────────────────────────────────────────


def _read_yaml(path: Path) -> Optional[Dict]:
    try:
        import yaml

        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 - 配置损坏只报 unknown，不抛
        return None


def _read_json(path: Path) -> Optional[Dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 - 外部 JSON 损坏只报 unknown，不抛
        return None


def _parse_iso_dt(value) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _as_bool(value, default: Optional[bool] = True) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    return default


def _as_int(value, default: Optional[int] = None) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _ts_to_dt(value) -> Optional[datetime]:
    try:
        stamp = float(value)
    except (TypeError, ValueError):
        return None
    if stamp <= 0:
        return None
    try:
        return datetime.fromtimestamp(stamp)
    except (OSError, OverflowError, ValueError):
        return None


def _fmt_time(value: Optional[datetime]) -> str:
    return value.strftime("%m-%d %H:%M") if value else "无记录"


def _fmt_date(value: Optional[datetime]) -> str:
    return value.strftime("%Y-%m-%d") if value else "无记录"


def _m7_config_path(root: Path) -> Optional[Path]:
    """新版 userdata/config.yaml 优先，旧版根目录 config.yaml 兜底。"""
    for relative in ("userdata/config.yaml", "config.yaml"):
        path = root / relative
        if path.is_file():
            return path
    return None


# ── 三月七：崩铁每月商店 ────────────────────────────────────────────────


def read_march7th_monthly(
    now: Optional[datetime] = None, root: Optional[Path] = None
) -> ExternalProgress:
    """读三月七 `userdata/config.yaml` 的四个「上次成功」时间戳。"""
    now = now or datetime.now()
    label = "崩铁每月商店（三月七）"
    root = Path(root) if root is not None else resolve_march7th_root()
    if root is None:
        return ExternalProgress(
            "hsr_march7th",
            label,
            STATUS_UNKNOWN,
            "找不到三月七安装目录（app_config 的 March7th launcher 未配置）",
            attention=True,
        )
    cfg_path = _m7_config_path(root)
    if cfg_path is None:
        return ExternalProgress(
            "hsr_march7th",
            label,
            STATUS_UNKNOWN,
            f"找不到三月七配置（{root / 'userdata' / 'config.yaml'}）",
            attention=True,
        )
    data = _read_yaml(cfg_path)
    if data is None:
        return ExternalProgress(
            "hsr_march7th",
            label,
            STATUS_UNKNOWN,
            f"三月七配置读取失败（{cfg_path}）",
            source=str(cfg_path),
            attention=True,
        )

    current_month = now.strftime("%Y-%m")
    done: List[Tuple[str, datetime]] = []
    stale: List[Tuple[str, Optional[datetime]]] = []
    never: List[str] = []
    disabled: List[str] = []
    missing: List[str] = []

    for prefix, name, _scope in _M7_ITEMS:
        enable_key = f"{prefix}_enable"
        stamp_key = f"{prefix}_timestamp"
        if enable_key not in data and stamp_key not in data:
            missing.append(name)
            continue
        enabled = _as_bool(data.get(enable_key), default=True)
        if enabled is False:
            disabled.append(name)
            continue
        stamp = _ts_to_dt(data.get(stamp_key))
        if stamp is None:
            never.append(name)
        elif stamp.strftime("%Y-%m") == current_month:
            done.append((name, stamp))
        else:
            stale.append((name, stamp))

    total = len(_M7_ITEMS) - len(disabled) - len(missing)
    done_names = "、".join(name for name, _ in done)
    disabled_note = f"；{'、'.join(disabled)}开关关闭" if disabled else ""
    missing_note = f"；{'、'.join(missing)}字段缺失" if missing else ""

    if total <= 0:
        if disabled:
            return ExternalProgress(
                "hsr_march7th",
                label,
                STATUS_DISABLED,
                f"开关全部关闭，不会自动买{missing_note}",
                source=str(cfg_path),
            )
        return ExternalProgress(
            "hsr_march7th",
            label,
            STATUS_UNKNOWN,
            f"三月七配置里没有余烬兑换/自塑尘脂字段（版本过旧或配置被重置）{missing_note}",
            source=str(cfg_path),
            attention=True,
        )

    latest = max((stamp for _, stamp in done), default=None)
    if done and len(done) == total:
        detail = f"本月 {len(done)}/{total} 已完成（{_fmt_time(latest)}；{done_names}）"
        return ExternalProgress(
            "hsr_march7th",
            label,
            STATUS_DONE,
            detail + disabled_note + missing_note,
            source=str(cfg_path),
            attention=bool(missing),
        )

    if done:
        pending = []
        for name, stamp in stale:
            pending.append(f"{name}未确认（上次 {_fmt_date(stamp)}）")
        pending.extend(f"{name}无记录" for name in never)
        pending.extend(f"{name}字段缺失" for name in missing)
        detail = f"本月 {len(done)}/{total}：{done_names} 已完成；{'；'.join(pending)}"
        return ExternalProgress(
            "hsr_march7th",
            label,
            STATUS_PARTIAL,
            detail + disabled_note,
            source=str(cfg_path),
            attention=True,
        )

    last = max((stamp for _, stamp in stale), default=None)
    detail = f"本月 0/{total} 未确认（最后 {_fmt_date(last)}）"
    if stale:
        detail += f"；{'、'.join(name for name, _ in stale)}仍停在上月"
    if never:
        detail += f"；{'、'.join(never)}无成功记录"
    return ExternalProgress(
        "hsr_march7th",
        label,
        STATUS_WAITING,
        detail + disabled_note + missing_note,
        source=str(cfg_path),
        # 月初 1-4 号还在正常执行窗口内，先不刷告警；5 号起仍未确认才催
        attention=now.day >= 5 or bool(missing),
    )


# ── 三月七：崩铁按周刷新的周常（货币战争 / 历战余响） ──────────────────


def _read_m7_weekly(
    now: Optional[datetime],
    root: Optional[Path],
    *,
    key: str,
    label: str,
    enable_key: str,
    stamp_key: str,
    action: str,
) -> ExternalProgress:
    """三月七「开关 + 上次完成时间戳」型周常项的通用读取。

    时间戳落在本周（weekly_flow_week_key 的后移 4 小时口径）即 done；
    落在上周即 waiting；周一到周四还没跑属正常调度窗口，周五起才催。
    只报配置里真实存在的时间戳，读不到一律 unknown，不把「没写」当完成。
    """
    now = now or datetime.now()
    root = Path(root) if root is not None else resolve_march7th_root()
    if root is None:
        return ExternalProgress(
            key, label, STATUS_UNKNOWN,
            "找不到三月七安装目录（app_config 的 March7th launcher 未配置）",
            attention=True,
        )
    cfg_path = _m7_config_path(root)
    if cfg_path is None:
        return ExternalProgress(
            key, label, STATUS_UNKNOWN,
            f"找不到三月七配置（{root / 'userdata' / 'config.yaml'}）",
            attention=True,
        )
    data = _read_yaml(cfg_path)
    if data is None:
        return ExternalProgress(
            key, label, STATUS_UNKNOWN,
            f"三月七配置读取失败（{cfg_path}）", source=str(cfg_path), attention=True,
        )

    if enable_key not in data and stamp_key not in data:
        return ExternalProgress(
            key, label, STATUS_UNKNOWN,
            f"三月七配置里没有 {stamp_key} 字段（版本过旧或配置被重置）",
            source=str(cfg_path), attention=True,
        )
    if _as_bool(data.get(enable_key), default=True) is False:
        return ExternalProgress(
            key, label, STATUS_DISABLED,
            f"{action}开关关闭，不会自动执行", source=str(cfg_path),
        )

    stamp = _ts_to_dt(data.get(stamp_key))
    if stamp is None:
        return ExternalProgress(
            key, label, STATUS_WAITING,
            f"本周暂无记录（{action}无成功记录）", source=str(cfg_path),
            attention=now.weekday() >= 4,
        )

    record_week = weekly_flow_week_key(stamp)
    current_week = weekly_flow_week_key(now)
    last = stamp.strftime("%Y-%m-%d %H:%M")
    if record_week == current_week:
        return ExternalProgress(
            key, label, STATUS_DONE,
            f"本周已完成（{action}，最近 {last}）", source=str(cfg_path),
        )
    return ExternalProgress(
        key, label, STATUS_WAITING,
        f"本周暂无记录（{action}上次 {record_week} {last}）",
        source=str(cfg_path), attention=now.weekday() >= 4,
    )


def read_march7th_currencywars(
    now: Optional[datetime] = None, root: Optional[Path] = None
) -> ExternalProgress:
    """读三月七 `currencywars_*` 的货币战争周常积分奖励进度。"""
    return _read_m7_weekly(
        now, root,
        key="hsr_currencywars",
        label="崩铁货币战争周常（三月七）",
        enable_key="currencywars_enable",
        stamp_key="currencywars_timestamp",
        action="货币战争积分奖励",
    )


def read_march7th_echo_of_war(
    now: Optional[datetime] = None, root: Optional[Path] = None
) -> ExternalProgress:
    """读三月七 `echo_of_war_*` 的历战余响（每周 3 次周本）进度。"""
    return _read_m7_weekly(
        now, root,
        key="hsr_echo_of_war",
        label="崩铁历战余响周常（三月七）",
        enable_key="echo_of_war_enable",
        stamp_key="echo_of_war_timestamp",
        action="历战余响 3 次",
    )


# ── OneDragon：绝区零恶名狩猎 ───────────────────────────────────────────


def _parse_dt(value) -> Optional[date]:
    text = str(value or "").strip()
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _onedragon_loop(root: Path) -> Optional[bool]:
    """读 OneDragon 恶名狩猎配置的 loop 开关；读不到返回 None。"""
    path = root / "config" / "01" / "one_dragon" / "notorious_hunt.yml"
    data = _read_yaml(path)
    if data is None:
        return None
    return _as_bool(data.get("loop"), default=None)


def read_onedragon_notorious(
    now: Optional[datetime] = None, root: Optional[Path] = None
) -> ExternalProgress:
    """读 OneDragon `app_run_record/notorious_hunt.yml` 的本周进度。"""
    now = now or datetime.now()
    label = "绝区零恶名狩猎（OneDragon）"
    root = Path(root) if root is not None else resolve_onedragon_root()
    if root is None:
        return ExternalProgress(
            "zzz_onedragon",
            label,
            STATUS_UNKNOWN,
            "找不到 OneDragon 安装目录（app_config 的 OneDragonDirect launcher 未配置）",
            attention=True,
        )
    record_path = root / "config" / "01" / "app_run_record" / "notorious_hunt.yml"
    if not record_path.is_file():
        return ExternalProgress(
            "zzz_onedragon",
            label,
            STATUS_UNKNOWN,
            f"找不到 OneDragon 运行记录（{record_path}）",
            attention=True,
        )
    data = _read_yaml(record_path)
    if data is None:
        return ExternalProgress(
            "zzz_onedragon",
            label,
            STATUS_UNKNOWN,
            f"OneDragon 运行记录读取失败（{record_path}）",
            source=str(record_path),
            attention=True,
        )

    dt_date = _parse_dt(data.get("dt"))
    left = _as_int(data.get("left_times"))
    run_status = _as_int(data.get("run_status"), default=0) or 0
    run_time = str(data.get("run_time") or "").strip()
    if dt_date is None or left is None:
        return ExternalProgress(
            "zzz_onedragon",
            label,
            STATUS_UNKNOWN,
            f"运行记录字段缺失/无法解析（dt={data.get('dt')!r}，left_times={data.get('left_times')!r}）",
            source=str(record_path),
            attention=True,
        )

    left = max(0, min(_ONEDRAGON_TOTAL, left))
    done = _ONEDRAGON_TOTAL - left
    record_week = weekly_flow_week_key(datetime.combine(dt_date, time(12, 0)))
    current_week = weekly_flow_week_key(now)
    loop = _onedragon_loop(root)
    loop_note = "；注意 loop=false，下周会跳过" if loop is False else ""
    status_text = {0: "未运行", 1: "成功", 2: "失败", 3: "运行中"}.get(run_status, f"状态{run_status}")
    last_run = run_time or dt_date.isoformat()

    if dt_date > now.date():
        return ExternalProgress(
            "zzz_onedragon",
            label,
            STATUS_UNKNOWN,
            f"运行记录日期在未来（dt={dt_date.isoformat()}）",
            source=str(record_path),
            attention=True,
        )

    if record_week == current_week:
        if run_status == 3 and done < _ONEDRAGON_TOTAL:
            return ExternalProgress(
                "zzz_onedragon",
                label,
                STATUS_PARTIAL,
                f"运行中（本周 {done}/{_ONEDRAGON_TOTAL}，最近 {last_run}）{loop_note}",
                source=str(record_path),
                attention=True,
            )
        if done >= _ONEDRAGON_TOTAL:
            return ExternalProgress(
                "zzz_onedragon",
                label,
                STATUS_DONE,
                f"本周 {_ONEDRAGON_TOTAL}/{_ONEDRAGON_TOTAL} 已完成（{last_run}）{loop_note}",
                source=str(record_path),
                attention=loop is False,
            )
        if done > 0:
            return ExternalProgress(
                "zzz_onedragon",
                label,
                STATUS_PARTIAL,
                f"本周 {done}/{_ONEDRAGON_TOTAL}（最近 {last_run}，{status_text}）{loop_note}",
                source=str(record_path),
                attention=True,
            )
        return ExternalProgress(
            "zzz_onedragon",
            label,
            STATUS_WAITING,
            f"本周 0/{_ONEDRAGON_TOTAL}（最近 {last_run}，{status_text}）{loop_note}",
            source=str(record_path),
            # 周一到周四还没开跑属正常调度窗口；周五起仍未记录才催
            attention=now.weekday() >= 4 or loop is False,
        )

    last_progress = f"{done}/{_ONEDRAGON_TOTAL}"
    return ExternalProgress(
        "zzz_onedragon",
        label,
        STATUS_WAITING,
        f"本周暂无记录（上次 {record_week} {last_run}，{last_progress}）{loop_note}",
        source=str(record_path),
        attention=now.weekday() >= 4 or loop is False,
    )


# ── OneDragon：绝区零丽都周纪（每周积分上限 8000） ─────────────────────


def read_onedragon_ridu_weekly(
    now: Optional[datetime] = None, root: Optional[Path] = None
) -> ExternalProgress:
    """读 OneDragon `app_run_record/ridu_weekly.yml` 的本周领奖进度。

    OneDragon 的 ridu_weekly 是「领奖」应用：把本周攒的周纪积分（上限 8000）
    领掉。记录只有 dt / run_status，没有积分数字，所以只判「本周有没有领过」，
    不假装能读到具体分数——真实文件里没有的字段绝不脑补。
    """
    now = now or datetime.now()
    label = "绝区零丽都周纪（OneDragon）"
    root = Path(root) if root is not None else resolve_onedragon_root()
    if root is None:
        return ExternalProgress(
            "zzz_ridu_weekly",
            label,
            STATUS_UNKNOWN,
            "找不到 OneDragon 安装目录（app_config 的 OneDragonDirect launcher 未配置）",
            attention=True,
        )
    record_path = root / "config" / "01" / "app_run_record" / "ridu_weekly.yml"
    if not record_path.is_file():
        return ExternalProgress(
            "zzz_ridu_weekly",
            label,
            STATUS_UNKNOWN,
            f"找不到丽都周纪运行记录（{record_path}）",
            attention=True,
        )
    data = _read_yaml(record_path)
    if data is None:
        return ExternalProgress(
            "zzz_ridu_weekly",
            label,
            STATUS_UNKNOWN,
            f"丽都周纪运行记录读取失败（{record_path}）",
            source=str(record_path),
            attention=True,
        )

    dt_date = _parse_dt(data.get("dt"))
    run_status = _as_int(data.get("run_status"), default=None)
    run_time = str(data.get("run_time") or "").strip()
    if dt_date is None or run_status is None:
        return ExternalProgress(
            "zzz_ridu_weekly",
            label,
            STATUS_UNKNOWN,
            f"运行记录字段缺失/无法解析（dt={data.get('dt')!r}，run_status={data.get('run_status')!r}）",
            source=str(record_path),
            attention=True,
        )
    if dt_date > now.date():
        return ExternalProgress(
            "zzz_ridu_weekly",
            label,
            STATUS_UNKNOWN,
            f"运行记录日期在未来（dt={dt_date.isoformat()}）",
            source=str(record_path),
            attention=True,
        )

    record_week = weekly_flow_week_key(datetime.combine(dt_date, time(12, 0)))
    current_week = weekly_flow_week_key(now)
    status_text = {0: "未运行", 1: "成功", 2: "失败", 3: "运行中"}.get(run_status, f"状态{run_status}")
    last_run = run_time or dt_date.isoformat()

    if record_week == current_week:
        if run_status == 1:
            return ExternalProgress(
                "zzz_ridu_weekly",
                label,
                STATUS_DONE,
                f"本周已领奖（{last_run}）",
                source=str(record_path),
            )
        if run_status == 3:
            return ExternalProgress(
                "zzz_ridu_weekly",
                label,
                STATUS_PARTIAL,
                f"运行中（{last_run}，{status_text}）",
                source=str(record_path),
                attention=True,
            )
        # 本周有记录但状态非成功：按失败/未运行报，需人工看一眼
        return ExternalProgress(
            "zzz_ridu_weekly",
            label,
            STATUS_PARTIAL,
            f"本周记录异常（{last_run}，{status_text}）",
            source=str(record_path),
            attention=True,
        )

    return ExternalProgress(
        "zzz_ridu_weekly",
        label,
        STATUS_WAITING,
        f"本周暂无记录（上次 {record_week} {last_run}，{status_text}）",
        source=str(record_path),
        # 周一到周四还没领属正常调度窗口；周五起仍未记录才催
        attention=now.weekday() >= 4,
    )


# ── ok-sp：白银之城每月商店（思维砂砾：审视弹 / 解谜弹） ─────────────────


def _read_oksp_mall_switch(od_path: Path) -> Tuple[Optional[bool], Optional[str]]:
    """读取 ok-sp OneDragonTask.json 里的商城月度采购开关。

    兼容 2026-12-25 迁移后的中文键「商城月度采购」与旧英文键 `Run Mall Monthly`；
    文件存在但 JSON 损坏返回 (None, 错误说明)；文件不存在或两键均缺按 ok-sp 代码默认 True。
    """
    if not od_path.is_file():
        return True, None
    data = _read_json(od_path)
    if data is None:
        return None, f"ok-sp 一条龙配置读取失败（{od_path}）"
    for key in _OKSP_MALL_SWITCH_KEYS:
        if key in data and data[key] is not None:
            parsed = _as_bool(data[key], default=None)
            if parsed is None:
                return None, f"ok-sp 一条龙配置开关无法解析（{key}={data[key]!r}）"
            return parsed, None
    return True, None


def _read_oksp_mall_pending(pending_path: Path) -> Optional[str]:
    """检查 ok-sp `configs/daily-pending.json` 是否有阻断/未核验的商城购买记录。

    只在文件存在且属于 `mall_monthly`（或文件损坏无法排除商城模块）时返回告警文案；
    其它模块的 pending 不干扰已完成的月商店状态。
    """
    if not pending_path.is_file():
        return None
    data = _read_json(pending_path)
    if data is None:
        return "存在无法读取的待核验账本（daily-pending.json），可能阻塞商城采购，请人工核对"
    if str(data.get("module_id") or "").strip() != "mall_monthly":
        return None
    action_id = str(data.get("action_id") or "").strip()
    item_name = _OKSP_MALL_ACTION_NAMES.get(action_id, action_id or "商城商品")
    reason = str(data.get("uncertain") or "").strip()
    suffix = f"：{reason}" if reason else ""
    return f"存在未核验的商城购买记录（{item_name}{suffix}），请人工核对后删除 daily-pending.json"


def read_oksp_monthly(
    now: Optional[datetime] = None, root: Optional[Path] = None
) -> ExternalProgress:
    """读 ok-sp `configs/mall-monthly-state.json` 与一条龙商城月购开关。"""
    now = now or datetime.now()
    key = "sp_oksp_monthly"
    label = "白银之城每月商店（ok-sp）"
    root = Path(root) if root is not None else resolve_oksp_root()
    if root is None:
        return ExternalProgress(
            key,
            label,
            STATUS_UNKNOWN,
            "找不到 ok-sp 目录（app_config 的 SilverPalace.module_mode.runtime_root 未配置）",
            attention=True,
        )
    configs_dir = root / "configs"
    if not configs_dir.is_dir():
        return ExternalProgress(
            key,
            label,
            STATUS_UNKNOWN,
            f"找不到 ok-sp 配置目录（{configs_dir}）",
            attention=True,
        )

    od_path = configs_dir / "OneDragonTask.json"
    state_path = configs_dir / "mall-monthly-state.json"
    pending_path = configs_dir / "daily-pending.json"

    enabled, switch_err = _read_oksp_mall_switch(od_path)
    if switch_err is not None:
        return ExternalProgress(
            key, label, STATUS_UNKNOWN, switch_err, source=str(od_path), attention=True
        )
    if enabled is False:
        return ExternalProgress(
            key,
            label,
            STATUS_DISABLED,
            "商城月度采购开关关闭，不会自动买",
            source=str(od_path),
        )

    pending_issue = _read_oksp_mall_pending(pending_path)
    current_month = now.strftime("%Y-%m")

    if not state_path.is_file():
        if pending_issue is not None:
            return ExternalProgress(
                key,
                label,
                STATUS_PARTIAL,
                f"本月采购未核验：{pending_issue}",
                source=str(pending_path),
                attention=True,
            )
        if od_path.is_file():
            return ExternalProgress(
                key,
                label,
                STATUS_WAITING,
                f"本月未确认（无成功记录；{_OKSP_MALL_ITEMS_LABEL}）",
                source=str(od_path),
                # 月初 1-4 号还在正常执行窗口内，先不刷告警；5 号起仍未确认才催
                attention=now.day >= 5,
            )
        return ExternalProgress(
            key,
            label,
            STATUS_UNKNOWN,
            f"找不到 ok-sp 月度商店状态与一条龙配置（{state_path}）",
            attention=True,
        )

    data = _read_json(state_path)
    if data is None:
        return ExternalProgress(
            key,
            label,
            STATUS_UNKNOWN,
            f"ok-sp 月度商店状态读取失败（{state_path}）",
            source=str(state_path),
            attention=True,
        )

    raw_month = data.get("purchased_month")
    purchased_month = raw_month.strip() if isinstance(raw_month, str) else ""
    if not _MONTH_RE.match(purchased_month):
        return ExternalProgress(
            key,
            label,
            STATUS_UNKNOWN,
            f"月度商店记录字段缺失/无法解析（purchased_month={raw_month!r}）",
            source=str(state_path),
            attention=True,
        )
    if purchased_month > current_month:
        return ExternalProgress(
            key,
            label,
            STATUS_UNKNOWN,
            f"月度商店记录月份在未来（purchased_month={purchased_month}）",
            source=str(state_path),
            attention=True,
        )

    updated_dt = _parse_iso_dt(data.get("updated_at"))
    if pending_issue is not None:
        month_note = f"状态记录 {purchased_month}"
        return ExternalProgress(
            key,
            label,
            STATUS_PARTIAL,
            f"本月采购待核验（{month_note}）：{pending_issue}",
            source=str(pending_path),
            attention=True,
        )

    if purchased_month == current_month:
        when = _fmt_time(updated_dt) if updated_dt is not None else purchased_month
        return ExternalProgress(
            key,
            label,
            STATUS_DONE,
            f"本月已完成（{when}；{_OKSP_MALL_ITEMS_LABEL}）",
            source=str(state_path),
        )

    last_desc = (
        f"{purchased_month}，{_fmt_date(updated_dt)}"
        if updated_dt is not None
        else purchased_month
    )
    return ExternalProgress(
        key,
        label,
        STATUS_WAITING,
        f"本月未确认（上次 {last_desc}；{_OKSP_MALL_ITEMS_LABEL}）",
        source=str(state_path),
        # 月初 1-4 号还在正常执行窗口内，先不刷告警；5 号起仍未确认才催
        attention=now.day >= 5,
    )


__all__ = [
    "STATUS_DONE",
    "STATUS_PARTIAL",
    "STATUS_WAITING",
    "STATUS_DISABLED",
    "STATUS_UNKNOWN",
    "ExternalProgress",
    "flow_key_map",
    "cycle_map",
    "format_line",
    "needs_attention",
    "collect",
    "resolve_march7th_root",
    "resolve_onedragon_root",
    "resolve_oksp_root",
    "read_march7th_monthly",
    "read_march7th_currencywars",
    "read_march7th_echo_of_war",
    "read_onedragon_notorious",
    "read_onedragon_ridu_weekly",
    "read_oksp_monthly",
]
