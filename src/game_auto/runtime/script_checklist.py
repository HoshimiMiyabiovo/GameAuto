# -*- coding: utf-8 -*-
"""脚本任务清单同步（`script_checklist_sync` 动作）。

适用：XM/CJ 这类第三方脚本带「勾选任务列表」的流程（Unity 标签下的
限时活动清单等）。游戏/脚本每次更新会在清单里追加新条目，新条目默认
未勾选，不勾就不会被执行——本动作把「新出现的条目」自动勾上。

口径（2026-11-07 凌晨与用户实机交互验证后拍板）：
- **只勾「本轮第一次见到的行」**：已见过的行绝不反向取消——用户手工取消
  的勾选必须保留。状态落 `data/cache/script_checklist_seen.json`。
- **首次运行（状态文件无本清单的键）= 引导轮**：只记录不点击。历史行
  全部处于已勾选状态，但万一有用户刻意未勾的行，引导轮直接点会把它们
  全部反勾——宁可多跑一轮引导。
- 行「是否已勾」用复选框中心取色判定：已勾=蓝色填充（还有白色对勾笔画），
  未勾=浅色空腔。行被选中高亮时背景变蓝，靠中心 8x8 内白色笔画区分。
- 勾选点击必须点**方块内部**（文字无效，用户实测强调）；方块中心 x 取
  行文本 box 左缘减约 3% 窗宽（901 宽实测偏移 26px），y 取行文本垂直中心。
- 滚动：鼠标必须先移到列表上（pyautogui.scroll 在当前鼠标位置生效，
  停在标签栏上等于白滚）；Qt 列表**不响应内容拖动**（会变成选中行），
  滚轮一格 ≈ 1/3 行，用大步长多轮。
- 到底判定：一轮滚动没有引入任何「本轮未见过的行」→ 已到底。
- 切标签必须复核（2026-11-29 #542）：点击后 OCR 出现 `row_prefix` 任务行才算
  切换成功，否则重试点击最多 3 次。实锤：XM 2.6.8 登录后 ~11s 点 Unity 被吞
  （取证截图界面仍停在 Flash 页），旧实现点了就走，3 轮 0 行判失败。
"""
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pyautogui
import win32gui

from ..settings.paths import CACHE_DIR
from .ocr_click_tester import _ocr_scan, grab_screen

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
    except Exception as exc:  # noqa: BLE001 - 状态写失败只影响下轮去重，不阻断
        LOGGER.warning("[清单同步] 状态文件写入失败: %s", exc)


def _checkbox_checked(screenshot, local_x: int, local_y: int) -> bool:
    """复选框中心取色：蓝色填充占比高 = 已勾；浅色空腔 = 未勾。"""
    crop = screenshot.crop((local_x - 4, local_y - 4, local_x + 4, local_y + 4))
    pixels = list(crop.convert("RGB").getdata())
    blue = sum(1 for r, g, b in pixels if b > 140 and b - r > 40)
    return blue >= 3


def _wait_seconds(seconds: float, stop_check: Optional[Callable[[], bool]]) -> bool:
    """可中断等待（06 分篇：长等待必须可中断）；返回 False 表示用户停止。

    按 0.25s 粒度固定循环次数，不依赖 sleep 真实时长（测试打桩 sleep 也安全）。
    """
    ticks = max(1, int(round(seconds / 0.25)))
    for _ in range(ticks):
        if stop_check and stop_check():
            return False
        time.sleep(0.25)
    return True


# 点击标签后的复核等待（逐次加长）：XM 2.6.8 登录后要几十秒游戏数据加载，
# 期间点击会被吞（2026-11-29 #542 / 2026-11-30 #556 连续两天取证）。旧实现
# 固定 1.5s×3 次全落在加载窗口里，等于三次空点。现在间隔 1.5→6→12→18s，
# 最后一次复核覆盖点击后约 55s，加载慢也能等到界面可点。
TAB_CLICK_SETTLE_SECS = (1.5, 6.0, 12.0, 18.0)


def _click_tab(
    logger: logging.Logger,
    hwnd: int,
    tab_name: str,
    row_prefix: str,
    max_attempts: int = 4,
    stop_check: Optional[Callable[[], bool]] = None,
    settle_secs: Optional[Tuple[float, ...]] = None,
) -> Tuple[bool, str]:
    """点击窗口顶部的标签页并复核页面真切换成功，失败重试（最多 max_attempts 次）。

    复核判据：点击后 OCR 出现 `row_prefix` 任务行——只有目标标签页才有这些行；
    2026-11-29 实锤 XM 2.6.8 登录后 ~11s 点 Unity 被吞（取证截图界面仍停在
    Flash 页，OCR 3 轮 0 行），「点了就走」会静默空转，点击必须复核。
    重试间隔逐次加长（TAB_CLICK_SETTLE_SECS），覆盖登录后的数据加载窗口。
    找不到标签、用户停止、重试耗尽都返回 (False, 原因)，绝不带病进勾选环节。
    """
    from .foreground_flow_runner import _pyautogui_click_guarded

    settles = tuple(settle_secs or TAB_CLICK_SETTLE_SECS)
    target_key = _norm_text(tab_name).lower()
    for attempt in range(1, max_attempts + 1):
        if stop_check and stop_check():
            return False, "用户停止"
        results, _shot, _region = _ocr_scan(logger, hwnd=hwnd)
        candidates = [
            r for r in results
            if target_key in _norm_text(str(r.get("text", ""))).lower()
        ]
        if not candidates:
            logger.error("[清单同步] 未找到标签页 %s（OCR 无匹配）", tab_name)
            return False, f"未找到标签页 {tab_name}"
        target = min(candidates, key=lambda r: r["center"][1])
        before_sig = tuple(sorted(_norm_text(str(r.get("text", ""))) for r in (results or [])))
        _pyautogui_click_guarded(int(target["center"][0]), int(target["center"][1]))
        logger.info(
            "[清单同步] 第 %d/%d 次点击标签 %s @ %s",
            attempt, max_attempts, target["text"], target["center"],
        )
        settle = settles[min(attempt - 1, len(settles) - 1)]
        if not _wait_seconds(settle, stop_check):
            return False, "用户停止"
        verify_results, _v_shot, _v_region = _ocr_scan(logger, hwnd=hwnd)
        if any(
            _row_prefix_index(str(r.get("text", "")), row_prefix) >= 0
            for r in (verify_results or [])
        ):
            logger.info(
                "[清单同步] 标签切换复核通过（第 %d 次点击后出现「%s」任务行）",
                attempt, row_prefix,
            )
            return True, f"已点击标签 {tab_name}（第 {attempt} 次点击，切换复核通过）"
        after_sig = tuple(sorted(_norm_text(str(r.get("text", ""))) for r in (verify_results or [])))
        if after_sig == before_sig:
            hint = "画面文字与点击前完全一致，点击疑似被吞（加载中/焦点不在脚本窗口）"
        else:
            hint = "画面已变化但未见目标任务行，可能切到了别的页签或清单还没渲染完"
        logger.warning(
            "[清单同步] 第 %d 次点击标签 %s（等待 %.1fs）后未见「%s」任务行：%s（OCR %d 项）",
            attempt, tab_name, settle, row_prefix, hint, len(verify_results or []),
        )
    logger.error(
        "[清单同步] 连续 %d 次点击标签 %s 后仍未出现「%s」任务行——判定切换失败",
        max_attempts, tab_name, row_prefix,
    )
    return False, (
        f"连续 {max_attempts} 次点击标签 {tab_name} 后界面仍未切换"
        f"（未见「{row_prefix}」任务行）——已停止，未点击开始"
    )


def sync_checklist(
    *,
    logger: logging.Logger,
    flow_key: str,
    step: Dict[str, Any],
    hwnd: int,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str]:
    """动作实现：点标签页 → 滚动扫描 → 勾选新出现行 → 状态落盘。"""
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
    attempts = int(step.get("tab_click_attempts", 4) or 4)
    raw_settles = step.get("tab_settle_secs")
    settles = None
    if isinstance(raw_settles, (list, tuple)) and raw_settles:
        try:
            settles = tuple(float(x) for x in raw_settles)
        except (TypeError, ValueError):
            logger.warning("[清单同步] tab_settle_secs 配置非法，改用默认节奏: %r", raw_settles)
    tab_ok, tab_msg = _click_tab(
        logger, hwnd, tab_name, row_prefix,
        max_attempts=max(1, attempts), stop_check=stop_check, settle_secs=settles,
    )
    if not tab_ok:
        return False, tab_msg

    deadline = time.time() + max(60, timeout_sec)
    clicked: List[str] = []
    seen_this_run: set = set()
    rounds = 0
    reached_bottom = False
    empty_rounds = 0
    while rounds < max_rounds and time.time() < deadline:
        if stop_check and stop_check():
            return False, "用户停止"
        rounds += 1
        results, screenshot, region = _ocr_scan(logger, hwnd=hwnd)
        if not results or screenshot is None or not region:
            logger.warning("[清单同步] 第 %d 轮 OCR 无结果（窗口不可用？）", rounds)
            time.sleep(1.0)
            continue
        rows = [
            r for r in results
            if _row_prefix_index(str(r.get("text", "")), row_prefix) >= 0
        ]
        if not rows:
            empty_rounds += 1
            logger.warning(
                "[清单同步] 第 %d 轮未识别到「%s」任务行（OCR %d 项）",
                rounds, row_prefix, len(results),
            )
            if empty_rounds == 1:
                sample = " | ".join(
                    str(r.get("text", "")).replace("\n", " ") for r in results[:20]
                )
                logger.warning("[清单同步] OCR 文本样例: %s", sample[:1000])
            if empty_rounds >= 3:
                return False, (
                    f"连续 {empty_rounds} 轮未识别到「{row_prefix}」任务行"
                    "——已停止，未点击开始"
                )
            time.sleep(1.0)
            continue
        empty_rounds = 0
        new_rows = [
            r for r in rows
            if _row_key(str(r.get("text", "")), row_prefix) not in seen_this_run
        ]
        for r in new_rows:
            seen_this_run.add(_row_key(str(r.get("text", "")), row_prefix))
        if new_rows:
            # 本轮出现了没见过的行：逐行判定勾选状态（引导轮除外）
            for r in new_rows:
                text = _row_key(str(r.get("text", "")), row_prefix)
                if bootstrap or text in seen:
                    continue  # 引导轮 / 已见过的行不动
                box = r.get("box")
                if not box:
                    continue
                prefix_index = _row_prefix_index(str(r.get("text", "")), row_prefix)
                text_left = int(box[0])
                if prefix_index:
                    text_left += int(
                        (int(box[2]) - int(box[0])) * prefix_index
                        / max(1, len(_norm_text(r["text"])))
                    )
                delta_x = int(0.03 * (region[2] - region[0]))
                local_x = text_left - delta_x
                local_y = (int(box[1]) + int(box[3])) // 2
                if _checkbox_checked(screenshot, local_x, local_y):
                    logger.info("[清单同步] %s 已勾选，跳过", text)
                    continue
                screen_x = region[0] + local_x
                screen_y = region[1] + local_y
                from .foreground_flow_runner import _pyautogui_click_guarded

                _pyautogui_click_guarded(screen_x, screen_y)
                time.sleep(0.4)
                verified_shot = grab_screen(region=region)
                if verified_shot is None or not _checkbox_checked(
                    verified_shot, local_x, local_y
                ):
                    logger.error("[清单同步] 已点击但未确认勾选: %s", text)
                    return False, f"已点击但未确认勾选：{text}——未点击开始"
                clicked.append(text)
                logger.info("[清单同步] ✅ 已勾选新条目: %s @ screen(%d,%d)",
                            text, screen_x, screen_y)
        if not new_rows:
            reached_bottom = True
            logger.info("[清单同步] 第 %d 轮无新行，判定已到列表底部（共 %d 行）",
                        rounds, len(seen_this_run))
            break
        # 滚动：鼠标移到列表中部再滚（滚轮在当前鼠标位置生效）
        import win32api
        center_x = region[0] + int((region[2] - region[0]) * 0.45)
        center_y = region[1] + int((region[3] - region[1]) * 0.5)
        win32api.SetCursorPos((center_x, center_y))
        pyautogui.scroll(scroll_delta)
        time.sleep(0.8)

    if not reached_bottom:
        return False, f"扫描未完成（{rounds} 轮，未到列表底部）——请检查窗口状态后重试"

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


def _norm_text(text: str) -> str:
    """行文本归一化（去空白与截断省略号），作为去重键。"""
    return "".join(str(text or "").split()).rstrip(".…")
