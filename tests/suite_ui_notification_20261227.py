# -*- coding: utf-8 -*-
"""全局 Toast 通知可见性 + 蓝色星原悠悠采集器「未选程序点启动」反馈回归（2026-12-27）。

背景：用户实报抽卡页「启动」开关点了没反应。根因是 Main.qml 的全局
HusNotification 只写了 top/right 锚点、没有尺寸，Item 宽高为 0 → 内部
RowLayout 宽度算成 -24 并被 clip，所有 toast（含「未选择悠悠采集器程序…」）
实际都弹不出来；同时未选 exe 时开关只会弹回、没有后续动作。

覆盖：
1. Main.qml 的全局通知层铺满标题栏下方内容区，触发 toast 后消息文本宽高 > 0；
2. 未选 exe 点「启动」开关：发出「未选择…」提示、开关弹回并直接打开选程序对话框；
3. 全链路零 QML 绑定/引用错误。

跑法：.venv\\Scripts\\python.exe tests\\suite_ui_notification_20261227.py
"""

import os
import sys
import time
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _find_visual(node, name, out=None):
    if out is None:
        out = []
    if node is None:
        return out
    if node.objectName() == name:
        out.append(node)
    for child in node.childItems():
        _find_visual(child, name, out)
    return out


def _collect_texts(node, needle, out=None):
    if out is None:
        out = []
    try:
        text = node.property("text")
    except Exception:
        text = None
    if isinstance(text, str) and needle in text:
        out.append((text, float(node.width()), float(node.height())))
    for child in node.childItems():
        _collect_texts(child, needle, out)
    return out


def main():
    from PySide6.QtCore import QObject, QPoint, QPointF, Qt, QtMsgType, QUrl, qInstallMessageHandler
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    qml_errors = []

    def _msg_handler(mode, _ctx, msg):
        text = str(msg or "")
        if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            low = text.lower()
            if any(k in low for k in (
                "referenceerror", "typeerror", "unable to assign", "cannot assign",
                "syntax error", "is not a type", "cannot load library",
            )):
                qml_errors.append(text)

    qInstallMessageHandler(_msg_handler)
    app = QApplication.instance() or QApplication(sys.argv)

    from pyhuskarui.husapp import HusApp
    from game_auto.settings import manager as settings_manager
    from game_auto.ui.bridge import UiBridge
    from game_auto.ui.theme import apply_tokens_to_engine

    def _pump(seconds=0.1):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    engine = QQmlApplicationEngine()
    HusApp.initialize(engine)
    bridge = UiBridge()
    engine.rootContext().setContextProperty("bridge", bridge)
    apply_tokens_to_engine(engine)
    qml_dir = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
    engine.addImportPath(str(qml_dir))
    engine.load(QUrl.fromLocalFile(str(qml_dir / "Main.qml")))
    root = engine.rootObjects()[0] if engine.rootObjects() else None
    check("Main.qml 加载成功", root is not None)
    if root is None:
        return 1

    try:
        _pump(1.5)
        # 本机真实活动数据可能在启动时弹出强提醒模态（会拦截离屏点击），先关闭
        root.setProperty("activityModalOpen", False)
        _pump(0.2)

        print("\n[1] 全局通知层尺寸与文本可见")
        needle = "回归提示：未选择悠悠采集器程序"
        bridge.toastRequested.emit(needle, "#b66f1f")
        _pump(0.6)
        notif_roots = _find_visual(root.contentItem(), "__HusNotification__")
        check("全局通知层存在", len(notif_roots) == 1, len(notif_roots))
        notif = notif_roots[0] if notif_roots else None
        if notif is not None:
            nw, nh = float(notif.width()), float(notif.height())
            check("通知层宽高非零（修复前为 0×0）", nw >= 300 and nh >= 200, f"{nw}x{nh}")
            check("通知层位于标题栏下方", float(notif.y()) >= 30, f"y={notif.y()}")
            check("通知层靠右铺开", float(notif.x()) + nw >= float(root.width()) - 2,
                  f"x={notif.x()} w={nw} win={root.width()}")
        texts = _collect_texts(notif, "未选择悠悠采集器程序") if notif is not None else []
        check("toast 消息文本已渲染且宽高非零",
              bool(texts) and all(w > 100 and h > 10 for _t, w, h in texts), texts[:2])

        print("\n[2] 未选 exe 点「启动」开关：提示 + 弹回 + 直接打开选程序对话框")
        toasts = []
        bridge.toastRequested.connect(lambda m, _c: toasts.append(m))
        empty_yoyo = {"exe_path": ""}
        # 固定测试条件：不读本机 app_config 里可能存在的 exe_path
        with mock.patch.object(settings_manager, "get_azur_yoyo_config", return_value=empty_yoyo):
            bridge.switchView("gacha")
            switch_item = None
            end = time.time() + 6.0
            while time.time() < end:
                app.processEvents()
                hits = _find_visual(root.contentItem(), "azurYoyoSwitch")
                if hits:
                    switch_item = hits[0]
                    break
                time.sleep(0.01)
            check("抽卡页悠悠开关已加载", switch_item is not None)
            gv = root.findChild(QObject, "gachaView")
            check("抽卡视图对象存在", gv is not None)
            if switch_item is None or gv is None:
                return 1

            root.setProperty("activityModalOpen", False)
            # 真库卡池数据会把悠悠行顶到折叠线下方（开关 y≈1062），离屏窗口加高
            # 让整行落在可视区域内再点击（不依赖滚轮事件）。
            root.setProperty("height", 1400)
            gv.setProperty("selectedGame", "azur_promilia")
            gv.setProperty("hub", {
                "game_code": "azur_promilia", "label": "蓝色星原", "high_label": "5★",
                "pools": [], "recent": [], "top_items": [], "accounts": [], "games": [],
                "overview": {}, "source_note": "",
            })
            _pump(1.0)
            check("开关默认未选中", switch_item.property("checked") is False,
                  switch_item.property("checked"))
            center = switch_item.mapToScene(
                QPointF(switch_item.width() / 2, switch_item.height() / 2))
            check("开关位于可见窗口内",
                  0 < center.x() < root.width() and 0 < center.y() < root.height(), center)
            QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier,
                             QPoint(int(center.x()), int(center.y())))
            _pump(0.8)
            check("点击后发出「未选择悠悠采集器程序」提示",
                  any("未选择悠悠采集器程序" in m for m in toasts), toasts)
            check("未选 exe 时开关保持关闭（弹回）", switch_item.property("checked") is False,
                  switch_item.property("checked"))

            dlg = None
            for child in gv.children():
                if "FileDialog" in child.metaObject().className():
                    title = str(child.property("title") or "")
                    if "选择悠悠采集器程序" in title:
                        dlg = child
                        break
            check("选程序对话框对象存在", dlg is not None)
            check("点击「启动」后直接打开选程序对话框",
                  dlg is not None and dlg.property("visible") is True,
                  dlg.property("visible") if dlg is not None else None)
            if dlg is not None and dlg.property("visible"):
                dlg.close()
                _pump(0.2)

        check("QML 运行期零绑定/引用错误", qml_errors == [], qml_errors[:5])
    finally:
        engine.deleteLater()

    print("\n" + "=" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print("  -", name)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
