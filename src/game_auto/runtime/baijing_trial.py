"""白荆回廊「角色试玩（试玩关卡）」周期活动（2026-11-19 截图实测接入）。

入口链（11-19 截图 ref_baijing_trial_20261119.png 实证页面本体）：
  主界面「活动中心」→ 活动页左列「试玩关卡」→ 试玩页（右侧角色缩略图条，
  NEW 徽标 y≈0.233；页面双证据「开始试玩」+「体验角色完成关卡领取奖励」）。
战斗链复用拟合回归（实测口径「点进去就是正常的编队战斗页面」）：
  开始试玩 → 编队页「作战开始」→ 布阵页「开始战斗」→ 挂机 → 结算点空白
  → 回试玩页（结算签出现前可能有「新物品已存入」领奖弹窗）。
周期：11-19 定案「每14天刷新」——由 `baijing_flow._maybe_run_trial_periodic`
按 meta 日期门控（TRIAL_CYCLE_DAYS）。

⚠ v1 边界（未实机验证，首次实跑后按取证帧校正）：
  - 槽位 5 个、坐标由 1919x1079 截图量取；多于 5 个角色需要滚动，v1 不处理。
  - 「已完成/已领取」状态 UI 未取证：页面不满足双证据（或槽位点开不在试玩页）
    一律跳过该槽位，绝不盲点；整链在意外页面停下并留取证图。
  - 「获取同调者」是抽卡入口，任何情况下都不点（FORBIDDEN_TEXTS 防呆）。
  - 结算页判据：拟合是「作战完成 + 达成波次」，试玩（目标制单场）打赢落的是
    另一族「任务完成」结算面板——2026-12-07 #689 取证帧已补登记
    （TRIAL_RESULT_MARKERS 双证据，见下），退场策略点空白优先、无效按 ESC
    （#522 同族实证），退到哪页交下一轮判页。
  - 2026-12-08 #704：点「作战开始」加载完还可能弹**特性**介绍弹窗（角色名+
    职业名+定位标签+特性句，右上图标 X 在左半屏 0.404,0.287）——与 #664 的
    **技能**介绍浮层是同族姊妹弹窗但文案与 X 位置都不同（帧里没有「异核技能」
    四连字，旧判据不认、技能浮层关闭 0 次，空等到 20s 超时）。判据与场景
    登记表同源（TRAIT_INTRO_* 定义在 baijing_scene），同样点右上 X 关闭；
    每日流程场景恢复也已登记同一弹窗（baijing_scene 角色特性介绍弹窗规则）。
  - 2026-12-06 #675：战斗是「技能同调」教学关，游戏会中途强制暂停等玩家操作
    （14 天连败真因）；挂机循环已改为检测暂停态后按画面两条指令依次处理——
    先点「点击空白继续」关掉教学浮层，再点右下角「继续」恢复战斗；

页面判定遵守 04 分篇「页面判定铁律」：每页 ≥2 专属标记，登记表见
tests/suite_page_judgement_policy.py，文本快照+截图矩阵见
tests/suite_baijing_trial_20261119.py。
"""

from __future__ import annotations

import datetime as _dt
import logging
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .baijing_common import _ocr_best_match, _pyautogui_click_guarded, _window_region
from .baijing_fitting import (
    BATTLE_START_MAX_ATTEMPTS,
    BATTLE_TIMEOUT_SEC,
    BATTLE_VERIFY_DELAY_SEC,
    WAIT_TEAM,
    _click,
    _dismiss_item_popup,
    _has,
    _is_battle_page,
    _is_deploy_page,
    _is_item_popup_page,
    _is_main_page,
    _is_result_page,
    _is_reward_page,
    _is_team_page,
    _ocr,
    _stopped,
    _wait_deploy_settled,
    _wait_page,
    P_BATTLE_START,
    P_RESULT_CONTINUE,
    P_REWARD_CONTINUE,
    P_TEAM_START,
)


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

LOGGER = logging.getLogger("GameAutomation")
LOG_TAG = "[白荆回廊·角色试玩]"

MIN_CONF = 0.5

# 活动页（活动中心 hub）左列菜单专属标记；「联合训练场」故意不收——外勤页
# 同词会串（04 分篇页面判定铁律）。trial 页也带这组左列，必须先判 trial。
HUB_MARKERS = ("荣耀巡航", "叶脉联结", "分进合击战", "成长投资", "新手教学", "烙痕限时满级")
TRIAL_MARKERS = ("开始试玩", "体验角色完成关卡领取奖励")
FORBIDDEN_TEXTS = ("获取同调者",)   # 抽卡入口，绝不点

# ── 1080p 基准坐标 → 窗口比例（2026-11-19 截图 1919x1079 量取）──────
P_MAIN_ACTIVITY = "活动中心"                     # 主界面底栏，OCR 定位
P_TRIAL_TAB = (0.092, 0.672)                     # 左列「试玩关卡」
P_BACK = (0.101, 0.047)                          # 左上角「返回」
P_START_TRIAL = (0.849, 0.788)                   # 「开始试玩」按钮（OCR 优先，比例兜底）
SLOT_POINTS = tuple(                            # 角色缩略图条 5 槽（NEW 徽标下方）
    (x, 0.310) for x in (0.674, 0.738, 0.798, 0.861, 0.924)
)
# OCR 区域（窗口比例，x0,y0,x1,y1）——全窗 OCR 后按区域过滤，不做裁剪再识别
# （04 分篇教训）。必须与 _abs_region 及其它白荆模块的约定一致：11-25 #505 /
# 11-27 / 11-28 #536 角色试玩「打开活动中心」三连挂，就是这里曾按 (x,y,宽,高)
# 写、被 _abs_region 当 (x0,y0,x1,y1) 解释算出零面积区域，把 1.00 置信度的
# 「活动中心」候选全滤掉（该步无比例兜底 → 每跑必失败）。
REGION_ACTIVITY_BTN = (0.55, 0.86, 1.00, 1.00)
REGION_TRIAL_TAB = (0.00, 0.55, 0.22, 0.72)
REGION_START_BTN = (0.72, 0.72, 1.00, 0.86)
REGION_CHAR_NAME = (0.60, 0.48, 0.95, 0.60)

# 2026-12-06 #675 暂停挂机修复：角色试玩是「技能同调」教学关，游戏会强制暂停
# 战斗弹教学（「点击空白继续」/「点击右下角按钮，或使用技能指令继续战斗」），
# 纯等待永远等不到结算——12-06 17:35→17:42 挂机 7 分钟全程停在暂停页超时
# （14 天连败真因；页面=unknown 还有旧 _is_battle_page 只认波次制「当前波次」、
# 目标制 HUD「击败所有敌人」不匹配的成分，已在 baijing_fitting 补登记）。
# 检测到暂停态就按画面给的两条指令依次处理：先点「点击空白继续」关掉教学
# 浮层（浮层会吞掉按钮点击），再点右下角「继续」恢复战斗；OCR 定位 + 比例
# 兜底，各自冷却防连点；坐标量自 12-06 失败帧
# flow_failures/20261206_174236_BaiJingTrial_挂机结算.jpg。
PAUSE_MARKERS = ("暂停中", "PAUSE", "技能同调")
REGION_RESUME = (0.70, 0.78, 1.00, 1.00)     # 右下角「继续」按钮（带 C 快捷键）
P_RESUME = (0.947, 0.892)
RESUME_COOLDOWN_SEC = 6.0

# 2026-12-06 #675 补：第 13 号 OCR「点击空白继续」——这是「技能同调」教学浮层
# 自己的提示（画面上写着「点击空白继续」，指示点空白处关掉浮层），不是战斗
# 继续键。它在浮层下方 (614,760)@1920x1080（比例 0.320,0.703），与右下角
# 「继续」键 (1819,963)（比例 0.947,0.892）是两个不同的东西。
# 只点右下角「继续」不够：教学浮层在时它会吞掉那次点击，战斗依然卡在暂停页。
# 故先按浮层提示点空白关掉浮层，再点「继续」恢复战斗，两步各自冷却。
TUTORIAL_DISMISS_MARKERS = ("点击空白继续",)
REGION_TUTORIAL_DISMISS = (0.20, 0.60, 0.55, 0.78)   # 「点击空白继续」提示行
P_TUTORIAL_DISMISS = (0.320, 0.703)
TUTORIAL_DISMISS_COOLDOWN_SEC = 3.0

# ── 2026-12-07 #689 结算页补登记：试玩打赢落「任务完成」结算面板 ──────────
# 拟合结算文案是「作战完成 + 达成波次」；试玩打赢落的是另一族结算面板：
# 标题「任务完成」+「获得战利品」区块（当帧另有 关卡目标/守卫战术终端/
# 击败所有敌人/执行官等级/暂停，取证
# flow_failures/20261207_110006_BaiJingTrial_挂机结算.jpg）。当帧 OCR 三条
# 战斗证据恰好凑齐——「守卫战术终端」含 BATTLE_MARKER「战术终端」、
# 「击败所有敌人」是目标词、「暂停」是 HUD 标记——旧判据把结算面板整段
# 误判成 battle，挂机循环从 10:54:35 起页面恒为 battle，一直空等到 420s
# 超时判「未结算」。双证据：标题 AND 战利品区块，缺一不判；判页必须排在
# battle 之前（TRIAL_PAGE_CHECKS 首位），否则被 _is_battle_page 抢走。
TRIAL_RESULT_MARKERS = ("任务完成", "获得战利品")

WAIT_HUB = 10.0
WAIT_TRIAL = 12.0
WAIT_BACK_TRIAL = 25.0
SLOT_SETTLE_SEC = 0.8
BATTLE_HEARTBEAT_SEC = 20
CLEANUP_MAIN_ATTEMPTS = 2

# 2026-12-06 死窗口止损：等待循环里窗口连续 N 轮不可用即中止，不再空等到超时。
# 起因：角色试玩挂机中游戏窗口被关/最小化还原失败，OCR 防护层按 2026-10-17
# 铁律拒回退全屏、每轮返回空帧（设计正确），循环却把空帧当 unknown 继续
# 「挂机中…」傻等 BATTLE_TIMEOUT_SEC=420s 才超时。run_flow 的
# window_dead_timeout_sec 只罩得住步骤匹配循环，试玩链是单步内长循环、
# 绕过 run_flow，必须自己看窗口还活着没。最小化不误伤：OCR 防护层会自动
# SW_RESTORE，还原成功下一轮即恢复可用（streak 清零）。
WINDOW_DEAD_ABORT_STREAK = 3

TRIAL_CYCLE_DAYS = 14
TRIAL_META_KEY = "periodic_flow:BAIJING_TRIAL"


def _texts(items: Sequence[Dict]) -> List[str]:
    return [
        str(it.get("text") or "")
        for it in (items or [])
        if float(it.get("confidence") or 0) >= MIN_CONF
    ]


def _is_trial_page(items) -> bool:
    """试玩页：「开始试玩」按钮 AND「体验角色完成关卡领取奖励」正文（双证据）。"""
    texts = _texts(items)
    return _has(texts, TRIAL_MARKERS[0]) and _has(texts, TRIAL_MARKERS[1])


def _is_hub_page(items) -> bool:
    """活动中心 hub 页：左列菜单专属标记 ≥3，且不是试玩页本体。"""
    if _is_trial_page(items):
        return False
    texts = _texts(items)
    return sum(1 for m in HUB_MARKERS if _has(texts, m)) >= 3


# ── 角色技能介绍浮层（2026-12-05 #664 补登记）────────────────────────
# 点「作战开始」后加载 100% 时，游戏先弹该试玩角色的技能介绍浮层（半透明面板 +
# 右上图标 X，背景是战斗地图）。旧流程只认 deploy/battle，20s 后判「未进布阵/
# 战斗（unknown）」直接失败（#664；12-04 #646 同因）。判据与场景登记表同源
# （SKILL_INTRO_MARKERS 定义在 baijing_scene，这里是延迟导入避免成环）。
def _skill_intro_markers():
    from .baijing_scene import SKILL_INTRO_MARKERS

    return SKILL_INTRO_MARKERS


def _is_skill_intro_page(items) -> bool:
    """角色技能介绍浮层 =「异核技能」AND（「主动技能」或「自动技能」）双证据。"""
    texts = _texts(items)
    main, *aux = _skill_intro_markers()
    return _has(texts, main) and any(_has(texts, m) for m in aux)


def _close_skill_intro(logger: logging.Logger, hwnd) -> None:
    """点掉角色技能介绍浮层（复用场景登记表的 X 定位，避免两套坐标）。"""
    try:
        from .baijing_scene import _click_skill_intro_close

        _click_skill_intro_close(logger, hwnd)
    except Exception as exc:  # noqa: BLE001 - 关浮层失败不能拖垮试玩链
        logger.debug('%s 关闭技能介绍浮层异常（已忽略）: %s', LOG_TAG, exc)


# 角色特性介绍弹窗（2026-12-08 #704 补登记）：#664 技能浮层的姊妹弹窗，判据
# 与 X 坐标同源登记表（TRAIT_INTRO_* 定义在 baijing_scene，延迟导入避免成环）。
def _is_trait_intro_page(items) -> bool:
    """特性介绍弹窗 = 职业名 + 特性机制词 ≥1，排除词（编队/试玩/技能浮层）让路。"""
    try:
        from .baijing_scene import _trait_intro_hit

        return _trait_intro_hit(None, None, list(items or [])) is not None
    except Exception:  # noqa: BLE001 - 判据失败按不命中处理
        return False


def _close_trait_intro(logger: logging.Logger, hwnd) -> None:
    """点掉角色特性介绍弹窗（复用场景登记表的 X 定位，避免两套坐标）。"""
    try:
        from .baijing_scene import _click_trait_intro_close

        _click_trait_intro_close(logger, hwnd)
    except Exception as exc:  # noqa: BLE001 - 关弹窗失败不能拖垮试玩链
        logger.debug('%s 关闭特性介绍弹窗异常（已忽略）: %s', LOG_TAG, exc)


def _is_trial_result_page(items) -> bool:
    """试玩结算面板（2026-12-07 #689）：「任务完成」AND「获得战利品」双证据。"""
    texts = _texts(items)
    return _has(texts, TRIAL_RESULT_MARKERS[0]) and _has(texts, TRIAL_RESULT_MARKERS[1])


def _press_esc_dismiss(logger: logging.Logger, hwnd) -> None:
    """结算面板退场 ESC（聚焦游戏窗口后按键）。

    #522 实证这族结算页点中心无效（只能翻标签），ESC 一次即离开。
    """
    try:
        import pyautogui

        from .baijing_core import _focus_game_window

        _focus_game_window(logger, hwnd)
        pyautogui.press("escape")
        logger.info('%s 结算面板点空白无效，按 ESC 退关（#522 同族实证）', LOG_TAG)
    except Exception as exc:  # noqa: BLE001 - 退场失败不拖垮等待循环
        logger.debug('%s ESC 退关异常（已忽略）: %s', LOG_TAG, exc)


def _dismiss_trial_result(logger: logging.Logger, hwnd, attempt: int) -> bool:
    """#689 结算面板退场：奇数次点空白（拟合同款），偶数次按 ESC。"""
    if attempt % 2 == 1:
        return bool(_click(logger, hwnd, P_RESULT_CONTINUE, "结算页点空白"))
    _press_esc_dismiss(logger, hwnd)
    return True


TRIAL_PAGE_CHECKS = (
    # #689 结算面板帧内带 战术终端/击败所有敌人/暂停 三条战斗证据，
    # 必须排在 battle 之前，否则被 _is_battle_page 抢走（12-07 实况）。
    ("trial_result", _is_trial_result_page),
    ("skill_intro", _is_skill_intro_page),
    # #704 特性介绍弹窗紧随技能浮层：同族 UI，排除词保证两族互斥，
    # 且必须排在 battle/deploy/team 之前（弹窗叠在战斗地图上，帧里若
    # 恰好有 HUD 词会被战斗判据抢走——同 #689 教训）。
    ("trait_intro", _is_trait_intro_page),
    ("item_popup", _is_item_popup_page),
    ("reward", _is_reward_page),
    ("result", _is_result_page),
    ("battle", _is_battle_page),
    ("deploy", _is_deploy_page),
    ("team", _is_team_page),
    ("trial", _is_trial_page),
    ("hub", _is_hub_page),
    ("main", _is_main_page),
)


def classify_trial_page(items) -> str:
    """互斥分类：试玩链各页越具体越先判，unknown 绝不盲点。"""
    for name, fn in TRIAL_PAGE_CHECKS:
        if fn(items):
            return name
    return "unknown"


def _trial_page_now(logger: logging.Logger, hwnd) -> Tuple[str, List[Dict]]:
    items = _ocr(logger, hwnd)
    return classify_trial_page(items), items


def _window_unusable(hwnd) -> bool:
    """窗口句柄失效/最小化/零尺寸 → 本轮 OCR 必被防护层拒掉（返回空帧）。

    与 ocr_click_tester._ensure_window_region 同判据口径：句柄死、最小化、
    GetWindowRect 拿不到非零矩形都算不可用；异常一律按不可用（宁可止损，
    交给周期门控下批重试，绝不空转烧超时）。
    """
    try:
        import win32gui

        if not hwnd or not win32gui.IsWindow(hwnd):
            return True
        if win32gui.IsIconic(hwnd):
            return True
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        return (right - left) <= 0 or (bottom - top) <= 0
    except Exception:
        return True


def _abort_dead_window(logger: logging.Logger, hwnd) -> str:
    """死窗口止损：打 ERROR 并返回哨兵页名，等待循环立即退出（不等超时）。"""
    logger.error(
        '%s ❌ 游戏窗口已关闭/最小化且无法还原（HWND=%s），中止等待（不再空等到超时；窗口恢复后下批按周期门控重跑）', LOG_TAG, hwnd
    )
    return "dead_window"


def _wait_trial_page(
    logger: logging.Logger,
    hwnd,
    want: str,
    timeout: float,
    stop_check: Optional[Callable[[], bool]],
    also_ok: Sequence[str] = (),
) -> Tuple[bool, str, List[Dict]]:
    deadline = time.time() + max(1.0, float(timeout))
    last_page, last_items = "unknown", []
    dead_streak = 0
    while time.time() < deadline:
        if _stopped(stop_check):
            return False, "stopped", last_items
        if _window_unusable(hwnd):
            dead_streak += 1
            if dead_streak >= WINDOW_DEAD_ABORT_STREAK:
                return False, _abort_dead_window(logger, hwnd), last_items
        else:
            dead_streak = 0
        page, items = _trial_page_now(logger, hwnd)
        last_page, last_items = page, items
        if page == want or page in also_ok:
            return True, page, items
        if not _sleep(1.0, stop_check):
            return (False, 'stopped', last_items)
    logger.warning('%s 等「%s」超时 %.0fs，停在「%s」', LOG_TAG, want, timeout, last_page)
    return False, last_page, last_items


def _record_failure(logger: logging.Logger, hwnd, step: str, detail: str, items) -> None:
    try:
        from .flow_diagnostics import record_failure

        record_failure(
            logger,
            flow_key="BaiJingTrial",
            step=step,
            error=detail,
            hwnd=hwnd,
            game_key="baijing",
            save_image=bool(hwnd),
            ocr_results=items,
            extra={"kind": "baijing_trial_periodic"},
        )
    except Exception as exc:  # noqa: BLE001 - 取证失败不能拖垮主流程
        logger.debug('%s 失败取证写入失败（已忽略）: %s', LOG_TAG, exc)


def _fail(logger, hwnd, step, detail, items, out):
    logger.error('%s %s: %s', LOG_TAG, step, detail)
    _record_failure(logger, hwnd, step, detail, items)
    out.update(ok=False, detail=f"{step}: {detail}", step=step)
    return out


def _ocr_click(
    logger: logging.Logger,
    hwnd,
    keyword: str,
    label: str,
    frac_region: Tuple[float, float, float, float],
    fallback: Optional[Tuple[float, float]] = None,
) -> bool:
    """OCR 定位点击（区域限定），未命中走比例兜底；FORBIDDEN 入口直接拒点。"""
    if keyword in FORBIDDEN_TEXTS:
        logger.error('%s 拒点抽卡入口「%s」', LOG_TAG, keyword)
        return False
    hit = _ocr_best_match(logger, [keyword], hwnd, frac_region=frac_region,
                          min_conf=MIN_CONF, exclude=FORBIDDEN_TEXTS)
    if hit and hit.get("center"):
        _pyautogui_click_guarded(*hit["center"])
        logger.info('%s 点击%s「%s」@ %s', LOG_TAG, label, hit.get('text'), hit['center'])
        return True
    if fallback is not None:
        return bool(_click(logger, hwnd, fallback, label))
    logger.warning('%s OCR 未命中%s「%s」（区域 %s），不盲点', LOG_TAG, label, keyword, frac_region)
    return False


def _read_char_name(logger: logging.Logger, hwnd, items) -> str:
    """读试玩页右侧角色名（仅用于日志/汇总，读不到返回空串）。"""
    region = _window_region(hwnd)
    if not region:
        return ""
    left, top, width, height = region
    rx0, ry0, rx1, ry1 = REGION_CHAR_NAME
    best = ""
    best_conf = 0.0
    for it in items or []:
        conf = float(it.get("confidence") or 0)
        if conf < MIN_CONF or not it.get("center"):
            continue
        fx = (it["center"][0] - left) / width if width else -1.0
        fy = (it["center"][1] - top) / height if height else -1.0
        if rx0 <= fx <= rx1 and ry0 <= fy <= ry1 and conf > best_conf:
            best, best_conf = str(it.get("text") or ""), conf
    return best


def _start_battle_flexible(
    logger: logging.Logger, hwnd, stop_check: Optional[Callable[[], bool]]
) -> Tuple[bool, str, List[Dict], int]:
    """布阵页 → 开打：稳定等待 → 点击 → 延迟复核；判据「进战斗/结算或已离开布阵」。

    与拟合 `_start_battle_with_retry` 同源；额外接受「布阵页已离开」（11-13 #283
    口径：部分战斗页对 OCR 是盲页，不能只认 battle 页特征）。
    """
    if not _wait_deploy_settled(logger, hwnd, stop_check):
        return False, "stopped", [], 0
    last_page, last_items = "deploy", []
    for attempt in range(1, BATTLE_START_MAX_ATTEMPTS + 1):
        if _stopped(stop_check):
            return False, "stopped", last_items, attempt - 1
        if not _click(logger, hwnd, P_BATTLE_START, "开始战斗"):
            return False, last_page, last_items, attempt
        if not _sleep(BATTLE_VERIFY_DELAY_SEC, stop_check):
            return (False, 'stopped', last_items, attempt - 1)
        page, items = _trial_page_now(logger, hwnd)
        last_page, last_items = page, items
        if page in ("battle", "result") or page not in ("team", "deploy"):
            logger.info('%s 开始战斗第 %s 次点击生效（页面=%s）', LOG_TAG, attempt, page)
            return True, page, items, attempt
        logger.warning(
            '%s 开始战斗第 %s/%s 次点击后仍停在「%s」%s',
            LOG_TAG,
            attempt,
            BATTLE_START_MAX_ATTEMPTS,
            page,
            '，准备补点' if attempt < BATTLE_START_MAX_ATTEMPTS else '',
        )
    return False, last_page, last_items, BATTLE_START_MAX_ATTEMPTS


def _wait_battle_settled(
    logger: logging.Logger,
    hwnd,
    stop_check: Optional[Callable[[], bool]],
    timeout: float = BATTLE_TIMEOUT_SEC,
) -> Tuple[bool, str, List[Dict]]:
    """挂机等到结算/领奖弹窗；战斗页出现过之后再回试玩页也按已结算处理。

    2026-12-06 #675：检测到暂停态（暂停中/PAUSE/技能同调教学）按画面给的
    两条指令依次处理——先点第 13 号「点击空白继续」关掉教学浮层，再点右下角
    「继续」恢复战斗——不再对强制暂停的教学关空等超时。
    """
    deadline = time.time() + timeout
    seen_battle = False
    last_heartbeat = 0.0
    last_page, last_items = "unknown", []
    dead_streak = 0
    last_resume = 0.0
    last_dismiss = 0.0
    while time.time() < deadline:
        if _stopped(stop_check):
            return False, "stopped", last_items
        if _window_unusable(hwnd):
            dead_streak += 1
            if dead_streak >= WINDOW_DEAD_ABORT_STREAK:
                return False, _abort_dead_window(logger, hwnd), last_items
        else:
            dead_streak = 0
        page, items = _trial_page_now(logger, hwnd)
        last_page, last_items = page, items
        if page in ("trial_result", "result", "reward", "item_popup"):
            return True, page, items
        if page == "battle":
            seen_battle = True
            texts = _texts(items)
            if any(_has(texts, m) for m in PAUSE_MARKERS):
                # 2026-12-06 #675：教学关被游戏强制暂停等玩家操作，纯等待等不到
                # 结算。画面给了两条指令，要按顺序都走：
                #   ① 第 13 号「点击空白继续」= 关掉「技能同调」教学浮层；
                #      浮层在时会吞掉按钮点击，只点「继续」战斗照样卡住。
                #   ② 右下角「继续」= 恢复战斗（游戏提示「点击右下角按钮，或
                #      使用技能指令继续战斗」）。
                tutorial_up = any(_has(texts, m) for m in TUTORIAL_DISMISS_MARKERS)
                if tutorial_up:
                    # 浮层提示在场：先关浮层，且本轮**不**点「继续」——
                    # 浮层会吞掉按钮点击，点了也白点（12-06 当帧实锤）。
                    if (
                        time.time() - last_dismiss >= TUTORIAL_DISMISS_COOLDOWN_SEC
                        and _ocr_click(logger, hwnd, "点击空白继续", "关闭技能同调教学浮层",
                                       REGION_TUTORIAL_DISMISS,
                                       fallback=P_TUTORIAL_DISMISS)
                    ):
                        last_dismiss = time.time()
                    continue
                if time.time() - last_resume >= RESUME_COOLDOWN_SEC and _ocr_click(logger, hwnd, "继续", "战斗暂停继续",
                              REGION_RESUME, fallback=P_RESUME):
                    last_resume = time.time()
        elif page == "trial" and seen_battle:
            logger.info('%s 战斗结束直接回到试玩页（未见结算页）', LOG_TAG)
            return True, "trial", items
        now = time.time()
        if now - last_heartbeat >= BATTLE_HEARTBEAT_SEC:
            logger.info('%s 挂机中… 页面=%s', LOG_TAG, page)
            last_heartbeat = now
        if not _sleep(1.0, stop_check):
            return (False, 'stopped', last_items)
    return False, last_page, last_items


def _back_to_trial_page(  # noqa: C901
    logger: logging.Logger,
    hwnd,
    page: str,
    items,
    stop_check: Optional[Callable[[], bool]],
) -> Tuple[bool, str, List[Dict]]:
    """结算页/领奖弹窗 → 回到试玩页；可能有 结算→领奖→试玩 多段过场。

    #689 试玩结算面板（trial_result）退场：第 1 次点空白（拟合同款），
    仍在本页第 2 次改按 ESC（#522 实证点中心无效、ESC 一次即出），退到
    哪页交给下一轮判页；若退成 领奖弹窗/物品浮层，循环里按既有分支接着处理。
    """
    if page == "trial":
        return True, page, items
    result_attempts = 0
    if page == "trial_result":
        result_attempts += 1
        if not _dismiss_trial_result(logger, hwnd, result_attempts):
            return False, page, items
    elif page == "result":
        if not _click(logger, hwnd, P_RESULT_CONTINUE, "结算页点空白"):
            return False, page, items
    elif page == "reward":
        if not _click(logger, hwnd, P_REWARD_CONTINUE, "点击屏幕继续"):
            return False, page, items
    elif page == "item_popup":
        _dismiss_item_popup(logger, hwnd)
    deadline = time.time() + WAIT_BACK_TRIAL
    last_page, last_items = page, items
    dead_streak = 0
    while time.time() < deadline:
        if _stopped(stop_check):
            return False, "stopped", last_items
        if _window_unusable(hwnd):
            dead_streak += 1
            if dead_streak >= WINDOW_DEAD_ABORT_STREAK:
                return False, _abort_dead_window(logger, hwnd), last_items
        else:
            dead_streak = 0
        page, items = _trial_page_now(logger, hwnd)
        last_page, last_items = page, items
        if page == "trial":
            return True, page, items
        if page == "trial_result":
            result_attempts += 1
            if not _dismiss_trial_result(logger, hwnd, result_attempts):
                return False, page, items
        elif page == "reward":
            if not _click(logger, hwnd, P_REWARD_CONTINUE, "点击屏幕继续"):
                return False, page, items
        elif page == "item_popup":
            _dismiss_item_popup(logger, hwnd)
        elif page == "result":
            if not _click(logger, hwnd, P_RESULT_CONTINUE, "结算页点空白"):
                return False, page, items
        if not _sleep(1.0, stop_check):
            return (False, 'stopped', last_items)
    logger.warning('%s 等回试玩页超时，停在「%s」', LOG_TAG, last_page)
    return False, last_page, last_items


def _run_single_slot(
    logger: logging.Logger,
    hwnd,
    stop_check: Optional[Callable[[], bool]],
    out: Dict,
) -> str:
    """当前试玩页槽位：开始试玩 → 编队/布阵 → 挂机 → 回页。

    返回 "done"（完成一场）/ "skipped"（不可打，原地不动）/ "failed"（硬失败，已取证）。
    """
    if not _ocr_click(logger, hwnd, "开始试玩", "开始试玩", REGION_START_BTN,
                      fallback=P_START_TRIAL):
        _fail(logger, hwnd, "开始试玩", "按钮定位失败", [], out)
        return "failed"
    ok, page, items = _wait_page(logger, hwnd, "team", WAIT_TEAM, stop_check)
    if not ok:
        if page == "trial":
            # 槽位不可打（未开放/已领完等）时点击可能原地不动——跳过该槽，不算失败
            logger.info('%s 点「开始试玩」后仍在试玩页，跳过该槽位', LOG_TAG)
            return "skipped"
        _fail(logger, hwnd, "编队页", f"未进入编队页（{page}）", items, out)
        return "failed"
    if not _click(logger, hwnd, P_TEAM_START, "作战开始"):
        _fail(logger, hwnd, "作战开始", "点击失败", [], out)
        return "failed"
    # 作战开始后可能出现布阵页或直接进战斗（与拟合/回声同款兼容处理）
    deadline = time.time() + 20.0
    page, items = "unknown", []
    closed_intro = 0
    dead_streak = 0
    while time.time() < deadline:
        if _stopped(stop_check):
            out.update(ok=False, detail="用户停止", step="作战开始")
            return "failed"
        if _window_unusable(hwnd):
            dead_streak += 1
            if dead_streak >= WINDOW_DEAD_ABORT_STREAK:
                page = _abort_dead_window(logger, hwnd)
                break
        else:
            dead_streak = 0
        page, items = _trial_page_now(logger, hwnd)
        if page in ("deploy", "battle"):
            break
        if page == "skill_intro":
            # 2026-12-05 #664：加载完先弹技能介绍浮层（右上 X），不点掉永远等不到
            # 布阵页；点掉后重新判页，而不是把 when-unknown 混进来。
            closed_intro += 1
            logger.info('%s 开战前技能介绍浮层，点右上 X 关闭（第 %s 次）', LOG_TAG, closed_intro)
            _close_skill_intro(logger, hwnd)
            continue
        if page == "trait_intro":
            # 2026-12-08 #704：加载完也可能弹特性介绍弹窗（技能浮层姊妹弹窗，
            # X 在左半屏），不点掉同样等不到布阵/战斗页，超时判失败。
            closed_intro += 1
            logger.info('%s 开战前特性介绍弹窗，点右上 X 关闭（第 %s 次）', LOG_TAG, closed_intro)
            _close_trait_intro(logger, hwnd)
            continue
        if not _sleep(1.0, stop_check):
            return 'failed'
    if page not in ("deploy", "battle"):
        _fail(
            logger, hwnd, "作战开始",
            f"点「作战开始」后未进布阵/战斗（{page}，已关技能介绍浮层 {closed_intro} 次）",
            items, out,
        )
        return "failed"
    if page == "deploy":
        ok, page, items, attempts = _start_battle_flexible(logger, hwnd, stop_check)
        if not ok:
            _fail(logger, hwnd, "开始战斗",
                  f"战斗未开始（{page}，开始战斗已点 {attempts} 次）", items, out)
            return "failed"
    ok, page, items = _wait_battle_settled(logger, hwnd, stop_check)
    if not ok:
        detail = (
            "游戏窗口已关闭/不可用，中止挂机"
            if page == "dead_window"
            else f"未结算（{page}）"
        )
        _fail(logger, hwnd, "挂机结算", detail, items, out)
        return "failed"
    ok, page, items = _back_to_trial_page(logger, hwnd, page, items, stop_check)
    if not ok:
        _fail(logger, hwnd, "回试玩页", f"结算后未回试玩页（{page}）", items, out)
        return "failed"
    return "done"


def run_trial_activity(
    logger: logging.Logger,
    hwnd,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Dict:
    """主界面 → 活动中心 → 试玩关卡 → 逐槽打完 → 返回主界面。

    返回 {"ok", "detail", "fought", "slots", "step", "returned_main"}；
    ok=False 时调用方不写周期 meta，下一批按门控重试。
    """
    out: Dict = {"ok": False, "detail": "", "fought": [], "slots": [],
                 "step": "", "returned_main": None}
    fought: List[str] = out["fought"]
    slot_states: List[Dict] = out["slots"]
    # 2026-11-22 #447/#456 修：items 只在「起点恢复失败」分支赋值，正常进流程后
    # 「打开活动中心」失败分支还要拿它当 _fail 的参数 → UnboundLocalError，
    # _fail 没执行、异常直冲 finally（盲点 P_BACK 连开三天邮件面板）。给空兜底。
    items: List[Dict] = []
    try:
        if _stopped(stop_check):
            out.update(detail="用户停止", step="起点确认")
            return out
        # 本步排在拟合回归之后，上一段收尾可能停在外勤/活动页——先恢复主界面
        from .baijing_scene import _ensure_main_ui

        if not _ensure_main_ui(logger, hwnd, stop_check=stop_check):
            page, items = _trial_page_now(logger, hwnd)
            return _fail(logger, hwnd, "起点确认", f"未能回到主界面（{page}）", items, out)

        if not _ocr_click(logger, hwnd, "活动中心", "活动中心",
                          REGION_ACTIVITY_BTN):
            # 11-20/11-21/11-22 三次「主界面没见到入口」都没留下当帧文字，
            # 底栏改版/遮挡只能靠猜；这里补一次 OCR 交给 _record_failure 落证据。
            _, items = _trial_page_now(logger, hwnd)
            return _fail(logger, hwnd, "打开活动中心", "主界面未见「活动中心」入口", items, out)
        ok, page, items = _wait_trial_page(logger, hwnd, "hub", WAIT_HUB, stop_check,
                                           also_ok=("trial",))
        if not ok:
            return _fail(logger, hwnd, "打开活动中心", f"未进入活动页（{page}）", items, out)
        if page == "hub":
            if not _ocr_click(logger, hwnd, "试玩关卡", "试玩关卡",
                              REGION_TRIAL_TAB, fallback=P_TRIAL_TAB):
                return _fail(logger, hwnd, "打开试玩关卡", "左列入口定位失败", items, out)
            ok, page, items = _wait_trial_page(logger, hwnd, "trial", WAIT_TRIAL, stop_check)
            if not ok:
                return _fail(logger, hwnd, "打开试玩关卡", f"未进入试玩页（{page}）", items, out)

        logger.info('%s 已进入试玩页，开始逐槽位处理 %s 个槽位', LOG_TAG, len(SLOT_POINTS))
        for idx, pt in enumerate(SLOT_POINTS, 1):
            if _stopped(stop_check):
                out.update(ok=False, detail="用户停止", step=f"槽位{idx}")
                return out
            name = _read_char_name(logger, hwnd, items)
            if not _click(logger, hwnd, pt, f"槽位{idx}"):
                return _fail(logger, hwnd, f"槽位{idx}", "点击失败", [], out)
            if not _sleep(SLOT_SETTLE_SEC, stop_check):
                out.update(ok=False, detail='用户停止', step=f'槽位{idx}')
                return out
            page, items = _trial_page_now(logger, hwnd)
            if page != "trial":
                # 切槽后页面不再是试玩页 = 异常（不改版误判就是点了别处）；留证停止
                return _fail(logger, hwnd, f"槽位{idx}",
                             f"切槽后页面异常（{page}）", items, out)
            slot_name = _read_char_name(logger, hwnd, items) or name or f"槽位{idx}"
            state = _run_single_slot(logger, hwnd, stop_check, out)
            if state == "failed":
                # 2026-12-05 P2：一次失败只落一条记录时看不出卡在哪个槽，
                # 这里补槽位级日志（修完一页很可能马上撞下一槽的新页）。
                logger.info(
                    '%s 槽位 %s/%s「%s」failed，后续槽位未执行（已完成 %s 场）', LOG_TAG, idx, len(SLOT_POINTS), slot_name, len(fought)
                )
                return out
            slot_states.append({"slot": idx, "name": slot_name, "state": state})
            done_now = len(fought) + (1 if state == "done" else 0)
            logger.info(
                '%s 槽位 %s/%s「%s」→ %s（已完成 %s 场，跳过 %s 槽）',
                LOG_TAG,
                idx,
                len(SLOT_POINTS),
                slot_name,
                state,
                done_now,
                len(slot_states) - done_now,
            )
            if state == "skipped":
                logger.info('%s %s 跳过（未开战/不可打）', LOG_TAG, slot_name)
                continue
            fought.append(slot_name)
            logger.info('%s %s 完成（%s 场）', LOG_TAG, slot_name, len(fought))

        out.update(ok=True, step="done",
                   detail=f"角色试玩完成 {len(fought)} 场（跳过 {len(slot_states) - len(fought)} 槽）")
        logger.info('%s %s', LOG_TAG, out['detail'])
        return out
    finally:
        # 2026-11-22 #447/#456：收尾「返回」只有确认还在试玩链上才点。主界面左上
        # (0.101,0.047) 那个坐标就是「邮件」图标 (0.095，差 11px)——盲点会自己
        # 打开邮件/公告面板，随后场景恢复认不出、白烧 6~8s 还落一条假失败。
        last_page = "unknown"
        try:
            last_page, _items = _trial_page_now(logger, hwnd)
        except Exception as exc:  # noqa: BLE001 - 判页失败按不在试玩链处理
            logger.debug('%s 收尾判页异常（按不在试玩链处理）: %s', LOG_TAG, exc)
        try:
            if last_page in ("trial", "hub"):
                _click(logger, hwnd, P_BACK, "试玩页返回")
            else:
                logger.info(
                    '%s 收尾页面「%s」不在试玩链，跳过左上「返回」（那个坐标在主界面是邮件图标）', LOG_TAG, last_page
                )
            from .baijing_scene import _ensure_main_ui

            out["returned_main"] = _ensure_main_ui(
                logger, hwnd, stop_check=stop_check, attempts=CLEANUP_MAIN_ATTEMPTS
            )
        except Exception as exc:  # noqa: BLE001 - 收尾异常不改变本轮结论
            logger.debug('%s 收尾返回异常（已忽略）: %s', LOG_TAG, exc)


def trial_due(last_value: Optional[str], today: Optional[_dt.date] = None) -> bool:
    """周期门控：上次成功日期（ISO）距今 ≥ TRIAL_CYCLE_DAYS 天才到期。

    last_value 为空/不可解析 → 视为到期（首跑或脏数据不卡死流程）。
    """
    if not last_value:
        return True
    try:
        last = _dt.date.fromisoformat(str(last_value))
    except ValueError:
        return True
    today = today or _dt.date.today()
    return (today - last).days >= TRIAL_CYCLE_DAYS
