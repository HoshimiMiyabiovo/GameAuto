# -*- coding: utf-8 -*-
"""settings 运行时配置快照与刷新串行化回归（2026-12-12）。

背景：APPS / APP_ORDER 是模块级可变全局，各模块此前 `from ..settings import APPS`
持有同一个 dict，靠 apply_runtime_config 原地 clear()+update() 热更新。由此带来：
- 多写者（GUI / WebUI / 任务线程）并发刷新时 clear/update 可能交错；
- 读者能在 clear 与 update 之间读到空 dict / 半新 dict；
- 测试拿到的引用会被后续刷新改掉（隔离困难）。

本套件锁住改造后的契约：
[1] get_apps / get_app_order / get_app_config 返回快照：改返回值、后续刷新都不影响已取快照
[2] apply_runtime_config 与读访问器共用 _RUNTIME_LOCK：别的线程持锁时两边都阻塞
[3] 刷新仍原地更新全局对象（老式 `from ..settings import APPS` 的引用仍能看到新内容）

跑法：.venv\\Scripts\\python.exe tests\\suite_settings_snapshot_20261212.py
"""

import sys
import threading
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.settings as st  # noqa: E402

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def test_snapshot_copies():
    print("[1] 访问器返回快照，不是共享引用")
    apps = st.get_apps()
    order = st.get_app_order()
    check("get_apps 返回副本", apps is not st.APPS)
    check("get_app_order 返回新列表", order is not st.APP_ORDER)
    if not order:
        check("APP_ORDER 非空", False, order)
        return
    key = order[0]
    apps[key]["display_name"] = "__test_mutated__"
    order.append("__test_mutated__")
    check("改快照不影响全局 apps",
          st.get_apps().get(key, {}).get("display_name") != "__test_mutated__")
    check("改快照不影响全局 order", "__test_mutated__" not in st.get_app_order())

    cfg = st.get_app_config(key)
    cfg["launcher"] = "__test_mutated__"
    check("get_app_config 是深拷贝",
          st.get_app_config(key).get("launcher") != "__test_mutated__")
    check("未知 app 返回空 dict", st.get_app_config("__not_exists__") == {})


def test_refresh_isolated_from_snapshot():
    print("[2] 刷新后已取快照不变，老快照不跟着变")
    snapshot = st.get_apps()
    snapshot_names = set(snapshot)
    st.apply_runtime_config({"apps": {"ZzFakeApp": {"display_name": "假应用"}}})
    check("全局已含新 app", "ZzFakeApp" in st.get_apps())
    check("刷新不改动旧快照", set(snapshot) == snapshot_names and "ZzFakeApp" not in snapshot)


def test_write_serialization():
    print("[3] 刷新在 _RUNTIME_LOCK 上串行")
    done = []
    st._RUNTIME_LOCK.acquire()
    try:
        worker = threading.Thread(
            target=lambda: done.append(st.apply_runtime_config({"apps": {}})),
            daemon=True,
        )
        worker.start()
        worker.join(0.3)
        blocked = worker.is_alive() and not done
    finally:
        st._RUNTIME_LOCK.release()
    worker.join(3.0)
    check("别的线程持锁时刷新阻塞", blocked)
    check("释放后刷新完成", bool(done) and not worker.is_alive())


def test_read_snapshot_locking():
    print("[4] 读访问器在同一把锁内取快照")
    results = []
    st._RUNTIME_LOCK.acquire()
    try:
        worker = threading.Thread(target=lambda: results.append(st.get_apps()), daemon=True)
        worker.start()
        worker.join(0.3)
        blocked_apps = worker.is_alive() and not results
    finally:
        st._RUNTIME_LOCK.release()
    worker.join(3.0)
    check("持锁期间 get_apps 阻塞", blocked_apps)
    check("释放后 get_apps 返回", len(results) == 1 and isinstance(results[0], dict))

    order_result = []
    st._RUNTIME_LOCK.acquire()
    try:
        worker2 = threading.Thread(target=lambda: order_result.append(st.get_app_order()), daemon=True)
        worker2.start()
        worker2.join(0.3)
        blocked_order = worker2.is_alive() and not order_result
    finally:
        st._RUNTIME_LOCK.release()
    worker2.join(3.0)
    check("持锁期间 get_app_order 阻塞", blocked_order)
    check("释放后 get_app_order 返回", len(order_result) == 1 and isinstance(order_result[0], list))


def test_in_place_refresh_contract():
    print("[5] 原地刷新：老式直接引用仍能看到新内容")
    legacy_ref = st.APPS  # 模拟 `from ..settings import APPS`
    st.apply_runtime_config({"apps": {"ZzFakeApp2": {"display_name": "假应用2"}}})
    check("全局对象身份不变", st.APPS is legacy_ref)
    check("老引用能看到新内容", "ZzFakeApp2" in legacy_ref)


def main():
    baseline = st.apply_runtime_config()
    try:
        test_snapshot_copies()
        test_refresh_isolated_from_snapshot()
        test_write_serialization()
        test_read_snapshot_locking()
        test_in_place_refresh_contract()
    finally:
        # 恢复本机配置（apply 不写盘，只重建全局）
        st.apply_runtime_config(baseline)
    if FAILURES:
        print(f"\nFAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        sys.exit(1)
    print("\nALL PASS")


if __name__ == "__main__":
    main()
