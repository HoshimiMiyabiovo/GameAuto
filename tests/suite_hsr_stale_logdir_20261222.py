"""2026-12-22 崩铁误判失败 + 白银之城残留窗口回归。

**事故背景**：用户问「崩铁取证为什么能看到白银之城」。查 12-22 当天日志与取证帧，
两条独立根因：

1. **崩铁「无本次报告」是误判**：三月七 12-19 升级 v2026.12.16 后把设置/记录搬进
   userdata/，日志目录从 <根>/logs 迁到 <根>/userdata/logs（旧目录整个消失）。
   app_config 里缓存的 log_dir 指向已不存在的目录 → 日报解析器找不到当天日志 →
   监控判「游戏退出但脚本没交作业」→ 实际当天日常全部跑完（12:11:45~12:17:30
   三月七脚本 run json 里 redemption/activity/power/reward/daily 五项全 success）。
   该监控键此前不在 discovery.MONITOR_CONFIG_KEYS 里 → 发现层从不修它的 log_dir。

2. **白银之城残留客户端霸占前台**：一条龙跑完后 close_game=False 按设计留着游戏
   （跑完停在主世界），但 GameAuto 自己经启动器拉起的客户端（PID 18868）一直全屏
   占前台到 12:32 → 崩铁 12:17:53 的整屏取证拍到的就是白银之城的画面。

本套件锁住：
  A. 三月七路径解析：根目录识别 + userdata/logs 优先 / logs 兜底 + 环境变量覆盖
  B. 崩铁日报解析：配置路径失效时自愈到实时定位的目录（缓存优先、失效即自愈）
  C. discovery 认识 starrail_daily_log_monitor（路径失效能被自动发现修回）
  D. 收尾按归属处理游戏客户端：本轮 GameAuto 拉起的**一条龙打完就关**、用户自己
     开着的实例不动、归属未知才退回最小化；认领按 PID + 进程名 + 创建时间核对

跑法：.venv\\Scripts\\python.exe tests\\suite_hsr_stale_logdir_20261222.py
"""

import logging
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()

# pywin32 引导：受管解释器（非 venv）跑本套件时，win32 包不在 site-packages 根
# 且 DLL 在 pywin32_system32，需显式挂路径与 DLL 目录，否则 import win32gui 失败。
_SITE = PROJECT_ROOT / ".venv" / "Lib" / "site-packages"
if _SITE.is_dir():
    for _sub in ("", "win32", "win32/lib"):
        _p = _SITE / _sub if _sub else _SITE
        if _p.is_dir() and str(_p) not in sys.path:
            sys.path.insert(0, str(_p))
    _dll = _SITE / "pywin32_system32"
    if _dll.is_dir():
        try:
            os.add_dll_directory(str(_dll))
        except (AttributeError, OSError):
            pass

from game_auto.runtime import automation_controller as ac  # noqa: E402
from game_auto.runtime.process_supervisor import ProcessSnapshot  # noqa: E402
from game_auto.services import march7th_paths as mp  # noqa: E402
from game_auto.services import starrail_daily_parser as sp  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("hsr_stale_logdir_test")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


def _make_root(base: Path, *, new_layout: bool, legacy: bool = False) -> Path:
    """造一个三月七安装根：new_layout=userdata/logs，legacy=根目录 logs。"""
    root = base / "March7thAssistant_v2.2.0.3_full"
    logs = root / "userdata" / "logs" if new_layout else root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "2026-12-22.log").write_text("", encoding="utf-8")
    if legacy:
        (root / "logs").mkdir(parents=True, exist_ok=True)
        (root / "logs" / "2026-12-22.log").write_text("", encoding="utf-8")
    (root / "March7th Assistant.exe").write_text("", encoding="utf-8")
    return root


def test_march7th_paths():
    print("[1] 三月七路径解析", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = _make_root(base, new_layout=True)

        # 环境变量优先：显式指定安装根
        os.environ[mp.ROOT_ENV_VAR] = str(root)
        try:
            check("环境变量解析出安装根", mp.resolve_root() == root, mp.resolve_root())
            check("userdata/logs 优先", mp.resolve_log_dir() == root / "userdata" / "logs",
                  mp.resolve_log_dir())
        finally:
            os.environ.pop(mp.ROOT_ENV_VAR, None)

        # 新布局 + 旧布局并存 → 取新的 userdata/logs
        root2 = _make_root(base / "b2", new_layout=True, legacy=True)
        os.environ[mp.ROOT_ENV_VAR] = str(root2)
        try:
            check("新旧并存时取 userdata/logs",
                  mp.resolve_log_dir() == root2 / "userdata" / "logs", mp.resolve_log_dir())
        finally:
            os.environ.pop(mp.ROOT_ENV_VAR, None)

        # 只有旧布局 → 兜底 logs
        root3 = base / "legacy_only"
        (root3 / "logs").mkdir(parents=True, exist_ok=True)
        (root3 / "logs" / "2026-12-22.log").write_text("", encoding="utf-8")
        os.environ[mp.ROOT_ENV_VAR] = str(root3)
        try:
            check("仅旧布局时兜底 logs", mp.resolve_log_dir() == root3 / "logs",
                  mp.resolve_log_dir())
        finally:
            os.environ.pop(mp.ROOT_ENV_VAR, None)

        # 根目录不存在 → 返回 None，不抛
        os.environ[mp.ROOT_ENV_VAR] = str(base / "nope")
        try:
            check("根不存在时返回 None", mp.resolve_log_dir() is None, mp.resolve_log_dir())
        finally:
            os.environ.pop(mp.ROOT_ENV_VAR, None)


def test_parser_self_heal():
    print("[2] 崩铁日报解析自愈", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = _make_root(base, new_layout=True)
        good = root / "userdata" / "logs"

        # 配置里的路径失效（指向不存在的目录）→ 应自愈到实时定位的目录
        stale = base / "gone" / "logs"
        with patch.object(sp, "_configured_log_dir", lambda: stale), patch.object(
                mp, "resolve_log_dir", lambda: good):
            resolved = sp._starrail_log_dir()
        check("配置路径失效时自愈", resolved == good, resolved)

        # 配置里的路径仍有效 → 优先用配置值（不改动用户显式配置）
        with patch.object(sp, "_configured_log_dir", lambda: good), patch.object(
                mp, "resolve_log_dir", lambda: base / "should_not_be_used"):
            resolved = sp._starrail_log_dir()
        check("配置路径有效时优先配置", resolved == good, resolved)

        # 两处都定位不到 → 回退配置值（让上层按"没有日志"如实处理，不抛）
        with patch.object(sp, "_configured_log_dir", lambda: stale), patch.object(
                mp, "resolve_log_dir", lambda: None):
            resolved = sp._starrail_log_dir()
        check("都定位不到时回退配置值", resolved == stale, resolved)


def test_discovery_knows_monitor():
    print("[3] discovery 认识崩铁监控键", flush=True)
    from game_auto.settings import discovery as disc

    check("starrail_daily_log_monitor 在 MONITOR_CONFIG_KEYS 里",
          "starrail_daily_log_monitor" in disc.MONITOR_CONFIG_KEYS,
          list(disc.MONITOR_CONFIG_KEYS))

    # 崩铁档案的监控配置带 file_pattern：防止发现层按名搜索时命中三月七
    # 自带的 3rdparty/Auto_Simulated_Universe/logs（游戏本体日志，非脚本日志）
    from game_auto.games.honkai_sr import PROFILE

    mon = (PROFILE.default_app or {}).get("starrail_daily_log_monitor") or {}
    check("崩铁档案带 file_pattern", bool(mon.get("file_pattern")), mon)


def _new_controller():
    ctl = ac.AutomationController.__new__(ac.AutomationController)
    ctl.logger = LOGGER
    return ctl


def test_minimize_leftover_window():
    print("[4] 残留游戏窗口最小化", flush=True)
    ctl = ac.AutomationController.__new__(ac.AutomationController)
    ctl.logger = LOGGER
    cfg = {"game": {"process_name": "SilverPalaceClient-Win64-Shipping.exe"}}
    alive = ProcessSnapshot(
        pid=os.getpid(), name="SilverPalaceClient-Win64-Shipping.exe",
        exe_path=r"D:\x\SilverPalaceClient-Win64-Shipping.exe",
        create_time=0.0, cmdline=[])
    dead = ProcessSnapshot(
        pid=999999, name="SilverPalaceClient-Win64-Shipping.exe",
        exe_path=r"D:\x\SilverPalaceClient-Win64-Shipping.exe",
        create_time=0.0, cmdline=[])

    check("无快照不动任何窗口",
          ctl._minimize_leftover_game_window(cfg, {}) == 0)
    check("配置无游戏名不动",
          ctl._minimize_leftover_game_window({}, {"game": alive}) == 0)
    check("死进程不动（PID 已被回收）",
          ctl._minimize_leftover_game_window(cfg, {"game": dead}) == 0)

    # 进程活着且进程名对得上 → 允许最小化（窗口枚举在无 GUI 环境下返回 0 个窗口，
    # 因此这里只断言"没有误伤"，不要求真的最小化成功）
    ctl._visible_window_candidates = lambda: []
    check("活进程走最小化路径（无窗口时不报错）",
          ctl._minimize_leftover_game_window(cfg, {"game": alive}) == 0)


def test_settle_leftover_game_window():
    print("[5] 收尾按归属决定关闭 / 不动 / 最小化", flush=True)
    ctl = _new_controller()
    cfg = {"game": {"process_name": "SilverPalaceClient-Win64-Shipping.exe"}}
    snap = ProcessSnapshot(
        pid=os.getpid(), name="SilverPalaceClient-Win64-Shipping.exe",
        exe_path=r"D:\x\SilverPalaceClient-Win64-Shipping.exe",
        cmdline="", create_time=0.0)

    calls = {"close": 0, "min": 0}

    def _close(_cfg, _snap):
        calls["close"] += 1
        return True

    def _minimize(_cfg, _rp=None):
        calls["min"] += 1
        return 0

    ctl._close_owned_game_client = _close
    ctl._minimize_leftover_game_window = _minimize

    ctl._settle_leftover_game_window(cfg, {"game": snap, "game_owned": True})
    check("本轮拉起的 → 关闭（一条龙打完就关）", calls == {"close": 1, "min": 0}, calls)

    calls.update(close=0, min=0)
    ctl._settle_leftover_game_window(cfg, {"game": snap, "game_owned": False})
    check("用户自己开着的实例 → 不动", calls == {"close": 0, "min": 0}, calls)

    calls.update(close=0, min=0)
    ctl._settle_leftover_game_window(cfg, {"game": snap, "game_owned": None})
    check("归属未知 → 退回最小化", calls == {"close": 0, "min": 1}, calls)

    calls.update(close=0, min=0)
    ctl._settle_leftover_game_window(cfg, {"game": snap})
    check("旧调用没有归属键 → 退回最小化", calls == {"close": 0, "min": 1}, calls)

    calls.update(close=0, min=0)
    ctl._close_owned_game_client = lambda _cfg, _snap: False
    ctl._settle_leftover_game_window(cfg, {"game": snap, "game_owned": True})
    check("关闭失败 → 退回最小化", calls == {"close": 0, "min": 1}, calls)

    calls.update(close=0, min=0)
    ctl._close_owned_game_client = _close
    ctl._settle_leftover_game_window(cfg, {})
    check("没有游戏快照 → 什么都不做", calls == {"close": 0, "min": 0}, calls)


def test_close_owned_client_real():
    print("[6] 真进程关闭：认领核对 + 实际终止", flush=True)
    import subprocess

    import psutil

    ctl = _new_controller()
    cfg = {"game": {"process_name": "placeholder.exe"}}
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        snap = ProcessSnapshot(
            pid=child.pid, name=psutil.Process(child.pid).name(),
            exe_path="", cmdline="", create_time=psutil.Process(child.pid).create_time())
        real_name = snap.name
        ctl._configured_game_process_name = lambda _cfg: real_name
        ok = ctl._close_owned_game_client(cfg, snap)
        check("本轮拉起的真进程被关闭", ok is True, ok)
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        check("进程确已退出", child.poll() is not None, child.pid)

        # 进程名对不上（PID 被系统回收给别的程序）→ 绝不动手
        child2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        try:
            snap2 = ProcessSnapshot(
                pid=child2.pid, name=psutil.Process(child2.pid).name(),
                exe_path="", cmdline="", create_time=psutil.Process(child2.pid).create_time())
            ctl._configured_game_process_name = lambda _cfg: "SilverPalaceClient-Win64-Shipping.exe"
            check("进程名对不上 → 不关闭", ctl._close_owned_game_client(cfg, snap2) is False)
            check("对不上的进程仍活着", child2.poll() is None, child2.pid)
        finally:
            if child2.poll() is None:
                child2.kill()

        # 快照进程已经自己退了 → 视为已关闭（收尾不再最小化）
        ctl._configured_game_process_name = lambda _cfg: real_name
        gone = ProcessSnapshot(pid=child.pid, name=real_name, exe_path="", cmdline="", create_time=0.0)
        check("快照进程已退出 → 视为已关闭", ctl._close_owned_game_client(cfg, gone) is True)

        # 配置里没有游戏进程名 → 不猜，返回 False
        ctl._configured_game_process_name = lambda _cfg: ""
        check("没有配置游戏进程名 → 不关闭", ctl._close_owned_game_client(cfg, snap) is False)
    finally:
        if child.poll() is None:
            child.kill()


def test_cleanup_wiring():
    print("[7] 收尾接线（源码断言）", flush=True)
    ctrl_dir = PROJECT_ROOT / "src" / "game_auto" / "runtime" / "controller"
    src = "\n".join(
        (ctrl_dir / name).read_text(encoding="utf-8")
        for name in ("cleanup.py", "module_mode.py")
    )
    settle = src.find("_settle_leftover_game_window(config, runtime_processes)")
    check("_kill_related_processes 在 include_game=False 时走 _settle_leftover_game_window",
          settle > 0)
    check("_ensure_game_running_for_module 记下拉起归属",
          "self._module_game_launch_owned = True" in src)
    check("_monitor_module_task 把归属带进 runtime_processes",
          'runtime_processes["game_owned"]' in src)
    sweep = src.find("self._sweep_post_close_launcher(config, runtime_processes)", settle)
    check("先关客户端、后扫杀残留启动器", settle > 0 and sweep > settle, (settle, sweep))


def main():
    test_march7th_paths()
    test_parser_self_heal()
    test_discovery_knows_monitor()
    test_minimize_leftover_window()
    test_settle_leftover_game_window()
    test_close_owned_client_real()
    test_cleanup_wiring()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项 -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
