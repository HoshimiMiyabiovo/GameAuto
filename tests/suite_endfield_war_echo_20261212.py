# -*- coding: utf-8 -*-
"""终末地战争回响三档（周期流程）回归（2026-12-12，2026-12-15 扩三档，
2026-12-19 改按赛季轮换周门控）。

锁定：
1. interval 门控纯函数：无记录/首次执行到期、未到期、恰好到期、超期、
   坏标记按到期（宁可多跑一次）、时钟回拨保守跳过；
2. 标记读写走 workflow.sqlite3 的 task_meta（interval_flow:<KEY>），
   读库失败按到期处理；
2b. 轮换周门控（endfield_war_echo）：warEchoes.seasons[0].weeks[0] 解析、
   本周身份、每关星级统计、满星判定，以及「已打过 > 已满星 > 周已结束 >
   余量不足 > 该跑」的判定顺序；周标记读写；实时/缓存两条取数路径与降级；
3. 批次调度层 _run_pending_interval_flow 全链：无映射/停止/未到期/维护/
   到期执行 execute_task(方案 WarEchoDirect)/成功写标记/失败不写标记/
   异常不拖垮批次；周门控优先、拿不到周数据回落 N 天（7 天）；
4. run_task_batch 三处接线（两条出口 + 收尾补漏）；
5. 本机 app_config.json 的启动方案：launcher_options 只留日常 DailyDefault
   （与 games/endfield.py default_app 等价，GUI 下拉数据源），WarEchoDirect
   在调度层专用 periodic_launch_options 且参数指向 ok_tasks 任务类名；
6. 跨仓库契约：ok_tasks/war_echo_both_task.py 定义 WarEchoBothTask 类
   （仓库内规范版本 tools/ok_ef_tasks/war_echo_both_task.py，调度前自动同步进
   ok-ef 工作目录；含三档遍历/结果标记）。

跑法：.venv\\Scripts\\python.exe tests\\suite_endfield_war_echo_20261212.py
"""

import json
import logging
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

if hasattr(sys.stdout, "reconfigure"):
    # GBK 控制台打 ✅/❌ 会 UnicodeEncodeError（GBK 无这些字符），统一 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install  # noqa: E402
from isolate_periodic_switches import install as _install_periodic_switches  # noqa: E402

install()  # 沙箱 mkdtemp 垫片（0700 目录坑）
# 本机 app_config.periodic_flow_switches 不参与调度断言（2026-12-14）
_install_periodic_switches()

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.endfield_war_echo as ew  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402
import game_auto.settings.paths as settings_paths  # noqa: E402

FAILURES = []
LOG = logging.getLogger("suite")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


# ---------------------------------------------------------------------------
# 1. interval 门控纯函数
# ---------------------------------------------------------------------------
def test_interval_pure_functions():
    print("== interval 门控纯函数 ==")
    today = date(2026, 12, 12)

    check("meta_key 格式", btr.interval_flow_meta_key("EF_WAR_ECHO") == "interval_flow:EF_WAR_ECHO")

    check("parse None", btr.parse_interval_flow_stored(None) is None)
    check("parse 空", btr.parse_interval_flow_stored("") is None)
    check("parse 正常", btr.parse_interval_flow_stored("2026-12-01") == date(2026, 12, 1))
    check("parse 带垃圾后缀", btr.parse_interval_flow_stored("2026-12-01|extra") == date(2026, 12, 1))
    check("parse 坏格式", btr.parse_interval_flow_stored("not-a-date") is None)

    cases = [
        (None, True, "无记录到期"),
        ("", True, "空记录到期"),
        ("bad-format", True, "坏格式按到期"),
        ("2026-12-11", False, "昨天不算到期"),
        ("2026-11-29", False, "差 1 天满周期（13 天）"),
        ("2026-11-28+1", True, None),  # 占位，实际用 date 计算
    ]
    for stored, expected_due, label in cases:
        if label is None:
            continue
        due, reason = btr.interval_flow_due(stored, today, 14)
        check(f"due {label}: {stored!r}", due == expected_due, reason)

    # 恰好 14 天与超期：last = today - 14 → elapsed=14 ≥ 14 → 到期
    due, reason = btr.interval_flow_due((today - timedelta(days=14)).isoformat(), today, 14)
    check("due 恰好 14 天到期", due, reason)
    due, reason = btr.interval_flow_due((today - timedelta(days=20)).isoformat(), today, 14)
    check("due 超期 20 天到期", due, reason)
    # 时钟回拨：last 在未来 → 保守跳过
    due, reason = btr.interval_flow_due((today + timedelta(days=1)).isoformat(), today, 14)
    check("due 时钟回拨保守跳过", not due, reason)


# ---------------------------------------------------------------------------
# 2. 标记读写（临时 DB）
# ---------------------------------------------------------------------------
def test_interval_meta_store():
    print("== interval 标记读写 ==")
    tmp = tempfile.mkdtemp(prefix="ga_war_echo_db_")
    db_path = str(Path(tmp) / "workflow.sqlite3")
    with patch.object(settings_paths, "WORKFLOW_DB_PATH", db_path):
        today = date.today()
        check("无标记到期", btr.is_interval_flow_due("K1", 14, today=today))
        btr.mark_interval_flow_done("K1", today)
        check("写入今天后未到期", not btr.is_interval_flow_due("K1", 14, today=today))
        btr.mark_interval_flow_done("K1", today - timedelta(days=14))
        check("14 天前标记到期", btr.is_interval_flow_due("K1", 14, today=today))
        btr.mark_interval_flow_done("K1", today - timedelta(days=13))
        check("13 天前标记未到期", not btr.is_interval_flow_due("K1", 14, today=today))
        # 坏标记按到期（宁可多跑一次）
        from game_auto.storage.workflow_db import WorkflowDB  # noqa
        db = WorkflowDB(db_path)
        db.set_task_meta(btr.interval_flow_meta_key("K2"), "garbage")
        check("坏标记按到期", btr.is_interval_flow_due("K2", 14, today=today))
        # 读库失败按到期
        with patch.object(settings_paths, "WORKFLOW_DB_PATH", r"Z:\definitely\not\here\db.sqlite3"):
            check("读库失败按到期", btr.is_interval_flow_due("K3", 14, today=today))


# ---------------------------------------------------------------------------
# 2b. 赛季轮换周门控（2026-12-19 接入）
# ---------------------------------------------------------------------------
# 固定时间基准：只当相对基准用（2026-12-12 前后），周内/换批余量都相对它算。
NOW = 1797268000.0


def _week_payload(stars=(0, 0, 0), end_in=4 * 86400, week="游离轮换Ⅳ"):
    """造一份森空岛 card/detail 结构（字段名与实测一致：warEchoes.seasons[0].weeks[0]）。"""
    groups = [{"star": int(star), "plusTask": False, "name": f"关卡{i + 1}"}
              for i, star in enumerate(stars)]
    return {
        "warEchoes": {
            "seasons": [{
                "id": "7",
                "name": "游离赛季",
                "startTs": str(int(NOW - 3 * 86400)),
                "endTs": str(int(NOW + 19 * 86400)),
                "stars": sum(int(s) for s in stars),
                "allPlusTasks": False,
                "weeks": [{
                    "id": "3",
                    "name": week,
                    "startTs": str(int(NOW - 3 * 86400)),
                    "endTs": str(int(NOW + end_in)),
                    "stars": sum(int(s) for s in stars),
                    "allPlusTasks": False,
                    "dungeonGroups": groups,
                }],
            }],
        },
    }


def test_week_pure_functions():
    print("== 轮换周门控纯函数 ==")
    week = ew.extract_week(_week_payload(stars=(3, 2, 1), end_in=4 * 86400))
    check("解析到当周", week is not None and week["week_name"] == "游离轮换Ⅳ", str(week))
    if week is None:
        return
    check("赛季名带上", week["season_name"] == "游离赛季", str(week))
    check("endTs 转 int", week["end_ts"] == int(NOW + 4 * 86400), str(week["end_ts"]))
    check("每关星级", [g["star"] for g in week["groups"]] == [3, 2, 1], str(week["groups"]))
    check("已拿星数", ew.week_stars(week) == 6, str(ew.week_stars(week)))
    check("未满星", not ew.is_week_full(week))
    check("满星判定", ew.is_week_full(ew.extract_week(_week_payload(stars=(3, 3, 3)))))
    check("身份含周名与 endTs",
          ew.week_identity(week) == f"游离赛季|游离轮换Ⅳ|{int(NOW + 4 * 86400)}", ew.week_identity(week))
    # 缓存文件外层套了 result/data/raw/detail 也要能找
    nested = {"fetched_at": NOW, "result": {"data": {"raw": {"detail": _week_payload(stars=(1, 1, 1))}}}}
    check("嵌套结构可解析", ew.extract_week(nested) is not None)
    check("空结构返回 None", ew.extract_week({}) is None and ew.extract_week(None) is None)
    check("缺 endTs 返回 None", ew.parse_week({"name": "x", "dungeonGroups": []}) is None)
    check("无 weeks 返回 None", ew.extract_week({"warEchoes": {"seasons": [{}]}}) is None)


def test_week_gate_matrix():
    print("== 轮换周判定顺序 ==")
    week = ew.extract_week(_week_payload(stars=(3, 2, 1), end_in=4 * 86400))
    identity = ew.week_identity(week)
    due, reason = ew.week_gate(week, NOW)
    check("未满星且有余量→跑", due and "未满星" in reason, reason)
    due, reason = ew.week_gate(week, NOW, done_identity=identity)
    check("本周已打过→不跑", (not due) and "已打过" in reason, reason)
    due, reason = ew.week_gate(week, NOW, done_identity=identity.replace("Ⅳ", "Ⅲ"))
    check("标记是上一周→照跑", due, reason)
    full = ew.extract_week(_week_payload(stars=(3, 3, 3), end_in=4 * 86400))
    due, reason = ew.week_gate(full, NOW)
    check("满星→不跑", (not due) and "满星" in reason, reason)
    ending = ew.extract_week(_week_payload(stars=(0, 0, 0), end_in=10 * 60))
    due, reason = ew.week_gate(ending, NOW)
    check("距换批不足 20 分钟→不跑", (not due) and "轮换" in reason, reason)
    due, reason = ew.week_gate(ending, NOW, min_remaining_sec=60)
    check("余量阈值可调", due, reason)
    past = ew.extract_week(_week_payload(end_in=-60))
    due, reason = ew.week_gate(past, NOW)
    check("周已结束→不跑", (not due) and "结束" in reason, reason)


def test_week_mark_store():
    print("== 周标记读写 + evaluate_gate ==")
    tmp = tempfile.mkdtemp(prefix="ga_war_echo_week_db_")
    db_path = str(Path(tmp) / "workflow.sqlite3")
    week = ew.extract_week(_week_payload(stars=(3, 2, 1), end_in=4 * 86400))
    with patch.object(settings_paths, "WORKFLOW_DB_PATH", db_path):
        check("标记键名", ew.week_meta_key("EF_WAR_ECHO") == "war_echo_week:EF_WAR_ECHO")
        check("初始无标记", ew.read_week_mark("EF_WAR_ECHO") == "")
        ew.mark_week_done("EF_WAR_ECHO", "游离赛季|游离轮换Ⅲ|1797000000")
        check("写入后可读回",
              ew.read_week_mark("EF_WAR_ECHO") == "游离赛季|游离轮换Ⅲ|1797000000",
              ew.read_week_mark("EF_WAR_ECHO"))
        with patch.object(ew, "load_week_state", return_value=(week, "森空岛实时")):
            due, reason, state = ew.evaluate_gate("EF_WAR_ECHO", now_ts=NOW)
            check("上一周标记不影响本周", due and "森空岛实时" in reason, reason)
            check("evaluate_gate 回传周状态", state is week)
            ew.mark_week_done("EF_WAR_ECHO", ew.week_identity(week))
            due, reason, _ = ew.evaluate_gate("EF_WAR_ECHO", now_ts=NOW)
            check("本周打过→不跑", (not due) and "已打过" in reason, reason)
        with patch.object(ew, "load_week_state", return_value=(None, "实时: 无 token；缓存: 无本地缓存")):
            check("无周数据返回 None", ew.evaluate_gate("EF_WAR_ECHO", now_ts=NOW) is None)
        with patch.object(settings_paths, "WORKFLOW_DB_PATH", r"Z:\definitely\not\here\db.sqlite3"):
            check("读库失败返回空串", ew.read_week_mark("EF_WAR_ECHO") == "")


def test_week_state_loading():
    print("== 当周状态取数（实时/缓存/降级）==")
    tmp = Path(tempfile.mkdtemp(prefix="ga_war_echo_state_"))
    payload = _week_payload(stars=(1, 1, 1), end_in=3 * 86400)
    wrapped = {"result": {"data": {"raw": {"detail": payload}}}}

    def _write(name, fetched_at, body):
        path = tmp / name
        path.write_text(json.dumps({"fetched_at": fetched_at, **body}), encoding="utf-8")
        return path

    fresh = _write("fresh.json", NOW - 600, wrapped)
    stale = _write("stale.json", NOW - 5 * 86400, wrapped)
    old_week = _write("oldweek.json", NOW - 600,
                      {"result": {"data": {"raw": {"detail": _week_payload(end_in=-600)}}}})
    missing = tmp / "none.json"

    def fake_fetcher(token, server="cn"):
        return {"ok": True, "raw": {"detail": payload}}

    def failing_fetcher(token, server="cn"):
        return {"ok": False, "message": "card/detail 返回 code=10000: 令牌过期"}

    with patch.object(ew, "_skland_credentials", return_value=("fake-token", "cn")):
        week, source = ew.load_week_state(now_ts=NOW, cache_path=fresh, fetcher=fake_fetcher)
        check("实时优先", week is not None and source == "森空岛实时", f"{source} / {week}")
        week, source = ew.load_week_state(now_ts=NOW, cache_path=fresh, fetcher=failing_fetcher)
        check("实时失败回落缓存", week is not None and source == "本地缓存", f"{source} / {week}")
        week, source = ew.load_week_state(now_ts=NOW, cache_path=stale, fetcher=failing_fetcher)
        check("缓存过期不用", week is None and "过期" in source, source)
        week, source = ew.load_week_state(now_ts=NOW, cache_path=old_week, fetcher=failing_fetcher)
        check("缓存里的周已结束也不用", week is None and "结束" in source, source)
        week, source = ew.load_week_state(now_ts=NOW, cache_path=missing, fetcher=failing_fetcher)
        check("两个来源都没有→None", week is None and "实时" in source and "缓存" in source, source)
        week, source = ew.load_week_state(
            now_ts=NOW, cache_path=fresh, fetcher=lambda *a, **k: {"ok": True, "raw": {}}
        )
        check("接口无周数据→回落缓存", week is not None and source == "本地缓存", source)
    with patch.object(ew, "_skland_credentials", return_value=("", "cn")):
        week, source = ew.load_week_state(now_ts=NOW, cache_path=missing, fetcher=fake_fetcher)
        check("无 token 不查实时", week is None and "token" in source, source)


def test_skland_credentials_reads_root_config():
    print("== _skland_credentials 读取顶层配置 ==")
    from game_auto.settings import manager as cfg_manager

    # 模拟真实 app_config.json：skendfield_sign 在顶层，不在 apps.ArknightsEndfield 里
    fake_root = {
        "skendfield_sign": {"token": "  fake-skland-tok  ", "server": "cn"},
        "apps": {"ArknightsEndfield": {"launcher": "fake.exe"}},
    }
    with patch.object(cfg_manager, "load", return_value=fake_root) as mock_load:
        tok, srv = ew._skland_credentials("ArknightsEndfield")
        check("读取顶层 skendfield_sign.token 并去空白", tok == "fake-skland-tok", repr(tok))
        check("读取顶层 skendfield_sign.server", srv == "cn", repr(srv))
        check("走 manager.load(force=True)", mock_load.call_args.kwargs.get("force") is True,
              str(mock_load.call_args))

    with patch.object(cfg_manager, "load", return_value={"skendfield_sign": {"token": "t"}}):
        tok, srv = ew._skland_credentials()
        check("缺 server 默认 cn", (tok, srv) == ("t", "cn"), repr((tok, srv)))

    with patch.object(cfg_manager, "load", return_value={"apps": {"ArknightsEndfield": {}}}):
        tok, srv = ew._skland_credentials()
        check("顶层无 skendfield_sign 返回空串", (tok, srv) == ("", "cn"), repr((tok, srv)))

    with patch.object(cfg_manager, "load", side_effect=RuntimeError("boom")):
        tok, srv = ew._skland_credentials()
        check("配置读取异常降级空串", (tok, srv) == ("", "cn"), repr((tok, srv)))


def test_week_gate_scheduling():
    print("== 调度层按周门控 ==")
    from game_auto.storage.workflow_db import WorkflowDB  # noqa

    tmp = tempfile.mkdtemp(prefix="ga_war_echo_week_sched_")
    db_path = str(Path(tmp) / "workflow.sqlite3")
    week = ew.extract_week(_week_payload(stars=(3, 1, 0), end_in=2 * 86400))
    identity = ew.week_identity(week)
    saved_checked = set(tbr._INTERVAL_CHECKED)
    try:
        tbr._INTERVAL_CHECKED.clear()
        with patch.object(settings_paths, "WORKFLOW_DB_PATH", db_path), \
                _patch_maintenance(None), \
                patch.object(tbr, "_verify_interval_flow_result", return_value=None), \
                patch.object(tbr, "_ensure_ok_ef_war_echo_task", return_value=Path(".")):
            # 1) 当周未满星 → 跑一次；成功同时写周标记与间隔标记
            ctrl = FakeController(results=[(True, "任务完成", 600)])
            with patch.object(ew, "evaluate_gate", return_value=(True, "本周未满星（4/9）", week)):
                one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("当周未满星→执行", one is not None and one[1] is True, str(one))
            check("按周门控执行方案",
                  ctrl.calls == [("ArknightsEndfield", "WarEchoDirect")], str(ctrl.calls))
            check("成功后写周标记", ew.read_week_mark("EF_WAR_ECHO") == identity,
                  ew.read_week_mark("EF_WAR_ECHO"))
            check("成功后写间隔标记", not btr.is_interval_flow_due("EF_WAR_ECHO", 7))

            # 2) 当周已满星 → 不跑（不启动游戏）
            ctrl = FakeController()
            with patch.object(ew, "evaluate_gate", return_value=(False, "本周已满星（9/9）", week)):
                one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("满星→不跑", one is None and ctrl.calls == [], str(ctrl.calls))

            # 3) 周门控说不跑时，间隔到期也不跑（间隔只是兜底，不做旁路）
            WorkflowDB(db_path).set_task_meta(
                btr.interval_flow_meta_key("EF_WAR_ECHO"), "2026-01-01")
            ctrl = FakeController()
            with patch.object(ew, "evaluate_gate", return_value=(False, "本周已打过", week)):
                one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("周门控优先于间隔", one is None and ctrl.calls == [], str(ctrl.calls))

            # 4) 周门控拿不到数据 → 回落 7 天：3 天前成功过不跑，8 天前跑
            WorkflowDB(db_path).set_task_meta(
                btr.interval_flow_meta_key("EF_WAR_ECHO"),
                (date.today() - timedelta(days=3)).isoformat())
            ctrl = FakeController()
            with patch.object(ew, "evaluate_gate", return_value=None):
                one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("回落口径 3 天内不跑", one is None and ctrl.calls == [], str(ctrl.calls))
            WorkflowDB(db_path).set_task_meta(
                btr.interval_flow_meta_key("EF_WAR_ECHO"),
                (date.today() - timedelta(days=8)).isoformat())
            ctrl = FakeController(results=[(True, "任务完成", 600)])
            with patch.object(ew, "evaluate_gate", return_value=None):
                one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("回落口径 8 天到期执行", one is not None and one[1] is True, str(one))

            # 5) 周门控异常 → 不穿透，回落间隔口径
            WorkflowDB(db_path).set_task_meta(
                btr.interval_flow_meta_key("EF_WAR_ECHO"), "2026-01-01")
            ctrl = FakeController(results=[(True, "任务完成", 600)])
            with patch.object(ew, "evaluate_gate", side_effect=RuntimeError("boom")):
                one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("门控异常不穿透", one is not None and one[1] is True, str(one))
    finally:
        tbr._INTERVAL_CHECKED.clear()
        tbr._INTERVAL_CHECKED.update(saved_checked)


# ---------------------------------------------------------------------------
# 3. 调度层全链打桩
# ---------------------------------------------------------------------------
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


def test_interval_scheduling():
    print("== 调度层 _run_pending_interval_flow ==")
    saved_checked = set(tbr._INTERVAL_CHECKED)
    tmp = tempfile.mkdtemp(prefix="ga_war_echo_sched_")
    db_path = str(Path(tmp) / "workflow.sqlite3")
    try:
        tbr._INTERVAL_CHECKED.clear()
        with patch.object(settings_paths, "WORKFLOW_DB_PATH", db_path), \
                _patch_maintenance(None), \
            patch.object(tbr, "_verify_interval_flow_result", return_value=None), \
            patch.object(tbr, "_ensure_ok_ef_war_echo_task", return_value=Path(".")), \
            patch.object(tbr.endfield_material_dispatch, "evaluate_gate", return_value=(False, "测试桩：物资调度本期不跑", None)), \
                patch.object(ew, "evaluate_gate", return_value=None):
            # 1) 无映射 app → None
            ctrl = FakeController()
            check("无映射返回 None",
                  tbr._run_pending_interval_flow(ctrl, "GenshinImpact") is None)
            check("无映射不调 execute_task", ctrl.calls == [])

            # 2) 停止请求 → None
            ctrl = FakeController()
            ctrl.stop_current_task = True
            check("停止请求返回 None",
                  tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield") is None)
            check("停止时不调 execute_task", ctrl.calls == [])

            # 3) 未到期 → None（先写今天标记）
            btr.mark_interval_flow_done("EF_WAR_ECHO", date.today())
            ctrl = FakeController()
            check("未到期返回 None",
                  tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield") is None)
            check("未到期不调 execute_task", ctrl.calls == [])

            # 4) 维护中 → None（清标记制造到期）
            from game_auto.storage.workflow_db import WorkflowDB  # noqa
            db = WorkflowDB(db_path)
            db.delete_task_meta(btr.interval_flow_meta_key("EF_WAR_ECHO")) \
                if hasattr(db, "delete_task_meta") else db.set_task_meta(
                    btr.interval_flow_meta_key("EF_WAR_ECHO"), "2026-01-01")
            ctrl = FakeController()
            with _patch_maintenance({"title": "维护中"}):
                check("维护中返回 None",
                      tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield") is None)
            check("维护中不调 execute_task", ctrl.calls == [])

            # 5) 到期 → execute_task("ArknightsEndfield", "WarEchoDirect")；成功写标记
            ctrl = FakeController(results=[(True, "任务完成", 600)])
            one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("到期执行返回报告行", one is not None and one[1] is True, str(one))
            check("报告行含 ✅", one is not None and "✅" in one[0], str(one))
            check("execute_task 方案透传",
                  ctrl.calls == [("ArknightsEndfield", "WarEchoDirect")], str(ctrl.calls))
            check("成功后写标记（今天）",
                  not btr.is_interval_flow_due("EF_WAR_ECHO", 7))

            # 6) 失败 → 不写标记
            db.set_task_meta(btr.interval_flow_meta_key("EF_WAR_ECHO"), "2026-01-01")
            ctrl = FakeController(results=[(False, "启动失败", 0)])
            one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("失败返回 (行, False)", one is not None and one[1] is False, str(one))
            check("报告行含 ❌ 与重试提示", one is not None and "❌" in one[0] and "重试" in one[0])
            check("失败不写标记（仍到期）", btr.is_interval_flow_due("EF_WAR_ECHO", 7))

            # 7) 异常 → 报告行 False 且不抛
            def boom(app_key, script_choice):
                raise RuntimeError("boom")

            ctrl = FakeController()
            ctrl.execute_task = boom
            one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
            check("异常不穿透且判失败", one is not None and one[1] is False and "执行异常" in one[0])

            # 8) _append_interval_report：进 report/warnings + 记 checked
            report, warnings = [], []
            db.set_task_meta(btr.interval_flow_meta_key("EF_WAR_ECHO"), "2026-01-01")
            ctrl = FakeController(results=[(True, "任务完成", 600)])
            tbr._append_interval_report(ctrl, "ArknightsEndfield", report, warnings)
            check("append 写入报告行", len(report) == 1, str(report))
            check("append 成功不进 warnings", warnings == [])
            check("append 记入 checked", "ArknightsEndfield" in tbr._INTERVAL_CHECKED)

            # 9) 收尾补漏：checked 过就不再触发
            report2, warnings2 = [], []
            db.set_task_meta(btr.interval_flow_meta_key("EF_WAR_ECHO"), "2026-01-01")
            tbr._sweep_pending_interval_flows(ctrl, report2, warnings2)
            check("收尾补漏跳过已检查项", report2 == [] and ctrl.calls == [("ArknightsEndfield", "WarEchoDirect")],
                  str(ctrl.calls))

            # 10) 收尾补漏：未检查且到期 → 触发
            tbr._INTERVAL_CHECKED.discard("ArknightsEndfield")
            ctrl = FakeController(results=[(True, "任务完成", 600)])
            report3, warnings3 = [], []
            tbr._sweep_pending_interval_flows(ctrl, report3, warnings3)
            check("收尾补漏触发到期项", len(report3) == 1 and len(ctrl.calls) == 1, str(report3))
    finally:
        tbr._INTERVAL_CHECKED.clear()
        tbr._INTERVAL_CHECKED.update(saved_checked)


# ---------------------------------------------------------------------------
# 3b. 结果标记复核（2026-12-15：ok-ef 失败仍以 0 退出，不能只看进程正常退出）
# ---------------------------------------------------------------------------
def test_result_marker_verification():
    print("== 战争回响结果标记复核 ==")
    tmp = Path(tempfile.mkdtemp(prefix="ga_war_echo_log_"))
    now = time.time()
    old = datetime.fromtimestamp(now - 3600).strftime("%Y-%m-%d %H:%M:%S")
    fresh = datetime.fromtimestamp(now + 1).strftime("%Y-%m-%d %H:%M:%S")
    log = tmp / "ok-script.log"
    log.write_text(f"{old} INFO TaskExecutor WarEchoBothTask:WarEchoResult:SUCCESS\n", encoding="utf-8")
    check("旧运行 SUCCESS 不算本次", tbr._read_war_echo_result_since(str(tmp), now) is None)
    log.write_text(
        f"{old} INFO TaskExecutor WarEchoBothTask:WarEchoResult:SUCCESS\n"
        f"{fresh} INFO TaskExecutor WarEchoBothTask:WarEchoResult:FAIL\n",
        encoding="utf-8",
    )
    check("本次 FAIL 压过旧 SUCCESS", tbr._read_war_echo_result_since(str(tmp), now) == "FAIL")
    log.write_text(
        f"{fresh} INFO TaskExecutor WarEchoBothTask:WarEchoResult:FAIL\n"
        f"{fresh} INFO TaskExecutor WarEchoBothTask:WarEchoResult:SUCCESS\n",
        encoding="utf-8",
    )
    check("取最后一条标记（SUCCESS）", tbr._read_war_echo_result_since(str(tmp), now) == "SUCCESS")
    check("目录不存在返回 None", tbr._read_war_echo_result_since(str(tmp / "nope"), now) is None)

    with patch.object(tbr, "_ok_ef_log_dir_for", return_value=str(tmp)):
        check("SUCCESS 复核通过", tbr._verify_interval_flow_result("ArknightsEndfield", "EF_WAR_ECHO", now, LOG) is None)
        log.write_text(f"{fresh} INFO TaskExecutor WarEchoBothTask:WarEchoResult:FAIL\n", encoding="utf-8")
        reason = tbr._verify_interval_flow_result("ArknightsEndfield", "EF_WAR_ECHO", now, LOG)
        check("FAIL 复核失败", bool(reason) and "失败" in reason, str(reason))
    tmp_empty = Path(tempfile.mkdtemp(prefix="ga_war_echo_log_empty_"))
    with patch.object(tbr, "_ok_ef_log_dir_for", return_value=str(tmp_empty)):
        reason = tbr._verify_interval_flow_result("ArknightsEndfield", "EF_WAR_ECHO", now, LOG)
        check("无标记复核失败", bool(reason) and "未读到" in reason, str(reason))
    check("其他周期流程不复核", tbr._verify_interval_flow_result("ArknightsEndfield", "HSR_MONTHLY", now, LOG) is None)


def test_result_verification_gate():
    print("== 复核不过不写周期标记 ==")
    tmp = tempfile.mkdtemp(prefix="ga_war_echo_gate_")
    db_path = str(Path(tmp) / "workflow.sqlite3")
    with patch.object(settings_paths, "WORKFLOW_DB_PATH", db_path), \
            _patch_maintenance(None), \
            patch.object(tbr, "_verify_interval_flow_result", return_value="未读到战争回响结果标记（无法确认星级）"), \
            patch.object(tbr, "_ensure_ok_ef_war_echo_task", return_value=Path(".")), \
            patch.object(ew, "evaluate_gate", return_value=None):
        ctrl = FakeController(results=[(True, "任务完成", 600)])
        one = tbr._run_pending_interval_flow(ctrl, "ArknightsEndfield")
        check("复核不过判失败", one is not None and one[1] is False, str(one))
        check("复核不过报告行含重试", one is not None and "❌" in one[0] and "重试" in one[0], str(one))
        check("复核不过不写标记（仍到期）", btr.is_interval_flow_due("EF_WAR_ECHO", 7))


def test_repo_task_sync():
    print("== 仓库内 ok-ef 自定义任务同步 ==")
    src = PROJECT_ROOT / "tools" / "ok_ef_tasks" / "war_echo_both_task.py"
    check("仓库内置任务存在", src.is_file(), str(src))
    if not src.is_file():
        return
    tmp = Path(tempfile.mkdtemp(prefix="ga_war_echo_task_"))
    target = tbr._ensure_ok_ef_war_echo_task("ArknightsEndfield", None, source=src, install_root=tmp)
    expected = tmp / "data" / "apps" / "ok-ef" / "working" / "ok_tasks" / "war_echo_both_task.py"
    check("同步到 ok_tasks", target == expected and expected.is_file(), str(target))
    check("同步内容一致", expected.is_file() and expected.read_bytes() == src.read_bytes())
    expected.write_text("# stale\n", encoding="utf-8")
    target2 = tbr._ensure_ok_ef_war_echo_task("ArknightsEndfield", None, source=src, install_root=tmp)
    check("旧内容会被覆盖更新", target2 == expected and expected.read_bytes() == src.read_bytes())
    missing = tbr._ensure_ok_ef_war_echo_task(
        "ArknightsEndfield", None, source=tmp / "missing.py", install_root=tmp
    )
    check("源文件缺失返回 None 不抛", missing is None)


# ---------------------------------------------------------------------------
# 4. 接线锁 + 映射锁
# ---------------------------------------------------------------------------
def test_wiring_locks():
    print("== 接线锁 ==")
    check("映射内容", tbr._INTERVAL_FLOW_BY_APP == {
        "ArknightsEndfield": ("EF_WAR_ECHO", "终末地战争回响三档", 7, "WarEchoDirect"),
    }, str(tbr._INTERVAL_FLOW_BY_APP))
    check("战争回响与物资调度走按周门控",
          frozenset({"EF_WAR_ECHO", "EF_MATERIAL_DISPATCH"}) == tbr._WEEK_GATED_INTERVAL_FLOWS,
          str(tbr._WEEK_GATED_INTERVAL_FLOWS))
    import inspect  # noqa
    src = inspect.getsource(tbr.run_task_batch)
    check("跳过出口接线", "_append_interval_report(controller, app_key, report, warnings)" in src)
    check("正常出口接线", src.count("_append_interval_report(controller, app_key, report, warnings)") >= 2)
    check("收尾补漏接线", "_sweep_pending_interval_flows(controller, report, warnings)" in src)
    # 调度层明确使用门控与方案
    sched_src = inspect.getsource(tbr._run_pending_interval_flow)
    check("调度层调用 execute_task", "controller.execute_task(app_key, script_choice)" in sched_src)
    check("调度层走统一到期判定",
          "_interval_flow_due_now(controller, app_key, flow_key, interval_days)" in sched_src)
    check("调度层成功写间隔标记", "mark_interval_flow_done(flow_key)" in sched_src)
    check("调度层成功写周标记", "endfield_war_echo.mark_week_done(" in sched_src)
    gate_src = inspect.getsource(tbr._interval_flow_due_now)
    check("到期判定先问周门控", "endfield_war_echo.evaluate_gate(flow_key, app_key)" in gate_src)
    check("周门控拿不到数据回落 N 天", "is_interval_flow_due(flow_key, interval_days)" in gate_src)


# ---------------------------------------------------------------------------
# 5. 本机 app_config 镜像（launcher_options 等价性）
# ---------------------------------------------------------------------------
def test_app_config_launcher_options():
    print("== app_config 启动方案镜像 ==")
    from game_auto.games.endfield import PROFILE  # noqa
    from game_auto.settings import get_app_config, get_script_display_name  # noqa
    from game_auto.runtime.automation_controller import AutomationController  # noqa

    default_params = PROFILE.default_app.get("launcher_params")
    check("default_app 日常参数", default_params == ["-t", "1", "-e"], str(default_params))

    cfg = get_app_config("ArknightsEndfield")
    opts = cfg.get("launcher_options")
    if not opts:
        check("本机 app_config 已配 launcher_options", False, "缺 launcher_options（本机配置未写入？）")
        return
    names = [o.get("name") for o in opts]
    check("GUI 下拉只留日常一项", names == ["DailyDefault"], str(names))
    daily = opts[0]
    check("日常方案参数等价 default_app",
          daily.get("launcher_params") == default_params
          and daily.get("type") == PROFILE.default_app.get("type")
          and daily.get("script_process_name") == PROFILE.default_app.get("script_process_name"),
          str(daily))

    # 2026-12-13：WarEchoDirect 移出 launcher_options（下拉选它会顶替当天日常），
    # 改放调度层专用 periodic_launch_options，14 天周期流程仍按名字点名。
    periodic = cfg.get("periodic_launch_options") or []
    war = next((o for o in periodic if o.get("name") == "WarEchoDirect"), None)
    check("WarEchoDirect 在 periodic_launch_options", war is not None, str(periodic))
    if war:
        check("WarEchoDirect 参数指向任务类名",
              war.get("launcher_params") == ["-t", "WarEchoBothTask", "-e"],
              str(war.get("launcher_params")))
    check("WarEchoDirect 不在下拉数据源里", "WarEchoDirect" not in names, str(names))

    # 运行时解析等价性
    lc0, st0, sc0 = AutomationController._select_launch_config(cfg, None)
    check("空方案默认取首项（日常）", sc0 == "DailyDefault" and lc0["launcher_params"] == default_params)
    check("日常方案不打 _periodic_direct 标", not lc0.get("_periodic_direct"))
    check("默认方案继承监控配置", "ok_script_log_monitor" in lc0 and lc0.get("cleanup_cmd_patterns"))
    lc1, st1, sc1 = AutomationController._select_launch_config(cfg, "WarEchoDirect")
    check("WarEchoDirect 解析参数", sc1 == "WarEchoDirect" and lc1["launcher_params"] == ["-t", "WarEchoBothTask", "-e"])
    check("WarEchoDirect 打 _periodic_direct 标（单任务跳日常报告门控）",
          lc1.get("_periodic_direct") is True, str(lc1.get("_periodic_direct")))
    check("WarEchoDirect 继承监控配置",
          lc1.get("ok_script_log_monitor") == lc0.get("ok_script_log_monitor")
          and lc1.get("cleanup_cmd_patterns") == lc0.get("cleanup_cmd_patterns")
          and lc1.get("timeouts") == lc0.get("timeouts"))
    lc2, st2, sc2 = AutomationController._select_launch_config(cfg, "NoSuchChoice")
    check("无效方案名收口", lc2 is None and sc2 == "NoSuchChoice")
    check("周期方案展示名", get_script_display_name("ArknightsEndfield", "WarEchoDirect") == "战争回响三档",
          get_script_display_name("ArknightsEndfield", "WarEchoDirect"))
    check("日常展示名不变", get_script_display_name("ArknightsEndfield", "DailyDefault") == "日常（ok-ef 一条龙）",
          get_script_display_name("ArknightsEndfield", "DailyDefault"))


# ---------------------------------------------------------------------------
# 6. 跨仓库契约：ok_tasks 任务类名（缺席跳过，不判红）
# ---------------------------------------------------------------------------
def test_ok_tasks_contract():
    print("== 跨仓库契约 ==")
    task_file = PROJECT_ROOT / "tools" / "ok_ef_tasks" / "war_echo_both_task.py"
    if not task_file.is_file():
        check("规范任务文件存在", False, str(task_file))
        return
    text = task_file.read_text(encoding="utf-8")
    check("WarEchoBothTask 类存在", "class WarEchoBothTask" in text)
    check("任务继承上游 WarEchoTask", "WarEchoTask" in text)
    check("任务名与文档一致", '"战争回响三档"' in text)
    check("任务含残酷档", "cruel" in text)
    check("任务落结果标记", 'RESULT_PREFIX = "WarEchoBothTask:WarEchoResult:"' in text
          and '"SUCCESS"' in text and '"FAIL"' in text)


def main():
    logging.basicConfig(level=logging.WARNING)
    test_interval_pure_functions()
    test_interval_meta_store()
    test_week_pure_functions()
    test_week_gate_matrix()
    test_week_mark_store()
    test_week_state_loading()
    test_skland_credentials_reads_root_config()
    test_week_gate_scheduling()
    test_interval_scheduling()
    test_result_marker_verification()
    test_result_verification_gate()
    test_repo_task_sync()
    test_wiring_locks()
    test_app_config_launcher_options()
    test_ok_tasks_contract()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
