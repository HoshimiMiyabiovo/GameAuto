# -*- coding: utf-8 -*-
"""逆水寒手游 NGP 启动器 + 登录/选角/主世界接管回归（2026-12-07 建立，12-08 重写）。

12-08 提权复跑发现两处界面变化，本套件按**页面阶段**重新锁定：

1. 壳主界面入口由「进入游戏」改成「闯荡江湖」（旧版文案保留兼容）；
2. 登录后还有加载页、选角页（右下角「进入游戏」），点完才进主世界。

覆盖：

1. `detect_stage`：壳/登录/公告面板/加载/选角/主世界页面判定；「进入游戏中」不能
   误判成登录页；OCR 把「闯·荡江湖」拆出间隔点也要归一化；主世界要双 HUD 锚点；
2. `find_entry`：窗口下半区过滤、登录页不点「闯荡江湖」、加载页不误命中、
   4 字标签单字 OCR 容错（「进人游戏」）；
3. `ensure_game_main` 全链路：更新弹窗「取消」→ 壳「闯荡江湖」→ 登录页
   「进入游戏」→ 加载页 → 选角页「进入游戏」→ 主世界双帧确认；
4. 已在主世界 / 已在登录页的幂等路径；
5. 登录页无按钮、登录点不动、选角点不动、非管理员、用户停止 → 诚实收口；
6. 启动器补拉一次、Launcher/壳进程已在时不重复拉（Electron 单实例锁）；
7. 默认配置（480s）与控制器接线（只锁稳定标识符）；
8. 公告面板（12-13 19:39 实机帧）：判页、点底部「进入游戏」关闭、点不动/漏识
   入口都诚实收口（旧逻辑判 UNKNOWN 白等 480s）。

全部 mock，不碰真实窗口/鼠标/OCR；OCR 文本来自 12-08 / 12-13 实机帧。
"""

import inspect
import logging
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_launcher as nl  # noqa: E402
from game_auto.settings.defaults import DEFAULT_APPS  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def make_items(*pairs):
    """(text, (x, y)) → scan_window 同构条目（960x1080 窗口局部坐标）。"""
    result = []
    for text, point in pairs:
        result.append(
            {
                "text": text,
                "norm": nl._norm_text(text),
                "conf": 0.99,
                "point": point,
                "screen_y": point[1],
            }
        )
    return result


# 12-08 实机 OCR 帧（1920x1080，坐标为窗口局部坐标）。
FIXTURES = {
    # 壳主界面：新世界 + 闯荡江湖 + 当前版本（无「进入游戏」）
    "shell": make_items(
        ("新世界", (559, 253)),
        ("公告", (756, 565)),
        ("闯荡江湖", (1392, 821)),
        ("当前版本：26-11-21-20-01-19", (1392, 873)),
    ),
    # 登录页：进入游戏是卡片中央按钮，闯荡江湖是底部装饰位（点了不动）
    "login": make_items(
        ("156****8168", (896, 522)),
        ("进入游戏", (959, 608)),
        ("使用其他账号登录", (959, 705)),
        ("退出", (1851, 782)),
        ("闯荡江湖", (962, 845)),
    ),
    # 加载页：进入游戏中 + 进度百分比 + 资源版本
    "loading": make_items(
        ("40%", (959, 749)),
        ("进入游戏中", (967, 814)),
        ("资源版本：261115000704107p10", (1006, 1048)),
    ),
    # 选角页：登录展示 + 资讯 + 右下角进入游戏
    "character_select": make_items(
        ("凤栖梧", (405, 193)),
        ("资讯", (1790, 687)),
        ("登录展示", (130, 968)),
        ("进入游戏", (1567, 948)),
    ),
    # 主世界 HUD：跳跃空格 / 冲刺左Shift / 上马H / 99(28)级
    "main": make_items(
        ("上马H", (1846, 724)),
        ("跳跃空格", (1856, 888)),
        ("99(28)级", (1087, 993)),
        ("冲刺左Shift", (1675, 1036)),
    ),
    # 2026-12-15 提权实跑失败帧（flow_failures #821 当帧 OCR）：进主世界几分钟后
    # HUD 键位提示变半透明，4 个 HUD 锚点整帧漏读，只剩底部等级行「99(28)级」等
    # 10 个文本 → 旧判据判 UNKNOWN，_back_to_main_world 盲按 ESC 把自己关进主菜单。
    "main_hud_faded": make_items(
        ("菠萝农场·种植", (233, 45)),
        ("大理", (1705, 30)),
        ("成熟后使用造型喷雾定", (250, 89)),
        ("酉", (1864, 114)),
        ("制外观", (167, 121)),
        ("不同造型喷雾将随机不", (253, 156)),
        ("同外观", (166, 189)),
        ("1120,", (1722, 212)),
        ("1525", (1772, 211)),
        ("99(28)级", (1081, 994)),
    ),
    # 2026-12-15 实跑 #822：主世界按 ESC 打开的「主界面菜单」（角色/背包/任务…），
    # 等级行被菜单遮掉「级」只剩「99(28)」→ 不能判主世界，否则 ESC 退菜单的自愈
    # 路径会断（会把菜单当主世界继续操作）。
    "main_menu_open": make_items(
        ("菠萝农场种植", (234, 44)),
        ("角色", (1872, 165)),
        ("庄园", (1329, 244)),
        ("派对", (1421, 244)),
        ("剧组", (1511, 244)),
        ("武功", (1637, 277)),
        ("外观", (1767, 277)),
        ("身份", (1330, 334)),
        ("装备", (1770, 374)),
        ("背包", (1872, 378)),
        ("闲趣", (1332, 426)),
        ("副本", (1430, 462)),
        ("任务", (1524, 462)),
        ("排行", (1630, 462)),
        ("设置", (1730, 462)),
        ("帮会", (1790, 500)),
        ("教程", (1800, 560)),
        ("99(28)", (1081, 994)),
    ),
    # 过渡/过场页：只有零散字符
    "unknown": make_items(("A", (100, 100)), ("C", (140, 100))),
    # 2026-12-13 实机：登录成功后的开始页（UniSDK 日志证伪了「登录态失效」），
    # 右侧栏账号/公告/协议/修复/设备 + 服务器名「更换」，主按钮「闯荡江湖」。
    # 旧逻辑只等不点，两轮各白等 480s；新逻辑判壳并点入口。
    "login_locked": make_items(
        ("账号", (1851, 99)),
        ("公告", (756, 565)),
        ("协议", (1200, 900)),
        ("修复", (1500, 900)),
        ("设备", (1600, 900)),
        ("找回", (700, 600)),
        ("更换", (760, 600)),
        ("九天揽月", (960, 700)),
        ("新世界", (559, 253)),
        ("闯荡江湖", (962, 845)),
        ("退出", (1851, 782)),
    ),
    # 13:58:35 实机失败帧：右侧栏「修复+新世界」竖排被连读成「手遮新貰界」
    # （「世」认成「貰」），「新世界/当前版本」锚点都不在场 → 旧判据判 UNKNOWN
    # 白等 480s。稳的是「闯荡江湖 + 更换」这组开始页专属 UI。
    "start_page_misread": make_items(
        ("退出", (1851, 782)),
        ("账号", (1851, 99)),
        ("闯荡江湖", (962, 845)),
        ("九天揽月", (800, 668)),
        ("更换", (940, 668)),
        ("找回", (1700, 620)),
        ("手遮新貰界", (1650, 500)),
        ("温瑞安", (96, 210)),
        ("资源版本：261115000704107p11", (960, 1040)),
    ),
    # 13:52/13:56 两轮路径：开始页上方叠着公告弹窗，正文混出「进入游戏」+
    # 右侧栏「退出」同帧，撞上登录页兜底被误判成登录页，空等 60s 失败。
    "start_page_with_popup": make_items(
        ("账号", (1851, 99)),
        ("公告", (756, 565)),
        ("更换", (940, 668)),
        ("闯荡江湖", (962, 845)),
        ("退出", (1851, 782)),
        ("进入游戏", (959, 550)),
    ),
    # 2026-12-13 19:39 实机失败帧：登录后整屏「问题修正及功能优化公告」把开始页
    # 完全盖住，只剩公告列表/正文 + 底部居中「进入游戏」（conf 0.94）。
    # 旧判据全无锚点 → UNKNOWN，只等不点，白等满 480s。
    "announcement": make_items(
        ("问题修正及功能优化公告", (900, 200)),
        ("【12月13日】", (560, 330)),
        ("【12月11日】", (560, 500)),
        ("2版本更新公告", (300, 545)),
        ("进入游戏", (960, 820)),
    ),
    # 2026-12-13 16:56 / 20:51 实机帧：点「进入游戏」后 UniSDK 弹顶号确认框，
    # 只有「提示 / 取消 / 该账号已经登录，是否顶号？/ 确认」四条文字。
    # 旧判据没有这一屏 → UNKNOWN 只等不点，弹窗挂到窗口被关闭（#805/#806）。
    "account_conflict": make_items(
        ("提示", (202, 307)),
        ("取消", (180, 535)),
        ("该账号已经登录，是否顶号？", (958, 525)),
        ("确认", (1737, 535)),
    ),
    # 2026-12-28 14:17 实机失败帧（flow_failures #1105/#1106）：本体停在开始页，
    # 区服行是「● 选择服务器  更换」——客户端还没完成 UniSDK 登录/选服，
    # 「闯荡江湖」点了没反应（旧逻辑 21 秒点满 3 次就判失败并杀进程）。
    "start_page_server_pending": make_items(
        ("账号", (1851, 99)),
        ("公告", (1851, 190)),
        ("退出", (1851, 782)),
        ("选择服务器", (880, 695)),
        ("更换", (1020, 695)),
        ("闯荡江湖", (960, 843)),
        ("资源版本：261212125213962p12", (960, 1040)),
    ),
    # 2026-12-15 实机手控帧（启动器壳窗口 1280×780，窗口局部坐标）：点「闯荡江湖」后
    # 本机可用内存仅 2.7GB 时壳弹的确认框——「提示 / 您的当前可用运行内存为…是否
    # 继续启动游戏？/ 取消 / 继续启动」。旧逻辑只认入口文案 → 这一屏找不到入口，
    # 空等到超时；必须点右侧「继续启动」（绝不点左侧「取消」）。
    "low_memory": make_items(
        ("提示", (202, 307)),
        ("您的当前可用运行内存为2.7GB", (600, 390)),
        ("会导致游戏运行不稳定，建议您在", (600, 405)),
        ("是否继续启动游戏？", (600, 420)),
        ("取消", (507, 527)),
        ("继续启动", (770, 527)),
    ),
}


class Env:
    """把模块的窗口/OCR/点击/进程查询全部换成可编排状态。"""

    def __init__(self):
        self.admin = True
        self.game_hwnd = 0
        self.shell_hwnd = 0
        self.update_hwnd = 0
        self.update_point = (300, 220)
        self.clicks = []
        self.launches = []
        self.running = {}
        self.stop = False
        self.game_stage = "login"
        self.loading_frames = 0
        self.login_has_entry = True
        self.login_locked = False
        self.character_locked = False
        self.announcement_has_entry = True
        self.announcement_locked = False
        self.account_conflict_locked = False
        self.account_conflict_has_confirm = True
        # 壳「可用内存不足，是否继续启动游戏？」：点闯荡江湖后先弹框，点「继续启动」才起本体
        self.low_memory_prompt = False
        self.low_memory_pending = False
        self.low_memory_no_button = False
        # UniSDK 登录进度剧本：每帧推进一格，最后一格常驻（模拟「登录中 → roleEnter」）
        self.sdk_script = []
        self.sdk_index = 0
        self.click_sdk_pending = []
        self._orig = None

    def install(self):
        self._orig = (
            nl.is_admin,
            nl.find_game_window,
            nl.find_update_window,
            nl.find_shell_window,
            nl.locate_text,
            nl.click_at,
            nl.launch_launcher,
            nl._process_running,
            nl.scan_window,
            nl.window_size,
            nl.current_sdk_login_state,
        )
        nl.is_admin = lambda: self.admin
        nl.find_game_window = lambda: self.game_hwnd
        nl.find_update_window = lambda: self.update_hwnd
        nl.find_shell_window = lambda: self.shell_hwnd
        nl.locate_text = self.locate
        nl.click_at = self.click
        nl.launch_launcher = self.launch
        nl._process_running = lambda name: self.running.get(name.lower(), False)
        nl.scan_window = self.scan
        nl.window_size = lambda hwnd: (1920, 1080)
        nl.current_sdk_login_state = self.sdk_state

    def restore(self):
        (
            nl.is_admin,
            nl.find_game_window,
            nl.find_update_window,
            nl.find_shell_window,
            nl.locate_text,
            nl.click_at,
            nl.launch_launcher,
            nl._process_running,
            nl.scan_window,
            nl.window_size,
            nl.current_sdk_login_state,
        ) = self._orig

    def locate(self, logger, hwnd, texts, *, match_mode=None, top_frac=0.45):
        if hwnd and hwnd == self.update_hwnd:
            return self.update_point
        return None

    def scan(self, logger, hwnd):
        if not hwnd:
            return []
        if hwnd == self.shell_hwnd:
            if self.low_memory_pending:
                if self.low_memory_no_button:
                    return make_items(
                        ("提示", (202, 307)),
                        ("您的当前可用运行内存为2.7GB", (600, 390)),
                        ("取消", (507, 527)),
                    )
                return FIXTURES["low_memory"]
            return FIXTURES["shell"]
        if hwnd == self.game_hwnd:
            self.sdk_index += 1
            if self.game_stage == "loading":
                self.loading_frames += 1
                if self.loading_frames >= 3:
                    self.loading_frames = 0
                    self.game_stage = "character_select"
                    return FIXTURES["character_select"]
                return FIXTURES["loading"]
            if self.game_stage == "login" and not self.login_has_entry:
                return make_items(
                    ("账号", (1851, 99)),
                    ("使用其他账号登录", (959, 705)),
                    ("退出", (1851, 782)),
                )
            if self.game_stage == "announcement" and not self.announcement_has_entry:
                # 公告面板漏识底部按钮（仅剩正文），用于验证止损收口
                return make_items(
                    ("问题修正及功能优化公告", (900, 200)),
                    ("【12月13日】", (560, 330)),
                )
            if self.game_stage == "account_conflict" and not self.account_conflict_has_confirm:
                # 顶号框漏识「确认」（只剩提示语/取消），用于验证 45s 止损
                return make_items(
                    ("提示", (202, 307)),
                    ("取消", (180, 535)),
                    ("该账号已经登录，是否顶号？", (958, 525)),
                )
            return FIXTURES.get(self.game_stage, FIXTURES["unknown"])
        return []

    def click(self, logger, hwnd, point):
        self.clicks.append((hwnd, point))
        self.click_sdk_pending.append("role_enter" not in self.sdk_state({}, 0.0))
        if hwnd == self.update_hwnd:
            self.update_hwnd = 0
        elif hwnd == self.shell_hwnd:
            if self.low_memory_pending:
                # 确认框上只有点「继续启动」才真正拉起本体
                if point == (770, 527):
                    self.low_memory_pending = False
                    self.game_hwnd = 321
                    self.game_stage = "login"
            elif self.low_memory_prompt:
                # 点「闯荡江湖」→ 壳弹内存不足确认框（本体还没起）
                self.low_memory_prompt = False
                self.low_memory_pending = True
            else:
                # 壳里点「闯荡江湖」成功 → 本体窗口出现，进入登录页
                self.game_hwnd = 321
                self.game_stage = "login"
        elif hwnd == self.game_hwnd:
            if self.game_stage in (
                "login_locked",
                "start_page_misread",
                "start_page_with_popup",
                "start_page_server_pending",
            ):
                # 登录后的开始页点「闯荡江湖」→ 进加载页
                self.game_stage = "loading"
                self.loading_frames = 0
            elif self.game_stage == "login" and not self.login_locked:
                self.game_stage = "loading"
                self.loading_frames = 0
            elif self.game_stage == "announcement" and not self.announcement_locked:
                # 公告面板点底部「进入游戏」→ 关面板进加载页
                self.game_stage = "loading"
                self.loading_frames = 0
            elif self.game_stage == "account_conflict" and not self.account_conflict_locked:
                # 顶号框点「确认」→ 进加载页
                self.game_stage = "loading"
                self.loading_frames = 0
            elif self.game_stage == "character_select" and not self.character_locked:
                self.game_stage = "main"
        return True

    def launch(self, logger, path):
        self.launches.append(path)
        self.running[nl.SHELL_PROCESS.lower()] = True
        return True

    def sdk_state(self, cache, now):
        """按剧本返回 UniSDK 登录状态；剧本用完常驻最后一格。"""
        if not self.sdk_script:
            return {}
        index = min(self.sdk_index, len(self.sdk_script) - 1)
        return dict(self.sdk_script[index])


def run(env, **kwargs):
    env.install()
    orig = (
        nl.CLICK_RETRY_SEC,
        nl.ENTRY_CLICK_LIMIT,
        nl.MAIN_CONFIRM_FRAMES,
        nl.LOGIN_NO_ENTRY_WAIT_SEC,
        nl.SHELL_NO_ENTRY_WAIT_SEC,
        nl.MIN_TIMEOUT_SEC,
        nl.SHELL_STUCK_WAIT_SEC,
        nl.LOGIN_STUCK_WAIT_SEC,
        nl.SDK_LOGIN_WAIT_SEC,
    )
    nl.CLICK_RETRY_SEC = 0.0
    nl.ENTRY_CLICK_LIMIT = 3
    nl.MAIN_CONFIRM_FRAMES = 2
    nl.LOGIN_NO_ENTRY_WAIT_SEC = 0.15
    nl.SHELL_NO_ENTRY_WAIT_SEC = 0.2
    nl.MIN_TIMEOUT_SEC = 0.5
    # 12-28 新增：点不动的静默等待与 UniSDK 登录等待（生产是 60s/150s）
    nl.SHELL_STUCK_WAIT_SEC = 0.2
    nl.LOGIN_STUCK_WAIT_SEC = 0.2
    nl.SDK_LOGIN_WAIT_SEC = 0.5
    kwargs.setdefault("poll_sec", 0.01)
    kwargs.setdefault("timeout_sec", 3.0)
    try:
        return nl.ensure_game_main(
            logging.getLogger("test"),
            stop_check=(lambda: True) if env.stop else None,
            **kwargs,
        )
    finally:
        env.restore()
        (
            nl.CLICK_RETRY_SEC,
            nl.ENTRY_CLICK_LIMIT,
            nl.MAIN_CONFIRM_FRAMES,
            nl.LOGIN_NO_ENTRY_WAIT_SEC,
            nl.SHELL_NO_ENTRY_WAIT_SEC,
            nl.MIN_TIMEOUT_SEC,
            nl.SHELL_STUCK_WAIT_SEC,
            nl.LOGIN_STUCK_WAIT_SEC,
            nl.SDK_LOGIN_WAIT_SEC,
        ) = orig


def test_stage_detection():
    print("[1] detect_stage：壳/登录/加载/选角/主世界")
    expect = {
        "shell": nl.STAGE_SHELL,
        "login": nl.STAGE_LOGIN,
        "login_locked": nl.STAGE_SHELL,
        "loading": nl.STAGE_LOADING,
        "character_select": nl.STAGE_CHARACTER_SELECT,
        "main": nl.STAGE_MAIN,
        "main_hud_faded": nl.STAGE_MAIN,
        "main_menu_open": nl.STAGE_UNKNOWN,
        "unknown": nl.STAGE_UNKNOWN,
        "announcement": nl.STAGE_ANNOUNCEMENT,
        "account_conflict": nl.STAGE_ACCOUNT_CONFLICT,
    }
    for name, stage in expect.items():
        got = nl.detect_stage(FIXTURES[name])
        check(f"{name} → {stage}", got == stage, got)

    # 加载页在实机帧里会残留「退出」：加载判定必须先于登录判定
    loading_with_login_residue = make_items(
        ("进入游戏中", (967, 814)),
        ("40%", (959, 749)),
        ("退出", (1851, 782)),
    )
    check(
        "加载页残影不误判登录页",
        nl.detect_stage(loading_with_login_residue) == nl.STAGE_LOADING,
        nl.detect_stage(loading_with_login_residue),
    )

    # OCR 间隔点：闯·荡江湖 归一化后仍算壳页面
    shell_punct = make_items(
        ("新世界", (559, 253)),
        ("闯·荡江湖", (962, 845)),
        ("当前版本：26-11-21", (1392, 873)),
    )
    check("OCR 间隔点归一化", nl.detect_stage(shell_punct) == nl.STAGE_SHELL)

    # 主世界要 ≥2 个 HUD 锚点，单个「跳跃」不算
    only_one_hud = make_items(("跳跃空格", (1856, 888)), ("资讯", (1790, 687)))
    check("单 HUD 锚点不算主世界", nl.detect_stage(only_one_hud) != nl.STAGE_MAIN)

    # 2026-12-15 提权实跑：HUD 键位提示淡出被 OCR 整帧漏读时，底部等级行照样判主世界；
    # 但「丢了级的 99(28)」与其它页面的等级写法（86级/等级87可得/小镇已满级）不算。
    other_levels = make_items(
        ("86级", (1028, 225)), ("等级87可得", (1620, 420)), ("小镇已满级", (300, 300)),
    )
    check("非「数字(数字)级」等级写法不判主世界",
          nl.detect_stage(other_levels) != nl.STAGE_MAIN, nl.detect_stage(other_levels))
    check("等级行丢了「级」不判主世界（主界面菜单帧）",
          nl.detect_stage(FIXTURES["main_menu_open"]) != nl.STAGE_MAIN,
          nl.detect_stage(FIXTURES["main_menu_open"]))
    fullwidth_level = make_items(("99（28）级", (1081, 994)))
    check("全角括号等级行也认主世界",
          nl.detect_stage(fullwidth_level) == nl.STAGE_MAIN, nl.detect_stage(fullwidth_level))

    # 右侧栏「退出」偶发漏识：使用其他账号登录 + 进入游戏 仍是登录页
    login_no_exit = make_items(
        ("进入游戏", (959, 608)),
        ("使用其他账号登录", (959, 705)),
    )
    check("登录页漏识「退出」仍判定登录",
          nl.detect_stage(login_no_exit) == nl.STAGE_LOGIN,
          nl.detect_stage(login_no_exit))

    # 13:58 实机帧：「新世界」被误读成「手遮新貰界」，SHELL_ANCHORS 全不在场；
    # 「闯荡江湖 + 更换」开始页专属组合必须兜住，否则白等 480s。
    check("开始页锚点误读仍判壳（13:58 帧）",
          nl.detect_stage(FIXTURES["start_page_misread"]) == nl.STAGE_SHELL,
          nl.detect_stage(FIXTURES["start_page_misread"]))

    # 13:52/13:56 路径：开始页混出公告「进入游戏」+ 右侧栏「退出」，不能截进
    # 登录页——「闯荡江湖 + 更换」判定必须排在登录页兜底之前。
    check("开始页混出「进入游戏」不误判登录（13:52 帧）",
          nl.detect_stage(FIXTURES["start_page_with_popup"]) == nl.STAGE_SHELL,
          nl.detect_stage(FIXTURES["start_page_with_popup"]))

    # 登录页装饰位「闯荡江湖」没有服务器条，缺「更换」不得判壳
    login_decorated = make_items(
        ("156****8168", (896, 522)),
        ("进入游戏", (959, 608)),
        ("使用其他账号登录", (959, 705)),
        ("闯荡江湖", (962, 845)),
    )
    check("登录页装饰位缺「更换」不判壳",
          nl.detect_stage(login_decorated) == nl.STAGE_LOGIN,
          nl.detect_stage(login_decorated))

    # 顶号框：专属词「顶号」单独够用；「已经登录 + 确认」双证据也认；
    # 只有「已经登录」而没有确认按钮的帧不得判成顶号框（避免误判正常页面）。
    check("顶号框带「顶号」即认",
          nl.detect_stage(FIXTURES["account_conflict"]) == nl.STAGE_ACCOUNT_CONFLICT)
    only_message = make_items(
        ("账号已经登录", (958, 525)),
        ("确认", (1737, 535)),
    )
    check("顶号框双证据（已经登录 + 确认）",
          nl.detect_stage(only_message) == nl.STAGE_ACCOUNT_CONFLICT,
          nl.detect_stage(only_message))
    message_only = make_items(("账号已经登录", (958, 525)))
    check("只有「已经登录」不判顶号框",
          nl.detect_stage(message_only) != nl.STAGE_ACCOUNT_CONFLICT,
          nl.detect_stage(message_only))


def test_find_entry():
    print("[2] find_entry：下半区过滤 / 不点装饰位 / 不误命中加载页 / 单字容错")
    login_point = nl.find_entry(FIXTURES["login"], ("进入游戏",), min_y=486)
    check("登录页点卡片中央「进入游戏」", login_point == (959, 608), login_point)

    shell_point = nl.find_entry(FIXTURES["shell"], nl.SHELL_ENTRY_TEXTS, min_y=486)
    check("壳主界面认「闯荡江湖」", shell_point == (1392, 821), shell_point)

    char_point = nl.find_entry(
        FIXTURES["character_select"], ("进入游戏",), min_y=648
    )
    check("选角页点右下角「进入游戏」", char_point == (1567, 948), char_point)

    loading_point = nl.find_entry(FIXTURES["loading"], ("进入游戏",), min_y=486)
    check("加载页「进入游戏中」不误命中", loading_point is None, loading_point)

    typo = make_items(("进人游戏", (1568, 948)))
    check("4 字标签单字 OCR 容错",
          nl.find_entry(typo, ("进入游戏",), min_y=0) == (1568, 948))

    check("窗口上半区不点击",
          nl.find_entry(FIXTURES["login"], ("进入游戏",), min_y=700) is None)

    confirm = nl.find_confirm_button(FIXTURES["account_conflict"], 1920, 1080)
    check("顶号框点右侧「确认」", confirm == (1737, 535), confirm)
    check("顶号框绝不点左侧「取消」", confirm != (180, 535), confirm)
    # 确认跑到左半边（OCR 框跨到取消一侧）时也不点：区域闸按窗宽 0.62 起
    shifted = make_items(
        ("取消", (300, 535)),
        ("确认", (1000, 535)),
        ("该账号已经登录，是否顶号？", (958, 525)),
    )
    check("确认在左半边不点", nl.find_confirm_button(shifted, 1920, 1080) is None)


def test_update_dialog_then_full_chain():
    print("[3] 更新弹窗 → 壳闯荡江湖 → 登录 → 加载 → 选角 → 主世界")
    env = Env()
    env.update_hwnd = 222
    env.shell_hwnd = 111
    ok, msg = run(env, shell_wait_sec=2.0, game_wait_sec=2.0, login_wait_sec=2.0)
    check("返回 True", ok is True, msg)
    check("说明进入主世界", "主世界" in msg, msg)
    check(
        "点击顺序：更新弹窗 → 壳 → 登录页 → 选角页",
        [c[0] for c in env.clicks] == [222, 111, 321, 321],
        env.clicks,
    )
    check("更新弹窗点「取消」", env.clicks[0][1] == (300, 220), env.clicks)
    check("壳点「闯荡江湖」", env.clicks[1][1] == (1392, 821), env.clicks)
    check("登录页点中央「进入游戏」", env.clicks[2][1] == (959, 608), env.clicks)
    check("选角页点右下「进入游戏」", env.clicks[3][1] == (1567, 948), env.clicks)


def test_already_main():
    print("[4] 已在主世界 → 双帧确认后零点击放行")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "main"
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("零点击", not env.clicks, env.clicks)
    check("说明进入主世界", "主世界" in msg, msg)


def test_login_page_already_open():
    print("[5] 游戏窗口已开在登录页 → 只走登录之后的阶段")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "login"
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("登录 + 选角各点一次", [c[1] for c in env.clicks] == [(959, 608), (1567, 948)],
          env.clicks)


def test_login_without_entry():
    print("[6] 登录页没有「进入游戏」（需手机号/验证码）→ 诚实失败")
    env = Env()
    env.game_hwnd = 321
    env.login_has_entry = False
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明没有可点按钮", "没有可点的「进入游戏」" in msg, msg)
    check("零点击", not env.clicks, env.clicks)


def test_login_stuck():
    print("[7] 登录页「进入游戏」点不动 → 3 次后诚实失败")
    env = Env()
    env.game_hwnd = 321
    env.login_locked = True
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明仍停留在登录页", "仍停留在登录页" in msg, msg)
    check("点了 3 次", len(env.clicks) == 3, env.clicks)


def test_character_stuck():
    print("[8] 选角页「进入游戏」点不动 → 3 次后诚实失败")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "character_select"
    env.character_locked = True
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明仍停留在选角页", "仍停留在选角页" in msg, msg)
    check("点了 3 次", len(env.clicks) == 3, env.clicks)


def test_not_admin():
    print("[9] 非管理员 → 诚实失败，零点击")
    env = Env()
    env.admin = False
    ok, msg = run(env, shell_wait_sec=0.2)
    check("返回 False", ok is False, msg)
    check("提示管理员权限", "管理员" in msg, msg)
    check("零点击", not env.clicks, env.clicks)


def test_update_dialog_stuck():
    print("[10] 更新弹窗关不掉 → 诚实失败，不进壳")
    env = Env()
    env.update_hwnd = 222
    env.update_point = None
    env.shell_hwnd = 111
    ok, msg = run(env, shell_wait_sec=0.3)
    check("返回 False", ok is False, msg)
    check("说明更新弹窗未关闭", "更新弹窗未关闭" in msg, msg)
    check("没有点壳入口", not any(c[0] == 111 for c in env.clicks), env.clicks)


def test_launcher_autostart_once():
    print("[11] 没有启动器/壳进程 → 按 launcher 路径补拉一次")
    env = Env()
    ok, msg = run(
        env,
        launcher_path=r"C:\Games\NSHM\Launcher.exe",
        shell_wait_sec=1.5,
        poll_sec=0.05,
        timeout_sec=3.0,
    )
    check("补拉一次", env.launches == [r"C:\Games\NSHM\Launcher.exe"], env.launches)
    check("壳仍不出现则失败", ok is False, msg)
    check("说明未检测到启动器窗口", "未检测到 NGP 启动器窗口" in msg, msg)


def test_launcher_not_relaunched_when_running():
    print("[12] Launcher/壳进程已在 → 不重复拉（Electron 单实例锁）")
    env = Env()
    env.running = {"launcher.exe": True}
    env.shell_hwnd = 111
    ok, msg = run(
        env,
        launcher_path=r"C:\Games\NSHM\Launcher.exe",
        shell_wait_sec=1.5,
        poll_sec=0.05,
    )
    check("零补拉", not env.launches, env.launches)
    check("流程继续", ok is True, msg)


def test_stop():
    print("[13] 用户停止 → 立即收口")
    env = Env()
    env.stop = True
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明用户已请求停止", "停止" in msg, msg)


def test_start_page_entry_clicked():
    print("[15] 登录后的开始页（账号/协议/设备/新世界+闯荡江湖）→ 点「闯荡江湖」进游戏")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "login_locked"
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("先点开始页「闯荡江湖」", env.clicks and env.clicks[0] == (321, (962, 845)),
          env.clicks)
    check("进主世界", "主世界" in msg, msg)


def test_start_page_click_stuck():
    print("[16] 开始页入口点不动 → 3 次后诚实失败（不再白等 480s）")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "shell"
    ok, msg = run(env, timeout_sec=5.0)
    check("返回 False", ok is False, msg)
    check("说明仍停在开始页", "仍停在开始页" in msg, msg)
    check("点了 3 次", len(env.clicks) == 3, env.clicks)


def test_start_page_misread_chain():
    print("[17] 开始页「新世界」被误读（13:58 实机帧）→ 判壳并点「闯荡江湖」进游戏")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "start_page_misread"
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("点开始页「闯荡江湖」",
          env.clicks and env.clicks[0] == (321, (962, 845)), env.clicks)
    check("进主世界", "主世界" in msg, msg)


def test_start_page_with_popup_chain():
    print("[18] 开始页叠公告（混出「进入游戏」）→ 判壳且优先点「闯荡江湖」不点公告")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "start_page_with_popup"
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("首点「闯荡江湖」而非公告「进入游戏」",
          env.clicks and env.clicks[0] == (321, (962, 845)), env.clicks)
    check("没有点过公告位置", all(c[1] != (959, 550) for c in env.clicks), env.clicks)
    check("进主世界", "主世界" in msg, msg)


def test_announcement_popup_chain():
    print("[19] 整屏公告面板（19:39 实机帧）→ 点底部「进入游戏」进游戏")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "announcement"
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("首点公告底部「进入游戏」", env.clicks and env.clicks[0] == (321, (960, 820)),
          env.clicks)
    check("进主世界", "主世界" in msg, msg)


def test_announcement_stuck():
    print("[20] 公告面板「进入游戏」点不动 → 3 次后诚实失败")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "announcement"
    env.announcement_locked = True
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明公告面板点不动", "公告面板" in msg, msg)
    check("点了 3 次", len(env.clicks) == 3, env.clicks)


def test_announcement_without_entry():
    print("[21] 公告面板漏识「进入游戏」→ 45s 内无入口诚实失败")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "announcement"
    env.announcement_has_entry = False
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明没有可点入口", "找不到可点的" in msg and "进入游戏" in msg, msg)
    check("零点击", not env.clicks, env.clicks)


def test_account_conflict_chain():
    print("[22] 顶号确认框（16:56/20:51 实机帧）→ 点「确认」顶掉旧会话进游戏")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "account_conflict"
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("首点右侧「确认」", env.clicks and env.clicks[0] == (321, (1737, 535)),
          env.clicks)
    check("绝不点左侧「取消」", all(c[1] != (180, 535) for c in env.clicks), env.clicks)
    check("进主世界", "主世界" in msg, msg)


def test_account_conflict_stuck():
    print("[23] 顶号框「确认」点不动 → 3 次后诚实失败")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "account_conflict"
    env.account_conflict_locked = True
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明顶号框点不动", "顶号确认框" in msg, msg)
    check("点了 3 次", len(env.clicks) == 3, env.clicks)


def test_account_conflict_without_confirm():
    print("[24] 顶号框漏识「确认」→ 45s 内无按钮诚实失败")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "account_conflict"
    env.account_conflict_has_confirm = False
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明找不到「确认」", "找不到「确认」" in msg, msg)
    check("零点击", not env.clicks, env.clicks)


def test_shell_low_memory_prompt():
    print("[25] 壳低内存确认框（12-15 实机帧）→ 点「继续启动」才进本体")
    env = Env()
    env.shell_hwnd = 111
    env.low_memory_prompt = True
    ok, msg = run(env, shell_wait_sec=2.0, game_wait_sec=2.0, login_wait_sec=2.0)
    check("返回 True", ok is True, msg)
    check("点击顺序：壳闯荡江湖 → 继续启动 → 登录 → 选角",
          [c[0] for c in env.clicks] == [111, 111, 321, 321], env.clicks)
    check("第二下点在「继续启动」位置（弹框里不重按闯荡江湖）",
          len(env.clicks) >= 2 and env.clicks[1][1] == (770, 527), env.clicks)
    check("绝不点左侧「取消」", all(c[1] != (507, 527) for c in env.clicks), env.clicks)
    check("进主世界", "主世界" in msg, msg)


def test_shell_low_memory_without_button():
    print("[26] 低内存确认框漏识「继续启动」→ 诚实失败（不乱点、不空等）")
    env = Env()
    env.shell_hwnd = 111
    env.low_memory_prompt = True
    env.low_memory_no_button = True
    ok, msg = run(env, shell_wait_sec=0.6, game_wait_sec=0.6, timeout_sec=5.0)
    check("返回 False", ok is False, msg)
    check("弹框后除了首下「闯荡江湖」不再空点",
          [c[1] for c in env.clicks] == [(1392, 821)], env.clicks)
    check("失败文案带超时与最后页面", "未出现游戏窗口" in msg, msg)




def test_start_page_server_pending_waits_sdk():
    print("[27] 开始页未选服（UniSDK 登录进行中）→ 不点「闯荡江湖」，等 roleEnter 再进服")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "start_page_server_pending"
    env.sdk_script = [
        {"login_request": 1.0},
        {"login_request": 1.0},
        {"login_request": 1.0, "mpay_success": 2.0, "role_enter": 3.0, "hostid": "1113"},
    ]
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("登录未完成前没点开始页入口",
          bool(env.clicks) and env.click_sdk_pending[0] is False, env.click_sdk_pending)
    check("点的是开始页「闯荡江湖」", env.clicks and env.clicks[0] == (321, (960, 843)),
          env.clicks)
    check("进主世界", "主世界" in msg, msg)


def test_start_page_server_pending_timeout():
    print("[28] UniSDK 登录一直没完成 → 到点诚实失败（不乱点开始页入口）")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "start_page_server_pending"
    env.sdk_script = [{"login_request": 1.0}]
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明 UniSDK 登录未完成", "UniSDK 登录" in msg, msg)
    check("没有点开始页入口", not env.clicks, env.clicks)


def test_start_page_stuck_waits_before_fail():
    print("[29] 开始页点不动 → 先静默等待再失败（不刷点击次数，失败带 UniSDK 摘要）")
    env = Env()
    env.game_hwnd = 321
    env.game_stage = "shell"
    ok, msg = run(env, timeout_sec=5.0)
    check("返回 False", ok is False, msg)
    check("失败说明带 UniSDK 摘要", "UniSDK:" in msg, msg)
    check("点击仍是 3 次", len(env.clicks) == 3, env.clicks)


def test_sdk_login_state_parsing():
    print("[30] UniSDK 日志解析：只认本轮事件 + roleEnter/hostid/roleid")
    text = "\n".join([
        "[2026/12/27 20:14:36][UniSDK] [netease] mpay login success",
        "[2026/12/28 14:17:25][UniSDK] [base] Base ntLongin",
        "[2026/12/28 14:17:36][UniSDK] [netease] mpay login success",
        "[2026/12/28 14:17:43][UniSDK] [base] UNISDK_LOGIN_JSON aid=10367949",
        "[2026/12/28 14:17:48][UniSDK] [base] ==========SDK LOGIN SUCCESS==========",
        "[2026/12/28 14:17:49][UniSDK] [netease] roleEnter sn = ABC, aid = 1, "
        "roleid = 26136501113, hostid = 1113",
    ])
    since = datetime(2026, 12, 28, 14, 0, 0).timestamp()
    state = nl.parse_sdk_login_state(text, since)
    check("登录请求被认到", state.get("login_request") is not None, state)
    check("通行证登录成功被认到", state.get("mpay_success") is not None, state)
    check("SDK 登录成功被认到", state.get("sdk_success") is not None, state)
    check("roleEnter 被认到", state.get("role_enter") is not None, state)
    check("hostid 认到 1113", state.get("hostid") == "1113", state)
    check("roleid 认到 26136501113", state.get("roleid") == "26136501113", state)
    old_only = nl.parse_sdk_login_state(
        "[2026/12/27 20:14:36][UniSDK] [netease] mpay login success", since
    )
    check("上一轮事件被 since 过滤掉", not old_only, old_only)


def test_sdk_login_pending():
    print("[31] sdk_login_pending：登录请求已发但没 roleEnter → 仍在登录/选服")
    check("没有日志不算登录中", nl.sdk_login_pending({}) is False)
    check("只有登录请求 → 登录中", nl.sdk_login_pending({"login_request": 1.0}) is True)
    check("有 roleEnter → 登录已完成",
          nl.sdk_login_pending({"login_request": 1.0, "role_enter": 2.0}) is False)
    check("只有 roleEnter → 不算登录中",
          nl.sdk_login_pending({"role_enter": 2.0}) is False)


def test_wiring():
    print("[14] 默认配置与控制器接线")
    app = DEFAULT_APPS.get("Nshm") or {}
    check("post_launch_ensure_main == nshm",
          app.get("post_launch_ensure_main") == "nshm", app.get("post_launch_ensure_main"))
    check("接管预算 480s", app.get("post_launch_ensure_main_timeout") == 480,
          app.get("post_launch_ensure_main_timeout"))
    check("壳进程名", nl.SHELL_PROCESS == "LootHoarder.exe", nl.SHELL_PROCESS)
    check("本体进程名", nl.GAME_PROCESS == "nshm.exe", nl.GAME_PROCESS)
    check("阶段判定入口存在", hasattr(nl, "detect_stage") and hasattr(nl, "find_entry"))

    # 接线锚点只锁稳定标识符：execute_task 无法在套件里真调用。nshm 接管自 2026-12-12
    # execute_task 拆分起在启动后钩子 _run_post_launch_hooks 里。
    from game_auto.runtime.automation_controller import AutomationController

    from game_auto.runtime.controller import post_launch_hooks as plh
    hooks_src = inspect.getsource(plh._hook_nshm_ensure_main)
    check("控制器引用 nshm_launcher", "nshm_launcher" in hooks_src)
    check("控制器按配置键分发",
          plh.get_post_launch_hook("post_launch_ensure_main", "nshm") is plh._hook_nshm_ensure_main)
    execute_src = inspect.getsource(AutomationController.execute_task_outcome)
    check("execute_task_outcome 接入启动后钩子", "_run_post_launch_hooks" in execute_src)

    # 通用名 Launcher.exe 绝不能进按名清理名单（蓝原 12-03 误杀教训）
    joined = repr(app)
    check("默认配置不含按名清理名单",
          "close_flow_processes" not in joined and "window_process_names" not in joined)
    check("通用名 Launcher.exe 只按 PID 清理（12-14 预清理误杀后补开）",
          app.get("cleanup_by_pid_only") is True, app.get("cleanup_by_pid_only"))


def main():
    test_stage_detection()
    test_find_entry()
    test_update_dialog_then_full_chain()
    test_already_main()
    test_login_page_already_open()
    test_login_without_entry()
    test_login_stuck()
    test_character_stuck()
    test_not_admin()
    test_update_dialog_stuck()
    test_launcher_autostart_once()
    test_launcher_not_relaunched_when_running()
    test_stop()
    test_wiring()
    test_start_page_entry_clicked()
    test_start_page_click_stuck()
    test_start_page_misread_chain()
    test_start_page_with_popup_chain()
    test_announcement_popup_chain()
    test_announcement_stuck()
    test_announcement_without_entry()
    test_account_conflict_chain()
    test_account_conflict_stuck()
    test_account_conflict_without_confirm()
    test_shell_low_memory_prompt()
    test_shell_low_memory_without_button()
    test_start_page_server_pending_waits_sdk()
    test_start_page_server_pending_timeout()
    test_start_page_stuck_waits_before_fail()
    test_sdk_login_state_parsing()
    test_sdk_login_pending()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
