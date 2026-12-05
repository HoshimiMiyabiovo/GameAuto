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

状态机
------
    starting → waiting_game → capturing → decoding → done / error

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


def main() -> int:
    parser = argparse.ArgumentParser(description="蓝色星原抽卡 KCP 抓包（需管理员）")
    parser.add_argument("--out", required=True, help="结果 JSON 输出路径")
    parser.add_argument("--stop-file", default="", help="该文件出现即停止采集")
    parser.add_argument("--timeout", type=float, default=cap.DEFAULT_CAPTURE_TIMEOUT)
    parser.add_argument("--idle-stop", type=float, default=90.0,
                        help="连续多少秒没有新记录就自动收尾（防止忘记点完成）")
    args = parser.parse_args()

    out_path = Path(args.out)
    stop_path = Path(args.stop_file) if args.stop_file else None

    state = {
        "phase": "starting",
        "is_admin": cap.is_admin(),
        "segments_seen": 0,
        "messages": 0,
        "records": 0,
        "rows": 0,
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
            if count != last_count:
                last_count = count
                last_progress = time.time()

            state.update(
                segments_seen=session._reassembler.stats.get("segments_seen", 0),
                messages=len(session._messages),
                records=count,
            )
            if session._error is not None:
                state["capture_error"] = f"{type(session._error).__name__}: {session._error}"
            write_state(out_path, **state)

            # 已经抓到记录、且长时间没有新增 → 认为用户翻完了，自动收尾
            if count > 0 and time.time() - last_progress > idle_limit:
                state["phase"] = "idle_stop"
                break
            time.sleep(0.5)
    finally:
        result = session.stop()

    state.update(phase="decoding", records=len(result.records))
    write_state(out_path, **state)

    # 解码 + 映射。uid 先留空，由父进程用真实账号补齐（本脚本不碰账号配置）
    try:
        rows = sync.build_rows(result.records, uid="")
        summary = sync.summarize(rows)
    except Exception as exc:  # 映射表坏了要如实报，不静默吞
        state.update(phase="error", error=f"映射失败：{exc}",
                     traceback=traceback.format_exc()[-2000:])
        write_state(out_path, **state)
        return 4

    state.update(
        phase="done",
        records=len(result.records),
        rows=len(rows),
        summary=summary,
        stats=result.stats,
        timed_out=result.timed_out,
        rows_preview=rows[:200],
        error="",
    )
    write_state(out_path, **state)
    print(f"done: records={len(result.records)} rows={len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
