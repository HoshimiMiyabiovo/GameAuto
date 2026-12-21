# -*- coding: utf-8 -*-
"""逆水寒等脚本级失败「无截图」修复回归（2026-12-14）。

事故：GUI「最近失败记录」顶端聚合把 `Nshm / 默认脚本` 显示成「无截图」，
12 条记录 image_path 全空（用户质询：「为什么逆水寒失败一张图没有，没图你怎么修？」）。
实际流程内已经趁窗口活着落过带图细分记录（NSHM_DAILY / NSHM_BATTLE_PASS /
Nshm 登录接管），只是批次层 `_persist_task_outcome` 在进程清掉之后才写汇总行、
旧逻辑固定 `save_image=False` 只记文字 → 汇总行与聚合永远无图。

本套件锁住四条：
  [1] `record_failure(reuse_evidence=...)` 复用同轮带图记录：不抓图、不跑 OCR，
      把原图/当帧文本/句柄/窗口标题挂到新记录并标 evidence_ref；
  [2] `WorkflowDB.latest_flow_failure_with_image` 按时间窗 + 游戏/流程筛、
      跳过无图记录；
  [3] `task_batch_runner._persist_task_outcome` 失败时查同轮取证并传给
      `record_failure`（成功不查、无取证不硬造）；
  [4] 控制器 `_record_launch_failure_evidence`：游戏窗关闭（hwnd=0）时仍抓
      全屏/回退启动器窗口，只有非管理员/UAC 失败才跳过截图；
      `_ensure_ingame_failure_evidence` 同轮已有图就跳过、没有才补拍；
      nshm_daily 子流程异常/小镇早期失败先取证。

跑法：`.venv\\Scripts\\python.exe tests/suite_task_failure_evidence_reuse_20261214.py`
"""
from __future__ import annotations

import io as _io
import logging
import os
import shutil
import sys
import time
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = _io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from game_auto.runtime import flow_diagnostics as fd  # noqa: E402
from game_auto.storage.workflow_db import WorkflowDB  # noqa: E402

FAILURES = []
LOG = logging.getLogger("evidence_reuse_test")
LOG.setLevel(logging.CRITICAL)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(f"{name} {detail}")


class _TmpEnv:
    """`.temp` 下的临时库 + 证据目录（不碰生产 data/）。"""

    def __init__(self, tag="reuse"):
        self.base = PROJECT_ROOT / ".temp"
        self.base.mkdir(parents=True, exist_ok=True)
        stamp = f"{tag}_{os.getpid()}_{int(time.time() * 1000)}"
        self.dir = self.base / f"ev_{stamp}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = self.base / f"ev_{stamp}.sqlite3"

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        for p in (self.db, Path(str(self.db) + "-wal"), Path(str(self.db) + "-shm")):
            try:
                p.unlink()
            except Exception:
                pass
        shutil.rmtree(self.dir, ignore_errors=True)


class _Recorder:
    def __init__(self, result=1):
        self.calls = []
        self.result = result

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.result

    def last_kw(self):
        return self.calls[-1][1] if self.calls else {}


def test_record_failure_reuses_evidence():
    print("[1] record_failure 复用同轮带图证据（不抓图/不 OCR）")
    with _TmpEnv("reuse") as env:
        img_name = "20261214_125429_NSHM_DAILY_风云狂欢礼领取_ocr.jpg"
        (env.dir / img_name).write_bytes(b"fake-jpg")
        evidence = {
            "id": 816,
            "ts": time.time() - 5,
            "flow_key": "NSHM_DAILY",
            "game_key": "nshm",
            "step": "风云狂欢礼领取",
            "hwnd": 265214,
            "window_title": "逆水寒手游",
            "image_path": img_name,
            "ocr_texts": ["风云狂欢礼(1.00)@500,60", "按钮暂不可用(1.00)@1300,600"],
        }
        boom = mock.Mock(side_effect=AssertionError("复用路径不该再抓图/OCR"))
        with mock.patch.object(fd, "WORKFLOW_DB_PATH", env.db), \
                mock.patch.object(fd, "FLOW_FAILURE_DIR", env.dir), \
                mock.patch.object(fd, "prune_old_failure_images", return_value=0), \
                mock.patch.object(fd, "capture_failure_image", boom), \
                mock.patch.object(fd, "_collect_ocr_results", boom):
            rid = fd.record_failure(
                LOG, "Nshm", "默认脚本",
                "日课失败(风云狂欢礼失败)",
                game_key="nshm",
                save_image=False,
                reuse_evidence=evidence,
                extra={"kind": "script_task"},
            )
        check("写库返回 id", isinstance(rid, int) and rid > 0, rid)
        check("没有重新抓图/OCR", boom.call_count == 0, boom.call_count)
        rows = WorkflowDB(str(env.db)).query_flow_failures(days=0, limit=5)
        row = rows[0] if rows else {}
        check("image_path 指向原带图记录", row.get("image_path") == img_name, row.get("image_path"))
        check("当帧 OCR 复用", row.get("ocr_texts") == evidence["ocr_texts"], row.get("ocr_texts"))
        check("hwnd 复用", int(row.get("hwnd") or 0) == 265214, row.get("hwnd"))
        check("window_title 复用", row.get("window_title") == "逆水寒手游", row.get("window_title"))
        extra = row.get("extra") or {}
        check("extra 留 evidence_ref", extra.get("evidence_ref") == 816, extra)
        check("调用方 extra 字段保留", extra.get("kind") == "script_task", extra)
        check("原图缺失时退回原行为（不崩、image_path 空）",
              _missing_image_falls_back(env, img_name))

    print("[1b] latest_flow_failure_with_image 时间窗过滤")
    with _TmpEnv("latest") as env:
        db = WorkflowDB(str(env.db))
        now = time.time()
        base = {
            "date_key": "2026-12-14", "game_key": "nshm", "error": "x",
            "ocr_texts": [], "extra": {},
        }
        db.record_flow_failure(dict(base, ts=now - 100, flow_key="NSHM_DAILY",
                                    step="旧", hwnd=1, image_path="old.jpg"))
        db.record_flow_failure(dict(base, ts=now - 20, flow_key="NSHM_DAILY",
                                    step="无图", hwnd=2, image_path=""))
        db.record_flow_failure(dict(base, ts=now - 10, flow_key="NSHM_BATTLE_PASS",
                                    step="战令", hwnd=3, image_path="bp.jpg",
                                    ocr_texts=["战令(1.00)@1,1"]))
        db.record_flow_failure(dict(base, ts=now - 5, flow_key="AZUR_MONTHLY",
                                    game_key="", step="别游", hwnd=4, image_path="other.jpg"))
        hit = db.latest_flow_failure_with_image(now - 30, game_key="nshm", flow_key="Nshm")
        check("命中同游戏最近带图记录", bool(hit) and hit.get("image_path") == "bp.jpg",
              hit.get("image_path") if hit else None)
        check("跳过空图记录", bool(hit) and hit.get("step") == "战令", hit.get("step") if hit else None)
        check("ocr_texts 已解析为列表", bool(hit) and hit.get("ocr_texts") == ["战令(1.00)@1,1"],
              hit.get("ocr_texts") if hit else None)
        miss = db.latest_flow_failure_with_image(now - 3, game_key="nshm", flow_key="Nshm")
        check("时间窗之外的不算", miss is None, miss)
        check("别游戏的图不串台",
              db.latest_flow_failure_with_image(now - 30, game_key="nshm").get("image_path") == "bp.jpg")


def _missing_image_falls_back(env, img_name):
    evidence = {
        "id": 999,
        "flow_key": "NSHM_DAILY",
        "step": "缺图",
        "hwnd": 0,
        "image_path": "not_exists_" + img_name,
        "ocr_texts": ["旧文字(1.00)@1,1"],
    }
    with mock.patch.object(fd, "WORKFLOW_DB_PATH", env.db), \
            mock.patch.object(fd, "FLOW_FAILURE_DIR", env.dir), \
            mock.patch.object(fd, "prune_old_failure_images", return_value=0):
        rid = fd.record_failure(
            LOG, "Nshm", "默认脚本", "缺图回退", game_key="nshm",
            save_image=False, reuse_evidence=evidence, extra={"kind": "script_task"},
        )
    rows = WorkflowDB(str(env.db)).query_flow_failures(days=0, limit=5)
    row = next((r for r in rows if r.get("id") == rid), {})
    return isinstance(rid, int) and row.get("image_path") == "" and \
        row.get("ocr_texts") == ["旧文字(1.00)@1,1"]


def test_persist_task_outcome_reuses_evidence():
    print("[2] _persist_task_outcome：失败汇总行复用同轮取证")
    import game_auto.services.daily_progress_tracker as dpt
    from game_auto.runtime import task_batch_runner as tbr

    class FakeTracker:
        def __init__(self):
            self.script_runs = []

        def record_script_run(self, **kwargs):
            self.script_runs.append(kwargs)

    class FakeController:
        def __init__(self):
            self.logger = LOG
            self.last_module_task_info = {}

    evidence = {
        "id": 816, "flow_key": "NSHM_DAILY", "step": "风云狂欢礼领取",
        "image_path": "a.jpg", "ocr_texts": ["x"], "hwnd": 265214,
    }
    rec = _Recorder(42)
    with mock.patch.object(tbr, "resolve_game_key", lambda _k: "nshm"), \
            mock.patch.object(fd, "latest_failure_evidence", return_value=evidence) as latest, \
            mock.patch.object(fd, "record_failure", rec), \
            mock.patch.object(dpt, "get_tracker", lambda *a, **k: FakeTracker()):
        tbr._persist_task_outcome(
            FakeController(),
            app_key="Nshm", script_name="默认脚本", display_name="逆水寒手游",
            state="failed", message="战令领取失败(按钮仍在)", duration=175,
            ok_script_attempt=None, started_at=time.time() - 180,
        )
    kw = rec.last_kw()
    check("失败时查了同轮取证", latest.call_count == 1, latest.call_count)
    check("查询带 game_key 与 since_ts",
          latest.call_args.kwargs.get("game_key") == "nshm" and
          latest.call_args.kwargs.get("since_ts", 0) > 0, latest.call_args)
    check("reuse_evidence 原样传给 record_failure", kw.get("reuse_evidence") is evidence,
          kw.get("reuse_evidence"))
    check("extra 记 reused_evidence_id",
          (kw.get("extra") or {}).get("reused_evidence_id") == 816, kw.get("extra"))
    check("仍标记 kind=script_task", (kw.get("extra") or {}).get("kind") == "script_task",
          kw.get("extra"))

    rec2 = _Recorder(43)
    with mock.patch.object(tbr, "resolve_game_key", lambda _k: "nshm"), \
            mock.patch.object(fd, "latest_failure_evidence", return_value=None), \
            mock.patch.object(fd, "record_failure", rec2), \
            mock.patch.object(dpt, "get_tracker", lambda *a, **k: FakeTracker()):
        tbr._persist_task_outcome(
            FakeController(),
            app_key="Nshm", script_name="默认脚本", display_name="逆水寒手游",
            state="failed", message="某个未取证失败", duration=10,
            ok_script_attempt=None, started_at=time.time() - 12,
        )
    check("同轮无取证时 reuse_evidence=None（不硬造）",
          rec2.last_kw().get("reuse_evidence") is None, rec2.last_kw().get("reuse_evidence"))

    rec3 = _Recorder(44)
    with mock.patch.object(tbr, "resolve_game_key", lambda _k: "nshm"), \
            mock.patch.object(fd, "latest_failure_evidence", side_effect=AssertionError("不该查")) as latest3, \
            mock.patch.object(fd, "record_failure", rec3), \
            mock.patch.object(dpt, "get_tracker", lambda *a, **k: FakeTracker()):
        tbr._persist_task_outcome(
            FakeController(),
            app_key="Nshm", script_name="默认脚本", display_name="逆水寒手游",
            state="success", message="成功", duration=200,
            ok_script_attempt=None, started_at=time.time() - 200,
        )
    check("成功不查取证也不写失败", latest3.call_count == 0 and rec3.calls == [],
          (latest3.call_count, len(rec3.calls)))


def test_controller_launch_and_ingame_fallbacks():
    print("[3] 控制器取证兜底：关窗仍留图 / 非管理员跳过 / 同轮有图不重复")
    from game_auto.runtime import automation_controller as ac

    ctrl = ac.AutomationController.__new__(ac.AutomationController)
    ctrl.logger = LOG

    rec = _Recorder(5)
    with mock.patch.object(ac, "resolve_game_key", lambda _k: "nshm"), \
            mock.patch.object(fd, "record_failure", rec), \
            mock.patch("game_auto.runtime.nshm_launcher.find_game_window", return_value=0), \
            mock.patch("game_auto.runtime.nshm_launcher.find_shell_window", return_value=0), \
            mock.patch("game_auto.runtime.nshm_launcher.find_update_window", return_value=0):
        ctrl._record_launch_failure_evidence("Nshm", "游戏窗口在登录/加载过程中关闭")
    kw = rec.last_kw()
    check("游戏窗关闭（hwnd=0）仍要求全屏截图", kw.get("save_image") is True, kw.get("save_image"))
    check("hwnd 为空不传假句柄", kw.get("hwnd") is None, kw.get("hwnd"))
    check("extra 标 game_window_alive=False",
          (kw.get("extra") or {}).get("game_window_alive") is False, kw.get("extra"))

    rec2 = _Recorder(6)
    with mock.patch.object(ac, "resolve_game_key", lambda _k: "nshm"), \
            mock.patch.object(fd, "record_failure", rec2), \
            mock.patch("game_auto.runtime.nshm_launcher.find_game_window", return_value=0), \
            mock.patch("game_auto.runtime.nshm_launcher.find_shell_window", return_value=0), \
            mock.patch("game_auto.runtime.nshm_launcher.find_update_window", return_value=0):
        ctrl._record_launch_failure_evidence(
            "Nshm", "需要管理员权限：逆水寒 NGP 启动器是 requireAdministrator")
    check("非管理员失败不抓无关桌面",
          rec2.last_kw().get("save_image") is False, rec2.last_kw().get("save_image"))

    rec3 = _Recorder(7)
    with mock.patch.object(ac, "resolve_game_key", lambda _k: "nshm"), \
            mock.patch.object(fd, "record_failure", rec3), \
            mock.patch("game_auto.runtime.nshm_launcher.find_game_window", return_value=0), \
            mock.patch("game_auto.runtime.nshm_launcher.find_shell_window", return_value=888), \
            mock.patch.object(
                __import__("game_auto.runtime.nshm_launcher", fromlist=["x"]),
                "scan_window", return_value=[{"text": "闯荡江湖", "confidence": 1.0}],
            ), \
            mock.patch.object(
                __import__("game_auto.runtime.nshm_launcher", fromlist=["x"]),
                "detect_stage", return_value="shell",
            ):
        ctrl._record_launch_failure_evidence("Nshm", "未出现游戏窗口")
    kw3 = rec3.last_kw()
    check("游戏窗没了回退到壳窗口抓图", kw3.get("hwnd") == 888 and kw3.get("save_image") is True,
          (kw3.get("hwnd"), kw3.get("save_image")))
    check("OCR 样本取自壳窗口", kw3.get("ocr_sample") == ["闯荡江湖"], kw3.get("ocr_sample"))

    rec4 = _Recorder(8)
    with mock.patch.object(ac, "resolve_game_key", lambda _k: "nshm"), \
            mock.patch.object(fd, "record_failure", rec4), \
            mock.patch.object(fd, "latest_failure_evidence", return_value={"id": 1}) as latest:
        ctrl._ensure_ingame_failure_evidence(
            "Nshm", 123, "日课/战令失败", "失败", time.time() - 10)
    check("同轮已有带图取证 → 不重复补拍", rec4.calls == [] and latest.call_count == 1,
          rec4.calls)

    rec5 = _Recorder(9)
    with mock.patch.object(ac, "resolve_game_key", lambda _k: "nshm"), \
            mock.patch.object(fd, "record_failure", rec5), \
            mock.patch.object(fd, "latest_failure_evidence", return_value=None):
        ctrl._ensure_ingame_failure_evidence(
            "Nshm", 123, "日课/战令失败", "日课失败(x)", time.time() - 10)
    kw5 = rec5.last_kw()
    check("同轮无图 → 趁窗口活着补拍",
          rec5.calls and kw5.get("save_image") is True and kw5.get("hwnd") == 123,
          (len(rec5.calls), kw5))
    check("补拍记录标记 ingame_flow_fallback",
          (kw5.get("extra") or {}).get("kind") == "ingame_flow_fallback", kw5.get("extra"))


def test_nshm_daily_evidence_gaps():
    print("[4] 逆水寒日课漏取证分支：游历子流程异常 / 小镇找不到卡")
    from game_auto.runtime import nshm_daily as nd
    from game_auto.runtime import nshm_daily_board as nd_board
    from game_auto.runtime import nshm_daily_common as nd_common

    stages = []

    class FakeYouli:
        CHAIN_TIMEOUT_SEC = 30
        GAME_KEY = "nshm"

        def resolve_match_params(self, scales, confidences, logger):
            # _do_youli 在 try 之前先解析模板匹配参数（12-17 修）；桩里缺这个方法会
            # AttributeError 直接炸穿用例，走到不了「游历子流程异常」那条分支。
            return scales, confidences

        def run_youli_daily(self, *_a, **_k):
            raise RuntimeError("游历炸了")

        def _record_failure(self, logger, hwnd, stage, detail, results):
            stages.append(stage)

    with mock.patch.object(nd_common, "_youli", lambda: FakeYouli()), \
            mock.patch.object(nd_common, "_scan", return_value=([], None, None)):
        ok, detail = nd._do_youli(LOG, 555, {}, None)
    check("游历子流程异常不抛出", ok is False and "游历子流程异常" in detail, detail)
    check("游历子流程异常先取证", "游历子流程异常" in stages, stages)

    stages.clear()
    with mock.patch.object(nd_common, "_youli", lambda: FakeYouli()), \
            mock.patch.object(nd_board, "read_board",
                              return_value={"cards": [], "results": []}):
        ok2, detail2 = nd._do_town(LOG, 555, {}, (0, 0, 100, 100), None)
    check("小镇找不到卡如实失败", ok2 is False and "小镇" in detail2, detail2)
    check("小镇早期失败也先取证", stages == ["小镇"], stages)


def main():
    test_record_failure_reuses_evidence()
    test_persist_task_outcome_reuses_evidence()
    test_controller_launch_and_ingame_fallbacks()
    test_nshm_daily_evidence_gaps()
    print()
    if FAILURES:
        print(f"FAIL {len(FAILURES)} 项")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
