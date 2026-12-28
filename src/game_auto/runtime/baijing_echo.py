# -*- coding: utf-8 -*-
"""白荆回廊·俱乐部每日任务与回声猎区（2026-11-14 自 baijing_daily.py 拆出）。

职责：俱乐部页两大块——①俱乐部每日任务领取（claim_club_daily_reward，
每日刷新）；②「回声猎区」活动分支（2026-11-11 入口 / 11-13 节点链 /
11-14 boss 计分战+声量阶梯+分贝奖励固化）：A~E 节点顺序清（已清标记存
workflow.db meta）、boss 闸门（本期已打过只领奖）、战后结算页/战败页收口。

数据流：daily 的 run_baijing_daily_vision_flow 在日常段调用
claim_club_daily_reward；本模块对 daily **零依赖**（_ensure_main_ui 从
scene 取），否则会与 daily 成环。编队链路 lazy import baijing_fitting
（拟合回归同款，2026-11-13 拍板复用）。

不变量与坑：
- 节点链是顺序链：点开面板无「开始收录」= 锁定，整链止步（正常收尾非失败）。
- 战败绝不写已清标记（写=下次跳过=永久漏奖励，2026-11-14 实锤）。
- 节点标签搜索区右界 0.70 必须含住节点 E（x≈0.667，2026-11-14 事故修复），
  且避开常驻会员排名面板（≈0.78）。
"""
import json
import logging
import re
import time
from typing import Dict, List, Optional, Tuple

import pyautogui

from ..settings.paths import TEMPLATES_DIR, WORKFLOW_DB_PATH
from .baijing_common import (
    MAX_CLOSE_ATTEMPTS,
    TEMPLATE_REFERENCE_WIDTH,
    _abs_region,
    _capture_daily_list_snapshot,
    _click_ratio,
    _dismiss_overlay,
    _ensure_window,
    _ocr_best_match,
    _pick_result,
    _record_step_failure,
    _scene_results,
    _stopped,
    _template_center,
    _wait_page_markers,
)
from .baijing_scene import _ensure_main_ui
from .baijing_core import _focus_game_window, detect_baijing_main_ui
from .foreground_flow_runner import _pyautogui_click_guarded
from .ocr_click_tester import _normalize_text


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


# ── 俱乐部每日任务（2026-10-18 截图实测） ──
# 流程：主界面左上角第 4 个图标（俱乐部）→ 弹「新物品已存入S.E.E.D.仓库」点空白继续 →
#       俱乐部页面点「俱乐部每日任务」卡片领取 → 卡片变「今日任务已完成」→ 返回主界面。
# 下面比例全部来自 1919x1079 实测截图 + RapidOCR 探针复核：
#   入口图标 (0.183,0.047)（图标无文字，靠模板定位，比例兜底；红点已 inpaint 抹除，
#   整图只有一个峰 conf=0.924，不会误点旁边的邮件/好友/铃铛图标）
#   俱乐部页 返回 (0.102,0.049)｜俱乐部每日任务 卡片标题 (0.555,0.294)｜卡片中心 (0.573,0.381)
#   领完后卡片显示「今日任务已完成」(0.573,0.381)
#   页面特征：俱乐部等级 0.103,0.372｜俱乐部首席 0.102,0.578｜共响金 0.087,0.510｜
#             俱乐部活动 0.720,0.292｜俱乐部商店 0.898,0.931｜俱乐部成员 0.563,0.932
CLUB_ENTRY_TEMPLATE = str(TEMPLATES_DIR / "白荆回廊-俱乐部入口.png")


CLUB_ENTRY_REGION = (0.13, 0.00, 0.24, 0.10)   # 左上角图标区（只放第 4 个图标，排掉邻居）


CLUB_ENTRY_FALLBACK = (0.183, 0.047)


# 页面特征：**不要用底部「俱乐部成员/俱乐部商店/俱乐部支援」**——弹「新物品已存入
# 仓库」提示时这三行照样能被 OCR 读到，会把弹窗状态误判成已进页面，后面点卡片会被
# 弹窗挡住。用「弹窗期间认不出的那几个字」当特征（实测 210011 弹窗帧全都没认出来）。
CLUB_PAGE_MARKERS = ("俱乐部每日任务", "俱乐部活动", "俱乐部等级", "俱乐部首席", "共响金")


CLUB_DAILY_TASK_TEXTS = ("俱乐部每日任务",)


CLUB_DONE_TEXTS = ("今日任务已完成",)


CLUB_CLAIM_TEXTS = ("领取",)


CLUB_CARD_REGION = (0.45, 0.25, 0.75, 0.52)   # 每日任务卡片


CLUB_CARD_FALLBACK = (0.573, 0.381)


# 弹窗/加载中的空白推进点（顶部居中空白，避开返回按钮与货币栏）
CLUB_BLANK_CLICK = (0.50, 0.13)


CLUB_BACK_REGION = (0.0, 0.0, 0.20, 0.10)


CLUB_SNAPSHOT_PREFIX = "club_daily"



# ── 俱乐部活动「回声猎区」分支入口（2026-11-11 截图实测，活动重置剩余 12 天） ──
# 俱乐部页右侧「俱乐部活动」卡片整张可点：卡片边界 frac x 0.484~0.967 / y 0.264~0.497，
# 「回声猎区」大字标题中心 ≈ (0.819, 0.370)。分支只做"检测入口 → 点进活动页 →
# 快照取证 → 立即退出"，活动内容（刷本/领奖）未实现，等实机探明活动页布局再补。
CLUB_ACTIVITY_ECHO_TEXTS = ("回声猎区",)


# 检测区域限定在活动卡片内（顶部避开「今日俱乐部奖励已领取」横幅 y≈0.215~0.245）；
# 单词检测但带区域限定（页面判定铁律允许模式：标题+区域限定），且 OCR 未命中
# **不做比例盲点**——活动结束后卡片可能消失/换内容，瞎点会点进未知页面。
CLUB_ACTIVITY_DETECT_REGION = (0.50, 0.26, 1.0, 0.52)


CLUB_ACTIVITY_SNAPSHOT_PREFIX = "club_activity_echo"



# ── 回声猎区内容（2026-11-13 实机截图实测：A~E 顺序解锁，boss 暂不打） ──
# 拍板口径：「先打 abcde 按顺序打，点进去是编队选择页面，可以复用拟合回归」。
# 链路：地图点节点标签 → 右侧详情面板「开始收录」→ 编队页（拟合回归同款：
# 作战开始 → [布阵页] → 开始战斗 → 挂机 → 结算）→ 回地图 → 下一个节点。
ECHO_MAP_TITLE = ("回声猎区",)


# 地图页判定 = 标题 + ≥1 地图独有词（双证据，铁律禁单标题——俱乐部页入口卡片
# 也有「回声猎区」四个字；证据 = 2026-11-13 地图页截图）。
ECHO_MAP_BODY = ("纯净回声", "重置时间剩余", "猎区累计分贝奖励")


# 节点标签「纯净回声·X」定位：优先信 OCR 文本里的字母；字母认不全时按 x 从左
# 到右对应 A~E（两张截图 x 序严格递增）。**禁固定比例兜底**——选中节点后地图
# 会平移（A 标签 11-13 两张截图分别在 x≈0.107 / x≈0.046），比例必漂。
ECHO_NODE_LABEL = "纯净回声"


ECHO_NODE_LETTERS = ("A", "B", "C", "D", "E")


# 节点标签搜索区：地图中下部，右界 0.70 必须含住节点 E 标签中心 x≈0.667
# （2026-11-14 实拍；旧右界 0.66 把 E 滤掉 →「节点 E 标签未定位」），且避开
# 右侧常驻会员排名面板（左缘 ≈0.78）。点节点才开的详情面板（左缘 ≈0.68）
# 标题同名「纯净回声·X」，但标题在面板上部（y<0.35 区外），加上字母优先 +
# 5 标签 x 序兜底双防线，残余泄漏只会走向「宁可不点交证据」的安全侧。
ECHO_NODE_REGION = (0.0, 0.35, 0.70, 0.95)


# 详情面板「开始收录」按钮：OCR 优先，比例兜底 = 11-13 截图按钮中心 (1620,985)；
# 搜索区 y≥0.55 避开面板上部「关卡详情/推荐刻印评价」。
ECHO_CLAIM_TEXTS = ("开始收录",)


ECHO_CLAIM_FALLBACK = (0.844, 0.912)


ECHO_CLAIM_REGION = (0.60, 0.55, 1.0, 1.0)


# 「重置时间剩余N天」→ 已清标记过期日；读不到按 3 天保守失效（宁可重打不可漏打）
ECHO_RESET_RE = re.compile(r"重置时间剩余\s*(\d+)\s*天")


ECHO_RESET_FALLBACK_DAYS = 3


ECHO_META_KEY = "baijing_echo_zone:cleared"   # meta 存 JSON {"period_end","cleared"}


# 等待/超时（秒）
ECHO_WAIT_MAP = 25.0         # 俱乐部页 → 猎区地图（有过场加载）


ECHO_WAIT_PANEL = 6.0        # 点节点标签 → 详情面板出现（锁定节点无面板）


ECHO_HEARTBEAT_SEC = 20.0    # 战斗挂机心跳


ECHO_BATTLE_TIMEOUT = 480.0  # 单节点战斗上限（拟合 25 波 420s，boss 级留余量）

# 转阶段重开上限：节点 B 战斗分两阶段（2026-12-01 实锤），第 1 阶段打完
# 正常回布阵页重新布阵开打第 2 阶段；限 1 次防「2/2」另有含义时无限重打。
ECHO_PHASE_MAX_RESTARTS = 1



# ── 中央 boss「不协和音·鱼叉将军」+ 奖励领取（2026-11-14 提权会话实测） ──
# boss 是计分战不是胜负战：按钮叫「开始降噪」非「开始收录」，产出「有效分贝/
# 总分贝」计入个人声量；面板左侧「个人声量奖励」阶梯按档领取。档位金额随期次
# 变化（11 月 1000~9000，12 月 40000~60000），2026-12-13 #773 起改读面板实际
# 数字，不再写死档位表与顶档。
ECHO_BOSS_TITLE = "不协和音"          # boss 名：地图标签与面板标题同名（禁单标题判页）


# boss 面板判定 = 标题 + ≥1 面板独有词。地图点 boss 标题只展开「已收录」条
# （无面板独有词，不会误判成面板）；战后总结页无 boss 标题，同样不匹配。
ECHO_BOSS_PANEL_MARKS = ("开始降噪", "重新降噪", "快速降噪", "本期最高分贝", "个人声量奖励")


ECHO_BOSS_FIGHT_TEXTS = ("开始降噪",)


ECHO_BOSS_FIGHT_DONE_MARKS = ("重新降噪", "快速降噪")  # 在场 = 本期已打过，跳过战斗


# 本期已打过后的每日扫荡：面板「快速降噪」按钮（OCR 定位，实测中心 (1390,945)，
# 2026-12-27 实拍同一位置；禁盲点——点一下有每日次数代价）。点击后「今日降噪
# 分贝」应从 0 → 正数，以此作为到账验证；已是正数 = 今日已降噪，幂等跳过。
ECHO_BOSS_QUICK_TEXTS = ("快速降噪",)


ECHO_BOSS_QUICK_REGION = (0.55, 0.78, 1.0, 1.0)


ECHO_BOSS_QUICK_TIMEOUT = 120.0        # 扫荡收敛上限（含结算动画/弹窗）


ECHO_BOSS_QUICK_VERIFY_SEC = 10.0      # 点完仍停面板时等数字刷新的时限，到点重点一次


ECHO_BOSS_QUICK_CONFIRM_MAX = 2        # 快速降噪确认弹窗最多点两次（防反复弹窗死循环）


# 页面左上「返回」：2026-12-27 UI 改版后文字中心约 x≈0.05（旧比例兜底 0.101
# 已落到按钮外点不动），优先 OCR 精确「返回」；认不到才退回实测比例。
ECHO_BACK_TEXTS = ("返回",)


ECHO_BACK_REGION = (0.0, 0.0, 0.25, 0.12)


# boss 图标比例（点标题只弹「已收录」条时点图标开面板；实测中心 (842,430)）
ECHO_BOSS_ICON_FALLBACK = (0.439, 0.398)


ECHO_BOSS_FIGHT_FALLBACK = (0.725, 0.876)   # 「开始降噪」按钮（实测 (1392,946)）


ECHO_BOSS_BACK_FALLBACK = (0.101, 0.047)    # boss 面板/总结页左上「返回」（实测 (193,51)）


# 声量阶梯金额列：4~6 位纯数字、限最左金额列（x<0.10 窗宽）。右侧 120/60 是
# 奖励数量（实测 x≈264）、右下「当前：71489」是累计值（y≈915），都不能按档位
# 点。2026-12-13 #773 帧实测：档位金额中心 x≈139~144、五档 y≈324~818。
ECHO_BOSS_LADDER_AMOUNT_REGION = (0.0, 0.28, 0.10, 0.84)


ECHO_BOSS_LADDER_REGION = (0.0, 0.28, 0.20, 0.88)   # 整块阶梯（失败取证里写说明用）


# 分数闸门至少读到 3 档才敢认「顶档」：5 档漏一两档时宁可开打，不误判已满
ECHO_BOSS_LADDER_MIN_TIERS = 3


# 金额 → 奖励图标点击偏移（实测「7000」(145,477) → 图标 (263,497)）
ECHO_BOSS_LADDER_CLICK_OFFSET = (118, 20)


ECHO_BOSS_SETTLE_TIMEOUT = 720.0      # boss 计分战实测 ~4min（开场 CG ~90s），留足余量


# 「编队成员数量不足，是否自动编队？」弹窗（boss 编队页常为空，11-14 实锤）
ECHO_AUTOFORM_TEXTS = ("编队成员数量不足",)


ECHO_AUTOFORM_CONFIRM_FALLBACK = (0.623, 0.632)   # 弹窗「确认」（实测 (1196,683)）


# 节点已清 ✅ 标记（绿色双勾图标，2026-11-18 失败截图裁剪，1920 参考分辨率）。
# OCR 只见「纯净回声·X」文字不见图标；已清节点（用户手动清的 marks 不知道）
# 点开照样有「开始收录」，不拦住就是白白重打一场还可能战败误报（#427 实锤：
# E 已 ✅ 仍补打 → 缺轻卫/铁御几十秒即败 → 报失败）。
ECHO_NODE_CLEARED_TEMPLATE = str(TEMPLATES_DIR / "白荆回廊-回声猎区节点已清.png")
ECHO_NODE_CLEARED_THRESHOLD = 0.75    # 实测命中 0.81~1.0（奖励页/无关区噪声 ≤0.48）
# ✅ 相对标签中心的探区（1920 口径 px）：x +30~+130、y ±60；随窗宽缩放
ECHO_NODE_CLEARED_PROBE = (30, 130, 60)

# 地图左下「猎区累计分贝奖励」页：入口 OCR 定位（禁盲点），「一键领取」幂等
ECHO_MAP_REWARD_ENTRY = ("猎区累计分贝奖励",)


ECHO_MAP_REWARD_CLAIM_ALL = ("一键领取",)


ECHO_MAP_REWARD_CLAIM_ALL_FALLBACK = (0.801, 0.812)   # 实测 (1538,877)


ECHO_MAP_REWARD_CLOSE_FALLBACK = (0.832, 0.171)       # 奖励页右上 X（实测 (1597,185)）


# ── 布阵页「形态切换」：开打前把角色从攻击形态切成防御形态（2026-12-05 口径） ──
# 截图实测（1919x1079 布阵页）：03 号角色头像正上方有一枚**蓝紫发光六边形图标**，
# 图标下方文字「攻击」（橙红）↔「防御」（蓝），点图标即切换；同帧顶栏 y≈51 也有
# 「攻击/防御」两个属性标签（3258/1129），所以判定区必须限定在头像行，不能全窗匹配。
# E 节点四连秒败的根因之一是只部署 1 人、站不住（11-14 取证），防御形态是实测解法。
# OCR 实测这两个词置信度 1.0（离线用 12-05 两张实拍帧验证），故按文字判定 + 点击
# 图标，不做颜色阈值判定（颜色随队伍主题变，文字更稳）。
ECHO_FORM_ATTACK = ("攻击",)
ECHO_FORM_DEFENSE = ("防御",)
# 头像行判定区：左起第 1~3 号头像区，含图标（y≈0.771）与文字（y≈0.810）；
# 上界 0.72 排除顶栏属性行，右界 0.40 排除 4~7 号头像（站位可能变，宁窄不乱切）。
ECHO_FORM_REGION = (0.18, 0.72, 0.40, 0.90)
# 「攻击/防御」文字 → 图标中心的实测偏移（1920 口径 px）：文字在图标正下方，
# 图标中心 ≈ 文字中心上方 42px（(503,874) → (500,832)）。随窗宽缩放。
ECHO_FORM_ICON_OFFSET_Y = 42
ECHO_FORM_SWITCH_TIMEOUT = 6.0    # 点完图标等文字翻转的窗口
ECHO_FORM_SWITCH_MAX_ATTEMPTS = 2  # 图标点击被吞/切换未生效时补一次


def _enter_club_page(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """主界面左上第 4 个图标进俱乐部；中途弹「新物品已存入仓库」点空白继续。"""
    if _stopped(stop_check):
        return False
    hwnd = _ensure_window(logger, hwnd)
    if not hwnd:
        return False
    _focus_game_window(logger, hwnd)
    _dismiss_overlay(logger, hwnd)
    center = _template_center(logger, hwnd, CLUB_ENTRY_TEMPLATE, frac_region=CLUB_ENTRY_REGION, threshold=0.85)
    if center:
        _pyautogui_click_guarded(*center)
        logger.info('[白荆回廊·俱乐部] 点击左上角俱乐部入口图标 @ %s', center)
    else:
        _click_ratio(logger, hwnd, CLUB_ENTRY_FALLBACK, "「俱乐部」入口图标（比例兜底）")
    if not _sleep(2.0, stop_check):
        return False
    # 直接进页面就最好；没进去通常是弹了「新物品已存入S.E.E.D.仓库」这类提示
    if _wait_page_markers(logger, hwnd, CLUB_PAGE_MARKERS, timeout=6.0, stop_check=stop_check):
        logger.info("[白荆回廊·俱乐部] 已进入俱乐部页面")
        return True
    logger.info("[白荆回廊·俱乐部] 未见俱乐部页面特征，点击空白区域继续")
    _dismiss_overlay(logger, hwnd)
    _click_ratio(logger, hwnd, CLUB_BLANK_CLICK, "空白区域（继续进入）")
    if not _sleep(1.5, stop_check):
        return False
    if _wait_page_markers(logger, hwnd, CLUB_PAGE_MARKERS, timeout=8.0, stop_check=stop_check):
        logger.info("[白荆回廊·俱乐部] 点击空白区域后已进入俱乐部页面")
        return True
    # 2026-10-22：两次都没进页面，重试一次入口点击（弹窗/加载挡掉首次点击时），
    # 再次以页面特征文字确认——不凭"点了就算"
    logger.info("[白荆回廊·俱乐部] 仍未进页面，重试点击俱乐部入口")
    _dismiss_overlay(logger, hwnd)
    center = _template_center(logger, hwnd, CLUB_ENTRY_TEMPLATE, frac_region=CLUB_ENTRY_REGION, threshold=0.85)
    if center:
        _pyautogui_click_guarded(center[0], center[1])
        logger.info('[白荆回廊·俱乐部] 重试点击俱乐部入口图标 @ %s', center)
    else:
        _click_ratio(logger, hwnd, CLUB_ENTRY_FALLBACK, "「俱乐部」入口图标（比例兜底）")
    if not _sleep(2.0, stop_check):
        return False
    if not _wait_page_markers(logger, hwnd, CLUB_PAGE_MARKERS, timeout=8.0, stop_check=stop_check):
        logger.warning("[白荆回廊·俱乐部] 未进入俱乐部页面")
        return False
    logger.info("[白荆回廊·俱乐部] 重试后已进入俱乐部页面")
    return True




def _claim_club_daily_task(logger: logging.Logger, hwnd, stop_check=None) -> str:
    """点「俱乐部每日任务」卡片领取，返回 purchased / already / no_claim / failed。

    领完后卡片会变成「今日任务已完成」（实测 2026-10-18 截图），这是唯一的成功凭据：
    页面顶栏那条「今日俱乐部奖励已领取」在进页面前就已存在，不能当领取结果。
    """
    if _ocr_best_match(logger, CLUB_DONE_TEXTS, hwnd, frac_region=CLUB_CARD_REGION, min_conf=0.55):
        logger.info("[白荆回廊·俱乐部] 卡片已是「今日任务已完成」，无需重复领取")
        return "already"
    # 先点卡片标题；有些版本标题即领取热区
    card = _ocr_best_match(
        logger, CLUB_DAILY_TASK_TEXTS, hwnd, frac_region=CLUB_CARD_REGION, min_conf=0.55
    )
    if card:
        _pyautogui_click_guarded(*card["center"])
        logger.info('[白荆回廊·俱乐部] 点击「俱乐部每日任务」卡片 @ %s', card['center'])
    else:
        _click_ratio(logger, hwnd, CLUB_CARD_FALLBACK, "「俱乐部每日任务」卡片（比例兜底）")
    if not _sleep(1.5, stop_check):
        return 'failed'
    # 领完后可能弹奖励提示，先清一次
    _dismiss_overlay(logger, hwnd)
    if _ocr_best_match(logger, CLUB_DONE_TEXTS, hwnd, frac_region=CLUB_CARD_REGION, min_conf=0.55):
        logger.info("[白荆回廊·俱乐部] 卡片已变为「今日任务已完成」")
        return "purchased"
    # 若弹出独立「领取」按钮则点掉（卡片点击不一定直接领）
    claim_clicked = False
    claim = _ocr_best_match(logger, CLUB_CLAIM_TEXTS, hwnd, frac_region=CLUB_CARD_REGION, min_conf=0.6)
    if claim:
        claim_clicked = True
        _pyautogui_click_guarded(*claim["center"])
        logger.info('[白荆回廊·俱乐部] 点击「领取」@ %s', claim['center'])
        if not _sleep(1.5, stop_check):
            return 'failed'
        _dismiss_overlay(logger, hwnd)
        if _ocr_best_match(logger, CLUB_DONE_TEXTS, hwnd, frac_region=CLUB_CARD_REGION, min_conf=0.55):
            logger.info("[白荆回廊·俱乐部] 点击「领取」后卡片显示「今日任务已完成」")
            return "purchased"
    # 兜底：点卡片中心（标题不是热区时）
    _click_ratio(logger, hwnd, CLUB_CARD_FALLBACK, "卡片中心（领取热区兜底）")
    if not _sleep(1.5, stop_check):
        return 'failed'
    _dismiss_overlay(logger, hwnd)
    if _ocr_best_match(logger, CLUB_DONE_TEXTS, hwnd, frac_region=CLUB_CARD_REGION, min_conf=0.55):
        logger.info("[白荆回廊·俱乐部] 点击卡片中心后显示「今日任务已完成」")
        return "purchased"
    # 没有可点的「领取」按钮：卡片点击本身没生效更可能是“今日无奖励可领”
    # （任务未完成或奖励已领），不要记成点击失败。只有确实点过「领取」仍未变化才算 failed。
    return "failed" if claim_clicked else "no_claim"




def _leave_club_page(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """俱乐部页返回主界面（左上「返回」→ ESC）。"""
    for attempt in range(1, MAX_CLOSE_ATTEMPTS + 1):
        if _stopped(stop_check):
            return False
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            return False
        _dismiss_overlay(logger, hwnd)
        ok, _ = detect_baijing_main_ui(logger, hwnd, budget_sec=2.0)
        if ok:
            logger.info("[白荆回廊·俱乐部] 已回到主界面")
            return True
        back = _ocr_best_match(logger, ("返回",), hwnd, frac_region=CLUB_BACK_REGION, min_conf=0.55)
        if back:
            _pyautogui_click_guarded(*back["center"])
            logger.info('[白荆回廊·俱乐部] 点击「返回」@ %s', back['center'])
        else:
            _focus_game_window(logger, hwnd)
            pyautogui.press("escape")
            logger.info('[白荆回廊·俱乐部] 按 ESC 返回主界面 (#%s/%s)', attempt, MAX_CLOSE_ATTEMPTS)
        if not _sleep(1.5, stop_check):
            return False
    ok, _ = detect_baijing_main_ui(logger, hwnd, budget_sec=2.0)
    if not ok:
        logger.warning("[白荆回廊·俱乐部] 多次尝试后仍未回到主界面")
    return ok




def _echo_texts(items: List[Dict], min_conf: float = 0.5) -> List[str]:
    """当帧 OCR 文本（置信度过滤）——回声猎区各判定共用。"""
    return [
        str(it.get("text") or "")
        for it in (items or [])
        if float(it.get("confidence") or 0) >= min_conf
    ]




def _echo_map_confirmed(items: List[Dict]) -> bool:
    """猎区地图 = 标题「回声猎区」+ ≥1 地图独有词（双证据，页面判定铁律）。

    俱乐部页入口卡片也有「回声猎区」四个字，单标题必误判；独有词取节点标签/
    重置倒计时/左下奖励入口（2026-11-13 地图页截图实测）。
    """
    texts = _echo_texts(items)
    if not any(m in t for t in texts for m in ECHO_MAP_TITLE):
        return False
    return any(m in t for t in texts for m in ECHO_MAP_BODY)




def _echo_reset_expiry(items: List[Dict]) -> str:
    """从「重置时间剩余N天」算已清标记过期日（ISO 日期）；读不到按保守值。

    读不到宁可短给（3 天后标记作废重打一遍）也不长给——标记错最多浪费一场，
    漏打是丢奖励。
    """
    for text in _echo_texts(items):
        m = ECHO_RESET_RE.search(text)
        if m:
            days = int(m.group(1))
            return time.strftime("%Y-%m-%d", time.localtime(time.time() + days * 86400))
    return time.strftime(
        "%Y-%m-%d", time.localtime(time.time() + ECHO_RESET_FALLBACK_DAYS * 86400)
    )




def _echo_load_marks(logger: logging.Logger) -> Dict:
    """读「已清节点」标记（workflow.db meta，JSON）；损坏/过期一律按无标记。

    标记只是跳过优化，不是真值闸：每次开打前还有详情面板「开始收录」在场与否
    这道实测判断（2026-11-13 口径）。用户手动打的节点标记不知道，最多重打一场。
    """
    try:
        from ..storage.workflow_db import WorkflowDB

        raw = WorkflowDB(str(WORKFLOW_DB_PATH)).get_task_meta(ECHO_META_KEY)
        marks = json.loads(raw) if raw else {}
        cleared = marks.get("cleared")
        period_end = str(marks.get("period_end") or "")
        if not isinstance(cleared, list) or not period_end:
            return {}
        if period_end < time.strftime("%Y-%m-%d"):  # 活动期已过 → 标记作废
            return {}
        return {"period_end": period_end, "cleared": [str(c) for c in cleared]}
    except Exception as exc:  # noqa: BLE001 - 标记读不到不影响作战，只当无标记
        logger.debug('[白荆回廊·俱乐部] 回声猎区已清标记读取失败（按无标记）: %s', exc)
        return {}




def _echo_save_marks(logger: logging.Logger, period_end: str, cleared: List[str]) -> None:
    """写「已清节点」标记；失败只告警——下次最多重打已清节点，无害。"""
    try:
        from ..storage.workflow_db import WorkflowDB

        WorkflowDB(str(WORKFLOW_DB_PATH)).set_task_meta(
            ECHO_META_KEY,
            json.dumps(
                {"period_end": period_end, "cleared": sorted(set(cleared))},
                ensure_ascii=False,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning('[白荆回廊·俱乐部] 回声猎区已清标记写入失败: %s', exc)




def _echo_node_labels(hwnd, items: List[Dict]) -> List[Dict]:
    """当前帧地图区内的节点标签（含「纯净回声」），按 x 从左到右排序。

    右界 0.70 含住节点 E 标签（x≈0.667，2026-11-14 实拍）并避开常驻会员排名
    面板（≈0.78）；详情面板标题同名「纯净回声·X」，靠 y≥0.35 与字母优先/5 标签
    x 序兜底双防线防混入（见 ECHO_NODE_REGION 注释）。窗口取不到（失效/测试桩）
    时退化为只按文本匹配不过滤区域。
    """
    region = _abs_region(hwnd, ECHO_NODE_REGION)
    out: List[Dict] = []
    for it in items or []:
        text = str(it.get("text") or "")
        if float(it.get("confidence") or 0) < 0.5 or ECHO_NODE_LABEL not in text:
            continue
        if region:
            ax, ay, aw, ah = region
            cx, cy = it.get("center") or (0, 0)
            if not (ax <= cx <= ax + aw and ay <= cy <= ay + ah):
                continue
        out.append(it)
    out.sort(key=lambda it: (it.get("center") or (0, 0))[0])
    return out




def _echo_letter_of(text: str) -> Optional[str]:
    """从「纯净回声·A」式文本提节点字母；认不出返回 None。

    分隔符放行 ≤2 个非字母数字字符（·/./-），且字母后不能再跟字母——防 OCR
    把两个标签并成一条时取错字母。
    """
    m = re.search(r"纯净回声[^\dA-Za-z]{0,2}([A-Ea-e])(?![A-Za-z])", text)
    return m.group(1).upper() if m else None




def _echo_pick_label(labels: List[Dict], letter: str) -> Optional[Dict]:
    """定位目标节点标签：OCR 文本里的字母优先，x 序兜底（仅当 5 个标签全在）。

    x 序兜底的依据：11-13 两张实机截图里 A~E 标签 x 严格递增；地图平移不影响
    相对顺序。凑不齐 5 个且字母认不出时宁可不点（交证据），绝不猜。
    """
    for it in labels:
        if _echo_letter_of(str(it.get("text") or "")) == letter:
            return it
    if len(labels) == len(ECHO_NODE_LETTERS):
        return labels[ECHO_NODE_LETTERS.index(letter)]
    return None


def _echo_node_cleared(logger: logging.Logger, hwnd, label: Dict) -> bool:
    """节点标签右侧 ✅（绿色双勾）模板命中 = 该节点已收录。

    已清节点点开详情面板照样有「开始收录」（可重打），OCR 无法区分「待打」
    和「已清」，不拦住就是白白重打一场、还可能像 #427 那样战败误报。探区取
    标签中心右侧一条带（偏移按 1920 参考随窗宽缩放）。模板缺失/窗口失效/
    标签出界一律返回 False——fail-open 退回原「按 marks 补打」行为，宁可多打
    一场也不能因图标识别失败漏奖励。
    """
    if not hwnd:
        return False
    rect = _abs_region(hwnd, (0.0, 0.0, 1.0, 1.0))
    if not rect:
        return False
    ax, ay, aw, ah = rect
    if not aw or not ah:
        return False
    cx, cy = label.get("center") or (0, 0)
    if not (ax <= cx <= ax + aw and ay <= cy <= ay + ah):
        return False
    k = aw / float(TEMPLATE_REFERENCE_WIDTH)
    dx0, dx1, dy = ECHO_NODE_CLEARED_PROBE
    lx, ly = cx - ax, cy - ay
    frac = ((lx + dx0 * k) / aw, (ly - dy * k) / ah,
            (lx + dx1 * k) / aw, (ly + dy * k) / ah)
    hit = _template_center(
        logger, hwnd, ECHO_NODE_CLEARED_TEMPLATE,
        frac_region=frac, threshold=ECHO_NODE_CLEARED_THRESHOLD,
    )
    return hit is not None




def _echo_wait_map(
    logger: logging.Logger, hwnd, stop_check, timeout: float = ECHO_WAIT_MAP
) -> Tuple[bool, List[Dict], str]:
    """轮询等猎区地图双证据确认；返回 (ok, 确认帧 items, 重置过期日)。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _stopped(stop_check):
            return False, [], ""
        items = _scene_results(logger, hwnd)
        if _echo_map_confirmed(items):
            return True, items, _echo_reset_expiry(items)
        if not _sleep(1.0, stop_check):
            return (False, [], '')
    return False, [], ""




def _echo_panel_claim(
    logger: logging.Logger, hwnd, stop_check, timeout: float = ECHO_WAIT_PANEL
) -> Optional[Dict]:
    """点节点标签后等详情面板「开始收录」；没有 = 锁定/不可打（顺序链终止）。

    锁定节点在地图上照样有标签（11-13 截图 B~E 带锁），点开没有「开始收录」
    才是不可打的实锤，所以这道闸不能省。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _stopped(stop_check):
            return None
        hit = _ocr_best_match(
            logger, ECHO_CLAIM_TEXTS, hwnd,
            frac_region=ECHO_CLAIM_REGION, min_conf=0.55,
        )
        if hit:
            return hit
        if not _sleep(1.0, stop_check):
            return None
    return None




def _echo_result_frame(items: List[Dict]) -> bool:
    """回声猎区胜利结算页（2026-11-14 实机）：「任务完成」+「关卡目标」双词同帧。

    文案与拟合回归的「作战完成/达成波次」完全不同——fitting 的 result 分类
    不认这页，首次实机打完 A 后分类恒 unknown，收敛循环干等 480s 报败。
    """
    texts = [_normalize_text(str(it.get("text") or "")) for it in items or []]
    return (
        any("任务完成" in t for t in texts if t)
        and any("关卡目标" in t for t in texts if t)
    )




def _echo_defeat_frame(items: List[Dict]) -> bool:
    """回声猎区战败页（2026-11-14 实机）：「任务失败」与「推荐」双词同帧。

    战斗目标横幅也含「任务失败」字样，单词命中是误报陷阱（会话两次实锤：
    误点把开场过场点没了、假回图还假写已清标记）；真战败页独有「推荐您：
    提升刻印/培养同调者」卡片，必须与「推荐」同帧才算战败。
    """
    texts = [_normalize_text(str(it.get("text") or "")) for it in items or []]
    return (
        any("任务失败" in t for t in texts if t)
        and any("推荐" in t for t in texts if t)
    )




def _echo_deploy_phase_pending(items: List[Dict]) -> bool:
    """布阵页帧读到阶段指示「2/2」→ 还有下一阶段待打（转阶段，不是战败）。

    2026-11-30 #560 与 12-01 #581 两张回布阵页取证帧都在 (~195,77) 稳定读到
    「2/2」置信度 1.00，实测确认是两阶段战斗的阶段指示（1/2 起打、2/2 转阶段）。
    只认整框「2/2」或「2/2…」前缀（防「12/2」这类截断误配）；布阵页其它数字
    （属性/刻印激励 6/10、8/10）都不以 2/2 开头。
    """
    for it in items or []:
        t = _normalize_text(str(it.get("text") or ""))
        if t == "2/2" or t.startswith("2/2"):
            return True
    return False




def _echo_wait_battle_settled(  # noqa: C901
    logger: logging.Logger, hwnd, stop_check, deadline: float
) -> Tuple[bool, str, List[Dict]]:
    """战斗开始后自适应等收敛：结算/战败/奖励/浮层逐个点掉，回猎区地图算完成。

    2026-11-14 实机收口（A~D + boss 全打过），战后落点全套实锤：
    - 胜利结算页「任务完成/关卡目标」→ 点空白推进（`_echo_result_frame`）；
    - 战败页「任务失败+推荐您」不自动消失（实机挂 8 分钟）→ 点空白推进，
      点完回图但节点没打下来——返回 map_defeated 让调用方不写已清标记；
    - 战斗目标横幅含「任务失败」，单词误报会把开场过场点没，战败判定必须
      与「推荐」同帧（`_echo_defeat_frame`）；
    - 奖励页点「点击屏幕继续」、物品浮层按 ESC、地图双证据先到先收（原口径）。
    全程心跳日志，超时交调用方落证据。
    """
    from .baijing_fitting import (  # 延迟导入：fitting 懒引用本模块，防环
        _dismiss_item_popup,
        _page_now,
        P_RESULT_CONTINUE,
        P_REWARD_CONTINUE,
    )

    last_heartbeat = 0.0
    last_page, last_items = "unknown", []
    defeated = False  # 本场点过战败页 → 回图也不算收录（防假清标记）
    seen_non_deploy = False
    phase_restarts = 0   # 转阶段重开次数（见 deploy 回落分支）
    started = time.time()
    while time.time() < deadline:
        if _stopped(stop_check):
            return False, "用户停止", last_items
        page, items = _page_now(logger, hwnd)
        last_page, last_items = page, items
        if page != "deploy":
            seen_non_deploy = True
        else:
            # 2026-11-30 #560：节点 B 开战约 2 分钟后回到布阵页，旧逻辑把 deploy
            # 当"还在打"空等到 480s；离开过布阵页又回来 = 本轮没打赢；开场 30s
            # 仍停在布阵页 = 根本没开打。都直接判失败，交给场景恢复退场。
            #
            # 2026-12-01 #581（实测）：回声猎区节点战斗**分两阶段**，第 1 阶段
            # 打完会正常回到布阵页等重新布阵开打第 2 阶段——11-30/12-01 两帧
            # 都在布阵页稳定读到「2/2」（置信度 1.00），即转阶段信号，不是战败。
            # 命中「2/2」且尚未转过阶段 → 重新布阵点「开始战斗」继续等收敛
            # （期限共用本场 deadline）；没读到「2/2」或已转过仍回布阵页 →
            # 维持战败/未开打判定落证据。
            if seen_non_deploy or time.time() - started >= 30:
                if (
                    seen_non_deploy
                    and phase_restarts < ECHO_PHASE_MAX_RESTARTS
                    and _echo_deploy_phase_pending(items)
                ):
                    phase_restarts += 1
                    started = time.time()   # 重置开场计时，别让下一轮 30s 闸误判没开打
                    logger.info(
                        '[白荆回廊·俱乐部] 回声猎区：战斗回布阵页且读到阶段「2/2」，判定转阶段（重开 %s/%s），重新布阵点「开始战斗」',
                        phase_restarts,
                        ECHO_PHASE_MAX_RESTARTS,
                    )
                    ok2, why2, page2, items2 = _echo_deploy_and_start(
                        logger, hwnd, stop_check, switch_form=False
                    )
                    last_page, last_items = page2, items2
                    if ok2:
                        if not _sleep(1.0, stop_check):
                            return (False, '用户停止', last_items)
                        continue
                    return False, f"转阶段重新布阵未开打（{why2}）", items2
                return False, "战斗退回布阵页（deploy，疑似战败/未开打）", items
        if _echo_map_confirmed(items):
            return True, ("map_defeated" if defeated else "map"), items
        if _echo_result_frame(items):
            _click_ratio(logger, hwnd, P_RESULT_CONTINUE, "回声猎区结算页点空白")
            if not _sleep(2.0, stop_check):
                return (False, '用户停止', last_items)
            continue
        if _echo_defeat_frame(items):
            # 点位取屏幕中心，避开左侧「前往提升刻印/培养同调者」按钮（点了
            # 会跳养成页）；战败流程：点空白 → 回猎区地图（节点未清）。
            _click_ratio(logger, hwnd, P_RESULT_CONTINUE, "回声猎区战败页点空白")
            defeated = True
            if not _sleep(2.5, stop_check):
                return (False, '用户停止', last_items)
            continue
        if page == "result":
            _click_ratio(logger, hwnd, P_RESULT_CONTINUE, "回声猎区结算页点空白")
            if not _sleep(2.0, stop_check):
                return (False, '用户停止', last_items)
            continue
        if page == "reward":
            _click_ratio(logger, hwnd, P_REWARD_CONTINUE, "回声猎区奖励页继续")
            if not _sleep(2.0, stop_check):
                return (False, '用户停止', last_items)
            continue
        if page == "item_popup":
            _dismiss_item_popup(logger, hwnd)
            continue
        cont = next(
            (it for it in items or [] if "点击屏幕继续" in str(it.get("text") or "")),
            None,
        )
        if cont and page == "unknown":
            _pyautogui_click_guarded(*cont["center"])
            logger.info("[白荆回廊·俱乐部] 回声猎区：点「点击屏幕继续」推进过场")
            if not _sleep(1.5, stop_check):
                return (False, '用户停止', last_items)
            continue
        now = time.time()
        if now - last_heartbeat >= ECHO_HEARTBEAT_SEC:
            texts = _echo_texts(items)
            extra = next((t for t in texts if "波次" in t or "%" in t), "")
            logger.info('[白荆回廊·俱乐部] 回声猎区战斗挂机中… 页面=%s %s', page, extra)
            last_heartbeat = now
        if not _sleep(1.0, stop_check):
            return (False, '用户停止', last_items)
    return False, f"战斗未收敛（{last_page}）", last_items




def _echo_boss_panel_confirmed(items: List[Dict]) -> bool:
    """boss 面板 = 标题「不协和音」+ ≥1 面板独有词（双证据，铁律禁单标题）。

    地图 boss 标签与面板标题同名；地图上点 boss 标题只展开「已收录」条（无
    面板独有词，不会误判）；战后总结页（出战队伍/重新降噪）无 boss 标题，
    同样不匹配——总结页要用「返回」退回面板。
    """
    texts = _echo_texts(items)
    if not any(ECHO_BOSS_TITLE in t for t in texts):
        return False
    return any(m in t for t in texts for m in ECHO_BOSS_PANEL_MARKS)




def _echo_read_score_value(items: List[Dict], label: str) -> Optional[int]:
    """读 boss 面板某个分贝字段（label 下方的纯数字）；读不到返回 None。

    实测 label 与数字常被 OCR 拆成两条（label (1559,580) / 数字 (1561,618)，
    同列 dy≈38）：先试 label 自带数字，再找 label 正下方 20~90px 的纯数字条目。
    面板上「本期最高分贝」「今日降噪分贝」两列并排（实测 x≈1559 / 1766），
    同排两个数值相隔 ~200px：按 |dx| 取最近者并限 ≤80，防读串到隔壁列。
    千分位逗号（19,532）OCR 偶尔出现，先去掉再判纯数字。
    """
    for it in items or []:
        text = str(it.get("text") or "")
        if label not in text:
            continue
        m = re.search(label + r"\D*(\d+)", text)
        if m:
            return int(m.group(1))
        tx, ty = it.get("center") or (0, 0)
        best: Optional[Tuple[int, int]] = None
        for it2 in items or []:
            t2 = _normalize_text(str(it2.get("text") or "")).replace(",", "").replace("，", "")
            if not t2.isdigit():
                continue
            cx, cy = it2.get("center") or (0, 0)
            if abs(cx - tx) <= 80 and 20 <= cy - ty <= 90:
                dx = abs(cx - tx)
                if best is None or dx < best[0]:
                    best = (dx, int(t2))
        return best[1] if best is not None else None
    return None




def _echo_read_top_score(items: List[Dict]) -> Optional[int]:
    """读 boss 面板「本期最高分贝」数值；读不到返回 None（调用方按开打处理）。"""
    return _echo_read_score_value(items, "本期最高分贝")




def _echo_read_today_score(items: List[Dict]) -> Optional[int]:
    """读 boss 面板「今日降噪分贝」数值；读不到返回 None（调用方按未降噪尝试扫荡）。"""
    return _echo_read_score_value(items, "今日降噪分贝")




def _echo_read_ladder_tiers(
    items: List[Dict], region: Optional[Tuple[int, int, int, int]] = None
) -> List[Tuple[int, int, int]]:
    """读 boss 面板「个人声量奖励」档位金额，返回 [(金额, x, y)] 按 y 升序。

    档位金额随期次变化（11 月 9000~1000，12 月 60000~40000，2026-12-13 #773），
    不能再按固定元组匹配。约束：4~6 位纯数字且中心落在 region；调用方传
    `_abs_region(hwnd, ECHO_BOSS_LADDER_AMOUNT_REGION)`（x<0.10 窗宽），把右侧
    奖励数量（120/60）和右侧分贝数值挡在外面。「当前：71489」整条不是纯数字；
    若 OCR 把「当前」与数字拆成两条，则按「当前」标签同高 ±45px、横向 ±240px
    的邻近条目剔除（实测当前行 y≈915，最低档 y≈818）。region=None（窗口失效）
    直接返回 []——宁可不点，也不在没区域约束的全窗里猜金额。
    """
    if not region:
        return []
    ax, ay, aw, ah = region
    current_marks: List[Tuple[int, int]] = []
    for it in items or []:
        t = _normalize_text(str(it.get("text") or ""))
        if "当前" not in t:
            continue
        cx, cy = it.get("center") or (0, 0)
        current_marks.append((int(cx), int(cy)))
    out: List[Tuple[int, int, int]] = []
    for it in items or []:
        # 千分位逗号（60,000）在 OCR 里偶尔出现，先去掉再判纯数字
        t = _normalize_text(str(it.get("text") or "")).replace(",", "").replace("，", "")
        if not t.isdigit() or not (4 <= len(t) <= 6):
            continue
        cx, cy = it.get("center") or (0, 0)
        if not (ax <= cx <= ax + aw and ay <= cy <= ay + ah):
            continue
        if any(abs(cy - oy) <= 45 and abs(cx - ox) <= 240 for ox, oy in current_marks):
            continue
        out.append((int(t), int(cx), int(cy)))
    out.sort(key=lambda p: p[2])
    return out




def _echo_boss_top_tier(tiers: List[Tuple[int, int, int]]) -> Optional[int]:
    """从阶梯档位里取顶档金额；读到的档位不足 ECHO_BOSS_LADDER_MIN_TIERS 返回 None。

    只读到一两档时可能是 OCR 漏了最高的那档，按顶档判「已满」会少打一期；
    宁可沿用旧行为开打（战斗无收益只是多花几分钟，漏奖励才是真损失）。
    """
    if len(tiers) < ECHO_BOSS_LADDER_MIN_TIERS:
        return None
    return max(t[0] for t in tiers)




def _echo_boss_open_panel(logger: logging.Logger, hwnd, stop_check=None) -> bool:
    """从猎区地图打开 boss 面板：点 OCR 标签 → 面板双证据；未开再点图标兜底。

    11-14 实测：点标题只展开「已收录」条，完整面板要点 boss 图标——顺序固定
    「标题 → 图标」，图标比例只在标题点完仍无面板时才用。
    """
    hit = _ocr_best_match(logger, (ECHO_BOSS_TITLE,), hwnd, min_conf=0.55)
    if not hit:
        logger.warning("[白荆回廊·俱乐部] 回声猎区 boss：地图未定位「不协和音」标签")
        return False
    _pyautogui_click_guarded(*hit["center"])
    logger.info('[白荆回廊·俱乐部] 回声猎区 boss：点击 boss 标签 @ %s', hit['center'])
    if not _sleep(2.0, stop_check):
        return False
    if _echo_boss_panel_confirmed(_scene_results(logger, hwnd)):
        return True
    _click_ratio(logger, hwnd, ECHO_BOSS_ICON_FALLBACK, "回声猎区 boss 图标")
    if not _sleep(2.0, stop_check):
        return False
    return _echo_boss_panel_confirmed(_scene_results(logger, hwnd))




def _echo_click_back(logger: logging.Logger, hwnd, items=None, label="返回") -> bool:
    """点页面左上「返回」：当帧 OCR 精确命中「返回」优先，认不到才用实测比例兜底。

    2026-12-27 实拍：boss 面板「返回」已被 UI 改到最左（x≈0.05），旧比例兜底
    0.101 落在按钮外 → 阶梯领完回不去地图、左下分贝奖励整段跳过还报了 failed。
    OCR 命中返回 True；走比例兜底返回 False。
    """
    if items is None:
        items = _scene_results(logger, hwnd)
    hit = _pick_result(
        logger, hwnd, items, ECHO_BACK_TEXTS,
        frac_region=ECHO_BACK_REGION, min_conf=0.55, exact_only=True,
    )
    if hit:
        _pyautogui_click_guarded(*hit["center"])
        logger.info('[白荆回廊·俱乐部] 回声猎区：OCR 命中「返回」→ %s @ %s', label, hit['center'])
        return True
    _click_ratio(logger, hwnd, ECHO_BOSS_BACK_FALLBACK, label)
    return False




def _echo_boss_wait_settled(
    logger: logging.Logger, hwnd, stop_check, deadline: float
) -> Tuple[bool, str, List[Dict]]:
    """boss 计分战收敛：作战完成点空白 → 总结页点「返回」→ 回 boss 面板算完成。

    boss 战后落点（11-14 实机）：「作战完成/有效分贝/总分贝」计分结算页（无
    「达成波次」，fitting result 分类不认）点空白 → 总结页「出战队伍/本轮分贝/
    重新降噪」（无 boss 标题，面板判定不认，必须单独分支）点左上「返回」→
    boss 面板。地图先到先收；战败页/奖励页/物品浮层按节点同款防御性覆盖
    （计分战理论不败，实测未覆盖败态）。返回 (ok, "boss_panel"|"map", items)。
    """
    from .baijing_fitting import (  # 延迟导入：fitting 懒引用本模块，防环
        _dismiss_item_popup,
        _page_now,
        P_RESULT_CONTINUE,
        P_REWARD_CONTINUE,
    )

    last_heartbeat = 0.0
    last_page, last_items = "unknown", []
    while time.time() < deadline:
        if _stopped(stop_check):
            return False, "用户停止", last_items
        page, items = _page_now(logger, hwnd)
        last_page, last_items = page, items
        texts = [_normalize_text(str(it.get("text") or "")) for it in items or []]
        if _echo_map_confirmed(items):
            return True, "map", items
        if _echo_boss_panel_confirmed(items):
            return True, "boss_panel", items
        if _echo_result_frame(items) or _echo_defeat_frame(items) or any(
            "作战完成" in t for t in texts if t
        ):
            _click_ratio(logger, hwnd, P_RESULT_CONTINUE, "回声猎区 boss 结算页点空白")
            if not _sleep(2.0, stop_check):
                return (False, '用户停止', last_items)
            continue
        if any("出战队伍" in t for t in texts if t):
            _echo_click_back(logger, hwnd, items, "回声猎区 boss 总结页点返回")
            if not _sleep(2.0, stop_check):
                return (False, '用户停止', last_items)
            continue
        if page == "reward":
            _click_ratio(logger, hwnd, P_REWARD_CONTINUE, "回声猎区 boss 奖励页继续")
            if not _sleep(2.0, stop_check):
                return (False, '用户停止', last_items)
            continue
        if page == "item_popup":
            _dismiss_item_popup(logger, hwnd)
            continue
        cont = next(
            (it for it in items or [] if "点击屏幕继续" in str(it.get("text") or "")),
            None,
        )
        if cont:
            _pyautogui_click_guarded(*cont["center"])
            if not _sleep(1.5, stop_check):
                return (False, '用户停止', last_items)
            continue
        now = time.time()
        if now - last_heartbeat >= ECHO_HEARTBEAT_SEC:
            logger.info('[白荆回廊·俱乐部] 回声猎区 boss 挂机中… 页面=%s', page)
            last_heartbeat = now
        if not _sleep(1.0, stop_check):
            return (False, '用户停止', last_items)
    return False, f"boss 战未收敛（{last_page}）", last_items




def _echo_confirm_autoteam(logger: logging.Logger, hwnd, items: List[Dict]) -> None:
    """点「编队成员数量不足，是否自动编队？」弹窗的「确认」自动编队。

    只在调用方已确认弹窗文案在场时调用（本函数不重复判页）；「确认」走 OCR
    精确匹配 + 弹窗区域过滤（正文同帧也有「确认」意象，禁模糊匹配），认不到
    才用 11-14 实测比例兜底。点击动作统一走 guarded 点击，不抛异常。
    """
    confirm = _pick_result(
        logger, hwnd, items, ("确认",),
        frac_region=(0.45, 0.55, 0.90, 0.80), min_conf=0.6, exact_only=True,
    )
    if confirm:
        _pyautogui_click_guarded(*confirm["center"])
        logger.info(
            '[白荆回廊·俱乐部] 回声猎区 boss：编队成员不足 → 点「确认」自动编队 @ %s', confirm['center']
        )
        return
    _click_ratio(
        logger, hwnd, ECHO_AUTOFORM_CONFIRM_FALLBACK, "回声猎区 boss 自动编队确认(比例兜底)"
    )




def _echo_boss_quick_sweep(  # noqa: C901
    logger: logging.Logger, hwnd, items: List[Dict], stop_check=None
) -> Tuple[str, str]:
    """本期已打过后的每日扫荡：面板有「快速降噪」→ 点它 → 收敛 → 今日分贝到账验证。

    2026-12-27 用户实拍：boss 面板「已完成」+「快速降噪/重新降噪」在场、
    「今日降噪分贝 0」——旧闸门把「快速降噪」在场直接当「本期已打过，只领奖励」
    返回 skipped，结果扫荡一次都不点。新口径：闸门照旧不重打计分战，但：
    - 今日降噪分贝已是正数 → 今日已降噪，幂等跳过（不重复耗次数）；
    - 面板有「快速降噪」→ OCR 定位点击（禁比例盲点），确认弹窗（确认/确定 +
      取消 同帧，或 确认 + 降噪 文案）点「确认」，结算/总结/奖励浮层按 boss
      战同款收口，最后读「今日降噪分贝」> 0 才算到账；
    - 点完 10s 仍停在原面板且分贝还是 0 → 按当帧重新定位又点一次（只一次）；
      仍 0 或读不到 → 落 flow_failures 证据、报 failed，不假成功；
    - 面板没有「快速降噪」（只有重新降噪）→ 按已打过跳过只领奖励。
    返回 (status, detail)，status ∈ swept / skipped / failed。
    """
    from .baijing_fitting import P_RESULT_CONTINUE  # 延迟导入：fitting 懒引用本模块，防环

    today_before = _echo_read_today_score(items)
    if today_before is not None and today_before > 0:
        logger.info(
            '[白荆回廊·俱乐部] 回声猎区 boss：今日降噪分贝 %s 已完成，跳过快速降噪', today_before
        )
        return "skipped", f"boss：本期已打过，今日降噪分贝 {today_before}（今日已降噪）"
    btn = _pick_result(
        logger, hwnd, items, ECHO_BOSS_QUICK_TEXTS,
        frac_region=ECHO_BOSS_QUICK_REGION, min_conf=0.55, exact_only=True,
    )
    if not btn:
        logger.info("[白荆回廊·俱乐部] 回声猎区 boss：本期已打过（面板无「快速降噪」按钮），只领奖励")
        return "skipped", "boss：本期已打过（无快速降噪可点），只领奖励"
    _pyautogui_click_guarded(*btn["center"])
    logger.info('[白荆回廊·俱乐部] 回声猎区 boss：点击「快速降噪」@ %s', btn['center'])
    if not _sleep(2.0, stop_check):
        return "failed", "boss：用户停止"
    deadline = time.time() + ECHO_BOSS_QUICK_TIMEOUT
    verify_deadline = time.time() + ECHO_BOSS_QUICK_VERIFY_SEC
    panel_verify_deadline: Optional[float] = None
    retried = False
    left_panel = False
    confirm_clicks = 0
    last_items: List[Dict] = items
    while time.time() < deadline:
        if _stopped(stop_check):
            return "failed", "boss：用户停止"
        items = _scene_results(logger, hwnd)
        last_items = items
        texts = [_normalize_text(str(it.get("text") or "")) for it in items or []]
        on_panel = _echo_boss_panel_confirmed(items)
        on_map = _echo_map_confirmed(items)
        # 确认框：确认/确定 按钮在弹窗区，同帧有「取消」或「降噪」文案才认（防误点正文）
        confirm = _pick_result(
            logger, hwnd, items, ("确认", "确定"),
            frac_region=(0.35, 0.35, 0.95, 0.9), min_conf=0.6, exact_only=True,
        )
        if confirm and confirm_clicks < ECHO_BOSS_QUICK_CONFIRM_MAX:
            cancel = _pick_result(
                logger, hwnd, items, ("取消",),
                frac_region=(0.35, 0.35, 0.95, 0.9), min_conf=0.6, exact_only=True,
            )
            if cancel or any("降噪" in t for t in texts if t):
                _pyautogui_click_guarded(*confirm["center"])
                confirm_clicks += 1
                logger.info(
                    '[白荆回廊·俱乐部] 回声猎区 boss：快速降噪确认框 → 点「确认」@ %s',
                    confirm['center'],
                )
                if not _sleep(1.5, stop_check):
                    return "failed", "boss：用户停止"
                continue
        if _echo_result_frame(items) or _echo_defeat_frame(items) or any(
            "作战完成" in t for t in texts if t
        ):
            left_panel = True
            _click_ratio(logger, hwnd, P_RESULT_CONTINUE, "回声猎区快速降噪结算页点空白")
            if not _sleep(2.0, stop_check):
                return "failed", "boss：用户停止"
            continue
        if any("出战队伍" in t for t in texts if t):
            left_panel = True
            _echo_click_back(logger, hwnd, items, "回声猎区快速降噪总结页点返回")
            if not _sleep(2.0, stop_check):
                return "failed", "boss：用户停止"
            continue
        if any("新物品已存入" in t for t in texts if t):
            _click_ratio(logger, hwnd, P_RESULT_CONTINUE, "回声猎区快速降噪奖励浮层点空白")
            if not _sleep(1.5, stop_check):
                return "failed", "boss：用户停止"
            continue
        cont = next(
            (it for it in items or [] if "点击屏幕继续" in str(it.get("text") or "")),
            None,
        )
        if cont:
            _pyautogui_click_guarded(*cont["center"])
            if not _sleep(1.5, stop_check):
                return "failed", "boss：用户停止"
            continue
        if on_map:
            left_panel = True
            # 扫荡直接回地图：重开 boss 面板才能读今日降噪分贝验证
            if not _echo_boss_open_panel(logger, hwnd, stop_check):
                reason = "boss：快速降噪后回到地图，但重开 boss 面板失败（无法验证到账）"
                _record_step_failure(
                    logger, hwnd, "俱乐部回声猎区:boss快速降噪", reason, ocr_results=last_items
                )
                return "failed", reason
            items = _scene_results(logger, hwnd)
            last_items = items
            cur = _echo_read_today_score(items)
            if cur is not None and cur > 0:
                logger.info(
                    '[白荆回廊·俱乐部] 回声猎区 boss：快速降噪完成，今日降噪分贝 %s（原 %s）',
                    cur, today_before,
                )
                return "swept", f"boss：本期已打过，快速降噪完成（今日降噪分贝 {cur}）"
            panel_verify_deadline = time.time() + ECHO_BOSS_QUICK_VERIFY_SEC
            if not _sleep(1.0, stop_check):
                return "failed", "boss：用户停止"
            continue
        if on_panel:
            cur = _echo_read_today_score(items)
            if cur is not None and cur > 0:
                logger.info(
                    '[白荆回廊·俱乐部] 回声猎区 boss：快速降噪完成，今日降噪分贝 %s（原 %s）',
                    cur, today_before,
                )
                return "swept", f"boss：本期已打过，快速降噪完成（今日降噪分贝 {cur}）"
            now = time.time()
            if left_panel:
                if panel_verify_deadline is None:
                    panel_verify_deadline = now + ECHO_BOSS_QUICK_VERIFY_SEC
                if now >= panel_verify_deadline:
                    break
            elif now >= verify_deadline:
                if retried:
                    break
                retried = True
                btn2 = _pick_result(
                    logger, hwnd, items, ECHO_BOSS_QUICK_TEXTS,
                    frac_region=ECHO_BOSS_QUICK_REGION, min_conf=0.55, exact_only=True,
                )
                if not btn2:
                    break
                _pyautogui_click_guarded(*btn2["center"])
                logger.warning(
                    '[白荆回廊·俱乐部] 回声猎区 boss：点「快速降噪」%.0fs 后今日降噪分贝仍为 %s，'
                    '按当帧重新定位再点一次 @ %s',
                    ECHO_BOSS_QUICK_VERIFY_SEC, cur, btn2['center'],
                )
                verify_deadline = now + ECHO_BOSS_QUICK_VERIFY_SEC
                if not _sleep(1.5, stop_check):
                    return "failed", "boss：用户停止"
                continue
        if not _sleep(1.0, stop_check):
            return "failed", "boss：用户停止"
    cur_end = _echo_read_today_score(last_items)
    reason = f"boss：已点「快速降噪」但今日降噪分贝未更新（点击前 {today_before}，末帧 {cur_end}）"
    _record_step_failure(
        logger, hwnd, "俱乐部回声猎区:boss快速降噪", reason, ocr_results=last_items
    )
    return "failed", reason




def _echo_boss_fight(logger: logging.Logger, hwnd, stop_check=None) -> Tuple[str, str]:  # noqa: C901
    """中央 boss 计分战：地图 → boss 面板 → 战斗闸门 → 开始降噪 → 收敛。

    战斗闸门（计分战无重复收益，别天天白打）：面板出现「重新降噪/快速降噪」
    （本期已打过）→ 不重打计分战，但面板有「快速降噪」时做每日扫荡
    （`_echo_boss_quick_sweep`，swept）再领奖励；或「本期最高分贝」≥ 面板左侧
    阶梯实际顶档 → 跳过战斗只领奖励；重置期后分数闸门自动重开。顶档从当帧
    OCR 读（11 月 9000 / 12 月 60000，见 #773），读不到足够档位就不启用分数
    闸门、按开打处理。编队页可能为空 → 「编队成员数量不足，是否自动编队？」
    弹窗点「确认」（OCR 精确匹配 + 比例兜底）后重等编队页；该弹窗也可能在点
    「作战开始」之后才弹（2026-12-13 实锤），开打等待里同样兜住。返回
    (status, detail)，status ∈ fought / swept / skipped / failed。
    """
    from .baijing_fitting import (  # 延迟导入：fitting 懒引用本模块，防环
        _click,
        _page_now,
        _wait_deploy_settled,
        _wait_page,
        BATTLE_START_MAX_ATTEMPTS,
        BATTLE_VERIFY_DELAY_SEC,
        P_BATTLE_START,
        P_TEAM_START,
        WAIT_DEPLOY,
        WAIT_TEAM,
    )

    ok, _items, _expiry = _echo_wait_map(logger, hwnd, stop_check)
    if not ok:
        return "failed", "boss：进页后未见猎区地图"
    if not _echo_boss_open_panel(logger, hwnd, stop_check):
        _record_step_failure(
            logger, hwnd, "俱乐部回声猎区:boss面板", "点标题/图标都未开出 boss 面板")
        return "failed", "boss：面板未打开"
    items = _scene_results(logger, hwnd)
    texts = [_normalize_text(str(it.get("text") or "")) for it in items]
    if any(m in t for t in texts for m in ECHO_BOSS_FIGHT_DONE_MARKS):
        logger.info("[白荆回廊·俱乐部] 回声猎区 boss：本期已打过（重新降噪/快速降噪在场）→ 快速降噪/只领奖励")
        return _echo_boss_quick_sweep(logger, hwnd, items, stop_check)
    top = _echo_read_top_score(items)
    tiers = _echo_read_ladder_tiers(
        items, _abs_region(hwnd, ECHO_BOSS_LADDER_AMOUNT_REGION)
    )
    top_tier = _echo_boss_top_tier(tiers)
    if top is not None and top_tier is not None and top >= top_tier:
        logger.info(
            '[白荆回廊·俱乐部] 回声猎区 boss：本期最高分贝 %s 已达面板顶档 %s（读到 %s 档），跳过战斗', top, top_tier, len(tiers)
        )
        return "skipped", f"boss：本期最高分贝 {top} 已达顶档 {top_tier}，只领奖励"
    if top_tier is None:
        logger.info(
            '[白荆回廊·俱乐部] 回声猎区 boss：阶梯只读到 %s 档，分数闸门不启用，按开打处理', len(tiers)
        )
    fight = _ocr_best_match(
        logger, ECHO_BOSS_FIGHT_TEXTS, hwnd,
        frac_region=(0.55, 0.80, 1.0, 1.0), min_conf=0.55,
    )
    if fight:
        _pyautogui_click_guarded(*fight["center"])
    else:
        _click_ratio(logger, hwnd, ECHO_BOSS_FIGHT_FALLBACK, "回声猎区 boss 开始降噪(比例兜底)")
    logger.info("[白荆回廊·俱乐部] 回声猎区 boss：已点「开始降噪」，等编队页")
    if not _sleep(2.0, stop_check):
        return ('failed', 'boss：用户停止')
    ok, page, _items = _wait_page(logger, hwnd, "team", WAIT_TEAM, stop_check)
    if not ok:
        # boss 编队页常为空：压着「编队成员数量不足」弹窗时点「确认」自动编队
        items = _scene_results(logger, hwnd)
        texts = [_normalize_text(str(it.get("text") or "")) for it in items]
        if not any(ECHO_AUTOFORM_TEXTS[0] in t for t in texts if t):
            return "failed", f"boss：编队页未就绪（{page}）"
        _echo_confirm_autoteam(logger, hwnd, items)
        logger.info("[白荆回廊·俱乐部] 回声猎区 boss：编队成员不足，已确认自动编队")
        if not _sleep(2.5, stop_check):
            return ('failed', 'boss：用户停止')
        ok, page, _items = _wait_page(logger, hwnd, "team", WAIT_TEAM, stop_check)
        if not ok:
            return "failed", f"boss：自动编队后编队页仍未就绪（{page}）"
    if not _click(logger, hwnd, P_TEAM_START, "作战开始"):
        return "failed", "boss：「作战开始」点击失败"
    deadline = time.time() + max(WAIT_DEPLOY, 10.0)
    entered, page = False, "unknown"
    wait_items: List[Dict] = []
    autoteam_confirmed = False
    restart_clicked = False
    while time.time() < deadline:
        if _stopped(stop_check):
            return "failed", "boss：用户停止"
        page, wait_items = _page_now(logger, hwnd)
        if page in ("deploy", "battle"):
            entered = True
            break
        wait_texts = [
            _normalize_text(str(it.get("text") or "")) for it in wait_items or []
        ]
        dialog_up = any(ECHO_AUTOFORM_TEXTS[0] in t for t in wait_texts if t)
        if dialog_up and not autoteam_confirmed:
            # 2026-12-13 #773 实锤：空编队确认框是在点「作战开始」之后才弹的
            # （不是编队页入口）。旧代码只在「等编队页失败」分支处理，于是
            # 12-04~12-12 每天干等 20~30s 报 unknown、一次都没真正开打。
            # 这里补点「确认」并重给一次等待预算；只确认一次，防弹窗反复时死循环。
            _echo_confirm_autoteam(logger, hwnd, wait_items)
            autoteam_confirmed = True
            deadline = max(deadline, time.time() + max(WAIT_DEPLOY, 10.0))
            logger.info(
                "[白荆回廊·俱乐部] 回声猎区 boss：作战开始后弹自动编队，"
                "已点「确认」，继续等布阵/战斗"
            )
            if not _sleep(1.0, stop_check):
                return ('failed', 'boss：用户停止')
            continue
        if (
            autoteam_confirmed
            and not restart_clicked
            and page == "team"
            and not dialog_up
        ):
            # 确认自动编队后若退回编队页：补点一次「作战开始」（只补一次）
            _click(logger, hwnd, P_TEAM_START, "作战开始（自动编队后补点）")
            restart_clicked = True
            logger.info(
                "[白荆回廊·俱乐部] 回声猎区 boss：自动编队后回编队页，已补点「作战开始」"
            )
            if not _sleep(1.0, stop_check):
                return ('failed', 'boss：用户停止')
            continue
        if not _sleep(1.0, stop_check):
            return ('failed', 'boss：用户停止')
    if not entered:
        reason = f"boss：作战开始后未进布阵/战斗（{page}）"
        _record_step_failure(
            logger, hwnd, "俱乐部回声猎区:boss开打", reason, ocr_results=wait_items
        )
        return "failed", reason
    if page == "deploy":
        # 布阵稳定等待 + 「开始战斗」补点，与节点链同款（#283：点完当帧离开
        # 布阵页即算开打，战斗过程本身不检测）
        if not _wait_deploy_settled(logger, hwnd, stop_check):
            return "failed", "boss：用户停止"
        ok_started, last_page = False, "deploy"
        for _attempt in range(1, BATTLE_START_MAX_ATTEMPTS + 1):
            if _stopped(stop_check):
                return "failed", "boss：用户停止"
            if not _click(logger, hwnd, P_BATTLE_START, "开始战斗"):
                return "failed", "boss：「开始战斗」点击失败"
            if not _sleep(BATTLE_VERIFY_DELAY_SEC, stop_check):
                return ('failed', 'boss：用户停止')
            last_page, _items = _page_now(logger, hwnd)
            if last_page in ("battle", "result") or last_page not in ("team", "deploy"):
                ok_started = True
                break
        if not ok_started:
            return "failed", f"boss：布阵页未离开（{last_page}）"
    ok, reason, _items = _echo_boss_wait_settled(
        logger, hwnd, stop_check, time.time() + ECHO_BOSS_SETTLE_TIMEOUT
    )
    if not ok:
        _record_step_failure(logger, hwnd, "俱乐部回声猎区:boss战斗", reason)
        return "failed", f"boss：{reason}"
    logger.info('[白荆回廊·俱乐部] 回声猎区 boss：计分战完成（%s）', reason)
    return "fought", "boss：计分战完成"




def _echo_boss_claim_ladder(logger: logging.Logger, hwnd, stop_check=None) -> Tuple[int, str]:
    """领 boss 面板左侧「个人声量奖励」阶梯：OCR 档位金额 → 点右侧奖励图标。

    金额→图标实测偏移 (+118,+20)（「7000」(145,477) → 图标 (263,497)）；金额
    限最左金额列（ECHO_BOSS_LADDER_AMOUNT_REGION，x<0.10 窗宽），档位数值本身
    按当帧 OCR 读（11 月 9000~1000 / 12 月 60000~40000，2026-12-13 #773）。
    OCR 认不出档位（布局改版）→ **不盲点写死比例坐标**，直接返回未领取并落
    当帧证据（2026-12-02 口径）。已领档图标置灰，点击为无操作（幂等）。点击
    间隙处理「点击屏幕继续/新物品已存入」弹窗。返回 (点击档位数, detail)。
    """
    from .baijing_fitting import P_RESULT_CONTINUE  # 延迟导入，防环

    items = _scene_results(logger, hwnd)
    if not _echo_boss_panel_confirmed(items):
        return 0, "阶梯领取：不在 boss 面板"
    region = _abs_region(hwnd, ECHO_BOSS_LADDER_REGION)
    tiers = _echo_read_ladder_tiers(
        items, _abs_region(hwnd, ECHO_BOSS_LADDER_AMOUNT_REGION)
    )
    clicked = 0
    if tiers:
        for value, tx, ty in tiers:
            if _stopped(stop_check):
                break
            _pyautogui_click_guarded(
                tx + ECHO_BOSS_LADDER_CLICK_OFFSET[0], ty + ECHO_BOSS_LADDER_CLICK_OFFSET[1])
            clicked += 1
            logger.info(
                '[白荆回廊·俱乐部] 回声猎区 boss：点击声量阶梯档位 %s @ (%s,%s)', value, tx, ty
            )
            if not _sleep(1.5, stop_check):
                break
            for _ in range(3):  # 奖励弹窗收尾（新物品已存入 + 点击屏幕继续）
                items = _scene_results(logger, hwnd)
                cont = next(
                    (it for it in items
                     if "点击屏幕继续" in str(it.get("text") or "")), None)
                if cont:
                    _pyautogui_click_guarded(*cont["center"])
                    if not _sleep(1.2, stop_check):
                        break
                    continue
                texts = [_normalize_text(str(it.get("text") or "")) for it in items]
                if any("新物品已存入" in t for t in texts if t):
                    _click_ratio(logger, hwnd, P_RESULT_CONTINUE, "奖励浮层点空白")
                    if not _sleep(1.2, stop_check):
                        break
                    continue
                break
    else:
        # 档位金额读不出来时按写死比例逐档点 = 在没证据的坐标上连点四下（2026-12-02
        # 口径：识别不到就不点）。阶梯奖励是"没领到"而不是"领错"，宁可留证据少领。
        logger.warning(
            "[白荆回廊·俱乐部] 回声猎区 boss：阶梯档位金额未 OCR 命中，不按写死比例盲点"
        )
        _record_step_failure(
            logger, hwnd, "回声猎区boss声量阶梯",
            f"面板已确认但档位金额未识别，拒绝盲点｜档位区 {region}",
            ocr_results=items,
        )
        return 0, "声量阶梯：档位金额未识别，本轮未领取（不盲点写死坐标）"
    return clicked, f"声量阶梯点击 {clicked} 档"




def _echo_reward_page_state(has_title: bool, has_claim_all: bool, n_claimed: int) -> str:
    """奖励页判定（纯函数，可桩测）：返回 claim_all / claimed / unknown。

    双证据防地图本体同名入口字样误判（单标题必误判）；第二证据「一键领取」或
    ≥1 行「已领取」都行——#428 实锤领齐后「一键领取」按钮隐藏、只剩逐档
    「已领取」，此时是幂等成功不是失败。仅标题（地图本体）→ unknown。
    """
    if not has_title:
        return "unknown"
    if has_claim_all:
        return "claim_all"
    return "claimed" if n_claimed > 0 else "unknown"


def _echo_map_rewards_claim(logger: logging.Logger, hwnd, stop_check=None) -> Tuple[bool, str]:
    """领地图左下「猎区累计分贝奖励」：入口 OCR 定位 → 一键领取 → 关 X 回地图。

    入口禁比例盲点（活动改版入口可能消失）；奖励页判定走 _echo_reward_page_state
    （标题 +「一键领取」或「已领取」）。领齐后「一键领取」隐藏（#428 实锤）→
    直接幂等收尾关页返回成功，不再误报失败。返回 (是否完成, detail)。
    """
    hit = _ocr_best_match(logger, ECHO_MAP_REWARD_ENTRY, hwnd, min_conf=0.55)
    if not hit:
        return False, "地图未找到「猎区累计分贝奖励」入口（可能已改版）"
    _pyautogui_click_guarded(*hit["center"])
    logger.info('[白荆回廊·俱乐部] 回声猎区：点击分贝奖励入口 @ %s', hit['center'])
    if not _sleep(2.0, stop_check):
        return False, '用户已请求停止'
    items = _scene_results(logger, hwnd)
    texts = [_normalize_text(str(it.get("text") or "")) for it in items]
    has_title = any("猎区累计分贝奖励" in t for t in texts if t)
    has_claim_all = any("一键领取" in t for t in texts if t)
    n_claimed = sum(1 for t in texts if "已领取" in t)
    page = _echo_reward_page_state(has_title, has_claim_all, n_claimed)
    if page == "unknown":
        _record_step_failure(
            logger, hwnd, "俱乐部回声猎区:分贝奖励页", "点入口后未见奖励页（标题缺失，或仅标题无一键领取/已领取证据）")
        return False, "分贝奖励页未确认，不盲点"
    if page == "claimed":
        logger.info(
            '[白荆回廊·俱乐部] 回声猎区：分贝奖励已领齐（%s 行「已领取」、无「一键领取」）→ 幂等收尾', n_claimed
        )
    else:
        claim = _ocr_best_match(
            logger, ECHO_MAP_REWARD_CLAIM_ALL, hwnd,
            frac_region=(0.5, 0.75, 1.0, 1.0), min_conf=0.55,
        )
        if claim:
            _pyautogui_click_guarded(*claim["center"])
        else:
            _click_ratio(logger, hwnd, ECHO_MAP_REWARD_CLAIM_ALL_FALLBACK, "猎区分贝奖励一键领取(比例兜底)")
        logger.info("[白荆回廊·俱乐部] 回声猎区：已点「一键领取」")
        if not _sleep(2.0, stop_check):
            return False, '用户已请求停止'
        for _ in range(3):  # 领取弹窗收尾
            items = _scene_results(logger, hwnd)
            cont = next(
                (it for it in items if "点击屏幕继续" in str(it.get("text") or "")), None)
            if not cont:
                break
            _pyautogui_click_guarded(*cont["center"])
            if not _sleep(1.2, stop_check):
                return False, '用户已请求停止'
    _click_ratio(logger, hwnd, ECHO_MAP_REWARD_CLOSE_FALLBACK, "猎区分贝奖励页关闭")
    if not _sleep(1.5, stop_check):
        return False, '用户已请求停止'
    ok, _items, _exp = _echo_wait_map(logger, hwnd, stop_check, timeout=10.0)
    if not ok:
        return False, "关闭奖励页后未回猎区地图"
    return True, (
        "猎区累计分贝奖励已领齐（无可领）" if page == "claimed"
        else "猎区累计分贝奖励已一键领取"
    )




def _echo_boss_and_map_rewards(logger: logging.Logger, hwnd, stop_check=None) -> Dict:
    """boss 计分战（闸门跳过时先「快速降噪」扫荡）→ 个人声量阶梯领取 → 地图左下分贝奖励。

    节点链之后执行（口径：abcde → boss → boss 页左侧奖励 → 左下角奖励）。
    boss/领奖失败不连坐节点链结果，分支层挂 result["boss"] 单独呈现；闸门
    决定打不打（本期分数达标/已打过 → 只领奖励；已打过且面板有「快速降噪」
    → 每日扫荡一次，swept=true），重置期后自动重开战斗。
    """
    out: Dict = {"status": "skipped", "detail": "", "fought": False, "swept": False, "claims": ""}
    if _stopped(stop_check):
        out["detail"] = "用户停止"
        return out
    parts: List[str] = []
    fight_status, fight_detail = _echo_boss_fight(logger, hwnd, stop_check)
    out["fought"] = fight_status == "fought"
    out["swept"] = fight_status == "swept"
    parts.append(fight_detail)
    if fight_status == "failed":
        out["status"] = "failed"
        # 失败恢复：尝试一次「返回」回地图（boss 面板/总结页的退出路径），
        # 让后面的地图奖励领取还有机会执行
        if not _echo_map_confirmed(_scene_results(logger, hwnd)):
            _echo_click_back(logger, hwnd, None, "boss 失败后尝试返回")
            if not _sleep(2.0, stop_check):
                out['detail'] = '用户停止'
                return out
    # 阶梯领取：须在 boss 面板；不在（如战斗直接回图）则重开一次面板
    claimed, claim_detail = _echo_boss_claim_ladder(logger, hwnd, stop_check)
    if (
        claimed == 0
        and "不在 boss 面板" in claim_detail
        and fight_status != "failed"
        and _echo_boss_open_panel(logger, hwnd, stop_check)
    ):
        claimed, claim_detail = _echo_boss_claim_ladder(logger, hwnd, stop_check)
    parts.append(claim_detail)
    out["claims"] = claim_detail
    # 回地图领左下「猎区累计分贝奖励」。返回优先 OCR「返回」（12-27 UI 改版后旧比例
    # 兜底点空），点完轮询等地图双证据，一次不中再补点一次。
    map_ok = False
    back_ok = _echo_map_confirmed(_scene_results(logger, hwnd))
    for attempt in range(2):
        if back_ok:
            break
        _echo_click_back(
            logger, hwnd, None,
            "boss 面板返回猎区地图" if attempt == 0 else "boss 面板返回猎区地图(补点)",
        )
        back_ok, _m_items, _m_exp = _echo_wait_map(logger, hwnd, stop_check, timeout=8.0)
        if _stopped(stop_check):
            out['detail'] = '用户停止'
            return out
    if back_ok:
        map_ok, map_detail = _echo_map_rewards_claim(logger, hwnd, stop_check)
        parts.append(map_detail)
    else:
        parts.append("未能回到猎区地图，跳过左下奖励领取")
    if fight_status != "failed" and not map_ok:
        out["status"] = "failed"
    if out["status"] != "failed":
        out["status"] = "success" if (out["fought"] or out["swept"] or claimed or map_ok) else "skipped"
    out["detail"] = "；".join(p for p in parts if p)
    return out




def _echo_read_form(items: List[Dict], region=None, min_conf: float = 0.55) -> str:
    """从布阵页当帧 OCR 读出站位角色的形态：attack / defense / unknown。

    `region` 是屏幕绝对区域 (left, top, w, h)；给了就只认中心点落在区域内的条目。
    区域过滤不能省：顶栏 y≈51 也有「攻击/防御」两个属性标签（3258/1129），
    全窗匹配会稳定误读成 attack，进而对着顶栏坐标瞎点。
    两种形态同帧都在（切换动画/多角色不同形态）时取最左那条，宁可不切换也不切错。
    """
    ax = ay = 0
    aw = ah = None
    if region:
        ax, ay, aw, ah = region
    found: List[Tuple[str, float]] = []
    for it in items or []:
        t = _normalize_text(str(it.get("text") or ""))
        if t not in ("攻击", "防御"):
            continue
        if float(it.get("confidence") or 0) < min_conf:
            continue
        cx, cy = it.get("center") or (0, 0)
        if aw is not None and ah is not None and not (ax <= cx <= ax + aw and ay <= cy <= ay + ah):
            continue
        found.append((t, float(cx)))
    if not found:
        return "unknown"
    kinds = {t for t, _ in found}
    if kinds == {"攻击"}:
        return "attack"
    if kinds == {"防御"}:
        return "defense"
    return "attack" if min(found, key=lambda h: h[1])[0] == "攻击" else "defense"


def _echo_form_center(items: List[Dict], text: str, region=None, min_conf: float = 0.55) -> Optional[Tuple[int, int]]:
    """区域内指定形态文字（攻击/防御）的中心坐标；未命中返回 None（调用方禁盲点）。"""
    ax = ay = 0
    aw = ah = None
    if region:
        ax, ay, aw, ah = region
    best: Optional[Dict] = None
    for it in items or []:
        if str(it.get("text") or "").strip() != text:
            continue
        if float(it.get("confidence") or 0) < min_conf:
            continue
        cx, cy = it.get("center") or (0, 0)
        if aw is not None and ah is not None and not (ax <= cx <= ax + aw and ay <= cy <= ay + ah):
            continue
        if best is None or float(it.get("confidence") or 0) > float(best.get("confidence") or 0):
            best = it
    if best is None:
        return None
    cx, cy = best.get("center") or (0, 0)
    return int(cx), int(cy)


def _echo_switch_defense_form(logger: logging.Logger, hwnd, stop_check=None) -> str:
    """布阵页把角色从攻击形态切成防御形态；返回 switched / already / failed。

    口径（2026-12-05）：「这样一个角色是攻击形态，下次开打前点一下那个图标，
    就变成防御形态了」。只切**当前停在攻击形态**的角色——已是防御就不动（幂等），
    读不到形态（OCR 未命中/区域被遮挡）一律不点，返回 failed 交证据：在没证据的
    坐标上盲点会切错形态，比不切更坏。

    切换后重读文字确认翻转（等 ECHO_FORM_SWITCH_TIMEOUT），未翻转补点一次
    （点击被吞的历史坑：布阵页按钮首次点击常被加载动画吃掉）。
    """
    region = _abs_region(hwnd, ECHO_FORM_REGION)
    if not region:
        return "failed"
    form = _echo_read_form(_scene_results(logger, hwnd), region)
    if form == "defense":
        logger.info("[白荆回廊·俱乐部] 回声猎区：布阵页已是防御形态，无需切换")
        return "already"
    if form != "attack":
        logger.warning(
            "[白荆回廊·俱乐部] 回声猎区：布阵页未读到形态文字（攻击/防御均未命中），不盲点切换"
        )
        return "failed"
    # 判定区绝对宽度 ÷ 该区占窗口的比例 = 窗口像素宽；偏移量按 1920 参考等比缩放
    win_w = region[2] / max(1e-6, ECHO_FORM_REGION[2] - ECHO_FORM_REGION[0])
    icon_dy = int(ECHO_FORM_ICON_OFFSET_Y * (win_w / float(TEMPLATE_REFERENCE_WIDTH)))
    for attempt in range(1, ECHO_FORM_SWITCH_MAX_ATTEMPTS + 1):
        if _stopped(stop_check):
            return "failed"
        center = _echo_form_center(_scene_results(logger, hwnd), ECHO_FORM_ATTACK[0], region)
        if center is None:
            break
        cx, cy = center
        _pyautogui_click_guarded(cx, cy - icon_dy)
        logger.info(
            '[白荆回廊·俱乐部] 回声猎区：点击形态图标切换防御（%s/%s）@ (%s,%s)', attempt, ECHO_FORM_SWITCH_MAX_ATTEMPTS, cx, cy - icon_dy
        )
        deadline = time.time() + ECHO_FORM_SWITCH_TIMEOUT
        while time.time() < deadline:
            if _stopped(stop_check):
                return "failed"
            if not _sleep(1.0, stop_check):
                return 'failed'
            if _echo_read_form(_scene_results(logger, hwnd), region) == "defense":
                logger.info("[白荆回廊·俱乐部] 回声猎区：形态已切换为防御")
                return "switched"
        logger.warning("[白荆回廊·俱乐部] 回声猎区：点形态图标后仍是攻击形态")
    return "failed"


def _echo_deploy_and_start(
    logger: logging.Logger, hwnd, stop_check, switch_form: bool = True
) -> Tuple[bool, str, str, List[Dict]]:
    """布阵页稳定等待 + 补点「开始战斗」直到离开布阵/编队页（echo 口径）。

    echo 战斗页对 OCR 是盲页（2026-11-13 #283 取证帧只有「01/02/uid/关卡号」
    4 个文本），判定口径是「页面不再 team/deploy 即算已开打」；稳定等待沿用
    拟合的 _wait_deploy_settled（11-09 布阵按钮未稳点击被吞的教训）。
    首次开打与转阶段重开共用本函数，别两处各点各的。

    `switch_form`：只在**首次开打**切防御形态（2026-12-05 口径——
    转阶段重开是同一场战斗的第 2 阶段，阵型/形态第 1 阶段已定，不需要再切）。
    转阶段调用方传 False。
    返回 (是否已开打, 失败原因, 末次页面, 末帧 OCR)。
    """
    from .baijing_fitting import (
        _click,
        _page_now,
        _wait_deploy_settled,
        BATTLE_START_MAX_ATTEMPTS,
        BATTLE_VERIFY_DELAY_SEC,
        P_BATTLE_START,
    )

    if not _wait_deploy_settled(logger, hwnd, stop_check):
        return False, "用户停止", "deploy", []
    # 开打前切防御形态（2026-12-05 口径）：放在稳定等待之后——布阵页加载完
    # 才认得出形态文字；切换失败不拦开打（形态只是战力加成，宁可按原形态打一场
    # 也不能因为切不成而整链中止），只留告警便于回看。
    if switch_form:
        form = _echo_switch_defense_form(logger, hwnd, stop_check)
        if form == "failed":
            logger.warning(
                "[白荆回廊·俱乐部] 回声猎区：形态切换未完成（未读到形态文字或点击未生效），按当前形态开打"
            )
    last_page, last_items = "deploy", []
    for attempt in range(1, BATTLE_START_MAX_ATTEMPTS + 1):
        if _stopped(stop_check):
            return False, "用户停止", last_page, last_items
        if not _click(logger, hwnd, P_BATTLE_START, "开始战斗"):
            return False, "「开始战斗」点击失败", last_page, last_items
        if not _sleep(BATTLE_VERIFY_DELAY_SEC, stop_check):
            return (False, '用户停止', last_page, last_items)
        last_page, last_items = _page_now(logger, hwnd)
        if last_page in ("battle", "result") or last_page not in ("team", "deploy"):
            logger.info(
                '[白荆回廊·俱乐部] 回声猎区：开始战斗第 %s 次点击后布阵页已离开（页面=%s），按已进战斗处理', attempt, last_page
            )
            return True, "", last_page, last_items
        logger.warning(
            '[白荆回廊·俱乐部] 回声猎区：开始战斗第 %s/%s 次点击后仍停在「%s」%s',
            attempt,
            BATTLE_START_MAX_ATTEMPTS,
            last_page,
            '，准备补点' if attempt < BATTLE_START_MAX_ATTEMPTS else '',
        )
    return False, (
        f"布阵页未离开（{last_page}，开始战斗已点 {BATTLE_START_MAX_ATTEMPTS} 次）"
    ), last_page, last_items




def _echo_zone_fight_node(
    logger: logging.Logger, hwnd, letter: str, claim_xy, stop_check=None
) -> Tuple[bool, str]:
    """从点「开始收录」起打完一个节点：编队页 → 开战 → 挂机 → 回猎区地图。

    编队段复用拟合回归（2026-11-13 拍板「编队选择页面可以复用拟合回归」）：
    同款编队页判定、「作战开始」、布阵稳定等待+补点。回声猎区可能没有布阵页
    （未实机探明），所以「作战开始」后同时等 deploy/battle 谁先出现。
    返回 (是否完成, 失败原因)。
    """
    from .baijing_fitting import (
        _click,
        _page_now,
        _wait_page,
        P_TEAM_START,
        WAIT_DEPLOY,
        WAIT_TEAM,
    )

    _pyautogui_click_guarded(*claim_xy)
    logger.info('[白荆回廊·俱乐部] 回声猎区节点 %s：已点「开始收录」，等编队页', letter)
    ok, page, _items = _wait_page(logger, hwnd, "team", WAIT_TEAM, stop_check)
    if not ok:
        return False, f"节点 {letter} 未进入编队页（{page}）"
    if not _click(logger, hwnd, P_TEAM_START, "作战开始"):
        return False, f"节点 {letter} 「作战开始」点击失败"
    deadline = time.time() + max(WAIT_DEPLOY, 10.0)
    page = "unknown"
    entered = False
    while time.time() < deadline:
        if _stopped(stop_check):
            return False, "用户停止"
        page, _items = _page_now(logger, hwnd)
        if page in ("deploy", "battle"):
            entered = True
            break
        if not _sleep(1.0, stop_check):
            return (False, '用户停止')
    if not entered:
        return False, f"节点 {letter} 点「作战开始」后未进布阵/战斗（{page}）"
    if page == "deploy":
        # 回声猎区战斗页对 OCR 是盲页，「开始战斗」点完不能靠页面分类判进
        # 战斗——改判「布阵页已离开」：当帧不再是 team/deploy 即算开打（战斗
        # 自动挂机，收敛交给 _echo_wait_battle_settled 等回地图）。开打序列
        # 与转阶段重开共用 _echo_deploy_and_start。
        ok_started, why_start, _last_page, _items2 = _echo_deploy_and_start(
            logger, hwnd, stop_check
        )
        if not ok_started:
            return False, f"节点 {letter} {why_start}"
    ok, reason, _items = _echo_wait_battle_settled(
        logger, hwnd, stop_check, time.time() + ECHO_BATTLE_TIMEOUT
    )
    if not ok:
        return False, f"节点 {letter} {reason}"
    if reason == "map_defeated":
        # 战败回图（11-14 实机：失败页点空白 → 回猎区地图，节点未清）：绝不写
        # 已清标记——写了下次自动化直接跳过=永久漏奖励；顺序链在战败节点止步，
        # 报败交人工调整编队/刻印（E 节点实锤：编队缺【轻卫/铁御】时只部署
        # 1 人，战斗内 toast 提示出战后备同调者，几十秒即败）。
        logger.warning('[白荆回廊·俱乐部] 回声猎区节点 %s 战败，未收录', letter)
        return False, f"节点 {letter} 战败（任务失败），未收录——需调整编队/刻印后重试"
    logger.info('[白荆回廊·俱乐部] 回声猎区节点 %s 战斗完成，已回猎区地图', letter)
    return True, ""




def _echo_zone_run_content(logger: logging.Logger, hwnd, stop_check=None) -> Dict:
    """回声猎区内容主体：确认地图 → 已清标记跳过 → A→E 逐节点打 → 回地图。

    顺序链口径（2026-11-13「先打abcde按顺序打」）：节点解锁是链式的
    （11-13 截图：A 可打、B~E 带锁），某节点点开面板没有「开始收录」= 锁定/
    不可打，后面节点必然也没解锁，整链到此为止——这是正常收尾不是失败。
    每打完一个节点把字母写进已清标记（过期日取地图「重置时间剩余N天」）。
    中央 boss「不协和音·鱼叉将军」不在打点范围，本轮不动。

    返回 {"status": success/skipped/failed, "detail", "fought", "skipped"}。
    """
    out: Dict = {"status": "failed", "detail": "", "fought": [], "skipped": []}
    ok, items, expiry = _echo_wait_map(logger, hwnd, stop_check)
    if not ok:
        out["detail"] = "进页后未见猎区地图（标题+独有词双证据不满足）"
        _record_step_failure(logger, hwnd, "俱乐部回声猎区:地图确认", out["detail"])
        return out
    marks = _echo_load_marks(logger)
    cleared = list(marks.get("cleared") or [])
    out["skipped"] = [c for c in ECHO_NODE_LETTERS if c in cleared]
    if out["skipped"]:
        logger.info(
            '[白荆回廊·俱乐部] 回声猎区：已清标记跳过 %s（period_end=%s）', out['skipped'], marks.get('period_end')
        )
    fought: List[str] = []
    chain_end = ""       # 非失败的顺序链终止原因
    failed = False
    for letter in ECHO_NODE_LETTERS:
        if _stopped(stop_check):
            chain_end = "用户停止"
            break
        if letter in cleared:
            continue
        items = _scene_results(logger, hwnd)
        if not _echo_map_confirmed(items):
            # 上一场打完可能停在过渡页/结算收尾，宽限一次重识别
            if not _sleep(2.0, stop_check):
                chain_end = '用户停止'
                break
            items = _scene_results(logger, hwnd)
            if not _echo_map_confirmed(items):
                failed = True
                out["detail"] = f"打节点 {letter} 前未回到猎区地图，节点链中止"
                _record_step_failure(
                    logger, hwnd, f"俱乐部回声猎区:节点{letter}前地图确认", out["detail"]
                )
                break
        labels = _echo_node_labels(hwnd, items)
        label = _echo_pick_label(labels, letter)
        if label is None:
            failed = True
            out["detail"] = f"节点 {letter} 标签未定位（地图布局可能变化，需补证据）"
            _record_step_failure(
                logger, hwnd, f"俱乐部回声猎区:节点{letter}定位", out["detail"]
            )
            break
        if _echo_node_cleared(logger, hwnd, label):
            # 地图 ✅ = 已收录（用户手动清的 marks 不知道，#427 实锤重打既无收益
            # 还可能战败误报）：跳过 + 补记已清标记，后续周期直接走 marks 跳过
            logger.info(
                '[白荆回廊·俱乐部] 回声猎区：节点 %s 地图已带 ✅（已收录）→ 跳过，补记已清标记', letter
            )
            cleared = sorted(set(cleared) | {letter})
            _echo_save_marks(logger, expiry, cleared)
            out["skipped"] = sorted(set(out["skipped"]) | {letter})
            continue
        _pyautogui_click_guarded(*label["center"])
        logger.info('[白荆回廊·俱乐部] 回声猎区：点击节点 %s 标签 @ %s', letter, label['center'])
        claim = _echo_panel_claim(logger, hwnd, stop_check)
        if claim is None:
            chain_end = f"节点 {letter} 无「开始收录」（锁定或不可打），顺序链到此为止"
            logger.info('[白荆回廊·俱乐部] 回声猎区：%s', chain_end)
            break
        ok, reason = _echo_zone_fight_node(
            logger, hwnd, letter, claim["center"], stop_check=stop_check
        )
        if not ok:
            failed = True
            out["detail"] = reason
            _record_step_failure(
                logger, hwnd, f"俱乐部回声猎区:节点{letter}战斗", reason
            )
            break
        fought.append(letter)
        cleared = sorted(set(cleared) | {letter})
        _echo_save_marks(logger, expiry, cleared)
    out["fought"] = fought
    if failed:
        out["status"] = "failed"          # detail 已在 break 处写好失败原因
    elif chain_end:
        out["status"] = "success" if fought else "skipped"
        out["detail"] = chain_end
    elif fought:
        out["status"] = "success"
        out["detail"] = f"节点链走完：本场打 {fought}，标记跳过 {out['skipped']}"
    else:
        out["status"] = "skipped"
        out["detail"] = "无可打节点（全部已清或未解锁）"
    return out




def _run_club_activity_echo_zone(logger: logging.Logger, hwnd, stop_check=None) -> Dict:
    """俱乐部活动「回声猎区」分支（2026-11-11 入口，2026-11-13 内容落地）。

    在俱乐部页上检测右侧「俱乐部活动」卡片的「回声猎区」标题：命中 → 点击进
    猎区地图 → 按 A→E 顺序清节点（`_echo_zone_run_content`，编队链路复用拟合
    回归）→ 中央 boss 计分战 + 个人声量阶梯 + 地图左下分贝奖励
    （`_echo_boss_and_map_rewards`，2026-11-14 固化，口径 abcde → boss →
    boss 页左侧奖励 → 左下角奖励）→ 退出回主界面；未命中（活动结束/换期）→
    不点击直接跳过。节点链结果挂 result["echo"]、boss/领奖挂 result["boss"]，
    失败不连坐每日任务主状态（10-22 起口径）。
    """
    result: Dict = {
        "status": "skipped", "detail": "", "entered": False,
        "returned_main": None, "echo": None, "boss": None,
    }
    if _stopped(stop_check):
        result["detail"] = "用户停止"
        return result
    hit = _ocr_best_match(
        logger, CLUB_ACTIVITY_ECHO_TEXTS, hwnd,
        frac_region=CLUB_ACTIVITY_DETECT_REGION, min_conf=0.55,
    )
    if not hit:
        result["detail"] = "俱乐部活动未见「回声猎区」入口（活动未开或已结束）"
        logger.info('[白荆回廊·俱乐部] %s', result['detail'])
        return result
    _pyautogui_click_guarded(*hit["center"])
    logger.info('[白荆回廊·俱乐部] 点击「回声猎区」活动入口 @ %s', hit['center'])
    result["entered"] = True
    if not _sleep(2.5, stop_check):  # 俱乐部页 → 猎区地图过场（地图确认有自己的轮询等待）
        result['detail'] = '用户停止'
        return result
    _capture_daily_list_snapshot(logger, hwnd, prefix=CLUB_ACTIVITY_SNAPSHOT_PREFIX)
    content = _echo_zone_run_content(logger, hwnd, stop_check=stop_check)
    result["echo"] = content
    result["status"] = content["status"]
    result["detail"] = f"回声猎区：{content['detail']}"
    if content["status"] == "failed":
        result["detail"] += "（分支失败不影响每日任务主状态）"
        logger.warning('[白荆回廊·俱乐部] %s', result['detail'])
        # 节点战败会停在战斗布阵页（2026-11-30 #560）；先按场景登记退场再走
        # boss/领奖，否则从布阵页找不到 boss 面板，后面的奖励全跳过。
        try:
            from .baijing_scene import _match_scene_rule, recover_scene

            frame = _scene_results(logger, hwnd)
            rule, _hit = _match_scene_rule(logger, hwnd, frame)
            if rule is not None and rule["name"] == "战斗布阵页":
                for _ in range(2):
                    state, acted = recover_scene(
                        logger, hwnd, stop_check=stop_check,
                        context="回声猎区节点失败退场",
                    )
                    if not acted or state == "main":
                        break
                    if not _sleep(1.0, stop_check):
                        result['detail'] = '用户停止'
                        return result
                logger.info("[白荆回廊·俱乐部] 回声猎区战败停在布阵页，已按场景登记尝试退场")
        except Exception as exc:  # noqa: BLE001 - 退场尽力而为，失败不影响收尾链
            logger.warning('[白荆回廊·俱乐部] 回声猎区战败退场异常: %s', exc)
    else:
        logger.info('[白荆回廊·俱乐部] %s', result['detail'])
    # boss + 奖励领取：闸门内只领奖励（本期分数达标/已打过），重置期自动重开
    # 战斗；失败只追加 detail 不改节点链状态（不连坐口径）。
    boss = _echo_boss_and_map_rewards(logger, hwnd, stop_check=stop_check)
    result["boss"] = boss
    result["detail"] += f"；boss：{boss['status']}（{boss['detail']}）"
    if boss["status"] == "failed":
        logger.warning('[白荆回廊·俱乐部] 回声猎区 boss：%s（不影响节点链结果）', boss['detail'])
    if content["status"] == "failed":
        result["detail"] += "（分支失败不影响每日任务主状态）"
        logger.warning('[白荆回廊·俱乐部] %s', result['detail'])
    else:
        logger.info('[白荆回廊·俱乐部] %s', result['detail'])
    # 退出：猎区地图与俱乐部页共用左上「返回」，_leave_club_page 页无关
    # （主界面检测 + 返回/ESC 循环），可直接复用；失败时后续步骤各自
    # _ensure_main_ui 自保兜底（10-22 起的口径）。
    back_ok = _leave_club_page(logger, hwnd, stop_check=stop_check)
    result["returned_main"] = back_ok
    if not back_ok:
        result["status"] = "failed"
        result["detail"] = "回声猎区分支结束但未能退回主界面（需人工恢复）"
        logger.warning('[白荆回廊·俱乐部] %s', result['detail'])
    return result




def claim_club_daily_reward(logger: logging.Logger, hwnd, stop_check=None) -> Dict:
    """领俱乐部每日任务奖励（每日刷新，2026-10-18 截图实测）。

    返回 {"status", "detail"}：status = success / already / failed / skipped。
    """
    result = {"status": "skipped", "detail": ""}
    if _stopped(stop_check):
        result["detail"] = "用户停止"
        return result
    hwnd = _ensure_window(logger, hwnd)
    if not hwnd:
        result.update(status="failed", detail="未找到游戏窗口")
        return result
    # 2026-10-22 修复：同零售礼包，自己确保回到主界面，不再被 back_ok 连坐跳过
    if not _ensure_main_ui(logger, hwnd, stop_check=stop_check):
        result.update(status="skipped", detail="多次尝试仍未回到主界面，跳过俱乐部")
        logger.info('[白荆回廊·俱乐部] %s', result['detail'])
        return result
    if not _enter_club_page(logger, hwnd, stop_check=stop_check):
        result.update(status="failed", detail="未进入俱乐部页面")
        _leave_club_page(logger, hwnd, stop_check=stop_check)
        return result
    _capture_daily_list_snapshot(logger, hwnd, prefix=CLUB_SNAPSHOT_PREFIX)
    state = _claim_club_daily_task(logger, hwnd, stop_check=stop_check)
    if state == "purchased":
        result.update(status="success", detail="已领取俱乐部每日任务奖励")
    elif state == "already":
        result.update(status="already", detail="俱乐部每日任务今日已完成")
    elif state == "no_claim":
        result.update(
            status="skipped",
            detail="卡片无「领取」/「今日任务已完成」，今日可能无奖励可领（任务未完成或已领取）",
        )
    else:
        result.update(status="failed", detail="点击「领取」后卡片未变为「今日任务已完成」")
    # 俱乐部活动分支（回声猎区，2026-11-11）：仍在俱乐部页时顺手检测活动入口。
    # 只挂 result["activity"]，不改动每日任务主状态——活动分支失败不连坐领奖。
    if not _stopped(stop_check):
        result["activity"] = _run_club_activity_echo_zone(logger, hwnd, stop_check=stop_check)
    back_ok = _leave_club_page(logger, hwnd, stop_check=stop_check)
    result["returned_main"] = back_ok
    logger.info('[白荆回廊·俱乐部] 结果 %s：%s，回主界面=%s', result['status'], result['detail'], back_ok)
    return result


