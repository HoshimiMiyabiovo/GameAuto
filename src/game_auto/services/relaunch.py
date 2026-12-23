"""Agent 受控重启的进程重建辅助（不依赖 PySide6 / FastAPI）。

为什么不用 ``importlib.reload``：GUI 是长驻进程，registry/bridge/controller 等对象
只构造一次，@Slot 与 QML 绑定也早已注册；reload 只重跑模块顶层，旧实例/旧枚举/
旧异常与线程中正在执行的旧函数都会留在原地。代码变更必须换进程，配置类数据
（flow_configs / app_config）则在各自读取边界重新读盘即可。

数据流：
1. 旧进程（UiBridge 主线程）调用 ``spawn_relaunch_process()`` 以
   ``sys.executable -m game_auto.app.gui`` 拉起新进程；环境变量
   ``GAMEAUTO_RELAUNCH_LOCK_WAIT_SEC`` 通知新进程启动时轮询等待实例锁，
   ``PYTHONPATH`` 补上当前仓库 src，argv / cwd / 提权令牌全部继承。
2. 新进程在 ``app/gui.py`` 启动边界通过 ``relaunch_lock_wait_seconds()`` 读取等待
   时长并调用 ``acquire_instance_lock(wait_timeout=...)``；拿到锁才继续启动，
   超时只记日志退出（不弹 MessageBox），不做自动重启循环。
3. 旧进程随后走 GUI 正常退出清理，日志落盘后才释放实例锁，最后 os._exit。
4. 调用方（CLI/MCP/直接 HTTP）收到 reload 响应后重新读 ``agent-runtime.json``，
   等 pid/token 变化且新网关 ``/v1/health`` 可用；不要复用旧 token。

不变量：本模块不持久化“待重启”标记，不自动重试拉起；同一时刻只接受一次请求
（由 host/bridge 的内存标志保证）。
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

# 新进程启动时等待旧进程释放实例锁的环境变量；只有受控重启拉起的子进程才带。
RELAUNCH_LOCK_WAIT_ENV = "GAMEAUTO_RELAUNCH_LOCK_WAIT_SEC"
# 记录拉起方的旧 PID，仅用于启动日志诊断，不参与判定。
RELAUNCH_SOURCE_PID_ENV = "GAMEAUTO_RELAUNCH_SOURCE_PID"

DEFAULT_LOCK_WAIT_SEC = 45.0
# 旧进程退出清理里最久的一段是等日报邮件线程（最多 150s）；那种情况下拉起时
# 会把等锁上限放宽到 180s，避免新进程 45s 先超时退出、旧进程随后退出导致无 GUI。
MAX_LOCK_WAIT_SEC = 180.0
# 受控重启从 HTTP 响应返回是异步的：桥在主线程收到事件后先等这段短延迟，
# 让调用方拿到 {ok:true, reloading:true} 再拉起新进程/退出。
RELAUNCH_DELAY_MS = 500
# force=true 时轮询旧批次是否已到安全停止点。
RELAUNCH_STOP_POLL_MS = 200
# force=true 等待旧批次到安全点的上限；超时取消本次重启并置 _agent_reload_failed，
# 避免任务卡死不响应 stopAutomation 时服务端永久停在“重启处理中”（409 死局）。
RELAUNCH_STOP_TIMEOUT_SEC = 120.0


def _repo_src_dir() -> Path:
    """当前包所在仓库的 src 目录（src/game_auto/services/relaunch.py → src）。"""
    return Path(__file__).resolve().parents[2]


def relaunch_lock_wait_seconds(env: Optional[Mapping[str, str]] = None) -> float:
    """读取启动等锁时长；未设置/非法/非正数返回 0（普通启动行为不变）。"""
    source = os.environ if env is None else env
    raw = source.get(RELAUNCH_LOCK_WAIT_ENV)
    if raw is None:
        return 0.0
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value) or value <= 0:
        return 0.0
    return min(value, MAX_LOCK_WAIT_SEC)


def relaunch_source_pid(env: Optional[Mapping[str, str]] = None) -> Optional[int]:
    """读取拉起方 PID；缺失或损坏返回 None（只用于日志）。"""
    source = os.environ if env is None else env
    raw = source.get(RELAUNCH_SOURCE_PID_ENV)
    if raw is None:
        return None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def build_relaunch_command(
    executable: Optional[str] = None,
    argv: Optional[List[str]] = None,
) -> List[str]:
    """重建启动命令：同一解释器 + ``-m game_auto.app.gui`` + 原样透传 GUI 参数。"""
    exe = str(executable or sys.executable)
    extra = list(sys.argv[1:] if argv is None else argv)
    return [exe, "-m", "game_auto.app.gui", *[str(arg) for arg in extra]]


def build_relaunch_env(
    wait_sec: float = DEFAULT_LOCK_WAIT_SEC,
    *,
    source_pid: Optional[int] = None,
    base_env: Optional[Mapping[str, str]] = None,
    src_dir: Optional[Any] = None,
) -> Dict[str, str]:
    """构造子进程环境：保留原环境与 argv 语义，补等锁变量和仓库 src 的 PYTHONPATH。

    PYTHONPATH 把当前 src 放到最前并去重，避免旧 shell 里指向别的 checkout 抢先命中。
    """
    env = dict(os.environ if base_env is None else base_env)
    try:
        wait_value = float(wait_sec)
    except (TypeError, ValueError):
        wait_value = DEFAULT_LOCK_WAIT_SEC
    env[RELAUNCH_LOCK_WAIT_ENV] = f"{wait_value:g}"
    env[RELAUNCH_SOURCE_PID_ENV] = str(int(source_pid if source_pid is not None else os.getpid()))
    src = str(Path(src_dir) if src_dir is not None else _repo_src_dir())
    existing = env.get("PYTHONPATH", "")
    parts = [p for p in str(existing).split(os.pathsep) if p]
    norm_src = os.path.normcase(os.path.abspath(src))
    kept = [p for p in parts if os.path.normcase(os.path.abspath(p)) != norm_src]
    env["PYTHONPATH"] = os.pathsep.join([src, *kept]) if kept else src
    return env


def spawn_relaunch_process(
    *,
    wait_sec: float = DEFAULT_LOCK_WAIT_SEC,
    popen: Any = None,
    cwd: Optional[str] = None,
    executable: Optional[str] = None,
    argv: Optional[List[str]] = None,
    base_env: Optional[Mapping[str, str]] = None,
) -> subprocess.Popen:
    """拉起等待实例锁的新 GUI 进程；返回 Popen。

    不提权、不经过 shell：旧进程若是管理员，子进程继承提权令牌；普通权限则仍是
    普通权限（runas 只在非管理员切管理员时使用，这里不需要）。参数可注入便于回归
    测试不真正启动 GUI。
    """
    cmd = build_relaunch_command(executable=executable, argv=argv)
    env = build_relaunch_env(wait_sec=wait_sec, base_env=base_env)
    run_cwd = str(cwd if cwd is not None else os.getcwd())
    kwargs: Dict[str, Any] = {
        "cwd": run_cwd,
        "env": env,
        "close_fds": True,
        "shell": False,
        "stdin": subprocess.DEVNULL,
    }
    if os.name == "nt":
        # 独立进程组，避免旧进程退出时的控制台 Ctrl+C 波及新 GUI；不设
        # DETACHED_PROCESS/CREATE_NO_WINDOW，保留控制台输出便于看启动/等锁超时日志。
        kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    factory = popen if popen is not None else subprocess.Popen
    return factory(cmd, **kwargs)
