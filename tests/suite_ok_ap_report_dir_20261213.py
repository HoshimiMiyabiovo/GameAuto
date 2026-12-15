"""ok-ap「一键日常」汇总目录回归（2026-12-13）。

背景：ok-ap 2026-12 起把汇总从 `%TEMP%/ok-ap/一键日常/` 改写到安装目录的
`<ok-ap 根>/data/apps/ok-ap/working/user_data/reports/ok-ap/一键日常/`，
而解析器仍只盯 %TEMP% —— 蓝原的日常明细从 12-01 起在日报里彻底失明（只剩
一行「默认脚本」），日志复核与短时长复核也一起失效。本套件锁住：

1. 旧临时目录仍能读到（老版本 ok-ap 不回归）；
2. 新版安装目录能读到，并解析出逐项任务；
3. 跨目录按文件名时间戳取最新（不是「新目录永远优先」）；
4. 隔天文件不会被当成今天的汇总；
5. 安装根从 app_config 的启动器路径反推，配置读失败只退化成扫临时目录；
6. base_dir 参数保持「只看一处」的旧语义（老套件与显式调用不变）。

只构造临时目录与合成汇总，不启动游戏、不跑 ok-ap、不写生产配置。
跑法：PYTHONIOENCODING=utf-8 .venv\\Scripts\\python.exe tests/suite_ok_ap_report_dir_20261213.py
"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as install_sandbox_temp

install_sandbox_temp()
TEMP_ROOT = PROJECT_ROOT / "data" / "cache"
TEMP_ROOT.mkdir(parents=True, exist_ok=True)

from game_auto.services import ok_ap_daily_parser as parser


def _today() -> str:
    return parser._today_key().replace("-", "")


def _yesterday() -> str:
    day = datetime.strptime(parser._today_key(), "%Y-%m-%d").date()
    return (day - timedelta(days=1)).strftime("%Y%m%d")


def _old_layout(root: Path) -> Path:
    return root / "ok-ap" / "一键日常"


def _new_layout(install_root: Path) -> Path:
    return (
        install_root
        / "data"
        / "apps"
        / "ok-ap"
        / "working"
        / "user_data"
        / "reports"
        / "ok-ap"
        / "一键日常"
    )


def _write_report(path: Path, *, status: str = "完成",
                  success: str = "Home Daily, Commission Daily, Daily Claim",
                  failed: str = "无", skipped: str = "无") -> None:
    lines = [
        f"一键日常执行情况汇总 - {datetime.now():%Y-%m-%d %H:%M:%S}",
        "=" * 50,
        f"执行状态: {status}",
        "",
        "成功任务:", f"  {success}", "",
        "失败任务:", f"  {failed}", "",
        "跳过任务:", f"  {skipped}", "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _patched_dirs(temp_root: Path, install_root):
    return (
        patch.object(parser, "_temp_roots", return_value=[temp_root]),
        patch.object(parser, "_ok_ap_install_root", return_value=install_root),
    )


def test_old_temp_layout_still_found():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        temp_root = Path(tmp) / "temp"
        report = _old_layout(temp_root) / f"一键日常_{_today()}_090000.txt"
        _write_report(report)
        p1, p2 = _patched_dirs(temp_root, None)
        with p1, p2:
            assert parser.find_today_ok_ap_report() == report


def test_new_install_layout_found_and_parsed():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        install_root = Path(tmp) / "ok-ap"
        report = _new_layout(install_root) / f"一键日常_{_today()}_203653.txt"
        _write_report(report)
        p1, p2 = _patched_dirs(Path(tmp) / "empty-temp", install_root)
        with p1, p2:
            assert parser.find_today_ok_ap_report() == report
            data = parser.parse_latest_ok_ap_report()
        assert data is not None
        assert data["is_all_success"] is True
        assert data["raw_status"] == "完成"
        assert data["success_count"] == 3
        assert [t["task_name"] for t in data["tasks"]] == [
            "家园每日", "委托每日", "每日收菜",
        ]


def test_latest_wins_across_directories():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        temp_root = Path(tmp) / "temp"
        install_root = Path(tmp) / "ok-ap"
        older = _old_layout(temp_root) / f"一键日常_{_today()}_090000.txt"
        newer = _new_layout(install_root) / f"一键日常_{_today()}_203653.txt"
        _write_report(older, success="Home Daily")
        _write_report(newer)
        p1, p2 = _patched_dirs(temp_root, install_root)
        with p1, p2:
            assert parser.find_today_ok_ap_report() == newer
            assert parser.parse_latest_ok_ap_report()["success_count"] == 3

        # 反过来：旧目录里出现更晚的汇总时也照样选它，说明排序只看时间戳，
        # 不是「新目录永远优先」。
        latest_old = _old_layout(temp_root) / f"一键日常_{_today()}_235959.txt"
        _write_report(latest_old, success="Home Daily")
        with p1, p2:
            assert parser.find_today_ok_ap_report() == latest_old


def test_yesterday_report_ignored():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        temp_root = Path(tmp) / "temp"
        install_root = Path(tmp) / "ok-ap"
        _write_report(_old_layout(temp_root) / f"一键日常_{_yesterday()}_090000.txt")
        _write_report(_new_layout(install_root) / f"一键日常_{_yesterday()}_203653.txt")
        p1, p2 = _patched_dirs(temp_root, install_root)
        with p1, p2:
            assert parser.find_today_ok_ap_report() is None
            assert parser.parse_latest_ok_ap_report() is None


def test_install_root_derived_from_launcher_config():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        launcher = Path(tmp) / "ok-ap" / "ok-ap.exe"
        fake_config = {"launcher": str(launcher)}
        with patch("game_auto.settings.get_app_config", return_value=fake_config):
            assert parser._ok_ap_install_root() == launcher.parent
            dirs = parser._report_dirs()
        expected = _new_layout(launcher.parent)
        assert expected in dirs
        # 旧临时目录仍在扫描范围内（老版本 ok-ap 的兼容路径）
        assert any(path.name == "一键日常" and "ok-ap" in path.parts for path in dirs)


def test_install_root_failure_degrades_to_temp_only():
    with patch("game_auto.settings.get_app_config", side_effect=RuntimeError("boom")):
        assert parser._ok_ap_install_root() is None
        dirs = parser._report_dirs()
    assert dirs
    assert all("user_data" not in str(path) for path in dirs)


def test_base_dir_keeps_single_dir_semantics():
    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as tmp:
        base = Path(tmp)
        report = _old_layout(base) / f"一键日常_{_today()}_120000.txt"
        _write_report(report)
        # 另一处「新版目录」里放一份更晚的：base_dir 模式下必须不被牵连
        other = _new_layout(Path(tmp) / "ok-ap") / f"一键日常_{_today()}_230000.txt"
        _write_report(other)
        assert parser.find_today_ok_ap_report(base) == report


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
