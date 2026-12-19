"""ok-ww（鸣潮自动化工具）日常任务执行情况日志解析器。

ok-ww 执行时会在日志目录下生成形如 `ok-script.log`（当前）或
`ok-script.YYYY-MM-DD.log`（历史归档）的文件。日志中包含任务状态行：

    YYYY-MM-DD HH:MM:SS,mmm INFO TaskExecutor DailyTask:info_set current task XXX
    YYYY-MM-DD HH:MM:SS,mmm INFO TaskExecutor DailyTask:Task completed
    YYYY-MM-DD HH:MM:SS,mmm INFO TaskExecutor TaskExecutor:Successfully Executed Task, Exiting Game and App!

内置 okww（module_mode v3.8.3）的日志没有逐子任务 `Task completed`，
只有任务切换行和最终的 `DailyTask:Daily Task Completed`，因此这里：
  * 完成标记同时认 `Task completed` / `Daily Task Completed`；
  * 切换到下一子任务时，视为上一子任务已完成；
  * 只有出现整体成功标记，才把本轮仍 pending 的子任务补齐为 success。

只要日志中出现 `Successfully Executed Task, Exiting Game and App!` 就算整体成功。

**归属哪一天必须按 4:00 分界，不能按文件日期**（2026-12-19 事故）：`ok-script.log`
是滚动文件，12-19 凌晨 00:12 那次一条龙其实是 12-18 游戏日的日常，但文件首行日期是
12-19，`find_today_ok_ww_log` 会把它整个当「今天的日志」。所以解析前先按窗口切：
文件日期 == 今天时，只保留今天 4:00 之后的行；切完窗口里连一行 `DailyTask:` 都没有
（只把 ok-ww 界面打开过、或者日志全是凌晨残留）→ 今日未跑，返回 None，桥上走
「未开始」占位；窗口内有 `open_daily` 却没收尾标志 → 真中断，仍判失败。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from .utils import load_app_config_json_cached, read_text_tail, today_key

LOGGER = logging.getLogger("GameAutomation")
RESET_HOUR = 4

_APP_CONFIG_PATH = Path(__file__).resolve().parents[3] / "app_config.json"

SUCCESS_MARKER = "Successfully Executed Task, Exiting Game and App!"
# 外置壳：DailyTask:Task completed；内置 okww（module_mode v3.8.3）：
# DailyTask:Daily Task Completed。两种都认，否则模块模式日志里所有子任务
# 永远停在 pending、progress_percent=0（2026-11-17 实锤）。
TASK_COMPLETED_MARKERS = (
    "DailyTask:Task completed",
    "DailyTask:Daily Task Completed",
)
RUN_START_MARKER = "DailyTask:open_daily"
# 「今天到底跑没跑过日常」的最小证据：窗口内出现过任意 DailyTask 行
# （open_daily / info_set current task / click …都算）。只有启动与 OCR 初始化行的
# 日志 = 只把 ok-ww 界面打开了，不算跑过（2026-12-19 事故，见 parse_ok_ww_log）。
# 注意 init 行里的任务清单是 `['src.task.DailyTask', 'DailyTask']`，不带冒号，
# 用带冒号的 "DailyTask:" 做痕迹不会误命中配置行。
RUN_TRACE_MARKER = "DailyTask:"

# 子任务名 → 中文显示名（键名同时也是日志中的关键词）
SUBTASK_NAMES: Dict[str, str] = {
    "open_daily": "打开每日任务",
    "claim daily": "领取每日奖励",
    "claim mail": "领取邮件",
    "battle pass": "战斗通行证",
    "check weekly garden": "周常花园",
}

LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})[,.]\d+\s+\w+\s+\S+\s+(.+)$"
)
ALREADY_DONE_RE = re.compile(r"DailyTask:(.+) already completed")
CANNOT_RE = re.compile(r"DailyTask:can not (.+), maybe ended")


def _today_key() -> str:
    """今天的日期键（按 RESET_HOUR=4 分界，凌晨 4 点前算前一天）。"""
    return today_key(RESET_HOUR)


def _ok_ww_log_dir() -> Optional[Path]:
    """从 app_config.json 读取 ok-ww 日常日志目录。"""
    try:
        if not _APP_CONFIG_PATH.is_file():
            return None
        config = load_app_config_json_cached(_APP_CONFIG_PATH)
        apps = config.get("apps") or {}
        ww_cfg = apps.get("WutheringWaves") or {}
        discovery = ww_cfg.get("_discovery") or {}
        monitors = discovery.get("monitors") or {}
        monitor_cfg = monitors.get("ok_ww_daily_log_monitor") or {}
        log_dir = str(monitor_cfg.get("log_dir", "") or "").strip()
        return Path(log_dir) if log_dir else None
    except Exception as exc:
        LOGGER.warning("[ok-ww] 读取日志目录配置失败: %s", exc)
        return None


def _detect_log_date(path: Path) -> Optional[str]:
    """读取日志文件前几行，提取日期（YYYY-MM-DD）。"""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            for _ in range(50):
                line = handle.readline()
                if not line:
                    break
                m = re.match(r"^(\d{4}-\d{2}-\d{2}) ", line)
                if m:
                    return m.group(1)
    except OSError as exc:
        LOGGER.debug("[ok-ww] 读取日志日期失败: %s", exc)
    return None


def find_today_ok_ww_log() -> Optional[Path]:
    """找到今天的 ok-ww 日志文件（按 4:00 分界）。

    只保证「文件的日期是今天」，不保证「今天跑过日常」——后者由
    `parse_ok_ww_log` 的 RUN_TRACE_MARKER 判定（ok-ww 只要被打开就会写日志）。
    """
    log_dir = _ok_ww_log_dir()
    if log_dir is None or not log_dir.exists():
        return None
    today = _today_key()

    archived = log_dir / f"ok-script.{today}.log"
    if archived.is_file():
        return archived

    current = log_dir / "ok-script.log"
    if current.is_file():
        log_date = _detect_log_date(current)
        if log_date == today:
            return current

    return None


def _today_window_start(lines: List[str]) -> Optional[int]:
    """返回「今天 4:00 之后第一行」的下标；整份日志都在 4:00 之前则返回 None。

    游戏日以 4:00 分界（RESET_HOUR），而 `find_today_ok_ww_log` 认的是**文件日期**：
    `ok-script.log` 是滚动文件，12-19 凌晨 00:12 那次一条龙属于 12-18 游戏日，
    文件首行日期却是 12-19。不切窗口的话，早上一开每日进度就会把「凌晨那次没收尾
    的 run」当成今天的失败（2026-12-19 事故：00:07 启动、00:12 跑日常、00:16 手动
    关掉，08:53 卡片红底「有失败 · 未检测到任务完成标志」）。

    文件日期不是今天（历史归档、套件回放）时一律返回 0：口径不变，整文件解析。
    """
    today = _today_key()
    try:
        reset_at = datetime.strptime(today, "%Y-%m-%d").replace(hour=RESET_HOUR)
    except ValueError as exc:
        LOGGER.debug("[ok-ww] 今日日期键异常，跳过 4:00 窗口: %s", exc)
        return 0
    for idx, line in enumerate(lines):
        m = LOG_LINE_RE.match(line)
        if not m:
            continue
        if m.group(1) != today:
            return 0  # 历史日志：整文件照旧解析
        try:
            ts = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if ts >= reset_at:
            return idx
    # 今天没有一行落在 4:00 之后：整份文件都是凌晨残留（上一个游戏日的尾巴）
    return None


def parse_ok_ww_log(file_path: str | Path) -> Optional[Dict[str, Any]]:
    """解析单个 ok-ww 日志文件，返回每日进度数据结构。

    返回 None 表示「今天没跑日常」（不是失败）：窗口内没有任何 `DailyTask:` 行，
    或者整份日志都在今天 4:00 之前（属于上一个游戏日）。
    """
    try:
        content = read_text_tail(file_path)  # 尾部限读（审计 P2-4）
    except Exception as exc:
        LOGGER.warning("[ok-ww] 读取日志失败: %s", exc)
        return None

    lines = content.splitlines()

    # 先按 4:00 分界切窗口：凌晨那次 run 属于前一个游戏日，不能算进今天的记录
    window_start = _today_window_start(lines)
    if window_start is None:
        LOGGER.info("[ok-ww] 日志内容全部在今天 4:00 之前（属上一个游戏日），按今日未跑处理: %s",
                    file_path)
        return None
    lines = lines[window_start:]

    # 窗口内有没有真跑过：ok-ww 只被打开过界面（鸣潮专项页点启动、或者它自己起来
    # 又被关掉）时，日志里只有 init / OCR 初始化 / 窗口创建行。旧逻辑「找不到
    # open_daily 就整文件当一次 run」会把这种空转日志解析成
    # errors=["未检测到任务完成标志"]、is_all_success=False，一开每日进度先报红叉。
    # 口径：窗口内没有任何 DailyTask 行 = 今天没跑 → None 走「未开始」占位；
    # 有 open_daily 却没收尾的仍按失败（真中断）。
    if not any(RUN_TRACE_MARKER in line for line in lines):
        LOGGER.info("[ok-ww] 日志里没有日常任务运行痕迹，按今日未跑处理: %s", file_path)
        return None
    # 找到最后一次 run 的起始位置（open_daily）
    last_run_start = -1
    for i, line in enumerate(lines):
        if RUN_START_MARKER in line:
            last_run_start = i

    if last_run_start < 0:
        # 没有找到 open_daily，尝试用整个文件
        last_run_start = 0

    run_lines = lines[last_run_start:]

    # 检查整体成功标志
    overall_success = any(SUCCESS_MARKER in line for line in run_lines)
    task_completed = any(
        marker in line for line in run_lines for marker in TASK_COMPLETED_MARKERS
    )

    # 提取子任务和它们的状态
    subtasks: List[Dict[str, str]] = []
    seen_tasks: set[str] = set()
    current_task: Optional[str] = None
    report_time = ""

    for line in run_lines:
        m = LOG_LINE_RE.match(line)
        if not m:
            continue
        date_str = m.group(1)
        time_str = m.group(2)
        body = m.group(3)

        # 更新报告时间（取最后一行的时间戳）
        report_time = f"{date_str} {time_str}"

        # 检测 "already completed" → 标记为 already
        done_m = ALREADY_DONE_RE.search(body)
        if done_m:
            task_keyword = done_m.group(1).strip()
            _mark_subtask(subtasks, task_keyword, "already", "已完成，跳过")
            continue

        # 检测 "can not XXX, maybe ended" → 标记为 already
        cannot_m = CANNOT_RE.search(body)
        if cannot_m:
            task_keyword = cannot_m.group(1).strip()
            _mark_subtask(subtasks, task_keyword, "already", "已完成，跳过")
            continue

        # 检测子任务开始：同时匹配 info_set current task XXX 和 standalone DailyTask:XXX
        # 注意：开始行只代表「开始执行」，不能直接记成功；成功只认 Task completed /
        # already completed / can not ... maybe ended。旧实现把开始行记 success，
        # 导致脚本中途退出时仍算出 100%（2026-11-02 实跑事故）。
        if "DailyTask:" in body and "already completed" not in body and "can not" not in body:
            for keyword in SUBTASK_NAMES:
                if keyword in body:
                    # 内置 okww（module_mode）不再逐子任务打 "Task completed"，
                    # 只在中途切换 current task；能切到下一项说明上一项已跑完。
                    if current_task and keyword != current_task:
                        _mark_subtask_done_if_pending(subtasks, current_task)
                    current_task = keyword
                    if keyword not in seen_tasks:
                        seen_tasks.add(keyword)
                        subtasks.append({
                            "task_key": keyword,
                            "task_name": SUBTASK_NAMES[keyword],
                            "status": "pending",
                            "message": "进行中",
                        })
                    break

        # 任务完成行 → 当前子任务成功（兼容外置壳与内置 runner 两种标记）
        if any(marker in line for marker in TASK_COMPLETED_MARKERS) and current_task:
            _mark_subtask_done_if_pending(subtasks, current_task)

        # 检测 ERROR 行 → 标记当前子任务为 failed
        if " ERROR " in line and "DailyTask:" in body:
            if current_task:
                _mark_subtask(subtasks, current_task, "failed", body.split("DailyTask:")[-1].strip())

    # 整体成功标志是最终裁决：内置 runner 的日志可能没有逐子任务完成行，
    # 只要末尾 Successfully Executed Task，本轮已开始的子任务都算完成。
    if overall_success:
        for st in subtasks:
            if st["status"] == "pending":
                st["status"] = "success"
                st["message"] = "任务完成"

    # 如果没有提取到任何子任务，但有成功标志，添加一个汇总任务
    if not subtasks and overall_success:
        subtasks.append({
            "task_key": "daily",
            "task_name": "每日任务",
            "status": "success",
            "message": "",
        })

    has_failed = any(t["status"] == "failed" for t in subtasks)
    progress_percent = int(
        sum(1 for t in subtasks if t["status"] in ("success", "already"))
        / max(len(subtasks), 1) * 100
    )

    errors: List[str] = []
    for t in subtasks:
        if t["status"] == "failed":
            errors.append(f"{t['task_name']} 失败")
    if not overall_success and not task_completed:
        errors.append("未检测到任务完成标志")

    return {
        "game_key": "wuwa",
        "game_name": "鸣潮",
        "uid": "",
        "nickname": "ok-ww",
        "is_all_success": overall_success,
        "has_failed": has_failed,
        "progress_percent": progress_percent,
        "tasks": subtasks,
        "errors": errors,
        "report_time": report_time,
    }


def _mark_subtask_done_if_pending(subtasks: List[Dict[str, str]],
                                  task_keyword: str) -> None:
    """把仍在 pending 的子任务标 success；已 failed/already 的不覆盖。"""
    for st in subtasks:
        if task_keyword in st["task_key"]:
            if st["status"] == "pending":
                st["status"] = "success"
                st["message"] = "任务完成"
            return


def _mark_subtask(subtasks: List[Dict[str, str]], task_keyword: str,
                   status: str, message: str) -> None:
    """根据关键词匹配子任务并更新状态。"""
    for st in subtasks:
        if task_keyword in st["task_key"]:
            st["status"] = status
            st["message"] = message
            return


def parse_latest_ok_ww_log() -> Optional[Dict[str, Any]]:
    """解析今天的 ok-ww 日志文件，今天没跑则返回 None。"""
    log_file = find_today_ok_ww_log()
    if log_file is None:
        return None
    return parse_ok_ww_log(log_file)
