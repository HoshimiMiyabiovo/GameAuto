# -*- coding: utf-8 -*-
"""安全与权限边界（P1）回归套件（2026-12-23）。

覆盖：
1. Agent 网关 desktop.py 对显式 hwnd 校验必须属于已登记游戏进程（跨窗口截图/OCR/输入拒绝 403 forbidden）；
2. WebUI 登录仅下发 HttpOnly Cookie，不在 JSON 响应体或 localStorage/WS query 透传明文 token；
3. WebUI /ws/logs 校验 Origin（拒无 Origin/跨源/非 60171 端口）且拒绝 ?token= query 鉴权；
4. auth.py 与 state.py 共享字典（_sessions/_login_attempts/_log_file_cache/_login_cache）并发读写无异常；
5. clickseq.play 抢占 WebUI 运行锁，阻止与自身/wool/apps 并发，并在正常结束与异常路径释放锁。

跑法：.venv\\Scripts\\python.exe tests\\suite_security_webui_agent_20261223.py
"""

from __future__ import annotations

import io
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES: list[str] = []


def check(label: str, ok: bool, detail=None) -> None:
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  <- {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def test_desktop_explicit_hwnd_process_guard() -> None:
    print("[1] Agent desktop.py 显式 hwnd 进程白名单校验")
    import win32gui

    from game_auto.agent import desktop, gateway
    from game_auto.agent.events import EventRing
    from game_auto.agent.protocol import AgentError

    fake_procs = {"genshinimpact.exe", "starrail.exe"}
    proc_by_hwnd = {
        101: "genshinimpact.exe",
        202: "taskmgr.exe",
        303: "",
    }
    valid_windows = {101, 202, 303, 404}
    visible_windows = {101, 202, 303}

    with mock.patch.object(win32gui, "IsWindow", side_effect=lambda h: h in valid_windows), \
         mock.patch.object(win32gui, "IsWindowVisible", side_effect=lambda h: h in visible_windows), \
         mock.patch.object(desktop, "_library_game_processes", return_value=fake_procs), \
         mock.patch.object(desktop, "_window_proc_name", side_effect=lambda h: proc_by_hwnd.get(h, "")), \
         mock.patch.object(desktop, "_window_region", return_value=(0, 0, 100, 100)), \
         mock.patch.object(desktop, "_capture_image", return_value=(Image.new("RGB", (2, 2)), (0, 0, 100, 100))), \
         mock.patch.object(desktop, "_ocr_items", return_value=[]), \
         mock.patch.object(desktop, "_click_local", return_value=True), \
         mock.patch.object(desktop, "_focus_window"), \
         mock.patch.object(desktop, "_check_foreground", return_value=""), \
         mock.patch.object(desktop, "_validate_key", return_value="esc"), \
         mock.patch.object(desktop, "_press_key_scancode"):
        check("已登记游戏进程 hwnd 放行", desktop.resolve_window(101) == 101)

        for bad_hwnd, label in [(202, "非游戏提权进程"), (303, "未知进程名")]:
            for fn_name, fn in [
                ("resolve_window", lambda h=bad_hwnd: desktop.resolve_window(h)),
                ("capture_window_png", lambda h=bad_hwnd: desktop.capture_window_png(h)),
                ("ocr_window", lambda h=bad_hwnd: desktop.ocr_window(h)),
                ("click_screen_point", lambda h=bad_hwnd: desktop.click_screen_point(10, 10, hwnd=h)),
                ("press_key", lambda h=bad_hwnd: desktop.press_key("esc", hwnd=h)),
            ]:
                try:
                    fn()
                    check(f"{label} {fn_name} 拒绝", False)
                except AgentError as exc:
                    check(f"{label} {fn_name} 拒绝 403",
                          exc.code == "forbidden" and exc.http_status == 403,
                          (exc.code, exc.http_status))

        for bad_val, expected_code, label in [
            (True, "bad_request", "bool hwnd"),
            ("not_int", "bad_request", "非整数 hwnd"),
            (0, "bad_request", "0 hwnd"),
            (404, "window_unavailable", "不可见 hwnd"),
        ]:
            try:
                desktop.resolve_window(bad_val)  # type: ignore[arg-type]
                check(f"{label} 拒绝", False)
            except AgentError as exc:
                check(f"{label} -> {expected_code}", exc.code == expected_code, exc.code)

        # 经由 gateway HTTP 路由确认跨窗口截图返回 403 forbidden
        class MiniHost:
            events = EventRing()

            def screenshot(self, hwnd=None):
                return desktop.capture_window_png(hwnd=hwnd)

        tmp = Path(tempfile.mkdtemp(prefix="ga_sec_gw_"))
        try:
            app = gateway.create_app(
                MiniHost(),
                token="gw-sec-tok",
                config={"allow_control": True, "allow_input": True},
                audit_path=tmp / "audit.jsonl",
                enforce_loopback=False,
            )
            client = TestClient(app)
            r_bad = client.get("/v1/screenshot?hwnd=202", headers={"Authorization": "Bearer gw-sec-tok"})
            check("网关 /v1/screenshot?hwnd=202 返回 403 forbidden",
                  r_bad.status_code == 403 and r_bad.json().get("error") == "forbidden",
                  (r_bad.status_code, r_bad.text))
            r_ok = client.get("/v1/screenshot?hwnd=101", headers={"Authorization": "Bearer gw-sec-tok"})
            check("网关 /v1/screenshot?hwnd=101 返回 200",
                  r_ok.status_code == 200 and r_ok.json().get("hwnd") == 101,
                  r_ok.status_code)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _sandbox_webui_auth():
    from game_auto.settings import manager as cfg_manager
    from game_auto.ui.webui import auth

    tmp = Path(tempfile.mkdtemp(prefix="ga_sec_webui_"))
    orig = (cfg_manager._CONFIG_FILE, cfg_manager._cache)
    cfg_manager._CONFIG_FILE = tmp / "app_config.json"
    cfg_manager._cache = None
    cfg_manager._CONFIG_FILE.write_text("{}", encoding="utf-8")
    with auth._sessions_lock:
        auth._sessions.clear()
    with auth._attempts_lock:
        auth._login_attempts.clear()
    return cfg_manager, auth, tmp, orig


def _restore_webui_auth(cfg_manager, auth, tmp: Path, orig) -> None:
    with auth._sessions_lock:
        auth._sessions.clear()
    with auth._attempts_lock:
        auth._login_attempts.clear()
    cfg_manager._CONFIG_FILE, cfg_manager._cache = orig
    shutil.rmtree(tmp, ignore_errors=True)


def test_webui_auth_cookie_and_ws_origin() -> None:
    print("[2] WebUI HttpOnly Cookie 单通道 + /ws/logs Origin 与禁止 query token")
    from game_auto.ui.webui import app as webui_app

    cfg_manager, auth, tmp, orig = _sandbox_webui_auth()
    try:
        auth.set_account("tester", "pass1234")
        client = TestClient(webui_app.app, base_url="http://127.0.0.1:60171")

        # 2a. 登录只下发 HttpOnly Cookie，JSON 不再返回明文 token
        r_login = client.post("/api/auth/login", json={"username": "tester", "password": "pass1234"})
        body = r_login.json()
        set_cookie = r_login.headers.get("set-cookie", "")
        check("登录成功且响应体无 token 字段",
              r_login.status_code == 200 and body == {"ok": True} and "token" not in body,
              (r_login.status_code, body))
        check("Set-Cookie 含 webui_token 且标记 HttpOnly",
              "webui_token=" in set_cookie and "httponly" in set_cookie.lower(),
              set_cookie)

        # Cookie 自动携带可用
        r_me = client.get("/api/auth/me")
        check("Cookie 自动鉴权 /api/auth/me 成功",
              r_me.status_code == 200 and r_me.json().get("username") == "tester",
              (r_me.status_code, r_me.text))

        # 2b. /ws/logs Origin 与 query token 校验
        session_tok = client.cookies.get("webui_token") or ""
        check("测试客户端持有 session cookie", bool(session_tok))

        # 缺失 Origin → 拒绝
        rejected_missing_origin = False
        try:
            with client.websocket_connect("ws://127.0.0.1:60171/ws/logs"):
                pass
        except (WebSocketDisconnect, Exception):
            rejected_missing_origin = True
        check("/ws/logs 缺少 Origin 被拒绝", rejected_missing_origin)

        # 跨站 Origin → 拒绝
        rejected_evil_origin = False
        try:
            with client.websocket_connect(
                "ws://127.0.0.1:60171/ws/logs",
                headers={"origin": "http://evil.example"},
            ):
                pass
        except (WebSocketDisconnect, Exception):
            rejected_evil_origin = True
        check("/ws/logs 跨站 Origin 被拒绝", rejected_evil_origin)

        # 同机非 60171 端口 Origin → 拒绝
        rejected_bad_port = False
        try:
            with client.websocket_connect(
                "ws://127.0.0.1:60171/ws/logs",
                headers={"origin": "http://127.0.0.1:8080"},
            ):
                pass
        except (WebSocketDisconnect, Exception):
            rejected_bad_port = True
        check("/ws/logs 非 60171 端口 Origin 被拒绝", rejected_bad_port)

        # 合法 Origin 但仅靠 ?token= 传参（清 cookie）→ 拒绝
        client_no_cookie = TestClient(webui_app.app, base_url="http://127.0.0.1:60171")
        rejected_query_tok = False
        try:
            with client_no_cookie.websocket_connect(
                f"ws://127.0.0.1:60171/ws/logs?token={session_tok}",
                headers={"origin": "http://127.0.0.1:60171"},
            ):
                pass
        except (WebSocketDisconnect, Exception):
            rejected_query_tok = True
        check("/ws/logs 拒绝 ?token= query 鉴权", rejected_query_tok)

        # 合法 Origin + HttpOnly Cookie → 建连成功
        connected_ok = False
        with mock.patch.object(webui_app, "ensure_log_handler"), \
             mock.patch.object(webui_app, "get_recent_logs", return_value=["[INFO] hello"]), \
             mock.patch.object(webui_app, "get_log_cursor", return_value=1):
            with client.websocket_connect(
                "ws://127.0.0.1:60171/ws/logs",
                headers={"origin": "http://127.0.0.1:60171"},
            ) as ws:
                msg = ws.receive_text()
                connected_ok = msg == "[INFO] hello"
        check("/ws/logs 合法 Origin + Cookie 建连并收日志", connected_ok)

        # 合法 localhost Origin + Bearer 头 → 建连成功
        connected_bearer = False
        with mock.patch.object(webui_app, "ensure_log_handler"), \
             mock.patch.object(webui_app, "get_recent_logs", return_value=["[INFO] bearer"]), \
             mock.patch.object(webui_app, "get_log_cursor", return_value=1):
            with client_no_cookie.websocket_connect(
                "ws://localhost:60171/ws/logs",
                headers={"origin": "http://localhost:60171", "authorization": f"Bearer {session_tok}"},
            ) as ws:
                msg = ws.receive_text()
                connected_bearer = msg == "[INFO] bearer"
        check("/ws/logs 合法 localhost Origin + Bearer 建连", connected_bearer)

        # 登出清 cookie 并废止 session
        r_out = client.post("/api/auth/logout")
        r_after = client.get("/api/auth/me")
        check("登出后会话失效", r_out.status_code == 200 and r_after.status_code == 401, r_after.status_code)

        # 前端 app.js 不再把 token 存入 localStorage 或拼接 ?token=
        app_js = (PROJECT_ROOT / "src/game_auto/ui/webui/static/app.js").read_text(encoding="utf-8")
        check("app.js 不再写入 localStorage webui_token 且不拼 ?token=",
              "localStorage.setItem" not in app_js and "?token=" not in app_js)
    finally:
        _restore_webui_auth(cfg_manager, auth, tmp, orig)


def test_auth_and_state_thread_safety() -> None:
    print("[3] auth.py 与 state.py 共享字典并发读写安全性")
    from game_auto.settings import manager as cfg_manager
    from game_auto.ui.webui import auth, state

    with auth._sessions_lock:
        auth._sessions.clear()
    with auth._attempts_lock:
        auth._login_attempts.clear()

    errors: list[Exception] = []
    barrier = threading.Barrier(8)

    def _auth_worker(tid: int) -> None:
        try:
            barrier.wait(timeout=5)
            for i in range(60):
                tok = auth.create_session(f"user_{tid}")
                user = auth.verify_token(tok)
                if user != f"user_{tid}":
                    raise AssertionError(f"verify_token mismatch: {user!r}")
                if i % 3 == 0:
                    auth.destroy_session(tok)
                auth.check_rate_limit(f"127.0.0.{(tid * 37 + i) % 300}")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_auth_worker, args=(i,)) for i in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=15)
    check("auth 8 线程并发读写零异常", not errors, errors[:3])

    with auth._sessions_lock:
        auth._sessions.clear()
    with auth._attempts_lock:
        auth._login_attempts.clear()

    # state._log_file_cache 与 _login_cache 并发读写
    tmp = Path(tempfile.mkdtemp(prefix="ga_sec_state_"))
    log_path = tmp / "auto_runner.log"
    log_path.write_text("[2026-12-23 10:00:00.000] [INFO    ] GameAutomation.WebUI - [WebUI][登录] 成功\n",
                        encoding="utf-8")
    with state._log_file_cache_lock:
        orig_file_cache = dict(state._log_file_cache)
        state._log_file_cache.clear()
    with state._login_cache_lock:
        orig_login_cache = dict(state._login_cache)
        state._login_cache.clear()

    state_errors: list[Exception] = []
    state_barrier = threading.Barrier(6)
    try:
        with mock.patch.object(cfg_manager, "get_log_config", return_value={"dir": str(tmp), "file": "auto_runner.log"}):
            def _state_worker(tid: int) -> None:
                try:
                    state_barrier.wait(timeout=5)
                    for i in range(40):
                        _ = state._get_log_file_path()
                        lines = state._tail_log_file(50)
                        logins = state.get_login_logs(50)
                        if not isinstance(lines, list) or not isinstance(logins, list):
                            raise AssertionError("unexpected return type")
                        if tid == 0 and i % 10 == 0:
                            with open(log_path, "a", encoding="utf-8") as fh:
                                fh.write(f"[2026-12-23 10:00:{i:02d}.000] [INFO    ] GameAutomation.WebUI - [WebUI][登录] #{i}\n")
                except Exception as exc:  # noqa: BLE001
                    state_errors.append(exc)

            s_threads = [threading.Thread(target=_state_worker, args=(i,)) for i in range(6)]
            for th in s_threads:
                th.start()
            for th in s_threads:
                th.join(timeout=15)
        check("state 6 线程并发日志缓存读写零异常", not state_errors, state_errors[:3])
    finally:
        with state._log_file_cache_lock:
            state._log_file_cache.clear()
            state._log_file_cache.update(orig_file_cache)
        with state._login_cache_lock:
            state._login_cache.clear()
            state._login_cache.update(orig_login_cache)
        shutil.rmtree(tmp, ignore_errors=True)


def test_clickseq_play_acquires_running_lock() -> None:
    print("[4] WebUI clickseq.play 抢占与释放运行锁")
    from game_auto.runtime.click_sequence import ClickSequencePlayer
    from game_auto.ui.webui import app as webui_app, state

    cfg_manager, auth, tmp, orig = _sandbox_webui_auth()
    state.set_running(False)
    try:
        auth.set_account("tester", "pass1234")
        client = TestClient(webui_app.app, base_url="http://127.0.0.1:60171")
        r_login = client.post("/api/auth/login", json={"username": "tester", "password": "pass1234"})
        check("登录测试客户端成功", r_login.status_code == 200)

        started_ev = threading.Event()
        release_ev = threading.Event()
        fake_seq = SimpleNamespace(name="demo", events=[object()])

        def _blocking_play(self, seq, **kwargs):
            started_ev.set()
            release_ev.wait(timeout=5.0)
            return True

        with mock.patch.object(ClickSequencePlayer, "load", return_value=fake_seq), \
             mock.patch.object(ClickSequencePlayer, "play", _blocking_play), \
             mock.patch("game_auto.ui.webui.api.automation.get_controller", return_value=SimpleNamespace(stop_current_task=False)):
            r1 = client.post("/api/click-sequences/demo/play", json={"loop": 1, "dry": True})
            check("首次 clickseq.play 启动成功", r1.status_code == 200 and r1.json().get("ok") is True, r1.text)
            check("后台回放线程进入执行", started_ev.wait(timeout=3.0))
            check("回放期间 state.is_running 为 True", state.is_running() is True)

            r2 = client.post("/api/click-sequences/demo/play", json={"loop": 1, "dry": True})
            check("并发第二次 clickseq.play 被运行锁拒绝",
                  r2.status_code == 200 and r2.json().get("ok") is False and "运行中" in r2.json().get("error", ""),
                  r2.text)

            r_wool = client.post("/api/wool/run", json={})
            check("回放期间 wool.run 被运行锁拒绝",
                  r_wool.status_code == 200 and r_wool.json().get("ok") is False and "运行中" in r_wool.json().get("error", ""),
                  r_wool.text)

            r_auto = client.post("/api/apps/run", json={"apps": [{"app_key": "GenshinImpact"}]})
            check("回放期间 apps.run 被运行锁拒绝",
                  r_auto.status_code == 200 and r_auto.json().get("ok") is False and "运行中" in r_auto.json().get("error", ""),
                  r_auto.text)

            release_ev.set()
            deadline = time.time() + 3.0
            while state.is_running() and time.time() < deadline:
                time.sleep(0.05)
            check("回放完成后释放运行锁", state.is_running() is False)

        # 异常路径也必须释放运行锁
        boom_done = threading.Event()

        def _boom_play(self, seq, **kwargs):
            try:
                raise RuntimeError("boom")
            finally:
                boom_done.set()

        with mock.patch.object(ClickSequencePlayer, "load", return_value=fake_seq), \
             mock.patch.object(ClickSequencePlayer, "play", _boom_play):
            r_err = client.post("/api/click-sequences/demo/play", json={"loop": 1, "dry": True})
            check("异常测试启动成功", r_err.status_code == 200 and r_err.json().get("ok") is True)
            boom_done.wait(timeout=3.0)
            deadline = time.time() + 3.0
            while state.is_running() and time.time() < deadline:
                time.sleep(0.05)
            check("回放异常后释放运行锁", state.is_running() is False)
    finally:
        state.set_running(False)
        _restore_webui_auth(cfg_manager, auth, tmp, orig)


def test_webui_p2_details() -> None:
    print("[5] WebUI P2 细节：截图 MIME 推断、save_prefs 白名单校验、app.js CSS.escape")
    from game_auto.storage.workflow_db import WorkflowDB
    from game_auto.ui.webui import app as webui_app
    from game_auto.ui.webui.api import automation as auto_api, daily as daily_api

    cfg_manager, auth, tmp, orig = _sandbox_webui_auth()
    verify_dir = tmp / "verify"
    fail_dir = tmp / "failures"
    verify_dir.mkdir(parents=True)
    fail_dir.mkdir(parents=True)
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    jpg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 16
    (verify_dir / "v.png").write_bytes(png_bytes)
    (verify_dir / "v.jpg").write_bytes(jpg_bytes)
    (fail_dir / "f.png").write_bytes(png_bytes)
    (fail_dir / "f.jpg").write_bytes(jpg_bytes)
    db_path = tmp / "workflow.sqlite3"
    try:
        auth.set_account("tester", "pass1234")
        client = TestClient(webui_app.app, base_url="http://127.0.0.1:60171")
        r_login = client.post("/api/auth/login", json={"username": "tester", "password": "pass1234"})
        check("P2 测试客户端登录成功", r_login.status_code == 200)

        with mock.patch.object(daily_api, "BAIJING_VERIFY_DIR", verify_dir), \
             mock.patch.object(daily_api, "FLOW_FAILURE_DIR", fail_dir):
            r_vp = client.get("/api/daily/verify-image/v.png")
            r_vj = client.get("/api/daily/verify-image/v.jpg")
            r_fp = client.get("/api/daily/failure-image/f.png")
            r_fj = client.get("/api/daily/failure-image/f.jpg")
            check("verify-image .png MIME 为 image/png",
                  r_vp.status_code == 200 and r_vp.headers.get("content-type", "").startswith("image/png"),
                  r_vp.headers.get("content-type"))
            check("verify-image .jpg MIME 为 image/jpeg",
                  r_vj.status_code == 200 and r_vj.headers.get("content-type", "").startswith("image/jpeg"),
                  r_vj.headers.get("content-type"))
            check("failure-image .png MIME 为 image/png",
                  r_fp.status_code == 200 and r_fp.headers.get("content-type", "").startswith("image/png"),
                  r_fp.headers.get("content-type"))
            check("failure-image .jpg MIME 为 image/jpeg",
                  r_fj.status_code == 200 and r_fj.headers.get("content-type", "").startswith("image/jpeg"),
                  r_fj.headers.get("content-type"))

        with mock.patch.object(auto_api, "WORKFLOW_DB_PATH", db_path), \
             mock.patch.object(auto_api, "get_apps", return_value={"GenshinImpact": {}}):
            r_bad_type = client.post("/api/apps/prefs", json={"prefs": "not-a-list"})
            check("save_prefs 拒绝非列表 prefs",
                  r_bad_type.status_code == 200 and r_bad_type.json().get("ok") is False,
                  r_bad_type.text)
            r_prefs = client.post("/api/apps/prefs", json={
                "prefs": [
                    {"app_key": "GenshinImpact", "enabled": True, "script_choice": "BetterGI"},
                    {"app_key": "EvilDirtyKey", "enabled": True, "script_choice": "hack"},
                    {"app_key": "", "enabled": True, "script_choice": "empty"},
                ],
            })
            check("save_prefs 正常返回 ok",
                  r_prefs.status_code == 200 and r_prefs.json().get("ok") is True,
                  r_prefs.text)
            prefs = WorkflowDB(str(db_path)).get_all_app_launch_preferences()
            check("save_prefs 仅写入合法 app_key",
                  set(prefs.keys()) == {"GenshinImpact"} and bool(prefs["GenshinImpact"]["enabled"]) is True
                  and prefs["GenshinImpact"]["script_choice"] == "BetterGI",
                  prefs)

        app_js = (PROJECT_ROOT / "src/game_auto/ui/webui/static/app.js").read_text(encoding="utf-8")
        check("app.js querySelector 经 CSS.escape 转义 app_key",
              "CSS.escape(" in app_js and 'data-app="${a.app_key}"' not in app_js
              and 'data-choice="${a.app_key}"' not in app_js)
    finally:
        _restore_webui_auth(cfg_manager, auth, tmp, orig)


def main() -> int:
    test_desktop_explicit_hwnd_process_guard()
    test_webui_auth_cookie_and_ws_origin()
    test_auth_and_state_thread_safety()
    test_clickseq_play_acquires_running_lock()
    test_webui_p2_details()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
