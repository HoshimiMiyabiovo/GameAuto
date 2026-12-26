"""崩坏：星穹铁道 March7thAssistant 日常任务日志解析器。

日志位于 March7thAssistant 安装目录的 `logs/` 下，按日期命名 `YYYY-MM-DD.log`。
日志行格式::

    YYYY-MM-DD HH:MM:SS,mmm | LEVEL | 消息

关键任务完成标志（2026-11-27 实锤校正，v2.2.0.3 真实日志 11-21~11-26）：
- 副本战斗：结算行「已结算 N 次」（每场战斗结算必打；旧文案
  「副本任务完成」该版本从不存在，曾导致每天被补判「未执行 → failed」），
  失败时打「清体力未完成 {error}」（config.yaml 消息模板 InstanceNotCompleted）
- 每日实训已完成 / 实训分数已达标
- 邮件奖励已领取

月度任务标志（2026-12-01 接入，v2026.11.24 真实日志 11-01~12-01）：
- 余烬兑换：当月首跑逐件打「余烬兑换购买成功：{商品名}」；已购满后每天打
  「余烬兑换每月自动购买尚未刷新」（11-01 首跑 / 11-02~11-30 / 12-01 实锤，
  30/30 天都有标志行 → 无行补「未执行 → failed」）
- 自塑尘脂合成：当月首跑「自塑尘脂合成完成」×2（每月上限 2 个）；老版本
  （≤11-19 日志）已购满后打「自塑尘脂自动合成尚未刷新」，v2026.11.24 起
  已购满后**不打任何行**（11-20~11-30 实锤）→ 无行不产出任务、不补判，
  口径与余烬兑换刻意不对等（见 MONTHLY_TASK_MARKERS 注释）
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from .utils import load_app_config_json_cached, read_text_tail, today_key

LOGGER = logging.getLogger("GameAutomation")
RESET_HOUR = 4

_APP_CONFIG_PATH = Path(__file__).resolve().parents[3] / "app_config.json"

LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}),\d+\s+\|\s+(\w+)\s+\|\s+(.+)$"
)

TASK_MARKERS: List[Dict[str, Any]] = [
    # 副本战斗（清体力/开拓力）：success 首位保留旧文案兼容旧版；「已结算」是
    # v2.2.0.3 结算行（「已结算 6 次」）的包含匹配，6 天实锤每天都有。
    # failed 标志命中 → status=failed 且 message 带脚本原因；都不命中 → 补「未执行」。
    {"key": "副本战斗", "name": "副本战斗（开拓力）",
     "success": ["副本任务完成", "已结算"], "failed": ["清体力未完成"]},
    {"key": "每日实训", "name": "每日实训",
     "success": ["每日实训已完成", "实训分数已达标"], "failed": []},
    {"key": "邮件", "name": "邮件",
     "success": ["邮件奖励已领取"], "failed": []},
]

# 月度任务（2026-12-01 定案接入日报："知道跑没跑"）。三月七每天一条龙都会
# 尝试：当月首跑执行并打成功行，之后每天打「尚未刷新」。
# - 余烬兑换 30/30 天都有标志行（11-01~12-01 实锤）→ 无标志行 = 任务被禁用/
#   没跑到，走通用「未执行 → failed」补判；
# - 自塑尘脂合成 v2026.11.24 起已购满后不打任何行（11-20~11-30 连续 11 天零行
#   且当天其余任务全部正常，是**新版常态**）→ 无行不产出、不补判，刻意与
#   余烬兑换口径不对等——统一成"无行即失败"会造成 11 天误报红叉。
# failed 标志不设：30 天日志从未出现失败文案（不重蹈「副本任务完成」之鉴，
# 参照 05-daily-progress 2026-11-27 条目——没见过的文案不写进标志表）。
MONTHLY_TASK_MARKERS: List[Dict[str, Any]] = [
    {"key": "ember_exchange", "name": "余烬兑换",
     "success_prefix": "余烬兑换购买成功：",
     "not_refresh": "余烬兑换每月自动购买尚未刷新",
     "require_daily": True},
    {"key": "resin_craft", "name": "自塑尘脂合成",
     "success_prefix": "自塑尘脂合成完成",
     "not_refresh": "自塑尘脂自动合成尚未刷新",
     "require_daily": False},
]


def _parse_monthly_task(lines: List[str], task_def: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """解析月度任务（余烬兑换/自塑尘脂合成），行序最后一次命中说了算。

    当月首跑：逐件「余烬兑换购买成功：{商品名}」/「自塑尘脂合成完成」×N
      → success，message 聚合明细（已购商品列表 / 合成次数）；
    已购满：「…尚未刷新」→ already（本月份额已用完，UI 显示 ✔）；
    无任何标志行 → None（由调用方按 require_daily 决定是否补「未执行」）。
    同一天先买成功再补跑（第二次打「尚未刷新」）→ 最后命中 already。
    """
    success_prefix = task_def["success_prefix"]
    not_refresh = task_def["not_refresh"]
    status: Optional[str] = None
    message = ""
    last_time = ""
    bought: List[str] = []   # 余烬兑换已购商品名（去重保序）
    done_count = 0           # 合成完成次数

    for line in lines:
        m = LOG_LINE_RE.match(line)
        if not m:
            continue
        date_str, time_str, body = m.group(1), m.group(2), m.group(4)
        if not_refresh in body:
            status = "already"
            message = "本月份额已用完（脚本提示尚未刷新）"
            last_time = f"{date_str} {time_str}"
        elif success_prefix in body:
            status = "success"
            done_count += 1
            if task_def["key"] == "ember_exchange":
                item = body.split("：", 1)[-1].strip()
                if item and item not in bought:
                    bought.append(item)
            last_time = f"{date_str} {time_str}"

    if status is None:
        return None
    if status == "success" and task_def["key"] == "ember_exchange":
        message = f"已购 {len(bought)} 件：{'、'.join(bought)}" if bought else "购买成功"
    elif status == "success":
        message = f"合成完成 ×{done_count}"
    return {
        "task_key": task_def["key"],
        "task_name": task_def["name"],
        "status": status,
        "message": message,
        "last_time": last_time,
    }


def _today_key() -> str:
    """今天的日期键（按 RESET_HOUR=4 分界，凌晨 4 点前算前一天）。"""
    return today_key(RESET_HOUR)


def _configured_log_dir() -> Optional[Path]:
    """从 app_config.json 的 starrail_daily_log_monitor 读日志目录（缓存值）。

    这个值是路径发现的**缓存**，三月七自更新换目录后会过期（2026-12-19
    v2026.12.16 起设置/记录搬到 userdata/，日志目录随之从 <根>/logs 变成
    <根>/userdata/logs）。故本函数只负责"读出配置里写的那个路径"，
    是否还存在由调用方判断。
    """
    try:
        if not _APP_CONFIG_PATH.is_file():
            return None
        config = load_app_config_json_cached(_APP_CONFIG_PATH)
        apps = config.get("apps") or {}
        hsr_cfg = apps.get("HonkaiStarRail") or {}
        discovery = hsr_cfg.get("_discovery") or {}
        monitors = discovery.get("monitors") or {}
        monitor_cfg = monitors.get("starrail_daily_log_monitor") or {}
        log_dir = str(monitor_cfg.get("log_dir", "") or "").strip()
        return Path(log_dir) if log_dir else None
    except Exception as exc:
        LOGGER.warning("[starrail] 读取日志目录配置失败: %s", exc)
        return None


def _starrail_log_dir() -> Optional[Path]:
    """三月七脚本日志目录：配置的缓存路径若还在就用它，失效则实时重新定位。

    2026-12-22 崩铁误判事故：三月七 12-19 升级后日志目录从 <根>/logs 迁到
    <根>/userdata/logs，app_config 里缓存的旧路径已不存在 -> 日报解析器
    find_today_starrail_log() 返回 None -> 监控判「游戏退出但脚本没交作业」，
    实际崩铁当天日常全部跑完（12:11:45~12:17:30 五项全 success）。

    自愈口径见 services/march7th_paths.py（安装根 + userdata/logs -> logs）。
    """
    configured = _configured_log_dir()
    if configured is not None and configured.is_dir():
        return configured
    try:
        from .march7th_paths import resolve_log_dir

        discovered = resolve_log_dir()
    except Exception as exc:
        LOGGER.warning("[starrail] 重新定位三月七日志目录失败: %s", exc)
        return configured
    if discovered is not None:
        LOGGER.info("[starrail] 日志目录缓存已失效，改用实时定位: %s", discovered)
        return discovered
    return configured


def find_today_starrail_log() -> Optional[Path]:
    """找到今天的星铁日志文件，按 4:00 分界。"""
    log_dir = _starrail_log_dir()
    if log_dir is None or not log_dir.exists():
        return None
    today = _today_key()
    log_file = log_dir / f"{today}.log"
    if log_file.is_file():
        return log_file
    return None


def parse_starrail_log(file_path: str | Path) -> Optional[Dict[str, Any]]:  # noqa: C901
    """解析单个星铁日志文件，返回每日进度数据结构。"""
    try:
        content = read_text_tail(file_path)  # 尾部限读（审计 P2-4）
    except Exception as exc:
        LOGGER.warning("[starrail] 读取日志失败: %s", exc)
        return None

    lines = content.splitlines()

    subtasks: List[Dict[str, Any]] = []
    report_time = ""

    # 实训分数（活跃度）：March7th 在实训检查时打 INFO 行
    #   当前累计分数：600/500
    # 一天只会涨不会跌，取最后一次；「每日实训已完成」隐含分数已达标（500/500）
    score_re = re.compile(r"当前累计分数：(\d+)\s*/\s*(\d+)")
    activity: Optional[Dict[str, int]] = None
    daily_training_done = False

    for task_def in TASK_MARKERS:
        task_key = task_def["key"]
        task_name = task_def["name"]
        success_markers = task_def["success"]
        failed_markers = task_def.get("failed") or []

        status = "pending"
        message = ""
        last_time = ""

        for line in lines:
            m = LOG_LINE_RE.match(line)
            if not m:
                continue
            date_str = m.group(1)
            time_str = m.group(2)
            body = m.group(4)

            sm = score_re.search(body)
            if sm:
                activity = {
                    "current": int(sm.group(1)),
                    "total": int(sm.group(2)),
                }
            if "每日实训已完成" in body:
                daily_training_done = True

            # 成功/失败标志都按行序覆盖：最后一次命中说了算（failed 在前、
            # 结算行在后 → 最终 success；反之亦然）。行内先试 success，
            # 同行同时命中两类标志时 success 优先（几乎不可能出现）。
            for marker in success_markers:
                if marker in body:
                    status = "success"
                    message = marker
                    last_time = f"{date_str} {time_str}"
                    break
            else:
                for marker in failed_markers:
                    if marker in body:
                        status = "failed"
                        message = body  # 带脚本报错详情，比「未执行」信息量大
                        last_time = f"{date_str} {time_str}"
                        break

        if last_time and last_time > report_time:
            report_time = last_time

        if status in ("success", "failed"):
            subtasks.append({
                "task_key": task_key,
                "task_name": task_name,
                "status": status,
                "message": message,
            })

    # 月度任务（余烬兑换/自塑尘脂合成）：解析见 _parse_monthly_task；
    # 「尚未刷新」→ already 也计入 success_count，不拖垮整体完成度。
    for task_def in MONTHLY_TASK_MARKERS:
        monthly = _parse_monthly_task(lines, task_def)
        if monthly is None:
            continue
        subtasks.append({
            "task_key": monthly["task_key"],
            "task_name": monthly["task_name"],
            "status": monthly["status"],
            "message": monthly["message"],
        })
        if monthly["last_time"] and monthly["last_time"] > report_time:
            report_time = monthly["last_time"]

    if activity is None and daily_training_done:
        activity = {"current": 500, "total": 500}
    if activity is not None and activity.get("total", 0) > 0:
        cur, total = activity["current"], activity["total"]
        subtasks.append({
            "task_key": "daily_activity",
            "task_name": "活跃度",
            "status": "success" if cur >= total else "pending",
            "message": f"{cur}/{total}",
            "extra": {"current": cur, "total": total},
        })

    has_failed = any(t["status"] == "failed" for t in subtasks)
    success_count = sum(1 for t in subtasks if t["status"] in ("success", "already"))
    # 分母用实际产出任务数（含活跃度）：固定用 len(TASK_MARKERS) 会把附加的
    # 活跃度任务算成超 100%（2026-11-27 实跑 4/3=133%）。
    progress_percent = int(success_count / max(len(subtasks), 1) * 100)

    errors: List[str] = []
    # 月度任务只有 require_daily=True（余烬兑换，30/30 天有标志行）参与
    # 「未执行」补判；自塑尘脂合成无行是 v2026.11.24 起的新版常态，不补判
    # （见 MONTHLY_TASK_MARKERS 注释，口径刻意不对等）。
    for task_def in TASK_MARKERS + [td for td in MONTHLY_TASK_MARKERS if td.get("require_daily")]:
        found = any(t["task_key"] == task_def["key"] for t in subtasks)
        if not found:
            subtasks.append({
                "task_key": task_def["key"],
                "task_name": task_def["name"],
                "status": "failed",
                "message": "未执行",
            })
            errors.append(f"{task_def['name']} 未执行")

    # failed 标志显式命中的任务同样不算整体成功（此前口径里 failed 数组是
    # 死代码，is_all_success 只看「未执行」补判，两者不一致）。
    overall_success = len(errors) == 0 and not has_failed

    if not report_time:
        for line in reversed(lines):
            m = LOG_LINE_RE.match(line)
            if m:
                report_time = f"{m.group(1)} {m.group(2)}"
                break

    return {
        "game_key": "honkai_sr",
        "game_name": "崩坏：星穹铁道",
        "uid": "",
        "nickname": "March7th",
        "is_all_success": overall_success,
        "has_failed": has_failed or not overall_success,
        "progress_percent": progress_percent,
        "tasks": subtasks,
        "errors": errors,
        "report_time": report_time,
    }


def parse_latest_starrail_log() -> Optional[Dict[str, Any]]:
    """解析今天的星铁日志文件，今天没跑则返回 None。"""
    log_file = find_today_starrail_log()
    if log_file is None:
        return None
    return parse_starrail_log(log_file)
