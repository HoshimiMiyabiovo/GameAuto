import contextlib
import contextlib
import ctypes
import glob
import importlib
import json
import logging
import math
import os
import random
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import psutil
import pyautogui
import win32gui
import win32api
import win32con
import win32process
from . import flow_vision as _flow_vision
from .flow_primitives import (
    FailSafeAborted,
    SCANCODE_VK_ALIASES as _SCANCODE_VK_ALIASES,
    expire_topmost_impl,
    focus_window_impl,
)
from .flow_config_schema import (
    BUILTIN_ACTIONS as _BUILTIN_ACTIONS,
    WOOL_FLOW_KEYS as _WOOL_FLOW_KEYS,
    errors as _config_errors,
    format_issues as _format_config_issues,
    validate_flow_config as _validate_flow_config,
    wool_required_verify_indices as _wool_required_verify_indices,
)
from .skip_signals import is_updating_skip
from ..settings.paths import BASE_DIR, CACHE_DIR, ensure_flow_config_path
from ..services.safe_log import safe_debug
from ..services.task_heartbeat_watchdog import beat_thread_heartbeat
from ..services.file_ownership import ensure_owner_full_control

# ── pyautogui fail-safe 全局关闭（2026-11-10 定案）─────────────────────
# pyautogui 的 FAILSAFE 把"鼠标顶到左上角 (0,0)"当紧急停止，但它的触发条件
# 是 `position() in FAILSAFE_POINTS`——只要鼠标**恰好**停在四角（被杀脚本停放、
# 用户点完启动按钮随手放角落、最大化窗口边框溢出把坐标 clamp 到 0）就误触发，
# 整个任务抛 FailSafeAborted 中断（11-10 12:15 Qoder 流程实锤）。
# 本项目自己有 watchdog 心跳 + GUI「停止」按钮 + stop_check 链路做真急停，
# 不需要这套"鼠标位置"急停。关掉即止，不再另加四角拒绝（贴边窗口的合法
# 角落点击不该被拦）。
pyautogui.FAILSAFE = False


Rect = Tuple[int, int, int, int]
_LOGGER = logging.getLogger("GameAutomation")

# ── 模板图缓存：已搬到 runtime/flow_vision.py（2026-11-30），此处保留同名转发 ──
# 为什么不直接 from ... import：调用方与测试都按 `foreground_flow_runner._xxx`
# 这个全局名访问/打桩，转发层让这条路径继续成立（详见 flow_vision 模块 docstring）。


def _get_cached_template(template_path: str) -> Optional[Any]:
    return _flow_vision._get_cached_template(template_path)


def _match_template_cv2_once(
    screenshot: Any,
    tpl: Any,
    confidences,
    use_color: bool = False,
) -> Optional[Tuple[int, int]]:
    return _flow_vision._match_template_cv2_once(screenshot, tpl, confidences, use_color=use_color)
TEXT_TEMPLATE_OCR_MEMORY: Dict[str, Tuple[str, ...]] = {
    "异环-进入游戏.png": ("进入游戏",),
    "异环-开始游戏.png": ("开始游戏",),
    "异环-开始更新.png": ("开始更新",),
    "异环-确定.png": ("开始", "确定"),
    "进入脱机.png": ("进入脱机",),
    "XM执行完毕.png": ("选择任务已执行完毕",),
    "XM运行中.png": ("停止", "运行中"),
    "XM开始.png": ("开始",),
    "XM登录.png": ("登录",),
    "CJ进入对战-2.png": ("一键刷任务",),
    "CJ进入对战-1.png": ("进入对战",),
    "CJ登录-2.png": ("登录",),
    "CJ登录-1.png": ("登录",),
    "CJ登陆成功.png": ("退出",),
    "白荆回廊-开始游戏.png": ("开始游戏",),
    "白银之城-开始游戏.png": ("开始游戏",),
    "trae-签到.png": ("签到",),
    "trae-签到弹窗.png": ("签到参与抽奖",),
    "trae-用户头像.png": ("用户",),
    "trae-积分入口.png": ("3,000", "积分"),
}


def _normalize_target_text_candidates(target_text: Any) -> List[str]:
    return _flow_vision._normalize_target_text_candidates(target_text)


def _template_has_ocr_memory(template_path: str) -> bool:
    basename = os.path.basename(template_path or "")
    return basename in TEXT_TEMPLATE_OCR_MEMORY


def _resolve_target_text_candidates(
    template_path: str,
    target_text: Any,
    fallback_text: str = "",
) -> List[str]:
    basename = os.path.basename(template_path or "")
    remembered = list(TEXT_TEMPLATE_OCR_MEMORY.get(basename, ()))
    configured = _normalize_target_text_candidates(target_text)
    fallback = _normalize_target_text_candidates(fallback_text)
    return _normalize_target_text_candidates(remembered + configured + fallback)


def _display_target_text(target_texts: Any, fallback_text: str = "") -> str:
    candidates = _normalize_target_text_candidates(target_texts)
    if not candidates and fallback_text:
        return fallback_text
    return " / ".join(candidates) if candidates else "未知目标"


def _describe_match_method(match_method: Optional[str]) -> str:
    labels = {
        "template": "模板",
        "ocr": "OCR",
        "template_screen": "全屏模板",
        "ocr_screen": "全屏OCR",
        "process": "进程",
    }
    return labels.get(match_method or "", match_method or "未知")


def _log_step_match(
    logger: logging.Logger,
    flow_key: str,
    step_no: int,
    step_name: str,
    target_label: str,
    match_method: Optional[str],
    center: Optional[Tuple[int, int]] = None,
    process_name: str = "",
):
    message = (
        f"[{flow_key}] 步骤{step_no}命中: {step_name} "
        f"[方式: {_describe_match_method(match_method)}] "
        f"[目标: \"{target_label}\"]"
    )
    if center:
        message += f" [坐标: ({center[0]}, {center[1]})]"
    elif process_name:
        message += f" [进程: {process_name}]"
    logger.info(message)


# 步骤级模板字段：加载时把相对路径锚到 <BASE_DIR>。与
# flow_config_schema.TEMPLATE_KEYS 保持同口径（那边负责"图不在就报红"，这边负责
# 真正锚定），新增模板字段两处一起改。
# marker_template(s) 是 2026-12-14 加游历任务标记时漏登记的两个字段。漏登记的代价
# 不是"匹配不上"而是"文件不存在"：路径原样留相对串 → 运行期按进程 CWD 解析 →
# 启动器把 CWD 定在仓库上一级时 os.path.exists 判否（2026-12-15 11:12 实机踩到，
# 同一天 9 次误报，模板通道一次没成功过）。
_STEP_TEMPLATE_KEYS: Tuple[str, ...] = (
    "template",
    "confirm_template",
    "confirm_templates",
    "shop_entry_template",
    "tab_template",
    "exit_marker_template",
    "marker_template",
    "marker_templates",
)
# 只按列表处理的字段：写成字符串时保持原样（不猜作者意图，也不把单值偷偷锚成绝对）
_STEP_TEMPLATE_LIST_KEYS = frozenset({"confirm_templates", "marker_templates"})


def _anchor_step_templates(step: Dict[str, Any]) -> Dict[str, Any]:
    """把**单个**步骤 dict 里的模板字段锚到项目根（相对 → 绝对，只动确实存在的文件）。

    单独抽成函数是因为**嵌套子步骤不在 `cfg["steps"]` 里**：`nshm_daily` 的
    `step.youli` 是一份游历子步骤配置，`_normalize_flow_paths` 扫顶层扫不到它，
    得由调用方（`nshm_daily._do_youli`）自己过一遍，否则子步骤里的
    `marker_templates` 仍是相对串，又回到按 CWD 解析的老路。

    只处理相对路径且项目内确实存在的文件；绝对路径与外部程序路径不动。
    """
    if not isinstance(step, dict):
        return step
    base = str(BASE_DIR)

    def _anchor(path: Any) -> Any:
        if isinstance(path, str) and path and not os.path.isabs(path):
            cand = os.path.join(base, path)
            if os.path.exists(cand):
                return cand
        return path

    for key in _STEP_TEMPLATE_KEYS:
        if key not in step:
            continue
        if key in _STEP_TEMPLATE_LIST_KEYS:
            values = step.get(key)
            if isinstance(values, list):
                step[key] = [_anchor(p) for p in values]
            continue
        step[key] = _anchor(step.get(key))
    for item in step.get("items", []) or []:
        if isinstance(item, dict) and "template" in item:
            item["template"] = _anchor(item.get("template"))
    for group in step.get("shop_groups", []) or []:
        if not isinstance(group, dict):
            continue
        if "tab_template" in group:
            group["tab_template"] = _anchor(group.get("tab_template"))
        if "tab_selected_template" in group:
            group["tab_selected_template"] = _anchor(group.get("tab_selected_template"))
        for item in group.get("items", []) or []:
            if isinstance(item, dict) and "template" in item:
                item["template"] = _anchor(item.get("template"))
    return step


def _normalize_flow_paths(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """把流程配置里的相对模板路径锚定到项目根目录，项目整体迁移不失效。

    覆盖（见 `_STEP_TEMPLATE_KEYS`）：step.template / confirm_template /
    confirm_templates / shop_entry_template / tab_template / exit_marker_template /
    marker_template / marker_templates，以及 step.items[].template、
    step.shop_groups[].tab_template / tab_selected_template / items[].template。

    **只走顶层 steps[]**：嵌套子步骤（如 `step.youli`）要调用方自己用
    `_anchor_step_templates` 过一遍。
    """
    for step in cfg.get("steps", []) if isinstance(cfg, dict) else []:
        _anchor_step_templates(step)
    return cfg


# 会被当成列表用的流程字段。手写 JSON 时容易把 Python repr
# 当字符串塞进去（如 "['a', 'b']"），此时按字符迭代会导致窗口永远匹配不上、
# 模板 scale 取到单个字符。加载时统一纠正，解析失败则保留原值。
_LIST_FLOW_FIELDS = (
    "window_title_keywords",
    "window_process_names",
    "match_scales",
    "match_confidences",
)


def _coerce_list_flow_fields(cfg: Dict[str, Any], flow_key: str = "") -> Dict[str, Any]:
    import ast

    if not isinstance(cfg, dict):
        return cfg
    for field in _LIST_FLOW_FIELDS:
        value = cfg.get(field)
        if isinstance(value, str):
            try:
                parsed = ast.literal_eval(value)
            except (SyntaxError, ValueError):
                parsed = None
            if isinstance(parsed, (list, tuple)):
                cfg[field] = list(parsed)
                logging.getLogger(__name__).warning(
                    '[%s] 配置字段 %s 是字符串，已按列表解析；请改成 JSON 数组写法', flow_key, field
                )
    return cfg


def _load_flow_config(flow_key: str) -> Optional[Dict[str, Any]]:
    path = ensure_flow_config_path()
    if not os.path.exists(path):
        logging.getLogger(__name__).warning('配置文件不存在: %s', path)
        return None
    with open(path, "r", encoding="utf-8") as f:
        all_cfg = json.load(f)
    cfg = all_cfg.get(flow_key)
    if cfg is None:
        logging.getLogger(__name__).info('未找到流程key: %s, 可用keys: %s', flow_key, list(all_cfg.keys()))
    else:
        cfg = _coerce_list_flow_fields(cfg, flow_key)
        cfg = _normalize_flow_paths(cfg)
    return cfg


def _read_flow_exe_override(flow_key: str) -> str:
    """读取 GUI 里配置的流程 exe 路径覆盖（app_config.json → flow_exe_paths）。"""
    if not flow_key:
        return ""
    try:
        from ..settings import manager as _cfg_manager
        # force=True：每次流程执行都读盘上的最新配置，外部/GUI 修改即时生效
        paths = _cfg_manager.load(force=True).get("flow_exe_paths") or {}
        return str(paths.get(flow_key) or "").strip()
    except Exception:
        return ""


def _resolve_shortcut_target(path: str) -> str:
    """把 .lnk 快捷方式解析成真实 exe 路径；解析不了返回原路径。

    2026-11-22 定案第一个入口是开始菜单快捷方式（商汤小浣熊.lnk）：
    `subprocess.Popen` 对 .lnk 直接抛 WinError 193（不是合法 Win32 程序），
    而且窗口/进程过滤要的是真实进程名，光留着 .lnk 名字对不上。解析成目标
    exe 后，启动、`window_process_names` 匹配、版本日志三处一次对齐。
    """
    if not path or not path.lower().endswith(".lnk"):
        return path
    try:
        import win32com.client  # 延迟导入：只有 .lnk 流程才需要 COM

        shell = win32com.client.Dispatch("WScript.Shell")
        target = str(shell.CreateShortcut(os.path.abspath(path)).TargetPath or "").strip()
        if target and os.path.exists(target):
            return target
    except Exception as exc:  # noqa: BLE001 - 解析失败退回原路径，由调用方报错
        _LOGGER.warning("解析快捷方式失败（%s）: %s", path, exc)
    return path


def _resolve_exe_path(cfg: Dict[str, Any], flow_key: str = "", logger: Optional[logging.Logger] = None) -> Optional[str]:
    """解析流程 exe 路径。

    顺序：exe_from_game（apps 里该游戏"本体"路径 _discovery.game_exe_path）
    → exe_from_official_launcher（apps 里该游戏的官方启动器，见下）
    → exe_from_app（apps 里该游戏的启动路径，GUI 可改）
    → flow_exe_paths 覆盖（独立程序如 MiniMax，GUI 可改，无默认值）
    → exe_path / exe_glob（flow_configs 遗留机制，其他流程仍在用）。

    exe_from_game 与 exe_from_app 分开的原因：原神的 apps.launcher 是 BetterGI（一条龙
    脚本），而每月流程需要直接启动游戏本体 YuanShen.exe；发现模块会把游戏本体路径写在
    _discovery.game_exe_path，这里直接复用，避免在 flow_configs 里硬编码绝对路径。

    exe_from_official_launcher（2026-12-03 蓝色星原）：**有些游戏本体不能直接拉**，
    必须经官方启动器走登录/更新/环境注入，直拉本体只会拉起一个空壳窗口就退出
    （AZUR_MONTHLY 实锤：直拉 AzurPromilia.exe 只跑到 renderer 初始化就
    `MJUnionSDK: game quitting`，从没进登录页）。此字段从 apps 配置里取游戏官方
    启动器路径，优先 `official_launcher`（显式字段），其次 `_discovery.official_launcher`；
    与 `launcher` 分开是因为蓝原的 `launcher` 是 ok-ap 脚本、原神是 BetterGI，
    都不能当官方启动器用。解析出启动器后流程还需一步点「启动游戏」（见 flow_configs
    的 `azur_launcher_start` 步骤）。
    """
    official_app = str(cfg.get("exe_from_official_launcher") or "").strip()
    if official_app:
        try:
            from ..settings import get_app_config
            app_cfg = get_app_config(official_app)
            launcher_path = str(
                app_cfg.get("official_launcher")
                or (app_cfg.get("_discovery") or {}).get("official_launcher")
                or ""
            ).strip()
        except Exception:
            launcher_path = ""
        if launcher_path and os.path.exists(launcher_path):
            return launcher_path
        if logger:
            logger.warning(
                '[%s] apps.%s.official_launcher 未配置或路径不存在（当前: %s），请先在「路径配置」页填写该游戏的官方启动器',
                flow_key,
                official_app,
                launcher_path or '空',
            )

    game_app = str(cfg.get("exe_from_game") or "").strip()
    if game_app:
        try:
            from ..settings import get_app_config
            game_path = str(
                (get_app_config(game_app).get("_discovery") or {}).get("game_exe_path") or ""
            ).strip()
        except Exception:
            game_path = ""
        if game_path and os.path.exists(game_path):
            return game_path
        if logger:
            logger.warning(
                '[%s] apps.%s._discovery.game_exe_path 未配置或路径不存在（当前: %s），请先在设置里重新发现该游戏本体路径',
                flow_key,
                game_app,
                game_path or '空',
            )

    app_key = str(cfg.get("exe_from_app") or "").strip()
    if app_key:
        try:
            from ..settings import get_app_config
            app_path = str(get_app_config(app_key).get("launcher") or "").strip()
        except Exception:
            app_path = ""
        if app_path and os.path.exists(app_path):
            return app_path
        if logger:
            logger.warning(
                '[%s] apps.%s.launcher 未配置或路径不存在（当前: %s），请在「路径配置」页填写该游戏程序路径',
                flow_key,
                app_key,
                app_path or '空',
            )
    override = _read_flow_exe_override(flow_key)
    if override:
        # 支持精确路径与通配符（如带版本号的程序名，自动取最新匹配）
        candidates = sorted(glob.glob(override), key=os.path.getmtime, reverse=True)
        if candidates:
            return candidates[0]
        if logger:
            logger.warning('[%s] GUI 配置的 exe 路径无效: %s', flow_key, override)
    if cfg.get("exe_path"):
        return cfg["exe_path"] if os.path.exists(cfg["exe_path"]) else None
    if cfg.get("exe_glob"):
        candidates = sorted(glob.glob(cfg["exe_glob"]), key=os.path.getmtime, reverse=True)
        return candidates[0] if candidates else None
    return None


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


def _find_window_by_pid(pid: int) -> Optional[int]:
    """取进程内最像「主窗口」的可见顶层窗（够尺寸优先、面积大者优先）。

    2026-12-08 灵犀实锤：进程同时持有可见的 16×16 辅助壳窗
    （标题 com.cmcc.lingxi-assistant-siw）和真正主窗「灵犀AI助手」(1650×919)。
    旧实现取 EnumWindows 枚举到的**第一个**可见窗，Z 序恰好让壳窗排在前面 →
    锚到 16×16、OCR 防护按「被遮挡 100%」拒绝识别、失败取证只有 321 字节。
    按「够尺寸 + 面积」选主窗可避开这类托盘壳窗/设备变更窗。
    """
    candidates = _visible_windows_by_pid(pid)
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda h: (1 if _is_full_size_flow_window(h) else 0, _window_area(h)),
    )


def _window_pid(hwnd: int) -> Optional[int]:
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return pid
    except Exception:
        return None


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


def _process_name_of(pid: Optional[int]) -> str:
    """取窗口所属进程的进程名（小写）；取不到返回空串。"""
    if not pid:
        return ""
    try:
        return (psutil.Process(pid).name() or "").lower()
    except Exception:
        return ""


def _is_window_owned(
    pid: Optional[int],
    title_matched: bool,
    title_keywords: Optional[List[str]],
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
    return _process_name_of(pid) not in GENERIC_LAUNCHER_PROCESS_NAMES


def _find_window_by_filters(
    title_keywords: Optional[List[str]] = None,
    process_names: Optional[List[str]] = None,
    launched_after: float = 0.0,
    logger: Optional[logging.Logger] = None,
) -> Optional[Tuple[int, int]]:
    candidates: List[int] = []

    def callback(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        if not _window_rect(hwnd):
            return
        pid = _window_pid(hwnd)
        title_matched = _matches_window_keywords(hwnd, title_keywords)

        if process_names and not _process_matches_filters(pid, process_names, launched_after):
            return
        if launched_after and not process_names and not _process_matches_filters(pid, None, launched_after):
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
        if process_names and title_keywords and not title_matched and (not _is_window_owned(pid, title_matched, title_keywords) \
                    or not _is_full_size_flow_window(hwnd)):
            if logger:
                logger.warning(
                    '窗口归属不符已跳过: HWND=%s PID=%s 进程=%r 标题=%r 尺寸=%s （标题需命中 %s 且够主窗尺寸）',
                    hwnd,
                    pid,
                    _process_name_of(pid),
                    _window_title(hwnd),
                    _window_rect(hwnd),
                    list(title_keywords),
                )
            return
        candidates.append(hwnd)

    win32gui.EnumWindows(callback, None)
    if not candidates:
        return None

    # 同为「置顶小窗劫持」的防线：本函数按进程名/标题跨进程找窗口，候选里混入
    # 桌面宠物/通知气泡时会选中它（2026-11-17 与 _choose_best_window_for_flow
    # 同源事故）。过滤后空则回退原集合。
    candidates = _filter_flow_window_candidates(candidates)
    if not candidates:
        return None

    foreground_hwnd = None
    try:
        foreground_hwnd = win32gui.GetForegroundWindow()
    except Exception:
        foreground_hwnd = None

    best_hwnd = max(
        candidates,
        key=lambda hwnd: _flow_window_sort_key(hwnd, title_keywords, foreground_hwnd),
    )
    best_pid = _window_pid(best_hwnd)
    if best_pid is None:
        return None
    return best_hwnd, best_pid


def _stop_requested(stop_check: Optional[Callable[[], bool]]) -> bool:
    """流程内统一的停止标志检查。stop_check 为 None 时永不停止（兼容旧调用方）。"""
    if stop_check is None:
        return False
    try:
        return bool(stop_check())
    except Exception:
        return False


def _heartbeat_beat() -> None:
    """任务线程心跳透传（2026-11-09 审计 P1-2，包内所有 run_flow 长等待循环调用）。

    execute_task 已把 watchdog.beat 挂进 thread-local（services.
    task_heartbeat_watchdog.set_thread_heartbeat），本函数每轮续命；run_flow
    全函数此前 0 处心跳，prelaunch/更新等待（本机实测 WuwaLauncher 3600s）
    超 600s 阈值会被看门狗误判卡死强杀（11-05 异环事故同族）。非任务线程
    （wool 后台等，未武装看门狗）为空操作。
    """
    beat_thread_heartbeat()


def _sleep_interruptible(
    seconds: float,
    stop_check: Optional[Callable[[], bool]] = None,
    step: float = 0.25,
) -> bool:
    """可被停止标志打断的睡眠。返回 False 表示期间收到了停止请求。

    用于替换流程启动阶段的长 time.sleep，使 GUI「停止」能在约 step 秒内生效，
    而不是等整个等待跑完（历史问题：45 秒窗口轮询期间点停止完全无响应）。
    """
    remaining = float(seconds)
    while remaining > 0:
        if _stop_requested(stop_check):
            return False
        _heartbeat_beat()
        time.sleep(min(step, remaining))
        remaining -= step
    return not _stop_requested(stop_check)


def _wait_window_by_pid(
    pid: int,
    timeout: int = 45,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Optional[int]:
    end = time.time() + timeout
    while time.time() < end:
        if _stop_requested(stop_check):
            return None
        _heartbeat_beat()
        hwnd = _find_window_by_pid(pid)
        if hwnd:
            return hwnd
        time.sleep(0.6)
    return None


def _switch_window_wait_sec(step: dict, timeout_sec: int) -> int:
    """切锚窗口等待秒数：默认 45s，步骤可用 switch_window_timeout_sec 放宽。

    上限仍是步骤自身的 timeout_sec——进程都等不到，就更不该无限等窗口。
    2026-12-08 鸣潮：切对 UE 客户端进程后窗口出现仍可能几十秒，旧的 45s 硬上限
    会让切锚静默失败、后续 OCR 继续对着启动器空扫。
    """
    configured = int(step.get("switch_window_timeout_sec", 45))
    return min(max(int(timeout_sec), 5), max(configured, 5))


def _wait_window_for_flow(
    pid: int,
    timeout: int = 45,
    title_keywords: Optional[List[str]] = None,
    process_names: Optional[List[str]] = None,
    launched_after: float = 0.0,
    logger: Optional[logging.Logger] = None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[Optional[int], Optional[int]]:
    end = time.time() + timeout
    while time.time() < end:
        if _stop_requested(stop_check):
            return None, None
        _heartbeat_beat()
        hwnd = _find_window_by_pid(pid)
        if hwnd:
            title_matched = _matches_window_keywords(hwnd, title_keywords)
            # 标题未命中的窗，只有「够主窗尺寸」时才按进程名接管。2026-12-08 灵犀：
            # 主窗缩到托盘后进程只剩一个 16×16 可见壳窗，旧逻辑无条件「按进程接管」
            # 就把它当主界面，OCR 按「被遮挡 100%」拒绝识别、取证图 321 字节。
            # 够尺寸的大窗仍按旧口径接管（WorkBuddy 双进程等改名场景不受影响）。
            if not title_keywords or title_matched or _is_full_size_flow_window(hwnd):
                if title_keywords and not title_matched and logger:
                    logger.warning(
                        '检测到进程窗口但标题未命中关键词，按进程接管: PID=%s HWND=%s 标题=%r', pid, hwnd, _window_title(hwnd)
                    )
                return hwnd, pid

        fallback = _find_window_by_filters(
            title_keywords=title_keywords,
            process_names=process_names,
            launched_after=launched_after,
            logger=logger,
        )
        if fallback:
            return fallback
        time.sleep(0.6)
    # 兜底：只找到陈旧窗口（如上轮失败残留的启动器，单实例新进程直接退出了）。
    # 不复用就会"每次都起新进程、每次都因 launched_after 错过"，无限未找到窗口。
    if not _stop_requested(stop_check) and (title_keywords or process_names):
        stale = _find_window_by_filters(
            title_keywords=title_keywords,
            process_names=process_names,
            launched_after=0.0,
            logger=logger,
        )
        if stale:
            if logger:
                logger.warning(
                    '未找到本轮新窗口，复用已存在的陈旧窗口 HWND=%s PID=%s', stale[0], stale[1]
                )
            return stale
    return None, None


def _window_rect(hwnd: int) -> Optional[Rect]:
    try:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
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


def _window_wait_diagnostics(
    pid: int,
    title_keywords: Optional[List[str]],
    process_names: Optional[List[str]],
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
            if win32gui.IsWindowVisible(hwnd) and _matches_window_keywords(hwnd, title_keywords):
                visible += 1
        except Exception as exc:  # noqa: BLE001 - 单个窗口查询失败就跳过它
            # 窗口可能在这两条 win32 调用之间被销毁（GetWindowText 抛 pywintypes.error），
            # 枚举回调里绝不能抛：回调抛异常会让 EnumWindows 提前中断，后面的窗口不再计数，
            # 于是 visible 偏小、诊断结论不可信（只有第一个窗口就失败才会是 0）。
            _LOGGER.debug("[窗口等待诊断] 单窗口可见性判定失败 (hwnd=%s): %s", hwnd, exc)

    try:
        win32gui.EnumWindows(_count_visible, None)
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


def _visible_windows_by_pid(pid: int) -> List[int]:
    found: List[int] = []

    def callback(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        _, wpid = win32process.GetWindowThreadProcessId(hwnd)
        if wpid != pid:
            return
        # 最小化窗口的 rect 是占位值（_window_rect 判为 None），但它仍是可还原的
        # 目标，不能因此丢掉，否则流程会重复拉起新实例。
        if _window_rect(hwnd) or win32gui.IsIconic(hwnd):
            found.append(hwnd)

    win32gui.EnumWindows(callback, None)
    return found


def _window_title(hwnd: int) -> str:
    try:
        return (win32gui.GetWindowText(hwnd) or "").strip().lower()
    except Exception:
        return ""


def _window_area(hwnd: int) -> int:
    rect = _window_rect(hwnd)
    if not rect:
        return 0
    return rect[2] * rect[3]


def _matches_window_keywords(hwnd: int, title_keywords: Optional[List[str]]) -> bool:
    keywords = [str(k).lower() for k in (title_keywords or []) if str(k).strip()]
    if not keywords:
        return True
    title = _window_title(hwnd)
    return any(k in title for k in keywords)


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


def _is_full_size_flow_window(hwnd: int) -> bool:
    """是否够格当流程主窗口（过滤桌面宠物 / 通知气泡 / 工具窗）。"""
    rect = _window_rect(hwnd)
    if not rect:
        # 最小化窗口 _window_rect 返回 None，但它可 SW_RESTORE，仍是合格候选
        return True
    return rect[2] >= MIN_FLOW_WINDOW_WIDTH and rect[3] >= MIN_FLOW_WINDOW_HEIGHT


def _filter_flow_window_candidates(candidates: List[int]) -> List[int]:
    """优先保留够尺寸的主窗口；全是小窗时原样返回（迷你模式应用仍需可用）。"""
    full_size = [hwnd for hwnd in candidates if _is_full_size_flow_window(hwnd)]
    return full_size or list(candidates)


def _flow_window_sort_key(
    hwnd: int,
    title_keywords: Optional[List[str]],
    foreground_hwnd: Optional[int],
    current_hwnd: Optional[int] = None,
):
    """流程窗口排序：标题关键词 > 面积 > 前台 > 既有句柄。

    面积必须排在前台之前——置顶的桌面宠物 / 小部件长期占据前台，若「前台优先」
    它会被稳定选中（2026-11-17 Qoder Desktop Pet 事故）。
    """
    return (
        1 if _matches_window_keywords(hwnd, title_keywords) else 0,
        _window_area(hwnd),
        1 if foreground_hwnd is not None and hwnd == foreground_hwnd else 0,
        1 if current_hwnd is not None and hwnd == current_hwnd else 0,
    )


def _find_hidden_main_window(
    pid: int,
    title_keywords: Optional[List[str]] = None,
) -> Optional[int]:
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
            if win32gui.IsWindowVisible(hwnd):
                return
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
            if wpid != pid:
                return
            title = _window_title(hwnd)
            if not title or not any(k in title for k in keywords):
                return
            # 最小化窗口 rect 是 -32000 占位值（_window_rect 判 None），那种交给
            # _focus_window 的 SW_RESTORE 处理，不在这里挑。
            if not _window_rect(hwnd):
                return
            if not _is_full_size_flow_window(hwnd):
                return
            area = _window_area(hwnd)
            if area > best_area:
                best, best_area = hwnd, area
        except Exception:
            return

    try:
        win32gui.EnumWindows(callback, None)
    except Exception:
        return None
    return best


def _reveal_hidden_window(hwnd: int, logger: logging.Logger, flow_key: str) -> bool:
    """把隐藏的主窗口唤回可见并置前，返回是否成功可见。

    只做 ShowWindow + SetForegroundWindow（不发送鼠标/键盘事件），失败不抛异常：
    唤不回就按既有失败出口走，不在这里伪造成功。
    """
    try:
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception as exc:
            logger.debug('[%s] 隐藏窗口 SetForegroundWindow 失败（恢复可见即可）: %s', flow_key, exc)
        if win32gui.IsWindowVisible(hwnd):
            logger.info(
                '[%s] 主窗口被收进托盘（HWND=%s），已唤回可见: 标题=%r 尺寸=%s', flow_key, hwnd, _window_title(hwnd), _window_rect(hwnd)
            )
            return True
        logger.warning('[%s] 唤回隐藏主窗口失败（仍不可见）HWND=%s', flow_key, hwnd)
        return False
    except Exception as exc:
        logger.warning('[%s] 唤回隐藏主窗口异常: %s', flow_key, exc)
        return False


def _choose_best_window_for_flow(
    pid: int,
    title_keywords: Optional[List[str]] = None,
    current_hwnd: Optional[int] = None,
) -> Optional[int]:
    candidates = _visible_windows_by_pid(pid)
    if not candidates:
        return None

    # 先按尺寸筛掉桌面宠物/通知气泡，再做标题关键词过滤：反过来的话，一个
    # 「标题含关键词的小窗」会把不含关键词的真正主窗口挤出候选（11-17 事故）。
    candidates = _filter_flow_window_candidates(candidates)

    keyword_matched = [hwnd for hwnd in candidates if _matches_window_keywords(hwnd, title_keywords)]
    if keyword_matched:
        candidates = keyword_matched

    foreground_hwnd = None
    try:
        foreground_hwnd = win32gui.GetForegroundWindow()
    except Exception:
        foreground_hwnd = None

    return max(
        candidates,
        key=lambda hwnd: _flow_window_sort_key(hwnd, title_keywords, foreground_hwnd, current_hwnd),
    )


def _refresh_flow_window(
    pid: int,
    current_hwnd: Optional[int] = None,
    title_keywords: Optional[List[str]] = None,
    timeout: float = 0.0,
) -> Optional[int]:
    end = time.time() + max(0.0, float(timeout))
    latest = current_hwnd

    while True:
        candidate = _choose_best_window_for_flow(
            pid,
            title_keywords=title_keywords,
            current_hwnd=current_hwnd,
        )
        if candidate:
            latest = candidate
            if current_hwnd is None or candidate != current_hwnd or timeout <= 0:
                return candidate

        if time.time() >= end:
            return latest
        time.sleep(0.2)


def _window_is_dead(hwnd: Optional[int]) -> bool:
    """窗口句柄是否已经失效（窗口被销毁了）。

    2026-11-04 实锤（异环 NTE_MONTHLY）：更新完游戏自己起来并重建了窗口，旧的
    HWND 直接失效，但流程还攥着它不放 → SetForegroundWindow 报「无效的窗口句柄
    (1400)」、OCR 扫 0 个区域（_ocr_scan 拒绝回退全屏）→ 一步空转 11 分钟。
    句柄真死时要重新按进程名找窗口，不能只按 pid 找（游戏窗口属于另一个进程）。
    """
    if not hwnd:
        return True
    try:
        return not win32gui.IsWindow(hwnd)
    except Exception:
        return True


def _recover_flow_window(
    pid: Optional[int],
    hwnd: Optional[int],
    title_keywords: Optional[List[str]],
    process_names: Optional[List[str]],
    logger: logging.Logger,
    flow_key: str,
) -> Tuple[Optional[int], Optional[int]]:
    """追踪的窗口句柄失效时，按流程声明的进程名/标题重新找一个能用的窗口。

    只在句柄**真的死了**时触发（不是最小化、不是窗口还在），
    避免把正常的窗口切换误判成故障。返回 (新 hwnd, 新 pid)；无需恢复时返回 (None, None)。
    """
    if not _window_is_dead(hwnd):
        return None, None
    if not process_names and not title_keywords:
        return None, None
    alt = _find_window_by_filters(
        title_keywords=title_keywords,
        process_names=process_names,
        launched_after=0.0,
        logger=logger,
    )
    if not alt or alt[0] == hwnd:
        return None, None
    logger.info(
        '[%s] 目标窗口已失效（HWND=%s），按进程名重新接管到 HWND=%s PID=%s', flow_key, hwnd, alt[0], alt[1]
    )
    return alt[0], alt[1]


def _follow_process_window(
    logger: logging.Logger,
    flow_key: str,
    process_name: str,
    current_hwnd: Optional[int],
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
    try:
        proc = _find_process_by_exact_name(process_name)
    except Exception:
        return None
    if not proc:
        return None
    hwnd = _find_window_by_pid(proc.pid)
    if not hwnd or hwnd == current_hwnd:
        return None
    logger.info(
        '[%s] 等待期间目标进程已出现，窗口锚切换: %s PID=%s HWND=%s', flow_key, process_name, proc.pid, hwnd
    )
    return hwnd, proc.pid


# 鸣潮官方启动器「启动器版本更新」模态框（2026-12-22 实锤）：与 launcher_main.exe
# 同 PID 的独立顶层窗（类名 krupdatereminderdlg），只有「退出 / 更新」两个按钮。
# 11-18 的 exact 修复只让步骤1 不点标题，但弹窗出现后没有任何步骤点它的「更新」
# 按钮——步骤1 隔着弹窗命中主窗按钮图并 confirm=none 默认成功，步骤2 起每 5s
# OCR 只扫到 20~29 个文本区域，永远等不到「进入游戏」，白等 3600s（12-22 卡
# 30 分钟后由人工提权点掉才解开）。在定位循环每轮先扫同 PID 模态框，命中即
# exact 点「更新」并等弹窗消失，再由既有的 _refresh_flow_window /
# _recover_flow_window 接管自更新后重建的启动器窗口。
_WUWA_LAUNCHER_MODAL_CLASS = "krupdatereminderdlg"
_WUWA_LAUNCHER_MODAL_TITLE = "启动器版本更新"

# 鸣潮游戏内热更补丁合成完成后的重启提示模态框（2026-12-26 #1051 实锤）：
# 客户端从「正在下载」进入「补丁合成进度100%」后，在游戏主窗口内弹出模态框
# 「提示 / 更新完成，游戏即将重启。 / 确认」（非独立顶层窗）。旧流程没有处理该
# 弹窗，ESC×12 全被弹窗吞掉并判失败。命中后 exact 点「确认」，等旧窗口销毁或
# 新进程窗口出现后按目标游戏进程名（避免误接管仍在后台的 launcher_main.exe）
# 重新接管窗口，交回当前步骤继续执行。
_WUWA_RESTART_MODAL_TEXTS = ("更新完成，游戏即将重启", "游戏即将重启")
_WUWA_RESTART_MODAL_CONFIRM_TEXTS = ("确认",)


def _window_class(hwnd: int) -> str:
    try:
        return (win32gui.GetClassName(hwnd) or "").strip().lower()
    except Exception:
        return ""


def _find_wuwa_launcher_update_modal(pid: Optional[int]) -> Optional[int]:
    """返回鸣潮启动器版本更新模态框的 HWND；无弹窗返回 None。"""
    if not pid:
        return None
    found: List[int] = []

    def callback(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and _window_pid(hwnd) == pid:
            cls = _window_class(hwnd)
            title = _window_title(hwnd)
            if _WUWA_LAUNCHER_MODAL_CLASS in cls or _WUWA_LAUNCHER_MODAL_TITLE in title:
                found.append(hwnd)
        return True

    try:
        win32gui.EnumWindows(callback, None)
    except Exception as exc:
        _LOGGER.debug("枚举启动器更新弹窗失败: %s", exc)
        return None
    return found[0] if found else None


def _handle_wuwa_launcher_update_modal(
    logger: logging.Logger,
    pid: Optional[int],
    flow_key: str,
    *,
    stop_check: Optional[Callable[[], bool]] = None,
    wait_sec: float = 30.0,
) -> bool:
    """处理鸣潮启动器版本更新模态框：exact 点「更新」并等弹窗消失。

    返回 True 表示本轮确实检测到弹窗（无论是否点成功）；False 表示无弹窗，
    调用方继续原步骤。OCR 必须用 exact：标题「启动器版本更新」也含「更新」，
    legacy 子串会先点标题（2026-11-18 #431 实锤）。
    """
    modal = _find_wuwa_launcher_update_modal(pid)
    if not modal:
        return False
    hit = _ocr_locate_labeled_in_window(
        logger, modal, ["更新"], min_confidence=0.7, match_mode="exact"
    )
    if not hit:
        logger.warning(
            "[%s] 检测到启动器版本更新弹窗 HWND=%s，但 OCR 未找到「更新」按钮（exact），不盲点",
            flow_key, modal,
        )
        return True
    _matched, center = hit
    if not _click_window_local(modal, center[0], center[1], clicks=1, background=False):
        logger.warning(
            "[%s] 启动器版本更新弹窗「更新」点击被防护闸拦下 HWND=%s，等待下轮重试",
            flow_key, modal,
        )
        return True
    logger.info(
        "[%s] 检测到启动器版本更新弹窗，已点击「更新」@ %s，等待启动器自更新重启",
        flow_key, center,
    )
    deadline = time.time() + max(0.0, wait_sec)
    while time.time() < deadline:
        if _stop_requested(stop_check):
            return True
        _heartbeat_beat()
        if not _find_wuwa_launcher_update_modal(pid):
            logger.info("[%s] 启动器版本更新弹窗已关闭，继续等待原步骤", flow_key)
            return True
        time.sleep(0.5)
    logger.warning("[%s] 启动器版本更新弹窗 %ss 后仍存在，继续下轮处理", flow_key, wait_sec)
    return True


def _find_restarted_process_window(
    target_name: str,
    *,
    old_hwnd: int,
    old_pid: Optional[int],
) -> Optional[Tuple[int, int]]:
    """查找重启后的目标进程主窗口；绝不返回已失效或原 old_hwnd。"""
    proc = _find_process_by_exact_name(target_name)
    if not proc:
        return None
    cand_hwnd = _find_window_by_pid(proc.pid)
    if not cand_hwnd or cand_hwnd == old_hwnd or _window_is_dead(cand_hwnd):
        return None
    if not _is_full_size_flow_window(cand_hwnd):
        return None
    if proc.pid == old_pid and not _window_is_dead(old_hwnd):
        return None
    return cand_hwnd, proc.pid


def _wait_restarted_process_window(
    logger: logging.Logger,
    flow_key: str,
    *,
    old_hwnd: int,
    old_pid: Optional[int],
    process_name: str,
    exit_wait_sec: float = 45.0,
    restart_wait_sec: float = 180.0,
    settle_sec: float = 2.0,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Optional[Tuple[int, int]]:
    """等待游戏重启并按目标进程名重新接管主窗口，返回 (新 hwnd, 新 pid) 或 None。

    为什么不直接调 _recover_flow_window：WUWA_VERSION_SHOP 的
    window_process_names 不含 Client-Win64-Shipping.exe，却包含仍在后台存活的
    launcher_main.exe，直接按流程级进程清单找会误接管启动器。
    """
    target_name = (process_name or "").strip() or _process_name_of(old_pid)
    if not target_name:
        logger.warning(
            "[%s] 游戏重启后无法确定目标进程名（old_pid=%s），放弃自动接管",
            flow_key, old_pid,
        )
        return None

    started_ts = time.time()
    overall_deadline = started_ts + max(0.0, float(restart_wait_sec))
    exit_deadline = min(overall_deadline, started_ts + max(0.0, float(exit_wait_sec)))

    old_closed = _window_is_dead(old_hwnd)
    while not old_closed and time.time() < exit_deadline:
        if _stop_requested(stop_check):
            return None
        _heartbeat_beat()
        # 少数客户端会先拉起新 PID 主窗再关旧窗：优先接管新 PID 窗口。
        restarted = _find_restarted_process_window(
            target_name, old_hwnd=old_hwnd, old_pid=old_pid
        )
        if restarted and restarted[1] != old_pid:
            new_hwnd, new_pid = restarted
            if settle_sec > 0 and not _sleep_interruptible(settle_sec, stop_check):
                return None
            final_hwnd = _find_window_by_pid(new_pid) or new_hwnd
            if not _window_is_dead(final_hwnd):
                logger.info(
                    "[%s] 游戏重启完成（新进程先起），已接管窗口: %s PID=%s -> %s HWND=%s -> %s",
                    flow_key, target_name, old_pid, new_pid, old_hwnd, final_hwnd,
                )
                return final_hwnd, new_pid
        if _window_is_dead(old_hwnd):
            old_closed = True
            logger.info(
                "[%s] 游戏旧窗口已关闭 HWND=%s，等待 %s 重启",
                flow_key, old_hwnd, target_name,
            )
            break
        time.sleep(0.5)

    if not old_closed:
        logger.warning(
            "[%s] 点击「确认」后 %.0fs 旧窗口 HWND=%s 仍未关闭，继续下轮处理",
            flow_key, exit_wait_sec, old_hwnd,
        )
        return None

    while time.time() < overall_deadline:
        if _stop_requested(stop_check):
            return None
        _heartbeat_beat()
        restarted = _find_restarted_process_window(
            target_name, old_hwnd=old_hwnd, old_pid=old_pid
        )
        if restarted:
            new_hwnd, new_pid = restarted
            if settle_sec > 0 and not _sleep_interruptible(settle_sec, stop_check):
                return None
            # 避开 UE 启动瞬间的闪屏窗口：settle 后再按主窗策略取一次。
            final_hwnd = _find_window_by_pid(new_pid) or new_hwnd
            if final_hwnd and not _window_is_dead(final_hwnd):
                logger.info(
                    "[%s] 游戏重启完成，已重新接管窗口: %s PID=%s -> %s HWND=%s -> %s",
                    flow_key, target_name, old_pid, new_pid, old_hwnd, final_hwnd,
                )
                return final_hwnd, new_pid
        time.sleep(0.5)

    logger.warning(
        "[%s] 等待 %s 重启窗口超时（%.0fs，old_hwnd=%s old_pid=%s）",
        flow_key, target_name, restart_wait_sec, old_hwnd, old_pid,
    )
    return None


def _handle_wuwa_game_restart_modal(
    logger: logging.Logger,
    hwnd: int,
    pid: Optional[int],
    flow_key: str,
    *,
    restart_process_name: str = "",
    stop_check: Optional[Callable[[], bool]] = None,
    exit_wait_sec: float = 45.0,
    restart_wait_sec: float = 180.0,
    settle_sec: float = 2.0,
) -> Tuple[bool, int, Optional[int], bool]:
    """处理鸣潮游戏内「更新完成，游戏即将重启。」模态框。

    返回 (是否检测到弹窗, 最新 hwnd, 最新 pid, 是否已完成重启接管)。
    启动器窗口（GENERIC_LAUNCHER_PROCESS_NAMES）直接跳过，避免在登录前
    误扫启动器新闻文案。
    """
    proc_name = _process_name_of(pid)
    if proc_name and proc_name in GENERIC_LAUNCHER_PROCESS_NAMES:
        return False, hwnd, pid, False
    if not hwnd or _window_is_dead(hwnd):
        return False, hwnd, pid, False
    prompt_hit = _ocr_locate_in_window(
        logger, hwnd, list(_WUWA_RESTART_MODAL_TEXTS), min_confidence=0.7
    )
    if not prompt_hit:
        return False, hwnd, pid, False

    confirm_hit = _ocr_locate_labeled_in_window(
        logger,
        hwnd,
        list(_WUWA_RESTART_MODAL_CONFIRM_TEXTS),
        min_confidence=0.7,
        match_mode="exact",
    )
    if not confirm_hit:
        logger.warning(
            "[%s] 检测到游戏重启提示弹窗 HWND=%s，但 OCR 未找到「确认」按钮（exact），不盲点",
            flow_key, hwnd,
        )
        return True, hwnd, pid, False

    _matched, center = confirm_hit
    if not _click_window_local(hwnd, center[0], center[1], clicks=1, background=False):
        logger.warning(
            "[%s] 游戏重启提示弹窗「确认」点击被防护闸拦下 HWND=%s，等待下轮重试",
            flow_key, hwnd,
        )
        return True, hwnd, pid, False

    logger.info(
        "[%s] 检测到游戏重启提示弹窗，已点击「确认」@ %s，等待游戏重启并重新接管窗口",
        flow_key, center,
    )
    restarted = _wait_restarted_process_window(
        logger,
        flow_key,
        old_hwnd=hwnd,
        old_pid=pid,
        process_name=restart_process_name or proc_name,
        exit_wait_sec=exit_wait_sec,
        restart_wait_sec=restart_wait_sec,
        settle_sec=settle_sec,
        stop_check=stop_check,
    )
    if not restarted:
        return True, hwnd, pid, False
    return True, restarted[0], restarted[1], True


# 置顶租约：SetWindowPos(TOPMOST) 后不立刻取消——OCR/点击发生在之后
# 0.5~1s 内，取消太早会被遮挡窗口重新盖住（2026-12-01 NTE_MONTHLY：启动器
# 被遮挡 100% 时 OCR 防护一直拒绝，流程空转 20 分钟/次）。等待循环每轮调用
# _focus_window 会续租；停止调用后 _TOPMOST_LEASE_SEC 秒自动取消，避免窗口
# 永久 topmost 挡住其他窗口。
# 置顶租约与前台唤醒状态已下沉至 runtime.flow_primitives；此处转发本模块的
# win32gui / win32api 全局引用，兼容测试对 ffr.win32gui / ffr._focus_window 的打桩。
def _expire_topmost(hwnd: int) -> None:
    expire_topmost_impl(hwnd, gui=win32gui)


def _focus_window(hwnd: int) -> None:
    focus_window_impl(hwnd, gui=win32gui, api=win32api)


def _scancode_vk(key: str) -> int:
    """按键名 → 虚拟键码（press_key_scancode 与需要 down/up 原语的调用方共用）。"""
    k = str(key).strip().lower()
    vk = _SCANCODE_VK_ALIASES.get(k)
    if vk is None and len(k) == 1 and k.isalnum():
        vk = ord(k.upper())
    if vk is None:
        raise ValueError(f"无法把按键 {key!r} 映射成虚拟键码")
    return vk


# 游戏内按键的按住时长：瞬时虚拟键事件会被 Unity/UE 一帧漏掉。
SCANCODE_KEY_HOLD_SEC = 0.15


def press_key_scancode(key: str, hold_sec: float = SCANCODE_KEY_HOLD_SEC) -> None:
    """发带硬件扫描码的按键事件；游戏内 UI 只认这个。

    2026-11-05 绝区零实机逐项对比：双方提权、UIPI 无阻碍、前台窗口就是游戏时，
    `pyautogui.press` / `keyDown` 的 ESC、F3 完全无效，只有
    `win32api.keybd_event(vk, MapVirtualKey(vk))` 按住 0.15s 才被 Unity 接收
    （见 `monthly_exchange._press_escape`）。绝区零是 Unity；**无限暖暖是 UE5**，
    L/H/ESC 也统一到这里只是加固，**不能据此解释暖暖日历打不开**：
    11-01 用 `pyautogui.press('l')` 第 2 下就打开了日历，真正的退化在
    `nikki_calendar._open_calendar` 的尝试顺序与顶栏连读图标坐标。
    finally 保证异常时也松开键。
    """
    vk = _scancode_vk(key)
    scan = win32api.MapVirtualKey(vk, 0)
    try:
        win32api.keybd_event(vk, scan, 0, 0)
        time.sleep(max(0.0, hold_sec))
    finally:
        win32api.keybd_event(vk, scan, win32con.KEYEVENTF_KEYUP, 0)


_MODIFIER_VKS = (
    win32con.VK_MENU,      # Alt
    win32con.VK_CONTROL,
    win32con.VK_SHIFT,
    win32con.VK_LWIN,
    win32con.VK_RWIN,
)


def _release_modifier_keys():
    """点击前抬起 Alt/Ctrl/Shift/Win。

    流程中途被停止、键位类步骤异常退出时，修饰键可能停在按下状态；
    此时游戏/启动器会把鼠标点击当成组合键操作，表现为"点了没反应"。
    对没按下的键发送 keyup 无副作用（2026-11-03 ZZZ 标题页点击无反应排查）。
    """
    try:
        for vk in _MODIFIER_VKS:
            win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
    except Exception as exc:  # 输入/权限异常不应影响点击本身
        _LOGGER.debug("[窗口] 释放修饰键失败: %s", exc)


def _resolve_background_click(step: Dict, cfg: Dict, attempt: int) -> bool:
    """决定本次点击用前台 pyautogui 还是后台 PostMessage。

    - background_click：显式指定基线方式（ok-script/OneDragon 对游戏多用后台）；
    - click_fallback：同一元素点击确认失败后，下一次自动换另一种方式。
      前台点击会被覆盖在游戏上的其他窗口吞掉，后台 PostMessage 又可能被
      某些游戏忽略，交替尝试比死磕一种更有效。
    """
    base = bool(step.get("background_click", cfg.get("background_click", False)))
    if attempt > 0 and bool(step.get("click_fallback", cfg.get("click_fallback", False))):
        return not base
    return base


def _window_available_for_ocr(hwnd: int) -> bool:
    """窗口当前能否被 OCR 取到有效区域（最小化/句柄失效/尺寸为 0 → False）。

    实现已搬到 `runtime/flow_vision.py`（2026-11-30），此处只做转发；
    保留 runner 侧的 `not _window_available_for_ocr(hwnd)` 接线不被测试断言打断。
    """
    return _flow_vision._window_available_for_ocr(hwnd)


def _locate_template_on_screen(
    template_path: str,
    region: Tuple[int, int, int, int],
    scales,
    confidences,
    throttle_sec: float = 0.1,
    use_color: bool = False,
) -> Optional[Tuple[int, int]]:
    """全屏区域内模板定位（返回屏幕坐标）。

    **刻意留在 runner 而非 flow_vision**：它要走 `_get_cached_template` 与
    `_match_template_cv2_once` 的 runner 全局名，测试对这两个名字的打桩才生效
    （见 flow_vision 模块 docstring 的兼容契约）。
    """
    # 调用方漏传 scales/confidences（None）时按默认参数继续匹配，绝不让
    # `for scale in scales` 抛 TypeError 被外层吞成「未命中」（2026-12-17 游历）。
    scales = _flow_vision._normalize_match_scales(scales)
    confidences = _flow_vision._normalize_match_confidences(confidences)
    tpl0 = _get_cached_template(template_path)
    if tpl0 is None:
        return None

    # 单次截图复用于全部 scale/conf 组合（抄 ok-script frame 复用，避免每次都全屏截图）
    try:
        screenshot = pyautogui.screenshot(region=region)
    except OSError:
        return None
    except Exception:
        screenshot = None
    if screenshot is None:
        return None
    last_error: Optional[Exception] = None
    for scale in scales:
        tpl = tpl0
        if scale != 1.0:
            nw = max(8, int(tpl0.width * scale))
            nh = max(8, int(tpl0.height * scale))
            try:
                tpl = tpl0.resize((nw, nh))
            except Exception:
                continue
        # 优先 cv2 单次匹配（返回截图内坐标，需加 region 偏移回屏幕坐标）
        pt = _match_template_cv2_once(screenshot, tpl, confidences, use_color=use_color)
        if pt:
            return int(pt[0] + region[0]), int(pt[1] + region[1])
        if use_color:
            continue   # pyautogui.locate 内部只认灰度，彩色模式下别拿它兜底
        for conf in confidences:
            try:
                box = pyautogui.locate(tpl, screenshot, confidence=float(conf))
                if box:
                    return int(box.left + box.width / 2 + region[0]), int(box.top + box.height / 2 + region[1])
            except Exception:
                try:
                    box = pyautogui.locate(tpl, screenshot)
                    if box:
                        return int(box.left + box.width / 2 + region[0]), int(box.top + box.height / 2 + region[1])
                except Exception as exc:
                    last_error = exc
            time.sleep(throttle_sec)
    # 每次调用只在整轮 scale/conf 都失败后打一条：原实现按组合逐条打，
    # 一轮刷 9 行且异常 message 常为空，日志看不出是哪个模板（2026-11-03 实盘）。
    _LOGGER.debug(
        "[模板] 屏幕定位失败: %s region=%s%s",
        os.path.basename(template_path) or template_path,
        region,
        f" ({type(last_error).__name__}: {last_error})" if last_error else "",
    )
    return None


def _locate_template_in_window(  # noqa: C901
    hwnd: int,
    template_path: str,
    scales,
    confidences,
    use_color: bool = False,
    local_region: Optional[Tuple[float, float, float, float]] = None,
) -> Optional[Tuple[int, int]]:
    """窗口内模板定位（返回窗口局部坐标）。

    local_region：可选的窗口比例框 (x0,y0,x1,y1)，只在该子区域内匹配。
    为什么需要（2026-12-10 TRAE #745/#749）：× 这类十几像素的小图标全窗
    搜索会撞上同形图标（顶栏关闭钮、别的弹窗的 ×），必须用区域限定把
    「识别范围」和「出现范围」绑死。比例框与 overlay_guard.band 同口径，
    浮窗/弹窗在不同窗口尺寸下仍在同一角落。

    **刻意留在 runner**：它要调 runner 全局名的 `_window_rect` 与
    `_locate_template_on_screen`，`mock.patch.object(ffr, ...)` 打桩才生效。
    """
    scales = _flow_vision._normalize_match_scales(scales)
    confidences = _flow_vision._normalize_match_confidences(confidences)
    if not os.path.exists(template_path):
        return None
    rect = _window_rect(hwnd)
    if not rect:
        return None
    left, top, w, h = rect
    region = (left, top, w, h)
    if local_region:
        try:
            x0, y0, x1, y1 = (float(v) for v in local_region)
        except (TypeError, ValueError):
            local_region = None
        else:
            if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
                local_region = None
    if local_region:
        x0, y0, x1, y1 = local_region
        l2 = left + int(w * x0)
        t2 = top + int(h * y0)
        w2 = min(int(w * (x1 - x0)), left + w - l2)
        h2 = min(int(h * (y1 - y0)), top + h - t2)
        region = (l2, t2, max(8, w2), max(8, h2))
    ox, oy = region[0] - left, region[1] - top

    # 先直接在屏幕区域中匹配，避免局部截图与后续点击坐标换算产生偏差。
    try:
        screen_center = _locate_template_on_screen(
            template_path, region, scales, confidences, use_color=use_color,
        )
    except OSError:
        # 桌面临时不可用（锁屏/RDP/窗口刚关闭），视为未命中而非崩溃
        return None
    except Exception as exc:
        # 不再静默吞异常：至少留 debug 线索，避免把真正的调用错误当成「未命中」。
        _LOGGER.debug("[模板] 整屏定位异常: %s", exc)
        screen_center = None
    if screen_center:
        return screen_center[0] - left, screen_center[1] - top

    try:
        screenshot = pyautogui.screenshot(region=region)
    except OSError:
        return None
    tpl0 = _get_cached_template(template_path)
    if tpl0 is None:
        return None
    for scale in scales:
        tpl = tpl0
        if scale != 1.0:
            nw = max(8, int(tpl0.width * scale))
            nh = max(8, int(tpl0.height * scale))
            tpl = tpl0.resize((nw, nh))
        pt = _match_template_cv2_once(screenshot, tpl, confidences, use_color=use_color)
        if pt:
            return pt[0] + ox, pt[1] + oy
        if use_color:
            continue   # pyautogui.locate 只认灰度，彩色模式别用它兜底
        for conf in confidences:
            box = None
            try:
                box = pyautogui.locate(tpl, screenshot, confidence=float(conf))
            except Exception:
                try:
                    box = pyautogui.locate(tpl, screenshot)
                except Exception:
                    box = None
            if box:
                return (
                    int(box.left + box.width / 2) + ox,
                    int(box.top + box.height / 2) + oy,
                )
    return None


def _ocr_locate_labeled_in_window(
    logger: logging.Logger,
    hwnd: Optional[int],
    target_text: Any,
    min_confidence: float = 0.5,
    search_region: Optional[Tuple[int, int, int, int]] = None,
    exclude_texts: Optional[List[str]] = None,
    match_mode: Optional[str] = None,
    anchor: Any = None,
    near: Optional[Dict] = None,
    ambiguous_action: str = "warn",
    debug_tag: Optional[str] = None,
    save_debug: bool = False,
    engine: Optional[object] = None,
) -> Optional[Tuple[str, Tuple[int, int]]]:
    """
    使用OCR在窗口中定位目标文字，并返回命中的候选词（_ocr_locate_in_window 的带标签版）。
    返回 (命中的候选词, 窗口局部坐标) 或 None。

    实现已搬到 `runtime/flow_vision.py`（2026-11-30）。此处转发时**注入 runner 的
    `_window_rect` 与 `_normalize_target_text_candidates`**，让测试对这些名字的打桩
    继续生效（见 flow_vision 模块 docstring 的兼容契约）。
    """
    return _flow_vision._ocr_locate_labeled_in_window(
        logger,
        hwnd,
        target_text,
        min_confidence=min_confidence,
        search_region=search_region,
        exclude_texts=exclude_texts,
        match_mode=match_mode,
        anchor=anchor,
        near=near,
        ambiguous_action=ambiguous_action,
        debug_tag=debug_tag,
        save_debug=save_debug,
        engine=engine,
        window_rect_fn=_window_rect,
        normalize_texts_fn=_normalize_target_text_candidates,
    )


def _ocr_locate_in_window(
    logger: logging.Logger,
    hwnd: Optional[int],
    target_text: Any,
    min_confidence: float = 0.5,
    search_region: Optional[Tuple[int, int, int, int]] = None,
    exclude_texts: Optional[List[str]] = None,
    match_mode: Optional[str] = None,
    anchor: Any = None,
    near: Optional[Dict] = None,
    ambiguous_action: str = "warn",
    debug_tag: Optional[str] = None,
    save_debug: bool = False,
    engine: Optional[object] = None,
) -> Optional[Tuple[int, int]]:
    """
    使用OCR在窗口中定位目标文字（备选方案），返回窗口局部坐标或 None。
    实现已搬到 `runtime/flow_vision.py`（2026-11-30），此处转发并注入 runner 依赖。
    """
    return _flow_vision._ocr_locate_in_window(
        logger,
        hwnd,
        target_text,
        min_confidence=min_confidence,
        search_region=search_region,
        exclude_texts=exclude_texts,
        match_mode=match_mode,
        anchor=anchor,
        near=near,
        ambiguous_action=ambiguous_action,
        debug_tag=debug_tag,
        save_debug=save_debug,
        engine=engine,
        window_rect_fn=_window_rect,
        normalize_texts_fn=_normalize_target_text_candidates,
    )


def _template_hit_corroborated(
    logger: logging.Logger,
    hwnd: Optional[int],
    center: Tuple[int, int],
    gate: Any,
    near_frac: Optional[float],
) -> bool:
    """模板命中点附近是否真的看得到页面特征文字（同页误命中防护，2026-12-02 ZZZ）。

    `template_require_texts` 只回答「这页有没有这个词」，同页多卡片的界面拦不住：
    12-01 09:08 与 12-02 00:17 两次 `绝区零-后勤商店入口.png` 都在手机菜单里误命中
    右侧 (1629,770)，而「后勤商店」文字就写在正确卡片 (1301,623) 上——页面是对的，
    控件是错的，页面级校验照样放行。

    配上 `template_require_near`（容差按窗口高度比例，换分辨率/DSR 不失效）后，
    特征文字必须落在模板命中点 ±near_frac×窗高 内，否则丢弃模板命中、改走 OCR。
    未配置 / 取不到窗口尺寸 / 特征命中点不成形 → 放行，保持旧的页面级语义
    （WorkBuddy 的「Buddy加油站」是页标题，本来就离按钮很远）。
    """
    if near_frac is None:
        return True
    rect = _window_rect(hwnd)
    if not rect:
        return True
    try:
        limit = float(near_frac) * int(rect[3])
        feature_center = gate[1]
        offset = max(
            abs(int(feature_center[0]) - int(center[0])),
            abs(int(feature_center[1]) - int(center[1])),
        )
    except (TypeError, ValueError, IndexError, KeyError):
        return True
    if offset <= limit:
        return True
    logger.warning(
        '模板命中 @ %s 与页面特征命中 @ %s 相距 %spx，超出容差 %spx（页面对、控件错），丢弃本次模板命中，改走 OCR 判定',
        center,
        tuple(feature_center),
        offset,
        int(limit),
    )
    return False


def _locate_with_ocr_fallback(
    logger: logging.Logger,
    hwnd: int,
    template_path: str,
    target_text: Any,
    scales,
    confidences,
    enable_ocr: bool = True,
    local_region: Optional[Tuple[int, int, int, int]] = None,
    exclude_texts: Optional[List[str]] = None,
    match_mode: Optional[str] = None,
    anchor: Any = None,
    near: Optional[Dict] = None,
    ambiguous_action: str = "warn",
    debug_tag: Optional[str] = None,
    save_debug: bool = False,
    dismiss_texts: Optional[List[str]] = None,
    engine: Optional[object] = None,
    require_template_texts: Optional[List[str]] = None,
    require_template_near_frac: Optional[float] = None,
) -> Tuple[Optional[Tuple[int, int]], str]:
    """
    模板匹配+OCR联合定位。
    返回：(窗口局部坐标, 方法: "template" | "ocr" | "ocr_dismiss" | None)
    local_region: 屏幕坐标的局部搜索区域，限制OCR搜索范围防止页面其他内容干扰
    match_mode / anchor / near: 结构化匹配配置（精确>前缀>子串 + 锚点几何）
    dismiss_texts: 等待途中需要点掉的弹窗文字（如绝区零月卡「今日到账」）。
        与目标文字共用同一次 OCR 扫描；命中弹窗文字时返回方法 "ocr_dismiss"，
        由调用方点击后继续等待，不算步骤命中。
        弹窗词排在目标词前面：弹窗在场时必然先处理弹窗。
    engine: 指定推理引擎（None 用默认 onnxocr v6；高精度步骤同引擎）。
    require_template_texts: 模板命中还必须存在的页面特征文字（2026-11-26
        WorkBuddy 实锤）。模板是"长得像的一个按钮"，界面一改/侧栏卡片轮换就会
        在别处稳定命中；只按模板点等于闭眼点。配上页面特征后，特征不在场就
        丢弃本次模板命中、继续走 OCR（OCR 侧另有 ocr_anchor 同口径拦截）。
    require_template_near_frac: 特征文字离模板命中点的最远距离（窗口高度比例，
        2026-12-02 绝区零后勤商店入口实锤）。只在 require_template_texts 在场时
        生效：页面正确但点在隔壁卡片上时，页面级校验拦不住，需要这道几何闸。
        见 `_template_hit_corroborated`。
    """
    target_candidates = _resolve_target_text_candidates(template_path, target_text)
    target_label = _display_target_text(target_candidates, os.path.basename(template_path or ""))

    dismiss_candidates = _normalize_target_text_candidates(dismiss_texts)

    center = _locate_template_in_window(hwnd, template_path, scales, confidences)
    if center:
        required = _normalize_target_text_candidates(require_template_texts)
        if required:
            gate = _ocr_locate_labeled_in_window(logger, hwnd, required)
            if gate and not _template_hit_corroborated(
                logger, hwnd, center, gate, require_template_near_frac
            ):
                gate = None
            if not gate:
                logger.warning(
                    '[%s] 模板命中 @ %s 未通过页面特征校验（%s 不在场，或离命中点超出容差），判为误命中（不在错误页面/错误控件上闭眼'
                    '点击），改走 OCR 判定',
                    target_label,
                    center,
                    required,
                )
                center = None
        if center:
            logger.info('[%s] 模板匹配成功 @ %s', target_label, center)
            return center, "template"

    if enable_ocr and (target_candidates or dismiss_candidates):
        # 弹窗词优先：OCR 先扫弹窗再扫目标，同一次扫描内完成
        ocr_candidates = list(dismiss_candidates) + list(target_candidates)
        hit = _ocr_locate_labeled_in_window(
            logger,
            hwnd,
            ocr_candidates,
            search_region=local_region,
            exclude_texts=exclude_texts,
            match_mode=match_mode,
            anchor=anchor,
            near=near,
            ambiguous_action=ambiguous_action,
            debug_tag=debug_tag,
            save_debug=save_debug,
            engine=engine,
        )
        if hit:
            matched, center = hit
            if matched in dismiss_candidates:
                logger.info(
                    '[%s] OCR检测到弹窗「%s」 @ %s（等待途中点掉）', target_label, matched, center
                )
                return center, "ocr_dismiss"
            logger.info('[%s] OCR匹配成功 @ %s', target_label, center)
            return center, "ocr"

    return None, None


# 点击前复核的「时效围栏」（2026-12-09 WorkBuddy 实锤）：目标命中后，若窗口里
# 出现这行提示的文字，说明匹配到的元素已经换了内容（轮播卡换了张、按钮变灰），
# 本轮点击作废、回到匹配循环重找。为什么需要它：默认匹配循环每轮都会重新定位，
# 唯一会「拿着旧坐标点」的窗口是弹窗处理那 1.5s 的 sleep 之后的那一次 break——
# 2026-12-05 15:41 WorkBuddy 就是卡片在这几秒里从「立即领取」换成「去邀约」，
# 点击落空。
def _stale_target_reason(
    logger: logging.Logger,
    hwnd: int,
    step: dict,
    center: Tuple[int, int],
) -> Optional[str]:
    """点击前复核：目标区域里是否已经出现「不在场就说明换内容了」的文字。

    配置键：``click_guard_missing_texts``（目标文字）+ 可选
    ``click_guard_region_frac``（窗口相对 [x0,y0,x1,y1] 复核区域，缺省用窗口
    全宽、目标点上下 ``click_guard_band_frac``（默认 0.08）高度的横带，避免把
    同文案的推广卡算进来）。未配置则永远返回 None（零开销，其他流程不受影响）。
    返回 None=可以点；否则返回原因字符串。
    """
    required = _normalize_target_text_candidates(step.get("click_guard_missing_texts"))
    if not required:
        return None
    rect = _window_rect(hwnd)
    if not rect:
        return None
    left, top, width, height = rect
    region = _step_ocr_region(step.get("click_guard_region_frac"), rect)
    if region is None:
        try:
            band = float(step.get("click_guard_band_frac", 0.08))
        except (TypeError, ValueError):
            band = 0.08
        band = min(max(band, 0.01), 0.5)
        cy = int(center[1]) if center else int(height / 2)
        y0 = max(0, int(cy - band * height))
        y1 = min(int(height), int(cy + band * height))
        region = (int(left), int(top) + y0, max(1, int(width)), max(1, y1 - y0))
    try:
        hit = _ocr_locate_labeled_in_window(
            logger,
            hwnd,
            required,
            search_region=region,
            match_mode="smart",
            ambiguous_action="first",
        )
    except Exception as exc:  # OCR 引擎异常不能拦点击（只是复核）
        logger.debug('[时效围栏] 复核 OCR 失败，放行点击: %s', exc)
        return None
    if hit:
        return None
    # 复核区域内找不到目标文字 = 元素已经换了内容
    return f"目标文字 {required} 已不在点击区域（元素可能已轮换/变更）"


def _post_click_window(hwnd: int, x_local: int, y_local: int) -> bool:
    """抄 ok-script PostMessageInteraction：后台点击，免抢焦点。

    返回 True=已投递，False=回退前台点击。发送 WM_MOUSEMOVE/LBUTTONDOWN/UP，
    并把光标临时移到按钮上再恢复（部分游戏按当前光标位置判定点击）。
    """
    if not hwnd:
        return False
    try:
        if not win32gui.IsWindow(hwnd):
            return False
    except Exception:
        return False
    # 对齐 ok-script/OneDragon 的后台点击做法：先把光标放到按钮上再投递消息，
    # 少数游戏（含 ZZZ 标题页）只在处理点击时读当前光标位置，纯 PostMessage
    # 坐标会落空；点完恢复光标，避免影响后续动作。
    old_pos = None
    rect = _window_rect(hwnd)
    if rect:
        try:
            old_pos = win32api.GetCursorPos()
            win32api.SetCursorPos((rect[0] + int(x_local), rect[1] + int(y_local)))
            time.sleep(0.03)
        except Exception:
            old_pos = None
    lparam = (int(y_local) << 16) | (int(x_local) & 0xFFFF)
    try:
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lparam)
        time.sleep(0.02)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
        time.sleep(0.02)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lparam)
        if old_pos:
            time.sleep(0.05)
            win32api.SetCursorPos(old_pos)
        return True
    except Exception as exc:
        _LOGGER.debug("[后台点击] PostMessage 投递失败 (hwnd=%s): %s", hwnd, exc)
        return False


def _click_spot_owner(hwnd: int, sx: int, sy: int) -> int:
    """屏幕坐标下的窗口根句柄（用于确认点击点没落到别的程序上）。"""
    try:
        at = win32gui.WindowFromPoint((int(sx), int(sy)))
        if not at:
            return 0
        try:
            return win32gui.GetAncestor(at, win32con.GA_ROOT) or at
        except Exception:
            return at
    except Exception:
        return 0


def _same_process_window(hwnd_a: int, hwnd_b: int) -> bool:
    try:
        _, pid_a = win32process.GetWindowThreadProcessId(hwnd_a)
        _, pid_b = win32process.GetWindowThreadProcessId(hwnd_b)
        return bool(pid_a) and pid_a == pid_b
    except Exception:
        return False


def _same_app_or_overlay_window(other_hwnd: int, target_hwnd: int) -> bool:
    """同 PID 或目标进程的嵌入式 WebView/SDK 子进程窗口（如鸣潮公告弹窗）。"""
    if _same_process_window(other_hwnd, target_hwnd):
        return True
    try:
        _, target_pid = win32process.GetWindowThreadProcessId(target_hwnd)
        _, other_pid = win32process.GetWindowThreadProcessId(other_hwnd)
    except Exception:
        return False
    if not target_pid or not other_pid:
        return False
    try:
        from .ocr_click_tester import is_owned_overlay_pid

        return is_owned_overlay_pid(target_pid, other_pid)
    except Exception:
        return False


def _foreground_click_block_reason(hwnd: int, sx: int, sy: int) -> str:
    """前台点击前的硬闸：目标不在前台、或点击点属于别的窗口 → 拒绝点击。

    2026-11-17 实锤：CrystalDiskMark（07:21 就已打开、置顶全屏）压住薅羊毛
    窗口，自动化仍按屏幕坐标发点击，鼠标实际点在测速软件上。OCR 侧已有
    「遮挡 100% 拒绝识别」，但点击路径没有同等护栏；这里补上，宁可让步骤
    失败并留下明确日志，也绝不把点击送到无关程序。

    目标进程自己的模态弹窗/子窗（前台句柄或坐标归属同 PID），以及经父子链+
    白名单核实的嵌入式 WebView/SDK 子进程（如鸣潮公告 KRWebClient/KRWebRender）
    放行，避免把「窗口内弹窗」误判成外来遮挡。
    """
    try:
        fg = win32gui.GetForegroundWindow()
    except Exception:
        fg = 0
    if fg and fg != hwnd and not _same_app_or_overlay_window(fg, hwnd):
        return (
            f"目标窗口不在前台（前台 HWND={fg} 标题={_window_title(fg)!r}，"
            f"目标 HWND={hwnd} 标题={_window_title(hwnd)!r}）"
        )
    owner = _click_spot_owner(hwnd, sx, sy)
    if owner and owner != hwnd and not _same_app_or_overlay_window(owner, hwnd):
        return (
            f"点击坐标 ({sx}, {sy}) 属于其他窗口（HWND={owner} "
            f"标题={_window_title(owner)!r}，目标 HWND={hwnd}）"
        )
    return ""


def _fixed_click_point(hwnd: int, step: dict) -> Optional[Tuple[int, int]]:
    """把步骤的窗口比例坐标换算为本地像素；配置缺失或越界时拒绝点击。

    ``_window_rect`` 的返回约定是 **(left, top, width, height)**，不是
    (left, top, right, bottom)。2026-12-11 实锤：这里曾按 (l,t,r,b) 取
    ``rect[2]-rect[0]`` / ``rect[3]-rect[1]``，等于拿「宽-窗口左边」当宽、
    「高-窗口上边」当高——只有窗口贴在屏幕 (0,0) 才对；WorkBuddy 窗口在
    (360,116)，算出 840×684（真实 1200×800），头像比例点被换算成 (19,665)
    而不是 (27,778)，整整高了 113px，一次都没点中头像（12-05~12-11 六天
    零 handleClaim 的直接原因）。
    """
    rect = _window_rect(hwnd)
    if not rect:
        return None
    try:
        fx = float(step["x_frac"])
        fy = float(step["y_frac"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0):
        return None
    width = max(1, int(rect[2]))
    height = max(1, int(rect[3]))
    return int(round(width * fx)), int(round(height * fy))


def _click_window_local(hwnd: int, x_local: int, y_local: int, clicks: int = 1,
                        interval: float = 0.2, background: bool = False,
                        hold_sec: Optional[float] = None,
                        human_move: bool = False):
    """窗口内点击。默认前台真实输入（pyautogui），XM/CJ 等游戏只吃这个。

    background=True 才是 ok-script 式 PostMessage 后台点击，需按 step/cfg
    显式 opt-in；投递成功≠游戏响应，失败靠后续 confirm 重试兜底
    （其 DOWN/UP 之间已有 20ms 间隔，天然是按住式）。
    hold_sec 交给 `_pyautogui_click_guarded`：None=全局默认按住，
    0=显式瞬时，>0=指定时长。
    human_move=True 时先按人手缓动轨迹移鼠（起步慢→滑行→刹停）、停稳再按，
    目前只给小浣熊签到用；默认 False 保持其它流程原有的单次落点行为。

    返回值：True=已发出点击；False=前台点击被防护闸拦下（没有发任何输入）。
    """
    rect = _window_rect(hwnd)
    if not rect:
        return False
    left, top, _, _ = rect
    if background:
        ok_all = True
        for _ in range(max(1, clicks)):
            if not _post_click_window(hwnd, int(x_local), int(y_local)):
                ok_all = False
                break
            if interval:
                time.sleep(interval)
        if ok_all:
            return True
    _release_modifier_keys()
    _focus_window(hwnd)
    sx, sy = left + int(x_local), top + int(y_local)
    # 置顶/前台可能被系统前台锁拒绝，给一次短暂重试；仍失败就不发点击。
    block_reason = _foreground_click_block_reason(hwnd, sx, sy)
    if block_reason:
        time.sleep(0.12)
        _focus_window(hwnd)
        block_reason = _foreground_click_block_reason(hwnd, sx, sy)
    if block_reason:
        _LOGGER.warning(
            "[点击防护] 拒绝前台点击：%s；目标 HWND=%s，窗口内坐标=(%s, %s)",
            block_reason, hwnd, x_local, y_local,
        )
        return False
    _pyautogui_click_guarded(
        sx, sy, clicks=clicks, interval=interval, hold_sec=hold_sec,
        human_move=bool(human_move),
    )
    return True


def _hover_window_local(hwnd: int, x_local: int, y_local: int, duration: float = 0.2):
    """把鼠标移到窗口内指定位置并停留（不点击）。

    用于只有悬停才展开的浮层菜单（MiniMax「每日签到」卡片）。pyautogui
    fail-safe 已全局关闭，moveTo 不再抛 FailSafeException。
    """
    rect = _window_rect(hwnd)
    if not rect:
        return False
    left, top, _, _ = rect
    _focus_window(hwnd)
    block_reason = _foreground_click_block_reason(hwnd, left + int(x_local), top + int(y_local))
    if block_reason:
        _LOGGER.warning("[点击防护] 拒绝前台悬停：%s；目标 HWND=%s", block_reason, hwnd)
        return False
    pyautogui.moveTo(left + int(x_local), top + int(y_local), duration=duration)
    return True


# FailSafeAborted 已在顶部从 flow_primitives 导入（与底层模块共享同一异常类型）


_FAILSAFE_HINT = (
    "自动化已停止（watchdog 心跳 / GUI 停止 / stop_check）。"
)


def _clear_parked_failsafe_cursor(logger: logging.Logger) -> None:
    """启动边界把被杀脚本遗留停放在 (0,0) 的鼠标挪走（whimbox 避悬停会停那）。

    2026-11-10 起 pyautogui fail-safe 已全局关闭，挪走 (0,0) 只是卫生清理
    （别让鼠标真的停在屏幕角落），不再承担任何急停语义。
    """
    if tuple(win32api.GetCursorPos()) != (0, 0):
        return
    safe = (win32api.GetSystemMetrics(0) // 2, win32api.GetSystemMetrics(1) // 2)
    # 不走 pyautogui：它的动作函数在 (0,0) 会先触发 fail-safe
    win32api.SetCursorPos(safe)
    logger.info(
        "[fail-safe] 启动前鼠标遗留停在 (0,0)（疑似被杀脚本停放），已挪至 %s",
        safe,
    )


# 2026-11-04 实机：Unity 启动器不认瞬时 down+up，且瞬时点击是典型脚本特征。
# 所有前台点击默认按住一小段时间；环境变量可全局调/关，步骤级 click_hold_sec
# 可单独覆盖，显式 0 = 退回瞬时（逃生口）。
try:
    DEFAULT_CLICK_HOLD_SEC = max(0.0, float(os.environ.get("GAMEAUTO_CLICK_HOLD_SEC", "0.06")))
except (TypeError, ValueError):
    DEFAULT_CLICK_HOLD_SEC = 0.06


# ── 人手缓动移鼠（2026-12-16 用户口径：小浣熊签到不要瞬间把鼠标挪过去点击，
# 要一点点模拟人手的启动/停止再点）────────────────────────────────────
# 仅 human_move=True 的点击路径启用；其它流程默认仍是 pyautogui.moveTo 一次落点
# （既有套件按「moveTo 只调用一次」锁行为，别全局打开）。
HUMAN_MOVE_MIN_SEC = 0.16       # 再近也走满 ~0.16s，避免「闪一下」
HUMAN_MOVE_MAX_SEC = 0.48       # 远距离封顶，别让每次点击都等半秒以上
HUMAN_MOVE_BASE_SEC = 0.12      # 起步时长 + 距离折算
HUMAN_MOVE_PER_PX_SEC = 1.0 / 2400.0
HUMAN_MOVE_STEP_SEC = 0.012     # 轨迹点间隔（≈80Hz，看起来是连续滑动）
HUMAN_MOVE_MIN_STEPS = 8
HUMAN_MOVE_MAX_STEPS = 60
HUMAN_CLICK_SETTLE_SEC = 0.12   # 到点后停稳再按（人手刹停→按下，不是落点瞬发）


def _human_move_duration(distance: float) -> float:
    """按距离估算缓动时长（秒）：近处短、远处封顶。"""
    dist = max(0.0, float(distance))
    return min(
        HUMAN_MOVE_MAX_SEC,
        max(HUMAN_MOVE_MIN_SEC, HUMAN_MOVE_BASE_SEC + dist * HUMAN_MOVE_PER_PX_SEC),
    )


def _human_ease(t: float) -> float:
    """五次 smoothstep（min-jerk）：起止速度和加速度都为 0，即起步/刹停都慢。"""
    t = min(1.0, max(0.0, float(t)))
    return t * t * t * (10.0 + t * (6.0 * t - 15.0))


def _human_move_path(
    start: Tuple[int, int],
    end: Tuple[int, int],
    duration: Optional[float] = None,
    rng=None,
) -> List[Tuple[int, int]]:
    """生成人手缓动轨迹（整数点列，不含起点、末点精确等于 end）。

    - min-jerk 缓动：先慢起步、中段快、再慢刹停；
    - 叠一条 ≤3px 的侧向弧线 + 亚像素级轻抖（rng 提供，可注入种子做回归）；
    - 点列去重但保留终点，调用方只负责逐步 moveTo 与步间隔。
    """
    sx, sy = int(start[0]), int(start[1])
    ex, ey = int(end[0]), int(end[1])
    dx, dy = ex - sx, ey - sy
    dist = math.hypot(dx, dy)
    if dist < 1.0:
        return [(ex, ey)]
    dur = _human_move_duration(dist) if duration is None else max(0.0, float(duration))
    if dur <= 0:
        steps = 1
    else:
        steps = int(round(dur / HUMAN_MOVE_STEP_SEC))
        steps = max(HUMAN_MOVE_MIN_STEPS, min(HUMAN_MOVE_MAX_STEPS, steps))
    arc_amp = min(3.0, max(0.6, dist * 0.004))
    arc_sign = 1.0
    jitter_amp = 0.0
    if rng is not None:
        arc_sign = 1.0 if rng.random() < 0.5 else -1.0
        jitter_amp = rng.uniform(0.0, 0.6)
    nx, ny = -dy / dist, dx / dist
    points: List[Tuple[int, int]] = []
    for i in range(1, steps + 1):
        s = _human_ease(i / steps)
        arc = arc_amp * arc_sign * math.sin(math.pi * s)
        wobble = jitter_amp * math.sin(math.pi * s * 3.0)
        px = sx + dx * s + nx * (arc + wobble)
        py = sy + dy * s + ny * (arc + wobble)
        p = (int(round(px)), int(round(py)))
        if p == (sx, sy):
            continue
        if not points or points[-1] != p:
            points.append(p)
    if not points or points[-1] != (ex, ey):
        points.append((ex, ey))
    return points


def _human_move_to(x: int, y: int, duration: Optional[float] = None) -> int:
    """按人手缓动轨迹分步移动鼠标到屏幕坐标 (x, y)，返回实际移动步数。

    每一步 `pyautogui.moveTo(..., _pause=False)`（默认 PAUSE 0.1s/步会把几十步
    拖成几秒）；步间隔由总时长均摊，到点后的短暂停顿由点击调用方负责。
    """
    target = (int(x), int(y))
    try:
        cur = pyautogui.position()
        start = (int(cur[0]), int(cur[1]))
    except Exception as exc:  # 极少数桌面会话读不到光标：退化为一步落点，别卡流程
        _LOGGER.debug("[鼠标] 读取光标位置失败，退回单步移动: %s", exc)
        start = target
    dist = math.hypot(target[0] - start[0], target[1] - start[1])
    dur = _human_move_duration(dist) if duration is None else max(0.0, float(duration))
    points = _human_move_path(start, target, duration=dur, rng=random)
    step_sec = dur / max(1, len(points))
    for i, (px, py) in enumerate(points):
        pyautogui.moveTo(px, py, _pause=False)
        if i + 1 < len(points):
            time.sleep(step_sec)
    _LOGGER.info(
        "[鼠标] 人手缓动移鼠 %d 步 → (%d, %d)，约 %.2fs",
        len(points), target[0], target[1], dur,
    )
    return len(points)


def _pyautogui_click_guarded(x: int, y: int, clicks: int = 1, interval: float = 0.2,
                             button: str = "left", hold_sec: Optional[float] = None,
                             human_move: bool = False):
    """前台点击统一收口：默认走极短按住式点击。

    hold_sec=None → 用 `DEFAULT_CLICK_HOLD_SEC`（全局默认，所有调用点自动受益）；
    hold_sec=0    → 显式瞬时 `pyautogui.click`（确有需要时才用）；
    hold_sec>0    → 按住指定秒数（如绝区零启动器用 0.08）。
    human_move=True → 先走人手缓动移鼠、停稳再按（小浣熊签到，2026-12-16 起）。
    """
    hold = DEFAULT_CLICK_HOLD_SEC if hold_sec is None else max(0.0, float(hold_sec))
    try:
        if hold > 0:
            _pyautogui_click_held(int(x), int(y), hold, clicks=clicks,
                                  interval=interval, button=button,
                                  human_move=bool(human_move))
        else:
            if human_move:
                _human_move_to(int(x), int(y))
                time.sleep(HUMAN_CLICK_SETTLE_SEC)
            pyautogui.click(int(x), int(y), clicks=clicks, interval=interval, button=button)
    except pyautogui.FailSafeException as exc:
        # pyautogui.FAILSAFE 已全局关闭，正常路径进不来；保留兜底以防
        # 第三方库/别的进程把它打开。
        logger = logging.getLogger("GameAutomation")
        logger.warning("[fail-safe] %s", _FAILSAFE_HINT)
        raise FailSafeAborted(_FAILSAFE_HINT) from exc


def _pyautogui_click_held(
    x: int, y: int, hold_sec: float = 0.08, clicks: int = 1,
    interval: float = 0.2, button: str = "left", human_move: bool = False,
):
    """按住式点击：Unity 启动器的按钮不认瞬时 `pyautogui.click`。

    2026-11-04 21:35 提权实机（用户当场开着绝区零验证）：
      - 普通权限进程 → UIPI 静默拦截，三种点击全无效；
      - 提权后瞬时 `pyautogui.click` → 「点击进入游戏」10s 仍不消失；
      - 提权 + `mouseDown` 按住 80ms 再 `mouseUp` → 3s 内出现「登录成功」。
    所以权限对齐（见 `_uipi_block_reason`）和按住这两个条件缺一不可。
    """
    count = max(1, int(clicks))
    try:
        if human_move:
            _human_move_to(int(x), int(y))
            # 手到位后短暂停顿再按下：模拟「刹停→点击」，不是落点瞬间触发。
            time.sleep(HUMAN_CLICK_SETTLE_SEC)
        else:
            pyautogui.moveTo(int(x), int(y))
        for i in range(count):
            pyautogui.mouseDown(button=button)
            try:
                time.sleep(max(0.0, float(hold_sec)))
            finally:
                # 按下后必须保证抬起（审计 P2）：hold 期间 FailSafe/线程被中断
                # 时若不抬，用户桌面进入"拖拽"态直到下一次点击——与键盘版
                # press_key_scancode 的 finally KEYUP 对称
                pyautogui.mouseUp(button=button)
            if i + 1 < count and interval:
                time.sleep(interval)
    except pyautogui.FailSafeException as exc:
        # pyautogui.FAILSAFE 已全局关闭，正常路径进不来；保留兜底以防
        # 第三方库/别的进程把它打开。
        logger = logging.getLogger("GameAutomation")
        logger.warning("[fail-safe] %s", _FAILSAFE_HINT)
        raise FailSafeAborted(_FAILSAFE_HINT) from exc


def _click_screen(x: int, y: int, clicks: int = 1, interval: float = 0.2):
    _pyautogui_click_guarded(int(x), int(y), clicks=clicks, interval=interval)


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


def _wait_any_template(hwnd: int, templates: List[str], timeout_sec: int, scales, confidences,
                       stop_check: Optional[Callable[[], bool]] = None) -> bool:
    end = time.time() + timeout_sec
    while time.time() < end:
        if _stop_requested(stop_check):
            return False
        _heartbeat_beat()
        for tpl in templates:
            if tpl and _locate_template_in_window(hwnd, tpl, scales, confidences):
                return True
        time.sleep(0.4)
    return False


def _check_element_exists(
    logger: logging.Logger,
    hwnd: int,
    template_path: str,
    target_text: str,
    scales,
    confidences,
    enable_ocr: bool = True,
    local_region: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[bool, str]:
    """
    检查目标元素是否仍然存在。
    返回：(是否存在, 匹配方式)
    local_region: 局部搜索区域，限制OCR范围防止页面其他内容干扰
    """
    center, method = _locate_with_ocr_fallback(
        logger=logger,
        hwnd=hwnd,
        template_path=template_path,
        target_text=target_text,
        scales=scales,
        confidences=confidences,
        enable_ocr=enable_ocr,
        local_region=local_region,
    )
    exists = center is not None
    return exists, method


def _step_ocr_region(frac, rect) -> Optional[Tuple[int, int, int, int]]:
    """窗口相对比例 [x0,y0,x1,y1] → 屏幕绝对 (left, top, width, height)。

    实现已搬到 `runtime/flow_vision.py`（2026-11-30）。纯换算、无外部依赖。
    """
    return _flow_vision._step_ocr_region(frac, rect)


def _calc_local_search_region(
    center_local: Tuple[int, int],
    template_path: str,
    hwnd: int,
    scale: float = 2.0,
) -> Optional[Tuple[int, int, int, int]]:
    """
    以识别位置为中心，按模板的 scale 倍大小计算局部搜索区域（屏幕坐标）。
    实现已搬到 `runtime/flow_vision.py`（2026-11-30），转发并注入 runner 的
    `_window_rect`，使测试对窗口矩形的打桩继续生效。
    """
    return _flow_vision._calc_local_search_region(
        center_local, template_path, hwnd, scale=scale, window_rect_fn=_window_rect,
    )


def confirm_disappear(
    logger: logging.Logger,
    hwnd: int,
    step_name: str,
    template: str,
    target_text: str,
    wait_time: int,
    timeout_sec: int,
    confirm_templates: List[str],
    scales,
    confidences,
    enable_ocr: bool,
    local_region: Optional[Tuple[int, int, int, int]] = None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """
    确认策略1：消失型（点击后按钮消失）

    逻辑：
    1. 每 2 秒轮询检查原元素是否消失（直到 timeout_sec，不是单次检查）
       - 消失 → ✅ 成功
       - 超时仍在 → ❌ 失败
     2. 如果配置了 confirm_templates，继续确认下一状态模板已出现
         - 找到确认模板 → ✅ 成功
         - 未找到 → ❌ 失败
    local_region: 局部搜索区域，防止页面其他位置的同名文字干扰
    """
    import time as _time

    logger.debug('[%s] [消失型确认] 最长等待 %s秒（每 2 秒轮询）...', step_name, timeout_sec)

    # 轮询直到元素消失或超时。早期实现只在 +3s 单次检查——Qoder 领取成功后的
    # 弹窗要 ~30s 才关闭，单次检查必误判"元素仍存在"→ 假失败（2026-10-21 事故：
    # 服务端 7.5s 前就 CLAIMED，确认却连报 4 次"按钮还在"）。
    deadline = _time.time() + max(int(timeout_sec), 1)
    still_exists = True
    while True:
        if _stop_requested(stop_check):
            return False, "用户已请求停止"
        _heartbeat_beat()
        still_exists, _ = _check_element_exists(
            logger=logger,
            hwnd=hwnd,
            template_path=template,
            target_text=target_text,
            scales=scales,
            confidences=confidences,
            enable_ocr=enable_ocr,
            local_region=local_region,
        )
        if not still_exists:
            break
        if _time.time() >= deadline:
            logger.warning(
                '[%s] ❌ [消失型] 目标元素仍存在（已等待 %ss）→ 可能未点击成功', step_name, timeout_sec)
            return False, f"元素仍存在（{timeout_sec}s 未消失）"
        if not _sleep_interruptible(2.0, stop_check):
            return False, "用户已请求停止"

    if confirm_templates:
        remaining_timeout = max(int(deadline - _time.time()), 2)
        if _wait_any_template(hwnd, confirm_templates, remaining_timeout, scales, confidences):
            logger.info('[%s] ✅ [消失型] 原元素消失且确认模板出现 → 操作成功', step_name)
            return True, "元素消失且确认模板匹配"
        logger.warning('[%s] ❌ [消失型] 原元素已消失，但未等到确认模板出现', step_name)
        return False, "元素已消失但确认模板未出现"

    logger.info('[%s] ✅ [消失型] 目标元素已消失 → 操作成功', step_name)
    return True, "元素已消失"


def confirm_text_change(
    logger: logging.Logger,
    hwnd: int,
    step_name: str,
    template: str,
    target_text_before: str,
    expected_text_after: str,
    confirm_templates: List[str],
    wait_time: int,
    timeout_sec: int,
    scales,
    confidences,
    enable_ocr: bool,
    local_region: Optional[Tuple[int, int, int, int]] = None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """
    确认策略2：文字变化型（点击后按钮文字改变）

    逻辑：
    1. 等待界面响应（wait_time 为首次检查延迟）
    2. 每 2 秒轮询局部区域，直到 timeout_sec（不是单次检查）
       - 出现新文字 → ✅ 成功
    3. 如果有 confirm_templates，也检查模板匹配
       - 找到模板 → ✅ 成功
    4. 都不满足 → ❌ 失败
    local_region: 局部搜索区域，防止页面其他位置的同名文字干扰

    2026-10-25 修正：原实现只在 +3s 检查一次 OCR，timeout_sec 只作用于模板，
    而 WorkBuddy 领取接口要 ~6s 才回 → 连续误报"未检测到文字变化"。
    """
    import time as _time

    logger.debug('[%s] [文字变化确认] 首次等待 %s秒，最长 %s秒...', step_name, wait_time, timeout_sec)
    logger.info('[%s] [文字变化] 期望: "%s" → "%s"', step_name, target_text_before, expected_text_after)
    deadline = _time.time() + max(int(timeout_sec), 1)
    if not _sleep_interruptible(max(0, min(int(wait_time), max(int(timeout_sec), 1))), stop_check):
        return False, "用户已请求停止"

    while True:
        if _stop_requested(stop_check):
            return False, "用户已请求停止"
        _heartbeat_beat()
        if enable_ocr and expected_text_after:
            try:
                from .ocr_click_tester import ocr_find_text
                ocr_kwargs = {"target_text": expected_text_after, "logger": logger, "min_confidence": 0.5}
                if local_region:
                    ocr_kwargs["region"] = local_region
                else:
                    ocr_kwargs["hwnd"] = hwnd
                new_text_found = ocr_find_text(**ocr_kwargs)
                if new_text_found:
                    logger.info('[%s] ✅ [文字变化] 检测到新文字 "%s"', step_name, expected_text_after)
                    return True, f"文字变化为:{expected_text_after}"
            except Exception as e:
                logger.debug('[%s] OCR检测失败: %s', step_name, str(e))
        if _time.time() >= deadline:
            break
        if not _sleep_interruptible(2.0, stop_check):
            return False, "用户已请求停止"

    # 策略B：使用确认模板匹配（OCR 轮询耗尽剩余时间后再查）
    if confirm_templates:
        remaining_timeout = max(int(deadline - _time.time()), 2)
        logger.debug('[%s] [文字变化] 检查确认模板 (%s秒)...', step_name, remaining_timeout)

        template_found = _wait_any_template(hwnd, confirm_templates, remaining_timeout, scales, confidences)

        if template_found:
            logger.info('[%s] ✅ [文字变化] 确认模板匹配成功', step_name)
            return True, "确认模板匹配"

    # 都没找到
    logger.warning('[%s] ❌ [文字变化] 未检测到变化（期望:"%s"）', step_name, expected_text_after)
    return False, "未检测到文字变化"


def confirm_none(
    logger: logging.Logger,
    step_name: str,
) -> Tuple[bool, str]:
    """
    确认策略3：无确认（点击后窗口变化极小）

    适用场景：
    - 变化无法识别的操作
    - 辅助性点击操作

    逻辑：
    - 直接认为成功，不做任何验证
    """
    logger.info('[%s] ℹ️ [无确认] 跳过验证，默认认为操作成功', step_name)
    return True, "无验证-默认成功"


def execute_confirm_strategy(
    logger: logging.Logger,
    hwnd: int,
    step: Dict,
    scales,
    confidences,
    enable_ocr: bool,
    local_region: Optional[Tuple[int, int, int, int]] = None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """
    智能确认策略路由器：
    根据 step 配置的 confirm_type 自动选择确认策略。

    支持的三种类型：
    - "disappear":       消失型（按钮点击后消失）
    - "text_change":     文字变化型（按钮文字改变）
    - "template_match":  模板匹配型（检查确认模板出现）
    - "none":            无确认（变化极小）

    local_region: 局部搜索区域（屏幕坐标），限制OCR范围防止干扰
    返回：(是否成功, 原因描述)
    """
    step_name = step.get("name", "未知步骤")
    confirm_type = step.get("confirm_type", "auto")  # 默认自动推断
    template = step.get("template", "")
    target_text = step.get("target_text", "")
    confirm_templates = step.get("confirm_templates", [])
    confirm_timeout = int(step.get("confirm_timeout_sec", 8))
    expected_text = step.get("expected_text", "")  # 文字变化后的期望文字

    # 自动推断 confirm_type（如果未明确指定）
    if confirm_type == "auto":
        if expected_text:
            confirm_type = "text_change"
        elif not confirm_templates:
            # 无确认模板 → 使用消失检测或无确认
            confirm_type = "none"
        else:
            # 有确认模板 → 使用模板匹配（兼容旧配置）
            confirm_type = "template_match"

    logger.debug('[%s] 确认策略: %s', step_name, confirm_type)

    # 路由到对应的确认策略
    if confirm_type == "disappear":
        return confirm_disappear(
            logger=logger,
            hwnd=hwnd,
            step_name=step_name,
            template=template,
            target_text=target_text,
            wait_time=min(confirm_timeout, 3),
            timeout_sec=confirm_timeout,
            confirm_templates=confirm_templates,
            scales=scales,
            confidences=confidences,
            enable_ocr=enable_ocr,
            local_region=local_region,
            stop_check=stop_check,
        )

    elif confirm_type == "text_change":
        return confirm_text_change(
            logger=logger,
            hwnd=hwnd,
            step_name=step_name,
            template=template,
            target_text_before=target_text,
            expected_text_after=expected_text,
            confirm_templates=confirm_templates,
            wait_time=min(confirm_timeout, 3),
            timeout_sec=confirm_timeout,
            scales=scales,
            confidences=confidences,
            enable_ocr=enable_ocr,
            local_region=local_region,
            stop_check=stop_check,
        )

    elif confirm_type == "none":
        return confirm_none(logger=logger, step_name=step_name)

    elif confirm_type == "template_match":
        # 兼容旧配置：仅使用 confirm_templates
        if confirm_templates:
            found = _wait_any_template(hwnd, confirm_templates, confirm_timeout, scales, confidences, stop_check=stop_check)
            if found:
                logger.info('[%s] ✅ [模板匹配] 确认模板找到', step_name)
                return True, "确认模板匹配"
            else:
                logger.warning('[%s] ❌ [模板匹配] 未找到确认模板', step_name)
                return False, "确认模板未找到"
        else:
            # 无模板，降级为无确认
            return confirm_none(logger=logger, step_name=step_name)

    else:
        # 未知类型，降级为无确认
        logger.warning("[%s] ⚠️ 未知的确认类型 '%s'，降级为无确认", step_name, confirm_type)
        return confirm_none(logger=logger, step_name=step_name)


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


def _uipi_block_reason(pid: int) -> str:
    """本程序权限低于目标进程时的可行动报错；不会拦则返回空串。

    UIPI：普通完整性进程向管理员进程窗口发合成输入（SendInput/mouse_event）
    会被 Windows 静默拦截——现象是点击无反应、模板匹配超时，极易误判成
    "UI 改版/坐标失效"。2026-10-20 实测：白荆游戏提权运行，普通进程点击全被吞，
    提权后同坐标点击立刻生效。
    """
    self_elev = _process_is_elevated(os.getpid())
    target_elev = _process_is_elevated(pid)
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




# 自带内部循环的动作：匹配阶段直接放行，交给 _dispatch_step_action 执行。
# 2026-12-12 起实体清单搬到 runtime/flow_config_schema.py —— 它同时被加载期
# schema 校验用作 action 白名单，两处各写一份迟早走样（这里只保留别名，调用点
# `action in _BUILTIN_ACTIONS` 不用改）；2026-12-12 起分支也收进下面的
# `_STEP_ACTION_SPECS` 注册表，键集与这份清单的一致性由
# tests/suite_flow_config_schema_20261212.py 直接比对（不再是扫源码的分支比对）。


def _retry_prev_should_backoff(
    step: dict,
    step_index: int,
    retry_used: int,
    max_attempts: int,
) -> bool:
    """内建动作 dispatch 失败时是否按 on_fail=retry_prev 回退到上一步。

    为什么需要（2026-12-10 WorkBuddy #744/#748 实锤）：wait_for_log 等内建
    动作的失败走 dispatch 出口，此前 on_fail=retry_prev 只接在「模板/OCR 未
    匹配」与「确认策略失败」两条路径上，dispatch 出口直接 return——配置的
    「回退上一步重试」从未执行过，两轮失败都只有一次点头像的机会。

    语义与确认失败路径对齐（失败时计数、计数 > max_attempts 才终止）：
    max_attempts=2 时第 1/2 次失败回退重试、第 3 次失败不再回退走取证失败
    出口，防止配置错误（如回退到的上一步永远失败）时无限回退。
    未显式配置 on_fail=retry_prev 的步骤保持原有的「dispatch 失败立即终止」
    行为，其他流程零变化。
    """
    if str(step.get("on_fail") or "").strip().lower() != "retry_prev":
        return False
    if step_index <= 0:
        return False
    try:
        limit = max(1, int(max_attempts))
    except (TypeError, ValueError):
        limit = 2
    return retry_used < limit


def _run_retry_prev_recover(
    logger: logging.Logger,
    flow_key: str,
    hwnd: Optional[int],
    step: dict,
) -> None:
    """retry_prev 回退前的清场动作（配置驱动，未配置 = 零行为变化）。

    WorkBuddy 是 close_process_on_fail=false + reuse_existing_window=true 的
    组合：失败后进程保留、头像菜单残留展开态，下一次流程的「点击左下角头像」
    固定坐标会把残留菜单 toggle 关掉（#748：第二轮失败截图菜单收起、App 侧
    零 Checkin 日志），之后永远等不到领取证据。配置
    `retry_prev_recover: ["escape"]` 的步骤在回退前先发 ESC 收掉残留弹层，
    让重试的点击从干净状态开始。

    清场失败只记 debug 不抛：回退重试本身是主路径，清场是尽力而为的辅助。
    """
    recover = step.get("retry_prev_recover")
    if not recover:
        return
    items = recover if isinstance(recover, list) else [recover]
    for item in items:
        kind = str(item or "").strip().lower()
        if kind != "escape":
            # 配置拼错时显式告警而不是静默忽略，避免「以为配了清场其实没生效」
            logger.warning(
                '[%s] retry_prev_recover 未知动作 %r，跳过', flow_key, item
            )
            continue
        try:
            if hwnd:
                _focus_window(hwnd)
            press_key_scancode("escape")
            logger.info('[%s] 回退重试前已发 ESC 收残留弹层', flow_key)
        except Exception as exc:  # noqa: BLE001 - 清场失败不应阻断回退本身
            logger.debug('[%s] 回退前发 ESC 失败（忽略）: %s', flow_key, exc)
        time.sleep(1.0)  # 留给菜单收起动画，避免下一次点击又落在弹层上


# ── 内建动作注册表（2026-12-12 重构）───────────────────────────────────────
# 改造前这里是 23 段 `if/elif action == "..."`，其中 18 段是同一套「懒导入 →
# 调用 → 失败返回 → 成功日志」的逐字复制：改一句日志措辞要动十几处，新增动作要在
# 白名单 / 分支 / 日志三处分别改，漏一处就静默走错分支。现在收敛成
# `{action: _StepActionSpec}` 一张表 + 四种通用调用形态（step / timeout / bare /
# enter，签名见各自的 `_call_*_style`），形态套不上的写 `_act_xxx` 直方并标
# custom。新增动作 = BUILTIN_ACTIONS 加一项 + 表里加一行，其余全自动。
# 调用一律用位置参数：各模块函数的形参名并不统一，位置对齐的是改造前就成立的实参
# 顺序；只有 timeout_sec / stop_check / flow_key 这三个关键字是原本就在用的。

_STYLE_STEP = "step"
_STYLE_TIMEOUT = "timeout"
_STYLE_BARE = "bare"
_STYLE_ENTER = "enter"
_STYLE_CONTEXT = "context"
_STYLE_CUSTOM = "custom"

# (是否成功, 原始说明, 最新 hwnd, 最新 pid)；失败说明的前缀由 dispatch 统一加
_StepActionResult = Tuple[bool, str, int, Optional[int]]


@dataclass(frozen=True)
class _StepActionSpec:
    """一个内建动作的执行规格（注册表里的一行）。

    target：模块形态下是模块内函数名（str，运行期懒导入）；custom 形态下直接是
    本模块里的 `_act_*` 函数对象。
    label：成功日志 `[流程] 步骤N{label}: {说明}` 里的固定短语；空串 = 不打这行
    （press_key 过程中自己会打按键日志，再补一行只是噪音）。
    timeout_default：timeout 形态下步骤没配 `timeout_sec` 时的默认秒数。
    flow_key_kwarg：enter 形态是否额外把 flow_key 传进去（只有绝区零 / 蓝原需要，
    它们按流程 key 查场景登记表）。
    """

    target: Any
    label: str = ""
    module: str = ""  # runtime 包内相对模块，如 ".zzz_monthly_shop"
    style: str = _STYLE_STEP
    timeout_default: int = 0
    flow_key_kwarg: bool = False


@dataclass(frozen=True)
class _StepActionContext:
    """一次内建动作调用的入参快照。

    做成一个对象是为了不再把 14 个参数层层透传给每种形态 —— 改造前每个分支都
    要按自己的需要重列一遍，漏传一个参数（如 `reused_window`）只有实跑才发现。

    `reused_window`：run_flow 是否复用了执行前就存在的窗口，只有
    `wool_open_close_app` 用它决策「今天已打开过 → 不关，别打断用户」。
    `launched_after`：本轮启动进程的时刻，供 `wool_open_close_app` 判定「pid
    是不是本轮自己拉起的」（单实例交接会把既有进程的 pid 交回来）。
    `steps_hit_ts` / `flow_started_ts`：本轮各步骤命中时刻与本轮开始时刻，供
    `wait_for_log` 决定「只认哪个时刻之后的日志」。
    """

    logger: logging.Logger
    flow_key: str
    step: dict
    name: str
    step_no: int
    hwnd: int
    pid: Optional[int]
    scales: List[float]
    confidences: List[float]
    stop_check: Optional[Callable[[], bool]]
    reused_window: bool = False
    launched_after: float = 0.0
    steps_hit_ts: Optional[Dict[str, float]] = None
    flow_started_ts: float = 0.0
    flow_cfg: Optional[Dict[str, Any]] = None


# ── 四种通用调用形态 ──────────────────────────────────────────────────────

def _call_step_style(fn, spec: _StepActionSpec, ctx: _StepActionContext) -> _StepActionResult:
    # step 形态目标（zzz_shop_buy / monthly_exchange / hsr_resin_craft /
    # zzz_notorious_hunt）的 scales/confidences 都是 keyword-only
    # （2026-12-12 蓝原月商店 TypeError：按位置传 5 个撞 keyword-only 限制，
    # 10:01/18:51 两轮同错）。改造前各分支本就按关键字传，这里保持原契约。
    ok, msg = fn(
        ctx.logger, ctx.hwnd, ctx.step,
        scales=ctx.scales, confidences=ctx.confidences,
        stop_check=ctx.stop_check,
    )
    return bool(ok), str(msg or ""), ctx.hwnd, ctx.pid


def _call_timeout_style(fn, spec: _StepActionSpec, ctx: _StepActionContext) -> _StepActionResult:
    ok, msg = fn(
        ctx.logger, ctx.hwnd, ctx.scales, ctx.confidences,
        timeout_sec=int(ctx.step.get("timeout_sec", spec.timeout_default)),
        stop_check=ctx.stop_check,
    )
    return bool(ok), str(msg or ""), ctx.hwnd, ctx.pid


def _call_bare_style(fn, spec: _StepActionSpec, ctx: _StepActionContext) -> _StepActionResult:
    ok, msg = fn(
        ctx.logger, ctx.hwnd, ctx.scales, ctx.confidences,
        stop_check=ctx.stop_check,
    )
    return bool(ok), str(msg or ""), ctx.hwnd, ctx.pid


def _call_enter_style(fn, spec: _StepActionSpec, ctx: _StepActionContext) -> _StepActionResult:
    extra = {"stop_check": ctx.stop_check}
    if spec.flow_key_kwarg:
        extra["flow_key"] = ctx.flow_key
    ok, msg, new_hwnd, new_pid = fn(
        ctx.logger, ctx.hwnd, ctx.step, ctx.scales, ctx.confidences, **extra
    )
    if not ok:
        # 失败时保留调用方传入的窗口/进程：进入类动作失败后新句柄可能已经失效，
        # 上层还要拿旧值截图取证（与改造前的返回口径一致）。
        return False, str(msg or ""), ctx.hwnd, ctx.pid
    return True, str(msg or ""), (new_hwnd or ctx.hwnd), (new_pid or ctx.pid)


def _call_context_style(fn, _spec: _StepActionSpec, ctx: _StepActionContext) -> _StepActionResult:
    return fn(ctx)


_STEP_ACTION_STYLES: Dict[str, Callable[..., _StepActionResult]] = {
    _STYLE_STEP: _call_step_style,
    _STYLE_TIMEOUT: _call_timeout_style,
    _STYLE_BARE: _call_bare_style,
    _STYLE_ENTER: _call_enter_style,
    _STYLE_CONTEXT: _call_context_style,
}


# ── 通用流程动作：本模块直方（业务类动作统一走 _STEP_ACTION_SPECS 延迟加载） ──


def _act_press_key(ctx: _StepActionContext) -> _StepActionResult:
    """通用扫描码按键（2026-11-07）。

    绝区零游戏内 UI 只吃 keybd_event + 扫描码（11-05 实机）：模板点右下「···」
    按钮开不出主菜单、pyautogui 发 F2 全被吞（12:09/12:15 两轮实录）。
    verify_texts 可选：按下后等任一文字出现才算成功，没见就重按（最多
    max_attempts 轮）。成功日志由本函数自己打（target 的 label 留空）。
    """
    step = ctx.step
    key = str(step.get("key") or "escape")
    presses = max(1, int(step.get("presses", 1)))
    interval = float(step.get("press_interval_sec", 1.2))
    verify_texts = _normalize_target_text_candidates(step.get("verify_texts"))
    verify_timeout = float(step.get("verify_timeout_sec", 6))
    attempts = max(1, int(step.get("max_attempts", 3)))
    restart_enabled = bool(
        (ctx.flow_cfg or {}).get("handle_game_restart_modal")
        or step.get("handle_game_restart_modal")
    )
    restart_proc = str(
        step.get("switch_window_to_process_on_appear")
        or (ctx.flow_cfg or {}).get("switch_window_to_process_on_appear")
        or ""
    ).strip()
    max_restarts = max(0, int(step.get("max_game_restarts", 2)))
    hwnd, pid = ctx.hwnd, ctx.pid
    restarts = 0
    attempt = 0
    _focus_window(hwnd)
    while attempt < attempts:
        if _stop_requested(ctx.stop_check):
            return False, "用户已请求停止", hwnd, pid
        if restart_enabled:
            handled, new_hwnd, new_pid, restarted = _handle_wuwa_game_restart_modal(
                ctx.logger,
                hwnd,
                pid,
                ctx.flow_key,
                restart_process_name=restart_proc,
                stop_check=ctx.stop_check,
            )
            if handled:
                if restarted:
                    hwnd, pid = new_hwnd, new_pid
                    restarts += 1
                    _focus_window(hwnd)
                    if restarts <= max_restarts:
                        ctx.logger.info(
                            "[%s] 步骤%s游戏已重启并接管新窗口 HWND=%s PID=%s，重置按键重试 (%d/%d)",
                            ctx.flow_key, ctx.step_no, hwnd, pid, restarts, max_restarts,
                        )
                        attempt = 0
                        continue
                    return False, f"游戏重启次数超过上限（{max_restarts}）", hwnd, pid
                # 弹窗仍在场但未完成点击/重启：不往弹窗里盲按按键
                attempt += 1
                if not _sleep_interruptible(max(1.0, verify_timeout / 2.0), ctx.stop_check):
                    return False, "用户已请求停止", hwnd, pid
                continue
        attempt += 1
        for i in range(presses):
            press_key_scancode(key)
            if i < presses - 1:
                time.sleep(interval)
        ctx.logger.info(
            '[%s] 步骤%s已按 %s ×%s（扫描码，第 %s 次）', ctx.flow_key, ctx.step_no, key, presses, attempt
        )
        if not verify_texts:
            return True, f"已按 {key} ×{presses}", hwnd, pid
        deadline = time.time() + verify_timeout
        verified = False
        while time.time() < deadline:
            if _stop_requested(ctx.stop_check):
                return False, "用户已请求停止", hwnd, pid
            if _ocr_locate_in_window(ctx.logger, hwnd, verify_texts):
                ctx.logger.info(
                    '[%s] 步骤%s按键生效（OCR 见 %s）', ctx.flow_key, ctx.step_no, verify_texts
                )
                verified = True
                break
            time.sleep(1.0)
        if verified:
            return True, f"已按 {key}，页面特征已出现", hwnd, pid
        ctx.logger.warning(
            '[%s] 步骤%s按 %s 后 %.0fs 未见 %s，重按', ctx.flow_key, ctx.step_no, key, verify_timeout, verify_texts
        )
    if restart_enabled:
        handled, new_hwnd, new_pid, restarted = _handle_wuwa_game_restart_modal(
            ctx.logger,
            hwnd,
            pid,
            ctx.flow_key,
            restart_process_name=restart_proc,
            stop_check=ctx.stop_check,
        )
        if handled and restarted:
            hwnd, pid = new_hwnd, new_pid
    return False, f"按 {key} ×{attempts} 轮后未见 {verify_texts}", hwnd, pid


def _act_wait_text_absent(ctx: _StepActionContext) -> _StepActionResult:
    """等窗口 OCR 里的目标文字消失——版本更新日「游戏内资源下载」前置闸（2026-12-22）。

    背景（12-22 鸣潮 4.0 更新日实录，flow_failures #998/#999/#1001/#1003，12-08
    #717/#724 同型）：启动器更新完、「进入游戏」点完之后，客户端还要在游戏内再下
    6.12G 资源包（主界面左下角「正在下载： 1.28G/6.12G」进度条 + 公告弹窗盖屏）。
    旧流程直接进「主世界就绪（ESC 唤出终端）」，ESC 全被公告页吃掉、12 轮全空判
    失败——一次下载被批次撞 4 轮，留 8 张取证图。修法：在主世界就绪前插一个静默
    等待步，窗口 OCR 看到 target_text 就轮询等它消失再放行；平时下载条不存在，
    连续两轮不见即过，零开销。

    与 wait_template「等出现 / 等不到 optional 跳过」语义相反：这里等的是**消失**，
    且窗口不可用（已关闭 / 最小化 -32000 占位 rect）绝不当「已消失」放行——下载
    没下完就进主世界就绪只会复刻上面的 8 张图。

    配置（除 target_text 外全部可选）：
    - `target_text`：等待消失的文字（legacy 前缀/子串匹配，走 `_ocr_locate_in_window`，
      整窗扫描不裁区域——公告正文若恰好含目标词会等到超时判失败，宁可空等不误放行）。
    - `absent_confirm_rounds`：连续多少轮「没看到」才算真消失（默认 2，防 OCR 单次
      抖动把「还在下」误判成「下完了」）。
    - `done_texts`：可选，出现任一即算完成（如更新完成弹出的按钮文案），与「消失」
      二选一；只配 done_texts 时等不到就超时失败，不按「没看到」放行。
    - `poll_interval_sec`：轮询间隔（默认 15s）；`progress_log_sec`：进度日志间隔
      （默认 300s，长等待不能静默）。
    - `timeout_sec`：总上限（默认 600）。超时判真失败——下载卡死是真故障，该留取证。
    长等待循环每轮 `beat_thread_heartbeat()`（11-05 教训：600s 无心跳被任务看门狗
    当卡死强杀，prelaunch 3600s 等模板同坑；新增长等待循环时也调这里）。
    """
    step = ctx.step
    absent_texts = _normalize_target_text_candidates(step.get("target_text"))
    done_texts = _normalize_target_text_candidates(step.get("done_texts"))
    if not absent_texts and not done_texts:
        return False, "wait_text_absent 没有配置 target_text/done_texts，没有等待判据", ctx.hwnd, ctx.pid
    timeout_sec = float(step.get("timeout_sec", 600))
    poll_sec = max(1.0, float(step.get("poll_interval_sec", 15)))
    confirm_rounds = max(1, int(step.get("absent_confirm_rounds", 2)))
    progress_log_sec = max(poll_sec, float(step.get("progress_log_sec", 300)))
    started_ts = time.time()
    deadline = started_ts + timeout_sec
    next_progress_ts = started_ts + progress_log_sec
    restart_enabled = bool(
        (ctx.flow_cfg or {}).get("handle_game_restart_modal")
        or step.get("handle_game_restart_modal")
    )
    restart_proc = str(
        step.get("switch_window_to_process_on_appear")
        or (ctx.flow_cfg or {}).get("switch_window_to_process_on_appear")
        or ""
    ).strip()
    hwnd, pid = ctx.hwnd, ctx.pid
    absent_streak = 0
    polls = 0
    ctx.logger.info(
        '[%s] 步骤%s「%s」等界面忙态结束: %s（至多 %ds，每 %ds 查一次，连续 %d 轮不见才算消失）',
        ctx.flow_key, ctx.step_no, ctx.name,
        absent_texts or done_texts, int(timeout_sec), int(poll_sec), confirm_rounds,
    )
    while True:
        beat_thread_heartbeat()
        if _stop_requested(ctx.stop_check):
            return False, "用户已请求停止", hwnd, pid
        rect = _window_rect(hwnd)
        if not rect or rect[0] <= -30000:
            # 最小化（-32000 占位）/ 已关闭时 OCR 必然空手而归，那不是「下载完了」，
            # 不能当消失放行，直接如实失败（上层重跑时会重新 focus/还原窗口）。
            return False, "游戏窗口不可用（已关闭或最小化），无法确认下载状态", hwnd, pid
        polls += 1
        if restart_enabled:
            handled, new_hwnd, new_pid, restarted = _handle_wuwa_game_restart_modal(
                ctx.logger,
                hwnd,
                pid,
                ctx.flow_key,
                restart_process_name=restart_proc,
                stop_check=ctx.stop_check,
            )
            if handled:
                absent_streak = 0
                if restarted:
                    hwnd, pid = new_hwnd, new_pid
                    _focus_window(hwnd)
                if time.time() >= deadline:
                    return False, (
                        f"等待超时({int(time.time() - started_ts)}s)：{absent_texts or done_texts} "
                        f"仍未达成（查 {polls} 轮）"
                    ), hwnd, pid
                time.sleep(poll_sec)
                continue
        if done_texts and _ocr_locate_in_window(ctx.logger, hwnd, done_texts) is not None:
            ctx.logger.info('[%s] 步骤%s完成标志出现: %s', ctx.flow_key, ctx.step_no, done_texts)
            return True, f"界面就绪（完成标志 {done_texts}）", hwnd, pid
        if absent_texts:
            absent_hit = _ocr_locate_in_window(ctx.logger, hwnd, absent_texts) is not None
            if absent_hit:
                absent_streak = 0
            else:
                absent_streak += 1
                if absent_streak >= confirm_rounds:
                    ctx.logger.info(
                        '[%s] 步骤%s「%s」界面已就绪: %s 连续 %d 轮未出现（等了 %ds，共查 %d 轮）',
                        ctx.flow_key, ctx.step_no, ctx.name, absent_texts, absent_streak,
                        int(time.time() - started_ts), polls,
                    )
                    return True, f"界面就绪（{absent_texts} 已消失）", hwnd, pid
        # 只配 done_texts 时没有「消失」判据，等不到就一路轮询到超时，绝不提前放行。
        if time.time() >= deadline:
            return False, (
                f"等待超时({int(time.time() - started_ts)}s)：{absent_texts or done_texts} "
                f"仍未达成（查 {polls} 轮）"
            ), hwnd, pid
        if time.time() >= next_progress_ts:
            ctx.logger.info(
                '[%s] 步骤%s仍在等 %s 消失（已等 %ds）', ctx.flow_key, ctx.step_no,
                absent_texts, int(time.time() - started_ts),
            )
            next_progress_ts += progress_log_sec
        time.sleep(poll_sec)


# ── 注册表本体 ────────────────────────────────────────────────────────────

def _module_action(module: str, function: str, label: str, **extra) -> _StepActionSpec:
    """模块动作简写：`(模块, 函数, 成功文案)` 前置，调用形态用关键字追加。"""
    return _StepActionSpec(function, label, module=module, **extra)


def _custom_action(
    handler: Callable[[_StepActionContext], _StepActionResult], label: str = ""
) -> _StepActionSpec:
    """本模块直方动作简写（形态 / 文案由 handler 自己决定）。"""
    return _StepActionSpec(handler, label, style=_STYLE_CUSTOM)


_STEP_ACTION_SPECS: Dict[str, _StepActionSpec] = {
    # 绝区零后勤商店采购：内部完成页签切换 + 逐商品「点商品→确认」循环
    "zzz_shop_buy": _module_action(".zzz_monthly_shop", "buy_shop_groups", "采购完成"),
    # 商店 → 兑换商店 → 目标页签 每月兑换（绝区零信号残响 / 崩铁余烬兑换共用）
    "monthly_exchange": _module_action(
        ".monthly_exchange", "buy_monthly_exchange", "每月兑换完成"),
    # 异环：商城 → 左列猎人交易所 → 逐卡「拉满数量 → 购买 → 二次确认 → 获得物品」买空
    # 清单商品（随版本刷新，version_cycle 门控；卡片只按 OCR 商品名点，拉满数量的两处
    # 无文字操作——拖滑块 / 点「∧」——都必须读回数量 == 库存才算数）。见
    # runtime/nte_hunter_exchange.py
    "nte_hunter_exchange": _module_action(
        ".nte_hunter_exchange", "buy_hunter_exchange", "猎人交易所兑换完成"),
    # 异环：主世界 F4 活动 → 环期赠礼，版本更新第 7 天起领完七日签到十连
    # （见 runtime/nte_version_signin.py；version_cycle 门控 + open_delay_days=6）
    "nte_version_signin": _module_action(
        ".nte_version_signin", "claim_version_signin", "版本七日签到完成"),
    # 崩铁：主世界 F1 旅情事记 → 巡星之礼，版本更新第 7 天起领完七日签到十连
    # （见 runtime/hsr_version_signin.py；version_cycle 门控 + open_delay_days=6）
    "hsr_version_signin": _module_action(
        ".hsr_version_signin", "claim_version_signin", "崩铁版本七日签到完成"),
    # 崩铁：背包 → 贵重物 → 自塑尘脂 → 万能合成机 → 合成到本月上限
    "hsr_resin_craft": _module_action(
        ".hsr_resin_craft", "craft_self_modeling_resin", "自塑尘脂合成完成"),
    # 绝区零：F2 → 训练 → 恶名狩猎 → 库萨里库 → 出战 → 自动战斗 → 周期挑战领取
    "zzz_notorious_hunt": _module_action(
        ".zzz_notorious_hunt", "run_notorious_hunt", "恶名狩猎完成"),
    # 无限暖暖：启动器 → 登录页 → 加载 → 主界面（聊天气泡特征），会换窗口句柄
    "nikki_enter_game": _module_action(
        ".nikki_launcher", "enter_main_interface", "进入主界面成功", style=_STYLE_ENTER),
    # 无限暖暖：L → 奇想日历 → 奇迹之冠搭配赛领奖 → 晶石兑换（每月）
    "nikki_calendar": _module_action(
        ".nikki_calendar", "run_nikki_calendar_flow", "奇想日历完成", style=_STYLE_BARE),
    # Qoder：头像 → 权益中心（活动弹窗不会自动出现，必须走常驻入口）
    "qoder_open_campaign": _module_action(
        ".qoder_claim", "open_campaign", "权益中心已打开",
        style=_STYLE_TIMEOUT, timeout_default=20),
    # Qoder：领取结果以 App 自己的日志为准，UI 空跑不算成功（不需要窗口）
    "qoder_verify_claim": _module_action(
        ".qoder_claim", "act_verify_claim", "领取状态确认", style=_STYLE_CONTEXT),
    # 码道 Agent Space：点头像 → 悬停「活动福利」→ 从两四边形连接处进浮层 →
    # 点「每日领取」。轨迹要求（实测）见 codearts_claim 模块注释。
    "codearts_claim_daily": _module_action(
        ".codearts_claim", "claim_daily", "CodeArts 每日领取完成",
        style=_STYLE_TIMEOUT, timeout_default=90),
    # AStudio：等左下角「限时每日福利」卡片 → 点「领取」→ OCR 三态核验
    # （已领文字或卡片收起才算成功；卡片等不到视为今日已领，幂等出口）。
    "astudio_claim_daily": _module_action(
        ".astudio_claim", "claim_daily", "AStudio 每日福利领取完成",
        style=_STYLE_TIMEOUT, timeout_default=90),
    # 百度搭子：旧版首页签到卡或新版礼盒 → 可用积分 → 积分页签到
    "dumate_claim_daily": _module_action(
        ".dumate_claim", "claim_daily", "DuMate 每日签到完成",
        style=_STYLE_TIMEOUT, timeout_default=120),
    # 灵犀 AI 助手：左下角「AI每日畅想计划」卡片 → 「立即领取」→ 核验弹窗 → 关弹窗。
    # 卡片找不到直接失败，不按幂等成功糊弄（卡片有独立 × 关闭按钮，缺席不能证明已领）。
    "lingxi_claim_daily": _module_action(
        ".lingxi_claim", "claim_daily", "灵犀每日算力豆领取完成",
        style=_STYLE_TIMEOUT, timeout_default=90),
    # SCNet 计算服务：v4.4.1 左下铃铛「通知与动态」/ 事件卡片（兼容 v4.2.2 活动福利）→
    # 点「立即领取」→ fail-closed 核验「领取成功 / 今日已领取」。
    "scnet_claim_daily": _module_action(
        ".scnet_claim", "claim_daily", "SCNet 每日免费 Tokens 领取完成",
        style=_STYLE_TIMEOUT, timeout_default=90),
    # 商汤小浣熊：左下角「今日积分待领取 300」卡片 → 点「领取积分」→ 三态识别
    "raccoon_claim_daily": _module_action(
        ".raccoon_claim", "act_claim_daily", "小浣熊每日积分领取完成", style=_STYLE_CONTEXT),
    # 豆包工作：左侧栏底部「今日签到领 200 额度」卡片 → 点「立即签到」→
    # 核验卡片消失 / 已签态 / 应用前端日志今日签到记录（全 OCR 零模板）
    "doubaowork_claim_daily": _module_action(
        ".doubaowork_claim", "claim_daily", "豆包工作每日签到完成",
        style=_STYLE_TIMEOUT, timeout_default=90),
    # 「打开一次再关闭」型羊毛任务的收尾（商汤小浣熊 / 豆包工作）
    "wool_open_close_app": _module_action(
        ".wool_app_session", "act_open_close_app", "打开即关完成", style=_STYLE_CONTEXT),
    # MiniMax：关掉「更新已来」公告弹窗（非致命，关不掉也继续）
    "wool_dismiss_update": _module_action(
        ".wool_claim_logs", "act_dismiss_update", "公告弹窗", style=_STYLE_CONTEXT),
    # MiniMax/TRAE/WorkBuddy：以接口日志为准，避免 UI 确认误报
    "wool_verify_log": _module_action(
        ".wool_claim_logs", "act_verify_log", "日志确认成功", style=_STYLE_CONTEXT),
    # 绝区零：场景登记表校正——把画面从任意状态（登录页/月卡弹窗/功能菜单/商店页
    # 残留）拉回大世界（2026-11-08 #219/#220：后台月/周任务假设冷启动登录态，异常
    # 收尾的画面状态下进入段语义全面失效），会换窗口句柄。
    "zzz_enter_main": _module_action(
        ".zzz_scene", "enter_main_interface", "场景校正完成",
        style=_STYLE_ENTER, flow_key_kwarg=True),
    # 崩铁：复刻 March7th 的进入方法（点击进入 → 主界面特征连续命中）
    "starrail_enter_main": _module_action(
        ".starrail_launcher", "enter_main_interface", "进入主界面成功", style=_STYLE_ENTER),
    # 原神：复刻 BetterGI GameLoading 的进入方法（点击进入 → 空月祝福 → 派蒙图标）
    "genshin_enter_main": _module_action(
        ".genshin_launcher", "enter_main_interface", "进入主界面成功", style=_STYLE_ENTER),
    # 蓝色星原：移植 ok-ap 的已知子页 ESC + 登录/确认/领奖弹窗恢复链
    "azur_enter_main": _module_action(
        ".azur_promilia_launcher", "enter_main_interface", "进入主世界成功",
        style=_STYLE_ENTER, flow_key_kwarg=True),
    # 逆水寒手游：日课 → 游历（F1 青崖书 → 推荐区「游历」卡 → 任务标记 → 屏幕中心
    # 连点推进，出现选项或「点击空白」提示即停 → 「奖励领取」→ 小镇 F2 收菜 →
    # ESC 回大世界）。OCR 认页 + 三处熔断；任务标记只认 color_match 彩色模板或
    # 逐个验证的候选比例坐标，两样都没配就诚实失败（见 runtime/nshm_youli.py）。
    "nshm_youli": _module_action(
        ".nshm_youli", "run_youli_daily", "游历完成"),
    # 逆水寒手游：日课「青崖书看板」——推荐区五卡状态（OCR 认「领取」水印判可领 + 卡名）
    # → 逐个领取 → 游历 / 朋友圈子任务（无固定先后，每轮重新读板再挑）→ 不认识的卡
    # 点右上角刷新 → 点左下 100 进度节点 → ESC 回大世界。见 runtime/nshm_daily.py。
    "nshm_daily": _module_action(
        ".nshm_daily", "run_daily_board", "日课完成"),
    # 逆水寒手游：回赞（主世界 ESC → 主页 → 详情 → 记录 → 当天记录点头像 → 进入个人主页
    # → 点赞 → ESC 一次回记录 → 重复 → 回主世界）。见 runtime/nshm_like_back.py。
    "nshm_like_back": _module_action(
        ".nshm_like_back", "run_like_back", "回赞完成"),
    # 脚本任务清单同步：点标签页 → 滚动扫描 → 勾选新出现条目（XM/CJ）
    "script_checklist_sync": _module_action(
        ".script_checklist", "act_sync_checklist", "清单同步完成", style=_STYLE_CONTEXT),
    # 通用扫描码按键（内部自带 OCR 复验与重按循环，成功日志由实现自己打）
    "press_key": _custom_action(_act_press_key),
    # 以应用自己的日志为准的等待/核验步（含 optional_if_missing 跳过语义）
    "wait_for_log": _module_action(
        ".wool_claim_logs", "act_wait_for_log", "日志核验通过", style=_STYLE_CONTEXT),
    # 通用「等界面忙态消失」前置闸（2026-12-22 鸣潮 4.0 更新日）：版本更新日客户端
    # 进游戏后还要下游戏内资源包，主世界就绪步 ESC 全空判失败、一次下载撞 4 轮留
    # 8 张取证图（#998/#999/#1001/#1003）。窗口 OCR 看到 target_text 就静默轮询等
    # 它消失（连续 absent_confirm_rounds 轮不见才算），平时第一轮即过零开销；
    # 超时判真失败。见 _act_wait_text_absent
    "wait_text_absent": _custom_action(_act_wait_text_absent, "等待界面就绪"),
}


def _run_step_action(spec: _StepActionSpec, ctx: _StepActionContext) -> _StepActionResult:
    """按规格执行一个内建动作（懒导入 + 形态分派）。

    为什么懒导入：这 23 个动作背后是 20 个模块，顶层导入会把 win32 / OCR 与各
    游戏专属依赖在启动期一次性拉起（CLI 只跑一个流程却要加载全部）。
    """
    if spec.style == _STYLE_CUSTOM:
        return spec.target(ctx)
    imported = importlib.import_module(spec.module, __package__)
    return _STEP_ACTION_STYLES[spec.style](getattr(imported, spec.target), spec, ctx)


def _dispatch_step_action(
    *,
    logger: logging.Logger,
    flow_key: str,
    step: dict,
    name: str,
    step_no: int,
    action: str,
    hwnd: int,
    pid: Optional[int],
    scales: List[float],
    confidences: List[float],
    stop_check: Optional[Callable[[], bool]],
    reused_window: bool = False,
    launched_after: float = 0.0,
    steps_hit_ts: Optional[Dict[str, float]] = None,
    flow_started_ts: float = 0.0,
    flow_cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str, int, Optional[int]]:
    """执行内建动作步骤（采购/兑换/进入主界面/羊毛领取/日志核验）。

    返回 (是否成功, 失败说明, 最新 hwnd, 最新 pid)：进入游戏类动作会把窗口切到
    游戏本体，调用方必须用返回值覆盖本地 hwnd/pid。

    大部分参数只是转进 `_StepActionContext`：`reused_window` /
    `launched_after` / `steps_hit_ts` / `flow_started_ts` 只有
    `wool_open_close_app` 与 `wait_for_log` 会读，其余动作原样忽略。

    成功日志与失败前缀在这里统一生成，实现只回原始说明 —— 改造前是每个分支各写
    一份，措辞漂移过好几轮（`步骤失败:` 里漏流程前缀之类）。
    """
    spec = _STEP_ACTION_SPECS.get(action)
    if spec is None:
        return False, f"[{flow_key}] 未知动作: {action}", hwnd, pid

    ctx = _StepActionContext(
        logger=logger,
        flow_key=flow_key,
        step=step,
        name=name,
        step_no=step_no,
        hwnd=hwnd,
        pid=pid,
        scales=scales,
        confidences=confidences,
        stop_check=stop_check,
        reused_window=reused_window,
        launched_after=launched_after,
        steps_hit_ts=steps_hit_ts,
        flow_started_ts=flow_started_ts,
        flow_cfg=flow_cfg,
    )
    # 2026-12-13 #802/#804：内建动作抛异常时，模块自己的取证点多半在 return 路径上，
    # 异常会直接穿过去（日课看板就是二元解包当场炸，_record_failure 一行没跑）。这里是
    # 25 个内建动作的唯一入口，注册表 _STEP_ACTION_SPECS 以后新增动作自动被覆盖。
    # 守卫只负责在窗口还活着时留证（截图 + 当帧 OCR），异常原样抛给调用方照旧收口。
    from .evidence_guard import evidence_on_exception

    with evidence_on_exception(
        logger, flow_key, f"步骤{step_no} {name}（{action}）", hwnd=hwnd
    ):
        ok, msg, hwnd, pid = _run_step_action(spec, ctx)
    if ok:
        # label 为空 = 该动作自己打过程日志；msg 为空 = 没什么好汇报的（如
        # wait_for_log 的 optional 跳过），都不补成功行。
        if spec.label and msg:
            logger.info('[%s] 步骤%s%s: %s', flow_key, step_no, spec.label, msg)
        return True, "", hwnd, pid
    return False, f"[{flow_key}] 步骤失败: {name} ({msg})", hwnd, pid





def _collect_failure_evidence(
    *,
    logger: logging.Logger,
    flow_key: str,
    step: dict,
    name: str,
    step_no: int,
    action: str,
    target_texts: List[str],
    template: str,
    hwnd: int,
    retry_count: int,
    max_attempts: int,
    step_enable_ocr: bool,
    error: str = "未匹配模板/OCR（超过重试上限）",
    log_panel_frac=None,
) -> None:
    """步骤重试耗尽时抓当帧 OCR + 截图并落库（一次识别，两处复用）。

    error 允许调用方覆盖：2026-11-03 崩铁自塑尘脂是 action 分支自己失败返回，
    以前只把原因写进日报一行，日志和 flow_failures 全空，事后查不出点歪在哪。

    log_panel_frac：日志面板相对区域，取不到时用步骤自己的 ocr_region_frac。
    小字面板单独裁剪放大再识别（见 runtime/log_panel_ocr.py），识别行写进
    extra["log_panel_texts"] 并打一条 warning——CJ「确认开打」那类步骤的
    成败证据就在面板上，整窗 OCR 只会剩下时间戳。
    """
    ocr_results = None
    try:
        from .ocr_click_tester import ocr_window_content, _get_precision_engine
        # ocr_precision 步骤的失败取证也用高精度引擎（记录更完整的当帧文字）
        prec_engine = None
        if step.get("ocr_precision"):
            try:
                prec_engine = _get_precision_engine(logger)
            except Exception as exc:
                logger.debug('[%s] 取证高精度引擎获取失败: %s', flow_key, exc)
        results = ocr_window_content(logger, hwnd=hwnd, engine=prec_engine)
        if results:
            logger.warning('[%s] 步骤失败时屏幕文字:', flow_key)
            for r in results[:10]:
                logger.warning('  - "%s" (置信度: %.2f) @ %s', r['text'], r['confidence'], r['center'])
        ocr_results = results
    except Exception as exc:
        logger.debug("[%s] 输出 OCR 失败样本异常: %s", flow_key, exc)
    # 失败取证：截图 + 当帧文字 + 结构化落库（复用上面的 OCR 结果，
    # 不重复识别），供 tools/flow_failure_report.py 事后聚合分析
    # 日志面板小字单独再识别一次（区域优先步骤自己的 ocr_region_frac，
    # 其次流程级 log_panel_ocr.region_frac；都没有就不做，不知道面板在哪）
    panel: Dict[str, Any] = {}
    try:
        from .log_panel_ocr import capture_log_panel

        panel = capture_log_panel(
            logger,
            hwnd,
            frac=step.get("ocr_region_frac") or log_panel_frac,
            tag=f"{flow_key}_{name}",
        )
        for line in (panel.get("lines") or [])[:12]:
            logger.warning('[%s] 日志面板原文: %s', flow_key, line)
    except Exception as exc:
        logger.debug("[%s] 日志面板取证异常（已忽略）: %s", flow_key, exc)
    try:
        from .flow_diagnostics import record_failure

        record_failure(
            logger,
            flow_key=flow_key,
            step=name,
            error=str(error or "未匹配模板/OCR（超过重试上限）"),
            hwnd=hwnd,
            retry_count=retry_count,
            ocr_results=ocr_results,
            extra={
                "step_no": step_no,
                "step_action": action,
                "target_texts": target_texts if step_enable_ocr else [],
                "template": template or "",
                "ocr_match_mode": str(step.get("ocr_match_mode") or ""),
                "ocr_anchor": step.get("ocr_anchor"),
                "max_attempts": max_attempts,
                "kind": "flow_step",
                "log_panel_texts": panel.get("lines") or [],
                "log_panel_region": panel.get("region"),
                "log_panel_scale": panel.get("scale") or 0,
                "log_panel_note": panel.get("reason") or "",
            },
        )
    except Exception as exc:
        logger.debug("[%s] 记录失败诊断异常: %s", flow_key, exc)



def _resolve_start_guard(
    cfg: dict,
    flow_key: str,
    hwnd: int,
    scales,
    confidences,
    steps_len: int,
    logger,
) -> Tuple[int, set]:
    """统一入口守卫：优先从主界面开始（2026-11-04 定案，参照白荆）。

    - `start_from_main`: {"template": 主界面模板, "skip_to_step": N}
      模板命中 → 从第 N 步开始，不再做进入操作。
    - `skip_steps_if_process`: {"process_name": 进程名, "steps": [1-based...]}
      游戏进程已在运行 → 跳过这些启动器步骤（例如异环已在游戏里）。

    返回 (起始索引, 需要跳过的 0-based 步骤索引集合)。
    """
    skip_indices: set = set()
    start_index = 0
    guard = cfg.get("start_from_main")
    if isinstance(guard, dict):
        guard_tpl = str(guard.get("template") or cfg.get("exit_marker_template") or "").strip()
        try:
            skip_to = int(guard.get("skip_to_step", 1))
        except (TypeError, ValueError):
            skip_to = 1
        if guard_tpl and skip_to > 1:
            guard_rect = _window_rect(hwnd)
            if guard_rect and _locate_template_on_screen(
                guard_tpl, guard_rect, scales, confidences, throttle_sec=0.0
            ):
                start_index = max(0, min(skip_to - 1, max(0, steps_len - 1)))
                logger.info(
                    '[%s] 已在主界面（%s 命中），跳过前 %s 步', flow_key, os.path.basename(guard_tpl), start_index
                )
    proc_guard = cfg.get("skip_steps_if_process")
    if isinstance(proc_guard, dict) and str(proc_guard.get("process_name") or "").strip():
        proc_name = str(proc_guard["process_name"]).strip()
        try:
            running = any(
                (p.info.get("name") or "").strip().lower() == proc_name.lower()
                for p in psutil.process_iter(["name"])
            )
        except Exception:
            running = False
        if running:
            for raw_no in proc_guard.get("steps") or []:
                try:
                    skip_indices.add(int(raw_no) - 1)
                except (TypeError, ValueError):
                    continue
            if skip_indices:
                logger.info(
                    '[%s] 进程 %s 已在运行，跳过步骤 %s（不再走启动器）', flow_key, proc_name, sorted(n + 1 for n in skip_indices)
                )
    return start_index, skip_indices


# ── 第三方脚本版本跟踪（XM/CJ 这类 exe 名带版本的流程）────────────────────────
# XM Seer脱机日常 ver 2.6.21 / 重聚脱机巅峰【2.8.7】：脚本频繁更新且老版本会被
# 服务端拒用。启动时解析版本并记录到 data/cache/flow_script_versions.json，
# 版本变化（更新后首跑）打显式日志，日报/排障一眼可见。
_SCRIPT_VERSION_PATTERNS = (
    re.compile(r"【([0-9]+(?:\.[0-9]+){1,3})】"),
    re.compile(r"\bver\s*[:：]?\s*([0-9]+(?:\.[0-9]+){1,3})", re.IGNORECASE),
)
_SCRIPT_VERSION_STATE = CACHE_DIR / "flow_script_versions.json"


def _detect_script_version(text: str) -> str:
    """从脚本 exe 路径/窗口标题解析版本号；解析不到返回空串。"""
    for pattern in _SCRIPT_VERSION_PATTERNS:
        m = pattern.search(text or "")
        if m:
            return m.group(1)
    return ""


def _log_script_version(flow_key: str, exe_path: str, logger: logging.Logger) -> None:
    """启动时记录脚本版本；与上次相比有变化时打更新首跑提示。"""
    version = _detect_script_version(exe_path)
    if not version:
        return
    prev = ""
    state: Dict[str, Any] = {}
    try:
        state = json.loads(_SCRIPT_VERSION_STATE.read_text(encoding="utf-8"))
        prev = str(state.get(flow_key) or "")
    except FileNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001 - 状态文件损坏只影响提示，不影响流程
        logger.debug('[%s] 读取脚本版本状态失败: %s', flow_key, exc)
    if prev and prev != version:
        logger.info(
            '[%s] 脚本版本变化: %s -> %s（更新后首跑；更新提示由前置「检查更新」步骤自动点掉）', flow_key, prev, version
        )
    else:
        logger.info('[%s] 脚本版本: %s', flow_key, version)
    if prev != version:
        try:
            state[flow_key] = version
            _SCRIPT_VERSION_STATE.parent.mkdir(parents=True, exist_ok=True)
            _SCRIPT_VERSION_STATE.write_text(
                json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            ensure_owner_full_control(_SCRIPT_VERSION_STATE)
        except Exception as exc:  # noqa: BLE001 - 同上，展示性状态，失败不影响流程
            logger.debug('[%s] 写脚本版本状态失败: %s', flow_key, exc)


def _script_ver_tuple(version: str) -> Tuple[int, ...]:
    """XM 系脚本版本按位比较：末段一位数补零成两位（2.6.5 → 2.6.50）。

    作者口径（2026-11-07 复盘说明）：2.6.5 实际是 2.6.50，小修 bug 出
    2.6.51，大改动加功能才进 2.6.6。直接按数值比 5 < 41 会把新版本判旧；
    末段补零后 50 > 41，与实测更新序列（2.6.11→2.6.2→2.6.21→2.6.41→2.6.5）
    完全单调。解析失败返回空元组。
    """
    parts: List[int] = []
    segs = version.split(".")
    for idx, seg in enumerate(segs):
        try:
            num = int(seg)
        except ValueError:
            return tuple()
        if idx == len(segs) - 1 and len(seg) == 1:
            num *= 10
        parts.append(num)
    return tuple(parts)


def _pe_file_complete(path: str) -> bool:
    """轻量 PE 完整性校验：节表声明的原始数据不得超出文件实际大小。

    2026-11-15 XM 事故（#357）：脚本把新版 exe 下载到同目录（同名基础名 + 更高
    版本号），下载还没写完文件名就已可见；换血逻辑只比版本号就认定"新版已落地"，
    立刻杀掉正在下载的旧进程 → 下载中断 → 新版 exe 被截断（实测 PE 声明
    23,666,688 字节、实际 16,660,480，缺 7.0MB）→ 启动报 WinError 193
    「不是有效的 Win32 应用程序」，整轮失败。这里只判"文件下全了没"，不解析
    导入表/签名，成本是读一个头缓冲。
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    if size < 0x40:
        return False
    try:
        with open(path, "rb") as f:
            head = f.read(min(size, 0x10000))
    except OSError:
        return False
    if head[:2] != b"MZ":
        return False
    e_lfanew = int.from_bytes(head[0x3C:0x40], "little")
    if e_lfanew < 0x40 or e_lfanew + 24 > len(head):
        return False
    if head[e_lfanew:e_lfanew + 4] != b"PE\x00\x00":
        return False
    num_sections = int.from_bytes(head[e_lfanew + 6:e_lfanew + 8], "little")
    opt_size = int.from_bytes(head[e_lfanew + 20:e_lfanew + 22], "little")
    opt_off = e_lfanew + 24
    if opt_size < 64 or opt_off + opt_size > len(head):
        return False
    if int.from_bytes(head[opt_off:opt_off + 2], "little") not in (0x10B, 0x20B):
        return False
    if int.from_bytes(head[opt_off + 56:opt_off + 60], "little") <= 0:
        return False
    sec_off = opt_off + opt_size
    for idx in range(num_sections):
        off = sec_off + idx * 40
        if off + 40 > len(head):
            return False
        raw_size = int.from_bytes(head[off + 16:off + 20], "little")
        raw_ptr = int.from_bytes(head[off + 20:off + 24], "little")
        if raw_ptr + raw_size > size:
            return False
    return True


def _find_newer_script_exe(exe_path: str, *, since_ts: float = 0.0) -> str:
    """在同目录找「同名基础名、更新版本」的脚本 exe；没有返回空串。

    CJ/XM 的更新机制是下载新版本 exe 到同目录（新旧并存，如
    重聚脱机巅峰【2.8.7】.exe + 【2.8.8】.exe）。版本按位比较（末段补零，
    见 _script_ver_tuple）；exe 名解析不出版本时退回 mtime（更新点击之后
    新落地的算新版本）。目录里还有 HoYo.Gacha.exe 等无关程序，必须按
    基础名过滤。
    """
    path = Path(exe_path)
    base = re.sub(r"【[^】]*】|\bver\s*.*$", "", path.stem, flags=re.IGNORECASE).strip()
    if not base:
        return ""
    current_ver = _detect_script_version(exe_path)
    current_tuple = _script_ver_tuple(current_ver) if current_ver else None
    best, best_key = "", None
    try:
        for cand in path.parent.glob("*.exe"):
            if os.path.abspath(cand) == os.path.abspath(exe_path):
                continue
            if not cand.name.startswith(base):
                continue
            if not _pe_file_complete(str(cand)):
                # 下载中途的半成品：版本号再新也不能用（2026-11-15 XM 截断事故 #357）
                logging.getLogger("GameAutomation").debug('跳过未下载完整的脚本 exe: %s', cand)
                continue
            cand_ver = _detect_script_version(cand.name)
            cand_tuple = _script_ver_tuple(cand_ver) if cand_ver else None
            if current_tuple and cand_tuple:
                # 版本可比较：严格更大才算新
                if cand_tuple > current_tuple and (best_key is None or cand_tuple > best_key):
                    best, best_key = str(cand), cand_tuple
            elif since_ts > 0:
                # 任一侧解析不出版本 → 退回 mtime 锚点
                try:
                    m = cand.stat().st_mtime
                except OSError:
                    continue
                if m >= since_ts and (best_key is None or m > best_key):
                    best, best_key = str(cand), m
    except OSError as exc:
        logging.getLogger("GameAutomation").debug('扫描脚本目录失败: %s', exc)
        return ""
    return best


def _wait_script_update_exe(
    exe_path: str,
    *,
    since_ts: float,
    timeout_sec: int,
    stop_check: Optional[Callable[[], bool]],
    logger: logging.Logger,
    flow_key: str,
) -> str:
    """轮询等待更新下载的新版本 exe 落地；超时/停止返回空串。"""
    deadline = time.time() + max(30, timeout_sec)
    while time.time() < deadline:
        if _stop_requested(stop_check):
            return ""
        _heartbeat_beat()
        newer = _find_newer_script_exe(exe_path, since_ts=since_ts)
        if newer:
            return newer
        if not _sleep_interruptible(5, stop_check):
            return ""
    logger.info('[%s] 等待新版本 exe 超时（%ss）', flow_key, timeout_sec)
    return ""


def _delete_old_script_exe(
    old_exe_path: str, *, new_exe_path: str, logger: logging.Logger, flow_key: str
) -> bool:
    """更新换血后删除旧版本 exe（口径：同目录新旧并存，删旧用新）。

    返回 True = 旧文件已不存在（删成功或本来就没有）；False = 仍在（被占用/权限不足）。
    失败不在这里重试，由调用方记入 `pending_old_script_exes`，流程结束后统一重试
    （2026-12-23：11-29 CJ 2.9.1→2.9.2 删除 WinError 5 只记 warning 不重试，
    11-14 2.8.9→2.9.1 换血启动新版本失败更是没走到删除——两个旧 exe 都永久残留）。
    """
    if not old_exe_path or os.path.abspath(old_exe_path) == os.path.abspath(new_exe_path):
        return True
    try:
        os.remove(old_exe_path)
        logger.info('[%s] 已删除旧版本脚本: %s', flow_key, old_exe_path)
        return True
    except FileNotFoundError:
        return True
    except Exception as exc:  # noqa: BLE001 - 旧文件可能被占用/权限不足，删除失败不影响流程
        logger.warning('[%s] 删除旧版本脚本失败（不影响使用）: %s', flow_key, exc)
        return False


def _retry_delete_old_script_exes(
    old_exe_paths: List[str],
    *,
    logger: logging.Logger,
    flow_key: str,
    attempts: int = 3,
    interval_sec: float = 1.0,
) -> None:
    """流程结束后重试删除本轮换血遗留的旧版本 exe（2026-12-23）。

    只清理本轮换血自己产生的旧 exe（调用方登记），不扫目录、不碰其它文件。
    最多重试 attempts 次（间隔 interval_sec 秒），仍失败只记 warning 不影响流程结果。
    """
    for path in list(old_exe_paths or []):
        if not path:
            continue
        if not os.path.exists(path):
            continue
        for attempt in range(1, max(1, int(attempts)) + 1):
            try:
                os.remove(path)
                logger.info('[%s] 流程结束后重试删除旧版本脚本成功: %s', flow_key, path)
                break
            except FileNotFoundError:
                break
            except Exception as exc:  # noqa: BLE001
                if attempt >= attempts:
                    logger.warning(
                        '[%s] 流程结束后重试删除旧版本脚本仍失败（已试 %s 次）: %s: %s',
                        flow_key, attempts, path, exc,
                    )
                else:
                    time.sleep(interval_sec)


# ── 全屏遮罩/活动弹窗兜底（2026-11-26 WorkBuddy 成长计划事故）──────────────
# 事故：点完「立即领取」后 WorkBuddy 弹出「WorkBuddy 成长计划」整屏遮罩，左侧头像
# 菜单被压住；步骤6「重新点击菜单里的Buddy加油站」纯 OCR 找字必然 0 命中，
# on_fail=retry_prev 回退步骤5（头像模板同样被盖住）→ 回步骤6 死循环，
# 21:03:56→21:05:14 连续 4 轮后记失败 #514，当日 WORKBUDDY 记 ❌。
#
# 这类"应用自己弹的活动页/遮罩"无法在步骤里预先配出元素（遮罩上的 ✕ 不带文字，
# 步骤级 dismiss_texts 要求按钮上有字），只能按「遮罩特征文字」识别、再按配置的
# 动作（扫描码按键 / ✕ 模板 / 比例坐标点）尝试关闭。配置在流程级 overlay_guard
# （见 flow_configs.json WORKBUDDY）；不配就完全零开销——连一次 OCR 都不做。


def _resolve_overlay_template(template: str) -> str:
    """遮罩动作的模板路径：先按当前目录（与步骤 template 同口径），再回退仓库根。"""
    path = str(template or "").strip()
    if not path:
        return ""
    if os.path.isabs(path):
        return path if os.path.exists(path) else ""
    if os.path.exists(path):
        return path
    # 与 _normalize_flow_paths 同源：模板相对路径锚在项目根，仓库整体迁移不失效
    candidate = os.path.join(str(BASE_DIR), path)
    return candidate if os.path.exists(candidate) else ""


def _match_overlay_signatures(texts, patterns) -> List[str]:
    """纯函数：当帧 OCR 文字里命中了几条遮罩特征（两边归一化后包含即算命中）。

    归一化复用 ocr_click_tester._normalize_text（去空白/省略号）：onnxocr 会把
    "我的 Buddy" 这类混排稳定拆成带空格的片段，原始子串匹配会永远落空。
    """
    from .ocr_click_tester import _normalize_text

    pattern_list = [str(p or "").strip() for p in (patterns or []) if str(p or "").strip()]
    if not pattern_list:
        return []
    norms = [(_normalize_text(p), p) for p in pattern_list]
    hits: List[str] = []
    for raw in texts or []:
        norm = _normalize_text(str(raw or ""))
        if not norm:
            continue
        for pat_norm, pat in norms:
            if pat_norm and pat_norm in norm and pat not in hits:
                hits.append(pat)
                break
    return hits


def _overlay_signature_hits(
    logger: logging.Logger, hwnd: int, texts, band=None
) -> List[str]:
    """当帧窗口 OCR 一次，返回命中的遮罩特征文字列表。

    band：可选的窗口比例区域 (x0,y0,x1,y1)，只统计落在区域内的特征文字。
    用来排除「同一文案出现在页头/促销位」的误报：2026-12-04 MiniMax 那帧里，
    顶部「升级套餐×」横幅和公告卡同屏，全窗匹配会把横幅也当成遮罩特征。
    """
    from .ocr_click_tester import _ocr_scan

    patterns = [str(t or "").strip() for t in (texts or []) if str(t or "").strip()]
    if not patterns:
        return []
    results, _img, _region = _ocr_scan(logger=logger, hwnd=hwnd)
    items = list(results or [])
    if band:
        try:
            from .flow_vision import band_contains

            rect = _window_rect(hwnd)
            if rect:
                items = [it for it in items if band_contains(rect, band, it.get("center"))]
        except Exception as exc:  # noqa: BLE001 - 区域过滤失败退回全窗，不影响主判定
            logger.debug("遮罩特征区域过滤失败，按全窗统计: %s", exc)
    return _match_overlay_signatures(
        [str(item.get("text") or "") for item in items], patterns
    )


def _run_anchor_click(
    logger: logging.Logger,
    flow_key: str,
    hwnd: int,
    action: Dict,
) -> bool:
    """「锚点 + 偏移」点关闭按钮：先用 OCR 找锚点文字，再按固定像素偏移点。

    为什么需要这种动作（2026-11-26 #513 / 2026-12-04 #652）：公告卡右上角的
    × 只有十几像素，整窗 OCR 经常认不出来，而且不同卡面的「标题→×」偏移不一样；
    但「通栏 CTA（立即体验）→×」的偏移在两版卡面上是一致的。于是把它做成
    通用动作：锚点文字由配置给、偏移由配置给，点之前先在小区域里再 OCR 一次
    找 ×/X 字形，找到了就点真图标，找不到才点外推点。
    """
    if str((action or {}).get("type") or "").strip().lower() != "anchor_click":
        return False
    from .ocr_click_tester import ocr_window_content

    from .flow_vision import find_text_anchor, refine_glyph_near

    rect = _window_rect(hwnd)
    if not rect:
        return False
    texts = _normalize_target_text_candidates(
        action.get("anchor_texts") or action.get("anchor")
    )
    if not texts:
        logger.warning('[%s] 遮罩兜底：anchor_click 未配置 anchor_texts', flow_key)
        return False
    try:
        results = ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - 扫描失败就当没找到
        logger.debug('[%s] 遮罩兜底：anchor_click OCR 失败: %s', flow_key, exc)
        return False
    anchor, matched = find_text_anchor(results, rect, texts, band=action.get("band"))
    if anchor is None:
        logger.info('[%s] 遮罩兜底：锚点文字 %s 不在场，跳过 anchor_click', flow_key, texts)
        return False
    try:
        off = action.get("offset") or (0, 0)
        px = int(anchor["center"][0]) + int(off[0])
        py = int(anchor["center"][1]) + int(off[1])
    except (TypeError, ValueError, KeyError):
        return False
    glyphs = tuple(action.get("glyphs") or ("×", "x", "X", "✕"))
    refined = refine_glyph_near(
        logger, hwnd, px, py, glyphs, action.get("refine_region") or (180, 140)
    )
    if refined:
        px, py = int(refined[0]), int(refined[1])
    left, top, win_w, win_h = rect
    lx, ly = px - left, py - top
    if not (0 <= lx < win_w and 0 <= ly < win_h):
        logger.info('[%s] 遮罩兜底：anchor_click 目标点出窗 (%s,%s)，跳过', flow_key, lx, ly)
        return False
    clicked = _click_window_local(hwnd, lx, ly, clicks=1, background=False)
    logger.info(
        '[%s] 遮罩兜底：anchor_click 锚点「%s」-> 点击 %s 窗口内(%s,%s) -> %s',
        flow_key,
        matched,
        '精修X' if refined else '偏移点',
        lx,
        ly,
        clicked,
    )
    return clicked is not False


# UIA 关闭动作默认排除词：促销浮窗上的 CTA（立即升级/免费领取…）Name 里
# 常含这些词，uia_close 绝不能把 CTA 当关闭钮点下去（开通会员=真实扣费）。
DEFAULT_UIA_EXCLUDE_WORDS = ("升级", "立即", "获取", "领取", "购买", "支付", "订阅", "开通")


def _run_uia_close(
    logger: logging.Logger,
    flow_key: str,
    hwnd: int,
    action: Dict,
) -> bool:
    """用 UIA 控件树找浮窗/弹窗的「关闭」按钮并点击（语义级兜底动作）。

    为什么需要（2026-12-10 TRAE #745/#749）：促销浮窗随运营物料换版，
    OCR 锚点偏移 / 小图标模板都可能失配（两次实测：#733 量的 × 偏了
    106px、视觉模型报的 × 是幻觉）；但 Electron 应用的 web 内容经
    Chromium UIA 桥暴露控件树，关闭按钮的 Name（aria-label，通常
    「关闭」/「Close」）跨版式稳定——文案、布局、图标怎么换，语义不变。

    安全边界（先于一切）：
    - 只点 Name 匹配的 Button；Name 含排除词（升级/立即/获取/领取…）
      的一律跳过，绝不碰「立即升级」这类 CTA（点了就是开通会员扣费）；
    - region（窗口比例框）限定按钮中心必须落在浮窗区，把顶栏关闭钮、
      页面上其他「关闭」都排除在外；
    - 依赖缺失 / 树不可用 / 找不到按钮一律 return False，由链上后续
      动作兜底，绝不抛异常打断流程。
    """
    if str((action or {}).get("type") or "").strip().lower() != "uia_close":
        return False
    names = [
        str(n).strip()
        for n in (action.get("names") or ("关闭", "Close"))
        if str(n or "").strip()
    ]
    if not names:
        logger.warning('[%s] 遮罩兜底：uia_close 未配置 names', flow_key)
        return False
    excludes = [
        str(w).strip()
        for w in (action.get("exclude_names") or DEFAULT_UIA_EXCLUDE_WORDS)
        if str(w or "").strip()
    ]
    try:
        import comtypes
        import comtypes.client
    except ImportError as exc:
        logger.debug('[%s] 遮罩兜底：uia_close 缺 comtypes 依赖，跳过: %s', flow_key, exc)
        return False
    # 已初始化/初始化失败都让后续调用自己暴露
    with contextlib.suppress(Exception):
        comtypes.CoInitialize()
    try:
        comtypes.client.GetModule("UIAutomationCore.dll")
        import comtypes.gen.UIAutomationClient as UIAC

        uia = comtypes.client.CreateObject(
            UIAC.CUIAutomation, interface=UIAC.IUIAutomation
        )
        root = uia.ElementFromHandle(int(hwnd))
        cond = uia.CreatePropertyCondition(
            UIAC.UIA_ControlTypePropertyId, UIAC.UIA_ButtonControlTypeId
        )
        found = root.FindAll(UIAC.TreeScope_Descendants, cond)
    except Exception as exc:  # noqa: BLE001 - 句柄失效/树不可用都按没找到处理
        logger.debug('[%s] 遮罩兜底：uia_close 控件树不可用: %s', flow_key, exc)
        return False

    rect = _window_rect(hwnd)
    region = action.get("region")
    count = int(getattr(found, "Length", 0) or 0)
    for i in range(count):
        try:
            el = found.Element(i)
            name = str(el.CurrentName or "")
        except Exception:  # noqa: BLE001 - 单个元素异常不影响其余
            continue
        if not name:
            continue
        if not any(n.lower() in name.lower() for n in names):
            continue
        if any(w in name for w in excludes):
            continue
        try:
            r = el.CurrentBoundingRectangle
        except Exception:  # noqa: BLE001
            continue
        cx = int((r.left + r.right) / 2)
        cy = int((r.top + r.bottom) / 2)
        if rect and region:
            try:
                x0, y0, x1, y1 = (float(v) for v in region)
            except (TypeError, ValueError):
                pass
            else:
                left, top, w, h = rect
                fx = (cx - left) / max(1, w)
                fy = (cy - top) / max(1, h)
                if not (x0 <= fx <= x1 and y0 <= fy <= y1):
                    continue
        if rect is None:
            logger.debug('[%s] 遮罩兜底：uia_close 窗口 rect 不可用，跳过点击', flow_key)
            return False
        lx, ly = cx - rect[0], cy - rect[1]
        clicked = _click_window_local(hwnd, lx, ly, clicks=1, background=False)
        logger.info(
            '[%s] 遮罩兜底：uia_close 按钮「%s」@ 局部(%s,%s) -> %s', flow_key, name, lx, ly, clicked
        )
        return clicked is not False
    logger.info(
        '[%s] 遮罩兜底：uia_close 遍历 %s 个按钮，无 Name 匹配 %s 的目标', flow_key, count, names
    )
    return False


def _run_overlay_action(
    logger: logging.Logger,
    flow_key: str,
    hwnd: int,
    action: Dict,
    scales,
    confidences,
) -> bool:
    """执行一条遮罩关闭动作，返回是否真的发出了输入（失败不抛）。"""
    kind = str((action or {}).get("type") or "key").strip().lower()
    if kind == "key":
        key = str(action.get("key") or "escape")
        try:
            presses = max(1, int(action.get("presses", 1) or 1))
        except (TypeError, ValueError):
            presses = 1
        _focus_window(hwnd)
        for idx in range(presses):
            press_key_scancode(key)
            if idx < presses - 1:
                time.sleep(0.8)
        logger.info('[%s] 遮罩兜底：已按 %s ×%s（扫描码）', flow_key, key, presses)
        return True
    if kind == "anchor_click":
        return _run_anchor_click(logger, flow_key, hwnd, action)
    if kind == "uia_close":
        return _run_uia_close(logger, flow_key, hwnd, action)
    if kind == "template":
        path = _resolve_overlay_template(str(action.get("template") or ""))
        if not path:
            logger.warning(
                '[%s] 遮罩兜底：关闭模板不存在 %r', flow_key, action.get('template')
            )
            return False
        center = _locate_template_in_window(
            hwnd,
            path,
            action.get("scales") or scales,
            action.get("confidences") or confidences,
            local_region=action.get("region"),
        )
        if not center:
            logger.info(
                '[%s] 遮罩兜底：关闭模板 %s 未命中', flow_key, os.path.basename(path)
            )
            return False
        clicked = _click_window_local(hwnd, center[0], center[1], clicks=1, background=False)
        region_tag = f" [region={action.get('region')}]" if action.get("region") else ""
        logger.info(
            '[%s] 遮罩兜底：点击 %s @ %s%s -> %s', flow_key, os.path.basename(path), center, region_tag, clicked
        )
        return clicked is not False
    if kind == "click_frac":
        rect = _window_rect(hwnd)
        if not rect:
            return False
        try:
            fx = float(action.get("x", 0.5))
            fy = float(action.get("y", 0.5))
        except (TypeError, ValueError):
            return False
        x, y = int(rect[2] * fx), int(rect[3] * fy)
        clicked = _click_window_local(hwnd, x, y, clicks=1, background=False)
        logger.info(
            '[%s] 遮罩兜底：比例点击 (%.3f,%.3f) -> 窗口内(%s,%s) -> %s', flow_key, fx, fy, x, y, clicked
        )
        return clicked is not False
    logger.warning('[%s] 遮罩兜底：未知动作类型 %r', flow_key, kind)
    return False


def _flow_owns_window(cfg: Dict, keywords) -> bool:
    """这条弹窗规则命中的是不是当前流程自己正在驱动的那个应用。

    自动收弹窗绝不能把自己正在点的窗口最小化（MiniMax 流程里把 MiniMax Code
    最小化 = 直接毁掉本次任务）。流程配置里通常只写 window_process_names
    （MINIMAX 的 window_title_keywords 是空的），所以进程名也一起比。
    """
    own = []
    for item in cfg.get("window_title_keywords") or []:
        own.append(str(item or "").strip().lower())
    for proc in cfg.get("window_process_names") or []:
        stem = str(proc or "").strip().lower()
        if stem.endswith(".exe"):
            stem = stem[:-4]
        if stem:
            own.append(stem)
    own = [o for o in own if o]
    if not own:
        return False
    for kw in keywords or []:
        k = str(kw or "").strip().lower()
        if not k:
            continue
        for o in own:
            if k in o or o in k:
                return True
    return False


_LAST_EXTERNAL_POPUP_CHECK: Dict[str, float] = {}


def _dismiss_external_popups(
    logger: logging.Logger, flow_key: str, cfg: Dict, now: Optional[float] = None
) -> int:
    """流程中途复检第三方挡路弹窗（2026-12-04 #652 的通用补漏）。

    dismiss_blocking_popups 只在批次启动前跑一次；可公告卡是启动后十几秒才
    渲染出来的（12-04：11:29:46 启动、11:30:01 扫不到、11:30:12 已在场），
    那一下就永远错过。这里在**每个步骤开始前**按配置间隔复检一次：
      - app_config.popup_dismiss 没开 / 没有规则 → 零开销直接返回；
      - recheck_sec（默认 20s）节流，避免每个步骤都枚举一遍窗口；
      - 命中规则若属于当前流程自己驱动的应用（按 window_title_keywords /
        window_process_names 判定）→ 跳过，绝不自伤。
    """
    try:
        from ..services.popup_dismisser import dismiss_blocking_popups
        from ..settings.manager import get_popup_dismiss_config
    except Exception:  # noqa: BLE001 - 依赖缺失时静默跳过
        return 0
    try:
        conf = get_popup_dismiss_config()
    except Exception as exc:  # noqa: BLE001
        logger.debug('[%s] 弹窗复检读配置失败: %s', flow_key, exc)
        return 0
    if not isinstance(conf, dict) or not conf.get("enabled"):
        return 0
    try:
        interval = float(conf.get("recheck_sec", 20) or 0)
    except (TypeError, ValueError):
        interval = 20.0
    ts = time.time() if now is None else float(now)
    if interval > 0 and ts - float(_LAST_EXTERNAL_POPUP_CHECK.get(flow_key, 0.0)) < interval:
        return 0
    _LAST_EXTERNAL_POPUP_CHECK[flow_key] = ts
    rules = []
    for rule in conf.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        kws = rule.get("title_contains") or []
        if isinstance(kws, str):
            kws = [kws]
        if _flow_owns_window(cfg or {}, kws):
            logger.debug('[%s] 弹窗复检：规则 %s 属于本流程自己的窗口，跳过', flow_key, kws)
            continue
        rules.append(rule)
    if not rules:
        return 0
    try:
        handled = dismiss_blocking_popups({**conf, "rules": rules}, logger)
    except Exception as exc:  # noqa: BLE001 - 清理弹窗失败绝不阻断流程
        logger.debug('[%s] 弹窗复检失败: %s', flow_key, exc)
        return 0
    if handled:
        logger.info('[%s] 流程中复检清理挡路弹窗 %s 个', flow_key, handled)
    return handled


def _overlay_guard_detected(
    logger: logging.Logger,
    flow_key: str,
    hwnd: int,
    guard: Dict,
    texts: List[str],
    require: int,
    band,
    scales,
    confidences,
) -> Tuple[bool, List[str]]:
    """判断遮罩是否仍在场：支持 OCR 特征 texts 与纯图标模板 detect_template。

    2026-12-22 鸣潮公告弹窗（#998/#999/#1001/#1003）：游戏本体弹窗的标题/页签
    文字经常不被 OCR 框出（或被 WGC 窗口捕获排除），但右上角 ✕ 图标在屏幕
    区域稳定可识别。detect_template 只做区域限定的低开销匹配，关闭后同样靠
    它复核是否真的消失。
    """
    hits: List[str] = []
    if texts:
        try:
            hits = _overlay_signature_hits(logger, hwnd, texts, band=band) if band else _overlay_signature_hits(logger, hwnd, texts)
        except Exception as exc:  # noqa: BLE001 - OCR 探测失败按未命中继续看模板
            logger.debug('[%s] 遮罩特征扫描失败: %s', flow_key, exc)
            hits = []
        if len(hits) >= require:
            return True, hits
    detect_template = str(guard.get("detect_template") or "").strip()
    if detect_template:
        path = _resolve_overlay_template(detect_template)
        if not path:
            logger.warning('[%s] 遮罩兜底：检测模板不存在 %r', flow_key, detect_template)
        else:
            try:
                center = _locate_template_in_window(
                    hwnd,
                    path,
                    guard.get("detect_scales") or scales,
                    guard.get("detect_confidences") or confidences,
                    use_color=bool(guard.get("detect_use_color", False)),
                    local_region=guard.get("detect_region"),
                )
            except Exception as exc:  # noqa: BLE001 - 模板探测失败按未命中处理
                logger.debug('[%s] 遮罩检测模板扫描失败: %s', flow_key, exc)
                center = None
            if center:
                return True, [f"template:{os.path.basename(path)}"]
    return False, hits


def _dismiss_flow_overlay(
    logger: logging.Logger,
    flow_key: str,
    hwnd: int,
    guard: Any,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]] = None,
    state: Optional[Dict] = None,
) -> bool:
    """识别并尝试关闭流程级「全屏遮罩/活动弹窗」，返回是否确认关掉。

    只在流程/步骤配了 overlay_guard 时生效；支持 OCR 特征（texts/require）与
    纯图标检测模板（detect_template/detect_region）。每次识别命中算一次
    max_dismiss 预算，避免某个关不掉的遮罩把每个步骤都拖一次完整 action + settle。

    **guard 可以是「多组」列表**（2026-12-23 TRAE 年度报告卡片 #1011）：同一个
    应用常同时挂着互不相干的遮罩——TRAE 既有左下角促销浮窗（判据与 × 都在左下角），
    又有居中的「年度报告」模态卡（判据 band、× 位置、关闭动作全不一样）。合成一份
    texts/actions 会互相污染（band/region 只能配一套），所以允许拆成多组逐个试：
    每组各自做一次识别，命中就按自己那组 actions 关，预算仍共用一份 state。
    """
    if isinstance(guard, (list, tuple)):
        dismissed = False
        for one in guard:
            if _dismiss_flow_overlay(
                logger,
                flow_key,
                hwnd,
                one,
                scales,
                confidences,
                stop_check=stop_check,
                state=state,
            ):
                dismissed = True
            if stop_check is not None and stop_check():
                break
        return dismissed
    if not isinstance(guard, dict):
        return False
    texts = _normalize_target_text_candidates(guard.get("texts"))
    detect_template = str(guard.get("detect_template") or "").strip()
    if not texts and not detect_template:
        return False
    try:
        require = max(1, int(guard.get("require", 1) or 1))
    except (TypeError, ValueError):
        require = 1
    try:
        max_dismiss = max(0, int(guard.get("max_dismiss", 2) or 0))
    except (TypeError, ValueError):
        max_dismiss = 2
    if state is not None and int(state.get("count", 0)) >= max_dismiss:
        return False
    try:
        settle = max(0.0, float(guard.get("settle_sec", 1.5) or 0))
    except (TypeError, ValueError):
        settle = 1.5
    actions = guard.get("actions") or [{"type": "key", "key": "escape"}]
    band = guard.get("band")

    detected, hits = _overlay_guard_detected(
        logger, flow_key, hwnd, guard, texts, require, band, scales, confidences
    )
    if not detected:
        return False

    # 只在"真的识别到遮罩"时计预算：否则 7 个步骤各扫一次就把 max_dismiss 耗光，
    # 真正弹遮罩时反而不兜底了。
    if state is not None:
        state["count"] = int(state.get("count", 0)) + 1
    logger.warning(
        '[%s] 检测到全屏遮罩/活动弹窗（命中 %s，阈值 %s 条），尝试关闭', flow_key, hits, require
    )
    for action in actions:
        try:
            _run_overlay_action(logger, flow_key, hwnd, action, scales, confidences)
        except Exception as exc:  # noqa: BLE001 - 单个动作失败继续试下一个
            logger.warning('[%s] 遮罩关闭动作异常: %s', flow_key, exc)
        if not _sleep_interruptible(settle, stop_check):
            return False
        still_present, remain = _overlay_guard_detected(
            logger, flow_key, hwnd, guard, texts, require, band, scales, confidences
        )
        if not still_present:
            logger.info(
                '[%s] 全屏遮罩已关闭（剩余特征 %s），继续执行当前步骤', flow_key, remain
            )
            return True
    logger.warning(
        '[%s] 遮罩关闭失败（%s 个动作都没生效），继续按未匹配处理；补新手段请加 overlay_guard.actions', flow_key, len(actions)
    )
    return False


# ── 单步执行的四块（2026-12-12 从 run_flow 抽出）─────────────────────────────
# run_flow 原先 985 行、内层最深处 6 层缩进：步骤字段解析、定位轮询、点击动作、
# 三条失败重试链全挤在同一个 while 里，改一处要通读整段。这里按「一次步骤执行」
# 的天然分界切成四块，逻辑逐字搬运、不做语义调整；循环下标仍由 run_flow 持有，
# helper 只返回下一轮该跑的下标。为什么要带回 hwnd/pid/local_region：轮询途中窗口
# 会切换、进程会重建（游戏壳进程交接），这几项由 helper 返回比外层再探测一次更
# 省钱，也避免两处判断口径不一致。


@dataclass(frozen=True)
class _StepSpec:
    """一个步骤解析后的执行规格。

    `source` 保留原始步骤字典：focus_settle_sec / ocr_precision /
    window_dead_timeout_sec / switch_window_to_process_on_appear / retry_prev_recover
    这类低频键仍由 helper 现场读，不把所有可选键都摊成 dataclass 字段（摊完字段
    会翻倍，且大半是 None）。
    """

    index: int
    no: int
    source: Dict[str, Any]
    name: str
    action: str
    search_scope: str
    template: str
    process_name: str
    target_texts: List[str]
    target_label: str
    exclude_texts: List[str]
    dismiss_texts: List[str]
    require_texts: List[str]
    require_near: Optional[float]
    ocr_match_mode: str
    ocr_anchor: Any
    ocr_near: Any
    ocr_ambiguous: str
    ocr_debug: bool
    ocr_debug_tag: str
    ocr_region_frac: Any
    enable_ocr: bool
    timeout_sec: int
    search_interval: float
    post_delay: float
    clicks: int
    no_click: bool
    hover: bool
    use_background: bool
    max_attempts: int
    on_fail: str
    optional_if_missing: bool
    confirm_timeout: int


def _parse_step_spec(
    step: Dict[str, Any],
    cfg: Dict[str, Any],
    flow_key: str,
    index: int,
    attempt: int,
    *,
    flow_ocr_match_mode: str,
    flow_ocr_debug: bool,
    flow_enable_ocr: bool,
) -> _StepSpec:
    """把步骤字典里的 30+ 个隐式字段一次性摊平成 `_StepSpec`。

    attempt 是本步已用掉的尝试次数：background 点击按重试次数切换前台/后台
    （见 `_resolve_background_click`），所以每次重试都要重新解析。
    """
    step_no = index + 1
    name = step.get("name", f"step{step_no}")
    template = step.get("template", "")
    target_texts = _resolve_target_text_candidates(
        template, step.get("target_text", name), fallback_text=name
    )
    # 特征文字离模板命中点的容差（窗口高度比例，2026-12-02 绝区零后勤商店）
    try:
        require_near = float(step.get("template_require_near"))
    except (TypeError, ValueError):
        require_near = None
    if not (require_near and 0.0 < require_near < 1.0):
        require_near = None
    ocr_match_mode = step.get("ocr_match_mode", step.get("match_mode"))
    if ocr_match_mode is None:
        ocr_match_mode = flow_ocr_match_mode
    ocr_match_mode = str(ocr_match_mode or "").strip().lower()
    return _StepSpec(
        index=index,
        no=step_no,
        source=step,
        name=name,
        action=step.get("action", "click_template"),
        search_scope=str(step.get("search_scope", "window") or "window").lower(),
        template=template,
        process_name=step.get("process_name", ""),
        target_texts=target_texts,
        target_label=_display_target_text(
            target_texts, target_texts[0] if target_texts else str(name)
        ),
        exclude_texts=_normalize_target_text_candidates(step.get("ocr_exclude_texts")),
        dismiss_texts=_normalize_target_text_candidates(step.get("dismiss_texts")),
        require_texts=_normalize_target_text_candidates(step.get("template_require_texts")),
        require_near=require_near,
        ocr_match_mode=ocr_match_mode,
        ocr_anchor=step.get("ocr_anchor", step.get("anchor")),
        ocr_near=step.get("ocr_near", step.get("near")),
        ocr_ambiguous=str(step.get("ocr_ambiguous", "warn") or "warn").strip().lower(),
        ocr_debug=bool(step.get("ocr_debug_snapshot", flow_ocr_debug)),
        ocr_debug_tag=f"{flow_key}_s{step_no}_{name}",
        ocr_region_frac=step.get("ocr_region_frac"),
        enable_ocr=bool(
            step.get(
                "enable_ocr_fallback",
                flow_enable_ocr or _template_has_ocr_memory(template),
            )
        ),
        timeout_sec=int(step.get("timeout_sec", 60)),
        search_interval=float(step.get("search_interval_sec", 0.5)),
        post_delay=float(step.get("post_delay_sec", 1.0)),
        clicks=int(step.get("clicks", 1)),
        no_click=bool(step.get("no_click", False)),
        hover=bool(step.get("hover", False)),
        use_background=_resolve_background_click(step, cfg, attempt),
        max_attempts=int(step.get("max_attempts", 2)),
        on_fail=step.get("on_fail", "fail"),
        optional_if_missing=bool(step.get("optional_if_missing", False)),
        confirm_timeout=int(step.get("confirm_timeout_sec", 8)),
    )


@dataclass(frozen=True)
class _StepLocateResult:
    """一次步骤定位的结果。

    `stopped`：定位途中收到停止请求。调用方直接返回 False（与「匹配超时」区分，
    finally 仍按 close_on_exit 规则收尾）。
    """

    center: Optional[Tuple[int, int]]
    match_method: Optional[str]
    hwnd: int
    pid: Optional[int]
    local_region: Optional[Rect]
    stopped: bool = False


def _locate_step_target(  # noqa: C901
    logger: logging.Logger,
    flow_key: str,
    cfg: Dict[str, Any],
    spec: _StepSpec,
    *,
    hwnd: int,
    pid: Optional[int],
    window_title_keywords: List[str],
    window_process_names: List[str],
    step_local_region: Dict[int, Optional[Rect]],
    scales: List[float],
    confidences: List[float],
    stop_check: Optional[Callable[[], bool]],
) -> _StepLocateResult:
    """在 timeout_sec 内轮询定位本步目标（模板 / OCR / 进程 / 固定坐标）。

    每轮先跟随窗口变化（进程自启切锚 / 窗口重建重接管 / 句柄失效止损），再做
    识别；等待期间出现的 dismiss_texts 弹窗点掉后继续等，不算步骤命中、不消耗
    重试次数。窗口换过之后局部搜索区域失效，随之清掉 `step_local_region`。
    """
    step = spec.source
    end = time.time() + spec.timeout_sec
    center = None
    match_method = None
    local_region = step_local_region.get(spec.index)
    # 窗口连续不可用的止损时长（秒），0 = 禁用并保留旧的「空等到
    # timeout_sec」行为。真在下载/更新时按钮确实要等很久，所以不能一刀切
    # 缩短 timeout_sec；只有窗口本身已经死了才提前收场，并借既有「重试
    # 耗尽」路径落下失败截图与 flow_failures 记录。
    try:
        dead_window_timeout = max(0.0, float(step.get(
            "window_dead_timeout_sec",
            cfg.get("window_dead_timeout_sec", 45)) or 0))
    except (TypeError, ValueError):
        dead_window_timeout = 45.0
    window_dead_since = None

    while time.time() < end:
        # 步骤搜索期间响应停止请求：直接退出，由 finally 按既有 close_on_exit 规则收尾
        if _stop_requested(stop_check):
            logger.info('[%s] 用户已请求停止，中断步骤%s「%s」', flow_key, spec.no, spec.name)
            return _StepLocateResult(None, None, hwnd, pid, local_region, stopped=True)
        # 每轮匹配续命：wait_template 的 timeout_sec 可达 1200~3600s，
        # 无心跳会被任务看门狗误判卡死强杀（2026-11-09 审计 P1-2）
        _heartbeat_beat()
        if spec.action == "wait_process":
            proc = _find_process_by_exact_name(spec.process_name)
            if proc:
                match_method = "process"
                if bool(step.get("switch_window_to_process", False)):
                    # 2026-12-08 鸣潮：Wuthering Waves.exe 只是 487KB 启动壳，
                    # 真正承载游戏窗口的是子进程 Client-Win64-Shipping.exe。
                    # 切对进程后窗口出现仍可能要几十秒（首次启动/机械盘更慢），
                    # 默认 45s 不够；步骤可用 switch_window_timeout_sec 单独放宽，
                    # 未配时保持旧的 45s 行为。
                    switched_hwnd = _wait_window_by_pid(
                        proc.pid,
                        timeout=_switch_window_wait_sec(step, spec.timeout_sec),
                        stop_check=stop_check,
                    )
                    if switched_hwnd:
                        logger.info('[%s] 已切换到进程窗口: %s PID=%s HWND=%s', flow_key, spec.process_name, proc.pid, switched_hwnd)
                        pid = proc.pid
                        hwnd = switched_hwnd
                        local_region = None
                        step_local_region.pop(spec.index, None)
                    else:
                        logger.warning('[%s] 目标进程已出现，但未找到可见窗口: %s PID=%s', flow_key, spec.process_name, proc.pid)
                break
        else:
            # 鸣潮启动器版本更新模态框守卫（配置级开关，仅 WuwaLauncher /
            # WUWA_VERSION_SHOP 启用）：弹窗与启动器同 PID，会吞掉后续点击并
            # 让「进入游戏」永远等不到。每轮先点掉弹窗的「更新」，再继续本步
            # 窗口刷新与定位；无弹窗时只是一次毫秒级顶层窗枚举。
            if cfg.get("handle_launcher_update_modal"):
                _handle_wuwa_launcher_update_modal(
                    logger, pid, flow_key, stop_check=stop_check
                )
            # 鸣潮游戏内热更重启提示模态框守卫（仅在非 _BUILTIN_ACTIONS 的定位轮询
            # 里触发；press_key / wait_text_absent 在各自循环内调用，避免首轮双扫 OCR）。
            if cfg.get("handle_game_restart_modal") and spec.action not in _BUILTIN_ACTIONS:
                restart_proc = str(
                    step.get("switch_window_to_process_on_appear")
                    or cfg.get("switch_window_to_process_on_appear")
                    or ""
                ).strip()
                handled, new_hwnd, new_pid, restarted = _handle_wuwa_game_restart_modal(
                    logger,
                    hwnd,
                    pid,
                    flow_key,
                    restart_process_name=restart_proc,
                    stop_check=stop_check,
                )
                if handled and restarted:
                    hwnd, pid = new_hwnd, new_pid
                    local_region = None
                    step_local_region.pop(spec.index, None)
                    window_dead_since = None
            # 等待期间目标进程自启（2026-12-03）：NTE_MONTHLY 点完
            # 「开始更新」后游戏本体自启并全屏盖住启动器，继续锚在被
            # 盖住的启动器上只会模板永不命中 + OCR 全盲拒绝识别，
            # 20min×3 盲等（11-30~12-03 四天同型）。步骤配置
            # switch_window_to_process_on_appear 指定进程名，出现即切锚。
            follow_process_name = step.get(
                "switch_window_to_process_on_appear"
            ) or cfg.get("switch_window_to_process_on_appear")
            if follow_process_name:
                followed = _follow_process_window(
                    logger, flow_key, str(follow_process_name), hwnd
                )
                if followed:
                    hwnd, pid = followed
                    local_region = None
                    step_local_region.pop(spec.index, None)
            refreshed_hwnd = _refresh_flow_window(
                pid,
                current_hwnd=hwnd,
                title_keywords=window_title_keywords,
            )
            if refreshed_hwnd and refreshed_hwnd != hwnd:
                logger.info(
                    '[%s] 匹配期间窗口已切换: %s -> %s %s -> %s',
                    flow_key,
                    hwnd,
                    refreshed_hwnd,
                    _window_rect(hwnd),
                    _window_rect(refreshed_hwnd),
                )
                hwnd = refreshed_hwnd
                local_region = None
                step_local_region.pop(spec.index, None)
            else:
                # 句柄真死了（游戏重建窗口/换进程承载）→ 按进程名重新接管，
                # 否则 OCR 会一直扫 0 个区域（_ocr_scan 拒绝回退全屏），空转到超时。
                new_hwnd, new_pid = _recover_flow_window(
                    pid, hwnd, window_title_keywords, window_process_names, logger, flow_key,
                )
                if new_hwnd:
                    hwnd = new_hwnd
                    if new_pid:
                        pid = new_pid
                    local_region = None
                    step_local_region.pop(spec.index, None)

            # 2026-11-04：窗口连续「最小化/句柄失效」时 OCR 恒返回空结果，
            # 旧逻辑会一直空转到 timeout_sec（异环 NTE_MONTHLY 是 1200s）。
            # 提前 break 出匹配循环，交给下面的「未匹配 → 重试 → 取证」路径，
            # 既不误伤真实更新等待，也不会出现「跑了 12 分钟却没落失败」。
            # 只判窗口不可用，不判被遮挡：异环可后台点击，被挡住不影响操作。
            if (
                dead_window_timeout > 0
                and spec.search_scope != "screen"
                and not _window_available_for_ocr(hwnd)
            ):
                now = time.time()
                if window_dead_since is None:
                    window_dead_since = now
                elif now - window_dead_since >= dead_window_timeout:
                    logger.warning(
                        '[%s] 步骤%s「%s」窗口连续 %.0fs 不可用（最小化/句柄失效），提前结束本轮匹配，转入重试/失败取证',
                        flow_key,
                        spec.no,
                        spec.name,
                        now - window_dead_since,
                    )
                    break
            else:
                window_dead_since = None

            # 每次匹配前置顶窗口，防止其他窗口（如游戏退出后弹出的启动器）遮挡
            _focus_window(hwnd)

            if spec.action == "click_fixed":
                center = _fixed_click_point(hwnd, step)
                if center is None:
                    logger.error(
                        '[%s] 步骤%s「%s」固定点击坐标无效: x_frac=%r, y_frac=%r',
                        flow_key,
                        spec.no,
                        spec.name,
                        step.get('x_frac'),
                        step.get('y_frac'),
                    )
                    break
                match_method = "fixed"
                break

            # 自带内部循环的动作跳过模板匹配，直接进分发
            if spec.action in _BUILTIN_ACTIONS:
                break

            if spec.search_scope == "screen":
                screen_w, screen_h = pyautogui.size()
                screen_region = (0, 0, int(screen_w), int(screen_h))
                center = _locate_template_on_screen(
                    spec.template,
                    region=screen_region,
                    scales=scales,
                    confidences=confidences,
                )
                if center:
                    logger.info('[%s] 全屏模板匹配成功 @ %s', spec.target_label, center)
                    match_method = "template_screen"
                elif spec.enable_ocr and spec.target_texts:
                    center = _ocr_locate_in_window(
                        logger=logger,
                        hwnd=None,
                        target_text=spec.target_texts,
                        search_region=screen_region,
                        exclude_texts=spec.exclude_texts,
                        match_mode=spec.ocr_match_mode,
                        anchor=spec.ocr_anchor,
                        near=spec.ocr_near,
                        ambiguous_action=spec.ocr_ambiguous,
                        debug_tag=spec.ocr_debug_tag,
                        save_debug=spec.ocr_debug,
                    )
                    if center:
                        logger.info('[%s] 全屏OCR匹配成功 @ %s', spec.target_label, center)
                        match_method = "ocr_screen"
            else:
                # 步骤级 OCR 区域（窗口相对，实时换算）：紧裁剪让小字特征
                # 不被全窗检测漏掉（XM 日志面板 10px 字全窗扫必丢）
                configured_region = None
                if spec.ocr_region_frac:
                    configured_region = _step_ocr_region(
                        spec.ocr_region_frac, _window_rect(hwnd)
                    )
                # 高精度引擎（onnxocr v6，GPU）：步骤显式 opt-in
                step_engine = None
                if step.get("ocr_precision"):
                    try:
                        from .ocr_click_tester import (
                            _get_precision_engine,
                        )
                        step_engine = _get_precision_engine(logger)
                    except Exception as exc:
                        logger.debug('[%s] 高精度引擎获取失败: %s', flow_key, exc)
                center, match_method = _locate_with_ocr_fallback(
                    logger=logger,
                    hwnd=hwnd,
                    template_path=spec.template,
                    target_text=spec.target_texts if spec.enable_ocr else [],
                    scales=scales,
                    confidences=confidences,
                    enable_ocr=spec.enable_ocr,
                    local_region=configured_region or local_region,
                    exclude_texts=spec.exclude_texts,
                    match_mode=spec.ocr_match_mode,
                    anchor=spec.ocr_anchor,
                    near=spec.ocr_near,
                    ambiguous_action=spec.ocr_ambiguous,
                    debug_tag=spec.ocr_debug_tag,
                    save_debug=spec.ocr_debug,
                    dismiss_texts=spec.dismiss_texts or None,
                    engine=step_engine,
                    require_template_texts=spec.require_texts or None,
                    require_template_near_frac=spec.require_near,
                )
            if center and match_method == "ocr_dismiss":
                # 等待途中出现弹窗（如绝区零月卡「今日到账」）：点掉后继续等
                # 目标，不算步骤命中（center 复位，同一超时窗口内继续轮询）。
                # 必须前台短按住点击：绝区零只吃前台真实点击（2026-11-04 实机）。
                raw_dismiss_hold = step.get("click_hold_sec", cfg.get("click_hold_sec"))
                try:
                    dismiss_hold = (
                        None if raw_dismiss_hold is None else max(0.0, float(raw_dismiss_hold))
                    )
                except (TypeError, ValueError):
                    dismiss_hold = None
                clicked = _click_window_local(hwnd, center[0], center[1], clicks=1,
                                              background=False, hold_sec=dismiss_hold)
                if clicked is False:
                    logger.warning(
                        '[%s] 步骤%s「%s」弹窗点击被防护闸拦下，本轮不发输入，继续等待目标', flow_key, spec.no, spec.name
                    )
                else:
                    logger.info(
                        '[%s] 步骤%s「%s」已点击弹窗 (%s, %s) [方式: ocr_dismiss]，继续等待',
                        flow_key,
                        spec.no,
                        spec.name,
                        center[0],
                        center[1],
                    )
                center = None
                match_method = None
                # 等弹窗关闭动画，避免下一轮 OCR 还扫到残影重复点
                if not _sleep_interruptible(1.5, stop_check):
                    return _StepLocateResult(None, None, hwnd, pid, local_region, stopped=True)
            if center:
                break
        if not _sleep_interruptible(spec.search_interval, stop_check):
            return _StepLocateResult(None, None, hwnd, pid, local_region, stopped=True)

    return _StepLocateResult(center, match_method, hwnd, pid, local_region)


def _click_step_target(
    logger: logging.Logger,
    flow_key: str,
    cfg: Dict[str, Any],
    spec: _StepSpec,
    *,
    hwnd: int,
    pid: Optional[int],
    window_title_keywords: List[str],
    center: Tuple[int, int],
    match_method: Optional[str],
    local_region: Optional[Rect],
    step_local_region: Dict[int, Optional[Rect]],
    stop_check: Optional[Callable[[], bool]],
    abort_for_stop: Callable[[], Tuple[bool, str]],
) -> Tuple[bool, str, int, Optional[Rect]]:
    """对已定位到的目标执行 悬停/仅确认/点击，返回 (成功, 失败说明, hwnd, 局部区域)。

    失败说明的文案与改造前逐字一致（日报与日志里有用户依赖的
    「步骤失败: 名称（原因）」前缀）。abort_for_stop 由 run_flow 传入：等待
    状态回填期间收到停止请求时，仍按既有 close_on_exit 规则收尾。
    """
    step = spec.source
    if spec.hover:
        # 悬停型入口：只移动鼠标不点击（浮层菜单/预览卡片）
        if spec.search_scope == "screen":
            pyautogui.moveTo(center[0], center[1], duration=0.2)
            hovered = True
        else:
            hovered = _hover_window_local(hwnd, center[0], center[1])
        if hovered is False:
            logger.warning(
                '[%s] 步骤%s「%s」悬停被防护闸拦下，目标窗口不在前台，未移动鼠标', flow_key, spec.no, spec.name
            )
        else:
            logger.info('[%s] 已悬停: (%s, %s) [方式: %s]', flow_key, center[0], center[1], match_method)
        return True, "", hwnd, local_region
    if spec.no_click:
        logger.info('[%s] 仅确认不点击: %s', flow_key, spec.name)
        return True, "", hwnd, local_region

    # 新人像点击的「先等再点」（2026-12-09 WorkBuddy）：App 在窗口
    # 聚焦后要几百毫秒才把签到状态拉回来，状态到了才会在头像菜单
    # 打开时自动领取（handleIndicatorClick → handleClaim）。12-08
    # 的头像点击比状态返回早了约 70ms，自动领取被 `!shouldShow` 跳过，
    # 桌面那条「立即领取」路径又点不动 → 一整天没领到。配置了
    # `focus_settle_sec` 就点之前先等这段（期间保持置顶并实时换算
    # 坐标，窗口移动/换屏不会点歪），未配置的流程零变化。
    try:
        settle_sec = max(0.0, float(step.get("focus_settle_sec") or 0.0))
    except (TypeError, ValueError):
        settle_sec = 0.0
    if settle_sec > 0:
        if not _sleep_interruptible(settle_sec, stop_check):
            _, abort_msg = abort_for_stop()
            return False, abort_msg, hwnd, local_region
        _focus_window(hwnd)
        settled_center = (
            _fixed_click_point(hwnd, step) if spec.action == "click_fixed" else center
        )
        if settled_center is None:
            return False, (
                f"[{flow_key}] 步骤失败: {spec.name}"
                "（等待 App 状态回填期间窗口坐标失效，无法点击）"
            ), hwnd, local_region
        if settled_center != center:
            logger.info(
                '[%s] 步骤%s等待 %.1fs 后窗口已移动，点击点重算: %s -> %s', flow_key, spec.no, settle_sec, center, settled_center
            )
        else:
            logger.info('[%s] 步骤%s已等待 %.1fs（App 状态回填），准备点击', flow_key, spec.no, settle_sec)
        center = settled_center
    # 2026-11-04：所有前台点击默认极短按住（见 DEFAULT_CLICK_HOLD_SEC）。
    # 未配置 → None 用全局默认；显式 0 → 瞬时；>0 → 指定时长（绝区零 0.08）。
    raw_hold = step.get("click_hold_sec", cfg.get("click_hold_sec"))
    try:
        hold_sec = None if raw_hold is None else max(0.0, float(raw_hold))
    except (TypeError, ValueError):
        hold_sec = None
    effective_hold = None if spec.use_background else hold_sec
    if spec.search_scope == "screen":
        _pyautogui_click_guarded(center[0], center[1], clicks=spec.clicks,
                                 hold_sec=effective_hold)
    else:
        clicked = _click_window_local(hwnd, center[0], center[1], clicks=spec.clicks,
                                      background=spec.use_background, hold_sec=effective_hold)
        if clicked is False:
            return False, (
                f"[{flow_key}] 步骤失败: {spec.name}"
                "（目标窗口不在前台或点击坐标被其他窗口占用，已拒绝点击）"
            ), hwnd, local_region
    if spec.use_background:
        hold_tag = ""
    else:
        shown = DEFAULT_CLICK_HOLD_SEC if effective_hold is None else effective_hold
        hold_tag = f"[按住: {shown:.2f}s]" if shown > 0 else "[瞬时]"
    logger.info(
        '[%s] 已点击: (%s, %s) [方式: %s][点击: %s]%s',
        flow_key,
        center[0],
        center[1],
        match_method,
        '后台' if spec.use_background else '前台',
        hold_tag,
    )

    refreshed_hwnd = _refresh_flow_window(
        pid,
        current_hwnd=hwnd,
        title_keywords=window_title_keywords,
        timeout=min(spec.confirm_timeout, 3),
    )
    if refreshed_hwnd and refreshed_hwnd != hwnd:
        logger.info(
            '[%s] 点击后检测到窗口切换: %s -> %s %s -> %s', flow_key, hwnd, refreshed_hwnd, _window_rect(hwnd), _window_rect(refreshed_hwnd)
        )
        hwnd = refreshed_hwnd
        local_region = None
        step_local_region.pop(spec.index, None)
    return True, "", hwnd, local_region


def _next_step_after_failure(
    spec: _StepSpec,
    logger: logging.Logger,
    flow_key: str,
    step_attempts: Dict[int, int],
    *,
    reason: str,
) -> Optional[int]:
    """记一次步骤失败，返回下一轮要跑的步骤下标；None 表示重试已耗尽。

    改造前「未匹配」与「确认失败」两条链路各自手写 `step_attempts[i] += 1`、
    判上限、`i -= 1`；两处口径必须一致（失败计数、retry_prev 只在 i>0 时回退、
    回退不重置本轮计数），所以收敛成一个路由函数。耗尽时不在这里取证/返回：
    两条链路的日志文案与 error 文案不同，由调用方补。
    """
    index = spec.index
    step_attempts[index] = step_attempts.get(index, 0) + 1
    if step_attempts[index] > spec.max_attempts:
        return None
    if spec.on_fail == "retry_prev" and index > 0:
        logger.warning('[%s] 步骤%s%s，回退到上一步重试', flow_key, spec.no, reason)
        return index - 1
    logger.warning('[%s] 步骤%s%s，重试当前步骤', flow_key, spec.no, reason)
    return index


def _capture_wool_success_evidence(logger, flow_key: str, hwnd, spec, cfg=None) -> None:
    """薅羊毛领取/核验步骤成功后落一帧 + 当帧 OCR 原文。

    只在 `should_capture_wool_success` 认可的动作/终验步上执行；异常一律吞掉——
    取证是旁路，不能把已经判成功的步骤反过来搞成失败。
    """
    try:
        from .flow_diagnostics import capture_wool_success, should_capture_wool_success

        if not should_capture_wool_success(
            flow_key,
            getattr(spec, "action", ""),
            step_index=getattr(spec, "index", None),
            cfg=cfg,
        ):
            return
        path, texts = capture_wool_success(
            logger,
            hwnd,
            flow_key,
            str(getattr(spec, "name", "") or "verify"),
        )
        shown = " | ".join(texts[:12]) or "<OCR 空>"
        logger.info(
            "[%s] 成功取证: %s（当帧 OCR: %s）",
            flow_key,
            path or "落帧失败",
            shown,
        )
    except Exception as exc:  # noqa: BLE001 - 旁路取证，失败只记 debug
        # 旁路取证：logger 自身抛异常时由 safe_debug 静默兜底，不能再逃逸
        safe_debug(logger, "[%s] 成功取证异常（忽略）: %s", flow_key, exc)


def _flow_log_panel_frac(cfg: Any):
    """流程级日志面板区域（flow_configs 的 log_panel_ocr.region_frac）。

    取不到返回 None——没有配置就不做面板取证，别拿全窗猜面板在哪。
    """
    try:
        panel = (cfg or {}).get("log_panel_ocr") or {}
        return panel.get("region_frac") or None
    except Exception:
        return None


def _capture_log_panel_progress(
    logger: logging.Logger,
    flow_key: str,
    hwnd: int,
    spec: "_StepSpec",
    step: Dict[str, Any],
    cfg: Any,
) -> None:
    """关键步骤成功后把日志面板原文记一行（2026-12-18 CJ 取证升级）。

    为什么放在成功路径：CJ 这类"点完看面板有没有回显"的流程，成功后**下一步
    的判据就是面板文字**。只在最终失败时抓一帧，等于放弃中间过程——三次点击
    里哪一次没回显就分不出来。每步存一行，工具自己的日志就进了 auto_runner.log，
    事后不用再碰工具安装目录。

    只在流程配置打开时才做（log_panel_ocr.capture_every_step），每步多一次
    截图+识别（约 0.3~1s），不是所有流程都值得。旁路取证，异常一律吞掉。
    """
    try:
        panel_cfg = (cfg or {}).get("log_panel_ocr") or {}
        if not panel_cfg.get("enabled") or not panel_cfg.get("capture_every_step"):
            return
        from .log_panel_ocr import capture_log_panel

        panel = capture_log_panel(
            logger,
            hwnd,
            frac=step.get("ocr_region_frac") or panel_cfg.get("region_frac"),
            scale=panel_cfg.get("scale"),
            max_lines=panel_cfg.get("max_lines"),
            tag=f"{flow_key}_s{spec.no}",
        )
        lines = panel.get("lines") or []
        if lines:
            logger.info(
                '[%s] 步骤%s 日志面板: %s', flow_key, spec.no, " | ".join(lines[-4:])
            )
        else:
            logger.debug(
                '[%s] 步骤%s 日志面板未读出文字（%s）',
                flow_key, spec.no, panel.get("reason") or "empty",
            )
    except Exception as exc:  # noqa: BLE001 - 旁路取证，失败只记 debug
        # 旁路取证：logger 自身抛异常时由 safe_debug 静默兜底，不能再逃逸
        safe_debug(logger, "[%s] 日志面板取证异常（忽略）: %s", flow_key, exc)


def run_flow(  # noqa: C901
    logger: logging.Logger,
    flow_key: str,
    stop_after_step: Optional[str] = None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """
    增强版流程执行器，支持OCR+模板匹配联合识别。

    特性：
    - 自动启用OCR备选（XM流程默认启用）
    - 详细的日志输出（包括识别方式和置信度）
    - 失败时输出屏幕文字快照便于调试
    - 可配置的步骤级目标文字
    - 支持在指定步骤确认成功后提前返回
    - stop_check：可选停止标志回调。传入后启动等待 / 窗口等待 / 步骤搜索
      均可被中断，GUI「停止」不再需要等 45 秒轮询超时。传 None 则行为与旧版一致。
    """
    if _stop_requested(stop_check):
        return False, f"[{flow_key}] 用户已请求停止，未启动流程"
    _clear_parked_failsafe_cursor(logger)

    cfg = _load_flow_config(flow_key)
    if not cfg:
        return False, f"[{flow_key}] 未找到流程配置"
    if not cfg.get("enabled", True):
        return False, f"[{flow_key}] 流程已禁用"

    # ── 配置契约校验（2026-12-12）：必须在解析 exe / 启动进程之前 ──────────
    # 步骤是字符串分发（action/confirm_type/on_fail/模板路径都是隐式契约），
    # 写错不会当场报错：配了模板的错 action 会"匹配到 → 不点击 → 报成功"，
    # 没配模板的则耗满超时；模板缺失永远匹配不上；confirm_type 写错静默降级成
    # 无确认。这些都要么跑到中途才炸、要么静默错判，所以在启动前一次性查完。
    # 规则表与"为什么"见 runtime/flow_config_schema.py。
    config_issues = _validate_flow_config(cfg, flow_key)
    blocking_issues = _config_errors(config_issues)
    for issue in config_issues:
        if issue in blocking_issues:
            logger.error('[%s] 流程配置校验未通过: %s', flow_key, issue)
        else:
            logger.warning('[%s] 流程配置校验提示: %s', flow_key, issue)
    if blocking_issues:
        return False, (
            f"[{flow_key}] 流程配置校验未通过，已拒绝启动："
            f"{_format_config_issues(blocking_issues, limit=3)}"
        )
    if stop_after_step and not any(
        isinstance(s, dict) and str(s.get("name") or "") == stop_after_step
        for s in cfg.get("steps") or []
    ):
        logger.warning(
            '[%s] stop_after_step=%r 在本流程里没有同名步骤，本次会一直跑到最后一步', flow_key, stop_after_step
        )

    close_on_exit = bool(cfg.get("close_process_on_finish", False))
    close_on_fail = bool(cfg.get("close_process_on_fail", True))
    try:
        window_wait_sec = int(cfg.get("window_wait_sec", 45))
    except (TypeError, ValueError):
        window_wait_sec = 45

    exe_path = _resolve_exe_path(cfg, flow_key, logger)
    if not exe_path:
        return False, f"[{flow_key}] 未找到可执行文件——请在「路径配置」页填写该流程的程序路径（游戏类流程请填游戏本体 exe）"
    # 用户可直接填 .lnk（开始菜单快捷方式），这里统一解析成真实 exe 再启动：
    # Popen 不认 .lnk（WinError 193），进程名字段也要对得上真实进程名。
    resolved_exe = _resolve_shortcut_target(exe_path)
    if resolved_exe != exe_path:
        logger.info('[%s] 快捷方式已解析: %s -> %s', flow_key, exe_path, resolved_exe)
        exe_path = resolved_exe

    window_title_keywords = cfg.get("window_title_keywords", []) or []
    window_process_names = cfg.get("window_process_names", []) or []

    # 先复用已存在的窗口（如残留/用户已开的启动器），没有再拉新进程。
    # 默认关闭（游戏类流程复用陈旧窗口状态不可预期）；启动器类流程可配 reuse_existing_window。
    # 本轮流程开始时刻（不因复用已有窗口而清零）：供 `wait_for_log` 之类「只认
    # 本轮之后日志」的核验步使用。launch_ts 复用窗口时会被置 0（用于判断进程是不是
    # 本次拉起的），不能拿来当时刻锚点——否则复用窗口的流程会读到历史日志。
    flow_started_ts = time.time()
    launch_ts = time.time()
    pid = None
    reused_window = False
    if cfg.get("reuse_existing_window", False) and (window_title_keywords or window_process_names):
        existing = _find_window_by_filters(
            title_keywords=window_title_keywords,
            process_names=window_process_names,
            launched_after=0.0,
            logger=logger,
        )
        tray_icon_name = str(cfg.get("tray_icon_name") or "").strip()
        if not existing and tray_icon_name and window_process_names:
            from .tray_activation import activate_tray_icon

            process_running = any(_iter_processes_by_exact_name(name) for name in window_process_names)
            if process_running and activate_tray_icon(
                logger,
                tray_icon_name,
                timeout_sec=float(cfg.get("tray_activation_timeout_sec", 15)),
                stop_check=stop_check,
            ):
                for _ in range(12):
                    existing = _find_window_by_filters(
                        title_keywords=window_title_keywords,
                        process_names=window_process_names,
                        launched_after=0.0,
                        logger=logger,
                    )
                    if existing or not _sleep_interruptible(0.3, stop_check):
                        break
        if existing:
            pid = existing[1]
            launch_ts = 0.0
            reused_window = True
            logger.info('[%s] 发现已存在的窗口，直接复用 HWND=%s PID=%s，跳过启动', flow_key, existing[0], pid)
        else:
            # 2026-12-08 灵犀：主窗被用户关进托盘后只剩 16×16 壳窗可见，单实例应用
            # 重新启动 exe 只会把进程唤醒再退出（窗口仍隐藏）。先按进程找「标题命中
            # 但被隐藏」的主窗，能唤回就复用；唤不回再走启动路径。
            hidden_pid = None
            for name in window_process_names:
                proc = _find_process_by_exact_name(name)
                if proc:
                    hidden_pid = proc.pid
                    break
            hidden = (
                _find_hidden_main_window(hidden_pid, window_title_keywords)
                if hidden_pid else None
            )
            if hidden and _reveal_hidden_window(hidden, logger, flow_key):
                pid = hidden_pid
                launch_ts = 0.0
                reused_window = True
                logger.info('[%s] 复用唤回的托盘主窗口 HWND=%s PID=%s，跳过启动', flow_key, hidden, pid)
    if pid is None:
        launch_ts = time.time()
        try:
            from . import genshin_unlocker as _genshin_unlocker

            if _genshin_unlocker.should_use_for_exe(exe_path):
                injected_pid, injected_ok, injected_msg = _genshin_unlocker.launch_genshin_with_unlocker(
                    exe_path, logger=logger
                )
                if injected_ok and injected_pid:
                    pid = injected_pid
                else:
                    logger.warning(
                        '[%s] 原神插件注入启动失败（%s），回退普通启动', flow_key, injected_msg
                    )
        except Exception as exc:
            logger.warning('[%s] 原神插件注入启动异常（回退普通启动）: %s', flow_key, exc)
        if pid is None:
            pid = _launch_maybe_elevated(logger, exe_path)
        if not pid:
            return False, f"[{flow_key}] 启动失败"
        logger.info('[%s] 已启动: %s PID=%s', flow_key, exe_path, pid)
    _log_script_version(flow_key, exe_path, logger)

    def _abort_for_stop() -> Tuple[bool, str]:
        """启动阶段收到停止请求：按既有 close_on_exit 规则收尾，避免残留进程。"""
        if close_on_exit:
            close_flow_processes(logger, flow_key, pid, window_process_names)
        logger.info('[%s] 用户已请求停止，终止流程', flow_key)
        return False, f"[{flow_key}] 用户已请求停止"

    # 复用已存在窗口时跳过启动等待（窗口已经在那了，步骤自带超时）
    if not reused_window and not _sleep_interruptible(int(cfg.get("startup_wait_sec", 10)), stop_check):
        return _abort_for_stop()

    hwnd, window_pid = _wait_window_for_flow(
        pid,
        timeout=window_wait_sec,
        title_keywords=window_title_keywords,
        process_names=window_process_names,
        launched_after=launch_ts,
        logger=logger,
        stop_check=stop_check,
    )
    if not hwnd:
        if _stop_requested(stop_check):
            return _abort_for_stop()
        # 等窗口失败诊断（2026-12-06 WoolFlow 五连败事故）：旧实现此出口一行
        # 日志都不落，事后只能靠时间差反推；当天真因混着「已有实例接管启动请求
        # （TeleAgent 应用日志实锤 Second instance detected）」与「真实进程名
        # 与配置失配（WorkBuddy-app.exe vs 配置 WorkBuddy.exe）」，无证据可分。
        wait_used = max(0, int(time.time() - launch_ts)) if launch_ts else 0
        diag = _window_wait_diagnostics(pid, window_title_keywords, window_process_names)
        reason = (
            f"[{flow_key}] 未找到窗口（等了 {wait_used}s / window_wait_sec={window_wait_sec}s；"
            f"目标进程存活={diag['pid_alive']}；桌面现存相似进程={diag['similar_procs'] or '无'}；"
            f"标题可见窗口={diag['visible_windows']}个）{diag['hint']}"
        )
        logger.warning(reason)
        # 落 flow_failures 表（sqlite 不受日志通道断流影响；hwnd=None → 全屏取证，
        # 2026-11-02 教训：启动器级失败只有全屏截图才看得见桌面真实状态）
        try:
            from .flow_diagnostics import record_failure

            record_failure(
                logger,
                flow_key=flow_key,
                step="等待窗口",
                error=reason,
                hwnd=None,
                save_image=True,
                extra={
                    "kind": "window_wait",
                    "window_wait_sec": window_wait_sec,
                    "wait_used_sec": wait_used,
                    "diag": diag,
                },
            )
        except Exception as exc:
            logger.debug('[%s] 等窗口失败落库异常: %s', flow_key, exc)
        # 失败也按 close_on_fail 清理（WuwaLauncher finish=false 但 fail 默认 true）。
        # 否则残留启动器进程导致下一轮 launched_after 永远错过，变成无限未找到窗口。
        if close_on_exit or close_on_fail:
            close_flow_processes(logger, flow_key, pid, window_process_names)
        return False, reason
    if window_pid and window_pid != pid:
        logger.info('[%s] 窗口由新进程承载: PID %s -> %s', flow_key, pid, window_pid)
        pid = window_pid

    # UIPI 护栏：目标进程管理员运行而本程序普通权限时，合成点击会被 Windows
    # 静默拦截（2026-10-20 白荆实测）。不提前拦的话每一步都匹配超时，报错信息
    # 全是"未匹配模板"，会把权限问题误导成 UI 改版。
    block_reason = _uipi_block_reason(pid)
    if block_reason:
        logger.error('[%s] %s', flow_key, block_reason)
        if close_on_exit or close_on_fail:
            close_flow_processes(logger, flow_key, pid, window_process_names)
        return False, f"[{flow_key}] {block_reason}"

    hwnd = _refresh_flow_window(
        pid,
        current_hwnd=hwnd,
        title_keywords=window_title_keywords,
    ) or hwnd

    # 启动后按配置最大化窗口：某些应用（如 Trae）在小窗口下侧边栏不渲染
    # 目标卡片（签到入口），需放大后才可见。默认关闭，不影响其他流程。
    if cfg.get("maximize_window_on_start", False):
        try:
            win32gui.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
            time.sleep(0.5)
            hwnd = _refresh_flow_window(
                pid,
                current_hwnd=hwnd,
                title_keywords=window_title_keywords,
            ) or hwnd
            logger.info('[%s] 已按配置最大化窗口 HWND=%s', flow_key, hwnd)
        except Exception as exc:
            logger.warning('[%s] 最大化窗口失败: %s', flow_key, exc)

    scales = cfg.get("match_scales", [1.0, 1.25, 0.8])
    confidences = cfg.get("match_confidences", [0.9, 0.85, 0.8])
    # 流程级 OCR 匹配策略：默认 legacy（旧行为）；smart 按 精确>前缀>子串 排序。
    # 步骤级 ocr_match_mode 可覆盖。anchor/near 见 ocr_click_tester.ocr_find_any_text。
    flow_ocr_match_mode = str(cfg.get("ocr_match_mode", "") or "").strip().lower()
    flow_ocr_debug = bool(cfg.get("ocr_debug_snapshot", False))
    steps = cfg.get("steps", [])
    if not steps:
        if close_on_exit:
            close_flow_processes(logger, flow_key, pid, window_process_names)
        return False, f"[{flow_key}] 配置中无步骤"

    start_index, skip_step_indices = _resolve_start_guard(
        cfg, flow_key, hwnd, scales, confidences, len(steps), logger
    )

    # OCR 备选开关只由流程配置决定（enable_ocr_fallback，未配置即关闭），
    # 执行器不再按 flow_key 硬编码默认值——新增流程的默认行为由
    # flow_configs.example.json 声明，执行器保持无偏见的插件式转发。
    enable_ocr = cfg.get("enable_ocr_fallback", False)

    step_attempts: Dict[int, int] = {}
    step_local_region: Dict[int, Optional[Tuple[int, int, int, int]]] = {}
    overlay_state: Dict[str, int] = {"count": 0}  # overlay_guard 已尝试关闭的次数
    steps_hit: set = set()  # 本轮已成功命中的步骤名（供 self_update_swap 等联动步骤判断）
    steps_hit_ts: Dict[str, float] = {}  # 命中时刻（换血以「更新点击时刻」为 mtime 锚点）
    verified_step_indices: set = set()  # 本轮真实通过（非 optional 跳过）的步骤下标
    i = start_index
    flow_ok = False
    # 本轮换血未删掉的旧版本 exe：流程结束后在 finally 里重试（2026-12-23）
    pending_old_script_exes: List[str] = []
    try:
        while i < len(steps):
            if i in skip_step_indices:
                logger.info('[%s] 步骤%s 因游戏进程已在运行跳过', flow_key, i + 1)
                i += 1
                continue
            step = steps[i]
            # 步骤字典里的 30+ 个隐式字段一次性摊平成 spec（详见 _parse_step_spec）；
            # 每次重试都重新解析，use_background 依赖已用尝试次数。
            spec = _parse_step_spec(
                step,
                cfg,
                flow_key,
                i,
                step_attempts.get(i, 0),
                flow_ocr_match_mode=flow_ocr_match_mode,
                flow_ocr_debug=flow_ocr_debug,
                flow_enable_ocr=enable_ocr,
            )

            # ── 脚本自更新换血（CJ/XM 专用语义）────────────────────────────
            # 前置「检查更新」点了更新提示后，脚本把新版本 exe 下载到同目录
            # （新旧并存）；本分支等新 exe 落地 → 关旧进程 → 启动新 exe →
            # 删旧文件，并把流程的 pid/hwnd/exe_path 切到新版本上继续。
            if spec.action == "self_update_swap":
                require_hit = str(step.get("require_step_hit") or "")
                if require_hit and require_hit not in steps_hit:
                    # 检查更新本轮没点过任何提示（已是最新版）→ 不等新 exe，直接过。
                    # 本循环是手动索引制：跳过必须 i += 1 再 continue，否则死循环。
                    logger.info(
                        '[%s] 本轮未点过更新提示（%s 未命中），跳过更新换血', flow_key, require_hit
                    )
                    i += 1
                    continue
                new_exe = _wait_script_update_exe(
                    exe_path,
                    since_ts=steps_hit_ts.get(require_hit, time.time() - 90),
                    timeout_sec=int(step.get("update_timeout_sec", 180)),
                    stop_check=stop_check,
                    logger=logger,
                    flow_key=flow_key,
                )
                if not new_exe:
                    if spec.optional_if_missing:
                        logger.info('[%s] 未检测到新版本脚本，跳过更新换血', flow_key)
                        i += 1
                        continue
                    return False, f"[{flow_key}] 更新换血失败: 等待新版本 exe 超时"
                old_exe = exe_path
                # 先登记：后续任何一步提前 return（新版本启动失败/等窗口失败等）
                # 旧 exe 都会由 finally 的重试兜底删除
                pending_old_script_exes.append(old_exe)
                logger.info('[%s] 检测到新版本脚本: %s，关闭旧进程并换血', flow_key, new_exe)
                if close_on_exit or close_on_fail:
                    close_flow_processes(logger, flow_key, pid, window_process_names)
                launch_ts = time.time()
                new_pid = _launch_maybe_elevated(logger, new_exe)
                if not new_pid:
                    return False, f"[{flow_key}] 更新换血失败: 新版本启动失败 {new_exe}"
                exe_path = new_exe
                pid = new_pid
                if not _sleep_interruptible(int(cfg.get("startup_wait_sec", 10)), stop_check):
                    return _abort_for_stop()
                hwnd, window_pid = _wait_window_for_flow(
                    pid,
                    timeout=window_wait_sec,
                    title_keywords=window_title_keywords,
                    process_names=window_process_names,
                    launched_after=launch_ts,
                    logger=logger,
                    stop_check=stop_check,
                )
                if not hwnd:
                    return False, f"[{flow_key}] 更新换血失败: 未找到新版本窗口"
                if window_pid and window_pid != pid:
                    pid = window_pid
                block_reason = _uipi_block_reason(pid)
                if block_reason:
                    return False, f"[{flow_key}] 更新换血失败: {block_reason}"
                _log_script_version(flow_key, new_exe, logger)
                if _delete_old_script_exe(
                    old_exe, new_exe_path=new_exe, logger=logger, flow_key=flow_key
                ) and old_exe in pending_old_script_exes:
                    pending_old_script_exes.remove(old_exe)
                step_local_region.clear()
                i += 1
                continue

            refreshed_hwnd = _refresh_flow_window(
                pid,
                current_hwnd=hwnd,
                title_keywords=window_title_keywords,
            )
            if refreshed_hwnd and refreshed_hwnd != hwnd:
                logger.info(
                    '[%s] 检测到窗口切换: %s -> %s %s -> %s',
                    flow_key,
                    hwnd,
                    refreshed_hwnd,
                    _window_rect(hwnd),
                    _window_rect(refreshed_hwnd),
                )
                hwnd = refreshed_hwnd
                step_local_region.pop(i, None)
            else:
                # 句柄真死了（游戏重建窗口/换进程承载）→ 按进程名重新接管
                new_hwnd, new_pid = _recover_flow_window(
                    pid, hwnd, window_title_keywords, window_process_names, logger, flow_key,
                )
                if new_hwnd:
                    hwnd = new_hwnd
                    if new_pid:
                        pid = new_pid
                    step_local_region.pop(i, None)

            ocr_strategy_note = ""
            if spec.ocr_match_mode and spec.ocr_match_mode != "legacy":
                ocr_strategy_note += f" [OCR模式: {spec.ocr_match_mode}]"
            if spec.ocr_anchor:
                ocr_strategy_note += " [锚点已配置]"
            if spec.ocr_near:
                ocr_strategy_note += " [几何约束已配置]"
            logger.info(
                '[%s] 步骤%s: %s (%s) [目标文字: "%s"] [当前尝试: %s] [搜索范围: %s] [OCR备选: %s]%s',
                flow_key,
                spec.no,
                spec.name,
                spec.action,
                spec.target_label,
                step_attempts.get(i, 0) + 1,
                spec.search_scope,
                '启用' if spec.enable_ocr else '禁用',
                ocr_strategy_note,
            )

            # 全屏遮罩/活动弹窗兜底（2026-11-26 WorkBuddy 成长计划事故）：应用自己弹的
            # 活动页会把左侧菜单/头像整块压住，步骤级 dismiss_texts 覆盖不到只有 ✕ 的
            # 遮罩。流程配了 overlay_guard 才做一次特征扫描，命中就按配置动作关闭。
            # 启动后才弹出来的第三方挡路窗口：按 recheck_sec 节流，每个步骤前复检一次
            _dismiss_external_popups(logger, flow_key, cfg)
            overlay_guard = step.get("overlay_guard", cfg.get("overlay_guard"))
            if overlay_guard:
                _dismiss_flow_overlay(
                    logger,
                    flow_key,
                    hwnd,
                    overlay_guard,
                    scales,
                    confidences,
                    stop_check=stop_check,
                    state=overlay_state,
                )

            located = _locate_step_target(
                logger,
                flow_key,
                cfg,
                spec,
                hwnd=hwnd,
                pid=pid,
                window_title_keywords=window_title_keywords,
                window_process_names=window_process_names,
                step_local_region=step_local_region,
                scales=scales,
                confidences=confidences,
                stop_check=stop_check,
            )
            if located.stopped:
                return False, f"[{flow_key}] 用户已请求停止"
            hwnd, pid = located.hwnd, located.pid
            center, match_method = located.center, located.match_method
            local_region = located.local_region

            matched = (
                (spec.action == "wait_process" and match_method == "process")
                or spec.action in _BUILTIN_ACTIONS
                or center is not None
            )
            if not matched:
                if spec.optional_if_missing:
                    logger.info('[%s] 可选步骤%s未出现，跳过: %s', flow_key, spec.no, spec.name)
                    step_attempts[i] = 0
                    step_local_region.pop(i, None)
                    i += 1
                    continue
                next_i = _next_step_after_failure(
                    spec, logger, flow_key, step_attempts, reason="未匹配"
                )
                if next_i is None:
                    _collect_failure_evidence(
                        logger=logger,
                        flow_key=flow_key,
                        step=step,
                        name=spec.name,
                        step_no=spec.no,
                        action=spec.action,
                        target_texts=spec.target_texts,
                        template=spec.template,
                        hwnd=hwnd,
                        retry_count=step_attempts[i],
                        max_attempts=spec.max_attempts,
                        step_enable_ocr=spec.enable_ocr,
                        log_panel_frac=_flow_log_panel_frac(cfg),
                    )

                    return False, f"[{flow_key}] 步骤失败: {spec.name} 未匹配模板/OCR（超过重试上限）"
                i = next_i
                continue

            _log_step_match(
                logger=logger,
                flow_key=flow_key,
                step_no=spec.no,
                step_name=spec.name,
                target_label=spec.target_label,
                match_method=match_method,
                center=center,
                process_name=spec.process_name,
            )
            steps_hit.add(spec.name)
            steps_hit_ts[spec.name] = time.time()

            # 找到元素后，计算局部搜索区域（模板200%大小），用于后续确认和重试
            if center and spec.template and spec.search_scope != "screen":
                local_region = _calc_local_search_region(center, spec.template, hwnd, scale=2.0)
                step_local_region[i] = local_region
                if local_region:
                    logger.debug('[%s] 步骤%s 局部搜索区域: %s', flow_key, spec.no, local_region)

            # 点击前时效围栏（2026-12-09 WorkBuddy 卡片轮换实锤）：匹配到目标后、
            # 真正发点击之前，再确认一次目标文字还在点击区域里。只在步骤显式配置
            # `click_guard_missing_texts` 时生效；复核不过就当本轮没匹配上，交给
            # 既有的重试/回退链（不在这里消耗重试次数，避免和确认失败叠加）。
            if (
                center
                and spec.action in ("click_template", "click_fixed")
                and not spec.no_click
                and not spec.hover
            ):
                stale_reason = _stale_target_reason(logger, hwnd, step, center)
                if stale_reason:
                    logger.warning(
                        '[%s] 步骤%s「%s」点击前复核未通过: %s，放弃本次点击，重新定位', flow_key, spec.no, spec.name, stale_reason
                    )
                    center = None
                    match_method = None
                    continue

            if spec.action in ("click_template", "click_fixed"):
                clicked, click_msg, hwnd, local_region = _click_step_target(
                    logger,
                    flow_key,
                    cfg,
                    spec,
                    hwnd=hwnd,
                    pid=pid,
                    window_title_keywords=window_title_keywords,
                    center=center,
                    match_method=match_method,
                    local_region=local_region,
                    step_local_region=step_local_region,
                    stop_check=stop_check,
                    abort_for_stop=_abort_for_stop,
                )
                if not clicked:
                    return False, click_msg
            elif spec.action == "wait_template":
                logger.info('[%s] 状态确认通过: %s', flow_key, spec.name)
            elif spec.action == "wait_process":
                logger.info('[%s] 目标进程已出现: %s', flow_key, spec.process_name)
            elif spec.action in _BUILTIN_ACTIONS:
                prev_hwnd = hwnd
                dispatch_ok, dispatch_msg, hwnd, pid = _dispatch_step_action(
                    logger=logger,
                    flow_key=flow_key,
                    step=step,
                    name=spec.name,
                    step_no=spec.no,
                    action=spec.action,
                    hwnd=hwnd,
                    pid=pid,
                    scales=scales,
                    confidences=confidences,
                    stop_check=stop_check,
                    reused_window=reused_window,
                    launched_after=launch_ts,
                    steps_hit_ts=steps_hit_ts,
                    flow_started_ts=flow_started_ts,
                    flow_cfg=cfg,
                )
                if hwnd != prev_hwnd:
                    step_local_region.pop(i, None)
                if not dispatch_ok:
                    if "用户停止" in str(dispatch_msg):
                        # 用户主动停止不是故障：只留一行日志，不写 flow_failures
                        # （否则每次手动停止都多一条假失败记录）。
                        logger.info('[%s] 步骤%s由用户停止: %s', flow_key, spec.no, spec.name)
                        return False, dispatch_msg
                    if is_updating_skip(dispatch_msg):
                        # 客户端/游戏在更新：外部原因，不是失败。不写失败取证、
                        # 不重试，直接把跳过语缀带回上层记 skipped（2026-12-07 #694）。
                        logger.warning(
                            '[%s] 步骤%s因更新跳过: %s (%s)', flow_key, spec.no, spec.name, dispatch_msg
                        )
                        return False, dispatch_msg
                    # 2026-12-10 WorkBuddy #744/#748：wait_for_log 等内建动作的
                    # 失败此前在此直接 return，on_fail=retry_prev 从未生效
                    # （它只接在「模板/OCR 未匹配」与「确认策略失败」两条路径）。
                    # 两轮失败都是一次点头像 + 15s 等待就终止：#744 点击早于聚焦
                    # 刷新回填（45ms 之差，!shouldShow 静默跳过自动领取）、#748
                    # 失败保留进程 + 复用窗口，残留展开菜单被第二次点击 toggle
                    # 关闭。这里接通回退：未超 max_attempts 时先执行配置的清场
                    # 动作（收残留弹层）再回退上一步，两类形态都能自愈。
                    if _retry_prev_should_backoff(
                        step, i, step_attempts.get(i, 0), spec.max_attempts
                    ):
                        step_attempts[i] = step_attempts.get(i, 0) + 1
                        _run_retry_prev_recover(logger, flow_key, hwnd, step)
                        logger.warning(
                            '[%s] 步骤%s执行失败(%s)，回退到上一步重试 (%s/%s)',
                            flow_key,
                            spec.no,
                            dispatch_msg,
                            step_attempts[i],
                            spec.max_attempts,
                        )
                        i = spec.index - 1
                        continue
                    # 2026-11-03 实锤（崩铁自塑尘脂）：action 分支失败以前三层都不打日志，
                    # 只留日报一行 ❌，连 flow_failures 都没记录。这里补日志 + 统一取证
                    # （截图 + 当帧 OCR 写库），下次首跑失败能直接看图定位。
                    logger.error(
                        '[%s] 步骤%s执行失败: %s (%s)', flow_key, spec.no, spec.name, dispatch_msg
                    )
                    _collect_failure_evidence(
                        logger=logger,
                        flow_key=flow_key,
                        step=step,
                        name=spec.name,
                        step_no=spec.no,
                        action=spec.action,
                        target_texts=spec.target_texts,
                        template=spec.template,
                        hwnd=hwnd,
                        retry_count=step_attempts.get(i, 0),
                        max_attempts=spec.max_attempts,
                        step_enable_ocr=spec.enable_ocr,
                        error=str(dispatch_msg)[:500],
                        log_panel_frac=_flow_log_panel_frac(cfg),
                    )
                    return False, dispatch_msg

            if spec.action in ("click_template", "click_fixed") and not spec.no_click:
                ok, reason = execute_confirm_strategy(
                    logger=logger,
                    hwnd=hwnd,
                    step=step,
                    scales=scales,
                    confidences=confidences,
                    enable_ocr=spec.enable_ocr,
                    local_region=local_region,
                    stop_check=stop_check,
                )

                if not ok:
                    next_i = _next_step_after_failure(
                        spec,
                        logger,
                        flow_key,
                        step_attempts,
                        reason=f"确认失败({reason})",
                    )
                    if next_i is None:
                        # 2026-11-04 实锤：绝区零「点击进入游戏」三次「元素 10s 未消失」，
                        # 一张失败截图都没有、flow_failures 里也没有 ZZZ_MONTHLY。取证此前
                        # 只覆盖「未匹配模板/OCR」(2456) 与「内建动作失败」(2574) 两条路径，
                        # 确认失败重试耗尽直接 return，事后完全查不出当时窗口长什么样。
                        logger.error(
                            '[%s] 步骤%s确认失败且重试耗尽: %s (%s)', flow_key, spec.no, spec.name, reason
                        )
                        _collect_failure_evidence(
                            logger=logger,
                            flow_key=flow_key,
                            step=step,
                            name=spec.name,
                            step_no=spec.no,
                            action=spec.action,
                            target_texts=spec.target_texts,
                            template=spec.template,
                            hwnd=hwnd,
                            retry_count=step_attempts[i],
                            max_attempts=spec.max_attempts,
                            step_enable_ocr=spec.enable_ocr,
                            error=f"确认失败: {reason}"[:500],
                            log_panel_frac=_flow_log_panel_frac(cfg),
                        )
                        return False, f"[{flow_key}] 步骤失败: {spec.name} ({reason})（超过重试上限）"
                    i = next_i
                    continue
                logger.info('[%s] 步骤%s确认成功 [%s]', flow_key, spec.no, reason)

            # 薅羊毛成功取证（2026-12-13）：判成功也要留帧 + 当帧 OCR 原文，
            # 否则"领到了"同样只是一句自证。只对领取/核验动作生效，失败不影响流程。
            _capture_wool_success_evidence(logger, flow_key, hwnd, spec, cfg)

            # 日志面板逐步原文（2026-12-18）：只在流程配置 log_panel_ocr 打开时做，
            # 把工具自己的面板日志搬进 auto_runner.log（CJ 这类流程的唯一证据）。
            _capture_log_panel_progress(logger, flow_key, hwnd, spec, step, cfg)

            if not spec.optional_if_missing:
                verified_step_indices.add(i)
            step_attempts[i] = 0
            step_local_region.pop(i, None)

            if stop_after_step and spec.name == stop_after_step:
                _sleep_interruptible(spec.post_delay, stop_check)
                close_on_exit = False
                logger.info('[%s] 已达到提前返回步骤: %s，保持流程进程继续运行', flow_key, stop_after_step)
                return True, f"[{flow_key}] 已完成到步骤: {stop_after_step}"

            _sleep_interruptible(spec.post_delay, stop_check)
            i += 1

        # ── 薅羊毛结束强制成败判定（2026-12-13）────────────────────────
        # 无论前置步骤如何跳转/跳过，薅羊毛流程到达终点前必须确认其结束判定
        # 步骤在本轮真实执行并通过，未通过强制判红并留取证，绝不放行假成功。
        if str(flow_key or "").strip().upper() in _WOOL_FLOW_KEYS:
            required_indices = _wool_required_verify_indices(cfg, flow_key)
            missing_indices = [idx for idx in required_indices if idx not in verified_step_indices]
            if not required_indices or missing_indices:
                err_msg = (
                    f"[{flow_key}] 薅羊毛流程未通过强制结束成败判定"
                    f"（终验步骤未执行或被跳过：required={required_indices}, verified={sorted(verified_step_indices)}）"
                )
                logger.error(err_msg)
                _collect_failure_evidence(
                    logger=logger,
                    flow_key=flow_key,
                    step=steps[-1] if isinstance(steps[-1], dict) else {},
                    name=str((steps[-1] if isinstance(steps[-1], dict) else {}).get("name") or "结束成败判定"),
                    step_no=len(steps),
                    action=str((steps[-1] if isinstance(steps[-1], dict) else {}).get("action") or ""),
                    target_texts=[],
                    template="",
                    hwnd=hwnd,
                    retry_count=0,
                    max_attempts=0,
                    step_enable_ocr=False,
                    error=err_msg[:500],
                )
                return False, err_msg

        flow_ok = True
    finally:
        # 2026-11-05：复用用户已经开着的游戏窗口时，进程不是本流程拉起来的，
        # 买完直接杀掉会误伤正在玩的游戏（NTE_MONTHLY 的 skip_steps_if_process
        # 就是为接管已运行游戏设计的）。只有自己启动的才按配置关闭；确实要连
        # 复用窗口一起关，显式配 close_reused_window: true。
        if close_on_exit and reused_window and not cfg.get("close_reused_window", False):
            logger.info('[%s] 复用已运行窗口，保留游戏进程', flow_key)
        elif close_on_exit and (flow_ok or close_on_fail):
            close_flow_processes(logger, flow_key, pid, window_process_names)
        elif close_on_exit:
            logger.info('[%s] 流程未成功，按配置保留进程(close_process_on_fail=false)', flow_key)
        # 流程结束（成功/失败/提前返回/用户停止）后，重试删除本轮换血遗留的旧版本 exe。
        # 放在进程清理之后：若旧进程刚被关闭，文件锁可能到此刻才释放。
        if pending_old_script_exes:
            _retry_delete_old_script_exes(
                pending_old_script_exes, logger=logger, flow_key=flow_key
            )
    return True, f"[{flow_key}] 流程执行成功"
