"""Client for the headless ok-ww module runner.

The runner lives in ``tools/okww_module/runner.py`` and is executed with the
Python interpreter bundled inside the ok-ww installation.  This module owns the
process lifecycle and the loopback JSON-lines control channel.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from ..settings.paths import DATA_DIR, LOG_DIR, TOOLS_DIR


def _sleep(seconds: float, stop_check=None) -> bool:
    """可中断等待（统一契约）：True=完整睡完，False=期间收到停止请求。

    唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 +
    续任务心跳）。保留模块级别名是为了套件 `patch.object(模块, "_sleep", ...)` 生效。
    """
    from .foreground_flow_runner import _sleep_interruptible

    return _sleep_interruptible(seconds, stop_check)

# 走 GameAutomation 这个根 logger 才能落进 logs/auto_runner.log；本模块原先
# 只在诊断字符串里回传错误，进程收尾/回调阶段的异常完全无日志（2026-12 审计）。
_LOGGER = logging.getLogger("GameAutomation")


class OkwwModuleError(RuntimeError):
    """Raised when the ok-ww runner cannot start or a command fails."""


@dataclass
class ModuleTaskResult:
    task: str
    success: bool
    stopped: bool = False
    error: str = ""
    duration: float = 0.0
    saw_running: bool = False
    info: Dict[str, Any] = field(default_factory=dict)
    persona: Dict[str, Any] = field(default_factory=dict)


@dataclass
class OkwwModulePaths:
    python_exe: Path
    runtime_root: Path
    runner_path: Path
    persona_config: Optional[Path]
    log_path: Path
    ready_path: Path
    runtime_name: str = "ok-ww"
    extra_env: Dict[str, str] = field(default_factory=dict)


def _as_module_config(app_config: Dict[str, Any]) -> Dict[str, Any]:
    raw = app_config.get("module_mode")
    if isinstance(raw, dict):
        return dict(raw)
    if raw is True:
        return {"enabled": True}
    return {}


def _find_app_dir(install_root: Path) -> Path:
    direct = install_root / "data" / "apps" / "ok-ww"
    if (direct / "python" / "python.exe").is_file():
        return direct
    apps_dir = install_root / "data" / "apps"
    if apps_dir.is_dir():
        for child in apps_dir.iterdir():
            if (child / "python" / "python.exe").is_file():
                return child
    return direct


def _resolve_paths(app_config: Dict[str, Any], module_cfg: Dict[str, Any]) -> OkwwModulePaths:
    discovery = app_config.get("_discovery")
    discovery = discovery if isinstance(discovery, dict) else {}
    script_exe = str(
        module_cfg.get("script_exe")
        or discovery.get("script_exe_path")
        or app_config.get("launcher")
        or ""
    ).strip()
    if not script_exe:
        raise OkwwModuleError(
            "脚本可执行文件路径缺失（module_mode.script_exe / app_config._discovery.script_exe_path）")
    install_root = Path(script_exe).resolve().parent
    app_dir = _find_app_dir(install_root)

    python_exe = Path(
        str(module_cfg.get("python_exe") or app_dir / "python" / "python.exe")
    ).resolve()
    if not python_exe.is_file():
        raise OkwwModuleError(f"module runtime python not found: {python_exe}")

    runtime_root = Path(
        str(module_cfg.get("runtime_root") or DATA_DIR / "okww" / "src")
    ).resolve()
    # ok-ww 用 main.py 作入口；ok-hna 没有 main.py，以 config.py 为根。
    has_entry = (runtime_root / "main.py").is_file() or (runtime_root / "config.py").is_file()
    if not has_entry:
        fallback = (app_dir / "working").resolve()
        if (fallback / "main.py").is_file() or (fallback / "config.py").is_file():
            runtime_root = fallback
        else:
            raise OkwwModuleError(
                f"ok-script runtime not found: {runtime_root} (also tried {fallback})"
            )

    runner_path = Path(
        str(module_cfg.get("runner_path") or TOOLS_DIR / "okww_module" / "runner.py")
    ).resolve()
    if not runner_path.is_file():
        raise OkwwModuleError(f"module runner not found: {runner_path}")

    runtime_name = str(
        module_cfg.get("runtime_name") or app_config.get("script_name") or "ok-ww"
    )
    # 轴透明拟人化插件（零均值抖动）默认关闭：只有显式配了路径，或 ok-ww 下
    # 存在 data/okww/persona.json 时才挂载；ok-hna 等其它工程绝不默认加载。
    raw_persona = str(module_cfg.get("persona_config") or "").strip()
    if not raw_persona and runtime_name == "ok-ww":
        default_persona = DATA_DIR / "okww" / "persona.json"
        if default_persona.is_file():
            raw_persona = str(default_persona)
    persona_config = Path(raw_persona).resolve() if raw_persona else None
    log_path = Path(
        str(module_cfg.get("log_path") or LOG_DIR / "okww_module_runner.log")
    ).resolve()
    ready_path = Path(
        str(
            module_cfg.get("ready_path")
            or DATA_DIR / "okww" / "run" / f"runner_{os.getpid()}_{int(time.time() * 1000)}.json"
        )
    ).resolve()
    extra_env: Dict[str, str] = {}
    for key, env_key in (
        ("stall_log_sec", "GAMEAUTO_OKWW_STALL_LOG_SEC"),
        ("focus_retry_sec", "GAMEAUTO_OKWW_FOCUS_RETRY_SEC"),
        ("idle_exit_sec", "GAMEAUTO_OKWW_IDLE_EXIT_SEC"),
    ):
        value = module_cfg.get(key)
        if value not in (None, ""):
            extra_env[env_key] = str(value)
    return OkwwModulePaths(
        python_exe=python_exe,
        runtime_root=runtime_root,
        runner_path=runner_path,
        persona_config=persona_config,
        log_path=log_path,
        ready_path=ready_path,
        runtime_name=runtime_name,
        extra_env=extra_env,
    )


class OkwwModuleSession:
    def __init__(
        self,
        paths: OkwwModulePaths,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        startup_timeout: float = 120.0,
        event_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.paths = paths
        self.host = host
        self.port = int(port)
        self.startup_timeout = float(startup_timeout)
        self.event_callback = event_callback

        self.token = secrets.token_urlsafe(18)
        self._proc: Optional[subprocess.Popen] = None
        self._sock: Optional[socket.socket] = None
        self._reader: Optional[threading.Thread] = None
        self._reader_file = None
        self._pending: Dict[int, Dict[str, Any]] = {}
        self._pending_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._next_id = 0
        self._closed = threading.Event()
        # 事件回调失败只在首条打完整栈：事件按 tick 到达，回调持续坏会刷爆日志。
        self._event_cb_error_logged = False
        self.ready: Dict[str, Any] = {}

    # ------------------------------------------------------------------ build
    @classmethod
    def from_app_config(
        cls,
        app_config: Dict[str, Any],
        *,
        event_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
        require_enabled: bool = True,
    ) -> "OkwwModuleSession":
        module_cfg = _as_module_config(app_config)
        if require_enabled and not bool(module_cfg.get("enabled", False)):
            raise OkwwModuleError("module_mode is not enabled")
        paths = _resolve_paths(app_config, module_cfg)
        return cls(
            paths,
            host=str(module_cfg.get("host") or "127.0.0.1"),
            port=int(module_cfg.get("port") or 0),
            startup_timeout=float(module_cfg.get("startup_timeout") or 120.0),
            event_callback=event_callback,
        )

    # --------------------------------------------------------------- lifecycle
    def start(
        self, stop_check: Optional[Callable[[], bool]] = None
    ) -> "OkwwModuleSession":
        if self._proc is not None and self._proc.poll() is None:
            return self
        self._closed.clear()
        self.paths.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.ready_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.paths.ready_path.unlink()
        except FileNotFoundError:
            pass

        command = [
            str(self.paths.python_exe),
            "-X",
            "utf8",
            "-u",
            str(self.paths.runner_path),
            "--okww-root",
            str(self.paths.runtime_root),
            "--runtime-name",
            self.paths.runtime_name,
            "--host",
            self.host,
            "--port",
            str(self.port),
            "--token",
            self.token,
            "--ready-file",
            str(self.paths.ready_path),
            "--log",
            str(self.paths.log_path),
        ]
        if self.paths.persona_config is not None:
            command.extend(["--persona-config", str(self.paths.persona_config)])
        env = os.environ.copy()
        # 剥掉继承来的项目 src/ 路径：GUI 由 start_gui_admin.bat 启动时把
        # <项目>/src 塞进 PYTHONPATH，runner 用 ok-ww 内嵌 python 跑，一旦继承
        # 这个路径，ok-ww 引擎 `import onnxocr` 就会命中本项目的 src/onnxocr
        # （硬依赖 onnxruntime，内嵌 python 没装）而非 ok-ww 自带的 openvino 版，
        # DailyTask 55s 后报 "No module named 'onnxruntime'"（2026-11-16 实锤）。
        # runner 本身只有标准库 import（协议不依赖 game_auto），不需要项目路径。
        _project_src = str(Path(__file__).resolve().parents[2]).replace("/", "\\").rstrip("\\").lower()
        _kept = []
        for _entry in env.get("PYTHONPATH", "").split(os.pathsep):
            _e = _entry.replace("/", "\\").strip().rstrip("\\").lower()
            if _e and _e != _project_src:
                _kept.append(_entry)
        env["PYTHONPATH"] = os.pathsep.join(_kept)
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUTF8", "1")
        env.update(self.paths.extra_env)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            command,
            cwd=str(self.paths.runtime_root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=creationflags,
        )
        try:
            self.ready = self._wait_ready(stop_check=stop_check)
            self._connect()
            pong = self.request("ping", timeout=10)
            if not pong.get("pong"):
                raise OkwwModuleError(f"unexpected ping response: {pong}")
        except Exception:
            self.stop()
            raise
        return self

    def _wait_ready(
        self, stop_check: Optional[Callable[[], bool]] = None
    ) -> Dict[str, Any]:
        deadline = time.monotonic() + self.startup_timeout
        while time.monotonic() < deadline:
            if stop_check is not None and stop_check():
                raise OkwwModuleError("user stopped during ok-ww runner startup")
            if self._proc is not None and self._proc.poll() is not None:
                code = self._proc.returncode
                raise OkwwModuleError(
                    f"ok-ww module runner exited during startup (code={code})\n{self.log_tail(40)}"
                )
            if self.paths.ready_path.is_file():
                try:
                    payload = json.loads(self.paths.ready_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    if not _sleep(0.2, stop_check):
                        raise OkwwModuleError("user stopped during ok-ww runner startup")
                    continue
                if payload.get("ok"):
                    return payload
                if payload.get("state") == "error":
                    raise OkwwModuleError(
                        f"ok-ww module runner init failed: {payload.get('error')}\n{self.log_tail(40)}"
                    )
            if not _sleep(0.2, stop_check):
                raise OkwwModuleError("user stopped during ok-ww runner startup")
        raise OkwwModuleError(
            f"ok-ww module runner startup timed out after {self.startup_timeout:.0f}s\n"
            f"{self.log_tail(40)}"
        )

    def _connect(self) -> None:
        port = int(self.ready.get("port") or 0)
        if not port:
            raise OkwwModuleError(f"runner did not publish a port: {self.ready}")
        self.token = str(self.ready.get("token") or self.token)
        last_error: Optional[Exception] = None
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                sock = socket.create_connection((self.host, port), timeout=10)
                sock.settimeout(None)
                self._sock = sock
                self._reader_file = sock.makefile("r", encoding="utf-8", newline="\n")
                self._reader = threading.Thread(
                    target=self._reader_loop,
                    name="okww-module-session-reader",
                    daemon=True,
                )
                self._reader.start()
                return
            except OSError as exc:
                last_error = exc
                time.sleep(0.2)
        raise OkwwModuleError(f"cannot connect to ok-ww runner on {self.host}:{port}: {last_error}")

    def stop(self) -> None:
        if self._sock is not None and not self._closed.is_set():
            try:
                self.request("shutdown", timeout=5)
            except Exception as exc:  # noqa: BLE001 - 关停握手失败仍要本地收尾
                # 关停是尽力而为：runner 可能已经崩了/管道已断，下面照样断 socket、
                # 等进程退出、超时强杀。这里不能抛，否则 stop() 的收尾全被跳过。
                _LOGGER.debug("ok-ww runner shutdown 握手失败（继续本地收尾）: %s", exc)
        self._closed.set()
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        proc = self._proc
        if proc is not None:
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self._terminate_process_tree(proc)
            self._proc = None
        self._fail_pending(OkwwModuleError("ok-ww module session stopped"))

    def _terminate_process_tree(self, proc: subprocess.Popen) -> None:
        try:
            import psutil

            parent = psutil.Process(proc.pid)
            children = parent.children(recursive=True)
            for child in children:
                try:
                    child.terminate()
                except psutil.Error:
                    pass
            parent.terminate()
            try:
                parent.wait(timeout=5)
            except psutil.TimeoutExpired:
                for child in children:
                    try:
                        child.kill()
                    except psutil.Error:
                        pass
                parent.kill()
        except Exception as exc:  # noqa: BLE001 - 进程树收尾兜底，失败不能再抛
            _LOGGER.debug("ok-ww runner 进程树终止失败，退回 proc.kill(): %s", exc)
            try:
                proc.kill()
            except Exception as kill_exc:  # noqa: BLE001 - 进程已死时 kill 也会失败
                _LOGGER.debug("ok-ww runner proc.kill() 失败（进程可能已退出）: %s", kill_exc)

    @property
    def pid(self) -> Optional[int]:
        return self._proc.pid if self._proc is not None else None

    def is_alive(self) -> bool:
        return (
            self._proc is not None
            and self._proc.poll() is None
            and not self._closed.is_set()
        )

    # ----------------------------------------------------------------- protocol
    def _reader_loop(self) -> None:
        try:
            assert self._reader_file is not None
            for line in self._reader_file:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                request_id = message.get("id")
                if request_id is not None:
                    with self._pending_lock:
                        waiter = self._pending.pop(int(request_id), None)
                    if waiter is not None:
                        waiter["response"] = message
                        waiter["event"].set()
                    continue
                if self.event_callback is not None:
                    try:
                        self.event_callback(message)
                    except Exception:  # noqa: BLE001 - 回调是外部代码，异常不能杀死读线程
                        # 读线程是控制通道唯一消费者：回调异常一旦逸出就会静默结束读循环；
                        # finally 会置 _closed 并唤醒在途请求，控制通道/事件流随即整体停摆
                        # （新 request() 立即报连接关闭，不必等到请求超时）。
                        # 所以这里既要吞、又要留完整栈——否则事件处理出错完全无迹可循。
                        # 但事件是按 tick 来的，回调持续坏会每事件刷一遍栈：同会话只记首条。
                        if not self._event_cb_error_logged:
                            self._event_cb_error_logged = True
                            _LOGGER.exception(
                                "ok-ww runner 事件回调执行失败"
                                "（同会话后续失败不再记录完整栈，回调消息已丢弃）"
                            )
        except (OSError, ValueError):
            pass
        finally:
            self._closed.set()
            self._fail_pending(OkwwModuleError("ok-ww module runner connection closed"))

    def _fail_pending(self, error: Exception) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for waiter in pending:
            waiter["error"] = error
            waiter["event"].set()

    def request(self, cmd: str, *, timeout: float = 30.0, **kwargs: Any) -> Dict[str, Any]:
        if self._sock is None or self._closed.is_set():
            raise OkwwModuleError("ok-ww module runner is not connected")
        with self._pending_lock:
            self._next_id += 1
            request_id = self._next_id
            waiter: Dict[str, Any] = {
                "event": threading.Event(),
                "response": None,
                "error": None,
            }
            self._pending[request_id] = waiter
        payload = {"id": request_id, "token": self.token, "cmd": cmd}
        payload.update(kwargs)
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with self._send_lock:
                self._sock.sendall(data)
        except OSError as exc:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise OkwwModuleError(f"send command failed: {exc}") from exc

        if not waiter["event"].wait(max(1.0, float(timeout))):
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise OkwwModuleError(f"command timed out after {timeout:.0f}s: {cmd}")
        if waiter["error"] is not None:
            raise waiter["error"]
        response = waiter["response"] or {}
        if not response.get("ok"):
            raise OkwwModuleError(str(response.get("error") or f"command failed: {cmd}"))
        return response.get("result") or {}

    # -------------------------------------------------------------------- api
    def run_task(
        self,
        task: str = "DailyTask",
        *,
        timeout: float = 1800.0,
        close_game: bool = True,
    ) -> ModuleTaskResult:
        result = self.request(
            "run_task",
            timeout=float(timeout) + 120.0,
            task=task,
            task_timeout=float(timeout),
            close_game=bool(close_game),
        )
        return ModuleTaskResult(
            task=str(result.get("task") or task),
            success=bool(result.get("success")),
            stopped=bool(result.get("stopped")),
            error=str(result.get("error") or ""),
            duration=float(result.get("duration") or 0.0),
            saw_running=bool(result.get("saw_running")),
            info=result.get("info") if isinstance(result.get("info"), dict) else {},
            persona=result.get("persona") if isinstance(result.get("persona"), dict) else {},
        )

    def status(self) -> Dict[str, Any]:
        return self.request("status", timeout=10)

    def list_tasks(self) -> Dict[str, Any]:
        return self.request("list_tasks", timeout=15)

    def stop_task(self) -> Dict[str, Any]:
        return self.request("stop_task", timeout=15)

    def log_tail(self, lines: int = 40) -> str:
        try:
            with self.paths.log_path.open("r", encoding="utf-8", errors="replace") as handle:
                return "".join(deque(handle, maxlen=max(1, int(lines))))
        except OSError:
            return ""
