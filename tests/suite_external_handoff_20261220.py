"""外部脚本交接进度监控回归（2026-12-20）。

背景：用户定案「如果是交由外部软件执行，应当监控进度，不能说给别人了就不管了
一问三不知」。`periodic_status` 只读本项目 `task_meta`，崩铁余烬兑换（三月七）
和绝区零恶名狩猎（OneDragon）永远停在「最后确认 W46 / 从无记录」。新增
`runtime/external_handoff.py`，直接读外部工具自己的进度文件：
  - 三月七 `userdata/config.yaml` 四个「上次成功」时间戳；
  - OneDragon `app_run_record/notorious_hunt.yml` 的 left_times/dt/run_status。

断言：
  1. 三月七：本月 4/4 → done；上月 → partial/waiting；开关关闭 → disabled；
     字段缺失/配置缺失 → unknown；旧版根目录 config.yaml 也能读
  2. OneDragon：本周 left_times 0 → 3/3 done；left_times 2 → 1/3 partial；
     上周记录 → 本周暂无记录；run_status=3 → 运行中；loop=false 要提醒
  3. 周口径沿用 `weekly_flow_week_key`（周一 04:00 刷新，03:59 仍算上周）
  4. 读不到绝不猜：文件/字段/日期解析失败一律 unknown
  5. 接线：flow_key_map 覆盖两条交接流程，_report_periodic_status 用外部行
     替换通用 handoff 行，且正常完成也每天进报告

跑法：.venv\\Scripts\\python.exe tests\\suite_external_handoff_20261220.py
"""

import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

import yaml  # noqa: E402

from game_auto.runtime import external_handoff as eh  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


NOW = datetime(2026, 12, 20, 21, 0)
CUR_TS = datetime(2026, 12, 1, 8, 42).timestamp()
PREV_TS = datetime(2026, 11, 1, 8, 42).timestamp()


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _m7_config(**overrides):
    data = {
        "asset_ember_special_pass_enable": True,
        "asset_ember_special_pass_timestamp": CUR_TS,
        "asset_ember_regular_pass_enable": True,
        "asset_ember_regular_pass_timestamp": CUR_TS,
        "asset_ember_tracks_of_destiny_enable": True,
        "asset_ember_tracks_of_destiny_timestamp": CUR_TS,
        "asset_self_molding_resin_enable": True,
        "asset_self_molding_resin_timestamp": CUR_TS,
    }
    data.update(overrides)
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def _read_m7(root, now=NOW):
    return eh.read_march7th_monthly(now=now, root=Path(root))


def _onedragon_record(left_times, dt, run_status=1, run_time="12-14 09:10"):
    return yaml.safe_dump(
        {
            "left_times": left_times,
            "run_status": run_status,
            "dt": str(dt),
            "run_time": run_time,
            "run_time_float": 0,
        },
        allow_unicode=True,
        sort_keys=False,
    )


def _onedragon_root(tmp, record=None, loop=True):
    root = Path(tmp) / "zd"
    _write(root / "config" / "01" / "app_run_record" / "notorious_hunt.yml", record or _onedragon_record(0, "20261214"))
    _write(root / "config" / "01" / "one_dragon" / "notorious_hunt.yml", f"loop: {str(loop).lower()}\n")
    return root


def test_march7th():
    print("[三月七 / 崩铁每月商店]", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "m7"
        _write(root / "userdata" / "config.yaml", _m7_config())
        p = _read_m7(root)
        check("本月 4/4 → done", p.status == eh.STATUS_DONE, p.status)
        check("文案报 4/4 与最后时间", "4/4" in p.detail and "12-01 08:42" in p.detail, p.detail)
        check("done 不告警", eh.needs_attention(p) is False, p.detail)

        # 命运的足迹停在上月
        _write(
            root / "userdata" / "config.yaml",
            _m7_config(asset_ember_tracks_of_destiny_timestamp=PREV_TS),
        )
        p = _read_m7(root)
        check("一项上月 → partial", p.status == eh.STATUS_PARTIAL, p.status)
        check("partial 点名命运的足迹", "命运的足迹" in p.detail and "2026-11-01" in p.detail, p.detail)
        check("partial 要告警", eh.needs_attention(p) is True, p.detail)

        # 命运的足迹开关关闭：其余 3 项完成即算完成，不误报
        _write(
            root / "userdata" / "config.yaml",
            _m7_config(asset_ember_tracks_of_destiny_enable=False),
        )
        p = _read_m7(root)
        check("开关关闭不计入未完成 → done", p.status == eh.STATUS_DONE, p.status)
        check("文案点明开关关闭", "开关关闭" in p.detail, p.detail)
        check("开关关闭不告警", eh.needs_attention(p) is False, p.detail)

        # 全关
        _write(
            root / "userdata" / "config.yaml",
            _m7_config(
                asset_ember_special_pass_enable=False,
                asset_ember_regular_pass_enable=False,
                asset_ember_tracks_of_destiny_enable=False,
                asset_self_molding_resin_enable=False,
            ),
        )
        p = _read_m7(root)
        check("全关 → disabled", p.status == eh.STATUS_DISABLED, p.status)

        # 旧版根目录 config.yaml
        old_root = Path(tmp) / "m7_old"
        _write(old_root / "config.yaml", _m7_config())
        p = eh.read_march7th_monthly(now=NOW, root=old_root)
        check("旧版根目录 config.yaml 可读", p.status == eh.STATUS_DONE, p.status)

        # 无成功记录（timestamp=0）：其余 3 项完成 → partial，点名该件无记录
        _write(
            root / "userdata" / "config.yaml",
            _m7_config(asset_ember_special_pass_timestamp=0),
        )
        p = _read_m7(root)
        check("0 时间戳 → partial 且点名无记录", p.status == eh.STATUS_PARTIAL and "星轨专票无记录" in p.detail, p.detail)
        check("本月 20 号未确认要告警", eh.needs_attention(p) is True, p.detail)

        # 月初 2 号四项都停在上月：waiting 但先不告警
        _write(
            root / "userdata" / "config.yaml",
            _m7_config(
                asset_ember_special_pass_timestamp=PREV_TS,
                asset_ember_regular_pass_timestamp=PREV_TS,
                asset_ember_tracks_of_destiny_timestamp=PREV_TS,
                asset_self_molding_resin_timestamp=PREV_TS,
            ),
        )
        early = datetime(2026, 12, 2, 10, 0)
        p = _read_m7(root, now=early)
        check("月初等待不刷告警", p.status == eh.STATUS_WAITING and eh.needs_attention(p) is False, p.detail)
        p = _read_m7(root)
        check("月底仍未确认要告警", p.status == eh.STATUS_WAITING and eh.needs_attention(p) is True, p.detail)

        # 配置缺失
        p = _read_m7(Path(tmp) / "missing")
        check("无配置 → unknown", p.status == eh.STATUS_UNKNOWN, p.status)
        check("unknown 要告警", eh.needs_attention(p) is True, p.detail)


def test_onedragon():
    print("[OneDragon / 绝区零恶名狩猎]", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = _onedragon_root(tmp, _onedragon_record(0, "20261214"))
        p = eh.read_onedragon_notorious(now=NOW, root=root)
        check("本周 left=0 → 3/3 done", p.status == eh.STATUS_DONE and "3/3" in p.detail, p.detail)
        check("done 不告警", eh.needs_attention(p) is False, p.detail)

        root = _onedragon_root(tmp + "_p", _onedragon_record(2, "20261214"))
        p = eh.read_onedragon_notorious(now=NOW, root=root)
        check("本周 left=2 → 1/3 partial", p.status == eh.STATUS_PARTIAL and "1/3" in p.detail, p.detail)
        check("partial 要告警", eh.needs_attention(p) is True, p.detail)

        # 上周记录（12-07 是 W50）
        root = _onedragon_root(tmp + "_last", _onedragon_record(0, "20261207", run_time="12-07 09:10"))
        p = eh.read_onedragon_notorious(now=NOW, root=root)
        check("上周记录 → 本周暂无记录", p.status == eh.STATUS_WAITING and "本周暂无记录" in p.detail, p.detail)
        check("文案带上次周键", "W50" in p.detail, p.detail)
        check("周日仍未记录要告警", eh.needs_attention(p) is True, p.detail)

        # 运行中
        root = _onedragon_root(tmp + "_run", _onedragon_record(2, "20261214", run_status=3))
        p = eh.read_onedragon_notorious(now=NOW, root=root)
        check("run_status=3 → 运行中", "运行中" in p.detail and p.status == eh.STATUS_PARTIAL, p.detail)

        # loop=false
        root = _onedragon_root(tmp + "_loop", _onedragon_record(0, "20261214"), loop=False)
        p = eh.read_onedragon_notorious(now=NOW, root=root)
        check("loop=false 要提醒", "loop=false" in p.detail and eh.needs_attention(p) is True, p.detail)

        # 周一 03:59 仍算上一周（W51），04:00 后进入 W52
        before = datetime(2026, 12, 21, 3, 59)
        after = datetime(2026, 12, 21, 4, 0)
        root = _onedragon_root(tmp + "_mon", _onedragon_record(0, "20261214"))
        p = eh.read_onedragon_notorious(now=before, root=root)
        check("周一 03:59 仍看 W51 记录", p.status == eh.STATUS_DONE, p.detail)
        p = eh.read_onedragon_notorious(now=after, root=root)
        check("周一 04:00 起进入 W52 → 本周暂无记录", p.status == eh.STATUS_WAITING and "本周暂无记录" in p.detail, p.detail)
        check("周一早间等待不告警", eh.needs_attention(p) is False, p.detail)

        # 字段坏
        root = _onedragon_root(tmp + "_bad", "dt: 'not-a-date'\nleft_times: x\n")
        p = eh.read_onedragon_notorious(now=NOW, root=root)
        check("坏字段 → unknown", p.status == eh.STATUS_UNKNOWN, p.status)
        check("坏字段不猜完成", "无法解析" in p.detail, p.detail)

        # 记录缺失
        p = eh.read_onedragon_notorious(now=NOW, root=Path(tmp + "_missing"))
        check("无记录 → unknown", p.status == eh.STATUS_UNKNOWN, p.status)


def test_format_and_attention():
    print("[文案与告警口径]", flush=True)
    p = eh.ExternalProgress("k", "测试外部项", eh.STATUS_DONE, "本期已完成")
    check("format_line 带 ✅", "✅" in eh.format_line(p) and "测试外部项" in eh.format_line(p), eh.format_line(p))
    check("done 不告警", eh.needs_attention(p) is False, p.detail)
    p = eh.ExternalProgress("k", "测试外部项", eh.STATUS_PARTIAL, "1/3")
    check("partial 告警", eh.needs_attention(p) is True, p.detail)
    p = eh.ExternalProgress("k", "测试外部项", eh.STATUS_UNKNOWN, "读不到")
    check("unknown 带 ❓ 且告警", "❓" in eh.format_line(p) and eh.needs_attention(p) is True, eh.format_line(p))
    p = eh.ExternalProgress("k", "测试外部项", eh.STATUS_DISABLED, "开关关闭")
    check("disabled 带 ⏭ 不告警", "⏭" in eh.format_line(p) and eh.needs_attention(p) is False, eh.format_line(p))


def test_wiring():
    print("[接线]", flush=True)
    mapping = eh.flow_key_map()
    check("映射覆盖崩铁月商店", mapping.get("HSR_MONTHLY") == "hsr_march7th", mapping)
    check("映射覆盖恶名狩猎", mapping.get("ZZZ_NOTORIOUS_HUNT") == "zzz_onedragon", mapping)

    try:
        from game_auto.runtime import task_batch_runner as tbr
    except Exception as exc:  # noqa: BLE001 - 缺 GUI 依赖的沙箱直接跳过
        print(f"  SKIP 无法导入 task_batch_runner: {exc}", flush=True)
        return

    src = Path(tbr.__file__).read_text(encoding="utf-8")
    check("巡检调用 external_handoff.collect", "external_handoff.collect()" in src, "")
    check("巡检用外部行替换 handoff", "STATUS_HANDOFF" in src and "external_flows" in src, "")
    check("外部行每天进报告", 'report.append(f"周期巡检' in src, "")

    # 端到端：打桩 DB/外部进度，确认 done 也进 report、partial/unknown 进 warnings
    import game_auto.storage.workflow_db as wdb

    class _FakeDB:
        def __init__(self, *args, **kwargs):
            pass

        def get_task_meta(self, key):
            return None

    class _FakeLogger:
        def __init__(self):
            self.records = []

        def info(self, fmt, *args):
            self.records.append(("info", fmt % args if args else fmt))

        def warning(self, fmt, *args):
            self.records.append(("warning", fmt % args if args else fmt))

    class _FakeController:
        def __init__(self):
            self.logger = _FakeLogger()

    orig_db = wdb.WorkflowDB
    orig_specs = tbr._periodic_specs
    orig_collect = eh.collect
    try:
        wdb.WorkflowDB = _FakeDB
        tbr._periodic_specs = lambda: []
        eh.collect = lambda now=None: [
            eh.ExternalProgress("k", "测试外部项", eh.STATUS_DONE, "本期已完成")
        ]
        controller = _FakeController()
        report, warnings = [], []
        tbr._report_periodic_status(controller, report, warnings)
        check("done 进报告", any("测试外部项" in line for line in report), report)
        check("done 不进 warnings", warnings == [], warnings)
        check(
            "done 打 info 日志",
            any(level == "info" and "测试外部项" in text for level, text in controller.logger.records),
            controller.logger.records,
        )

        eh.collect = lambda now=None: [
            eh.ExternalProgress("k", "测试外部项", eh.STATUS_UNKNOWN, "读不到", attention=True)
        ]
        controller = _FakeController()
        report, warnings = [], []
        tbr._report_periodic_status(controller, report, warnings)
        check("unknown 进 warnings", any("测试外部项" in line for line in warnings), warnings)
        check("unknown 进报告", any("测试外部项" in line for line in report), report)
        check("unknown 打 warning 日志", any(level == "warning" for level, _ in controller.logger.records), controller.logger.records)
    finally:
        wdb.WorkflowDB = orig_db
        tbr._periodic_specs = orig_specs
        eh.collect = orig_collect


def main():
    test_march7th()
    test_onedragon()
    test_format_and_attention()
    test_wiring()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
