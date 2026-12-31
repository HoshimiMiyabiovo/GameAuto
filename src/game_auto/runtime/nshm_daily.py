# -*- coding: utf-8 -*-
"""逆水寒手游 日课「青崖书看板」日常（2026-12-16 接入，OCR 认卡名/「领取」水印）。

## 这条流程解决什么

用户口径（2026-12-16）：「日课列表每天只需要完成五个任务即可，这五个任务可以换，
每个任务右上角点一下会刷新任务；朋友圈任务进去随便哪个朋友圈点个赞即可（全服的
都点过了就切本服点）。做完了点领取，每个都要点，左下角 100 进度点一下，收工。」

`runtime/nshm_youli.py` 只覆盖「游历」这一张子任务卡，本模块补上**看板层**：
把青崖书推荐区当成一个状态机来读——五张卡的「可领 / 已领」、卡名、以及要做哪张，
由同一次 OCR 认卡名与可领水印（亮度只做灰卡旁证）；它自己会挑顺序，**不预设先做哪个**：

**子任务没有固定先后**（用户 2026-12-16 口径：「是看识别的，哪个刷出来了做哪个，
刷到游历走游历路径，刷到小镇走小镇路径，免得你已经刷到其中一个了但是非要刷到另一个
浪费时间」）——每轮按**卡位次（从左到右）**挑第一个「认得出且今天还没做过」的子任务卡：

1. 有可领的卡 → 先领（领完那张卡变灰，不再参与后面的判断；卡能领 = 这项今天已做完，
   顺手记 done，不再跑一遍子任务）；
2. 卡名含「小镇」→ 点这张卡进模块，**只走小镇路径**：切「小镇」页领经营收益 →
   ESC 回看板（不许为了没刷出来的游历顺手跑一趟）；
3. 卡名含「游历」→ 交给 `nshm_youli.run_youli_daily`，**只走游历路径**：游历页看看有没有
   能做的（有就做一次事件）→ 「奖励领取」→ ESC 回看板（地图上没标记 = 空态，不是失败）；
4. 卡名含「朋友圈」→ 本模块的点赞子任务（全服 → 本服）；
5. 卡名含「好感度」→ 本模块的赠礼子任务（侠缘页 → 阿初 → 相会 → 赠礼 →
   随便选一件礼物 → 赠送 → ESC×2 回大世界）；
6. 卡名含「拍照」→ 本模块的拍照子任务（点卡进拍照模式 → 直接**回车**拍一张 →
   关掉拍照结果（点空白 → 右上 ✕ → ESC 三条退路，2026-12-18 补）→ ESC 回大世界）；
7. 剩下不认识的卡（竞技 / 副本 / 探索 / 身份 / 创意工坊…）→ 点卡片
   **右上角**刷新换任务（用户口径「每个任务右上角点击一下会刷新任务」）；
8. 都没有可做的 → 收尾领一轮，再点左下「日课点进度」的 100 节点，最后领看板底部
   「周活跃奖励」进度条上的「可领取」节点，ESC 回大世界。

「小镇 / 游历 / 朋友圈 / 好感度 / 拍照」这五张是**子任务卡**，即使卡名带版本噪声（「小镇
（1）」）也不会被当成不认识的卡去刷新——刷掉就等于把今天这一项任务换没了（小镇卡
以前就是这样被误刷的）。

## 模块布局（2026-12-21 起，一个子活动一个模块）

本模块只保留**看板编排 + 入口 + 兼容 facade**；判据与子流程按子活动拆开：

| 模块 | 职责 |
|---|---|
| `nshm_daily_common.py` | 共享底层原语（OCR 一帧 / 归一化 / 点击闸 / 等待 / 领奖浮层） |
| `nshm_daily_board.py` | 卡槽几何、看板读取、状态机 `plan_next_action`、领卡/刷新动作 |
| `nshm_daily_progress.py` | 收尾「100 进度节点」定位与领取 |
| `nshm_daily_moments.py` | 子任务「朋友圈」 |
| `nshm_daily_favor.py` | 子任务「好感度（侠缘）」 |
| `nshm_daily_photo.py` | 子任务「拍照」 |
| `nshm_daily_town.py` | 子任务「小镇」 |
| `nshm_daily_youli.py` | 子任务「游历」适配层（转发 `nshm_youli`） |
| `nshm_daily_carnival.py` | 每周「风云狂欢礼」 |
| `nshm_daily_weekly_box.py` | 每周「风云宝箱」 |
| `nshm_daily_weekly_activity.py` | 每周「周活跃奖励」 |
| `nshm_daily_explore.py` | 每周「探域寻珍」（达 8/8 进入领取） |

文件尾部的 re-export 块是对外符号面的**过渡性 facade**（`automation_controller` /
测试套件仍从 `nshm_daily` 读常量与纯函数）；**mock 类测试必须 patch 符号的归属
模块**，patch `nshm_daily` 已不生效（与 `baijing_daily.py` 同一口径）。

## 熔断与诚实失败

- 轮次上限 `max_rounds`（默认 30——不认识的卡可连续刷新，实测单卡连刷 9 次才出
  好感度）+ 总预算 `timeout_sec`；每步前查 `stop_check`；
- **领取必须验到账**（2026-12-14 起，`_claim_one`）：只有「出现领奖浮层」或「重读看板
  该卡变灰」才算领到；`claims` 只在到账时 +1，点击次数另记 `claim_attempts` 只进日志。
  点了没到账的卡位次进 `stuck_slots`，本轮不再被 `plan_next_action` 选中、收尾也不补领
  ——`claimable` 只认 OCR「领取」水印，点击失败时水印还在、它不会变，不显式跳过就会
  一直回点同一张卡（2026-12-14 12:51 同一张「剧组」卡连点 7 次、一次没领到，正是旧实现
  把没做的亮卡按亮度误判成可领 +「点了就返回 True」+ 收口把点击计数当收益的结果）；
- **看板指纹双闸**：进循环前与收尾各拍一张 `_board_snapshot`（卡位次 / 可领 / 亮度档，
  不看「日课点」——那是里程碑链，没有可靠数字锚点），两张一模一样就作废领取证据。
  这一闸只作废 `claims`，不作废子任务与两个每周收益：它们各有硬证据（赠礼次数
  50→49、点赞图标变亮、开宝次数上涨、领奖浮层）；
- 摘要口径：有收益才写「日课完成（…）」，零收益写「日课未完成（可领卡 5→5、
  领取到账 0 次（点击 7 次）、未到账：「剧组」…）**按 ERROR 打**并落 `flow_failures`；
- 刷新：不认识的卡点右上角换任务（`_refresh_card`），**成功（卡名变了）可对同一张卡
  连续刷**直到刷出子任务/可领卡或到 `REFRESH_MAX_PER_SLOT=15`（12-15 实机单卡连刷
  9 次才出「好感度」；旧口径每卡只试一次会停在 80 日课点）；刷新失败（卡名没变/把
  任务点开）才放弃该卡，达上限或失败的卡记进「刷不掉/不认识」摘要，不无限空刷；
- 已领灰卡（OCR 大字「已领」水印 `claimed_marker_slots`，漏读时亮度 <140 兜底）在
  `plan_next_action` 里跳过：不重跑子任务、也不当不认识的卡刷新；
- 卡名 OCR 全空 → 不做子任务、只领取，并在说明里点明「卡名未识别」；
- 点赞在两页签都点不亮 → 如实返回失败原因（不写成功）；
- 回车/点快门都没出拍照结果浮层 → 如实失败（不认「按了回车就算拍过」）；
- 风云狂欢礼点满 `CARNIVAL_UPGRADE_MAX` 次按钮还没变「领取」、或点了「领取」既没浮层
  也没变「已领取」→ 如实失败（不把「点了按钮」写成领到了）；但确认框按了「取消」
  （次数没满、又不是周日/周一 04:00 前的尾声）**不算失败**——那是按口径主动不领，
  记「跳过」并照常 ESC 回主界面；
- 风云宝箱点了开箱按钮但「本周开宝次数」不涨、也没读到剩余 0 箱 → 如实失败；
  点「再开 X 箱」后落到不认识的界面、ESC 兜底仍认不出 → 失败并取证；
- 周活跃奖励点了「可领取」节点既没浮层、气泡也没消失 → 如实失败（同一节点不连点）；
- 探域寻珍达到 8/8 进入后点了「可领取」与宝箱底座既没浮层、气泡也没消失 → 如实失败（不连点）；
- 页面被点走（不再像青崖书）→ ESC 回看板重试一次，仍回不来才失败。

## 接线

- 内建动作 `nshm_daily`（`_STEP_ACTION_SPECS` 一行 + `flow_config_schema.BUILTIN_ACTIONS`
  一项），步骤参数从 `flow_configs.json` 的 `NSHM_DAILY` 读；游历子任务参数写在
  同一步的 `youli` 字典里（与旧的 `nshm_youli` 步骤同源，改模板/阈值只改一处）。
- 风云狂欢礼参数写在同一层的 `carnival` 字典里（`enabled` / `upgrade_times` /
  `claim_times` / `timeout_sec`）；不配就走模块默认（熔断 8 次升级、最多领 2 次、
  150s 预算），老配置不加这项也照样跑。
- 风云宝箱参数写在同一层的 `weekly_box` 字典里（`enabled` / `timeout_sec`）；不配就走
  模块默认（20 轮开箱熔断、240s 预算）。它排在风云狂欢礼**之前**，两者失败都只记摘要。
- 周活跃奖励参数写在同一层的 `weekly_activity` 字典里（`enabled` / `timeout_sec`）；
  不配就走模块默认（90s 预算、最多 5 个节点），老配置不加这项也照样跑。
- 探域寻珍参数写在同一层的 `explore` 字典里（`enabled` / `timeout_sec`）；
  不配就走模块默认（90s 预算），看板达到 8/8 才点击进入领取，未满 8/8 直接跳过。
- `apps.Nshm.post_launch_ingame_flow="nshm"` 的钩子在登录接管进主世界后**先**叫本模块：
  看板已经包含游历，所以钩子里不再单独调 `run_youli_daily`；看板步骤没配时才退回
  旧行为（直接跑游历），老配置不塌。
- 本模块只管「从主世界起跑、回到大世界」，不启动游戏、不关游戏。
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Dict, List, Optional, Tuple

from . import nshm_daily_board as board_mod
from . import nshm_daily_carnival as carnival
from . import nshm_daily_common as common
from . import nshm_daily_explore as explore
from . import nshm_daily_favor as favor
from . import nshm_daily_moments as moments
from . import nshm_daily_photo as photo
from . import nshm_daily_progress as progress
from . import nshm_daily_town as town
from . import nshm_daily_weekly_activity as weekly_activity
from . import nshm_daily_weekly_box as weekly_box
from . import nshm_daily_youli as youli_flow
from .nshm_daily_common import LOG_TAG


FLOW_KEY = "NSHM_DAILY"
DAILY_ACTION = "nshm_daily"


# ── 预算与熔断 ──────────────────────────────────────────────────────────────
DEFAULT_TIMEOUT_SEC = 600.0
# 接进一条龙后的默认预算：看板自身（含游历子任务）与 480s 登录接管、180s 战令挤在
# 同一个任务线程里，累计会顶到 600s 任务心跳阈值。步骤里写 timeout_sec 可覆盖。
CHAIN_TIMEOUT_SEC = 480.0
# 不认识的卡（副本/帮会活动/探索/竞技/剧情/创意工坊/身份/庄园…）点右上角刷新换任务：
# 2026-12-15 实机手控同一张卡连刷 9 次才出「好感度」（副本→帮会活动→探索→竞技→
# 剧情→创意工坊→身份→创意工坊→庄园→好感度，可重复、无次数限制）。刷新成功（卡名变了）
# 就允许对同一张卡接着刷，直到刷出子任务/可领卡；刷新失败或到上限 `REFRESH_MAX_PER_SLOT`
# 才放弃该卡（旧口径每卡只试一次会停在 80 日课点、拿不到 100 节点奖励）。
REFRESH_MAX_PER_SLOT = 15
DEFAULT_MAX_ROUNDS = 30
DEFAULT_CLAIM_ROUNDS = 5
# 子任务自报「完成」但看板那张卡还没变成可领/已领（游戏没记账）时的补跑次数上限：
# 2026-12-19 朋友圈亮度 81→158、2026-12-31 #1132 朋友圈两下没点上，卡都始终没变可领。
# 旧实现照样把它记进 done_titles → 这一项从此不再碰，日课点停在 80（「80 就不领了？」）。
# 重跑是「摘掉 done 再让状态机挑一次」：每张卡最多补跑这么多次，不无限烧预算。
SUBTASK_MISCREDIT_RETRY_MAX = 1


def load_daily_step(logger: Optional[logging.Logger] = None) -> Optional[dict]:
    """取 `flow_configs.json` 里 `NSHM_DAILY` 的 `nshm_daily` 步骤（无则 None）。

    返回 None 表示流程没配 / `enabled:false` / 没有该步骤：调用方据此退回旧的
    「只跑游历」路径（老配置不塌），别当失败处理。
    """
    try:
        from .foreground_flow_runner import _load_flow_config

        cfg = _load_flow_config(FLOW_KEY) or {}
    except Exception as exc:  # noqa: BLE001 - 配置读不出来按「未配置」处理
        if logger is not None:
            logger.warning("%s 读取流程配置 %s 失败: %s", LOG_TAG, FLOW_KEY, exc)
        return None
    if not cfg or cfg.get("enabled", True) is False:
        return None
    for step in cfg.get("steps") or []:
        if isinstance(step, dict) and str(step.get("action") or "") == DAILY_ACTION:
            return dict(step)
    return None


def run_daily_board(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    step: Optional[dict] = None,
    *,
    scales=None,
    confidences=None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """逆水寒「日课」看板：主世界 → 青崖书 → 逐卡推进 → 领取 → 100 进度 → 周活跃奖励 → 回大世界。

    返回 (是否成功, 说明)。子任务没有固定先后：每一轮都重新读板、按
    `plan_next_action` 现挑一个动作，所以「先刷到哪个就做哪个」是自然结果。
    """
    step = dict(step or load_daily_step(logger) or {})
    y = common._youli()
    try:
        timeout = max(60.0, float(step.get("timeout_sec") or DEFAULT_TIMEOUT_SEC))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SEC
    deadline = time.time() + timeout

    rect = y._rect(hwnd)
    if not rect:
        return False, "窗口区域取不到（最小化/句柄失效），无法开始日课"
    if common._stopped(stop_check):
        return False, "用户停止"

    ok, detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "打开青崖书", detail, common._scan(logger, hwnd)[0])
        return False, detail

    # 每周「风云宝箱」（看板**左侧**那颗箱子）：每周只有一次收益，排在五卡轮转之前才
    # 不会被五卡子任务预算挤掉（2026-12-13 用户口径：「每周日点那个宝箱，开启五次，
    # 再开五箱直到不足五箱，那就开一箱，没有箱子就退出。左下角还有一排福袋随便点一个
    # 福袋图标，随后右上角就解锁了。小图标都点一下，esc 返回日课页面。」）
    box_ok, box_detail, box_gained = weekly_box._do_weekly_box(
        logger, hwnd, step, rect, stop_check, deadline)
    if common._stopped(stop_check):
        return False, "用户停止"
    if not box_ok:
        logger.warning("%s 风云宝箱失败：%s", LOG_TAG, box_detail)
    # 它收尾已经回到日课页面/主世界，这里按 F1 重开青崖书继续（与风云狂欢礼同一口径）。
    ok, back_detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "风云宝箱后回看板", back_detail,
                          common._scan(logger, hwnd)[0])
        return False, f"风云宝箱后回不到青崖书：{back_detail}"

    # 每周「风云狂欢礼」（看板右下角那颗箱子）：**先做**。每周只有一次，排在五卡轮转
    # 之前才不会被子任务预算挤掉（2026-12-18 用户口径：日课界面 → 右下角 5/1 →
    # 箱子 → 升级五次 → 变「领取」→ 领完两次 ESC 回主界面）。失败/本周已领完都只记
    # 进摘要，不阻断五卡与 100 进度（与小镇/游历同一口径）。
    carnival_ok, carnival_detail, carnival_gained = carnival._do_carnival_gift(
        logger, hwnd, step, rect, stop_check, deadline)
    if common._stopped(stop_check):
        return False, "用户停止"
    if not carnival_ok:
        logger.warning("%s 风云狂欢礼失败：%s", LOG_TAG, carnival_detail)
    # 它与小镇/游历/拍照同口径：收尾已经 ESC 回主界面，这里按 F1 重开青崖书继续五卡。
    ok, back_detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "风云狂欢礼后回看板", back_detail,
                          common._scan(logger, hwnd)[0])
        return False, f"风云狂欢礼后回不到青崖书：{back_detail}"

    try:
        max_rounds = max(1, int(step.get("max_rounds") or DEFAULT_MAX_ROUNDS))
    except (TypeError, ValueError):
        max_rounds = DEFAULT_MAX_ROUNDS
    try:
        refresh_max = max(1, int(step.get("refresh_max_per_slot") or REFRESH_MAX_PER_SLOT))
    except (TypeError, ValueError):
        refresh_max = REFRESH_MAX_PER_SLOT
    allow_refresh = bool(step.get("refresh_unknown_cards", True))

    done_titles: set = set()
    # 自报「完成」的子任务名（用于下一轮核对看板这张卡到底有没有变成可领/已领）与已补跑次数
    subtask_ok_titles: set = set()
    miscredit_retries: Dict[str, int] = {}
    # 「刷不动/刷到上限」的卡位次（plan_next_action 据此跳过）；刷新成功只换成一张新的
    # 未知卡时**不**进这里——下一轮继续刷同一张，直到刷出子任务或到 refresh_max。
    tried_refresh: set = set()
    refresh_counts: Dict[int, int] = {}
    refresh_notes: Dict[int, str] = {}
    claims = 0
    # 点了「领取」的次数（含没到账的）：只进日志与摘要，**不参与收益判定**
    claim_attempts = 0
    # 点了没到账的卡位次：claimable 只认「领取」水印，卡被点开/点击没被接收时水印
    # 还在、它不会变，不显式跳过就会每轮再选中同一张卡（2026-12-14 连点 7 次就是这么来的）。
    stuck_slots: set = set()
    unverified: List[str] = []
    # 跑成的子任务计数：收口判「有没有真收益」时只认它和 claims，不看摘要文字
    # ——小镇那趟失败时详情里也可能带「小镇收菜完成」，按文字判会把空跑写成成功。
    subtasks_ok = 0
    # 真失败过的子任务名：收口改严后，有一条失败就不许写「日课完成」（2026-12-15）。
    failed_subtasks: List[str] = []
    notes: List[str] = []
    unknown: List[str] = []
    # 看板指纹（进循环前 / 收尾各一份）：两份都没变化 = 这一轮没在游戏里推动任何东西
    snap_before: Tuple = ()
    snap_after: Tuple = ()
    rounds = 0
    while rounds < max_rounds:
        rounds += 1
        if common._stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            y._record_failure(
                logger, hwnd, "日课轮次", f"超过总预算 {timeout:.0f}s", [],
            )
            return False, f"日课超过总预算（{timeout:.0f}s，已领 {claims} 次）"
        board = board_mod.read_board(logger, hwnd)
        if board is None:
            y._record_failure(logger, hwnd, "读青崖书看板", "读不到青崖书看板（OCR/截图失败）", [])
            return False, "读不到青崖书看板（OCR/截图失败）"
        if not snap_before:
            snap_before = board_mod._board_snapshot(board)
        if not board["is_board"]:
            ok, detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "回看板", detail, board["results"])
                return False, f"当前不在青崖书看板，且回不来：{detail}"
            continue

        # 子任务自报「完成」但卡片没变成可领/已领 = 游戏没记账：旧实现照样记进 done_titles，
        # 这一项从此不再碰，日课点停在 80。这里把这种卡摘出 done 让状态机重跑（每张卡最多
        # `SUBTASK_MISCREDIT_RETRY_MAX` 次）；已可领/已领、看板没这张卡、到上限都不动。
        for label in list(subtask_ok_titles):
            if label not in done_titles:
                continue
            card = next((c for c in board["cards"]
                         if board_mod.SUBTASK_LABELS.get(
                             board_mod.subtask_key(c.get("title") or "")) == label), None)
            if card is None or card.get("claimable") or board_mod._card_looks_claimed(card):
                continue
            used = miscredit_retries.get(label, 0)
            if used >= SUBTASK_MISCREDIT_RETRY_MAX:
                continue
            miscredit_retries[label] = used + 1
            done_titles.discard(label)
            notes.append(f"{label}自报完成但卡片未记账，重跑第 {used + 1} 次")
            logger.warning(
                "%s %s 自报完成但看板上这张卡还没可领（游戏没记账）→ 摘掉 done 重跑（第 %d 次）",
                LOG_TAG, label, used + 1)

        action, slot = board_mod.plan_next_action(board["cards"], done_titles, tried_refresh,
                                        allow_refresh=allow_refresh,
                                        skip_slots=stuck_slots)
        if action == "done":
            break

        if action == "claim":
            card = board["cards"][slot]
            claim_attempts += 1
            ok, detail = board_mod._claim_one(logger, hwnd, rect, card, stop_check)
            if ok:
                claims += 1
                # 这张卡能领 = 这一项今天已经做完了（用户口径「做完了点领取，每个都要点」）：
                # 顺手记进 done，别再跑一遍子任务——尤其小镇/游历，进模块是要花时间了。
                label = board_mod.SUBTASK_LABELS.get(board_mod.subtask_key(card.get("title") or ""))
                if label:
                    done_titles.add(label)
                continue
            if detail == "用户停止":
                return False, "用户停止"
            # 没到账：这张卡本轮不再重试（见 stuck_slots 注释），也不中断整块日课——
            # 其余卡、100 进度与回大世界照走，最后由收口如实判失败并写清哪张卡没到账。
            stuck_slots.add(int(slot))
            unverified.append(f"「{board_mod._card_label(card)}」{detail}")
            logger.error("%s 领取「%s」未到账：%s", LOG_TAG, board_mod._card_label(card), detail)
            continue

        if action == "town":
            # 只做小镇：不因为板上还有游历卡就顺手跑一趟游历（各走各的路径）。
            ok, detail = town._do_town(logger, hwnd, step, rect, stop_check)
            done_titles.add("小镇")
            notes.append(f"小镇{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
                subtask_ok_titles.add("小镇")
            if not ok:
                failed_subtasks.append("小镇")
                logger.warning("%s 小镇子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "小镇后回看板", back_detail, [])
                return False, f"小镇后回不到青崖书：{back_detail}"
            continue

        if action == "youli":
            if scales is None and confidences is None:
                ok, detail = youli_flow._do_youli(logger, hwnd, step, stop_check)
            else:
                ok, detail = youli_flow._do_youli(
                    logger, hwnd, step, stop_check,
                    scales=scales, confidences=confidences,
                )
            # 无论成败都记下来：失败还反复重跑会吃掉整个预算
            done_titles.add("游历")
            notes.append(f"游历{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
                subtask_ok_titles.add("游历")
            if not ok:
                failed_subtasks.append("游历")
                logger.warning("%s 游历子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "游历后回看板", back_detail, [])
                return False, f"游历后回不到青崖书：{back_detail}"
            continue

        if action == "moments":
            ok, detail = moments._do_moments(logger, hwnd, step, rect, stop_check)
            done_titles.add("朋友圈")
            notes.append(f"朋友圈{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
                subtask_ok_titles.add("朋友圈")
            if not ok:
                failed_subtasks.append("朋友圈")
                logger.warning("%s 朋友圈子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "朋友圈后回看板", back_detail, [])
                return False, f"朋友圈后回不到青崖书：{back_detail}"
            continue

        if action == "favor":
            ok, detail = favor._do_favor(logger, hwnd, step, rect, stop_check)
            done_titles.add("好感度")
            notes.append(f"好感度{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
                subtask_ok_titles.add("好感度")
            if not ok:
                failed_subtasks.append("好感度")
                logger.warning("%s 好感度子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "好感度后回看板", back_detail, [])
                return False, f"好感度后回不到青崖书：{back_detail}"
            continue

        if action == "photo":
            ok, detail = photo._do_photo(logger, hwnd, step, rect, stop_check)
            done_titles.add("拍照")
            notes.append(f"拍照{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
                subtask_ok_titles.add("拍照")
            if not ok:
                failed_subtasks.append("拍照")
                logger.warning("%s 拍照子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = board_mod._ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "拍照后回看板", back_detail, [])
                return False, f"拍照后回不到青崖书：{back_detail}"
            continue

        if action == "refresh":
            card = board["cards"][slot]
            attempts = refresh_counts.get(int(slot), 0) + 1
            refresh_counts[int(slot)] = attempts
            ok, detail, _new_title = board_mod._refresh_card(
                logger, hwnd, rect, card, stop_check)
            if ok:
                # 刷新成功（卡名变了）：若换出来的还是不认识的任务，下一轮还挑这张卡。
                # 2026-12-15 实机手控：单卡连刷 9 次才出「好感度」；旧口径「每张卡只试
                # 一次」会直接停在 80 日课点、100 节点与周活跃都领不到。
                refresh_notes[int(slot)] = detail
                if attempts >= refresh_max:
                    tried_refresh.add(int(slot))
                    unknown.append(
                        f"卡{slot + 1}「{card.get('title') or '未识别'}」"
                        f"连刷 {attempts} 次未出可做任务")
                    logger.info("%s 卡%d 连刷 %d 次仍不认识，放弃该卡：%s",
                                LOG_TAG, slot + 1, attempts, detail)
                continue
            # 刷新失败（卡名没变/点开了任务）：这张卡别再空点，记进未知清单
            tried_refresh.add(int(slot))
            unknown.append(f"卡{slot + 1}「{card.get('title') or '未识别'}」")
            logger.info("%s 卡%d 刷不了：%s", LOG_TAG, slot + 1, detail)
            continue

        break  # 未预期的动作名：退出循环，按已有结果收口

    # 刷新记录别刷屏：每张刷过的卡合成一条（次数 + 末次文案）
    for rslot in sorted(refresh_notes):
        notes.append(
            f"刷新卡{rslot + 1} {refresh_counts.get(rslot, 1)} 次（末次：{refresh_notes[rslot]}）")

    # 收尾：再统一领一轮（子任务完成/刷新出来的卡此时都可领）
    try:
        claim_rounds = max(1, int(step.get("max_claim_rounds") or DEFAULT_CLAIM_ROUNDS))
    except (TypeError, ValueError):
        claim_rounds = DEFAULT_CLAIM_ROUNDS
    for _ in range(claim_rounds):
        if common._stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            break
        board = board_mod.read_board(logger, hwnd)
        if board is None or not board["is_board"]:
            break
        # 已经「点了没到账」的卡不再补领：claimable 不会因为它失败而变，重试只会空点
        target = next((c for c in board["cards"]
                       if c.get("claimable") and int(c["slot"]) not in stuck_slots), None)
        if target is None:
            break
        claim_attempts += 1
        ok, detail = board_mod._claim_one(logger, hwnd, rect, target, stop_check)
        if ok:
            claims += 1
            continue
        if detail == "用户停止":
            return False, "用户停止"
        stuck_slots.add(int(target["slot"]))
        unverified.append(f"「{board_mod._card_label(target)}」{detail}")
        logger.error("%s 补领「%s」未到账：%s", LOG_TAG, board_mod._card_label(target), detail)

    # 100 节点：看板还有未领卡（日课点没到 100）就不点（2026-12-31 #1132：只做了 80
    # 还去点 100，弹的是奖励「物品说明」浮层，还把看板中间盖住）。收尾补领循环最后一次
    # 认领成功后不会再重读（board 还是领之前的旧帧），所以这里现读一张再判。
    gate_board = board_mod.read_board(logger, hwnd)
    block_reason = progress.progress_100_blocker(gate_board)
    if block_reason:
        progress_ok, progress_detail = False, (
            f"日课点未到 100（{block_reason}），不点 100 节点")
        logger.info("%s %s", LOG_TAG, progress_detail)
    else:
        progress_ok, progress_detail = progress._claim_progress_100(
            logger, hwnd, rect, stop_check)
    # 每周「周活跃奖励」（看板底部进度条）：用户口径「每天日课领完可以领周活跃奖励，
    # 一天 100，一周最多 500」。排在五卡领取与 100 进度之后（日课做完才累积到 100 的
    # 倍数）；失败只写进摘要，不阻断回大世界。
    weekly_ok, weekly_detail, weekly_gained = weekly_activity._do_weekly_activity(
        logger, hwnd, step, rect, stop_check, deadline)
    if common._stopped(stop_check):
        return False, "用户停止"
    if not weekly_ok:
        logger.warning("%s 周活跃奖励失败：%s", LOG_TAG, weekly_detail)
    # 「探域寻珍」（看板右下角周活跃奖励与风云狂欢礼之间）：达到 8/8 时进入领奖，
    # 排在风云宝箱和周活跃奖励之后以便当天刚攒满 8/8 也能顺手领掉；未满 8/8 直接跳过。
    explore_ok, explore_detail, explore_gained = explore._do_explore(
        logger, hwnd, step, rect, stop_check, deadline)
    if common._stopped(stop_check):
        return False, "用户停止"
    if not explore_ok:
        logger.warning("%s 探域寻珍失败：%s", LOG_TAG, explore_detail)
    # 收尾指纹取此刻的看板：100 节点与周活跃奖励那一排都与卡槽不重叠，不改变卡片状态
    after_board = board_mod.read_board(logger, hwnd)
    snap_after = board_mod._board_snapshot(after_board)
    # 复用这一帧的 OCR：判定和取证都基于同一帧（不再为取证多跑一遍识别）
    after_results = list((after_board or {}).get("results") or [])

    # 三条闸门判的是「看板还亮着哪张卡」，所以判定 + 取证都必须停在**这一帧看板**上，
    # 回大世界要挪到它们之后。2026-12-18 11:32 实跑（flow_failures #893）就是反例：
    # 取证发生在 ESC 回大世界之后，证据图是玩家站在大理竹林的空场景，12 条 OCR 全是
    # 大世界 HUD（跳跃空格 / 冲刺左Shift / 99(28)级 / 菠萝农场·种植），一条看板文字
    # 都没有——「未做卡：游历、拍照」判得对不对，事后完全没有办法复核。
    parts = [f"领取到账 {claims} 次（点击 {claim_attempts} 次）"]
    claimable_before = board_mod._claimable_count(snap_before)
    claimable_after = board_mod._claimable_count(snap_after)
    if snap_before and snap_after:
        parts.append(f"可领卡 {claimable_before}→{claimable_after}")
    if unverified:
        parts.append("未到账：" + "、".join(unverified))
    parts.extend(notes)
    parts.append(f"风云宝箱{'完成' if box_ok else '失败'}（{box_detail}）")
    parts.append(f"风云狂欢礼{'完成' if carnival_ok else '失败'}（{carnival_detail}）")
    if unknown:
        parts.append("刷不掉/不认识：" + "、".join(unknown))
    if progress_ok:
        parts.append(progress_detail)
    else:
        parts.append(f"100 进度未确认领到（{progress_detail}）")
    parts.append(f"周活跃奖励{'完成' if weekly_ok else '失败'}（{weekly_detail}）")
    parts.append(f"探域寻珍{'完成' if explore_ok else '失败'}（{explore_detail}）")

    # 第二道闸（2026-12-14）：看板指纹前后一样 = 这一轮没在游戏里推动任何东西。
    # 此时**无视 claims**——「点了 N 次」不是收益，只有到账（浮层/卡变灰）才算；
    # 两者矛盾说明「领取」水印判据或点击落点出了问题，宁可判空跑也不把死掉的日课写成成功。
    # 只作废领取证据、不作废子任务/每周宝箱/风云狂欢礼/周活跃奖励：它们各自有硬证据
    # （赠礼次数 50→49、点赞图标变亮、开宝次数上涨、领奖浮层、可领取气泡消失），与本闸门无关。
    board_changed = bool(snap_before) and bool(snap_after) and snap_before != snap_after
    claim_evidence = claims > 0
    if snap_before and snap_after and not board_changed:
        if claim_evidence:
            logger.error(
                "%s 领取计数 %d 与看板状态矛盾（可领卡 %d→%d 没变），不计为收益",
                LOG_TAG, claims, claimable_before, claimable_after,
            )
        claim_evidence = False
        parts.append("看板状态无变化")
    did_anything = (claim_evidence or subtasks_ok > 0 or carnival_gained or box_gained
                    or weekly_gained or explore_gained)

    # 第三道闸（2026-12-15）：did_anything 只防「零收益空跑」，不能当「日课做完」。
    # 12-15 11:31 实跑：可领卡 1→0 + 小镇收菜（did_anything=True），同时游历失败、
    # 朋友圈失败、风云狂欢礼失败、周活跃奖励失败、100 进度没浮层、看板还亮着
    # 游历/朋友圈/拍摄/副本，却被写成「日课完成」→ 任务级「成功」。改严后的完成条件：
    # 无未到账、无失败子任务、无失败的每周流程、100 进度真领到、收尾看板无残留未领卡，
    # 且至少有一份真收益（did_anything）。任何一条不满足都如实判「日课未完成」。
    final_board_ok = bool(after_board and after_board.get("is_board"))
    unclaimed = board_mod.unclaimed_card_labels(after_board)
    if not final_board_ok:
        parts.append("收尾读不到看板")
    elif unclaimed:
        parts.append("未做卡：" + "、".join(unclaimed))
    # 子任务自报「完成」但卡片仍是亮卡 = 游戏没记账（2026-12-19 实跑：朋友圈亮度 81→158、
    # 游历点了「奖励领取」，两张卡却一直是亮的，日课点停在 60）。这里只把矛盾点明，
    # **不动 ok/subtasks_ok**（终审仍是 unclaimed 那一条，判失败的口径不变）。
    if unclaimed:
        miscredited = [label for label in ("朋友圈", "游历")
                       if label in unclaimed and any(f"{label}完成" in n for n in notes)]
        if miscredited:
            parts.append("自报完成但卡片未记账：" + "、".join(miscredited))

    incomplete_reasons: List[str] = []
    if unverified:
        incomplete_reasons.append("领取未到账")
    if failed_subtasks:
        incomplete_reasons.append("子任务失败：" + "、".join(failed_subtasks))
    if not box_ok:
        incomplete_reasons.append("风云宝箱失败")
    if not carnival_ok:
        incomplete_reasons.append("风云狂欢礼失败")
    if not weekly_ok:
        incomplete_reasons.append("周活跃奖励失败")
    if not explore_ok:
        incomplete_reasons.append("探域寻珍失败")
    if not progress_ok:
        incomplete_reasons.append("100 进度未领到")
    if not final_board_ok:
        incomplete_reasons.append("收尾读不到看板")
    elif unclaimed:
        incomplete_reasons.append("未做卡：" + "、".join(unclaimed))
    if not did_anything:
        incomplete_reasons.append("零收益")

    body = "；".join(parts)
    if incomplete_reasons:
        # 摘要不许再写「日课完成」：零收益或半成品都如实说未完成，且按 ERROR 打。
        summary = f"日课未完成（{body}）"
        logger.error("%s %s", LOG_TAG, summary)
        # 此刻还没 ESC，屏幕上就是判错的那张看板：截图 + 标注图 + 当帧 OCR 与摘要
        # 严格同源。`extra` 带上逐卡状态与前后指纹，事后不必再靠猜。
        y._record_failure(
            logger, hwnd, "日课整体", summary, after_results,
            extra={
                "reasons": list(incomplete_reasons),
                "claims": claims,
                "claim_attempts": claim_attempts,
                "board_is_board": bool((after_board or {}).get("is_board")),
                "board_cards": [
                    {
                        "slot": int(card.get("slot", 0)),
                        "title": str(card.get("title") or ""),
                        "bright": card.get("bright"),
                        "claimable": bool(card.get("claimable")),
                        "claimed": bool(card.get("claimed")),
                        "looks_claimed": bool(board_mod._card_looks_claimed(card)),
                    }
                    for card in ((after_board or {}).get("cards") or [])
                ],
                "snap_before": [list(row) for row in (snap_before or ())],
                "snap_after": [list(row) for row in (snap_after or ())],
            },
        )
    else:
        summary = f"日课完成（{body}）"

    # _back_to_main_world 的契约是 (ok, detail, results) 三元组（nshm_youli）；
    # 这里曾按二元解包，收尾「回大世界」一走到就
    # too many values to unpack (expected 2)（2026-12-13 #802/#804）。
    # 顺序：先判定+取证（看板帧）→ 再回大世界。回大世界失败单独记一条，日课整体那条
    # 证据仍然有效，两条都留（不是重复记录：一条是结论，一条是收尾动作）。
    ok, detail, _results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "回大世界", detail, common._scan(logger, hwnd)[0])
        return False, detail
    return (False, summary) if incomplete_reasons else (True, summary)


# ── facade：对外符号面兼容重导出（mock 请 patch 符号归属模块）

from .nshm_daily_common import (  # noqa: F401
    ACTION_COOLDOWN_SEC,
    PAGE_SETTLE_SEC,
    _youli,
    _norm,
    _sleep,
    _stopped,
    _scan,
    _mean_brightness,
    _local_frac_box,
    _click_frac,
    _press_escape,
    _has_reward_popup,
)

from .nshm_daily_board import (  # noqa: F401
    CARD_COUNT,
    CARD_X_RANGE,
    CARD_Y_RANGE,
    CARD_SAMPLE_INSET,
    TITLE_BAND_Y,
    CLAIMABLE_MIN_BRIGHT,
    CLAIM_MARKER_MIN_HEIGHT_FRAC,
    CLAIM_POINT_DY,
    REFRESH_INSET,
    TOWN_CARD_TEXTS,
    YOULI_CARD_TEXTS,
    MOMENTS_CARD_TEXTS,
    FAVOR_CARD_TEXTS,
    PHOTO_CARD_TEXTS,
    SUBTASK_CARDS,
    SUBTASK_LABELS,
    card_boxes,
    slot_index_of,
    card_sample_box,
    claim_point,
    refresh_point,
    titles_by_slot,
    claim_marker_slots,
    claimed_marker_slots,
    build_cards,
    read_board,
    _board_snapshot,
    _claimable_count,
    _card_label,
    CLAIMED_BRIGHT_MAX,
    _card_looks_claimed,
    unclaimed_card_labels,
    subtask_key,
    plan_next_action,
    _ensure_board,
    _claim_one,
    _refresh_card,
)

from .nshm_daily_progress import (  # noqa: F401
    PROGRESS_REGION_FRAC,
    PROGRESS_100_TEXTS,
    PROGRESS_NODE_DY,
    PROGRESS_100_FALLBACK_FRAC,
    progress_100_point,
    _claim_progress_100,
)

from .nshm_daily_moments import (  # noqa: F401
    MOMENTS_PAGE_MARKERS,
    MOMENTS_PAGE_MIN_MARKERS,
    MOMENTS_TAB_TEXTS,
    MOMENTS_LIKE_REGION_FRAC,
    LIKE_ICON_DX_FRAC,
    LIKE_ICON_HALF_FRAC,
    LIKE_BRIGHT_DELTA,
    LIKE_MAX_ANCHORS,
    LIKE_MIN_CLICKS,
    COUNT_TEXT_RE,
    COUNT_TEXT_MAX_LEN,
    LIKE_ROW_TOL_FRAC,
    DEFAULT_MOMENTS_TIMEOUT_SEC,
    like_point,
    like_sample_box,
    _is_moments_page,
    like_anchors,
    _click_like_posts,
    _do_moments,
)

from .nshm_daily_favor import (  # noqa: F401
    DEFAULT_FAVOR_CONTACT,
    XIAOYUAN_PAGE_MARKERS,
    XIAOYUAN_PAGE_MIN_MARKERS,
    MEET_TEXTS,
    FAVOR_PAGE_MARKERS,
    FAVOR_PAGE_MIN_MARKERS,
    FAVOR_GIFT_TEXTS,
    GIFT_ACTION_TEXTS,
    GIFT_PAGE_MARKERS,
    GIFT_PAGE_MIN_MARKERS,
    XIAOYUAN_CONTACT_REGION_FRAC,
    XIAOYUAN_MEET_REGION_FRAC,
    FAVOR_GIFT_BTN_REGION_FRAC,
    GIFT_ACTION_REGION_FRAC,
    GIFT_CONFIRM_TEXTS,
    GIFT_CONFIRM_REGION_FRAC,
    GIFT_SLOT_POINTS_FRAC,
    GIFT_NAME_BAND_FRAC,
    GIFT_ACTION_POINT_FRAC,
    GIFT_COUNT_RE,
    FAVOR_EXIT_ESC_PRESSES,
    DEFAULT_FAVOR_TIMEOUT_SEC,
    _is_xiaoyuan_page,
    _is_gift_page,
    _is_favor_page,
    gift_count,
    gift_name_texts,
    _pick_gift,
    _do_favor,
    _run_favor_flow,
)

from .nshm_daily_photo import (  # noqa: F401
    PHOTO_PAGE_MARKERS,
    PHOTO_PAGE_MIN_MARKERS,
    PHOTO_RESULT_MARKERS,
    PHOTO_RESULT_MIN_MARKERS,
    PHOTO_SHUTTER_HINT_TEXTS,
    PHOTO_SHUTTER_HINT_REGION_FRAC,
    PHOTO_SHUTTER_POINT_FRAC,
    PHOTO_BLANK_CLOSE_FRAC,
    PHOTO_CLOSE_TRIES,
    PHOTO_CLOSE_BTN_FRAC,
    PHOTO_CLOSE_ESC_PRESSES,
    PHOTO_ENTER_TRIES,
    PHOTO_RESULT_WAIT_SEC,
    DEFAULT_PHOTO_TIMEOUT_SEC,
    _is_photo_page,
    _is_photo_result_page,
    _shutter_point,
    _press_enter_until_result,
    _close_photo_result,
    _do_photo,
    _run_photo_flow,
)

from .nshm_daily_town import (  # noqa: F401
    _do_town,
)

from .nshm_daily_youli import (  # noqa: F401
    _do_youli,
)

from .nshm_daily_carnival import (  # noqa: F401
    CARNIVAL_ENTRY_TEXTS,
    CARNIVAL_ENTRY_REGION_FRAC,
    CARNIVAL_ENTRY_LABEL_DY,
    CARNIVAL_ENTRY_POINT_FRAC,
    CARNIVAL_BADGE_REGION_FRAC,
    CARNIVAL_BADGE_RE,
    CARNIVAL_PAGE_MARKERS,
    CARNIVAL_PAGE_MIN_MARKERS,
    CARNIVAL_ACTION_REGION_FRAC,
    CARNIVAL_ACTION_POINT_FRAC,
    CARNIVAL_BUTTON_SETTLE_TRIES,
    CARNIVAL_BUTTON_SETTLE_POLL_SEC,
    CARNIVAL_UPGRADE_TEXTS,
    CARNIVAL_CLAIM_TEXTS,
    CARNIVAL_DONE_TEXTS,
    CARNIVAL_LOCKED_TEXTS,
    CARNIVAL_UPGRADE_TIMES,
    CARNIVAL_UPGRADE_MAX,
    CARNIVAL_UPGRADE_SETTLE_SEC,
    CARNIVAL_CLAIM_TIMES,
    CARNIVAL_CLAIM_MAX,
    CARNIVAL_EXIT_ESC_PRESSES,
    DEFAULT_CARNIVAL_TIMEOUT_SEC,
    CARNIVAL_CONFIRM_TEXTS,
    CARNIVAL_CONFIRM_REGION_FRAC,
    CARNIVAL_CONFIRM_CANCEL_TEXTS,
    CARNIVAL_CONFIRM_OK_TEXTS,
    CARNIVAL_CONFIRM_BUTTON_MAX_LEN,
    CARNIVAL_CONFIRM_CANCEL_POINT_FRAC,
    CARNIVAL_CONFIRM_OK_POINT_FRAC,
    CARNIVAL_UPGRADE_COUNT_RE,
    CARNIVAL_UPGRADE_COUNT_REGION_FRAC,
    CARNIVAL_WEEK_RESET_WEEKDAY,
    CARNIVAL_WEEK_RESET_HOUR,
    _is_carnival_page,
    carnival_entry_point,
    carnival_badge,
    carnival_button,
    _carnival_button_settled,
    carnival_upgrade_count,
    carnival_claim_confirm,
    is_claim_tail_window,
    _do_carnival_gift,
    _run_carnival_flow,
)

from .nshm_daily_weekly_box import (  # noqa: F401
    BOX_ENTRY_TEXTS,
    BOX_ENTRY_REGION_FRAC,
    BOX_ENTRY_LABEL_DY,
    BOX_ENTRY_POINT_FRAC,
    BOX_TAB_TEXTS,
    BOX_TAB_REGION_FRAC,
    BOX_BADGE_REGION_FRAC,
    BOX_BADGE_RE,
    BOX_PAGE_MARKERS,
    BOX_PAGE_MIN_MARKERS,
    BOX_RESULT_MARKERS,
    BOX_RESULT_MIN_MARKERS,
    BOX_OPEN_FIVE_TEXTS,
    BOX_OPEN_ONE_TEXTS,
    BOX_OPEN_REGION_FRAC,
    BOX_OPEN_FIVE_POINT_FRAC,
    BOX_OPEN_ONE_POINT_FRAC,
    BOX_RESULT_BTN_REGION_FRAC,
    BOX_RESULT_EXIT_TEXTS,
    BOX_RESULT_FIVE_TEXTS,
    BOX_RESULT_ONE_TEXTS,
    BOX_RESULT_EXIT_POINT_FRAC,
    BOX_RESULT_FIVE_POINT_FRAC,
    BOX_RESULT_ONE_POINT_FRAC,
    BOX_REMAIN_REGION_FRAC,
    BOX_REMAIN_RE,
    BOX_OWNED_RE,
    BOX_TIMES_RE,
    BOX_TIMES_REGION_FRAC,
    BOX_BAG_NUMBER_REGION_FRAC,
    BOX_BAG_REGION_FRAC,
    BOX_BAG_NUMBER_RE,
    BOX_BAG_LABEL_DY,
    BOX_BAG_POINTS_FRAC,
    BOX_REWARD_ICON_POINTS_FRAC,
    BOX_REWARD_ICON_REGION_FRAC,
    BOX_CLAIMED_TEXTS,
    BOX_OPEN_MAX_ROUNDS,
    BOX_RESULT_WAIT_SEC,
    BOX_OPEN_WAIT_SEC,
    BOX_OPEN_POLL_TRIES,
    BOX_ESC_RECOVER_TRIES,
    DEFAULT_WEEKLY_BOX_TIMEOUT_SEC,
    _is_box_page,
    _is_box_result_page,
    box_entry_point,
    box_badge,
    box_owned_count,
    box_remaining_count,
    box_open_times,
    box_text_point,
    box_open_button,
    box_result_button,
    box_bag_points,
    box_claimed_marks,
    _do_weekly_box,
    _escape_recover,
    _click_and_close_popup,
    _run_weekly_box_flow,
)

from .nshm_daily_weekly_activity import (  # noqa: F401
    WEEKLY_ACTIVITY_TEXTS,
    WEEKLY_ACTIVITY_COLLAPSED_TEXTS,
    WEEKLY_ACTIVITY_REGION_FRAC,
    WEEKLY_ACTIVITY_CLAIMABLE_TEXTS,
    WEEKLY_ACTIVITY_ICON_DY,
    WEEKLY_ACTIVITY_NODE_MATCH_DX,
    WEEKLY_ACTIVITY_MAX_CLAIMS,
    WEEKLY_ACTIVITY_POLL_TRIES,
    WEEKLY_ACTIVITY_POLL_INTERVAL_SEC,
    DEFAULT_WEEKLY_ACTIVITY_TIMEOUT_SEC,
    weekly_activity_claim_points,
    _do_weekly_activity,
    _run_weekly_activity_flow,
)

from .nshm_daily_explore import (  # noqa: F401
    EXPLORE_ENTRY_TEXTS,
    EXPLORE_ENTRY_REGION_FRAC,
    EXPLORE_ENTRY_LABEL_DY,
    EXPLORE_ENTRY_POINT_FRAC,
    EXPLORE_BADGE_REGION_FRAC,
    EXPLORE_BADGE_RE,
    EXPLORE_PAGE_MARKERS,
    EXPLORE_PAGE_MIN_MARKERS,
    EXPLORE_CLAIM_REGION_FRAC,
    EXPLORE_CLAIMABLE_TEXTS,
    EXPLORE_CLAIM_EXCLUDE_TEXTS,
    EXPLORE_CLAIM_MAX_LEN,
    EXPLORE_CHEST_OFFSET_FRAC,
    EXPLORE_NODE_MATCH_DX,
    EXPLORE_NODE_MATCH_DY,
    EXPLORE_CLOSE_BTN_FRAC,
    EXPLORE_MAX_CLAIMS,
    EXPLORE_POLL_TRIES,
    EXPLORE_POLL_INTERVAL_SEC,
    EXPLORE_EXIT_ESC_PRESSES,
    EXPLORE_ESC_RECOVER_TRIES,
    DEFAULT_EXPLORE_TIMEOUT_SEC,
    _is_explore_page,
    explore_badge,
    explore_entry_point,
    explore_claim_points,
    explore_chest_point,
    _do_explore,
    _run_explore_flow,
)
