# -*- coding: utf-8 -*-
"""终末地 ok-ef 登录活动页兜底（周年庆典月卡全屏页，2026-12-30）。

为什么有这个模块：
- 2026-12-30 游戏 1.7.2 周年更新后，登录会先弹「今日月卡奖励」，随后落到全屏
  「周年庆典月卡」页（右上「周年庆典月卡」，底部提示「点击领取今日周年庆典月卡奖励」，
  中间「已领取次数: 1 / 共计30次」「月卡剩余天数」）。
- ok-ef v2.0.50 的 ``GameFlowMixin.is_main`` 不认识这页：``wait_login`` 只认旧
  ``monthly_card/monthly_card2`` 等模板，``is_main`` 的 OCR 规则只认「点击空白处继续」
  「结束拜访」，兜底只会 PostMessage 发 ESC——该页不响应 ESC。
- 结果是 DailyTask 与 WarEchoBothTask 都在这一页空转到 400 秒超时，抛
  ``Please start in game world and in team!``；GameAuto 把 WarEcho 判成
  script_error 并截图（data/artifacts/flow_failures/20261230_093004_ArknightsEndfield_script.jpg），
  当天 09:22 / 11:32 / 12:14 三次同样卡死。

做法：
- ok-ef 启动时 TaskManager 会把 ``ok_tasks/*.py``（或插件包里的任务模块）逐个加载，
  本模块随 ``war_echo_both_task.py`` / ``material_dispatch_buy_all_task.py`` 一起被 import
  时给 ``GameFlowMixin.is_main`` 套一层包装（进程内对所有任务生效，包括上游 DailyTask
  及其子任务实例）。不直接改 ok-ef 安装目录源码，升级/自动更新不会冲掉。
- 包装在原 ``is_main`` 返回 False 后，对两块小区域做 OCR：
  1) 底部提示带 (0.28,0.68)-(0.72,0.80)：匹配「周年庆典月卡」等字样；
  2) 右上标题区 (0.70,0.25)-(0.96,0.37)：兜底匹配「周年庆典月卡」。
- 命中后在原恢复循环里推进：前 3 次点 OCR 到的提示文字（与上游 handle_ocr_rules
  处理「点击空白处继续」同款 click_with_alt）；仍在页就改点屏幕中心 2 次；再退化为
  前台真 ESC（与上游 BaseEfTask.back 主界面分支同款前台按键）。离开该页后计数归零
  并记一行日志，回到主世界后原 ``is_main`` 照常返回 True。
- 实机截图（1920x1080）框坐标来源：提示文字 y≈785..807（0.727..0.747）、x≈796..1120
  （0.415..0.583）；右上标题 y≈310..360（0.287..0.333）、x≈1450..1720（0.755..0.896），
  取安全余量。**未实机复跑验证**：首跑后按日志「月卡页兜底」区分点击/中心/前台 ESC
  哪一步生效，若仍卡住按 flow_failures 截图重新校准框与匹配词。
"""

import contextlib
import re

# 包装标记：挂在 GameFlowMixin 上防重复套壳（模块被重复 import 时幂等）
INSTALLED_ATTR = "_endfield_login_guard_installed"
ATTEMPTS_ATTR = "_endfield_login_guard_attempts"

# OCR 区域（相对屏幕 x1,y1,x2,y2）
BOTTOM_HINT_BOX = (0.28, 0.68, 0.72, 0.80)  # 底部「点击领取今日周年庆典月卡奖励」提示带
TOP_TITLE_BOX = (0.70, 0.25, 0.96, 0.37)  # 右上「周年庆典月卡」标题区

# OCR 拆框容错：日志样本里出现过「点击领取 / 今 / 日周年庆典月卡奖励」「点击 / 领取今日周年庆典月卡奖励」
HINT_PATTERN = re.compile(r"周年庆典月卡|庆典月卡奖励|点击领取今日")
TITLE_PATTERN = re.compile(r"周年庆典月卡")

HINT_CLICK_ATTEMPTS = 3  # 点提示文字的次数上限（与上游 handle_ocr_rules 同款点击）
CENTER_CLICK_ATTEMPTS = 5  # 之后改点屏幕中心的次数上限；再往后走前台 ESC
CLICK_SETTLE_SEC = 0.5  # 每次点击后的等待（等页面切换/奖励弹窗）


def _safe_log(task, method, message):
    """日志失败不影响主界面恢复主流程（测试/替身任务对象可能没有日志方法）。"""
    logger_fn = getattr(task, method, None)
    if not callable(logger_fn):
        return
    try:
        logger_fn(message)
    except Exception:  # 日志自身异常不能阻断恢复循环
        return


def detect_login_page(task):
    """检测是否停在周年庆典月卡登录页。

    返回 ``(kind, box)``：kind 为 ``"hint"``（底部提示文字）或 ``"title"``（右上标题），
    box 是 OCR 命中的 Box；不在该页返回 None。OCR 未命中时 ``task.ocr`` 返回空列表。
    """
    hint_results = task.ocr(
        match=HINT_PATTERN, box=task.box_of_screen(*BOTTOM_HINT_BOX), log=False
    )
    if hint_results:
        return "hint", hint_results[0]
    title_results = task.ocr(
        match=TITLE_PATTERN, box=task.box_of_screen(*TOP_TITLE_BOX), log=False
    )
    if title_results:
        return "title", title_results[0]
    return None


def _send_foreground_esc(task):
    """发送前台真 ESC（上游 PostMessage 的返回键对该页无效）；成功返回 True。"""
    interaction = getattr(getattr(task, "executor", None), "interaction", None)
    if interaction is None or not hasattr(interaction, "send_key_down"):
        return False
    try:
        if not interaction.send_key_down("esc", foreground=True):
            return False
        interaction.send_key_up("esc", foreground=True)
        return True
    except Exception:  # 输入层异常不打断恢复循环，下一轮继续尝试
        return False


def handle_login_page(task, detected):
    """命中月卡页时推进一次动作（每次 is_main 恢复循环最多一步）。

    顺序：点 OCR 提示文字 3 次 → 点屏幕中心 2 次 → 前台 ESC（不可用则继续点中心）。
    调用方拿到检测结果后直接把本轮 is_main 记为 False（页面还没离开，不算主界面）。
    """
    kind, box = detected
    attempts = int(getattr(task, ATTEMPTS_ATTR, 0)) + 1
    setattr(task, ATTEMPTS_ATTR, attempts)
    if attempts == 1:
        _safe_log(task, "log_info", "检测到周年庆典月卡登录页（%s），点击领取并离开" % kind)
    if attempts <= HINT_CLICK_ATTEMPTS and kind == "hint" and box is not None:
        task.click_with_alt(box, after_sleep=CLICK_SETTLE_SEC)
        if attempts > 1:
            _safe_log(task, "log_info", "月卡页仍在（第 %d 次），再点提示文字" % attempts)
        return attempts
    if attempts <= CENTER_CLICK_ATTEMPTS:
        task.click_relative(0.5, 0.5, after_sleep=CLICK_SETTLE_SEC)
        _safe_log(task, "log_info", "月卡页仍在（第 %d 次），改点屏幕中心" % attempts)
        return attempts
    if _send_foreground_esc(task):
        if attempts == CENTER_CLICK_ATTEMPTS + 1:
            _safe_log(
                task, "log_info", "月卡页仍在，改用前台 ESC 关闭（PostMessage 返回键对该页无效）"
            )
    else:
        task.click_relative(0.5, 0.5, after_sleep=CLICK_SETTLE_SEC)
    return attempts


def _reset_login_guard_state(task):
    """离开月卡页后清零尝试计数并记一行收尾日志。"""
    attempts = int(getattr(task, ATTEMPTS_ATTR, 0) or 0)
    if attempts <= 0:
        return
    setattr(task, ATTEMPTS_ATTR, 0)
    _safe_log(task, "log_info", "已离开周年庆典月卡页（累计尝试 %d 次）" % attempts)


def install_login_guard():
    """给 ok-ef 进程的 ``GameFlowMixin.is_main`` 装月卡页兜底包装。

    幂等；导入不到上游模块（离线测试/上游重构）返回 False，绝不抛异常。
    """
    with contextlib.suppress(Exception):  # UI 性能补丁失败不影响登录页兜底
        install_section_matrix_perf_patch()
    with contextlib.suppress(Exception):  # 事件风暴补丁失败不影响登录页兜底
        install_task_event_coalesce_patch()
    with contextlib.suppress(Exception):  # 触发循环节流补丁失败不影响登录页兜底
        install_trigger_loop_throttle_patch()
    try:
        from src.core.base_mixin.game_flow_mixin import GameFlowMixin
    except ImportError:
        return False
    if getattr(GameFlowMixin, INSTALLED_ATTR, False):
        return True
    original_is_main = GameFlowMixin.is_main

    def guarded_is_main(self, *args, **kwargs):
        if original_is_main(self, *args, **kwargs):
            _reset_login_guard_state(self)
            return True
        try:
            detected = detect_login_page(self)
        except Exception as exc:  # 截图/OCR 异常保持上游恢复流程不动
            _safe_log(self, "log_debug", "月卡页兜底检测异常: %s" % exc)
            return False
        if not detected:
            _reset_login_guard_state(self)
            return False
        try:
            handle_login_page(self, detected)
        except Exception as exc:  # 点击/前台按键异常保持上游恢复流程不动
            _safe_log(self, "log_warning", "月卡页兜底处理异常: %s" % exc)
        return False

    GameFlowMixin.is_main = guarded_is_main
    setattr(GameFlowMixin, INSTALLED_ATTR, True)
    return True


# ok-ef v2.0.52 触发任务循环高频 communicate.task → RunBar/RunDock 重布局风暴
# （2026-12-31 实机复现 py-spy 栈：MainThread 连续停在 RunBar.refresh →
# EndfieldActionButton.set_variant / EndfieldRunDock.sync → _relayout → set_compact，
# 进程 CPU >100%、窗口被判「未响应」）。TriggerTask.should_trigger 默认 interval=0
# 时每轮都真，循环每秒触发几十次；每次 run 前后 task_config_lock_patch 还各 emit
# 一次 communicate.task，每个 emit 都会让 RunBar / RunDock / 工作区各刷新一遍重布局。
# 这里把 communicate.task 的 emit 节流为最多 5Hz，保留最后一次参数（订阅者都读
# 当前任务对象状态，合并安全）；trigger 循环本身不动，不改变任务行为。
TASK_EVENT_COALESCE_SEC = 0.2


def coalesce_event_signal(signal, min_interval=TASK_EVENT_COALESCE_SEC):
    """把 EventSignal.emit 包成节流版：最多每 min_interval 秒派发一次，最后一次参数生效。"""
    import threading
    import time

    original_emit = signal.emit
    lock = threading.Lock()
    state = {"last": 0.0, "pending": None, "timer": None}

    def _flush():
        with lock:
            item = state["pending"]
            state["pending"] = None
            state["timer"] = None
            if item is None:
                return
            state["last"] = time.monotonic()
        try:
            original_emit(*item[0], **item[1])
        except Exception:  # 定时器线程里的事件派发异常不能冒到解释器
            return

    def emit(*args, **kwargs):
        now = time.monotonic()
        with lock:
            state["pending"] = (args, kwargs)
            wait = float(min_interval) - (now - state["last"])
            item = None
            if wait <= 0:
                item = state["pending"]
                state["pending"] = None
                state["timer"] = None
                state["last"] = now
            elif state["timer"] is None:
                timer = threading.Timer(wait, _flush)
                timer.daemon = True
                state["timer"] = timer
                timer.start()
        if item is not None:
            original_emit(*item[0], **item[1])

    signal.emit = emit
    return True


def install_task_event_coalesce_patch(min_interval=TASK_EVENT_COALESCE_SEC):
    """给 communicate.task 装节流包装（幂等）；导入不到 ok 的事件总线返回 False。"""
    try:
        from ok.core.events import communicate
    except Exception:
        return False
    signal = getattr(communicate, "task", None)
    if signal is None or getattr(signal, "_ef_emit_coalesced", False):
        return False
    coalesce_event_signal(signal, min_interval)
    signal._ef_emit_coalesced = True
    try:
        from ok import Logger

        Logger.get_logger(__name__).info(
            "ok-ef 事件节流补丁已启用：communicate.task 合并为最多 %.1fHz" % (1.0 / min_interval)
        )
    except Exception:
        pass
    return True




# ok-ef v2.0.52 触发任务空转循环：TriggerTask.should_trigger 默认 interval=0 视为
# 每轮都可触发，TaskExecutor.next_task 绕一圈只 sleep「Trigger Interval」（默认 1ms），
# 4 个启用中的触发任务在这圈里几乎无间隔地反复截图/匹配（2026-12-31 复现：即使 UI
# 事件已合并，TaskExecutor 线程仍单核 100%+，持续 BitBlt/WGC 抓帧）。这里把触发循环
# 的间隔下限设为 0.2s（原先大于 0.2s 的配置不受影响），每个触发任务至多约 5Hz。
TRIGGER_LOOP_MIN_INTERVAL_SEC = 0.2
TRIGGER_LOOP_THROTTLE_ATTR = "_ef_trigger_loop_throttled"


def install_trigger_loop_throttle_patch():
    """给 TaskExecutor.trigger_sleep 套节流下限（幂等）；导入不到上游返回 False。"""
    try:
        from ok.task.TaskExecutor import TaskExecutor
    except Exception:
        return False
    if getattr(TaskExecutor, TRIGGER_LOOP_THROTTLE_ATTR, False):
        return False
    def _throttled_trigger_sleep(self):
        try:
            interval = self.basic_options.get("Trigger Interval", 1)
        except Exception:
            interval = 1
        try:
            seconds = float(interval or 0) / 1000.0
        except Exception:
            seconds = 0.0
        self.sleep(max(seconds, TRIGGER_LOOP_MIN_INTERVAL_SEC))

    TaskExecutor.trigger_sleep = _throttled_trigger_sleep
    setattr(TaskExecutor, TRIGGER_LOOP_THROTTLE_ATTR, True)
    try:
        from ok import Logger

        Logger.get_logger(__name__).info(
            "ok-ef 触发循环节流补丁已启用：trigger_sleep 下限 %.2fs" % TRIGGER_LOOP_MIN_INTERVAL_SEC
        )
    except Exception:
        pass
    return True


# ok-ef v2.0.52 终末地自定义 UI「日常一条龙分区矩阵」GUI 主线程自激死循环补丁
SECTION_MATRIX_PATCHED_ATTR = "_endfield_section_matrix_perf_patched"


def install_section_matrix_perf_patch():
    """修 ok-ef 终末地 UI 的 GUI 主线程 100% CPU 自激循环（2026-12-31 实机 py-spy 栈实锤）。

    现象：ok-ef 空转时 pythonw 进程单核接近 100% CPU，点任何东西 3~5 秒没反应
    （用户反馈「okef 运行起来卡成狗」）。py-spy 栈显示 MainThread 停在
    src/gui/components/EndfieldSectionMatrix.py 的 event()（``QTimer.start(0)`` 那行）。
    原因：event() 收到 LayoutRequest/StyleChange/FontChange 就重启 0ms 定时器；
    _lock_height() 又无条件 ``layout.invalidate()`` 再次投递 LayoutRequest → 无限自激。
    这里把 event/_lock_height 换成幂等版本：仅 StyleChange/FontChange 才 invalidate、
    防重入、高度没变不 setFixedHeight。不直接改源码也能在 ok-ef 自动更新后自愈；
    导入不到模块（离线单测/上游已修）静默返回 False。
    """
    try:
        from PySide6.QtCore import QEvent
        from src.gui.components.EndfieldSectionMatrix import EndfieldSectionMatrix
    except Exception:
        return False
    if getattr(EndfieldSectionMatrix, SECTION_MATRIX_PATCHED_ATTR, False):
        return True

    def _event(self, event):
        result = super(EndfieldSectionMatrix, self).event(event)
        et = event.type()
        if et in (QEvent.LayoutRequest, QEvent.StyleChange, QEvent.FontChange):
            if et != QEvent.LayoutRequest:
                self._height_force_invalidate = True
            if not getattr(self, "_height_update_pending", True) and not getattr(
                self, "_height_locking", False
            ):
                self._height_update_pending = True
                self._height_timer.start(0)
        return result

    def _lock_height(self):
        self._height_update_pending = False
        self._height_locking = True
        try:
            layout = self.layout()
            if layout is None:
                return
            if getattr(self, "_height_force_invalidate", False):
                self._height_force_invalidate = False
                layout.invalidate()
            layout.activate()
            target = max(layout.sizeHint().height(), layout.minimumSize().height(), 120)
            if self.height() != target or self.minimumHeight() != target:
                self.setFixedHeight(target)
        finally:
            self._height_locking = False

    EndfieldSectionMatrix.event = _event
    EndfieldSectionMatrix._lock_height = _lock_height
    setattr(EndfieldSectionMatrix, SECTION_MATRIX_PATCHED_ATTR, True)
    try:
        from ok import Logger

        Logger.get_logger(__name__).info(
            "ok-ef UI 性能补丁已启用：已禁用 EndfieldSectionMatrix 的 LayoutRequest 自激循环"
        )
    except Exception:
        pass
    return True
