# -*- coding: utf-8 -*-
"""逆水寒手游「副本里打不开青崖书 → 先退出副本」回归（2026-12-21 事故 #95x）。

事故（`flow_failures/20261221_134237_NSHM_DAILY_打开青崖书_ocr.jpg`）：
一条龙登录接管后控制器判「已进入主世界（HUD 锚点连续命中）」，可角色其实停在
**「菠萝农场」副本**里——副本场景的 HUD（`跳跃空格` / `冲刺左Shift` / 底部等级行）
与大世界**同形**，`_is_main_world` 必然放行；但青崖书在这个场景里打不开（同帧
F4 战令打得开、F1 一个响都不给）。于是 `_open_qingyashu` 两次 20s 白等 40s，
整块日课判红：五卡、100 进度、周活跃全丢。

用户口径（2026-12-21）：「看到右上角地图那里有一个退出没？点那里能离开。这不是
大世界，这是一个副本里」。

修法（`nshm_youli._open_qingyashu`）：**老路径先走完**——两次 F1 都打不开、画面
又始终是主世界 HUD，才按「人在副本里」处理：点右上角小地图旁那枚「⇥」（退出，
实测比例 0.8260/0.2009）→ 等回到主世界（`SUBSCENE_EXIT_SETTLE_SEC`）→ 补一次 F1。
退出点击**不插在两次 F1 之间**：大世界那条「F1 被吞 → 重按一次」的既有路径必须
一字不变，右上角那枚图标在大世界里点下去是什么没有实机依据（见本套件 [J]）。

桩里的帧按 2026-12-21 取证帧的**真实 OCR 输出**转写：界面标签（副本内追踪、HUD
键位提示、退出确认框）照实，昵称与聊天一律换成编造值；纯函数/编排测试不打真机。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_subscene_exit_20261221.py
"""

import logging
import os
import sys
from pathlib import Path

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from game_auto.runtime import nshm_youli as ny  # noqa: E402

FAILURES = []
LOG = logging.getLogger("nshm_subscene_exit_test")
LOG.setLevel(logging.CRITICAL)
HWND = 1
RECT = (0, 0, 1920, 1080)


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


# ── 帧（nshm_youli._ocr 形态：text / confidence / center，屏幕坐标）────────────


def row(text, cx, cy, conf=1.0):
    return {
        "text": text, "confidence": conf,
        "box": (int(cx - 30), int(cy - 10), int(cx + 30), int(cy + 10)),
        "center": (int(cx), int(cy)),
    }


def frame(*rows):
    return [row(*r) for r in rows]


# 2026-12-21 13:42:37 取证帧的形态：角色在「菠萝农场」副本里。
# 左侧任务追踪、底部 HUD 键位提示都在——这正是它被当成大世界的原因。
# 注意等级行 OCR 只读到「99(28)」（丢了「级」，`is_main_level_line` 不认），
# 所以那一轮的主世界判定完全靠 跳跃 / 冲刺 两个 HUD 锚点。
INSTANCE = frame(
    ("菠萝农场·种植入门", 200, 127, 1.00), ("成熟后使用造型喷雾定制外观", 250, 190, 1.00),
    ("我的农场1", 640, 190, 0.99), ("我的农场2", 900, 190, 0.99),
    ("当前", 1290, 88, 1.00), ("17:23后", 1330, 120, 1.00),
    ("点击前往", 900, 700, 1.00), ("跳跃空格", 1856, 888, 1.00),
    ("冲刺左Shift", 1677, 1038, 1.00), ("99(28)", 1085, 994, 1.00),
    ("[测试角色]：今天风和日丽", 250, 917, 0.94),
)
# 大世界（HUD 锚点齐）
MAIN_HUD = frame(
    ("跳跃空格", 1856, 888), ("冲刺左Shift", 1677, 1038), ("上马", 1838, 724),
    ("99(28)级", 1085, 994), ("[测试角色]：今天风和日丽", 250, 917, 0.94),
)
QINGYASHU = frame(("青崖书", 400, 60), ("活力", 300, 150), ("推荐", 600, 300), ("日课点进度", 500, 900))
YOULI = frame(("游历", 100, 700), ("行囊设置", 1500, 1000), ("奖励领取", 1700, 1000), ("游历收益", 1800, 400))
UNKNOWN = frame(("某段日志窗口文字", 500, 500))
# 退出确认框：正文是长句、左边取消、右边确定（中文对话框的肯定按钮永远在右边）
DIALOG = frame(
    ("确定要离开当前场景吗？", 960, 500, 0.96),
    ("取消", 700, 640, 0.98), ("确定", 1230, 640, 0.99),
)


# ── OCR / 点击 / 按键桩 ──────────────────────────────────────────────────────


class Harness:
    """按序吐帧的 OCR 桩；记按键、记点击坐标；等待不打真实时间。

    帧用完后重复最后一帧（`_wait_page` 可能多扫几帧，不该因为队列见底就跳变）。
    `_wait_page` 被替换成「取下一帧 + 立即判谓词」：本套件测的是**编排**（按几次键、
    点哪儿、什么时候退出），不是轮询时钟——真轮询在 `_wait_page` 自己的用例里。
    """

    def __init__(self, frames, click_ok=True):
        self.frames = list(frames)
        self.index = 0
        self.keys = []
        self.clicks = []
        self.exit_point = ny.EXIT_SUBSCENE_POINT_FRAC
        self._click_ok = click_ok
        self._orig = None

    # — 桩 —
    def _ocr(self, logger, hwnd):
        if not self.frames:
            return []
        fr = self.frames[min(self.index, len(self.frames) - 1)]
        self.index += 1
        return list(fr)

    def _wait_page(self, logger, hwnd, predicate, stop_check, timeout_sec):
        fr = self._ocr(logger, hwnd)
        return bool(predicate(fr)), fr

    def _press_key(self, logger, key):
        self.keys.append(key)
        return True

    def _press_escape(self, logger):
        self.keys.append("escape")

    def _click_frac(self, logger, rect, frac):
        self.clicks.append((round(float(frac[0]), 4), round(float(frac[1]), 4)))
        return self._click_ok

    def _click_screen(self, logger, center):
        self.clicks.append((int(center[0]), int(center[1])))
        return True

    def _sleep(self, seconds, stop_check=None):
        return not (stop_check and stop_check())

    def patch(self):
        self._orig = (
            ny._ocr, ny._wait_page, ny._press_key, ny._press_escape,
            ny._click_frac, ny._click_screen, ny._sleep,
        )
        (ny._ocr, ny._wait_page, ny._press_key, ny._press_escape,
         ny._click_frac, ny._click_screen, ny._sleep) = (
            self._ocr, self._wait_page, self._press_key, self._press_escape,
            self._click_frac, self._click_screen, self._sleep,
        )
        return self

    def unpatch(self):
        (ny._ocr, ny._wait_page, ny._press_key, ny._press_escape,
         ny._click_frac, ny._click_screen, ny._sleep) = self._orig

    # — 便捷视图 —
    @property
    def f1_presses(self):
        return self.keys.count("f1")

    def frac_clicks(self):
        return [c for c in self.clicks if isinstance(c[0], float)]


def run(frames, fn, click_ok=True):
    h = Harness(frames, click_ok=click_ok).patch()
    try:
        return fn(h), h
    finally:
        h.unpatch()


def open_board(h, step=None):
    return ny._open_qingyashu(LOG, HWND, dict(step or {}), None, RECT)


# ── 1. 判据：副本帧为什么会被当成主世界（事故土壤）────────────────────────────


def test_instance_looks_like_main_world():
    print("[1] 副本帧判定：HUD 同形 → 老判据必然放行（这就是事故根因）")
    check("副本帧 → `_is_main_world` 为真（跳跃/冲刺 两个锚点够）",
          ny._is_main_world(INSTANCE) is True)
    check("副本帧 → 不是青崖书页", not ny._is_qingyashu_page(INSTANCE))
    check("副本帧 → 不是游历页", not ny._is_youli_page(INSTANCE))
    check("副本帧 → 不是系统菜单（所以不会被 ESC 归位兜住）",
          not ny._is_esc_menu_page(INSTANCE))
    check("大世界帧 → 主世界", ny._is_main_world(MAIN_HUD) is True)
    check("青崖书帧 → 主世界判据不认（页判据互斥）", not ny._is_main_world(QINGYASHU))
    check("未知页 → 主世界判据不认", not ny._is_main_world(UNKNOWN))


# ── 2. 退出确认框（纯函数）───────────────────────────────────────────────────


def test_confirm_item():
    print("[2] 退出确认框：只认右半边的短按钮，长句正文与「取消」都不点")
    item = ny._subscene_confirm_item(DIALOG, RECT)
    check("取到「确定」而不是「取消」", item is not None and item["text"] == "确定", item)
    check("正文长句不会被当按钮",
          ny._subscene_confirm_item(frame(("确定要离开当前场景吗？", 960, 640, 0.99)), RECT) is None)
    check("只有「取消」时什么都不点",
          ny._subscene_confirm_item(frame(("取消", 1230, 640)), RECT) is None)
    check("「确定离开」这种 4 字按钮认",
          ny._subscene_confirm_item(frame(("确定离开", 1230, 640)), RECT) is not None)
    # 两个都像按钮时取最右（肯定按钮在右边）
    both = frame(("确认", 700, 640), ("确定", 1230, 640))
    item = ny._subscene_confirm_item(both, RECT)
    check("多个候选取最右", item is not None and item["text"] == "确定", item)
    # 区域外（比如左上角标题里的「确认」）不算
    check("区域外不认",
          ny._subscene_confirm_item(frame(("确定", 200, 60)), RECT) is None)


def test_exit_point_override():
    print("[3] 退出点位：步骤里可覆盖，非法值回落实测默认")
    check("默认点 = 实测比例", ny._subscene_exit_point({}) == ny.EXIT_SUBSCENE_POINT_FRAC,
          ny._subscene_exit_point({}))
    check("步骤覆盖生效", ny._subscene_exit_point({"subscene_exit_point_frac": [0.5, 0.6]}) == (0.5, 0.6))
    check("非法覆盖回落默认",
          ny._subscene_exit_point({"subscene_exit_point_frac": ["x"]}) == ny.EXIT_SUBSCENE_POINT_FRAC)
    check("默认值就是取证帧实测的 0.8260/0.2009",
          (round(ny.EXIT_SUBSCENE_POINT_FRAC[0], 4), round(ny.EXIT_SUBSCENE_POINT_FRAC[1], 4))
          == (0.8260, 0.2009), ny.EXIT_SUBSCENE_POINT_FRAC)


# ── 4. 事故时间线回放（编排）─────────────────────────────────────────────────


def test_today_timeline():
    print("[4] 今天 13:42 的时间线：副本里两次 F1 打不开 → 点退出 → 回到主世界 → F1 成功")
    frames = [INSTANCE, INSTANCE, INSTANCE, MAIN_HUD, MAIN_HUD, QINGYASHU]
    (ok, detail, _res), h = run(frames, open_board)
    check("最终打开青崖书", ok is True, (ok, detail))
    check("说明点明是退出副本之后打开的", "退出副本后" in detail, detail)
    check("F1 一共按 3 次（2 次老路径 + 1 次退出后补按）", h.f1_presses == 3, h.keys)
    fracs = h.frac_clicks()
    check("退出点只点了一次", len(fracs) == 1, h.clicks)
    check("点的是右上角小地图旁那枚退出（0.8260/0.2009）",
          bool(fracs) and fracs[0][0] == 0.826 and fracs[0][1] == 0.2009, fracs)

    # 退出后弹「确定要离开当前场景吗？」：确定要点、取消绝不能点
    frames = [INSTANCE, INSTANCE, INSTANCE, DIALOG, MAIN_HUD, MAIN_HUD, QINGYASHU]
    (ok, detail, _res), h = run(frames, open_board)
    check("带确认框也照样打开青崖书", ok is True, (ok, detail))
    check("确认框点了「确定」@(1230,640)",
          (1230, 640) in h.clicks, h.clicks)
    check("确认框没有点「取消」@(700,640)",
          (700, 640) not in h.clicks, h.clicks)


def test_exit_but_still_instance():
    print("[5] 退出点了但画面没变：不补按第三次 F1，如实收口（守 12-14「不许连按」铁律）")
    frames = [INSTANCE, INSTANCE, INSTANCE, INSTANCE, INSTANCE]
    (ok, detail, _res), h = run(frames, open_board)
    check("判失败", ok is False, (ok, detail))
    check("说明写明点了退出、但画面没有变化",
          "已点右上角「退出」" in detail and "画面没有变化" in detail, detail)
    check("退出只点一次，不反复戳", len(h.frac_clicks()) == 1, h.clicks)
    check("画面没换场景就不补按 F1（一共只按 2 次）", h.f1_presses == 2, h.keys)

    # 「点下去了」≠「人出来了」：副本帧与大世界帧在 HUD 上同形，只能看这一屏的字变没变
    check("`_scene_changed` 认得出「同一屏」",
          ny._scene_changed(INSTANCE, INSTANCE) is False)
    check("`_scene_changed` 认得出「换了场景」",
          ny._scene_changed(INSTANCE, MAIN_HUD) is True)
    check("`_scene_changed` 两帧都读不到字时不乱判",
          ny._scene_changed([], []) is False)


def test_exit_click_blocked():
    print("[6] 前台归属闸拒绝点击：如实失败，说明里带闸门原因")
    frames = [INSTANCE, INSTANCE, INSTANCE, INSTANCE]
    (ok, detail, _res), h = run(frames, open_board, click_ok=False)
    check("判失败", ok is False, (ok, detail))
    check("说明含前台归属闸", "前台归属闸" in detail, detail)
    check("没有补按第 3 次 F1", h.f1_presses == 2, h.keys)


def test_wait_page_settle_timeout():
    print("[7] 退出后一直停在加载/未知页：不硬按 F1，如实失败")
    frames = [INSTANCE, INSTANCE, INSTANCE, UNKNOWN, UNKNOWN, UNKNOWN]
    (ok, detail, _res), h = run(frames, open_board)
    check("判失败", ok is False, (ok, detail))
    check("说明含退出后没回到主世界", "没回到主世界" in detail, detail)
    check("没有在未知页上乱按 F1", h.f1_presses == 2, h.keys)


# ── 8. 既有路径回归（老行为一字不变）─────────────────────────────────────────


def test_main_world_path_unchanged():
    print("[8] 大世界老路径：一次 F1 就开、F1 被吞重按一次——都不碰退出图标")
    (ok, detail, _res), h = run([MAIN_HUD, QINGYASHU], open_board)
    check("主世界一次 F1 打开青崖书", ok is True and detail == "青崖书已打开", (ok, detail))
    check("只按了 1 次 F1", h.f1_presses == 1, h.keys)
    check("没有点任何比例坐标", h.frac_clicks() == [], h.clicks)

    (ok, detail, _res), h = run([MAIN_HUD, MAIN_HUD, QINGYASHU], open_board)
    check("F1 被吞一次 → 重按自愈", ok is True and h.f1_presses == 2, (ok, detail, h.keys))
    check("自愈路径不点退出图标（右上角那枚在大世界是什么没实机依据）",
          h.frac_clicks() == [], h.clicks)

    # 12-14 #808：F1 把刚退回来的看板关了 → 第二下重开
    (ok, _detail, _res), h = run([MAIN_HUD, MAIN_HUD, QINGYASHU], open_board)
    check("#808 形态：第二下重开成功、不点退出", ok is True and h.frac_clicks() == [], h.clicks)

    # 已经在看板上：一个键都不按
    (ok, detail, _res), h = run([QINGYASHU], open_board)
    check("已在看板：直接放行、零按键", ok is True and h.keys == [], (ok, detail, h.keys))
    (ok, detail, _res), h = run([YOULI], open_board)
    check("已在游历页：直接放行", ok is True and "游历页" in detail, (ok, detail))


def test_unknown_page_no_exit():
    print("[9] 判不出主世界时**不点**退出图标（NX 页/过渡帧不是副本证据）")
    (ok, detail, _res), h = run([UNKNOWN, UNKNOWN, UNKNOWN], open_board)
    check("判失败", ok is False, (ok, detail))
    check("没有点退出图标", h.frac_clicks() == [], h.clicks)
    check("只按了一次 F1（非主世界不连按）", h.f1_presses == 1, h.keys)
    check("说明是老口径那句", "未见到青崖书" in detail, detail)


def test_entry_point_mode():
    print("[10] 走 HUD 入口图标（qingyashu_entry_point_frac）时退出逻辑同样生效")
    step = {"qingyashu_entry_point_frac": [0.912, 0.031]}
    frames = [INSTANCE, INSTANCE, INSTANCE, MAIN_HUD, MAIN_HUD, QINGYASHU]
    (ok, detail, _res), h = run(frames, lambda hh: open_board(hh, step))
    check("最终打开青崖书", ok is True, (ok, detail))
    check("一次 F1 都没按（走的是点图标）", h.f1_presses == 0, h.keys)
    fracs = h.frac_clicks()
    check("点过入口图标三次（两次老路径 + 退出后补按）+ 退出一次", len(fracs) == 4, fracs)
    check("退出点位夹在第二次与补按之间", fracs[2] == (0.826, 0.2009), fracs)


def main():
    test_instance_looks_like_main_world()
    test_confirm_item()
    test_exit_point_override()
    test_today_timeline()
    test_exit_but_still_instance()
    test_exit_click_blocked()
    test_wait_page_settle_timeout()
    test_main_world_path_unchanged()
    test_unknown_page_no_exit()
    test_entry_point_mode()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项：")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
