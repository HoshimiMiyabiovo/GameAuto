"""ok-ap 一键日常汇总解析器。

ok-ap 有两代汇总落点，都要扫：

1. 旧版：``%TEMP%/ok-ap/一键日常/``（≤ 2026-11 的 ok-script）；
2. 2026-12 起的新版：``<ok-ap 安装根>/data/apps/ok-ap/working/user_data/reports/ok-ap/一键日常/``，
   安装根从 app_config 里 AzurPromilia 的启动器路径反推。

只盯 %TEMP% 会让蓝原的日常明细、日志复核与短时长复核从 2026-12-01 起全部失明
（2026-12-13 事故：日报里只剩一行「默认脚本」，看不出是委托每日挂了）。汇总按
「执行状态」区分完成、部分失败、异常结束和未开始；只有状态为「完成」且至少一项
成功、没有失败项才判成功。

活跃度不在汇总里（ok-ap 的 ClaimDailyTask 从不打印这个数，2026-12-24 查证）：
`parse_latest_ok_ap_report` 会把旁路探针当天的读数（`services/azur_activity_record`，
来源 `runtime/azur_promilia_activity_probe`）补成一行「日常活跃」，让"活跃度没满
但脚本报成功"这种情况在日报里看得见。
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .utils import today_key
from . import azur_activity_record

LOGGER = logging.getLogger("GameAutomation")
RESET_HOUR = 4

_REPORT_NAME_RE = re.compile(r"^一键日常_(\d{8}_\d{6})(?:_\d+)?\.txt$")
_FAILURE_DETAIL_RE = re.compile(r"^-\s*(.+?)\s*:\s*(.+)$")
_STATUS_PRIORITY = {"skipped": 1, "success": 2, "failed": 3}

# ok-ap 以 --headless 启动时 locale 取默认 en_US（未走 GUI 的 ui_config 语言设置），
# 汇总里的任务名会被它自己的 i18n 翻成英文。UI 不能直接展示这些名字，统一归一成
# ok-ap 配置与中文汇总里的原名；映射键覆盖三种 DailyTask 子任务。
_TASK_NAME_ZH: Dict[str, str] = {
    "Home Daily": "家园每日",
    "Commission Daily": "委托每日",
    "Daily Claim": "每日收菜",
}


def _localize_task_name(name: str) -> str:
    cleaned = name.strip()
    return _TASK_NAME_ZH.get(cleaned, cleaned)


def _today_key() -> str:
    """今天的日期键（按 RESET_HOUR=4 分界，凌晨 4 点前算前一天）。"""
    return today_key(RESET_HOUR)


def _temp_roots() -> List[Path]:
    """旧版汇总的临时根目录候选（去重、只留存在的；全都没有时回退默认 temp）。"""
    raw_candidates = [
        os.environ.get("TEMP"),
        os.environ.get("TMP"),
        tempfile.gettempdir(),
    ]
    if os.name == "nt":
        raw_candidates.append(str(Path.home() / "AppData" / "Local" / "Temp"))
    roots: List[Path] = []
    seen: set[str] = set()
    for raw in raw_candidates:
        if not raw:
            continue
        path = Path(raw)
        key = os.path.normcase(str(path))
        if key in seen or not path.is_dir():
            continue
        seen.add(key)
        roots.append(path)
    return roots or [Path(tempfile.gettempdir())]


def _ok_ap_install_root() -> Optional[Path]:
    """从 app_config 反推 ok-ap 安装根；拿不到配置返回 None。

    新版 ok-ap 把汇总写在安装目录自己的 ``data/apps/ok-ap/working/user_data/``
    下，不再写 %TEMP%。这里只反推目录，存在性交给查找函数判断——配置读失败
    不能拖垮日志解析，退化成只扫临时目录（旧版行为）。
    """
    try:
        from ..settings import get_app_config

        config = get_app_config("AzurPromilia") or {}
    except Exception as exc:  # noqa: BLE001 - 配置层异常不该让日常解析整段失败
        LOGGER.debug("[ok-ap] 读取应用配置失败，只扫临时目录: %s", exc)
        return None
    discovery = config.get("_discovery")
    discovery = discovery if isinstance(discovery, dict) else {}
    for raw in (
        config.get("launcher"),
        config.get("script_exe_path"),
        discovery.get("launcher"),
        discovery.get("script_exe_path"),
    ):
        text = str(raw or "").strip()
        if text:
            return Path(text).parent
    return None


def _report_dirs(base_dir: str | Path | None = None) -> List[Path]:
    """所有可能存放 ok-ap「一键日常」汇总的目录（保序去重）。

    base_dir 是测试/显式指定入口：把临时根换成它，等价于旧版只看一处。
    """
    if base_dir is not None:
        return [Path(base_dir) / "ok-ap" / "一键日常"]
    dirs: List[Path] = [root / "ok-ap" / "一键日常" for root in _temp_roots()]
    install_root = _ok_ap_install_root()
    if install_root is not None:
        dirs.append(
            install_root
            / "data"
            / "apps"
            / "ok-ap"
            / "working"
            / "user_data"
            / "reports"
            / "ok-ap"
            / "一键日常"
        )
    unique: List[Path] = []
    seen: set[str] = set()
    for path in dirs:
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def _report_stamp(path: Path) -> str:
    match = _REPORT_NAME_RE.match(path.name)
    return match.group(1) if match else ""


def _report_sort_key(path: Path) -> tuple[str, float, str]:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return _report_stamp(path), mtime, path.name


def find_today_ok_ap_report(base_dir: str | Path | None = None) -> Optional[Path]:
    """返回今天最新的一份 ok-ap 汇总；新旧目录都扫，跨目录按时间戳取最新。

    文件名时间戳（``一键日常_YYYYMMDD_HHMMSS``）是唯一排序依据：旧目录里残留
    的隔天文件本来就会被 today 过滤掉，同秒冲突再按 mtime 兜底。
    """
    today = _today_key().replace("-", "")
    candidates: List[Path] = []
    for report_dir in _report_dirs(base_dir):
        if not report_dir.is_dir():
            continue
        for path in report_dir.glob("一键日常_*.txt"):
            if path.is_file() and _report_stamp(path).startswith(today):
                candidates.append(path)
    return max(candidates, key=_report_sort_key) if candidates else None


def _parse_task_list(text: str) -> List[str]:
    return [
        _localize_task_name(item)
        for item in text.split(",")
        if item.strip() and item.strip() != "无"
    ]


def _record_tasks(task_states: Dict[str, str], status: str, names: List[str]) -> None:
    for name in names:
        previous = task_states.get(name)
        if previous is None or _STATUS_PRIORITY[status] > _STATUS_PRIORITY[previous]:
            task_states[name] = status


def parse_ok_ap_report(file_path: str | Path) -> Optional[Dict[str, Any]]:
    """解析单份 ok-ap 汇总，返回与每日进度卡片一致的数据结构。"""
    path = Path(file_path)
    try:
        content = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        LOGGER.warning("[ok-ap] 读取汇总失败: %s", exc)
        return None

    lines = content.splitlines()
    report_time = ""
    if lines:
        match = re.match(r".+执行情况汇总\s*-\s*(.+)", lines[0].strip())
        if match:
            report_time = match.group(1).strip()

    raw_status = ""
    for line in lines:
        match = re.match(r"执行状态:\s*(.+)", line.strip())
        if match:
            raw_status = match.group(1).strip()
            break

    task_states: Dict[str, str] = {}
    failure_details: Dict[str, List[str]] = {}
    exception_lines: List[str] = []
    current_section: Optional[str] = None
    in_exception = False

    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped == "异常信息:":
            in_exception = True
            current_section = None
            continue
        if in_exception:
            if stripped:
                exception_lines.append(stripped)
            else:
                in_exception = False
            continue

        detail_match = _FAILURE_DETAIL_RE.match(stripped)
        if detail_match:
            task_name = _localize_task_name(detail_match.group(1))
            message = detail_match.group(2).strip()
            failure_details.setdefault(task_name, []).append(message)
            continue

        if stripped == "成功任务:":
            current_section = "success"
            continue
        if stripped == "失败任务:":
            current_section = "failed"
            continue
        if stripped == "跳过任务:":
            current_section = "skipped"
            continue
        if not stripped:
            current_section = None
            continue
        if current_section:
            _record_tasks(task_states, current_section, _parse_task_list(stripped))

    failed_tasks = [name for name, status in task_states.items() if status == "failed"]
    success_tasks = [name for name, status in task_states.items() if status == "success"]
    skipped_tasks = [name for name, status in task_states.items() if status == "skipped"]
    exception_text = "\n".join(exception_lines).strip()

    tasks_data: List[Dict[str, str]] = []
    errors: List[str] = []
    if exception_text:
        errors.append(exception_text)
    for task_name, status in task_states.items():
        message = ""
        if status == "failed":
            message = "；".join(dict.fromkeys(failure_details.get(task_name, []))) or "未知原因"
            errors.append(f"{task_name}: {message}")
        tasks_data.append({
            "task_key": task_name,
            "task_name": task_name,
            "status": status,
            "message": message,
        })

    if raw_status not in ("完成", "部分失败", "异常结束") and not errors:
        errors.append(f"执行状态: {raw_status or '未知'}")

    total = len(task_states)
    stamp = _report_stamp(path)
    log_date = report_time[:10] or (
        f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}" if len(stamp) >= 8 else ""
    )
    return {
        "game_key": "azur_promilia",
        "game_name": "蓝色星原：旅谣",
        "uid": "",
        "nickname": "ok-ap",
        "is_all_success": raw_status == "完成" and not failed_tasks and bool(success_tasks),
        "has_failed": bool(failed_tasks) or raw_status in ("部分失败", "异常结束"),
        "progress_percent": int(len(success_tasks) * 100 / total) if total else 0,
        "tasks": tasks_data,
        "errors": errors,
        "report_time": report_time,
        "raw_status": raw_status,
        "log_date": log_date,
        "success_count": len(success_tasks),
        "failed_count": len(failed_tasks),
        "skipped_count": len(skipped_tasks),
    }


def parse_latest_ok_ap_report() -> Optional[Dict[str, Any]]:
    """解析今天最新的 ok-ap 汇总；今天没跑则返回 None。

    汇总本身没有活跃度（ok-ap 不读也不打印），这一行来自旁路探针的落盘
    （`services/azur_activity_record`，见 `runtime/azur_promilia_activity_probe`）。
    """
    report = find_today_ok_ap_report()
    if not report:
        return None
    data = parse_ok_ap_report(report)
    if data is None:
        return None
    return attach_activity_task(data)


def attach_activity_task(
    data: Dict[str, Any],
    record: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """把当天旁路读到的活跃度补成一行任务（原地改 data 并返回）。

    口径（2026-12-24 用户口径："活跃没满也算成功根本不知道"）：

    - status：满 100 → success；未满 → pending（**不是 failed**：日常该领的都领了，
      只是活跃度没刷满，不能因此触发整轮重试或者把卡片染红）；
    - message：``60/100（未满，差 40）``，一眼看出差多少；
    - progress_percent / progress_source：有读数时用真实比例（60%）并把来源标成
      这一行，避免卡片仍显示 "脚本 100%" 与"未完成"打架；
    - 读不到（record 为空）就原样返回，**不加占位行**——没有就是没有。

    刻意**没有**把「日常活跃」登记进 `KEY_PROGRESS_TASKS`：那会让完成判定、
    历史完成率统计和「今日已完成跳过」全部改口径，影响面远超"看得见"这个需求。
    """
    if record is None:
        record = azur_activity_record.load_record()
    if not record:
        return data
    current = int(record.get("current") or 0)
    total = int(record.get("total") or 0)
    if total <= 0:
        return data
    name = azur_activity_record.TASK_NAME
    task = {
        "task_key": name,
        "task_name": name,
        "status": "success" if current >= total else "pending",
        "message": azur_activity_record.describe(record),
        "source": str(record.get("source") or "screen_ocr"),
        "extra": {
            "current": current,
            "total": total,
            "source": str(record.get("source") or "screen_ocr"),
        },
    }
    tasks = list(data.get("tasks") or [])
    tasks = [t for t in tasks if (t.get("task_name") or t.get("task_key")) != name]
    tasks.append(task)
    data["tasks"] = tasks
    try:
        data["progress_percent"] = min(int(current / total * 100), 100)
        data["progress_source"] = name
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    data["activity"] = {
        "current": current,
        "total": total,
        "source": task["source"],
        "raw": str(record.get("raw") or ""),
        "updated_at": str(record.get("updated_at") or ""),
    }
    return data

