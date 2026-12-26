"""外部交接监控扩展回归：崩铁货币战争 / 历战余响、绝区零丽都周纪（2026-12-21）。

背景：用户要求「崩铁周常（货币战争）、每周副本三次、绝区零每周 8000 分周常
像恶名狩猎那样监控」。三项都由外部工具负责：
  - 崩铁货币战争周常 → 三月七 `currencywars_enable` + `currencywars_timestamp`
  - 崩铁历战余响周常（每周 3 次） → 三月七 `echo_of_war_enable` + `echo_of_war_timestamp`
  - 绝区零丽都周纪（每周积分上限 8000） → OneDragon `app_run_record/ridu_weekly.yml`
新增三个 reader 共用 external_handoff 的状态码与告警口径，按周判定（沿用
`weekly_flow_week_key` 的周一 04:00 刷新），只报证据不猜。

断言：
  1. 三月七周常：本周时间戳 → done；上周 → waiting；开关关闭 → disabled；
     无记录 → waiting；字段缺失 → unknown
  2. 丽都周纪：本周 dt + run_status=1 → done；本周失败/运行中 → partial；
     上周记录 → waiting；字段坏 → unknown；未来日期 → unknown
  3. 周五起仍未确认才告警，周一到周四不刷噪音
  4. collect() 注册了三个新 reader
  5. 周边界：周一 03:59 归上一周、04:00 归本周

跑法：.venv\\Scripts\\python.exe tests\\suite_external_handoff_weekly_20261221.py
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


# 2026-12-21 是周一；04:00 起属 W52。NOW 取周一上午。
NOW = datetime(2026, 12, 21, 9, 30)
CUR_TS = datetime(2026, 12, 21, 9, 16).timestamp()   # 本周一早上完成
PREV_TS = datetime(2026, 12, 19, 10, 15).timestamp()  # 上周六完成（W51）
FRI = datetime(2026, 12, 25, 9, 30)                   # 本周五，仍未确认应告警


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _m7_config(**overrides):
    data = {
        "currencywars_enable": True,
        "currencywars_timestamp": CUR_TS,
        "echo_of_war_enable": True,
        "echo_of_war_timestamp": CUR_TS,
    }
    data.update(overrides)
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def _m7_root(tmp, cfg_text=None):
    root = Path(tmp) / "m7"
    _write(root / "userdata" / "config.yaml", cfg_text or _m7_config())
    return root


def _ridu_record(dt="20261221", run_status=1, run_time="12-21 09:20"):
    return yaml.safe_dump(
        {"run_status": run_status, "dt": str(dt), "run_time": run_time},
        allow_unicode=True,
        sort_keys=False,
    )


def _od_root(tmp, record=None):
    root = Path(tmp) / "zd"
    _write(
        root / "config" / "01" / "app_run_record" / "ridu_weekly.yml",
        record if record is not None else _ridu_record(),
    )
    return root


def test_m7_weekly():
    print("[三月七 / 崩铁周常]", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = _m7_root(tmp)

        # 货币战争：本周完成
        p = eh.read_march7th_currencywars(now=NOW, root=root)
        check("货币战争本周完成 → done", p.status == eh.STATUS_DONE, p.status)
        check("货币战争文案带时间戳", "12-21" in p.detail, p.detail)
        check("货币战争 done 不告警", eh.needs_attention(p) is False, p.detail)

        # 历战余响：本周完成
        p = eh.read_march7th_echo_of_war(now=NOW, root=root)
        check("历战余响本周完成 → done", p.status == eh.STATUS_DONE, p.status)

        # 上周时间戳 → waiting
        _write(root / "userdata" / "config.yaml",
               _m7_config(currencywars_timestamp=PREV_TS))
        p = eh.read_march7th_currencywars(now=NOW, root=root)
        check("货币战争上周完成 → waiting", p.status == eh.STATUS_WAITING, p.status)
        check("文案带上周周键 W51", "W51" in p.detail, p.detail)
        check("周一早间不告警", eh.needs_attention(p) is False, p.detail)
        p = eh.read_march7th_currencywars(now=FRI, root=root)
        check("周五仍未确认 → 告警", eh.needs_attention(p) is True, p.detail)

        # 开关关闭 → disabled
        _write(root / "userdata" / "config.yaml",
               _m7_config(currencywars_enable=False))
        p = eh.read_march7th_currencywars(now=NOW, root=root)
        check("货币战争开关关 → disabled", p.status == eh.STATUS_DISABLED, p.status)
        check("disabled 不告警", eh.needs_attention(p) is False, p.detail)

        # 无成功记录
        _write(root / "userdata" / "config.yaml",
               _m7_config(currencywars_timestamp=0))
        p = eh.read_march7th_currencywars(now=NOW, root=root)
        check("无成功记录 → waiting", p.status == eh.STATUS_WAITING and "无成功记录" in p.detail, p.detail)

        # 字段缺失 → unknown
        _write(root / "userdata" / "config.yaml", "some_other_key: 1\n")
        p = eh.read_march7th_currencywars(now=NOW, root=root)
        check("字段缺失 → unknown", p.status == eh.STATUS_UNKNOWN, p.status)
        check("unknown 告警", eh.needs_attention(p) is True, p.detail)

        # 配置缺失
        p = eh.read_march7th_currencywars(now=NOW, root=Path(tmp) / "none")
        check("无配置 → unknown", p.status == eh.STATUS_UNKNOWN, p.status)


def test_ridu_weekly():
    print("[OneDragon / 绝区零丽都周纪]", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        # 本周成功领奖
        root = _od_root(tmp, _ridu_record("20261221", 1, "12-21 09:20"))
        p = eh.read_onedragon_ridu_weekly(now=NOW, root=root)
        check("本周领奖成功 → done", p.status == eh.STATUS_DONE, p.status)
        check("done 文案带时间", "09:20" in p.detail, p.detail)
        check("done 不告警", eh.needs_attention(p) is False, p.detail)

        # 本周失败
        root = _od_root(tmp + "_f", _ridu_record("20261221", 2, "12-21 09:20"))
        p = eh.read_onedragon_ridu_weekly(now=NOW, root=root)
        check("本周失败 → partial", p.status == eh.STATUS_PARTIAL and "失败" in p.detail, p.detail)
        check("失败要告警", eh.needs_attention(p) is True, p.detail)

        # 运行中
        root = _od_root(tmp + "_r", _ridu_record("20261221", 3, "12-21 09:20"))
        p = eh.read_onedragon_ridu_weekly(now=NOW, root=root)
        check("本周运行中 → partial", p.status == eh.STATUS_PARTIAL and "运行中" in p.detail, p.detail)

        # 上周记录 → 本周暂无
        root = _od_root(tmp + "_l", _ridu_record("20261220", 1, "12-20 15:17"))
        p = eh.read_onedragon_ridu_weekly(now=NOW, root=root)
        check("上周记录 → waiting", p.status == eh.STATUS_WAITING and "本周暂无记录" in p.detail, p.detail)
        check("周一早间不告警", eh.needs_attention(p) is False, p.detail)
        p = eh.read_onedragon_ridu_weekly(now=FRI, root=root)
        check("周五仍未领 → 告警", eh.needs_attention(p) is True, p.detail)

        # 周边界：周一 03:59 仍算上一周（W51 的 12-20 记录算本周已领）
        before = datetime(2026, 12, 21, 3, 59)
        after = datetime(2026, 12, 21, 4, 0)
        p = eh.read_onedragon_ridu_weekly(now=before, root=root)
        check("周一 03:59 上周记录算已领", p.status == eh.STATUS_DONE, p.detail)
        p = eh.read_onedragon_ridu_weekly(now=after, root=root)
        check("周一 04:00 上周记录变未领", p.status == eh.STATUS_WAITING, p.detail)

        # 字段坏
        root = _od_root(tmp + "_b", "dt: 'not-a-date'\nrun_status: x\n")
        p = eh.read_onedragon_ridu_weekly(now=NOW, root=root)
        check("坏字段 → unknown", p.status == eh.STATUS_UNKNOWN, p.status)
        check("坏字段不猜完成", "无法解析" in p.detail, p.detail)

        # 未来日期
        root = _od_root(tmp + "_fu", _ridu_record("20261225", 1, "12-25 09:00"))
        p = eh.read_onedragon_ridu_weekly(now=NOW, root=root)
        check("未来日期 → unknown", p.status == eh.STATUS_UNKNOWN and "未来" in p.detail, p.detail)

        # 记录缺失
        p = eh.read_onedragon_ridu_weekly(now=NOW, root=Path(tmp + "_none"))
        check("无记录 → unknown", p.status == eh.STATUS_UNKNOWN, p.status)


def test_collect():
    print("[collect 接线]", flush=True)
    collected = eh.collect(now=NOW)
    keys = {p.key for p in collected}
    for expected in ("hsr_currencywars", "hsr_echo_of_war", "zzz_ridu_weekly"):
        check(f"collect 覆盖 {expected}", expected in keys, keys)
    check("collect 返回 6 项（含 2026-12-26 白银之城 ok-sp 月商店）", len(collected) == 6, len(collected))
    # 本机真实文件只读一遍，确认不抛且状态合法
    live = eh.collect()
    check("真实环境 collect 不抛", len(live) == 6, len(live))
    for p in live:
        check(f"真实 {p.key} 状态合法", p.status in (
            eh.STATUS_DONE, eh.STATUS_PARTIAL, eh.STATUS_WAITING,
            eh.STATUS_DISABLED, eh.STATUS_UNKNOWN,
        ), p.status)


def main():
    test_m7_weekly()
    test_ridu_weekly()
    test_collect()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
