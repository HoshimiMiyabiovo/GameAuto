"""一次性抓包驱动：以管理员身份运行本次采集（由 UAC 提权启动）。

为什么单独做成脚本
------------------
当前会话不是管理员，WinDivert 打开驱动会 PermissionError(WinError 5)。
让用户手动重启整个 GameAuto 代价太大，这里用 `Start-Process -Verb RunAs`
只把**采集这一件事**提到管理员，采集结束就退出，权限不外溢。

输出约定
--------
全程把结果写进 `capture_out.json`（同目录），而不是靠 stdout：
提权后的窗口是新控制台，父进程读不到它的打印。写文件更可靠，也方便
父进程轮询进度。

全量行**不进状态文件**：状态文件每 0.5 秒整份重写一次，几万行会把磁盘和
序列化都拖垮（而且父进程只是要看进度）。所以拆两处：

    <out>              状态机 + 进度 + 前 200 行预览（高频小文件）
    <out>.rows.json    全量可入库行（收尾时写一次，父进程据此入库）

状态机
------
    starting → capturing → decoding → done / error

现状（2026-12-27）：线上 KCP 载荷是 AES-GCM 密文，本链路没有解密层，
收到消息也解不出记录。旧逻辑只在 records>0 时 idle_stop，于是每轮白等满
timeout（默认 600 秒）。现在收到 KCP 消息后 ``--no-record-stop`` 秒仍为
0 条记录就直接写 error 收尾——本脚本只用于协议诊断，取数走 OCR/悠悠导入。

`--stop-file` 出现即停止采集：GUI 点「完成」时由父进程创建该文件，
避免依赖控制台输入（提权窗口里读不到父进程的 stdin）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

# 允许直接以脚本方式运行（提权后 cwd 可能变化，不能依赖相对导入）
# 本文件在 <repo>/tools/ 下，仓库根是上一级；包代码在 <repo>/src/ 下。
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.gacha import azur_promilia_capture as cap
from game_auto.gacha import azur_promilia_kcp as kcp
from game_auto.gacha import azur_promilia_sync as sync
from game_auto.gacha import azur_promilia_job as premilia_job

# 状态文件里保留多少行预览（父进程刷新 UI 够用，又不让高频小文件变大）
PREVIEW_LIMIT = 200


def write_state(path: Path, **fields) -> None:
    """原子写状态文件：先写临时文件再替换，避免父进程读到半截 JSON。

    编码固定 UTF-8（无 BOM）：Windows 控制台默认代码页是 GBK，直接用
    `write_text` 会按本地编码落盘，父进程用 UTF-8 读就成了乱码。
    """
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_bytes(
            json.dumps(fields, ensure_ascii=False, indent=2).encode("utf-8")
        )
        os.replace(tmp, path)
    except OSError:
        # 状态文件写失败不该打断采集，顶多父进程看不到进度
        pass


def write_rows(path: Path, rows: list[dict]) -> int:
    """把全量可入库行写成一行一条的 JSONL（父进程按行读，不必整体解析）。

    返回写出的行数；写失败返回 -1（状态文件里的 ``rows`` 仍是真实计数，
    父进程会据此判断"结果不全"而不是静默当成空）。
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False))
                handle.write("\n")
        os.replace(tmp, path)
        return len(rows)
    except OSError:
        return -1


def rows_path_for(state_path: Path) -> Path:
    """全量行文件路径：与状态文件同名，后缀换成 ``.rows.jsonl``。

    两边（本脚本与 ``gacha/azur_promilia_job.py``）必须用同一套命名，
    改这里要同步改那边。
    """
    return state_path.with_suffix(".rows.jsonl")


def main() -> int:
    parser = argparse.ArgumentParser(description="蓝色星原抽卡 KCP 抓包（需管理员）")
    parser.add_argument("--out", required=True, help="结果 JSON 输出路径")
    parser.add_argument("--stop-file", default="", help="该文件出现即停止采集")
    parser.add_argument("--timeout", type=float, default=cap.DEFAULT_CAPTURE_TIMEOUT)
    parser.add_argument("--idle-stop", type=float, default=90.0,
                        help="连续多少秒没有新记录就自动收尾（防止忘记点完成）")
    parser.add_argument("--no-record-stop", type=float, default=premilia_job.NO_RECORD_STOP_SEC,
                        help="收到 KCP 消息后多少秒仍 0 条记录就报错收尾（当前载荷未解密）")
    args = parser.parse_args()

    out_path = Path(args.out)
    rows_path = rows_path_for(out_path)
    stop_path = Path(args.stop_file) if args.stop_file else None

    state = {
        "phase": "starting",
        "is_admin": cap.is_admin(),
        "segments_seen": 0,
        "messages": 0,
        "records": 0,
        "rows": 0,
        "uid": "",
        "error": "",
        "started_at": time.time(),
    }
    write_state(out_path, **state)

    if not cap.is_admin():
        state.update(phase="error", error="提权失败：当前进程仍不是管理员")
        write_state(out_path, **state)
        print("ERROR: not admin")
        return 2

    session = cap.AzurCaptureSession(timeout=args.timeout)
    try:
        session.start()
    except cap.AzurCaptureUnavailable as exc:
        state.update(phase="error", error=str(exc))
        write_state(out_path, **state)
        print(f"ERROR: {exc}")
        return 3

    state.update(phase="capturing", filter=cap.AZUR_CAPTURE_FILTER)
    write_state(out_path, **state)

    last_progress = time.time()
    last_count = -1
    idle_limit = max(10.0, float(args.idle_stop))
    no_record_limit = max(5.0, float(args.no_record_stop))
    first_message_at = 0.0
    blocked_reason = ""
    try:
        while True:
            if stop_path is not None and stop_path.exists():
                state["phase"] = "stopped_by_user"
                break
            if session._thread is None or not session._thread.is_alive():
                state["phase"] = "capture_ended"
                break

            records = kcp.collect_records(session._messages)
            count = len(records)
            messages = len(session._messages)
            if messages and not first_message_at:
                first_message_at = time.time()
            if count != last_count:
                last_count = count
                last_progress = time.time()

            state.update(
                segments_seen=session._reassembler.stats.get("segments_seen", 0),
                messages=messages,
                records=count,
            )
            if session._error is not None:
                state["capture_error"] = f"{type(session._error).__name__}: {session._error}"
            write_state(out_path, **state)

            # 已经抓到记录、且长时间没有新增 → 认为用户翻完了，自动收尾
            if count > 0 and time.time() - last_progress > idle_limit:
                state["phase"] = "idle_stop"
                break
            blocked_reason = premilia_job.no_record_reason(
                messages, count, first_message_at, time.time(), no_record_limit
            )
            if blocked_reason:
                state.update(phase="error", error=blocked_reason)
                write_state(out_path, **state)
                break
            time.sleep(0.5)
    finally:
        result = session.stop()

    if blocked_reason:
        state.update(phase="error", error=blocked_reason, records=len(result.records))
        write_state(out_path, **state)
        print(f"ERROR: {blocked_reason}")
        return 5

    state.update(phase="decoding", records=len(result.records))
    write_state(out_path, **state)

    # 解码 + 映射。uid 取自记录自带的 player_id（客户端回包字段），
    # 抓包侧不读账号配置；一条都没有就留空，由父进程决定是否拒写。
    try:
        rows = sync.build_rows(result.records, uid=sync.resolve_record_uid(result.records))
        summary = sync.summarize(rows)
    except Exception as exc:  # 映射表坏了要如实报，不静默吞
        state.update(phase="error", error=f"映射失败：{exc}",
                     traceback=traceback.format_exc()[-2000:])
        write_state(out_path, **state)
        return 4

    written = write_rows(rows_path, rows)
    state.update(
        phase="done",
        records=len(result.records),
        rows=len(rows),
        # uid 从行里反查（build_rows 已经把 uid 写进每行）
        uid=str(rows[0].get("uid") or "") if rows else "",
        rows_file=str(rows_path),
        rows_file_ok=written >= 0,
        summary=summary,
        stats=result.stats,
        timed_out=result.timed_out,
        rows_preview=rows[:PREVIEW_LIMIT],
        error="",
    )
    write_state(out_path, **state)
    print(f"done: records={len(result.records)} rows={len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
