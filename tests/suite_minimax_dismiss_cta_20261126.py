"""2026-11-26 MiniMax 公告弹窗（失败 #513）回归 —— 2026-12-04 起改由通用 overlay_guard 驱动。

背景（保留历史口径）：
  1. 新版「MiniMax Code 更新已来」公告弹窗在场时，旧 dismiss 按**窗宽比例**外推 X
     （算出 (1234,341)，OCR 的 × 在 ≈(1325,343)），窗口非最大化时差 ~90px 点到空白；
  2. 模态遮罩吞掉「签到得400」点击 → api 日志只有 signin/status、零 signin/claim；
  3. 自愈重试时 qoder 窗口压住签到按钮区域，两次点击都被前台防护拒绝。

2026-12-04 #652 复盘：私有实现只认标题「更新已来」，公告换成「M4 首发上线」后整段
跳过，遮罩一直在场。现在 dismiss_minimax_update_popup 是**薄封装**：
  wait_sec 等卡片渲染 → 聚焦 → ffr._dismiss_flow_overlay（特征命中 → 动作序列 →
  每次动作后重扫复核），检测词/区域/偏移全在 overlay_guard 配置里。

跑法：.venv\\Scripts\\python.exe tests\\suite_minimax_dismiss_cta_20261126.py
"""

import io
import logging
import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _logger():
    lg = logging.getLogger("test_minimax_dismiss")
    lg.setLevel(logging.DEBUG)
    if not lg.handlers:
        lg.addHandler(logging.NullHandler())
    return lg


def main():
    from game_auto.runtime import foreground_flow_runner as ffr
    from game_auto.runtime import wool_claim_logs as wl

    print("[1] 历史常量仍在（口径可追溯）")
    check("标题主常量 = 更新已来", wl._UPDATE_POPUP_TITLE == "更新已来", wl._UPDATE_POPUP_TITLE)
    check("标题候选含 #652 的「首发上线」", "首发上线" in wl._UPDATE_POPUP_TITLES, wl._UPDATE_POPUP_TITLES)
    check("标题→X 固定像素偏移 = (634,-62)", wl._UPDATE_POPUP_CLOSE_PX == (634, -62), wl._UPDATE_POPUP_CLOSE_PX)
    check("CTA 文案 = 立即体验", wl._UPDATE_POPUP_CTA_TEXT == "立即体验")
    check("CTA→X 偏移 = (517,-388)", wl._UPDATE_POPUP_CTA_CLOSE_PX == (517, -388))
    check("竖版 CTA→X 偏移 = (241,-606)", wl._UPDATE_POPUP_TALL_CTA_CLOSE_PX == (241, -606))
    check("竖版标题→X 偏移 = (396,-349)", wl._UPDATE_POPUP_TALL_TITLE_CLOSE_PX == (396, -349))

    print("[2] 内置 overlay_guard 与 flow_configs 同构（含竖版 × 模板/UIA/双版偏移兜底）")
    guard = wl.minimax_overlay_guard()
    check("特征词含「立即体验」+ 三个标题",
          guard["texts"][0] == "立即体验" and set(wl._UPDATE_POPUP_TITLES).issubset(set(guard["texts"])),
          guard["texts"])
    check("require = 1", guard.get("require") == 1, guard.get("require"))
    check("max_dismiss = 2", guard.get("max_dismiss") == 2, guard.get("max_dismiss"))
    check("带 band 区域闸", isinstance(guard.get("band"), (list, tuple)), guard.get("band"))
    kinds = [a.get("type") for a in guard.get("actions") or []]
    check("动作序列 = key/template/uia_close/4×anchor_click/2×click_frac",
          kinds == [
              "key", "template", "uia_close",
              "anchor_click", "anchor_click", "anchor_click", "anchor_click",
              "click_frac", "click_frac",
          ], kinds)
    check("template 用关闭 × 模板且带 region 限制",
          guard["actions"][1].get("template") == "assets/templates/minimax-更新弹窗关闭x.png"
          and guard["actions"][1].get("region") == [0.45, 0.12, 0.8, 0.42],
          guard["actions"][1])
    check("竖版 CTA anchor_click 偏移 = (241,-606)",
          guard["actions"][3]["offset"] == [241, -606], guard["actions"][3]["offset"])
    check("竖版标题 anchor_click 偏移 = (396,-349)",
          guard["actions"][4]["offset"] == [396, -349], guard["actions"][4]["offset"])
    check("旧横版 CTA anchor_click 偏移 = (517,-388)",
          guard["actions"][5]["offset"] == [517, -388], guard["actions"][5]["offset"])
    check("旧横版标题 anchor_click 偏移 = (634,-62)",
          guard["actions"][6]["offset"] == [634, -62], guard["actions"][6]["offset"])

    print("[2b] 竖版 × 模板对 2027-01-01 弹窗角命中、对标题栏 × 负样本不误报")
    import cv2
    import numpy as np
    from PIL import Image

    tpl_path = PROJECT_ROOT / "assets" / "templates" / "minimax-更新弹窗关闭x.png"
    fix_pos = Path(__file__).parent / "fixtures" / "minimax_tall_popup_corner_20270101.png"
    fix_neg = Path(__file__).parent / "fixtures" / "minimax_titlebar_x_20270101.png"
    check("× 模板存在", tpl_path.is_file(), tpl_path)
    tpl_g = cv2.cvtColor(np.asarray(Image.open(tpl_path)), cv2.COLOR_RGB2GRAY)
    pos_g = cv2.cvtColor(np.asarray(Image.open(fix_pos)), cv2.COLOR_RGB2GRAY)
    neg_g = cv2.cvtColor(np.asarray(Image.open(fix_neg)), cv2.COLOR_RGB2GRAY)
    _, mx_pos, _, loc_pos = cv2.minMaxLoc(cv2.matchTemplate(pos_g, tpl_g, cv2.TM_CCOEFF_NORMED))
    cx_pos = 1140 + loc_pos[0] + tpl_g.shape[1] // 2
    cy_pos = 170 + loc_pos[1] + tpl_g.shape[0] // 2
    check(f"弹窗角命中 × 中心 (1201,212)±3px (conf={mx_pos:.3f})",
          mx_pos >= 0.9 and abs(cx_pos - 1201) <= 3 and abs(cy_pos - 212) <= 3,
          (cx_pos, cy_pos, mx_pos))
    _, mx_neg, _, _ = cv2.minMaxLoc(cv2.matchTemplate(neg_g, tpl_g, cv2.TM_CCOEFF_NORMED))
    check(f"窗口顶栏 × 负样本不误报 (max={mx_neg:.3f})", mx_neg < 0.5, mx_neg)

    print("[3] 配置优先：流程里配了 overlay_guard 就用配置那份")
    custom = {"texts": ["自定义"], "actions": [{"type": "key", "key": "escape"}], "require": 1, "max_dismiss": 1}
    check("flow_cfg 覆盖内置副本", wl.minimax_overlay_guard({"overlay_guard": custom}) is custom)
    check("flow_cfg 没配时回落内置", wl.minimax_overlay_guard({"steps": []}) is wl._MINIMAX_OVERLAY_GUARD)

    print("[4] 薄封装：无 hwnd → False")
    check("无 hwnd → False", wl.dismiss_minimax_update_popup(_logger(), None) is False)

    print("[5] 薄封装：没有弹窗 → False 且完全不进关闭流程")
    with mock.patch.object(ffr, "_overlay_signature_hits", return_value=[]) as hits, \
            mock.patch.object(ffr, "_dismiss_flow_overlay") as overlay:
        ok = wl.dismiss_minimax_update_popup(_logger(), 1234)
    check("返回 False", ok is False, ok)
    check("扫了特征（1 次，wait_sec=0）", hits.call_count == 1, hits.call_count)
    check("没有调用关闭流程", overlay.call_count == 0, overlay.call_count)

    print("[6] 薄封装：有弹窗 → 交给通用 overlay_guard 关，返回 True")
    with mock.patch.object(ffr, "_overlay_signature_hits", return_value=["立即体验"]), \
            mock.patch.object(ffr, "_focus_window") as focus, \
            mock.patch.object(ffr, "_dismiss_flow_overlay", return_value=True) as overlay, \
            mock.patch.object(wl.time, "sleep"):
        ok = wl.dismiss_minimax_update_popup(_logger(), 1234)
    check("返回 True", ok is True, ok)
    check("先把焦点给 MiniMax", focus.call_args == mock.call(1234), focus.call_args)
    check("调用了通用关闭流程一次", overlay.call_count == 1, overlay.call_count)
    args, kwargs = overlay.call_args
    check("flow_key = MINIMAX", args[1] == "MINIMAX", args[1])
    check("带的是同一份 guard", args[3] is wl._MINIMAX_OVERLAY_GUARD, type(args[3]))
    check("state 预算从 0 起", kwargs.get("state") == {"count": 0}, kwargs.get("state"))

    print("[7] 薄封装：通用流程关不掉 → 透传 False（不假装成功）")
    with mock.patch.object(ffr, "_overlay_signature_hits", return_value=["立即体验"]), \
            mock.patch.object(ffr, "_focus_window"), \
            mock.patch.object(ffr, "_dismiss_flow_overlay", return_value=False), \
            mock.patch.object(wl.time, "sleep"):
        ok = wl.dismiss_minimax_update_popup(_logger(), 1234)
    check("返回 False", ok is False, ok)

    print("[8] 薄封装：wait_sec 期间反复扫，等到卡片才动手")
    state = {"n": 0}

    def _late_hits(*_a, **_kw):
        state["n"] += 1
        return ["立即体验"] if state["n"] >= 3 else []

    with mock.patch.object(ffr, "_overlay_signature_hits", side_effect=_late_hits), \
            mock.patch.object(ffr, "_focus_window"), \
            mock.patch.object(ffr, "_dismiss_flow_overlay", return_value=True), \
            mock.patch.object(wl.time, "sleep"):
        ok = wl.dismiss_minimax_update_popup(_logger(), 1234, wait_sec=8)
    check("返回 True", ok is True, ok)
    check("等到第三眼才动手（>=3 次扫描）", state["n"] >= 3, state["n"])

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
