"""逆水寒手游：战令（琳琅战令）每日领取（2026-12-12 接入）。

用户口径（2026-12-12 六张实机截图，1920x1080）：

    主世界 ─F4→ 战令页 ─「任务」页签→ 一键领取 ─「琳琅奖励」页签→ 一键领取
           ─ESC→ 主世界（领完战令）

页面模型（六张截图逐张过 onnxocr v6，下列锚点置信度都是 1.00）：

- **主世界**：HUD 锚点 `承影·弓Z / 上马 / 冲刺左Shift / 99(28)级`，判定复用
  `nshm_launcher.detect_stage`（≥2 个锚点）。顶栏图标下方的「江湖指引 / 呼吸 /
  战令 / 寻珍 / 商城」小字在这帧里**一个都没读出来**——所以入口只能走热键，
  不能指望 OCR 点图标；OCR 点「战令」只留作兜底，且仅在真读到时才点。
  快捷键标签贴在各自图标的左上角：F3=江湖指引、F2=呼吸、**F4=战令**、F5=商城。
- **战令页外壳**（两个页签共有）：`金玉馈 / 琳琅战令 / 月卡 / 琳琅别册 /
  琳琅奖励 / 任务 / 购买等级`。两个页签标题**常驻**，被选中的那个只是发光，
  OCR 分不出谁被选中——当前页签只能靠页面内容判：
  · 任务页：`本周 / 赛季 / 任务进度N轮 / 今日青崖书推荐任务奖励获取数：2/5`；
  · 琳琅奖励页：`本期结束倒计时 / 琳琅进阶 / 基础 / 进阶`。
- **「一键领取」领完后按钮直接消失**（第 4 张帧任务行全变「前往」、右下无按钮），
  这就是「领完」的判据。任务页它在右下 (1657,926)，琳琅奖励页在右下
  (1690,881)——后者只在有可领等级奖励时才出现（升级前那帧只有「琳琅进阶」）。
  行内的 `领取3轮 / 领取12轮` 是逐条领取，不含「一键」，精确匹配不会误点。
- **领取后会叠两层**：`恭喜获得 … 点击空白处关闭界面`（模态，背景压暗）与
  `琳琅等级提升`（居中横幅，底下的页面文字仍读得到）。不清掉就点不到按钮。
- **页面还可能被「提示」确认框挡住**：`提示 / 您的邮箱邮件积压过多，请尽快处理 /
  空格 / 确定`（2026-12-13 16:54 实机 #783 截图），它盖在战令页上时点页签/按钮
  全部无效。按第三种遮罩处理：点它自己的「确定」关掉再继续（不点空白、不按 ESC）。

口径（沿用 docs/conventions/06-robustness.md 的既有约定）：

- **只认到达态，不认点击动作**：每次点击之后都要在后续帧里看到目标页面特征，
  看不到就按未达成收口，绝不「点了就算」。
- **点空白只在看到遮罩文字时发生**：「恭喜获得」自带「点击空白处关闭界面」提示，
  属于「点空白推进结算」一类；升级横幅先等它自己淡出，不消失才点一次空白。
  空白点取窗口左下 (0.33w, 0.93h)——两个页签这一格都是背景（左侧卷轴/立绘下方、
  页脚文案左边），即使遮罩恰好在扫描与点击之间自己关掉，也点不到任何按钮。
- **ESC 只在明确看到战令页外壳时才按**：主世界里按 ESC 会打开系统菜单，而退页
  动画 / 黑屏过渡的那几帧 OCR 什么都读不出来——那时实际可能已经在主世界，盲按
  一下就把自己关进菜单。判不出页面就只重扫，连续几帧都判不出才失败。回主世界
  要 HUD 锚点连续 2 帧命中才算到。
- **不在过渡帧上动作**：开页、切页签都要双帧确认 / 等标题读出来再点；领取途中
  偶有一帧读不全页面特征不算漂走。单帧命中就动作是实机动画下最常见的误判来源。
- 失败一律落 `flow_failures`（截图 + 当帧 OCR + 已领次数），趁窗口还在的时候。
- 所有等待都可被 stop_check 打断、每轮打任务心跳、窗口连续不可用即止损。

权限：壳与本体都是提权进程，非管理员时点击/按键被 UIPI 静默吞掉，入口先查
`IsUserAnAdmin`，不满足直接诚实失败、零输入。

接线：`apps.Nshm.post_launch_ingame_flow="nshm"` 时由 automation_controller 在
`nshm_launcher.ensure_game_main` 进主世界之后调用 `claim_battle_pass`，结论以本流程
的到达态为准。本模块不负责关游戏（收尾在控制器钩子里）。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import nshm_launcher as _launcher

LOGGER = logging.getLogger("GameAutomation")
LOG_PREFIX = "[逆水寒·战令]"
# flow_failures 里的 flow_key：GUI「最近失败记录」与 tools/flow_failure_report.py 按它聚合
FLOW_KEY = "NSHM_BATTLE_PASS"

# ── 页面 / 遮罩 ────────────────────────────────────────────────────────────
PAGE_MAIN = "main"                  # 主世界（HUD）
# 系统菜单：主世界里按 ESC 开出的功能宫格，压在主世界 HUD 上面。等级行照样读得到，
# 必须与主世界分开认——它开着时 F4 被吃掉，「已回主世界」也不能算数。
PAGE_ESC_MENU = "esc_menu"
PAGE_PASS_TASKS = "pass_tasks"      # 战令·任务页签
PAGE_PASS_REWARD = "pass_reward"    # 战令·琳琅奖励页签
PAGE_PASS_OTHER = "pass_other"      # 战令页外壳在，但两个页签的特征都不占优
PAGE_UNKNOWN = "unknown"

OVERLAY_NONE = ""
OVERLAY_REWARD = "reward_popup"     # 「恭喜获得」模态
OVERLAY_LEVELUP = "levelup"         # 「琳琅等级提升」横幅
OVERLAY_NOTICE = "notice_popup"     # 「提示 + 确定」确认框（邮箱积压等）

PASS_PAGES = (PAGE_PASS_TASKS, PAGE_PASS_REWARD, PAGE_PASS_OTHER)

PAGE_LABELS = {
    PAGE_MAIN: "主世界",
    PAGE_ESC_MENU: "主界面菜单（系统菜单）",
    PAGE_PASS_TASKS: "战令·任务页",
    PAGE_PASS_REWARD: "战令·琳琅奖励页",
    PAGE_PASS_OTHER: "战令·其它页签",
    PAGE_UNKNOWN: "未知页面",
}
OVERLAY_LABELS = {
    OVERLAY_REWARD: "「恭喜获得」弹窗",
    OVERLAY_LEVELUP: "「琳琅等级提升」横幅",
    OVERLAY_NOTICE: "「提示」确认框",
}

# 战令页外壳：两个锚点双证据，或其一 + 任一页签内容特征（见 detect_page）
PASS_SHELL_ANCHORS = ("琳琅别册", "琳琅战令")
# 页签判据：数命中个数，多者为当前页签（同时出现 = 过渡帧，判其它页签不贸然点）
TASKS_PAGE_ANCHORS = ("本周", "赛季", "任务进度", "奖励获取数")
REWARD_PAGE_ANCHORS = ("倒计时", "琳琅进阶")
# 遮罩优先于页面判定：横幅压在页面上时，底下的页签特征照样读得到
REWARD_OVERLAY_ANCHORS = ("恭喜获得", "点击空白")
LEVELUP_OVERLAY_ANCHORS = ("琳琅等级提升",)
# 「提示 + 确定」确认框：2026-12-13 16:54 实机，邮箱积压提示挡住战令页，
# 点「任务」页签 3 次全被弹窗吃掉（flow_failures #783 截图）。
NOTICE_TITLE = "提示"
NOTICE_CONFIRM = "确定"
# 正文只认邮箱积压这组强特征（OCR 可能把一行拆开，给三个片段）；不认「请尽快处理」
# 这类通用词，避免对别的「提示 + 确定」弹窗盲点确定。
NOTICE_BODY_ANCHORS = ("邮箱邮件积压", "邮箱邮件", "邮件积压")

# ── 文字目标（全部精确匹配，4 字标签容忍 OCR 认错 1 个字）─────────────────
PASS_KEY = "f4"
ENTRY_LABEL = "战令"          # 主世界顶栏图标下的小字（兜底入口）
CLAIM_TEXT = "一键领取"
TAB_LABELS = {PAGE_PASS_TASKS: "任务", PAGE_PASS_REWARD: "琳琅奖励"}
# 任务页页脚「今日青崖书推荐任务奖励获取数：2/5」——分子追平分母 = 今日推荐奖励
# 已达上限，此时「一键领取」可能还挂着但点了也没东西可领
DAILY_CAP_RE = re.compile(r"获取数[：:](\d+)/(\d+)")
# 同一行的「周经验上限33200/35000」：满了以后任务奖励不再产出琳琅经验
WEEKLY_EXP_RE = re.compile(r"周经验上限[：:]?(\d+)/(\d+)")

# ── 几何（窗口比例，只用来划语义边界，不用来定点击点）────────────────────
# 页签标题在顶栏；主世界顶栏图标文字在右上角条带；「一键领取」在面板底部
TAB_LABEL_MAX_Y_FRAC = 0.25
ENTRY_LABEL_MAX_Y_FRAC = 0.12
ENTRY_LABEL_MIN_X_FRAC = 0.55
CLAIM_MIN_Y_FRAC = 0.70
# 点空白关遮罩的位置：窗口左下角背景格（见模块 docstring）
BLANK_CLICK_FRAC = (0.33, 0.93)

# ── 节奏与熔断 ────────────────────────────────────────────────────────────
DEFAULT_TIMEOUT_SEC = 180.0
MIN_TIMEOUT_SEC = 20.0
# 低于任务心跳看门狗默认 600s；本模块每个等待循环都打心跳，正常不会贴到它
MAX_TIMEOUT_SEC = 540.0
POLL_SEC = 1.0
PRECHECK_WAIT_SEC = 10.0
OPEN_ATTEMPTS = 3
# F4 是 toggle：开页动画实测可超过 8s（2026-12-13 17:02/17:05/17:18），
# 窗口给足再判「F4 被吞」，避免重按把刚渲染出来的面板关掉
OPEN_WAIT_SEC = 12.0
TAB_CLICK_LIMIT = 3
TAB_WAIT_SEC = 6.0
# 单个页签最多点几次「一键领取」：正常 1~2 次，再多是界面没按预期走
CLAIM_LIMIT = 6
# 点完「一键领取」等反馈（弹层 / 按钮消失）的时间；连续两次没反馈就停手
REACTION_WAIT_SEC = 5.0
NO_PROGRESS_LIMIT = 2
# 领取途中连续几帧不在目标页签才算页面真的漂走（动效里偶有一帧读不全特征）
OFF_TAB_LIMIT = 3
# 遮罩处理总次数上限：防「关掉又弹」死循环
OVERLAY_LIMIT = 8
LEVELUP_WAIT_SEC = 10.0
POPUP_WAIT_SEC = 6.0
ESC_ATTEMPTS = 4
MAIN_WAIT_SEC = 8.0
MAIN_CONFIRM_FRAMES = 2
# 回主世界时：看到主世界单帧却凑不齐双帧 / 连续判不出页面，各容忍几次再失败
MAIN_SHAKY_LIMIT = 3
UNKNOWN_PAGE_LIMIT = 5
WINDOW_DEAD_ABORT_STREAK = 3

STOP_MSG = "用户已请求停止"


# ---------------------------------------------------------------------------
# 纯函数：页面判定 / 找点
# ---------------------------------------------------------------------------


def detect_page(items: Sequence[Dict[str, Any]]) -> Tuple[str, str]:
    """OCR 条目 → (页面, 遮罩)。纯函数，便于用实机帧回归。

    判定顺序按证据强度：遮罩 > 战令页外壳（再分页签）> 主世界 HUD > 未知。
    证据口径沿用 `tests/suite_page_judgement_policy.py` 的强制规范——不凭单个词判页：

    - 战令页外壳：`琳琅别册` + `琳琅战令` **双证据**；或其中之一 **加上**任一页签的
      内容特征（过渡帧/OCR 漏读时的兜底）。只有「琳琅战令」四个字不算——主世界
      聊天/活动气泡里也可能出现它。
    - 页签：两个页签标题常驻，只能比页签特征的命中个数（任务页 本周/赛季/任务进度/
      奖励获取数，琳琅奖励页 倒计时/琳琅进阶），多者为当前页；打平说明是过渡帧或
      开在「月卡」页签，判 PAGE_PASS_OTHER——不认就重点页签，不贸然点按钮。
    - 「提示 + 确定」确认框：标题/按钮 + 正文含邮箱积压特征才认（2026-12-13 16:54
      实机 #783），不对任意提示弹窗盲点确定——那可能是在确认购买/退出。
    - 主世界：HUD 锚点 ≥2（`nshm_launcher.detect_stage`，与登录接管同源）。系统菜单
      压在主世界 HUD 上、等级行照样读得到，所以**先排除菜单**（`nshm_launcher.is_esc_menu`：
      专属词 自断经脉/脱卡/扭蛋机/抽奶茶券 ≥2 或宫格标签 ≥6）再判主世界——2026-12-20
      实机 #949：菜单帧被判「未知页面」，前置检查干等 10s 判「起点不对」。
    """
    joined = "\n".join(_launcher._stage_texts(items))
    overlay = OVERLAY_NONE
    if any(anchor in joined for anchor in REWARD_OVERLAY_ANCHORS):
        overlay = OVERLAY_REWARD
    elif any(anchor in joined for anchor in LEVELUP_OVERLAY_ANCHORS):
        overlay = OVERLAY_LEVELUP
    elif (
        NOTICE_TITLE in joined
        and NOTICE_CONFIRM in joined
        and any(anchor in joined for anchor in NOTICE_BODY_ANCHORS)
    ):
        # 通用「提示 + 确定」确认框（邮箱积压等）。只认带正文证据的，
        # 不对任意「提示」弹窗盲点确定——那可能是在确认购买/退出。
        overlay = OVERLAY_NOTICE
    if not joined:
        return PAGE_UNKNOWN, overlay
    shell_hits = sum(1 for anchor in PASS_SHELL_ANCHORS if anchor in joined)
    task_hits = sum(1 for anchor in TASKS_PAGE_ANCHORS if anchor in joined)
    reward_hits = sum(1 for anchor in REWARD_PAGE_ANCHORS if anchor in joined)
    if shell_hits >= len(PASS_SHELL_ANCHORS) or (shell_hits and (task_hits or reward_hits)):
        if task_hits > reward_hits:
            return PAGE_PASS_TASKS, overlay
        if reward_hits > task_hits:
            return PAGE_PASS_REWARD, overlay
        return PAGE_PASS_OTHER, overlay
    if _launcher.is_esc_menu(_launcher._stage_texts(items)):
        return PAGE_ESC_MENU, overlay
    if _launcher.detect_stage(items) == _launcher.STAGE_MAIN:
        return PAGE_MAIN, overlay
    return PAGE_UNKNOWN, overlay


def find_label(
    items: Sequence[Dict[str, Any]],
    target: str,
    *,
    min_y: int = 0,
    max_y: Optional[int] = None,
    min_x: int = 0,
    max_x: Optional[int] = None,
) -> Optional[Tuple[int, int]]:
    """在 OCR 条目里找文字目标，返回窗口局部坐标；找不到返回 None。

    精确匹配（沿用 nshm_launcher._text_matches 的 4 字单字容错）：「任务」不能
    用子串，页面上的「任务进度12轮」也含它；「一键领取」同理要避开行内的
    「领取3轮」。边界参数是语义边界（页签在顶栏、按钮在底部），不是定位手段——
    同名候选之间取置信度最高的。
    """
    target_norm = _launcher._norm_text(target)
    if not target_norm:
        return None
    best: Optional[Dict[str, Any]] = None
    for item in items or []:
        point = item.get("point")
        if not point or len(point) < 2:
            continue
        x, y = int(point[0]), int(point[1])
        if y < min_y or (max_y is not None and y > max_y):
            continue
        if x < min_x or (max_x is not None and x > max_x):
            continue
        norm = str(item.get("norm") or _launcher._norm_text(item.get("text")))
        if not _launcher._text_matches(norm, target_norm):
            continue
        if best is None or float(item.get("conf", 0.0)) > float(best.get("conf", 0.0)):
            best = item
    if best is None:
        return None
    return int(best["point"][0]), int(best["point"][1])


def daily_reward_progress(items: Sequence[Dict[str, Any]]) -> Optional[Tuple[int, int]]:
    """任务页页脚「今日青崖书推荐任务奖励获取数：N/M」→ (已领数, 上限)；读不到返回 None。

    N=0 是「今天一条都还没领到」——日课没跑时推荐任务本身没完成，这个按钮就挂着
    不做事（2026-12-13 实机取证：日课未启用 → 0/5，点两次零反馈）。调用方拿它区分
    「没货可领的空态」与「有货却点不动」两种零反馈。
    """
    for text in _launcher._stage_texts(items):
        match = DAILY_CAP_RE.search(text)
        if match:
            return int(match.group(1)), int(match.group(2))
    return None


def daily_cap_reached(items: Sequence[Dict[str, Any]]) -> bool:
    """任务页页脚「奖励获取数：N/N」是否已满（分子 ≥ 分母且分母 > 0）。"""
    progress = daily_reward_progress(items)
    if not progress:
        return False
    done, total = progress
    return total > 0 and done >= total


def weekly_exp_capped(items: Sequence[Dict[str, Any]]) -> bool:
    """页脚「周经验上限 N/M」是否已满（分子 ≥ 分母且分母 > 0）。

    满了以后战令任务奖励不再产出琳琅经验，游戏对「一键领取」不响应
    （2026-12-13 用户口径：「周经验满了当然领不了了」）。这是零反馈时判
    「没货可领」的主判据，不只是说明文案。
    """
    for text in _launcher._stage_texts(items):
        match = WEEKLY_EXP_RE.search(text)
        if match and int(match.group(2)) > 0 and int(match.group(1)) >= int(match.group(2)):
            return True
    return False


# ---------------------------------------------------------------------------
# 真机交互层（套件里全部打桩，绝不真动鼠标/键盘）
# ---------------------------------------------------------------------------


def _is_admin() -> bool:
    return _launcher.is_admin()


def _find_game_window() -> int:
    return _launcher.find_game_window()


def _window_size(hwnd: int) -> Tuple[int, int]:
    return _launcher.window_size(hwnd)


def _window_usable(hwnd: int) -> bool:
    """窗口当前能否取到有效画面（句柄失效 / 最小化 / 零尺寸 → False）。"""
    try:
        from .foreground_flow_runner import _window_available_for_ocr

        return bool(hwnd) and bool(_window_available_for_ocr(hwnd))
    except Exception as exc:  # noqa: BLE001 - 判不了就按不可用，宁可止损不盲点
        LOGGER.debug("%s 窗口可用性判定异常: %s", LOG_PREFIX, exc)
        return False


def _beat() -> None:
    """任务线程心跳：execute_task 把 watchdog.beat 挂在 thread-local，长等待每轮续命。"""
    try:
        from .foreground_flow_runner import _heartbeat_beat

        _heartbeat_beat()
    except Exception as exc:  # noqa: BLE001 - 心跳是附属品，缺依赖不影响主流程
        LOGGER.debug("%s 心跳异常（忽略）: %s", LOG_PREFIX, exc)


def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    try:
        from .foreground_flow_runner import _stop_requested

        return bool(_stop_requested(stop_check))
    except Exception as exc:  # noqa: BLE001
        LOGGER.debug("%s 停止标志判定异常: %s", LOG_PREFIX, exc)
        return False


def _sleep(seconds: float, stop_check: Optional[Callable[[], bool]] = None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。"""
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


def _scan(logger: logging.Logger, hwnd: int) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """整窗 OCR 一帧 → (页面判定用的条目, 原始结果)。

    先 OCR 再取窗口矩形：最小化窗口的矩形是 (-32000,-32000) 占位值，若先查矩形
    就提前返回，`ocr_window_content` 里的 SW_RESTORE 永远轮不到；先调 OCR 它才有
    机会把窗口还原，还原后矩形自然有效。原始结果留给失败取证（record_failure
    的标注图要 box/center）；窗口不可用、OCR 异常都按空帧返回——不抛异常、不回退
    全屏（ocr_window_content 已守住死窗口铁律）。
    """
    try:
        from .ocr_click_tester import ocr_window_content

        raw = list(ocr_window_content(logger, hwnd=hwnd) or [])
        rect = _window_rect(hwnd)
        if not rect:
            return [], raw
        return _launcher.items_from_results(raw, rect[0], rect[1]), raw
    except Exception as exc:  # noqa: BLE001 - OCR 属可重试环节，空帧交给等待逻辑
        logger.debug("%s 窗口 OCR 扫描失败: %s", LOG_PREFIX, exc)
        return [], []


def _window_rect(hwnd: int):
    try:
        from .foreground_flow_runner import _window_rect

        return _window_rect(hwnd)
    except Exception as exc:  # noqa: BLE001
        LOGGER.debug("%s 取窗口矩形异常: %s", LOG_PREFIX, exc)
        return None


def _foreground_ok(hwnd: int) -> bool:
    """游戏窗口（或它的同进程弹窗）是否在前台。

    按键只发给前台窗口：F4 / ESC 落进别的程序就是事故（IDE 的 F4 是运行/调试、
    ESC 会关掉用户的对话框）。点击路径有 `_foreground_click_block_reason` 硬闸，
    按键没有，这里补上同口径的前置检查。
    """
    try:
        import win32gui

        from .foreground_flow_runner import _same_process_window

        fg = win32gui.GetForegroundWindow()
    except Exception as exc:  # noqa: BLE001 - 判不了前台就不发键
        LOGGER.debug("%s 前台判定异常: %s", LOG_PREFIX, exc)
        return False
    return not fg or fg == hwnd or bool(_same_process_window(fg, hwnd))


def _press(logger: logging.Logger, hwnd: int, key: str) -> bool:
    """向游戏窗口发扫描码按键；返回是否真的发出（前台不是游戏时拒绝发送）。"""
    try:
        from .foreground_flow_runner import _focus_window, press_key_scancode

        _focus_window(hwnd)
        if not _foreground_ok(hwnd):
            time.sleep(0.3)
            _focus_window(hwnd)
            if not _foreground_ok(hwnd):
                return False
        press_key_scancode(key)
        return True
    except Exception as exc:  # noqa: BLE001 - 输入层异常按未发出处理
        logger.warning("%s 按键 %s 失败: %s", LOG_PREFIX, key, exc)
        return False


def _click(logger: logging.Logger, hwnd: int, point: Tuple[int, int]) -> bool:
    """点击窗口局部坐标；返回是否真的发出（前台闸拦下时为 False）。"""
    return _launcher.click_at(logger, hwnd, point)


def _record_failure(run: "_Run", step: str, error: str) -> None:
    """失败取证：截图 + 当帧 OCR + 已领次数落 flow_failures（永不抛异常）。

    控制器钩子路径不经过 run_flow，没有别的地方替本流程取证；窗口下一秒就要
    被收尾杀掉，证据必须在这里落。测试进程由 record_failure 自己跳过。
    """
    try:
        from .flow_diagnostics import record_failure

        record_failure(
            run.logger,
            flow_key=FLOW_KEY,
            step=step,
            error=error,
            hwnd=run.hwnd,
            game_key="nshm",
            ocr_results=run.raw,
            extra={
                "kind": "ingame_flow",
                "claims": dict(run.claims),
                "page": detect_page(run.items)[0],
            },
        )
    except Exception as exc:  # noqa: BLE001 - 诊断自己炸了不能影响失败收口
        run.logger.debug("%s 记录失败诊断异常: %s", LOG_PREFIX, exc)


# ---------------------------------------------------------------------------
# 流程
# ---------------------------------------------------------------------------


@dataclass
class _Run:
    """一次战令领取的全部可变状态（窗口、预算、当帧、计数）。"""

    logger: logging.Logger
    hwnd: int
    stop_check: Optional[Callable[[], bool]]
    deadline: float
    width: int
    height: int
    timeout: float
    items: List[Dict[str, Any]] = field(default_factory=list)
    raw: List[Dict[str, Any]] = field(default_factory=list)
    claims: Dict[str, int] = field(default_factory=lambda: {PAGE_PASS_TASKS: 0, PAGE_PASS_REWARD: 0})
    # 判定为「按钮在但没货可领」的页签 → 点了几下：算点击次数，但不算领到东西，
    # 汇总时从 claims 里扣掉（否则「空点两次」会被写成「战令领取完成」）。
    inert: Dict[str, int] = field(default_factory=dict)
    overlays: int = 0
    dead_streak: int = 0
    aborted: str = ""

    # ── 基础：停止 / 心跳 / 扫描 / 等待 ──────────────────────────────────
    def stopped(self) -> bool:
        return _stopped(self.stop_check)

    def halted(self) -> bool:
        """用户停止或窗口已不可用：此后不再发任何输入。"""
        return self.stopped() or bool(self.aborted)

    def expired(self) -> bool:
        """总预算是否已耗尽；耗尽即置 `aborted`（止损的唯一出口，返回是否已中止）。

        `scan` 与 `wait_for` 的到点判断都走这里：以前两处各查一次 `time.time()`，
        预算恰好落在两次检查之间时 aborted 没被置位，上层以为只是子等待到点，
        会再多按一次键（负载越高窗口越大）。
        """
        if not self.aborted and time.time() >= self.deadline:
            self.aborted = f"总预算 {int(self.timeout)}s 已耗尽"
            self.logger.error("%s %s", LOG_PREFIX, self.aborted)
        return bool(self.aborted)

    def scan(self) -> Tuple[str, str]:
        """扫一帧并记住当帧，返回 (页面, 遮罩)。窗口连续不可用 / 预算耗尽即止损。

        止损统一在这里置 `aborted`：各阶段循环只管业务，不用各自再查一遍窗口
        和总预算——漏查一处就是空转 OCR 的死循环。
        """
        _beat()
        if self.halted():
            return PAGE_UNKNOWN, OVERLAY_NONE
        if self.expired():
            return PAGE_UNKNOWN, OVERLAY_NONE
        if not _window_usable(self.hwnd):
            # 最小化的窗口 OCR 防护层会顺手 SW_RESTORE：先让它扫一帧，扫完仍不可用
            # 才计死窗（与 baijing_trial._window_unusable 同口径，最小化不误伤）
            self.items, self.raw = _scan(self.logger, self.hwnd)
            if _window_usable(self.hwnd):
                self.dead_streak = 0
                return detect_page(self.items)
            self.items, self.raw = [], []
            self.dead_streak += 1
            if self.dead_streak >= WINDOW_DEAD_ABORT_STREAK:
                self.aborted = f"游戏窗口连续 {self.dead_streak} 帧不可用（已关闭或已最小化）"
                self.logger.error("%s %s", LOG_PREFIX, self.aborted)
            return PAGE_UNKNOWN, OVERLAY_NONE
        self.dead_streak = 0
        self.items, self.raw = _scan(self.logger, self.hwnd)
        return detect_page(self.items)

    def wait_for(self, judge: Callable[[str, str], Any], seconds: float) -> Any:
        """轮询扫描直到 judge(页面, 遮罩) 返回非 None；超时 / 停止 / 止损返回 None。"""
        end = min(time.time() + max(0.0, float(seconds)), self.deadline)
        while True:
            page, overlay = self.scan()
            if self.halted():
                return None
            verdict = judge(page, overlay)
            if verdict is not None:
                return verdict
            if time.time() >= end:
                # 子等待到点：顺手确认是不是总预算也到了（到了就置止损，上层不再重试）
                self.expired()
                return None
            if not self.sleep(POLL_SEC):
                return None

    def wait_page(self, targets: Sequence[str], seconds: float) -> Optional[str]:
        """等页面连续 MAIN_CONFIRM_FRAMES 帧落在 targets 里（跳过开页/切页的过渡帧）。

        单帧命中就动作是实机动画下最常见的误判来源：开页第一帧往往只渲染出
        外壳文字，页签标题、按钮还没出来。返回命中的页面；超时 / 停止 / 止损
        返回 None。
        """
        frames = 0

        def judge(page: str, _overlay: str) -> Optional[str]:
            nonlocal frames
            frames = frames + 1 if page in targets else 0
            return page if frames >= MAIN_CONFIRM_FRAMES else None

        return self.wait_for(judge, seconds)

    def wait_main(self, seconds: float) -> bool:
        """等主世界 HUD 锚点连续 MAIN_CONFIRM_FRAMES 帧命中（单帧可能是过渡残影）。"""
        return self.wait_page((PAGE_MAIN,), seconds) is not None

    def sleep(self, seconds: float) -> bool:
        return not self.halted() and _sleep(seconds, self.stop_check) and not self.aborted

    # ── 输入 ────────────────────────────────────────────────────────────
    def press(self, key: str, reason: str) -> bool:
        ok = _press(self.logger, self.hwnd, key)
        if ok:
            self.logger.info("%s 已按 %s（%s）", LOG_PREFIX, key.upper(), reason)
        else:
            self.logger.error("%s 按键 %s 未发出：游戏窗口不在前台（%s）", LOG_PREFIX, key.upper(), reason)
        return ok

    def click(self, point: Tuple[int, int], reason: str) -> bool:
        ok = _click(self.logger, self.hwnd, point)
        if ok:
            self.logger.info("%s 已点击%s @ %s", LOG_PREFIX, reason, point)
        else:
            self.logger.error("%s 点击%s @ %s 被前台闸拦下（检查管理员/前台）", LOG_PREFIX, reason, point)
        return ok

    def click_blank(self, reason: str) -> bool:
        point = (int(self.width * BLANK_CLICK_FRAC[0]), int(self.height * BLANK_CLICK_FRAC[1]))
        return self.click(point, f"{reason}（窗口空白处）")

    # ── 收口 ────────────────────────────────────────────────────────────
    def fail(self, step: str, reason: str) -> Tuple[bool, str]:
        """失败收口：带上当前页面与当帧 OCR 摘要，并落失败取证。"""
        page = detect_page(self.items)[0]
        # reason 为空 = 没有具体原因，是止损（窗口不可用 / 预算耗尽）把流程掐停的，
        # 此时 self.aborted 里带着原因
        detail = "；".join(part for part in (reason, self.aborted) if part) or "未达成"
        full = (
            f"{detail}（当前页面：{PAGE_LABELS.get(page, page)}；"
            f"OCR: {_launcher._ocr_excerpt(self.items, 12)}）"
        )
        self.logger.error("%s 步骤「%s」失败: %s", LOG_PREFIX, step, full)
        _record_failure(self, step, full)
        return False, full

    def stop_or_fail(self, step: str, reason: str) -> Tuple[bool, str]:
        """阶段函数报错后的统一出口：用户停止不算失败（不落 flow_failures）。"""
        if self.stopped():
            self.logger.info(
                "%s %s，战令领取中止（已点「一键领取」：任务页 %d 次 / 琳琅奖励页 %d 次）",
                LOG_PREFIX, STOP_MSG, self.claims[PAGE_PASS_TASKS], self.claims[PAGE_PASS_REWARD],
            )
            return False, STOP_MSG
        return self.fail(step, reason)

    # ── 遮罩 ────────────────────────────────────────────────────────────
    def clear_overlays(self, kind: str) -> bool:
        """清掉调用方刚在当帧识别到的一层遮罩；返回 False = 清不掉或已中止。

        升级横幅是播片动画，先等它自己淡出，不消失才点一次空白；「恭喜获得」
        是模态弹窗，直接按它自己的提示点空白；「提示 + 确定」确认框（邮箱积压
        等）点它自己的「确定」——这一格点空白没用（空白在模态外），ESC 又会
        退出战令页。三者都只认「遮罩文字消失」。
        """
        self.overlays += 1
        label = OVERLAY_LABELS.get(kind, kind)
        if self.overlays > OVERLAY_LIMIT:
            self.logger.error("%s 遮罩已处理 %d 次仍在出现，停止点击", LOG_PREFIX, OVERLAY_LIMIT)
            return False

        def gone(_page: str, overlay: str) -> Optional[bool]:
            return True if overlay == OVERLAY_NONE else None

        if kind == OVERLAY_LEVELUP:
            self.logger.info("%s 出现%s，等它自行淡出", LOG_PREFIX, label)
            if self.wait_for(gone, LEVELUP_WAIT_SEC):
                return True
            if self.halted():
                return False
            self.logger.warning("%s %s %.0fs 内未自行消失，点一次空白", LOG_PREFIX, label, LEVELUP_WAIT_SEC)
        if kind == OVERLAY_NOTICE:
            point = find_label(self.items, NOTICE_CONFIRM)
            if not point:
                self.logger.warning(
                    "%s %s 上未定位到「%s」按钮", LOG_PREFIX, label, NOTICE_CONFIRM
                )
                return False
            if not self.click(point, f"关闭{label}"):
                return False
            if self.wait_for(gone, POPUP_WAIT_SEC):
                return True
            if not self.halted():
                self.logger.warning(
                    "%s 点「%s」后 %s 仍未消失", LOG_PREFIX, NOTICE_CONFIRM, label
                )
            return False
        if not self.click_blank(f"关闭{label}"):
            return False
        if self.wait_for(gone, POPUP_WAIT_SEC):
            return True
        if not self.halted():
            self.logger.warning("%s 点空白后 %s 仍未消失", LOG_PREFIX, label)
        return False

    # ── 阶段 1：打开战令 ────────────────────────────────────────────────
    def open_pass(self) -> Optional[str]:
        """主世界按 F4 打开战令页；返回 None = 已打开，否则是失败原因。

        F4 是 **toggle**：面板正在打开或已经打开时再按一次会把它关掉。2026-12-13
        17:02/17:05/17:18 实机里开页比旧的 8s 等待窗口慢，旧逻辑每 8s 重按一次，
        正好把刚渲染出来的面板关掉，直到第三次才碰巧留住——每轮白等约 30s。
        现在：等待窗口放到 12s；超时后先看当前页面，只有仍在主世界（F4 确实被吞）
        才重按；过渡/未知页面继续等，不在开页途中盲按 toggle。
        """

        for attempt in range(1, OPEN_ATTEMPTS + 1):
            if not self.press(PASS_KEY, f"打开战令，第 {attempt}/{OPEN_ATTEMPTS} 次"):
                return "游戏窗口不在前台，F4 未发出"
            if self.wait_page(PASS_PAGES, OPEN_WAIT_SEC):
                self.logger.info("%s 战令页已打开（页面：%s）", LOG_PREFIX, self._page_label())
                return None
            if self.halted():
                return ""
            page, _overlay = self.scan()
            if self.halted():
                return ""
            if page in PASS_PAGES:
                # 等待窗口刚过、面板才渲染出来：直接接着用，别再按一次关掉它
                self.logger.info("%s 战令页在等待窗口后出现，跳过重按 F4", LOG_PREFIX)
                return None
            if page != PAGE_MAIN:
                # 过渡帧 / 未知页面：面板可能正在打开，F4 再按会把 toggle 关掉，等它出来
                self.logger.info(
                    "%s 按 F4 后页面仍在过渡（%s），继续等而不重按",
                    LOG_PREFIX, PAGE_LABELS.get(page, page),
                )
                if self.wait_page(PASS_PAGES, OPEN_WAIT_SEC):
                    return None
                if self.halted():
                    return ""
                page, _overlay = self.scan()
                if page in PASS_PAGES:
                    return None
                if self.halted():
                    return ""
                return (
                    "按 F4 后出现的不是战令页"
                    f"（当前页面：{PAGE_LABELS.get(page, page)}）"
                )
            self.logger.warning(
                "%s 按 F4 后 %.0fs 内未出现战令页（第 %d/%d 次）",
                LOG_PREFIX, OPEN_WAIT_SEC, attempt, OPEN_ATTEMPTS,
            )
        # 最后一轮等完页面可能才出来：再等一轮双帧确认，确认不了才走兜底
        if self.wait_page(PASS_PAGES, OPEN_WAIT_SEC):
            return None
        if self.halted():
            return ""
        page = self._page_label()
        if page == PAGE_LABELS[PAGE_MAIN]:
            # 兜底：点主世界顶栏「战令」图标下的小字。实机帧里这排小字 OCR 读不到，
            # 所以只在真读到时才点——读不到就诚实失败，不按坐标猜。
            point = find_label(
                self.items,
                ENTRY_LABEL,
                max_y=int(self.height * ENTRY_LABEL_MAX_Y_FRAC),
                min_x=int(self.width * ENTRY_LABEL_MIN_X_FRAC),
            )
            if point and self.click(point, f"兜底：点顶栏「{ENTRY_LABEL}」图标"):
                if self.wait_page(PASS_PAGES, OPEN_WAIT_SEC):
                    return None
                if self.halted():
                    return ""
                return f"点击顶栏「{ENTRY_LABEL}」后仍未出现战令页"
            if not point:
                return f"按 F4 ×{OPEN_ATTEMPTS} 后未出现战令页，顶栏「{ENTRY_LABEL}」图标文字也未能定位"
            return f"顶栏「{ENTRY_LABEL}」点击被前台闸拦下"
        # F4 开出了别的页面：不往不认识的页面里点，带上截图交给上层收口
        return f"按 F4 后出现的不是战令页（当前页面：{page}）"

    # ── 阶段 2：切页签 ──────────────────────────────────────────────────
    def ensure_tab(self, tab: str) -> Optional[str]:
        """切到指定页签并看到该页特征；返回 None = 已在页签上，否则是失败原因。"""
        label = TAB_LABELS[tab]
        max_y = int(self.height * TAB_LABEL_MAX_Y_FRAC)
        clicks = 0

        def on_tab(page: str, _overlay: str) -> Optional[str]:
            return "ok" if page == tab else None

        def tab_label_ready(page: str, _overlay: str) -> Optional[str]:
            return "ok" if page in PASS_PAGES and find_label(self.items, label, max_y=max_y) else None

        while True:
            if self.halted():
                return ""
            page, overlay = self.scan()
            if page == tab:
                return None
            if page not in PASS_PAGES:
                return f"切「{label}」页签途中离开了战令页（当前页面：{PAGE_LABELS.get(page, page)}）"
            if overlay:
                if not self.clear_overlays(overlay):
                    return f"{OVERLAY_LABELS.get(overlay, overlay)}关不掉，无法切「{label}」页签"
                continue
            if clicks >= TAB_CLICK_LIMIT:
                return f"点「{label}」页签 {clicks} 次后仍不是该页"
            point = find_label(self.items, label, max_y=max_y)
            if not point:
                # 页签标题可能还在开页动画里没渲染出来 / 这一帧没读到：等一会儿再下结论
                if self.wait_for(tab_label_ready, TAB_WAIT_SEC):
                    continue   # 读到了，回循环头重新判页面再点
                return "" if self.halted() else f"战令页上未定位到「{label}」页签"
            if not self.click(point, f"「{label}」页签"):
                return f"「{label}」页签点击被前台闸拦下"
            clicks += 1
            if self.wait_for(on_tab, TAB_WAIT_SEC):
                return None
            if self.halted():
                return ""

    # ── 阶段 3：一键领取 ────────────────────────────────────────────────
    def claim_on(self, tab: str) -> Tuple[Optional[str], str]:
        """在当前页签反复点「一键领取」直到按钮消失。

        返回 (失败原因或 None, 说明)。「领完」只认按钮消失；点了没任何反馈
        （不出弹层、按钮也不走）连续两次就停手——分不清是点击被吞还是别的状态，
        宁可留证据也不空点。唯一的例外是页面上有「没货可领」的空态证据：
        周经验上限已满（任务奖励不再产出琳琅经验）或页脚获取数 0/M（日课没跑），
        按跳过收口而不是失败（见 `_inert_claim_reason`）。
        """
        label = PAGE_LABELS[tab]
        clicks = 0
        idle = 0
        off_tab = 0
        min_y = int(self.height * CLAIM_MIN_Y_FRAC)

        def reacted(page: str, overlay: str) -> Optional[str]:
            if overlay:
                return "overlay"
            if page == tab and not find_label(self.items, CLAIM_TEXT, min_y=min_y):
                return "gone"
            return None

        while True:
            if self.halted():
                return "", ""
            page, overlay = self.scan()
            if overlay:
                # 弹层本身就是上一次点击的反馈
                idle = 0
                if not self.clear_overlays(overlay):
                    return f"{OVERLAY_LABELS.get(overlay, overlay)}关不掉", ""
                continue
            if page != tab:
                # 领取动效里偶有一帧读不全页面特征：连续几帧都不在目标页才算真的漂走
                off_tab += 1
                if off_tab >= OFF_TAB_LIMIT:
                    return (
                        f"领取途中页面不在{label}（当前页面：{PAGE_LABELS.get(page, page)}）",
                        "",
                    )
                if not self.sleep(POLL_SEC):
                    return "", ""
                continue
            off_tab = 0
            button = find_label(self.items, CLAIM_TEXT, min_y=min_y)
            if not button:
                note = f"点了 {clicks} 次「一键领取」后按钮消失" if clicks else "没有「一键领取」（无可领取）"
                return None, note
            if tab == PAGE_PASS_TASKS and daily_cap_reached(self.items):
                return None, "今日推荐任务奖励获取数已达上限，「一键领取」仍在但未再点"
            if clicks >= CLAIM_LIMIT:
                return f"「一键领取」点了 {clicks} 次后按钮仍在", ""
            if idle >= NO_PROGRESS_LIMIT:
                inert = self._inert_claim_reason(tab)
                if inert:
                    return None, inert
                return f"「一键领取」连续 {idle} 次点击没有任何反馈，按钮仍在", ""
            if not self.click(button, f"{label}「{CLAIM_TEXT}」"):
                return f"{label}「{CLAIM_TEXT}」点击被前台闸拦下", ""
            clicks += 1
            self.claims[tab] = clicks
            if self.wait_for(reacted, REACTION_WAIT_SEC):
                idle = 0
            else:
                if self.halted():
                    return "", ""
                idle += 1

    def _inert_claim_reason(self, tab: str) -> str:
        """零反馈的容错判定：返回非空 = 判为「按钮在但没货可领」，按跳过收口。

        2026-12-13 实机（#786/#788/#791/#793）：周经验上限 35000/35000 已满，
        战令任务奖励不再产出琳琅经验，游戏对「一键领取」不响应（用户口径：
        「周经验满了当然领不了了」）；当天日课又没跑（`NSHM_DAILY` 还是
        `enabled:false`），页脚「今日青崖书推荐任务奖励获取数：0/5」。按旧的
        「两次没反馈就失败」口径，整条一条龙连坐失败：杀游戏 → 8s 后统一重试
        → 再失败一次，每轮白烧 3 分钟游戏启动。

        判据（都只在**连续两次零反馈之后**才用）：
        ① 「周经验上限 N/M」已满——本周经验到顶，任务奖励领不了（主判据，
           不依赖页脚获取数是否读得到）；
        ② 页脚「今日青崖书推荐任务奖励获取数 0/M」——日课没跑的空态。
        两条都不成立（页脚读不到、周经验也没满）时保守判失败——宁可留证据，
        不静默跳过。N>0 且周经验未满仍按原口径失败：那说明按钮该有货，点不动
        是真异常。
        """
        if tab != PAGE_PASS_TASKS:
            return ""
        progress = daily_reward_progress(self.items)
        capped = weekly_exp_capped(self.items)
        empty = bool(progress and progress[1] > 0 and progress[0] == 0)
        if not capped and not empty:
            return ""
        parts = [f"「一键领取」点了 {self.claims.get(tab, 0)} 次没有任何反馈"]
        if capped:
            parts.append("周经验上限已满（本周琳琅经验也已到上限，任务奖励领不了）")
        if progress:
            parts.append(
                f"页脚「今日青崖书推荐任务奖励获取数：{progress[0]}/{progress[1]}」"
                + ("说明今天还没有可领的推荐奖励" if empty else "")
            )
        parts.append("判为暂无可领并跳过该页签（日课没跑/周经验已满时属正常空态）")
        note = "，".join(parts)
        self.inert[tab] = self.claims.get(tab, 0)
        self.logger.warning("%s %s", LOG_PREFIX, note)
        return note

    # ── 阶段 4：ESC 回主世界 ────────────────────────────────────────────
    def close_esc_menu(self) -> Optional[str]:
        """关掉压在主世界上的系统菜单；返回 None = 已关（露出来的就是主世界），否则是失败原因。

        系统菜单只从主世界 HUD 上打开（子页里的 ESC 是「退一层」，开不出菜单），所以
        菜单一关、标记消失，底下必然是主世界——不必再凑 HUD 双帧（HUD 文字逐帧闪烁：
        2026-12-20 实测同一屏连扫三帧，等级行分别读成「99 + (28)级」「(28)级」「整行
        漏检」）。按完连扫几帧等关菜单动画落定；仍在菜单里才算这一下没关掉，最多
        ESC_ATTEMPTS 次。
        """
        for presses in range(1, ESC_ATTEMPTS + 1):
            if self.halted():
                return ""
            if not self.press("escape", f"关闭系统菜单，第 {presses}/{ESC_ATTEMPTS} 次"):
                return "游戏窗口不在前台，ESC 未发出"
            for _ in range(MAIN_CONFIRM_FRAMES + 1):
                if not self.sleep(POLL_SEC):
                    return ""
                page, _overlay = self.scan()
                if self.halted():
                    return ""
                if page != PAGE_ESC_MENU:
                    self.logger.info("%s 系统菜单已关掉，露出来的是主世界", LOG_PREFIX)
                    return None
        return f"系统菜单关不掉（ESC ×{ESC_ATTEMPTS} 后仍读得到菜单标记）"

    def back_to_main(self) -> Optional[str]:
        """按 ESC 回主世界（HUD 双帧确认）；返回 None = 已回，否则是失败原因。

        **ESC 只在明确看到战令页外壳时才按**：主世界里按 ESC 会打开系统菜单，而
        退页动画 / 黑屏过渡的那几帧 OCR 什么都读不出来——那时实际可能已经在主
        世界，盲按一下就把自己关进菜单。判不出页面就只重扫，连续几帧都判不出才
        失败。每按一次都等满 MAIN_WAIT_SEC 看主世界双帧，等不到才按下一次——连发
        两下的第二下会落在刚回到的主世界上。

        例外是**明确看到系统菜单**（`PAGE_ESC_MENU`）：菜单只压在主世界 HUD 上，
        再按一下把它关掉，露出来的就是主世界（`close_esc_menu`）。2026-12-20 实机
        #949：上一条流程把菜单留在屏上，这里既不认也不关，前置检查直接判红。
        """
        presses = 0
        shaky = 0     # 看到主世界单帧、却凑不齐双帧确认的次数
        unknown = 0   # 连续判不出页面的帧数
        while True:
            if self.halted():
                return ""
            page, overlay = self.scan()
            if overlay:
                if not self.clear_overlays(overlay):
                    return f"回主世界途中{OVERLAY_LABELS.get(overlay, overlay)}关不掉"
                continue
            if page == PAGE_ESC_MENU:
                return self.close_esc_menu()
            if page == PAGE_MAIN:
                # 这一帧已经是主世界：绝不按 ESC，双帧确认不了就重扫
                if self.wait_main(MAIN_WAIT_SEC):
                    return None
                if self.halted():
                    return ""
                shaky += 1
                if shaky >= MAIN_SHAKY_LIMIT:
                    return "已看到主世界，但 HUD 锚点没能连续两帧命中"
                continue
            if page not in PASS_PAGES:
                unknown += 1
                if unknown >= UNKNOWN_PAGE_LIMIT:
                    return (
                        "页面既不是战令页也不是主世界，未敢按 ESC"
                        f"（当前页面：{PAGE_LABELS.get(page, page)}）"
                    )
                if not self.sleep(POLL_SEC):
                    return ""
                continue
            unknown = 0
            if presses >= ESC_ATTEMPTS:
                return f"按 ESC ×{presses} 次后仍未回到主世界"
            presses += 1
            if not self.press("escape", f"退出战令页，第 {presses}/{ESC_ATTEMPTS} 次"):
                return "游戏窗口不在前台，ESC 未发出"
            if self.wait_main(MAIN_WAIT_SEC):
                return None

    def _page_label(self) -> str:
        return PAGE_LABELS.get(detect_page(self.items)[0], PAGE_UNKNOWN)


def _start_verdict(page: str, overlay: str) -> Optional[str]:
    """前置检查的判据：战令页已开 → "pass"；主世界 → "main"（还要双帧确认）；
    系统菜单压在主世界上 → "menu"（关掉即到，不必双帧）。

    「提示 + 确定」确认框挡在前面时先返回 "notice"，由调用方点「确定」清掉再重判
    起点；否则会在弹窗上干等 10s 判「既不在主世界也不是战令页」。
    """
    if overlay == OVERLAY_NOTICE:
        return "notice"
    if overlay:
        return None
    if page in PASS_PAGES:
        return "pass"
    if page == PAGE_ESC_MENU:
        return "menu"
    if page == PAGE_MAIN:
        return "main"
    return None


def _run_flow(run: _Run) -> Tuple[bool, str]:
    # ── 0. 前置：确认起点 ──
    start = run.wait_for(_start_verdict, PRECHECK_WAIT_SEC)
    if start == "notice":
        if not run.clear_overlays(OVERLAY_NOTICE):
            return run.stop_or_fail("前置检查", "「提示」确认框关不掉")
        start = run.wait_for(_start_verdict, PRECHECK_WAIT_SEC)
    if start == "menu":
        # 上一条流程没收干净，系统菜单压在主世界上：关掉即到主世界，不必再凑 HUD 双帧
        # （2026-12-20 实机 #949：菜单帧被判「未知页面」，干等 10s 判「起点不对」）
        reason = run.close_esc_menu()
        if reason is not None:
            return run.stop_or_fail("前置检查", reason)
        start = "menu_closed"
    elif start == "main" and not run.wait_main(PRECHECK_WAIT_SEC):
        start = None
    if run.stopped():
        return False, STOP_MSG
    if start is None:
        return run.fail("前置检查", "开始时既不在主世界、战令页也没有打开")

    # ── 1. 打开战令（上次没收干净、页面还开着就直接接着用）──
    if start == "pass":
        run.logger.info("%s 战令页已开着，跳过 F4", LOG_PREFIX)
    else:
        reason = run.open_pass()
        if reason is not None:
            return run.stop_or_fail("打开战令", reason)

    # ── 2. 任务页领完 → 琳琅奖励页领完 ──
    notes: List[str] = []
    for tab in (PAGE_PASS_TASKS, PAGE_PASS_REWARD):
        reason = run.ensure_tab(tab)
        if reason is not None:
            return run.stop_or_fail(f"切{PAGE_LABELS[tab]}", reason)
        reason, note = run.claim_on(tab)
        if reason is not None:
            return run.stop_or_fail(f"{PAGE_LABELS[tab]}领取", reason)
        run.logger.info("%s %s：%s", LOG_PREFIX, PAGE_LABELS[tab], note)
        notes.append(f"{PAGE_LABELS[tab].split('·')[-1]}{note}")

    # ── 3. ESC 回主世界 ──
    reason = run.back_to_main()
    if reason is not None:
        return run.stop_or_fail("回主世界", reason)

    # 空点（按钮在但没货）不算领到东西：`claims` 记的是点击次数，取证要用；
    # 汇总口径扣掉 inert 那部分，别把「点了两次没反应」写成「战令领取完成」。
    clicked = sum(run.claims.values())
    inert = sum(run.inert.values())
    if clicked > inert:
        head = "战令领取完成"
    elif inert:
        head = "战令今日无可领取（「一键领取」挂着但没货可领，已跳过）"
    else:
        head = "战令今日无可领取"
    msg = head + "：" + "；".join(notes) + "；已回主世界"
    run.logger.info("%s %s", LOG_PREFIX, msg)
    return True, msg


def claim_battle_pass(
    logger: Optional[logging.Logger] = None,
    hwnd: int = 0,
    *,
    stop_check: Optional[Callable[[], bool]] = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
) -> Tuple[bool, str]:
    """主世界 → F4 战令 → 任务 / 琳琅奖励两个页签各领完 → ESC 回主世界。

    契约：成功 (True, 摘要) 只在「已回到主世界且两个页签都没有「一键领取」」
    时返回；其余一律 (False, 原因)——不在主世界 / F4 打不开 / 按钮点不动 /
    遮罩关不掉 / 回不了主世界 / 窗口不可用，原因里带当前页面与当帧 OCR 摘要，
    并落一条 flow_failures。用户停止返回 (False, "用户已请求停止")，不算失败。

    hwnd 为 0 或已失效时按 nshm.exe 进程名重找窗口。全程尊重 stop_check，
    timeout_sec 是总预算（夹在 MIN/MAX 之间）。
    """
    logger = logger or LOGGER
    if not _is_admin():
        return False, (
            "需要管理员权限：逆水寒壳与本体都是提权进程，非提权进程的点击/按键会被 "
            "UIPI 静默吞掉。请用管理员身份运行 GameAuto 后重试。"
        )
    try:
        hwnd = int(hwnd or 0)
    except (TypeError, ValueError):
        hwnd = 0
    if hwnd and not _window_usable(hwnd):
        # 传进来的句柄最小化/失效：按进程名重找；找不到就沿用原句柄，给 OCR 层的
        # SW_RESTORE 留机会（扫描每帧都会重试还原）
        hwnd = _find_game_window() or hwnd
    elif not hwnd:
        hwnd = _find_game_window()
    if not hwnd:
        return False, "未找到逆水寒手游窗口（nshm.exe 未运行或窗口不可用）"
    width, height = _window_size(hwnd)
    if width <= 0 or height <= 0:
        return False, "逆水寒手游窗口尺寸无效，无法换算点击位置"

    timeout = max(MIN_TIMEOUT_SEC, min(float(timeout_sec), MAX_TIMEOUT_SEC))
    run = _Run(
        logger=logger,
        hwnd=hwnd,
        stop_check=stop_check,
        deadline=time.time() + timeout,
        width=width,
        height=height,
        timeout=timeout,
    )
    logger.info(
        "%s 开始：主世界 → F4 战令 → 任务「一键领取」→ 琳琅奖励「一键领取」→ ESC 回主世界"
        "（预算 %.0fs，窗口 %dx%d）",
        LOG_PREFIX, timeout, width, height,
    )
    try:
        return _run_flow(run)
    except Exception as exc:  # noqa: BLE001 - 任何异常都要收口成带取证的失败，不能穿透任务
        logger.error("%s 战令领取异常: %s", LOG_PREFIX, exc, exc_info=True)
        return run.fail("异常", f"战令领取异常: {exc}")
