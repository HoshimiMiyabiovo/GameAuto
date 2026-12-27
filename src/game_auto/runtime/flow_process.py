# -*- coding: utf-8 -*-
"""流程进程/窗口原语（2026-12-26 从 foreground_flow_runner 拆出）。

拆分背景
--------
foreground_flow_runner 里「找进程 / 拉起进程 / 提权判断 / 清理进程树」与
「读窗口句柄属性（rect / pid / 标题 / 类名 / 可见窗枚举）」是纯 win32/psutil
原语，无编排水流、无共享可变状态，搬出来让 runner 只留语义链。

拆分契约（与 flow_vision / flow_script_update 同族，多一条注入规则）
--------------------------------------------------------------------
1. **算法在本模块，接线在 runner**：runner 对每个搬走的函数保留同名转发，
   `foreground_flow_runner._xxx` 的访问/打桩路径继续成立（详见 flow_vision
   模块 docstring 的同一套说明）。
2. **win32 模块按参数注入**：套件大量使用 `mock.patch.object(ffr, "win32gui",
   FakeWin32Gui(...))` 这类「替换 ffr 模块属性」的打桩（suite_wuwa_launcher_
   update_modal / suite_flow_window_pick / suite_flow_focus_topmost），带
   win32 的 impl 一律收 `gui=` / `proc=` 参数，runner 的转发层在**调用时**把
   本模块的 win32 全局传进去（对齐 flow_primitives 的 `gui=win32gui` 注入），
   打桩才能随调用传播；同理收 `rect_fn=` 的 impl 让
   `mock.patch.object(ffr, "_window_rect", ...)` 继续生效。
3. **本模块不得反向 import runner**：依赖守卫（suite_module_dependency_guard）
   把函数体内导入也算边，ffr → 本模块（转发层）+ 本模块 → ffr 会构成强连通
   分量判红。窗口选择/归属/恢复语义链的全部依赖（win32 两模块 + 三个被 patch
   的叶子函数）都从 `WinEnv` 边界注入（2026-12-26 二次拆出），链内互调只传
   env，静态依赖图保持单向；仍在 runner 的是四个 _wait_* 心跳等待、
   _find_restarted_process_window（其四个依赖全是重启等待套件的 patch 注入点，
   必须留在 ffr 全局名空间解析）与鸣潮 OCR/点击处理器——它们依赖
   _stop_requested/_heartbeat_beat/_sleep_interruptible（心跳接线）与
   输入/定位簇助手，属于真接线而非本模块职责。
4. 进程组纯 psutil/ctypes 无注入需求，原样搬运；`close_flow_processes` 内的
   `from .process_supervisor import ProcessSupervisor` 保持函数体惰性导入。
"""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import psutil
import win32con

Rect = Tuple[int, int, int, int]
_LOGGER = logging.getLogger("GameAutomation")


@dataclass(frozen=True)
class WinEnv:
    """窗口链依赖包：runner 转发层在**调用时**从 ffr 全局构建并注入。

    gui/proc 是可被套件整包替换的 win32 模块（mock.patch.object(ffr, "win32gui",
    Fake...)），rect_fn/title_fn/name_of_fn 是 runner 里同样被 patch 的叶子转发
    （mock.patch.object(ffr, "_window_rect", ...)）。链内函数互调只传 env，打桩
    随参数一路传播——与拆分前「所有调用在 ffr 全局名空间解析」的语义严格等价；
    suite_flow_window_pick / suite_azur_official_launcher / suite_wuwa_launcher_
    kuro_title / suite_failures 的 patch 组合因此零改动可用。
    """

    gui: Any
    proc: Any
    rect_fn: Callable[[int], Optional[Rect]]
    title_fn: Callable[[int], str]
    name_of_fn: Callable[[Optional[int]], str]
    # 链内对其它 runner 转发函数（也是套件 patch 目标）的调用一律经这些钩子解析：
    # 转发层调用时从 ffr 全局现取，patch ffr._xxx 才能像拆分前一样传导进来。
    matches_filters_fn: Optional[Callable[..., bool]] = None
    find_process_fn: Optional[Callable[[str], Any]] = None
    find_window_by_pid_fn: Optional[Callable[[int], Optional[int]]] = None
    is_dead_fn: Optional[Callable[[Optional[int]], bool]] = None
    find_window_by_filters_fn: Optional[Callable[..., Optional[Tuple[int, int]]]] = None
    is_full_size_fn: Optional[Callable[[int], bool]] = None
    is_window_owned_fn: Optional[Callable[..., bool]] = None
    choose_best_fn: Optional[Callable[..., Optional[int]]] = None


# ── 窗口句柄原语（win32 模块 / rect 依赖按参数注入，见模块 docstring 契约 2）────


def _window_rect_impl(hwnd: int, gui) -> Optional[Rect]:
    try:
        left, top, right, bottom = gui.GetWindowRect(hwnd)
        if right <= left or bottom <= top:
            return None
        # 最小化窗口的 GetWindowRect 返回 Windows 占位值 (-32000,-32000)，
        # 不拦住会让"屏幕坐标↔窗口局部坐标"换算凭空多出 32000 偏移，
        # 点击会飞到屏幕外（2026-10-26 实测 MiniMax Code 最小化时定位到 (32174,32948)）。
        if left <= -30000 and top <= -30000:
            return None
        return left, top, right - left, bottom - top
    except Exception:
        return None


def _window_pid_impl(hwnd: int, proc) -> Optional[int]:
    try:
        _, pid = proc.GetWindowThreadProcessId(hwnd)
        return pid
    except Exception:
        return None


def _window_title_impl(hwnd: int, gui) -> str:
    try:
        return (gui.GetWindowText(hwnd) or "").strip().lower()
    except Exception:
        return ""


def _window_class_impl(hwnd: int, gui) -> str:
    try:
        return (gui.GetClassName(hwnd) or "").strip().lower()
    except Exception:
        return ""


def _window_area_impl(hwnd: int, rect_fn: Callable[[int], Optional[Rect]]) -> int:
    rect = rect_fn(hwnd)
    if not rect:
        return 0
    return rect[2] * rect[3]


def _visible_windows_by_pid_impl(pid: int, gui, proc, rect_fn) -> List[int]:
    found: List[int] = []

    def callback(hwnd, _):
        if not gui.IsWindowVisible(hwnd):
            return
        _, wpid = proc.GetWindowThreadProcessId(hwnd)
        if wpid != pid:
            return
        # 最小化窗口的 rect 是占位值（_window_rect 判为 None），但它仍是可还原的
        # 目标，不能因此丢掉，否则流程会重复拉起新实例。
        if rect_fn(hwnd) or gui.IsIconic(hwnd):
            found.append(hwnd)

    gui.EnumWindows(callback, None)
    return found


def _window_is_dead_impl(hwnd: Optional[int], gui) -> bool:
    """窗口句柄是否已经失效（窗口被销毁了）。

    2026-11-04 实锤（异环 NTE_MONTHLY）：更新完游戏自己起来并重建了窗口，旧的
    HWND 直接失效，但流程还攥着它不放 → SetForegroundWindow 报「无效的窗口句柄
    (1400)」、OCR 扫 0 个区域（_ocr_scan 拒绝回退全屏）→ 一步空转 11 分钟。
    句柄真死时要重新按进程名找窗口，不能只按 pid 找（游戏窗口属于另一个进程）。
    """
    if not hwnd:
        return True
    try:
        return not gui.IsWindow(hwnd)
    except Exception:
        return True


# ── 鸣潮官方启动器「启动器版本更新」模态框（2026-12-22 实锤）──────────────────
# 与 launcher_main.exe 同 PID 的独立顶层窗（类名 krupdatereminderdlg），只有
# 「退出 / 更新」两个按钮。11-18 的 exact 修复只让步骤1 不点标题，但弹窗出现后
# 没有任何步骤点它的「更新」按钮——步骤1 隔着弹窗命中主窗按钮图并 confirm=none
# 默认成功，步骤2 起每 5s OCR 只扫到 20~29 个文本区域，永远等不到「进入游戏」，
# 白等 3600s（12-22 卡 30 分钟后由人工提权点掉才解开）。在定位循环每轮先扫同
# PID 模态框，命中即 exact 点「更新」并等弹窗消失，再由 runner 既有的
# _refresh_flow_window / _recover_flow_window 接管自更新后重建的启动器窗口。
_WUWA_LAUNCHER_MODAL_CLASS = "krupdatereminderdlg"
_WUWA_LAUNCHER_MODAL_TITLE = "启动器版本更新"


def _find_wuwa_launcher_update_modal_impl(pid: Optional[int], gui, proc) -> Optional[int]:
    """返回鸣潮启动器版本更新模态框的 HWND；无弹窗返回 None。"""
    if not pid:
        return None
    found: List[int] = []

    def callback(hwnd, _):
        if gui.IsWindowVisible(hwnd) and _window_pid_impl(hwnd, proc) == pid:
            cls = _window_class_impl(hwnd, gui)
            title = _window_title_impl(hwnd, gui)
            if _WUWA_LAUNCHER_MODAL_CLASS in cls or _WUWA_LAUNCHER_MODAL_TITLE in title:
                found.append(hwnd)
        return True

    try:
        gui.EnumWindows(callback, None)
    except Exception as exc:
        _LOGGER.debug("枚举启动器更新弹窗失败: %s", exc)
        return None
    return found[0] if found else None


# ── 进程原语（纯 psutil/ctypes/subprocess，无注入需求）────────────────────────


def _find_newest_process_by_name(name: str, after_ts: float) -> Optional[psutil.Process]:
    candidates = []
    n = name.lower()
    for proc in psutil.process_iter(["name", "create_time"]):
        try:
            if (proc.info.get("name") or "").lower() == n and proc.info.get("create_time", 0) >= after_ts - 1:
                candidates.append(proc)
        except Exception:
            continue
    return max(candidates, key=lambda p: p.create_time()) if candidates else None


def _launch_maybe_elevated(logger: logging.Logger, exe_path: str) -> Optional[int]:
    launch_ts = time.time()
    try:
        proc = subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path))
        return proc.pid
    except OSError as e:
        if getattr(e, "winerror", None) != 740:
            logger.error('启动失败: %s', str(e), exc_info=True)
            return None
        logger.info("检测到需要管理员权限，尝试 runas 提权启动")
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe_path, None, os.path.dirname(exe_path), 1)
        if ret <= 32:
            logger.error('提权启动失败，错误码: %s', ret)  # noqa: TRY400 - 记录 ShellExecute 返回码，非异常堆栈
            return None
        target_name = os.path.basename(exe_path)
        end = time.time() + 25
        while time.time() < end:
            proc = _find_newest_process_by_name(target_name, launch_ts)
            if proc:
                return proc.pid
            time.sleep(0.5)
    return None


def _find_process_by_exact_name(name: str) -> Optional[psutil.Process]:
    target = (name or "").strip().lower()
    if not target:
        return None

    candidates = []
    for proc in psutil.process_iter(["name", "create_time"]):
        try:
            if (proc.info.get("name") or "").lower() == target:
                candidates.append(proc)
        except Exception:
            continue
    return max(candidates, key=lambda p: p.create_time()) if candidates else None


def _process_is_elevated(pid: int) -> Optional[bool]:
    """读进程令牌 TokenElevation 判断是否管理员运行；读不到返回 None（不阻断）。"""
    if not pid or pid <= 0:
        return None
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TOKEN_QUERY = 0x0008
    TokenElevation = 20
    try:
        h = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return None
        try:
            tok = wintypes.HANDLE()
            if not ctypes.windll.advapi32.OpenProcessToken(
                    h, TOKEN_QUERY, ctypes.byref(tok)):
                return None
            try:
                elev = wintypes.DWORD()
                ok = ctypes.windll.advapi32.GetTokenInformation(
                    tok, TokenElevation, ctypes.byref(elev),
                    ctypes.sizeof(elev), ctypes.byref(wintypes.DWORD()))
                return bool(elev.value) if ok else None
            finally:
                ctypes.windll.kernel32.CloseHandle(tok)
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    except (OSError, AttributeError):
        return None


def _uipi_block_reason(pid: int, *, is_elevated: Optional[Callable[[int], Optional[bool]]] = None) -> str:
    """本程序权限低于目标进程时的可行动报错；不会拦则返回空串。

    UIPI：普通完整性进程向管理员进程窗口发合成输入（SendInput/mouse_event）
    会被 Windows 静默拦截——现象是点击无反应、模板匹配超时，极易误判成
    "UI 改版/坐标失效"。2026-10-20 实测：白荆游戏提权运行，普通进程点击全被吞，
    提权后同坐标点击立刻生效。

    `is_elevated` 由转发层传入（patch `ffr._process_is_elevated` 才能传导进来）。
    """
    probe = is_elevated or _process_is_elevated
    self_elev = probe(os.getpid())
    target_elev = probe(pid)
    if self_elev is False and target_elev is True:
        return (
            "目标程序正以管理员身份运行，而本程序是普通权限——Windows(UIPI) 会"
            "静默拦截所有合成点击（表现为点击无反应/匹配超时）。请用管理员身份"
            "重启本程序（start_gui_admin.bat / 00_START_HERE_GUI_ADMIN.bat）"
        )
    return ""


def _protected_pids() -> set:
    """当前进程及其祖先 PID——清理时绝不误杀自己所在的进程树。"""
    pids = set()
    try:
        proc = psutil.Process(os.getpid())
    except Exception:
        return pids
    while proc is not None:
        if proc.pid in pids:
            break
        pids.add(proc.pid)
        try:
            proc = proc.parent()
        except Exception:
            break
    return pids


def _iter_processes_by_exact_name(name: str) -> List[psutil.Process]:
    target = str(name or "").strip().lower()
    if not target:
        return []
    found: List[psutil.Process] = []
    for proc in psutil.process_iter(["name"]):
        try:
            proc_name = str(proc.info.get("name") or "").strip().lower()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if proc_name == target:
            found.append(proc)
    return found


def close_flow_processes(
    logger: logging.Logger,
    flow_key: str,
    pid: Optional[int] = None,
    process_names: Optional[List[str]] = None,
) -> None:
    """关闭流程相关进程：先按 PID 杀整棵进程树，再按进程名兜底清理残留。

    Electron 类应用（TRAE / MiniMax Code / WorkBuddy）常由启动器拉起子进程，
    只 terminate 启动 PID 会留下真实窗口进程，因此必须按 window_process_names 兜底。
    """
    from .process_supervisor import ProcessSupervisor

    protected = _protected_pids()

    if pid and int(pid) not in protected:
        try:
            ProcessSupervisor.safe_kill_process(int(pid), timeout=3)
            logger.info('[%s] 已关闭流程进程树 PID=%s', flow_key, pid)
        except Exception as exc:
            logger.warning('[%s] 关闭流程进程 PID=%s 失败: %s', flow_key, pid, exc)

    for name in process_names or []:
        for proc in _iter_processes_by_exact_name(name):
            if proc.pid in protected:
                logger.info('[%s] 跳过受保护进程 %s PID=%s（当前进程树）', flow_key, name, proc.pid)
                continue
            try:
                ProcessSupervisor.safe_kill_process(proc.pid, timeout=3)
                logger.info('[%s] 已清理残留进程 %s PID=%s', flow_key, name, proc.pid)
            except Exception as exc:
                logger.warning('[%s] 清理残留进程 %s PID=%s 失败: %s', flow_key, name, proc.pid, exc)


# ── 杂项原语（纯函数，无注入需求）────────────────────────────────────────────


def _switch_window_wait_sec(step: dict, timeout_sec: int) -> int:
    """切锚窗口等待秒数：默认 45s，步骤可用 switch_window_timeout_sec 放宽。

    上限仍是步骤自身的 timeout_sec——进程都等不到，就更不该无限等窗口。
    2026-12-08 鸣潮：切对 UE 客户端进程后窗口出现仍可能几十秒，旧的 45s 硬上限
    会让切锚静默失败、后续 OCR 继续对着启动器空扫。
    """
    configured = int(step.get("switch_window_timeout_sec", 45))
    return min(max(int(timeout_sec), 5), max(configured, 5))


def _process_name_of(pid: Optional[int]) -> str:
    """取窗口所属进程的进程名（小写）；取不到返回空串。"""
    if not pid:
        return ""
    try:
        return (psutil.Process(pid).name() or "").lower()
    except Exception:
        return ""


def _process_matches_filters(
    pid: Optional[int],
    process_names: Optional[List[str]] = None,
    launched_after: float = 0.0,
) -> bool:
    if not pid:
        return False

    names = {(name or "").strip().lower() for name in (process_names or []) if str(name).strip()}
    try:
        proc = psutil.Process(pid)
        if names and (proc.name() or "").lower() not in names:
            return False
        return not (launched_after and proc.create_time() < launched_after - 1)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


# ── 窗口选择/归属/恢复语义链（2026-12-26 二次拆出，依赖经 WinEnv 注入）──────────
# 与拆分前语义严格等价：所有对 win32 模块与 _window_rect/_window_title/_process_name_of
# 的访问都来自 env（runner 转发层调用时从 ffr 全局构建），套件的 patch 组合零改动可用。

# 多个游戏共用的启动器进程名：单靠进程名无法区分是哪个游戏的启动器，
# 必须再核对窗口标题才能确认归属。
# 2026-11-02 实锤：暖暖流程把鸣潮的启动器窗口（launcher_main.exe，标题='鸣潮'）
# 当成自己的接管了 → 把鸣潮的「进入游戏」当暖暖的点了，等 5 分钟暖暖游戏窗口
# 一直没出现。xstarter.exe 是叠纸/暖暖专属，不在此列（暖暖窗口进程=xstarter.exe）。
GENERIC_LAUNCHER_PROCESS_NAMES = frozenset({
    "launcher.exe",
    "launcher_main.exe",
    "client.exe",
    "game.exe",
    "start.exe",
    "update.exe",
    "krlauncher.exe",
})

# ── 流程主窗口的尺寸门槛（2026-11-17 薅羊毛实锤）────────────────────────────
# Qoder Desktop Pet（51×79 置顶小窗、长期占据前台）被「前台优先」的排序选中，
# 流程就在 51×79 区域里找「权益中心」模板——模板图比整个区域还大，重试 16 次
# 全败（日志原文 "needle dimension(s) exceed the haystack image or region
# dimensions"）。同批 TELEAGENT / AStudio 也报「目标窗口被遮挡约 100%」，根子
# 都是窗口选择被置顶小窗劫持。
# 阈值取 200×120：正常客户端主窗口（各 AI IDE / 游戏启动器）都远超；桌面宠物、
# 通知气泡、工具窗挡不住。小于阈值的窗口只在「没有更大候选」时才用（见
# _filter_flow_window_candidates），避免迷你模式应用直接没有候选而卡死。
MIN_FLOW_WINDOW_WIDTH = 200
MIN_FLOW_WINDOW_HEIGHT = 120


def _is_full_size_flow_window_impl(hwnd: int, *, env: WinEnv) -> bool:
    """是否够格当流程主窗口（过滤桌面宠物 / 通知气泡 / 工具窗）。"""
    rect = env.rect_fn(hwnd)
    if not rect:
        # 最小化窗口 _window_rect 返回 None，但它可 SW_RESTORE，仍是合格候选
        return True
    return rect[2] >= MIN_FLOW_WINDOW_WIDTH and rect[3] >= MIN_FLOW_WINDOW_HEIGHT


def _full_size(hwnd: int, env: WinEnv) -> bool:
    """尺寸门槛判定：有注入钩子走转发函数（承接 ffr._is_full_size_flow_window 的 patch）。"""
    fn = env.is_full_size_fn
    if fn is not None:
        return bool(fn(hwnd))
    return _is_full_size_flow_window_impl(hwnd, env=env)


def _matches_window_keywords_impl(hwnd: int, title_keywords: Optional[List[str]], *, env: WinEnv) -> bool:
    keywords = [str(k).lower() for k in (title_keywords or []) if str(k).strip()]
    if not keywords:
        return True
    title = env.title_fn(hwnd)
    return any(k in title for k in keywords)


def _is_window_owned_impl(
    pid: Optional[int],
    title_matched: bool,
    title_keywords: Optional[List[str]],
    *,
    env: WinEnv,
) -> bool:
    """窗口归属判定：通用启动器进程名 + 标题不命中本流程 → 不认这个窗口。

    2026-11-02 实锤：暖暖流程（title_keywords=['无限暖暖','Infinity Nikki']）
    把鸣潮启动器窗口（launcher_main.exe，标题='鸣潮'）当自己的接管了 →
    把鸣潮的「进入游戏」当暖暖的点了，等 5 分钟暖暖游戏窗口一直没出现。
    游戏专属进程名（如 xstarter.exe / X6Game-Win64-Shipping.exe）本身就是归属
    证据，不要求标题命中。
    """
    if not title_keywords or title_matched:
        return True
    return env.name_of_fn(pid) not in GENERIC_LAUNCHER_PROCESS_NAMES


def _filter_flow_window_candidates_impl(candidates: List[int], *, env: WinEnv) -> List[int]:
    """优先保留够尺寸的主窗口；全是小窗时原样返回（迷你模式应用仍需可用）。"""
    full_size = [hwnd for hwnd in candidates if _full_size(hwnd, env)]
    return full_size or list(candidates)


def _flow_window_sort_key_impl(
    hwnd: int,
    title_keywords: Optional[List[str]],
    foreground_hwnd: Optional[int],
    current_hwnd: Optional[int] = None,
    *,
    env: WinEnv,
):
    """流程窗口排序：标题关键词 > 面积 > 前台 > 既有句柄。

    面积必须排在前台之前——置顶的桌面宠物 / 小部件长期占据前台，若「前台优先」
    它会被稳定选中（2026-11-17 Qoder Desktop Pet 事故）。
    """
    return (
        1 if _matches_window_keywords_impl(hwnd, title_keywords, env=env) else 0,
        _window_area_impl(hwnd, rect_fn=env.rect_fn),
        1 if foreground_hwnd is not None and hwnd == foreground_hwnd else 0,
        1 if current_hwnd is not None and hwnd == current_hwnd else 0,
    )


def _find_window_by_pid_impl(pid: int, *, env: WinEnv) -> Optional[int]:
    """取进程内最像「主窗口」的可见顶层窗（够尺寸优先、面积大者优先）。

    2026-12-08 灵犀实锤：进程同时持有可见的 16×16 辅助壳窗
    （标题 com.cmcc.lingxi-assistant-siw）和真正主窗「灵犀AI助手」(1650×919)。
    旧实现取 EnumWindows 枚举到的**第一个**可见窗，Z 序恰好让壳窗排在前面 →
    锚到 16×16、OCR 防护按「被遮挡 100%」拒绝识别、失败取证只有 321 字节。
    按「够尺寸 + 面积」选主窗可避开这类托盘壳窗/设备变更窗。
    """
    candidates = _visible_windows_by_pid_impl(pid, gui=env.gui, proc=env.proc, rect_fn=env.rect_fn)
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda h: (
            1 if _full_size(h, env) else 0,
            _window_area_impl(h, rect_fn=env.rect_fn),
        ),
    )


def _choose_best_window_for_flow_impl(
    pid: int,
    title_keywords: Optional[List[str]] = None,
    current_hwnd: Optional[int] = None,
    *,
    env: WinEnv,
) -> Optional[int]:
    candidates = _visible_windows_by_pid_impl(pid, gui=env.gui, proc=env.proc, rect_fn=env.rect_fn)
    if not candidates:
        return None

    # 先按尺寸筛掉桌面宠物/通知气泡，再做标题关键词过滤：反过来的话，一个
    # 「标题含关键词的小窗」会把不含关键词的真正主窗口挤出候选（11-17 事故）。
    candidates = _filter_flow_window_candidates_impl(candidates, env=env)

    keyword_matched = [hwnd for hwnd in candidates if _matches_window_keywords_impl(hwnd, title_keywords, env=env)]
    if keyword_matched:
        candidates = keyword_matched

    foreground_hwnd = None
    try:
        foreground_hwnd = env.gui.GetForegroundWindow()
    except Exception:
        foreground_hwnd = None

    return max(
        candidates,
        key=lambda hwnd: _flow_window_sort_key_impl(hwnd, title_keywords, foreground_hwnd, current_hwnd, env=env),
    )


def _find_window_by_filters_impl(
    title_keywords: Optional[List[str]] = None,
    process_names: Optional[List[str]] = None,
    launched_after: float = 0.0,
    logger: Optional[logging.Logger] = None,
    *,
    env: WinEnv,
) -> Optional[Tuple[int, int]]:
    candidates: List[int] = []
    matches_filters = env.matches_filters_fn or _process_matches_filters
    owned = env.is_window_owned_fn or (
        lambda _pid, _title_matched, _title_keywords: _is_window_owned_impl(
            _pid, _title_matched, _title_keywords, env=env
        )
    )

    def callback(hwnd, _):
        if not env.gui.IsWindowVisible(hwnd):
            return
        if not env.rect_fn(hwnd):
            return
        pid = _window_pid_impl(hwnd, proc=env.proc)
        title_matched = _matches_window_keywords_impl(hwnd, title_keywords, env=env)

        if process_names and not matches_filters(pid, process_names, launched_after):
            return
        if launched_after and not process_names and not matches_filters(pid, None, launched_after):
            return
        if title_keywords and not process_names and not title_matched:
            return
        # 归属校验：进程名是"多游戏通用启动器名"时，窗口标题必须命中本流程的
        # title_keywords，否则一律不认（防止把别的游戏的启动器当自己的）。
        # 另外，标题不符且**不够尺寸**的窗也不能认：2026-12-08 灵犀实锤——用户把
        # 主窗关到托盘后，进程里只剩一个可见的 16×16 壳窗
        # （标题 com.cmcc.lingxi-assistant-siw，主窗「灵犀AI助手」1650×919 已隐藏），
        # 而 _filter_flow_window_candidates 在"全是小窗"时会原样回退，壳窗就被
        # 当成主界面接管：OCR 按「被遮挡 100%」拒绝识别，失败取证只有 321 字节。
        if (
            process_names
            and title_keywords
            and not title_matched
            and (
                not owned(pid, title_matched, title_keywords)
                or not _full_size(hwnd, env)
            )
        ):
            if logger:
                logger.warning(
                    '窗口归属不符已跳过: HWND=%s PID=%s 进程=%r 标题=%r 尺寸=%s （标题需命中 %s 且够主窗尺寸）',
                    hwnd,
                    pid,
                    env.name_of_fn(pid),
                    env.title_fn(hwnd),
                    env.rect_fn(hwnd),
                    list(title_keywords),
                )
            return
        candidates.append(hwnd)

    env.gui.EnumWindows(callback, None)
    if not candidates:
        return None

    # 同为「置顶小窗劫持」的防线：本函数按进程名/标题跨进程找窗口，候选里混入
    # 桌面宠物/通知气泡时会选中它（2026-11-17 与 _choose_best_window_for_flow
    # 同源事故）。过滤后空则回退原集合。
    candidates = _filter_flow_window_candidates_impl(candidates, env=env)
    if not candidates:
        return None

    foreground_hwnd = None
    try:
        foreground_hwnd = env.gui.GetForegroundWindow()
    except Exception:
        foreground_hwnd = None

    best_hwnd = max(
        candidates,
        key=lambda hwnd: _flow_window_sort_key_impl(hwnd, title_keywords, foreground_hwnd, env=env),
    )
    best_pid = _window_pid_impl(best_hwnd, proc=env.proc)
    if best_pid is None:
        return None
    return best_hwnd, best_pid


def _find_hidden_main_window_impl(pid: int, title_keywords: Optional[List[str]] = None, *, env: WinEnv) -> Optional[int]:
    """在进程内找「标题命中关键词、尺寸够主窗、但当前被隐藏」的顶层窗。

    2026-12-08 灵犀实锤：用户把主窗关到托盘后，进程只剩一个可见的 16×16 壳窗
    （com.cmcc.lingxi-assistant-siw），真正主窗「灵犀AI助手」(1650×919) 仍在、
    只是 IsWindowVisible=false。EnumWindows 能看到它，`_find_window_by_filters`
    却只认可见窗 → 永远接管壳窗。这里补一条「隐藏主窗可唤回」的路径。
    """
    if not pid:
        return None
    keywords = [str(k).lower() for k in (title_keywords or []) if str(k).strip()]
    if not keywords:
        return None
    best = None
    best_area = 0

    def callback(hwnd, _):
        nonlocal best, best_area
        try:
            if env.gui.IsWindowVisible(hwnd):
                return
            _, wpid = env.proc.GetWindowThreadProcessId(hwnd)
            if wpid != pid:
                return
            title = env.title_fn(hwnd)
            if not title or not any(k in title for k in keywords):
                return
            # 最小化窗口 rect 是 -32000 占位值（_window_rect 判 None），那种交给
            # _focus_window 的 SW_RESTORE 处理，不在这里挑。
            if not env.rect_fn(hwnd):
                return
            if not _full_size(hwnd, env):
                return
            area = _window_area_impl(hwnd, rect_fn=env.rect_fn)
            if area > best_area:
                best, best_area = hwnd, area
        except Exception:
            return

    try:
        env.gui.EnumWindows(callback, None)
    except Exception:
        return None
    return best


def _reveal_hidden_window_impl(hwnd: int, logger: logging.Logger, flow_key: str, *, env: WinEnv) -> bool:
    """把隐藏的主窗口唤回可见并置前，返回是否成功可见。

    只做 ShowWindow + SetForegroundWindow（不发送鼠标/键盘事件），失败不抛异常：
    唤不回就按既有失败出口走，不在这里伪造成功。
    """
    try:
        env.gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        try:
            env.gui.SetForegroundWindow(hwnd)
        except Exception as exc:
            logger.debug('[%s] 隐藏窗口 SetForegroundWindow 失败（恢复可见即可）: %s', flow_key, exc)
        if env.gui.IsWindowVisible(hwnd):
            logger.info(
                '[%s] 主窗口被收进托盘（HWND=%s），已唤回可见: 标题=%r 尺寸=%s', flow_key, hwnd, env.title_fn(hwnd), env.rect_fn(hwnd)
            )
            return True
        logger.warning('[%s] 唤回隐藏主窗口失败（仍不可见）HWND=%s', flow_key, hwnd)
        return False
    except Exception as exc:
        logger.warning('[%s] 唤回隐藏主窗口异常: %s', flow_key, exc)
        return False


def _refresh_flow_window_impl(
    pid: int,
    current_hwnd: Optional[int] = None,
    title_keywords: Optional[List[str]] = None,
    timeout: float = 0.0,
    *,
    env: WinEnv,
) -> Optional[int]:
    end = time.time() + max(0.0, float(timeout))
    latest = current_hwnd
    choose_best = env.choose_best_fn

    while True:
        if choose_best is not None:
            candidate = choose_best(pid, title_keywords, current_hwnd)
        else:
            candidate = _choose_best_window_for_flow_impl(
                pid,
                title_keywords=title_keywords,
                current_hwnd=current_hwnd,
                env=env,
            )
        if candidate:
            latest = candidate
            if current_hwnd is None or candidate != current_hwnd or timeout <= 0:
                return candidate

        if time.time() >= end:
            return latest
        time.sleep(0.2)


def _recover_flow_window_impl(
    pid: Optional[int],
    hwnd: Optional[int],
    title_keywords: Optional[List[str]],
    process_names: Optional[List[str]],
    logger: logging.Logger,
    flow_key: str,
    *,
    env: WinEnv,
) -> Tuple[Optional[int], Optional[int]]:
    """追踪的窗口句柄失效时，按流程声明的进程名/标题重新找一个能用的窗口。

    只在句柄**真的死了**时触发（不是最小化、不是窗口还在），
    避免把正常的窗口切换误判成故障。返回 (新 hwnd, 新 pid)；无需恢复时返回 (None, None)。
    """
    is_dead = env.is_dead_fn
    dead = is_dead(hwnd) if is_dead is not None else _window_is_dead_impl(hwnd, gui=env.gui)
    if not dead:
        return None, None
    if not process_names and not title_keywords:
        return None, None
    find_filters = env.find_window_by_filters_fn
    if find_filters is not None:
        alt = find_filters(
            title_keywords=title_keywords,
            process_names=process_names,
            launched_after=0.0,
            logger=logger,
        )
    else:
        alt = _find_window_by_filters_impl(
            title_keywords=title_keywords,
            process_names=process_names,
            launched_after=0.0,
            logger=logger,
            env=env,
        )
    if not alt or alt[0] == hwnd:
        return None, None
    logger.info(
        '[%s] 目标窗口已失效（HWND=%s），按进程名重新接管到 HWND=%s PID=%s', flow_key, hwnd, alt[0], alt[1]
    )
    return alt[0], alt[1]


def _follow_process_window_impl(
    logger: logging.Logger,
    flow_key: str,
    process_name: str,
    current_hwnd: Optional[int],
    *,
    env: WinEnv,
) -> Optional[Tuple[int, int]]:
    """等待期间目标进程（如游戏本体）自启时，返回它的 (hwnd, pid)；未出现返回 None。

    2026-12-03 异环 NTE_MONTHLY：步骤1 点「开始更新」后补丁秒级应用、游戏本体
    自启并全屏盖住启动器（11-04 配置注释即「更新完游戏自己起来」）。步骤2 锚在
    启动器窗口上 → 模板在游戏画面里永不命中、OCR 防护按「被遮挡 100%」拒绝
    识别，11-04 设计的「OCR 兜底命中游戏本体进入游戏」失效 → 20min×3 盲等
    失败（11-30~12-03 四天同型，12-02 失败取证图即干净的游戏登录页）。
    等待循环里每轮探测一次该进程，出现即把锚切到它的窗口——后续模板/OCR 都
    对着游戏窗口做，「进入游戏」直接可见。置顶/WGC 修复（2026-12-01）救不了
    这个场景：它们让被盖住的启动器可见，而该看的本就是前面的游戏窗口。
    """
    find_process = env.find_process_fn or _find_process_by_exact_name
    try:
        proc = find_process(process_name)
    except Exception:
        return None
    if not proc:
        return None
    hwnd = (
        env.find_window_by_pid_fn(proc.pid)
        if env.find_window_by_pid_fn is not None
        else _find_window_by_pid_impl(proc.pid, env=env)
    )
    if not hwnd or hwnd == current_hwnd:
        return None
    logger.info(
        '[%s] 等待期间目标进程已出现，窗口锚切换: %s PID=%s HWND=%s', flow_key, process_name, proc.pid, hwnd
    )
    return hwnd, proc.pid


def _window_wait_diagnostics_impl(
    pid: int,
    title_keywords: Optional[List[str]],
    process_names: Optional[List[str]],
    *,
    env: WinEnv,
) -> Dict[str, object]:
    """「未找到窗口」失败出口的诊断证据（2026-12-06 WoolFlow 五连败）。

    - 目标 pid 是否存活：死了=启动器交接/闪退；活着=窗口没出来或名称失配
    - 桌面现存「相似进程」：进程名与标题关键词互相包含者（排除配置内名称与
      python 自身）——直接暴露 WorkBuddy-app.exe 这类改名/双进程结构
    - 标题命中的可见窗口数：0 个说明窗口在托盘/最小化（-32000 矩形被
      _window_rect 排除，EnumWindows 层面根本进不了候选）
    只在失败路径调用一次，psutil 双枚举 + EnumWindows 开销 <100ms 可忽略。
    """
    pid_alive = False
    try:
        proc = psutil.Process(pid)
        pid_alive = proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except Exception:
        pid_alive = False

    configured = {str(n).strip().lower() for n in (process_names or []) if str(n).strip()}
    keywords = [
        str(k).strip().lower()
        for k in (title_keywords or [])
        if len(str(k).strip()) >= 4  # 过短关键词（如单字）会大面积误命中
    ]
    similar: List[str] = []
    if keywords:
        try:
            for proc in psutil.process_iter(["name"]):
                name = (proc.info.get("name") or "").strip()
                low = name.lower()
                if not low or low in configured or low.startswith("python"):
                    continue
                if any(k in low or low in k for k in keywords):
                    similar.append(f"{name}(pid={proc.pid})")
        except psutil.Error as exc:
            # 进程表枚举本身可能被权限拒绝（NoSuchProcess/AccessDenied 都是 psutil.Error）；
            # 相似进程只是诊断线索，缺了不影响 pid_alive / 窗口计数的结论。
            _LOGGER.debug("[窗口等待诊断] 相似进程枚举失败: %s", exc)
    similar = list(dict.fromkeys(similar))[:8]

    visible = 0

    def _count_visible(hwnd, _):
        nonlocal visible
        try:
            if env.gui.IsWindowVisible(hwnd) and _matches_window_keywords_impl(hwnd, title_keywords, env=env):
                visible += 1
        except Exception as exc:  # noqa: BLE001 - 单个窗口查询失败就跳过它
            # 窗口可能在这两条 win32 调用之间被销毁（GetWindowText 抛 pywintypes.error），
            # 枚举回调里绝不能抛：回调抛异常会让 EnumWindows 提前中断，后面的窗口不再计数，
            # 于是 visible 偏小、诊断结论不可信（只有第一个窗口就失败才会是 0）。
            _LOGGER.debug("[窗口等待诊断] 单窗口可见性判定失败 (hwnd=%s): %s", hwnd, exc)

    try:
        env.gui.EnumWindows(_count_visible, None)
    except Exception as exc:  # noqa: BLE001 - 枚举失败只影响诊断里的可见窗口数
        _LOGGER.debug("[窗口等待诊断] EnumWindows 枚举失败: %s", exc)

    hint = ""
    if similar and not pid_alive:
        hint = "（目标进程已退出且桌面有相似进程存活——疑似启动器把启动请求交给已有实例，属单实例交接）"
    elif similar and pid_alive:
        hint = "（目标进程存活但等不到窗口——进程名/窗口名可能与配置失配，或窗口在托盘/最小化）"
    return {
        "pid_alive": pid_alive,
        "similar_procs": similar,
        "visible_windows": visible,
        "hint": hint,
    }
