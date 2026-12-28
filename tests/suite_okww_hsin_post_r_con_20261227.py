"""2026-12-27：心锁守 Hsin 自定义轴「R2 后满协奏直接切，缺协奏才补 A」回归。

背景：nympheon v1.0.1 原版 `_post_r_normal_step()` 在 R2 确认后无条件连点普攻
2.65s + 0.25s 收招，之后第一次读协奏——R2 本身已经把协奏打满时也白打一套 A4。
本地补丁改为：
  1. 收尾前先查真实协奏（沿用 `_full_con()` 连续三帧 1.0），已满直接交守、一下 A 不打；
  2. 未满才连点，且每拍后再查协奏，途中打满立即收招交守，不再死磕 2.65s 剩余预算；
  3. 处决打断未完成连段后 elapsed 归零重计；若处决已把协奏补满，下一步直接交守；
  4. 10-31 本地补丁 `H2_R2_GAP = 0.5`（R2 前等下一波刷新）保持不变。

测试方式：直接 compile + exec 生效目录下的真实 `Hsin.py`，只把外部基类
`NativeHsin` 换成提供时钟/点击/协奏读取桩的假基类；不覆写被测类的 `_post_r_normal_step` /
`_raw_con` / `_full_con` / `perform_everything` / `perform` / `_enter_finisher`。
本机 `data/okww` 不在版本库内：文件不存在时（如 GitHub CI）打印 SKIP 并以 0 退出。
"""

import json
import logging
import shutil
import subprocess
import sys
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEAM_DIR = (
    PROJECT_ROOT
    / "data/okww/ok-ww-v3.8.26/data/apps/ok-ww/working/configs/custom_teams"
    / "Hsin__ShoreKeeper__Suoming"
)
PATCH_FILE = PROJECT_ROOT / "tools/okww_patches/hsin_post_r_full_con_skip.patch"

FAILS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  PASS {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {extra}")


class FakeNativeHsin:
    """最小基类桩：只提供框架通用方法，不含任何收尾/交棒业务逻辑。"""

    def __init__(self, task, index=0, char_name="char_hsin", **kwargs):
        self.task = task
        self.index = index
        self.char_name = char_name
        self.confidence = 1.0
        self.ring_index = 0
        self.char_type = "main"
        self.buff_time = 0.0
        self.logger = logging.getLogger(f"hsin_test_{index}_{id(self)}")
        self.current_con = 0.0
        self.has_intro = False
        self.has_sub_dps_intro = False
        self.in_liberation = False
        self.lib2_cast_this_turn = False
        self.is_current_char = True
        self.clock = None  # 由 harness 注入 list，单位秒

    def sleep(self, sec, check_combat=True):
        sec = max(0.0, float(sec))
        self.task.sleeps.append(round(sec, 6))
        self.task.sleep_calls.append((round(sec, 6), bool(check_combat)))
        self.clock[0] += sec

    def check_combat(self):
        return None

    def time_elapsed_accounting_for_freeze(self, start):
        return self.clock[0] - start

    def add_freeze_duration(self, began, duration):
        return None

    def record_liberation_use(self):
        return None

    def record_resonance_use(self):
        return None

    def is_e_forte_full(self):
        return False

    def click_liberation(self, **kwargs):
        return False

    def send_liberation_key(self, **kwargs):
        return None

    def send_resonance_key(self, **kwargs):
        return None

    def switch_out(self, con_full=False):
        self.is_current_char = False

    def perform(self):
        return self.perform_everything()


class FakeSuoming:
    char_name = "char_suoming"
    index = 2
    round_phase = "hsin_late"
    is_current_char = False
    _guard_until = 0.0

    def __init__(self, task):
        self.task = task
        self.handoffs = []
        self.break_flag = False
        self.break_action = None
        self.on_break_calls = 0

    def handoff_from_hsin(self, *a, **kw):
        return False

    def resume_hsin_handoff(self, source):
        return False

    def recover_hsin_handoff(self, source):
        return False

    def break_ready(self, source):
        return self.break_flag

    def perform_ready_break(self, source):
        self.on_break_calls += 1
        self.break_flag = False
        if callable(self.break_action):
            self.break_action()
        return True

    def handoff_to_keeper_from_hsin(self, source):
        con = self.task.get_current_con()
        if con == 1:
            self.handoffs.append(con)
            # 交棒成功即切到守岸人槽位（index=1）
            self.task.active_index = 1
            source.switch_out(con_full=True)
            return True
        return False


class FakeTask:
    def __init__(self, clock, con_values):
        self.clock = clock
        self.con_values = list(con_values)
        self._con_cursor = 0
        self.clicks = []
        self.sleeps = []
        self.sleep_calls = []
        self.active_index = 0
        self.hsin = None
        self.suoming = FakeSuoming(self)
        self.keeper = types.SimpleNamespace(char_name="char_shorekeeper", index=1)
        self.chars = [self.hsin, self.keeper, self.suoming]
        self.use_liberation = True

    def set_con_values(self, values):
        self.con_values = list(values)
        self._con_cursor = 0

    def get_current_con(self):
        idx = min(self._con_cursor, len(self.con_values) - 1)
        self._con_cursor += 1
        return self.con_values[idx]

    def in_team(self):
        if self.active_index == -1:
            return (False, -1, 0.0)
        return (True, self.active_index, 1.0)

    def next_frame(self):
        self.clock[0] += 0.02

    def click(self, down_time=0.08):
        self.clicks.append((round(self.clock[0], 4), down_time))
        self.clock[0] += down_time

    def check_health_bar(self):
        return True

    def available(self, *args, **kwargs):
        return False

    def has_cd(self, *args, **kwargs):
        return False

    def find_one(self, *args, **kwargs):
        return False


def load_hsin_class():
    """把真实自定义 Hsin.py 编译执行到隔离命名空间，返回 (类, 虚拟时钟)。"""
    clock = [1000.0]
    fake_native = FakeNativeHsin
    fake_time = types.SimpleNamespace(time=lambda: clock[0])

    src_mod = types.ModuleType("src")
    labels_mod = types.ModuleType("src.Labels")
    labels_mod.Labels = types.SimpleNamespace(
        hsin_lib2="lib2", hsin_h2="h2", hsin_lib1="lib1", hsin_h1="h1"
    )
    char_mod = types.ModuleType("src.char")
    native_hsin_mod = types.ModuleType("src.char.Hsin")
    native_hsin_mod.Hsin = fake_native

    keys = ["src", "src.Labels", "src.char", "src.char.Hsin"]
    saved = {k: sys.modules.get(k) for k in keys}
    try:
        sys.modules["src"] = src_mod
        sys.modules["src.Labels"] = labels_mod
        sys.modules["src.char"] = char_mod
        sys.modules["src.char.Hsin"] = native_hsin_mod
        path = TEAM_DIR / "Hsin.py"
        code = path.read_text(encoding="utf-8")
        ns = {"__name__": "ok_ww_custom_hsin_regression", "__file__": str(path)}
        exec(compile(code, str(path), "exec"), ns)
        cls = ns["Hsin"]
        # 模块里的 time 全部指向虚拟时钟，避免真实 sleep / 墙钟抖动
        cls._module_time = fake_time
        for fn_name in dir(cls):
            fn = getattr(cls, fn_name)
            if callable(fn) and getattr(fn, "__globals__", None) is not None:
                fn.__globals__["time"] = fake_time
        return cls, clock
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def make_hsin(cls, clock, con_values):
    task = FakeTask(clock, con_values)
    h = cls(task, index=0, char_name="char_hsin")
    h.clock = clock
    task.hsin = h
    task.chars[0] = h
    h._complete = True
    h.h2_completed = True
    h.lib2_cast_this_turn = True
    h._entry_done = True
    return h, task


def run_post_r_until_done(h, max_steps=500):
    steps = 0
    while not h._post_r_normal_step():
        steps += 1
        if steps > max_steps:
            raise AssertionError(f"_post_r_normal_step 超过 {max_steps} 次仍未完成")
    return steps


def test_full_con_at_entry_skips_all_attacks(cls, clock):
    print("[1] R2 后已满协奏：一下 A 都不打，直接交守")
    h, task = make_hsin(cls, clock, [1.0])
    h.perform_everything()
    check("协奏已满时零普攻点击", len(task.clicks) == 0, task.clicks)
    check("直接发起对守岸人的交棒", task.suoming.handoffs == [1], task.suoming.handoffs)
    check("交守成功触发 switch_out 清理本次上场状态",
          h._post_r_normals is None and task.active_index == 1, (h._post_r_normals, task.active_index))


def test_point_99_not_treated_as_full(cls, clock):
    print("[2] 0.99 协奏不能冒充满协奏，仍会补 A")
    h, task = make_hsin(cls, clock, [0.99])
    done = h._post_r_normal_step()
    check("0.99 时不宣告收尾完成", done is False, done)
    check("0.99 时实际打出了普攻", len(task.clicks) == 1, task.clicks)
    check("未误交棒给守岸人", task.suoming.handoffs == [], task.suoming.handoffs)


def test_mid_combo_full_con_stops_early(cls, clock):
    print("[3] 初读未满才开打，连点第 2 拍打满协奏后立即收招（不跑满 2.65s）")
    # 读数顺序：第1次初读 0.80 → A1 后读 0.85 → 第2次进循环读 0.90 → A2 后读 1.0 → _full_con 三次 1.0
    h, task = make_hsin(cls, clock, [0.80, 0.85, 0.90, 1.0, 1.0, 1.0])
    steps = run_post_r_until_done(h)
    check("只打了 2 下普攻就满协奏", len(task.clicks) == 2, task.clicks)
    check("累计输入预算约 0.50s，远小于 2.65s", abs(h._post_r_normals["elapsed"] - 0.50) < 1e-6,
          h._post_r_normals)
    tail_sleeps = [s for s in task.sleeps if abs(s - h.POST_R_NORMAL_TAIL) < 1e-6]
    check("未执行 0.25s 末段收招干等", len(tail_sleeps) == 0, task.sleeps)
    h.perform_everything()
    check("随后满协奏正常交守", task.suoming.handoffs == [1], task.suoming.handoffs)
    check("全流程少于 6 步（证明没打满整套 A4）", steps <= 4, steps)


def test_never_full_runs_full_budget_and_idempotent(cls, clock):
    print("[4] 始终不满协奏：按原 2.65s + 0.25s 预算跑完，完成后幂等")
    h, task = make_hsin(cls, clock, [0.5])
    run_post_r_until_done(h)
    elapsed = h._post_r_normals["elapsed"]
    check("累计输入达到完整预算且不过冲一拍以上",
          h.POST_R_NORMAL_TIME <= elapsed <= h.POST_R_NORMAL_TIME + h.ATTACK_INTERVAL + 1e-6,
          elapsed)
    check("执行了一次 0.25s 末段收招 sleep",
          sum(1 for s in task.sleeps if abs(s - h.POST_R_NORMAL_TAIL) < 1e-6) == 1, task.sleeps)
    clicks_after = len(task.clicks)
    again = h._post_r_normal_step()
    check("done 后重复调用直接 True 且不再发 A",
          again is True and len(task.clicks) == clicks_after, (again, task.clicks))


def test_break_resets_unfinished_combo(cls, clock):
    print("[5] 处决打断未完成连段：elapsed 归零；若处决补满协奏则下一步直接完成不白打")
    h, task = make_hsin(cls, clock, [0.4])
    # 先打两拍让 elapsed=0.5（未完成）
    h._post_r_normal_step()
    h._post_r_normal_step()
    check("处决前已积累未完成进度", abs(h._post_r_normals["elapsed"] - 0.5) < 1e-6
          and h._post_r_normals["done"] is False, h._post_r_normals)

    # 制造处决：下一次 perform_everything 的 _frame→check_combat 触发 _BreakReady；
    # 处决动作给心补满协奏
    task.suoming.break_flag = True

    def on_break():
        # 处决耗时 1.2s（虚拟时钟），并把协奏补满
        clock[0] += 1.2
        task.set_con_values([1.0])

    task.suoming.break_action = on_break
    h.perform()
    check("处决确实被执行了一次", task.suoming.on_break_calls == 1, task.suoming.on_break_calls)
    check("处决打断后 elapsed 已清零", h._post_r_normals["elapsed"] == 0.0, h._post_r_normals)

    clicks_before = len(task.clicks)
    h.perform_everything()
    check("处决补满协奏后直接交守、零新增普攻",
          len(task.clicks) == clicks_before and task.suoming.handoffs == [1],
          (len(task.clicks), clicks_before, task.suoming.handoffs))


def test_break_still_needs_con_reruns_full_budget(cls, clock):
    print("[6] 处决后仍未满协奏：从 0 重新打满 2.65s，不沿用打断前旧进度")
    h, task = make_hsin(cls, clock, [0.4])
    for _ in range(4):
        h._post_r_normal_step()  # elapsed = 1.0
    task.suoming.break_flag = True
    task.suoming.break_action = None  # 处决不加协奏，仍保持 0.4
    h.perform()
    check("处决后 elapsed 清零", h._post_r_normals["elapsed"] == 0.0, h._post_r_normals)
    run_post_r_until_done(h)
    elapsed = h._post_r_normals["elapsed"]
    check("重新累计满 2.65s 预算（而不是只补剩余 1.65s）",
          elapsed >= h.POST_R_NORMAL_TIME, elapsed)


def test_h2_r2_gap_and_file_consistency(cls, clock):
    print("[7] H2_R2_GAP=0.5 保留、双文件一致、team.json 说明与补丁恢复")
    h, task = make_hsin(cls, clock, [0.5])
    h.h2_completed = False
    task.sleeps.clear()
    task.sleep_calls.clear()
    h._enter_finisher("回归测试")
    check("H2_R2_GAP 常量仍为 0.5", cls.H2_R2_GAP == 0.5, cls.H2_R2_GAP)
    check("R2 前仍固定 sleep(0.5, check_combat=False)",
          (0.5, False) in task.sleep_calls, task.sleep_calls)

    p_py = TEAM_DIR / "Hsin.py"
    p_imp = TEAM_DIR / "Hsin.import.py"
    check("Hsin.py 与 Hsin.import.py 字节一致（防漂移提示/导出旧码）",
          p_imp.is_file() and p_py.read_bytes() == p_imp.read_bytes())

    manifest = json.loads((TEAM_DIR / "team.json").read_text(encoding="utf-8"))
    desc = manifest.get("description", "")
    check("team.json 说明已同步为满协奏直接切/未满才补 A",
          "心终结 R 后协奏已满直接 Q 切守" in desc
          and "心终结 R 后补普攻，满协奏再 Q 切守" not in desc)

    orig = TEAM_DIR / "Hsin.py.bak_20261031"
    if not orig.is_file() or not PATCH_FILE.is_file():
        check("本地基线/补丁文件就绪", False, f"orig={orig.is_file()} patch={PATCH_FILE.is_file()}")
        return
    tmp_dir = PROJECT_ROOT / ".temp" / f"hsin_patch_test_{id(cls)}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    try:
        shutil.copyfile(orig, tmp_dir / "Hsin.py")
        proc = subprocess.run(
            ["git", "apply", str(PATCH_FILE)],
            cwd=tmp_dir, capture_output=True, text=True,
        )
        check("git apply 补丁在 v1.0.1 原版上干净应用", proc.returncode == 0, proc.stderr)
        patched = (tmp_dir / "Hsin.py").read_text(encoding="utf-8")
        current = p_py.read_text(encoding="utf-8")
        check("补丁恢复结果与当前 Hsin.py 完全一致", patched == current)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main():
    logging.basicConfig(level=logging.CRITICAL)
    if not (TEAM_DIR / "Hsin.py").is_file():
        print(f"SKIP: 本机未安装心锁守自定义轴目录（{TEAM_DIR}），非本地补丁环境，跳过。")
        return 0
    cls, clock = load_hsin_class()
    test_full_con_at_entry_skips_all_attacks(cls, clock)
    test_point_99_not_treated_as_full(cls, clock)
    test_mid_combo_full_con_stops_early(cls, clock)
    test_never_full_runs_full_budget_and_idempotent(cls, clock)
    test_break_resets_unfinished_combo(cls, clock)
    test_break_still_needs_con_reruns_full_budget(cls, clock)
    test_h2_r2_gap_and_file_consistency(cls, clock)
    if FAILS:
        print(f"\nFAILED: {len(FAILS)} -> {', '.join(FAILS)}")
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
