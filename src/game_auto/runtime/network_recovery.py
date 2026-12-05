# -*- coding: utf-8 -*-
"""断线恢复策略（2026-12-05 #662 终末地掉线事故拍板，落在 game_auto 侧）。

事故链路：ok-ef 刷体力中途游戏与服务器断线，「与服务器重连失败，尝试次数过多」
阻断弹窗盖住画面。ok-ef 无掉线弹窗处理，恢复循环只会发 ESC（全被弹窗吞掉），
空转 1.5 分钟后前置检查抛 "Please start in game world and in team!" → 监控
script_error 出口提前强杀（游戏与脚本已由 _kill_related_processes 关闭）并留
全屏取证截图。旧链路随后只盲等 8 秒就统一重试——网络没恢复时必然再挂一次。

ok-ef / ok-ap 工作目录被脚本自动更新覆盖，不在那边打补丁（12-03 既定口径），
所以恢复策略全部落在 game_auto 侧，挂在 task_batch_runner 统一重试之前：

1. 判定：查 flow_failures 里本次任务的 script_error 取证截图，OCR 找断线弹窗
   关键词（重连失败 / 重新连接 / 网络异常 / 无法连接…）→ 命中才算断线类失败；
2. 恢复：等网络回来——TCP 探测多个端点，任一通即视为恢复；探测周期轮询，
   总时长有上限（默认 10 分钟），用户停止请求随时打断；
3. 重试：网络恢复后照常走统一重试；到上限仍未恢复则跳过该项并写报告行，
   不让一个断线的游戏把批次拖到天荒地老。

口径与既有链路对齐：
- OCR 用 services/announcement_ocr 的 RapidOCR CPU 单例（离线文本提取场景，
  不与 runtime 实时 CUDA 引擎抢资源）；
- 判定/探测/等待/编排全部**永不抛异常**——恢复策略是失败链路的附属品，
  任何异常都按"非断线、走既有重试"处理（fail-open），绝不搞崩批次；
- 无取证图 / OCR 引擎不可用 / 关键词未命中 → 一律返回 None，统一重试的
  既有 8 秒口径不变。
"""

import re
import socket
import time
from pathlib import Path
from typing import Callable, Optional

from ..settings.paths import FLOW_FAILURE_DIR, WORKFLOW_DB_PATH

# 断线弹窗关键词（取证截图 OCR 文本做子串匹配）。取证帧就是失败当刻的游戏
# 画面，命中任意一个即判断线类；误判代价只是一次网络探测（通了立即重试），
# 漏判代价是照旧盲等 8 秒重试再挂——宁可选召回率高的词表。
DISCONNECT_KEYWORDS = (
    "重连失败",
    "重新连接",
    "网络异常",
    "无法连接",
    "连接中断",
    "断开连接",
    "掉线",
)

# 网络恢复等待上限（秒）。断线通常分钟级恢复；10 分钟还不通大概率是路由/
# 运营商级故障，继续等只会拖死批次，跳过该项留给人工。
NETWORK_RECOVERY_TIMEOUT_SEC = 600.0
# 探测周期（秒）
NETWORK_PROBE_INTERVAL_SEC = 15.0
# 单次探测的 TCP 连接超时（秒）
NETWORK_PROBE_TIMEOUT_SEC = 3.0
# 探测端点：国内高可用站点，任一 TCP 通即判定网络恢复（DNS 解析包含在内）
NETWORK_PROBE_HOSTS = ("www.baidu.com", "www.qq.com")
# 取证记录时间窗的兜底缓冲（秒）：统一重试与首轮任务结束之间隔着批次里
# 其它任务/月商店补跑，用「任务时长 + 缓冲」回看窗口定位本次失败记录
EVIDENCE_LOOKBACK_BUFFER_SEC = 300.0

# OCR 文本压缩：弹窗长句可能被拆成多个词框，去掉全部空白后做子串匹配
_WHITESPACE_RE = re.compile(r"\s+")


def probe_network_once(timeout: float = NETWORK_PROBE_TIMEOUT_SEC) -> bool:
    """TCP 探测网络连通性：任一端点连接成功即视为网络可用。绝不抛异常。"""
    for host in NETWORK_PROBE_HOSTS:
        try:
            with socket.create_connection((host, 443), timeout=max(0.1, float(timeout))):
                return True
        except OSError:
            continue
    return False


def wait_for_network_recovery(
    logger,
    stop_check: Optional[Callable[[], bool]] = None,
    *,
    timeout_sec: float = NETWORK_RECOVERY_TIMEOUT_SEC,
    probe_interval: float = NETWORK_PROBE_INTERVAL_SEC,
    probe: Optional[Callable[[], bool]] = None,
    sleeper: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """轮询探测直到网络恢复 / 超时 / 用户停止。返回 True=已恢复，False=未恢复。

    probe/sleeper/clock 可注入（套件用假时钟零睡眠回归）；睡眠分片成 ≤1s
    的小段并穿插 stop_check，保证用户请求停止时秒级响应。
    """
    probe_fn = probe or probe_network_once
    timeout_sec = max(0.0, float(timeout_sec))
    probe_interval = max(0.1, float(probe_interval))
    deadline = clock() + timeout_sec
    attempts = 0
    while True:
        attempts += 1
        try:
            recovered = bool(probe_fn())
        except Exception as exc:  # noqa: BLE001 - 探测器炸了按未恢复处理
            if logger is not None:
                logger.debug("[断线恢复] 网络探测异常（按未恢复处理）: %s", exc)
            recovered = False
        if recovered:
            if logger is not None:
                logger.info("[断线恢复] 网络已恢复（第 %d 次探测通过）", attempts)
            return True
        if clock() >= deadline:
            if logger is not None:
                logger.warning(
                    "[断线恢复] 等待网络恢复超时（%.0fs，共探测 %d 次）",
                    timeout_sec,
                    attempts,
                )
            return False
        if stop_check is not None and stop_check():
            if logger is not None:
                logger.info("[断线恢复] 用户请求停止，中断网络等待")
            return False
        remaining = deadline - clock()
        chunk = min(probe_interval, max(0.0, remaining))
        slept = 0.0
        while slept < chunk:
            if stop_check is not None and stop_check():
                if logger is not None:
                    logger.info("[断线恢复] 用户请求停止，中断网络等待")
                return False
            step = min(1.0, chunk - slept)
            sleeper(step)
            slept += step


def find_disconnect_evidence_image(
    logger,
    flow_key: str,
    since_ts: float,
    *,
    db_path=None,
) -> str:
    """查本次任务时间窗内最新的 script_error 取证截图路径（绝对路径或空串）。

    监控 script_error 出口（_capture_monitor_evidence）落库的记录：
    step='script_error'、image_path=取证截图名。带 OCR 标注图时优先用
    extra.raw_image 干净原图——标注图的图例区会重复渲染错误文本，混进
    OCR 结果会污染关键词判定。查库失败返回空串，绝不抛异常。
    """
    try:
        path = str(db_path) if db_path else str(WORKFLOW_DB_PATH)
        from ..storage.workflow_db import WorkflowDB

        rows = WorkflowDB(path).query_flow_failures(days=0, limit=50, flow_key=str(flow_key or ""))
    except Exception as exc:  # noqa: BLE001
        if logger is not None:
            logger.debug("[断线恢复] 查询失败记录异常: %s", exc)
        return ""
    for row in rows:  # ts 倒序，取时间窗内最新一条 script_error
        try:
            if float(row.get("ts") or 0.0) < float(since_ts):
                continue
        except (TypeError, ValueError):
            continue
        if str(row.get("step") or "") != "script_error":
            continue
        extra = row.get("extra") or {}
        raw_name = str(extra.get("raw_image") or "").strip()
        image_name = str(row.get("image_path") or "").strip()
        for name in (raw_name, image_name):
            if not name:
                continue
            candidate = Path(name)
            if not candidate.is_absolute():
                candidate = FLOW_FAILURE_DIR / name
            if candidate.exists():
                return str(candidate)
    return ""


def classify_disconnect_failure(logger, image_path: str) -> bool:
    """OCR 取证截图并按关键词判定是否断线类失败。不确定一律 False（fail-open）。"""
    if not image_path:
        return False
    try:
        path = Path(image_path)
        if not path.is_absolute():
            path = FLOW_FAILURE_DIR / path
        if not path.exists():
            if logger is not None:
                logger.debug("[断线恢复] 取证截图不存在，跳过判定: %s", image_path)
            return False
        data = path.read_bytes()
        from ..services.announcement_ocr import ocr_image_text

        text = ocr_image_text(data) or ""
    except Exception as exc:  # noqa: BLE001
        if logger is not None:
            logger.debug("[断线恢复] 取证 OCR 异常（按非断线处理）: %s", exc)
        return False
    if not text:
        return False
    compact = _WHITESPACE_RE.sub("", text)
    for keyword in DISCONNECT_KEYWORDS:
        if keyword in compact:
            if logger is not None:
                logger.info(
                    "[断线恢复] 取证 OCR 命中断线关键词「%s」: %s", keyword, image_path
                )
            return True
    return False


def recover_network_before_retry(
    logger,
    flow_key: str,
    task_duration: float,
    stop_check: Optional[Callable[[], bool]] = None,
    *,
    now: Optional[float] = None,
) -> Optional[bool]:
    """统一重试前的断线恢复编排。返回：
    - None    非断线类失败（无取证/关键词未命中/内部异常）→ 走既有重试口径；
    - True    断线类失败且网络已恢复 → 照常重试；
    - False   断线类失败但网络一直未恢复（或用户停止）→ 跳过本轮重试。
    """
    try:
        current = float(now if now is not None else time.time())
        since_ts = current - max(0.0, float(task_duration or 0.0)) - EVIDENCE_LOOKBACK_BUFFER_SEC
        image = find_disconnect_evidence_image(logger, flow_key, since_ts)
        if not image:
            return None
        if not classify_disconnect_failure(logger, image):
            return None
        if logger is not None:
            logger.warning(
                "[%s] 判定为断线类失败（游戏与脚本已由监控强制关闭），等待网络恢复后重试…",
                flow_key,
            )
        return bool(
            wait_for_network_recovery(logger, stop_check=stop_check)
        )
    except Exception as exc:  # noqa: BLE001 - 恢复策略异常绝不穿透批次
        if logger is not None:
            logger.debug("[断线恢复] 恢复编排异常（按非断线处理）: %s", exc)
        return None
