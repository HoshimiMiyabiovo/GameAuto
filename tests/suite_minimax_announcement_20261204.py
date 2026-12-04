"""2026-12-04 #652 MiniMax「M4 首发上线」公告弹窗回归。

失败现场：公告文案换成「M4 首发上线：原生适配，定义极致效率。」，旧实现只认标题
「更新已来」→ 函数第一行 return False，遮罩一直压着签到按钮；步骤5 与自愈重试
两次点击全落在遮罩上（api 日志零 claim）。

现在的口径：
  - 检测认**通栏 CTA「立即体验」**（公告卡每版都有、位置稳定），标题只作兜底；
  - 用 band 区域闸排除页头「升级套餐×」横幅、左下角签到卡等页面同款文字；
  - X 用「CTA 中心 + 固定偏移 (517,-388)」外推，点之前先在预测点附近小区域
    再 OCR 一次找 ×/X 字形（整窗 OCR 对十几像素的图标经常漏）。

跑法：.venv\\Scripts\\python.exe tests\\suite_minimax_announcement_20261204.py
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
    lg = logging.getLogger("test_minimax_announcement")
    lg.setLevel(logging.DEBUG)
    if not lg.handlers:
        lg.addHandler(logging.NullHandler())
    return lg


WINDOW = (100, 50, 1936, 1048)          # left, top, width, height
BAND = (0.20, 0.15, 0.85, 0.92)


def main():
    from game_auto.runtime import foreground_flow_runner as ffr
    from game_auto.runtime import flow_vision as fv
    from game_auto.runtime import ocr_click_tester as oct_

    print("[1] band 区域闸：窗口比例 → 是否命中")
    check("中带的点算命中", fv.band_contains(WINDOW, BAND, (100 + 800, 50 + 600)) is True)
    check("左下角签到卡不算", fv.band_contains(WINDOW, BAND, (100 + 170, 50 + 950)) is False)
    check("页头横幅不算", fv.band_contains(WINDOW, BAND, (100 + 1870, 50 + 60)) is False)
    check("band 缺省一律算命中", fv.band_contains(WINDOW, None, (0, 0)) is True)

    print("[2] 遮罩特征扫描带 band：页头的同款文字不会把流程当'有弹窗'")
    promo_only = [
        {"text": "立即体验", "center": (100 + 1870, 50 + 60), "confidence": 0.9},
    ]
    with mock.patch.object(oct_, "_ocr_scan", return_value=(promo_only, None, None)), \
            mock.patch.object(ffr, "_window_rect", return_value=WINDOW):
        without_band = ffr._overlay_signature_hits(_logger(), 1234, ["立即体验"])
        with_band = ffr._overlay_signature_hits(_logger(), 1234, ["立即体验"], band=BAND)
    check("不加 band 时页头文字会误报", without_band == ["立即体验"], without_band)
    check("加 band 后不误报", with_band == [], with_band)

    print("[3] 真弹窗在场：带 band 仍能命中通栏 CTA")
    modal = [
        {"text": "升级套餐×", "center": (100 + 1870, 50 + 60), "confidence": 0.9},
        {"text": "立即体验", "center": (100 + 807, 50 + 717), "confidence": 0.85},
    ]
    with mock.patch.object(oct_, "_ocr_scan", return_value=(modal, None, None)), \
            mock.patch.object(ffr, "_window_rect", return_value=WINDOW):
        hits = ffr._overlay_signature_hits(_logger(), 1234, ["立即体验", "更新已来"], band=BAND)
    check("命中弹窗 CTA", hits == ["立即体验"], hits)

    print("[4] anchor_click：CTA + 偏移 + 字形精修 → 点真 ×")
    clicks = []
    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_, "ocr_window_content", return_value=modal), \
            mock.patch.object(fv, "refine_glyph_near", return_value=(1327, 320)), \
            mock.patch.object(ffr, "_click_window_local",
                              side_effect=lambda hwnd, x, y, **kw: clicks.append((x, y)) or True):
        ok = ffr._run_anchor_click(_logger(), "MINIMAX", 1234, {
            "type": "anchor_click",
            "anchor_texts": ["立即体验"],
            "offset": [517, -388],
        })
    check("返回 True", ok is True, ok)
    check("点的是精修后的 ×（窗口内坐标）", clicks == [(1327 - 100, 320 - 50)], clicks)

    print("[5] anchor_click：精修没找到字形 → 点偏移外推点")
    clicks.clear()
    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_, "ocr_window_content", return_value=modal), \
            mock.patch.object(fv, "refine_glyph_near", return_value=None), \
            mock.patch.object(ffr, "_click_window_local",
                              side_effect=lambda hwnd, x, y, **kw: clicks.append((x, y)) or True):
        ok = ffr._run_anchor_click(_logger(), "MINIMAX", 1234, {
            "type": "anchor_click",
            "anchor_texts": ["立即体验"],
            "offset": [517, -388],
        })
    check("返回 True", ok is True, ok)
    check("点的是 CTA+(517,-388) 外推点", clicks == [(807 + 517, 717 - 388)], clicks)

    print("[6] anchor_click：锚点不在场 → 不点")
    clicks.clear()
    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_, "ocr_window_content", return_value=[]), \
            mock.patch.object(ffr, "_click_window_local",
                              side_effect=lambda hwnd, x, y, **kw: clicks.append((x, y)) or True):
        ok = ffr._run_anchor_click(_logger(), "MINIMAX", 1234, {
            "type": "anchor_click", "anchor_texts": ["立即体验"], "offset": [517, -388],
        })
    check("返回 False", ok is False, ok)
    check("没发点击", clicks == [], clicks)

    print("[7] anchor_click：目标点算出窗口外 → 丢弃，不发点击")
    clicks.clear()
    with mock.patch.object(ffr, "_window_rect", return_value=WINDOW), \
            mock.patch.object(oct_, "ocr_window_content", return_value=modal), \
            mock.patch.object(fv, "refine_glyph_near", return_value=None), \
            mock.patch.object(ffr, "_click_window_local",
                              side_effect=lambda hwnd, x, y, **kw: clicks.append((x, y)) or True):
        ok = ffr._run_anchor_click(_logger(), "MINIMAX", 1234, {
            "type": "anchor_click", "anchor_texts": ["立即体验"], "offset": [5000, 5000],
        })
    check("返回 False", ok is False, ok)
    check("没发点击", clicks == [], clicks)

    print("[8] 检测词换版不再影响：新文案走标题兜底也能命中")
    new_card = [
        {"text": "首发上线", "center": (100 + 700, 50 + 380), "confidence": 0.88},
    ]
    with mock.patch.object(oct_, "_ocr_scan", return_value=(new_card, None, None)), \
            mock.patch.object(ffr, "_window_rect", return_value=WINDOW):
        hits = ffr._overlay_signature_hits(_logger(), 1234, ["立即体验", "更新已来", "首发上线"], band=BAND)
    check("「首发上线」也在特征表里 → 命中", hits == ["首发上线"], hits)

    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
