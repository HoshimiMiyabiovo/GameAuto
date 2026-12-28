"""蓝色星原（ok-ap）日常活跃度的旁路读屏探针（只读，不点不管游戏）。

为什么要有它
------------
用户口径（2026-12-24）："蓝原在领取日常的时候是多少活跃度？现在活跃没满也算成功，
根本不知道。" 查证结论是**两侧都没这个数**：

1. ok-ap 的 `ClaimDailyTask` 进 `page_active` 后只按坐标点一次
   `active_daily_claim_task`（+ 一次 `active_daily_exclamation_mark`），
   2026-12-18/19/22/23/24 五天日志同形态，**没有任何 OCR 读数输出**；
2. 本仓库侧只解析「一键日常」汇总（成功/失败/跳过），判定 `is_all_success`
   与活跃度无关。

所以这里加一层旁路探针：ok-ap 跑的时候，用一个独立线程轮询游戏窗口左下角那块
「60/100 日常活跃度」，读到就落盘（`services/azur_activity_record`），日报再由
`ok_ap_daily_parser` 补一行「日常活跃」。**不点任何按钮、不改 ok-ap 行为**——
这一版只解决"看不见"，"领不全"是另一件事（ok-ap 每天只领一条）。

区域与判据（2026-12-24 实机截图实测）
------------------------------------
截图 1919×1079，把窗口相对区域 rel=(0.17, 0.87, 0.33, 0.97)（约 307×108）
裁出来喂仓库 onnxocr v6 引擎，实测输出（三次不同尺寸的裁剪结果一致）：

    ['60']  ['日活跃度']  ['/100']  ['3小时51分钟']

关键事实：**数字、斜杠分母、标签是三块独立文本**，而且标签被稳定读成
「日活跃度」（少一个「常」字，不能要求 `日常活跃度` 整串）。所以判据是：

- 命中标签：任一文本含「活跃」且整块文本里出现「日」；
- 分母：`/100` 或 `60/100` 两种形态都认，总数必须 == 100；
- 分子：融合在 `60/100` 里就直接用；分成两块时取「同一行、在分母左侧、最近的
  那个纯数字块」（实测 60 在 /100 左边同一行，行高容差 3% 窗高）；
- **周常活跃要排除**：同一面板另一个页签是「周常活跃」，数值上限也是 100，
  整块 OCR 文本里出现「周」就整帧放弃，绝不把周常当日常。

做不到的事（明确写死）
----------------------
- 只在「日常活跃」页可见的那几秒能读到：ok-ap 在 `page_active` 只停留约 5s
  （12-24 实测 11:28:38 进、11:28:42 离开），按 0.8s 轮询（单轮区域 OCR 实测
  0.14~0.71s）能覆盖；读不到就是读不到，**不猜**，日报不加行。
- 不认颜色、不认模板、不做任何点击。
- 截图缩放/多显示器由 `window_rect` 的屏幕矩形换算，相对坐标天然适配。

调用约定
--------
- 只在 `AzurPromilia` 任务监控阶段挂载（`controller/monitor.py::_start_azur_activity_probe`），
  经 `TaskRun.attach` 登记，任务结束统一卸载；游戏进程消失线程自己退出。
- 线程内异常全部吞掉只记日志：探针绝不能把任务搞挂。
- OCR / 找窗口 / 取窗口矩形 / 落盘全部可注入，单测不碰真机。
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from ..services import azur_activity_record
from .ocr_text import normalize_ocr_text

# 读数区域（窗口相对 左/上/右/下）：实机截图 rel=(0.17,0.87,0.33,0.97) 已验证，
# 四边再各留一点余量，兼顾窗口缩放/分辨率差异。
DEFAULT_REGION_REL = (0.16, 0.86, 0.34, 0.98)
# 同一行容差（相对窗高）：实测 60 与 /100 的块中心 y 差 < 1% 窗高
ROW_TOLERANCE_RATIO = 0.03
# 文本块最低置信度：实测四块全部 1.00，0.4 只挡噪点
MIN_CONFIDENCE = 0.4
# 日常活跃上限（游戏内固定 100，实机截图 60/100 + 底部 20/40/60/80/100 奖励档）
TOTAL_EXPECTED = 100
LABEL_KEYWORD = "活跃"
# 周常活跃页签的识别字：出现即整帧放弃（两个页签的数值上限都是 100，不能串）
WEEKLY_KEYWORD = "周"
POLL_INTERVAL_SEC = 0.8
# 个人日常 2~6 分钟；给足余量防呆
MAX_SESSION_SEC = 45 * 60

# 分子块偶尔会把斜杠一起粘进来（2026-12-28 实机 OCR：['80/']['日活跃度']['/100']，
# 旧纯数字判据把 80 当噪音丢掉，只剩页签切换瞬间读到的动画起始 0）。
_NUMBER_RE = re.compile(r"^(\d{1,3})/?$")
_RATIO_RE = re.compile(r"(\d{1,3})\s*/\s*(\d{1,3})")
_SLASH_RE = re.compile(r"/\s*(\d{1,3})")


@dataclass(frozen=True)
class ActivityReading:
    """一次读数（分子/分母 + 原始文本，供日志取证）。"""

    current: int
    total: int
    raw: str

    @property
    def percent(self) -> int:
        if self.total <= 0:
            return 0
        return min(int(self.current / self.total * 100), 100)


def _norm(text: object) -> str:
    return normalize_ocr_text(text)


def _confidence(item: Dict) -> float:
    try:
        return float(item.get("confidence") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _center(item: Dict) -> tuple:
    center = item.get("center") or (0, 0)
    try:
        return int(center[0]), int(center[1])
    except (TypeError, ValueError, IndexError):
        return 0, 0


def _items(items: Iterable[Dict]) -> List[Dict]:
    out: List[Dict] = []
    for item in items or ():
        if not isinstance(item, dict):
            continue
        text = _norm(item.get("text"))
        if not text or _confidence(item) < MIN_CONFIDENCE:
            continue
        cx, cy = _center(item)
        out.append({"text": text, "x": cx, "y": cy, "confidence": _confidence(item)})
    return out


def _valid(current: int, total: int) -> bool:
    return 0 <= current <= total and total == TOTAL_EXPECTED


def parse_activity(items: Sequence[Dict], *, window_height: int = 1080) -> Optional[ActivityReading]:
    """从一次区域 OCR 结果里读出「日常活跃 X/100」；读不出返回 None。

    纯函数：不截图、不落盘，单测直接喂构造块（形态取自 2026-12-24 实机 OCR：
    `['60'] ['日活跃度'] ['/100'] ['3小时51分钟']`）。
    """
    blocks = _items(items)
    if not blocks:
        return None
    joined = "".join(b["text"] for b in blocks)
    if WEEKLY_KEYWORD in joined:
        # 周常活跃页签（同形不同义），整帧放弃
        return None
    if LABEL_KEYWORD not in joined or "日" not in joined:
        # 没看到「日…活跃度」标签：宁可认不出，也不把别处的 x/100 当活跃度
        return None

    # 形态一：分子分母融合在同一块里（"60/100"）
    for block in blocks:
        match = _RATIO_RE.search(block["text"])
        if not match:
            continue
        current, total = int(match.group(1)), int(match.group(2))
        if _valid(current, total):
            return ActivityReading(current=current, total=total, raw=joined)

    # 形态二：分母单独一块（"/100"），分子是左边同一行的纯数字块（允许尾随 '/'）
    tolerance = max(8.0, float(window_height) * ROW_TOLERANCE_RATIO)
    for blocker in blocks:
        match = _SLASH_RE.search(blocker["text"])
        if not match:
            continue
        total = int(match.group(1))
        if total != TOTAL_EXPECTED:
            continue
        candidates: List[tuple] = []
        for block in blocks:
            if block is blocker:
                continue
            number = _NUMBER_RE.match(block["text"])
            if not number:
                continue
            if block["x"] >= blocker["x"]:
                continue
            if abs(block["y"] - blocker["y"]) > tolerance:
                continue
            candidates.append((blocker["x"] - block["x"], int(number.group(1))))
        for _distance, current in sorted(candidates):
            if _valid(current, total):
                return ActivityReading(current=current, total=total, raw=joined)
    return None


def region_from_rect(rect: Sequence[int], rel: tuple = DEFAULT_REGION_REL):
    """窗口屏幕矩形 → 读数搜索区域 (left, top, width, height)。"""
    from .ap_popup_guard import region_from_rect as _impl

    return _impl(rect, rel)


def _find_hwnd_by_process(process_name: str) -> Optional[int]:
    from .ap_popup_guard import _find_hwnd_by_process as _impl

    return _impl(process_name)


def _default_ocr(logger: logging.Logger, hwnd: int, region) -> List[Dict]:
    from .window_ops import ocr_window

    return ocr_window(logger, hwnd, region)


def _default_rect(hwnd: int) -> Optional[Sequence[int]]:
    from .window_ops import window_rect

    return window_rect(hwnd)


class AzurActivityProbe:
    """轮询游戏窗口左下角的活跃度读数；独立线程，读完即落盘。"""

    def __init__(
        self,
        logger: logging.Logger,
        *,
        process_name: str = "AzurPromilia.exe",
        interval: float = POLL_INTERVAL_SEC,
        region_rel: tuple = DEFAULT_REGION_REL,
        find_hwnd: Optional[Callable[[str], Optional[int]]] = None,
        ocr: Optional[Callable[[logging.Logger, int, object], List[Dict]]] = None,
        rect_of: Optional[Callable[[int], Optional[Sequence[int]]]] = None,
        write_record: Optional[Callable[..., object]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.logger = logger
        self.process_name = process_name
        self.interval = max(0.1, float(interval))
        self.region_rel = tuple(region_rel or DEFAULT_REGION_REL)
        self._find_hwnd = find_hwnd or _find_hwnd_by_process
        self._ocr = ocr or _default_ocr
        self._rect_of = rect_of or _default_rect
        self._write_record = write_record or azur_activity_record.write_record
        self._clock = clock
        self._sleep = sleep
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._game_pid = 0
        self._finished_reason = ""
        self._reported = False
        # 统计与结果（日志、日报与验收看这几个）
        self.scans = 0
        self.hits = 0
        self.best: Optional[ActivityReading] = None
        self.first: Optional[ActivityReading] = None

    # ── 生命周期 ──────────────────────────────────────────────
    def start(self, game_pid: int = 0) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        self._game_pid = int(game_pid or 0)
        self._thread = threading.Thread(
            target=self._loop, name="AzurActivityProbe", daemon=True
        )
        self._thread.start()
        self.logger.info(
            "[AP活跃度] 已挂载：%.1fs 轮询窗口左下角活跃度（只读不点）、pid=%s",
            self.interval, self._game_pid or "-",
        )
        return True

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        self._thread = None
        # 收尾结论只打一次（任务收尾可能重复 stop）；直接 tick 的冒烟/单测也走这里
        if not self._reported and (thread is not None or self.scans):
            self._reported = True
            self._report_result()

    @property
    def alive(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def _report_result(self) -> None:
        """收尾结论：读到就报数（未满用 WARNING），没读到就说没读到。"""
        best = self.best
        suffix = f"（{self._finished_reason}）" if self._finished_reason else ""
        if best is None:
            self.logger.info(
                "[AP活跃度] 本次未读到日常活跃度：扫描 %s 次%s"
                "（ok-ap 没进日常活跃页，或那一帧 OCR 没命中）",
                self.scans, suffix,
            )
            return
        detail = f"{best.current}/{best.total}（扫描 {self.scans} 次、命中 {self.hits} 次）{suffix}"
        if best.current >= best.total:
            self.logger.info("[AP活跃度] 本次日常活跃度已满 %s", detail)
        else:
            self.logger.warning(
                "[AP活跃度] 本次日常活跃度未满 %s —— 差 %s 点，"
                "ok-ap 仍会（并且已经）按成功记；日报会带上这一行",
                detail, best.total - best.current,
            )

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
            except Exception as exc:  # noqa: BLE001 - 探针绝不允许把任务搞挂
                self.logger.debug("[AP活跃度] 轮次异常（已忽略）: %s", exc)
            self._sleep(self.interval)

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        try:
            import psutil

            return bool(psutil.pid_exists(pid))
        except Exception:
            return True

    def tick(self) -> str:
        """扫一轮：'no-window' / 'ocr-error' / 'miss' / 'read'。单测直接调它。"""
        hwnd = self._find_hwnd(self.process_name)
        if not hwnd:
            return "no-window"
        rect = self._rect_of(hwnd)
        if not rect:
            return "no-window"
        region = region_from_rect(rect, self.region_rel)
        try:
            items = self._ocr(self.logger, hwnd, region) or []
        except Exception as exc:  # noqa: BLE001 - OCR 抖动不许打断任务
            self.logger.debug("[AP活跃度] OCR 失败（本轮跳过）: %s", exc)
            return "ocr-error"
        self.scans += 1
        reading = parse_activity(items, window_height=int(rect[3]))
        if reading is None:
            return "miss"
        self.hits += 1
        self._accept(reading)
        return "read"

    def _accept(self, reading: ActivityReading) -> None:
        """采纳一次读数：首次记 INFO，创新高再记一次并落盘（当天只涨不跌）。"""
        if self.first is None:
            self.first = reading
            self.logger.info(
                "[AP活跃度] 读到日常活跃度 %s/%s（原文：%s）",
                reading.current, reading.total, reading.raw[:80],
            )
        best = self.best
        if best is not None and reading.current <= best.current:
            return
        self.best = reading
        if best is not None:
            self.logger.info(
                "[AP活跃度] 日常活跃度更新 %s/%s（原文：%s）",
                reading.current, reading.total, reading.raw[:80],
            )
        try:
            self._write_record(
                reading.current,
                reading.total,
                raw=reading.raw[:200],
                source="screen_ocr",
            )
        except Exception as exc:  # noqa: BLE001 - 落盘失败只丢日报一行
            self.logger.debug("[AP活跃度] 落盘失败（忽略）: %s", exc)
