"""蓝色星原抽卡：采集编排层 + 抽卡页装配 回归（2026-12-05）。

覆盖上一版 ``suite_azur_gacha_kcp_20261205`` 没碰的两层——那套只测了
「KCP 重组 / protobuf 解码 / 映射入库」的纯协议与纯数据，这两层在真机上
跑得通但**接线断了**（记录能进库、抽卡页却是空的）。本套件锁住接线：

1. ``azur_promilia_job``：提权子进程的生命周期（起/轮询/停止/残留清理）、
   uid 判定（记录 player_id 优先，缺失时绝不造值）、结果读回（全量 JSONL
   优先、预览退化路径）、入库幂等与拒写。
2. ``hub`` 的蓝原分支：``build_hub_payload`` / ``build_high_rarity_records``
   必须走蓝原装配（此前没有分支，会掉进别的游戏的适配器），池分类按映射表
   大类判、灵子池保底 80、角色池 90、垫数按池号跨改名延续。

**不碰真实提权与网卡**：``ShellExecuteW`` 与采集会话全部打桩，套件在
非管理员环境也能跑。

口径：夹具用明显假的账号标识（250000000001），物品 ID 借真实 ID 段保证
映射能命中，不含任何真实账号数据。
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

from game_auto.gacha import azur_promilia_job as job  # noqa: E402
from game_auto.gacha import azur_promilia_kcp as kcp  # noqa: E402
from game_auto.gacha import azur_promilia_sync as sync  # noqa: E402
from game_auto.gacha import hub  # noqa: E402
from game_auto.storage.workflow_db import WorkflowDB  # noqa: E402

FAILURES: list[str] = []

# 明显假的 uid（12 位，与真实账号不同段）
FAKE_UID = "250000000001"


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  PASS {name}")
        return
    print(f"  FAIL {name}" + (f" → {detail}" if detail else ""))
    FAILURES.append(name)


def _record(pool_id: str, item_type: str, item_id: str, ts: int, rid: str, uid: str = FAKE_UID) -> kcp.GachaRecord:
    return kcp.GachaRecord(
        pool_id=pool_id, item_type=item_type, item_id=item_id,
        gacha_time_raw=ts, record_id=rid, player_id=uid,
    )


def _seed(db, records, uid: str = FAKE_UID) -> dict:
    rows = sync.build_rows(records, uid=uid)
    return job.import_capture_result(db, {"phase": "done", "rows": len(rows), "rows_preview": rows}, uid)


# ---------------------------------------------------------------------------
# 1. 子进程生命周期（全部打桩，不弹 UAC、不碰网卡）
# ---------------------------------------------------------------------------


def test_start_launches_and_writes_flags() -> None:
    print("\n[1] 启动提权子进程")
    with tempfile.TemporaryDirectory() as tmp:
        calls: list[tuple[str, str, str]] = []

        def fake_launch(target, params, workdir):
            calls.append((target, params, workdir))
            return 42  # >32 视为成功

        capture = job.AzurCaptureJob(directory=Path(tmp), launcher=fake_launch)
        capture.start()
        check("调用了 ShellExecuteW", len(calls) == 1, str(calls))
        params = calls[0][1] if calls else ""
        check("传了 --out", "--out" in params, params)
        check("传了 --stop-file", "--stop-file" in params, params)
        check("传了 idle-stop", "--idle-stop" in params, params)
        check("工作目录是脚本所在目录", "tools" in calls[0][2].lower() if calls else False,
              calls[0][2] if calls else "")

        # 未启动时 poll 明确报「未启动」，不假装在跑
        fresh = job.AzurCaptureJob(directory=Path(tmp), launcher=fake_launch)
        check("未启动 poll 不假装运行", fresh.poll().running is False)


def test_start_rejects_uac_cancel() -> None:
    print("\n[2] UAC 被取消时明确报错且不重试")
    with tempfile.TemporaryDirectory() as tmp:
        capture = job.AzurCaptureJob(directory=Path(tmp), launcher=lambda *a: 5)
        try:
            capture.start()
            check("应抛 AzurCaptureJobError", False, "未抛异常")
        except job.AzurCaptureJobError as exc:
            check("应抛 AzurCaptureJobError", True)
            check("错误信息含返回值", "5" in str(exc), str(exc))
        # 失败后不能留下"已启动"状态，否则下一轮永远起不来
        capture.start = capture.start  # 占位，保持函数引用
        try:
            capture.start()
            check("可再次尝试（状态未被污染）", False, "第二次仍失败说明状态没重置")
        except job.AzurCaptureJobError:
            check("可再次尝试（状态未被污染）", True)


def test_start_clears_stale_state() -> None:
    print("\n[3] 启动前清掉上一轮残留")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        stale = directory / job.STATE_FILE
        stale.write_text(json.dumps({"phase": "done", "records": 9, "rows": 9}), encoding="utf-8")
        (directory / job.STOP_FILE).write_text("stop", encoding="utf-8")

        capture = job.AzurCaptureJob(directory=directory, launcher=lambda *a: 42)
        capture.start()
        try:
            state = json.loads(stale.read_text(encoding="utf-8"))
            check("旧状态已清（不会读到上次 done）", state.get("phase") != "done", str(state))
        except FileNotFoundError:
            check("旧状态已清（不会读到上次 done）", True)
        check("旧停止标志已清", not (directory / job.STOP_FILE).exists())


def test_poll_progress_and_terminal() -> None:
    print("\n[4] 轮询进度与终态")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        capture = job.AzurCaptureJob(directory=directory, launcher=lambda *a: 42)
        capture.start()

        (directory / job.STATE_FILE).write_text(json.dumps({
            "phase": "capturing", "segments_seen": 12, "messages": 3, "records": 1,
        }), encoding="utf-8")
        progress = capture.poll()
        check("运行中", progress.running is True, str(progress))
        check("分片数透传", progress.segments == 12, str(progress.segments))
        check("记录数透传", progress.records == 1, str(progress.records))
        check("进度文案不含包内容", "已见分片" in progress.detail, progress.detail)

        (directory / job.STATE_FILE).write_text(json.dumps({
            "phase": "done", "records": 5, "rows": 5, "rows_preview": [],
        }), encoding="utf-8")
        done = capture.poll()
        check("done 是终态", done.running is False, str(done))
        check("终态带回结果", isinstance(done.result, dict) and done.result.get("rows") == 5, str(done.result))

        # error 相位也必须是终态，否则 UI 会一直转圈
        (directory / job.STATE_FILE).write_text(json.dumps({
            "phase": "error", "error": "提权失败",
        }), encoding="utf-8")
        failed = capture.poll()
        check("error 是终态", failed.running is False)
        check("error 文案透传", failed.error == "提权失败", failed.error)


def test_poll_tolerates_partial_json() -> None:
    print("\n[5] 半截 JSON 不算失败（原子替换的瞬间）")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        capture = job.AzurCaptureJob(directory=directory, launcher=lambda *a: 42)
        capture.start()
        (directory / job.STATE_FILE).write_text('{"phase": "captur', encoding="utf-8")
        progress = capture.poll()
        # 读不出内容时按"还没写出状态"处理，仍在启动宽限内 → running
        check("半截 JSON 不判失败", progress.running is True, str(progress))


def test_poll_no_state_timeout() -> None:
    print("\n[6] 子进程迟迟不写状态时超时报错")
    with tempfile.TemporaryDirectory() as tmp:
        capture = job.AzurCaptureJob(directory=Path(tmp), launcher=lambda *a: 42)
        capture.start()
        # 把启动时刻往回拨到宽限之外（不打桩 sleep，避免套件变慢）
        capture._started_at = time.monotonic() - (job.LAUNCH_TIMEOUT + 5)
        progress = capture.poll()
        check("超出宽限判失败", progress.running is False, str(progress))
        check("给出可读原因", "未响应" in progress.error, progress.error)


def test_request_stop_writes_flag() -> None:
    print("\n[7] 停止请求写标志文件")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        capture = job.AzurCaptureJob(directory=directory, launcher=lambda *a: 42)
        # 未启动时请求停止：不抛异常、不建文件（避免误留让下次一启动就停）
        capture.request_stop()
        check("未启动时不写标志", not (directory / job.STOP_FILE).exists())
        capture.start()
        capture.request_stop()
        check("启动后写标志", (directory / job.STOP_FILE).exists())


# ---------------------------------------------------------------------------
# 2. uid 判定与结果读回
# ---------------------------------------------------------------------------


def test_uid_from_record() -> None:
    print("\n[8] uid 取自记录 player_id")
    records = [_record("1001", "1", "101008", 1764900000, "r1")]
    check("取 player_id", job.resolve_uid(records) == FAKE_UID, job.resolve_uid(records))
    check("fallback 生效", job.resolve_uid([], "300000001") == "300000001")
    # 两者都空：返回空串，绝不造值
    check("都空时为空（不造假 uid）", job.resolve_uid([]) == "", job.resolve_uid([]))
    no_pid = [kcp.GachaRecord("1001", "1", "101008", 1764900000, "r1")]
    check("记录无 player_id 时为空", job.resolve_uid(no_pid) == "")


def test_rows_jsonl_full_load() -> None:
    print("\n[9] 全量行文件优先于 200 行预览")
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / job.STATE_FILE
        rows_file = job.rows_path_for(state)
        total = 250
        with rows_file.open("w", encoding="utf-8") as fh:
            for index in range(total):
                fh.write(json.dumps({
                    "record_id": f"r{index}", "uid": FAKE_UID, "name": f"物品{index}",
                    "gacha_type": "桃笺为契", "rank_type": "3", "time": "2025-12-05 10:00:00",
                }, ensure_ascii=False) + "\n")
        result = {
            "rows": total,
            "rows_file": str(rows_file),
            "rows_preview": [{"record_id": "r0", "uid": FAKE_UID}],
        }
        loaded = job.load_rows(result, FAKE_UID)
        check(f"读回全量 {total} 行", len(loaded) == total, str(len(loaded)))
        check("行内容完整", loaded[0].get("name") == "物品0", str(loaded[0]))


def test_rows_jsonl_skips_bad_lines() -> None:
    print("\n[10] 坏行只跳过、不毁整批")
    with tempfile.TemporaryDirectory() as tmp:
        rows_file = job.rows_path_for(Path(tmp) / job.STATE_FILE)
        rows_file.write_text(
            '{"record_id": "r1", "uid": "250000000001"}\n'
            "这不是 JSON\n"
            '{"no_id": 1}\n'
            '\n'
            '{"record_id": "r2", "uid": "250000000001"}\n',
            encoding="utf-8",
        )
        loaded = job.load_rows({"rows_file": str(rows_file)}, FAKE_UID)
        check("只留两条合法行", len(loaded) == 2, str(len(loaded)))
        check("非法行被丢弃", [row["record_id"] for row in loaded] == ["r1", "r2"], str(loaded))


def test_rows_preview_fallback() -> None:
    print("\n[11] 行文件缺失时退化到预览")
    result = {
        "rows": 3,
        "rows_file": "/no/such/file.jsonl",
        "rows_preview": [
            {"record_id": "r1", "uid": FAKE_UID},
            {"record_id": "", "uid": FAKE_UID},
            {"record_id": "r3", "uid": FAKE_UID},
        ],
    }
    loaded = job.load_rows(result, FAKE_UID)
    check("丢弃缺 record_id 的行", len(loaded) == 2, str(len(loaded)))


# ---------------------------------------------------------------------------
# 3. 入库
# ---------------------------------------------------------------------------


def test_import_writes_and_is_idempotent() -> None:
    print("\n[12] 入库与幂等")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "w.db"))
        records = [
            _record("1001", "1", "101008", 1764900000, "r1"),   # 佩佩 5★
            _record("1001", "9", "10014", 1764900060, "r2"),    # 灵子 3★
            _record("2001", "9", "10021", 1764900120, "r3"),    # 灵子 5★
        ]
        first = _seed(db, records)
        check("首次导入成功", first.imported is True, first.message)
        check("新增 3 条", first.inserted == 3, str(first.inserted))
        check("总抽数 3", first.summary.get("total") == 3, str(first.summary))
        check("星级分布 5★2/3★1",
              first.summary.get("stars", {}).get("5") == 2 and first.summary.get("stars", {}).get("3") == 1,
              str(first.summary.get("stars")))

        second = _seed(db, records)
        check("重复导入不翻倍", second.inserted == 0 and second.updated == 3,
              f"{second.inserted}/{second.updated}")
        check("库里仍是 3 条", db.get_gacha_record_count("azur_promilia", FAKE_UID) == 3,
              str(db.get_gacha_record_count("azur_promilia", FAKE_UID)))


def test_import_refuses_without_uid() -> None:
    print("\n[13] 没有 uid 时拒写（绝不造 uid）")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "w.db"))
        rows = [{"record_id": "r1", "uid": "", "name": "x", "gacha_type": "桃笺为契"}]
        outcome = job.import_capture_result(db, {"rows": 1, "rows_preview": rows}, "")
        check("未导入", outcome.imported is False)
        check("给出可读原因", "玩家 ID" in outcome.message, outcome.message)
        check("库里没有行", db.get_gacha_record_count("azur_promilia", "") == 0)


def test_import_uid_from_rows() -> None:
    print("[15] 状态文件没带 uid 时从行里反查")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "w.db"))
        rows = [{
            "record_id": "r1", "uid": FAKE_UID, "name": "佩佩", "gacha_type": "桃笺为契",
            "rank_type": "5", "count": 1, "time": "2025-12-05 10:00:00",
        }]
        # result 里刻意不带 uid（旧版提权脚本的行为）
        outcome = job.import_capture_result(db, {"rows": 1, "rows_preview": rows}, "")
        check("从行反查 uid 成功入库", outcome.imported is True and outcome.uid == FAKE_UID,
              outcome.message)
        check("落库到该 uid 下", db.get_gacha_record_count("azur_promilia", FAKE_UID) == 1)


def test_import_rebuild_from_records() -> None:
    print("[16] 行缺失时用原始记录重建")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "w.db"))
        result = {
            "rows": 0,
            "records": [{
                "pool_id": "1001", "item_type": "1", "item_id": "101008",
                "gacha_time_raw": 1764900000, "record_id": "x1", "item_num": 1,
                "player_id": FAKE_UID,
            }],
        }
        outcome = job.import_capture_result(db, result, "")
        check("重建并入库", outcome.imported is True, outcome.message)
        check("uid 取自记录 player_id", outcome.uid == FAKE_UID, outcome.uid)
        check("名称经映射补齐",
              db.get_gacha_records("azur_promilia", FAKE_UID)[0]["name"] == "佩佩",
              str(db.get_gacha_records("azur_promilia", FAKE_UID)[:1]))


def test_import_reports_empty_capture() -> None:
    print("\n[14] 没抓到记录时给可读原因")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "w.db"))
        outcome = job.import_capture_result(db, {"phase": "done", "records": 0, "rows": 0}, FAKE_UID)
        check("未导入", outcome.imported is False)
        check("原因指向记录页", "记录页" in outcome.message or "没抓到" in outcome.message,
              outcome.message)


# ---------------------------------------------------------------------------
# 4. hub 装配（此前缺分支，记录进库也显示为 0）
# ---------------------------------------------------------------------------


def test_hub_payload_azur() -> None:
    print("\n[17] 抽卡页装配：概览与卡池")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "w.db"))
        records = [
            # 限定角色池：3 抽垫（4★/3★/4★）→ 第 4 抽 5★ → 再 2 抽垫
            _record("1001", "1", "101003", 1764900000, "a1"),   # 寒悠悠 4★
            _record("1001", "9", "10014", 1764900060, "a2"),    # 怀疑 3★
            _record("1001", "1", "101007", 1764900120, "a3"),   # 芃芃 4★
            _record("1001", "1", "101008", 1764900180, "a4"),   # 佩佩 5★
            _record("1001", "9", "10015", 1764900240, "a5"),    # 黯星花 3★
            _record("1001", "1", "101007", 1764900300, "a6"),   # 芃芃 4★
        ]
        # 灵子池：1 抽垫 → 第 2 抽出 5★
        records += [
            _record("2001", "9", "10014", 1764900360, "b1"),    # 怀疑 3★
            _record("2001", "9", "10021", 1764900420, "b2"),    # 修行中 5★
        ]
        _seed(db, records)

        payload = hub.build_hub_payload(db, "azur_promilia")
        overview = payload.get("overview") or {}
        check("走进蓝原分支（非空 pools）", len(payload.get("pools") or []) == 2,
              [p.get("pool_name") for p in payload.get("pools") or []])
        check("总抽数 8", overview.get("total_pulls") == 8, str(overview.get("total_pulls")))
        check("出金 2", overview.get("high_rarity_count") == 2, str(overview.get("high_rarity_count")))
        check("当前最大垫数 2", overview.get("current_pity") == 2, str(overview.get("current_pity")))
        source_note = str(payload.get("source_note") or "")
        check("有来源说明（OCR/悠悠）", "OCR" in source_note or "悠悠" in source_note, source_note)
        check("mode=raw（有时间范围）", payload.get("mode") == "raw", str(payload.get("mode")))

        pools = {pool["pool_name"]: pool for pool in payload["pools"]}
        role = pools.get("桃笺为契")
        check("角色池存在", role is not None, str(list(pools)))
        if role:
            check("角色池分类=角色（不因出过灵子被误判武器）", role["category"] == "character",
                  role["category"])
            check("角色池保底 90", role["pity_cap"] == 90, str(role["pity_cap"]))
            check("角色池当前垫数 2", role["current_pity"] == 2, str(role["current_pity"]))
            check("角色池出金 1", role["high_rarity_count"] == 1, str(role["high_rarity_count"]))
            check("角色池均值垫数 4（第 4 抽出金）", role["average_pity"] == 4,
                  str(role["average_pity"]))
        spirit = pools.get("绯影入怀")
        check("灵子池存在", spirit is not None, str(list(pools)))
        if spirit:
            check("灵子池分类=武器位", spirit["category"] == "weapon", spirit["category"])
            check("灵子池保底 80", spirit["pity_cap"] == 80, str(spirit["pity_cap"]))

        recent = payload.get("recent") or []
        check("最近获得 2 条", len(recent) == 2, str(len(recent)))
        check("最近获得按时间倒序", recent and recent[0]["name"] == "修行中", str(recent[:1]))


def test_hub_records_azur() -> None:
    print("\n[18] 出金明细走蓝原分支")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "w.db"))
        records = [
            _record("1001", "1", "101003", 1764900000, "a1"),
            _record("1001", "1", "101008", 1764900060, "a2"),
            _record("1001", "9", "10014", 1764900120, "a3"),
            _record("2001", "9", "10021", 1764900180, "b1"),
        ]
        _seed(db, records)
        payload = hub.build_high_rarity_records(db, "azur_promilia", FAKE_UID)
        check("只列最高星", payload.get("total") == 2, str(payload.get("total")))
        names = [row["name"] for row in payload.get("records") or []]
        check("含两个 5★（佩佩 / 修行中）", set(names) == {"佩佩", "修行中"}, str(names))
        first = (payload.get("records") or [{}])[0]
        check("按时间倒序（灵子池那条在前）", first.get("name") == "修行中", str(first.get("name")))
        check("垫数正确（角色池 2 抽）",
              next((row["pity"] for row in payload["records"] if row["name"] == "佩佩"), -1) == 2,
              str([(r["name"], r["pity"]) for r in payload["records"]]))
        capped = hub.build_high_rarity_records(db, "azur_promilia", FAKE_UID, "绯影入怀")
        check("按池过滤", capped.get("total") == 1, str(capped.get("total")))


def test_pool_category_by_mapping() -> None:
    print("\n[19] 池分类由映射表大类决定")
    cases = {
        "1001": "character",  # 弦定观测（限定角色）
        "2001": "weapon",     # 羁点观测（限定灵子）
        "8001": "standard",   # 新手观测
        "9001": "standard",   # 角色常驻
        "10001": "weapon",    # 灵子常驻
    }
    for pool_id, expected in cases.items():
        actual = hub._azur_pool_category(pool_id, "")  # noqa: SLF001 - 套件直测内部口径
        check(f"池 {pool_id} → {expected}", actual == expected, actual)
    check("未登记池按名兜底（含灵子→武器位）",
          hub._azur_pool_category("99999", "灵子新池") == "weapon", "")
    check("未登记池默认角色", hub._azur_pool_category("99999", "新角色池") == "character", "")


def test_pool_dimension_before_rename() -> None:
    print("\n[20] 池改名后垫数按池号延续")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "w.db"))
        # 直接写库模拟「映射表更新后同一池号换了显示名」：池号同为 1001，
        # 旧行叫「桃笺为契」、新行叫「绯影新期」。若按显示名聚合，这两批
        # 会被拆成两个池、垫数从 0 重新算。
        def _row(rid, name, day):
            return {
                "record_id": rid, "uid": FAKE_UID, "gacha_type": name,
                "uigf_gacha_type": "1001", "item_id": "101003", "name": "寒悠悠",
                "item_type": "角色", "rank_type": "4", "count": 1,
                "time": f"2025-12-{day:02d} 10:00:00", "lang": "zh-cn",
                "timezone": "UTC+8", "raw_json": "{}",
            }

        first = db.start_gacha_import({
            "game_code": "azur_promilia", "uid": FAKE_UID,
            "source_path": "suite-old", "total_records": 1,
        })
        db.upsert_gacha_records(
            "azur_promilia", FAKE_UID, first, [_row("rn1", "桃笺为契", 1)],
        )
        second = db.start_gacha_import({
            "game_code": "azur_promilia", "uid": FAKE_UID,
            "source_path": "suite-new", "total_records": 2,
        })
        db.upsert_gacha_records("azur_promilia", FAKE_UID, second, [
            _row("rn2", "绯影新期", 2),
            _row("rn3", "绯影新期", 3),
        ])

        payload = hub.build_hub_payload(db, "azur_promilia")
        pools = {pool["pool_name"]: pool for pool in payload.get("pools") or []}
        check("按池号合并成一个池（没有拆成两个）", len(pools) == 1, str(list(pools)))
        merged = next(iter(pools.values()), {})
        check("总抽数 3（改名不改垫）", merged.get("total_pulls") == 3, str(merged.get("total_pulls")))
        check("垫数 3（跨改名累积）", merged.get("current_pity") == 3, str(merged.get("current_pity")))
        check("显示名取最近一次导入的名字", merged.get("pool_name") == "绯影新期",
              merged.get("pool_name"))


def test_hub_other_games_unaffected() -> None:
    print("\n[21] 其它游戏装配不受影响")
    with tempfile.TemporaryDirectory() as tmp:
        db = WorkflowDB(str(Path(tmp) / "w.db"))
        import_id = db.start_gacha_import({
            "game_code": "hk4e", "uid": "100000001", "source_path": "suite",
            "total_records": 2,
        })
        db.upsert_gacha_records("hk4e", "100000001", import_id, [
            {"record_id": "h1", "gacha_type": "301", "name": "测试五星", "rank_type": "5",
             "count": 1, "time": "2026-11-01 10:00:00"},
            {"record_id": "h2", "gacha_type": "301", "name": "测试三星", "rank_type": "3",
             "count": 1, "time": "2026-11-01 10:01:00"},
        ])
        payload = hub.build_hub_payload(db, "hk4e")
        check("原神仍能装配", (payload.get("overview") or {}).get("total_pulls") == 2,
              str(payload.get("overview")))
        check("原神无蓝原来源说明", not payload.get("source_note"), str(payload.get("source_note")))


def test_no_record_early_abort() -> None:
    print("\n[22] 收到 KCP 消息但解不出记录：限时提前收尾")
    check("尚无消息不提前收尾", job.no_record_reason(0, 0, 0.0, 2000.0, 20.0) == "")
    check("有消息但未到时限不提前收尾", job.no_record_reason(5, 0, 1000.0, 1019.0, 20.0) == "")
    reason = job.no_record_reason(171, 0, 1000.0, 1021.0, 20.0)
    check("超时且 0 记录给可读原因", "AES-GCM" in reason and "171" in reason, reason)
    check("提示改用 OCR/悠悠", "OCR" in reason and "悠悠" in reason, reason)
    check("已有记录不触发提前收尾", job.no_record_reason(171, 1, 1000.0, 9999.0, 20.0) == "")


def main() -> int:
    test_start_launches_and_writes_flags()
    test_start_rejects_uac_cancel()
    test_start_clears_stale_state()
    test_poll_progress_and_terminal()
    test_poll_tolerates_partial_json()
    test_poll_no_state_timeout()
    test_request_stop_writes_flag()
    test_uid_from_record()
    test_rows_jsonl_full_load()
    test_rows_jsonl_skips_bad_lines()
    test_rows_preview_fallback()
    test_import_writes_and_is_idempotent()
    test_import_refuses_without_uid()
    test_import_uid_from_rows()
    test_import_rebuild_from_records()
    test_import_reports_empty_capture()
    test_hub_payload_azur()
    test_hub_records_azur()
    test_pool_category_by_mapping()
    test_pool_dimension_before_rename()
    test_hub_other_games_unaffected()
    test_no_record_early_abort()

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
