# -*- coding: utf-8 -*-
"""第三方脚本版本跟踪与更新换血（2026-12-26 从 foreground_flow_runner 拆出）。

拆分背景
--------
XM/CJ 这类脱机脚本 exe 名自带版本（重聚脱机巅峰【2.8.7】/ XM Seer脱机日常 ver
2.6.41），脚本频繁更新且老版本会被服务端拒用。runner 里约 250 行是「认版本、
找新版、验完整性、删旧版」的纯文件级工具：无窗口、无点击、无共享可变状态
（除一个 JSON 状态文件），与编排水流无关，搬出来让 runner 只留编排。

**本模块只放算法，不放编排**。轮询等待 `_wait_script_update_exe` 接了
`_stop_requested` / `_heartbeat_beat` / `_sleep_interruptible`，属于接线，留在
runner（suite_config_lock_robustness 的源码锚点锁的就是它在 runner 里的心跳
写法，搬走就断）。簇内函数互相直接调用（算法整体搬走）——这与 flow_vision
「本模块内不互相直接调用」的契约不同：那是为了让打桩只能走 runner 转发层；
本簇没有任何测试打桩子函数，直接互调即可，要打桩请打 `flow_script_update`
的名或 runner 的同名转发层。

与 runner 的兼容契约
--------------------
调用方与测试都按 `foreground_flow_runner._xxx` 这个全局名访问（run_flow 的
启动段 / finally 直调转发层；suite_cj_script_update / suite_xm_script_update_truncated
直接调 `ffr._find_newer_script_exe` 等），runner 里保留同名转发函数让这条路径
继续成立（详见 flow_vision 模块 docstring 的同一套说明）。

数据流
------
版本号只从 exe 路径/文件名解析（`_SCRIPT_VERSION_PATTERNS`，【x.y.z】与
ver x.y.z 两种命名形态）；上次版本持久化在 `data/cache/flow_script_versions.json`
（`_SCRIPT_VERSION_STATE`，仅用于「更新后首跑」提示，损坏不影响流程）。找新版
在同目录按「同名基础名 + 版本按位比较」筛（`_script_ver_tuple` 末段一位补零，
2.6.5 → 2.6.50——作者口径 2.6.51 是小修、2.6.6 才是大改），mtime 只作解析失败
时的兜底锚点；候选必须过 `_pe_file_complete`（2026-11-15 XM 截断事故 #357：
下载未完成的半成品版本号再新也不能用）。删除旧版遵循「同目录新旧并存，删旧
用新」，失败由调用方登记 `pending_old_script_exes`，流程结束后
`_retry_delete_old_script_exes` 统一重试。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from ..settings.paths import CACHE_DIR
from ..services.file_ownership import ensure_owner_full_control

# ── 第三方脚本版本跟踪（XM/CJ 这类 exe 名带版本的流程）────────────────────────
# XM Seer脱机日常 ver 2.6.21 / 重聚脱机巅峰【2.8.7】：脚本频繁更新且老版本会被
# 服务端拒用。启动时解析版本并记录到 data/cache/flow_script_versions.json，
# 版本变化（更新后首跑）打显式日志，日报/排障一眼可见。
_SCRIPT_VERSION_PATTERNS = (
    re.compile(r"【([0-9]+(?:\.[0-9]+){1,3})】"),
    re.compile(r"\bver\s*[:：]?\s*([0-9]+(?:\.[0-9]+){1,3})", re.IGNORECASE),
)
_SCRIPT_VERSION_STATE = CACHE_DIR / "flow_script_versions.json"


def _detect_script_version(text: str) -> str:
    """从脚本 exe 路径/窗口标题解析版本号；解析不到返回空串。"""
    for pattern in _SCRIPT_VERSION_PATTERNS:
        m = pattern.search(text or "")
        if m:
            return m.group(1)
    return ""


def _log_script_version(flow_key: str, exe_path: str, logger: logging.Logger) -> None:
    """启动时记录脚本版本；与上次相比有变化时打更新首跑提示。"""
    version = _detect_script_version(exe_path)
    if not version:
        return
    prev = ""
    state: Dict[str, Any] = {}
    try:
        state = json.loads(_SCRIPT_VERSION_STATE.read_text(encoding="utf-8"))
        prev = str(state.get(flow_key) or "")
    except FileNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001 - 状态文件损坏只影响提示，不影响流程
        logger.debug('[%s] 读取脚本版本状态失败: %s', flow_key, exc)
    if prev and prev != version:
        logger.info(
            '[%s] 脚本版本变化: %s -> %s（更新后首跑；更新提示由前置「检查更新」步骤自动点掉）', flow_key, prev, version
        )
    else:
        logger.info('[%s] 脚本版本: %s', flow_key, version)
    if prev != version:
        try:
            state[flow_key] = version
            _SCRIPT_VERSION_STATE.parent.mkdir(parents=True, exist_ok=True)
            _SCRIPT_VERSION_STATE.write_text(
                json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            ensure_owner_full_control(_SCRIPT_VERSION_STATE)
        except Exception as exc:  # noqa: BLE001 - 同上，展示性状态，失败不影响流程
            logger.debug('[%s] 写脚本版本状态失败: %s', flow_key, exc)


def _script_ver_tuple(version: str) -> Tuple[int, ...]:
    """XM 系脚本版本按位比较：末段一位数补零成两位（2.6.5 → 2.6.50）。

    作者口径（2026-11-07 复盘说明）：2.6.5 实际是 2.6.50，小修 bug 出
    2.6.51，大改动加功能才进 2.6.6。直接按数值比 5 < 41 会把新版本判旧；
    末段补零后 50 > 41，与实测更新序列（2.6.11→2.6.2→2.6.21→2.6.41→2.6.5）
    完全单调。解析失败返回空元组。
    """
    parts: List[int] = []
    segs = version.split(".")
    for idx, seg in enumerate(segs):
        try:
            num = int(seg)
        except ValueError:
            return tuple()
        if idx == len(segs) - 1 and len(seg) == 1:
            num *= 10
        parts.append(num)
    return tuple(parts)


def _pe_file_complete(path: str) -> bool:
    """轻量 PE 完整性校验：节表声明的原始数据不得超出文件实际大小。

    2026-11-15 XM 事故（#357）：脚本把新版 exe 下载到同目录（同名基础名 + 更高
    版本号），下载还没写完文件名就已可见；换血逻辑只比版本号就认定"新版已落地"，
    立刻杀掉正在下载的旧进程 → 下载中断 → 新版 exe 被截断（实测 PE 声明
    23,666,688 字节、实际 16,660,480，缺 7.0MB）→ 启动报 WinError 193
    「不是有效的 Win32 应用程序」，整轮失败。这里只判"文件下全了没"，不解析
    导入表/签名，成本是读一个头缓冲。
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    if size < 0x40:
        return False
    try:
        with open(path, "rb") as f:
            head = f.read(min(size, 0x10000))
    except OSError:
        return False
    if head[:2] != b"MZ":
        return False
    e_lfanew = int.from_bytes(head[0x3C:0x40], "little")
    if e_lfanew < 0x40 or e_lfanew + 24 > len(head):
        return False
    if head[e_lfanew:e_lfanew + 4] != b"PE\x00\x00":
        return False
    num_sections = int.from_bytes(head[e_lfanew + 6:e_lfanew + 8], "little")
    opt_size = int.from_bytes(head[e_lfanew + 20:e_lfanew + 22], "little")
    opt_off = e_lfanew + 24
    if opt_size < 64 or opt_off + opt_size > len(head):
        return False
    if int.from_bytes(head[opt_off:opt_off + 2], "little") not in (0x10B, 0x20B):
        return False
    if int.from_bytes(head[opt_off + 56:opt_off + 60], "little") <= 0:
        return False
    sec_off = opt_off + opt_size
    for idx in range(num_sections):
        off = sec_off + idx * 40
        if off + 40 > len(head):
            return False
        raw_size = int.from_bytes(head[off + 16:off + 20], "little")
        raw_ptr = int.from_bytes(head[off + 20:off + 24], "little")
        if raw_ptr + raw_size > size:
            return False
    return True


def _find_newer_script_exe(exe_path: str, *, since_ts: float = 0.0) -> str:
    """在同目录找「同名基础名、更新版本」的脚本 exe；没有返回空串。

    CJ/XM 的更新机制是下载新版本 exe 到同目录（新旧并存，如
    重聚脱机巅峰【2.8.7】.exe + 【2.8.8】.exe）。版本按位比较（末段补零，
    见 _script_ver_tuple）；exe 名解析不出版本时退回 mtime（更新点击之后
    新落地的算新版本）。目录里还有 HoYo.Gacha.exe 等无关程序，必须按
    基础名过滤。
    """
    path = Path(exe_path)
    base = re.sub(r"【[^】]*】|\bver\s*.*$", "", path.stem, flags=re.IGNORECASE).strip()
    if not base:
        return ""
    current_ver = _detect_script_version(exe_path)
    current_tuple = _script_ver_tuple(current_ver) if current_ver else None
    best, best_key = "", None
    try:
        for cand in path.parent.glob("*.exe"):
            if os.path.abspath(cand) == os.path.abspath(exe_path):
                continue
            if not cand.name.startswith(base):
                continue
            if not _pe_file_complete(str(cand)):
                # 下载中途的半成品：版本号再新也不能用（2026-11-15 XM 截断事故 #357）
                logging.getLogger("GameAutomation").debug('跳过未下载完整的脚本 exe: %s', cand)
                continue
            cand_ver = _detect_script_version(cand.name)
            cand_tuple = _script_ver_tuple(cand_ver) if cand_ver else None
            if current_tuple and cand_tuple:
                # 版本可比较：严格更大才算新
                if cand_tuple > current_tuple and (best_key is None or cand_tuple > best_key):
                    best, best_key = str(cand), cand_tuple
            elif since_ts > 0:
                # 任一侧解析不出版本 → 退回 mtime 锚点
                try:
                    m = cand.stat().st_mtime
                except OSError:
                    continue
                if m >= since_ts and (best_key is None or m > best_key):
                    best, best_key = str(cand), m
    except OSError as exc:
        logging.getLogger("GameAutomation").debug('扫描脚本目录失败: %s', exc)
        return ""
    return best


def _delete_old_script_exe(
    old_exe_path: str, *, new_exe_path: str, logger: logging.Logger, flow_key: str
) -> bool:
    """更新换血后删除旧版本 exe（口径：同目录新旧并存，删旧用新）。

    返回 True = 旧文件已不存在（删成功或本来就没有）；False = 仍在（被占用/权限不足）。
    失败不在这里重试，由调用方记入 `pending_old_script_exes`，流程结束后统一重试
    （2026-12-23：11-29 CJ 2.9.1→2.9.2 删除 WinError 5 只记 warning 不重试，
    11-14 2.8.9→2.9.1 换血启动新版本失败更是没走到删除——两个旧 exe 都永久残留）。
    """
    if not old_exe_path or os.path.abspath(old_exe_path) == os.path.abspath(new_exe_path):
        return True
    try:
        os.remove(old_exe_path)
        logger.info('[%s] 已删除旧版本脚本: %s', flow_key, old_exe_path)
        return True
    except FileNotFoundError:
        return True
    except Exception as exc:  # noqa: BLE001 - 旧文件可能被占用/权限不足，删除失败不影响流程
        logger.warning('[%s] 删除旧版本脚本失败（不影响使用）: %s', flow_key, exc)
        return False


def _retry_delete_old_script_exes(
    old_exe_paths: List[str],
    *,
    logger: logging.Logger,
    flow_key: str,
    attempts: int = 3,
    interval_sec: float = 1.0,
) -> None:
    """流程结束后重试删除本轮换血遗留的旧版本 exe（2026-12-23）。

    只清理本轮换血自己产生的旧 exe（调用方登记），不扫目录、不碰其它文件。
    最多重试 attempts 次（间隔 interval_sec 秒），仍失败只记 warning 不影响流程结果。
    """
    for path in list(old_exe_paths or []):
        if not path:
            continue
        if not os.path.exists(path):
            continue
        for attempt in range(1, max(1, int(attempts)) + 1):
            try:
                os.remove(path)
                logger.info('[%s] 流程结束后重试删除旧版本脚本成功: %s', flow_key, path)
                break
            except FileNotFoundError:
                break
            except Exception as exc:  # noqa: BLE001
                if attempt >= attempts:
                    logger.warning(
                        '[%s] 流程结束后重试删除旧版本脚本仍失败（已试 %s 次）: %s: %s',
                        flow_key, attempts, path, exc,
                    )
                else:
                    time.sleep(interval_sec)
