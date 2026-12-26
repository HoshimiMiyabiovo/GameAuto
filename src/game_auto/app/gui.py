import contextlib
import ctypes
import logging
import os
import sys
import time
from pathlib import Path

# 屏蔽 Qt 剪贴板重试警告（剪贴板被其他进程占用时 Qt 会刷屏）
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.mime=false")

from ..services.dependency_manager import run_full_dependency_check
from ..services.instance_lock import acquire_instance_lock
from ..services.mem_reduct_detect import warn_once_at_startup
from ..services.relaunch import relaunch_lock_wait_seconds, relaunch_source_pid


def main():
    bootstrap_logger = logging.getLogger("GameAutoBootstrap")
    if not bootstrap_logger.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="[%(asctime)s.%(msecs)03d] [%(levelname)-8s] %(name)s:%(funcName)s:%(lineno)d - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    logging.getLogger("GameAutomation").setLevel(logging.DEBUG)

    # 受控重启（Agent /v1/reload）拉起的新进程带等锁环境变量：旧进程还在清理时
    # 轮询等待实例锁，拿到才开始启动；超时只记日志退出，绝不弹 MessageBox 卡住自动化。
    wait_sec = relaunch_lock_wait_seconds()
    if wait_sec > 0:
        bootstrap_logger.info(
            "[启动] 受控重启：等待实例锁释放（来源 PID=%s，最长 %.0fs）",
            relaunch_source_pid() or "未知", wait_sec,
        )
    existing_pid = acquire_instance_lock(wait_timeout=wait_sec)
    if existing_pid:
        pid_str = str(existing_pid) if existing_pid > 0 else "未知"
        if wait_sec > 0:
            bootstrap_logger.error(
                "[启动] 受控重启等待实例锁超时（%.0fs），已有实例 PID=%s 仍未退出，放弃启动",
                wait_sec, pid_str,
            )
            return
        msg = (
            f"已有 game_auto 实例在运行 (PID {pid_str})，请先关闭它再启动新的窗口。\n\n"
            "避免多个窗口同时跑 OK 监控导致任务竞争和日志混乱。"
        )
        bootstrap_logger.error("[启动] 拒绝启动，检测到重复实例 PID=%s", pid_str)
        ctypes.windll.user32.MessageBoxW(0, msg, "启动失败 - 已有实例", 0x10)
        return
    if wait_sec > 0:
        bootstrap_logger.info("[启动] 受控重启已取得实例锁，继续启动")

    warn_once_at_startup(bootstrap_logger)

    # 2026-11-18：AutomationController 懒加载，只跑薅羊毛时 _init_logger 从未执行 →
    # 日志只进 console/WebUI 内存，data/logs/auto_runner.log 整段断档。启动边界兜底。
    from ..services.logging_setup import ensure_file_log_handler

    ensure_file_log_handler()
    # 提权进程历史上落盘的文件默认属 Administrators 组，后台扫一遍把配置/日志/
    # 证据/数据库/点击序列的所有者归给当前登录用户（仅所有者不符才改，不阻塞首窗）
    from ..services.file_ownership import start_ownership_repair_async

    start_ownership_repair_async()

    # 依赖检测丢后台线程，首窗先出（dep_report 在 QML 侧仅透传未消费，结果就绪后 toast 提示）
    import threading as _th
    dep_state: dict = {}

    def _depcheck_bg():
        try:
            dep_state["report"] = run_full_dependency_check(bootstrap_logger)
        except Exception as exc:
            bootstrap_logger.warning("[启动] 后台依赖检测异常: %s", exc)
            dep_state["report"] = None

    _th.Thread(target=_depcheck_bg, daemon=True, name="DepCheck").start()

    try:
        _launch_qml_ui(dep_state)
    except Exception as e:
        bootstrap_logger.exception("[启动] QML UI 启动失败")
        ctypes.windll.user32.MessageBoxW(
            0,
            f"GUI 启动失败:\n{str(e)}",
            "启动失败",
            0x10,
        )
        raise


def _launch_qml_ui(dep_report=None) -> None:  # noqa: C901
    """内联 QML 初始化，避免 python -m 跨模块导入链导致资源加载异常。"""
    ui_logger = logging.getLogger("GameAutomation.UI")

    from PySide6.QtWidgets import QApplication
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from PySide6.QtCore import QLibraryInfo, QTimer, QUrl
    from pyhuskarui.husapp import HusApp

    app = QApplication(sys.argv)
    app.setOrganizationName("GameAuto")
    app.setApplicationName("游戏自动化助手")
    # 明确启用：最后一个窗口关闭时退出事件循环
    app.setQuitOnLastWindowClosed(True)

    # ── 卡死看门狗：主线程 2s 一次心跳，冻结超时自动转储全线程栈 ──
    # 栈转储按故障类型分文件：主线程卡死写 watchdog_main_thread.log，
    # 任务线程卡死（automation_controller 的 TaskHeartbeatWatchdog）写 watchdog_task_heartbeat.log
    from ..services.hang_watchdog import HangWatchdog
    from ..settings.paths import WATCHDOG_MAIN_LOG_FILE

    watchdog = HangWatchdog(WATCHDOG_MAIN_LOG_FILE)
    watchdog.start()
    beat_timer = QTimer()
    beat_timer.setInterval(2000)
    beat_timer.timeout.connect(watchdog.beat)
    beat_timer.start()

    engine = QQmlApplicationEngine()
    HusApp.initialize(engine)

    # ── QtQuick.Dialogs 解析兜底（2026-12-08）──
    # QtQuick.Dialogs 是 Qt 的「受保护模块」：FileDialog/MessageDialog/FolderDialog 等类型
    # 只能由 C++ 插件 qtquickdialogsplugin 注册。引擎默认 import 路径里
    # qrc:/qt-project.org/imports 排在 PySide6/qml 之前；一旦 qrc 侧出现
    # QtQuick/Dialogs 目录（Qt 把该模块的 QML 文件编进 Qt6QuickDialogs2 的资源，
    # 被其它 Qt 组件提前加载时就会出现在 qrc 里），每个 import 它的视图都会刷
    #   Cannot install element '...' into protected module 'QtQuick.Dialogs' version '6'
    #   module "QtQuick.Dialogs" plugin "qtquickdialogsplugin" not found
    # 把 PySide6 的 qml 目录顶到搜索路径最前，保证命中磁盘模块（插件 DLL 就在旁边）。
    engine.addImportPath(QLibraryInfo.path(QLibraryInfo.QmlImportsPath))

    # 启动时预热一次，模块有问题只在启动日志提示一次，不再每切一个视图刷一组 Qt 警告。
    _dialogs_probe = QQmlComponent(engine)
    _dialogs_probe.setData(
        b"import QtQuick\nimport QtQuick.Dialogs\nQtObject {}\n",
        QUrl("qrc:/game_auto_probe_qtquick_dialogs.qml"),
    )
    if _dialogs_probe.isError():
        ui_logger.warning(
            "[UI] QtQuick.Dialogs 模块加载失败，文件/目录选择对话框将不可用：%s",
            "; ".join(err.toString() for err in _dialogs_probe.errors()[:2]),
        )

    from ..ui.bridge import UiBridge
    from ..ui.shared import UILogHandler
    from ..ui.theme import apply_tokens_to_engine

    bridge = UiBridge()
    engine.rootContext().setContextProperty("bridge", bridge)
    UILogHandler.set_bridge(bridge)

    # ── 全局热键游戏截图：GUI 启动即常驻待命（类似 Xbox Game Bar） ──
    # 延迟 1.5s：pynput 起低级键盘钩子 + WGC 预热，别和 QML 首绘抢 GIL。
    # notify 只发 Qt 信号（QueuedConnection），热键回调在 pynput 线程不碰 Qt 对象。
    from ..services.game_shot_service import GameShotService

    game_shot = GameShotService(
        notify=lambda message, color="#2f7d4a": bridge.emit_event(
            "toast", message=message, color=color
        )
    )
    _shot_starter = QTimer()
    _shot_starter.setSingleShot(True)
    _shot_starter.timeout.connect(game_shot.start)
    _shot_starter.start(1500)

    # ── 已设置 WebUI 账号时才随 GUI 自动启动（127.0.0.1:60171） ──
    # 延迟到首帧后空闲再起：uvicorn import 约 0.6s，立即起会和 QML 首绘抢 GIL
    def _start_webui_background():
        try:
            from game_auto.ui.webui.auth import has_account
            if not has_account():
                ui_logger.warning("[WebUI] 未设置账号，跳过启动；请在 GUI → WebUI 设置页创建账号")
                bridge.emit_event(
                    "toast",
                    message="WebUI 未启动：请先在「WebUI 远程」页设置账号密码",
                    color="#b66f1f",
                )
                return
            from game_auto.ui.webui.app import start_webui_background
            if start_webui_background():
                ui_logger.info("[WebUI] 已随 GUI 启动 http://127.0.0.1:60171")
        except Exception as exc:
            ui_logger.warning("[WebUI] 后台启动异常: %s", exc)

    _webui_starter = QTimer()
    _webui_starter.setSingleShot(True)
    _webui_starter.timeout.connect(_start_webui_background)
    _webui_starter.start(5000)

    # ── Agent 本地控制面：仅当 app_config.json 的 agent.enabled=true 时启动 ──
    # 默认关闭；网关只绑 127.0.0.1 并要求 Bearer token，见 agent/server.py。
    def _start_agent_background():
        try:
            from game_auto.agent.server import start_agent_gateway
            info = start_agent_gateway(bridge)
            if info:
                ui_logger.info("[Agent] 本地 Agent 控制面已启动 http://127.0.0.1:%s", info.get("port"))
        except Exception as exc:
            ui_logger.warning("[Agent] 后台启动异常: %s", exc)

    _agent_starter = QTimer()
    _agent_starter.setSingleShot(True)
    _agent_starter.timeout.connect(_start_agent_background)
    _agent_starter.start(6000)

    # 将 UILogHandler 挂到 GameAutomation logger，后端日志自动转发到 QML
    game_logger = logging.getLogger("GameAutomation")
    ui_log_handler = UILogHandler()
    ui_log_handler.setLevel(logging.INFO)
    game_logger.addHandler(ui_log_handler)

    apply_tokens_to_engine(engine)

    from ..settings.manager import is_setup_completed
    if not is_setup_completed():
        bridge.currentView = "setup_wizard"
        ui_logger.info("[启动] 首次启动检测：未完成路径配置，进入向导视图")

    qml_dir = Path(__file__).resolve().parent.parent / "ui" / "qml"
    main_qml = qml_dir / "Main.qml"
    if not main_qml.exists():
        ui_logger.error("Main.qml not found at %s", main_qml)
        sys.exit(1)

    engine.addImportPath(str(qml_dir))
    engine.load(QUrl.fromLocalFile(str(main_qml)))

    if not engine.rootObjects():
        ui_logger.error("Failed to load QML — no root objects created.")
        sys.exit(-1)

    ui_logger.info("PyHuskarUI window launched with %d root object(s).",
                   len(engine.rootObjects()))

    # 后台依赖检测结果回执：就绪后若有错误则 toast，不阻塞首窗
    def _report_dep_result():
        try:
            state = dep_report if isinstance(dep_report, dict) else None
            if state is not None and "report" not in state:
                QTimer.singleShot(1000, _report_dep_result)
                return
            rep = state.get("report") if state is not None else dep_report
            if rep is not None and getattr(rep, "errors", None):
                missing = getattr(rep, "missing_packages", None) or []
                message = (
                    "缺少依赖：请以普通权限运行 setup_deps.bat 后重启"
                    if missing else "依赖检测未通过，详见日志"
                )
                bridge.emit_event("toast", message=message, color="#b04b44")
        except Exception as exc:
            ui_logger.debug("[启动] 依赖检测结果提示失败: %s", exc)

    QTimer.singleShot(3000, _report_dep_result)

    # ── 退出清理：停止后台自动化任务，防止子进程残留导致终端不释放 ──
    def _cleanup_on_quit():  # noqa: C901
        ui_logger.info("[退出] 开始清理资源...")
        # os._exit 跳过 atexit，热键钩子必须在这里显式注销，否则残留低级键盘钩子
        try:
            game_shot.stop()
            ui_logger.info("[退出] 已注销截图热键")
        except Exception as exc:
            ui_logger.debug("[退出] 停止截图服务失败: %s", exc)
        # 先停看门狗，避免退出瞬间被误判为卡死而写转储
        try:
            beat_timer.stop()
            watchdog.stop()
        except Exception as exc:
            ui_logger.debug("[退出] 停止看门狗失败: %s", exc)
        try:
            from ..agent.server import stop_agent_gateway
            stop_agent_gateway()
            ui_logger.info("[退出] 已停止 Agent 网关")
        except Exception as exc:
            ui_logger.debug("[退出] 停止 Agent 网关失败: %s", exc)
        try:
            if bridge._controller is not None:
                bridge._controller.stop_current_task = True
                ui_logger.info("[退出] 已请求停止自动化任务")
        except Exception as exc:
            ui_logger.warning("[退出] 停止自动化任务时异常: %s", exc)
        # WebUI 独立控制器与 GUI 控制器分离，未做懒加载时不创建；已初始化则同步置停
        try:
            from ..ui.webui.state import peek_controller as _peek_webui_ctrl
            ws_ctrl = _peek_webui_ctrl()
            if ws_ctrl is not None:
                ws_ctrl.stop_current_task = True
                ui_logger.info("[退出] 已请求停止 WebUI 独立控制器任务")
        except Exception as exc:
            ui_logger.warning("[退出] 停止 WebUI 独立控制器任务时异常: %s", exc)
        # 等后台任务收尾（杀游戏/脚本进程）再退出。2026-11-04 19:44 关闭窗口时
        # 后台重试刚好在启动 BetterGI，os._exit 直接杀解释器 → BetterGI 变孤儿进程，
        # 用户以为"关不掉、还在开脚本"。
        try:
            from ..ui.webui.state import is_running as _webui_is_running

            def _any_task_running() -> bool:
                return bool(bridge._is_running or _webui_is_running())

            deadline = time.time() + 8.0
            while _any_task_running() and time.time() < deadline:
                time.sleep(0.1)
            if _any_task_running():
                ui_logger.warning("[退出] 后台任务 8 秒内未收尾，强制退出（可能残留子进程）")
            else:
                ui_logger.info("[退出] 后台任务已收尾")
        except Exception as exc:
            ui_logger.debug("[退出] 等待后台任务收尾失败: %s", exc)
        # 等日报线程发完（有界）：日报线程先做≤120s 的实时进度刷新再 SMTP，
        # os._exit 会直接杀掉 daemon 线程——2026-11-03 12:41 关机赶在发信之前，
        # 全天日报丢失（日志里连"准备发送"都没有）。已发完/没在发时 join 立即返回。
        try:
            email_thread = getattr(bridge, "_active_email_thread", None)
            if email_thread is not None and email_thread.is_alive():
                ui_logger.info("[退出] 等待日报发送完成（最长 150s，发信前含进度刷新）...")
                email_thread.join(timeout=150.0)
                if email_thread.is_alive():
                    ui_logger.warning("[退出] 日报线程 150s 未结束，放弃等待（日报可能丢失）")
                else:
                    ui_logger.info("[退出] 日报线程已结束")
        except Exception as exc:
            ui_logger.debug("[退出] 等待日报线程失败: %s", exc)
        # 显式回收 ok-ww 常驻 module runner（2026-11-16 退出漏杀实锤）：runner
        # 设计为常驻等待重连，只置停止标志的话它会以无窗口后台 python 的形态
        # 一直挂着；被中断会话的启动器同理。此处连孤儿一起扫杀。
        try:
            if bridge._controller is not None:
                bridge._controller.shutdown_module_runtime()
                ui_logger.info("[退出] 已回收 ok-ww 常驻 runner")
        except Exception as exc:
            ui_logger.warning("[退出] 回收 ok-ww 常驻 runner 异常: %s", exc)
        try:
            from ..ui.webui.state import peek_controller as _peek_webui_ctrl
            ws_ctrl = _peek_webui_ctrl()
            if ws_ctrl is not None:
                ws_ctrl.shutdown_module_runtime()
                ui_logger.info("[退出] 已回收 WebUI 控制器常驻 runner")
        except Exception as exc:
            ui_logger.warning("[退出] 回收 WebUI 控制器常驻 runner 异常: %s", exc)
        # 日志基础设施清理阶段，记录会递归
        with contextlib.suppress(Exception):
            # 移除日志 handler 防止 Qt 对象被回收后回调崩溃
            game_logger.removeHandler(ui_log_handler)
        # os._exit 同样会跳过下面这两个 atexit 钩子（审计 P2/P3）：不 unpin 的
        # 话录制中退出会让目标窗口永久 topmost（历史事故形态）；不停
        # QueueListener 的话队列里最后几行日志（含"[退出]"）会丢
        try:
            bridge._unpin_all_on_exit()
            ui_logger.info("[退出] 已复位置顶窗口")
        except Exception as exc:
            ui_logger.debug("[退出] 复位置顶窗口失败: %s", exc)
        try:
            from ..runtime.automation_controller import _stop_log_listener
            ui_logger.info("[退出] 正在停止日志 QueueListener")
            _stop_log_listener()
        except Exception as exc:
            ui_logger.debug("[退出] 停止日志 listener 失败: %s", exc)
        # 强制刷新所有日志 handler，确保退出前日志落盘
        for _logger in (logging.getLogger(), logging.getLogger("GameAutomation")):
            for h in _logger.handlers:
                # 正在刷新日志 handler，不能记录，否则递归
                with contextlib.suppress(Exception):
                    h.flush()
        # 实例锁必须最后释放：受控重启拉起的新进程正轮询等待这把锁，等热键/置顶/
        # 日志/QueueListener 全部收尾后才允许它启动。os._exit 会跳过 atexit，
        # 所以这里必须显式解锁，否则下次启动会误判为"已有实例在运行"。
        try:
            from ..services.instance_lock import get_lock_path, _release_instance_lock
            _release_instance_lock(get_lock_path())
            ui_logger.info("[退出] 已释放实例锁")
        except Exception as exc:
            ui_logger.warning("[退出] 释放实例锁失败: %s", exc)

    app.aboutToQuit.connect(_cleanup_on_quit)

    exit_code = app.exec()
    ui_logger.info("[退出] 事件循环结束，exit_code=%s", exit_code)
    # 用 os._exit 强制终止解释器，避免 daemon 线程（requests/psutil/sqlite）
    # 和 subprocess 子进程持有 console handle 导致终端不返回提示符。
    # atexit 钩子已在 _cleanup_on_quit 中手动执行（实例锁已释放）。
    os._exit(exit_code)


if __name__ == "__main__":
    main()
