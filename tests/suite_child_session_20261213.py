# -*- coding: utf-8 -*-
"""子会话模块（runtime/child_session）回归套件（2026-12-13 复刻移植）。

复刻自 ok-script ok/child_session 的实现落到 src/game_auto/runtime/child_session/。
本套件锁纯逻辑与无副作用部分（不碰真实 RDP/凭据管理器/注册表）：

1. protocol：project_key 稳定性、JSON 原子读写、线协议帧（含分片载荷）；
2. win_api：会话 id / in_child_session 的无害真实调用冒烟；
3. launcher：一次性 SYSTEM 任务的 XML（S-1-5-18 / RunLevel / 参数转义）；
4. host：window_spec 归一化、agent 配置与 settings 读写（state_dir 打桩到临时目录）；
5. facade：detect_environment 的组合判定（依赖全部打桩）；
6. agent_server：命令分发面（hello/ping/unknown/configure）用桩实例驱动；
7. drag/keys：拖拽时序（假时钟）、侧键判定、异常时按键必松。

跑法：python tests\\suite_child_session_20261213.py
     （pytest 由 tests/test_suites.py 子进程执行）
"""

import json
import socket
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()
import io as _io

sys.stdout = _io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


# ---------------------------------------------------------------- protocol


def test_protocol_state_files():
    print("[1] protocol：project_key / JSON 原子读写 / 状态文件路径")
    from game_auto.runtime.child_session import protocol

    tmp = Path(tempfile.mkdtemp(prefix="ga_cs_proto_"))
    try:
        with patch.object(protocol, "state_dir", lambda: str(tmp)):
            a = protocol.project_key("X:/a/b")
            b = protocol.project_key("x:\\a\\b\\")
            check("project_key 大小写/斜杠无关", a == b, (a, b))
            check("project_key 12 位十六进制", len(a) == 12 and all(c in "0123456789abcdef" for c in a), a)

            protocol.write_json(protocol.agent_file("X:/a/b"), {"port": 1, "token": "t"})
            data = protocol.read_json(protocol.agent_file("X:/a/b"))
            check("agent.json roundtrip", data == {"port": 1, "token": "t"}, data)
            protocol.write_json(protocol.config_file("X:/a/b"), {"window": {"exe": ["a.exe"]}})
            check("config.json roundtrip",
                  protocol.read_json(protocol.config_file("X:/a/b"))["window"]["exe"] == ["a.exe"])
            check("损坏/缺失文件返回 None",
                  protocol.read_json(str(tmp / "nope.json")) is None)
            (tmp / "bad.json").write_text("{oops", encoding="utf-8")
            check("损坏 JSON 返回 None", protocol.read_json(str(tmp / "bad.json")) is None)
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)


def test_protocol_wire_framing():
    print("[2] protocol：线协议帧（整载荷 / 分片载荷）")
    from game_auto.runtime.child_session import protocol

    server, client_sock = socket.socketpair()
    try:
        protocol.send_message(server, {"cmd": "frame"}, payload=b"\x01\x02\x03\x04")
        msg, payload = protocol.read_message(client_sock.makefile("rb"))
        check("载荷头长度正确", msg.get("len") == 4, msg)
        check("载荷内容一致", payload == b"\x01\x02\x03\x04", payload)

        protocol.send_message(server, {"cmd": "ping"})
        msg, payload = protocol.read_message(client_sock.makefile("rb"))
        check("无载荷消息 len=0", payload == b"" and msg.get("cmd") == "ping", (msg, payload))

        # 分片到达：分三次写完 8 字节载荷，read_message 必须补齐
        payload_bytes = b"12345678"
        header = json.dumps({"len": 8}).encode() + b"\n"
        for chunk in (header[:5], header[5:] + payload_bytes[:3], payload_bytes[3:]):
            server.sendall(chunk)
        msg, payload = protocol.read_message(client_sock.makefile("rb"))
        check("分片载荷补齐", payload == payload_bytes, payload)
    finally:
        server.close()
        client_sock.close()


# ---------------------------------------------------------------- win_api 冒烟


def test_win_api_smoke():
    print("[3] win_api：无害真实调用冒烟")
    from game_auto.runtime.child_session import win_api

    sid = win_api.current_session_id()
    check("current_session_id 返回正整数", isinstance(sid, int) and sid >= 0, sid)
    is_child, reason = win_api.in_child_session()
    check("in_child_session 返回 (bool, str)", isinstance(is_child, bool) and isinstance(reason, str), reason)
    cs = win_api.child_session_id()
    check("child_session_id 返回 None 或 int", cs is None or isinstance(cs, int), cs)
    check("sign_in_name 形如 DOMAIN\\user", "\\" in win_api.sign_in_name(), win_api.sign_in_name())


# ---------------------------------------------------------------- launcher


def test_launcher_system_task_xml():
    print("[4] launcher：一次性 SYSTEM 任务 XML")
    from game_auto.runtime.child_session import launcher

    xml = launcher._build_system_task_xml(
        "C:/fake/pythonw.exe", '"C:/fake/agent.py" --launch-in-session 5 & <exit>', "X:/a/b")
    check("以 SYSTEM 身份运行（S-1-5-18）", "S-1-5-18" in xml)
    check("RunLevel HighestAvailable", "HighestAvailable" in xml)
    check("一次性任务 1 分钟硬超时", "PT1M" in xml)
    check("隐藏任务", "<Hidden>true</Hidden>" in xml)
    check("XML 特殊字符已转义", "&amp; &lt;exit&gt;" in xml, xml)
    check("命令与参数都在 XML 里", "pythonw.exe" in xml and "--launch-in-session 5" in xml)
    ok, _pid, msg = launcher.launch_in_session(0, "X:/a/b/not_exist.exe", "")
    check("可执行文件不存在直接拒绝", ok is False and "not found" in msg, msg)


# ---------------------------------------------------------------- host


def test_host_window_spec_and_config():
    print("[5] host：window_spec 归一化 / agent 配置 / settings")
    from game_auto.runtime.child_session import host, protocol

    spec = host.window_spec({"exe": "a.exe", "title": "游戏", "other": "x"})
    check("字符串 exe 归一化为列表", spec["exe"] == ["a.exe"], spec)
    check("title 透传 / 其它键丢弃", spec["title"] == "游戏" and "other" not in spec, spec)
    spec2 = host.window_spec({"exe": ["a.exe", "b.exe"], "hwnd_class": "UnrealWindow"})
    check("列表 exe 透传", spec2["exe"] == ["a.exe", "b.exe"] and spec2["hwnd_class"] == "UnrealWindow", spec2)

    tmp = Path(tempfile.mkdtemp(prefix="ga_cs_host_"))
    try:
        with patch.object(protocol, "state_dir", lambda: str(tmp)):
            data = host.write_agent_config("X:/a/b", {"exe": "game.exe"}, ["QQ.exe", " "], elevate=True)
            check("write_agent_config 落盘", data["window"]["exe"] == ["game.exe"], data)
            check("空白自启应用被过滤", data["close_apps"] == ["QQ.exe"], data)
            stored = protocol.read_json(protocol.config_file("X:/a/b"))
            check("agent 侧读到同一份配置", stored["window"]["exe"] == ["game.exe"], stored)

            s = host.settings()
            check("settings 默认值齐", s["elevate"] is True and isinstance(s["close_apps"], list), s)
            host.update_settings(elevate=False)
            check("update_settings 持久化", host.settings()["elevate"] is False)
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- facade


def test_facade_detect_environment():
    print("[6] facade：detect_environment 组合判定（依赖全打桩）")
    from game_auto.runtime.child_session import facade

    # detect_environment 依赖三个模块级符号，逐个 patch
    with patch.object(facade.win_api, "is_enabled", lambda: True), \
            patch.object(facade.win_api, "child_session_id", lambda: None), \
            patch.object(facade.credentials, "exists", lambda: True), \
            patch.object(facade, "_rdp_stack_available", lambda: True), \
            patch.object(facade, "get_controller", lambda: _FakeCtl(ping_ok=False, session=None)):
        info = facade.detect_environment()
        check("全绿时 problem 为空", info["problem"] is None and info["feature_enabled"] is True, info)

    with patch.object(facade.win_api, "is_enabled", lambda: False), \
            patch.object(facade.win_api, "child_session_id", lambda: None):
        info = facade.detect_environment()
        check("特性未关时立即报 child_sessions_disabled",
              info["problem"] == "child_sessions_disabled", info)

    with patch.object(facade.win_api, "is_enabled", lambda: True), \
            patch.object(facade.win_api, "child_session_id", lambda: None), \
            patch.object(facade.credentials, "exists", lambda: False), \
            patch.object(facade, "_rdp_stack_available", lambda: False):
        info = facade.detect_environment()
        check("凭据缺失优先于 RDP 栈问题", info["problem"] == "credentials_missing", info)

    with patch.object(facade.win_api, "is_enabled", lambda: True), \
            patch.object(facade.win_api, "child_session_id", lambda: 42), \
            patch.object(facade.credentials, "exists", lambda: True), \
            patch.object(facade, "_rdp_stack_available", lambda: True), \
            patch.object(facade, "get_controller", lambda: _FakeCtl(ping_ok=True, session=42)):
        info = facade.detect_environment()
        check("agent 在线时 agent_running=True", info["agent_running"] is True
              and info["child_session_id"] == 42, info)


class _FakeCtl:
    def __init__(self, ping_ok, session):
        self._ping_ok = ping_ok
        self._session = session

    @property
    def client(self):
        outer = self

        class C:
            def try_call(self, cmd, **kw):
                return {"session": outer._session} if outer._ping_ok else None

        return C()


# ---------------------------------------------------------------- agent_server


def _stub_agent():
    """不经 __init__（它要拉起 pynput 输入）构造最小可分发的 Agent。"""
    from game_auto.runtime.child_session.agent_server import Agent

    agent = object.__new__(Agent)
    agent.token = "tok"
    agent.session = 9
    agent.elevated = True
    agent.project_dir = "X:/a/b"
    agent.exit_event = threading.Event()
    agent.close_apps = []
    agent.log = lambda *a: None
    from game_auto.runtime.child_session.agent_server import GameWindow

    agent.window = GameWindow(agent.exit_event)
    return agent


def test_agent_dispatch():
    print("[7] agent_server：命令分发（桩实例）")
    agent = _stub_agent()
    reply, payload = agent.handle("hello", {})
    check("hello 返回版本/会话/提权",
          reply.get("ok") is True and reply.get("session") == 9 and reply.get("elevated") is True, reply)
    reply, _ = agent.handle("ping", {})
    check("ping 等价 hello", reply.get("ok") is True, reply)
    reply, _ = agent.handle("no_such_cmd", {})
    check("未知命令报错", "unknown command" in reply.get("error", ""), reply)
    reply, _ = agent.handle("configure", {"window": {"exe": ["z.exe"]}})
    check("configure 更新窗口条件",
          reply.get("ok") is True and agent.window.exe_names == ["z.exe"], (reply, agent.window.exe_names))
    reply, _ = agent.handle("frame", {})
    check("窗口不存在时 frame 报错", "not found" in reply.get("error", ""), reply)
    reply, _ = agent.handle("click", {"x": 1, "y": 2})
    check("无窗口时点击报错", "not found" in reply.get("error", ""), reply)
    agent.exit_event.set()
    reply, _ = agent.handle("quit", {})
    check("quit 回 ok", reply.get("ok") is True, reply)

    from game_auto.runtime.child_session.agent_server import GameWindow

    w = GameWindow(threading.Event())
    w.configure({"exe": "A.exe", "title": "T"})
    check("GameWindow exe 归一化小写", w.exe_names == ["a.exe"], w.exe_names)


# ---------------------------------------------------------------- drag / keys


def test_drag_and_keys():
    print("[8] drag：拖拽时序 / keys：侧键判定")
    from game_auto.runtime.child_session import drag, keys

    path = drag.drag_path(0, 0, 300, 0, 0.5)
    check("路径恰好落在终点", path[-1] == (300, 0), path[-1])
    check("路径不含起点", path[0] != (0, 0), path[0])
    check("短距离路径退化为单点", drag.drag_path(10, 10, 10, 10, 0.1) == [(10, 10)])
    check("end_hover 最后一步是终点", drag.end_hover(50, 60)[-1] == (50, 60))

    # 假时钟驱动完整拖拽序列
    sleeps = []
    seq = {"move": [], "move_held": [], "down": [], "up": []}
    drag.perform_drag(
        0, 0, 100, 50, 0.3,
        down=lambda x, y: seq["down"].append((x, y)),
        up=lambda x, y: seq["up"].append((x, y)),
        move_held=lambda x, y: seq["move_held"].append((x, y)),
        move=lambda x, y: seq["move"].append((x, y)),
        sleep=lambda s: sleeps.append(s),
    )
    check("先无键移动到起点", seq["move"] and seq["move"][0] == (0, 0), seq["move"])
    check("按下发生在移动之前", len(seq["down"]) == 1 and len(seq["move_held"]) > 0
          and seq["move_held"][0] != (0, 0), seq)
    check("终点精确松开", seq["up"] == [(100, 50)], seq["up"])

    # 按下后中途抛异常，finally 里必须松键
    boomed = []

    def bad_move_held(x, y):
        if len(boomed) == 1:
            raise RuntimeError("boom")
        boomed.append((x, y))

    released = []
    try:
        drag.perform_drag(
            0, 0, 100, 50, 0.2,
            down=lambda x, y: None,
            up=lambda x, y: released.append((x, y)),
            move_held=bad_move_held,
            sleep=lambda s: None,
        )
    except RuntimeError:
        pass
    check("异常路径也松键", released == [(100, 50)], released)

    check("侧键判定", keys.is_mouse_button("mouse4") and keys.is_mouse_button("xbutton2")
          and not keys.is_mouse_button("left"), None)
    check("侧键取值", keys.get_mouse_button("mouse5") == keys.XBUTTON2
          and keys.get_mouse_button("f1") == 0, None)


def test_agent_input_front_guard():
    print("[9] agent_input：置前守卫的纯逻辑部分（不碰真实键鼠）")
    from game_auto.runtime.child_session import agent_input
    from game_auto.runtime.child_session.agent_input import NotInFront

    check("NotInFront 可构造", str(NotInFront("x")).startswith("x"))
    inp = object.__new__(agent_input.Input)
    inp._log = lambda *a: None
    check("空 hwnd 直接拒绝置前", inp.bring_to_front(0) is False)
    check("单字符键名原样返回", inp._key("a") == "a")
    check("别名映射 return→enter", agent_input.KEY_MAP["return"] == "enter")
    check("别名映射 rshift→shift_r", agent_input.KEY_MAP["rshift"] == "shift_r")
    check("win/command 归一到 cmd", agent_input.KEY_MAP["windows"] == "cmd"
          and agent_input.KEY_MAP["command"] == "cmd")


def test_mstscax_dll_path():
    print("[10] win_api：mstscax.dll 路径解析（SystemRoot / 32 位重定向）")
    import os
    from game_auto.runtime.child_session import win_api

    with patch.dict(os.environ, {"SystemRoot": r"X:\FakeWin"}):
        with patch.object(win_api.sys, "maxsize", 2**63 - 1):
            check("SystemRoot 拼出 System32 路径",
                  win_api.mstscax_dll_path() == r"X:\FakeWin\System32\mstscax.dll",
                  win_api.mstscax_dll_path())
        with patch.object(win_api.sys, "maxsize", 2**31 - 1), \
                patch.object(win_api.os.path, "isdir", lambda p: p == r"X:\FakeWin\Sysnative"):
            check("32 位解释器走 Sysnative 别名",
                  win_api.mstscax_dll_path() == r"X:\FakeWin\Sysnative\mstscax.dll",
                  win_api.mstscax_dll_path())
        with patch.object(win_api.sys, "maxsize", 2**31 - 1), \
                patch.object(win_api.os.path, "isdir", lambda p: False):
            check("无 Sysnative 时回退 System32",
                  win_api.mstscax_dll_path() == r"X:\FakeWin\System32\mstscax.dll",
                  win_api.mstscax_dll_path())

    with patch.dict(os.environ, {}, clear=True), \
            patch.object(win_api.sys, "maxsize", 2**63 - 1):
        check("SystemRoot 缺失回退 C:\\Windows",
              win_api.mstscax_dll_path() == r"C:\Windows\System32\mstscax.dll",
              win_api.mstscax_dll_path())


def main():
    test_protocol_state_files()
    test_protocol_wire_framing()
    test_win_api_smoke()
    test_launcher_system_task_xml()
    test_host_window_spec_and_config()
    test_facade_detect_environment()
    test_agent_dispatch()
    test_drag_and_keys()
    test_agent_input_front_guard()
    test_mstscax_dll_path()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
