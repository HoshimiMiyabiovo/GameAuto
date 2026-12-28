"""白荆回廊「每日领取邮件」回归测试（2026-12-27）。

纯 mock，不连游戏。覆盖：
  1. 入口模板资产：锚在 TEMPLATES_DIR、95x44、无红点像素（红点有无/数字变化均可匹配）
  2. _scan_mail_state 状态矩阵：
     - 待签收帧（列表「待签收」+ 右侧精确「签收」按钮）→ pending=True + 两个按钮定位正确
     - 已签收帧（#456 形态：已签收/删除）→ pending=False, signed=True，不误认「签收」
     - 只有「已签收」不判邮件面板；低置信度「待签收」不采信；「签收」不反向命中「全部签收」
  3. _open_mail_panel：
     - 模板命中 → 上移回图标中心（20px）→ 确认邮件面板 → True
     - 模板未命中 → 比例兜底 (0.095,0.047) → True
     - 始终未进邮件面板 → 重试 2 次后 False
  4. _wait_mail_claimed：
     - 奖励浮层「点击屏幕继续」→ 消掉后再复核 → claimed
     - 超时仍待签收 → still_pending；回到主界面 → panel_closed
  5. claim_daily_mail：
     - 待签收 → 点「全部签收」→ success/claimed + 收尾回主界面
     - 「全部签收」漏识但有「签收」→ 点签收 → success
     - 待签收但两个按钮都没识别 → 拒绝盲点 failed + 落取证 + 零点击
     - 已签收态 → 不点击领取按钮 → already
     - 两轮重试（第一轮仍待签收，第二轮成功）；两轮仍待签收 → failed + 取证
     - 打不开邮件面板 / 未回主界面 / 用户停止
  6. run_baijing_daily_vision_flow 接线：free_pull → mail，落 daily_mail 与 extra.mail_claim
"""

import logging
import sys
from contextlib import contextmanager, suppress
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.settings.paths import TEMPLATES_DIR  # noqa: E402

import game_auto.runtime.baijing_common as bcommon  # noqa: E402
import game_auto.runtime.baijing_daily as bdaily  # noqa: E402
import game_auto.runtime.baijing_mail as bmail  # noqa: E402

LOG = logging.getLogger("test_baijing_mail")
FAILURES = []
WIN = (0, 0, 1919, 1079)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class _FakeClock:
    def __init__(self, step=1.0):
        self.t = 0.0
        self.step = step

    def time(self):
        cur = self.t
        self.t += self.step
        return cur

    def sleep(self, _s):
        pass


@contextmanager
def _fake_window():
    """让 _pick_result/_abs_region 与入口定位都拿到 1919x1079 窗口区域。"""
    with (
        mock.patch.object(bcommon, "_window_region", return_value=WIN),
        mock.patch.object(bmail, "_window_region", return_value=WIN),
    ):
        yield


def _txt(text, xy, conf=0.95):
    return {"text": text, "center": xy, "confidence": conf}


def _pending_frame():
    """待签收实帧（脱敏）：[待签收]通知 + 清理已读/全部签收/包裹内容物 + 右侧签收。"""
    return [
        _txt("1/300", (200, 195)),
        _txt("[待签收]12月24日更新结束通知", (450, 270)),
        _txt("3天11小时后过期", (450, 315)),
        _txt("尊敬的测试员：", (830, 350)),
        _txt("清理已读", (254, 830)),
        _txt("全部签收", (542, 830)),
        _txt("包裹内容物", (800, 730)),
        _txt("签收", (1651, 818)),
        _txt("100000001", (1660, 1068)),
    ]


def _claimed_frame():
    """已签收实帧（#456 形态）：已签收/删除，无待签收/签收按钮。"""
    return [
        _txt("1/300", (200, 195)),
        _txt("12月24日更新结束通知", (450, 270)),
        _txt("已签收", (1700, 300)),
        _txt("清理已读", (220, 830)),
        _txt("全部签收", (520, 830)),
        _txt("包裹内容物", (800, 750)),
        _txt("删除", (1620, 830)),
    ]


def _pending_no_claim_all():
    return [r for r in _pending_frame() if r["text"] != "全部签收"]


def _pending_no_buttons():
    return [r for r in _pending_frame() if r["text"] not in ("全部签收", "签收")]


# ── 1. 入口模板资产 ────────────────────────────────────────────────
def test_entry_template_asset():
    print("[1] 入口模板资产：避开红点、锚在 TEMPLATES_DIR")
    tpl = Path(bmail.MAIL_ENTRY_TEMPLATE)
    check("模板存在且位于 TEMPLATES_DIR", tpl.is_file() and tpl.parent == TEMPLATES_DIR, tpl)
    img = Image.open(tpl).convert("RGB")
    arr = np.asarray(img)
    red = ((arr[:, :, 0] > 150) & (arr[:, :, 1] < 120) & (arr[:, :, 2] < 100)).sum()
    check("模板尺寸 95x44（图标下半区）", img.size == (95, 44), img.size)
    check("模板无红点像素（红点有无/数字变化均可匹配）", int(red) == 0, int(red))


# ── 2. 邮件面板状态矩阵 ────────────────────────────────────────────
def test_scan_mail_state_matrix():
    print("[2] 邮件面板状态矩阵（待签收/已签收/反向子串/低置信度）")
    with _fake_window():
        st = bmail._scan_mail_state(LOG, 123, _pending_frame())
    check(
        "待签收帧：panel_hit + pending=True + signed=False",
        st["panel_hit"] is not None and st["pending"] is True and st["signed"] is False,
        st,
    )
    check(
        "「全部签收」按钮定位 (542,830)",
        st["claim_all"] is not None and tuple(st["claim_all"]["center"]) == (542, 830),
        st.get("claim_all"),
    )
    check(
        "右侧「签收」按钮定位 (1651,818)",
        st["sign_btn"] is not None and tuple(st["sign_btn"]["center"]) == (1651, 818),
        st.get("sign_btn"),
    )

    with _fake_window():
        st2 = bmail._scan_mail_state(LOG, 123, _claimed_frame())
    check(
        "已签收帧：panel_hit + pending=False + signed=True",
        st2["panel_hit"] is not None and st2["pending"] is False and st2["signed"] is True,
        st2,
    )
    check("已签收帧不误认「签收」按钮", st2["sign_btn"] is None, st2.get("sign_btn"))
    check(
        "已签收帧识别「删除」按钮 (1620,830)",
        st2["delete_btn"] is not None and tuple(st2["delete_btn"]["center"]) == (1620, 830),
        st2.get("delete_btn"),
    )

    with _fake_window():
        st3 = bmail._scan_mail_state(LOG, 123, [_txt("已签收", (1700, 300))])
    check("页面判定铁律：只有「已签收」不判邮件面板", st3["panel_hit"] is None, st3)

    with _fake_window():
        low = [r for r in _pending_no_buttons() if "待签收" not in r["text"]]
        low.append(_txt("[待签收]通知", (450, 270), conf=0.30))
        st4 = bmail._scan_mail_state(LOG, 123, low)
    check("低置信度「待签收」不触发 pending", st4["pending"] is False, st4)

    with _fake_window():
        trap = [r for r in _claimed_frame() if r["text"] != "全部签收"]
        trap.append(_txt("签收", (542, 830)))
        st5 = bmail._scan_mail_state(LOG, 123, trap)
    check(
        "区域内的「签收」不反向命中「全部签收」",
        st5["claim_all"] is None,
        st5.get("claim_all"),
    )

    with _fake_window():
        crossed = _pending_frame()
        crossed.append(_txt("签收", (542, 830)))   # 签收出现在「全部签收」区，也不得当成签收按钮
        st6 = bmail._scan_mail_state(LOG, 123, crossed)
    check(
        "签收按钮只认右侧按钮区 (1651,818)",
        st6["sign_btn"] is not None and tuple(st6["sign_btn"]["center"]) == (1651, 818),
        st6.get("sign_btn"),
    )


# ── 3. 打开邮件面板 ────────────────────────────────────────────────
def test_open_mail_panel():
    print("[3] _open_mail_panel：模板上移点击/比例兜底/失败重试")
    clicks = []

    with (
        _fake_window(),
        mock.patch.object(bmail, "time", _FakeClock()),
        mock.patch.object(bmail, "_sleep", return_value=True),
        mock.patch.object(bmail, "_ensure_window", return_value=123),
        mock.patch.object(bmail, "_focus_game_window"),
        mock.patch.object(bmail, "_dismiss_overlay", return_value=False),
        mock.patch.object(bmail, "_template_center", return_value=(187, 69)) as m_tpl,
        mock.patch.object(bmail, "_pyautogui_click_guarded", side_effect=lambda x, y: clicks.append((x, y))),
        mock.patch.object(bmail, "_scene_results", return_value=_pending_frame()),
    ):
        ok = bmail._open_mail_panel(LOG, 123)
    check("模板命中后进入邮件面板返回 True", ok is True, ok)
    check("模板命中后上移 20px 点到图标中心 (187,49)", clicks == [(187, 49)], clicks)
    check("模板在入口区域匹配", m_tpl.call_args.kwargs.get("frac_region") == bmail.MAIL_ENTRY_REGION, m_tpl.call_args)

    fallbacks = []
    clicks2 = []
    with (
        _fake_window(),
        mock.patch.object(bmail, "time", _FakeClock()),
        mock.patch.object(bmail, "_sleep", return_value=True),
        mock.patch.object(bmail, "_ensure_window", return_value=123),
        mock.patch.object(bmail, "_focus_game_window"),
        mock.patch.object(bmail, "_dismiss_overlay", return_value=False),
        mock.patch.object(bmail, "_template_center", return_value=None),
        mock.patch.object(
            bmail,
            "_click_ratio",
            side_effect=lambda _l, _h, ratio, label="": fallbacks.append((ratio, label)) or clicks2.append(ratio),
        ),
        mock.patch.object(bmail, "_pyautogui_click_guarded"),
        mock.patch.object(bmail, "_scene_results", return_value=_claimed_frame()),
    ):
        ok2 = bmail._open_mail_panel(LOG, 123)
    check("模板未命中时比例兜底也能进面板", ok2 is True, ok2)
    check(
        "比例兜底用既有的 (0.095,0.047)",
        len(fallbacks) == 1 and fallbacks[0][0] == (0.095, 0.047),
        fallbacks,
    )

    clicks3 = []
    with (
        _fake_window(),
        mock.patch.object(bmail, "time", _FakeClock()),
        mock.patch.object(bmail, "_sleep", return_value=True),
        mock.patch.object(bmail, "_ensure_window", return_value=123),
        mock.patch.object(bmail, "_focus_game_window"),
        mock.patch.object(bmail, "_dismiss_overlay", return_value=False),
        mock.patch.object(bmail, "_template_center", return_value=None),
        mock.patch.object(
            bmail,
            "_click_ratio",
            side_effect=lambda _l, _h, ratio, label="": clicks3.append(ratio),
        ),
        mock.patch.object(bmail, "_pyautogui_click_guarded"),
        mock.patch.object(bmail, "_scene_results", return_value=[]),
    ):
        ok3 = bmail._open_mail_panel(LOG, 123)
    check("始终未进邮件面板返回 False", ok3 is False, ok3)
    check("入口点击最多重试 2 次", len(clicks3) == 2, clicks3)


# ── 4. 签收后落定等待 ──────────────────────────────────────────────
def test_wait_mail_claimed():
    print("[4] _wait_mail_claimed：奖励浮层/超时/回主界面")
    clicks = []
    frames = iter([
        [_txt("点击屏幕继续", (960, 980)), _txt("新物品已存入S.E.E.D.仓库", (960, 930))],
        _claimed_frame(),
    ])
    with (
        _fake_window(),
        mock.patch.object(bmail, "time", _FakeClock()),
        mock.patch.object(bmail, "_sleep", return_value=True),
        mock.patch.object(bmail, "_ensure_window", return_value=123),
        mock.patch.object(bmail, "_scene_results", side_effect=lambda _l, _h: next(frames)),
        mock.patch.object(bmail, "_pyautogui_click_guarded", side_effect=lambda x, y: clicks.append((x, y))),
        mock.patch.object(bmail, "_dismiss_overlay", return_value=False),
        mock.patch.object(bmail, "detect_baijing_main_ui", return_value=(False, {})),
    ):
        outcome, frame = bmail._wait_mail_claimed(LOG, 123, timeout=10.0)
    check("先点「点击屏幕继续」再复核为 claimed", outcome == "claimed" and len(frame) > 0, (outcome, len(frame)))
    check("点击的是奖励提示中心 (960,980)", clicks == [(960, 980)], clicks)

    with (
        _fake_window(),
        mock.patch.object(bmail, "time", _FakeClock()),
        mock.patch.object(bmail, "_sleep", return_value=True),
        mock.patch.object(bmail, "_ensure_window", return_value=123),
        mock.patch.object(bmail, "_scene_results", return_value=_pending_frame()),
        mock.patch.object(bmail, "_pyautogui_click_guarded"),
        mock.patch.object(bmail, "_dismiss_overlay", return_value=False),
        mock.patch.object(bmail, "detect_baijing_main_ui", return_value=(False, {})),
    ):
        outcome2, _ = bmail._wait_mail_claimed(LOG, 123, timeout=5.0)
    check("超时仍待签收返回 still_pending", outcome2 == "still_pending", outcome2)

    with (
        _fake_window(),
        mock.patch.object(bmail, "time", _FakeClock()),
        mock.patch.object(bmail, "_sleep", return_value=True),
        mock.patch.object(bmail, "_ensure_window", return_value=123),
        mock.patch.object(bmail, "_scene_results", return_value=[]),
        mock.patch.object(bmail, "_pyautogui_click_guarded"),
        mock.patch.object(bmail, "_dismiss_overlay", return_value=False),
        mock.patch.object(bmail, "detect_baijing_main_ui", return_value=(True, {})),
    ):
        outcome3, _ = bmail._wait_mail_claimed(LOG, 123, timeout=5.0)
    check("点击后回到主界面返回 panel_closed", outcome3 == "panel_closed", outcome3)

    # 弹窗半透明时底层「清理已读/全部签收」仍可读：必须先点「确认」而不是误判已签收
    confirm_clicks = []
    frames_confirm = iter([
        [
            _txt("确认", (960, 700)),
            _txt("清理已读", (254, 830)),
            _txt("全部签收", (542, 830)),
        ],
        _claimed_frame(),
    ])
    with (
        _fake_window(),
        mock.patch.object(bmail, "time", _FakeClock()),
        mock.patch.object(bmail, "_sleep", return_value=True),
        mock.patch.object(bmail, "_ensure_window", return_value=123),
        mock.patch.object(bmail, "_scene_results", side_effect=lambda _l, _h: next(frames_confirm)),
        mock.patch.object(
            bmail,
            "_pyautogui_click_guarded",
            side_effect=lambda x, y: confirm_clicks.append((x, y)),
        ),
        mock.patch.object(bmail, "_dismiss_overlay", return_value=False),
        mock.patch.object(bmail, "detect_baijing_main_ui", return_value=(False, {})),
    ):
        outcome4, _ = bmail._wait_mail_claimed(LOG, 123, timeout=10.0)
    check(
        "确认弹窗优先于底层邮件面板（先点确认再复核）",
        outcome4 == "claimed" and confirm_clicks == [(960, 700)],
        (outcome4, confirm_clicks),
    )


# ── 5. claim_daily_mail 主链路与边界 ──────────────────────────────
def _run_claim(
    *,
    initial_frame=None,
    wait_result=("claimed", None),
    open_ok=True,
    ensure_main=(True, True),
    stop_at_start=False,
    sleep_ok=True,
):
    clicks = []
    failures = []
    ensure_calls = []
    ensure_iter = iter(ensure_main)
    last_ensure = ensure_main[-1] if ensure_main else True
    wait_calls = []

    def fake_ensure(_l, _h, stop_check=None):
        nonlocal last_ensure
        ensure_calls.append(True)
        with suppress(StopIteration):
            last_ensure = next(ensure_iter)
        return last_ensure

    def fake_wait(_l, _h, stop_check=None, timeout=8.0):
        wait_calls.append(timeout)
        out = wait_result
        if out[0] == "still_pending" and initial_frame is not None:
            return out[0], initial_frame
        return out

    with (
        _fake_window(),
        mock.patch.object(bmail, "_ensure_window", return_value=123),
        mock.patch.object(bmail, "_ensure_main_ui", side_effect=fake_ensure),
        mock.patch.object(bmail, "_open_mail_panel", return_value=open_ok),
        mock.patch.object(bmail, "_capture_daily_list_snapshot"),
        mock.patch.object(bmail, "_scene_results", side_effect=lambda _l, _h: initial_frame or _pending_frame()),
        mock.patch.object(bmail, "_sleep", return_value=sleep_ok),
        mock.patch.object(bmail, "_pyautogui_click_guarded", side_effect=lambda x, y: clicks.append((x, y))),
        mock.patch.object(bmail, "_wait_mail_claimed", side_effect=fake_wait),
        mock.patch.object(
            bmail,
            "_record_step_failure",
            side_effect=lambda _l, _h, step, detail, **kw: failures.append((step, detail, kw)),
        ),
    ):
        res = bmail.claim_daily_mail(LOG, 123, stop_check=(lambda: True) if stop_at_start else None)
    return res, clicks, failures, ensure_calls, wait_calls


def test_claim_daily_mail_paths():
    print("[5] claim_daily_mail：全部签收/签收兜底/拒绝盲点/已签收/重试/异常")
    res, clicks, failures, ensures, _ = _run_claim(
        initial_frame=_pending_frame(), wait_result=("claimed", _claimed_frame())
    )
    check("待签收 → 点「全部签收」→ success/claimed", res["status"] == "success" and res["claimed"] is True, res)
    check("点击坐标来自 OCR 的 (542,830)", clicks == [(542, 830)], clicks)
    check("无失败取证", failures == [], failures)
    check("收尾回主界面（调用 _ensure_main_ui 两次：开始+结束）", len(ensures) == 2 and res["returned_main"] is True, (ensures, res))

    res2, clicks2, failures2, _, _ = _run_claim(
        initial_frame=_pending_no_claim_all(), wait_result=("claimed", _claimed_frame())
    )
    check("「全部签收」漏识但有「签收」→ 点右侧签收 → success", res2["status"] == "success" and clicks2 == [(1651, 818)], (res2, clicks2))
    check("签收兜底无失败取证", failures2 == [], failures2)

    res3, clicks3, failures3, _, _ = _run_claim(
        initial_frame=_pending_no_buttons(), wait_result=("claimed", _claimed_frame())
    )
    check("有待签收但两个按钮都没识别 → failed", res3["status"] == "failed", res3)
    check("拒绝盲点：零点击", clicks3 == [], clicks3)
    check("落结构化取证且带当帧 OCR", len(failures3) == 1 and failures3[0][2].get("ocr_results"), failures3)
    check("失败后仍收尾回主界面", res3["returned_main"] is True, res3)

    res4, clicks4, failures4, _, _ = _run_claim(initial_frame=_claimed_frame())
    check("已签收态 → already 且 claimed=False", res4["status"] == "already" and res4["claimed"] is False, res4)
    check("已签收态零领取点击", clicks4 == [], clicks4)
    check("已签收态不落失败取证", failures4 == [], failures4)

    wait_seq = iter([("still_pending", _pending_frame()), ("claimed", _claimed_frame())])
    clicks5 = []
    with (
        _fake_window(),
        mock.patch.object(bmail, "_ensure_window", return_value=123),
        mock.patch.object(bmail, "_ensure_main_ui", return_value=True),
        mock.patch.object(bmail, "_open_mail_panel", return_value=True),
        mock.patch.object(bmail, "_capture_daily_list_snapshot"),
        mock.patch.object(bmail, "_scene_results", return_value=_pending_frame()),
        mock.patch.object(bmail, "_sleep", return_value=True),
        mock.patch.object(bmail, "_pyautogui_click_guarded", side_effect=lambda x, y: clicks5.append((x, y))),
        mock.patch.object(bmail, "_wait_mail_claimed", side_effect=lambda *a, **k: next(wait_seq)),
        mock.patch.object(bmail, "_record_step_failure") as m_fail5,
    ):
        res5 = bmail.claim_daily_mail(LOG, 123)
    check("两轮：第一轮仍待签收，第二轮签收 → success", res5["status"] == "success" and res5["claimed"] is True, res5)
    check("两轮共点两次「全部签收」", clicks5 == [(542, 830), (542, 830)], clicks5)
    check("两轮成功无失败取证", not m_fail5.called, m_fail5.called)

    res6, clicks6, failures6, _, _ = _run_claim(
        initial_frame=_pending_frame(), wait_result=("still_pending", _pending_frame())
    )
    check("两轮后仍待签收 → failed", res6["status"] == "failed" and res6["claimed"] is False, res6)
    check("两轮最多点两次，不无限重试", clicks6 == [(542, 830), (542, 830)], clicks6)
    check("两轮失败落取证一次", len(failures6) == 1, failures6)

    res7, _, failures7, _, _ = _run_claim(initial_frame=_pending_frame(), open_ok=False)
    check("打不开邮件面板 → failed", res7["status"] == "failed", res7)
    check("打不开邮件面板落取证", len(failures7) == 1, failures7)

    res8, clicks8, failures8, _, _ = _run_claim(initial_frame=_pending_frame(), ensure_main=(False, False))
    check("开头未回主界面 → skipped", res8["status"] == "skipped" and clicks8 == [], (res8, clicks8))
    check("开头未回主界面不落失败取证", failures8 == [], failures8)

    res9, clicks9, failures9, _, _ = _run_claim(initial_frame=_pending_frame(), stop_at_start=True)
    check(
        "用户停止 → skipped/用户停止，零动作",
        res9["status"] == "skipped" and res9["detail"] == "用户停止" and clicks9 == [],
        (res9, clicks9),
    )
    check("用户停止不落失败取证", failures9 == [], failures9)

    res10, clicks10, failures10, _, _ = _run_claim(
        initial_frame=_pending_frame(), wait_result=("panel_closed", _pending_frame())
    )
    check(
        "点击后邮件面板自动关闭 → success",
        res10["status"] == "success" and res10["claimed"] is True and clicks10 == [(542, 830)],
        (res10, clicks10),
    )
    check("面板自动关闭不落失败取证", failures10 == [], failures10)

    res11, clicks11, failures11, _, _ = _run_claim(
        initial_frame=[_txt("点击屏幕继续", (960, 980))]
    )
    check("进页后两帧都认不出邮件面板 → failed（不误报 already）", res11["status"] == "failed", res11)
    check("面板未确认时零点击并落取证", clicks11 == [] and len(failures11) == 1, (clicks11, failures11))


# ── 6. run_baijing_daily_vision_flow 接线 ─────────────────────────
def test_daily_flow_wiring():
    print("[6] run_baijing_daily_vision_flow 接线（free_pull → mail）")
    order = []
    recorded = {}

    def fake_record(_logger, task_key, name, status, message, extra=None):
        recorded[task_key] = {"name": name, "status": status, "message": message, "extra": extra}

    summary = {
        "claim_all": 1, "claim": 0, "goto_seen": 0, "rounds": 1,
        "scanned": 1, "tasks_total": 1, "done": 1,
        "activity_earned": 100, "activity_max": 100, "activity_catalog": 100,
        "activity_total": 100, "activity_source": "game_panel",
        "states": {"login": {"done": True}},
    }
    push_res = {"status": "already", "pulled": False, "detail": "ok"}
    mail_res = {"status": "success", "claimed": True, "detail": "已点击「全部签收」领取邮件", "returned_main": True}

    with (
        mock.patch.object(bdaily, "_sleep", return_value=True),
        mock.patch.object(bdaily, "_ensure_window", return_value=123),
        mock.patch.object(bdaily, "_focus_game_window"),
        mock.patch.object(bdaily, "detect_baijing_main_ui", return_value=(True, "ok")),
        mock.patch.object(bdaily, "open_daily_task_list", return_value=True),
        mock.patch.object(bdaily, "process_task_list", return_value=summary),
        mock.patch.object(bdaily, "_claim_weekly_rewards", return_value=True),
        mock.patch.object(bdaily, "_claim_leaf_vein_rewards", return_value=True),
        mock.patch.object(bdaily, "close_task_list", return_value=True),
        mock.patch.object(bdaily, "claim_club_daily_reward", return_value={"status": "already", "detail": "ok"}),
        mock.patch.object(
            bdaily,
            "buy_daily_free_gift_pack",
            side_effect=lambda *a, **k: order.append("gift")
            or {"status": "already", "purchased": False, "detail": "ok", "attempts": 0},
        ),
        mock.patch.object(
            bdaily,
            "run_baijing_free_pull",
            side_effect=lambda *a, **k: order.append("free_pull") or dict(push_res),
        ),
        mock.patch.object(
            bdaily,
            "claim_daily_mail",
            side_effect=lambda *a, **k: order.append("mail") or dict(mail_res),
        ),
        mock.patch.object(bdaily, "_record_baijing_task", side_effect=fake_record),
        mock.patch.object(bdaily, "_record_step_failure"),
    ):
        ok = bdaily.run_baijing_daily_vision_flow(LOG, 123)
    check("日常流程返回 True", ok is True, ok)
    check("顺序 gift -> free_pull -> mail", order == ["gift", "free_pull", "mail"], order)
    check(
        "落库 daily_mail 任务（名称=领取邮件）",
        recorded.get("daily_mail", {}).get("status") == "success"
        and recorded.get("daily_mail", {}).get("name") == "领取邮件",
        recorded.get("daily_mail"),
    )
    check(
        "daily extra 带 mail_claim",
        (recorded.get("daily", {}).get("extra") or {}).get("mail_claim") == mail_res,
        recorded.get("daily"),
    )


def main():
    test_entry_template_asset()
    test_scan_mail_state_matrix()
    test_open_mail_panel()
    test_wait_mail_claimed()
    test_claim_daily_mail_paths()
    test_daily_flow_wiring()
    if FAILURES:
        print(f"\nFAIL ({len(FAILURES)}): {FAILURES}")
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
