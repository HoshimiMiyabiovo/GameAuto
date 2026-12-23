"""MCP（Model Context Protocol）stdio 服务器：把本地 Agent 网关包装成 AI 工具。

传输：stdin/stdout 按行 JSON-RPC 2.0（MCP stdio 规范）；日志只写 stderr，
stdout 只输出协议消息。每个 tools/call 转发到本地 Agent HTTP 网关（agent.client），
不在本进程持有任何业务状态。stdio 客户端通常不会继承仓库 PYTHONPATH，
启动命令里要自行带上 ``PYTHONPATH=<仓库>/src``（见 docs/agent/README.md）。
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TextIO

from .client import AgentClient, AgentClientError

SERVER_NAME = "game-auto-agent"
SERVER_VERSION = "1.0.0"

_TOOLS_PATH = Path(__file__).with_name("tools.json")

LOGGER = logging.getLogger("GameAutomation.Agent.MCP")


def _load_tools() -> List[Dict[str, Any]]:
    """工具 schema 独立放 tools.json，避免 Python 源码里超长 JSON 行触发 E501。"""
    try:
        data = json.loads(_TOOLS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        LOGGER.warning("[Agent][MCP] 读取 tools.json 失败: %s", exc)
        return []
    return data if isinstance(data, list) else []


TOOLS: List[Dict[str, Any]] = _load_tools()


class _LazyClient:
    """首次工具调用才发现网关：网关未启动时 initialize/tools/list 仍能正常应答。"""

    def __init__(self, factory: Callable[[], AgentClient] = AgentClient):
        self._factory = factory
        self._instance: Optional[AgentClient] = None

    def _get(self) -> AgentClient:
        if self._instance is None:
            self._instance = self._factory()
        return self._instance

    def __getattr__(self, name: str):
        return getattr(self._get(), name)

    def reset(self) -> None:
        """丢弃已发现的网关地址/token；重启换 token 后由下一次调用重新发现。"""
        self._instance = None


def _text_content(data: Any, is_error: bool = False) -> Dict[str, Any]:
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    result: Dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if is_error:
        result["isError"] = True
    return result


def _as_dict(arguments: Any) -> Dict[str, Any]:
    if arguments is None:
        return {}
    if isinstance(arguments, dict):
        return arguments
    raise ValueError("arguments 必须是 JSON 对象")


def _tool_screenshot(args: Dict[str, Any], client) -> Dict[str, Any]:
    hwnd = args.get("hwnd")
    data = client.screenshot(hwnd=int(hwnd) if hwnd is not None else None)
    meta = {k: v for k, v in data.items() if k not in ("ok", "image_base64")}
    content: List[Dict[str, Any]] = [{"type": "text", "text": json.dumps(meta, ensure_ascii=False)}]
    image_b64 = data.get("image_base64")
    if image_b64:
        content.append({"type": "image", "data": image_b64, "mimeType": "image/png"})
    return {"content": content}


def _opt_int(args: Dict[str, Any], key: str) -> Optional[int]:
    value = args.get(key)
    return int(value) if value is not None else None


def _tool_run(args: Dict[str, Any], client) -> Dict[str, Any]:
    apps = args.get("apps")
    return client.run(apps=apps, force_rerun=bool(args.get("force_rerun", False)))


def _tool_reload(args: Dict[str, Any], client) -> Dict[str, Any]:
    return client.reload(
        force=bool(args.get("force", False)),
        wait=True,
        timeout=float(args.get("timeout_sec", 45.0) or 45.0),
    )


def _tool_logs(args: Dict[str, Any], client) -> Dict[str, Any]:
    return client.logs(
        cursor=_opt_int(args, "cursor"),
        limit=int(args.get("limit", 100) or 100),
        q=str(args.get("q") or ""),
    )


def _tool_failures(args: Dict[str, Any], client) -> Dict[str, Any]:
    return client.failures(
        days=int(args.get("days", 7) or 7),
        limit=int(args.get("limit", 20) or 20),
        flow=str(args.get("flow") or ""),
    )


def _tool_events(args: Dict[str, Any], client) -> Dict[str, Any]:
    kinds_raw = args.get("kinds")
    if isinstance(kinds_raw, list):
        kinds = [str(k) for k in kinds_raw]
    elif kinds_raw:
        kinds = [k.strip() for k in str(kinds_raw).split(",") if k.strip()]
    else:
        kinds = None
    return client.events(
        since=_opt_int(args, "since"),
        limit=int(args.get("limit", 100) or 100),
        timeout=float(args.get("timeout", 0) or 0),
        kinds=kinds,
    )


def _tool_ocr(args: Dict[str, Any], client) -> Dict[str, Any]:
    mc = args.get("min_confidence")
    return client.ocr(hwnd=_opt_int(args, "hwnd"), min_confidence=float(mc) if mc is not None else None)


def _tool_acquire_lease(args: Dict[str, Any], client) -> Dict[str, Any]:
    return client.acquire_lease(ttl_sec=_opt_int(args, "ttl_sec"))


def _tool_release_lease(args: Dict[str, Any], client) -> Dict[str, Any]:
    return client.release_lease(str(args.get("lease_id") or ""))


def _tool_click(args: Dict[str, Any], client) -> Dict[str, Any]:
    return client.click(
        float(args["x"]),
        float(args["y"]),
        lease_id=str(args.get("lease_id") or ""),
        hwnd=_opt_int(args, "hwnd"),
        clicks=int(args.get("clicks", 1) or 1),
    )


def _tool_click_text(args: Dict[str, Any], client) -> Dict[str, Any]:
    mc = args.get("min_confidence")
    return client.click_text(
        str(args.get("text") or ""),
        lease_id=str(args.get("lease_id") or ""),
        hwnd=_opt_int(args, "hwnd"),
        min_confidence=float(mc) if mc is not None else None,
        clicks=int(args.get("clicks", 1) or 1),
    )


def _tool_press_key(args: Dict[str, Any], client) -> Dict[str, Any]:
    return client.key(
        str(args.get("key") or ""),
        lease_id=str(args.get("lease_id") or ""),
        hwnd=_opt_int(args, "hwnd"),
    )


TOOL_HANDLERS: Dict[str, Callable[[Dict[str, Any], Any], Any]] = {
    "gameauto_status": lambda args, client: client.status(),
    "gameauto_tasks": lambda args, client: client.tasks(),
    "gameauto_logs": _tool_logs,
    "gameauto_failures": _tool_failures,
    "gameauto_events": _tool_events,
    "gameauto_run": _tool_run,
    "gameauto_stop": lambda args, client: client.stop(),
    "gameauto_pause": lambda args, client: client.pause(),
    "gameauto_resume": lambda args, client: client.resume(),
    "gameauto_skip": lambda args, client: client.skip(),
    "gameauto_reload": _tool_reload,
    "gameauto_screenshot": _tool_screenshot,
    "gameauto_ocr": _tool_ocr,
    "gameauto_acquire_input_lease": _tool_acquire_lease,
    "gameauto_release_input_lease": _tool_release_lease,
    "gameauto_click": _tool_click,
    "gameauto_click_text": _tool_click_text,
    "gameauto_press_key": _tool_press_key,
}


def _rpc_result(msg_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _rpc_error(msg_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle_message(msg: Any, client) -> Optional[Dict[str, Any]]:
    """处理单条 JSON-RPC 消息；通知（无 id）返回 None。"""
    if not isinstance(msg, dict):
        return _rpc_error(None, -32600, "Invalid Request")
    msg_id = msg.get("id")
    method = str(msg.get("method") or "")
    if not method:
        if msg_id is None:
            return None
        return _rpc_error(msg_id, -32600, "Invalid Request")
    if msg_id is None:
        return None  # notifications/initialized、notifications/cancelled 等通知不用回
    if method == "initialize":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        proto = str(params.get("protocolVersion") or "2024-11-05")
        return _rpc_result(msg_id, {
            "protocolVersion": proto,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    if method == "ping":
        return _rpc_result(msg_id, {})
    if method == "tools/list":
        return _rpc_result(msg_id, {"tools": TOOLS})
    if method == "tools/call":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        name = str(params.get("name") or "")
        handler = TOOL_HANDLERS.get(name)
        if handler is None:
            return _rpc_result(msg_id, _text_content(f"未知工具: {name}", is_error=True))
        try:
            args = _as_dict(params.get("arguments"))
            result = handler(args, client)
        except AgentClientError as exc:
            return _rpc_result(msg_id, _text_content(str(exc), is_error=True))
        except (KeyError, TypeError, ValueError) as exc:
            return _rpc_result(msg_id, _text_content(f"工具参数错误: {exc}", is_error=True))
        except Exception as exc:  # noqa: BLE001 - 单个工具失败不能打断 MCP 会话
            LOGGER.debug("[Agent][MCP] 工具 %s 异常: %s", name, exc, exc_info=True)
            return _rpc_result(msg_id, _text_content(f"工具执行异常: {exc}", is_error=True))
        finally:
            if name == "gameauto_reload":
                # reload 后 token/pid 必换；丢掉旧客户端，下一次工具调用重新读发现文件。
                reset = getattr(client, "reset", None)
                if callable(reset):
                    reset()
        if isinstance(result, dict) and "content" in result:
            return _rpc_result(msg_id, result)
        return _rpc_result(msg_id, _text_content(result))
    return _rpc_error(msg_id, -32601, f"Method not found: {method}")


def serve_stdio(client=None, *, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> int:
    """逐行读取 JSON-RPC 请求并写回响应；EOF 返回 0。"""
    conn = client if client is not None else _LazyClient()
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    for raw in in_stream:
        line = str(raw or "").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp: Optional[Dict[str, Any]] = _rpc_error(None, -32700, "Parse error")
        else:
            try:
                resp = handle_message(msg, conn)
            except Exception as exc:  # noqa: BLE001 - 协议循环的最后一道防线
                LOGGER.exception("[Agent][MCP] 处理消息异常")
                resp = _rpc_error(msg.get("id") if isinstance(msg, dict) else None, -32603, f"Internal error: {exc}")
        if resp is not None:
            out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out_stream.flush()
    return 0


def _utf8_stream(stream):
    buffer = getattr(stream, "buffer", None)
    if buffer is None:
        return stream
    return io.TextIOWrapper(buffer, encoding="utf-8", errors="replace", newline="\n")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="game_auto.agent.mcp_server", description="Game Auto MCP stdio server")
    parser.add_argument("--version", action="store_true", help="打印版本后退出")
    args = parser.parse_args(argv)
    if args.version:
        print(f"{SERVER_NAME} {SERVER_VERSION}")
        return 0
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    stdin = _utf8_stream(sys.stdin)
    stdout = _utf8_stream(sys.stdout)
    try:
        return serve_stdio(stdin=stdin, stdout=stdout)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
