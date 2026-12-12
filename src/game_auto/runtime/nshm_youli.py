# -*- coding: utf-8 -*-
"""逆水寒手游 日课「游历」日常（2026-12-14 接入，OCR 驱动；模板/候选点可选）。

## 为什么是这个形态

仓库原本只有 `runtime/nshm_launcher.py`（启动+登录接管到主世界），没有任何日常
流程与模板。这条链路的口径见 `docs/conventions/04-game-flows.md` 逆水寒条目
「日课『游历』日常」节：F1 青崖书 → 推荐区「游历」卡 → 游历地图点蓝/红任务标记
→ 任务卡「前往」→ 屏幕中心连点（出现选项或「点击空白」提示即停）→ 游历页
「奖励领取」→ 左下「小镇」F2 收菜 → ESC 回大世界。

因此本模块**不是**一条写死坐标的点击序列，而是「OCR 认页 + 认词点击 + 三处熔断」：

1. 每个页面都有 ≥2 专属标记的判据（`_is_main_world` / `_is_qingyashu_page` /
   `_is_youli_page` / `_is_town_page`，全部登记在
   `tests/suite_page_judgement_policy.py`）。**禁止单词裸判**——「游历」「小镇」
   既出现在青崖书卡片上、也出现在游历页/小镇页的左下双页签上，单词判页必然串。
2. 三处熔断：连点有最大点击数 + 总超时；ESC 有「连续按不动就失败取证」的护栏；
   每一步推进前查 `stop_check`，长等待可中断。
3. **任务标记不猜坐标**。地图上的花瓣状标记是同形多色的动态图标，位置每次刷新
   都变，盲点必错。定位走两条有出处的通道：
   - 首选 `marker_templates`：走 runner 的彩色模板匹配
     （`_locate_template_in_window(..., use_color=True)`，即 2026-11-01 起的
     `color_match`；异环红/蓝骰子灰度互匹 0.976 → 彩色 0.689 就是它的战绩）。
     同形不同色靠 BGR 三通道分开，阈值别压到 0.85 以下。
   - 备选 `marker_point_fracs`：显式比例坐标候选，**每个候选点完必须等到任务卡
     「前往」出现才算命中**，等不到就 ESC 回游历页试下一个。没有验证闸的盲点一律
     不做——宁可返回「未配置任务标记定位通道」这种诚实失败。
   两样都没配 → 直接失败并说明怎么配，不静默空跑（与 `flow_config_schema` 的
   「配置错要当场说」口径一致）。

## 坐标系与点击口径

OCR 结果里 `box` 是截图局部坐标、`center` 是**屏幕绝对坐标**（`_ocr_scan` 契约）。
点击统一走 `foreground_flow_runner._pyautogui_click_guarded`（前台归属闸），
按键统一走 `press_key_scancode`（Unity 只认带扫描码的 keybd_event；F1/F2 已在
`_SCANCODE_VK_ALIASES` 的 `f1..f12` 里，无需补表）。

## 权限

逆水寒壳与本体都是提权进程，GameAuto 非管理员时 UIPI 会静默吞掉合成点击——
`run_flow` 的 `_uipi_block_reason` 会提前拦，本模块再兜一层：点击数 0 而页面
一直不动时，失败文案里点名检查提权。

## 已核对的事实（2026-12-14，手采帧 1919×1079）

- **任务标记模板已入库**：`assets/templates/逆水寒-游历-任务标记-蓝.png`（80×76，裁自
  框 866,370~946,446）与 `逆水寒-游历-任务标记-蓝2.png`（80×76，裁自框
  560,598~640,674），是游历地图上两枚**蓝色菱形 + 白色叶片剪影**的档位标记。灰度
  归一化互相关实测：本页 **1.000** @ 源位置，小镇页最高 **0.404**、青崖书最高
  **0.465** —— 与 `match_confidences` 的 0.80 起判留了 0.33 以上余量，不会跨页串。
  步骤没写 `marker_templates` 时用 `DEFAULT_MARKER_TEMPLATES`（就是这两张）。
  当日帧里**没有红色档任务标记**，红/紫模板等下次取到再补；每天只做一次游历用蓝色档
  就够，所以缺红模板不影响当天跑通。
- **三处比例区域已用实机帧核对**（框内确有目标文字，参考图
  `data/artifacts/ref_nshm_youli_20261214.png` / `ref_nshm_xiaozhen_20261214.png`）：
  `REWARD_CLAIM_REGION_FRAC` (0.55,0.80)-(1,1) 内含「行囊设置」「奖励领取」；
  `TOWN_CLAIM_REGION_FRAC` (0.60,0.02)-(1,0.35) 内含「F2」「点击领取」「总览」；
  `TOWN_TAB_REGION_FRAC` (0,0.70)-(0.30,1) 内含「小镇」（左）与「游历」（右）两个竖排
  页签——顺带实证了「游历页上也有小镇页签」，所以两页判据必须互相排除。
- 「选项列」x 下限（`OPTION_X_MIN_FRAC`）仍是估计值：它只在「画面已停住（连续两次点
  不动）」之后才启用，正常对话推进期间不会去找选项，估偏了也不会乱点。

## 接线（2026-12-16：进一条龙）

`apps.Nshm.post_launch_ingame_flow="nshm"` 时，`automation_controller._run_post_launch_hooks`
在登录接管进主世界之后**先**调 `run_youli_daily`，**再**调
`nshm_battle_pass.claim_battle_pass` 领战令——用户口径：游历是日课的一个分支，
排在战令之前。本模块只管「从主世界起跑、回到大世界」，不启动游戏、不关游戏
（收尾清进程在控制器钩子里）。

步骤参数从 flow_configs 的 `NSHM_DAILY` 取（`load_daily_step`），与手动跑同源；
流程没配 / 被禁用时跳过游历并留日志，战令照领（缺配置不该连带丢掉战令）。
"""

from __future__ import annotations

import logging
import os
import time
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

LOG_TAG = "[逆水寒游历]"
# flow_configs.json 里的流程键与内建动作名：手动跑（流程运行器 / CLI）与
# 一条龙里串跑（登录接管 → 游历 → 战令）读的是**同一份**配置，改名要两处一起改。
FLOW_KEY = "NSHM_DAILY"
DAILY_ACTION = "nshm_youli"

# ── 页面判据（每页 ≥2 专属标记，出处见 docs/conventions/04-game-flows.md）──────
# 主世界 HUD 锚点：与 nshm_launcher 主世界双帧确认同源（跳跃/冲刺/上马/承影）。
MAIN_WORLD_ANCHORS = ("跳跃", "冲刺", "上马", "承影")
# 青崖书（日课面板）：标题「青崖书」+ 内容标记任一。
QINGYASHU_TITLE = ("青崖书",)
QINGYASHU_CONTENT = ("活力", "推荐", "日课点进度", "本周风云宝箱")
# 游历页专属标记：这些词只在游历页出现（青崖书卡片上只有「游历」两个字）。
YOULI_PAGE_MARKERS = ("行囊设置", "奖励领取", "游历收益", "风雅宋", "离线交互")
# 小镇页专属标记：刻意不含「小镇」——游历页左下也有同名页签，单词必串。
TOWN_PAGE_MARKERS = ("总览", "拜访好友", "可招募", "小镇生产效率", "居民心事", "集珍")

# ── 动作词表 ────────────────────────────────────────────────────────────────
# 结算/领奖浮层的关闭提示（2026-12-14 手采帧：「点击空白区域关闭界面」，
# 「恭喜获得」浮层是「点击空白处关闭界面」，两种措辞都收）。
BLANK_CLOSE_TEXTS = (
    "点击空白区域关闭界面",
    "点击空白处关闭界面",
    "点击任意位置关闭",
    "点击屏幕继续",
)
REWARD_POPUP_TEXTS = ("恭喜获得", "获得物品")
TASK_CARD_GO_TEXTS = ("前往",)
# 「前往」是极短的通用词：游历页右侧常驻页签写着「前往航海」，子串一撞就把游历页
# 当成任务卡（2026-12-14 自测踩到）。所以任务卡闸门必须是「短串 + 排除常驻页签词」，
# 不能只做 `"前往" in text`。
TASK_CARD_GO_MAX_LEN = 6
TASK_CARD_GO_EXCLUDE = ("航海", "新服", "跨服")
YOULI_CLAIM_TEXTS = ("奖励领取",)
# 蓝档任务标记模板（2026-12-14 从实机游历页裁的蓝色菱形档位标记；灰度互相关实测
# 本页 1.000 / 小镇页 0.404 / 青崖书 0.465，跨页不串）。步骤没配 marker_templates
# 时走这两张，配了就只认配置的。
DEFAULT_MARKER_TEMPLATES = (
    "assets/templates/逆水寒-游历-任务标记-蓝.png",
    "assets/templates/逆水寒-游历-任务标记-蓝2.png",
)
TOWN_TAB_TEXTS = ("小镇",)
TOWN_CLAIM_TEXTS = ("点击领取",)

# ── 区域（窗口比例，x0/y0/x1/y1）─────────────────────────────────────────────
# 以下三处都用 2026-12-14 手采帧（1919×1079）核对过：框内确实含目标文字。
# 「奖励领取」在游历页右下、「行囊设置」右侧（框内含两者）。
REWARD_CLAIM_REGION_FRAC = (0.55, 0.80, 1.0, 1.0)
# 「小镇」页签在左下角「小镇 / 游历」双页签里。
TOWN_TAB_REGION_FRAC = (0.0, 0.70, 0.30, 1.0)
# 小镇页「F2 点击领取」在右上（同帧：右上角金色按钮）。判定失败就按 optional 跳过。
TOWN_CLAIM_REGION_FRAC = (0.60, 0.02, 1.0, 0.35)
# 对话选项列的 x 下限：只用于「画面已停住」之后的候选查找。
OPTION_X_MIN_FRAC = 0.55
# 点空白的落点（避开中央结算卡与右侧选项列）。
DEFAULT_BLANK_POINT_FRAC = (0.08, 0.50)

# ── 阈值与预算 ──────────────────────────────────────────────────────────────
MIN_CONF = 0.5
DEFAULT_TIMEOUT_SEC = 600.0
# 串在启动后钩子里（登录接管 → 游历 → 战令）时的默认预算：模块自带的 600s 是
# 「单独跑一条游历流程」的余量，但接进一条龙后这一项与 480s 登录接管、180s 战令
# 挤在同一个任务线程里（累计会顶到 600s 任务心跳阈值）。300s = 正常 1~3 分钟 +
# 取证余量；确实需要更长就在 flow_configs 的该步骤里写 timeout_sec（那是有意的
# 单次放量，别改这里的默认值把每个任务都撑长）。
CHAIN_TIMEOUT_SEC = 300.0
DEFAULT_MAX_CLICKS = 120
DEFAULT_CLICK_INTERVAL_SEC = 0.8
DEFAULT_STEP_TIMEOUT_SEC = 20.0
# 「连续两次点完画面文字没变」= 在等选择；累计到这个数还找不到选项就失败。
STALL_LIMIT = 3
# ESC 兜底：按这么多次仍不动就判卡死（04 篇「ESC 不是万能的」要求熔断）。
ESC_RETRY_LIMIT = 3
_ACTION_COOLDOWN_SEC = 1.2


# ── 基础工具 ────────────────────────────────────────────────────────────────

def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    try:
        return bool(stop_check and stop_check())
    except Exception:  # noqa: BLE001 - stop_check 是外部注入，异常按「未停止」处理
        return False


def _norm(text: str) -> str:
    """与 `ocr_click_tester._normalize_text` 同口径；导入失败时用等价兜底。"""
    try:
        from .ocr_click_tester import _normalize_text

        return _normalize_text(text)
    except Exception:  # noqa: BLE001 - 单测环境可能没有 OCR 依赖
        return "".join(str(text or "").split()).lower()


def _texts(results: Sequence[Dict]) -> List[str]:
    out: List[str] = []
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        t = _norm(str(r.get("text") or ""))
        if t:
            out.append(t)
    return out


def _count_markers(texts: Sequence[str], words: Iterable[str]) -> int:
    words = tuple(words)
    return sum(1 for w in words if any(_norm(w) in t for t in texts))


def _hit(texts: Sequence[str], words: Iterable[str]) -> bool:
    return _count_markers(texts, words) > 0


def _ocr(logger: logging.Logger, hwnd: int) -> List[Dict]:
    """整窗单次 OCR；失败返回空列表（上层按未匹配处理，绝不回退全屏）。"""
    try:
        from .ocr_click_tester import ocr_window_content

        return ocr_window_content(logger, hwnd=hwnd) or []
    except Exception as exc:  # noqa: BLE001 - OCR 引擎异常不该让流程崩
        logger.debug("%s OCR 异常: %s", LOG_TAG, exc)
        return []


def _rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    try:
        from .ocr_click_tester import _ensure_window_region

        return _ensure_window_region(hwnd)
    except Exception:  # noqa: BLE001
        return None


def _click_screen(logger: logging.Logger, center: Tuple[float, float]) -> bool:
    """前台归属闸点击（屏幕绝对坐标）。"""
    try:
        from .foreground_flow_runner import _pyautogui_click_guarded

        _pyautogui_click_guarded(int(center[0]), int(center[1]))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s 点击 (%s, %s) 失败: %s", LOG_TAG, center[0], center[1], exc)
        return False


def _click_frac(logger: logging.Logger, rect, frac: Tuple[float, float]) -> bool:
    left, top, w, h = rect
    return _click_screen(logger, (left + w * float(frac[0]), top + h * float(frac[1])))


def _press_escape(logger: logging.Logger) -> None:
    try:
        from .foreground_flow_runner import press_key_scancode

        press_key_scancode("escape")
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s ESC 发送失败: %s", LOG_TAG, exc)


def _press_key(logger: logging.Logger, key: str) -> bool:
    try:
        from .foreground_flow_runner import press_key_scancode

        press_key_scancode(key)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s 按键 %s 失败: %s", LOG_TAG, key, exc)
        return False


def _beat_heartbeat() -> None:
    """任务线程心跳续命（2026-12-16）。

    本流程已接进 `post_launch_ingame_flow` 钩子，与登录接管、战令领取串在同一个
    任务线程里，累计时长会顶到 600s 心跳阈值——`foreground_flow_runner._heartbeat_beat`
    同一口径（11-05 异环事故：等待循环不打点会被看门狗当卡死强杀）。透传是
    thread-local，非任务线程（套件直跑）调用为空操作。
    """
    try:
        from ..services.task_heartbeat_watchdog import beat_thread_heartbeat

        beat_thread_heartbeat()
    except Exception:  # noqa: BLE001 - 心跳基础设施自身不可用，不该打断业务等待
        return


def _sleep(stop_check, sec: float) -> bool:
    """可中断睡眠：返回 True 表示睡完了，False 表示期间收到停止。

    顺带打心跳：本模块所有等待都过这个函数，是唯一的心跳打点处。
    """
    remain = max(0.0, float(sec))
    while remain > 0:
        if _stopped(stop_check):
            return False
        _beat_heartbeat()
        chunk = min(0.2, remain)
        time.sleep(chunk)
        remain -= chunk
    return not _stopped(stop_check)


def _local_frac(center, rect) -> Optional[Tuple[float, float]]:
    try:
        left, top, w, h = rect
        if not w or not h:
            return None
        return (float(center[0]) - left) / w, (float(center[1]) - top) / h
    except Exception:  # noqa: BLE001
        return None


def _in_region(center, rect, region_frac) -> bool:
    if not region_frac or not rect:
        return True
    pt = _local_frac(center, rect)
    if pt is None:
        return False
    x0, y0, x1, y1 = region_frac
    return x0 <= pt[0] <= x1 and y0 <= pt[1] <= y1


def _find_point(
    results: Sequence[Dict],
    words: Iterable[str],
    rect=None,
    region_frac=None,
    min_conf: float = MIN_CONF,
) -> Optional[Dict]:
    """按词表找一条 OCR 命中（取置信度最高的），可带窗口比例区域限定。"""
    norm_words = tuple(_norm(w) for w in words if _norm(w))
    if not norm_words:
        return None
    best: Optional[Dict] = None
    best_conf = -1.0
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < min_conf:
            continue
        t = _norm(str(r.get("text") or ""))
        if not t or not any(w in t for w in norm_words):
            continue
        center = r.get("center")
        if not center:
            continue
        if not _in_region(center, rect, region_frac):
            continue
        if conf > best_conf:
            best, best_conf = r, conf
    return best


def _task_card_go_item(results: Sequence[Dict]) -> Optional[Dict]:
    """任务卡上的「前往」按钮（返回 OCR 项）。

    为什么单独一条判据：`"前往" in text` 会被游历页右侧常驻的「前往航海」页签撞上，
    于是「点完标记任务卡就出现了」这种假成功——标记没点中也算过。这里要求：
    归一化后含「前往」、整串不超过 `TASK_CARD_GO_MAX_LEN`、且不含
    `TASK_CARD_GO_EXCLUDE` 里的常驻页签词。任务卡按钮文案就是两个字「前往」，
    长串一律不认。
    """
    best = None
    best_conf = -1.0
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        t = _norm(str(r.get("text") or ""))
        if "前往" not in t:
            continue
        if len(t) > TASK_CARD_GO_MAX_LEN:
            continue
        if any(x in t for x in TASK_CARD_GO_EXCLUDE):
            continue
        if not r.get("center"):
            continue
        if conf > best_conf:
            best, best_conf = r, conf
    return best


def _find_option(
    results: Sequence[Dict],
    rect=None,
    extra_words: Iterable[str] = (),
) -> Optional[Dict]:
    """在右侧列找「对话选项」候选（动作推进卡住时才调用）。

    判定顺序：显式配置的 `option_texts` 优先（`extra_words`）；没有配置时退化成
    「x 比例 ≥ `OPTION_X_MIN_FRAC` 的最上面一条有字 OCR」。后者只在画面已经停住
    （连点两次不变化）后调用，正常对话推进期间不会触发——避免把正文当选项点。
    排除词：主世界 HUD、页面标题与页签，防止把常驻 UI 当选项。
    """
    if rect is None:
        return None
    exclude = tuple(
        _norm(w)
        for w in (
            MAIN_WORLD_ANCHORS
            + QINGYASHU_TITLE
            + QINGYASHU_CONTENT
            + YOULI_PAGE_MARKERS
            + ("游历", "小镇", "风雅宋")
        )
    )
    explicit = tuple(_norm(w) for w in extra_words if _norm(w))
    best: Optional[Dict] = None
    best_xy = None
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        t = _norm(str(r.get("text") or ""))
        if not t or any(e and e in t for e in exclude):
            continue
        center = r.get("center")
        pt = _local_frac(center, rect) if center else None
        if pt is None:
            continue
        if explicit:
            if not any(w in t for w in explicit):
                continue
        elif pt[0] < OPTION_X_MIN_FRAC:
            continue
        if best is None or (pt[1], -conf) < best_xy:
            best, best_xy = r, (pt[1], -conf)
    return best


def _record_failure(logger: logging.Logger, hwnd, stage: str, detail: str,
                    results: Sequence[Dict]) -> None:
    try:
        from .flow_diagnostics import record_failure

        sample = [str(r.get("text") or "") for r in (results or [])][:20]
        record_failure(
            logger, "NSHM_DAILY", stage, detail,
            hwnd=hwnd, ocr_results=list(results or []), ocr_sample=sample,
        )
    except Exception as exc:  # noqa: BLE001 - 取证失败不改变结论
        logger.debug("%s 落取证失败: %s", LOG_TAG, exc)


# ── 页面判定（登记在 tests/suite_page_judgement_policy.py）──────────────────

def _is_main_world(results: Sequence[Dict]) -> bool:
    """主世界 HUD 锚点 ≥2（跳跃/冲刺/上马/承影）。"""
    return _count_markers(_texts(results), MAIN_WORLD_ANCHORS) >= 2


def _is_qingyashu_page(results: Sequence[Dict]) -> bool:
    """青崖书（日课面板）：标题「青崖书」AND 内容标记 ≥1。"""
    texts = _texts(results)
    if _count_markers(texts, QINGYASHU_TITLE) < 1:
        return False
    return _count_markers(texts, QINGYASHU_CONTENT) >= 1


def _is_youli_page(results: Sequence[Dict]) -> bool:
    """游历页：『游历』字样 AND 专属标记 ≥2（行囊设置/奖励领取/游历收益…）。

    必须先排除青崖书：那一页的推荐卡上就写着「游历」，且同屏也有「领取」。
    """
    if _is_qingyashu_page(results):
        return False
    texts = _texts(results)
    if _count_markers(texts, ("游历",)) < 1:
        return False
    return _count_markers(texts, YOULI_PAGE_MARKERS) >= 2


def _is_town_page(results: Sequence[Dict]) -> bool:
    """小镇页：专属标记 ≥2（总览/拜访好友/可招募/小镇生产效率…），并排除游历页。"""
    if _is_youli_page(results):
        return False
    return _count_markers(_texts(results), TOWN_PAGE_MARKERS) >= 2


# ── 分步实现 ────────────────────────────────────────────────────────────────

def _wait_page(logger, hwnd, predicate, stop_check, timeout_sec) -> Tuple[bool, List[Dict]]:
    """轮询到 predicate 命中；返回 (是否命中, 最后一帧 OCR)。"""
    deadline = time.time() + max(1.0, float(timeout_sec))
    last: List[Dict] = []
    while time.time() < deadline:
        if _stopped(stop_check):
            return False, last
        last = _ocr(logger, hwnd)
        if predicate(last):
            return True, last
        if not _sleep(stop_check, 0.6):
            return False, last
    return False, last


def _ensure_main_world(logger, hwnd, stop_check) -> Tuple[bool, str, List[Dict]]:
    """起点必须是大世界（04 篇「所有流程必须从主世界开始」）。"""
    results = _ocr(logger, hwnd)
    if _is_main_world(results):
        return True, "已在主世界", results
    # 已知子页/弹窗：ESC 有熔断——连续按不动就失败取证，不空耗预算。
    prev_sig = tuple(_texts(results))
    for attempt in range(1, ESC_RETRY_LIMIT + 1):
        if _stopped(stop_check):
            return False, "用户停止", results
        _press_escape(logger)
        if not _sleep(stop_check, _ACTION_COOLDOWN_SEC):
            return False, "用户停止", results
        results = _ocr(logger, hwnd)
        if _is_main_world(results):
            return True, f"ESC {attempt} 次回到主世界", results
        if _is_qingyashu_page(results) or _is_youli_page(results):
            # 已经在日课/游历页：直接往下走，不用再退回主世界。
            return True, "已在日课/游历界面", results
        sig = tuple(_texts(results))
        if sig == prev_sig and attempt >= 2:
            return False, f"ESC {attempt} 次画面未变化（既不在主世界也不在可返回子页）", results
        prev_sig = sig
    return False, f"ESC {ESC_RETRY_LIMIT} 次仍不在主世界", results


def _open_qingyashu(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """F1 打开青崖书；也支持用 `qingyashu_entry_point_frac` 直接点 HUD 图标。"""
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    entry = step.get("qingyashu_entry_point_frac")
    if isinstance(entry, (list, tuple)) and len(entry) == 2 and rect:
        _click_frac(logger, rect, (float(entry[0]), float(entry[1])))
        logger.info("%s 点日课入口图标 @ 比例 %s", LOG_TAG, tuple(entry))
    else:
        _press_key(logger, "f1")
        logger.info("%s 按 F1 打开日课", LOG_TAG)
    if not _sleep(stop_check, _ACTION_COOLDOWN_SEC):
        return False, "用户停止", []
    ok, results = _wait_page(logger, hwnd, _is_qingyashu_page, stop_check, timeout)
    if ok:
        return True, "青崖书已打开", results
    if _is_youli_page(results):
        return True, "已在游历页（青崖书被跳过）", results
    return False, f"按 F1 后 {timeout:.0f}s 内未见到青崖书（标题「青崖书」+「活力/推荐/日课点进度」）", results


def _open_youli_page(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """青崖书 → 推荐区「游历」卡片 → 游历页。"""
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    results = _ocr(logger, hwnd)
    if _is_youli_page(results):
        return True, "已在游历页", results
    # 「游历」在青崖书上是推荐卡标题；区域限在推荐卡片行（y 0.42~0.68）防点到左侧页签。
    item = _find_point(results, ("游历",), rect, region_frac=(0.20, 0.40, 1.0, 0.70))
    if item is None:
        item = _find_point(results, ("游历",), rect)
    if item is None:
        return False, "青崖书上未找到「游历」卡片文字", results
    logger.info("%s 点「游历」卡片 @ %s", LOG_TAG, item.get("center"))
    _click_screen(logger, item["center"])
    if not _sleep(stop_check, _ACTION_COOLDOWN_SEC):
        return False, "用户停止", results
    ok, results2 = _wait_page(logger, hwnd, _is_youli_page, stop_check, timeout)
    if ok:
        return True, "已进入游历页", results2
    return False, f"点「游历」后 {timeout:.0f}s 内未进入游历页", results2


def _locate_marker(logger, hwnd, step, scales, confidences) -> Tuple[Optional[Tuple[int, int]], str]:
    """彩色模板通道：用现成的 color_match 找蓝/红任务标记（窗口局部→屏幕坐标）。"""
    templates: List[str] = []
    single = step.get("marker_template")
    if isinstance(single, str) and single.strip():
        templates.append(single.strip())
    multi = step.get("marker_templates")
    if isinstance(multi, (list, tuple)):
        templates.extend(str(t).strip() for t in multi if str(t or "").strip())
    if not templates:
        # 步骤没配就用默认蓝档模板（实机裁片，见模块 docstring 的实测得分）。
        templates = list(DEFAULT_MARKER_TEMPLATES)
    if not templates:
        return None, ""
    missing = [t for t in templates if not os.path.exists(t)]
    if len(missing) == len(templates):
        return None, f"模板文件不存在（{', '.join(missing)}）"
    templates = [t for t in templates if t not in missing]
    try:
        from .foreground_flow_runner import _locate_template_in_window

        rect = _rect(hwnd)
        if not rect:
            return None, "窗口区域取不到"
        left, top = rect[0], rect[1]
        for tpl in templates:
            hit = _locate_template_in_window(
                hwnd, tpl, scales, confidences, use_color=True,
            )
            if hit:
                logger.info("%s 彩色模板命中任务标记 %s @ 局部 %s", LOG_TAG, tpl, hit)
                return (left + int(hit[0]), top + int(hit[1])), tpl
        return None, "彩色模板未命中"
    except Exception as exc:  # noqa: BLE001 - 模板通道异常要如实报，不静默跳过
        return None, f"彩色模板匹配异常: {exc}"


def _marker_point_fracs(step) -> List[Tuple[float, float]]:
    raw = step.get("marker_point_fracs")
    out: List[Tuple[float, float]] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                try:
                    out.append((float(item[0]), float(item[1])))
                except (TypeError, ValueError):
                    continue
    return out


def _open_task_card(logger, hwnd, step, scales, confidences, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """点一个任务标记 → 任务卡出现「前往」（候选点通道逐点验证，绝不盲点算成功）。"""
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    try:
        from .foreground_flow_runner import _locate_template_in_window  # noqa: F401
        _ = _locate_template_in_window
    except Exception:  # noqa: BLE001 - 缺依赖时仍允许候选点通道
        pass

    hit, detail = _locate_marker(logger, hwnd, step, scales, confidences)
    tried: List[str] = []
    if hit:
        _click_screen(logger, hit)
        tried.append(f"模板 {detail}")
        if not _sleep(stop_check, _ACTION_COOLDOWN_SEC):
            return False, "用户停止", []
        ok, results = _wait_page(
            logger, hwnd,
            lambda res: _task_card_go_item(res) is not None, stop_check, timeout,
        )
        if ok:
            return True, f"任务卡已打开（{detail}）", results
        logger.info("%s 模板命中但未见任务卡「前往」，转候选点通道", LOG_TAG)
        _press_escape(logger)
        _sleep(stop_check, _ACTION_COOLDOWN_SEC)
    else:
        if detail:
            logger.info("%s %s", LOG_TAG, detail)

    for frac in _marker_point_fracs(step):
        if _stopped(stop_check):
            return False, "用户停止", []
        _click_frac(logger, rect, frac)
        tried.append(f"候选点 {frac}")
        if not _sleep(stop_check, _ACTION_COOLDOWN_SEC):
            return False, "用户停止", []
        ok, results = _wait_page(
            logger, hwnd,
            lambda res: _task_card_go_item(res) is not None, stop_check, timeout,
        )
        if ok:
            return True, f"任务卡已打开（候选点 {frac}）", results
        _press_escape(logger)
        _sleep(stop_check, _ACTION_COOLDOWN_SEC)

    if not hit and not tried:
        return False, (
            "任务标记定位失败：彩色模板未命中，也没有可试的候选点"
            f"（{detail or '模板通道未返回细节'}）。可在 flow 步骤里配 `marker_templates`"
            "（彩色模板，use_color=True）或 `marker_point_fracs`（逐个验证的候选比例坐标）"
        ), []
    return False, f"任务标记定位失败（尝试：{'；'.join(tried)}）", []


def _advance_dialogue(logger, hwnd, step, stop_check, rect, deadline) -> Tuple[bool, str, List[Dict]]:
    """屏幕中心连点推进；出现选项或「点击空白」提示即停（双终止 + 三重熔断）。"""
    try:
        max_clicks = max(1, int(step.get("max_clicks") or DEFAULT_MAX_CLICKS))
    except (TypeError, ValueError):
        max_clicks = DEFAULT_MAX_CLICKS
    try:
        interval = max(0.2, float(step.get("click_interval_sec") or DEFAULT_CLICK_INTERVAL_SEC))
    except (TypeError, ValueError):
        interval = DEFAULT_CLICK_INTERVAL_SEC
    blank_frac = DEFAULT_BLANK_POINT_FRAC
    raw_blank = step.get("blank_point_frac")
    if isinstance(raw_blank, (list, tuple)) and len(raw_blank) == 2:
        try:
            blank_frac = (float(raw_blank[0]), float(raw_blank[1]))
        except (TypeError, ValueError):
            pass
    option_words = tuple(step.get("option_texts") or ())

    stall = 0
    clicks = 0
    results: List[Dict] = []
    for _ in range(max_clicks):
        if _stopped(stop_check):
            return False, "用户停止", results
        if time.time() > deadline:
            return False, f"对话推进超时（已点 {clicks} 次，总预算用尽）", results
        results = _ocr(logger, hwnd)
        texts = _texts(results)
        if _hit(texts, BLANK_CLOSE_TEXTS):
            _click_frac(logger, rect, blank_frac)
            logger.info("%s 出现「点击空白」提示（连点 %d 次后），点空白关闭", LOG_TAG, clicks)
            return True, f"结算提示已关闭（连点 {clicks} 次）", results
        if stall >= 1:
            option = _find_option(results, rect, option_words)
            if option is not None:
                _click_screen(logger, option["center"])
                logger.info("%s 选项出现，点第一个候选：%s", LOG_TAG, option.get("text"))
                return True, "选项已选中", results
        _click_frac(logger, rect, (0.5, 0.5))
        clicks += 1
        if not _sleep(stop_check, interval):
            return False, "用户停止", results
        after = _ocr(logger, hwnd)
        after_texts = _texts(after)
        results = after
        if _hit(after_texts, BLANK_CLOSE_TEXTS):
            _click_frac(logger, rect, blank_frac)
            logger.info("%s 点击后出现「点击空白」提示，点空白关闭", LOG_TAG)
            return True, f"结算提示已关闭（连点 {clicks} 次）", results
        if after_texts == texts:
            stall += 1
            if stall >= STALL_LIMIT:
                option = _find_option(after, rect, option_words)
                if option is not None:
                    _click_screen(logger, option["center"])
                    logger.info("%s 画面停在选择态，点第一个候选：%s", LOG_TAG, option.get("text"))
                    return True, "选项已选中（画面停顿后）", results
                return False, (
                    f"画面连续 {stall} 次点击无变化且找不到选项，"
                    "判定卡在对话推进（既无选项也无「点击空白」提示）"
                ), results
        else:
            stall = 0
    return False, (
        f"连点达到最大点击数 {max_clicks} 仍未出现选项或「点击空白」提示（无界连点已熔断）"
    ), results


def _dismiss_popups(logger, hwnd, stop_check, rounds: int = 2) -> List[Dict]:
    """关掉「恭喜获得」这类领奖浮层：点空白，最多 rounds 轮。"""
    results: List[Dict] = []
    for _ in range(max(0, rounds)):
        if _stopped(stop_check):
            break
        results = _ocr(logger, hwnd)
        texts = _texts(results)
        if not (_hit(texts, REWARD_POPUP_TEXTS) or _hit(texts, BLANK_CLOSE_TEXTS)):
            break
        rect = _rect(hwnd)
        if not rect:
            break
        _click_frac(logger, rect, DEFAULT_BLANK_POINT_FRAC)
        logger.info("%s 关闭领奖浮层", LOG_TAG)
        _sleep(stop_check, _ACTION_COOLDOWN_SEC)
    return results


def _claim_youli_rewards(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """游历页右下「奖励领取」（行囊设置旁边）→ 关掉到手浮层。"""
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    # 结算卡关掉后一般已回游历页；不在就 ESC 一次再判。
    results = _ocr(logger, hwnd)
    if not _is_youli_page(results):
        _press_escape(logger)
        _sleep(stop_check, _ACTION_COOLDOWN_SEC)
        ok, results = _wait_page(logger, hwnd, _is_youli_page, stop_check, timeout)
        if not ok:
            return False, f"领取奖励前 {timeout:.0f}s 内未回到游历页", results
    item = _find_point(results, YOULI_CLAIM_TEXTS, rect, REWARD_CLAIM_REGION_FRAC)
    if item is None:
        # 区域限定没命中时退回整页找，但必须先确认是游历页（避免点到别处的「领取」）。
        item = _find_point(results, YOULI_CLAIM_TEXTS, rect)
    if item is None:
        return True, "游历页未见「奖励领取」（可能今日已领）", results
    logger.info("%s 点「奖励领取」@ %s", LOG_TAG, item.get("center"))
    _click_screen(logger, item["center"])
    _sleep(stop_check, _ACTION_COOLDOWN_SEC)
    results = _dismiss_popups(logger, hwnd, stop_check)
    return True, "游历奖励已领取", results


def _switch_to_town(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """游历页左下「小镇」页签 → 小镇页（F2 收菜）。"""
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    results = _ocr(logger, hwnd)
    if _is_town_page(results):
        return True, "已在小镇", results
    item = _find_point(results, TOWN_TAB_TEXTS, rect, TOWN_TAB_REGION_FRAC)
    if item is None:
        item = _find_point(results, TOWN_TAB_TEXTS, rect)
    if item is None:
        return False, "未找到左下「小镇」页签", results
    logger.info("%s 切换「小镇」@ %s", LOG_TAG, item.get("center"))
    _click_screen(logger, item["center"])
    _sleep(stop_check, _ACTION_COOLDOWN_SEC)
    ok, results = _wait_page(logger, hwnd, _is_town_page, stop_check, timeout)
    if not ok:
        return False, f"点「小镇」后 {timeout:.0f}s 内未进入小镇页", results
    return True, "已进入小镇", results


def _claim_town_harvest(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """小镇 F2 收菜：优先点右上「点击领取」（按钮文案自带 F2），没有就按 F2 键。"""
    results = _ocr(logger, hwnd)
    item = _find_point(results, TOWN_CLAIM_TEXTS, rect, TOWN_CLAIM_REGION_FRAC)
    if item is None:
        item = _find_point(results, TOWN_CLAIM_TEXTS, rect)
    if item is not None:
        logger.info("%s 点「点击领取」@ %s", LOG_TAG, item.get("center"))
        _click_screen(logger, item["center"])
    else:
        logger.info("%s 未见「点击领取」按钮，改按 F2 收菜", LOG_TAG)
        _press_key(logger, "f2")
    _sleep(stop_check, _ACTION_COOLDOWN_SEC)
    results = _dismiss_popups(logger, hwnd, stop_check)
    return True, "小镇收菜完成", results


def _back_to_main_world(logger, hwnd, stop_check) -> Tuple[bool, str, List[Dict]]:
    """ESC 退回大世界；以 HUD 锚点为准（ESC 在小镇里可能只退一层）。"""
    results = _ocr(logger, hwnd)
    prev_sig = tuple(_texts(results))
    for attempt in range(1, ESC_RETRY_LIMIT + 1):
        if _stopped(stop_check):
            return False, "用户停止", results
        if _is_main_world(results):
            return True, "已回大世界", results
        _press_escape(logger)
        if not _sleep(stop_check, _ACTION_COOLDOWN_SEC):
            return False, "用户停止", results
        results = _ocr(logger, hwnd)
        if _is_main_world(results):
            return True, f"ESC {attempt} 次回到大世界", results
        sig = tuple(_texts(results))
        if sig == prev_sig and attempt >= 2:
            return False, f"ESC {attempt} 次画面未变化（仍不在大世界）", results
        prev_sig = sig
    return False, f"ESC {ESC_RETRY_LIMIT} 次仍未回到大世界", results


# ── 入口 ────────────────────────────────────────────────────────────────────

def load_daily_step(logger: Optional[logging.Logger] = None) -> Optional[dict]:
    """取 flow_configs.json 里 `NSHM_DAILY` 的 `nshm_youli` 步骤参数。

    返回 None 表示**流程没配 / `enabled: false` / 没有该步骤**，调用方据此跳过
    游历并留痕——别把它当失败（缺配置不该把同一次任务里的战令收益也判红）。

    为什么复用流程配置、不在 app 配置里另开一套参数：`marker_templates`、
    `marker_point_fracs`、`skip_town`、步骤级 `timeout_sec` 这些是用户按实机帧
    调出来的，手动跑 NSHM_DAILY 与一条龙里串跑必须读同一份，否则「流程运行器里
    调好了、进批次又漂了」。走 `_load_flow_config` 还能一并拿到 runner 的路径
    归一化（模板路径 → 绝对路径），与 run_flow 解析出来的口径一致。
    """
    try:
        from .foreground_flow_runner import _load_flow_config

        cfg = _load_flow_config(FLOW_KEY) or {}
    except Exception as exc:  # noqa: BLE001 - 配置读不出来按「未配置」跳过，绝不炸任务
        if logger is not None:
            logger.warning("%s 读取流程配置 %s 失败: %s", LOG_TAG, FLOW_KEY, exc)
        return None
    if not cfg or cfg.get("enabled", True) is False:
        return None
    for step in cfg.get("steps") or []:
        if isinstance(step, dict) and str(step.get("action") or "") == DAILY_ACTION:
            return dict(step)
    return None


def run_youli_daily(
    logger: logging.Logger,
    hwnd: int,
    step: Optional[dict] = None,
    *,
    scales=None,
    confidences=None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """逆水寒「日课 → 游历」日常：主世界 → 青崖书 → 游历页 → 任务 → 领奖 → 小镇收菜 → 回大世界。

    返回 (是否成功, 说明)。任一步失败都如实返回失败原因（不静默跳过、不写成成功），
    并把当帧 OCR 落到 flow_failures 供 `tools/flow_failure_report.py` 聚合。
    """
    step = dict(step or {})
    try:
        timeout = max(30.0, float(step.get("timeout_sec") or DEFAULT_TIMEOUT_SEC))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SEC
    deadline = time.time() + timeout

    rect = _rect(hwnd)
    if not rect:
        return False, "窗口区域取不到（最小化/句柄失效），无法开始游历"

    if _stopped(stop_check):
        return False, "用户停止"

    ok, detail, results = _ensure_main_world(logger, hwnd, stop_check)
    if not ok:
        _record_failure(logger, hwnd, "定位主世界", detail, results)
        return False, f"起点不是可识别的界面：{detail}"
    logger.info("%s %s", LOG_TAG, detail)

    ok, detail, results = _open_qingyashu(logger, hwnd, step, stop_check, rect)
    if not ok:
        _record_failure(logger, hwnd, "打开青崖书", detail, results)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    ok, detail, results = _open_youli_page(logger, hwnd, step, stop_check, rect)
    if not ok:
        _record_failure(logger, hwnd, "进入游历", detail, results)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    ok, detail, results = _open_task_card(
        logger, hwnd, step, scales, confidences, stop_check, rect)
    if not ok:
        _record_failure(logger, hwnd, "打开任务", detail, results)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    # 任务卡上的「前往」（短串 + 排除「前往航海」这类常驻页签词）
    go = _task_card_go_item(results)
    if go is None:
        results = _ocr(logger, hwnd)
        go = _task_card_go_item(results)
    if go is None:
        _record_failure(logger, hwnd, "点前往", "任务卡上未找到「前往」", results)
        return False, "任务卡上未找到「前往」"
    logger.info("%s 点「前往」@ %s", LOG_TAG, go.get("center"))
    _click_screen(logger, go["center"])
    if not _sleep(stop_check, _ACTION_COOLDOWN_SEC * 2):
        return False, "用户停止"

    ok, detail, results = _advance_dialogue(logger, hwnd, step, stop_check, rect, deadline)
    if not ok:
        _record_failure(logger, hwnd, "对话推进", detail, results)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    ok, detail, results = _claim_youli_rewards(logger, hwnd, step, stop_check, rect)
    if not ok:
        _record_failure(logger, hwnd, "领取游历奖励", detail, results)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    if bool(step.get("skip_town", False)):
        town_detail = "按配置跳过小镇收菜"
    else:
        ok, detail, results = _switch_to_town(logger, hwnd, step, stop_check, rect)
        if not ok:
            _record_failure(logger, hwnd, "切小镇", detail, results)
            return False, detail
        logger.info("%s %s", LOG_TAG, detail)
        ok, detail, results = _claim_town_harvest(logger, hwnd, step, stop_check, rect)
        if not ok:
            _record_failure(logger, hwnd, "小镇收菜", detail, results)
            return False, detail
        town_detail = detail
        logger.info("%s %s", LOG_TAG, detail)

    ok, detail, results = _back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        _record_failure(logger, hwnd, "回大世界", detail, results)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    return True, f"游历完成：{town_detail}"
