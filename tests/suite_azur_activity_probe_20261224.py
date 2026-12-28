"""蓝原（ok-ap）日常活跃度旁路读数回归（2026-12-24）。

背景（用户口径："蓝原在领取日常的时候是多少活跃度？现在活跃没满也算成功，
根本不知道"）：ok-ap 的 ClaimDailyTask 从不输出活跃度数值，日报只能看到"成功"。
本套件锁住旁路探针这条链的四件事：

1. **判据**：实机截图 OCR 的真实形态（`['60'] ['日活跃度'] ['/100'] ['3小时51分钟']`）
   能读出 60/100；融合形态 `60/100` 也能读；周常活跃页签（含「周」）、缺标签、
   跨行错配一律读不出（宁缺毋滥，绝不拿周常/别处的 x/100 冒充）；
2. **落盘**：当天只记最大值（活跃度只涨不跌），损坏/跨天/超龄文件读不到；
3. **探针**：tick 结果、扫描计数、没有读数时不落盘也不炸；
4. **日报**：ok-ap 汇总解析结果里补一行「日常活跃」——未满记 pending + 差多少，
   满 100 记 success；没有读数时**不加占位行**。

只构造合成 OCR 块与临时目录，不启动游戏、不跑 ok-ap、不写生产配置/数据。
跑法：PYTHONIOENCODING=utf-8 .venv\\Scripts\\python.exe tests/suite_azur_activity_probe_20261224.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as install_sandbox_temp

install_sandbox_temp()
TEMP_ROOT = PROJECT_ROOT / "data" / "cache"
TEMP_ROOT.mkdir(parents=True, exist_ok=True)

from game_auto.runtime import azur_promilia_activity_probe as probe_mod
from game_auto.services import azur_activity_record as record_mod
from game_auto.services import ok_ap_daily_parser as parser


def _block(text: str, x: int, y: int, conf: float = 1.0) -> dict:
    return {"text": text, "center": (x, y), "confidence": conf}


# 探针 OCR 帧队列（tick 每调一次弹一帧，空则返回空帧）
probe_calls: list = []


def _real_frame() -> list:
    """2026-12-24 实机截图左下角（rel=(0.16,0.86,0.34,0.98)）裁剪后的真实 OCR 输出。

    坐标取自该帧：60 在 /100 左侧同一行，标签被稳定读成「日活跃度」（少「常」字），
    倒计时在下一行。
    """
    return [
        _block("60", 370, 990),
        _block("日活跃度", 520, 992),
        _block("/100", 450, 995),
        _block("3小时51分钟", 470, 1025),
    ]


# ── 1. 判据 ────────────────────────────────────────────────────────────
def test_real_frame_reads_60():
    reading = probe_mod.parse_activity(_real_frame(), window_height=1079)
    assert reading is not None, "实机帧必须能读出活跃度"
    assert (reading.current, reading.total) == (60, 100)
    assert reading.percent == 60
    assert "日活跃度" in reading.raw


def test_fused_ratio_block_reads():
    reading = probe_mod.parse_activity(
        [_block("60/100", 400, 990), _block("日活跃度", 520, 992)], window_height=1079
    )
    assert reading is not None and reading.current == 60


def test_trailing_slash_numerator_reads_settled_value():
    """2026-12-28 实机帧：OCR 把斜杠粘在分子上（"80/"）+ "/100" 独立一块。

    旧判据只认纯数字分子，把 80 当噪音丢掉，只剩页签动画起始的 0，
    日报因此误报「0/100」；这里锁住该形态与满值 100/ 都能读。
    """
    frame = [
        _block("80/", 403, 985, conf=0.92),
        _block("日活跃度", 474, 970),
        _block("/100", 465, 993),
        _block("15小时58分", 430, 1033),
        _block("X", 616, 1029, conf=0.89),
    ]
    reading = probe_mod.parse_activity(frame, window_height=1079)
    assert reading is not None and (reading.current, reading.total) == (80, 100)
    for current in (0, 100):
        frame[0] = _block(f"{current}/", 403, 985, conf=0.92)
        reading = probe_mod.parse_activity(frame, window_height=1079)
        assert reading is not None and reading.current == current


def test_low_confidence_blocks_ignored():
    frame = [
        _block("60", 370, 990, conf=0.1),
        _block("日活跃度", 520, 992, conf=0.1),
        _block("/100", 450, 995, conf=0.1),
    ]
    assert probe_mod.parse_activity(frame, window_height=1079) is None


def test_weekly_tab_rejected():
    """周常活跃上限也是 100，出现「周」整帧放弃。"""
    frame = [
        _block("80", 370, 990),
        _block("周常活跃度", 520, 992),
        _block("/100", 450, 995),
    ]
    assert probe_mod.parse_activity(frame, window_height=1079) is None


def test_missing_label_rejected():
    frame = [_block("60", 370, 990), _block("/100", 450, 995)]
    assert probe_mod.parse_activity(frame, window_height=1079) is None


def test_cross_row_value_rejected():
    """分子在另一行（如倒计时那行的数字）不许被当成活跃度。"""
    frame = [
        _block("日活跃度", 520, 992),
        _block("/100", 450, 995),
        _block("60", 370, 1200),
    ]
    assert probe_mod.parse_activity(frame, window_height=1079) is None


def test_number_on_right_of_denominator_rejected():
    frame = [
        _block("日活跃度", 520, 992),
        _block("/100", 450, 995),
        _block("60", 700, 995),
    ]
    assert probe_mod.parse_activity(frame, window_height=1079) is None


def test_other_denominator_rejected():
    frame = [_block("日活跃度", 520, 992), _block("/200", 450, 995), _block("60", 370, 995)]
    assert probe_mod.parse_activity(frame, window_height=1079) is None


# ── 2. 落盘 ────────────────────────────────────────────────────────────
def test_record_write_and_load_roundtrip():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        with patch.object(record_mod, "RECORD_DIR", Path(tmp)):
            assert record_mod.load_record() is None
            path = record_mod.write_record(60, 100, raw="60|日活跃度|/100")
            assert path is not None and path.is_file()
            loaded = record_mod.load_record()
            assert loaded and loaded["current"] == 60 and loaded["total"] == 100
            assert "60/100" in record_mod.describe(loaded)
            assert "差 40" in record_mod.describe(loaded)
            # 第二次写：保留采样与首次值
            record_mod.write_record(80, 100, raw="80|日活跃度|/100")
            again = record_mod.load_record()
            assert again["current"] == 80
            assert again["first_current"] == 60
            assert [s["current"] for s in again["samples"]] == [60, 80]


def test_record_rejects_invalid_values():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        with patch.object(record_mod, "RECORD_DIR", Path(tmp)):
            assert record_mod.write_record(120, 100) is None
            assert record_mod.write_record(10, 0) is None
            assert record_mod.load_record() is None


def test_record_ignores_corrupt_and_alien_files():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        record_dir = Path(tmp)
        with patch.object(record_mod, "RECORD_DIR", record_dir):
            record_dir.mkdir(parents=True, exist_ok=True)
            record_mod.record_path().write_text("{不是json", encoding="utf-8")
            assert record_mod.load_record() is None
            # 日期键对不上（昨天/别的日期）→ 当没读到
            alien = {"date_key": "2000-01-01", "current": 60, "total": 100, "updated_ts": time.time()}
            record_mod.record_path().write_text(json.dumps(alien), encoding="utf-8")
            assert record_mod.load_record() is None


def test_record_never_downgrades():
    """当天活跃度只涨不跌：后到的更小读数（重跑/误读）不许覆盖已有证据。"""
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        with patch.object(record_mod, "RECORD_DIR", Path(tmp)):
            record_mod.write_record(80, 100)
            record_mod.write_record(60, 100)
            loaded = record_mod.load_record()
            assert loaded["current"] == 80
            assert [s["current"] for s in loaded["samples"]] == [80]


def test_record_ignores_stale_file():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        with patch.object(record_mod, "RECORD_DIR", Path(tmp)):
            path = record_mod.write_record(60, 100)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["updated_ts"] = time.time() - 3 * 24 * 3600
            path.write_text(json.dumps(data), encoding="utf-8")
            assert record_mod.load_record() is None
            # 显式关掉超龄判定时仍可读到（事后复核用得上）
            assert record_mod.load_record(max_age_sec=None)["current"] == 60


# ── 3. 探针 ────────────────────────────────────────────────────────────
class _FakeProbe(probe_mod.AzurActivityProbe):
    """探针打桩：只换 OCR 帧来源，其余（判据/落盘/日志）走真实现。"""

    def __init__(self, **kwargs):
        super().__init__(_NullLogger(), **kwargs)


class _NullLogger:
    def __init__(self):
        self.records = []

    def _log(self, level, msg, *args):
        self.records.append((level, msg % args if args else msg))

    def info(self, msg, *args):
        self._log("info", msg, *args)

    def warning(self, msg, *args):
        self._log("warning", msg, *args)

    def debug(self, msg, *args):
        self._log("debug", msg, *args)

    def error(self, msg, *args):
        self._log("error", msg, *args)


def test_probe_records_max_only():
    global probe_calls
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        with patch.object(record_mod, "RECORD_DIR", Path(tmp)):
            frames = [
                _real_frame(),                                              # 60
                [_block("80", 370, 990), _block("日活跃度", 520, 992), _block("/100", 450, 995)],
                [_block("70", 370, 990), _block("日活跃度", 520, 992), _block("/100", 450, 995)],
            ]
            probe_calls = list(frames)
            logger = _NullLogger()
            probe = _FakeProbe(
                find_hwnd=lambda _n: 1,
                rect_of=lambda _h: (0, 0, 1919, 1079),
                ocr=lambda _l, _h, _r: probe_calls.pop(0) if probe_calls else [],
                write_record=record_mod.write_record,
            )
            probe.logger = logger
            assert probe.tick() == "read"
            assert probe.tick() == "read"
            assert probe.tick() == "read"
            assert (probe.first.current, probe.best.current) == (60, 80)
            assert probe.scans == 3 and probe.hits == 3
            assert record_mod.load_record()["current"] == 80
            probe.stop()
            joined = " ".join(m for _lvl, m in logger.records)
            assert "未满" in joined and "80/100" in joined


def test_probe_miss_does_not_write_and_stop_is_quiet():
    global probe_calls
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        with patch.object(record_mod, "RECORD_DIR", Path(tmp)):
            probe_calls = [[], []]
            logger = _NullLogger()
            probe = _FakeProbe(
                find_hwnd=lambda _n: 1,
                rect_of=lambda _h: (0, 0, 1919, 1079),
                ocr=lambda _l, _h, _r: probe_calls.pop(0) if probe_calls else [],
                write_record=record_mod.write_record,
            )
            probe.logger = logger
            assert probe.tick() == "miss"
            assert probe.hits == 0
            assert record_mod.load_record() is None
            probe.stop()
            assert any("未读到日常活跃度" in m for _lvl, m in logger.records)


def test_probe_no_window_and_ocr_error():
    probe = _FakeProbe(
        find_hwnd=lambda _n: None,
        rect_of=lambda _h: None,
        ocr=lambda _l, _h, _r: [],
        write_record=record_mod.write_record,
    )
    assert probe.tick() == "no-window"

    def _boom(_l, _h, _r):
        raise RuntimeError("ocr down")

    probe2 = _FakeProbe(
        find_hwnd=lambda _n: 7, rect_of=lambda _h: (0, 0, 1919, 1079), ocr=_boom,
        write_record=record_mod.write_record,
    )
    probe2.logger = _NullLogger()
    assert probe2.tick() == "ocr-error"
    assert probe2.scans == 0


# ── 4. 日报 ────────────────────────────────────────────────────────────
def _today() -> str:
    return parser._today_key().replace("-", "")


def _write_report(path: Path, *, status: str = "完成",
                  success: str = "Home Daily, Commission Daily, Daily Claim") -> None:
    lines = [
        f"一键日常执行情况汇总 - {datetime.now():%Y-%m-%d %H:%M:%S}",
        "=" * 50,
        f"执行状态: {status}",
        "",
        "成功任务:", f"  {success}", "",
        "失败任务:", "  无", "",
        "跳过任务:", "  无", "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def test_daily_card_gets_unfinished_activity_row():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        base = Path(tmp)
        report = base / "temp" / "ok-ap" / "一键日常" / f"一键日常_{_today()}_112910.txt"
        _write_report(report)
        record_mod_dir = base / "record"
        with patch.object(record_mod, "RECORD_DIR", record_mod_dir), patch.object(
            parser, "_temp_roots", return_value=[base / "temp"]
        ), patch.object(parser, "_ok_ap_install_root", return_value=None):
            record_mod.write_record(60, 100, raw="60|日活跃度|/100")
            data = parser.parse_latest_ok_ap_report()
        assert data is not None
        names = [t["task_name"] for t in data["tasks"]]
        assert names[-1] == "日常活跃"
        row = data["tasks"][-1]
        assert row["status"] == "pending", "未满不是失败的日常，但也不能记成功"
        assert "60/100" in row["message"] and "差 40" in row["message"]
        assert row["extra"] == {"current": 60, "total": 100, "source": "screen_ocr"}
        # 卡片完成度走真实比例，不再拿"脚本子任务 100%"冒充
        assert data["progress_percent"] == 60
        assert data["progress_source"] == "日常活跃"
        # 原有 ok-ap 子任务与成功结论不受影响
        assert data["is_all_success"] is True
        assert data["activity"]["current"] == 60


def test_daily_card_full_activity_is_success():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        base = Path(tmp)
        report = base / "temp" / "ok-ap" / "一键日常" / f"一键日常_{_today()}_112910.txt"
        _write_report(report)
        with patch.object(record_mod, "RECORD_DIR", base / "record"), patch.object(
            parser, "_temp_roots", return_value=[base / "temp"]
        ), patch.object(parser, "_ok_ap_install_root", return_value=None):
            record_mod.write_record(100, 100)
            data = parser.parse_latest_ok_ap_report()
        row = data["tasks"][-1]
        assert row["task_name"] == "日常活跃"
        assert row["status"] == "success"
        assert "已满" in row["message"]
        assert data["progress_percent"] == 100


def test_daily_card_untouched_without_reading():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        base = Path(tmp)
        report = base / "temp" / "ok-ap" / "一键日常" / f"一键日常_{_today()}_112910.txt"
        _write_report(report)
        with patch.object(record_mod, "RECORD_DIR", base / "record"), patch.object(
            parser, "_temp_roots", return_value=[base / "temp"]
        ), patch.object(parser, "_ok_ap_install_root", return_value=None):
            data = parser.parse_latest_ok_ap_report()
        assert data is not None
        assert [t["task_name"] for t in data["tasks"]] == ["家园每日", "委托每日", "每日收菜"]
        assert "activity" not in data
        assert data["progress_percent"] == 100


def test_yesterday_record_not_used_today():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        base = Path(tmp)
        report = base / "temp" / "ok-ap" / "一键日常" / f"一键日常_{_today()}_112910.txt"
        _write_report(report)
        yesterday = (datetime.strptime(parser._today_key(), "%Y-%m-%d")
                     - timedelta(days=1)).strftime("%Y-%m-%d")
        record_dir = base / "record"
        record_dir.mkdir(parents=True, exist_ok=True)
        (record_dir / f"{yesterday}.json").write_text(
            json.dumps({"date_key": yesterday, "current": 100, "total": 100,
                        "updated_ts": time.time()}), encoding="utf-8")
        with patch.object(record_mod, "RECORD_DIR", record_dir), patch.object(
            parser, "_temp_roots", return_value=[base / "temp"]
        ), patch.object(parser, "_ok_ap_install_root", return_value=None):
            data = parser.parse_latest_ok_ap_report()
        assert [t["task_name"] for t in data["tasks"]] == ["家园每日", "委托每日", "每日收菜"]


def test_activity_not_registered_as_completion_key():
    """刻意不登记 KEY_PROGRESS_TASKS：完成判定/统计口径不许被这一行带偏。"""
    from game_auto.services.daily_progress_tracker import KEY_PROGRESS_TASKS, KEY_STATUS_TASKS

    assert "azur_promilia" not in KEY_PROGRESS_TASKS
    assert "azur_promilia" not in KEY_STATUS_TASKS


# ── 5. 挂载点 ──────────────────────────────────────────────────────────
def test_monitor_mounts_probe_only_for_azur():
    """只有蓝原任务、且总开关打开时才挂探针；其它游戏与关开关都是 no-op。"""
    from types import SimpleNamespace

    from game_auto.runtime.controller import monitor as mon_mod

    class _Run:
        def __init__(self):
            self.attached = []

        def get_monitor(self, _name):
            return None

        def attach(self, adapter, name=""):
            self.attached.append((name, adapter))

    class _Stub:
        logger = _NullLogger()

        def __init__(self, run):
            self._run_obj = run

        def _run(self):
            return self._run_obj

    on = SimpleNamespace(AZUR_ACTIVITY_PROBE_ENABLED=True)
    off = SimpleNamespace(AZUR_ACTIVITY_PROBE_ENABLED=False)

    run = _Run()
    stub = _Stub(run)
    with patch.object(mon_mod, "ac", lambda: on):
        mon_mod.MonitorMixin._start_azur_activity_probe(stub, "Wuwa", SimpleNamespace(pid=1))
        assert run.attached == [], "非蓝原任务不许挂活跃度探针"
        mon_mod.MonitorMixin._start_azur_activity_probe(stub, "AzurPromilia", SimpleNamespace(pid=42))
        
    assert [name for name, _adapter in run.attached] == ["azur_activity_probe"]
    adapter = run.attached[0][1]
    assert adapter.game_pid == 42

    run_off = _Run()
    with patch.object(mon_mod, "ac", lambda: off):
        mon_mod.MonitorMixin._start_azur_activity_probe(
            _Stub(run_off), "AzurPromilia", SimpleNamespace(pid=42)
        )
    assert run_off.attached == [], "总开关关闭时必须完全不挂载"


def main():
    tests = [
        value for name, value in globals().items()
        if name.startswith("test_") and callable(value)
    ]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"ALL PASS ({len(tests)} 组)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
