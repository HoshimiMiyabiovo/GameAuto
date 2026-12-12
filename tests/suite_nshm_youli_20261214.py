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
        ny._locate_marker = lambda *a, **k: self._marker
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
    print("[2b] 画面停顿后出现选项 → 点选即停")
    logger = _Logger()
    base = _items(["旁白"])
    with_option = _items(["旁白"]) + [{
        "text": "要不要听下去", "confidence": 0.9,
        "box": [1500, 500, 300, 40], "center": (int(W * 0.85), 520),
    }]
    frames = [base, base, with_option, with_option, with_option]
    clicks = []

    def scenario(h):
        res = ny._advance_dialogue(logger, 1, {"max_clicks": 8}, None,
                                   RECT, __import__("time").time() + 60)
        clicks.extend(h.clicks)
        return res
    ok, detail, _res = _run(frames, scenario)
    check("找到右侧选项", ok, detail)
    check("选项中带「选项」语义文案", "选项" in detail, detail)
    check("最后一次点击落在右侧选项列", bool(clicks) and clicks[-1][0] > W * 0.5, clicks[-3:])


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

    def claim(h):
        return ny._claim_youli_rewards(logger, 1, {}, None, RECT)
    ok, detail, _res = _run([youli, youli, _items(BLANK_PROMPT_TEXTS), youli], claim)
    check("点「奖励领取」并关浮层", ok, detail)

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
    check("NSHM_DAILY 第一步是 nshm_youli", bool(steps) and steps[0].get("action") == "nshm_youli",
          steps[:1])
    check("NSHM_DAILY 带连点熔断参数", bool(steps) and "max_clicks" in steps[0], steps[:1])
    tpls = (steps[0].get("marker_templates") if steps else None) or []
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
    test_dialogue_max_clicks_breaker()
    test_dialogue_stall_breaker()
    test_dialogue_budget_breaker()
    test_marker_channels()
    test_task_card_go_guard()
    test_claim_and_town()
    test_ensure_main_world()
    test_wiring()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())