"""cleanup_by_pid_only：通用名启动器（Launcher.exe）的任务只杀自己的进程（2026-12-12）。

背景：白银之城 / 逆水寒的启动器根 stub 都叫 `Launcher.exe`，蓝原、鸣潮的官方
启动器也叫 `launcher.exe`。控制器有三处会从 `launcher` 的文件名推导出按名杀
（全机通杀），外加 `_launch_normal` 用子串匹配认 PID——一个白银之城任务收尾
会把本机其他游戏的启动器一起杀掉，或把别人的启动器记成本任务的脚本 PID 后
连坐杀整棵树。app 配置 `cleanup_by_pid_only=true`（白银之城、逆水寒档案默认开）后：
只杀本轮亲手拉起、且身份核对得上（PID + 创建时间 + 进程名）的进程及其子树。

节清单：
  [1] 接线：白银之城 / 逆水寒档案开开关；纯默认合并后开关在；未配置的游戏默认关
  [2] 收尾：同名的外部启动器不杀；本轮进程（游戏 / 拉起的 stub）按 PID 杀
  [3] 身份核对：PID 被复用 / 名字不符 / 没登记快照 → 不杀
  [4] 启动前预清理：不按 script_process_name 杀同名启动器；安装目录内的照旧清
  [5] 轮询扫杀：launcher 推导的候选名不杀；显式点名名单照旧生效
  [6] _launch_normal：只认 CreateProcess 返回的 PID，不按子串猜
  [7] 对照：开关关着时旧行为不变（其余游戏不受影响）
  [8] 复现 12-14 逆水寒启动前预清理：蓝原 5 个 launcher.exe 一个都不杀
  [9] 复现 12-15 轮询扫杀：游戏目录里的 Launcher.exe 文件名不拿去全机按名杀

跑法：`.venv\\Scripts\\python.exe tests/suite_pid_only_cleanup_20261212.py`
"""
from __future__ import annotations

import io as _io
import logging
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = _io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES = []


def check(label, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {label}" + ("" if ok else f"  {detail}"))
    if not ok:
        FAILURES.append(label)


# ---------------------------------------------------------------------------
# 夹具：路径全是一眼可辨的假值，进程表/进程对象全是桩，不碰本机真实进程
# ---------------------------------------------------------------------------
OWN_ROOT = r"X:\labs\SilverPalace"
OWN_STUB = OWN_ROOT + r"\Launcher.exe"
GAME_NAME = "SilverPalaceClient-Win64-Shipping.exe"
GAME_EXE = OWN_ROOT + r"\Silver Palace\SilverPalace\Binaries\Win64\\" + GAME_NAME
GAME_PID = 510
STUB_PID = 520
T0 = 1_800_000_000.0  # 任意基准时刻，避免用当前时间造成边界抖动

CONFIG = {
    "type": "normal",
    "launcher": OWN_STUB,
    "launcher_params": [],
    "game": {"process_name": GAME_NAME},
    "initial_wait": 0,
    "cleanup_by_pid_only": True,
}
LEGACY_CONFIG = {k: v for k, v in CONFIG.items() if k != "cleanup_by_pid_only"}

INNOCENTS = (
    # 蓝原官方启动器
    (501, "launcher.exe", r"X:\labs\Azur\1.0.2.2\launcher.exe", T0 + 10),
    # 逆水寒根 stub（大小写不同，按名匹配大小写不敏感）
    (502, "Launcher.exe", r"X:\labs\Nshm\Launcher.exe", T0 + 20),
    # 鸣潮官方启动器主进程
    (503, "launcher_main.exe", r"X:\labs\Wuwa\launcher_main.exe", T0 + 30),
    # 鸣潮的另一个入口名——_launch_normal 的子串匹配会命中它
    (504, "WuwaLauncher.exe", r"X:\labs\Wuwa\WuwaLauncher.exe", T0 + 40),
)
INNOCENT_PIDS = {row[0] for row in INNOCENTS}


class FakeProc:
    """psutil.Process 最小桩（process_iter 路径）：只提供 find_processes /
    snapshot_process 用到的面。"""

    def __init__(self, pid, name, exe, create_time):
        self.pid = pid
        # info 的键与真实 psutil.process_iter(attrs) 返回一致（含 pid）
        self.info = {"pid": pid, "name": name, "exe": exe, "cmdline": [exe], "create_time": create_time}

    def name(self):
        return self.info["name"]

    def exe(self):
        return self.info["exe"]

    def cmdline(self):
        return list(self.info["cmdline"])

    def create_time(self):
        return self.info["create_time"]


class FakeLiveProc:
    """psutil.Process(pid) 桩：身份核对用到的 is_running / status / create_time / name。"""

    def __init__(self, name, create_time, running=True):
        self._name = name
        self._create_time = create_time
        self._running = running

    def is_running(self):
        return self._running

    def status(self):
        return "running"

    def create_time(self):
        return self._create_time

    def name(self):
        return self._name


def innocent_table(extra=()):
    """本机其他游戏正在跑的启动器，加上调用方给的 (pid, name, exe, create_time) 行。"""
    return [FakeProc(*row) for row in (*INNOCENTS, *extra)]


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


_CAPTURE = _Capture()
_LOGGER_NAME = "test.pid_only_cleanup"


def make_ctl():
    from game_auto.runtime import automation_controller as ac

    ctl = ac.AutomationController.__new__(ac.AutomationController)
    logger = logging.getLogger(_LOGGER_NAME)
    if _CAPTURE not in logger.handlers:
        logger.addHandler(_CAPTURE)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    ctl.logger = logger
    ctl.stop_current_task = False
    ctl.watchdog_aborted_task = False
    return ctl


def log_text():
    return "\n".join(_CAPTURE.messages)


def with_stubs(ctl, table, live, fn):
    """psutil 边界打桩后执行 fn，返回被 safe_kill_process 的 PID 列表。

    进程表喂桩、psutil.Process(pid) 查 live 字典、safe_kill_process 只记名——
    find_processes 的名字等值匹配与身份核对都走真实实现。收尾轮询只跑单次
    扫杀（逐秒等待循环不是被测逻辑，空转 4 秒只会拖慢套件）。
    """
    import psutil

    from game_auto.runtime import automation_controller as ac

    killed = []
    # 收尾轮询只跑单次扫杀；窗口枚举会真的去 EnumWindows 桌面，不在被测范围，喂空
    ctl._sweep_post_close_launcher = lambda config, rp=None: ctl._sweep_post_close_launcher_once(config, rp)
    ctl._visible_window_candidates = lambda: []

    def fake_process(pid):
        try:
            return live[pid]
        except KeyError:
            raise psutil.NoSuchProcess(pid) from None

    with patch.object(ac.psutil, "process_iter",
                      side_effect=lambda attrs=None: iter(table)), \
         patch.object(ac.psutil, "Process", side_effect=fake_process), \
         patch.object(ac.ProcessSupervisor, "safe_kill_process",
                      side_effect=lambda pid, timeout=3: killed.append(pid)):
        fn()
    return killed


def game_snapshot():
    from game_auto.runtime.process_supervisor import ProcessSnapshot

    return ProcessSnapshot(pid=GAME_PID, name=GAME_NAME, exe_path=GAME_EXE, create_time=T0 + 100)


def stub_snapshot(create_time=T0 + 200):
    """本轮亲手拉起的根 stub 的身份快照（execute_task 启动后立刻记的那份）。"""
    from game_auto.runtime.process_supervisor import ProcessSnapshot

    return ProcessSnapshot(pid=STUB_PID, name="Launcher.exe", exe_path=OWN_STUB, create_time=create_time)


# ---------------------------------------------------------------------------
# [1] 接线
# ---------------------------------------------------------------------------
def test_wiring():
    print("[1] 接线：白银之城 / 逆水寒档案开 cleanup_by_pid_only，未配置的游戏默认关")
    from game_auto.games.nshm import PROFILE as NSHM_PROFILE
    from game_auto.games.silver_palace import PROFILE
    from game_auto.settings import manager as cm

    ctl = make_ctl()
    check("白银之城 default_app 开了 cleanup_by_pid_only",
          PROFILE.default_app.get("cleanup_by_pid_only") is True,
          PROFILE.default_app.get("cleanup_by_pid_only"))
    check("逆水寒 default_app 开了 cleanup_by_pid_only",
          NSHM_PROFILE.default_app.get("cleanup_by_pid_only") is True,
          NSHM_PROFILE.default_app.get("cleanup_by_pid_only"))
    merged = cm._merge_defaults(cm._default_config(), {})
    check("纯默认配置合并后开关仍在",
          merged["apps"]["SilverPalace"].get("cleanup_by_pid_only") is True
          and merged["apps"]["Nshm"].get("cleanup_by_pid_only") is True)
    # 本机 app_config 的 apps.Nshm 段没写这个键（历史配置）：合并默认模板后必须继承
    merged_local = cm._merge_defaults(cm._default_config(), {
        "apps": {"Nshm": {
            "launcher": r"X:\labs\Nshm\Launcher.exe",
            "script_process_name": "FufuLauncher.exe",
        }},
    })
    check("旧配置没写键也继承 default_app 的开关",
          merged_local["apps"]["Nshm"].get("cleanup_by_pid_only") is True,
          merged_local["apps"]["Nshm"].get("cleanup_by_pid_only"))
    check("未配置的游戏默认走旧行为", ctl._cleanup_by_pid_only({}) is False)
    check("显式 false 仍为关", ctl._cleanup_by_pid_only({"cleanup_by_pid_only": False}) is False)


# ---------------------------------------------------------------------------
# [2] 收尾
# ---------------------------------------------------------------------------
def test_kill_related():
    print("[2] 收尾：同名的外部启动器不杀，本轮进程按 PID 杀")
    ctl = make_ctl()
    live = {GAME_PID: FakeLiveProc(GAME_NAME, T0 + 100)}

    # 2a 根 stub 已退出（真实链路：runas 拉起真启动器后秒退）：只剩游戏可杀
    killed = with_stubs(ctl, innocent_table(), live, lambda: ctl._kill_related_processes(
        CONFIG, STUB_PID, runtime_processes={"game": game_snapshot(), "launched": stub_snapshot()}))
    check("本轮游戏进程按 PID 杀", killed == [GAME_PID], killed)
    check("蓝原 / 逆水寒 / 鸣潮的启动器一个都不杀", not (set(killed) & INNOCENT_PIDS), killed)

    # 2b 根 stub 还活着且身份对得上：连它一起杀
    live[STUB_PID] = FakeLiveProc("Launcher.exe", T0 + 200)
    stub_row = (STUB_PID, "Launcher.exe", OWN_STUB, T0 + 200)
    killed = with_stubs(ctl, innocent_table([stub_row]), live, lambda: ctl._kill_related_processes(
        CONFIG, STUB_PID, runtime_processes={"game": game_snapshot(), "launched": stub_snapshot()}))
    check("本轮拉起的 stub 按 PID 杀", set(killed) == {GAME_PID, STUB_PID}, killed)
    check("2b 外部启动器一个都不杀", not (set(killed) & INNOCENT_PIDS), killed)

    # 2c 启动失败等出口（include_script=False、没登记任何快照）：外部启动器照样不杀
    killed = with_stubs(ctl, innocent_table(), live, lambda: ctl._kill_related_processes(
        CONFIG, None, include_script=False))
    check("没登记快照的收尾口不杀外部启动器", not (set(killed) & INNOCENT_PIDS), killed)


# ---------------------------------------------------------------------------
# [3] 身份核对
# ---------------------------------------------------------------------------
def test_identity():
    print("[3] 身份核对：PID 被复用 / 名字不符 / 没登记快照 → 不杀")
    from game_auto.runtime import automation_controller as ac
    import psutil

    ctl = make_ctl()

    def run(live_proc, snapshot):
        live = {GAME_PID: FakeLiveProc(GAME_NAME, T0 + 100)}
        if live_proc is not None:
            live[STUB_PID] = live_proc
        return with_stubs(ctl, innocent_table(), live, lambda: ctl._kill_related_processes(
            CONFIG, STUB_PID, runtime_processes={"game": game_snapshot(), "launched": snapshot}))

    # 任务跑了半小时，stub 的 PID 已被系统分给别的程序
    reused = FakeLiveProc("someapp.exe", T0 + 900)
    killed = run(reused, stub_snapshot())
    check("PID 被别的程序复用 → 不杀", STUB_PID not in killed, killed)

    # 进程名对不上也不是同一个进程
    renamed = FakeLiveProc("SilverPalaceLauncherCN.exe", T0 + 200)
    killed = run(renamed, stub_snapshot())
    check("创建时间相同但进程名不同 → 不杀", STUB_PID not in killed, killed)

    # 没登记身份快照（启动后没抓到）→ 宁可不杀
    killed = run(FakeLiveProc("Launcher.exe", T0 + 200), None)
    check("没有登记快照 → 不杀", STUB_PID not in killed, killed)

    # 进程名只差大小写仍是同一个（Windows 进程名大小写不敏感）
    killed = run(FakeLiveProc("launcher.exe", T0 + 200), stub_snapshot())
    check("进程名仅大小写不同 → 认", STUB_PID in killed, killed)

    # 单元口径：四种存活进程共用同一份登记值（PID 各异，逐个核对）
    from game_auto.runtime.process_supervisor import ProcessSnapshot
    import psutil

    def snap_for(pid):
        return ProcessSnapshot(pid=pid, name="Launcher.exe", exe_path=OWN_STUB, create_time=T0 + 200)

    live = {
        9001: FakeLiveProc("Launcher.exe", T0 + 201.5),   # 创建时间差 1.5 秒
        9002: FakeLiveProc("Launcher.exe", T0 + 202.5),   # 创建时间差 2.5 秒
        9003: FakeLiveProc("Launcher.exe", T0 + 200, running=False),
        9004: FakeLiveProc("someapp.exe", T0 + 200),
    }
    with patch.object(ac.psutil, "Process", side_effect=lambda pid: live[pid]):
        check("创建时间差 1.5 秒内仍认（留了校时容差）",
              ctl._is_owned_pid_alive(9001, snap_for(9001)) is True)
        check("创建时间差超过 2 秒不认", ctl._is_owned_pid_alive(9002, snap_for(9002)) is False)
        check("进程已退出不认", ctl._is_owned_pid_alive(9003, snap_for(9003)) is False)
        check("进程名不同不认", ctl._is_owned_pid_alive(9004, snap_for(9004)) is False)
    with patch.object(ac.psutil, "Process", side_effect=psutil.NoSuchProcess(9005)):
        check("进程不存在不认", ctl._is_owned_pid_alive(9005, snap_for(9005)) is False)
    with patch.object(ac.psutil, "Process", side_effect=psutil.AccessDenied(9006)):
        check("查询被拒绝不认（不猜）", ctl._is_owned_pid_alive(9006, snap_for(9006)) is False)
    snap = stub_snapshot(T0 + 200)
    check("快照缺失不认", ctl._is_owned_pid_alive(STUB_PID, None) is False)
    check("快照 PID 对不上不认", ctl._is_owned_pid_alive(STUB_PID + 1, snap) is False)
    check("快照没有创建时间不认", ctl._is_owned_pid_alive(STUB_PID, stub_snapshot(0.0)) is False)


# ---------------------------------------------------------------------------
# [4] 启动前预清理
# ---------------------------------------------------------------------------
def test_prelaunch_cleanup():
    print("[4] 启动前预清理：不按 script_process_name 杀同名启动器，安装目录内的照旧清")
    # 路径发现会把 stub 型启动器回写成 script_process_name=Launcher.exe
    config = dict(CONFIG, script_process_name="Launcher.exe")
    monitor = (530, "SilverPalaceMonitorCN.exe",
               OWN_ROOT + r"\1.2.8.2351\SilverPalaceMonitorCN.exe", T0 + 50)

    ctl = make_ctl()
    killed = with_stubs(ctl, innocent_table([monitor]), {}, lambda: ctl._cleanup_stale_script_before_launch(
        config, "白银之城"))
    check("同名外部启动器不杀", not (set(killed) & INNOCENT_PIDS), killed)
    check("本游戏安装目录内的残留进程照旧清", 530 in killed, killed)
    check("日志写明跳过按名清理", "跳过按名清理脚本进程 Launcher.exe" in log_text(), log_text()[-300:])


# ---------------------------------------------------------------------------
# [5] 轮询扫杀 + 显式点名名单
# ---------------------------------------------------------------------------
def test_sweep():
    print("[5] 轮询扫杀：launcher 推导的候选名不杀；显式点名名单照旧生效")
    ctl = make_ctl()

    # 只由 launcher / launcher_options 文件名推导出的候选：整段跳过
    config = dict(CONFIG, launcher_options=[
        {"name": "方案A", "launcher": r"X:\labs\Other\launcher.exe"}])
    killed = with_stubs(ctl, innocent_table(), {}, lambda: ctl._sweep_post_close_launcher_once(config, {}))
    check("launcher / launcher_options 推导的候选名不杀", killed == [], killed)

    # 显式 close_launcher_processes（名字唯一的真启动器）照旧
    real = (540, "SilverPalaceLauncherCN.exe",
            OWN_ROOT + r"\1.2.8.2351\SilverPalaceLauncherCN.exe", T0 + 60)
    config = dict(CONFIG, close_launcher_processes=["SilverPalaceLauncherCN.exe"])
    killed = with_stubs(ctl, innocent_table([real]), {}, lambda: ctl._sweep_post_close_launcher_once(config, {}))
    check("显式点名的进程照旧杀", killed == [540], killed)
    check("显式点名也不连坐同名外部启动器", not (set(killed) & INNOCENT_PIDS), killed)

    # 显式 cleanup_processes（任务各杀点）照旧
    config = dict(CONFIG, cleanup_processes=["SilverPalaceLauncherCN.exe"])
    killed = with_stubs(ctl, innocent_table([real]), {}, lambda: ctl._kill_related_processes(
        config, None, include_script=False))
    check("cleanup_processes 在收尾口照旧生效", 540 in killed, killed)
    check("cleanup_processes 也不连坐外部启动器", not (set(killed) & INNOCENT_PIDS), killed)


# ---------------------------------------------------------------------------
# [6] _launch_normal
# ---------------------------------------------------------------------------
def test_launch_normal():
    print("[6] _launch_normal：只认 CreateProcess 返回的 PID，不按子串猜")
    from game_auto.runtime import automation_controller as ac

    ctl = make_ctl()
    name_lookups = []

    def record_lookup(name, cmd_pattern=None, exact_name=False):
        name_lookups.append(name)
        # 旧口径会认下的"最新同名进程"：这里给蓝原的启动器
        return FakeProc(501, "launcher.exe", r"X:\labs\Azur\1.0.2.2\launcher.exe", T0 + 10)

    def launch(config, snapshot):
        with patch.object(ac.subprocess, "Popen", side_effect=lambda argv, **kw: SimpleNamespace(pid=STUB_PID)), \
             patch.object(ac.ProcessSupervisor, "snapshot_pid", staticmethod(lambda pid: snapshot)), \
             patch.object(ac.ProcessSupervisor, "find_process", staticmethod(record_lookup)):
            return ctl._launch_normal(config, "normal", launch_started_at=time.time(), game_display="白银之城")

    ok, pid = launch(CONFIG, stub_snapshot())
    check("PID-only：返回 CreateProcess 的 PID", ok is True and pid == STUB_PID, (ok, pid))
    check("PID-only：_start_launcher 记下的 PID 一致", getattr(ctl, "_last_launch_pid", None) == STUB_PID)
    check("PID-only：不按名/子串查找进程", name_lookups == [], name_lookups)

    # stub 拉起后已退出：PID 仍是它（收尾靠身份核对决定不杀），不会转去认别人
    name_lookups.clear()
    ok, pid = launch(CONFIG, None)
    check("stub 已退出：PID 不变、不去认领别的进程",
          ok is True and pid == STUB_PID and name_lookups == [], (ok, pid, name_lookups))
    check("日志写明拉起后已退出", "拉起后已退出" in log_text())

    # 对照：开关关着时走旧的子串匹配——会把蓝原的启动器认成本任务脚本
    name_lookups.clear()
    ok, pid = launch(LEGACY_CONFIG, stub_snapshot())
    check("旧行为不变：仍按 launcher 文件名查找", ok is True and pid == 501, (ok, pid))
    check("旧行为的查找名就是 launcher 文件名", name_lookups == ["Launcher.exe"], name_lookups)

    # .lnk / 网址走 ShellExecuteW 拿不到 PID：不猜
    lnk_config = dict(CONFIG, launcher=OWN_ROOT + r"\白银之城.lnk")
    name_lookups.clear()
    with patch.object(ac, "_shell_execute", lambda *a, **k: 42):
        ok, pid = ctl._launch_normal(lnk_config, "normal", launch_started_at=time.time(), game_display="白银之城")
    check("拿不到 PID 时启动仍算成功、但不认领进程", ok is True and pid is None, (ok, pid))
    check("拿不到 PID 时不按名猜", name_lookups == [], name_lookups)
    check("拿不到 PID 时日志给出可行动提示", "拿不到 PID" in log_text())

    # 每次启动都重新登记：上一次 CreateProcess 拿到的 PID 不能沿用给 shell 通道
    ok, _ = launch(CONFIG, stub_snapshot())
    check("CreateProcess 成功后记下 PID（前置）", getattr(ctl, "_last_launch_pid", None) == STUB_PID)
    with patch.object(ac, "_shell_execute", lambda *a, **k: 42):
        ok, _ = ctl._launch_normal(lnk_config, "normal", launch_started_at=time.time(), game_display="白银之城")
    check("改走 ShellExecuteW 后不沿用上一次的 PID",
          ok is True and getattr(ctl, "_last_launch_pid", None) is None, ok)

    # 启动失败同样不沿用
    ok, _ = launch(CONFIG, stub_snapshot())
    with patch.object(ac, "_shell_execute", lambda *a, **k: 5):
        ok, pid = ctl._launch_normal(lnk_config, "normal", launch_started_at=time.time(), game_display="白银之城")
    check("启动失败后 PID 被清空",
          ok is False and pid is None and getattr(ctl, "_last_launch_pid", None) is None, (ok, pid))


# ---------------------------------------------------------------------------
# [7] 对照
# ---------------------------------------------------------------------------
def test_legacy_unchanged():
    print("[7] 对照：开关关着时旧行为不变")
    ctl = make_ctl()
    live = {GAME_PID: FakeLiveProc(GAME_NAME, T0 + 100)}

    killed = with_stubs(ctl, innocent_table(), live, lambda: ctl._kill_related_processes(
        LEGACY_CONFIG, None, runtime_processes={"game": game_snapshot()}))
    check("旧行为：游戏进程照杀", GAME_PID in killed, killed)
    check("旧行为：同名 launcher.exe 仍按名杀（大小写不敏感）", {501, 502} <= set(killed), killed)
    check("旧行为：不同名的启动器不受影响", not ({503, 504} & set(killed)), killed)

    config = dict(LEGACY_CONFIG, script_process_name="Launcher.exe")
    killed = with_stubs(ctl, innocent_table(), {}, lambda: ctl._cleanup_stale_script_before_launch(
        config, "白银之城"))
    check("旧行为：预清理仍按 script_process_name 杀", {501, 502} <= set(killed), killed)

    killed = with_stubs(ctl, innocent_table(), {}, lambda: ctl._sweep_post_close_launcher_once(
        LEGACY_CONFIG, {}))
    check("旧行为：轮询扫杀仍按 launcher 文件名杀最新同名进程", killed == [502], killed)


# ---------------------------------------------------------------------------
# [8] 2026-12-14 逆水寒启动前预清理误杀蓝原启动器现场复现
# ---------------------------------------------------------------------------
def test_nshm_prelaunch_incident():
    print("[8] 复现 12-14 逆水寒启动前预清理：蓝原 5 个 launcher.exe 一个都不杀")
    from game_auto.games.nshm import PROFILE as NSHM_PROFILE

    azur = [
        (1376, "launcher.exe", r"X:\labs\Azur\1.0.2.2\launcher.exe", T0 + 1),
        (11796, "launcher.exe", r"X:\labs\Azur\1.0.2.2\launcher.exe", T0 + 2),
        (13140, "launcher.exe", r"X:\labs\Azur\1.0.2.2\launcher.exe", T0 + 3),
        (26456, "launcher.exe", r"X:\labs\Azur\1.0.2.2\launcher.exe", T0 + 4),
        (36888, "launcher.exe", r"X:\labs\Azur\1.0.2.2\launcher.exe", T0 + 5),
    ]
    azur_pids = {row[0] for row in azur}
    own_residual = (530, "NshmUpdater.exe", r"X:\labs\Nshm\NshmUpdater.exe", T0 + 6)
    # 本机 apps.Nshm 的真实形态：launcher 是 Launcher.exe、script_process_name 被路径
    # 发现回写成 FufuLauncher.exe（都不是本轮进程）
    config = {
        **NSHM_PROFILE.default_app,
        "launcher": r"X:\labs\Nshm\Launcher.exe",
        "script_process_name": "FufuLauncher.exe",
    }
    ctl = make_ctl()
    killed = with_stubs(ctl, innocent_table([*azur, own_residual]), {},
                        lambda: ctl._cleanup_stale_script_before_launch(config, "逆水寒手游"))
    check("蓝原 5 个 launcher.exe 一个都不杀", not (set(killed) & azur_pids), killed)
    check("本游戏安装目录内的残留进程照旧清", 530 in killed, killed)
    check("日志写明跳过按名清理脚本进程",
          "跳过按名清理脚本进程 FufuLauncher.exe" in log_text(), log_text()[-300:])

    # 收尾口同样不按 Launcher.exe 通杀，只按独占游戏进程名杀 nshm.exe
    nshm_game = (600, "nshm.exe", r"X:\labs\Nshm\game\nshm.exe", T0 + 7)
    from game_auto.runtime.process_supervisor import ProcessSnapshot
    game_snap = ProcessSnapshot(pid=600, name="nshm.exe",
                                exe_path=r"X:\labs\Nshm\game\nshm.exe", create_time=T0 + 7)
    ctl2 = make_ctl()
    killed = with_stubs(ctl2, innocent_table([*azur, nshm_game]), {600: FakeLiveProc("nshm.exe", T0 + 7)},
                        lambda: ctl2._kill_related_processes(
                            config, None, runtime_processes={"game": game_snap}))
    check("逆水寒收尾只杀 nshm.exe", 600 in killed, killed)
    check("收尾也不连坐蓝原启动器", not (set(killed) & azur_pids), killed)


# ---------------------------------------------------------------------------
# [9] 2026-12-15 轮询扫杀误杀同名 launcher.exe 现场复现
# ---------------------------------------------------------------------------
def test_nshm_game_dir_sweep_incident():
    print("[9] 复现 12-15 轮询扫杀：游戏目录里的 Launcher.exe 文件名不拿去全机按名杀")
    from game_auto.games.nshm import PROFILE as NSHM_PROFILE
    from game_auto.runtime import automation_controller as ac

    game_dir = r"X:\labs\Nshm\game"
    config = {
        **NSHM_PROFILE.default_app,
        "launcher": r"X:\labs\Nshm\Launcher.exe",
        "game": {"process_name": "nshm.exe", "exe_path": game_dir + r"\nshm.exe"},
        "script_process_name": "FufuLauncher.exe",
    }
    # 游戏目录内真实的 Launcher.exe（逆水寒 game\Launcher.exe）——本游戏目录范围内照清
    own_dir_launcher = (560, "Launcher.exe", game_dir + r"\Launcher.exe", T0 + 8)

    ctl = make_ctl()
    real_isdir = os.path.isdir

    def fake_isdir(p):
        if str(p).lower() == game_dir.lower():
            return True
        return real_isdir(p)

    # 目录扫描返回 Launcher.exe（本机逆水寒 game 目录里确有同名文件）：旧实现把它加进
    # 候选名后全机按名查杀，12-15 实跑把 .temp 里的同名 launcher.exe 一起误杀
    with patch.object(ac.os.path, "isdir", side_effect=fake_isdir), \
         patch.object(ac.os, "listdir", return_value=["Launcher.exe", "nshm.exe", "UnityPlayer.dll"]):
        killed = with_stubs(ctl, innocent_table([own_dir_launcher]), {},
                            lambda: ctl._sweep_post_close_launcher_once(config, {}))
    check("目录里扫出的 Launcher.exe 不按名连坐外部同名进程",
          not (set(killed) & INNOCENT_PIDS), killed)
    check("exe 确实在游戏目录内的 Launcher.exe 照旧清", killed == [560], killed)

    # 收尾口（_kill_related_processes → 扫杀）同样不连坐
    ctl2 = make_ctl()
    with patch.object(ac.os.path, "isdir", side_effect=fake_isdir), \
         patch.object(ac.os, "listdir", return_value=["Launcher.exe", "nshm.exe"]):
        killed = with_stubs(ctl2, innocent_table([own_dir_launcher]), {},
                            lambda: ctl2._kill_related_processes(config, None, include_script=False))
    check("收尾口扫杀也不连坐外部同名 launcher.exe",
          not (set(killed) & INNOCENT_PIDS), killed)
    check("收尾口仍清游戏目录内的 Launcher.exe", 560 in killed, killed)


def main():
    _CAPTURE.messages.clear()
    test_wiring()
    test_kill_related()
    test_identity()
    test_prelaunch_cleanup()
    test_sweep()
    test_launch_normal()
    test_legacy_unchanged()
    test_nshm_prelaunch_incident()
    test_nshm_game_dir_sweep_incident()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
