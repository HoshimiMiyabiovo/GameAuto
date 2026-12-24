# -*- coding: utf-8 -*-
"""逆水寒手游 战令每日领取回归（2026-12-12 建立）。

覆盖 `runtime/nshm_battle_pass.py`：

1. `detect_page`：主世界 / 任务页 / 琳琅奖励页 / 升级横幅 / 恭喜获得 五类判定，
   全部用 12-12 六张实机截图的 onnxocr v6 真实输出；单 HUD 锚点不算主世界、
   两页签特征打平判「其它页签」、遮罩优先于页面；
2. `find_label`：精确匹配不误点「任务进度12轮」「领取3轮」、语义边界、取高置信；
3. `daily_cap_reached`：页脚「获取数 N/N」；
3b. 页脚读数：`daily_reward_progress` / `weekly_exp_capped` + 12-13 空态帧
   （「获取数 0/5」+「周经验上限 35000/35000」）；
4. 全链路：主世界 → F4 → 任务页签 → 一键领取（升级横幅自己淡出）→ 琳琅奖励
   页签 → 一键领取（恭喜获得，点空白关）→ ESC 回主世界；
5. 幂等（今日已领完零领取点击）、战令页已开着不按 F4、F4 开页慢不重按 toggle、
   F4 被吞后兜底点顶栏「战令」、F4 被吞且图标读不到 / 开出别的页面 → 诚实失败并取证；
6. 领取异常：点了没反馈（含 12-13 空态帧：周经验上限已满 / 页脚 0/5 判暂无可领
   并跳过；两条证据都读不到时仍判失败）、邮箱积压「提示」确认框（点「确定」，
   关不掉才失败）、点满上限按钮仍在、今日获取数已满、升级横幅与恭喜获得关不掉；
7. 回主世界：ESC 按满仍不回 → 失败；主世界里绝不按 ESC；
8. 停止 / 窗口死亡 / 非管理员 / 窗口丢失 / 不在前台 / 点击被拦 / 总预算耗尽；
9. 控制器接线：默认配置 + 启动后钩子的成败与停止收口；
10. 真机帧回放（显式开关）：`GAMEAUTO_NSHM_REAL_FRAMES=1` 时才用真实 OCR 引擎
    跑 `data/artifacts/ref_nshm_battlepass_*_20261212.png`（六张截图按
    suite_page_judgement_policy 的命名约定另存，带 battlepass 前缀免得和逆水寒
    其它流程的参考帧撞名），帧不在或没开就 SKIP——默认快回归不为它付引擎冷启动的
    钱（本机实测引擎冷加载可能近 3 分钟），CI 机器也没有这些未入库的截图。

全部 mock，不碰真实窗口/鼠标/键盘。聊天行里的玩家昵称按「测试桩用假标识」
口径替换，界面文字与坐标照实机 OCR 原样。
"""

import inspect
import logging
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_battle_pass as bp  # noqa: E402
from game_auto.runtime import nshm_launcher as nl  # noqa: E402
from game_auto.settings.defaults import DEFAULT_APPS  # noqa: E402

FAILURES = []
W, H = 1920, 1080
# 测试专用 logger：失败路径上模块会打 WARNING/ERROR，断言看的是返回值与留痕，
# 不让这些日志经 lastResort 处理器刷到 stderr 淹没 PASS/FAIL
LOG = logging.getLogger("nshm_battle_pass_test")
LOG.setLevel(logging.CRITICAL)
# 模块真实的整窗扫描函数：run() 会把 bp._scan 换成桩，这里留一份原件给 _scan 自身的用例
REAL_SCAN = bp._scan


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


# ── 12-12 实机 OCR 帧 ──────────────────────────────────────────────────────
# (text, x, y[, conf])，坐标与置信度是 onnxocr v6 对六张 1920x1080 截图的真实输出。


def frame(*rows):
    """(text, x, y[, conf]) → 与 items_from_results 同构的条目（窗口贴 (0,0)）。"""
    raw = [
        {"text": text, "confidence": conf, "center": (x, y)}
        for text, x, y, *rest in rows
        for conf in [rest[0] if rest else 1.0]
    ]
    return nl.items_from_results(raw, 0, 0)


# 第 1 张：主世界 HUD。顶栏图标下的「江湖指引/呼吸/战令/寻珍/商城」小字实测读不到
MAIN = frame(
    ("菠萝农场·种植...", 238, 44, 0.99),
    ("寒棋杯", 1215, 60, 0.99),
    ("成熟后使用造型喷雾定", 248, 88),
    ("帮会频道：欢迎新朋友", 690, 83, 0.95),
    ("制外观", 164, 121),
    ("不同造型喷雾将随机不", 247, 153),
    ("30", 73, 177, 0.69),
    ("同外观", 166, 189),
    ("915,1320", 1743, 211, 0.96),
    ("进行", 1470, 249),
    ("0/5", 1858, 244),
    ("承影·弓Z", 1727, 749, 0.97),
    ("上马", 1838, 724),
    ("大轻功空格", 1855, 889),
    ("江湖频道：今晚开荒吗", 250, 917, 0.86),
    ("走起", 146, 949),
    ("[测试角色]获得了成就卡", 237, 986),
    ("99(28)级", 1085, 994),
    ("蝶翼引珍·翩跹", 206, 1019, 0.99),
    ("望", 703, 1036),
    ("冲刺左Shift", 1677, 1038),
)
# 假想帧：顶栏「战令」小字被读到了（兜底入口）
MAIN_WITH_ENTRY = MAIN + frame(("战令", 1437, 62, 0.9))

# 第 2 张：F4 后的默认落点——琳琅奖励页，没有可领（只有「琳琅进阶」）
REWARD = frame(
    ("N", 101, 58, 0.97), ("金玉馈", 232, 56), ("任务", 1787, 125),
    ("琳琅别册", 326, 294, 0.99), ("周经验上限33200/35000", 1160, 125),
    ("琳琅奖励", 1483, 124), ("琳琅战令", 101, 195), ("进阶", 516, 235, 0.99),
    ("86级", 1028, 225), ("琳琅经验：200/400", 1296, 209), ("购买等级", 1767, 238),
    ("月卡", 95, 292), ("30", 515, 287), ("级", 517, 324), ("品", 1019, 366),
    ("基础", 1019, 448), ("86", 1138, 522), ("进阶", 1018, 694), ("680", 1801, 741),
    ("进阶立得：", 1616, 795, 0.98), ("琳琅进阶", 1677, 879), ("琳琅商店", 394, 941),
    ("本期结束倒计时：12天9时", 1630, 943),
)

# 第 3 张：任务页签，右下有「一键领取」
TASKS = frame(
    ("N", 101, 56, 0.96), ("金玉馈", 232, 56), ("任务", 1786, 124),
    ("琳琅别册", 323, 295, 0.99), ("周经验上限33200/35000", 1160, 125),
    ("琳琅奖励", 1487, 124), ("琳琅战令", 101, 195), ("86级", 1027, 225),
    ("琳琅经验：200/400", 1283, 209), ("购买等级", 1766, 237), ("月卡", 95, 292),
    ("获取0/500风云令", 1238, 357), ("200", 1048, 395), ("任务进度12轮", 1209, 395),
    ("领取3轮", 1665, 374), ("本周", 1816, 459), ("完成0/5个游历事件", 1254, 464),
    ("240", 1048, 503), ("任务进度0轮", 1202, 502), ("领取1轮", 1665, 481),
    ("等级87可得", 638, 582), ("战胜周本首领或通关蛊阵0/2次", 1333, 570),
    ("领取12轮", 1663, 586), ("40", 1056, 611), ("任务进度0轮", 1203, 610),
    ("累计消耗活力60/300", 1265, 678), ("前往", 1665, 694), ("任务进度12轮", 1209, 717),
    ("赛季", 1818, 741, 0.98), ("获得0/50胜点", 1213, 785), ("任务进度0轮", 1202, 823),
    ("前往", 1665, 801), ("兑", 282, 942, 0.84), ("琳琅商店", 393, 941),
    ("今日青崖书推荐任务奖励获取数：2/5", 1225, 934), ("一键领取", 1657, 926),
)

# 第 4 张：点完任务页「一键领取」——升级横幅压在任务页上，右下按钮已消失
TASKS_LEVELUP = frame(
    ("N", 100, 57, 0.93), ("金玉馈", 233, 57), ("任务", 1788, 125),
    ("琳琅别册", 326, 292), ("周经验上限35000/35000", 1161, 127),
    ("琳琅奖励", 1486, 124), ("琳琅战令", 104, 195), ("91级", 1026, 223),
    ("琳琅经验：0/400", 1280, 209), ("购买等级", 1767, 237), ("91", 956, 307),
    ("月卡", 95, 292), ("累计消耗活力60/300", 1272, 355), ("任务进度12轮", 1210, 395),
    ("前往", 1664, 373), ("本周", 1815, 459), ("琳琅等级提升", 947, 486),
    ("获取0/500风云令", 1236, 464), ("任务进度15轮", 1208, 502), ("前往", 1665, 480),
    ("等级92可得", 638, 582), ("完成0/5个游历事件", 1253, 571), ("前往", 1665, 587),
    ("40", 1058, 610), ("任务进度1轮", 1202, 610), ("获得0/50胜点", 1211, 676),
    ("前往", 1664, 694), ("任务进度0轮", 1203, 717), ("赛季", 1817, 743),
    ("好感度赠礼3/6次", 1237, 785), ("前往", 1665, 802), ("任务进度1轮", 1201, 824),
    ("兑", 287, 943, 0.93), ("琳琅商店", 390, 941),
    ("今日青崖书推荐任务奖励获取数：2/5", 1226, 934),
)
# 横幅淡出后的任务页：第 4 张去掉横幅与它的大号等级数字
TASKS_DONE = [item for item in TASKS_LEVELUP if item["text"] not in ("琳琅等级提升", "91")]

# 第 5 张：升级后切到琳琅奖励页，右下出现「一键领取」（顶上那个 "4" 置信度 0.57，会被门槛滤掉）
REWARD_CLAIMABLE = frame(
    ("4", 100, 57, 0.57), ("金玉馈", 233, 56), ("任务", 1787, 125),
    ("琳琅别册", 324, 295, 0.99), ("周经验上限35000/35000", 1160, 125),
    ("琳琅奖励", 1485, 124), ("琳琅战令", 101, 195), ("进阶", 516, 236, 0.99),
    ("91级", 1028, 225), ("琳琅经验：0/400", 1281, 209), ("购买等级", 1768, 238),
    ("月卡", 95, 292), ("30", 515, 287), ("级", 517, 325), ("品", 1034, 367, 0.85),
    ("基础", 1033, 449), ("进阶", 1032, 694), ("680", 1805, 740),
    ("进阶立得：", 1241, 795, 0.99), ("琳琅进阶", 1304, 879), ("一键领取", 1690, 881),
    ("琳琅商店", 393, 941), ("本期结束倒计时：", 1560, 943), ("12天9时", 1760, 942),
)

# 第 6 张：领取后的「恭喜获得」模态
POPUP = frame(
    ("恭喜获得", 962, 357), ("38", 958, 492, 0.60), ("5万", 986, 548),
    ("获得了交子50000文", 234, 765), ("点击空白处关闭界面", 971, 1000),
)

# 2026-12-13 实机帧（flow_failures #786/#788/#791/#793 的 ocr_texts 原样）：日课没跑，
# 页脚「今日青崖书推荐任务奖励获取数：0/5」，右下「一键领取」挂着但点了没反应；
# 「周经验上限35000/35000」已满，行内还有个「领取2轮」的里程碑按钮（不属一键领取）。
TASKS_EMPTY = frame(
    ("金玉馈", 232, 56), ("N", 100, 56, 0.94), ("琳琅奖励", 1486, 124), ("任务", 1786, 124),
    ("周经验上限35000/35000", 1160, 125), ("琳琅别册", 325, 294, 0.97), ("6", 1788, 151, 0.99),
    ("琳琅战令", 94, 195), ("91级", 1025, 225), ("琳琅经验：0/400", 1267, 208),
    ("购买等级", 1767, 237), ("月卡", 95, 292), ("累计消耗活力260/300", 1274, 357),
    ("领取2轮", 1665, 373, 0.93), ("任务进度12轮", 1210, 395), ("本周", 1817, 460),
    ("获取0/500风云令", 1239, 464), ("前往", 1665, 480), ("任务进度15轮", 1210, 502),
    ("完成0/5个游历事件", 1254, 570), ("前往", 1666, 588), ("等级92可得", 636, 582),
    ("任务进度1轮", 1199, 607), ("获得0/50胜点", 1214, 679), ("前往", 1665, 695),
    ("任务进度0轮", 1204, 717), ("赛季", 1818, 742), ("好感度赠礼3/6次", 1236, 785),
    ("前往", 1665, 801), ("任务进度1轮", 1201, 824), ("一键领取", 1659, 927),
    ("琳琅商店", 394, 941), ("今日青崖书推荐任务奖励获取数：0/5", 1225, 934),
    ("说", 281, 941, 0.5),
)

# 2026-12-13 16:54 实机帧（flow_failures #783 的 ocr_texts 原样）：邮箱积压「提示」
# 确认框盖在琳琅奖励页上，点「任务」页签 3 次全被弹窗吃掉。
MAIL_MODAL = frame(
    ("金玉馈", 232, 57), ("N", 101, 58, 0.97), ("任务", 1787, 123),
    ("周经验上限35000/35000", 1159, 125), ("琳琅奖励", 1483, 124),
    ("琳琅别册", 325, 293, 0.99), ("琳琅战令", 95, 195), ("进阶", 515, 235),
    ("91级", 1027, 225), ("琳琅经验：0/400", 1279, 207), ("购买等级", 1767, 237),
    ("月卡", 95, 293), ("30", 515, 287), ("级", 516, 325), ("品", 1022, 363, 0.87),
    ("提示", 729, 417), ("您的邮箱邮件积压过多，请尽快处理", 864, 517),
    ("空格", 873, 617), ("确定", 957, 617),
    ("阶", 1019, 725), ("680", 1793, 740), ("进阶立得：", 1616, 796, 0.99),
    ("琳琅进阶", 1676, 880), ("琳琅商店", 392, 941), ("本期结束倒计时：11天15时", 1634, 944),
)

# 假想帧：退页动画/黑屏过渡（什么都读不出）/ 领取动效里只读到一行加载提示
BLANK = []
OFF_FRAME = frame(("正在加载", 960, 540))
# 假想帧：F4 开出了别的页面 / 主世界里误按 ESC 打开的系统菜单
OTHER = frame(("设置", 960, 300), ("返回角色选择", 960, 560))
MENU = frame(("系统设置", 960, 300), ("返回登录", 960, 500), ("退出游戏", 960, 700))

PASS_STATES = ("pass_reward", "pass_tasks", "tasks_done")


class Env:
    """把模块的窗口/OCR/按键/点击全部换成可编排的游戏状态机。

    状态流转照 12-12 六张实机截图：main --F4--> pass_reward --点「任务」-->
    pass_tasks --点「一键领取」--> 横幅帧 --> tasks_done --点「琳琅奖励」-->
    pass_reward（此时右下有「一键领取」）--点它--> 恭喜获得帧（点空白才关）
    --ESC--> main。主世界里按 ESC 会打开菜单（和真实游戏一样的 toggle），
    用来抓「在主世界里乱按 ESC」。
    """

    def __init__(self):
        self.admin = True
        self.hwnd = 321
        self.findable = True
        self.usable = True
        self.foreground = True      # 按键闸：游戏是否在前台
        self.click_allowed = True   # 前台点击闸
        self.f4_mode = "open"       # open / none（被吞）/ other（开出别的页）
        self.f4_open_delay = 0      # F4 后先返回几帧过渡帧（模拟开页动画慢）
        self._f4_delay_left = 0
        self.f4_swallow_count = 0   # 前几次 F4 被吞（主世界不动）
        self.entry_label = False    # 主世界帧里读不读得到顶栏「战令」
        self.esc_works = True
        self.esc_leads_to = "main"  # main / other（停在不认识的页面）/ fade（退页动画后才回）
        self.fade_sec = 0.3         # fade：几帧什么都读不出，之后才回主世界
        self.main_shaky = False     # ESC 之后主世界 HUD 只能隔帧命中（凑不齐双帧）
        self.label_delay = 0        # 开页动画：前几帧读不到页签标题
        self.state = "main"
        self.queue = []             # [(帧条目, 剩余次数)]，先于状态帧弹出
        self._fade_until = 0.0
        self._shaky = 0
        self._shaky_on = False      # 抖动从第一次 ESC 之后才开始（起点仍是稳定的主世界）
        self.tasks_claimed = False  # 任务页今天是否已经领过（领过 → 页签里没有按钮）
        self.tasks_claim_frames = [(TASKS_LEVELUP, 2)]
        self.tasks_after_claim = "tasks_done"   # 或 pass_tasks = 点完按钮还在
        self.tasks_footer_cap = False           # 任务页页脚改成 5/5
        self.tasks_footer_zero = False          # 任务页页脚改成 0/5（今天一个都没领到）
        self.tasks_weekly_capped = False        # 任务页「周经验上限」改成 35000/35000（已满）
        self.tasks_footer_hidden = False        # 任务页页脚整条读不到（OCR 漏读）
        self.tasks_claim_inert = False          # 任务页「一键领取」挂着但点了什么都不发生
        self.reward_claim_frames = [(POPUP, 5)]
        self.reward_has_button = False          # 琳琅奖励页有没有「一键领取」
        self.claim_feedback = True              # 点「一键领取」后有没有任何反馈
        self.levelup_blank_closes = False       # 点空白能不能关掉升级横幅
        self.popup_stuck = False                # 点空白关不掉「恭喜获得」
        self.notice_stuck = False               # 点「确定」关不掉「提示」确认框
        self.presses = []
        self.clicks = []
        self.beats = 0
        self.records = []
        self._orig = None

    # ── 状态帧 ──
    def state_frame(self):
        if self.state == "main":
            if self._shaky_on:
                self._shaky += 1
                return MAIN if self._shaky % 2 else OFF_FRAME
            return MAIN_WITH_ENTRY if self.entry_label else MAIN
        if self.state == "fade":
            return OFF_FRAME
        if self.state == "pass_reward":
            if self._f4_delay_left > 0:
                self._f4_delay_left -= 1
                return []
            return self._tab_labels_maybe_late(REWARD_CLAIMABLE if self.reward_has_button else REWARD)
        if self.state == "pass_tasks":
            if self.tasks_footer_zero:
                # 12-13 实机空态帧：页脚 0/5 + 周经验上限已满
                base = TASKS_EMPTY
            elif self.tasks_weekly_capped:
                base = self._retitle(TASKS, "33200/35000", "35000/35000")
            elif self.tasks_footer_cap:
                base = self._retitle(TASKS, "2/5", "5/5")
            else:
                base = TASKS
            if self.tasks_footer_hidden:
                base = [item for item in base if "获取数" not in item["text"]]
            return self._tab_labels_maybe_late(base)
        if self.state == "tasks_done":
            return TASKS_DONE
        if self.state == "other":
            return OTHER
        if self.state == "menu":
            return MENU
        return []

    @staticmethod
    def _retitle(items, old, new):
        """改一条页脚文案：text 与归一化后的 norm 要一起改（判定读的是 norm）。"""
        return [
            dict(item, text=item["text"].replace(old, new),
                 norm=nl._norm_text(item["text"].replace(old, new)))
            for item in items
        ]

    def _tab_labels_maybe_late(self, items):
        """开页动画期间页签标题还没渲染/没读出来：前 label_delay 帧把标题滤掉。"""
        if self.label_delay <= 0:
            return items
        self.label_delay -= 1
        return [item for item in items if item["text"] not in ("任务", "琳琅奖励")]

    # ── 模块打桩点 ──
    def scan(self, logger, hwnd):
        if self.state == "fade" and time.time() >= self._fade_until:
            self.state = "main"
        if self.queue:
            items, left = self.queue[0]
            if left <= 1:
                self.queue.pop(0)
            else:
                self.queue[0] = (items, left - 1)
            return list(items), []
        return list(self.state_frame()), []

    def press(self, logger, hwnd, key):
        if not self.foreground:
            return False
        self.presses.append(key)
        if key == "f4" and self.state == "main":
            if self.f4_swallow_count > 0:
                self.f4_swallow_count -= 1
            else:
                self.state = {"open": "pass_reward", "other": "other"}.get(self.f4_mode, "main")
                if self.state == "pass_reward":
                    self._f4_delay_left = self.f4_open_delay
        elif key == "escape":
            if self.esc_works:
                # 战令页里 ESC 退页；主世界里 ESC 反而打开系统菜单
                if self.state == "main":
                    self.state = "menu"
                else:
                    self.state = self.esc_leads_to
                    self._shaky_on = self.main_shaky
                    if self.esc_leads_to == "fade":
                        self._fade_until = time.time() + self.fade_sec
        return True

    def click(self, logger, hwnd, point):
        if not self.click_allowed:
            return False
        self.clicks.append((int(point[0]), int(point[1])))
        x, y = self.clicks[-1]

        def near(cx, cy):
            return abs(x - cx) <= 12 and abs(y - cy) <= 12

        if self.queue and self.queue[0][0] is MAIL_MODAL:
            if not self.notice_stuck and near(957, 617):
                self.queue.clear()
            return True
        if self.queue and self.queue[0][0] is POPUP:
            if not self.popup_stuck:
                self.queue.clear()
        elif self.queue and self.queue[0][0] is TASKS_LEVELUP:
            if self.levelup_blank_closes:
                self.queue.clear()
        elif self.state == "main" and self.entry_label and near(1437, 62):
            self.state = "pass_reward"
        elif self.state == "pass_reward" and near(1786, 124):
            self.state = "tasks_done" if self.tasks_claimed else "pass_tasks"
        elif self.state == "pass_tasks" and near(1487, 124):
            self.state = "pass_reward"
        elif self.state == "pass_tasks" and near(1657, 926):
            if self.tasks_claim_inert:
                return True   # 按钮在，但今天没货：点了什么都没发生（12-13 实机）
            # 任务奖励把琳琅等级顶上去 → 琳琅奖励页出现「一键领取」
            self.tasks_claimed = True
            self.reward_has_button = True
            if self.claim_feedback:
                self.queue = list(self.tasks_claim_frames)
                self.state = self.tasks_after_claim
        elif self.state == "tasks_done" and near(1486, 124):
            self.state = "pass_reward"
        elif self.state == "pass_reward" and self.reward_has_button and near(1690, 881):
            if self.claim_feedback:
                self.queue = list(self.reward_claim_frames)
                self.reward_has_button = False
        return True

    def beat(self):
        self.beats += 1

    def sleep(self, seconds, stop_check):
        if stop_check and stop_check():
            return False
        time.sleep(min(float(seconds), 0.002))
        return True

    def record(self, run, step, error):
        self.records.append({"step": step, "error": error, "claims": dict(run.claims)})

    # ── 便捷读数 ──
    def claim_clicks(self):
        # 12-12 帧的任务页按钮在 (1657,926)，12-13 帧在 (1659,927)，琳琅奖励页在 (1690,881)
        return [p for p in self.clicks if p in ((1657, 926), (1659, 927), (1690, 881))]

    def blank_clicks(self):
        return [p for p in self.clicks if p == (int(W * bp.BLANK_CLICK_FRAC[0]), int(H * bp.BLANK_CLICK_FRAC[1]))]


def _install(env):
    env._orig = (
        bp._is_admin, bp._find_game_window, bp._window_size, bp._window_usable,
        bp._beat, bp._sleep, bp._scan, bp._press, bp._click, bp._record_failure,
    )
    bp._is_admin = lambda: env.admin
    bp._find_game_window = lambda: env.hwnd if env.findable else 0
    bp._window_size = lambda hwnd: (W, H)
    bp._window_usable = lambda hwnd: env.usable
    bp._beat = env.beat
    bp._sleep = env.sleep
    bp._scan = env.scan
    bp._press = env.press
    bp._click = env.click
    bp._record_failure = env.record


def _restore(env):
    (
        bp._is_admin, bp._find_game_window, bp._window_size, bp._window_usable,
        bp._beat, bp._sleep, bp._scan, bp._press, bp._click, bp._record_failure,
    ) = env._orig


# 把节奏压到毫秒级：等待是否到点由扫描次数决定，结果只取决于帧序列
TINY = {
    "POLL_SEC": 0.005,
    "PRECHECK_WAIT_SEC": 0.4,
    "OPEN_WAIT_SEC": 0.2,
    "TAB_WAIT_SEC": 0.2,
    "REACTION_WAIT_SEC": 0.15,
    "LEVELUP_WAIT_SEC": 0.15,
    "POPUP_WAIT_SEC": 0.15,
    "MAIN_WAIT_SEC": 0.2,
    "MIN_TIMEOUT_SEC": 0.05,
}


def run(env, stop=None, hwnd=None, overrides=None, **kwargs):
    """装桩 → 压节奏 → 跑 claim_battle_pass；overrides 可临时改某个节奏常量。"""
    _install(env)
    saved = {name: getattr(bp, name) for name in TINY}
    saved.update({name: getattr(bp, name) for name in (overrides or {})})
    for name, value in {**TINY, **(overrides or {})}.items():
        setattr(bp, name, value)
    kwargs.setdefault("timeout_sec", 5.0)
    try:
        return bp.claim_battle_pass(
            LOG,
            env.hwnd if hwnd is None else hwnd,
            stop_check=stop,
            **kwargs,
        )
    finally:
        for name, value in saved.items():
            setattr(bp, name, value)
        _restore(env)


# ── 1~3. 纯函数 ───────────────────────────────────────────────────────────


def test_detect_page():
    print("[1] detect_page：六张实机帧 + 边界")
    expect = {
        "主世界": (MAIN, (bp.PAGE_MAIN, "")),
        "战令默认页": (REWARD, (bp.PAGE_PASS_REWARD, "")),
        "任务页": (TASKS, (bp.PAGE_PASS_TASKS, "")),
        "任务页+升级横幅": (TASKS_LEVELUP, (bp.PAGE_PASS_TASKS, bp.OVERLAY_LEVELUP)),
        "横幅淡出后的任务页": (TASKS_DONE, (bp.PAGE_PASS_TASKS, "")),
        "琳琅奖励页可领": (REWARD_CLAIMABLE, (bp.PAGE_PASS_REWARD, "")),
        "恭喜获得": (POPUP, (bp.PAGE_UNKNOWN, bp.OVERLAY_REWARD)),
    }
    for name, (items, wanted) in expect.items():
        got = bp.detect_page(items)
        check(f"{name} → {wanted}", got == wanted, got)

    check("空帧 → 未知", bp.detect_page([]) == (bp.PAGE_UNKNOWN, ""))
    only_one_hud = frame(("上马", 1838, 724), ("资讯", 1790, 687))
    check("单个 HUD 锚点不算主世界", bp.detect_page(only_one_hud)[0] == bp.PAGE_UNKNOWN)
    # 2026-12-15 提权实跑 #823：HUD 键位提示淡出后被整帧漏读，靠底部等级行仍判主世界。
    faded_main = frame(
        ("菠萝农场·种植", 233, 45, 0.99), ("大理", 1705, 30),
        ("制外观", 167, 121), ("同外观", 166, 189), ("99(28)级", 1081, 994, 0.97),
    )
    check("HUD 锚点漏读靠等级行判主世界（12-15 #821 帧）",
          bp.detect_page(faded_main) == (bp.PAGE_MAIN, ""), bp.detect_page(faded_main))

    # 恭喜获得压在任务页上：页面照样判得出，遮罩优先报出
    over_tasks = TASKS + POPUP
    check("弹窗压在任务页：页面 + 遮罩都报",
          bp.detect_page(over_tasks) == (bp.PAGE_PASS_TASKS, bp.OVERLAY_REWARD))

    # 2026-12-13 16:54 实机：邮箱积压「提示」确认框盖在琳琅奖励页上（#783）
    check("邮箱积压确认框 → 琳琅奖励页 + NOTICE 遮罩",
          bp.detect_page(MAIL_MODAL) == (bp.PAGE_PASS_REWARD, bp.OVERLAY_NOTICE))

    # 两个页签特征同时出现且打平（过渡帧 / 开在月卡页签）→ 其它页签，不贸然点
    tie = frame(("琳琅别册", 326, 294), ("本周", 1816, 459), ("琳琅进阶", 1677, 879))
    check("两页签特征打平 → 其它页签", bp.detect_page(tie) == (bp.PAGE_PASS_OTHER, ""))

    # 置信度低于门槛的条目（第 5 张的 "4" 0.57）在建帧时就被滤掉
    check("低置信条目被门槛滤掉", len(REWARD_CLAIMABLE) == 23, len(REWARD_CLAIMABLE))

    # 页面判定规范：不凭单个词判页。主世界聊天里冒出「琳琅战令」四个字 ≠ 战令页
    chat = MAIN + frame(("帮会频道：琳琅战令今天记得领", 690, 83, 0.95))
    check("主世界 + 聊天提到「琳琅战令」仍是主世界", bp.detect_page(chat) == (bp.PAGE_MAIN, ""))
    only_shell = frame(("琳琅战令", 101, 195))
    check("只有单个外壳词 → 未知页面", bp.detect_page(only_shell) == (bp.PAGE_UNKNOWN, ""))
    # 外壳词 + 页签内容 = 双证据：OCR 漏读「琳琅别册」时仍认得出页签
    shell_and_tasks = frame(("琳琅战令", 101, 195), ("本周", 1816, 459), ("任务进度12轮", 1209, 395))
    check("单个外壳词 + 页签内容 → 任务页", bp.detect_page(shell_and_tasks) == (bp.PAGE_PASS_TASKS, ""))


def test_find_label():
    print("[2] find_label：精确匹配 / 语义边界 / 取高置信")
    check("顶栏「任务」页签", bp.find_label(TASKS, "任务", max_y=270) == (1786, 124))
    check("「任务进度12轮」不算「任务」",
          bp.find_label([i for i in TASKS if i["text"] == "任务进度12轮"], "任务") is None)
    check("任务页「一键领取」", bp.find_label(TASKS, bp.CLAIM_TEXT, min_y=756) == (1657, 926))
    check("行内「领取12轮」不算「一键领取」",
          bp.find_label([i for i in TASKS if i["text"] == "领取12轮"], bp.CLAIM_TEXT) is None)
    check("琳琅奖励页「一键领取」", bp.find_label(REWARD_CLAIMABLE, bp.CLAIM_TEXT, min_y=756) == (1690, 881))
    check("领完后找不到按钮", bp.find_label(TASKS_DONE, bp.CLAIM_TEXT, min_y=756) is None)
    check("按钮不在底部区域就不认",
          bp.find_label(frame(("一键领取", 1657, 400)), bp.CLAIM_TEXT, min_y=756) is None)
    check("「琳琅奖励」页签", bp.find_label(REWARD, "琳琅奖励", max_y=270) == (1483, 124))

    # 4 字标签容忍 OCR 认错 1 个字（沿用 nshm_launcher._text_matches）
    typo = frame(("一键领联", 1657, 926))
    check("4 字标签单字容错", bp.find_label(typo, bp.CLAIM_TEXT, min_y=756) == (1657, 926))
    typo2 = frame(("键一领取", 1657, 926))
    check("错 2 个字不认", bp.find_label(typo2, bp.CLAIM_TEXT, min_y=756) is None)

    two = frame(("一键领取", 1500, 900, 0.7), ("一键领取", 1690, 881, 0.99))
    check("同名候选取高置信", bp.find_label(two, bp.CLAIM_TEXT, min_y=756) == (1690, 881))


def test_daily_cap():
    print("[3] daily_cap_reached：页脚「奖励获取数 N/N」")
    check("2/5 未满", bp.daily_cap_reached(TASKS) is False)
    capped = frame(("今日青崖书推荐任务奖励获取数：5/5", 1225, 934))
    check("5/5 已满", bp.daily_cap_reached(capped) is True)
    check("0/0 不算满", bp.daily_cap_reached(frame(("奖励获取数：0/0", 1225, 934))) is False)
    check("没有页脚", bp.daily_cap_reached(REWARD) is False)


# ── 4~9. 全链路与幂等 ──────────────────────────────────────────────────────


def test_happy_path():
    print("[4] 全链路：F4 → 任务 一键领取（横幅淡出）→ 琳琅奖励 一键领取（点空白）→ ESC")
    env = Env()
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("按键 = F4 ×1 + ESC ×1", env.presses == ["f4", "escape"], env.presses)
    blank = (int(W * bp.BLANK_CLICK_FRAC[0]), int(H * bp.BLANK_CLICK_FRAC[1]))
    check("点击顺序：任务页签 → 一键领取 → 琳琅奖励页签 → 一键领取 → 点空白",
          env.clicks == [(1787, 125), (1657, 926), (1486, 124), (1690, 881), blank], env.clicks)
    check("升级横幅自己淡出，只为「恭喜获得」点了一次空白", env.blank_clicks() == [blank])
    check("摘要含两页签与已回主世界",
          "战令领取完成" in msg and "任务页" in msg and "琳琅奖励页" in msg and "已回主世界" in msg, msg)
    check("成功不落失败取证", env.records == [], env.records)
    check("等待期间打了任务心跳", env.beats >= 10, env.beats)
    check("终点是主世界而不是系统菜单", env.state == "main", env.state)


def test_already_claimed():
    print("[5] 今日已领完：两个页签都没有「一键领取」→ 零领取点击，照常回主世界")
    env = Env()
    env.state = "tasks_done"       # 上次没收干净：战令页开着，停在已领完的任务页
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("摘要 = 今日无可领取", "战令今日无可领取" in msg, msg)
    check("没有点任何「一键领取」", env.claim_clicks() == [], env.clicks)
    check("战令页已开着 → 不按 F4，只按 ESC", env.presses == ["escape"], env.presses)
    check("只点了「琳琅奖励」页签", env.clicks == [(1486, 124)], env.clicks)


def test_f4_swallowed_label_fallback():
    print("[6] F4 被吞 → 兜底点顶栏「战令」")
    env = Env()
    env.f4_mode = "none"
    env.entry_label = True
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("F4 按满 3 次", env.presses == ["f4", "f4", "f4", "escape"], env.presses)
    check("第一下点击是顶栏「战令」", env.clicks[:1] == [(1437, 62)], env.clicks)


def test_f4_slow_open():
    print("[6b] F4 后开页比等待窗口慢：不重按 toggle，等它出来")
    env = Env()
    env.f4_open_delay = 60      # 一次 wait 窗口扫不完的过渡帧
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("只按了 1 次 F4", env.presses.count("f4") == 1, env.presses)


def test_f4_swallowed_once():
    print("[6c] F4 被吞一次：确认还在主世界后再按，第二次打开")
    env = Env()
    env.f4_swallow_count = 1
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("按了 2 次 F4", env.presses.count("f4") == 2, env.presses)


def test_f4_swallowed_no_label():
    print("[7] F4 被吞且顶栏「战令」读不到 → 诚实失败 + 取证，不乱点")
    env = Env()
    env.f4_mode = "none"
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明未出现战令页", "未出现战令页" in msg, msg)
    check("带当前页面与 OCR 摘要", "当前页面：主世界" in msg and "OCR:" in msg, msg)
    check("零点击", env.clicks == [], env.clicks)
    check("落了一条取证（步骤=打开战令）",
          len(env.records) == 1 and env.records[0]["step"] == "打开战令", env.records)


def test_f4_opens_other_page():
    print("[8] F4 开出别的页面 → 不往未知页面里点")
    env = Env()
    env.f4_mode = "other"
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明出现的不是战令页", "不是战令页" in msg, msg)
    check("只按了 1 次 F4（不在开页途中重按 toggle）", env.presses == ["f4"], env.presses)
    check("零点击", env.clicks == [], env.clicks)


# ── 10~14. 领取异常 ────────────────────────────────────────────────────────


def test_daily_footer_states():
    print("[3b] 页脚读数：daily_reward_progress / weekly_exp_capped / 12-13 空态帧")
    check("12-13 帧页脚 0/5", bp.daily_reward_progress(TASKS_EMPTY) == (0, 5),
          bp.daily_reward_progress(TASKS_EMPTY))
    check("12-12 帧页脚 2/5", bp.daily_reward_progress(TASKS) == (2, 5))
    check("没有页脚 → None", bp.daily_reward_progress(REWARD) is None)
    check("0/5 不算已满", bp.daily_cap_reached(TASKS_EMPTY) is False)
    check("周经验上限已满", bp.weekly_exp_capped(TASKS_EMPTY) is True)
    check("周经验上限未满", bp.weekly_exp_capped(TASKS) is False)
    check("没有周经验上限 → 不算满", bp.weekly_exp_capped(REWARD) is False)
    check("12-13 帧仍判任务页", bp.detect_page(TASKS_EMPTY) == (bp.PAGE_PASS_TASKS, ""))
    check("12-13 帧「一键领取」照旧定位到",
          bp.find_label(TASKS_EMPTY, bp.CLAIM_TEXT, min_y=int(H * bp.CLAIM_MIN_Y_FRAC)) == (1659, 927))
    check("邮箱确认框「确定」可定位", bp.find_label(MAIL_MODAL, bp.NOTICE_CONFIRM) == (957, 617))


def test_claim_no_feedback():
    print("[9] 「一键领取」点了没反馈 → 连续 2 次后停手报失败")
    env = Env()
    env.claim_feedback = False
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明没有任何反馈", "没有任何反馈" in msg, msg)
    check("恰好点了 2 次", len(env.claim_clicks()) == 2, env.clicks)
    check("取证步骤 = 任务页领取", env.records[0]["step"] == "战令·任务页领取", env.records)
    check("取证带已领次数", env.records[0]["claims"] == {bp.PAGE_PASS_TASKS: 2, bp.PAGE_PASS_REWARD: 0},
          env.records)


def test_claim_inert_no_stock():
    print("[9c] 日课没跑：页脚 0/5 + 按钮挂了没反应 → 判暂无可领，不连坐失败")
    env = Env()
    env.claim_feedback = False
    env.tasks_claim_inert = True
    env.tasks_footer_zero = True
    ok, msg = run(env)
    check("返回 True（跳过而不是失败）", ok is True, msg)
    check("摘要头是「今日无可领取」且点明没货",
          msg.startswith("战令今日无可领取") and "没货可领" in msg, msg)
    check("摘要带页脚空态证据 0/5", "获取数：0/5" in msg, msg)
    check("摘要带本周经验上限说明", "琳琅经验也已到上限" in msg, msg)
    check("摘要仍写明已回主世界", "已回主世界" in msg, msg)
    check("不落失败取证", env.records == [], env.records)
    check("只空点 2 次就停手", len(env.claim_clicks()) == 2, env.clicks)
    check("继续走到琳琅奖励页签并 ESC 回主世界",
          env.presses == ["f4", "escape"] and env.state == "main", (env.presses, env.state))


def test_claim_inert_needs_footer_evidence():
    print("[9d] 页脚读不到时不给兜底：零反馈照旧失败并取证")
    env = Env()
    env.claim_feedback = False
    env.tasks_claim_inert = True
    env.tasks_footer_hidden = True
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明没有任何反馈", "没有任何反馈" in msg, msg)
    check("取证步骤 = 任务页领取", env.records and env.records[0]["step"] == "战令·任务页领取",
          env.records)

def test_claim_inert_weekly_capped():
    print("[9e] 周经验已满：按钮挂了没反应 → 判暂无可领，不依赖页脚 0/5")
    env = Env()
    env.claim_feedback = False
    env.tasks_claim_inert = True
    env.tasks_weekly_capped = True
    ok, msg = run(env)
    check("返回 True（跳过而不是失败）", ok is True, msg)
    check("摘要带周经验上限证据", "周经验上限已满" in msg, msg)
    check("摘要仍写页脚 2/5 的实际情况", "获取数：2/5" in msg, msg)
    check("不落失败取证", env.records == [], env.records)
    check("只空点 2 次就停手", len(env.claim_clicks()) == 2, env.clicks)


def test_claim_inert_weekly_capped_no_footer():
    print("[9f] 周经验已满 + 页脚读不到 → 仍判暂无可领（主判据不依赖页脚）")
    env = Env()
    env.claim_feedback = False
    env.tasks_claim_inert = True
    env.tasks_weekly_capped = True
    env.tasks_footer_hidden = True
    ok, msg = run(env)
    check("返回 True（跳过而不是失败）", ok is True, msg)
    check("摘要带周经验上限证据", "周经验上限已满" in msg, msg)
    check("不落失败取证", env.records == [], env.records)


def test_notice_modal():
    print("[9g] 邮箱积压「提示」确认框：点「确定」关掉后继续")
    env = Env()
    env.state = "pass_reward"
    env.queue = [(MAIL_MODAL, 3)]
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("点了「确定」@ (957,617)", (957, 617) in env.clicks, env.clicks)
    check("关掉后照常切任务页并领完", "战令领取完成" in msg, msg)
    check("起点在战令页 → 不按 F4", env.presses == ["escape"], env.presses)


def test_notice_modal_stuck():
    print("[9h] 「提示」点「确定」关不掉 → 失败取证")
    env = Env()
    env.state = "pass_reward"
    env.queue = [(MAIL_MODAL, 999)]
    env.notice_stuck = True
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明确认框关不掉", "关不掉" in msg, msg)
    check("落了一条取证", len(env.records) == 1, env.records)


def test_claim_limit():
    print("[10] 每次点都有反馈但按钮一直在 → 点满 CLAIM_LIMIT 停手")
    env = Env()
    env.tasks_claim_frames = [(TASKS_LEVELUP, 1)]
    env.tasks_after_claim = "pass_tasks"
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check(f"说明点了 {bp.CLAIM_LIMIT} 次后按钮仍在", f"点了 {bp.CLAIM_LIMIT} 次后按钮仍在" in msg, msg)
    check("领取点击数 = CLAIM_LIMIT", len(env.claim_clicks()) == bp.CLAIM_LIMIT, env.clicks)


def test_claim_transition_frames():
    print("[9b] 领取途中偶有一帧读不全页面 → 不立即判失败；连续读不全才失败")
    env = Env()
    env.tasks_claim_frames = [(TASKS_LEVELUP, 2), (OFF_FRAME, 2)]
    ok, msg = run(env)
    check("偶发一帧读不全 → 照常领完", ok is True, msg)

    env = Env()
    env.tasks_claim_frames = [(TASKS_LEVELUP, 2), (OTHER, 999)]
    ok, msg = run(env)
    check("连续读不全 / 停在别的页面 → 失败", ok is False, msg)
    check("说明领取途中页面不在目标页签", "领取途中页面不在" in msg, msg)


def test_daily_cap_note():
    print("[11] 任务页页脚「获取数 5/5」且按钮还在 → 判已满，不再点")
    env = Env()
    env.tasks_footer_cap = True
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("说明今日获取数已达上限", "已达上限" in msg, msg)
    check("任务页没点「一键领取」", (1657, 926) not in env.clicks, env.clicks)


def test_levelup_stuck():
    print("[12] 升级横幅不淡出：点空白也关不掉 → 失败；点空白能关 → 继续")
    env = Env()
    env.tasks_claim_frames = [(TASKS_LEVELUP, 999)]
    ok, msg = run(env)
    check("关不掉 → 返回 False", ok is False, msg)
    check("说明横幅关不掉", "琳琅等级提升」横幅关不掉" in msg, msg)
    blank = (int(W * bp.BLANK_CLICK_FRAC[0]), int(H * bp.BLANK_CLICK_FRAC[1]))
    check("为横幅恰好点了一次空白", env.blank_clicks() == [blank], env.clicks)
    check("没走到 ESC", env.presses == ["f4"], env.presses)

    env = Env()
    env.tasks_claim_frames = [(TASKS_LEVELUP, 999)]
    env.levelup_blank_closes = True
    ok, msg = run(env)
    check("点空白能关 → 流程照常完成", ok is True, msg)


def test_popup_stuck():
    print("[13] 「恭喜获得」点空白关不掉 → 失败")
    env = Env()
    env.reward_claim_frames = [(POPUP, 999)]
    env.popup_stuck = True
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明弹窗关不掉", "恭喜获得」弹窗关不掉" in msg, msg)
    check("没走到 ESC", env.presses == ["f4"], env.presses)


# ── 15. 回主世界 ──────────────────────────────────────────────────────────


def test_esc_stuck():
    print("[14] ESC 按满仍回不到主世界 → 失败")
    env = Env()
    env.esc_works = False
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check(f"说明按 ESC ×{bp.ESC_ATTEMPTS} 次仍未回",
          f"按 ESC ×{bp.ESC_ATTEMPTS} 次后仍未回到主世界" in msg, msg)
    check("ESC 恰好按了 ESC_ATTEMPTS 次",
          env.presses == ["f4"] + ["escape"] * bp.ESC_ATTEMPTS, env.presses)
    check("取证步骤 = 回主世界", env.records[0]["step"] == "回主世界", env.records)


def test_esc_back_one_level():
    print("[15] 一次 ESC 只退一层（退回默认页签）→ 再按一次，直到 HUD 双帧")
    env = Env()
    real_press = env.press

    def press(logger, hwnd, key):
        # 第一次 ESC 后停在战令页；之后恢复正常
        real_press(logger, hwnd, key)
        if key == "escape" and env.presses.count("escape") == 1:
            env.state = "pass_reward"
        return True

    env.press = press
    ok, msg = run(env)
    check("返回 True", ok is True, msg)
    check("按了两次 ESC", env.presses == ["f4", "escape", "escape"], env.presses)


def test_tab_label_renders_late():
    print("[15b] 开页动画：页签标题晚几帧才读得到 → 等一会儿再点，不立即判失败")
    env = Env()
    env.label_delay = 3
    ok, msg = run(env)
    check("晚几帧读到标题 → 照常完成", ok is True, msg)
    check("第一下点击仍是「任务」页签", env.clicks[:1] == [(1787, 125)], env.clicks)

    env = Env()
    env.label_delay = 99999
    ok, msg = run(env)
    check("一直读不到页签标题 → 诚实失败", ok is False, msg)
    check("说明未定位到页签", "未定位到「任务」页签" in msg, msg)
    check("没有盲点", env.clicks == [], env.clicks)


def test_esc_only_on_pass_page():
    print("[15c] 回主世界：ESC 只在看到战令页时按，过渡帧 / 未知页面不盲按")
    # ESC 后退页动画：几帧什么都读不出，之后才回主世界 → 只按一次 ESC
    env = Env()
    env.esc_leads_to = "fade"
    ok, msg = run(env, overrides={"UNKNOWN_PAGE_LIMIT": 500})
    check("退页动画后回主世界 → 成功", ok is True, msg)
    check("只按了一次 ESC", env.presses == ["f4", "escape"], env.presses)

    # ESC 后停在不认识的页面：不知道再按会落到哪，不再按，带取证失败
    env = Env()
    env.esc_leads_to = "other"
    ok, msg = run(env)
    check("停在未知页面 → 失败", ok is False, msg)
    check("说明未敢按 ESC", "未敢按 ESC" in msg, msg)
    check("没有往未知页面里补按 ESC", env.presses == ["f4", "escape"], env.presses)
    check("落了取证", env.records[0]["step"] == "回主世界", env.records)

    # 主世界 HUD 只能隔帧命中（凑不齐双帧）：不补按 ESC——那一下会开系统菜单
    env = Env()
    env.main_shaky = True
    ok, msg = run(env)
    check("凑不齐双帧 → 失败", ok is False, msg)
    check("说明 HUD 没能连续两帧命中", "没能连续两帧命中" in msg, msg)
    check("没有补按 ESC", env.presses == ["f4", "escape"], env.presses)
    check("仍停在主世界、没被关进系统菜单", env.state == "main", env.state)


# ── 16~23. 停止 / 止损 / 权限 / 前台 / 预算 ────────────────────────────────


def test_stop():
    print("[16] 用户停止：开始即停零输入；途中停止不再输入且不算失败")
    env = Env()
    ok, msg = run(env, stop=lambda: True)
    check("开始即停 → 返回 False", ok is False, msg)
    check("说明用户已请求停止", msg == bp.STOP_MSG, msg)
    check("零输入", env.presses == [] and env.clicks == [], (env.presses, env.clicks))
    check("不落失败取证", env.records == [], env.records)

    env = Env()
    ok, msg = run(env, stop=lambda: len(env.clicks) >= 2)
    check("途中停止 → 说明用户已请求停止", msg == bp.STOP_MSG, msg)
    check("停在第一个「一键领取」之后，没有后续点击", len(env.clicks) == 2, env.clicks)
    check("途中停止不落失败取证", env.records == [], env.records)


def test_window_dead():
    print("[17] 窗口连续不可用 → 止损，不再输入")
    env = Env()
    real_press = env.press

    def press(logger, hwnd, key):
        # 按完 F4 游戏窗口就没了（被关 / 被最小化且还原失败）
        result = real_press(logger, hwnd, key)
        env.usable = False
        return result

    env.press = press
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明窗口连续不可用", f"窗口连续 {bp.WINDOW_DEAD_ABORT_STREAK} 帧不可用" in msg, msg)
    check("止损后不再重按 F4", env.presses == ["f4"], env.presses)
    check("落了取证", len(env.records) == 1, env.records)


def test_window_restore():
    print("[17b] 窗口最小化：OCR 层还原后照常继续，不误判死窗")
    env = Env()
    env.usable = False
    real_scan = env.scan

    def scan(logger, hwnd):
        env.usable = True   # OCR 防护层顺手 SW_RESTORE
        return real_scan(logger, hwnd)

    env.scan = scan
    ok, msg = run(env)
    check("还原后流程照常完成", ok is True, msg)
    check("没有落失败取证", env.records == [], env.records)

    # _scan 必须「先 OCR 再取窗口矩形」：最小化窗口的矩形是 (-32000,-32000) 占位值，
    # 先查矩形就提前返回的话，OCR 层的还原永远轮不到
    import game_auto.runtime.foreground_flow_runner as ffr
    import game_auto.runtime.ocr_click_tester as oct

    orig = (oct.ocr_window_content, ffr._window_rect)
    calls = []

    def fake_ocr(logger, hwnd=None, region=None, engine=None):
        calls.append("ocr")
        return [{"text": "任务", "confidence": 1.0, "center": (1786, 124)}]

    def fake_rect(hwnd):
        calls.append("rect")
        return (100, 50, W, H) if "ocr" in calls else None   # OCR 之后矩形才有效

    oct.ocr_window_content = fake_ocr
    ffr._window_rect = fake_rect
    try:
        items, raw = REAL_SCAN(LOG, 321)
        check("先 OCR 后取矩形", calls == ["ocr", "rect"], calls)
        check("条目换算成窗口局部坐标", [i["point"] for i in items] == [(1686, 74)], items)
        check("原始结果原样带回（给取证画框）", len(raw) == 1, raw)

        def dead_rect(hwnd):
            return None

        def broken_ocr(logger, hwnd=None, region=None, engine=None):
            raise RuntimeError("OCR 炸了")

        ffr._window_rect = dead_rect
        items, raw = REAL_SCAN(LOG, 321)
        check("还原失败（矩形仍无效）→ 空帧，原始结果保留", items == [] and len(raw) == 1, (items, raw))
        oct.ocr_window_content = broken_ocr
        check("OCR 抛异常 → 空帧不上抛", REAL_SCAN(LOG, 321) == ([], []))
    finally:
        oct.ocr_window_content, ffr._window_rect = orig


def test_not_admin():
    print("[18] 非管理员 → 零输入诚实失败")
    env = Env()
    env.admin = False
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("提示管理员权限", "管理员" in msg, msg)
    check("零输入", env.presses == [] and env.clicks == [], (env.presses, env.clicks))


def test_window_missing():
    print("[19] 找不到游戏窗口")
    env = Env()
    env.hwnd = 0
    env.findable = False
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明未找到窗口", "未找到逆水寒手游窗口" in msg, msg)


def test_not_foreground():
    print("[20] 游戏不在前台 → 按键不发出，诚实失败")
    env = Env()
    env.foreground = False
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明 F4 未发出", "F4 未发出" in msg, msg)
    check("按键闸拦下，没有把 F4 发给别的程序", env.presses == [], env.presses)


def test_click_blocked():
    print("[21] 点击被前台闸拦下 → 失败")
    env = Env()
    env.click_allowed = False
    ok, msg = run(env)
    check("返回 False", ok is False, msg)
    check("说明点击被拦", "前台闸拦下" in msg, msg)
    check("只按了 F4，没按 ESC", env.presses == ["f4"], env.presses)


def test_budget_exhausted():
    print("[22] 总预算耗尽 → 立即止损，不空转")
    env = Env()
    env.f4_mode = "none"
    started = time.time()
    ok, msg = run(env, overrides={"OPEN_WAIT_SEC": 30.0}, timeout_sec=0.05)
    elapsed = time.time() - started
    check("返回 False", ok is False, msg)
    check("说明总预算耗尽", "总预算" in msg and "已耗尽" in msg, msg)
    check("预算一到就停，没有重按 F4", env.presses == ["f4"], env.presses)
    check("远早于 30s 的开页等待就返回", elapsed < 3.0, f"{elapsed:.2f}s")


# ── 24. 接线 ──────────────────────────────────────────────────────────────


def _bare_controller(hook_calls, *, abort=False, watchdog=False):
    """__new__ 出来的控制器桩：只带启动后钩子用到的属性/方法。"""
    from game_auto.runtime.automation_controller import AutomationController

    def kill(*_args, **_kwargs):
        hook_calls["killed"] = hook_calls.get("killed", 0) + 1

    ctl = AutomationController.__new__(AutomationController)
    ctl.logger = LOG
    ctl.watchdog_aborted_task = watchdog
    ctl._task_abort_requested = lambda: abort
    ctl._kill_related_processes = kill
    return ctl


def _run_hook(launch_cfg, hook_calls, **flags):
    return _bare_controller(hook_calls, **flags)._run_post_launch_hooks(
        {}, launch_cfg, "逆水寒手游", "默认脚本", 4242,
        launch_started_at=time.time() - 1, runtime_processes={},
    )


def test_wiring():
    print("[23] 默认配置与控制器接线")
    from game_auto.runtime.automation_controller import AutomationController
    from game_auto.runtime.foreground_flow_runner import _scancode_vk

    app = DEFAULT_APPS.get("Nshm") or {}
    check("post_launch_ingame_flow == nshm", app.get("post_launch_ingame_flow") == "nshm",
          app.get("post_launch_ingame_flow"))
    check("登录接管仍在前", app.get("post_launch_ensure_main") == "nshm",
          app.get("post_launch_ensure_main"))
    timeout = app.get("post_launch_ingame_flow_timeout")
    check("战令领取预算是数字且不超过模块上限",
          isinstance(timeout, (int, float)) and 0 < timeout <= bp.MAX_TIMEOUT_SEC, timeout)
    check("预算低于任务心跳看门狗 600s", bp.MAX_TIMEOUT_SEC < 600, bp.MAX_TIMEOUT_SEC)
    check("结论不按运行时长判", app.get("skip_min_run_warning") is True, app.get("skip_min_run_warning"))
    # 通用名 Launcher.exe 绝不能进按名清理名单（蓝原 12-03 误杀教训）
    joined = repr(app)
    check("默认配置不含按名清理名单",
          "close_flow_processes" not in joined and "window_process_names" not in joined
          and "cleanup_processes" not in joined)
    check("热键 F4 / ESC 都能映射成虚拟键码（映射不了会抛 ValueError）",
          _scancode_vk(bp.PASS_KEY) == 115 and _scancode_vk("escape") == 27)
    for name in ("claim_battle_pass", "detect_page", "find_label", "daily_cap_reached"):
        check(f"模块入口 {name} 存在", hasattr(bp, name))

    # 接线锚点只锁稳定标识符（execute_task 无法在套件里真调用）
    from game_auto.runtime.controller import post_launch_hooks as plh
    hooks_src = inspect.getsource(plh._hook_nshm_ingame)
    check("控制器引用 nshm_battle_pass", "nshm_battle_pass" in hooks_src)
    check("按 post_launch_ingame_flow == nshm 分发",
          plh.get_post_launch_hook("post_launch_ingame_flow", "nshm") is plh._hook_nshm_ingame)
    execute_src = inspect.getsource(AutomationController.execute_task_outcome)
    check("execute_task_outcome 接入启动后钩子", "_run_post_launch_hooks" in execute_src)

    # 钩子行为：成功 / 失败 / 停止 三种收口
    import game_auto.runtime.nshm_launcher as launcher_mod
    from game_auto.runtime import nshm_daily as daily_mod
    from game_auto.runtime import nshm_like_back as like_mod
    from game_auto.runtime import nshm_youli as youli_mod

    # 2026-12-16 起同一个钩子先跑日课（看板优先、旧游历兜底）再领战令，2026-12-15
    # 起末尾还串回赞。本套件只验战令口径，把看板、游历、回赞都打成「流程未配置」
    # 的空操作——否则会真去读 flow_configs.json 并触发 OCR/点击（配置内容不参与
    # 回归断言，套件也不能碰真实窗口；2026-12-13 本机把 NSHM_DAILY 改成 enabled 后，
    # 这里不桩看板就会走进真实看板）。顺序/归因由 suite_nshm_youli_chain_20261216 覆盖。
    orig = (
        bp.claim_battle_pass,
        launcher_mod.find_game_window,
        youli_mod.load_daily_step,
        daily_mod.load_daily_step,
        like_mod.load_like_back_step,
    )
    calls = {}

    def fake_claim(logger, hwnd=0, *, stop_check=None, timeout_sec=0.0):
        calls.update(hwnd=hwnd, timeout=timeout_sec, has_stop=callable(stop_check))
        return calls.pop("result", (True, "战令领取完成：已回主世界"))

    bp.claim_battle_pass = fake_claim
    launcher_mod.find_game_window = lambda: 777
    youli_mod.load_daily_step = lambda *a, **k: None
    daily_mod.load_daily_step = lambda *a, **k: None
    like_mod.load_like_back_step = lambda *a, **k: None
    try:
        launch_cfg = {"post_launch_ingame_flow": "nshm", "post_launch_ingame_flow_timeout": 120}

        hook_calls = {}
        success, status, _duration = _run_hook(launch_cfg, hook_calls)
        check("成功 → (True, 成功)", success is True and status == "成功", (success, status))
        check("把游戏窗口句柄传给流程", calls.get("hwnd") == 777, calls)
        check("预算从配置透传", calls.get("timeout") == 120.0, calls)
        check("把停止回调传给流程", calls.get("has_stop") is True, calls)
        check("成功也收尾清进程", hook_calls.get("killed") == 1, hook_calls)

        calls["result"] = (False, "按 F4 ×3 后未出现战令页（当前页面：主世界；OCR: …）")
        hook_calls = {}
        success, status, _duration = _run_hook(launch_cfg, hook_calls)
        check("失败 → (False, 战令领取失败(原因))",
              success is False and status.startswith("战令领取失败("), (success, status))
        check("日报状态不带 OCR 摘要", "当前页面" not in status, status)
        check("失败也清进程", hook_calls.get("killed") == 1, hook_calls)

        hook_calls = {}
        success, status, _duration = _run_hook(launch_cfg, hook_calls, abort=True)
        check("用户终止 → (False, 用户终止)", success is False and status == "用户终止", (success, status))
        success, status, _duration = _run_hook(launch_cfg, {}, abort=True, watchdog=True)
        check("看门狗止损 → (False, 看门狗止损)", success is False and status == "看门狗止损", status)

        calls.clear()
        settled = _run_hook({"post_launch_ingame_flow": "something-else"}, {}, abort=True)
        check("其它游戏不触发本钩子（返回 None 进监控）", settled is None and not calls, (settled, calls))
    finally:
        (bp.claim_battle_pass, launcher_mod.find_game_window, youli_mod.load_daily_step,
         daily_mod.load_daily_step, like_mod.load_like_back_step) = orig


# ── 25. 真机帧回放（显式开关）──────────────────────────────────────────────


def test_real_frames():
    print("[24] 真机帧回放：真实 OCR 引擎 + data/artifacts 参考帧")
    if os.environ.get("GAMEAUTO_NSHM_REAL_FRAMES") != "1":
        print("  SKIP 未设置 GAMEAUTO_NSHM_REAL_FRAMES=1（默认快回归不付引擎冷启动成本）")
        return
    ref_dir = PROJECT_ROOT / "data" / "artifacts"
    cases = [
        ("ref_nshm_battlepass_main_20261212.png", (bp.PAGE_MAIN, "")),
        ("ref_nshm_battlepass_reward_tab_20261212.png", (bp.PAGE_PASS_REWARD, "")),
        ("ref_nshm_battlepass_tasks_tab_20261212.png", (bp.PAGE_PASS_TASKS, "")),
        ("ref_nshm_battlepass_tasks_tab_levelup_20261212.png", (bp.PAGE_PASS_TASKS, bp.OVERLAY_LEVELUP)),
        ("ref_nshm_battlepass_reward_tab_claimable_20261212.png", (bp.PAGE_PASS_REWARD, "")),
        ("ref_nshm_battlepass_reward_popup_20261212.png", (bp.PAGE_UNKNOWN, bp.OVERLAY_REWARD)),
    ]
    missing = [name for name, _ in cases if not (ref_dir / name).is_file()]
    if missing:
        print(f"  SKIP 参考帧不在 {ref_dir}：{missing}")
        return
    import numpy as np
    from PIL import Image

    from game_auto.runtime import ocr_click_tester as oct

    engine = oct._get_onnxocr_engine(LOG)
    if engine is None:
        print("  SKIP onnxocr v6 引擎不可用")
        return
    for name, wanted in cases:
        image = Image.open(ref_dir / name).convert("RGB")
        result, _ = engine(np.asarray(image))
        raw = []
        for box, text, conf in result:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            raw.append({
                "text": text, "confidence": float(conf),
                "box": (min(xs), min(ys), max(xs), max(ys)),
                "center": ((min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2),
            })
        items = nl.items_from_results(raw, 0, 0)
        got = bp.detect_page(items)
        check(f"{name} → {wanted}", got == wanted, got)
    # 帧上的点击目标也要能在真实像素上定位到
    def labels(name):
        image = Image.open(ref_dir / name).convert("RGB")
        result, _ = engine(np.asarray(image))
        raw = [{"text": t, "confidence": float(c), "center": (
            (min(p[0] for p in b) + max(p[0] for p in b)) // 2,
            (min(p[1] for p in b) + max(p[1] for p in b)) // 2)} for b, t, c in result]
        return nl.items_from_results(raw, 0, 0)

    tasks = labels("ref_nshm_battlepass_tasks_tab_20261212.png")
    check("真实帧·任务页签", bp.find_label(tasks, "任务", max_y=int(H * bp.TAB_LABEL_MAX_Y_FRAC)) == (1786, 124))
    check("真实帧·任务页「一键领取」",
          bp.find_label(tasks, bp.CLAIM_TEXT, min_y=int(H * bp.CLAIM_MIN_Y_FRAC)) == (1657, 926))
    reward = labels("ref_nshm_battlepass_reward_tab_claimable_20261212.png")
    check("真实帧·琳琅奖励页签",
          bp.find_label(reward, "琳琅奖励", max_y=int(H * bp.TAB_LABEL_MAX_Y_FRAC)) == (1485, 124))
    check("真实帧·琳琅奖励页「一键领取」",
          bp.find_label(reward, bp.CLAIM_TEXT, min_y=int(H * bp.CLAIM_MIN_Y_FRAC)) == (1690, 881))


def main():
    test_detect_page()
    test_find_label()
    test_daily_cap()
    test_daily_footer_states()
    test_happy_path()
    test_already_claimed()
    test_f4_swallowed_label_fallback()
    test_f4_slow_open()
    test_f4_swallowed_once()
    test_f4_swallowed_no_label()
    test_f4_opens_other_page()
    test_claim_no_feedback()
    test_claim_inert_no_stock()
    test_claim_inert_needs_footer_evidence()
    test_claim_inert_weekly_capped()
    test_claim_inert_weekly_capped_no_footer()
    test_notice_modal()
    test_notice_modal_stuck()
    test_claim_transition_frames()
    test_claim_limit()
    test_daily_cap_note()
    test_levelup_stuck()
    test_popup_stuck()
    test_esc_stuck()
    test_esc_back_one_level()
    test_tab_label_renders_late()
    test_esc_only_on_pass_page()
    test_stop()
    test_window_dead()
    test_window_restore()
    test_not_admin()
    test_window_missing()
    test_not_foreground()
    test_click_blocked()
    test_budget_exhausted()
    test_wiring()
    test_real_frames()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
