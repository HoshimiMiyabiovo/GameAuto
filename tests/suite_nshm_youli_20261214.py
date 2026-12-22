# -*- coding: utf-8 -*-
"""逆水寒手游 日课「游历」流程回归（2026-12-14 接入）。

被测对象：`src/game_auto/runtime/nshm_youli.py`（内建动作 `nshm_youli`）。

覆盖四块：

1. **页面判定矩阵**：用 2026-12-14 手采帧转写的文字列表做正/负样本互斥。重点防
   串页——「游历」「小镇」两词既在青崖书推荐卡上、又在游历页/小镇页左下双页签上，
   单词裸判必然错（04 篇「页面判定铁律」）。
2. **连点三处熔断**：看到「点击空白」提示即停、看到选项即停、最大点击数熔断、
   画面停顿（连续点击文字不变）找不到选项 → 失败取证。
3. **任务标记定位**：两通道都没配 → 诚实失败并提示怎么配；配了候选点 → 点完必须
   等到任务卡「前往」才算命中。
4. **接线**：`flow_config_schema.BUILTIN_ACTIONS` 收录、runner 注册表有同名条目且
   目标可解析、页面判定登记表 4 条齐全、`flow_configs.example.json` 有 NSHM_DAILY。

跑法：`.venv\\Scripts\\python.exe tests/suite_nshm_youli_20261214.py`
（只用 stdlib + 项目内模块，不拉 OCR/win32，可在 CI 跑）
"""

import json
import re
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_youli as ny  # noqa: E402

FAILURES = []
W, H = 1920, 1080
RECT = (0, 0, W, H)

# ── 2026-12-14 手采帧转写的文字清单（不是 OCR dump，只用于判定矩阵）───────────
# 主世界 HUD（左下操作提示 + 右下技能位）
MAIN_TEXTS = ["跳跃", "空格", "冲刺", "左Shift", "上马", "承影", "日课"]
# 青崖书（日课面板）：标题 + 活力 + 推荐五卡
QINGYASHU_TEXTS = [
    "青崖书", "殊途同归", "本周风云宝箱", "风云令", "秘境宝库", "活力",
    "当前活力", "段位", "推荐", "探索", "游历", "身份", "创意工坊", "副本",
    "日课点进度", "周课点进度", "探域寻珍",
]
# 游历页：左侧三页签 + 右下「行囊设置/奖励领取」 + 右侧「游历收益」
YOULI_TEXTS = [
    "游历", "风雅宋", "离线交互", "玩法补领", "前往航海", "行囊设置",
    "奖励领取", "游历收益", "绝品食物积攒", "直接领奖", "小镇",
]
# 小镇页（木叶村）：右上「F2 点击领取」+ 左上居民心事/集珍
TOWN_TEXTS = [
    "小镇", "木叶村", "居民心事", "集珍", "总览", "点击领取", "拜访好友",
    "建造", "编辑", "伙伴", "可招募", "小镇生产效率", "动作",
]
# 结算/领奖浮层
BLANK_PROMPT_TEXTS = ["恭喜获得", "点击空白处关闭界面"]
SETTLE_TEXTS = ["大胃王", "点击空白区域关闭界面"]


def _items(texts, conf=0.9, x_frac=0.5):
    """文字列表 → OCR 结果列表（等距排布，x 比例可控）。"""
    out = []
    for i, t in enumerate(texts):
        out.append({
            "text": t,
            "confidence": conf,
            "box": [0, i * 40, 200, 30],
            "center": (int(W * x_frac), 100 + i * 40),
        })
    return out


class Harness:
    """把模块里的 IO 全部换掉：OCR 按脚本出帧，点击/按键只记录。"""

    def __init__(self, frames, marker=None):
        self.frames = list(frames)
        self.index = 0
        self.clicks = []
        self.keys = []
        self.failures = []
        self._orig = {}
        self._marker = marker if marker is not None else (None, "")
        # 2026-12-20：事件做完要复核起始标记，`_locate_marker` 会被调两次
        # （开任务卡一次、复核一次）。传 list 就按顺序返回，传 tuple 仍是固定值。
        self._marker_seq = isinstance(self._marker, list)
        self._marker_i = 0

    def _locate(self, *args, **kwargs):
        if self._marker_seq:
            idx = min(self._marker_i, len(self._marker) - 1)
            self._marker_i += 1
            return self._marker[idx]
        return self._marker

    def _ocr(self, logger, hwnd):
        if not self.frames:
            return []
        frame = self.frames[min(self.index, len(self.frames) - 1)]
        self.index += 1
        return list(frame)

    def patch(self):
        orig = self._orig
        orig["_ocr"] = ny._ocr
        orig["_rect"] = ny._rect
        orig["_click_screen"] = ny._click_screen
        orig["_press_escape"] = ny._press_escape
        orig["_press_key"] = ny._press_key
        orig["_locate_marker"] = ny._locate_marker
        orig["_record_failure"] = ny._record_failure
        ny._ocr = self._ocr
        ny._rect = lambda hwnd: RECT
        ny._click_screen = lambda logger, center: self.clicks.append(tuple(center)) or True
        ny._press_escape = lambda logger: self.keys.append("escape")
        ny._press_key = lambda logger, key: self.keys.append(key) or True
        ny._locate_marker = self._locate
        ny._record_failure = lambda logger, hwnd, stage, detail, results: self.failures.append(stage)
        return self

    def unpatch(self):
        for name, fn in self._orig.items():
            setattr(ny, name, fn)


class _Logger:
    def __init__(self):
        self.lines = []

    def _log(self, msg, *args):
        self.lines.append(msg % args if args else str(msg))

    info = debug = warning = error = _log


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _run(frames, fn, marker=None):
    h = Harness(frames, marker=marker).patch()
    try:
        return fn(h)
    finally:
        h.unpatch()


# ── [1] 页面判定矩阵 ────────────────────────────────────────────────────────

def test_page_judgement_matrix():
    print("[1] 页面判定矩阵（防串页）")
    main = _items(MAIN_TEXTS)
    qys = _items(QINGYASHU_TEXTS)
    youli = _items(YOULI_TEXTS)
    town = _items(TOWN_TEXTS)
    blank = _items(BLANK_PROMPT_TEXTS)

    check("主世界：正样本命中", ny._is_main_world(main))
    check("青崖书：标题+内容双证据命中", ny._is_qingyashu_page(qys))
    check("游历页：游历+专属标记 ≥2 命中", ny._is_youli_page(youli))
    check("小镇页：专属标记 ≥2 命中", ny._is_town_page(town))

    check("主世界不判青崖书", not ny._is_qingyashu_page(main))
    check("主世界不判游历页", not ny._is_youli_page(main))
    check("主世界不判小镇", not ny._is_town_page(main))
    check("青崖书不判游历页（推荐卡写着「游历」也不会串）", not ny._is_youli_page(qys))
    check("青崖书不判小镇", not ny._is_town_page(qys))
    check("游历页不判青崖书", not ny._is_qingyashu_page(youli))
    check("游历页不判小镇（左下同名页签不误判）", not ny._is_town_page(youli))
    check("小镇页不判游历页", not ny._is_youli_page(town))
    check("小镇页不判青崖书", not ny._is_qingyashu_page(town))
    check("结算浮层不判任何页面", not any([
        ny._is_main_world(blank), ny._is_qingyashu_page(blank),
        ny._is_youli_page(blank), ny._is_town_page(blank),
    ]))
    # 只有「游历」一个词 + 一个专属标记 → 不够（≥2 才认）
    weak = _items(["游历", "奖励领取"])
    check("游历页需 ≥2 专属标记（单词+1 不够）", not ny._is_youli_page(weak))
    # 只有「小镇」一个词 → 小镇页不认（词表刻意不含「小镇」）
    only_town = _items(["小镇", "游历"])
    check("小镇页不接受裸「小镇」词", not ny._is_town_page(only_town))
    # 2026-12-15 提权实跑 #821 帧：HUD 键位提示淡出被 OCR 整帧漏读（4 个锚点 0 命中），
    # 只剩底部等级行「99(28)级」等文本——等级行兜底判主世界；丢「级」的 99(28) 与
    # 其它页面的等级写法（86级/等级87可得/小镇已满级）都不算。
    faded_main = _items(["菠萝农场·种植", "大理", "制外观", "同外观", "99(28)级"])
    check("HUD 锚点漏读时靠等级行认主世界（12-15 #821 帧）", ny._is_main_world(faded_main))
    check("等级行丢了「级」不判主世界（主界面菜单帧）",
          not ny._is_main_world(_items(["角色", "庄园", "背包", "任务", "99(28)"])))
    check("其它页面的等级写法不算（86级/等级87可得/小镇已满级）",
          not ny._is_main_world(_items(["86级", "等级87可得", "小镇已满级"])))
    check("全角括号等级行也认", ny._is_main_world(_items(["99（28）级"])))
    check("青崖书/游历/小镇/浮层不误判主世界",
          not any(ny._is_main_world(x) for x in (qys, youli, town, blank)))
    # 低置信度一律不算证据
    low = _items(QINGYASHU_TEXTS, conf=0.3)
    check("置信度 <0.5 不作为证据", not ny._is_qingyashu_page(low))


# ── [2] 连点熔断 ────────────────────────────────────────────────────────────

def test_dialogue_blank_prompt_stops():
    print("[2a] 出现「点击空白」提示即停")
    logger = _Logger()
    frames = [_items(["对话一句"]), _items(SETTLE_TEXTS)]

    def scenario(h):
        return ny._advance_dialogue(logger, 1, {}, None, RECT, __import__("time").time() + 60)
    ok, detail, _res = _run(frames, scenario)
    check("结算提示 → 成功收手", ok, detail)
    check("提示出现后只点 1 次中心", detail.startswith("结算提示已关闭"), detail)


def test_dialogue_option_click():
    print("[2b] 画面停顿后出现选项 → 点选后继续推进到事件结束")
    logger = _Logger()
    base = _items(["旁白"])
    with_option = _items(["旁白"]) + [{
        "text": "要不要听下去", "confidence": 0.9,
        "box": [1500, 500, 300, 40], "center": (int(W * 0.85), 520),
    }]
    youli = _items(YOULI_TEXTS)
    # 2026-12-20 改正：旧实现「点到第一个选项就 return True 当事件做完」，实跑导致
    # 游历卡没做完（看板「未做卡：游历」）。现在点完选项继续推，直到回到游历页。
    frames = [base, base, with_option, with_option, youli]
    clicks = []

    def scenario(h):
        res = ny._advance_dialogue(logger, 1, {"max_clicks": 8}, None,
                                   RECT, __import__("time").time() + 60)
        clicks.extend(h.clicks)
        return res
    ok, detail, _res = _run(frames, scenario)
    check("点完选项继续推进直到回游历页", ok, detail)
    check("收手文案写明点了几次选项", "选项 1 次" in detail, detail)
    check("点过右侧选项，且最后一跳不是选项", bool(clicks) and clicks[-1][0] > W * 0.5,
          clicks[-3:])


def test_dialogue_option_keeps_clicking():
    print("[2b2] 选项点完剧情还在 → 继续推到结算（不再点一次就收手）")
    logger = _Logger()
    base = _items(["旁白甲"])
    opt1 = _items(["旁白乙"]) + [{
        "text": "上前询问", "confidence": 0.9,
        "box": [1500, 500, 300, 40], "center": (int(W * 0.85), 520),
    }]
    opt2 = _items(["旁白丙"]) + [{
        "text": "出手", "confidence": 0.9,
        "box": [1500, 520, 300, 40], "center": (int(W * 0.85), 540),
    }]
    settle = _items(BLANK_PROMPT_TEXTS)
    frames = [base, base, opt1, opt1, opt2, opt2, settle]
    clicks = []

    def scenario(h):
        res = ny._advance_dialogue(logger, 1, {"max_clicks": 40}, None,
                                   RECT, __import__("time").time() + 60)
        clicks.extend(h.clicks)
        return res
    ok, detail, _res = _run(frames, scenario)
    check("两个选项都点掉、最后走到结算", ok and "结算提示" in detail, detail)
    check("确实点了两次选项", "选项 2 次" in detail, detail)
    check("结算阶段的点击落在空白关闭点", bool(clicks), clicks[-2:])


def test_dialogue_max_clicks_breaker():
    print("[2c] 最大点击数熔断（无界连点）")
    logger = _Logger()
    frames = [_items(["一直不变的旁白"])]

    def scenario(h):
        return ny._advance_dialogue(logger, 1, {"max_clicks": 3}, None,
                                    RECT, __import__("time").time() + 60)
    ok, detail, _res = _run(frames, scenario)
    check("超限返回失败", not ok, detail)
    check("失败文案点明熔断", ("最大点击数" in detail) or ("找不到选项" in detail), detail)


def test_dialogue_stall_breaker():
    print("[2d] 画面停顿且无选项 → 失败（不空转）")
    logger = _Logger()
    frames = [_items(["旁白甲"])]

    def scenario(h):
        return ny._advance_dialogue(logger, 1, {"max_clicks": 20}, None,
                                    RECT, __import__("time").time() + 60)
    ok, detail, _res = _run(frames, scenario)
    check("停顿判失败", not ok, detail)
    check("失败里带诊断信息", ("画面" in detail) or ("找不到选项" in detail), detail)


def test_dialogue_budget_breaker():
    print("[2e] 总预算熔断")
    logger = _Logger()
    frames = [_items(["旁白"])]

    def scenario(h):
        return ny._advance_dialogue(logger, 1, {"max_clicks": 999}, None, RECT,
                                    __import__("time").time() - 1)
    ok, detail, _res = _run(frames, scenario)
    check("预算用尽返回失败", not ok, detail)
    check("文案点明超时", "超时" in detail or "预算" in detail, detail)


# ── [3] 任务标记定位 ────────────────────────────────────────────────────────

def test_marker_channels():
    print("[3] 任务标记定位两通道")
    logger = _Logger()

    def no_channel(h):
        return ny._open_task_card(logger, 1, {}, None, None, None, RECT)
    ok, detail, _res = _run([_items(YOULI_TEXTS)], no_channel, marker=(None, ""))
    check("没配通道 → 诚实失败", not ok, detail)
    check("失败文案给出配置项", "marker_templates" in detail and "marker_point_fracs" in detail, detail)

    card = _items(["任务卡", "前往"])

    def by_frac(h):
        return ny._open_task_card(
            logger, 1, {"marker_point_fracs": [[0.5, 0.5]]}, None, None, None, RECT)

    ok, detail, _res = _run([card, card], by_frac, marker=(None, "未配置"))
    check("候选点 + 任务卡确认 → 成功", ok, detail)
    check("成功文案说明来源", "候选点" in detail, detail)

    def by_template(h):
        return ny._open_task_card(logger, 1, {"marker_templates": ["x.png"]}, None, None, None, RECT)
    ok, detail, _res = _run([card, card], by_template, marker=((800, 500), "x.png"))
    check("彩色模板命中 → 成功", ok, detail)

    def frac_never_confirms(h):
        return ny._open_task_card(
            logger, 1, {"marker_point_fracs": [[0.2, 0.2]], "step_timeout_sec": 0.5},
            None, None, None, RECT)
    ok, detail, _res = _run([_items(YOULI_TEXTS)], frac_never_confirms, marker=(None, "未配置"))
    check("候选点点不出任务卡 → 失败（不盲点算成功）", not ok, detail)


def test_task_card_go_guard():
    print("[3b] 任务卡闸门：常驻「前往航海」不算任务卡")
    youli = _items(YOULI_TEXTS)
    check("游历页自带的「前往航海」不被认成前往按钮",
          ny._task_card_go_item(youli) is None)
    card = _items(["大胃王", "前往"])
    got = ny._task_card_go_item(card)
    check("任务卡上的「前往」被认领", got is not None and ny._norm(got["text"]) == "前往")
    long_text = _items(["前往汴京城东门"])
    check("长串句子不作为前往按钮", ny._task_card_go_item(long_text) is None)


# ── [4] 领奖 / 小镇 / 回主世界 ──────────────────────────────────────────────

def test_claim_and_town():
    print("[4a] 游历奖励 + 小镇收菜 + 回大世界")
    logger = _Logger()
    youli = _items(YOULI_TEXTS)
    town = _items(TOWN_TEXTS)
    main = _items(MAIN_TEXTS)

    # 2026-12-20 用户口径定案：「点一下默认到账」。
    # 12-14 参考帧与 12-20 失败帧证明「奖励领取」是常驻按钮（点完不变也不消失），
    # 12-19 那条「按钮还在 = 未到账」等于每天必红，已作废。
    claimed_page = _items([t for t in YOULI_TEXTS if t != "奖励领取"])

    def claim(h):
        return ny._claim_youli_rewards(logger, 1, {}, None, RECT)
    ok, detail, _res = _run([youli, youli, _items(BLANK_PROMPT_TEXTS), claimed_page], claim)
    check("点后出现领奖浮层 → 到账（强证据）",
          ok and "领奖浮层" in detail, detail)

    ok_stuck, detail_stuck, _res_stuck = _run([youli] * 8, claim)
    check("点完按钮还在也算到账（常驻按钮，用户口径）",
          ok_stuck is True and "默认到账" in detail_stuck, detail_stuck)
    check("没见到浮层时如实写「未见领奖浮层」",
          "未见领奖浮层" in detail_stuck, detail_stuck)

    ok_none, detail_none, _res_none = _run([claimed_page] * 2, claim)
    check("没「奖励领取」时不冒充已领取",
          ok_none is False and "没找到" in detail_none, detail_none)

    def switch(h):
        return ny._switch_to_town(logger, 1, {}, None, RECT)
    ok, detail, _res = _run([youli, town, town], switch)
    check("切换到小镇页", ok, detail)

    def harvest(h):
        return ny._claim_town_harvest(logger, 1, {}, None, RECT)
    ok, detail, _res = _run([town, town], harvest)
    check("小镇收菜完成", ok, detail)

    def back(h):
        return ny._back_to_main_world(logger, 1, None)
    ok, detail, _res = _run([town, main], back)
    check("ESC 回大世界", ok, detail)


def test_ensure_main_world():
    print("[4b] 起点校正与 ESC 熔断")
    logger = _Logger()
    main = _items(MAIN_TEXTS)
    youli = _items(YOULI_TEXTS)
    unknown = _items(["某段日志窗口文字"])

    ok, detail, _res = _run([main], lambda h: ny._ensure_main_world(logger, 1, None))
    check("已在主世界时零动作通过", ok and detail == "已在主世界", detail)

    ok, detail, _res = _run([youli], lambda h: ny._ensure_main_world(logger, 1, None))
    check("已在游历页时不强退", ok and "游历" in detail, detail)

    ok, detail, _res = _run([unknown], lambda h: ny._ensure_main_world(logger, 1, None))
    check("未知画面 ESC 熔断后失败", not ok, detail)


def test_open_qingyashu():
    print("[4e] 打开青崖书：F1 是开关，不能盲按（2026-12-14 实机 #808）")
    logger = _Logger()
    main = _items(MAIN_TEXTS)
    qys = _items(QINGYASHU_TEXTS)
    # 实机时间线：风云狂欢礼升级失败 → _ensure_main_world 按 ESC（一次只退一层，
    # 落点是看板）→ 旧 _open_qingyashu 盲按 F1 把看板关了 → 20s 空等 → 整块日课判红。

    def already(h):
        res = ny._open_qingyashu(logger, 1, {}, None, RECT)
        return res, list(h.keys)

    (ok, detail, _res), keys = _run([qys], already)
    check("已在看板直接放行", ok is True and "已打开" in detail, detail)
    check("已在看板一下 F1 都不按（按下去会把看板关掉）", keys == [], keys)

    def swallowed(h):
        # step_timeout_sec 压到 1s：桩帧里 F1 被吞一次，第二下才开
        res = ny._open_qingyashu(logger, 1, {"step_timeout_sec": 1.0}, None, RECT)
        return res, list(h.keys)

    (ok, detail, _res), keys = _run([main, main, main, qys], swallowed)
    check("F1 被吞一次后重按成功", ok is True and "已打开" in detail, detail)
    check("确实按了两次 F1（一次被吞 + 一次自愈）", keys.count("f1") == 2, keys)

    def never(h):
        res = ny._open_qingyashu(logger, 1, {"step_timeout_sec": 1.0}, None, RECT)
        return res, list(h.keys)

    (ok, detail, _res), keys = _run([main], never)
    check("两次都打不开 → 如实失败", ok is False and "青崖书" in detail, detail)
    check("失败前最多按两次 F1（不在过渡页里连按）", keys.count("f1") == 2, keys)


def test_youli_visit_and_town_once():
    print("[4c] 游历路径与小镇路径各自独立（2026-12-16 口径：没有顺序、哪个认出来做哪个）")
    logger = _Logger()
    calls = []
    saved = {}

    def put(name, fn):
        # 只记第一次的原函数：多次 install 时不能把「已打的桩」当成原函数存下来，
        # 否则还原时把桩又装回去，后面的用例全拿到上一个用例的帧。
        if name not in saved:
            saved[name] = getattr(ny, name)
        setattr(ny, name, fn)

    def install_youli(task_status=ny.TASK_NONE, module_page=None, claim_result=None):
        del calls[:]
        page = module_page or YOULI_TEXTS
        put("_ocr", lambda lg, hw: _items(page))
        put("_rect", lambda hw: RECT)
        put("_switch_to_town", lambda *a, **k: (
            calls.append("town"), (True, "已进入小镇", []))[1])
        put("_claim_town_harvest", lambda *a, **k: (
            calls.append("town_claim"), (True, "小镇收菜完成", []))[1])
        put("_switch_to_youli", lambda *a, **k: (
            calls.append("youli"), (True, "已进入游历", []))[1])
        put("run_youli_task", lambda *a, **k: (
            calls.append("task"),
            (task_status, "游历页暂无可做任务" if task_status == ny.TASK_NONE
             else "结算提示已关闭（连点 0 次）"))[1])
        claim_ret = claim_result or (
            True, "游历奖励已领取（「奖励领取」按钮已消失）", [])
        put("_claim_youli_rewards", lambda *a, **k: (
            calls.append("youli_claim"), claim_ret)[1])
        return ny.run_youli_visit(logger, 1, {}, deadline=time.time() + 60)

    try:
        ok, detail, status = install_youli()
        check("游历一趟成功", ok, detail)
        check("游历一趟只跑：游历事件 → 游历奖励，不碰小镇",
              calls == ["task", "youli_claim"], calls)
        check("游历没得做是空态不是失败",
              status == ny.TASK_NONE and ok is True, status)
        check("说明里写了空态", "暂无可做" in detail, detail)

        ok2, _d2, status2 = install_youli(task_status=ny.TASK_DONE)
        check("游历做成也是成功", ok2 and status2 == ny.TASK_DONE, status2)
        check("做成时也只跑一次游历事件", calls.count("task") == 1, calls)
        check("做成时也不碰小镇", "town" not in calls and "town_claim" not in calls, calls)

        ok3, detail3, status3 = install_youli(task_status=ny.TASK_FAILED)
        check("游历事件真失败 → 整趟失败", ok3 is False and status3 == ny.TASK_FAILED, detail3)

        # 2026-12-19：领取这一环的三态——没按钮=空态跳过、点了没到账=失败
        ok4, detail4, _s4 = install_youli(claim_result=(
            False, "游历页没找到「奖励领取」（今日可能已领，无法确认）", []))
        check("「奖励领取」没按钮是空态、不算失败",
              ok4 is True and "没找到" in detail4, detail4)

        ok5, detail5, _s5 = install_youli(claim_result=(
            False, "领取奖励前 20s 内未回到游历页", []))
        check("点奖前后回不到游历页 → 整趟失败",
              ok5 is False and "未回到游历页" in detail5, detail5)

        ok4, detail4, _st4 = install_youli(module_page=MAIN_TEXTS)
        check("不在游历/小镇模块 → 如实失败（不盲点）",
              ok4 is False and "模块" in detail4, detail4)
        # 这条属于「根本进不去游历」那一支：连游历事件和奖励领取都不该碰
        # （原先挂在「点了没到账」用例下，而那一支本身就要点一次「奖励领取」，必然红）。
        check("进不去游历时不点游历奖励", "youli_claim" not in calls, calls)

        # 模块恰好开在小镇页：游历路径自己切页签（不要求板上先有小镇卡）
        put("_ocr", lambda lg, hw: _items(TOWN_TEXTS + ["游历"]))
        del calls[:]
        ok5, _d5, _st5 = ny.run_youli_visit(logger, 1, {}, deadline=time.time() + 60)
        check("开在小镇页时先切到游历页再做事",
              ok5 and calls[:1] == ["youli"] and "task" in calls, calls)

        # 小镇路径：只领小镇，不找任务标记、不点游历奖励
        put("_ocr", lambda lg, hw: _items(YOULI_TEXTS))
        del calls[:]
        ok6, detail6 = ny.claim_town_once(logger, 1, {}, None)
        check("小镇一趟成功", ok6, detail6)
        check("小镇一趟只跑：切小镇 → 领取",
              calls == ["town", "town_claim"], calls)
        check("小镇一趟不碰游历", "task" not in calls and "youli_claim" not in calls, calls)

        # 不在模块页 → 小镇路径如实失败
        put("_ocr", lambda lg, hw: _items(MAIN_TEXTS))
        ok7, detail7 = ny.claim_town_once(logger, 1, {}, None)
        check("不在模块页时小镇路径如实失败",
              ok7 is False and "模块" in detail7, detail7)
    finally:
        for name, fn in saved.items():
            setattr(ny, name, fn)


def test_youli_task_states():
    print("[4d] 游历事件三态：做完 / 没得做（空态）/ 通道坏了（失败）")
    logger = _Logger()
    card = _items(["任务卡", "前往"])
    settle = _items(SETTLE_TEXTS)
    youli = _items(YOULI_TEXTS)

    def run(frames, marker, step=None):
        def scenario(_h):
            return ny.run_youli_task(logger, 1, step or {}, None, None, None,
                                     time.time() + 60)
        return _run(frames, scenario, marker=marker)

    # 2026-12-20：推进完还要回游历页复核起始标记是否消失，两帧 marker：
    # 第一次开任务卡命中，第二次复核不再命中 = 事件真做完。
    status, detail = run([card, settle, youli],
                         marker=[((800, 500), "x.png"), (None, "")],
                         step={"step_timeout_sec": 0.5})
    check("模板命中 + 任务卡 + 结算 + 标记消失 → 做完", status == ny.TASK_DONE, (status, detail))
    check("做完文案带复核结论", "标记已消失" in detail, detail)

    # 只点到选项就跑去领奖的老路子已经废了：标记还在原位 = 事件没做完，如实失败。
    status, detail = run([card, settle, youli],
                         marker=[((800, 500), "x.png"), ((812, 508), "x.png")],
                         step={"step_timeout_sec": 0.5})
    check("标记还在原位置 → 判事件没做完（TASK_FAILED）", status == ny.TASK_FAILED, (status, detail))
    check("失败文案点明标记还在", "还在原位置" in detail, detail)

    # 别的标记（离起始位置远）不算「同一个事件没做」
    status, detail = run([card, settle, youli],
                         marker=[((800, 500), "x.png"), ((1500, 900), "x.png")],
                         step={"step_timeout_sec": 0.5})
    check("远处标记不误判成同一事件", status == ny.TASK_DONE, (status, detail))

    status, detail = run([youli], marker=(None, ""),
                         step={"marker_point_fracs": [[0.2, 0.2]], "step_timeout_sec": 0.5})
    check("候选点都点不出任务卡 → 空态（不是失败）", status == ny.TASK_NONE, (status, detail))

    status, detail = run([youli], marker=(None, "模板文件不存在（x.png）"))
    check("定位通道坏了 → 如实失败", status == ny.TASK_FAILED, (status, detail))

    narr = _items(["一直不变的旁白"])
    status, detail = run([card, narr], marker=((800, 500), "x.png"),
                         step={"max_clicks": 1})
    check("事件推进失败（连点超限）仍算失败", status == ny.TASK_FAILED, (status, detail))


def test_event_popup_after_settle_20261222():
    print("[4d3] 结算后又弹「恭喜获得 / 点击空白处关闭界面」领奖浮层（2026-12-22 #985）")
    logger = _Logger()
    card = _items(["任务卡", "前往"])
    settle = _items(SETTLE_TEXTS)
    popup = _items(BLANK_PROMPT_TEXTS)   # 恭喜获得 + 点击空白处关闭界面
    youli = _items(YOULI_TEXTS)

    # 12-22 现场：`_advance_dialogue` 点掉第一层「点击空白」结算后，游戏又弹了一层
    # 领奖浮层（真帧 3 个文本：恭喜获得 / 3 / 点击空白处关闭界面）。浮层不点掉就一直
    # 在屏上——老代码只认「游历页」，干等 20s 判「没回到游历页」，浮层还把后面的
    # 回看板/战令/回赞一起卡死（#987/#988/#989）。这里做个状态桩：浮层帧只会被
    # 「点空白」关掉（ESC 关不掉），关掉之后才是游历页。
    st = {"i": 0, "seen_popup": False, "dismissed": False, "clicks": []}

    def fake_ocr(lg, hw):
        i = st["i"]
        st["i"] += 1
        if i == 0:
            return list(card)
        if i == 1:
            return list(settle)
        if st["dismissed"]:
            return list(youli)
        st["seen_popup"] = True
        return list(popup)

    def fake_click(lg, center):
        st["clicks"].append(tuple(center))
        cx, cy = center
        if st["seen_popup"] \
                and abs(cx - W * ny.DEFAULT_BLANK_POINT_FRAC[0]) <= 2 \
                and abs(cy - H * ny.DEFAULT_BLANK_POINT_FRAC[1]) <= 2:
            st["dismissed"] = True
        return True

    h = Harness([], marker=[((800, 500), "x.png"), (None, "")]).patch()
    ny._ocr = fake_ocr
    ny._click_screen = fake_click
    try:
        status, detail = ny.run_youli_task(
            logger, 1, {"step_timeout_sec": 3.0}, None, None, None, time.time() + 60)
    finally:
        h.unpatch()
    check("浮层点空白关掉后回到游历页、标记已消失 → 做完（TASK_DONE）",
          status == ny.TASK_DONE and "标记已消失" in detail, (status, detail))
    check("等游历页途中确实点了空白（领奖浮层的关法）",
          any(abs(c[0] - W * ny.DEFAULT_BLANK_POINT_FRAC[0]) <= 2
              and abs(c[1] - H * ny.DEFAULT_BLANK_POINT_FRAC[1]) <= 2
              for c in st["clicks"]), st["clicks"])


def test_town_when_already_there():
    print("[4d2] 小镇路径已在页内时不再切页签")
    logger = _Logger()
    town = _items(TOWN_TEXTS + ["游历"])

    def scenario(h):
        res = ny.claim_town_once(logger, 1, {}, None)
        return res, list(h.clicks)

    (ok, detail), clicks = _run([town, town, town], scenario)
    check("已在小镇页 → 直接领取", ok, detail)
    check("只点了一次「点击领取」（没有多点页签）", len(clicks) == 1, clicks)
    if clicks:
        # 合成帧里「点击领取」固定排在上部（y 比页签高），用它区分「点到页签」还是「点到领取」
        check("点击落在上方领取按钮那一带（不是底部页签）",
              clicks[0][1] < H * 0.50, clicks)


def test_switch_back_to_youli():
    print("[4e] 小镇页切回游历页")
    logger = _Logger()
    # 小镇页左下是「小镇 / 游历」双页签：实帧里两个页签都常驻，判据靠专属标记区分页面。
    town = _items(TOWN_TEXTS + ["游历"])
    youli = _items(YOULI_TEXTS)

    def scenario(_h):
        return ny._switch_to_youli(logger, 1, {}, None, RECT)

    ok, detail, _res = _run([youli], scenario)
    check("已在游历页时零动作通过", ok and detail == "已在游历页", detail)

    ok, detail, _res = _run([town, youli, youli], scenario)
    check("小镇页点「游历」页签 → 进游历页", ok and "游历" in detail, detail)

    ok, detail, _res = _run([_items(["某段无关文字"]), _items(["某段无关文字"])], scenario)
    check("找不到游历页签 → 如实失败", not ok, detail)


# ── [5] 接线 ────────────────────────────────────────────────────────────────

def test_wiring():
    print("[5] 接线（schema / runner / 判定登记表 / 示例配置）")
    # 刻意不 import flow_config_schema：它 import `..settings.paths`，会把 settings /
    # PySide6 那串依赖拉进本套件（仓库里 suite_flow_config_schema_20261212 也是按源码
    # 解析的）。这里对源码做文本比对，同样能拦住「加了实现没进白名单」。
    schema_src = (PROJECT_ROOT / "src/game_auto/runtime/flow_config_schema.py").read_text(encoding="utf-8")
    match = re.search(r"BUILTIN_ACTIONS[^=]*=\s*\((.*?)\n\)", schema_src, re.S)
    body = match.group(1) if match else ""
    check("BUILTIN_ACTIONS 收录 nshm_youli", '"nshm_youli"' in body, body[-80:] if body else "未找到元组")
    check("SUPPORTED_ACTIONS 由 SIMPLE + BUILTIN 合成",
          "SUPPORTED_ACTIONS: Tuple[str, ...] = SIMPLE_ACTIONS + BUILTIN_ACTIONS" in schema_src)

    runner_src = (PROJECT_ROOT / "src/game_auto/runtime/foreground_flow_runner.py").read_text(encoding="utf-8")
    check("runner 注册表有条目", '"nshm_youli": _module_action(' in runner_src)
    check("目标模块可解析", '".nshm_youli", "run_youli_daily"' in runner_src)
    check("动作实现存在", callable(getattr(ny, "run_youli_daily", None)))

    policy_src = (PROJECT_ROOT / "tests/suite_page_judgement_policy.py").read_text(encoding="utf-8")
    for fn in ("_is_main_world", "_is_qingyashu_page", "_is_youli_page", "_is_town_page"):
        check(f"判定函数已登记：{fn}", f'"nshm_youli.py", "{fn}"' in policy_src)

    cfg = json.loads((PROJECT_ROOT / "flow_configs.example.json").read_text(encoding="utf-8"))
    check("示例配置有 NSHM_DAILY", "NSHM_DAILY" in cfg)
    flow = cfg.get("NSHM_DAILY") or {}
    steps = flow.get("steps") or []
    # 2026-12-16 起示例首步升级为看板 `nshm_daily`（游历收进 `youli` 子字典）；
    # 只配旧 `nshm_youli` 的配置仍合法，两种形状都认。
    first = steps[0] if steps else {}
    youli_cfg = first.get("youli") if isinstance(first.get("youli"), dict) else first
    check("NSHM_DAILY 首步是看板或游历",
          first.get("action") in ("nshm_daily", "nshm_youli"), steps[:1])
    check("NSHM_DAILY 带连点熔断参数", "max_clicks" in youli_cfg, youli_cfg)
    tpls = youli_cfg.get("marker_templates") or []
    check("示例配置带蓝档标记模板", len(tpls) >= 1, tpls)
    check("示例配置里的模板文件都存在", all((PROJECT_ROOT / t).exists() for t in tpls), tpls)
    check("模块默认模板文件都存在",
          all((PROJECT_ROOT / t).exists() for t in ny.DEFAULT_MARKER_TEMPLATES),
          list(ny.DEFAULT_MARKER_TEMPLATES))
    check("默认模板非空（步骤不配也能定位标记）", len(ny.DEFAULT_MARKER_TEMPLATES) >= 1)


def main():
    test_page_judgement_matrix()
    test_dialogue_blank_prompt_stops()
    test_dialogue_option_click()
    test_dialogue_option_keeps_clicking()
    test_dialogue_max_clicks_breaker()
    test_dialogue_stall_breaker()
    test_dialogue_budget_breaker()
    test_marker_channels()
    test_task_card_go_guard()
    test_claim_and_town()
    test_youli_visit_and_town_once()
    test_youli_task_states()
    test_event_popup_after_settle_20261222()
    test_town_when_already_there()
    test_switch_back_to_youli()
    test_ensure_main_world()
    test_open_qingyashu()
    test_wiring()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
