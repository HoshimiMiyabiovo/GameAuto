# -*- coding: utf-8 -*-
"""WorkflowDB 初始化缓存、temp_store、get_gacha_accounts 与模板查询收口回归（2026-12-24）。

覆盖：
1. 同一规范化路径只执行一次 _init_schema / _enable_wal / 3 次 Win32 ACL 修正；
   等价路径写法（分隔符/相对路径/大小写）与多线程并发首次初始化同样只执行一次；
   文件被删除后重新实例化会自动重建；`:memory:` 不进入缓存；
2. `_connect()` 启用 `PRAGMA temp_store = MEMORY`（值为 2）；
3. `get_gacha_accounts()` 单 SQL 返回正确最新元数据与 `import_count`，无 N+1 查询；
4. `ocr_click_tester._get_template_path_from_db()` 走 `WorkflowDB` 且库不存在时不建空库。

跑法：.venv\\Scripts\\python.exe tests\\suite_workflow_db_init_cache_20261224.py
"""

from __future__ import annotations

import io
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES: list[str] = []


def check(label: str, ok: bool, detail=None) -> None:
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  <- {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _mkdtemp(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


def test_init_cache_and_concurrency() -> None:
    print("[1] WorkflowDB 初始化缓存、等价路径、并发与删库重建")
    from game_auto.storage import workflow_db as wdb

    tmp = _mkdtemp("ga_wdb_cache_")
    try:
        db_path = tmp / "sub" / "workflow.sqlite3"
        db_path_other = tmp / "other.sqlite3"
        schema_calls: list[str] = []
        wal_calls: list[str] = []
        acl_calls: list[str] = []

        orig_schema = wdb.WorkflowDB._init_schema
        orig_wal = wdb.WorkflowDB._enable_wal

        def spy_schema(self):
            schema_calls.append(str(self.db_path))
            return orig_schema(self)

        def spy_wal(self):
            wal_calls.append(str(self.db_path))
            return orig_wal(self)

        def spy_acl(path, *args, **kwargs):
            acl_calls.append(str(path))
            return True

        with (
            mock.patch.object(wdb.WorkflowDB, "_init_schema", spy_schema),
            mock.patch.object(wdb.WorkflowDB, "_enable_wal", spy_wal),
            mock.patch.object(wdb, "ensure_owner_full_control", side_effect=spy_acl),
        ):
            wdb.WorkflowDB(str(db_path))
            check("首次实例化执行一次 _init_schema", len(schema_calls) == 1, schema_calls)
            check("首次实例化执行一次 _enable_wal", len(wal_calls) == 1, wal_calls)
            check("首次实例化执行 3 次 ACL 修正（主库/-wal/-shm）", len(acl_calls) == 3, acl_calls)

            # 同一路径及等价写法（正斜杠、.. 段、大小写变化）均命中缓存
            alt_slash = str(db_path).replace("\\", "/")
            alt_dotdot = str(db_path.parent / ".." / "sub" / "workflow.sqlite3")
            alt_case = str(db_path).upper() if os.name == "nt" else str(db_path)
            wdb.WorkflowDB(str(db_path))
            wdb.WorkflowDB(alt_slash)
            wdb.WorkflowDB(alt_dotdot)
            wdb.WorkflowDB(alt_case)
            check("重复及等价路径复用缓存不重跑 _init_schema", len(schema_calls) == 1, schema_calls)
            check("重复及等价路径复用缓存不重跑 _enable_wal", len(wal_calls) == 1, wal_calls)
            check("重复及等价路径复用缓存不重跑 ACL", len(acl_calls) == 3, acl_calls)

            # 不同路径独立初始化
            wdb.WorkflowDB(str(db_path_other))
            check("不同路径独立初始化 _init_schema", len(schema_calls) == 2, schema_calls)
            check("不同路径独立初始化 _enable_wal", len(wal_calls) == 2, wal_calls)
            check("不同路径独立初始化 ACL", len(acl_calls) == 6, acl_calls)

            # 并发首次初始化只执行一次
            db_conc = tmp / "concurrent.sqlite3"
            barrier = threading.Barrier(6)
            errors: list[Exception] = []

            def worker() -> None:
                try:
                    barrier.wait(timeout=5)
                    wdb.WorkflowDB(str(db_conc))
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
            check("并发首次初始化无异常", not errors, errors)
            check("并发首次初始化 _init_schema 仅 1 次", len(schema_calls) == 3, schema_calls)
            check("并发首次初始化 _enable_wal 仅 1 次", len(wal_calls) == 3, wal_calls)
            check("并发首次初始化 ACL 仅 3 次", len(acl_calls) == 9, acl_calls)

            # 删除文件后重新实例化应重新初始化
            for suffix in ("", "-wal", "-shm"):
                p = Path(f"{db_path}{suffix}")
                if p.exists():
                    p.unlink()
            wdb.WorkflowDB(str(db_path))
            check("删库后重新实例化重跑 _init_schema", len(schema_calls) == 4, schema_calls)
            check("删库后重新实例化重建数据库文件", db_path.exists() and db_path.stat().st_size > 0)

            # 内存库不进缓存
            before_mem = len(schema_calls)
            wdb.WorkflowDB(":memory:")
            wdb.WorkflowDB(":memory:")
            check(":memory: 每次都独立初始化且不写缓存", len(schema_calls) == before_mem + 2, schema_calls)
            check(":memory: 不调用 _enable_wal", len(wal_calls) == 4, wal_calls)
            check(":memory: 不调用 ACL 修正", len(acl_calls) == 12, acl_calls)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_temp_store_memory() -> None:
    print("[2] _connect() 启用 PRAGMA temp_store = MEMORY")
    from game_auto.storage.workflow_db import WorkflowDB

    tmp = _mkdtemp("ga_wdb_pragma_")
    try:
        db = WorkflowDB(str(tmp / "workflow.sqlite3"))
        with db._connect() as conn:
            row = conn.execute("PRAGMA temp_store").fetchone()
        check("temp_store 为 MEMORY(2)", row is not None and int(row[0]) == 2, row[0] if row else None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_get_gacha_accounts_no_n_plus_1() -> None:
    print("[3] get_gacha_accounts() 单 SQL 返回正确统计且无 N+1")
    from game_auto.storage.workflow_db import WorkflowDB

    tmp = _mkdtemp("ga_wdb_gacha_")
    try:
        db = WorkflowDB(str(tmp / "workflow.sqlite3"))
        # 造 3 个账号、共 6 条目标游戏导入 + 1 条其他游戏干扰
        with db._connect() as conn:
            conn.executemany(
                """
                INSERT INTO gacha_imports(
                    game_code, uid, source_path, lang, timezone, total_records, imported_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("fixture_game", "250000000001", "a1.json", "zh-cn", "8", 10, "2026-12-01 10:00:00"),
                    ("fixture_game", "250000000001", "a2.json", "zh-cn", "8", 25, "2026-12-02 10:00:00"),
                    ("fixture_game", "250000000001", "a3.json", "zh-cn", "8", 40, "2026-12-03 10:00:00"),
                    ("fixture_game", "250000000002", "b1.json", "zh-cn", "8", 15, "2026-12-04 08:00:00"),
                    ("fixture_game", "250000000003", "c1.json", "en-us", "0", 5, "2026-12-03 10:00:00"),
                    ("fixture_game", "250000000003", "c2.json", "en-us", "0", 12, "2026-12-03 10:00:00"),
                    ("other_game", "250000000001", "o1.json", "zh-cn", "8", 99, "2026-12-05 10:00:00"),
                ],
            )

        executed_sql: list[str] = []

        class _CountingConn:
            def __init__(self, inner: sqlite3.Connection):
                self._inner = inner

            def execute(self, sql: str, *args, **kwargs):
                if not sql.strip().upper().startswith("PRAGMA"):
                    executed_sql.append(sql)
                return self._inner.execute(sql, *args, **kwargs)

            def __getattr__(self, name: str):
                return getattr(self._inner, name)

        # sqlite3.connect 返回 C 对象不能直接替换方法，改用包装 db._connect
        from contextlib import contextmanager

        orig_db_connect = db._connect

        @contextmanager
        def counting_db_connect():
            with orig_db_connect() as conn:
                yield _CountingConn(conn)

        with mock.patch.object(db, "_connect", counting_db_connect):
            accounts = db.get_gacha_accounts("fixture_game")

        check("仅执行 1 条 SQL（无 N+1）", len(executed_sql) == 1, len(executed_sql))
        check("返回 3 个账号且按 imported_at DESC, uid ASC 排序",
              [a["uid"] for a in accounts] == ["250000000002", "250000000001", "250000000003"],
              accounts)
        by_uid = {a["uid"]: a for a in accounts}
        check("UID 1 最新记录与 import_count=3 正确",
              by_uid["250000000001"]["source_path"] == "a3.json"
              and by_uid["250000000001"]["total_records"] == 40
              and by_uid["250000000001"]["import_count"] == 3,
              by_uid["250000000001"])
        check("UID 2 最新记录与 import_count=1 正确",
              by_uid["250000000002"]["source_path"] == "b1.json"
              and by_uid["250000000002"]["import_count"] == 1,
              by_uid["250000000002"])
        check("UID 3 同时间戳取 MAX(id) 且 import_count=2 正确",
              by_uid["250000000003"]["source_path"] == "c2.json"
              and by_uid["250000000003"]["total_records"] == 12
              and by_uid["250000000003"]["import_count"] == 2,
              by_uid["250000000003"])
        check("空游戏返回空列表", db.get_gacha_accounts("nonexistent_game") == [])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_ocr_template_lookup_uses_workflow_db() -> None:
    print("[4] ocr_click_tester._get_template_path_from_db() 走 WorkflowDB")
    from game_auto.runtime import ocr_click_tester as oct_mod
    from game_auto.storage.workflow_db import WorkflowDB

    tmp = _mkdtemp("ga_wdb_ocr_")
    try:
        missing_db = tmp / "missing.sqlite3"
        with mock.patch.object(oct_mod, "WORKFLOW_DB_PATH", str(missing_db)):
            check("库不存在时返回 None", oct_mod._get_template_path_from_db("k_missing") is None)
            check("库不存在时不创建空库", not missing_db.exists())

        db_path = tmp / "workflow.sqlite3"
        img_path = tmp / "tpl.png"
        img_path.write_bytes(b"png")
        db = WorkflowDB(str(db_path))
        db.upsert_image_template({"template_key": "k_ok", "image_path": str(img_path)})
        db.upsert_image_template({"template_key": "k_dead", "image_path": str(tmp / "gone.png")})

        with (
            mock.patch.object(oct_mod, "WORKFLOW_DB_PATH", str(db_path)),
            mock.patch.object(
                WorkflowDB,
                "get_image_template_path",
                wraps=db.get_image_template_path,
            ) as spy_method,
        ):
            check("存在模板返回图片路径", oct_mod._get_template_path_from_db("k_ok") == str(img_path))
            check("走 WorkflowDB.get_image_template_path", spy_method.call_count == 1, spy_method.call_count)
            check("图片文件不存在时返回 None", oct_mod._get_template_path_from_db("k_dead") is None)
            check("键不存在时返回 None", oct_mod._get_template_path_from_db("k_none") is None)
            check("空键返回 None", oct_mod._get_template_path_from_db("") is None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    test_init_cache_and_concurrency()
    test_temp_store_memory()
    test_get_gacha_accounts_no_n_plus_1()
    test_ocr_template_lookup_uses_workflow_db()
    print("-" * 60)
    if FAILURES:
        print(f"FAIL ({len(FAILURES)}): {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
