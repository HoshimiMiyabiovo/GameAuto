# -*- coding: utf-8 -*-
"""鸣潮「游戏内资源下载」前置闸 wait_text_absent 回归（2026-12-22）。

事故：12-22 鸣潮 4.0 更新日，启动器更新完、「进入游戏」点完之后，客户端还要在
游戏内再下 6.12G 资源包（主界面左下角「正在下载： 1.28G/6.12G」进度条 + 公告
弹窗盖屏）。旧流程直接进「主世界就绪（ESC 唤出终端）」，ESC 全被公告页吃掉、
12 轮全空判失败——一次下载被批次撞 4 轮（#998/#999/#1001/#1003），留 8 张取证
图；12-08（#717/#724）同型已经咬过一轮。

本补丁：新增通用内建动作 ``wait_text_absent``（``foreground_flow_runner.
_act_wait_text_absent``），在主世界就绪前静默轮询等目标文字消失；平时第一轮
就过零开销。两份 flow_configs（真实 + example）的 ``WUWA_VERSION_SHOP`` 在
「登录页确认」与「主世界就绪」之间插入「等待游戏内资源下载完成」步。

本套件锁（纯行为，不碰真 OCR）：
[1] handler 行为：首轮即过 / 连续确认轮数 / OCR 抖动回拉重置 / 超时判失败 /
    done_texts 二选一 / 只配 done_texts 绝不提前放行 / 窗口不可用绝不当「已
    消失」放行 / 缺判据与用户停止的快速失败。
[2] 注册表与 schema 对齐：BUILTIN_ACTIONS / _STEP_ACTION_SPECS / LOCATOR_REQUIRED
    三处同收。
[3] 配置接线：两份 flow_configs 的步骤顺序与关键字段 + validate_flow_config
    零 error（真实 schema 校验，保证白名单/定位入口收口没破）。

跑法：.venv\\Scripts\\python.exe tests\\suite_wuwa_ingame_download_gate_20261222.py
"""

import io
import json
import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.flow_config_schema as fcs  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _logger():
    log = logging.getLogger("test_wuwa_download_gate")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def _ctx(step, stop_check=None):
    return ffr._StepActionContext(
        logger=_logger(),
        flow_key="WUWA_VERSION_SHOP",
        step=step,
        name=step.get("name", "等待游戏内资源下载完成"),
        step_no=6,
        hwnd=1234,
        pid=None,
        scales=[1.0],
        confidences=[0.9],
        stop_check=stop_check,
    )


def _run_handler(step, ocr_side_effect, window_rect=(100, 100, 2020, 1384), stop_check=None):
    """统一跑法：打桩 OCR / sleep / 窗口矩形，返回 (ok, msg, 扫描记录)。"""
    scans = []

    def fake_ocr(logger, hwnd, texts, *args, **kwargs):
        scans.append(list(texts))
        if callable(ocr_side_effect):
            return ocr_side_effect(len(scans), texts)
        return ocr_side_effect

    with mock.patch.object(ffr, "_ocr_locate_in_window", side_effect=fake_ocr), \
            mock.patch.object(ffr, "_window_rect", return_value=window_rect), \
            mock.patch.object(ffr.time, "sleep", lambda s: None):
        ok, msg, hwnd, pid = ffr._act_wait_text_absent(_ctx(step, stop_check))
    return ok, msg, scans


def test_handler_behavior():
    print("[1] handler 行为")
    base = {
        "name": "等待游戏内资源下载完成",
        "action": "wait_text_absent",
        "target_text": "正在下载",
        "absent_confirm_rounds": 2,
        "poll_interval_sec": 15,
        "timeout_sec": 7200,
    }

    # 1a 平时下载条不存在：连续 2 轮不见即过，零开销（只扫 2 次）
    ok, msg, scans = _run_handler(base, ocr_side_effect=None)
    check("1a 平时首轮即过 ok=True", ok is True, msg)
    check("1a 消失语义进文案", "已消失" in msg, msg)
    check("1a 恰好扫 confirm_rounds 轮", len(scans) == 2, len(scans))
    check("1a 探测词来自 target_text", scans and "正在下载" in scans[0], scans)

    # 1b 下载中 → 消失：先见两次忙态再连续 2 轮不见，第 4 次扫描放行
    seq = [(300, 400), (300, 400), None, None]
    ok, msg, scans = _run_handler(base, ocr_side_effect=lambda n, t: seq[n - 1])
    check("1b 下载结束后放行 ok=True", ok is True, msg)
    check("1b 共扫 4 轮", len(scans) == 4, len(scans))

    # 1c OCR 抖动回拉：absent → present → absent → absent，streak 必须被重置
    # （若不重置，第 3 次扫描就误放行——用扫描次数区分）
    seq = [None, (300, 400), None, None]
    ok, msg, scans = _run_handler(base, ocr_side_effect=lambda n, t: seq[n - 1])
    check("1c 抖动后仍不放行到第 4 轮", ok is True and len(scans) == 4, (ok, len(scans)))

    # 1d 一直下载中 → 超时判失败（不误报成功）
    ok, msg, _ = _run_handler({**base, "timeout_sec": 0}, ocr_side_effect=(300, 400))
    check("1d 超时判失败 ok=False", ok is False, msg)
    check("1d 超时语义进文案", "等待超时" in msg, msg)

    # 1e done_texts 二选一：忙态还在但完成标志出现 → 放行
    def done_hit(n, texts):
        return (500, 500) if "重启游戏" in texts else (300, 400)

    ok, msg, _ = _run_handler(
        {**base, "done_texts": ["重启游戏"]}, ocr_side_effect=done_hit)
    check("1e 完成标志优先放行", ok is True and "完成标志" in msg, msg)

    # 1f 只配 done_texts 且永不出现：绝不按「没看到」放行，只超时失败
    ok, msg, _ = _run_handler(
        {"action": "wait_text_absent", "done_texts": ["重启游戏"], "timeout_sec": 0},
        ocr_side_effect=None,
    )
    check("1f 只配 done 等不到不放行", ok is False and "等待超时" in msg, msg)

    # 1g 窗口不可用（None / 最小化 -32000 占位）：绝不当「已消失」放行
    ok, msg, scans = _run_handler(base, ocr_side_effect=None, window_rect=None)
    check("1g rect=None 判失败", ok is False and "窗口不可用" in msg, msg)
    check("1g rect=None 不做 OCR", len(scans) == 0, len(scans))
    ok, msg, _ = _run_handler(
        base, ocr_side_effect=None, window_rect=(-32000, -32000, -31880, -31800))
    check("1g 最小化占位 rect 判失败", ok is False and "窗口不可用" in msg, msg)

    # 1h 两样判据都没配：快速失败，不空转
    ok, msg, _ = _run_handler({"action": "wait_text_absent"}, ocr_side_effect=None)
    check("1h 缺判据快速失败", ok is False and "没有等待判据" in msg, msg)

    # 1i 用户停止：立即让路，不计失败取证语义
    ok, msg, _ = _run_handler(base, ocr_side_effect=None, stop_check=lambda: True)
    check("1i 用户停止即返回", ok is False and "用户已请求停止" in msg, msg)


def test_registry_alignment():
    print("[2] 注册表与 schema 对齐")
    spec = ffr._STEP_ACTION_SPECS.get("wait_text_absent")
    check("2a _STEP_ACTION_SPECS 已登记", spec is not None)
    check("2a 是 custom 形态直方 handler", (
        spec is not None and spec.style == ffr._STYLE_CUSTOM
        and spec.target is ffr._act_wait_text_absent))
    check("2b BUILTIN_ACTIONS 已收", "wait_text_absent" in fcs.BUILTIN_ACTIONS)
    check("2b SUPPORTED_ACTIONS 已收", "wait_text_absent" in fcs.SUPPORTED_ACTIONS)
    check("2c LOCATOR_REQUIRED_ACTIONS 已收", "wait_text_absent" in fcs.LOCATOR_REQUIRED_ACTIONS)


def _load_config(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def test_config_wiring():
    print("[3] 配置接线（真实两份 flow_configs）")
    for label, path in (
        ("flow_configs.json", PROJECT_ROOT / "flow_configs.json"),
        ("flow_configs.example.json", PROJECT_ROOT / "flow_configs.example.json"),
    ):
        cfg = _load_config(path).get("WUWA_VERSION_SHOP")
        names = [s.get("name") for s in (cfg or {}).get("steps", [])]
        i = names.index("等待游戏内资源下载完成") if "等待游戏内资源下载完成" in names else -1
        check(f"[{label}] 步骤已插入", i >= 0)
        if i < 0:
            continue
        check(f"[{label}] 位于登录页确认之后", names[i - 1] == "登录页确认（点击连接）", names[max(0, i - 1)])
        check(f"[{label}] 位于主世界就绪之前", names[i + 1] == "主世界就绪（ESC 唤出终端）", names[i + 1])
        step = cfg["steps"][i]
        check(f"[{label}] action 正确", step.get("action") == "wait_text_absent", step.get("action"))
        check(f"[{label}] target_text 正确", step.get("target_text") == "正在下载", step.get("target_text"))
        check(f"[{label}] on_fail=fail（超时是真故障）", step.get("on_fail") == "fail", step.get("on_fail"))
        check(f"[{label}] timeout_sec=7200", step.get("timeout_sec") == 7200, step.get("timeout_sec"))
        check(f"[{label}] absent_confirm_rounds=2", step.get("absent_confirm_rounds") == 2)
        issues = fcs.validate_flow_config(cfg, "WUWA_VERSION_SHOP", check_templates=False)
        errs = [x for x in issues if x.level == fcs.LEVEL_ERROR]
        check(f"[{label}] schema 校验零 error", not errs, fcs.format_issues(errs) if errs else "")


def main():
    test_handler_behavior()
    test_registry_alignment()
    test_config_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
