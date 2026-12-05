# -*- coding: utf-8 -*-
"""断线恢复策略回归（2026-12-05 #662 终末地掉线事故）。

事故：ok-ef 刷体力中途游戏断线，「与服务器重连失败，尝试次数过多」弹窗阻断
恢复，监控 script_error 强杀（游戏+脚本已关）并留全屏取证；旧统一重试盲等
8 秒就重启，网络没恢复必然再挂。用户拍板：ok-* 工作目录被脚本自动更新覆盖
不在那边打补丁，恢复策略落 game_auto 侧——取证 OCR 判定断线类失败 → 等网络
恢复（探测上限 + 用户停止可打断）→ 恢复后照常重试；未恢复跳过该项。

断言：
  1. 关键词判定：命中/未命中/空文本/文件缺失/空路径 各分支
  2. 取证检索：tmp 库按 flow_key+step+时间窗取 script_error 证据，
     raw_image 优先于 image_path（标注图例区会污染 OCR）
  3. 网络等待：探测成功/超时/停止中断/零超时，假时钟零真实睡眠
  4. 编排层：非断线→None；断线+恢复→True；断线+未恢复→False；
     内部异常→None 永不穿透
  5. 批次接线：run_task_batch 重试块调用恢复策略 + 报告行 + 停止检查先行
  6. 真实 OCR 端到端：合成「与服务器重连失败」图判定 True、英文战败图 False
     （RapidOCR 可用时）；真机取证图存在则一并验真

跑法：.venv\\Scripts\\python.exe tests\\suite_network_recovery_20261205.py
"""

import logging
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
# tests/ 目录入路径 + 装 mkdtemp 权限垫片（沙箱 DACL 假红，见 suite_sandbox_temp_shim_20261122）
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.runtime import network_recovery as nr  # noqa: E402
from game_auto.runtime import task_batch_runner as tbr  # noqa: E402
from game_auto.services import announcement_ocr as aocr  # noqa: E402
from game_auto.storage.workflow_db import WorkflowDB  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("net_recovery_test")
logging.basicConfig(level=logging.CRITICAL)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


def _write_stub_image(tmpdir: Path, name: str = "stub.jpg") -> str:
    """落一个极小的占位图片文件（判定链里只验证路径存在与 OCR 结果，桩图即可）。"""
    path = tmpdir / name
    path.write_bytes(b"stub-jpeg-bytes")
    return str(path)


def test_keyword_classification():
    print("[1] 取证 OCR 关键词判定")
    with tempfile.TemporaryDirectory() as td:
        img = _write_stub_image(Path(td))
        cases = [
            ("与服务器重连失败，尝试次数过多\n确认", True, "终末地掉线弹窗原文"),
            ("与服务器 重连失败", True, "词框被拆开后压缩匹配"),
            ("网络异常，请检查网络设置", True, "通用网络异常文案"),
            ("无法连接服务器", True, "连接类文案"),
            ("CHALLENGE FAILED\n退出挑战 重新挑战", False, "蓝原战败页不误判"),
            ("任务 编队 活动 活跃", False, "普通主界面 OCR 不误判"),
        ]
        for text, expect, note in cases:
            with patch.object(aocr, "ocr_image_text", lambda _data, _t=text: _t):
                got = nr.classify_disconnect_failure(LOGGER, img)
            check(f"{note} → {expect}", got is expect, got)

        with patch.object(aocr, "ocr_image_text", lambda _data: ""):
            check("OCR 空文本 → False", nr.classify_disconnect_failure(LOGGER, img) is False)
        check("文件不存在 → False",
              nr.classify_disconnect_failure(LOGGER, str(Path(td) / "missing.jpg")) is False)
        check("空路径 → False", nr.classify_disconnect_failure(LOGGER, "") is False)


def test_find_evidence():
    print("[2] 取证检索（tmp 库 + 时间窗 + raw_image 优先）")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # 证据文件真实落盘，记录里用绝对路径（相对名会解析到生产 FLOW_FAILURE_DIR，
        # 测试绝不写生产目录）
        evidence = root / "evidence.jpg"
        evidence_annotated = root / "evidence_ocr.jpg"
        evidence.write_bytes(b"stub")
        evidence_annotated.write_bytes(b"stub")
        db = WorkflowDB(str(root / "wf.sqlite3"))
        now = time.time()
        base = dict(flow_key="ArknightsEndfield", game_key="endfield", retry_count=0,
                    hwnd=0, window_title="", ocr_texts=[])
        db.record_flow_failure({**base, "ts": now - 3600, "date_key": "2026-12-04",
                                "step": "script_error", "error": "旧一天记录",
                                "image_path": str(root / "old.jpg"), "extra": {}})
        db.record_flow_failure({**base, "ts": now - 60, "date_key": "2026-12-05",
                                "step": "默认脚本", "error": "包装层记录无截图",
                                "image_path": "", "extra": {}})
        db.record_flow_failure({**base, "ts": now - 30, "date_key": "2026-12-05",
                                "step": "script_error", "error": "本次掉线取证",
                                "image_path": str(evidence_annotated),
                                "extra": {"raw_image": str(evidence)}})
        since = now - 300
        got = nr.find_disconnect_evidence_image(LOGGER, "ArknightsEndfield", since,
                                                db_path=root / "wf.sqlite3")
        check("命中本次 script_error 记录", got == str(evidence), got)
        check("raw_image 优先于标注图", got == str(evidence), got)
        got_old = nr.find_disconnect_evidence_image(LOGGER, "ArknightsEndfield", now - 10,
                                                    db_path=root / "wf.sqlite3")
        check("时间窗外的旧记录不命中", got_old == "", got_old)
        # 截图已被清理（文件不存在）时不作为证据返回；时间窗收窄到只含这条
        # 记录，排除 30s 前那条文件仍在的有效证据
        db.record_flow_failure({**base, "ts": now - 20, "date_key": "2026-12-05",
                                "step": "script_error", "error": "截图已被清理",
                                "image_path": str(root / "pruned.jpg"), "extra": {}})
        got_pruned = nr.find_disconnect_evidence_image(LOGGER, "ArknightsEndfield", now - 25,
                                                       db_path=root / "wf.sqlite3")
        check("截图文件不存在 → 不返回", got_pruned == "", got_pruned)
        check("查库异常 → 空串不抛", nr.find_disconnect_evidence_image(
            LOGGER, "X", since, db_path=root / "no_such_dir" / "x.sqlite3") == "")


def test_wait_for_network():
    print("[3] 网络恢复等待（假时钟零睡眠）")

    class FakeClock:
        def __init__(self):
            self.t = 0.0

        def __call__(self):
            return self.t

        def advance(self, dt):
            self.t += dt

    def make_env(probe_results, stop_after=None):
        clock = FakeClock()
        calls = {"probe": 0}

        def probe():
            calls["probe"] += 1
            r = probe_results[min(calls["probe"] - 1, len(probe_results) - 1)]
            return r

        stops = {"n": 0}

        def stop_check():
            stops["n"] += 1
            return stop_after is not None and stops["n"] > stop_after

        return clock, probe, stop_check, calls

    # 两次失败后恢复
    clock, probe, stop_check, calls = make_env([False, False, True])
    ok = nr.wait_for_network_recovery(None, stop_check, timeout_sec=600.0,
                                      probe_interval=15.0, probe=probe,
                                      sleeper=clock.advance, clock=clock)
    check("第 3 次探测恢复 → True", ok is True, ok)
    check("探测耗时 2 个周期", abs(clock.t - 30.0) < 1e-6, clock.t)

    # 一直不通 → 超时 False
    clock, probe, stop_check, calls = make_env([False])
    ok = nr.wait_for_network_recovery(None, stop_check, timeout_sec=60.0,
                                      probe_interval=15.0, probe=probe,
                                      sleeper=clock.advance, clock=clock)
    check("超时 → False", ok is False, ok)
    check("探测次数符合周期", calls["probe"] == 5, calls["probe"])

    # 用户停止可打断（不等到超时）
    clock, probe, stop_check, calls = make_env([False], stop_after=0)
    ok = nr.wait_for_network_recovery(None, stop_check, timeout_sec=600.0,
                                      probe_interval=15.0, probe=probe,
                                      sleeper=clock.advance, clock=clock)
    check("停止请求 → 立即 False", ok is False and clock.t < 600.0, (ok, clock.t))

    # 零超时：探测失败即返回
    clock, probe, stop_check, calls = make_env([False])
    ok = nr.wait_for_network_recovery(None, stop_check, timeout_sec=0.0,
                                      probe_interval=15.0, probe=probe,
                                      sleeper=clock.advance, clock=clock)
    check("零超时 → False 且只探 1 次", ok is False and calls["probe"] == 1, (ok, calls["probe"]))

    # 探测器抛异常按未恢复处理，不穿透
    def bad_probe():
        raise RuntimeError("probe boom")

    ok = nr.wait_for_network_recovery(None, None, timeout_sec=0.0, probe=bad_probe,
                                      sleeper=lambda _dt: None, clock=lambda: 0.0)
    check("探测器异常 → False 不抛", ok is False, ok)


def test_orchestration():
    print("[4] 编排层 recover_network_before_retry")
    with patch.object(nr, "find_disconnect_evidence_image", lambda *_a, **_k: ""):
        check("无取证 → None（走既有重试口径）",
              nr.recover_network_before_retry(LOGGER, "ArknightsEndfield", 1548.0) is None)
    with patch.object(nr, "find_disconnect_evidence_image", lambda *_a, **_k: "C:/x.jpg"), \
         patch.object(nr, "classify_disconnect_failure", lambda *_a, **_k: False):
        check("取证未命中关键词 → None",
              nr.recover_network_before_retry(LOGGER, "ArknightsEndfield", 1548.0) is None)
    with patch.object(nr, "find_disconnect_evidence_image", lambda *_a, **_k: "C:/x.jpg"), \
         patch.object(nr, "classify_disconnect_failure", lambda *_a, **_k: True), \
         patch.object(nr, "wait_for_network_recovery", lambda *_a, **_k: True):
        check("断线+网络恢复 → True",
              nr.recover_network_before_retry(LOGGER, "ArknightsEndfield", 1548.0) is True)
    with patch.object(nr, "find_disconnect_evidence_image", lambda *_a, **_k: "C:/x.jpg"), \
         patch.object(nr, "classify_disconnect_failure", lambda *_a, **_k: True), \
         patch.object(nr, "wait_for_network_recovery", lambda *_a, **_k: False):
        check("断线+网络未恢复 → False（跳过重试）",
              nr.recover_network_before_retry(LOGGER, "ArknightsEndfield", 1548.0) is False)

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    with patch.object(nr, "find_disconnect_evidence_image", boom):
        check("内部异常 → None 永不穿透",
              nr.recover_network_before_retry(LOGGER, "ArknightsEndfield", 1548.0) is None)

    # 时间窗口径：since_ts = now - duration - 300s 缓冲
    captured = {}
    with patch.object(nr, "find_disconnect_evidence_image",
                      lambda _l, flow, since, **_k: captured.update(flow=flow, since=since) or ""), \
         patch.object(nr, "classify_disconnect_failure", lambda *_a, **_k: False):
        nr.recover_network_before_retry(LOGGER, "ArknightsEndfield", 1548.0, now=1000000.0)
    check("时间窗 = now - duration - 300s", abs(captured.get("since", 0) - (1000000.0 - 1548.0 - 300.0)) < 1e-6,
          captured.get("since"))


def test_batch_wiring():
    print("[5] 批次接线锚点")
    import inspect

    src = inspect.getsource(tbr.run_task_batch)
    check("重试块调用恢复策略", "recover_network_before_retry(" in src)
    check("导入接线", "from .network_recovery import recover_network_before_retry"
          in inspect.getsource(tbr))
    check("未恢复报告行", "断线类失败且网络未恢复，本轮不再重试" in src)
    check("恢复后重试报告行", "网络已恢复，执行重试" in src)
    check("停止检查先于恢复等待", src.index("重试期间用户请求停止") < src.index("recover_network_before_retry("))
    check("未恢复走 continue 不再重试",
          src.index("recovery is False") < src.index("统一重试开始"))


def test_real_ocr_end_to_end():
    print("[6] 真实 OCR 端到端（合成图）")
    if not aocr.ocr_available():
        print("  SKIP RapidOCR 引擎不可用（未安装/初始化失败）")
        return
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception as exc:  # noqa: BLE001
        print(f"  SKIP PIL 不可用: {exc}")
        return
    font = None
    for cand in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
        try:
            font = ImageFont.truetype(cand, 72)
            break
        except Exception:
            continue
    if font is None:
        print("  SKIP 找不到中文字体，合成图用例无法构造")
        return

    with tempfile.TemporaryDirectory() as td:
        img_path = Path(td) / "disconnect_modal.jpg"
        img = Image.new("RGB", (1280, 480), (245, 242, 235))
        draw = ImageDraw.Draw(img)
        draw.text((160, 140), "与服务器重连失败，尝试次数过多", fill=(30, 30, 30), font=font)
        draw.rounded_rectangle((520, 320, 760, 400), radius=12, fill=(240, 190, 40))
        draw.text((590, 340), "确认", fill=(30, 30, 30), font=font)
        img.save(str(img_path), "JPEG", quality=90)
        got = nr.classify_disconnect_failure(LOGGER, str(img_path))
        check("合成掉线弹窗 → True", got is True, got)

        defeat_path = Path(td) / "challenge_failed.jpg"
        img2 = Image.new("RGB", (1280, 480), (20, 26, 40))
        draw2 = ImageDraw.Draw(img2)
        draw2.text((320, 140), "CHALLENGE FAILED", fill=(230, 230, 230), font=font)
        draw2.text((520, 320), "退出挑战  重新挑战", fill=(230, 230, 230), font=font)
        img2.save(str(defeat_path), "JPEG", quality=90)
        got2 = nr.classify_disconnect_failure(LOGGER, str(defeat_path))
        check("战败页合成图 → False", got2 is False, got2)

    # 真机取证图（14 天滚动清理，缺失则跳过）：今天的终末地掉线截图
    real = nr.FLOW_FAILURE_DIR / "20261205_142625_ArknightsEndfield_script.jpg"
    if real.exists():
        got3 = nr.classify_disconnect_failure(LOGGER, str(real))
        check("真机掉线取证图 → True", got3 is True, got3)
    else:
        print("  SKIP 真机取证图已清理（14 天滚动），合成图用例已覆盖")


def main():
    test_keyword_classification()
    test_find_evidence()
    test_wait_for_network()
    test_orchestration()
    test_batch_wiring()
    test_real_ocr_end_to_end()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
