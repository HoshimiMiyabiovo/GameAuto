"""全局热键游戏截图（类似 Xbox Game Bar，2026-11-10）。

数据流：GUI 启动 → ``start()`` 注册 pynput 全局热键 + 后台预热 WGC → 用户按键
→ pynput 监听线程回调 → ``grab_screen(前台窗口 region)`` → 落盘
``data/artifacts/game_shots`` → 系统提示音 + 经 notify 回调发 Qt toast →
写 GameAutomation 日志。

不变量与坑：
- **与 Qt 完全解耦**：本模块不 import PySide6。热键回调运行在 pynput 监听线程，
  只能调线程安全的 ``notify``；调用方用 ``bridge.emit_event`` 包装，Qt 会以
  QueuedConnection 投递到主线程（ui/bridge_views/common.py 的线程模型）。
- **绝不抢前台**：截图是被动读取，不调 SetForegroundWindow / BringWindowToTop /
  SetWindowPos，否则会打断正在跑的自动化批次（01-workflow.md:34 实操作互斥口径）。
- **启动即预热**：``grab_screen`` 首次调用要建 WGC 会话（最多 2.5s）。若等用户
  第一次按键才建，就不是"实时"了，所以 start() 立刻在后台线程预热一次。
- **坐标单位**：``grab_screen`` 吃 (left, top, width, height)，而
  ``win32gui.GetWindowRect`` 返回 (left, top, right, bottom)；多屏负坐标/越界
  一律退回全屏，避免 WGC 的 crop 截偏（monthly_shop_evidence._window_region 同口径）。
- **独占全屏**：游戏全屏时 GUI 窗口在后台，应用内 toast 看不见，所以默认发一个
  系统提示音作为即时反馈；不做 topmost 覆盖窗，那会与"不抢前台"冲突。
- **裸键热键要配游戏门禁**：``game_window_only=true`` 时只有前台进程命中游戏档案才截图。
  单键（如 ``-``）在任意应用都会触发，不加门禁就是打字每敲一个减号落一张图；
  跳过时静默（只留 debug 日志），否则在别的窗口里按符号会弹 toast 干扰。
- **UIPI**：低完整性进程收不到发给高完整性窗口的键盘事件，GUI 需与游戏同级权限
  （管理员启动脚本），与点击自动化的口径一致。
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Optional, Set, Tuple

import win32gui
import win32process

from ..settings import manager as cfg_manager
from ..settings.defaults import DEFAULT_GAME_SHOT
from ..settings.paths import GAME_SHOT_DIR
from .file_ownership import ensure_owner_full_control

try:  # Windows 标准库；非 Windows 环境（含纯逻辑回归）允许缺席
    import winsound
except ImportError:  # pragma: no cover - 本项目只在 Windows 运行
    winsound = None
try:  # 进程名仅用于文件名，拿不到就退回窗口标题
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

LOGGER = logging.getLogger("GameAutomation")

# 用户可读的热键写法 → pynput GlobalHotKeys 写法。<win>/<cmd> 走 pynput 的 cmd 键。
_MODIFIER_MAP = {
    "ctrl": "<ctrl>", "control": "<ctrl>",
    "alt": "<alt>", "shift": "<shift>",
    "win": "<cmd>", "cmd": "<cmd>", "super": "<cmd>", "meta": "<cmd>",
}
_PLAIN_KEY_RE = re.compile(r"[a-z0-9]")
_FKEY_RE = re.compile(r"f(?:1[0-2]|[1-9])")
# 允许当主键的符号键：只收标准布局下**不按住 Shift 就能打出**的字符。pynput 的
# HotKey.parse 对单字符走 KeyCode.from_char → VkKeyScan，`?`/`@` 这类会解析成
# "shift+那个键"，实际按键永远不触发——收进白名单等于配出一个看起来生效的假热键。
_SYMBOL_KEYS = set("-=[];',./\\`")
_TAG_INVALID_RE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff._-]+")


def to_pynput_hotkey(spec: str) -> str:
    """把 ``ctrl+alt+s`` 这类写法转成 pynput 的 ``<ctrl>+<alt>+s``。

    支持普通字符键、``_SYMBOL_KEYS`` 里的符号键、F1~F12、以及已经是 pynput 形态的
    ``<ctrl>`` 片段。修饰键可以整体省略（裸 ``-`` 即单键热键），但裸键在任意应用
    都会触发，需要配 ``game_window_only`` 门禁，见 :meth:`GameShotService._on_hotkey`。
    :raises ValueError: 空串或含无法识别的键名（此时服务不启动，不静默降级）。
    """
    parts = [p.strip().lower() for p in str(spec or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("热键不能为空")
    mods: list[str] = []
    plain: list[str] = []
    specials: list[str] = []
    for part in parts:
        if part in _MODIFIER_MAP:
            mods.append(_MODIFIER_MAP[part])
        elif part.startswith("<") and part.endswith(">"):
            specials.append(part)
        elif _PLAIN_KEY_RE.fullmatch(part):
            plain.append(part)
        elif _FKEY_RE.fullmatch(part):
            specials.append(f"<{part}>")
        elif part in _SYMBOL_KEYS:
            plain.append(part)
        else:
            raise ValueError(f"不支持的按键 {part!r}")
    if len(plain) > 1 or (not plain and not specials):
        raise ValueError("必须且只能有一个主键（字母/数字/F1~F12/符号键）")
    return "+".join(mods + specials + plain)


def _safe_tag(text: str, limit: int = 24) -> str:
    """窗口标题/进程名 → 可放进文件名的短标签（去掉 .exe 与非法字符）。"""
    name = str(text or "").strip()
    if name.lower().endswith(".exe"):
        name = name[:-4]
    cleaned = _TAG_INVALID_RE.sub("_", name).strip("._-")
    return (cleaned[:limit] or "screen")


def _window_region(hwnd, screen_size: Optional[Tuple[int, int]] = None):
    """GetWindowRect 的 (l,t,r,b) → grab_screen 的 (l,t,w,h)。

    返回 None 表示退回全屏：窗口最小化/尺寸非法、或落在主屏之外（WGC 固定
    monitor_index=1，多屏上负坐标会让 crop 拿到空白）。
    """
    try:
        left, top, right, bottom = win32gui.GetWindowRect(int(hwnd))
    except Exception:
        return None
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return None
    if screen_size is not None:
        sw, sh = screen_size
        if left < 0 or top < 0 or left + width > sw or top + height > sh:
            return None
    return (left, top, width, height)


def _front_window_info() -> Tuple[Optional[int], str, str]:
    """前台窗口句柄 / 标题 / 进程名。任何一步失败都退回全屏，不让截图挂掉。"""
    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return None, "", ""
        title = ""
        try:
            title = win32gui.GetWindowText(hwnd) or ""
        except Exception as exc:  # noqa: BLE001 - 标题只用于诊断标签
            # 前台窗口可能刚被销毁（GetWindowText 抛 pywintypes.error）；标题丢失
            # 只影响截图文件名里的标签，退回空串继续。
            LOGGER.debug("[自动截图] 前台窗口标题读取失败 (hwnd=%s): %s", hwnd, exc)
        proc = ""
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid and psutil is not None:
                proc = psutil.Process(pid).name()
        except Exception as exc:  # noqa: BLE001 - 进程名同样只是标签
            # psutil 可能没装（顶部 ImportError 兜底成 None），进程也可能已退出
            # （psutil.NoSuchProcess）/被权限拒绝（AccessDenied）。
            LOGGER.debug("[自动截图] 前台窗口进程名读取失败 (hwnd=%s): %s", hwnd, exc)
        return hwnd, title, proc
    except Exception:
        return None, "", ""


def _library_game_identity() -> Tuple[Set[str], Set[str]]:
    """游戏档案登记的 (进程名, 窗口标题关键词) 两个集合，全部小写。

    两处来源合并：注册表里每个档案 ``default_app.game.process_name``（共享默认），
    以及 app_config ``apps.*.game.process_name``（本机值——自动发现的真实 exe 落那边）。
    新增游戏只要在 ``games/<game>.py`` 登记进程名就自动生效，本模块无需再改。
    脚本进程（ok-ww.exe / BetterGI.exe）和启动器不算游戏画面，故不收录。
    """
    procs: Set[str] = set()
    titles: Set[str] = set()

    def _add(dst: Set[str], value) -> None:
        text = str(value or "").strip().lower()
        if text:
            dst.add(text)

    try:
        from ..games import registry

        profiles = list(registry.iter_profiles())
    except Exception as exc:  # noqa: BLE001 - 档案读不了退回 app_config 一侧，别拦住截图
        LOGGER.warning("[游戏截图] 读取游戏档案失败: %s", exc)
        profiles = []
    for profile in profiles:
        game_cfg = (profile.default_app or {}).get("game")
        if isinstance(game_cfg, dict):
            _add(procs, game_cfg.get("process_name"))
        _add(titles, profile.display_name)
    try:
        apps = cfg_manager.get_apps() or {}
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("[游戏截图] 读取本机 app 配置失败: %s", exc)
        apps = {}
    for app_cfg in apps.values():
        if not isinstance(app_cfg, dict):
            continue
        game_cfg = app_cfg.get("game")
        if isinstance(game_cfg, dict):
            _add(procs, game_cfg.get("process_name"))
        _add(titles, app_cfg.get("display_name"))
    return procs, titles


def _is_library_game_window() -> bool:
    """前台窗口是否属于游戏库里的游戏（裸键热键的门禁）。

    先按进程名精确命中；命中不了再按窗口标题含游戏显示名兜底——档案里只登记了一个
    进程名，国服/国际服或换壳 exe 会漏（进程名还可能根本拿不到）。
    标题匹配是宽松信号（浏览器标签页标题带游戏名也会放行），只为少漏不为用户设限。
    """
    try:
        _hwnd, title, proc = _front_window_info()
        if not (proc or title):
            return False
        procs, titles = _library_game_identity()
        if proc and proc.lower() in procs:
            return True
        lowered = title.lower()
        return any(tag in lowered for tag in titles)
    except Exception as exc:  # noqa: BLE001 - 判定失败按"不是游戏"处理，不误导出截图
        LOGGER.debug("[游戏截图] 前台窗口判定失败: %s", exc)
        return False


class GameShotService:
    """随 GUI 启动的全局热键截图服务。

    ``notify(message, color)`` 由调用方提供，必须是线程安全的（内部只发 Qt 信号）。
    ``config`` / ``shot_dir`` 可注入，便于纯逻辑回归，不碰真实桌面与磁盘。
    """

    def __init__(
        self,
        notify: Optional[Callable[..., None]] = None,
        config: Optional[Dict] = None,
        shot_dir=None,
    ) -> None:
        self._notify = notify or (lambda message, color="#2f7d4a": None)
        cfg = dict(DEFAULT_GAME_SHOT)
        cfg.update(config if config is not None else self._load_config())
        self._config: Dict = cfg
        self._shot_dir = Path(shot_dir) if shot_dir is not None else GAME_SHOT_DIR
        self._listener = None
        self._lock = threading.Lock()
        self._last_shot = 0.0
        self._started = False

    @staticmethod
    def _load_config() -> Dict:
        """读 app_config.game_shot（manager.load 已合并默认段，返回深拷贝）。"""
        try:
            return dict(cfg_manager.get("game_shot", {}) or {})
        except Exception as exc:
            LOGGER.warning("[游戏截图] 读取配置失败，使用默认值: %s", exc)
            return {}

    @property
    def hotkey(self) -> str:
        return str(self._config.get("hotkey") or DEFAULT_GAME_SHOT["hotkey"])

    @property
    def game_window_only(self) -> bool:
        """热键是否只在前台为游戏库里的游戏时截图（默认关，组合键行为不变）。"""
        return bool(self._config.get(
            "game_window_only", DEFAULT_GAME_SHOT["game_window_only"],
        ))

    def start(self) -> bool:
        """注册全局热键并后台预热 WGC。失败时明确报错 + toast，不静默假装启用。"""
        if self._started:
            return True
        if not self._config.get("enabled", True):
            LOGGER.info("[游戏截图] 配置已禁用，跳过启动")
            return False
        try:
            combo = to_pynput_hotkey(self.hotkey)
        except ValueError as exc:
            LOGGER.error("[游戏截图] 热键 %r 非法，服务未启动: %s", self.hotkey, exc, exc_info=True)
            self._notify(f"截图热键配置无效：{exc}", "#b04b44")
            return False
        try:
            from pynput import keyboard

            self._listener = keyboard.GlobalHotKeys({combo: self._on_hotkey})
            self._listener.start()
        except Exception as exc:
            LOGGER.error("[游戏截图] 注册全局热键失败: %s", exc, exc_info=True)
            self._listener = None
            self._notify("截图热键注册失败（组合被占用或权限不足）", "#b04b44")
            return False
        self._started = True
        LOGGER.info("[游戏截图] 已启动：热键 %s → %s", self.hotkey, self._shot_dir)
        # WGC 首次建会话最多 2.5s；启动即预热，保证第一次按键就是实时截图
        threading.Thread(target=self._warmup, daemon=True, name="GameShotWarmup").start()
        return True

    def _warmup(self) -> None:
        try:
            from ..runtime.ocr_click_tester import grab_screen

            grab_screen()
            LOGGER.info("[游戏截图] WGC 预热完成，首次按键可即时截图")
        except Exception as exc:
            LOGGER.warning("[游戏截图] WGC 预热失败，首次按键可能延迟: %s", exc)

    def _on_hotkey(self) -> None:
        try:
            if self.game_window_only and not _is_library_game_window():
                # 静默跳过：裸键（如单独一个 "-"）在任何输入框都会触发热键，
                # 此时弹 toast 或响提示音本身就成了新的干扰。
                _hwnd, title, proc = _front_window_info()
                LOGGER.debug(
                    "[游戏截图] 前台不是游戏库里的窗口（%s / %s），跳过",
                    proc or "-", title or "-",
                )
                return
            self.capture()
        except Exception as exc:
            # 回调在 pynput 线程，未捕获异常会静默杀死监听，必须留痕
            LOGGER.exception("[游戏截图] 截图回调异常: %s", exc)
            self._notify("截图失败，详见日志", "#b04b44")

    def capture(self):
        """截当前前台窗口并落盘，返回图片路径；防抖/失败时返回 None。

        只读取画面，不改窗口层级、不聚焦、不置顶；异常一律记日志并通知，
        不向上抛（热键线程不能崩）。
        """
        now = time.monotonic()
        interval = float(self._config.get("min_interval_sec", 0.8))
        with self._lock:
            if now - self._last_shot < interval:
                return None
            self._last_shot = now
        try:
            from ..runtime.ocr_click_tester import grab_screen

            hwnd, title, proc = _front_window_info()
            region = None
            if self._config.get("capture") == "window" and hwnd:
                screen_size = None
                try:
                    import win32api

                    screen_size = (win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1))
                except Exception as exc:  # noqa: BLE001 - 拿不到屏幕尺寸就不校验越界
                    # screen_size 只用于「窗口矩形是否越出屏幕」这道校验；拿不到时
                    # 传 None 表示跳过校验（_window_region 会按不校验处理）。
                    LOGGER.debug("[自动截图] 屏幕尺寸读取失败，跳过越界校验: %s", exc)
                region = _window_region(hwnd, screen_size=screen_size)
            img = grab_screen(region=region)

            max_width = int(self._config.get("max_width", 0) or 0)
            if max_width > 0 and img.width > max_width:
                from PIL import Image

                img.thumbnail((max_width, max_width), resample=Image.Resampling.LANCZOS)
            self._shot_dir.mkdir(parents=True, exist_ok=True)
            fmt = str(self._config.get("format", "png")).lower()
            ext = "jpg" if fmt in ("jpg", "jpeg") else "png"
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            path = self._shot_dir / f"{stamp}_{_safe_tag(proc or title)}.{ext}"
            if ext == "jpg":
                img.convert("RGB").save(
                    path, "JPEG", quality=int(self._config.get("jpeg_quality", 90)), optimize=True
                )
            else:
                # optimize=True 在 1920x1080 上要 1s+，会把"按键即截"拖成卡顿。
                # 低压缩级别换速度，本地留存的图片大一点无所谓。
                img.save(path, "PNG", compress_level=1)
            ensure_owner_full_control(path)

            if self._config.get("sound", True) and winsound is not None:
                try:
                    winsound.PlaySound("SystemAsterisk", winsound.SND_ALIAS | winsound.SND_ASYNC)
                except Exception as exc:
                    LOGGER.debug("[游戏截图] 提示音播放失败: %s", exc)
            if self._config.get("toast", True):
                self._notify(f"截图已保存：{path.name}", "#2f7d4a")
            LOGGER.info(
                "[游戏截图] 已保存 %s（%dx%d，来源=%s，范围=%s）",
                path, img.width, img.height, proc or title or "全屏",
                "窗口" if region else "全屏",
            )
            return path
        except Exception as exc:
            LOGGER.exception("[游戏截图] 截图失败: %s", exc)
            self._notify("截图失败，详见日志", "#b04b44")
            return None

    def stop(self) -> None:
        """注销热键监听。GUI 用 os._exit 强退跳过 atexit，必须显式调用。"""
        if not self._started:
            return
        self._started = False
        try:
            if self._listener is not None:
                self._listener.stop()
        except Exception as exc:
            LOGGER.debug("[游戏截图] 注销热键失败: %s", exc)
        finally:
            self._listener = None
