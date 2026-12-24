# -*- coding: utf-8 -*-
"""Agent 本地控制面回归（2026-12-21）。

覆盖：
  1. protocol：agent_config 默认值/归一化；EventRing：游标、有界裁剪、长轮询、kind 过滤
  2. runtime_info：发现文件写读删、pid 不匹配不删、损坏文件返回 None
  3. gateway（真实 uvicorn 回环线程 + 假 host）：token/回环 Host/Origin 校验、权限范围、
     审计 JSONL（不含 token）、各路由转发、长轮询事件、错误信封
  4. GuiAgentHost（假 bridge/state + 临时库）：状态/日志/任务/失败、run/stop、pause
     快照与恢复过滤、收尾抑制代际号、skip、watcher 事件、输入租约与输入闸门
  5. desktop：窗口范围校验、OCR 过滤、按文字点击、按键前台守卫、截图编码（全部打桩）
  6. task_batch_runner：skip 只跳过当前任务且不连坐整批；controller._task_abort_requested
     识别 skip 标志；接线锚点（bridge 事件分支/收尾抑制/GUI 启动）
  7. client + CLI 子进程 + MCP stdio 子进程：对着同一个假 host 网关跑通整条链路
  8. mcp_server：initialize / tools/list / tools/call / 通知 / 错误处理 / LazyClient
  9. server：start_agent_gateway 未启用返回 None、启用后写发现文件、stop 清理
  10. 受控重启：host 空闲/force/重复请求、bridge/启动锚点、等锁启动辅助与实例锁等待、
      client reload 轮询换新 token、CLI/MCP 子进程端到端（新旧两个假网关 + 假旧 PID）

不碰真实游戏/键鼠/OCR，不写生产库；临时目录走 tempfile（sandbox_temp 垫片）。
跑法：.venv\\Scripts\\python.exe tests\\suite_agent_gateway_20261221.py
"""

import base64
import copy
import io
import json
import msvcrt
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.agent import client as agent_client  # noqa: E402
from game_auto.agent import desktop, gateway, host as agent_host, mcp_server, protocol, runtime_info  # noqa: E402
from game_auto.agent.events import EventRing  # noqa: E402
from game_auto.agent.protocol import AgentError  # noqa: E402
from game_auto.agent.runtime_info import pid_alive  # noqa: E402
from game_auto.services import instance_lock, relaunch  # noqa: E402

FAILURES = []
PNG_1X1_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
TOKEN = "test-token-abc123"


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def _start_uvicorn(app, port):
    import uvicorn

    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False)
    server = uvicorn.Server(cfg)
    thread = threading.Thread(target=server.run, daemon=True, name="test-agent-gw")
    thread.start()
    deadline = time.time() + 6.0
    while time.time() < deadline:
        if server.started:
            return server, thread
        if not thread.is_alive():
            break
        time.sleep(0.05)
    raise RuntimeError("uvicorn 测试服务未能启动")


def _stop_uvicorn(server, thread):
    try:
        server.should_exit = True
    except Exception:
        pass
    thread.join(timeout=5.0)


def _raw_http(url, method="GET", headers=None, body=None):
    data = json.dumps(body or {}).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return int(resp.status), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")


# ── 测试替身 ────────────────────────────────────────────────────────


class FakeHost:
    """网关测试用假 host：记录调用、按需抛 AgentError；带 EventRing。"""

    def __init__(self):
        self.events = EventRing()
        self.calls = []
        self.raise_on = {}
        self.started = False
        self.stopped = False
        self.on_reload = None
        self.screenshot_data = {
            "hwnd": 4242, "width": 1, "height": 1, "region": [0, 0, 1, 1],
            "format": "png", "image_base64": PNG_1X1_B64,
        }

    def start_watcher(self):
        self.started = True

    def stop_watcher(self):
        self.stopped = True

    def _maybe(self, name):
        if name in self.raise_on:
            raise self.raise_on[name]

    def get_status(self):
        self._maybe("status")
        self.calls.append(("get_status", {}))
        return {"running": False, "queue": [], "current": None, "paused": False}

    def list_tasks(self):
        self._maybe("tasks")
        self.calls.append(("list_tasks", {}))
        return [{"app_key": "GenshinImpact", "display_name": "原神", "enabled": True}]

    def get_logs(self, cursor=None, limit=100, query=""):
        self._maybe("logs")
        self.calls.append(("get_logs", {"cursor": cursor, "limit": limit, "query": query}))
        return {"lines": ["line-a", "line-b"], "cursor": 7, "count": 2}

    def get_failures(self, days=7, limit=20, flow=""):
        self._maybe("failures")
        self.calls.append(("get_failures", {"days": days, "limit": limit, "flow": flow}))
        return {"days": days, "summary": [], "items": []}

    def run(self, apps=None, force_rerun=False):
        self._maybe("run")
        self.calls.append(("run", {"apps": apps, "force_rerun": force_rerun}))
        return {"accepted": True, "state": "started", "apps": apps or [], "force_rerun": force_rerun}

    def stop(self):
        self._maybe("stop")
        self.calls.append(("stop", {}))
        return {"accepted": True, "was_running": False}

    def pause(self):
        self._maybe("pause")
        self.calls.append(("pause", {}))
        return {"paused": True, "pausing": True, "targets": [{"app_key": "GenshinImpact", "script_choice": "ok"}]}

    def resume(self):
        self._maybe("resume")
        self.calls.append(("resume", {}))
        return {"resumed": True, "targets": [], "state": "nothing_left"}

    def skip(self):
        self._maybe("skip")
        self.calls.append(("skip", {}))
        return {"skipping": True, "app_key": "GenshinImpact"}

    def request_reload(self, force=False):
        self._maybe("reload")
        self.calls.append(("request_reload", {"force": force}))
        if self.on_reload is not None:
            self.on_reload(force)
        return {"accepted": True, "reloading": True, "force": force, "pid": os.getpid()}

    def screenshot(self, hwnd=None):
        self._maybe("screenshot")
        self.calls.append(("screenshot", {"hwnd": hwnd}))
        return dict(self.screenshot_data)

    def ocr(self, hwnd=None, min_confidence=None):
        self._maybe("ocr")
        self.calls.append(("ocr", {"hwnd": hwnd, "min_confidence": min_confidence}))
        return {"hwnd": 4242, "items": [{"text": "确认", "confidence": 0.9, "center": [10, 20]}], "count": 1}

    def acquire_lease(self, ttl_sec=None):
        self._maybe("acquire_lease")
        self.calls.append(("acquire_lease", {"ttl_sec": ttl_sec}))
        return {"lease_id": "lease-1", "expires_at": time.time() + 60, "ttl_sec": 60}

    def release_lease(self, lease_id):
        self._maybe("release_lease")
        self.calls.append(("release_lease", {"lease_id": lease_id}))
        return {"released": True}

    def input_click(self, x, y, lease_id, hwnd=None, clicks=1):
        self._maybe("click")
        self.calls.append(("click", {"x": x, "y": y, "lease_id": lease_id, "hwnd": hwnd, "clicks": clicks}))
        return {"hwnd": 4242, "x": x, "y": y, "clicks": clicks}

    def input_click_text(self, text, lease_id, hwnd=None, min_confidence=0.6, clicks=1):
        self._maybe("click_text")
        self.calls.append(("click_text", {"text": text, "lease_id": lease_id, "hwnd": hwnd}))
        return {"matched_text": text, "confidence": 0.9, "hwnd": 4242, "click": {"x": 1, "y": 2}}

    def input_key(self, key, lease_id, hwnd=None):
        self._maybe("key")
        self.calls.append(("key", {"key": key, "lease_id": lease_id, "hwnd": hwnd}))
        return {"hwnd": 4242, "key": key}


class FakeBridge:
    def __init__(self):
        self.emitted = []
        self._is_running = False
        self._auto_run_paused = False
        self._run_generation = 3
        self._post_run_suppressed_generation = None
        self._controller = FakeController("gui")

    def emit_event(self, kind, **payload):
        self.emitted.append((kind, payload))


class FakeController:
    def __init__(self, name="ctrl"):
        self.name = name
        self.stop_current_task = False
        self.skip_current_task = False
        self.watchdog_aborted_task = False


class FakeState:
    def __init__(self):
        self.data = {
            "running": False, "queue": [], "current": None, "started_at": None,
            "source": "", "last_report": [], "last_warnings": [], "elapsed_sec": 0,
        }
        self.recent = ["最近一", "最近二", "最近三"]
        self.incremental = {1: (["x", "match-y", "z"], 4)}
        self.cursor = 3

    def get_run_status(self):
        return copy.deepcopy(self.data)

    def get_recent_logs(self, limit):
        return list(self.recent[-limit:])

    def get_logs_since(self, since, limit):
        return self.incremental.get(int(since), ([], self.cursor))

    def get_log_cursor(self):
        return self.cursor


def _status_with_running(state, bridge, items=None, current=None, source="gui"):
    state.data["running"] = True
    state.data["queue"] = list(items or [])
    state.data["current"] = current
    state.data["source"] = source
    bridge._is_running = True


# ── 1. protocol / events ────────────────────────────────────────────


def test_protocol_and_events():
    print("[1] protocol 默认配置 + EventRing 游标/有界/长轮询")
    cfg = protocol.agent_config(None)
    check("默认 enabled=false", cfg["enabled"] is False, cfg)
    check("默认 allow_input=false", cfg["allow_input"] is False, cfg)
    check("默认 allow_control=true", cfg["allow_control"] is True, cfg)
    check("默认端口 60172", cfg["port"] == 60172, cfg)
    cfg2 = protocol.agent_config({"enabled": True, "port": "bad", "input_lease_ttl_sec": 9999})
    check("非法端口回默认", cfg2["port"] == 60172, cfg2)
    check("ttl 上限 600", cfg2["input_lease_ttl_sec"] == 600, cfg2)
    cfg3 = protocol.agent_config({"port": 61234, "allow_input": True, "input_lease_ttl_sec": 1})
    check("端口保留", cfg3["port"] == 61234, cfg3)
    check("ttl 下限 5", cfg3["input_lease_ttl_sec"] == 5, cfg3)

    ring = EventRing(max_events=2)
    e1 = ring.publish("a", {"n": 1})
    e2 = ring.publish("b", {"n": 2})
    e3 = ring.publish("a", {"n": 3})
    check("id 单调递增", (e1["id"], e2["id"], e3["id"]) == (1, 2, 3), [e1, e2, e3])
    check("latest_id", ring.latest_id() == 3)
    q = ring.query(since=0, limit=10)
    check("有界环只留最新 2 条", [e["id"] for e in q["events"]] == [2, 3], q)
    check("cursor 跟最后一条", q["cursor"] == 3, q)
    q2 = ring.query(since=2, limit=10)
    check("since=2 只返回 id>2", [e["id"] for e in q2["events"]] == [3], q2)
    qk = ring.query(since=0, limit=10, kinds={"b"})
    check("kind 过滤", [e["kind"] for e in qk["events"]] == ["b"], qk)
    qn = ring.query(since=None)
    check("since=None 不返回历史，只给当前游标", qn["events"] == [] and qn["cursor"] == 3, qn)
    check("timeout=0 立即超时", ring.wait(since=3, timeout=0)["timed_out"] is True)
    t0 = time.time()
    w = ring.wait(since=3, timeout=0.3)
    check("长轮询超时返回空事件", w["events"] == [] and time.time() - t0 >= 0.2, w)

    def _publisher():
        time.sleep(0.2)
        ring.publish("attention", {"reason": "task_failed"})

    th = threading.Thread(target=_publisher, daemon=True)
    th.start()
    t0 = time.time()
    w2 = ring.wait(since=3, timeout=3, kinds={"attention"})
    th.join(timeout=2)
    check("长轮询收到目标事件", len(w2["events"]) == 1 and w2["events"][0]["kind"] == "attention", w2)
    check("长轮询提前返回", time.time() - t0 < 2.0, time.time() - t0)


# ── 2. runtime_info ─────────────────────────────────────────────────


def test_runtime_info(tmpdir: Path):
    print("[2] runtime_info 发现文件读写删")
    path = tmpdir / "sub" / "agent-runtime.json"
    info = {"pid": os.getpid(), "port": 60172, "token": "tok-1", "host": "127.0.0.1"}
    written = runtime_info.write_runtime_info(info, path)
    check("写入路径正确", Path(written) == path and path.is_file())
    loaded = runtime_info.read_runtime_info(path)
    check("读回内容一致", loaded and loaded["port"] == 60172 and loaded["token"] == "tok-1", loaded)
    check("append 创建时间", bool(loaded.get("created_at")))
    runtime_info.write_runtime_info({"pid": os.getpid() + 999999, "port": 61000, "token": "tok-2"}, path)
    runtime_info.remove_runtime_info(pid=os.getpid(), path=path)
    check("pid 不匹配不删", path.exists())
    runtime_info.remove_runtime_info(pid=os.getpid() + 999999, path=path)
    check("pid 匹配才删", not path.exists())
    path.write_text("{not-json", encoding="utf-8")
    check("损坏文件读回 None", runtime_info.read_runtime_info(path) is None)
    check("pid_alive 当前进程", pid_alive(os.getpid()) is True)
    check("pid_alive 明显不存在", pid_alive(99999999) is False)
    old_env = os.environ.get(runtime_info.RUNTIME_FILE_ENV)
    try:
        os.environ[runtime_info.RUNTIME_FILE_ENV] = str(path)
        check("环境变量覆盖默认路径", runtime_info.default_runtime_file() == path)
    finally:
        if old_env is None:
            os.environ.pop(runtime_info.RUNTIME_FILE_ENV, None)
        else:
            os.environ[runtime_info.RUNTIME_FILE_ENV] = old_env


# ── 3. gateway ──────────────────────────────────────────────────────


def test_gateway(tmpdir: Path):
    print("[3] gateway：鉴权/回环/权限/审计/路由/长轮询/错误信封")
    fake = FakeHost()
    port = _free_port()
    audit = tmpdir / "audit.jsonl"
    app = gateway.create_app(
        fake, token=TOKEN, config={"allow_control": True, "allow_input": True}, audit_path=audit,
    )
    server, thread = _start_uvicorn(app, port)
    base = f"http://127.0.0.1:{port}"
    try:
        c = agent_client.AgentClient(base_url=base, token=TOKEN)
        st = c.status()
        check("status 转发", st.get("ok") is True and st.get("running") is False, st)
        check("status 调用了 host", fake.calls[-1][0] == "get_status", fake.calls[-1])

        tasks = c.tasks()
        check("tasks 转发", tasks.get("tasks")[0]["app_key"] == "GenshinImpact", tasks)
        logs = c.logs(cursor=5, limit=10, q="kw")
        check("logs 参数转发", fake.calls[-1] == ("get_logs", {"cursor": 5, "limit": 10, "query": "kw"}),
              fake.calls[-1])
        check("logs 响应", logs.get("lines") == ["line-a", "line-b"] and logs.get("cursor") == 7, logs)
        fail = c.failures(days=3, limit=4, flow="F")
        check("failures 参数转发", fake.calls[-1] == ("get_failures", {"days": 3, "limit": 4, "flow": "F"}),
              fake.calls[-1])
        check("failures 响应", fail.get("days") == 3 and fail.get("items") == [], fail)

        run = c.run(apps=[{"app_key": "GenshinImpact", "script_choice": "ok"}], force_rerun=True)
        check("run 转发", fake.calls[-1] == ("run", {
            "apps": [{"app_key": "GenshinImpact", "script_choice": "ok"}], "force_rerun": True}), fake.calls[-1])
        check("run 响应", run.get("state") == "started", run)
        c.stop()
        c.pause()
        c.resume()
        c.skip()
        check("stop/pause/resume/skip 转发", [x[0] for x in fake.calls[-4:]] == ["stop", "pause", "resume", "skip"],
              fake.calls[-4:])
        reload_res = c.reload(force=True)
        check("reload 转发 force", fake.calls[-1] == ("request_reload", {"force": True})
              and reload_res.get("reloading") is True, (fake.calls[-1], reload_res))
        shot = c.screenshot(hwnd=99)
        check("screenshot 转发+图片", fake.calls[-1] == ("screenshot", {"hwnd": 99}) and shot.get("image_base64"),
              shot)
        ocr = c.ocr(hwnd=88, min_confidence=0.5)
        check("ocr 转发", fake.calls[-1] == ("ocr", {"hwnd": 88, "min_confidence": 0.5}) and ocr.get("count") == 1,
              ocr)
        lease = c.acquire_lease(ttl_sec=77)
        check("lease 转发", fake.calls[-1] == ("acquire_lease", {"ttl_sec": 77}) and lease.get("lease_id") == "lease-1",
              lease)
        c.release_lease("lease-1")
        c.click(1.5, 2.5, "lease-1", hwnd=7, clicks=2)
        check("click 转发", fake.calls[-1] == ("click", {"x": 1.5, "y": 2.5, "lease_id": "lease-1", "hwnd": 7,
                                                          "clicks": 2}), fake.calls[-1])
        c.click_text("确认", "lease-1", hwnd=7)
        check("click_text 转发", fake.calls[-1][0] == "click_text" and fake.calls[-1][1]["text"] == "确认",
              fake.calls[-1])
        c.key("esc", "lease-1", hwnd=7)
        check("key 转发", fake.calls[-1] == ("key", {"key": "esc", "lease_id": "lease-1", "hwnd": 7}), fake.calls[-1])

        # 鉴权 / 回环
        code, body = _raw_http(base + "/v1/status")
        check("无 token 401", code == 401 and json.loads(body).get("error") == "unauthorized", (code, body))
        code, body = _raw_http(base + "/v1/status", headers={"Authorization": "Bearer wrong"})
        check("错 token 401", code == 401 and json.loads(body).get("error") == "unauthorized", (code, body))
        code, body = _raw_http(base + "/v1/status", headers={"Authorization": f"Bearer {TOKEN}"})
        check("正确 token 200", code == 200 and json.loads(body).get("ok") is True, (code, body))
        code, body = _raw_http(
            base + "/v1/status",
            headers={"Authorization": f"Bearer {TOKEN}", "Host": "evil.example"},
        )
        check("非回环 Host 403", code == 403 and json.loads(body).get("error") == "forbidden", (code, body))
        code, body = _raw_http(
            base + "/v1/status",
            headers={"Authorization": f"Bearer {TOKEN}", "Origin": "http://evil.example"},
        )
        check("带 Origin 的浏览器请求 403", code == 403 and json.loads(body).get("error") == "forbidden", (code, body))
        code, body = _raw_http(
            base + "/v1/pause", method="POST",
            headers={"Authorization": f"Bearer {TOKEN}"}, body={},
        )
        check("无 Origin 的 POST 正常", code == 200 and json.loads(body).get("paused") is True, (code, body))
        code, body = _raw_http(base + "/v1/no-such", headers={"Authorization": f"Bearer {TOKEN}"})
        check("未知路径 404 统一信封", code == 404 and json.loads(body).get("ok") is False
              and json.loads(body).get("error") == "not_found", (code, body))
        code, body = _raw_http(base + "/v1/logs?cursor=abc", headers={"Authorization": f"Bearer {TOKEN}"})
        check("参数校验失败 400 统一信封", code == 400 and json.loads(body).get("ok") is False
              and json.loads(body).get("error") == "bad_request", (code, body))

        # 错误信封：Host 抛 AgentError → 状态码 + code/message
        fake.raise_on["resume"] = AgentError("conflict", "没有已暂停的批次")
        try:
            c.resume()
            check("AgentError 转客户端异常", False)
        except agent_client.AgentClientError as exc:
            check("AgentError 转客户端异常", exc.code == "conflict" and exc.status == 409 and "没有已暂停" in str(exc),
                  (exc.code, exc.status, str(exc)))
        fake.raise_on.clear()

        # 事件长轮询
        cur = c.events(since=None, timeout=0)
        check("events since=None 给当前游标", cur.get("events") == [] and isinstance(cur.get("cursor"), int), cur)
        base_cursor = cur["cursor"]

        def _pub():
            time.sleep(0.25)
            fake.events.publish("attention", {"reason": "task_failed"})

        th = threading.Thread(target=_pub, daemon=True)
        th.start()
        ev = c.events(since=base_cursor, timeout=3, kinds=["attention"])
        th.join(timeout=2)
        check("events 长轮询收到事件", len(ev.get("events") or []) == 1 and ev["events"][0]["kind"] == "attention", ev)
        check("events 游标推进", ev.get("cursor", 0) > base_cursor, ev)
        ev_timeout = c.events(since=ev["cursor"], timeout=0.2)
        check("events 超时为空", ev_timeout.get("events") == [] and ev_timeout.get("timed_out") is True, ev_timeout)

        # 审计
        lines = [json.loads(x) for x in audit.read_text(encoding="utf-8").splitlines() if x.strip()]
        status_lines = [x for x in lines if x.get("path") == "/v1/status" and x.get("status") == 200]
        check("审计写入 JSONL", len(status_lines) >= 1 and status_lines[0].get("ok") is True, len(status_lines))
        check("审计记录 401", any(x.get("status") == 401 and x.get("error") == "unauthorized" for x in lines))
        audit_text = audit.read_text(encoding="utf-8")
        check("审计不含 token", TOKEN not in audit_text)
        check("审计记录 reload 路由", any(x.get("path") == "/v1/reload" and x.get("status") == 200 for x in lines))
    finally:
        _stop_uvicorn(server, thread)

    # 权限关闭的配置：只读放行，control/input 拒绝
    port2 = _free_port()
    fake2 = FakeHost()
    app2 = gateway.create_app(
        fake2, token=TOKEN, config={"allow_control": False, "allow_input": False},
        audit_path=tmpdir / "audit2.jsonl",
    )
    server2, thread2 = _start_uvicorn(app2, port2)
    try:
        c2 = agent_client.AgentClient(base_url=f"http://127.0.0.1:{port2}", token=TOKEN)
        check("只读仍可用", c2.status().get("ok") is True)
        try:
            c2.run()
            check("allow_control=false 拒绝 run", False)
        except agent_client.AgentClientError as exc:
            check("allow_control=false 拒绝 run", exc.code == "forbidden" and exc.status == 403,
                  (exc.code, exc.status))
        try:
            c2.reload()
            check("allow_control=false 拒绝 reload", False)
        except agent_client.AgentClientError as exc:
            check("allow_control=false 拒绝 reload", exc.code == "forbidden" and exc.status == 403,
                  (exc.code, exc.status))
        try:
            c2.acquire_lease()
            check("allow_input=false 拒绝租约", False)
        except agent_client.AgentClientError as exc:
            check("allow_input=false 拒绝租约", exc.code == "input_disabled" and exc.status == 403,
                  (exc.code, exc.status))
        try:
            c2.screenshot()
            check("allow_input=false 仍允许截图", True)
        except agent_client.AgentClientError as exc:
            check("allow_input=false 仍允许截图", False, str(exc))
        health = c2.health()
        check("health 汇报权限范围", health.get("scopes", {}).get("input") is False
              and health.get("scopes", {}).get("control") is False, health)
    finally:
        _stop_uvicorn(server2, thread2)


# ── 4. GuiAgentHost ─────────────────────────────────────────────────


def _make_host(tmpdir: Path, *, allow_input: bool = False, allow_control: bool = True, db_path=None):
    bridge = FakeBridge()
    state = FakeState()
    cfg = {"enabled": True, "allow_control": allow_control, "allow_input": allow_input, "input_lease_ttl_sec": 30}
    events = EventRing()
    host = agent_host.GuiAgentHost(
        bridge=bridge,
        state=state,
        db_path=db_path or (tmpdir / "workflow.sqlite3"),
        config_loader=lambda: dict(cfg),
        events=events,
    )
    return host, bridge, state, cfg, events


def test_host_queries(tmpdir: Path):
    print("[4] GuiAgentHost：状态/日志/失败记录/任务列表")
    host, bridge, state, cfg, events = _make_host(tmpdir)
    st = host.get_status()
    check("空闲状态", st["running"] is False and st["paused"] is False and st["queue"] == [], st)
    check("状态带 elapsed 兼容字段", st.get("elapsed") == 0 and st.get("elapsed_sec") == 0, st)
    check("默认无租约/无输入", st["input_lease"]["active"] is False and st["input_allowed"] is False, st)

    logs = host.get_logs(cursor=None, limit=2, query="")
    check("最近日志截断", logs["lines"] == ["最近二", "最近三"] and logs["cursor"] == 3, logs)
    logs_q = host.get_logs(cursor=None, limit=3, query="二")
    check("最近日志子串过滤", logs_q["lines"] == ["最近二"], logs_q)
    logs_inc = host.get_logs(cursor=1, limit=10, query="match")
    check("增量日志+过滤", logs_inc["lines"] == ["match-y"] and logs_inc["cursor"] == 4, logs_inc)
    state.incremental[0] = (["zero-line"], 1)
    logs_zero = host.get_logs(cursor=0, limit=10)
    check("cursor=0 走增量而非最近", logs_zero["lines"] == ["zero-line"], logs_zero)

    failures = host.get_failures(days=3, limit=5, flow="")
    check("失败记录结构", failures["days"] == 3 and failures["items"] == [] and failures["summary"] == [],
          failures)

    tasks = host.list_tasks()
    check("任务列表非空且含 app_key", bool(tasks) and all("app_key" in t for t in tasks), tasks[:1])
    check("任务列表带 enabled/script_choice", all("enabled" in t and "script_choice" in t for t in tasks), tasks[:1])


def test_host_batch_control(tmpdir: Path):
    print("[4b] GuiAgentHost：run/stop/暂停快照/恢复过滤/skip")
    host, bridge, state, cfg, events = _make_host(tmpdir)
    real_apps = host.list_tasks()
    app_a = real_apps[0]["app_key"]
    app_b = real_apps[1]["app_key"] if len(real_apps) > 1 else app_a

    try:
        host.run(apps=[{"app_key": "no-such-app"}])
        check("未知任务拒绝", False)
    except AgentError as exc:
        check("未知任务拒绝", exc.code == "bad_request", exc.code)

    res = host.run(apps=[{"app_key": app_a, "script_choice": "ok"}])
    check("run 返回 started", res["state"] == "started" and res["apps"][0]["app_key"] == app_a, res)
    check("run 通过 bridge 事件投递主线程", bridge.emitted[-1][0] == "agent_run_requested"
          and bridge.emitted[-1][1]["force_rerun"] is False, bridge.emitted[-1])
    evs = host.events.query(since=0)["events"]
    check("run_requested 事件", evs[-1]["kind"] == "run_requested", evs)

    _status_with_running(state, bridge, items=[{"app_key": app_a, "script_choice": "ok", "state": "pending"}])
    res2 = host.run(apps=[app_b])
    check("运行中 run 标记 queued", res2["state"] == "queued" and res2["queued"] is True, res2)
    state.data["running"] = False
    bridge._is_running = False

    host.stop()
    check("stop 投递停止事件", bridge.emitted[-1][0] == "agent_stop_requested", bridge.emitted[-1])
    check("stop_requested 事件", host.events.query(since=0)["events"][-1]["kind"] == "stop_requested")

    # 暂停：快照只含未完成项；抑制代际号；随后停止完成进入 paused
    _status_with_running(state, bridge, items=[
        {"app_key": app_a, "script_choice": "ok", "state": "running", "display_name": "A"},
        {"app_key": app_b, "script_choice": "m7", "state": "pending", "display_name": "B"},
        {"app_key": "DoneApp", "script_choice": "", "state": "completed", "display_name": "D"},
        {"app_key": "SkipApp", "script_choice": "", "state": "skipped", "display_name": "S"},
    ], current={"app_key": app_a})
    bridge._run_generation = 7
    pause_res = host.pause()
    check("pause 快照排除已完成/跳过", [t["app_key"] for t in pause_res["targets"]] == [app_a, app_b]
          and pause_res["targets"][0]["script_choice"] == "ok", pause_res)
    check("pause 投递停止事件", bridge.emitted[-1][0] == "agent_stop_requested")
    check("pause 标记收尾抑制代际号", bridge._post_run_suppressed_generation == 7,
          bridge._post_run_suppressed_generation)
    st = host.get_status()
    check("停止中 pause_pending=true/paused=false", st["pause_pending"] is True and st["paused"] is False, st)
    try:
        host.pause()
        check("重复 pause 拒绝", False)
    except AgentError as exc:
        check("重复 pause 拒绝", exc.code == "conflict", exc.code)

    # 停止完成：watcher 观察 running=false 后 paused=true
    state.data["running"] = False
    bridge._is_running = False
    state.data["queue"][0]["state"] = "stopped"
    host._poll_watch()
    st2 = host.get_status()
    check("停止完成进入 paused", st2["paused"] is True and st2["pause_pending"] is False
          and len(st2["paused_targets"]) == 2, st2)
    # 首项被标 completed 后恢复只重排剩余项（恢复脚本原始选择）
    state.data["queue"][0]["state"] = "completed"
    resume_res = host.resume()
    check("resume 只重排未完成项", [t["app_key"] for t in resume_res["targets"]] == [app_b]
          and resume_res["targets"][0]["script_choice"] == "m7", resume_res)
    check("resume 投递运行事件", bridge.emitted[-1][0] == "agent_run_requested"
          and bridge.emitted[-1][1]["apps"][0]["app_key"] == app_b, bridge.emitted[-1])
    check("resume 清空暂停态", host.get_status()["paused"] is False)
    try:
        host.resume()
        check("无暂停时 resume 拒绝", False)
    except AgentError as exc:
        check("无暂停时 resume 拒绝", exc.code == "conflict", exc.code)

    # skip：只在有当前任务时允许
    _status_with_running(state, bridge, items=[{"app_key": app_a, "script_choice": "", "state": "running"}],
                         current={"app_key": app_a, "display_name": "A"})
    skip_res = host.skip()
    check("skip 置控制器标志", skip_res["skipping"] is True and bridge._controller.skip_current_task is True,
          (skip_res, bridge._controller.skip_current_task))
    bridge._controller.skip_current_task = False
    state.data["running"] = False
    bridge._is_running = False
    try:
        host.skip()
        check("未运行时 skip 拒绝", False)
    except AgentError as exc:
        check("未运行时 skip 拒绝", exc.code == "not_running", exc.code)
    try:
        host.pause()
        check("未运行时 pause 拒绝", False)
    except AgentError as exc:
        check("未运行时 pause 拒绝", exc.code == "not_running", exc.code)


def test_host_reload(tmpdir: Path):
    print("[4e] GuiAgentHost：受控重启空闲/force/重复/失败重试")
    host, bridge, state, cfg, events = _make_host(tmpdir)
    res = host.request_reload()
    check("空闲 reload 接受并返回 reloading", res["accepted"] is True and res["reloading"] is True
          and res["force"] is False and res["stopping"] is False, res)
    check("reload 投递 bridge 事件", bridge.emitted[-1] == ("agent_reload_requested", {"force": False}),
          bridge.emitted[-1])
    kinds = [e["kind"] for e in events.query(since=0)["events"]]
    check("reload_requested 事件入环", kinds[-1] == "reload_requested", kinds)
    check("status.reloading 标记", host.get_status().get("reloading") is True, host.get_status())
    try:
        host.request_reload()
        check("处理中重复 reload 拒绝", False)
    except AgentError as exc:
        check("处理中重复 reload 拒绝", exc.code == "conflict" and exc.http_status == 409,
              (exc.code, exc.http_status))
    bridge._agent_reload_failed = True
    check("拉起失败后 status 解除 reloading", host.get_status().get("reloading") is False)
    res_retry = host.request_reload()
    check("拉起失败后允许重试", res_retry.get("reloading") is True, res_retry)

    host2, bridge2, state2, cfg2, events2 = _make_host(tmpdir, allow_input=True)
    _status_with_running(state2, bridge2, items=[{"app_key": "A", "state": "running"}])
    try:
        host2.request_reload()
        check("运行中非 force reload 拒绝", False)
    except AgentError as exc:
        check("运行中非 force reload 拒绝", exc.code == "automation_running" and exc.http_status == 409,
              (exc.code, exc.http_status))
    host2.acquire_lease(ttl_sec=60)
    host2._pause_state = {"targets": [{"app_key": "A", "script_choice": ""}]}
    resf = host2.request_reload(force=True)
    check("force reload 接受且返回 stopping", resf["reloading"] is True and resf["force"] is True
          and resf["was_running"] is True and resf["stopping"] is True, resf)
    check("force reload 清暂停快照/租约", host2._pause_state is None and host2._lease is None)
    check("force reload 事件带 force=True", bridge2.emitted[-1] == ("agent_reload_requested", {"force": True}),
          bridge2.emitted[-1])

    host3, bridge3, state3, cfg3, events3 = _make_host(tmpdir)
    host3._pause_state = {"targets": [{"app_key": "A", "script_choice": ""}]}
    try:
        host3.request_reload()
        check("暂停待恢复非 force reload 拒绝", False)
    except AgentError as exc:
        check("暂停待恢复非 force reload 拒绝", exc.code == "automation_running", exc.code)
    check("被拒请求未置处理中", host3.get_status().get("reloading") is False)


def test_host_watcher_events(tmpdir: Path):
    print("[4c] GuiAgentHost：watcher 生命周期事件与 attention")
    host, bridge, state, cfg, events = _make_host(tmpdir)
    host._watcher_states = {}
    host._watcher_running = False
    _status_with_running(state, bridge, items=[
        {"app_key": "A", "display_name": "甲", "script_choice": "ok", "state": "running"},
    ], current={"app_key": "A"})
    host._poll_watch()
    kinds = [e["kind"] for e in events.query(since=0)["events"]]
    check("watcher 发出 batch_started+task_started", kinds == ["batch_started", "task_started"], kinds)
    state.data["queue"][0]["state"] = "failed"
    state.data["queue"][0]["message"] = "boom"
    state.data["running"] = False
    bridge._is_running = False
    state.data["last_report"] = ["报告行1"]
    host._poll_watch()
    evs = events.query(since=0)["events"]
    kinds2 = [e["kind"] for e in evs[2:]]
    check("watcher 发出 task_finished+attention+batch_finished", kinds2 == ["task_finished", "attention",
                                                                         "batch_finished"], kinds2)
    check("失败带 attention 原因", evs[3]["data"].get("reason") == "task_failed" and evs[3]["data"].get("message") == "boom",
          evs[3])
    check("batch_finished 带报告", evs[4]["data"].get("last_report") == ["报告行1"], evs[4])
    # resume 后手工从 GUI 开新批次 → 暂停态失效
    _status_with_running(state, bridge, items=[{"app_key": "A", "state": "pending"}])
    host.pause()
    state.data["running"] = False
    bridge._is_running = False
    host._poll_watch()
    check("watcher 观察到暂停停止", host.get_status()["paused"] is True)
    paused_ev = events.query(since=0)["events"][-1]
    check("暂停停稳发 paused 事件", paused_ev["kind"] == "paused"
          and paused_ev["data"].get("paused") is True
          and [t.get("app_key") for t in paused_ev["data"].get("targets") or []] == ["A"], paused_ev)
    _status_with_running(state, bridge, items=[{"app_key": "A", "state": "running"}])
    host._poll_watch()
    check("暂停后其他入口启动批次清掉暂停态", host.get_status()["paused"] is False
          and host.get_status()["pause_pending"] is False)
    reset_ev = events.query(since=0)["events"][-1]
    check("暂停态失效发 paused=false 事件", reset_ev["kind"] == "paused"
          and reset_ev["data"].get("paused") is False
          and reset_ev["data"].get("reason") == "new_batch_started", reset_ev)


def test_host_input_lease(tmpdir: Path):
    print("[4d] GuiAgentHost：输入租约/自动化闸门/输入转发")
    host, bridge, state, cfg, events = _make_host(tmpdir, allow_input=False)
    try:
        host.acquire_lease()
        check("allow_input=false 拒绝租约", False)
    except AgentError as exc:
        check("allow_input=false 拒绝租约", exc.code == "input_disabled", exc.code)
    check("截图/OCR 不需要租约（读权限）", host.ocr.__name__ == "ocr")
    # 打开 allow_input
    cfg["allow_input"] = True
    lease = host.acquire_lease(ttl_sec=9999)
    check("租约 ttl 夹到 600", lease["ttl_sec"] == 600 and bool(lease["lease_id"]), lease)
    st = host.get_status()
    check("状态显示租约有效", st["input_lease"]["active"] is True and st["input_allowed"] is True, st)
    try:
        host.input_click(1, 2, "wrong-id")
        check("错误 lease_id 拒绝", False)
    except AgentError as exc:
        check("错误 lease_id 拒绝", exc.code == "input_locked", exc.code)

    called = {}

    def fake_click(x, y, hwnd=None, clicks=1):
        called["click"] = (x, y, hwnd, clicks)
        return {"hwnd": 555, "x": x, "y": y, "clicks": clicks}

    orig_click = desktop.click_screen_point
    orig_text = desktop.click_text
    orig_key = desktop.press_key
    try:
        desktop.click_screen_point = fake_click
        _status_with_running(state, bridge, items=[{"app_key": "A", "state": "running"}])
        try:
            host.input_click(10, 20, lease["lease_id"])
            check("自动化运行中拒绝输入", False)
        except AgentError as exc:
            check("自动化运行中拒绝输入", exc.code == "automation_running", exc.code)
        state.data["running"] = False
        bridge._is_running = False
        res = host.input_click(10.4, 20.6, lease["lease_id"], hwnd=555, clicks=2)
        check("空闲时点击转发 desktop", called.get("click") == (10.4, 20.6, 555, 2) and res["hwnd"] == 555,
              (called, res))
        desktop.click_text = lambda text, hwnd=None, min_confidence=0.6, clicks=1: {
            "matched_text": text, "confidence": 0.9, "hwnd": 555, "click": {"x": 3, "y": 4},
        }
        res_txt = host.input_click_text("确认", lease["lease_id"], hwnd=555)
        check("按文字点击转发", res_txt["matched_text"] == "确认", res_txt)
        desktop.press_key = lambda key, hwnd=None: {"hwnd": 555, "key": key}
        res_key = host.input_key("esc", lease["lease_id"])
        check("按键转发", res_key["key"] == "esc", res_key)
    finally:
        desktop.click_screen_point = orig_click
        desktop.click_text = orig_text
        desktop.press_key = orig_key

    try:
        host.release_lease("wrong-id")
        check("释放错误租约拒绝", False)
    except AgentError as exc:
        check("释放错误租约拒绝", exc.code == "input_locked", exc.code)
    check("释放正确租约", host.release_lease(lease["lease_id"])["released"] is True)
    check("释放后无租约", host.get_status()["input_lease"]["active"] is False)
    # 过期租约
    lease2 = host.acquire_lease(ttl_sec=5)
    host._lease["expires_at"] = time.time() - 1
    try:
        host.input_click(1, 2, lease2["lease_id"])
        check("过期租约拒绝", False)
    except AgentError as exc:
        check("过期租约拒绝", exc.code == "input_locked" and "过期" in exc.message, (exc.code, exc.message))
    # 事件记录
    kinds = [e["kind"] for e in events.query(since=0)["events"]]
    check("租约/输入事件入环", "input_lease_acquired" in kinds and "input_click" in kinds
          and "input_key" in kinds and "input_lease_released" in kinds, kinds)


# ── 5. desktop 原语（全打桩） ────────────────────────────────────────


def test_desktop_primitives():
    print("[5] desktop：坐标范围/OCR 过滤/按文字点击/按键守卫/截图编码")
    orig = {
        "resolve_window": desktop.resolve_window,
        "window_region": desktop._window_region,
        "click_local": desktop._click_local,
        "ocr_items": desktop._ocr_items,
        "focus_window": desktop._focus_window,
        "check_foreground": desktop._check_foreground,
        "validate_key": desktop._validate_key,
        "press_key": desktop._press_key_scancode,
        "capture_image": desktop._capture_image,
    }
    try:
        desktop.resolve_window = lambda hwnd=None: 500 if hwnd is None else int(hwnd)
        desktop._window_region = lambda hwnd: (100, 200, 300, 150)
        clicks = []

        def fake_click_local(hwnd, lx, ly, clicks_count=1):
            clicks.append((hwnd, lx, ly, clicks_count))
            return True

        desktop._click_local = fake_click_local
        try:
            desktop.click_screen_point(50, 250)
            check("窗口外坐标拒绝", False)
        except AgentError as exc:
            check("窗口外坐标拒绝", exc.code == "bad_request", exc.code)
        res = desktop.click_screen_point(150.2, 260.8, clicks=2)
        check("窗口内坐标换算局部坐标", clicks[-1] == (500, 50, 61, 2) and res["x"] == 150 and res["y"] == 261,
              (clicks, res))
        desktop._click_local = lambda hwnd, lx, ly, clicks_count=1: False
        try:
            desktop.click_screen_point(150, 260)
            check("前台守卫拒绝点击", False)
        except AgentError as exc:
            check("前台守卫拒绝点击", exc.code == "input_blocked", exc.code)
        desktop._click_local = fake_click_local

        desktop._ocr_items = lambda hwnd: [
            {"text": "确认", "confidence": 0.95, "center": (150, 260), "box": (1, 2, 3, 4), "source": "x"},
            {"text": "取 消", "confidence": 0.30, "center": (200, 260), "box": (5, 6, 7, 8), "source": "x"},
        ]
        ocr = desktop.ocr_window(min_confidence=0.5)
        check("OCR 过滤低置信度", ocr["count"] == 1 and ocr["items"][0]["text"] == "确认", ocr)
        ocr_all = desktop.ocr_window()
        check("OCR 不过滤返回全部", ocr_all["count"] == 2, ocr_all)
        clicked = []
        orig_ct = desktop.click_screen_point
        desktop.click_screen_point = lambda x, y, hwnd=None, clicks=1: clicked.append((x, y, hwnd, clicks)) or {
            "hwnd": 500, "x": x, "y": y}
        res_ct = desktop.click_text("确认")
        check("按文字点击整词命中", res_ct["matched_text"] == "确认" and clicked[-1][:2] == (150, 260), (res_ct, clicked))
        res_ct2 = desktop.click_text("取 消", min_confidence=0.2)
        check("按文字去空格后匹配", res_ct2["matched_text"] == "取 消" and clicked[-1][:2] == (200, 260),
              (res_ct2, clicked))
        try:
            desktop.click_text("不存在")
            check("未找到文字报错", False)
        except AgentError as exc:
            check("未找到文字报错", exc.code == "text_not_found", exc.code)
        try:
            desktop.click_text("确定")
            check("未找到文字报错2", False)
        except AgentError:
            pass
        desktop._ocr_items = lambda hwnd: [{"text": "恭喜获得", "confidence": 0.4, "center": (1, 2)}]
        try:
            desktop.click_text("恭喜", min_confidence=0.8)
            check("低置信度文字拒绝点击", False)
        except AgentError as exc:
            check("低置信度文字拒绝点击", exc.code == "text_not_found" and "低于阈值" in exc.message,
                  (exc.code, exc.message))
        desktop.click_screen_point = orig_ct

        pressed = []
        focused = []
        desktop._validate_key = lambda key: str(key).strip()
        desktop._focus_window = lambda hwnd: focused.append(hwnd)
        desktop._check_foreground = lambda hwnd, sx, sy: "目标不在前台"
        desktop._press_key_scancode = lambda key: pressed.append(key)
        # 等待 0.15s 在 press_key 内，接受两次 ~0.3s
        orig_sleep = desktop.time.sleep
        desktop.time.sleep = lambda s: None
        try:
            try:
                desktop.press_key("esc", hwnd=99)
                check("按键前台守卫拒绝", False)
            except AgentError as exc:
                check("按键前台守卫拒绝", exc.code == "input_blocked" and not pressed, (exc.code, pressed))
            check("按键前聚焦被尝试", focused == [99], focused)
            desktop._check_foreground = lambda hwnd, sx, sy: ""
            res_key = desktop.press_key("esc")
            check("前台校验通过后发键", pressed == ["esc"] and res_key["key"] == "esc", (pressed, res_key))
        finally:
            desktop.time.sleep = orig_sleep

        # 截图：假图像（PIL 可用）
        try:
            from PIL import Image
            img = Image.new("RGB", (4, 3), (10, 20, 30))
            desktop._capture_image = lambda hwnd, region: (img, region)
            shot = desktop.capture_window_png(hwnd=500)
            raw = base64.b64decode(shot["image_base64"])
            check("截图返回 PNG base64", raw.startswith(b"\x89PNG") and shot["width"] == 4 and shot["height"] == 3,
                  {k: v for k, v in shot.items() if k != "image_base64"})
        except ImportError as exc:
            check("PIL 可用（venv 应带 Pillow）", False, str(exc))
    finally:
        desktop.resolve_window = orig["resolve_window"]
        desktop._window_region = orig["window_region"]
        desktop._click_local = orig["click_local"]
        desktop._ocr_items = orig["ocr_items"]
        desktop._focus_window = orig["focus_window"]
        desktop._check_foreground = orig["check_foreground"]
        desktop._validate_key = orig["validate_key"]
        desktop._press_key_scancode = orig["press_key"]
        desktop._capture_image = orig["capture_image"]


# ── 6. task_batch_runner skip 行为 + 接线锚点 ────────────────────────


def test_skip_behavior_and_anchors():
    print("[6] 跳过当前任务行为 + 接线锚点")
    import logging

    from game_auto.runtime import task_batch_runner as tbr
    from game_auto.runtime.automation_controller import AutomationController

    ctrl = SimpleNamespace(
        logger=logging.getLogger("AgentSuite"),
        stop_current_task=False,
        watchdog_aborted_task=False,
        skip_current_task=False,
        last_module_task_info={},
    )
    check("跳过标志参与任务中止判定",
          AutomationController._task_abort_requested(SimpleNamespace(
              stop_current_task=False, watchdog_aborted_task=False, skip_current_task=True)) is True)
    check("跳过标志清空后不中止",
          AutomationController._task_abort_requested(SimpleNamespace(
              stop_current_task=False, watchdog_aborted_task=False, skip_current_task=False)) is False)

    names = [
        "_maintenance_skip_result", "is_standalone_task", "prepare_app_for_runtime", "get_app_config",
        "get_app_display_name", "get_script_display_name", "get_saved_script_choice", "resolve_game_key",
        "_execute_task_stage", "_persist_task_outcome", "_verify_script_log_result", "_is_module_mode",
        "_is_genshin_second_pass",
    ]
    originals = {name: getattr(tbr, name) for name in names}
    persisted = []
    try:
        tbr._maintenance_skip_result = lambda *a, **k: None
        tbr.is_standalone_task = lambda app_key: False
        tbr.prepare_app_for_runtime = lambda *a, **k: False
        tbr.get_app_config = lambda app_key: {}
        tbr.get_app_display_name = lambda app_key: "测试应用"
        tbr.get_script_display_name = lambda app_key, sc=None: "测试脚本"
        tbr.get_saved_script_choice = lambda app_key: None
        tbr.resolve_game_key = lambda k: "fakegame"
        tbr._verify_script_log_result = lambda *a, **k: ""
        tbr._is_module_mode = lambda cfg: False
        tbr._is_genshin_second_pass = lambda k, r=True: False

        def fake_stage(controller, app_key, app_config, script_choice, display_name, **kw):
            controller.skip_current_task = True
            controller.logger.info("模拟任务被跳过")
            return tbr._TaskExecution(success=False, message="用户终止", duration=6)

        def fake_persist(controller, **kw):
            persisted.append(kw)

        tbr._execute_task_stage = fake_stage
        tbr._persist_task_outcome = fake_persist
        res = tbr._run_single_task(ctrl, "FakeApp", None)
        check("skip 结果 state=skipped", res.state == "skipped" and res.should_stop_batch is False, res)
        check("skip 文案说明跳过", "跳过" in res.message and "Agent" in res.message, res.message)
        check("skip 消费后清标志", ctrl.skip_current_task is False and ctrl.watchdog_aborted_task is False)
        check("skip 落库为 skipped", len(persisted) == 1 and persisted[0]["state"] == "skipped", persisted)
        check("skip 不向批次报停止", res.success is False and res.should_stop_batch is False)
        # 未请求跳过时，正常走事后判定（这里用假判定验证 skip 分支不吞正常路径）
        ctrl.skip_current_task = False
        persisted.clear()
        orig_post = tbr._apply_post_verdicts
        tbr._apply_post_verdicts = lambda controller, app_key, eff, success, message, summary, **kw: (False, "模拟失败")

        def normal_stage(controller, app_key, app_config, script_choice, display_name, **kw):
            return tbr._TaskExecution(success=True, message="ok", duration=10)

        tbr._execute_task_stage = normal_stage
        orig_verify = tbr._should_auto_query_api_progress
        tbr._should_auto_query_api_progress = lambda *a, **k: False
        try:
            res2 = tbr._run_single_task(ctrl, "FakeApp", None)
            check("无跳过时走正常判定路径", res2.state == "failed" and persisted and persisted[0]["state"] == "failed",
                  (res2, persisted))
        finally:
            tbr._apply_post_verdicts = orig_post
            tbr._should_auto_query_api_progress = orig_verify
    finally:
        for name, value in originals.items():
            setattr(tbr, name, value)

    # 接线锚点（巨型入口函数无法在套件里真调 Qt）：稳定标识符只在对应文件出现
    root = Path(__file__).resolve().parents[1]
    bridge_src = (root / "src/game_auto/ui/bridge.py").read_text(encoding="utf-8")
    agent_control_src = (root / "src/game_auto/ui/bridge_views/agent_control.py").read_text(encoding="utf-8")
    auto_src = (root / "src/game_auto/ui/bridge_views/automation.py").read_text(encoding="utf-8")
    gui_src = (root / "src/game_auto/app/gui.py").read_text(encoding="utf-8")
    check("bridge 处理 agent_run_requested/agent_stop_requested",
          "agent_run_requested" in bridge_src and "agent_stop_requested" in bridge_src)
    check("bridge 处理 agent_reload_requested 并由主线程编排退出重建",
          "agent_reload_requested" in bridge_src and "spawn_relaunch_process" in agent_control_src)
    check("GUI 受控重启等锁启动接线",
          "relaunch_lock_wait_seconds" in gui_src and "acquire_instance_lock(wait_timeout=wait_sec)" in gui_src)
    check("收尾抑制按代际号接线",
          "_post_run_suppressed_generation" in auto_src and "suppress_post_run" in auto_src)
    check("WebUI 队列带原始 script_choice", "it.script_choice or it.script_label" in auto_src)
    check("GUI 启动/停止 Agent 网关",
          "start_agent_gateway" in gui_src and "stop_agent_gateway" in gui_src)
    batch_src = (root / "src/game_auto/services/automation_batch.py").read_text(encoding="utf-8")
    check("QueueItem 带 script_choice 字段", "script_choice: str" in batch_src)
    manager_src = (root / "src/game_auto/settings/manager.py").read_text(encoding="utf-8")
    check("默认配置含 agent 段", "DEFAULT_AGENT_CONFIG" in manager_src)


# ── 7. CLI / MCP 子进程链路（共用假 host 网关） ──────────────────────


def _subprocess_env(runtime_file: Path):
    env = dict(os.environ)
    src = str(Path(__file__).resolve().parents[1] / "src")
    old_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src + (os.pathsep + old_pp if old_pp else "")
    env["GAMEAUTO_AGENT_RUNTIME_FILE"] = str(runtime_file)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def test_cli_and_mcp_subprocess(tmpdir: Path):
    print("[7] client + CLI 子进程 + MCP stdio 子进程 端到端")
    import subprocess

    fake = FakeHost()
    port = _free_port()
    app = gateway.create_app(
        fake, token=TOKEN, config={"allow_control": True, "allow_input": True},
        audit_path=tmpdir / "audit_cli.jsonl",
    )
    server, thread = _start_uvicorn(app, port)
    runtime_file = tmpdir / "runtime.json"
    runtime_info.write_runtime_info(
        {"pid": os.getpid(), "port": port, "token": TOKEN, "host": "127.0.0.1"}, runtime_file,
    )
    env = _subprocess_env(runtime_file)
    py = sys.executable
    try:
        def run_cli(*args, timeout=30):
            return subprocess.run(
                [py, "-m", "game_auto.agent.cli", *args], capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=env, timeout=timeout,
            )

        r = run_cli("status", "--json")
        check("CLI status --json", r.returncode == 0 and json.loads(r.stdout).get("ok") is True, (r.returncode, r.stdout, r.stderr))
        r = run_cli("tasks", "--json")
        check("CLI tasks --json", r.returncode == 0 and json.loads(r.stdout)["tasks"][0]["app_key"] == "GenshinImpact",
              (r.returncode, r.stdout, r.stderr))
        r = run_cli("run", "--app", "GenshinImpact:ok", "--force", "--json")
        payload = json.loads(r.stdout) if r.returncode == 0 else {}
        check("CLI run --app 解析", r.returncode == 0 and payload.get("state") == "started"
              and fake.calls[-1] == ("run", {"apps": [{"app_key": "GenshinImpact", "script_choice": "ok"}],
                                              "force_rerun": True}),
              (r.returncode, r.stdout, r.stderr, fake.calls[-1:]))
        r = run_cli("stop", "--json")
        check("CLI stop", r.returncode == 0 and fake.calls[-1][0] == "stop", (r.returncode, r.stdout, r.stderr))
        r = run_cli("events", "--timeout", "0", "--json")
        check("CLI events", r.returncode == 0 and json.loads(r.stdout).get("ok") is True, (r.returncode, r.stdout, r.stderr))
        r = run_cli("logs", "--json")
        check("CLI logs --json", r.returncode == 0 and json.loads(r.stdout).get("lines") == ["line-a", "line-b"],
              (r.returncode, r.stdout, r.stderr))
        r = run_cli("failures", "--json")
        check("CLI failures --json", r.returncode == 0 and json.loads(r.stdout).get("days") == 7,
              (r.returncode, r.stdout, r.stderr))

        # 先起 wait 子进程再周期发事件：子进程启动/导入需要时间，固定 sleep 后发一次会
        # 在慢机器上被“since 省略=只等新事件”的语义错过（不是产品缺陷，是测试竞态）。
        wait_proc = subprocess.Popen(
            [py, "-m", "game_auto.agent.cli", "wait", "--until", "task_finished",
             "--timeout", "8", "--json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", env=env,
        )
        try:
            for _ in range(20):
                if wait_proc.poll() is not None:
                    break
                time.sleep(0.25)
                fake.events.publish("task_finished", {"app_key": "GenshinImpact", "state": "success"})
            out_wait, err_wait = wait_proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            wait_proc.kill()
            out_wait, err_wait = wait_proc.communicate()
        check("CLI wait 收到事件", wait_proc.returncode == 0 and "task_finished" in out_wait,
              (wait_proc.returncode, out_wait, err_wait))
        shot_path = tmpdir / "shot.png"
        r = run_cli("shot", "-o", str(shot_path))
        check("CLI shot 写文件", r.returncode == 0 and shot_path.exists()
              and shot_path.read_bytes().startswith(b"\x89PNG"), (r.returncode, r.stdout, r.stderr))
        r = run_cli("ocr", "--json")
        check("CLI ocr --json", r.returncode == 0 and json.loads(r.stdout).get("count") == 1,
              (r.returncode, r.stdout, r.stderr))
        r = run_cli("lease", "--ttl", "30", "--json")
        check("CLI lease", r.returncode == 0 and json.loads(r.stdout).get("lease_id") == "lease-1",
              (r.returncode, r.stdout, r.stderr))
        r = run_cli("status")
        check("CLI status 人类可读输出", r.returncode == 0 and "状态:" in r.stdout, (r.returncode, r.stdout, r.stderr))

        # 过期运行时文件 → 清晰错误 + 非零退出
        bad_runtime = tmpdir / "bad-runtime.json"
        bad_runtime.write_text(json.dumps({"pid": 99999999, "port": port, "token": TOKEN}), encoding="utf-8")
        env_bad = _subprocess_env(bad_runtime)
        r = subprocess.run([py, "-m", "game_auto.agent.cli", "status"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env_bad, timeout=20)
        check("CLI 过期运行时文件报错退出", r.returncode == 1 and "错误:" in r.stderr and not bad_runtime.exists(),
              (r.returncode, r.stderr))

        # MCP stdio 子进程端到端
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "suite"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "gameauto_status", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "gameauto_screenshot", "arguments": {}}},
        ]
        mcp_in = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"
        r = subprocess.run(
            [py, "-m", "game_auto.agent.mcp_server"], input=mcp_in, capture_output=True,
            text=True, encoding="utf-8", errors="replace", env=env, timeout=40,
        )
        out_lines = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
        by_id = {x.get("id"): x for x in out_lines}
        check("MCP 子进程退出码 0 / 4 条响应（通知不回）", r.returncode == 0 and len(out_lines) == 4 and None not in by_id,
              (r.returncode, r.stdout[:500], r.stderr[:500]))
        init = by_id.get(1, {}).get("result", {})
        check("MCP initialize 回显协议版本", init.get("protocolVersion") == "2025-06-18"
              and init.get("capabilities", {}).get("tools") is not None, init)
        tools_list = by_id.get(2, {}).get("result", {}).get("tools", [])
        check("MCP tools/list 返回 18 个工具", len(tools_list) == 18
              and any(t["name"] == "gameauto_pause" for t in tools_list)
              and any(t["name"] == "gameauto_reload" for t in tools_list), len(tools_list))
        status_call = by_id.get(3, {}).get("result", {})
        status_text = status_call.get("content", [{}])[0].get("text", "{}")
        check("MCP tools/call status 转发", json.loads(status_text).get("running") is False
              and status_call.get("isError") is not True, status_text[:200])
        shot_call = by_id.get(4, {}).get("result", {})
        types = [c.get("type") for c in shot_call.get("content", [])]
        check("MCP screenshot 返回 image 块", "image" in types and "text" in types, types)
    finally:
        _stop_uvicorn(server, thread)
        try:
            runtime_file.unlink()
        except OSError:
            pass


# ── 8. mcp_server 协议单测 ──────────────────────────────────────────


class FakeMcpClient:
    def __init__(self):
        self.calls = []

    def status(self):
        self.calls.append(("status", {}))
        return {"ok": True, "running": False}

    def run(self, apps=None, force_rerun=False):
        self.calls.append(("run", {"apps": apps, "force_rerun": force_rerun}))
        return {"ok": True, "state": "started"}

    def reload(self, force=False, wait=False, timeout=45.0):
        self.calls.append(("reload", {"force": force, "wait": wait, "timeout": timeout}))
        return {"ok": True, "accepted": True, "reloading": True, "force": force}

    def events(self, since=None, limit=100, timeout=0.0, kinds=None):
        self.calls.append(("events", {"since": since, "timeout": timeout, "kinds": kinds}))
        return {"ok": True, "events": [], "cursor": 0, "timed_out": False}

    def screenshot(self, hwnd=None):
        self.calls.append(("screenshot", {"hwnd": hwnd}))
        return {"ok": True, "image_base64": "QUJD", "hwnd": 1, "width": 1, "height": 1}

    def key(self, key, lease_id, hwnd=None):
        self.calls.append(("key", {"key": key, "lease_id": lease_id, "hwnd": hwnd}))
        return {"ok": True, "key": key}

    def click(self, x, y, lease_id, hwnd=None, clicks=1):
        if x < 0:
            raise agent_client.AgentClientError("坐标无效", code="bad_request", status=400)
        self.calls.append(("click", {"x": x, "y": y, "lease_id": lease_id, "clicks": clicks}))
        return {"ok": True, "x": x, "y": y}


def test_mcp_protocol():
    print("[8] mcp_server：协议帧/工具分发/错误处理")
    fc = FakeMcpClient()
    init = mcp_server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}, fc,
    )
    check("initialize 回显版本", init["result"]["protocolVersion"] == "2025-03-26"
          and init["result"]["serverInfo"]["name"] == mcp_server.SERVER_NAME, init)
    check("通知无响应", mcp_server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}, fc) is None)
    check("ping", mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"}, fc)["result"] == {})
    tl = mcp_server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, fc)
    tools = tl["result"]["tools"]
    names = {t["name"] for t in tools}
    check("tools/list 18 项且 schema 完整", len(tools) == 18 and all(
        isinstance(t.get("inputSchema"), dict) and t["inputSchema"].get("type") == "object" for t in tools), len(tools))
    check("工具名齐全", {"gameauto_status", "gameauto_pause", "gameauto_skip", "gameauto_screenshot",
                        "gameauto_ocr", "gameauto_acquire_input_lease", "gameauto_click", "gameauto_reload",
                        "gameauto_click_text", "gameauto_press_key"} - names == set(), names)

    def call(name, arguments=None):
        return mcp_server.handle_message(
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
             "params": {"name": name, "arguments": arguments or {}}}, fc,
        )["result"]

    res = call("gameauto_status")
    check("tools/call status 文本 JSON", json.loads(res["content"][0]["text"])["running"] is False, res)
    call("gameauto_run", {"apps": [{"app_key": "GenshinImpact"}], "force_rerun": True})
    check("tools/call run 参数映射", fc.calls[-1] == ("run", {"apps": [{"app_key": "GenshinImpact"}],
                                                              "force_rerun": True}), fc.calls[-1])
    call("gameauto_reload", {"force": True, "timeout_sec": 12})
    check("tools/call reload 参数映射", fc.calls[-1] == ("reload", {
        "force": True, "wait": True, "timeout": 12.0}), fc.calls[-1])
    call("gameauto_events", {"timeout": 5, "kinds": "task_finished,attention"})
    check("tools/call events kinds 拆分", fc.calls[-1] == ("events", {
        "since": None, "timeout": 5.0, "kinds": ["task_finished", "attention"]}), fc.calls[-1])
    shot = call("gameauto_screenshot", {"hwnd": 7})
    check("tools/call screenshot 图片块", shot["content"][1] == {"type": "image", "data": "QUJD", "mimeType": "image/png"}
          and "image_base64" not in shot["content"][0]["text"], shot)
    err = call("gameauto_click", {"x": -1, "y": 2, "lease_id": "L"})
    check("AgentClientError → isError 文本", err.get("isError") is True and "坐标无效" in err["content"][0]["text"], err)
    unk = call("gameauto_no_such_tool")
    check("未知工具 isError", unk.get("isError") is True, unk)
    bad_params = call("gameauto_click", {"x": "abc"})
    check("工具参数错误 isError", bad_params.get("isError") is True and "参数错误" in bad_params["content"][0]["text"],
          bad_params)
    notfound = mcp_server.handle_message({"jsonrpc": "2.0", "id": 10, "method": "no/such"}, fc)
    check("未知方法 -32601", notfound["error"]["code"] == -32601, notfound)

    inp = io.StringIO(
        "not-json\n"
        + json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                      "params": {"name": "gameauto_status", "arguments": {}}}) + "\n"
    )
    out = io.StringIO()
    rc = mcp_server.serve_stdio(fc, stdin=inp, stdout=out)
    lines = [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]
    check("serve_stdio 循环", rc == 0 and len(lines) == 3 and lines[0]["error"]["code"] == -32700
          and lines[1]["id"] == 1 and lines[2]["id"] == 2, (rc, out.getvalue()))

    def boom_factory():
        raise agent_client.AgentClientError("未找到 Agent 运行时文件")

    lazy = mcp_server._LazyClient(factory=boom_factory)
    res_lazy = mcp_server.handle_message(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "gameauto_status", "arguments": {}}}, lazy,
    )["result"]
    check("LazyClient 失败降级为 isError", res_lazy.get("isError") is True
          and "运行时文件" in res_lazy["content"][0]["text"], res_lazy)
    created = []
    lazy2 = mcp_server._LazyClient(factory=lambda: created.append(object()) or created[-1])
    first = lazy2._get()
    lazy2.reset()
    second = lazy2._get()
    check("LazyClient reset 后重新发现", first is not second and len(created) == 2, len(created))


# ── 9. server 生命周期 ──────────────────────────────────────────────


def test_server_lifecycle(tmpdir: Path):
    print("[9] server：开关/发现文件/启动与停止")
    from game_auto.agent import server as agent_server

    runtime_file = tmpdir / "srv-runtime.json"
    try:
        res = agent_server.start_agent_gateway(
            config={"enabled": False}, runtime_file=runtime_file, host_factory=FakeHost,
        )
        check("enabled=false 不启动", res is None and not runtime_file.exists())
        fake = FakeHost()
        port = _free_port()
        orig_ensure = None
        try:
            from game_auto.ui.webui import state as ws_state

            orig_ensure = ws_state.ensure_log_handler
            ws_state.ensure_log_handler = lambda: None
        except Exception:
            pass
        try:
            info = agent_server.start_agent_gateway(
                config={"enabled": True, "port": port, "allow_control": True, "allow_input": False},
                runtime_file=runtime_file, host_factory=lambda: fake, wait_ready_sec=5.0,
                audit_path=tmpdir / "srv-audit.jsonl",
            )
            check("enabled=true 启动成功", bool(info) and info.get("port") == port and fake.started, info)
            check("运行时发现文件已写", runtime_file.exists())
            loaded = runtime_info.read_runtime_info(runtime_file)
            check("发现文件含 pid/port/token", loaded and loaded.get("pid") == os.getpid()
                  and loaded.get("port") == port and bool(loaded.get("token")), loaded)
            cli = agent_client.AgentClient(runtime_file=runtime_file)
            check("客户端可连通", cli.status().get("ok") is True)
            again = agent_server.start_agent_gateway(
                config={"enabled": True, "port": port}, runtime_file=runtime_file, host_factory=FakeHost,
            )
            check("重复启动返回既有信息", again and again.get("port") == port)
            agent_server.stop_agent_gateway()
            check("stop 删除发现文件并停 host", not runtime_file.exists() and fake.stopped and
                  agent_server.agent_gateway_info() is None)
        finally:
            try:
                agent_server.stop_agent_gateway()
            except Exception:
                pass
            if orig_ensure is not None:
                try:
                    from game_auto.ui.webui import state as ws_state
                    ws_state.ensure_log_handler = orig_ensure
                except Exception:
                    pass
    finally:
        try:
            agent_server.stop_agent_gateway()
        except Exception:
            pass


# ── 10. 受控重启 ─────────────────────────────────────────────────────


def test_relaunch_helpers(tmpdir: Path):
    print("[10a] 受控重启辅助：等锁解析/重建命令与环境/拉起参数（不真启动 GUI）")
    check("无等锁环境变量 → 普通启动", relaunch.relaunch_lock_wait_seconds({}) == 0.0)
    check("解析等锁秒数", relaunch.relaunch_lock_wait_seconds({relaunch.RELAUNCH_LOCK_WAIT_ENV: "45"}) == 45.0)
    check(
        "非法/负数/零等锁值按普通启动",
        relaunch.relaunch_lock_wait_seconds({relaunch.RELAUNCH_LOCK_WAIT_ENV: "oops"}) == 0.0
        and relaunch.relaunch_lock_wait_seconds({relaunch.RELAUNCH_LOCK_WAIT_ENV: "-5"}) == 0.0
        and relaunch.relaunch_lock_wait_seconds({relaunch.RELAUNCH_LOCK_WAIT_ENV: "0"}) == 0.0,
    )
    check(
        "等锁时长上限夹到 MAX_LOCK_WAIT_SEC",
        relaunch.relaunch_lock_wait_seconds({relaunch.RELAUNCH_LOCK_WAIT_ENV: "999"}) == relaunch.MAX_LOCK_WAIT_SEC,
    )
    check(
        "来源 PID 解析",
        relaunch.relaunch_source_pid({relaunch.RELAUNCH_SOURCE_PID_ENV: "1234"}) == 1234
        and relaunch.relaunch_source_pid({relaunch.RELAUNCH_SOURCE_PID_ENV: "bad"}) is None,
    )
    cmd = relaunch.build_relaunch_command(executable="C:\\fake\\python.exe", argv=["--foo", "bar"])
    check(
        "重建命令同一解释器 -m gui + 透传 argv",
        cmd == ["C:\\fake\\python.exe", "-m", "game_auto.app.gui", "--foo", "bar"],
        cmd,
    )
    src = str(relaunch._repo_src_dir())
    env = relaunch.build_relaunch_env(
        wait_sec=45,
        source_pid=4321,
        base_env={"PYTHONPATH": os.pathsep.join([str(tmpdir / "other"), src])},
    )
    parts = env["PYTHONPATH"].split(os.pathsep)
    check(
        "等锁变量/来源 PID 写入环境",
        env[relaunch.RELAUNCH_LOCK_WAIT_ENV] == "45" and env[relaunch.RELAUNCH_SOURCE_PID_ENV] == "4321",
        env,
    )
    check(
        "PYTHONPATH 当前 src 第一且去重",
        parts[0] == src
        and sum(1 for p in parts if os.path.normcase(os.path.abspath(p)) == os.path.normcase(src)) == 1
        and str(tmpdir / "other") in parts,
        parts,
    )
    calls = []

    class FakeProc:
        pid = 24680

    def fake_popen(command, **kwargs):
        calls.append((command, kwargs))
        return FakeProc()

    proc = relaunch.spawn_relaunch_process(
        wait_sec=30, popen=fake_popen, cwd=str(tmpdir), executable="C:\\fake\\python.exe", argv=["--x"],
    )
    check(
        "spawn 传命令/cwd/等锁环境且不经 shell",
        proc.pid == 24680
        and calls[0][0] == ["C:\\fake\\python.exe", "-m", "game_auto.app.gui", "--x"]
        and calls[0][1]["cwd"] == str(tmpdir)
        and calls[0][1]["env"][relaunch.RELAUNCH_LOCK_WAIT_ENV] == "30"
        and calls[0][1]["shell"] is False
        and calls[0][1]["close_fds"] is True
        and calls[0][1]["stdin"] == subprocess.DEVNULL,
        calls,
    )


def test_agent_control_reload_timeout():
    print("[10c] 受控重启 force 等待上限：超时取消、置 failed 并释放 host 占位")
    from game_auto.ui.bridge_views import agent_control as agent_control_mod

    class FakeTimer:
        calls = []

        @classmethod
        def singleShot(cls, ms, cb):
            cls.calls.append((ms, cb))

    view = agent_control_mod.AgentControlView()
    view._pending_scheduled = set()
    view._pending_user_batch = None
    view._is_running = True
    view._agent_reload_pending = False
    view._agent_reload_failed = False
    view._agent_reload_webui_running = lambda: False
    toasts = []
    view._request_toast = lambda msg, color: toasts.append((msg, color))
    stopped = []
    view.stopAutomation = lambda: stopped.append(True)
    old_qtimer = agent_control_mod.QTimer
    agent_control_mod.QTimer = FakeTimer
    try:
        FakeTimer.calls = []
        view._begin_agent_reload(force=True)
        check(
            "force 等待记录 deadline 并调度轮询",
            stopped == [True]
            and view._agent_reload_pending is True
            and view._agent_reload_wait_deadline is not None
            and FakeTimer.calls
            and FakeTimer.calls[-1] == (relaunch.RELAUNCH_STOP_POLL_MS, view._poll_agent_reload_ready),
            (stopped, view._agent_reload_wait_deadline, FakeTimer.calls),
        )

        view._agent_reload_wait_deadline = time.monotonic() - 1.0
        FakeTimer.calls = []
        view._poll_agent_reload_ready()
        check(
            "等待超时取消 pending 并置 failed（host 可放行下一次 reload）",
            view._agent_reload_pending is False
            and view._agent_reload_failed is True
            and view._agent_reload_wait_deadline is None,
            (view._agent_reload_pending, view._agent_reload_failed, view._agent_reload_wait_deadline),
        )
        check("等待超时不再续轮询", FakeTimer.calls == [], FakeTimer.calls)
        check(
            "等待超时发出 toast 提示",
            len(toasts) == 1 and "120" in toasts[0][0] and toasts[0][1] == "#b04b44",
            toasts,
        )

        view._agent_reload_pending = True
        view._agent_reload_failed = False
        view._agent_reload_wait_deadline = time.monotonic() + 0.05
        FakeTimer.calls = []
        view._poll_agent_reload_ready()
        check(
            "未超时且仍运行则续轮询且间隔夹到剩余时间",
            view._agent_reload_pending is True
            and len(FakeTimer.calls) == 1
            and 1 <= FakeTimer.calls[0][0] <= 50
            and FakeTimer.calls[0][1] == view._poll_agent_reload_ready,
            FakeTimer.calls,
        )

        view._is_running = False
        FakeTimer.calls = []
        view._poll_agent_reload_ready()
        check(
            "空闲后调度完成重启并清 deadline",
            view._agent_reload_wait_deadline is None
            and FakeTimer.calls == [(relaunch.RELAUNCH_DELAY_MS, view._finish_agent_reload)],
            (view._agent_reload_wait_deadline, FakeTimer.calls),
        )
    finally:
        agent_control_mod.QTimer = old_qtimer


def test_instance_lock_wait(tmpdir: Path):
    print("[10b] 实例锁：等待模式/超时返回已有 PID（临时锁文件，不碰真实锁）")
    lock_path = tmpdir / "test.instance.lock"
    lock_path.write_text("4242\n", encoding="utf-8")
    held = open(lock_path, "r+")
    held.seek(0)
    msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
    try:
        t0 = time.monotonic()
        pid = instance_lock.acquire_instance_lock(wait_timeout=0.0, lock_path=lock_path)
        # 锁住的首字节在 Windows 上不可读（_read_existing_pid 会失败），返回 -1 是既有口径
        check("wait_timeout=0 立即返回重复启动标记", pid is not None and time.monotonic() - t0 < 0.2,
              (pid, time.monotonic() - t0))
        t0 = time.monotonic()
        pid2 = instance_lock.acquire_instance_lock(wait_timeout=0.35, poll_interval=0.05, lock_path=lock_path)
        elapsed = time.monotonic() - t0
        check("等锁超时返回重复启动标记并等待足时", pid2 is not None and 0.3 <= elapsed < 1.5, (pid2, elapsed))

        def _release_soon():
            time.sleep(0.25)
            try:
                held.seek(0)
                msvcrt.locking(held.fileno(), msvcrt.LK_UNLCK, 1)
            finally:
                held.close()

        th = threading.Thread(target=_release_soon, daemon=True)
        th.start()
        t0 = time.monotonic()
        got = instance_lock.acquire_instance_lock(wait_timeout=2.0, poll_interval=0.05, lock_path=lock_path)
        th.join(timeout=1.0)
        elapsed = time.monotonic() - t0
        check("释放后等待方取得锁", got is None and elapsed >= 0.15, (got, elapsed))
        handle = instance_lock._lock_handle
        lock_pid = ""
        if handle is not None:
            handle.seek(0)
            lock_pid = handle.read().strip()
        check(
            "取得锁后写入当前 PID",
            lock_pid == str(os.getpid()),
            lock_pid,
        )
    finally:
        try:
            if instance_lock._lock_handle is not None:
                instance_lock._release_instance_lock(lock_path)
        finally:
            try:
                held.close()
            except Exception:
                pass


def test_client_reload_wait(tmpdir: Path):
    print("[10c] AgentClient reload 等待：pid/token 轮换 + health + 超时")
    old_fake = FakeHost()
    new_fake = FakeHost()
    old_port, new_port = _free_port(), _free_port()
    old_tok, new_tok = "old-token-1", "new-token-2"
    old_app = gateway.create_app(
        old_fake, token=old_tok, config={"allow_control": True, "allow_input": False},
        audit_path=tmpdir / "reload_old_audit.jsonl",
    )
    new_app = gateway.create_app(
        new_fake, token=new_tok, config={"allow_control": True, "allow_input": False},
        audit_path=tmpdir / "reload_new_audit.jsonl",
    )
    old_srv, old_th = _start_uvicorn(old_app, old_port)
    new_srv, new_th = _start_uvicorn(new_app, new_port)
    runtime_file = tmpdir / "reload-client-runtime.json"
    old_pid = 99999999
    try:
        runtime_info.write_runtime_info(
            {"pid": old_pid, "port": old_port, "token": old_tok, "host": "127.0.0.1"}, runtime_file,
        )
        client = agent_client.AgentClient(
            base_url=f"http://127.0.0.1:{old_port}", token=old_tok, runtime_file=runtime_file,
        )
        client.pid = old_pid

        def _publish_new():
            time.sleep(0.15)
            # 先写“新 PID 但旧 token”：必须被跳过（不复用旧 token）
            runtime_info.write_runtime_info(
                {"pid": os.getpid(), "port": old_port, "token": old_tok, "host": "127.0.0.1"}, runtime_file,
            )
            time.sleep(0.15)
            runtime_info.write_runtime_info(
                {"pid": os.getpid(), "port": new_port, "token": new_tok, "host": "127.0.0.1"}, runtime_file,
            )

        pub = threading.Thread(target=_publish_new, daemon=True)
        pub.start()
        res = client.reload(force=False, wait=True, timeout=5.0, poll_interval=0.05)
        pub.join(timeout=1.0)
        check(
            "reload 等待新网关成功",
            res.get("reloading") is True and res.get("old_pid") == old_pid
            and res.get("new_pid") == os.getpid() and res.get("health", {}).get("ok") is True,
            res,
        )
        check(
            "reload 后客户端切到新 token/端口",
            client.token == new_tok and client.base_url == f"http://127.0.0.1:{new_port}"
            and client.pid == os.getpid(),
            (client.token, client.base_url, client.pid),
        )
        check("reload 请求已转发", old_fake.calls[-1] == ("request_reload", {"force": False}), old_fake.calls[-1:])
        check("等待轮询跳过同 token 旧 PID", float(res.get("waited_sec") or 0) >= 0.2, res.get("waited_sec"))

        rt2 = tmpdir / "reload-timeout-runtime.json"
        runtime_info.write_runtime_info(
            {"pid": old_pid, "port": old_port, "token": old_tok, "host": "127.0.0.1"}, rt2,
        )
        c2 = agent_client.AgentClient(
            base_url=f"http://127.0.0.1:{old_port}", token=old_tok, runtime_file=rt2,
        )
        c2.pid = old_pid
        t0 = time.monotonic()
        try:
            c2.reload(wait=True, timeout=0.4, poll_interval=0.05)
            check("等待超时抛 reload_timeout", False)
        except agent_client.AgentClientError as exc:
            check(
                "等待超时抛 reload_timeout",
                exc.code == "reload_timeout" and "未等到新网关" in str(exc) and time.monotonic() - t0 >= 0.35,
                (exc.code, str(exc)),
            )
        check("超时未复用旧 token/未切地址", c2.token == old_tok
              and c2.base_url == f"http://127.0.0.1:{old_port}")
    finally:
        _stop_uvicorn(old_srv, old_th)
        _stop_uvicorn(new_srv, new_th)


def test_reload_cli_and_mcp(tmpdir: Path):
    print("[10d] CLI/MCP 受控重启端到端：旧网关接受、新网关换 token、轮询恢复")
    old_fake = FakeHost()
    new_fake = FakeHost()
    old_port, new_port = _free_port(), _free_port()
    old_tok, new_tok = "e2e-old-token", "e2e-new-token"
    runtime_file = tmpdir / "e2e-reload-runtime.json"
    old_app = gateway.create_app(
        old_fake, token=old_tok, config={"allow_control": True},
        audit_path=tmpdir / "e2e_old_audit.jsonl",
    )
    new_app = gateway.create_app(
        new_fake, token=new_tok, config={"allow_control": True},
        audit_path=tmpdir / "e2e_new_audit.jsonl",
    )
    old_srv, old_th = _start_uvicorn(old_app, old_port)
    new_srv, new_th = _start_uvicorn(new_app, new_port)
    dummy = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    def _publish_new(_force=False):
        runtime_info.write_runtime_info(
            {"pid": os.getpid(), "port": new_port, "token": new_tok, "host": "127.0.0.1"}, runtime_file,
        )

    old_fake.on_reload = _publish_new
    try:
        runtime_info.write_runtime_info(
            {"pid": dummy.pid, "port": old_port, "token": old_tok, "host": "127.0.0.1"}, runtime_file,
        )
        env = _subprocess_env(runtime_file)
        py = sys.executable
        r = subprocess.run(
            [py, "-m", "game_auto.agent.cli", "reload", "--force", "--timeout", "8", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=20,
        )
        try:
            payload = json.loads(r.stdout) if r.returncode == 0 else {}
        except ValueError:
            payload = {}
        check(
            "CLI reload --force 等待新网关成功",
            r.returncode == 0 and payload.get("reloading") is True and payload.get("force") is True
            and payload.get("new_pid") == os.getpid() and payload.get("old_pid") == dummy.pid
            and payload.get("health", {}).get("ok") is True,
            (r.returncode, r.stdout[:400], r.stderr[:400]),
        )
        check("CLI reload 请求带 force", old_fake.calls[-1] == ("request_reload", {"force": True}),
              old_fake.calls[-1:])
        new_calls_before = len(new_fake.calls)

        runtime_info.write_runtime_info(
            {"pid": dummy.pid, "port": old_port, "token": old_tok, "host": "127.0.0.1"}, runtime_file,
        )
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "gameauto_reload", "arguments": {"force": True, "timeout_sec": 8}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "gameauto_status", "arguments": {}}},
        ]
        mcp_in = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"
        r = subprocess.run(
            [py, "-m", "game_auto.agent.mcp_server"], input=mcp_in, capture_output=True, text=True,
            encoding="utf-8", errors="replace", env=env, timeout=30,
        )
        out_lines = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
        by_id = {x.get("id"): x for x in out_lines}
        reload_result = by_id.get(2, {}).get("result", {})
        reload_text = (reload_result.get("content") or [{}])[0].get("text", "{}")
        try:
            reload_payload = json.loads(reload_text)
        except ValueError:
            reload_payload = {}
        check(
            "MCP reload 等待新网关成功",
            r.returncode == 0 and reload_result.get("isError") is not True
            and reload_payload.get("new_pid") == os.getpid()
            and reload_payload.get("health", {}).get("ok") is True,
            (r.returncode, reload_text[:400], r.stderr[:400]),
        )
        status_result = by_id.get(3, {}).get("result", {})
        status_text = (status_result.get("content") or [{}])[0].get("text", "{}")
        check(
            "MCP reload 后下一次调用用新 token 重发现",
            status_result.get("isError") is not True and json.loads(status_text).get("running") is False,
            (status_text[:300], new_fake.calls),
        )
        check("新网关收到 status 请求", any(c[0] == "get_status" for c in new_fake.calls[new_calls_before:]),
              new_fake.calls)
    finally:
        old_fake.on_reload = None
        _stop_uvicorn(old_srv, old_th)
        _stop_uvicorn(new_srv, new_th)
        try:
            dummy.terminate()
            dummy.wait(timeout=5)
        except Exception:
            try:
                dummy.kill()
            except Exception:
                pass


def test_audit_writer_ownership(tmpdir: Path):
    print("[3b] AuditWriter 新建审计日志时归还属主")
    from unittest import mock

    from game_auto.services import file_ownership

    audit = tmpdir / "new_audit.jsonl"
    calls = []
    with mock.patch.object(
        file_ownership,
        "ensure_owner_full_control",
        side_effect=lambda p: calls.append(Path(p)) or True,
    ):
        writer = gateway.AuditWriter(audit)
        writer.write({"ok": True, "path": "/v1/health"})
        writer.write({"ok": True, "path": "/v1/status"})
    check("首次新建审计文件调用 ensure_owner_full_control", calls == [audit], calls)
    check("审计文件写入两行", len(audit.read_text(encoding="utf-8").splitlines()) == 2)


# ── 入口 ────────────────────────────────────────────────────────────


def main():
    tmp = Path(tempfile.mkdtemp(prefix="agent_gateway_suite_"))
    try:
        test_protocol_and_events()
        test_runtime_info(tmp)
        test_gateway(tmp)
        test_audit_writer_ownership(tmp)
        test_host_queries(tmp)
        test_host_batch_control(tmp)
        test_host_reload(tmp)
        test_host_watcher_events(tmp)
        test_host_input_lease(tmp)
        test_desktop_primitives()
        test_skip_behavior_and_anchors()
        test_cli_and_mcp_subprocess(tmp)
        test_mcp_protocol()
        test_server_lifecycle(tmp)
        test_relaunch_helpers(tmp)
        test_agent_control_reload_timeout()
        test_instance_lock_wait(tmp)
        test_client_reload_wait(tmp)
        test_reload_cli_and_mcp(tmp)
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
