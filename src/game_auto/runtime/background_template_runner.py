import logging
import threading
import time
from datetime import date, datetime
from typing import Callable, List, Optional, Tuple

from .flow_config_schema import WOOL_FLOW_KEYS as _SCHEMA_WOOL_FLOW_KEYS
from .foreground_flow_runner import run_flow

# 门控键/周期键的唯一实现在 periodic_keys（纯 stdlib，供周期项状态巡检等轻量
# 使用方复用；2026-12-20 从本模块搬出）。这里原样再导出，外部调用点不用改。
from .periodic_keys import (
    VERSION_CYCLE_CD_DAYS,
    interval_flow_meta_key,
    monthly_flow_meta_key,
    version_cycle_meta_key,
    weekly_flow_meta_key,
    weekly_flow_week_key,
)

LOGGER = logging.getLogger("GameAutomation")


def run_xm_background(
    logger: logging.Logger,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    return run_flow(logger, "XM", stop_after_step="运行中确认", stop_check=stop_check)


def run_cj_background(
    logger: logging.Logger,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    return run_flow(logger, "CJ", stop_check=stop_check)


# 薅羊毛集合：依次执行的子流程 key（flow_configs.json），新增羊毛任务在此追加
WOOL_FLOW_KEYS: List[str] = list(_SCHEMA_WOOL_FLOW_KEYS)


def _start_ocr_warmup(logger: logging.Logger):
    """批次入口后台预热 OCR 引擎（daemon 线程，失败不影响任何子流程）。

    2026-11-18 实锤：TELEAGENT 步骤 1 的首次 OCR 撞上冷加载，22:30:47 → 22:52:53
    卡了 22 分钟（历史同机 3-6s），表现为「应用启动成功但脚本没反应」。预热放到
    批次启动阶段，子流程真正需要 OCR 时引擎通常已就绪。
    """
    try:
        from .ocr_click_tester import warmup_onnxocr_engine
    except Exception as exc:
        logger.debug("[薅羊毛] OCR 预热模块不可用: %s", exc)
        return None
    t = threading.Thread(
        target=warmup_onnxocr_engine,
        args=(logger,),
        daemon=True,
        name="OcrWarmup",
    )
    t.start()
    logger.info("[薅羊毛] OCR 引擎已在后台预热（避免首个流程步骤撞冷加载）")
    return t


def _close_wool_flow(logger: logging.Logger, flow_key: str, cfg, ok: bool) -> bool:
    """薅羊毛子流程收尾：按配置关闭对应软件（含子进程），避免残留窗口挡住下一个任务。

    成功看 close_process_on_finish、失败看 close_process_on_fail（都默认 True）。
    2026-10-29 修正：原实现只认 finish 开关，WorkBuddy 配置 fail=false 仍被关掉——
    它是用户日常聊天软件，必须尊重失败时"保留进程"的配置。
    """
    cfg = cfg or {}
    key = "close_process_on_finish" if ok else "close_process_on_fail"
    if not bool(cfg.get(key, True)):
        logger.info("[%s] 配置为不关闭程序，保留进程（%s）", flow_key, "成功" if ok else "失败")
        return False

    from .foreground_flow_runner import close_flow_processes

    try:
        close_flow_processes(logger, flow_key, process_names=cfg.get("window_process_names", []))
        return True
    except Exception as exc:
        logger.warning("[%s] 收尾关闭程序失败: %s", flow_key, exc)
        return False


def _flow_time_allowed(cfg, now_hm: Optional[str] = None) -> bool:
    """flow_configs.json 的 not_before（HH:MM）时间门槛。"""
    not_before = str((cfg or {}).get("not_before") or "").strip()
    if not not_before:
        return True
    return (now_hm or time.strftime("%H:%M")) >= not_before


def run_wool_flow_background(
    logger: logging.Logger,
    flow_keys: List[str],
    stop_check: Optional[Callable[[], bool]] = None,
    skip_done_today: bool = False,
) -> Tuple[bool, str]:
    """按给定子流程顺序执行；支持 not_before 时间门槛（如 Qoder 10:00 刷新）。

    `skip_done_today=True` 时，当日账本里已经 ✅ 的子流程直接跳过（2026-12-12
    定案：一个流程挂了不该把已经签到的十来个再跑一遍）。账本见
    `runtime/wool_progress.py`，只有真成功才算完成——`⏭ 客户端更新中` 与
    `❌` 都留在待补跑集合里，下一轮照样执行。

    返回 (all_ok, 汇总消息)。四个状态要分清（2026-12-07，12-11 增补停止）：

    - 成功 → `KEY ✅`
    - 更新中跳过 → `KEY ⏭ <原因>`，**不算失败**（`all_ok` 保持 True）：
      客户端/游戏自己在下载新版本时，业务界面被遮罩盖住、任何点击都不会
      生效，这不是流程写错，重试也只会再撞一次同一张遮罩（#694）。
      上层凭 `is_updating_skip` 把整条结果判成 skipped：不计失败统计、
      不进统一重试、不落失败取证。
    - 真失败 → `KEY ❌`，`all_ok=False`，照旧走重试与取证。
    - 用户停止 → `KEY ⏹ 未执行（用户停止）`，`all_ok=False`：集合层每轮
      子流程前检查 stop_check，命中后不再启动后续任何子流程；stop_check
      同时透传给 run_flow，子流程内部的启动等待/窗口等待/步骤搜索循环
      也能被中断。历史事故：停止标志只写在 controller 上，集合层从不
      传递也不检查，点停止后 MINIMAX/WORKBUDDY/TRAE 一直跑到集合末尾。

    为什么跳过也要写进消息：日报里「⏭ 客户端更新中」能让人一眼看出
    "今天这类任务是外部原因没跑"，而不是被静默吞掉以为跑过了。
    """
    from .foreground_flow_runner import _load_flow_config, _stop_requested
    from .skip_signals import updating_skip_reason
    from . import wool_progress

    _start_ocr_warmup(logger)

    messages = []
    all_ok = True
    ran_any = False
    done_skipped = 0
    for flow_key in flow_keys:
        cfg = _load_flow_config(flow_key)
        if cfg is not None and not cfg.get("enabled", True):
            messages.append(f"{flow_key} ⏭")
            continue
        not_before = str((cfg or {}).get("not_before") or "").strip()
        if not_before and not _flow_time_allowed(cfg):
            messages.append(f"{flow_key} ⏭ 未到 {not_before}")
            continue
        # 今日已成功的不再重跑：重跑入口（GUI/WebUI/批次统一重试）默认带这个开关，
        # 只有失败/更新跳过/未执行的项才需要再走一遍。
        if skip_done_today and wool_progress.is_done(flow_key):
            done_skipped += 1
            messages.append(f"{flow_key} ✅ 今日已完成（跳过重跑）")
            logger.info("[薅羊毛] %s 今日已成功，跳过重跑", flow_key)
            continue
        # 集合层每轮子流程前响应停止请求：已跑完的结果保留，未启动的不再启动。
        if _stop_requested(stop_check):
            logger.warning(
                "[薅羊毛] 用户已请求停止，剩余子流程不再执行（断点：%s，已跑完 %d 项）",
                flow_key,
                len(messages),
            )
            messages.append(f"{flow_key} ⏹ 未执行（用户停止）")
            # 当场落账（而不是等集合末尾统一写）：停止/异常提前返回时，
            # 前面几项已经跑成的结论必须留在账本里，不然下轮又会全跑一遍。
            wool_progress.record(
                {flow_key: wool_progress.STATUS_STOPPED},
                messages={flow_key: "用户停止，未执行"},
            )
            return False, " ".join(messages)
        ran_any = True
        ok, msg = run_flow(logger, flow_key, stop_check=stop_check)
        _close_wool_flow(logger, flow_key, cfg, ok)
        # 每日进度仅需精简状态，详细 msg 已在日志中，避免卡片文字过长
        skip_reason = updating_skip_reason(msg)
        if skip_reason:
            # 跳过不记 ❌：外部更新不是任务失败（保持 all_ok=True）。
            # 语缀沿用标准标记，上层 is_updating_skip 才能整批判成 skipped。
            messages.append(f"{flow_key} ⏭ {skip_reason}")
            wool_progress.record(
                {flow_key: wool_progress.STATUS_SKIPPED},
                messages={flow_key: skip_reason},
            )
            logger.warning("[%s] %s（不计失败，交由上层排队补跑）", flow_key, skip_reason)
            continue
        if ok:
            msg_text = str(msg or "")
            if any(marker in msg_text for marker in ("用户已请求停止", "用户停止", "未执行")):
                logger.warning("[%s] 返回 ok=True 但消息含中断语义(%s)，按停止失败收口", flow_key, msg_text)
                messages.append(f"{flow_key} ⏹ 未执行（用户停止）")
                wool_progress.record(
                    {flow_key: wool_progress.STATUS_STOPPED},
                    messages={flow_key: msg_text[:300]},
                )
                all_ok = False
                continue
            messages.append(f"{flow_key} ✅")
            wool_progress.record({flow_key: wool_progress.STATUS_OK})
            continue
        messages.append(f"{flow_key} ❌")
        wool_progress.record(
            {flow_key: wool_progress.STATUS_FAILED},
            messages={flow_key: str(msg or "")[:300]},
        )
        all_ok = False
    if not ran_any:
        if done_skipped:
            return True, f"已跳过（{done_skipped} 项今日已完成）"
        return True, "已跳过（全部禁用或未到刷新时间）"
    return all_ok, " ".join(messages)


def pending_wool_keys(flow_keys: Optional[List[str]] = None) -> List[str]:
    """今日还没跑成、且「现在真能跑」的子流程清单（重跑入口的唯一挑项口径）。

    账本之外再过两道闸：
    - `enabled=false` 的项不算待补跑——否则「只重跑未完成（1）」永远点不掉
      （集合会把它当禁用项跳过，账本里那条 ❌ 一直留着）；
    - `not_before` 还没到的项（如 QODER 10:00 前）也不算——现在点了只会被集合跳过。
    没有这两道过滤，UI 上的数字会骗人。
    """
    from .foreground_flow_runner import _load_flow_config
    from . import wool_progress

    keys = flow_keys if flow_keys is not None else WOOL_FLOW_KEYS
    out: List[str] = []
    for key in wool_progress.pending_keys(keys):
        cfg = _load_flow_config(key)
        if cfg is not None and not cfg.get("enabled", True):
            continue
        not_before = str((cfg or {}).get("not_before") or "").strip()
        if not_before and not _flow_time_allowed(cfg):
            continue
        out.append(key)
    return out


def run_wool_background(
    logger: logging.Logger,
    stop_check: Optional[Callable[[], bool]] = None,
    skip_done_today: bool = False,
) -> Tuple[bool, str]:
    """薅羊毛集合：依次执行各羊毛流程，全部成功才算成功。

    flow_configs.json 中 enabled=false 的流程自动跳过（GUI 薅羊毛页可切换）。
    每个子流程结束后强制关闭对应软件（含子进程），失败也不例外。
    stop_check：GUI/WebUI 的停止标志回调，集合层与子流程内都响应（见
    run_wool_flow_background docstring 的停止语义）。
    skip_done_today：当日已成功的项不再重跑（批次统一重试、GUI/WebUI 二次运行
    都走这个口径——一个项挂了不该把十来个已签到的一起重跑）。
    """
    return run_wool_flow_background(
        logger,
        WOOL_FLOW_KEYS,
        stop_check=stop_check,
        skip_done_today=skip_done_today,
    )


def is_periodic_flow_enabled(flow_key: str, default: bool = True) -> bool:
    """周期流程（每月/每周/版本/N 天）调度层开关，三级回落：

    1. ``app_config.periodic_flow_switches[flow_key]`` 显式配置（GUI「随日常
       自动执行」卡片写入）优先；
    2. 未配置回落 ``flow_configs.json`` 该流程的 ``enabled``（外部脚本接管
       语义，2026-11-04 崩铁交三月七的口径，既有套件与手工配置兼容）；
    3. 都没有按 ``default``（恒 True，即历史上没有开关时的行为）。

    读配置任何异常都回落 default（宁可多跑一次，失败也是一次正常的
    「流程已禁用」短路之外的诚实执行）。
    """
    try:
        from ..settings import manager as cfg_manager

        switches = (cfg_manager.load().get("periodic_flow_switches") or {})
        if flow_key in switches:
            return bool(switches[flow_key])
    except Exception as exc:  # noqa: BLE001 - 开关读失败不能挡住调度层
        LOGGER.debug("[周期] 读取开关配置失败(%s): %s", flow_key, exc)
    try:
        from .foreground_flow_runner import _load_flow_config

        flow_cfg = _load_flow_config(flow_key)
        if flow_cfg is not None and "enabled" in flow_cfg:
            return bool(flow_cfg.get("enabled", True))
    except Exception as exc:  # noqa: BLE001 - 同上
        LOGGER.debug("[周期] 读取流程配置失败(%s): %s", flow_key, exc)
    return default


def is_monthly_flow_done(flow_key: str, month_key: Optional[str] = None) -> bool:
    """本月是否已成功跑过该每月流程。

    供每日一条龙调度器复用同一套月度标记：批次里判断"要不要顺手把月商店买了"
    时只看标记，不重复实现口径。读库失败按"未完成"处理（宁可多跑一次）。
    """
    from ..storage.workflow_db import WorkflowDB
    from ..settings.paths import WORKFLOW_DB_PATH

    month = month_key or time.strftime("%Y-%m")
    try:
        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        return db.get_task_meta(monthly_flow_meta_key(flow_key)) == month
    except Exception as exc:  # noqa: BLE001 - 读不到标记就当没做过，不影响主流程
        LOGGER.warning("[每月] 读取月度标记失败(%s): %s", flow_key, exc)
        return False


def _stopped_by_user(stop_check: Optional[Callable[[], bool]], ok: bool) -> bool:
    """流程失败且此刻确实处于停止请求中 → 是"用户中止"，不是流程失败。

    口径：用户点停止导致的 run_flow 失败不该在批次报告里写成 ❌ 失败项
    （月/周/版本商店中止后都不写标记，下次批次自动重试）。回调自身异常一律
    按"不是停止"处理，绝不改变原有的失败判定。
    """
    if ok or stop_check is None:
        return False
    try:
        return bool(stop_check())
    except Exception:  # noqa: BLE001 - 停止回调异常不影响失败判定
        return False


def _run_monthly_flow(
    logger: logging.Logger,
    flow_key: str,
    label: str,
    *,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """每月流程通用门控：自然月记录在 workflow.sqlite3，本月已执行则跳过。

    `stop_check`（2026-12-12）：月商店流程过去不收停止回调，run_flow 拿到的
    是 None → GUI/WebUI 点停止完全无效，整条流程要跑到自然结束。批次层现在
    透传 `AutomationController._task_abort_requested`（用户停止 + 看门狗）。
    """
    from ..storage.workflow_db import WorkflowDB
    from ..settings.paths import WORKFLOW_DB_PATH

    month_key = time.strftime("%Y-%m")
    meta_key = monthly_flow_meta_key(flow_key)
    db = WorkflowDB(str(WORKFLOW_DB_PATH))
    if db.get_task_meta(meta_key) == month_key:
        logger.info("[%s] 本月已执行，跳过", label)
        return True, "本月已执行，跳过"

    ok, msg = run_flow(logger, flow_key, stop_check=stop_check)
    if ok:
        db.set_task_meta(meta_key, month_key)
        # 2026-11-04：月商店成败以前只进邮件日报，runner 日志里查不到；
        # 至少这里要落一行，`_run_pending_monthly_flow` 的报告行才会跟着进日志。
        logger.info("[%s] ✅ %s（本月已记录，下月再执行）", label, msg)
        return True, f"✅ {msg}（本月已记录，下月再执行）"
    if _stopped_by_user(stop_check, ok):
        logger.info("[%s] 已按停止请求中止（不写本月标记，下次批次重试）", label)
        return False, "已按停止请求中止（本月标记未写，下次批次重试）"
    logger.warning("[%s] ❌ %s（下次运行重试）", label, msg)
    return False, f"❌ {msg}（下次运行重试）"


def is_weekly_flow_done(flow_key: str, week_key: Optional[str] = None) -> bool:
    """本周是否已成功跑过该每周流程。读库失败按「没做过」处理（宁可多跑一次）。"""
    from ..storage.workflow_db import WorkflowDB
    from ..settings.paths import WORKFLOW_DB_PATH

    week = week_key or weekly_flow_week_key()
    try:
        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        return db.get_task_meta(weekly_flow_meta_key(flow_key)) == week
    except Exception as exc:  # noqa: BLE001 - 读不到标记就当没做过，不影响主流程
        LOGGER.warning("[每周] 读取周标记失败(%s): %s", flow_key, exc)
        return False


def _run_weekly_flow(
    logger: logging.Logger,
    flow_key: str,
    label: str,
    *,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """每周流程通用门控：ISO 周（周一 04:00 刷新）记录，本周已跑过则跳过。

    注意「本周已打完」有两种情况都算成功：
    1. 标记已写过（本周跑过）；
    2. 流程自己读到游戏内剩余次数为 0（比如手动打过了），流程内部按成功返回，
       这里照常写标记，避免每天白启动一次客户端。
    """
    from ..storage.workflow_db import WorkflowDB
    from ..settings.paths import WORKFLOW_DB_PATH

    week_key = weekly_flow_week_key()
    meta_key = weekly_flow_meta_key(flow_key)
    db = WorkflowDB(str(WORKFLOW_DB_PATH))
    if db.get_task_meta(meta_key) == week_key:
        logger.info("[%s] 本周已执行，跳过", label)
        return True, "本周已执行，跳过"

    ok, msg = run_flow(logger, flow_key, stop_check=stop_check)
    if ok:
        db.set_task_meta(meta_key, week_key)
        return True, f"✅ {msg}（本周已记录，下周再执行）"
    if _stopped_by_user(stop_check, ok):
        logger.info("[%s] 已按停止请求中止（不写本周标记，下次批次重试）", label)
        return False, "已按停止请求中止（本周标记未写，下次批次重试）"
    return False, f"❌ {msg}（下次运行重试）"


def run_zzz_notorious_hunt_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """绝区零恶名狩猎（每周三次）：_run_weekly_flow 门控 + run_flow。"""
    return _run_weekly_flow(
        logger, "ZZZ_NOTORIOUS_HUNT", "绝区零恶名狩猎", stop_check=stop_check
    )


# ── N 天周期流程（2026-12-12）：终末地战争回响三档 ──────────────────────────
# 与月度/每周/版本周期同一套思路，门控口径是「距上次成功 ≥ N 天」：
# 战争回响赛季里**每周轮换一批三关**（每关 普通/困难/残酷），任务内部按星级
# 跳过已通关的档，重复执行无副作用。2026-12-19 起真正的主门控换成按轮换周对齐
# （runtime/endfield_war_echo 读森空岛当周星级 + 换批余量），这里的「≥N 天」
# 只作降级兜底：读不到周状态时按 7 天采样——每周必有一次落在某个轮换周内，
# 不会整轮漏，但可能拖到换批前一天（原先 14 天则隔一周才打一次，整轮漏）。
# 标记存 interval_flow:<KEY> = 上次成功日期（YYYY-MM-DD），失败不写、下次批次重试。
def parse_interval_flow_stored(stored) -> Optional[date]:
    """解析存储的上次成功日期（YYYY-MM-DD）；空值/坏格式返回 None。"""
    if not stored:
        return None
    try:
        return date.fromisoformat(str(stored).strip()[:10])
    except ValueError:
        return None


def interval_flow_due(
    stored, today: date, interval_days: int = 14
) -> Tuple[bool, str]:
    """N 天周期到期判断（纯函数）。

    无记录（首次执行）或标记解析失败都按到期处理（宁可多跑一次）；时钟回拨
    （today < last）保守视为未到期，不计负天数。
    """
    last = parse_interval_flow_stored(stored)
    if last is None:
        reason = (
            "无成功记录（首次执行）"
            if not stored
            else f"标记解析失败（{stored!r}），按未执行处理"
        )
        return True, reason
    elapsed = (today - last).days
    if elapsed < 0:
        return False, f"上次成功日期 {last.isoformat()} 在未来（时钟回拨？），保守跳过"
    if elapsed >= interval_days:
        return True, f"距上次成功 {elapsed} 天，已满 {interval_days} 天周期"
    return False, f"距上次成功 {elapsed} 天，未满 {interval_days} 天周期"


def is_interval_flow_due(
    flow_key: str, interval_days: int = 14, today: Optional[date] = None
) -> bool:
    """该周期流程当前是否到期。读库失败按到期处理（宁可多跑一次）。"""
    from ..storage.workflow_db import WorkflowDB
    from ..settings.paths import WORKFLOW_DB_PATH

    today = today or date.today()
    try:
        db = WorkflowDB(str(WORKFLOW_DB_PATH))
        stored = db.get_task_meta(interval_flow_meta_key(flow_key))
    except Exception as exc:  # noqa: BLE001 - 读不到标记就当到期，不影响主流程
        LOGGER.warning("[周期] 读取间隔标记失败(%s): %s", flow_key, exc)
        return True
    due, _ = interval_flow_due(stored, today, interval_days)
    return due


def mark_interval_flow_done(flow_key: str, day: Optional[date] = None) -> None:
    """记录周期流程本次成功日期（成功才写，失败留给下次批次重试）。"""
    from ..storage.workflow_db import WorkflowDB
    from ..settings.paths import WORKFLOW_DB_PATH

    db = WorkflowDB(str(WORKFLOW_DB_PATH))
    db.set_task_meta(
        interval_flow_meta_key(flow_key), (day or date.today()).isoformat()
    )



def run_hsr_monthly_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    return _run_monthly_flow(logger, "HSR_MONTHLY", "崩铁每月", stop_check=stop_check)


def run_genshin_monthly_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    return _run_monthly_flow(logger, "GENSHIN_MONTHLY", "原神每月", stop_check=stop_check)


def run_zzz_monthly_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    return _run_monthly_flow(logger, "ZZZ_MONTHLY", "绝区零每月", stop_check=stop_check)


def run_zzz_logistics_monthly_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """绝区零后勤商店：与「信号残响」互相独立的第二条月流程。

    2026-11-06 定案：两个商店都是每月刷新，不该串在一条 run_flow 里共用
    一个 `monthly_flow:ZZZ_MONTHLY` 标记 —— 信号残响失败会直接 return False，
    后勤商店连跑都跑不到。拆开后各自一个标记、各自成败、各自重试。
    """
    return _run_monthly_flow(
        logger, "ZZZ_LOGISTICS_MONTHLY", "绝区零后勤商店", stop_check=stop_check
    )


def run_zzz_bangboo_monthly_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """绝区零邦布币商店（信源清单→邦布币，买满邦布券）：第三条独立月流程。

    2026-11-15 实测复盘：邦布券买满后卡片整卡消失（同母带口径），若与信号残响
    共用一条流程一个标记，任一步失败后的重跑会因先跑的那步商品消失而永久失败、
    后一步永远轮不到。独立 flow_key / 独立 `monthly_flow:ZZZ_BANGBOO_MONTHLY`
    门控，与主流程、后勤流程互不阻断。
    """
    return _run_monthly_flow(
        logger, "ZZZ_BANGBOO_MONTHLY", "绝区零邦布币商店", stop_check=stop_check
    )


def run_nte_monthly_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    return _run_monthly_flow(logger, "NTE_MONTHLY", "异环每月", stop_check=stop_check)


def run_azur_monthly_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """蓝色星原每月商店（星轨兑换→星轨回归：璀璨/析光忆痕买满；纯粹忆痕不买）。"""
    return _run_monthly_flow(
        logger, "AZUR_MONTHLY", "蓝色星原每月", stop_check=stop_check
    )


# ── 版本周期流程（崩铁 42 天/版本更新对齐，2026-11-12）────────────────
# 与 monthly_flow（自然月）/weekly_flow（ISO 周）并列的第三种刷新节奏：
# 崩铁版本 42 天一更，常驻商店「戏言成真」页签随版本重置可兑换次数——自然月
# 门控会漏掉"一个月两个版本更新"的场景，ISO 周门控则一天到晚重跑，都不对口径。
# 门控键 `version_cycle:<KEY>` = "<版本号>|<YYYY-MM-DD>"（成功才写）。
# VERSION_CYCLE_CD_DAYS / version_cycle_meta_key 的实现在 periodic_keys（本模块再导出）。


def _parse_version_cycle_meta(stored: Optional[str]) -> Tuple[str, Optional[date]]:
    """meta 值 "<版本号>|<YYYY-MM-DD>" → (版本号, 成功日期)。

    容错：无 | 的旧值整串当版本号；日期解析失败给 None（门控按"无成功记录"走
    首跑/CD 逻辑，宁可多跑一次也不静默跳过）。
    """
    from datetime import date as _date

    if not stored:
        return "", None
    if "|" not in stored:
        return stored.strip(), None
    ver, _, day = stored.partition("|")
    try:
        return ver.strip(), _date.fromisoformat(day.strip())
    except ValueError:
        return ver.strip(), None


def version_cycle_due(
    stored: Optional[str],
    update_info: Optional[dict],
    today=None,
) -> Tuple[bool, str]:
    """版本周期门控判定（纯函数，便于测试）。

    - 日历有版本号：与已存版本不同 → 到期（含首跑无记录）；相同 → 未到期。
    - 日历不可用（update_info 为 None / 无 version 字段）：距上次成功
      ≥ VERSION_CYCLE_CD_DAYS 天兜底到期；无成功记录 → 到期。
    开服校验不在这里——公告已出未开服要顺延，由 runner 层用 open_at 判。
    """
    from datetime import date as _date

    today = today or _date.today()
    stored_ver, stored_day = _parse_version_cycle_meta(stored)
    cur_ver = str((update_info or {}).get("version") or "").strip()
    if cur_ver:
        if stored_ver and stored_ver == cur_ver:
            return False, f"当前版本 {cur_ver} 已购"
        return True, f"新版本 {cur_ver}（已购 {stored_ver or '无'}）"
    if stored_day is None:
        return True, "无购买记录，到期"
    days = (today - stored_day).days
    if days >= VERSION_CYCLE_CD_DAYS:
        return True, f"日历不可用，距上次成功 {days} 天 ≥ {VERSION_CYCLE_CD_DAYS} 天 CD"
    return False, f"日历不可用，距上次成功 {days} 天（CD {VERSION_CYCLE_CD_DAYS} 天未满）"


def _fetch_update_info(app_key: str) -> Optional[dict]:
    """更新日历取该游戏当前版本公告（模块缓存 6h）；不可用返回 None 走 CD 兜底。

    app_key 必须是 games 注册表里的 app_key（HonkaiStarRail / WutheringWaves …）——
    日历的 APP_KEY_TO_GAME 由注册表 app_key/game_key 生成，不含公告解析 key 本身
    （「hsr」/「wuwa」）：2026-11-14 实锤传 "hsr" 恒得 None，版本商店上线起就没读到
    过日历、首跑标记版本号落成了 "?"。
    """
    try:
        from ..services.game_update_calendar import get_update_info

        return get_update_info(app_key)
    except Exception as exc:  # noqa: BLE001 - 日历不可用不影响门控兜底
        LOGGER.warning("[版本商店] 读取更新日历失败(%s): %s", app_key, exc)
        return None


def _fetch_hsr_update_info() -> Optional[dict]:
    """崩铁版本公告（保留旧入口名，测试与调用点无需跟着改）。"""
    return _fetch_update_info("HonkaiStarRail")


def _version_shop_open(
    info: dict,
    now: Optional[datetime] = None,
    open_delay_days: int = 0,
) -> bool:
    """新版本公告已出但未开服（或未满延迟天数）→ False（顺延，别抢在关服/未解锁时启动）。

    open_at + 5min 的口径与更新日历 buffer 一致；`open_delay_days > 0` 时还要求
    `now.date() >= open_dt.date() + timedelta(days=open_delay_days)`（如七日签到
    取 6：开服当天算第 1 天，+6 = 第 7 个自然日）；解析失败宁可放行（由流程
    内部的失败取证兜底）。
    """
    from datetime import datetime as _dt, timedelta as _td

    open_at = str((info or {}).get("open_at") or "").strip()
    if not open_at:
        return True
    try:
        open_dt = _dt.fromisoformat(open_at)
    except ValueError:
        return True
    if now is not None:
        now_dt = now
    elif open_dt.tzinfo is not None:
        now_dt = _dt.now(open_dt.tzinfo)
    else:
        now_dt = _dt.now()
    try:
        if (open_dt.tzinfo is None) != (now_dt.tzinfo is None):
            # naive/aware 混比只发生在注入时钟的测试/工具路径：统一去 tz 按挂钟比较，
            # 不能"保守放行"——那会把"未开服顺延"整个语义吞掉（套件实锤）。
            cur_cmp = now_dt.replace(tzinfo=None)
            open_cmp = open_dt.replace(tzinfo=None)
        else:
            cur_cmp = now_dt
            open_cmp = open_dt
        if cur_cmp < open_cmp + _td(minutes=5):
            return False
        if open_delay_days > 0 and cur_cmp.date() < open_cmp.date() + _td(days=open_delay_days):
            return False
        return True
    except (TypeError, ValueError):  # noqa: BLE001 - 仍比不了的极端情况才放行
        return True


def _run_version_cycle_flow(
    logger: logging.Logger,
    flow_key: str,
    label: str,
    *,
    update_info: Optional[dict] = None,
    now: Optional[datetime] = None,
    app_key: str = "HonkaiStarRail",
    open_delay_days: int = 0,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """版本周期流程通用门控 + 执行：到期才 run_flow，成功才写标记。

    `update_info`/`now` 可注入（测试用）；不注入时按 `app_key` 读真实日历与时钟。
    `app_key` 默认崩铁（该函数原先只服务崩铁），鸣潮等新流程显式传入。
    `open_delay_days > 0` 表示开服后第 `(open_delay_days + 1)` 个自然日起才放行。
    """
    from datetime import datetime as _dt

    from ..storage.workflow_db import WorkflowDB
    from ..settings.paths import WORKFLOW_DB_PATH

    db = WorkflowDB(str(WORKFLOW_DB_PATH))
    meta_key = version_cycle_meta_key(flow_key)
    stored = db.get_task_meta(meta_key)
    info = update_info if update_info is not None else _fetch_update_info(app_key)
    now_dt = now or _dt.now()
    today = now_dt.date() if isinstance(now_dt, _dt) else now_dt
    due, reason = version_cycle_due(stored, info, today=today)
    if not due:
        logger.info("[%s] %s，跳过", label, reason)
        return True, reason
    if not _version_shop_open(
        info or {},
        now=now_dt if isinstance(now_dt, _dt) else None,
        open_delay_days=open_delay_days,
    ):
        if open_delay_days > 0:
            logger.info(
                "[%s] 新版本未满第 %s 天，顺延（open_at=%s）",
                label, open_delay_days + 1, (info or {}).get("open_at"),
            )
            return True, f"新版本未满第 {open_delay_days + 1} 天，顺延"
        logger.info("[%s] 新版本未开服，顺延（open_at=%s）", label, (info or {}).get("open_at"))
        return True, "新版本未开服，顺延"
    ok, msg = run_flow(logger, flow_key, stop_check=stop_check)
    if ok:
        ver = str((info or {}).get("version") or "")
        db.set_task_meta(meta_key, f"{ver}|{today.isoformat()}")
        logger.info("[%s] ✅ %s（已记录版本 %s|%s）", label, msg, ver or "?", today.isoformat())
        return True, f"✅ {msg}"
    if _stopped_by_user(stop_check, ok):
        logger.info("[%s] 已按停止请求中止（不写版本标记，下次批次重试）", label)
        return False, "已按停止请求中止（版本标记未写，下次批次重试）"
    logger.warning("[%s] ❌ %s（下次运行重试）", label, msg)
    return False, f"❌ {msg}（下次运行重试）"


def run_hsr_version_shop_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """崩铁戏言成真版本商店（金品质三件，随版本重置）。

    门控：更新日历版本号变化 → 跑（开服后才跑）；同版本 → 跳过；
    日历不可用 → 42 天 CD 兜底。清单与导航在 flow_configs 的 HSR_VERSION_SHOP。
    """
    return _run_version_cycle_flow(
        logger, "HSR_VERSION_SHOP", "崩铁戏言成真商店", stop_check=stop_check
    )


def run_wuwa_version_shop_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """鸣潮「海市兑换 → 残振珊瑚」随版本买满折扣抽卡道具（2026-12-06）。

    口径（实机截图 + 实测定标）：残振珊瑚页里 -46% 的三件中，只买两件**金色限定**
    浮金波纹（角色活动唤取）+ 铸潮波纹（武器活动唤取），各限购 7 个、单价 70（原价
    128），买满一轮花 980 珊瑚；第三件唤声涡纹是常驻唤取道具，不买。

    为什么走 version_cycle 而不是 monthly_flow：该商店「限购次数随新版本更新重置」，
    与自然月无关——一个月里跨一次版本，月度标记会把新版本的份额误判成「本月已买」；
    反过来一个月两个版本时月度标记又只买一次。version_cycle 按日历版本号变化触发，
    与崩铁戏言成真同一套语义（窗口内不启动客户端、未开服顺延、失败不写标记）。
    """
    return _run_version_cycle_flow(
        logger,
        "WUWA_VERSION_SHOP",
        "鸣潮海市兑换",
        app_key="WutheringWaves",
        stop_check=stop_check,
    )


def run_nte_version_shop_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """异环「商城 → 猎人交易所」随版本全换（2026-12-20）。

    口径（用户 12-20 定案 + 8 张实机截图）：清单里的商品**逐卡买空**——环石、
    三重钥匙的全部档位（库存 100/160/240 与 8/14/18）和所有「…材料自选箱」；
    每张卡拉满数量 → 购买 → 二次确认 → 获得物品，买空的卡片从货架消失。
    清单与导航在 flow_configs 的 NTE_VERSION_SHOP，实现在 runtime/nte_hunter_exchange.py。

    为什么走 version_cycle：猎人交易所随版本更新刷新货架（页头「TYCOON LEVEL」
    横幅挂着本版本倒计时，12-20 实帧剩 38 天），与自然月无关——按月门控会在
    版本月中途漏买 / 重复启动。更新日历的异环源（官网公告）给出 1.6 这类版本号，
    与崩铁戏言成真、鸣潮海市兑换同一套语义（开服后才跑、未开服顺延、日历不可用
    42 天 CD 兜底、失败不写标记）。app_key 必须是注册表的 NevernessToEverness
    ——日历映射表按 app_key 生成，传解析 key「nte」会恒得 None（hsr/wuwa 同坑）。
    """
    return _run_version_cycle_flow(
        logger,
        "NTE_VERSION_SHOP",
        "异环猎人交易所",
        app_key="NevernessToEverness",
        stop_check=stop_check,
    )


def run_nte_version_signin_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """异环「F4 活动 → 环期赠礼」版本七日签到送十连（2026-12-24）。

    口径（用户 12-24 定案）：每个版本更新后第 7 天开始领即可（开服当天算第 1 天，
    `open_delay_days=6`，如 12-17 开服 → 12-23 起放行）。只有 7 张卡全部「已领取」
    且无「可领取」才写 `version_cycle:NTE_VERSION_SIGNIN`；未领满或失败下批自动继续。
    """
    return _run_version_cycle_flow(
        logger,
        "NTE_VERSION_SIGNIN",
        "异环版本七日签到",
        app_key="NevernessToEverness",
        open_delay_days=6,
        stop_check=stop_check,
    )


def run_hsr_version_signin_background(
    logger: logging.Logger, stop_check: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """崩铁「F1 旅情事记 → 巡星之礼」版本七日签到送十连（2026-12-24）。

    口径（对齐异环 NTE_VERSION_SIGNIN）：每个版本更新后第 7 天开始领即可
    （开服当天算第 1 天，`open_delay_days=6`，如 4.8 于 12-23 开服 → 12-29 起放行）。
    只有无「领取」、无「待签到」且「已领取」≥7 才写 `version_cycle:HSR_VERSION_SIGNIN`；
    未领满、仍有待签到或失败下批自动继续。
    """
    return _run_version_cycle_flow(
        logger,
        "HSR_VERSION_SIGNIN",
        "崩铁版本七日签到",
        app_key="HonkaiStarRail",
        open_delay_days=6,
        stop_check=stop_check,
    )
