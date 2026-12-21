# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板「游历」子任务适配层（转发 nshm_youli.run_youli_daily）。

职责只有三件：把 `step.youli` 子步骤复制出来、把嵌套的 `marker_templates` 锚成
绝对路径（`_normalize_flow_paths` 只扫顶层 steps[]，嵌在 step.youli 里的到不了，
2026-12-15 11:12 误报「模板文件不存在」就是这么来的）、解析流程级
match_scales / match_confidences 后交给 `nshm_youli.run_youli_daily`。
看板不重复实现地图/任务卡/连点；子流程异常先取证再转成失败文案，不让异常冲出
`run_daily_board` 把 100 进度与回大世界一起带走。

测试打桩口径：子流程入口 `nshm_youli.run_youli_daily` 在 `nshm_youli` patch；
OCR/取证走 `nshm_daily_common`。
"""

from __future__ import annotations

from typing import Tuple

from . import nshm_daily_common as common
from .nshm_daily_common import LOG_TAG


def _do_youli(logger, hwnd, step, stop_check, *, scales=None, confidences=None) -> Tuple[bool, str]:
    """游历子任务：直接交给 nshm_youli（看板不重复实现地图/任务卡/连点）。"""
    y = common._youli()
    sub = step.get("youli")
    youli_step = dict(sub) if isinstance(sub, dict) else {}
    # 子步骤的模板路径要自己锚一遍：`_normalize_flow_paths` 只扫顶层 steps[]，
    # 嵌在 step.youli 里的 marker_templates 到不了，会留着相对串按进程 CWD 解析
    # （2026-12-15 11:12 误报"模板文件不存在"就是这么来的）。
    from .foreground_flow_runner import _anchor_step_templates

    youli_step = _anchor_step_templates(youli_step)
    try:
        timeout = float(
            youli_step.get("timeout_sec")
            or step.get("youli_timeout_sec")
            or y.CHAIN_TIMEOUT_SEC
        )
    except (TypeError, ValueError):
        timeout = y.CHAIN_TIMEOUT_SEC
    youli_step["timeout_sec"] = timeout
    logger.info("%s 执行游历子任务（预算 %.0fs）...", LOG_TAG, timeout)
    # 子流程不经 run_flow，没人替它解析流程级 match_scales / match_confidences；
    # 以前直接调默认 None 把彩色模板匹配打死（2026-12-17 修）。
    scales, confidences = y.resolve_match_params(scales, confidences, logger)
    try:
        return y.run_youli_daily(
            logger, hwnd, youli_step,
            scales=scales, confidences=confidences, stop_check=stop_check,
        )
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块看板崩掉
        detail = f"游历子流程异常: {exc}"
        try:
            y._record_failure(logger, hwnd, "游历子流程异常", detail, common._scan(logger, hwnd)[0])
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 游历异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail
