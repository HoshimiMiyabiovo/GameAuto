"""2026-12-27：绯洛穗（Hiyuki__Lucilla__Suisui）自定义轴「原地罚站」本地补丁回归。

背景（实机日志 2026-12-27 22:44~22:50 取证）：
  1. 穗穗启动轴在 `has_misty` 后只跑 `wait_forte3()`，`if not opening:` 把
     `wait_r_ready()` / `top_up_con()` 挡在循环轴专用——首轮三格满但 R 能量差一截时
     直接 `liberation not ready at R time, leaving without field` 裸切洛瑟菈，领域没开出来；
  2. 洛瑟菈 `charge_once` 在 E 冷却时只 `sleep(0.15)` 原地干站，首轮没拿到穗穗延奏
     （`target=3`）而 R 在冷却时一路站到 7.2s `CHARGE_TIME_OUT` 才空切，协奏只有 0.16~0.65。

本地补丁（生效目录 `Suisui.py` / `Lucilla.py`，并同步 `.import.py`）：
  1. 启动轴放开 `wait_r_ready()` + `top_up_con()`，沿用函数内部的濯雨时剩余窗口保护
     （`R_MISTY_RESERVE=6s` / `LIB_CAST_RESERVE=3s`）与 `R_READY_WAIT=2s` 上限；
  2. `charge_once` 在 E 冷却时改打蓄力重击（`E_CD_HEAVY_TIME`，对齐内置 1.4s）回能量/协奏；
     `perform_combat` 在 R 亮起（`liberation_available()`）且 E 冷却时即使 `e_count` 未满
     也直接尝试开 R（`check_r_fired` 严格确认，失败退一格继续重击补，不干站）。

测试方式：直接 compile + exec 生效目录下的真实 `.py`，只在 exec 期间临时注入假
`src.Labels` / `src.char.BaseChar` 模块（exec 后立即恢复 `sys.modules`），时钟替换被测模块
自己 globals 里的 `time`，不修改全局 `time` 模块、不覆写被测方法（除明确隔离外部切人/UI 读屏的桩）。
本机 `data/okww` 不在版本库内：文件不存在时（如 GitHub CI）打印 SKIP 并以 0 退出。
"""

import json
import logging
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEAM_DIR = (
    PROJECT_ROOT
    / "data/okww/ok-ww-v3.8.26/data/apps/ok-ww/working/configs/custom_teams"
    / "Hiyuki__Lucilla__Suisui"
)
SUISUI_PATCH = PROJECT_ROOT / "tools/okww_patches/feiluosui_suisui_anti_stall.patch"
LUCILLA_PATCH = PROJECT_ROOT / "tools/okww_patches/feiluosui_lucilla_anti_stall.patch"
BACKUP_DIR = PROJECT_ROOT / "data/backups/okww_custom_teams_20261227/Hiyuki__Lucilla__Suisui"
ORIG_ZIP = (
    PROJECT_ROOT
    / "data/reference/ok-ww-char-code_20261104/codes/Hiyuki_Lucilla_Suisui_楽山_1.1.1.zip"
)

FAILS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  PASS {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {extra}")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, sec):
        self.t += max(0.0, float(sec))


class FakeLabels:
    suisui_e1 = "suisui_e1"
    suisui_forte2 = "suisui_forte2"
    suisui_forte3 = "suisui_forte3"


class SwitchPriority:
    NO = 0
    MUST = 400


class Elements:
    ICE = 1


class FakeBaseChar:
    """最小 BaseChar 桩：只提供框架通用入口，全部转发到 task 或记录状态。"""

    def __init__(self, task, index=0, char_name="char_test", **kwargs):
        self.task = task
        self.index = index
        self.char_name = char_name
        self.confidence = 1.0
        self.ring_index = kwargs.get("ring_index", -1)
        self.char_type = kwargs.get("char_type", "")
        self.buff_time = kwargs.get("buff_time", 0.0)
        self.logger = logging.getLogger(f"feiluosui_test_{char_name}_{id(self)}")
        if not self.logger.handlers:
            self.logger.addHandler(logging.NullHandler())
        self.current_con = 0.0
        self.has_intro = kwargs.get("has_intro", False)
        self.is_current_char = True
        self.is_main_dps = False
        self.is_healer = False
        self.last_switch_in_time = 0.0
        self.last_outro_time = -1.0
        self.intro_motion_freeze_duration = 1.0

    def sleep(self, sec, check_combat=True):
        self.task.sleep(sec)

    def time_elapsed_accounting_for_freeze(self, start, intro_motion_freeze=False):
        return self.task.now() - start

    def send_resonance_key(self):
        self.task.on_press_e()

    def send_echo_key(self):
        self.task.sent_keys.append("Q")

    def send_liberation_key(self):
        self.task.on_press_r()

    def switch_next_char(self, free_intro=None, **kwargs):
        self.task.switched_out.append(("framework", self.char_name, free_intro))

    def switch_out(self, con_full=False):
        self.is_current_char = False

    def is_con_full(self):
        return self.task.con >= 0.999

    def get_current_con(self):
        return self.task.con

    def liberation_available(self):
        return self.task.r_ready

    def resonance_available(self):
        return self.task.e_ready

    def click_liberation(self, wait_if_cd_ready=0, click_f=True):
        if self.task.r_ready and self.task.r_castable:
            self.task.r_ready = False
            self.task.r_cast_count += 1
            self.task.advance(4.2)
            self.task.con = 1.0
            return True
        return False

    def check_outro(self):
        return None

    def is_mouse_forte_full(self):
        return self.task.mouse_forte_full

    def record_liberation_use(self):
        return None

    def record_resonance_use(self):
        return None

    def get_liberation_key(self):
        return "R"

    def get_resonance_key(self):
        return "E"

    def flying(self):
        return False

    def wait_down(self):
        return None


def load_class(py_path, cls_name, clock):
    """exec 真实轴文件并返回 (class, module_globals_dict)，exec 后恢复 sys.modules。"""
    fake_modules = {
        "src": types.ModuleType("src"),
        "src.Labels": types.SimpleNamespace(Labels=FakeLabels),
        "src.char": types.ModuleType("src.char"),
        "src.char.BaseChar": types.SimpleNamespace(
            BaseChar=FakeBaseChar, SwitchPriority=SwitchPriority, Elements=Elements
        ),
    }
    saved = {k: sys.modules.get(k) for k in fake_modules}
    try:
        sys.modules.update(fake_modules)
        code = compile(py_path.read_text(encoding="utf-8"), str(py_path), "exec")
        ns = {"__name__": f"okww_test_{cls_name}", "__file__": str(py_path)}
        exec(code, ns)
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    ns["time"] = types.SimpleNamespace(time=clock.time, sleep=clock.sleep)
    return ns[cls_name], ns


# ---------------- 穗穗假游戏 ----------------


class SuiTask:
    def __init__(self, clock, e_ready_delay=2.0):
        self.clock = clock
        self.sent_keys = []
        self.switched_out = []
        self.taps = 0
        self.mouse_held = False
        self.con = 0.95
        self.r_ready = True
        self.r_castable = True
        self.r_cast_count = 0
        self.e_ready_delay = e_ready_delay
        self.e_cast_at = None
        self.start_t = clock.time()
        self.in_team_val = (True, 0, 0)
        self.chars = []

    def now(self):
        return self.clock.time()

    def advance(self, sec):
        self.clock.sleep(sec)

    def sleep(self, sec):
        self.clock.sleep(sec)

    def mouse_down(self):
        self.mouse_held = True

    def mouse_up(self):
        self.mouse_held = False

    def send_key(self, k):
        self.sent_keys.append(f"key{k}")

    def on_press_e(self):
        if self.e_cast_at is None and (self.now() - self.start_t) >= self.e_ready_delay:
            self.e_cast_at = self.now()

    def in_team(self):
        return self.in_team_val

    def find_one(self, label, threshold=0.75):
        if label == FakeLabels.suisui_e1:
            return self.e_cast_at is None and (self.now() - self.start_t) >= self.e_ready_delay
        if label in (FakeLabels.suisui_forte2, FakeLabels.suisui_forte3):
            return self.e_cast_at is not None
        return False

    def get_current_con(self):
        return self.con

    def next_frame(self):
        return None

    def add_freeze_duration(self, *args):
        return None

    def wait_until(self, cond, time_out=1.0):
        if cond():
            return True
        self.clock.sleep(time_out)
        return cond()


def make_suisui(cls, clock):
    task = SuiTask(clock)
    sui = cls(task, index=0, char_name="char_suisui")
    luc = types.SimpleNamespace(
        index=1, char_name="char_lucilla", is_current_char=False, has_intro=False, is_main_dps=False
    )
    dps = types.SimpleNamespace(
        index=2, char_name="char_hiyuki", is_current_char=False, has_intro=False, is_main_dps=True
    )
    task.chars = [sui, luc, dps]

    # 只隔离外部切人耗时与数字键确认，不替换 wait_forte3 / wait_r_ready / top_up_con / cast_field
    def fake_dps_touch():
        clock.sleep(1.2)
        return "ok"

    sui.dps_touch = fake_dps_touch
    sui.switch_to_index = lambda idx, timeout=None, resend=None: (clock.sleep(0.1) or True)
    sui.handoff_to = lambda target, has_intro: task.switched_out.append(
        ("direct", target.char_name, has_intro)
    )
    # 三格回路在假游戏里立即判满（本组测试聚焦三格满之后的 R 能量与协奏段）
    sui.forte3_available = lambda: True
    orig_tap = sui.tap_attack

    def counted_tap():
        task.taps += 1
        orig_tap()

    sui.tap_attack = counted_tap
    return sui, task


# ---------------- 洛瑟菈假游戏 ----------------


class LucTask:
    def __init__(self, clock, has_intro):
        self.clock = clock
        self.sent_keys = []
        self.switched_out = []
        self.con = 0.9
        self.e_cd = 0.0
        self.e_ready = True
        self.r_ready = False
        self.impression = 50.0 if has_intro else 0.0
        self.heavy_count = 0
        self.e_hold_count = 0
        self.hud_off_until = 0.0
        self.r_cast_count = 0
        self.liberation_cd = 0.0
        self.use_liberation = True
        self.mouse_held = False
        self.mouse_forte_full = True
        self.executor = types.SimpleNamespace(interaction=None, check_enabled=lambda **kw: None)
        self._down_at = 0.0
        self.heavy_impression = 50.0  # 假游戏规则：蓄力重击给 50 印象，便于在 7.2s 预算内验证开 R

    def now(self):
        return self.clock.time()

    def advance(self, sec):
        dt = max(0.0, float(sec))
        self.clock.sleep(dt)
        if self.e_cd > 0:
            self.e_cd = max(0.0, self.e_cd - dt)
            if self.e_cd == 0:
                self.e_ready = True
        if self.hud_off_until and self.now() >= self.hud_off_until:
            self.hud_off_until = 0.0

    def sleep(self, sec):
        self.advance(sec)

    def next_frame(self):
        self.advance(0.03)

    def mouse_down(self):
        self.mouse_held = True
        self._down_at = self.clock.time()

    def mouse_up(self):
        held = self.clock.time() - self._down_at if self.mouse_held else 0.0
        self.mouse_held = False
        if held >= 0.5:
            self.heavy_count += 1
            self.impression = min(150.0, self.impression + self.heavy_impression)
            self.con = min(1.0, self.con + 0.12)
            if self.impression >= 150.0 and self.liberation_cd <= 0:
                self.r_ready = True

    def get_cd(self, name):
        if name == "resonance":
            return self.e_cd
        if name == "liberation":
            return self.liberation_cd
        return 0.0

    def in_team(self):
        if self.hud_off_until and self.now() < self.hud_off_until:
            return (False, 0, 0)
        return (True, 1, 1)

    def wait_until(self, cond, time_out=0.2):
        return cond()


def make_lucilla(cls, clock, has_intro=True):
    task = LucTask(clock, has_intro)
    luc = cls(task, index=1, char_name="char_lucilla", has_intro=has_intro)
    orig_md, orig_mu = task.mouse_down, task.mouse_up

    def md():
        orig_md()

    def mu():
        orig_mu()

    task.mouse_down, task.mouse_up = md, mu

    def fake_hold_resonance(duration, tap_r=False):
        task.advance(duration)
        task.e_cd = 16.0
        task.e_ready = False
        task.impression = min(150.0, task.impression + 50.0)
        task.con = min(1.0, task.con + 0.05)
        luc.e_release = clock.time()
        if task.impression >= 150.0 and task.liberation_cd <= 0:
            task.r_ready = True
        task.e_hold_count += 1
        return duration

    luc.hold_resonance = fake_hold_resonance

    def on_press_r():
        if task.r_ready and task.liberation_cd <= 0:
            task.r_ready = False
            task.impression = 0.0
            task.liberation_cd = 25.0
            task.r_cast_count += 1
            task.hud_off_until = task.now() + 0.9  # HUD 隐藏 0.9s（>HUD_OFF_HOLD 0.5s）

    task.on_press_r = on_press_r
    luc.tap_key_quiet = lambda key, fallback=True: (task.on_press_r(), clock.sleep(0.01), True)[2]
    # 只跳过变身段长演出与协奏收尾外部等待，保留 R 放出确认与 perform_combat 主循环
    luc.transform_after_cast = lambda cast_at, how: (clock.sleep(2.0), True)[1]
    luc.fill_con = lambda: (setattr(task, "con", 1.0) or True)
    return luc, task


# ---------------- 测试用例 ----------------


def test_suisui_opening_tops_up_r_and_con(cls, clock):
    print("[1] 穗穗启动轴：三格满但 R 能量/协奏差一截 -> 补 A 到 R 亮并开领域带变奏切洛瑟菈")
    clock.t = 1000.0
    sui, task = make_suisui(cls, clock)
    task.r_ready = False
    task.con = 0.70
    orig_tap = sui.tap_attack

    def tap_and_progress():
        orig_tap()
        task.con = min(1.0, task.con + 0.03)
        if task.taps >= 8:  # 模拟首轮差约 1 秒普攻的能量，A 8 下后 R 亮
            task.r_ready = True

    sui.tap_attack = tap_and_progress
    sui.hold_axis(opening=True)
    check("启动轴 R 能量补满后成功开出领域（未裸切）", task.r_cast_count == 1,
          (task.r_cast_count, task.taps))
    check("首轮确实通过普攻补了 R 能量（A >= 8 下）", task.taps >= 8, task.taps)
    check("放 R 前协奏补到了门槛以上", task.con >= 1.0 - 1e-6, task.con)
    check("离场带变奏（intro=True）交棒给洛瑟菈",
          ("direct", "char_lucilla", True) in task.switched_out, task.switched_out)


def test_suisui_wait_r_ready_cap_and_not_idle(cls, clock):
    print("[2] 穗穗 wait_r_ready：R 一直不亮时受 R_READY_WAIT 封顶，且全程在打 A 而非干站")
    clock.t = 1000.0
    sui, task = make_suisui(cls, clock)
    task.r_ready = False
    sui.misty_start = clock.time()  # 濯雨时刚开始（剩 15s，窗口充足）
    t0 = clock.time()
    ok = sui.wait_r_ready()
    elapsed = clock.time() - t0
    check("R 一直不亮返回 False", ok is False, ok)
    check("等待时长受 R_READY_WAIT 封顶（<= 上限 + 一拍）",
          elapsed <= sui.R_READY_WAIT + 0.15, (elapsed, sui.R_READY_WAIT))
    check("等待期间在持续点普攻而不是 sleep 干站", task.taps >= 3, task.taps)


def test_suisui_misty_window_guards(cls, clock):
    print("[3] 穗穗窗口剩余保护：濯雨时不足 R_MISTY_RESERVE / LIB_CAST_RESERVE 时立即停手")
    clock.t = 1000.0
    sui, task = make_suisui(cls, clock)
    task.r_ready = False
    task.con = 0.50
    # 剩 5.0s：低于 R_MISTY_RESERVE(6s)，高于 LIB_CAST_RESERVE(3s)
    sui.misty_start = clock.time() - (sui.MISTY_WINDOW - 5.0)
    ok = sui.wait_r_ready()
    check("剩 5s（<=6s）时 wait_r_ready 一下 A 都不打直接放弃",
          ok is False and task.taps == 0, (ok, task.taps))
    # 剩 2.5s：低于 LIB_CAST_RESERVE(3s)
    sui.misty_start = clock.time() - (sui.MISTY_WINDOW - 2.5)
    t0 = clock.time()
    ok_con = sui.top_up_con()
    elapsed = clock.time() - t0
    check("剩 2.5s（<=3s）时 top_up_con 不补 A 且迅速返回（只花读协奏 settle）",
          ok_con is False and task.taps == 0 and elapsed < 0.4, (ok_con, task.taps, elapsed))


def test_suisui_loop_axis_unchanged(cls, clock):
    print("[4] 穗穗循环轴：原「补 R 能量 + 补协奏 + 放领域」行为不回退")
    clock.t = 1000.0
    sui, task = make_suisui(cls, clock)
    sui.has_intro = True
    task.r_ready = False
    orig_tap = sui.tap_attack

    def tap_s4():
        orig_tap()
        if task.taps >= 6:
            task.r_ready = True

    sui.tap_attack = tap_s4
    sui.do_perform()
    check("循环轴补 A 后照常开出领域", task.r_cast_count == 1 and task.taps >= 6,
          (task.r_cast_count, task.taps))


def test_lucilla_charge_once_heavy_instead_of_idle_sleep(cls, clock):
    print("[5] 洛瑟菈 charge_once：E 冷却时打蓄力重击（~1.4s 按住）而非 sleep(0.15) 干站")
    clock.t = 1000.0
    luc, task = make_lucilla(cls, clock, has_intro=True)
    task.e_ready = False
    task.e_cd = 15.0
    orig_sleep = luc.sleep
    sleeps = []

    def record_sleep(sec, check_combat=True):
        sleeps.append(round(float(sec), 4))
        orig_sleep(sec, check_combat)

    luc.sleep = record_sleep
    e_count_before = luc.e_count
    t0 = clock.time()
    luc.charge_once(fire_r=False)
    elapsed = clock.time() - t0
    check("E 冷却时实际打出了蓄力重击", task.heavy_count == 1, task.heavy_count)
    check("重击按住时长在蓄力重击有效区间（1.2~1.6s），不是 0.15s 空睡",
          1.2 <= elapsed <= 1.6, elapsed)
    check("E 冷却重击不触发 0.15s 干等 sleep", 0.15 not in sleeps, sleeps)
    check("重击不虚构 e_count 追光计数、不误置 e_swallowed",
          luc.e_count == e_count_before and luc.e_swallowed is False, (luc.e_count, luc.e_swallowed))


def test_lucilla_e_cd_fills_impression_and_casts_r_before_timeout(cls, clock):
    print("[6] 洛瑟菈 E 冷却重击攒满印象：即使 e_count 未满也在 7.2s 内开出 R 交棒")
    clock.t = 1000.0
    luc, task = make_lucilla(cls, clock, has_intro=False)
    task.impression = 0.0
    task.e_ready = False
    task.e_cd = 15.0  # E 开场就在长 CD（被吞/前一波用过），e_count=0，target=3
    t0 = clock.time()
    charge_done_at = {}
    orig_plib = luc.perform_liberation

    def wrapped_plib():
        charge_done_at.setdefault("t", clock.time() - t0)
        return orig_plib()

    luc.perform_liberation = wrapped_plib
    ok = luc.perform_combat()
    charge_elapsed = charge_done_at.get("t")
    check("E 冷却期间通过重击打满了印象并放出 R", task.r_cast_count == 1 and ok is True,
          (task.r_cast_count, ok, task.heavy_count))
    check("重击次数 >= 3（确实靠重击攒满而非碰巧）", task.heavy_count >= 3, task.heavy_count)
    check("充能阶段耗时明显小于 CHARGE_TIME_OUT(7.2s)，没有干站到超时",
          charge_elapsed is not None and charge_elapsed < luc.CHARGE_TIME_OUT - 1.5,
          charge_elapsed)
    check("放出 R 并交棒后标记 free_intro=True", len(task.switched_out) == 1
          and task.switched_out[0][2] is True, task.switched_out)


def test_lucilla_r_fail_rollback_uses_heavy(cls, clock):
    print("[7] 洛瑟菈 R 失败退一格后 E 仍冷却：继续重击补印象，第二次开 R 成功")
    clock.t = 1000.0
    luc, task = make_lucilla(cls, clock, has_intro=True)
    task.impression = 100.0
    task.r_ready = True  # 先亮 R 让循环进 perform_liberation 分支（失败后 E 冷却又 R 没亮）
    task.e_ready = False
    task.e_cd = 14.0
    # 第一次 perform_liberation 模拟失败（消耗掉 R 亮状态），第二次走真实 perform_liberation
    orig_perform_lib = luc.perform_liberation
    calls = {"n": 0}

    def flaky_lib():
        calls["n"] += 1
        if calls["n"] == 1:
            task.r_ready = False  # 第一次没放出去，回到 E 冷却充能路径
            return False
        return orig_perform_lib()

    luc.perform_liberation = flaky_lib
    ok = luc.perform_combat()
    check("第一次 R 失败后进行了退格重攒且第二次成功放出 R",
          calls["n"] == 2 and ok is True and task.r_cast_count == 1,
          (calls["n"], ok, task.r_cast_count))
    check("退格重攒阶段靠重击补了印象（heavy_count >= 1），没有干站",
          task.heavy_count >= 1, task.heavy_count)


def test_file_sync_team_json_and_patch_restore(cls, clock):
    print("[8] .py/.import.py 同步、team.json 说明与补丁恢复一致性")
    for name in ("Suisui.py", "Lucilla.py"):
        p_py = TEAM_DIR / name
        p_imp = TEAM_DIR / name.replace(".py", ".import.py")
        check(f"{name} 与对应 .import.py 字节一致",
              p_imp.is_file() and p_py.read_bytes() == p_imp.read_bytes())

    manifest = json.loads((TEAM_DIR / "team.json").read_text(encoding="utf-8"))
    desc = manifest.get("description", "")
    check("team.json 说明已记录 12-27 防罚站本地补丁",
          "本地补丁(12-27 防罚站)" in desc, manifest.get("version"))

    if not (SUISUI_PATCH.is_file() and LUCILLA_PATCH.is_file()):
        check("补丁文件存在", False, (SUISUI_PATCH, LUCILLA_PATCH))
        return

    tmp_dir = PROJECT_ROOT / ".temp" / f"feiluosui_patch_test_{os.getpid()}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    try:
        # 原版基线优先取改前备份，其次取工坊 v1.1.1 原 zip（二者已验证字节相同）
        for name in ("Suisui.py", "Lucilla.py"):
            bak = BACKUP_DIR / name
            if bak.is_file():
                shutil.copyfile(bak, tmp_dir / name)
            elif ORIG_ZIP.is_file():
                import zipfile

                with zipfile.ZipFile(ORIG_ZIP) as zf:
                    (tmp_dir / name).write_bytes(zf.read(name))
            else:
                check(f"{name} 本地原版基线可用（备份或工坊 zip）", False)
                return

        env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(tmp_dir.parent))
        for patch_file in (SUISUI_PATCH, LUCILLA_PATCH):
            proc = subprocess.run(
                ["git", "-c", "core.autocrlf=false", "apply", str(patch_file)],
                cwd=str(tmp_dir), env=env, capture_output=True, text=True,
            )
            check(f"{patch_file.name} 在 v1.1.1 原版上干净应用", proc.returncode == 0, proc.stderr)

        for name in ("Suisui.py", "Lucilla.py"):
            patched = (tmp_dir / name).read_text(encoding="utf-8")
            current = (TEAM_DIR / name).read_text(encoding="utf-8")
            check(f"补丁恢复后的 {name} 与当前生效代码一致", patched == current)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main():
    logging.basicConfig(level=logging.CRITICAL)
    if not ((TEAM_DIR / "Suisui.py").is_file() and (TEAM_DIR / "Lucilla.py").is_file()):
        print(f"SKIP: 本机未安装绯洛穗自定义轴目录（{TEAM_DIR}），非本地补丁环境，跳过。")
        return 0
    clock = Clock()
    sui_cls, _ = load_class(TEAM_DIR / "Suisui.py", "Suisui", clock)
    luc_cls, _ = load_class(TEAM_DIR / "Lucilla.py", "Lucilla", clock)
    test_suisui_opening_tops_up_r_and_con(sui_cls, clock)
    test_suisui_wait_r_ready_cap_and_not_idle(sui_cls, clock)
    test_suisui_misty_window_guards(sui_cls, clock)
    test_suisui_loop_axis_unchanged(sui_cls, clock)
    test_lucilla_charge_once_heavy_instead_of_idle_sleep(luc_cls, clock)
    test_lucilla_e_cd_fills_impression_and_casts_r_before_timeout(luc_cls, clock)
    test_lucilla_r_fail_rollback_uses_heavy(luc_cls, clock)
    test_file_sync_team_json_and_patch_restore(sui_cls, clock)
    if FAILS:
        print(f"\nFAILED: {len(FAILS)} -> {', '.join(FAILS)}")
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
