from __future__ import annotations

import logging
import shutil
from pathlib import Path

from ._layout import (
    APP_CONFIG_PATH,
    ARTIFACTS_DIR,
    ASSETS_DIR,
    AZUR_GACHA_CAPTURE_DIR,
    BAIJING_VERIFY_DIR,
    BASE_DIR,
    CACHE_DIR,
    CLICK_SEQUENCES_DIR,
    CONFIG_BACKUP_DIR,
    DATA_DIR,
    ENDFIELD_SKLAND_CACHE,
    FLOW_CONFIG_EXAMPLE_PATH,
    FLOW_CONFIG_LOCK,
    FLOW_CONFIG_PATH,
    FLOW_FAILURE_DIR,
    FLOW_FAILURE_KEEP_DAYS,
    GAME_ACTIVITIES_CACHE,
    GAME_ACTIVITIES_STATE_FILE,
    GAME_SHOT_DIR,
    LOG_DIR,
    LOG_FILE,
    MONTHLY_SHOP_EVIDENCE_DIR,
    NTE_CALENDAR_CACHE,
    NTE_CALENDAR_POSTER,
    NTE_PROFILE_CACHE,
    NTE_TAJIDUO_GACHA_DIR,
    OCR_DEBUG_DIR,
    PROTECTED_BACKUP_DIR,
    PROTECTED_CLICK_SEQUENCES,
    SCRIPT_TOOLS_DEFAULT_DIR,
    TEMPLATES_DIR,
    TESSDATA_DIR,
    TESSERACT_DIR,
    TESSERACT_EXE,
    TOOLS_DIR,
    WATCHDOG_MAIN_LOG_FILE,
    WATCHDOG_TASK_LOG_FILE,
    WOOL_SUCCESS_DIR,
    WORKFLOW_DB_PATH,
    WUWA_DAILY_CACHE,
    is_production_config_path,
    is_production_data_path,
    is_test_process,
    resolve_template_path,
    windows_fonts_dir,
)

LOGGER = logging.getLogger("GameAutomation")


def ensure_flow_config_path() -> Path:
    """返回本地 flow_configs.json 路径；缺失时从 example 复制，不覆盖已有文件。"""
    if FLOW_CONFIG_PATH.is_file():
        return FLOW_CONFIG_PATH
    if FLOW_CONFIG_EXAMPLE_PATH.is_file():
        try:
            shutil.copy2(FLOW_CONFIG_EXAMPLE_PATH, FLOW_CONFIG_PATH)
            # 提权进程复制出来的新文件默认属 Administrators 组，复制后立即归给登录用户
            from ..services.file_ownership import ensure_owner_full_control

            ensure_owner_full_control(FLOW_CONFIG_PATH)
        except Exception as exc:
            LOGGER.warning("[Paths] flow_configs.json 初始化复制失败: %s", exc)
    return FLOW_CONFIG_PATH


__all__ = [
    "APP_CONFIG_PATH",
    "ARTIFACTS_DIR",
    "ASSETS_DIR",
    "AZUR_GACHA_CAPTURE_DIR",
    "BAIJING_VERIFY_DIR",
    "BASE_DIR",
    "CACHE_DIR",
    "CLICK_SEQUENCES_DIR",
    "CONFIG_BACKUP_DIR",
    "DATA_DIR",
    "ENDFIELD_SKLAND_CACHE",
    "FLOW_CONFIG_EXAMPLE_PATH",
    "FLOW_CONFIG_LOCK",
    "FLOW_CONFIG_PATH",
    "FLOW_FAILURE_DIR",
    "FLOW_FAILURE_KEEP_DAYS",
    "GAME_ACTIVITIES_CACHE",
    "GAME_ACTIVITIES_STATE_FILE",
    "GAME_SHOT_DIR",
    "LOG_DIR",
    "LOG_FILE",
    "MONTHLY_SHOP_EVIDENCE_DIR",
    "NTE_CALENDAR_CACHE",
    "NTE_CALENDAR_POSTER",
    "NTE_PROFILE_CACHE",
    "NTE_TAJIDUO_GACHA_DIR",
    "OCR_DEBUG_DIR",
    "PROTECTED_BACKUP_DIR",
    "PROTECTED_CLICK_SEQUENCES",
    "SCRIPT_TOOLS_DEFAULT_DIR",
    "TEMPLATES_DIR",
    "TESSDATA_DIR",
    "TESSERACT_DIR",
    "TESSERACT_EXE",
    "TOOLS_DIR",
    "WATCHDOG_MAIN_LOG_FILE",
    "WATCHDOG_TASK_LOG_FILE",
    "WOOL_SUCCESS_DIR",
    "WORKFLOW_DB_PATH",
    "WUWA_DAILY_CACHE",
    "ensure_flow_config_path",
    "is_production_config_path",
    "is_production_data_path",
    "is_test_process",
    "resolve_template_path",
    "windows_fonts_dir",
]
