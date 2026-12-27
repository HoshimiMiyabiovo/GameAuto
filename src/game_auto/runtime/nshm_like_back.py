# -*- coding: utf-8 -*-
"""逆水寒手游：个人主页「回赞」日常（2026-12-15 接入，OCR 认页 + 认词点击）。

## 用户口径（2026-12-15，十张 1919×1079 实机截图）

「主世界逆水寒界面 esc，主页，详情，记录，有四个当天的点赞，我们要回赞。
点第一个头像，进入个人主页，点赞。esc 一次回到这个页面，反复重复即可。」

链路：主世界 → **ESC** 打开系统菜单 → 点右侧「主页」→ 自己的个人主页 →
点右上「详情」展开 → 点「记录」打开「点赞记录」→ **只挑当天（本地日期）的记录** →
点该条头像 → 弹出卡片点「进入个人主页」→ 对方个人主页 →
点右上「点赞」（已赞的跳过）→ 确认 OCR 从「点赞…」变成「已赞…」→
**ESC 一次**回到「点赞记录」→ 换下一条当天记录 → 全部处理完关闭弹窗回主世界。

## 关键实机事实（截图逐张过 onnxocr v6，坐标均 1919×1079）

- **ESC 菜单**：右侧竖排 `角色 / 主页 / 背包 / 宠物 / 排行 / 设置 / 脱卡自断经脉`，
  底部 `头条 / 公告 / 扭蛋机 / 攻略`、`抽奶茶券`。OCR 实测「主页」中心 (1871,273)，
  `自断经脉`、`扭蛋机`、`脱卡`、`抽奶茶券` 都能整词读出（判据用它们）。
- **自己的个人主页**：左上标题 `个人主页`（OCR 有时带 `？` 尾巴），右上
  `热度值 2879 | 详情`（折叠态 OCR 会把两者并成 `2879详情`）；按钮 `沉浸 朋友圈
  名片 编辑`、左侧 `闯荡江湖 / 历史荣耀 / 行侠成就`。`名片 / 朋友圈` 两页都有，
  自己的主页独有 `编辑 / 热度`，对方主页独有 `加为好友 / 私聊 / 打赏`。
  **2026-12-20 补充（标题被主题装饰压字）**：主页顶部主题横幅/花饰会压住左上
  `个人主页` 前两字，OCR 只剩 `主页`（18:20 #941 对方主页实帧，13 个文本框）。
  标题判据两种形态都认；`主页` 不作单词裸判，仍要专属词 ≥2 并排除点赞记录弹窗
  与 ESC 菜单（菜单右侧也有 `主页` 入口）。
- **详情展开态**：顶部 `贡献总排名 / 贡献周排名`、`管理`，底部按钮 `记录 / 求赞`
  （实帧 记录 @ (1655,650)）。折叠态没有 `贡献总排名 / 贡献周排名 / 求赞`。
- **点赞记录弹窗**：标题 `点赞记录`，底部 `保留近6个月的记录，记录更新可能会延迟`；
  两列各 4 条（编号 1~4 左列、5~8 右列）。每条 = 序号 + 圆形头像 + 昵称【帮会】+
  `2026/12/15 18:35:44`（OCR 会把时间冒号读成 `;`）+ `点赞主页为你增加了1点热度`。
- **头像几何**：头像没有文字，按时间行文字框反推（实帧 8 条逐条核对）：
  头像中心 x = 时间框左缘 − 2.2×时间框高（约左移 61px），
  中心 y = 时间框中心 + 1.1×时间框高（约下移 30px）。1919 宽窗口实测偏差 <8px，
  头像直径约 96px，点得中。
- **弹窗卡片**：点头像后出现 `进入个人主页`（实帧中心 (478,467)），点它进对方主页。
- **对方个人主页**：左上 `个人主页`（主题装饰会压成 `主页`，见上），顶部
  `更多 沉浸 [加为好友] 私聊 名片 打赏 朋友圈`（已加好友时没有 `加为好友`；
  2026-12-20 18:20 实帧 `打赏朋友圈` 被并成一框、点赞按钮首字被压成 `赞1785`），
  右上 **点赞按钮与计数、详情被 OCR 并成一个框**：点赞前 `点赞82.2万详情`，
  点完变 `已赞82.2万详情`（两张实帧对比，conf 0.95~0.99）。背景大字
  `互赞恢复 / 补赞中！/ 漏私` 不含「点赞」「已赞」，不会误命中。
  **2026-12-17 补充（装饰压首字）**：部分主页顶部的金色徽章/花饰会压住按钮
  首字，OCR 退化出三种形态——`赞167.6万|详情`（首字整体丢失，两帧取证都是它）、
  `已费` + `167.6万详情`（首字独立成框、赞读成费）、`费167.6万|详情`。
  此时 `已` 与 `点` 在字形上都被遮住，单帧文字不足以判态；`like_button_state`
  按结构认出按钮并返回 `ambiguous`，再把按钮左段裁成一行直接送识别头
  （免检测；两帧都稳定读回 `已赞`），读不出就不点（已赞再点会取消）。
- **ESC 一次回到点赞记录，且列表不会删掉已回赞的那条**（第 10 张实帧：从对方主页
  ESC 后弹窗回到主世界背景上，8 条记录原样还在，含刚回赞的第 1 条）。所以流程
  按时间戳（只取数字，屏蔽 `:`/`;` OCR 抖动）记「本轮已处理」，每条当天记录只进
  一次；重复跑时对方主页已显示 `已赞` 就跳过，不重复点（防误触取消赞）。

## 判据（全部登记在 tests/suite_page_judgement_policy.py）

- `_is_esc_menu_page`：系统菜单专属词 ≥2（自断经脉 / 脱卡 / 扭蛋机 / 抽奶茶券），或
  功能宫格标签 ≥6（`nshm_launcher.is_esc_menu` 同源——主世界判定靠它把菜单帧排除在外，
  两边口径必须一致）。
- `_is_self_profile_page`：标题「个人主页」（主题装饰压字只剩「主页」也认）AND
  自页专属词 ≥2（名片 / 编辑 / 朋友圈 / 热度），先排除点赞记录弹窗、ESC 系统菜单
  与他人主页任一专属词（加为好友 / 私聊 / 打赏）——对方主页同有 `名片 / 朋友圈`，
  标题放宽后只靠 ≥2 自页词会被凑齐，故对方词命中 1 个即让路。
- `_is_profile_detail_page`：展开态专属词 ≥2（贡献总排名 / 贡献周排名 / 记录 / 求赞），
  先排除点赞记录弹窗。
- `_is_like_record_page`：标题「点赞记录」AND 内容证据 ≥1（保留近6个月 /
  记录更新可能会延迟 / 点赞主页为你增加）。
- `_is_other_profile_page`：标题「个人主页」（压字只剩「主页」也认，2026-12-20 #941
  实帧）AND 他人专属词 ≥2（加为好友 / 私聊 / 打赏），先排除点赞记录弹窗与 ESC
  系统菜单（菜单右侧也有「主页」入口）。「点赞 / 已赞」只作按钮状态，不单独当页面判据。
- `like_button_state`（非页面判据）：完整词（点赞 / 已赞 / 已点赞）优先；再按结构认
  「首字可丢」的按钮 `赞82.2万详情`、`已费`、`赞`。返回 liked / todo / ambiguous /
  unknown；ambiguous 只表示按钮在、状态不明。

## 诚实失败与熔断

- **点赞成功只认「已赞」**：点「点赞」后轮询到 OCR 出现 `已赞`（或按结构认出的
  `已费`/`已赞…`）才算成功；整窗只剩「赞…」时先把按钮左段裁成一行直接识别
  （免检测），仍读不出就如实失败并取证（再点一次可能把赞取消，不做盲目重试）。
- 头像点一次没弹「进入个人主页」才重试，最多 `AVATAR_CLICK_ATTEMPTS=2` 次；
  弹窗出现后只点一次「进入个人主页」。
- **点「进入个人主页」后弹回主世界/列表**（2026-12-22 12:32 #995 后加）：
  `_like_back_one` 等对方主页超时且不是对方主页时，先 `_reenter_like_records`
  （仍在记录页直接放行；否则重走 主世界 → ESC → 主页 → 详情 → 记录）再
  **只重试这一条一次**（`_allow_reenter=False` 防递归），仍不行照旧取证。
  「他人主页上没找到点赞按钮」不走重试。
- **起手 ESC 不是一次定生死**（2026-12-19 事故后改）：`_open_esc_menu` 最多按
  `MENU_ESC_ATTEMPTS=5` 次、每次等 `MENU_ESC_WAIT_SEC=5s`——第 1 下可能只关掉前一条
  流程留下的、不挡 HUD 的残留层（拍照模式/领奖浮层），第 2 下才开菜单；连续两次画面
  完全相同（且已按 ≥2 下）即停手，不乱按进未知页面。
- 从对方主页 **只按一次 ESC**，然后等「点赞记录」弹窗出现；没回来就失败取证，
  不连按 ESC 乱退。
- 总预算 `timeout_sec`（默认 150s，可被步骤参数覆盖）、当日条数上限 `max_likes`
  （默认 20，实帧一页最多 8 条）、每步 `stop_check` 可中断、所有等待走
  `nshm_youli._sleep`（可中断 + 续任务心跳）。
- 除「用户停止」外每条失败路径都先落 `flow_failures`（flow_key=NSHM_LIKE_BACK，
  game_key=nshm，截图 + OCR 标注 + 当帧文本）再返回；取证自身失败只记 debug。

## 接线

- 内建动作 `nshm_like_back`（`foreground_flow_runner._STEP_ACTION_SPECS` +
  `flow_config_schema.BUILTIN_ACTIONS` 各一行），流程键 `NSHM_LIKE_BACK`，参数从
  `flow_configs.json` 同键流程的 `nshm_like_back` 步骤读（`load_like_back_step`）。
- 控制器 `post_launch_ingame_flow="nshm"` 钩子在「日课看板 → 战令领取」之后串跑它：
  `NSHM_LIKE_BACK` 未配置 / `enabled:false` 只打跳过日志、不算失败，老配置不塌。
- 本模块只管「从主世界起跑、回到主世界」，不启动游戏、不关游戏。
"""

from __future__ import annotations

import datetime
import logging
import re
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .nshm_launcher import ESC_MENU_ANCHORS, ESC_MENU_MIN_ANCHORS

LOG_TAG = "[逆水寒回赞]"
FLOW_KEY = "NSHM_LIKE_BACK"
ACTION = "nshm_like_back"
GAME_KEY = "nshm"

# ── 阈值与预算 ────────────────────────────────────────────────────────────────
MIN_CONF = 0.5
DEFAULT_TIMEOUT_SEC = 150.0
MAX_LIKES_DEFAULT = 20
# 起步归位 / 收尾回主世界的 ESC 熔断：画面连续两次不变就停手（04 篇「ESC 不是
# 万能的」），不把预算空耗在未知页面上。与 `nshm_youli.ESC_RETRY_LIMIT` 同口径：
# 系统菜单一个来回要两下（开 + 关），起手压着两层残留层时是 关×2 → 开 → 关 四下。
# 归位规则本身在 `nshm_youli._recover_to_main_world`（认页再按），这里只给上限。
ESC_RECOVER_TRIES = 5
BACK_TO_MAIN_ESC_TRIES = 5
ACTION_COOLDOWN_SEC = 1.2
# 起手 ESC 开系统菜单：2026-12-19 事故（flow_failures 20261219_134717）后由「一次 + 等
# 10s」改成「最多 5 次 + 每次 5s」。原因见 `_open_esc_menu` docstring：前一条流程只按
# HUD 判「已回大世界」，实际还压着一层不挡 HUD 的残留层，唯一一次 ESC 被拿去关它了。
MENU_ESC_ATTEMPTS = 5
MENU_ESC_WAIT_SEC = 5.0
SELF_PROFILE_WAIT_SEC = 12.0
DETAIL_WAIT_SEC = 10.0
RECORD_WAIT_SEC = 10.0
POPUP_WAIT_SEC = 8.0
AVATAR_CLICK_ATTEMPTS = 2
OTHER_PROFILE_WAIT_SEC = 12.0
LIKE_VERIFY_WAIT_SEC = 10.0
RETURN_RECORD_WAIT_SEC = 10.0

# ── 页面判据词表（出处：十张 1919×1079 实机帧的 onnxocr v6 输出）──────────────
PROFILE_TITLE = "个人主页"
# 2026-12-20 18:20 #941：主页主题装饰压住标题前两字 → OCR 只剩「主页」。标题判定
# 容忍该退化（`_has_profile_title`），但「主页」不单独成判据。
PROFILE_TITLE_FRAGMENT = "主页"
# 系统菜单专属词与阈值：单一来源在 nshm_launcher（主世界判定的菜单排除同用），
# 旧名保留给既有调用方。
ESC_MENU_MARKERS = ESC_MENU_ANCHORS
ESC_MENU_MIN_MARKERS = ESC_MENU_MIN_ANCHORS
SELF_PROFILE_MARKERS = ("名片", "编辑", "朋友圈", "热度")
SELF_PROFILE_MIN_MARKERS = 2
OTHER_PROFILE_MARKERS = ("加为好友", "私聊", "打赏")
OTHER_PROFILE_MIN_MARKERS = 2
DETAIL_PANEL_MARKERS = ("贡献总排名", "贡献周排名", "记录", "求赞")
DETAIL_PANEL_MIN_MARKERS = 2
RECORD_TITLE = "点赞记录"
RECORD_CONTENT_MARKERS = ("保留近6个月", "记录更新可能会延迟", "点赞主页为你增加")

# ── 按钮词表 ──────────────────────────────────────────────────────────────────
HOME_TEXTS = ("主页",)
HOME_EXCLUDE_TEXTS = ("个人主页",)
DETAIL_TEXTS = ("详情",)
RECORD_BUTTON_TEXTS = ("记录",)
RECORD_BUTTON_EXCLUDE_TEXTS = ("点赞记录",)
ENTER_PROFILE_TEXTS = ("进入个人主页",)
LIKE_TODO_TEXTS = ("点赞",)
LIKE_DONE_TEXTS = ("已赞", "已点赞")
# 2026-12-17 实机：对方主页顶部装饰（金色徽章/花饰）会压住点赞按钮首字，
# OCR 把「已赞」读成「已费」，或整个首字丢掉只剩「赞167.6万|详情」。按钮词
# 不能再按 startswith 硬判，改为「首字 + 按钮词 + 计数/详情」的结构匹配；
# 首字丢失时按 ambiguous 处理，再由 like_prefix_regions 裁左段免检测识别。
LIKE_DONE_LEADS = ("已", "己", "纪", "尺")   # 已 的常见 OCR 混淆（纪赞@0.54、尺赞@0.69 实帧）
LIKE_TODO_LEADS = ("点",)
LIKE_WORD_CHARS = ("赞", "费")         # 赞 被读成 费（已费@0.82 实帧）
LIKE_COUNT_PATTERN = r"[0-9][0-9,，]*(?:\.[0-9]+)?[万亿]?"
LIKE_BUTTON_CLUSTER_RE = re.compile(
    rf"^([{''.join(LIKE_DONE_LEADS + LIKE_TODO_LEADS)}])?"
    rf"[{''.join(LIKE_WORD_CHARS)}]"
    rf"(?:{LIKE_COUNT_PATTERN})?[|｜]?(?:详情)?[0-9|｜]*$"
)
# 「点赞记录」「点赞主页为你增加了1点热度」也以「点赞」开头或含「点赞」，
# 在对方主页上不会出现，但做状态解析时仍显式排除，避免串页误判。
LIKE_TODO_EXCLUDES = ("主页为你", "记录", "增加")
# 首字复核：检测头丢字后，把按钮左段按「一行文字」直接送识别头（免检测）。
# 区域按按钮框高 h 相对取，2026-12-17 两帧实测三刀都读到 已赞/已费（conf 0.53~0.67）；
# 若 OCR 只给出一个「赞」小框（不含被遮首字），再从框左缘再向左挪一个字符宽。
LIKE_PREFIX_REGION_ATTEMPTS = 5

# ── 点赞记录弹窗：时间解析与头像几何 ─────────────────────────────────────────
# 实帧格式「2026/12/15 18:35:44」；OCR 常把时间冒号读成「;」，日期斜杠稳定。
# 日期只取年月日（时间只用于拼去重键，且只取数字）。
RECORD_DATE_RE = re.compile(r"(20\d{2})\s*[/／\-.]\s*(\d{1,2})\s*[/／\-.]\s*(\d{1,2})(?!\d)")
RECORD_DATE_COMPACT_RE = re.compile(r"(20\d{2})[/／\-.](\d{2})[/／\-.](\d{2})")
# 头像中心相对时间文字框的偏移（以时间框高 h 为单位的相对量，换分辨率跟着走）：
# 实帧 8 条核对：x = 时间框左缘 − 2.2h，y = 时间框中心 + 1.1h。
AVATAR_DX_BOX_H = 2.2
AVATAR_DY_BOX_H = 1.1


# ── 基础工具：能复用的都复用 nshm_youli（OCR / 点击 / 等待 / 心跳 / 取区域）──

def _youli():
    """惰性拿 nshm_youli 模块：共用 OCR、点击闸、可中断睡眠与心跳。"""
    from . import nshm_youli

    return nshm_youli


def _norm(text: str) -> str:
    """OCR 文本归一化：直接走无依赖的 ocr_text.normalize_ocr_text（全项目同口径）。"""
    from .ocr_text import normalize_ocr_text

    return normalize_ocr_text(text)


def _ocr(logger: logging.Logger, hwnd: int) -> List[Dict]:
    return _youli()._ocr(logger, hwnd) or []


def _rect(hwnd: int):
    return _youli()._rect(hwnd)


def _click_point(logger: logging.Logger, point: Tuple[float, float]) -> bool:
    return bool(_youli()._click_screen(logger, point))


def _press_escape(logger: logging.Logger) -> None:
    _youli()._press_escape(logger)


def _sleep(seconds: float, stop_check: Optional[Callable[[], bool]] = None) -> bool:
    return _youli()._sleep(seconds, stop_check)


def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    return _youli()._stopped(stop_check)


def _wait_page(logger, hwnd, predicate, stop_check, timeout_sec):
    return _youli()._wait_page(logger, hwnd, predicate, stop_check, timeout_sec)


def _at_main_world(results: Sequence[Dict]) -> bool:
    """主世界判定复用 nshm_youli._is_main_world（HUD 锚点 ≥2 或底部等级行；系统菜单开着不算）。"""
    return bool(_youli()._is_main_world(results))


def _is_reward_popup_frame(results: Sequence[Dict]) -> bool:
    """领奖浮层（「恭喜获得」/「点击空白*关闭界面」）——判词与 nshm_youli 同源。

    不走 `_youli()`：套件里的 `_youli()` 替身只带流程用得到的那几样，没有判词常量；
    判词用真模块的纯函数 `_hit` + 常量，文本走本模块 `_texts`（吃得到本模块的桩）。
    """
    from . import nshm_youli

    texts = _texts(results)
    return nshm_youli._hit(texts, nshm_youli.REWARD_POPUP_TEXTS) or nshm_youli._hit(
        texts, nshm_youli.BLANK_CLOSE_TEXTS)


def _is_show_item_frame(results: Sequence[Dict]) -> bool:
    """「出示物品」交付界面（2026-12-27 #1077）——判据与 nshm_youli 同源。

    标题「出示物品」+ 整串「出示」按钮双证据；文本走本模块 `_texts`（吃得到桩）。
    """
    from . import nshm_youli

    if not nshm_youli._hit(_texts(results), nshm_youli.SHOW_ITEM_TITLE_TEXTS):
        return False
    return nshm_youli._show_item_button(results) is not None


def _click_show_item(logger, hwnd, results=None) -> bool:
    """归位状态机遇到「出示物品」：点 OCR 框中心的「出示」按钮（ESC 关不掉它）。"""
    from . import nshm_youli

    frame = results if results is not None else _ocr(logger, hwnd)
    btn = nshm_youli._show_item_button(frame)
    if btn is None or not btn.get("center"):
        return False
    return _click_point(logger, btn["center"])


def _click_blank_popup(logger, hwnd) -> bool:
    """归位状态机关领奖浮层：点空白（ESC 关不掉它——2026-12-22 #987 两下 ESC 画面不变）。"""
    from . import nshm_youli

    rect = _rect(hwnd)
    if not rect:
        return False
    left, top, w, h = rect
    fx, fy = nshm_youli.DEFAULT_BLANK_POINT_FRAC
    return _click_point(logger, (left + w * fx, top + h * fy))


def _recovery_ports() -> Dict[str, Callable]:
    """归位状态机（`nshm_youli._recover_to_main_world`）用的本模块端口。

    套件打桩的是 `lb._ocr / lb._press_escape / lb._sleep / …` 与 `lb._youli()`（换成
    假命名空间）；状态机必须从这些入口走才吃得到桩，所以不直接用 nshm_youli 的函数。
    """
    return {
        "ocr": _ocr,
        "press_escape": _press_escape,
        "sleep": _sleep,
        "is_main": _at_main_world,
        "is_menu": _is_esc_menu_page,
        "texts": _texts,
        "is_popup": _is_reward_popup_frame,
        "click_blank": _click_blank_popup,
        "is_show_item": _is_show_item_frame,
        "click_show_item": _click_show_item,
    }


def _texts(results: Sequence[Dict]) -> List[str]:
    from .ocr_text import extract_ocr_texts

    return extract_ocr_texts(results, MIN_CONF)


def _count_markers(texts: Sequence[str], words: Sequence[str]) -> int:
    return sum(1 for w in words if any(_norm(w) in t for t in texts))


def _has_profile_title(texts: Sequence[str]) -> bool:
    """标题「个人主页」：正常整词，或主题装饰压字后只剩的「主页」。

    2026-12-20 18:20 #941 实帧：对方主页主题横幅压住「个人主页」前两字，13 个文本框
    只读到「主页」。单独一个「主页」不构成判页（ESC 菜单右侧入口、点赞记录页脚也有
    这个词），调用方仍要求专属词 ≥2 并先排除点赞记录弹窗与系统菜单。
    """
    return any(
        _norm(PROFILE_TITLE) in t or _norm(PROFILE_TITLE_FRAGMENT) in t
        for t in texts
    )


# ── 页面判定（登记在 tests/suite_page_judgement_policy.py）──────────────────

def _is_like_record_page(results: Sequence[Dict]) -> bool:
    """点赞记录弹窗：标题「点赞记录」AND 内容证据 ≥1（页脚/记录行）。"""
    texts = _texts(results)
    if not any(_norm(RECORD_TITLE) in t for t in texts):
        return False
    return _count_markers(texts, RECORD_CONTENT_MARKERS) >= 1


def _is_esc_menu_page(results: Sequence[Dict]) -> bool:
    """ESC 系统菜单：专属词 ≥2（自断经脉/脱卡/扭蛋机/抽奶茶券），或宫格标签整词 ≥6。

    `nshm_launcher.is_esc_menu` 同源：点「主页」靠它正向认出菜单，主世界判定靠它
    把菜单帧排除在外（2026-12-20 实机：菜单开着时等级行照样读得到）。
    """
    from .nshm_launcher import is_esc_menu

    return is_esc_menu(_texts(results))


def _is_self_profile_page(results: Sequence[Dict]) -> bool:
    """自己的个人主页：标题「个人主页」/ 压字后的「主页」AND 自页专属词 ≥2。

    先排除点赞记录弹窗、ESC 系统菜单（右侧也有「主页」入口）与他人主页专属词
    （任一命中即让路：对方主页同有「名片 / 朋友圈」，标题放宽后不能靠 ≥2 自页词硬凑）。
    """
    if _is_like_record_page(results) or _is_esc_menu_page(results):
        return False
    texts = _texts(results)
    if not _has_profile_title(texts):
        return False
    if _count_markers(texts, OTHER_PROFILE_MARKERS) >= 1:
        return False
    return _count_markers(texts, SELF_PROFILE_MARKERS) >= SELF_PROFILE_MIN_MARKERS


def _is_profile_detail_page(results: Sequence[Dict]) -> bool:
    """个人主页「详情」展开态：专属词 ≥2（贡献总排名/贡献周排名/记录/求赞）。"""
    if _is_like_record_page(results):
        return False
    return _count_markers(_texts(results), DETAIL_PANEL_MARKERS) >= DETAIL_PANEL_MIN_MARKERS


def _is_other_profile_page(results: Sequence[Dict]) -> bool:
    """他人个人主页：标题「个人主页」/ 压字后的「主页」AND 他人专属词 ≥2。

    先排除点赞记录弹窗与 ESC 系统菜单（菜单右侧的「主页」入口不能当标题）。
    """
    if _is_like_record_page(results) or _is_esc_menu_page(results):
        return False
    texts = _texts(results)
    if not _has_profile_title(texts):
        return False
    return _count_markers(texts, OTHER_PROFILE_MARKERS) >= OTHER_PROFILE_MIN_MARKERS


# ── 文本项定位与点击点（OCR 框内子串定位，不写死窗口比例）────────────────────

def _item_box_width(item: Dict) -> float:
    try:
        box = item.get("box")
        if box and len(box) == 4:
            return max(0.0, float(box[2]) - float(box[0]))
    except (TypeError, ValueError):
        pass
    return 0.0


def _item_box_height(item: Dict) -> float:
    try:
        box = item.get("box")
        if box and len(box) == 4:
            return max(0.0, float(box[3]) - float(box[1]))
    except (TypeError, ValueError):
        pass
    return 0.0


def _item_center(item: Dict) -> Optional[Tuple[float, float]]:
    try:
        center = item.get("center")
        if center and len(center) >= 2:
            return float(center[0]), float(center[1])
    except (TypeError, ValueError):
        pass
    try:
        box = item.get("box")
        if box and len(box) == 4:
            return ((float(box[0]) + float(box[2])) / 2.0,
                    (float(box[1]) + float(box[3])) / 2.0)
    except (TypeError, ValueError):
        pass
    return None


def _char_weight(ch: str) -> float:
    return 1.0 if ord(ch) > 127 else 0.55


def label_point(item: Dict, keyword: str) -> Tuple[float, float]:
    """OCR 项内某个子串的点击点（屏幕绝对坐标）。

    实机 OCR 会把相邻文字并成一个框：`2879详情`、`点赞82.2万详情`。直接点框中心
    可能落在数字/计数上，所以按字符宽度权重估算子串在框内的横向位置；纵向取框
    中心。`center` 是屏幕绝对坐标、`box` 只用来取框宽（两套坐标系混用时仍成立）。
    """
    center = _item_center(item)
    if center is None:
        return (0.0, 0.0)
    cx, cy = center
    normalized = _norm(str(item.get("text") or ""))
    kw = _norm(str(keyword or ""))
    width = _item_box_width(item)
    pos = normalized.find(kw) if kw else -1
    if pos < 0 or not width:
        return (cx, cy)
    weights = [_char_weight(ch) for ch in normalized]
    total = sum(weights) or 1.0
    before = sum(weights[:pos])
    inside = sum(weights[pos:pos + len(kw)]) / 2.0
    frac = (before + inside) / total
    return (cx + (frac - 0.5) * width, cy)


def _find_label_item(
    results: Sequence[Dict],
    words: Sequence[str],
    *,
    exclude_substrings: Sequence[str] = (),
) -> Optional[Dict]:
    """按词表找一条文字项：精确匹配优先，其次最短串、再按位置/置信度收口。

    不用窗口比例带拦 OCR 命中（用户 2026-12-02 口径：识别到目标文字就等于存在，
    位置只用于候选排序与歧义消解）；`exclude_substrings` 只用来排除同名/子串噪声
    （如 ESC 菜单找「主页」时排除「个人主页」）。
    """
    norm_words = tuple(_norm(w) for w in words if _norm(w))
    excludes = tuple(_norm(w) for w in exclude_substrings if _norm(w))
    if not norm_words:
        return None
    best: Optional[Dict] = None
    best_rank = None
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        t = _norm(str(item.get("text") or ""))
        if not t or not any(w in t for w in norm_words):
            continue
        if any(x in t for x in excludes):
            continue
        if _item_center(item) is None:
            continue
        hits = [t.find(w) for w in norm_words if w in t]
        exact = any(t == w for w in norm_words)
        rank = (0 if exact else 1, len(t), min(hits) if hits else 0, -conf)
        if best is None or rank < best_rank:
            best, best_rank = item, rank
    return best


def _like_text_state(text: str) -> Optional[str]:
    """单条 OCR 文字 → liked / todo / ambiguous；不是点赞按钮返回 None。

    先认完整词（`已点赞` 这类旧词表原样保留），再按结构认「首字可丢」的按钮：
    `点赞82.2万详情`、`已赞82.2万详情`、`已费`、`赞167.6万|详情`、`赞` 都算；
    `互赞恢复 / 补赞中！/ 点赞记录 / 点赞主页为你增加了1点热度` 不算。
    """
    t = _norm(text)
    if not t:
        return None
    if any(t.startswith(_norm(w)) for w in LIKE_DONE_TEXTS):
        return "liked"
    if any(t.startswith(_norm(w)) for w in LIKE_TODO_TEXTS):
        if any(_norm(x) in t for x in LIKE_TODO_EXCLUDES):
            return None
        return "todo"
    m = LIKE_BUTTON_CLUSTER_RE.match(t)
    if m is None:
        return None
    lead = m.group(1) or ""
    if lead in LIKE_DONE_LEADS:
        return "liked"
    if lead in LIKE_TODO_LEADS:
        return "todo"
    # 首字被装饰压掉：只剩「赞167.6万|详情」。按钮确实在，但状态读不出，
    # 交给调用方裁按钮左段免检测识别，绝不按 todo 盲点（可能是已赞，再点会取消）。
    return "ambiguous"


def like_button_state(results: Sequence[Dict]) -> Tuple[str, Optional[Dict]]:
    """对方个人主页右上角点赞按钮的状态：liked / todo / ambiguous / unknown。

    实帧 OCR 把按钮与计数、详情并成一个框：`点赞82.2万详情`（未赞）、
    `已赞82.2万详情`（已赞）。2026-12-17 实机出现两种退化：
    ① 首字被顶部装饰压住，整框只剩 `赞167.6万|详情`（读不出点/已）；
    ② 首字单独成框且「赞」被读成「费」（`已费` + `167.6万详情`）。
    状态判据因此改为结构匹配；ambiguous 表示「按钮在、状态不明确」，
    由 `like_prefix_regions` 裁按钮左段免检测识别。
    """
    best: Dict[str, Dict] = {}
    best_conf: Dict[str, float] = {}
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        state = _like_text_state(str(item.get("text") or ""))
        if state is None:
            continue
        if conf > best_conf.get(state, -1.0):
            best[state] = item
            best_conf[state] = conf
    for state in ("liked", "todo", "ambiguous"):
        if state in best:
            return state, best[state]
    return "unknown", None


def like_prefix_regions(item: Dict) -> List[Tuple[int, int, int, int]]:
    """按钮左段（两字）免检测识别候选裁图（屏幕绝对坐标 x, y, w, h）。

    2026-12-17 两帧实测：检测头把被装饰压住的 `已` 丢掉，全窗只剩
    `赞167.6万|详情`；把按钮左段按一行文字裁出来直接送识别头（det=False），
    两帧都稳定读回 `已赞`。区域按按钮框高 h 相对取三刀；如果 OCR 只给出
    一个「赞」小框（不含被遮首字），再把左缘向左挪约一个字符宽补两刀。
    """
    center = _item_center(item)
    width = _item_box_width(item)
    height = _item_box_height(item)
    if center is None or width <= 0 or height <= 0:
        return []
    cx, cy = center
    h = min(max(height, 20.0), 60.0)
    left = cx - width / 2.0
    top = cy - height / 2.0
    offsets = [
        (-0.12 * h, -0.22 * h, 2.3 * h, 1.25 * h),
        (-0.20 * h, -0.30 * h, 2.5 * h, 1.40 * h),
        (-0.06 * h, -0.33 * h, 2.2 * h, 1.36 * h),
        (-1.12 * h, -0.22 * h, 2.3 * h, 1.25 * h),
        (-0.95 * h, -0.30 * h, 2.5 * h, 1.40 * h),
    ]
    regions: List[Tuple[int, int, int, int]] = []
    for dx, dy, w, hh in offsets[:LIKE_PREFIX_REGION_ATTEMPTS]:
        regions.append((
            int(round(left + dx)),
            int(round(top + dy)),
            int(round(w)),
            int(round(hh)),
        ))
    return regions


def _clamp_region(
    region: Tuple[int, int, int, int],
    rect: Optional[Tuple[int, int, int, int]],
) -> Tuple[int, int, int, int]:
    """把裁图区域夹在窗口内，避免越界截图拿到黑边。"""
    x0, y0, width, height = region
    if rect and len(rect) == 4:
        left, top, rect_w, rect_h = rect
        x0 = max(int(left), min(int(x0), int(left) + int(rect_w) - 8))
        y0 = max(int(top), min(int(y0), int(top) + int(rect_h) - 8))
        width = max(8, min(int(width), int(left) + int(rect_w) - x0))
        height = max(8, min(int(height), int(top) + int(rect_h) - y0))
    return int(x0), int(y0), int(width), int(height)


def _recognize_region(
    logger: logging.Logger,
    region: Tuple[int, int, int, int],
) -> Optional[Tuple[str, float]]:
    """免检测识别一块区域（一行文字）；失败返回 None，不打断主流程。"""
    try:
        from .ocr_click_tester import ocr_recognize_region

        return ocr_recognize_region(logger, region)
    except Exception as exc:  # noqa: BLE001 - 复核是旁路，失败按读不出处理
        logger.debug("%s 免检测识别失败 region=%s: %s", LOG_TAG, region, exc)
        return None


def _resolve_like_state(
    logger: logging.Logger,
    hwnd: int,
    item: Dict,
    *,
    verbose: bool = True,
) -> str:
    """ambiguous → 免检测识别按钮左段；返回 liked / todo / ambiguous。

    多刀结果冲突时按「已赞优先」：把已赞误点成取消，比漏点一条更糟。
    """
    rect = _rect(hwnd)
    item_text = _norm(str(item.get("text") or ""))
    readings: List[Tuple[str, str, float]] = []
    for region in like_prefix_regions(item):
        region = _clamp_region(region, rect)
        got = _recognize_region(logger, region)
        if not got:
            continue
        try:
            text, conf = str(got[0] or ""), float(got[1])
        except (TypeError, ValueError, IndexError):
            continue
        if conf < MIN_CONF:
            continue
        state = _like_text_state(text)
        if state == "liked":
            # 误点已赞会取消赞，读到已赞立即收口；todo 继续看后面几刀有没有已赞。
            if verbose:
                logger.info(
                    "%s 点赞按钮 OCR 丢字（读到「%s」），免检测识别读到「%s」"
                    "（%.2f）→ liked",
                    LOG_TAG, item_text, _norm(text), conf,
                )
            return "liked"
        if state == "todo":
            readings.append((state, _norm(text), conf))
    if readings:
        if verbose:
            _state, best_text, best_conf = max(readings, key=lambda r: r[2])
            logger.info(
                "%s 点赞按钮 OCR 丢字（读到「%s」），免检测识别读到「%s」"
                "（%.2f）→ todo",
                LOG_TAG, item_text, best_text, best_conf,
            )
        return "todo"
    if verbose:
        logger.info(
            "%s 点赞按钮 OCR 丢字（读到「%s」），免检测识别仍读不出「已赞/点赞」",
            LOG_TAG, item_text,
        )
    return "ambiguous"


def like_click_point(item: Dict) -> Tuple[float, float]:
    """点赞按钮的点击点：合框时点「点赞」二字；丢首字时点剩下的「赞」。"""
    t = _norm(str(item.get("text") or ""))
    for keyword in ("点赞", "点", "赞", "费"):
        if keyword in t:
            return label_point(item, keyword)
    return _item_center(item) or (0.0, 0.0)


# ── 点赞记录解析（纯函数，套件可直接单测）────────────────────────────────────

def _parse_record_date(text: str) -> Optional[Tuple[str, int, int, int]]:
    """从时间行里取日期，返回 (YYYY/MM/DD, y, m, d)；不是时间行返回 None。"""
    raw = str(text or "")
    m = RECORD_DATE_RE.search(raw)
    if m is None:
        m = RECORD_DATE_COMPACT_RE.search(_norm(raw))
    if m is None:
        return None
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{year:04d}/{month:02d}/{day:02d}", year, month, day


def _today_key(today: Any = None) -> str:
    """把 date / datetime / 日期字符串归一成 YYYY/MM/DD。"""
    if today is None:
        today = datetime.date.today()
    if isinstance(today, datetime.datetime):
        today = today.date()
    if isinstance(today, datetime.date):
        return today.strftime("%Y/%m/%d")
    text = str(today or "").strip()
    m = re.match(r"(\d{4})\s*[/／\-.]\s*(\d{1,2})\s*[/／\-.]\s*(\d{1,2})", text)
    if m:
        return f"{int(m.group(1)):04d}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"
    return text


def avatar_point_from_date_box(item: Dict) -> Optional[Tuple[float, float]]:
    """由时间行 OCR 框反推该条记录的头像中心（屏幕绝对坐标）。

    x = 时间框左缘 − 2.2×框高；y = 时间框中心 + 1.1×框高。用 `center` 做屏幕
    坐标基准、`box` 只取宽高，窗口不在 (0,0) 时也不会错位。
    """
    center = _item_center(item)
    if center is None:
        return None
    cx, cy = center
    try:
        box = item.get("box")
        if not box or len(box) != 4:
            return None
        height = max(1.0, float(box[3]) - float(box[1]))
        width = max(1.0, float(box[2]) - float(box[0]))
    except (TypeError, ValueError):
        return None
    x = (cx - width / 2.0) - AVATAR_DX_BOX_H * height
    y = cy + AVATAR_DY_BOX_H * height
    return x, y


def parse_like_records(
    results: Sequence[Dict],
    rect: Optional[Tuple[int, int, int, int]],
    today: Any = None,
) -> List[Dict]:
    """从点赞记录弹窗 OCR 结果里解析每条记录，按 UI 顺序（左列 1~4、右列 5~8）排。

    返回字段：key（时间戳数字，去重/跳过用）、date_text（YYYY/MM/DD）、time_text、
    is_today、avatar_point（屏幕绝对坐标）、column（0 左 / 1 右）、sort_y。
    只要识别到日期文字就算一条——不依赖固定坐标带；列归属只做排序/歧义消解。
    """
    today_key = _today_key(today)
    entries: List[Dict] = []
    seen_keys = set()
    left, top, width, _height = rect if rect and len(rect) == 4 else (0, 0, 0, 0)
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        raw_text = str(item.get("text") or "")
        parsed = _parse_record_date(raw_text)
        if parsed is None:
            continue
        date_text, _y, _m, _d = parsed
        point = avatar_point_from_date_box(item)
        center = _item_center(item)
        if point is None or center is None:
            continue
        cx, cy = center
        digits = re.sub(r"\D", "", raw_text)
        key = digits if len(digits) >= 8 else _norm(raw_text)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        fx = (cx - left) / float(width) if width else 0.0 if cx < 960 else 1.0
        entries.append({
            "key": key,
            "date_text": date_text,
            "time_text": raw_text,
            "is_today": date_text == today_key,
            "avatar_point": point,
            "column": 0 if fx < 0.5 else 1,
            "sort_y": cy,
        })
    entries.sort(key=lambda e: (e["column"], e["sort_y"], e["avatar_point"][0]))
    for idx, entry in enumerate(entries):
        entry["index"] = idx
    return entries


# ── 失败取证：统一走 flow_diagnostics.record_failure（永不抛异常）─────────────

def _record_failure(logger: logging.Logger, hwnd, stage: str, detail: str,
                    results: Sequence[Dict]) -> None:
    """落统一取证链（截图 + OCR 标注图 + 当帧文本），flow_key=NSHM_LIKE_BACK。

    窗口此刻还活着，等任务收尾杀掉进程就再也取不到这一帧了；取证自身失败只记
    debug，不改变失败结论。
    """
    try:
        from .flow_diagnostics import record_failure

        sample = [str(r.get("text") or "") for r in (results or [])][:30]
        record_failure(
            logger,
            flow_key=FLOW_KEY,
            step=stage,
            error=detail,
            hwnd=hwnd,
            game_key=GAME_KEY,
            ocr_results=list(results or []),
            ocr_sample=sample,
            extra={"kind": "ingame_flow"},
        )
    except Exception as exc:  # noqa: BLE001 - 取证旁路自身失败不能影响失败收口
        logger.debug("%s 落取证失败: %s", LOG_TAG, exc)


def _fail(logger: logging.Logger, hwnd, stage: str, detail: str,
          results: Sequence[Dict]) -> Tuple[bool, str]:
    _record_failure(logger, hwnd, stage, detail, results)
    logger.warning("%s %s：%s", LOG_TAG, stage, detail)
    return False, detail


def _remaining(deadline: float, cap: float) -> float:
    return max(1.0, min(float(cap), float(deadline - time.time())))


# ── 分步流程 ──────────────────────────────────────────────────────────────────

def _recover(logger, hwnd, stop_check, *, max_esc, deadline,
             first_results: Optional[Sequence[Dict]] = None) -> Tuple[bool, str, List[Dict]]:
    """跑 `nshm_youli._recover_to_main_world`（认页再按的归位状态机）。

    状态机从 nshm_youli **模块本体**取、不走 `_youli()` 缝：它的全部 I/O（扫帧 /
    按键 / 等待 / 判页）都由 `ports` 显式注入——套件的假 `_youli()` 命名空间里没有
    这个函数，而走 `ports` 才能让套件对 `lb._ocr / lb._press_escape / lb._sleep / …`
    的打桩继续生效。回赞从干净主世界起手，子页一律不放行（`accept_subpages=False`）。
    """
    from . import nshm_youli

    return nshm_youli._recover_to_main_world(
        logger, hwnd, stop_check,
        accept_subpages=False, max_esc=max_esc, what="主世界",
        deadline=deadline, budget_detail="回赞总预算已耗尽（未回到主世界）",
        ports=_recovery_ports(), first_results=first_results,
    )


def _back_to_main_world(logger, hwnd, stop_check, deadline,
                        results: Optional[List[Dict]] = None) -> Tuple[bool, str, List[Dict]]:
    """ESC 退回主世界（HUD 锚点/等级行判定，系统菜单关掉即到），带画面不变熔断。

    归位规则在 `nshm_youli._recover_to_main_world`（认页再按：判不出先连扫、看到
    系统菜单就关、菜单只压在主世界上所以关掉即到）。调用方已有当帧（`results`）时
    直接拿它当第一帧，省一次 OCR。
    """
    return _recover(logger, hwnd, stop_check, max_esc=BACK_TO_MAIN_ESC_TRIES,
                    deadline=deadline, first_results=results)


def _ensure_main_world(logger, hwnd, stop_check, deadline) -> Tuple[bool, str, List[Dict]]:
    """起点必须是主世界（04 篇统一口径）；已在则直接放行。

    归位规则在 `nshm_youli._recover_to_main_world`。起手就压着上一条流程留下的系统
    菜单时，第一下 ESC 是「关菜单」——关掉即到主世界（2026-12-20 #950：菜单留在
    屏上，旧实现连按 4 下开关、每次都判「仍不在主世界」）。
    """
    return _recover(logger, hwnd, stop_check, max_esc=ESC_RECOVER_TRIES, deadline=deadline)


def _open_esc_menu(logger, hwnd, stop_check, deadline) -> Tuple[bool, str, List[Dict]]:
    """主世界 → ESC 系统菜单，允许多按几下（第一下可能只是关掉残留层）。

    2026-12-19 事故复盘（`flow_failures/20261219_134717_NSHM_LIKE_BACK_进入个人主页`）：
    取证帧是**干净主世界**，菜单没出现、主页/记录也没有。根因是前一条流程（日课/战令）
    收尾只按 HUD 判「已回大世界」（`nshm_youli._back_to_main_world` 命中 HUD 就直接返回，
    一下 ESC 都不按；`nshm_battle_pass.back_to_main` 也只认 HUD 双帧），而拍照模式/领奖
    浮层/说明层这类残留**不挡 HUD**——三处判据同时被骗过。于是回赞起手那**唯一一次**
    ESC 被拿去关残留层，`MENU_OPEN_WAIT_SEC` 苦等 10s 也等不到菜单，就判失败。

    现在改成：`MENU_ESC_ATTEMPTS`（5）次为上限，每次按完等 `MENU_ESC_WAIT_SEC`（5s），
    第 1 下关残留层、第 2 下开菜单；**画面与上一次完全相同（且已按 ≥2 下）即停**——那不
    是残留层，是 ESC 没被游戏收到（前台不是游戏窗口 / 吞键），继续按只会把自己关进未知
    页面（04 篇「ESC 不是万能的」同口径，与 `_back_to_main_world` 的熔断一致）。
    """
    results = _ocr(logger, hwnd)
    if _is_esc_menu_page(results):
        return True, "系统菜单已开", results
    prev_sig = tuple(_texts(results))
    for attempt in range(1, MENU_ESC_ATTEMPTS + 1):
        if _stopped(stop_check):
            return False, "用户停止", results
        if time.time() > deadline:
            return False, "回赞总预算已耗尽（等系统菜单前）", results
        logger.info("%s ESC 尝试打开系统菜单（第 %d 次）", LOG_TAG, attempt)
        _press_escape(logger)
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
        ok, results = _wait_page(
            logger, hwnd, _is_esc_menu_page, stop_check,
            _remaining(deadline, MENU_ESC_WAIT_SEC),
        )
        if ok:
            return True, f"ESC {attempt} 次打开系统菜单", results
        if _stopped(stop_check):
            return False, "用户停止", results
        sig = tuple(_texts(results))
        if sig == prev_sig and attempt >= 2:
            return False, (
                f"按 ESC {attempt} 次后没认出系统菜单（自断经脉/脱卡/扭蛋机/"
                f"抽奶茶券 ≥2；连续两次画面相同，按「ESC 没被游戏收到/已在最上层仍无"
                f"菜单」处理，停手不乱按）"
            ), results
        prev_sig = sig
    return False, (
        f"按 ESC {MENU_ESC_ATTEMPTS} 次后仍没认出系统菜单"
        "（自断经脉/脱卡/扭蛋机/抽奶茶券 ≥2）"
    ), results


def _open_self_profile(logger, hwnd, stop_check, deadline) -> Tuple[bool, str, List[Dict]]:
    """主世界 → ESC 系统菜单 → 点「主页」→ 自己的个人主页（等到详情按钮出现）。"""
    ok, detail, results = _open_esc_menu(logger, hwnd, stop_check, deadline)
    if not ok:
        return False, detail, results
    logger.info("%s %s", LOG_TAG, detail)

    home = _find_label_item(results, HOME_TEXTS, exclude_substrings=HOME_EXCLUDE_TEXTS)
    if home is None:
        return False, "系统菜单里没找到「主页」入口", results
    pt = label_point(home, "主页")
    logger.info("%s 点系统菜单「主页」@ (%.0f, %.0f)", LOG_TAG, pt[0], pt[1])
    if not _click_point(logger, pt):
        return False, "点「主页」失败（前台归属闸拒绝/坐标异常）", results
    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", results

    ok, results = _wait_page(
        logger, hwnd, _is_self_profile_page, stop_check,
        _remaining(deadline, SELF_PROFILE_WAIT_SEC),
    )
    if _stopped(stop_check):
        return False, "用户停止", results
    if not ok:
        return False, "点「主页」后没认出自己的个人主页（名片/编辑/朋友圈/热度）", results
    return True, "已进入个人主页", results


def _open_like_records(logger, hwnd, stop_check, deadline,
                       results: List[Dict]) -> Tuple[bool, str, List[Dict]]:
    """个人主页 → 「详情」展开 → 点「记录」→ 点赞记录弹窗。"""
    if not _is_profile_detail_page(results):
        detail_btn = _find_label_item(results, DETAIL_TEXTS)
        if detail_btn is None:
            # 顶部按钮可能比页面主体晚一拍渲染：短暂等一眼「详情」出现再判缺失
            ok, results = _wait_page(
                logger, hwnd,
                lambda res: _is_self_profile_page(res)
                and _find_label_item(res, DETAIL_TEXTS) is not None,
                stop_check, _remaining(deadline, 5.0),
            )
            if _stopped(stop_check):
                return False, "用户停止", results
            detail_btn = _find_label_item(results, DETAIL_TEXTS) if ok else None
        if detail_btn is None:
            return False, "个人主页上没找到「详情」按钮", results
        pt = label_point(detail_btn, "详情")
        logger.info("%s 点「详情」展开面板 @ (%.0f, %.0f)", LOG_TAG, pt[0], pt[1])
        if not _click_point(logger, pt):
            return False, "点「详情」失败（前台归属闸拒绝/坐标异常）", results
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
        ok, results = _wait_page(
            logger, hwnd, _is_profile_detail_page, stop_check,
            _remaining(deadline, DETAIL_WAIT_SEC),
        )
        if _stopped(stop_check):
            return False, "用户停止", results
        if not ok:
            return False, "点「详情」后没展开（贡献总排名/贡献周排名/记录/求赞 ≥2）", results

    record_btn = _find_label_item(
        results, RECORD_BUTTON_TEXTS, exclude_substrings=RECORD_BUTTON_EXCLUDE_TEXTS)
    if record_btn is None:
        ok, results = _wait_page(
            logger, hwnd,
            lambda res: _is_profile_detail_page(res)
            and _find_label_item(
                res, RECORD_BUTTON_TEXTS,
                exclude_substrings=RECORD_BUTTON_EXCLUDE_TEXTS) is not None,
            stop_check, _remaining(deadline, DETAIL_WAIT_SEC),
        )
        if _stopped(stop_check):
            return False, "用户停止", results
        if ok:
            record_btn = _find_label_item(
                results, RECORD_BUTTON_TEXTS, exclude_substrings=RECORD_BUTTON_EXCLUDE_TEXTS)
    if record_btn is None:
        return False, "详情面板上没找到「记录」按钮", results
    pt = label_point(record_btn, "记录")
    logger.info("%s 点「记录」打开点赞记录 @ (%.0f, %.0f)", LOG_TAG, pt[0], pt[1])
    if not _click_point(logger, pt):
        return False, "点「记录」失败（前台归属闸拒绝/坐标异常）", results
    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", results
    ok, results = _wait_page(
        logger, hwnd, _is_like_record_page, stop_check,
        _remaining(deadline, RECORD_WAIT_SEC),
    )
    if _stopped(stop_check):
        return False, "用户停止", results
    if not ok:
        return False, "点「记录」后没打开点赞记录弹窗", results
    return True, "已打开点赞记录", results


def _reenter_like_records(logger, hwnd, stop_check, deadline,
                          results: Sequence[Dict]) -> Tuple[bool, str, List[Dict]]:
    """回到「点赞记录」弹窗——点「进入个人主页」后被弹回主世界 / 卡片被关掉时用。

    仍在点赞记录页就直接放行；否则按统一链路重走 主世界 → ESC → 主页 → 详情 → 记录
    （复用 `_ensure_main_world` / `_open_self_profile` / `_open_like_records`，不另写一套）。
    返回 (ok, 说明, 当帧 OCR)；失败时说明点明卡在哪一段，由调用方收口取证。
    """
    if _is_like_record_page(results):
        return True, "仍在点赞记录页", list(results)
    ok, detail, results = _ensure_main_world(logger, hwnd, stop_check, deadline)
    if not ok:
        return False, f"回主世界失败（{detail}）", results
    ok, detail, results = _open_self_profile(logger, hwnd, stop_check, deadline)
    if not ok:
        return False, f"重进个人主页失败（{detail}）", results
    ok, detail, results = _open_like_records(logger, hwnd, stop_check, deadline, results)
    if not ok:
        return False, f"重开点赞记录失败（{detail}）", results
    return True, "已重进点赞记录", results


def _like_back_one(logger, hwnd, entry: Dict, stop_check, deadline,  # noqa: C901
                   *, _allow_reenter: bool = True):
    """处理一条当天点赞记录：头像 → 弹窗 → 进入个人主页 → 点赞 → ESC 一次回记录。

    返回 (ok, detail, outcome, results)；outcome ∈ {"liked", "already", ""}。
    失败路径先取证再返回；「用户停止」不取证。
    """
    def fail(stage: str, detail: str, results: Sequence[Dict]):
        _record_failure(logger, hwnd, stage, detail, results)
        logger.warning("%s %s：%s", LOG_TAG, stage, detail)
        return False, detail, "", list(results or [])

    results = _ocr(logger, hwnd)
    popup = _find_label_item(results, ENTER_PROFILE_TEXTS)
    if popup is None:
        avatar_pt = entry.get("avatar_point") or (0.0, 0.0)
        for attempt in range(1, AVATAR_CLICK_ATTEMPTS + 1):
            if _stopped(stop_check):
                return False, "用户停止", "", results
            if time.time() > deadline:
                return fail("点头像", "回赞总预算已耗尽（等待弹窗前）", results)
            if attempt > 1:
                # 重试前先重扫一眼：弹窗可能刚好在上一轮超时后渲染出来，别又点头像把它关掉
                results = _ocr(logger, hwnd)
                popup = _find_label_item(results, ENTER_PROFILE_TEXTS)
                if popup is not None:
                    break
            logger.info("%s 点记录头像（第 %d 次）@ (%.0f, %.0f)", LOG_TAG, attempt,
                        avatar_pt[0], avatar_pt[1])
            if not _click_point(logger, avatar_pt):
                return fail("点头像", "点击记录头像失败（前台归属闸拒绝/坐标异常）", results)
            if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止", "", results
            ok, results = _wait_page(
                logger, hwnd,
                lambda res: _find_label_item(res, ENTER_PROFILE_TEXTS) is not None,
                stop_check, _remaining(deadline, POPUP_WAIT_SEC),
            )
            if _stopped(stop_check):
                return False, "用户停止", "", results
            popup = _find_label_item(results, ENTER_PROFILE_TEXTS)
            if popup is not None:
                break
        if popup is None:
            return fail(
                "点头像",
                f"点头像 {AVATAR_CLICK_ATTEMPTS} 次都没弹出「进入个人主页」",
                results,
            )

    pt = label_point(popup, "进入个人主页")
    logger.info("%s 点弹窗「进入个人主页」@ (%.0f, %.0f)", LOG_TAG, pt[0], pt[1])
    if not _click_point(logger, pt):
        return fail("进入个人主页", "点「进入个人主页」失败（前台归属闸拒绝/坐标异常）", results)
    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", "", results
    ok, results = _wait_page(
        logger, hwnd,
        lambda res: _is_other_profile_page(res)
        and like_button_state(res)[0] != "unknown",
        stop_check, _remaining(deadline, OTHER_PROFILE_WAIT_SEC),
    )
    if _stopped(stop_check):
        return False, "用户停止", "", results
    if not ok:
        if _is_other_profile_page(results):
            return fail("进入个人主页", "他人个人主页上没找到「点赞/已赞」按钮", results)
        if _allow_reenter:
            # 2026-12-22 12:32 #995（flow_failures 20261222_123217_NSHM_LIKE_BACK_进入个人主页）：
            # 第 1 条回赞成功；第 2 条点了弹窗「进入个人主页」后约 2s 画面整块退回主世界
            # （点赞记录弹窗也一起关了，HUD 挂机淡出，12s 后只剩 4 个玩家名牌），等满
            # OTHER_PROFILE_WAIT_SEC 认不出对方主页就落红。点完就退属一次性的界面竞态
            # （卡片/跳转没接上），不是「进不去」：重进点赞记录再试这一条一次（只重试一次，
            # 预算由 deadline 兜底），仍不行照旧取证，不连点、不假成功。
            logger.warning(
                "%s 点「进入个人主页」后没站住（画面不是对方主页，可能被弹回主世界/列表），"
                "重进点赞记录重试该条（仅一次）",
                LOG_TAG,
            )
            back_ok, back_detail, back_results = _reenter_like_records(
                logger, hwnd, stop_check, deadline, results)
            if _stopped(stop_check):
                return False, "用户停止", "", results
            if back_ok:
                logger.info("%s %s，重试该条", LOG_TAG, back_detail)
                return _like_back_one(logger, hwnd, entry, stop_check, deadline,
                                      _allow_reenter=False)
            return fail(
                "进入个人主页",
                "点「进入个人主页」后没认出对方个人主页（加为好友/私聊/打赏）；"
                f"重进点赞记录失败：{back_detail}",
                back_results,
            )
        return fail(
            "进入个人主页",
            "点「进入个人主页」后没认出对方个人主页（加为好友/私聊/打赏）"
            "（重进点赞记录重试 1 次仍失败）",
            results,
        )

    state, btn = like_button_state(results)
    if state == "ambiguous" and btn is not None:
        # 首字被装饰压掉：裁按钮左段免检测识别，能读出「已/点」再决定，读不出不盲点。
        state = _resolve_like_state(logger, hwnd, btn)
    if state == "liked":
        outcome = "already"
        logger.info("%s 对方主页已是「已赞」，跳过（不重复点）", LOG_TAG)
    elif state == "todo" and btn is not None:
        like_pt = like_click_point(btn)
        logger.info("%s 点对方主页「点赞」@ (%.0f, %.0f)", LOG_TAG, like_pt[0], like_pt[1])
        if not _click_point(logger, like_pt):
            return fail("点赞", "点「点赞」失败（前台归属闸拒绝/坐标异常）", results)
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", "", results

        def verify_liked(res: Sequence[Dict]) -> bool:
            """验证轮询：整窗读不出时同样做首字复核，别把丢字当成没点上。"""
            now, now_item = like_button_state(res)
            if now == "liked":
                return True
            if now == "ambiguous" and now_item is not None:
                return _resolve_like_state(
                    logger, hwnd, now_item, verbose=False) == "liked"
            return False

        ok, results = _wait_page(
            logger, hwnd, verify_liked, stop_check,
            _remaining(deadline, LIKE_VERIFY_WAIT_SEC),
        )
        if _stopped(stop_check):
            return False, "用户停止", "", results
        if not ok:
            now_state, now_item = like_button_state(results)
            if now_state == "ambiguous" and now_item is not None:
                now_state = _resolve_like_state(
                    logger, hwnd, now_item, verbose=False)
            reason = (
                "仍显示「点赞」" if now_state == "todo"
                else "读不到点赞状态（OCR 丢字，首字复核也未读出「已赞」）"
            )
            return fail(
                "点赞",
                f"点「点赞」后没等到「已赞」确认（{reason}，未写成功）",
                results,
            )
        outcome = "liked"
        logger.info("%s 已确认变成「已赞」", LOG_TAG)
    elif state == "ambiguous":
        return fail(
            "点赞",
            "点赞按钮状态读不出（OCR 丢字，只读到「赞/费…」；首字复核也未读出"
            "「已赞/点赞」，不盲点，防止误触取消赞）",
            results,
        )
    else:
        return fail("点赞", "他人个人主页上没找到可点的「点赞」按钮", results)

    # 用户口径：ESC 一次回到点赞记录页面。只按一次，没回来就诚实失败。
    _press_escape(logger)
    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", "", results
    ok, results = _wait_page(
        logger, hwnd, _is_like_record_page, stop_check,
        _remaining(deadline, RETURN_RECORD_WAIT_SEC),
    )
    if _stopped(stop_check):
        return False, "用户停止", "", results
    if not ok:
        return fail("返回点赞记录", "按 ESC 一次后没回到「点赞记录」页面", results)
    return True, "", outcome, results


def _close_records_to_main(logger, hwnd, stop_check, deadline,
                           results: Optional[List[Dict]] = None) -> Tuple[bool, str, List[Dict]]:
    """关掉点赞记录弹窗（ESC，最多两次）并退回主世界。"""
    results = list(results) if results is not None else _ocr(logger, hwnd)
    for _ in range(2):
        if _stopped(stop_check):
            return False, "用户停止", results
        if not _is_like_record_page(results):
            break
        if time.time() > deadline:
            return False, "回赞总预算已耗尽（关闭弹窗前）", results
        _press_escape(logger)
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
        results = _ocr(logger, hwnd)
    return _back_to_main_world(logger, hwnd, stop_check, deadline, results)


def run_like_back(  # noqa: C901
    logger: logging.Logger,
    hwnd: int,
    step: Optional[dict] = None,
    *,
    scales=None,
    confidences=None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """逆水寒「回赞」：主世界 → ESC → 主页 → 详情 → 记录 → 逐条回赞 → 回主世界。

    只处理**当天**（本地日期）的点赞记录；已赞的跳过。成功只认对方主页 OCR 出现
    「已赞」。返回 (是否成功, 说明)。失败路径落 flow_failures（NSHM_LIKE_BACK）。
    """
    step = dict(step or load_like_back_step(logger) or {})
    try:
        timeout = max(30.0, float(step.get("timeout_sec") or DEFAULT_TIMEOUT_SEC))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SEC
    try:
        max_likes = max(1, int(step.get("max_likes") or MAX_LIKES_DEFAULT))
    except (TypeError, ValueError):
        max_likes = MAX_LIKES_DEFAULT
    deadline = time.time() + timeout

    rect = _rect(hwnd)
    if not rect:
        return _fail(logger, hwnd, "窗口区域", "窗口区域取不到（最小化/句柄失效），无法开始回赞", [])
    if _stopped(stop_check):
        return False, "用户停止"

    ok, detail, results = _ensure_main_world(logger, hwnd, stop_check, deadline)
    if not ok:
        if detail == "用户停止":
            return False, detail
        return _fail(logger, hwnd, "定位主世界", detail, results)
    logger.info("%s %s", LOG_TAG, detail)

    ok, detail, results = _open_self_profile(logger, hwnd, stop_check, deadline)
    if not ok:
        if detail == "用户停止":
            return False, detail
        return _fail(logger, hwnd, "进入个人主页", detail, results)
    logger.info("%s %s", LOG_TAG, detail)

    ok, detail, results = _open_like_records(logger, hwnd, stop_check, deadline, results)
    if not ok:
        if detail == "用户停止":
            return False, detail
        return _fail(logger, hwnd, "打开点赞记录", detail, results)
    logger.info("%s %s", LOG_TAG, detail)

    today = _today_key()
    processed: Dict[str, str] = {}
    total_today = 0
    liked_now = 0
    already_liked = 0
    rounds = 0
    while True:
        if _stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            return _fail(logger, hwnd, "回赞轮次",
                         f"超过总预算 {timeout:.0f}s（已处理 {len(processed)} 条）", results)
        entries = parse_like_records(results, rect, today=today)
        today_entries = [e for e in entries if e.get("is_today")]
        total_today = max(total_today, len(today_entries))
        pending = [e for e in today_entries if e["key"] not in processed]
        if not pending:
            break
        if rounds >= max_likes:
            return _fail(logger, hwnd, "回赞轮次",
                         f"当天记录超过上限 {max_likes} 条，停止空转", results)
        entry = pending[0]
        rounds += 1
        logger.info("%s 回赞第 %d 条（%s）...", LOG_TAG, rounds, entry.get("time_text") or entry["key"])
        ok, detail, outcome, results = _like_back_one(
            logger, hwnd, entry, stop_check, deadline)
        if not ok:
            return False, detail
        processed[entry["key"]] = outcome
        if outcome == "liked":
            liked_now += 1
        elif outcome == "already":
            already_liked += 1

    if total_today <= 0:
        summary = "回赞完成：今日无可回赞记录"
    else:
        summary = (
            f"回赞完成：今日 {total_today} 条，新回赞 {liked_now} 条，"
            f"已赞跳过 {already_liked} 条"
        )

    ok, detail, results = _close_records_to_main(logger, hwnd, stop_check, deadline, results)
    if not ok:
        if detail == "用户停止":
            return False, detail
        return _fail(logger, hwnd, "回大世界", detail, results)
    logger.info("%s %s（%s）", LOG_TAG, summary, detail)
    return True, summary


def load_like_back_step(logger: Optional[logging.Logger] = None) -> Optional[dict]:
    """取 `flow_configs.json` 里 `NSHM_LIKE_BACK` 的 `nshm_like_back` 步骤（无则 None）。

    返回 None 表示流程没配 / `enabled:false` / 没有该步骤：调用方据此跳过回赞并
    留痕，不当失败（缺配置不该把日课/战令收益判红）。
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
        if isinstance(step, dict) and str(step.get("action") or "") == ACTION:
            return dict(step)
    return None
