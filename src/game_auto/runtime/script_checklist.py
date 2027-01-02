# -*- coding: utf-8 -*-
"""脚本任务清单同步（`script_checklist_sync` 动作）。

适用：XM/CJ 这类第三方脚本带「勾选任务列表」的流程（Unity 标签下的
限时活动清单等）。游戏/脚本每次更新会在清单里追加新条目，新条目默认
未勾选，不勾就不会被执行——本动作把「新出现的条目」自动勾上。

口径（2026-11-07 凌晨实机交互验证后拍板）：
- **只勾「本轮第一次见到的行」**：已见过的行绝不反向取消——用户手工取消
  的勾选必须保留。状态落 `data/cache/script_checklist_seen.json`。
- **首次运行（状态文件无本清单的键）= 引导轮**：只记录不点击。历史行
  全部处于已勾选状态，但万一有用户刻意未勾的行，引导轮直接点会把它们
  全部反勾——宁可多跑一轮引导。
- 行「是否已勾」与点击坐标改为**像素级定位复选框**（2026-12-03 起）：
  在行文本左侧搜索带内找方块——已勾=蓝色实心簇（约 12~16px 见方），
  未勾=深灰描边空心方框；点击就点检测到的方块中心。旧口径「文本左缘减
  3% 窗宽」在 XM 2.6.8 失效：窗口矩形宽 1409 而可见 UI 只占左侧 ~925，
  偏移算出 42px 打到行首左侧空白，已勾选行被取色误读成未勾选、点击又落空
  （12-03 07:41 假失败实锤：限时活动行本来就是蓝色已勾）。且 OCR 有时把
  复选框并入词框、有时不并，文本左缘相对方块的位置本身就不固定，只有
  像素检测可靠。定位不到复选框时整步失败，绝不盲点行体（文字区点击只会
  选中行，不会改变勾选）。点击后复核允许 ≤3 次截屏重试，吸收重绘延迟。
- 登录失败自动重试（2026-12-31 XM #1126；2027-01-02 #1144 补连接失败）：
  XM 点「登录」后还要连游戏服务器，抖动会在脚本右下日志面板打
  「游戏服务器登录失败！」或「[Flash]服务器连接失败」并停在登录页——任务清单
  为空，限时活动行自然找不到，旧逻辑四轮滚空表后整步失败。
  现在清单同步开始前（以及某轮滚完整表仍无行时）先 OCR 找失败标记，命中就再点
  OCR 定位到的「登录」按钮，等 `login_retry_wait_sec` 秒后复查；最多点
  `login_retry_attempts` 次（未配该键 = 关闭，CJ 等其它清单同步流程零变化）。
  见 `_recover_login_failure`；XM 流程已配 5 次。
- 滚动：鼠标必须先移到列表上（pyautogui.scroll 在当前鼠标位置生效，
  停在标签栏上等于白滚）；Qt 列表**不响应内容拖动**（会变成选中行）。
  pyautogui.scroll 的 dwData 走 WM_MOUSEWHEEL 有符号 16 位，单次不要超过 ±250；
  11-07 交互记录整表约 20+ 格高。
- 到底判定（2026-12-02 起）：列表区文本签名连续两轮滚动后不变 → 已到底
  （全窗文本含每秒变化的日志面板，不能直接做「滚不动了」的判定）。
- 切标签复核用「滚动整份清单找行」（2026-12-02 纠正 11-29 #542 的误诊）：
  Unity 页签的任务行分两段——日常行在上、`row_prefix` 行在列表底部，初始
  视口看不到（11-07 交互记录：滚到底约 20+ 格；12-02 失败帧的列表内容与
  11-07 手动点 Unity 后完全一致，说明点击其实生效了）。旧复核要求点击后
  立即看到任务行 → 永远判「未切换」。现在：点标签 → 滚回列表顶部 → 逐格
  向下滚动扫描，滚动中发现任务行才算切换成功；整份清单滚到底仍无任务行才
  重试点击，重试耗尽判失败。
"""
import contextlib
import json
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pyautogui
import win32api
import win32gui

from ..settings.paths import CACHE_DIR
from ..services.file_ownership import ensure_owner_full_control
from .ocr_click_tester import _ocr_scan, grab_screen
from .ocr_text import normalize_ocr_text as _norm_text


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .flow_primitives import sleep_interruptible

    return sleep_interruptible(seconds, stop_check)

LOGGER = logging.getLogger("GameAutomation")

STATE_FILE = CACHE_DIR / "script_checklist_seen.json"


def _state_key(flow_key: str, row_prefix: str) -> str:
    return f"{flow_key}:{row_prefix}"


def _load_seen(key: str) -> Optional[List[str]]:
    """读已见行清单；键不存在返回 None（= 引导轮），读失败也按引导轮处理。"""
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception as exc:  # noqa: BLE001 - 状态损坏按引导轮兜底，不阻断流程
        LOGGER.warning("[清单同步] 状态文件读取失败，按引导轮处理: %s", exc)
        return None
    rows = state.get(key)
    return [str(x) for x in rows] if isinstance(rows, list) else None


def _save_seen(key: str, rows: List[str]) -> None:
    try:
        state: Dict[str, Any] = {}
        if STATE_FILE.exists():
            try:
                state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - 损坏就重建
                state = {}
        state[key] = rows
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        ensure_owner_full_control(STATE_FILE)
    except Exception as exc:  # noqa: BLE001 - 状态写失败只影响下轮去重，不阻断
        LOGGER.warning("[清单同步] 状态文件写入失败: %s", exc)


# ── 复选框像素定位 ──
# 行文本左侧的搜索带：左侧多给（历史口径方块在文本左缘外 ~26px），右侧少量
# 覆盖 OCR 把复选框并入词框的情况（12-03 帧：文本左缘≈方块左缘）。
_CHECKBOX_SEARCH_BACK = 60
_CHECKBOX_SEARCH_FWD = 22
# 点击后复核重试：XM 列表重绘偶尔慢于 0.4s，多给几次机会但仍必须看到蓝框。
_VERIFY_ATTEMPTS = 3
_VERIFY_INTERVAL_SEC = 0.35


def _contiguous_groups(indices, gap: int = 2) -> List[Tuple[int, int]]:
    """把有序列号切成连续段（允许 gap 个空列），返回 [(start, end), ...]。"""
    groups: List[Tuple[int, int]] = []
    if len(indices) == 0:
        return groups
    start = prev = int(indices[0])
    for value in indices[1:]:
        cur = int(value)
        if cur - prev > gap:
            groups.append((start, prev))
            start = cur
        prev = cur
    groups.append((start, prev))
    return groups


def _locate_checkbox(  # noqa: C901
    screenshot, box
) -> Optional[Tuple[int, int, bool]]:
    """在行文本附近像素级定位复选框，返回截图局部坐标 (x, y, checked)。

    已勾选 = 蓝色实心方块（列/行分组找 8~30px 见方、填充率 ≥0.55、贴行中心
    的连续蓝色簇，排除 1~2px 贯穿竖线装饰与立绘蓝碎片）；未勾选 = 深灰
    描边空心方框（顶/底水平描边列对齐、左右竖边各覆盖一半以上高度、内部
    近空）。两种都找不到返回 None——调用方不得盲点行体。
    """
    if screenshot is None or not box or len(box) < 4:
        return None
    width, height = screenshot.size
    try:
        bx0 = int(box[0])
        by0 = int(box[1])
        by1 = int(box[3])
    except (TypeError, ValueError):
        return None
    row_h = max(6, by1 - by0)
    pad = max(4, row_h // 3)
    x_lo = max(0, bx0 - _CHECKBOX_SEARCH_BACK)
    x_hi = min(width, bx0 + _CHECKBOX_SEARCH_FWD)
    y_lo = max(0, by0 - pad)
    y_hi = min(height, by1 + pad)
    if x_hi - x_lo < 10 or y_hi - y_lo < 10:
        return None
    arr = np.asarray(screenshot.convert("RGB").crop((x_lo, y_lo, x_hi, y_hi)))
    arr = arr.astype(int)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    band_h = arr.shape[0]

    # 1) 已勾选：蓝色实心簇。列/行都分组，尺寸约束排除细竖线装饰与邻行残片；
    #    多候选取离行文本中心最近的（行高带可能扫进上下邻行的半截蓝框）。
    blue = (b > 140) & (b - r > 40)
    row_center = (by0 + by1) / 2
    y_slack = max(4.0, row_h * 0.35)  # 复选框与行文本垂直居中
    best_blue = None
    for c0, c1 in _contiguous_groups(np.nonzero(blue.sum(axis=0) >= 4)[0]):
        w = c1 - c0 + 1
        if not 8 <= w <= 30:
            continue
        rows_hit = np.nonzero(blue[:, c0:c1 + 1].sum(axis=1) >= 3)[0]
        if len(rows_hit) == 0:
            continue
        for r0, r1 in _contiguous_groups(rows_hit, gap=3):
            h = int(r1 - r0 + 1)
            if not 8 <= h <= 30:
                continue
            # 勾选框是近方形的实心块（白色对勾占 ~20%）；立绘/图标里的
            # 蓝色碎片 fill 通常 <0.5 或长宽比悬殊，用形状约束滤掉
            if not 0.55 <= w / h <= 1.8:
                continue
            area = int(blue[r0:r1 + 1, c0:c1 + 1].sum())
            if area < w * h * 0.55:
                continue
            cx = x_lo + (c0 + c1) // 2
            cy = y_lo + int((r0 + r1) // 2)
            if abs(cy - row_center) > y_slack:
                continue  # 立绘/图标里的蓝色碎片不在行中心线上
            score = abs(cy - row_center) + 0.3 * abs(cx - bx0)
            if best_blue is None or score < best_blue[0]:
                best_blue = (score, cx, cy)
    if best_blue is not None:
        _, cx, cy = best_blue
        return cx, cy, True

    # 2) 未勾选：深灰描边空心方框（描边 ≈ (105~130) 中性灰，内部近白）。
    gray = (np.abs(r - g) <= 30) & (np.abs(g - b) <= 30) & (r >= 80) & (r <= 185)
    # 去掉贯穿整条带的竖线（列表边框/选中高亮线），它们不是方框的边
    gray[:, gray.sum(axis=0) >= int(band_h * 0.75)] = False
    rows_idx = np.nonzero(gray.any(axis=1))[0]
    best_gray = None
    for i, y_top in enumerate(rows_idx):
        top = gray[int(y_top)]
        if top.sum() < 6:
            continue
        for y_bottom in rows_idx[i + 1:]:
            h = int(y_bottom - y_top + 1)
            if h < 9:
                continue
            if h > 26:  # 行距 ~25px，再高就不是单个方框
                break
            both = top & gray[int(y_bottom)]
            xs = np.nonzero(both)[0]
            if len(xs) < 6:
                continue
            # 顶/底描边取最宽的连续段（右侧文字反锯齿列偶尔与描边同行）
            spans = [g for g in _contiguous_groups(xs) if 8 <= g[1] - g[0] + 1 <= 24]
            if not spans:
                continue
            c0, c1 = max(spans, key=lambda g: g[1] - g[0])
            yt, yb = int(y_top), int(y_bottom)
            # 圆角方框的左右竖边常比顶/底描边外扩 1~2px，在 ±2 列内取最强列
            left_lo, left_hi = max(0, c0 - 2), min(gray.shape[1] - 1, c0 + 2)
            right_lo, right_hi = max(0, c1 - 2), min(gray.shape[1] - 1, c1 + 2)
            lc = left_lo + int(gray[yt:yb + 1, left_lo:left_hi + 1].sum(axis=0).argmax())
            rc = right_lo + int(gray[yt:yb + 1, right_lo:right_hi + 1].sum(axis=0).argmax())
            left = gray[yt:yb + 1, lc]
            right = gray[yt:yb + 1, rc]
            if lc >= rc or left.sum() < h * 0.5 or right.sum() < h * 0.5:
                continue
            interior = gray[yt + 2:yb - 1, lc + 2:rc - 1]
            if interior.size and interior.mean() > 0.25:
                continue
            cx = x_lo + (lc + rc) // 2
            cy = y_lo + int((yt + yb) // 2)
            if abs(cy - row_center) > max(6.0, row_h * 0.6):
                continue  # 扫进邻行/其他控件的方框，不是本行的
            edge = int(min(left.sum(), right.sum()) + len(xs))
            score = (edge, -abs(cy - row_center))
            if best_gray is None or score > best_gray[0]:
                best_gray = (score, cx, cy)
    if best_gray is not None:
        _, cx, cy = best_gray
        return cx, cy, False
    return None


def _wait_seconds(seconds: float, stop_check: Optional[Callable[[], bool]]) -> bool:
    """可中断等待（06 分篇：长等待必须可中断）；返回 False 表示用户停止。

    按 0.25s 粒度固定循环次数，不依赖 sleep 真实时长（测试打桩 sleep 也安全）。
    """
    ticks = max(1, int(round(seconds / 0.25)))
    for _ in range(ticks):
        if stop_check and stop_check():
            return False
        if not _sleep(0.25, stop_check):
            return False
    return True


# 点击标签后的整表复核等待（逐次加长）：登录后游戏数据加载期间点击可能被吞
# （2026-11-29 #542 / 2026-11-30 #556 取证）。每次「点击 → 滚动整表扫描」本身
# 要几十秒，仍保留阶梯等待给界面加载留余量。
TAB_CLICK_SETTLE_SECS = (1.5, 6.0, 12.0, 18.0)

# 列表区文本签名取样带（截图局部比例）：取名称列左缘（复选框符号 x≈0.20），
# 右界 0.45 避开右侧 10px 日志面板（x≈0.47 起，内容每秒变化，不能参与底判定）；
# 上界 0.09 避开顶部标签栏，下界 0.88 避开底部状态栏跑马灯。
_LIST_BAND_X = (0.18, 0.45)
_LIST_BAND_Y = (0.09, 0.88)
# 回列表顶部：单次 scroll 的 dwData 有符号 16 位，±250 以内安全；25 次足够
# 从底部滚回顶部（11-07 记录整表约 20+ 格）。
_TOP_RESET_SCROLLS = 25
_TOP_RESET_DELTA = 200
_LIST_SCROLL_SETTLE_SEC = 0.8


def _list_cursor_point(region) -> Tuple[int, int]:
    """列表内的光标落点（屏幕坐标）：名称列一侧，避开右侧日志面板。

    region 是 (left, top, width, height)（grab_screen 约定）。
    """
    left, top, width, height = (int(region[0]), int(region[1]),
                                int(region[2]), int(region[3]))
    return (left + int(width * 0.30), top + int(height * 0.55))


def _list_signature(results: List[Dict], region) -> Tuple[str, ...]:
    """当前视口里列表行的文本签名（供「滚动后内容不变 = 到底」判定）。

    box 是截图局部坐标。日志面板/状态栏/顶部标签每轮都在变，用全窗文本做
    「滚不动了」的判定永远不会“不变”，所以只取列表名称列一带。
    """
    if not region:
        return ()
    width = max(1, int(region[2]))
    height = max(1, int(region[3]))
    x_lo, x_hi = _LIST_BAND_X[0] * width, _LIST_BAND_X[1] * width
    y_lo, y_hi = _LIST_BAND_Y[0] * height, _LIST_BAND_Y[1] * height
    texts = []
    for item in results or []:
        box = item.get("box")
        if not box or len(box) < 4:
            continue
        try:
            x0 = float(box[0])
            y_center = (float(box[1]) + float(box[3])) / 2
        except (TypeError, ValueError):
            continue
        if x_lo <= x0 <= x_hi and y_lo <= y_center <= y_hi:
            texts.append(_norm_text(str(item.get("text", ""))))
    return tuple(sorted(texts))


def _scroll_list_to_top(logger: logging.Logger, hwnd: int,
                        stop_check: Optional[Callable[[], bool]]) -> bool:
    """光标落位到清单上并向上滚满一屏以上，保证从列表顶部开始扫描。

    滚动只作用于鼠标所在控件，必须先移进列表区；拿不到窗口矩形时跳过
    （宁可多扫一遍也不阻断）。返回 False 表示用户停止。
    """
    try:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        region = (left, top, right - left, bottom - top)
        if region[2] < 200 or region[3] < 200:
            return True
    except Exception:  # noqa: BLE001 - 拿不到矩形就跳过复位
        return True
    try:
        win32api.SetCursorPos(_list_cursor_point(region))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[清单同步] 光标落位失败，滚回顶部可能无效: %s", exc)
        return True
    for _ in range(_TOP_RESET_SCROLLS):
        if stop_check and stop_check():
            return False
        pyautogui.scroll(_TOP_RESET_DELTA)
        if not _sleep(0.05, stop_check):
            return False
    return _sleep(_LIST_SCROLL_SETTLE_SEC, stop_check)


def _click_tab(
    logger: logging.Logger,
    hwnd: int,
    tab_name: str,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """OCR 定位标签并点击一次（切换是否成功由 sync_checklist 滚动整表核对）。

    2026-12-02 复核纠正 11-29 的「点击被吞」结论：点击后立即 OCR 行判定不可靠
    ——Unity 页签的任务行在列表底部，初始视口只有日常行（11-07 交互记录已写明
    要滚 20+ 格）。点击本身（pyautogui 物理点击）在 2.6.5/2.6.8 都有效
    （11-29 单次点击后的失败帧列表即 Unity 内容，与 11-07 手动切换后一致）。
    找不到标签 / 用户停止返回 (False, 原因)。
    """
    from .foreground_flow_runner import _pyautogui_click_guarded

    if stop_check and stop_check():
        return False, "用户停止"
    results, _shot, _region = _ocr_scan(logger, hwnd=hwnd)
    target_key = _norm_text(tab_name).lower()
    candidates = [
        r for r in (results or [])
        if target_key in _norm_text(str(r.get("text", ""))).lower()
    ]
    if not candidates:
        logger.error("[清单同步] 未找到标签页 %s（OCR 无匹配）", tab_name)
        return False, f"未找到标签页 {tab_name}"
    target = min(candidates, key=lambda r: r["center"][1])
    _pyautogui_click_guarded(int(target["center"][0]), int(target["center"][1]))
    logger.info("[清单同步] 点击标签 %s @ %s", target["text"], target["center"])
    return True, f"已点击标签 {tab_name}"


# 登录失败标记（`_norm_text` 去空白后做子串匹配）：XM 日志面板原文
# 「[07:39:41]:游戏服务器登录失败！」「[08:09:58]:[Flash]服务器连接失败」
# （含 OCR 把 Flash 误识成 F1ash 的情况）都命中。
DEFAULT_LOGIN_FAIL_TEXTS = ("服务器登录失败", "服务器连接失败")


def _find_login_fail_text(
    results: List[Dict], fail_texts: Tuple[str, ...]
) -> Optional[str]:
    """当帧 OCR 是否出现登录失败标记（命中返回原文，否则 None）。"""
    for item in results or []:
        text = _norm_text(str(item.get("text", "")))
        for marker in fail_texts:
            if marker and marker in text:
                return str(item.get("text", ""))
    return None


def _find_login_button(results: List[Dict], button_text: str) -> Optional[Dict]:
    """OCR 定位「登录」按钮：优先整词相等，其次包含且取最靠上的一处。"""
    key = _norm_text(button_text)
    if not key:
        return None
    exact: List[Dict] = []
    partial: List[Dict] = []
    for item in results or []:
        text = _norm_text(str(item.get("text", "")))
        if not text:
            continue
        # 日志面板的失败行原文也带「登录」二字（「游戏服务器登录失败！」），
        # 绝不能把日志行当真按钮点；只认整词相等或仅多 1~2 字的短标签。
        if "失败" in text:
            continue
        if text == key:
            exact.append(item)
        elif key in text and len(text) <= len(key) + 2:
            partial.append(item)
    pool = exact or partial
    if not pool:
        return None
    try:
        return min(pool, key=lambda r: float(r["center"][1]))
    except (KeyError, IndexError, TypeError, ValueError):
        return pool[0]


def _recover_login_failure(
    logger: logging.Logger,
    hwnd: int,
    step: Dict[str, Any],
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str]:
    """XM 登录失败时再点「登录」重试，返回 (ok, 失败/停止说明)。

    配置（未配 `login_retry_attempts` 或 <=0 = 关闭，不产生任何 OCR 扫描）：
    - `login_retry_attempts`：最多再点几次「登录」；
    - `login_button_text`：登录按钮文字（默认「登录」）；
    - `login_fail_texts`：失败标记列表（默认 `DEFAULT_LOGIN_FAIL_TEXTS`）；
    - `login_retry_wait_sec`：点完登录后等待结果刷新的秒数（默认 20）。

    判定口径：OCR 看到失败标记 → 点 OCR 定位到的登录按钮 → 等待 → 复查；
    失败标记消失即放行交给后续清单扫描（清单是否齐全仍由滚表复核说了算）。
    重试用尽仍见失败标记 → 明确失败「已重试点击登录 N 次仍未登录成功」，
    不再盲点 Unity 标签白滚四轮空表。
    """
    try:
        attempts = max(0, int(step.get("login_retry_attempts", 0) or 0))
    except (TypeError, ValueError):
        attempts = 0
    if attempts <= 0:
        return True, ""
    button_text = str(step.get("login_button_text") or "登录")
    raw_fail = step.get("login_fail_texts")
    if isinstance(raw_fail, (list, tuple)):
        fail_texts = tuple(
            _norm_text(str(x)) for x in raw_fail if str(x).strip()
        )
    elif raw_fail:
        fail_texts = (_norm_text(str(raw_fail)),)
    else:
        fail_texts = tuple(_norm_text(x) for x in DEFAULT_LOGIN_FAIL_TEXTS)
    if not fail_texts:
        fail_texts = tuple(_norm_text(x) for x in DEFAULT_LOGIN_FAIL_TEXTS)
    try:
        wait_sec = max(0.0, float(step.get("login_retry_wait_sec", 20)))
    except (TypeError, ValueError):
        wait_sec = 20.0

    from .foreground_flow_runner import _pyautogui_click_guarded

    for retry in range(attempts + 1):
        if stop_check and stop_check():
            return False, "用户停止"
        results, _shot, _region = _ocr_scan(logger, hwnd=hwnd)
        fail_text = _find_login_fail_text(results, fail_texts)
        if not fail_text:
            return True, ""
        if retry >= attempts:
            return False, (
                f"游戏服务器登录失败（已重试点击「{button_text}」{attempts} 次"
                "仍未登录成功）——未点击开始"
            )
        target = _find_login_button(results, button_text)
        if target is None:
            return False, (
                f"游戏服务器登录失败，但未找到「{button_text}」按钮（OCR 无匹配）"
                "——未点击开始"
            )
        logger.warning(
            "[清单同步] 检测到登录失败「%s」，点击「%s」@ %s 重试（第 %d/%d 次）",
            fail_text, target.get("text", button_text), target.get("center"),
            retry + 1, attempts,
        )
        try:
            _pyautogui_click_guarded(
                int(target["center"][0]), int(target["center"][1])
            )
        except Exception as exc:  # noqa: BLE001 - 点击异常按本次重试失败处理
            logger.warning("[清单同步] 点击「%s」失败: %s", button_text, exc)
            return False, (
                f"游戏服务器登录失败，重试点击「{button_text}」时出错: {exc}"
                "——未点击开始"
            )
        if not _wait_seconds(wait_sec, stop_check):
            return False, "用户停止"
        logger.info(
            "[清单同步] 已点击「%s」并等待 %.0fs，复查登录结果",
            target.get("text", button_text), wait_sec,
        )
    return True, ""


def sync_checklist(  # noqa: C901
    *,
    logger: logging.Logger,
    flow_key: str,
    step: Dict[str, Any],
    hwnd: int,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str]:
    """动作实现：点标签页 → 滚回列表顶部 → 滚动扫描（顺便勾选新行）→ 状态落盘。

    任务行在标签页清单底部（Unity 的日常行在上、限时活动行在下），所以标签
    切换的复核与勾选扫描是同一条滚动链路：整表滚到底仍找不到 `row_prefix`
    行才判切换失败并重试点击。零行不再立刻失败——日常行区段本来就没有任务行。
    """
    tab_name = str(step.get("checklist_tab") or "")
    row_prefix = str(step.get("row_prefix") or "限时活动")
    scroll_delta = int(step.get("scroll_delta", -150))
    max_rounds = int(step.get("max_rounds", 40))
    timeout_sec = int(step.get("timeout_sec", 420))

    if not tab_name:
        return False, "步骤缺少 checklist_tab 配置"
    key = _state_key(flow_key, row_prefix)
    known = _load_seen(key)
    bootstrap = known is None
    seen = set(known or [])

    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception as exc:  # noqa: BLE001 - 只告警不阻断，失败留排查线索（点击复核兜底）
        logger.warning(
            "[清单同步] 前台化窗口 hwnd=%s 失败，后续点击可能落空: %s", hwnd, exc)
    pre_wait = float(step.get("pre_click_wait_sec", 3))
    if pre_wait > 0:
        logger.info(
            "[清单同步] 等待 %.0fs 让脚本界面就绪（登录后 UI 可能仍在忙）", pre_wait)
        if not _wait_seconds(pre_wait, stop_check):
            return False, "用户停止"
    login_ok, login_msg = _recover_login_failure(logger, hwnd, step, stop_check)
    if not login_ok:
        return False, login_msg
    attempts = max(1, int(step.get("tab_click_attempts", 4) or 4))
    raw_settles = step.get("tab_settle_secs")
    settles: Optional[Tuple[float, ...]] = None
    if isinstance(raw_settles, (list, tuple)) and raw_settles:
        try:
            settles = tuple(float(x) for x in raw_settles)
        except (TypeError, ValueError):
            logger.warning("[清单同步] tab_settle_secs 配置非法，改用默认节奏: %r", raw_settles)
    settle_ladder = tuple(settles or TAB_CLICK_SETTLE_SECS)

    deadline = time.time() + max(60, timeout_sec)

    for attempt in range(1, attempts + 1):
        tab_ok, tab_msg = _click_tab(logger, hwnd, tab_name, stop_check=stop_check)
        if not tab_ok:
            return False, tab_msg
        settle = settle_ladder[min(attempt - 1, len(settle_ladder) - 1)]
        logger.info(
            "[清单同步] 第 %d/%d 次点击标签 %s，等待 %.1fs 后滚回顶部核对整份清单",
            attempt, attempts, tab_name, settle,
        )
        if not _wait_seconds(settle, stop_check):
            return False, "用户停止"
        if not _scroll_list_to_top(logger, hwnd, stop_check):
            return False, "用户停止"

        clicked: List[str] = []
        seen_this_run: set = set()
        unresolved: Dict[str, Any] = {}
        rounds = 0
        saw_rows = False
        reached_bottom = False
        nochange = 0
        prev_sig: Optional[Tuple[str, ...]] = None
        failure = ""
        while rounds < max_rounds and time.time() < deadline:
            if stop_check and stop_check():
                return False, "用户停止"
            rounds += 1
            results, screenshot, region = _ocr_scan(logger, hwnd=hwnd)
            if not results or screenshot is None or not region:
                logger.warning("[清单同步] 第 %d 轮 OCR 无结果（窗口不可用？）", rounds)
                if not _sleep(1.0, stop_check):
                    return (False, '用户停止')
                continue
            rows = [
                r for r in results
                if _row_prefix_index(str(r.get("text", "")), row_prefix) >= 0
            ]
            if rows and not saw_rows:
                saw_rows = True
                logger.info(
                    "[清单同步] 滚动清单找到「%s」任务行（第 %d 轮）——标签切换复核通过",
                    row_prefix, rounds,
                )
            for r in rows:
                text = _row_key(str(r.get("text", "")), row_prefix)
                if text in seen_this_run:
                    continue
                if bootstrap or text in seen:
                    seen_this_run.add(text)  # 引导轮/已见过的行不动，无需定位
                    continue
                box = r.get("box")
                if not box:
                    continue
                located = _locate_checkbox(screenshot, box)
                if located is None:
                    # 行可能正被视口底裁切（滚动过程中出现半行）：不标记已处理，
                    # 滚进完整视口后的轮次会再验；到列表底部仍验不出则整步失败。
                    unresolved[text] = box
                    logger.debug(
                        "[清单同步] 第 %d 轮暂无法定位「%s」的复选框（可能被视口裁切）",
                        rounds, text,
                    )
                    continue
                unresolved.pop(text, None)
                seen_this_run.add(text)  # 定位成功才算处理过，避免多轮重复点击
                cb_x, cb_y, checked = located
                if checked:
                    logger.info("[清单同步] %s 已勾选，跳过", text)
                    continue
                screen_x = region[0] + cb_x
                screen_y = region[1] + cb_y
                from .foreground_flow_runner import _pyautogui_click_guarded

                _pyautogui_click_guarded(screen_x, screen_y)
                verified = False
                for _ in range(_VERIFY_ATTEMPTS):
                    if not _sleep(_VERIFY_INTERVAL_SEC, stop_check):
                        return (False, '用户停止')
                    verified_shot = grab_screen(region=region)
                    if verified_shot is None:
                        continue
                    again = _locate_checkbox(verified_shot, box)
                    if again and again[2]:
                        verified = True
                        break
                if not verified:
                    logger.error("[清单同步] 已点击但未确认勾选: %s", text)
                    failure = f"已点击但未确认勾选：{text}——未点击开始"
                    break
                clicked.append(text)
                logger.info("[清单同步] ✅ 已勾选新条目: %s @ screen(%d,%d)",
                            text, screen_x, screen_y)
            if failure:
                break
            sig = _list_signature(results, region)
            if prev_sig is not None and sig == prev_sig:
                nochange += 1
            else:
                nochange = 0
            prev_sig = sig
            if nochange >= 2:
                reached_bottom = True
                logger.info(
                    "[清单同步] 第 %d 轮滚动后列表文本不再变化，判定已到列表底部（共 %d 行）",
                    rounds, len(seen_this_run),
                )
                break
            # 滚动：鼠标移到列表中部再滚（滚轮在当前鼠标位置生效）
            # 光标落位失败仍尝试滚动
            with contextlib.suppress(Exception):
                win32api.SetCursorPos(_list_cursor_point(region))
            pyautogui.scroll(scroll_delta)
            if not _sleep(_LIST_SCROLL_SETTLE_SEC, stop_check):
                return (False, '用户停止')

        if failure:
            return False, failure
        if not saw_rows:
            logger.warning(
                "[清单同步] 第 %d/%d 次点击标签 %s 并滚动整份清单后仍未出现「%s」任务行",
                attempt, attempts, tab_name, row_prefix,
            )
            # 慢登录失败：开局没看到失败文字、滚完才发现登录没成功——重试点登录后再滚
            login_ok, login_msg = _recover_login_failure(
                logger, hwnd, step, stop_check
            )
            if not login_ok:
                return False, login_msg
            continue
        if not reached_bottom:
            return False, f"扫描未完成（{rounds} 轮，未到列表底部）——请检查窗口状态后重试"
        if unresolved:
            names = "、".join(sorted(unresolved)[:4])
            suffix = f" 等 {len(unresolved)} 项" if len(unresolved) > 4 else ""
            logger.error(
                "[清单同步] 扫描到列表底部仍有行无法确认勾选状态: %s", names)
            return False, f"未能确认勾选状态：{names}{suffix}——未点击开始"

        all_rows = sorted(seen_this_run)
        _save_seen(key, all_rows)
        if clicked:
            detail = "、".join(clicked)
            if len(clicked) > 4:
                detail = "、".join(clicked[:4]) + f" 等 {len(clicked)} 项"
            return True, f"本轮勾选 {len(clicked)} 项新条目：{detail}（扫描 {rounds} 轮，共 {len(all_rows)} 行）"
        if bootstrap:
            return True, f"引导轮：已记录 {len(all_rows)} 行基线（未点击），后续新条目将自动勾选"
        return True, f"清单已同步（{len(all_rows)} 行，无新增需要勾选）"

    return False, (
        f"连续 {attempts} 次点击标签 {tab_name} 并滚动整份清单后仍未出现"
        f"「{row_prefix}」任务行——已停止，未点击开始"
    )


def _row_key(text: str, row_prefix: str) -> str:
    value = _norm_text(text)
    index = _row_prefix_index(text, row_prefix)
    return value[index:] if index >= 0 else value


def _row_prefix_index(text: str, row_prefix: str) -> int:
    value = _norm_text(text)
    prefix = _norm_text(row_prefix)
    if not prefix:
        return -1
    index = value.find(prefix)
    # 复选框偶尔被 OCR 成 1~2 个前导符号；前缀埋在正文中则不认。
    return index if 0 <= index <= 2 else -1


def act_sync_checklist(ctx):
    """内建动作入口（context 形态）：脚本任务清单同步（XM/CJ）。"""
    ok, msg = sync_checklist(
        logger=ctx.logger,
        flow_key=ctx.flow_key,
        step=ctx.step,
        hwnd=ctx.hwnd,
        stop_check=ctx.stop_check,
    )
    return bool(ok), str(msg or ""), ctx.hwnd, ctx.pid
