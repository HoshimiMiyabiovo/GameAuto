# -*- coding: utf-8 -*-
"""周期门控流程 GUI 开关回归（2026-12-12）。

锁定：
1. is_periodic_flow_enabled 三级回落：app_config.periodic_flow_switches 显式
   配置优先 → flow_configs.enabled（外部脚本接管语义）→ default；
2. iter_periodic_flows 注册表完整（15 条，字段与周期标签正确；2026-12-20 异环
   猎人交易所 NTE_VERSION_SHOP 入表后由 11→12，2026-12-24 异环版本七日签到
   NTE_VERSION_SIGNIN 入表后由 12→13，崩铁版本七日签到 HSR_VERSION_SIGNIN 入表后由 13→14，
   2026-12-26 终末地物资调度全买 EF_MATERIAL_DISPATCH 入表后由 14→15）；
3. 四层调度（月度/每周/版本/N 天）的开关短路：关掉直接 None，不报 ❌；
4. bridge getPeriodicFlows / savePeriodicSwitches 的 roundtrip 与合并语义；
5. QML 离屏实例化：AutomationView 渲染出 12 行开关，点击触发保存。

跑法：.venv\\Scripts\\python.exe tests\\suite_periodic_flow_switches_20261212.py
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

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.endfield_war_echo as ew  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402
import game_auto.settings.manager as cfg_manager  # noqa: E402

FAILURES = []
LOG = logging.getLogger("suite")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


# ── 1. 三级回落 ────────────────────────────────────────────────
def test_enabled_fallback():
    print("== is_periodic_flow_enabled 三级回落 ==")
    fake_cfg = {"periodic_flow_switches": {"HSR_MONTHLY": False, "ZZZ_MONTHLY": True}}

    def fake_load(force=False):
        return fake_cfg

    with patch.object(cfg_manager, "load", fake_load):
        check("app_config 显式 false", btr.is_periodic_flow_enabled("HSR_MONTHLY") is False)
        check("app_config 显式 true", btr.is_periodic_flow_enabled("ZZZ_MONTHLY") is True)

    # app_config 无该 key → 回落 flow_configs.enabled
    fake_cfg2 = {}

    def fake_load2(force=False):
        return fake_cfg2

    def fake_flow_cfg(key):
        return {"enabled": False} if key == "ZZZ_NOTORIOUS_HUNT" else None

    with patch.object(cfg_manager, "load", fake_load2), \
            patch("game_auto.runtime.foreground_flow_runner._load_flow_config", fake_flow_cfg):
        check("回落 flow_configs enabled=false",
              btr.is_periodic_flow_enabled("ZZZ_NOTORIOUS_HUNT") is False)
        check("flow_configs 无条目按 default",
              btr.is_periodic_flow_enabled("EF_WAR_ECHO") is True)
        check("default 可覆盖",
              btr.is_periodic_flow_enabled("EF_WAR_ECHO", default=False) is False)

    # settings 加载异常 → 回落 flow_configs 也异常 → default
    def broken_load(force=False):
        raise RuntimeError("broken")

    with patch.object(cfg_manager, "load", broken_load), \
            patch("game_auto.runtime.foreground_flow_runner._load_flow_config",
                  side_effect=RuntimeError("broken")):
        check("配置异常回落 default",
              btr.is_periodic_flow_enabled("HSR_MONTHLY") is True)


# ── 2. 注册表 ────────────────────────────────────────────────
def test_iter_periodic_flows():
    print("== iter_periodic_flows 注册表 ==")
    rows = tbr.iter_periodic_flows()
    keys = [r["flow_key"] for r in rows]
    check("共 15 条", len(rows) == 15, str(keys))
    check("主月度 5 条", all(k in keys for k in (
        "HSR_MONTHLY", "ZZZ_MONTHLY", "GENSHIN_MONTHLY", "NTE_MONTHLY", "AZUR_MONTHLY")))
    check("附加月度 2 条", all(k in keys for k in (
        "ZZZ_LOGISTICS_MONTHLY", "ZZZ_BANGBOO_MONTHLY")))
    check("每周 1 条", "ZZZ_NOTORIOUS_HUNT" in keys)
    check("版本周期 5 条", all(k in keys for k in (
        "HSR_VERSION_SHOP", "HSR_VERSION_SIGNIN", "WUWA_VERSION_SHOP",
        "NTE_VERSION_SHOP", "NTE_VERSION_SIGNIN")))
    check("N 天/周门控 2 条", all(k in keys for k in ("EF_WAR_ECHO", "EF_MATERIAL_DISPATCH")))
    cycle_by_key = {r["flow_key"]: r["cycle"] for r in rows}
    # 战争回响 2026-12-19 起按赛季轮换周对齐（每周换一批三关），文案随之改「每周」
    check("周期标签", cycle_by_key["EF_WAR_ECHO"] == "每周"
          and cycle_by_key["EF_MATERIAL_DISPATCH"] == "每周"
          and cycle_by_key["ZZZ_NOTORIOUS_HUNT"] == "每周"
          and cycle_by_key["HSR_VERSION_SHOP"] == "版本"
          and cycle_by_key["HSR_MONTHLY"] == "每月", str(cycle_by_key))
    check("字段齐且游戏名非空",
          all(r.get("label") and r.get("game") for r in rows),
          str([r for r in rows if not r.get("game")]))
    check("顺序稳定（主月度集合在前，末两条=战争回响→物资调度）",
          keys[-2:] == ["EF_WAR_ECHO", "EF_MATERIAL_DISPATCH"] and set(keys[:5]) == {
              "HSR_MONTHLY", "ZZZ_MONTHLY", "GENSHIN_MONTHLY",
              "NTE_MONTHLY", "AZUR_MONTHLY"}, str(keys[:2] + keys[-2:]))


# ── 3. 调度层短路 ────────────────────────────────────────────────
class FakeController:
    def __init__(self):
        self.logger = logging.getLogger("fake_ctrl")
        self.stop_current_task = False
        self.calls = []

    def execute_task(self, app_key, script_choice):
        self.calls.append((app_key, script_choice))
        return True, "任务完成", 600


def _patch_maintenance(state):
    return patch(
        "game_auto.services.game_update_calendar.get_maintenance_state",
        return_value=state,
    )


def test_scheduler_short_circuit():
    print("== 四层调度开关短路 ==")
    saved = set(tbr._INTERVAL_CHECKED)
    try:
        tbr._INTERVAL_CHECKED.clear()
        with patch.object(tbr, "is_periodic_flow_enabled", return_value=False), \
                _patch_maintenance(None):
            ctrl = FakeController()
            check("月度关→None", tbr._run_pending_monthly_flow(ctrl, "HonkaiStarRail") is None)
            check("每周关→None", tbr._run_pending_weekly_flow(ctrl, "ZenlessZoneZero") is None)
            check("版本关→None",
                  tbr._run_pending_version_cycle_flow(ctrl, "HonkaiStarRail", "HSR_VERSION_SHOP", "崩铁戏言成真") is None)
            check("周期关→None", tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield") is None)
            check("四层都不执行", ctrl.calls == [])

        with patch.object(tbr, "is_periodic_flow_enabled", return_value=True), \
                _patch_maintenance(None), \
                patch.object(tbr, "is_monthly_flow_done", return_value=True), \
                patch.object(tbr, "is_weekly_flow_done", return_value=True):
            ctrl = FakeController()
            check("月度开+已记录→None（不重复执行）",
                  tbr._run_pending_monthly_flow(ctrl, "HonkaiStarRail") is None)
            check("每周开+已记录→None",
                  tbr._run_pending_weekly_flow(ctrl, "ZenlessZoneZero") is None)

        with patch.object(tbr, "is_periodic_flow_enabled", return_value=True), \
                _patch_maintenance(None), \
                patch.object(btr, "is_monthly_flow_done", return_value=False), \
                patch("game_auto.runtime.background_template_runner.run_flow",
                      return_value=(True, "购买成功")):
            ctrl = FakeController()
            one = tbr._run_pending_monthly_flow(ctrl, "HonkaiStarRail")
            check("月度开+到期→执行", one is not None and one[1] is True, str(one))

        import game_auto.settings.paths as settings_paths
        with tempfile.TemporaryDirectory() as td, \
                patch.object(settings_paths, "WORKFLOW_DB_PATH",
                             Path(td) / "workflow.sqlite3"), \
                patch.object(tbr, "is_periodic_flow_enabled", return_value=True), \
                patch.object(tbr, "_verify_interval_flow_result", return_value=None), \
                patch.object(tbr, "_ensure_ok_ef_war_echo_task", return_value=Path(".")), \
                patch.object(ew, "evaluate_gate", return_value=None), \
                _patch_maintenance(None):
            ctrl = FakeController()
            one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("周期开+无记录→执行", one is not None and one[1] is True, str(one))
            check("周期层透传方案", ctrl.calls == [("ArknightsEndfield", "WarEchoDirect")])
    finally:
        tbr._INTERVAL_CHECKED.clear()
        tbr._INTERVAL_CHECKED.update(saved)


# ── 4. bridge 槽 ────────────────────────────────────────────────
def test_bridge_slots():
    print("== bridge getPeriodicFlows / savePeriodicSwitches ==")
    from game_auto.ui.bridge_views import automation as automation_mixin  # noqa

    mixin = automation_mixin.AutomationView.__new__(automation_mixin.AutomationView)
    toasts = []
    mixin._request_toast = lambda msg, color: toasts.append((msg, color))

    fake_cfg = {"periodic_flow_switches": {"HSR_MONTHLY": False}}
    with patch.object(cfg_manager, "load", lambda force=False: fake_cfg):
        import json as _json
        rows = _json.loads(mixin.getPeriodicFlows())
        check("getPeriodicFlows 返回 15 条", len(rows) == 15, str(len(rows)))
        enabled_map = {r["flow_key"]: r["enabled"] for r in rows}
        check("显式 false 生效", enabled_map.get("HSR_MONTHLY") is False)
        check("未配置默认启用", enabled_map.get("EF_WAR_ECHO") is True)
        check("字段齐", all(r.get("label") and r.get("game") and r.get("cycle") for r in rows))

    # save：patch update_config 捕获 mutator，验证合并语义
    captured = []
    saved_root = {"periodic_flow_switches": {"HSR_MONTHLY": False}}

    def fake_update_config(mutator):
        captured.append(mutator)
        mutator(saved_root)

    with patch.object(cfg_manager, "update_config", fake_update_config):
        mixin.savePeriodicSwitches(json.dumps([
            {"flow_key": "HSR_MONTHLY", "enabled": True},
            {"flow_key": "EF_WAR_ECHO", "enabled": False},
        ], ensure_ascii=False))
    check("update_config 被调用一次", len(captured) == 1)
    check("合并保留既有键并更新", saved_root["periodic_flow_switches"] == {
        "HSR_MONTHLY": True, "EF_WAR_ECHO": False}, str(saved_root))
    check("成功 toast", any("已保存" in msg for msg, _ in toasts), str(toasts))

    toasts.clear()
    captured.clear()
    saved_root.clear()
    with patch.object(cfg_manager, "update_config", fake_update_config):
        mixin.savePeriodicSwitches("not-json")
    check("坏 JSON 不落盘", captured == [] and any("解析失败" in msg for msg, _ in toasts), str(toasts))

    toasts.clear()
    captured.clear()
    with patch.object(cfg_manager, "update_config", fake_update_config):
        mixin.savePeriodicSwitches(json.dumps([{"flow_key": "EF_WAR_ECHO", "enabled": True}]))
    check("合法单条落盘", captured == 1 or len(captured) == 1 and saved_root.get("periodic_flow_switches") == {"EF_WAR_ECHO": True},
          str(saved_root))


# ── 5. QML 离屏实例化（PeriodicFlowSwitchesCard 独立组件）─────────────
SAVE_PAYLOADS = []


def test_qml_offscreen():
    print("== QML 离屏实例化（PeriodicFlowSwitchesCard）==")
    try:
        from PySide6.QtCore import QUrl, qInstallMessageHandler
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

    from game_auto.runtime.task_batch_runner import iter_periodic_flows  # noqa
    rows = [{**r, "enabled": True} for r in iter_periodic_flows()]
    root.setProperty("flows", rows)
    end = time.time() + 300 / 1000.0
    while time.time() < end:
        app.processEvents()

    rendered = root.property("renderedCount")
    check("15 行开关渲染（renderedCount）", rendered == 15, str(rendered))

    # 连接 switchesChanged 信号，用公开函数 setSwitch 程序化切换
    payloads = []

    def on_switches(payload):
        payloads.append(payload)

    root.switchesChanged.connect(on_switches)
    hit = root.setSwitch("EF_WAR_ECHO", False)
    end = time.time() + 300 / 1000.0
    while time.time() < end:
        app.processEvents()
    check("setSwitch 命中并发出 switchesChanged", bool(hit) and len(payloads) >= 1,
          f"hit={hit} payloads={len(payloads)}")
    if payloads:
        payload = json.loads(payloads[-1])
        echo = {r["flow_key"]: r["enabled"] for r in payload}
        check("payload 含全部 flow_key 且为布尔",
              len(payload) == 15 and all(isinstance(v, bool) for v in echo.values()), str(echo))
        check("切换后的状态反映在 payload", echo.get("EF_WAR_ECHO") is False, str(echo.get("EF_WAR_ECHO")))
        check("未切换项保持原状态", echo.get("HSR_MONTHLY") is True, str(echo.get("HSR_MONTHLY")))
    view.close()


# ── 6. 接线锚点 ────────────────────────────────────────────────
def test_wiring_anchors():
    print("== 接线锚点 ==")
    import inspect  # noqa
    check("月度层用统一开关",
          "is_periodic_flow_enabled(flow_key)" in inspect.getsource(tbr._run_pending_monthly_flow))
    check("每周层用统一开关",
          "is_periodic_flow_enabled(flow_key)" in inspect.getsource(tbr._run_pending_weekly_flow))
    check("版本层用统一开关",
          "is_periodic_flow_enabled(flow_key)" in inspect.getsource(tbr._run_pending_version_cycle_flow))
    check("周期层用统一开关",
          "is_periodic_flow_enabled(flow_key)" in inspect.getsource(tbr._run_pending_interval_flow))
    # 2026-12-21：卡片从自动化主页迁到「一条龙配置」页（StaminaConfigView），
    # 主页只留开启/顺序/启动方式/运行选项；接线锚点跟着新宿主走。
    views_dir = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "views"
    qml = (views_dir / "StaminaConfigView.qml").read_text(encoding="utf-8")
    auto_qml = (views_dir / "AutomationView.qml").read_text(encoding="utf-8")
    check("QML 调 getPeriodicFlows", "bridge.getPeriodicFlows()" in qml)
    check("QML 调 savePeriodicSwitches", "bridge.savePeriodicSwitches(" in qml)
    check("自动化主页不再挂周期流程卡", "PeriodicFlowSwitchesCard" not in auto_qml)
    card = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml" / "components" /
            "PeriodicFlowSwitchesCard.qml").read_text(encoding="utf-8")
    check("卡片含开关 objectName 锚点", "periodicSwitch_" in card)
    check("卡片含 renderedCount/setSwitch 可测面",
          "renderedCount" in card and "function setSwitch" in card)
    # 宿主版式：卡片必须铺满滚动区宽（缺宽度会退回内容隐式宽、说明不换行）；
    # 缺 padding 会让标题与末行开关贴死卡片边框；行文本不省略会在窄窗口压出卡片。
    host_block = qml.split("PeriodicFlowSwitchesCard {", 1)[1].split("}", 1)[0]
    check("宿主给卡片铺满宽度", "width: parent.width" in host_block, host_block[:120])
    check("卡片自带内边距", "padding: 14" in card)
    check("开关行右省略防溢出", "elide: Text.ElideRight" in card)


def main():
    logging.basicConfig(level=logging.ERROR)
    test_enabled_fallback()
    test_iter_periodic_flows()
    test_scheduler_short_circuit()
    test_bridge_slots()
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
