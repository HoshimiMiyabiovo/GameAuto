# -*- coding: utf-8 -*-
"""回归：异环「猎人交易所」实机截图矩阵（真实 OCR 引擎，2026-12-20）。

用项目自己的 onnxocr v6 引擎重新识别 8 张实机参考图
（data/artifacts/ref_nte_hunter_*_20261220.png，12-20 用户实拍，1919x1079 窗口截图），
逐张断言 runtime/nte_hunter_exchange.py 的页面判定 / 货架扫描 / 弹窗解析结果。

为什么单独成套件、且不进 CI / 快档（ci_suites.txt 里用 `!` 排除）：
- CUDA 引擎冷启动本机实测 ~100s（docs/conventions/01-workflow.md 工程化基线）；
- 参考图在 data/artifacts/，不入库，CI 机器没有。
没有参考图 / 引擎不可用时 SKIP。快而确定性的回归（离线 OCR 快照矩阵、打桩状态机、
接线）在 tests/suite_nte_hunter_exchange_20261220.py——那边的快照就是从这 8 张图
离线跑出来的；本套件的价值是「引擎 / 模型升级后实图结论不漂」。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_nte_hunter_live_frames_20261220.py -q
"""

import io
import logging
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.nte_hunter_exchange as hx  # noqa: E402

ART = PROJECT_ROOT / "data" / "artifacts"
FAILURES = []
LOG = logging.getLogger("nte_hunter_live_test")
LOG.addHandler(logging.NullHandler())

# 实帧是 1919x1079 的窗口截图，窗口左上角按 (0,0) 处理：截图内坐标 = 窗口局部坐标
RECT = (0, 0, 1919, 1079)
PATTERNS = hx._compile_items([
    {"name": "环石"},
    {"name": "三重钥匙"},
    {"name": "材料自选箱", "match": "suffix"},
])
# (参考图名, 期望的页面层, 期望目标卡张数；None = 不扫货架)
FRAMES = [
    ("shop_home", "", None),                 # 商城首页（热销推荐）：有「购买」字样但不是猎人交易所
    ("shelf_top", "hunter", 7),              # 货架顶部：环石×3 + 三重钥匙×2 / 三重钥匙 + 异象追猎材料自选箱
    ("buy_dialog", "buy_dialog", None),      # 购买弹窗，数量 1
    ("buy_dialog_max", "buy_dialog", None),  # 购买弹窗，数量拉满 100
    ("confirm_hint", "hint", None),          # 「提示」二次确认
    ("reward", "reward", None),              # 「获得物品」浮层（背景模糊，页头被读成 TYCOON LEVEI）
    ("shelf_after", "hunter", 6),            # 买空库存 100 的环石之后
    ("shelf_bottom", "hunter", 3),           # 货架翻到底：三张材料自选箱
]


def check(label, cond, detail=""):
    if cond:
        print(f"  PASS {label}")
    else:
        print(f"  FAIL {label} — {detail}")
        FAILURES.append(label)


def main():
    print("[1] 实机截图矩阵（真实 OCR 引擎）")
    paths = {name: ART / f"ref_nte_hunter_{name}_20261220.png" for name, _want, _n in FRAMES}
    missing = [path.name for path in paths.values() if not path.exists()]
    if missing:
        print(f"  SKIP 缺参考图（data/artifacts 不入库，CI 机器没有）：{missing[:2]} …")
        print("-" * 60)
        print("ALL PASS (SKIPPED)")
        return 0
    try:
        import numpy as np
        from PIL import Image

        from game_auto.runtime.ocr_click_tester import _get_onnxocr_engine
    except Exception as exc:  # noqa: BLE001 - 缺依赖按 SKIP（不是失败）
        print(f"  SKIP 依赖不可用：{exc}")
        print("-" * 60)
        print("ALL PASS (SKIPPED)")
        return 0
    started = time.time()
    engine = _get_onnxocr_engine(LOG)
    if engine is None:
        print("  SKIP OCR 引擎不可用（模型缺失或初始化失败）")
        print("-" * 60)
        print("ALL PASS (SKIPPED)")
        return 0
    print(f"  引擎就绪（冷启动 {time.time() - started:.1f}s）providers={engine.providers()}")

    for name, want, want_targets in FRAMES:
        image = Image.open(paths[name]).convert("RGB")
        check(f"{name} 是 1919x1079 的窗口截图", image.size == (1919, 1079), image.size)
        result, _elapse = engine(np.asarray(image))
        results = []
        for box, text, conf in result or []:
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            results.append({
                "text": text, "confidence": float(conf),
                "center": (int((min(xs) + max(xs)) // 2), int((min(ys) + max(ys)) // 2)),
            })
        got = hx._classify_frame(results, RECT)
        check(f"{name} → {want or '空'}", got == want, got)
        if want_targets is not None:
            scan = hx._scan_cards(results, RECT, PATTERNS)
            check(f"{name} 目标卡 {want_targets} 张",
                  len(scan["cards"]) == want_targets, [(c["name"], c["stock_left"]) for c in scan["cards"]])
            check(f"{name} 卡片名全部读出（识别率 {scan['cards_named']}/{scan['cards_total']}）",
                  scan["cards_named"] == scan["cards_total"] and scan["cards_total"] > 0, scan)
        if name == "shelf_top":
            got = [(c["name"], c["stock_left"]) for c in scan["cards"]]
            check("shelf_top 行优先顺序与库存",
                  got == [("环石", 100), ("环石", 160), ("环石", 240), ("三重钥匙", 8), ("三重钥匙", 14),
                          ("三重钥匙", 18), ("异象追猎材料自选箱", 28)], got)
            check("shelf_top 余额 13,437,306", hx._read_currency(results, RECT) == 13437306)
        if name == "shelf_after":
            check("shelf_after 余额 13,422,306（买空 100 环石花了 15,000）",
                  hx._read_currency(results, RECT) == 13422306, hx._read_currency(results, RECT))
        if name == "buy_dialog":
            dialog = hx._parse_buy_dialog(results, RECT)
            check("buy_dialog：环石 / 库存 100 / 数量 1 / 单价 150",
                  dialog is not None and (dialog["name"], dialog["stock_left"], dialog["qty"], dialog["price"])
                  == ("环石", 100, 1, 150), dialog)
            check("buy_dialog：取消 (656,797) / 购买 (1266,797) / 标签 (807,688)",
                  dialog is not None and (dialog["cancel"], dialog["buy"], dialog["label"])
                  == ((656, 797), (1266, 797), (807, 688)), dialog)
        if name == "buy_dialog_max":
            dialog = hx._parse_buy_dialog(results, RECT)
            check("buy_dialog_max：数量 100 / 合计 15000",
                  dialog is not None and dialog["qty"] == 100 and dialog["price"] == 15000, dialog)
        if name == "confirm_hint":
            hint = hx._parse_hint(results, RECT)
            check("confirm_hint：购买 100 个【环石】/ 花费 15,000 / 确认 (1157,710)",
                  hint is not None and (hint["qty"], hint["name"], hint["cost"], hint["confirm"])
                  == (100, "环石", 15000, (1157, 710)), hint)

    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
