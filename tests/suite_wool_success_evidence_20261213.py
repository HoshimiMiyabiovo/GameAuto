# -*- coding: utf-8 -*-
"""薅羊毛「成功取证」回归（2026-12-13）。

要回答的问题：判成功那一刻，屏幕上到底写着什么？
失败有 record_failure 截图，成功过去只有一行 `领取核验通过: ...` 日志——
12-13 小浣熊给出「点击后显示处理中 → 按已受理处理」这种自证后，日志已经
不足以证明"领到了"。这里给成功也落帧 + 当帧 OCR 原文。

覆盖：
1. wool_success_stem：`<日期>_<流程>_<步骤>` 命名、非法字符、长度
2. should_capture_wool_success：只认薅羊毛终验步；wool_open_close_app 不落帧；
   非羊毛流程不落帧；没传 cfg/index 时退回动作口径
3. capture_wool_success：落到 WOOL_SUCCESS_DIR、文件名主干透传、OCR 原文带回、
   落帧异常不外抛
4. run_flow 接线：步骤成功后调用；open_close 步骤不调用；异常不影响流程
"""

import io
import inspect
import logging
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.flow_diagnostics as fd  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("suite_wool_success_evidence")
LOGGER.addHandler(logging.NullHandler())
LOGGER.propagate = False


def check(label, cond, detail=None):
    mark = "PASS" if cond else "FAIL"
    print(f"  {mark} {label}" + (f"  -> {detail}" if not cond and detail is not None else ""))
    if not cond:
        FAILURES.append(label)


def _cfg_with_steps(*actions):
    return {"steps": [{"name": f"step{i}", "action": a} for i, a in enumerate(actions)]}


def test_stem():
    print("[1] 文件名主干：<日期>_<流程>_<步骤>")
    stem = fd.wool_success_stem("20261213", "raccoon", "领取每日积分")
    check("日期_流程大写_步骤中文", stem == "20261213_RACCOON_领取每日积分", stem)

    messy = fd.wool_success_stem("20261213", "RACCOON", "核验 今日/已领*")
    check("非法字符压成下划线", messy == "20261213_RACCOON_核验_今日_已领", messy)

    long_step = fd.wool_success_stem("20261213", "LINGXI", "步骤" * 30)
    check("步骤名截到 20 字以内", len(long_step.split("_", 2)[2]) <= 20, long_step)

    empty = fd.wool_success_stem("", "", "")
    check("空参数不炸并落 unknown", empty.count("unknown") >= 1, empty)


def test_should_capture():
    print("[2] 落帧范围：只认终验步，open_close / 非羊毛流程不落")
    raccoon_cfg = _cfg_with_steps("wait_template", "raccoon_claim_daily", "wool_open_close_app")
    check(
        "RACCOON 领取步(index=1) 要落帧",
        fd.should_capture_wool_success("RACCOON", "raccoon_claim_daily", 1, raccoon_cfg),
    )
    check(
        "RACCOON 等待主界面(index=0) 不落帧",
        not fd.should_capture_wool_success("RACCOON", "wait_template", 0, raccoon_cfg),
    )
    check(
        "wool_open_close_app 一律不落帧",
        not fd.should_capture_wool_success("RACCOON", "wool_open_close_app", 2, raccoon_cfg),
    )
    check(
        "非羊毛流程不落帧",
        not fd.should_capture_wool_success("GENSHIN", "raccoon_claim_daily", 1, raccoon_cfg),
    )
    check(
        "没传 cfg/index 时退回动作口径（仍排除 open_close）",
        fd.should_capture_wool_success("ASTUDIO", "astudio_claim_daily")
        and not fd.should_capture_wool_success("ASTUDIO", "wool_open_close_app"),
    )
    minimax_cfg = _cfg_with_steps("click_template", "click_template", "click_template",
                                 "wait_template", "click_template", "wool_verify_log")
    check(
        "MINIMAX 日志终验步(index=5) 要落帧",
        fd.should_capture_wool_success("MINIMAX", "wool_verify_log", 5, minimax_cfg),
    )
    check(
        "DOUBAOWORK 只有开合一步 -> 不落帧",
        not fd.should_capture_wool_success(
            "DOUBAOWORK", "wool_open_close_app", 0,
            _cfg_with_steps("wool_open_close_app"),
        ),
    )


def test_capture():
    print("[3] capture_wool_success：目录/文件名/文本/异常")
    blocks = [{"text": "积分已到账", "confidence": 0.99}, {"text": "我知道了", "confidence": 0.98}]
    expected_stem = f"{time.strftime('%Y%m%d')}_RACCOON_领取每日积分"
    with patch.object(fd, "_collect_ocr_results", return_value=blocks), \
            patch.object(
                fd, "capture_failure_image",
                return_value=(expected_stem + ".jpg", ""),
            ) as mock_cap:
        path, texts = fd.capture_wool_success(LOGGER, 1234, "RACCOON", "领取每日积分")

    check("落盘路径在 wool_success 目录", path == str(fd.WOOL_SUCCESS_DIR / (expected_stem + ".jpg")), path)
    check("目标目录与文件名主干都透传", mock_cap.call_args.kwargs.get("out_dir") == fd.WOOL_SUCCESS_DIR
          and mock_cap.call_args.kwargs.get("name_stem") == expected_stem,
          mock_cap.call_args.kwargs)
    check("当帧 OCR 原文带回", texts == ["积分已到账", "我知道了"], texts)
    check("复用已给的 OCR 结果（不重复识别）",
          "ocr_results" in mock_cap.call_args.kwargs, mock_cap.call_args.kwargs.keys())

    with patch.object(fd, "capture_failure_image", side_effect=RuntimeError("boom")):
        path2, texts2 = fd.capture_wool_success(LOGGER, 1234, "RACCOON", "领取每日积分",
                                                ocr_results=blocks)
    check("落帧异常不外抛", path2 == "" and texts2 == [], (path2, texts2))

    sig = inspect.signature(fd.capture_failure_image)
    check("capture_failure_image 默认仍写失败目录（历史调用不变）",
          sig.parameters["out_dir"].default is None, sig)


def test_runner_wiring():
    print("[4] run_flow 接线：成功后调用、open_close 不调用、异常不扩散")
    src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "foreground_flow_runner.py").read_text(
        encoding="utf-8"
    )
    check(
        "步骤成功后接上了取证调用",
        "_capture_wool_success_evidence(logger, flow_key, hwnd, spec, cfg)" in src,
    )

    spec = SimpleNamespace(action="raccoon_claim_daily", name="领取每日积分", index=1)
    cfg = _cfg_with_steps("wait_template", "raccoon_claim_daily", "wool_open_close_app")
    with patch.object(fd, "capture_wool_success", return_value=("C:/x.jpg", ["积分已到账"])) as mock_cap:
        ffr._capture_wool_success_evidence(LOGGER, "RACCOON", 1234, spec, cfg)
    check("领取步成功 -> 调用一次", mock_cap.call_count == 1, mock_cap.call_count)

    close_spec = SimpleNamespace(action="wool_open_close_app", name="打开即关闭", index=2)
    with patch.object(fd, "capture_wool_success", return_value=("C:/x.jpg", [])) as mock_cap:
        ffr._capture_wool_success_evidence(LOGGER, "RACCOON", 1234, close_spec, cfg)
    check("open_close 步 -> 不调用", mock_cap.call_count == 0, mock_cap.call_count)

    with patch.object(fd, "capture_wool_success", side_effect=RuntimeError("boom")):
        try:
            ffr._capture_wool_success_evidence(LOGGER, "RACCOON", 1234, spec, cfg)
            raised = False
        except Exception:
            raised = True
    check("取证异常不扩散到流程", raised is False)

    check("动作表里 wait_template 也在（所以必须按索引收窄）",
          "wait_template" in schema.WOOL_CLAIM_VERIFY_ACTIONS)


def main():
    test_stem()
    test_should_capture()
    test_capture()
    test_runner_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
