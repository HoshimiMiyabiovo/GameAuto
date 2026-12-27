# -*- coding: utf-8 -*-
"""脚本配置写守卫 B 口径回归（2026-12-27）。

背景：用户问「为什么不允许在游戏打开的时候改脚本配置」。旧守卫把 app_config
里所有相关 exe（脚本 + 游戏 + 启动器）一视同仁地按名字扫进程，导致只开着游戏
没跑脚本也被拒写。改成 B 口径：
  - 只锁「脚本在跑」：① GameAuto 正在执行该游戏任务（script_activity 登记，
    覆盖 ok-hna / ok-sp 这类 python 脚本）；② 本轮拉起的脚本/runner 进程还活着；
    ③ 手工在 GameAuto 外启动、能按进程名认出的脚本本体；
  - 只开着游戏（game_process_names / 官方启动器 stub / launcher_options 的 launcher）
    不再锁；
  - 外壳进程（pythonw.exe 等）不按名字锁，避免误锁任意 python。
锁定行为：
  [1] script_activity 登记表：begin/end/token 重入、本轮进程树活/死/PID 复用；
  [2] 适配器契约：script/game 进程名分离、app_config 推导剔除游戏与外壳、
      真实适配器关键名单；只开游戏不锁、脚本在跑锁、写前拒绝且文件不变；
  [3] 接线锚点：automation_controller / module_mode / QML 文案。

跑法：python tests\\suite_script_config_guard_20261227.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from sandbox_temp import install  # noqa: E402

install()

import psutil  # noqa: E402

from game_auto.services import script_activity  # noqa: E402
from game_auto.services.process_supervisor import ProcessSnapshot  # noqa: E402
from game_auto.services.stamina_configs import base as stamina_base  # noqa: E402
from game_auto.services.stamina_configs.base import ConfigError, FieldSpec, JsonConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.bettergi import BetterGIConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.march7th import March7thConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.ok_hna import OkHnaConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.ok_sp import OkSpConfigAdapter  # noqa: E402
from game_auto.services.stamina_configs.registry import ADAPTER_CLASSES  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    print(f"  {'PASS' if ok else 'FAIL'} {label}" + (f"  -> {detail}" if (not ok and detail is not None) else ""))
    if not ok:
        FAILURES.append(label)


class _FakeProc:
    def __init__(self, name):
        self.info = {"name": name}


def _with_procs(names, fn):
    with patch.object(psutil, "process_iter", lambda *a, **k: [_FakeProc(n) for n in names]):
        return fn()


class _DemoAdapter(JsonConfigAdapter):
    game_key = "demo"
    display_name = "演示 / demo"
    app_key = "DemoApp"
    primary_file = "cfg"
    script_process_names = ("DemoScript.exe",)
    game_process_names = ("DemoGame.exe",)

    def _resolve_files(self):
        return {"cfg": self._demo_file}

    def _fields(self, data):
        return [FieldSpec(key="on", label="开关", kind="bool", file="cfg", path=("on",))]


def _make_demo(tmp_dir: Path, app_config=None, files=None) -> _DemoAdapter:
    adapter = _DemoAdapter.__new__(_DemoAdapter)
    adapter.app_config = app_config or {"apps": {"DemoApp": {}}}
    adapter._files = files if files is not None else {"cfg": tmp_dir / "demo.json"}
    return adapter


def test_activity_registry():
    print("[1] script_activity 运行登记表")
    script_activity.reset()
    check("空状态不锁", script_activity.busy_reason("SilverPalace") == "")

    tok = script_activity.begin_task("SilverPalace", label="白银之城 · ok-sp")
    reason = script_activity.busy_reason("SilverPalace")
    check("begin_task 后该 app 锁定且带任务标签", "ok-sp" in reason, reason)
    check("其他 app 不受影响", script_activity.busy_reason("GenshinImpact") == "")

    tok2 = script_activity.begin_task("SilverPalace", label="重入")
    script_activity.end_task(tok)
    check("同 app 重入按 token 计数：只注销一个仍锁", bool(script_activity.busy_reason("SilverPalace")))
    script_activity.end_task(tok2)
    check("全部注销后释放", script_activity.busy_reason("SilverPalace") == "")
    script_activity.end_task(999999)
    check("未知 token 注销幂等不抛", True)

    own = psutil.Process(os.getpid())
    alive = ProcessSnapshot(pid=own.pid, name=own.name(), create_time=own.create_time())
    script_activity.track_process("SilverPalace", alive)
    reason = script_activity.busy_reason("SilverPalace")
    check("本轮进程树：活着的脚本进程仍锁", f"PID {own.pid}" in reason, reason)
    check("其他 app 不受该进程影响", script_activity.busy_reason("AzurPromilia") == "")

    reused = ProcessSnapshot(pid=own.pid, name="Other.exe", create_time=1234567.0)
    script_activity.track_process("WutheringWaves", reused)
    check("PID 复用（创建时间对不上）不误锁", script_activity.busy_reason("WutheringWaves") == "")

    dead_proc = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_pid = dead_proc.pid
    dead_proc.wait()
    dead = ProcessSnapshot(pid=dead_pid, name="FakeScript.exe", create_time=0.0)
    script_activity.track_process("GenshinImpact", dead)
    check("已退出的进程不锁", script_activity.busy_reason("GenshinImpact") == "")
    script_activity.reset()


def test_adapter_guard():
    print("[2] 适配器写配置守卫：只锁脚本，不锁游戏")
    script_activity.reset()
    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        demo_file = tmp_dir / "demo.json"
        demo_file.write_text(json.dumps({"on": False}), encoding="utf-8")
        adapter = _make_demo(tmp_dir, files={"cfg": demo_file})

        r = _with_procs(["DemoGame.exe"], lambda: adapter.running_reason())
        check("只开着游戏不锁（B 口径核心）", r == "", r)
        r = _with_procs(["DemoScript.exe"], lambda: adapter.running_reason())
        check("脚本进程在跑 → 锁", "demoscript.exe" in r.lower(), r)
        r = _with_procs(["explorer.exe", "DemoGame.exe"], lambda: adapter.running_reason())
        check("游戏在跑 + 无关进程仍不锁", r == "", r)

        # app_config 推导：script_*/game.* 分离；launcher / 启动器选项按语义归类
        cfg = {"apps": {"DemoApp": {
            "script_process_name": "CfgScript.exe",
            "launcher": "C:\\Game\\LauncherStub.exe",
            "game": {"process_name": "DemoGame.exe"},
            "launcher_options": [
                {"name": "OptScript", "launcher": "C:\\Tools\\OptScript.exe"},
                {"name": "OptGame", "launcher": "C:\\Game\\DemoGame.exe"},
                {"name": "OptPy", "script_process_name": "pythonw.exe"},
            ],
        }}}
        derived = _make_demo(tmp_dir, app_config=cfg, files={"cfg": demo_file})
        names = derived._script_process_names()
        check("推导名单含配置里的脚本名", "cfgscript.exe" in names, names)
        check("推导名单含启动器选项的脚本 exe", "optscript.exe" in names, names)
        check("推导名单不含游戏本体", "demogame.exe" not in names, names)
        check("推导名单不含 app 级启动器 stub", "launcherstub.exe" not in names, names)
        check("推导名单剔除 pythonw 外壳", "pythonw.exe" not in names, names)
        r = _with_procs(["LauncherStub.exe"], lambda: derived.running_reason())
        check("只开着官方启动器不锁", r == "", r)
        r = _with_procs(["OptScript.exe"], lambda: derived.running_reason())
        check("选项脚本 exe 在跑 → 锁", "optscript.exe" in r.lower(), r)
        r = _with_procs(["pythonw.exe"], lambda: derived.running_reason())
        check("任意 pythonw 进程不误锁", r == "", r)

        # ok-hna 类：app_config 把游戏本体同时记成 script_process_name / game
        hna_cfg = {"apps": {"DemoApp": {
            "script_process_name": "DemoGame.exe",
            "game": {"process_name": "DemoGame.exe"},
            "_discovery": {"game_process_name": "DemoGame.exe"},
        }}}
        same = _make_demo(tmp_dir, app_config=hna_cfg, files={"cfg": demo_file})
        same_names = same._script_process_names()
        check("与游戏同名的 script_process_name 被剔除（适配器显式脚本名保留）",
              "demogame.exe" not in same_names and "demoscript.exe" in same_names, same_names)
        r = _with_procs(["DemoGame.exe"], lambda: same.running_reason())
        check("同名游戏进程只开着不锁", r == "", r)

        # 真实适配器关键名单
        bg = BetterGIConfigAdapter(app_config={}, files={"onedragon": tmp_dir / "x.json"})
        bg_names = bg._script_process_names()
        check("BetterGI：锁 BetterGI.exe 不锁 YuanShen.exe",
              "bettergi.exe" in bg_names and "yuanshen.exe" not in bg_names, bg_names)
        sp = OkSpConfigAdapter(app_config={}, files={"one_dragon": tmp_dir / "x.json"})
        sp_names = sp._script_process_names()
        check("ok-sp：python 脚本无名字可锁，游戏本体归 game_process_names",
              sp_names == () and "SilverPalaceClient-Win64-Shipping.exe" in sp.game_process_names,
              (sp_names, sp.game_process_names))
        hna = OkHnaConfigAdapter(app_config={"apps": {"NexusAnima": {
            "script_process_name": "NexusAnima.exe",
            "game": {"process_name": "NexusAnima.exe"},
        }}}, files={"daily": tmp_dir / "x.json"})
        check("ok-hna：游戏开着不锁（靠任务登记锁）", hna._script_process_names() == (),
              hna._script_process_names())
        m7 = March7thConfigAdapter(app_config={"apps": {"HonkaiStarRail": {
            "launcher_options": [{"name": "March7th", "script_process_name": "March7th Assistant.exe"}],
        }}}, files={"config": tmp_dir / "x.yaml"})
        check("March7th：选项 script_process_name 计入", "march7th assistant.exe" in m7._script_process_names(),
              m7._script_process_names())
        check("所有注册适配器都改用 script/game 分离契约",
              all(hasattr(cls, "script_process_names") and hasattr(cls, "game_process_names")
                  and not hasattr(cls, "extra_process_names") for cls in ADAPTER_CLASSES))

        # 写入路径：任务在跑拒绝写且文件不变；释放后可写
        backups = tmp_dir / "backups"
        with patch.object(stamina_base, "CONFIG_BACKUP_DIR", backups):
            tok = script_activity.begin_task("DemoApp", label="演示 · DemoScript")
            try:
                adapter.write({"on": True})
                check("任务在跑时 write 拒绝", False)
            except ConfigError as exc:
                check("任务在跑时 write 拒绝且文件不变",
                      "正在运行" in str(exc) and json.loads(demo_file.read_text(encoding="utf-8"))["on"] is False,
                      str(exc))
            finally:
                script_activity.end_task(tok)
            with patch.object(psutil, "process_iter", lambda *a, **k: []):
                res = adapter.write({"on": True})
            check("任务结束后可正常写入",
                  res.get("ok") is True and json.loads(demo_file.read_text(encoding="utf-8"))["on"] is True,
                  res)
            check("写入产生备份到测试目录", backups.is_dir() and any(backups.rglob("*.bak")),
                  list(backups.rglob("*")) if backups.exists() else [])

            # 本轮拉起的脚本进程还活着（任务登记已释放）仍锁
            script_activity.track_process("DemoApp", ProcessSnapshot(
                pid=os.getpid(), name=psutil.Process().name(), create_time=psutil.Process().create_time()))
            r = _with_procs([], lambda: adapter.running_reason())
            check("任务结束但本轮脚本进程还活着 → 仍锁", "仍在运行" in r, r)
            script_activity.reset()
    check("测试后登记表已清空", script_activity.busy_reason("DemoApp") == "")


def test_wiring():
    print("[3] 运行时接线与界面文案锚点")
    ctrl_src = (PROJECT_ROOT / "src/game_auto/runtime/automation_controller.py").read_text(encoding="utf-8")
    mod_src = (PROJECT_ROOT / "src/game_auto/runtime/controller/module_mode.py").read_text(encoding="utf-8")
    base_src = (PROJECT_ROOT / "src/game_auto/services/stamina_configs/base.py").read_text(encoding="utf-8")
    qml_src = (PROJECT_ROOT / "src/game_auto/ui/qml/views/StaminaConfigView.qml").read_text(encoding="utf-8")
    check("execute_task_outcome 登记任务运行", "script_activity.begin_task(" in ctrl_src)
    check("execute_task_outcome finally 注销任务", "script_activity.end_task(activity_token)" in ctrl_src)
    check("启动后登记本轮脚本进程快照", "script_activity.track_process(app_name" in ctrl_src)
    check("模块 runner 进程登记", "script_activity.track_process(" in mod_src
          and "ProcessSupervisor.snapshot_pid(session.pid)" in mod_src)
    check("守卫先查运行登记再按脚本名兜底",
          base_src.find("from ..script_activity import busy_reason") < base_src.find("_script_process_names()"),
          "顺序不对")
    check("QML 说明只开着游戏不影响", "只开着游戏不影响" in qml_src)
    check("QML 不再写「脚本/游戏正在运行」旧口径", "脚本/游戏正在运行" not in qml_src)


def main():
    test_activity_registry()
    test_adapter_guard()
    test_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}): {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
