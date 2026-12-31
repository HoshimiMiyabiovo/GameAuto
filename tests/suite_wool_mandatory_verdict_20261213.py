# -*- coding: utf-8 -*-
"""薅羊毛全流程「强制结束成败判定」回归（2026-12-13）。

覆盖六层防假成功机制：
1. schema 强制约束：全部 WOOL_FLOW_KEYS 必须以非 optional 的终验动作收尾；
   optional_if_missing=true、未核验点击、或仅关闭进程（缺前置领取核验，
   DOUBAOWORK 自 2026-12-17 起同样要求先有签到核验步）均在启动前报错拦截；
2. run_flow 运行期终验守卫：即使流程跳过配置校验或步骤被跳过，结束前若未真实
   通过终验步骤，强制判失败并取证；
3. codearts_claim 强制核验：浮层未弹出不再假定「今日已领」；点击后「每日领取」
   消失且锚点仍在不再误判收起；浮层收起时重悬停复核，只有看到已领态才算成功；
4. astudio_claim 强制核验：超时无卡片/OCR 空不再放行；点击后卡片锚点仍在时
   不再因 OCR 漏读「领取」误判卡片收起；确认收起需连续两帧非空 UI 无锚点；
5. raccoon_claim 强制核验：卡片缺席不再假定「今日已领」；「积分领取处理中」不再
   3 秒秒过，必须继续轮询到「积分已到账/已领取」，超时仍处理中判失败；
6. wool_app_session / wool_progress / background_template_runner：
   跨天未重启的复用实例拒绝假成功；stop_check 中断停留返回失败；账本覆盖写
   清掉旧消息；集合层拒绝把含停止语缀的结果记为 ok。
"""

import io
import logging
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.astudio_claim as aclaim  # noqa: E402
import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.codearts_claim as cclaim  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402
import game_auto.runtime.foreground_flow_runner as ffr  # noqa: E402
import game_auto.runtime.raccoon_claim as rclaim  # noqa: E402
import game_auto.runtime.wool_app_session as was  # noqa: E402
import game_auto.runtime.wool_progress as wp  # noqa: E402

FAILURES = []
LOGGER = logging.getLogger("suite_wool_mandatory_verdict")
LOGGER.addHandler(logging.NullHandler())

RECT = (100, 50, 1200, 800)


def check(label, cond, detail=None):
    mark = "PASS" if ok_bool(cond) else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not cond and detail is not None else ""))
    if not cond:
        FAILURES.append(label)


def ok_bool(v) -> bool:
    return bool(v)


def _blk(text, fx=0.1, fy=0.8, box=None):
    left, top, w, h = RECT
    item = {
        "text": text,
        "center": [int(left + fx * w), int(top + fy * h)],
        "confidence": 0.95,
    }
    if box is not None:
        item["box"] = box
    return item


def _make_valid_wool_cfg(key: str) -> dict:
    if key == "MINIMAX":
        steps = [{"name": "日志确认", "action": "wool_verify_log", "source": "MINIMAX"}]
    elif key == "TRAE":
        steps = [{"name": "日志确认", "action": "wool_verify_log", "source": "TRAE"}]
    elif key == "WORKBUDDY":
        steps = [{"name": "日志确认", "action": "wait_for_log", "source": "WORKBUDDY"}]
    elif key == "QODER":
        steps = [{"name": "确认已领取", "action": "qoder_verify_claim"}]
    elif key == "TELEAGENT":
        steps = [{"name": "核验今日已领", "action": "wait_template", "target_text": ["今日已领"]}]
    elif key == "CODEARTS":
        steps = [{"name": "每日领取", "action": "codearts_claim_daily"}]
    elif key == "ASTUDIO":
        steps = [{"name": "每日福利", "action": "astudio_claim_daily"}]
    elif key == "DUMATE":
        steps = [{"name": "每日签到", "action": "dumate_claim_daily"}]
    elif key == "LINGXI":
        steps = [{"name": "领取算力豆", "action": "lingxi_claim_daily"}]
    elif key == "RACCOON":
        steps = [
            {"name": "领取每日积分", "action": "raccoon_claim_daily"},
            {"name": "打开即关闭", "action": "wool_open_close_app"},
        ]
    elif key == "DOUBAOWORK":
        steps = [
            {"name": "每日签到", "action": "doubaowork_claim_daily"},
            {"name": "打开即关闭", "action": "wool_open_close_app"},
        ]
    elif key == "AUTOCLAW":
        # 纯开合型（用户 2026-12-21 口径「每天打开 5s 关闭即可」）：开合前必须有一条
        # 非 optional 的界面核验（wait_template 也算领取/签到核验动作），否则被拦。
        steps = [
            {"name": "等待 AutoClaw 主界面", "action": "wait_template", "target_text": ["新建任务"]},
            {"name": "打开即关闭", "action": "wool_open_close_app"},
        ]
    elif key == "SCNET":
        steps = [{"name": "领取每日免费 Tokens", "action": "scnet_claim_daily"}]
    elif key == "PHANTHYWORK":
        # 纯开合型（用户 2026-12-28 口径「打开 5s 关闭即可」）：开合前必须有一条
        # 非 optional 的界面核验（wait_template 也算领取/签到核验动作），否则被拦。
        steps = [
            {"name": "等待 PhanthyWork 主界面", "action": "wait_template", "target_text": ["新建任务"]},
            {"name": "打开即关闭", "action": "wool_open_close_app"},
        ]
    elif key == "WPSLINGXI":
        steps = [{"name": "领取每日智点", "action": "wpslingxi_claim_daily"}]
    else:
        raise ValueError(f"unknown wool key: {key}")
    return {"enabled": True, "window_title_keywords": [key], "steps": steps}


def test_schema_mandatory_verdict():
    print("[1] schema 强制结束成败判定：覆盖全部羊毛流程")
    check("WOOL_FLOW_KEYS 与 schema 同源一致", list(schema.WOOL_FLOW_KEYS) == list(btr.WOOL_FLOW_KEYS))
    check("共 15 个羊毛流程", len(schema.WOOL_FLOW_KEYS) == 15, schema.WOOL_FLOW_KEYS)

    for key in schema.WOOL_FLOW_KEYS:
        cfg = _make_valid_wool_cfg(key)
        errs = schema.errors(schema.validate_flow_config(cfg, key, check_templates=False))
        check(f"{key} 合法终验配置零错误", errs == [], errs)

        bad_opt = _make_valid_wool_cfg(key)
        bad_opt["steps"][-1]["optional_if_missing"] = True
        errs_opt = schema.errors(schema.validate_flow_config(bad_opt, key, check_templates=False))
        check(f"{key} 终验步设 optional_if_missing=true 被拦截", len(errs_opt) == 1, errs_opt)

    bad_click = {
        "enabled": True,
        "window_title_keywords": ["App"],
        "steps": [{"name": "点一下", "action": "click_template", "target_text": "领取"}],
    }
    errs_click = schema.errors(schema.validate_flow_config(bad_click, "ASTUDIO", check_templates=False))
    check("羊毛流程以 click_template 收尾被拦截", len(errs_click) == 1, errs_click)

    bad_close = {
        "enabled": True,
        "window_title_keywords": ["Raccoon"],
        "steps": [
            {"name": "等主界面", "action": "wait_template", "target_text": "新建任务", "optional_if_missing": True},
            {"name": "打开即关闭", "action": "wool_open_close_app"},
        ],
    }
    errs_close = schema.errors(schema.validate_flow_config(bad_close, "RACCOON", check_templates=False))
    check("仅以 wool_open_close_app 收尾（缺前置非 optional 核验）被拦截",
          len(errs_close) == 1, errs_close)
    errs_close_dw = schema.errors(schema.validate_flow_config(bad_close, "DOUBAOWORK", check_templates=False))
    check("DOUBAOWORK 同样要求 wool_open_close_app 前有非 optional 签到核验步（2026-12-17 去掉特例）",
          len(errs_close_dw) == 1, errs_close_dw)


def test_run_flow_runtime_guard():
    print("[2] run_flow 运行期终验守卫：防止跳步绕过终验")
    cfg = {
        "enabled": True,
        "window_title_keywords": ["TestWool"],
        "window_process_names": ["TestWool.exe"],
        "reuse_existing_window": True,
        "steps": [{"name": "核验今日已领", "action": "wait_template", "target_text": ["今日已领"]}],
    }
    with patch.object(ffr, "_load_flow_config", return_value=cfg), \
            patch.object(ffr, "_clear_parked_failsafe_cursor", lambda _l: None), \
            patch.object(ffr, "_resolve_exe_path", return_value="C:/fake/test.exe"), \
            patch.object(ffr, "_find_window_by_filters", return_value=(1234, 4321)), \
            patch.object(ffr, "_uipi_block_reason", return_value=""), \
            patch.object(ffr, "_focus_window", lambda _h: None), \
            patch.object(ffr, "_resolve_start_guard", return_value=(0, {0})), \
            patch.object(ffr, "_collect_failure_evidence") as mock_ev:
        ok, msg = ffr.run_flow(LOGGER, "TELEAGENT")
    check("终验步被跳过 → 运行期守卫判失败", ok is False, msg)
    check("提示指向强制结束成败判定", "强制结束成败判定" in msg, msg)
    check("触发失败取证", mock_ev.call_count == 1, mock_ev.call_count)


def _run_codearts(ocr_seq, wait_seq):
    clicks = []
    hovers = []
    ocr_iter = iter(ocr_seq)
    last_ocr = []

    def fake_ocr(_logger, _hwnd):
        nonlocal last_ocr
        try:
            last_ocr = next(ocr_iter)
        except StopIteration:
            pass
        return last_ocr

    wait_iter = iter(wait_seq)

    def fake_wait(_logger, _hwnd, judge, _timeout, _interval, stop_check=None):
        try:
            return next(wait_iter)
        except StopIteration:
            return judge(fake_ocr(_logger, _hwnd))

    with patch.object(cclaim, "_window_rect", lambda _h: RECT), \
            patch.object(cclaim, "_ensure_visible", lambda _h: (True, "")), \
            patch.object(cclaim, "_locate_avatar", lambda *a, **k: (1100, 70)), \
            patch.object(cclaim, "_ocr", side_effect=fake_ocr), \
            patch.object(cclaim, "_wait_for", side_effect=fake_wait), \
            patch.object(cclaim, "_click", lambda h, lx, ly: clicks.append((lx, ly))), \
            patch.object(cclaim, "_hover", lambda h, lx, ly, duration=0.2: hovers.append((lx, ly))), \
            patch.object(cclaim, "_sleep", lambda *a, **k: True):
        return cclaim.claim_daily(LOGGER, 1234, timeout_sec=30), clicks, hovers


def test_codearts_mandatory_verdict():
    print("[3] codearts_claim 强制核验：浮层未弹/收起假成功全部封堵")
    # 2026-12-14 起面板判定需 ≥2 个面板独有文案在场（防侧栏会话标题「活动福利…」
    # 被当成面板行），模拟帧补上「码道控制台 / 我的已用积分」上下文块。
    panel = [_blk("码道控制台", 0.85, 0.35), _blk("我的已用积分：0/4,500", 0.85, 0.10)]

    def with_panel(*blocks):
        return list(blocks) + panel

    # 1) 悬停后浮层未弹出，且面板没有「待领取」→ 旧口径假成功，现在必须失败
    (ok, msg), clicks, _ = _run_codearts(
        [with_panel(_blk("活动福利", 0.85, 0.25)), with_panel(_blk("活动福利", 0.85, 0.25))],
        [None],
    )
    check("浮层未弹出且无待领取 → 强制判失败（不再假定今日已领）", ok is False, (ok, msg))
    check("未弹出浮层时不点领取", clicks == [], clicks)

    # 2) 点击后：浮层标签仍在，但 OCR 漏读「每日领取」→ 不能误判收起！
    btn = _blk("每日领取", 0.75, 0.45, box=[700, 350, 780, 375])
    # 令 verify_judge 用真实 judge 评估：有「每日签到领50积分」但无按钮无已领 → verify_judge 应返回 None → 超时判失败
    def _wait_via_judge(_logger, _hwnd, judge, _t, _iv, stop_check=None):
        return judge(_blk_list)

    _blk_list = [_blk("每日签到领50积分", 0.70, 0.45)]
    with patch.object(cclaim, "_window_rect", lambda _h: RECT), \
            patch.object(cclaim, "_ensure_visible", lambda _h: (True, "")), \
            patch.object(cclaim, "_locate_avatar", lambda *a, **k: (1100, 70)), \
            patch.object(cclaim, "_ocr", return_value=with_panel(_blk("活动福利", 0.85, 0.25), btn)), \
            patch.object(cclaim, "_wait_for", side_effect=[((900, 410), btn), _wait_via_judge(None, 1, lambda r: (
                "claimed" if cclaim.popup_state(r) == "claimed"
                else ("closed" if cclaim.popup_state(r) == "absent" and cclaim.find_block(r, cclaim.POPUP_LABEL_TEXT) is None else None)
            ), 1, 1)]), \
            patch.object(cclaim, "_click", lambda *a, **k: None), \
            patch.object(cclaim, "_hover", lambda *a, **k: None), \
            patch.object(cclaim, "_sleep", lambda *a, **k: True):
        pass
    # 直接测试：点击后 verify 返回 "closed" → 重悬停复核仍是可领态 → 失败！
    (ok2, msg2), _c2, hovers2 = _run_codearts(
        [with_panel(_blk("活动福利", 0.85, 0.25)), [btn]],
        [((900, 410), btn), "closed", ((900, 410), btn)],
    )
    check("点击后浮层收起 + 重悬停仍见「每日领取」→ 判失败（防假收起）", ok2 is False and "未生效" in msg2, (ok2, msg2))
    check("触发了重悬停动作", len(hovers2) >= 4, len(hovers2))

    # 3) 点击后浮层收起 + 重悬停无浮层 → 判失败
    (ok3, msg3), _c3, _h3 = _run_codearts(
        [with_panel(_blk("活动福利", 0.85, 0.25)), [btn]],
        [((900, 410), btn), "closed", None],
    )
    check("点击后浮层收起 + 重悬停未出浮层 → 判失败", ok3 is False, (ok3, msg3))

    # 4) 点击后浮层收起 + 重悬停见「claimed」→ 判成功
    (ok4, msg4), _c4, _h4 = _run_codearts(
        [with_panel(_blk("活动福利", 0.85, 0.25)), [btn]],
        [((900, 410), btn), "closed", ("claimed", None)],
    )
    check("点击后浮层收起 + 重悬停见已领态 → 判成功", ok4 is True, (ok4, msg4))

    # 5) 点击后直接见「claimed」→ 判成功（不需重悬停）
    (ok5, msg5), _c5, hovers5 = _run_codearts(
        [with_panel(_blk("活动福利", 0.85, 0.25)), [btn]],
        [((900, 410), btn), "claimed"],
    )
    check("点击后直接见已领态 → 判成功", ok5 is True, (ok5, msg5))


def test_astudio_phase3_and_timeout():
    print("[4] astudio_claim 强制核验：锚点在场防误判收起 + 连续两帧确认")
    btn = _blk("领取", 0.15, 0.88, box=[150, 680, 210, 725])
    misread_anchor = [_blk("限时每日福利", 0.08, 0.85), _blk("今日可领100积分", 0.08, 0.88), _blk("灾取", 0.15, 0.88)]
    empty_ui = [_blk("AStudio", 0.5, 0.3), _blk("新建任务", 0.08, 0.2)]

    # 1) 卡片在但按钮被误读成「灾取」：verify_judge 绝不判 closed
    def run_verify_frames(frames):
        seq = list(frames)

        def fake_wait(_logger, _hwnd, _rect, judge, _timeout, _interval, stop_check=None):
            if judge.__name__ == "card_judge":
                return ("claimable", btn)
            for fr in seq:
                res = judge(fr)
                if res is not None:
                    return res
            return None

        with patch.object(aclaim, "_window_rect", lambda _h: RECT), \
                patch.object(aclaim, "_ensure_visible", lambda _h: (True, "")), \
                patch.object(aclaim, "_ocr", return_value=misread_anchor), \
                patch.object(aclaim, "_click", lambda *a, **k: None), \
                patch.object(aclaim, "_wait_for", side_effect=fake_wait):
            return aclaim.claim_daily(LOGGER, 1234)

    ok1, msg1 = run_verify_frames([misread_anchor, misread_anchor, misread_anchor])
    check("点击后卡片锚点仍在 + 按钮读成「灾取」→ 判失败（不假成功）", ok1 is False, (ok1, msg1))

    ok2, msg2 = run_verify_frames([empty_ui, misread_anchor])
    check("单帧偶发漏读卡片后恢复可见 → 不误判收起，判失败", ok2 is False, (ok2, msg2))

    ok3, msg3 = run_verify_frames([empty_ui, empty_ui])
    check("连续两帧确认卡片收起（且窗内有正常 UI）→ 判成功", ok3 is True and "收起" in msg3, (ok3, msg3))


def test_raccoon_processing_and_absent():
    print("[5] raccoon_claim 强制核验：处理中不秒过 + 卡片缺席不假成功")
    claim_card = [
        _blk("今日积分待领取", 0.08, 0.65),
        _blk("今日24:00前领取·领取后可用7天", 0.08, 0.70),
        _blk("领取积分", 0.08, 0.76),
    ]
    processing_card = [_blk("今日积分待领取", 0.08, 0.65), _blk("积分领取处理中，请稍后重试", 0.08, 0.76)]
    success_card = [_blk("积分已到账", 0.08, 0.65), _blk("我知道了", 0.08, 0.76)]

    def run_seq(frames):
        idx = {"i": 0}

        def fake_ocr(_l, _h):
            pos = min(idx["i"], len(frames) - 1)
            idx["i"] += 1
            return frames[pos]

        with patch.object(rclaim, "_window_rect", lambda _h: RECT), \
                patch.object(rclaim, "_ensure_visible", lambda _h: (True, "")), \
                patch.object(rclaim, "_ocr", side_effect=fake_ocr), \
                patch.object(rclaim, "_click", lambda *a, **k: None), \
                patch.object(rclaim, "POLL_INTERVAL_SEC", 0.005), \
                patch.object(rclaim, "VERIFY_WAIT_SEC", 0.05):
            return rclaim.claim_daily(LOGGER, 1234, timeout_sec=30, card_wait_sec=0.05, manual_verify_wait_sec=0.02)

    # 1) 先「处理中」后「积分已到账」→ 继续等直到成功
    ok1, msg1 = run_seq([claim_card, claim_card, processing_card, success_card])
    check("先出现「处理中」后出现「积分已到账」→ 等待终态后成功", ok1 is True and "到账" in msg1, (ok1, msg1))

    # 2) 一直停在「处理中」→ 判失败，不再 3 秒秒过
    ok2, msg2 = run_seq([claim_card, claim_card, processing_card])
    check("一直停在「处理中」未见到账 → 强制判失败", ok2 is False and "处理中" in msg2, (ok2, msg2))

    # 3) Phase 0 就只看到「处理中」且最终没到账 → 判失败
    ok3, msg3 = run_seq([processing_card])
    check("开局就「处理中」且无到账/已领 → 强制判失败", ok3 is False, (ok3, msg3))


def test_session_progress_and_collection_guards():
    print("[6] 会话/账本/集合层防线")
    # 1) wool_app_session：打开即入账型流程跨天复用实例拒判成功；
    #    DOUBAOWORK 已有前置签到核验步，跨天复用只记账不关闭、不判失败；
    #    stop_check 中断停留判失败。
    with patch.object(was, "_created_before_today", return_value=True):
        ok, msg = was.open_close_app_once(
            LOGGER, "RACCOON", hwnd=1234, pid=4321, reused_window=True
        )
    check("跨天未重启的复用实例 → 强制失败且不关进程", ok is False and "跨天未重启" in msg, (ok, msg))
    with patch.object(was, "_created_before_today", return_value=True):
        ok, msg = was.open_close_app_once(
            LOGGER, "DOUBAOWORK", hwnd=1234, pid=4321, reused_window=True
        )
    check("DOUBAOWORK 已有签到核验步：跨天复用实例只记账不关闭、不判失败",
          ok is True and "无需打开" in msg, (ok, msg))

    with patch.object(was, "_pid_is_self_ancestor", return_value=False), \
            patch.object(was, "_process_started_before", return_value=False), \
            patch.object(was, "_process_age_sec", return_value=1.0), \
            patch.object(was, "_sleep_watch", return_value=True):
        ok_stop, msg_stop = was.open_close_app_once(
            LOGGER, "DOUBAOWORK", hwnd=1234, pid=4321, reused_window=False,
            stop_check=lambda: True,
        )
    check("停留期间收到 stop_check → 返回失败（不假装停留完成）", ok_stop is False and "停止" in msg_stop, (ok_stop, msg_stop))

    # 2) wool_progress.record 覆盖状态时清掉旧消息
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "wool_daily_state.json"
        wp.record({"MINIMAX": wp.STATUS_STOPPED}, path=p, messages={"MINIMAX": "用户停止，未执行"})
        st = wp.record({"MINIMAX": wp.STATUS_OK}, path=p)
        entry = (st.get("flows") or {}).get("MINIMAX") or {}
        check("账本转 ok 时清掉残留的停止/失败 message", "message" not in entry, entry)

        # 3) run_wool_flow_background 不把带停止语缀的假 ok=True 记成 STATUS_OK
        with patch.object(btr, "_start_ocr_warmup", return_value=None), \
                patch.object(btr, "run_flow", return_value=(True, "[MINIMAX] 用户已请求停止")), \
                patch("game_auto.runtime.foreground_flow_runner._load_flow_config", return_value={"enabled": True}), \
                patch.object(btr, "_close_wool_flow", return_value=False), \
                patch.dict(os.environ, {"GAMEAUTO_WOOL_STATE_PATH": ""}), \
                patch.object(wp, "STATE_PATH", p):
            ok_bg, msg_bg = btr.run_wool_flow_background(LOGGER, ["MINIMAX"])
        check("集合层拦截带停止语缀的 ok=True → 不记 ok、整批失败",
              ok_bg is False and wp.statuses(path=p).get("MINIMAX") == wp.STATUS_STOPPED,
              (ok_bg, msg_bg, wp.statuses(path=p)))


def main():
    test_schema_mandatory_verdict()
    test_run_flow_runtime_guard()
    test_codearts_mandatory_verdict()
    test_astudio_phase3_and_timeout()
    test_raccoon_processing_and_absent()
    test_session_progress_and_collection_guards()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
