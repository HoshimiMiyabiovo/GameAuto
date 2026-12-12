# -*- coding: utf-8 -*-
"""逆水寒手游 日课「青崖书看板」日常（2026-12-16 接入，OCR + 卡槽亮度判状态）。

## 这条流程解决什么

用户口径（2026-12-16）：「日课列表每天只需要完成五个任务即可，这五个任务可以换，
每个任务右上角点一下会刷新任务；朋友圈任务进去随便哪个朋友圈点个赞即可（全服的
都点过了就切本服点）。做完了点领取，每个都要点，左下角 100 进度点一下，收工。」

`runtime/nshm_youli.py` 只覆盖「游历」这一张子任务卡，本模块补上**看板层**：
把青崖书推荐区当成一个状态机来读——五张卡的「可领 / 已领」、卡名、以及要做哪张，
由同一次 OCR + 一次截图的像素亮度共同判定；它自己会挑顺序，**不预设先做哪个**：

1. 有可领的卡 → 先领（领完那张卡变灰，不再参与后面的判断）；
2. 卡名含「游历」→ 交给 `nshm_youli.run_youli_daily`（整条游历子流程）；
3. 卡名含「朋友圈」→ 本模块的点赞子任务（全服 → 本服）；
4. 剩下不认识的卡（竞技 / 好感度 / 副本 / 探索 / 身份 / 创意工坊…）→ 点卡片
   **右上角**刷新换任务（用户口径「每个任务右上角点击一下会刷新任务」）；
5. 都没有可做的 → 收尾领一轮，再点左下「日课点进度」的 100 节点，ESC 回大世界。

## 判据从哪来（2026-12-16 手采帧 1919×1079，两张）

- **卡槽几何**：`CARD_X_RANGE=(0.3135, 0.9300)`、`CARD_Y_RANGE=(0.4920, 0.7520)`
  等分五卡，两张帧逐列亮度扫描一致（第一张卡左边界 0.3135、第五张右边界 0.9300）。
- **「可领 / 已领」用亮度判，不用 OCR 认「领取」水印**：实测同一帧五卡平均亮度
  可领 222~226、已领 120~129（`CLAIMABLE_MIN_BRIGHT=175` 落在两簇正中间）。理由：
  「领取 / 已领」是压在卡片上的大号描边水印，OCR 认它既慢又容易只认半边；
  而灰卡/亮卡的亮度差在三档状态之间是三位数的量级，跨分辨率稳（比例量）。
  OCR 只用来认**卡名**（推荐区标题带 `TITLE_BAND_Y=(0.570, 0.645)`，五卡各占一格）。
- **刷新点位 = 卡片右上角内缩一点**（`REFRESH_INSET`）。刷新成功的判据**不是**
  「点了就成功」，而是「这张卡的卡名变了」（`_refresh_card` 前后各读一次卡名）。
  点了没变化 / 页面被点走，都按「该卡刷不了」记下来并换下一张，绝不反复空点。
- **100 进度节点**：左下 `日课点进度` 那一排菱形 + 下方数字（20/40/60/80/100）。
  数字好认、菱形不好认，所以定位走 OCR 找「100」，再往上提 `PROGRESS_NODE_DY`
  （实测数字中心与菱形中心差 0.051×窗高）；OCR 找不到才退回实测比例点
  `(0.4745, 0.8957)`。
- **朋友圈**：页签「猜你喜欢 / 全服 / 本服 / 同城」+ 排序「按热度」是页面专属词
  （`_is_moments_page` 要 ≥2 个）。点赞点在帖子底部动作条，三个计数里**最左那个
  是点赞数**，拇指图标就在它左边约 0.011×窗宽处；点赞成不成以「图标区域由暗变亮」
  判定（实测未点赞是半透明灰、点赞后变亮白，两张帧对比明显）。

## 熔断与诚实失败

- 轮次上限 `max_rounds`（默认 12）+ 总预算 `timeout_sec`；每步前查 `stop_check`；
- 刷新每张卡只试一次（`tried_refresh`），不认识又刷不掉的卡只记进摘要，不循环；
- 卡名 OCR 全空 → 不做子任务、只领取，并在说明里点明「卡名未识别」；
- 点赞在两页签都点不亮 → 如实返回失败原因（不写成功）；
- 页面被点走（不再像青崖书）→ ESC 回看板重试一次，仍回不来才失败。

## 接线

- 内建动作 `nshm_daily`（`_STEP_ACTION_SPECS` 一行 + `flow_config_schema.BUILTIN_ACTIONS`
  一项），步骤参数从 `flow_configs.json` 的 `NSHM_DAILY` 读；游历子任务参数写在
  同一步的 `youli` 字典里（与旧的 `nshm_youli` 步骤同源，改模板/阈值只改一处）。
- `apps.Nshm.post_launch_ingame_flow="nshm"` 的钩子在登录接管进主世界后**先**叫本模块：
  看板已经包含游历，所以钩子里不再单独调 `run_youli_daily`；看板步骤没配时才退回
  旧行为（直接跑游历），老配置不塌。
- 本模块只管「从主世界起跑、回到大世界」，不启动游戏、不关游戏。
"""

from __future__ import annotations

import logging
import re
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

LOG_TAG = "[逆水寒日课]"
FLOW_KEY = "NSHM_DAILY"
DAILY_ACTION = "nshm_daily"

# ── 看板几何（1919×1079 两帧逐列/逐行扫描实测）─────────────────────────────
CARD_COUNT = 5
CARD_X_RANGE = (0.3135, 0.9300)
CARD_Y_RANGE = (0.4920, 0.7520)
# 亮度采样内缩：避开卡片描边与两侧缝隙，只取卡片内芯
CARD_SAMPLE_INSET = (0.006, 0.012)
# 卡名文字所在纵向带（推荐区标题行），只在这一带认卡名，避免把左上标题/页签认成卡名
TITLE_BAND_Y = (0.570, 0.645)
# 「可领」亮度下限：实测两簇 222~226（可领）/ 120~129（已领），取正中间
CLAIMABLE_MIN_BRIGHT = 175.0
# 领取点击点：卡片纵向 62% 处（「领取」水印压在卡片下半部）
CLAIM_POINT_DY = 0.62
# 刷新点击点：卡片右上角内缩（x 按卡宽、y 按窗高算比例）
REFRESH_INSET = (0.010, 0.014)

# ── 日课点进度（左下，100 节点）─────────────────────────────────────────────
PROGRESS_REGION_FRAC = (0.0, 0.84, 0.58, 1.0)
PROGRESS_100_TEXTS = ("100",)
# 文字中心 → 菱形中心：实测差 0.051×窗高（数字在菱形下方）
PROGRESS_NODE_DY = -0.051
PROGRESS_100_FALLBACK_FRAC = (0.4745, 0.8957)

# ── 子任务与页面词表 ────────────────────────────────────────────────────────
YOULI_CARD_TEXTS = ("游历",)
MOMENTS_CARD_TEXTS = ("朋友圈",)
# 朋友圈页专属词：四页签 + 排序方式（青崖书/游历页/小镇页都没有这些词）
MOMENTS_PAGE_MARKERS = ("猜你喜欢", "全服", "本服", "同城", "按热度")
MOMENTS_PAGE_MIN_MARKERS = 2
MOMENTS_TAB_TEXTS = ("全服", "本服")
# 点赞：动作条区域 + 拇指图标相对点赞计数左边缘的横向偏移 + 点亮后的亮度增量
MOMENTS_LIKE_REGION_FRAC = (0.10, 0.60, 0.62, 0.99)
LIKE_ICON_DX_FRAC = -0.011
LIKE_ICON_HALF_FRAC = (0.012, 0.014)
LIKE_BRIGHT_DELTA = 10.0
LIKE_MAX_ANCHORS = 2
# 计数文案：纯数字，带千分位/万/千/亿后缀或 + 号（实帧见过 157 与 5.4万 两种形态；
# 「10分钟前」这类时间文案含中文单位，天然被这里排除）
COUNT_TEXT_RE = re.compile(r"^\d+(?:[.,]\d+)?[万千亿]?\+?$")

# ── 预算与熔断 ──────────────────────────────────────────────────────────────
DEFAULT_TIMEOUT_SEC = 600.0
# 接进一条龙后的默认预算：看板自身（含游历子任务）与 480s 登录接管、180s 战令挤在
# 同一个任务线程里，累计会顶到 600s 任务心跳阈值。步骤里写 timeout_sec 可覆盖。
CHAIN_TIMEOUT_SEC = 480.0
DEFAULT_MAX_ROUNDS = 12
DEFAULT_CLAIM_ROUNDS = 5
# 子任务预算：游历沿用 nshm_youli.CHAIN_TIMEOUT_SEC，朋友圈给这么多
DEFAULT_MOMENTS_TIMEOUT_SEC = 120.0
ACTION_COOLDOWN_SEC = 1.2
PAGE_SETTLE_SEC = 1.5


# ── 基础工具：能复用的都复用 nshm_youli（OCR / 点击 / 等待 / 心跳 / 取证）─────

def _youli():
    """惰性拿 nshm_youli 模块：本模块与它共用 OCR、点击闸、可中断睡眠与心跳。"""
    from . import nshm_youli

    return nshm_youli


def _norm(text: str) -> str:
    """与 `ocr_click_tester._normalize_text` 同口径；导入失败时用等价兜底。

    刻意不绕 `nshm_youli`：`plan_next_action` / `progress_100_point` 这些纯函数要能
    在没装 OCR 的测试环境里单独跑（套件直跑就是这个场景）。
    """
    try:
        from .ocr_click_tester import _normalize_text

        return _normalize_text(text)
    except Exception:  # noqa: BLE001 - 单测环境可能没有 OCR 依赖
        return "".join(str(text or "").split()).lower()


def _sleep(stop_check, sec: float) -> bool:
    return _youli()._sleep(stop_check, sec)


def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    return _youli()._stopped(stop_check)


def _scan(logger: logging.Logger, hwnd: int):
    """一次截图 + 一次 OCR：返回 (识别结果, PIL 截图, 区域)。像素判据与 OCR 共用一帧。

    为什么不各调各的：卡状态靠像素、卡名靠 OCR，两次抓屏之间卡片可能正好换过
    （刷新/领取有动画），两帧不一致就会出现「名字是游历、亮度是可领，其实是下一张」。
    """
    try:
        from .ocr_click_tester import _ocr_scan

        return _ocr_scan(logger, hwnd=hwnd)
    except Exception as exc:  # noqa: BLE001 - OCR/抓屏异常按「读不到」处理
        logger.debug("%s 截图/OCR 异常: %s", LOG_TAG, exc)
        return [], None, None


def _mean_brightness(image, box_frac: Tuple[float, float, float, float],
                     region) -> Optional[float]:
    """窗口比例框内的平均灰度（0~255）；取不到返回 None。"""
    if image is None or not region:
        return None
    try:
        from PIL import ImageStat

        left, top, w, h = region
        img_w, img_h = image.size
        x0, y0, x1, y1 = box_frac
        px = (
            max(0, min(img_w - 1, int(img_w * x0))),
            max(0, min(img_h - 1, int(img_h * y0))),
            max(1, min(img_w, int(img_w * x1))),
            max(1, min(img_h, int(img_h * y1))),
        )
        if px[2] <= px[0] or px[3] <= px[1]:
            return None
        patch = image.crop(px).convert("L")
        return float(ImageStat.Stat(patch).mean[0])
    except Exception as exc:  # noqa: BLE001 - 缺 PIL/裁剪失败按「无亮度」处理
        return None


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


def like_point(count_box: Sequence[float]) -> Tuple[float, float]:
    """点赞点击点：点赞计数框左边缘往左 `LIKE_ICON_DX_FRAC`，纵向同计数中心。"""
    x_left = float(count_box[0])
    y_mid = (float(count_box[1]) + float(count_box[3])) / 2.0
    return (x_left + LIKE_ICON_DX_FRAC, y_mid)


def like_sample_box(point: Tuple[float, float]) -> Tuple[float, float, float, float]:
    hx, hy = LIKE_ICON_HALF_FRAC
    return (point[0] - hx, point[1] - hy, point[0] + hx, point[1] + hy)


# ── 看板读取（OCR 认卡名 + 像素认状态）─────────────────────────────────────

def _local_frac_box(item: Dict, region) -> Optional[Tuple[float, float, float, float]]:
    """OCR 项 → 窗口比例框（优先用截图局部 box，缺 box 时用屏幕 center 反算）。"""
    if not region:
        return None
    left, top, w, h = region
    if not w or not h:
        return None
    try:
        box = item.get("box")
        if box and len(box) == 4:
            x0, y0, x1, y1 = (float(box[0]) - left, float(box[1]) - top,
                              float(box[2]) - left, float(box[3]) - top)
        elif item.get("center"):
            cx = float(item["center"][0]) - left
            cy = float(item["center"][1]) - top
            x0, y0, x1, y1 = cx - 1, cy - 1, cx + 1, cy + 1
        else:
            return None
    except (TypeError, ValueError):
        return None
    return (x0 / w, y0 / h, x1 / w, y1 / h)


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
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cy = (fb[1] + fb[3]) / 2.0
        if not (band_y0 <= cy <= band_y1):
            continue
        idx = slot_index_of((fb[0] + fb[2]) / 2.0)
        if idx is None:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text:
            continue
        # 同一张卡可能被拆成两个字框：按 x 顺序拼接，短名字（1~4 字）才留
        joined = (out[idx] + text) if out[idx] else text
        out[idx] = joined[:8]
    return out


def build_cards(titles: Sequence[str], brights: Sequence[Optional[float]]) -> List[Dict]:
    """卡槽 → 卡片状态列表：slot / title / bright / claimable。"""
    cards: List[Dict] = []
    for i, box in enumerate(card_boxes()):
        title = (titles[i] if i < len(titles) else "") or ""
        bright = brights[i] if i < len(brights) else None
        # 亮度取不到时按「不可领」处理：宁可少领一次（下次还能领），
        # 也不要在读不到像素时盲点卡片（那等于把「进入任务」点成「领取」）。
        claimable = bright is not None and bright >= CLAIMABLE_MIN_BRIGHT
        cards.append({
            "slot": i,
            "box": box,
            "title": title,
            "bright": bright,
            "claimable": claimable,
        })
    return cards


def read_board(logger: logging.Logger, hwnd: int) -> Optional[Dict]:
    """读一次青崖书看板：返回 {results, image, region, cards, is_board}；失败 None。"""
    results, image, region = _scan(logger, hwnd)
    if region is None:
        return None
    brights: List[Optional[float]] = [
        _mean_brightness(image, card_sample_box(box), region) for box in card_boxes()
    ]
    titles = titles_by_slot(results, region)
    return {
        "results": results,
        "image": image,
        "region": region,
        "cards": build_cards(titles, brights),
        "is_board": _youli()._is_qingyashu_page(results),
    }


# ── 页面判据（登记在 tests/suite_page_judgement_policy.py）──────────────────

def _is_moments_page(results: Sequence[Dict]) -> bool:
    """朋友圈页：专属标记 ≥2（猜你喜欢/全服/本服/同城/按热度）。

    这五个词是朋友圈独有的（青崖书推荐区只有卡名、游历/小镇页只有收益与总览），
    因此 ≥2 就足以与看板互斥；刻意不认「朋友圈」三个字——那张卡就长在青崖书上，
    单词裸判会把看板当成朋友圈页。
    """
    texts = _youli()._texts(results)
    return _youli()._count_markers(texts, MOMENTS_PAGE_MARKERS) >= MOMENTS_PAGE_MIN_MARKERS


# ── 决策（纯函数：给定看板状态，挑下一个动作）───────────────────────────────

def plan_next_action(
    cards: Sequence[Dict],
    done_titles: Sequence[str],
    tried_refresh: Sequence[int],
    allow_refresh: bool = True,
) -> Tuple[str, Optional[int]]:
    """看板状态 → 下一个动作。顺序就是「先刷到哪个做哪个」，不预设先后。

    1. `claim`：任意可领卡（领完变灰，不再参与后续判断）；
    2. `youli` / `moments`：卡名命中且这张卡今天还没做过（`done_titles`）；
    3. `refresh`：不认识的卡（且没试过刷新）→ 点右上角换任务；
    4. `done`：没有可做的事。
    """
    done = {_norm(str(t)) for t in done_titles if str(t or "").strip()}
    tried = {int(s) for s in tried_refresh}
    youli_key = _norm(YOULI_CARD_TEXTS[0])
    moments_key = _norm(MOMENTS_CARD_TEXTS[0])
    for card in cards:
        if card.get("claimable"):
            return "claim", int(card["slot"])
    for card in cards:
        title = str(card.get("title") or "")
        if not title or card.get("claimable"):
            continue
        # 卡名可能带版本噪声（「游历（1）」/「朋友圈·新」），所以「做过没」按关键词比，
        # 不按整串比——否则同一张卡每天会被重复跑一遍子任务，白烧预算。
        if youli_key in title:
            if youli_key in done:
                continue
            return "youli", int(card["slot"])
        if moments_key in title:
            if moments_key in done:
                continue
            return "moments", int(card["slot"])
    if allow_refresh:
        for card in cards:
            slot = int(card["slot"])
            title = _norm(str(card.get("title") or ""))
            if card.get("claimable") or (title and title in done) or slot in tried:
                continue
            return "refresh", slot
    return "done", None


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
        text = _norm(str(item.get("text") or ""))
        if not text or len(text) > 4:
            continue
        if not any(w in text for w in PROGRESS_100_TEXTS):
            continue
        fb = _local_frac_box(item, region)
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


# ── 动作：进看板 / 领取 / 刷新 / 游历 / 朋友圈 / 100 进度 ───────────────────

def _click_frac(logger: logging.Logger, rect, frac: Tuple[float, float]) -> bool:
    return _youli()._click_frac(logger, rect, (float(frac[0]), float(frac[1])))


def _press_escape(logger: logging.Logger) -> None:
    _youli()._press_escape(logger)


def _ensure_board(logger, hwnd, step, stop_check) -> Tuple[bool, str]:
    """回到青崖书看板：主世界 → F1（已经在看板上就直接过）。"""
    y = _youli()
    rect = y._rect(hwnd)
    if not rect:
        return False, "窗口区域取不到（最小化/句柄失效）"
    ok, detail, _results = y._ensure_main_world(logger, hwnd, stop_check)
    if not ok:
        return False, f"起点不是可识别的界面：{detail}"
    ok, detail, _results = y._open_qingyashu(logger, hwnd, step, stop_check, rect)
    if not ok:
        return False, detail
    return True, detail


def _claim_one(logger, hwnd, rect, card, stop_check) -> Tuple[bool, str]:
    """点一张可领卡的「领取」，并关掉到手浮层。"""
    y = _youli()
    pt = claim_point(card["box"])
    logger.info("%s 领取「%s」@ 比例 %s", LOG_TAG, card.get("title") or f"卡{card['slot'] + 1}",
                (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return False, "领取点击失败（前台归属闸拒绝/坐标异常）"
    if not _sleep(stop_check, ACTION_COOLDOWN_SEC):
        return False, "用户停止"
    y._dismiss_popups(logger, hwnd, stop_check)
    return True, "已点领取"


def _refresh_card(logger, hwnd, rect, card, stop_check) -> Tuple[bool, str, str]:
    """点卡片右上角刷新任务；成功判据是**这张卡的卡名变了**。

    返回 (是否换成新任务, 说明, 新卡名)。点了没变化、或页面被点走，都算「刷不了」。
    """
    before = str(card.get("title") or "")
    pt = refresh_point(card["box"])
    logger.info("%s 刷新卡%d（当前「%s」）@ 比例 %s", LOG_TAG, card["slot"] + 1,
                before or "未识别", (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return False, "刷新点击失败（前台归属闸拒绝/坐标异常）", before
    if not _sleep(stop_check, ACTION_COOLDOWN_SEC):
        return False, "用户停止", before
    board = read_board(logger, hwnd)
    if board is None:
        return False, "刷新后读不到看板", before
    if not board["is_board"]:
        # 点右上角把任务点开了（没有刷新控件时可能这样）：ESC 回看板，本卡记「刷不了」
        _press_escape(logger)
        _sleep(stop_check, ACTION_COOLDOWN_SEC)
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


def _do_youli(logger, hwnd, step, stop_check) -> Tuple[bool, str]:
    """游历子任务：直接交给 nshm_youli（看板不重复实现地图/任务卡/连点）。"""
    y = _youli()
    sub = step.get("youli")
    youli_step = dict(sub) if isinstance(sub, dict) else {}
    try:
        timeout = float(
            youli_step.get("timeout_sec")
            or step.get("youli_timeout_sec")
            or y.CHAIN_TIMEOUT_SEC
        )
    except (TypeError, ValueError):
        timeout = y.CHAIN_TIMEOUT_SEC
    youli_step["timeout_sec"] = timeout
    logger.info("%s 执行游历子任务（预算 %.0fs）...", LOG_TAG, timeout)
    try:
        return y.run_youli_daily(logger, hwnd, youli_step, stop_check=stop_check)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块看板崩掉
        return False, f"游历子流程异常: {exc}"


def like_anchors(results: Sequence[Dict], region, limit: int = LIKE_MAX_ANCHORS):
    """帖子动作条里的「纯数字计数」比例框，按从左到右排序取前 `limit` 个。

    三格计数依次是 点赞 / 评论 / 转发，**最左那个才是点赞数**，拇指图标在它左边
    `LIKE_ICON_DX_FRAC` 处。按 x 排序而不是按 OCR 顺序，是因为 OCR 结果顺序不稳。
    """
    x0, y0, x1, y1 = MOMENTS_LIKE_REGION_FRAC
    found: List[Tuple[float, Tuple[float, float, float, float]]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text or len(text) > 6 or not COUNT_TEXT_RE.match(text):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        found.append((cx, fb))
    found.sort(key=lambda pair: pair[0])
    return [fb for _cx, fb in found[:max(1, int(limit))]]


def _click_like_once(logger, hwnd, rect, stop_check) -> Tuple[bool, str]:
    """在当前页签点一次赞：以「拇指图标区域由暗变亮」为成功判据。"""
    results, image, region = _scan(logger, hwnd)
    if region is None:
        return False, "点赞前截不到窗口"
    boxes = like_anchors(results, region)
    if not boxes:
        return False, "动作条里没找到点赞计数（页面可能未加载完）"
    for box in boxes:
        pt = like_point(box)
        before = _mean_brightness(image, like_sample_box(pt), region)
        if before is None:
            return False, "点赞图标区取不到像素"
        if before >= CLAIMABLE_MIN_BRIGHT:
            # 图标已经很亮 = 这条已经点过赞，交给下一条候选
            continue
        if not _click_frac(logger, rect, pt):
            return False, "点赞点击失败（前台归属闸拒绝/坐标异常）"
        if not _sleep(stop_check, ACTION_COOLDOWN_SEC):
            return False, "用户停止"
        _results2, image2, region2 = _scan(logger, hwnd)
        after = _mean_brightness(image2, like_sample_box(pt), region2)
        if after is not None and after - before >= LIKE_BRIGHT_DELTA:
            return True, f"已点赞（亮度 {before:.0f}→{after:.0f}）"
    return False, "候选帖子都已是点赞态或点不亮"


def _do_moments(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """朋友圈子任务：点卡进朋友圈 → 全服点赞，点不动就切本服再点 → ESC 回看板。

    用户口径：「进去随机哪个朋友圈点个赞即可，全服的点过了就切到本服点。」
    所以只按「一条帖子的动作条」做，不做滚动翻页——一次点赞就够拿收益。
    """
    y = _youli()
    try:
        timeout = float(step.get("moments_timeout_sec") or DEFAULT_MOMENTS_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_MOMENTS_TIMEOUT_SEC
    deadline = time.time() + max(20.0, timeout)
    card = None
    board = read_board(logger, hwnd)
    if board is not None:
        for c in board["cards"]:
            if any(_norm(w) in str(c.get("title") or "") for w in MOMENTS_CARD_TEXTS):
                card = c
                break
    if card is None:
        return False, "看板上没找到「朋友圈」卡"
    x0, y0, x1, y1 = card["box"]
    pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    logger.info("%s 点「朋友圈」卡进朋友圈页 @ 比例 %s", LOG_TAG, (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return False, "点「朋友圈」卡失败"
    if not _sleep(stop_check, PAGE_SETTLE_SEC):
        return False, "用户停止"

    ok, results = y._wait_page(logger, hwnd, _is_moments_page, stop_check,
                               max(5.0, deadline - time.time()))
    if not ok:
        return False, "点「朋友圈」卡后没认出朋友圈页（猜你喜欢/全服/本服/同城）"

    detail = ""
    for tab in MOMENTS_TAB_TEXTS:
        if _stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            break
        item = y._find_point(results, (tab,), rect)
        if item is not None:
            logger.info("%s 切页签「%s」@ %s", LOG_TAG, tab, item.get("center"))
            y._click_screen(logger, item["center"])
            if not _sleep(stop_check, ACTION_COOLDOWN_SEC):
                return False, "用户停止"
        like_ok, like_detail = _click_like_once(logger, hwnd, rect, stop_check)
        if like_ok:
            # 收尾：ESC 退回青崖书看板，交给看板继续领取
            _press_escape(logger)
            _sleep(stop_check, ACTION_COOLDOWN_SEC)
            return True, f"{tab}页点赞成功：{like_detail}"
        detail = f"{tab}页未点亮：{like_detail}"
        logger.info("%s %s", LOG_TAG, detail)
    return False, detail or "两个页签都没点亮"


def _claim_progress_100(logger, hwnd, rect, stop_check) -> Tuple[bool, str]:
    """点左下「日课点进度」的 100 节点，并报告有没有领到。"""
    y = _youli()
    results, _image, region = _scan(logger, hwnd)
    pt = progress_100_point(results, region)
    if pt is None:
        pt = PROGRESS_100_FALLBACK_FRAC
        logger.info("%s 未认出 100 数字，按实测比例点兜底 %s", LOG_TAG, PROGRESS_100_FALLBACK_FRAC)
    else:
        logger.info("%s 点 100 进度节点 @ 比例 %s", LOG_TAG, (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return False, "100 进度节点点击失败（前台归属闸拒绝/坐标异常）"
    if not _sleep(stop_check, ACTION_COOLDOWN_SEC):
        return False, "用户停止"
    after = _scan(logger, hwnd)[0]
    texts = y._texts(after)
    if y._hit(texts, y.REWARD_POPUP_TEXTS) or y._hit(texts, y.BLANK_CLOSE_TEXTS):
        y._dismiss_popups(logger, hwnd, stop_check)
        return True, "100 进度奖励已领取"
    # 点一下不保证有浮层：很可能今日未到 100 或已经领过，不当失败
    return True, "已点 100 进度节点（未见领奖浮层：未到 100 或今日已领）"


# ── 入口 ────────────────────────────────────────────────────────────────────

def load_daily_step(logger: Optional[logging.Logger] = None) -> Optional[dict]:
    """取 `flow_configs.json` 里 `NSHM_DAILY` 的 `nshm_daily` 步骤（无则 None）。

    返回 None 表示流程没配 / `enabled:false` / 没有该步骤：调用方据此退回旧的
    「只跑游历」路径（老配置不塌），别当失败处理。
    """
    try:
        from .foreground_flow_runner import _load_flow_config

        cfg = _load_flow_config(FLOW_KEY) or {}
    except Exception as exc:  # noqa: BLE001 - 配置读不出来按「未配置」处理
        if logger is not None:
            logger.warning("%s 读取流程配置 %s 失败: %s", LOG_TAG, FLOW_KEY, exc)
        return None
    if not cfg or cfg.get("enabled", True) is False:
        return None
    for step in cfg.get("steps") or []:
        if isinstance(step, dict) and str(step.get("action") or "") == DAILY_ACTION:
            return dict(step)
    return None


def run_daily_board(
    logger: logging.Logger,
    hwnd: int,
    step: Optional[dict] = None,
    *,
    scales=None,
    confidences=None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """逆水寒「日课」看板：主世界 → 青崖书 → 逐卡推进 → 领取 → 100 进度 → 回大世界。

    返回 (是否成功, 说明)。子任务没有固定先后：每一轮都重新读板、按
    `plan_next_action` 现挑一个动作，所以「先刷到哪个就做哪个」是自然结果。
    """
    step = dict(step or load_daily_step(logger) or {})
    y = _youli()
    try:
        timeout = max(60.0, float(step.get("timeout_sec") or DEFAULT_TIMEOUT_SEC))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SEC
    deadline = time.time() + timeout

    rect = y._rect(hwnd)
    if not rect:
        return False, "窗口区域取不到（最小化/句柄失效），无法开始日课"
    if _stopped(stop_check):
        return False, "用户停止"

    ok, detail = _ensure_board(logger, hwnd, step, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "打开青崖书", detail, _scan(logger, hwnd)[0])
        return False, detail

    try:
        max_rounds = max(1, int(step.get("max_rounds") or DEFAULT_MAX_ROUNDS))
    except (TypeError, ValueError):
        max_rounds = DEFAULT_MAX_ROUNDS
    allow_refresh = bool(step.get("refresh_unknown_cards", True))

    done_titles: set = set()
    tried_refresh: set = set()
    claims = 0
    notes: List[str] = []
    unknown: List[str] = []
    rounds = 0
    while rounds < max_rounds:
        rounds += 1
        if _stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            y._record_failure(
                logger, hwnd, "日课轮次", f"超过总预算 {timeout:.0f}s", [],
            )
            return False, f"日课超过总预算（{timeout:.0f}s，已领 {claims} 次）"
        board = read_board(logger, hwnd)
        if board is None:
            return False, "读不到青崖书看板（OCR/截图失败）"
        if not board["is_board"]:
            ok, detail = _ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "回看板", detail, board["results"])
                return False, f"当前不在青崖书看板，且回不来：{detail}"
            continue

        action, slot = plan_next_action(board["cards"], done_titles, tried_refresh,
                                        allow_refresh=allow_refresh)
        if action == "done":
            break

        if action == "claim":
            card = board["cards"][slot]
            ok, detail = _claim_one(logger, hwnd, rect, card, stop_check)
            if not ok:
                return False, detail
            claims += 1
            continue

        if action == "youli":
            ok, detail = _do_youli(logger, hwnd, step, stop_check)
            # 无论成败都记下来：失败还反复重跑会吃掉整个预算
            done_titles.add("游历")
            notes.append(f"游历{'完成' if ok else '失败'}（{detail}）")
            if not ok:
                logger.warning("%s 游历子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = _ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                return False, f"游历后回不到青崖书：{back_detail}"
            continue

        if action == "moments":
            ok, detail = _do_moments(logger, hwnd, step, rect, stop_check)
            done_titles.add("朋友圈")
            notes.append(f"朋友圈{'完成' if ok else '失败'}（{detail}）")
            if not ok:
                logger.warning("%s 朋友圈子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = _ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                return False, f"朋友圈后回不到青崖书：{back_detail}"
            continue

        if action == "refresh":
            card = board["cards"][slot]
            tried_refresh.add(int(slot))
            ok, detail, _new_title = _refresh_card(
                logger, hwnd, rect, card, stop_check)
            if ok:
                notes.append(f"刷新卡{slot + 1}：{detail}")
                continue
            unknown.append(f"卡{slot + 1}「{card.get('title') or '未识别'}」")
            logger.info("%s 卡%d 刷不了：%s", LOG_TAG, slot + 1, detail)
            continue

        break  # 未预期的动作名：退出循环，按已有结果收口

    # 收尾：再统一领一轮（子任务完成/刷新出来的卡此时都可领）
    try:
        claim_rounds = max(1, int(step.get("max_claim_rounds") or DEFAULT_CLAIM_ROUNDS))
    except (TypeError, ValueError):
        claim_rounds = DEFAULT_CLAIM_ROUNDS
    for _ in range(claim_rounds):
        if _stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            break
        board = read_board(logger, hwnd)
        if board is None or not board["is_board"]:
            break
        target = next((c for c in board["cards"] if c.get("claimable")), None)
        if target is None:
            break
        ok, detail = _claim_one(logger, hwnd, rect, target, stop_check)
        if not ok:
            return False, detail
        claims += 1

    progress_ok, progress_detail = _claim_progress_100(logger, hwnd, rect, stop_check)

    ok, detail = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "回大世界", detail, _scan(logger, hwnd)[0])
        return False, detail

    parts = [f"领取 {claims} 次"]
    parts.extend(notes)
    if unknown:
        parts.append("刷不掉/不认识：" + "、".join(unknown))
    if progress_ok:
        parts.append(progress_detail)
    else:
        parts.append(f"100 进度节点未点成（{progress_detail}）")

    # 一次都没领到、也没有任何子任务跑成 → 如实失败（不把空跑写成成功）
    did_anything = claims > 0 or any("完成" in n for n in notes)
    summary = "日课完成：" + "；".join(parts)
    if not did_anything:
        y._record_failure(logger, hwnd, "日课整体", summary, [])
        return False, "日课没有产生任何收益：" + "；".join(parts)
    return True, summary
