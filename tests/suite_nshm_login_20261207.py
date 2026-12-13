# -*- coding: utf-8 -*-
"""逆水寒手游 NGP 启动器 + 登录/选角/主世界接管回归（2026-12-07 建立，12-08 重写）。

12-08 提权复跑发现两处界面变化，本套件按**页面阶段**重新锁定：

1. 壳主界面入口由「进入游戏」改成「闯荡江湖」（旧版文案保留兼容）；
2. 登录后还有加载页、选角页（右下角「进入游戏」），点完才进主世界。

覆盖：

1. `detect_stage`：壳/登录/加载/选角/主世界五类页面判定；「进入游戏中」不能
   误判成登录页；OCR 把「闯·荡江湖」拆出间隔点也要归一化；主世界要双 HUD 锚点；
2. `find_entry`：窗口下半区过滤、登录页不点「闯荡江湖」、加载页不误命中、
   4 字标签单字 OCR 容错（「进人游戏」）；
3. `ensure_game_main` 全链路：更新弹窗「取消」→ 壳「闯荡江湖」→ 登录页
   「进入游戏」→ 加载页 → 选角页「进入游戏」→ 主世界双帧确认；
4. 已在主世界 / 已在登录页的幂等路径；
5. 登录页无按钮、登录点不动、选角点不动、非管理员、用户停止 → 诚实收口；
6. 启动器补拉一次、Launcher/壳进程已在时不重复拉（Electron 单实例锁）；
7. 默认配置（480s）与控制器接线（只锁稳定标识符）。

全部 mock，不碰真实窗口/鼠标/OCR；OCR 文本来自 12-08 实机帧。
"""

import inspect
import logging
import sys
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
        ) = self._orig

    def locate(self, logger, hwnd, texts, *, match_mode=None, top_frac=0.45):
        if hwnd and hwnd == self.update_hwnd:
            return self.update_point
        return None

    def scan(self, logger, hwnd):
        if not hwnd:
            return []
        if hwnd == self.shell_hwnd:
            return FIXTURES["shell"]
        if hwnd == self.game_hwnd:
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
            return FIXTURES.get(self.game_stage, FIXTURES["unknown"])
        return []

    def click(self, logger, hwnd, point):
        self.clicks.append((hwnd, point))
        if hwnd == self.update_hwnd:
            self.update_hwnd = 0
        elif hwnd == self.shell_hwnd:
            # 壳里点「闯荡江湖」成功 → 本体窗口出现，进入登录页
            self.game_hwnd = 321
            self.game_stage = "login"
        elif hwnd == self.game_hwnd:
            if self.game_stage in ("login_locked", "start_page_misread", "start_page_with_popup"):
                # 登录后的开始页点「闯荡江湖」→ 进加载页
                self.game_stage = "loading"
                self.loading_frames = 0
            elif self.game_stage == "login" and not self.login_locked:
                self.game_stage = "loading"
                self.loading_frames = 0
            elif self.game_stage == "character_select" and not self.character_locked:
                self.game_stage = "main"
        return True

    def launch(self, logger, path):
        self.launches.append(path)
        self.running[nl.SHELL_PROCESS.lower()] = True
        return True


def run(env, **kwargs):
    env.install()
    orig = (
        nl.CLICK_RETRY_SEC,
        nl.ENTRY_CLICK_LIMIT,
        nl.MAIN_CONFIRM_FRAMES,
        nl.LOGIN_NO_ENTRY_WAIT_SEC,
        nl.SHELL_NO_ENTRY_WAIT_SEC,
        nl.MIN_TIMEOUT_SEC,
    )
    nl.CLICK_RETRY_SEC = 0.0
    nl.ENTRY_CLICK_LIMIT = 3
    nl.MAIN_CONFIRM_FRAMES = 2
    nl.LOGIN_NO_ENTRY_WAIT_SEC = 0.15
    nl.SHELL_NO_ENTRY_WAIT_SEC = 0.2
    nl.MIN_TIMEOUT_SEC = 0.5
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
        "unknown": nl.STAGE_UNKNOWN,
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

    hooks_src = inspect.getsource(AutomationController._run_post_launch_hooks)
    check("控制器引用 nshm_launcher", "nshm_launcher" in hooks_src)
    check("控制器按配置键分发", "post_launch_ensure_main" in hooks_src)
    execute_src = inspect.getsource(AutomationController.execute_task)
    check("execute_task 接入启动后钩子", "_run_post_launch_hooks" in execute_src)

    # 通用名 Launcher.exe 绝不能进按名清理名单（蓝原 12-03 误杀教训）
    joined = repr(app)
    check("默认配置不含按名清理名单",
          "close_flow_processes" not in joined and "window_process_names" not in joined)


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
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
