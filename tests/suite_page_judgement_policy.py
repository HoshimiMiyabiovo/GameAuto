"""页面判定强制规范（2026-11-04 定案：后续不要再踩同名词误判的坑）。

规则：
  1. 每个「页面/状态判定函数」必须登记，并写明证据来源（专属特征、最少证据数、
     区域限定或模板优先）。新函数不登记 → 本测试失败。
  2. 禁止「页面上出现某词就判定是该页」：同名词（晶石兑换/本月限购/背包/商城）
     必须用 ≥2 个专属标记、标题+内容双证据，或标题+区域限定。
  3. 每个游戏的实际截图（data/artifacts/ref_<game>_*.png）必须进入该游戏的
     页面判定矩阵测试，逐张断言互斥（负样本也要有）。
  4. 新增截图必须存到 data/artifacts/ref_<game>_<page>_<YYYYMMDD>.png。

跑法：.venv\\Scripts\\python.exe tests/suite_page_judgement_policy.py
"""

import ast
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

RUNTIME = PROJECT_ROOT / "src/game_auto/runtime"
ART = PROJECT_ROOT / "data" / "artifacts"
NIKKI_MATRIX = PROJECT_ROOT / "tests/suite_nikki_page_matrix_20261104.py"

NAME_RE = re.compile(r"(_is_.*page|_is_main_world|.*_visible|_on_.*page)$")

# 登记表：函数 → 判定证据（必须能独立解释"为什么不会误判"）
REGISTRY = {
    ("nikki_calendar.py", "_is_calendar_page"): "主世界 HUD ≥2 直接排除；标题兜底只作辅助；矩阵覆盖",
    ("nikki_calendar.py", "_is_main_world"): "主世界 HUD 专属标记 ≥2",
    ("nikki_calendar.py", "_is_stage_page"): "巅峰赛速报（专属弹窗）或搭配赛专属标记 ≥2",
    ("nikki_calendar.py", "_is_exchange_page"): "「晶石兑换」标题 AND 「本月限购」双证据",
    ("nikki_calendar.py", "_is_shop_page"): "商城 AND 购物车两个标记",
    ("nikki_calendar.py", "_is_resonance_page"): "两个共鸣页签标记",
    ("hsr_resin_craft.py", "_bag_visible"): "模板优先；OCR 只认左上角标题区（避开 ESC 菜单的背包按钮）",
    ("genshin_launcher.py", "_agreement_visible"): "协议专属长标题，或「同意」+「拒绝」双短按钮",
    ("baijing_scene.py", "_on_memory_detail_page"): "强化烙痕模板优先；OCR 限定按钮区域",
    ("qoder_claim.py", "_claim_button_visible"): "模板匹配（非 OCR 文本）",
    # 窗口诊断里的 EnumWindows 回调（统计可见窗口数），不是页面判定
    ("foreground_flow_runner.py", "_count_visible"): "诊断用回调：只数可见窗口个数供提示文案用，不参与任何页面/状态判定",
    # 以下不是页面判定：登记是为了让「新增函数必须声明」的守卫能区分动作函数
    ("baijing_task_handlers.py", "_do_friend_medal_on_page"): "动作函数（非页面判定）",
    # 2026-12-10：_ensure_visible 的实现收敛到 runtime/window_ops.py，各脚本只留
    # 别名/薄包装；登记点随之移动到实现处（dumate/qoder 因文案带窗口名仍是本地包装）
    ("window_ops.py", "ensure_visible"): "动作函数（前台化 + 遮挡复核 30% 闸门，非页面判定）",
    ("qoder_claim.py", "_ensure_visible"): "动作函数（聚焦/置前，非页面判定）",
    ("dumate_claim.py", "_ensure_visible"): "动作函数（聚焦 + 遮挡率复核，非页面判定）",
    # 2026-11-26 DuMate 每日签到：积分页专属文案（积分账单/赠送积分/每日签到/
    # 快来签到领积分啦），用于区分「菜单还开着」与「已进积分页」
    ("dumate_claim.py", "signin_page_visible"): "积分页专属文案任一命中（SIGNIN_PAGE_TEXTS；首页/菜单态均无）",
    # 2026-11-16 码道Agent Space：面板权益状态判定（非页面判定）
    ("codearts_claim.py", "pending_subtitle_visible"): "面板「活动福利」行的「待领取」副标题 OCR 子串（权益状态专属词，主界面无此词）",
    ("hsr_resin_craft.py", "detail_visible"): "双证据：商品名 + 「获得途径/消耗品」",
    ("hsr_resin_craft.py", "synth_visible"): "合成页专属词「本月还可合成 / 所需材料」",
    # 2026-11-07 白荆「拟合回归」每周活动：8 张实机截图矩阵见
    # tests/suite_baijing_fitting_20261107.py。「拟合回归」在外勤页/活动页都出现，
    # 故意不作为任何一页的判据；每页 ≥2 专属标记或标题+内容双证据。
    ("baijing_fitting.py", "_is_main_page"): "主界面底栏专属标记 ≥3 AND 右侧「外勤」入口",
    ("baijing_fitting.py", "_is_field_page"): "「外勤作战中心」专属标题 AND 左列/节点链 ≥2",
    ("baijing_fitting.py", "_is_activity_page"): "「拟合开始」按钮 AND「本周累积波次」正文双证据",
    ("baijing_fitting.py", "_is_team_page"): "「作战开始」AND 编队专属标记 ≥2（自动编队/载入队列/队伍/详细属性/编队队长；编队队长为 2026-12-03 角色试玩版式补入）",
    ("baijing_fitting.py", "_is_deploy_page"): "「开始战斗」AND 刻印提供的激励/深度等级 ≥1",
    ("baijing_fitting.py", "_is_battle_page"): "「当前波次」（波次制）或「击败所有敌人」（目标制）AND 战术终端/后备队/暂停 ≥1（目标词为 2026-12-06 #675 角色试玩教学关补登记；目标词单独出现无 HUD 标记不判）",
    ("baijing_fitting.py", "_is_result_page"): "「作战完成」AND「达成波次」双证据",
    ("baijing_fitting.py", "_is_reward_page"): "「新物品已存入」AND「点击屏幕继续」双证据（后者单独会在别的过场出现）",
    ("baijing_fitting.py", "_is_item_popup_page"): "物品详情浮层「获取方式」AND「库存」双证据（结构词不随物品名变；2026-11-08 实锤帧 ref_baijing_fitting_item_popup_20261108.jpg）",
    # 2026-11-15 白荆「联合训练场」入口层：实机帧 ref_baijing_joint_{center,zones}_20261115.png
    ("baijing_joint_training.py", "_is_joint_zone_page"): "防区页：标题含「联合训练」AND body 独有词（防区未完成/防区推演进度）≥1；外勤 hub 页的「联合训练场」是标题超集但永无 body 词，互斥成立（防区全领后「防区未完成」消失、「防区推演进度」仍在）",
    # 2026-11-19 白荆「角色试玩」：实机截图 ref_baijing_trial_20261119.png + 文本快照
    # 见 tests/suite_baijing_trial_20261119.py
    ("baijing_trial.py", "_is_trial_page"): "试玩页：「开始试玩」AND「体验角色完成关卡领取奖励」双证据（活动页 hub 同带左列菜单但无按钮/正文，互斥成立）",
    ("baijing_trial.py", "_is_hub_page"): "活动中心 hub：左列菜单专属标记 ≥3（荣耀巡航/叶脉联结/分进合击战/成长投资/新手教学/烙痕限时满级）；不用「联合训练场」（外勤页同词），且先排除试玩页本体",
    # 2026-12-05 #664：点「作战开始」加载完先弹的角色技能介绍浮层（右上 X）
    ("baijing_trial.py", "_is_skill_intro_page"): "技能介绍浮层：「异核技能」AND（「主动技能」或「自动技能」）双证据；任务列表只有「非异核技能升级」一行、布阵页只有「施放主动技能」提示，都不满足双证据",
    # 2026-12-07 #689：试玩打赢落的「任务完成」结算面板（与拟合「作战完成+
    # 达成波次」不同族；当帧 战术终端/击败所有敌人/暂停 恰好凑齐战斗证据，
    # 判页必须排在 battle 之前，见 TRIAL_PAGE_CHECKS 首位）
    ("baijing_trial.py", "_is_trial_result_page"): "试玩结算面板：「任务完成」AND「获得战利品」双证据（标题+战利品区块；当帧另带 关卡目标/守卫战术终端/击败所有敌人/执行官等级，TRIAL_PAGE_CHECKS 排在 battle 之前防被战斗判据抢走）",
    ("baijing_trial.py", "_is_trait_intro_page"): "角色特性介绍弹窗（#704）：职业名「游徒」AND 特性机制词（异核/元素反应/输出·爆发）≥1，排除词（作战开始/编队队长/开始试玩/体验角色/异核技能）任一在场即让路；与 #664 技能浮层（「异核技能」判据）互斥，判据唯一定义点在 baijing_scene._trait_intro_hit",
# 2026-12-14 逆水寒手游 日课「游历」（runtime/nshm_youli.py）：每页都要 ≥2 专属
    # 标记或「标题 + 内容」双证据。特别记一笔：「游历」「小镇」两词既出现在青崖书的
    # 推荐卡上、也出现在游历页/小镇页左下那双页签上，单词裸判必然串页，所以
    # `_is_youli_page` 先排除青崖书、`_is_town_page` 先排除游历页，且小镇词表刻意
    # 不收「小镇」本身。
    ("nshm_youli.py", "_is_main_world"): "主世界 HUD 锚点 ≥2（跳跃/冲刺/上马/承影；与 runtime/nshm_launcher.py 主世界双帧确认同源）",
    ("nshm_youli.py", "_is_qingyashu_page"): "标题「青崖书」AND 内容标记 ≥1（活力/推荐/日课点进度/本周风云宝箱）；「风云令」不作标题证据",
    ("nshm_youli.py", "_is_youli_page"): "『游历』字样 AND 专属标记 ≥2（行囊设置/奖励领取/游历收益/风雅宋/离线交互），并先排除青崖书（该页推荐卡上同样写着「游历」且同屏有「领取」）",
    ("nshm_youli.py", "_is_town_page"): "专属标记 ≥2（总览/拜访好友/可招募/小镇生产效率/居民心事/集珍），并先排除游历页；词表刻意不含「小镇」（游历页左下也有同名页签）",
    # 2026-12-16 逆水寒手游 日课看板（runtime/nshm_daily.py）：朋友圈子任务要判页，
    # 但「朋友圈」三个字长在青崖书推荐卡上，**不能**当判据（单词裸判会把看板认成
    # 朋友圈页）；改认朋友圈页独有的页签/排序词，≥2 条才判。
    ("nshm_daily.py", "_is_moments_page"): "朋友圈页专属标记 ≥2（猜你喜欢/全服/本服/同城/按热度）；刻意不认「朋友圈」——那是青崖书推荐卡名，裸判会与看板互串",
}

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _discover():
    found = set()
    for path in sorted(RUNTIME.glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and NAME_RE.search(node.name):
                found.add((path.name, node.name))
    return found


def test_registry():
    print("[1] 页面判定函数登记")
    found = _discover()
    registered = set(REGISTRY)
    missing = sorted(found - registered)
    stale = sorted(registered - found)
    check("所有判定函数都已登记（新增判定必须声明证据）", not missing, missing)
    check("登记表没有失效函数（防改名遗漏）", not stale, stale)


def test_nikki_screenshots_in_matrix():
    print("[2] 暖暖实际截图全部进矩阵")
    text = NIKKI_MATRIX.read_text(encoding="utf-8")
    shots = sorted(p.name for p in ART.glob("ref_nikki_*.png"))
    missing = [name for name in shots if name not in text]
    check(f"{len(shots)} 张 ref_nikki_* 截图都在矩阵里", not missing, missing)
    check("矩阵有期望表（正/负样本都断言）", "EXPECTED = {" in text)


def test_no_single_keyword_without_guard():
    print("[3] 单关键词判定必须带区域/双证据")
    # 允许的模式：_find_text 带 region_frac/hwnd；双关键词 AND；专属弹窗标题 +
    # 其他证据。这里只拦「单个普通词直接 return」的写法，专属词走登记表说明。
    allowed = {
        ("nikki_calendar.py", "_is_stage_page"),      # 巅峰赛速报是专属弹窗标题
        ("nikki_calendar.py", "_is_exchange_page"),   # 两个单关键词 AND
        ("nikki_calendar.py", "_is_calendar_page"),   # 单标题 + 主世界排除 + 正文兜底
        ("hsr_resin_craft.py", "detail_visible"),     # 商品名 + 获得途径/消耗品双证据
    }
    offenders = []
    for path in sorted(RUNTIME.glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or not NAME_RE.search(node.name):
                continue
            key = (path.name, node.name)
            if key in allowed:
                continue
            for sub in ast.walk(node):
                if not isinstance(sub, ast.Call):
                    continue
                fn = sub.func
                fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                if fname not in ("_pick", "_find_text", "_markers_present"):
                    continue
                if len(sub.args) < 2:
                    continue
                seq = sub.args[1]
                if not isinstance(seq, (ast.Tuple, ast.List)) or len(seq.elts) != 1:
                    continue
                kw = {k.arg for k in sub.keywords}
                # 模板/区域限定允许：_find_text(..., hwnd=, region_frac=) 或 min_conf 以外的守卫
                if fname == "_find_text" and {"hwnd", "region_frac"} <= kw:
                    continue
                offenders.append(f"{path.name}:{sub.lineno} {node.name} -> {ast.unparse(sub)[:90]}")
    check("没有裸单关键词判定（除登记例外）", not offenders, offenders)


def main():
    test_registry()
    test_nikki_screenshots_in_matrix()
    test_no_single_keyword_without_guard()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
