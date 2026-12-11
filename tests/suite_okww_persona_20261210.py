"""2026-12-10 鸣潮「轴透明拟人化」（persona）回归。

背景：12-10 先把旧 humanize（CPS 节流+抖动）整块删了——它把普攻填充的**均值**
从原生约 10 CPS 砍到 5~7.5，所有状态门控步骤（技能释放/切人/填协奏）跟着变慢，
buff 窗口按墙钟走，于是"一轮轴被拖长、buff 掉光还没打完"。

本套件锁住新方案的口径：
  1. 配置解析/夹取；缺文件或 enabled=false = 插件完全不安装（默认关闭）；
  2. 只抖预览普攻填充：状态门控函数（click_resonance/switch_next_char/...）一律不碰；
  3. 零均值 + 相位债务：累计偏差 ≤ max_debt_ms，长时间平均节奏 = 原生；
  4. 负样本记成 credit，由后续 sleep 抵扣；绝不出现负数 sleep；
  5. check_interval 门槛抖动同样是零均值、有界；
  6. runner/session/games 接线静态锁（含"不再有 humanize"）。

跑法：.venv\\Scripts\\python.exe tests\\suite_okww_persona_20261210.py
"""

import io
import json
import sys
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tools" / "okww_module"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import persona  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeTimeModule:
    """替身 time：monotonic/sleep 都落到 FakeClock。"""

    def __init__(self, clock):
        self._clock = clock
        self.monotonic = clock.__dict__.get("_monotonic") or (lambda: clock.now)
        self.sleep = clock.sleep


class SeqRandom:
    """按序吐出固定 uniform 值（-1..1 之间），用来构造确定性样本。"""

    def __init__(self, values):
        self.values = list(values)
        self.index = 0

    def uniform(self, low, high):
        value = self.values[self.index % len(self.values)]
        self.index += 1
        mid = (low + high) / 2.0
        half = (high - low) / 2.0
        return mid + value * half


def _settings(**overrides):
    data = {"enabled": True, "jitter": 0.12, "max_debt_ms": 30, "base_interval": 0.1}
    data.update(overrides)
    return persona.settings_from_dict(data)


def test_settings():
    print("[1] 配置解析与默认关闭")
    settings = _settings(target=1)
    check("默认 jitter 0.12", settings.jitter == 0.12, settings.jitter)
    clamped = persona.settings_from_dict({"jitter": 9, "max_debt_ms": 9999, "base_interval": 0})
    check("jitter 夹到 0.5", clamped.jitter == 0.5, clamped.jitter)
    check("max_debt_ms 夹到 500", clamped.max_debt_ms == 500.0, clamped.max_debt_ms)
    check("base_interval 夹到 0.02", clamped.base_interval == 0.02, clamped.base_interval)
    check("缺文件 = 不安装", persona.load_settings(str(PROJECT_ROOT / "data" / "nope.json")).enabled is False)
    tmp = PROJECT_ROOT / ".temp" / "persona_off.json"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps({"enabled": False}), encoding="utf-8")
    check("enabled=false = 不安装", persona.load_settings(str(tmp)).enabled is False)
    check("install() 未启用返回 None", persona.install(str(tmp)) is None)
    tmp.unlink(missing_ok=True)


def test_frame_context():
    print("[2] 只抖普攻填充，状态门控循环一律不碰")
    jitter = persona.PersonaJitter(_settings(), rng=SeqRandom([0.5]))

    def _probe(jitter, **overrides):
        kwargs = {"x": -1, "y": -1, "name": None, "key": "left", "move": False}
        kwargs.update(overrides)
        return jitter.should_jitter(**kwargs)

    def continues_normal_attack():
        return _probe(jitter)

    def normal_attack_until_can_switch():
        return _probe(jitter)

    def click_resonance():
        return _probe(jitter)

    def switch_next_char():
        return _probe(jitter)

    def continues_normal_attack_calling_resonance():
        def click_resonance():
            return _probe(jitter)

        return click_resonance()

    def unrelated():
        return _probe(jitter)

    check("continues_normal_attack 要抖", continues_normal_attack() is True)
    check("normal_attack_until_can_switch 要抖", normal_attack_until_can_switch() is True)
    check("click_resonance 不抖", click_resonance() is False)
    check("switch_next_char 不抖", switch_next_char() is False)
    check("填充里调技能分支也不抖", continues_normal_attack_calling_resonance() is False)
    check("无关函数不抖", unrelated() is False)
    check("带坐标不抖", _probe(jitter, x=100, y=200) is False)
    check("点名元素不抖", _probe(jitter, name="button") is False)
    check("右键不抖", _probe(jitter, key="right") is False)
    check("move 不抖", _probe(jitter, move=True) is False)


def test_zero_mean_and_debt():
    print("[3] 零均值 + 相位债务（累计偏差有界）")
    clock = FakeClock()
    original_time = persona.time
    persona.time = types.SimpleNamespace(sleep=clock.sleep, monotonic=lambda: clock.now)
    try:
        settings = _settings(base_interval=0.1, jitter=0.12, max_debt_ms=30)
        jitter = persona.PersonaJitter(settings, rng=__import__("random").Random(7))
        cycles = 600
        # 真实顺序：click() 里补睡/记 credit → 调用方 sleep(0.1) 被 persona 抵扣
        for _ in range(cycles):
            jitter.apply_click()
            clock.sleep(jitter.adjust_sleep(0.1))
        check("抖动确实发生", jitter.jittered > cycles * 0.5, jitter.jittered)
        check("峰值相位不超过上限", jitter.peak_debt <= settings.max_debt + 1e-6, jitter.peak_debt)
        check("累计债务回到零附近", abs(jitter.debt) <= settings.max_debt + 1e-6, jitter.debt)
        total = clock.now
        drift = total - cycles * 0.1
        check("总时长不漂（≤ max_debt）", abs(drift) <= settings.max_debt + 1e-6, drift)
    finally:
        persona.time = original_time


def test_credit_repayment():
    print("[4] 负样本记 credit，由后续 sleep 抵扣，绝不睡负数")
    clock = FakeClock()
    original_time = persona.time
    persona.time = types.SimpleNamespace(sleep=clock.sleep, monotonic=lambda: clock.now)
    try:
        settings = _settings(base_interval=0.1, jitter=0.12, max_debt_ms=30)
        jitter = persona.PersonaJitter(settings, rng=SeqRandom([-1.0]))
        jitter.apply_click()
        check("负样本不落 sleep", clock.sleeps == [], clock.sleeps)
        check("credit 记上欠账", abs(jitter.credit - 0.012) < 1e-9, jitter.credit)
        shortened = jitter.adjust_sleep(0.1)
        check("后续 sleep 被抵扣", abs(shortened - (0.1 - 0.012)) < 1e-9, shortened)
        check("抵扣后 credit 清零", jitter.credit < 1e-9, jitter.credit)
        check("不会把 sleep 压成负数", jitter.adjust_sleep(0.0) == 0.0)
        jitter.credit = 5.0
        check("欠账超长也只扣到 0", jitter.adjust_sleep(0.1) == 0.0)
    finally:
        persona.time = original_time


def test_interval_gate():
    print("[5] check_interval 门槛抖动同样零均值有界")

    def continues_normal_attack():
        return jitter.adjust_interval(0.1)

    settings = _settings(jitter=0.12, max_debt_ms=30)
    jitter = persona.PersonaJitter(settings, rng=__import__("random").Random(3))
    samples = [continues_normal_attack() for _ in range(2000)]
    mean = sum(samples) / len(samples)
    check("门槛均值≈原生 0.1", abs(mean - 0.1) < 0.0015, mean)
    check("样本有起伏（非恒定）", len(set(round(s, 6) for s in samples)) > 10)
    check("门槛不为负", all(s > 0 for s in samples))
    check("门槛债务有界", abs(jitter.debt) <= settings.max_debt + 1e-6, jitter.debt)

    def click_resonance():
        return jitter.adjust_interval(0.1)

    before = jitter.gate_calls
    click_resonance()
    check("状态门控里不动门槛", jitter.gate_calls == before)


def test_install_behavior():
    print("[6] 安装后：填充调用被抖、状态门控调用不抖")
    clock = FakeClock()
    original_time = persona.time
    persona.time = types.SimpleNamespace(sleep=clock.sleep, monotonic=lambda: clock.now)

    class FakeTask:
        def __init__(self):
            self.calls = []
            self.last_click_time = 0.0
            self.reject = False

        def click(self, x=-1, y=-1, move_back=False, name=None, interval=-1, move=False,
                  down_time=0.01, after_sleep=0, key="left"):
            if self.reject:
                return False
            self.calls.append((x, y, name, key, move))
            return True

        def sleep(self, timeout):
            clock.sleep(timeout)
            return True

        def check_interval(self, interval):
            return True

    fake_src = types.ModuleType("src")
    fake_task_pkg = types.ModuleType("src.task")
    # ok-ww 里 src.task.BaseWWTask 是一个模块，类同名：照实镜像
    fake_task_pkg.BaseWWTask = types.SimpleNamespace(BaseWWTask=FakeTask)
    fake_src.task = fake_task_pkg
    saved = {name: sys.modules.get(name) for name in ("src", "src.task")}
    sys.modules["src"] = fake_src
    sys.modules["src.task"] = fake_task_pkg
    saved_active = persona._ACTIVE
    try:
        settings = persona.install_with_settings(_settings(), rng=SeqRandom([1.0]))
        first_click_impl = FakeTask.click
        task = FakeTask()

        # 用真实函数名调用，让插件按栈判上下文（和引擎里的调用形式一致）
        def continues_normal_attack():
            return task.click()

        def normal_attack_until_can_switch():
            return task.click(interval=0.1)

        def click_resonance():
            return task.click()

        continues_normal_attack()
        check("填充点击后有补睡", sum(clock.sleeps) > 0, clock.sleeps)
        clock.sleeps.clear()
        normal_attack_until_can_switch()
        check("门槛循环的填充点击同样被抖", sum(clock.sleeps) > 0, clock.sleeps)
        clock.sleeps.clear()
        click_resonance()
        check("状态门控点击零延迟", clock.sleeps == [], clock.sleeps)
        # 欠账只在填充 sleep 里还：状态门控的 sleep 必须原样放行。
        # 函数名必须与引擎真实调用链上的函数同名——插件是按栈上的 co_name 判上下文的。
        def click_resonance():
            task.sleep(0.1)

        def continues_normal_attack():
            task.sleep(0.1)

        persona.task_metrics(task)  # 确保 task 已绑定 jitter
        task._gameauto_persona.credit = 0.02
        clock.sleeps.clear()
        click_resonance()
        check("状态门控里的 sleep 不被抵扣", abs(clock.sleeps[0] - 0.1) < 1e-9, clock.sleeps)
        task._gameauto_persona.credit = 0.02
        clock.sleeps.clear()
        continues_normal_attack()
        check("填充里的 sleep 抵扣欠账", abs(clock.sleeps[0] - 0.08) < 1e-9, clock.sleeps)

        # 被 check_interval 拒掉的点击不算一次填充，不能记账/补睡
        def normal_attack():
            return task.click()

        task.reject = True
        before_metrics = persona.task_metrics(task)
        clock.sleeps.clear()
        normal_attack()
        check("空转点击不补睡", clock.sleeps == [], clock.sleeps)
        check("空转点击不记账",
              persona.task_metrics(task).get("clicks") == before_metrics.get("clicks"),
              persona.task_metrics(task))
        task.reject = False
        metrics = persona.task_metrics(task)
        check("指标里有 jittered", metrics.get("jittered", 0) >= 1, metrics)
        check("settings 已生效", settings.enabled and settings.jitter == 0.12)
        persona.install_with_settings(settings)
        check("重复安装幂等（不重复包装）", FakeTask.click is first_click_impl)
        check("插件已标记安装", getattr(FakeTask, "_gameauto_persona_installed", False) is True)
    finally:
        persona.time = original_time
        persona._ACTIVE = saved_active
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def test_static_wiring():
    print("[7] runner / session / 档案接线")
    runner_src = (PROJECT_ROOT / "tools" / "okww_module" / "runner.py").read_text(encoding="utf-8")
    session_src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "okww_module_session.py").read_text(encoding="utf-8")
    wuwa_src = (PROJECT_ROOT / "src" / "game_auto" / "games" / "wuwa.py").read_text(encoding="utf-8")
    example = PROJECT_ROOT / "tools" / "okww_module" / "persona.example.json"
    check("runner 接受 --persona-config", '"--persona-config"' in runner_src)
    check("runner 有安装入口", "def _install_persona" in runner_src and "self._install_persona()" in runner_src)
    check("runner 结果带 persona 指标", '"persona": persona_metrics' in runner_src)
    check("session 按 ok-ww 才默认加载", 'runtime_name == "ok-ww"' in session_src and '"persona.json"' in session_src)
    check("session 透传 --persona-config", '"--persona-config"' in session_src)
    check("session 结果解析 persona", 'result.get("persona")' in session_src)
    check("档案留 persona_config 键", '"persona_config": ""' in wuwa_src)
    check("示例配置默认关闭", example.is_file() and json.loads(example.read_text(encoding="utf-8"))["enabled"] is False)
    check("不再有 humanize 插件", "humanize" not in runner_src.lower() and "humanize" not in session_src.lower())
    disabled = json.loads(example.read_text(encoding="utf-8"))
    check("示例抖动幅度在安全区", 0 < float(disabled["jitter"]) <= 0.2, disabled["jitter"])
    check("示例债务上限在安全区", 0 < float(disabled["max_debt_ms"]) <= 50, disabled["max_debt_ms"])


def main():
    test_settings()
    test_frame_context()
    test_zero_mean_and_debt()
    test_credit_repayment()
    test_interval_gate()
    test_install_behavior()
    test_static_wiring()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
