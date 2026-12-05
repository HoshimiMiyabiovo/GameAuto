"""白荆零售页左列语义定位回归（2026-12-02）。

背景：12-02 09:18 每月有猫兑换失败「未进入有猫兑换页」。日志显示零售页确实打开
（命中「已购礼包自动收起」），但入口判定用的是写死的 fy 0.44~0.53 窄带 +
(0.105,0.489) 兜底点；2026-11-26 内容更新撤掉列首「有猫推荐」后整列上移一行
（日常侧「精选礼包」命中点从 y=233 变成 y=159 是实锤），「有猫兑换」实际在
y≈455 被窄带拦掉，兜底点则落到下一行「特级商店」→ 页面标记不出现 → 整步失败。

用户 2026-12-02 定口径：ppocrv6 识别到文字就等于目标存在，不得再用绝对坐标带
把命中拦掉（那样做等同录制回放，还比回放慢）。定位改为「文字命中优先 → 具名邻居
按行距推算 → 都不行就失败取证」，禁止盲点写死比例坐标。

覆盖：
  1. _resolve_column_entry：命中即用 / 漏识按锚点推算 / 列外同名词不采纳 /
     无锚点不猜坐标 / 推算出界跳过 / 行距不被子标签撑坏
  2. open_cat_exchange：一轮命中即进 / 点错行后第二轮自愈 / 同点不重复点 /
     定不出坐标不乱点，失败落 flow_failures 取证（含左列快照）
  3. _select_featured_gift_tab：按新列位点击，不再点 (0.105,0.217)
  4. 静态防退化：写死的入口窄带与比例兜底常量必须已删除
  5. 无文字控件（「最大」数量按钮）拒绝无依据盲点，直接失败取证

跑法：.venv\\Scripts\\python.exe tests\\suite_baijing_column_entry_20261202.py
"""

import sys
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_cat_exchange as ce  # noqa: E402
import game_auto.runtime.baijing_common as bc  # noqa: E402
import game_auto.runtime.baijing_daily as bd  # noqa: E402

WIN = (0, 0, 1919, 1079)
FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _logger():
    import logging

    lg = logging.getLogger("suite_baijing_column_entry")
    lg.setLevel(logging.CRITICAL)
    if not lg.handlers:
        lg.addHandler(logging.NullHandler())
    return lg


def _row(text, x, y, conf=0.99):
    return {"text": text, "confidence": conf, "center": [x, y], "box": (x - 40, y - 18, 80, 36)}


# 2026-11-26 之后的左列（列首「有猫推荐」下架，整列上移一行），含两个非条目噪声行
DECEMBER_COLUMN = [
    _row("精选礼包", 199, 159),
    _row("X晶体充值", 208, 233),
    _row("白荆通行证", 214, 306),
    _row("未持有", 98, 326),          # 通行证条目下面的状态小字（x 也在列内）
    _row("特别供应", 200, 381),
    _row("有猫兑换", 201, 455),
    _row("特级商店", 201, 528),
    _row("森罗映像", 200, 602),
    _row("友情勋章", 200, 676),
    _row("家具兑换", 200, 750),
    _row("自游盒子", 200, 824),
    _row("俱乐部商店", 214, 898),
    _row("每日外勤赠礼", 900, 455, 0.9),   # 右侧商品网格里的同名文本（列外，必须不采纳）
]


def test_resolver():
    print("[1] _resolve_column_entry 语义优先")
    orig_win = bc._window_region
    stub_win = lambda hwnd: WIN  # noqa: E731
    bc._window_region = stub_win
    lg = _logger()
    try:
        # 1) 目标命中即用，与它在第几行无关（旧窄带 0.44~0.53 会把 y=455 拦掉）
        got = bc._resolve_column_entry(lg, 1, DECEMBER_COLUMN, ("有猫兑换",))
        check("命中即用自身中心（y=455 不再被窄带拦）", got["point"] == (201, 455), got)
        check("定位依据记为文字命中", "文字命中" in got["how"], got["how"])

        # 2) 目标漏识 → 具名邻居推算（±1 行优先）
        miss = [r for r in DECEMBER_COLUMN if r["text"] != "有猫兑换"]
        got = bc._resolve_column_entry(lg, 1, miss, ("有猫兑换",))
        check("漏识时按锚点推回到 y≈455", got["point"] is not None and abs(got["point"][1] - 455) <= 4,
              got)
        check("定位依据记为锚点行差", "锚点" in got["how"] and "行" in got["how"], got["how"])

        # 3) 只剩远邻锚点也按行差推回（俱乐部商店 index 11 → 目标 index 5，−6 行）
        far = [_row("俱乐部商店", 214, 898)]
        got = bc._resolve_column_entry(lg, 1, far, ("有猫兑换",))
        check("单一远邻按默认行距推算", got["point"] is not None and abs(got["point"][1] - 454) <= 4,
              got)

        # 4) 一个具名条目都没有 → 不猜坐标
        got = bc._resolve_column_entry(lg, 1, [_row("客服", 120, 700)], ("有猫兑换",))
        check("无具名锚点时 point 为空", got["point"] is None, got)
        check("无锚点时留下列快照", "客服" in got["dump"], got["dump"])

        # 5) 空帧 / 窗口不可用
        got = bc._resolve_column_entry(lg, 1, [], ("有猫兑换",))
        check("空帧不猜坐标", got["point"] is None, got)
        bc._window_region = lambda hwnd: None
        got = bc._resolve_column_entry(lg, 1, DECEMBER_COLUMN, ("有猫兑换",))
        check("窗口不可用不猜坐标", got["point"] is None, got)
        bc._window_region = stub_win

        # 6) 列外同名词不采纳（右侧商品网格的「每日外勤赠礼」不是左列条目）
        got = bc._resolve_column_entry(lg, 1, DECEMBER_COLUMN, ("每日外勤赠礼",))
        check("列外同名词不参与左列定位", got["point"] is None or got["point"][0] < 400, got)

        # 7) 行距只取「约一行」的间距：子标签「未持有」不得把行距带歪
        only_two = [_row("精选礼包", 199, 159), _row("未持有", 98, 168)]
        got = bc._resolve_column_entry(lg, 1, only_two, ("有猫兑换",))
        check("子标签不参与行距估计（精选礼包 +4 行 = 455）",
              got["point"] is not None and abs(got["point"][1] - 455) <= 4, got)
    finally:
        bc._window_region = orig_win


def _patch(module, mapping):
    missing = object()
    saved = {}
    for k, v in mapping.items():
        saved[k] = getattr(module, k, missing)
        setattr(module, k, v)
    saved["_missing"] = missing
    return saved


def _restore(module, saved):
    missing = saved.pop("_missing", None)
    for k, v in saved.items():
        if v is missing:
            delattr(module, k)
        else:
            setattr(module, k, v)


def test_open_cat_exchange():
    print("[2] open_cat_exchange 两轮定位与取证")
    calls = {"clicks": [], "records": []}
    state = {"frames": [], "markers": []}

    orig_win = bc._window_region
    bc._window_region = lambda hwnd: WIN

    def fake_click(x, y):
        calls["clicks"].append((int(x), int(y)))

    def fake_markers(logger, hwnd, markers, timeout=6.0, stop_check=None, frac_region=None):
        return state["markers"].pop(0) if state["markers"] else False

    def fake_record(logger, hwnd, step, detail, flow_key="BaiJingDaily", ocr_results=None):
        calls["records"].append({"step": step, "detail": detail, "flow_key": flow_key,
                                 "ocr": list(ocr_results or [])})

    def fake_results(logger, hwnd):
        return state["frames"].pop(0) if state["frames"] else []

    saved_ce = _patch(ce, {
        "_open_retail_shop": lambda logger, hwnd, stop_check=None: True,
        "_ensure_window": lambda logger, hwnd: hwnd,
        "_stopped": lambda stop_check: False,
        "_scene_results": fake_results,
        "_wait_page_markers": fake_markers,
        "_pyautogui_click_guarded": fake_click,
        "_record_step_failure": fake_record,
        "time": types.SimpleNamespace(sleep=lambda s: None),
    })
    lg = _logger()
    no_target = [r for r in DECEMBER_COLUMN if r["text"] != "有猫兑换"]
    try:
        # A) 一轮文字命中即进
        calls["clicks"].clear()
        calls["records"].clear()
        state["frames"] = [list(DECEMBER_COLUMN)]
        state["markers"] = [True]
        ok = ce.open_cat_exchange(lg, 1)
        check("文字命中即进入有猫兑换页", ok and calls["clicks"] == [(201, 455)], calls["clicks"])
        check("成功时不落失败取证", not calls["records"], calls["records"])

        # B) 第一轮锚点推算点完页面没切，第二轮重读文字坐标自愈
        later = [_row("特别供应", 200, 455), _row("有猫兑换", 201, 528), _row("特级商店", 201, 602)]
        calls["clicks"].clear()
        calls["records"].clear()
        state["frames"] = [list(no_target), list(later)]
        state["markers"] = [False, True]
        ok = ce.open_cat_exchange(lg, 1)
        check("第二轮重定位后进入", ok, calls["clicks"])
        check("两轮共点两次且第二轮回正 y=528",
              len(calls["clicks"]) == 2 and calls["clicks"][-1] == (201, 528), calls["clicks"])
        check("第一轮回退到锚点推算 y=455", calls["clicks"][0][1] == 455, calls["clicks"])
        check("自愈路径不落失败取证", not calls["records"], calls["records"])

        # C) 两轮同一坐标 → 不重复点，失败取证带左列快照
        calls["clicks"].clear()
        calls["records"].clear()
        state["frames"] = [list(DECEMBER_COLUMN), list(DECEMBER_COLUMN)]
        state["markers"] = [False, False]
        ok = ce.open_cat_exchange(lg, 1)
        check("页面始终没切 → 返回失败", not ok, "")
        check("同点不重复点击", len(calls["clicks"]) == 1, calls["clicks"])
        rec = calls["records"][0] if calls["records"] else {}
        check("失败落 BaiJingCatExchange 取证",
              rec.get("flow_key") == "BaiJingCatExchange" and rec.get("step") == "有猫兑换入口", rec)
        check("取证复用当帧 OCR（不重识别）", len(rec.get("ocr") or []) == len(DECEMBER_COLUMN),
              len(rec.get("ocr") or []))
        check("失败文案带左列快照", "有猫兑换@455" in rec.get("detail", ""), rec.get("detail"))

        # D) 定不出坐标 → 一次都不点，直接失败取证
        calls["clicks"].clear()
        calls["records"].clear()
        state["frames"] = [[_row("客服", 120, 700)]]
        state["markers"] = []
        ok = ce.open_cat_exchange(lg, 1)
        check("定不出来时绝不盲点", not ok and not calls["clicks"], calls["clicks"])
        check("盲点拦截也留证据", calls["records"] and "不点写死坐标" in calls["records"][0]["detail"],
              calls["records"])
    finally:
        _restore(ce, saved_ce)
        bc._window_region = orig_win


def test_featured_gift_side_entry():
    print("[3] 每日外勤赠礼的左列入口同口径")
    clicks = []
    records = []
    orig_win = bc._window_region
    bc._window_region = lambda hwnd: WIN
    saved = _patch(bd, {
        "_scene_results": lambda logger, hwnd: list(DECEMBER_COLUMN),
        "_pyautogui_click_guarded": lambda x, y: clicks.append((int(x), int(y))),
        "_record_step_failure": lambda logger, hwnd, step, detail, flow_key="BaiJingDaily",
                                   ocr_results=None: records.append((step, detail)),
        "_ocr_best_match": lambda logger, texts, hwnd, frac_region=None, min_conf=0.5, exclude=():
            {"text": "有猫精选", "confidence": 1.0, "center": [1285, 217]},
        "_click_ratio": lambda logger, hwnd, ratio, label="": clicks.append(("ratio", ratio)),
        "_wait_page_markers": lambda logger, hwnd, markers, timeout=6.0, stop_check=None,
                              frac_region=None: True,
        "time": types.SimpleNamespace(sleep=lambda s: None),
    })
    try:
        ok = bd._select_featured_gift_tab(_logger(), 1)
        check("精选礼包按新列位 y=159 点击", ok and clicks and clicks[0] == (199, 159), clicks)
        check("不再点写死的 (0.105,0.217)", ("ratio", (0.105, 0.217)) not in clicks, clicks)
        check("成功路径不落取证", not records, records)

        clicks.clear()
        records.clear()
        saved["_scene_results"] = lambda logger, hwnd: [_row("客服", 120, 700)]
        bd._scene_results = saved["_scene_results"]
        ok = bd._select_featured_gift_tab(_logger(), 1)
        check("定不出来时不点并返回失败", not ok and not clicks, clicks)
        check("定不出来落取证", records and records[0][0] == "每日外勤赠礼", records)
    finally:
        _restore(bd, saved)
        bc._window_region = orig_win


def test_no_absolute_geometry_constants():
    print("[4] 静态防退化：绝对坐标门禁已清除")
    for mod, names in ((ce, ("CAT_EXCHANGE_ENTRY_REGION", "CAT_EXCHANGE_ENTRY_FALLBACK")),
                       (bd, ("SHOP_SIDE_REGION", "SHOP_SIDE_FALLBACK"))):
        for n in names:
            check(f"{mod.__name__}.{n} 已删除", not hasattr(mod, n), "仍存在")
    order = list(bc.RETAIL_SIDE_ORDER)
    check("列序表含 11-26 前后的列首两种形态",
          order[0] == "有猫推荐" and order[1] == "精选礼包", order)
    check("有猫兑换在精选礼包下方 4 行", order.index("有猫兑换") - order.index("精选礼包") == 4, order)
    check("列宽/行距常量存在", bc.COLUMN_X_FRAC_MAX == 0.20 and 0.06 < bc.RETAIL_SIDE_PITCH_FRAC < 0.08,
          (bc.COLUMN_X_FRAC_MAX, bc.RETAIL_SIDE_PITCH_FRAC))


def test_no_blind_click_on_unlabeled_controls():
    print("[5] 无文字控件不做无依据盲点（「最大」数量按钮）")
    ratio_calls = []
    records = []
    saved = _patch(ce, {
        "ocr_window_content": lambda logger, hwnd=None: [_row("同调线索", 537, 525)],
        "_abs_region": lambda hwnd, frac: WIN,
        "_window_region": lambda hwnd: WIN,
        "_find_name_match": lambda results, name, grid: {
            "center": [537, 525], "text": "同调线索", "confidence": 0.9},
        "_find_sold_out_near": lambda results, center, win: None,
        "_find_price_hit": lambda results, center, win: {
            "center": [562, 560], "text": "40", "confidence": 0.9},
        "_wait_page_markers": lambda *a, **k: True,
        "_pyautogui_click_guarded": lambda x, y: None,
        "_click_ratio": lambda logger, hwnd, ratio, label="": ratio_calls.append(ratio),
        "_record_step_failure": lambda logger, hwnd, step, detail, flow_key="BaiJingDaily",
                                   ocr_results=None: records.append((step, detail)),
        "time": types.SimpleNamespace(sleep=lambda s: None),
    })
    try:
        out = ce._buy_one_cat_item(_logger(), 1, {"name": "同调线索", "qty": 1, "max_qty": True})
        check("max_qty 返回 max_unsupported", out["state"] == "max_unsupported", out)
        check("没有发生任何比例盲点", not ratio_calls, ratio_calls)
        check("拒绝盲点也落取证", records and records[0][0] == "有猫兑换买满", records)
        check("模块内已不再引用「最大」兜底坐标", not hasattr(ce, "SHOP_MAX_QTY_FALLBACK"), "仍在使用")
    finally:
        _restore(ce, saved)


def test_a_class_blind_clicks_removed():
    print("[6] A 类盲点撤除：声量阶梯 / 关卡页快速战斗 / 俱乐部商店「最大」加验证")
    import game_auto.runtime.baijing_echo as be
    import game_auto.runtime.baijing_shop as bshop
    import game_auto.runtime.baijing_task_handlers as bth

    check("ECHO_BOSS_LADDER_FALLBACK 已删除", not hasattr(be, "ECHO_BOSS_LADDER_FALLBACK"), "仍存在")
    check("IMAGING_QUICK_BATTLE_BTN 已删除", not hasattr(bth, "IMAGING_QUICK_BATTLE_BTN"), "仍存在")
    check("旧再导出也一并清掉", not hasattr(bd, "ECHO_BOSS_LADDER_FALLBACK"), "baijing_daily 仍转出该常量")

    # 阶梯：面板已确认但档位金额读不出 → 一档都不点，落取证
    ratio_calls, fails = [], []
    orig_win = bc._window_region
    bc._window_region = lambda hwnd: WIN
    saved = _patch(be, {
        "_stopped": lambda stop_check: False,
        "_scene_results": lambda logger, hwnd: [_row("个人声量奖励", 300, 200)],
        "_echo_boss_panel_confirmed": lambda items: True,
        "_abs_region": lambda hwnd, frac: WIN,
        "_click_ratio": lambda logger, hwnd, ratio, label="": ratio_calls.append(ratio),
        "_pyautogui_click_guarded": lambda x, y: ratio_calls.append(("click", x, y)),
        "_record_step_failure": lambda logger, hwnd, step, detail, **k: fails.append((step, detail)),
        "time": types.SimpleNamespace(sleep=lambda s: None),
    })
    try:
        n, detail = be._echo_boss_claim_ladder(_logger(), 1)
        check("档位读不出 → 一档都没点", n == 0 and not ratio_calls, (n, ratio_calls))
        check("detail 写明未领取", "未领取" in detail, detail)
        check("拒绝盲点留了取证", any("拒绝盲点" in d for _, d in fails), fails)
    finally:
        _restore(be, saved)
        bc._window_region = orig_win

    # 俱乐部商店「最大」：保留点击，但必须比对「合计」前后（同帧读取两次）
    reads = {"n": 0}

    def fake_total(logger, hwnd, results=None):
        reads["n"] += 1
        return 100

    # 2026-12-05：_buy_one_target 加了成交后置校验（货币扣减 / 剩余件数 / 已购标记
    # 三路任一成立）。这个套件锁的是「照常买到」主链，所以给两帧取证：买前 100、
    # 买后 70（差值 ≥ 单价×0.9 → verified_by=currency）。旧桩没打 _read_shop_state，
    # 真去 OCR 桌面拿不到货币 → 校验必失败返回 unverified，是桩没跟上，不是购买坏了。
    shop_states = [
        {"currency": [100], "remaining": None, "sold": False},
        {"currency": [70], "remaining": None, "sold": False},
    ]
    state_reads = {"n": 0}

    def fake_shop_state(logger, hwnd, target=None):
        idx = min(state_reads["n"], len(shop_states) - 1)
        state_reads["n"] += 1
        return dict(shop_states[idx])

    ratios, clicks = [], []
    saved = _patch(bshop, {
        "_wait_page_markers": lambda *a, **k: True,
        "_ocr_best_match": lambda logger, texts, hwnd, frac_region=None, min_conf=0.5, exclude=():
            {"text": "购买", "confidence": 1.0, "center": [1164, 763]},
        "_click_ratio": lambda logger, hwnd, ratio, label="": ratios.append(label),
        "_pyautogui_click_guarded": lambda x, y: clicks.append((x, y)),
        "_wait_purchase_settled": lambda logger, hwnd, timeout=12.0, stop_check=None: "purchased",
        "_dismiss_overlay": lambda logger, hwnd: True,
        "_read_shop_state": fake_shop_state,
        "read_dialog_total": fake_total,
        "time": types.SimpleNamespace(sleep=lambda s: None),
    })
    target = {"center": (560, 560), "name": "某材料"}
    try:
        state = bshop._buy_one_target(_logger(), 1, target)
        check("俱乐部商店照常买到", state == "purchased", state)
        check("「最大」仍被点击", any("最大" in r for r in ratios), ratios)
        check("点前后各读一次合计做验证", reads["n"] >= 2, reads["n"])
        check("成交校验走货币差值（买前 100 → 买后 70）",
              target.get("verified_by") == "currency", target.get("verified_by"))
        check("成交取证只读两帧（买前 + 买后）", state_reads["n"] == 2, state_reads["n"])
    finally:
        _restore(bshop, saved)

    # 反向：弹窗关了但货币没动 → 不许算成交。没有这条，_buy_one_target 退回
    # 「弹窗关了就当买到」，月度商品没到账会被写成成功（12-05 前的假成功）。
    flat_states = [
        {"currency": [100], "remaining": None, "sold": False},
        {"currency": [100], "remaining": None, "sold": False},
    ]
    flat_reads = {"n": 0}

    def flat_shop_state(logger, hwnd, target=None):
        idx = min(flat_reads["n"], len(flat_states) - 1)
        flat_reads["n"] += 1
        return dict(flat_states[idx])

    saved = _patch(bshop, {
        "_wait_page_markers": lambda *a, **k: True,
        "_ocr_best_match": lambda logger, texts, hwnd, frac_region=None, min_conf=0.5, exclude=():
            {"text": "购买", "confidence": 1.0, "center": [1164, 763]},
        "_click_ratio": lambda logger, hwnd, ratio, label="": None,
        "_pyautogui_click_guarded": lambda x, y: None,
        "_wait_purchase_settled": lambda logger, hwnd, timeout=12.0, stop_check=None: "purchased",
        "_dismiss_overlay": lambda logger, hwnd: True,
        "_read_shop_state": flat_shop_state,
        "read_dialog_total": lambda logger, hwnd, results=None: 100,
        "time": types.SimpleNamespace(sleep=lambda s: None),
    })
    try:
        state = bshop._buy_one_target(_logger(), 1, {"center": (560, 560), "name": "某材料"})
        check("弹窗关了但货币没动 → unverified", state == "unverified", state)
    finally:
        _restore(bshop, saved)


def main():
    test_resolver()
    test_open_cat_exchange()
    test_featured_gift_side_entry()
    test_no_absolute_geometry_constants()
    test_no_blind_click_on_unlabeled_controls()
    test_a_class_blind_clicks_removed()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
