"""白银之城 ok-sp 日志解析器：从 ok-script 日志提取今日一条龙分步明细与异常状态。"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
import os
from pathlib import Path
import re

from .utils import load_app_config_json_cached, read_text_tail, today_key

LOGGER = logging.getLogger(__name__)

# 与其它游戏一致：凌晨 4:00 之前属于前一个游戏日（见 docs/conventions/05-daily-progress.md）
RESET_HOUR = 4

_APP_CONFIG_PATH = Path(__file__).resolve().parents[3] / "app_config.json"

_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})(?:,\d+)?\s+")
_DATED_LOG_RE = re.compile(r"^ok-script\.(\d{4}-\d{2}-\d{2})\.log$")
_SUMMARY_PREFIX = "OneDragonTask:一条龙完成："
_MALL_LINE_RE = re.compile(r"OneDragonTask:商城月度采购(?:（\d{4}-\d{2}）)?完成：(.+)$")
_MALL_SKIP_RE = re.compile(r"OneDragonTask:商城月度采购：\s*(.+)$")
_TODO_DONE_RE = re.compile(r"OneDragonTask:一条龙：待办事项领取完成，本次领取\s*(\d+)\s*项")
_ESTATE_DONE_RE = re.compile(r"OneDragonTask:城市地产.*?(冷却中.*|无可领取.*|里程碑就绪.*|普通收益已领取并核验)")
_STAMINA_WARN_RE = re.compile(r"仍剩(?:可用)?精力\s*(\d+)")
_RECOVERY_FAIL_RE = re.compile(
    r"OneDragonTask:\[恢复\]\s*(.+?)\s+(?:有意中止[^：:]*|连续失败[^：:]*|已达上限[^：:]*|执行失败[^：:]*)[：:]\s*(.*)$"
)
_TODO_SUMMARY_RE = re.compile(r"^待办领取\s*(\d+)\s*项$")
_STAMINA_INCOMPLETE_RE = re.compile(r"^⚠️?\s*历练未清完，仍剩精力\s*(\d+)(.*)$")

_STEP_START_MARKERS: tuple[tuple[str, str], ...] = (
    ("OneDragonTask:一条龙：先检测商城月度采购", "商城月度采购"),
    ("OneDragonTask:一条龙：开始待办事项领取", "待办事项"),
    ("OneDragonTask:一条龙：开始城中漫游足迹礼盒", "漫游足迹礼盒"),
    ("OneDragonTask:一条龙：开始邮箱领取", "邮箱领取"),
    ("OneDragonTask:一条龙：开始活动签到", "活动签到"),
    ("OneDragonTask:一条龙：开始城市地产收益", "城市地产收益"),
    ("OneDragonTask:一条龙：开始一键派遣", "一键派遣"),
    ("OneDragonTask:一条龙：开始阶段计划", "阶段计划"),
    ("OneDragonTask:一条龙：开始每日发报", "每日发报"),
    ("OneDragonTask:一条龙：开始同谋赠礼", "同谋赠礼"),
    ("OneDragonTask:一条龙：开始增强历练会话", "历练清体力"),
    ("OneDragonTask:一条龙：开始第 ", "历练清体力"),
    ("OneDragonTask:一条龙：开始自动悬赏", "自动悬赏"),
    ("OneDragonTask:一条龙：开始补活跃", "补活跃"),
    ("OneDragonTask:一条龙：最后一步，侦探行令收取", "侦探行令"),
    ("OneDragonTask:一条龙：开始咖啡工坊", "咖啡工坊"),
    ("OneDragonTask:一条龙：开始红藤秘弈", "红藤秘弈"),
    ("OneDragonTask:一条龙：开始希尔伯特旅馆", "希尔伯特旅馆"),
)

_RECOVERY_STEP_ALIASES = {
    "待办事项领取": "待办事项",
    "一条龙": "进入主世界",
    "一条龙收尾": "收尾回主世界",
}


def _today_window_start(now: datetime | None = None) -> datetime:
    """返回当前游戏日（以凌晨 4:00 换日）的起始时间。"""
    now = now or datetime.now()
    cutoff = now.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0)
    if now.hour < RESET_HOUR:
        cutoff -= timedelta(days=1)
    return cutoff


def _load_configured_log_dirs() -> list[Path]:
    """从 app_config.json 读取 SilverPalace 模块配置中的 ok-sp 日志目录。"""
    dirs: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path | None) -> None:
        if not p:
            return
        key = str(p)
        if key not in seen:
            seen.add(key)
            dirs.append(p)

    env_dir = os.environ.get("GAMEAUTO_OKSP_LOG_DIR", "").strip()
    if env_dir:
        _add(Path(env_dir))

    cfg = load_app_config_json_cached(_APP_CONFIG_PATH)
    sp_cfg = ((cfg.get("apps") or {}).get("SilverPalace") or {}) if isinstance(cfg, dict) else {}
    mod_cfg = sp_cfg.get("module_mode") if isinstance(sp_cfg, dict) else None
    if isinstance(mod_cfg, dict):
        runtime_root = str(mod_cfg.get("runtime_root") or "").strip()
        if runtime_root:
            _add(Path(runtime_root) / "logs")
    return dirs


def find_today_ok_sp_log(log_dir: Path | None = None) -> Path | None:
    """定位今日（含 ok-script.{today}.log 或 ok-script.log）最新一份 ok-sp 日志文件。"""
    candidates: list[Path] = []
    search_dirs = [Path(log_dir)] if log_dir is not None else _load_configured_log_dirs()
    today = today_key(RESET_HOUR)

    for folder in search_dirs:
        if not folder.is_dir():
            continue
        dated = folder / f"ok-script.{today}.log"
        if dated.is_file():
            candidates.append(dated)
        plain = folder / "ok-script.log"
        if plain.is_file():
            candidates.append(plain)

    if not candidates:
        return None
    # 优先选 mtime 最新的有效日志（通常 ok-script.log 为活动写入文件）
    try:
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        LOGGER.debug("[ok-sp解析] 读取日志文件 mtime 失败", exc_info=True)
    return candidates[0]


def _parse_line_dt(line: str) -> datetime | None:
    m = _TS_RE.match(line)
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _split_top_level_semicolons(text: str) -> list[str]:
    """仅按括号外的顶层全角分号拆分，避免『培养目标（...；...）』被误切碎。"""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in text:
        if ch in "（([【":
            depth += 1
        elif ch in "）)]】":
            if depth > 0:
                depth -= 1
        elif ch == "；" and depth == 0:
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _trim_msg(text: str, limit: int = 160) -> str:
    clean = str(text or "").strip()
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


def _classify_module_note(note: str) -> tuple[str, str]:
    text = str(note or "").strip()
    if not text:
        return "success", "已完成"
    if any(k in text for k in ("失败", "异常", "报错", "超时")):
        return "failed", _trim_msg(text)
    if any(k in text for k in ("未启用", "未识别", "未进入", "读数未知")):
        return "skipped", _trim_msg(text)
    if any(k in text for k in ("无可领", "无需", "暂无", "冷却中", "已满", "已采购", "跳过")):
        return "already", _trim_msg(text)
    return "success", _trim_msg(text)


def _upsert_item(items: list[dict], key: str, status: str, message: str = "",
                 current: int | None = None, total: int | None = None) -> None:
    clean_msg = _trim_msg(message)
    item = {
        "key": str(key),
        "name": str(key),
        "task_key": str(key),
        "task_name": str(key),
        "source": "script",
        "status": str(status),
        "message": clean_msg,
        "current": current,
        "total": total,
    }
    for idx, existing in enumerate(items):
        if existing.get("key") == item["key"]:
            items[idx] = item
            return
    items.append(item)


def _split_runs(lines: list[str]) -> list[list[str]]:
    """把同一天窗口内的多轮运行拆开；每轮只取最近一次实际执行记录。"""
    chunks: list[list[str]] = []
    cur: list[str] = []
    has_one_dragon = False
    completed = False

    for line in lines:
        if "OneDragonTask:一条龙：已确认在主世界，开始执行" in line:
            if cur and (has_one_dragon or completed):
                chunks.append(cur)
                cur = []
            cur.append(line)
            has_one_dragon = True
            completed = False
            continue

        if ("ok:app path" in line or "TaskExecutor:install ocr" in line) and completed:
            chunks.append(cur)
            cur = [line]
            has_one_dragon = False
            completed = False
            continue

        cur.append(line)
        if _SUMMARY_PREFIX in line:
            completed = True

    if cur:
        chunks.append(cur)
    return chunks


def _select_latest_relevant_chunk(lines: list[str]) -> list[str] | None:
    """从最后向前找包含真实 OneDragonTask / 启动失败 的最近一次运行块。"""
    chunks = _split_runs(lines)
    for chunk in reversed(chunks):
        has_od = any("OneDragonTask:" in ln for ln in chunk)
        has_launcher_err = any(
            "LauncherTask" in ln and ("ERROR" in ln or "失败" in ln or "Exception" in ln)
            for ln in chunk
        )
        if has_od or has_launcher_err:
            return chunk
    return None


_SUMMARY_MODULE_PREFIXES = (
    ("漫游足迹礼盒", "漫游足迹礼盒"),
    ("活动签到", "活动签到"),
    ("一键派遣", "一键派遣"),
    ("阶段计划", "阶段计划"),
    ("每日发报", "每日发报"),
    ("自动悬赏", "自动悬赏"),
    ("补活跃", "补活跃"),
    ("咖啡工坊", "咖啡工坊"),
    ("红藤秘弈", "红藤秘弈"),
    ("希尔伯特旅馆", "希尔伯特旅馆"),
)


def _parse_summary_segment(seg: str, mail_gray: bool) -> tuple[str, str, str, int | None, int | None]:
    """把 `一条龙完成：` 中的单条顶层分段解析为 (key, status, message, current, total)。"""
    if seg.startswith("商城月度采购"):
        rest = seg.removeprefix("商城月度采购").lstrip(" ：:") or seg
        status = "already" if ("已采购" in seg or "跳过" in seg) else "success"
        return "商城月度采购", status, rest, None, None

    m_todo = _TODO_SUMMARY_RE.match(seg)
    if m_todo:
        cnt = int(m_todo.group(1))
        if cnt > 0:
            return "待办事项", "success", f"领取 {cnt} 项", None, None
        return "待办事项", "already", "领取 0 项（当前无可领取）", None, None

    if seg == "邮箱领取完成":
        if mail_gray:
            return "邮箱领取", "already", "按钮灰置（已领完）", None, None
        return "邮箱领取", "success", "邮箱领取完成", None, None

    if seg.startswith("城市地产"):
        rest = seg.removeprefix("城市地产").strip()
        if rest.startswith(("冷却中", "无可领取")):
            st = "already"
        elif rest.startswith("里程碑就绪"):
            st = "skipped"
        else:
            st = "success"
        return "城市地产收益", st, rest or "普通收益已领取并核验", None, None

    for prefix, key in _SUMMARY_MODULE_PREFIXES:
        if seg.startswith(prefix):
            rest = seg.removeprefix(prefix).strip() or "已执行"
            st, msg = _classify_module_note(rest)
            return key, st, msg, None, None

    if seg.startswith("同谋赠礼"):
        rest = seg.removeprefix("同谋赠礼").strip()
        if any(k in rest for k in ("未识别到角色", "未进入赠礼页")):
            st = "skipped"
        elif rest.startswith("共送出 0 份") or "跳过" in rest or "已满" in rest:
            st = "already"
        else:
            st = "success"
        return "同谋赠礼", st, rest or "已执行", None, None

    m_inc = _STAMINA_INCOMPLETE_RE.match(seg)
    if m_inc:
        rem = int(m_inc.group(1))
        return "历练清体力", "pending", f"未清完，仍剩精力 {rem}{m_inc.group(2).strip()}", rem, None

    if seg.startswith("历练"):
        if "领奖 0 次" in seg and "战斗失败复苏" in seg:
            return "历练清体力", "failed", seg, None, None
        if "战斗失败复苏" in seg:
            return "历练清体力", "pending", seg, None, None
        if seg.startswith("历练跳过"):
            return "历练清体力", "already", seg.replace("历练跳过", "已跳过", 1), None, None
        return "历练清体力", "success", seg, None, None

    if seg.startswith("侦探行令"):
        rest = seg.removeprefix("侦探行令").strip()
        st = "success" if ("纪事已收" in rest or "行录已收" in rest) else "already"
        return "侦探行令", st, rest or "纪事/行录均无可收", None, None

    return seg[:24], "success", seg, None, None


def _parse_summary_line(detail: str, chunk_lines: list[str]) -> list[dict]:
    """解析 `一条龙完成：...` 汇总行，返回标准化的分步任务列表。"""
    if detail.strip() == "未启用任何步骤":
        return [{
            "key": "一条龙",
            "name": "一条龙",
            "task_key": "一条龙",
            "task_name": "一条龙",
            "source": "script",
            "status": "skipped",
            "message": "未启用任何步骤",
            "current": None,
            "total": None,
        }]

    mail_gray = any("领取全部」为灰置" in ln or "按钮灰置" in ln for ln in chunk_lines)
    items: list[dict] = []
    for seg in _split_top_level_semicolons(detail):
        key, status, message, current, total = _parse_summary_segment(seg, mail_gray)
        _upsert_item(items, key, status, message, current=current, total=total)
    return items


def _normalize_recovery_step(raw_step: str) -> str:
    label = raw_step.strip()
    if label in _RECOVERY_STEP_ALIASES:
        return _RECOVERY_STEP_ALIASES[label]
    if label.startswith("历练副本"):
        return "历练清体力"
    return label


def _handle_incomplete_step_outcome(line: str, active_step: str | None, items: list[dict]) -> tuple[str | None, bool, bool]:
    """解析未完结运行块中的步骤完成或失败日志；返回 (new_active, handled, failed_flag)。"""
    m_mall = _MALL_LINE_RE.search(line)
    if m_mall:
        _upsert_item(items, "商城月度采购", "success", m_mall.group(1).strip())
        return None, True, False
    if "OneDragonTask:商城月度采购：" in line and ("已采购" in line or "跳过" in line):
        m_skip = _MALL_SKIP_RE.search(line)
        _upsert_item(items, "商城月度采购", "already", m_skip.group(1).strip() if m_skip else "本月已采购，跳过")
        return None, True, False

    m_todo = _TODO_DONE_RE.search(line)
    if m_todo:
        cnt = int(m_todo.group(1))
        _upsert_item(
            items, "待办事项", "success" if cnt > 0 else "already",
            f"领取 {cnt} 项" if cnt > 0 else "领取 0 项（当前无可领取）",
        )
        return None, True, False

    if active_step == "邮箱领取" and ("领取全部」为灰置" in line or "按钮灰置" in line):
        _upsert_item(items, "邮箱领取", "already", "按钮灰置（已领完）")
        return None, True, False
    if active_step == "邮箱领取" and ("「领取全部」已点" in line or "邮件奖励领取完成" in line):
        _upsert_item(items, "邮箱领取", "success", "邮箱领取完成")
        return None, True, False

    if active_step == "城市地产收益":
        m_est = _ESTATE_DONE_RE.search(line)
        if m_est:
            note = m_est.group(1).strip()
            st = "already" if note.startswith(("冷却中", "无可领取")) else (
                "skipped" if note.startswith("里程碑就绪") else "success"
            )
            _upsert_item(items, "城市地产收益", st, note)
            return None, True, False

    if "培养目标未清完警告" in line or "历练未清完" in line:
        m_rem = _STAMINA_WARN_RE.search(line)
        rem = int(m_rem.group(1)) if m_rem else None
        _upsert_item(items, "历练清体力", "pending", f"未清完，仍剩精力 {rem}" if rem is not None else "未清完", current=rem)
        return None, True, False

    m_rec = _RECOVERY_FAIL_RE.search(line)
    if m_rec:
        step_key = _normalize_recovery_step(m_rec.group(1))
        _upsert_item(items, step_key, "failed", m_rec.group(2).strip() or "任务中止")
        return (None if active_step == step_key else active_step), True, True

    if ("ERROR " in line and ("OneDragonTask:" in line or "LauncherTask" in line)) or (
        "TaskDisabledException" in line and "[恢复]" not in line
    ):
        target = active_step or "启动或进入主世界"
        msg = line.split(":", 3)[-1].strip() if ":" in line else line.strip()
        _upsert_item(items, target, "failed", msg)
        return None, True, True

    return active_step, False, False


def _parse_incomplete_chunk(chunk_lines: list[str]) -> list[dict]:
    """当日志中没有 `一条龙完成：`（中途异常中止或尚未收尾）时，逐行还原已跑与失败步骤。"""
    items: list[dict] = []
    active_step: str | None = None
    has_abort_or_error = False

    for line in chunk_lines:
        for marker, step_key in _STEP_START_MARKERS:
            if marker in line:
                if active_step and active_step != step_key and not any(it["key"] == active_step for it in items):
                    _upsert_item(items, active_step, "success", "已完成")
                active_step = step_key
                break

        active_step, _handled, failed = _handle_incomplete_step_outcome(line, active_step, items)
        if failed:
            has_abort_or_error = True

    if active_step and not any(it["key"] == active_step for it in items):
        if has_abort_or_error:
            _upsert_item(items, active_step, "failed", "执行未完成（运行中止）")
        else:
            _upsert_item(items, active_step, "pending", "执行中（尚未写入收尾汇总）")

    return items


def parse_ok_sp_log(file_path: Path | str, *, filter_today: bool = True) -> dict | None:
    """解析指定 ok-sp 日志文件；若当前游戏日内无实际任务记录则返回 None（不造占位卡片）。"""
    path = Path(file_path)
    if not path.is_file():
        return None

    m_dated = _DATED_LOG_RE.match(path.name)
    today = today_key(RESET_HOUR)
    target_date = m_dated.group(1) if m_dated else today

    text = read_text_tail(path)
    if not text:
        return None

    raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if filter_today and target_date == today:
        cutoff = _today_window_start()
        lines = []
        in_window = False
        for ln in raw_lines:
            dt = _parse_line_dt(ln)
            if dt is not None:
                in_window = dt >= cutoff
            if in_window:
                lines.append(ln)
    elif m_dated:
        lines = raw_lines
    else:
        lines = []
        in_window = False
        for ln in raw_lines:
            dt = _parse_line_dt(ln)
            if dt is not None:
                in_window = dt.strftime("%Y-%m-%d") == target_date
            if in_window:
                lines.append(ln)

    chunk = _select_latest_relevant_chunk(lines)
    if not chunk:
        return None

    report_dt: datetime | None = None
    summary_detail: str | None = None
    for ln in chunk:
        dt = _parse_line_dt(ln)
        if dt is not None:
            report_dt = dt
        if _SUMMARY_PREFIX in ln:
            summary_detail = ln.split(_SUMMARY_PREFIX, 1)[1].strip()

    tasks = _parse_summary_line(summary_detail, chunk) if summary_detail is not None else _parse_incomplete_chunk(chunk)

    if not tasks:
        return None

    completed = sum(1 for t in tasks if t["status"] in ("success", "already"))
    active_count = sum(1 for t in tasks if t["status"] != "skipped")
    denom = active_count if active_count > 0 else len(tasks)
    progress = int(round(completed / denom * 100)) if denom > 0 else 0

    return {
        "game_key": "silver_palace",
        "game_name": "白银之城",
        "uid": "",
        "nickname": "",
        "errors": [],
        "is_workflow": False,
        "date": target_date,
        "log_file": str(path),
        "report_time": report_dt.strftime("%Y-%m-%d %H:%M:%S") if report_dt else "",
        "tasks": tasks,
        "summary_text": summary_detail or "",
        "is_all_success": all(t["status"] in ("success", "already", "skipped") for t in tasks),
        "has_failed": any(t["status"] == "failed" for t in tasks),
        "progress_percent": progress,
    }


def log_report_timestamp(data: dict | None) -> float:
    """把解析结果里的 report_time（YYYY-MM-DD HH:MM:SS）转为 epoch 秒；缺省返回 0.0。"""
    if not isinstance(data, dict):
        return 0.0
    raw = str(data.get("report_time") or "").strip()
    if not raw:
        return 0.0
    try:
        return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return 0.0


def format_unfinished_script_message(items: list[dict] | None) -> str:
    """若分步明细中存在 pending / failed 项，生成脚本汇总提示文本；全完成返回空串。"""
    unfinished = [
        str(it.get("name") or it.get("key") or "").strip()
        for it in (items or [])
        if isinstance(it, dict) and str(it.get("status") or "").strip() in ("failed", "pending")
    ]
    unfinished = [u for u in unfinished if u]
    if not unfinished:
        return ""
    shown = "、".join(unfinished[:3]) + (" 等" if len(unfinished) > 3 else "")
    return f"已收工（{len(unfinished)} 项未完成：{shown}）"


def should_apply_parsed_log(db_tasks: list[dict], checked_at: float, data: dict | None) -> bool:
    """判断日志解析结果是否应合入或回填当前 DB 状态，兼顾新鲜度与 failed 保护。"""
    if not data or not data.get("tasks"):
        return False

    log_ts = log_report_timestamp(data)
    step_tasks = [
        t for t in (db_tasks or [])
        if not str(t.get("task_key") or "").startswith(("script_", "sign_"))
    ]
    script_rows = [
        t for t in (db_tasks or [])
        if str(t.get("task_key") or "").startswith("script_")
    ]

    if step_tasks:
        return bool(log_ts > float(checked_at or 0.0) + 15.0)

    return not (
        any(t.get("status") == "failed" for t in script_rows)
        and float(checked_at or 0.0) > 0.0
        and log_ts <= float(checked_at or 0.0) + 15.0
        and not data.get("has_failed")
    )


def record_ok_sp_script_tasks(tracker, *, log_dir: Path | None = None) -> int:
    """将今日 ok-sp 日志解析出的白银之城分步明细回填到 DailyProgressTracker。"""
    if tracker is None:
        return 0
    data = parse_latest_ok_sp_log(log_dir=log_dir)
    if not data or not data.get("tasks"):
        return 0

    snap = tracker.load_today()
    sp_rec = next((g for g in getattr(snap, "games", []) if g.game_key == "silver_palace"), None)
    db_tasks = [
        {
            "task_key": t.task_key,
            "status": t.status,
            "message": t.message,
        }
        for t in (getattr(sp_rec, "tasks", None) or [])
    ]
    checked_at = float(getattr(sp_rec, "checked_at", 0.0) or 0.0) if sp_rec is not None else 0.0
    if not should_apply_parsed_log(db_tasks, checked_at, data):
        return 0

    log_ts = log_report_timestamp(data)
    count = 0
    for item in data["tasks"]:
        extra: dict[str, object] = {}
        if item.get("current") is not None:
            extra["current"] = item["current"]
        if item.get("total") is not None:
            extra["total"] = item["total"]
        protect = ("success", "already") if item["status"] in ("failed", "skipped") else None
        tracker.record_task(
            game_key="silver_palace",
            game_name="白银之城",
            task_key=item["key"],
            task_name=item["name"],
            status=item["status"],
            source="script",
            message=item.get("message") or "",
            extra=extra or None,
            protect_statuses=protect,
        )
        count += 1

    script_row = next((t for t in db_tasks if str(t.get("task_key") or "").startswith("script_")), None)
    if script_row is not None:
        unfinished_msg = format_unfinished_script_message(data["tasks"])
        script_name = str(script_row["task_key"]).removeprefix("script_") or "ok-sp"
        if log_ts > checked_at + 15.0:
            new_status = "failed" if data.get("has_failed") else "success"
            new_msg = unfinished_msg or ("失败" if data.get("has_failed") else "成功")
            tracker.record_script_run(
                game_key="silver_palace",
                game_name="白银之城",
                script_name=script_name,
                status=new_status,
                message=new_msg,
            )
        elif unfinished_msg and script_row.get("status") == "success":
            tracker.record_script_run(
                game_key="silver_palace",
                game_name="白银之城",
                script_name=script_name,
                status="success",
                message=unfinished_msg,
            )

    return count


def parse_latest_ok_sp_log(log_dir: Path | None = None) -> dict | None:
    """定位并解析今日最新的 ok-sp 日志，供每日进度与离线回填共用。"""
    log_path = find_today_ok_sp_log(log_dir=log_dir)
    if log_path is None:
        return None
    return parse_ok_sp_log(log_path, filter_today=True)
