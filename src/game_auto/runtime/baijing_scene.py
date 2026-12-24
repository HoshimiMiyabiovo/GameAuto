# -*- coding: utf-8 -*-
"""白荆回廊·场景识别与恢复（2026-11-14 自 baijing_daily.py 拆出）。

职责：把"卡在任意界面"恢复回主界面/任务面板——SCENE_RULES 场景登记表
（特征词 → 专属退出流程 _scene_exit_*）+ recover_scene 主入口 +
_ensure_main_ui（检测→消遮挡→关闭→ESC 循环）。

数据流：上层（tasklist/handlers/echo/daily）通过 recover_scene / _ensure_main_ui
调用；本模块依赖 baijing_common（OCR/点击原语）与 baijing_flow
（detect_baijing_main_ui/_focus_game_window），**禁止**依赖 tasklist/handlers/
echo/daily（会成环——"回任务面板"的 _return_to_task_panel 归 tasklist 就是为此）。

不变量与坑：
- 新场景必须先实机取证再登记（_record_unknown_scene 落 flow_failures）；
  未登记场景 recover 只能报"未匹配"交上层自保，禁盲点。
- 场景特征词与任务 handler 共享的常量（TEA_SUMMARY_MARKERS 等）**以本模块为
  唯一定义点**，handler 从这里 import。
"""
import logging
import re
import time
from typing import Dict, List, Optional, Tuple

import pyautogui

from ..settings.paths import TEMPLATES_DIR
from .baijing_common import (
    MAX_CLOSE_ATTEMPTS,
    SCENE_OCR_MIN_CONF,
    TASK_LIST_CORE_MARKERS,
    _abs_region,
    _click_ratio,
    _dismiss_overlay,
    _ensure_window,
    _normalize_text,
    _ocr_best_match,
    _pick_result,
    _record_step_failure,
    _scene_results,
    _stopped,
    _template_center,
)
from .foreground_flow_runner import _pyautogui_click_guarded
from .baijing_flow import _focus_game_window, detect_baijing_main_ui


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

TEA_SUMMARY_MARKERS = ("茶憩结束", "点击退出")           # 结束摘要

TEA_SUMMARY_CLICK = (0.50, 0.60)         # 摘要区域（点击退出）

# ── 烙痕详情页识别三件套（scene 登记表与 memory handler 共用，唯一定义点在此，
#    handler 从这里 import；2026-11-14 拆分时上收到 scene 避免 handlers↔scene 成环） ──
# 详情页「强化烙痕」按钮模板（底部右侧；注意是"烙痕"不是"熔垣"，
# 2026-10-18 实测更正：低分辨率下图样字容易看错。OCR 对这几个字识别也差，用模板）
MEMORY_ENHANCE_BUTTON_TPL = str(TEMPLATES_DIR / "白荆回廊-强化烙痕按钮.png")

# 详情页「强化烙痕」按钮的 OCR 兜底区域（右下角）。模板失配时用文字确认，
# OCR 常把「烙痕」认成「熔垣」，两个词都收。
MEMORY_ENHANCE_BTN_REGION = (0.55, 0.75, 1.00, 1.00)

MEMORY_ENHANCE_TEXTS = ("强化烙痕", "强化熔垣")



# ── 休息室 / 关注特写：ESC 无效的场景态（2026-10-26 实锤修复） ──────────
# 12:50 那轮茶憩掉进休息室后，代码点了左下角色头像 → 进入「关注」特写（画面只剩
# 莫红袖 + 右上「退出关注」），场景/摘要都等不到；随后 _return_to_task_panel 连按
# 5 次 ESC 也出不来（这两个界面都不吃 ESC），任务列表反复重开失败，整轮日常只剩
# 2/16、活跃度 20/100，俱乐部/零售/叶脉联结全部被拖死。
# 12:53 实拍截图给出正确操作：茶憩入口是右下「午后茶憩」立牌卡，离开要点左上
# 「返回」再在确认框点「确认」。坐标按该截图（960x540）实测换算。
REST_ROOM_MARKERS = ("拜访他人", "布置模式")     # 休息室独有；「午后茶憩」任务行里也有，不能当特征


REST_ROOM_BACK = (0.101, 0.048)                  # 左上「返回」文字中心 (97,26)


REST_ROOM_BACK_REGION = (0.0, 0.0, 0.20, 0.15)   # 「返回」搜索区（左上角，避开其它文字）


REST_ROOM_LEAVE_CONFIRM = (0.623, 0.634)         # 「将离开休息室」确认框「确认」（与茶憩确认框同布局）


FOCUS_MODE_MARKERS = ("退出关注",)               # 角色特写镜头，右上「退出关注」


FOCUS_MODE_REGION = (0.70, 0.0, 1.0, 0.25)       # 「退出关注」在右上角



# ── 场景登记表补充（2026-10-27，失败取证驱动）─────────────────────────
# 烙痕详情页：记忆烙痕经验任务的强化画面。10-27 10:18 取证实锤：+1/确认都点中
# 了（画面出现"等级提升"），但页面不在登记表里 → 恢复认不出 → 连环拖死茶憩/
# 叶脉联结。特征取详情页独占的页签文字。
# 2026-10-29 20:03 取证帧（强化烙痕·技能同调页签）没有「特质提升/烙痕等级」，
# 只有页签「基础属性｜漫巡属性｜漫巡技能｜烙痕唤醒｜技能同调」→ 补两个独占页签。
# 「基础属性」「技能同调」比较通用，不用；「漫巡属性」「烙痕唤醒」只在详情页出现。
MEMORY_DETAIL_MARKERS = ("特质提升", "烙痕等级", "漫巡属性", "烙痕唤醒")


# 叶脉联结计划升级的整屏动画：2026-10-29 20:12 取证帧只有「16｜计划等级提升」，
# 点击屏幕任意位置继续，不处理会一直挡着下面的页面。
LEVEL_UP_MARKERS = ("计划等级提升",)


# 烙痕列表页：2026-10-30 10:25 取证（记忆烙痕任务从详情返回后卡在这里）。
# 独占特征取顶部工具栏；左上「返回」回任务面板。
MEMORY_LIST_MARKERS = ("前往技能列表", "只看红点", "排序与筛选")


# 定巡之礼活动弹窗：2026-10-30 10:35 取证（流程漂进活动页认不出）。
# 没有「返回」，右上角有红色 X；坐标按 1919x1079 截图换算。
# 2026-11-06 09:15 再取证（flow_failures #197，恢复途中加载完弹出的同款弹窗）：
# 第 2 天「可领取」@(630,762) conf 0.75，直接 X 等于丢奖——2026-11-07 拍板
# 「遇到就给他领了呗」：先领再关。
EVENT_DIALOG_MARKERS = ("定巡之礼",)


EVENT_DIALOG_CLOSE = (0.913, 0.239)


EVENT_DIALOG_CLAIM_MARKERS = ("可领取",)   # 只在规则命中定巡之礼后查找，不会误伤其它页面


# 活动公告横幅（2026-11-04 #163 取证：生死轮回×叶脉联结计划，加载完弹出；
# 2026-11-07 拍板「他只是个活动公告，点一下就好了」）。特征只取公告独有
# 的关闭提示/勾选文案——「叶脉联结计划」绝不能当特征：叶脉联结页面上就有这
# 五个字（10-20 曾实锤误命中），拿它当特征会在领叶脉奖励时误点空白。
# 公告是模态的「点击空白区域关闭」：点左边缘空白（11-04 帧 x<340/1920 无
# 任何 UI），不碰横幅本体（正文/「前往获取」点下去会进活动页）。
EVENT_ANNOUNCE_MARKERS = ("点击空白区域关闭", "本期不再显示")


EVENT_ANNOUNCE_BLANK = (0.10, 0.50)   # 11-04 帧实测：横幅左界 ≈ x0.18，左边缘是空白


# 加载过场（10-31/11-01/11-03/11-04/11-06 五次「未匹配任何已知场景」失败全是它，
# #120/#129/#153/#163/#197）：提示文字每日轮换（刻印属性/漫巡中/真实伤害…）、
# 进度 99%/%86 不稳，都不能当特征。只等待不点击——加载中点哪都无效。
# 2026-11-10 10:00:32 实锤：只用拉丁 logo「ASHECHOES」当特征当天 **0 次命中**。
# 生产 onnxocr v6 把中央 logo 认成「白荆廊」(0.85)/「白荆回廊」(0.71)/「白荆回廓」，
# 拉丁小字整帧被读成「24919904」，同帧只有 47%→98% 和轮换提示。故把中文 logo
# 的三种实测 OCR 变体全部登记，拉丁词保留给能认出来的帧。**别用泛化短词「白荆」**：
# 固定页面上若常驻这俩字，加载规则会一直命中，_scene_exit_loading 白等满 60s；
# panel/main 在 _match_scene_rule 之前先短路，但仍只挑加载页独占的中央大字。
LOADING_SCREEN_MARKERS = ("ASHECHOES", "ASH ECHOES", "白荆廊", "白荆回廊", "白荆回廓")

# 2026-12-06 16:32:22 #673 实锤：穷举 logo 错字这条路必须封死。
# 当帧 OCR 读成「铂荆廊」(0.78)——首字被认成「铂」，规则词「白荆廊」不是它的
# 子串（`_pick_result` 只做正向包含：规则词 ⊆ OCR 行），于是五条登记词全落空，
# 连续两轮 unknown 落假失败（随后 4s 画面自己漂成定巡之礼就自愈了，白等 8s）。
# 历史日志统计：白荆廊 544 次 / 铂荆廊 50 次 / 自荆廊 33 次——错的是**首字**，
# 「荆廊」两个字稳定可读。所以 logo 判定改成形态匹配（`_loading_logo_hit`）：
# 极短行 + 以「荆廊/荆廓」结尾 + 落在中央 logo 带，错哪个字都无所谓。
# **仍然不许把泛化短词「白荆」塞进 markers**：固定页面常驻这俩字会让加载规则
# 一直命中、白等 60s（见上方 11-10 注释）。中央带 + 极短行 + 进度百分比三道闸
# 一起兜住误判面。
LOADING_LOGO_CENTER_REGION = (0.30, 0.28, 0.70, 0.62)   # 中央 logo 实测 (967,478)@1920x1080

LOADING_LOGO_TAIL_RE = re.compile(r"荆[廊廓]$")

LOADING_LOGO_MAX_LEN = 6          # 「白荆回廊」4 字；留余量接噪字（实测「三编队队长三」式前缀）


LOADING_WAIT_TIMEOUT_SEC = 60.0


# 茶憩 3D 房间：任务流程用「茶憩纪念函」当进场特征，但 10-27 10:22 的当帧
# OCR 只认出房间常驻陈设（飞镖/棒球），纪念函没进识别结果——登记表用并集兜底，
# 任意命中即判茶憩房间（话题名"古典余温"每日轮换，不能当特征）。
TEA_ROOM_REGISTRY_MARKERS = ("茶憩纪念函", "飞镖", "棒球")


# 有猫零售页：10-26 20:10 取证，流程漂进零售页后认不出（当帧：返回｜有猫推荐｜
# 精选礼包｜有猫精选｜每日外勤赠礼）。左侧栏目文字是该页独占，主界面没有。
CAT_RETAIL_MARKERS = ("有猫精选", "精选礼包", "有猫推荐")


# ── 邮件/公告面板（2026-11-22 补登记：#447 11-20 10:05:54 / #456 11-21 19:41:36）──
# 两帧同构：角色试玩 finally 里的盲点 P_BACK=(0.101,0.047)，在主界面上那个
# 坐标正好是「邮件」图标 (0.095，相差 11px)——面板被自动化自己点开，主界面
# 模板不再命中、恢复认不出，只能等 _ensure_main_ui 的关闭模板兜底（白烧
# 6~8s，还落一条假失败）。11-22 12:50 第三次复现，三处一起修。
# 特征取面板独占文字（#456 当帧 19 个区域实测：已签收×3 / 包裹内容物 /
# 清理已读 / 全部签收）；要 ≥2 个独有词才判（页面判定铁律：单词不判页，
# 「已签收」单词也可能出现在别的领取记录里）。
MAIL_PANEL_MARKERS = ("已签收", "清理已读", "全部签收", "包裹内容物")


MAIL_PANEL_CLOSE = (0.938, 0.19)   # 面板右上 X（1800,204）@1919x1079 实测




# ── 战斗结算「任务完成」页（2026-11-27 #522 补登记）────────────────────
# 显影行动/自由贸易/光刻协议等「快速战斗」打完落在合并结算页（第1次/第2次
# 两次战利品清单）。_handle_stage_battle_task 识别到结算页后只点了屏幕中心
# （那只能翻标签），恢复认不出 → 白落一条假失败。实测步骤：点中心无效；
# ESC 一次即离开结算页露出关卡页（22:49:27），随后由上层点关卡页左上
# 「返回」回任务列表（22:49:42）。**结算页左上没有「返回」按钮**，退出走 ESC。
# 「任务完成」「执行官等级」别处也可能同现，判页除 ≥2 独有词外必须带
# 战利品/连战次数的硬证据（见 _battle_result_hit）。
BATTLE_RESULT_MARKERS = ("任务完成", "获得战利品", "执行官等级", "第1次", "第2次")


# ── 外勤作战中心（2026-11-27 #524 补登记）──────────────────────────────
# 联合训练场侦察完点左上「返回」，防区页关掉后画面落在「外勤作战中心」
# （物资筹备/漫巡回忆/分进合击战/联合训练场…作战地图），恢复认不出 → 假失败。
# 实测 ESC 一次即回主界面（22:53:37）。特征避开任务列表同名行
# （联合训练场/物资筹备/拟合回归）：标题「外勤作战中心」必须命中，
# 再搭一个防区独有词才判页（铁律：单词不判页）。
OUTER_COMBAT_MARKERS = ("外勤作战中心", "天隙勘测", "拟合回归", "分进合击战", "战斗教学")




def _on_memory_detail_page(logger: logging.Logger, hwnd) -> bool:
    """是否处于烙痕详情页：右下「强化烙痕」模板优先，OCR 文字兜底。"""
    if (
        _template_center(logger, hwnd, MEMORY_ENHANCE_BUTTON_TPL, threshold=0.85)
        is not None
    ):
        return True
    hit = _ocr_best_match(
        logger,
        MEMORY_ENHANCE_TEXTS,
        hwnd,
        frac_region=MEMORY_ENHANCE_BTN_REGION,
        min_conf=0.55,
    )
    if hit:
        logger.info(
            '[白荆回廊·日常] 烙痕详情页 OCR 命中 %r @ %s', hit['text'], hit['center']
        )
        return True
    return False




def _in_rest_room(logger: logging.Logger, hwnd) -> bool:
    """是否停在休息室（茶憩所在场景）。

    特征只用「拜访他人 / 布置模式」——这两个词是休息室独有；「午后茶憩」在
    日常任务行里也出现，拿它判定会把任务列表误认成休息室。
    界面恢复统一走下方 `recover_scene`（场景登记表），这里只给茶憩流程做即时判定。
    """
    return _ocr_best_match(logger, REST_ROOM_MARKERS, hwnd, min_conf=0.55) is not None




# ── 场景退出登记表（2026-10-26）──────────────────────────────────────
# 为什么要登记表：以前"认不出页面"只能盲按 ESC / 点关闭，遇到 ESC 无效的界面
# （休息室、关注特写）就是今天 12:50 那出——连按 5 次 ESC 空转，整轮日常只剩 2/16。
# 现在每轮只取一次 OCR 结果，按登记表匹配：认出是哪个界面就跑它的专属退出；
# 一个都匹配不上（或反复退不出去）就把当帧截图 + 文字落进 flow_failures，
# 下次照证据加一行登记，而不是靠猜。
SCENE_RECOVERY_ROUNDS = 4          # 一次恢复最多处理几轮


SCENE_UNKNOWN_ROUNDS = 2           # 连续几轮匹配不上 → 落证据并交回兜底


_SCENE_LOGGED: Dict[str, float] = {}        # 证据节流：context → 上次记录时间


_SCENE_LOG_INTERVAL_SEC = 600.0




def _scene_exit_overlay(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """过场/结算遮罩：先点掉「点击屏幕继续」，否则底下的按钮全都点不到。"""
    hit = _pick_result(logger, hwnd, results, ("点击屏幕继续",), min_conf=0.5)
    if not hit:
        return False
    _pyautogui_click_guarded(*hit["center"])
    logger.info('[白荆回廊·日常] 场景退出·过场遮罩：点「点击屏幕继续」@ %s', hit['center'])
    if not _sleep(1.2, stop_check):
        return False
    return True




def _scene_exit_level_up(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """计划等级提升整屏动画：点屏幕中心继续（多级连升时恢复循环会再点一次）。"""
    hit = _pick_result(logger, hwnd, results, LEVEL_UP_MARKERS, min_conf=0.55)
    if not hit:
        return False
    _click_ratio(logger, hwnd, (0.5, 0.5), "计划等级提升（点击继续）")
    logger.info('[白荆回廊·日常] 场景退出·计划等级提升：点击继续（命中 %r）', hit['text'])
    if not _sleep(1.2, stop_check):
        return False
    return True




def _scene_exit_tea_summary(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """茶憩结束摘要：随意点关掉它（挂着会挡住休息室的返回按钮）。"""
    hit = _pick_result(logger, hwnd, results, TEA_SUMMARY_MARKERS, min_conf=0.55)
    if not hit:
        return False
    _click_ratio(logger, hwnd, TEA_SUMMARY_CLICK, "茶憩摘要（点击退出）")
    logger.info('[白荆回廊·日常] 场景退出·茶憩摘要：关闭（命中 %r @ %s）', hit['text'], hit['center'])
    if not _sleep(1.5, stop_check):
        return False
    return True




def _scene_exit_focus(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """关注特写：点右上「退出关注」回休息室全景（特写镜头下没有左上「返回」）。"""
    hit = _pick_result(
        logger, hwnd, results, FOCUS_MODE_MARKERS,
        frac_region=FOCUS_MODE_REGION, min_conf=0.55,
    )
    if not hit:
        return False
    _pyautogui_click_guarded(*hit["center"])
    logger.info('[白荆回廊·日常] 场景退出·关注特写：点「退出关注」@ %s', hit['center'])
    if not _sleep(1.2, stop_check):
        return False
    return True




def _scene_exit_rest_room(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """休息室：左上「返回」→ 退出确认框「确认」。这个界面吃不到 ESC，只能点按钮。"""
    back = _pick_result(
        logger, hwnd, results, ("返回",), frac_region=REST_ROOM_BACK_REGION, min_conf=0.5
    )
    if back:
        _pyautogui_click_guarded(*back["center"])
        logger.info('[白荆回廊·日常] 场景退出·休息室：点左上「返回」@ %s', back['center'])
    else:
        _click_ratio(logger, hwnd, REST_ROOM_BACK, "休息室左上「返回」（比例兜底）")
    if not _sleep(1.5, stop_check):
        return False
    # 确认框是点了返回之后才弹出来的，必须重新识别一轮
    fresh = _scene_results(logger, hwnd)
    confirm = _pick_result(logger, hwnd, fresh, ("确认", "确定"), min_conf=0.6)
    if confirm:
        _pyautogui_click_guarded(*confirm["center"])
        logger.info(
            '[白荆回廊·日常] 场景退出·休息室：确认框「%s」@ %s', confirm['text'], confirm['center']
        )
    else:
        _click_ratio(logger, hwnd, REST_ROOM_LEAVE_CONFIRM, "休息室退出确认（比例兜底）")
    if not _sleep(1.5, stop_check):
        return False
    return True




def _exit_via_top_left_back(logger: logging.Logger, hwnd, results, scene_name: str) -> bool:
    """通用「左上返回」退出：OCR 找返回按钮优先，找不到按实测比例点兜底。

    适用于烙痕详情 / 有猫零售这类"返回键就在左上角、无确认框"的普通页面。
    """
    back = _pick_result(
        logger, hwnd, results, ("返回",), frac_region=REST_ROOM_BACK_REGION, min_conf=0.5
    )
    if back:
        _pyautogui_click_guarded(*back["center"])
        logger.info('[白荆回廊·日常] 场景退出·%s：点左上「返回」@ %s', scene_name, back['center'])
    else:
        _click_ratio(logger, hwnd, REST_ROOM_BACK, f"{scene_name}左上「返回」（比例兜底）")
    time.sleep(1.5)
    return True




def _scene_exit_memory_detail(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """烙痕详情页：点「返回」回烙痕列表；列表页也有登记，下一轮会继续退回任务面板。"""
    return _exit_via_top_left_back(logger, hwnd, results, "烙痕详情")




def _scene_exit_memory_list(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """烙痕列表页：点左上「返回」回任务面板。"""
    return _exit_via_top_left_back(logger, hwnd, results, "烙痕列表")




def _scene_exit_loading(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """加载过场：只等待不点击（点了也无效），轮询到特征消失（加载完）为止。

    以前加载页会烧光恢复轮次被判 unknown（10-31～11-06 五次失败实锤），加载
    完才弹出的真页面（如定巡之礼弹窗）从来没轮到被处理。等待有 60s 上限，
    游戏真卡死时返回 False 交回兜底落证据，不会无限等。
    """
    deadline = time.time() + LOADING_WAIT_TIMEOUT_SEC
    while time.time() < deadline:
        if _stopped(stop_check):
            return False
        if not _sleep(1.0, stop_check):
            return False
        if _loading_screen_hit(logger, hwnd, _scene_results(logger, hwnd)) is None:
            logger.info("[白荆回廊·日常] 场景退出·加载过场：加载完成，交回下一轮识别")
            return True
    logger.warning(
        '[白荆回廊·日常] 场景退出·加载过场：等待 %.0fs 仍在加载，交回兜底', LOADING_WAIT_TIMEOUT_SEC
    )
    return False




def _scene_exit_event_dialog(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """定巡之礼等活动弹窗：先领「可领取」的签到奖励，再点右上角 X 关闭。

    2026-11-06 09:15 实拍帧第 2 天「可领取」，直接 X 等于丢奖（2026-11-07
    拍板「遇到就给他领了呗」）。领取后弹窗状态会变（可能出获得奖励遮罩）
    ——当帧里弹窗标记已不在时不盲点 X，交回下一轮恢复识别（遮罩/弹窗各有
    登记规则接力）。
    """
    hit = _pick_result(logger, hwnd, results, EVENT_DIALOG_MARKERS, min_conf=0.55)
    if not hit:
        return False
    claimed = 0
    for _ in range(3):
        claim = _pick_result(logger, hwnd, results, EVENT_DIALOG_CLAIM_MARKERS, min_conf=0.5)
        if not claim:
            break
        _pyautogui_click_guarded(*claim["center"])
        claimed += 1
        logger.info(
            '[白荆回廊·日常] 场景退出·定巡之礼：领取「%s」@ %s', claim.get('text'), claim['center']
        )
        if not _sleep(1.5, stop_check):
            return False
        results = _scene_results(logger, hwnd)  # 领取后弹窗状态会变，必须重识别
    if _pick_result(logger, hwnd, results, EVENT_DIALOG_MARKERS, min_conf=0.55):
        _click_ratio(logger, hwnd, EVENT_DIALOG_CLOSE, "定巡之礼右上关闭")
        logger.info(
            '[白荆回廊·日常] 场景退出·定巡之礼：关闭弹窗（命中 %r，领取 %s 项）', hit['text'], claimed
        )
    else:
        logger.info(
            '[白荆回廊·日常] 场景退出·定巡之礼：领取 %s 项后弹窗已不在，交回下一轮识别', claimed
        )
    if not _sleep(1.2, stop_check):
        return False
    return True




def _scene_exit_event_announce(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """活动公告横幅：点空白区域关闭（公告自己的提示就是这么写的）。

    2026-11-07 拍板「他只是个活动公告，点一下就好了」。特征用公告独有的
    「点击空白区域关闭/本期不再显示」，绝不用「叶脉联结计划」（叶脉页同名，
    见 EVENT_ANNOUNCE_MARKERS 注释）。空白点取左边缘 (0.10,0.50)，避开横幅
    本体（点正文/「前往获取」会进活动页）和主界面顶栏/底栏。
    """
    hit = _pick_result(logger, hwnd, results, EVENT_ANNOUNCE_MARKERS, min_conf=0.55)
    if not hit:
        return False
    _click_ratio(logger, hwnd, EVENT_ANNOUNCE_BLANK, "活动公告点空白关闭")
    logger.info('[白荆回廊·日常] 场景退出·活动公告：点空白关闭（命中 %r）', hit['text'])
    if not _sleep(1.2, stop_check):
        return False
    return True




def _scene_exit_tea_room(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """茶憩 3D 房间：左上「返回」→ 退出确认框「确认」（与休息室同一套离开交互）。

    退出后回到休息室——它也在登记表里，下一轮恢复会接着把休息室退掉。
    """
    back = _pick_result(
        logger, hwnd, results, ("返回",), frac_region=REST_ROOM_BACK_REGION, min_conf=0.5
    )
    if back:
        _pyautogui_click_guarded(*back["center"])
        logger.info('[白荆回廊·日常] 场景退出·茶憩房间：点左上「返回」@ %s', back['center'])
    else:
        _click_ratio(logger, hwnd, REST_ROOM_BACK, "茶憩房间左上「返回」（比例兜底）")
    if not _sleep(1.5, stop_check):
        return False
    # 确认框是点了返回之后才弹出来的，必须重新识别一轮（同休息室）
    fresh = _scene_results(logger, hwnd)
    confirm = _pick_result(logger, hwnd, fresh, ("确认", "确定"), min_conf=0.6)
    if confirm:
        _pyautogui_click_guarded(*confirm["center"])
        logger.info(
            '[白荆回廊·日常] 场景退出·茶憩房间：确认框「%s」@ %s', confirm['text'], confirm['center']
        )
    else:
        _click_ratio(logger, hwnd, REST_ROOM_LEAVE_CONFIRM, "茶憩房间退出确认（比例兜底）")
    if not _sleep(1.5, stop_check):
        return False
    return True




def _scene_exit_cat_retail(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """有猫零售页：点左上「返回」回主界面（零售入口只在主界面底栏，返回即到家）。"""
    return _exit_via_top_left_back(logger, hwnd, results, "有猫零售")


# ── 角色试玩编队页（2026-12-03 #637 补登记）──────────────────────────
# 角色试玩「开始试玩」后停在的编队页：左侧「编队队长」标题 + 左下角色卡
# （长按同调者可查看详情/系统锁定）+ 右下「作战开始」。这一版式没有拟合回归
# 编队页的「队伍/载入队列/自动编队」，`_is_team_page` 当时只凑到「详细属性」
# 一个标记 → 试玩判 unknown 失败（#604/#636），紧接着日常恢复主界面也不认
# 这页（#603/#637）只能靠连按 ESC 掉出去，白烧 2 轮。
# 判据双证据（铁律）：「作战开始」+ 「编队队长」（实测 OCR 0.92~0.93，常带
# 前后噪字「三编队队长三」，子串匹配）。敌方布阵页的按钮是「开始战斗」，关卡页
# 是「进入关卡」，互斥不串页；拟合回归编队页同样带「作战开始」，其退出走
# 屏显 Esc 规则更靠前，不受影响。
# 退出点左上「返回」（实测帧 OCR 1.00 @ (193,50)）——与休息室/关卡页同款，
# 有「返回」文字就点命中点，漏识才按实测比例兜底，不依赖键盘 ESC。
TRIAL_TEAM_PAGE_MARKERS = ("作战开始", "编队队长")


def _trial_team_page_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """角色试玩编队页 = 「作战开始」+「编队队长」双证据（铁律禁单词）。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    if not any(m in t for m in TRIAL_TEAM_PAGE_MARKERS[:1] for t in texts):
        return None
    if not any(TRIAL_TEAM_PAGE_MARKERS[1] in t for t in texts):
        return None
    return {"text": "角色试玩编队页:作战开始+编队队长", "confidence": 1.0, "center": (0, 0)}


def _scene_exit_trial_team_page(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """角色试玩编队页：点左上「返回」退回试玩关卡页（试玩页自己也在流程收尾链里）。"""
    if not _trial_team_page_hit(logger, hwnd, results):
        return False
    return _exit_via_top_left_back(logger, hwnd, results, "角色试玩编队页")




# ── 角色技能介绍浮层（2026-12-05 #664/#665 补登记；12-04 #646/#647 同因）──
# 角色试玩点「作战开始」后，加载到 100% 先弹该角色的技能介绍浮层：半透明面板
# （角色名 + 职业定位 + 主动/自动/异核技能逐条说明），背景是战斗地图，右上角
# 只有图标 X，**必须点掉才进布阵页**。旧逻辑两处都不认这页：
# - 试玩链 `classify_trial_page` → unknown，20s 后判「作战开始」失败（#664）；
# - 日常恢复 → unknown 落"需要补登记"（#665），随后被「活动公告」（OCR 只读到
#   设置面板的「显示」页签，反向包含命中「本期不再显示」）和「战斗内设置面板」
#   误命中，点「离开战斗」再点确认框正文，20~30s 空转到「连按 ESC 也退不出」。
# 判据双证据（铁律）：「异核技能」+（「主动技能」或「自动技能」）。任务列表只有
# 「同调者的任意非异核技能升级1次」一行带「异核技能」、无后两词；战斗布阵页的
# 「6/10 施放主动技能后触发」有「主动技能」但无「异核技能」，都不串页。
SKILL_INTRO_MARKERS = ("异核技能", "主动技能", "自动技能")

# 互斥排除词（2026-12-24 #1018 取证）：烙痕详情「技能同调」页签的「烙痕加成」
# 文案可能同时包含「异核技能」和「主动技能」，且本规则排在「烙痕详情」之前；
# 命中任一烙痕详情特征即让路给「烙痕详情」，避免误点右侧空白。
SKILL_INTRO_EXCLUDE_MARKERS = MEMORY_DETAIL_MARKERS + ("强化烙痕", "技能同调")

# 右上 X 实测：2026-12-05 #665 当帧「白荆回廊-关闭.png」模板 conf 0.882
# @ (1548,348)@1920x1080。区域限定把宿主面板右上角 X（fx≈0.962/fy≈0.147）排除。
SKILL_INTRO_CLOSE = (0.806, 0.322)
SKILL_INTRO_CLOSE_REGION = (0.55, 0.18, 0.92, 0.45)


def _skill_intro_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """角色技能介绍浮层 = 「异核技能」+（「主动技能」或「自动技能」）双证据，排除烙痕详情页。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    if any(m in t for m in SKILL_INTRO_EXCLUDE_MARKERS for t in texts):
        return None
    if not any(SKILL_INTRO_MARKERS[0] in t for t in texts):
        return None
    aux = [m for m in SKILL_INTRO_MARKERS[1:] if any(m in t for t in texts)]
    if not aux:
        return None
    return {"text": f"角色技能介绍浮层:异核技能+{aux[0]}", "confidence": 1.0, "center": (0, 0)}


def _click_skill_intro_close(logger: logging.Logger, hwnd) -> bool:
    """点角色技能介绍浮层右上 X（模板优先 → 实测比例兜底），供试玩链复用。"""
    center = _template_center(
        logger,
        hwnd,
        str(TEMPLATES_DIR / "白荆回廊-关闭.png"),
        frac_region=SKILL_INTRO_CLOSE_REGION,
        threshold=0.85,
    )
    if center:
        _pyautogui_click_guarded(*center)
        logger.info('[白荆回廊·日常] 关闭角色技能介绍浮层（模板「关闭」）@ %s', center)
        time.sleep(1.2)
        return True
    _click_ratio(logger, hwnd, SKILL_INTRO_CLOSE, "角色技能介绍浮层右上 X（比例兜底）")
    time.sleep(1.2)
    return True


def _scene_exit_skill_intro(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """角色技能介绍浮层：点右上 X 关闭，落点交下一轮恢复重新识别。"""
    if not _skill_intro_hit(logger, hwnd, results):
        return False
    return _click_skill_intro_close(logger, hwnd)




# ── 试玩角色特性介绍弹窗（2026-12-08 #704 补登记）──────────────────────
# 角色试玩点「作战开始」后加载完，先弹**特性**介绍弹窗（另见上方 #664 的
# **技能**介绍浮层——同族 UI、都是角色名+职业定位+说明句+右上图标 X，文案
# 不同、X 同位见下）。#704 当帧实锤（10:16:23，试玩「作战开始」步超时）：
# 面板在屏幕左半侧（右边缘 fx≈0.41），内容 = 角色名「司旸」+ 职业名「游徒」
# + 定位标签「输出·爆发·元素区域」+ 四句特性描述（含「异核充能」「元素反应」
# 等）。旧判据全不认识：
# - 「异核技能」四连字不出现在帧里（只有「异核充能/异核可降低」）→ 技能浮层
#   判据落空，试玩链「技能浮层关闭 0 次」、20s 判「作战开始」失败；
# - 每日流程场景恢复也认不出 → 同帧 10:16:30 落「场景恢复:恢复主界面」假失败
#   （一条龙主体正常走完关游戏，只是这两步白烧）。
# 判据（铁律双证据 + 排除词）：
# - 主证据「游徒」：职业名，试玩页角色名区不显示职业（TRIAL_FRAME 只有角色名
#   「伊琅相思」）、编队页/战斗页/结算帧也都没有职业名；
# - 辅证据 ≥1：特性句机制词（异核/元素反应/输出·爆发 定位标签）——「输出·爆发」
#   取自定位标签前两段（整行「元素区域」与正文「雷元素区域」重叠，不作辅证）；
# - 排除词任一命中即不判：编队页（作战开始/编队队长）、试玩页（开始试玩/
#   体验角色）、烙痕详情（SKILL_INTRO_EXCLUDE_MARKERS）；与技能浮层的互斥改由
#   `_trait_intro_hit` 直接调 `_skill_intro_hit(...) is not None` 判定（2026-12-24
#   #1019 实锤：崔远之特性弹窗自带「异核技能造成高额伤害…」但无主动/自动技能，
#   旧的裸排除词「异核技能」把特性弹窗误拦，试玩与恢复双双落 unknown）。
# ⚠ v1 边界：试玩角色每期轮换（14 天），下期角色/职业不同时主证据会失效——
#   判不中会照常落取证帧，按新帧把新职业名补进 TRAIT_INTRO_MARKERS 即可
#   （登记表一贯的取证驱动演进，#664→#704 即此模式）。
TRAIT_INTRO_MARKERS = ("游徒",)
TRAIT_INTRO_AUX_MARKERS = ("异核", "元素反应", "输出·爆发")
TRAIT_INTRO_EXCLUDE_MARKERS = (
    ("作战开始", "编队队长", "开始试玩", "体验角色") + SKILL_INTRO_EXCLUDE_MARKERS
)

# 右上 X (0.806,0.323)@1920x1080：#729（12-09 11:34）与 #704（12-08 10:16）两帧
# 「白荆回廊-关闭.png」模板匹配最佳点均在 (1548,348)——特性弹窗的 X 与技能浮
# 层 (0.806,0.322) **同位**（面板在左半屏但 × 在面板右上角，#704 当时目测的
# (775,310) 系误判：12-09 试玩链按旧比例兜底连点 7 次、场景恢复又点 20+ 次
# 全落空才实锤，取证 flow_failures/20261209_113417_BaiJingTrial_作战开始.jpg）。
# region 与技能浮层一致（0.92 上限同样排除宿主面板右上角 X fx≈0.962）；模板
# 阈值放 0.80——特性面板底色与技能浮层不同，同模板两帧实测最佳分 0.813 <
# 技能浮层 0.882，卡 0.85 会在模板路径落空白走兜底（#729 当天实锤）。
# 2026-12-24 #1019（崔远之特性弹窗）实测同模板最佳分 0.8175 @ (1548,348)，一致。
TRAIT_INTRO_CLOSE = (0.806, 0.323)
TRAIT_INTRO_CLOSE_REGION = (0.55, 0.18, 0.92, 0.45)


def _trait_intro_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """特性介绍弹窗 = 职业名 + 特性机制词 ≥1（铁律双证据），与技能浮层/烙痕详情等互斥。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    if any(m in t for m in TRAIT_INTRO_EXCLUDE_MARKERS for t in texts):
        return None
    if _skill_intro_hit(logger, hwnd, results) is not None:
        return None
    if not any(TRAIT_INTRO_MARKERS[0] in t for t in texts):
        return None
    aux = [m for m in TRAIT_INTRO_AUX_MARKERS if any(m in t for t in texts)]
    if not aux:
        return None
    return {"text": f"角色特性介绍弹窗:{TRAIT_INTRO_MARKERS[0]}+{aux[0]}", "confidence": 1.0, "center": (0, 0)}


def _click_trait_intro_close(logger: logging.Logger, hwnd) -> bool:
    """点特性介绍弹窗右上 X（模板优先 → 实测比例兜底），供试玩链复用。"""
    center = _template_center(
        logger,
        hwnd,
        str(TEMPLATES_DIR / "白荆回廊-关闭.png"),
        frac_region=TRAIT_INTRO_CLOSE_REGION,
        threshold=0.80,  # 特性面板底色不同，实测最佳分 0.813，0.85 会模板落空（#729）
    )
    if center:
        _pyautogui_click_guarded(*center)
        logger.info('[白荆回廊·日常] 关闭角色特性介绍弹窗（模板「关闭」）@ %s', center)
        time.sleep(1.2)
        return True
    _click_ratio(logger, hwnd, TRAIT_INTRO_CLOSE, "角色特性介绍弹窗右上 X（比例兜底）")
    time.sleep(1.2)
    return True


def _scene_exit_trait_intro(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """特性介绍弹窗：点右上 X 关闭，落点（战斗页/布阵页）交下一轮重新识别。"""
    if not _trait_intro_hit(logger, hwnd, results):
        return False
    return _click_trait_intro_close(logger, hwnd)




# 好友页：2026-11-13 10:18 取证（#282，友情勋章任务领完留在好友页，恢复认不出
# 白等 90s）。OCR 实测「一键领取/赠送」的「一」常被截成「键领取/赠送」，两个
# 变体都登记；判定走 detector ≥2 独有词（铁律），「好友列表」单词太泛不上表。
FRIEND_SCENE_MARKERS = ("好友列表", "列表内查找好友", "今日赠礼", "键领取/赠送", "一键领取/赠送")




def _friend_page_hit(logger: logging.Logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """好友页 = 独有词 ≥2（「好友列表」单独出现不算——别的页面可能同名词）。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    hits = [m for m in FRIEND_SCENE_MARKERS if any(m in t for t in texts)]
    if len(hits) < 2:
        return None
    return {"text": "好友页:" + "+".join(hits), "confidence": 1.0, "center": (0, 0)}




def _scene_exit_friend(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """好友页：点左上「返回」回主界面（好友入口在主界面左上图标行）。"""
    return _exit_via_top_left_back(logger, hwnd, results, "好友页")




def _mail_panel_hit(logger: logging.Logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """邮件/公告面板 = 独有词 ≥2（「已签收」单词太泛，别的领取记录里也可能出现）。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    hits = [m for m in MAIL_PANEL_MARKERS if any(m in t for t in texts)]
    if len(hits) < 2:
        return None
    return {"text": "邮件/公告面板:" + "+".join(hits), "confidence": 1.0, "center": (0, 0)}




def _scene_exit_mail_panel(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """邮件/公告面板：点面板右上 X 关闭，回主界面。

    X 在列表/详情外框上，没有文字，用实测比例点；_dismiss_overlay 遇到同一个 X
    会故意跳过（那是任务列表面板自己的关闭钮，点它会把用户正在看的列表关掉），
    所以邮件面板必须自己登记一条退出，别指望通用兜底。
    """
    hit = _mail_panel_hit(logger, hwnd, results)
    if not hit:
        return False
    _click_ratio(logger, hwnd, MAIL_PANEL_CLOSE, "邮件面板右上关闭")
    logger.info('[白荆回廊·日常] 场景退出·邮件面板：点右上 X（命中 %s）', hit['text'])
    if not _sleep(1.2, stop_check):
        return False
    return True




def _battle_result_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """战斗结算页 = 独有词 ≥2 且带战利品/连战证据（#522 实测帧 7 个区域全命中）。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    hits = [m for m in BATTLE_RESULT_MARKERS if any(m in t for t in texts)]
    if len(hits) < 2 or not any(m in ("获得战利品", "第1次", "第2次") for m in hits):
        return None
    return {"text": "战斗结算:" + "+".join(hits), "confidence": 1.0, "center": (0, 0)}


def _scene_exit_battle_result(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """战斗结算页：按 ESC 退关（结算页左上没有返回按钮，点中心只能翻第X次标签）。"""
    hit = _battle_result_hit(logger, hwnd, results)
    if not hit:
        return False
    _focus_game_window(logger, hwnd)
    pyautogui.press("escape")
    logger.info('[白荆回廊·日常] 场景退出·战斗结算：按 ESC 退关（命中 %s）', hit['text'])
    if not _sleep(1.2, stop_check):
        return False
    return True


def _outer_combat_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """外勤作战中心 = 标题「外勤作战中心」必须命中，且再搭 ≥1 个防区独有词。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    hits = [m for m in OUTER_COMBAT_MARKERS if any(m in t for t in texts)]
    if len(hits) < 2 or "外勤作战中心" not in hits:
        return None
    return {"text": "外勤作战中心:" + "+".join(hits), "confidence": 1.0, "center": (0, 0)}


def _scene_exit_outer_combat(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """外勤作战中心：ESC 回主界面（2026-11-27 #524 实测一次即出）。"""
    hit = _outer_combat_hit(logger, hwnd, results)
    if not hit:
        return False
    _focus_game_window(logger, hwnd)
    pyautogui.press("escape")
    logger.info('[白荆回廊·日常] 场景退出·外勤作战中心：按 ESC 回主界面（命中 %s）', hit['text'])
    if not _sleep(1.2, stop_check):
        return False
    return True


# ── 拟合回归活动主页（2026-12-14 #810 补登记）──────────────────────────
# 当天 11:16:52 拟合回归第 2 场打完、领完波次奖励后点「返回」交回一条龙，
# 但页面没走掉（11:16:56 先命中「过场遮罩」，点掉遮罩后底下仍是这一页）；
# 11:17:02 主界面模板连续多轮 0 命中、登记表也认不出 → 落 unknown 假失败 #810
# （当帧文字 返回｜GD拟合回归｜本期词条｜…｜拟合开始｜本周累积波次 50/50）。
# 同类现场 12-01 11:28:07、12-02 09:17:09 已经在 flow_failures 里躺过两次。
# 判据（页面判定铁律：单词不判页）：「拟合开始」按钮 AND 正文独有词 ≥1
#   - 「拟合开始」：本页右下按钮，别的页面没有；
#   - 正文独有词「本期词条 / 本周累积波次 / 本周最高波次」：三者都是本页正文。
# 刻意**不认**下面这些词（与 baijing_fitting._is_activity_page 同口径）：
#   - 「拟合回归」：任务列表里有同名任务行、外勤作战中心地图上也有同名入口；
#   - 「返回」：遍地都是（只用来点退出，不当页特征）；
#   - 「奖励将在…后刷新」「已领 N/N」这类通用领奖文案。
# 退出：先点左上「返回」（OCR 确认在场）；本轮内复检仍在页就按 ESC 兜底——
# 11:16:52 那次点「返回」没生效，而 11:17:09 的 ESC 一次就回主界面
# （11:17:11 连中 5 帧主界面模板），所以两道都要有，且点击前都已在确认的本页上。
FITTING_HOME_BUTTON = "拟合开始"
FITTING_HOME_MARKERS = ("本期词条", "本周累积波次", "本周最高波次")


def _fitting_home_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """拟合回归活动主页 = 「拟合开始」按钮 AND 正文独有词 ≥1（双证据）。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    if not any(FITTING_HOME_BUTTON in t for t in texts):
        return None
    aux = [m for m in FITTING_HOME_MARKERS if any(m in t for t in texts)]
    if not aux:
        return None
    return {"text": f"拟合回归主页:{FITTING_HOME_BUTTON}+{aux[0]}", "confidence": 1.0, "center": (0, 0)}


def _scene_exit_fitting_home(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """拟合回归活动主页：点左上「返回」；本轮内复检仍在页则按 ESC 兜底。

    两道退出都只在已确认是本页时才执行（不是盲点）：返回点是 OCR 命中的按钮
    本体，ESC 是 #810 当帧 11:17:09 实锤有效的那一下。
    """
    if not _fitting_home_hit(logger, hwnd, results):
        return False
    back = _pick_result(
        logger, hwnd, results, ("返回",), frac_region=REST_ROOM_BACK_REGION, min_conf=0.5
    )
    if back:
        _pyautogui_click_guarded(*back["center"])
        logger.info('[白荆回廊·日常] 场景退出·拟合回归主页：点左上「返回」@ %s', back['center'])
        if not _sleep(1.5, stop_check):
            return False
        if _fitting_home_hit(logger, hwnd, _scene_results(logger, hwnd)) is None:
            return True
        logger.info("[白荆回廊·日常] 场景退出·拟合回归主页：点「返回」后仍在页，按 ESC 兜底")
    else:
        logger.info("[白荆回廊·日常] 场景退出·拟合回归主页：未认出左上「返回」，按 ESC 兜底")
    _focus_game_window(logger, hwnd)
    pyautogui.press("escape")
    if not _sleep(1.5, stop_check):
        return False
    return True


# ── 关卡页 / 快速战斗设置弹窗（2026-11-28 #535 补登记）──────────────
# 显影行动等关卡战斗打完、结算页 ESC 后，游戏会自动重弹「快速战斗设置」
# 窗（指定次数重置回默认 1），取消/ESC 后画面停在关卡选择页——两张都没
# 登记，recover_scene 连续落 unknown 假失败（153454 现场帧，实际靠
# _return_to_task_panel 的 ESC/左上返回兜底自愈，白耗约 7s）。
# 判据都是双证据：
# - 弹窗：标题「快速战斗设置」独占——关卡页按钮只有「快速战斗」、弹窗
#   说明文字「可以进行快速战斗」都不带「设置」后缀——再加弹窗内字段 ≥1
#   防标题漏字时错挂；
# - 关卡页：「进入关卡」+「行动力」双词（handlers 的 IMAGING_STAGE_MARKERS
#   同款，2026-10-18 起无误判记录）；弹窗帧没有「进入关卡」，结算页两词
#   全无，不会串。
# 退出：弹窗点「取消」（OCR 优先，153454 实测比例兜底）；关卡页点左上
# 「返回」回任务面板（15:35:09 日志实锤返回键在左上角）。
QUICK_BATTLE_DIALOG_TITLE = "快速战斗设置"
QUICK_BATTLE_DIALOG_AUX_MARKERS = ("指定次数", "当前关卡掉落信息")
QUICK_BATTLE_DIALOG_CANCEL = (0.391, 0.797)   # 弹窗「取消」@ (751,860)@1919x1079
STAGE_PAGE_MARKERS = ("进入关卡", "行动力")


def _quick_battle_dialog_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """快速战斗设置弹窗 = 标题「快速战斗设置」命中 + 弹窗内字段 ≥1（双证据）。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    if not any(QUICK_BATTLE_DIALOG_TITLE in t for t in texts):
        return None
    if not any(m in t for m in QUICK_BATTLE_DIALOG_AUX_MARKERS for t in texts):
        return None
    return {"text": "快速战斗设置弹窗", "confidence": 1.0, "center": (0, 0)}


def _scene_exit_quick_battle_dialog(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """快速战斗设置弹窗：点「取消」关闭（取消后回关卡页，由关卡页规则再退一层）。"""
    hit = _quick_battle_dialog_hit(logger, hwnd, results)
    if not hit:
        return False
    cancel = _pick_result(logger, hwnd, results, ("取消",), min_conf=0.55)
    if cancel:
        _pyautogui_click_guarded(*cancel["center"])
        logger.info('[白荆回廊·日常] 场景退出·快速战斗设置：点「取消」@ %s', cancel['center'])
    else:
        _click_ratio(logger, hwnd, QUICK_BATTLE_DIALOG_CANCEL, "快速战斗设置「取消」（比例兜底）")
    if not _sleep(1.2, stop_check):
        return False
    return True


def _stage_page_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """关卡选择页 = 「进入关卡」+「行动力」双词都在（单词在弹窗/其它页会串）。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    hits = [m for m in STAGE_PAGE_MARKERS if any(m in t for t in texts)]
    if len(hits) < 2:
        return None
    return {"text": "关卡页:" + "+".join(hits), "confidence": 1.0, "center": (0, 0)}


def _scene_exit_stage_page(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """关卡选择页：点左上「返回」回任务面板（2026-11-28 15:35:09 日志实锤）。"""
    if not _stage_page_hit(logger, hwnd, results):
        return False
    logger.info("[白荆回廊·日常] 场景退出·关卡页：点左上「返回」回任务面板")
    return _exit_via_top_left_back(logger, hwnd, results, "关卡页")




# ── 战斗内设置面板（2026-12-01 #582/#583 补登记）──────────────
# 布阵页/战斗中按 ESC（或点屏显 Esc 键标）弹出的系统设置面板：左侧「基础/图像/
# 声音/战斗/隐私」导航 + 音量滑杆，底部红字「离开战斗」+「确认设置」，右上角 X。
# 11-30 给战斗布阵页登记的 Esc 退场正是弹它的入口，恢复接力断在这一帧：
# 未登记 → 连续 unknown（#582/#583）→ 拟合/试玩/训练场/每月有猫整链拖挂。
# 退出点「离开战斗」；可能弹确认框，同轮内补点「确认/确定」（仿休息室退场），
# 最终落点交下一轮恢复重新识别。判据双证据：「离开战斗」+ ≥1 面板独有词
# （确认设置/后台静音/主音量/游戏版本），防战斗 UI 里的同类词串场。
BATTLE_SETTING_MARKERS = ("离开战斗",)
BATTLE_SETTING_AUX_MARKERS = ("确认设置", "后台静音", "主音量", "游戏版本")


def _battle_settings_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """战斗内设置面板 = 「离开战斗」+ ≥1 面板独有词（双证据，铁律禁单词）。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    if not any("离开战斗" in t for t in texts):
        return None
    aux = [m for m in BATTLE_SETTING_AUX_MARKERS if any(m in t for t in texts)]
    if not aux:
        return None
    return {"text": f"战斗内设置面板:离开战斗+{aux[0]}", "confidence": 1.0, "center": (0, 0)}


def _scene_exit_battle_settings(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """战斗内设置面板：点「离开战斗」退场（确认框仿休息室模式同轮补点）。"""
    if not _battle_settings_hit(logger, hwnd, results):
        return False
    btn = _pick_result(logger, hwnd, results, ("离开战斗",), min_conf=0.55)
    if btn:
        _pyautogui_click_guarded(*btn["center"])
        logger.info(
            '[白荆回廊·日常] 场景退出·战斗内设置面板：点「离开战斗」@ %s', btn['center']
        )
    else:
        _click_ratio(logger, hwnd, (0.547, 0.820), "战斗内设置面板「离开战斗」（比例兜底）")
        logger.info("[白荆回廊·日常] 场景退出·战斗内设置面板：比例兜底点「离开战斗」")
    if not _sleep(1.5, stop_check):
        return False
    # 确认框是点了「离开战斗」之后才弹的，重新识别一轮补点（无证据不盲点，
    # 没弹框就静默交回下一轮恢复重新落点）。
    # 2026-12-05 #665 实锤：确认框正文是「确定离开当前战斗吗？」，旧的
    # ("确认","确定") 正向包含命中正文中心 (951,477)——点正文等于没点按钮，
    # 框永远不消失，恢复循环 30s+ 空转。这里优先点「离开战斗」按钮本体，
    # 并把疑问句正文排除掉（exclude 命中即跳过该候选）。
    fresh = _scene_results(logger, hwnd)
    confirm = _pick_result(
        logger, hwnd, fresh, ("离开战斗", "确认", "确定"),
        min_conf=0.6, exclude=("吗", "？", "?", "当前"),
    )
    if confirm:
        _pyautogui_click_guarded(*confirm["center"])
        logger.info(
            '[白荆回廊·日常] 场景退出·战斗内设置面板：确认框「%s」@ %s', confirm['text'], confirm['center']
        )
    if not _sleep(1.2, stop_check):
        return False
    return True




# ── 回声猎区战斗布阵页（2026-11-30 #560/#561 补登记）──────────────
# 回声猎区节点 B 开战后约 2 分钟回到布阵页（角色阵亡、没有「任务失败」战败页），
# 页面是「开始战斗」+ 体质/防御/攻击/专精/终端 属性栏 + 首次出现的「关卡区域信息」
# 教学浮层。旧逻辑既不认这页（recover_scene 落 unknown），键盘 ESC 也退不掉
# （11-30 11:58 连按 3 次仍判 deploy），拟合回归/角色试玩/外勤赠礼全被拖挂。
# 判据双证据：「开始战斗」按钮 +（「关卡区域信息」或属性栏 ≥3 个）；关卡页只有
# 「进入关卡/行动力」，快速战斗弹窗没有「开始战斗」，不会互相串页。
ECHO_DEPLOY_BUTTON = "开始战斗"
ECHO_DEPLOY_STAT_MARKERS = ("体质", "防御", "攻击", "专精", "终端")
ECHO_DEPLOY_HINT = "关卡区域信息"
ECHO_DEPLOY_ESC_REGION = (0.0, 0.0, 0.20, 0.20)


def _echo_deploy_page_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """战斗布阵页 = 「开始战斗」+（「关卡区域信息」或属性栏 ≥3）。"""
    texts = [str(r.get("text") or "") for r in (results or [])]
    if not any(ECHO_DEPLOY_BUTTON in t for t in texts):
        return None
    stats = [m for m in ECHO_DEPLOY_STAT_MARKERS if any(m in t for t in texts)]
    has_hint = any(ECHO_DEPLOY_HINT in t for t in texts)
    if not has_hint and len(stats) < 3:
        return None
    return {"text": f"战斗布阵页:开始战斗+{len(stats)}属性", "confidence": 1.0, "center": (0, 0)}


def _scene_exit_echo_deploy(logger: logging.Logger, hwnd, results, stop_check=None) -> bool:
    """战斗布阵页：点左上屏显「Esc」退场（与键盘 ESC 同义的返回键），兜底按 ESC。"""
    if not _echo_deploy_page_hit(logger, hwnd, results):
        return False
    esc_hit = _ocr_best_match(
        logger, ("Esc",), hwnd, frac_region=ECHO_DEPLOY_ESC_REGION, min_conf=0.5
    )
    if esc_hit:
        _pyautogui_click_guarded(*esc_hit["center"])
        logger.info(
            '[白荆回廊·日常] 场景退出·战斗布阵页：点屏显「Esc」@ %s', esc_hit['center']
        )
        if not _sleep(1.2, stop_check):
            return False
        return True
    _focus_game_window(logger, hwnd)
    pyautogui.press("escape")
    logger.info("[白荆回廊·日常] 场景退出·战斗布阵页：未见屏显 Esc，按键盘 ESC")
    if not _sleep(1.2, stop_check):
        return False
    return True




def _loading_logo_row(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """中央 logo 行：极短、以「荆廊/荆廓」结尾、落在中央带——认错哪个字都算。

    2026-12-06 #673 的教训：穷举 logo 错字必然漏（首字千变万化，日志里已见
    「白/铂/自」三种）。稳定事实是「荆廊」尾字 + 它在屏幕正中央那一小块。
    只当形态判定的辅助闸，页面判定仍要叠进度百分比（见 `_loading_screen_hit`）。
    """
    abs_region = _abs_region(hwnd, LOADING_LOGO_CENTER_REGION)
    for r in results or []:
        try:
            if float(r.get("confidence") or 0.0) < 0.5:
                continue
        except Exception:
            continue
        text = _normalize_text(str(r.get("text") or ""))
        if not text or len(text) > LOADING_LOGO_MAX_LEN:
            continue
        if not LOADING_LOGO_TAIL_RE.search(text):
            continue
        center = r.get("center")
        if abs_region and center:
            ax0, ay0, aw, ah = abs_region
            if not (ax0 <= center[0] <= ax0 + aw and ay0 <= center[1] <= ay0 + ah):
                continue
        return r
    return None


def _loading_screen_hit(logger, hwnd, results: List[Dict]) -> Optional[Dict]:
    """加载过场 = 中央 logo + 进度百分比，两样都在才算。

    只看 logo 会把任何含「白荆回廊」字样的固定页面误判成加载（`_pick_result`
    的子串匹配），随后 `_scene_exit_loading` 白等满 60s。进度数字本身每帧不稳
    （11-10 实测 47%→98%），但「这一帧有百分比」是加载页的稳定事实，正好当
    第二道闸；其它规则仍走普通 markers 匹配，不受影响。

    logo 两路取一：先按登记词正向包含（拉丁 ASHECHOES / 已实测中文变体），
    取不到再走形态匹配 `_loading_logo_row`（首字认错也能命中，见 #673 注释）。
    """
    hit = _pick_result(logger, hwnd, results, LOADING_SCREEN_MARKERS, min_conf=0.5)
    if not hit:
        hit = _loading_logo_row(logger, hwnd, results)
    if not hit:
        return None
    has_percent = any(
        re.search(r"\d{1,3}\s*%", str(r.get("text") or ""))
        for r in (results or [])
    )
    return hit if has_percent else None




# 登记表顺序 = 匹配优先级：遮罩类先清，再清会挡住返回按钮的摘要，最后才是界面本身。
# 新增界面只要加一行（特征必须挑该界面独占文字，原因见 REST_ROOM_MARKERS 注释），
# 并在 tests/suite_baijing_scene_registry_20261026.py 补一条用例锁住顺序。
SCENE_RULES = (
    # 加载过场排最前：加载中点哪都无效，先等它过去，别让真页面在 unknown 里被放弃
    {"name": "加载过场", "markers": LOADING_SCREEN_MARKERS, "min_conf": 0.5,
     "detector": _loading_screen_hit, "exit": _scene_exit_loading},
    # 活动公告横幅在遮罩前：加载完它经常第一个弹出来挡路（11-04/11-06 两次实录）。
    # exact_only 必开（2026-12-05 #665 实锤）：_pick_result 允许「OCR 文本 ⊆ 规则词」
    # 反向包含，设置面板的「显示」页签因此命中「本期不再显示」，每轮先白点一次空白，
    # 把「战斗内设置面板」永远挡在后面。exact_only 只保留正向包含（规则词 ⊆ OCR 行）。
    {"name": "活动公告", "markers": EVENT_ANNOUNCE_MARKERS, "min_conf": 0.55,
     "exact_only": True, "exit": _scene_exit_event_announce},
    {"name": "过场遮罩", "markers": ("点击屏幕继续",), "min_conf": 0.5, "exit": _scene_exit_overlay},
    # 战斗结算在遮罩后：结算页若是带「点击屏幕继续」的变体，先让遮罩点掉再 Escape
    {"name": "战斗结算", "markers": BATTLE_RESULT_MARKERS, "min_conf": 0.55,
     "detector": _battle_result_hit, "exit": _scene_exit_battle_result},
    # 战斗内设置面板在布阵页前：它是 ESC 从布阵页/战斗里弹出的覆盖层
    # （2026-12-01 #582/#583），同帧同时看到面板与布阵页特征时必须先点
    # 「离开战斗」退面板，别再给布阵页按一次 ESC 把面板弄丢。
    {"name": "战斗内设置面板", "markers": BATTLE_SETTING_MARKERS, "min_conf": 0.55,
     "detector": _battle_settings_hit, "exit": _scene_exit_battle_settings},
    # 回声猎区战败后回到的布阵页（2026-11-30 #560/#561）：开始战斗+属性栏，
    # 没有「返回」，键盘 ESC 也退不掉——点屏显 Esc 键标退场
    {"name": "战斗布阵页", "markers": (ECHO_DEPLOY_BUTTON,), "min_conf": 0.55,
     "detector": _echo_deploy_page_hit, "exit": _scene_exit_echo_deploy},
    # 角色试玩编队页（2026-12-03 #603/#604 与 #636/#637 两轮）：排在战斗布阵页
    # 之后——那页的按钮是「开始战斗」，本页是「作战开始」，两词互不子串；排在
    # 关卡页之前，避免「作战开始」被别的规则抢走。
    {"name": "角色试玩编队页", "markers": TRIAL_TEAM_PAGE_MARKERS, "min_conf": 0.55,
     "detector": _trial_team_page_hit, "exit": _scene_exit_trial_team_page},
    # 角色技能介绍浮层（2026-12-05 #664/#665）：试玩开战加载完先弹的技能说明层，
    # 只有图标 X、必须点掉才进布阵；不认它就双双落 unknown（见常量区注释）。
    {"name": "角色技能介绍浮层", "markers": SKILL_INTRO_MARKERS, "min_conf": 0.55,
     "detector": _skill_intro_hit, "exit": _scene_exit_skill_intro},
    # 角色特性介绍弹窗（2026-12-08 #704）：试玩开战加载完弹的特性说明层（技能
    # 浮层的姊妹弹窗，X 在左半屏；排除词保证两族互斥），点右上 X 关闭。
    {"name": "角色特性介绍弹窗", "markers": TRAIT_INTRO_MARKERS, "min_conf": 0.55,
     "detector": _trait_intro_hit, "exit": _scene_exit_trait_intro},
    # 快速战斗设置弹窗/关卡页：2026-11-28 补登记（#535，结算 ESC 后游戏自动
    # 重弹设置窗、取消后停在关卡页，都曾落 unknown 假失败）
    {"name": "快速战斗设置", "markers": (QUICK_BATTLE_DIALOG_TITLE,), "min_conf": 0.55,
     "detector": _quick_battle_dialog_hit, "exit": _scene_exit_quick_battle_dialog},
    {"name": "关卡页", "markers": STAGE_PAGE_MARKERS, "min_conf": 0.55,
     "detector": _stage_page_hit, "exit": _scene_exit_stage_page},
    {"name": "计划等级提升", "markers": LEVEL_UP_MARKERS, "min_conf": 0.55,
     "exact_only": True, "exit": _scene_exit_level_up},
    {"name": "定巡之礼", "markers": EVENT_DIALOG_MARKERS, "min_conf": 0.55, "exit": _scene_exit_event_dialog},
    {"name": "茶憩摘要", "markers": TEA_SUMMARY_MARKERS, "min_conf": 0.55, "exit": _scene_exit_tea_summary},
    {"name": "关注特写", "markers": FOCUS_MODE_MARKERS, "min_conf": 0.55, "exit": _scene_exit_focus},
    {"name": "休息室", "markers": REST_ROOM_MARKERS, "min_conf": 0.55, "exit": _scene_exit_rest_room},
    {"name": "烙痕详情", "markers": MEMORY_DETAIL_MARKERS, "min_conf": 0.55, "exit": _scene_exit_memory_detail},
    {"name": "烙痕列表", "markers": MEMORY_LIST_MARKERS, "min_conf": 0.55, "exit": _scene_exit_memory_list},
    {"name": "茶憩房间", "markers": TEA_ROOM_REGISTRY_MARKERS, "min_conf": 0.55, "exit": _scene_exit_tea_room},
    {"name": "有猫零售", "markers": CAT_RETAIL_MARKERS, "min_conf": 0.55, "exit": _scene_exit_cat_retail},
    # 邮件/公告面板：2026-11-22 补登记（#447/#456 盲点误开，见 MAIL_PANEL_MARKERS）
    {"name": "邮件/公告面板", "markers": MAIL_PANEL_MARKERS, "min_conf": 0.55,
     "detector": _mail_panel_hit, "exit": _scene_exit_mail_panel},
    # 外勤作战中心：2026-11-27 补登记（#524，联合训练场侦察返回后漂到作战地图）
    {"name": "外勤作战中心", "markers": OUTER_COMBAT_MARKERS, "min_conf": 0.55,
     "detector": _outer_combat_hit, "exit": _scene_exit_outer_combat},
    # 拟合回归活动主页：2026-12-14 补登记（#810，拟合跑完点「返回」没走掉，
    # 遮罩点掉后底下仍是这页；12-01/12-02 同款现场已两次）
    {"name": "拟合回归主页", "markers": (FITTING_HOME_BUTTON,), "min_conf": 0.55,
     "detector": _fitting_home_hit, "exit": _scene_exit_fitting_home},
    # 好友页排最后：独有词多页少见，detector ≥2 闸在（2026-11-13 #282 取证驱动）
    {"name": "好友页", "markers": FRIEND_SCENE_MARKERS, "min_conf": 0.55,
     "detector": _friend_page_hit, "exit": _scene_exit_friend},
)




def _match_scene_rule(logger: logging.Logger, hwnd, results: List[Dict]):
    """按登记表顺序找第一个命中的场景，返回 (规则, 命中项)；都没有返回 (None, None)。"""
    for rule in SCENE_RULES:
        detector = rule.get("detector")
        if detector is not None:
            # 组合判据（如加载页 = logo + 百分比）自己决定要不要命中
            hit = detector(logger, hwnd, results)
            if hit:
                return rule, hit
            continue
        hit = _pick_result(
            logger, hwnd, results, rule["markers"],
            min_conf=rule.get("min_conf", SCENE_OCR_MIN_CONF),
            exact_only=bool(rule.get("exact_only", False)),
        )
        if hit:
            return rule, hit
    return None, None




def _record_unknown_scene(logger: logging.Logger, hwnd, context: str, detail: str) -> None:
    """认不出界面 / 反复退不出去时落证据（截图 + 当帧文字），同一上下文 10 分钟一次。

    这是"下次遇到新页面只要加一行登记"的前提：没有证据就只能靠猜。
    """
    key = context or "default"
    now = time.time()
    # 用 None 而不是 0.0 当"从未记录"哨兵：测试里 time.time 被换成从 0 起步的
    # 假时钟，`now - 0.0 < 600` 会把第一次记录也吞掉（真机上不会，但断言全瞎）。
    last = _SCENE_LOGGED.get(key)
    if last is not None and now - last < _SCENE_LOG_INTERVAL_SEC:
        return
    _SCENE_LOGGED[key] = now
    _record_step_failure(logger, hwnd, f"场景恢复:{key}", detail)




def _scene_failure_detail(
    last_scene: str, last_unmatched_texts: str, last_acted: bool = False
) -> str:
    """恢复收尾的取证文案：不让上一轮的场景名冒充当帧结论。

    抽成纯函数便于用真实当帧 OCR 文本回归（2026-11-10 10:00:32 事故）。
    `last_acted` 区分「加载过场」的两种结局：等待超时返回 False（文案说
    仍在加载）和加载完成后轮次恰好耗尽——后者不该说成 60s 超时
    （2026-11-12 10:14 #279 实锤：实际 3s 就加载完了）。
    """
    if last_unmatched_texts:
        return (
            f"最后识别到「{last_scene}」，收尾时画面已变成未登记界面；"
            f"当帧文字: {last_unmatched_texts[:200]}"
        )
    if last_scene == "加载过场" and not last_acted:
        return f"加载过场等待 {LOADING_WAIT_TIMEOUT_SEC:.0f}s 后仍在加载，未强行点击"
    return f"场景「{last_scene}」反复退出失败，仍无法回到任务面板/主界面"




def recover_scene(
    logger: logging.Logger,
    hwnd,
    stop_check=None,
    context: str = "",
    rounds: int = SCENE_RECOVERY_ROUNDS,
    results: Optional[List[Dict]] = None,
) -> Tuple[str, bool]:
    """匹配当前场景并执行它的专属退出流程。

    返回 (状态, 是否做过动作)：
    - "panel"：日常任务列表在屏；
    - "main"：主界面；
    - "scene:<名称>"：命中过已知场景（可能仍没退出去，调用方按 acted 决定是否复检）；
    - "unknown"：连续几轮认不出任何已知场景（已落证据，调用方走自己的兜底）。

    `results` 让调用方把已经取到的一轮 OCR 传进来复用，避免重复截屏。
    """
    acted_any = False
    last_scene = ""
    last_acted = False
    unknown_streak = 0
    last_unmatched_texts = ""
    cached = results
    for _ in range(max(1, int(rounds))):
        if _stopped(stop_check):
            break
        current = cached if cached is not None else _scene_results(logger, hwnd)
        cached = None  # 只有调用方传进来的第一轮能复用，之后必须重新截屏
        if _pick_result(logger, hwnd, current, TASK_LIST_CORE_MARKERS, min_conf=0.55):
            return ("panel", acted_any)
        is_main, _ = detect_baijing_main_ui(logger, hwnd, budget_sec=1.5)
        if is_main:
            return ("main", acted_any)
        rule, _hit = _match_scene_rule(logger, hwnd, current)
        if rule is None:
            unknown_streak += 1
            last_unmatched_texts = "｜".join(
                str(r.get("text") or "") for r in (current or [])[:12]
            )
            if unknown_streak >= SCENE_UNKNOWN_ROUNDS:
                texts = last_unmatched_texts
                _record_unknown_scene(
                    logger, hwnd, context or "未知场景",
                    f"未匹配任何已知场景，需要补登记；当帧文字: {texts[:200]}",
                )
                return ("unknown", acted_any)
            continue
        last_unmatched_texts = ""
        last_scene = str(rule["name"])
        logger.info('[白荆回廊·日常] 识别到场景「%s」，执行专属退出', last_scene)
        try:
            acted = bool(rule["exit"](logger, hwnd, current, stop_check=stop_check))
        except Exception as exc:
            logger.warning('[白荆回廊·日常] 场景「%s」退出流程异常: %s', last_scene, exc)
            acted = False
        acted_any = acted_any or acted
        last_acted = acted
        if not acted:
            unknown_streak += 1
            if unknown_streak >= SCENE_UNKNOWN_ROUNDS:
                break
        if not _sleep(0.4, stop_check):
            break
    if last_scene:
        # 轮次耗尽 ≠ 失败：收尾当帧若已漂到面板/主界面/另一张登记表内场景，
        # 说明每轮退出都在推进、只是预算烧完，落失败证据只会制造假案
        # （2026-11-12 10:14 #279 实锤：茶憩房间→关注特写→休息室→加载过场
        # 四轮全部成功，烧光 rounds 后恰逢定巡之礼弹出，被落成「仍在加载」
        # 假失败，3 秒后调用方重试就把它领掉了）。只有仍卡在 last_scene 同名
        # 规则上（真·退不出去）或画面未登记时才落证据。
        fresh = _scene_results(logger, hwnd)
        if _pick_result(logger, hwnd, fresh, TASK_LIST_CORE_MARKERS, min_conf=0.55):
            return ("panel", acted_any)
        if detect_baijing_main_ui(logger, hwnd, budget_sec=1.5)[0]:
            return ("main", acted_any)
        rule_now, _hit_now = _match_scene_rule(logger, hwnd, fresh)
        if rule_now is not None and rule_now["name"] != last_scene:
            logger.info(
                '[白荆回廊·日常] 恢复轮次耗尽，当帧已是登记表内场景「%s」，交回调用方继续下一轮恢复', rule_now['name']
            )
            return (f"scene:{last_scene}", acted_any)
        # 轮次耗尽时画面常已不是 last_scene（2026-11-10 10:00:32：最后识别到
        # 「休息室」，点确认后游戏切进加载过场，取证截图也是 98% 加载页），
        # 拿旧场景名配当帧截图会报出「对着加载页说休息室反复退出失败」。
        detail = _scene_failure_detail(
            last_scene, last_unmatched_texts, last_acted=last_acted
        )
        _record_unknown_scene(logger, hwnd, context or f"场景{last_scene}", detail)
        return (f"scene:{last_scene}", acted_any)
    return ("unknown", acted_any)




def _ensure_main_ui(
    logger: logging.Logger,
    hwnd,
    stop_check=None,
    attempts: Optional[int] = None,
) -> bool:
    """确认/恢复到主界面（文件头规划的步骤 1，2026-10-22 补实现）。

    循环：检测主界面 → 不在则先 _dismiss_overlay 消遮挡（「点击屏幕继续」类，
    否则关闭按钮被盖住点不到）→ 点「关闭」（OCR 优先 + 模板兜底）→ ESC → 再检测。
    成功即 True；attempts 轮（默认 MAX_CLOSE_ATTEMPTS）后仍不在返回 False。

    OCR「关闭」必须排除引导气泡「点击按钮或空白区域关闭」——2026-10-21 实锤：
    该气泡 conf 0.89 截胡真关闭按钮，点它无效，白烧 3 轮 attempt 后
    close_task_list 判失败，连带俱乐部/零售免费礼包被整体跳过。
    """
    max_attempts = attempts if attempts is not None else MAX_CLOSE_ATTEMPTS
    for attempt in range(1, max_attempts + 1):
        if _stopped(stop_check):
            return False
        hwnd = _ensure_window(logger, hwnd)
        if not hwnd:
            return False
        ok, _ = detect_baijing_main_ui(logger, hwnd, budget_sec=2.0)
        if ok:
            logger.info("[白荆回廊·日常] 已回到主界面")
            return True
        # 场景登记表：ESC 无效的界面（休息室/关注特写）必须走各自的退出流程
        state, acted = recover_scene(logger, hwnd, stop_check=stop_check, context="恢复主界面")
        if state == "main":
            logger.info("[白荆回廊·日常] 已回到主界面")
            return True
        if acted:
            continue
        _dismiss_overlay(logger, hwnd)
        # 关闭按钮（OCR 带引导文字黑名单 → 模板兜底）
        hit = _ocr_best_match(
            logger, ("关闭",), hwnd, min_conf=0.6, exclude=("点击按钮", "空白区域")
        )
        if hit:
            _pyautogui_click_guarded(*hit["center"])
            logger.info('[白荆回廊·日常] 点击「关闭」@ %s', hit['center'])
            if not _sleep(1.2, stop_check):
                return False
            continue
        center = _template_center(logger, hwnd, str(TEMPLATES_DIR / "白荆回廊-关闭.png"), threshold=0.85)
        if center:
            _pyautogui_click_guarded(center[0], center[1])
            logger.info('[白荆回廊·日常] 点击「关闭」按钮 @ %s', center)
            if not _sleep(1.2, stop_check):
                return False
            continue
        # ESC 收尾
        _focus_game_window(logger, hwnd)
        pyautogui.press("escape")
        logger.info('[白荆回廊·日常] 按 ESC 关闭当前界面 (#%s/%s)', attempt, max_attempts)
        if not _sleep(1.5, stop_check):
            return False
    ok, _ = detect_baijing_main_ui(logger, hwnd, budget_sec=2.0)
    if ok:
        logger.info("[白荆回廊·日常] 已回到主界面")
    else:
        logger.warning("[白荆回廊·日常] 多次尝试后仍未确认回到主界面")
    return ok


