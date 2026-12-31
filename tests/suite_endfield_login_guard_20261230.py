# -*- coding: utf-8 -*-
"""终末地 ok-ef 周年庆典月卡登录页兜底回归（2026-12-30）。

背景（事故 #1117）：2026-12-30 09:30 WarEchoBothTask 在登录后落在
「周年庆典月卡」全屏页（底部提示「点击领取今日周年庆典月卡奖励」），ok-ef v2.0.50
的 ensure_main 只会 PostMessage 发 ESC / OCR 认「点击空白处继续」「结束拜访」，
空转 400s 抛 `Please start in game world and in team!`；同日三次（09:30/11:32/12:14）。

锁定：
1. OCR 框/正则：能命中实机日志里拆框后的几种文本形态，不误伤「点击空白处继续」等；
2. 检测：底部提示命中优先、右上标题兜底、无匹配返回 None；
3. 动作序列：点提示文字 3 次 → 点屏幕中心 2 次 → 前台 ESC；离开后状态清零；
4. 包装：GameFlowMixin.is_main 套壳幂等，原 is_main 为 True 时不打扰并不触发兜底；
5. 同步：自定义任务同步带 endfield_login_guard.py，装了插件时不写裸 py；
   两份任务模块 import 时都会加载兜底；execute_task 启动前有同步接线；
6. 打包：插件包清单包含兜底模块（同时由 suite_ok_ef_plugin_package_20261227 回归）。

跑法：.venv/Scripts/python.exe tests/suite_endfield_login_guard_20261230.py
"""

import inspect
import importlib.util
import sys
import tempfile
import time
import types
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))
sys.path.insert(0, str(PROJECT_ROOT / "tools" / "ok_ef_tasks"))

from sandbox_temp import install  # noqa: E402

install()

import game_auto.runtime.task_batch_runner as tbr  # noqa: E402
from game_auto.runtime import automation_controller as ac_mod  # noqa: E402

FAILURES: list[str] = []
TASKS_DIR = PROJECT_ROOT / "tools" / "ok_ef_tasks"
GUARD_SOURCE = TASKS_DIR / "endfield_login_guard.py"


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


def _load_guard():
    spec = importlib.util.spec_from_file_location("endfield_login_guard_under_test", GUARD_SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeBox:
    def __init__(self, name):
        self.name = name


class _FakeInteraction:
    def __init__(self):
        self.calls = []
        self.allow = True

    def send_key_down(self, key, foreground=False):
        self.calls.append(("down", key, foreground))
        return self.allow

    def send_key_up(self, key, foreground=False):
        self.calls.append(("up", key, foreground))


class _FakeTask:
    def __init__(self, hint_hits=None, title_hits=None):
        self.hint_hits = list(hint_hits or [])
        self.title_hits = list(title_hits or [])
        self.ocr_calls = []
        self.click_with_alt_calls = []
        self.click_relative_calls = []
        self.logs = []
        self.executor = types.SimpleNamespace(interaction=_FakeInteraction())

    def box_of_screen(self, x, y, to_x=1.0, to_y=1.0, **_):
        return (x, y, to_x, to_y)

    def ocr(self, match=None, box=None, log=False):
        self.ocr_calls.append((match.pattern if hasattr(match, "pattern") else match, box, log))
        # 按传入区域分流：底部提示带返回 hint_hits，其余返回 title_hits
        if box and box[1] >= 0.6:
            return list(self.hint_hits)
        return list(self.title_hits)

    def click_with_alt(self, box, after_sleep=0):
        self.click_with_alt_calls.append((box, after_sleep))

    def click_relative(self, x, y, after_sleep=0):
        self.click_relative_calls.append((x, y, after_sleep))

    def log_info(self, message):
        self.logs.append(("info", message))

    def log_debug(self, message):
        self.logs.append(("debug", message))

    def log_warning(self, message):
        self.logs.append(("warn", message))


def test_patterns_and_boxes():
    print("== OCR 框与匹配词 ==")
    g = _load_guard()
    x1, y1, x2, y2 = g.BOTTOM_HINT_BOX
    check("底部提示带包含实机文字范围",
          0 <= x1 < 0.415 and x2 > 0.583 and y1 <= 0.727 and y2 >= 0.747, g.BOTTOM_HINT_BOX)
    tx1, ty1, tx2, ty2 = g.TOP_TITLE_BOX
    check("右上标题框包含实机标题范围",
          0 <= tx1 < 0.755 and tx2 > 0.896 and ty1 <= 0.287 and ty2 >= 0.333, g.TOP_TITLE_BOX)

    # 12-30 实机日志里出现过的拆框形态（任一段命中即可）
    samples = [
        "点击领取今日周年庆典月卡奖励",
        "今日周年庆典月卡奖励",
        "领取今日周年庆典月卡奖励",
        "日周年庆典月卡奖励",
        "周年庆典月卡",
    ]
    check("匹配实机日志全部拆框形态",
          all(g.HINT_PATTERN.search(s) for s in samples), samples)
    check("匹配词不误伤其它登录提示",
          not any(g.HINT_PATTERN.search(s) for s in
                  ("点击空白处继续", "结束拜访", "点击任意位置继续", "月卡剩余天数 28", "今日月卡奖励")),
          g.HINT_PATTERN.pattern)
    check("标题匹配词只认周年庆典月卡",
          g.TITLE_PATTERN.search("周年庆典月卡") and not g.TITLE_PATTERN.search("月卡剩余天数"))


def test_detect():
    print("== 检测优先级 ==")
    g = _load_guard()
    hint = _FakeBox("hint")
    title = _FakeBox("title")
    task = _FakeTask(hint_hits=[hint], title_hits=[title])
    got = g.detect_login_page(task)
    check("底部提示命中优先返回 hint", got == ("hint", hint), got)
    check("命中提示后不再 OCR 标题框（省时）",
          len(task.ocr_calls) == 1 and task.ocr_calls[0][1] == g.BOTTOM_HINT_BOX, task.ocr_calls)

    task = _FakeTask(hint_hits=[], title_hits=[title])
    got = g.detect_login_page(task)
    check("提示未命中时右上标题兜底", got == ("title", title), got)
    check("两块区域都查了", len(task.ocr_calls) == 2, task.ocr_calls)

    task = _FakeTask()
    check("都不命中返回 None", g.detect_login_page(task) is None)


def test_action_sequence():
    print("== 动作序列：提示文字 → 屏幕中心 → 前台 ESC ==")
    g = _load_guard()
    box = _FakeBox("hint")
    task = _FakeTask()
    for _ in range(3):
        g.handle_login_page(task, ("hint", box))
    check("前 3 次点 OCR 提示文字",
          len(task.click_with_alt_calls) == 3 and len(task.click_relative_calls) == 0
          and not task.executor.interaction.calls,
          (len(task.click_with_alt_calls), len(task.click_relative_calls)))
    check("点击后留了切页等待",
          all(sleep == g.CLICK_SETTLE_SEC for _b, sleep in task.click_with_alt_calls),
          task.click_with_alt_calls)

    g.handle_login_page(task, ("hint", box))
    g.handle_login_page(task, ("hint", box))
    check("第 4~5 次改点屏幕中心",
          len(task.click_with_alt_calls) == 3 and len(task.click_relative_calls) == 2
          and all((x, y) == (0.5, 0.5) for x, y, _s in task.click_relative_calls),
          task.click_relative_calls)
    check("还没动前台 ESC", not task.executor.interaction.calls)

    g.handle_login_page(task, ("hint", box))
    check("第 6 次改发前台 ESC",
          task.executor.interaction.calls == [("down", "esc", True), ("up", "esc", True)],
          task.executor.interaction.calls)
    check("前台 ESC 只记一次说明日志",
          sum(1 for _lv, m in task.logs if "前台 ESC" in m) == 1,
          task.logs)

    # 前台按键不可用（非 PC 输入层/置顶失败）→ 继续点中心，不再试前台 ESC
    task.executor.interaction.allow = False
    before = len(task.click_relative_calls)
    g.handle_login_page(task, ("hint", box))
    check("前台 ESC 不可用时继续点屏幕中心", len(task.click_relative_calls) == before + 1)

    # 只有右上标题命中（无提示文字）→ 不点标题框，直接从屏幕中心开始
    task2 = _FakeTask()
    g.handle_login_page(task2, ("title", _FakeBox("title")))
    check("标题兜底命中不点标题区域，直接点屏幕中心",
          len(task2.click_with_alt_calls) == 0 and len(task2.click_relative_calls) == 1,
          (task2.click_with_alt_calls, task2.click_relative_calls))

    # 离开页面后计数归零并记日志
    g._reset_login_guard_state(task2)
    check("离开页面后计数归零", getattr(task2, g.ATTEMPTS_ATTR, -1) == 0)
    check("离开页面记收尾日志",
          any("已离开周年庆典月卡页" in m for _lv, m in task2.logs), task2.logs)
    logs_before = len(task2.logs)
    g._reset_login_guard_state(task2)
    check("已归零时不重复记日志", len(task2.logs) == logs_before)


def test_install_wrapper():
    print("== GameFlowMixin.is_main 包装 ==")
    g = _load_guard()
    names = [
        "src",
        "src.core",
        "src.core.base_mixin",
        "src.core.base_mixin.game_flow_mixin",
    ]
    saved = {name: sys.modules.get(name) for name in names}
    try:
        src_mod = types.ModuleType("src")
        core_mod = types.ModuleType("src.core")
        mixin_mod = types.ModuleType("src.core.base_mixin")
        flow_mod = types.ModuleType("src.core.base_mixin.game_flow_mixin")

        class GameFlowMixin:
            def is_main(self, esc=False):
                self.original_calls += 1
                return self.next_result

        flow_mod.GameFlowMixin = GameFlowMixin
        src_mod.core = core_mod
        core_mod.base_mixin = mixin_mod
        mixin_mod.game_flow_mixin = flow_mod
        sys.modules.update({
            "src": src_mod,
            "src.core": core_mod,
            "src.core.base_mixin": mixin_mod,
            "src.core.base_mixin.game_flow_mixin": flow_mod,
        })

        check("首次安装返回 True", g.install_login_guard() is True)
        first_wrapper = GameFlowMixin.is_main
        check("重复安装幂等（不再套第二层）",
              g.install_login_guard() is True and GameFlowMixin.is_main is first_wrapper)

        hint = _FakeBox("hint")
        task = _FakeTask(hint_hits=[hint])
        task.next_result = False
        task.original_calls = 0
        # 原 is_main 返回 False + 检测到月卡页 → 包装返回 False 且推进一次点击
        res = GameFlowMixin.is_main(task, esc=True)
        check("原 is_main 返 False 且命中月卡页 → 返回 False 并点击",
              res is False and task.original_calls == 1
              and len(task.click_with_alt_calls) == 1 and task.click_with_alt_calls[0][0] is hint,
              (res, task.original_calls, task.click_with_alt_calls))
        check("传参 esc=True 原样交给上游",
              task.original_calls == 1)

        # 原 is_main 返回 True（已回主世界）→ 不跑 OCR、不点击，并清零历史计数
        task_hint_only = _FakeTask(hint_hits=[])
        task2 = _FakeTask(hint_hits=[hint])
        task2.next_result = True
        task2.original_calls = 0
        task2.__dict__[g.ATTEMPTS_ATTR] = 2
        res2 = GameFlowMixin.is_main(task2)
        check("原 is_main 返 True → 直接 True 且不 OCR/不点击",
              res2 is True and task2.original_calls == 1 and not task2.ocr_calls
              and not task2.click_with_alt_calls and not task2.click_relative_calls,
              (res2, task2.ocr_calls))
        check("回到主界面时清零月卡页尝试计数",
              getattr(task2, g.ATTEMPTS_ATTR, -1) == 0)

        # 原 is_main 返回 False 且不在月卡页 → 返回 False 不动任何输入
        task3 = _FakeTask(hint_hits=[], title_hits=[])
        task3.next_result = False
        task3.original_calls = 0
        res3 = GameFlowMixin.is_main(task3)
        check("不在月卡页时保持上游行为（不点击、不 ESC）",
              res3 is False and task3.original_calls == 1
              and not task3.click_with_alt_calls and not task3.click_relative_calls
              and not task3.executor.interaction.calls, res3)
        check("_FakeTask 未被多余实例污染", task_hint_only.ocr_calls == [])
    finally:
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old

    check("没有上游模块时 install 返回 False 不抛", g.install_login_guard() is False)


def test_sync_and_wiring():
    print("== 同步 / 接线 / 任务模块加载 ==")
    tmp = Path(tempfile.mkdtemp(prefix="ga_ef_login_guard_"))
    war_src = TASKS_DIR / "war_echo_both_task.py"
    mat_src = TASKS_DIR / "material_dispatch_buy_all_task.py"
    got = tbr._ensure_ok_ef_war_echo_task("ArknightsEndfield", None, source=war_src, install_root=tmp)
    ok_tasks = tmp / "data" / "apps" / "ok-ef" / "working" / "ok_tasks"
    check("同步战争回响任务", got == ok_tasks / "war_echo_both_task.py" and Path(got).is_file())
    guard_target = ok_tasks / "endfield_login_guard.py"
    check("同步时一并写入登录页兜底模块",
          guard_target.is_file() and guard_target.read_bytes() == GUARD_SOURCE.read_bytes(),
          str(guard_target))
    guard_target.write_text("# stale\n", encoding="utf-8")
    tbr._ensure_ok_ef_war_echo_task("ArknightsEndfield", None, source=war_src, install_root=tmp)
    check("兜底模块旧内容被覆盖更新", guard_target.read_bytes() == GUARD_SOURCE.read_bytes())

    got_mat = tbr._ensure_ok_ef_material_dispatch_task(
        "ArknightsEndfield", None, source=mat_src, install_root=tmp)
    check("同步物资调度任务",
          got_mat == ok_tasks / "material_dispatch_buy_all_task.py" and Path(got_mat).is_file())

    # sync_ok_ef_custom_tasks：把安装根打桩到临时目录，不碰本机 ok-ef
    tmp2 = Path(tempfile.mkdtemp(prefix="ga_ef_login_guard_all_"))
    original_root_fn = tbr._ok_ef_install_root
    try:
        tbr._ok_ef_install_root = lambda _app: tmp2
        ok = tbr.sync_ok_ef_custom_tasks("ArknightsEndfield", None)
    finally:
        tbr._ok_ef_install_root = original_root_fn
    ok2 = tmp2 / "data" / "apps" / "ok-ef" / "working" / "ok_tasks"
    check("sync_ok_ef_custom_tasks 一次同步两份任务 + 兜底",
          ok is True and all((ok2 / name).is_file() for name in (
              "war_echo_both_task.py", "material_dispatch_buy_all_task.py", "endfield_login_guard.py")),
          sorted(p.name for p in ok2.glob("*.py")) if ok2.is_dir() else "missing")
    check("非终末地 app 直接 True 不写文件",
          tbr.sync_ok_ef_custom_tasks("WutheringWaves", None) is True)

    # 装了插件时不写裸 py（含辅助模块）
    tmp3 = Path(tempfile.mkdtemp(prefix="ga_ef_login_guard_plugin_"))
    plugin = tmp3 / "data" / "apps" / "ok-ef" / "working" / "ok_import" / tbr.OK_EF_PLUGIN_ID
    plugin.mkdir(parents=True)
    (plugin / "manifest.json").write_text(
        '{"file_name": "%s", "script_name": "x", "version": "1.0.0"}' % tbr.OK_EF_PLUGIN_ID,
        encoding="utf-8",
    )
    got_plugin = tbr._ensure_ok_ef_war_echo_task(
        "ArknightsEndfield", None, source=war_src, install_root=tmp3)
    check("已装插件 → 返回插件目录且不写裸任务/兜底",
          got_plugin == plugin
          and not (tmp3 / "data" / "apps" / "ok-ef" / "working" / "ok_tasks" / "war_echo_both_task.py").exists()
          and not (tmp3 / "data" / "apps" / "ok-ef" / "working" / "ok_tasks" / "endfield_login_guard.py").exists(),
          str(got_plugin))

    # 任务模块 import 时加载兜底（稳定标识符接线锚点）
    for source in (war_src, mat_src):
        text = source.read_text(encoding="utf-8")
        check(f"{source.name} 导入并安装登录页兜底",
              "endfield_login_guard" in text and "install_login_guard" in text)
    task_src = inspect.getsource(ac_mod.AutomationController.execute_task_outcome)
    check("execute_task_outcome 启动前同步 ok-ef 自定义任务",
          "sync_ok_ef_custom_tasks" in task_src and "ArknightsEndfield" in task_src)

    # 插件包静态清单：build_plugin 带 EXTRA_FILES
    bp_text = (TASKS_DIR / "build_plugin.py").read_text(encoding="utf-8")
    check("打包脚本把兜底模块列入 EXTRA_FILES",
          'EXTRA_FILES: Tuple[str, ...] = ("endfield_login_guard.py",)' in bp_text)


def test_event_coalesce_and_trigger_throttle():
    print("== communicate.task 节流 / 触发循环节流 ==")
    g = _load_guard()

    class Sig:
        def __init__(self):
            self.calls = []

        def emit(self, *args, **kwargs):
            self.calls.append((args, kwargs))

    sig = Sig()
    check("coalesce_event_signal 安装", g.coalesce_event_signal(sig, 0.15) is True)
    for i in range(50):
        sig.emit(i)
    check("突发 50 次同步只派发首条",
          len(sig.calls) == 1 and sig.calls[0][0] == (0,), sig.calls)
    time.sleep(0.3)
    check("节流窗口结束补发最后一次参数",
          sig.calls[-1][0] == (49,) and len(sig.calls) <= 2, sig.calls)

    time.sleep(0.2)
    before = len(sig.calls)
    for i in (100, 101, 102):
        sig.emit(i)
    check("窗口外突发立即派发首条",
          len(sig.calls) == before + 1 and sig.calls[-1][0] == (100,), sig.calls)
    time.sleep(0.3)
    check("第二次突发收尾为最后参数",
          sig.calls[-1][0] == (102,), sig.calls)

    names = ("ok", "ok.task", "ok.task.TaskExecutor")
    saved = {name: sys.modules.get(name) for name in names}
    try:
        ok_mod = types.ModuleType("ok")
        task_mod = types.ModuleType("ok.task")
        ex_mod = types.ModuleType("ok.task.TaskExecutor")

        class TaskExecutor:
            def trigger_sleep(self):
                interval = self.basic_options.get("Trigger Interval", 1)
                if interval:
                    self.sleep(interval / 1000)

        ex_mod.TaskExecutor = TaskExecutor
        sys.modules.update({
            "ok": ok_mod,
            "ok.task": task_mod,
            "ok.task.TaskExecutor": ex_mod,
        })
        g2 = _load_guard()
        check("安装触发循环节流补丁", g2.install_trigger_loop_throttle_patch() is True)
        check("重复安装幂等", g2.install_trigger_loop_throttle_patch() is False)

        class Exec:
            def __init__(self, interval):
                self.basic_options = {"Trigger Interval": interval}
                self.sleeps = []

            def sleep(self, seconds):
                self.sleeps.append(seconds)

        e = Exec(1)
        TaskExecutor.trigger_sleep(e)
        check("1ms 配置抬到 0.2s 下限", e.sleeps == [0.2], e.sleeps)
        e2 = Exec(500)
        TaskExecutor.trigger_sleep(e2)
        check("大于下限的配置保持原样", e2.sleeps == [0.5], e2.sleeps)
        e3 = Exec(0)
        TaskExecutor.trigger_sleep(e3)
        check("0 配置同样走下限", e3.sleeps == [0.2], e3.sleeps)
    finally:
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old


def main():
    test_patterns_and_boxes()
    test_detect()
    test_action_sequence()
    test_install_wrapper()
    test_sync_and_wiring()
    test_event_coalesce_and_trigger_throttle()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
