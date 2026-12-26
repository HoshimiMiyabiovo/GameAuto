# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板 每周「风云狂欢礼」子任务（2026-12-18 接入，四张实机帧）。

## 每周「风云狂欢礼」（2026-12-18 接入，四张实机帧）

用户口径（2026-12-18）：「逆水寒任务，每周日日课界面看到右下角 5/1，点一下风云狂欢礼
那个箱子，升级五次，最后变为领取。领完两次 esc 回主界面。」它长在青崖书看板上而不是
五张推荐卡里，所以是看板层的一个**独立动作**（`_do_carnival_gift`），不参与
`plan_next_action` 的卡轮转：

1. **入口 = 看板右下角**：箱子标签「风云狂欢礼」+ 右上角「新」角标 + 箱子下方
   「5/1」（升级次数 / 可领次数；左边那格「探域寻珍 4/8」是另一个箱子，别点错）。
   点标签正下方 `CARNIVAL_ENTRY_LABEL_DY` 处（实测标签中心→箱子中心差 0.083×窗高），
   OCR 认不到标签才用实测比例 `CARNIVAL_ENTRY_POINT_FRAC`。
2. **面板判据 `_is_carnival_page`**：专属标记 ≥2（本周已获得升级次数 / 当前礼包 /
   概率获得以下奖励 / 升级礼包）。**刻意不认「风云狂欢礼」**——看板右下角就写着这五个
   字，单词裸判会把看板认成面板。
3. **按钮状态机**：右下角那颗按钮的文案就是状态——「升级礼包」= 还能升级，
   「领取」= 到了能领的阶段，「已领取/已结束」= 本周做完了。所以**不数点击数**，
   循环「读按钮文案 → 点一下 → 再读」，一直点到文案变成「领取」为止
   （`CARNIVAL_UPGRADE_MAX` 是熔断上限，防 OCR 漏读时无限空点）；按钮文案一次都
   读不出时只盲点一次兜底（`CARNIVAL_ACTION_POINT_FRAC`），仍读不出就如实失败。
   **注意「领取」≠ 升级次数已满**（2026-12-19 实帧 3/5 就是「领取」）：该不该真领
   得看顶部次数行，见第 4 条。**unknown 先短轮询重扫**（2026-12-17 #872）：升级动画
   结束后面板淡入，`_wait_page` 可能凭两个正文标记提前放行，那一帧按钮区整块漏识；
   `_carnival_button_settled` 每 0.6s 重扫（最多 4 次）等面板落定。升级一次后按钮可能
   直接变「暂不可用」（`locked`），中途读到 locked 只收口为跳过领取、不再继续点。
4. **领取**：用户口径「领完两次」——按钮还是「领取」就继续点，最多
   `CARNIVAL_CLAIM_TIMES` 次。**成功判据是领奖浮层出现或按钮变成「已领取」**，
   只是「点了按钮」不写成功。
   **升级次数没满时的取舍（2026-12-19 #912 + 用户口径）**：按钮已经是「领取」但顶部
   「本周已获得升级次数 N/M」没满时，点了会先弹「本周可获取的礼包升级次数未达上限，
   是否确认领取当前礼包？」（左「Esc 取消」右「空格 确定」；实帧 3/5，剩下两次要靠
   条件行里还没达成的「获得2500风云令 / 获得7000风云令」）。按用户拍板：**没满就按
   「取消」**，把剩下的升级次数留给本周后面——只有**升满 M/M** 或**周日整天 /
   周一 04:00 重置前**（`is_claim_tail_window`）这个「本周最后一次能领」的尾声才点
   「确定」，免得整周礼包作废。次数行读不出时按「没满」保守处理，只有尾声窗口才领；
   确认框按正文认（`CARNIVAL_CONFIRM_TEXTS`），认不到正文就当没这个框，绝不凭
   「取消/确定」两个词乱点。跳过领取按「成功但无收益」收口（与「已领完」同一口径），
   并照常 ESC 两次回主界面——不要像 #912 那样提前 return 把确认框留在屏上。
5. **ESC 两次回主界面**：一次关面板、一次退青崖书；再用
   `nshm_youli._back_to_main_world` 以 HUD 锚点复核（它本身可重复调用，落在主世界
   就立刻返回），回到主世界后由看板 `_ensure_board` 按 F1 重开青崖书继续五卡。
6. **排队位置**：看板一打开就做它（`run_daily_board` 在五卡轮转**之前**调）——
   每周只有一次，不能被五卡循环和子任务预算挤掉；失败只记进摘要，不阻断五卡与
   100 进度（与小镇/游历同一口径）。本周已经领完（按钮「已领取」）时按
   「无需处理」收口，不写失败、也不算当日收益——别让空跑把死掉的日课写成成功。

调用 `board_mod.read_board` 读看板找入口；OCR/点击/等待/领奖浮层走 `nshm_daily_common`。
测试打桩口径：`_do_carnival_gift` / `_run_carnival_flow` / `carnival_button` /
`carnival_badge` / `carnival_entry_point` / `carnival_upgrade_count` /
`carnival_claim_confirm` / `is_claim_tail_window` / `_is_carnival_page` 都在本模块
patch；`read_board` 在 `nshm_daily_board` patch。
"""

from __future__ import annotations

import datetime
import re
import time
from typing import Dict, List, Optional, Sequence, Tuple

from . import nshm_daily_board as board_mod
from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG, PAGE_SETTLE_SEC


# ── 每周「风云狂欢礼」（2026-12-18 接入，看板右下角箱子）─────────────────────
# 入口：青崖书看板右下角「风云狂欢礼」箱子（右边是「新」角标，箱子下方写「5/1」=
# 升级次数 / 可领次数；左边那格「探域寻珍 4/8」是另一个箱子，区域限定把它排除掉）。
CARNIVAL_ENTRY_TEXTS = ("风云狂欢礼",)
# 右下角区域：x 从 0.62 起——「风云狂欢礼」标签实测中心 (0.882, 0.837)，探域寻珍
# 标签在 0.79，两者都在这一带，靠下面的纵向/标签定位区分，不靠这一层。
CARNIVAL_ENTRY_REGION_FRAC = (0.62, 0.70, 1.0, 1.0)
# 标签中心 → 箱子中心：实测差 0.083×窗高（1919×1079 帧：标签 y 0.837、箱子 y 0.920）
CARNIVAL_ENTRY_LABEL_DY = 0.083
# 实测箱子中心（OCR 认不到标签时才用）
CARNIVAL_ENTRY_POINT_FRAC = (0.9030, 0.9200)
# 「5/1」角标区域：只取 x≥0.86，把左边「探域寻珍 4/8」挡在外面
CARNIVAL_BADGE_REGION_FRAC = (0.86, 0.86, 1.0, 1.0)
CARNIVAL_BADGE_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")
# 面板专属标记：实帧顶部「本周已获得升级次数 5 / 5」+ 条件行、左侧「当前礼包」、
# 中段「概率获得以下奖励」、右下按钮「升级礼包」。**刻意不收「风云狂欢礼」**——
# 看板右下角就写着这五个字，单词裸判会把看板认成面板。
CARNIVAL_PAGE_MARKERS = ("本周已获得升级次数", "当前礼包", "概率获得以下奖励", "升级礼包")
CARNIVAL_PAGE_MIN_MARKERS = 2
# 按钮区域：面板右下角（实测「升级礼包」按钮中心约 (0.870, 0.772)；
# 2026-12-15 locked 帧「按钮暂不可用」(0.861,0.692)、「周六05：00开放领取」
# (0.867,0.756) 也都在带内，区域比例本身没问题）
CARNIVAL_ACTION_REGION_FRAC = (0.55, 0.64, 1.0, 0.94)
CARNIVAL_ACTION_POINT_FRAC = (0.8700, 0.7720)
# unknown 时短轮询重扫：升级动画/「升级成功」结束后面板淡入，`_wait_page` 凭
# 「本周已获得升级次数」+「当前礼包」两个标记就放行，那一帧正文读得很干净、右下
# 按钮区却可能整块漏识（2026-12-17 11:46 #872：9 框里按钮为 0，隔 0.6s 即完整）。
CARNIVAL_BUTTON_SETTLE_TRIES = 4
CARNIVAL_BUTTON_SETTLE_POLL_SEC = 0.6
CARNIVAL_UPGRADE_TEXTS = ("升级礼包", "升级")
CARNIVAL_CLAIM_TEXTS = ("领取",)
# 「已领取 / 已结束」这类终态：先于「领取」判，否则「已领取」会被当成还能领
CARNIVAL_DONE_TEXTS = ("已领取", "已领", "已结束", "已刷新")
# 「按钮暂不可用 / 周六05:00开放领取」：未到开放时间/升级条件（2026-12-15 11:12 实跑
# 帧，本周升级次数 2/5）。旧实现把「开放领取」里的「领取」当成可点按钮连点两次报失败；
# 这两个词优先于「领取」判，命中即按「未开放，跳过」处理（不是失败，也不算收益）。
CARNIVAL_LOCKED_TEXTS = ("按钮暂不可用", "开放领取")
# 用户口径「升级五次」→ 5；熔断上限留 8 次（OCR 偶尔漏读文案，多点两次无副作用，
# 按钮变「领取」后循环会自己停）
CARNIVAL_UPGRADE_TIMES = 5
CARNIVAL_UPGRADE_MAX = 8
# 点完「升级礼包」后要等**全屏升级动画**演完、面板回来才能判页：2026-12-14 实机
# 07:23:21 点下去，+1.8s 扫到的是只有「AR」「4」两个噪声框的金色开箱动画，
# +2.4s 是「升级成功」，约 +3~4s 面板才回来。旧实现点完只等 ACTION_COOLDOWN_SEC
# 就判页 → 把正常动画判成「升级后不在面板了」并落 #807。
CARNIVAL_UPGRADE_SETTLE_SEC = 12.0
# 用户口径「领完两次」（面板上最多两次领取），熔断 3 次
CARNIVAL_CLAIM_TIMES = 2
CARNIVAL_CLAIM_MAX = 3
# 收尾 ESC 次数：用户口径「两次 esc 回主界面」（一次关面板、一次退青崖书）
CARNIVAL_EXIT_ESC_PRESSES = 2
DEFAULT_CARNIVAL_TIMEOUT_SEC = 150.0

# ── 领取二次确认框 + 「升级次数还没满」的取舍（2026-12-19 实跑 #912）──────────
# 面板按钮**已经是「领取」**、但本周升级次数没满时（#912 实帧 3/5，条件行里
# 「获得2500风云令」「获得7000风云令」还是 0/1），点「领取」游戏不直接发奖，先弹一个
# 「提示」框：「本周可获取的礼包升级次数未达上限，是否确认领取当前礼包？」
# 左边「Esc 取消」、右边「空格 确定」。旧实现不认这个框（`_has_reward_popup` 只认
# 「恭喜获得/获得物品」），按钮区又照样读到「领取」，于是判「没领到」再点一次、
# 还提前 return 跳过了 ESC 收尾，把确认框留在屏上——落 #912。
# 也顺带纠正一个旧假设：按钮变「领取」≠ 本周升级次数已升满（#912 帧 3/5 就是「领取」），
# 判「该不该领」必须读顶部「本周已获得升级次数 N/M」这一行。
CARNIVAL_CONFIRM_TEXTS = ("是否确认领取当前礼包", "升级次数未达上限", "可获取的礼包升级次数")
CARNIVAL_CONFIRM_REGION_FRAC = (0.20, 0.30, 0.85, 0.70)
CARNIVAL_CONFIRM_CANCEL_TEXTS = ("取消",)
# 只认「确定」：正文「是否**确认**领取当前礼包」里也有「确认」，收进词表会把正文当成
# 确定按钮点（第一次跑套件就是这么点歪的）。按钮框还要求整串 ≤ 6 字（「空格确定」4 字）。
CARNIVAL_CONFIRM_OK_TEXTS = ("确定",)
CARNIVAL_CONFIRM_BUTTON_MAX_LEN = 6
# 弹框按钮实测（#912 取证帧 1919×1079）：取消 / Esc 取消 中心约 (0.355, 0.523)、
# 确定 / 空格 确定 中心约 (0.612, 0.523)。OCR 认不到按钮文字才用。
CARNIVAL_CONFIRM_CANCEL_POINT_FRAC = (0.3550, 0.5230)
CARNIVAL_CONFIRM_OK_POINT_FRAC = (0.6120, 0.5230)
# 顶部次数行「本周已获得升级次数3/5」（实帧 OCR 不带空格，也兼容「3 / 5」）
CARNIVAL_UPGRADE_COUNT_RE = re.compile(r"本周已获得升级次数\D{0,4}?(\d+)\s*/\s*(\d+)")
CARNIVAL_UPGRADE_COUNT_REGION_FRAC = (0.20, 0.06, 0.85, 0.20)
# 周重置 = **周一 04:00**（用户 2026-12-19 口径「应该是周一四点重置」）。可领窗口从
# 周六 05:00 开到下周一 04:00，所以「本周最后一次能领」= 周日整天 + 周一 04:00 前。
# 除了这个尾声窗口，次数没满就按「取消」处理：把剩下的升级次数留给本周后面的进度，
# 别用 3/5 这一档提前把礼包领走。
CARNIVAL_WEEK_RESET_WEEKDAY = 0  # datetime.weekday() 的周一
CARNIVAL_WEEK_RESET_HOUR = 4


def _is_carnival_page(results: Sequence[Dict]) -> bool:
    """风云狂欢礼面板：专属标记 ≥2（本周已获得升级次数/当前礼包/概率获得以下奖励/升级礼包）。

    **刻意不认「风云狂欢礼」**——青崖书看板右下角就写着这五个字，单词裸判会把看板
    认成面板。标记里那四个词只在面板里出现（顶部次数行、左侧「当前礼包」、
    中段「概率获得以下奖励」、右下按钮），看板/游历/小镇/朋友圈页都没有。
    """
    texts = common._youli()._texts(results)
    return common._youli()._count_markers(texts, CARNIVAL_PAGE_MARKERS) >= CARNIVAL_PAGE_MIN_MARKERS


# ── 风云狂欢礼：入口点 / 角标 / 按钮状态（纯函数，实机帧量出来的比例）─────────

def carnival_entry_point(results: Sequence[Dict], region) -> Tuple[float, float]:
    """看板右下角「风云狂欢礼」箱子的点击点（窗口比例）。

    实帧里箱子在「风云狂欢礼」标签**正下方** `CARNIVAL_ENTRY_LABEL_DY`（0.083×窗高）
    处——点标签本身或右上角「新」角标都不会打开面板，必须落到箱子上。OCR 认不到
    标签（或标签被角标挡掉半个字）时退回实测比例 `CARNIVAL_ENTRY_POINT_FRAC`。
    """
    x0, y0, x1, y1 = CARNIVAL_ENTRY_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not any(common._norm(w) in text for w in CARNIVAL_ENTRY_TEXTS):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        return (cx, min(0.995, cy + CARNIVAL_ENTRY_LABEL_DY))
    return CARNIVAL_ENTRY_POINT_FRAC


def carnival_badge(results: Sequence[Dict], region) -> Optional[Tuple[int, int]]:
    """看板右下角箱子下方的「5/1」角标 → (升级次数, 可领次数)；读不到返回 None。

    用户口径里的「右下角 5/1」就是它：`5` = 本周拿到的升级次数、`1` = 可领次数。
    两格都是 0 说明本周已经做完，可以不开面板直接跳过（少一次进页面）。
    左侧「探域寻珍 4/8」同样长成 `N/M` 的样子，靠 `CARNIVAL_BADGE_REGION_FRAC`
    的 x≥0.86 把它挡在外面。
    """
    x0, y0, x1, y1 = CARNIVAL_BADGE_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        match = CARNIVAL_BADGE_RE.match(common._norm(str(item.get("text") or "")))
        if not match:
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        try:
            return int(match.group(1)), int(match.group(2))
        except (TypeError, ValueError):
            continue
    return None


def carnival_button(
    results: Sequence[Dict], region,
) -> Tuple[str, Optional[Tuple[float, float]]]:
    """面板右下角那颗按钮 → (状态, 点击点比例)。

    状态就是按钮文案：`upgrade`（「升级礼包」）/ `claim`（「领取」）/
    `done`（「已领取」「已结束」）/ `locked`（「按钮暂不可用 / 开放领取」，未开放）/
    `unknown`（这块区域一个字都没认出来）。
    **先判 locked / done 再判 claim**：否则「已领取」「周六05:00开放领取」里的「领取」
    都会被当成还能再领一次（后者 2026-12-15 实跑把未开放的面板连点两次报失败）。
    只在这块区域里认字，避开面板中段「概率获得以下奖励」里的奖励名。
    """
    x0, y0, x1, y1 = CARNIVAL_ACTION_REGION_FRAC
    hits: Dict[str, Tuple[float, float]] = {}
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not text:
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        point = (cx, cy)
        if any(common._norm(w) in text for w in CARNIVAL_LOCKED_TEXTS):
            hits.setdefault("locked", point)
        elif any(common._norm(w) in text for w in CARNIVAL_DONE_TEXTS):
            hits.setdefault("done", point)
        elif any(common._norm(w) in text for w in CARNIVAL_CLAIM_TEXTS):
            hits.setdefault("claim", point)
        elif any(common._norm(w) in text for w in CARNIVAL_UPGRADE_TEXTS):
            hits.setdefault("upgrade", point)
    for state in ("locked", "done", "claim", "upgrade"):
        if state in hits:
            return state, hits[state]
    return "unknown", None


def _carnival_button_settled(
    logger, hwnd, results: Sequence[Dict], region, stop_check,
) -> Tuple[str, Optional[Tuple[float, float]], Sequence[Dict], object]:
    """读按钮文案；unknown 时短轮询重扫，等面板淡入落定再定论。

    2026-12-17 11:46 实机 #872：点完「升级礼包」→「升级成功」过后面板淡入，
    `_wait_page` 见到「本周已获得升级次数3/5」+「当前礼包」就返回；这一帧正文读得
    很干净，右下按钮区却整块漏识（按钮还没渲染/被淡入压住），`carnival_button`
    返回 unknown。旧实现据此在升级过一次后直接收口，把一次已经成功的升级写成
    「既没升级也没领取」。unknown 不再立刻当终局：每 0.6s 重扫一帧（有上限），
    仍读不出才交回调用方按 unknown 处理（盲点一次/如实失败）。
    """
    state, btn = carnival_button(results, region)
    for _ in range(CARNIVAL_BUTTON_SETTLE_TRIES):
        if state != "unknown" or common._stopped(stop_check):
            break
        if not common._sleep(CARNIVAL_BUTTON_SETTLE_POLL_SEC, stop_check):
            break
        fresh, _image, fresh_region = common._scan(logger, hwnd)
        if fresh_region is None:
            break
        results, region = fresh, fresh_region
        state, btn = carnival_button(results, region)
    return state, btn, results, region


def carnival_upgrade_count(
    results: Sequence[Dict], region,
) -> Optional[Tuple[int, int]]:
    """面板顶部「本周已获得升级次数 3/5」→ (3, 5)；读不到返回 None。

    这条行是**唯一**能区分「已升满、该领」和「没满、但按钮已经写着领取」的证据：
    2026-12-19 #912 实帧里次数只有 3/5，右下角按钮却已经是「领取」（剩下两次要靠
    条件行里还没达成的「获得2500风云令 / 获得7000风云令」拿到）。旧实现只看按钮文案，
    把「3/5 + 领取」当成「该领了」直接点下去，撞上游戏的确认框。
    """
    x0, y0, x1, y1 = CARNIVAL_UPGRADE_COUNT_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        match = CARNIVAL_UPGRADE_COUNT_RE.search(common._norm(str(item.get("text") or "")))
        if not match:
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        try:
            return int(match.group(1)), int(match.group(2))
        except (TypeError, ValueError):
            continue
    return None


def carnival_claim_confirm(
    results: Sequence[Dict], region,
) -> Optional[Dict[str, Tuple[float, float]]]:
    """「本周可获取的礼包升级次数未达上限，是否确认领取当前礼包？」这个确认框。

    命中返回 `{"cancel": (窗口x, 窗口y), "ok": (窗口x, 窗口y)}`（都是窗口比例，
    直接喂 `_click_frac`）；不是这个框返回 None。

    认框**必须靠正文**（`CARNIVAL_CONFIRM_TEXTS`）：光有「取消 / 确定」两个词不算，
    别的面板（赠礼二次确认之类）也有。正文认不到就当没这个框，宁可走原来的
    「点了没到账」也不乱点确定——按 2026-12-19 用户口径，点「确定」= 用当前档位
    提前领走，剩下的升级次数作废，不能猜。
    """
    items: List[Tuple[str, Dict]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if text:
            items.append((text, item))
    if not any(any(common._norm(w) in text for w in CARNIVAL_CONFIRM_TEXTS)
               for text, _item in items):
        return None

    def point(words, fallback: Tuple[float, float]) -> Tuple[float, float]:
        x0, y0, x1, y1 = CARNIVAL_CONFIRM_REGION_FRAC
        for text, item in items:
            # 正文行（含「是否确认领取当前礼包」）先排除，再看是不是按钮：
            # 正文字数也远超 CARNIVAL_CONFIRM_BUTTON_MAX_LEN。
            if any(common._norm(w) in text for w in CARNIVAL_CONFIRM_TEXTS):
                continue
            if len(text) > CARNIVAL_CONFIRM_BUTTON_MAX_LEN:
                continue
            if not any(common._norm(w) in text for w in words):
                continue
            fb = common._local_frac_box(item, region)
            if fb is None:
                continue
            cx = (fb[0] + fb[2]) / 2.0
            cy = (fb[1] + fb[3]) / 2.0
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                return cx, cy
        return fallback

    return {
        "cancel": point(CARNIVAL_CONFIRM_CANCEL_TEXTS, CARNIVAL_CONFIRM_CANCEL_POINT_FRAC),
        "ok": point(CARNIVAL_CONFIRM_OK_TEXTS, CARNIVAL_CONFIRM_OK_POINT_FRAC),
    }


def is_claim_tail_window(now: Optional[datetime.datetime] = None) -> bool:
    """现在是不是「本周最后一次能领」的尾声（周重置周一 04:00）。

    用户 2026-12-19 口径：「应该是周一四点重置」。可领窗口从周六 05:00 开到下周一
    04:00，所以**周日整天 + 周一 04:00 前**都是「再不确认领取就要作废」的尾声——
    这期间即使升级次数没满也点「确定」把礼包领走；其余日子没满就按「取消」，
    把剩下的升级次数留给本周后面的周课点/风云令进度。
    """
    now = now or datetime.datetime.now()
    weekday = now.weekday()
    if weekday == 6:  # 周日
        return True
    return weekday == CARNIVAL_WEEK_RESET_WEEKDAY and now.hour < CARNIVAL_WEEK_RESET_HOUR


def _do_carnival_gift(
    logger, hwnd, step, rect, stop_check, deadline: Optional[float] = None,
) -> Tuple[bool, str, bool]:
    """每周「风云狂欢礼」：右下角箱子 → 升级礼包点到变「领取」→ 领取 → ESC×2。

    返回 (是否成功, 说明, 是否真拿到收益)。「本周已领完」算成功但**不算收益**——
    否则一次空跑会把整个日课写成「有收益」，正是 12-16 那次「小镇空跑写成完成」的同款坑。

    外层 try/except 与 `_do_favor` / `_do_photo` 同口径：先取证再转成失败文案，
    不让异常冲出 `run_daily_board` 把五卡与 100 进度一起带走。
    """
    try:
        return _run_carnival_flow(logger, hwnd, step, rect, stop_check, deadline)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块日课崩掉
        detail = f"风云狂欢礼子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            common._youli()._record_failure(
                logger, hwnd, "风云狂欢礼子流程异常", detail, common._scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 风云狂欢礼异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail, False


def _run_carnival_flow(logger, hwnd, step, rect, stop_check, deadline=None):  # noqa: C901
    y = common._youli()
    cfg = step.get("carnival")
    cfg = dict(cfg) if isinstance(cfg, dict) else {}
    if cfg.get("enabled") is False:
        return True, "风云狂欢礼在步骤参数里关了（跳过）", False
    try:
        timeout = float(cfg.get("timeout_sec") or step.get("carnival_timeout_sec")
                        or DEFAULT_CARNIVAL_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_CARNIVAL_TIMEOUT_SEC
    if deadline:
        # 看板总预算只剩下一点时别硬塞：给多少算多少，但不低于 20s 的下限
        timeout = min(timeout, max(20.0, deadline - time.time()))
    deadline = time.time() + max(20.0, timeout)
    try:
        upgrade_cap = max(2, int(cfg.get("upgrade_times") or CARNIVAL_UPGRADE_MAX))
    except (TypeError, ValueError):
        upgrade_cap = CARNIVAL_UPGRADE_MAX
    try:
        claim_cap = min(CARNIVAL_CLAIM_MAX,
                        max(1, int(cfg.get("claim_times") or CARNIVAL_CLAIM_TIMES)))
    except (TypeError, ValueError):
        claim_cap = CARNIVAL_CLAIM_TIMES

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str, bool]:
        """失败即取证（走统一取证链，flow_key=NSHM_DAILY / game_key=nshm）。"""
        try:
            sample = results if results is not None else common._scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 风云狂欢礼取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail, False

    # 1) 看板右下角入口。角标「5/1」只是**记录**（用户口径里先看到的就是它），
    #    不用它做跳过的闸门：面板里按钮文案才是权威状态，天天走同一条路才不会
    #    「版式变了却几个月没发现」。
    board = board_mod.read_board(logger, hwnd)
    if board is None:
        return fail("读青崖书看板", "读不到青崖书看板（OCR/截图失败）")
    if not board["is_board"]:
        return fail("读青崖书看板", "当前不在青崖书看板，找不到风云狂欢礼入口",
                    board["results"])
    badge = carnival_badge(board["results"], board["region"])
    if badge is not None:
        logger.info("%s 看板右下角角标 %d/%d（升级次数/可领次数）", LOG_TAG, badge[0], badge[1])
    entry = carnival_entry_point(board["results"], board["region"])
    logger.info("%s 点风云狂欢礼箱子 @ 比例 %s", LOG_TAG,
                (round(entry[0], 4), round(entry[1], 4)))
    if not common._click_frac(logger, rect, entry):
        return fail("进风云狂欢礼", "点箱子失败（前台归属闸拒绝/坐标异常）", board["results"])
    if not common._sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止", False
    ok, results = y._wait_page(
        logger, hwnd, _is_carnival_page, stop_check,
        min(15.0, max(5.0, deadline - time.time())),
    )
    if not ok:
        return fail("进风云狂欢礼",
                    "点箱子后没认出风云狂欢礼面板"
                    "（本周已获得升级次数/当前礼包/概率获得以下奖励）", results)
    results, _image, region = common._scan(logger, hwnd)
    if region is None or not _is_carnival_page(results):
        return fail("读风云狂欢礼面板", "面板读不到（OCR/截图失败）", results)

    # 2) 升级：按钮文案就是状态——「升级礼包」→ 点；变「领取」就停。
    #    不数点击数（用户口径是五次，但状态机自己会停在按钮改名的那一刻）。
    upgrades = 0
    state, btn, results, region = _carnival_button_settled(
        logger, hwnd, results, region, stop_check)
    if common._stopped(stop_check):
        return False, "用户停止", False
    locked = state == "locked"
    if locked:
        logger.info("%s 风云狂欢礼按钮暂不可用（未到开放时间/条件），跳过升级与领取", LOG_TAG)
    while not locked:
        if common._stopped(stop_check):
            return False, "用户停止", False
        state, btn, results, region = _carnival_button_settled(
            logger, hwnd, results, region, stop_check)
        if common._stopped(stop_check):
            return False, "用户停止", False
        if state == "locked":
            # 升级一次后按钮可能直接变「暂不可用」（2026-12-17 实机：2/5→3/5 后
            # 周六 05:00 才开放领取），此时停止升级与领取，不能拿旧 locked 继续点。
            logger.info("%s 风云狂欢礼按钮变为暂不可用（未到开放时间/条件），"
                        "停止升级并跳过领取", LOG_TAG)
            locked = True
            break
        if state in ("claim", "done"):
            break
        if state == "unknown" and upgrades >= 1:
            # 已经点过一次还是认不出文案：不再盲点，交给下面的收口如实报告
            break
        if upgrades >= upgrade_cap:
            return fail("风云狂欢礼升级",
                        f"点了 {upgrades} 次按钮仍未变成「领取」"
                        "（可能本周升级次数不足或按钮版式改了）", results)
        if time.time() > deadline:
            return fail("风云狂欢礼升级", f"升级阶段超过预算（已点 {upgrades} 次）", results)
        point = btn or CARNIVAL_ACTION_POINT_FRAC
        logger.info("%s 点「升级礼包」（第 %d 次，按钮文案 %s）@ 比例 %s", LOG_TAG,
                    upgrades + 1, state, (round(point[0], 4), round(point[1], 4)))
        if not common._click_frac(logger, rect, point):
            return fail("风云狂欢礼升级", "点「升级礼包」失败（前台归属闸拒绝/坐标异常）",
                        results)
        upgrades += 1
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
        y._dismiss_popups(logger, hwnd, stop_check)
        # 升级会放一段全屏动画（+「升级成功」），面板要几秒后才回来：等它回来再判页，
        # 别拿动画帧判「不在面板了」（2026-12-14 实机 #807）。
        ok_settle, results = y._wait_page(
            logger, hwnd, _is_carnival_page, stop_check,
            min(CARNIVAL_UPGRADE_SETTLE_SEC, max(2.0, deadline - time.time())),
        )
        region = y._rect(hwnd)
        if region is None:
            return fail("风云狂欢礼升级", "升级后截不到窗口", results)
        if not ok_settle:
            return fail("风云狂欢礼升级",
                        f"升级后 {CARNIVAL_UPGRADE_SETTLE_SEC:.0f}s 内没回到风云狂欢礼面板"
                        "（可能点飞/弹窗未关/动画未结束）", results)
    logger.info("%s 升级阶段结束（点了 %d 次，按钮文案 %s）", LOG_TAG, upgrades, state)

    # 3) 领取：用户口径「领完两次」——按钮还是「领取」就继续点，上限 claim_cap。
    #    成功判据是**领奖浮层出现或按钮变「已领取」**，点了按钮本身不算。
    #    2026-12-19 实跑（#912）多一道取舍：顶部次数行没满（实帧 3/5）时按钮**也**写着
    #    「领取」，点下去游戏先弹「本周可获取的礼包升级次数未达上限，是否确认领取当前
    #    礼包？」。用户 2026-12-19 口径（B 方案）：没满就按「取消」，把剩下几次升级留给
    #    本周后面；只有**升满 M/M** 或**周日整天 / 周一 04:00 前**这个「最后一次能领」
    #    的尾声才点「确定」，免得整周礼包作废。
    tail_window = is_claim_tail_window()
    claims = 0
    verified = 0
    skipped_unfilled = ""
    while claims < claim_cap:
        if common._stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            break
        state, btn = carnival_button(results, region)
        if state != "claim":
            break
        # 每次点之前都用**当前这一帧**的次数行重新判：按钮叫「领取」不代表升满了。
        count = carnival_upgrade_count(results, region)
        count_cap = count[1] if count else CARNIVAL_UPGRADE_TIMES
        full = bool(count) and count[0] >= count_cap
        if not full and not tail_window:
            if verified:
                # 已经领到过一次（次数行多半是领完重绘后漏读）：别把已有收益改写成
                # 「跳过」，直接收口走「领取 N 次」那一支。
                break
            skipped_unfilled = (
                f"本周已获得升级次数 {count[0]}/{count_cap} 未满，按口径不确认领取"
                "（留给本周后面的升级，周日晚/周一 04:00 前再领）"
                if count else
                "面板次数行读不出且不在「最后一次能领」窗口，点「领取」可能弹确认框，"
                "按口径不确认领取"
            )
            logger.info("%s %s", LOG_TAG, skipped_unfilled)
            break
        logger.info("%s 本周已获得升级次数 %s（%s）", LOG_TAG,
                    f"{count[0]}/{count_cap}" if count else "读不出",
                    "已升满" if full else "未满，已在最后一次能领窗口，会点确定")
        point = btn or CARNIVAL_ACTION_POINT_FRAC
        logger.info("%s 点「领取」（第 %d 次）@ 比例 %s", LOG_TAG, claims + 1,
                    (round(point[0], 4), round(point[1], 4)))
        if not common._click_frac(logger, rect, point):
            return fail("风云狂欢礼领取", "点「领取」失败（前台归属闸拒绝/坐标异常）", results)
        claims += 1
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
        after, _img, after_region = common._scan(logger, hwnd)
        # 确认框只会出现在「点了领取」之后：认出正文才处理，认不出就当没这个框
        # （继续走原来的「点了没到账」），绝不凭「取消/确定」两个词乱点。
        confirm = carnival_claim_confirm(after, after_region) if after_region else None
        if confirm is not None:
            # 用点完之后这一帧的次数行再判一次（框会把面板压暗，读不出就退回上一帧的）：
            after_count = carnival_upgrade_count(after, after_region) or count
            after_full = bool(after_count) and after_count[0] >= count_cap
            if after_full or tail_window:
                logger.info("%s 确认框点「确定」（%s）@ 比例 %s", LOG_TAG,
                            "已升满" if after_full else "已在最后一次能领窗口",
                            (round(confirm["ok"][0], 4), round(confirm["ok"][1], 4)))
                if not common._click_frac(logger, after_region, confirm["ok"]):
                    return fail("风云狂欢礼领取",
                                "点确认框「确定」失败（前台归属闸拒绝/坐标异常）", after)
                if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                    return False, "用户停止", False
                after, _img, after_region = common._scan(logger, hwnd)
            else:
                # 次数没满又不是尾声：按用户口径点「取消」。ESC 就是它的快捷键，
                # 比按坐标稳；关掉框后正常退面板，不判失败、也不算收益。
                logger.info("%s 确认框按「取消」（本周升级次数没满，不提前领）", LOG_TAG)
                common._press_escape(logger)
                if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                    return False, "用户停止", False
                if verified:
                    # 之前已经领到过一次：保留收益口径，不写成「跳过」
                    results, region = after, after_region or region
                    break
                skipped_unfilled = (
                    f"本周已获得升级次数 {after_count[0]}/{count_cap} 未满，"
                    "确认框按了「取消」（留给本周后面的升级，周日晚/周一 04:00 前再领）"
                    if after_count else
                    "确认框按了「取消」（次数行读不出，保守不提前领）"
                )
                results, region = after, after_region or region
                break
        popped = common._has_reward_popup(after)
        if popped:
            y._dismiss_popups(logger, hwnd, stop_check)
            after, _img, after_region = common._scan(logger, hwnd)
        if after_region is None:
            break
        after_state = carnival_button(after, after_region)[0]
        if popped or after_state == "done":
            verified += 1
        results, region = after, after_region
        if not _is_carnival_page(results):
            # 领完面板自己关了（或退回看板）：不再继续点
            break

    if claims and not verified and not skipped_unfilled:
        return fail("风云狂欢礼领取",
                    f"点了 {claims} 次「领取」，既没出领奖浮层也没变成「已领取」", results)

    # 4) 收尾：用户口径「两次 esc 回主界面」——一次关面板、一次退青崖书；
    #    再用可重复调用的 _back_to_main_world 以 HUD 锚点复核（已在主世界立刻返回）。
    for _ in range(CARNIVAL_EXIT_ESC_PRESSES):
        common._press_escape(logger)
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
    ok, back_detail, back_results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        return fail("风云狂欢礼后回大世界", back_detail, back_results)

    tail = f"ESC {CARNIVAL_EXIT_ESC_PRESSES} 次回主界面"
    if skipped_unfilled:
        return True, f"{skipped_unfilled}（{tail}）", False
    if locked:
        if upgrades:
            return True, (f"风云狂欢礼升级 {upgrades} 次后按钮暂不可用"
                          f"（未到开放时间/条件，跳过领取；{tail}）"), False
        return True, f"风云狂欢礼暂不可用（未到开放时间/条件，跳过；{tail}）", False
    if verified:
        return True, f"升级 {upgrades} 次后领取 {verified} 次（{tail}）", True
    if state == "unknown":
        if upgrades:
            detail = (f"已点 {upgrades} 次「升级礼包」，但面板右下角按钮文案读不出"
                      "（「升级礼包」「领取」都没认到），无法确认升级是否生效/能否领取")
        else:
            detail = ("面板右下角按钮文案读不出（「升级礼包」「领取」都没认到），"
                      "既没升级也没领取")
        return fail("风云狂欢礼", detail, results)
    if upgrades:
        return True, f"升级 {upgrades} 次，按钮已是「已领取」（本周领过了，{tail}）", False
    return True, f"本周风云狂欢礼已领完（按钮「已领取」），无需处理（{tail}）", False
