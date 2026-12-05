"""崩铁月度任务（余烬兑换/自塑尘脂合成）日志判定接入回归（2026-12-01）。

用户要求：HSR_MONTHLY 在本程序配置 enabled=false 交给三月七（March7th
Assistant）后，日报看不到余烬兑换/每月合成的采购结果——把三月七日志的
月度判定接入解析器，"知道跑没跑"。

三月七日志实锤（v2026.11.24，2026-11-01~12-01 全月日志）：
- 余烬兑换：当月首跑逐件「余烬兑换购买成功：{商品名}」（12-01 三件：
  星轨专票/星轨通票/命运的足迹）；已购满后每天「余烬兑换每月自动购买
  尚未刷新」；30/30 天都有标志行 → 无行补「未执行 → failed」
- 自塑尘脂合成：当月首跑「自塑尘脂合成完成」×2（每月上限 2 个）；老版本
  （≤11-19）已购满打「自塑尘脂自动合成尚未刷新」；v2026.11.24 起已购满
  不打任何行（11-20~11-30 连续 11 天零行且当天其余任务全部正常）→
  无行不产出、不补判（口径刻意与余烬兑换不对等）

断言：
  1. 月度首跑（12-01 真实形态）→ 两任务 success + message 聚合明细
  2. 已购满「尚未刷新」→ already（UI 显示 ✔），不拖垮 is_all_success
  3. 余烬无标志行 → 补「未执行 → failed」；尘脂无行 → 不产出任务
  4. 同天先购买成功后补跑打「尚未刷新」→ 行序覆盖，最后命中 already
  5. 月度 failed + 活跃度达标 → 活跃度 extra 正确、has_failed=True
  6. 本机真实日志回放（12-01/11-30/11-25，无此盘自动跳过）

跑法：.venv\\Scripts\\python.exe tests\\suite_starrail_monthly_markers_20261201.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.services import starrail_daily_parser as sp  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


def _write_log(lines):
    import os
    fd, path = tempfile.mkstemp(suffix=".log")
    os.close(fd)
    f = Path(path)
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f


def _line(body, ts="2026-12-01 08:42:00,000", level="INFO"):
    # March7th 日志行格式（LOG_LINE_RE 要求毫秒）：YYYY-MM-DD HH:MM:SS,mmm | LEVEL | body
    return f"{ts} | {level} | {body}"


def _task(data, name):
    for t in data.get("tasks") or []:
        if t.get("task_name") == name:
            return t
    return None


# ── 12-01 真实日志形态（首跑购买 + 首跑合成，节选） ──────────────────
FIRST_RUN_LINES = [
    _line("当前界面：手机菜单", "2026-12-01 08:41:45,000"),
    _line("准备合成自塑尘脂"),
    _line("切换到：合成-材料合成", "2026-12-01 08:41:50,159"),
    _line("合成数量：1"),
    _line("自塑尘脂合成完成", "2026-12-01 08:42:10,551"),
    _line("自塑尘脂合成完成", "2026-12-01 08:42:13,832"),
    _line("准备进行余烬兑换每月购买"),
    _line("检测到「星轨专票」可兑换：5/5", "2026-12-01 08:42:21,647"),
    _line("余烬兑换购买成功：星轨专票", "2026-12-01 08:42:28,710"),
    _line("余烬兑换购买成功：星轨通票", "2026-12-01 08:42:39,480"),
    _line("余烬兑换购买成功：命运的足迹", "2026-12-01 08:42:48,439"),
    _line("已结算 6 次", "2026-12-01 08:37:07,525"),
    _line("邮件奖励已领取", "2026-12-01 08:37:51,569"),
    _line("切换到：主界面", "2026-12-01 08:42:54,633"),
    _line("每日实训已完成", "2026-12-01 08:38:23,922"),
]


def test_first_run_success():
    print("[1] 月度首跑：购买成功 + 合成完成")
    f = _write_log(FIRST_RUN_LINES)
    d = sp.parse_starrail_log(f)
    ember = _task(d, "余烬兑换")
    check("余烬兑换 success", ember and ember["status"] == "success", ember)
    check("message 聚合三件商品",
          ember and ember["message"] == "已购 3 件：星轨专票、星轨通票、命运的足迹",
          ember and ember["message"])
    resin = _task(d, "自塑尘脂合成")
    check("自塑尘脂 success", resin and resin["status"] == "success", resin)
    check("message 合成 ×2", resin and resin["message"] == "合成完成 ×2", resin and resin["message"])
    check("is_all_success=True", d["is_all_success"] is True, d["errors"])
    check("无未执行补判", d["errors"] == [], d["errors"])
    f.unlink()


def test_not_refresh_already():
    print("[2] 已购满「尚未刷新」→ already")
    f = _write_log([
        _line("每日实训已完成", "2026-11-30 08:38:23,922"),
        _line("已结算 1 次", "2026-11-30 08:34:19,000"),
        _line("邮件奖励已领取", "2026-11-30 08:39:00,000"),
        _line("余烬兑换每月自动购买尚未刷新", "2026-11-30 08:40:03,931"),
    ])
    d = sp.parse_starrail_log(f)
    ember = _task(d, "余烬兑换")
    check("余烬兑换 already", ember and ember["status"] == "already", ember)
    check("message 说明份额已用完",
          ember and "尚未刷新" in str(ember["message"]), ember and ember["message"])
    check("尘脂无行不产出", _task(d, "自塑尘脂合成") is None,
          _task(d, "自塑尘脂合成"))
    check("already 不拖垮 is_all_success", d["is_all_success"] is True, d["errors"])
    check("already 不进 errors", d["errors"] == [], d["errors"])
    f.unlink()


def test_missing_ember_failed_craft_silent():
    print("[3] 余烬无标志行补 failed；尘脂无行不产出")
    f = _write_log([
        _line("每日实训已完成", "2026-12-01 08:38:23,922"),
        _line("邮件奖励已领取", "2026-12-01 08:39:00,000"),
    ])
    d = sp.parse_starrail_log(f)
    ember = _task(d, "余烬兑换")
    check("余烬兑换 未执行 → failed", ember and ember["status"] == "failed"
          and ember["message"] == "未执行", ember)
    check("errors 报余烬兑换未执行", any("余烬兑换" in e for e in d["errors"]), d["errors"])
    check("尘脂无行不产出不报错", _task(d, "自塑尘脂合成") is None
          and all("自塑尘脂" not in e for e in d["errors"]), d["errors"])
    check("has_failed=True", d["has_failed"] is True, d)
    f.unlink()


def test_order_override():
    print("[4] 同天先购买成功后补跑「尚未刷新」→ already")
    f = _write_log([
        _line("余烬兑换购买成功：星轨专票", "2026-12-01 08:42:28,710"),
        _line("余烬兑换每月自动购买尚未刷新", "2026-12-01 17:00:00,000"),
    ])
    d = sp.parse_starrail_log(f)
    ember = _task(d, "余烬兑换")
    check("最后命中说了算 → already", ember and ember["status"] == "already", ember)
    f.unlink()

    f = _write_log([
        _line("余烬兑换每月自动购买尚未刷新", "2026-12-01 07:00:00,000"),
        _line("余烬兑换购买成功：星轨专票", "2026-12-01 08:42:28,710"),
    ])
    d = sp.parse_starrail_log(f)
    ember = _task(d, "余烬兑换")
    check("尚未刷新在前 → 成功在后 → success", ember and ember["status"] == "success", ember)
    check("message 单件商品", ember and ember["message"] == "已购 1 件：星轨专票", ember)
    f.unlink()


def test_activity_coexist():
    print("[5] 月度 failed 与活跃度达标共存")
    f = _write_log([
        _line("当前累计分数：600/500", "2026-12-01 08:38:00,000"),
        _line("每日实训已完成", "2026-12-01 08:38:23,922"),
    ])
    d = sp.parse_starrail_log(f)
    act = _task(d, "活跃度")
    check("活跃度 extra 正确", act and act["extra"] == {"current": 600, "total": 500}, act)
    check("月度 failed 不影响活跃度产出", act and act["status"] == "success", act)
    check("has_failed=True（余烬未执行）", d["has_failed"] is True, d)
    f.unlink()


def test_real_logs_on_disk():
    print("[6] 本机真实日志回放（无此盘则跳过）")
    log_dir = Path(r"D:\Games\March7thAssistant_v2.2.0.3_full\logs")
    if not log_dir.is_dir():
        print("  SKIP 本机无 March7th 日志目录（CI 环境）")
        return
    # 12-01：月度首跑（购买三件 + 合成 ×2）
    p = log_dir / "2026-12-01.log"
    if p.is_file():
        d = sp.parse_starrail_log(p)
        ember = _task(d, "余烬兑换")
        resin = _task(d, "自塑尘脂合成")
        check("12-01 余烬兑换 success 三件",
              ember and ember["status"] == "success" and "命运的足迹" in str(ember["message"]),
              ember)
        check("12-01 自塑尘脂 success ×2",
              resin and resin["status"] == "success" and resin["message"] == "合成完成 ×2",
              resin)
        check("12-01 is_all_success=True", d["is_all_success"] is True, d["errors"])
    # 11-30 / 11-25：已购满（余烬 already、尘脂无行），不能拖垮整体完成
    for day in ("2026-11-30", "2026-11-25"):
        p = log_dir / f"{day}.log"
        if not p.is_file():
            continue
        d = sp.parse_starrail_log(p)
        ember = _task(d, "余烬兑换")
        check(f"{day} 余烬兑换 already",
              ember and ember["status"] == "already", ember)
        check(f"{day} 尘脂无行不产出", _task(d, "自塑尘脂合成") is None,
              _task(d, "自塑尘脂合成"))
        check(f"{day} is_all_success=True", d["is_all_success"] is True, d["errors"])


def main():
    test_first_run_success()
    test_not_refresh_already()
    test_missing_ember_failed_craft_silent()
    test_order_override()
    test_activity_coexist()
    test_real_logs_on_disk()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
