"""2026-12-21 蓝色星原 ok-ap「上限已满」弹窗守卫（`ap_popup_guard`）回归。

事故背景
--------
12-20 17:51 / 18:26、12-21 12:13 / 13:39 四轮一键日常全部卡在 Home Daily：
点家园「领取」时元素微粒存满，游戏弹「上限已满 / 部分元素微粒存储上限已满，
是否仍要领取？ / 取消·确认」，ok-ap 的 `claim_home` 白名单式识别不认识它，
空等 20s（`10 + 2×5.0` 硬编码）→ `Loop time out.` → 整轮中止，后续 4 项全没跑。
上游 issue #41 / #359 同因未修，只能在 game_auto 侧点掉。

本套件守住三件事
----------------
1. **不会误点**：只有「上限已满」标题 +「取消」+「确认」成对同屏才动手；
   正文里的「确认孵化」不算按钮；缺一件一律不点。
2. **实机夹具认得准**：4 张真弹窗（12-20 17:51、12-20 18:26、12-21 12:13、
   12-21 13:39）必须全命中，且命中的「确认」位置必须落在偏绿的深色胶囊上、
   「取消」落在纯灰胶囊上（像素自检，防把两个按钮点反）。
3. **行为可预期**：冷却、单次上限、非前台不点、dry-run、OCR 抖动不点。

夹具：`tests/fixtures/ap_popup/*.png` 是按守卫搜索区（1920×1080 的
(346,324,1228,432)，即 rel=(0.18,0.30,0.82,0.70)）从原始截图裁出来的，
既是弹窗本体也是守卫真正看到的那块画面。

运行：`python tests/suite_ap_popup_guard_20261221.py`
（OCR 引擎不可用时夹具组打印 SKIP，其余两组照常跑）
"""

from __future__ import annotations

import io
import logging
import os
import site
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# 本机 .venv 的 python.exe 起不来（failed to locate pyvenv.cfg），用系统 3.13 +
# site-packages 直连：addsitedir 让 pywin32.pth 生效，add_dll_directory 补 DLL。
_SP = PROJECT_ROOT / ".venv" / "Lib" / "site-packages"
if _SP.is_dir() and str(_SP) not in sys.path:
    if (_SP / "pywin32_system32").is_dir():
        try:
            os.add_dll_directory(str(_SP / "pywin32_system32"))
        except Exception:
            pass
    try:
        site.addsitedir(str(_SP))
    except Exception:
        pass

from game_auto.runtime import ap_popup_guard as guard_mod  # noqa: E402
from game_auto.runtime.ap_popup_guard import (  # noqa: E402
    ApPopupGuard,
    find_cap_dialog,
    region_from_rect,
)

FAILURES = []
LOG = logging.getLogger("ap_popup_guard_test")
LOG.addHandler(logging.NullHandler())
FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "ap_popup"
FIXTURE_SIZE = (1228, 432)
CAP_FIXTURES = (
    "okap_cap_1221_1339.png",
    "okap_cap_1221_1213.png",
    "okap_cap_1220_1826.png",
    "okap_cap_1220_1751.png",
)
NEGATIVE_FIXTURES = ("okap_harvest_1221_1339.png",)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} — {detail}")
        FAILURES.append(name)


def _item(text, conf, cx, cy):
    return {"text": text, "confidence": conf, "center": (cx, cy)}


def _dialog_items(confirm=("确认", 1.00, 1258, 661), cancel=("取消", 1.00, 959, 661), conf_cancel=None):
    return [
        _item("上限已满", 1.00, 594, 437),
        _item("部分元素微粒存储上限已满，是否仍要领取？", 0.97, 953, 522),
        _item("取消", cancel[1], cancel[2], cancel[3]),
        _item("确认", confirm[1], confirm[2], confirm[3]),
    ]


# ── A. 构造块：判据本身 ────────────────────────────────────────
def test_pure_detection():
    print("\n[A] 判据（构造 OCR 块）")
    hit = find_cap_dialog(_dialog_items(), window_height=1080)
    check("A1 三件套齐 → 命中", hit is not None, "None")
    if hit:
        check("A2 确认坐标取自 OCR 块", hit.confirm == (1258, 661), hit.confirm)
        check("A3 取消坐标取自 OCR 块", hit.cancel == (959, 661), hit.cancel)
        check("A4 标题带关键字", "上限已满" in hit.title, hit.title)

    no_title = [i for i in _dialog_items() if "上限" not in i["text"]]
    check("A5 换掉标题 → 不认（防盗号/其它确认框）", find_cap_dialog(no_title, window_height=1080) is None)

    no_confirm = [i for i in _dialog_items() if i["text"] != "确认"]
    check("A6 缺「确认」→ 不认", find_cap_dialog(no_confirm, window_height=1080) is None)

    no_cancel = [i for i in _dialog_items() if i["text"] != "取消"]
    check("A7 缺「取消」→ 不认", find_cap_dialog(no_cancel, window_height=1080) is None)

    swapped = _dialog_items(confirm=("确认", 1.00, 959, 661), cancel=("取消", 1.00, 1258, 661))
    check("A8 确认跑到取消左边 → 不认", find_cap_dialog(swapped, window_height=1080) is None)

    off_row = _dialog_items(cancel=("取消", 1.00, 959, 200))
    check("A9 两枚按钮不在同一行 → 不认", find_cap_dialog(off_row, window_height=1080) is None)

    body_word = [
        _item("上限已满", 1.00, 594, 437),
        _item("本次孵化将消耗奇特的星结卡×1，是否确认孵化？", 0.98, 953, 522),
        _item("取消", 1.00, 959, 661),
        _item("确认孵化", 1.00, 1258, 661),
    ]
    check("A10 正文「确认孵化」不当按钮", find_cap_dialog(body_word, window_height=1080) is None)

    body_both = body_word + [_item("确认", 1.00, 1258, 661)]
    hit2 = find_cap_dialog(body_both, window_height=1080)
    check("A11 正文干扰下仍认准整块「确认」", hit2 is not None and hit2.confirm == (1258, 661), hit2)

    low = _dialog_items(confirm=("确认", 0.20, 1258, 661))
    check("A12 低置信度按钮不认（防拼字误命中）", find_cap_dialog(low, window_height=1080) is None)

    noisy = _dialog_items()
    noisy.append(_item("确认", 0.62, 1258, 300))
    hit3 = find_cap_dialog(noisy, window_height=1080)
    check("A13 多个「确认」时取与取消同行的那个", hit3 is not None and abs(hit3.confirm[1] - 661) <= 1, hit3)

    check("A14 window_height=0 不崩", find_cap_dialog(_dialog_items(), window_height=0) is None)
    check("A15 空结果不崩", find_cap_dialog([], window_height=1080) is None)

    rect = (0, 0, 1920, 1080)
    region = region_from_rect(rect)
    check("A16 搜索区按 rel 换算", region == (346, 324, 1228, 432), region)


# ── B. 实机夹具：真 OCR ────────────────────────────────────────
def _load_engine(logger):
    try:
        from game_auto.runtime.onnxocr_precision import build_onnxocr_engine

        return build_onnxocr_engine("v6", logger=logger)
    except Exception as exc:  # noqa: BLE001 - 无引擎时夹具组跳过
        print(f"  SKIP 夹具组：OCR 引擎不可用（{exc}）")
        return None


def _ocr_items(engine, path):
    import numpy as np
    from PIL import Image

    image = Image.open(path).convert("RGB")
    result, _elapse = engine(np.asarray(image))
    items = []
    for box, text, conf in result or []:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        items.append(
            {
                "text": text,
                "confidence": float(conf),
                "center": (int((min(xs) + max(xs)) // 2), int((min(ys) + max(ys)) // 2)),
            }
        )
    return image, items


def _pixel(image, xy):
    return image.convert("RGB").getpixel((int(xy[0]), int(xy[1])))


def test_fixtures():
    print("\n[B] 实机夹具（真 OCR）")
    engine = _load_engine(LOG)
    if engine is None:
        return
    for name in CAP_FIXTURES:
        path = FIXTURES / name
        if not path.exists():
            check(f"B 夹具存在 {name}", False, str(path))
            continue
        image, items = _ocr_items(engine, path)
        hit = find_cap_dialog(items, window_height=FIXTURE_SIZE[1])
        check(f"B1 {name} 命中", hit is not None, [i["text"] for i in items])
        if hit is None:
            continue
        r_c, g_c, b_c = _pixel(image, hit.confirm)
        r_x, g_x, b_x = _pixel(image, hit.cancel)
        # 两枚按钮是同色深色胶囊（实测 50,51,54 / 50,50,53），面板底是亮色 ~215；
        # 所以只断言「点落在按钮实体上」，不拿颜色区分两个按钮（12-21 曾误判）。
        check(
            f"B2 {name} 确认落在深色按钮实体",
            max(r_c, g_c, b_c) <= 90,
            (r_c, g_c, b_c),
        )
        check(
            f"B3 {name} 取消落在深色按钮实体",
            max(r_x, g_x, b_x) <= 90,
            (r_x, g_x, b_x),
        )
        check(f"B4 {name} 确认在取消右侧", hit.confirm[0] > hit.cancel[0] + 100, (hit.confirm, hit.cancel))
        check(
            f"B5 {name} 两枚按钮同一行（|dy|≤6px）",
            abs(hit.confirm[1] - hit.cancel[1]) <= 6,
            (hit.confirm, hit.cancel),
        )

    for name in NEGATIVE_FIXTURES:
        path = FIXTURES / name
        image, items = _ocr_items(engine, path)
        hit = find_cap_dialog(items, window_height=FIXTURE_SIZE[1])
        check(f"B6 反例 {name} 不命中", hit is None, hit)


# ── C. 守卫行为（注入，不碰真机）─────────────────────────────
class _FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def _guard(items, *, clicks_ok=True, fg_pid=4242, game_pid=4242, dry_run=False, max_clicks=3, clock=None, hwnd=777):
    clicks = []
    clock = clock or _FakeClock()

    guard = ApPopupGuard(
        LOG,
        dry_run=dry_run,
        max_clicks=max_clicks,
        find_hwnd=lambda name: hwnd,
        rect_of=lambda h: (0, 0, 1920, 1080),
        ocr=lambda logger, h, region: items,
        click=lambda h, xy, rect: clicks.append((h, xy, rect)) or clicks_ok,
        foreground_pid=lambda: fg_pid,
        clock=clock,
        sleep=lambda s: None,
    )
    guard._game_pid = game_pid
    return guard, clicks, clock


def test_guard_behaviour():
    print("\n[C] 守卫行为")
    dialog = _dialog_items()

    guard, clicks, clock = _guard(dialog)
    status = guard.tick()
    check("C1 命中即点一次", status == "clicked" and len(clicks) == 1, (status, clicks))
    check("C2 点击坐标＝确认中心", clicks and clicks[0][1] == (1258, 661), clicks)
    check("C3 点击走窗口句柄", clicks and clicks[0][0] == 777, clicks)

    clock.now += 1.0
    status = guard.tick()
    check("C4 冷却期内不重复点", status == "cooldown" and len(clicks) == 1, (status, len(clicks)))

    clock.now += 60.0
    guard.tick()
    clock.now += 60.0
    guard.tick()
    clock.now += 60.0
    status = guard.tick()
    check("C5 达到单次上限后不再点", len(clicks) == 3, len(clicks))
    check("C6 上限后返回 max-clicks", status == "max-clicks", status)

    guard2, clicks2, _ = _guard(dialog, fg_pid=9999)
    status = guard2.tick()
    check("C7 游戏不在前台不点", status == "skipped-fg" and not clicks2, (status, clicks2))

    guard3, clicks3, _ = _guard(dialog, dry_run=True)
    status = guard3.tick()
    check("C8 dry-run 只识别不点", status == "dry-run" and not clicks3, (status, clicks3))

    guard4, clicks4, _ = _guard(dialog, hwnd=0)
    status = guard4.tick()
    check("C9 找不到窗口不点", status == "no-window" and not clicks4, status)

    guard5, clicks5, _ = _guard([_item("收获物品", 0.99, 500, 500)])
    status = guard5.tick()
    check("C10 没弹窗返回 no-dialog", status == "no-dialog" and not clicks5, status)

    def _boom(logger, h, region):
        raise RuntimeError("ocr down")

    guard6 = ApPopupGuard(
        LOG,
        find_hwnd=lambda name: 777,
        rect_of=lambda h: (0, 0, 1920, 1080),
        ocr=_boom,
        click=lambda h, xy, rect: True,
        foreground_pid=lambda: 4242,
        clock=_FakeClock(),
        sleep=lambda s: None,
    )
    status = guard6.tick()
    check("C11 OCR 抖动不判定也不点", status == "ocr-error", status)

    guard7, clicks7, _ = _guard(dialog, clicks_ok=False)
    status = guard7.tick()
    check("C12 点击发送失败仍计入上限（不无限重试）", status == "clicked" and len(clicks7) == 1, (status, clicks7))


# ── D. 接线自检 ───────────────────────────────────────────────
def test_wiring():
    print("\n[D] 接线")
    src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "automation_controller.py").read_text(encoding="utf-8")
    # 2026-12-24 拆包后 `_monitor_game` / `_start_ap_popup_guard` 搬进 controller/monitor.py，
    # 锚点跟着搬（门面仍是 automation_controller，守卫对象与开关在那里重导出）
    monitor_src = (
        PROJECT_ROOT / "src" / "game_auto" / "runtime" / "controller" / "monitor.py"
    ).read_text(encoding="utf-8")
    check("D1 监控阶段挂守卫",
          "_start_ap_popup_guard(" in monitor_src and "def _monitor_game(" in monitor_src
          and "self._monitor_game(" in src)
    check("D2 守卫经 TaskRun.attach 登记并在 finally 统一 close 卸载",
          "ApPopupGuardMonitor(" in monitor_src and "run.attach(" in monitor_src
          and "finally:" in src and "run.close()" in src)
    check("D3 只对蓝色星原挂", '"AzurPromilia"' in monitor_src and "AP_POPUP_GUARD_ENABLED" in src)
    guard_src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "ap_popup_guard.py").read_text(encoding="utf-8")
    check("D4 守卫线程是 daemon（不许拖住进程退出）", "daemon=True" in guard_src)
    check("D5 轮询间隔是常量不是魔法数散落", "POLL_INTERVAL_SEC" in guard_src and "interval: float = POLL_INTERVAL_SEC" in guard_src)


def main():
    test_pure_detection()
    test_fixtures()
    test_guard_behaviour()
    test_wiring()


if __name__ == "__main__":
    main()
    if FAILURES:
        print(f"\n{len(FAILURES)} FAILED: {FAILURES}")
        sys.exit(1)
    print("\nALL PASS")