# -*- coding: utf-8 -*-
"""薅羊毛「只重跑没跑成的项」回归（2026-12-12）。

背景：集合是 11 个桌面客户端的顺序队列。旧口径下只要有一项挂了，重跑就是
**整集合从头再来**——已经签到的十个客户端被重新拉起一遍（每个要等冷启动、
OCR 匹配、关窗口），一轮十几分钟，而且重跑还会把用户正在用的客户端拉起来。
诉求是「哪个不行跑哪个」。

实现契约（本套件锁定）：
[1] `runtime/wool_progress.py` 当日账本：record → statuses/done/pending 一致；
[2] 跨日换页：昨天的 ✅ 不会挡住今天的重跑；损坏的账本当"没跑过"，不抛；
[3] `skip_done_today=True`：当日已成功的子流程零调用，只跑没跑成的；
[4] 全部已完成时零调用、整体算成功，并给出「今日已完成」说明；
[5] 失败项落账后 `pending_keys` 只挑它，用它重跑就只跑这一项；
[6] `⏭ 客户端更新中` 记 skipped：不算完成，下一轮照样重跑；
[7] 用户停止时当场落账：已跑完项的 ✅ 保留，断点项进待补跑；
[7b] 待补跑清单过 `enabled` / `not_before` 两道闸（UI 上的数字不能骗人）；
[8] 接线锚点：GUI/WebUI/批次三条入口都接到这套口径上。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_wool_rerun_failed_20261212.py -q
"""

import io
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
from game_auto.runtime import wool_progress as wp  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  → {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _tmp_state_path():
    """临时账本路径：钉在 data/cache（gitignored）下，收尾删目录。

    不用 tempfile.mkdtemp 默认位置——直跑套件时 TEMP 可能回退到仓库根。
    建目录不带 mode（沙箱里 0700 会建出进不去的受保护 DACL）。
    """
    base = PROJECT_ROOT / "data" / "cache"
    base.mkdir(parents=True, exist_ok=True)
    path = tempfile.mkdtemp(prefix="wool_state_", dir=str(base))
    return Path(path) / "wool_daily_state.json"


def _cleanup(path: Path):
    try:
        path.unlink(missing_ok=True)
        path.parent.rmdir()
    except OSError as exc:  # 目录非空/已被回收都不算失败，仅提示
        print(f"  (清理临时目录失败: {exc})")


class _WoolEnv:
    """集合层打桩：预热/收尾/流程配置替换，run_flow 按 key 给结论。"""

    def __init__(self, state_path, verdicts):
        self.state_path = state_path
        self.verdicts = verdicts  # {key: (ok, msg)}
        self.calls = []

    def run_flow(self, logger, flow_key, stop_check=None, **kwargs):
        self.calls.append(flow_key)
        return self.verdicts.get(flow_key, (True, "ok"))

    def cfg(self, key):
        return {"enabled": True}

    def __enter__(self):
        # 只有 wool_progress 模块自己持 STATE_PATH（btr 是在函数内 `from . import
        # wool_progress`，模块上没有这个属性可打桩）；改同一个模块对象就够。
        self._patches = [
            patch.object(btr, "_start_ocr_warmup", return_value=None),
            patch.object(btr, "run_flow", side_effect=self.run_flow),
            patch(
                "game_auto.runtime.foreground_flow_runner._load_flow_config",
                side_effect=self.cfg,
            ),
            patch.object(btr, "_close_wool_flow", return_value=False),
            patch.dict(os.environ, {"GAMEAUTO_WOOL_STATE_PATH": str(self.state_path)}),
            patch.object(wp, "STATE_PATH", self.state_path),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()
        return False


def test_ledger_roundtrip():
    print("[1] 当日账本 record / statuses / done / pending 一致")
    path = _tmp_state_path()
    try:
        wp.record({"MINIMAX": wp.STATUS_OK, "TRAE": wp.STATUS_FAILED}, path=path)
        table = wp.statuses(path=path)
        check("状态落盘正确", table.get("MINIMAX") == "ok" and table.get("TRAE") == "failed", table)
        check("done_keys 只有成功项", wp.done_keys(path=path) == ["MINIMAX"], wp.done_keys(path=path))
        check(
            "pending_keys 只有失败项",
            wp.pending_keys(["MINIMAX", "TRAE"], path=path) == ["TRAE"],
            wp.pending_keys(["MINIMAX", "TRAE"], path=path),
        )
        check("is_done 区分成功/失败", wp.is_done("MINIMAX", path=path) and not wp.is_done("TRAE", path=path))
        # 再记一次成功，覆盖之前的失败结论（重跑成功的场景）
        wp.record({"TRAE": wp.STATUS_OK}, path=path)
        check("重跑成功后 pending 清空", wp.pending_keys(path=path) == [], wp.pending_keys(path=path))
    finally:
        _cleanup(path)


def test_ledger_rollover_and_corruption():
    print("[2] 跨日换页 + 损坏账本不抛")
    path = _tmp_state_path()
    try:
        path.write_text(
            json.dumps({"date": "2000-01-01", "flows": {"MINIMAX": {"status": "ok"}}}),
            encoding="utf-8",
        )
        check("旧日期账本读成空", wp.statuses(path=path) == {}, wp.statuses(path=path))
        check("旧日期不算完成", not wp.is_done("MINIMAX", path=path))
        path.write_text("{ 这不是 json", encoding="utf-8")
        check("损坏账本读成空且不抛", wp.statuses(path=path) == {}, wp.statuses(path=path))
        # 写盘失败只返回 False，不抛（账本坏不该打断整轮签到）
        with patch(
            "game_auto.settings.manager.atomic_write_json",
            side_effect=OSError("disk full"),
        ):
            ok = wp.save_state({"date": wp.today_key(), "flows": {}}, path)
        check("save_state 写盘失败返回 False", ok is False, ok)
    finally:
        _cleanup(path)


def test_skip_done_today_only_runs_pending():
    print("[3] skip_done_today：已成功的子流程零调用")
    path = _tmp_state_path()
    try:
        wp.record({"MINIMAX": wp.STATUS_OK}, path=path)
        env = _WoolEnv(path, {"WORKBUDDY": (True, "ok")})
        with env:
            ok, msg = btr.run_wool_flow_background(
                btr.LOGGER, ["MINIMAX", "WORKBUDDY"], skip_done_today=True
            )
        check("只跑了未完成项", env.calls == ["WORKBUDDY"], env.calls)
        check("整体成功", ok is True, msg)
        check("已完成项有说明", "MINIMAX ✅ 今日已完成（跳过重跑）" in msg, msg)
        check("未完成项照常标记 ✅", "WORKBUDDY ✅" in msg, msg)
    finally:
        _cleanup(path)


def test_all_done_today_no_call():
    print("[4] 全部已完成：零调用 + 整体成功")
    path = _tmp_state_path()
    try:
        wp.record({"MINIMAX": wp.STATUS_OK, "TRAE": wp.STATUS_OK}, path=path)
        env = _WoolEnv(path, {})
        with env:
            ok, msg = btr.run_wool_flow_background(
                btr.LOGGER, ["MINIMAX", "TRAE"], skip_done_today=True
            )
        check("run_flow 零次调用", env.calls == [], env.calls)
        check("整体算成功", ok is True, msg)
        check("消息说明今日已完成", "已跳过（2 项今日已完成）" in msg, msg)
    finally:
        _cleanup(path)


def test_failed_item_rerun_only():
    print("[5] 失败项落账 → 用它重跑只跑这一项")
    path = _tmp_state_path()
    try:
        env = _WoolEnv(
            path,
            {
                "MINIMAX": (True, "签到成功"),
                "WORKBUDDY": (False, "步骤 5 未检测到「今日已领取」"),
                "TRAE": (True, "签到成功"),
            },
        )
        with env:
            ok1, msg1 = btr.run_wool_flow_background(
                btr.LOGGER, ["MINIMAX", "WORKBUDDY", "TRAE"]
            )
        check("首轮整体判失败", ok1 is False, msg1)
        check("首轮跑了三项", env.calls == ["MINIMAX", "WORKBUDDY", "TRAE"], env.calls)
        pending = wp.pending_keys(["MINIMAX", "WORKBUDDY", "TRAE"], path=path)
        check("待补跑只剩失败项", pending == ["WORKBUDDY"], pending)

        env2 = _WoolEnv(path, {"WORKBUDDY": (True, "今日已领取")})
        with env2:
            ok2, msg2 = btr.run_wool_flow_background(
                btr.LOGGER, pending, skip_done_today=True
            )
        check("重跑只调用失败项", env2.calls == ["WORKBUDDY"], env2.calls)
        check("重跑成功", ok2 is True, msg2)
        check("重跑后无欠账", wp.pending_keys(path=path) == [], wp.pending_keys(path=path))
    finally:
        _cleanup(path)


def test_updating_skip_stays_pending():
    print("[6] 客户端更新中：记 skipped，不算完成")
    path = _tmp_state_path()
    try:
        env = _WoolEnv(
            path, {"DUMATE": (False, "客户端更新中，跳过"), "MINIMAX": (True, "ok")}
        )
        with env:
            ok, msg = btr.run_wool_flow_background(
                btr.LOGGER, ["MINIMAX", "DUMATE"], skip_done_today=True
            )
        check("更新跳过不算失败", ok is True, msg)
        check("消息保留 ⏭ 标记", "DUMATE ⏭" in msg, msg)
        check("skipped 不记完成", not wp.is_done("DUMATE", path=path), wp.statuses(path=path))
        check(
            "skipped 进待补跑",
            wp.pending_keys(path=path) == ["DUMATE"],
            wp.pending_keys(path=path),
        )
        # 下一轮 skip_done_today 仍会重跑它
        env2 = _WoolEnv(path, {"DUMATE": (True, "签到成功")})
        with env2:
            btr.run_wool_flow_background(
                btr.LOGGER, ["MINIMAX", "DUMATE"], skip_done_today=True
            )
        check("下一轮只补更新跳过项", env2.calls == ["DUMATE"], env2.calls)
    finally:
        _cleanup(path)


def test_stop_records_partial():
    print("[7] 用户停止：已跑完的 ✅ 保留，断点项进待补跑")
    path = _tmp_state_path()
    try:
        flag = {"stop": False}
        runs = []

        def _run(logger, flow_key, stop_check=None, **kwargs):
            runs.append(flow_key)
            flag["stop"] = True  # 第一个跑完就点停止
            return True, "ok"

        env = _WoolEnv(path, {})
        with env, patch.object(btr, "run_flow", side_effect=_run):
            ok, msg = btr.run_wool_flow_background(
                btr.LOGGER, ["MINIMAX", "WORKBUDDY", "TRAE"], stop_check=lambda: flag["stop"]
            )
        check("停止后不再启动后续", runs == ["MINIMAX"], runs)
        check("整体判失败", ok is False, msg)
        check("断点项标未执行", "WORKBUDDY ⏹ 未执行（用户停止）" in msg, msg)
        table = wp.statuses(path=path)
        check("已跑完项落账为成功", table.get("MINIMAX") == "ok", table)
        check("断点项落账为 stopped", table.get("WORKBUDDY") == "stopped", table)
        check(
            "待补跑只含断点项",
            wp.pending_keys(path=path) == ["WORKBUDDY"],
            wp.pending_keys(path=path),
        )
    finally:
        _cleanup(path)


def test_pending_filter_gates():
    print("[7b] 待补跑清单过 enabled / not_before 两道闸")
    path = _tmp_state_path()
    try:
        wp.record(
            {"MINIMAX": wp.STATUS_FAILED, "WORKBUDDY": wp.STATUS_FAILED, "QODER": wp.STATUS_FAILED},
            path=path,
        )

        def _cfg(key):
            if key == "WORKBUDDY":
                return {"enabled": False}
            if key == "QODER":
                return {"enabled": True, "not_before": "99:99"}  # 永远没到点
            return {"enabled": True}

        with patch.object(wp, "STATE_PATH", path), \
                patch.dict(os.environ, {"GAMEAUTO_WOOL_STATE_PATH": str(path)}), \
                patch("game_auto.runtime.foreground_flow_runner._load_flow_config", side_effect=_cfg):
            keys = btr.pending_wool_keys(["MINIMAX", "WORKBUDDY", "QODER"])
        check("禁用的项不进清单", "WORKBUDDY" not in keys, keys)
        check("未到刷新时间的项不进清单", "QODER" not in keys, keys)
        check("可跑的失败项保留", keys == ["MINIMAX"], keys)
        check("账本本身不受这两道闸影响", len(wp.pending_keys(path=path)) == 3, wp.pending_keys(path=path))
    finally:
        _cleanup(path)


def test_wiring_anchors():
    print("[8] 接线锚点：GUI / WebUI / 批次入口都接上这套口径")
    from game_auto.ui.bridge_views import automation as bridge_auto
    from game_auto.ui.webui.api import wool as wool_api
    from game_auto.runtime import task_batch_runner as tbr

    view = bridge_auto.AutomationView
    for name in ("runWoolCollection", "runWoolFailedOnly", "runWoolSingle", "getWoolDailyState"):
        check(f"GUI 槽存在: {name}", hasattr(view, name))

    check(
        "GUI 整集合运行走 skip_done_today",
        "skip_done_today" in _src(view._run_wool_backend),
    )
    check("WebUI 暴露当日状态端点", any(getattr(r, "path", "").endswith("/state") for r in wool_api.router.routes))
    check("批次 WoolFlow 分支用 skip_done_today", "skip_done_today" in _src(tbr._dispatch_standalone_flow))
    check("集合入口支持 skip_done_today 参数", "skip_done_today" in btr.run_wool_background.__code__.co_varnames)
    check("待补跑挑项口径外露", hasattr(btr, "pending_wool_keys"))
    check("GUI 用统一挑项口径", "pending_wool_keys" in _src(view.runWoolFailedOnly))


def _src(func):
    import inspect

    try:
        return inspect.getsource(func)
    except (OSError, TypeError) as exc:  # 源码不可读时按"未接线"处理
        print(f"  (读取源码失败: {exc})")
        return ""


def main():
    test_ledger_roundtrip()
    test_ledger_rollover_and_corruption()
    test_skip_done_today_only_runs_pending()
    test_all_done_today_no_call()
    test_failed_item_rerun_only()
    test_updating_skip_stays_pending()
    test_stop_records_partial()
    test_pending_filter_gates()
    test_wiring_anchors()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
