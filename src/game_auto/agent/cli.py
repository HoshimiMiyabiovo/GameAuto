"""Agent 命令行客户端：``python -m game_auto.agent.cli <子命令>``。

用途：① 不依赖 MCP 客户端，直接 shell 验证整条链路；② 给能执行命令的本地 AI
作为工具调用入口（--json 输出原始信封，便于程序解析）。默认自动读取运行时
发现文件（pid/port/token），不需要手传地址或 token。
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .client import AgentClient, AgentClientError


def _dump_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _print_event(ev: Dict[str, Any]) -> None:
    data = ev.get("data") or {}
    print(f"[#{ev.get('id')} {ev.get('kind')}] " + json.dumps(data, ensure_ascii=False))


def _fmt_status(data: Dict[str, Any]) -> str:
    running = bool(data.get("running"))
    lines: List[str] = []
    if running:
        lines.append(f"状态: 运行中（来源: {data.get('source') or '?'}，已运行 {data.get('elapsed_sec', 0)}s）")
    else:
        lines.append("状态: 空闲")
    if data.get("paused"):
        targets = data.get("paused_targets") or []
        names = ", ".join(str(t.get("app_key")) for t in targets if isinstance(t, dict))
        lines.append(f"暂停: 是（已中止当前批次并保留 {len(targets)} 项待恢复: {names}）")
    elif data.get("pause_pending"):
        lines.append("暂停: 正在停止当前批次（等 running=false 后进入已暂停）")
    cur = data.get("current") or {}
    if isinstance(cur, dict) and cur.get("app_key"):
        lines.append(f"当前任务: {cur.get('display_name') or cur.get('app_key')} ({cur.get('script_choice') or '默认'})")
    queue = data.get("queue") or []
    if queue:
        parts = []
        for it in queue:
            if isinstance(it, dict):
                parts.append(f"{it.get('display_name') or it.get('app_key')}[{it.get('state')}]")
        lines.append("队列: " + " -> ".join(parts))
    flags = []
    if data.get("stop_requested"):
        flags.append("已请求停止")
    if data.get("skip_requested"):
        flags.append("已请求跳过当前任务")
    if data.get("auto_run_paused"):
        flags.append("自动补跑已暂停")
    if flags:
        lines.append("标志: " + "、".join(flags))
    lease = data.get("input_lease") or {}
    if isinstance(lease, dict) and lease.get("active"):
        lines.append(f"输入租约: 有效（剩余 {lease.get('remaining_sec', 0)}s）")
    else:
        lines.append("输入租约: 无")
    report = data.get("last_report") or []
    if report:
        lines.append("最近报告(末尾 5 行):")
        lines.extend("  " + str(line) for line in report[-5:])
    return "\n".join(lines)


def _cmd_status(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.status()
    if args.json:
        _dump_json(data)
    else:
        print(_fmt_status(data))
    return 0


def _cmd_tasks(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.tasks()
    if args.json:
        _dump_json(data)
        return 0
    for it in data.get("tasks") or []:
        enabled = "启用" if it.get("enabled") else "未启用"
        choice = it.get("script_choice") or "默认"
        print(f"{it.get('app_key'):24s} {it.get('display_name')} [{enabled}] script={choice}")
    return 0


def _cmd_logs(client: AgentClient, args: argparse.Namespace) -> int:
    cursor = args.cursor
    while True:
        data = client.logs(cursor=cursor, limit=args.limit, q=args.q or "")
        lines = data.get("lines") or []
        if args.json:
            _dump_json(data)
        else:
            for line in lines:
                print(line)
            if not lines and args.follow:
                pass
        cursor = data.get("cursor", cursor or 0)
        if not args.follow:
            break
        time.sleep(max(0.2, float(args.interval)))
    return 0


def _cmd_events(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.events(since=args.since, limit=args.limit, timeout=args.timeout,
                         kinds=[args.kind] if args.kind else None)
    if args.json:
        _dump_json(data)
        return 0
    events = data.get("events") or []
    for ev in events:
        _print_event(ev)
    if not events and args.timeout:
        print("（等待超时，无新事件）")
    return 0


def _cmd_failures(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.failures(days=args.days, limit=args.limit, flow=args.flow or "")
    if args.json:
        _dump_json(data)
        return 0
    summary = data.get("summary") or []
    if summary:
        print("失败汇总:")
        for row in summary:
            print("  " + json.dumps(row, ensure_ascii=False))
    items = data.get("items") or []
    print(f"最近失败记录（{len(items)} 条）:")
    for it in items:
        print(f"  {it.get('time_text')}  flow={it.get('flow_key')} step={it.get('step')} error={str(it.get('error') or '')[:160]}")
    return 0


def _cmd_run(client: AgentClient, args: argparse.Namespace) -> int:
    apps: Optional[List[Dict[str, str]]] = None
    if args.app:
        apps = []
        for spec in args.app:
            raw = str(spec or "").strip()
            if not raw:
                continue
            if ":" in raw:
                app_key, choice = raw.split(":", 1)
            else:
                app_key, choice = raw, ""
            apps.append({"app_key": app_key.strip(), "script_choice": choice.strip()})
    data = client.run(apps=apps, force_rerun=bool(args.force))
    if args.json:
        _dump_json(data)
    else:
        state = data.get("state") or "accepted"
        names = ", ".join(str(a.get("app_key")) for a in data.get("apps") or [])
        print(f"已提交（{state}）: {names}")
    return 0


def _print_simple(data: Dict[str, Any], args: argparse.Namespace, label: str) -> int:
    if args.json:
        _dump_json(data)
    else:
        print(label + ": " + json.dumps({k: v for k, v in data.items() if k != "ok"}, ensure_ascii=False))
    return 0


def _cmd_stop(client: AgentClient, args: argparse.Namespace) -> int:
    return _print_simple(client.stop(), args, "已请求停止")


def _cmd_pause(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.pause()
    if args.json:
        _dump_json(data)
    else:
        targets = data.get("targets") or []
        print(f"已请求暂停（正在安全点中止当前批次，保留 {len(targets)} 项待恢复）；等 status.running=false 后再干预输入")
    return 0


def _cmd_resume(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.resume()
    if args.json:
        _dump_json(data)
    else:
        targets = data.get("targets") or []
        print(f"已请求恢复（{len(targets)} 项，state={data.get('state')}）")
    return 0


def _cmd_skip(client: AgentClient, args: argparse.Namespace) -> int:
    return _print_simple(client.skip(), args, "已请求跳过当前任务")


def _cmd_reload(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.reload(
        force=bool(args.force), wait=True, timeout=float(args.timeout),
    )
    if args.json:
        _dump_json(data)
    else:
        print(
            f"已受控重启：旧 PID {data.get('old_pid')} -> 新 PID {data.get('new_pid')}"
            f"（等待 {data.get('waited_sec', 0)}s，新网关健康）"
        )
    return 0


def _cmd_wait(client: AgentClient, args: argparse.Namespace) -> int:
    deadline = time.time() + max(0.1, float(args.timeout))
    cursor: Optional[int] = None
    target = args.until
    while time.time() < deadline:
        remaining = deadline - time.time()
        chunk = min(25.0, max(0.5, remaining))
        data = client.events(since=cursor, timeout=chunk, kinds=[target])
        events = data.get("events") or []
        for ev in events:
            if args.json:
                print(json.dumps(ev, ensure_ascii=False))
            else:
                _print_event(ev)
            if ev.get("kind") == target:
                return 0
        cursor = data.get("cursor", cursor)
    print(f"等待超时（{args.timeout}s 内未收到 {target} 事件）", file=sys.stderr)
    return 1


def _cmd_shot(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.screenshot(hwnd=args.hwnd)
    if args.json:
        _dump_json(data)
        return 0
    out = Path(args.output) if args.output else None
    if out is None:
        try:
            from ..settings.paths import ARTIFACTS_DIR

            out = Path(ARTIFACTS_DIR) / "agent" / time.strftime("shot_%Y%m%d_%H%M%S.png")
        except Exception:
            out = Path("agent_shot_%d.png" % int(time.time()))
    out.parent.mkdir(parents=True, exist_ok=True)
    raw = base64.b64decode(str(data.get("image_base64") or ""))
    out.write_bytes(raw)
    print(f"已保存截图: {out}  ({data.get('width')}x{data.get('height')}, hwnd={data.get('hwnd')}, region={data.get('region')})")
    return 0


def _cmd_ocr(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.ocr(hwnd=args.hwnd, min_confidence=args.min_confidence)
    if args.json:
        _dump_json(data)
        return 0
    items = data.get("items") or []
    print(f"识别到 {len(items)} 个文本块（hwnd={data.get('hwnd')}）:")
    for it in items:
        center = it.get("center") or [0, 0]
        print(f"  [{it.get('confidence'):.2f}] {it.get('text')}  @({center[0]}, {center[1]})")
    return 0


def _cmd_lease(client: AgentClient, args: argparse.Namespace) -> int:
    return _print_simple(client.acquire_lease(ttl_sec=args.ttl), args, "已获取输入租约")


def _cmd_release(client: AgentClient, args: argparse.Namespace) -> int:
    return _print_simple(client.release_lease(args.lease), args, "已释放输入租约")


def _cmd_click(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.click(args.x, args.y, lease_id=args.lease, hwnd=args.hwnd, clicks=args.clicks)
    return _print_simple(data, args, "已点击")


def _cmd_click_text(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.click_text(args.text, lease_id=args.lease, hwnd=args.hwnd,
                             min_confidence=args.min_confidence, clicks=args.clicks)
    return _print_simple(data, args, "已按文字点击")


def _cmd_key(client: AgentClient, args: argparse.Namespace) -> int:
    data = client.key(args.key, lease_id=args.lease, hwnd=args.hwnd)
    return _print_simple(data, args, "已按键")


def _add_json(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="输出原始 JSON 响应")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="game_auto.agent.cli",
        description="Game Auto 本地 Agent 控制面 CLI（自动读取运行时发现文件）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("status", help="查看运行状态/队列/暂停/租约")
    _add_json(p)
    p.set_defaults(func=_cmd_status)

    p = sub.add_parser("tasks", help="列出任务配置与启用状态")
    _add_json(p)
    p.set_defaults(func=_cmd_tasks)

    p = sub.add_parser("logs", help="查看运行日志（支持增量游标/跟随）")
    p.add_argument("--cursor", type=int, default=None, help="上次返回的 cursor（只取更新的日志）")
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--q", default="", help="子串过滤")
    p.add_argument("--follow", action="store_true", help="持续跟随新日志")
    p.add_argument("--interval", type=float, default=1.0)
    _add_json(p)
    p.set_defaults(func=_cmd_logs)

    p = sub.add_parser("events", help="查询或长轮询事件（since 省略=拿当前游标）")
    p.add_argument("--since", type=int, default=None)
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--timeout", type=float, default=0.0)
    p.add_argument("--kind", default="", help="只看某一类事件")
    _add_json(p)
    p.set_defaults(func=_cmd_events)

    p = sub.add_parser("failures", help="查看最近失败记录")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--flow", default="")
    _add_json(p)
    p.set_defaults(func=_cmd_failures)

    p = sub.add_parser("run", help="启动一条龙批次（不传 --app 则跑已启用的任务）")
    p.add_argument("--app", action="append", default=[], help="app_key[:script_choice]，可重复")
    p.add_argument("--force", action="store_true", help="忽略今日已完成跳过")
    _add_json(p)
    p.set_defaults(func=_cmd_run)

    p = sub.add_parser("stop", help="停止当前批次（等同 GUI 停止，暂停自动补跑）")
    _add_json(p)
    p.set_defaults(func=_cmd_stop)

    p = sub.add_parser("pause", help="暂停：安全点中止当前批次并保留待恢复队列")
    _add_json(p)
    p.set_defaults(func=_cmd_pause)

    p = sub.add_parser("resume", help="恢复上次暂停的队列")
    _add_json(p)
    p.set_defaults(func=_cmd_resume)

    p = sub.add_parser("skip", help="跳过当前正在执行的任务（批次继续跑后面的）")
    _add_json(p)
    p.set_defaults(func=_cmd_skip)

    p = sub.add_parser("reload", help="受控重启 GUI（代码变更生效；自动等新网关并换新 token）")
    p.add_argument("--force", action="store_true", help="运行中/暂停待恢复时先正常停止并等安全点")
    p.add_argument("--timeout", type=float, default=45.0, help="等待新网关就绪秒数（默认 45）")
    _add_json(p)
    p.set_defaults(func=_cmd_reload)

    p = sub.add_parser("wait", help="等待事件（默认等批次结束）")
    p.add_argument("--until", choices=["batch_finished", "task_finished", "attention"],
                   default="batch_finished")
    p.add_argument("--timeout", type=float, default=120.0)
    _add_json(p)
    p.set_defaults(func=_cmd_wait)

    p = sub.add_parser("shot", help="截取目标游戏窗口为 PNG")
    p.add_argument("--hwnd", type=int, default=None)
    p.add_argument("-o", "--output", default=None)
    _add_json(p)
    p.set_defaults(func=_cmd_shot)

    p = sub.add_parser("ocr", help="对目标游戏窗口做 OCR")
    p.add_argument("--hwnd", type=int, default=None)
    p.add_argument("--min-confidence", type=float, default=None)
    _add_json(p)
    p.set_defaults(func=_cmd_ocr)

    p = sub.add_parser("lease", help="申请输入租约（需 agent.allow_input=true）")
    p.add_argument("--ttl", type=int, default=None)
    _add_json(p)
    p.set_defaults(func=_cmd_lease)

    p = sub.add_parser("release", help="释放输入租约")
    p.add_argument("--lease", required=True)
    _add_json(p)
    p.set_defaults(func=_cmd_release)

    p = sub.add_parser("click", help="按屏幕坐标点击（需租约 + 自动化空闲）")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p.add_argument("--lease", required=True)
    p.add_argument("--hwnd", type=int, default=None)
    p.add_argument("--clicks", type=int, default=1)
    _add_json(p)
    p.set_defaults(func=_cmd_click)

    p = sub.add_parser("click-text", help="OCR 找文字并点击其中心（需租约 + 自动化空闲）")
    p.add_argument("text")
    p.add_argument("--lease", required=True)
    p.add_argument("--hwnd", type=int, default=None)
    p.add_argument("--min-confidence", type=float, default=None)
    p.add_argument("--clicks", type=int, default=1)
    _add_json(p)
    p.set_defaults(func=_cmd_click_text)

    p = sub.add_parser("key", help="发扫描码按键（需租约 + 自动化空闲）")
    p.add_argument("key")
    p.add_argument("--lease", required=True)
    p.add_argument("--hwnd", type=int, default=None)
    _add_json(p)
    p.set_defaults(func=_cmd_key)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        client = AgentClient()
    except AgentClientError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    try:
        return int(args.func(client, args))
    except AgentClientError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
