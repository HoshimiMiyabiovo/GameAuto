# -*- coding: utf-8 -*-
"""异环（NTE）每月迷迭兑换回归（2026-11-01）。

用户给的链路：主界面 ESC → 二级菜单「商城」→ 左侧「集市兑换」→ 顶部「迷迭兑换」→
买 质感骰子×5 / 捏造骰子×5 / 三重钥匙×20（50%off，本月库存买满）。

为什么这套配置特殊（别照抄到别的游戏）：
- **页签必须按坐标点**：RapidOCR 把「迷迭兑换」认成「迷送兑换」（conf 0.69），
  按文字定位会失败；点完仍用「资深猎人攻略/无彩染剂/并肩达人/茫昧絮语」四种养成材料
  做内容校验，确认真的在迷迭页。
- **商品必须按坐标点**：质感骰子（红）和捏造骰子（蓝）转灰度后互相匹配 0.976，
  模板和 OCR 都分不开；商品名 OCR 直接糊成「质实服子捏造服三重钥影」。
  坐标点完照样要等「购买」弹窗，点空会暴露成 NO_POPUP。

本套件锁定：流程结构、模板存在、清单数量、坐标合法性、`_frac_point` 换算、
内容标记、月度调度接线、登录浮层清理与最后一轮补搜（2026-12-04）。真实点击要
游戏窗口，不在这里做。
"""

import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.monthly_exchange as mex  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402
import game_auto.runtime.zzz_monthly_shop as shop  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def main():
    print("[1] NTE_MONTHLY 流程可加载")
    cfg = ffr._load_flow_config("NTE_MONTHLY")
    check("流程存在", bool(cfg), cfg)
    if not cfg:
        print("FAILED: 配置没加载出来")
        return 1
    steps = cfg.get("steps") or []
    check("7 步（6 步进游戏 + 1 步兑换）", len(steps) == 7, len(steps))
    check("最后一步是 monthly_exchange", steps[-1].get("action") == "monthly_exchange", steps[-1].get("name"))
    check("前六步复用了 NTE 进游戏链路",
          [s.get("action") for s in steps[:6]] ==
          ["click_template", "wait_template", "click_template", "click_template", "wait_process", "click_template"],
          [s.get("action") for s in steps[:6]])

    print("[2] 模板就位")
    for rel in ("assets/templates/异环-商城入口.png", "assets/templates/异环-购买确认.png"):
        check(f"{rel} 存在", (PROJECT_ROOT / rel).is_file(), rel)

    print("[3] 兑换清单与坐标")
    step = steps[-1]
    items = step.get("items") or []
    names = [it.get("name") for it in items]
    counts = {it.get("name"): it.get("count") for it in items}
    # 2026-11-01 16:06 用户确认：捏造骰子不换，只买质感骰子 + 三重钥匙
    check("两件商品（捏造骰子不换）", names == ["质感骰子", "三重钥匙"], names)
    check("数量 5/20", counts == {"质感骰子": 5, "三重钥匙": 20}, counts)
    check("两件都开彩色匹配（红/蓝骰子灰度分不开）",
          all(it.get("color_match") is True for it in items), [it.get("color_match") for it in items])
    check("两件都有彩色模板",
          all((PROJECT_ROOT / str(it.get("template", "")).replace("\\", "/")).is_file() for it in items),
          [it.get("template") for it in items])
    # 2026-11-08 反转：item point_frac 盲点购买废除（11-07 事故——月初布局变化后
    # 旧坐标落到第一格捏造骰子上，5 连击买光、报告假成功「质感骰子 5/5」）。
    # 商品必须带 OCR 商品名做第二道定位，且不允许再配置 point_frac。
    check("商品禁止盲点坐标（point_frac 已废除）",
          all("point_frac" not in it for it in items),
          [it.get("point_frac") for it in items])
    check("两件都有 OCR 商品名兜底",
          all(str(it.get("ocr_text") or "").strip() for it in items),
          [it.get("ocr_text") for it in items])
    check("翻页找商品开启（11-07 起商品不在首屏）",
          step.get("item_scroll_search") is True, step.get("item_scroll_search"))
    check("购买证据签名接「本月库存」",
          (step.get("purchase_verify") or {}).get("labels") == ["本月库存"],
          step.get("purchase_verify"))
    check("不再包含捏造骰子", "捏造骰子" not in names, names)

    print("[4] 页签与内容校验")
    check("页签按坐标点", isinstance(step.get("tab_point_frac"), list) and len(step["tab_point_frac"]) == 2,
          step.get("tab_point_frac"))
    check("不依赖页签模板（OCR 会认错）", not (step.get("tab_template") or "").strip(), step.get("tab_template"))
    markers = step.get("tab_content_markers") or []
    check("含四种养成材料做页面特征",
          set(markers) >= {"资深猎人攻略", "无彩染剂", "并肩达人", "茫昧絮语"}, markers)
    check("左侧导航限制在左 18%", step.get("nav_region_frac") == [0.0, 0.15, 0.18, 0.95], step.get("nav_region_frac"))

    print("[5] 比例坐标换算")
    with patch.object(ffr, "_window_rect", return_value=(100, 50, 1920, 1080)):
        pt = shop._frac_point(1, [0.5, 0.5])
        check("窗口中心", pt == (960, 540), pt)
        pt2 = shop._frac_point(1, [0.441, 0.16])
        check("页签坐标换算（_frac_point 仍服务页签/入口，商品已禁盲点）",
              pt2 == (int(0.441 * 1920), int(0.16 * 1080)), pt2)
    with patch.object(ffr, "_window_rect", return_value=None):
        check("取不到窗口返回 None", shop._frac_point(1, [0.5, 0.5]) is None)
    with patch.object(ffr, "_window_rect", return_value=(0, 0, 1920, 1080)):
        check("非法比例返回 None", shop._frac_point(1, [1.2, 0.5]) is None)

    print("[6] 月度调度接线")
    entry = tbr._MONTHLY_FLOW_BY_APP.get("NevernessToEverness")
    check("异环映射到 NTE_MONTHLY", entry is not None and entry[0] == "NTE_MONTHLY", entry)
    check("执行入口存在", "NTE_MONTHLY" in tbr._MONTHLY_RUNNERS, sorted(tbr._MONTHLY_RUNNERS))

    print("[7] confirm 模板分离度（弹窗 vs 商品页）")
    ref_dialog = Path(r"C:\Users\admin\.workbuddy\clipboard-images\clipboard-2026-11-01T07-38-05-578Z-8ca4364f.jpg")
    try:
        import cv2
        import numpy as np
        from PIL import Image

        def _gray(path):
            with Image.open(path) as im:
                return cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2GRAY)

        tpl = _gray(PROJECT_ROOT / "assets/templates/异环-购买确认.png")   # PIL 读中文路径，别用 cv2.imread
        if ref_dialog.is_file():
            dialog = _gray(ref_dialog)
            r = cv2.matchTemplate(dialog, tpl, cv2.TM_CCOEFF_NORMED)
            _, mx, _, _ = cv2.minMaxLoc(r)
            check("弹窗上 ≥0.99", mx >= 0.99, round(float(mx), 3))
        else:
            print("  SKIP 缺少参考截图")
    except ImportError:
        print("  SKIP 无 cv2")

    print("[8] 彩色匹配：商品撤架后不会误命中")
    ref_list = Path(r"C:\Users\admin\.workbuddy\clipboard-images\clipboard-2026-11-01T07-38-05-576Z-089c1775.jpg")
    if ref_list.is_file():
        from PIL import Image as _Image

        from game_auto.runtime.foreground_flow_runner import _match_template_cv2_once

        confs = (0.9, 0.85, 0.8)
        shot = _Image.open(ref_list)
        red_tpl = _Image.open(PROJECT_ROOT / "assets/templates/异环-质感骰子.png")
        blue_tpl = _Image.open(PROJECT_ROOT / "assets/templates/异环-捏造骰子.png")
        hit = _match_template_cv2_once(shot, red_tpl, confs, use_color=True)
        check("红骰子彩色定位命中", hit is not None, hit)

        # 模拟"质感骰子买满撤架、该位置换成蓝骰子"：灰度会认成还在，彩色不会
        gone = shot.copy()
        gone.paste(blue_tpl, (420, 280))
        gray_hit = _match_template_cv2_once(gone, red_tpl, confs, use_color=False)
        color_hit = _match_template_cv2_once(gone, red_tpl, confs, use_color=True)
        check("灰度对照：会误命中", gray_hit is not None, gray_hit)
        check("彩色正确判定已消失", color_hit is None, color_hit)
    else:
        print("  SKIP 缺少商品列表截图")

    print("[9] 游戏自启切锚（2026-12-03）：点「开始更新」后游戏本体自启全屏盖住启动器，")
    print("    步骤2 等待期间探测到 HTGame.exe 即把窗口锚切到游戏窗口，不再 20min×3 盲等")
    wait_step = next((s for s in steps if s.get("name") == "等待开始游戏"), {})
    follow = wait_step.get("switch_window_to_process_on_appear")
    check("步骤2 配置 switch_window_to_process_on_appear=HTGame.exe", follow == "HTGame.exe", follow)
    check("双份配置同步（flow_configs.json 与 example 一致）", _both_configs_have_follow_key(), None)

    class _FakeProc:
        pid = 4321

    with patch.object(ffr, "_find_process_by_exact_name", return_value=_FakeProc()), \
            patch.object(ffr, "_find_window_by_pid", return_value=987654):
        got = ffr._follow_process_window(ffr._LOGGER, "NTE_MONTHLY", "HTGame.exe", 111222)
    check("进程在且有新窗口 → 返回 (hwnd, pid)", got == (987654, 4321), got)

    with patch.object(ffr, "_find_process_by_exact_name", return_value=None), \
            patch.object(ffr, "_find_window_by_pid", return_value=987654):
        got = ffr._follow_process_window(ffr._LOGGER, "NTE_MONTHLY", "HTGame.exe", 111222)
    check("进程不在 → 返回 None", got is None, got)

    with patch.object(ffr, "_find_process_by_exact_name", return_value=_FakeProc()), \
            patch.object(ffr, "_find_window_by_pid", return_value=111222):
        got = ffr._follow_process_window(ffr._LOGGER, "NTE_MONTHLY", "HTGame.exe", 111222)
    check("窗口就是当前锚 → 返回 None（不重复切）", got is None, got)

    with patch.object(ffr, "_find_process_by_exact_name", return_value=_FakeProc()), \
            patch.object(ffr, "_find_window_by_pid", return_value=None):
        got = ffr._follow_process_window(ffr._LOGGER, "NTE_MONTHLY", "HTGame.exe", 111222)
    check("进程在但窗口未就绪 → 返回 None（下轮再探）", got is None, got)

    print("[10] 登录奖励浮层清理 + 最后一轮补搜（2026-12-04 实锤）")
    print("    进城时「获得物品（点击空白区域关闭）」浮层挡住入口搜索；循环最后一次")
    print("    ESC 可能刚把主菜单打开，旧代码 ESC 后不再搜索就判失败（取证图里商城清晰可见）")

    # 10a 窄口径门控：命中才点空白，裸「获得」/OCR 异常都不触发
    dismiss_calls = []
    with patch.object(mex, "_dismiss_reward_popup",
                      side_effect=lambda *a, **k: dismiss_calls.append(1) or True), \
            patch.object(mex, "_sleep", return_value=None), \
            patch.object(mex, "_visible_texts",
                         return_value=[{"text": "获得物品", "confidence": 1.0},
                                       {"text": "点击空白区域关闭", "confidence": 1.0},
                                       {"text": "UID:250000000001", "confidence": 1.0}]):
        mex._dismiss_login_popup_if_present(ffr._LOGGER, 1, "迷迭兑换", None)
        check("命中「获得物品」→ 调实机验证过的浮层关闭器", len(dismiss_calls) == 1, len(dismiss_calls))

    dismiss_calls.clear()
    with patch.object(mex, "_dismiss_reward_popup",
                      side_effect=lambda *a, **k: dismiss_calls.append(1) or True), \
            patch.object(mex, "_sleep", return_value=None), \
            patch.object(mex, "_visible_texts",
                         return_value=[{"text": "商城", "confidence": 1.0},
                                       {"text": "任务获得声望", "confidence": 0.9}]):
        mex._dismiss_login_popup_if_present(ffr._LOGGER, 1, "迷迭兑换", None)
        check("裸「获得」不触发（主世界任务文案不误点）", dismiss_calls == [], dismiss_calls)

    dismiss_calls.clear()
    with patch.object(mex, "_dismiss_reward_popup",
                      side_effect=lambda *a, **k: dismiss_calls.append(1) or True), \
            patch.object(mex, "_sleep", return_value=None), \
            patch.object(mex, "_visible_texts", side_effect=RuntimeError("ocr down")):
        mex._dismiss_login_popup_if_present(ffr._LOGGER, 1, "迷迭兑换", None)
        check("OCR 异常不崩溃、不误点", dismiss_calls == [], dismiss_calls)

    # 10b 最后一轮补搜：3 轮循环全空后，第 4 次搜索命中刚被 ESC 打开的主菜单
    step10 = {
        "shop_entry_template": "assets/templates\\异环-商城入口.png",
        "shop_entry_text": "商城",
        "shop_entry_point_frac": [0.75, 0.49],
        "nav_text": "集市兑换",
        "nav_region_frac": [0.0, 0.15, 0.18, 0.95],
        "tab_text": "迷迭兑换",
        "tab_template": "",
        "tab_point_frac": [0.441, 0.16],
    }
    search_point_fracs = []

    def _fake_find(logger, hwnd, template, text, scales, confidences, timeout_sec, stop_check, point_frac=None):
        search_point_fracs.append(point_frac)
        return search_hits.pop(0)

    search_hits = [None, None, None, (1436, 531)]
    with patch.object(mex, "_find_shop_entry", side_effect=_fake_find), \
            patch.object(mex, "_dismiss_login_popup_if_present", return_value=None), \
            patch.object(mex, "_press_escape", return_value=None), \
            patch.object(mex, "_sleep", return_value=None), \
            patch.object(ffr, "_click_window_local", return_value=None) as click_mock, \
            patch.object(mex, "_locate_ocr_region", return_value=(300, 400)), \
            patch.object(mex, "_select_tab", return_value=(True, "已切换到「迷迭兑换」")):
        ok, msg = mex._open_exchange_page(ffr._LOGGER, 1, step10, "迷迭兑换", (), (), None)
    check("3 轮全空 + 补搜命中 → 进入成功", ok is True, msg)
    check("入口搜索共 4 次（3 轮循环 + 1 次补搜）", len(search_point_fracs) == 4, len(search_point_fracs))
    check("第 1 轮不用固定坐标（还在主世界）", search_point_fracs[0] is None, search_point_fracs[0])
    check("第 2 轮起启用固定坐标", search_point_fracs[1] == [0.75, 0.49], search_point_fracs[1])
    check("补搜也启用固定坐标", search_point_fracs[3] == [0.75, 0.49], search_point_fracs[3])
    check("命中后点了商城入口", click_mock.call_count >= 1, click_mock.call_count)

    # 10c 全空仍按原口径判失败，且失败前不点任何入口
    search_point_fracs.clear()

    def _fake_find_none(logger, hwnd, template, text, scales, confidences, timeout_sec, stop_check, point_frac=None):
        search_point_fracs.append(point_frac)
        return None

    with patch.object(mex, "_find_shop_entry", side_effect=_fake_find_none), \
            patch.object(mex, "_dismiss_login_popup_if_present", return_value=None), \
            patch.object(mex, "_press_escape", return_value=None), \
            patch.object(mex, "_sleep", return_value=None), \
            patch.object(ffr, "_click_window_local", return_value=None) as click_mock2:
        ok2, msg2 = mex._open_exchange_page(ffr._LOGGER, 1, step10, "迷迭兑换", (), (), None)
    check("4 次搜索全空 → 仍判「未找到入口」",
          ok2 is False and msg2 == "未找到主菜单「商城」入口", msg2)
    check("失败前不点任何入口", click_mock2.call_count == 0, click_mock2.call_count)

    # 10d NTE 实配没有 shop_entry_point_frac：补搜纯靠模板/OCR（宁缺毋滥不配盲点）
    real_step = next((s for s in steps if s.get("action") == "monthly_exchange"), {})
    check("NTE 步骤7 未配置 shop_entry_point_frac（不盲点）",
          "shop_entry_point_frac" not in real_step, real_step.get("shop_entry_point_frac"))

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项 → {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


def _both_configs_have_follow_key():
    """双份配置的 NTE_MONTHLY 步骤2 都要带 switch_window_to_process_on_appear。"""
    import json

    ok = True
    for rel in ("flow_configs.json", "flow_configs.example.json"):
        path = PROJECT_ROOT / rel
        if not path.is_file():
            ok = False
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            steps = (data.get("NTE_MONTHLY") or {}).get("steps") or []
            ws = next((s for s in steps if s.get("name") == "等待开始游戏"), {})
            if ws.get("switch_window_to_process_on_appear") != "HTGame.exe":
                ok = False
        except Exception:
            ok = False
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
