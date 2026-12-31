# -*- coding: utf-8 -*-
"""逆水寒手游 日课看板收尾「100 进度节点」（看板左下日课点进度）。

定位：左下 `日课点进度` 那一排菱形 + 下方数字（20/40/60/80/100）。数字好认、菱形
不好认，所以定位走 OCR 找「100」，再往上提 `PROGRESS_NODE_DY`（实测数字中心与
菱形中心差 0.051×窗高）；OCR 找不到才退回实测比例点 `PROGRESS_100_FALLBACK_FRAC`。
`_claim_progress_100` 点击后只认「出现领奖浮层」为真领到（2026-12-15 收口改严：
没有浮层 = 未到 100 或今日已领，不能把没到 100 的日课当成点成功过）。

未到 100 时点这个节点，游戏弹的是该里程碑奖励的**物品说明**浮层（不是领奖浮层，
2026-12-31 #1132 实帧：`80纹玉(绑) / 货币 / 等级 1 / 可获得80纹玉(绑)，更有机会获得 /
重要江湖传闻。`）；一样判「未领到」，但必须把它点空白/ESC 关掉——不关会盖住看板
中间两张卡与周活跃/探域寻珍区域（#994/#1132 的 board_cards 里 slot1/2 亮度被压到
~11/8，被 <140 兜底误当已领）。

OCR/点击/等待走 `nshm_daily_common`；测试打桩口径：本模块函数都在本模块 patch。
"""

from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

from . import nshm_daily_common as common
from . import nshm_daily_board as board_mod
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG


# ── 日课点进度（左下，100 节点）─────────────────────────────────────────────
PROGRESS_REGION_FRAC = (0.0, 0.84, 0.58, 1.0)
PROGRESS_100_TEXTS = ("100",)
# 文字中心 → 菱形中心：实测差 0.051×窗高（数字在菱形下方）
PROGRESS_NODE_DY = -0.051
PROGRESS_100_FALLBACK_FRAC = (0.4745, 0.8957)
# 未到 100（或今日已领）时点 100 节点，弹的是这块里程碑奖励的**物品说明**浮层而不是
# 领奖浮层——2026-12-31 #1132 实帧：「80纹玉(绑) / 货币 / 等级 1 / 可获得80纹玉(绑)，
# 更有机会获得 / 重要江湖传闻。」。没有「恭喜获得 / 点击空白处关闭界面」，旧
# `_dismiss_popups` 只认那两类词、不认它；浮层不关会盖住看板中间两张卡（拍照/小镇
# 亮度被压到 ~11/8）与周活跃 / 探域寻珍区域，收尾读板只能把被盖黑的卡按亮度 <140
# 误当已领（#994/#1132 的 board_cards 都是这个形状）。
ITEM_DETAIL_TEXTS = ("可获得", "更有机会获得", "重要江湖传闻")
# 关闭物品说明浮层时点空白的比例点：与 `nshm_youli.DEFAULT_BLANK_POINT_FRAC` 同一个点；
# 这里本地写一份，测试替身（`_fake_youli`）不用带这个常量。
ITEM_DETAIL_BLANK_POINT_FRAC = (0.08, 0.50)


def progress_100_point(results: Sequence[Dict], region) -> Optional[Tuple[float, float]]:
    """左下「日课点进度」100 节点的点击点（窗口比例）；认不到返回 None。

    优先 OCR 找「100」再往上提一颗菱形的高度；没有就把候选文字放宽成「含 100」的
    短串（OCR 偶尔把 100 读成 10O / 1OO，短串仍能拦住长数字如 1000）。
    """
    if not region:
        return None
    x0, y0, x1, y1 = PROGRESS_REGION_FRAC
    best = None
    best_x = -1.0
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not text or len(text) > 4:
            continue
        if not any(w in text for w in PROGRESS_100_TEXTS):
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        if cx > best_x:
            best, best_x = (cx, cy), cx
    if best is None:
        return None
    return (best[0], best[1] + PROGRESS_NODE_DY)


def progress_100_blocker(board) -> Optional[str]:
    """点 100 节点前的闸：看板还有未领卡（日课点没到 100）就返回原因，别去点。

    2026-12-31 #1132：五张卡只成了四张（日课点停在 80）还无条件去点 100 节点——未到
    100 时点它弹的是奖励「物品说明」浮层而不是领奖浮层（还盖住看板）。「明明只做了 80
    为什么要去找 100」：点前现读的看板 `board` 上还有未领卡
    （`unclaimed_card_labels` 非空）就不点，文案把卡名亮出来。
    看板读不到 / `is_board` 为假时返回 None（不拦——状态未知不拿猜的当判据），
    由 `_claim_progress_100` 的「物品说明浮层清理」兜底。
    """
    if not board or not board.get("is_board"):
        return None
    pending = board_mod.unclaimed_card_labels(board)
    if not pending:
        return None
    return f"看板还有未领卡：{'、'.join(pending)}"


def _has_item_detail(results: Sequence[Dict]) -> bool:
    """当前帧是不是「物品说明」浮层（未到 100 点 100 节点奖励时弹的那种）。

    只认奖励说明的措辞（可获得 / 更有机会获得 / 重要江湖传闻）——领奖浮层的
    「恭喜获得」不在此列，两者互斥。
    """
    y = common._youli()
    texts = y._texts(results)
    return y._hit(texts, ITEM_DETAIL_TEXTS)


def _dismiss_item_detail(logger, hwnd, rect, stop_check) -> bool:
    """点空白关掉「物品说明」浮层（关不掉再 ESC）；返回是否已确认关掉。

    只用于「点完 100 节点弹出的不是领奖浮层」的收尾清理，**不改未领到的结论**。
    每轮用 OCR 复核说明词是否消失——点/ESC 没生效就如实回 False（调用方写进文案），
    不把「点了空白」当「关掉了」。
    """
    if not common._click_frac(logger, rect, ITEM_DETAIL_BLANK_POINT_FRAC):
        return False
    logger.info("%s 点空白关闭 100 节点物品说明浮层", LOG_TAG)
    if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False
    if not _has_item_detail(common._scan(logger, hwnd)[0]):
        return True
    logger.info("%s 点空白没关掉物品说明浮层，改按 ESC 关", LOG_TAG)
    common._press_escape(logger)
    if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False
    return not _has_item_detail(common._scan(logger, hwnd)[0])


def _claim_progress_100(logger, hwnd, rect, stop_check) -> Tuple[bool, str]:
    """点左下「日课点进度」的 100 节点，并报告有没有领到。"""
    y = common._youli()
    results, _image, region = common._scan(logger, hwnd)
    pt = progress_100_point(results, region)
    if pt is None:
        pt = PROGRESS_100_FALLBACK_FRAC
        logger.info("%s 未认出 100 数字，按实测比例点兜底 %s", LOG_TAG, PROGRESS_100_FALLBACK_FRAC)
    else:
        logger.info("%s 点 100 进度节点 @ 比例 %s", LOG_TAG, (round(pt[0], 4), round(pt[1], 4)))
    if not common._click_frac(logger, rect, pt):
        return False, "100 进度节点点击失败（前台归属闸拒绝/坐标异常）"
    if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止"
    after = common._scan(logger, hwnd)[0]
    texts = y._texts(after)
    if y._hit(texts, y.REWARD_POPUP_TEXTS) or y._hit(texts, y.BLANK_CLOSE_TEXTS):
        y._dismiss_popups(logger, hwnd, stop_check)
        return True, "100 进度奖励已领取"
    if _has_item_detail(after):
        # 未到 100 / 今日已领：点开的是奖励的「物品说明」（不是到账）。先关掉别让它
        # 盖住看板，结论仍是「没领到」。
        closed = _dismiss_item_detail(logger, hwnd, rect, stop_check)
        tail = "物品说明浮层已关闭" if closed else "物品说明浮层没关掉"
        return False, (
            "已点 100 进度节点但弹的是奖励物品说明浮层、不是领奖浮层"
            f"（未到 100 或今日已领；{tail}）"
        )
    # 没有领奖浮层 = 没能证明真领到（2026-12-15 实跑日课点只有 40 时也走这里，
    # 旧实现返回 True 把没到 100 的日课当成点成功过）；改严收口后按未领到处理。
    return False, "已点 100 进度节点但未见领奖浮层（未到 100 或今日已领）"
