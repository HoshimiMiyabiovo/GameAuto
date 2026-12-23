import os
import sys
import time
import logging
import queue
import subprocess
import ctypes
import atexit
import threading
import psutil
import pyautogui
import win32gui
import win32process
from logging.handlers import QueueHandler, QueueListener, TimedRotatingFileHandler
from datetime import datetime
from pathlib import Path
from typing import Tuple, Optional, Dict, List

from .foreground_flow_runner import run_flow, _pyautogui_click_guarded, _clear_parked_failsafe_cursor
from .process_supervisor import ProcessSnapshot, ProcessSupervisor
from .ok_ww_log_monitor import run_nte_post_launch_ocr_click
from .script_error_log_monitor import build_script_error_watchers
from .window_detector import WindowDetector
from ..settings import (
    CHECK_INTERVAL,
    DEBUG_MODE,
    BACKUP_COUNT,
    GAME_CLOSE_GRACE_SEC,
    LOG_FILE,
    MIN_RUN_TIME,
    POST_CLOSE_LAUNCHER_WAIT,
    get_app_config,
    get_app_display_name,
    get_script_display_name,
    resolve_app_key,
    resolve_game_key,
)
from ..settings.discovery import remember_process_snapshot
from ..services.logging_setup import OwnedTimedRotatingFileHandler
from ..services.safe_log import safe_debug
from ..services.utils import clear_keyboard_buffer, get_saved_script_choice


WRAPPER_PROCESS_NAMES = {
    "cmd.exe",
    "conhost.exe",
    "explorer.exe",
    "powershell.exe",
    "pwsh.exe",
    "python.exe",
    "pythonw.exe",
}

# 游戏更新中跳过哨兵：等待游戏进程时检测到官方启动器在更新（如异环），
# 不等超时直接结束本轮。task_batch_runner 认这个字符串记为 skipped（不失败、不重试）。
GAME_UPDATING_SKIP = "游戏更新中，跳过"

# 蓝色星原（ok-ap）「上限已满」弹窗守卫总开关（2026-12-21，见 runtime/ap_popup_guard）。
# ok-ap 的 claim_home 是白名单式识别，微粒存满时的确认框它不认识 → 空等 20s 超时 →
# 整轮一键日常中止（12-20/12-21 四轮实测）。上游 #41/#359 未修，只能这边点掉。
# 关掉只需把它置 False（守卫完全不挂载，行为回到 12-21 之前）。
AP_POPUP_GUARD_ENABLED = True

# 脚本早退快速失败：pyappify 系脚本（ok-ap/ok-ww/ok-ef/ok-nte）的包装器
# 进程活着不代表引擎活着——引擎（pythonw）在 import 阶段就退时（参数被内部
# argparse 抢占、依赖缺失等），包装器照旧存活，GameAuto 只能干等
# timeouts.launch（600s）才记「启动超时」。这里给一个「引擎该出现却没出现」
# 的宽限窗口：超窗即判定脚本已死，立刻收口，别把 10 分钟烧在等一个不会来的进程上。
SCRIPT_ENGINE_MISSING_GRACE_SEC = 90

# 游戏进程消失后等脚本把当日报告写完的宽限（秒）。脚本常见收尾顺序是「先关
# 游戏、再写汇总报告」，进程一消失就立刻判"没交作业"会把正常收尾误判成失败
# 并白烧一轮重试；这里只给有界等待，超过仍无报告才按 game_exited_unconfirmed
# 收口（2026-12-17 分层定案配套）。
GAME_EXIT_REPORT_GRACE_SEC = 20


# 报告里算"收干净了"的任务状态：skipped（已跳过/暂不支持）与 success/already
# 一样不作为未完成项——团队口径里跳过项不进失败明细（05-daily-progress）。
_REPORT_FINISHED_STATUSES = ("success", "already", "skipped")


def _unfinished_task_names(report: Optional[Dict]) -> List[str]:
    """报告里"没收干净"的任务名（供收工文案带上明细项数）。

    只做展示：层 2 的成败结论一律走 `GameDailyRecord.completion_state()`
    （关键任务口径），这里数的是明细条数，不参与任何判定。
    """
    names: List[str] = []
    for item in (report or {}).get("tasks") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "pending").strip() in _REPORT_FINISHED_STATUSES:
            continue
        name = str(item.get("task_name") or item.get("task_key") or "").strip()
        names.append(name or "未命名任务")
    return names


def _brief_flow_failure(message) -> str:
    """启动后钩子的失败原因压缩成日报/状态栏能放的一行（2026-12-16）。

    模块回传的说明里往往带「（当前页面：…；OCR: …）」这类取证摘要，完整说明
    已经在模块里打了 ERROR 并落了 flow_failures；状态行只留原因本身，截到 80 字
    免得把日报撑开。逆水寒「游历 + 战令」两条流程共用这一份收口。
    """
    return str(message).split("（当前页面", 1)[0][:80]


def clear_motw_marker(path: str) -> bool:
    """清除单个文件的 MOTW（Mark of the Web）Zone.Identifier 备用数据流。

    Windows 给从网络下载的文件打上 Zone.Identifier ADS；ShellExecuteW 拉起这类
    可执行文件时弹「打开文件 - 安全警告」，必须有人点「运行」才继续。无人值守
    的一条龙里没人点，ShellExecuteW 会一直阻塞——2026-11-16 鸣潮实测挂 2351 秒
    后返回 SE_ERR_ACCESS_DENIED(5)，整批被拖垮。gameauto 本身是管理员进程，
    删这个 ADS 不需要额外提权，启动前顺手清掉即可。

    只处理传入的目标文件：pyappify 壳内部再拉起的 pythonw 不经过 ShellExecuteW、
    不会弹这个窗，没必要递归改整个第三方脚本目录（避免动到用户数据）。

    Args:
        path: 待启动文件（exe/bat/cmd/py）的完整路径。

    Returns:
        bool: 确实删掉了一个 Zone.Identifier 返回 True；本来就没有、路径不存在、
        或非 Windows 返回 False。异常一律吞掉——这是兜底加固，失败必须继续走
        原启动链路，绝不能因为清标记失败就阻断任务。
    """
    if not path or os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.kernel32.DeleteFileW(f"{path}:Zone.Identifier"))
    except Exception:
        # 清 MOTW 基础设施失败不能写日志（可能正是日志通道出问题），静默降级
        return False

# 日志队列化：GameAutomation logger 只挂 QueueHandler，写盘/转发由
# QueueListener 消费线程执行。E 盘/USB 盘 IO 卡住时仅消费线程阻塞，
# 任务线程的 logger.* 调用只是内存入队，永不钉死在坏盘上
# （2026-10-15 蓝屏复盘：同步写盘把任务线程挂到系统崩溃）。
_LOG_LISTENER = None
_LOG_LISTENER_ATEXIT = False
# 格式器提为模块常量：_rebuild_log_queue 与 _init_logger 共用，避免两处漂移
_LOG_FORMATTER = logging.Formatter(
    '[%(asctime)s.%(msecs)03d] [%(levelname)-8s] %(name)s:%(funcName)s:%(lineno)d - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
# 重建互斥 + 哨兵（2026-12-06 断流事故）：QueueListener 消费线程停止后业务
# 线程入队即返回、一切照常跑，文件日志静默丢失（当天 18:03:49 起 30+ 分钟
# 零写入，OCR 快照/sqlite 落库全正常，排查被日志骗了两轮）。哨兵线程周期
# 检查消费线程存活，死亡即自动重挂。
_LOG_QUEUE_LOCK = threading.Lock()
_LOG_GUARD: Optional[threading.Thread] = None
_LOG_GUARD_STOP = threading.Event()


def _file_log_disabled() -> bool:
    """测试子进程禁文件日志（GAMEAUTO_LOG_FILE_DISABLED / pytest 环境兜底）。"""
    return (
        os.environ.get("GAMEAUTO_LOG_FILE_DISABLED", "").strip().lower() in ("1", "true", "yes")
        or bool(os.environ.get("PYTEST_CURRENT_TEST"))
    )


def _rebuild_log_queue(logger: logging.Logger) -> None:
    """原子重建日志队列（QueueHandler + QueueListener + file/console）。

    2026-12-06 事故：旧实现先 stop 旧 listener、移除旧 QueueHandler，再构造新
    file handler——WebUI 懒初始化（state.get_controller 首次调用）等路径二次
    执行 _init_logger 时，构造中途失败（文件被瞬时占用等）会让旧 listener 已停、
    新 handler 没挂上 → 永久断流。现改为先构造全部新对象，成功后才替换旧件；
    构造失败抛异常时旧 listener 继续服务，日志不断流。
    """
    global _LOG_LISTENER
    with _LOG_QUEUE_LOCK:
        preserved = [
            h for h in logger.handlers[:]
            if h.__class__.__name__ in ("WebLogHandler", "UILogHandler")
        ]
        # 1) 先构造新组件——此时旧 listener 仍在服务，构造失败即抛、不断流
        new_file: Optional[TimedRotatingFileHandler] = None
        if not _file_log_disabled():
            os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
            from ..settings.manager import get_log_config
            backup_count = max(0, int(get_log_config().get("backup_count", BACKUP_COUNT) or 0))
            # 提权进程新建的日志文件默认属 Administrators 组；handler 重写 _open，
            # 创建/轮转时自动把所有者归给当前登录用户并授予完全控制。
            new_file = OwnedTimedRotatingFileHandler(
                LOG_FILE, when='midnight', interval=1, backupCount=backup_count, encoding='utf-8'
            )
            new_file.setFormatter(_LOG_FORMATTER)
        console = logging.StreamHandler()
        console.setFormatter(_LOG_FORMATTER)
        new_queue: "queue.Queue" = queue.Queue(-1)
        new_qh = QueueHandler(new_queue)
        listener_handlers = [h for h in (new_file, console, *preserved) if h is not None]
        new_listener = QueueListener(
            new_queue, *listener_handlers, respect_handler_level=True,
        )
        # 2) 构造全部成功，才替换旧件：停旧 listener、移除旧 QueueHandler、
        #    close 旧 listener 持有的 file 流（旧实现从不 close，每次重建泄漏一个）
        old_listener = _LOG_LISTENER
        _LOG_LISTENER = None
        if old_listener is not None:
            try:
                old_listener.stop()
            except Exception:  # noqa: BLE001 - 日志设施自身失败
                # 旧 listener 线程可能已自行结束/队列已关；失败不影响下面重挂
                # （移除 handler + close 旧流 + 起新 listener）。这里不写日志：
                # 拆件期间 logger 状态未就绪，写入可能丢失或再次抛错。
                pass
        for h in logger.handlers[:]:
            if h.__class__.__name__ in ("WebLogHandler", "UILogHandler"):
                continue
            logger.removeHandler(h)
        if old_listener is not None:
            for h in getattr(old_listener, "handlers", []) or []:
                try:
                    h.close()
                except Exception:  # noqa: BLE001 - 日志设施自身失败
                    # 流可能已被 listener 线程关过或已断开，close 抛错无影响：
                    # 旧句柄不再被引用，会随 GC 释放。这里同样不写日志：旧件已拆、
                    # 新 logger 还没挂上，写了也可能丢或再抛。
                    pass
        logger.addHandler(new_qh)
        new_listener.start()
        _LOG_LISTENER = new_listener


def _log_listener_alive() -> bool:
    """哨兵判活：消费线程还在即认为可用（拿不到引用时不误判）。

    CPython ≥3.13 的 QueueListener 把消费线程存 `_thread`（`_monitor` 是
    推送方法本身）；旧版本 `_monitor` 直接是线程对象。两者都防御。
    """
    listener = _LOG_LISTENER
    if listener is None:
        return False
    monitor = getattr(listener, "_thread", None) or getattr(listener, "_monitor", None)
    if monitor is None or not hasattr(monitor, "is_alive"):
        return True
    return bool(monitor.is_alive())


def _ensure_log_guard(logger: logging.Logger) -> None:
    """启动日志哨兵线程（生产文件日志启用时；daemon、进程退出自动消亡）。"""
    global _LOG_GUARD
    if _file_log_disabled() or _LOG_GUARD_STOP.is_set():
        return
    if _LOG_GUARD is not None and _LOG_GUARD.is_alive():
        return
    _LOG_GUARD = threading.Thread(
        target=_log_guard_loop, args=(logger,), name="log-listener-guard", daemon=True
    )
    _LOG_GUARD.start()


def _log_guard_loop(logger: logging.Logger) -> None:
    """日志哨兵主循环：消费线程死亡 → 自动重挂文件日志。

    告警走 stderr 而非 GameAutomation logger——此刻正是日志通道死亡的时刻，
    走正常 logger 会再次静默入队丢失。
    """
    while not _LOG_GUARD_STOP.wait(5.0):
        try:
            if _log_listener_alive():
                continue
            with _LOG_QUEUE_LOCK:
                if _LOG_LISTENER is not None:
                    continue  # 其他线程已并发重建
            print("[日志哨兵] QueueListener 消费线程已停止，自动重挂文件日志",
                  file=sys.stderr, flush=True)
            _rebuild_log_queue(logger)
            print("[日志哨兵] 文件日志已重挂", file=sys.stderr, flush=True)
        except Exception as exc:  # noqa: BLE001 - 哨兵绝不能死
            try:
                print(f"[日志哨兵] 重挂失败: {exc}", file=sys.stderr, flush=True)
            except Exception:  # noqa: BLE001 - 最后一层输出通道也失败
                # pythonw 下 sys.stderr 可能是 None、或控制台句柄已关闭；此时既没有
                # logger（正在修的就是它）也没有 stderr，唯一正确动作是什么都不做。
                pass


def _stop_log_listener():
    global _LOG_LISTENER
    _LOG_GUARD_STOP.set()
    guard = _LOG_GUARD
    if guard is not None and guard.is_alive():
        guard.join(timeout=2.0)
    listener = _LOG_LISTENER
    _LOG_LISTENER = None
    if listener is not None:
        try:
            listener.stop()
        except Exception:
            # 日志监听器正在退出，不能再写日志：此时写入可能丢失或再抛
            pass


# 启动调用超时（2026-11-26 实跑事故）：启动调用本身可能被系统级弹窗卡死，
# 一旦卡住不只是这一个游戏失败——整个批次都停在这一行里。11-26 无限暖暖
# 的 run_one_dragon.bat 走 ShellExecuteW 挂了 3 小时 05 分才返回 5（拒绝访问），
# 期间后续白荆/薅羊毛/CJ 与 10:01 的定时任务一个都没跑。
# 现在：.bat/.cmd 改走 cmd /c 直连 CreateProcess（不经 shell 关联，没弹窗），
# 且所有启动调用统一套有界等待，超时按「启动失败」收口、后续任务继续。
LAUNCH_CALL_TIMEOUT_SEC = 60.0

# 直接 CreateProcess 拉 cmd/python 时单独开窗：原先 ShellExecuteW 会给第三方
# 脚本弹一个控制台窗口（用户靠它看脚本输出），GUI 进程（pythonw）派生控制台
# 程序时窗口归属不稳定，显式开新控制台保持原观感。
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)


def _build_launcher_command(
    launcher: str, params: List[str], hidden: bool = False
) -> Tuple[str, List[str], int]:
    """把配置里的启动器规整成 (kind, argv, creationflags)。

    kind:
      - "process"：argv 直接交给 subprocess.Popen（.exe / .bat / .cmd / .py）；
      - "shell"：只有 .lnk、网址等确实需要 shell 关联的目标才回退 ShellExecuteW。

    .bat/.cmd 必须经 cmd /c：CreateProcess 不能直接执行批处理；而让批处理走
    ShellExecuteW 就等于把启动权交回 shell 关联——附件管理器/提权弹窗一出现
    就会无限期阻塞（见 LAUNCH_CALL_TIMEOUT_SEC 的事故记录）。cmd /c 不经过
    附件管理器，没有这个对话框。

    Args:
        launcher: 启动器完整路径（.exe/.bat/.cmd/.py，或 .lnk/网址）。
        params: 传给启动器的参数列表（保持顺序）。
        hidden: True 时不开控制台窗口（special 启动器语义，旧行为是 CREATE_NO_WINDOW）。

    Returns:
        (kind, argv, creationflags)；kind=="shell" 时 argv 为空、调用方改用
        ShellExecuteW 并自行判断返回码。
    """
    if isinstance(params, str):
        params = [params]
    name = os.path.basename(str(launcher or "")).lower()
    args = [str(p) for p in (params or [])]
    flags = subprocess.CREATE_NO_WINDOW if hidden else CREATE_NEW_CONSOLE
    if name.endswith((".bat", ".cmd")):
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        return "process", [comspec, "/c", str(launcher), *args], flags
    if name.endswith(".py"):
        import sys as _sys
        return "process", [str(_sys.executable), str(launcher), *args], flags
    if name.endswith(".exe"):
        return "process", [str(launcher), *args], (subprocess.CREATE_NO_WINDOW if hidden else 0)
    # .lnk / 网址 / 无扩展名：只能交给 shell 关联（仍然套超时，不许阻塞任务线程）
    return "shell", [], 0


def _call_with_timeout(fn, timeout: float) -> Tuple[bool, object, Optional[BaseException]]:
    """在旁路 daemon 线程里执行可能永久阻塞的调用，最多等 timeout 秒。

    Win32 的 ShellExecuteW / CreateProcess 都可能因为系统弹窗、被挂起的会话
    长时间不返回；这类调用绝不能跑在任务线程上，否则一个调用就拖死整批任务。
    超时后本函数立刻返回，调用线程留在后台（daemon，不拖住进程退出），
    迟到的返回值由调用方丢弃并记日志。

    Returns:
        (finished, value, error)：finished=False 表示超时；否则 value 是 fn 的
        返回值、error 是它抛出的异常（二选一）。
    """
    box: Dict[str, object] = {}
    done = threading.Event()

    def _runner():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - 由调用方按启动失败收口
            box["error"] = exc
        finally:
            done.set()

    threading.Thread(target=_runner, name="launch-call", daemon=True).start()
    finished = done.wait(max(0.1, float(timeout or 0.1)))
    return finished, box.get("value"), box.get("error")


def _shell_execute(launcher: str, param_str: str, exe_dir: str) -> int:
    """ShellExecuteW 薄封装（测试可打桩；返回码语义同 Win32，<=32 即失败）。"""
    return int(
        ctypes.windll.shell32.ShellExecuteW(None, "open", launcher, param_str, exe_dir, 1)
    )

class AutomationController:
    def __init__(self):
        self.logger = self._init_logger()
        self.stop_current_task = False
        # 任务级中止标志（2026-11-16）：心跳看门狗只让当前卡死的任务退出，
        # 绝不能写 stop_current_task——那是"用户停止整批"的语义，写了会让
        # task_batch_runner 把当前任务算作 stopped 并静默 break 掉后续所有游戏。
        self.watchdog_aborted_task = False
        # Agent「跳过当前任务」标志（2026-12-21）：与看门狗同层，只让当前任务
        # 的等待/流程安全点退出；批次层消费后把本任务记 skipped 并继续后面的任务。
        # 与 stop_current_task 分开，避免被当成整批停止。
        self.skip_current_task = False
        # ok-ww 模块化 runner（阶段 1：DailyTask）。保持 None 时走旧的可执行文件链路。
        self._module_session = None
        self._module_task_thread = None
        self._module_task_result = None
        # 模块任务返回的 task.info 快照（ok-hna DailyItems 等子项结果）。execute_task
        # 的 finally 会清 _module_task_result，但日报子项落库在批次层、晚于 finally，
        # 所以单独留一份；下个模块任务启动时覆盖。测试桩 __new__ 绕过构造时，读取侧
        # 一律 getattr 防御。
        self.last_module_task_info = {}
        # 当前任务的 BetterGI 日志监控（仅原神：task_batch_runner 在 execute_task
        # 前挂载、execute_task 的 finally 里清空）。_monitor_game 每轮
        # poll_stall() 轮询，命中"等待主界面后日志停滞"即提前强杀
        # （2026-12-03 #629 事故：卡等待主界面 89 分钟空转到超时）。
        # 测试桩 __new__ 绕过构造时，读取侧一律 getattr 防御。
        self.active_bettergi_monitor = None
        # 蓝色星原「上限已满」确认弹窗守卫（2026-12-21，见 runtime/ap_popup_guard）：
        # ok-ap 的 claim_home 不认这个弹窗 → 空等 20s 超时 → 整轮一键日常中止。
        # 监控阶段挂载（_start_ap_popup_guard），execute_task 的 finally 摘掉。
        # 测试桩 __new__ 绕过构造时，读取侧一律 getattr 防御。
        self._ap_popup_guard = None
        # 本次任务「游戏正常退出」时解析到的那份脚本报告（_monitor_game 写入、
        # _settle_task_result 读出并清空）。只为省一次重复读日志——收尾文案与
        # 未完成明细直接用这份解析结果。测试桩 __new__ 绕过构造时，读取侧
        # 一律 getattr 防御。
        self._game_exit_report_snapshot: Optional[Dict] = None
        # 最近一次 _start_launcher 经 CreateProcess 拿到的 PID（ShellExecuteW 通道
        # 拿不到，保持 None）。cleanup_by_pid_only 的任务靠它认领本轮进程——只认
        # 自己拉起的那个 PID，不按启动器文件名去猜（见 _launch_normal）。
        self._last_launch_pid: Optional[int] = None
        # 本轮模块任务里游戏客户端是谁拉起的（三态，2026-12-22「一条龙打完就关」）：
        # True  = 本轮由 GameAuto 经启动器拉起 → 收尾直接关闭，不再留在前台；
        # False = 任务开始时游戏已在跑（用户自己的实例）→ 收尾不动它；
        # None  = 未知（script_starts_game 交给脚本拉起等）→ 退回最小化。
        # 见 _ensure_game_running_for_module / _settle_leftover_game_window。
        # 测试桩 __new__ 绕过构造，读取侧一律 getattr 防御。
        self._module_game_launch_owned: Optional[bool] = None
        # 任务线程心跳看门狗：任务线程卡死（IO 挂起/死锁）时留现场并止损。
        # 与 hang_watchdog（只盯主线程）互补，见 services/task_heartbeat_watchdog。
        from ..services.task_heartbeat_watchdog import TaskHeartbeatWatchdog
        from ..settings.paths import WATCHDOG_TASK_LOG_FILE
        self._heartbeat = TaskHeartbeatWatchdog(
            self.logger,
            WATCHDOG_TASK_LOG_FILE,
            stall_timeout=float(
                get_app_config("_global").get("task_heartbeat_timeout_sec", 600)
                or 600
            ),
        )
        self.logger.info("键盘检测与快捷键监听功能已禁用")

    def _task_abort_requested(self) -> bool:
        """当前任务是否该退出。

        用户点停止（整批）和看门狗止损（仅本任务）都算；批次调度层只读
        `stop_current_task`，因此看门狗不会连坐后面的任务。
        """
        # 既有测试桩常用 __new__ 绕过构造，两个标志都要防御式读取。
        return bool(
            getattr(self, "stop_current_task", False)
            or getattr(self, "watchdog_aborted_task", False)
            or getattr(self, "skip_current_task", False)
        )

    def _init_logger(self):
        logger = logging.getLogger("GameAutomation")
        logger.setLevel(logging.DEBUG if DEBUG_MODE else logging.INFO)
        logger.propagate = False

        # 原子重建队列：构造失败时旧 listener 继续服务，绝不断流
        # （旧实现先停旧 listener 再构造新件，WebUI 懒初始化等二次执行路径
        # 构造失败即永久断流——2026-12-06 事故，见 _rebuild_log_queue）。
        # 旧 handler 清理（保留 WebUI / QML 的内存转发 handler，避免初始化时
        # 清掉导致日志不可见）已并入 _rebuild_log_queue 的替换段。
        global _LOG_LISTENER_ATEXIT
        _rebuild_log_queue(logger)
        _ensure_log_guard(logger)
        if not _LOG_LISTENER_ATEXIT:
            atexit.register(_stop_log_listener)
            _LOG_LISTENER_ATEXIT = True

        return logger

    def _start_key_listener(self):
        return

    def _cleanup_key_listener(self):
        clear_keyboard_buffer()

    def _is_wrapper_process_name(self, name: str) -> bool:
        return str(name or "").strip().lower() in WRAPPER_PROCESS_NAMES

    def _is_wrapper_snapshot(self, snapshot: Optional[ProcessSnapshot]) -> bool:
        if snapshot is None:
            return False
        if self._is_wrapper_process_name(snapshot.name):
            return True
        return self._is_wrapper_process_name(os.path.basename(str(snapshot.exe_path or "")))

    def _watchdog_beat(self) -> None:
        """任务线程心跳统一出口（06-robustness：长等待循环每轮必须打心跳）。

        防御式取 _heartbeat：测试套件用 __new__ 绕过 __init__ 构造桩实例
        （suite_wuwa_window_wait / suite_baijing_fitting 直调
        _wait_game_window_ready），此时静默跳过——桩场景没有看门狗可喂。
        """
        heartbeat = getattr(self, "_heartbeat", None)
        if heartbeat is not None:
            heartbeat.beat()

    def _configured_game_process_name(self, config: dict) -> str:
        game_cfg = config.get("game")
        if not isinstance(game_cfg, dict):
            return ""

        configured_name = str(game_cfg.get("process_name", "") or "").strip()
        if configured_name and not self._is_wrapper_process_name(configured_name):
            return configured_name

        exe_name = os.path.basename(str(game_cfg.get("exe_path", "") or "").strip())
        if exe_name and not self._is_wrapper_process_name(exe_name):
            return exe_name

        return ""

    def _foreground_window_pid(self) -> Optional[int]:
        try:
            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                return None
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            return pid or None
        except Exception:
            return None

    def _find_visible_window_by_pid(self, pid: Optional[int]) -> Optional[int]:
        if not pid:
            return None
        for _, hwnd, candidate_pid in self._visible_window_candidates():
            if candidate_pid == pid:
                return hwnd
        return None

    def _game_family_has_visible_window(self, root_pid: Optional[int]) -> bool:
        """判断游戏进程及其全部子进程是否仍拥有可见窗口。

        仅当整个进程族都没有可见窗口时，才认为游戏已进入关闭/退出流程
        （避免把'主进程无窗口但子进程持窗'的正常游戏误判为已关闭）。
        """
        if not root_pid:
            return False
        visible_pids = {pid for _, _, pid in self._visible_window_candidates()}
        try:
            root = psutil.Process(root_pid)
            family_pids = {root.pid, *(child.pid for child in root.children(recursive=True))}
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False
        return bool(family_pids & visible_pids)

    def _activate_window(self, hwnd: int) -> bool:
        activation_errors: List[str] = []

        try:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, 9)
        except Exception as exc:
            activation_errors.append(f"ShowWindow: {exc}")

        for action_name, action in (
            ("BringWindowToTop", win32gui.BringWindowToTop),
            ("SetForegroundWindow", win32gui.SetForegroundWindow),
            ("SetActiveWindow", win32gui.SetActiveWindow),
        ):
            try:
                action(hwnd)
            except Exception as exc:
                activation_errors.append(f"{action_name}: {exc}")

        try:
            foreground_hwnd = win32gui.GetForegroundWindow()
        except Exception:
            foreground_hwnd = None

        activated = foreground_hwnd == hwnd
        if activation_errors and not activated:
            self.logger.debug('窗口激活未完全成功 HWND=%s: %s', hwnd, '; '.join(activation_errors))
        return activated

    def _is_pid_running(self, pid: int) -> bool:
        try:
            proc = psutil.Process(pid)
            return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def _log_detected_process(self, role: str, snapshot: Optional[ProcessSnapshot], *, source: str = ""):
        if snapshot is None:
            return
        suffix = f" [来源: {source}]" if source else ""
        self.logger.info('%s识别结果%s: %s', role, suffix, ProcessSupervisor.describe_process(snapshot))

    def _collect_process_family_snapshots(self, root_pid: Optional[int]) -> List[ProcessSnapshot]:
        if not root_pid:
            return []

        snapshots: List[ProcessSnapshot] = []
        try:
            root = psutil.Process(root_pid)
            for proc in [root, *root.children(recursive=True)]:
                snapshot = ProcessSupervisor.snapshot_process(proc)
                if snapshot is not None:
                    snapshots.append(snapshot)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return []

        snapshots.sort(key=lambda item: item.create_time, reverse=True)
        return snapshots

    def _log_script_process_context(
        self,
        script_snapshot: Optional[ProcessSnapshot],
        launch_started_at: float,
    ) -> Optional[ProcessSnapshot]:
        self._log_detected_process("脚本进程", script_snapshot, source="启动后识别")
        if script_snapshot is None:
            return None

        if not self._is_wrapper_snapshot(script_snapshot):
            return script_snapshot

        descendants = []
        preferred_snapshot = None
        for snapshot in self._collect_process_family_snapshots(script_snapshot.pid):
            if snapshot.pid == script_snapshot.pid or snapshot.pid == os.getpid():
                continue
            if snapshot.create_time and snapshot.create_time < launch_started_at - 2:
                continue
            descendants.append(ProcessSupervisor.describe_process(snapshot))
            if preferred_snapshot is None and not self._is_wrapper_snapshot(snapshot):
                preferred_snapshot = snapshot

        if descendants:
            self.logger.info('脚本入口进程为包装器，当前子进程: %s', '; '.join(descendants[:5]))

        if preferred_snapshot is None:
            self.logger.warning("脚本入口进程仍是包装器，跳过将包装器当作脚本本体")
            return None

        return preferred_snapshot

    def _visible_window_candidates(self) -> List[tuple[int, int, int]]:
        candidates: List[tuple[int, int, int]] = []

        def callback(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            try:
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                if right <= left or bottom <= top:
                    return
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if not pid or pid == os.getpid():
                    return
                area = (right - left) * (bottom - top)
            except Exception:
                return

            candidates.append((area, hwnd, pid))

        win32gui.EnumWindows(callback, None)
        candidates.sort(reverse=True)
        return candidates

    def _detect_game_process_snapshot(
        self,
        configured_name: str,
        launch_started_at: float,
        *,
        script_snapshot: Optional[ProcessSnapshot] = None,
        launcher_name: str = "",
    ) -> Optional[ProcessSnapshot]:
        preferred_name = str(configured_name or "").strip().lower()
        script_name = (script_snapshot.name.lower() if script_snapshot and script_snapshot.name else "")
        launcher_name = str(launcher_name or "").strip().lower()
        best_snapshot = None
        best_score = None
        for area, _, pid in self._visible_window_candidates():
            snapshot = ProcessSupervisor.snapshot_pid(pid)
            if snapshot is None or snapshot.pid == os.getpid():
                continue

            name_lower = snapshot.name.lower()
            if preferred_name and name_lower == preferred_name:
                return snapshot
            if snapshot.create_time and snapshot.create_time < launch_started_at - 2:
                continue
            if self._is_wrapper_snapshot(snapshot):
                continue
            if script_name and name_lower == script_name:
                continue
            if launcher_name and name_lower == launcher_name:
                continue

            score = (
                area,
                snapshot.create_time,
            )
            if best_score is None or score > best_score:
                best_score = score
                best_snapshot = snapshot

        return best_snapshot

    @staticmethod
    def _script_engine_patterns(config: dict) -> List[Tuple[str, str]]:
        """从 cleanup_cmd_patterns 提取脚本引擎的 (进程名, 命令行特征) 列表。

        cleanup_cmd_patterns 记的是「包装器退出后按名杀不到的真实引擎子进程」
        （ok 系为 pythonw.exe + 任务特征串），正好就是判断脚本是否真的活着的
        依据。返回空列表表示该应用没声明引擎特征，不做早退判定。
        """
        patterns: List[Tuple[str, str]] = []
        for pattern in config.get("cleanup_cmd_patterns", []) or []:
            if not isinstance(pattern, dict):
                continue
            name = str(pattern.get("name") or "").strip()
            cmd = str(pattern.get("cmdline") or "").strip()
            if name and cmd:
                patterns.append((name, cmd))
        return patterns

    def _wait_for_game_process_snapshot(
        self,
        app_name: str,
        config: dict,
        launch_config: dict,
        launch_started_at: float,
        runtime_processes: Dict[str, ProcessSnapshot],
        script_choice: Optional[str] = None,
        progress_hint=None,
    ) -> Tuple[Optional[ProcessSnapshot], str]:
        """等待游戏进程，返回 (snapshot, reason)。

        双预算：平时按 timeouts.launch 找进程；progress_hint 命中（更新中）时
        改按 timeouts.update 等更新结束（更新完游戏出来照常跑，不跳过）。
        更新行超过 180 秒没再出现视为更新停滞，回到 launch 预算收尾。
        reason ""=正常，"updating"=更新预算也耗尽，调用方记跳过而非失败，
        "script_exited"=脚本引擎提前退出（引擎始终没出现），快速失败而非等满预算。
        """
        game_cfg = config.get("game") if isinstance(config.get("game"), dict) else {}
        raw_configured_name = str(game_cfg.get("process_name", "") or "").strip()
        raw_game_exe = str(game_cfg.get("exe_path", "") or "").strip()
        configured_name = self._configured_game_process_name(config)
        timeout = int(config["timeouts"]["launch"])
        update_timeout = int((config.get("timeouts") or {}).get("update", 0) or 0)
        start = time.time()

        if raw_configured_name and not configured_name:
            self.logger.warning(
                '[%s] 当前 game.process_name 为包装器进程 %s，本轮忽略该配置并改用真实游戏识别',
                app_name,
                raw_configured_name,
            )
        elif raw_configured_name and configured_name and configured_name.lower() != raw_configured_name.lower():
            self.logger.warning(
                '[%s] 当前 game.process_name 为包装器进程 %s，本轮改用 game.exe_path 推导出的精确进程名 %s',
                app_name,
                raw_configured_name,
                configured_name,
            )
        elif not raw_configured_name and raw_game_exe and configured_name:
            self.logger.info('[%s] 未配置 game.process_name，本轮改用 game.exe_path 推导出的精确进程名 %s', app_name, configured_name)

        if not configured_name:
            self.logger.error('[%s] 未配置可精确识别的游戏进程名，已禁用未知窗口/未知进程兜底', app_name)
            return None, ""

        self.logger.info('等待游戏进程启动: %s (超时: %s秒)', configured_name, timeout)

        last_log = 0.0
        polls = 0
        last_update_seen = 0.0
        updating_announced = False
        # 脚本引擎早退检测：pyappify 系脚本的包装器（ok-ap.exe 等）活着不代表
        # 引擎活着。引擎（pythonw）在 import 阶段就退时——最典型的是参数被脚本
        # 内部的 argparse 抢先消费（2026-11-29 ok-ap 的 -h 被 logger.py 的
        # 独立 argparse 当成 --help，脚本 SystemExit(0) 秒退）——包装器照旧存活，
        # 引擎却永远不会出现，游戏也永远不会被拉起。这里按 cleanup_cmd_patterns
        # 声明的真实引擎特征做存活判定，超过宽限窗口仍未见引擎即判脚本已死。
        engine_patterns = self._script_engine_patterns(config)
        engine_missing_since = 0.0
        while True:
            now = time.time()
            if self._task_abort_requested():
                return None, ""

            snapshot = ProcessSupervisor.find_process_snapshot(configured_name, exact_name=True)

            if snapshot is not None:
                runtime_processes["game"] = snapshot
                self._log_detected_process("游戏进程", snapshot, source="精确进程名")
                remember_process_snapshot(app_name, "game", snapshot, script_choice=script_choice, logger=self.logger)
                return snapshot, ""

            # 脚本引擎早退 → 快速失败：引擎该在启动后很快出现（pyappify 拉起
            # pythonw 通常在 1~2 秒内），宽限窗口内一直没出现说明脚本已经死了，
            # 等下去只会白烧 timeouts.launch（600s）再报「启动超时」，掩盖真因。
            if engine_patterns:
                engine_alive = any(
                    ProcessSupervisor.find_process(name, cmd_pattern=cmd) is not None
                    for name, cmd in engine_patterns
                )
                if engine_alive:
                    engine_missing_since = 0.0
                elif not engine_missing_since:
                    engine_missing_since = now
                elif now - engine_missing_since >= SCRIPT_ENGINE_MISSING_GRACE_SEC:
                    self.logger.error(
                        '[%s] 脚本引擎进程始终未出现（%s），判定脚本已提前退出，不再等待游戏进程 %s（已浪费 %ss）',
                        app_name,
                        engine_patterns,
                        configured_name,
                        int(now - start),
                    )
                    return None, "script_exited"

            # 更新感知：约每 10 秒查一次。更新中则按 update 预算等（等完照常跑日常），
            # 更新行停滞超 180 秒则回到 launch 预算收尾；update 未配置才直接跳过。
            polls += 1
            if progress_hint is not None and polls % 5 == 0:
                try:
                    if progress_hint():
                        last_update_seen = now
                        if update_timeout <= 0:
                            self.logger.warning('[%s] 检测到游戏正在更新，跳过本次等待', app_name)
                            return None, "updating"
                        if not updating_announced:
                            self.logger.info(
                                '[%s] 游戏正在更新，按更新预算等待（最长 %s 分钟），更新完继续跑', app_name, update_timeout // 60)
                            updating_announced = True
                except Exception as exc:
                    self.logger.debug("[%s] 检查更新状态失败: %s", app_name, exc)

            updating = last_update_seen and (now - last_update_seen) <= 180
            limit = update_timeout if updating else timeout
            if now - start >= limit:
                break

            elapsed = int(now - start)
            remaining = int(limit - (now - start))
            if time.time() - last_log >= 2:
                if updating:
                    self.logger.debug('等待游戏更新完成... (已等待: %ss，更新预算剩余: %ss)', elapsed, remaining)
                else:
                    self.logger.debug('等待游戏进程中... (已等待: %ss, 剩余: %ss)', elapsed, remaining)
                last_log = time.time()
            # 任务线程心跳：这里是「等游戏进程 / 等版本更新」的长轮询，必须和
            # _monitor_game 主循环一样每轮上报。2026-11-05 异环更新补跑连撞
            # 3 次 600s：timeouts.launch=600、update=7200 都不短于全局心跳阈值
            # 600s，而本循环以前不打心跳 → 看门狗把正常轮询当成死锁，10 分钟就
            # 强杀，补跑队列 attempt 1/2/3 各白烧一次（现场栈停在 time.sleep(2)）。
            self._heartbeat.beat()
            time.sleep(2)

        # 预算耗尽时如果更新行还新鲜（超大更新超过 update 上限），记跳过而非失败，
        # 免得失败重试再烧几个小时
        if last_update_seen and (time.time() - last_update_seen) <= 180:
            self.logger.warning('[%s] 更新预算耗尽仍未见游戏进程，本次跳过', app_name)
            return None, "updating"
        self.logger.warning('未检测到目标游戏进程 (等待超时: %s秒)', timeout)
        return None, ""

    @staticmethod
    def _cleanup_by_pid_only(config: dict) -> bool:
        """该游戏的收尾是否只按 PID 清理（app 配置 cleanup_by_pid_only，默认关）。

        打开后，凡是由 launcher / script_process_name 文件名**推导**出来的按名杀
        一律不做（收尾的启动器主进程与脚本名兜底、启动前预清理、收尾轮询扫杀的
        候选名），只杀本轮亲手拉起且身份核对得上的 PID 及其子树。给启动器文件名
        是通用名的游戏用（白银之城 / 逆水寒的根 stub 都叫 Launcher.exe，按名杀
        会连坐蓝原、鸣潮的启动器）。显式点名的 cleanup_processes /
        cleanup_cmd_patterns / close_launcher_processes 与"游戏目录内"的窗口兜底
        不受影响——那是明确点名或本游戏安装目录的范围，仍是漏杀时的补刀口。
        """
        return bool((config or {}).get("cleanup_by_pid_only", False))

    @staticmethod
    def _is_owned_pid_alive(pid: Optional[int], snapshot: Optional[ProcessSnapshot]) -> bool:
        """cleanup_by_pid_only 的身份核对：PID 仍是启动时登记的那个进程才返回 True。

        只凭 PID 不够——stub 型启动器（根 Launcher.exe 拉起真启动器后秒退）的任务
        能跑半小时，期间系统可能把 PID 回收分给别的程序，收尾照 PID 杀就是误杀。
        所以三样都要对上：PID 存活、创建时间与登记值一致（留 2 秒容差：创建时间
        基于系统时钟，任务期间 NTP / 手动校时会让两次读取有少量偏差）、进程名
        一致。登记快照缺失同样不认：宁可不杀，也不认错。
        """
        if pid is None or snapshot is None or snapshot.pid != pid or not snapshot.create_time:
            return False
        try:
            proc = psutil.Process(pid)
            if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                return False
            if abs(float(proc.create_time()) - float(snapshot.create_time)) > 2.0:
                return False
            return (proc.name() or "").strip().lower() == (snapshot.name or "").strip().lower()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return False

    def _kill_processes_by_name(
        self,
        process_name: str,
        reason: str,
        *,
        exact_name: bool = True,
        skip_pids: Optional[set] = None,
        cmd_pattern: Optional[str] = None,
    ):
        if not process_name:
            return

        skip_pids = skip_pids or set()
        matched = ProcessSupervisor.find_processes(process_name, cmd_pattern, exact_name=exact_name)
        if not matched:
            return

        for proc in matched:
            if proc.pid in skip_pids:
                continue
            try:
                proc_name = proc.name()
            except psutil.NoSuchProcess:
                continue
            self.logger.info('%s: %s (PID: %s)', reason, proc_name, proc.pid)
            ProcessSupervisor.safe_kill_process(proc.pid)

    def _script_install_roots(self, config: dict, script_choice: Optional[str] = None) -> List[str]:
        """收集脚本安装目录，用于启动前清掉包装器/子进程残留。"""
        exes: List[str] = []
        discovery = config.get("_discovery") if isinstance(config.get("_discovery"), dict) else {}
        for value in (
            config.get("script_exe_path"),
            config.get("launcher"),
            discovery.get("script_exe_path"),
            discovery.get("launcher"),
        ):
            if value:
                exes.append(str(value))
        for option in config.get("launcher_options") or []:
            if not isinstance(option, dict):
                continue
            if script_choice and option.get("name") != script_choice:
                continue
            for key in ("launcher", "script_exe_path"):
                if option.get(key):
                    exes.append(str(option[key]))

        roots: List[str] = []
        for exe in exes:
            path = os.path.abspath(exe)
            root = path if os.path.isdir(path) else os.path.dirname(path)
            # 防御：拒绝盘符根/过短路径，避免把整个盘当安装目录清
            if not root or len(Path(root).parts) < 2:
                continue
            if root not in roots:
                roots.append(root)
        return roots

    def _kill_processes_under_roots(
        self,
        roots: List[str],
        reason: str,
        *,
        skip_pids: Optional[set] = None,
    ) -> List[int]:
        """终止可执行文件位于指定安装目录下的进程（含 pythonw 等子进程）。"""
        if not roots:
            return []
        skip_pids = set(skip_pids or ())
        norm_roots = []
        for root in roots:
            try:
                norm_roots.append(os.path.normcase(os.path.abspath(root)).rstrip("\\") + "\\")
            except OSError:
                continue
        if not norm_roots:
            return []

        killed: List[int] = []
        for proc in psutil.process_iter(["pid", "name", "exe"]):
            try:
                info = proc.info or {}
                pid = info.get("pid")
                exe = str(info.get("exe") or "")
                if not pid or pid in skip_pids or not exe:
                    continue
                norm_exe = os.path.normcase(os.path.abspath(exe))
                if not any(norm_exe.startswith(root) for root in norm_roots):
                    continue
            except (psutil.Error, OSError):
                continue
            self.logger.info('%s: %s (PID: %s, %s)', reason, info.get('name'), pid, exe)
            ProcessSupervisor.safe_kill_process(pid)
            killed.append(pid)
            skip_pids.add(pid)
        return killed

    def _cleanup_stale_script_before_launch(
        self,
        config: dict,
        game_display: str,
        script_choice: Optional[str] = None,
    ):
        """所有脚本任务启动前统一清一次：进程名 + 启动器 + 安装目录内残留。"""
        skip_pids = {os.getpid()}
        try:
            for parent in psutil.Process(os.getpid()).parents():
                skip_pids.add(parent.pid)
        except (psutil.Error, OSError):
            pass

        script_process_name = str(config.get("script_process_name", "") or "").strip()
        if script_process_name and self._cleanup_by_pid_only(config):
            # 只按 PID 的游戏启动前没有"本轮进程"可认：script_process_name 多半是
            # 路径发现从 stub 型启动器回写的通用名（launcher.exe），按名清会扫到
            # 别的游戏正在跑的启动器。
            self.logger.info(
                '[%s] cleanup_by_pid_only：跳过按名清理脚本进程 %s', game_display, script_process_name
            )
        elif script_process_name and not self._is_wrapper_process_name(script_process_name):
            self._kill_processes_by_name(
                script_process_name,
                f"终止已有脚本进程: {script_process_name}",
                exact_name=True,
                skip_pids=skip_pids,
            )
        elif script_process_name:
            self.logger.warning(
                '[%s] 脚本进程 %s 为包装器进程，跳过按名清理以免误杀', game_display, script_process_name
            )

        # 启动器与附加清理清单（cleanup_processes / cleanup_cmd_patterns）
        self._kill_related_processes(config, None, include_game=False, include_script=False)

        roots = self._script_install_roots(config, script_choice)
        killed = self._kill_processes_under_roots(
            roots, f"[{game_display}] 终止脚本安装目录残留进程", skip_pids=skip_pids
        )
        self.logger.info(
            '[%s] 启动前清理完成: 安装目录 %s，额外终止 %s 个进程', game_display, roots or '无', len(killed)
        )
        if killed:
            time.sleep(0.5)

    def _run_prelaunch_flow(self, config: dict, game_display: str) -> Tuple[bool, str]:
        flow_key = config.get("prelaunch_flow")
        if not flow_key:
            return True, ""

        self.logger.info('[%s] 执行前置启动流程: %s', game_display, flow_key)
        try:
            ok, msg = run_flow(self.logger, flow_key, stop_check=self._task_abort_requested)
        except Exception as exc:  # noqa: BLE001 - 留证后原样抛，任务级照旧收口
            # 2026-12-13 通用取证口径：异常退出必须先留证；此处窗口通常还活着。
            from .evidence_guard import record_exception

            record_exception(self.logger, flow_key, f"前置流程 {flow_key}", exc)
            raise
        if ok:
            self.logger.info('[%s] 前置启动流程完成: %s', game_display, msg)
        else:
            self.logger.error('[%s] 前置启动流程失败: %s', game_display, msg)
        return ok, msg

    def _game_exit_report_fresh(self, app_name: str, profile, started_at: float) -> Optional[Dict]:
        """层 1：取「本次任务启动后新写」的脚本日常报告（只校验时间新鲜度）。

        返回解析结果 dict（供收尾/明细复用，省一次重复读日志），没有本次报告
        返回 None。**刻意不判 is_all_success**（2026-12-17 分层定案）：

        - 进程消失不等于脚本交了作业：卡更新弹窗被人肉关游戏时脚本根本没写
          本次报告，靠"报告时间晚于本次启动"就能挡住这类假成功，不需要额外
          要求"全部任务成功"。
        - 边角任务（异环影院约会/异象家具、暖暖美鸭梨挖掘）天天失败，把它们
          当成整轮失败的判据会让每次正常收工都触发重试，与 2026-10 定案的
          「边角失败不重试」口径直接冲突。
        - 当天是否完成是另一件事，由 `completion_state()`（层 2）裁决，不能
          拿来当"脚本有没有交作业"的判据（异环活跃度没刷新时会误判 failed）。

        档案没有 daily_parser 的游戏（模块模式/暂无外部脚本）不走这条门控，
        调用方按 `getattr(profile, "daily_parser", "")` 自行跳过。
        """
        if profile is None or not getattr(profile, "daily_parser", ""):
            return None
        try:
            data = profile.latest_daily_log()
        except Exception as exc:
            self.logger.warning('[%s] 读取脚本日常报告失败，按无本次报告处理: %s', app_name, exc)
            return None
        if not data:
            return None
        report_time = str(data.get("report_time") or "").strip()
        if not report_time:
            # 解析器没给时间就是无法确认新鲜度（fail-closed）：空串、只有
            # 时分秒（老格式）都在这里被挡下，不再靠异常穿透到上层。
            # debug 级：宽限轮询里会重复命中，最终由出口那条 ERROR 说明结论。
            self.logger.debug('[%s] 脚本报告缺少时间戳，无法确认是本次产出', app_name)
            return None
        try:
            report_dt = datetime.fromisoformat(report_time)
        except (TypeError, ValueError):
            self.logger.warning(
                '[%s] 脚本报告时间戳无法解析（%s），按无本次报告处理', app_name, report_time
            )
            return None
        if report_dt.timestamp() < float(started_at) - 2.0:
            # 2s 容差：报告写盘与监控起点的时钟毛刺，不能把刚写的报告判成旧的。
            # 用 debug：进程消失后的宽限轮询里会反复命中"只有昨天的报告"。
            self.logger.debug(
                '[%s] 脚本报告（%s）早于本次任务，不当作本次收工凭据', app_name, report_time
            )
            return None
        return data

    def _script_daily_completed_since(self, app_name: str, started_at: float) -> bool:
        """本次启动后新增的脚本日志是否确认日常完成（短时长豁免用）。

        短时长本身不能证明成功；必须同时满足「档案解析器判定完成」和
        「报告时间不早于本次任务」，避免把当天早先的成功报告借给本次失败运行。
        这里**仍要**看 `is_all_success`：短时长豁免的含义是"脚本自己说全跑完了"，
        与游戏退出时"脚本有没有交作业"是两件事（后者见 `_game_exit_report_fresh`）。
        """
        try:
            from ..games import get_profile

            data = self._game_exit_report_fresh(app_name, get_profile(app_name), started_at)
            return bool(data and data.get("is_all_success"))
        except Exception as exc:
            self.logger.warning('[%s] 脚本日志复核失败，按原时长判定: %s', app_name, exc)
            return False

    def _resolve_script_choice(self, app_name: str, config: dict, script_choice: Optional[str]) -> Optional[str]:
        if script_choice:
            return script_choice
        if "launcher_options" not in config:
            return None
        saved_choice = get_saved_script_choice(app_name)
        if saved_choice and any(opt.get("name") == saved_choice for opt in config.get("launcher_options", [])):
            return saved_choice
        return None

    def _find_visible_window_by_process_names(self, process_names: List[str]) -> Optional[int]:
        names = {(name or "").strip().lower() for name in process_names if str(name).strip()}
        if not names:
            return None

        candidates = []
        for area, hwnd, pid in self._visible_window_candidates():
            try:
                proc_name = psutil.Process(pid).name().lower()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            if proc_name in names:
                candidates.append((area, hwnd))
        if not candidates:
            return None

        candidates.sort(reverse=True)
        return candidates[0][1]

    def _game_related_pids(self, proc_name: str) -> List[int]:
        """游戏进程及其子进程 PID（UE 游戏窗口可能由子进程持有，只匹配主进程名会漏）。"""
        wanted = str(proc_name or "").strip().lower()
        if not wanted:
            return []
        pids: List[int] = []
        for proc in psutil.process_iter(["name"]):
            if (proc.info.get("name") or "").strip().lower() != wanted:
                continue
            pids.append(proc.pid)
            try:
                pids.extend(child.pid for child in proc.children(recursive=True))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return pids

    def _find_visible_windows_for_pids(self, pids: List[int]) -> List[Tuple[int, int]]:
        """返回这些 PID 的可见顶层窗口 [(area, hwnd)]，面积从大到小。"""
        wanted = set(pids)
        if not wanted:
            return []
        return [(area, hwnd) for area, hwnd, pid in self._visible_window_candidates() if pid in wanted]

    def _wait_game_window_ready(self, config: dict, game_display: str,
                                timeout: int = 300, min_area: int = 307200) -> Optional[bool]:
        """拉脚本前等游戏窗口就绪（防脚本误判游戏没起而重复启动客户端）。

        返回值（三态）：
          True  = 可以拉脚本（窗口已稳定；或窗口已出现但仍在加载抖动）
          False = 用户停止
          None  = 超时且从未出现游戏窗口 / 进程已退出 → 不拉脚本

        2026-11-02 17:54 事故：鸣潮 17:54:02 进程已起，120s 后仍判「窗口未就绪」
        并把正在加载的游戏直接杀掉。旧判据只认主进程名下的可见窗口、且要求尺寸
        连续 2 轮完全不变——加载中切分辨率就会一直抖。现在：
          - 默认等 300s；只要看到过游戏窗口就放行（加载抖动不再算失败）；
          - 窗口按进程树匹配（UE 游戏窗口可能由子进程持有）；
          - 每 15s 打一条诊断（进程数/窗口数/最大面积），超时时能直接定位；
          - 超时不杀游戏进程（用户可能正看着加载），只拒绝拉脚本。
        """
        proc_name = self._configured_game_process_name(config)
        if not proc_name:
            return True
        timeout = max(5, int(timeout))
        self.logger.info('[%s] 等游戏窗口就绪再拉脚本（防重复启动客户端，超时%ss）', game_display, timeout)
        deadline = time.time() + timeout
        last_key = None
        stable = 0
        window_seen = False
        last_report = 0.0
        last_state = ""
        while time.time() < deadline:
            if self._task_abort_requested():
                return False
            # 长等待循环必须每轮打心跳（06-robustness 口径）：等预算
            # game_window_wait_sec 默认 300s，叠加 prelaunch 可超看门狗阈值
            self._watchdog_beat()
            pids = self._game_related_pids(proc_name)
            windows = self._find_visible_windows_for_pids(pids)
            key = None
            biggest = None
            if windows:
                area, hwnd = max(windows)
                biggest = (hwnd, area)
                if not window_seen:
                    self.logger.info(
                        '[%s] 游戏窗口已出现（%spx² @ hwnd=%s），等尺寸稳定', game_display, area, hwnd
                    )
                # 任意可见窗口都算「游戏已经在显示」：超时后据此放行拉脚本，
                # 不再把加载中的游戏判死。
                window_seen = True
                if area >= max(1, int(min_area)):
                    try:
                        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                        key = (hwnd, left, top, right, bottom)
                    except Exception:
                        key = None
            if key is not None:
                if key == last_key:
                    stable += 1
                    if stable >= 2:
                        self.logger.info('[%s] 游戏窗口已稳定，可以拉脚本了', game_display)
                        return True
                else:
                    stable = 0
                last_key = key
            else:
                stable = 0
                last_key = None
            now = time.time()
            if now - last_report >= 15:
                last_report = now
                if biggest:
                    state = f"窗口 {biggest[1]}px² 未达阈值 {int(min_area)}px²"
                elif pids:
                    state = f"进程 {len(pids)} 个但无可见窗口"
                else:
                    state = "游戏进程尚未出现"
                if state != last_state:
                    self.logger.info(
                        '[%s] 等待窗口就绪: %s（剩余 %ss）', game_display, state, int(deadline - now)
                    )
                    last_state = state
            time.sleep(1.0)
        pids = self._game_related_pids(proc_name)
        if not pids:
            self.logger.error(
                '[%s] 游戏进程 %s 已退出且窗口始终未就绪，提前止损（不再拉脚本空跑）', game_display, proc_name
            )
            return None
        if window_seen:
            self.logger.warning(
                '[%s] 游戏窗口已出现但 %ss 内尺寸仍在变化（可能在加载），继续拉脚本（脚本会自己等加载完成）', game_display, timeout
            )
            return True
        self.logger.error(
            '[%s] 游戏进程在但 %ss 内从未出现可见窗口，提前止损（不拉脚本空跑；游戏进程保留，不主动结束）', game_display, timeout
        )
        return None

    def _find_best_visible_window(self, ignored_names: Optional[set] = None) -> Optional[int]:
        ignored_names = {str(name).strip().lower() for name in (ignored_names or set()) if str(name).strip()}
        for _, hwnd, pid in self._visible_window_candidates():
            snapshot = ProcessSupervisor.snapshot_pid(pid)
            if snapshot is None:
                continue
            if snapshot.name.lower() in ignored_names:
                continue
            return hwnd
        return None

    def _click_game_window_after_launch(
        self,
        config: dict,
        game_display: str,
        *,
        preferred_snapshot: Optional[ProcessSnapshot] = None,
        click_reason: str = "脚本启动后尝试点回游戏窗口，避免脚本遮挡",
    ):
        if not config.get("post_launch_click_game"):
            return

        raw_process_names = config.get("post_launch_click_process_names") or [config.get("game", {}).get("process_name", "")]
        process_names = [
            str(name).strip()
            for name in raw_process_names
            if str(name).strip() and not self._is_wrapper_process_name(str(name).strip())
        ]
        timeout = max(1.0, float(config.get("post_launch_click_timeout", 8)))
        end_time = time.time() + timeout
        hwnd = None
        ignored_names = {
            str(config.get("script_process_name", "") or "").strip().lower(),
            os.path.basename(str(config.get("launcher", "") or "")).strip().lower(),
            *WRAPPER_PROCESS_NAMES,
        }

        self.logger.info('[%s] %s', game_display, click_reason)
        while time.time() < end_time:
            if preferred_snapshot is not None and not self._is_wrapper_snapshot(preferred_snapshot):
                hwnd = self._find_visible_window_by_pid(preferred_snapshot.pid)
            if not hwnd and process_names:
                hwnd = self._find_visible_window_by_process_names(process_names)
            if not hwnd:
                hwnd = self._find_best_visible_window(ignored_names)
            if hwnd:
                break
            time.sleep(0.4)

        if not hwnd:
            self.logger.warning('[%s] 未找到可点击的游戏窗口，跳过防遮挡点击', game_display)
            return

        try:
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            click_x = left + max(1, (right - left) // 2)
            click_y = top + max(1, (bottom - top) // 2)
            original_pos = None

            try:
                original_pos = pyautogui.position()
            except Exception:
                original_pos = None

            activated = self._activate_window(hwnd)
            time.sleep(0.35)
            _pyautogui_click_guarded(click_x, click_y)

            if original_pos is not None:
                pyautogui.moveTo(original_pos.x, original_pos.y, duration=0)

            if not activated and preferred_snapshot is not None:
                self.logger.warning('[%s] 置前游戏窗口未确认成功，但已尝试直接点击窗口中心', game_display)
            self.logger.info('[%s] 已点击游戏窗口中心，防止脚本界面遮挡', game_display)
        except Exception as e:
            self.logger.warning('[%s] 防遮挡点击失败: %s', game_display, str(e))

    def _find_script_wrapper_process(self, launcher_stem: str, start_time: float):
        """在 cmd.exe / python.exe / pythonw.exe 里找命令行含启动器名的新进程。

        cmdline 匹配用正则（cleanup_cmd_patterns 同款语义）：.bat/.cmd 的真实
        载体是 `cmd /c 路径\\xxx.bat`，xxx 必含启动器 stem，本机其他终端/
        编译任务不会有。找不到返回 None。
        """
        import re as _re
        pattern = _re.escape(launcher_stem) if launcher_stem else None
        if not pattern:
            return None
        for name in ("cmd.exe", "python.exe", "pythonw.exe"):
            for proc in ProcessSupervisor.find_processes(name, exact_name=True):
                try:
                    if proc.create_time() < start_time - 1:
                        continue
                    cmdline = " ".join(proc.cmdline() or [])
                except Exception:  # noqa: BLE001 - 权限不足/进程已退出都跳过
                    continue
                if _re.search(pattern, cmdline, _re.IGNORECASE):
                    return proc
        return None

    def _interruptible_initial_wait(self, seconds: float) -> None:
        """启动后的初始化等待：分片睡眠、每片查停止标志并打心跳。

        initial_wait 默认 20s，旧实现裸 time.sleep——用户点停止最长多等
        20s+，且整段不打心跳（2026-11-09 审计 P2）。
        """
        remaining = max(0.0, float(seconds))
        while remaining > 0:
            if self._task_abort_requested():
                self.logger.info("[启动] 初始化等待期间收到停止请求，提前结束等待")
                return
            self._watchdog_beat()
            time.sleep(min(0.5, remaining))
            remaining -= 0.5

    def _start_launcher(
        self,
        launcher: str,
        params: List[str],
        exe_dir: str,
        script_type: str = "",
        hidden: bool = False,
    ) -> bool:
        """拉起启动器本体，返回是否启动成功。

        两条通道：subprocess.Popen（.exe/.bat/.cmd/.py，走 CreateProcess）和
        ShellExecuteW（.lnk/网址）。两者都放进 _call_with_timeout 等结果——
        Win32 启动调用被系统弹窗挂住时既不抛异常也不返回，只能靠旁路线程 +
        超时收口，否则任务线程会一直钉在这一行（11-26 无限暖暖 3 小时实锤）。

        超时返回 False：调用方按本任务启动失败处理，批次继续跑后面的游戏。
        旁路线程留在后台（daemon），万一它后来真拉起了程序，只影响这一个游戏，
        不会再把整批拖住。
        """
        if isinstance(params, str):  # 配置里个别旧条目把参数写成整串
            params = [params]
        params = [str(p) for p in (params or [])]
        # 每次调用先清：拿不到 PID 的通道（ShellExecuteW）/ 失败的调用不能沿用上一次的值
        self._last_launch_pid = None
        kind, argv, creationflags = _build_launcher_command(launcher, params, hidden)
        timeout = float(LAUNCH_CALL_TIMEOUT_SEC)
        if kind == "shell":
            param_str = " ".join(f'"{p}"' if " " in p else p for p in params) if params else ""

            def call():
                return _shell_execute(str(launcher), param_str, exe_dir)
        else:

            def call():
                return subprocess.Popen(
                    argv, cwd=exe_dir, close_fds=True, creationflags=creationflags
                )

        finished, value, error = _call_with_timeout(call, timeout)
        if not finished:
            # 超时：不再等这个调用。给出可执行的排障提示（弹窗/提权框/会话被挂起）。
            self.logger.error(
                "[启动] %s 启动调用 %.0f 秒未返回（疑似系统安全警告/提权弹窗挂住），"
                "按启动失败处理并继续后续任务",
                script_type or "启动器",
                timeout,
            )
            self.logger.error("[启动] 卡住的启动器: %s", launcher)
            return False
        if error is not None:
            self.logger.error('启动进程失败: %s', error)
            return False
        if kind == "shell":
            if int(value or 0) <= 32:
                self.logger.error('ShellExecuteW 失败 (错误码: %s)', value)
                return False
            self.logger.info('程序通过 ShellExecuteW 启动成功 (工作目录: %s)', exe_dir)
            return True
        self.logger.info(
            '程序通过 CreateProcess 启动成功 (PID=%s, 工作目录: %s)', getattr(value, 'pid', '?'), exe_dir
        )
        created_pid = getattr(value, "pid", None)
        self._last_launch_pid = created_pid if isinstance(created_pid, int) and created_pid > 0 else None
        return True

    def _launch_normal(
        self,
        config: dict,
        script_type: str,
        *,
        launch_started_at: Optional[float] = None,
        game_display: str = "",
    ) -> Tuple[bool, Optional[int]]:
        if self._module_mode_active(config):
            return self._start_module_session(config, game_display, launch_started_at)
        script_pid = None
        try:
            start_time = float(launch_started_at or time.time())
            if "launcher_options" in config:
                launcher = config.get("launcher", config["launcher_options"][0]["launcher"])
                params = config.get("launcher_params", config["launcher_options"][0]["launcher_params"])
            else:
                launcher = config["launcher"]
                params = config.get("launcher_params", [])

            self.logger.debug('启动程序: %s %s (类型: %s)', launcher, params, script_type)

            # 启动前摘掉 MOTW：带 Zone.Identifier 的可执行文件经 ShellExecuteW
            # 拉起时会弹「打开文件 - 安全警告」，无人值守没人点「运行」就一直
            # 阻塞（11-16 鸣潮挂 39 分钟后返回 5 的根因）。管理员进程删 ADS
            # 无需提权；失败不阻断启动，原链路照走。
            if clear_motw_marker(launcher):
                self.logger.info('[启动] 已清除 launcher 的 MOTW 标记: %s', launcher)

            exe_dir = os.path.dirname(launcher)
            self.logger.debug('启动工作目录: %s', exe_dir)

            # 启动器一律有界拉起（见 _start_launcher）：.exe 走 CreateProcess，
            # .bat/.cmd 走 cmd /c（不再经 ShellExecuteW 的 shell 关联），
            # .lnk/网址才回退 ShellExecuteW。任何一个调用超过
            # LAUNCH_CALL_TIMEOUT_SEC 就按启动失败收口，批次继续往后跑。
            if not self._start_launcher(launcher, params or [], exe_dir, script_type):
                return False, None

            launcher_name = os.path.basename(launcher)
            launcher_stem = os.path.splitext(launcher_name)[0]
            is_script_file = launcher_name.lower().endswith((".bat", ".cmd", ".py"))
            # cleanup_by_pid_only：本轮进程只认自己刚拉起的那个 PID（CreateProcess
            # 返回值），不走下面的按名发现——通用名靠不住：launcher.exe 是子串匹配，
            # 会命中同时在跑的别的游戏启动器（蓝原 launcher.exe / WuwaLauncher.exe），
            # 把人家记成本任务的脚本 PID，收尾连坐杀整棵树。拿不到 PID（.lnk 走
            # ShellExecuteW）就不猜：宁可不杀，也不认错。
            by_pid_only = self._cleanup_by_pid_only(config)
            if by_pid_only:
                launched_pid = getattr(self, "_last_launch_pid", None)
                if launched_pid is None:
                    self.logger.warning(
                        "启动器未经 CreateProcess 拉起，拿不到 PID；cleanup_by_pid_only "
                        "不按名认领进程，收尾只处理游戏进程"
                    )
                else:
                    script_pid = launched_pid
                    snapshot = ProcessSupervisor.snapshot_pid(launched_pid)
                    if snapshot is not None:
                        self.logger.info(
                            '脚本进程启动成功（本轮拉起的 PID）: %s', ProcessSupervisor.describe_process(snapshot)
                        )
                    else:
                        self.logger.info('脚本进程启动成功 PID: %s（拉起后已退出）', script_pid)
            while not by_pid_only and time.time() - start_time < 10:
                if self._task_abort_requested():
                    # 用户停止：不再空等进程发现窗口（最多 10s+20s initial_wait），
                    # 脚本已拉起的收尾交给调用方的既有停止链路
                    self.logger.info("[启动] 等待脚本进程期间收到停止请求，提前结束启动等待")
                    break
                if is_script_file:
                    # 仅接受 launch 之后新出现、且命令行含启动器名的 cmd/python——
                    # 旧口径裸抓 cmd.exe/python.exe 只按创建时间过滤，用户此刻
                    # 恰好新开任意终端会被当脚本 PID 记下、收尾连坐杀整棵子树
                    # （2026-11-09 审计 P2）
                    proc = self._find_script_wrapper_process(launcher_stem, start_time)
                    if proc is not None:
                        script_pid = proc.pid
                        snapshot = ProcessSupervisor.snapshot_pid(script_pid)
                        if snapshot is not None:
                            self.logger.info(
                                '脚本子进程启动成功 (类型: %s): %s', script_type, ProcessSupervisor.describe_process(snapshot)
                            )
                        else:
                            self.logger.info('脚本子进程启动成功 PID: %s (类型: %s)', script_pid, script_type)
                        break
                else:
                    if proc := ProcessSupervisor.find_process(launcher_name):
                        script_pid = proc.pid
                        snapshot = ProcessSupervisor.snapshot_process(proc)
                        if snapshot is not None:
                            self.logger.info('脚本进程启动成功: %s', ProcessSupervisor.describe_process(snapshot))
                        else:
                            self.logger.info('脚本进程启动成功 PID: %s', script_pid)
                        break
                time.sleep(0.5)
            if not script_pid and not by_pid_only:
                self.logger.warning("未找到精确脚本进程 PID，将继续但终止时使用通用匹配")

            if config.get("post_launch_click_before_wait") and game_display:
                early_delay = max(0.2, float(config.get("post_launch_click_initial_delay_sec", 1.5) or 1.5))
                self.logger.info('[%s] 脚本刚启动，%.1f 秒后提前切回游戏窗口', game_display, early_delay)
                time.sleep(early_delay)
                self._click_game_window_after_launch(
                    config,
                    game_display,
                    click_reason="脚本刚启动，提前尝试点回游戏窗口",
                )

            initial_wait = config.get("initial_wait", 20)
            self.logger.debug('程序已启动，等待 %s 秒初始化', initial_wait)
            self._interruptible_initial_wait(float(initial_wait))
            return True, script_pid
        except Exception as e:
            self.logger.error('启动失败: %s', str(e), exc_info=DEBUG_MODE)
            return False, None

    @staticmethod
    def _module_mode_config(config: dict) -> dict:
        raw = config.get("module_mode")
        if isinstance(raw, dict):
            return raw
        if raw is True:
            return {"enabled": True}
        return {}

    @classmethod
    def _module_mode_active(cls, config: dict) -> bool:
        """模块模式只对已接入的 ok-script 工程生效（ok-ww / ok-hna / ok-sp）。"""
        return bool(cls._module_mode_config(config).get("enabled")) and str(
            config.get("script_name") or ""
        ) in ("ok-ww", "ok-hna", "ok-sp")

    @staticmethod
    def _module_bootstrap(module_cfg: dict) -> Tuple[str, float]:
        """模块主任务前的可选启动前置任务（如 ok-sp 一条龙前的 LauncherTask）。

        GameAuto 的 prelaunch_flow 只保证客户端进程出现，游戏可能还停在标题页/
        着色器编译/加载页；前置任务负责把游戏接管到主世界，避免主任务首帧空等。
        返回 ``(task_name, timeout_sec)``；未配置时任务名为空、超时为 0。
        """
        task = str(module_cfg.get("bootstrap_task") or "").strip()
        if not task:
            return "", 0.0
        try:
            timeout = float(module_cfg.get("bootstrap_timeout") or 0)
        except (TypeError, ValueError):
            timeout = 0.0
        return task, max(0.0, timeout)

    @staticmethod
    def _is_admin_process() -> bool:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def _cleanup_stale_module_runners(self) -> None:
        """清掉上一次异常退出残留的 ok-ww module runner（python.exe）。"""
        current_pid = None
        if self._module_session is not None:
            try:
                current_pid = self._module_session.pid
            except Exception:
                current_pid = None
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                pid = int(proc.info.get("pid") or 0)
            except Exception:
                continue
            if pid == os.getpid() or pid == current_pid:
                continue
            cmdline = " ".join(str(part) for part in (proc.info.get("cmdline") or []))
            if "okww_module" not in cmdline or "runner.py" not in cmdline:
                continue
            self.logger.warning("[模块] 清理残留 runner: PID=%s", pid)
            try:
                ProcessSupervisor.safe_kill_process(pid)
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("[模块] 清理残留 runner 失败: %s", exc)

    def _on_module_event(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        name = str(event.get("event") or "")
        display = getattr(self, "_module_display", None) or "模块"
        if name == "task_started":
            self.logger.info("[%s] 模块任务开始: %s", display, event.get("task"))
        elif name == "task_finished":
            self.logger.info(
                "[%s] 模块任务结束: %s success=%s stopped=%s duration=%ss error=%s",
                display,
                event.get("task"),
                event.get("success"),
                event.get("stopped"),
                event.get("duration"),
                str(event.get("error") or "")[:200],
            )

    def _ensure_game_running_for_module(self, config: dict, game_display: str) -> bool:
        """模块模式启动前检查游戏是否在跑。

        默认由 GameAuto 预启动游戏并等窗口就绪：ok 框架的 TaskExecutor 在
        task.run() 之前就要拿一帧，游戏没窗口且启动交互是前台型（Pynput）时
        next_frame 会永久阻塞，脚本的启动任务根本轮不到执行（11-29/11-30
        因缘精灵连续 12 分钟停滞实锤）。

        app 配置 `script_starts_game: true` 时跳过预启动，交给脚本自己拉起
        （ok-hna 的 AutoStartGameTask/LauncherTask 走官方启动器）。前提是脚本
        启动阶段的 interaction 不能有前台门禁（ok-hna 已在 config.py 启动时把
        devices.json 的交互重置为 PostMessage），否则仍会卡在取首帧。
        """
        game_name = self._configured_game_process_name(config)
        if not game_name:
            self._module_game_launch_owned = None
            return True
        if ProcessSupervisor.find_process_snapshot(game_name, exact_name=True) is not None:
            # 用户自己的实例：收尾一律不动（见 _settle_leftover_game_window）
            self._module_game_launch_owned = False
            self.logger.info("[%s] 游戏已在运行，模块任务直接接管", game_display)
            return True
        if config.get("script_starts_game"):
            # 由脚本自己拉：拉起方不是 GameAuto，归属未知 → 收尾退回最小化
            self._module_game_launch_owned = None
            self.logger.info(
                "[%s] 游戏未运行；script_starts_game=true，交由脚本的启动前置任务"
                "（ok-hna AutoStartGameTask/LauncherTask）经启动器拉起", game_display)
            return True
        launcher = str(config.get("launcher") or "").strip()
        if not launcher:
            self.logger.error(
                "[%s] 模块任务需要先启动游戏，但应用配置没有 launcher 路径", game_display)
            return False
        self.logger.info(
            "[%s] 模块模式先启动游戏: %s（runner 在任务开始前等首帧，不能交给脚本自己拉）",
            game_display, launcher)
        if clear_motw_marker(launcher):
            self.logger.info("[启动] 已清除 launcher 的 MOTW 标记: %s", launcher)
        if not self._start_launcher(
            launcher, config.get("launcher_params") or [], os.path.dirname(launcher), "游戏"
        ):
            return False
        launch_timeout = int(float(config.get("timeouts", {}).get("launch", 300) or 300))
        ready = self._wait_game_window_ready(
            config, game_display, timeout=launch_timeout)
        if ready is not True:
            self.logger.error(
                "[%s] 游戏窗口未就绪（%s），模块任务不启动，避免 runner 空等首帧卡死",
                game_display, "用户停止" if ready is False else "超时",
            )
            return False
        # 客户端是本轮由 GameAuto 拉起的 → 记下归属，收尾按「一条龙打完就关」处理
        self._module_game_launch_owned = True
        self.logger.info(
            "[%s] 游戏客户端由 GameAuto 本轮拉起，收尾按本轮归属处理（关闭而非留前台）",
            game_display)
        return True

    def _start_module_session(
        self,
        config: dict,
        game_display: str,
        launch_started_at: Optional[float] = None,
    ) -> Tuple[bool, Optional[int]]:
        """启动常驻 headless ok-script runner，并异步执行模块任务。

        ok-ww 跑 DailyTask，ok-hna 跑 DailyActivityTask（含启动/日常/福利）；
        只有 app_config 的 module_mode.enabled=true 时才会走到这里。runner
        独立进程运行，game_auto 继续负责看门狗、停止键和进程收尾。
        """
        from .okww_module_session import OkwwModuleSession

        self._cleanup_stale_module_runners()
        module_cfg = self._module_mode_config(config)
        task_name = str(module_cfg.get("task") or "DailyTask")
        script_label = str(config.get("script_name") or "module")
        self._module_display = f"{game_display}({script_label})"
        if bool(module_cfg.get("require_admin")) and not self._is_admin_process():
            self.logger.error(
                "[%s] 需要管理员权限（游戏以管理员运行，ok-hna 的 Pynput 输入需要同级完整性）；"
                "请用管理员启动 GameAuto 后再跑",
                self._module_display,
            )
            return False, None
        timeout = float(
            module_cfg.get("timeout")
            or config.get("timeouts", {}).get("monitor", 1800)
            or 1800
        )
        close_game = bool(module_cfg.get("close_game", True))
        bootstrap_task, bootstrap_timeout = self._module_bootstrap(module_cfg)

        self._module_game_launch_owned = None
        if not self._ensure_game_running_for_module(config, game_display):
            return False, None

        session = None
        try:
            session = OkwwModuleSession.from_app_config(
                config, event_callback=self._on_module_event
            )
            session.start(stop_check=self._task_abort_requested)
        except Exception as exc:  # noqa: BLE001
            self.logger.error(
                "[%s] 模块 runner 启动失败: %s", self._module_display, exc, exc_info=True
            )
            if session is not None:
                try:
                    self.logger.error("[%s] runner 日志尾部:\n%s", self._module_display, session.log_tail(30))
                except Exception as exc:  # noqa: BLE001 - 取证失败不能覆盖真正的启动错误
                    # 读日志尾部只是附加证据，失败（文件被删/编码坏）不该让上面那条
                    # "启动失败" 变成另一条无关异常。
                    self.logger.debug("[%s] runner 日志尾部读取失败: %s", self._module_display, exc)
                try:
                    session.stop()
                except Exception as exc:  # noqa: BLE001 - 启动失败后的清理兜底
                    self.logger.debug("[%s] 启动失败后停止 runner 会话失败: %s", self._module_display, exc)
            return False, None

        self._module_session = session
        self._module_task_result = None
        self.logger.info(
            "[%s] 模块 runner 已启动 (PID=%s, task=%s, timeout=%ss, close_game=%s, bootstrap=%s)",
            self._module_display,
            session.pid,
            task_name,
            timeout,
            close_game,
            f"{bootstrap_task}({int(bootstrap_timeout)}s)" if bootstrap_task else "无",
        )

        # 和旧链路一样，先切回游戏窗口，再给 runner 一点初始化时间。
        self._click_game_window_after_launch(
            config,
            game_display,
            click_reason="模块 runner 启动后切回游戏窗口",
        )
        initial_wait = max(0.0, float(config.get("initial_wait", 5) or 0))
        if initial_wait:
            deadline = time.time() + initial_wait
            while time.time() < deadline:
                if self._task_abort_requested():
                    self.logger.info("[%s] 模块 runner 初始化等待中收到停止请求", game_display)
                    try:
                        session.stop()
                    except Exception as exc:  # noqa: BLE001 - 收到停止请求后的清理兜底
                        self.logger.debug("[%s] 初始化等待中停止 runner 会话失败: %s", game_display, exc)
                    self._module_session = None
                    return False, None
                time.sleep(min(0.5, max(0.0, deadline - time.time())))

        thread = threading.Thread(
            target=self._run_module_task,
            args=(
                session,
                game_display,
                task_name,
                timeout,
                close_game,
                bootstrap_task,
                bootstrap_timeout,
            ),
            name="okww-module-task",
            daemon=True,
        )
        self._module_task_thread = thread
        thread.start()
        return True, session.pid

    def _run_module_task(
        self,
        session,
        game_display: str,
        task_name: str,
        timeout: float,
        close_game: bool,
        bootstrap_task: str = "",
        bootstrap_timeout: float = 0.0,
    ) -> None:
        from .okww_module_session import ModuleTaskResult

        started = time.time()
        result = None
        if bootstrap_task:
            bootstrap_started = time.time()
            bootstrap_budget = bootstrap_timeout or timeout
            self.logger.info(
                "[%s] 模块启动前置任务开始: %s（最多 %ss）",
                game_display,
                bootstrap_task,
                int(bootstrap_budget),
            )
            try:
                bootstrap = session.run_task(
                    bootstrap_task, timeout=bootstrap_budget, close_game=False
                )
            except Exception as exc:  # noqa: BLE001
                # 启动前置异常与主任务同口径：先留失败取证，再按失败收口。
                from .evidence_guard import record_exception

                record_exception(
                    self.logger, game_display, f"模块启动前置任务 {bootstrap_task}", exc
                )
                self.logger.error(
                    "[%s] 模块启动前置任务异常: %s", game_display, exc, exc_info=True
                )
                result = ModuleTaskResult(
                    task=task_name,
                    success=False,
                    error=(
                        f"启动前置任务 {bootstrap_task} 异常: "
                        f"{type(exc).__name__}: {exc}"
                    ),
                    duration=time.time() - started,
                )
            else:
                if not getattr(bootstrap, "success", False):
                    result = ModuleTaskResult(
                        task=task_name,
                        success=False,
                        stopped=bool(getattr(bootstrap, "stopped", False)),
                        error=(
                            f"启动前置任务 {bootstrap_task} 失败: "
                            f"{getattr(bootstrap, 'error', '') or '未知原因'}"
                        ),
                        duration=time.time() - started,
                    )
                else:
                    self.logger.info(
                        "[%s] 模块启动前置任务完成: %s (%.1fs)，开始主任务 %s",
                        game_display,
                        bootstrap_task,
                        time.time() - bootstrap_started,
                        task_name,
                    )
        if result is None:
            try:
                result = session.run_task(task_name, timeout=timeout, close_game=close_game)
            except Exception as exc:  # noqa: BLE001
                # 2026-12-13 通用取证口径：模块任务异常也要先留证，不能只落一行日志。
                from .evidence_guard import record_exception

                record_exception(self.logger, game_display, f"模块任务 {task_name}", exc)
                result = ModuleTaskResult(
                    task=task_name,
                    success=False,
                    error=f"{type(exc).__name__}: {exc}",
                    duration=time.time() - started,
                )
                self.logger.error("[%s] 模块任务异常: %s", game_display, exc, exc_info=True)
        self._module_task_result = result
        if result.success:
            metrics = result.persona if isinstance(result.persona, dict) else {}
            extra = ""
            if metrics.get("jittered"):
                extra = (
                    f", 拟人抖动 {metrics.get('jittered', 0)} 次"
                    f"（峰值相位 {metrics.get('peak_debt_ms', 0)}ms）"
                )
            self.logger.info(
                "[%s] 模块任务成功: %s (%.1fs%s)",
                game_display,
                result.task,
                result.duration,
                extra,
            )
        else:
            self.logger.warning(
                "[%s] 模块任务失败: %s (%.1fs) %s",
                game_display,
                result.task,
                result.duration,
                result.error[:300],
            )

    def _wait_module_thread(self, timeout: float = 30.0) -> None:
        thread = self._module_task_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(timeout)))

    def _stop_module_session(self) -> None:
        session = self._module_session
        self._module_session = None
        if session is None:
            return
        try:
            session.stop()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("[模块] 停止模块 runner 失败: %s", exc)

    def shutdown_module_runtime(self) -> None:
        """退出时显式回收 ok-ww 常驻 module runner（2026-11-16 退出漏杀实锤）。

        runner 设计为常驻等待重连，控制端（GUI）退出后它不会自杀——退出钩子
        只置 stop_current_task 的话，空闲 runner 会变成无窗口的后台 python
        一直挂着（内存百 MB 级），被中断会话的启动器也可能一起残留。
        这里显式：①停当前会话（shutdown 请求 + 进程树回收）；②扫杀历史
        异常退出留下的孤儿 runner。quit 路径，任何异常都只记日志不抛。
        """
        try:
            self._stop_module_session()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("[模块] 退出回收 module 会话异常: %s", exc)
        try:
            self._cleanup_stale_module_runners()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("[模块] 退出清理残留 runner 异常: %s", exc)

    def _monitor_module_task(
        self,
        app_name: str,
        config: dict,
        script_pid: Optional[int],
        *,
        launch_started_at: Optional[float] = None,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> Tuple[bool, int, str]:
        """等待模块任务结束；失败/超时/用户停止都做完整收尾。"""
        runtime_processes = runtime_processes if runtime_processes is not None else {}
        game_display = get_app_display_name(app_name)
        module_cfg = self._module_mode_config(config)
        timeout = float(
            module_cfg.get("timeout")
            or config.get("timeouts", {}).get("monitor", 1800)
            or 1800
        )
        close_game = bool(module_cfg.get("close_game", True))
        bootstrap_task, bootstrap_timeout = self._module_bootstrap(module_cfg)
        if bootstrap_task:
            # 模块等待总预算 = 启动前置 + 主任务；否则前置还没跑完就被判超时强杀。
            timeout += bootstrap_timeout
        start = time.time()

        game_name = self._configured_game_process_name(config)
        if game_name:
            snapshot = ProcessSupervisor.find_process_snapshot(game_name, exact_name=True)
            if snapshot is not None:
                runtime_processes["game"] = snapshot
                # 归属：True=本轮 GameAuto 拉起 / False=用户自己开着的 / None=未知。
                # 收尾 _settle_leftover_game_window 据此决定关闭还是不动。
                runtime_processes["game_owned"] = getattr(
                    self, "_module_game_launch_owned", None
                )
                self._log_detected_process("游戏进程", snapshot, source="模块任务")
            elif config.get("script_starts_game"):
                self.logger.info(
                    "[%s] 游戏进程尚不存在（script_starts_game=true，由脚本启动任务拉起）: %s",
                    game_display,
                    game_name,
                )
            else:
                self.logger.error(
                    "[%s] 模块任务开始前未找到游戏进程: %s",
                    game_display,
                    game_name,
                )

        while True:
            duration = int(time.time() - start)
            if self._task_abort_requested():
                self.logger.info("[%s] 收到停止请求，结束模块任务", game_display)
                session = self._module_session
                if session is not None:
                    try:
                        session.stop_task()
                    except Exception as exc:
                        self.logger.warning("[%s] 停止模块任务失败: %s", game_display, exc)
                self._wait_module_thread(30)
                self._stop_module_session()
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=close_game,
                    runtime_processes=runtime_processes,
                )
                return False, duration, "user_stop"

            thread = self._module_task_thread
            if thread is None or not thread.is_alive():
                result = self._module_task_result
                if result is None:
                    self.logger.error("[%s] 模块任务线程结束但没有结果", game_display)
                    self._stop_module_session()
                    self._kill_related_processes(
                        config,
                        script_pid,
                        include_game=close_game,
                        runtime_processes=runtime_processes,
                    )
                    return False, duration, "module_error"

                success = bool(result.success) and not result.stopped
                end_reason = "module_done" if success else (
                    "user_stop" if result.stopped else "module_error"
                )
                self.logger.info(
                    "[%s] 模块任务收尾: success=%s reason=%s duration=%.1fs",
                    game_display,
                    success,
                    end_reason,
                    result.duration or duration,
                )
                self._stop_module_session()
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=close_game,
                    runtime_processes=runtime_processes,
                )
                return success, int(result.duration or duration), end_reason

            session = self._module_session
            if session is not None and not session.is_alive():
                self.logger.error(
                    "[%s] 模块 runner 意外退出，提前结束任务\n%s",
                    game_display,
                    session.log_tail(30),
                )
                self._stop_module_session()
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=close_game,
                    runtime_processes=runtime_processes,
                )
                return False, duration, "module_crashed"

            if duration >= timeout:
                self.logger.warning(
                    "[%s] 模块任务超时 (%ss)，强制停止", game_display, int(timeout)
                )
                if session is not None:
                    try:
                        session.stop_task()
                    except Exception as exc:  # noqa: BLE001 - 超时后仍要继续强杀收尾
                        # 停任务请求失败不影响下面 _stop_module_session 的强杀；
                        # 但要留痕，否则「超时了但任务还活着」查不出是这步没生效。
                        self.logger.debug("[%s] 超时后停止任务请求失败: %s", game_display, exc)
                self._wait_module_thread(30)
                self._stop_module_session()
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=close_game,
                    runtime_processes=runtime_processes,
                )
                return False, duration, "timeout"

            self._heartbeat.beat()
            time.sleep(1)

    def _launch_special(self, config: dict) -> Tuple[bool, Optional[int]]:
        """special 类型启动器：与 _launch_normal 共用 _start_launcher 的有界启动。

        2026-11-18 修可移植性：旧实现 `subprocess.Popen(f'cmd /c start "" "{path}"',
        shell=True)` 把路径裸插进 cmd 命令行——路径里的 `&`、`^` 等 cmd 元字符
        （Windows 目录名合法！）会被 shell 解释成命令拼接/转义，轻则启动失败、
        重则注入执行。现在走列表参数的 CreateProcess（不经 shell、无元字符
        问题，且与 11-16 的 MOTW 教训对齐：CreateProcess 不经过附件管理器），
        .lnk 等必须 shell 关联的目标才回退 ShellExecuteW。

        2026-11-26 起同一套有界等待：启动调用被系统弹窗挂住时按启动失败收口，
        不再把任务线程和整批任务一起钉死。special 启动器要保持「不起控制台」
        的旧观感，hidden=True。
        """
        launcher = config["launcher"]
        params = config.get("launcher_params", []) or []
        try:
            self.logger.debug('启动特殊程序: %s %s', launcher, params)
            if clear_motw_marker(launcher):
                self.logger.info('[启动] 已清除特殊程序的 MOTW 标记: %s', launcher)
            exe_dir = os.path.dirname(launcher)
            if not self._start_launcher(
                launcher, list(params), exe_dir, "特殊程序", hidden=True
            ):
                return False, None
        except Exception as e:
            self.logger.error('特殊程序启动失败: %s', str(e), exc_info=DEBUG_MODE)
            return False, None
        start_time = time.time()
        timeout = config['timeouts']['launch']

        while time.time() - start_time < timeout:
            if pid := WindowDetector.find_window_process(config["launcher_profile"]["window_title"]):
                self.logger.info('窗口检测成功 PID: %s', pid)
                return True, pid
            for pattern in config["launcher_profile"]["process_patterns"]:
                if proc := ProcessSupervisor.find_process(pattern["name"], pattern.get("cmdline")):
                    self.logger.info('进程匹配成功 PID: %s', proc.pid)
                    return True, proc.pid

            elapsed = int(time.time() - start_time)
            remaining = timeout - elapsed
            self.logger.debug('等待目标程序启动... (已等待: %ss, 剩余: %ss)', elapsed, remaining)
            time.sleep(CHECK_INTERVAL)

            if self._task_abort_requested():
                self.logger.info("检测到终止请求，停止启动过程")
                return False, None
        self.logger.warning('未检测到目标窗口或进程 (等待超时: %s秒)', timeout)
        return False, None

    def _start_ap_popup_guard(self, app_name: str, game_snapshot) -> None:
        """蓝色星原一键日常期间挂「上限已满」确认弹窗守卫。

        只在监控阶段挂载（游戏进程已经起来，窗口才存在）；失败只记日志——守卫是
        锦上添花，绝不能因为它把任务搞挂。停止走 `_stop_ap_popup_guard`（execute_task
        的 finally 必调），另外守卫线程在游戏进程消失后也会自己退出。
        """
        if not AP_POPUP_GUARD_ENABLED or app_name != "AzurPromilia":
            return
        if getattr(self, "_ap_popup_guard", None) is not None:
            return
        try:
            from .ap_popup_guard import ApPopupGuard

            guard = ApPopupGuard(self.logger)
            game_pid = int(getattr(game_snapshot, "pid", 0) or 0)
            if guard.start(game_pid=game_pid):
                self._ap_popup_guard = guard
        except Exception:  # noqa: BLE001 - 守卫挂载失败不影响任务本身
            self.logger.warning("[AP守卫] 挂载失败（任务继续，弹窗不再兜底）", exc_info=True)

    def _stop_ap_popup_guard(self) -> None:
        """摘掉「上限已满」守卫（幂等；没挂过就是空操作）。"""
        guard = getattr(self, "_ap_popup_guard", None)
        self._ap_popup_guard = None
        if guard is None:
            return
        try:
            guard.stop()
        except Exception:  # noqa: BLE001 - 卸载异常不影响收尾
            self.logger.warning("[AP守卫] 卸载异常（已忽略）", exc_info=True)

    def _monitor_game(
        self,
        app_name: str,
        config: dict,
        script_pid: Optional[int] = None,
        *,
        launch_started_at: Optional[float] = None,
        launch_config: Optional[dict] = None,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
        script_choice: Optional[str] = None,
    ) -> Tuple[bool, int, str]:
        runtime_processes = runtime_processes if runtime_processes is not None else {}
        # 上一条任务/上一轮重试的报告快照不能借给本次收尾判定
        self._game_exit_report_snapshot = None
        # 游戏收到关闭指令后若优雅关闭过久，超过宽限则强制结束（避免进程在后台残留）。默认开启。
        force_kill_game_on_close = bool(config.get("force_kill_game_on_close", True))
        game_close_grace = max(1, int(config.get("game_close_grace_sec", GAME_CLOSE_GRACE_SEC)))
        launch_started_at = float(launch_started_at or time.time())
        launch_config = launch_config or config
        game_display = get_app_display_name(app_name)
        focus_guard_deadline = time.time() + max(0.0, float(launch_config.get("post_launch_focus_guard_sec", 0) or 0.0))
        focus_retry_interval = max(1.0, float(launch_config.get("post_launch_focus_retry_interval_sec", 2.0) or 2.0))
        last_focus_retry = 0.0

        start_time = time.time()
        # 异环：ok-nte 日志出现更新行时不等超时，直接跳过（更新日等俩小时没意义）
        # 米游三件套：官方公告显示当前在维护窗口内时同样快速跳过；桥接层会按公告
        # 开服时间（+5 分钟）安排动态补跑，不再靠固定 11:05 猜。
        # 更新中快速跳过：异环看 ok-nte 日志更新行 + 官方维护窗口，米游系/鸣潮/
        # 暖暖只看官方公告。策略由 games 注册表的 progress_hint 提供。
        from ..games import get_profile

        progress_hint = None
        profile = get_profile(app_name)
        if profile is not None:
            try:
                progress_hint = profile.build_progress_hint(self.logger)
            except Exception:
                progress_hint = None
        game_snapshot, wait_reason = self._wait_for_game_process_snapshot(
            app_name,
            config,
            launch_config,
            launch_started_at,
            runtime_processes,
            script_choice=script_choice,
            progress_hint=progress_hint,
        )
        if game_snapshot is None:
            if self._task_abort_requested():
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
                return False, 0, "user_stop"
            if wait_reason == "updating":
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
                return False, 0, "updating"
            if wait_reason == "script_exited":
                # 脚本引擎提前退出：真因已定位（引擎没起来），别再报「启动超时」
                # 掩盖现场；直接按脚本早退收口。
                self.logger.error(
                    '[%s] 脚本引擎已提前退出（启动参数或依赖问题），未能拉起游戏进程', game_display
                )
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
                return False, 0, "script_exited"
            configured_name = str(config.get("game", {}).get("process_name", "") or "").strip()
            if configured_name:
                self.logger.error('进程未启动: %s', configured_name)
            else:
                self.logger.error("自动识别游戏进程失败")
            self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
            return False, 0, "launch_timeout"

        if launch_config.get("post_launch_click_game"):
            self._click_game_window_after_launch(
                launch_config,
                game_display,
                preferred_snapshot=game_snapshot,
                click_reason="检测到游戏进程后，再次尝试切回游戏窗口",
            )
        last_log = start_time
        monitor_timeout = config["timeouts"]["monitor"]
        game_closing_since = 0.0
        game_window_seen = False

        # 脚本报错监控：脚本（如 March7th Assistant）任务失败后可能停留在界面不再退出，
        # 若只等游戏退出会空转到监控超时。通过日志关键字提前止损。
        error_watchers = build_script_error_watchers(config, self.logger)
        for watcher in error_watchers:
            self.logger.info(
                '[脚本日志监控] 开始监控 %s 报错日志: %s (关键字: %s)', watcher.name, watcher.log_dir, '、'.join(watcher.error_keywords)
            )

        # 蓝色星原：收菜「上限已满」确认弹窗由守卫点掉（ok-ap 自己不认这个框，
        # 空等 20s 就会整轮中止）。其它游戏 no-op。
        self._start_ap_popup_guard(app_name, game_snapshot)

        while time.time() - start_time < monitor_timeout:
            if self._task_abort_requested():
                self.logger.info("检测到快捷键终止请求，结束当前任务")
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
                duration = int(time.time() - start_time)
                return False, duration, "user_stop"

            for watcher in error_watchers:
                error_line = watcher.poll_new_errors()
                if error_line:
                    self.logger.error(
                        '[%s] [%s] 检测到脚本报错，提前结束任务: %s', game_display, watcher.name, error_line[:160]
                    )
                    self._capture_monitor_evidence(
                        app_name, game_display, "script_error", start_time,
                        detail=error_line[:160],
                    )
                    self._kill_related_processes(
                        config,
                        script_pid=script_pid,
                        include_game=True,
                        include_script=True,
                        runtime_processes=runtime_processes,
                    )
                    duration = int(time.time() - start_time)
                    return False, duration, "script_error"

            # BetterGI 卡主界面停滞检测（2026-12-03 #629：等待主界面后 89 分钟
            # 零日志空转到监控超时）。monitor 由 task_batch_runner 挂载（仅原神），
            # 特征行置位 + 日志停滞超阈值即提前强杀（先游戏后脚本的既有顺序），
            # 失败判进统一重试。getattr 防御：测试桩 __new__ 绕过构造。
            bettergi_monitor = getattr(self, "active_bettergi_monitor", None)
            if bettergi_monitor is not None:
                stall_reason = bettergi_monitor.poll_stall()
                if stall_reason:
                    self.logger.error(
                        '[%s] BetterGI 等待主界面停滞，提前结束任务: %s', game_display, stall_reason
                    )
                    self._capture_monitor_evidence(
                        app_name, game_display, "bettergi_stall", start_time,
                        detail=stall_reason,
                    )
                    self._kill_related_processes(
                        config,
                        script_pid=script_pid,
                        include_game=True,
                        include_script=True,
                        runtime_processes=runtime_processes,
                    )
                    duration = int(time.time() - start_time)
                    return False, duration, "bettergi_stall"

            # 原神重跑缩短（2026-12-18 用户口径）：当天已经跑过一遍（首轮失败后的
            # 重试 / 手动再跑），这次只为把委托奖励和探索派遣领掉——狗粮每天只能
            # 捡一次，第二遍跟着捡纯属白等。两项都有结论就立刻收工，成败交给事后
            # _apply_bettergi_verdict（两项都拿到 → 判成功；有跳过项 → 如实失败）。
            # 只打日志、不落失败取证：这是"按计划提前结束"，不是事故现场。
            if bettergi_monitor is not None:
                retry_done_reason = bettergi_monitor.poll_retry_claims_done()
                if retry_done_reason:
                    self.logger.info('[%s] %s', game_display, retry_done_reason)
                    self._kill_related_processes(
                        config,
                        script_pid=script_pid,
                        include_game=True,
                        include_script=True,
                        runtime_processes=runtime_processes,
                    )
                    duration = int(time.time() - start_time)
                    return True, duration, "genshin_retry_claims_done"

            current_game = runtime_processes.get("game")
            if current_game and not self._is_pid_running(current_game.pid):
                replacement = ProcessSupervisor.find_process_snapshot(current_game.name, exact_name=True)
                if replacement is not None and replacement.pid != current_game.pid:
                    runtime_processes["game"] = replacement
                    self._log_detected_process("游戏进程", replacement, source="PID切换后重新识别")
                    remember_process_snapshot(app_name, "game", replacement, script_choice=script_choice, logger=self.logger)
                    current_game = replacement

            # 游戏关闭宽限优化：仅当游戏曾可见、当前整个进程族已无可见窗口但进程仍存活时，
            # 才认为收到关闭指令后正在优雅关闭（存盘/清理）。超过宽限仍不退出则强制结束游戏与脚本进程树，
            # 避免进程在后台残留很久。启动期尚未出窗口（game_window_seen=False）不触发，防止误杀正在启动的游戏。
            duration = int(time.time() - start_time)
            if current_game and self._is_pid_running(current_game.pid):
                has_window = self._game_family_has_visible_window(current_game.pid)
                if has_window:
                    if game_closing_since != 0.0:
                        self.logger.info('[%s] 游戏窗口再次出现，取消关闭宽限', game_display)
                    game_closing_since = 0.0
                    game_window_seen = True
                elif game_window_seen and force_kill_game_on_close:
                    if game_closing_since == 0.0:
                        game_closing_since = time.time()
                        self.logger.info(
                            '[%s] 检测到游戏窗口已关闭，进入关闭宽限期 (%ss)，超时将强制结束进程', game_display, game_close_grace
                        )
                    elif time.time() - game_closing_since >= game_close_grace:
                        self.logger.warning(
                            '[%s] 游戏收到关闭指令后超过 %ss 仍未退出，强制结束游戏与脚本进程树', game_display, game_close_grace
                        )
                        self._kill_related_processes(
                            config,
                            script_pid=script_pid,
                            include_game=True,
                            include_script=True,
                            runtime_processes=runtime_processes,
                        )
                        return duration >= MIN_RUN_TIME, duration, "game_closing_forced"

            if current_game and launch_config.get("post_launch_click_game") and time.time() < focus_guard_deadline:
                foreground_pid = self._foreground_window_pid()
                if foreground_pid != current_game.pid and time.time() - last_focus_retry >= focus_retry_interval:
                    self._click_game_window_after_launch(
                        launch_config,
                        game_display,
                        preferred_snapshot=current_game,
                        click_reason="脚本启动后的焦点守护，尝试再次切回游戏窗口",
                    )
                    last_focus_retry = time.time()

            if not current_game or not self._is_pid_running(current_game.pid):
                duration = int(time.time() - start_time)
                # 层 1（2026-12-17 分层定案）：进程消失只校验「本次报告是否存在且
                # 时间新鲜」，不判 is_all_success。人肉关游戏/卡更新弹窗时脚本还没
                # 写本次报告，这一条足以挡住假成功；而边角任务天天失败（异环影院
                # 约会/异象家具、暖暖美鸭梨挖掘），拿"全部任务成功"当门控会把每次
                # 正常收工都判成失败并白烧一轮重试（当天 6 条全被打红）。
                gate_applies = profile is not None and bool(getattr(profile, "daily_parser", ""))
                report = (
                    self._game_exit_report_fresh(app_name, profile, start_time)
                    if gate_applies else None
                )
                if gate_applies and report is None:
                    # 脚本常先关游戏再写汇总：宽限内继续等报告落盘，20s 仍没有
                    # 才认定这次没交作业（人肉关游戏/卡更新弹窗就是这种形态）。
                    deadline = time.time() + GAME_EXIT_REPORT_GRACE_SEC
                    while (
                        report is None
                        and time.time() < deadline
                        and not self._task_abort_requested()
                    ):
                        self._watchdog_beat()
                        time.sleep(2.0)
                        report = self._game_exit_report_fresh(app_name, profile, start_time)
                if gate_applies and report is None:
                    self.logger.error(
                        '[%s] 游戏进程已退出，但脚本本次没有产出报告，按未完成收口', game_display
                    )
                    self._capture_monitor_evidence(
                        app_name, game_display, "game_exited_unconfirmed", start_time,
                        detail="游戏进程消失但无本次报告",
                    )
                    self._kill_related_processes(
                        config,
                        script_pid,
                        include_game=False,
                        runtime_processes=runtime_processes,
                    )
                    return False, duration, "game_exited_unconfirmed"
                # 已解析的报告交给 _settle_task_result 复用（层 2/3 的明细与文案），
                # 不再为同一份日志读第二遍。
                self._game_exit_report_snapshot = report
                self.logger.info('游戏进程正常退出 (运行时间: %s分%s秒)', duration//60, duration%60)
                self._kill_related_processes(
                    config,
                    script_pid,
                    include_game=False,
                    runtime_processes=runtime_processes,
                )
                return True, duration, "game_exited"

            if time.time() - last_log > 300:
                elapsed = int((time.time() - start_time) / 60)
                self.logger.info('游戏运行中 (已运行: %s分钟)', elapsed)
                last_log = time.time()

            # 任务线程心跳：本循环每轮上报，看门狗据此判断任务线程是否卡死
            self._heartbeat.beat()

            time.sleep(CHECK_INTERVAL)
        duration = int(time.time() - start_time)
        self.logger.warning('游戏监控超时 (运行: %s分%s秒)', duration//60, duration%60)
        self._capture_monitor_evidence(app_name, game_display, "timeout", start_time)
        self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
        return False, duration, "timeout"

    def _capture_monitor_evidence(
        self,
        app_name: str,
        game_display: str,
        end_reason: str,
        start_time: float,
        detail: str = "",
    ) -> None:
        """监控强杀出口在杀进程**之前**抓一张全屏取证截图（永不抛异常）。

        2026-12-03 #629：BetterGI 卡等待主界面 89 分钟被超时杀，事后 #629 取证
        「截图=无」（_run_single_task 的失败取证 save_image=False，且调用时机在
        任务结束、游戏进程已死），画面永久丢失，无法定位卡在哪个界面。截图
        必须放在 _kill_related_processes 之前——这是唯一还能看到游戏画面的时机。

        hwnd=None → capture_failure_image 走全屏截图：监控场景游戏基本在前台，
        全屏一定看得到画面；按窗口 rect 抓反而有「窗口取不到区域 → 跳过截图」
        的洞（游戏窗口不可见时取证就没了）。即使拍到桌面（游戏被切后台）本身
        也是诊断信息。save_image=True 显式覆盖 _run_single_task 那次的 False。
        """
        try:
            from .flow_diagnostics import record_failure

            record_failure(
                self.logger,
                flow_key=app_name,
                step=str(end_reason),
                error=(
                    f"{game_display} 监控提前终止({end_reason})"
                    + (f": {detail}" if detail else "")
                ),
                game_key=resolve_game_key(app_name),
                save_image=True,
                extra={
                    "kind": "monitor_evidence",
                    "end_reason": str(end_reason),
                    "duration_sec": int(time.time() - start_time),
                },
            )
        except Exception as exc:
            # 取证自身失败不能影响强杀主流程（logger 自身抛错也由 safe_debug 兜住）
            safe_debug(self.logger, '[%s] 监控取证截图异常（已忽略）: %s', game_display, exc)

    def _record_launch_failure_evidence(self, app_name: str, message: str) -> None:
        """启动后接管失败时趁窗口还在取证（OCR 全量 + 截图）。永不抛异常。

        2026-12-13 逆水寒登录接管两轮失败各白等 480s，事后 flow_failures 里
        image_path / ocr_texts / hwnd 全空（批次层 _persist_task_outcome 走
        save_image=False、且调用时机在进程已被杀之后），只能靠日志里 5 条 OCR
        摘要猜页面。取证必须放在 _kill_related_processes 之前——这是唯一还能看到
        失败界面的时机。

        2026-12-14：游戏窗口中途关闭（#805/#806）时旧逻辑 hwnd=0 直接
        save_image=False，一条记录仍无图。现在优先回退到还在的启动器/更新弹窗，
        二者都没有时抓一张全屏（桌面/崩溃框/启动器就是「为什么关窗」的现场）；
        只有非管理员/UAC 这类根本起不来的失败才跳过截图，避免存无关桌面。

        会额外落一条 kind=launch_hook 的失败记录；批次层的 script_task 行照旧
        保留（两行同属一次失败，前者带图/全量 OCR，后者带脚本层原因，且会
        经 latest_failure_evidence 复用这张图）。
        """
        if not app_name:
            return
        try:
            from . import nshm_launcher
            from .flow_diagnostics import record_failure

            game_hwnd = int(nshm_launcher.find_game_window() or 0)
            hwnd = game_hwnd
            if not hwnd:
                hwnd = int(nshm_launcher.find_shell_window() or 0) or int(
                    nshm_launcher.find_update_window() or 0
                )
            items = nshm_launcher.scan_window(self.logger, hwnd) if hwnd else []
            page = nshm_launcher.detect_stage(items) if items else "unknown"
            non_admin = "管理员" in message or "UAC" in message
            record_failure(
                self.logger,
                flow_key=app_name,
                step="登录接管",
                error=message,
                hwnd=hwnd or None,
                game_key=resolve_game_key(app_name),
                ocr_sample=[
                    str(item.get("text") or "").strip()
                    for item in items
                    if str(item.get("text") or "").strip()
                ],
                save_image=bool(hwnd) or not non_admin,
                extra={
                    "kind": "launch_hook",
                    "page": page,
                    "game_window_alive": bool(game_hwnd),
                },
            )
        except Exception as exc:
            # 取证旁路自身失败时再写日志可能递归，由 safe_debug 静默兜底
            safe_debug(self.logger, '[启动接管取证] 异常（已忽略）: %s', exc)

    def _ensure_ingame_failure_evidence(
        self,
        app_name: str,
        hwnd: Optional[int],
        step: str,
        message: str,
        since_ts: float,
    ) -> None:
        """游戏内一条龙失败且同轮没有任何带图取证时，趁窗口还在补一张兜底。

        流程模块通常自己落过带图取证（NSHM_DAILY / NSHM_BATTLE_PASS 等），
        这里先查同轮记录，已有就跳过，避免重复行；只有漏取的失败分支
        （子流程异常、早期 return、hwnd=0 等）才用当前窗口/全屏补拍一张。
        必须在 _kill_related_processes 之前调用。永不抛异常。
        """
        if not app_name:
            return
        try:
            from .flow_diagnostics import latest_failure_evidence, record_failure

            game_key = resolve_game_key(app_name)
            existing = latest_failure_evidence(
                self.logger,
                game_key=game_key,
                flow_key=app_name,
                since_ts=max(0.0, float(since_ts or 0.0) - 1.0),
            )
            if existing:
                return
            record_failure(
                self.logger,
                flow_key=app_name,
                step=str(step or "游戏内流程失败"),
                error=str(message or ""),
                hwnd=int(hwnd or 0) or None,
                game_key=game_key,
                save_image=True,
                extra={"kind": "ingame_flow_fallback"},
            )
        except Exception as exc:
            # 取证旁路自身失败时再写日志可能递归，由 safe_debug 静默兜底
            safe_debug(self.logger, '[游戏内失败取证兜底] 异常（已忽略）: %s', exc)

    def _record_flow_exception_evidence(self, app_name: str, step: str, exc: Exception) -> None:
        """启动后流程异常时趁窗口还在取证（全屏截图 + OCR），永不抛异常。

        2026-12-13 逆水寒日课看板在 run_daily_board 里抛
        too many values to unpack，这里的老 except 只把异常转成文字，
        取证一条没落（#802/#804 image_path 全空），等战令流程跑完窗口被清理，
        失败现场再也无法回看。取证必须在窗口仍存活时进行。
        """
        if not app_name:
            return
        try:
            from .flow_diagnostics import record_failure

            record_failure(
                self.logger,
                flow_key=app_name,
                step=str(step),
                error=f"{type(exc).__name__}: {exc}",
                game_key=resolve_game_key(app_name),
                save_image=True,
                extra={"kind": "flow_exception"},
            )
        except Exception as evidence_exc:
            # 取证旁路自身失败时再写日志可能递归，由 safe_debug 静默兜底
            safe_debug(self.logger, '[流程异常取证] 失败（已忽略）: %s', evidence_exc)

    def _kill_related_processes(
        self,
        config: dict,
        script_pid: Optional[int] = None,
        *,
        include_game: bool = True,
        include_script: bool = True,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ):
        runtime_processes = runtime_processes or {}
        by_pid_only = self._cleanup_by_pid_only(config)
        game_process = self._configured_game_process_name(config)
        game_snapshot = runtime_processes.get("game")
        script_snapshot = runtime_processes.get("script")
        killed_pids = set()

        if include_game and game_snapshot is not None and game_snapshot.pid != os.getpid() and not self._is_wrapper_snapshot(game_snapshot):
            # PID-only 模式连游戏快照也要核对身份：进程退出后 PID 可能已被回收
            game_alive = (
                self._is_owned_pid_alive(game_snapshot.pid, game_snapshot)
                if by_pid_only else self._is_pid_running(game_snapshot.pid)
            )
            if game_alive:
                self.logger.info('强制终止自动识别游戏进程: %s', ProcessSupervisor.describe_process(game_snapshot))
                ProcessSupervisor.safe_kill_process(game_snapshot.pid)
                killed_pids.add(game_snapshot.pid)
        elif include_game and game_snapshot is not None and self._is_wrapper_snapshot(game_snapshot):
            self.logger.warning('检测到包装器被标记为游戏进程，跳过回收以避免误杀: %s', ProcessSupervisor.describe_process(game_snapshot))

        if include_game and game_process:
            self._kill_processes_by_name(
                game_process,
                f"强制终止游戏进程: {game_process}",
                exact_name=True,
                skip_pids=killed_pids,
            )

        if include_script and script_pid:
            current_pid = os.getpid()
            if script_pid == current_pid:
                self.logger.warning('检测到脚本PID与当前主进程相同，跳过终止以防程序退出 (PID: %s)', script_pid)
            elif by_pid_only:
                # 只杀本轮亲手拉起、且身份核对得上的那个进程（runtime_processes
                # ["launched"] 是 execute_task 在启动后立刻记下的身份快照）。
                if self._is_owned_pid_alive(script_pid, runtime_processes.get("launched")):
                    self.logger.info('强制终止本轮拉起的进程 PID: %s (PID-only)', script_pid)
                    ProcessSupervisor.safe_kill_process(script_pid)
                else:
                    self.logger.info(
                        'PID-only：本轮拉起的进程 PID %s 已退出或身份不符，不做按名补杀', script_pid
                    )
            else:
                self.logger.info('强制终止脚本进程 PID: %s', script_pid)
                ProcessSupervisor.safe_kill_process(script_pid)

        # 额外杀 launcher 主进程（彻底清理）
        if "launcher" in config and not by_pid_only:
            launcher_name = os.path.basename(config["launcher"])
            self._kill_processes_by_name(
                launcher_name,
                f"额外终止启动器主进程: {launcher_name}",
                exact_name=True,
                skip_pids={os.getpid(), *killed_pids},
            )

        for process_name in config.get("cleanup_processes", []):
            self._kill_processes_by_name(
                process_name,
                f"终止附加清理进程: {process_name}",
                exact_name=True,
                skip_pids={os.getpid(), *killed_pids},
            )

        # 按命令行补刀：包装器提前退出后，按名杀不到真正的引擎子进程
        # （如 ok-nte.exe 包装器死后残留的 pythonw 引擎），用 {name, cmdline} 精确匹配。
        # 自身进程永远跳过（skip_pids 含 os.getpid()），cmdline 必须带任务特征串，
        # 禁止只写 pythonw.exe 这种裸名。
        for pattern in config.get("cleanup_cmd_patterns", []) or []:
            if not isinstance(pattern, dict):
                continue
            name = str(pattern.get("name") or "").strip()
            cmd = str(pattern.get("cmdline") or "").strip()
            if not name or not cmd:
                continue
            self._kill_processes_by_name(
                name,
                f"终止附加清理进程(命令行匹配 {cmd}): {name}",
                exact_name=True,
                skip_pids={os.getpid(), *killed_pids},
                cmd_pattern=cmd,
            )

        # special 类型处理
        if config.get("type") == "special":
            for pattern in config.get("launcher_profile", {}).get("process_patterns", []):
                self._kill_processes_by_name(
                    pattern["name"],
                    f"强制终止启动器进程: {pattern['name']}",
                    exact_name=False,
                )
        # normal 类型处理（PID-only 模式跳过：这个脚本名同样是从 launcher 文件名
        # 或路径发现回写的 script_process_name 推出来的，不是本轮进程的身份）
        elif include_script and config.get("type") in {"normal", "script"} and not by_pid_only:
            script_name = config.get("script_process_name", os.path.basename(config.get("launcher", "")))
            if script_snapshot is not None and script_snapshot.name:
                script_name = script_snapshot.name
            self._kill_processes_by_name(
                script_name,
                f"强制终止脚本进程: {script_name}",
                exact_name=True,
                skip_pids={os.getpid(), *killed_pids},
            )

        # close_game=False 时游戏进程不进按名/按快照强杀列表，但收尾仍要处理残留窗口：
        # 2026-12-22 用户口径「一条龙打完就关」——本轮由 GameAuto 自己拉起的客户端跑完
        # 就关掉（12-22 白银之城 PID 18868 从 12:04:42 全屏占到 12:32:27，把崩铁
        # 12:17:53 的整屏取证拍成了白银之城）；用户自己的实例不动。
        if not include_game:
            self._settle_leftover_game_window(config, runtime_processes)

        # 收尾阶段扫杀游戏关闭后弹出的原生启动器/更新窗（其进程不在游戏树内，会干扰下一个脚本）。
        # 放在关闭游戏之后：客户端关掉才可能弹启动器/更新窗。
        self._sweep_post_close_launcher(config, runtime_processes)

    def _settle_leftover_game_window(
        self,
        config: dict,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> None:
        """收尾处理 close_game=False 遗留的游戏客户端。

        **2026-12-22 用户口径「一条龙打完就关」**：`close_game=False` 原本是「跑完
        停在主世界让用户接着玩」，但 GameAuto 自己经启动器拉起的客户端全屏占着前台
        会污染下一个任务的整屏取证（12-22 崩铁 12:17:53 拍到的就是白银之城，崩铁
        游戏 12:17:30 已自行退出）。所以按归属分开处理：

        * ``game_owned is True``（本轮 GameAuto 拉起）→ **关闭**（含子进程树），
          用户想玩再自己启动即可；
        * ``game_owned is False``（任务开始时游戏已在跑，用户自己的实例）→ 不动，
          既不杀进程也不动窗口；
        * 其余（归属未知，如 script_starts_game 交给脚本拉起）或关闭失败 → 退回
          最小化，只回收前台占用。
        """
        runtime_processes = runtime_processes or {}
        snapshot = runtime_processes.get("game")
        if snapshot is None or not snapshot.pid:
            return
        owned = runtime_processes.get("game_owned")
        if owned is False:
            self.logger.info(
                "任务开始时游戏已由用户启动，收尾保持不动: %s",
                ProcessSupervisor.describe_process(snapshot),
            )
            return
        if owned is True and self._close_owned_game_client(config, snapshot):
            return
        # 归属未知或关闭没成功：至少把前台让出来（不杀进程，保留「停在主世界」语义）
        self._minimize_leftover_game_window(config, runtime_processes)

    def _close_owned_game_client(
        self,
        config: dict,
        snapshot: Optional[ProcessSnapshot],
    ) -> bool:
        """关闭本轮由 GameAuto 拉起的游戏客户端（含子进程树）。成功/已退出返回 True。

        认领口径与最小化一致：PID + 进程名双重核对，能用创建时间再核一次，PID 被
        系统回收给别人时绝不动手。关闭走 ``ProcessSupervisor.safe_kill_process``
        （先温和再强杀，与 close_game=True 的既有收尾同一条路径）。
        """
        if snapshot is None or not snapshot.pid:
            return False
        game_name = self._configured_game_process_name(config)
        if not game_name:
            return False
        try:
            proc = psutil.Process(int(snapshot.pid))
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return True  # 已经自己退了，等于关掉了
        except psutil.AccessDenied:
            self.logger.warning("关闭游戏客户端被拒绝访问: PID=%s", snapshot.pid)
            return False
        try:
            if not proc.is_running():
                return True
            if (proc.name() or "").strip().lower() != game_name.strip().lower():
                self.logger.warning(
                    "PID %s 已是别的进程（%s），不按 PID 关闭游戏客户端",
                    snapshot.pid,
                    proc.name(),
                )
                return False
            if snapshot.create_time:
                try:
                    if abs(float(proc.create_time()) - float(snapshot.create_time)) > 1.0:
                        self.logger.warning(
                            "PID %s 创建时间与快照不符（PID 被回收），不关闭", snapshot.pid
                        )
                        return False
                except (psutil.Error, OSError, TypeError, ValueError):
                    pass
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return True

        self.logger.info(
            "关闭本轮拉起的游戏客户端（一条龙跑完就关，不再留在前台）: %s",
            ProcessSupervisor.describe_process(snapshot),
        )
        try:
            ProcessSupervisor.safe_kill_process(int(snapshot.pid))
        except Exception as exc:  # noqa: BLE001 - 关闭失败要退回最小化，不能中断收尾
            self.logger.warning("关闭游戏客户端异常: %s", exc)
            return False
        if self._is_pid_running(int(snapshot.pid)):
            self.logger.warning(
                "游戏客户端关闭后仍存活（PID=%s），退回最小化", snapshot.pid
            )
            return False
        return True

    def _minimize_leftover_game_window(
        self,
        config: dict,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> int:
        """把残留的游戏窗口最小化（归属未知或关闭失败时的兜底）。

        **为什么还要最小化**：``close_game=False`` 的游戏本应留在主世界，但归属确认
        不了（例如游戏是脚本自己拉起）或关闭没成功时，它若全屏占着前台，下一个任务
        的整屏取证就会拍到它的画面（12-22 崩铁取证拍到的就是白银之城）。最小化只
        回收前台占用，不动游戏状态。

        **只动快照里的那个**：按 PID 认领（对照 runtime_processes["game"] 快照的
        进程名与创建时间），PID 被系统回收给别人时不动。
        """
        runtime_processes = runtime_processes or {}
        snapshot = runtime_processes.get("game")
        if snapshot is None or not snapshot.pid:
            return 0
        game_name = self._configured_game_process_name(config)
        if not game_name:
            return 0
        try:
            proc = psutil.Process(int(snapshot.pid))
            if not proc.is_running():
                return 0
            if (proc.name() or "").strip().lower() != game_name.strip().lower():
                # PID 已被系统回收给别的程序：不认，按名杀/最小化都可能误伤
                return 0
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return 0

        minimized = 0
        try:
            import win32con
            import win32gui

            target_pid = int(snapshot.pid)
            for _area, hwnd, pid in self._visible_window_candidates():
                if pid != target_pid:
                    continue
                try:
                    if win32gui.IsIconic(hwnd):
                        continue
                    win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                    minimized += 1
                except Exception as exc:  # noqa: BLE001 - 单个窗口失败不影响其余
                    self.logger.debug("最小化残留游戏窗口失败: %s", exc)
        except Exception as exc:  # noqa: BLE001 - 无窗口库/枚举失败时静默跳过
            self.logger.debug("最小化残留游戏窗口异常（已忽略）: %s", exc)
            return 0

        if minimized:
            self.logger.info(
                "最小化残留游戏窗口（%s，按配置保留游戏进程）: %d 个", game_name, minimized
            )
        return minimized

    def _sweep_post_close_launcher(
        self,
        config: dict,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> int:
        """游戏关闭后某些游戏会重新弹出原生启动器/更新窗，该进程不在游戏进程树内，
        若残留会抢焦点/挡点击，干扰下一个脚本。此处统一扫杀这类残留窗口与进程。

        持续轮询 wait 秒（默认 POST_CLOSE_LAUNCHER_WAIT），覆盖'游戏关掉后过几秒才弹窗'的延迟场景。
        命中信号（任一即杀）：
        1) 配置里的启动器主进程名（config.launcher / launcher_options[*].launcher）与显式 close_launcher_processes；
        2) 与游戏 exe 同目录、且进程名含 launcher 的兄弟进程；
        3) 与游戏 exe 同目录、且非游戏/非脚本/非包装器的可见窗口（兜底：任意残留启动器/更新窗）。
        """
        if not config.get("sweep_post_close_launcher", True):
            return 0
        wait = float(config.get("post_close_launcher_wait", POST_CLOSE_LAUNCHER_WAIT))
        deadline = time.time() + max(0.0, wait)
        total = 0
        while time.time() < deadline:
            total += self._sweep_post_close_launcher_once(config, runtime_processes)
            if time.time() < deadline:
                time.sleep(1)
        return total

    def _sweep_post_close_launcher_once(
        self,
        config: dict,
        runtime_processes: Optional[Dict[str, ProcessSnapshot]] = None,
    ) -> int:
        """单次扫杀：按候选名/同目录窗口清掉残留启动器，返回本次杀死数量。
        供收尾阶段持续轮询与任务间隔冷却期复用。"""
        if not config.get("sweep_post_close_launcher", True):
            return 0

        runtime_processes = runtime_processes or {}
        game_snap = runtime_processes.get("game")
        game_exe = (getattr(game_snap, "exe_path", None)
                    or (config.get("game") or {}).get("exe_path")
                    or "")
        game_dir = os.path.dirname(game_exe).lower() if game_exe else ""
        game_name = (game_snap.name if game_snap else "") or self._configured_game_process_name(config)
        game_name = (game_name or "").lower()
        script_snap = runtime_processes.get("script")
        script_name = (script_snap.name if script_snap else "") or config.get("script_process_name", "")
        script_name = (script_name or "").lower()

        candidate_names: set = set()
        by_pid_only = self._cleanup_by_pid_only(config)
        # cleanup_by_pid_only：不从 launcher / launcher_options 的文件名推候选——通用名
        # （launcher.exe）会扫到别的游戏正在跑的启动器。显式 close_launcher_processes
        # 与下面"游戏目录内"两路（兄弟进程 / 可见窗口）是明确点名或本游戏安装目录的
        # 范围，照旧；但目录里扫出来的 launcher 文件名（逆水寒 game\Launcher.exe 也是
        # 通用名）同样不能拿去全机按名杀——2026-12-15 实跑实测：预清理的这次扫杀把
        # .temp 里的同名 launcher.exe 当残留杀了。PID-only 下改成只清 exe 路径确实在
        # 游戏目录内的同名进程。
        launcher_sources: List = []
        if not by_pid_only:
            launcher_sources = [config.get("launcher")] + [
                o.get("launcher") for o in config.get("launcher_options", []) or []
            ]
        for src in launcher_sources:
            if src:
                b = os.path.basename(str(src)).strip().lower()
                if b:
                    candidate_names.add(b)
        for p in config.get("close_launcher_processes", []) or []:
            if p:
                candidate_names.add(str(p).strip().lower())
        dir_launcher_names: set = set()
        if game_dir and os.path.isdir(game_dir):
            try:
                for fn in os.listdir(game_dir):
                    fl = fn.lower()
                    if "launcher" in fl and fl.endswith(".exe"):
                        dir_launcher_names.add(fl)
            except OSError:
                # 游戏目录不可读时保留已有候选，跳过目录扫描
                pass
        if not by_pid_only:
            candidate_names.update(dir_launcher_names)

        # 既无候选名又无游戏目录可扫，直接返回避免空转
        if not candidate_names and not game_dir:
            return 0

        myself = os.getpid()
        killed: set = set()

        # 1) 按候选名杀残留启动器进程
        for name in list(candidate_names):
            try:
                snap = ProcessSupervisor.find_process_snapshot(name, exact_name=True)
            except Exception:
                snap = None
            if snap and snap.pid != myself and not self._is_wrapper_snapshot(snap):
                self.logger.info('收尾阶段终止残留启动器进程: %s', ProcessSupervisor.describe_process(snap))
                ProcessSupervisor.safe_kill_process(snap.pid)
                killed.add(snap.pid)

        # 1b) PID-only：游戏目录里的 launcher 文件名只清 exe 在本目录内的同名进程
        if by_pid_only and dir_launcher_names:
            for proc in psutil.process_iter(["pid", "name", "exe"]):
                try:
                    info = proc.info or {}
                    pid = info.get("pid")
                    pname = str(info.get("name") or "").lower()
                    ppath = str(info.get("exe") or "")
                    if not pid or pid == myself or pid in killed:
                        continue
                    if pname not in dir_launcher_names or not ppath:
                        continue
                    if os.path.dirname(os.path.abspath(ppath)).lower() != game_dir:
                        continue
                except (psutil.Error, OSError):
                    continue
                if self._is_wrapper_process_name(pname):
                    continue
                self.logger.info('收尾阶段终止游戏目录残留启动器: %s (PID: %s, %s)', pname, pid, ppath)
                ProcessSupervisor.safe_kill_process(pid)
                killed.add(pid)

        # 2) 枚举游戏目录下的可见窗口（兜底：任意启动器/更新窗）
        if game_dir:
            for _, hwnd, pid in self._visible_window_candidates():
                if pid in killed or pid == myself:
                    continue
                try:
                    proc = psutil.Process(pid)
                    pname = proc.name()
                    ppath = proc.exe() or ""
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
                if self._is_wrapper_process_name(pname):
                    continue
                if game_name and pname.lower() == game_name:
                    continue
                if script_name and pname.lower() == script_name:
                    continue
                if os.path.dirname(ppath).lower() == game_dir:
                    self.logger.info('收尾阶段关闭游戏目录残留窗口(启动器): %s (PID: %s)', pname, pid)
                    ProcessSupervisor.safe_kill_process(pid)
                    killed.add(pid)

        return len(killed)

    def _cooldown_before_next_task(self, app_key: str, delay_sec: float) -> None:
        """上一个游戏任务收尾后、下一个脚本启动前的静默冷却期。

        在等待期间持续监测并按名/同目录窗口清掉慢关游戏弹出的启动器，
        避免其抢焦点/挡点击干扰下一个脚本；用户请求停止则提前结束。
        """
        if delay_sec <= 0:
            return

        app_cfg = get_app_config(app_key)
        self.logger.info('[%s] 任务间隔冷却 %s 秒，期间持续清理残留启动器窗口', app_key, int(delay_sec))
        elapsed = 0.0
        while elapsed < delay_sec:
            if self._task_abort_requested():
                self.logger.info('[%s] 冷却期间用户请求停止，提前结束间隔', app_key)
                break
            self._sweep_post_close_launcher_once(app_cfg, {})
            time.sleep(1)
            elapsed += 1.0

    @staticmethod
    def _select_launch_config(
        config: dict,
        script_choice: Optional[str],
    ) -> Tuple[Optional[dict], str, Optional[str]]:
        """挑出本次启动实际使用的配置，返回 (launch_config, script_type, script_choice)。

        - 没配 launcher_options：原样返回 (config, type, script_choice)。
        - 配了 launcher_options：用选中的选项覆盖 launcher / launcher_params（选项带
          script_process_name 时一并覆盖）合成一份临时配置，不改原 config。
          script_choice 为空时默认取第一项——生效值随返回值带回，后面的快照登记与
          _monitor_game 认的是它，调用方必须接住。
        - launcher_options 里找不到时再查 periodic_launch_options：调度层专用方案
          （如终末地战争回响）不进 GUI「启动方式」下拉，只能由周期流程点名。
        - 两处都对不上：返回 (None, "", script_choice)，由调用方记日志并收口。
        """
        script_type = config.get("type", "normal")
        if "launcher_options" not in config:
            return config, script_type, script_choice
        if not script_choice:
            script_choice = config["launcher_options"][0]["name"]
        script_config = next((opt for opt in config["launcher_options"] if opt["name"] == script_choice), None)
        if not script_config:
            script_config = next(
                (opt for opt in config.get("periodic_launch_options") or []
                 if isinstance(opt, dict) and opt.get("name") == script_choice),
                None,
            )
        if not script_config:
            return None, "", script_choice
        launch_config = {**config, "launcher": script_config["launcher"], "launcher_params": script_config["launcher_params"]}
        if "script_process_name" in script_config:
            launch_config["script_process_name"] = script_config["script_process_name"]
        return launch_config, script_config["type"], script_choice

    def _run_post_launch_hooks(
        self,
        config: dict,
        launch_config: dict,
        game_display: str,
        script_display: str,
        script_pid: Optional[int],
        *,
        launch_started_at: float,
        runtime_processes: Dict[str, ProcessSnapshot],
        app_name: str = "",
    ) -> Optional[Tuple[bool, str, int]]:
        """脚本拉起后按 launch_config 的 post_launch_* 键执行专用接管。

        返回 None = 没有钩子接管任务结局，调用方照常进监控阶段；返回三元组 = 任务
        已在这里收口（成功或失败都算），调用方直接把它作为 execute_task 的结果。

        各分支清进程的口径不同，改之前先读分支注释。清进程传的是原始 config 而
        不是合并后的 launch_config——沿用拆分前的口径。
        """
        if launch_config.get("post_launch_ensure_main") == "nte":
            # 2026-10-29 事故：游戏被留在标题页时 ok-nte 不会点「进入游戏」，
            # 每个任务 10 分钟超时后报"主界面检测失败"。这里提前点掉或诚实失败。
            from .nte_launcher import ensure_game_main

            self.logger.info('[%s] 启动后检查游戏是否停留在「进入游戏」界面...', game_display)
            try:
                entered, enter_msg = ensure_game_main(
                    self.logger, stop_check=self._task_abort_requested
                )
            except Exception as exc:
                # 2026-12-13 通用取证口径：钩子里的异常先留证（当帧截图 + OCR），
                # 再按原逻辑继续/收口。这里原来只转成一行文字，事后没有画面。
                self._record_flow_exception_evidence(app_name, "启动接管", exc)
                entered, enter_msg = True, f"检查异常，按原流程继续: {exc}"
            if not entered:
                self.logger.error('[%s] %s', game_display, enter_msg)
                self._kill_related_processes(
                    config, include_script=True, runtime_processes=runtime_processes
                )
                return False, enter_msg, 0
            self.logger.info('[%s] %s', game_display, enter_msg)

        if launch_config.get("post_launch_ensure_main") == "nshm":
            # 2026-12-07 实机：网易 NGP 壳（requireAdministrator）必须先点掉
            # 更新弹窗、进「进入游戏」，本体登录页还要再点一次「进入游戏」。
            # 没有日常脚本可兜底，任何一步失败都应诚实收口，不假装已进入。
            from .nshm_launcher import ensure_game_main as ensure_nshm_main

            self.logger.info('[%s] 接管 NGP 启动器并完成登录...', game_display)
            try:
                entered, enter_msg = ensure_nshm_main(
                    self.logger,
                    stop_check=self._task_abort_requested,
                    launcher_path=str(launch_config.get("launcher") or ""),
                    timeout_sec=float(
                        launch_config.get("post_launch_ensure_main_timeout", 300) or 300
                    ),
                )
            except Exception as exc:
                entered, enter_msg = False, f"NGP 启动/登录接管异常: {exc}"
            if not entered:
                self.logger.error('[%s] %s', game_display, enter_msg)
                # 取证必须在杀进程之前：12-13 两轮各白等 480s，事后 flow_failures 里
                # image_path / ocr_texts / hwnd 全空，只能靠日志摘要猜页面。
                self._record_launch_failure_evidence(app_name, enter_msg)
                self._kill_related_processes(
                    config, include_script=True, runtime_processes=runtime_processes
                )
                # 时长要如实带回：以前这里固定 0，日报/进度表里的运行时间全是 0。
                return False, enter_msg, int(time.time() - launch_started_at)
            self.logger.info('[%s] %s', game_display, enter_msg)

        if launch_config.get("post_launch_ocr_flow") == "nte_start":
            self.logger.info('[%s] 启动后 OCR 点击启动 ok-nte 任务...', game_display)
            try:
                run_nte_post_launch_ocr_click(launch_config, self.logger)
            except Exception as exc:  # noqa: BLE001 - 留证后原样抛，任务级照旧收口
                self._record_flow_exception_evidence(app_name, "nte 启动点击", exc)
                raise

        if launch_config.get("post_launch_ingame_flow") == "baijing":
            from .baijing_flow import run_baijing_full_flow
            self.logger.info('[%s] 启动后执行白荆回廊一条龙（进入游戏→日常→验证截图→周常→关闭）...', game_display)
            try:
                ok_full = run_baijing_full_flow(launch_config, self.logger, controller=self)
            except Exception as exc:  # noqa: BLE001 - 留证后原样抛，任务级照旧收口
                self._record_flow_exception_evidence(app_name, "白荆一条龙", exc)
                raise
            # 白荆一条龙已含关闭，跳过 _monitor_game 的长轮询，直接按时长判定
            duration = int(time.time() - launch_started_at)
            # 兜底清理残留（full_flow 已尽力关闭，这里仅清 script/launcher）
            try:
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
            except Exception as exc:
                self.logger.warning("[%s] 兜底清理残留进程失败: %s", game_display, exc)
            if self._task_abort_requested():
                status = "看门狗止损" if self.watchdog_aborted_task else "用户终止"
                self.logger.info(
                    '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
                    '='*40,
                    game_display,
                    status,
                    script_display,
                    duration//60,
                    duration%60,
                    '='*40,
                )
                return False, status, duration
            if not ok_full:
                status = "启动失败"
                self.logger.info(
                    '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
                    '='*40,
                    game_display,
                    status,
                    script_display,
                    duration//60,
                    duration%60,
                    '='*40,
                )
                return False, status, duration
            if duration < MIN_RUN_TIME:
                status = f"运行时间过短(小于{MIN_RUN_TIME//60}分钟)"
            else:
                status = "成功"
            self.logger.info(
                '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
                '='*40,
                game_display,
                status,
                script_display,
                duration//60,
                duration%60,
                '='*40,
            )
            success = duration >= MIN_RUN_TIME and not self._task_abort_requested()
            return success, status, duration

        if launch_config.get("post_launch_ingame_flow") == "nshm":
            # 2026-12-12：逆水寒进主世界后接战令领取（F4 → 任务 / 琳琅奖励两个页签
            # 各「一键领取」→ ESC 回主世界）。2026-12-16 起**先做日课再领战令**
            # （用户口径：日课是整块，游历 / 朋友圈只是其中可以换的子任务）。
            # 日课入口 12-16 再从「只跑游历」升成「青崖书看板」（nshm_daily：领五卡
            # → 游历/朋友圈 → 刷新换卡 → 100 进度），看板自己收尾回大世界，战令再从
            # 同一状态按 F4，链路上最省事。
            #
            # 两条都**直接调模块入口**、不走 run_flow：run_flow 会解析 exe 并自己
            # 拉进程，而此刻游戏已在主世界，重复拉起必撞壳的单实例锁。步骤参数
            # 仍从 flow_configs 的 NSHM_DAILY 取，用户调 marker_templates / 超时
            # 只需改一处（手动跑与串跑同源）。
            #
            # 结论只看流程自己的到达态，**不套 MIN_RUN_TIME**——冷启动登录本身就占
            # 5 分钟上下，拿时长卡它只会在登录快的那天报「运行时间过短」假失败
            # （apps.Nshm 另配 skip_min_run_warning）。失败取证由各模块趁窗口还在时
            # 自己落库；这里成败都收尾清进程，再按停止 / 成功 / 失败收口。
            from .nshm_battle_pass import claim_battle_pass
            from .nshm_launcher import find_game_window
            from . import nshm_daily
            from . import nshm_youli

            # 窗口句柄取一次给两条流程用：日课失败时战令仍要能接着跑，别让第二次
            # find_game_window 在瞬时抖动里空手而归。
            hwnd = find_game_window()
            daily_ok = True
            daily_msg = ""
            # 状态行按**实际走的入口**归因：看板失败写「日课失败」，退回旧路径
            # （只跑游历）时写「游历失败」——12-16 接看板时统一写成「日课失败」，
            # 把既有「游历链路」的回归/日报口径改坏了（suite_nshm_youli_chain 抓出）。
            daily_label = "日课"
            # 2026-12-16：日课的入口从「只跑游历」升成「青崖书看板」（nshm_daily），
            # 看板自己含游历 + 朋友圈 + 逐卡领取 + 100 进度。**老配置不塌**：
            # NSHM_DAILY 里没有 `nshm_daily` 步骤时退回原路径（只跑 nshm_youli），
            # 用户只调过游历的步骤参数照旧生效。
            board_step = nshm_daily.load_daily_step(self.logger)
            if board_step is not None:
                try:
                    board_timeout = float(
                        board_step.get("timeout_sec") or nshm_daily.CHAIN_TIMEOUT_SEC
                    )
                except (TypeError, ValueError):
                    board_timeout = nshm_daily.CHAIN_TIMEOUT_SEC
                board_step["timeout_sec"] = board_timeout
                self.logger.info(
                    '[%s] 启动后执行日课看板（青崖书 → 五卡领取 → 游历/朋友圈子任务 → 刷新换卡 → 100 进度 → 回大世界，预算 %.0fs）...',
                    game_display,
                    board_timeout,
                )
                try:
                    daily_ok, daily_msg = nshm_daily.run_daily_board(
                        self.logger,
                        hwnd,
                        board_step,
                        stop_check=self._task_abort_requested,
                    )
                except Exception as exc:  # noqa: BLE001 - 日课异常不该吞掉战令
                    # 先取证再转文字：此刻窗口大概率还活着，等战令跑完窗口被清
                    # 就再也看不到失败现场了（#802/#804 教训）。
                    self._record_flow_exception_evidence(app_name, "日课看板异常", exc)
                    daily_ok, daily_msg = False, f"日课看板异常: {exc}"
                if daily_ok:
                    self.logger.info('[%s] %s', game_display, daily_msg)
                else:
                    self.logger.error('[%s] %s', game_display, daily_msg)
            else:
                daily_label = "游历"
                youli_step = nshm_youli.load_daily_step(self.logger)
                if youli_step is None:
                    # 没配流程或用户在 flow_configs 里关掉了：跳过并留痕，**不算失败**。
                    # 战令照领——日课缺配置不该连战令一起丢掉；但必须打日志，否则
                    # 用户会以为今天日课已经跑过了。
                    daily_msg = (
                        "日课流程未配置或已禁用（flow_configs.json → "
                        f"{nshm_daily.FLOW_KEY} 的 nshm_daily / nshm_youli 步骤），本次跳过"
                    )
                    self.logger.info('[%s] %s', game_display, daily_msg)
                else:
                    try:
                        youli_timeout = float(
                            youli_step.get("timeout_sec") or nshm_youli.CHAIN_TIMEOUT_SEC
                        )
                    except (TypeError, ValueError):
                        youli_timeout = nshm_youli.CHAIN_TIMEOUT_SEC
                    youli_step["timeout_sec"] = youli_timeout
                    self.logger.info(
                        '[%s] 启动后执行日课「游历」（F1 青崖书 → 游历 → 任务 → 领奖 → 小镇收菜 → 回大世界，预算 %.0fs）...',
                        game_display,
                        youli_timeout,
                    )
                    try:
                        daily_ok, daily_msg = nshm_youli.run_youli_daily(
                            self.logger,
                            hwnd,
                            youli_step,
                            stop_check=self._task_abort_requested,
                        )
                    except Exception as exc:  # noqa: BLE001 - 流程内异常不该吞掉战令
                        self._record_flow_exception_evidence(app_name, "游历流程异常", exc)
                        daily_ok, daily_msg = False, f"游历流程异常: {exc}"
                    if daily_ok:
                        self.logger.info('[%s] %s', game_display, daily_msg)
                    else:
                        self.logger.error('[%s] %s', game_display, daily_msg)

            # 日课失败也继续领战令：两笔收益互不影响，战令当天不领就过期了。
            self.logger.info(
                '[%s] 继续执行战令领取（F4 战令 → 任务 一键领取 → 琳琅奖励 一键领取 → ESC 回主世界）...', game_display
            )
            try:
                ok_flow, flow_msg = claim_battle_pass(
                    self.logger,
                    hwnd,
                    stop_check=self._task_abort_requested,
                    timeout_sec=float(
                        launch_config.get("post_launch_ingame_flow_timeout", 180) or 180
                    ),
                )
            except Exception as exc:
                self._record_flow_exception_evidence(app_name, "战令领取异常", exc)
                ok_flow, flow_msg = False, f"战令领取异常: {exc}"
            if ok_flow:
                self.logger.info('[%s] %s', game_display, flow_msg)

            # 2026-12-15：回赞（主世界 ESC → 主页 → 详情 → 记录 → 逐条当天记录回赞 →
            # 回主世界）。排在日课/战令之后：前两条失败不拦它、它失败也不反噬前面；
            # 流程未配置/被禁用只打跳过日志（老配置不塌），步骤参数仍从 flow_configs 的
            # NSHM_LIKE_BACK 取，手动跑与一条龙同源。
            from . import nshm_like_back

            like_ok, like_msg = True, ""
            like_step = nshm_like_back.load_like_back_step(self.logger)
            if like_step is not None:
                try:
                    like_timeout = float(
                        like_step.get("timeout_sec") or nshm_like_back.DEFAULT_TIMEOUT_SEC
                    )
                except (TypeError, ValueError):
                    like_timeout = nshm_like_back.DEFAULT_TIMEOUT_SEC
                like_step["timeout_sec"] = like_timeout
                self.logger.info(
                    '[%s] 启动后执行回赞（ESC → 主页 → 详情 → 记录 → 逐条回赞 → 回主世界，预算 %.0fs）...',
                    game_display,
                    like_timeout,
                )
                try:
                    like_ok, like_msg = nshm_like_back.run_like_back(
                        self.logger,
                        hwnd,
                        like_step,
                        stop_check=self._task_abort_requested,
                    )
                except Exception as exc:  # noqa: BLE001 - 回赞异常不炸前面的日课/战令收口
                    self._record_flow_exception_evidence(app_name, "回赞异常", exc)
                    like_ok, like_msg = False, f"回赞异常: {exc}"
                if like_ok:
                    self.logger.info('[%s] %s', game_display, like_msg)
                else:
                    self.logger.error('[%s] %s', game_display, like_msg)
            else:
                like_msg = (
                    "回赞流程未配置或已禁用（flow_configs.json → "
                    f"{nshm_like_back.FLOW_KEY} 的 {nshm_like_back.ACTION} 步骤），本次跳过"
                )
                self.logger.info('[%s] %s', game_display, like_msg)

            if not (daily_ok and ok_flow and like_ok) and not self._task_abort_requested():
                # 日课/战令/回赞失败：模块多半已趁窗口活着落过带图取证，这里查同轮记录；
                # 漏取（子流程异常/早期 return）就在杀进程前用当前窗口补拍一张，
                # 别让汇总行和顶端聚合只剩「无截图」。
                _fail_parts = []
                if not daily_ok:
                    _fail_parts.append(
                        f"{daily_label}失败({_brief_flow_failure(daily_msg)})"
                    )
                if not ok_flow:
                    _fail_parts.append(
                        f"战令领取失败({_brief_flow_failure(flow_msg)})"
                    )
                if not like_ok:
                    _fail_parts.append(
                        f"回赞失败({_brief_flow_failure(like_msg)})"
                    )
                try:
                    _live_hwnd = int(find_game_window() or hwnd or 0)
                except Exception:
                    _live_hwnd = int(hwnd or 0)
                self._ensure_ingame_failure_evidence(
                    app_name,
                    _live_hwnd,
                    "日课/战令/回赞失败",
                    "；".join(_fail_parts),
                    launch_started_at,
                )
            duration = int(time.time() - launch_started_at)
            try:
                self._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
            except Exception as exc:
                self.logger.warning("[%s] 游历/战令领取后清理进程失败: %s", game_display, exc)
            if self._task_abort_requested():
                status = "看门狗止损" if self.watchdog_aborted_task else "用户终止"
            else:
                # 三条流程各自收口：谁失败写谁，都不失败才算成功。日课/回赞被跳过时
                # 对应 ok 保持 True，状态只反映真跑过的流程。完整失败说明（含当帧 OCR）
                # 已在上面按 ERROR 打过、并由各模块落了 flow_failures，状态行只放
                # 原因本身，别把日报撑开。
                failures = []
                if not daily_ok:
                    failures.append(f"{daily_label}失败(" + _brief_flow_failure(daily_msg) + ")")
                if not ok_flow:
                    failures.append("战令领取失败(" + _brief_flow_failure(flow_msg) + ")")
                if not like_ok:
                    failures.append("回赞失败(" + _brief_flow_failure(like_msg) + ")")
                status = "；".join(failures) if failures else "成功"
            self.logger.info(
                '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
                '='*40,
                game_display,
                status,
                script_display,
                duration//60,
                duration%60,
                '='*40,
            )
            return bool(
                daily_ok and ok_flow and like_ok and not self._task_abort_requested()
            ), status, duration
        return None

    def _take_game_exit_report(self) -> Optional[Dict]:
        """取出并清空「本次游戏正常退出」时解析到的脚本报告（无则 None）。

        `_monitor_game` 写、`_settle_task_result` 读：两个出口之间只传这份
        解析结果，避免为同一份日志再读一遍。用 getattr 防御是因为测试桩常用
        `__new__` 绕过 __init__；取完即清，防止重试轮借到上一轮的明细。
        """
        report = getattr(self, "_game_exit_report_snapshot", None)
        self._game_exit_report_snapshot = None
        return report

    def _settle_task_result(
        self,
        app_name: str,
        config: dict,
        game_display: str,
        script_display: str,
        monitor_result: bool,
        duration: int,
        end_reason: str,
    ) -> Tuple[bool, str, int]:
        """把监控阶段的结果判定成 execute_task 的最终三元组，并打「任务结束」横幅。

        模块模式的成败来自 runner 的 task 返回值；普通模式按时长 + 脚本日志复核判定，
        状态文案按 end_reason 映射。只读任务级停止/止损标志，不动任何进程与标志。

        三层口径（2026-12-17 定案，别再往这里塞第四种判据）：
          层 1 脚本收尾 —— `_monitor_game` 只用「本次报告是否存在且新鲜」放行，
                 `game_exited_unconfirmed` 只在这种真无报告的情况出现；
          层 2 日常结论 —— 由 `completion_state()` 在展示层/日志复核层裁决，
                 本方法不重新实现；
          层 3 明细 —— 有本次报告时一律按收工处理（success=True），未完成项
                 只写进 message 与明细行，不把流程结论写成 failed。
        """
        # 模块模式下结果来自 runner 的 task 返回值，不再依赖日志标记和
        # MIN_RUN_TIME；DailyTask 2-4 分钟完成是正常现象。
        if self._module_mode_active(config):
            result = self._module_task_result
            # task.info 快照留给批次层写日报子项（ok-hna DailyItems）——
            # execute_task 的 finally 会把 _module_task_result 清成 None
            self.last_module_task_info = dict(result.info) if result is not None and isinstance(result.info, dict) else {}
            if self._task_abort_requested():
                status = "看门狗止损" if self.watchdog_aborted_task else "用户终止"
            elif monitor_result:
                status = "成功"
            elif result is not None and result.error:
                status = result.error
            else:
                status = "模块任务失败"
            self.logger.info(
                '\n%s\n[%s] 任务结束: %s (模块: %s, 运行时间: %s分%s秒)\n%s',
                '='*40,
                game_display,
                status,
                getattr(result, 'task', script_display),
                duration//60,
                duration%60,
                '='*40,
            )
            return monitor_result and not self._task_abort_requested(), status, duration

        # ok 系日常可能不足 5 分钟；游戏是自己退出时，只接受本次启动后
        # 新写的报告，避免早先的报告把本次短失败误判为成功。
        # 层 1 已经把「本次报告」解析过一次（_monitor_game 写入快照），这里直接
        # 复用：有本次报告就算脚本交了作业，不再要求 is_all_success。
        report = self._take_game_exit_report()
        unfinished = _unfinished_task_names(report)
        script_daily_done = False
        if end_reason == "game_exited" and duration < MIN_RUN_TIME:
            script_daily_done = bool(report) or self._script_daily_completed_since(
                app_name, time.time() - duration
            )
            if script_daily_done:
                self.logger.info(
                    '[%s] 脚本日志确认本次日常已完成，运行时间 %ss 不计过短', game_display, duration
                )

        status = ""
        if self._task_abort_requested():
            status = "看门狗止损" if self.watchdog_aborted_task else "用户终止"
        elif end_reason == "launch_timeout":
            status = "启动超时"
        elif end_reason == "script_exited":
            status = "脚本提前退出"
        elif end_reason == "updating":
            status = GAME_UPDATING_SKIP
        elif end_reason == "script_error":
            status = "脚本报错"
        elif end_reason == "bettergi_stall":
            status = "BetterGI 卡等待主界面（提前强杀）"
        elif end_reason == "genshin_retry_claims_done":
            # 2026-12-18：第二遍跑只领委托/派遣，领完即按计划收工（不是失败也不是事故）
            status = "重跑只领委托/派遣，已收工（狗粮每天只能捡一次）"
        elif end_reason == "game_exited_unconfirmed":
            # 只在"脚本这次根本没交作业"时出现（人肉关游戏/卡更新弹窗）
            status = "游戏退出但脚本未确认日常完成"
        elif not monitor_result:
            status = "超时"
        elif end_reason == "game_exited" and report is not None:
            # 层 3：游戏正常退出 + 有本次报告 = 脚本已收工，成就不再看明细。
            # 未完成项只进 message 与明细行，不把 process 结论写成 failed
            # （旧口径把"游戏退出但未确认"当失败落库，把流程状态污染成产品数据）。
            if unfinished:
                shown = "、".join(unfinished[:5]) + (" 等" if len(unfinished) > 5 else "")
                status = f"已收工（{len(unfinished)} 项未完成：{shown}）"
            else:
                status = "成功"
        elif duration < MIN_RUN_TIME and not script_daily_done:
            status = f"运行时间过短(小于{MIN_RUN_TIME//60}分钟)"
        else:
            status = "成功"

        self.logger.info(
            '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
            '='*40,
            game_display,
            status,
            script_display,
            duration//60,
            duration%60,
            '='*40,
        )
        success = (
            monitor_result
            and (duration >= MIN_RUN_TIME or script_daily_done)
            and not self._task_abort_requested()
        )
        return success, status, duration

    def execute_task(self, app_name: str, script_choice: str = None) -> Tuple[bool, str, int]:
        original_app_name = app_name
        app_name = resolve_app_key(app_name)
        config = get_app_config(app_name)
        if not config:
            self.logger.error('无效的应用名称: %s', app_name)
            return False, "无效配置", 0
        if original_app_name != app_name:
            self.logger.info('应用名称已重定向: %s -> %s', original_app_name, app_name)
        game_display = get_app_display_name(app_name)
        script_choice = self._resolve_script_choice(app_name, config, script_choice)
        script_display = get_script_display_name(app_name, script_choice)
        self.logger.info(
            '[任务] enter app=%s display=%s script=%s pid=%s', app_name, game_display, script_display, os.getpid()
        )

        script_pid = None
        runtime_processes: Dict[str, ProcessSnapshot] = {}
        # 任务线程心跳看门狗：卡死时 dump 栈 + 置停止标志 + 杀进程树
        def _on_task_stall(task_key: str, task_label: str) -> None:
            self.logger.error(
                '[%s] 任务线程心跳超时，强制结束任务（现场栈已写入 watchdog_task_heartbeat.log）', game_display
            )
            # 只中止本任务：写 stop_current_task 会被批次层当成"用户停止整批"，
            # 导致后面的游戏全部静默不跑（2026-11-16 实跑事故）。
            self.watchdog_aborted_task = True
            try:
                self._kill_related_processes(
                    config, script_pid, runtime_processes=runtime_processes
                )
            except Exception as exc:
                self.logger.warning('[%s] 看门狗止损杀进程失败: %s', game_display, exc)

        self._heartbeat.start(
            app_name, _on_task_stall, task_label=f"[{game_display}] {script_display}"
        )
        # 把心跳挂进 thread-local：本线程内 run_flow 步骤匹配 / 窗口等待 /
        # 确认策略 / NTE 启动后点击链等长等待循环经 beat_thread_heartbeat()
        # 续命，不用层层透传 watchdog（2026-11-09 审计 P1-2，11-05 异环事故
        # 同族——等待预算 3600s > 心跳阈值 600s 时健康任务被误杀）。
        from ..services.task_heartbeat_watchdog import set_thread_heartbeat
        set_thread_heartbeat(self._heartbeat.beat)
        try:
            self.logger.info('\n%s\n开始执行 [%s] 任务 (脚本: %s)\n%s', '='*40, game_display, script_display, '='*40)
            # 注意：不要在这里重置 stop_current_task（2026-11-04 19:44 事故）。
            # 批次重试会在用户点停止后再次调用 execute_task，重置标志会让
            # 关闭窗口时又启动一次 BetterGI，表现为"关不掉、还在开脚本"。
            # 新批次由 run_task_batch 入口统一清除停止标志。
            self._cleanup_key_listener()
            if self._task_abort_requested():
                self.logger.info('[%s] 启动前收到停止请求，直接退出', game_display)
                return False, "用户终止", 0
            _clear_parked_failsafe_cursor(self.logger)

            # 启动前清掉挡路的第三方弹窗（如 MiniMax Code 更新提示）：这类
            # Electron 模态窗会抢前台、让前置流程的 OCR/点击落空（11-16 鸣潮
            # 卡死）。开关+规则全在 app_config.popup_dismiss，默认启用；
            # 工具内部任何异常都吞掉，绝不影响主流程。
            try:
                from ..services.popup_dismisser import dismiss_blocking_popups
                from ..settings.manager import get_popup_dismiss_config
                n = dismiss_blocking_popups(get_popup_dismiss_config(), self.logger)
                if n:
                    self.logger.info('[%s] 启动前清理挡路弹窗 %s 个', game_display, n)
            except Exception as exc:
                self.logger.debug('[%s] 弹窗清理环节跳过: %s', game_display, exc)

            # 终止已有游戏进程
            configured_game_process = self._configured_game_process_name(config)
            if configured_game_process:
                self._kill_processes_by_name(
                    configured_game_process,
                    f"终止已有进程: {configured_game_process}",
                    exact_name=True,
                )
            else:
                raw_game_process = str(config.get("game", {}).get("process_name", "") or "").strip()
                if raw_game_process:
                    self.logger.warning(
                        '[%s] 当前 game.process_name 为包装器进程 %s，跳过启动前清理以避免误杀', game_display, raw_game_process
                    )

            # 终止已有脚本进程与安装目录残留：pyappify 的 pythonw 子进程按名杀不到，
            # 残留会导致 ok-nte 自更新被“仍在运行”挡住。所有脚本任务启动前统一清理。
            self._cleanup_stale_script_before_launch(config, game_display, script_choice)

            prelaunch_ok, prelaunch_message = self._run_prelaunch_flow(config, game_display)
            if not prelaunch_ok:
                self._kill_related_processes(config, include_script=False)
                return False, f"前置启动失败: {prelaunch_message}", 0

            # 拉脚本前先等游戏窗口稳定，防止脚本误判游戏没起而重复启动客户端
            # （只对配了 wait_game_window_before_script 的游戏生效，默认关闭）
            if config.get("wait_game_window_before_script", False):
                wait_sec = int(config.get("game_window_wait_sec", 300))
                window_ready = self._wait_game_window_ready(
                    config, game_display,
                    timeout=wait_sec,
                    min_area=int(config.get("game_window_min_area", 307200)),
                )
                if window_ready is False:
                    return False, "用户终止", 0
                if window_ready is None:
                    # 始终没有窗口 → 不拉脚本空跑；游戏进程保留（可能只是加载慢，
                    # 用户能看到界面），别再像 11-02 那样把正在加载的游戏杀掉。
                    return False, (
                        f"游戏窗口未就绪（等 {wait_sec}s），"
                        f"已提前止损（不拉脚本空跑，游戏进程保留）"
                    ), 0

            if self._task_abort_requested():
                # 关闭窗口/点停止时，prelaunch 可能已经跑完；绝不在这里再启动脚本
                self.logger.info('[%s] 拉脚本前收到停止请求，不再启动脚本', game_display)
                return False, "用户终止", 0

            # 原神 FufuLauncher.UnlockerIsland 插件注入（默认关闭）：若启用且未配
            # prelaunch_flow，拉 BetterGI 前先以挂起注入方式拉起 YuanShen.exe。
            if app_name == "GenshinImpact" and not config.get("prelaunch_flow"):
                try:
                    from .genshin_unlocker import maybe_prelaunch_for_bettergi

                    maybe_prelaunch_for_bettergi(
                        self,
                        app_name,
                        config,
                        game_display,
                        stop_check=self._task_abort_requested,
                    )
                except Exception as exc:
                    self.logger.warning('[%s] 原神插件预启动异常（交回 BetterGI 启动）: %s', game_display, exc)

            # launch_started_at 与 script_pid 必须赋在本函数帧内：finally 的出口日志靠
            # locals() 取前者算时长，看门狗回调 _on_task_stall 靠闭包读后者止损——
            # 挪进 helper 会静默失效（时长记 0 / 止损杀不到脚本进程）。
            launch_started_at = time.time()
            # 生效的 script_choice 可能被默认成第一项，要接住返回值：后面的快照登记与
            # _monitor_game 认的是它。
            launch_config, script_type, script_choice = self._select_launch_config(config, script_choice)
            if launch_config is None:
                self.logger.error('[%s] 无效脚本配置: %s', game_display, script_choice)
                return False, "无效脚本配置", 0
            launch_success, script_pid = self._launch_normal(
                launch_config,
                script_type,
                launch_started_at=launch_started_at,
                game_display=game_display,
            )

            if not launch_success:
                self.logger.error('[%s] 启动失败', game_display)
                self._kill_related_processes(config, include_script=False, runtime_processes=runtime_processes)
                return False, "启动失败", 0

            if script_pid:
                script_snapshot = ProcessSupervisor.snapshot_pid(script_pid)
                # 本轮亲手拉起的那个进程的身份快照（PID + 创建时间 + 进程名）：
                # cleanup_by_pid_only 收尾只认它——PID 被系统回收再分给别的程序时
                # 创建时间对不上，不杀。必须先于下面的"剥包装器"记录：那里换成的是
                # 子进程快照，PID 已经不是 script_pid。
                if script_snapshot is not None:
                    runtime_processes["launched"] = script_snapshot
                preferred_script_snapshot = self._log_script_process_context(script_snapshot, launch_started_at)
                if preferred_script_snapshot is not None:
                    runtime_processes["script"] = preferred_script_snapshot
                    remember_process_snapshot(
                        app_name,
                        "script",
                        preferred_script_snapshot,
                        script_choice=script_choice,
                        logger=self.logger,
                    )

            self._click_game_window_after_launch(launch_config, game_display)

            settled = self._run_post_launch_hooks(
                config,
                launch_config,
                game_display,
                script_display,
                script_pid,
                launch_started_at=launch_started_at,
                runtime_processes=runtime_processes,
                app_name=app_name,
            )
            if settled is not None:
                return settled

            # 监控游戏进程 / 模块任务
            if self._module_mode_active(config):
                monitor_result, duration, end_reason = self._monitor_module_task(
                    app_name,
                    config,
                    script_pid,
                    launch_started_at=launch_started_at,
                    runtime_processes=runtime_processes,
                )
            else:
                monitor_result, duration, end_reason = self._monitor_game(
                    app_name,
                    config,
                    script_pid,
                    launch_started_at=launch_started_at,
                    launch_config=launch_config,
                    runtime_processes=runtime_processes,
                    script_choice=script_choice,
                )

            return self._settle_task_result(
                app_name, config, game_display, script_display, monitor_result, duration, end_reason
            )

        except Exception as e:
            self.logger.error('任务执行异常: %s', str(e), exc_info=DEBUG_MODE)
            return False, f"执行异常: {str(e)}", 0

        finally:
            # 先摘「上限已满」弹窗守卫：它在后台轮询截图/OCR，任务结束必须停
            self._stop_ap_popup_guard()
            # 先清 BetterGI 监控挂载再停看门狗：任务线程到此为止，
            # 残留引用可能被下一个任务/重试轮次误读（重试会重新挂载）
            self.active_bettergi_monitor = None
            self._heartbeat.stop()
            # 先摘 thread-local 再停看门狗：任务线程到此为止，残留回调
            # 可能被线程池复用后的下一个任务误用
            try:
                from ..services.task_heartbeat_watchdog import set_thread_heartbeat
                set_thread_heartbeat(None)
            except Exception as exc:  # noqa: BLE001 - 摘心跳失败不影响收尾
                self.logger.debug("[%s] 清除线程心跳挂载失败: %s", game_display, exc)
            self._cleanup_key_listener()
            if self._module_session is not None:
                try:
                    self._module_session.stop()
                except Exception as exc:  # noqa: BLE001
                    self.logger.warning("[%s] 停止模块 runner 失败: %s", game_display, exc)
                self._module_session = None
                self._module_task_thread = None
                self._module_task_result = None
            _started = locals().get("launch_started_at")
            _elapsed = int(time.time() - _started) if _started else 0
            self.logger.info(
                '[任务] exit app=%s display=%s script=%s duration=%ss', app_name, game_display, script_display, _elapsed
            )
