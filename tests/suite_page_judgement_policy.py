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
    # 2026-12-22 暖暖三段拆分：主世界判定下沉 nikki_common，晶石兑换/共鸣商店各自成文件
    ("nikki_common.py", "_is_main_world"): "主世界 HUD 专属标记 ≥2",
    ("nikki_calendar.py", "_is_stage_page"): "巅峰赛速报（专属弹窗）或搭配赛专属标记 ≥2",
    ("nikki_crystal_exchange.py", "_is_exchange_page"): "「晶石兑换」标题 AND 「本月限购」双证据",
    ("nikki_resonance_shop.py", "_is_shop_page"): "商城 AND 购物车两个标记",
    ("nikki_resonance_shop.py", "_is_resonance_page"): "两个共鸣页签标记",
    ("hsr_resin_craft.py", "_bag_visible"): "模板优先；OCR 只认左上角标题区（避开 ESC 菜单的背包按钮）",
    ("genshin_launcher.py", "_agreement_visible"): "协议专属长标题，或「同意」+「拒绝」双短按钮",
    ("baijing_scene.py", "_on_memory_detail_page"): "强化烙痕模板优先；OCR 限定按钮区域",
    ("qoder_claim.py", "_claim_button_visible"): "模板匹配（非 OCR 文本）",
    # 窗口诊断里的 EnumWindows 回调（统计可见窗口数），不是页面判定
    # （2026-12-27 窗口探测从 foreground_flow_runner 抽到 flow_process 后登记点随迁）
    ("flow_process.py", "_count_visible"): "诊断用回调：只数可见窗口个数供提示文案用，不参与任何页面/状态判定",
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
    # 2026-12-20 #948/#949/#950：主世界 HUD 在 OCR 里逐帧闪烁（等级行被拆成「99 +
    # (28)级」/「28)级」/整行漏检），而系统菜单压在主世界上时等级行照样读得到——
    # 所以主世界判定必须**先排除系统菜单**，再认 HUD 锚点或等级行（含拆框形态）。
    ("nshm_youli.py", "_is_main_world"): (
        "先排除 ESC 系统菜单（_is_esc_menu_page：菜单压在主世界 HUD 上，等级行照样读得到，但 F1/F4 会被它吃掉）；"
        "再认主世界 HUD 锚点 ≥2（跳跃/冲刺/上马/承影；与 runtime/nshm_launcher.py 主世界双帧确认同源）；"
        "HUD 键位提示淡出漏读时改认底部等级行「数字(数字)级」或被检测头拆框后剩下的「(数字)级」"
        "（nshm_launcher.is_main_level_line 同源；其它页面只有 86级/等级87可得/小镇已满级）"
    ),
    ("nshm_youli.py", "_is_esc_menu_page"): (
        "ESC 系统菜单专属词 ≥2（自断经脉/脱卡/扭蛋机/抽奶茶券），或功能宫格标签整词命中 ≥6"
        "（nshm_launcher.is_esc_menu 同源）；宫格按整词比（「任务」在战令页是页签标题、"
        "「副本」在青崖书是卡片名），非菜单页面宫格标签最多 2 个"
    ),
    ("nshm_youli.py", "_is_qingyashu_page"): "标题「青崖书」AND 内容标记 ≥1（活力/推荐/日课点进度/本周风云宝箱）；「风云令」不作标题证据",
    ("nshm_youli.py", "_is_youli_page"): "『游历』字样 AND 专属标记 ≥2（行囊设置/奖励领取/游历收益/风雅宋/离线交互），并先排除青崖书（该页推荐卡上同样写着「游历」且同屏有「领取」）",
    ("nshm_youli.py", "_is_town_page"): "专属标记 ≥2（总览/拜访好友/可招募/小镇生产效率/居民心事/集珍），并先排除游历页；词表刻意不含「小镇」（游历页左下也有同名页签）",
    ("nshm_youli.py", "_is_module_page"): "模块入口判据：游历页或小镇页任一命中即「已在模块内」（两页靠左下双页签互切，同一模块）；本身不单独当页面证据用，只用来决定「要不要先点卡片进模块」。2026-12-22 #984 起入口另有一条与页面无关的证据：左下双页签条（`_on_module_tabs`：区域限定 (0,0.70)-(0.30,1) + 竖排两字几何 + 短文本闸，两簇都命中）——页内按钮会随场景加载/浮层遮挡消失，页签条不会；它同样只当入口闸，不当页面证据（14 张实机帧矩阵见 tests/suite_nshm_module_tabs_20261222.py）",
    ("nshm_youli.py", "_is_show_item_page"): "双证据：标题「出示物品」AND 按钮整串「出示」（2 字，排除「出示物品」标题与「赔偿2000交子给樊掌柜」说明行）；2026-12-27 实机失败帧 #1075~#1079（data/artifacts/flow_failures/20261227_173615_NSHM_DAILY_游历后回看板_ocr.jpg），矩阵见 tests/suite_nshm_show_item_20261227.py",
    ("nshm_youli.py", "_is_consign_page"): "寄售/交易页专属标记 ≥2（寄售汇率/我的寄售/纹玉寄售/纹玉购买/汇率设置/寄售记录/当前最低汇率；刻意不收裸「寄售」二字）；2026-12-27 #1075 实机帧 6 条命中，用于「停在寄售/交易页按 ESC 回退（上限 CONSIGN_ESC_LIMIT=3）」的兜底判据，见 tests/suite_nshm_youli_option_guard_20261227.py",
    # 2026-12-16 逆水寒手游 日课看板（runtime/nshm_daily.py）：朋友圈子任务要判页，
    # 但「朋友圈」三个字长在青崖书推荐卡上，**不能**当判据（单词裸判会把看板认成
    # 朋友圈页）；改认朋友圈页独有的页签/排序词，≥2 条才判。
    ("nshm_daily_moments.py", "_is_moments_page"): "朋友圈页专属标记 ≥2（猜你喜欢/全服/本服/同城/按热度）；刻意不认「朋友圈」——那是青崖书推荐卡名，裸判会与看板互串",
    # 2026-12-17 逆水寒手游 日课看板「好感度（侠缘）」子任务（runtime/nshm_daily.py）：
    # 侠缘页 → 阿初 → 相会 → 赠礼 → 赠礼面板，三层页面各自 ≥2 专属标记，
    # 且「赠礼面板」必须先排掉阿初页（面板上的右侧列文字仍可见）；
    # 「好感度」「相会」「赠礼」这类词都长在别的层上，一律不作单词裸判。
    ("nshm_daily_favor.py", "_is_xiaoyuan_page"): "侠缘（联系人）页专属标记 ≥2（江湖友人/异世友人/萍踪/门客/相会）；刻意不认「好感度」——那是青崖书推荐卡名",
    ("nshm_daily_favor.py", "_is_favor_page"): "相会后的阿初页：右侧动作列 +「手记」≥2（闲谈/同游/寻访/邀访/手记/知交树），并先排除赠礼面板（面板上右侧列仍可见）",
    ("nshm_daily_favor.py", "_is_gift_page"): "赠礼面板专属标记 ≥2（喜好笔记/长按查看物品描述/赠礼次数/品质）；「赠礼」二字在阿初页右侧按钮上也有，不作判据",
    # 2026-12-13 逆水寒手游 日课看板「拍照」子任务（runtime/nshm_daily.py）：
    # 拍照模式与拍照结果海报是两层不同页面，必须互相排除；青崖书推荐区就摆着
    # 「拍照」卡名，所以两页都刻意不认「拍照」这个字。拍照模式左侧竖排页签
    # （模板/滤镜/动作/画面/灯光）是通用词，**不入词表**。
    ("nshm_daily_photo.py", "_is_photo_page"): "拍照模式专属标记 ≥2（镜头移动/镜头距离/镜头旋转/影棚/街拍）；刻意不认「拍照」——那是青崖书推荐卡名，左侧竖排页签词也不作判据",
    ("nshm_daily_photo.py", "_is_photo_result_page"): "拍照结果海报专属标记 ≥2（恭喜获得/点击空白处关闭/角色信息/游戏图标/一键美化）；单认「恭喜获得」不够，海报上的「角色信息/游戏图标」只在拍成后出现",
    # 2026-12-18 逆水寒手游 每周「风云狂欢礼」（runtime/nshm_daily.py）：入口就长在
    # 青崖书看板右下角、标签写着「风云狂欢礼」，所以面板判据**刻意不认这五个字**，
    # 改认面板独有的四类标记（次数行/当前礼包/概率奖励/升级按钮）。
    ("nshm_daily_carnival.py", "_is_carnival_page"): "风云狂欢礼面板专属标记 ≥2（本周已获得升级次数/当前礼包/概率获得以下奖励/升级礼包）；刻意不认「风云狂欢礼」——青崖书看板右下角的入口标签就是这五个字，裸判会把看板认成面板",
    # 2026-12-13 逆水寒手游 每周「风云宝箱」（runtime/nshm_daily.py）：入口标签
    # 就是看板左侧的「本周风云宝箱」，面板标题也叫「风云宝箱」，所以两页都刻意不认
    # 这几个字，改认面板独有标记，并与开箱结果浮层互斥。
    ("nshm_daily_weekly_box.py", "_is_box_page"): "风云宝箱面板专属标记 ≥2（本周开宝次数/本周解锁宝箱/已拥有风云宝箱/风云宝箱获取途径/开启五次/开启一次/奖励预览），并先排除开箱结果浮层；刻意不认「风云宝箱」「本周风云宝箱」——看板入口标签/面板标题就是这些字",
    ("nshm_daily_weekly_box.py", "_is_box_result_page"): "开箱结果浮层专属标记 ≥2（恭喜获得/再开五箱/再开一箱/退出）；「恭喜获得」是通用领奖词，单认会与拍照/赠礼浮层串页，所以必须凑够两个（再开X箱只在这个浮层出现）",
    # 2026-12-26 逆水寒手游「探域寻珍」（runtime/nshm_daily_explore.py）：青崖书看板
    # 右下角与左栏分别出现「探域寻珍」「风云宝箱」，故两词不入标记，改认地图专属标记。
    ("nshm_daily_explore.py", "_is_explore_page"): "探域寻珍页面专属标记 ≥2（起点/每达7000/每达500/自动解锁/关隘/武蕴提升/内功提升/罗彩加速，各标记居独立行不重算）；刻意不认「探域寻珍」「风云宝箱」——青崖书看板同时含这两词",
    # 2026-12-15 逆水寒手游 回赞（runtime/nshm_like_back.py）：主世界/ESC 菜单/自己的
    # 个人主页/详情展开态/点赞记录弹窗/他人个人主页六层互相排除。「主页」「点赞」
    # 「记录」这类词在多层重复出现，都不作单词裸判；点赞记录弹窗先于个人主页判。
    # 2026-12-20 #941：主页主题装饰把左上「个人主页」压成「主页」（13 文本框实帧），
    # 两个主页判据的标题改为兼容「主页」；因为 ESC 菜单也有「主页」、对方主页同有
    # 「名片/朋友圈」，两个判据都先排除 ESC 菜单，自页判据再对他人专属词任意命中让路。
    ("nshm_like_back.py", "_is_esc_menu_page"): (
        "ESC 系统菜单专属词 ≥2（自断经脉/脱卡/扭蛋机/抽奶茶券），"
        "或功能宫格标签整词命中 ≥6（nshm_launcher.is_esc_menu 同源，"
        "与主世界判定的菜单排除同口径）；主世界/个人主页/点赞记录都没有这组词"
    ),
    ("nshm_like_back.py", "_is_self_profile_page"): "标题「个人主页」（主题装饰压字只剩「主页」也认）AND 自页专属标记 ≥2（名片/编辑/朋友圈/热度），并先排除点赞记录弹窗、ESC 系统菜单（右侧也有「主页」入口）与他人主页任一专属词（加为好友/私聊/打赏；对方主页同有名片/朋友圈，标题放宽后靠 ≥2 自页词会被凑齐）",
    ("nshm_like_back.py", "_is_profile_detail_page"): "个人主页「详情」展开态专属标记 ≥2（贡献总排名/贡献周排名/记录/求赞），并先排除点赞记录弹窗（弹窗背景仍会露出部分面板字）",
    ("nshm_like_back.py", "_is_like_record_page"): "标题「点赞记录」AND 内容证据 ≥1（保留近6个月/记录更新可能会延迟/点赞主页为你增加）双证据；弹窗盖在自己的个人主页上时不会把主页判成当前页",
    ("nshm_like_back.py", "_is_other_profile_page"): "标题「个人主页」（主题装饰压字只剩「主页」也认，2026-12-20 #941 实帧）AND 他人主页专属标记 ≥2（加为好友/私聊/打赏），并先排除点赞记录弹窗与 ESC 系统菜单（菜单右侧也有「主页」入口）；「点赞/已赞」只作按钮状态不单独当判据",
    # 2026-12-20 异环「猎人交易所」随版本全换（runtime/nte_hunter_exchange.py）：实机
    # 8 帧 OCR 快照矩阵见 tests/suite_nte_hunter_exchange_20261220.py。三层互相排除，
    # 判定顺序 = _classify_frame 的顺序：弹窗/浮层盖着货架时背景被模糊、页头认不出，
    # 而购买弹窗自己也带一条「库存:N/N」，所以先判弹窗/浮层，最后才判货架页。
    ("nte_hunter_exchange.py", "_is_hunter_page"): "页头「TYCOON LEVEL」AND「库存:N/N」卡片行 ≥1 双证据，并先排除购买弹窗/二次确认/获得物品浮层；集市兑换页的「本月库存:5/5」虽命中库存正则但没有页头，商城首页/启动器同理",
    ("nte_hunter_exchange.py", "_is_buy_dialog_page"): "购买弹窗专属标记 ≥2 的加强版：「购买数量」AND「取消」AND「购买数量」标签下方的「购买」按钮（弹窗标题也叫「购买」，只认标签下方那条）",
    ("nte_hunter_exchange.py", "_is_confirm_hint_page"): "二次确认弹窗：标题「提示」AND 正文「是否花费」AND「确认」三标记；货架页/购买弹窗都没有「是否花费」",
    # 2026-12-24 异环「F4 活动 → 环期赠礼」版本七日签到（runtime/nte_version_signin.py）：
    # 实帧 OCR 快照矩阵见 tests/suite_nte_version_signin_20261224.py。
    ("nte_version_signin.py", "_is_event_page"): (
        "左上角标题「活动」AND 左栏「限时」双证据（或已命中更具体的签到子页），"
        "并先排除「获得物品/点击空白区域关闭」浮层与月卡领奖浮层"
        "（「点击领取今日奖励」或「晶开采凭证」+ 页脚英文）"
    ),
    ("nte_version_signin.py", "_is_signin_page"): (
        "左上角标题「活动」AND 右侧内容区「签到领取奖励/环期赠礼」"
        "AND 右侧卡片区 ≥1 个「可领取/已领取」三证据，"
        "并先排除「获得物品/点击空白区域关闭」浮层与月卡领奖浮层"
    ),
    # 2026-12-24 崩铁「F1 旅情事记 → 巡星之礼」版本七日签到（runtime/hsr_version_signin.py）：
    # 实帧 OCR 快照矩阵见 tests/suite_hsr_version_signin_20261224.py。
    ("hsr_version_signin.py", "_is_main_world"): "模板匹配专属主界面图标 `崩铁-主界面.png`（非 OCR 关键词），实帧主世界 max=0.9983、巡星之礼/商店页 ≤0.46",
    ("hsr_version_signin.py", "_is_event_page"): "左上角标题「旅情事记」AND（「活动札记」或左栏「巡星之礼」或「奖励进度/活动说明/开拓任务」）双证据（或已命中更具体的签到子页），并先排除「获得物品/点击空白处关闭」等窄口径浮层",
    ("hsr_version_signin.py", "_is_signin_page"): "左上角标题「旅情事记」AND 右侧内容区「巡星之礼」AND 右侧卡片区 ≥1 个「领取/可领取/已领取/待签到」三证据，并先排除「获得物品/点击空白处关闭」等窄口径浮层",
    # 2026-12-29 崩铁「领满七天后卡片退场」的否定判定 _signin_entry_absent / 连续 2 帧
    # 确认的 _confirm_signin_entry_absent 不进本登记表：它们不是判页（正页判定仍是上面
    # 两条 `_is_*_page`），且函数名不匹配 NAME_RE；证据口径写在 runtime/hsr_version_signin.py
    # 的 docstring 与 tests/suite_hsr_version_signin_20261224.py [11]（12-29 实帧
    # #1109/#1115：左栏整列上移一格、开拓任务顶到原「巡星之礼」的 (106,251)）。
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
        ("nikki_crystal_exchange.py", "_is_exchange_page"),   # 两个单关键词 AND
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
