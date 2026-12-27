# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板 每周「风云宝箱」子任务（2026-12-13 接入，看板左侧箱子）。

## 每周「风云宝箱」（2026-12-13 接入，看板**左侧**箱子 + 福袋 + 开宝奖励）

用户口径（2026-12-13）：「每周日点那个宝箱，开启五次，再开五箱直到不足五箱，那就开
一箱，没有箱子就退出。左下角还有一排福袋随便点一个福袋图标，随后右上角就解锁了。
小图标都点一下，esc 返回日课页面。」它长在青崖书看板左侧，与右下角「风云狂欢礼」是
两个箱子，所以同样做成看板层的独立动作（`_do_weekly_box`），不参与卡轮转：

1. **入口 = 看板左侧**：「本周风云宝箱」标签正下方 0.177×窗高 的箱子
   （`box_entry_point`；标签下方还有「本周风云宝箱与风云礼袋 均已解锁至上限」长句，
   靠 `BOX_ENTRY_REGION_FRAC` 的纵向带避开；认不到标签用实测 `(0.172,0.329)`）。
2. **面板判据 `_is_box_page`**：专属标记 ≥2（本周开宝次数 / 本周解锁宝箱 /
   已拥有风云宝箱 / 风云宝箱获取途径 / 开启五次 / 开启一次 / 奖励预览）。**刻意
   不认「风云宝箱」「本周风云宝箱」**——看板入口与面板标题都写着；同时先排除
   开箱结果浮层（`_is_box_result_page`），避免浮层盖着面板时被当成面板继续点。
3. **开箱状态机**：面板先手开一次（已拥有 ≥5 → 「开启五次」，1~4 → 「开启一次」，
   0 → 不开）；进浮层后**只按右上角剩余箱数决策**：≥5 → 再开五箱、1~4 → 再开一箱、
   0 → 退出。**不看按钮灰不灰**——2026-12-13 实帧里剩 4 箱时「再开五箱」只是变灰，
   文字仍在，点它等于空点。熔断 `BOX_OPEN_MAX_ROUNDS=20`。
4. **硬证据**：顶部「本周开宝次数」开箱前后上涨，或浮层右上角真读到「风云宝箱：0」；
   都没有就如实失败（不认「点了开箱按钮就算开过」）。
5. **开宝奖励 / 福袋（2026-12-27 改顺序与闸门）**：先点右上角三颗开宝奖励小图标里
   **亮着的那几颗**（`BOX_REWARD_ICON_POINTS_FRAC` + 亮度闸
   `BOX_REWARD_ICON_LIT_MIN`：2026-12-27 实机帧实测可领的第三颗 198~205、前两颗
   「已领」97~107，取中点 160），亮的排前面、右边先点；**再**点左下四个风云礼袋
   （优先按袋下数字定位，认不到退实测点 `BOX_BAG_POINTS_FRAC`）。顺序为什么反了：
   已领/未解锁的小图标与礼袋点开只弹「委托令 / 风云礼袋」物品说明，先点它们会把后面
   那颗真可领的图标挡在弹层下面（12-27 四轮实跑：三颗全点、一个浮层都没弹）。
   **成功证据是「点了弹出领奖浮层」或「该图标光晕熄灭（亮度掉回暗档）」**；
   “已领”小字全窗 OCR 常读成“色领”，只做辅助计数；领完的袋子/图标再点没弹层、
   也不写失败。截图取不到时（亮度量不到）退回老口径「三颗都点一下」，不静默跳过。
6. **ESC 回日课页面**（用户口径）：ESC 关面板（没关掉再补一次），再用
   `nshm_youli._back_to_main_world` 以 HUD 锚点复核落在大世界；看板随后 `_ensure_board`
   按 F1 重开青崖书（停在看板上再按 F1 可能反把它关掉，所以先归位主世界）。

### 未知界面兜底

用户 2026-12-13 口径：「逆水寒执行过程中遇到不认识的界面/无法操作的未知节点可尝试
esc 回主界面。」本模块在风云宝箱链路里用 `_escape_recover` 兑现：点入口/开箱/收尾时
如果落到既不认识也不是可返回页面的状态，就 ESC 最多 `BOX_ESC_RECOVER_TRIES=2` 次，
停在面板/浮层/青崖书/主世界任一可识别页面就继续；仍认不出才取证失败。

调用 `board_mod.read_board` 读看板找入口；OCR/点击/等待/领奖浮层走 `nshm_daily_common`。
测试打桩口径：`_do_weekly_box` / `_run_weekly_box_flow` / `box_*` 纯函数 /
`_is_box_page` / `_is_box_result_page` / `_escape_recover` / `_click_and_close_popup`
都在本模块 patch；`read_board` 在 `nshm_daily_board` patch。
"""

from __future__ import annotations

import re
import time
from typing import Dict, List, Optional, Sequence, Tuple

from . import nshm_daily_board as board_mod
from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG, PAGE_SETTLE_SEC


# ── 每周日「风云宝箱」（2026-12-13 接入，看板左侧箱子 → 开箱 → 福袋 → 开宝奖励）──
# 用户口径：「每周日点那个宝箱，开启五次，再开五箱直到不足五箱，那就开一箱，没有箱子
# 就退出。左下角还有一排福袋随便点一个福袋图标，随后右上角就解锁了。小图标都点一下，
# esc 返回日课页面。」入口在青崖书看板**左侧**（右边那个是风云狂欢礼，别混）。
# 实测帧 1919×1079（2026-12-13 周日）：看板「本周风云宝箱」标签中心 (321,164)，箱子
# 中心 (330,355)，箱子右下角「15」= 已拥有箱数。
BOX_ENTRY_TEXTS = ("本周风云宝箱",)
# 只认标签那一行（0.152×窗高）：下面还有「本周风云宝箱与风云礼袋」长句（0.431），
# 不限定纵向会把那句当成入口。
BOX_ENTRY_REGION_FRAC = (0.02, 0.10, 0.34, 0.24)
# 标签中心 → 箱子中心：实测 (321,164) → (330,355)，差 0.177×窗高（点标签本身不开面板）
BOX_ENTRY_LABEL_DY = 0.177
# 实测箱子中心（OCR 认不到标签时才用）
BOX_ENTRY_POINT_FRAC = (0.1720, 0.3290)
# 看板左栏有「风云令 / 秘境宝库」两个页签（2026-12-15 手控：领完 100 日课点后左栏
# 自动切到「秘境宝库」并挂「可领取 / 打开」——此时「本周风云宝箱」标签不在场，
# 老代码退回 BOX_ENTRY_POINT_FRAC 点到的是秘境宝库图标）。找不到箱入口标签但能
# 看到「风云令」页签时，先点它切回风云令页再重读看板（已经在风云令页时点它无害）。
BOX_TAB_TEXTS = ("风云令",)
BOX_TAB_REGION_FRAC = (0.02, 0.70, 0.32, 0.80)
# 看板箱子右下角箱数角标（实测「15」在 (390,400)）；只做记录，不当跳过闸门
BOX_BADGE_REGION_FRAC = (0.16, 0.34, 0.27, 0.42)
BOX_BADGE_RE = re.compile(r"^(\d{1,3})$")
# 面板判据：专属标记 ≥2（顶部次数行 / 已拥有箱数 / 解锁进度 / 获取途径长句 /
# 两颗按钮）。**刻意不认「风云宝箱」**——看板左侧入口与面板标题都写着这四个字；
# 也不认「本周风云宝箱」——看板标签就是它。
BOX_PAGE_MARKERS = (
    "本周开宝次数", "本周解锁宝箱", "已拥有风云宝箱",
    "风云宝箱获取途径", "开启五次", "开启一次", "奖励预览",
)
BOX_PAGE_MIN_MARKERS = 2
# 开箱结果浮层：专属标记 ≥2（恭喜获得 / 再开五箱 / 再开一箱 / 退出）。
# 面板上没有「再开 X 箱」，两者互斥；「恭喜获得」单独也常在别的领奖浮层出现，
# 所以必须凑够两个才认。
BOX_RESULT_MARKERS = ("恭喜获得", "再开五箱", "再开一箱", "退出")
BOX_RESULT_MIN_MARKERS = 2
# 面板两颗按钮：OCR 把「开启」和「五次/一次」拆成两个框（实测 (1719,660)+(1719,694)），
# 所以按「五次」「一次」这两个词定位，再限定在面板右半（x≥0.72）避开别的文案。
BOX_OPEN_FIVE_TEXTS = ("开启五次", "五次")
BOX_OPEN_ONE_TEXTS = ("开启一次", "一次")
BOX_OPEN_REGION_FRAC = (0.72, 0.56, 1.0, 0.86)
BOX_OPEN_FIVE_POINT_FRAC = (0.8958, 0.6274)
BOX_OPEN_ONE_POINT_FRAC = (0.8275, 0.7702)
# 结果浮层三颗按钮（实测 退出 (539,983) / 再开一箱 (892,984) / 再开五箱 (1313,984)）
BOX_RESULT_BTN_REGION_FRAC = (0.15, 0.85, 0.85, 0.99)
BOX_RESULT_EXIT_TEXTS = ("退出",)
BOX_RESULT_FIVE_TEXTS = ("再开五箱",)
BOX_RESULT_ONE_TEXTS = ("再开一箱",)
BOX_RESULT_EXIT_POINT_FRAC = (0.2809, 0.9110)
BOX_RESULT_FIVE_POINT_FRAC = (0.6842, 0.9119)
BOX_RESULT_ONE_POINT_FRAC = (0.4649, 0.9119)
# 剩余箱数：浮层右上角「风云宝箱：13」（实测 (1614,134)）。限定 x≥0.70 是为了避开
# 面板中部的「已拥有风云宝箱:15」——后者也含「风云宝箱」四个字。
BOX_REMAIN_REGION_FRAC = (0.70, 0.03, 1.0, 0.22)
BOX_REMAIN_RE = re.compile(r"风云宝箱[：:]?(\d+)")
# 面板「已拥有风云宝箱:15」 / 顶部「本周开宝次数：0」——开箱前后的硬证据
BOX_OWNED_RE = re.compile(r"已拥有风云宝箱[：:]?(\d+)")
BOX_TIMES_RE = re.compile(r"本周开宝次数[：:]?(\d+)")
BOX_TIMES_REGION_FRAC = (0.70, 0.02, 1.0, 0.10)
# 左下风云礼袋：实测四个袋子中心 (376,928)/(526,928)/(676,928)/(826,928)，袋下数字
# 「4800/5100/5400/5700」在 (375,981) 一带；数字每帧会整体漂移 15px 左右（布局随
# 「风云令累积」数值宽度变化），所以优先按数字 x 定位再上提，认不到退回实测点。
# 袋/图标领完后会在图标上叠「已领」小字（只作辅助证据）。
BOX_BAG_NUMBER_REGION_FRAC = (0.15, 0.88, 0.52, 0.94)
BOX_BAG_REGION_FRAC = (0.15, 0.78, 0.50, 0.92)
BOX_BAG_NUMBER_RE = re.compile(r"^\d{3,5}$")
# 数字中心 → 袋中心：实测 981 → 928，差 0.049×窗高
BOX_BAG_LABEL_DY = -0.049
BOX_BAG_POINTS_FRAC = (
    (0.1962, 0.8601), (0.2744, 0.8601), (0.3525, 0.8601), (0.4307, 0.8601),
)
# 右上角「开宝奖励」三颗小图标：实测 已领 标签中心 (1547,132)/(1651,132)/(1755,132)
# （图标本体就在标签正下方，间距 104px）；OCR 常认不到图标本身，按实测点逐个点。
BOX_REWARD_ICON_POINTS_FRAC = (
    (0.8061, 0.1223), (0.8603, 0.1223), (0.9145, 0.1223),
)
BOX_REWARD_ICON_REGION_FRAC = (0.75, 0.08, 1.0, 0.18)
# 「已领」标签（袋/图标领完后出现）：只作辅助证据——全窗 OCR 对小字常读成
# 「色领」，所以真正判成功的是「恭喜获得」浮层，而不是这两个字
BOX_CLAIMED_TEXTS = ("已领",)
# 开箱循环熔断：15 个箱子 = 3~4 轮「再开五箱」，给 20 轮足够（防 OCR 漏读时空转）
BOX_OPEN_MAX_ROUNDS = 20
BOX_RESULT_WAIT_SEC = 10.0
BOX_OPEN_WAIT_SEC = 10.0
# 开箱动画轮询：点一次「再开 X 箱」后最多等 6×0.8s 看剩余箱数变化，
# 没变化就不再当作「已开完」而是留给下一轮按真实箱数重新决策（防连点动画中按钮）
BOX_OPEN_POLL_TRIES = 6
# 未知界面兜底：用户口径「遇到不认识的界面/无法操作的未知节点可尝试 esc 回主界面」
BOX_ESC_RECOVER_TRIES = 2
DEFAULT_WEEKLY_BOX_TIMEOUT_SEC = 240.0


def _is_box_page(results: Sequence[Dict]) -> bool:
    """每周「风云宝箱」面板：专属标记 ≥2（本周开宝次数/本周解锁宝箱/已拥有风云宝箱/
    风云宝箱获取途径/开启五次/开启一次/奖励预览）。

    两种互斥：①**刻意不认「风云宝箱」**——看板左侧入口标签就叫「本周风云宝箱」，
    面板标题也是「风云宝箱」；②先排掉开箱结果浮层：浮层里盖着面板、顶部「本周开宝
    次数」仍可能被读到，但它有「再开五箱/再开一箱/退出」，必须按浮层处理。"""
    if _is_box_result_page(results):
        return False
    texts = common._youli()._texts(results)
    return common._youli()._count_markers(texts, BOX_PAGE_MARKERS) >= BOX_PAGE_MIN_MARKERS


def _is_box_result_page(results: Sequence[Dict]) -> bool:
    """开箱结果浮层：专属标记 ≥2（恭喜获得/再开五箱/再开一箱/退出）。

    「恭喜获得」是通用领奖词，单认它会和拍奖/赠礼浮层串页；再开五箱/再开一箱只在
    这个浮层出现，所以要求凑够两个。"""
    texts = common._youli()._texts(results)
    return (common._youli()._count_markers(texts, BOX_RESULT_MARKERS)
            >= BOX_RESULT_MIN_MARKERS)


# ── 每周风云宝箱：入口 / 箱数 / 按钮 / 礼袋与小图标点位（纯函数）───────────

def box_entry_point(results: Sequence[Dict], region) -> Tuple[float, float]:
    """看板左侧「本周风云宝箱」箱子的点击点（窗口比例）。

    实测：标签中心 (0.167, 0.152) → 箱子中心 (0.172, 0.329)，差 `BOX_ENTRY_LABEL_DY`
    (0.177×窗高)。OCR 认不到标签（或只认到半句）时退回实测 `BOX_ENTRY_POINT_FRAC`。
    纵向限定 `BOX_ENTRY_REGION_FRAC` 是为了避开下方「本周风云宝箱与风云礼袋」。
    """
    x0, y0, x1, y1 = BOX_ENTRY_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not any(common._norm(w) in text for w in BOX_ENTRY_TEXTS):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        return (cx, min(0.995, cy + BOX_ENTRY_LABEL_DY))
    return BOX_ENTRY_POINT_FRAC


def box_badge(results: Sequence[Dict], region) -> Optional[int]:
    """看板左侧箱子右下角的箱数角标（实测「15」）；读不到返回 None。

    只做日志记录与「本周已开完」的提示，**不当跳过闸门**：实测该角标常常不被 OCR
    读到，靠它做闸门会天天跳过。
    """
    x0, y0, x1, y1 = BOX_BADGE_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        match = BOX_BADGE_RE.match(common._norm(str(item.get("text") or "")))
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
            return int(match.group(1))
        except (TypeError, ValueError):
            continue
    return None


def box_owned_count(results: Sequence[Dict]) -> Optional[int]:
    """面板「已拥有风云宝箱:15」的箱数；读不到返回 None。"""
    for text in common._youli()._texts(results):
        match = BOX_OWNED_RE.search(text)
        if not match:
            continue
        try:
            return int(match.group(1))
        except (TypeError, ValueError):
            continue
    return None


def box_remaining_count(results: Sequence[Dict], region) -> Optional[int]:
    """开箱结果浮层右上角「风云宝箱：13」的剩余箱数；读不到返回 None。

    限定 x≥0.70：面板中部的「已拥有风云宝箱:15」也带「风云宝箱」四个字，且归一化后
    同样能撞上这个正则。
    """
    x0, y0, x1, y1 = BOX_REMAIN_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if "已拥有" in text:
            continue
        match = BOX_REMAIN_RE.search(text)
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
            return int(match.group(1))
        except (TypeError, ValueError):
            continue
    return None


def box_open_times(results: Sequence[Dict], region) -> Optional[int]:
    """面板顶部「本周开宝次数：0」；这是「真开过箱」的硬证据（开完 29）。"""
    x0, y0, x1, y1 = BOX_TIMES_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        match = BOX_TIMES_RE.search(common._norm(str(item.get("text") or "")))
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
            return int(match.group(1))
        except (TypeError, ValueError):
            continue
    return None


def box_text_point(
    results: Sequence[Dict], region, words: Sequence[str], region_frac,
) -> Optional[Tuple[float, float]]:
    """在指定区域里按词表找一条 OCR 结果，返回其中心（窗口比例）；找不到 None。"""
    x0, y0, x1, y1 = region_frac
    norm_words = tuple(common._norm(w) for w in words if common._norm(w))
    best: Optional[Tuple[float, float]] = None
    best_conf = -1.0
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not text or not any(w in text for w in norm_words):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        if conf > best_conf:
            best, best_conf = (cx, cy), conf
    return best


def box_open_button(
    results: Sequence[Dict], region,
) -> Tuple[str, Optional[Tuple[float, float]]]:
    """面板「开启五次 / 开启一次」两颗按钮 → (状态, 点击点)。

    OCR 把按钮拆成「开启」+「五次/一次」两个框，所以按「五次」「一次」定位；
    两颗都认不到返回 `unknown`，交给调用方决定是否退回实测点。
    """
    five = box_text_point(results, region, BOX_OPEN_FIVE_TEXTS, BOX_OPEN_REGION_FRAC)
    if five is not None:
        return "five", five
    one = box_text_point(results, region, BOX_OPEN_ONE_TEXTS, BOX_OPEN_REGION_FRAC)
    if one is not None:
        return "one", one
    return "unknown", None


def box_result_button(
    results: Sequence[Dict], region,
) -> Tuple[str, Optional[Tuple[float, float]]]:
    """开箱结果浮层的三颗按钮 → (`exit` / `five` / `one`, 点击点)。

    注意「再开五箱」是灰色禁用状态时**文字仍在**（2026-12-13 实帧：剩 4 箱时
    它变灰），所以能不能开五箱只能看右上角剩余箱数，不能看按钮能否点击。
    """
    order = (
        ("exit", BOX_RESULT_EXIT_TEXTS),      # 先判退出：它最短，不会被前缀撞上
        ("five", BOX_RESULT_FIVE_TEXTS),
        ("one", BOX_RESULT_ONE_TEXTS),
    )
    for state, words in order:
        pt = box_text_point(results, region, words, BOX_RESULT_BTN_REGION_FRAC)
        if pt is not None:
            return state, pt
    return "unknown", None


def box_bag_points(results: Sequence[Dict], region) -> List[Tuple[float, float]]:
    """左下风云礼袋的点击点：优先按袋下数字定位（数字大、OCR 稳），否则用实测点。

    数字每帧会整体漂移十几像素（「风云令累积」数值宽度变化导致），固定点容差够，
    但按数字算更稳；数字中心 → 袋中心上提 `BOX_BAG_LABEL_DY`。
    """
    x0, y0, x1, y1 = BOX_BAG_NUMBER_REGION_FRAC
    found: List[Tuple[float, float]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not BOX_BAG_NUMBER_RE.match(text):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        found.append((cx, cy + BOX_BAG_LABEL_DY))
    if len(found) >= 2:
        found.sort(key=lambda pt: pt[0])
        return found
    return list(BOX_BAG_POINTS_FRAC)


def box_claimed_marks(results: Sequence[Dict], region, region_frac) -> int:
    """区域里「已领」标签的个数（辅助证据）。全窗 OCR 对小字常读成「色领」，
    所以它只用于「多认到几条就是多领了几个」的倾向判断，不单独当成功判据。"""
    x0, y0, x1, y1 = region_frac
    count = 0
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not any(common._norm(w) in text for w in BOX_CLAIMED_TEXTS):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            count += 1
    return count


# ── 开宝奖励小图标「亮的才点」（2026-12-27 加）─────────────────────────────
# 用户 12-27 口径：「这个也可以领」（附 1915×1076 实机帧：本周开宝次数 25、已拥有 0 箱，
# 右上三颗开宝奖励图标里前两颗盖着「已领」，第三颗（开宝 24 次解锁）带白色光晕）。
# 同帧量了三颗图标格子的平均灰度：第三颗 198~205（亮像素占比 36~46%），前两颗 97~107
# （亮像素占比 0~2%）——「亮 = 可领」在这一帧上分离得很干净，取中点 160 当阈值，
# 两档各留 40 以上余量。反面证据来自 12-27 的四轮实跑日志：三颗图标全点，
# `开宝奖励小图标 3 个` 却一个「恭喜获得」都没弹（已领/未解锁的图标点开只弹
# 「委托令」物品说明，还会把后面那颗真可领的挡住）。
BOX_REWARD_ICON_LIT_MIN = 160.0
# 图标格子（窗口比例半宽/半高）：实测光晕圆盘半径 ≈30×28px（1915×1076 帧）
BOX_REWARD_ICON_CELL_HALF = (0.0157, 0.0260)
# 每颗亮图标最多点几次：第一次点完既没领奖浮层、光晕也没熄，才补点一次
BOX_REWARD_ICON_TRIES = 2


def box_reward_icon_lit(image, region, point: Tuple[float, float]) -> Optional[float]:
    """一颗开宝奖励图标格子的平均灰度；截图/区域取不到返回 None。

    None 的含义是「量不到」，调用方据此退回老口径（三颗都点一下），
    绝不把「量不到」当成「不可领」——那会让整段小图标静默失效。
    """
    cx, cy = float(point[0]), float(point[1])
    hw, hh = BOX_REWARD_ICON_CELL_HALF
    try:
        return common._mean_brightness(image, (cx - hw, cy - hh, cx + hw, cy + hh), region)
    except Exception:  # noqa: BLE001 - 亮度旁路失败按「量不到」处理
        return None


def box_reward_icon_targets(
    image, region,
) -> Tuple[List[Tuple[float, float]], Dict[Tuple[float, float], Optional[float]]]:
    """三颗开宝奖励小图标 → (要点的点位, {点位: 点前平均灰度})。

    - 亮度量不到（截图失败/没装 PIL）→ 三颗全要，按实测点从右往左点（老口径
      「小图标都点一下」照旧，不因为量不到就整段跳过）；
    - 亮度量得到 → **只留平均灰度 ≥ `BOX_REWARD_ICON_LIT_MIN` 的（可领 = 高亮）**，
      并且亮的排前面、同档右边先点（右边那颗是后解锁、最新可领的）。

    为什么不按「已领」小字筛：全窗 OCR 对这个 2 号小字常读成「色领」，
    亮暗才是同一帧里可量、可复现的信号。
    """
    points = list(BOX_REWARD_ICON_POINTS_FRAC)
    lit = {pt: box_reward_icon_lit(image, region, pt) for pt in points}
    if all(v is None for v in lit.values()):
        return sorted(points, key=lambda pt: -pt[0]), lit
    picked = [pt for pt in points
              if lit[pt] is not None and lit[pt] >= BOX_REWARD_ICON_LIT_MIN]
    picked.sort(key=lambda pt: (-(lit[pt] or 0.0), -pt[0]))
    return picked, lit


def _do_weekly_box(
    logger, hwnd, step, rect, stop_check, deadline: Optional[float] = None,
) -> Tuple[bool, str, bool]:
    """每周「风云宝箱」：看板左侧箱子 → 开箱（五次/一箱）→ 福袋 → 开宝奖励 → ESC。

    返回 (是否成功, 说明, 是否真拿到收益)。外层 try/except 与风云狂欢礼同口径：
    先取证再转成失败文案，不让异常冲出 `run_daily_board` 把五卡与 100 进度带走。
    """
    try:
        return _run_weekly_box_flow(logger, hwnd, step, rect, stop_check, deadline)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块日课崩掉
        detail = f"风云宝箱子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            common._youli()._record_failure(
                logger, hwnd, "风云宝箱子流程异常", detail, common._scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 风云宝箱异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail, False


def _escape_recover(logger, hwnd, stop_check) -> List[Dict]:
    """未知界面兜底：按用户口径「遇到不认识的界面/无法操作的未知节点可尝试 esc
    回主界面」，ESC 最多 `BOX_ESC_RECOVER_TRIES` 次，停在任一个可识别页面就收手。"""
    y = common._youli()
    results = common._scan(logger, hwnd)[0]

    def known(items) -> bool:
        return (_is_box_page(items) or _is_box_result_page(items)
                or y._is_qingyashu_page(items) or y._is_main_world(items))

    for _ in range(BOX_ESC_RECOVER_TRIES):
        if common._stopped(stop_check) or known(results):
            break
        common._press_escape(logger)
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            break
        results = common._scan(logger, hwnd)[0]
    return results


def _click_and_close_popup(
    logger, hwnd, rect, point: Tuple[float, float], stop_check,
) -> Tuple[bool, List[Dict], bool]:
    """点一个点位，如果弹了「恭喜获得」领奖浮层就点空白关掉。

    返回 (点击是否发出, 最新一帧 OCR, 是否见过领奖浮层)。领奖浮层是「这个福袋/
    图标真的领到了」的主要证据（「已领」小字全窗 OCR 常读成「色领」，不可靠）。
    """
    y = common._youli()
    if not common._click_frac(logger, rect, point):
        return False, [], False
    if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, [], False
    results = common._scan(logger, hwnd)[0]
    popped = common._has_reward_popup(results)
    if popped:
        y._dismiss_popups(logger, hwnd, stop_check)
        results = common._scan(logger, hwnd)[0]
    return True, results, popped


def _run_weekly_box_flow(logger, hwnd, step, rect, stop_check, deadline=None):  # noqa: C901
    y = common._youli()
    cfg = step.get("weekly_box")
    cfg = dict(cfg) if isinstance(cfg, dict) else {}
    if cfg.get("enabled") is False:
        return True, "每周风云宝箱在步骤参数里关了（跳过）", False
    try:
        timeout = float(cfg.get("timeout_sec") or step.get("weekly_box_timeout_sec")
                        or DEFAULT_WEEKLY_BOX_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_WEEKLY_BOX_TIMEOUT_SEC
    if deadline:
        timeout = min(timeout, max(20.0, deadline - time.time()))
    deadline = time.time() + max(20.0, timeout)

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str, bool]:
        """失败即取证（走统一取证链，flow_key=NSHM_DAILY / game_key=nshm）。"""
        try:
            sample = results if results is not None else common._scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 风云宝箱取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail, False

    # 1) 看板左侧入口。箱数角标只做记录（实测经常读不到，不能当闸门）。
    board = board_mod.read_board(logger, hwnd)
    if board is None:
        return fail("读青崖书看板", "读不到青崖书看板（OCR/截图失败）")
    if not board["is_board"]:
        return fail("读青崖书看板", "当前不在青崖书看板，找不到风云宝箱入口",
                    board["results"])
    badge = box_badge(board["results"], board["region"])
    if badge is not None:
        logger.info("%s 看板左侧箱子角标：%d 个风云宝箱", LOG_TAG, badge)
    # 左栏可能停在「秘境宝库」页签（100 日课点领取后会自动切过去）：先点「风云令」
    # 页签切回再重读看板；找不到页签就照旧按入口函数兜底。
    if not y._hit(y._texts(board["results"]), BOX_ENTRY_TEXTS):
        tab = y._find_point(
            board["results"], BOX_TAB_TEXTS, board["region"], BOX_TAB_REGION_FRAC)
        if tab is not None:
            logger.info("%s 看板左栏无「本周风云宝箱」标签（可能停在秘境宝库页签），"
                        "点「风云令」页签切回 @ %s", LOG_TAG, tab.get("center"))
            y._click_screen(logger, tab["center"])
            if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止", False
            refreshed = board_mod.read_board(logger, hwnd)
            if refreshed is not None and refreshed.get("is_board"):
                board = refreshed
    entry = box_entry_point(board["results"], board["region"])
    logger.info("%s 点「本周风云宝箱」箱子 @ 比例 %s", LOG_TAG,
                (round(entry[0], 4), round(entry[1], 4)))
    if not common._click_frac(logger, rect, entry):
        return fail("进风云宝箱", "点箱子失败（前台归属闸拒绝/坐标异常）", board["results"])
    if not common._sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止", False
    ok, results = y._wait_page(
        logger, hwnd, lambda items: _is_box_page(items) or _is_box_result_page(items),
        stop_check, min(15.0, max(5.0, deadline - time.time())),
    )
    if not ok:
        results = _escape_recover(logger, hwnd, stop_check)
        if not (_is_box_page(results) or _is_box_result_page(results)):
            return fail("进风云宝箱",
                        "点箱子后没认出风云宝箱面板/开箱结果浮层"
                        "（本周开宝次数/已拥有风云宝箱/开启五次…）", results)
    results, _image, region = common._scan(logger, hwnd)
    if region is None:
        return fail("读风云宝箱面板", "面板截不到窗口（OCR/截图失败）", results)
    times_before = box_open_times(results, region)
    logger.info("%s 开箱前「本周开宝次数」=%s", LOG_TAG,
                "未识别" if times_before is None else times_before)

    opens = 0          # 发出的开箱点击次数（面板按钮 + 浮层按钮）
    saw_zero = False   # 浮层右上角真读到「风云宝箱：0」

    def open_panel_box(items, reg) -> bool:
        """面板上点一次「开启五次 / 开启一次」；返回是否真的发出点击。"""
        owned = box_owned_count(items)
        if owned is not None and owned <= 0:
            logger.info("%s 已拥有风云宝箱 0 个，不再点开箱按钮", LOG_TAG)
            return False
        want = "five" if (owned is None or owned >= 5) else "one"
        state, pt = box_open_button(items, reg)
        if state != want or pt is None:
            pt = BOX_OPEN_FIVE_POINT_FRAC if want == "five" else BOX_OPEN_ONE_POINT_FRAC
        logger.info("%s 点面板「开启%s」（已拥有 %s）@ 比例 %s", LOG_TAG,
                    "五次" if want == "five" else "一次",
                    "未识别" if owned is None else owned,
                    (round(pt[0], 4), round(pt[1], 4)))
        return common._click_frac(logger, rect, pt)

    # 2) 面板 → 先手开一次（用户口径「开启五次」）。箱子不足五个时用「开启一次」。
    if _is_box_page(results) and open_panel_box(results, region):
        opens += 1
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
        ok, results = y._wait_page(
            logger, hwnd, _is_box_result_page, stop_check, BOX_OPEN_WAIT_SEC)
        if not ok:
            results = _escape_recover(logger, hwnd, stop_check)
            if not _is_box_result_page(results):
                return fail("开启风云宝箱",
                            "点了「开启五次/一次」后没出开箱结果浮层", results)
        results, _image, region = common._scan(logger, hwnd)

    # 3) 结果浮层：按右上角剩余箱数决定点哪颗按钮（「再开五箱」灰了文字还在，
    #    不能看按钮状态，只能看箱数）。不足五箱 → 再开一箱；没有箱子 → 退出。
    rounds = 0
    while rounds < BOX_OPEN_MAX_ROUNDS:
        rounds += 1
        if common._stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            return fail("风云宝箱开箱", f"开箱阶段超过预算（已点 {opens} 次）", results)
        if not _is_box_result_page(results):
            # 浮层自己收起了：还没箱就继续开，没箱就交给下面收口
            if _is_box_page(results) and open_panel_box(results, region):
                opens += 1
                if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                    return False, "用户停止", False
                results, _image, region = common._scan(logger, hwnd)
                continue
            break
        remaining = box_remaining_count(results, region)
        if remaining is not None and remaining <= 0:
            saw_zero = True
        state, pt = box_result_button(results, region)
        if remaining is None:
            # 箱数读不到：挑「退出」收口，回面板后**不再盲开**（不知道还剩几箱，
            # 再点开箱按钮就是无界空点），交给下面的「次数没涨」核验如实收口。
            point = pt if (state == "exit" and pt) else BOX_RESULT_EXIT_POINT_FRAC
            logger.info("%s 浮层箱数读不到，先点「退出」@ 比例 %s", LOG_TAG,
                        (round(point[0], 4), round(point[1], 4)))
            if not common._click_frac(logger, rect, point):
                return fail("关闭开箱结果", "点「退出」失败（前台归属闸拒绝/坐标异常）",
                            results)
            if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止", False
            ok, results = y._wait_page(
                logger, hwnd, _is_box_page, stop_check, BOX_RESULT_WAIT_SEC)
            if not ok:
                results = _escape_recover(logger, hwnd, stop_check)
                if not _is_box_page(results):
                    return fail("关闭开箱结果", "点「退出」后没回到风云宝箱面板", results)
            results, _image, region = common._scan(logger, hwnd)
            break
        want = "exit" if remaining <= 0 else ("five" if remaining >= 5 else "one")
        texts = {"exit": "退出", "five": "再开五箱", "one": "再开一箱"}
        if state != want or pt is None:
            pt = {"exit": BOX_RESULT_EXIT_POINT_FRAC,
                  "five": BOX_RESULT_FIVE_POINT_FRAC,
                  "one": BOX_RESULT_ONE_POINT_FRAC}[want]
        logger.info("%s 浮层剩余 %d 箱 → 点「%s」@ 比例 %s", LOG_TAG, remaining,
                    texts[want], (round(pt[0], 4), round(pt[1], 4)))
        if not common._click_frac(logger, rect, pt):
            return fail("风云宝箱开箱", f"点「{texts[want]}」失败（前台归属闸拒绝/坐标异常）",
                        results)
        if want == "exit":
            if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止", False
            ok, results = y._wait_page(
                logger, hwnd, _is_box_page, stop_check, BOX_RESULT_WAIT_SEC)
            if not ok:
                results = _escape_recover(logger, hwnd, stop_check)
                if not _is_box_page(results):
                    return fail("关闭开箱结果", "点「退出」后没回到风云宝箱面板", results)
            results, _image, region = common._scan(logger, hwnd)
            break
        opens += 1
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
        # 开箱动画没走完时再点一下会“看不见变化又点一次”（多消耗/空点），
        # 所以轮询到剩余箱数变了（或浮层收起了）再进入下一轮决策。
        changed = False
        for _ in range(BOX_OPEN_POLL_TRIES):
            results, _image, region = common._scan(logger, hwnd)
            if not _is_box_result_page(results):
                changed = True
                break
            current = box_remaining_count(results, region)
            if current is None or current != remaining:
                changed = True
                break
            if not common._sleep(0.8, stop_check):
                return False, "用户停止", False
        if not changed:
            logger.info("%s 点「%s」后 %.1fs 内剩余箱数未变（可能点击未被接收）",
                        LOG_TAG, texts[want], BOX_OPEN_POLL_TRIES * 0.8)
        if not (_is_box_result_page(results) or _is_box_page(results)):
            results = _escape_recover(logger, hwnd, stop_check)
            if not (_is_box_result_page(results) or _is_box_page(results)):
                return fail("风云宝箱开箱", "点「再开 X 箱」后落到不认识的界面", results)

    if rounds >= BOX_OPEN_MAX_ROUNDS:
        return fail("风云宝箱开箱",
                    f"连点 {opens} 次仍未把箱子开完（熔断 {BOX_OPEN_MAX_ROUNDS} 轮）", results)

    # 4) 开箱硬证据：顶部「本周开宝次数」增加；箱数读到 0 也算（浮层右上角真读到
    #    「风云宝箱：0」）。两者都没有 = 没开成，不写成功。
    if not _is_box_page(results):
        results = _escape_recover(logger, hwnd, stop_check)
    times_after = box_open_times(results, region) if _is_box_page(results) else None
    verified_opens = 0
    if times_before is not None and times_after is not None and times_after > times_before:
        verified_opens = times_after - times_before
    if opens > 0 and verified_opens <= 0 and not saw_zero:
        return fail("风云宝箱开箱",
                    f"点了 {opens} 次开箱按钮，但「本周开宝次数」没涨、也没读到剩余 0 箱"
                    f"（{times_before}→{times_after}）", results)

    # 5) 右上开宝奖励小图标 + 左下风云礼袋：逐个点，弹「恭喜获得」就是领到的证据。
    #    **顺序是「亮的图标先、礼袋后」**（2026-12-27 改）：已领/未解锁的小图标与礼袋
    #    点开只弹「委托令 / 风云礼袋」物品说明，没有奖励浮层；先点它们会把后面那颗真
    #    可领的图标挡在弹层下面——12-27 四轮实跑就是这么写成「开宝奖励小图标 3 个
    #    （未见领取反馈）」，而第三颗（开宝 24 次解锁）在帧上明明亮着（见
    #    `BOX_REWARD_ICON_LIT_MIN` 的实测灰度）。
    #    空态（本周一次都没开过 + 已拥有 0 箱）：2026-12-15 实机手控面板上只有
    #    「本周开宝次数:0」「已拥有风云宝箱:0」——左下是风云令累积里程碑
    #    （300/600/900/1200 锁定宝箱，不是福袋数字，旧实现按数字定袋会把它们当袋点）、
    #    右上三颗开宝奖励图标点开只弹「委托令」等物品说明。此时整段跳过，别把里程碑
    #    数字点成一片物品说明浮层。
    popup_seen = False
    bags_clicked = 0
    icons_clicked = 0
    icons_claimed = 0
    bags_skipped_empty = False
    bag_before = box_claimed_marks(results, region, BOX_BAG_REGION_FRAC)
    icon_before = box_claimed_marks(results, region, BOX_REWARD_ICON_REGION_FRAC)
    owned_now = box_owned_count(results) if _is_box_page(results) else None
    no_box_rewards = (opens == 0 and verified_opens <= 0 and not saw_zero
                      and owned_now == 0 and (times_before or 0) <= 0)
    if no_box_rewards:
        bags_skipped_empty = True
        logger.info("%s 0 箱可开（已拥有 0 / 本周开宝次数 %s）→ 跳过福袋与开宝奖励小图标",
                    LOG_TAG, "未识别" if times_before is None else times_before)

    # 亮度闸要像素：重取一帧带截图。截图/区域拿不到时 `frame_image` 为 None，
    # 后面按老口径「三颗都点一下」走，不因为量不到亮度就整段跳过。
    frame_image = None
    if not no_box_rewards:
        fresh = common._scan(logger, hwnd)
        if fresh[0]:
            results = fresh[0]
        frame_image = fresh[1]
        if fresh[2] is not None:
            region = fresh[2]
    lit_known = frame_image is not None and region is not None

    icon_targets: List[Tuple[float, float]] = []
    icon_lit: Dict[Tuple[float, float], Optional[float]] = {}
    if not no_box_rewards:
        icon_targets, icon_lit = box_reward_icon_targets(frame_image, region)
        logger.info("%s 开宝奖励小图标：%s（阈值 %.0f）", LOG_TAG,
                    f"可点 {len(icon_targets)}/{len(BOX_REWARD_ICON_POINTS_FRAC)} 颗"
                    if lit_known else f"亮度量不到 → 三颗都点（{len(icon_targets)} 颗）",
                    BOX_REWARD_ICON_LIT_MIN)

    for pt in icon_targets:
        if common._stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            break
        before = icon_lit.get(pt)
        claimed = False
        for _attempt in range(BOX_REWARD_ICON_TRIES):
            ok, results, popped = _click_and_close_popup(
                logger, hwnd, rect, (float(pt[0]), float(pt[1])), stop_check)
            if not ok:
                break
            icons_clicked += 1
            popup_seen = popup_seen or popped
            if popped:
                claimed = True
                break
            # 没浮层就再看光晕：领过的图标会掉回暗档（实测 <160），这也算到账——
            # 有的奖励直接进背包、不弹「恭喜获得」，只认浮层会把真领到的写成没领到。
            res_after, image_after, region_after = common._scan(logger, hwnd)
            if res_after:
                results = res_after
            if region_after is not None:
                region = region_after
            after = box_reward_icon_lit(image_after, region_after, pt)
            if before is None or after is None:
                # 亮度量不到就**不补点**：没有可复现的证据，第二次点击只是空点
                break
            if after < BOX_REWARD_ICON_LIT_MIN:
                logger.info("%s 开宝奖励图标 @ %s 光晕熄灭（%.0f→%.0f）→ 按已领计",
                            LOG_TAG, (round(pt[0], 4), round(pt[1], 4)), before, after)
                claimed = True
                break
            logger.info("%s 开宝奖励图标 @ %s 点完仍亮着（%.0f→%.0f），%s",
                        LOG_TAG, (round(pt[0], 4), round(pt[1], 4)), before, after,
                        "补点一次" if _attempt + 1 < BOX_REWARD_ICON_TRIES else "不再补点")
        icons_claimed += 1 if claimed else 0

    bag_points = [] if no_box_rewards else box_bag_points(results, region)
    for pt in bag_points:
        if common._stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            break
        ok, results, popped = _click_and_close_popup(
            logger, hwnd, rect, (float(pt[0]), float(pt[1])), stop_check)
        if not ok:
            break
        bags_clicked += 1
        popup_seen = popup_seen or popped
    logger.info("%s 福袋点击 %d/%d（%s）", LOG_TAG, bags_clicked, len(bag_points),
                "有领奖浮层" if popup_seen else "未见领奖浮层")

    if not _is_box_page(results):
        results = _escape_recover(logger, hwnd, stop_check)
    bag_after = box_claimed_marks(results, region, BOX_BAG_REGION_FRAC) if _is_box_page(results) else bag_before
    icon_after = box_claimed_marks(results, region, BOX_REWARD_ICON_REGION_FRAC) if _is_box_page(results) else icon_before
    clicked_claimed = ((bag_after > bag_before) + (icon_after > icon_before)) > 0
    weekly_gained = (verified_opens > 0 or saw_zero
                     or popup_seen or clicked_claimed or icons_claimed > 0)

    # 6) 收尾：用户口径「esc 返回日课页面」——ESC 关面板（没关掉再补一次）；
    #    最后再用 `_back_to_main_world` 以 HUD 锚点复核并落在大世界：`run_daily_board`
    #    紧接着会 `_ensure_board` 按 F1 重开青崖书（若停在看板上再按 F1 可能反把它关掉）。
    common._press_escape(logger)
    if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", False
    results = common._scan(logger, hwnd)[0]
    if _is_box_page(results) or _is_box_result_page(results):
        common._press_escape(logger)
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
        results = common._scan(logger, hwnd)[0]
        if _is_box_page(results) or _is_box_result_page(results):
            return fail("风云宝箱收尾", "ESC 后仍停在风云宝箱面板/开箱结果浮层", results)
    ok, back_detail, back_results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        return fail("风云宝箱收尾", f"回不到主世界：{back_detail}", back_results)

    parts = []
    if verified_opens > 0:
        parts.append(f"开箱 {verified_opens} 个（本周开宝次数 {times_before}→{times_after}）")
    elif saw_zero and opens > 0:
        parts.append(f"开箱 {opens} 次（剩余箱数归 0）")
    elif opens == 0:
        parts.append("本周风云宝箱已开完（无箱可开）")
    if bags_skipped_empty:
        parts.append("无箱可开：跳过福袋/开宝奖励小图标")
    else:
        if lit_known:
            parts.append(
                f"开宝奖励图标 亮 {len(icon_targets)}/{len(BOX_REWARD_ICON_POINTS_FRAC)} 颗"
                f"（点 {icons_clicked} 次、到账 {icons_claimed} 颗）"
            )
        else:
            # 截图/亮度量不到：退回老口径「三颗都点一下」，文案也照旧
            parts.append(f"开宝奖励小图标 {icons_clicked} 个")
        parts.append(
            f"福袋 {bags_clicked} 个（{'有领取反馈' if popup_seen else '未见领取反馈'}）"
        )
    parts.append("ESC 回日课页面（随后看板 F1 重开）")
    detail = "；".join(parts)
    if weekly_gained:
        return True, detail, True
    return True, f"本周风云宝箱无收益（{detail}）", False
