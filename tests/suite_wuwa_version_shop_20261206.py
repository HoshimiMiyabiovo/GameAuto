# -*- coding: utf-8 -*-
"""鸣潮「海市兑换 → 残振珊瑚」随版本买满折扣抽卡道具（2026-12-06）。

背景（用户 2026-12-06 截图 + 口述）：海市兑换的残振珊瑚页有三件 -46% 抽卡道具，
只买两件**金色限定**——浮金波纹（角色活动唤取）+ 铸潮波纹（武器活动唤取），
单价 70（原价 128）、每件限购 7，买满共 980 珊瑚；唤声涡纹是常驻唤取道具不买。

为什么不是 monthly_flow：该商店「部分商品限购次数将随新版本更新重置」，与自然月
无关。一个月里跨一次版本时，月度标记会把新版本的份额误判成「本月已买」；一个月
两个版本时月度标记又只买一次。故复用崩铁「戏言成真」的 version_cycle 门控（更新
日历版本号变化才跑、未开服顺延、日历不可用 42 天 CD 兜底）。

本套件锁：
[1] flow_configs 双份静态断言（example 必查 / 本地文件存在才镜像）：导航链
    ESC→商城→海市兑换→残振珊瑚、页签内容强校验（不能用两个页签都有的商品名）、
    清单与买满参数、确认词表、模板文件存在、进程名不含通用 launcher.exe；
    #685 登录页确认步骤（optional + disappear 确认 + exact OCR 兜底）与其位置；
    游戏启动确认等 Client-Win64-Shipping.exe（真正持有窗口的 UE 客户端）并放宽
    切锚等待，第 5/6 步补出现即切锚兜底（2026-12-08 四连败实锤）；
[2] 「限购：x/7」剩余数解析：新增 pattern 命中，且「不限购」不会误命中；
[3] 日历读取按 app_key 通用化：鸣潮传 WutheringWaves（在日历映射表里），
    崩铁旧入口 _fetch_hsr_update_info 仍走 HonkaiStarRail；
[4] runner 端到端（临时库）：版本变化→跑→写 version_cycle 标记；同版本→跳过；
[5] 接线：WutheringWaves → WUWA_VERSION_SHOP 注册表与 runner 映射，
    且 run_wuwa_version_shop_background 把 app_key 透传给版本周期门控。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_wuwa_version_shop_20261206.py -q
（经 tests/test_suites.py 子进程跑）
"""

import io
import json
import logging
import re
import sys
import tempfile
import unittest.mock as mock
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402

FAILURES = []
RUN_DAY = date(2026, 12, 22)          # 4.0「永明的烬焰」开服日（注入时钟，标记日期可断言）
OPEN_PAST = "2026-12-22T11:05:00+08:00"
OPEN_FUTURE = "2026-12-31T11:05:00+08:00"


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _flow_configs():
    """(path, flow|None)，只返回存在且有该 flow 的配置。"""
    out = []
    for name, required in (("flow_configs.example.json", True), ("flow_configs.json", False)):
        p = PROJECT_ROOT / name
        if not p.exists():
            if required:
                check(f"{name} 必须存在（入库模板）", False)
            continue
        cfg = json.loads(p.read_text(encoding="utf-8"))
        out.append((name, cfg.get("WUWA_VERSION_SHOP")))
    return out


def test_flow_configs():
    print("[1] flow_configs 双份配置静态断言")
    for name, flow in _flow_configs():
        check(f"{name}: flow key 存在", flow is not None)
        if flow is None:
            continue
        check(f"{name}: enabled=true", flow.get("enabled") is True)
        check(f"{name}: 进程名含游戏本体",
              "Wuthering Waves.exe" in (flow.get("window_process_names") or []))
        check(f"{name}: 进程名不含通用 launcher.exe（按名兜底会误杀别的启动器）",
              "launcher.exe" not in (flow.get("window_process_names") or []))
        check(f"{name}: 跑完关游戏", flow.get("close_process_on_finish") is True)
        exe = str(flow.get("exe_path") or "")
        if name == "flow_configs.example.json":
            check(f"{name}: exe_path 写占位（不入库真实路径）", exe.startswith("<"), exe)
        else:
            check(f"{name}: exe_path 是绝对路径", bool(re.match(r"^[A-Za-z]:[\\/]", exe)), exe)

        steps = flow.get("steps") or []
        actions = [s.get("action") for s in steps]
        check(f"{name}: 进入链 + 兑换（末步 monthly_exchange）",
              actions[:4] == ["click_template", "wait_template", "click_template", "wait_process"]
              and actions[-1] == "monthly_exchange", actions)
        check(f"{name}: 中间有 press_key 唤出终端（加载期不能只按一次 ESC）",
              "press_key" in actions, actions)
        press = next((s for s in steps if s.get("action") == "press_key"), {})
        check(f"{name}: press_key 用 verify_texts 等终端",
              {"商城", "终端"} <= set(press.get("verify_texts") or []) and
              int(press.get("max_attempts") or 0) >= 6, press.get("verify_texts"))

        # 2026-12-07 三连败 + 2026-12-08 四连败：启动器点完「进入游戏」把画面让给
        # 全屏客户端，锚却还停在启动器窗口 → 屏幕采样 100% 命中游戏窗口、窗口级
        # WGC 抓启动器只剩黑帧 → OCR 防护拒绝识别 → 登录页确认白等 60s 跳过、
        # ESC×12 全盲。12-07 曾把切锚目标写成 Wuthering Waves.exe，但那是 487KB
        # 启动壳、从不持有窗口；真正承载游戏窗口的是 Client-Win64-Shipping.exe。
        startup = next((s for s in steps if s.get("action") == "wait_process"), None)
        check(f"{name}: 游戏启动确认等真正持有窗口的 UE 客户端（不是 Wuthering Waves.exe 启动壳）",
              bool(startup) and startup.get("process_name") == "Client-Win64-Shipping.exe",
              startup.get("process_name") if startup else None)
        check(f"{name}: 游戏启动确认把窗口锚切到游戏本体（否则后续步骤对着启动器空转）",
              bool(startup) and startup.get("switch_window_to_process") is True,
              startup.get("switch_window_to_process") if startup else None)
        check(f"{name}: 切锚窗口等待放宽到 ≥120s（客户端首次启动窗口出现慢，旧硬上限 45s 不够）",
              bool(startup) and int(startup.get("switch_window_timeout_sec") or 0) >= 120,
              startup.get("switch_window_timeout_sec") if startup else None)
        for follow_name in ("登录页确认（点击连接）", "主世界就绪（ESC 唤出终端）"):
            follow = next((s for s in steps if s.get("name") == follow_name), {})
            check(f"{name}: {follow_name} 补 Client-Win64-Shipping.exe 出现即切锚（第 4 步超时兜底）",
                  follow.get("switch_window_to_process_on_appear") == "Client-Win64-Shipping.exe",
                  follow.get("switch_window_to_process_on_appear"))

        # ── #685 登录页确认：点完「进入游戏」客户端可能停在登录页「点击连接」，
        # 旧流程第 5 步 12 轮 ESC 全空判失败。该步必须 optional（登录态留存时按钮
        # 不存在，等 60s 就跳过）且 disappear 确认（点空重试，不假装进了游戏）。
        login = next((s for s in steps if s.get("name") == "登录页确认（点击连接）"), None)
        check(f"{name}: 登录页确认步骤存在（#685）", login is not None,
              [s.get("name") for s in steps])
        if login is not None:
            li = steps.index(login)
            check(f"{name}: 登录页确认位于 游戏启动确认 之后、主世界就绪 之前（顺序即语义）",
                  actions[li - 1] == "wait_process" and actions[li + 1] == "press_key",
                  actions[max(0, li - 1):li + 2])
            check(f"{name}: 登录页确认 OCR 词=点击连接 + exact（启动器也含类似文案，不能模糊）",
                  login.get("target_text") == "点击连接" and
                  login.get("ocr_match_mode") == "exact",
                  (login.get("target_text"), login.get("ocr_match_mode")))
            check(f"{name}: 登录页确认 optional（登录态留存时按钮不存在必须跳过）",
                  login.get("optional_if_missing") is True)
            check(f"{name}: 登录页确认 disappear 确认（点空会重试而不是假装进游戏）",
                  login.get("confirm_type") == "disappear" and
                  int(login.get("confirm_timeout_sec") or 0) >= 8,
                  (login.get("confirm_type"), login.get("confirm_timeout_sec")))
            check(f"{name}: 登录页确认 失败走 retry_step 且有重试上限（耗尽后诚实失败落取证）",
                  login.get("on_fail") == "retry_step" and
                  int(login.get("max_attempts") or 0) >= 2,
                  (login.get("on_fail"), login.get("max_attempts")))
            check(f"{name}: 登录页确认不给过短等待（点完进世界加载要 >5s）",
                  float(login.get("post_delay_sec") or 0) >= 5.0, login.get("post_delay_sec"))

        step = next((s for s in steps if s.get("action") == "monthly_exchange"), {})
        if not step:
            check(f"{name}: 找到 monthly_exchange 步骤", False)
            continue
        check(f"{name}: 入口文字 商城", step.get("shop_entry_text") == "商城")
        check(f"{name}: 导航 海市兑换", step.get("nav_text") == "海市兑换")
        nav_region = step.get("nav_region_frac") or []
        check(f"{name}: 导航区排除左上角同名标题（y 下限≥0.3）",
              len(nav_region) == 4 and float(nav_region[1]) >= 0.3, nav_region)
        check(f"{name}: 页签 残振珊瑚", step.get("tab_text") == "残振珊瑚")
        check(f"{name}: 相邻页签名（OCR 认错时中点兜底）",
              set(step.get("tab_between_texts") or []) == {"余波珊瑚", "聆听星声"})
        check(f"{name}: 不配 tab_template（截图只有选中态，违反引擎协议）",
              not step.get("tab_template"), step.get("tab_template"))
        tp = step.get("tab_point_frac") or []
        check(f"{name}: 页签比例坐标在窗口内",
              len(tp) == 2 and 0 < float(tp[0]) < 1 and 0 < float(tp[1]) < 1, tp)
        markers = set(step.get("tab_content_markers") or [])
        check(f"{name}: 内容标记非空且不含两页都有的商品名",
              bool(markers) and not ({"浮金波纹", "铸潮波纹", "唤声涡纹"} & markers), markers)
        check(f"{name}: forbidden 拦错页签（回音频段）",
              "回音频段" in (step.get("forbidden_texts") or []))
        check(f"{name}: 买满模式", step.get("buy_mode") == "max")
        mx = step.get("quantity_max_point_frac") or []
        check(f"{name}: MAX 比例坐标", len(mx) == 2 and 0 < float(mx[0]) < 1 and 0 < float(mx[1]) < 1, mx)
        check(f"{name}: 确认词表只认「确认」", step.get("confirm_texts") == ["确认"])
        check(f"{name}: 确认按钮 y 闸 ≥0.6（挡标题）",
              float(step.get("confirm_min_y_ratio") or 0) >= 0.6)
        check(f"{name}: 购买证据标签 限购",
              (step.get("purchase_verify") or {}).get("labels") == ["限购"])
        check(f"{name}: 确认模板文件存在",
              (PROJECT_ROOT / str(step.get("confirm_template") or "x")).is_file(),
              step.get("confirm_template"))
        items = {str(i.get("name")): i for i in (step.get("items") or [])}
        check(f"{name}: 清单只有两件金色限定",
              sorted(items) == ["浮金波纹", "铸潮波纹"], sorted(items))
        check(f"{name}: 两件各 count=7（限购 7）",
              all(int(i.get("count") or 0) == 7 for i in items.values()),
              {k: v.get("count") for k, v in items.items()})
        for nm, item in items.items():
            tpl = PROJECT_ROOT / str(item.get("template") or "x")
            check(f"{name}: {nm} 模板文件存在", tpl.is_file(), tpl)
            check(f"{name}: {nm} 配彩色模板 + OCR 双路", bool(item.get("color_match")) and
                  bool(item.get("ocr_text")), item)
        for step_item in steps:
            tpl = str(step_item.get("template") or "")
            if tpl:
                check(f"{name}: {step_item.get('name')} 模板存在",
                      (PROJECT_ROOT / tpl).is_file(), tpl)


def _remain(text):
    from game_auto.runtime.zzz_monthly_shop import _REMAIN_PATTERNS

    for pat in _REMAIN_PATTERNS:
        m = pat.search(text)
        if m:
            return int(m.group(1))
    return None


def test_limit_pattern():
    print("[2] 「限购：x/7」剩余数解析（新增 pattern）")
    check("限购：7/7 → 7", _remain("限购：7/7") == 7, _remain("限购：7/7"))
    check("限购: 0/7 → 0", _remain("限购: 0/7") == 0, _remain("限购: 0/7"))
    check("限购 3/7（OCR 掉冒号）→ 3", _remain("限购 3/7") == 3, _remain("限购 3/7"))
    check("本月限购：5/5 仍走旧口径 → 5", _remain("本月限购：5/5") == 5, _remain("本月限购：5/5"))
    check("「不限购」不误命中", _remain("不限购") is None)
    check("「限购次数随新版本更新重置」不误命中", _remain("部分商品限购次数将随新版本更新重置") is None)


def test_calendar_key_generic():
    print("[3] 日历读取按 app_key 通用化")
    seen = []

    def fake_get_update_info(app_key, **kwargs):
        seen.append(app_key)
        return {"version": "4.0", "open_at": OPEN_PAST}

    with mock.patch("game_auto.services.game_update_calendar.get_update_info",
                    side_effect=fake_get_update_info):
        info = btr._fetch_update_info("WutheringWaves")
        hsr = btr._fetch_hsr_update_info()
    check("鸣潮返回透传", info == {"version": "4.0", "open_at": OPEN_PAST}, info)
    check("鸣潮传 app_key=WutheringWaves", seen[:1] == ["WutheringWaves"], seen)
    check("崩铁旧入口仍传 HonkaiStarRail", seen[1:] == ["HonkaiStarRail"], seen)
    check("崩铁返回值透传", hsr == {"version": "4.0", "open_at": OPEN_PAST})
    from game_auto.services.game_update_calendar import APP_KEY_TO_GAME

    check("WutheringWaves 在日历映射表里（传解析 key 'wuwa' 会恒 None）",
          "WutheringWaves" in APP_KEY_TO_GAME and APP_KEY_TO_GAME["WutheringWaves"] == "wuwa",
          APP_KEY_TO_GAME.get("WutheringWaves"))


def _run_flow_env(tmp: Path, run_flow_result, update_info):
    import game_auto.settings.paths as paths_mod

    calls = {"run_flow": 0}

    def fake_run_flow(*a, **k):
        calls["run_flow"] += 1
        return tuple(run_flow_result)

    with mock.patch.object(btr, "run_flow", side_effect=fake_run_flow), \
         mock.patch.object(paths_mod, "WORKFLOW_DB_PATH", tmp / "workflow.sqlite3"):
        ok, msg = btr._run_version_cycle_flow(
            logging.getLogger("suite"), "WUWA_VERSION_SHOP", "鸣潮海市兑换",
            update_info=update_info, now=datetime(2026, 12, 22, 12, 0, 0),
            app_key="WutheringWaves",
        )
    import game_auto.storage.workflow_db as wdb

    db = wdb.WorkflowDB(str(tmp / "workflow.sqlite3"))
    stored = db.get_task_meta("version_cycle:WUWA_VERSION_SHOP")
    return ok, msg, stored, calls["run_flow"]


def test_runner_end_to_end():
    print("[4] runner 端到端（临时库）：版本变化跑/同版本跳过/失败不写标记")
    info = {"version": "4.0", "open_at": OPEN_PAST}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        ok, msg, stored, n = _run_flow_env(tmp, (True, "残振珊瑚 浮金波纹: 买满（1 轮），铸潮波纹: 买满（1 轮）"), info)
        check("首跑到期执行", ok and n == 1, (ok, n))
        check("成功写标记 版本|日期", stored == f"4.0|{RUN_DAY.isoformat()}", stored)
        ok2, msg2, stored2, n2 = _run_flow_env(tmp, (True, "再次购买"), info)
        check("同版本二次 → 跳过且不启动客户端", ok2 and n2 == 0 and "已购" in msg2, (ok2, n2, msg2))
        ok3, msg3, stored3, n3 = _run_flow_env(tmp, (True, "买满"), {"version": "4.1", "open_at": OPEN_PAST})
        check("下个版本 → 再次到期执行", ok3 and n3 == 1 and stored3 == f"4.1|{RUN_DAY.isoformat()}", (ok3, n3, stored3))
        ok4, msg4, stored4, n4 = _run_flow_env(
            tmp, (True, "x"), {"version": "4.1", "open_at": OPEN_FUTURE})
        check("同版本再次跳过（未开服分支不参与）", ok4 and n4 == 0, (ok4, n4, msg4))


def test_delegation():
    print("[5] run_wuwa_version_shop_background 门控参数透传")
    captured = {}

    def fake_cycle(logger, flow_key, label, **kwargs):
        captured.update({"flow_key": flow_key, "label": label, **kwargs})
        return True, "ok"

    with mock.patch.object(btr, "_run_version_cycle_flow", side_effect=fake_cycle):
        ok, msg = btr.run_wuwa_version_shop_background(logging.getLogger("suite"))
    check("返回透传", ok is True and msg == "ok")
    check("flow_key=WUWA_VERSION_SHOP", captured.get("flow_key") == "WUWA_VERSION_SHOP", captured)
    check("label=鸣潮海市兑换", captured.get("label") == "鸣潮海市兑换", captured)
    check("app_key=WutheringWaves（日历按注册表 app_key 取）",
          captured.get("app_key") == "WutheringWaves", captured)


def test_switch_window_wait():
    print("[6] 切锚窗口等待：默认 45s / 可放宽 / 不超步骤超时")
    from game_auto.runtime.foreground_flow_runner import _switch_window_wait_sec

    check("未配 switch_window_timeout_sec → 45s（旧行为不变）",
          _switch_window_wait_sec({}, 600) == 45, _switch_window_wait_sec({}, 600))
    check("配 180s → 180s（客户端窗口晚出现）",
          _switch_window_wait_sec({"switch_window_timeout_sec": 180}, 600) == 180,
          _switch_window_wait_sec({"switch_window_timeout_sec": 180}, 600))
    check("步骤 timeout 更短时以步骤为准 → 120s",
          _switch_window_wait_sec({"switch_window_timeout_sec": 180}, 120) == 120,
          _switch_window_wait_sec({"switch_window_timeout_sec": 180}, 120))
    check("配置过小也至少等 5s",
          _switch_window_wait_sec({"switch_window_timeout_sec": 1}, 600) == 5,
          _switch_window_wait_sec({"switch_window_timeout_sec": 1}, 600))
    check("步骤 timeout 过小也至少 5s",
          _switch_window_wait_sec({}, 1) == 5, _switch_window_wait_sec({}, 1))


def test_wiring():
    print("[7] 调度接线静态锁")
    check("注册表：WutheringWaves → WUWA_VERSION_SHOP",
          tbr._EXTRA_VERSION_CYCLE_FLOWS.get("WutheringWaves")
          == (("WUWA_VERSION_SHOP", "鸣潮海市兑换"),),
          tbr._EXTRA_VERSION_CYCLE_FLOWS.get("WutheringWaves"))
    check("runner 映射指向新入口",
          tbr._EXTRA_VERSION_CYCLE_RUNNERS.get("WUWA_VERSION_SHOP")
          is btr.run_wuwa_version_shop_background)
    check("崩铁版本商店未被挤掉",
          tbr._EXTRA_VERSION_CYCLE_FLOWS.get("HonkaiStarRail")
          == (("HSR_VERSION_SHOP", "崩铁戏言成真商店"),))
    check("meta 键格式",
          btr.version_cycle_meta_key("WUWA_VERSION_SHOP") == "version_cycle:WUWA_VERSION_SHOP")
    src = (PROJECT_ROOT / "src/game_auto/runtime/task_batch_runner.py").read_text(encoding="utf-8")
    check("日常跑完出口已接（两处出口共用同一函数）",
          src.count("_run_extra_version_cycle_flows(controller, app_key, report, warnings)") >= 2)
    check("收尾补漏已接", "_sweep_pending_version_cycle_flows(controller, report, warnings)" in src)
    check("批次清场已接", "_VERSION_CYCLE_CHECKED.clear()" in src)


def main():
    test_flow_configs()
    test_limit_pattern()
    test_calendar_key_generic()
    test_runner_end_to_end()
    test_delegation()
    test_switch_window_wait()
    test_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
