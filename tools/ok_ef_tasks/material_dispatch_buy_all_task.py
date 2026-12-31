# -*- coding: utf-8 -*-
"""物资调度全买——ok_tasks 自定义任务，升级免疫。

用户口径（2026-12-26）：终末地主界面 Y 打开地区建设 → 物资调度 →「稳定需求物资」
里截图列出的道具全买；武陵那两个字左边切换地区后，四号谷地同样全买。
卖场每周一 04:00 清空超出上限的调度券（玩家口径的「每周日清空」），所以要在周末
清空前把溢出调度券花掉；GameAuto 调度层把本任务挂在清空前 48 小时窗口。

实现方式（复用上游已验证的购买链路）：
- 继承 Common（BaseEfTask 的 ensure_main / to_model_area / plus_max / wait_pop_up）；
- 进入物资调度后切到「稳定需求物资」，滚到顶；
- 在卡片区 OCR 找「购物白名单」命中的商品名 → 点开购买弹窗 → 加号点满 →
  确认购买 → 等购买成功弹窗 → 重新扫描；
- 商品买空后游戏把卡片原地置灰标「售罄 / 库存 0」（名字仍在卡片区、仍命中白名单），
  页面后置进「已售罄」分区后看到该分区标题（或连续滚动画面不变）即认为该地区买完；
  同列卡片上方读到「售罄」/「库存 0」证据的直接不进候选（2026-12-27 #1073）；
- 同一名字的多档折扣卡（如武陵刻写券 / 武陵精锻助剂）会逐张买空；
- 点开卡片没出现确认购买按钮时：先用重扫结果复核该卡是否已售罄（库存 0/售罄标记）
  → 是则记跳过继续买下一张；没读到售罄证据则记「未能确认可购」继续试别的卡，
  但该地区收口时仍判 FAIL（可能调度券不足，不把没买成当买完）；
- 点「确认购买」后没等到成功弹窗（2026-12-27 复盘）：实况是「点了既不弹成功窗、也不关
  购买弹窗、调度券一分没扣」，同一坐标前 5 笔都成、第 6 笔没反应 —— 偶发丢点击和游戏侧
  静默拒绝都是这个现象。所以先复核购买弹窗和确认按钮是否还在，还在就**原地再点一次**
  （间隔 ~1s）；两次都等不到才判「未成交」，立即截图 + 整屏 OCR 把游戏原话写进日志
  （toast 只留 2~3 秒，等满 15 秒再取证就什么都没有），然后跳过这张卡继续买下一张；
  该地区收口时把未成交张数计进 FAIL，让下批重试——不再一张卡没点动就废掉整区剩余项目；
- 一个地区失败仍继续另一个地区，只有两个地区都无剩余目标、无未确认可购卡、无未成交卡
  才 SUCCESS。

结果标记：`MaterialDispatchBuyAllTask:MaterialDispatchResult:SUCCESS/FAIL`。
ok-ef 的 -e 单次任务失败也会以 0 退出并打印 Successfully Executed Task，
所以 GameAuto 调度层只认本次运行之后的 SUCCESS 标记（与战争回响同款）。

配置 `购物白名单`：默认 = 2026-12-26 截图里的全部道具名（按字面量或正则匹配）；
支持逗号分隔字符串或列表；留空回退默认清单。

使用：ok-ef 任务列表单独运行「物资调度全买」；或由 GameAuto 的
`EF_MATERIAL_DISPATCH` 周期流程自动拉起（`-t MaterialDispatchBuyAllTask -e`）。
"""

import re

from src.core.sequence_parser import parse_sequence_list
from src.data.FeatureList import FeatureList as fL
from src.data.world_map import areas_list
from src.tasks.mixin.common import Common, edit_distance

# ok-ef 启动加载 ok_tasks 时顺带装上登录活动页兜底（周年庆典月卡全屏页，2026-12-30）：
# 包在 GameFlowMixin.is_main 上，本任务与上游 DailyTask 都受益。ok_tasks 裸文件模式走
# sys.path 同级 import，插件模式走同包相对 import；离线单测无此文件时跳过不影响任务。
try:
    from .endfield_login_guard import install_login_guard as _install_login_guard
except ImportError:
    try:
        from endfield_login_guard import install_login_guard as _install_login_guard
    except ImportError:  # 兜底模块未同步/离线测试

        _install_login_guard = None
if _install_login_guard is not None:
    _install_login_guard()

RESULT_PREFIX = "MaterialDispatchBuyAllTask:MaterialDispatchResult:"
CFG_SHOP_WHITELIST = "购物白名单"

# 2026-12-26 用户截图清单（按截图顺序：武陵 → 四号谷地）。
# 注意：截图未包含武陵「人文物产」，默认清单不买；要买可在任务配置里自行加。
DEFAULT_SHOPPING_LIST = [
    # ── 武陵：日用消耗（截图 3）──
    "武陵刻写券",
    "正本补元汤剂",
    "锦素炒饭",
    "潘师傅蛋羹",
    "陈皮拌笋",
    "蓄石秘剂",
    "洗灾秘剂",
    "回响秘剂",
    # ── 武陵：工业货品（截图 5）──
    "武陵精锻助剂",
    "新锐武陵探物器",
    "新锐武陵罗盘",
    "武陵塔晶探针",
    # ── 四号谷地：日用消耗（截图 11）──
    "谷地刻写券",
    "附术铁瓶",
    "雅各布的遗产",
    "手撕虫肉",
    "星融果冻",
    "雾火之花",
    "软骨饼干",
    # ── 四号谷地：工业货品（截图 13）──
    "新锐谷地探物器",
    "新锐谷地罗盘",
    # ── 四号谷地：人文物产（截图 13）──
    "髓质相机",
    "星门锁",
    "冲浪大赛门票",
    "耶尔什微风",
    "浪潮海石",
    "塞梦珂披巾",
    "前沿瞭望",
]

# 采购顺序：与截图一致先武陵、切地区后四号谷地；不受全局地区范围影响。
TARGET_AREAS = ("武陵", "四号谷地")

# 商品卡片区（窗口比例，不含顶部页签/左侧分类栏；覆盖稳定需求物资卡片；滚动后复用）。
SHOP_CONTENT_AREA = (0.05, 0.20, 0.90, 0.90)
# 购买弹窗右下「确认购买」按钮区域（与上游 buy() 同框，模板 skip_dialog_confirm）。
PURCHASE_CONFIRM_BOX = (0.825, 0.793, 0.851, 0.843)
# 单地区最多购买次数 / 最多滚动次数，防 UI 卡死造成死循环。
MAX_PURCHASES_PER_AREA = 120
MAX_SHOP_SCROLLS = 40
# 滚轮步长：负值向下，-2 约一行以内的重叠滚动，避免跨行漏看；向上用大值回顶。
SCROLL_POINT = (0.5, 0.55)
SCROLL_DOWN_STEP = -2
SCROLL_UP_STEP = 40
# 「已售罄」分区关键词（OCR 容错：允许 1 个编辑距离误识）。
SOLD_OUT_KEYWORD = "已售罄"
# 「售罄」的卡片标记（卡片置灰后的「-售罄-」/「售罄」）与库存文本前缀。
SOLD_OUT_CARD_MARK = "售罄"
STOCK_KEYWORD = "库存"
# 商品名框在卡片底部；同列卡片上方 [name_y - 0.28H, name_y - 0.06H] 是库存/售罄标记区
# （1920×1080 实测：名 y≈538，库存 y≈310，售罄戳 y≈415；下一行名 y≈858，行距 320px 不会串行）。
CARD_MARK_ABOVE_FRAC = 0.28
CARD_MARK_BELOW_FRAC = 0.06
# 单地区最多跳过（售罄/不可购）次数，防重复点同一张卡造成死循环。
MAX_SKIPS_PER_AREA = 60
# 点「确认购买」后等成功弹窗的分段超时（秒），2026-12-27 卡死复盘后定：
# 实测买成时弹窗最慢 1.9s 就出来（14:59 那笔 0.2s、19:10 那几笔 1.4~1.9s），所以首段
# 只等 2.5s——把取证时机留在点击后 2.5s 左右，才捞得到一闪而过的 toast；首段落空且
# 确认按钮还在就间隔 1s 重点一次，第二段给足 12s。
CONFIRM_WAIT_FIRST = 2.5
CONFIRM_RETRY_SLEEP = 1.0
CONFIRM_WAIT_RETRY = 12


def _skip_problem_text(uncertain_skips, unpurchased):
    """地区收口时「没买全」的人话描述；两项都为 0 返回空串。"""
    parts = []
    if uncertain_skips:
        parts.append(f"{uncertain_skips} 张未能确认可购（无确认按钮且未见售罄标记，可能调度券不足）")
    if unpurchased:
        parts.append(f"{unpurchased} 张确认购买两次未成交（已截图取证）")
    return "、".join(parts)


def _compact(text):
    """商品名归一化：去掉空白与装饰标点，便于 OCR 容错匹配。"""
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", str(text or "")).lower()


def _box_center_y(box):
    return float(box.y) + float(box.height) / 2.0


def _box_key(box):
    """同一地区内识别一张卡片的键（名字 + 列位置）；纵向滚动不改变列，可跨滚动沿用。"""
    return (
        _compact(getattr(box, "name", "")),
        int(round(float(box.x) / 16.0)),
    )


def card_sold_out_evidence(name_box, boxes, screen_height):
    """name_box 所在卡片的同列上方是否有「售罄」或「库存 0」OCR 证据。

    纯函数（不碰设备），便于单测：以 OCR 框为准——同列 x 区间重叠且落在商品名上方
    卡片标记区 [name_y-0.28H, name_y-0.06H] 内的「售罄」文字或「库存 0」。
    游戏卖空的卡仍留在原位、名字仍命中白名单，只靠名字会点了又点（12-27 实况）。
    """
    if not _compact(getattr(name_box, "name", "")):
        return False
    y0 = _box_center_y(name_box)
    nx0 = float(name_box.x)
    nx1 = nx0 + float(name_box.width)
    top = y0 - screen_height * CARD_MARK_ABOVE_FRAC
    bottom = y0 - screen_height * CARD_MARK_BELOW_FRAC
    for box in boxes:
        if box is name_box:
            continue
        text = _compact(getattr(box, "name", ""))
        if not text:
            continue
        by = _box_center_y(box)
        if not (top <= by <= bottom):
            continue
        bx0 = float(box.x)
        bx1 = bx0 + float(box.width)
        overlap = min(nx1, bx1) - max(nx0, bx0)
        if overlap < 0.25 * min(nx1 - nx0, bx1 - bx0):
            continue
        if SOLD_OUT_CARD_MARK in text:
            return True
        if text.startswith(STOCK_KEYWORD):
            digits = re.search(r"\d+", text)
            if digits and int(digits.group()) == 0:
                return True
    return False


class MaterialDispatchBuyAllTask(Common):
    """把 2026-12-26 截图清单里的物资调度商品全买（武陵 + 四号谷地）。

    类名是本任务对调度层的契约：GameAuto 用 `-t MaterialDispatchBuyAllTask -e` 点名，
    改名会打断跨仓库契约。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "物资调度全买"
        self.description = (
            "地区建设→物资调度→稳定需求物资：把购物白名单（默认=2026-12-26 截图）"
            "里的商品逐张买空，依次处理武陵与四号谷地。建议每周一 04:00 清空溢出"
            "调度券前的周末窗口执行；买空的商品会自动归入「已售罄」分类。"
        )
        # 只保留本任务需要的配置，不继承 RegionalBuildTask 的据点兑换/买卖货等选项。
        self.default_config = {CFG_SHOP_WHITELIST: list(DEFAULT_SHOPPING_LIST)}
        self.config_description = {
            CFG_SHOP_WHITELIST: (
                "默认是 2026-12-26 截图清单（武陵+四号谷地，按字面量或正则匹配）；"
                "支持逗号分隔字符串或列表；同名的多档折扣卡会逐张买空；留空回退默认清单。"
            ),
        }
        self._bought = 0
        self._problems = []

    # ── 入口 ────────────────────────────────────────────────
    def run(self):
        self._bought = 0
        self._problems = []
        self.info_set("current_task", "material_dispatch_buy_all")
        ok = False
        try:
            self.ensure_main(time_out=420)
            patterns = self._compile_patterns()
            self.log_info(
                f"物资调度全买开始：地区={'、'.join(TARGET_AREAS)}，白名单={len(patterns)} 条"
            )
            for area in TARGET_AREAS:
                if area not in areas_list:
                    self.log_warning(f"地区不存在，跳过: {area}")
                    continue
                if not self._process_area(area, patterns):
                    self._problems.append(area)
            ok = not self._problems
        except Exception as exc:  # noqa: BLE001 - 任务异常必须落 FAIL 标记
            self.log_error(f"物资调度全买异常: {exc}")
            self._problems.append(str(exc))
        finally:
            if self._problems:
                self.log_error(f"物资调度全买未完成: {'、'.join(self._problems)}")
            self.log_info(RESULT_PREFIX + ("SUCCESS" if ok else "FAIL"))
        return ok

    # ── 地区 / 商店流程 ───────────────────────────────────────
    def _process_area(self, area, patterns):
        self.log_info(f"进入 {area} 物资调度")
        if not self.to_model_area(area, "物资调度"):
            self.log_error(f"无法进入 {area} 物资调度")
            return False
        # 切到「稳定需求物资」（当前在弹性需求物资时会切换，已在稳定页时点击无副作用）
        tab_clicked = self.wait_click_ocr(
            match=self.lang.daily_buy_mixin.stable_materials_tab,
            box=self.box.left,
            time_out=5,
            after_sleep=0.5,
        )
        if not tab_clicked:
            self.log_error(f"{area} 未找到「稳定需求物资」页签")
            self.safe_back(feature=fL.transaction_overview, once_time_out=3)
            return False
        self.wait_ui_stable(refresh_interval=0.2)
        ok = self._buy_all_in_shop(area, patterns)
        # 回到地区建设总览，to_model_area 才能识别当前地区并点「切换」去另一个地区。
        self.safe_back(feature=fL.transaction_overview, once_time_out=3)
        return ok

    def _compile_patterns(self):
        """读取购物白名单 → 编译正则；空清单回退默认截图清单。"""
        raw = parse_sequence_list(self.config.get(CFG_SHOP_WHITELIST, []))
        if not raw:
            raw = list(DEFAULT_SHOPPING_LIST)
        patterns = []
        for entry in raw:
            text = str(entry).strip()
            if not text:
                continue
            try:
                patterns.append(re.compile(text))
            except re.error:
                patterns.append(re.compile(re.escape(text)))
        if not patterns:
            patterns = [re.compile(re.escape(name)) for name in DEFAULT_SHOPPING_LIST]
        return patterns

    def _scroll_to_top(self):
        """把商品列表滚到顶（切换 tab/地区后列表可能保留旧滚动位置）。"""
        self.scroll_relative(SCROLL_POINT[0], SCROLL_POINT[1], SCROLL_UP_STEP)
        self.sleep(0.4)
        self.wait_ui_stable(refresh_interval=0.2)

    def _buy_all_in_shop(self, area, patterns):
        """从列表顶部边买边向下滚，直到看到「已售罄」分区或滚到底。"""
        self._scroll_to_top()
        last_signature = None
        stale_scrolls = 0
        scrolls = 0
        area_bought = 0
        skipped_sold_out = 0
        uncertain_skips = 0
        unpurchased = 0
        skip_keys = set()  # 本地区已判定跳过的卡片键（名字 + 列位置，纵向滚动不变）
        while True:
            boxes = self._scan_shop_boxes()
            if not boxes and scrolls == 0:
                # 页面卡在别处/OCR 完全没读出内容时不能当「已无目标」放行，否则会假成功。
                self.log_error(f"{area} 物资调度页面未识别到任何商品内容")
                return False
            targets = self._active_target_boxes(boxes, patterns, skip_keys)
            if targets:
                good = targets[0]
                outcome, fresh_boxes = self._buy_one(good)
                if outcome == "bought":
                    area_bought += 1
                    self._bought += 1
                    if area_bought > MAX_PURCHASES_PER_AREA:
                        self.log_error(f"{area} 购买次数超过上限 {MAX_PURCHASES_PER_AREA}，停止以免死循环")
                        return False
                    continue  # 买空后卡片会移位/归入已售罄，必须重新扫描
                if outcome == "unavailable":
                    # 点开没弹确认购买：游戏把卖空的卡原地置灰（可能是同名多档卡里卖空的前一档）。
                    # 有售罄/库存 0 证据 → 跳过这张继续买后面的；读不到证据 → 记不确定并继续，
                    # 但地区收口时仍判失败（可能是调度券不足，不能当买完）。
                    if self._is_sold_out_card(good, fresh_boxes or []):
                        skipped_sold_out += 1
                        self.log_info(f"跳过已售罄卡: {getattr(good, 'name', '')}（库存 0/售罄标记）")
                    else:
                        uncertain_skips += 1
                        self.log_warning(
                            f"未能确认可购，跳过继续: {getattr(good, 'name', '')}"
                            "（无确认购买按钮且没读到售罄/库存 0，可能调度券不足或售罄漏识）"
                        )
                    skip_keys.add(_box_key(good))
                    if skipped_sold_out + uncertain_skips + unpurchased > MAX_SKIPS_PER_AREA:
                        self.log_error(f"{area} 跳过次数超过上限 {MAX_SKIPS_PER_AREA}，停止以免死循环")
                        return False
                    continue
                if outcome == "not_purchased":
                    # 确认购买点了两次都没成交（已截图取证）。一张卡没点动不该废掉本区
                    # 后面十几项，所以记跳过继续买；收口时计入 FAIL 让下批重试。
                    unpurchased += 1
                    skip_keys.add(_box_key(good))
                    self.log_warning(
                        f"未成交，跳过继续: {getattr(good, 'name', '')}（已存帧+OCR 取证）"
                    )
                    if skipped_sold_out + uncertain_skips + unpurchased > MAX_SKIPS_PER_AREA:
                        self.log_error(f"{area} 跳过次数超过上限 {MAX_SKIPS_PER_AREA}，停止以免死循环")
                        return False
                    continue
                self.log_error(f"{area} 购买失败，停在: {getattr(good, 'name', '')}")
                return False
            if self._sold_out_header_y(boxes) is not None:
                problems = _skip_problem_text(uncertain_skips, unpurchased)
                if problems:
                    self.log_error(
                        f"{area} 已到「已售罄」分区，但仍有 {problems}，不能确认已买完（下批重试）"
                    )
                    return False
                self.log_info(
                    f"{area} 已到「已售罄」分区，目标商品已买完"
                    f"（本次 {area_bought} 次购买，跳过售罄卡 {skipped_sold_out} 张）"
                )
                return True
            signature = self._box_signature(boxes)
            if signature == last_signature:
                stale_scrolls += 1
                if stale_scrolls >= 2:
                    problems = _skip_problem_text(uncertain_skips, unpurchased)
                    if problems:
                        self.log_error(
                            f"{area} 已滚到底但仍有 {problems}，不能确认已买完（下批重试）"
                        )
                        return False
                    self.log_info(f"{area} 已滚到底且无目标商品（本次 {area_bought} 次购买）")
                    return True
            else:
                stale_scrolls = 0
            last_signature = signature
            if scrolls >= MAX_SHOP_SCROLLS:
                self.log_error(f"{area} 已滚动 {MAX_SHOP_SCROLLS} 次仍未到「已售罄」，停止")
                return False
            self.scroll_relative(SCROLL_POINT[0], SCROLL_POINT[1], SCROLL_DOWN_STEP)
            self.sleep(0.5)
            self.wait_ui_stable(refresh_interval=0.2)
            scrolls += 1

    def _scan_shop_boxes(self):
        """OCR 当前视口内的商品卡片区；匹配与过滤在各调用方完成。"""
        return self.ocr(
            x=SHOP_CONTENT_AREA[0],
            y=SHOP_CONTENT_AREA[1],
            to_x=SHOP_CONTENT_AREA[2],
            to_y=SHOP_CONTENT_AREA[3],
            log=True,
        )

    def _active_target_boxes(self, boxes, patterns, skip_keys=None):
        """返回「已售罄」分区标题之上、命中购物白名单且可购的商品名框（按阅读顺序）。

        排除：已售罄分区内、本视口已跳过（skip_keys）、同列上方有售罄/库存 0 证据的卡。
        """
        skip_keys = skip_keys or set()
        header_y = self._sold_out_header_y(boxes)

        def _excluded(box):
            if header_y is not None and _box_center_y(box) >= header_y:
                return True  # 已售罄分区里的同名卡不买
            if _box_key(box) in skip_keys:
                return True
            return self._is_sold_out_card(box, boxes)

        candidates = []
        for box in boxes:
            text = str(getattr(box, "name", "") or "")
            if not text or _excluded(box):
                continue
            if self._matches_target(text, patterns):
                candidates.append(box)
        if not candidates:
            # 正则没命中时再用归一化 + 编辑距离 1 兜底（OCR 把名字认错/加标点）
            for box in boxes:
                text = str(getattr(box, "name", "") or "")
                if not text or _excluded(box):
                    continue
                if self._fuzzy_matches_target(text, patterns):
                    candidates.append(box)
        return sorted(
            candidates,
            key=lambda b: (round(_box_center_y(b) / max(self.height * 0.035, 1.0)), b.x),
        )

    def _is_sold_out_card(self, name_box, boxes):
        """商品名框所在卡片是否已有售罄/库存 0 的 OCR 证据。"""
        return card_sold_out_evidence(name_box, boxes, self.height)

    def _matches_target(self, text, patterns):
        for pattern in patterns:
            try:
                if pattern.search(text):
                    return True
            except (re.error, TypeError):
                continue
        return False

    def _fuzzy_matches_target(self, text, patterns):
        compact = _compact(text)
        if not compact:
            return False
        for pattern in patterns:
            target = _compact(pattern.pattern)
            if not target:
                continue
            if compact == target:
                return True
            if len(target) >= 4 and (target in compact or compact in target):
                return True
            if len(target) >= 4 and edit_distance(compact, target, max_distance=1) is not None:
                return True
        return False

    def _sold_out_header_y(self, boxes):
        """找「已售罄」分区标题的 y 中心；看不到返回 None。

        只认带「已」的三字标题（含 1 距错字/前缀误识），不认卡片里的「售罄」戳——
        截短到 2 字的 edit_distance 也能匹配，会把卖空的卡片当成区间标题、把后面
        所有候选全排掉并误判本区已买完（假成功）。
        """
        for box in boxes:
            compact = _compact(getattr(box, "name", ""))
            if not compact:
                continue
            if SOLD_OUT_KEYWORD in compact:
                return _box_center_y(box)
            head = compact[: len(SOLD_OUT_KEYWORD)]
            if len(head) == len(SOLD_OUT_KEYWORD) and edit_distance(
                head, SOLD_OUT_KEYWORD, max_distance=1
            ) is not None:
                return _box_center_y(box)
        return None

    @staticmethod
    def _box_signature(boxes):
        """当前视口 OCR 结果的轻量指纹（判断滚到底/画面不再变化）。"""
        return tuple(
            sorted((str(getattr(b, "name", "") or ""), round(b.y / 8), round(b.x / 8)) for b in boxes)
        )

    def _buy_one(self, good):
        """点开一张目标商品卡 → 点满数量 → 确认购买 → 等成功弹窗。

        确认后没等到弹窗时的处理（2026-12-27 复盘）：先复核购买弹窗和确认按钮是否还在，
        还在就原地**再点一次**（间隔 ~1s），两次都等不到才算未成交。实况是点击后既没弹
        成功窗、也没关购买弹窗、调度券一分没扣，同一坐标前 5 笔都成、第 6 笔没反应——
        偶发丢点击和游戏侧静默拒绝都长这样，重点一次能盖掉前者。

        返回 (outcome, fresh_boxes)：
        - "bought"：本次买成，弹窗已关、界面已稳；
        - "unavailable"：点开后没出现确认购买按钮（卡片已售罄/不可购/调度券不足），
          已关掉弹窗并重扫，fresh_boxes 交给上层复核售罄证据；
        - "not_purchased"：确认购买点了两次都没成交，已截图 + 整屏 OCR 取证并关掉弹窗，
          fresh_boxes 交给上层跳过这张卡继续买（地区收口时仍判 FAIL）。
        """
        name = getattr(good, "name", "")
        self.click(good)
        can_buy = self.wait_feature(
            feature=fL.skip_dialog_confirm,
            box=self.box_of_screen(*PURCHASE_CONFIRM_BOX),
            time_out=2,
            raise_if_not_found=False,
        )
        if not can_buy:
            # 没出现确认购买按钮：多半是买到卖空的卡（游戏把卖空的卡原地置灰，名字
            # 仍命中白名单），也可能调度券不足；关掉弹窗交给上层按售罄证据决定
            # 跳过继续还是判失败——不能一刀切把整区判死（2026-12-27 #1073）。
            self.back()
            self.sleep(0.3)
            self.wait_ui_stable(refresh_interval=0.2)
            self.log_info("未出现确认购买按钮（卡片售罄或调度券不足），复核售罄标记")
            return "unavailable", self._scan_shop_boxes()
        if not self.plus_max():
            self.log_warning("未找到加号按钮，按当前数量确认购买")
        else:
            self.log_info("已点满购买数量")
        self.click(can_buy)
        if self.wait_pop_up(time_out=CONFIRM_WAIT_FIRST):
            self.wait_ui_stable(refresh_interval=0.2)
            self.log_info(f"已购买: {name}")
            return "bought", None
        # 第一次没等到：只有「弹窗还在、确认按钮还在」才重点。按钮不见了说明购买弹窗
        # 已经关了（可能已成交只是漏识弹窗），这时再点原坐标会落到商店列表上误开别的卡。
        again = self.wait_feature(
            feature=fL.skip_dialog_confirm,
            box=self.box_of_screen(*PURCHASE_CONFIRM_BOX),
            time_out=1,
            raise_if_not_found=False,
        )
        # 取证要赶在 toast 消失之前：确认后 2.5s 落空就先存一帧 + 整屏 OCR，再谈重点。
        self._dump_untraded_evidence(good)
        if again:
            self.log_warning(
                f"确认购买后 {CONFIRM_WAIT_FIRST}s 未见成功弹窗，原地重点一次: {name}"
            )
            self.sleep(CONFIRM_RETRY_SLEEP)
            self.click(again)
            if self.wait_pop_up(time_out=CONFIRM_WAIT_RETRY):
                self.wait_ui_stable(refresh_interval=0.2)
                self.log_info(f"重点一次后买成: {name}")
                return "bought", None
        else:
            self.log_warning(
                f"确认购买后未见成功弹窗，且确认按钮已消失（可能已成交/漏识弹窗）: {name}"
            )
        # 两次都没成交（或弹窗已关但看不到成功窗）：按未成交处理，不清零证据、不判整区死。
        self.log_error(f"确认购买两次仍未成交: {name}")
        self.back()
        self.sleep(0.3)
        self.wait_ui_stable(refresh_interval=0.2)
        return "not_purchased", self._scan_shop_boxes()

    def _dump_untraded_evidence(self, good):
        """未成交取证：存一帧 + 整屏 OCR，把游戏原话（含一闪而过的 toast）写进日志。

        2026-12-27 两次卡死都停在「购买商品」弹窗、确认按钮仍亮、调度券没扣，日志里却
        没有任何游戏侧文案——因为旧逻辑等满 15s 才判失败，那时 toast 早就消失了。
        """
        name = getattr(good, "name", "") or "unknown"
        try:
            self.screenshot(f"untraded_{name}")
        except Exception as exc:  # noqa: BLE001 - 取证失败不能拖垮任务
            self.log_warning(f"[未成交取证] 截图失败: {exc}")
        try:
            boxes = self.ocr(log=False)
        except Exception as exc:  # noqa: BLE001
            self.log_warning(f"[未成交取证] OCR 失败: {exc}")
            return
        texts = []
        for box in boxes or []:
            text = str(getattr(box, "name", "") or "").strip()
            if text:
                texts.append(text)
        self.log_warning(
            f"[未成交取证] {name} 屏幕文字: "
            + (" / ".join(texts) if texts else "（未识别到任何文字）")
        )
