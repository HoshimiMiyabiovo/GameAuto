"""蓝色星原：外部悠悠采集器（yoyo-gate）启停与 data.json 监视回归（2026-12-27）。

覆盖纯逻辑三条不变量：
1. 用户自备 exe 的校验（空/非 exe/不存在都明确拒绝）；
2. 启动前拍基线——启动前就存在的旧 data.json 不触发自动导入；
3. 新写出的 data.json 必须连续两轮快照一致才交出，处理后推进基线，同会话再写仍能识别。

真实 ShellExecuteExW/UAC 与 WinDivert 驱动不在套件里跑（launcher/存活/终止全部注入假函数）。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.gacha import azur_promilia_yoyo_runner as R  # noqa: E402

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  PASS {name}")
        return
    FAILURES.append(name)
    print(f"  FAIL {name}  {detail}")


def _make_exe(directory: Path) -> Path:
    exe = directory / "yoyo-gate-inner.exe"
    exe.write_bytes(b"MZ")
    return exe


def _runner(exe: Path, state: dict, calls: list, launcher_result: tuple | None = None):
    def launcher(path: str, workdir: str):
        calls.append(("launch", path, workdir))
        if launcher_result is not None:
            return launcher_result
        return True, 4321, ""

    def alive(pid: int) -> bool:
        return bool(state.get(pid, False))

    def terminator(pid: int):
        calls.append(("terminate", pid))
        state[pid] = False
        return True, ""

    return R.AzurYoyoRunner(
        str(exe), launcher=launcher, is_alive=alive, terminator=terminator,
    )


def test_validate_exe() -> None:
    print("\n[1] exe 校验：空 / 非 exe / 不存在 都明确拒绝")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        exe = _make_exe(root)
        check("接受 .exe 并返回绝对路径", R.validate_exe(str(exe)) == exe)
        check("接受带引号路径", R.validate_exe(f'"{exe}"') == exe)
        cases = [
            ("", "未选择"),
            (str(root / "readme.txt"), ".exe"),
            (str(root / "missing.exe"), "找不到"),
        ]
        for bad, keyword in cases:
            try:
                R.validate_exe(bad)
                check(f"拒绝 {bad!r}", False, "未抛异常")
            except R.AzurYoyoError as exc:
                check(f"拒绝 {bad!r}", keyword in str(exc), str(exc))
        check("候选 data.json 在 exe 同目录",
              R.data_candidates(exe) == [root / "data.json"], str(R.data_candidates(exe)))


def test_start_baseline_and_stable_detect() -> None:
    print("\n[2] 启动拍基线 / 两轮稳定才交 / 处理完推进基线")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        exe = _make_exe(root)
        data = root / "data.json"
        data.write_text('{"format":"yoyo-data","old":1}', encoding="utf-8")
        state = {4321: True}
        calls: list = []
        runner = _runner(exe, state, calls)

        ok, message = runner.start()
        check("启动成功", ok, message)
        check("拉起所选 exe 且工作目录为 exe 目录",
              calls[0] == ("launch", str(exe), str(exe.parent)), str(calls))
        check("running=True 且拿到 PID", runner.running is True and runner.pid == 4321)
        check("启动前旧 data.json 不触发自动导入", runner.poll_new_data() is None)

        data.write_text('{"format":"yoyo-data","new":22222}', encoding="utf-8")
        check("第一次看到新内容先等稳定", runner.poll_new_data() is None)
        got = runner.poll_new_data()
        check("连续两轮快照一致才交出路径", got == data, str(got))
        runner.mark_data_handled(got)
        check("已处理文件不重复交", runner.poll_new_data() is None)

        data.write_text('{"format":"yoyo-data","again":333333}', encoding="utf-8")
        check("同会话再次写入先等稳定", runner.poll_new_data() is None)
        got2 = runner.poll_new_data()
        check("处理完基线推进后新内容仍可识别", got2 == data, str(got2))

        ok, message = runner.stop()
        check("停止调用终止器并清 PID",
              ok and runner.pid == 0 and ("terminate", 4321) in calls, str(calls))
        check("停止后 running=False", runner.running is False)


def test_failures_and_empty_file() -> None:
    print("\n[3] UAC 取消 / 启动失败不误报；空文件不当成数据")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        exe = _make_exe(root)
        state: dict = {}
        calls: list = []
        runner = _runner(exe, state, calls, launcher_result=(False, 0, "已取消 UAC 提权，未启动悠悠采集器"))
        ok, message = runner.start()
        check("启动失败返回 False 与可读原因", ok is False and "UAC" in message, message)
        check("启动失败不留下 PID / running=False", runner.pid == 0 and runner.running is False)

        data = root / "data.json"
        data.write_text("", encoding="utf-8")
        runner2 = _runner(exe, {4321: True}, [])
        runner2.start()
        check("空 data.json 不交出", runner2.poll_new_data() is None and runner2.poll_new_data() is None)
        data.write_text('{"format":"yoyo-data","ok":1}', encoding="utf-8")
        runner2.poll_new_data()
        check("写完整后仍要两轮稳定", runner2.poll_new_data() == data)


def main() -> int:
    test_validate_exe()
    test_start_baseline_and_stable_detect()
    test_failures_and_empty_file()
    print("\n" + "=" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
