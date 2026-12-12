# -*- coding: utf-8 -*-
"""flow_configs 加载期 schema 校验回归（2026-12-12）。

背景：流程步骤是**字符串分发**的（`run_flow` 的 if/elif 链 + `_BUILTIN_ACTIONS`
+ `_dispatch_step_action`），没有枚举类型兜底。写错配置的四种后果：
① 错 action + 有 template：模板照样匹配，"步骤成功"但一次点击都不发；
② 错 action + 无 template：耗满超时后报"未匹配模板/OCR"，看着像界面没出现；
③ 错 confirm_type：静默降级成"无确认"；④ 模板缺失 / 键名写错 / 日志来源写错：
跑到中途才炸。

`schema` 校验在 `run_flow` 启动进程之前把这些查出来。本套件锁定：
1. 合法配置零结论（含仓库里实际在用的写法：clicks=0、wait_for_log 不带 pattern、
   press_key 的 oem3/escape、items/shop_groups 嵌套模板、x_frac/y_frac）；
2. 各类错误写法各报一条 error，且错误信息能自解释；
3. 校验器对畸形输入不抛异常（宁可漏报也不能把正常流程拦死）；
4. `run_flow` 在启动进程之前拒绝执行，不拉 exe；
5. `BUILTIN_ACTIONS` 与执行侧的 `_STEP_ACTION_SPECS` 注册表一一对应（登记了没
   实现、实现了没登记、目标函数名拼错都判红）。

口径：按 01-workflow.md「配置内容不参与回归断言」——所有合成配置都在本套件内
构造，不读 flow_configs.json / flow_configs.example.json。
"""

import ast
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


# 模板一律"存在"的桩：结构类用例不该被文件系统牵着走
ALWAYS = lambda _path: True  # noqa: E731
NEVER = lambda _path: False  # noqa: E731


def run(cfg, path_exists=ALWAYS, check_templates=True):
    return schema.validate_flow_config(
        cfg, "FAKE_FLOW", path_exists=path_exists, check_templates=check_templates
    )


def messages(issues):
    return " | ".join(str(i) for i in issues)


def base_flow(steps):
    return {
        "enabled": True,
        "window_title_keywords": ["SomeApp"],
        "steps": steps,
    }


def test_valid_flow():
    print("[1] 合法配置零结论（覆盖仓库在用的写法）")
    cfg = base_flow(
        [
            {"name": "点开始", "action": "click_template", "template": "assets/templates/XM开始.png"},
            {"name": "等加载", "action": "wait_template", "target_text": "加载完", "clicks": 0,
             "optional_if_missing": True},
            {"name": "确认开打", "action": "wait_template", "target_text": ["开始匹配", "匹配成功"],
             "clicks": 0, "on_fail": "retry_prev", "max_attempts": 2,
             "ocr_region_frac": [0.04, 0.67, 0.66, 0.86]},
            {"name": "固定点", "action": "click_fixed", "x_frac": 0.5, "y_frac": 0.96,
             "confirm_type": "none"},
            {"name": "等进程", "action": "wait_process", "process_name": "Foo.exe"},
            {"name": "按 ESC", "action": "press_key", "key": "escape", "verify_texts": ["商城"]},
            {"name": "打开手机", "action": "press_key", "key": "oem3"},
            {"name": "等状态", "action": "wait_for_log", "source": "WORKBUDDY",
             "pattern": r"\[Checkin\] refreshStatus -> active", "optional_if_missing": True},
            {"name": "核验领取", "action": "wait_for_log", "source": "WORKBUDDY",
             "since_step": "等状态"},
            {"name": "采购", "action": "zzz_shop_buy", "shop_groups": [
                {"tab_template": "assets/templates/a.png",
                 "items": [{"template": "assets/templates/b.png"}]},
            ]},
            {"name": "兑换", "action": "monthly_exchange", "items": []},
            {"name": "换血", "action": "self_update_swap", "require_step_hit": "点开始",
             "optional_if_missing": True},
            {"name": "清理", "action": "wool_open_close_app", "app_label": "Something"},
        ]
    )
    issues = run(cfg)
    check("无结论", issues == [], messages(issues))


def test_unknown_action():
    print("[2] action 写错：拦在启动前，而不是静默匹配-不点-报成功")
    cfg = base_flow([{"name": "点开始", "action": "click_templete",
                      "template": "assets/templates/XM开始.png"}])
    issues = schema.errors(run(cfg))
    check("报 error", len(issues) == 1, messages(issues))
    check("提示含未知 action 与可用清单",
          issues and "未知 action" in str(issues[0]) and "click_template" in str(issues[0]),
          messages(issues))


def test_missing_template_file():
    print("[3] 模板路径不存在：拦在启动前")
    cfg = base_flow([
        {"name": "点开始", "action": "click_template", "template": "assets/templates/没有这张.png"},
        {"name": "采购", "action": "zzz_shop_buy",
         "shop_groups": [{"items": [{"template": "assets/templates/也没有.png"}]}]},
    ])
    issues = schema.errors(run(cfg, path_exists=NEVER))
    check("两条模板缺失各报一条", len(issues) == 2, messages(issues))
    check("嵌套 items 模板也查",
          any("shop_groups[0].items[0].template" in str(i) for i in issues), messages(issues))
    check("关掉模板检查就不报", schema.errors(
        run(cfg, path_exists=NEVER, check_templates=False)) == [])


def test_enum_fields():
    print("[4] 枚举字段写错：confirm_type / on_fail / search_scope")
    cfg = base_flow([
        {"name": "点一下", "action": "click_template", "template": "t.png",
         "confirm_type": "click", "on_fail": "retry", "search_scope": "fullscreen"},
    ])
    issues = schema.errors(run(cfg))
    text = messages(issues)
    check("三条都报", len(issues) == 3, text)
    check("confirm_type 提示降级语义", "静默降级" in text, text)
    check("on_fail 提示实际按 retry_step", "retry_step" in text, text)
    check("search_scope 提示实际按 window", "window" in text, text)


def test_fixed_click():
    print("[5] click_fixed 坐标：缺字段 / 越界 / 合法")
    bad = schema.errors(run(base_flow([{"name": "点头像", "action": "click_fixed", "y_frac": 0.9}])))
    check("缺 x_frac 报 error", len(bad) == 1 and "x_frac" in str(bad[0]), messages(bad))
    bad = schema.errors(run(base_flow([{"name": "点头像", "action": "click_fixed",
                                        "x_frac": 1.2, "y_frac": 0.9}])))
    check("越界报 error", len(bad) == 1 and "越界" in str(bad[0]), messages(bad))
    check("合法不报", schema.errors(run(base_flow([
        {"name": "点头像", "action": "click_fixed", "x_frac": 0.02, "y_frac": 0.97}]))) == [])


def test_required_fields():
    print("[6] 必填字段：定位入口 / process_name / 日志来源")
    bad = schema.errors(run(base_flow([{"name": "等按钮", "action": "wait_template"}])))
    check("wait_template 无定位入口报 error",
          len(bad) == 1 and "定位入口" in str(bad[0]), messages(bad))
    bad = schema.errors(run(base_flow([{"name": "等进程", "action": "wait_process"}])))
    check("wait_process 缺 process_name 报 error",
          len(bad) == 1 and "process_name" in str(bad[0]), messages(bad))
    bad = schema.errors(run(base_flow([
        {"name": "核验日志", "action": "wool_verify_log", "source": "MINIMAX2"}])))
    check("日志来源不在白名单报 error",
          len(bad) == 1 and "MINIMAX" in str(bad[0]), messages(bad))
    bad = schema.errors(run(base_flow([
        {"name": "等日志", "action": "wait_for_log", "source": "TRAE", "pattern": "([unclosed"}])))
    check("pattern 非法正则报 error",
          len(bad) == 1 and "正则" in str(bad[0]), messages(bad))


def test_press_key():
    print("[7] press_key 键名映射")
    aliases = schema._known_key_aliases()
    check("别名表可取到（否则下面两条只做形状校验）", isinstance(aliases, dict))
    check("escape/oem3/f 都是合法键",
          all(schema._key_configuration_ok(k, aliases) for k in ("escape", "oem3", "F1", "l")))
    check("空键不合法", not schema._key_configuration_ok("", aliases))
    check("多字符非别名不合法", not schema._key_configuration_ok("escapex", aliases))
    check("别名表缺失时不误报", schema._key_configuration_ok("oem3", {}))
    # 空 key 不算错：press_key 的执行口径是 `step.get("key") or "escape"`，
    # 不写键名 = 默认 ESC；真正会崩的是"写了但映射不了"（_scancode_vk 抛 ValueError）
    check("空 key 走默认 ESC，不报",
          schema.errors(run(base_flow([{"name": "按键", "action": "press_key", "key": ""}]))) == [])
    bad = schema.errors(run(base_flow([{"name": "按键", "action": "press_key", "key": "f13"}])))
    check("映射不了的键报 error", len(bad) == 1 and "key" in str(bad[0]), messages(bad))


def test_step_names():
    print("[8] 步骤名：重名 / 缺失 / 跨步骤引用")
    bad = schema.errors(run(base_flow([
        {"name": "点开始", "action": "wait_process", "process_name": "a.exe"},
        {"name": "点开始", "action": "wait_process", "process_name": "a.exe"},
    ])))
    check("重名报 error", len(bad) == 1 and "重复" in str(bad[0]), messages(bad))
    warns = schema.warnings(run(base_flow([{"action": "wait_process", "process_name": "a.exe"}])))
    check("缺 name 只报 warning", len(warns) == 1 and "name" in str(warns[0]), messages(warns))
    bad = schema.errors(run(base_flow([
        {"name": "等日志", "action": "wait_for_log", "source": "WORKBUDDY", "since_step": "不存在的步"},
    ])))
    check("since_step 引用悬空报 error", len(bad) == 1 and "since_step" in str(bad[0]), messages(bad))
    bad = schema.errors(run(base_flow([
        {"name": "换血", "action": "self_update_swap", "require_step_hit": "不存在"},
    ])))
    check("require_step_hit 引用悬空报 error",
          len(bad) == 1 and "require_step_hit" in str(bad[0]), messages(bad))


def test_numeric_fields():
    print("[9] 数值字段：clicks=0 合法（只等不点），负数/布尔/0 次重试不合法")
    check("clicks=0 不报", schema.errors(run(base_flow([
        {"name": "等加载", "action": "wait_template", "target_text": "加载完", "clicks": 0}]))) == [])
    bad = schema.errors(run(base_flow([
        {"name": "点", "action": "click_template", "template": "t.png", "clicks": -1}])))
    check("clicks=-1 报 error", len(bad) == 1 and "clicks" in str(bad[0]), messages(bad))
    bad = schema.errors(run(base_flow([
        {"name": "点", "action": "click_template", "template": "t.png", "max_attempts": 0}])))
    check("max_attempts=0 报 error", len(bad) == 1 and "max_attempts" in str(bad[0]), messages(bad))
    bad = schema.errors(run(base_flow([
        {"name": "点", "action": "click_template", "template": "t.png", "timeout_sec": True}])))
    check("timeout_sec=true 报 error（bool 不当 1 秒）",
          len(bad) == 1 and "timeout_sec" in str(bad[0]), messages(bad))
    bad = schema.errors(run(base_flow([
        {"name": "点", "action": "click_template", "template": "t.png",
         "ocr_region_frac": [0.0, 0.5, 1.4]}])))
    check("比例框长度/越界报 error", len(bad) == 1 and "ocr_region_frac" in str(bad[0]), messages(bad))


def test_structure_robustness():
    print("[10] 畸形输入不抛异常（宁可漏报也不拦死正常流程）")
    cases = [
        None, [], {}, {"steps": "not-a-list"}, {"steps": []},
        {"steps": ["不是对象"]}, {"steps": [{"action": 123}]},
        {"steps": [{"name": "x", "action": "click_template", "template": 5, "items": "x"}]},
    ]
    ok = True
    detail = ""
    for case in cases:
        try:
            issues = schema.validate_flow_config(case, "BROKEN")
            if not any(i.level == schema.LEVEL_ERROR for i in issues):
                ok = False
                detail = f"未报错: {case!r}"
        except Exception as exc:  # noqa: BLE001 - 就是要证明不抛
            ok = False
            detail = f"{case!r} 抛了 {type(exc).__name__}: {exc}"
    check("畸形输入都返回 error 而不抛", ok, detail)


def test_run_flow_gate():
    print("[11] run_flow 在启动进程之前拒绝执行")
    logger = __import__("logging").getLogger("GameAutoTest")
    orig_load, orig_launch = ffr._load_flow_config, ffr._launch_maybe_elevated
    orig_cursor, orig_exe = ffr._clear_parked_failsafe_cursor, ffr._resolve_exe_path
    launched = []
    try:
        ffr._clear_parked_failsafe_cursor = lambda _logger: None
        ffr._launch_maybe_elevated = lambda _logger, exe: launched.append(exe) or 4242

        # 坏配置：action 拼错
        ffr._load_flow_config = lambda _key: base_flow([
            {"name": "点开始", "action": "click_templete", "template": "t.png"}])
        ffr._resolve_exe_path = lambda *a, **kw: "C:/fake/app.exe"
        ok, msg = ffr.run_flow(logger, "FAKE_FLOW")
        check("返回失败", ok is False, msg)
        check("说明指向配置校验", "流程配置校验未通过" in msg, msg)
        check("没有解析/启动 exe", launched == [], f"{launched}")

        # 好配置（无模板依赖，不碰文件系统）：过了校验继续走到 exe 解析
        ffr._load_flow_config = lambda _key: base_flow([
            {"name": "等进程", "action": "wait_process", "process_name": "app.exe"}])
        ffr._resolve_exe_path = lambda *a, **kw: ""
        ok, msg = ffr.run_flow(logger, "FAKE_FLOW")
        check("好配置不再报校验失败", "流程配置校验未通过" not in msg, msg)
        check("继续走到 exe 解析", "未找到可执行文件" in msg, msg)

        # 模板文件缺失也要拦（路径刻意取一个不存在的名字，不依赖仓库内容）
        ffr._load_flow_config = lambda _key: base_flow([
            {"name": "点开始", "action": "click_template",
             "template": "assets/templates/__schema_probe_missing__.png"}])
        ffr._resolve_exe_path = lambda *a, **kw: "C:/fake/app.exe"
        launched.clear()
        ok, msg = ffr.run_flow(logger, "FAKE_FLOW")
        check("模板缺失被拦", ok is False and "流程配置校验未通过" in msg, msg)
        check("模板缺失也没启动进程", launched == [], f"{launched}")

        # 关掉流程开关时优先报禁用（校验不抢在 disable 之前）
        disabled = base_flow([{"name": "点", "action": "click_templete"}])
        disabled["enabled"] = False
        ffr._load_flow_config = lambda _key: disabled
        ok, msg = ffr.run_flow(logger, "FAKE_FLOW")
        check("禁用流程仍报禁用", "流程已禁用" in msg, msg)
    finally:
        ffr._load_flow_config = orig_load
        ffr._launch_maybe_elevated = orig_launch
        ffr._clear_parked_failsafe_cursor = orig_cursor
        ffr._resolve_exe_path = orig_exe


def _module_defines(module, name):
    """注册表指向的模块源码里是否真有这个函数（解析源码，不 import runtime）。

    为什么不用 import：这些模块会拉起 win32 / pyautogui / OCR 与各游戏专属依赖，
    套件导一遍既慢、又会因缺包假红。而函数名写错恰恰是注册表最想拦的回归——
    2026-12-12 把 23 个 `from .x import y` 换成表里的字符串之后，拼错只会在真正
    跑到那一步时炸，加载期校验查不出来。
    """
    path = Path(ffr.__file__).resolve().parent / (module.lstrip(".") + ".py")
    if not path.is_file():
        return False
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return any(
        isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
        for n in ast.walk(tree)
    )


def test_dispatch_registry_consistency():
    print("[12] BUILTIN_ACTIONS 与内建动作注册表一一对应")
    check("执行器引用的是同一份清单", ffr._BUILTIN_ACTIONS is schema.BUILTIN_ACTIONS)
    specs = ffr._STEP_ACTION_SPECS
    missing_spec = sorted(set(schema.BUILTIN_ACTIONS) - set(specs))
    extra_spec = sorted(set(specs) - set(schema.BUILTIN_ACTIONS))
    check("每个登记的动作都有执行规格", missing_spec == [], f"缺规格: {missing_spec}")
    check("没有未登记的动作规格", extra_spec == [], f"未登记: {extra_spec}")
    check("简单动作不重复出现在内建清单",
          not (set(schema.SIMPLE_ACTIONS) & set(schema.BUILTIN_ACTIONS)))
    # 每条规格都要能解析到真实实现：模块动作的函数名是字符串（拼错只会在运行期
    # 炸），custom 形态要求 target 是可调用对象且形态名认识。
    unresolved = []
    for action, spec in specs.items():
        if spec.style == ffr._STYLE_CUSTOM:
            if not callable(spec.target):
                unresolved.append(f"{action}(custom 目标不是函数)")
            continue
        if spec.style not in ffr._STEP_ACTION_STYLES:
            unresolved.append(f"{action}(未知形态 {spec.style})")
        elif not _module_defines(spec.module, spec.target):
            unresolved.append(f"{action}({spec.module}.{spec.target})")
    check("每条规格的执行目标都存在", unresolved == [], f"解析不到: {unresolved}")


def main():
    test_valid_flow()
    test_unknown_action()
    test_missing_template_file()
    test_enum_fields()
    test_fixed_click()
    test_required_fields()
    test_press_key()
    test_step_names()
    test_numeric_fields()
    test_structure_robustness()
    test_run_flow_gate()
    test_dispatch_registry_consistency()
    print()
    if FAILURES:
        print(f"FAIL: {len(FAILURES)} 项未通过: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
