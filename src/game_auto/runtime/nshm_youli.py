# -*- coding: utf-8 -*-
"""逆水寒手游 日课「游历」日常（2026-12-14 接入，OCR 驱动；模板/候选点可选）。

## 为什么是这个形态

仓库原本只有 `runtime/nshm_launcher.py`（启动+登录接管到主世界），没有任何日常
流程与模板。这条链路的口径见 `docs/conventions/04-game-flows.md` 逆水寒条目
「日课『游历』日常」节：F1 青崖书 → 推荐区「游历」卡 → 游历页看看有没有能做的
（有就点蓝/红任务标记 → 任务卡「前往」→ 屏幕中心连点推进剧情，**选项点掉继续推**，
直到出现「点击空白」结算或退回游历页 → 回游历页复核起始标记已消失）→ 「奖励领取」
→ ESC 回大世界。

**事件是剧情流，不是「点一个选项就算做完」（2026-12-20 实跑纠正）**：当天 18:15
只点到第一个选项「出手」就跑去领挂机收益，脚本自认完成，看板复核出来
「未做卡：游历」。现在选项只是推进手段，完成判据是结果：结算浮层已关闭 +
起始任务标记从地图上消失（`_verify_event_finished`）。

**小镇与游历各走各的路径（2026-12-16 用户口径）**：「子任务没有顺序，是看识别的，
哪个刷出来了做哪个，刷到游历走游历路径，刷到小镇走小镇路径，免得已经刷到其中一个了
还非要刷到另一个浪费时间。」两页虽然同属一个功能模块（左下「小镇 | 游历」双页签），
但在日课推荐区是两张独立的卡，所以：

- 本模块的 `run_youli_daily` / `run_youli_visit` **只管游历**（`run_youli_task` + 领
  「奖励领取」），不为小镇多切一次页签；`ensure_youli_page` 只在模块恰好开在小镇页时
  才切一下。
- 小镇领取抽成 `claim_town_once`（切小镇页 → 「点击领取」/ F2 → 关浮层），由看板
  （`nshm_daily`）点「小镇」卡时调用，**不看任务标记**。
- 游历事件那半步用三档状态（`TASK_DONE` / `TASK_NONE` / `TASK_FAILED`）：**没得做不是
  失败**（地图上今天没有可点标记），只有定位通道坏了或事件卡死才算失败。

因此本模块**不是**一条写死坐标的点击序列，而是「OCR 认页 + 认词点击 + 三处熔断」：

1. 每个页面都有 ≥2 专属标记的判据（`_is_main_world` / `_is_qingyashu_page` /
   `_is_youli_page` / `_is_town_page` / `_is_module_page`，全部登记在
   `tests/suite_page_judgement_policy.py`）。**禁止单词裸判**——「游历」「小镇」
  既出现在青崖书卡片上、也出现在游历页/小镇页的左下双页签上，单词判页必然串。
  其中 `_is_module_page` 只用来判「要不要先点卡片进模块」（游历页/小镇页任一命中即
  已在模块内），不当页面证据用——两页同属一个模块，靠左下双页签互切。
2. 三处熔断：连点有最大点击数 + 总超时；ESC 归位走「认页再按」状态机
   （`_recover_to_main_world`，2026-12-20）：判不出主世界先连扫几帧、看到系统菜单就关、
   总数有上限且连续两下画面不变即停手；每一步推进前查 `stop_check`，长等待可中断。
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
import math
import os
import re
import time
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..settings.paths import TEMPLATES_DIR
import contextlib

LOG_TAG = "[逆水寒游历]"
# flow_configs.json 里的流程键与内建动作名：手动跑（流程运行器 / CLI）与
# 一条龙里串跑（登录接管 → 游历 → 战令）读的是**同一份**配置，改名要两处一起改。
FLOW_KEY = "NSHM_DAILY"
DAILY_ACTION = "nshm_youli"
# 失败取证要跟游戏档案的 game_key 对齐（`games/nshm.py` 的 `game_key="nshm"`）：
# `flow_failures` 表按 game_key 归档/过滤，漏传会写出空 game_key 的行，与战令
# （nshm_battle_pass）和控制器（resolve_game_key）的取证口径不一致。
GAME_KEY = "nshm"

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
# 领取后按钮可能换的文案（机会性判据：实机没见过就当它不存在，主判据是「奖励领取」消失）
YOULI_CLAIMED_TEXTS = ("已领取",)
# 蓝档任务标记模板（2026-12-14 从实机游历页裁的蓝色菱形档位标记；灰度互相关实测
# 本页 1.000 / 小镇页 0.404 / 青崖书 0.465，跨页不串）。步骤没配 marker_templates
# 时走这两张，配了就只认配置的。
#
# **必须给绝对路径**（2026-12-15 修）：原先写的是 "assets/templates/..." 相对串，
# 而 `_locate_marker` 的 exists 判定按进程 CWD 解析。启动器把 CWD 定在仓库上一级
# （scripts/launchers/start_gui_admin.bat 的 `cd /d "%PROJECT_DIR%"`），于是两张图
# 明明在库被判"不存在"，模板通道从上线起一次都没成功过。锚到 TEMPLATES_DIR 后
# 与 CWD 彻底解耦。
DEFAULT_MARKER_TEMPLATES = (
    str(TEMPLATES_DIR / "逆水寒-游历-任务标记-蓝.png"),
    str(TEMPLATES_DIR / "逆水寒-游历-任务标记-蓝2.png"),
)
# 彩色模板匹配的尺度/阈值兜底：显式入参 > flow_configs NSHM_DAILY 的
# match_scales / match_confidences > 这里的模块默认（与 runner 默认同源）。
# 2026-12-17 修：以前入口默认 scales=None 原样透传给 _locate_template_in_window，
# 在 `for scale in scales` 抛 TypeError 被外层包装成「彩色模板匹配异常」，
# 于是彩色模板通道一次都没真正执行过。
DEFAULT_MATCH_SCALES = (1.0, 1.25, 0.8)
DEFAULT_MATCH_CONFIDENCES = (0.9, 0.85, 0.8)
TOWN_TAB_TEXTS = ("小镇",)
TOWN_CLAIM_TEXTS = ("点击领取",)
# 小镇页左下「小镇 / 游历」双页签里的另一半（小镇在左、游历在右）。
YOULI_TAB_TEXTS = ("游历",)

# ── 模块内两半的状态 ────────────────────────────────────────────────────────
# 小镇/游历两页是同一模块，一趟走完的状态按半步记，调用方（看板）据此决定要不要
# 再单独进一次模块。`TASK_NONE` 是**空态不是失败**：地图上今天没有可做的游历事件。
TASK_DONE = "done"
TASK_NONE = "none"
TASK_FAILED = "failed"
TASK_SKIPPED = "skipped"
# `_open_task_card` 的失败文案里出现这个片段 = 定位通道真的试过（点过候选点 / 模板
# 命中过），只是没等到任务卡 → 按「今天没得做」跳过；否则（没有通道 / 模板文件缺失
# / 模板匹配异常）是配置或依赖问题，要如实失败。
TASK_ATTEMPT_HINT = "尝试："

# ── 区域（窗口比例，x0/y0/x1/y1）─────────────────────────────────────────────
# 以下三处都用 2026-12-14 手采帧（1919×1079）核对过：框内确实含目标文字。
# 「奖励领取」在游历页右下、「行囊设置」右侧（框内含两者）。
REWARD_CLAIM_REGION_FRAC = (0.55, 0.80, 1.0, 1.0)
# 「小镇」页签在左下角「小镇 / 游历」双页签里。
TOWN_TAB_REGION_FRAC = (0.0, 0.70, 0.30, 1.0)
# 左下页签条是**竖排**两字标签，检测头可能整词读出、也可能拆成上下两字：
# 2026-12-22 #984 取证帧（小镇页）读成「小镇 + 游 + 历」，2026-12-14 手采游历帧
# 反过来读成「小 + 镇 + 游历」。所以页签判据必须按「字齐不齐 + 位置对不对」认，
# 不能只认整词——整词不稳定是这两页的常态，不是偶发漏读。
TAB_LABELS = ("小镇", "游历")
# 竖排拆字的几何约束（实测两字 x 差 0.0006、y 间距 0.033）：只有上下对齐、间距在
# 这个区间的两字才允许拼回一个标签，避免把聊天/浮层里散落的单字拼成页签。
TAB_STACK_DX_MAX = 0.02
TAB_STACK_DY_RANGE = (0.012, 0.065)
# 页签条里的标签都是 1~2 字；更长的是聊天行/公告，不参与页签判定。
TAB_LABEL_MAX_LEN = 3
# 小镇页「F2 点击领取」在右上（同帧：右上角金色按钮）。判定失败就按 optional 跳过。
TOWN_CLAIM_REGION_FRAC = (0.60, 0.02, 1.0, 0.35)
# 对话选项列的 x 下限：只用于「画面已停住」之后的候选查找。
OPTION_X_MIN_FRAC = 0.55
# ── 对话选项候选过滤（2026-12-27 #1075 事故）────────────────────────────────
# 事故：`_find_option` 的兜底通道是「x ≥ OPTION_X_MIN_FRAC 的最上面一条 OCR 文本」，
# 排除表只有页面词、没有数值/资源栏过滤 → 剧情交付页右上角铜钱余额「378.9万」
# @ (1773,55) 被当成选项 4 点下去，点开「纹玉寄售」面板（#1075），随后盲点 120 次。
# 规则：① 顶部资源栏（y < 选项区下限）一律不认；② 纯数值/货币格式不是选项；
#       ③ 选项优先认「右下角按钮区短按钮 / 短按钮白名单」，option_texts 只作补充；
#       ④ 都没有才退回旧的右栏兜底（同样先过 ①②）。
OPTION_Y_MIN_FRAC = 0.12
# 归一化后（去空白/小写）匹配纯数字/货币：378.9万 / 1.7亿 / 2000/2000 / 39 / 4。
_OPTION_NUMERIC_RE = re.compile(
    r"^[+\-＋－]?[0-9０-９]+(?:[.,，。/／:：][0-9０-９]+)*[万亿wWkK]?$"
)
# 右下角按钮区（1920x1080 实机帧：「出示」@ (1620,962) → 比例 (0.844,0.891)）。
OPTION_BUTTON_REGION_FRAC = (0.55, 0.70, 1.0, 1.0)
# 按钮区里只认短按钮文案（「出示」2 字）；说明句「赔偿2000交子给樊掌柜」11 字不算。
OPTION_BUTTON_MAX_LEN = 6
# 短按钮白名单（整串精确匹配，不搞子串）——剧情交互里的确认/提交类按钮。
OPTION_BUTTON_WHITELIST = (
    "出示", "提交", "上交", "交付", "给予", "确定", "确认", "继续", "前往",
)
# ── 右侧立绘脚下的角色名牌不是选项（2026-12-28 #1096 事故）──────────────────
# 事故：杭州·念平安对话停在分支选项「供灯一盏」@ (0.651, 0.440)，右侧立绘脚下的
# 角色名牌「凤栖梧」@ (0.787, 0.757) 只有 3 个字、正好落进右下按钮区的短文本闸门
# (x≥0.55, y≥0.70, ≤6 字) → 被当成选项点了 12 次（画面无变化 → 熔断）。
# 名牌判据：短文本（≤5 字）+ 右半（x≥0.70）+ 紧贴台词行上方一小段。
# 台词行 = 较长（≥8 字）、水平居中（x 0.25~0.65）、位于下半部（y≥0.55）的句子；
# 读不到台词行时退到固定带 (0.68, 0.80)。
NAMEPLATE_X_MIN_FRAC = 0.70
NAMEPLATE_MAX_LEN = 5
NAMEPLATE_Y_BAND_FALLBACK = (0.68, 0.80)
NAMEPLATE_ABOVE_DIALOGUE = (0.16, 0.02)  # 台词行往上 (最多 0.16, 至少 0.02)
DIALOGUE_LINE_MIN_LEN = 8
DIALOGUE_LINE_X_RANGE = (0.25, 0.65)
DIALOGUE_LINE_Y_MIN_FRAC = 0.55
# 选项点下去画面无变化（判为误识别候选）：OCR 区域数会抖动（噪声单字 7 时有时无），
# 比较时先滤掉单字噪声再看文本集合重合度；接近 1.0 才算同一画面（真推进至少会换
# 一句台词）。
FRAME_SAME_SIG_MIN_LEN = 2
FRAME_SAME_OVERLAP_RATIO = 0.9
# 无效候选键的几何粒度（窗口比例 × 50 → 约 38px on 1920 宽，容忍 OCR 框抖动）。
_OPTION_KEY_GRID = 50
# 选项点下去之后页面漂到别的界面（#1075：寄售页 47~53 个文本区域，正常剧情帧 5~9 个）：
# 命中任一 UI 专属词，或 OCR 区域数 ≥ 30 → 非剧情页，不许原地盲点。
#   ① 寄售/交易页：先按 ESC 回退（用户 2026-12-27 口径「停在寄售/交易页就按 ESC 回退」；
#      实机 #1077 第一下 ESC 就能关掉寄售面板露出「出示物品」），最多 `CONSIGN_ESC_LIMIT` 次；
#   ② 其它非剧情页（中性 30+ 区域页面等）：立即判失败并拿当帧取证。
FOREIGN_PAGE_MARKERS = (
    "寄售汇率", "我的寄售", "纹玉寄售", "纹玉购买", "汇率设置", "寄售记录",
    "当前最低汇率",
)
FOREIGN_PAGE_MIN_REGIONS = 30
# 寄售/交易页判据：上列专属词命中 ≥ `CONSIGN_PAGE_MIN_MARKERS` 条（实机帧命中 5 条：
# 寄售汇率/我的寄售/纹玉寄售/纹玉购买/汇率设置/寄售记录/当前最低汇率）。
CONSIGN_PAGE_MARKERS = FOREIGN_PAGE_MARKERS
CONSIGN_PAGE_MIN_MARKERS = 2
# 停在寄售/交易页最多按几次 ESC 回退；仍退不出去才熔断判失败（不无限连按 ESC）。
CONSIGN_ESC_LIMIT = 3
# 点空白的落点（避开中央结算卡与右侧选项列）。
DEFAULT_BLANK_POINT_FRAC = (0.08, 0.50)

# ── 活动宣传弹窗（「新活动速递」；2026-12-27 实机事故）──────────────────────
# 事故：新活动「最美的相逢·2027 国风虚拟演唱会」——点「游历」卡进模块后弹「新活动
# 速递」宣传窗（奖励预览 / 立即参与 / 下次更新前不再弹出 + 右上菱形 ✕），把游历
# 地图中央整个盖住 → 任务标记彩色模板匹配不到，报「彩色模板未命中」；弹窗没关，
# 同一帧连带把 100 进度 / 周活跃奖励 / 探域寻珍 / 收尾读板全带红（14:28、14:44 两次）。
# 口径：`games/nshm.py` 的「活动弹窗不代点」是**不点「立即参与」**（会跳活动页），
# 不是放任它挡路。现在按特征字识别后只做两件事：勾「下次更新前不再弹出」+ 点 ✕；
# 关掉必须 OCR 复核特征字消失才算成功，关不掉如实报红并取证。
# 几何实测（20261227_142859_NSHM_DAILY_打开任务.jpg，1920x1080 帧）：
#   ✕ 菱形关闭钮 框 1692~1746 x 146~199，中心 (1719,172) → 窗内比例 (0.8958,0.1593)
#   勾选框 框 1426~1460 x 935~969，中心 (1443,952) → 窗内比例 (0.7516,0.8815)；
#   勾选框紧挨文字左侧：「下次更新前不再弹出」文字框左缘 x=1472，中心距左缘 29px。
ACTIVITY_POPUP_TITLE_TEXTS = ("新活动速递", "活动速递")
ACTIVITY_POPUP_MARKER_TEXTS = ("奖励预览", "立即参与", "下次更新前不再弹出")
ACTIVITY_POPUP_CHECKBOX_TEXT = "下次更新前不再弹出"
ACTIVITY_POPUP_CLOSE_FRAC = (0.8958, 0.1593)
ACTIVITY_POPUP_CHECKBOX_FRAC = (0.7516, 0.8815)
ACTIVITY_POPUP_CHECKBOX_OFFSET_PX = 29
# 圆角勾选框中心到文字中心的水平距离（1920 宽基准；OCR 没给 box 时的兜底）
ACTIVITY_POPUP_CHECKBOX_OFFSET_FROM_CENTER_PX = 174
# 一次关闭最多点几次 ✕：每点一次等冷却后 OCR 复核一次，仍读到特征字才补点
ACTIVITY_POPUP_DISMISS_LIMIT = 3
# 单次 _wait_page 里最多尝试关闭几次活动弹窗（helper 内部已含 3 次 ✕ 重试）
ACTIVITY_POPUP_WAIT_ATTEMPTS = 1

# ── 剧情「出示物品」交付界面（2026-12-27 实机 #1075~#1079）──────────────────
# 事故：日课游历事件点完「乖乖赔钱」后游戏弹出这一屏——左上标题「出示物品」、右下
# 道具 2000/2000 + 「赔偿2000交子给樊掌柜」+ 金色「出示」按钮。它**既不吃屏幕
# 中央连点**（剧情推进一直点不动）、**也不吃 ESC**（#1077 两下 ESC 画面不变）：
#   ① `_advance_dialogue` 停住后按右侧栏找选项，把右上角货币 HUD「378.9万」误当
#      选项点掉 → 打开「纹玉寄售」面板 → 中心连点 120 次熔断（#1075/#1076）；
#   ② 之后 `_recover_to_main_world` ESC 2 次：第一下关掉寄售面板露出本屏，第二下
#      无效 → 「ESC 2 次画面未变化」，战令前置检查（#1078）与回赞（#1079）被同一
#      屏连坐，整条逆水寒链路全挂。
# 唯一正确动作：点「出示」按钮把道具交出去，剧情继续走。判据 = 标题「出示物品」
# AND 按钮整串「出示」双证据（实机失败帧 onnxocr v6：标题 conf 1.00、按钮 conf 1.00，
# 同帧另有「2000/2000」「赔偿2000交子给樊掌柜」「1.7亿」「378.9万」）。
SHOW_ITEM_TITLE_TEXTS = ("出示物品",)
SHOW_ITEM_BUTTON_TEXT = "出示"
# 按钮只认短的整串「出示」：左上标题「出示物品」与说明行都更长，不会误配成按钮
SHOW_ITEM_BUTTON_MAX_LEN = 4
# 一次流程里最多点几次「出示」（防卡在同一屏反复点）：正常一屏交付点一次就过
SHOW_ITEM_CLICK_LIMIT = 3

# ── 点了没生效的选项（2026-12-28 #1096）─────────────────────────────────────
# 事故：游历事件「杭州 · 念平安」对话页把**立绘旁的名牌「凤栖梧」**(1512,818) 当成
# 「右下角按钮区的短按钮」点掉 12 次（`_find_option` 第 2 档），真正的选项
# 「供灯一盏」(1250,475) 一直在右栏第 4 档没被选中——点到名牌画面一字不变，
# 旧实现又在点完选项后把 `last_texts` 清空，于是每拍都重新挑同一个名牌直到熔断。
# 规则：点完选项扫到的新帧文本与点击前完全一致 = 这一下没生效 → 等
# `OPTION_EFFECT_SETTLE_SEC` 再确认一帧，仍一样就把它记进 `ineffective_options`
# 不再回点，`_find_option` 换下一个候选（没别的候选由 STALL_LIMIT 熔断，不原地点 12 次）。
OPTION_EFFECT_SETTLE_SEC = 1.0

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
# 剧情选项最多点几次（2026-12-20）：选项点完要继续推，不能像旧实现那样点一次就
# 当事件做完；但也不能无限点——12 次已经够走完一串剧情分支，超了就是卡死。
MAX_OPTION_CLICKS = 12
# 事件做完复核：起始任务标记应当从地图上消失。同位置 ±这么多像素内还能匹配到，
# 就当是**同一个标记还在**（地图上可能同时有好几个事件标记，不能只说"还匹配得到"）。
MARKER_SAME_RADIUS_PX = 90.0
# ESC 兜底：按这么多次仍不动就判卡死（04 篇「ESC 不是万能的」要求熔断）。
# 2026-12-20 由 3 提到 5：系统菜单一个来回要两下（开 + 关），起手若是「残留层 +
# 读不出 HUD 的主世界」就是 关残留层 → 开菜单 → 关菜单 三下，3 下刚好不够。
ESC_RETRY_LIMIT = 5
# 主世界 HUD 在 OCR 里是**逐帧闪烁**的（2026-12-20 实测 #948/#949/#950 同一屏连扫
# 三帧）：底部等级行分别读成「99 + (28)级」「(28)级」「整行漏检」，HUD 键位提示进
# 主世界几分钟后淡成半透明更是整帧读不到。判不出主世界时先连扫这几帧，任一帧命中
# 就认，全漏才动 ESC——在主世界上多按一下 ESC 就是开关一轮菜单。
MAIN_SAMPLE_FRAMES = 3
MAIN_SAMPLE_INTERVAL_SEC = 0.6
# 打开青崖书最多按几次 F1：F1 是开关，按在已打开的看板上会把它关掉；落在
# 「按丢一次 / 把看板关了」两种情况下都需要再按一次自愈（2026-12-14 实机）。
QINGYASHU_OPEN_ATTEMPTS = 2
_ACTION_COOLDOWN_SEC = 1.2
# 归位状态机遇到领奖浮层（「恭喜获得 / 点击空白*关闭界面」）时，最多点空白关几层：
# 这种浮层 ESC 关不掉（2026-12-22 #987 实测两下 ESC 画面没变），点空白才是它的关法；
# 关几层还在就交回熔断，别把「点了不消失」写成死循环。
POPUP_DISMISS_LIMIT = 3

# ── 副本 / 独立场景退出（2026-12-21 实机 #95x）───────────────────────────────
# 用户口径：「看到右上角地图那里有一个退出没？点那里能离开。这不是大世界，这是一个
# 副本里」。实机帧里角色停在「菠萝农场」副本，HUD（跳跃空格 / 冲刺左Shift / 等级行）
# 与大世界**同形**，F1 在该场景不响应（同帧 F4 战令打得开）——旧实现当成主世界连按两次
# F1 白等 40s，整块日课判红。
#
# 退出按钮 = 小地图左侧那枚「⇥」（方框 + 右箭头），紧挨着信封（邮件）图标。比例按
# 2026-12-21 取证帧（1920x1080 窗口）实测：图标簇 x 1526~1647 / y 190~244，
# 中心 (1586, 217) → 窗内比例 (0.8260, 0.2009)；邮件图标中心 (0.8818, 0.2111) 作旁证。
# 改了版式就在 flow_configs 的步骤里写 `subscene_exit_point_frac` 覆盖，别硬改这里。
EXIT_SUBSCENE_POINT_FRAC = (0.8260, 0.2009)
# 退出后等场景切换落定的秒数（传送/黑屏过渡期间按 F1 会被吞）。
SUBSCENE_EXIT_SETTLE_SEC = 8.0
# 退出/离开的确认框按钮词（**只认右半边**，绝不点左边「取消」——按口径主动留下 = 白跑）。
SUBSCENE_CONFIRM_TEXTS = ("确定", "确认", "离开")
SUBSCENE_CONFIRM_EXCLUDE = ("取消", "否", "暂不", "留下", "留下吧")
# 确认按钮只在这个区域里找：对话框按钮行（避开正文里的「确定离开吗？」这种长句）。
SUBSCENE_CONFIRM_REGION_FRAC = (0.30, 0.25, 1.0, 0.85)
SUBSCENE_CONFIRM_MAX_LEN = 6
# 点了「退出」之后画面到底有没有换场景：比对点击前后两帧的文本集合，对称差 ≥ 这么多条
# 才算换了（副本那一屏的「我的农场1…5 / 菠萝农场·种植入门 / 点击前往」一退就全没了）。
# 为什么要这一步：副本屏与大世界屏在 OCR 上**同形**（HUD 锚点一样），「退出点下去了」
# 与「人真的出来了」必须分开——画面没变化就不补按 F1，别拿第三次 F1 去赌，也别把
# 「点了退出」写成「已经离开」。
SCENE_CHANGE_MIN_TOKENS = 2


# ── 基础工具 ────────────────────────────────────────────────────────────────

def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    try:
        return bool(stop_check and stop_check())
    except Exception:  # noqa: BLE001 - stop_check 是外部注入，异常按「未停止」处理
        return False


def _norm(text: str) -> str:
    """OCR 文本归一化：直接走无依赖的 ocr_text.normalize_ocr_text（全项目同口径）。"""
    from .ocr_text import normalize_ocr_text

    return normalize_ocr_text(text)


def _texts(results: Sequence[Dict]) -> List[str]:
    from .ocr_text import extract_ocr_texts

    return extract_ocr_texts(results, MIN_CONF)


def _count_markers(texts: Sequence[str], words: Iterable[str]) -> int:
    words = tuple(words)
    return sum(1 for w in words if any(_norm(w) in t for t in texts))


def _hit(texts: Sequence[str], words: Iterable[str]) -> bool:
    return _count_markers(texts, words) > 0


def _is_reward_popup(results: Sequence[Dict]) -> bool:
    """这一帧是不是领奖浮层（「恭喜获得」/「点击空白*关闭界面」）。

    与 `classify_page` 的 reward_popup 判据同源，单独抽出来给「等页途中顺手关浮层」
    和归位状态机用——那两处只关心「有没有浮层挡路」，不关心它是哪一页。
    """
    texts = _texts(results)
    return _hit(texts, REWARD_POPUP_TEXTS) or _hit(texts, BLANK_CLOSE_TEXTS)


def _is_activity_popup(results: Sequence[Dict]) -> bool:
    """这一帧是不是「新活动速递」这类活动宣传弹窗（2026-12-27 实机事故：盖住游历页）。

    判据：标题「新活动速递 / 活动速递」任一命中，或内容词「奖励预览 / 立即参与 /
    下次更新前不再弹出」≥2（防 OCR 只漏读剩一个词时把别的页面误判成弹窗）。
    实机失败帧（1920x1080，onnxocr v6）四个词全部稳定读出、conf 0.998~1.0。
    只用于「识别后关掉它 / 日志取证」，不参与页面判定——弹窗后面仍是游历页。
    """
    texts = _texts(results)
    if _hit(texts, ACTIVITY_POPUP_TITLE_TEXTS):
        return True
    return _count_markers(texts, ACTIVITY_POPUP_MARKER_TEXTS) >= 2


def _activity_popup_cleared(results: Sequence[Dict]) -> bool:
    """关闭复核：弹窗特征词任何一个都读不到了才算关掉（比 `_is_activity_popup` 更严）。"""
    texts = _texts(results)
    if _hit(texts, ACTIVITY_POPUP_TITLE_TEXTS):
        return False
    return _count_markers(texts, ACTIVITY_POPUP_MARKER_TEXTS) == 0


def _is_show_item_page(results: Sequence[Dict]) -> bool:
    """剧情「出示物品」交付界面：标题「出示物品」AND 按钮整串「出示」双证据。

    2026-12-27 实机 #1075~#1079：游历事件选完「乖乖赔钱」后弹出这一屏（要交 2000
    交子给樊掌柜）。中央连点推不动、ESC 也退不出去，旧实现停住后去右侧栏找选项，
    把右上角货币 HUD「378.9万」当选项点开了「纹玉寄售」面板，连点 120 次熔断；归位
    状态机两下 ESC 落到这一屏同样判不出，战令/回赞跟着全挂（见 SHOW_ITEM_* 注释）。
    只在「标题 + 独立两字按钮」同时在屏时才认：游历页/青崖书/主世界/对话正文都没有
    这组证据；按钮不认标题串（「出示物品」整串 != 「出示」）。
    """
    if not _hit(_texts(results), SHOW_ITEM_TITLE_TEXTS):
        return False
    return _show_item_button(results) is not None


def _is_consign_page(results: Sequence[Dict]) -> bool:
    """寄售/交易页（「我的寄售 / 纹玉寄售 / 寄售汇率 / 汇率设置…」）：专属标记 ≥2。

    2026-12-27 #1075：游历剧情里右上角余额被误当选项点掉，打开了「纹玉寄售」面板。
    该页是活动/交易类界面，既不是剧情帧也不能当剧情帧推进；按用户口径停在寄售/
    交易页先按 ESC 回退（实机 #1077 第一下 ESC 就关掉它露出底下的「出示物品」），
    退不掉才熔断判失败。词表与 `FOREIGN_PAGE_MARKERS` 同源，**不**收裸「寄售」二字
    （「寄售设置」「寄售数量」等太多，且按钮「寄售」单字也会出现在别处）。
    """
    return _count_markers(_texts(results), CONSIGN_PAGE_MARKERS) >= CONSIGN_PAGE_MIN_MARKERS


def _click_blank_popup(logger, hwnd) -> bool:
    """领奖浮层的关法：点空白（ESC 关不掉它——2026-12-22 #987 两下 ESC 画面不变）。"""
    rect = _rect(hwnd)
    if not rect:
        return False
    return _click_frac(logger, rect, DEFAULT_BLANK_POINT_FRAC)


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


def _sleep(seconds: float, stop_check: Optional[Callable[[], bool]] = None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 + 续任务
    心跳）。入口先调本模块 `_beat_heartbeat()`，保持「本模块所有等待都打心跳」的约定；
    套件 patch `_beat_heartbeat` 数心跳的写法继续有效。
    """
    _beat_heartbeat()
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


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


def _show_item_button(results: Sequence[Dict]) -> Optional[Dict]:
    """「出示物品」交付界面的「出示」按钮（返回 OCR 项；标题「出示物品」不算按钮）。

    按钮文案就是两个字「出示」：归一化后**整串相等**（且不超过 `SHOW_ITEM_BUTTON_MAX_LEN`）
    才认——左上标题「出示物品」与说明行「赔偿2000交子给樊掌柜」都更长，不会误配。
    点击落点直接用这个 OCR 项自己的 `center`（不猜比例坐标）。
    """
    target = _norm(SHOW_ITEM_BUTTON_TEXT)
    best: Optional[Dict] = None
    best_conf = -1.0
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        t = _norm(str(r.get("text") or ""))
        if not t or t != target or len(t) > SHOW_ITEM_BUTTON_MAX_LEN:
            continue
        if not r.get("center"):
            continue
        if conf > best_conf:
            best, best_conf = r, conf
    return best


def _click_show_item(logger: logging.Logger, hwnd: int,
                     results: Optional[Sequence[Dict]] = None) -> bool:
    """点「出示物品」界面的「出示」按钮（OCR 中心；找不到按钮返回 False）。"""
    frame = results if results is not None else _ocr(logger, hwnd)
    btn = _show_item_button(frame)
    if btn is None or not btn.get("center"):
        return False
    return _click_screen(logger, btn["center"])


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


def _is_option_numeric_text(text: str) -> bool:
    """纯数值/货币格式（378.9万 / 1.7亿 / 2000/2000 / 39）不是对话选项。

    2026-12-27 #1075：剧情页右上角铜钱余额「378.9万」被旧兜底当成选项点掉，
    直接点开了「纹玉寄售」面板。选项文本里不会只有一串钱数。
    """
    t = _norm(text)
    return bool(t) and bool(_OPTION_NUMERIC_RE.match(t))


def _dialogue_line_y(results: Sequence[Dict], rect) -> Optional[float]:
    """本帧台词行的 y（窗口比例）；读不到台词行返回 None。

    台词行判据（2026-12-28 #1096 实机帧核对）：较长（≥8 字）、水平居中
    （x 0.25~0.65）、在画面下半部（y≥0.55）。取最下面的一条长句的 y，
    用来给右侧角色名牌定位（名牌在台词行上方一小段）。
    """
    best_y: Optional[float] = None
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        t = _norm(str(r.get("text") or ""))
        if len(t) < DIALOGUE_LINE_MIN_LEN:
            continue
        center = r.get("center")
        if not center:
            continue
        pt = _local_frac(center, rect)
        if pt is None:
            continue
        if not (DIALOGUE_LINE_X_RANGE[0] <= pt[0] <= DIALOGUE_LINE_X_RANGE[1]):
            continue
        if pt[1] < DIALOGUE_LINE_Y_MIN_FRAC:
            continue
        if best_y is None or pt[1] > best_y:
            best_y = pt[1]
    return best_y


def _is_character_nameplate(text: str, pt, dialog_y: Optional[float]) -> bool:
    """右半屏短文本是否落在「右侧立绘脚下的角色名牌」几何带里（#1096）。

    名牌不是按钮也不是选项：文本短（≤ NAMEPLATE_MAX_LEN 字）、在右半
    （x ≥ NAMEPLATE_X_MIN_FRAC）、且位于台词行上方 NAMEPLATE_ABOVE_DIALOGUE
    那一段里；读不到台词行时用固定带 NAMEPLATE_Y_BAND_FALLBACK。
    """
    if pt is None:
        return False
    if pt[0] < NAMEPLATE_X_MIN_FRAC:
        return False
    t = _norm(str(text or ""))
    if not t or len(t) > NAMEPLATE_MAX_LEN:
        return False
    if dialog_y is not None:
        lo = dialog_y - NAMEPLATE_ABOVE_DIALOGUE[0]
        hi = dialog_y - NAMEPLATE_ABOVE_DIALOGUE[1]
    else:
        lo, hi = NAMEPLATE_Y_BAND_FALLBACK
    return lo <= pt[1] <= hi


def _option_key(text, pt) -> Tuple[str, int, int]:
    """选项候选的稳定键：归一化文本 + 窗口比例粗网格（容忍 OCR 框抖动）。"""
    t = _norm(str(text or ""))
    if pt is None:
        return (t, -1, -1)
    return (
        t,
        int(round(float(pt[0]) * _OPTION_KEY_GRID)),
        int(round(float(pt[1]) * _OPTION_KEY_GRID)),
    )


def _option_key_of(option: Dict, rect) -> Tuple[str, int, int]:
    """OCR 候选 dict → `_option_key`（center 换算到窗口比例）。"""
    center = option.get("center")
    pt = _local_frac(center, rect) if center else None
    return _option_key(option.get("text"), pt)


def _frame_sig(texts: Sequence[str]) -> set:
    """画面文本指纹：滤掉 OCR 噪声单字，只留 ≥2 字的文本。"""
    out = set()
    for t in texts or ():
        s = str(t or "").strip()
        if len(s) >= FRAME_SAME_SIG_MIN_LEN:
            out.add(s)
    return out


def _same_frame_texts(a: Sequence[str], b: Sequence[str]) -> bool:
    """两帧 OCR 文本是否算「同一画面」（容忍 6/7 个区域抖动、噪声单字）。

    真推进至少会换一句台词，核心文本重合度会掉下来；纯 OCR 噪声抖动时
    去噪后的集合重合度 = 1.0。
    """
    sa, sb = _frame_sig(a), _frame_sig(b)
    if not sa and not sb:
        return True
    if not sa or not sb:
        return False
    if sa == sb:
        return True
    return len(sa & sb) / max(len(sa), len(sb)) >= FRAME_SAME_OVERLAP_RATIO


def _is_foreign_page_after_option(results: Sequence[Dict]) -> Optional[str]:
    """点过选项后这一帧是否漂到了非剧情页（返回原因；正常返回 None）。

    判据两条：① 命中交易/商城类 UI 专属词 `FOREIGN_PAGE_MARKERS`；
    ② OCR 文本区域数 ≥ `FOREIGN_PAGE_MIN_REGIONS`（正常剧情帧 5~9 个，
    #1075 寄售面板 47~53 个）。游历页/结算浮层由调用方先行放行，不进这里。
    """
    texts = _texts(results)
    hits = [w for w in FOREIGN_PAGE_MARKERS if any(_norm(w) in t for t in texts)]
    if hits:
        return "命中非剧情界面词「" + "、".join(hits) + "」"
    try:
        n = len(results or [])
    except TypeError:
        n = 0
    if n >= FOREIGN_PAGE_MIN_REGIONS:
        return (
            f"OCR 文本区域 {n} 个（≥{FOREIGN_PAGE_MIN_REGIONS}，"
            "正常剧情帧只有 5~9 个）"
        )
    return None


def _find_option(
    results: Sequence[Dict],
    rect=None,
    extra_words: Iterable[str] = (),
    skip_texts: Iterable[str] = (),
) -> Optional[Dict]:
    """在右侧列找「对话选项」候选（动作推进卡住时才调用）。

    判定顺序（2026-12-27 #1075 事故后收紧）：
      0. 先过滤：置信度 < MIN_CONF、排除词（主世界 HUD/青崖书/游历页词）、
         **纯数值/货币文本**、**顶部资源栏（y < OPTION_Y_MIN_FRAC）**、
         **右侧立绘脚下的角色名牌（`_is_character_nameplate`，2026-12-28 #1096）**、
         **`skip_texts`（点了不生效的候选，2026-12-28 #1096）**；
      1. 短按钮白名单（整串精确匹配，x ≥ OPTION_X_MIN_FRAC）——如「出示」；
      2. 右下角按钮区（`OPTION_BUTTON_REGION_FRAC`）里的短文本（≤ OPTION_BUTTON_MAX_LEN）
         ——如「出示」2 字；说明句「赔偿2000交子给樊掌柜」11 字不算；
      3. 显式配置的 `option_texts`（只作补充：非按钮类普通选项匹配它）；
      4. 兜底：右栏（x ≥ OPTION_X_MIN_FRAC）最上面一条（同样先过 0 的过滤）。
    1/2/3/4 各自取 (y 最小, conf 最高) 的那条；前者命中就不再往下找。
    `skip_texts` 是 `_advance_dialogue` 记下来的「点了画面没变化」的候选（整串、
    归一化后比）：万一还有没被名牌几何闸门挡住的假候选，跳过它换下一个。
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
    skip = tuple(_norm(w) for w in skip_texts if _norm(w))
    whitelist = tuple(_norm(w) for w in OPTION_BUTTON_WHITELIST)
    bx0, by0, bx1, by1 = OPTION_BUTTON_REGION_FRAC
    dialog_y = _dialogue_line_y(results or [], rect)
    tiers: List[List[Tuple[Dict, Tuple[float, float], float]]] = [[], [], [], []]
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
        if t in skip:
            continue
        if _is_option_numeric_text(t):
            continue
        center = r.get("center")
        pt = _local_frac(center, rect) if center else None
        if pt is None or pt[1] < OPTION_Y_MIN_FRAC:
            continue
        # 2026-12-28 #1096：右侧立绘脚下的角色名牌（「凤栖梧」）不是按钮也不是选项
        if _is_character_nameplate(t, pt, dialog_y):
            continue
        item = (r, pt, conf)
        if t in whitelist and pt[0] >= OPTION_X_MIN_FRAC:
            tiers[0].append(item)
        if (bx0 <= pt[0] <= bx1 and by0 <= pt[1] <= by1
                and len(t) <= OPTION_BUTTON_MAX_LEN):
            tiers[1].append(item)
        if explicit and any(w in t for w in explicit):
            tiers[2].append(item)
        if pt[0] >= OPTION_X_MIN_FRAC:
            tiers[3].append(item)
    for idx, hits in enumerate(tiers):
        if idx == 3 and explicit:
            # 配置了 option_texts 就只认它（白名单/右下按钮仍优先），不退回通用右栏兜底
            continue
        if hits:
            best = min(hits, key=lambda it: (it[1][1], -it[2]))
            return best[0]
    return None


def _record_failure(logger: logging.Logger, hwnd, stage: str, detail: str,
                    results: Sequence[Dict],
                    extra: Optional[Dict] = None) -> None:
    """落统一取证链（`flow_diagnostics.record_failure`）：截图 + 标注图 + 当帧 OCR。

    `extra` 原样写进 `flow_failures.extra_json`：判定类失败（如「日课整体」）要把它
    依据的原始数据（逐卡 标题/亮度/可领/已领）一起存下来，否则事后只能看到一张图和
    一句摘要，复盘「为什么判未完成」还得回去猜。
    调用方必须保证调用时**判据那一帧还在屏上**——证据拍的是当前窗口，不是历史帧。

    `game_key` 必须一起传：`flow_failures` 表按 `game_key` 归档，`query_flow_failures`
    也支持按游戏过滤；漏传就会写出 game_key 为空的行，跟控制器
    `_record_flow_exception_evidence`（传了 `resolve_game_key`）和战令
    （`nshm_battle_pass` 传 `game_key="nshm"`）口径不一致，按游戏筛失败时逆水寒
    的日课/游历失败会整批漏掉。本模块的 `_record_failure` 同时被 `nshm_daily` 复用，
    改这里一处即可覆盖游历与日课看板两条流程。
    """
    try:
        from .flow_diagnostics import record_failure

        sample = [str(r.get("text") or "") for r in (results or [])][:20]
        record_failure(
            logger, "NSHM_DAILY", stage, detail,
            hwnd=hwnd, game_key=GAME_KEY,
            ocr_results=list(results or []), ocr_sample=sample,
            extra=dict(extra or {}),
        )
    except Exception as exc:  # noqa: BLE001 - 取证失败不改变结论
        logger.debug("%s 落取证失败: %s", LOG_TAG, exc)


# ── 页面判定（登记在 tests/suite_page_judgement_policy.py）──────────────────

def _is_esc_menu_page(results: Sequence[Dict]) -> bool:
    """ESC 系统菜单（压在主世界 HUD 上的功能宫格）：`nshm_launcher.is_esc_menu` 同源。

    专属词（自断经脉/脱卡/扭蛋机/抽奶茶券）≥2，或宫格标签整词命中 ≥6（负向判定要
    召回：偶发漏读不能让菜单帧漏成主世界）。登记在 `tests/suite_page_judgement_policy.py`。
    """
    from .nshm_launcher import is_esc_menu

    return is_esc_menu(_texts(results))


def _is_main_world(results: Sequence[Dict]) -> bool:
    """主世界：HUD 锚点 ≥2（跳跃/冲刺/上马/承影）或底部等级行（99(28)级）。

    等级行是同源兜底（`nshm_launcher.is_main_level_line`）：HUD 键位提示淡出后
    OCR 会整帧漏读 4 个锚点（2026-12-15 提权实跑 #821 的 10 文本帧），等级行仍可读；
    其它页面没有「数字(数字)级」格式。等级行被检测头拆框只剩「(数字)级」也认。

    **系统菜单开着不算主世界**（2026-12-20 实机 #948/#949/#950）：菜单压在主世界
    HUD 上面，等级行照样读得到（12-15 菜单帧整行 `99(28)级` conf 1.00），但 F1/F4
    热键与点击都会被菜单吃掉——必须先按 ESC 把它关掉。旧判据靠「菜单帧会丢『级』」
    区分，那是碰运气：三张取证帧的读法是「99 + (28)级」「(28)级」「整行漏检」。
    """
    texts = _texts(results)
    from .nshm_launcher import is_esc_menu, is_main_level_line

    if is_esc_menu(texts):
        return False
    if _count_markers(texts, MAIN_WORLD_ANCHORS) >= 2:
        return True
    return is_main_level_line(texts)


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


def _is_module_page(results: Sequence[Dict]) -> bool:
    """游历/小镇模块：两页任一侧命中即可（两页靠左下双页签互切，同一模块）。

    看板点「小镇」卡 / 「游历」卡都落到这一整个模块上，具体落在哪一页由游戏决定
    （会记住上次停留的页签），所以入口只要求「在模块内」，再由各自路径把页签切到
    自己那一页（`ensure_youli_page` / `_switch_to_town`）。
    """
    return _is_youli_page(results) or _is_town_page(results)


# ── 左下页签条：模块级「强标记」（2026-12-22 #984 误判后补）──────────────────
#
# 教训（flow_failures #984）：`_do_town` 点完「小镇」卡等 20s，逐帧 OCR 区域数
# 31~36，`_is_module_page` 一直判否 → 报「模块没打开」；可 2s 后的取证帧明明就是
# 小镇页（自身文本重跑判据 5/6 标记命中）。逐帧文本没留痕，所以无法证明那 16s
# 屏上到底是什么——但有一件事是确定的：**页内按钮（总览/可招募/集珍/拜访好友）
# 会随场景加载、浮层遮挡、页签切换先后消失，左下页签条不会**。而当时的判据全押
# 在那些按钮上。
#
# 所以给模块入口再加一条**与具体哪一页无关**的证据：左下页签条在 = 在这个模块里。
# 区域限定 + 竖排几何双重约束（见 TAB_LABELS 注释），青崖书推荐卡（游历/小镇卡名
# 在 y≈0.61）、ESC 菜单宫格（y≈0.55）、拍照模式「回车」（右下 x≈0.92）都在框外，
# 14 张实机帧互斥矩阵见 tests/suite_nshm_module_tabs_20261222.py。

def _tab_texts_in_strip(results: Sequence[Dict], rect) -> List[Dict]:
    """页签框内的短文本项（带屏幕中心）；rect 缺失直接返回空。"""
    if not rect:
        return []
    out: List[Dict] = []
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        text = _norm(str(r.get("text") or ""))
        if not text or len(text) > TAB_LABEL_MAX_LEN:
            continue
        center = r.get("center")
        if not center:
            continue
        if not _in_region(center, rect, TOWN_TAB_REGION_FRAC):
            continue
        out.append({"text": text, "center": (float(center[0]), float(center[1]))})
    return out


def _tab_center(results: Sequence[Dict], rect, label: str) -> Optional[Tuple[float, float]]:
    """页签标签的点击中心：整词命中优先，被拆成上下两字时按几何拼回中点。

    拆字是这两页的常态（#984 小镇页把「游历」读成 游/历；12-14 手采游历页把
    「小镇」读成 小/镇），所以「整词找不到就放弃」会把页签点击也一起判死。
    """
    items = _tab_texts_in_strip(results, rect)
    for it in items:
        if label in it["text"]:
            return it["center"]
    first, second = label[0], label[1]
    heads = [it for it in items if it["text"] == first]
    tails = [it for it in items if it["text"] == second]
    for a in heads:
        for b in tails:
            dx = abs(a["center"][0] - b["center"][0])
            dy = b["center"][1] - a["center"][1]
            if dx > TAB_STACK_DX_MAX * rect[2]:
                continue
            if not (TAB_STACK_DY_RANGE[0] * rect[3] <= dy <= TAB_STACK_DY_RANGE[1] * rect[3]):
                continue
            return ((a["center"][0] + b["center"][0]) / 2.0,
                    (a["center"][1] + b["center"][1]) / 2.0)
    return None


def _on_module_tabs(results: Sequence[Dict], rect) -> bool:
    """左下双页签齐不齐 = 在游历/小镇模块内（与停在哪一页无关）。"""
    if not rect:
        return False
    return all(_tab_center(results, rect, label) for label in TAB_LABELS)


def _is_module_open(results: Sequence[Dict], rect) -> bool:
    """模块入口判据（放宽版）：页内标记命中，或左下双页签条在。

    页内标记会随场景加载/浮层遮挡消失，页签条不会；两者取或，避免「模块明明开着
    却报没打开」（#984）。只用于"要不要先点卡片进模块"这类入口闸，不当页面证据。
    """
    return _is_module_page(results) or _on_module_tabs(results, rect)


# 页面名（日志/取证文案用）。顺序即判定优先级，见 `classify_page`。
PAGE_LABELS = {
    "activity_popup": "活动弹窗",
    "reward_popup": "领奖浮层",
    "consign": "寄售/交易页",
    "show_item": "出示物品界面",
    "qingyashu": "青崖书",
    "town": "小镇页",
    "youli": "游历页",
    "esc_menu": "ESC 系统菜单",
    "main_world": "主世界",
    "unknown": "未知/过渡页面",
}


def classify_page(results: Sequence[Dict]) -> str:
    """这一帧是哪一页 → 页面键（`PAGE_LABELS` 里查中文名）。

    只是**把已登记判据串起来**给日志/取证用（白荆 `_match_scene_rule` 同款），
    不新增页面证据、不参与任何动作决策：判定函数本身仍逐个登记在
    tests/suite_page_judgement_policy.py。顺序 = 从最"窄"到最"宽"：
    活动弹窗 → 浮层 → 寄售/交易页 → 出示物品 → 青崖书 → 小镇 → 游历 → 菜单 →
    主世界，前几者靠标题/浮层词，后几者靠各页专属标记。
    """
    texts = _texts(results)
    if _is_activity_popup(results):
        return "activity_popup"
    if _hit(texts, REWARD_POPUP_TEXTS) or _hit(texts, BLANK_CLOSE_TEXTS):
        return "reward_popup"
    if _is_consign_page(results):
        return "consign"
    if _is_show_item_page(results):
        return "show_item"
    if _is_qingyashu_page(results):
        return "qingyashu"
    if _is_town_page(results):
        return "town"
    if _is_youli_page(results):
        return "youli"
    if _is_esc_menu_page(results):
        return "esc_menu"
    if _is_main_world(results):
        return "main_world"
    return "unknown"


def page_label(results: Sequence[Dict]) -> str:
    """这一帧的中文页面名（失败文案用，例：`小镇页`）。"""
    return PAGE_LABELS.get(classify_page(results), PAGE_LABELS["unknown"])


# ── 分步实现 ────────────────────────────────────────────────────────────────

def _wait_page(
    logger, hwnd, predicate, stop_check, timeout_sec, what: str = "",
    dismiss_reward_popups: bool = False,
    dismiss_activity_popups: bool = True,
) -> Tuple[bool, List[Dict]]:
    """轮询到 predicate 命中；返回 (是否命中, 最后一帧 OCR)。

    超时会打一条带证据的 warning：逐帧「这帧被判成哪一页」的计数 + 最后 3 帧的
    文本样本。没有它就只能像 #984 那样事后猜（日志只有区域数，无法区分「页面
    晚到」和「页面在但没认出」）。`what` 只影响日志措辞，零行为变化。

    `dismiss_reward_popups=True`（2026-12-22 #985）：等页途中若看到「恭喜获得 /
    点击空白处关闭界面」领奖浮层，先点空白把它关掉再接着等。事件结算点掉后游戏会
    再弹一层领奖浮层，旧实现只认 predicate 不认浮层 → 干等 20s 判「没回到游历页」，
    浮层还留在屏上把后面的回看板 / 战令 / 回赞一起卡死（#987/#988/#989）。浮层
    ESC 关不掉，点空白才是关法；仍受同一个 deadline 约束，不会把等待无限拉长。

    `dismiss_activity_popups=True`（2026-12-27 新活动速递事故）：等页途中撞见活动
    宣传弹窗（盖住游历页中央），先按 `_dismiss_activity_popup` 关掉再重新判页；
    单次等待最多尝试 `ACTIVITY_POPUP_WAIT_ATTEMPTS` 次，关不掉就继续等/走超时，
    不在这里抛结论——失败收口和取证由调用方（`run_youli_daily`）负责。

    等页途中停在寄售/交易页（2026-12-27 #1075 兜底）：`_is_consign_page` 命中就先
    按 ESC 回退（上限 `CONSIGN_ESC_LIMIT` 次）再接着等，退不掉交给轮询超时。
    """
    deadline = time.time() + max(1.0, float(timeout_sec))
    last: List[Dict] = []
    frames = 0
    seen: Dict[str, int] = {}
    tail: List[List[str]] = []
    activity_attempts = 0
    consign_escs = 0
    while time.time() < deadline:
        if _stopped(stop_check):
            return False, last
        last = _ocr(logger, hwnd)
        frames += 1
        try:
            key = classify_page(last)
        except Exception:  # noqa: BLE001 - 诊断失败不许影响等待本身
            key = "unknown"
        seen[key] = seen.get(key, 0) + 1
        tail.append(_texts(last)[:12])
        if len(tail) > 3:
            tail.pop(0)
        if predicate(last):
            return True, last
        # 等页面途中停在寄售/交易页（2026-12-27 #1075 兜底）：先按 ESC 回退再接着等。
        # 实机 #1077 第一下 ESC 就关掉寄售面板露出底下的界面；次数受 CONSIGN_ESC_LIMIT
        # 限制，超了交回轮询超时/调用方收口，不在这里无限连按 ESC。
        if _is_consign_page(last) and consign_escs < CONSIGN_ESC_LIMIT:
            consign_escs += 1
            _press_escape(logger)
            logger.info(
                "%s 等页面途中停在寄售/交易页：按 ESC 回退（第 %d/%d 次）",
                LOG_TAG, consign_escs, CONSIGN_ESC_LIMIT,
            )
            if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
                return False, last
            continue
        if (dismiss_activity_popups
                and activity_attempts < ACTIVITY_POPUP_WAIT_ATTEMPTS
                and _is_activity_popup(last)):
            activity_attempts += 1
            ok_act, _detail_act, last = _dismiss_activity_popup(
                logger, hwnd, stop_check, results=last)
            if ok_act:
                continue
        if dismiss_reward_popups and _is_reward_popup(last):
            rect = _rect(hwnd)
            if rect:
                _click_frac(logger, rect, DEFAULT_BLANK_POINT_FRAC)
                logger.info("%s 等页面途中出现领奖浮层（恭喜获得/点击空白*），点空白关闭后继续等", LOG_TAG)
                if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
                    return False, last
                continue
        if not _sleep(0.6, stop_check):
            return False, last
    summary = "、".join(
        f"{PAGE_LABELS.get(k, k)}×{v}" for k, v in sorted(seen.items(), key=lambda kv: -kv[1])
    ) or "无帧"
    logger.warning(
        "%s %s页面等待超时 %.0fs（%d 帧）；逐帧判定：%s；最后 3 帧文本：%s",
        LOG_TAG, (what + " ") if what else "", float(timeout_sec), frames, summary,
        " | ".join("、".join(t) for t in tail),
    )
    return False, last


def _recover_to_main_world(  # noqa: C901
    logger, hwnd, stop_check,
    *,
    accept_subpages: bool,
    max_esc: int,
    what: str = "主世界",
    deadline: Optional[float] = None,
    budget_detail: str = "总预算已耗尽（未回到主世界）",
    ports: Optional[Dict[str, Callable]] = None,
    is_subpage: Optional[Callable[[Sequence[Dict]], bool]] = None,
    first_results: Optional[Sequence[Dict]] = None,
) -> Tuple[bool, str, List[Dict]]:
    """ESC 归位到主世界——起点校正与收尾共用的一套「认页再按」状态机。

    返回 `(ok, 说明, 最后一帧 OCR)`；`ok=False` 时说明即失败原因（「用户停止」由
    调用方直接收口）。页面分类：`main`（主世界）/ `menu`（系统菜单）/ `subpage`
    （`accept_subpages` 时放行的日课/游历页）/ `show_item`（出示物品交付界面）/
    `popup`（领奖浮层）/ `other`。

    为什么不能「判不出就按 ESC」（2026-12-20 实机 #948/#949/#950，一条龙三条流程
    栽在同一屏）：人早就在主世界，只是 HUD 文字逐帧闪烁、那一帧没读出来 → 判「不是
    主世界」→ ESC 把**系统菜单打开** → 菜单帧同样读不出主世界 → 再按 ESC 菜单关了、
    回到主世界，还是读不出来 → 又开……「画面不变熔断」被交替画面骗过，日课/战令/
    回赞各栽一次，最后菜单留在屏上。现在三条规则：

    ① **判不出先连扫** `MAIN_SAMPLE_FRAMES` 帧：任一帧读到主世界就认，全漏才动 ESC。
    ② **看到系统菜单就知道自己在哪**：菜单只压在主世界 HUD 上面（子页里的 ESC 是
       「退一层」，开不出菜单），所以「ESC 开出了菜单」= 刚才那屏就是主世界顶层，
       再按一下把菜单关掉，露出来的必然是主世界——**不必再读 HUD**（读不到也认，
       HUD 本来就逐帧闪烁）。菜单是上一条流程留下的、起手就在屏上时同理。
    ③ 熔断照旧：ESC 总次数 ≤ `max_esc`；连续两下画面完全相同（不在菜单来回里）
       即停手，不在未知页面上无限连按（04 篇「ESC 不是万能的」），失败由调用方取证。
    ④ **领奖浮层不算未知页面**（2026-12-22 #985/#987）：只读得到「恭喜获得 /
       点击空白*关闭界面」时，ESC 关不掉它（两下 ESC 画面不变），点空白才是关法
       ——先点空白关掉，再按真实画面重新判页；最多连关 `POPUP_DISMISS_LIMIT` 层，
       关不掉仍走 ③ 的熔断。浮层压在主世界 HUD 上（仍读得到 HUD）的帧不归这类，
       照旧按主世界认。
    ⑤ **「出示物品」交付界面也不吃 ESC**（2026-12-27 #1077~#1079）：剧情交付要
       交道具（标题「出示物品」+ 按钮「出示」），两下 ESC 画面不变，旧实现直接
       「画面未变化」停手，战令/回赞被同一屏连坐。现在遇到它就点「出示」（OCR
       中心定位）后重新判页，最多 `SHOW_ITEM_CLICK_LIMIT` 次；点完仍停在这屏才
       如实失败（文案点名「出示物品」+ 点了几次）。

    `ports` 让别的模块（`nshm_like_back`）把自己的 `_ocr/_press_escape/_sleep/...`
    接进来——那边套件打桩的是它自己的模块级入口与 `_youli()` 假命名空间，状态机
    必须从那些入口走才吃得到桩。缺省用本模块的函数，且在**调用时**解析（套件
    `patch.object(模块, "_press_escape")` 才生效）。`deadline` 给了就在每次动作前
    查总预算，耗尽返回 `budget_detail`。`first_results` 是调用方手里已有的当帧
    （省一次 OCR）；给了就不再扫第一帧。
    """
    get = (ports or {}).get
    ocr = get("ocr") or _ocr
    press_escape = get("press_escape") or _press_escape
    sleep = get("sleep") or _sleep
    is_main = get("is_main") or _is_main_world
    is_menu = get("is_menu") or _is_esc_menu_page
    texts = get("texts") or _texts
    is_popup = get("is_popup") or _is_reward_popup
    click_blank = get("click_blank") or _click_blank_popup
    is_show_item = get("is_show_item") or _is_show_item_page
    click_show_item = get("click_show_item") or _click_show_item

    def kind_of(res: Sequence[Dict]) -> str:
        # 菜单优先于主世界证据：菜单压在主世界 HUD 上，等级行照样读得到
        if is_menu(res):
            return "menu"
        if is_main(res):
            return "main"
        if is_subpage is not None and is_subpage(res):
            return "subpage"
        # 「出示物品」交付界面（2026-12-27 #1077）：先认它再认浮层——它有一整套活动
        # 界面框架，不是「恭喜获得/点击空白」那类领奖浮层。
        if is_show_item(res):
            return "show_item"
        # 领奖浮层排在主世界/子页之后：残留层压在 HUD 上的帧仍按主世界认（回赞的
        # 「layer」就是这形态）；只有「既不是主世界也不是子页、只读得到恭喜获得 /
        # 点击空白*」的帧才交给 clear_popup 点空白关掉。
        if is_popup(res):
            return "popup"
        return "other"

    def halted(res: List[Dict]) -> Optional[Tuple[bool, str, List[Dict]]]:
        """用户停止 / 总预算耗尽 → 失败三元组；否则 None。"""
        if _stopped(stop_check):
            return False, "用户停止", res
        if deadline is not None and time.time() > deadline:
            return False, budget_detail, res
        return None

    def resample(res: List[Dict]) -> Tuple[List[Dict], Optional[Tuple[bool, str, List[Dict]]]]:
        """再扫一帧 → (新帧, None)；用户停止 / 预算耗尽 → (当前帧, 失败三元组)。"""
        stuck = halted(res)
        if stuck is not None:
            return res, stuck
        if not sleep(MAIN_SAMPLE_INTERVAL_SEC, stop_check):
            return res, (False, "用户停止", res)
        return ocr(logger, hwnd), None

    popups_left = POPUP_DISMISS_LIMIT
    show_items_left = SHOW_ITEM_CLICK_LIMIT

    def clear_popup(res: List[Dict]) -> Tuple[List[Dict], Optional[Tuple[bool, str, List[Dict]]]]:
        """领奖浮层挡路 → 点空白关掉再扫一帧；返回 (新帧, 失败三元组或 None)。

        2026-12-22 #985/#987：事件结算后又弹一层「恭喜获得 / 点击空白处关闭界面」，
        ESC 关不掉它（两下 ESC 画面不变），只有点空白能关。旧状态机把它当 unknown
        硬按 ESC → 「ESC 2 次画面未变化（仍不在主世界）」，回看板 / 战令 / 回赞全被
        这层浮层连坐。关掉一层就重新判页：下面还有没有浮层、关完落到哪一页，都由
        画面说了算（最多关 `POPUP_DISMISS_LIMIT` 层，仍关不掉就交回熔断）。
        """
        nonlocal popups_left
        while kind_of(res) == "popup" and popups_left > 0:
            stuck = halted(res)
            if stuck is not None:
                return res, stuck
            popups_left -= 1
            click_blank(logger, hwnd)
            logger.info("%s 领奖浮层挡在归位路上（恭喜获得/点击空白*）：点空白关闭后继续判页", LOG_TAG)
            if not sleep(_ACTION_COOLDOWN_SEC, stop_check):
                return res, (False, "用户停止", res)
            res = ocr(logger, hwnd)
        return res, None

    def clear_show_item(res: List[Dict]) -> Tuple[List[Dict], Optional[Tuple[bool, str, List[Dict]]]]:
        """「出示物品」交付界面挡在归位路上（2026-12-27 #1077）：点「出示」把剧情走完。

        这屏 ESC 退不出去（#1077 两下 ESC 画面不变，战令/回赞跟着全挂），唯一动作是
        点「出示」按钮（OCR 中心定位）。点完重新 OCR：剧情可能回到对话，也可能直接
        回主世界/子页，由调用方按新帧重新判页。最多点 `SHOW_ITEM_CLICK_LIMIT` 次，
        点完仍停在这屏就交回调用方如实失败（不无限点）。
        """
        nonlocal show_items_left
        while kind_of(res) == "show_item" and show_items_left > 0:
            stuck = halted(res)
            if stuck is not None:
                return res, stuck
            if not click_show_item(logger, hwnd, res):
                return res, None
            show_items_left -= 1
            logger.info(
                "%s 「出示物品」界面挡在归位路上：点「出示」后重新判页（剩 %d 次）",
                LOG_TAG, show_items_left)
            if not sleep(_ACTION_COOLDOWN_SEC, stop_check):
                return res, (False, "用户停止", res)
            res = ocr(logger, hwnd)
        return res, None

    def settle(res: List[Dict]) -> Tuple[List[Dict], Optional[Tuple[bool, str, List[Dict]]]]:
        """剥掉挡在归位路上的可操作界面（ESC 关不掉的那类）：浮层点空白，出示物品点「出示」。"""
        res, stuck = clear_popup(res)
        if stuck is not None:
            return res, stuck
        return clear_show_item(res)

    subpage_detail = "已在日课/游历界面"
    results = list(first_results) if first_results is not None else ocr(logger, hwnd)
    results, stuck = settle(results)
    if stuck is not None:
        return stuck
    kind = kind_of(results)
    if kind == "main":
        return True, f"已在{what}", results
    if accept_subpages and kind == "subpage":
        return True, subpage_detail, results

    # ① 首帧判不出：连扫几帧再决定按不按 ESC（菜单是稳定页面，扫到即停）
    for _ in range(MAIN_SAMPLE_FRAMES - 1):
        if kind in ("menu", "popup", "show_item"):
            break
        results, stuck = resample(results)
        if stuck is not None:
            return stuck
        results, stuck = settle(results)
        if stuck is not None:
            return stuck
        kind = kind_of(results)
        if kind == "main":
            return True, f"已在{what}（连扫后才读到 HUD）", results
        if accept_subpages and kind == "subpage":
            return True, subpage_detail, results

    # ② ESC 归位
    presses = 0
    prev_sig: Optional[Tuple[str, ...]] = None
    # 首帧就是菜单（上一条流程没收干净）：第一下 ESC 是「关菜单」而不是「往下退」
    closing_menu = kind == "menu"
    while presses < max_esc:
        stuck = halted(results)
        if stuck is not None:
            return stuck
        if kind_of(results) == "show_item":
            # settle 已经把「出示」点到上限仍停在这屏 → 不再拿 ESC 硬耗，如实失败
            return False, (
                f"「出示物品」界面点了 {SHOW_ITEM_CLICK_LIMIT} 次「出示」仍未回到{what}"
            ), results
        press_escape(logger)
        presses += 1
        if not sleep(_ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
        results = ocr(logger, hwnd)
        results, stuck = settle(results)
        if stuck is not None:
            return stuck
        kind = kind_of(results)
        if kind == "main":
            return True, f"ESC {presses} 次回到{what}", results
        if accept_subpages and kind == "subpage":
            return True, subpage_detail, results
        if kind == "show_item":
            # ESC 之后落到交付界面：settle 已点过「出示」，等下一轮先判是否还停在这屏
            continue
        if kind == "menu" and not closing_menu:
            # ESC 开出了系统菜单 ⇒ 刚才那屏就是主世界顶层：再按一下把它关掉
            logger.info("%s ESC 开出了系统菜单（它只压在主世界上）：再按一下关掉", LOG_TAG)
            closing_menu = True
            continue
        if closing_menu:
            # 这一下是「关菜单」。刚按完还读得到菜单：可能正处在关菜单动画里，先连扫
            # 几帧等它落定——此刻再按一下会把刚关掉的菜单又打开；连扫后仍在菜单里，
            # 才算这一下没关掉（ESC 被吞），回循环再按，计入熔断。
            settle_left = MAIN_SAMPLE_FRAMES - 1
            while is_menu(results) and settle_left > 0:
                results, stuck = resample(results)
                if stuck is not None:
                    return stuck
                settle_left -= 1
            if is_menu(results):
                continue
            # 菜单已关：露出来的就是主世界。读到 HUD 按正面证据收口；读不到也认——
            # HUD 本来就逐帧闪烁，而菜单只压在主世界 HUD 上面，底下不可能是别的页。
            detail = f"关掉系统菜单后回到{what}（菜单只压在主世界上）"
            while settle_left > 0 and not is_main(results) and not is_menu(results):
                results, stuck = resample(results)
                if stuck is not None:
                    return stuck
                settle_left -= 1
            if is_menu(results):
                # 连按成了开关（菜单又开出来）：回循环再关一次，计入熔断
                continue
            if is_main(results):
                detail = f"关掉系统菜单后读到 HUD，回到{what}"
            return True, detail, results
        # ③ 熔断：连续两下画面完全相同，既不在主世界也不在菜单来回里 → 停手
        sig = tuple(texts(results))
        if sig == prev_sig and presses >= 2:
            return False, f"ESC {presses} 次画面未变化（仍不在{what}）", results
        prev_sig = sig
    return False, f"ESC {max_esc} 次仍不在{what}", results


def _ensure_main_world(logger, hwnd, stop_check) -> Tuple[bool, str, List[Dict]]:
    """起点必须是大世界（04 篇「所有流程必须从主世界开始」）。

    已在日课/游历页也放行（不退回主世界，`_open_qingyashu` 会按当前页接着走）。
    归位规则见 `_recover_to_main_world`。
    """
    return _recover_to_main_world(
        logger, hwnd, stop_check,
        accept_subpages=True, max_esc=ESC_RETRY_LIMIT, what="主世界",
        is_subpage=lambda res: _is_qingyashu_page(res) or _is_youli_page(res),
    )


def _subscene_exit_point(step) -> Tuple[float, float]:
    """退出的比例坐标：步骤里的 `subscene_exit_point_frac` 优先，否则用实测默认值。"""
    entry = step.get("subscene_exit_point_frac") if isinstance(step, dict) else None
    if isinstance(entry, (list, tuple)) and len(entry) == 2:
        try:
            return (float(entry[0]), float(entry[1]))
        except (TypeError, ValueError):
            pass
    return EXIT_SUBSCENE_POINT_FRAC


def _subscene_confirm_item(results: Sequence[Dict], rect) -> Optional[Dict]:
    """退出确认框里的「确定」按钮（返回 OCR 项）。

    三条约束，缺一不可：①整串 ≤`SUBSCENE_CONFIRM_MAX_LEN` 字（对话框正文
    「确定要离开副本吗？」是长句，不能当按钮点）；②含确定/确认/离开；③不含
    取消/否/留下——按口径「取消 = 主动留下」，点了就等于白跑一趟。
    多个命中取**最右**：中文对话框的肯定按钮永远在右边。
    """
    best: Optional[Dict] = None
    best_x = -1.0
    for r in results or []:
        try:
            conf = float(r.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONF:
            continue
        t = _norm(str(r.get("text") or ""))
        if not t or len(t) > SUBSCENE_CONFIRM_MAX_LEN:
            continue
        if not any(w in t for w in SUBSCENE_CONFIRM_TEXTS):
            continue
        if any(x in t for x in SUBSCENE_CONFIRM_EXCLUDE):
            continue
        center = r.get("center")
        if not center or not _in_region(center, rect, SUBSCENE_CONFIRM_REGION_FRAC):
            continue
        try:
            x = float(center[0])
        except (TypeError, ValueError):
            continue
        if x > best_x:
            best, best_x = r, x
    return best


def _scene_changed(before: Sequence[Dict], after: Sequence[Dict]) -> bool:
    """两帧之间的场景是否换了：文本集合的对称差 ≥ `SCENE_CHANGE_MIN_TOKENS`。

    副本屏与大世界屏在 HUD 上是同形的，只能靠**这一屏独有的字**（副本名、农场卡片、
    「点击前往」这类）是否消失来判断。「退出的点击发出去了」和「人出来了」是两件事
    （06 篇），这条就是用来分开它们的最小证据。
    """
    a = set(_texts(before))
    b = set(_texts(after))
    if not a and not b:
        return False
    return len(a ^ b) >= SCENE_CHANGE_MIN_TOKENS


def _click_subscene_exit(
    logger, hwnd, step, stop_check, rect, before_frame: Sequence[Dict] = (),
) -> Tuple[bool, bool, str, List[Dict]]:
    """点右上角小地图旁的「退出」离开副本 / 独立场景。

    返回 `(点击是否发出, 画面是否真的换了, 说明, 最后一帧)`。

    **触发条件由调用方保证**（见 `_open_qingyashu`）：HUD 读起来像主世界、F1 却打不开
    青崖书。点击发出 ≠ 已经离开：`changed` 由 `before_frame` 与点击后的帧比对得出
    （`_scene_changed`），调用方**只有 changed 为真才补按 F1**——画面没动的第三次 F1
    是瞎按，也是 12-14「F1 是开关、不许连按」那条铁律要挡的东西。

    退出可能弹「确定离开？」确认框：只点右半边的「确定」，绝不点「取消」。
    """
    if not rect:
        return False, False, "窗口区域取不到（最小化/句柄失效），点不了退出", []
    pt = _subscene_exit_point(step)
    logger.info("%s 疑似在副本/独立场景（HUD 同形但 F1 打不开青崖书）："
                "点右上角小地图旁的「退出」@ 比例 %s", LOG_TAG,
                (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return False, False, "点右上角「退出」被前台归属闸拒绝（游戏不在前台？）", []
    if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
        return False, False, "用户停止", []
    results = _ocr(logger, hwnd)
    detail = f"已点右上角「退出」（小地图旁，比例 {round(pt[0], 4)}/{round(pt[1], 4)}）"
    confirm = _subscene_confirm_item(results, rect)
    if confirm is not None:
        logger.info("%s 退出确认框：点「%s」@ %s", LOG_TAG,
                    str(confirm.get("text") or ""), confirm.get("center"))
        if _click_screen(logger, confirm["center"]):
            detail += f"并点了确认框「{str(confirm.get('text') or '').strip()}」"
            if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
                return False, False, "用户停止", results
            results = _ocr(logger, hwnd)
    return True, _scene_changed(before_frame, results), detail, results


def _open_qingyashu(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """F1 打开青崖书；也支持用 `qingyashu_entry_point_frac` 直接点 HUD 图标。

    2026-12-14 实机教训：**F1 是开关**。风云狂欢礼升级失败后 `_ensure_main_world`
    从面板按 ESC 回退，一次 ESC 只退一层、落点正好是青崖书看板；旧实现不看当前页
    就盲按 F1，把刚退回来的看板又关掉，之后空等 20s → `_ensure_board` 失败 →
    整块日课判红（五卡与 100 进度一起丢，见 flow_failures #808）。现在：
    ①已在看板/游历页直接放行，不碰键盘；②按一次没命中且画面回主世界（F1 被吞，
    或把开着的看板关了）就再按一次，最多 `QINGYASHU_OPEN_ATTEMPTS` 次；
    ③过渡/未知页面期间不连按——连按第二下会把刚渲染出来的看板关掉。

    2026-12-21 补**副本/独立场景自愈**：实机帧里角色停在「菠萝农场」副本，HUD 与
    大世界同形（`_ensure_main_world` 放行），但青崖书在这个场景里**打不开**（F1 不吃，
    同帧 F4 战令打得开）——旧实现两次 20s 白等、整块日课判红
    （`flow_failures/20261221_134237_NSHM_DAILY_打开青崖书`）。用户口径：点右上角
    小地图旁那个「退出」就能离开。现在的次序是**先把老路径走完**：
    两次 F1 都打不开、且画面始终是主世界 HUD，才认定「人在副本里」→ 点右上角退出 →
    等回到主世界 → 补一次 F1。**退出点击放在自愈之后**（不是两次 F1 之间）是有意的：
    大世界那条「F1 被吞/把看板关了 → 重按一次」的既有路径完全不变，右上角那一枚图标
    在大世界里点下去会是什么（自动寻路？）没有实机依据，不能拿它去赌正常路径。
    补按还多一道闸：**点了退出后这一屏必须真的换了字**（`_scene_changed`）才按第三下
    F1——副本屏与大世界屏在 OCR 上同形，画面没动就补按等于违反「F1 不许连按」。
    退出后仍打不开就如实失败，说明里带上「已点退出」，别让复盘以为没试过。
    """
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    results = _ocr(logger, hwnd)
    if _is_qingyashu_page(results):
        return True, "青崖书已打开", results
    if _is_youli_page(results):
        return True, "已在游历页（青崖书被跳过）", results
    entry = step.get("qingyashu_entry_point_frac")
    use_entry = isinstance(entry, (list, tuple)) and len(entry) == 2 and bool(rect)

    def _open_once(tag: str, wait_sec: float) -> Tuple[bool, List[Dict]]:
        """按一次 F1（或点入口图标）再等到青崖书；`tag` 只进日志。"""
        if use_entry:
            _click_frac(logger, rect, (float(entry[0]), float(entry[1])))
            logger.info("%s 点日课入口图标 @ 比例 %s（%s）", LOG_TAG, tuple(entry), tag)
        else:
            _press_key(logger, "f1")
            logger.info("%s 按 F1 打开日课（%s）", LOG_TAG, tag)
        if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
            return False, results
        return _wait_page(logger, hwnd, _is_qingyashu_page, stop_check, wait_sec)

    last_detail = ""
    for attempt in range(1, QINGYASHU_OPEN_ATTEMPTS + 1):
        if attempt > 1 and not _is_main_world(results):
            # 上一轮没打开又不在主世界：可能还在开页动画/停在别的页面，
            # 再按一次只会把画面按乱，把当前帧交回上层如实判定。
            break
        wait_sec = timeout if attempt == 1 else max(2.0, timeout * 0.5)
        ok, results = _open_once(f"第 {attempt}/{QINGYASHU_OPEN_ATTEMPTS} 次", wait_sec)
        if ok:
            return True, "青崖书已打开", results
        if _is_youli_page(results):
            return True, "已在游历页（青崖书被跳过）", results
        last_detail = (f"按 F1 后 {timeout:.0f}s 内未见到青崖书"
                       "（标题「青崖书」+「活力/推荐/日课点进度」）")
        if attempt < QINGYASHU_OPEN_ATTEMPTS:
            logger.info("%s %s，当前回主世界，重按一次 F1 自愈", LOG_TAG, last_detail)

    # 老路径走完仍打不开、画面还一直是主世界 HUD → 多半人在副本/独立场景里。
    # 按用户口径点右上角小地图旁的「退出」离开，回到主世界后补最后一次 F1。
    if not _is_main_world(results):
        return False, last_detail or f"{timeout:.0f}s 内未见到青崖书", results
    exit_ok, exit_changed, exit_detail, exit_frame = _click_subscene_exit(
        logger, hwnd, step, stop_check, rect, before_frame=results)
    last_detail = f"{last_detail}；{exit_detail}"
    if not exit_ok:
        return False, last_detail, results
    if exit_frame:
        results = exit_frame
    settled, results = _wait_page(logger, hwnd, _is_main_world, stop_check,
                                  SUBSCENE_EXIT_SETTLE_SEC)
    if not settled:
        return False, f"{last_detail}；退出后 {SUBSCENE_EXIT_SETTLE_SEC:.0f}s 内没回到主世界", results
    if not exit_changed:
        # 点下去了但这一屏一个字都没换：多半本来就不在副本里（或退出点被 UI 吃掉）。
        # 这时补按 F1 就是瞎按，也可能把刚打开的什么面板按乱——如实收口。
        return False, f"{last_detail}；点了退出但画面没有变化（可能本来就不在副本里）", results
    logger.info("%s %s → 画面已换场景且回到主世界，补按一次 F1", LOG_TAG, exit_detail)
    ok, results = _open_once("退出副本后补按", max(2.0, timeout * 0.5))
    if ok:
        return True, "青崖书已打开（退出副本后）", results
    if _is_youli_page(results):
        return True, "已在游历页（青崖书被跳过）", results
    return False, f"{last_detail}；退出副本后仍未见青崖书", results


def _open_youli_page(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """青崖书 → 推荐区「游历」卡片 → 游历/小镇模块（落在哪一页由游戏决定）。"""
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    results = _ocr(logger, hwnd)
    if _is_module_open(results, rect):
        return True, "已在游历/小镇页", results
    # 「游历」在青崖书上是推荐卡标题；区域限在推荐卡片行（y 0.42~0.68）防点到左侧页签。
    item = _find_point(results, ("游历",), rect, region_frac=(0.20, 0.40, 1.0, 0.70))
    if item is None:
        item = _find_point(results, ("游历",), rect)
    if item is None:
        return False, "青崖书上未找到「游历」卡片文字", results
    logger.info("%s 点「游历」卡片 @ %s", LOG_TAG, item.get("center"))
    _click_screen(logger, item["center"])
    if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", results
    ok, results2 = _wait_page(
        logger, hwnd, lambda r: _is_module_open(r, rect), stop_check, timeout, what="游历模块",
    )
    if ok:
        return True, "已进入游历/小镇模块", results2
    return False, f"点「游历」后 {timeout:.0f}s 内未进入游历页（当帧：{page_label(results2)}）", results2


def _coerce_match_values(raw, kind: str) -> List[float]:
    """清洗匹配参数列表；返回 [] 表示没给有效值，由调用方决定回落。"""
    out: List[float] = []
    if raw is None or isinstance(raw, (str, bytes)):
        return out
    try:
        items = list(raw)
    except TypeError:
        return out
    for item in items:
        try:
            value = float(item)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(value):
            continue
        if kind == "scale":
            if value <= 0:
                continue
        elif not (0.0 < value <= 1.0):
            continue
        out.append(value)
    return out


def _effective_match_params(scales, confidences):
    """纯归一化 + 模块默认兜底（不读配置），作 `_locate_marker` 的最后一道护栏。"""
    return (
        _coerce_match_values(scales, "scale") or list(DEFAULT_MATCH_SCALES),
        _coerce_match_values(confidences, "confidence") or list(DEFAULT_MATCH_CONFIDENCES),
    )


def resolve_match_params(scales=None, confidences=None, logger=None):
    """解析彩色模板匹配参数：显式入参 > flow_configs NSHM_DAILY > 模块默认。

    入口统一调这里：直接走模块（看板子任务 / 一条龙钩子）时不经过 `run_flow`，
    没人替它从流程配置读 match_scales / match_confidences；以前默认 None 一路
    传到 `_locate_template_in_window` 把匹配通道打死，且失败被包装成「未命中」。
    """
    eff_scales = _coerce_match_values(scales, "scale")
    eff_confs = _coerce_match_values(confidences, "confidence")
    if not eff_scales or not eff_confs:
        cfg = {}
        try:
            from .foreground_flow_runner import _load_flow_config

            cfg = _load_flow_config(FLOW_KEY) or {}
        except Exception as exc:  # noqa: BLE001 - 备选配置读取失败按模块默认继续
            if logger is not None:
                logger.debug("%s 读取流程匹配参数失败，回落模块默认: %s", LOG_TAG, exc)
        if isinstance(cfg, dict):
            if not eff_scales:
                eff_scales = _coerce_match_values(cfg.get("match_scales"), "scale")
            if not eff_confs:
                eff_confs = _coerce_match_values(cfg.get("match_confidences"), "confidence")
    return (
        eff_scales or list(DEFAULT_MATCH_SCALES),
        eff_confs or list(DEFAULT_MATCH_CONFIDENCES),
    )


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
    scales, confidences = _effective_match_params(scales, confidences)
    logger.info(
        "%s 彩色模板匹配 %d 张模板（scales=%s confidences=%s）",
        LOG_TAG, len(templates), scales, confidences,
    )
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


def _frac_center(rect, frac) -> Optional[Tuple[int, int]]:
    """比例坐标 → 屏幕绝对坐标（与 `_click_frac` 同一套换算）。"""
    try:
        left, top, w, h = rect
        return (int(left + w * float(frac[0])), int(top + h * float(frac[1])))
    except (TypeError, ValueError, IndexError):
        return None


def _set_marker(marker_out: Optional[List], value) -> None:
    """把这次真正用上的起始标记坐标写回调用方（只保留一条）。"""
    if marker_out is None:
        return
    del marker_out[:]
    marker_out.append(value)


def _open_task_card(logger, hwnd, step, scales, confidences, stop_check, rect,
                    marker_out: Optional[List] = None) -> Tuple[bool, str, List[Dict]]:
    """点一个任务标记 → 任务卡出现「前往」（候选点通道逐点验证，绝不盲点算成功）。

    `marker_out`（2026-12-20）：把这次用的起始标记坐标 append 进去（模板命中就是
    命中点、候选点通道就是那个比例点的绝对坐标）。事件做完要拿它复核「原标记还在
    不在」——不传也不影响旧行为。
    """
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    try:
        from .foreground_flow_runner import _locate_template_in_window
        _ = _locate_template_in_window
    except Exception:  # noqa: BLE001 - 缺依赖时仍允许候选点通道
        pass

    hit, detail = _locate_marker(logger, hwnd, step, scales, confidences)
    tried: List[str] = []
    if hit:
        _click_screen(logger, hit)
        tried.append(f"模板 {detail}")
        if marker_out is not None:
            try:
                marker_out.append((int(hit[0]), int(hit[1])))
            except (TypeError, ValueError, IndexError):
                marker_out.append(None)
        if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", []
        ok, results = _wait_page(
            logger, hwnd,
            lambda res: _task_card_go_item(res) is not None, stop_check, timeout,
        )
        if ok:
            _set_marker(marker_out, hit)
            return True, f"任务卡已打开（{detail}）", results
        logger.info("%s 模板命中但未见任务卡「前往」，转候选点通道", LOG_TAG)
        _press_escape(logger)
        _sleep(_ACTION_COOLDOWN_SEC, stop_check)
    else:
        if detail:
            logger.info("%s %s", LOG_TAG, detail)

    for frac in _marker_point_fracs(step):
        if _stopped(stop_check):
            return False, "用户停止", []
        _click_frac(logger, rect, frac)
        tried.append(f"候选点 {frac}")
        if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", []
        ok, results = _wait_page(
            logger, hwnd,
            lambda res: _task_card_go_item(res) is not None, stop_check, timeout,
        )
        if ok:
            _set_marker(marker_out, _frac_center(rect, frac))
            return True, f"任务卡已打开（候选点 {frac}）", results
        _press_escape(logger)
        _sleep(_ACTION_COOLDOWN_SEC, stop_check)

    if not hit and not tried:
        return False, (
            "任务标记定位失败：彩色模板未命中，也没有可试的候选点"
            f"（{detail or '模板通道未返回细节'}）。可在 flow 步骤里配 `marker_templates`"
            "（彩色模板，use_color=True）或 `marker_point_fracs`（逐个验证的候选比例坐标）"
        ), []
    return False, f"任务标记定位失败（{TASK_ATTEMPT_HINT}{'；'.join(tried)}）", []


def _step_show_item_in_dialogue(
    logger: logging.Logger, results: Sequence[Dict], show_item_clicks: int,
    clicks: int, option_clicks: int,
    stop_check: Optional[Callable[[], bool]], interval: float,
) -> Tuple[bool, str]:
    """「出示物品」交付界面的一步：点 OCR 框中心的「出示」，等一拍再继续推进。

    返回 `(能继续, 说明)`：True = 已点一次「出示」且未停止（调用方重置停顿计数继续
    循环）；False = 已到 `SHOW_ITEM_CLICK_LIMIT` 次 / 读不到按钮 / 用户停止（说明即
    失败文案）。这屏中央连点与 ESC 都推不动，也不能交给 `_find_option`（右侧栏会把
    右上角货币 HUD 当选项点掉，见 2026-12-27 #1075）。
    """
    if show_item_clicks >= SHOW_ITEM_CLICK_LIMIT:
        return False, (
            f"「出示物品」界面已点 {show_item_clicks} 次「出示」仍未离开"
            f"（连点 {clicks} 次、选项 {option_clicks} 次）"
        )
    btn = _show_item_button(results)
    if btn is None or not btn.get("center"):
        return False, (
            "「出示物品」界面读不到「出示」按钮（版面变了？）"
            f"（连点 {clicks} 次、选项 {option_clicks} 次）"
        )
    clicked = _click_screen(logger, btn["center"])
    logger.info(
        "%s 「出示物品」界面：点「出示」@ (%d, %d)（第 %d 次），继续推进%s",
        LOG_TAG, int(btn["center"][0]), int(btn["center"][1]), show_item_clicks + 1,
        "" if clicked else "（点击返回失败）")
    if not _sleep(interval, stop_check):
        return False, "用户停止"
    return True, ""


def _consign_escape_in_dialogue(
    logger, results: Sequence[Dict], consign_escs: int, last_option_text: str,
    stop_check: Optional[Callable[[], bool]], interval: float,
) -> Tuple[bool, str]:
    """停在寄售/交易页的一步：按 ESC 回退或到上限熔断（2026-12-27 #1075）。

    返回 `(能继续, 说明)`：True = 已按一次 ESC 且未停止（调用方清零停顿计数、继续循环）；
    False = ESC 次数已达 `CONSIGN_ESC_LIMIT` 仍停在寄售页 / 用户停止（说明即失败文案）。
    失败文案保留「非剧情页」「点过的选项文案」与寄售界面词，供 `_record_failure` 取证。
    """
    if consign_escs >= CONSIGN_ESC_LIMIT:
        foreign = _is_foreign_page_after_option(results)
        prefix = f"点击选项「{last_option_text}」后" if last_option_text else ""
        return False, (
            f"{prefix}页面漂到非剧情页（停在寄售/交易页，"
            f"按 ESC {consign_escs} 次仍未退出（回退上限 {CONSIGN_ESC_LIMIT} 次）；"
            f"{foreign or '命中寄售页特征词'}；当前页面：{page_label(results)}），"
            "立即熔断不盲目连点"
        )
    _press_escape(logger)
    logger.info(
        "%s 停在寄售/交易页（OCR 命中寄售专属词）：按 ESC 回退（第 %d/%d 次）",
        LOG_TAG, consign_escs + 1, CONSIGN_ESC_LIMIT,
    )
    if not _sleep(interval, stop_check):
        return False, "用户停止"
    return True, ""


def _advance_dialogue(logger, hwnd, step, stop_check, rect, deadline) -> Tuple[bool, str, List[Dict]]:  # noqa: C901
    """屏幕中心连点推进事件剧情：**选项点完继续推**，直到结算提示或退回游历页。

    2026-12-20 实跑纠正：旧实现在「画面停顿 + 找到第一个选项」时就 `return True`
    当成事件完成（`run_youli_task` 因此返回 `TASK_DONE`）。可游历事件是剧情流——
    用户给的两帧实机图证明：事件开场只有 5~6 个文本区域（「雁门关 / 匠心谁知 /
    回顾 / 金善山 / 一句台词 / 上前询问」），第一个选项点完后面还有台词、可能还有
    第二个选项和结算。当天 18:15 只点到「出手」一次就跑去领奖，看板复核出来
    「未做卡：游历」——**动作做了，事件没做完**。

    现在的终止条件只有两个真结论：
    - 出现结算/领奖浮层（「点击空白*关闭界面」）→ 点空白关掉 = 事件结算完成；
    - 点过选项之后画面回到游历页 → 事件界面已退出 = 事件结束（真做完还要靠
      `_verify_event_finished` 复核起始标记是否消失）。
    选项本身不再是终止条件：点掉继续循环。
    """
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
        with contextlib.suppress(TypeError, ValueError):
            blank_frac = (float(raw_blank[0]), float(raw_blank[1]))
    option_words = tuple(step.get("option_texts") or ())

    stall = 0
    clicks = 0
    option_clicks = 0
    show_item_clicks = 0
    consign_escs = 0
    last_option_text = ""
    # 点了没生效的选项（归一化文案）：记下来不再回点，交给 `_find_option` 换下一个候选
    ineffective_options: List[str] = []
    # 上一拍刚点过的选项 → (归一化文案, 点击前那一帧的文本签名)
    pending_option: Optional[Tuple[str, Tuple[str, ...]]] = None
    results: List[Dict] = []
    last_texts: Optional[List[str]] = None
    while clicks < max_clicks:
        if _stopped(stop_check):
            return False, "用户停止", results
        if time.time() > deadline:
            return False, (
                f"事件推进超时（连点 {clicks} 次、选项 {option_clicks} 次，总预算用尽）"
            ), results
        results = _ocr(logger, hwnd)
        texts = _texts(results)
        if pending_option is not None:
            # 2026-12-28 #1096：点完选项再扫一帧，画面文本指纹没变 = 这一下没生效
            # （点到的是立绘名牌「凤栖梧」这类不是选项的短文本）。OCR 区域数会抖动
            # （噪声单字 7 时有时无），用 `_same_frame_texts` 去噪后比重合度、不要求
            # 逐条完全相等；先等一拍落定再确认，仍一样就记进 `ineffective_options`
            # 不再回点，让 `_find_option` 换下一个候选（没有别的候选时由 STALL_LIMIT
            # 熔断，不原地点 12 次）。
            p_text, p_sig = pending_option
            pending_option = None
            if _same_frame_texts(texts, p_sig):
                if not _sleep(OPTION_EFFECT_SETTLE_SEC, stop_check):
                    return False, "用户停止", results
                results = _ocr(logger, hwnd)
                texts = _texts(results)
                if _same_frame_texts(texts, p_sig):
                    if p_text not in ineffective_options:
                        ineffective_options.append(p_text)
                    last_texts = texts
                    logger.info(
                        "%s 点「%s」后画面文本没变 → 该候选不生效，不再回点，换下一个候选",
                        LOG_TAG, p_text)
        if _hit(texts, BLANK_CLOSE_TEXTS):
            _click_frac(logger, rect, blank_frac)
            logger.info(
                "%s 出现「点击空白」提示（连点 %d 次、选项 %d 次后），点空白关闭",
                LOG_TAG, clicks, option_clicks)
            return True, f"结算提示已关闭（连点 {clicks} 次、选项 {option_clicks} 次）", results
        # 「出示物品」交付界面（2026-12-27 #1075）：中央连点推不动、ESC 也退不出去，
        # 只有点右下「出示」按钮才能把道具交出去继续剧情（用 OCR 框中心，不猜比例）。
        # 必须在「停住 → 找选项」之前拦下来：否则右侧栏会把右上角货币 HUD 当选项点掉。
        if _is_show_item_page(results):
            go_on, why = _step_show_item_in_dialogue(
                logger, results, show_item_clicks, clicks, option_clicks,
                stop_check, interval)
            if not go_on:
                return False, why, results
            show_item_clicks += 1
            last_texts = None
            stall = 0
            continue
        # 点过选项之后画面退回游历页 = 事件界面已经退出（剧情走完了）
        if option_clicks and _is_youli_page(results):
            logger.info(
                "%s 剧情结束已回游历页（连点 %d 次、选项 %d 次）", LOG_TAG, clicks, option_clicks)
            return True, f"已回游历页（连点 {clicks} 次、选项 {option_clicks} 次）", results
        # 停在寄售/交易页（2026-12-27 #1075：点右上角余额进了「纹玉寄售」面板）：
        # 按用户口径先按 ESC 回退（实机 #1077 第一下 ESC 就关掉它露出底下的「出示物品」），
        # 退回剧情/出示物品就继续走；按 CONSIGN_ESC_LIMIT 次仍退不出去才熔断判失败并
        # 拿当帧取证——不许把寄售页当剧情原地盲点到 120 次。
        if _is_consign_page(results):
            go_on, why = _consign_escape_in_dialogue(
                logger, results, consign_escs, last_option_text, stop_check, interval)
            if not go_on:
                return False, why, results
            consign_escs += 1
            last_texts = None
            stall = 0
            continue
        # 点过选项后页面漂到别的非剧情页（中性 30+ 区域页面等）：既不是剧情帧也不是
        # 游历/结算，立即判失败并拿当帧取证，不许原地盲点。
        if option_clicks:
            foreign = _is_foreign_page_after_option(results)
            if foreign:
                return False, (
                    f"点击选项「{last_option_text}」后页面漂到非剧情页（{foreign}；"
                    f"当前页面：{page_label(results)}），立即熔断不盲目连点"
                ), results
        stalled = last_texts is not None and texts == last_texts
        stall = stall + 1 if stalled else 0
        if stall >= 1:
            option = _find_option(results, rect, option_words, ineffective_options)
            if option is not None:
                if option_clicks >= MAX_OPTION_CLICKS:
                    return False, (
                        f"剧情选项已点 {option_clicks} 次仍没走到结算（防无限点选项熔断）"
                    ), results
                _click_screen(logger, option["center"])
                option_clicks += 1
                last_option_text = str(option.get("text") or "")
                pending_option = (_norm(last_option_text), tuple(texts))
                logger.info(
                    "%s 剧情选项 %d：点「%s」，继续推进",
                    LOG_TAG, option_clicks, option.get("text"))
                last_texts = None
                if not _sleep(interval, stop_check):
                    return False, "用户停止", results
                continue
            if stall >= STALL_LIMIT:
                return False, (
                    f"画面连续 {stall} 次点击无变化且找不到选项，"
                    f"判定卡在事件推进（连点 {clicks} 次、选项 {option_clicks} 次，"
                    "既无选项也无「点击空白」提示）"
                ), results
        _click_frac(logger, rect, (0.5, 0.5))
        clicks += 1
        last_texts = texts
        if not _sleep(interval, stop_check):
            return False, "用户停止", results
    return False, (
        f"连点达到最大点击数 {max_clicks} 仍未走到结算"
        f"（选项 {option_clicks} 次，无界连点已熔断）"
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
        _sleep(_ACTION_COOLDOWN_SEC, stop_check)
    return results


def _activity_checkbox_point(item: Dict, rect) -> Optional[Tuple[float, float]]:
    """「下次更新前不再弹出」勾选框中心：文字框左缘往左 29px（1920 宽基准）。

    `item` 是 `_find_point` 命中的 OCR 项：`center` 是屏幕绝对坐标，`box` 是窗口
    局部坐标（`_ocr_scan` 契约）。有 box 按左缘减偏移；没 box 按文字中心减 174px
    同比例落位；两者都没有回落实测比例 `ACTIVITY_POPUP_CHECKBOX_FRAC`。
    """
    left, top, w, h = rect
    try:
        cx, cy = item.get("center")
    except (TypeError, ValueError, AttributeError):
        cx = cy = None
    box = item.get("box") if isinstance(item, dict) else None
    if box and len(box) >= 4 and cx is not None and cy is not None:
        scale = (float(w) / 1920.0) if w else 1.0
        return (left + float(box[0]) - ACTIVITY_POPUP_CHECKBOX_OFFSET_PX * scale, float(cy))
    if cx is not None and cy is not None and w:
        return (float(cx) - ACTIVITY_POPUP_CHECKBOX_OFFSET_FROM_CENTER_PX * float(w) / 1920.0,
                float(cy))
    return _frac_center(rect, ACTIVITY_POPUP_CHECKBOX_FRAC)


def _dismiss_activity_popup(
    logger, hwnd, stop_check, results: Optional[Sequence[Dict]] = None,
) -> Tuple[bool, str, List[Dict]]:
    """关掉活动宣传弹窗（新活动速递）：勾「下次更新前不再弹出」→ 点右上角 ✕ → OCR 复核。

    返回 `(ok, detail, results)`：
      - 没有弹窗 → `(True, "", results)`（调用方无需打日志）；
      - 关掉了 → `(True, "活动弹窗已关闭（…）", 新帧)`；
      - 关不掉 → `(False, 如实原因, 当帧)`，由调用方 `_record_failure` 取证。
    **任何情况下都不点「立即参与」**（会跳活动页——`games/nshm.py` 老口径的真意）。

    2026-12-27 事故：该弹窗盖住游历页中央，任务标记彩色模板匹配不到、报「彩色模板
    未命中」，同一帧又把 100 进度 / 周活跃奖励 / 探域寻珍 / 收尾读板一起带红。
    关闭动作只有两处：勾选框（优先用 OCR 文字框定位，读不到才按实测比例兜底）与
    右上菱形 ✕（实测比例，更新公告会换图但弹窗框架位置稳定）；每次点 ✕ 后 OCR 复核
    「新活动速递/奖励预览/立即参与/下次更新前不再弹出」全部消失才算关掉。
    """
    frame: List[Dict] = list(results) if results is not None else _ocr(logger, hwnd)
    if not _is_activity_popup(frame):
        return True, "", frame
    rect = _rect(hwnd)
    if not rect:
        return False, "活动弹窗未关掉：窗口区域取不到（最小化/句柄失效）", frame

    # ① 勾「下次更新前不再弹出」：勾上后下次再进游历不再弹（不勾只是关掉本次）
    cb = _find_point(frame, (ACTIVITY_POPUP_CHECKBOX_TEXT,), rect)
    if cb is not None:
        pt = _activity_checkbox_point(cb, rect)
        if pt is not None:
            logger.info("%s 活动弹窗：勾「%s」@ (%d, %d)",
                        LOG_TAG, ACTIVITY_POPUP_CHECKBOX_TEXT, int(pt[0]), int(pt[1]))
            _click_screen(logger, pt)
        else:
            _click_frac(logger, rect, ACTIVITY_POPUP_CHECKBOX_FRAC)
        checkbox_note = "已勾「下次更新前不再弹出」"
    else:
        # 文字没读出来也按实测比例点勾选框：点偏了最多落在弹窗空白处，不会点到「立即参与」
        _click_frac(logger, rect, ACTIVITY_POPUP_CHECKBOX_FRAC)
        logger.info("%s 活动弹窗：未读到「%s」，按实测比例点勾选框 @ 比例 %s",
                    LOG_TAG, ACTIVITY_POPUP_CHECKBOX_TEXT, ACTIVITY_POPUP_CHECKBOX_FRAC)
        checkbox_note = "未读到勾选文案，按实测比例点勾选框"
    if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", frame

    # 勾选后复核一次：万一勾选框点击已把弹窗收掉，就不用再盲点 ✕
    frame = _ocr(logger, hwnd)
    if _activity_popup_cleared(frame):
        detail = f"活动弹窗已关闭（新活动速递；{checkbox_note}后消失；OCR 复核特征字已消失）"
        logger.info("%s %s", LOG_TAG, detail)
        return True, detail, frame

    # ② 点右上角菱形 ✕：每点一次等冷却后 OCR 复核，仍读到特征字才补点
    for attempt in range(1, ACTIVITY_POPUP_DISMISS_LIMIT + 1):
        if _stopped(stop_check):
            return False, "用户停止", frame
        logger.info("%s 活动弹窗：点右上角 ✕（第 %d/%d 次）@ 比例 %s",
                    LOG_TAG, attempt, ACTIVITY_POPUP_DISMISS_LIMIT, ACTIVITY_POPUP_CLOSE_FRAC)
        _click_frac(logger, rect, ACTIVITY_POPUP_CLOSE_FRAC)
        if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", frame
        frame = _ocr(logger, hwnd)
        if _activity_popup_cleared(frame):
            detail = f"活动弹窗已关闭（新活动速递；{checkbox_note}；OCR 复核特征字已消失）"
            logger.info("%s %s", LOG_TAG, detail)
            return True, detail, frame
    return False, (
        f"活动弹窗未关掉：点了 {ACTIVITY_POPUP_DISMISS_LIMIT} 次右上角 ✕ 后仍读到"
        f"「新活动速递」类特征字（不点「立即参与」；当帧：{page_label(frame)}）"
    ), frame


def _claim_youli_rewards(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """游历页右下「奖励领取」→ 点一下就算到账（2026-12-20 用户口径）。

    为什么不验按钮：`奖励领取` 是**常驻按钮**——12-14 参考帧（当天还没领）与 12-20
    失败帧（点完、且弹过领奖浮层之后）里，它和右侧收益数字 `+0.00/天`/`+4.50/天`/
    `经验+11.4万/天` 长得一模一样，点完既不消失也不变「已领取」。拿它当到账证据
    等于每天必红（12-19 加的那条「按钮还在 = 未到账」正是这个结果）。

    用户 2026-12-20 定案：「点一下默认到账」。所以这里只保证**点到了**，并如实
    记录证据强度：点后 2~4s 内见到「恭喜获得 / 点击空白*」浮层就写「出现领奖浮层」
    （强证据），没见到就写「未见浮层」（按口径仍算到账，但不冒充看到了证据）。
    找不到按钮仍是空态（今日可能已领），交给调用方当跳过。
    """
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    # 结算卡关掉后一般已回游历页；不在就 ESC 一次再判（等待途中顺手关领奖浮层）。
    results = _ocr(logger, hwnd)
    if not _is_youli_page(results):
        _press_escape(logger)
        _sleep(_ACTION_COOLDOWN_SEC, stop_check)
        ok, results = _wait_page(
            logger, hwnd, _is_youli_page, stop_check, timeout,
            what="游历页", dismiss_reward_popups=True,
        )
        if not ok:
            return False, f"领取奖励前 {timeout:.0f}s 内未回到游历页", results
    item = _find_point(results, YOULI_CLAIM_TEXTS, rect, REWARD_CLAIM_REGION_FRAC)
    if item is None:
        # 区域限定没命中时退回整页找，但必须先确认是游历页（避免点到别处的「领取」）。
        item = _find_point(results, YOULI_CLAIM_TEXTS, rect)
    if item is None:
        return False, "游历页没找到「奖励领取」（今日可能已领，无法确认）", results
    logger.info("%s 点「奖励领取」@ %s", LOG_TAG, item.get("center"))
    _click_screen(logger, item["center"])
    _sleep(_ACTION_COOLDOWN_SEC, stop_check)

    popup_seen = False
    for _ in range(2):
        results = _ocr(logger, hwnd)
        texts = _texts(results)
        if _hit(texts, REWARD_POPUP_TEXTS) or _hit(texts, BLANK_CLOSE_TEXTS):
            popup_seen = True
            results = _dismiss_popups(logger, hwnd, stop_check)
            break
        if _hit(texts, YOULI_CLAIMED_TEXTS):
            return True, "游历奖励已领取（按钮变「已领取」）", results
        _sleep(_ACTION_COOLDOWN_SEC, stop_check)
    if popup_seen:
        return True, "游历奖励已领取（点后出现领奖浮层，已关闭）", results
    return True, "游历奖励已点击领取（用户口径「点一下默认到账」；当帧未见领奖浮层）", results


def _switch_to_town(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """游历页左下「小镇」页签 → 小镇页（F2 收菜）。"""
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    results = _ocr(logger, hwnd)
    if _is_town_page(results):
        return True, "已在小镇", results
    item = _find_point(results, TOWN_TAB_TEXTS, rect, TOWN_TAB_REGION_FRAC)
    if item is None:
        # 竖排拆字（游历页实机读成「小 + 镇」）：按几何把两字拼回来，否则页签点不了。
        center = _tab_center(results, rect, "小镇")
        if center is not None:
            item = {"center": center}
    if item is None:
        item = _find_point(results, TOWN_TAB_TEXTS, rect)
    if item is None:
        return False, "未找到左下「小镇」页签", results
    logger.info("%s 切换「小镇」@ %s", LOG_TAG, item.get("center"))
    _click_screen(logger, item["center"])
    _sleep(_ACTION_COOLDOWN_SEC, stop_check)
    ok, results = _wait_page(logger, hwnd, _is_town_page, stop_check, timeout)
    if not ok:
        return False, f"点「小镇」后 {timeout:.0f}s 内未进入小镇页", results
    return True, "已进入小镇", results


def _switch_to_youli(logger, hwnd, step, stop_check, rect) -> Tuple[bool, str, List[Dict]]:
    """小镇页左下「游历」页签 → 游历页（小镇领完再回游历做事件）。"""
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    results = _ocr(logger, hwnd)
    if _is_youli_page(results):
        return True, "已在游历页", results
    item = _find_point(results, YOULI_TAB_TEXTS, rect, TOWN_TAB_REGION_FRAC)
    if item is None:
        # 竖排拆字（小镇页 #984 实机读成「游 + 历」）：按几何把两字拼回来。
        center = _tab_center(results, rect, "游历")
        if center is not None:
            item = {"center": center}
    if item is None:
        item = _find_point(results, YOULI_TAB_TEXTS, rect)
    if item is None:
        return False, "未找到左下「游历」页签", results
    logger.info("%s 切换「游历」@ %s", LOG_TAG, item.get("center"))
    _click_screen(logger, item["center"])
    _sleep(_ACTION_COOLDOWN_SEC, stop_check)
    ok, results = _wait_page(logger, hwnd, _is_youli_page, stop_check, timeout)
    if not ok:
        return False, f"点「游历」后 {timeout:.0f}s 内未进入游历页", results
    return True, "已进入游历", results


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
    _sleep(_ACTION_COOLDOWN_SEC, stop_check)
    results = _dismiss_popups(logger, hwnd, stop_check)
    return True, "小镇收菜完成", results


def _back_to_main_world(logger, hwnd, stop_check) -> Tuple[bool, str, List[Dict]]:
    """ESC 退回大世界；以 HUD 锚点为准（ESC 在小镇里可能只退一层）。

    子页一律不放行（退到头为止）；已在主世界立刻返回，可重复调用。
    归位规则见 `_recover_to_main_world`。
    """
    return _recover_to_main_world(
        logger, hwnd, stop_check,
        accept_subpages=False, max_esc=ESC_RETRY_LIMIT, what="大世界",
    )


# ── 模块内两条路径：游历一趟（有事件就做 + 领奖励）/ 小镇领取一趟 ────────────

def _verify_event_finished(
    logger, hwnd, step, scales, confidences, stop_check, rect, marker_center,
) -> Tuple[bool, str, List[Dict]]:
    """事件推进之后的复核：**回到游历页 + 起始标记消失**，两条都满足才算真做完。

    为什么要复核（2026-12-20）：18:15 那次事件只点了一个选项就去领挂机收益，
    脚本自认为完成，看板复核却是「未做卡：游历」。动作做完 ≠ 事件做完，判据得落在
    结果上——游历页上原来那个事件标记消失了，才证明这个事件被消耗掉了。

    标记比对带距离：地图上可能同时挂着别的标记，只要不在起始位置 ±
    `MARKER_SAME_RADIUS_PX` 内，就不当成"同一个事件没做"。没拿到起始坐标
    （候选点通道之外的情况）时退化成「事件界面已退出」这一条。
    """
    timeout = float(step.get("step_timeout_sec") or DEFAULT_STEP_TIMEOUT_SEC)
    results = _ocr(logger, hwnd)
    if not _is_youli_page(results):
        if _is_reward_popup(results):
            # 2026-12-22 #985：结算点掉后紧接着又弹一层「恭喜获得 / 点击空白处关闭
            # 界面」（4 个奖励图标 + 「3」「1.2万」）。ESC 关不掉它，先点空白。
            _click_frac(logger, rect, DEFAULT_BLANK_POINT_FRAC)
            logger.info("%s 事件结算后又弹领奖浮层（恭喜获得/点击空白*），点空白关闭", LOG_TAG)
            if not _sleep(_ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止", results
        else:
            _press_escape(logger)
            _sleep(_ACTION_COOLDOWN_SEC, stop_check)
        ok, results = _wait_page(
            logger, hwnd, _is_youli_page, stop_check, timeout,
            what="游历页", dismiss_reward_popups=True,
        )
        if not ok:
            return False, (
                f"事件推进后 {timeout:.0f}s 内没回到游历页（剧情可能还没走完）"
            ), results
    if marker_center is None:
        return True, "事件界面已退出（没拿到起始标记坐标，无法比对标记）", results
    hit, detail = _locate_marker(logger, hwnd, step, scales, confidences)
    if hit:
        try:
            dx = float(hit[0]) - float(marker_center[0])
            dy = float(hit[1]) - float(marker_center[1])
        except (TypeError, ValueError, IndexError):
            dx = dy = 0.0
        if (dx * dx + dy * dy) ** 0.5 <= MARKER_SAME_RADIUS_PX:
            return False, (
                f"事件标记还在原位置（{detail}；起始 {tuple(marker_center)}、"
                f"复核 {tuple(hit)}），事件没做完"
            ), results
    return True, f"事件标记已消失（{detail or '模板未再命中'}）", results


def run_youli_task(
    logger, hwnd, step, scales, confidences, stop_check, deadline,
) -> Tuple[str, str]:
    """在游历页做一次游历事件：点任务标记 → 任务卡「前往」→ 中心连点推进。

    返回 (状态, 说明)，状态三档（用户 2026-12-16 口径：「看看游历有没有能做的」）：
    - `TASK_DONE`：事件推进完了（「奖励领取」由 `run_youli_visit` 接着点）；
    - `TASK_NONE`：地图上没有可点的标记 / 点过候选点也没等到任务卡 —— 今天没得做，
      **不是失败**，不要让整块日课因此判红；
    - `TASK_FAILED`：定位通道坏了（模板缺失 / 模板匹配异常）或事件卡住 —— 如实失败并取证。
    """
    scales, confidences = resolve_match_params(scales, confidences, logger)
    rect = _rect(hwnd)
    if not rect:
        return TASK_FAILED, "窗口区域取不到（最小化/句柄失效）"
    marker_out: List = []
    ok, detail, results = _open_task_card(
        logger, hwnd, step, scales, confidences, stop_check, rect, marker_out=marker_out)
    if not ok:
        if TASK_ATTEMPT_HINT in detail:
            logger.info("%s %s（按「今天没得做」跳过）", LOG_TAG, detail)
            return TASK_NONE, detail
        _record_failure(logger, hwnd, "打开任务", detail, results)
        return TASK_FAILED, detail
    logger.info("%s %s", LOG_TAG, detail)

    # 任务卡上的「前往」（短串 + 排除「前往航海」这类常驻页签词）
    go = _task_card_go_item(results)
    if go is None:
        results = _ocr(logger, hwnd)
        go = _task_card_go_item(results)
    if go is None:
        _record_failure(logger, hwnd, "点前往", "任务卡上未找到「前往」", results)
        return TASK_FAILED, "任务卡上未找到「前往」"
    logger.info("%s 点「前往」@ %s", LOG_TAG, go.get("center"))
    _click_screen(logger, go["center"])
    if not _sleep(_ACTION_COOLDOWN_SEC * 2, stop_check):
        return TASK_FAILED, "用户停止"

    ok, detail, results = _advance_dialogue(logger, hwnd, step, stop_check, rect, deadline)
    if not ok:
        _record_failure(logger, hwnd, "对话推进", detail, results)
        return TASK_FAILED, detail
    logger.info("%s %s", LOG_TAG, detail)

    # 动作做完 ≠ 事件做完（2026-12-20）：回游历页复核起始标记是否消失。
    marker_center = marker_out[0] if marker_out else None
    ok, verify_detail, results = _verify_event_finished(
        logger, hwnd, step, scales, confidences, stop_check, rect, marker_center)
    if not ok:
        _record_failure(logger, hwnd, "事件完成复核", verify_detail, results)
        return TASK_FAILED, verify_detail
    logger.info("%s %s", LOG_TAG, verify_detail)
    return TASK_DONE, f"{detail}；{verify_detail}"


def ensure_youli_page(logger, hwnd, step, stop_check) -> Tuple[bool, str]:
    """保证在「游历」页：已经在就直接过；模块开在小镇页就点左下「游历」页签切过去。"""
    rect = _rect(hwnd)
    if not rect:
        return False, "窗口区域取不到（最小化/句柄失效）"
    results = _ocr(logger, hwnd)
    if _is_youli_page(results):
        return True, "已在游历页"
    if not _is_module_open(results, rect):
        return False, f"当前不在游历/小镇页（模块没打开；当帧：{page_label(results)}）"
    ok, detail, _results = _switch_to_youli(logger, hwnd, step, stop_check, rect)
    return ok, detail


def run_youli_visit(
    logger,
    hwnd,
    step,
    *,
    scales=None,
    confidences=None,
    stop_check: Optional[Callable[[], bool]] = None,
    deadline: Optional[float] = None,
) -> Tuple[bool, str, str]:
    """游历页一趟：**只看游历**——有事件就做一次（`run_youli_task`）→ 点「奖励领取」。

    用户口径（2026-12-16）：「子任务没有顺序，是看识别的，哪个刷出来了做哪个，刷到游历
    走游历路径，刷到小镇走小镇路径，免得已经刷到其中一个了还非要刷到另一个浪费时间」。
    所以这条路径**不碰小镇**（小镇领取走 `claim_town_once`，由看板「小镇」卡触发），
    也**不要求**地图上一定有事件（今天没得做是空态，不是失败）。

    调用前必须已经在游历页（`ensure_youli_page`）；ESC 回大世界/回看板由调用方负责。
    返回 (是否成功, 说明, 状态)：状态是 `TASK_DONE` / `TASK_NONE` / `TASK_FAILED`。
    """
    step = dict(step or {})
    scales, confidences = resolve_match_params(scales, confidences, logger)
    if deadline is None:
        try:
            timeout = max(30.0, float(step.get("timeout_sec") or DEFAULT_TIMEOUT_SEC))
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT_SEC
        deadline = time.time() + timeout
    if not _rect(hwnd):
        return False, "窗口区域取不到（最小化/句柄失效）", TASK_SKIPPED
    if _stopped(stop_check):
        return False, "用户停止", TASK_SKIPPED
    if time.time() > deadline:
        return False, "游历页一趟前总预算已用尽", TASK_SKIPPED

    ok, detail = ensure_youli_page(logger, hwnd, step, stop_check)
    if not ok:
        _record_failure(logger, hwnd, "切游历", detail, _ocr(logger, hwnd))
        return False, detail, TASK_SKIPPED
    logger.info("%s %s", LOG_TAG, detail)

    # 活动宣传弹窗（新活动速递）会盖住游历地图中央：先关掉再找任务标记，关不掉如实报红
    ok, detail, results = _dismiss_activity_popup(logger, hwnd, stop_check)
    if not ok:
        _record_failure(logger, hwnd, "关闭活动弹窗", detail, results)
        return False, detail, TASK_SKIPPED
    if detail:
        logger.info("%s %s", LOG_TAG, detail)

    status, detail = run_youli_task(
        logger, hwnd, step, scales, confidences, stop_check, deadline)
    if status == TASK_FAILED:
        return False, f"游历事件失败：{detail}", TASK_FAILED
    note = "游历事件完成" if status == TASK_DONE else "游历暂无可做任务（地图上没有可点标记）"

    # 游历页右下「奖励领取」：事件做过、或挂着累积收益都点一下。
    # 空态（压根没按钮，今日可能已领）不算失败；**点了没到账算失败**并取证（2026-12-19）。
    ok, claim_detail, results = _claim_youli_rewards(logger, hwnd, step, stop_check,
                                                    _rect(hwnd) or (0, 0, 1, 1))
    if not ok and claim_detail.startswith("游历页没找到"):
        return True, f"{note}；{claim_detail}", status
    if not ok:
        _record_failure(logger, hwnd, "领取游历奖励", claim_detail, results)
        return False, claim_detail, status
    return True, f"{note}；{claim_detail}", status


def claim_town_once(logger, hwnd, step, stop_check) -> Tuple[bool, str]:
    """小镇领取一趟（给看板「小镇」卡用）：切到小镇页 → 「点击领取」/F2 → 关浮层。

    用户口径（2026-12-16）：小镇有它**自己**的卡与路径，「刷到小镇就走小镇路径」，
    别为了没刷出来的游历多做一步。所以这里**不碰游历**，也不看任务标记——只领收益
    （「点击领取」自带 F2 文案；当天领过按钮就不出现 → 空态跳过，不算失败）。

    调用前必须已经在模块内（游历页或小镇页）。返回 (是否成功, 说明)。
    """
    rect = _rect(hwnd)
    if not rect:
        return False, "窗口区域取不到（最小化/句柄失效）"
    frame = _ocr(logger, hwnd)
    if not _is_module_open(frame, rect):
        return False, f"当前不在游历/小镇页（模块没打开；当帧：{page_label(frame)}）"
    # 活动宣传弹窗同样会盖在模块页上（点「小镇」卡进模块也会弹）：先关掉再切页签
    ok, detail, results = _dismiss_activity_popup(logger, hwnd, stop_check, results=frame)
    if not ok:
        _record_failure(logger, hwnd, "关闭活动弹窗", detail, results)
        return False, detail
    if detail:
        logger.info("%s %s", LOG_TAG, detail)
    ok, detail, results = _switch_to_town(logger, hwnd, step, stop_check, rect)
    if not ok:
        _record_failure(logger, hwnd, "切小镇", detail, results)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)
    ok, detail, results = _claim_town_harvest(logger, hwnd, step, stop_check, rect)
    if not ok:
        _record_failure(logger, hwnd, "小镇领取", detail, results)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)
    return True, detail


# ── 入口 ────────────────────────────────────────────────────────────────────

def load_daily_step(logger: Optional[logging.Logger] = None) -> Optional[dict]:
    """取 flow_configs.json 里 `NSHM_DAILY` 的 `nshm_youli` 步骤参数。

    返回 None 表示**流程没配 / `enabled: false` / 没有该步骤**，调用方据此跳过
    游历并留痕——别把它当失败（缺配置不该把同一次任务里的战令收益也判红）。

    为什么复用流程配置、不在 app 配置里另开一套参数：`marker_templates`、
    `marker_point_fracs`、步骤级 `timeout_sec` 这些是用户按实机帧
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
    """逆水寒「日课 → 游历」日常：主世界 → 青崖书 → 游历页（有事件就做一次）→ 回大世界。

    **只管游历**：小镇是另一张卡、另一条路径（看板「小镇」卡 → `claim_town_once`）。
    用户 2026-12-16 口径「子任务没有顺序，哪个刷出来了做哪个」——游历卡被认出来就走这条，
    不为没刷出的小镇多切换一次页签。返回 (是否成功, 说明)。任一步失败都如实返回失败
    原因（不静默跳过、不写成成功），并把当帧 OCR 落到 flow_failures 供
    `tools/flow_failure_report.py` 聚合。
    """
    step = dict(step or {})
    scales, confidences = resolve_match_params(scales, confidences, logger)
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

    # 新活动速递宣传弹窗会盖住游历页中央（`_is_module_open` 只看背景页签仍判"已进入"）：
    # 先勾「下次更新前不再弹出」+ 点 ✕ 并 OCR 复核；关不掉如实报红取证，绝不点「立即参与」。
    ok, detail, results = _dismiss_activity_popup(
        logger, hwnd, stop_check, results=results)
    if not ok:
        _record_failure(logger, hwnd, "关闭活动弹窗", detail, results)
        return False, detail
    if detail:
        logger.info("%s %s", LOG_TAG, detail)

    # 只看游历：小镇有自己的卡与路径（看板「小镇」卡走 claim_town_once），
    # 不能因为游历这张卡在就顺手去切换小镇页白跑一趟（2026-12-16 用户校正）。
    ok, detail, _status = run_youli_visit(
        logger, hwnd, step, scales=scales, confidences=confidences,
        stop_check=stop_check, deadline=deadline,
    )
    if not ok:
        _record_failure(logger, hwnd, "游历一趟", detail, _ocr(logger, hwnd))
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    ok, detail, results = _back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        _record_failure(logger, hwnd, "回大世界", detail, results)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    return True, f"游历完成：{detail}"
