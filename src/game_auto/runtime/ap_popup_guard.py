"""蓝色星原（ok-ap）家园收菜「上限已满」确认弹窗守卫。

背景（2026-12-21 实机定位，证据见下）
--------------------------------------
ok-ap 的 `claim_home`（`working/src/home/harvest.py:35`）是**白名单式**画面识别，
只认三种画面：升级弹窗、收获页右上 X、家园页锚点。元素微粒存满后点「领取」，
游戏先弹「上限已满 / 部分元素微粒存储上限已满，是否仍要领取？ / 取消·确认」，
循环里没有任何分支认识它，于是空等 20 秒（`10 + len(_CLAIM_FEATURES) * 5.0`，
硬编码，非账号配置）→ `TimeoutError: Loop time out.` → HomeDailyTask 抛异常 →
整个「一键日常」中止（12-21 两轮都是 0/5，后面的委托每日/每日收菜/家园订单全没跑）。

时间预算（本机实测）：
- 弹窗出现 → 异常：20.0s（12-21 13:39:25.230 点领取 → 13:39:45.172 超时）
- 点掉确认后 ok-ap 还要关收获页、领牧场、再关收获页：约 1.4s（12-19 实测）
- 区域 OCR 单轮：0.12~0.40s（本机 `_ocr_scan` 实测日志）
所以门槛不是「20 秒前点掉」，而是**10 秒内点掉**，本模块按 1.0s 轮询（单轮区域 OCR 实测 0.39~0.52s，一个周期约 1.5s）。

面板几何（1920x1080 四张实机弹窗实测）：
- 标题 y≈0.39；按钮行 y≈0.59~0.64
- 「取消」x≈840~1065、「确认」x≈1110~1390，两枚都是**同色深色胶囊**
  （取消 50,50,53 / 确认 50,51,54，肉眼几乎分不出来）
- 确认按钮左侧有一枚绿色勾选图标（x≈1120，实测 90,98,75）。2026-12-21 曾据
  这一点误以为「确认偏绿可作判据」，实测确认按钮本体是同一片灰，**颜色区分不了
  两个按钮**，只能靠 OCR 文字位置（确认 x 中心 ≈1258、取消 ≈959）。

判据（三件套少一件都不动手）
----------------------------
1. 标题块文字含「上限已满」
2. 有整块文字的「取消」，也有整块文字的「确认」（允许 OCR 粘标点，"
   确认孵化"这种正文里的词不算：要求规范化后整块相等）
3. 两者同一行（|dy| ≤ 9% 窗高）且确认在取消右侧

上游 issue #41（2026-10-03 起）、#359（2026-12-20）同因未修，v0.11.6 是当前最新，
本地 `harvest.py` 与上游 HEAD blob 一致（b94d8dc），所以只能在这边兜。

调用约定
--------
- 只在本机 ok-ap 跑「一键日常」期间挂载（`automation_controller._monitor_game`），
  `execute_task` 的 finally 摘掉；游戏进程消失时线程自己退出。
- 线程内任何异常都吞掉只记日志：守卫不能把任务搞挂。
- dry_run=True 时只识别不点击（冒烟用）。
- OCR / 点击 / 找窗口 / 取窗口矩形全部可注入，单测不碰真机。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .ocr_text import normalize_ocr_text

# 弹窗搜索区域（相对窗口 左/上/右/下）：标题 0.39、按钮行 0.59~0.64，四周留余量
DEFAULT_REGION_REL: Tuple[float, float, float, float] = (0.18, 0.30, 0.82, 0.70)
# 按钮同一行判定：两枚按钮中心实测同高（y≈664/1080≈0.615），留足余量
ROW_TOLERANCE_RATIO = 0.09
TITLE_KEYWORDS = ("上限已满",)
CANCEL_TEXTS = ("取消",)
CONFIRM_TEXTS = ("确认", "确定", "確定")
TITLE_MIN_CONFIDENCE = 0.4
BUTTON_MIN_CONFIDENCE = 0.4
POLL_INTERVAL_SEC = 1.0
# 一次运行最多点几次：正常一天只弹一次（领建筑那一下），3 次足够兜重复弹
MAX_CLICKS_PER_SESSION = 3
# 同一处连续点两下的间隔：给游戏关门/翻页留时间
CLICK_COOLDOWN_SEC = 8.0
# 点完多久复查：实测收获页 ~0.5s 内出来
VERIFY_AFTER_CLICK_SEC = 1.0
# 游戏进程消失后线程退出；另有硬上限防呆（正常日常 2~5 分钟）
MAX_SESSION_SEC = 45 * 60
# 窗口不在前台时跳过点击的日志节流
FOREGROUND_WARN_INTERVAL_SEC = 30.0


@dataclass(frozen=True)
class CapDialog:
    """一次「上限已满」弹窗的识别结果（坐标是屏幕绝对坐标）。"""

    title: str
    title_confidence: float
    cancel: Tuple[int, int]
    cancel_text: str
    confirm: Tuple[int, int]
    confirm_text: str
    confirm_confidence: float


def _norm(text: object) -> str:
    return normalize_ocr_text(text)


def _confidence(item: Dict) -> float:
    try:
        return float(item.get("confidence") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _center(item: Dict) -> Tuple[int, int]:
    center = item.get("center") or (0, 0)
    try:
        return int(center[0]), int(center[1])
    except (TypeError, ValueError, IndexError):
        return 0, 0


def _best_title(items: Iterable[Dict]) -> Optional[Tuple[str, float]]:
    best: Optional[Tuple[str, float]] = None
    for item in items:
        text = _norm(item.get("text"))
        if not text or not any(word in text for word in TITLE_KEYWORDS):
            continue
        conf = _confidence(item)
        if conf < TITLE_MIN_CONFIDENCE:
            continue
        if best is None or conf > best[1]:
            best = (text, conf)
    return best


def _buttons(items: Iterable[Dict], texts: Sequence[str]) -> List[Tuple[float, str, Tuple[int, int]]]:
    """整块文字等于候选词的块（"确认孵化"这类正文不算按钮）。"""
    found: List[Tuple[float, str, Tuple[int, int]]] = []
    for item in items:
        text = _norm(item.get("text"))
        if not text or text not in texts:
            continue
        conf = _confidence(item)
        if conf < BUTTON_MIN_CONFIDENCE:
            continue
        found.append((conf, text, _center(item)))
    found.sort(key=lambda row: row[0], reverse=True)
    return found


def find_cap_dialog(items: Sequence[Dict], *, window_height: int) -> Optional[CapDialog]:
    """从一次 OCR 结果里认出「上限已满」确认框；认不出返回 None。

    纯函数：不截图、不点击，单测直接喂构造块。
    """
    if not items or window_height <= 0:
        return None
    title = _best_title(items)
    if title is None:
        return None
    cancels = _buttons(items, CANCEL_TEXTS)
    confirms = _buttons(items, CONFIRM_TEXTS)
    if not cancels or not confirms:
        return None
    tolerance = max(12.0, window_height * ROW_TOLERANCE_RATIO)
    for conf, confirm_text, confirm_xy in confirms:
        for _cancel_conf, cancel_text, cancel_xy in cancels:
            if cancel_xy[0] >= confirm_xy[0]:
                continue
            if abs(cancel_xy[1] - confirm_xy[1]) > tolerance:
                continue
            return CapDialog(
                title=title[0],
                title_confidence=title[1],
                cancel=cancel_xy,
                cancel_text=cancel_text,
                confirm=confirm_xy,
                confirm_text=confirm_text,
                confirm_confidence=conf,
            )
    return None


def region_from_rect(rect: Sequence[int], rel: Tuple[float, float, float, float] = DEFAULT_REGION_REL):
    """窗口屏幕矩形 → 弹窗搜索区域 (left, top, width, height)。"""
    left, top, width, height = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
    x1 = left + int(round(width * rel[0]))
    y1 = top + int(round(height * rel[1]))
    x2 = left + int(round(width * rel[2]))
    y2 = top + int(round(height * rel[3]))
    return x1, y1, max(1, x2 - x1), max(1, y2 - y1)


def _find_hwnd_by_process(process_name: str) -> Optional[int]:
    import win32gui
    import win32process
    import psutil

    target = (process_name or "").lower()
    if not target:
        return None
    found: List[int] = []

    def _cb(hwnd, _extra):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return
        try:
            _tid, pid = win32process.GetWindowThreadProcessId(hwnd)
            name = (psutil.Process(pid).name() or "").lower()
        except Exception:
            return
        if name == target:
            found.append(hwnd)

    win32gui.EnumWindows(_cb, None)
    return found[0] if found else None


def _foreground_pid() -> int:
    import win32gui
    import win32process

    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return 0
        return int(win32process.GetWindowThreadProcessId(hwnd)[1])
    except Exception:
        return 0


def _default_ocr(logger: logging.Logger, hwnd: int, region) -> List[Dict]:
    from .window_ops import ocr_window

    return ocr_window(logger, hwnd, region)


def _default_click(hwnd: int, screen_xy: Tuple[int, int], rect: Sequence[int]) -> bool:
    from .window_ops import click_window_local, to_local

    lx, ly = to_local(rect, screen_xy)
    return click_window_local(hwnd, lx, ly)


def _default_rect(hwnd: int) -> Optional[Sequence[int]]:
    from .window_ops import window_rect

    return window_rect(hwnd)


class ApPopupGuard:
    """轮询游戏窗口区域，命中「上限已满」就点确认；独立守护线程。"""

    def __init__(
        self,
        logger: logging.Logger,
        *,
        process_name: str = "AzurPromilia.exe",
        interval: float = POLL_INTERVAL_SEC,
        max_clicks: int = MAX_CLICKS_PER_SESSION,
        dry_run: bool = False,
        find_hwnd: Optional[Callable[[str], Optional[int]]] = None,
        ocr: Optional[Callable[[logging.Logger, int, object], List[Dict]]] = None,
        click: Optional[Callable[[int, Tuple[int, int], Sequence[int]], bool]] = None,
        rect_of: Optional[Callable[[int], Optional[Sequence[int]]]] = None,
        foreground_pid: Optional[Callable[[], int]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.logger = logger
        self.process_name = process_name
        self.interval = max(0.1, float(interval))
        self.max_clicks = max(1, int(max_clicks))
        self.dry_run = bool(dry_run)
        self._find_hwnd = find_hwnd or _find_hwnd_by_process
        self._ocr = ocr or _default_ocr
        self._click = click or _default_click
        self._rect_of = rect_of or _default_rect
        self._foreground_pid = foreground_pid or _foreground_pid
        self._clock = clock
        self._sleep = sleep
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._game_pid = 0
        self._clicks = 0
        self._last_click_at = 0.0
        self._last_fg_warn = 0.0
        self._finished_reason = ""
        # 统计（日志与验收看这几个数）
        self.scans = 0
        self.hits = 0

    # ── 生命周期 ──────────────────────────────────────────────
    def start(self, game_pid: int = 0) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        self._game_pid = int(game_pid or 0)
        self._thread = threading.Thread(target=self._loop, name="ApPopupGuard", daemon=True)
        self._thread.start()
        self.logger.info(
            "[AP守卫] 已挂载：%.1fs 轮询、最多点 %s 次、dry_run=%s、pid=%s",
            self.interval, self.max_clicks, self.dry_run, self._game_pid or "-",
        )
        return True

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        if thread is not None:
            self.logger.info(
                "[AP守卫] 已卸载：扫描 %s 次、命中 %s 次、点击 %s 次%s",
                self.scans, self.hits, self._clicks,
                f"（{self._finished_reason}）" if self._finished_reason else "",
            )
        self._thread = None

    @property
    def alive(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    # ── 主循环 ────────────────────────────────────────────────
    def _loop(self) -> None:
        started = self._clock()
        while not self._stop.is_set():
            try:
                if self._clock() - started > MAX_SESSION_SEC:
                    self._finished_reason = "超过单次会话上限"
                    break
                if self._game_pid and not self._pid_alive(self._game_pid):
                    self._finished_reason = "游戏进程已退出"
                    break
                self.tick()
            except Exception as exc:  # noqa: BLE001 - 守卫绝不允许把任务搞挂
                self.logger.debug("[AP守卫] 轮次异常（已忽略）: %s", exc)
            self._sleep(self.interval)

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        try:
            import psutil

            return bool(psutil.pid_exists(pid))
        except Exception:
            return True

    def tick(self) -> str:
        """扫一轮：返回 'no-window' / 'no-dialog' / 'cooldown' / 'skipped-fg' /
        'clicked' / 'dry-run'。单测直接调它。"""
        hwnd = self._find_hwnd(self.process_name)
        if not hwnd:
            return "no-window"
        rect = self._rect_of(hwnd)
        if not rect:
            return "no-window"
        region = region_from_rect(rect)
        try:
            items = self._ocr(self.logger, hwnd, region) or []
        except Exception as exc:  # noqa: BLE001 - OCR 抖动不许打断任务，也不许瞎点
            self.logger.debug("[AP守卫] OCR 失败（本轮不判定）: %s", exc)
            return "ocr-error"
        self.scans += 1
        dialog = find_cap_dialog(items, window_height=int(rect[3]))
        if dialog is None:
            return "no-dialog"
        self.hits += 1
        now = self._clock()
        if self._clicks >= self.max_clicks:
            return "max-clicks"
        if now - self._last_click_at < CLICK_COOLDOWN_SEC:
            return "cooldown"
        game_pid = self._game_pid or self._pid_of(hwnd)
        fg_pid = self._foreground_pid()
        if game_pid and fg_pid and fg_pid != game_pid:
            if now - self._last_fg_warn >= FOREGROUND_WARN_INTERVAL_SEC:
                self._last_fg_warn = now
                self.logger.warning(
                    "[AP守卫] 命中「%s」但游戏窗口不在前台（前台 pid=%s，游戏 pid=%s），不点击",
                    dialog.title, fg_pid, game_pid,
                )
            return "skipped-fg"
        if self.dry_run:
            self.logger.info(
                "[AP守卫] dry-run 命中「%s」：确认@%s 取消@%s（不点击）",
                dialog.title, dialog.confirm, dialog.cancel,
            )
            self._last_click_at = now
            return "dry-run"
        ok = bool(self._click(hwnd, dialog.confirm, rect))
        self._clicks += 1
        self._last_click_at = now
        self.logger.info(
            "[AP守卫] 命中「%s」(%.2f) → 点击确认 @%s（第 %s/%s 次，click=%s；取消@%s）",
            dialog.title, dialog.confirm_confidence, dialog.confirm,
            self._clicks, self.max_clicks, "ok" if ok else "send-failed", dialog.cancel,
        )
        self._sleep(VERIFY_AFTER_CLICK_SEC)
        still = self._dialog_present(hwnd, rect)
        if still:
            self.logger.warning(
                "[AP守卫] 点完 %ss 后弹窗仍在（可能是点击没落到按钮上，或连续弹了第二次），下一轮再判",
                VERIFY_AFTER_CLICK_SEC,
            )
        else:
            self.logger.info("[AP守卫] 弹窗已消失，交回 ok-ap 继续收菜")
        return "clicked"

    def _pid_of(self, hwnd: int) -> int:
        try:
            from .window_ops import hwnd_pid

            return int(hwnd_pid(hwnd))
        except Exception:
            return 0

    def _dialog_present(self, hwnd: int, rect: Sequence[int]) -> bool:
        try:
            items = self._ocr(self.logger, hwnd, region_from_rect(rect)) or []
        except Exception:
            return False
        return find_cap_dialog(items, window_height=int(rect[3])) is not None
