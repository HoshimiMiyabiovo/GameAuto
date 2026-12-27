"""路径布局与测试进程识别常量（纯标准库底座，零项目内依赖）。

分层约定：
- 本模块只放与任何业务服务无关的路径常量、锁对象与测试进程识别原语；
- ``settings.paths`` 重导出全部符号并补充依赖 ``services.file_ownership`` 的
  ``ensure_flow_config_path``；
- ``services.file_ownership`` 直接从本模块取默认修复目录与 ``is_test_process``，
  消除 ``settings.paths ↔ services.file_ownership`` 的双向导入环。
"""

from __future__ import annotations

import os
import sys
import threading as _threading
from pathlib import Path

# src 布局：settings/_layout.py → settings → game_auto → src → 仓库根
BASE_DIR = Path(__file__).resolve().parents[3]
APP_CONFIG_PATH = BASE_DIR / "app_config.json"
# 运行时数据统一放 data/（日志/失败截图/数据库/缓存），根目录只留源码与资源。
# 旧版本把 logs/artifacts/workflow.sqlite3/storage/cache 直接放在根目录，
# 迁移脚本：tools/migrate_data_layout_20261029.py（一次性，迁移后本注释仍有效）。
DATA_DIR = BASE_DIR / "data"


# ── 测试进程 / 生产数据识别（2026-11-22）──────────────────────────────
# 起因：套件用假 hwnd 跑流程，把假失败写进 flow_failures（138 条没有截图的
# "失败"）、把假脚本进度写进 daily_progress（日报里凭空多出 wuwa/script_script）。
# 单元套件里凡是"写生产状态"的入口都按这两句判：
#     if is_test_process() and is_production_data_path(目标路径): 跳过写
_TEST_MODE_ENV_KEYS = ("GAMEAUTO_TEST_MODE", "GAME_AUTO_TEST_MODE")
_TEST_TRUE_VALUES = ("1", "true", "yes", "on")


def is_test_process() -> bool:
    """当前进程是不是单元套件 / pytest（测试桩的写入不该进生产库）。

    识别三路，任一命中即视为测试进程：
      ① pytest 用例内（PYTEST_CURRENT_TEST，pytest 自己维护的变量）；
      ② 显式 GAMEAUTO_TEST_MODE=1（CI / test_suites 子进程可统一设置）；
      ③ 直接跑套件（argv[0] 在 tests/ 下且文件名以 suite_ / test_ 开头）。

    生产的 GUI / 定时任务 argv[0] 是启动脚本或 exe，不会命中；宁可测试期
    少记一次，也不让桩数据混进生产库（真机写入由正式进程照常落）。
    """
    try:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return True
        for key in _TEST_MODE_ENV_KEYS:
            if str(os.environ.get(key, "")).strip().lower() in _TEST_TRUE_VALUES:
                return True
        argv0 = str((sys.argv or [""])[0] or "")
        if argv0:
            path = os.path.abspath(argv0)
            parent = os.path.basename(os.path.dirname(path))
            name = os.path.basename(path).lower()
            if parent == "tests" and (name.startswith("suite_") or name.startswith("test_")):
                return True
    except Exception:
        return False
    return False


def is_production_data_path(path) -> bool:
    """path 是否落在生产数据目录（<仓库>/data）下。"""
    try:
        return Path(str(path)).resolve().is_relative_to(DATA_DIR.resolve())
    except Exception:
        return False


def is_production_config_path(path) -> bool:
    """path 是否指向生产配置文件（app_config.json 或其 .bak 自动备份）。"""
    try:
        resolved = Path(str(path)).resolve()
        prod = APP_CONFIG_PATH.resolve()
        bak = Path(f"{APP_CONFIG_PATH}.bak").resolve()
        return resolved in (prod, bak)
    except Exception:
        return False


def windows_fonts_dir() -> str:
    """Windows 字体目录（<SystemRoot>\\Fonts；SystemRoot 缺失/为空回退 C:\\Windows）。"""
    return os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "Fonts")  # noqa: SIM112 - 测试按 SystemRoot 打桩


LOG_DIR = DATA_DIR / "logs"
LOG_FILE = LOG_DIR / "auto_runner.log"
# 看门狗栈转储按故障类型分文件（原先两类硬故障混在一个 watchdog.log，事后没法区分）
WATCHDOG_MAIN_LOG_FILE = LOG_DIR / "watchdog_main_thread.log"
WATCHDOG_TASK_LOG_FILE = LOG_DIR / "watchdog_task_heartbeat.log"
TOOLS_DIR = BASE_DIR / "tools"
TESSERACT_DIR = TOOLS_DIR / "tesseract"
TESSERACT_EXE = TESSERACT_DIR / "tesseract.exe"
TESSDATA_DIR = TESSERACT_DIR / "tessdata"
# 资源目录：图像模板与固定点击序列（相对代码，随仓库迁移）
ASSETS_DIR = BASE_DIR / "assets"
TEMPLATES_DIR = ASSETS_DIR / "templates"
ARTIFACTS_DIR = DATA_DIR / "artifacts"
OCR_DEBUG_DIR = ARTIFACTS_DIR / "ocr_debug"
FLOW_CONFIG_PATH = BASE_DIR / "flow_configs.json"
FLOW_CONFIG_EXAMPLE_PATH = BASE_DIR / "flow_configs.example.json"
FLOW_CONFIG_LOCK = _threading.Lock()

WORKFLOW_DB_PATH = DATA_DIR / "workflow.sqlite3"
# 固定点击序列（录制/回放）存储目录
CLICK_SEQUENCES_DIR = ASSETS_DIR / "click_sequences"
PROTECTED_CLICK_SEQUENCES = frozenset({
    "白荆回廊-日常",
    "白荆回廊-验证",
})
PROTECTED_BACKUP_DIR = CLICK_SEQUENCES_DIR / ".protected_backup"
CACHE_DIR = DATA_DIR / "cache"
SCRIPT_TOOLS_DEFAULT_DIR = DATA_DIR / "script_tools"
CONFIG_BACKUP_DIR = CACHE_DIR / "config_backups"
ENDFIELD_SKLAND_CACHE = CACHE_DIR / "endfield_skland.json"
NTE_PROFILE_CACHE = CACHE_DIR / "nte_profile.json"
WUWA_DAILY_CACHE = CACHE_DIR / "wuwa_daily.json"
GAME_ACTIVITIES_CACHE = CACHE_DIR / "game_activities.json"
GAME_ACTIVITIES_STATE_FILE = CACHE_DIR / "game_activities_state.json"
# 异环版本活动日历：海报 OCR 结果按帖缓存（一个版本只识别一次，见 services/nte_calendar.py）
NTE_CALENDAR_CACHE = CACHE_DIR / "nte_calendar.json"
NTE_CALENDAR_POSTER = CACHE_DIR / "nte_calendar_poster.jpg"
NTE_TAJIDUO_GACHA_DIR = CACHE_DIR / "nte_tajiduo_gacha"
AZUR_GACHA_CAPTURE_DIR = CACHE_DIR / "azur_gacha_capture"
BAIJING_VERIFY_DIR = ARTIFACTS_DIR / "baijing_verify"
FLOW_FAILURE_DIR = ARTIFACTS_DIR / "flow_failures"
FLOW_FAILURE_KEEP_DAYS = 14
WOOL_SUCCESS_DIR = ARTIFACTS_DIR / "wool_success"
MONTHLY_SHOP_EVIDENCE_DIR = ARTIFACTS_DIR / "monthly_shop"
GAME_SHOT_DIR = ARTIFACTS_DIR / "game_shots"


def resolve_template_path(path: str) -> str:
    """相对模板路径锚定到项目根目录；绝对路径或目标不存在时原样返回。"""
    if not path:
        return ""
    if os.path.isabs(path):
        return path
    cand = os.path.join(str(BASE_DIR), path)
    return cand if os.path.exists(cand) else path
