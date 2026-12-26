# -*- coding: utf-8 -*-
"""白银之城每月商店（ok-sp）外部监控与 GUI 只读分区回归（2026-12-26）。

背景：用户要求「白银之城其实也有每月商店，oksp也实现了，统一监控一下」。
ok-sp 在一条龙启动检测里实现「商城月度采购」（每月 1 号刷新，买满思维砂砾的
审视弹/解谜弹），状态写在 `<ok-sp>/configs/mall-monthly-state.json`，开关在
`<ok-sp>/configs/OneDragonTask.json`（新中文键「商城月度采购」/ 兼容旧英文键
`Run Mall Monthly`），未核验购买落盘在 `<ok-sp>/configs/daily-pending.json`。

本套件锁定：
1. `resolve_oksp_root`：环境变量 `GAMEAUTO_OKSP_ROOT` 优先，其次读
   `app_config.apps.SilverPalace.module_mode.runtime_root`，不存在返回 None；
2. `read_oksp_monthly`：当月已购（有/无 updated_at）、往月 waiting（1-4 号不告警、
   5 号起告警）、有 OneDragonTask 无 state（首次/删状态重跑）、中文/旧英文开关关闭
   与优先级、`daily-pending.json`（mall_monthly/其它模块/损坏）、未来月份/非法格式/
   JSON 损坏/空目录/缺配置目录一律 unknown 不猜；
3. `collect()` / `cycle_map()` 注册第 6 项 `sp_oksp_monthly`；
4. `AutomationView.getExternalPeriodicStatus()` 过滤已映射的 `hsr_march7th` /
   `zzz_onedragon`，保留纯外部监控项并按 `needs_attention` 配色；
5. QML 离屏：`PeriodicFlowSwitchesCard.qml` 渲染只读 `externalItems` 分区且不干扰
   既有 `renderedCount`。

跑法：.venv\\Scripts\\python.exe tests\\suite_external_handoff_oksp_20261226.py
"""

import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.runtime import external_handoff as eh  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


NOW = datetime(2026, 12, 26, 9, 30)
EARLY_MONTH = datetime(2026, 12, 3, 10, 0)
LATE_MONTH = datetime(2026, 12, 5, 10, 0)


def _write_json(path: Path, payload) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _make_oksp(tmp: Path, name: str, *, od=None, state=None, pending=None) -> Path:
    root = tmp / name
    (root / "configs").mkdir(parents=True, exist_ok=True)
    if od is not None:
        _write_json(root / "configs" / "OneDragonTask.json", od)
    if state is not None:
        _write_json(root / "configs" / "mall-monthly-state.json", state)
    if pending is not None:
        _write_json(root / "configs" / "daily-pending.json", pending)
    return root


def test_resolve_root():
    print("[1] resolve_oksp_root 路径解析", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "oksp_env"
        root.mkdir()
        with patch.dict(os.environ, {"GAMEAUTO_OKSP_ROOT": str(root)}):
            check("环境变量覆盖优先", eh.resolve_oksp_root() == root)

        cfg_root = Path(tmp) / "oksp_cfg"
        cfg_root.mkdir()
        with patch.dict(os.environ, {"GAMEAUTO_OKSP_ROOT": ""}, clear=False), \
                patch.object(eh, "_app_config", return_value={
                    "module_mode": {"runtime_root": str(cfg_root)}
                }):
            check("从 SilverPalace.module_mode.runtime_root 读取", eh.resolve_oksp_root() == cfg_root)

        with patch.dict(os.environ, {"GAMEAUTO_OKSP_ROOT": ""}, clear=False), \
                patch.object(eh, "_app_config", return_value={
                    "module_mode": {"runtime_root": str(Path(tmp) / "not_exists")}
                }):
            check("配置目录不存在返回 None", eh.resolve_oksp_root() is None)

        with patch.dict(os.environ, {"GAMEAUTO_OKSP_ROOT": ""}, clear=False), \
                patch.object(eh, "_app_config", return_value={}):
            check("未配置返回 None", eh.resolve_oksp_root() is None)


def test_oksp_monthly_states():
    print("[2] read_oksp_monthly 正常/等待/开关/待核验/异常状态", flush=True)
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)

        # 本月已购（带 updated_at）
        root = _make_oksp(
            tmp, "done",
            od={"商城月度采购": True},
            state={"purchased_month": "2026-12", "updated_at": "2026-12-21T15:16:47+08:00"},
        )
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("本月已购 → done", p.status == eh.STATUS_DONE, p)
        check("文案含时间与商品", "12-21 15:16" in p.detail and "审视弹、解谜弹" in p.detail, p.detail)
        check("done 不告警", eh.needs_attention(p) is False)

        # 本月已购（无 updated_at，仅状态文件无 OneDragonTask.json）
        root = _make_oksp(tmp, "done_no_ts", state={"purchased_month": "2026-12"})
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("无 updated_at 仍 done", p.status == eh.STATUS_DONE and "2026-12" in p.detail, p.detail)

        # 停在上月：月初 3 号不告警、5 号起告警
        root = _make_oksp(
            tmp, "stale",
            od={"商城月度采购": True},
            state={"purchased_month": "2026-11", "updated_at": "2026-11-02T09:10:00+08:00"},
        )
        p_early = eh.read_oksp_monthly(now=EARLY_MONTH, root=root)
        check("停在上月 → waiting", p_early.status == eh.STATUS_WAITING, p_early)
        check("文案带上次月份与日期", "2026-11" in p_early.detail and "2026-11-02" in p_early.detail, p_early.detail)
        check("月初 3 号不告警", eh.needs_attention(p_early) is False)
        p_late = eh.read_oksp_monthly(now=LATE_MONTH, root=root)
        check("5 号起仍未买 → 告警", eh.needs_attention(p_late) is True)

        # 有 OneDragonTask.json 但无状态文件（首次使用或人工删状态重跑）
        root = _make_oksp(tmp, "no_state", od={"商城月度采购": True})
        p_early = eh.read_oksp_monthly(now=EARLY_MONTH, root=root)
        check("无状态文件（有配置）→ waiting", p_early.status == eh.STATUS_WAITING and "无成功记录" in p_early.detail, p_early.detail)
        check("无状态文件月初不告警", eh.needs_attention(p_early) is False)
        check("无状态文件 5 号起告警", eh.needs_attention(eh.read_oksp_monthly(now=LATE_MONTH, root=root)) is True)

        # 中文开关关闭（即便有状态文件也按 disabled）
        root = _make_oksp(
            tmp, "disabled_cn",
            od={"商城月度采购": False},
            state={"purchased_month": "2026-12"},
        )
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("中文开关关 → disabled 且不告警", p.status == eh.STATUS_DISABLED and eh.needs_attention(p) is False, p)

        # 旧英文开关关闭兼容
        root = _make_oksp(tmp, "disabled_en", od={"Run Mall Monthly": False})
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("旧英文开关关 → disabled", p.status == eh.STATUS_DISABLED, p)

        # 中文键优先于旧英文键（与 ok-sp cfg_bool 一致）
        root = _make_oksp(
            tmp, "cn_overrides_en",
            od={"商城月度采购": True, "Run Mall Monthly": False},
            state={"purchased_month": "2026-12"},
        )
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("中文键优先于旧英文键", p.status == eh.STATUS_DONE, p)

        # ActionJournal：mall_monthly 未核验 → partial + 告警
        root = _make_oksp(
            tmp, "pending_mall",
            od={"商城月度采购": True},
            state={"purchased_month": "2026-11"},
            pending={
                "module_id": "mall_monthly",
                "action_id": "buy_puzzle",
                "uncertain": "浮层数量不符",
            },
        )
        p = eh.read_oksp_monthly(now=EARLY_MONTH, root=root)
        check("mall_monthly pending → partial 告警",
              p.status == eh.STATUS_PARTIAL and eh.needs_attention(p) is True, p)
        check("pending 点名解谜弹与原因", "解谜弹" in p.detail and "浮层数量不符" in p.detail, p.detail)

        # ActionJournal：无 state 但有 mall_monthly pending → partial 告警
        root = _make_oksp(
            tmp, "pending_no_state",
            od={"商城月度采购": True},
            pending={"module_id": "mall_monthly", "action_id": "buy_audit", "uncertain": ""},
        )
        p = eh.read_oksp_monthly(now=EARLY_MONTH, root=root)
        check("无状态 + mall pending → partial 且点名审视弹",
              p.status == eh.STATUS_PARTIAL and "审视弹" in p.detail and eh.needs_attention(p) is True, p)

        # ActionJournal：其它模块 pending 不影响本月已完成
        root = _make_oksp(
            tmp, "pending_other",
            od={"商城月度采购": True},
            state={"purchased_month": "2026-12"},
            pending={"module_id": "mail", "action_id": "claim_all", "uncertain": "邮件未确认"},
        )
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("无关模块 pending 不干扰本月已完成", p.status == eh.STATUS_DONE, p)

        # ActionJournal 损坏 → partial 告警
        root = _make_oksp(tmp, "pending_broken", od={"商城月度采购": True}, state={"purchased_month": "2026-11"})
        (root / "configs" / "daily-pending.json").write_text("{bad json", encoding="utf-8")
        p = eh.read_oksp_monthly(now=EARLY_MONTH, root=root)
        check("daily-pending.json 损坏 → partial 告警",
              p.status == eh.STATUS_PARTIAL and eh.needs_attention(p) is True, p)

        # 未来月份 → unknown
        root = _make_oksp(tmp, "future", od={"商城月度采购": True}, state={"purchased_month": "2027-01"})
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("未来月份 → unknown 且告警",
              p.status == eh.STATUS_UNKNOWN and "未来" in p.detail and eh.needs_attention(p) is True, p)

        # 非法月份格式 → unknown
        for idx, bad_val in enumerate(("2026-13", "2026/12", "", None, 202612)):
            root = _make_oksp(tmp, f"bad_month_{idx}", state={"purchased_month": bad_val})
            p = eh.read_oksp_monthly(now=NOW, root=root)
            check(f"非法月份 {bad_val!r} → unknown", p.status == eh.STATUS_UNKNOWN and eh.needs_attention(p) is True, p)

        # state JSON 损坏 → unknown
        root = _make_oksp(tmp, "bad_state_json", od={"商城月度采购": True})
        (root / "configs" / "mall-monthly-state.json").write_text("not-json", encoding="utf-8")
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("state JSON 损坏 → unknown", p.status == eh.STATUS_UNKNOWN and eh.needs_attention(p) is True, p)

        # OneDragonTask.json 损坏 → unknown
        root = _make_oksp(tmp, "bad_od_json", state={"purchased_month": "2026-12"})
        (root / "configs" / "OneDragonTask.json").write_text("{broken", encoding="utf-8")
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("OneDragonTask.json 损坏 → unknown", p.status == eh.STATUS_UNKNOWN and eh.needs_attention(p) is True, p)

        # 空 configs 目录（既无 OneDragonTask 也无 state）→ unknown
        root = _make_oksp(tmp, "empty_configs")
        p = eh.read_oksp_monthly(now=NOW, root=root)
        check("空 configs 目录 → unknown", p.status == eh.STATUS_UNKNOWN and eh.needs_attention(p) is True, p)

        # 无 configs 目录 → unknown
        no_cfg = tmp / "no_configs"
        no_cfg.mkdir()
        p = eh.read_oksp_monthly(now=NOW, root=no_cfg)
        check("缺 configs 目录 → unknown", p.status == eh.STATUS_UNKNOWN, p)

        # root 解析不到 → unknown
        with patch.object(eh, "resolve_oksp_root", return_value=None):
            p = eh.read_oksp_monthly(now=NOW)
            check("root 未配置 → unknown", p.status == eh.STATUS_UNKNOWN and "runtime_root" in p.detail, p)


def test_collect_and_bridge():
    print("[3] collect 接线与 bridge getExternalPeriodicStatus", flush=True)
    collected = eh.collect(now=NOW)
    keys = [p.key for p in collected]
    check("collect 包含 sp_oksp_monthly 且共 6 项", "sp_oksp_monthly" in keys and len(keys) == 6, keys)
    cycles = eh.cycle_map()
    check("cycle_map 覆盖全部 6 项且白银之城为每月",
          set(keys).issubset(cycles.keys()) and cycles.get("sp_oksp_monthly") == "每月", cycles)

    from game_auto.ui.bridge_views import automation as automation_mixin

    mixin = automation_mixin.AutomationView.__new__(automation_mixin.AutomationView)
    fake_items = [
        eh.ExternalProgress("hsr_march7th", "崩铁每月商店（三月七）", eh.STATUS_DONE, "4/4"),
        eh.ExternalProgress("zzz_onedragon", "绝区零恶名狩猎（OneDragon）", eh.STATUS_DONE, "3/3"),
        eh.ExternalProgress("hsr_currencywars", "崩铁货币战争周常（三月七）", eh.STATUS_DONE, "本周完成"),
        eh.ExternalProgress("zzz_ridu_weekly", "绝区零丽都周纪（OneDragon）", eh.STATUS_WAITING, "本周暂无", attention=False),
        eh.ExternalProgress("sp_oksp_monthly", "白银之城每月商店（ok-sp）", eh.STATUS_WAITING, "本月未确认", attention=True),
    ]
    with patch.object(eh, "collect", return_value=fake_items):
        rows = json.loads(mixin.getExternalPeriodicStatus())
    returned_keys = [r["key"] for r in rows]
    check("过滤已映射至开关表的 hsr_march7th / zzz_onedragon",
          "hsr_march7th" not in returned_keys and "zzz_onedragon" not in returned_keys, returned_keys)
    check("保留纯外部监控项（含 sp_oksp_monthly）",
          returned_keys == ["hsr_currencywars", "zzz_ridu_weekly", "sp_oksp_monthly"], returned_keys)
    by_key = {r["key"]: r for r in rows}
    check("done 配色 ok / 非告警 waiting 配色 muted / 超期告警 waiting 配色 warn",
          by_key["hsr_currencywars"]["status_kind"] == "ok"
          and by_key["zzz_ridu_weekly"]["status_kind"] == "muted"
          and by_key["sp_oksp_monthly"]["status_kind"] == "warn"
          and by_key["sp_oksp_monthly"]["cycle"] == "每月"
          and by_key["sp_oksp_monthly"]["status_icon"] == "⏳",
          by_key)


def test_qml_external_section():
    print("[4] QML 离屏：PeriodicFlowSwitchesCard 渲染外部只读监控分区", flush=True)
    try:
        from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQuick import QQuickItem, QQuickView
        from pyhuskarui.husapp import HusApp
        import pyhuskarui.qml_rc  # noqa: F401
        import pyhuskarui.resources_rc  # noqa: F401
        import pyhuskarui.shaders_rc  # noqa: F401
    except ImportError as exc:
        print(f"  SKIP QML 离屏（PySide6/pyhuskarui 不可用: {exc}）", flush=True)
        return

    qml_dir = PROJECT_ROOT / "src" / "game_auto" / "ui" / "qml"
    messages = []
    qInstallMessageHandler(lambda mode, ctx, msg: messages.append(str(msg)))
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    view = QQuickView()
    HusApp.initialize(view.engine())
    view.engine().addImportPath(str(qml_dir))
    view.engine().addImportPath(str(qml_dir / "components"))
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setSource(QUrl.fromLocalFile(str(qml_dir / "components" / "PeriodicFlowSwitchesCard.qml")))
    end = time.time() + 0.5
    while time.time() < end:
        app.processEvents()

    load_errors = [m for m in messages if "error" in m.lower() or "TypeError" in m]
    check("QML 无加载错误", not load_errors, "; ".join(load_errors[:3]))
    root = view.rootObject()
    if root is None:
        check("QML 根对象创建", False, str(messages[:6]))
        return

    root.setProperty("flows", [
        {"flow_key": "FLOW_A", "label": "演示月商店", "cycle": "每月", "game": "演示",
         "enabled": True, "close_on_finish": False},
    ])
    root.setProperty("externalItems", [
        {"key": "sp_oksp_monthly", "label": "白银之城每月商店（ok-sp）", "cycle": "每月",
         "status": "done", "status_icon": "✅", "status_text": "本月已完成（12-21 15:16；审视弹、解谜弹）",
         "status_kind": "ok", "attention": False},
        {"key": "hsr_currencywars", "label": "崩铁货币战争周常（三月七）", "cycle": "每周",
         "status": "done", "status_icon": "✅", "status_text": "本周已完成",
         "status_kind": "ok", "attention": False},
    ])
    end = time.time() + 0.3
    while time.time() < end:
        app.processEvents()

    check("switches renderedCount 保持 1（不混入外部项）", root.property("renderedCount") == 1,
          root.property("renderedCount"))
    check("renderedExternalCount 等于 2", root.property("renderedExternalCount") == 2,
          root.property("renderedExternalCount"))

    def walk_visual(item):
        yield item
        if isinstance(item, QQuickItem):
            for child in item.childItems():
                yield from walk_visual(child)

    by_name = {item.objectName(): item for item in walk_visual(root) if item.objectName()}
    title_item = by_name.get("externalPeriodic_sp_oksp_monthly")
    status_item = by_name.get("externalPeriodicStatus_sp_oksp_monthly")
    check("渲染白银之城外部标题节点",
          title_item is not None and "[每月] 白银之城每月商店（ok-sp）" == str(title_item.property("text")),
          title_item.property("text") if title_item else None)
    check("渲染白银之城外部进度节点",
          status_item is not None and "✅ 本月已完成" in str(status_item.property("text")),
          status_item.property("text") if status_item else None)
    view.close()


def main():
    test_resolve_root()
    test_oksp_monthly_states()
    test_collect_and_bridge()
    test_qml_external_section()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
