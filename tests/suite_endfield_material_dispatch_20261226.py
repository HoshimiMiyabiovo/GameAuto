# -*- coding: utf-8 -*-
"""终末地「物资调度全买」周期流程回归（2026-12-26）。

用户口径：终末地主界面 Y 打开地区建设 → 物资调度 →「稳定需求物资」里截图道具全买；
武陵切地区后四号谷地同样全买。卖场每周一 04:00 清空溢出调度券 + 刷新，所以采购
窗口放在清空前 48 小时（周六 04:00 → 周一 04:00），每期只跑一次。

锁定：
1. 门控纯函数：下次清空时刻（周一 04:00）、窗口开闭边界、已买完去重、跨期失效；
2. 标记读写（workflow.sqlite3 task_meta）与读库失败降级；
3. 调度层：_interval_flow_due_now 走 endfield_material_dispatch.evaluate_gate；
   _run_pending_interval_flow(entry=...) 执行 MaterialDispatchDirect、成功写间隔标记
   与本期标记、失败/复核不过不写、禁用跳过；_append_interval_report 覆盖附加流程；
4. 结果标记复核（SUCCESS / FAIL / 未读到 / 旧运行忽略）；
5. 仓库内 ok-ef 自定义任务同步与跨仓库契约（类名/基线/默认清单/结果标记）；
6. 接线与注册表：iter_periodic_flows / _periodic_specs / 启动方案解析。

跑法：.venv/Scripts/python.exe tests/suite_endfield_material_dispatch_20261226.py
"""

import ast
import contextlib
import importlib.util
import logging
import sys
import tempfile
import time
import types
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install  # noqa: E402
from isolate_periodic_switches import install as _install_periodic_switches  # noqa: E402

install()
_install_periodic_switches()

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.endfield_material_dispatch as emd  # noqa: E402
import game_auto.runtime.endfield_war_echo as ew  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402
import game_auto.settings.paths as settings_paths  # noqa: E402
import game_auto.storage.workflow_db as workflow_db  # noqa: E402

FAILURES = []
LOG = logging.getLogger("suite")

FLOW_KEY = "EF_MATERIAL_DISPATCH"
ENTRY = (FLOW_KEY, "终末地物资调度全买", 7, "MaterialDispatchDirect")
IDENTITY = "2026-12-28"
SAT = datetime(2026, 12, 26, 17, 0)

EXPECTED_DEFAULT_TARGETS = [
    # 武陵 日用
    "武陵刻写券", "正本补元汤剂", "锦素炒饭", "潘师傅蛋羹", "陈皮拌笋",
    "蓄石秘剂", "洗灾秘剂", "回响秘剂",
    # 武陵 工业
    "武陵精锻助剂", "新锐武陵探物器", "新锐武陵罗盘", "武陵塔晶探针",
    # 四号谷地 日用
    "谷地刻写券", "附术铁瓶", "雅各布的遗产", "手撕虫肉", "星融果冻",
    "雾火之花", "软骨饼干",
    # 四号谷地 工业 / 人文
    "新锐谷地探物器", "新锐谷地罗盘",
    "髓质相机", "星门锁", "冲浪大赛门票", "耶尔什微风", "浪潮海石",
    "塞梦珂披巾", "前沿瞭望",
]


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


class FakeController:
    def __init__(self, results=None):
        self.logger = logging.getLogger("fake_ctrl")
        self.stop_current_task = False
        self.calls = []
        self.results = list(results or [])

    def execute_task(self, app_key, script_choice):
        self.calls.append((app_key, script_choice))
        if self.results:
            return self.results.pop(0)
        return True, "任务完成", 600


def _patch_maintenance(state):
    return patch(
        "game_auto.services.game_update_calendar.get_maintenance_state",
        return_value=state,
    )


def _fresh_db(prefix):
    tmp = tempfile.mkdtemp(prefix=prefix)
    return str(Path(tmp) / "workflow.sqlite3")


# ---------------------------------------------------------------------------
# 1. 门控纯函数
# ---------------------------------------------------------------------------
def test_gate_pure_functions():
    print("== 门控纯函数 ==")
    check("周六 17:00 的下次清空=周一 04:00",
          emd.next_reset_at(SAT) == datetime(2026, 12, 28, 4, 0),
          str(emd.next_reset_at(SAT)))
    check("周一 03:59 仍算本期清空",
          emd.next_reset_at(datetime(2026, 12, 28, 3, 59)) == datetime(2026, 12, 28, 4, 0))
    check("周一 04:00 整点算下一期",
          emd.next_reset_at(datetime(2026, 12, 28, 4, 0)) == datetime(2027, 1, 4, 4, 0),
          str(emd.next_reset_at(datetime(2026, 12, 28, 4, 0))))
    check("周五的下次清空是下周一",
          emd.next_reset_at(datetime(2026, 12, 25, 12, 0)) == datetime(2026, 12, 28, 4, 0))
    check("窗口开启=周六 04:00",
          emd.window_start_at(SAT) == datetime(2026, 12, 26, 4, 0),
          str(emd.window_start_at(SAT)))
    check("本期身份=清空日", emd.week_identity(SAT) == IDENTITY, emd.week_identity(SAT))

    cases = [
        (datetime(2026, 12, 25, 12, 0), False, "未到", "周五未开窗"),
        (datetime(2026, 12, 26, 3, 59), False, "未到", "周六 04:00 前 1 分钟"),
        (datetime(2026, 12, 26, 4, 0), True, "窗口", "周六 04:00 开窗"),
        (datetime(2026, 12, 26, 17, 0), True, "窗口", "周六 17:00（当前截图时点）"),
        (datetime(2026, 12, 27, 12, 0), True, "窗口", "周日"),
        (datetime(2026, 12, 28, 3, 59), True, "窗口", "周一 04:00 前 1 分钟"),
        (datetime(2026, 12, 28, 4, 0), False, "未到", "周一 04:00 清空后"),
    ]
    for now, expected, keyword, label in cases:
        due, reason = emd.window_gate(now)
        check(f"window {label}", due == expected and keyword in reason, f"{due} {reason}")

    due, reason = emd.window_gate(SAT, done_identity=IDENTITY)
    check("本期已买完→不跑", not due and "已买完" in reason, reason)
    due, reason = emd.window_gate(SAT, done_identity="2026-12-21")
    check("上期标记不挡本期", due and "窗口" in reason, reason)


# ---------------------------------------------------------------------------
# 2. 标记读写
# ---------------------------------------------------------------------------
def test_week_mark_store():
    print("== 本期标记读写 ==")
    db_path = _fresh_db("ga_material_dispatch_db_")
    ts = SAT.timestamp()
    check("读取空标记", emd.read_week_mark(FLOW_KEY, db_path) == "")
    due, reason, identity = emd.evaluate_gate(FLOW_KEY, now_ts=ts, db_path=db_path)
    check("无记录且窗口内→到期", due and identity == IDENTITY, f"{due} {reason}")
    emd.mark_week_done(FLOW_KEY, identity, db_path=db_path)
    check("写入后读到", emd.read_week_mark(FLOW_KEY, db_path) == IDENTITY)
    due, reason, identity = emd.evaluate_gate(FLOW_KEY, now_ts=ts, db_path=db_path)
    check("本期已写→不跑", not due and "已买完" in reason, reason)
    next_week_ts = datetime(2027, 1, 2, 12, 0).timestamp()
    due, reason, identity = emd.evaluate_gate(FLOW_KEY, now_ts=next_week_ts, db_path=db_path)
    check("跨期旧标记失效→下周窗口内到期", due and identity == "2027-01-04", f"{due} {identity}")
    with patch.object(workflow_db, "WorkflowDB", side_effect=RuntimeError("boom")):
        check("读库失败返回空串", emd.read_week_mark(FLOW_KEY) == "")


# ---------------------------------------------------------------------------
# 3. 调度层
# ---------------------------------------------------------------------------
def test_scheduler_due_now():
    print("== 调度层到期判定 ==")
    ctrl = FakeController()
    with patch.object(emd, "evaluate_gate", return_value=(True, "周末采购窗口内", IDENTITY)):
        due, week_state = tbr._interval_flow_due_now(ctrl, "ArknightsEndfield", FLOW_KEY, 7)
    check("门控到期透传", due is True and week_state == IDENTITY, f"{due} {week_state}")
    with patch.object(emd, "evaluate_gate", return_value=(False, "未到窗口", None)):
        due, week_state = tbr._interval_flow_due_now(ctrl, "ArknightsEndfield", FLOW_KEY, 7)
    check("门控未到期", due is False and week_state is None, f"{due} {week_state}")
    with patch.object(emd, "evaluate_gate", side_effect=RuntimeError("boom")), \
            patch.object(tbr, "is_interval_flow_due", return_value=True):
        due, week_state = tbr._interval_flow_due_now(ctrl, "ArknightsEndfield", FLOW_KEY, 7)
    check("门控异常不穿透并回落 N 天", due is True and week_state is None, f"{due} {week_state}")
    with patch.object(emd, "evaluate_gate", return_value=None), \
            patch.object(tbr, "is_interval_flow_due", return_value=False):
        due, _ = tbr._interval_flow_due_now(ctrl, "ArknightsEndfield", FLOW_KEY, 7)
    check("门控返回 None 也回落 N 天", due is False)


def test_scheduler_run_extra_entry():
    print("== 调度层执行附加流程 ==")
    db_path = _fresh_db("ga_material_dispatch_sched_")
    saved_checked = set(tbr._INTERVAL_CHECKED)
    try:
        tbr._INTERVAL_CHECKED.clear()
        with patch.object(settings_paths, "WORKFLOW_DB_PATH", db_path), \
                _patch_maintenance(None), \
                patch.object(tbr, "is_periodic_flow_enabled", return_value=True), \
                patch.object(tbr, "_verify_interval_flow_result", return_value=None), \
                patch.object(tbr, "_ensure_ok_ef_material_dispatch_task", return_value=Path(".")), \
                patch.object(tbr, "_ensure_ok_ef_war_echo_task", return_value=Path(".")), \
                patch.object(tbr, "_ok_ef_log_dir_for", return_value=""), \
                patch.object(tbr, "_read_ok_ef_result_since", return_value=None), \
                patch.object(emd, "evaluate_gate", return_value=(True, "周末采购窗口内", IDENTITY)):
            ctrl = FakeController(results=[(True, "任务完成", 600)])
            one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield", ENTRY)
            check("到期执行返回报告行", one is not None and one[1] is True, str(one))
            check("报告行含 ✅ 与物资调度",
                  one is not None and "✅" in one[0] and "物资调度" in one[0], str(one))
            check("执行方案透传",
                  ctrl.calls == [("ArknightsEndfield", "MaterialDispatchDirect")], str(ctrl.calls))
            check("写间隔标记", not btr.is_interval_flow_due(FLOW_KEY, 7))
            check("写本期标记", emd.read_week_mark(FLOW_KEY) == IDENTITY, emd.read_week_mark(FLOW_KEY))

            # 失败：不写任何标记
            workflow_db.WorkflowDB(db_path).set_task_meta(btr.interval_flow_meta_key(FLOW_KEY), "2026-01-01")
            workflow_db.WorkflowDB(db_path).set_task_meta(emd.week_meta_key(FLOW_KEY), "")
            ctrl = FakeController(results=[(False, "启动失败", 0)])
            one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield", ENTRY)
            check("失败返回 (行, False)", one is not None and one[1] is False, str(one))
            check("失败不写本期标记", emd.read_week_mark(FLOW_KEY) == "")
            check("失败后间隔仍到期", btr.is_interval_flow_due(FLOW_KEY, 7))

            # 脚本报错止损（ok-ef 日志监控命中 FAIL 标记）+ 本次日志确有 FAIL：
            # 报告要写清是物资调度任务报告失败，不是笼统的「脚本报错」。
            ctrl = FakeController(results=[(False, "脚本报错", 284)])
            with patch.object(tbr, "_read_ok_ef_result_since", return_value="FAIL"):
                one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield", ENTRY)
            check("脚本报错+结果标记 FAIL → 报告写清任务报告失败",
                  one is not None and one[1] is False
                  and "物资调度全买任务报告失败" in one[0], str(one))
            check("脚本报错+FAIL 不写本期标记", emd.read_week_mark(FLOW_KEY) == "")

            # 脚本报错但没有本次 FAIL 标记：仍走原「脚本报错」文案
            ctrl = FakeController(results=[(False, "脚本报错", 100)])
            one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield", ENTRY)
            check("脚本报错无 FAIL 标记 → 保留原失败文案",
                  one is not None and one[1] is False and "脚本报错" in one[0], str(one))

            # 进程正常退出但复核不过：不写标记
            ctrl = FakeController(results=[(True, "任务完成", 600)])
            with patch.object(tbr, "_verify_interval_flow_result",
                              return_value="未读到物资调度结果标记（无法确认已全买）"):
                one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield", ENTRY)
            check("复核不过判失败", one is not None and one[1] is False, str(one))
            check("复核不过不写本期标记", emd.read_week_mark(FLOW_KEY) == "")

            # 禁用：不启动
            with patch.object(tbr, "is_periodic_flow_enabled", return_value=False):
                ctrl = FakeController()
                check("流程禁用→None",
                      tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield", ENTRY) is None)
                check("禁用不调 execute_task", ctrl.calls == [])

        # _append_interval_report：主流程不跑、附加流程到期时也应报告
        with patch.object(settings_paths, "WORKFLOW_DB_PATH", _fresh_db("ga_material_dispatch_append_")), \
                _patch_maintenance(None), \
                patch.object(tbr, "is_periodic_flow_enabled", return_value=True), \
                patch.object(tbr, "_verify_interval_flow_result", return_value=None), \
                patch.object(tbr, "_ensure_ok_ef_material_dispatch_task", return_value=Path(".")), \
                patch.object(tbr, "_ensure_ok_ef_war_echo_task", return_value=Path(".")), \
                patch.object(ew, "evaluate_gate", return_value=(False, "本周已满星", None)), \
                patch.object(emd, "evaluate_gate", return_value=(True, "周末采购窗口内", IDENTITY)):
            ctrl = FakeController(results=[(True, "任务完成", 600)])
            report, warnings = [], []
            tbr._append_interval_report(ctrl, "ArknightsEndfield", report, warnings)
            check("附加流程单独写报告", len(report) == 1 and "物资调度" in report[0], str(report))
            check("附加流程调用 MaterialDispatchDirect",
                  ctrl.calls == [("ArknightsEndfield", "MaterialDispatchDirect")], str(ctrl.calls))
            check("记入 checked", "ArknightsEndfield" in tbr._INTERVAL_CHECKED)
    finally:
        tbr._INTERVAL_CHECKED.clear()
        tbr._INTERVAL_CHECKED.update(saved_checked)


# ---------------------------------------------------------------------------
# 4. 结果标记复核
# ---------------------------------------------------------------------------
def test_result_marker_verification():
    print("== 结果标记复核 ==")
    tmp = Path(tempfile.mkdtemp(prefix="ga_material_dispatch_log_"))
    now = time.time()
    old = datetime.fromtimestamp(now - 3600).strftime("%Y-%m-%d %H:%M:%S")
    fresh = datetime.fromtimestamp(now + 1).strftime("%Y-%m-%d %H:%M:%S")
    log = tmp / "ok-script.log"
    prefix = tbr._MATERIAL_DISPATCH_RESULT_PREFIX
    log.write_text(f"{old} INFO TaskExecutor {prefix}SUCCESS\n", encoding="utf-8")
    check("旧运行 SUCCESS 不算本次",
          tbr._read_ok_ef_result_since(str(tmp), now, prefix) is None)
    log.write_text(
        f"{old} INFO TaskExecutor {prefix}SUCCESS\n"
        f"{fresh} INFO TaskExecutor {prefix}FAIL\n",
        encoding="utf-8",
    )
    check("本次 FAIL 压过旧 SUCCESS",
          tbr._read_ok_ef_result_since(str(tmp), now, prefix) == "FAIL")
    log.write_text(
        f"{fresh} INFO TaskExecutor {prefix}FAIL\n"
        f"{fresh} INFO TaskExecutor {prefix}SUCCESS\n",
        encoding="utf-8",
    )
    check("取最后一条标记", tbr._read_ok_ef_result_since(str(tmp), now, prefix) == "SUCCESS")
    with patch.object(tbr, "_ok_ef_log_dir_for", return_value=str(tmp)):
        check("SUCCESS 复核通过",
              tbr._verify_interval_flow_result("ArknightsEndfield", FLOW_KEY, now, LOG) is None)
        log.write_text(f"{fresh} INFO TaskExecutor {prefix}FAIL\n", encoding="utf-8")
        reason = tbr._verify_interval_flow_result("ArknightsEndfield", FLOW_KEY, now, LOG)
        check("FAIL 复核失败", bool(reason) and "失败" in reason, str(reason))
    empty = Path(tempfile.mkdtemp(prefix="ga_material_dispatch_log_empty_"))
    with patch.object(tbr, "_ok_ef_log_dir_for", return_value=str(empty)):
        reason = tbr._verify_interval_flow_result("ArknightsEndfield", FLOW_KEY, now, LOG)
        check("无标记复核失败", bool(reason) and "未读到" in reason and "物资调度" in reason, str(reason))
    check("其他周期流程不复核",
          tbr._verify_interval_flow_result("ArknightsEndfield", "HSR_MONTHLY", now, LOG) is None)
    # 战争回响旧入口仍按旧前缀读取
    log.write_text(
        f"{fresh} INFO TaskExecutor WarEchoBothTask:WarEchoResult:SUCCESS\n", encoding="utf-8"
    )
    check("战争回响旧读取入口仍可用",
          tbr._read_war_echo_result_since(str(tmp), now) == "SUCCESS")


# ---------------------------------------------------------------------------
# 5. 仓库任务同步 + 跨仓库契约
# ---------------------------------------------------------------------------
def _task_source() -> Path:
    return PROJECT_ROOT / "tools" / "ok_ef_tasks" / "material_dispatch_buy_all_task.py"


def test_repo_task_contract():
    print("== 仓库内 ok-ef 自定义任务契约 ==")
    src = _task_source()
    check("任务文件存在", src.is_file(), str(src))
    if not src.is_file():
        return
    text = src.read_text(encoding="utf-8")
    try:
        tree = ast.parse(text)
        compile(text, str(src), "exec")
        check("语法可编译", True)
    except SyntaxError as exc:
        check("语法可编译", False, str(exc))
        return
    constants = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in ("DEFAULT_SHOPPING_LIST", "TARGET_AREAS", "RESULT_PREFIX"):
                with contextlib.suppress(ValueError, SyntaxError):
                    constants[name] = ast.literal_eval(node.value)
    check("默认购物清单=2026-12-26 截图 28 项",
          constants.get("DEFAULT_SHOPPING_LIST") == EXPECTED_DEFAULT_TARGETS,
          str(constants.get("DEFAULT_SHOPPING_LIST")))
    check("地区顺序=武陵→四号谷地",
          constants.get("TARGET_AREAS") == ("武陵", "四号谷地"),
          str(constants.get("TARGET_AREAS")))
    check("结果标记格式",
          constants.get("RESULT_PREFIX") == "MaterialDispatchBuyAllTask:MaterialDispatchResult:",
          str(constants.get("RESULT_PREFIX")))
    class_names = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
    check("MaterialDispatchBuyAllTask 类存在",
          "MaterialDispatchBuyAllTask" in class_names, str(class_names))
    check("任务名=物资调度全买", "物资调度全买" in text)
    check("含结果 SUCCESS/FAIL 落盘", "SUCCESS" in text and "FAIL" in text)
    check("含稳定需求物资页签切换", "stable_materials_tab" in text)
    check("含已售罄分区判断", "已售罄" in text)


def _load_task_module():
    """按 stub 依赖加载仓库内 ok-ef 自定义任务模块（不碰 ok-ef 运行环境）。"""
    stub_mods = {}

    def _stub(name, **attrs):
        mod = types.ModuleType(name)
        mod.__path__ = []
        for k, v in attrs.items():
            setattr(mod, k, v)
        stub_mods[name] = mod
        return mod

    def _edit_distance(left, right, max_distance=None):
        if len(left) > len(right):
            left, right = right, left
        if max_distance is not None and len(right) - len(left) > max_distance:
            return None
        prev = list(range(len(left) + 1))
        for i, rc in enumerate(right, 1):
            cur = [i]
            for j, lc in enumerate(left, 1):
                cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j - 1] + (lc != rc)))
            if max_distance is not None and min(cur) > max_distance:
                return None
            prev = cur
        dist = prev[-1]
        return dist if max_distance is None or dist <= max_distance else None

    _stub("src")
    _stub("src.core")
    _stub(
        "src.core.sequence_parser",
        parse_sequence_list=lambda v: list(v)
        if isinstance(v, (list, tuple))
        else [s.strip() for s in str(v or "").split(",") if s.strip()],
    )
    _stub("src.data")
    _stub(
        "src.data.FeatureList",
        FeatureList=types.SimpleNamespace(
            skip_dialog_confirm="skip_dialog_confirm",
            transaction_overview="transaction_overview",
        ),
    )
    _stub("src.data.world_map", areas_list=["武陵", "四号谷地"])
    _stub("src.tasks")
    _stub("src.tasks.mixin")
    _stub("src.tasks.mixin.common", Common=type("Common", (), {}), edit_distance=_edit_distance)
    for parent, child in (
        ("src", "src.core"),
        ("src", "src.data"),
        ("src", "src.tasks"),
        ("src.core", "src.core.sequence_parser"),
        ("src.data", "src.data.FeatureList"),
        ("src.data", "src.data.world_map"),
        ("src.tasks", "src.tasks.mixin"),
        ("src.tasks.mixin", "src.tasks.mixin.common"),
    ):
        setattr(stub_mods[parent], child.rsplit(".", 1)[-1], stub_mods[child])
    saved = {name: sys.modules.get(name) for name in stub_mods}
    sys.modules.update(stub_mods)
    try:
        spec = importlib.util.spec_from_file_location(
            "ok_ef_material_dispatch_task_under_test", _task_source()
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old


def _box(x, y, name, w=176, h=26):
    return types.SimpleNamespace(x=x, y=y, width=w, height=h, name=name)


def test_sold_out_card_handling():
    """2026-12-27 #1073：卖空的卡留在原位仍命中白名单，必须按售罄证据过滤/跳过。"""
    print("== 售罄卡处理（#1073 回归）==")
    mod = _load_task_module()
    H = 1080

    def name_box(x=152, y=525, text="武陵刻写券", w=111):
        return _box(x, y, text, w=w)

    # 坐标取自 12-27 14:59 实帧 onnxocr v6 输出（1920×1080）：名 x152..263 y525..553、
    # 售罄戳 x174..240 y397..435、库存 x110..162 y304..329、同名第二张 x383..492 库存10。
    n1 = name_box(x=152, y=525, text="武陵刻写券", w=111)
    stock0 = _box(110, 304, "库存0", 60, 25)
    stamp = _box(174, 397, "售罄", 66, 38)
    stock10 = _box(110, 304, "库存 10", 70, 25)
    check("同列库存 0 → 售罄证据", mod.card_sold_out_evidence(n1, [n1, stock0], H))
    check("同列售罄戳（售罄/-售罄-）→ 售罄证据",
          mod.card_sold_out_evidence(n1, [n1, stamp], H)
          and mod.card_sold_out_evidence(n1, [n1, _box(174, 397, "-售罄-", 66, 38)], H))
    check("同列只有「库存」字样无数值 → 不算售罄",
          not mod.card_sold_out_evidence(n1, [n1, _box(110, 304, "库存", 52, 25)], H))
    check("同列库存 10 → 不算售罄", not mod.card_sold_out_evidence(n1, [n1, stock10], H))
    n2 = name_box(x=383, y=523, w=109)
    s2 = _box(337, 304, "库存10", 79, 25)
    check("邻列库存 0 不误伤本卡", not mod.card_sold_out_evidence(n2, [n1, n2, stock0, s2], H))
    check("本列库存 0 仍命中（同排另一张正常卡在）", mod.card_sold_out_evidence(n1, [n1, n2, stock0, s2], H))
    check("实帧同排：售罄卡命中而库存 10 的同名卡不命",
          mod.card_sold_out_evidence(n1, [n1, n2, stock0, s2, stamp], H)
          and not mod.card_sold_out_evidence(n2, [n1, n2, stock0, s2, stamp], H))
    n_row2 = name_box(x=112, y=845)
    check("上一行售罄戳不串到下一行",
          not mod.card_sold_out_evidence(
              n_row2, [n1, n_row2, stamp, _box(116, 620, "库存 40", 72, 22)], H))
    check("下一行自己的售罄戳能命中",
          mod.card_sold_out_evidence(n_row2, [n_row2, _box(150, 724, "售罄", 110, 22)], H))

    cls = mod.MaterialDispatchBuyAllTask
    check("分区标题「已售罄」能识别", cls._sold_out_header_y(None, [_box(100, 900, "已售罄", 80, 24)]) is not None)
    for label in ("售罄", "-售罄-"):
        check(f"卡片标记「{label}」不当分区标题",
              cls._sold_out_header_y(None, [_box(150, 404, label, 110, 22)]) is None)

    def _harness(scans, buy_results):
        obj = cls.__new__(cls)
        obj.width = 1920
        obj.height = H
        obj._bought = 0
        obj.logs = []
        state = {"scan": 0, "buy": 0, "buy_goods": []}

        def scan():
            idx = min(state["scan"], len(scans) - 1)
            state["scan"] += 1
            return scans[idx]

        def buy_one(good):
            state["buy_goods"].append(good.name)
            res = buy_results[min(state["buy"], len(buy_results) - 1)]
            state["buy"] += 1
            return res

        obj._scroll_to_top = lambda: None
        obj._scan_shop_boxes = scan
        obj._buy_one = buy_one
        obj.scroll_relative = lambda *a, **k: None
        obj.sleep = lambda *a, **k: None
        obj.wait_ui_stable = lambda *a, **k: None
        obj.log_info = lambda msg: obj.logs.append(("info", msg))
        obj.log_warning = lambda msg: obj.logs.append(("warn", msg))
        obj.log_error = lambda msg: obj.logs.append(("error", msg))
        return obj, state

    patterns = [__import__("re").compile("武陵刻写券")]
    header = _box(100, 930, "已售罄", 80, 24)
    s2_zero = _box(337, 304, "库存 0", 79, 25)

    # A：首档卖空（库存 0/售罄戳）→ 过滤掉，同名下一档照买，买到后到已售罄分区收口
    for extra, label in ((stock0, "库存 0"), (stamp, "售罄戳")):
        n2b = name_box(x=383, y=523, w=109)
        scan_before = [n1, n2b, extra, s2, header]
        scan_after = [n1, n2b, stock0, s2_zero, header]
        obj, state = _harness([scan_before, scan_after], [("bought", None)])
        ok = obj._buy_all_in_shop("武陵", patterns)
        check(f"[{label}] 卖空首卡+同名活卡 → 只买活卡并收口 SUCCESS",
              ok is True and state["buy_goods"] == ["武陵刻写券"] and obj._bought == 1,
              f"{ok} {state['buy_goods']}")
        check(f"[{label}] 无购买失败错误日志",
              all(level != "error" for level, _ in obj.logs), obj.logs)

    # B：OCR 漏识售罄证据 → 点开无确认按钮后跳过该卡继续买同名下一档；
    # 地区收口时仍报 FAIL（不把「未能确认可购」当买完）。
    n2c = name_box(x=383, y=523, w=109)
    scan_no_evidence = [n1, n2c, s2]
    scan_after_b = [n1, n2c, stock0, s2_zero, header]
    obj, state = _harness(
        [scan_no_evidence, scan_no_evidence, scan_after_b],
        [("unavailable", scan_no_evidence), ("bought", None)],
    )
    ok = obj._buy_all_in_shop("武陵", patterns)
    check("漏识售罄：跳过该卡并继续买到同名下一档",
          state["buy_goods"] == ["武陵刻写券", "武陵刻写券"] and obj._bought == 1, state)
    check("漏识售罄：地区收口判 FAIL（有 1 张未能确认可购）", ok is False, ok)
    check("漏识售罄：错误日志写清未能确认可购",
          any(level == "error" and "未能确认可购" in msg for level, msg in obj.logs), obj.logs)

    # C：全程无售罄证据且点不开（调度券不足形态）→ 不得给 SUCCESS
    n_only = name_box(x=152)
    obj, state = _harness([[n_only]], [("unavailable", [n_only])])
    ok = obj._buy_all_in_shop("武陵", patterns)
    check("全程无确认按钮且无售罄证据 → FAIL 不假成功", ok is False, ok)

    # D：未知 outcome（防御分支；正常流程不再产出 "failed"）→ 仍立即 FAIL
    obj, state = _harness([[name_box(x=152), name_box(x=383, y=523, w=109)]], [("failed", None)])
    ok = obj._buy_all_in_shop("武陵", patterns)
    check("未知 outcome 走防御分支 → FAIL", ok is False and obj._bought == 0, (ok, obj._bought))

    # E：确认购买两次都没成交（not_purchased）→ 跳过这张继续买下一张，收口才判 FAIL
    # （2026-12-27 实况：一张卡点不动就把该地区剩下 7/15 项全废掉）
    n_e = name_box(x=152)
    scan_e = [n_e, name_box(x=383, y=523, w=109)]
    scan_e_after = [name_box(x=152), stock0, header]
    obj, state = _harness(
        [scan_e, scan_e, scan_e_after],
        [("not_purchased", scan_e), ("bought", None)],
    )
    ok = obj._buy_all_in_shop("武陵", patterns)
    check("未成交 → 不中断，继续买下一张",
          state["buy_goods"] == ["武陵刻写券", "武陵刻写券"] and obj._bought == 1, state)
    check("未成交 → 地区收口判 FAIL（不当买完）", ok is False, ok)
    check("未成交 → 跳过与收口都写日志",
          any(level == "warn" and "未成交" in msg for level, msg in obj.logs)
          and any(level == "error" and "未成交" in msg for level, msg in obj.logs), obj.logs)


def test_buy_one_confirm_retry():
    print("== 确认点击分段重试（2026-12-27 卡死复盘）==")
    mod = _load_task_module()
    cls = mod.MaterialDispatchBuyAllTask

    class Good:
        name = "蓄石秘剂"

    def make(popup_seq, button_seq=(True,)):
        obj = cls.__new__(cls)
        obj.width, obj.height = 1920, 1080
        obj.logs = []
        calls = {"click": [], "popup": [], "back": 0, "shot": 0, "ocr": 0}
        state = {"popup": list(popup_seq), "button": list(button_seq)}
        obj.log_info = lambda m: obj.logs.append(("info", m))
        obj.log_warning = lambda m: obj.logs.append(("warn", m))
        obj.log_error = lambda m: obj.logs.append(("error", m))
        obj.sleep = lambda *a, **k: None
        obj.wait_ui_stable = lambda *a, **k: None
        obj.box_of_screen = lambda *a, **k: "BOX"
        obj.plus_max = lambda: True
        obj._scan_shop_boxes = lambda: ["SCAN"]

        def _back(*a, **k):
            calls["back"] += 1

        obj.back = _back
        obj.click = lambda target: calls["click"].append(target)
        obj.wait_feature = lambda **kw: state["button"].pop(0) if state["button"] else None

        def _pop_up(**kw):
            calls["popup"].append(kw.get("time_out"))
            return state["popup"].pop(0) if state["popup"] else False

        obj.wait_pop_up = _pop_up

        def _shot(*a, **k):
            calls["shot"] += 1

        obj.screenshot = _shot

        def _ocr(*a, **k):
            calls["ocr"] += 1
            return [_box(0, 0, "操作过快，请稍后再试", 300, 24)]

        obj.ocr = _ocr
        return obj, calls

    good = Good()

    # 1) 首段就等到成功弹窗：只点一次确认，不取证、不重点
    obj, calls = make([True])
    outcome, fresh = cls._buy_one(obj, good)
    check("首次即成 → bought，只点一次确认且不取证",
          outcome == "bought" and fresh is None and len(calls["click"]) == 2
          and calls["popup"] == [mod.CONFIRM_WAIT_FIRST] and calls["shot"] == 0,
          (outcome, calls))

    # 2) 首段落空、确认按钮还在 → 先取证，再原地重点一次即成交
    obj, calls = make([False, True], button_seq=(True, True))
    outcome, fresh = cls._buy_one(obj, good)
    check("首段落空 → 取证后重点一次买成",
          outcome == "bought" and len(calls["click"]) == 3
          and calls["popup"] == [mod.CONFIRM_WAIT_FIRST, mod.CONFIRM_WAIT_RETRY]
          and calls["shot"] == 1 and calls["ocr"] == 1 and calls["back"] == 0,
          (outcome, calls))
    check("取证把游戏原话写进日志",
          any(level == "warn" and "操作过快" in msg for level, msg in obj.logs), obj.logs)

    # 3) 两次都不成交 → not_purchased，关弹窗并交回重扫结果
    obj, calls = make([False, False], button_seq=(True, True))
    outcome, fresh = cls._buy_one(obj, good)
    check("两次都不成交 → not_purchased 且关弹窗重扫",
          outcome == "not_purchased" and fresh == ["SCAN"] and calls["back"] == 1
          and any(level == "error" and "两次" in msg for level, msg in obj.logs),
          (outcome, calls))

    # 4) 首段落空且确认按钮已消失（弹窗已关）→ 不再盲点原坐标
    obj, calls = make([False], button_seq=(True, None))
    outcome, fresh = cls._buy_one(obj, good)
    check("按钮已消失 → 不重点（防点到商店列表误开卡）",
          outcome == "not_purchased" and len(calls["click"]) == 2
          and calls["popup"] == [mod.CONFIRM_WAIT_FIRST], (outcome, calls))


def test_task_sync():
    print("== 仓库内任务同步 ==")
    src = _task_source()
    if not src.is_file():
        check("任务文件存在", False, str(src))
        return
    tmp = Path(tempfile.mkdtemp(prefix="ga_material_dispatch_task_"))
    target = tbr._ensure_ok_ef_material_dispatch_task("ArknightsEndfield", None, source=src, install_root=tmp)
    expected = tmp / "data" / "apps" / "ok-ef" / "working" / "ok_tasks" / "material_dispatch_buy_all_task.py"
    check("同步到 ok_tasks", target == expected and expected.is_file(), str(target))
    check("同步内容一致", expected.is_file() and expected.read_bytes() == src.read_bytes())
    expected.write_text("# stale\n", encoding="utf-8")
    target2 = tbr._ensure_ok_ef_material_dispatch_task("ArknightsEndfield", None, source=src, install_root=tmp)
    check("旧内容会被覆盖更新", target2 == expected and expected.read_bytes() == src.read_bytes())
    missing = tbr._ensure_ok_ef_material_dispatch_task(
        "ArknightsEndfield", None, source=tmp / "missing.py", install_root=tmp
    )
    check("源文件缺失返回 None 不抛", missing is None)


# ---------------------------------------------------------------------------
# 6. 接线 / 注册表 / 启动方案
# ---------------------------------------------------------------------------
def test_wiring_and_registry():
    print("== 接线与注册表 ==")
    check("附加映射含物资调度",
          tbr._EXTRA_INTERVAL_FLOWS.get("ArknightsEndfield") == [ENTRY],
          str(tbr._EXTRA_INTERVAL_FLOWS))
    check("主映射仍只有战争回响",
          tbr._INTERVAL_FLOW_BY_APP == {
              "ArknightsEndfield": ("EF_WAR_ECHO", "终末地战争回响三档", 7, "WarEchoDirect")},
          str(tbr._INTERVAL_FLOW_BY_APP))
    check("周期条目聚合包含主+附加",
          tbr._interval_entries_for("ArknightsEndfield") == [
              ("EF_WAR_ECHO", "终末地战争回响三档", 7, "WarEchoDirect"), ENTRY],
          str(tbr._interval_entries_for("ArknightsEndfield")))
    check("两条都走按周门控",
          frozenset({"EF_WAR_ECHO", FLOW_KEY}) == tbr._WEEK_GATED_INTERVAL_FLOWS,
          str(tbr._WEEK_GATED_INTERVAL_FLOWS))
    rows = [r for r in tbr.iter_periodic_flows() if r["flow_key"] == FLOW_KEY]
    check("周期开关列表收录物资调度",
          len(rows) == 1 and rows[0]["label"] == "终末地物资调度全买"
          and rows[0]["cycle"] == "每周" and rows[0]["game"] == "明日方舟：终末地", str(rows))
    specs = [s for s in tbr._periodic_specs() if s.flow_key == FLOW_KEY]
    check("周期巡检收录物资调度",
          len(specs) == 1 and specs[0].interval_days == 7, str(specs))

    import inspect  # noqa
    check("到期判定调用物资调度门控",
          "endfield_material_dispatch.evaluate_gate(flow_key, app_key)"
          in inspect.getsource(tbr._interval_flow_due_now))
    check("执行前同步仓库内任务",
          "_ensure_ok_ef_material_dispatch_task"
          in inspect.getsource(tbr._run_pending_interval_flow))
    check("附加流程经 _interval_entries_for 接线",
          "_interval_entries_for(app_key)" in inspect.getsource(tbr._append_interval_report))
    batch_src = inspect.getsource(tbr.run_task_batch)
    check("批次两条出口与收尾补漏仍接线",
          batch_src.count("_append_interval_report(controller, app_key, report, warnings)") >= 2
          and "_sweep_pending_interval_flows(controller, report, warnings)" in batch_src)

    # 用合成配置验证「启动方式」解析：MaterialDispatchDirect 只在调度层方案里，不进下拉。
    from game_auto.runtime.automation_controller import AutomationController  # noqa
    synthetic = {
        "ok_script_log_monitor": {"log_dir": "X:/fake/logs"},
        "launcher_options": [{"name": "DailyDefault", "launcher": "X:/fake/ok-ef.exe",
                              "launcher_params": ["-t", "1", "-e"],
                              "script_process_name": "ok-ef.exe", "type": "script"}],
        "periodic_launch_options": [{
            "name": "MaterialDispatchDirect", "display_name": "物资调度全买", "type": "script",
            "launcher": "X:/fake/ok-ef.exe",
            "launcher_params": ["-t", "MaterialDispatchBuyAllTask", "-e"],
            "script_process_name": "ok-ef.exe",
        }],
    }
    lc, _st, sc = AutomationController._select_launch_config(synthetic, "MaterialDispatchDirect")
    check("调度层方案可解析",
          sc == "MaterialDispatchDirect"
          and lc["launcher_params"] == ["-t", "MaterialDispatchBuyAllTask", "-e"],
          f"{sc} {lc}")
    check("调度层方案打 _periodic_direct 标（跳过日常报告门控）",
          lc.get("_periodic_direct") is True, str(lc.get("_periodic_direct")))
    lc0, _st0, sc0 = AutomationController._select_launch_config(synthetic, None)
    check("空方案仍默认日常", sc0 == "DailyDefault", str(sc0))
    check("日常方案不打 _periodic_direct 标", not lc0.get("_periodic_direct"), str(lc0.get("_periodic_direct")))
    check("调度层方案继承监控配置",
          lc.get("ok_script_log_monitor") == lc0.get("ok_script_log_monitor")
          and lc.get("ok_script_log_monitor") is not None)
    from game_auto.games.endfield import PROFILE as _EF_PROFILE
    check("默认监控 error_markers 含物资调度 FAIL 标记",
          "MaterialDispatchBuyAllTask:MaterialDispatchResult:FAIL"
          in _EF_PROFILE.default_app["ok_script_log_monitor"]["error_markers"])


def main():
    logging.basicConfig(level=logging.WARNING)
    test_gate_pure_functions()
    test_week_mark_store()
    test_scheduler_due_now()
    test_scheduler_run_extra_entry()
    test_result_marker_verification()
    test_repo_task_contract()
    test_sold_out_card_handling()
    test_buy_one_confirm_retry()
    test_task_sync()
    test_wiring_and_registry()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
