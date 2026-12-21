# -*- coding: utf-8 -*-
"""「跑完关游戏」GUI 开关回归（2026-12-13）。

锁定：
1. bridge.getPeriodicFlows 回显 close_on_finish（读该流程的 close_process_on_finish，
   读不到按 False 与 run_flow 的代码默认一致）；
2. bridge.savePeriodicCloseSwitches 一个开关写两键（close_process_on_finish +
   close_process_on_fail）、未知流程只告警跳过、坏参数不落盘、其他流程不受影响；
3. QML 离屏实例化 PeriodicFlowSwitchesCard：每行两个开关、renderedCount、
   setCloseSwitch 发出 closeSwitchesChanged 且 payload 只带关闭语义；
4. 接线锚点：AutomationView 接 savePeriodicCloseSwitches、卡片含关闭开关
   objectName 与 setCloseSwitch。

为什么需要这套：close_process_on_* 此前只存在于 flow_configs.json 和代码默认值，
GUI 完全没有入口（2026-12-13 复盘：蓝原月商店两键都是 false，每天跑完游戏 + 官方
启动器都留着）。套件只锁新代码的行为，**不读仓库里的 flow_configs*.json 做断言**
（那两份是运行时可改数据，见 docs/conventions/01-workflow.md 2026-12-10 定案）。

跑法：.venv\\Scripts\\python.exe tests\\suite_periodic_close_switch_20261213.py
"""

import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from sandbox_temp import install  # noqa: E402

install()

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


def _mixin_instance():
    """取 AutomationView mixin 的实例（绕开 QObject 构造，只测槽逻辑）。"""
    from game_auto.ui.bridge_views import automation as automation_mixin

    mixin = automation_mixin.AutomationView.__new__(automation_mixin.AutomationView)
    toasts = []
    mixin._request_toast = lambda msg, color: toasts.append((msg, color))
    return mixin, toasts


def _fake_flow_cfg(mapping):
    def _load(flow_key):
        return mapping.get(flow_key)
    return _load


# ── 1. getPeriodicFlows 回显 ────────────────────────────────────
def test_get_periodic_flows():
    print("== getPeriodicFlows 回显 close_on_finish ==")
    mixin, _ = _mixin_instance()
    fake_rows = [
        {"flow_key": "FLOW_ON", "label": "会关", "cycle": "每月", "game": "甲"},
        {"flow_key": "FLOW_OFF", "label": "不关", "cycle": "每月", "game": "乙"},
        {"flow_key": "FLOW_MISSING", "label": "缺配置", "cycle": "每周", "game": "丙"},
    ]
    cfg_map = {
        "FLOW_ON": {"close_process_on_finish": True, "close_process_on_fail": True},
        "FLOW_OFF": {"close_process_on_finish": False, "close_process_on_fail": True},
        # FLOW_MISSING 故意不提供 → 按代码默认 False
    }
    with patch("game_auto.runtime.task_batch_runner.iter_periodic_flows",
               return_value=fake_rows), \
            patch("game_auto.runtime.background_template_runner.is_periodic_flow_enabled",
                  return_value=True), \
            patch("game_auto.runtime.foreground_flow_runner._load_flow_config",
                  _fake_flow_cfg(cfg_map)):
        rows = json.loads(mixin.getPeriodicFlows())

    by_key = {r["flow_key"]: r for r in rows}
    check("三条流程全部返回", len(rows) == 3, str([r.get("flow_key") for r in rows]))
    check("原字段保留（label/cycle/game/enabled）",
          all(by_key[k].get("label") and by_key[k].get("cycle") and by_key[k].get("game")
              and by_key[k].get("enabled") is True for k in by_key),
          str(by_key))
    check("close_on_finish=true 回显 True", by_key["FLOW_ON"]["close_on_finish"] is True,
          str(by_key["FLOW_ON"]))
    check("close_on_finish=false 回显 False", by_key["FLOW_OFF"]["close_on_finish"] is False,
          str(by_key["FLOW_OFF"]))
    check("缺配置按代码默认 False", by_key["FLOW_MISSING"]["close_on_finish"] is False,
          str(by_key["FLOW_MISSING"]))


def test_get_periodic_flows_degrade():
    print("== getPeriodicFlows 单条读失败降级 ==")
    mixin, _ = _mixin_instance()
    rows_cfg = [
        {"flow_key": "FLOW_BROKEN", "label": "坏", "cycle": "每月", "game": "甲"},
        {"flow_key": "FLOW_OK", "label": "好", "cycle": "每月", "game": "乙"},
    ]

    def flaky_load(flow_key):
        if flow_key == "FLOW_BROKEN":
            raise RuntimeError("boom")
        return {"close_process_on_finish": True}

    with patch("game_auto.runtime.task_batch_runner.iter_periodic_flows",
               return_value=rows_cfg), \
            patch("game_auto.runtime.background_template_runner.is_periodic_flow_enabled",
                  return_value=True), \
            patch("game_auto.runtime.foreground_flow_runner._load_flow_config", flaky_load):
        rows = json.loads(mixin.getPeriodicFlows())
    by_key = {r["flow_key"]: r for r in rows}
    check("坏流程不拖垮整表", len(rows) == 2, str(len(rows)))
    check("坏流程按默认 False", by_key["FLOW_BROKEN"]["close_on_finish"] is False)
    check("好流程照常回显", by_key["FLOW_OK"]["close_on_finish"] is True)


# ── 2. savePeriodicCloseSwitches ────────────────────────────────
def _write_flow_file(payload):
    tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    with tmp as f:
        json.dump(payload, f, ensure_ascii=False)
    return Path(tmp.name)


def test_save_slot():
    print("== savePeriodicCloseSwitches 写两键 ==")
    mixin, toasts = _mixin_instance()
    base = {
        "FLOW_A": {"close_process_on_finish": False, "close_process_on_fail": False,
                   "steps": [{"name": "x", "action": "press_key"}]},
        "FLOW_B": {"close_process_on_finish": True, "close_process_on_fail": False},
        "FLOW_C": {"enabled": True},
    }
    path = _write_flow_file(base)

    with patch("game_auto.settings.paths.ensure_flow_config_path", lambda: path):
        mixin.savePeriodicCloseSwitches(json.dumps([
            {"flow_key": "FLOW_A", "close_on_finish": True},
            {"flow_key": "FLOW_B", "close_on_finish": True},
            {"flow_key": "NO_SUCH_FLOW", "close_on_finish": False},
        ], ensure_ascii=False))

    saved = json.loads(path.read_text(encoding="utf-8"))
    check("成功 toast", any("已保存" in msg for msg, _ in toasts), str(toasts))
    check("finish 被写成 True", saved["FLOW_A"]["close_process_on_finish"] is True, str(saved["FLOW_A"]))
    check("fail 同步写成 True", saved["FLOW_A"]["close_process_on_fail"] is True, str(saved["FLOW_A"]))
    check("原 fail=false 的也一并改成 True", saved["FLOW_B"]["close_process_on_fail"] is True,
          str(saved["FLOW_B"]))
    check("未知流程不凭空建条目", "NO_SUCH_FLOW" not in saved, str(list(saved)))
    check("未列出的流程不受影响", saved["FLOW_C"] == {"enabled": True}, str(saved.get("FLOW_C")))
    check("其他键原样保留", saved["FLOW_A"].get("steps") == base["FLOW_A"]["steps"],
          str(saved["FLOW_A"].get("steps")))

    # 关闭开关（false）同样写两键
    with patch("game_auto.settings.paths.ensure_flow_config_path", lambda: path):
        mixin.savePeriodicCloseSwitches(json.dumps([{"flow_key": "FLOW_A", "close_on_finish": False}]))
    saved = json.loads(path.read_text(encoding="utf-8"))
    check("关闭时两键都落 false",
          saved["FLOW_A"]["close_process_on_finish"] is False
          and saved["FLOW_A"]["close_process_on_fail"] is False, str(saved["FLOW_A"]))
    path.unlink(missing_ok=True)


def test_save_slot_guard():
    print("== savePeriodicCloseSwitches 参数守卫 ==")
    mixin, toasts = _mixin_instance()
    path = _write_flow_file({"FLOW_A": {"close_process_on_finish": False}})
    before = path.read_text(encoding="utf-8")

    with patch("game_auto.settings.paths.ensure_flow_config_path", lambda: path):
        mixin.savePeriodicCloseSwitches("not-json")
        mixin.savePeriodicCloseSwitches(json.dumps({"flow_key": "FLOW_A"}))  # 非数组

    check("坏 JSON 不落盘", path.read_text(encoding="utf-8") == before)
    check("坏 JSON 提示解析失败", any("解析失败" in m for m, _ in toasts), str(toasts))
    check("非数组提示格式错误", any("格式错误" in m for m, _ in toasts), str(toasts))
    path.unlink(missing_ok=True)


# ── 3. QML 离屏实例化 ───────────────────────────────────────────
def test_qml_offscreen():
    print("== QML 离屏实例化（PeriodicFlowSwitchesCard 双开关）==")
    try:
        from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQuick import QQuickView
        from pyhuskarui.husapp import HusApp
        import pyhuskarui.qml_rc  # noqa: F401
        import pyhuskarui.resources_rc  # noqa: F401
        import pyhuskarui.shaders_rc  # noqa: F401
    except ImportError as exc:
        print(f"  SKIP QML 离屏（PySide6/pyhuskarui 不可用: {exc}）")
        return

    QML_DIR = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
    messages = []
    qInstallMessageHandler(lambda mode, ctx, msg: messages.append(str(msg)))
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    view = QQuickView()
    HusApp.initialize(view.engine())
    view.engine().addImportPath(str(QML_DIR))
    view.engine().addImportPath(str(QML_DIR / "components"))
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setSource(QUrl.fromLocalFile(
        str(QML_DIR / "components" / "PeriodicFlowSwitchesCard.qml")))
    end = time.time() + 500 / 1000.0
    while time.time() < end:
        app.processEvents()

    load_errors = [m for m in messages if "error" in m.lower() or "TypeError" in m]
    check("QML 无加载错误", not load_errors, "; ".join(load_errors[:3]))
    root = view.rootObject()
    if root is None:
        check("QML 根对象创建", False, f"rootObject is None; messages={messages[:6]}")
        return
    check("QML 根对象创建", True)

    flows = [
        {"flow_key": "FLOW_A", "label": "会关", "cycle": "每月", "game": "甲",
         "enabled": True, "close_on_finish": True},
        {"flow_key": "FLOW_B", "label": "不关", "cycle": "每月", "game": "乙",
         "enabled": True, "close_on_finish": False},
    ]
    root.setProperty("flows", flows)
    end = time.time() + 300 / 1000.0
    while time.time() < end:
        app.processEvents()

    check("两行开关渲染（renderedCount）", root.property("renderedCount") == 2,
          str(root.property("renderedCount")))
    close_item = root.findChild(QObject, "periodicCloseSwitch_FLOW_A")
    if close_item is None:
        from PySide6.QtQuick import QQuickItem

        def walk_visual(item):
            yield item
            if isinstance(item, QQuickItem):
                for child in item.childItems():
                    yield from walk_visual(child)

        for item in walk_visual(root):
            if item.objectName() == "periodicCloseSwitch_FLOW_A":
                close_item = item
                break
    check("每行有「跑完关游戏」开关", close_item is not None)
    if close_item is not None:
        check("关闭开关初始状态来自 close_on_finish",
              bool(close_item.property("checked")) is True, str(close_item.property("checked")))

    payloads = []
    root.closeSwitchesChanged.connect(lambda p: payloads.append(p))
    hit = root.setCloseSwitch("FLOW_B", True)
    end = time.time() + 300 / 1000.0
    while time.time() < end:
        app.processEvents()
    check("setCloseSwitch 命中并发出 closeSwitchesChanged",
          bool(hit) and len(payloads) >= 1, f"hit={hit} payloads={len(payloads)}")
    if payloads:
        payload = json.loads(payloads[-1])
        echo = {r["flow_key"]: r["close_on_finish"] for r in payload}
        check("payload 只带关闭语义且为布尔",
              len(payload) == 2 and all(isinstance(v, bool) for v in echo.values()), str(echo))
        check("切换后的状态反映在 payload", echo.get("FLOW_B") is True, str(echo))
        check("未切换项保持原值", echo.get("FLOW_A") is True, str(echo))

    enabled_payloads = []
    root.switchesChanged.connect(lambda p: enabled_payloads.append(p))
    hit2 = root.setSwitch("FLOW_A", False)
    end = time.time() + 300 / 1000.0
    while time.time() < end:
        app.processEvents()
    check("启用开关信号未受影响", bool(hit2) and len(enabled_payloads) >= 1)
    if enabled_payloads:
        echo2 = {r["flow_key"]: r["enabled"] for r in json.loads(enabled_payloads[-1])}
        check("启用 payload 仍只带 enabled", echo2.get("FLOW_A") is False, str(echo2))
    view.close()


# ── 4. 接线锚点 ────────────────────────────────────────────────
def test_wiring_anchors():
    print("== 接线锚点 ==")
    from game_auto.ui.bridge_views import automation as automation_mixin

    check("mixin 提供 savePeriodicCloseSwitches",
          hasattr(automation_mixin.AutomationView, "savePeriodicCloseSwitches"))
    check("mixin 提供 getPeriodicFlows",
          hasattr(automation_mixin.AutomationView, "getPeriodicFlows"))

    # 2026-12-21：周期流程卡从自动化主页迁到「一条龙配置」页（StaminaConfigView）
    views_dir = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "views"
    qml = (views_dir / "StaminaConfigView.qml").read_text(encoding="utf-8")
    auto_qml = (views_dir / "AutomationView.qml").read_text(encoding="utf-8")
    check("QML 接 savePeriodicCloseSwitches", "bridge.savePeriodicCloseSwitches(" in qml)
    check("QML 接 onCloseSwitchesChanged", "onCloseSwitchesChanged" in qml)
    check("自动化主页不再接周期关闭开关", "savePeriodicCloseSwitches" not in auto_qml)

    card = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "components" /
            "PeriodicFlowSwitchesCard.qml").read_text(encoding="utf-8")
    check("卡片含关闭开关 objectName 锚点", "periodicCloseSwitch_" in card)
    check("卡片含 setCloseSwitch 可测面", "function setCloseSwitch" in card)
    check("卡片声明 closeSwitchesChanged 信号", "signal closeSwitchesChanged" in card)

    # 行为锚点：开关映射的就是 run_flow 真正读的两个键，别改成别的键名
    from game_auto.runtime import foreground_flow_runner as ffr
    src = __import__("inspect").getsource(ffr.run_flow)
    check("run_flow 读 close_process_on_finish", "close_process_on_finish" in src)
    check("run_flow 读 close_process_on_fail", "close_process_on_fail" in src)


def main():
    logging.basicConfig(level=logging.ERROR)
    test_get_periodic_flows()
    test_get_periodic_flows_degrade()
    test_save_slot()
    test_save_slot_guard()
    test_qml_offscreen()
    test_wiring_anchors()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
