"""脚本管理视图的槽：工具清单、安装/更新编排、路径自定义。

安装任务全局同时只跑一个（带宽与磁盘都友好）；进度经 tool_install 事件
推回主线程（bridge._handle_ui_event 分支），QML 订阅 toolInstallChanged
渲染进度条。取消用 threading.Event，安装器在下载分片级响应。
"""

import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Slot

from ...services.file_ownership import ensure_owner_full_control
from .common import logger

# 进度事件节流：QML 不需要每 256KB 刷一次
_PROGRESS_EMIT_INTERVAL = 0.3

# ── 内置 ok-ww GUI 启停 ─────────────────────────────────────────
# 内置副本 = <项目>/data/okww/ok-ww-v*/（pyappify 布局）。开关直启引擎
# pythonw main.py，而不是 ok-ww.exe 壳：壳会自我提权弹 UAC，且界面里的
# 「自动启动」是开机自启、不是开壳自动拉起引擎（2026-11-15 实锤）。
_OKWW_APP_REL = Path("data") / "apps" / "ok-ww"
_OKWW_PYTHONW_REL = _OKWW_APP_REL / "python" / "pythonw.exe"
_OKWW_MAIN_REL = _OKWW_APP_REL / "working" / "main.py"


def _okww_layout(root: Path) -> Optional[Dict[str, Path]]:
    """校验一个 ok-ww 安装根（pythonw + working/main.py 都在才算）。"""
    try:
        root = Path(root).resolve()
    except OSError:
        return None
    pythonw = root / _OKWW_PYTHONW_REL
    working = root / _OKWW_APP_REL / "working"
    main_py = working / "main.py"
    if pythonw.is_file() and main_py.is_file():
        return {"root": root, "pythonw": pythonw, "working": working, "main_py": main_py}
    return None


def _builtin_okww_candidates(app_cfg: Dict, data_dir: Path) -> List[Path]:
    """内置 ok-ww 根候选：配置指向的副本（仅限项目 data/ 下）+ data/okww 扫描。"""
    roots: List[Path] = []
    try:
        data_root = Path(data_dir).resolve()
    except OSError:
        return roots

    def add(value: object):
        text = str(value or "").strip()
        if not text:
            return
        path = Path(text)
        try:
            # 目录名可能自带点号（ok-ww-v3.8.3），必须先判目录再按后缀判文件
            if path.is_file() or (path.suffix and not path.is_dir()):
                path = path.parent
            resolved = path.resolve()
            if not resolved.is_relative_to(data_root):
                return
            if resolved not in roots:
                roots.append(resolved)
        except (OSError, ValueError):
            return

    discovery = app_cfg.get("_discovery") if isinstance(app_cfg, dict) else {}
    discovery = discovery if isinstance(discovery, dict) else {}
    add(discovery.get("script_exe_path"))
    add(app_cfg.get("launcher") if isinstance(app_cfg, dict) else "")

    module_cfg = app_cfg.get("module_mode") if isinstance(app_cfg, dict) else {}
    module_cfg = module_cfg if isinstance(module_cfg, dict) else {}
    runtime_root = Path(str(module_cfg.get("runtime_root") or "").strip() or ".")
    if runtime_root.name.lower() == "working" and runtime_root.parent.name.lower() == "ok-ww":
        # <安装根>/data/apps/ok-ww/working → parents[3] 是安装根
        if len(runtime_root.parents) >= 4:
            add(runtime_root.parents[3])

    okww_dir = data_root / "okww"
    if okww_dir.is_dir():
        children = [p for p in okww_dir.iterdir() if p.is_dir()]
        # 转正安装目录名以 ok-ww 开头，优先于试验源码树；同组内版本名降序
        children.sort(key=lambda p: p.name.lower(), reverse=True)
        children.sort(key=lambda p: 0 if p.name.lower().startswith("ok-ww") else 1)
        for child in children:
            add(child)
    return roots


def resolve_builtin_okww_paths(
    app_cfg: Optional[Dict] = None,
    data_dir: Optional[Path] = None,
) -> Optional[Dict[str, Path]]:
    """解析项目内置 ok-ww 安装（不碰外置/个人安装）。"""
    if app_cfg is None or data_dir is None:
        from ...settings import get_app_config
        from ...settings.paths import DATA_DIR
        if app_cfg is None:
            app_cfg = get_app_config("WutheringWaves")
        if data_dir is None:
            data_dir = DATA_DIR
    if not isinstance(app_cfg, dict):
        app_cfg = {}
    for root in _builtin_okww_candidates(app_cfg, Path(data_dir)):
        layout = _okww_layout(root)
        if layout is not None:
            return layout
    return None


def _is_builtin_okww_process(name: object, exe: object, cmdline: object, pythonw: Path) -> bool:
    """只认该安装自带的 pythonw + main.py，避开一条龙的 python.exe runner。"""
    if str(name or "").strip().lower() != "pythonw.exe":
        return False
    expected = os.path.normcase(os.path.abspath(str(pythonw)))
    actual = os.path.normcase(os.path.abspath(str(exe or "")))
    if not actual or actual != expected:
        return False
    return "main.py" in str(cmdline or "").lower()


def _find_builtin_okww_pids(paths: Dict[str, Path]) -> List[int]:
    """找内置 ok-ww 的 pythonw 进程；先按进程名筛，只对候选读 exe/cmdline。

    2026-12-19：与 _find_module_script_gui_pids 同坑——process_iter 带
    "cmdline"/"exe" 会对所有进程读 PEB，管理员进程读受反作弊保护的游戏进程
    会阻塞约 2 秒，而鸣潮专项页 QML 也是 2.5 秒轮询一次。
    """
    import psutil

    pids: List[int] = []
    for proc in psutil.process_iter(["name"]):
        try:
            name = proc.info.get("name")
            if str(name or "").strip().lower() != "pythonw.exe":
                continue
            if _is_builtin_okww_process(name, proc.exe(), " ".join(proc.cmdline() or []),
                                        paths["pythonw"]):
                pids.append(proc.pid)
        except Exception:
            continue
    return pids


def _strip_project_src(pythonpath: str, project_src: str) -> str:
    """从 PYTHONPATH 剥掉项目 src（ok-ww 内嵌 python 命中本机 onnxocr 的坑）。"""
    target = project_src.replace("/", "\\").strip().rstrip("\\").lower()
    kept: List[str] = []
    for entry in str(pythonpath or "").split(os.pathsep):
        norm = entry.replace("/", "\\").strip().rstrip("\\").lower()
        if norm and norm != target:
            kept.append(entry)
    return os.pathsep.join(kept)


def _okww_child_env() -> Dict[str, str]:
    from ...settings.paths import BASE_DIR

    env = os.environ.copy()
    env["PYTHONPATH"] = _strip_project_src(
        env.get("PYTHONPATH", ""), str(Path(BASE_DIR) / "src"))
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    return env


# ── 独立 ok-script 工程（因缘精灵 ok-hna / 白银之城 ok-sp）GUI 启停 ─────────
# 这两个脚本是源码树 + 自带 .venv（没有打包 exe），入口是工程根 start_gui.py。
# 开关直启 <python_exe> start_gui.py：GameAuto 本身是管理员时进程原地起来；
# 非管理员时 start_gui.py 自己 ShellExecuteW(runas) 重新拉起（弹 UAC）后立刻
# exit(0)。ok-script 的实例锁会在 %TEMP% 写 ok-script-<md5(cwd)>.pid
# （pid/create_time/executable/mode），GUI 本体即使提权、非管理员读不到它的
# 命令行，也能靠这份 owner 文件认出「GUI 正在跑」；命令行扫描作兜底。
_MODULE_SCRIPT_GUI_TARGETS = (
    {"key": "ok-hna", "app_key": "NexusAnima", "label": "因缘精灵"},
    {"key": "ok-sp", "app_key": "SilverPalace", "label": "白银之城"},
)
_MODULE_GUI_ENTRY = "start_gui.py"


def _module_gui_target(key: str) -> Optional[Dict[str, str]]:
    for target in _MODULE_SCRIPT_GUI_TARGETS:
        if target["key"] == key:
            return dict(target)
    return None


def _module_gui_layout(root: Path, python_exe: Path) -> Optional[Dict[str, Path]]:
    """校验一个 ok-script 工程（start_gui.py + 解释器都在才算）。"""
    try:
        root = Path(root).resolve()
        python_exe = Path(python_exe)
    except OSError:
        return None
    entry = root / _MODULE_GUI_ENTRY
    if root.is_dir() and entry.is_file() and python_exe.is_file():
        return {"root": root, "python_exe": python_exe, "entry": entry}
    return None


def resolve_module_script_gui_paths(
    key: str,
    app_cfg: Optional[Dict] = None,
) -> Optional[Dict[str, Path]]:
    """按 app_config.<app>.module_mode 解析 ok-hna / ok-sp 工程与解释器。"""
    target = _module_gui_target(key)
    if target is None:
        return None
    if app_cfg is None:
        from ...settings import get_app_config
        app_cfg = get_app_config(target["app_key"])
    if not isinstance(app_cfg, dict):
        app_cfg = {}
    module_cfg = app_cfg.get("module_mode")
    module_cfg = module_cfg if isinstance(module_cfg, dict) else {}
    root_text = str(module_cfg.get("runtime_root") or "").strip()
    if not root_text:
        return None
    root = Path(root_text)
    # python_exe 优先；其次 script_exe；都没配就回落到工程自带 .venv
    candidates = [
        str(module_cfg.get("python_exe") or "").strip(),
        str(module_cfg.get("script_exe") or "").strip(),
        str(root / ".venv" / "Scripts" / "python.exe"),
    ]
    for text in candidates:
        if not text:
            continue
        layout = _module_gui_layout(root, Path(text))
        if layout is not None:
            layout.update({"key": target["key"], "app_key": target["app_key"],
                           "label": target["label"], "title": f"{target['label']}（{target['key']}）"})
            return layout
    return None


def _norm_path(value: object) -> str:
    return os.path.normcase(os.path.abspath(str(value or "")))


def _read_ok_script_owner(owner_file: Path) -> Dict:
    try:
        data = json.loads(owner_file.read_text(encoding="ascii", errors="ignore"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _ok_script_gui_owner_pids(paths: Dict[str, Path],
                              temp_dir: Optional[Path] = None) -> List[int]:
    """从 ok-script 实例锁 owner 文件找 GUI 进程（只认 mode=gui）。"""
    import psutil

    temp = Path(temp_dir) if temp_dir is not None else Path(tempfile.gettempdir())
    try:
        owner_files = list(temp.glob("ok-script-*.pid"))
    except OSError:
        return []
    expected_exe = _norm_path(paths["python_exe"])
    pids: List[int] = []
    for owner_file in owner_files:
        info = _read_ok_script_owner(owner_file)
        if str(info.get("mode") or "").lower() != "gui":
            continue
        pid = info.get("pid")
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            continue
        exe = str(info.get("executable") or "").strip()
        if exe and _norm_path(exe) != expected_exe:
            continue  # 别的工程（另一份 ok-script）的 GUI，不是这一个
        try:
            proc = psutil.Process(pid)
            created = info.get("create_time")
            if created is not None and abs(proc.create_time() - float(created)) > 1.0:
                continue  # PID 已被系统复用，旧 owner 文件过期
            if proc.name().strip().lower() not in ("python.exe", "pythonw.exe"):
                continue
        except psutil.NoSuchProcess:
            continue
        except (psutil.AccessDenied, ValueError, TypeError):
            pass  # 提权进程读不到 create_time：PID 还在就认
        except Exception:
            continue
        if pid not in pids:
            pids.append(pid)
    return pids


def _is_module_script_gui_process(
    name: object, cmdline: object, paths: Dict[str, Path]) -> bool:
    """python.exe / pythonw.exe 且命令行指向本工程的 start_gui.py 才算。"""
    if str(name or "").strip().lower() not in ("python.exe", "pythonw.exe"):
        return False
    text = str(cmdline or "").replace("/", "\\").lower()
    if not text:
        return False
    entry = str(paths["entry"]).replace("/", "\\").lower()
    if entry in text:
        return True
    # 也有人 cd 到工程根后 `python start_gui.py` 启动：argv[0] 是 .venv 解释器，
    # 命令行里带工程根 + start_gui.py，同样算。
    root = str(paths.get("root") or "").replace("/", "\\").lower()
    return bool(root and root in text and "start_gui.py" in text)


def _find_module_script_gui_pids(
    paths: Dict[str, Path], temp_dir: Optional[Path] = None) -> List[int]:
    """找该工程的 GUI 进程：owner 文件为主，命令行扫描兜底，去重。

    2026-12-19：先按进程名筛，只对 python.exe / pythonw.exe 读命令行。
    原先 process_iter(["name", "cmdline"]) 会对**所有**进程读 cmdline，而本程序
    以管理员权限运行，读 HTGame / SilverPalaceClient 这类受反作弊保护的进程
    PEB 会阻塞约 2 秒（py-spy 6 次快照全部卡在 psutil._pswindows.cmdline）；
    脚本管理页 QML 每 2.5 秒调一次，主界面就被拖成"一卡一卡"。
    命令行只用于区分 python 进程属于哪个工程，非 python 进程读了也没用。
    """
    import psutil

    pids = list(_ok_script_gui_owner_pids(paths, temp_dir))
    for proc in psutil.process_iter(["name"]):
        try:
            name = proc.info.get("name")
            if str(name or "").strip().lower() not in ("python.exe", "pythonw.exe"):
                continue
            cmdline = " ".join(proc.cmdline() or [])
            if _is_module_script_gui_process(name, cmdline, paths):
                if proc.pid not in pids:
                    pids.append(proc.pid)
        except Exception:
            continue
    return pids


def _is_current_process_admin() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class ToolManagerView:
    """脚本管理页：版本状态 + 托管目录安装/更新 + 根目录与每工具路径自定义。"""

    # ── 数据 ────────────────────────────────────────────────────────

    @Slot(result=str)
    def getToolManagerData(self) -> str:
        """工具清单（JSON）：版本检测行 + 下载能力 + 托管目录信息。"""
        try:
            from ...services.script_version_check import check_all
            rows, _toasts = check_all(allow_network=False)
        except Exception as exc:
            logger.warning("[Bridge] 读取工具清单失败: %s", exc)
            rows = []

        try:
            from ...services.script_tool_installer import (
                resolve_install_root, resolve_tool_install_dir)
            install_root = str(resolve_install_root())
        except Exception as exc:
            logger.warning("[Bridge] 解析安装根目录失败: %s", exc)
            install_root = ""
            rows = []

        # 图标仅作视觉增强：失败降级为空串，界面侧回退首字母徽标
        icon_cache: Dict[str, str] = {}
        try:
            from ...services.app_icons import get_app_icon_uri
            from ...settings import get_apps, refresh_runtime_config

            apps_snapshot = get_apps()
            runtime_config = refresh_runtime_config(force=False)
            flow_exe_paths = runtime_config.get("flow_exe_paths") or {}
        except Exception as exc:
            logger.debug("[Bridge] 初始化脚本图标查询环境失败: %s", exc)
            get_app_icon_uri = None
            apps_snapshot = {}
            flow_exe_paths = {}

        out = []
        for r in rows:
            tool_key = str(r.get("tool_key") or "")
            app_key = str(r.get("app_key") or "")
            path = str(r.get("path") or "")
            managed_dir = ""
            managed = False
            if tool_key:
                try:
                    from ...services.script_tool_installer import resolve_tool_install_dir
                    managed_dir = str(resolve_tool_install_dir(tool_key))
                except Exception as exc:
                    logger.debug("[Bridge] 解析托管目录失败 %s: %s", tool_key, exc)
                if managed_dir:
                    if not path:
                        managed = True  # 未安装 → 可装到托管目录
                    else:
                        try:
                            managed = Path(path).resolve().is_relative_to(
                                Path(managed_dir).resolve())
                        except (OSError, ValueError):
                            managed = False
            if app_key not in icon_cache:
                if get_app_icon_uri is not None and app_key:
                    try:
                        icon_cache[app_key] = get_app_icon_uri(
                            app_key, apps_snapshot.get(app_key, {}), flow_exe_paths
                        )
                    except Exception as exc:
                        logger.debug("[Bridge] 获取脚本图标失败 %s: %s", app_key, exc)
                        icon_cache[app_key] = ""
                else:
                    icon_cache[app_key] = ""
            out.append({**r, "install_root": install_root,
                        "managed_dir": managed_dir, "managed": managed,
                        "icon_path": icon_cache.get(app_key, "")})
        return json.dumps(out, ensure_ascii=False)

    # ── 安装 / 更新 ────────────────────────────────────────────────

    @Slot(str)
    def installTool(self, tool_key: str):
        """启动安装/更新（后台线程）；同时只允许一个安装任务。"""
        if self._tool_install_running:
            self._request_toast("已有安装任务进行中", "#b66f1f")
            return
        from ...services.script_tool_installer import find_tool
        if find_tool(tool_key) is None:
            self._request_toast(f"未知工具: {tool_key}", "#b04b44")
            return
        self._tool_install_cancel = threading.Event()
        self._tool_install_running = True
        self._emit_tool_install(tool_key, "starting", 0, 0, "")
        threading.Thread(target=self._tool_install_worker, args=(tool_key,),
                         daemon=True).start()

    @Slot(str)
    def cancelInstall(self, tool_key: str):
        """请求取消当前安装（下载分片级生效，解压/换血阶段不可中断）。"""
        cancel = self._tool_install_cancel
        if cancel is not None and self._tool_install_running:
            cancel.set()
            logger.info("[Bridge] 已请求取消安装: %s", tool_key)

    def _emit_tool_install(self, tool_key: str, phase: str,
                           received: int, total: int, message: str):
        self.emit_event("tool_install", tool_key=tool_key, phase=phase,
                        received=received, total=total, message=message)

    def _tool_install_worker(self, tool_key: str):
        cancel = self._tool_install_cancel
        last_emit = 0.0

        def _progress(received: int, total: int):
            nonlocal last_emit
            now = time.time()
            if now - last_emit >= _PROGRESS_EMIT_INTERVAL or (total and received >= total):
                last_emit = now
                self._emit_tool_install(tool_key, "downloading", received, total, "")

        def _phase(p: str):
            self._emit_tool_install(tool_key, p, 0, 0, "")

        try:
            from ...services.script_tool_installer import install_tool
            result = install_tool(tool_key, progress=_progress, phase=_phase,
                                  stop_check=lambda: cancel.is_set())
            self._emit_tool_install(tool_key, "done", 0, 0,
                                    f"{result.get('tag') or ''} 安装完成")
        except Exception as exc:
            from ...services.script_tool_installer import InstallCancelled
            if isinstance(exc, InstallCancelled):
                self._emit_tool_install(tool_key, "idle", 0, 0, "已取消")
            else:
                logger.warning("[Bridge] 安装 %s 失败: %s", tool_key, exc)
                self._emit_tool_install(tool_key, "error", 0, 0, str(exc))
        finally:
            self._tool_install_running = False

    # ── 路径自定义 ────────────────────────────────────────────────

    @Slot(str, result=bool)
    def checkDirExists(self, path: str) -> bool:
        return bool(path) and os.path.isdir(path)

    @Slot(str, result=bool)
    def setToolInstallRoot(self, path: str) -> bool:
        """设置全局安装根目录（空串 = 恢复项目默认 data/script_tools）。"""
        try:
            from ...settings import manager as cm
            from ...settings import refresh_runtime_config
            cfg = cm.get_script_tools_config()
            cfg["install_root"] = path.strip()
            cm.update_script_tools_config(cfg)
            refresh_runtime_config(force=True)
            logger.info("[Bridge] 安装根目录已保存: %s", cfg["install_root"] or "(默认)")
            self._request_toast("安装根目录已保存", "#3b7d3b")
            return True
        except Exception as exc:
            logger.warning("[Bridge] 保存安装根目录失败: %s", exc)
            self._request_toast(f"保存失败: {exc}", "#b04b44")
            return False

    @Slot(str, str, result=bool)
    def setToolOverridePath(self, tool_key: str, path: str) -> bool:
        """为单个工具指定托管安装目录（空串 = 清除覆盖，回到全局根）。"""
        try:
            from ...settings import manager as cm
            from ...settings import refresh_runtime_config
            cfg = cm.get_script_tools_config()
            overrides = dict(cfg.get("overrides") or {})
            if path.strip():
                overrides[tool_key] = path.strip()
            else:
                overrides.pop(tool_key, None)
            cfg["overrides"] = overrides
            cm.update_script_tools_config(cfg)
            refresh_runtime_config(force=True)
            logger.info("[Bridge] %s 安装目录已保存: %s", tool_key,
                        overrides.get(tool_key) or "(全局根)")
            self._request_toast("安装目录已保存", "#3b7d3b")
            return True
        except Exception as exc:
            logger.warning("[Bridge] 保存 %s 安装目录失败: %s", tool_key, exc)
            self._request_toast(f"保存失败: {exc}", "#b04b44")
            return False

    # ── 内置 ok-ww GUI 启停 ───────────────────────────────────────

    @Slot(result=str)
    def getBuiltinOkwwState(self) -> str:
        """内置 ok-ww 运行状态（JSON）：installed/running/pid/root/busy。"""
        try:
            paths = resolve_builtin_okww_paths()
            pids = _find_builtin_okww_pids(paths) if paths else []
            payload = {
                "installed": bool(paths),
                "running": bool(pids),
                "pid": pids[0] if pids else 0,
                "root": str(paths["root"]) if paths else "",
                "busy": bool(getattr(self, "_okww_gui_busy", False)),
            }
        except Exception as exc:
            logger.warning("[Bridge] 读取内置 ok-ww 状态失败: %s", exc)
            payload = {"installed": False, "running": False, "pid": 0,
                       "root": "", "busy": False, "error": str(exc)}
        return json.dumps(payload, ensure_ascii=False)

    @Slot(bool, result=bool)
    def setBuiltinOkwwEnabled(self, enabled: bool) -> bool:
        """开关内置 ok-ww GUI：True = 直启引擎，False = 结束该引擎进程。"""
        if getattr(self, "_okww_gui_busy", False):
            self._request_toast("内置 ok-ww 正在启动/关闭中", "#b66f1f")
            return False
        if getattr(self, "_is_running", False):
            self._request_toast("一条龙任务运行中，暂不能启停内置 ok-ww", "#b66f1f")
            return False
        self._okww_gui_busy = True
        threading.Thread(target=self._builtin_okww_worker, args=(bool(enabled),),
                         name="builtin-okww-gui", daemon=True).start()
        return True

    def _builtin_okww_worker(self, enabled: bool):
        try:
            paths = resolve_builtin_okww_paths()
            if not paths:
                self._request_toast("未找到内置 ok-ww（项目 data/ 下无可用安装）", "#b04b44")
                return
            pids = _find_builtin_okww_pids(paths)
            if enabled:
                self._start_builtin_okww(paths, pids)
            else:
                self._stop_builtin_okww(paths, pids)
        except Exception as exc:
            logger.warning("[Bridge] 内置 ok-ww 启停失败: %s", exc)
            self._request_toast(f"内置 ok-ww 操作失败: {exc}", "#b04b44")
        finally:
            self._okww_gui_busy = False

    def _start_builtin_okww(self, paths: Dict[str, Path], pids: List[int]):
        if pids:
            self._request_toast("内置 ok-ww 已在运行", "#b66f1f")
            return
        from ...settings.paths import LOG_DIR

        log_path = Path(LOG_DIR) / "okww_gui_launch.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "ab", buffering=0) as handle:
            handle.write(
                f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] launch "
                f"{paths['pythonw']} main.py (cwd={paths['working']})\n".encode("utf-8"))
            proc = subprocess.Popen(
                [str(paths["pythonw"]), "main.py"],
                cwd=str(paths["working"]),
                stdin=subprocess.DEVNULL,
                stdout=handle,
                stderr=subprocess.STDOUT,
                env=_okww_child_env(),
            )
        ensure_owner_full_control(log_path)

        deadline = time.time() + 10.0
        while time.time() < deadline:
            pids = _find_builtin_okww_pids(paths)
            if pids:
                logger.info("[Bridge] 内置 ok-ww 已启动 (PID=%s, root=%s)", pids[0], paths["root"])
                self._request_toast("内置 ok-ww 已启动", "#3b7d3b")
                return
            if proc.poll() is not None:
                break
            time.sleep(0.3)

        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-500:]
            logger.warning("[Bridge] 内置 ok-ww 启动失败，日志尾部: %s", tail)
        except OSError:
            pass
        self._request_toast(f"内置 ok-ww 启动失败（见 {log_path.name}）", "#b04b44")

    def _stop_builtin_okww(self, paths: Dict[str, Path], pids: List[int]):
        if not pids:
            self._request_toast("内置 ok-ww 未在运行", "#b66f1f")
            return
        from ...runtime.process_supervisor import ProcessSupervisor

        for pid in pids:
            ProcessSupervisor.safe_kill_process(pid, timeout=5)
        deadline = time.time() + 8.0
        while time.time() < deadline and _find_builtin_okww_pids(paths):
            time.sleep(0.3)
        if _find_builtin_okww_pids(paths):
            self._request_toast("内置 ok-ww 进程仍在，可能已提权（可手动结束）", "#b04b44")
            return
        logger.info("[Bridge] 内置 ok-ww 已关闭 (pids=%s, root=%s)", pids, paths["root"])
        self._request_toast("内置 ok-ww 已关闭", "#3b7d3b")

    # ── 独立 ok-script 工程（ok-hna / ok-sp）GUI 启停 ─────────────

    @Slot(result=str)
    def getModuleScriptGuiStates(self) -> str:
        """ok-hna / ok-sp GUI 运行状态（JSON 数组）：key/title/installed/running/pid/root/busy/icon_path。"""
        busy = getattr(self, "_module_gui_busy", None)
        busy = busy if isinstance(busy, dict) else {}
        try:
            from ...services.app_icons import get_app_icon_uri
            from ...settings import get_apps, refresh_runtime_config

            apps_snapshot = get_apps()
            runtime_config = refresh_runtime_config(force=False)
            flow_exe_paths = runtime_config.get("flow_exe_paths") or {}
        except Exception as exc:
            logger.debug("[Bridge] 初始化独立脚本图标查询环境失败: %s", exc)
            get_app_icon_uri = None
            apps_snapshot = {}
            flow_exe_paths = {}

        out = []
        for target in _MODULE_SCRIPT_GUI_TARGETS:
            key = target["key"]
            app_key = target["app_key"]
            icon_path = ""
            if get_app_icon_uri is not None and app_key:
                try:
                    icon_path = get_app_icon_uri(
                        app_key, apps_snapshot.get(app_key, {}), flow_exe_paths
                    )
                except Exception as exc:
                    logger.debug("[Bridge] 获取独立脚本图标失败 %s: %s", key, exc)
            item = {
                "key": key,
                "label": target["label"],
                "title": f"{target['label']}（{key}）",
                "installed": False,
                "running": False,
                "pid": 0,
                "root": "",
                "busy": bool(busy.get(key, False)),
                "icon_path": icon_path,
            }
            try:
                paths = resolve_module_script_gui_paths(key)
                if paths:
                    pids = _find_module_script_gui_pids(paths)
                    item.update({
                        "installed": True,
                        "running": bool(pids),
                        "pid": pids[0] if pids else 0,
                        "root": str(paths["root"]),
                    })
            except Exception as exc:
                logger.warning("[Bridge] 读取 %s 脚本 GUI 状态失败: %s", key, exc)
                item["error"] = str(exc)
            out.append(item)
        return json.dumps(out, ensure_ascii=False)

    @Slot(str, bool, result=bool)
    def setModuleScriptGuiEnabled(self, key: str, enabled: bool) -> bool:
        """开关 ok-hna / ok-sp GUI：True = 直启 start_gui.py，False = 结束该脚本进程。"""
        target = _module_gui_target(key)
        if target is None:
            self._request_toast(f"未知脚本: {key}", "#b04b44")
            return False
        busy = getattr(self, "_module_gui_busy", None)
        if not isinstance(busy, dict):
            busy = {}
            self._module_gui_busy = busy
        if busy.get(key):
            self._request_toast(f"{target['label']}脚本正在启动/关闭中", "#b66f1f")
            return False
        if getattr(self, "_is_running", False):
            self._request_toast(
                f"一条龙任务运行中，暂不能启停{target['label']}脚本", "#b66f1f")
            return False
        busy[key] = True
        threading.Thread(target=self._module_script_gui_worker, args=(key, bool(enabled)),
                         name=f"module-gui-{key}", daemon=True).start()
        return True

    def _module_script_gui_worker(self, key: str, enabled: bool):
        target = _module_gui_target(key)
        label = target["label"] if target else key
        try:
            paths = resolve_module_script_gui_paths(key)
            if not paths:
                self._request_toast(
                    f"未找到{label}脚本工程（请在路径配置填写 {key} 的工程根目录 / python.exe）", "#b04b44")
                return
            pids = _find_module_script_gui_pids(paths)
            if enabled:
                self._start_module_script_gui(paths, pids)
            else:
                self._stop_module_script_gui(paths, pids)
        except Exception as exc:
            logger.warning("[Bridge] %s 脚本 GUI 启停失败: %s", key, exc)
            self._request_toast(f"{label}脚本操作失败: {exc}", "#b04b44")
        finally:
            busy = getattr(self, "_module_gui_busy", None)
            if isinstance(busy, dict):
                busy[key] = False

    def _start_module_script_gui(self, paths: Dict[str, Path], pids: List[int]):
        label = paths["label"]
        key = paths["key"]
        if pids:
            self._request_toast(f"{label}脚本（{key}）已在运行", "#b66f1f")
            return
        from ...settings.paths import LOG_DIR

        log_path = Path(LOG_DIR) / f"{key}_gui_launch.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "ab", buffering=0) as handle:
            handle.write(
                f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] launch "
                f"{paths['python_exe']} {paths['entry'].name} (cwd={paths['root']})\n".encode("utf-8"))
            proc = subprocess.Popen(
                [str(paths["python_exe"]), paths["entry"].name],
                cwd=str(paths["root"]),
                stdin=subprocess.DEVNULL,
                stdout=handle,
                stderr=subprocess.STDOUT,
                env=_okww_child_env(),
            )
        ensure_owner_full_control(log_path)

        deadline = time.time() + 12.0
        while time.time() < deadline:
            pids = _find_module_script_gui_pids(paths)
            if pids:
                logger.info("[Bridge] %s 脚本 GUI 已启动 (PID=%s, root=%s)",
                            key, pids[0], paths["root"])
                self._request_toast(f"{label}脚本（{key}）已启动", "#3b7d3b")
                return
            if proc.poll() is not None:
                break
            time.sleep(0.3)

        # start_gui.py 非管理员会 ShellExecuteW(runas) 重新拉起自己后立刻 exit(0)：
        # 这里 Popen 进程退出不等于启动失败，给 UAC 确认留出等待窗口。
        if proc.poll() == 0 and not _is_current_process_admin():
            logger.info("[Bridge] %s start_gui.py 已请求提权重启（等待 UAC 确认）", key)
            self._request_toast(
                f"已请求以管理员身份启动{label}脚本（{key}），请在 UAC 弹窗确认", "#3b7d3b")
            return
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-500:]
            logger.warning("[Bridge] %s 脚本启动失败，日志尾部: %s", key, tail)
        except OSError:
            pass
        self._request_toast(f"{label}脚本（{key}）启动失败（见 {log_path.name}）", "#b04b44")

    def _stop_module_script_gui(self, paths: Dict[str, Path], pids: List[int]):
        label = paths["label"]
        key = paths["key"]
        if not pids:
            self._request_toast(f"{label}脚本（{key}）未在运行", "#b66f1f")
            return
        from ...runtime.process_supervisor import ProcessSupervisor

        for pid in pids:
            ProcessSupervisor.safe_kill_process(pid, timeout=5)
        deadline = time.time() + 8.0
        while time.time() < deadline and _find_module_script_gui_pids(paths):
            time.sleep(0.3)
        if _find_module_script_gui_pids(paths):
            self._request_toast(
                f"{label}脚本进程仍在，可能已提权（可手动结束）", "#b04b44")
            return
        logger.info("[Bridge] %s 脚本 GUI 已关闭 (pids=%s, root=%s)", key, pids, paths["root"])
        self._request_toast(f"{label}脚本（{key}）已关闭", "#3b7d3b")

    # ── 原神 FufuLauncher.UnlockerIsland 插件（解帧 / 反虚化 / 移除队伍加载条） ──

    @Slot(result=str)
    def getGenshinUnlockerState(self) -> str:
        """返回原神 UnlockerIsland 插件配置与探测状态（JSON）。"""
        try:
            from ...runtime.genshin_unlocker import get_status

            return json.dumps(get_status(), ensure_ascii=False)
        except Exception as exc:
            logger.warning("[Bridge] 读取原神插件状态失败: %s", exc)
            return json.dumps({"enabled": False, "dll_found": False, "error": str(exc)}, ensure_ascii=False)

    @Slot(str, result=bool)
    def saveGenshinUnlockerConfig(self, payload_json: str) -> bool:
        """保存原神 UnlockerIsland 插件配置；若定位到 DLL，顺带同步插件 config.ini。"""
        try:
            from ...runtime.genshin_unlocker import (
                normalize_config,
                resolve_dll_path,
                resolve_island_lite_dll_path,
                resolve_plugin_config_path,
                sync_plugin_config_ini,
            )
            from ...settings import manager as cm

            raw = json.loads(payload_json or "{}")
            if not isinstance(raw, dict):
                raise ValueError("配置必须是 JSON 对象")
            normalized = normalize_config(raw)
            cm.update_genshin_unlocker_config(normalized)

            # 若自研外部解帧线程已在运行，实时更新目标帧率与后台降帧选项
            try:
                from ...runtime.genshin_fps_unlocker import get_active_unlocker

                get_active_unlocker().update_settings(
                    target_fps=normalized["target_fps"],
                    power_save=normalized["power_save"],
                )
            except Exception as live_exc:
                logger.debug("[Bridge] 实时更新外部解帧参数失败: %s", live_exc)

            synced_note = ""
            if normalized["mode"] in ("island_lite", "fufu_plugin"):
                is_lite = normalized["mode"] == "island_lite"
                dll_path = resolve_island_lite_dll_path() if is_lite else resolve_dll_path(normalized)
                if dll_path is not None:
                    ini_path = resolve_plugin_config_path(dll_path)
                    try:
                        changed, updated = sync_plugin_config_ini(
                            ini_path,
                            normalized,
                            backup=not is_lite,
                        )
                        if changed:
                            synced_note = f"（已同步 {len(updated)} 项到 config.ini）"
                    except Exception as ini_exc:
                        logger.warning("[Bridge] 同步插件 config.ini 失败: %s", ini_exc)
                        synced_note = "（config.ini 同步失败，请检查权限）"
            logger.info("[Bridge] 原神解帧配置已保存: enabled=%s mode=%s fps=%s/%s power_save=%s",
                        normalized["enabled"], normalized["mode"], normalized["fps_unlock"],
                        normalized["target_fps"], normalized["power_save"])
            self._request_toast(f"原神解帧配置已保存{synced_note}", "#3b7d3b")
            return True
        except Exception as exc:
            logger.warning("[Bridge] 保存原神插件配置失败: %s", exc)
            self._request_toast(f"保存失败: {exc}", "#b04b44")
            return False

    @Slot(result=bool)
    def attachGenshinFpsUnlocker(self) -> bool:
        """将自研外部解帧附加到已在运行的 YuanShen.exe。"""
        try:
            from ...runtime.genshin_fps_unlocker import attach_fps_unlock_to_pid
            from ...runtime.genshin_unlocker import normalize_config
            from ...runtime.process_supervisor import ProcessSupervisor
            from ...settings import get_app_config, manager as cm

            app_cfg = get_app_config("GenshinImpact") or {}
            exe_path = str(
                (app_cfg.get("game") or {}).get("exe_path")
                or (app_cfg.get("_discovery") or {}).get("game_exe_path")
                or ""
            ).strip()
            if not exe_path or not os.path.isfile(exe_path):
                self._request_toast("未找到 YuanShen.exe（请先在路径配置中设置原神游戏路径）", "#b04b44")
                return False
            snap = ProcessSupervisor.find_process_snapshot("YuanShen.exe", exact_name=True)
            if snap is None:
                self._request_toast("未检测到运行中的 YuanShen.exe", "#b66f1f")
                return False
            cfg = normalize_config(cm.get_genshin_unlocker_config())
            ok, msg = attach_fps_unlock_to_pid(
                snap.pid,
                exe_path,
                target_fps=cfg["target_fps"],
                power_save=cfg["power_save"],
                logger=logger,
            )
            self._request_toast(msg, "#3b7d3b" if ok else "#b04b44")
            return ok
        except Exception as exc:
            logger.warning("[Bridge] 附加外部解帧异常: %s", exc)
            self._request_toast(f"附加失败: {exc}", "#b04b44")
            return False

    @Slot(result=bool)
    def stopGenshinFpsUnlocker(self) -> bool:
        """停止自研外部解帧守护线程。"""
        try:
            from ...runtime.genshin_fps_unlocker import stop_active_unlocker

            stop_active_unlocker()
            self._request_toast("已停止外部解帧", "#3b7d3b")
            return True
        except Exception as exc:
            logger.warning("[Bridge] 停止外部解帧失败: %s", exc)
            self._request_toast(f"停止失败: {exc}", "#b04b44")
            return False

    @Slot(result=bool)
    def launchGenshinWithUnlocker(self) -> bool:
        """在后台线程用 UnlockerIsland 插件注入方式启动 YuanShen.exe。"""
        if getattr(self, "_genshin_unlocker_busy", False):
            self._request_toast("正在启动原神，请稍候", "#b66f1f")
            return False
        self._genshin_unlocker_busy = True
        threading.Thread(
            target=self._launch_genshin_unlocker_worker,
            name="genshin-unlocker-launch",
            daemon=True,
        ).start()
        return True

    def _launch_genshin_unlocker_worker(self) -> None:
        try:
            from ...runtime.genshin_unlocker import launch_genshin_with_unlocker
            from ...settings import get_app_config

            app_cfg = get_app_config("GenshinImpact") or {}
            exe_path = str(
                (app_cfg.get("game") or {}).get("exe_path")
                or (app_cfg.get("_discovery") or {}).get("game_exe_path")
                or ""
            ).strip()
            if not exe_path or not os.path.isfile(exe_path):
                self._request_toast("未找到 YuanShen.exe（请先在路径配置中设置原神游戏路径）", "#b04b44")
                return
            pid, ok, msg = launch_genshin_with_unlocker(exe_path, logger=logger)
            if ok and pid:
                self._request_toast(f"已注入启动原神 (PID {pid})", "#3b7d3b")
            else:
                self._request_toast(f"注入启动失败: {msg}", "#b04b44")
        except Exception as exc:
            logger.warning("[Bridge] 注入启动原神异常: %s", exc)
            self._request_toast(f"注入启动异常: {exc}", "#b04b44")
        finally:
            self._genshin_unlocker_busy = False
