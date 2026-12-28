# -*- coding: utf-8 -*-
"""逆水寒手游 日课「青崖书看板」：卡槽几何、看板读取、状态机与领卡/刷新动作。

职责：把一次 OCR 拆成五张卡的状态（卡名 / 可领水印 / 已领水印 / 亮度档），
`plan_next_action` 是纯函数状态机（先领可领、再按卡位次挑认得出的子任务、
再刷新未知卡），`_ensure_board` / `_claim_one` / `_refresh_card` 是看板层动作；
`nshm_daily.py` 的 `run_daily_board` 只拿这些原语做轮转与诚实收口。

## 判据从哪来（2026-12-16 手采帧 1919×1079，两张）

- **卡槽几何**：`CARD_X_RANGE=(0.3135, 0.9300)`、`CARD_Y_RANGE=(0.4920, 0.7520)`
  等分五卡，两张帧逐列亮度扫描一致（第一张卡左边界 0.3135、第五张右边界 0.9300）。
- **「可领」只认卡片上的大号「领取」水印（OCR 整词 + 大字号）**：两帧实测该水印
  被 OCR 整词认出（conf 1.00，框高 ≈0.108×窗高、中心 y≈0.70），正文描述行高只有
  0.031~0.037×窗高（「领取经营收益」这类描述不是整词，不会误命中）。**不再用亮度判
  可领**：未做完的亮黄卡实测 150~223、可领卡 234、已领灰卡 120~129，前两簇重叠，
  2026-12-14 把没做的「剧组」卡按亮度误判成可领、连点 7 次就是这事。亮度只留在
  `build_cards` 的 `bright` 字段/看板指纹里做灰卡变化的旁证。
  OCR 同时用来认**卡名**（推荐区标题带 `TITLE_BAND_Y=(0.570, 0.645)`，五卡各占一格）。
- **刷新点位 = 卡片右上角内缩一点**（`REFRESH_INSET`）。刷新成功的判据**不是**
  「点了就成功」，而是「这张卡的卡名变了」（`_refresh_card` 前后各读一次卡名）。
  点了没变化 / 页面被点走，都按「该卡刷不了」记下来并换下一张，绝不反复空点。
- **100 进度节点**：左下 `日课点进度` 那一排菱形 + 下方数字（20/40/60/80/100）。
  数字好认、菱形不好认，所以定位走 OCR 找「100」，再往上提 `PROGRESS_NODE_DY`
  （实测数字中心与菱形中心差 0.051×窗高）；OCR 找不到才退回实测比例点
  `(0.4745, 0.8957)`。

子任务编排（游历/小镇/朋友圈/好感度/拍照/每周三项）分别在各自的
`nshm_daily_*.py` 里；本模块不 import 任何子活动模块，避免成环与 god-module 回潮。

测试打桩口径：`read_board` / `_ensure_board` / `_claim_one` / `_refresh_card`
在本模块 patch；OCR/点击/等待在 `nshm_daily_common` patch。
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence, Tuple

from . import nshm_daily_common as common
from .nshm_daily_common import ACTION_COOLDOWN_SEC, LOG_TAG


# ── 看板几何（1919×1079 两帧逐列/逐行扫描实测）─────────────────────────────
CARD_COUNT = 5
CARD_X_RANGE = (0.3135, 0.9300)
CARD_Y_RANGE = (0.4920, 0.7520)
# 亮度采样内缩：避开卡片描边与两侧缝隙，只取卡片内芯
CARD_SAMPLE_INSET = (0.006, 0.012)
# 卡名文字所在纵向带（推荐区标题行），只在这一带认卡名，避免把左上标题/页签认成卡名
TITLE_BAND_Y = (0.570, 0.645)
# 旧「可领」亮度阈值（实测已领灰卡 120~129）：已**不再用于判卡可领**——未做完的
# 亮黄卡实测 150~223、可领卡 234，两簇重叠（12-14「剧组」被误判、连点 7 次）。
# 现在只沿用于朋友圈点赞图标「已点亮」的亮度参考与看板指纹里的亮度档。
CLAIMABLE_MIN_BRIGHT = 175.0
# 「可领」水印：OCR 整词「领取」（实测框高 117px / 0.108×窗高、中心 y≈0.701；
# 卡名/正文行高 0.031~0.055×窗高）。只认大字号，防止正文里的「领取经营收益」误命中。
CLAIM_MARKER_MIN_HEIGHT_FRAC = 0.06
# 领取点击点：卡片纵向 62% 处（「领取」水印压在卡片下半部）
CLAIM_POINT_DY = 0.62
# 刷新点击点：卡片右上角内缩（x 按卡宽、y 按窗高算比例）
REFRESH_INSET = (0.010, 0.014)


# ── 子任务与页面词表 ────────────────────────────────────────────────────────
# 「小镇 / 游历」是同一模块的两个页面（左下「小镇 | 游历」双页签），日课推荐区却是
# 两张独立的卡：小镇卡要「领取经营收益」，游历卡要「完成任意游历事件」。**各走各的路径**
# ——2026-12-16 用户口径：「子任务没有顺序，是看识别的，哪个刷出来了做哪个」。
TOWN_CARD_TEXTS = ("小镇",)
YOULI_CARD_TEXTS = ("游历",)
MOMENTS_CARD_TEXTS = ("朋友圈",)
FAVOR_CARD_TEXTS = ("好感度",)
PHOTO_CARD_TEXTS = ("拍照",)
# 子任务卡登记表（卡名词 → 动作名 → 摘要里用的名字）。**表里的顺序不是执行顺序**：
# 做哪个只看「哪张卡被认出来了 + 卡位次（从左到右）」，免得为没刷出来的子任务空等。
SUBTASK_CARDS = (
    (TOWN_CARD_TEXTS, "town", "小镇"),
    (YOULI_CARD_TEXTS, "youli", "游历"),
    (MOMENTS_CARD_TEXTS, "moments", "朋友圈"),
    (FAVOR_CARD_TEXTS, "favor", "好感度"),
    (PHOTO_CARD_TEXTS, "photo", "拍照"),
)
# 子任务键 → 摘要里用的名字（领完卡后用来把该项记成 done）。
SUBTASK_LABELS = {key: label for _words, key, label in SUBTASK_CARDS}


# ── 纯几何：卡槽 / 领取点 / 刷新点 / 点赞点 ────────────────────────────────

def card_boxes() -> List[Tuple[float, float, float, float]]:
    """推荐区五卡的窗口比例框，按从左到右排列。"""
    x0, x1 = CARD_X_RANGE
    y0, y1 = CARD_Y_RANGE
    step = (x1 - x0) / float(CARD_COUNT)
    return [(x0 + i * step, y0, x0 + (i + 1) * step, y1) for i in range(CARD_COUNT)]


def slot_index_of(fx: float) -> Optional[int]:
    """横向比例落在第几号卡（越界返回 None）。"""
    x0, x1 = CARD_X_RANGE
    if not (x0 <= fx <= x1):
        return None
    step = (x1 - x0) / float(CARD_COUNT)
    idx = int((fx - x0) / step)
    return max(0, min(CARD_COUNT - 1, idx))


def card_sample_box(box: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
    """亮度采样框：卡片内缩一点，避开描边与卡间缝隙。"""
    x0, y0, x1, y1 = box
    dx, dy = CARD_SAMPLE_INSET
    return (x0 + dx, y0 + dy, x1 - dx, y1 - dy)


def claim_point(box: Tuple[float, float, float, float]) -> Tuple[float, float]:
    """领取点击点：卡片横向中心、纵向 62%（「领取」水印所在带）。"""
    x0, y0, x1, y1 = box
    return ((x0 + x1) / 2.0, y0 + (y1 - y0) * CLAIM_POINT_DY)


def refresh_point(box: Tuple[float, float, float, float]) -> Tuple[float, float]:
    """刷新点击点：卡片右上角内缩（用户口径「每个任务右上角点击一下会刷新」）。"""
    x0, y0, x1, _y1 = box
    dx, dy = REFRESH_INSET
    return (x1 - dx, y0 + dy)


def titles_by_slot(results: Sequence[Dict], region) -> List[str]:
    """把卡名文字按卡槽归位：只看 `TITLE_BAND_Y` 这条带、只认落在卡槽里的字。

    为什么限定这条带：青崖书左侧有「本周风云宝箱 / 帮会增加」、下方有「日课点进度」，
    整页认字会把这些当卡名；标题带是实测量出来的五卡卡名行（0.570~0.645）。
    """
    out = [""] * CARD_COUNT
    band_y0, band_y1 = TITLE_BAND_Y
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        cy = (fb[1] + fb[3]) / 2.0
        if not (band_y0 <= cy <= band_y1):
            continue
        idx = slot_index_of((fb[0] + fb[2]) / 2.0)
        if idx is None:
            continue
        text = common._norm(str(item.get("text") or ""))
        if not text:
            continue
        # 同一张卡可能被拆成两个字框：按 x 顺序拼接，短名字（1~4 字）才留
        joined = (out[idx] + text) if out[idx] else text
        out[idx] = joined[:8]
    return out


def _watermark_tokens(text: str) -> List[Tuple[bool, int]]:
    """把 OCR 水印文本切成 (是否已领, 词长) 序列；含其它字符返回空。

    为什么不能整框当一个水印（2026-12-22 12:30 实跑 #994）：OCR 会把相邻两张卡
    的水印并成一个框——拍照卡「领取」+ 小镇卡「已领」→ 单框「领取已领」(conf 0.98)。
    旧实现里 `claim_marker_slots` 因文本含「已」拒收（拍照不算可领），
    `claimed_marker_slots` 又按整框横向跨度把两张卡都标成已领（拍照被误标已领），
    结果流程没点「拍照·领取」、日课点停在 80。这里按词切分还原成独立水印：
    - 「领取」「领」「取」→ 可领；
    - 「已领」「已领取」「已」→ 已领（OCR 在「已领」后多读一个「取」仍按已领）。
    """
    norm = common._norm(str(text or ""))
    if not norm or any(ch not in "已领取" for ch in norm):
        return []
    tokens: List[Tuple[bool, int]] = []
    i = 0
    n = len(norm)
    while i < n:
        if norm.startswith("已领取", i):
            tokens.append((True, 3))
            i += 3
        elif norm.startswith("已领", i):
            tokens.append((True, 2))
            i += 2
        elif norm.startswith("领取", i):
            tokens.append((False, 2))
            i += 2
        elif norm[i] == "已":
            tokens.append((True, 1))
            i += 1
        elif norm[i] in "领取":
            tokens.append((False, 1))
            i += 1
        else:  # pragma: no cover - 上面的字符集过滤已挡住非法字符
            return []
    return tokens


def _slots_from_tokens(
    frac_box: Tuple[float, float, float, float],
    tokens: Sequence[Tuple[bool, int]],
) -> List[Tuple[int, bool]]:
    """按水印词在并框内的横向重心，把词归到最近卡槽；卡槽外不算。

    并框里的水印词在画面上按卡从左到右排，按词长占比估出每个词的估算中心 x，
    再取最近的卡槽中心；估算中心必须落在该卡槽的横向范围内（防左侧帮会加成、
    右侧滚动条等卡外文字误命中）。单水印框（一个词）的估算中心就是框中心，
    与旧实现「框中心落到哪个卡槽」等价。
    """
    fx0, _fy0, fx1, _fy1 = frac_box
    total = float(sum(length for _claimed, length in tokens)) or 1.0
    boxes = card_boxes()
    centers = [(bx0 + bx1) / 2.0 for bx0, _by0, bx1, _by1 in boxes]
    out: List[Tuple[int, bool]] = []
    cursor = 0
    for claimed, length in tokens:
        mid = (cursor + length / 2.0) / total
        cursor += length
        fx = fx0 + (fx1 - fx0) * mid
        idx = min(range(CARD_COUNT), key=lambda k: abs(centers[k] - fx))
        bx0, _by0, bx1, _by1 = boxes[idx]
        if bx0 - 0.005 <= fx <= bx1 + 0.005:
            out.append((idx, claimed))
    return out


def _watermark_slots(
    results: Sequence[Dict], region,
) -> Tuple[List[bool], List[bool]]:
    """一次扫描同时算出每张卡的 (可领水印, 已领水印)；水印并框按词拆开归卡。

    两类水印共用框高阈值（≥0.06×窗高）与卡片纵向带：
    - 「领取」整词/半边 + 水印框高 → 可领；
    - 「已领」整词（含「已」，OCR 并框/多字容错）→ 已领。
    并框混合时（如「领取已领」）逐词归位，不再把整框跨度盖到所有被压到的卡上。
    """
    claimables = [False] * CARD_COUNT
    claimeds = [False] * CARD_COUNT
    if not region:
        return claimables, claimeds
    try:
        _left, _top, _w, h = region
    except (TypeError, ValueError):
        return claimables, claimeds
    if not h:
        return claimables, claimeds
    y0, y1 = CARD_Y_RANGE
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        tokens = _watermark_tokens(str(item.get("text") or ""))
        if not tokens:
            continue
        fb = common._local_frac_box(item, region)
        if fb is None:
            continue
        if (fb[3] - fb[1]) < CLAIM_MARKER_MIN_HEIGHT_FRAC:
            continue
        cy = (fb[1] + fb[3]) / 2.0
        if not (y0 <= cy <= y1):
            continue
        for idx, is_claimed in _slots_from_tokens(fb, tokens):
            if is_claimed:
                claimeds[idx] = True
            else:
                claimables[idx] = True
    return claimables, claimeds


def claim_marker_slots(results: Sequence[Dict], region) -> List[bool]:
    """OCR 认卡片上的大号「领取」水印 → 每张卡是否可领。

    整词匹配（归一化后只由「领 / 取」组成，兼容 OCR 只认到一半）+ 框高
    ≥`CLAIM_MARKER_MIN_HEIGHT_FRAC`×窗高 + 中心落在卡片区域内。正文明细里的
    「领取经营收益」不是整词且字号小，不会命中；未做完的卡没有水印，亮度再高也不算
    可领（2026-12-14「剧组」就是被亮度误判成可领、连点 7 次）。
    2026-12-22 起与「已领」共用 `_watermark_slots`：并框「领取已领」只把「领取」
    那半张标可领、不误标相邻已领卡，也不再把可领卡当成已领。
    """
    return _watermark_slots(results, region)[0]


def claimed_marker_slots(results: Sequence[Dict], region) -> List[bool]:
    """OCR 认卡片上的「已领」水印 → 每张卡是否已领（= 这一项今天已做完领过）。

    与 `claim_marker_slots` 共用 `_watermark_slots`：只认大字水印（框高
    ≥`CLAIM_MARKER_MIN_HEIGHT_FRAC`），文字必须含「已」且只由「已 / 领 / 取」组成——
    可领水印「领取」不带「已」，不会被算成已领。实机 OCR 常把相邻已领卡并成一个框
    （实测「已领已领已领」横跨 3 张卡、五张全领时「已领已领已领已领已领」），所以按
    水印词逐个归位：纯已领并框仍是每张卡都标已领；**混入「领取」的并框**（2026-12-22
    实跑「领取已领」横跨拍照+小镇）只标已领词所在的那半张，可领那张不会被误标成已领。
    用途：看板轮转跳过已领灰卡（`plan_next_action`），不会对已经领过的拍照/小镇
    再跑一遍子任务、也不会把已领子任务卡当「不认识的卡」刷掉。
    """
    return _watermark_slots(results, region)[1]


def build_cards(
    titles: Sequence[str],
    brights: Sequence[Optional[float]],
    claimables: Optional[Sequence[bool]] = None,
    claimed_flags: Optional[Sequence[bool]] = None,
) -> List[Dict]:
    """卡槽 → 卡片状态列表：slot / title / bright / claimable / claimed。

    `claimable` 只认 `claim_marker_slots` 的「领取」水印结果；`claimed` 认 OCR「已领」
    水印（`claimed_marker_slots`，`read_board` 还会用亮度灰卡兜底）；`bright` 仅留作
    旁证，不再判可领。调用方没给 `claimables`/`claimed_flags` 时一律按 False 处理
    （宁少领一次，也不要盲点把「进入任务」当成「领取」）。
    """
    cards: List[Dict] = []
    for i, box in enumerate(card_boxes()):
        title = (titles[i] if i < len(titles) else "") or ""
        bright = brights[i] if i < len(brights) else None
        claimable = bool(claimables[i]) if claimables is not None and i < len(claimables) else False
        claimed = bool(claimed_flags[i]) if claimed_flags is not None and i < len(claimed_flags) else False
        cards.append({
            "slot": i,
            "box": box,
            "title": title,
            "bright": bright,
            "claimable": claimable,
            "claimed": claimed,
        })
    return cards


def read_board(logger: logging.Logger, hwnd: int) -> Optional[Dict]:
    """读一次青崖书看板：返回 {results, image, region, cards, is_board}；失败 None。"""
    results, image, region = common._scan(logger, hwnd)
    if region is None:
        return None
    brights: List[Optional[float]] = [
        common._mean_brightness(image, card_sample_box(box), region) for box in card_boxes()
    ]
    titles = titles_by_slot(results, region)
    claimables = claim_marker_slots(results, region)
    cards = build_cards(titles, brights, claimables, claimed_marker_slots(results, region))
    # 已领灰卡兜底：OCR 把「已领」读成「色领」时水印认不到，但已领卡实测 120~129、
    # 未做亮卡 150~223——亮度 < CLAIMED_BRIGHT_MAX 且不可领就按已领处理。
    for card in cards:
        if card["claimed"] or card["claimable"]:
            continue
        bright = card.get("bright")
        if bright is not None and bright < CLAIMED_BRIGHT_MAX:
            card["claimed"] = True
    return {
        "results": results,
        "image": image,
        "region": region,
        "cards": cards,
        "is_board": common._youli()._is_qingyashu_page(results),
    }


def _board_snapshot(board: Optional[Dict]) -> Tuple[Tuple[int, bool, int], ...]:
    """看板状态指纹：每张卡的 (位次, 可领, 亮度档)；读不到看板返回空元组。

    为什么用亮度档而不是「日课点」数字：看板左下那排是**里程碑链**
    （当前 / 20 / 40 / 60 / 80 / 100 六个菱形），逐个菱形点亮的进度没有可靠的
    OCR 锚点，抄一个数字进判定等于凭空造判据；卡槽亮度则能区分「亮卡（未领）/
    灰卡（已领，120~129）」，配合 `claimable`（OCR「领取」水印）覆盖三态。
    注意：亮度**分不开「未做（150~223）」和「可领（234）」**，可领只认水印。

    亮度只取 `//20` 的档位而不是精确值：同一张卡两帧之间会抖几个像素，精确比对
    会把噪声当状态变化；而「亮卡变灰」是 100 量级的跳变，隔着档位也一定不同。
    """
    if not board or not board.get("is_board"):
        return ()
    rows: List[Tuple[int, bool, int]] = []
    for card in board.get("cards") or []:
        try:
            bright = card.get("bright")
            bucket = int(round(float(bright) / 20.0)) if bright is not None else -1
        except (TypeError, ValueError):
            bucket = -1
        rows.append((int(card["slot"]), bool(card.get("claimable")), bucket))
    return tuple(rows)


def _claimable_count(snapshot: Sequence[Tuple[int, bool, int]]) -> int:
    """指纹里可领卡的张数（收口摘要用：可领 5→2 说明真领掉了 3 张）。"""
    return sum(1 for row in snapshot or () if len(row) > 1 and row[1])


def _card_label(card: Dict) -> str:
    """卡片在日志/摘要里的名字：卡名认不到时用「卡 N」，别写空串。"""
    title = str(card.get("title") or "").strip()
    if title:
        return title
    try:
        return f"卡{int(card.get('slot', 0)) + 1}"
    except (TypeError, ValueError):
        return "卡?"


# 已领灰卡实测 120~129；未做亮卡 150~223、可领卡 234，140 落在两簇中间的空档里。
# 亮度只能分「已领灰」与「没领」，分不开未做与可领（可领只认 OCR 水印）。
CLAIMED_BRIGHT_MAX = 140.0


def _card_looks_claimed(card: Dict) -> bool:
    """卡片是否已是「已领」灰卡（收口判残留未做卡用）。

    证据优先级：可领水印还在 → 不算已领（`claimable`）；OCR 认到大字「已领」水印
    → 算已领（`claimed`）；都没有才看亮度灰卡兜底（`bright < CLAIMED_BRIGHT_MAX`）。
    读不到亮度且没有 OCR 证据不算已领——收口宁严勿松，没证据就是未确认。

    2026-12-22 补 `claimed` 证据：12:30 实跑 #994 游历卡 OCR 已认到「已领」
    （claimed=True），但亮度 142.5 刚过 140 阈值，旧实现只看亮度把它误报成「未做卡」，
    摘要写成「未做卡：游历、拍照」而画面上游历明明是已领。
    """
    if card.get("claimable"):
        return False
    if card.get("claimed"):
        return True
    bright = card.get("bright")
    if bright is None:
        return False
    try:
        return float(bright) < CLAIMED_BRIGHT_MAX
    except (TypeError, ValueError):
        return False


def unclaimed_card_labels(board: Optional[Dict]) -> List[str]:
    """收尾看板里还没领的卡（可领水印还在 / 亮卡未做 / 亮度读不到）。

    2026-12-15 收口改严：以前只要「有任意真收益」就写「日课完成」，这条实跑里
    五卡只清掉一张、日课点 40/100、游历/朋友圈/拍摄/副本都还亮着也记了成功。
    现在残留任意一张未领卡都算日课未完成。
    """
    if not board or not board.get("is_board"):
        return []
    out: List[str] = []
    for card in board.get("cards") or []:
        if not _card_looks_claimed(card):
            out.append(_card_label(card))
    return out


# ── 决策（纯函数：给定看板状态，挑下一个动作）───────────────────────────────

def subtask_key(title: str) -> Optional[str]:
    """卡名 → 子任务键（town / youli / moments / favor）；不是子任务卡返回 None。

    卡名可能带版本噪声（「小镇（1）」/「朋友圈·新」），所以按关键词包含判断，
    不按整串比；找不到对应子任务时返回 None，交给刷新通道。
    """
    norm = common._norm(str(title or ""))
    if not norm:
        return None
    for words, key, _label in SUBTASK_CARDS:
        if any(common._norm(w) in norm for w in words):
            return key
    return None


def plan_next_action(
    cards: Sequence[Dict],
    done_titles: Sequence[str],
    tried_refresh: Sequence[int],
    allow_refresh: bool = True,
    skip_slots: Sequence[int] = (),
) -> Tuple[str, Optional[int]]:
    """看板状态 → 下一个动作。**子任务没有固定先后**，认得出哪张就做哪张。

    用户 2026-12-16 口径：「子任务没有顺序，是看识别的，哪个刷出来了做哪个，刷到游历
    走游历路径，刷到小镇走小镇路径，免得你已经刷到其中一个了但是非要刷到另一个浪费
    时间」。所以每轮按**卡位次（从左到右）**挑第一个「认得出且今天还没做过」的子任务卡，
    完全不看它是小镇还是游历（也不会因为想要另一张而先点别的卡）。

    1. `claim`：任意可领卡（领完变灰，不再参与后续判断）；
    2. `town` / `youli` / `moments` / `favor`：卡位次最靠前的未做子任务卡
       （已领灰卡 `claimed` = 今天已做完领过，跳过——不然已领的拍照/小镇会被
       当成未做子任务再跑一遍）；
    3. `refresh`：不认识的卡（且没试过刷新）→ 点右上角换任务；子任务卡即使
       带噪声也不会被刷掉；
    4. `done`：没有可做的事。

    `skip_slots`：本轮「点了没到账」的卡位次。`claimable` 只认 OCR 的「领取」水印，
    点击没到账/把卡片点开时水印还在、它**不会变**，所以这类卡必须被显式跳过——否则
    每轮都会再选中同一张卡，2026-12-14 12:51 实跑就是这样把同一张「剧组」卡连点了 7 次。
    `tried_refresh` 是「刷不动/刷到上限」的卡位次集合（由编排层累计后传入——
    刷新成功只换出一张新的未知卡时**不**进来，下一轮还会接着刷同一张）。
    """
    done = {common._norm(str(t)) for t in done_titles if str(t or "").strip()}
    tried = {int(s) for s in tried_refresh}
    skipped = {int(s) for s in skip_slots}
    for card in cards:
        if card.get("claimable") and int(card["slot"]) not in skipped:
            return "claim", int(card["slot"])
    for card in cards:
        if card.get("claimable") or card.get("claimed"):
            continue
        key = subtask_key(card.get("title") or "")
        if key is None or common._norm(SUBTASK_LABELS[key]) in done:
            continue
        return key, int(card["slot"])
    if allow_refresh:
        for card in cards:
            slot = int(card["slot"])
            title = common._norm(str(card.get("title") or ""))
            if card.get("claimable") or card.get("claimed") or slot in tried:
                continue
            if subtask_key(title) is not None:
                continue
            if title and title in done:
                continue
            return "refresh", slot
    return "done", None


def _ensure_board(logger, hwnd, step, stop_check) -> Tuple[bool, str]:
    """回到青崖书看板：主世界 → F1（已经在看板上就直接过）。

    已经在「游历 / 小镇」模块页时不能直接放行（2026-12-28 #1097）：`_open_qingyashu`
    对「已在游历页」返回 True（游历子流程用），旧 `_ensure_board` 照单全收 → 游历
    事件失败后停在游历页，主循环 30 轮全空转，100 进度 / 周活跃奖励 / 探域寻珍
    全在游历地图上判失败。看板要的是青崖书**本页**：模块页按 ESC 退一层就是看板
    （04 篇游历路径：游历页 → … → ESC 回看板）。
    """
    y = common._youli()
    rect = y._rect(hwnd)
    if not rect:
        return False, "窗口区域取不到（最小化/句柄失效）"
    ok, detail, _results = y._ensure_main_world(logger, hwnd, stop_check)
    if not ok:
        return False, f"起点不是可识别的界面：{detail}"
    ok, detail, results = y._open_qingyashu(logger, hwnd, step, stop_check, rect)
    if not ok:
        return False, detail
    if y._is_qingyashu_page(results):
        return True, detail
    if y._is_youli_page(results) or y._is_module_open(results, rect):
        try:
            timeout = float(step.get("step_timeout_sec") or y.DEFAULT_STEP_TIMEOUT_SEC)
        except (TypeError, ValueError):
            timeout = y.DEFAULT_STEP_TIMEOUT_SEC
        y._press_escape(logger)
        if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止"
        ok, _results = y._wait_page(
            logger, hwnd, y._is_qingyashu_page, stop_check, timeout, what="青崖书看板")
        if not ok:
            return False, f"停在游历/小镇页，ESC 一层后 {timeout:.0f}s 内没回到青崖书看板"
        logger.info("%s 从游历/小镇页 ESC 一层回到青崖书看板", LOG_TAG)
        return True, "ESC 从游历/小镇页回到青崖书看板"
    return True, detail


def _claim_one(logger, hwnd, rect, card, stop_check) -> Tuple[bool, str]:
    """点一张可领卡的「领取」，**确认到账**才返回成功。

    成功判据（任一）：
      ① 点完出现领奖浮层（`nshm_youli.REWARD_POPUP_TEXTS`：恭喜获得 / 获得物品）；
      ② 重读看板，那张卡的「领取」水印消失（`claimable` 由 True 变 False）。

    为什么必须验到账（2026-12-14 12:51 实跑事故）：旧实现只保证「点下去了」就
    return True，同一张卡因此能被一路连点到轮次上限，收口又把这个**点击计数**
    （`claims`）当成收益，于是「日课点 0、五卡全未完成」的一天被写成
    「日课完成：领取 7 次」（同一张「剧组」卡连点 7 次，一次都没领到）。

    失败只如实回报（`"用户停止"` 由调用方直接收口），这里不中断整块日课——其余卡、
    100 进度与回大世界照走，最后由收口判失败并把未到账明细写进摘要。
    """
    y = common._youli()
    slot = int(card["slot"])
    name = _card_label(card)
    pt = claim_point(card["box"])
    logger.info("%s 领取「%s」@ 比例 %s", LOG_TAG, name, (round(pt[0], 4), round(pt[1], 4)))
    if not common._click_frac(logger, rect, pt):
        return False, "领取点击失败（前台归属闸拒绝/坐标异常）"
    if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止"

    # ① 领奖浮层 = 到账的最强证据（「恭喜获得」只在真领到时出现），先取证再关掉
    popup = common._scan(logger, hwnd)[0]
    if y._hit(y._texts(popup), y.REWARD_POPUP_TEXTS):
        y._dismiss_popups(logger, hwnd, stop_check)
        common._sleep(ACTION_COOLDOWN_SEC, stop_check)
        return True, f"已领取「{name}」（出现领奖浮层）"

    # ② 没有浮层：重读看板，看这张卡的「领取」水印是不是没了
    board = read_board(logger, hwnd)
    if board is None:
        return False, f"点了「{name}」后读不到看板，无法确认是否到账"
    if not board["is_board"]:
        # 点到卡片主体会把子任务页打开（「领取」只在卡片角落）：ESC 回看板，如实报未到账
        common._press_escape(logger)
        common._sleep(ACTION_COOLDOWN_SEC, stop_check)
        return False, f"点了「{name}」把卡片点开了（进到子任务页），没出现领奖浮层"
    for item in board["cards"]:
        if int(item["slot"]) != slot:
            continue
        if not item.get("claimable"):
            return True, f"已领取「{name}」（卡片已变灰）"
        return False, f"点了「{name}」但卡片仍是可领状态（未到账）"
    return False, f"重读看板找不到第 {slot + 1} 张卡（版式变了？）"


def _refresh_card(logger, hwnd, rect, card, stop_check) -> Tuple[bool, str, str]:
    """点卡片右上角刷新任务；成功判据是**这张卡的卡名变了**。

    返回 (是否换成新任务, 说明, 新卡名)。点了没变化、或页面被点走，都算「刷不了」。
    """
    before = str(card.get("title") or "")
    pt = refresh_point(card["box"])
    logger.info("%s 刷新卡%d（当前「%s」）@ 比例 %s", LOG_TAG, card["slot"] + 1,
                before or "未识别", (round(pt[0], 4), round(pt[1], 4)))
    if not common._click_frac(logger, rect, pt):
        return False, "刷新点击失败（前台归属闸拒绝/坐标异常）", before
    if not common._sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", before
    board = read_board(logger, hwnd)
    if board is None:
        return False, "刷新后读不到看板", before
    if not board["is_board"]:
        # 点右上角把任务点开了（没有刷新控件时可能这样）：ESC 回看板，本卡记「刷不了」
        common._press_escape(logger)
        common._sleep(ACTION_COOLDOWN_SEC, stop_check)
        return False, "点右上角没换任务而是把任务点开了（已 ESC 回看板）", before
    after = ""
    for c in board["cards"]:
        if int(c["slot"]) == int(card["slot"]):
            after = str(c.get("title") or "")
            break
    if after and before and after != before:
        return True, f"刷新成功：「{before}」→「{after}」", after
    if after and not before:
        return True, f"刷新后卡名可读：「{after}」", after
    return False, "点右上角后卡名没变（该卡可能不可刷新）", after or before
