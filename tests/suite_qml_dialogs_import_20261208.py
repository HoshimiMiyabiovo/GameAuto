# -*- coding: utf-8 -*-
"""QtQuick.Dialogs 导入回归（2026-12-08）。

背景：切到「脚本管理 / 磁盘管理 / 抽卡」等页时，控制台每页刷 11 行
    Cannot install element 'MessageDialog' into protected module 'QtQuick.Dialogs' version '6'
    module "QtQuick.Dialogs" plugin "qtquickdialogsplugin" not found
根因：QtQuick.Dialogs 是 Qt 的「受保护模块」，FileDialog/MessageDialog 等类型只能由 C++
插件 qtquickdialogsplugin 注册。引擎默认 import 路径把 qrc:/qt-project.org/imports 排在
PySide6/qml 之前；该模块的 QML 被编进 Qt6QuickDialogs2 的资源，一旦被其它 Qt 组件提前
加载而在 qrc 侧出现 QtQuick/Dialogs，就会被那份「没有插件」的 qmldir 命中 → 装类型被拒、
插件也找不到。修法见 app/gui.py：把 PySide6/qml 顶到 import 路径最前 + 启动预编译一次。

本套件锁定：
1. 静态：`import QtQuick.Dialogs` 的文件必须真的用到对话框类型（白导入就是纯刷警告）；
2. 顺序：PySide6/qml 必须排在 qrc:/qt-project.org/imports 之前（磁盘模块优先）；
3. 动态：按 gui.py 的路径顺序离屏编译全部 import 该模块的视图，输出里不许再出现
   protected module / qtquickdialogsplugin not found。

跑法：.venv\\Scripts\\python.exe tests\\suite_qml_dialogs_import_20261208.py
（脚本自己设 QT_QPA_PLATFORM=offscreen，不弹窗）
"""

import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from PySide6.QtCore import QLibraryInfo, QUrl, qInstallMessageHandler  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QML_DIR = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
VIEWS_DIR = QML_DIR / "views"
DIALOG_TYPES = ("FileDialog", "FolderDialog", "MessageDialog", "ColorDialog", "FontDialog")
IMPORT_RE = re.compile(r"^\s*import\s+QtQuick\.Dialogs\s*$", re.MULTILINE)
USAGE_RE = re.compile(r"\b(" + "|".join(DIALOG_TYPES) + r")\b")

FAILURES = []
MESSAGES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def qml_files_importing_dialogs():
    return [p for p in sorted(QML_DIR.rglob("*.qml")) if IMPORT_RE.search(p.read_text(encoding="utf-8"))]


def static_scan():
    print("[1] 静态：import QtQuick.Dialogs 必须有用到对话框类型")
    files = qml_files_importing_dialogs()
    check("有视图 import QtQuick.Dialogs", len(files) > 0, "扫描到 0 个文件")
    for path in files:
        text = path.read_text(encoding="utf-8")
        used = sorted(set(m.group(1) for m in USAGE_RE.finditer(text)))
        check(f"{path.name} 有对话框用法", bool(used), "只有 import、没有任何对话框类型 → 删掉这行 import")
    return files


def build_engine():
    qInstallMessageHandler(lambda mode, ctx, msg: MESSAGES.append(msg))
    app = QApplication.instance() or QApplication(sys.argv)
    from pyhuskarui.husapp import HusApp

    engine = QQmlApplicationEngine()
    HusApp.initialize(engine)
    # 与 app/gui.py 一致：PySide6 的 qml 目录必须顶到最前（addImportPath 是前插）
    engine.addImportPath(QLibraryInfo.path(QLibraryInfo.QmlImportsPath))
    engine.addImportPath(str(QML_DIR))
    return app, engine


def check_order(engine):
    print("[2] 顺序：磁盘模块必须排在 qrc 之前")
    paths = engine.importPathList()
    pyside = QLibraryInfo.path(QLibraryInfo.QmlImportsPath)
    try:
        i_pyside = paths.index(pyside)
    except ValueError:
        check("PySide6/qml 在 import 路径里", False, str(paths))
        return
    qrc = [i for i, p in enumerate(paths) if p.startswith("qrc:/qt-project.org/imports")]
    check("PySide6/qml 排在 qrc:/qt-project.org/imports 之前", not qrc or i_pyside < qrc[0],
          f"pyside={i_pyside} qrc={qrc} paths={paths}")


def check_runtime(engine, files):
    print("[3] 动态：按 gui.py 顺序编译，不许出现受保护模块/插件缺失警告")
    probe = QQmlComponent(engine)
    probe.setData(
        b"import QtQuick\nimport QtQuick.Dialogs\nQtObject {}\n",
        QUrl("qrc:/game_auto_probe_qtquick_dialogs.qml"),
    )
    check("QtQuick.Dialogs 预编译通过", not probe.isError(),
          "; ".join(e.toString() for e in probe.errors()[:2]))

    MESSAGES.clear()
    for path in files:
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(path)))
        comp.status()  # 触发同步编译
        bad = [m for m in MESSAGES if "protected module" in m or "qtquickdialogsplugin" in m]
        check(f"{path.name} 无受保护模块警告", not bad, str(bad[:2]))


def main():
    files = static_scan()
    app, engine = build_engine()
    check_order(engine)
    check_runtime(engine, files)

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项 → {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)   # Qt 退出时线程/引擎清理会卡住，直接走
