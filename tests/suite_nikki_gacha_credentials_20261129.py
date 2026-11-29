# -*- coding: utf-8 -*-
"""暖暖 Momo 三件套加密入库回归（2026-11-29）。

覆盖：
1. credential_store 常量与 DB 往返（临时库：DPAPI 密文落库、读回明文）；
2. config 旧值迁移（库为准不覆盖 / 迁移后剔除 / 幂等 / 库空键迁入）；
3. flet 接线静态护栏（预填读 DB、快照写库、预填体不再读 config 旧键）。

跑法：.venv\\Scripts\\python.exe tests\\suite_nikki_gacha_credentials_20261129.py
"""

import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def main():
    from game_auto.services import credential_store
    from game_auto.storage.workflow_db import WorkflowDB

    cat = credential_store.NIKKI_GACHA_CATEGORY
    original_db = credential_store._db

    print("[1] 常量与 DB 往返（临时库）")
    with tempfile.TemporaryDirectory(prefix="ga_nikki_cred_") as td:
        credential_store._db = WorkflowDB(str(Path(td) / "wf.sqlite3"))
        try:
            check("DB 类目", cat == "nikki_gacha")
            check("三件套键清单", credential_store.NIKKI_GACHA_SECRET_KEYS == ("momo_token", "momo_id", "uid"))
            check("legacy config 键名", credential_store.NIKKI_LEGACY_CONFIG_KEY == "nikki")

            credential_store.set_secret(cat, "momo_token", "tok-abc123")
            credential_store.set_secret(cat, "momo_id", "id-456")
            credential_store.set_secret(cat, "uid", "u-789")
            check("has_secret 全真", all(
                credential_store.has_secret(cat, k) for k in credential_store.NIKKI_GACHA_SECRET_KEYS
            ))
            check("读回明文", credential_store.get_secret(cat, "momo_token") == "tok-abc123")

            conn = sqlite3.connect(str(Path(td) / "wf.sqlite3"))
            stored = dict(
                conn.execute("SELECT cred_key, value FROM credentials WHERE category = ?", (cat,)).fetchall()
            )
            conn.close()
            check("落库为 DPAPI 密文", len(stored) == 3 and all(v.startswith("dpapi:") for v in stored.values()))
        finally:
            credential_store._db = original_db

    print("[2] config 旧值迁移（内存 cfg，persist=False）")
    with tempfile.TemporaryDirectory(prefix="ga_nikki_cred_") as td:
        credential_store._db = WorkflowDB(str(Path(td) / "wf.sqlite3"))
        try:
            credential_store.set_secret(cat, "momo_token", "fresh-token")
            credential_store.set_secret(cat, "momo_id", "fresh-id")
            credential_store.set_secret(cat, "uid", "fresh-uid")

            cfg = {
                "nikki": {
                    # 旧 config 残留：过期 token + 旧 uid，迁移必须以库为准
                    "uid": "100000003",
                    "momo_id": "old-id",
                    "momo_token": "expired-token",
                    "crystal_exchange": {"enabled": True},
                    "resonance_shop": {"enabled": True},
                }
            }
            moved = credential_store.migrate_nikki_gacha_secrets_from_config(cfg, persist=False)
            check("迁移发生", moved is True)
            check("库为准：失效 token 不覆盖新值", credential_store.get_secret(cat, "momo_token") == "fresh-token")
            check("库为准：旧 uid 不覆盖新值", credential_store.get_secret(cat, "uid") == "fresh-uid")
            check("config 旧键剔除", all(
                k not in cfg["nikki"] for k in credential_store.NIKKI_GACHA_SECRET_KEYS
            ))
            check("非密钥配置保留", cfg["nikki"].get("crystal_exchange") == {"enabled": True})

            moved2 = credential_store.migrate_nikki_gacha_secrets_from_config(cfg, persist=False)
            check("幂等复读", moved2 is False)

            # 库空键（空串视为缺失）应能从 config 迁入
            credential_store.delete_secret(cat, "momo_token")
            cfg2 = {"nikki": {"momo_token": "re-imported"}}
            credential_store.migrate_nikki_gacha_secrets_from_config(cfg2, persist=False)
            check("库空键从 config 迁入", credential_store.get_secret(cat, "momo_token") == "re-imported")

            creds = credential_store.load_nikki_gacha_credentials(cfg={"nikki": {}})
            check("load 返回 DB 值", creds["momo_token"] == "re-imported" and creds["uid"] == "fresh-uid")
        finally:
            credential_store._db = original_db

    print("[3] flet 接线静态护栏")
    flet_src = (PROJECT_ROOT / "src" / "game_auto" / "ui" / "flet_app.py").read_text(encoding="utf-8")
    check("预填走 load_nikki_gacha_credentials", "credential_store.load_nikki_gacha_credentials()" in flet_src)
    check(
        "快照三件套写库",
        flet_src.count("credential_store.set_secret(credential_store.NIKKI_GACHA_CATEGORY") >= 3,
    )
    match = re.search(r"def _apply_nikki_config_to_controls.*?(?=\n    def )", flet_src, re.S)
    body = match.group(0) if match else ""
    check("预填体不读 config 旧 momo 键", body != "" and 'config.get("momo_token")' not in body and 'config.get("momo_id")' not in body)
    store_src = (PROJECT_ROOT / "src" / "game_auto" / "services" / "credential_store.py").read_text(encoding="utf-8")
    check("迁移读 legacy 键 nikki", 'cfg.get(NIKKI_LEGACY_CONFIG_KEY)' in store_src)

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项 -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
