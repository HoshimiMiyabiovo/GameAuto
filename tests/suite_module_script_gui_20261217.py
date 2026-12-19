# -*- coding: utf-8 -*-
"""独立 ok-script 工程（因缘精灵 ok-hna / 白银之城 ok-sp）GUI 开关回归（2026-12-17）。

脚本管理页新增「独立脚本启动」卡：开关直启工程自带 .venv 跑 start_gui.py，
关闭即结束该脚本进程（与鸣潮专项页「内置 ok-ww」同一交互）。本套件覆盖：
1. 工程/解释器解析：app_config.<app>.module_mode → root/python_exe/entry；
2. ok-script 实例锁 owner 文件识别（只认 mode=gui、executable 匹配、create_time 校验）；
3. 命令行兜底识别（python/pythonw + 本工程 start_gui.py，不误伤一条龙 runner）；
4. bridge 槽 result 声明 / 互斥护栏 / QML 接线源码检查；
5. 脚本管理页离屏加载（stub bridge：状态同步到开关、busy 期间不拨回、开关下发桥接）。
"""

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.ui.bridge_views.tool_manager import (  # noqa: E402
    _is_module_script_gui_process,
    _ok_script_gui_owner_pids,
    resolve_module_script_gui_paths,
)

FAILURES = []


class _TempDir:
    """TemporaryDirectory 清理在本机 Windows 偶发 WinError 145（目录非空），
    改成 best-effort 重试清理，不把环境抖动算成用例失败。"""

    def __enter__(self):
        self.path = Path(tempfile.mkdtemp(prefix="case_"))
        return self.path

    def __exit__(self, *exc):
        for _ in range(3):
            shutil.rmtree(self.path, ignore_errors=True)
            if not self.path.exists():
                break
            time.sleep(0.2)
        return False


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _make_project(root: Path) -> Path:
    (root / ".venv" / "Scripts").mkdir(parents=True, exist_ok=True)
    (root / ".venv" / "Scripts" / "python.exe").write_bytes(b"x")
    (root / "start_gui.py").write_text("print('x')\n", encoding="utf-8")
    (root / "config.py").write_text("config = {}\n", encoding="utf-8")
    return root


def test_resolve():
    print("[1] 工程/解释器解析")
    with _TempDir() as tmp:
        tmp = Path(tmp)
        hna = _make_project(tmp / "ok-hna")
        cfg = {"module_mode": {"runtime_root": str(hna),
                               "python_exe": str(hna / ".venv" / "Scripts" / "python.exe")}}
        paths = resolve_module_script_gui_paths("ok-hna", cfg)
        check("解析 ok-hna", paths and paths["root"] == hna.resolve() and paths["key"] == "ok-hna", paths)
        check("入口 start_gui.py 指对",
              paths and paths["entry"] == (hna / "start_gui.py").resolve())
        check("标题带中文名", paths and paths["title"] == "因缘精灵（ok-hna）", paths and paths["title"])

        # 没配 python_exe → 回落到工程自带 .venv
        paths = resolve_module_script_gui_paths("ok-hna", {"module_mode": {"runtime_root": str(hna)}})
        check("缺 python_exe 回落 .venv", paths and paths["python_exe"].name == "python.exe")

        # 缺 start_gui.py / 空 runtime_root / 未知 key → None
        sparse = tmp / "ok-sp"
        sparse.mkdir()
        check("缺 start_gui.py 不认",
              resolve_module_script_gui_paths("ok-sp", {"module_mode": {"runtime_root": str(sparse)}}) is None)
        check("空 runtime_root 不认",
              resolve_module_script_gui_paths("ok-hna", {"module_mode": {"runtime_root": ""}}) is None)
        check("未知 key 不认", resolve_module_script_gui_paths("ok-ww", cfg) is None)
    print("[1] 通过")


def test_owner_file():
    print("[2] 实例锁 owner 文件识别")
    import psutil

    with _TempDir() as tmp:
        tmp = Path(tmp)
        root = _make_project(tmp / "ok-sp")
        paths = {"root": root.resolve(),
                 "python_exe": (root / ".venv" / "Scripts" / "python.exe").resolve(),
                 "entry": (root / "start_gui.py").resolve()}
        lock_dir = tmp / "lock"
        lock_dir.mkdir()
        me = psutil.Process()
        owner = lock_dir / "ok-script-gui.pid"

        def write_owner(**kw):
            info = {"pid": me.pid, "create_time": me.create_time(),
                    "executable": str(paths["python_exe"]), "mode": "gui"}
            info.update(kw)
            owner.write_text(json.dumps(info), encoding="ascii")

        write_owner()
        check("mode=gui 命中当前进程", _ok_script_gui_owner_pids(paths, lock_dir) == [me.pid])
        write_owner(mode="console")
        check("console owner 不算 GUI", _ok_script_gui_owner_pids(paths, lock_dir) == [])
        write_owner(executable=r"X:\other\.venv\Scripts\python.exe")
        check("别的工程不命中", _ok_script_gui_owner_pids(paths, lock_dir) == [])
        write_owner(create_time=me.create_time() - 60)
        check("create_time 不符（PID 复用）不命中",
              _ok_script_gui_owner_pids(paths, lock_dir) == [])
        write_owner(pid=2147483646, create_time=0)
        check("死 PID 不命中", _ok_script_gui_owner_pids(paths, lock_dir) == [])
        owner.write_text("{not json", encoding="ascii")
        check("坏文件不炸", _ok_script_gui_owner_pids(paths, lock_dir) == [])
    print("[2] 通过")


def test_process_filter():
    print("[3] 命令行兜底识别")
    base = Path(r"X:\labs\ok-sp")
    paths = {"root": base, "python_exe": base / ".venv" / "Scripts" / "python.exe",
             "entry": base / "start_gui.py"}
    check("python.exe + 全路径 start_gui.py 命中",
          _is_module_script_gui_process(
              "python.exe", f'"{paths["python_exe"]}" "{paths["entry"]}"', paths))
    check("pythonw.exe 也认",
          _is_module_script_gui_process("pythonw.exe", str(paths["entry"]), paths))
    check("cd 工程根后相对启动也认",
          _is_module_script_gui_process("python.exe", f'{paths["python_exe"]} start_gui.py', paths))
    check("一条龙 runner.py 不命中",
          not _is_module_script_gui_process(
              "python.exe", f'{paths["python_exe"]} runner.py --runtime-root "{base}"', paths))
    check("同名的别的工程不命中",
          not _is_module_script_gui_process(
              "python.exe", r"X:\other\ok-sp\start_gui.py", paths))
    check("非 python 进程不命中",
          not _is_module_script_gui_process(
              "notepad.exe", str(paths["entry"]), paths))
    check("空命令行不命中", not _is_module_script_gui_process("python.exe", "", paths))
    print("[3] 通过")


def test_wiring():
    print("[4] bridge / QML 接线")
    tm_src = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "bridge_views" / "tool_manager.py").read_text(
        encoding="utf-8")
    check("状态槽声明 result",
          "@Slot(result=str)\n    def getModuleScriptGuiStates" in tm_src)
    check("开关槽声明 result",
          "@Slot(str, bool, result=bool)\n    def setModuleScriptGuiEnabled" in tm_src)
    check("一条龙运行中拦截", '_is_running' in tm_src and "一条龙任务运行中，暂不能启停" in tm_src)
    check("两个脚本都在目标表里", '"ok-hna"' in tm_src and '"ok-sp"' in tm_src)
    bridge_src = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "bridge.py").read_text(encoding="utf-8")
    check("busy 状态已初始化", "self._module_gui_busy: Dict[str, bool] = {}" in bridge_src)
    qml_src = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "views" / "ToolManagerView.qml").read_text(
        encoding="utf-8")
    check("QML 使用 HusSwitch", "HusSwitch {" in qml_src)
    check("QML 调状态槽", "bridge.getModuleScriptGuiStates()" in qml_src)
    check("QML 调启停槽", "bridge.setModuleScriptGuiEnabled(" in qml_src)
    check("QML 轮询定时器", "moduleGuiTimer" in qml_src)
    print("[4] 通过")


def test_qml_load():
    print("[5] 脚本管理页离屏加载（stub bridge）")
    from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent, QQmlEngine, QQmlExpression
    from pyhuskarui.husapp import HusApp

    states = {"json": json.dumps([
        {"key": "ok-hna", "title": "因缘精灵（ok-hna）", "installed": True, "running": False,
         "pid": 0, "root": r"E:/x/ok-hna", "busy": False},
        {"key": "ok-sp", "title": "白银之城（ok-sp）", "installed": True, "running": True,
         "pid": 4321, "root": r"E:/x/ok-sp", "busy": False},
    ], ensure_ascii=False)}
    calls = {"set": []}

    class _Bridge(QObject):
        toolInstallChanged = Signal(str)
        scriptVersionsChanged = Signal(str)
        isRunningChanged = Signal(bool)

        @Property(bool, notify=isRunningChanged)
        def isRunning(self):
            return False

        @Slot(result=str)
        def getToolManagerData(self):
            return "[]"

        @Slot(result=str)
        def getModuleScriptGuiStates(self):
            return states["json"]

        @Slot(str, bool, result=bool)
        def setModuleScriptGuiEnabled(self, key, on):
            calls["set"].append((key, on))
            return True

        @Slot(str)
        def installTool(self, tool_key):
            pass

        @Slot(str)
        def cancelInstall(self, tool_key):
            pass

        @Slot(str, result=bool)
        def setToolInstallRoot(self, path):
            return True

        @Slot(str, str, result=bool)
        def setToolOverridePath(self, tool_key, path):
            return True

    app = QGuiApplication.instance() or QGuiApplication([])
    engine = QQmlApplicationEngine()
    HusApp.initialize(engine)
    bridge = _Bridge()
    bridge.setParent(engine)
    engine.rootContext().setContextProperty("bridge", bridge)
    comp = QQmlComponent(engine)
    comp.loadUrl(QUrl.fromLocalFile(
        str(PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "views" / "ToolManagerView.qml")))
    obj = comp.create()
    errors = [e.toString() for e in comp.errors()]
    check("QML 无语法错误", obj is not None and not errors, errors[:3])
    if obj is None:
        return

    ctx = QQmlEngine.contextForObject(obj)

    def ev(expr):
        value = QQmlExpression(ctx, obj, expr).evaluate()
        return value[0] if isinstance(value, tuple) else value

    def inspect():
        try:
            check("两行脚本开关", ev("moduleGuiRepeater.count") == 2, ev("moduleGuiRepeater.count"))
            check("ok-hna 未运行 → 开关关闭",
                  ev("moduleGuiRepeater.itemAt(0).switchChecked") is False)
            check("ok-sp 运行中 → 开关打开",
                  ev("moduleGuiRepeater.itemAt(1).switchChecked") is True)
            check("状态文案带中文名",
                  "因缘精灵" in str(ev("moduleGuiRepeater.itemAt(0).state.title")))

            # 状态同步：ok-hna 变成运行中
            states["json"] = json.dumps([
                {"key": "ok-hna", "title": "因缘精灵（ok-hna）", "installed": True, "running": True,
                 "pid": 777, "root": r"E:/x/ok-hna", "busy": False},
                {"key": "ok-sp", "title": "白银之城（ok-sp）", "installed": True, "running": False,
                 "pid": 0, "root": r"E:/x/ok-sp", "busy": False},
            ], ensure_ascii=False)
            ev("refreshModuleGuis()")
            check("状态同步到开关（ok-hna 开）",
                  ev("moduleGuiRepeater.itemAt(0).switchChecked") is True)
            check("状态同步到开关（ok-sp 关）",
                  ev("moduleGuiRepeater.itemAt(1).switchChecked") is False)

            # busy 期间不把开关拨回去
            states["json"] = json.dumps([
                {"key": "ok-hna", "title": "因缘精灵（ok-hna）", "installed": True, "running": False,
                 "pid": 0, "root": r"E:/x/ok-hna", "busy": True},
                {"key": "ok-sp", "title": "白银之城（ok-sp）", "installed": True, "running": False,
                 "pid": 0, "root": r"E:/x/ok-sp", "busy": False},
            ], ensure_ascii=False)
            ev("refreshModuleGuis()")
            check("busy 期间开关保持原态",
                  ev("moduleGuiRepeater.itemAt(0).switchChecked") is True)
            check("busy 状态传给开关 loading",
                  ev("moduleGuiRepeater.itemAt(0).switchLoading") is True)

            ev("toggleModuleGui('ok-hna', false)")
            check("开关下发到桥接", calls["set"] == [("ok-hna", False)], calls["set"])
        finally:
            app.quit()

    QTimer.singleShot(700, inspect)
    app.exec()


def main():
    workdir = tempfile.mkdtemp(prefix="ga_module_gui_")
    os.chdir(workdir)
    try:
        test_resolve()
        test_owner_file()
        test_process_filter()
        test_wiring()
        test_qml_load()
    finally:
        os.chdir(PROJECT_ROOT)
        shutil.rmtree(workdir, ignore_errors=True)
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
