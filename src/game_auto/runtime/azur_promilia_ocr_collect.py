"""蓝色星原：旅谣 抽卡历史页的截图采集（场景识别 → 版面解析 → 翻页 → 入库）。

与抓包链路的关系
----------------
两条数据源并行，产出的 ``GachaRecord`` 完全同构，落库口径一致：

    抓包（azur_promilia_capture）→ 需要管理员 + 解不了密（AES-GCM）
    OCR （本模块）               → 普通权限，读屏即得，慢但确定

本模块负责「操作游戏」这一侧：找窗口、认页面、点卡池标签、滚动翻页、收尾巴。
版面解析在 :mod:`game_auto.gacha.azur_promilia_ocr`（纯逻辑、可离线测试）；
映射与入库在 :mod:`game_auto.gacha.azur_promilia_sync`。

为什么必须先「认页面」再动手
----------------------------
抽卡记录页与主世界/背包/商城共用大量文字（「角色」「灵子」「获得」到处都有）。
不认页面直接滚轮 + OCR，会把主世界 HUD 里的角色名当成抽卡记录写进库——
这是**静默污染数据**，比采不到严重得多。所以本模块的分层是：

1. :func:`detect_history_page`：**双证据**判定（标题类文案命中 + 至少 N 条
   已知产物名），两条都满足才算在记录页，否则返回 False 让上层报错退出。
2. 采集循环只在 ``detect_history_page`` 为真的帧上解析记录。
3. 翻页用「产物名集合签名」判断内容是否真的换了——滚动条动但列表没动
   （滚轮被吞、已经在底部）时靠签名不变识别，避免空转。

做不到的事（明确写死，不假装）
------------------------------
- **uid 读不到**：OCR 拿不到 ``player_id``。调用方必须给 uid，否则
  :func:`collect_and_import` 直接返回失败原因，绝不编一个。
- **卡池号推断不可靠**：记录页一次显示一个池，页面上只有池名没有池号。
  本模块按「池名 → 映射表池号」反查（:func:`resolve_pool_by_label`），
  反查不到就放弃该池并记 WARNING——用错池号会让垫数统计跨池串味。
- **星级不认颜色**：一律从映射表按名字反查（见 OCR 模块说明）。

停止与超时
----------
每个等待点都接受 ``stop_check``（用户点「停止」/批次被叫停），
单步轮询粒度 ≤ 0.3s，不用长 sleep 卡住调用方。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..gacha.azur_promilia_kcp import GachaRecord
from ..gacha.azur_promilia_ocr import (
    HistoryRow,
    dedupe_rows,
    parse_history_frame,
    summarize_frame,
)
from ..gacha.azur_promilia_sync import load_mapping

LOGGER = logging.getLogger("GameAutomation")
LOG_TAG = "[蓝色星原OCR]"

GAME_PROCESS = "azurpromilia.exe"

# ── 场景识别 ────────────────────────────────────────────────────────────
# 记录页标题类文案（任一命中即算「像记录页」）。取多写法的原因：国服/繁中/
# 版本改文案都可能变，单条文案当唯一条件太脆。
HISTORY_TITLE_TEXTS = (
    "观测历史",
    "抽卡记录",
    "唤取记录",
    "记录详情",
    "观测记录",
)
# 双证据里的第二条：至少认出这么多条已知产物名，才认为屏幕真的是记录列表。
# 取 2 而不是 1——单条命中可能来自 HUD/聊天/公告（角色名会出现在任何地方）。
HISTORY_MIN_ITEMS = 2
# 标题文案与产物名的 OCR 置信度下限。低于这个值的命中只是噪声。
SCENE_MIN_CONFIDENCE = 0.55

# ── 翻页 ────────────────────────────────────────────────────────────────
# 滚动落点（窗口相对比例）：记录列表中部。避开右侧滚动条与底部按钮区。
SCROLL_ANCHOR_FRAC = (0.50, 0.55)
# 单格滚轮之间的间隔。与 monthly_exchange.SCROLL_TICK_PAUSE_SEC 同源：
# Unity 列表逐帧吃 wheel 事件，一次性 scroll(-5) 会被吞掉。
SCROLL_TICK_PAUSE_SEC = 0.08
SCROLL_SETTLE_SEC = 0.55
# 一屏滚多少格。**负数 = 向下 = 翻到更早的记录**（pyautogui 正数向上）。
# 记录页是「新的在上」，要收集历史必须往下滚；方向反了会在最新一屏原地打转，
# 表现为「连续无变化 → 判定到底 → 只采到一屏」。
SCROLL_TICKS_PER_PAGE = -8
# 连续这么多屏签名都没变化 → 到底了（或滚轮无效），停止翻页。
SCROLL_STATIC_STREAK_LIMIT = 2
# 翻页上限，防滚轮失效时无限滚（几百条记录约 20~40 屏）。
SCROLL_MAX_PAGES = 60

# 翻页后等待新内容渲染的轮询节奏
PAGE_POLL_INTERVAL_SEC = 0.3
PAGE_RENDER_TIMEOUT_SEC = 3.0

# 卡池标签行的判定阈值（不依赖帧高/绝对坐标）：
# 同一行内 y 差超过这个像素数就算「换行」；高亮选中态与次高者的 OCR
# 置信度差小于这个值就认为「分不出选中态」，宁可本屏不认池。
POOL_TAB_ROW_TOLERANCE_PX = 14
POOL_TAB_CONF_GAP = 0.08


def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    try:
        return bool(stop_check and stop_check())
    except Exception:
        return False


def _sleep(seconds: float, stop_check: Optional[Callable[[], bool]]) -> bool:
    """可中断睡眠：返回 True 表示「被叫停了」。"""
    deadline = time.monotonic() + max(0.0, float(seconds))
    while True:
        if _stopped(stop_check):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.1, remaining))


# ---------------------------------------------------------------------------
# 卡池标签 ↔ 池号
# ---------------------------------------------------------------------------


def pool_label_map() -> Dict[str, str]:
    """池显示名 → 池号（来自映射表 ``pools``）。"""
    result: Dict[str, str] = {}
    try:
        pools = load_mapping().get("pools") or {}
    except Exception as exc:  # noqa: BLE001 - 映射表坏了由调用方报错
        LOGGER.warning("%s 映射表加载失败，卡池标签表为空: %s", LOG_TAG, exc)
        return result
    for pool_id, entry in pools.items():
        if isinstance(entry, dict) and entry.get("name"):
            result[str(entry["name"])] = str(pool_id)
    return result


def resolve_pool_by_label(label: str, labels: Optional[Dict[str, str]] = None) -> str:
    """池显示名 → 池号；查不到返回空串。

    **不做模糊匹配**：池名相邻（「恒常观测」/「恒序观测」只差一字），
    认错会把角色池的记录写进灵子池，垫数直接串味。查不到就返回空串，
    由调用方跳过该池并留 WARNING。
    """
    mapping = labels if labels is not None else pool_label_map()
    return str(mapping.get(str(label or "").strip()) or "")


def resolve_pool_category(pool_id: str) -> str:
    """池号 → 大类 id（映射表 ``pools[*].category``），查不到返回空串。"""
    key = str(pool_id or "")
    if not key:
        return ""
    try:
        pools = load_mapping().get("pools") or {}
    except Exception:  # noqa: BLE001 - 展示层降级，不打断采集
        return ""
    entry = pools.get(key)
    if isinstance(entry, dict):
        return str(entry.get("category") or "")
    return ""


# ---------------------------------------------------------------------------
# 场景识别
# ---------------------------------------------------------------------------


@dataclass
class PageDetection:
    """一次场景识别的结果。

    ``is_history`` 为真时必须同时有标题证据与足够的产物名证据——
    只满足一条就返回 False，宁可让上层重试也不误判。
    """

    is_history: bool = False
    title_hit: str = ""
    item_count: int = 0
    rows: List[HistoryRow] = field(default_factory=list)
    pool_label: str = ""
    reason: str = ""


def _normalize(text: str) -> str:
    from ..runtime.ocr_click_tester import _normalize_text

    return _normalize_text(str(text or ""))


def detect_history_page(
    results: Sequence[Dict],
    *,
    frame_height: Optional[int] = None,
    now=None,
    name_index: Optional[Dict] = None,
    labels: Optional[Dict[str, str]] = None,
) -> PageDetection:
    """判断一帧 OCR 结果是否抽卡记录页，并顺手解析出该帧记录。

    判定条件（**必须同时满足**）：
    1. 命中 ``HISTORY_TITLE_TEXTS`` 任一条（置信度 ≥ ``SCENE_MIN_CONFIDENCE``）；
    2. 解析出 ≥ ``HISTORY_MIN_ITEMS`` 条已知产物名。

    只有产物名没有标题 → 可能在主世界/图鉴；只有标题没有产物名 →
    可能页面还在加载。两种都给 False + 可读 ``reason``。
    """
    detection = PageDetection()
    if not results:
        detection.reason = "OCR 无结果（窗口不可用或页面空白）"
        return detection

    for item in results:
        if not isinstance(item, dict):
            continue
        try:
            confidence = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < SCENE_MIN_CONFIDENCE:
            continue
        text = _normalize(str(item.get("text") or ""))
        if not text:
            continue
        for title in HISTORY_TITLE_TEXTS:
            if _normalize(title) in text:
                detection.title_hit = title
                break
        if detection.title_hit:
            break

    rows = parse_history_frame(
        results, frame_height=frame_height, now=now, name_index=name_index
    )
    detection.rows = rows
    detection.item_count = len(rows)

    if not detection.title_hit:
        detection.reason = f"未命中记录页标题（{HISTORY_TITLE_TEXTS[0]} 等）"
        return detection
    if len(rows) < HISTORY_MIN_ITEMS:
        detection.reason = (
            f"命中标题「{detection.title_hit}」但只认出 {len(rows)} 条产物"
            f"（需要 ≥{HISTORY_MIN_ITEMS}），页面可能仍在加载"
        )
        return detection

    detection.is_history = True
    detection.reason = "ok"
    detection.pool_label = _guess_pool_label(results, labels or pool_label_map())
    return detection


def _guess_pool_label(results: Sequence[Dict], labels: Dict[str, str]) -> str:
    """在当前帧里找「当前选中」的卡池名，用于确定池号。

    记录页顶部通常**同时列出所有卡池标签**（选中的高亮、其余灰暗），
    所以不能「谁出现就取谁」——用错池号会让垫数跨池串味。判定用两条
    结构性事实，不依赖帧高/绝对坐标（窗口尺寸随意变）：

    1. **标签排成一行**：同一水平带内（y 差 ≤ ``POOL_TAB_ROW_TOLERANCE``）
       出现 ≥2 个池名，才认为找到了标签行；正文里偶然出现的同名单个不算。
    2. **选中态是最高亮**：标签行里置信度最高的那个是当前池，且必须比
       次高者高出 ``POOL_TAB_CONF_GAP``——高亮白字与灰暗未选中项的 OCR
       置信度差通常很明显，差得太少说明没抓到高亮差异。

    任一条件不满足返回空串，由上层跳过该屏而不是猜。
    """
    names = {_normalize(name): name for name in labels}
    if not names:
        return ""

    hits: List[Tuple[float, int, str]] = []   # (confidence, y, name)
    for item in results or []:
        if not isinstance(item, dict):
            continue
        text = _normalize(str(item.get("text") or ""))
        name = names.get(text)
        if not name:
            continue
        center = item.get("center")
        y = 0
        if isinstance(center, (list, tuple)) and len(center) >= 2:
            try:
                y = int(float(center[1]))
            except (TypeError, ValueError):
                y = 0
        try:
            confidence = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        hits.append((confidence, y, name))

    if not hits:
        return ""
    if len(hits) == 1:
        # 只有一个池名出现（例如页面只开放一个池）：没有「选中态」歧义，
        # 直接采用。此时不会被别的池名干扰。
        return hits[0][2]

    # 找「最像标签行」的一组：按 y 聚类，取成员数最多的一组
    hits.sort(key=lambda entry: entry[1])
    best_group: List[Tuple[float, int, str]] = []
    current: List[Tuple[float, int, str]] = []
    for entry in hits:
        if not current or entry[1] - current[-1][1] <= POOL_TAB_ROW_TOLERANCE_PX:
            current.append(entry)
        else:
            if len(current) > len(best_group):
                best_group = list(current)
            current = [entry]
    if len(current) > len(best_group):
        best_group = list(current)

    if len(best_group) < 2:
        # 池名散落在不同高度：不像标签行，可能是正文/标题里的词
        LOGGER.debug("%s 池名不在同一行（%s），本屏池号置空", LOG_TAG, [h[2] for h in hits])
        return ""

    best_group.sort(reverse=True)
    top_conf, _y, top_name = best_group[0]
    second_conf = best_group[1][0]
    if top_conf - second_conf < POOL_TAB_CONF_GAP:
        LOGGER.debug(
            "%s 卡池标签无法区分选中态（%s %.2f vs %.2f），本屏池号置空",
            LOG_TAG, top_name, top_conf, second_conf,
        )
        return ""
    return top_name


# ---------------------------------------------------------------------------
# 采集会话
# ---------------------------------------------------------------------------


@dataclass
class OcrCollectResult:
    """一次 OCR 采集的结果（供上层入库）。"""

    records: List[GachaRecord] = field(default_factory=list)
    pages: int = 0
    frames: int = 0
    pools: Dict[str, int] = field(default_factory=dict)
    error: str = ""
    stopped: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.records) and not self.error


class OcrHistoryCollector:
    """抽卡记录页的截图采集器。

    典型用法::

        collector = OcrHistoryCollector(hwnd)
        collector.prepare()                 # 认页面，不是记录页就抛/返回失败
        collector.scroll_all_pages()        # 翻到底，边翻边解析
        result = collector.result()

    分工：本类只做「找窗口 → 截图 OCR → 滚动」，所有解析走纯函数
    （``detect_history_page`` / ``parse_history_frame``），便于离线测。
    """

    def __init__(
        self,
        hwnd: int,
        *,
        stop_check: Optional[Callable[[], bool]] = None,
        ocr_scan: Optional[Callable] = None,
        scroll_fn: Optional[Callable] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.hwnd = int(hwnd)
        self.stop_check = stop_check
        self.logger = logger or LOGGER
        # 三个可注入点：截图/OCR、滚动、窗口矩形。测试全部打桩，
        # 真机走 ocr_click_tester + pyautogui。
        self._ocr_scan = ocr_scan or self._default_ocr_scan
        self._scroll = scroll_fn or self._default_scroll
        self._name_index: Optional[Dict] = None
        self._labels: Optional[Dict[str, str]] = None
        self._rows: List[HistoryRow] = []
        self._frames = 0
        self._pages = 0
        self._pool_counts: Dict[str, int] = {}
        self._error = ""
        self._stopped = False
        self._last_signature: Optional[frozenset] = None

    # ── 默认实现（真机路径）────────────────────────────────────────

    def _default_ocr_scan(self) -> Tuple[List[Dict], int]:
        """整窗 OCR，返回 (结果, 帧高)。窗口不可用时返回 ([], 0)。"""
        from ..runtime.ocr_click_tester import _ocr_scan

        results, screenshot, _region = _ocr_scan(logger=self.logger, hwnd=self.hwnd)
        height = 0
        try:
            if screenshot is not None:
                height = int(screenshot.size[1])
        except Exception:  # noqa: BLE001 - 尺寸取不到就退回从框反推
            height = 0
        return list(results or []), height

    def _default_scroll(self, ticks: int) -> bool:
        """在记录列表上滚 ``ticks`` 格（正数向下）。

        逐格发送 + 间隔，理由见 monthly_exchange.SCROLL_TICK_PAUSE_SEC 注释：
        Unity 列表逐帧吃 wheel 事件，一次性发 delta 会被吞掉。
        """
        try:
            import pyautogui

            from ..runtime.foreground_flow_runner import _focus_window, _window_rect
        except Exception as exc:  # noqa: BLE001 - 导入失败按「滚不动」处理
            self.logger.debug("%s 滚动依赖不可用: %s", LOG_TAG, exc)
            return False
        rect = _window_rect(self.hwnd)
        if not rect:
            return False
        left, top, width, height = rect
        fx, fy = SCROLL_ANCHOR_FRAC
        point = (int(left + width * fx), int(top + height * fy))
        try:
            _focus_window(self.hwnd)
            pyautogui.moveTo(point[0], point[1])
            direction = -1 if int(ticks) < 0 else 1
            for _ in range(abs(int(ticks))):
                if _stopped(self.stop_check):
                    return False
                pyautogui.scroll(direction)
                if _sleep(SCROLL_TICK_PAUSE_SEC, self.stop_check):
                    return False
        except Exception as exc:  # noqa: BLE001 - 滚不动由签名判据兜底
            self.logger.debug("%s 滚动失败: %s", LOG_TAG, exc)
            return False
        return not _sleep(SCROLL_SETTLE_SEC, self.stop_check)

    # ── 准备 ───────────────────────────────────────────────────────

    def _ensure_indexes(self) -> None:
        if self._name_index is None:
            from ..gacha.azur_promilia_ocr import _build_name_index

            self._name_index = _build_name_index()
        if self._labels is None:
            self._labels = pool_label_map()

    def prepare(self) -> PageDetection:
        """认一次页面。不是记录页时返回的 ``detection.is_history`` 为 False。"""
        self._ensure_indexes()
        results, height = self._ocr_scan()
        self._frames += 1
        detection = detect_history_page(
            results,
            frame_height=height or None,
            name_index=self._name_index,
            labels=self._labels,
        )
        if detection.is_history:
            self._absorb(detection.rows, detection.pool_label)
            self._last_signature = _signature_of(results)
        else:
            self.logger.warning("%s 未识别为抽卡记录页：%s", LOG_TAG, detection.reason)
        return detection

    # ── 采集 ───────────────────────────────────────────────────────

    def _absorb(self, rows: Sequence[HistoryRow], pool_label: str) -> None:
        """收下这一帧的记录，并按池名累计（同一帧只属于一个池）。

        **池归属在收录时就绑定**，不等到最后再按行反推：一行记录本身没有
        池标记，翻页跨池时事后无法判断它属于哪个池。这里给每条行补上
        ``pool_label`` 再存档，多池采集才不会被串到一个池里。
        """
        if not rows:
            return
        label = pool_label or ""
        # 用 dict 复制补池名：HistoryRow 是 frozen，不能原地改
        for row in rows:
            self._rows.append(_row_with_pool(row, label) if label else row)
        info = summarize_frame(rows)
        self.logger.info(
            "%s 收录一屏：%d 条（星级 %s，缺时间 %d）池=%s",
            LOG_TAG, info["rows"], info["stars"], info["missing_time"], label or "?",
        )

    def collect_page(self) -> bool:
        """在当前屏解析一次；返回 False 表示这屏不该继续（不在记录页 / 被叫停）。"""
        if _stopped(self.stop_check):
            self._stopped = True
            return False
        self._ensure_indexes()
        results, height = self._ocr_scan()
        self._frames += 1
        detection = detect_history_page(
            results,
            frame_height=height or None,
            name_index=self._name_index,
            labels=self._labels,
        )
        if not detection.is_history:
            self.logger.warning("%s 中断采集：%s", LOG_TAG, detection.reason)
            if not self._error:
                self._error = detection.reason
            return False
        self._absorb(detection.rows, detection.pool_label)
        return True

    def scroll_once(self) -> bool:
        """滚一屏并等渲染；返回「内容是否真的换了」。

        渲染等待用轮询而不是固定 sleep：多数屏 0.3~0.6s 就重绘完成，
        固定等满 ``PAGE_RENDER_TIMEOUT_SEC`` 会把 40 屏的采集拖成两分钟。
        """
        if _stopped(self.stop_check):
            self._stopped = True
            return False
        if not self._scroll(SCROLL_TICKS_PER_PAGE):
            self.logger.warning("%s 滚动未执行（窗口不可用或被叫停）", LOG_TAG)
            return False
        self._pages += 1

        deadline = time.monotonic() + PAGE_RENDER_TIMEOUT_SEC
        while True:
            if _stopped(self.stop_check):
                self._stopped = True
                return False
            results, _height = self._ocr_scan()
            self._frames += 1
            signature = _signature_of(results)
            if self._last_signature is None or signature != self._last_signature:
                self._last_signature = signature
                return True
            if time.monotonic() >= deadline:
                return False
            if _sleep(PAGE_POLL_INTERVAL_SEC, self.stop_check):
                self._stopped = True
                return False

    def scroll_all_pages(self, max_pages: int = SCROLL_MAX_PAGES) -> None:
        """从当前屏往下翻到底，每屏都解析并收录。

        终止条件（任一）：连续 ``SCROLL_STATIC_STREAK_LIMIT`` 次内容没变 /
        翻到 ``max_pages`` / 被叫停 / 某一屏不再像记录页。
        """
        if not self.collect_page():
            return
        static_streak = 0
        for _ in range(max(1, int(max_pages))):
            if _stopped(self.stop_check):
                self._stopped = True
                break
            if not self.scroll_once():
                static_streak += 1
                if static_streak >= SCROLL_STATIC_STREAK_LIMIT:
                    self.logger.info("%s 连续 %d 屏无变化，判定已到底", LOG_TAG, static_streak)
                    break
                continue
            static_streak = 0
            if not self.collect_page():
                break

    # ── 结果 ───────────────────────────────────────────────────────

    def rows(self) -> List[HistoryRow]:
        return dedupe_rows(self._rows)

    def result(self) -> OcrCollectResult:
        rows = self.rows()
        # 池计数按「去重后的最终行」统计，不按每屏累加：翻页重叠会让
        # 同一行被计多次，最后结果里会出现「池=6 但实际 3 条」的假数。
        pool_counts: Dict[str, int] = {}
        for row in rows:
            label = str(getattr(row, "pool_label", "") or "")
            if label:
                pool_counts[label] = pool_counts.get(label, 0) + 1
        self._pool_counts = pool_counts

        records: List[GachaRecord] = []
        pool_ids: Dict[str, str] = {}
        for label, count in pool_counts.items():
            pool_id = resolve_pool_by_label(label, self._labels)
            if not pool_id:
                LOGGER.warning(
                    "%s 卡池「%s」在映射表里查不到池号，该池 %d 条记录不入库",
                    LOG_TAG, label, count,
                )
                continue
            pool_ids[label] = pool_id
        # 兜底归池只在「**全部**行都没有池标签，且恰好只解析出一个池」时生效。
        # 这是单池采集的正常路径：首屏认到了池名，后续屏标签区被滚出视野，
        # 但整次采集明确只涉及一个池。
        #
        # **不能放宽成「有标签的池只有一个」**：那会把「首屏认到 A 池 +
        # 后续某屏完全没认到池」的行也塞进 A 池。后者既可能是翻页后标签
        # 消失（应归 A），也可能是切到了别的池但标签没认出来（**不该归 A**），
        # 两种情况无法区分——无法区分就不写，少采一条远好过垫数串池。
        labeled_rows = [row for row in rows if str(getattr(row, "pool_label", "") or "")]
        labeled_pools = set(pool_ids)
        fallback_pool = ""
        if len(labeled_pools) == 1 and (
            not labeled_rows or len(labeled_rows) == len(rows)
        ):
            # 两类安全情形：① 整次采集一条标签都没认到（单池兜底）；
            # ② 所有行都带标签且只涉及一个池（无「无标签行」需要兜底）。
            fallback_pool = next(iter(labeled_pools))

        dropped = 0
        for row in rows:
            label = _label_for_row(row, self._pool_counts, self._labels)
            pool_id = pool_ids.get(label) or (fallback_pool if not label else "")
            if not pool_id:
                dropped += 1
                continue
            records.append(GachaRecord(
                pool_id=pool_id,
                item_type=row.item_type,
                item_id=row.item_id,
                gacha_time_raw=int(row.gacha_time_raw or 0),
                record_id="",
                item_num=1,
                category=resolve_pool_category(pool_id),
                player_id="",
                raw={
                    "source": "ocr",
                    "name": row.name,
                    "stars": row.stars,
                    "time_text": row.time_text,
                },
            ))
        if dropped:
            LOGGER.warning(
                "%s %d 条记录无法确定所属卡池（池标签缺失或该池未登记），已跳过",
                LOG_TAG, dropped,
            )
        # pools 反映**实际入库**的条数，与 records 对齐；调用方按它展示进度。
        stored: Dict[str, int] = {}
        for record in records:
            stored[record.pool_id] = stored.get(record.pool_id, 0) + 1
        return OcrCollectResult(
            records=records,
            pages=self._pages,
            frames=self._frames,
            pools={label: stored.get(pool_id, 0)
                   for label, pool_id in pool_ids.items()},
            error=self._error,
            stopped=self._stopped,
        )


def _signature_of(results: Sequence[Dict]) -> frozenset:
    """一屏的内容签名：只收文本、不带坐标。

    带坐标会被卡片光效/动画导致的 1~2px 抖动骗成「内容变了」
    （monthly_exchange._list_text_signature 踩过同一个坑）。
    """
    return frozenset(
        str(item.get("text") or "").strip()
        for item in results or []
        if isinstance(item, dict) and str(item.get("text") or "").strip()
    )


def _row_with_pool(row: HistoryRow, pool_label: str) -> HistoryRow:
    """给解析行补上采集时的池名（不改变其它字段）。"""
    return HistoryRow(
        name=row.name,
        item_type=row.item_type,
        item_id=row.item_id,
        stars=row.stars,
        time_text=row.time_text,
        gacha_time_raw=row.gacha_time_raw,
        y=row.y,
        pool_label=pool_label,
    )


def _label_for_row(
    row: HistoryRow,
    pool_counts: Dict[str, int],
    labels: Optional[Dict[str, str]],
) -> str:
    """一条记录属于哪个池：**只认收录时绑定的池名**，不做任何推测。

    推测（「反正只有一个池，就都算它」）在这里是危险的：跨屏采集时
    某屏的池标签可能没认出来，那一屏的行也可能属于**另一个池**。
    无法区分时返回空串，由 ``result()`` 按保守规则处理并告警。
    """
    return str(getattr(row, "pool_label", "") or "")


def collect_and_import(
    hwnd: int,
    *,
    uid: str,
    db,
    stop_check: Optional[Callable[[], bool]] = None,
    max_pages: int = SCROLL_MAX_PAGES,
    ocr_scan: Optional[Callable] = None,
    scroll_fn: Optional[Callable] = None,
) -> Dict[str, object]:
    """一条龙：采 → 转行 → 入库。返回可展示的结果字典。

    这是给 UI/批处理用的便捷入口；需要更细的控制（先 prepare 再决定）
    时直接用 :class:`OcrHistoryCollector`。

    ``uid`` 必填：OCR 读不到 ``player_id``，没有 uid 就无法确定入库账号。
    缺 uid 时**不写库**，返回 ``ok=False`` 与可读原因。
    """
    from ..gacha.azur_promilia_job import import_capture_result

    uid = str(uid or "").strip()
    if not uid:
        return {
            "ok": False,
            "error": "缺少 uid：OCR 读不到玩家 ID，请先在账号配置里填写",
        }

    collector = OcrHistoryCollector(
        hwnd, stop_check=stop_check, ocr_scan=ocr_scan, scroll_fn=scroll_fn
    )
    detection = collector.prepare()
    if not detection.is_history:
        return {"ok": False, "error": f"不在抽卡记录页：{detection.reason}"}

    collector.scroll_all_pages(max_pages=max_pages)
    result = collector.result()
    if not result.records:
        return {
            "ok": False,
            "error": result.error or "没有解析到抽卡记录",
            "pages": result.pages,
            "frames": result.frames,
        }

    payload = {
        # OCR 记录没有服务端 record_id（合成 ID 在 build_rows 里生成），
        # 所以只能走 ``records`` 分支：``rows_preview`` 会丢弃缺 record_id 的行。
        "records": [
            {
                "pool_id": record.pool_id,
                "item_type": record.item_type,
                "item_id": record.item_id,
                "gacha_time_raw": record.gacha_time_raw,
                "record_id": "",
                "item_num": record.item_num,
                "category": record.category,
                "player_id": "",
                "raw": dict(record.raw or {}),
            }
            for record in result.records
        ],
        "uid": uid,
        "source": "ocr_screen",
    }
    outcome = import_capture_result(db, payload, uid, source="ocr_screen")
    imported = bool(getattr(outcome, "imported", False))
    message = str(getattr(outcome, "message", "") or "")
    return {
        "ok": imported,
        # ``message`` 成功时也是「入库完成：共 N 条」，不能塞进 error——
        # UI 会据此把成功显示成红色失败提示。
        "message": message,
        "error": "" if imported else message,
        "uid": uid,
        "pages": result.pages,
        "frames": result.frames,
        "pools": result.pools,
        "total": int(getattr(outcome, "total", 0) or 0),
        "inserted": int(getattr(outcome, "inserted", 0) or 0),
        "updated": int(getattr(outcome, "updated", 0) or 0),
        "summary": getattr(outcome, "summary", {}) or {},
    }
