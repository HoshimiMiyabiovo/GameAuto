"""逆水寒手游：NGP 启动器接管 + 登录/选角/主世界判定（2026-12-08 实机固化）。

12-06 只把启动链记进档案，登录页之后仍靠人工；12-07 管理员权限下把整条
链路走通并进入主世界；12-08 再跑一遍发现界面文案已改版，本模块按**页面阶段**
固化，不再用单颗按钮字面量硬顶：

    Launcher.exe（asInvoker，拉起壳后自己退出）
      → NGP/LootHoarder.exe（Electron 壳，requireAdministrator，窗口标题
        「逆水寒手游」；启动时会先跑 nshm_patcher 校验文件，可能弹
        「逆水寒手游启动器（x.y.z）可更新」）
      → 壳主界面点「闯荡江湖」→ game/nshm.exe -ngp（继承管理员）
      → 本体登录页（UniSDK，账号已记住：156****8168）
      → 点「进入游戏」→（账号已在别处登录时先弹「该账号已经登录，是否顶号？」，
        点右侧「确认」顶号）→ 加载页（「进入游戏中 xx%」）→ 选角页
      → 点右下角「进入游戏」→ 主世界（HUD：跳跃空格 / 冲刺左Shift / 上马 / 承影）

实机口径（2026-12-08，1920x1080，启动器 3.0.4096）：

- 壳与本体都提权。非管理员进程连窗口都点不进去（UIPI 静默吞点击），所以
  本模块**第一步就查 IsUserAnAdmin**，不满足直接诚实失败，别让 OCR 空转。
- 壳/登录页/选角页全是自绘（Electron + UniSDK + 引擎 UI），没有 UIA 控件，
  只认 OCR 文字；每次扫描统一走 `scan_window`，阶段判定与找点共用同一帧，
  不重复截图。
- **壳主界面按钮 12-08 已改叫「闯荡江湖」**（12-07 之前是「进入游戏」）。
  壳里点不到「闯荡江湖」就永远起不来本体，`SHELL_ENTRY_TEXTS` 两个都留，
  新版本优先。
- **点「闯荡江湖」后可能先弹「可用运行内存不足」确认框**（2026-12-15 21:11 实机）：
  `提示 / 您的当前可用运行内存为2.7GB…是否继续启动游戏？/ 取消 / 继续启动`
  （确认框中心 (1090,653)≈0.60 窗高）。旧逻辑只认入口文案 → 这一屏找不到入口，
  空等到超时。`_click_shell_entry` 现在先找「继续启动」（`LOW_MEMORY_CONTINUE_TEXTS`，
  4 字单字容错）点掉再找入口，**绝不点左侧「取消」**；漏识/点不动按超时诚实失败。
- **登录页同时存在「进入游戏」和「闯荡江湖」**：前者是真正登录按钮
  （卡片中央，约 y=0.56），后者是竖排/底部装饰位，12-08 实测连点 14 次
  页面纹丝不动。登录阶段只点「进入游戏」，且用 exact 匹配——加载页的
  「进入游戏中」是包含关系，用子串会误点。
- **点「进入游戏」后可能先弹「顶号」确认框**（2026-12-13 16:56 / 20:51 实机帧）：
  `提示 / 该账号已经登录，是否顶号？/ 取消 / 确认`，1920x1080 下取消@(180,535)、
  确认@(1737,535)。旧阶段判定没有这一屏 → UNKNOWN 只等不点，弹窗一直挂着，
  最后窗口在登录/加载过程中被关闭（#805/#806）。现在 `detect_stage` 最先认
  `account_conflict`（专属词「顶号」，或「已经登录 + 确认」双证据），
  `_drive_to_main` 只点窗口右半边（x≥0.62w）的「确认」，**绝不点左侧「取消」**；
  最多 3 次，漏识/点不动按 45s 或点击上限诚实失败。
- 登录成功后是**加载页**（`进入游戏中 xx%` + 资源版本），约 1 分钟；再到
  **选角页**（`登录展示` + `资讯` + 右下角「进入游戏」），点它才进主世界。
  12-08 实测登录点击 → 主世界约 3 分 12 秒，12-07 的 300s 接管预算会卡线，
  配置改为 480s（模块内上限 540s，仍低于任务心跳看门狗 600s）。
  **加载文案会中途换**（2026-12-18 #901 实机）：同一轮前半段是
  `正在初始化游戏 xx%`，到 80% 换成 `加载游戏中 80.00%`。只认旧文案时这一帧
  掉进兜底的「公告」判据 → 判成公告面板 → 零等待强杀（见下条），所以
  `LOADING_ANCHORS` 要同时认「进入/加载」两套写法。
- **登录后会弹整屏「公告」阅读面板**（2026-12-13 19:39 实机帧）：左侧公告列表 +
  正文 + 底部居中「进入游戏」，把开始页/选角页完全盖住，`闯荡江湖 / 更换 /
  新世界 / 退出` 一个都读不到。旧判据返回 UNKNOWN 后只等不点，白等满 480s。
  现在按「`公告` 字样」判公告面板（排在所有具体判据之后），点底部按钮关闭；
  按钮漏识/点不动按 45s 或点击上限诚实收口，不空烧满预算。两道保险（12-18 补）：
  ①**离开公告面板即作废 45s 起点**（`announcement_since = None`），误判回头要重新计时，
  不再拿着几分钟前的起点第一帧就判死；②**进度条还在涨就只等不点、不启动止损**——
  加载画面被误判成公告面板时，`parse_loading_percent` 读到百分比在推进即认定仍在加载。
- 主世界用 HUD 锚点双帧确认（`跳跃`/`冲刺`/`上马`/`承影` 命中 ≥2 个，连续
  2 帧），不再把“登录按钮消失”当成功——加载页/选角页也会让按钮消失。
- 进入主世界后还会弹「新活动速递」和「邮箱邮件积压」提示；它们不挡登录，
  本模块不代点（「立即参与」会跳活动页，X 按钮无文字定位不到），交给后续
  日常流程按目标态处理。
- 12-06 记录的单实例锁 `%APPDATA%\\逆水寒手游\\lockfile` 仍有效：启动器 stub
  已在跑时不要再拉第二次，模块只在确认 Launcher/LootHoarder 进程都不存在
  时才自动补拉。

接线：apps.Nshm.post_launch_ensure_main == "nshm" 时由 automation_controller
在启动器拉起后调用 ensure_game_main；launcher 路径取 apps 配置，缺省不补拉。
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

LOGGER = logging.getLogger("GameAutomation")

SHELL_PROCESS = "LootHoarder.exe"
LAUNCHER_NAME = "Launcher.exe"
GAME_PROCESS = "nshm.exe"

# 壳主窗标题是「逆水寒手游」；更新弹窗标题是「逆水寒手游启动器（x.y.z）可更新」，
# 两者同进程，靠「可更新」先分流，避免把弹窗当主窗点。
SHELL_TITLE_KEYWORDS = ("逆水寒",)
UPDATE_TITLE_KEYWORDS = ("可更新", "发现新版本", "新版本")

# 更新弹窗统一取消（按当前版本继续）。exact 匹配，防止点到「取消自动更新」类长文案。
UPDATE_CANCEL_TEXTS = ("取消", "稍后再说", "稍后", "关闭")

# 页面阶段（同一窗口内随进度切换，靠 OCR 证据判定，不靠进程/标题）。
STAGE_SHELL = "shell"
STAGE_LOGIN = "login"
STAGE_ACCOUNT_CONFLICT = "account_conflict"
STAGE_ANNOUNCEMENT = "announcement"
STAGE_LOADING = "loading"
STAGE_CHARACTER_SELECT = "character_select"
STAGE_MAIN = "main"
STAGE_UNKNOWN = "unknown"

STAGE_LABELS = {
    STAGE_SHELL: "启动器主界面",
    STAGE_LOGIN: "登录页",
    STAGE_ACCOUNT_CONFLICT: "顶号确认框",
    STAGE_ANNOUNCEMENT: "公告面板",
    STAGE_LOADING: "加载页",
    STAGE_CHARACTER_SELECT: "选角页",
    STAGE_MAIN: "主世界",
    STAGE_UNKNOWN: "过渡/未知页面",
}

# 壳主界面：12-08 起是「闯荡江湖」，旧版本仍是「进入游戏」，两个都认。
SHELL_ENTRY_TEXTS = ("闯荡江湖", "进入游戏")
# 登录后开始页的区服行（2026-12-28 14:17 实机帧）：「● 选择服务器  更换」。
# **这一行不是我们要点的按钮**，它是「客户端还没完成 UniSDK 登录/选服」的信号：
# 实机证据（NtUniSdk.log）显示这屏正对着 UniSDK 登录框（360x400 @ 780,340），
# mpay login success 之后还要 CheckEnter→roleEnter 才算进服；这段时间点
# 「闯荡江湖」全是空点（12-13 两轮 480s 白等、12-28 三连点无响应都是它）。
# 也不手动去点「选择服务器」开区服列表：选错服 = 进新号（数据不可逆），而
# 「本账号有角色的那个服」在列表里只有头像标记，OCR 认不出来。
SERVER_SELECT_TEXTS = ("选择服务器",)
# 壳「可用运行内存不足」确认框（2026-12-15 实机手控）：点「闯荡江湖」后本机可用内存低
# （实测提示 2.7GB）时壳会弹「提示 / 您的当前可用运行内存为…是否继续启动游戏？/ 取消 /
# 继续启动」。只有「继续启动」能推进；旧逻辑只找「闯荡江湖/进入游戏」→ 这一屏找不到
# 入口，白等到超时。用 find_entry 的 4 字单字容错找它（实测中心 (1090,653)≈0.60 窗高，
# y 下限与入口同一带），绝不点左侧「取消」。
LOW_MEMORY_CONTINUE_TEXTS = ("继续启动",)
# 登录页：只认「进入游戏」；页面上的「闯荡江湖」是装饰位，点了不动。
# 选角页同理，只是位置在右下角（y≈0.88）。
ENTRY_TEXTS = ("进入游戏",)

# 页面专属锚点（阶段判定只用这些界面标签，不掺日志/公告正文）。
SHELL_ANCHORS = ("当前版本", "新世界")
LOGIN_ANCHORS = ("使用其他账号登录", "退出")
# 加载页：12-07 记的是「进入游戏中 xx%」，12-18 实机帧变成「加载游戏中 80.00%」
# （同一轮加载前半段还是「正在初始化游戏 55.00%」，后半段换文案），12-25 版本更新后
# 又出现「着色器渲染中 20.02%」「清理废弃资源文件」「删除废弃配置资源」「正在更新表数据」
# 「正在同步资源」「校验预下载补丁文件」「正在为您准备加载游戏」。这些维护/初始化画面
# 同帧必带 `%` 或 `资源版本`，一起认才能避免掉进「公告/未知页面」误判。
LOADING_ANCHORS = (
    "进入游戏中",
    "加载游戏中",
    "加载中",
    "正在初始化",
    "初始化游戏",
    "着色器渲染中",
    "清理废弃资源文件",
    "删除废弃配置资源",
    "正在更新表数据",
    "正在同步资源",
    "校验预下载补丁文件",
    "正在为您准备加载游戏",
)
# 进度百分比行：
# ① 非锚点行仍走严格正则（`80%` / `55.00%` / `加载进度校验中80.00%`）：必须是
#   「短前缀 + 数字%」的独立进度条文本；公告/协议正文里的长句百分比不算。
# ② 命中已知 `LOADING_ANCHORS` 的行允许长前缀、尾随提示（「，可能需要几分钟…」）
#   和逗号小数点（`60,30%`）——12-25 实机「着色器渲染中 20.02%，可能需要几分钟…」
#   与「正在清理废弃资源文件，请稍候0.02%」都会被严格正则漏掉。
LOADING_PROGRESS_RE = re.compile(r"^[^\d%]{0,8}(\d{1,3}(?:\.\d+)?)\s*%$")
LOADING_ANCHOR_PERCENT_RE = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s*%")
# 进度最后一次变化的时刻在这么久以内 → 认定加载仍在推进。加载页实机约 1 分钟，
# 留 2 倍余量；真公告面板不会有进度条在涨。
LOADING_PROGRESS_HOLD_SEC = 120.0
# 加载/着色器/清理阶段确认有真实前进（新阶段或同阶段百分比严格上涨）时，允许把
# `deadline` 往后顺延到 `now + LOADING_EXTEND_GRACE_SEC`，总顺延不超过
# `MAX_LOADING_EXTEND_SEC`（15 分钟）。这样版本更新后的着色器渲染不会被 480s 固定预算
# 半路强杀（12-25 #1032/#1039），进度真卡死或超封顶仍诚实超时收口。
# 任务心跳在 `_sleep` 里每 0.25s 自动续拍，不会撞 600s 看门狗。
LOADING_EXTEND_GRACE_SEC = 180.0
MAX_LOADING_EXTEND_SEC = 900.0
CHARACTER_SELECT_ANCHORS = ("登录展示", "资讯")
# 主世界 HUD：默认按键提示 + 坐骑/技能图标，命中 2 个即算（UI 缩放/改键后仍稳）。
MAIN_HUD_ANCHORS = ("跳跃", "冲刺", "上马", "承影")
# 主世界底部中央的等级行（实机 99(28)级）。2026-12-15 提权实跑（flow_failures #821）：
# 进主世界几分钟后 HUD 键位提示会变半透明，整帧 OCR 只读到 10 个文本、4 个 HUD 锚点
# 全漏 → 主世界被判成过渡/未知页面，_back_to_main_world / 战令前置检查连环判红，还会
# 盲按 ESC 把主界面菜单打开。同一帧里等级行稳定可读（conf 0.97）。其它页面的等级写法
# 是「86级」「等级87可得」「小镇已满级」，没有「数字(数字)级」格式（全量互斥矩阵：
# 青崖书/游历/小镇/侠缘/赠礼/拍照/战令/开箱结果浮层帧 0 命中）→ 作为主世界第二判据。
MAIN_LEVEL_RE = re.compile(r"^\d+\(\d+\)级$")
# 同一行等级行的**拆框形态**（2026-12-20 实机 #948/#949/#950）：`99`、`(28)`、`级`
# 三段颜色不同（淡紫 / 金 / 白），压在花丛这类杂乱背景上时检测头会把它们切开，
# 同一屏连扫三帧分别读成「99 + (28)级」「28)级（左括号丢）」「整行漏检」。只剩
# 「(数字)级」这一截时仍认主世界——其它页面的等级写法（86级 / 等级87可得 /
# 小镇已满级）没有括号，全部参考帧互斥矩阵 0 命中。单独的「99」「级」不认。
MAIN_LEVEL_TAIL_RE = re.compile(r"^\(?\d+\)级$")
# ESC 系统菜单（主世界里按 ESC 开出的功能宫格，压在主世界 HUD 上面）。它**不是**
# 主世界：菜单开着时 F1/F4 热键与点击都会被它吃掉，流程必须先把它关掉。
# 2026-12-20 实机：日课起手把主世界判成「不是主世界」→ ESC 把菜单打开 → 菜单
# 帧 5 张里专属词命中 3~4 个、功能宫格标签 33~34 个，而其它全部页面宫格标签
# 最多 2 个。专属词是正向认菜单的主力（like_back 点「主页」也用它）；宫格计数
# 是**排除主世界**时的兜底——负向判定要的是召回，专属词偶发漏读不能让菜单帧
# 漏成主世界。
ESC_MENU_ANCHORS = ("自断经脉", "脱卡", "扭蛋机", "抽奶茶券")
ESC_MENU_MIN_ANCHORS = 2
ESC_MENU_GRID_LABELS = (
    "角色", "装备", "背包", "设置", "任务", "副本", "外观", "武功", "庄园", "派对",
    "剧组", "身份", "闲趣", "技能", "珍玩", "收藏", "世界", "排行", "师徒", "帮会",
    "教程", "结义", "情缘", "主页", "传送", "宠物", "工坊", "群侠", "约战", "攻略",
)
ESC_MENU_GRID_MIN = 6
# 整屏公告阅读面板的「公告」字样（标题/左侧列表多次出现，正文长句里也有）。
# 登录页/开始页右侧栏也有「公告」，所以本判据必须排在所有具体判据之后；
# 走到那里还带「公告」的只剩公告面板（含按钮被漏识的帧——那种按 45s 止损）。
ANNOUNCEMENT_ANCHOR = "公告"

# 顶号确认框（2026-12-13 16:56 / 20:51 实机帧）：点「进入游戏」后 UniSDK 弹
# 「提示 / 该账号已经登录，是否顶号？/ 取消 / 确认」，1920x1080 实测文字中心
# 取消@(180,535)、确认@(1737,535)。旧判据没有这一屏 → UNKNOWN 只等不点，
# 弹窗一直挂着，最后窗口在登录/加载过程中被关闭（#805/#806）。
# 判据只用弹窗专属词「顶号」，或「已经登录 + 确认」双证据，不碰正常页面。
ACCOUNT_CONFLICT_ANCHORS = ("顶号",)
ACCOUNT_CONFLICT_MESSAGE = "已经登录"
# 「确认」只认这几个写法；只允许点窗口右侧（取消在左侧），绝不点「取消」。
CONFIRM_TEXTS = ("确认", "確認", "确定", "確定")
CONFIRM_REGION_LEFT_FRAC = 0.62
CONFIRM_REGION_TOP_FRAC = 0.30
CONFIRM_REGION_BOTTOM_FRAC = 0.70

OCR_MIN_CONFIDENCE = 0.6
# 入口按钮都在窗口中下部：壳 y≈0.76，登录 y≈0.56，选角 y≈0.88。
ENTRY_REGION_TOP_FRAC = 0.45
CHARACTER_ENTRY_TOP_FRAC = 0.6
CLICK_RETRY_SEC = 6.0
# 同一阶段最多点几次；每次点击都要等 CLICK_RETRY_SEC，避免连点刷屏。
ENTRY_CLICK_LIMIT = 3
# 主世界要连续命中的帧数（单帧可能只是加载页/选角页的过渡残影）。
MAIN_CONFIRM_FRAMES = 2
# 登录页出现但没有「进入游戏」（未记住账号/需要验证码）时，等这么久就诚实失败。
LOGIN_NO_ENTRY_WAIT_SEC = 60.0
# 2026-12-13 实机校正（UniSDK 日志证伪了「登录态失效」的猜想）：13:14:29 本体
# LOGIN SUCCESS、13:14:31 roleEnter——**登录是成功的**。之后本体停在「账号 / 公告 /
# 协议 / 修复 / 设备 / 新世界 + 闯荡江湖」的开始页，真正该点的就是「闯荡江湖」
# （旧文档记过：登录页上的「闯荡江湖」是装饰位，点了不动——所以多点几下也没有
# 副作用）。旧逻辑把这一屏判成壳主界面后只等不点，两轮各白等 480s。
# 现在：本体窗口进入 shell 阶段就按入口点，最多 ENTRY_CLICK_LIMIT 次。
# 开始页没有任何可点入口（既不是登录/加载，也找不到「闯荡江湖/进入游戏」）时的
# 止损秒数：这种多是被遮挡/改版，继续等只是空烧预算。
SHELL_NO_ENTRY_WAIT_SEC = 45.0
MIN_TIMEOUT_SEC = 30.0
# 任务心跳看门狗默认 600s 无心跳止损：本模块全程在任务线程里等，预算不能贴着它。
MAX_TIMEOUT_SEC = 540.0


def _stop(stop_check: Optional[Callable[[], bool]]) -> bool:
    return bool(stop_check and stop_check())


def _sleep(seconds: float, stop_check: Optional[Callable[[], bool]] = None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 + 续任务心跳）。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)


def is_admin() -> bool:
    """当前进程是否已提权（壳是 requireAdministrator，点击也受 UIPI 限制）。"""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _process_running(name: str) -> bool:
    try:
        import psutil

        wanted = name.lower()
        for proc in psutil.process_iter(["name"]):
            if (proc.info.get("name") or "").lower() == wanted:
                return True
    except Exception as exc:
        LOGGER.debug("[逆水寒] 查询进程 %s 失败: %s", name, exc)
    return False


def _visible_windows_for_process(process_name: str) -> List[Tuple[int, str, int]]:
    """返回进程的可见顶层窗口 [(hwnd, 标题, 面积)]，面积从大到小。"""
    try:
        import psutil
        import win32gui
        import win32process
    except Exception as exc:
        LOGGER.debug("[逆水寒] 窗口枚举依赖不可用: %s", exc)
        return []

    wanted = process_name.lower()
    pids = set()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if (proc.info.get("name") or "").lower() == wanted:
                pids.add(int(proc.info["pid"]))
        except Exception:
            continue
    if not pids:
        return []

    found: List[Tuple[int, str, int]] = []

    def callback(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid not in pids:
                return
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            width, height = right - left, bottom - top
            if width <= 0 or height <= 0:
                return
            # 最小化窗口的占位矩形（-32000 起）不是真实位置。
            if left <= -30000 and top <= -30000:
                return
            found.append((int(hwnd), win32gui.GetWindowText(hwnd) or "", width * height))
        except Exception:
            return

    try:
        win32gui.EnumWindows(callback, None)
    except Exception as exc:
        LOGGER.debug("[逆水寒] EnumWindows 失败: %s", exc)
        return []
    found.sort(key=lambda item: item[2], reverse=True)
    return found


def find_update_window() -> int:
    """启动器更新弹窗（独立顶层窗口）的 HWND；没有返回 0。"""
    for hwnd, title, _ in _visible_windows_for_process(SHELL_PROCESS):
        if any(keyword in title for keyword in UPDATE_TITLE_KEYWORDS):
            return hwnd
    return 0


def find_shell_window() -> int:
    """NGP 壳主窗 HWND；没有返回 0。"""
    windows = _visible_windows_for_process(SHELL_PROCESS)
    for hwnd, title, _ in windows:
        if any(keyword in title for keyword in UPDATE_TITLE_KEYWORDS):
            continue
        if any(keyword in title for keyword in SHELL_TITLE_KEYWORDS):
            return hwnd
    # Electron 主窗偶发标题为空：退回面积最大的非更新窗。
    for hwnd, title, _ in windows:
        if not any(keyword in title for keyword in UPDATE_TITLE_KEYWORDS):
            return hwnd
    return 0


def find_game_window() -> int:
    """nshm.exe 的可见窗口 HWND；找不到返回 0。"""
    try:
        from .foreground_flow_runner import _find_window_by_filters

        found = _find_window_by_filters(process_names=[GAME_PROCESS], launched_after=0.0)
        return int(found[0]) if found else 0
    except Exception as exc:
        LOGGER.debug("[逆水寒] 查找游戏窗口失败: %s", exc)
        return 0


def window_size(hwnd: int) -> Tuple[int, int]:
    """窗口宽高；拿不到返回 (0, 0)。"""
    try:
        from .foreground_flow_runner import _window_rect

        rect = _window_rect(hwnd)
        if not rect:
            return (0, 0)
        return (int(rect[2]), int(rect[3]))
    except Exception:
        return (0, 0)


def _search_region(hwnd: int, top_frac: float) -> Optional[Tuple[int, int, int, int]]:
    """窗口局部比例 → OCR 用的屏幕区域 (left, top, width, height)。"""
    try:
        from .foreground_flow_runner import _window_rect

        rect = _window_rect(hwnd)
        if not rect:
            return None
        left, top, width, height = rect
        offset = max(0, min(height - 1, int(height * max(0.0, min(1.0, top_frac)))))
        return (left, top + offset, width, height - offset)
    except Exception:
        return None


def locate_text(
    logger: logging.Logger,
    hwnd: int,
    texts: Sequence[str],
    *,
    match_mode: Optional[str] = None,
    top_frac: float = ENTRY_REGION_TOP_FRAC,
) -> Optional[Tuple[int, int]]:
    """在窗口内 OCR 定位文字，返回窗口局部坐标；找不到返回 None。

    只给更新弹窗这类“单点按钮”用；页面阶段与入口点击走 `scan_window` +
    `detect_stage` / `find_entry`，一次扫描同时判页面和找点。
    """
    try:
        from .foreground_flow_runner import _ocr_locate_in_window

        return _ocr_locate_in_window(
            logger=logger,
            hwnd=hwnd,
            target_text=list(texts),
            min_confidence=OCR_MIN_CONFIDENCE,
            search_region=_search_region(hwnd, top_frac),
            match_mode=match_mode,
        )
    except Exception as exc:
        logger.debug("[逆水寒] OCR 定位 %s 异常: %s", list(texts), exc)
        return None


def click_at(logger: logging.Logger, hwnd: int, point: Tuple[int, int]) -> bool:
    """点击窗口局部坐标；返回是否真的发出了点击（前台闸拦下时为 False）。"""
    try:
        from .foreground_flow_runner import _click_window_local, _focus_window

        _focus_window(hwnd)
        return bool(_click_window_local(hwnd, int(point[0]), int(point[1]), clicks=1))
    except Exception as exc:
        logger.warning("[逆水寒] 点击 %s 失败: %s", point, exc)
        return False


def launch_launcher(logger: logging.Logger, launcher_path: str) -> bool:
    """提权拉起安装根 Launcher.exe。调用方保证当前进程已是管理员。"""
    if not launcher_path or not os.path.isfile(launcher_path):
        logger.error("[逆水寒] 启动器路径不存在: %s", launcher_path)
        return False
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", launcher_path, None, os.path.dirname(launcher_path), 1
        )
    except Exception as exc:
        logger.error("[逆水寒] ShellExecuteW(runas) 异常: %s", exc, exc_info=True)
        return False
    if ret <= 32:
        logger.error("[逆水寒] 提权启动失败（ShellExecuteW 返回 %s），通常是 UAC 被取消", ret)
        return False
    return True


# ---------------------------------------------------------------------------
# 单帧扫描：OCR 文本 + 窗口局部坐标
# ---------------------------------------------------------------------------


def _norm_text(text: Any) -> str:
    """OCR 文本归一化：统一走 ocr_text.normalize_ocr_text（2026-12-15 并入单点）。

    2026-11-08 OCR 铁律的延伸：子串类匹配前必须先归一化，否则「闯·荡江湖」
    这种带间隔点的稳定输出永远匹配不到「闯荡江湖」。
    """
    from .ocr_text import normalize_ocr_text

    return normalize_ocr_text(text)


def items_from_results(
    raw_items: Sequence[Dict[str, Any]], left: int, top: int
) -> List[Dict[str, Any]]:
    """OCR 原始结果 → [{text, norm, conf, point(窗口局部), screen_y}]（纯函数）。

    `scan_window` 与 `nshm_battle_pass.scan` 共用：两边的「条目」形状、置信度
    门槛、文本归一化必须是同一份，页面判定才不会因为口径漂移各说各话。
    `left/top` 是窗口左上角的屏幕坐标，center（屏幕绝对）减去它得到窗口局部坐标。
    """
    items: List[Dict[str, Any]] = []
    for raw in raw_items or []:
        text = str(raw.get("text") or "").strip()
        center = raw.get("center")
        if not text or not center or len(center) < 2:
            continue
        conf = float(raw.get("confidence", raw.get("conf", 0.0)) or 0.0)
        if conf < OCR_MIN_CONFIDENCE:
            continue
        items.append(
            {
                "text": text,
                "norm": _norm_text(text),
                "conf": conf,
                "point": (int(center[0] - left), int(center[1] - top)),
                "screen_y": int(center[1]),
            }
        )
    return items


def scan_window(logger: logging.Logger, hwnd: int) -> List[Dict[str, Any]]:
    """对窗口做一次 OCR，返回 [{text, norm, conf, point(局部), screen_y}]。

    OCR 结果为空/窗口不可用时返回 []（由上层按“页面未知”重试）——不抛异常，
    也不回退全屏（`ocr_window_content` 内部已经守住死窗口铁律）。
    """
    if not hwnd:
        return []
    try:
        from .foreground_flow_runner import _window_rect
        from .ocr_click_tester import ocr_window_content

        rect = _window_rect(hwnd)
        if not rect:
            return []
        raw_items = ocr_window_content(logger, hwnd=hwnd) or []
        return items_from_results(raw_items, rect[0], rect[1])
    except Exception as exc:
        logger.debug("[逆水寒] 窗口 OCR 扫描失败: %s", exc)
        return []


def _stage_texts(items: Sequence[Dict[str, Any]]) -> List[str]:
    return [str(item.get("norm") or _norm_text(item.get("text"))) for item in items or []]


def is_main_level_line(texts: Sequence[str]) -> bool:
    """文本里是否有主世界底部等级行（如 `99(28)级`）；全角括号归一后按正则整串匹配。

    认两种写法：整串「数字(数字)级」，以及被检测头拆框后只剩的「(数字)级」
    （`MAIN_LEVEL_TAIL_RE`，左括号可能丢）。战令页的「86级」、可选「等级87可得」、
    小镇「小镇已满级」都不满足。丢了「级」的 `99(28)` 仍不认——登录链
    `detect_stage` 没有系统菜单排除，靠它挡住菜单帧；游戏内流程的主世界判定另有
    `is_esc_menu` 排除，不依赖等级行的写法。
    """
    for text in texts or []:
        s = str(text or "").replace("（", "(").replace("）", ")").strip()
        if s and (MAIN_LEVEL_RE.match(s) or MAIN_LEVEL_TAIL_RE.match(s)):
            return True
    return False


def esc_menu_marker_count(texts: Sequence[str]) -> int:
    """系统菜单专属词命中个数（自断经脉 / 脱卡 / 扭蛋机 / 抽奶茶券）。"""
    joined = "\n".join(str(t or "") for t in texts or [])
    return sum(1 for anchor in ESC_MENU_ANCHORS if anchor in joined)


def is_esc_menu(texts: Sequence[str]) -> bool:
    """是否 ESC 系统菜单（压在主世界 HUD 上的功能宫格）。

    专属词 ≥ `ESC_MENU_MIN_ANCHORS`，或功能宫格标签整词命中 ≥ `ESC_MENU_GRID_MIN`。
    宫格标签按**整词**比（「任务」在战令页是页签标题、「副本」在青崖书是卡片名，
    子串比会把别的页面算进来）；全部参考帧里非菜单页面的宫格标签最多 2 个，
    与阈值 6 之间有余量。
    """
    if esc_menu_marker_count(texts) >= ESC_MENU_MIN_ANCHORS:
        return True
    labels = set(ESC_MENU_GRID_LABELS)
    return sum(1 for t in texts or [] if str(t or "") in labels) >= ESC_MENU_GRID_MIN


def _parse_percent_value(raw: str) -> Optional[float]:
    try:
        value = float(str(raw).replace(",", "."))
    except ValueError:
        return None
    if 0.0 <= value <= 100.0:
        return value
    return None


def parse_loading_progress(items: Sequence[Dict[str, Any]]) -> Optional[Tuple[str, float]]:
    """提取加载/维护阶段进度 `(阶段标签, 百分比)`；没有返回 None。

    优先匹配 `LOADING_ANCHORS` 行（允许长前缀、尾随提示和逗号小数点），避免同帧里
    `Neac Protect Starting 31%` 抢走 `正在初始化游戏60.30%` 的百分比引发来回震荡。
    非锚点行退回严格的 `LOADING_PROGRESS_RE`，挡住公告正文里的百分比长句。
    """
    texts = _stage_texts(items)
    for text in texts:
        for anchor in LOADING_ANCHORS:
            if anchor in text:
                match = LOADING_ANCHOR_PERCENT_RE.search(text)
                if match:
                    val = _parse_percent_value(match.group(1))
                    if val is not None:
                        return (anchor, val)
    for text in texts:
        match = LOADING_PROGRESS_RE.match(text)
        if match:
            val = _parse_percent_value(match.group(1))
            if val is not None:
                return ("progress", val)
    return None


def parse_loading_percent(items: Sequence[Dict[str, Any]]) -> Optional[float]:
    """取加载进度百分比（`加载游戏中80.00%` → 80.0）；没有进度行返回 None。

    只认「已知加载/维护锚点行」或「短前缀 + 数字%」的独立进度文本：公告/协议
    正文里的百分比写在长句里，不会误采信——否则公告面板会被当成"还在加载"，
    45s 止损永远不生效。
    """
    progress = parse_loading_progress(items)
    return progress[1] if progress is not None else None


def loading_progress_alive(now: float, changed_at: float) -> bool:
    """进度条在最近 LOADING_PROGRESS_HOLD_SEC 内动过 → 加载仍在推进（纯函数）。"""
    return bool(changed_at) and (now - changed_at) < LOADING_PROGRESS_HOLD_SEC


# ---------------------------------------------------------------------------
# UniSDK 登录/选服进度（2026-12-28 新增）
#
# 12-28 14:17 实机：本体窗口停在开始页（「● 选择服务器  更换」+「闯荡江湖」），
# 连点 3 次「闯荡江湖」毫无反应，21 秒后被判失败并杀掉 nshm.exe。逐行比对
# UniSDK 日志（game/nshm_Data/Plugins/x86_64/NtUniSdk.log）后确认：
#
#   成功轮 13:04  ntLogin 13:04:33 → mpay login success 13:04:36 → SDK LOGIN
#                SUCCESS 13:04:38 → roleEnter(hostid=1113) 13:04:39 → 选角页
#   失败轮 14:17  ntLogin 14:17:25 → mpay login success 14:17:36 → CheckEnter
#                14:17:48 → **又一轮 ntLogin**（客户端在等登录/选服走完），而
#                我们 14:17:49 判失败、14:17:52 杀进程，roleEnter 永远没来
#
# 结论：这一屏的「闯荡江湖」点了没用，**必须等 UniSDK 登录/选服走完**（roleEnter
# 出现）游戏才会自己往下走。SDK 日志是这一段的权威判据，比 OCR 稳。
# ---------------------------------------------------------------------------

# 日志相对路径（相对 nshm.exe 所在目录，即 <安装根>\game\）。
SDK_LOG_REL_PARTS = ("nshm_Data", "Plugins", "x86_64", "NtUniSdk.log")
# 只读尾部：日志是全量累积的（实机近 100MB），不能整文件读。实机约 6KB/s，
# 1MB ≈ 3 分钟，足够覆盖「客户端起来 → UniSDK 登录请求」这段。
SDK_LOG_TAIL_BYTES = 1048576
# 状态缓存 TTL：每帧读盘没必要，2s 一次足够（UniSDK 一轮登录 ~11s）。
SDK_STATE_TTL_SEC = 2.0
# UniSDK 登录/选服最长等待（实机一轮 ~11s，CheckEnter 后可能重来一轮）。
SDK_LOGIN_WAIT_SEC = 150.0
# 等待期间的心跳日志间隔。
SDK_LOGIN_LOG_EVERY_SEC = 30.0
# 「闯荡江湖」点不动后的静默等待：点完最后一次不能立刻判失败（那会把正在
# 登录的客户端直接杀掉），给 SDK 走完登录/选服的时间。
SHELL_STUCK_WAIT_SEC = 60.0
SHELL_STUCK_LOG_EVERY_SEC = 15.0
# 登录页同款静默等待（登录刚完成时页面还没切过去）。
LOGIN_STUCK_WAIT_SEC = 60.0

_SDK_TS_RE = re.compile(r"\[(\d{4})/(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2})\]")


def sdk_log_context() -> Dict[str, Any]:
    """定位本次客户端实例的 UniSDK 日志。

    返回 {'path': 日志路径, 'since': 本次客户端启动时间戳}；找不到返回 {}。
    客户端可能装在任意盘符，所以从**运行中的 nshm.exe 进程**反推安装根，
    不依赖 app_config 里那条路径。
    """
    try:
        import psutil
    except Exception as exc:
        LOGGER.debug("[逆水寒] psutil 不可用，跳过 UniSDK 日志探测: %s", exc)
        return {}
    try:
        for proc in psutil.process_iter(["name", "exe", "create_time"]):
            info = proc.info
            if str(info.get("name") or "").lower() != GAME_PROCESS:
                continue
            exe = info.get("exe")
            if not exe:
                continue
            path = os.path.join(os.path.dirname(str(exe)), *SDK_LOG_REL_PARTS)
            if not os.path.isfile(path):
                return {}
            since = float(info.get("create_time") or 0.0) - 5.0
            return {"path": path, "since": since}
    except Exception as exc:
        LOGGER.debug("[逆水寒] 定位 UniSDK 日志失败: %s", exc)
    return {}


def parse_sdk_login_state(text: str, since: float) -> Dict[str, Any]:
    """从 UniSDK 日志文本解析本轮登录进度（纯函数，便于回归）。

    只认 since 之后的事件：日志是全量累积的，上一轮的「mpay login success」
    不能当本轮的进度，否则会把「还在等登录」误判成「登录已完成」。
    """
    state: Dict[str, Any] = {}
    for line in text.splitlines():
        match = _SDK_TS_RE.match(line)
        if not match:
            continue
        try:
            stamp = datetime(*[int(part) for part in match.groups()]).timestamp()
        except ValueError:
            continue
        if since and stamp < since:
            continue
        if "mpay login success" in line:
            state["mpay_success"] = stamp
        elif "SDK LOGIN SUCCESS" in line:
            state["sdk_success"] = stamp
        elif "roleEnter sn" in line:
            state["role_enter"] = stamp
            host = re.search(r"hostid\s*=\s*(\d+)", line)
            role = re.search(r"roleid\s*=\s*(\d+)", line)
            if host:
                state["hostid"] = host.group(1)
            if role:
                state["roleid"] = role.group(1)
        elif "Base ntLongin" in line or "ntLogin 1 0" in line:
            state["login_request"] = stamp
    return state


def read_sdk_login_state(path: str, since: float) -> Dict[str, Any]:
    """读 UniSDK 日志尾部并解析；文件缺失/读失败返回 {}（调用方退回旧行为）。"""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - SDK_LOG_TAIL_BYTES))
            data = handle.read()
    except OSError as exc:
        LOGGER.debug("[逆水寒] 读 UniSDK 日志失败: %s", exc)
        return {}
    return parse_sdk_login_state(data.decode("utf-8", errors="ignore"), since)


def current_sdk_login_state(cache: Dict[str, Any], now: float) -> Dict[str, Any]:
    """本次客户端实例的 UniSDK 登录进度（带 TTL 缓存）。

    cache 由调用方持有（不落模块级全局状态，套件之间不会互相污染）。
    拿不到日志时返回 {}，调用方据此退回旧行为，不做「登录中就停手」的判定。
    """
    ctx = cache.get("ctx")
    if ctx is None:
        ctx = sdk_log_context()
        cache["ctx"] = ctx
    path = str(ctx.get("path") or "")
    if not path:
        return {}
    if now - float(cache.get("at") or 0.0) < SDK_STATE_TTL_SEC:
        return dict(cache.get("state") or {})
    state = read_sdk_login_state(path, float(ctx.get("since") or 0.0))
    cache["at"] = now
    cache["state"] = state
    return dict(state)


def sdk_login_pending(state: Dict[str, Any]) -> bool:
    """UniSDK 登录/选服是否还没走完。

    判据：本次客户端实例发起过登录（ntLogin），但还没有 roleEnter（进服）。
    实机 12-28 14:17 轮就是卡在这里：mpay login success 之后还要 CheckEnter
    → 再来一轮 ntLogin → roleEnter，中间任何时候页面都不动。
    """
    if not state:
        return False
    if not state.get("login_request"):
        return False
    return not state.get("role_enter")


def sdk_state_summary(state: Dict[str, Any]) -> str:
    """把登录进度压成一行摘要（失败取证要能一眼看出卡在哪一步）。"""
    if not state:
        return "无 UniSDK 日志"
    labels = (
        ("login_request", "登录请求"),
        ("mpay_success", "通行证登录成功"),
        ("sdk_success", "SDK 登录成功"),
        ("role_enter", "进入角色"),
    )
    parts = []
    for key, label in labels:
        stamp = state.get(key)
        if stamp:
            parts.append("%s@%s" % (label, time.strftime("%H:%M:%S", time.localtime(stamp))))
    if state.get("hostid"):
        parts.append("hostid=%s" % state["hostid"])
    return " / ".join(parts) or "无 UniSDK 记录"


def detect_stage(items: Sequence[Dict[str, Any]]) -> str:
    """按 OCR 文本判当前页面阶段（纯函数，便于回归）。

    判定顺序按“证据强度”从高到低：顶号确认框（模态）> 主世界 HUD > 加载页 >
    选角页 > 登录页 > 启动器主界面。登录页的「闯荡江湖」与壳主界面同名，所以
    壳必须同时命中「当前版本」/「新世界」，避免把登录页误判成壳。
    """
    texts = _stage_texts(items)
    joined = "\n".join(texts)
    if not joined:
        return STAGE_UNKNOWN
    # 顶号确认框是模态，优先级最高：弹窗盖住登录页/开始页时背景锚点可能还在，
    # 先认它才能把「确认」点掉；只认专属词「顶号」或「已经登录 + 确认」。
    if any(anchor in joined for anchor in ACCOUNT_CONFLICT_ANCHORS) or (
        ACCOUNT_CONFLICT_MESSAGE in joined
        and any(text in joined for text in CONFIRM_TEXTS)
    ):
        return STAGE_ACCOUNT_CONFLICT
    hits = sum(1 for anchor in MAIN_HUD_ANCHORS if anchor in joined)
    if hits >= 2 or is_main_level_line(texts):
        return STAGE_MAIN
    if any(anchor in joined for anchor in LOADING_ANCHORS) and (
        "资源版本" in joined or "%" in joined
    ):
        return STAGE_LOADING
    if "登录展示" in joined and ("资讯" in joined or "进入游戏" in joined):
        return STAGE_CHARACTER_SELECT
    # 登录成功后的开始页（选服条「更换」+ 主按钮「闯荡江湖」）：这组 UI 只在
    # 这一屏同帧出现——登录页的「闯荡江湖」是装饰位、没有服务器条；壳主窗与
    # 选角页都没有「更换」。必须排在登录页兜底之前：开始页偶发混出「进入游戏」
    # 字样（公告弹窗正文/按钮高光误读），撞上「进入游戏+退出」兜底会把这一屏
    # 误判成登录页，对着能点的「闯荡江湖」空等 60s（13:52/13:56 两轮路径）。
    # 也不能依赖既有「闯荡江湖+新世界」判壳：右侧栏「修复+新世界」竖排常被
    # 连读成「手遮新世界/手遮新貰界」，「新世界」锚点时有时无（13:04/13:58
    # 两轮 480s 白等的根因之一），「更换」conf 长期 1.00，才是稳锚点。
    if "闯荡江湖" in joined and "更换" in joined:
        return STAGE_SHELL
    if "使用其他账号登录" in joined and "退出" in joined:
        return STAGE_LOGIN
    # 兜底：登录页右侧栏偶发漏识「退出」，但「使用其他账号登录」+「进入游戏」
    # 只会在登录页同时出现（壳主界面没有前者，选角页没有后者之外的退出栏）。
    if "使用其他账号登录" in joined and "进入游戏" in joined:
        return STAGE_LOGIN
    if "进入游戏" in joined and "退出" in joined:
        return STAGE_LOGIN
    # 2026-12-13：不要在这里按「账号/找回/更换/退出」判「未登录」——UniSDK 日志证明
    # 本体当时已经 LOGIN SUCCESS + roleEnter，这一屏是登录后的开始页（带「闯荡江湖」）。
    # 把它判成登录页只会让流程对着能点的按钮空等。
    if "闯荡江湖" in joined and any(anchor in joined for anchor in SHELL_ANCHORS):
        return STAGE_SHELL
    # 整屏公告阅读面板（2026-12-13 19:39 实机帧）：开始页/选角页被公告列表 + 正文 +
    # 底部「进入游戏」完全盖住，既有锚点全不在场，旧判据返回 UNKNOWN 后只等不点，
    # 白等满 480s。只认「公告」字样并不宽：登录页/开始页/选角页都有更具体的判据
    # 排在上面，走到这里还带「公告」的只剩这一屏（含按钮漏识的帧——那种也要按
    # 45s 止损而不是空烧满预算）；点不点得动由 find_entry 的精确条目判定。
    if ANNOUNCEMENT_ANCHOR in joined:
        return STAGE_ANNOUNCEMENT
    return STAGE_UNKNOWN


def _text_matches(norm: str, target: str) -> bool:
    if not norm or not target:
        return False
    if norm == target:
        return True
    # 4 字中文标签允许 1 个字被 OCR 认错（12-08 实锤「进入游戏」读成「进人游戏」）。
    if len(norm) == len(target) == 4:
        return sum(1 for a, b in zip(norm, target, strict=False) if a == b) >= 3
    return False


def find_entry(
    items: Sequence[Dict[str, Any]],
    texts: Sequence[str],
    *,
    min_y: int = 0,
) -> Optional[Tuple[int, int]]:
    """在扫描结果里找入口按钮的窗口局部坐标；找不到返回 None。

    min_y 用来裁掉窗口上部：公告/协议正文里也会出现「进入游戏」字样，只认
    下半区的真按钮。同一帧多个候选取置信度最高的。
    """
    targets = [_norm_text(text) for text in texts or [] if str(text or "").strip()]
    if not targets:
        return None
    best: Optional[Dict[str, Any]] = None
    for item in items or []:
        point = item.get("point")
        if not point or len(point) < 2 or int(point[1]) < int(min_y):
            continue
        norm = str(item.get("norm") or _norm_text(item.get("text")))
        if not any(_text_matches(norm, target) for target in targets):
            continue
        if best is None or float(item.get("conf", 0.0)) > float(best.get("conf", 0.0)):
            best = item
    return (int(best["point"][0]), int(best["point"][1])) if best else None


def find_confirm_button(
    items: Sequence[Dict[str, Any]],
    width: int,
    height: int,
) -> Optional[Tuple[int, int]]:
    """在顶号确认框里找右侧「确认」；找不到返回 None（纯函数，便于回归）。

    确认与取消在同一个横条上（y≈0.50h），只有 x 不同：取消≈0.09w、确认≈0.90w。
    这里用 `CONFIRM_REGION_LEFT_FRAC` 把搜索限死在右半边，**任何情况下都不会
    点到左侧「取消」**；y 只在弹窗横条范围内，避开顶部标题/底部无关文字。
    """
    left = int(width * CONFIRM_REGION_LEFT_FRAC)
    top = int(height * CONFIRM_REGION_TOP_FRAC)
    bottom = int(height * CONFIRM_REGION_BOTTOM_FRAC)
    best: Optional[Dict[str, Any]] = None
    for item in items or []:
        point = item.get("point")
        if not point or len(point) < 2:
            continue
        x, y = int(point[0]), int(point[1])
        if x < left or not (top <= y <= bottom):
            continue
        norm = str(item.get("norm") or _norm_text(item.get("text")))
        if not any(_text_matches(norm, text) for text in CONFIRM_TEXTS):
            continue
        if best is None or float(item.get("conf", 0.0)) > float(best.get("conf", 0.0)):
            best = item
    return (int(best["point"][0]), int(best["point"][1])) if best else None


def _ocr_excerpt(items: Sequence[Dict[str, Any]], limit: int = 8) -> str:
    texts = [str(item.get("text") or "").strip() for item in items or []]
    texts = [text for text in texts if text]
    if not texts:
        return "无文字"
    if len(texts) > limit:
        texts = texts[:limit] + ["…"]
    return " / ".join(texts)


def _ocr_full(items: Sequence[Dict[str, Any]], limit: int = 40) -> str:
    """整帧 OCR 文本（置信度降序、去重）——失败时写日志，截图不再是唯一证据。

    2026-12-13 逆水寒两轮失败只留下 8 条摘要，页面到底长什么样只能靠猜；以后
    失败帧把整屏文字打全，配合 flow_failures 的 ocr_texts 就能复盘。
    """
    texts: List[str] = []
    ordered = sorted(items or [], key=lambda it: float(it.get("conf") or 0.0), reverse=True)
    for item in ordered:
        text = str(item.get("text") or "").strip()
        if text and text not in texts:
            texts.append(text)
        if len(texts) >= limit:
            break
    return " / ".join(texts) if texts else "无文字"


# ---------------------------------------------------------------------------
# 分阶段操作
# ---------------------------------------------------------------------------


def dismiss_update_dialog(
    logger: logging.Logger,
    hwnd: int,
    stop_check: Optional[Callable[[], bool]],
    deadline: float,
    poll_sec: float,
) -> Tuple[bool, str]:
    """点「取消」关掉启动器更新弹窗，等弹窗消失。"""
    clicks = 0
    while time.time() < deadline:
        if _stop(stop_check):
            return False, "用户已请求停止"
        if not find_update_window():
            return True, "启动器更新弹窗已关闭" if clicks else "启动器更新弹窗已消失"
        point = locate_text(
            logger, hwnd, UPDATE_CANCEL_TEXTS, match_mode="exact", top_frac=0.0
        )
        if point:
            click_at(logger, hwnd, point)
            clicks += 1
            logger.info("[逆水寒] 已点击启动器更新弹窗「取消」 @ %s（第 %d 次）", point, clicks)
            if clicks >= 3:
                break
        _sleep(poll_sec, stop_check)
    if not find_update_window():
        return True, "已取消启动器更新，按当前版本继续"
    return False, "启动器更新弹窗未关闭（OCR 未找到「取消」），无法继续"


def _click_shell_entry(
    logger: logging.Logger,
    stop_check: Optional[Callable[[], bool]],
    deadline: float,
    *,
    game_wait_sec: float,
    poll_sec: float,
) -> Tuple[bool, str]:
    """在壳主窗点「闯荡江湖」（旧版「进入游戏」），直到 nshm.exe 窗口出现。"""
    phase_deadline = min(deadline, time.time() + max(1.0, game_wait_sec))
    last_click = 0.0
    last_stage = STAGE_UNKNOWN
    last_items: List[Dict[str, Any]] = []
    continue_clicks = 0
    while time.time() < phase_deadline:
        if _stop(stop_check):
            return False, "用户已请求停止"
        if find_game_window():
            return True, "游戏窗口已出现"

        update_hwnd = find_update_window()
        if update_hwnd:
            ok, msg = dismiss_update_dialog(
                logger, update_hwnd, stop_check, phase_deadline, poll_sec
            )
            if not ok:
                return False, msg
            continue

        shell_hwnd = find_shell_window()
        if not shell_hwnd:
            _sleep(poll_sec, stop_check)
            continue

        items = scan_window(logger, shell_hwnd)
        last_items = items
        stage = detect_stage(items)
        last_stage = stage

        now = time.time()
        _, height = window_size(shell_hwnd)
        # 低内存确认框是模态：先于入口找「继续启动」并点掉（弹窗盖住主界面时
        # OCR 读不到「闯荡江湖」，干等只会耗到超时）。
        cont = find_entry(
            items, LOW_MEMORY_CONTINUE_TEXTS, min_y=int(height * ENTRY_REGION_TOP_FRAC)
        )
        if cont:
            if continue_clicks >= ENTRY_CLICK_LIMIT:
                logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                return False, (
                    f"启动器内存不足确认框「继续启动」已点击 {continue_clicks} 次仍未消失"
                    f"（OCR: {_ocr_full(items, 12)}）"
                )
            if now - last_click >= CLICK_RETRY_SEC:
                clicked = click_at(logger, shell_hwnd, cont)
                last_click = now
                if clicked:
                    continue_clicks += 1
                    logger.info(
                        "[逆水寒] 检测到启动器内存不足确认框，已点击「继续启动」 @ %s（第 %d 次）",
                        cont,
                        continue_clicks,
                    )
                else:
                    logger.warning(
                        "[逆水寒] 启动器「继续启动」点击被前台闸拦下（检查是否管理员运行）"
                    )
            _sleep(poll_sec, stop_check)
            continue

        if now - last_click >= CLICK_RETRY_SEC:
            point = find_entry(
                items,
                SHELL_ENTRY_TEXTS,
                min_y=int(height * ENTRY_REGION_TOP_FRAC),
            )
            if point:
                clicked = click_at(logger, shell_hwnd, point)
                last_click = now
                if clicked:
                    logger.info(
                        "[逆水寒] 已点击启动器「闯荡江湖/进入游戏」 @ %s（页面=%s），等本体窗口",
                        point,
                        STAGE_LABELS.get(stage, stage),
                    )
                else:
                    logger.warning(
                        "[逆水寒] 启动器入口点击被前台闸拦下（检查是否管理员运行）"
                    )
            elif stage != STAGE_SHELL:
                logger.debug(
                    "[逆水寒] 壳主窗未判为启动器页面（页面=%s，OCR: %s）",
                    STAGE_LABELS.get(stage, stage),
                    _ocr_excerpt(items),
                )
        _sleep(poll_sec, stop_check)
    return False, (
        f"点击启动器入口后 {int(game_wait_sec)}s 内未出现游戏窗口"
        f"（最后页面：{STAGE_LABELS.get(last_stage, last_stage)}；"
        f"OCR: {_ocr_excerpt(last_items)}）"
    )


def _drive_to_main(  # noqa: C901
    logger: logging.Logger,
    stop_check: Optional[Callable[[], bool]],
    deadline: float,
    *,
    login_wait_sec: float,
    poll_sec: float,
) -> Tuple[bool, str]:
    """按页面阶段推进：登录页 → 公告面板 → 加载页 → 选角页 → 主世界。

    登录页/公告面板/选角页各最多点 ENTRY_CLICK_LIMIT 次「进入游戏」；主世界要连续
    MAIN_CONFIRM_FRAMES 帧命中 HUD 锚点才算成功。超时/点不动都按当前页面
    诚实收口，并带上最后一帧 OCR 摘要，方便对着日志复核。
    """
    game_hwnd = find_game_window()
    window_deadline = min(deadline, time.time() + max(1.0, login_wait_sec))
    while not game_hwnd and time.time() < window_deadline:
        if _stop(stop_check):
            return False, "用户已请求停止"
        _sleep(poll_sec, stop_check)
        game_hwnd = find_game_window()
    if not game_hwnd:
        return False, "游戏进程已启动但未检测到游戏窗口"

    login_clicks = 0
    announcement_clicks = 0
    character_clicks = 0
    shell_clicks = 0
    conflict_clicks = 0
    main_frames = 0
    last_click = 0.0
    login_seen_at: Optional[float] = None
    announcement_since: Optional[float] = None
    conflict_since: Optional[float] = None
    last_stage = STAGE_UNKNOWN
    last_items: List[Dict[str, Any]] = []
    logged_stage = ""
    shell_since: Optional[float] = None
    # 12-28：开始页「点不动」与「UniSDK 登录进行中」两套计时（阶段一变就清零）
    shell_stuck_since: Optional[float] = None
    shell_sdk_since: Optional[float] = None
    shell_stuck_logged_at = 0.0
    shell_sdk_logged_at = 0.0
    login_sdk_since: Optional[float] = None
    login_stuck_since: Optional[float] = None
    # UniSDK 登录进度的 TTL 缓存（放局部，不落模块级全局，套件间不互相污染）
    sdk_cache: Dict[str, Any] = {}
    # 最近一次读到的 UniSDK 登录进度：收口消息要带上它（12-28 失败取证要求）
    sdk_state: Dict[str, Any] = {}
    # 加载进度：最新读到的百分比 + 最后变化时刻 + 各阶段已见最大进度（防 OCR 抖动）。
    loading_pct: Optional[float] = None
    loading_pct_at = 0.0
    loading_stage_max: Dict[str, float] = {}
    hard_deadline = deadline + max(0.0, float(MAX_LOADING_EXTEND_SEC))
    extended_logged_at = 0.0

    while time.time() < deadline:
        if _stop(stop_check):
            return False, "用户已请求停止"
        if not find_game_window():
            return False, (
                "游戏窗口在登录/加载过程中关闭"
                f"（最后页面：{STAGE_LABELS.get(last_stage, last_stage)}；"
                f"OCR: {_ocr_excerpt(last_items)}）"
            )

        items = scan_window(logger, game_hwnd)
        last_items = items
        stage = detect_stage(items)
        last_stage = stage
        if stage != logged_stage:
            if stage != STAGE_UNKNOWN:
                logger.info(
                    "[逆水寒] 页面：%s（OCR: %s）",
                    STAGE_LABELS.get(stage, stage),
                    _ocr_excerpt(items, 5),
                )
            logged_stage = stage
            # 阶段变了 = 有进展：把「点不动」「等 UniSDK 登录」的计时清零，
            # 否则从别的页面兜回来会拿着旧起点秒判失败（12-13 公告面板同款坑）。
            shell_stuck_since = None
            shell_sdk_since = None
            login_sdk_since = None
            login_stuck_since = None
        width, height = window_size(game_hwnd)
        now = time.time()

        # 进度采样与阶段判定解耦：即使这一帧被别的判据认走（12-18 就是被判成公告
        # 面板），只要进度条在涨，就说明游戏仍在加载，不该按「找不到按钮」止损。
        progress = parse_loading_progress(items)
        pct_advanced = False
        if progress is not None:
            prog_label, pct = progress
            if pct != loading_pct:
                loading_pct = pct
                loading_pct_at = now
            prev_max = loading_stage_max.get(prog_label)
            if prev_max is None or pct > prev_max:
                loading_stage_max[prog_label] = pct
                pct_advanced = True
        # 仅在确实处于加载/维护页且看到真实前进（新阶段或百分比严格创新高）时顺延
        # deadline：12-25 版本更新后的清理/着色器渲染超 480s 但仍在推进，不能半路强杀；
        # 进度停住不再顺延，到点或达 hard_deadline 照常诚实超时收口。
        if stage == STAGE_LOADING and pct_advanced and now + LOADING_EXTEND_GRACE_SEC > deadline:
            new_deadline = min(hard_deadline, now + LOADING_EXTEND_GRACE_SEC)
            if new_deadline > deadline:
                deadline = new_deadline
                if now - extended_logged_at >= 30.0:
                    extended_logged_at = now
                    logger.info(
                        "[逆水寒] 加载/更新仍在推进（%s %.2f%%），顺延超时至最多 +%.0fs",
                        progress[0],
                        progress[1],
                        max(0.0, hard_deadline - now),
                    )

        if stage == STAGE_ACCOUNT_CONFLICT:
            # 「该账号已经登录，是否顶号？」：点右侧「确认」顶掉旧会话。这是登录
            # 链路唯一的出口——不点就永远停在模态上（16:56 / 20:51 两帧都如此）。
            if conflict_since is None:
                conflict_since = now
                logger.info(
                    "[逆水寒] 检测到顶号确认框（该账号已经登录），点「确认」顶掉旧会话"
                )
            point = find_confirm_button(items, width, height)
            if point:
                if conflict_clicks >= ENTRY_CLICK_LIMIT:
                    logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                    return False, (
                        f"顶号确认框「确认」已点击 {conflict_clicks} 次仍未关闭"
                        f"（OCR: {_ocr_full(items, 12)}）"
                    )
                if now - last_click >= CLICK_RETRY_SEC:
                    if not click_at(logger, game_hwnd, point):
                        return False, "顶号确认框「确认」点击被前台闸拦下（检查管理员/前台）"
                    conflict_clicks += 1
                    last_click = now
                    logger.info(
                        "[逆水寒] 已点击顶号确认框「确认」 @ %s（第 %d 次）",
                        point,
                        conflict_clicks,
                    )
            elif now - conflict_since >= SHELL_NO_ENTRY_WAIT_SEC:
                logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                return False, (
                    f"顶号确认框连续 {int(SHELL_NO_ENTRY_WAIT_SEC)}s 找不到「确认」按钮"
                    f"（疑似界面改版/按钮被遮挡；OCR: {_ocr_full(items, 12)}）"
                )
            _sleep(poll_sec, stop_check)
            continue

        # 已离开顶号框：下次再弹重新计 45s 止损窗口（点击次数上限仍全局累计）。
        conflict_since = None
        # 同理：离开公告面板就作废旧止损起点，回头再判到公告面板要重新计 45s。
        # 2026-12-18 #901：加载帧被判回公告面板时 announcement_since 还停在 52 秒前，
        # 于是第一帧就满足「连续 45s 找不到进入游戏」，零等待强杀了 80% 的加载。
        if stage != STAGE_ANNOUNCEMENT:
            announcement_since = None

        if stage == STAGE_MAIN:
            main_frames += 1
            if main_frames >= MAIN_CONFIRM_FRAMES:
                return True, "已进入主世界（HUD 锚点连续命中）"
            _sleep(poll_sec, stop_check)
            continue
        main_frames = 0

        if stage == STAGE_LOADING:
            # 加载页只等不点；此时「进入游戏中」含「进入游戏」子串，乱点等于空转。
            _sleep(poll_sec, stop_check)
            continue

        now = time.time()
        if stage != STAGE_SHELL:
            shell_since = None
        if stage == STAGE_SHELL:
            # 登录后的开始页（账号 / 公告 / 协议 / 修复 / 设备 / 新世界 + 闯荡江湖）。
            # 12-13 四轮失败就是卡在这一屏：判成壳只等不点（旧逻辑），或被公告
            # 正文混出的「进入游戏」误判成登录页（13:52/13:56 路径）。这一屏的
            # 「闯荡江湖」正是要点的入口（登录页上的同名文案是装饰位，多点几下
            # 也不会误进别的页面）。入口必须「闯荡江湖」优先：公告弹窗正文/按钮
            # 会混出「进入游戏」，优先点它等于点公告（13:52 轮点 (959,608) 无
            # 反应的教训）；SHELL_ENTRY_TEXTS 恰好按「闯荡江湖 → 进入游戏（旧版
            # 壳文案）」排列，与 find_entry 的 conf 择优叠加后主入口稳赢。
            point = find_entry(
                items, SHELL_ENTRY_TEXTS, min_y=int(height * ENTRY_REGION_TOP_FRAC)
            )
            # 12-28「选服分支」：开始页上出现「● 选择服务器  更换」这一行 =
            # 客户端还没完成 UniSDK 登录/选服（实机 14:17 帧正对着 UniSDK 登录框
            # 360x400@780,340；mpay login success 之后还要 CheckEnter→roleEnter
            # 才算进服）。这段时间点「闯荡江湖」全是空点——旧逻辑 21 秒内点满
            # 3 次就判失败，还把正在登录的客户端杀了（14:17:49 判失败 →
            # 14:17:52 杀 nshm.exe，roleEnter 永远没来）。UniSDK 日志是这段的
            # 权威判据：登录没走完就等，别去点乱正在跑的登录流程。
            server_row = find_entry(
                items, SERVER_SELECT_TEXTS, min_y=int(height * ENTRY_REGION_TOP_FRAC)
            )
            sdk_state = current_sdk_login_state(sdk_cache, now)
            if sdk_login_pending(sdk_state):
                if shell_sdk_since is None:
                    shell_sdk_since = now
                    logger.info(
                        "[逆水寒] UniSDK 登录/选服进行中（%s），暂不点开始页入口（%s）",
                        sdk_state_summary(sdk_state),
                        "开始页显示「选择服务器」" if server_row else "未读到「选择服务器」",
                    )
                elif now - shell_sdk_logged_at >= SDK_LOGIN_LOG_EVERY_SEC:
                    shell_sdk_logged_at = now
                    logger.info(
                        "[逆水寒] 仍在等 UniSDK 登录/选服（%s，已等 %ds）",
                        sdk_state_summary(sdk_state),
                        int(now - shell_sdk_since),
                    )
                if now - shell_sdk_since >= SDK_LOGIN_WAIT_SEC:
                    logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                    return False, (
                        f"UniSDK 登录/选服 {int(SDK_LOGIN_WAIT_SEC)}s 未完成"
                        f"（{sdk_state_summary(sdk_state)}；OCR: {_ocr_full(items, 12)}）"
                    )
                _sleep(poll_sec, stop_check)
                continue
            shell_sdk_since = None
            if point:
                shell_since = None
                if shell_clicks >= ENTRY_CLICK_LIMIT:
                    # 点不动不能立刻判失败：最后一次点击之后 UniSDK 还要十几秒才
                    # roleEnter，旧逻辑在这里直接返回失败，外层随即杀掉客户端，
                    # 等于把「正在登录」判成「进不去」。先静默等一段，页面确实
                    # 不动（且 SDK 已报 roleEnter）才诚实收口。
                    if shell_stuck_since is None:
                        shell_stuck_since = now
                    if now - shell_stuck_since < SHELL_STUCK_WAIT_SEC:
                        if now - shell_stuck_logged_at >= SHELL_STUCK_LOG_EVERY_SEC:
                            shell_stuck_logged_at = now
                            logger.warning(
                                "[逆水寒] 开始页入口已点 %d 次仍无反应，再等 %.0fs（UniSDK: %s）",
                                shell_clicks,
                                SHELL_STUCK_WAIT_SEC,
                                sdk_state_summary(sdk_state),
                            )
                        _sleep(poll_sec, stop_check)
                        continue
                    logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                    return False, (
                        f"开始页「闯荡江湖/进入游戏」已点击 {shell_clicks} 次仍停在开始页"
                        f"（UniSDK: {sdk_state_summary(sdk_state)}；OCR: {_ocr_full(items, 12)}）"
                    )
                if now - last_click >= CLICK_RETRY_SEC:
                    if not click_at(logger, game_hwnd, point):
                        return False, "开始页入口点击被前台闸拦下（检查管理员/前台）"
                    shell_clicks += 1
                    last_click = now
                    logger.info(
                        "[逆水寒] 已点击开始页入口 @ %s（第 %d 次；OCR: %s）",
                        point,
                        shell_clicks,
                        _ocr_excerpt(items, 6),
                    )
                _sleep(poll_sec, stop_check)
                continue
            # 没有可点入口：过渡帧/被遮挡/界面改版都可能，给止损窗口并留全量 OCR。
            if shell_since is None:
                shell_since = now
                logger.warning(
                    "[逆水寒] 本体页面既不是登录/加载、也没有可点入口（%ds 内不推进就收口；"
                    "OCR: %s）",
                    int(SHELL_NO_ENTRY_WAIT_SEC),
                    _ocr_full(items, 12),
                )
            elif now - shell_since >= SHELL_NO_ENTRY_WAIT_SEC:
                logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                return False, (
                    f"本体页面连续 {int(SHELL_NO_ENTRY_WAIT_SEC)}s 找不到可点的"
                    "「进入游戏/闯荡江湖」（疑似窗口被遮挡或界面改版；"
                    f"OCR: {_ocr_full(items, 12)}）"
                )
            _sleep(poll_sec, stop_check)
            continue

        if stage == STAGE_CHARACTER_SELECT:
            if character_clicks >= ENTRY_CLICK_LIMIT:
                return False, (
                    f"选角页「进入游戏」已点击 {character_clicks} 次仍停留在选角页"
                    f"（OCR: {_ocr_excerpt(last_items)}）"
                )
            if now - last_click >= CLICK_RETRY_SEC:
                point = find_entry(
                    items,
                    ENTRY_TEXTS,
                    min_y=int(height * CHARACTER_ENTRY_TOP_FRAC),
                )
                if point:
                    if not click_at(logger, game_hwnd, point):
                        return False, "选角页「进入游戏」点击被前台闸拦下（检查管理员/前台）"
                    character_clicks += 1
                    last_click = now
                    logger.info(
                        "[逆水寒] 已点击选角页「进入游戏」 @ %s（第 %d 次）",
                        point,
                        character_clicks,
                    )
                else:
                    logger.debug(
                        "[逆水寒] 选角页暂未定位到右下角「进入游戏」：%s",
                        _ocr_excerpt(last_items),
                    )
            _sleep(poll_sec, stop_check)
            continue

        if stage == STAGE_LOGIN:
            if login_seen_at is None:
                login_seen_at = now
                logger.info("[逆水寒] 已到登录页，准备点「进入游戏」")
            # 12-28：UniSDK 登录框弹出时（实机 360x400 @ 780,340），本体登录框
            # 的「进入游戏」才是真按钮；autologin 一轮 ~11s，期间页面纹丝不动
            # 是正常的——旧逻辑「点满 3 次就判失败」会把正在登录的客户端杀掉。
            sdk_state = current_sdk_login_state(sdk_cache, now)
            if sdk_login_pending(sdk_state):
                if login_sdk_since is None:
                    login_sdk_since = now
                    logger.info(
                        "[逆水寒] UniSDK 登录进行中（%s），等待登录/选服完成",
                        sdk_state_summary(sdk_state),
                    )
                elif now - shell_sdk_logged_at >= SDK_LOGIN_LOG_EVERY_SEC:
                    shell_sdk_logged_at = now
                    logger.info(
                        "[逆水寒] 仍在等 UniSDK 登录（%s，已等 %ds）",
                        sdk_state_summary(sdk_state),
                        int(now - login_sdk_since),
                    )
                if now - login_sdk_since >= SDK_LOGIN_WAIT_SEC:
                    logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                    return False, (
                        f"UniSDK 登录 {int(SDK_LOGIN_WAIT_SEC)}s 未完成"
                        f"（{sdk_state_summary(sdk_state)}；OCR: {_ocr_full(items, 12)}）"
                    )
            else:
                login_sdk_since = None
                if login_clicks >= ENTRY_CLICK_LIMIT:
                    # 点不动：登录刚完成时页面还没切过去，先静默等一段再收口
                    if login_stuck_since is None:
                        login_stuck_since = now
                    if now - login_stuck_since < LOGIN_STUCK_WAIT_SEC:
                        _sleep(poll_sec, stop_check)
                        continue
                    return False, (
                        f"登录页「进入游戏」已点击 {login_clicks} 次仍停留在登录页"
                        f"（可能需要验证码/公告确认；UniSDK: {sdk_state_summary(sdk_state)}；"
                        f"OCR: {_ocr_excerpt(last_items)}）"
                    )
            point = find_entry(
                items,
                ENTRY_TEXTS,
                min_y=int(height * ENTRY_REGION_TOP_FRAC),
            )
            if point:
                if now - last_click >= CLICK_RETRY_SEC:
                    if not click_at(logger, game_hwnd, point):
                        return False, "登录页「进入游戏」点击被前台闸拦下（检查管理员/前台）"
                    login_clicks += 1
                    last_click = now
                    logger.info(
                        "[逆水寒] 已点击登录页「进入游戏」 @ %s（第 %d 次）",
                        point,
                        login_clicks,
                    )
            elif now - login_seen_at >= LOGIN_NO_ENTRY_WAIT_SEC:
                logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                return False, (
                    "登录页没有可点的「进入游戏」按钮"
                    f"（{int(LOGIN_NO_ENTRY_WAIT_SEC)}s 未出现，通常是登录态失效/未登录："
                    "请人工登录一次并勾选记住账号，或补「账号/找回/更换/退出」面板的自动登录；"
                    f"OCR: {_ocr_full(items, 12)}）"
                )
            _sleep(poll_sec, stop_check)
            continue

        if stage == STAGE_ANNOUNCEMENT:
            # 整屏公告阅读面板（开始页/选角页被它整个盖住）：唯一出口是底部居中
            # 的「进入游戏」。登录页的中央「进入游戏」在 y≈0.56、公告按钮更靠下，
            # 两个都在 ENTRY_REGION_TOP_FRAC 之下；find_entry 只认精确四字条目，
            # 公告正文长句混不进来（2026-12-13 19:39 失败帧即此屏）。
            #
            # 进度条还在涨 = 这一帧其实是加载画面被误判（12-18：加载文案改成
            # 「加载游戏中」时整屏只剩「公告」兜底命中）。这种帧只等不点，
            # 也不启动 45s 止损，否则会把正在装资源的游戏强杀在半路。
            if loading_progress_alive(now, loading_pct_at):
                announcement_since = None
                logger.debug(
                    "[逆水寒] 页面带「公告」但加载进度仍在推进（%s%%），判为加载画面继续等",
                    f"{loading_pct:g}" if loading_pct is not None else "?",
                )
                _sleep(poll_sec, stop_check)
                continue
            if announcement_since is None:
                announcement_since = now
                logger.info("[逆水寒] 已到公告面板，准备点底部「进入游戏」")
            if announcement_clicks >= ENTRY_CLICK_LIMIT:
                logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                return False, (
                    f"公告面板「进入游戏」已点击 {announcement_clicks} 次仍未关闭"
                    f"（OCR: {_ocr_full(items, 12)}）"
                )
            point = find_entry(
                items,
                ENTRY_TEXTS,
                min_y=int(height * ENTRY_REGION_TOP_FRAC),
            )
            if point:
                if now - last_click >= CLICK_RETRY_SEC:
                    if not click_at(logger, game_hwnd, point):
                        return False, "公告面板「进入游戏」点击被前台闸拦下（检查管理员/前台）"
                    announcement_clicks += 1
                    last_click = now
                    logger.info(
                        "[逆水寒] 已点击公告面板「进入游戏」 @ %s（第 %d 次）",
                        point,
                        announcement_clicks,
                    )
            elif now - announcement_since >= SHELL_NO_ENTRY_WAIT_SEC:
                logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(items))
                return False, (
                    f"公告面板连续 {int(SHELL_NO_ENTRY_WAIT_SEC)}s 找不到可点的"
                    "「进入游戏」（疑似界面改版/按钮被遮挡；"
                    f"OCR: {_ocr_full(items, 12)}）"
                )
            _sleep(poll_sec, stop_check)
            continue

        # 过渡页/黑屏/登录页残影：继续等下一帧，不盲点。
        _sleep(poll_sec, stop_check)

    logger.error("[逆水寒] 失败帧 OCR 全量: %s", _ocr_full(last_items))
    return False, (
        f"等待主世界超时（当前页面：{STAGE_LABELS.get(last_stage, last_stage)}；"
        f"UniSDK: {sdk_state_summary(sdk_state)}；OCR: {_ocr_full(last_items, 12)}）"
    )


def ensure_game_main(
    logger: logging.Logger,
    stop_check: Optional[Callable[[], bool]] = None,
    *,
    launcher_path: str = "",
    timeout_sec: float = 300.0,
    shell_wait_sec: float = 90.0,
    game_wait_sec: float = 180.0,
    login_wait_sec: float = 180.0,
    poll_sec: float = 1.0,
) -> Tuple[bool, str]:
    """接管 NGP 启动链并完成登录。

    返回 (是否可继续, 说明)。非管理员、更新弹窗关不掉、点入口后本体一直不起、
    登录/选角按钮反复点不掉、等不到主世界 → 诚实失败；已登录/已进主世界 → 放行。
    """
    if not is_admin():
        return False, (
            "需要管理员权限：逆水寒 NGP 启动器是 requireAdministrator，"
            "非提权进程既拉不起壳也点不进窗口（UIPI 静默吞点击）。"
            "请用管理员身份运行 GameAuto 后重试。"
        )

    timeout = max(MIN_TIMEOUT_SEC, min(float(timeout_sec), MAX_TIMEOUT_SEC))
    poll_sec = max(0.05, float(poll_sec))
    deadline = time.time() + timeout
    logger.info("[逆水寒] 接管 NGP 启动链（预算 %.0fs，已提权）", timeout)

    game_hwnd = find_game_window()
    if not game_hwnd:
        shell_hwnd = 0
        launched = False
        # 控制器刚拉过启动器，先给它 20% 预算（最多 10s）起壳；之后仍没有
        # Launcher/壳进程才补拉，避免和 Electron 单实例锁抢启动。
        launch_after = time.time() + min(10.0, max(1.0, shell_wait_sec * 0.2))
        shell_deadline = min(deadline, time.time() + max(1.0, shell_wait_sec))

        while time.time() < shell_deadline:
            if _stop(stop_check):
                return False, "用户已请求停止"

            update_hwnd = find_update_window()
            if update_hwnd:
                ok, msg = dismiss_update_dialog(
                    logger, update_hwnd, stop_check, shell_deadline, poll_sec
                )
                if not ok:
                    return False, msg
                continue

            shell_hwnd = find_shell_window()
            if shell_hwnd:
                break
            game_hwnd = find_game_window()
            if game_hwnd:
                break

            # 控制器会先拉一次；这里只在明确没有 Launcher/壳进程时补拉，
            # 避免撞上 Electron 单实例锁把已启动的壳顶掉。
            if (
                not launched
                and launcher_path
                and time.time() >= launch_after
                and not _process_running(LAUNCHER_NAME)
                and not _process_running(SHELL_PROCESS)
            ):
                logger.info("[逆水寒] 未检测到启动器/壳进程，提权补拉: %s", launcher_path)
                if not launch_launcher(logger, launcher_path):
                    return False, "提权启动 Launcher.exe 失败（UAC 被取消或路径不存在）"
                launched = True
            _sleep(poll_sec, stop_check)

        if not game_hwnd and not shell_hwnd:
            return False, (
                f"未检测到 NGP 启动器窗口（等待 {int(shell_wait_sec)}s）："
                "确认启动器已安装、UAC 允许提权"
            )

        if shell_hwnd and not game_hwnd:
            ok, msg = _click_shell_entry(
                logger,
                stop_check,
                deadline,
                game_wait_sec=game_wait_sec,
                poll_sec=poll_sec,
            )
            if not ok:
                return False, msg

    return _drive_to_main(
        logger,
        stop_check,
        deadline,
        login_wait_sec=login_wait_sec,
        poll_sec=poll_sec,
    )
