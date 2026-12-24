# -*- coding: utf-8 -*-
"""回归：白荆回廊「角色试玩（试玩关卡）」接入（2026-11-19 截图实测）。

11-19 定案：活动页（活动中心）左列「试玩关卡」→ 角色试玩页，点「开始试玩」
即正常编队战斗页；约 14 天刷新。本套件锁定：
  [1] 页面判定文本快照矩阵（试玩页/hub/战斗共用页互斥）
  [2] 实机截图矩阵（data/artifacts/ref_baijing_trial_20261119.png，缺图/无引擎 SKIP）
  [3] 14 天周期门控 trial_due
  [4] 接线：一条龙挂载点 + 抽卡入口「获取同调者」禁点防呆
  [5] 打桩全流程状态机（主界面→活动中心→试玩→单槽战斗→返回）
  [6] 2026-11-22 #447/#456：活动中心 OCR 未命中不再抛 UnboundLocalError；
      收尾「返回」先判页——主界面上那个坐标是邮件图标（盲点会开邮件面板）
  [7] 2026-11-25 #505 / 11-28 #536：试玩四个 OCR 区域统一 (x0,y0,x1,y1) 口径；
      曾按 (x,y,宽,高) 写导致零面积区域，1.00 置信度「活动中心」被滤掉
  [8] 2026-12-05 #664（12-04 #646 同因）：点「作战开始」加载完先弹角色技能介绍
       浮层（异核技能+主动/自动技能双证据），流程要自动点右上 X 再等布阵页，
       不许 20s 后判 unknown 失败；顺带锁槽位级日志（P2）
  [9] 2026-12-06 死窗口止损：等待循环新增 _window_unusable 守卫，打桩流程
       必须同步把它 patch 成 False（桩 hwnd=123 在真实 win32 下必判死，
       不补桩会连轮 3 次误触 dead_window 闸，见 suite_baijing_trial_dead_window_20261206）
  [10] 2026-12-07 #689：试玩打赢落「任务完成」结算面板（与拟合「作战完成+
       达成波次」不同族），帧内 战术终端/击败所有敌人/暂停 恰好凑齐战斗证据，
       旧判据误判 battle 空等 420s 超时；判页登记 + 排序锁 + 退场交替
       （点空白→ESC）+ #689 失败帧真实 OCR 回放
  [11] 2026-12-08 #704：点「作战开始」加载完弹特性介绍弹窗（#664 技能浮层的
       姊妹弹窗，帧里无「异核技能」；X 与技能浮层同位右上 0.806,0.323，
       #704 目测的左半屏 0.404 系误判、12-09 #729 实锤修正），旧判据不认、
       技能浮层关闭 0 次，空等到 20s 超时；判页登记 + 开战前等待循环自动点 X
       + 排除词互斥（编队/试玩/技能浮层帧不许认领）+ #704 失败帧真实 OCR 回放

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_baijing_trial_20261119.py -q
"""

import datetime as dt
import logging
import sys
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_flow as flow  # noqa: E402
import game_auto.runtime.baijing_trial as bt  # noqa: E402

ART = PROJECT_ROOT / "data" / "artifacts"
FAILURES = []
LOG = logging.getLogger("baijing_trial_test")
LOG.addHandler(logging.NullHandler())


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} — {detail}")
        FAILURES.append(name)


def _items(*texts, conf=0.9):
    return [{"text": t, "confidence": conf, "center": (100, 100)} for t in texts]


  # 2026-11-19 截图（1919x1079）实测 OCR 帧：试玩页本体
TRIAL_FRAME = [
    "返回", "客服", "荣耀巡航", "NEW", "NEW", "NEW", "NEW", "NEW",
    "叶脉联结", "分进合击战", "成长投资", "伊琅相思", "新手教学", "30",
    "体验角色完成关卡领取奖励", "试玩关卡", "13天5小时15分", "烙痕限时满级",
    "获取同调者", "开始试玩", "联合训练场", "MENU", "24919904",
]

# 拟合回归套件同源快照（战斗链共用页）
TEAM_FRAME = ["返回", "队伍10", "载入队列", "自动编队", "选择参战同调者",
              "查看详情", "作战开始", "MENU"]
DEPLOY_FRAME = ["体质", "防御", "深度等级", "刻印评级", "刻印提供的激励：",
                "开始战斗", "01", "02", "03"]
BATTLE_FRAME = ["终端没有被摧毁", "当前波次：1/25", "战术终端", "后备队", "暂停"]
RESULT_FRAME = ["作战完成", "达成波次▼", "25", "转化奖励", "本次编队"]
REWARD_FRAME = ["新物品已存入S.E.E.D.仓库", "海隅点数", "点击屏幕继续", "15", "20"]
ITEM_POPUP_FRAME = ["获取方式:", "库存", "17324", "错金拓片兑换", "前往"]
MAIN_FRAME = ["活动总览", "外勤", "同调者", "记忆烙痕", "战术刻印", "精神深潜",
              "有猫零售", "活动中心", "功能菜单"]
HUB_FRAME = ["返回", "荣耀巡航", "叶脉联结", "分进合击战", "成长投资", "新手教学",
             "烙痕限时满级", "联合训练场", "MENU"]
# 2026-12-05 #664 生产当帧（8 个文本区域，原样抄录）：点「作战开始」、加载 100%
# 后弹出的角色技能介绍浮层（右上图标 X，不点掉进不了布阵页）
SKILL_INTRO_FRAME = ["言雀", "战术家(输出・控场)", "主动技能「呜呜风暴」带有牵引效果",
                     "主动技能「星霜螺旋」附带高额雷元素伤害",
                     "自动技能可造成雷元素范围伤害，并在目标周围生成「不规则星芒",
                     "异核技能可拦截范围内的投射物，并摧毁范围内的所有敌方屏障",
                     "「不规则星芒」将会自动攻击场上敌方单位，对目标造成雷元素伤害",
                     "303-51-20046"]
# 2026-12-06 #675 生产当帧（25 个文本区域原样抄录）：试玩教学关被游戏强制暂停、
# 弹「技能同调」教学等玩家操作——目标制 HUD（击败所有敌人 1/1，无「当前波次」），
# 旧判据整场 unknown，挂机 7 分钟空等超时（14 天连败根因）。
TRIAL_BATTLE_PAUSED_FRAME = [
    "$", "O", "1/1", "击败所有敌人", "信息", "Esc", "暂停中",
    "点击右下角按钮，或使用技能指令继续战斗", "PAUSE", "技能同调",
    "本场战斗中，言雀主动技能被替换为【星霜螺旋】", "，请尝试使用新技能击败敌人吧。",
    "点击空白继续", "X", "言雀", "田偌", "战术终端", "后备队", "继续",
    "LEVEL", "04", "0%000", "N", "24919904", "303-51-20046",
]
# 2026-12-07 #689 生产当帧（10 个文本区域，原样抄录）：试玩打赢后落的
# 「任务完成」结算面板——与拟合「作战完成+达成波次」不同族；帧内
# 「守卫战术终端」含战斗标记「战术终端」、「击败所有敌人」是目标词、
# 「暂停」是 HUD 标记，三条战斗证据恰好凑齐，旧判据把它误判成 battle、
# 挂机从 10:54:35 起空等到 420s 超时（取证原图同行名 _挂机结算.jpg）。
TRIAL_RESULT_FRAME = [
    "任务完成", "关卡目标", "守卫战术终端", "击败所有敌人", "执行官等级",
    "100", "获得战利品", "言雀：已经用完了未来一星期的体力。",
    "暂停", "303-51-20046",
]
# 2026-12-08 #704 生产当帧（9 个文本区域，原样抄录）：点「作战开始」加载完
# 弹出的角色特性介绍弹窗（左侧半透明面板：角色名+职业名+定位标签+特性句，
# 右上角纯图标 X 同技能浮层位 (1548,348)@1920x1080，底部无按钮）——帧里没有
# 「异核技能」四连字，#664 技能浮层判据落空（「技能浮层关闭 0 次」），20s 后判
# 「作战开始」失败；同帧 10:16:30 在每日流程场景恢复也落了假失败（#704）。
TRAIT_INTRO_FRAME = [
    "司旸", "游徒", "输出·爆发·元素区域",
    "每隔一段时间可施放「雷之界域」，视为雷元素区域可触发元素反应",
    "主动技能连击时可获得护盾，并回复异核充能",
    "异核可降低目标雷元素抗性，并提高自身伤害",
    "触发元素反应时可获得护盾，拥有护盾时提高额外攻击力",
    "24919904", "305-33-20008",
]


def test_text_matrix():
    print("[1] 文本快照矩阵（试玩链各页互斥）")
    cases = {
        "trial_result": TRIAL_RESULT_FRAME,
        "skill_intro": SKILL_INTRO_FRAME,
        "trait_intro": TRAIT_INTRO_FRAME,
        "trial": TRIAL_FRAME,
        "hub": HUB_FRAME,
        "team": TEAM_FRAME,
        "deploy": DEPLOY_FRAME,
        "battle": BATTLE_FRAME,
        "result": RESULT_FRAME,
        "reward": REWARD_FRAME,
        "item_popup": ITEM_POPUP_FRAME,
        "main": MAIN_FRAME,
    }
    for page, texts in cases.items():
        got = bt.classify_trial_page(_items(*texts))
        check(f"{page} 帧分类正确", got == page, f"got={got}")
    # 试玩页 vs hub：左列菜单同词，只有试玩页带按钮+正文双证据
    check("只有「开始试玩」不判试玩页",
          bt.classify_trial_page(_items("开始试玩", "荣耀巡航", "叶脉联结")) == "unknown")
    check("只有「体验角色完成关卡领取奖励」不判试玩页",
          bt.classify_trial_page(_items("体验角色完成关卡领取奖励")) == "unknown")
    check("左列菜单只有 2 个标记不判 hub",
          bt.classify_trial_page(_items("荣耀巡航", "叶脉联结", "返回")) == "unknown")
    check("单独「联合训练场」不判 hub（外勤页同词，故意不收）",
          bt.classify_trial_page(_items("联合训练场")) == "unknown")
    check("单独「活动中心」不判主界面", bt.classify_trial_page(_items("活动中心")) == "unknown")

    # 2026-12-05 #664：技能介绍浮层双证据，不与布阵页/任务列表串页
    check("只有「异核技能」不判技能介绍浮层",
          bt.classify_trial_page(_items("异核技能可拦截范围内的投射物")) == "unknown")
    deploy_with_skill_hint = DEPLOY_FRAME + ["6/10 施放主动技能后触发"]
    check("布阵页「主动技能」提示不判技能介绍浮层（仍判 deploy）",
          bt.classify_trial_page(_items(*deploy_with_skill_hint)) == "deploy",
          bt.classify_trial_page(_items(*deploy_with_skill_hint)))
    check("任务列表「异核技能」行不判技能介绍浮层",
          bt.classify_trial_page(_items("同调者的任意非异核技能升级1次")) == "unknown")

    # 2026-12-08 #704：特性介绍弹窗双证据 + 排除词互斥（编队/试玩/技能浮层帧不许认领）
    check("只有「游徒」不判特性介绍弹窗",
          bt.classify_trial_page(_items("游徒", "游徒可切换形态")) == "unknown")
    check("只有「异核」不判特性介绍弹窗（任务行/编队页同词）",
          bt.classify_trial_page(_items("异核可降低目标雷元素抗性")) == "unknown")
    trial_frame_with_trait = TRIAL_FRAME + ["司旸", "游徒", "异核可降低目标雷元素抗性"]
    check("试玩页角色名区带「游徒+异核」仍判 trial（排除词拦截）",
          bt.classify_trial_page(_items(*trial_frame_with_trait)) == "trial",
          bt.classify_trial_page(_items(*trial_frame_with_trait)))
    team_frame_with_trait = ["返回", "三编队队长三", "品详细属性", "作战开始",
                             "长按同调者可查看详情", "言雀", "游徒",
                             "异核可提升属性", "系统锁定", "查看详情"]
    check("编队页带「游徒+异核」仍判 team（排除词拦截）",
          bt.classify_trial_page(_items(*team_frame_with_trait)) == "team",
          bt.classify_trial_page(_items(*team_frame_with_trait)))
    check("技能浮层帧带「异核技能」不判特性介绍弹窗（两族互斥）",
          bt.classify_trial_page(_items(*SKILL_INTRO_FRAME)) == "skill_intro")
    # 2026-12-24 #1019：崔远之特性弹窗自带「异核技能」描述但无主动/自动技能，
    # 必须判 trait_intro（改前被裸排除词「异核技能」误拦落 unknown）。
    cui_trait_frame = [
        "崔远之", "游徒", "(输出·爆发)",
        "拥有较强的爆发输出能力",
        "可积攒“恶念”进入鬼手强化的形态，大幅提高自身伤害能力",
        "【鬼枪上膛】/【生死予夺】技能形态下“恶念”随时间消耗",
        "异核技能造成高额伤害，并在一段时间内不消耗“恶念”",
        "25000001", "305-00-00001",
    ]
    check("#1019 崔远之特性弹窗分类为 trait_intro",
          bt.classify_trial_page(_items(*cui_trait_frame)) == "trait_intro",
          bt.classify_trial_page(_items(*cui_trait_frame)))
    ranger_skill_frame = ["游徒", "主动技能造成范围伤害", "异核技能造成高额伤害"]
    check("游徒技能浮层帧仍分类为 skill_intro（两族互斥）",
          bt.classify_trial_page(_items(*ranger_skill_frame)) == "skill_intro",
          bt.classify_trial_page(_items(*ranger_skill_frame)))

    # 2026-12-06 #675：目标制 HUD（教学关暂停帧）判 battle；双证据缺一不可
    got = bt.classify_trial_page(_items(*TRIAL_BATTLE_PAUSED_FRAME))
    check("试玩教学关暂停帧（目标制 HUD）分类为 battle", got == "battle", f"got={got}")
    check("只有「击败所有敌人」不判 battle（无 HUD 标记）",
          bt.classify_trial_page(_items("击败所有敌人")) == "unknown")
    check("只有 HUD 标记不判 battle（无目标词）",
          bt.classify_trial_page(_items("战术终端", "后备队", "暂停")) == "unknown")

    # 2026-12-07 #689：试玩结算面板（任务完成/获得战利品）判 trial_result，
    # 必须排在 battle 之前——下面第 3 条实锤该帧三条战斗证据齐全，判序错了
    # 会被 _is_battle_page 抢走（12-07 改前实况：结算面板被当成 battle 空等超时）。
    check("只有「任务完成」不判 trial_result",
          bt.classify_trial_page(_items("任务完成")) == "unknown")
    check("只有「获得战利品」不判 trial_result",
          bt.classify_trial_page(_items("获得战利品")) == "unknown")
    check("结算面板帧确实带战斗证据（判序锁：trial_result 必须先判）",
          bt._is_battle_page(_items(*TRIAL_RESULT_FRAME)) is True)


# ── [2] 实机截图矩阵 ───────────────────────────────────────────────────
def _rows_from_image(engine, path):
    import numpy as np
    from PIL import Image

    img = Image.open(path).convert("RGB")
    result, _ = engine(np.asarray(img))
    rows = []
    for box, text, conf in result or []:
        x1 = min(p[0] for p in box)
        x2 = max(p[0] for p in box)
        y1 = min(p[1] for p in box)
        y2 = max(p[1] for p in box)
        rows.append({
            "text": str(text), "confidence": float(conf),
            "center": (int((x1 + x2) // 2), int((y1 + y2) // 2)),
        })
    return rows


def test_screenshot_matrix():
    print("[2] 实机截图矩阵（ref_baijing_trial_20261119.png）")
    shot = ART / "ref_baijing_trial_20261119.png"
    if not shot.exists():
        print("  SKIP 实机参考图不存在（data/artifacts 被 gitignore，文本快照已覆盖）")
        return
    from game_auto.runtime import ocr_click_tester as oc

    getter = getattr(oc, "_get_onnxocr_engine", None)
    engine = getter() if getter else None
    if not engine:
        print("  SKIP onnxocr v6 引擎不可用（文本快照已覆盖判定逻辑）")
        return
    rows = _rows_from_image(engine, shot)
    hits = {name for name, fn in bt.TRIAL_PAGE_CHECKS if fn(rows)}
    check("截图分类为 trial", bt.classify_trial_page(rows) == "trial",
          f"got={bt.classify_trial_page(rows)} ocr={[r['text'] for r in rows][:12]}")
    check("截图不误命中别的页", hits == {"trial"}, f"hits={hits}")


# ── [3] 14 天周期门控 ─────────────────────────────────────────────────
def test_trial_team_page_recognition():
    print("[2b] 2026-12-03 #604/#636：试玩编队页版式可识别（作战开始+编队队长）")
    # 该版式没有拟合编队页的「队伍/载入队列/自动编队」，旧 TEAM_MARKERS 只凑到
    # 「详细属性」1 个标记 → _is_team_page 恒 False，白等 WAIT_TEAM 15s 判失败。
    trial_team = ["返回", "三编队队长三", "品详细属性", "作战开始",
                  "长按同调者可查看详情", "言雀", "系统锁定", "查看详情"]
    check("试玩编队页帧分类为 team", bt.classify_trial_page(_items(*trial_team)) == "team",
          f"got={bt.classify_trial_page(_items(*trial_team))}")
    # 双证据：只有「作战开始」不许判编队页（敌方布阵/其它页同款按钮）
    check("只有「作战开始」不判 team",
          bt.classify_trial_page(_items("作战开始")) == "unknown")
    check("「编队队长」已进 TEAM_MARKERS", "编队队长" in bt._is_team_page.__globals__["TEAM_MARKERS"],
          bt._is_team_page.__globals__["TEAM_MARKERS"])
    # 拟合回归自带版式仍判 team（不回归）
    check("拟合版式仍判 team", bt.classify_trial_page(_items(*TEAM_FRAME)) == "team")

    # 真实失败帧回放（#636 当帧，data/artifacts 被 gitignore：缺图/无引擎 SKIP）
    shot = ART / "flow_failures" / "20261203_203910_BaiJingTrial_编队页.jpg"
    if not shot.exists():
        print("  SKIP 12-03 编队页失败帧不存在（文本快照已覆盖判定逻辑）")
        return
    from game_auto.runtime import ocr_click_tester as oc

    getter = getattr(oc, "_get_onnxocr_engine", None)
    engine = getter() if getter else None
    if not engine:
        print("  SKIP onnxocr v6 引擎不可用（文本快照已覆盖判定逻辑）")
        return
    rows = _rows_from_image(engine, shot)
    check("12-03 失败帧分类为 team（改前为 unknown）",
          bt.classify_trial_page(rows) == "team",
          f"got={bt.classify_trial_page(rows)} ocr={[r['text'] for r in rows][:12]}")


def test_trial_due():
    print("[3] 14 天周期门控")
    today = dt.date(2026, 11, 19)
    check("首跑（无记录）→ 到期", bt.trial_due(None, today))
    check("空串 → 到期", bt.trial_due("", today))
    check("今天跑过 → 未到期", not bt.trial_due("2026-11-19", today))
    check("13 天前 → 未到期", not bt.trial_due("2026-11-06", today))
    check("14 天前 → 到期", bt.trial_due("2026-11-05", today))
    check("脏数据 → 到期（不卡死流程）", bt.trial_due("not-a-date", today))
    check("周期常量 = 14 天", bt.TRIAL_CYCLE_DAYS == 14)


# ── [4] 接线与防呆 ────────────────────────────────────────────────────
def test_wiring():
    print("[4] 一条龙接线 + 抽卡入口禁点")
    flow_src = (PROJECT_ROOT / "src/game_auto/runtime/baijing_flow.py").read_text(encoding="utf-8")
    trial_src = (PROJECT_ROOT / "src/game_auto/runtime/baijing_trial.py").read_text(encoding="utf-8")
    check("flow 定义 _maybe_run_trial_periodic", "def _maybe_run_trial_periodic(" in flow_src)
    call = flow_src.find("_maybe_run_trial_periodic(logger, hwnd, stop_check=stop_check)")
    fitting = flow_src.find("_maybe_run_fitting_weekly(logger, hwnd, stop_check=stop_check)")
    joint = flow_src.find("run_joint_training_recon(logger, hwnd, stop_check=stop_check)")
    check("调用挂在拟合回归之后", call > fitting > 0, f"call={call} fitting={fitting}")
    check("调用在联合训练场之前（joint 的 _ensure_main_ui 兜底恢复）", 0 < call < joint,
          f"call={call} joint={joint}")
    check("meta 键独立", bt.TRIAL_META_KEY == "periodic_flow:BAIJING_TRIAL")
    check("「获取同调者」只作禁点常量/文档，不作点击目标",
          '_ocr_click(logger, hwnd, "获取同调者"' not in trial_src
          and "FORBIDDEN_TEXTS" in trial_src)
    check("5 个槽位、x 递增、y 在缩略图条带内",
          len(bt.SLOT_POINTS) == 5
          and all(a[0] < b[0] for a, b in zip(bt.SLOT_POINTS, bt.SLOT_POINTS[1:]))
          and all(0.2 < y < 0.45 for _, y in bt.SLOT_POINTS))
    ratios = [bt.P_TRIAL_TAB, bt.P_BACK, bt.P_START_TRIAL, *bt.SLOT_POINTS]
    check("全部比例坐标在窗口内", all(0 < x < 1 and 0 < y < 1 for x, y in ratios))
    # 2026-12-05 P2「槽位级日志」改由 [5g]/[5h] 的行为断言校验（实际日志含「槽位 1/1」），
    # 不再锁源码里的 f-string 文案/格式化写法。


def test_forbidden_click():
    print("[4b] 抽卡入口禁点防呆")
    clicks = []
    with patch.object(bt, "_ocr_best_match", return_value={"text": "获取同调者", "center": (5, 5)}), \
         patch.object(bt, "_pyautogui_click_guarded", side_effect=lambda *a: clicks.append(a)), \
         patch.object(bt, "_click", side_effect=lambda *a, **k: clicks.append(a) or (1, 1)):
        ok = bt._ocr_click(LOG, 123, "获取同调者", "抽卡", (0, 0, 1, 1), fallback=(0.5, 0.5))
    check("「获取同调者」拒点返回 False", ok is False)
    check("拒点后没有任何点击发生", clicks == [], clicks)


# ── [5] 打桩全流程状态机 ──────────────────────────────────────────────
class Script:
    """按脚本返回页面；记录点击，不碰真实游戏。"""

    def __init__(self, pages):
        self.pages = list(pages)
        self.clicks = []

    def page_now(self, logger, hwnd):
        page = self.pages.pop(0) if self.pages else "unknown"
        return page, _items("开始试玩" if page == "trial" else page)

    def click(self, logger, hwnd, point, label=""):
        self.clicks.append(label)
        return (1, 1)

    def guarded(self, x, y):
        self.clicks.append(f"abs({x},{y})")


def _run_script(pages, slot_points=(bt.SLOT_POINTS[0],), wait_team=None, closers=None,
                esc_calls=None):
    script = Script(pages)
    wait_team = wait_team or (True, "team", _items("作战开始"))
    esc_calls = [] if esc_calls is None else esc_calls

    def _close(logger, hwnd):
        if closers is not None:
            closers.append(1)

    def _esc(logger, hwnd):
        esc_calls.append(1)

    with patch.object(bt, "_trial_page_now", side_effect=script.page_now), \
         patch.object(bt, "_window_unusable", return_value=False), \
         patch.object(bt, "_close_skill_intro", side_effect=_close), \
         patch.object(bt, "_close_trait_intro", side_effect=_close), \
         patch.object(bt, "_press_esc_dismiss", side_effect=_esc), \
         patch.object(bt, "_ocr_best_match", return_value={"text": "ok", "center": (5, 5)}), \
         patch.object(bt, "_pyautogui_click_guarded", side_effect=script.guarded), \
         patch.object(bt, "_click", side_effect=script.click), \
         patch.object(bt, "_wait_page", return_value=wait_team), \
         patch.object(bt, "_wait_deploy_settled", return_value=True), \
         patch.object(bt, "SLOT_POINTS", slot_points), \
         patch.object(bt, "_record_failure"), \
         patch.object(bt.time, "sleep"), \
         patch("game_auto.runtime.baijing_scene._ensure_main_ui", return_value=True):
        out = bt.run_trial_activity(LOG, 123)
    return out, script, esc_calls


def test_flow_done():
    print("[5] 打桩全流程：主界面 → 活动中心 → 试玩 → 单槽战斗 → 返回")
    # 调用序：hub → trial → (槽位点击后)trial → deploy → battle → result → trial
    # 末尾多一帧 trial：收尾判页通过才点「返回」（2026-11-22 #447/#456 新增闸门）
    out, script, _esc = _run_script(
        ["hub", "trial", "trial", "deploy", "battle", "result", "trial", "trial"]
    )
    check("整链成功", out.get("ok") is True, out.get("detail"))
    check("完成 1 场并记录", out.get("fought") == ["开始试玩"] or len(out.get("fought") or []) == 1,
          out.get("fought"))
    # 活动中心/试玩关卡/开始试玩 走 OCR 命中坐标（abs 记录），其余走比例 _click
    check("活动中心/试玩关卡/开始试玩 三次 OCR 命中点击",
          script.clicks.count("abs(5,5)") == 3, script.clicks)
    check("点击了「试玩页返回」", "试玩页返回" in script.clicks, script.clicks)
    check("点击了槽位/开战动作", any("槽位" in c or "作战开始" in c or "开始战斗" in c
                                    for c in script.clicks), script.clicks)
    check("退场后确认回主界面", out.get("returned_main") is True)


def test_flow_skip_slot():
    print("[5b] 打桩：点「开始试玩」原地不动 → 跳过槽位不判失败")
    out, _script, _esc = _run_script(["hub", "trial", "trial"],
                                     wait_team=(False, "trial", _items("开始试玩")))
    check("跳过后整链仍成功", out.get("ok") is True, out.get("detail"))
    check("完成 0 场、槽位记 skipped",
          (out.get("fought") or []) == []
          and (out.get("slots") or [{}])[0].get("state") == "skipped", out.get("slots"))


# ── [5c] 2026-12-05 #664：开战前技能介绍浮层自动点 X ──────────────────
class _ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def test_flow_skill_intro():
    print("[5c] 12-05 #664：点「作战开始」后先弹技能介绍浮层 → 自动点 X 再进布阵")
    closers = []
    handler = _ListHandler()
    old_level = LOG.level
    LOG.setLevel(logging.INFO)   # 默认继承 root 的 WARNING，info 级槽位日志会被丢掉
    LOG.addHandler(handler)
    try:
        out, script, _esc = _run_script(
            ["hub", "trial", "trial", "skill_intro", "deploy",
             "battle", "result", "trial", "trial"],
            closers=closers,
        )
    finally:
        LOG.removeHandler(handler)
        LOG.setLevel(old_level)
    check("浮层不再导致失败，整链成功", out.get("ok") is True, out.get("detail"))
    check("浮层只关一次", closers == [1], closers)
    check("完成 1 场", len(out.get("fought") or []) == 1, out.get("fought"))
    check("日志记录了「点右上 X 关闭」",
          any("技能介绍浮层" in m and "右上 X" in m for m in handler.messages),
          handler.messages)
    check("槽位级日志（P2）带 idx/总数",
          any("槽位 1/1" in m for m in handler.messages), handler.messages)
    check("失败取证未触发", out.get("step") == "done", out.get("step"))
    check("收尾仍点「试玩页返回」", "试玩页返回" in script.clicks, script.clicks)


# ── [5h] 2026-12-08 #704：开战前特性介绍弹窗自动点 X ──────────────────
def test_flow_trait_intro():
    print("[5h] 12-08 #704：点「作战开始」后弹特性介绍弹窗 → 自动点 X 再进布阵")
    closers = []
    handler = _ListHandler()
    old_level = LOG.level
    LOG.setLevel(logging.INFO)   # 默认继承 root 的 WARNING，info 级槽位日志会被丢掉
    LOG.addHandler(handler)
    try:
        out, script, _esc = _run_script(
            ["hub", "trial", "trial", "trait_intro", "deploy",
             "battle", "result", "trial", "trial"],
            closers=closers,
        )
    finally:
        LOG.removeHandler(handler)
        LOG.setLevel(old_level)
    check("特性弹窗不再导致失败，整链成功", out.get("ok") is True, out.get("detail"))
    check("弹窗只关一次（改前关闭 0 次、20s 超时判失败）", closers == [1], closers)
    check("完成 1 场", len(out.get("fought") or []) == 1, out.get("fought"))
    check("日志记录了「特性介绍弹窗…右上 X 关闭」",
          any("特性介绍弹窗" in m and "右上 X" in m for m in handler.messages),
          handler.messages)
    check("槽位级日志（P2）带 idx/总数",
          any("槽位 1/1" in m for m in handler.messages), handler.messages)
    check("失败取证未触发", out.get("step") == "done", out.get("step"))
    check("收尾仍点「试玩页返回」", "试玩页返回" in script.clicks, script.clicks)


# ── [6] 2026-11-22 #447/#456：OCR 未命中 → 不抛异常，收尾不盲点 ──────────
def test_ocr_miss_no_crash():
    print("[6] 活动中心 OCR 未命中：不抛 UnboundLocalError，收尾不盲点（#447/#456）")
    script = Script(["main", "main"])
    failures = []
    with patch.object(bt, "_trial_page_now", side_effect=script.page_now), \
         patch.object(bt, "_window_unusable", return_value=False), \
         patch.object(bt, "_ocr_best_match", return_value=None), \
         patch.object(bt, "_click", side_effect=script.click), \
         patch.object(bt, "_pyautogui_click_guarded", side_effect=script.guarded), \
         patch.object(bt, "_record_failure",
                      side_effect=lambda *a, **k: failures.append(a)), \
         patch.object(bt.time, "sleep"), \
         patch("game_auto.runtime.baijing_scene._ensure_main_ui", return_value=True):
        out = bt.run_trial_activity(LOG, 123)
    check("整链不抛异常（UnboundLocalError 已修）", out.get("ok") is False, out)
    check("停在「打开活动中心」", out.get("step") == "打开活动中心", out.get("step"))
    check("失败取证带当帧 OCR（不再是未绑定变量）",
          bool(failures) and isinstance(failures[0][4], list) and failures[0][4],
          failures)
    check("收尾在主界面 → 不点「试玩页返回」",
          "试玩页返回" not in script.clicks, script.clicks)
    check("收尾仍恢复主界面", out.get("returned_main") is True, out.get("returned_main"))


# ── [7] 2026-11-25 #505 / 11-28 #536：OCR 区域口径回归 ─────────────────
def test_region_conventions():
    print("[7] 试玩 OCR 区域是 (x0,y0,x1,y1) 且面积非零")
    regions = {
        "REGION_ACTIVITY_BTN": bt.REGION_ACTIVITY_BTN,
        "REGION_TRIAL_TAB": bt.REGION_TRIAL_TAB,
        "REGION_START_BTN": bt.REGION_START_BTN,
        "REGION_CHAR_NAME": bt.REGION_CHAR_NAME,
        "REGION_RESUME": bt.REGION_RESUME,
        "REGION_TUTORIAL_DISMISS": bt.REGION_TUTORIAL_DISMISS,
    }
    for name, (x0, y0, x1, y1) in regions.items():
        check(f"{name} 满足 x0<x1、y0<y1（零面积会把 OCR 候选全滤掉）",
              0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0, f"{name}={regions[name]}")
    # 11-25 #505 真实当帧：全窗 OCR 识别「活动中心」@ (1589,1006)，窗口 1919x1079
    from game_auto.runtime import baijing_common as bc

    clicks = []
    with patch.object(bc, "_window_region", return_value=(0, 0, 1919, 1079)), \
         patch.object(bc, "ocr_window_content",
                      return_value=[{"text": "活动中心", "confidence": 1.0,
                                     "center": (1589, 1006)}]), \
         patch.object(bt, "_pyautogui_click_guarded",
                      side_effect=lambda x, y: clicks.append((x, y))):
        ok = bt._ocr_click(LOG, 123, "活动中心", "活动中心", bt.REGION_ACTIVITY_BTN)
    check("真实当帧坐标（1589,1006）区域过滤后仍命中并点击",
          ok is True and clicks == [(1589, 1006)], f"ok={ok} clicks={clicks}")


def test_flow_battle_pause_resume():
    print("[5d] 12-06 #675：教学关强制暂停 → 先关教学浮层再点「继续」，不再空等超时")
    resume_calls = []

    def _resume(logger, hwnd, keyword, label, region, fallback=None):
        resume_calls.append((keyword, region, fallback))
        return True

    # 页序：battle(暂停态，第 13 号「点击空白继续」在场 → 先关浮层)
    #       → battle(浮层已关 → 点右下角「继续」) → result
    pages = ["battle", "battle", "result"]
    frames = []

    def _page(logger, hwnd):
        page = pages.pop(0)
        if page == "battle":
            texts = list(TRIAL_BATTLE_PAUSED_FRAME)
            if frames:  # 第二轮：浮层提示已消失（已关掉），只剩「继续」键
                texts = [t for t in texts if t != "点击空白继续"]
            frames.append(texts)
            return page, _items(*texts)
        return page, _items("作战完成", "达成波次")

    with patch.object(bt, "_window_unusable", return_value=False), \
         patch.object(bt, "_trial_page_now", side_effect=_page), \
         patch.object(bt, "_ocr_click", side_effect=_resume), \
         patch.object(bt.time, "sleep"):
        ok, page, _ = bt._wait_battle_settled(LOG, 123, None)
    check("结算页正常返回", (ok, page) == (True, "result"), (ok, page))
    check("暂停态触发两次动作：先关浮层、再点继续",
          len(resume_calls) == 2, resume_calls)
    check("第一步点第 13 号「点击空白继续」（限定浮层提示行区域）",
          bool(resume_calls) and resume_calls[0][0] == "点击空白继续"
          and resume_calls[0][1] == bt.REGION_TUTORIAL_DISMISS
          and resume_calls[0][2] == bt.P_TUTORIAL_DISMISS, resume_calls)
    check("第二步点右下角「继续」（限定右下角区域、带比例兜底）",
          len(resume_calls) > 1 and resume_calls[1][0] == "继续"
          and resume_calls[1][1] == bt.REGION_RESUME
          and resume_calls[1][2] == bt.P_RESUME, resume_calls)


def test_flow_battle_pause_tutorial_dismiss():
    print("[5e] 12-06 #675：第 13 号「点击空白继续」必须被处理（浮层会吞掉按钮点击）")
    resume_calls = []

    def _resume(logger, hwnd, keyword, label, region, fallback=None):
        resume_calls.append((keyword, region, fallback))
        return True

    # 整场都停在带浮层的暂停帧：浮层提示一直在场 → 每轮都先关浮层，
    # 不点「继续」（浮层在场时点它会被吞掉）。
    def _page(logger, hwnd):
        return "battle", _items(*TRIAL_BATTLE_PAUSED_FRAME)

    with patch.object(bt, "_window_unusable", return_value=False), \
         patch.object(bt, "_trial_page_now", side_effect=_page), \
         patch.object(bt, "_ocr_click", side_effect=_resume), \
         patch.object(bt.time, "sleep"):
        bt._wait_battle_settled(LOG, 123, None, timeout=1.0)
    check("浮层提示在场时优先点「点击空白继续」",
          bool(resume_calls) and resume_calls[0][0] == "点击空白继续",
          resume_calls)
    check("浮层在场时不点右下角「继续」（会被浮层吞掉）",
          all(c[0] != "继续" for c in resume_calls), resume_calls)
    check("浮层关闭动作带冷却（不连点）",
          len([c for c in resume_calls if c[0] == "点击空白继续"])
          <= 2, resume_calls)


def test_flow_trial_result_dismiss():
    print("[5f] 12-07 #689：试玩结算面板 → 点空白无效后 ESC 退关，回试玩页整链成功")
    # 调用序：hub → trial → (槽位后)trial → deploy → battle
    #         → trial_result(第 1 次退场=点空白) → trial_result(仍在本页→ESC)
    #         → trial → trial(收尾)
    out, script, esc_calls = _run_script(
        ["hub", "trial", "trial", "deploy", "battle",
         "trial_result", "trial_result", "trial", "trial"]
    )
    check("结算面板不再导致失败，整链成功", out.get("ok") is True, out.get("detail"))
    check("完成 1 场", len(out.get("fought") or []) == 1, out.get("fought"))
    check("退场第 1 次点了空白（结算页点空白）",
          script.clicks.count("结算页点空白") == 1, script.clicks)
    check("仍在本页时按了 1 次 ESC（不再重复点空白）",
          len(esc_calls) == 1, esc_calls)
    check("收尾仍点「试玩页返回」", "试玩页返回" in script.clicks, script.clicks)


def test_trial_result_dismiss_alternation():
    print("[5g] #689 退场交替：第 1 次点空白、第 2 次按 ESC、第 3 次回到点空白")
    clicks, escs = [], []
    with patch.object(bt, "_click",
                      side_effect=lambda *a: clicks.append(a[3]) or (1, 1)), \
         patch.object(bt, "_press_esc_dismiss", side_effect=lambda *a: escs.append(1)):
        bt._dismiss_trial_result(LOG, 123, 1)
        bt._dismiss_trial_result(LOG, 123, 2)
        bt._dismiss_trial_result(LOG, 123, 3)
    check("奇数次点空白（拟合同款）",
          clicks == ["结算页点空白", "结算页点空白"], clicks)
    check("偶数次按 ESC（#522 同族实证）", escs == [1], escs)


def test_trial_result_frame_regression():
    print("[7c] 12-07 #689 失败帧回放：结算面板分类为 trial_result（改前误判 battle）")
    shot = ART / "flow_failures" / "20261207_110006_BaiJingTrial_挂机结算.jpg"
    if not shot.exists():
        print("  SKIP 失败帧不存在（data/artifacts 被 gitignore，文本快照已覆盖）")
        return
    from game_auto.runtime import ocr_click_tester as oc

    getter = getattr(oc, "_get_onnxocr_engine", None)
    engine = getter() if getter else None
    if not engine:
        print("  SKIP onnxocr v6 引擎不可用（文本快照已覆盖判定逻辑）")
        return
    rows = _rows_from_image(engine, shot)
    check("#689 结算面板帧分类为 trial_result（改前为 battle）",
          bt.classify_trial_page(rows) == "trial_result",
          f"got={bt.classify_trial_page(rows)} ocr={[r['text'] for r in rows][:14]}")
    check("双证据判定函数对该帧成立",
          bt._is_trial_result_page(rows) is True)


def test_trait_intro_frame_regression():
    print("[7d] 12-08 #704 失败帧回放：特性介绍弹窗分类为 trait_intro（改前 unknown 空等超时）")
    shot = ART / "flow_failures" / "20261208_101623_BaiJingTrial_作战开始.jpg"
    if not shot.exists():
        print("  SKIP 失败帧不存在（data/artifacts 被 gitignore，文本快照已覆盖）")
        return
    from game_auto.runtime import ocr_click_tester as oc

    getter = getattr(oc, "_get_onnxocr_engine", None)
    engine = getter() if getter else None
    if not engine:
        print("  SKIP onnxocr v6 引擎不可用（文本快照已覆盖判定逻辑）")
        return
    rows = _rows_from_image(engine, shot)
    check("#704 特性弹窗帧分类为 trait_intro（改前为 unknown）",
          bt.classify_trial_page(rows) == "trait_intro",
          f"got={bt.classify_trial_page(rows)} ocr={[r['text'] for r in rows][:14]}")
    check("双证据判定函数对该帧成立",
          bt._is_trait_intro_page(rows) is True)


def test_failure_frame_regression():
    print("[7b] 11-28 #536 失败帧 OCR 回放：区域过滤后命中「活动中心」")
    shot = ART / "flow_failures" / "20261128_153857_BaiJingTrial_打开活动中心.jpg"
    if not shot.exists():
        print("  SKIP 失败帧不存在（data/artifacts 被 gitignore）")
        return
    from PIL import Image

    from game_auto.runtime import baijing_common as bc
    from game_auto.runtime import ocr_click_tester as oc

    getter = getattr(oc, "_get_onnxocr_engine", None)
    engine = getter() if getter else None
    if not engine:
        print("  SKIP onnxocr v6 引擎不可用（当帧坐标桩测已覆盖区域口径）")
        return
    rows = _rows_from_image(engine, shot)
    width, height = Image.open(shot).size
    check("失败帧分类为主界面", bt.classify_trial_page(rows) == "main",
          f"got={bt.classify_trial_page(rows)}")
    with patch.object(bc, "_window_region", return_value=(0, 0, width, height)), \
         patch.object(bc, "ocr_window_content", return_value=rows):
        hit = bt._ocr_best_match(LOG, ["活动中心"], 123,
                                 frac_region=bt.REGION_ACTIVITY_BTN, min_conf=bt.MIN_CONF)
    check("失败帧「活动中心」不再被区域过滤掉",
          bool(hit) and "活动中心" in str(hit.get("text")), hit)


def main():
    test_text_matrix()
    test_screenshot_matrix()
    test_trial_team_page_recognition()
    test_trial_due()
    test_wiring()
    test_forbidden_click()
    test_flow_done()
    test_flow_skip_slot()
    test_flow_skill_intro()
    test_flow_trait_intro()
    test_flow_battle_pause_resume()
    test_flow_battle_pause_tutorial_dismiss()
    test_flow_trial_result_dismiss()
    test_trial_result_dismiss_alternation()
    test_ocr_miss_no_crash()
    test_region_conventions()
    test_failure_frame_regression()
    test_trial_result_frame_regression()
    test_trait_intro_frame_regression()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
