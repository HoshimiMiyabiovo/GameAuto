"""白荆回廊「场景退出登记表」回归（2026-10-26 重构）。

背景：12:50 那轮午后茶憩掉进休息室，旧代码点左下角色头像进入「关注」特写，
之后 `_return_to_task_panel` 连按 5 次 ESC（这两个界面都不吃 ESC）→ 任务列表
反复"重开失败"→ 友情勋章/显影行动/领取/叶脉联结/俱乐部/零售全部跳过，
整轮日常只剩 2/16、活跃度 20/100。

重构：`runtime/baijing_daily.py` 的 `recover_scene()` + `SCENE_RULES` ——
每轮只取一次 OCR，按登记表匹配界面并执行它的专属退出；匹配不上或反复退不出去
就把当帧截图 + 文字落进 flow_failures（下次照证据加一行登记，不靠猜）。

覆盖：
1. 五态判定（panel / main / 休息室 / 关注特写 / 未知）
2. 休息室：左上「返回」→ 确认框「确认」，全程零 ESC
3. 关注特写：先「退出关注」，下一轮再离开休息室
4. 过场遮罩 / 茶憩摘要：各自的点法
5. 一轮恢复只截一次屏（OCR 调用计数）
6. 未知场景 → 落一条证据，返回 unknown 交回兜底
7. 场景反复退不出去 → 证据 + scene:<名称>
8. 登记表顺序：任务面板特征优先，绝不"在面板上点返回"
9. 三个恢复入口（回面板 / 回主界面 / 重开列表）都走登记表且不再 ESC 空转
10. 静态：规则表内容 + 旧的一次性场景函数确已删除
11. 2026-11-12 #279：轮次耗尽但每轮都在推进（收尾当帧已是另一登记场景/
    主界面/面板）≠ 失败，不落假证据；同名场景卡死仍照旧落证据
12. 2026-11-13 #282：好友页登记（detector ≥2 独有词 + OCR 截字变体
    「键领取/赠送」），退出点左上「返回」零 ESC
13. 2026-11-22 #447/#456：邮件/公告面板登记（角色试玩盲点 P_BACK 误开，
    独有词 ≥2 判页），退出点面板右上 X，零 ESC
14. 2026-11-27 #522/#524：战斗结算「任务完成」页（ESC 退关；硬证据 =
    战利品/连战次数，防「任务完成+执行官等级」在别处同现误判）与
    「外勤作战中心」（ESC 回主界面；标题 + 防区独有词 ≥2，任务列表
    同名行不误判）
15. 2026-11-28 #535：快速战斗设置弹窗（标题 + 字段双证据，点「取消」）
    与关卡选择页（「进入关卡」+「行动力」双词，点左上「返回」）——
    结算页 ESC 后游戏自动重弹设置窗、取消后停在关卡页，两张都曾落
    unknown 假失败
16. 2026-12-03 #603/#604、#636/#637：角色试玩编队页（「作战开始」+
    「编队队长」双证据，点左上「返回」）——该版式没有拟合编队页的
    队伍/载入队列标记，试玩等 15s 判 unknown、日常恢复也只能靠连按 ESC
 17. 2026-12-05 #664/#665（12-04 #646/#647 同因）：角色技能介绍浮层
     （「异核技能」+ 主动/自动技能双证据，点右上 X）——试玩点「作战开始」
     加载完先弹这层，不认它就判 unknown 失败；同时锁两个次生 bug：活动公告
     规则不许被 OCR「显示」反向包含命中，设置面板确认框不许点正文「确定…吗？」
 18. 2026-12-08 #704：角色特性介绍弹窗（技能浮层的姊妹弹窗：职业名+特性
      机制词双证据 + 排除词互斥，右上 X 与技能浮层同位 0.806,0.323——
      #704 目测的左半屏 0.404 系误判，12-09 #729 实锤修正）——试玩链与
      每日流程场景恢复同帧双双不认（试玩 20s 超时、恢复落假失败）
19. 2026-12-14 #810：拟合回归活动主页（「拟合开始」+ 正文独有词双证据；
      「拟合回归」「返回」都不作页特征）——拟合跑完点「返回」没走掉，
      「过场遮罩」点掉后底下仍是这页，恢复认不出落假失败（12-01/12-02
      两次同款现场已在 flow_failures）；退出点左上「返回」，本轮复检仍在
      页则 ESC 兜底（11:17:09 那一下 ESC 实锤有效）

跑法：.venv\\Scripts\\python.exe tests\\suite_baijing_scene_registry_20261026.py
"""

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_scene as bd  # noqa: E402
import game_auto.runtime.baijing_common as bcommon  # noqa: E402
import game_auto.runtime.baijing_tasklist as btasklist  # noqa: E402
import game_auto.runtime.baijing_task_handlers as bhandlers  # noqa: E402

LOG = logging.getLogger("scene-registry-test")
FAILURES = []

WIN = (0, 0, 1920, 1080)
BACK_XY = (194, 52)
CONFIRM_XY = (1196, 684)
FOCUS_XY = (1765, 153)
VISIT_XY = (1338, 1004)
ARRANGE_XY = (1482, 1004)
CONTINUE_XY = (960, 980)
SUMMARY_XY = (700, 300)
TASK_BTN_XY = (1540, 890)
ACTIVITY_XY = (585, 356)
TEA_ROW_XY = (1200, 400)
TEA_ENTRY_XY = (1695, 896)     # 休息室右下「午后茶憩」立牌卡（比例换算值）
CLAIM_XY = (630, 762)          # 定巡之礼弹窗「可领取」（2026-11-06 09:15 实拍帧 OCR 位置）
EVENT_CLOSE_XY = (1752, 258)   # 定巡之礼右上 X（比例 0.913,0.239 换算值）
ANNOUNCE_BLANK_XY = (192, 540)  # 活动公告点空白关闭（比例 0.10,0.50 换算值）
MAIL_CLOSE_XY = (1800, 205)    # 邮件面板右上 X（比例 0.938,0.19 换算值）
CANCEL_XY = (751, 860)         # 快速战斗设置弹窗「取消」（#535 当帧 OCR 位置）
DEPLOY_ESC_XY = (90, 125)      # 战斗布阵页左上屏显「Esc」（#561 当帧 OCR 位置）
LEAVE_XY = (1050, 886)         # 战斗内设置面板「离开战斗」（#582/#583 当帧 OCR 位置）
SKILL_CLOSE_XY = (1548, 348)   # 技能介绍浮层右上 X（#665 当帧关闭模板命中点）
TRAIT_CLOSE_XY = (1548, 348)   # 特性介绍弹窗右上 X（#729/#704 两帧模板匹配实测，与技能浮层同位）


# 2026-11-21 19:41:36 #456 生产当帧（19 个文本区域，原样抄录；坐标按 1919x1079）：
# 角色试玩 finally 盲点 P_BACK=(0.101,0.047) 在主界面正对「邮件」图标 (0.095)，
# 面板就是这样被自动化自己点开的。
MAIL_FRAME_TEXTS = {
    "X": (1800, 205),
    "X1/300": (200, 195),
    "11月19日更新结束通知": (500, 242),
    "VE1∩°s": (820, 290),
    "来自：系统 2026-11-19": (1000, 305),
    "已签收": (1700, 300),
    "尊敬的飘飘：": (830, 350),
    "闪断更新已完成，感谢监督的耐心等待。": (1020, 383),
    "闪断更新补偿X晶粒×300已发放，请注意查收。": (1050, 415),
    "感谢您对《白荆回廊》的关注和支持，祝您游戏愉快。": (1110, 442),
    "包裹内容物": (800, 750),
    "删除": (1620, 830),
    "清理已读": (220, 830),
    "全部签收": (520, 830),
    "24919904": (1660, 1068),
}


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


class FakeTime:
    def __init__(self):
        self.t = 0.0

    def time(self):
        self.t += 0.05
        return self.t

    def sleep(self, s):
        self.t += float(s)


def _near(a, b, tol=16):
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


class Screen:
    """界面状态机：lounge / focus / confirm / overlay / tea_summary / main / panel / blank。"""

    def __init__(self, state="lounge", leave_works=True, panel_marker_too=False,
                 switch_after=0, next_state="main", switch_from="loading",
                 leave_confirm=False):
        self.state = state
        self.leave_works = leave_works
        self.panel_marker_too = panel_marker_too
        self.switch_after = switch_after      # ocr_calls 达到后切 next_state（模拟加载完成）
        self.next_state = next_state
        self.switch_from = switch_from
        self.leave_confirm = leave_confirm    # 战斗内设置面板点「离开战斗」后是否弹确认框
        self.claimed = False
        self.clicks = []
        self.ratios = []
        self.esc = 0
        self.ocr_calls = 0
        self.failures = []
        self._saved = {}

    # ---- OCR：一轮一份结果 ----
    def _texts(self):
        if self.state == "lounge":
            data = {"拜访他人": VISIT_XY, "布置模式": ARRANGE_XY, "返回": BACK_XY}
        elif self.state == "confirm":
            data = {
                "拜访他人": VISIT_XY, "布置模式": ARRANGE_XY,
                "返回": BACK_XY, "确认": CONFIRM_XY,
            }
        elif self.state == "focus":
            data = {"退出关注": FOCUS_XY}
        elif self.state == "overlay":
            data = {"点击屏幕继续": CONTINUE_XY, "拜访他人": VISIT_XY}
        elif self.state == "tea_summary":
            data = {"茶憩结束": SUMMARY_XY, "拜访他人": VISIT_XY, "布置模式": ARRANGE_XY}
        elif self.state == "memory_detail":
            # 2026-10-27 10:18 取证帧：烙痕等级/特质提升/等级提升 + 左上返回
            data = {"烙痕等级": (500, 300), "特质提升": (761, 209), "等级提升": (447, 208), "返回": BACK_XY}
        elif self.state == "memory_detail_v2":
            # 2026-10-29 20:03 取证帧：技能同调页签，没有「特质提升/烙痕等级」
            data = {"基础属性": (900, 300), "漫巡属性": (1100, 300), "漫巡技能": (1240, 300),
                    "烙痕唤醒": (1400, 300), "技能同调": (1560, 300), "返回": BACK_XY}
        elif self.state == "level_up":
            # 2026-10-29 20:12 取证帧：整屏「16 计划等级提升」，点任意处继续
            data = {"计划等级提升": (960, 500)}
        elif self.state == "memory_list":
            # 2026-10-30 10:25 取证帧：烙痕列表（前往技能列表/只看红点/排序与筛选）+ 左上返回
            data = {"前往技能列表": (760, 58), "只看红点": (900, 58), "排序与筛选": (1500, 58), "返回": BACK_XY}
        elif self.state == "event_dialog":
            # 2026-10-30 10:35 取证帧：定巡之礼活动弹窗，右上角 X
            data = {"定巡之礼": (500, 200)}
        elif self.state == "event_claim":
            # 2026-11-06 09:15 取证帧：定巡之礼弹窗，第 2 天「可领取」
            data = {"定巡之礼": (500, 200)}
            if not self.claimed:
                data["可领取"] = CLAIM_XY
        elif self.state == "loading":
            # 2026-10-31～11-06 五次取证帧：加载页 = 拉丁 logo + 轮换提示 + 进度
            data = {"ASHECHOES": (960, 540), "99%": (1797, 1022)}
        elif self.state == "loading_cn":
            # 2026-11-10 10:00:32 生产 onnxocr v6 真实当帧：中央 logo 认成
            # 「白荆廊」(0.85)，拉丁小字整帧读成「24919904」，ASHECHOES 全无
            data = {"白荆廊": (967, 476),
                    "【筑术师】具备极远的射程和较大的攻击范围": (960, 1010),
                    "98%": (1797, 1022), "24919904": (1661, 1068)}
        elif self.state == "loading_cn_platinum":
            # 2026-12-06 16:32:22 #673 生产当帧（4 个文本区域，原样抄录）：
            # 同一张加载页，首字这回认成「铂」——「铂荆廊」(0.78)。旧登记词
            # 全是「白X」开头，正向包含永远落空，连落两轮 unknown 假失败。
            data = {"铂荆廊": (967, 478),
                    "若漫巡中携带的记忆烙痕存在“技能解锁提升”属性，有几率在漫巡推进点解锁额外的技能。": (953, 1010),
                    "98%": (1797, 1022), "24919904": (1661, 1068)}
        elif self.state == "event_announce":
            # 2026-11-04 09:13 取证帧：活动公告横幅（生死轮回×叶脉联结计划），
            # 关闭提示/勾选在横幅下部（960 图 ×2 换算到 1920 屏幕坐标）
            data = {"点击空白区域关闭": (962, 866), "本期不再显示": (1514, 864)}
        elif self.state == "tea_room":
            # 2026-10-27 10:22 取证帧：房间常驻陈设（飞镖/棒球）+ 话题名 + 左上返回
            data = {"茶憩纪念函": (900, 800), "飞镖": (1725, 573), "棒球": (1719, 419), "返回": BACK_XY}
        elif self.state == "retail":
            # 2026-10-26 20:10 取证帧：有猫零售左侧栏目 + 左上返回
            data = {"有猫精选": (1286, 219), "精选礼包": (202, 234), "有猫推荐": (900, 60), "返回": BACK_XY}
        elif self.state == "mail":
            data = MAIL_FRAME_TEXTS
        elif self.state == "friend":
            # 2026-11-13 10:18 #282 取证帧：好友页（友情勋章任务领完留在这里）。
            # 注意 OCR 把「一键领取/赠送」的「一」截掉了，只剩「键领取/赠送」。
            data = {"返回": BACK_XY, "好友列表": (233, 167), "列表内查找好友": (600, 120),
                    "键领取/赠送": (1734, 55), "今日赠礼": (400, 300)}
        elif self.state == "battle_result":
            # 2026-11-27 22:49:26 #522 生产当帧（7 个文本区域，原样抄录）：
            # 显影行动快速战斗两次的合并结算（第1次/第2次两列战利品）。
            data = {"任务完成": (414, 159), "执行官等级": (228, 240), "100": (140, 280),
                    "经验值+450": (310, 280), "获得战利品": (240, 330),
                    "第1次": (150, 440), "第2次": (150, 540)}
        elif self.state == "outer_combat":
            # 2026-11-27 22:53:36 #524 生产当帧（24 个文本区域，摘录关键行）：
            # 联合训练场侦察返回后漂到的作战地图。
            data = {"物资筹备": (75, 75), "定向物资保障": (300, 77), "自由贸易": (425, 77),
                    "显影行动": (557, 77), "光刻协议": (688, 77), "新质领域": (820, 77),
                    "漫巡回忆": (312, 190), "队长养成": (290, 280), "卓越道路": (320, 280),
                    "分进合击战": (1280, 340), "思维演绎": (230, 405),
                    "外勤作战中心": (1390, 455), "联合训练场": (1140, 550),
                    "天隙勘测": (1120, 620), "拟合回归": (1090, 700),
                    "战斗教学": (1400, 800)}
        elif self.state == "quick_battle_dialog":
            # 2026-11-28 15:34:54 #535 生产当帧（原样抄录关键行）：显影行动
            # 结算页 ESC 后游戏自动重弹的「快速战斗设置」窗，指定次数重置 1。
            data = {"快速战斗设置E-10": (578, 189), "点击按钮或空白区域关闭": (1362, 187),
                    "当前关卡掉落信息": (959, 248), "快速战斗设置": (959, 440),
                    "行动力685/240640/240": (902, 506), "补充": (1207, 506),
                    "指定次数": (955, 588), "1": (944, 610),
                    "取消": CANCEL_XY, "快速战斗": (1183, 860)}
        elif self.state == "stage_page":
            # 2026-11-28 15:35:01-09 日志实锤：弹窗关掉后停在关卡选择页（E-10），
            # 右下「进入关卡」「快速战斗」按钮 + 左上「返回」（15:35:09 OCR 命中）。
            data = {"进入关卡": (1713, 962), "快速战斗": (1504, 962),
                    "行动力": (733, 531), "返回": BACK_XY}
        elif self.state == "trial_team":
            # 2026-12-03 20:39:16 #637 生产当帧（21 个文本区域，摘录关键行）：
            # 角色试玩「开始试玩」后停在的编队页（左侧编队队长 + 右下作战开始）。
            # 与拟合编队页不同：没有「队伍/载入队列/自动编队」。
            data = {"返回": BACK_XY, "三编队队长三": (312, 300), "品详细属性": (1737, 52),
                    "作战开始": (1579, 1002), "长按同调者可查看详情": (355, 849),
                    "言雀": (544, 404), "系统锁定": (1270, 407), "查看详情": (901, 703)}
        elif self.state == "battle_deploy":
            # 2026-11-30 11:58:59 #561 生产当帧（32 个文本区域，摘录关键行）：
            # 回声猎区节点 B 战败后回到的布阵页，带「关卡区域信息」教学浮层。
            data = {"【关卡区域信息】": (300, 40), "体质": (1100, 45), "防御": (1290, 45),
                    "攻击": (1480, 45), "专精": (1670, 45), "终端": (1830, 45),
                    "1392+50%": (1100, 90), "1129": (1300, 90),
                    "此处展示了当前关卡的战斗区域": (450, 100),
                    "Esc": DEPLOY_ESC_XY, "刻印提": (100, 400),
                    "6/10 施放主动技能后触发": (200, 430),
                    "开始战斗": (1746, 980), "01": (100, 700), "02": (300, 700)}
        elif self.state == "battle_settings":
            # 2026-12-01 11:26:29 #582 生产当帧（26 个文本区域，摘录关键行）：
            # 布阵页 Esc 弹出的战斗内设置面板（导航+音量滑杆+底部双按钮）。
            data = {"X": (1787, 218), "游戏版本：1.0.2.1112 (DirectX 12)": (1427, 231),
                    "基础": (183, 296), "主音量": (508, 299),
                    "调整游戏整体音量的大小": (601, 333), "图像": (183, 407),
                    "声音": (223, 517), "战斗": (183, 628), "隐私": (184, 739),
                    "后台静音": (523, 743), "离开战斗": LEAVE_XY, "确认设置": (1474, 886)}
        elif self.state == "settings_confirm":
            # 点「离开战斗」后弹的确认框：正文「确定离开当前战斗吗？」+ 取消/离开战斗。
            # 2026-12-05 #665 实锤：按钮文字就是「离开战斗」，正文里的「确定」只是
            # 疑问句的一部分——旧代码把正文中心当按钮点，框永远关不掉。
            data = {"确定离开当前战斗吗？": (951, 477), "取消": (700, 684),
                    "离开战斗": CONFIRM_XY}
        elif self.state == "skill_intro":
            # 2026-12-05 #664/#665 生产当帧（8 个文本区域，原样抄录）：
            # 角色试玩点「作战开始」、加载 100% 后弹出的技能介绍浮层。
            data = {"言雀": (815, 371),
                    "战术家(输出・控场)": (908, 448),
                    "主动技能「呜呜风暴」带有牵引效果": (989, 542),
                    "自动技能可造成雷元素范围伤害，并在目标周围生成「不规则星芒": (1163, 639),
                    "异核技能可拦截范围内的投射物，并摧毁范围内的所有敌方屏障": (1146, 687),
                    "303-51-20046": (1792, 1068)}
        elif self.state == "trait_intro":
            # 2026-12-08 10:16:23 #704 生产当帧（9 个文本区域，原样抄录）：
            # 试玩点「作战开始」加载完弹出的特性介绍弹窗（左半屏面板 + 右上
            # 图标 X）。帧里没有「异核技能」，#664 技能浮层判据落空。
            data = {"司旸": (390, 330), "游徒": (390, 400),
                    "输出·爆发·元素区域": (620, 400),
                    "每隔一段时间可施放「雷之界域」，视为雷元素区域可触发元素反应": (430, 470),
                    "主动技能连击时可获得护盾，并回复异核充能": (430, 520),
                    "异核可降低目标雷元素抗性，并提高自身伤害": (430, 570),
                    "触发元素反应时可获得护盾，拥有护盾时提高额外攻击力": (430, 620),
                    "24919904": (1660, 1068), "305-33-20008": (1792, 1068)}
        elif self.state == "fitting_home":
            # 2026-12-14 11:17:02 #810 生产当帧（23 个文本区域，摘录关键行）：
            # 拟合回归活动主页——拟合第 2 场打完点「返回」没走掉、过场遮罩点掉
            # 后底下仍是这一页，恢复认不出落 unknown 假失败。
            data = {"返回": BACK_XY, "GD拟合回归": (230, 130),
                    "本期词条": (1310, 130),
                    "敌人的[极道精神]效果在本关内不": (1530, 190),
                    "被动禁用": (1310, 200), "生效。": (1450, 205),
                    "攻击充能": (1310, 340),
                    "0奖励将在6天16小时43分后刷新": (250, 505),
                    "本周累积波次 50/50": (250, 605),
                    "已领 60/60": (250, 663), "已领 25000/25000": (600, 663),
                    "本周最高波次 25": (250, 735),
                    "在该模式中，开启自动战斗后，同调者会更频繁地使用技能": (1500, 730),
                    "拟合开始": (1600, 822), "MENU": (1890, 850),
                    "24919904": (1660, 1069)}
        elif self.state == "fitting_home_no_back":
            # 变体：本页但左上「返回」被 OCR 漏掉（转场压暗/低置信），
            # 退出必须落到 ESC 兜底而不是盲点比例坐标。
            data = {t: xy for t, xy in (
                ("本期词条", (1310, 130)), ("本周累积波次 50/50", (250, 605)),
                ("本周最高波次 25", (250, 735)), ("拟合开始", (1600, 822)),
            )}
        elif self.state == "panel":
            # 任务列表里也有「午后茶憩」任务行文字，绝不能被当成休息室特征
            data = {"累计活跃度": ACTIVITY_XY, "午后茶憩": TEA_ROW_XY}
        elif self.state == "main":
            data = {}
        else:
            data = {"未知界面元素": (900, 500)}
        if self.panel_marker_too:
            data = dict(data)
            data["累计活跃度"] = ACTIVITY_XY
        return data

    def ocr(self, logger, hwnd=None, region=None):
        self.ocr_calls += 1
        if self.switch_after and self.ocr_calls >= self.switch_after and self.state == self.switch_from:
            self.state = self.next_state
        return [
            {"text": t, "confidence": 0.75, "center": xy, "box": (xy[0], xy[1], xy[0], xy[1])}
            for t, xy in self._texts().items()
        ]

    # ---- 点击 ----
    def click(self, x, y, *a, **k):
        self.clicks.append((int(x), int(y)))
        if self.state == "focus" and _near((x, y), FOCUS_XY):
            self.state = "lounge"
        elif self.state == "lounge" and _near((x, y), BACK_XY):
            self.state = "confirm" if self.leave_works else "lounge"
        elif self.state == "confirm" and _near((x, y), CONFIRM_XY):
            self.state = "main" if self.leave_works else "confirm"
        elif self.state == "overlay" and _near((x, y), CONTINUE_XY):
            self.state = "lounge"
        elif self.state == "tea_summary" and _near((x, y), (int(bd.TEA_SUMMARY_CLICK[0] * WIN[2]),
                                                            int(bd.TEA_SUMMARY_CLICK[1] * WIN[3]))):
            self.state = "lounge"
        elif self.state == "memory_detail" and _near((x, y), BACK_XY):
            # 返回后是烙痕列表页——没有独占特征，真实行为就是交回通用兜底（unknown）
            self.state = "blank"
        elif self.state == "memory_detail_v2" and _near((x, y), BACK_XY):
            self.state = "blank"
        elif self.state == "level_up" and _near((x, y), (960, 540)):
            self.state = "main"
        elif self.state == "memory_list" and _near((x, y), BACK_XY):
            self.state = "panel"
        elif self.state == "event_dialog" and _near((x, y), EVENT_CLOSE_XY):
            self.state = "main"
        elif self.state == "event_claim" and _near((x, y), CLAIM_XY):
            # 领取后该天变已领（真实弹窗里「可领取」会消失），弹窗本体仍在
            self.claimed = True
        elif self.state == "event_claim" and _near((x, y), EVENT_CLOSE_XY):
            self.state = "main"
        elif self.state == "event_announce" and _near((x, y), ANNOUNCE_BLANK_XY):
            # 公告是模态的「点击空白区域关闭」，点空白即关
            self.state = "main"
        elif self.state == "tea_room" and _near((x, y), BACK_XY):
            # 与休息室同一套离开交互：返回 → 确认框
            self.state = "confirm"
        elif self.state == "retail" and _near((x, y), BACK_XY):
            self.state = "main"
        elif self.state == "mail" and _near((x, y), MAIL_CLOSE_XY):
            # 面板右上 X 关闭 → 回到主界面（_dismiss_overlay 会故意跳过这个 X）
            self.state = "main"
        elif self.state == "quick_battle_dialog" and _near((x, y), CANCEL_XY):
            # 取消后回关卡选择页（关卡页由登记表下一轮再退一层）
            self.state = "stage_page"
        elif self.state == "stage_page" and _near((x, y), BACK_XY):
            # 关卡页左上返回 → 任务面板
            self.state = "panel"
        elif self.state == "trial_team" and _near((x, y), BACK_XY):
            # 编队页左上返回 → 回试玩关卡页（2026-12-03 #637 实测；试玩页本身
            # 不在本套件桩集合里，退回后用 blank 表示"不在链上"，如实报 unknown）
            self.state = "blank"
        elif self.state == "battle_deploy" and _near((x, y), DEPLOY_ESC_XY):
            # 布阵页点屏显 Esc → 退回猎区地图（之后交给常规返回链）
            self.state = "main"
        elif self.state == "battle_settings" and _near((x, y), LEAVE_XY):
            # 面板点「离开战斗」→ 直回主界面，或先弹确认框
            self.state = "settings_confirm" if self.leave_confirm else "main"
        elif self.state == "settings_confirm" and _near((x, y), CONFIRM_XY):
            self.state = "main"
        elif self.state == "skill_intro" and _near((x, y), SKILL_CLOSE_XY):
            # 关掉技能介绍浮层 → 进布阵页；本套件桩里直接用 main 表示"已经不在浮层"
            self.state = "main"
        elif self.state == "trait_intro" and _near((x, y), TRAIT_CLOSE_XY):
            # 关掉特性介绍弹窗（同族姊妹弹窗）；桩里用 main 表示"已不在弹窗"
            self.state = "main"
        elif self.state == "fitting_home" and _near((x, y), BACK_XY):
            # #810 当帧：左上「返回」本来该回主界面（11:16:52 那次被过场吃掉，
            # 但 12-14 之后这条退出链要能收敛，桩按正常生效处理）
            self.state = "main"
        elif self.state == "friend" and _near((x, y), BACK_XY):
            # 好友入口在主界面左上图标行，返回即到家
            self.state = "main"
        elif self.state == "main" and _near((x, y), TASK_BTN_XY):
            self.state = "panel"

    def click_ratio(self, logger, hwnd, ratio, label=""):
        self.ratios.append((tuple(ratio), label))
        x, y = int(ratio[0] * WIN[2]), int(ratio[1] * WIN[3])
        if "返回" in label:
            x, y = BACK_XY
        elif "确认" in label:
            x, y = CONFIRM_XY
        self.click(x, y)
        return (x, y)

    def press(self, key):
        self.esc += 1
        # 2026-11-27 #522/#524：结算页与外勤作战中心都吃 ESC 一次退
        if key == "escape" and self.state in ("battle_result", "outer_combat"):
            self.state = "main"
        # 2026-12-14 #810：拟合回归主页也吃 ESC（11:17:09 那一下实锤回主界面）
        elif key == "escape" and self.state in ("fitting_home", "fitting_home_no_back"):
            self.state = "main"

    def record_failure(self, logger, hwnd, step, detail):
        self.failures.append((step, detail))

    # ---- 安装 / 还原 ----
    # 2026-11-14 拆分后符号分散在 scene/common/tasklist/handlers：同名桩必须
    # 打到**所有拥有该符号的模块**（函数在自己的模块全局里解析名字，只 patch
    # 主模块会漏掉 common 侧的 _window_region/ocr_window_content 等）。
    _MODULES = (bd, bcommon, btasklist, bhandlers)

    def _mset(self, name, value):
        for m in self._MODULES:
            if hasattr(m, name):
                self._saved.setdefault((id(m), name), (m, name, getattr(m, name)))
                setattr(m, name, value)

    def install(self, extra=None):
        self._saved = {}

        class FakePyAuto:
            @staticmethod
            def press(key):
                self.press(key)

        self._mset("ocr_window_content", self.ocr)
        self._mset("_pyautogui_click_guarded", self.click)
        self._mset("_click_ratio", self.click_ratio)
        self._mset("_ensure_window", lambda logger, hwnd: hwnd)
        self._mset("_window_region", lambda hwnd: WIN)
        self._mset("detect_baijing_main_ui",
                   lambda logger, hwnd, budget_sec=2.0: (self.state == "main", "fake"))
        self._mset("_record_step_failure", self.record_failure)
        self._mset("_focus_game_window", lambda logger, hwnd: None)
        # 模板匹配打桩：浮层退出走「关闭」模板，命中点固定 SKILL_CLOSE_XY
        # （技能浮层）/ TRAIT_CLOSE_XY（特性弹窗）；其余状态回 None（避免测试
        # 真的抓桌面截图，也避免误点宿主面板 X）。
        self._mset(
            "_template_center",
            lambda logger, hwnd, path, frac_region=None, threshold=0.85: (
                SKILL_CLOSE_XY if self.state == "skill_intro"
                else (TRAIT_CLOSE_XY if self.state == "trait_intro" else None)
            ),
        )
        self._mset("pyautogui", FakePyAuto())
        self._fake_time = FakeTime()
        self._mset("time", self._fake_time)
        # 2026-12-23：模块睡眠改走 _sleep → _sleep_interruptible（不再调模块级
        # time.sleep），假时钟必须同步接管 _sleep 才能推进 time，否则等待循环死转。
        self._mset("_sleep", lambda s, stop_check=None: (self._fake_time.sleep(s) or True))
        for name, fn in (extra or {}).items():
            self._mset(name, fn)

    def restore(self):
        for m, name, orig in self._saved.values():
            setattr(m, name, orig)

    def run(self, fn, *a, **k):
        self.install(k.pop("extra", None))
        try:
            return fn(*a, **k)
        finally:
            self.restore()


# ── 1/2/3/4 单场景退出 ────────────────────────────────────────────
def test_single_scenes():
    print("[1-4] 四个已登记场景各自的专属退出")
    cases = [
        ("lounge", "main", [BACK_XY, CONFIRM_XY], 0),
        ("focus", "main", [FOCUS_XY, BACK_XY, CONFIRM_XY], 0),
        ("overlay", "main", [CONTINUE_XY, BACK_XY, CONFIRM_XY], 0),
        ("tea_summary", "main", [(int(bd.TEA_SUMMARY_CLICK[0] * 1920), int(bd.TEA_SUMMARY_CLICK[1] * 1080)),
                                 BACK_XY, CONFIRM_XY], 0),
        ("panel", "panel", [], 0),
        ("main", "main", [], 0),
        ("blank", "unknown", [], 0),
    ]
    for state, want_state, want_clicks, want_esc in cases:
        scr = Screen(state=state)
        got = scr.run(lambda: bd.recover_scene(LOG, 1, context=f"t-{state}"))
        check(f"{state} → 状态 {want_state}", got[0] == want_state, got)
        check(f"{state} → 点击序列", scr.clicks == want_clicks, (state, scr.clicks))
        check(f"{state} → ESC 次数 {want_esc}", scr.esc == want_esc, scr.esc)


# ── 4.5 2026-10-27 新登记的三个场景 ───────────────────────────────
def test_new_scenes_20261027():
    print("[4.5] 烙痕详情 / 茶憩房间 / 有猫零售（失败取证驱动补登记）")
    # 烙痕详情：点返回 → 烙痕列表无独占特征 → 如实报 unknown（列表交给通用兜底）
    scr = Screen(state="memory_detail")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-memory"))
    check("memory_detail 点了左上返回", BACK_XY in scr.clicks, scr.clicks)
    check("memory_detail 做过动作", acted is True, acted)
    check("memory_detail 后续如实报 unknown", state == "unknown", state)

    # 茶憩房间：返回 → 确认框 → 回到（测试里的）主界面，零 ESC
    scr = Screen(state="tea_room")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-tearoom"))
    check("tea_room → 状态 main", state == "main", state)
    check("tea_room 点击＝返回→确认", scr.clicks == [BACK_XY, CONFIRM_XY], scr.clicks)
    check("tea_room 零 ESC", scr.esc == 0, scr.esc)

    # 有猫零售：点返回直接回主界面
    scr = Screen(state="retail")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-retail"))
    check("retail → 状态 main", state == "main", state)
    check("retail 只点一次返回", scr.clicks == [BACK_XY], scr.clicks)

    # 常量：话题名不能当茶憩特征（每日轮换）
    check("茶憩登记特征不含话题名", not any("余温" in m or "话题" in m for m in bd.TEA_ROOM_REGISTRY_MARKERS),
          bd.TEA_ROOM_REGISTRY_MARKERS)

    # 2026-10-29 20:03：技能同调页签的烙痕详情（旧特征没命中）
    scr = Screen(state="memory_detail_v2")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-memory-v2"))
    check("memory_detail_v2 点了左上返回", BACK_XY in scr.clicks, scr.clicks)
    check("memory_detail_v2 后续如实报 unknown", state == "unknown", state)

    # 2026-10-29 20:12：计划等级提升整屏动画，点继续回主界面
    scr = Screen(state="level_up")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-levelup"))
    check("level_up → 状态 main", state == "main", state)
    check("level_up 点击屏幕中心继续", scr.clicks == [(960, 540)], scr.clicks)
    check("level_up 零 ESC", scr.esc == 0, scr.esc)
    check("烙痕详情特征含今日页签",
          "漫巡属性" in bd.MEMORY_DETAIL_MARKERS and "烙痕唤醒" in bd.MEMORY_DETAIL_MARKERS,
          bd.MEMORY_DETAIL_MARKERS)

    # 2026-10-30 截图实测弹窗定标 docs/refs/baijing_memory_enhance_20261030.png：
    # 「指定等级」行 [重置][Lv][+][最大]，重置 (1189,669)、+ 约 (1424,669)。
    # 有重置锚点时直接推算 +，不再依赖第二次 OCR。
    orig_region, orig_ocr = bhandlers._window_region, bhandlers._ocr_best_match
    bhandlers._window_region = lambda hwnd: (0, 0, 1919, 1079)
    bcommon._window_region = bhandlers._window_region
    def _boom(*a, **k):
        raise AssertionError("有锚点时不应再 OCR")
    bhandlers._ocr_best_match = _boom
    try:
        pos = bhandlers._find_plus_button(LOG, 1, anchor=(1189, 669))
    finally:
        bhandlers._window_region, bhandlers._ocr_best_match = orig_region, orig_ocr
        bcommon._window_region = orig_region
    check("重置锚点推算 + 按钮（截图定标）", pos == (1424, 669), pos)
    check("参考截图已入库", (PROJECT_ROOT / "docs" / "refs" / "baijing_memory_enhance_20261030.png").is_file())
    check("重置 OCR 限定在指定等级行", bhandlers.MEMORY_RESET_REGION == (0.55, 0.58, 0.68, 0.66))
    src = (PROJECT_ROOT / "src" / "game_auto" / "runtime" / "baijing_task_handlers.py").read_text(encoding="utf-8")
    check("重置后弹窗消失时不盲点 +", "重置后强化弹窗消失，停止（不盲点 +）" in src)

    # 2026-10-30 10:25：烙痕列表页（记忆烙痕返回后卡住）
    scr = Screen(state="memory_list")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-memory-list"))
    check("memory_list → 状态 panel", state == "panel", state)
    check("memory_list 点了左上返回", BACK_XY in scr.clicks, scr.clicks)

    # 2026-10-30 10:35：定巡之礼活动弹窗，点右上 X
    scr = Screen(state="event_dialog")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-event"))
    check("event_dialog → 状态 main", state == "main", state)
    check("event_dialog 点了右上关闭", any(_near(c, (1752, 258)) for c in scr.clicks), scr.clicks)
    check("event_dialog 零 ESC", scr.esc == 0, scr.esc)


# ── 4.7 2026-11-10：中文 logo 加载页 + 旧场景名不再冒充当帧 ──────────
def test_loading_cn_and_failure_detail_20261110():
    print("[4.7] 11-10 实锤：加载页中文 logo 可识别 / 失败文案带当帧文字")
    check("加载特征覆盖中文 logo 全部 OCR 变体",
          all(v in bd.LOADING_SCREEN_MARKERS
              for v in ("白荆廊", "白荆回廊", "白荆回廓")),
          bd.LOADING_SCREEN_MARKERS)
    check("不用泛化短词「白荆」（固定页面会白等 60s）",
          "白荆" not in bd.LOADING_SCREEN_MARKERS, bd.LOADING_SCREEN_MARKERS)

    # 组合闸：logo + 进度才算加载；只有游戏名的固定页面不许命中
    logo_only = [{"text": "白荆回廊活动公告", "confidence": 0.9, "center": (300, 300)},
                 {"text": "确认", "confidence": 0.9, "center": (1196, 684)}]
    rule, _ = bd._match_scene_rule(LOG, 1, logo_only)
    check("只有游戏名没进度 → 不判加载过场",
          rule is None or rule["name"] != "加载过场", rule["name"] if rule else None)
    real = [{"text": "白荆廊", "confidence": 0.85, "center": (967, 476)},
            {"text": "98%", "confidence": 0.98, "center": (1797, 1022)}]
    rule2, _ = bd._match_scene_rule(LOG, 1, real)
    check("logo + 进度 → 判加载过场",
          rule2 is not None and rule2["name"] == "加载过场",
          rule2["name"] if rule2 else None)

    # 生产 OCR 当帧只有「白荆廊 / 98% / 提示文字 / 乱码」，也必须命中加载过场
    scr = Screen(state="loading_cn")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-loading-cn"))
    check("中文 logo 加载页命中「加载过场」", state == "scene:加载过场", state)
    check("只等待零点击零 ESC", scr.clicks == [] and scr.esc == 0, (scr.clicks, scr.esc))
    check("证据文案说的是仍在加载",
          any("仍在加载" in d for _, d in scr.failures), scr.failures)

    # 纯文案：最后一轮已变成未登记界面 → 不许再说「场景「休息室」反复退出失败」
    stale = "｜".join(["白荆廊", "【筑术师】具备极远的射程", "98%", "24919904"])
    d1 = bd._scene_failure_detail("休息室", stale)
    check("旧场景名不再冒充当帧结论", "反复退出失败" not in d1, d1)
    check("文案带当帧文字", "98%" in d1 and "白荆廊" in d1, d1)
    d2 = bd._scene_failure_detail("加载过场", "")
    check("等加载不算反复退出失败", "仍在加载" in d2 and "反复退出失败" not in d2, d2)
    d3 = bd._scene_failure_detail("休息室", "")
    check("真·同场景退不出去仍报原结论", "反复退出失败" in d3, d3)


# ── 4.8 2026-11-12：轮次耗尽但每轮都在推进 ≠ 失败 ─────────────────
def test_rounds_exhausted_not_failure_20261112():
    print("[4.8] 11-12 #279 实锤：加载完成后轮次烧光，当帧已是定巡之礼，不落假失败")
    # rounds=1 复刻生产时序：加载等待成功返回 True（实际 ~3s，远没到 60s），
    # 预算烧光，收尾当帧恰是刚弹出的定巡之礼。旧代码在此落「仍在加载」假失败。
    scr = Screen(state="loading", switch_after=3, next_state="event_claim")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="轮次耗尽-弹窗", rounds=1))
    check("返回 scene:加载过场 且 acted=True", state == "scene:加载过场" and acted is True, (state, acted))
    check("不落失败证据（当帧已是登记表内场景）", scr.failures == [], scr.failures)
    check("全程零点击（弹窗留给下一轮恢复处理）", scr.clicks == [], scr.clicks)

    # 交回调用方后的下一轮恢复必须能收敛：领取「可领取」→ 点右上 X
    state2, acted2 = scr.run(lambda: bd.recover_scene(LOG, 1, context="轮次耗尽-后续"))
    check("下一轮恢复处理弹窗 → main", state2 == "main" and acted2 is True, (state2, acted2))
    check("下一轮点击序列 = 先领取后关闭",
          scr.clicks == [CLAIM_XY, EVENT_CLOSE_XY], scr.clicks)

    # 同款假失败的另外两个收尾落点：当帧已漂回主界面 / 任务面板
    scr = Screen(state="loading", switch_after=3, next_state="main")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="轮次耗尽-主界面", rounds=1))
    check("收尾当帧是主界面 → 返回 main 不落证据",
          state == "main" and acted is True and scr.failures == [], (state, acted, scr.failures))
    scr = Screen(state="loading", switch_after=3, next_state="panel")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="轮次耗尽-面板", rounds=1))
    check("收尾当帧是任务面板 → 返回 panel 不落证据",
          state == "panel" and acted is True and scr.failures == [], (state, acted, scr.failures))

    # 纯文案：加载完成后的耗尽不许再说「仍在加载」；超时（exit 返回 False）仍要说
    d_done = bd._scene_failure_detail("加载过场", "", last_acted=True)
    check("加载完成+轮次耗尽 ≠ 仍在加载", "仍在加载" not in d_done, d_done)
    d_stuck = bd._scene_failure_detail("加载过场", "", last_acted=False)
    check("真超时仍报仍在加载", "仍在加载" in d_stuck, d_stuck)

    # 反向：仍卡在同一场景（同名规则再命中）必须照旧落「反复退出失败」证据
    scr = Screen(state="lounge", leave_works=False)
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="轮次耗尽-卡死", rounds=1))
    check("同名场景卡死仍落证据", any("反复退出失败" in d for _, d in scr.failures), scr.failures)


# ── 4.6 2026-11-07：加载过场 + 定巡之礼先领后关 ───────────────────
def test_loading_and_claim_20261107():
    print("[4.6] 加载过场只等待 / 定巡之礼先领「可领取」再点 X")
    # 加载过场：等待特征消失后交回下一轮识别，全程零点击零 ESC
    scr = Screen(state="loading", switch_after=3)
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-loading"))
    check("loading 加载完成 → 状态 main", state == "main", state)
    check("loading 做过等待动作", acted is True, acted)
    check("loading 零点击（点了也无效）", scr.clicks == [], scr.clicks)
    check("loading 零 ESC", scr.esc == 0, scr.esc)

    # 游戏真卡死：等待有上限，返回 False 落证据交回兜底，不无限等
    scr = Screen(state="loading")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-loading-stuck"))
    check("loading 卡死 → scene:加载过场", state == "scene:加载过场", state)
    check("loading 卡死未做有效动作", acted is False, acted)
    check("loading 卡死零点击", scr.clicks == [], scr.clicks)
    check("loading 卡死落了证据（不再说成反复退出失败）",
          any("仍在加载" in d for _, d in scr.failures)
          and not any("反复退出失败" in d for _, d in scr.failures), scr.failures)

    # 定巡之礼弹窗：先点「可领取」，弹窗还在再点右上 X（顺序锁定）
    scr = Screen(state="event_claim")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-event-claim"))
    check("event_claim → 状态 main", state == "main", state)
    check("event_claim 点击序列 = 先领取后关闭",
          scr.clicks == [CLAIM_XY, EVENT_CLOSE_XY], scr.clicks)
    check("event_claim 零 ESC", scr.esc == 0, scr.esc)

    # 真实取证帧（11-06 #197 的原图）两个特征都必须能 OCR 出来
    ref = PROJECT_ROOT / "data" / "artifacts" / "ref_baijing_dingxun_dialog_20261107.jpg"
    if not ref.is_file():
        # 长期参考图存 data/artifacts（不入库），CI 全新 checkout 没有 → 跳过而非失败
        print("  SKIP 定巡之礼取证帧不在（CI 口径），跳过真图断言")
        return
    check("定巡之礼取证帧已存档为长期参考图", True, ref)
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        print("  SKIP RapidOCR 未安装，跳过真图断言")
        return
        result, _ = RapidOCR()(str(ref))
        texts = {str(t): float(c) for _, t, c in (result or [])}
        ding = max((c for t, c in texts.items() if "定巡之礼" in t), default=0.0)
        claim = max((c for t, c in texts.items() if "可领取" in t), default=0.0)
        check("真图 OCR 出「定巡之礼」(≥0.55)", ding >= 0.55, ding)
        check("真图 OCR 出「可领取」(≥0.5)", claim >= 0.5, claim)


# ── 4.7 2026-11-07：活动公告横幅点空白关闭 ────────────────────────
def test_event_announce_20261107():
    print("[4.7] 活动公告：点空白关闭（定案「他只是个活动公告」）")
    scr = Screen(state="event_announce")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-announce"))
    check("event_announce → 状态 main", state == "main", state)
    check("点的是左边缘空白而非横幅本体",
          any(_near(c, ANNOUNCE_BLANK_XY) for c in scr.clicks), scr.clicks)
    check("零 ESC", scr.esc == 0, scr.esc)
    check("特征不含「叶脉联结计划」（叶脉页同名，防误点领奖页）",
          all("叶脉联结计划" not in m for m in bd.EVENT_ANNOUNCE_MARKERS),
          bd.EVENT_ANNOUNCE_MARKERS)

    # 真实取证帧（11-04 #163 原图）两个特征都必须能 OCR 出来
    ref = PROJECT_ROOT / "data" / "artifacts" / "ref_baijing_loading_event_banner_20261104.jpg"
    if not ref.is_file():
        print("  SKIP 公告取证帧不在（CI 口径），跳过真图断言")
        return
    check("公告取证帧已存档为长期参考图", True, ref)
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        print("  SKIP RapidOCR 未安装，跳过真图断言")
        return
        result, _ = RapidOCR()(str(ref))
        texts = {str(t): float(c) for _, t, c in (result or [])}
        hint = max((c for t, c in texts.items() if "点击空白区域关闭" in t), default=0.0)
        once = max((c for t, c in texts.items() if "本期不再显示" in t), default=0.0)
        check("真图 OCR 出「点击空白区域关闭」(≥0.55)", hint >= 0.55, hint)
        check("真图 OCR 出「本期不再显示」(≥0.55)", once >= 0.55, once)


# ── 5. 一轮只截一次屏 ─────────────────────────────────────────────
def test_single_ocr_per_round():
    print("[5] 一轮恢复只截一次屏（旧实现每个判定各截一次）")
    scr = Screen(state="panel")
    scr.run(lambda: bd.recover_scene(LOG, 1, context="ocr"))
    check("面板态一次 OCR 就返回", scr.ocr_calls == 1, scr.ocr_calls)

    scr2 = Screen(state="lounge")
    scr2.run(lambda: bd.recover_scene(LOG, 1, context="ocr2"))
    # 休息室一轮 = 场景判定 1 次 + 点返回后确认框再识别 1 次；离开后主界面一轮 1 次
    check("休息室恢复全程 OCR 次数 ≤5", scr2.ocr_calls <= 5, scr2.ocr_calls)


# ── 6/7 证据落库 ──────────────────────────────────────────────────
def test_unknown_scene_evidence():
    print("[6] 未知界面：落一条证据并返回 unknown（下次照图加登记）")
    scr = Screen(state="blank")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="未知测试"))
    check("状态 unknown", state == "unknown", state)
    check("零动作", acted is False and not scr.clicks, (acted, scr.clicks))
    check("落了证据记录", any(s == "场景恢复:未知测试" for s, _ in scr.failures), scr.failures)
    detail = scr.failures[0][1] if scr.failures else ""
    check("证据里带当帧文字", "未知界面元素" in detail, detail)


def test_stuck_scene_evidence():
    print("[7] 场景反复退不出去：证据 + scene:<名称>，不无限点")
    scr = Screen(state="lounge", leave_works=False)
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="卡休息室"))
    check("状态 scene:休息室", state == "scene:休息室", state)
    check("做过动作", acted is True, acted)
    check("点击次数有界", len(scr.clicks) <= 2 * bd.SCENE_RECOVERY_ROUNDS, scr.clicks)
    check("落了反复失败证据", any("反复退出失败" in d for _, d in scr.failures), scr.failures)
    check("没有 ESC 空转", scr.esc == 0, scr.esc)


# ── 4.9 2026-11-13：好友页登记（#282 取证驱动） ───────────────────
def test_friend_page_20261113():
    print("[4.9] 好友页：detector ≥2 独有词，退出点左上「返回」")
    scr = Screen(state="friend")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-friend"))
    check("friend → 状态 main", state == "main", state)
    check("friend 点了左上返回", BACK_XY in scr.clicks, scr.clicks)
    check("friend 零 ESC", scr.esc == 0, scr.esc)

    # 单一「好友列表」不许命中（别的页面可能同名词，铁律 ≥2 证据）
    only_list = [{"text": "好友列表", "confidence": 0.9, "center": (233, 167)}]
    rule, _ = bd._match_scene_rule(LOG, 1, only_list)
    check("只有「好友列表」不判好友页",
          rule is None or rule["name"] != "好友页", rule["name"] if rule else None)
    # OCR 截字变体也要能凑满双证据：好友列表 + 键领取/赠送
    real_frame = [{"text": "好友列表", "confidence": 0.9, "center": (233, 167)},
                  {"text": "键领取/赠送", "confidence": 0.95, "center": (1734, 55)},
                  {"text": "今日赠礼", "confidence": 0.9, "center": (400, 300)}]
    rule2, _ = bd._match_scene_rule(LOG, 1, real_frame)
    check("真实取证帧（含截字变体）判好友页",
          rule2 is not None and rule2["name"] == "好友页",
          rule2["name"] if rule2 else None)
    check("好友页登记在规则表末尾", bd.SCENE_RULES[-1]["name"] == "好友页",
          [r["name"] for r in bd.SCENE_RULES])


# ── 4.10 2026-11-22：邮件/公告面板（自动化盲点误开也能自动退出） ───
def test_mail_panel_20261122():
    print("[4.10] 邮件/公告面板：盲点误开也能自动退出（#447/#456 取证）")
    scr = Screen(state="mail")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-mail"))
    check("mail → 状态 main", state == "main", state)
    check("mail 点面板右上 X → 回主界面", MAIL_CLOSE_XY in scr.clicks, scr.clicks)
    check("mail 零 ESC", scr.esc == 0, scr.esc)
    check("mail 做过动作", acted is True, acted)

    frame = [{"text": t, "confidence": 0.95, "center": xy}
             for t, xy in MAIL_FRAME_TEXTS.items()]
    rule, _hit = bd._match_scene_rule(LOG, 1, frame)
    check("真实取证帧（#456 的 19 个区域）判邮件/公告面板",
          rule is not None and rule["name"] == "邮件/公告面板",
          rule["name"] if rule else None)

    # 页面判定铁律：单个「已签收」太泛，不判邮件面板
    only_signed = [{"text": "已签收", "confidence": 0.95, "center": (1700, 300)}]
    rule2, _ = bd._match_scene_rule(LOG, 1, only_signed)
    check("只有「已签收」不判邮件/公告面板",
          rule2 is None or rule2["name"] != "邮件/公告面板", rule2["name"] if rule2 else None)
    check("特征表 ≥2 个独有词（配合 detector 双证据）",
          len(bd.MAIL_PANEL_MARKERS) >= 2, bd.MAIL_PANEL_MARKERS)
    check("退出点的是面板右上 X 比例点",
          bd.MAIL_PANEL_CLOSE == (0.938, 0.19), bd.MAIL_PANEL_CLOSE)



# ── 4.11 2026-11-27 新登记：战斗结算 / 外勤作战中心 ────────────────
def test_battle_result_and_outer_combat_20261127():
    print("[4.11] 战斗结算 / 外勤作战中心：失败取证驱动补登记（#522/#524）")
    # 页面判定铁律：「任务完成+执行官等级」可能在别处同现，没战利品证据不判结算页
    weak = [
        {"text": "任务完成", "confidence": 1.0, "center": (0, 0)},
        {"text": "执行官等级", "confidence": 1.0, "center": (0, 0)},
    ]
    check("无战利品/连战证据不判战斗结算", bd._battle_result_hit(LOG, 1, weak) is None,
          bd._battle_result_hit(LOG, 1, weak))

    battle_frame = [
        {"text": t, "confidence": 0.95, "center": xy}
        for t, xy in {
            "任务完成": (414, 159), "执行官等级": (228, 240), "100": (140, 280),
            "经验值+450": (310, 280), "获得战利品": (240, 330),
            "第1次": (150, 440), "第2次": (150, 540),
        }.items()
    ]
    rule, _hit = bd._match_scene_rule(LOG, 1, battle_frame)
    check("真实取证帧（#522 的 7 个区域）判战斗结算",
          rule is not None and rule["name"] == "战斗结算",
          rule["name"] if rule else None)

    # 结算页左上没有「返回」，退出 = ESC 一次（22:49:27 实测）
    scr = Screen(state="battle_result")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-battle-result"))
    check("battle_result → 状态 main", state == "main", state)
    check("battle_result ESC 一次退关", scr.esc == 1, scr.esc)
    check("battle_result 不做点击", scr.clicks == [], scr.clicks)
    check("battle_result 做过动作", acted is True, acted)

    # 任务列表同名行（联合训练场/物资筹备/拟合回归）不能误判外勤作战中心
    panel_words = [
        {"text": "联合训练场", "confidence": 1.0, "center": (0, 0)},
        {"text": "物资筹备", "confidence": 1.0, "center": (0, 0)},
        {"text": "拟合回归", "confidence": 1.0, "center": (0, 0)},
    ]
    check("任务列表同名行不误判外勤作战中心", bd._outer_combat_hit(LOG, 1, panel_words) is None,
          bd._outer_combat_hit(LOG, 1, panel_words))

    outer_frame = [
        {"text": t, "confidence": 0.95, "center": xy}
        for t, xy in {
            "物资筹备": (75, 75), "定向物资保障": (300, 77), "自由贸易": (425, 77),
            "显影行动": (557, 77), "光刻协议": (688, 77), "新质领域": (820, 77),
            "漫巡回忆": (312, 190), "队长养成": (290, 280), "卓越道路": (320, 280),
            "分进合击战": (1280, 340), "思维演绎": (230, 405),
            "外勤作战中心": (1390, 455), "联合训练场": (1140, 550),
            "天隙勘测": (1120, 620), "拟合回归": (1090, 700),
            "战斗教学": (1400, 800),
        }.items()
    ]
    rule2, _ = bd._match_scene_rule(LOG, 1, outer_frame)
    check("真实取证帧（#524 的 16 个关键区域）判外勤作战中心",
          rule2 is not None and rule2["name"] == "外勤作战中心",
          rule2["name"] if rule2 else None)
    check("外勤作战中心特征避开任务行同名词",
          "联合训练场" not in bd.OUTER_COMBAT_MARKERS and "物资筹备" not in bd.OUTER_COMBAT_MARKERS,
          bd.OUTER_COMBAT_MARKERS)

    scr = Screen(state="outer_combat")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-outer-combat"))
    check("outer_combat → 状态 main", state == "main", state)
    check("outer_combat ESC 一次回主界面", scr.esc == 1, scr.esc)
    check("outer_combat 不做点击", scr.clicks == [], scr.clicks)



# ── 4.9 2026-11-28 #535：快速战斗设置弹窗 + 关卡页登记 ─────────────
def test_quick_battle_dialog_20261128():
    print("[4.9] #535：结算 ESC 后自动重弹的快速战斗设置窗、取消后的关卡页")
    # 真帧（#535 当帧 OCR 原样）双证据命中弹窗规则
    real = [{"text": "快速战斗设置E-10", "confidence": 1.0, "center": (578, 189)},
            {"text": "当前关卡掉落信息", "confidence": 1.0, "center": (959, 248)},
            {"text": "指定次数", "confidence": 1.0, "center": (955, 588)},
            {"text": "取消", "confidence": 1.0, "center": CANCEL_XY}]
    rule, _ = bd._match_scene_rule(LOG, 1, real)
    check("弹窗真帧命中「快速战斗设置」",
          rule is not None and rule["name"] == "快速战斗设置", rule["name"] if rule else None)

    # 双证据闸：只有标题字样、弹窗内容字段漏读时不认领（防错挂到无关帧）
    title_only = [{"text": "快速战斗设置", "confidence": 0.9, "center": (959, 440)}]
    rule_t, _ = bd._match_scene_rule(LOG, 1, title_only)
    check("只有标题没字段不判弹窗", rule_t is None, rule_t["name"] if rule_t else None)

    # 关卡页负样本：弹窗帧没有「进入关卡」，关卡页规则不许抢弹窗
    dialog_minus_title = [{"text": "快速战斗", "confidence": 1.0, "center": (1504, 962)},
                          {"text": "行动力685/240", "confidence": 1.0, "center": (902, 506)}]
    rule_d, _ = bd._match_scene_rule(LOG, 1, dialog_minus_title)
    check("关卡页按钮词「快速战斗+行动力」不判弹窗也不判关卡页", rule_d is None,
          rule_d["name"] if rule_d else None)

    # 关卡页双词才认领（单词会串）
    stage_one = [{"text": "进入关卡", "confidence": 1.0, "center": (1713, 962)}]
    rule_s1, _ = bd._match_scene_rule(LOG, 1, stage_one)
    check("只有「进入关卡」不判关卡页", rule_s1 is None, rule_s1["name"] if rule_s1 else None)
    stage_full = [{"text": "进入关卡", "confidence": 1.0, "center": (1713, 962)},
                  {"text": "行动力685/240", "confidence": 1.0, "center": (902, 506)},
                  {"text": "返回", "confidence": 1.0, "center": BACK_XY}]
    rule_s2, _ = bd._match_scene_rule(LOG, 1, stage_full)
    check("进入关卡+行动力 → 判关卡页",
          rule_s2 is not None and rule_s2["name"] == "关卡页", rule_s2["name"] if rule_s2 else None)

    # 结算页不串：#522 结算帧文字仍命中「战斗结算」，不被新规则抢走
    battle = [{"text": "任务完成", "confidence": 1.0, "center": (414, 159)},
              {"text": "获得战利品", "confidence": 1.0, "center": (240, 330)},
              {"text": "第1次", "confidence": 1.0, "center": (150, 440)}]
    rule_b, _ = bd._match_scene_rule(LOG, 1, battle)
    check("结算页仍判「战斗结算」",
          rule_b is not None and rule_b["name"] == "战斗结算", rule_b["name"] if rule_b else None)

    # 全链：弹窗点取消 → 关卡页点左上返回 → 任务面板（对应 15:34:54→15:35:11 实际链路）
    scr = Screen(state="quick_battle_dialog")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 4, context="t-qbd"))
    check("弹窗→取消→关卡页→返回→面板 全链", state == "panel", state)
    check("做过动作", acted is True, acted)
    check("点击序列＝取消→左上返回", scr.clicks == [CANCEL_XY, BACK_XY], scr.clicks)
    check("全程零 ESC", scr.esc == 0, scr.esc)
    check("证据零落证", scr.failures == [], scr.failures)


# ── 4.10 2026-11-30 #560/#561：回声猎区战败回到的战斗布阵页 ─────────
def test_echo_battle_deploy_20261130():
    print("[4.10] #560/#561：战斗布阵页（开始战斗+属性栏，点屏显 Esc 退场）")
    scr = Screen(state="battle_deploy")
    frame = scr.ocr(LOG, 1)
    rule, _ = bd._match_scene_rule(LOG, 1, frame)
    check("真帧命中「战斗布阵页」",
          rule is not None and rule["name"] == "战斗布阵页", rule["name"] if rule else None)

    only_button = [{"text": "开始战斗", "confidence": 1.0, "center": (1746, 980)}]
    rule_b, _ = bd._match_scene_rule(LOG, 1, only_button)
    check("只有「开始战斗」不判布阵页（防拟合布阵页误挂）", rule_b is None,
          rule_b["name"] if rule_b else None)

    stage = [{"text": "进入关卡", "confidence": 1.0, "center": (1713, 962)},
             {"text": "行动力", "confidence": 1.0, "center": (733, 531)},
             {"text": "返回", "confidence": 1.0, "center": BACK_XY}]
    rule_s, _ = bd._match_scene_rule(LOG, 1, stage)
    check("关卡页不被布阵页抢走",
          rule_s is not None and rule_s["name"] == "关卡页", rule_s["name"] if rule_s else None)

    state, acted = scr.run(lambda: bd.recover_scene(LOG, 2, context="t-echo-deploy"))
    check("布阵页 → 点屏显 Esc → 主界面", state == "main", state)
    check("做过动作", acted is True, acted)
    check("点击＝屏显 Esc", scr.clicks == [DEPLOY_ESC_XY], scr.clicks)
    check("不按键盘 ESC", scr.esc == 0, scr.esc)


# ── 4.12 2026-12-01 #582/#583：战斗内设置面板 ─────────────────────
def test_battle_settings_20261201():
    print("[4.12] #582/#583：战斗内设置面板（离开战斗+面板独有词双证据，点「离开战斗」退场）")
    # 真帧（#582 当帧 OCR 原样摘录）双证据命中
    real = [{"text": "X", "confidence": 0.96, "center": (1787, 218)},
            {"text": "游戏版本：1.0.2.1112 (DirectX 12)", "confidence": 0.99, "center": (1427, 231)},
            {"text": "基础", "confidence": 1.0, "center": (183, 296)},
            {"text": "主音量", "confidence": 1.0, "center": (508, 299)},
            {"text": "声音", "confidence": 0.97, "center": (223, 517)},
            {"text": "后台静音", "confidence": 1.0, "center": (523, 743)},
            {"text": "离开战斗", "confidence": 1.0, "center": LEAVE_XY},
            {"text": "确认设置", "confidence": 1.0, "center": (1474, 886)}]
    rule, _hit = bd._match_scene_rule(LOG, 1, real)
    check("真帧命中「战斗内设置面板」",
          rule is not None and rule["name"] == "战斗内设置面板",
          rule["name"] if rule else None)

    # 双证据闸：只有「离开战斗」单词不许认领（防战斗 UI 同名按钮串场）
    only_leave = [{"text": "离开战斗", "confidence": 1.0, "center": LEAVE_XY}]
    rule_l, _ = bd._match_scene_rule(LOG, 1, only_leave)
    check("只有「离开战斗」不判设置面板", rule_l is None,
          rule_l["name"] if rule_l else None)

    # 主界面设置页同框音量词但没有「离开战斗」也不许认领
    main_settings = [{"text": "主音量", "confidence": 1.0, "center": (508, 299)},
                     {"text": "游戏版本：1.0.2.1112", "confidence": 0.99, "center": (1427, 231)},
                     {"text": "确认设置", "confidence": 1.0, "center": (1474, 886)}]
    rule_m, _ = bd._match_scene_rule(LOG, 1, main_settings)
    check("无「离开战斗」的主设置页不判战斗内面板", rule_m is None,
          rule_m["name"] if rule_m else None)

    # 布阵页帧（无面板词）不被新规则抢走：仍判「战斗布阵页」
    scr0 = Screen(state="battle_deploy")
    frame0 = scr0.ocr(LOG, 1)
    rule_d, _ = bd._match_scene_rule(LOG, 1, frame0)
    check("布阵页仍判「战斗布阵页」（面板规则不抢）",
          rule_d is not None and rule_d["name"] == "战斗布阵页",
          rule_d["name"] if rule_d else None)

    # 退场主链：点「离开战斗」→ 直回主界面，零 ESC
    scr = Screen(state="battle_settings")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 2, context="t-battle-settings"))
    check("设置面板 → 点离开战斗 → main", state == "main", state)
    check("点击＝离开战斗按钮", scr.clicks == [LEAVE_XY], scr.clicks)
    check("零 ESC", scr.esc == 0, scr.esc)
    check("做过动作", acted is True, acted)

    # 带确认框变体：离开战斗 → 确认框 → main
    scr2 = Screen(state="battle_settings", leave_confirm=True)
    state2, acted2 = scr2.run(lambda: bd.recover_scene(LOG, 2, context="t-battle-settings-confirm"))
    check("确认框变体 → main", state2 == "main", state2)
    check("点击＝离开战斗→确认", scr2.clicks == [LEAVE_XY, CONFIRM_XY], scr2.clicks)
    check("确认框变体零 ESC", scr2.esc == 0, scr2.esc)


# ── 4.13 2026-12-03 #603/#604、#636/#637：角色试玩编队页 ────────────
def test_trial_team_page_20261203():
    print("[4.13] 角色试玩编队页（作战开始+编队队长双证据，点左上「返回」退场）")
    # 生产当帧 OCR 原样（data/artifacts/flow_failures/20261203_203916_*_ocr.jpg
    # 实测：作战开始 1.00 @(1579,1002)、三编队队长三 0.93 @(312,300)）
    real = [
        {"text": "返回", "confidence": 1.0, "center": BACK_XY},
        {"text": "三编队队长三", "confidence": 0.93, "center": (312, 300)},
        {"text": "品详细属性", "confidence": 0.97, "center": (1737, 52)},
        {"text": "作战开始", "confidence": 1.0, "center": (1579, 1002)},
        {"text": "长按同调者可查看详情", "confidence": 1.0, "center": (355, 849)},
        {"text": "言雀", "confidence": 1.0, "center": (544, 404)},
        {"text": "系统锁定", "confidence": 1.0, "center": (1270, 407)},
    ]
    rule, _hit = bd._match_scene_rule(LOG, 1, real)
    check("真帧命中「角色试玩编队页」",
          rule is not None and rule["name"] == "角色试玩编队页",
          rule["name"] if rule else None)

    # 铁律双证据：只有「作战开始」不许认领（拟合布阵页也有同名按钮）
    only_go = [{"text": "作战开始", "confidence": 1.0, "center": (1579, 1002)}]
    rule_go, _ = bd._match_scene_rule(LOG, 1, only_go)
    check("只有「作战开始」不判角色试玩编队页",
          rule_go is None or rule_go["name"] != "角色试玩编队页",
          rule_go["name"] if rule_go else None)
    only_leader = [{"text": "编队队长", "confidence": 0.9, "center": (312, 300)}]
    rule_l, _ = bd._match_scene_rule(LOG, 1, only_leader)
    check("只有「编队队长」不判角色试玩编队页",
          rule_l is None or rule_l["name"] != "角色试玩编队页",
          rule_l["name"] if rule_l else None)

    # 不串页：敌方布阵页是「开始战斗」、关卡页是「进入关卡」
    deploy = [{"text": "开始战斗", "confidence": 1.0, "center": (1746, 980)},
              {"text": "编队队长", "confidence": 0.9, "center": (312, 300)}]
    rule_d, _ = bd._match_scene_rule(LOG, 1, deploy)
    check("「开始战斗」帧不被编队页抢走",
          rule_d is None or rule_d["name"] != "角色试玩编队页",
          rule_d["name"] if rule_d else None)

    # 退出：点左上「返回」，零 ESC（编队页吃得到「返回」，不该再靠兜底 ESC）
    scr = Screen(state="trial_team")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-trial-team"))
    check("编队页点左上「返回」", scr.clicks == [BACK_XY], scr.clicks)
    check("编队页零 ESC", scr.esc == 0, scr.esc)
    check("编队页做过动作", acted is True, acted)
    # 返回后落回试玩关卡页——那页没有「作战开始/编队队长」，不在本登记表，
    # 如实报 unknown 交回调用方兜底（不假装恢复到主界面）
    check("返回后的试玩页如实报 unknown（不假装成功）", state == "unknown", state)


# ── 4.14 2026-12-05 #664/#665：角色技能介绍浮层 + 两个次生误命中 ──────
def test_skill_intro_20261205():
    print("[4.14] 12-05 #664/#665：技能介绍浮层（异核技能+主动/自动技能，点右上 X）")
    # 生产当帧（#665 的 8 个文本区域，原样抄录）
    real = [
        {"text": "言雀", "confidence": 1.0, "center": (815, 371)},
        {"text": "战术家(输出・控场)", "confidence": 0.93, "center": (908, 448)},
        {"text": "主动技能「呜呜风暴」带有牵引效果", "confidence": 0.98, "center": (989, 542)},
        {"text": "自动技能可造成雷元素范围伤害，并在目标周围生成「不规则星芒",
         "confidence": 1.0, "center": (1163, 639)},
        {"text": "异核技能可拦截范围内的投射物，并摧毁范围内的所有敌方屏障",
         "confidence": 0.99, "center": (1146, 687)},
        {"text": "303-51-20046", "confidence": 1.0, "center": (1792, 1068)},
    ]
    rule, _hit = bd._match_scene_rule(LOG, 1, real)
    check("真帧命中「角色技能介绍浮层」",
          rule is not None and rule["name"] == "角色技能介绍浮层",
          rule["name"] if rule else None)

    # 铁律双证据：任务列表「异核技能」行 / 布阵页「主动技能」提示都不许认领
    task_row = [{"text": "同调者的任意非异核技能升级1次", "confidence": 1.0,
                 "center": (1200, 400)}]
    check("任务列表「异核技能」单行不判浮层", bd._skill_intro_hit(LOG, 1, task_row) is None,
          bd._skill_intro_hit(LOG, 1, task_row))
    # 布阵页「主动技能」提示不判浮层
    deploy = [{"text": "6/10 施放主动技能后触发", "confidence": 0.99, "center": (200, 430)},
              {"text": "开始战斗", "confidence": 1.0, "center": (1746, 980)},
              {"text": "体质", "confidence": 1.0, "center": (1100, 45)},
              {"text": "防御", "confidence": 1.0, "center": (1290, 45)}]
    check("布阵页「主动技能」提示不判浮层", bd._skill_intro_hit(LOG, 1, deploy) is None,
          bd._skill_intro_hit(LOG, 1, deploy))

    # 2026-12-24 #1018：烙痕详情「技能同调」页签正文同时含「异核技能」+「主动技能」，
    # 必须被互斥闸排除，交由后续「烙痕详情」规则点左上「返回」退出。
    memory_synchro = [
        {"text": "返回", "confidence": 1.0, "center": (192, 50)},
        {"text": "基础属性", "confidence": 1.0, "center": (1044, 50)},
        {"text": "漫巡属性", "confidence": 1.0, "center": (1220, 50)},
        {"text": "漫巡技能", "confidence": 1.0, "center": (1395, 50)},
        {"text": "烙痕唤醒", "confidence": 0.93, "center": (1565, 50)},
        {"text": "技能同调", "confidence": 1.0, "center": (1735, 50)},
        {"text": "【星霜螺旋】技能冷却时间降至10秒，且每次施放异核技能", "confidence": 1.0, "center": (1485, 315)},
        {"text": "【集合，小鸟骑士团！】后回复1次主动技能【星霜螺旋】", "confidence": 1.0, "center": (1470, 336)},
        {"text": "强化烙痕", "confidence": 0.94, "center": (1547, 995)},
        {"text": "25000001", "confidence": 1.0, "center": (1661, 1068)},
    ]
    check("烙痕详情「技能同调」页签不判浮层", bd._skill_intro_hit(LOG, 1, memory_synchro) is None,
          bd._skill_intro_hit(LOG, 1, memory_synchro))
    rule_mem, _ = bd._match_scene_rule(LOG, 1, memory_synchro)
    check("烙痕详情「技能同调」页签命中「烙痕详情」",
          rule_mem is not None and rule_mem["name"] == "烙痕详情",
          rule_mem["name"] if rule_mem else None)
    for excl in bd.SKILL_INTRO_EXCLUDE_MARKERS:
        mixed = [
            {"text": "异核技能说明", "confidence": 0.99, "center": (1100, 650)},
            {"text": "主动技能说明", "confidence": 0.99, "center": (1100, 550)},
            {"text": excl, "confidence": 0.95, "center": (1500, 50)},
        ]
        check(f"互斥词「{excl}」排除角色技能介绍浮层",
              bd._skill_intro_hit(LOG, 1, mixed) is None,
              bd._skill_intro_hit(LOG, 1, mixed))

    # 退出：模板命中右上 X，零 ESC，关掉后不再挡路
    scr = Screen(state="skill_intro")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-skill-intro"))
    check("浮层点右上 X 关闭", scr.clicks == [SKILL_CLOSE_XY], scr.clicks)
    check("浮层零 ESC", scr.esc == 0, scr.esc)
    check("浮层做过动作", acted is True, acted)
    check("关闭浮层后回到主界面", state == "main", state)

    # 次生 bug①（#665 实锤）：设置面板「显示」页签不许被反向包含判成活动公告
    settings = [{"text": "显示", "confidence": 0.95, "center": (183, 517)},
                {"text": "图像", "confidence": 1.0, "center": (183, 407)}]
    rule_a, _ = bd._match_scene_rule(LOG, 1, settings)
    check("设置面板「显示」不判活动公告",
          rule_a is None or rule_a["name"] != "活动公告",
          rule_a["name"] if rule_a else None)

    # 次生 bug②（#665 实锤）：确认框正文「确定离开当前战斗吗？」不许当按钮
    scr2 = Screen(state="battle_settings", leave_confirm=True)
    state2, acted2 = scr2.run(lambda: bd.recover_scene(LOG, 2, context="t-skill-intro-confirm"))
    check("正文带「确定」的确认框仍收敛到 main", state2 == "main", state2)
    check("点的是「离开战斗」按钮而不是正文",
          scr2.clicks == [LEAVE_XY, CONFIRM_XY], scr2.clicks)
    check("确认框变体零 ESC", scr2.esc == 0, scr2.esc)


# ── 4.15 2026-12-08 #704：角色特性介绍弹窗（技能浮层姊妹弹窗）─────
def test_trait_intro_20261208():
    print("[4.15] 12-08 #704：特性介绍弹窗（职业名+机制词双证据，X 与技能浮层同位右上）")
    # 生产当帧（#704 的 9 个文本区域，原样抄录）：试玩链与每日场景恢复同帧双双不认
    real = [
        {"text": "司旸", "confidence": 1.0, "center": (390, 330)},
        {"text": "游徒", "confidence": 1.0, "center": (390, 400)},
        {"text": "输出·爆发·元素区域", "confidence": 0.93, "center": (620, 400)},
        {"text": "每隔一段时间可施放「雷之界域」，视为雷元素区域可触发元素反应",
         "confidence": 0.95, "center": (430, 470)},
        {"text": "主动技能连击时可获得护盾，并回复异核充能", "confidence": 0.97, "center": (430, 520)},
        {"text": "异核可降低目标雷元素抗性，并提高自身伤害", "confidence": 0.98, "center": (430, 570)},
        {"text": "触发元素反应时可获得护盾，拥有护盾时提高额外攻击力", "confidence": 0.96, "center": (430, 620)},
        {"text": "24919904", "confidence": 1.0, "center": (1660, 1068)},
        {"text": "305-33-20008", "confidence": 1.0, "center": (1792, 1068)},
    ]
    rule, _hit = bd._match_scene_rule(LOG, 1, real)
    check("真帧命中「角色特性介绍弹窗」",
          rule is not None and rule["name"] == "角色特性介绍弹窗",
          rule["name"] if rule else None)

    # 铁律双证据：职业名/机制词单词不许认领（任务行「异核技能」/其它页职业名）
    only_job = [{"text": "游徒", "confidence": 1.0, "center": (390, 400)},
                {"text": "游徒可切换形态", "confidence": 1.0, "center": (390, 430)}]
    check("只有「游徒」不判特性弹窗", bd._trait_intro_hit(LOG, 1, only_job) is None,
          bd._trait_intro_hit(LOG, 1, only_job))
    only_core = [{"text": "异核可降低目标雷元素抗性", "confidence": 1.0, "center": (430, 570)}]
    check("只有「异核」不判特性弹窗（编队页/任务行同词）",
          bd._trait_intro_hit(LOG, 1, only_core) is None,
          bd._trait_intro_hit(LOG, 1, only_core))

    # 排除词互斥：编队页/试玩页/技能浮层帧不许被特性弹窗判据认领
    team_like = [{"text": "作战开始", "confidence": 1.0, "center": (1700, 990)},
                 {"text": "编队队长", "confidence": 0.93, "center": (193, 50)},
                 {"text": "游徒", "confidence": 1.0, "center": (390, 400)},
                 {"text": "异核可提升属性", "confidence": 1.0, "center": (430, 570)}]
    check("编队页带「游徒+异核」不判特性弹窗（排除词）",
          bd._trait_intro_hit(LOG, 1, team_like) is None,
          bd._trait_intro_hit(LOG, 1, team_like))
    trial_like = [{"text": "开始试玩", "confidence": 1.0, "center": (1600, 850)},
                  {"text": "体验角色完成关卡领取奖励", "confidence": 1.0, "center": (700, 600)},
                  {"text": "游徒", "confidence": 1.0, "center": (1400, 540)},
                  {"text": "异核可降低目标雷元素抗性", "confidence": 1.0, "center": (430, 570)}]
    check("试玩页带「游徒+异核」不判特性弹窗（排除词）",
          bd._trait_intro_hit(LOG, 1, trial_like) is None,
          bd._trait_intro_hit(LOG, 1, trial_like))
    skill_like = [{"text": "异核技能可拦截范围内的投射物", "confidence": 1.0, "center": (1146, 687)},
                  {"text": "主动技能「呜呜风暴」带有牵引效果", "confidence": 1.0, "center": (989, 542)}]
    check("技能浮层帧不判特性弹窗（两族互斥）",
          bd._trait_intro_hit(LOG, 1, skill_like) is None,
          bd._trait_intro_hit(LOG, 1, skill_like))

    # 2026-12-24 #1019：崔远之特性弹窗自带「异核技能」描述但无主动/自动技能，
    # 旧的裸排除词「异核技能」会把它误拦；现改调 _skill_intro_hit 互斥，
    # 技能浮层让路给技能规则，特性弹窗正常命中，且烙痕详情页仍被排除。
    cui_trait = [
        {"text": "崔远之", "confidence": 1.0, "center": (834, 310)},
        {"text": "游徒", "confidence": 1.0, "center": (808, 376)},
        {"text": "(输出·爆发)", "confidence": 0.98, "center": (966, 376)},
        {"text": "拥有较强的爆发输出能力", "confidence": 1.0, "center": (924, 456)},
        {"text": "可积攒“恶念”进入鬼手强化的形态，大幅提高自身伤害能力", "confidence": 1.0, "center": (1132, 498)},
        {"text": "【鬼枪上膛】/【生死予夺】技能形态下“恶念”随时间消耗", "confidence": 0.99, "center": (1132, 538)},
        {"text": "异核技能造成高额伤害，并在一段时间内不消耗“恶念”", "confidence": 0.99, "center": (1096, 580)},
        {"text": "25000001", "confidence": 1.0, "center": (1660, 1068)},
    ]
    check("#1019 崔远之帧不判技能浮层（无主动/自动技能）",
          bd._skill_intro_hit(LOG, 1, cui_trait) is None,
          bd._skill_intro_hit(LOG, 1, cui_trait))
    rule_cui, _ = bd._match_scene_rule(LOG, 1, cui_trait)
    check("#1019 崔远之帧命中「角色特性介绍弹窗」",
          rule_cui is not None and rule_cui["name"] == "角色特性介绍弹窗",
          rule_cui["name"] if rule_cui else None)

    ranger_skill = [
        {"text": "游徒", "confidence": 1.0, "center": (808, 376)},
        {"text": "主动技能造成范围伤害", "confidence": 0.98, "center": (989, 542)},
        {"text": "异核技能造成高额伤害", "confidence": 0.99, "center": (1096, 580)},
    ]
    check("游徒技能浮层帧仍不判特性弹窗（_skill_intro_hit 互斥）",
          bd._trait_intro_hit(LOG, 1, ranger_skill) is None,
          bd._trait_intro_hit(LOG, 1, ranger_skill))
    rule_rs, _ = bd._match_scene_rule(LOG, 1, ranger_skill)
    check("游徒技能浮层帧命中「角色技能介绍浮层」",
          rule_rs is not None and rule_rs["name"] == "角色技能介绍浮层",
          rule_rs["name"] if rule_rs else None)

    ranger_memory = [
        {"text": "游徒", "confidence": 1.0, "center": (808, 376)},
        {"text": "异核技能造成高额伤害", "confidence": 0.99, "center": (1096, 580)},
        {"text": "主动技能冷却时间缩短", "confidence": 0.99, "center": (1096, 540)},
        {"text": "强化烙痕", "confidence": 0.94, "center": (1547, 995)},
        {"text": "技能同调", "confidence": 1.0, "center": (1735, 50)},
        {"text": "烙痕唤醒", "confidence": 0.93, "center": (1565, 50)},
    ]
    check("带游徒+异核的烙痕详情页不判特性弹窗",
          bd._trait_intro_hit(LOG, 1, ranger_memory) is None,
          bd._trait_intro_hit(LOG, 1, ranger_memory))
    rule_rm, _ = bd._match_scene_rule(LOG, 1, ranger_memory)
    check("带游徒+异核的烙痕详情页命中「烙痕详情」",
          rule_rm is not None and rule_rm["name"] == "烙痕详情",
          rule_rm["name"] if rule_rm else None)

    # 退出：模板命中右上 X（#729 实测同位 (1548,348)），零 ESC，关掉后不再挡路
    scr = Screen(state="trait_intro")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-trait-intro"))
    check("弹窗点右上 X 关闭", scr.clicks == [TRAIT_CLOSE_XY], scr.clicks)
    check("弹窗零 ESC", scr.esc == 0, scr.esc)
    check("弹窗做过动作", acted is True, acted)
    check("关闭弹窗后回到主界面", state == "main", state)


# ── 4.16 2026-12-14 #810：拟合回归活动主页 ─────────────────────────
def test_fitting_home_20261214():
    print("[4.16] 12-14 #810：拟合回归活动主页（拟合开始+正文独有词，返回/ESC 两道退出）")
    # 生产当帧（#810 的 23 个区域，摘录关键行）：拟合跑完点「返回」没走掉，
    # 遮罩点掉后底下仍是这页，恢复认不出 → unknown 假失败。
    real = [
        {"text": "返回", "confidence": 1.0, "center": BACK_XY},
        {"text": "GD拟合回归", "confidence": 0.88, "center": (230, 130)},
        {"text": "本期词条", "confidence": 1.0, "center": (1310, 130)},
        {"text": "敌人的[极道精神]效果在本关内不", "confidence": 0.98, "center": (1530, 190)},
        {"text": "被动禁用", "confidence": 0.96, "center": (1310, 200)},
        {"text": "攻击充能", "confidence": 1.0, "center": (1310, 340)},
        {"text": "0奖励将在6天16小时43分后刷新", "confidence": 0.99, "center": (250, 505)},
        {"text": "本周累积波次 50/50", "confidence": 0.98, "center": (250, 605)},
        {"text": "已领 60/60", "confidence": 0.95, "center": (250, 663)},
        {"text": "本周最高波次 25", "confidence": 0.95, "center": (250, 735)},
        {"text": "拟合开始", "confidence": 1.0, "center": (1600, 822)},
        {"text": "24919904", "confidence": 1.0, "center": (1660, 1069)},
    ]
    rule, _hit = bd._match_scene_rule(LOG, 1, real)
    check("真帧命中「拟合回归主页」",
          rule is not None and rule["name"] == "拟合回归主页",
          rule["name"] if rule else None)

    # 铁律双证据：只有「拟合开始」按钮不许认领（别的页/浮层也可能读到半截字）
    only_btn = [{"text": "拟合开始", "confidence": 1.0, "center": (1600, 822)}]
    check("只有「拟合开始」不判拟合回归主页",
          bd._fitting_home_hit(LOG, 1, only_btn) is None,
          bd._fitting_home_hit(LOG, 1, only_btn))
    # 只有正文词、没有按钮也不许认领（暂停/遮挡帧只剩正文）
    only_body = [{"text": "本周累积波次 50/50", "confidence": 0.98, "center": (250, 605)}]
    check("只有正文词不判拟合回归主页",
          bd._fitting_home_hit(LOG, 1, only_body) is None,
          bd._fitting_home_hit(LOG, 1, only_body))

    # 负样本①：任务列表里的「拟合回归」任务行（外勤页/任务面板都有同名入口）
    task_row = [{"text": "拟合回归 0/2", "confidence": 1.0, "center": (1200, 400)},
                {"text": "累计活跃度", "confidence": 1.0, "center": ACTIVITY_XY}]
    rule_t, _ = bd._match_scene_rule(LOG, 1, task_row)
    check("任务列表「拟合回归」行不被判成拟合回归主页",
          rule_t is None or rule_t["name"] != "拟合回归主页",
          rule_t["name"] if rule_t else None)
    # 负样本②：#524 外勤作战中心帧里也有「拟合回归」入口，必须仍判外勤作战中心
    outer = [{"text": "外勤作战中心", "confidence": 1.0, "center": (1390, 455)},
             {"text": "拟合回归", "confidence": 1.0, "center": (1090, 700)},
             {"text": "天隙勘测", "confidence": 1.0, "center": (1120, 620)}]
    rule_o, _ = bd._match_scene_rule(LOG, 1, outer)
    check("外勤作战中心帧不被拟合回归主页抢走",
          rule_o is not None and rule_o["name"] == "外勤作战中心",
          rule_o["name"] if rule_o else None)

    # 页特征里不许出现「拟合回归」「返回」「已领」这类遍地都有的词
    check("页特征不含「拟合回归」（任务行/外勤地图同词）",
          all("拟合回归" not in m for m in bd.FITTING_HOME_MARKERS),
          bd.FITTING_HOME_MARKERS)
    check("页特征不含「返回」（遍地都是，只用来点退出）",
          all("返回" not in m for m in bd.FITTING_HOME_MARKERS),
          bd.FITTING_HOME_MARKERS)

    # 退出：点左上「返回」→ 主界面，零 ESC
    scr = Screen(state="fitting_home")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-fitting-home"))
    check("拟合回归主页点左上「返回」", scr.clicks == [BACK_XY], scr.clicks)
    check("拟合回归主页零 ESC（返回生效就不按）", scr.esc == 0, scr.esc)
    check("拟合回归主页做过动作", acted is True, acted)
    check("返回后回到主界面", state == "main", state)
    check("不落失败证据", scr.failures == [], scr.failures)

    # 变体：「返回」被 OCR 漏掉 → ESC 兜底（不盲点比例坐标）
    scr2 = Screen(state="fitting_home_no_back")
    state2, acted2 = scr2.run(lambda: bd.recover_scene(LOG, 1, context="t-fitting-home-no-back"))
    check("认不到「返回」时按 ESC 兜底", scr2.esc == 1, scr2.esc)
    check("认不到「返回」时不盲点", scr2.clicks == [], scr2.clicks)
    check("ESC 兜底后回到主界面", state2 == "main", state2)
    check("ESC 兜底不落失败证据", scr2.failures == [], scr2.failures)


# ── 8. 登记表顺序 ─────────────────────────────────────────────────
def test_rule_order():
    print("[8] 登记表顺序：面板特征优先，绝不在任务面板上点「返回」")
    check("规则顺序", [r["name"] for r in bd.SCENE_RULES] == ["加载过场", "活动公告", "过场遮罩", "战斗结算",
                                                              "战斗内设置面板",
                                                              "战斗布阵页",
                                                              "角色试玩编队页",
                                                              "角色技能介绍浮层",
                                                              "角色特性介绍弹窗",
                                                              "快速战斗设置", "关卡页",
                                                              "计划等级提升", "定巡之礼", "茶憩摘要", "关注特写",
                                                              "休息室", "烙痕详情", "烙痕列表", "茶憩房间",
                                                              "有猫零售", "邮件/公告面板", "外勤作战中心",
                                                              "拟合回归主页",
                                                              "好友页"],
          [r["name"] for r in bd.SCENE_RULES])
    check("休息室特征不含「午后茶憩」（任务行也有这四个字）",
          "午后茶憩" not in bd.REST_ROOM_MARKERS, bd.REST_ROOM_MARKERS)
    scr = Screen(state="lounge", panel_marker_too=True)
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1))
    check("同时能看到面板特征 → 判 panel 且零点击", state == "panel" and not scr.clicks, (state, scr.clicks))


# ── 9. 三个恢复入口都走登记表 ─────────────────────────────────────
def test_call_sites():
    print("[9] 三个恢复入口在休息室残留时的行为")
    scr = Screen(state="lounge")
    ok = scr.run(
        lambda: btasklist._return_to_task_panel(LOG, 1),
        extra={
            "_find_task_button": lambda logger, hwnd, stop_check=None: (TASK_BTN_XY, "ocr"),
            "_ensure_daily_tab": lambda logger, hwnd, stop_check=None: True,
        },
    )
    check("_return_to_task_panel 成功回面板", ok is True, ok)
    check("先离开休息室再点任务按钮",
          scr.clicks[:2] == [BACK_XY, CONFIRM_XY] and TASK_BTN_XY in scr.clicks, scr.clicks)
    check("全程零 ESC", scr.esc == 0, scr.esc)

    scr = Screen(state="lounge")
    ok = scr.run(lambda: bd._ensure_main_ui(LOG, 1))
    check("_ensure_main_ui 成功回主界面", ok is True, ok)
    check("点击＝返回→确认", scr.clicks == [BACK_XY, CONFIRM_XY], scr.clicks)
    check("没有按 ESC / 点关闭", scr.esc == 0, scr.esc)

    scr = Screen(state="lounge")
    opens = {"n": 0}

    def fake_open(logger, hwnd, stop_check=None):
        opens["n"] += 1
        if scr.state == "main":
            scr.click(*TASK_BTN_XY)
            return True
        return False        # 休息室里根本没有「任务」按钮

    ok = scr.run(
        lambda: btasklist._ensure_task_list_open(LOG, 1),
        extra={
            "_wait_task_list": lambda logger, hwnd, timeout=3.0, stop_check=None, snapshot=False: scr.state == "panel",
            "open_daily_task_list": fake_open,
        },
    )
    check("_ensure_task_list_open 最终拿到列表", ok is True, ok)
    check("休息室先被处理", BACK_XY in scr.clicks and CONFIRM_XY in scr.clicks, scr.clicks)
    check("重开次数有界", opens["n"] <= 3, opens)


# ── 10. 静态：旧的一次性场景函数已删除 ────────────────────────────
def test_cleanup():
    print("[10] 静态检查：登记表是唯一入口")
    for gone in ("_leave_rest_room", "_recover_scene_state", "_in_focus_mode", "_exit_focus_mode"):
        check(f"{gone} 已删除", not hasattr(bd, gone))
    check("休息室坐标来自截图",
          0.82 <= bhandlers.REST_ROOM_TEA_ENTRY[0] <= 0.95 and 0.76 <= bhandlers.REST_ROOM_TEA_ENTRY[1] <= 0.90,
          bhandlers.REST_ROOM_TEA_ENTRY)
    check("茶憩流程仍用休息室判定", hasattr(bd, "_in_rest_room"))
    # 2026-11-14 拆分：三个恢复入口分属 scene（_ensure_main_ui）与 tasklist
    # （_return_to_task_panel/_ensure_task_list_open），跨两个文件计数。
    src_scene = Path("src/game_auto/runtime/baijing_scene.py").read_text(encoding="utf-8")
    src_tasklist = Path("src/game_auto/runtime/baijing_tasklist.py").read_text(encoding="utf-8")
    n_calls = (src_scene.count("recover_scene(logger, hwnd")
               + src_tasklist.count("recover_scene(logger, hwnd"))
    check("三个入口都调用 recover_scene", n_calls >= 3, n_calls)


def test_loading_logo_first_char_20261206():
    print("[4.9] 12-06 #673 实锤：加载页 logo 首字认错（铂荆廊）也要认出来")
    # 生产当帧：中央 logo 认成「铂荆廊」+ 轮换提示 + 98% + 拉丁乱码。
    # 旧登记词全是「白X」开头，正向包含永远落空 → 连落两轮 unknown 假失败。
    # switch_after 复刻 16:32:22 的真实时序：连续两帧都在加载，随后加载完进主界面。
    scr = Screen(state="loading_cn_platinum", switch_after=4, next_state="main",
                 switch_from="loading_cn_platinum")
    state, acted = scr.run(lambda: bd.recover_scene(LOG, 1, context="t-loading-platinum"))
    check("首字认错仍命中「加载过场」并等到加载完成", state == "main" and acted is True,
          (state, acted))
    check("只等待零点击零 ESC", scr.clicks == [] and scr.esc == 0, (scr.clicks, scr.esc))
    check("不落失败证据", scr.failures == [], scr.failures)

    # 纯判定：形态闸的边界（需注入窗口区域，否则 region 过滤失效，闸形同虚设）
    gate = Screen(state="blank")
    gate.install()
    try:
        # 长句即便带「荆廊」尾字也不是 logo（长度闸）：固定页面上的说明长文本
        long_row = [{"text": "在回廊深处探索时叠加的荆廊印记会随时间消散", "confidence": 0.95,
                     "center": (960, 478)},
                    {"text": "98%", "confidence": 0.98, "center": (1797, 1022)}]
        rule, _ = bd._match_scene_rule(LOG, 1, long_row)
        check("长句不冒充中央 logo", rule is None or rule["name"] != "加载过场",
              rule["name"] if rule else None)

        # 中央带之外的同款短词不算数（别的页面角落也可能出现三字短词）
        off_center = [{"text": "铂荆廊", "confidence": 0.78, "center": (300, 1000)},
                      {"text": "98%", "confidence": 0.98, "center": (1797, 1022)}]
        rule_off, _ = bd._match_scene_rule(LOG, 1, off_center)
        check("中央带外的短词不判加载过场",
              rule_off is None or rule_off["name"] != "加载过场",
              rule_off["name"] if rule_off else None)

        # 只有 logo 没有进度 → 仍不判加载（组合闸的第二道）
        logo_only = [{"text": "铂荆廊", "confidence": 0.78, "center": (967, 478)}]
        rule_np, _ = bd._match_scene_rule(LOG, 1, logo_only)
        check("首字认错但没进度 → 不判加载过场",
              rule_np is None or rule_np["name"] != "加载过场",
              rule_np["name"] if rule_np else None)

        # 已实测的首字变体全部覆盖（日志统计：白 544 / 铂 50 / 自 33）
        for variant in ("白荆廊", "铂荆廊", "自荆廊", "白荆回廊", "白荆回廓"):
            frame = [{"text": variant, "confidence": 0.78, "center": (967, 478)},
                     {"text": "98%", "confidence": 0.98, "center": (1797, 1022)}]
            r, _ = bd._match_scene_rule(LOG, 1, frame)
            check(f"logo 变体「{variant}」判加载过场",
                  r is not None and r["name"] == "加载过场", r["name"] if r else None)
    finally:
        gate.restore()


def main():
    test_single_scenes()
    test_new_scenes_20261027()
    test_loading_and_claim_20261107()
    test_loading_cn_and_failure_detail_20261110()
    test_loading_logo_first_char_20261206()
    test_rounds_exhausted_not_failure_20261112()
    test_friend_page_20261113()
    test_mail_panel_20261122()
    test_battle_result_and_outer_combat_20261127()
    test_quick_battle_dialog_20261128()
    test_echo_battle_deploy_20261130()
    test_battle_settings_20261201()
    test_trial_team_page_20261203()
    test_skill_intro_20261205()
    test_trait_intro_20261208()
    test_fitting_home_20261214()
    test_event_announce_20261107()
    test_single_ocr_per_round()
    test_unknown_scene_evidence()
    test_stuck_scene_evidence()
    test_rule_order()
    test_call_sites()
    test_cleanup()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
