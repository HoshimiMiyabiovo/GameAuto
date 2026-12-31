"""无限暖暖 · 奇想日历领奖（action=nikki_calendar 的入口与编排）。

主界面 → 按 L 打开奇想日历 → 奇迹之冠 → 奇迹之冠搭配赛 → 领取奖励（如有）
→「空白区域继续」收尾 → 晶石兑换（每月一次）→ 回主界面 → 按 H 打开商城 →
左列滚动找「共鸣商店」→ 静谧水滴兑换（每月一次）→ ESC 回主界面。

**2026-12-22 拆过**：领奖段（本文件）+ 晶石兑换（nikki_crystal_exchange）+
共鸣商店（nikki_resonance_shop）+ 共享底座与购买引擎（nikki_common）。三段之间几乎
不互相调用，`_run_flow_inner` 里就是三行并列；`foreground_flow_runner` 的
`action="nikki_calendar"` 仍绑定本模块的 `run_nikki_calendar_flow`，action 名不变。
共享工具的真身在 nikki_common：**打桩/读取请指向定义该名字的模块**——Python 的
monkeypatch 按定义模块的全局变量查找，本文件不转手转发。

几何定标（2026-11-01 截图实跑 RapidOCR，参考图 data/artifacts/ref_nikki_*_20261101.png，
1919x1079）：
  - 奇想日历标题 (0.094,0.047)；日历页「奇迹之冠」区块 (0.506,0.556)，
    页面特征：每日灵感 / 幻境挑战 / 奇迹之冠 / 星光的追寻（命中 ≥2 个）
  - 奇迹之冠 hub：「奇迹之冠搭配赛」(0.277,0.618)、「奇迹之冠争锋赛」(0.789,0.363)
  - 搭配赛页：「领取奖励」(0.501,0.697)、左列「晶石兑换」(0.078,0.718)、
    「赛事嘉奖」(0.078,0.830)
  - 奖励页：「恭喜获得」(0.501,0.259)、「F/空白区域继续」(0.902,0.962) → 点下方空白 (0.50,0.82)

设计约束：
- 领奖是「尽力而为」：失败只记 ERROR + flow_failures，**不阻断**后续 whimbox 一条龙
  （prelaunch 步骤失败会让整个暖暖任务不跑，代价远大于漏领一次）。流程内部异常也吞成
  警告，但用户在日志/失败记录里能查到。
- **交接规则（2026-11-01 定案）**：后续接 whimbox 前必须保证游戏在主界面；确认不了
  就调用 `_close_game_for_whimbox_restart` 关闭 `X6Game-Win64-Shipping.exe`，让 whimbox
  自己重新启动进入。**不要**「日历没跑成但把游戏留在菜单里」直接交出去。
- 「空白区域继续」是暖暖奖励界面的通用收尾：识别到就点屏幕下方空白处，
  **不要**按 ESC 或乱点按钮。
"""

from __future__ import annotations

import logging
from typing import Callable, Dict, List, Optional, Tuple

from .nikki_common import (
    CALENDAR_TITLE,
    CROWN_META_KEY,
    _abs_region,
    _click,
    _click_ratio,
    _close_game_for_whimbox_restart,
    _dismiss_continue_screens,
    _ensure_main_or_close,
    _focus,
    _focus_and_press,
    _has_main,
    _is_main_world,
    _mark_monthly_done,
    _markers_present,
    _monthly_done,
    _ocr_full,
    _pick,
    _record_failure,
    _record_key_no_response,
    _return_to_main,
    _stop,
    _wait_for,
    _window_rect,
)
from .nikki_crystal_exchange import _crystal_exchange_pending, _exchange_crystals
from .nikki_resonance_shop import _run_resonance_shop


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


# ── 页面文字特征
CALENDAR_MARKERS = ("每日灵感", "幻境挑战", "奇迹之冠", "星光的追寻")
CROWN_ENTRY = "奇迹之冠"
CROWN_HUB_MARKERS = ("奇迹之冠搭配赛", "奇迹之冠争锋赛")
PAIR_ENTRY = "奇迹之冠搭配赛"
STAGE_MARKERS = ("赛事嘉奖", "晶石兑换", "第4场", "第5场", "第6场")
STAGE_CLAIM_MODAL = "巅峰赛速报"
CLAIM_TEXTS = ("领取奖励",)

# ── 区域与点击点（窗口比例）
CALENDAR_CROWN_REGION = (0.40, 0.45, 0.75, 0.63)
HUB_PAIR_REGION = (0.12, 0.52, 0.48, 0.72)
# 奇迹之冠 hub 左上角返回箭头（参考图 ref_nikki_crown_hub_20261101.png 实测）
CROWN_BACK_POINT = (0.031, 0.045)
# 点「奇迹之冠搭配赛」的点击重试次数（2026-11-02：点一次没进去）
CROWN_PAIR_CLICK_ATTEMPTS = 3
# 「奇迹之冠搭配赛」文字本身不是按钮（2026-11-02 实测：点文字没反应），
# 真正可点的是文字**左上方**的多边形玻璃碎片。ref_nikki_crown_hub_20261101.png
# 实测文字框 (369,645)-(695,690)，亮白碎片重心 (541,569)（像素 247,247,250），
# 即文字中心上方约 2 个字高、x 几乎不变。
# 偏移按文字框宽/高算（换分辨率自适应），算不出来时退固定比例。
PAIR_CLICK_DX_RATIO = 0.03
PAIR_CLICK_DY_RATIO = -2.2
PAIR_FALLBACK_POINT = (0.28, 0.53)


def _is_calendar_page(items: List[Dict]) -> bool:
    # 主世界顶部 HUD 也有「奇想日历」图标标签，OCR 常把整排连读成
    # 「奇想之旅·活动大厅·奇想日历·无羁之心」→ 只看标题会误判"已在日历页"，
    # 流程不再点图标/按 L，后面全在主世界空找（2026-11-04 08:52 截图实锤）。
    if _is_main_world(items):
        return False
    # 标题「奇想日历」也算页面特征：正文特征（每日灵感/幻境挑战…）是艺术字，
    # OCR 认不出来时靠标题兜底（2026-11-02 失败截图停在主界面就是这么丢的）
    if _pick(items, (CALENDAR_TITLE,), min_conf=0.5):
        return True
    return len(_markers_present(items, CALENDAR_MARKERS)) >= 2


def _is_stage_page(items: List[Dict]) -> bool:
    # 「晶石兑换」「领取奖励」在兑换页/奖励页也会出现，单条命中不能证明是搭配赛页。
    # 2026-11-04 页面矩阵实测：旧写法把 exchange/dialog 页全判成搭配赛页。
    # 现在的证据必须至少两条：巅峰赛速报、第4/5/6场、赛事嘉奖、晶石兑换…
    if _pick(items, (STAGE_CLAIM_MODAL,), 0.5):
        return True
    return len(_markers_present(items, STAGE_MARKERS, 0.55)) >= 2


def _open_calendar(logger: logging.Logger, hwnd: int, stop_check=None) -> bool:
    """打开奇想日历：**就按 L，三次**。L 是顶栏图标的官方快捷键。

    历史（别再往「点图标」方向绕）：
    - 11-01 纯按 L 第 2 下成功（12:26:10，OCR 18→33）并进到奇迹之冠 hub，
      用的还是瞬时 `pyautogui.press('l')`。第 1 下常被窗口激活吞掉，故留 3 次。
    - 11-02 / 11-03 三次 L 全失败；11-04 被顶栏连读误判成「已在日历页」；
      11-05 改成「点右上角图标」也没打开。
    - 11-05 23:28：主世界鼠标被 UE5 锁在屏幕中心、按 Alt 才有光标，
      **点图标本来就不该是入口**；改为每轮按键前由 `_focus_and_press` 抢前台。
    - 11-05 23:50 更正：「11-04 按键发丢了」只是候选解释，**没有直接证据**
      （两次 `SetForegroundWindow 失败` 在启动器阶段、窗口不可用之后已恢复、
      失败快照是干净的游戏画面）。现在每轮记录真实前台窗口，三次失败另落
      全屏快照，明早实跑才能定案。
    - 不按 ESC：主世界 ESC 会开暂停菜单，菜单盖着时 L 完全无效（11-03 实锤）。
    """
    for attempt in range(1, 4):
        if _stop(stop_check):
            return False
        items = _ocr_full(logger, hwnd)
        if _is_calendar_page(items):
            logger.info("[无限暖暖·奇想日历] 已在奇想日历页")
            return True
        _focus_and_press(hwnd, "l")
        logger.info("[无限暖暖·奇想日历] 按 L 打开奇想日历（第 %s/3 次）", attempt)
        items = _wait_for(logger, hwnd, _is_calendar_page, timeout=8.0, stop_check=stop_check)
        if items:
            logger.info("[无限暖暖·奇想日历] 已进入奇想日历")
            return True
        # 打开日历可能先弹「领取奖励/空白区域继续」页：收掉后再复检，
        # 此时日历其实已经在下面，别再按 L 把它关掉。
        _dismiss_continue_screens(logger, hwnd, stop_check, max_rounds=2)
        items = _ocr_full(logger, hwnd)
        if _is_calendar_page(items):
            logger.info("[无限暖暖·奇想日历] 收掉奖励页后已进入奇想日历")
            return True
    _record_key_no_response(logger, "l", hwnd)
    return False


def _leave_crown_hub(logger: logging.Logger, hwnd: int, stop_check=None) -> bool:
    """从奇迹之冠 hub 退回上一层（点左上角返回箭头）。

    2026-11-02 实锤：搭配赛页点不进去时流程停在 hub，而 hub 是全屏 overlay，
    ESC 关不掉 →「回主界面」失败 → 共鸣商店被整段跳过，晶石兑换入口也找不到
    （左列菜单在搭配赛页才有）。hub 左上角有返回箭头，点它能退回奇想日历。
    """
    items = _ocr_full(logger, hwnd)
    if not _pick(items, CROWN_HUB_MARKERS, min_conf=0.5):
        return False
    if not _window_rect(hwnd):
        return False
    _click_ratio(logger, hwnd, CROWN_BACK_POINT, "奇迹之冠左上角返回")
    if not _sleep(1.2, stop_check):
        return False
    after = _ocr_full(logger, hwnd)
    left = not _pick(after, CROWN_HUB_MARKERS, min_conf=0.5)
    logger.info("[无限暖暖·奇想日历] 退出奇迹之冠 hub：%s", "成功" if left else "未确认")
    return left


def _pair_click_point(pair: Dict, rect) -> Tuple[int, int]:
    """「奇迹之冠搭配赛」的实际可点坐标：文字左上方的多边形碎片内部。

    OCR 的 box 是截图局部坐标（宽高可用），center 是屏幕坐标；
    文字中心点击不生效，向上偏移约 2.2 个文字高度才对上碎片
    （参考图实测文字中心 (531,667) → 碎片重心 (541,569)）。
    """
    cx, cy = pair["center"]
    box = pair.get("box")
    if box:
        try:
            x1, y1, x2, y2 = (int(v) for v in box)
            box_w = max(1, x2 - x1)
            box_h = max(1, y2 - y1)
            return (
                int(cx + box_w * PAIR_CLICK_DX_RATIO),
                int(cy + box_h * PAIR_CLICK_DY_RATIO),
            )
        except (TypeError, ValueError):
            pass
    left, top, width, height = rect
    return (
        int(left + width * PAIR_FALLBACK_POINT[0]),
        int(top + height * PAIR_FALLBACK_POINT[1]),
    )


def _claim_pair_rewards(
    logger: logging.Logger,
    hwnd: int,
    stop_check=None,
    *,
    check_reward: bool = True,
) -> Tuple[int, str]:
    """奇想日历 → 奇迹之冠 → 搭配赛 → 有「领取奖励」就点掉并收尾奖励页。

    奇迹之冠领奖按月刷新：到达搭配赛页并确认领完（或没有可领奖励）后写入
    `CROWN_META_KEY` 月度标记，同月再进流程直接跳过领奖检查。`check_reward=False`
    时只走导航到搭配赛页（本月已确认、仍要进「晶石兑换」时用），不点领奖、不改标记。
    """
    if _stop(stop_check):
        return 0, "用户停止"
    rect = _window_rect(hwnd)
    if not rect:
        return 0, "窗口不可用"
    items = _ocr_full(logger, hwnd)
    crown = _pick(items, (CROWN_ENTRY,), min_conf=0.5, region=_abs_region(rect, CALENDAR_CROWN_REGION))
    if not crown:
        _record_failure(logger, "奇迹之冠-入口", "奇想日历里未找到「奇迹之冠」", hwnd, items)
        return 0, "未找到「奇迹之冠」入口"
    _click(crown["center"])
    logger.info("[无限暖暖·奇想日历] 点击「奇迹之冠」@ %s", crown["center"])
    if not _sleep(1.2, stop_check):
        return (0, '用户停止')

    hub = _wait_for(
        logger,
        hwnd,
        lambda its: bool(_pick(its, CROWN_HUB_MARKERS, min_conf=0.5)),
        timeout=8.0,
        stop_check=stop_check,
    )
    if not hub:
        _record_failure(logger, "奇迹之冠-页面", "点击后未进入奇迹之冠", hwnd)
        return 0, "未进入奇迹之冠"
    # 点「奇迹之冠搭配赛」必须重试：2026-11-02 实锤，点击没生效（失败截图
    # 20261101_122627_NikkiLauncher_晶石兑换-入口.jpg 仍停在奇迹之冠 hub 页），
    # 后面「晶石兑换」左列入口自然找不到（那菜单只在搭配赛页才有）。
    stage = None
    for attempt in range(1, CROWN_PAIR_CLICK_ATTEMPTS + 1):
        if _stop(stop_check):
            return 0, "用户停止"
        hub_items = _ocr_full(logger, hwnd)
        pair = _pick(hub_items, (PAIR_ENTRY,), min_conf=0.5, region=_abs_region(rect, HUB_PAIR_REGION))
        if not pair:
            if attempt == 1:
                _record_failure(logger, "奇迹之冠搭配赛-入口", "奇迹之冠里未找到「奇迹之冠搭配赛」", hwnd, hub_items)
                return 0, "未找到「奇迹之冠搭配赛」"
            break
        target = _pair_click_point(pair, rect)
        _click(target)
        logger.info(
            "[无限暖暖·奇想日历] 点击「奇迹之冠搭配赛」多边形 @ %s"
            "（文字中心 %s，第 %s/%s 次）",
            target, pair["center"], attempt, CROWN_PAIR_CLICK_ATTEMPTS,
        )
        if not _sleep(1.5, stop_check):
            return (0, '用户停止')
        stage = _wait_for(logger, hwnd, _is_stage_page, timeout=12.0, stop_check=stop_check)
        if stage:
            break
        logger.warning(
            "[无限暖暖·奇想日历] 搭配赛页面未就绪，重试点击（第 %s/%s 次）",
            attempt, CROWN_PAIR_CLICK_ATTEMPTS,
        )
    if not stage:
        _record_failure(logger, "奇迹之冠搭配赛-页面", "搭配赛页面未就绪", hwnd)
        # 退不出 hub 就回不去主界面 → 共鸣商店会被整段跳过，先自己退出来
        _leave_crown_hub(logger, hwnd, stop_check=stop_check)
        return 0, "搭配赛页面未就绪"
    if not check_reward:
        logger.info("[无限暖暖·奇想日历] 本月奇迹之冠已确认，跳过领奖检查")
        return 0, "本月奇迹之冠已完成"

    claimed = 0
    for _ in range(3):
        if _stop(stop_check):
            break
        items = _ocr_full(logger, hwnd)
        hit = _pick(items, CLAIM_TEXTS, min_conf=0.5)
        if not hit:
            break
        _click(hit["center"])
        claimed += 1
        logger.info("[无限暖暖·奇想日历] 点击「领取奖励」@ %s", hit["center"])
        if not _sleep(1.2, stop_check):
            return (0, '用户停止')
        _dismiss_continue_screens(logger, hwnd, stop_check, max_rounds=4)

    leftover = _pick(_ocr_full(logger, hwnd), CLAIM_TEXTS, min_conf=0.5)
    if leftover:
        _record_failure(logger, "奇迹之冠-领取奖励", "点击后「领取奖励」仍存在", hwnd)
        return claimed, (
            f"领奖 {claimed} 次（仍有领取按钮，已记录）" if claimed else "领取奖励未能点掉（已记录）"
        )
    _mark_monthly_done(logger, CROWN_META_KEY)
    return claimed, (f"领奖 {claimed} 次" if claimed else "无可领奖励")


def _back_to_main_for_shop(logger, hwnd, scales, confidences, stop_check=None) -> bool:
    """回主界面（共鸣商店要从主界面按 H 进商城）。

    ESC 回不去时，先试着退出奇迹之冠 hub（全屏 overlay，ESC 关不掉）再回一次：
    2026-11-02 就是卡在 hub 上 → 回不去主界面 → 共鸣商店整段被跳过，
    晶石兑换和共鸣商店两个每月清单一件都没买。
    """
    return _return_to_main(logger, hwnd, scales, confidences, stop_check=stop_check) or (
        _leave_crown_hub(logger, hwnd, stop_check=stop_check)
        and _return_to_main(logger, hwnd, scales, confidences, stop_check=stop_check)
    )


def _run_flow_inner(
    logger: logging.Logger,
    hwnd: int,
    scales,
    confidences,
    stop_check=None,
) -> Tuple[bool, str]:
    if _stop(stop_check):
        return False, "用户请求停止"
    if not hwnd or not _window_rect(hwnd):
        if _stop(stop_check):
            return False, "用户请求停止"
        _close_game_for_whimbox_restart(logger)
        logger.warning("[无限暖暖·奇想日历] 游戏窗口不可用，已关闭游戏交给 whimbox 重新进入")
        return True, "游戏窗口不可用，已关闭游戏交给 whimbox 重新进入"

    _focus(hwnd)
    _dismiss_continue_screens(logger, hwnd, stop_check, max_rounds=2)
    if not _has_main(hwnd, scales, confidences) and not _sleep(1.5, stop_check):
        return (False, '用户请求停止')
    if not _has_main(hwnd, scales, confidences):
        message = "未识别到暖暖主界面，跳过奇想日历"
        _record_failure(logger, "奇想日历-入口", message, hwnd)
        if _stop(stop_check):
            return False, "用户请求停止"
        # 交接规则：保证不了在主界面就关游戏，让 whimbox 自己重新进
        _close_game_for_whimbox_restart(logger)
        message += "（已关闭游戏交给 whimbox 重新进入）"
        logger.warning("[无限暖暖·奇想日历] %s", message)
        return True, message

    notes: List[str] = []
    try:
        crown_done = _monthly_done(logger, CROWN_META_KEY)
        if crown_done and not _crystal_exchange_pending(logger):
            # 奇迹之冠按月刷新：本月已确认领过，晶石兑换也无需再进搭配赛页，
            # 就不用按 L 开日历绕一圈了（已在主界面，直接检查共鸣商店）。
            logger.info("[无限暖暖·奇想日历] 本月奇迹之冠与晶石兑换均已完成，跳过奇想日历")
            notes.append("本月奇迹之冠已完成")
            notes.append(_exchange_crystals(logger, hwnd, stop_check=stop_check))
            notes.append(_run_resonance_shop(logger, hwnd, stop_check=stop_check))
        else:
            if not _open_calendar(logger, hwnd, stop_check=stop_check):
                _record_failure(logger, "奇想日历-打开", "按 L 后未出现奇想日历", hwnd)
                _ensure_main_or_close(logger, hwnd, scales, confidences, stop_check=stop_check)
                # 2026-11-05：以前返回 True「已记录，继续后续任务」，日报看起来像前置
                # 流程成功了，实际 _exchange_crystals / _run_resonance_shop 整段没跑，
                # task_meta 里本月两个 nikki 商店标记一条都没有。这里保留「不阻断
                # whimbox 日常」的容错（prelaunch 返回 False 会让整个暖暖任务失败），
                # 但必须把「商店未执行」写进报告，不能冒充成功。
                message = "奇想日历未打开：本月晶石兑换/共鸣商店未执行（不阻断 whimbox 日常）"
                logger.error("[无限暖暖·奇想日历] %s", message)
                return True, message

            _, claim_note = _claim_pair_rewards(
                logger, hwnd, stop_check=stop_check, check_reward=not crown_done
            )
            notes.append(claim_note)
            notes.append(_exchange_crystals(logger, hwnd, stop_check=stop_check))
            if _back_to_main_for_shop(logger, hwnd, scales, confidences, stop_check=stop_check):
                notes.append(_run_resonance_shop(logger, hwnd, stop_check=stop_check))
            else:
                notes.append("未回到主界面，跳过共鸣商店")
    finally:
        handoff = _ensure_main_or_close(logger, hwnd, scales, confidences, stop_check=stop_check)
        if handoff == "closed":
            notes.append("未确认回到主界面，已关闭游戏交给 whimbox 重新进入")
        elif handoff == "stopped":
            notes.append("用户停止（未做交接检查）")
    return True, "；".join(n for n in notes if n)


def run_nikki_calendar_flow(
    logger: logging.Logger,
    hwnd: int,
    scales,
    confidences,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """主入口（action=nikki_calendar）：返回 (是否继续, 摘要)。

    除用户停止/紧急停止外恒返回 True：领奖或兑换失败只记录，不阻断后续 whimbox。
    """
    from .foreground_flow_runner import FailSafeAborted

    try:
        return _run_flow_inner(logger, hwnd, scales, confidences, stop_check=stop_check)
    except FailSafeAborted:
        raise
    except Exception as exc:  # noqa: BLE001 - 流程异常不能让整个暖暖任务不跑
        logger.error("[无限暖暖·奇想日历] 流程异常（已记录，继续后续任务）: %s", exc, exc_info=True)
        _record_failure(logger, "奇想日历-流程", f"流程异常: {exc}", hwnd)
        try:
            _ensure_main_or_close(logger, hwnd, scales, confidences, stop_check=None)
        except FailSafeAborted:
            raise
        except Exception as back_exc:  # noqa: BLE001 - 收尾失败只记录
            logger.debug("[无限暖暖·奇想日历] 异常后回主界面失败: %s", back_exc)
        return True, f"奇想日历流程异常（已记录，继续后续任务）: {exc}"
