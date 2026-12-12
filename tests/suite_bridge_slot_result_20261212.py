# -*- coding: utf-8 -*-
"""UiBridge 槽返回值契约：`@Slot(...)` 必须声明 `result=`（2026-12-12）。

**为什么**：QML 调用 bridge 槽靠 Qt 元对象拿返回值。`@Slot()` 不带 `result=` 时
Qt 按 **void slot** 注册，QML 拿到 `undefined`——不报错、不崩，只是静默变成空
数据/恒 false。2026-09-29 事故：`getSetupItems` 缺 `result=str`，路径配置向导
18 项全空（「已配置 0/0」）；同区域的 `checkFileExists`/`saveSetupPaths` 同病，
路径验证恒红叉、保存成功也不跳转。`docs/conventions/03-ui-qml.md` 早就把排查
手法写下来了（遍历 `UiBridge.staticMetaObject` 看 `typeName()`，或正则扫
「`@Slot(...)` 无 result 但函数带 `-> 类型` 注解」），本套件把这两条固化成测试。

**两道检查，互补**：
1. **源码扫描（AST，任何环境都跑）**：`ui/bridge.py` + `bridge_views/*.py` +
   `bridge_backends/*.py` 里所有 `@Slot` 函数，只要有非 `None` 的返回注解却
   没写 `result=`，一律判红——这是能在 CI 机器上稳定复现的那一半。
2. **元对象核对（需要 PySide6，缺包则 SKIP）**：读 `UiBridge.staticMetaObject`，
   找出 Qt 侧返回类型是 `void`、但 Python 侧带返回注解的槽。它比对的是
   **组合后的真实类**，能抓到「mixin 里写对了、组合处被覆盖」这类源码扫描
   看不出的问题（也是 03 分篇强调"stub bridge 测不出来"的原因）。
   注意：源码扫描看得更全（含未被 mixin 挂载的僵尸槽），元对象核对看得更真
   （含 C++ 侧实际注册结果），两者都留。

**口径**：注解为 `None`/`NoneType` 的槽视为"确实无返回值"，不判红。
元对象读取方式若在 PySide 升级后失效（抛异常），按 SKIP 处理并打印原因，
同时"读到 0 个槽"会判红，避免整段检查静默空转。
"""

import ast
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC = PROJECT_ROOT / "src"
UI_DIR = SRC / "game_auto" / "ui"
BRIDGE_FILE = UI_DIR / "bridge.py"

# 槽定义所在范围：bridge 本体 + 各 view/backend mixin（.bak 备份不算）
SLOT_SCAN_DIRS = (
    UI_DIR / "bridge_views",
    UI_DIR / "bridge_backends",
)

# 源码里至少应有这么多槽（低于此值说明扫描失效，而不是"都没问题"）
MIN_EXPECTED_SLOTS = 80

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _ui_py_files():
    files = []
    if BRIDGE_FILE.is_file():
        files.append(BRIDGE_FILE)
    for directory in SLOT_SCAN_DIRS:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.py")):
            if ".bak" in path.name:
                continue
            files.append(path)
    return files


def _annotation_is_none(annotation):
    text = str(annotation or "").strip()
    return text in ("", "None", "NoneType", "None | None")


def _slot_defs():
    """扫源码里所有 `@Slot(...)` 函数，返回 [(path, lineno, name, has_result, annotation)]。"""
    found = []
    for path in _ui_py_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                dec_name = getattr(target, "attr", None) or getattr(target, "id", None)
                if dec_name != "Slot":
                    continue
                kwargs = {kw.arg for kw in dec.keywords} if isinstance(dec, ast.Call) else set()
                annotation = ast.unparse(node.returns) if node.returns is not None else None
                found.append((path, node.lineno, node.name, "result" in kwargs, annotation))
    return found


def test_source_declarations():
    print("[1] 源码扫描：带返回注解的 @Slot 必须写 result=")
    slots = _slot_defs()
    check(f"扫到足够的 @Slot（≥{MIN_EXPECTED_SLOTS}）", len(slots) >= MIN_EXPECTED_SLOTS,
          f"只扫到 {len(slots)} 个：{_ui_py_files()}")
    violations = [
        f"{path.name}:{line} {name} -> {annotation}（@Slot 无 result）"
        for path, line, name, has_result, annotation in slots
        if annotation and not has_result and not _annotation_is_none(annotation)
    ]
    check("没有「有注解但缺 result」的槽", violations == [], "；".join(violations))
    # 反向提醒：写了 result 但注解是 None 不是错，只是值得看一眼（不判红）
    odd = [
        f"{path.name}:{line} {name}"
        for path, line, name, has_result, annotation in slots
        if has_result and _annotation_is_none(annotation)
    ]
    if odd:
        print("  INFO result= 已写但无返回注解（%d 个）: %s" % (len(odd), "；".join(odd[:8])))


def test_metaobject_returns():
    print("[2] 元对象核对：UiBridge.staticMetaObject 里带注解的槽不能注册成 void")
    try:
        from PySide6.QtCore import QMetaMethod  # noqa: F401 - 只为确认依赖可用
        from game_auto.ui.bridge import UiBridge
    except ImportError as exc:
        print(f"  SKIP PySide6/项目包不可用（{type(exc).__name__}: {exc}）")
        return
    except Exception as exc:  # noqa: BLE001 - 导入期环境问题不该判红
        print(f"  SKIP 导入 UiBridge 失败（{type(exc).__name__}: {exc}）")
        return

    try:
        meta = UiBridge.staticMetaObject
        slot_names = {}
        for index in range(meta.methodCount()):
            method = meta.method(index)
            try:
                method_type = str(method.methodType())
            except Exception:  # noqa: BLE001 - 老版本枚举取值方式不同，按名字兜底
                method_type = ""
            if not method_type.endswith("Slot"):
                continue
            raw_name = method.name()
            name = raw_name.decode("utf-8", "ignore") if isinstance(raw_name, bytes) else str(raw_name)
            raw_ret = method.typeName()
            ret = raw_ret.decode("utf-8", "ignore") if isinstance(raw_ret, bytes) else str(raw_ret)
            slot_names[name] = ret
    except Exception as exc:  # noqa: BLE001 - 元对象 API 变更时降级为 SKIP
        print(f"  SKIP 读取 staticMetaObject 失败（{type(exc).__name__}: {exc}）")
        return

    check("元对象里读到了槽", len(slot_names) > 0, "读到 0 个槽，检查手段已失效，请更新套件")
    if not slot_names:
        return

    void_with_annotation = []
    checked = 0
    for name, ret in sorted(slot_names.items()):
        func = getattr(UiBridge, name, None)
        annotations = getattr(func, "__annotations__", None) or {}
        annotation = annotations.get("return")
        if annotation is None or _annotation_is_none(annotation):
            continue
        checked += 1
        if ret.strip().lower() == "void":
            void_with_annotation.append(f"{name} -> {annotation}（Qt 侧注册成 void）")
    check(
        "没有「Python 有注解、Qt 注册成 void」的槽",
        void_with_annotation == [],
        "；".join(void_with_annotation),
    )
    print(f"  INFO 元对象槽 {len(slot_names)} 个，其中带返回注解的 {checked} 个")

    # 源码里有、元对象里没有：mixin 没挂到桥上（僵尸槽）或名字被覆盖，值得人工看
    missing = sorted({name for _p, _l, name, _r, _a in _slot_defs()} - set(slot_names))
    if missing:
        print(f"  INFO 源码里有 @Slot 但元对象里没有（{len(missing)} 个，确认是否僵尸槽）: "
              f"{'、'.join(missing[:10])}")


def main():
    if not BRIDGE_FILE.is_file():
        print(f"FAIL 找不到 {BRIDGE_FILE}")
        return 1
    test_source_declarations()
    test_metaobject_returns()
    print()
    if FAILURES:
        print(f"FAIL: {len(FAILURES)} 项未通过: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
