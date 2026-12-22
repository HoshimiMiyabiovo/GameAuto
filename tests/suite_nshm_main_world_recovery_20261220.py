# -*- coding: utf-8 -*-
"""逆水寒手游 主世界判定 + ESC 归位回归（2026-12-20 事故 #948/#949/#950）。

事故：一条龙跑到主世界后，日课 / 战令 / 回赞三条流程在 20 秒内栽在同一屏
（`flow_failures/20261220_1830{36,47,56}_NSHM_*`，画面都是「主世界 + 右侧展开的
系统菜单」）。人早就在主世界——只是那一帧 HUD 文字没读出来：

- 进主世界几分钟后 HUD 键位提示淡成半透明，OCR 整帧读不到 跳跃/冲刺/上马/承影；
- 兜底用的底部等级行 `99(28)级` 压在花丛上会被检测头拆框，同一屏连扫三帧分别读成
  「99 + (28)级」「28)级」「整行漏检」，整串正则 `^\\d+\\(\\d+\\)级$` 一个都对不上；
- 于是判「不是主世界」→ 按 ESC → **把系统菜单打开了** → 菜单帧照样读不出主世界
  → 再按 ESC 菜单关了、回到主世界，还是读不出 → 又开……「画面不变熔断」被交替画面
  骗过，最后菜单留在屏上；战令前置检查既不认也不关，干等 10s 判「起点不对」。

修法（与白荆 `_ensure_main_ui` 同思路：不靠单帧文字，认页再按）：

1. **判据**：主世界判定先排除系统菜单（`nshm_launcher.is_esc_menu`：专属词 ≥2 或
   功能宫格标签 ≥6）；等级行认拆框后剩下的「(数字)级」。
2. **归位状态机**（`nshm_youli._recover_to_main_world`，日课/游历/回赞共用）：
   判不出先连扫几帧；看到系统菜单就知道自己在哪——菜单只压在主世界 HUD 上面，
   关掉即到，不必再读 HUD；熔断照旧。
3. **战令**：系统菜单单独成页（`PAGE_ESC_MENU`），前置检查与回主世界看到它就关。

桩里的帧是按真实 OCR 输出的结构转写的：界面标签（菜单宫格 / 追踪的任务 /
等级行的几种读法）照实，聊天与昵称一律换成编造值。真机帧互斥矩阵见
`test_real_frames`（`GAMEAUTO_NSHM_REAL_FRAMES=1` 才跑，默认不付引擎冷启动成本）。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_main_world_recovery_20261220.py
"""

import logging
import os
import sys
import time
import types
from pathlib import Path

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from game_auto.runtime import nshm_battle_pass as bp  # noqa: E402
from game_auto.runtime import nshm_like_back as lb  # noqa: E402
from game_auto.runtime import nshm_launcher as nl  # noqa: E402
from game_auto.runtime import nshm_youli as ny  # noqa: E402

FAILURES = []
LOG = logging.getLogger("nshm_main_world_recovery_test")
LOG.setLevel(logging.CRITICAL)
HWND = 1


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


# ── 帧（nshm_youli._ocr 形态：text / confidence / center，屏幕坐标）────────────
# 坐标与置信度取自 2026-12-20 三张取证帧与 12-15 菜单帧的真实 OCR 输出。


def row(text, cx, cy, conf=1.0):
    return {
        "text": text, "confidence": conf,
        "box": (int(cx - 30), int(cy - 10), int(cx + 30), int(cy + 10)),
        "center": (int(cx), int(cy)),
    }


def frame(*rows):
    return [row(*r) for r in rows]


# 主世界左侧的任务追踪（常驻 HUD，不是可关的弹层）
TRACKER = frame(
    ("菠萝农场·种植", 231, 44, 0.99), ("成熟后使用造型喷雾定", 249, 88),
    ("制外观", 165, 121), ("不同造型喷雾将随机不", 248, 153), ("同外观", 167, 187),
)
# 左下聊天（真实帧里是玩家聊天，这里换成编造值）
CHAT = frame(("[测试角色]：今天风和日丽", 250, 917, 0.94), ("[测试角色]：有人一起做日课吗", 230, 1020))
# 系统菜单右侧功能宫格的稳定部分
MENU_GRID = frame(
    ("角色", 1872, 165), ("K", 1573, 192), ("F12", 1710, 192), ("F8", 1302, 196, 0.99),
    ("扮演", 1421, 214),
    ("庄园", 1330, 244), ("派对", 1420, 244), ("剧组", 1510, 243),
    ("武功", 1639, 277), ("外观", 1766, 277), ("主页", 1871, 272), ("F11", 1396, 287),
    ("身份", 1332, 334), ("好感", 1420, 334), ("F10", 1753, 328),
    ("宗派", 1686, 375), ("装备", 1769, 373), ("背包", 1871, 377),
    ("星梦", 1422, 395), ("闲趣", 1332, 426), ("乐园", 1420, 424),
    ("武蕴", 1685, 468), ("群侠", 1776, 468), ("休闲", 1370, 481), ("宠物", 1872, 486),
    ("竞技", 1372, 511, 0.81), ("副本", 1567, 521),
    ("小镇", 1372, 590), ("任务", 1769, 600), ("排行", 1869, 592),
    ("游历", 1369, 620, 0.97), ("F7", 1705, 644), ("珍玩", 1372, 673),
    ("开放", 1766, 689), ("收藏", 1373, 703), ("设置", 1872, 700), ("世界", 1768, 730),
    ("师徒", 1485, 773), ("帮会", 1573, 772),
    ("约战", 1331, 835), ("教程", 1769, 856), ("锦标", 1332, 862),
    ("结义", 1486, 862), ("情缘", 1573, 864),
)
MENU_MARKERS = frame(
    ("脱卡", 1873, 809, 0.99), ("自断经脉", 1870, 835),
    ("扭蛋机", 1646, 1024), ("抽奶茶券", 1666, 982, 0.93),
)
MENU_BOTTOM = frame(("头条新公告", 1440, 1018, 0.96), ("攻略", 1780, 1026))
HUD_ANCHORS = frame(
    ("跳跃空格", 1856, 888), ("冲刺左Shift", 1677, 1038), ("上马", 1838, 724), ("承影·弓Z", 1727, 749, 0.97),
)
LEVEL_WHOLE = frame(("99(28)级", 1085, 994))
LEVEL_SPLIT = frame(("99", 1070, 993), ("(28)级", 1100, 993))
LEVEL_TAIL_NO_PAREN = frame(("28)级", 1108, 993, 0.95))
LEVEL_JI_ONLY = frame(("级", 1122, 994))


def _menu(level):
    return TRACKER + MENU_GRID + MENU_MARKERS + MENU_BOTTOM + CHAT + level


# 12-15 菜单帧（ref_nshm_esc_menu_20261215.png）：等级行被**整行**读出来
MENU_WHOLE = _menu(LEVEL_WHOLE)
# #950：等级行拆成「99」+「(28)级」
MENU_SPLIT = _menu(LEVEL_SPLIT)
# #948：只剩「28)级」（左括号也丢了）
MENU_TAIL = _menu(LEVEL_TAIL_NO_PAREN)
# #949：只剩一个「级」
MENU_JI = _menu(LEVEL_JI_ONLY)
# 假想：四个专属词全漏读，只剩宫格——负向判定靠宫格计数兜住
MENU_GRID_ONLY = TRACKER + MENU_GRID + MENU_BOTTOM + CHAT + LEVEL_WHOLE
# 假想：菜单开着且 HUD 锚点也读到了（等级行 + 锚点都在，也仍不是可操作的主世界）
MENU_WITH_HUD = _menu(HUD_ANCHORS)

# 今天 18:30:28.960 那一帧的形态：人在主世界，HUD 锚点与等级行一个都没读出来
MAIN_UNREADABLE = TRACKER + CHAT
MAIN_TAIL = MAIN_UNREADABLE + LEVEL_SPLIT
MAIN_TAIL_NO_PAREN = MAIN_UNREADABLE + LEVEL_TAIL_NO_PAREN
MAIN_WHOLE = MAIN_UNREADABLE + LEVEL_WHOLE
MAIN_HUD = MAIN_UNREADABLE + HUD_ANCHORS

QINGYASHU = frame(("青崖书", 400, 60), ("活力", 300, 150), ("推荐", 600, 300), ("日课点进度", 500, 900))
YOULI = frame(("游历", 100, 700), ("行囊设置", 1500, 1000), ("奖励领取", 1700, 1000), ("游历收益", 1800, 400))
TOWN = frame(("小镇", 100, 700), ("总览", 1800, 100), ("拜访好友", 1800, 200), ("可招募", 1800, 300))
UNKNOWN = frame(("某段日志窗口文字", 500, 500))
# 假想：压在主世界上的一层残留说明（12-19 事故那种，ESC 一次关掉）
LAYER = frame(("玩法说明", 960, 300), ("知道了", 960, 700))
# 2026-12-22 #985 取证帧：事件结算后又弹的一层「恭喜获得」领奖浮层（3 个文本区）
POPUP = frame(("恭喜获得", 988, 356), ("3", 784, 548), ("点击空白处关闭界面", 972, 999))


def launcher_items(rows):
    """youli 形态 → nshm_launcher.items_from_results 的条目形态（战令/登录链吃这种）。"""
    return nl.items_from_results(list(rows), 0, 0)


# ── 1. 纯判据 ────────────────────────────────────────────────────────────────


def test_level_line_forms():
    print("[1] 等级行：整串 / 拆框形态都认，别的等级写法不认")
    for name, texts in (
        ("整行 99(28)级", ["99(28)级"]),
        ("全角括号 99（28）级", ["99（28）级"]),
        ("拆框只剩 (28)级", ["99", "(28)级"]),
        ("拆框且左括号丢失 28)级", ["28)级"]),
    ):
        check(f"{name} → 等级行", nl.is_main_level_line(texts), texts)
    for name, texts in (
        ("单独的 99", ["99"]), ("单独的 级", ["级"]), ("99 与 级 各一框", ["99", "级"]),
        ("丢了「级」的 99(28)", ["99(28)"]),
        ("战令 86级", ["86级"]), ("战令 等级87可得", ["等级87可得"]), ("战令 购买等级", ["购买等级"]),
        ("小镇已满级", ["小镇已满级"]),
    ):
        check(f"{name} → 不算等级行", not nl.is_main_level_line(texts), texts)


def test_menu_predicate():
    print("[2] 系统菜单：专属词 ≥2，或宫格标签整词 ≥6")
    check("专属词 2 个 → 菜单", nl.is_esc_menu(["自断经脉", "脱卡"]))
    check("专属词 1 个 + 宫格 2 个 → 不算菜单", not nl.is_esc_menu(["脱卡", "任务", "副本"]))
    check("宫格 6 个（专属词全漏）→ 菜单",
          nl.is_esc_menu(list(nl.ESC_MENU_GRID_LABELS[:6])))
    check("宫格 5 个 → 还不算菜单", not nl.is_esc_menu(list(nl.ESC_MENU_GRID_LABELS[:5])))
    check("宫格按整词比：「任务进度12轮」不算「任务」",
          not nl.is_esc_menu(["任务进度12轮"] + list(nl.ESC_MENU_GRID_LABELS[:5])))
    check("主世界追踪/聊天/等级行 → 不是菜单",
          not nl.is_esc_menu(["菠萝农场·种植", "制外观", "99(28)级", "[测试角色]：今天风和日丽"]))
    check("回赞的菜单判据与 launcher 同源",
          all(lb._is_esc_menu_page(f) == nl.is_esc_menu(ny._texts(f))
              for f in (MENU_WHOLE, MENU_SPLIT, MENU_GRID_ONLY, MAIN_HUD, QINGYASHU, UNKNOWN)))


def test_main_world_excludes_menu():
    print("[3] 主世界判定：菜单开着不算主世界（哪怕等级行 / HUD 锚点都读得到）")
    menus = (
        ("12-15 菜单帧·整行等级行", MENU_WHOLE),
        ("#950 菜单帧·99 + (28)级", MENU_SPLIT),
        ("#948 菜单帧·28)级", MENU_TAIL),
        ("#949 菜单帧·只剩「级」", MENU_JI),
        ("专属词全漏·只剩宫格", MENU_GRID_ONLY),
        ("菜单 + HUD 锚点", MENU_WITH_HUD),
    )
    for name, fr in menus:
        check(f"{name}：不判主世界", not ny._is_main_world(fr))
        check(f"{name}：判系统菜单", ny._is_esc_menu_page(fr))
        check(f"{name}：战令 → PAGE_ESC_MENU", bp.detect_page(launcher_items(fr)) == (bp.PAGE_ESC_MENU, ""),
              bp.detect_page(launcher_items(fr)))

    mains = (
        ("HUD 锚点 ≥2", MAIN_HUD), ("整行等级行", MAIN_WHOLE),
        ("拆框 (28)级", MAIN_TAIL), ("28)级", MAIN_TAIL_NO_PAREN),
    )
    for name, fr in mains:
        check(f"主世界·{name}：判主世界", ny._is_main_world(fr))
        check(f"主世界·{name}：不是菜单", not ny._is_esc_menu_page(fr))
        check(f"主世界·{name}：战令 → PAGE_MAIN", bp.detect_page(launcher_items(fr)) == (bp.PAGE_MAIN, ""),
              bp.detect_page(launcher_items(fr)))
        check(f"主世界·{name}：登录链 → STAGE_MAIN", nl.detect_stage(launcher_items(fr)) == nl.STAGE_MAIN)

    # 登录链没有菜单排除这一步（登录途中开不出菜单），靠「丢级不认」挡菜单帧——口径不变
    check("登录链：丢了「级」的 99(28) 仍不判主世界",
          nl.detect_stage(launcher_items(frame(("角色", 1872, 165), ("背包", 1871, 378), ("99(28)", 1085, 994))))
          != nl.STAGE_MAIN)

    check("HUD 一个都没读出来 → 单帧判不出（交给归位状态机连扫/认菜单）",
          not ny._is_main_world(MAIN_UNREADABLE))
    for name, fr in (("青崖书", QINGYASHU), ("游历页", YOULI), ("小镇页", TOWN), ("未知页", UNKNOWN)):
        check(f"{name}：既不是主世界也不是菜单",
              not ny._is_main_world(fr) and not ny._is_esc_menu_page(fr))
    check("青崖书上的「副本」/战令页签「任务」不会被当成菜单宫格",
          not ny._is_esc_menu_page(QINGYASHU + frame(("副本", 700, 400), ("任务", 1786, 124))))


# ── 2. 归位状态机（nshm_youli）────────────────────────────────────────────────


class Harness:
    """按序吐帧的 OCR 桩 + 记按键；等待不打真实时间。帧用完后重复最后一帧。"""

    def __init__(self, frames, stop_after_ocr=None):
        self.frames = list(frames)
        self.index = 0
        self.keys = []
        self.clicks = []
        self.ocr_calls = 0
        # 扫到第 N 帧之后用户点了停止（None = 不停止）
        self.stop = [False]
        self.stop_after_ocr = stop_after_ocr

    def _ocr(self, logger, hwnd):
        self.ocr_calls += 1
        if self.stop_after_ocr is not None and self.ocr_calls >= self.stop_after_ocr:
            self.stop[0] = True
        if not self.frames:
            return []
        fr = self.frames[min(self.index, len(self.frames) - 1)]
        self.index += 1
        return list(fr)

    def _press_escape(self, logger):
        self.keys.append("escape")

    def _click_frac(self, logger, rect, frac):
        self.clicks.append((round(float(frac[0]), 4), round(float(frac[1]), 4)))
        return True

    def _sleep(self, seconds, stop_check=None):
        return not (stop_check and stop_check())

    def patch(self):
        self._orig = (ny._ocr, ny._press_escape, ny._sleep, ny._click_frac, ny._rect)
        ny._ocr, ny._press_escape, ny._sleep = self._ocr, self._press_escape, self._sleep
        ny._click_frac = self._click_frac
        ny._rect = lambda hwnd: (0, 0, 1920, 1080)
        return self

    def unpatch(self):
        ny._ocr, ny._press_escape, ny._sleep, ny._click_frac, ny._rect = self._orig


def run(frames, fn):
    h = Harness(frames).patch()
    try:
        return fn(h), h
    finally:
        h.unpatch()


def ensure(h):
    return ny._ensure_main_world(LOG, HWND, None)


def back(h):
    return ny._back_to_main_world(LOG, HWND, None)


def test_recover_timeline():
    print("[4] 归位状态机：今天的时间线逐条回放")
    # ① #948 日课起手：人在主世界但 HUD 读不出 → ESC 开出菜单 → 关掉即到，不再开关第二轮
    (ok, detail, _res), h = run([MAIN_UNREADABLE] * 3 + [MENU_TAIL] + [MAIN_UNREADABLE] * 3, ensure)
    check("#948 起点：判不出 HUD 也能归位", ok is True, (ok, detail))
    check("#948 起点：ESC 恰好两下（开 + 关），不是旧实现的 3 下开关", h.keys == ["escape", "escape"], h.keys)
    check("#948 起点：说明点明是关掉系统菜单回到主世界", "关掉系统菜单" in detail and "主世界" in detail, detail)

    # ② 同一时间线跑收尾（小镇页起手，ESC 一次只退一层）
    (ok, detail, _res), h = run([TOWN] + [MAIN_UNREADABLE] * 3 + [MENU_SPLIT] + [MAIN_UNREADABLE] * 3, back)
    check("收尾：小镇 → 主世界(读不出) → 菜单 → 关掉即回大世界", ok is True, (ok, detail))
    check("收尾：ESC 三下", h.keys == ["escape"] * 3, h.keys)
    check("收尾：说明写的是大世界", "大世界" in detail, detail)

    # ③ 起手就压着上一条流程留下的系统菜单：第一下 ESC 是关菜单，读不出 HUD 也认
    (ok, detail, _res), h = run([MENU_WHOLE] + [MAIN_UNREADABLE] * 3, ensure)
    check("起手是菜单：一下 ESC 关掉即到主世界", ok is True and h.keys == ["escape"], (ok, detail, h.keys))
    check("起手是菜单：没有再把它打开", "关掉系统菜单" in detail, detail)

    # ④ 关菜单后读到 HUD：按正面证据收口
    (ok, detail, _res), h = run([MENU_WHOLE, MAIN_TAIL], ensure)
    check("关菜单后读到等级行 → ESC 1 次回到主世界",
          ok is True and detail == "ESC 1 次回到主世界" and h.keys == ["escape"], (ok, detail, h.keys))

    # ⑤ 关菜单动画：按完第一帧还读得到菜单 → 先连扫等它落定，**不多按那一下**
    (ok, detail, _res), h = run([MENU_WHOLE, MENU_WHOLE] + [MAIN_UNREADABLE] * 3, ensure)
    check("关菜单动画中不会把菜单重新打开（只按一下）",
          ok is True and h.keys == ["escape"], (ok, detail, h.keys))

    # ⑥ 第一下关菜单被吞：连扫后仍在菜单里 → 再按一下，计入熔断
    (ok, detail, _res), h = run([MENU_WHOLE] * 4 + [MAIN_UNREADABLE] * 3, ensure)
    check("关菜单被吞 → 补按一下后关掉", ok is True and h.keys == ["escape"] * 2, (ok, detail, h.keys))

    # ⑦ 残留层 + 读不出 HUD 的主世界：关层 → 开菜单 → 关菜单，三下
    (ok, detail, _res), h = run([LAYER] + [MAIN_UNREADABLE] * 3 + [MENU_WHOLE] + [MAIN_UNREADABLE] * 3, ensure)
    check("残留层逐层剥完、菜单关掉后归位", ok is True and h.keys == ["escape"] * 3, (ok, detail, h.keys))

    # ⑧ 菜单永远关不掉：按满上限即停，不无限连按
    (ok, detail, _res), h = run([MENU_WHOLE], ensure)
    check("菜单关不掉 → 按满 ESC_RETRY_LIMIT 次即停手",
          ok is False and h.keys == ["escape"] * ny.ESC_RETRY_LIMIT, (ok, detail, h.keys))


def test_recover_no_blind_escape():
    print("[5] 不盲按：HUD 逐帧闪烁时先连扫，读到就不动 ESC")
    (ok, detail, _res), h = run([MAIN_UNREADABLE, MAIN_TAIL], ensure)
    check("第 2 帧才读到等级行 → 零 ESC 通过", ok is True and h.keys == [], (ok, detail, h.keys))
    check("说明是连扫后才读到", "连扫后才读到" in detail, detail)
    check("只扫了 2 帧", h.ocr_calls == 2, h.ocr_calls)

    (ok, detail, _res), h = run([MAIN_UNREADABLE, MAIN_UNREADABLE, MAIN_WHOLE], ensure)
    check("第 3 帧才读到 → 零 ESC 通过", ok is True and h.keys == [], (ok, detail, h.keys))

    (ok, detail, _res), h = run([TOWN, MAIN_TAIL], back)
    check("收尾同理：读到主世界就不按 ESC", ok is True and h.keys == [], (ok, detail, h.keys))

    (ok, detail, _res), h = run([MAIN_HUD], ensure)
    check("第一帧就是主世界 → 不多扫", ok is True and detail == "已在主世界" and h.ocr_calls == 1,
          (ok, detail, h.ocr_calls))
    (ok, detail, _res), h = run([MAIN_HUD], back)
    check("收尾第一帧就是主世界 → 立刻返回", ok is True and detail == "已在大世界" and h.ocr_calls == 1,
          (ok, detail, h.ocr_calls))


def test_recover_fuses():
    print("[6] 熔断：未知页面不无限连按")
    (ok, detail, _res), h = run([UNKNOWN], ensure)
    check("未知画面 ESC 两下不变 → 停手", ok is False and "画面未变化" in detail, (ok, detail))
    check("只按了两下", h.keys == ["escape"] * 2, h.keys)

    changing = [frame((f"陌生页面{i}", 500 + i, 500)) for i in range(12)]
    (ok, detail, _res), h = run(changing, ensure)
    check("每按一下画面都变（不是主世界也不是菜单）→ 按满上限如实失败",
          ok is False and detail == f"ESC {ny.ESC_RETRY_LIMIT} 次仍不在主世界", (ok, detail))
    check("没有超过上限", len(h.keys) == ny.ESC_RETRY_LIMIT, h.keys)

    (ok, detail, _res), h = run([UNKNOWN], back)
    check("收尾同口径", ok is False and "画面未变化" in detail and h.keys == ["escape"] * 2, (ok, detail, h.keys))


def test_recover_subpages():
    print("[7] 子页：起点放行日课/游历页，收尾不放行")
    (ok, detail, _res), h = run([QINGYASHU], ensure)
    check("起点在青崖书 → 直接放行，零 ESC", ok is True and detail == "已在日课/游历界面" and h.keys == [],
          (ok, detail, h.keys))
    (ok, detail, _res), h = run([MAIN_UNREADABLE, YOULI], ensure)
    check("连扫中读到游历页 → 放行", ok is True and detail == "已在日课/游历界面" and h.keys == [],
          (ok, detail, h.keys))
    (ok, detail, _res), h = run([QINGYASHU] * 3 + [MAIN_HUD], back)
    check("收尾在青崖书 → ESC 一次退到主世界", ok is True and detail == "ESC 1 次回到大世界" and h.keys == ["escape"],
          (ok, detail, h.keys))


def test_recover_reward_popup_20261222():
    print("[7b] 领奖浮层挡在归位路上（2026-12-22 #985/#987）：点空白关掉，不按 ESC 硬耗")
    (ok, detail, _res), h = run([POPUP, MAIN_WHOLE], ensure)
    check("起手是领奖浮层 → 点空白关掉后归位（零 ESC）",
          ok is True and h.keys == [], (ok, detail, h.keys))
    check("点的是空白关闭点", h.clicks == [(0.08, 0.5)], h.clicks)

    (ok, detail, _res), h = run([TOWN, POPUP, MAIN_WHOLE], back)
    check("ESC 路上冒出的领奖浮层 → 点空白关掉后继续归位（不再按 ESC 硬耗）",
          ok is True and h.keys == [] and h.clicks == [(0.08, 0.5)],
          (ok, detail, h.keys, h.clicks))

    (ok, detail, _res), h = run([POPUP], ensure)
    check("浮层点不掉 → 点空白有上限，随后按熔断如实失败",
          ok is False and len(h.clicks) == ny.POPUP_DISMISS_LIMIT and "画面未变化" in detail,
          (ok, detail, h.clicks, h.keys))


def run_stop(frames, stop_after_ocr, fn):
    """扫到第 stop_after_ocr 帧后置停止标志，跑 fn；返回 ((ok, detail, results), harness)。"""
    h = Harness(frames, stop_after_ocr=stop_after_ocr).patch()
    try:
        return fn(h, lambda: h.stop[0]), h
    finally:
        h.unpatch()


def test_recover_stop():
    print("[8] 用户停止：落在每个等待点上都不再按键、原样返回")
    U, M = MAIN_UNREADABLE, MENU_WHOLE

    # 判不出主世界的连扫途中
    (ok, detail, _res), h = run_stop([U] * 3, 1, lambda hh, stop: ny._ensure_main_world(LOG, HWND, stop))
    check("连扫途中停止 → (False, 用户停止)，没按 ESC、置位后没再扫",
          ok is False and detail == "用户停止" and h.keys == [] and h.ocr_calls == 1,
          (ok, detail, h.keys, h.ocr_calls))

    # ESC 开出菜单之后（下一步本该是关菜单）
    (ok, detail, _res), h = run_stop([U] * 3 + [M], 4, lambda hh, stop: ny._ensure_main_world(LOG, HWND, stop))
    check("开出菜单后停止 → 不再去关菜单", ok is False and detail == "用户停止" and h.keys == ["escape"],
          (ok, detail, h.keys))

    # 关菜单动画的连扫途中
    (ok, detail, _res), h = run_stop([M, M, U], 2, lambda hh, stop: ny._ensure_main_world(LOG, HWND, stop))
    check("关菜单动画中停止 → 不补按", ok is False and detail == "用户停止" and h.keys == ["escape"],
          (ok, detail, h.keys))
    check("关菜单动画中停止：停住后没有再扫", h.ocr_calls == 2, h.ocr_calls)

    # 菜单已关、找正面证据的连扫途中（此时还不该按「已归位」收口）
    (ok, detail, _res), h = run_stop([M, U, U], 2, lambda hh, stop: ny._ensure_main_world(LOG, HWND, stop))
    check("关菜单后找 HUD 时停止 → 不假报归位", ok is False and detail == "用户停止" and h.keys == ["escape"],
          (ok, detail, h.keys))

    # 收尾同口径
    (ok, detail, _res), h = run_stop([TOWN] * 3 + [M], 4, lambda hh, stop: ny._back_to_main_world(LOG, HWND, stop))
    check("收尾：开出菜单后停止 → 不再去关菜单", ok is False and detail == "用户停止" and h.keys == ["escape"],
          (ok, detail, h.keys))


# ── 3. 回赞接线 ──────────────────────────────────────────────────────────────


class LikeBackHarness:
    """回赞模块自己的入口打桩（它的套件就是这么打的），状态机从这些入口走。"""

    def __init__(self, frames):
        self.h = Harness(frames)
        self.h.lb_clicks = []
        self._orig = None

    def patch(self):
        self._orig = (lb._youli, lb._ocr, lb._press_escape, lb._sleep)
        lb._youli = lambda: types.SimpleNamespace(
            _is_main_world=ny._is_main_world, _stopped=ny._stopped,
            _rect=lambda hwnd: (0, 0, 1920, 1080),
            _click_screen=lambda logger, center: (
                self.h.lb_clicks.append(tuple(center)), True)[1],
        )
        lb._ocr, lb._press_escape, lb._sleep = self.h._ocr, self.h._press_escape, self.h._sleep
        return self

    def unpatch(self):
        lb._youli, lb._ocr, lb._press_escape, lb._sleep = self._orig


def run_lb(frames, fn):
    env = LikeBackHarness(frames).patch()
    try:
        return fn(env.h), env.h
    finally:
        env.unpatch()


def test_like_back_wiring():
    print("[9] 回赞：归位走同一个状态机，带总预算")
    later = time.time() + 60

    (ok, detail, _res), h = run_lb([MENU_WHOLE] + [MAIN_UNREADABLE] * 3,
                             lambda hh: lb._ensure_main_world(LOG, HWND, None, later))
    check("#950 起手是菜单 → 一下 ESC 关掉即到", ok is True and h.keys == ["escape"] and "关掉系统菜单" in detail,
          (ok, detail, h.keys))

    (ok, detail, _res), h = run_lb([MAIN_UNREADABLE] * 3 + [MENU_SPLIT] + [MAIN_UNREADABLE] * 3,
                             lambda hh: lb._ensure_main_world(LOG, HWND, None, later))
    check("起手读不出 HUD → 开菜单 + 关菜单两下归位", ok is True and h.keys == ["escape"] * 2, (ok, detail, h.keys))

    (ok, detail, _res), h = run_lb([MAIN_UNREADABLE, MAIN_WHOLE],
                             lambda hh: lb._ensure_main_world(LOG, HWND, None, later))
    check("连扫读到等级行 → 零 ESC", ok is True and h.keys == [], (ok, detail, h.keys))

    # 收尾：调用方已有当帧时直接用，不再为第一帧多扫一次
    (ok, detail, _res), h = run_lb([MAIN_UNREADABLE] * 3,
                             lambda hh: lb._back_to_main_world(LOG, HWND, None, later, results=MENU_WHOLE))
    check("收尾带当帧：菜单 → 一下 ESC 关掉", ok is True and h.keys == ["escape"], (ok, detail, h.keys))
    check("收尾带当帧：没有为第一帧多扫（关菜单后 1 帧 + 连扫 2 帧）", h.ocr_calls == 3, h.ocr_calls)

    (ok, detail, _res), h = run_lb([MAIN_UNREADABLE, UNKNOWN, UNKNOWN],
                             lambda hh: lb._ensure_main_world(LOG, HWND, None, later))
    check("回不到主世界：旧熔断文案保留（仍不在主世界）",
          ok is False and "仍不在主世界" in detail, (ok, detail))

    (ok, detail, _res), h = run_lb([MAIN_UNREADABLE],
                             lambda hh: lb._ensure_main_world(LOG, HWND, None, time.time() - 1))
    check("总预算已耗尽 → 如实返回，不按 ESC",
          ok is False and detail == "回赞总预算已耗尽（未回到主世界）" and h.keys == [], (ok, detail, h.keys))

    # 2026-12-22 #985/#987：上一条流程留下「恭喜获得」领奖浮层，回赞起手归位先点空白关掉
    (ok, detail, _res), h = run_lb([POPUP, MAIN_WHOLE],
                             lambda hh: lb._ensure_main_world(LOG, HWND, None, later))
    check("回赞归位：领奖浮层挡路 → 点空白关掉后归位（零 ESC）",
          ok is True and h.keys == [] and len(h.lb_clicks) == 1,
          (ok, detail, h.keys, h.lb_clicks))


# ── 4. 战令：系统菜单单独成页 ─────────────────────────────────────────────────


def test_battle_pass_menu():
    print("[10] 战令：前置检查 / 回主世界看到系统菜单就关")
    import suite_nshm_battle_pass_20261212 as bps

    menu_items = launcher_items(MENU_SPLIT)
    unreadable_items = launcher_items(MAIN_UNREADABLE)

    class MenuEnv(bps.Env):
        """在原状态机上补两个真实状态：系统菜单、HUD 读不出的主世界。"""

        def __init__(self):
            super().__init__()
            self.menu_closes_to = "main"     # main / main_unreadable / menu（关不掉）
            self.menu_close_swallow = 0      # 前几下「关菜单」被吞

        def state_frame(self):
            if self.state == "menu":
                return list(menu_items)
            if self.state == "main_unreadable":
                return list(unreadable_items)
            return super().state_frame()

        def press(self, logger, hwnd, key):
            # HUD 读不出的主世界里 F4 照样能开战令
            if key == "f4" and self.state == "main_unreadable":
                self.state = "main"
            if key == "escape" and self.state in ("main", "main_unreadable", "menu"):
                if not self.foreground:
                    return False
                self.presses.append(key)
                if not self.esc_works:
                    return True
                if self.state == "menu":
                    if self.menu_close_swallow > 0:
                        self.menu_close_swallow -= 1
                        return True
                    self.state = self.menu_closes_to
                else:
                    self.state = "menu"
                return True
            return super().press(logger, hwnd, key)

    # ① 起手压着上一条流程留下的系统菜单：关掉 → 接着 F4 开战令 → 整条领完回主世界
    env = MenuEnv()
    env.state = "menu"
    ok, msg = bps.run(env)
    check("起手是系统菜单 → 关掉后照常领战令", ok is True, msg)
    check("先关菜单再按 F4（#949 的「干等 10s 判起点不对」不再出现）",
          env.presses[:2] == ["escape", "f4"], env.presses)
    check("没有重复开关菜单", env.presses.count("escape") == 2, env.presses)

    # ② 菜单关掉后 HUD 读不出来：不必凑 HUD 双帧，直接按 F4
    env = MenuEnv()
    env.state = "menu"
    env.menu_closes_to = "main_unreadable"
    ok, msg = bps.run(env)
    check("关菜单后 HUD 读不出 → 仍当主世界继续", ok is True, msg)
    check("只按了一下关菜单", env.presses[:2] == ["escape", "f4"], env.presses)

    # ③ 第一下关菜单被吞：连扫后仍在菜单里 → 补按
    env = MenuEnv()
    env.state = "menu"
    env.menu_close_swallow = 1
    ok, msg = bps.run(env)
    check("关菜单被吞 → 补按后继续", ok is True, msg)
    check("关菜单按了两下", env.presses[:3] == ["escape", "escape", "f4"], env.presses)

    # ④ 菜单关不掉：按满即停，如实失败并取证
    env = MenuEnv()
    env.state = "menu"
    env.menu_closes_to = "menu"
    ok, msg = bps.run(env)
    check("菜单关不掉 → 失败", ok is False, msg)
    check("说明系统菜单关不掉", "系统菜单关不掉" in msg, msg)
    check("只按了 ESC_ATTEMPTS 次、没按 F4",
          env.presses == ["escape"] * bp.ESC_ATTEMPTS, env.presses)
    check("取证步骤 = 前置检查", env.records and env.records[0]["step"] == "前置检查", env.records)

    # ⑤ 回主世界途中落在系统菜单上（退页 + 多按的那一下）：关掉即回
    env = MenuEnv()
    env.esc_leads_to = "menu"
    ok, msg = bps.run(env)
    check("回主世界途中开出菜单 → 关掉即回", ok is True, msg)
    check("F4 + 退页 ESC + 关菜单 ESC", env.presses == ["f4", "escape", "escape"], env.presses)

    # ⑥ 判页：真实菜单帧（等级行整行读出）不再被判成主世界
    check("菜单帧（整行等级行）→ PAGE_ESC_MENU", bp.detect_page(launcher_items(MENU_WHOLE)) == (bp.PAGE_ESC_MENU, ""))
    check("_start_verdict：菜单 → menu", bp._start_verdict(bp.PAGE_ESC_MENU, "") == "menu")
    check("页面标签登记", bp.PAGE_LABELS[bp.PAGE_ESC_MENU] == "主界面菜单（系统菜单）")


# ── 5. 真机帧互斥矩阵（显式开关）────────────────────────────────────────────────

MENU_FRAMES = (
    "ref_nshm_esc_menu_20261215.png",
    "ref_nshm_esc_menu_20261220.png",
    "20261220_183036_NSHM_DAILY_打开青崖书.jpg",
    "20261220_183047_NSHM_BATTLE_PASS_前置检查.jpg",
    "20261220_183056_NSHM_LIKE_BACK_定位主世界.jpg",
)
MAIN_FRAMES = ("ref_nshm_main_world_20261215.png", "ref_nshm_battlepass_main_20261212.png")


def test_real_frames():
    print("[11] 真机帧互斥矩阵（GAMEAUTO_NSHM_REAL_FRAMES=1）")
    if os.environ.get("GAMEAUTO_NSHM_REAL_FRAMES") != "1":
        print("  SKIP 未设置 GAMEAUTO_NSHM_REAL_FRAMES=1")
        return
    import numpy as np
    from PIL import Image

    from game_auto.runtime import ocr_click_tester as oct

    engine = oct._get_onnxocr_engine(LOG)
    if engine is None:
        print("  SKIP onnxocr v6 引擎不可用")
        return
    art = PROJECT_ROOT / "data" / "artifacts"
    files = sorted(art.glob("ref_nshm_*.png"))
    files += [f for f in sorted((art / "flow_failures").glob("20261220_1830*.jpg"))
              if not f.name.endswith("_ocr.jpg")]
    files = [f for f in files if f.is_file()]
    must = [art / n for n in ("ref_nshm_esc_menu_20261215.png", "ref_nshm_main_world_20261215.png")]
    if not files or any(not f.is_file() for f in must):
        print(f"  SKIP 参考帧缺失: {[f.name for f in must if not f.is_file()]}")
        return

    def frame_rows(path):
        image = Image.open(path).convert("RGB")
        result, _ = engine(np.asarray(image))
        rows = []
        for box_poly, text, conf in result:
            xs = [p[0] for p in box_poly]
            ys = [p[1] for p in box_poly]
            rows.append({
                "text": text, "confidence": float(conf),
                "box": (min(xs), min(ys), max(xs), max(ys)),
                "center": ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2),
            })
        return rows

    seen_menu = seen_main = 0
    for path in files:
        rows = frame_rows(path)
        is_main = ny._is_main_world(rows)
        is_menu = ny._is_esc_menu_page(rows)
        page = bp.detect_page(nl.items_from_results(rows, 0, 0))[0]
        if path.name in MENU_FRAMES:
            seen_menu += 1
            check(f"{path.name}：系统菜单", is_menu and not is_main and page == bp.PAGE_ESC_MENU,
                  (is_menu, is_main, page))
        elif path.name in MAIN_FRAMES:
            seen_main += 1
            check(f"{path.name}：主世界", is_main and not is_menu and page == bp.PAGE_MAIN,
                  (is_main, is_menu, page))
        else:
            check(f"{path.name}：既不是主世界也不是菜单", not is_main and not is_menu,
                  (is_main, is_menu, [r["text"] for r in rows if "级" in r["text"]][:4]))
    check("菜单帧至少回放到 12-15 那张", seen_menu >= 1, seen_menu)
    check("主世界帧两张都回放到", seen_main == len(MAIN_FRAMES), seen_main)


def main():
    test_level_line_forms()
    test_menu_predicate()
    test_main_world_excludes_menu()
    test_recover_timeline()
    test_recover_no_blind_escape()
    test_recover_fuses()
    test_recover_subpages()
    test_recover_reward_popup_20261222()
    test_recover_stop()
    test_like_back_wiring()
    test_battle_pass_menu()
    test_real_frames()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
