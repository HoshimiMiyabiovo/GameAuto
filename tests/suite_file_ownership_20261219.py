# -*- coding: utf-8 -*-
"""保存文件时归还登录用户所有权（2026-12-19）。

背景：项目以管理员（UAC 提权）运行时，新落盘文件默认所有者是
BUILTIN\\Administrators，普通权限下编辑/删除/同步会受限。本套件锁：
1. `services/file_ownership.py` 的登录用户解析（活动会话 → 回退进程用户）与
   `ensure_owner_full_control` 契约（永不抛异常；缺失路径/未知用户返回 False；
   已是登录用户所有或修正成功返回 True）；
2. 核心保存接线：`settings.manager.atomic_write_json`、`settings.paths.ensure_flow_config_path`、
   `logging_setup.OwnedTimedRotatingFileHandler`、`storage.WorkflowDB`、
   `services.update_retry_queue.save_entries`——落盘后文件所有者均为当前登录用户，
   且 owner 修正失败不阻断保存；
3. 启动存量修复 `repair_existing_ownership`：扫描计数、目录递归、仅所有者不符才改、
   非所有者字段保持；测试进程 `start_ownership_repair_async()` 不启动线程。

沙箱注意：DSH 沙箱低完整性令牌会拒绝 SetNamedSecurityInfo（改 DACL 也是
Access Denied），所以"真实把 Administrators 名下文件抢回来"这一步在沙箱里无法
实测；本套件验证不依赖真实改 owner 的分支（owner 已是登录用户 + 打桩模拟不符），
真实提权环境下首次运行会由 `ensure_owner_full_control` 走完整改 owner + 授权 ACE。

跑法：python tests\\suite_file_ownership_20261219.py
"""

import getpass
import io
import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _owner_is_logged_in_user(path) -> bool:
    """用模块自身的 Win32 owner 查询确认文件所有者是当前登录用户。"""
    from game_auto.services import file_ownership as fo

    account = fo.get_logged_in_user()
    sid_bytes = fo._lookup_sid_bytes(account) if account else None
    if sid_bytes is None:
        return False
    sid = fo._sid_handle(sid_bytes)
    return bool(fo._owner_matches(os.path.abspath(str(path)), sid[1]))


def _mkdtemp(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


def test_user_resolution():
    print("[1] 登录用户解析 + 回退")
    from game_auto.services import file_ownership as fo

    fo.get_logged_in_user.cache_clear()
    user = fo.get_logged_in_user()
    check("能解析到登录用户", bool(user), user)
    check("登录用户能查到 SID", bool(user) and fo._lookup_sid_bytes(user) is not None, user)
    check("解析结果被缓存（同对象/同值）", fo.get_logged_in_user() == user, user)

    expected = os.environ.get("USERNAME") or getpass.getuser()
    original = fo._active_session_account

    def _boom():
        raise RuntimeError("wts unavailable")

    try:
        fo._active_session_account = _boom
        fo.get_logged_in_user.cache_clear()
        fallback = fo.get_logged_in_user()
    finally:
        fo._active_session_account = original
        fo.get_logged_in_user.cache_clear()
    fallback_name = str(fallback or "").rsplit("\\", 1)[-1]
    check("会话枚举异常时回退进程用户", fallback_name.lower() == str(expected).lower(),
          (fallback, expected))
    check("回退后 SID 仍可解析", bool(fallback) and fo._lookup_sid_bytes(fallback) is not None, fallback)


def test_ensure_contract():
    print("[2] ensure_owner_full_control 契约")
    from game_auto.services import file_ownership as fo

    tmp = _mkdtemp("ga_fileown_contract_")
    try:
        target = tmp / "data.txt"
        target.write_text("hello", encoding="utf-8")
        sub = tmp / "sub"
        sub.mkdir()
        nested = sub / "nested.json"
        nested.write_text("{}", encoding="utf-8")

        check("文件修正返回 True", fo.ensure_owner_full_control(target) is True)
        check("文件所有者就是登录用户", _owner_is_logged_in_user(target))
        check("目录修正返回 True", fo.ensure_owner_full_control(tmp) is True)
        check("目录递归修正返回 True", fo.ensure_owner_full_control(tmp, recursive=True) is True)
        check("不存在的路径返回 False", fo.ensure_owner_full_control(tmp / "missing.txt") is False)
        check("None 路径不抛异常且返回 False", fo.ensure_owner_full_control(None) is False)
        check("未知账户返回 False 且不抛异常",
              fo.ensure_owner_full_control(target, user="NoSuchUser_ga_fileown_zzz") is False)
        content = target.read_text(encoding="utf-8")
        check("修正所有权不改文件内容", content == "hello", content)

        # 所有者不符分支：打桩让 owner 查询返回 False，验证会调用改 owner + ACE 的实现
        calls = []

        def _fake_apply(path, sid_ptr, is_dir):
            calls.append((os.path.basename(path), bool(is_dir)))
            return 0

        with patch.object(fo, "_owner_matches", return_value=False), \
                patch.object(fo, "_apply_owner_and_acl", side_effect=_fake_apply):
            ok = fo.ensure_owner_full_control(target)
        check("所有者不符时调用改 owner + ACE", ok is True and calls == [("data.txt", False)], calls)

        # 底层异常不得穿透到保存链路
        with patch.object(fo, "_owner_matches", side_effect=RuntimeError("boom")):
            check("owner 查询异常被吞掉返回 False", fo.ensure_owner_full_control(target) is False)
        with patch.object(fo, "_owner_matches", return_value=False), \
                patch.object(fo, "_apply_owner_and_acl", side_effect=RuntimeError("acl boom")):
            check("ACL 修正异常被吞掉返回 False", fo.ensure_owner_full_control(target) is False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_atomic_write_hook():
    print("[3] atomic_write_json 落盘前调用权限修正")
    from game_auto.settings import manager as m
    from game_auto.services import file_ownership as fo

    tmp = _mkdtemp("ga_fileown_atomic_")
    try:
        target = tmp / "cache.json"
        calls = []
        original = m.ensure_owner_full_control

        def _spy(path, *args, **kwargs):
            calls.append((str(path), os.path.exists(str(path))))
            return original(path, *args, **kwargs)

        with patch.object(m, "ensure_owner_full_control", side_effect=_spy):
            m.atomic_write_json(target, {"ok": True, "n": 1})
        saved = json.loads(target.read_text(encoding="utf-8"))
        check("JSON 正常落盘", saved == {"ok": True, "n": 1}, saved)
        check("落盘前对临时文件调用权限修正一次",
              len(calls) == 1 and calls[0][1] is True and Path(calls[0][0]).parent == tmp, calls)
        check("替换后的目标文件所有者为登录用户", _owner_is_logged_in_user(target))

        # 权限修正拿不到 SID（等价于修正失败）时保存照样成功
        target2 = tmp / "cache2.json"
        with patch.object(fo, "_lookup_sid_bytes", return_value=None):
            m.atomic_write_json(target2, {"fallback": "ok"})
        check("权限修正失败不阻断保存",
              target2.exists() and json.loads(target2.read_text(encoding="utf-8")) == {"fallback": "ok"})

        # 权限修正内部抛异常也不能让保存失败（模块契约：所有异常在内部吞掉）
        target3 = tmp / "cache3.json"
        with patch.object(fo, "get_logged_in_user", side_effect=RuntimeError("boom")):
            m.atomic_write_json(target3, {"still": "saved"})
        check("权限修正内部异常不影响保存",
              target3.exists() and json.loads(target3.read_text(encoding="utf-8")) == {"still": "saved"})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_flow_config_copy_hook():
    print("[4] ensure_flow_config_path 复制后归还所有权")
    from game_auto.settings import paths as p
    from game_auto.services import file_ownership as fo

    tmp = _mkdtemp("ga_fileown_flowcfg_")
    try:
        example = tmp / "flow.example.json"
        example.write_text(json.dumps({"flows": {}}), encoding="utf-8")
        target = tmp / "flow.json"
        calls = []
        original = fo.ensure_owner_full_control

        def _spy(path, *args, **kwargs):
            calls.append(str(path))
            return original(path, *args, **kwargs)

        with patch.object(p, "FLOW_CONFIG_PATH", target), \
                patch.object(p, "FLOW_CONFIG_EXAMPLE_PATH", example), \
                patch.object(fo, "ensure_owner_full_control", side_effect=_spy):
            got = p.ensure_flow_config_path()
        check("返回本地 flow_configs 路径", Path(got) == target, got)
        check("示例配置已复制", target.exists() and json.loads(target.read_text(encoding="utf-8")) == {"flows": {}})
        check("复制后调用权限修正", len(calls) == 1 and Path(calls[0]) == target, calls)
        check("复制文件所有者为登录用户", _owner_is_logged_in_user(target))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_logging_handler_hook():
    print("[5] OwnedTimedRotatingFileHandler 创建/轮转时归还所有权")
    from game_auto.services import file_ownership as fo
    from game_auto.services import logging_setup

    tmp = _mkdtemp("ga_fileown_log_")
    handler = None
    try:
        log_path = tmp / "auto_runner.log"
        calls = []
        original = logging_setup.ensure_owner_full_control

        def _spy(path, *args, **kwargs):
            calls.append(str(path))
            return original(path, *args, **kwargs)

        with patch.object(logging_setup, "ensure_owner_full_control", side_effect=_spy):
            handler = logging_setup.OwnedTimedRotatingFileHandler(
                str(log_path), when="midnight", interval=1, backupCount=0, encoding="utf-8"
            )
            handler.handle(logging.LogRecord("GameTest", logging.INFO, __file__, 1, "log-line", None, None))
            handler.flush()
            handler.close()
            handler = None
        check("日志文件已创建", log_path.exists())
        check("日志内容写入", "log-line" in log_path.read_text(encoding="utf-8"))
        check("打开日志文件时调用权限修正", bool(calls) and Path(calls[0]) == log_path, calls)
        check("日志文件所有者为登录用户", _owner_is_logged_in_user(log_path))
    finally:
        if handler is not None:
            try:
                handler.close()
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)


def test_workflow_db_hook():
    print("[6] WorkflowDB 建库后归还所有权")
    from game_auto.services import file_ownership as fo
    from game_auto.storage import workflow_db as wdb

    tmp = _mkdtemp("ga_fileown_db_")
    try:
        db_path = tmp / "workflow.sqlite3"
        calls = []
        original = wdb.ensure_owner_full_control

        def _spy(path, *args, **kwargs):
            calls.append(str(path))
            return original(path, *args, **kwargs)

        with patch.object(wdb, "ensure_owner_full_control", side_effect=_spy):
            wdb.WorkflowDB(str(db_path))
        check("数据库文件已创建", db_path.exists())
        check("建库后对主库调用权限修正", str(db_path) in calls, calls)
        check("数据库文件所有者为登录用户", _owner_is_logged_in_user(db_path))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_retry_queue_hook():
    print("[7] update_retry_queue.save_entries 保存后归还所有权")
    from game_auto.services import file_ownership as fo
    from game_auto.services import update_retry_queue as urq

    tmp = _mkdtemp("ga_fileown_retry_")
    try:
        queue_path = tmp / "update_retries.json"
        calls = []
        original = urq.ensure_owner_full_control

        def _spy(path, *args, **kwargs):
            calls.append(str(path))
            return original(path, *args, **kwargs)

        with patch.object(urq, "ensure_owner_full_control", side_effect=_spy):
            saved = urq.save_entries([{"app_key": "FixtureApp", "attempt": 0}], path=queue_path)
        data = json.loads(queue_path.read_text(encoding="utf-8"))
        check("队列保存成功", saved is True and isinstance(data, list) and len(data) == 1, (saved, data))
        check("保存后调用权限修正", calls == [str(queue_path)], calls)
        check("队列文件所有者为登录用户", _owner_is_logged_in_user(queue_path))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_repair_existing():
    print("[8] repair_existing_ownership 存量修复")
    from game_auto.services import file_ownership as fo

    tmp = _mkdtemp("ga_fileown_repair_")
    try:
        (tmp / "logs").mkdir()
        (tmp / "logs" / "old.log").write_text("x", encoding="utf-8")
        (tmp / "cache").mkdir()
        (tmp / "cache" / "c.json").write_text("{}", encoding="utf-8")
        (tmp / "cache" / "nested").mkdir()
        (tmp / "cache" / "nested" / "d.txt").write_text("d", encoding="utf-8")

        stats = fo.repair_existing_ownership([tmp, tmp / "missing-path"])
        expected_entries = 7  # tmp + logs + old.log + cache + c.json + nested + d.txt
        check("扫描条目数含目录与递归文件", stats["scanned"] == expected_entries, stats)
        check("已有文件修正无失败", stats["failed"] == 0, stats)
        check("存量文件所有者为登录用户",
              all(_owner_is_logged_in_user(p) for p in (
                  tmp, tmp / "logs", tmp / "logs" / "old.log", tmp / "cache",
                  tmp / "cache" / "c.json", tmp / "cache" / "nested", tmp / "cache" / "nested" / "d.txt")))
        check("存量修复不改文件内容", (tmp / "cache" / "nested" / "d.txt").read_text(encoding="utf-8") == "d")

        # 所有者为他人分支：打桩 owner 查询全 False + 改权限成功，验证目录/文件都递归修
        calls = []

        def _fake_apply(path, sid_ptr, is_dir):
            calls.append((Path(path).relative_to(tmp).as_posix() if Path(path) != tmp else ".", bool(is_dir)))
            return 0

        with patch.object(fo, "_owner_matches", return_value=False), \
                patch.object(fo, "_apply_owner_and_acl", side_effect=_fake_apply):
            stats2 = fo.repair_existing_ownership([tmp])
        check("所有者不符时全部修正",
              stats2["scanned"] == expected_entries and stats2["fixed"] == expected_entries
              and stats2["failed"] == 0, stats2)
        check("目录使用可继承 ACE / 文件用单文件 ACE",
              (".", True) in calls and ("logs", True) in calls
              and ("logs/old.log", False) in calls and ("cache/nested/d.txt", False) in calls, calls)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_async_repair_guarded_in_tests():
    print("[9] start_ownership_repair_async 测试进程不启动线程")
    from game_auto.services import file_ownership as fo

    with patch.object(fo, "repair_existing_ownership") as spy:
        got = fo.start_ownership_repair_async()
    check("测试进程返回 None", got is None, got)
    check("测试进程不触发后台修复", spy.call_count == 0, spy.call_count)


def main():
    test_user_resolution()
    test_ensure_contract()
    test_atomic_write_hook()
    test_flow_config_copy_hook()
    test_logging_handler_hook()
    test_workflow_db_hook()
    test_retry_queue_hook()
    test_repair_existing()
    test_async_repair_guarded_in_tests()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
