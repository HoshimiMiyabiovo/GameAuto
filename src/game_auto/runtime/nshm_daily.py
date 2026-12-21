# -*- coding: utf-8 -*-
"""逆水寒手游 日课「青崖书看板」日常（2026-12-16 接入，OCR 认卡名/「领取」水印）。

## 这条流程解决什么

用户口径（2026-12-16）：「日课列表每天只需要完成五个任务即可，这五个任务可以换，
每个任务右上角点一下会刷新任务；朋友圈任务进去随便哪个朋友圈点个赞即可（全服的
都点过了就切本服点）。做完了点领取，每个都要点，左下角 100 进度点一下，收工。」

`runtime/nshm_youli.py` 只覆盖「游历」这一张子任务卡，本模块补上**看板层**：
把青崖书推荐区当成一个状态机来读——五张卡的「可领 / 已领」、卡名、以及要做哪张，
由同一次 OCR 认卡名与可领水印（亮度只做灰卡旁证）；它自己会挑顺序，**不预设先做哪个**：

**子任务没有固定先后**（用户 2026-12-16 口径：「是看识别的，哪个刷出来了做哪个，
刷到游历走游历路径，刷到小镇走小镇路径，免得你已经刷到其中一个了但是非要刷到另一个
浪费时间」）——每轮按**卡位次（从左到右）**挑第一个「认得出且今天还没做过」的子任务卡：

1. 有可领的卡 → 先领（领完那张卡变灰，不再参与后面的判断；卡能领 = 这项今天已做完，
   顺手记 done，不再跑一遍子任务）；
2. 卡名含「小镇」→ 点这张卡进模块，**只走小镇路径**：切「小镇」页领经营收益 →
   ESC 回看板（不许为了没刷出来的游历顺手跑一趟）；
3. 卡名含「游历」→ 交给 `nshm_youli.run_youli_daily`，**只走游历路径**：游历页看看有没有
   能做的（有就做一次事件）→ 「奖励领取」→ ESC 回看板（地图上没标记 = 空态，不是失败）；
4. 卡名含「朋友圈」→ 本模块的点赞子任务（全服 → 本服）；
5. 卡名含「好感度」→ 本模块的赠礼子任务（侠缘页 → 阿初 → 相会 → 赠礼 →
   随便选一件礼物 → 赠送 → ESC×2 回大世界）；
6. 卡名含「拍照」→ 本模块的拍照子任务（点卡进拍照模式 → 直接**回车**拍一张 →
   关掉拍照结果（点空白 → 右上 ✕ → ESC 三条退路，2026-12-18 补）→ ESC 回大世界）；
7. 剩下不认识的卡（竞技 / 副本 / 探索 / 身份 / 创意工坊…）→ 点卡片
   **右上角**刷新换任务（用户口径「每个任务右上角点击一下会刷新任务」）；
8. 都没有可做的 → 收尾领一轮，再点左下「日课点进度」的 100 节点，最后领看板底部
   「周活跃奖励」进度条上的「可领取」节点，ESC 回大世界。

「小镇 / 游历 / 朋友圈 / 好感度 / 拍照」这五张是**子任务卡**，即使卡名带版本噪声（「小镇
（1）」）也不会被当成不认识的卡去刷新——刷掉就等于把今天这一项任务换没了（小镇卡
以前就是这样被误刷的）。

## 判据从哪来（2026-12-16 手采帧 1919×1079，两张）

- **卡槽几何**：`CARD_X_RANGE=(0.3135, 0.9300)`、`CARD_Y_RANGE=(0.4920, 0.7520)`
  等分五卡，两张帧逐列亮度扫描一致（第一张卡左边界 0.3135、第五张右边界 0.9300）。
- **「可领」只认卡片上的大号「领取」水印（OCR 整词 + 大字号）**：两帧实测该水印
  被 OCR 整词认出（conf 1.00，框高 ≈0.108×窗高、中心 y≈0.70），正文描述行高只有
  0.031~0.037×窗高（「领取经营收益」这类描述不是整词，不会误命中）。**不再用亮度判
  可领**：未做完的亮黄卡实测 150~223、可领卡 234、已领灰卡 120~129，前两簇重叠，
  2026-12-14 把没做的「剧组」卡按亮度误判成可领、连点 7 次就是这事。亮度只留在
  `build_cards` 的 `bright` 字段/看板指纹里做灰卡变化的旁证。
  OCR 同时用来认**卡名**（推荐区标题带 `TITLE_BAND_Y=(0.570, 0.645)`，五卡各占一格）。
- **刷新点位 = 卡片右上角内缩一点**（`REFRESH_INSET`）。刷新成功的判据**不是**
  「点了就成功」，而是「这张卡的卡名变了」（`_refresh_card` 前后各读一次卡名）。
  点了没变化 / 页面被点走，都按「该卡刷不了」记下来并换下一张，绝不反复空点。
- **100 进度节点**：左下 `日课点进度` 那一排菱形 + 下方数字（20/40/60/80/100）。
  数字好认、菱形不好认，所以定位走 OCR 找「100」，再往上提 `PROGRESS_NODE_DY`
  （实测数字中心与菱形中心差 0.051×窗高）；OCR 找不到才退回实测比例点
  `(0.4745, 0.8957)`。
- **朋友圈**：页签「猜你喜欢 / 全服 / 本服 / 同城」+ 排序「按热度」是页面专属词
  （`_is_moments_page` 要 ≥2 个）。点赞点在帖子底部动作条，三个计数里**最左那个
  是点赞数**，拇指图标就在它左边约 0.011×窗宽处；点赞成不成以「图标区域由暗变亮」
  判定（实测未点赞是半透明灰、点赞后变亮白，两张帧对比明显）。

## 好感度子任务（2026-12-17 接入，五张 1920×1080 手采帧）

用户口径（2026-12-17）：「好感度子任务，点进来再点阿初，相会，赠礼，礼物随便选一个，
赠送。两次 esc 返回主世界，子任务完毕。」链路与判据：

1. 点青崖书推荐区的**「好感度」卡**（副标题「赠送礼物或完成心愿日常或与江湖友人互动」）
   → **侠缘页**：左侧竖排页签（侠缘 / 侠友 / 江湖友人 / 门客 / 萍踪 / 异世友人）
   + 底部一排联系人头像（方承意 / 叶问舟 / 叶雪青 / 无情 / 阿初 / 燕无归…，未解锁的
   只有剪影）+ 右侧圆形「相会」。判据 `_is_xiaoyuan_page`：专属标记 ≥2（江湖友人 /
   异世友人 / 萍踪 / 门客 / 相会）；**刻意不认「好感度」**——那是青崖书上的卡名。
2. 点底部联系人**「阿初」**（`FAVOR_CONTACT`，可用步骤参数 `favor_contact` 换人），
   再点右侧**「相会」**→ **阿初页**：左侧「手记」+ 右侧竖排动作列（赠礼 / 闲谈 /
   同游 / 寻访 / 邀访）+ 顶部好感度等级（君子之交·一 + 数值）。
   判据 `_is_favor_page`：右侧列与「手记」≥2，且先排除赠礼面板。
3. 点**「赠礼」**→ **赠礼面板**：左上「喜好笔记」、右上「品质」下拉、中间 4 列 × 3 行
   礼物格（带爱心的才是涨好感的礼物）、下半部礼物名条 + 数量滑条（未选时 0、
   选中后自动 1）+「赠送」按钮 + 底部「赠礼次数 N/M」。
   判据 `_is_gift_page`：专属标记 ≥2（喜好笔记 / 长按查看物品描述 / 赠礼次数 / 品质）。
4. **随便选一件礼物**：礼物格里的图标没有文字名，所以不按 OCR 认格，而是按实测比例位
   `GIFT_SLOT_POINTS_FRAC`（第一行四格，等于「随便选一个」）逐个点，**命中判据是下半部
   礼物名条出现了新文字**（实帧：选中「布老虎」后该条才出现名字）。四个候选位都读不到
   名字 → 如实失败（面板可能没货或版式改了），不空点。
5. 点**「赠送」**（OCR 认词，认不到才用实测比例兜底）；成功判据是**「赠礼次数 N/M」的
   N 减一**（实帧 50/50 → 49/50，同时好感度 2751 → 2755、礼物数量 3 → 2）。读不到次数
   就不写成功——与看板「不把空跑写成成功」同一口径。
6. **ESC 两次**回大世界（实机录像：第一次关赠礼面板、第二次退出侠缘页），
   回到主世界后由看板继续（`_ensure_board` 会按 F1 重开青崖书）。

## 拍照子任务（2026-12-13 接入，三张 1919×1079 实机帧：看板 / 拍照模式 / 拍照结果）

用户口径（2026-12-13）：「日课页面，拍照子任务，点进去直接回车，点击关闭。再 esc 返回
主世界，即可完成该子任务。」链路与判据：

1. 点青崖书推荐区的**「拍照」卡**（副标题「完成一次拍照」）→ **拍照模式**：顶部一行
   镜头操作提示（镜头移动 / WASD 角色移动 / 镜头距离 / 镜头旋转）、左侧竖排页签
   （环境 / 模板 / 滤镜 / 动作 / 相机 / 画面 / 灯光 / 角色）、左下「影棚 | 街拍」、
   右下圆形快门（按钮下缘写着「回车」）。判据 `_is_photo_page`：专属标记 ≥2
   （镜头移动 / 镜头距离 / 镜头旋转 / 影棚 / 街拍）——**刻意不认「模板 / 滤镜 / 动作 /
   画面 / 灯光」**：它们是左侧竖排页签的通用词，与青崖书「推荐」同族，裸判容易串页。
2. **直接回车**拍一张（用户口径，也是按钮上写着的快捷键）。回车走
   `nshm_youli._press_key`（扫描码按住 0.15s，Unity 只认这个）；最多按 `PHOTO_ENTER_TRIES`
   次，每次按完等 `PHOTO_RESULT_WAIT_SEC` 看海报。
3. **成功判据是拍照结果浮层出现**（`_is_photo_result_page`：大号「恭喜获得」+ 底部
   「点击空白处关闭」+ 海报底部按钮 角色信息/游戏图标/一键美化 ≥2）——浮层里有
   「获得了 交子/雁形瓷哨」的结算行，只有真的拍成了才会出现；回车点了但没浮层，就不
   写成功。回车两次都没浮层时退一步**点快门**（OCR 认「回车」提示就点它，认不到才用
   实测比例 `PHOTO_SHUTTER_POINT_FRAC` 兜底），仍没有才如实失败。
4. **点空白关闭**：海报外的暗区（`PHOTO_BLANK_CLOSE_FRAC`，实测左侧 8% 处是纯背景、
   不会压到「编辑」/二维码/「一键美化」）点一下即关，关不掉最多点
   `PHOTO_CLOSE_TRIES` 次；仍关不掉就如实失败（不假装关掉了继续往下走）。
5. **ESC 回主世界**（`nshm_youli._back_to_main_world`，以 HUD 锚点为准：拍照模式在
   关掉海报之后还要一次 ESC 才退出来，多按一次也无副作用），回到主世界由看板接着
   `_ensure_board` 按 F1 重开青崖书领卡。

失败路径与好感度同口径：除「用户停止」外每条都先 `_record_failure` 取证再返回，子流程
异常由 `_do_photo` 外层 try/except 转成「拍照子流程异常」并取证，不让它冲出
`run_daily_board` 把 100 进度与回大世界一起带走。

## 每周「周活跃奖励」（2026-12-15 接入，看板底部进度条）

用户口径（2026-12-15）：「每天日课领完可以领周活跃奖励，一天 100，一周最多 500」。
看板底部「周活跃奖励」进度条（100/200/300/400/500 五个节点，左边是当前进度圆牌），
两张 1919×1079 手采帧（可领 / 已领）：

1. **可领只认节点图标上方的「可领取」气泡**（`weekly_activity_claim_points`，实帧
   OCR 中心 (723,882)、conf 1.00）：领完后气泡消失、图标叠「已领」（OCR 实帧只读
   出半边「领」，不拿它反判）。区域限定 `WEEKLY_ACTIVITY_REGION_FRAC`（x 0.33~0.70）
   把左边的「日课点进度 / 当前进度」与右边的「探域寻珍 / 风云狂欢礼」挡在外面。
2. **点击点在气泡正下方的奖励图标上**（气泡中心下移 `WEEKLY_ACTIVITY_ICON_DY`
   0.058×窗高，实帧 y≈944）；多个节点按从左到右依次领。
3. **到账判据**：出现领奖浮层（关掉后再扫）或该节点「可领取」气泡消失（横向容差
   `WEEKLY_ACTIVITY_NODE_MATCH_DX`）；最多轮询 3 轮防领取动画没落定。点了没到账的
   节点不再回点，全部未到账则如实失败并取证。
4. **排队位置**：`run_daily_board` 在五卡领取与 100 进度**之后**调它（日课做完才
   累积到 100 的倍数），失败只写摘要、不阻断回大世界；只有真领到才置 `weekly_gained`
   并计入 `did_anything`——空态/失败不得把死掉的日课写成成功。
5. 参数：步骤里的 `weekly_activity` 子字典（`enabled` / `timeout_sec`），不配就走
   模块默认（90s 预算、最多 5 个节点）。

## 每周「风云狂欢礼」（2026-12-18 接入，四张实机帧）

用户口径（2026-12-18）：「逆水寒任务，每周日日课界面看到右下角 5/1，点一下风云狂欢礼
那个箱子，升级五次，最后变为领取。领完两次 esc 回主界面。」它长在青崖书看板上而不是
五张推荐卡里，所以是看板层的一个**独立动作**（`_do_carnival_gift`），不参与
`plan_next_action` 的卡轮转：

1. **入口 = 看板右下角**：箱子标签「风云狂欢礼」+ 右上角「新」角标 + 箱子下方
   「5/1」（升级次数 / 可领次数；左边那格「探域寻珍 4/8」是另一个箱子，别点错）。
   点标签正下方 `CARNIVAL_ENTRY_LABEL_DY` 处（实测标签中心→箱子中心差 0.083×窗高），
   OCR 认不到标签才用实测比例 `CARNIVAL_ENTRY_POINT_FRAC`。
2. **面板判据 `_is_carnival_page`**：专属标记 ≥2（本周已获得升级次数 / 当前礼包 /
   概率获得以下奖励 / 升级礼包）。**刻意不认「风云狂欢礼」**——看板右下角就写着这五个
   字，单词裸判会把看板认成面板。
3. **按钮状态机**：右下角那颗按钮的文案就是状态——「升级礼包」= 还能升级，
   「领取」= 到了能领的阶段，「已领取/已结束」= 本周做完了。所以**不数点击数**，
   循环「读按钮文案 → 点一下 → 再读」，一直点到文案变成「领取」为止
   （`CARNIVAL_UPGRADE_MAX` 是熔断上限，防 OCR 漏读时无限空点）；按钮文案一次都
   读不出时只盲点一次兜底（`CARNIVAL_ACTION_POINT_FRAC`），仍读不出就如实失败。
   **注意「领取」≠ 升级次数已满**（2026-12-19 实帧 3/5 就是「领取」）：该不该真领
   得看顶部次数行，见第 4 条。**unknown 先短轮询重扫**（2026-12-17 #872）：升级动画
   结束后面板淡入，`_wait_page` 可能凭两个正文标记提前放行，那一帧按钮区整块漏识；
   `_carnival_button_settled` 每 0.6s 重扫（最多 4 次）等面板落定。升级一次后按钮可能
   直接变「暂不可用」（`locked`），中途读到 locked 只收口为跳过领取、不再继续点。
4. **领取**：用户口径「领完两次」——按钮还是「领取」就继续点，最多
   `CARNIVAL_CLAIM_TIMES` 次。**成功判据是领奖浮层出现或按钮变成「已领取」**，
   只是「点了按钮」不写成功。
   **升级次数没满时的取舍（2026-12-19 #912 + 用户口径）**：按钮已经是「领取」但顶部
   「本周已获得升级次数 N/M」没满时，点了会先弹「本周可获取的礼包升级次数未达上限，
   是否确认领取当前礼包？」（左「Esc 取消」右「空格 确定」；实帧 3/5，剩下两次要靠
   条件行里还没达成的「获得2500风云令 / 获得7000风云令」）。按用户拍板：**没满就按
   「取消」**，把剩下的升级次数留给本周后面——只有**升满 M/M** 或**周日整天 /
   周一 04:00 重置前**（`is_claim_tail_window`）这个「本周最后一次能领」的尾声才点
   「确定」，免得整周礼包作废。次数行读不出时按「没满」保守处理，只有尾声窗口才领；
   确认框按正文认（`CARNIVAL_CONFIRM_TEXTS`），认不到正文就当没这个框，绝不凭
   「取消/确定」两个词乱点。跳过领取按「成功但无收益」收口（与「已领完」同一口径），
   并照常 ESC 两次回主界面——不要像 #912 那样提前 return 把确认框留在屏上。
5. **ESC 两次回主界面**：一次关面板、一次退青崖书；再用
   `nshm_youli._back_to_main_world` 以 HUD 锚点复核（它本身可重复调用，落在主世界
   就立刻返回），回到主世界后由看板 `_ensure_board` 按 F1 重开青崖书继续五卡。
6. **排队位置**：看板一打开就做它（`run_daily_board` 在五卡轮转**之前**调）——
   每周只有一次，不能被五卡循环和子任务预算挤掉；失败只记进摘要，不阻断五卡与
   100 进度（与小镇/游历同一口径）。本周已经领完（按钮「已领取」）时按
   「无需处理」收口，不写失败、也不算当日收益——别让空跑把死掉的日课写成成功。

## 每周「风云宝箱」（2026-12-13 接入，看板**左侧**箱子 + 福袋 + 开宝奖励）

用户口径（2026-12-13）：「每周日点那个宝箱，开启五次，再开五箱直到不足五箱，那就开
一箱，没有箱子就退出。左下角还有一排福袋随便点一个福袋图标，随后右上角就解锁了。
小图标都点一下，esc 返回日课页面。」它长在青崖书看板左侧，与右下角「风云狂欢礼」是
两个箱子，所以同样做成看板层的独立动作（`_do_weekly_box`），不参与卡轮转：

1. **入口 = 看板左侧**：「本周风云宝箱」标签正下方 0.177×窗高 的箱子
   （`box_entry_point`；标签下方还有「本周风云宝箱与风云礼袋 均已解锁至上限」长句，
   靠 `BOX_ENTRY_REGION_FRAC` 的纵向带避开；认不到标签用实测 `(0.172,0.329)`）。
2. **面板判据 `_is_box_page`**：专属标记 ≥2（本周开宝次数 / 本周解锁宝箱 /
   已拥有风云宝箱 / 风云宝箱获取途径 / 开启五次 / 开启一次 / 奖励预览）。**刻意
   不认「风云宝箱」「本周风云宝箱」**——看板入口与面板标题都写着；同时先排除
   开箱结果浮层（`_is_box_result_page`），避免浮层盖着面板时被当成面板继续点。
3. **开箱状态机**：面板先手开一次（已拥有 ≥5 → 「开启五次」，1~4 → 「开启一次」，
   0 → 不开）；进浮层后**只按右上角剩余箱数决策**：≥5 → 再开五箱、1~4 → 再开一箱、
   0 → 退出。**不看按钮灰不灰**——2026-12-13 实帧里剩 4 箱时「再开五箱」只是变灰，
   文字仍在，点它等于空点。熔断 `BOX_OPEN_MAX_ROUNDS=20`。
4. **硬证据**：顶部「本周开宝次数」开箱前后上涨，或浮层右上角真读到「风云宝箱：0」；
   都没有就如实失败（不认「点了开箱按钮就算开过」）。
5. **福袋 / 开宝奖励**：左下四个风云礼袋优先按袋下数字定位（每帧整体漂移十几像素，
   认不到退实测点 `BOX_BAG_POINTS_FRAC`）；再点右上角三颗开宝奖励小图标
   （`BOX_REWARD_ICON_POINTS_FRAC`）。**成功证据是点了弹出「恭喜获得」浮层**
   （“已领”小字全窗 OCR 常读成“色领”，只做辅助计数）；领完的袋子/图标再点没弹层，
   不写失败。
6. **ESC 回日课页面**（用户口径）：ESC 关面板（没关掉再补一次），再用
   `nshm_youli._back_to_main_world` 以 HUD 锚点复核落在大世界；看板随后 `_ensure_board`
   按 F1 重开青崖书（停在看板上再按 F1 可能反把它关掉，所以先归位主世界）。

### 未知界面兜底

用户 2026-12-13 口径：「逆水寒执行过程中遇到不认识的界面/无法操作的未知节点可尝试
esc 回主界面。」本模块在风云宝箱链路里用 `_escape_recover` 兑现：点入口/开箱/收尾时
如果落到既不认识也不是可返回页面的状态，就 ESC 最多 `BOX_ESC_RECOVER_TRIES=2` 次，
停在面板/浮层/青崖书/主世界任一可识别页面就继续；仍认不出才取证失败。

## 熔断与诚实失败

- 轮次上限 `max_rounds`（默认 30——不认识的卡可连续刷新，实测单卡连刷 9 次才出
  好感度）+ 总预算 `timeout_sec`；每步前查 `stop_check`；
- **领取必须验到账**（2026-12-14 起，`_claim_one`）：只有「出现领奖浮层」或「重读看板
  该卡变灰」才算领到；`claims` 只在到账时 +1，点击次数另记 `claim_attempts` 只进日志。
  点了没到账的卡位次进 `stuck_slots`，本轮不再被 `plan_next_action` 选中、收尾也不补领
  ——`claimable` 只认 OCR「领取」水印，点击失败时水印还在、它不会变，不显式跳过就会
  一直回点同一张卡（2026-12-14 12:51 同一张「剧组」卡连点 7 次、一次没领到，正是旧实现
  把没做的亮卡按亮度误判成可领 +「点了就返回 True」+ 收口把点击计数当收益的结果）；
- **看板指纹双闸**：进循环前与收尾各拍一张 `_board_snapshot`（卡位次 / 可领 / 亮度档，
  不看「日课点」——那是里程碑链，没有可靠数字锚点），两张一模一样就作废领取证据。
  这一闸只作废 `claims`，不作废子任务与两个每周收益：它们各有硬证据（赠礼次数
  50→49、点赞图标变亮、开宝次数上涨、领奖浮层）；
- 摘要口径：有收益才写「日课完成（…）」，零收益写「日课未完成（可领卡 5→5、
  领取到账 0 次（点击 7 次）、未到账：「剧组」…）**按 ERROR 打**并落 `flow_failures`；
- 刷新：不认识的卡点右上角换任务（`_refresh_card`），**成功（卡名变了）可对同一张卡
  连续刷**直到刷出子任务/可领卡或到 `REFRESH_MAX_PER_SLOT=15`（12-15 实机单卡连刷
  9 次才出「好感度」；旧口径每卡只试一次会停在 80 日课点）；刷新失败（卡名没变/把
  任务点开）才放弃该卡，达上限或失败的卡记进「刷不掉/不认识」摘要，不无限空刷；
- 已领灰卡（OCR 大字「已领」水印 `claimed_marker_slots`，漏读时亮度 <140 兜底）在
  `plan_next_action` 里跳过：不重跑子任务、也不当不认识的卡刷新；
- 卡名 OCR 全空 → 不做子任务、只领取，并在说明里点明「卡名未识别」；
- 点赞在两页签都点不亮 → 如实返回失败原因（不写成功）；
- 回车/点快门都没出拍照结果浮层 → 如实失败（不认「按了回车就算拍过」）；
- 风云狂欢礼点满 `CARNIVAL_UPGRADE_MAX` 次按钮还没变「领取」、或点了「领取」既没浮层
  也没变「已领取」→ 如实失败（不把「点了按钮」写成领到了）；但确认框按了「取消」
  （次数没满、又不是周日/周一 04:00 前的尾声）**不算失败**——那是按口径主动不领，
  记「跳过」并照常 ESC 回主界面；
- 风云宝箱点了开箱按钮但「本周开宝次数」不涨、也没读到剩余 0 箱 → 如实失败；
  点「再开 X 箱」后落到不认识的界面、ESC 兜底仍认不出 → 失败并取证；
- 周活跃奖励点了「可领取」节点既没浮层、气泡也没消失 → 如实失败（同一节点不连点）；
- 页面被点走（不再像青崖书）→ ESC 回看板重试一次，仍回不来才失败。

## 接线

- 内建动作 `nshm_daily`（`_STEP_ACTION_SPECS` 一行 + `flow_config_schema.BUILTIN_ACTIONS`
  一项），步骤参数从 `flow_configs.json` 的 `NSHM_DAILY` 读；游历子任务参数写在
  同一步的 `youli` 字典里（与旧的 `nshm_youli` 步骤同源，改模板/阈值只改一处）。
- 风云狂欢礼参数写在同一层的 `carnival` 字典里（`enabled` / `upgrade_times` /
  `claim_times` / `timeout_sec`）；不配就走模块默认（熔断 8 次升级、最多领 2 次、
  150s 预算），老配置不加这项也照样跑。
- 风云宝箱参数写在同一层的 `weekly_box` 字典里（`enabled` / `timeout_sec`）；不配就走
  模块默认（20 轮开箱熔断、240s 预算）。它排在风云狂欢礼**之前**，两者失败都只记摘要。
- 周活跃奖励参数写在同一层的 `weekly_activity` 字典里（`enabled` / `timeout_sec`）；
  不配就走模块默认（90s 预算、最多 5 个节点），老配置不加这项也照样跑。
- `apps.Nshm.post_launch_ingame_flow="nshm"` 的钩子在登录接管进主世界后**先**叫本模块：
  看板已经包含游历，所以钩子里不再单独调 `run_youli_daily`；看板步骤没配时才退回
  旧行为（直接跑游历），老配置不塌。
- 本模块只管「从主世界起跑、回到大世界」，不启动游戏、不关游戏。
"""

from __future__ import annotations

import datetime
import logging
import re
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

LOG_TAG = "[逆水寒日课]"
FLOW_KEY = "NSHM_DAILY"
DAILY_ACTION = "nshm_daily"

# ── 看板几何（1919×1079 两帧逐列/逐行扫描实测）─────────────────────────────
CARD_COUNT = 5
CARD_X_RANGE = (0.3135, 0.9300)
CARD_Y_RANGE = (0.4920, 0.7520)
# 亮度采样内缩：避开卡片描边与两侧缝隙，只取卡片内芯
CARD_SAMPLE_INSET = (0.006, 0.012)
# 卡名文字所在纵向带（推荐区标题行），只在这一带认卡名，避免把左上标题/页签认成卡名
TITLE_BAND_Y = (0.570, 0.645)
# 旧「可领」亮度阈值（实测已领灰卡 120~129）：已**不再用于判卡可领**——未做完的
# 亮黄卡实测 150~223、可领卡 234，两簇重叠（12-14「剧组」被误判、连点 7 次）。
# 现在只沿用于朋友圈点赞图标「已点亮」的亮度参考与看板指纹里的亮度档。
CLAIMABLE_MIN_BRIGHT = 175.0
# 「可领」水印：OCR 整词「领取」（实测框高 117px / 0.108×窗高、中心 y≈0.701；
# 卡名/正文行高 0.031~0.055×窗高）。只认大字号，防止正文里的「领取经营收益」误命中。
CLAIM_MARKER_MIN_HEIGHT_FRAC = 0.06
# 领取点击点：卡片纵向 62% 处（「领取」水印压在卡片下半部）
CLAIM_POINT_DY = 0.62
# 刷新点击点：卡片右上角内缩（x 按卡宽、y 按窗高算比例）
REFRESH_INSET = (0.010, 0.014)

# ── 日课点进度（左下，100 节点）─────────────────────────────────────────────
PROGRESS_REGION_FRAC = (0.0, 0.84, 0.58, 1.0)
PROGRESS_100_TEXTS = ("100",)
# 文字中心 → 菱形中心：实测差 0.051×窗高（数字在菱形下方）
PROGRESS_NODE_DY = -0.051
PROGRESS_100_FALLBACK_FRAC = (0.4745, 0.8957)

# ── 每周「周活跃奖励」（看板底部进度条，2026-12-15 接入）─────────────────────
# 用户口径：「每天日课领完可以领周活跃奖励，一天 100，一周最多 500」。看板底部
# 「周活跃奖励」进度条：左边「当前进度」圆牌，右边 100/200/300/400/500 五个节点；
# 可领节点在图标上方挂「可领取」气泡，领完气泡消失、图标上叠「已领」（2026-12-15
# 两张 1919×1079 手采帧：可领气泡中心 (723,882)、节点数字中心 (709,1022)）。
# 可领只认气泡文字，不按亮度猜；点击点落在气泡正下方的奖励图标上。
WEEKLY_ACTIVITY_TEXTS = ("周活跃奖励",)
# 折叠态：没有可领取节点时，看板底部把整条进度收成一个汇总格——2026-12-15 11:34
# 实跑帧只显示「140/200 即将领取」，没有「周活跃奖励」字样。这不是失败也不是可领，
# 按「当前未到可领档」跳过（收口改严后必须把它和真正的版式异常分开，否则天天假红）。
WEEKLY_ACTIVITY_COLLAPSED_TEXTS = ("即将领取",)
# 区域：底部进度条一带（x 0.33~0.70 圈住 100~500 节点与可领取气泡；左边挡开
# 「日课点进度 / 当前进度」，右边挡开「探域寻珍 4/8 / 风云狂欢礼」）
WEEKLY_ACTIVITY_REGION_FRAC = (0.33, 0.78, 0.70, 1.0)
WEEKLY_ACTIVITY_CLAIMABLE_TEXTS = ("可领取", "可领")
# 气泡中心 → 节点奖励图标中心：实测气泡 y≈882、图标 y≈944，差 0.058×窗高
WEEKLY_ACTIVITY_ICON_DY = 0.058
# 同一节点的横向容差（节点间距 ≈0.072×窗宽，取一半略小）：验到账时判断这个节点
# 的「可领取」气泡是不是还在
WEEKLY_ACTIVITY_NODE_MATCH_DX = 0.030
# 一周最多 5 个节点（100/200/300/400/500，用户口径「一天 100 一周最多 500」）
WEEKLY_ACTIVITY_MAX_CLAIMS = 5
# 点完等气泡消失/浮层出现：最多轮询 3 次、间隔 0.8s（防领取动画没落定被误判未到账）
WEEKLY_ACTIVITY_POLL_TRIES = 3
WEEKLY_ACTIVITY_POLL_INTERVAL_SEC = 0.8
DEFAULT_WEEKLY_ACTIVITY_TIMEOUT_SEC = 90.0

# ── 子任务与页面词表 ────────────────────────────────────────────────────────
# 「小镇 / 游历」是同一模块的两个页面（左下「小镇 | 游历」双页签），日课推荐区却是
# 两张独立的卡：小镇卡要「领取经营收益」，游历卡要「完成任意游历事件」。**各走各的路径**
# ——2026-12-16 用户口径：「子任务没有顺序，是看识别的，哪个刷出来了做哪个」。
TOWN_CARD_TEXTS = ("小镇",)
YOULI_CARD_TEXTS = ("游历",)
MOMENTS_CARD_TEXTS = ("朋友圈",)
FAVOR_CARD_TEXTS = ("好感度",)
PHOTO_CARD_TEXTS = ("拍照",)
# 子任务卡登记表（卡名词 → 动作名 → 摘要里用的名字）。**表里的顺序不是执行顺序**：
# 做哪个只看「哪张卡被认出来了 + 卡位次（从左到右）」，免得为没刷出来的子任务空等。
SUBTASK_CARDS = (
    (TOWN_CARD_TEXTS, "town", "小镇"),
    (YOULI_CARD_TEXTS, "youli", "游历"),
    (MOMENTS_CARD_TEXTS, "moments", "朋友圈"),
    (FAVOR_CARD_TEXTS, "favor", "好感度"),
    (PHOTO_CARD_TEXTS, "photo", "拍照"),
)
# 子任务键 → 摘要里用的名字（领完卡后用来把该项记成 done）。
SUBTASK_LABELS = {key: label for _words, key, label in SUBTASK_CARDS}
# 朋友圈页专属词：四页签 + 排序方式（青崖书/游历页/小镇页都没有这些词）
MOMENTS_PAGE_MARKERS = ("猜你喜欢", "全服", "本服", "同城", "按热度")
MOMENTS_PAGE_MIN_MARKERS = 2
MOMENTS_TAB_TEXTS = ("全服", "本服")
# 点赞：动作条区域 + 拇指图标相对点赞计数左边缘的横向偏移 + 点亮后的亮度增量。
# 2026-12-15 实机手控（1920×1080、全服页首帖）：动作条（拇指/评论/转发/礼物）在
# y≈571（0.529 窗高）、点赞数「109.7万」左缘 x=438——旧区域 y 从 0.60 起把整条动作条
# 挡在外面，like_anchors 直接空手（报「没找到点赞计数」）。放宽到 0.45 才盖住它。
MOMENTS_LIKE_REGION_FRAC = (0.10, 0.45, 0.62, 0.99)
LIKE_ICON_DX_FRAC = -0.011
LIKE_ICON_HALF_FRAC = (0.012, 0.014)
LIKE_BRIGHT_DELTA = 10.0
# 2026-12-19 用户口径：「点赞点了再取消也可以算完成，所以保险起见可以多点几次」。
# 因此**不再拿亮度变化当成功阈值**：12-19 实跑 81→158、12-18 101→126 都过了 +10，
# 却都低于同一模块 `CLAIMABLE_MIN_BRIGHT`(175) 这个「已赞」门槛——两次「已点赞」都不可信，
# 青崖书那张「朋友圈」卡也就一直没变可领。现在的口径：
# ①动作条里认到的帖子**逐条各点一次**（点=互动；已赞的点了就是取消，同样算互动），
#   所以「已亮就跳过」的规则一并去掉；
# ②点击被前台归属闸接收即记一次互动，亮度前后值只写进说明留证据，不当判据；
# ③一次子任务至少点到 `LIKE_MIN_CLICKS` 次，不够就切下一页签继续点；
# ④最终算不算数由青崖书那张卡验收（`_verify_card_done`），不是由点击次数说话。
LIKE_MAX_ANCHORS = 6
LIKE_MIN_CLICKS = 2
# 计数文案：计数 token（纯数字，可带千分位/万/千/亿后缀或 + 号）可**连写多个**——
# 12-15 实机 OCR 把同一行动作条的「109.7万」和评论数「5.3万」并成一个框
# 「109.7万5.3万」（conf 0.918，框左缘仍是点赞数左缘，按左缘算的图标位照样准）。
# 「10分钟前」这类时间文案含中文单位，整串匹配仍挡住。
COUNT_TEXT_RE = re.compile(r"^(?:\d+(?:[.,]\d+)?[万千亿]?\+?)+$")
# 合并计数框的最大字符数（单计数实测 ≤6，「109.7万5.3万」11 字符）
COUNT_TEXT_MAX_LEN = 16
# 同一动作条（行）的纵向容差（窗高比例）：一行里只有最左那个计数是点赞数，
# 右侧评论/转发/礼物的计数不能当成第二条帖子的点赞锚点。
LIKE_ROW_TOL_FRAC = 0.025

# ── 好感度（侠缘）子任务 ────────────────────────────────────────────────────
# 联系人：实帧底部一排是「方承意 / 叶问舟 / 叶雪青 / 无情 / 阿初 / 燕无归(未解锁)」，
# 用户口径固定点阿初；要换人就在步骤里写 `favor_contact`。
DEFAULT_FAVOR_CONTACT = "阿初"
# 侠缘（联系人）页专属标记：左侧竖排页签 + 右侧「相会」。**不收「好感度」**——
# 那是青崖书推荐卡上的卡名，单词裸判会把看板当侠缘页。
XIAOYUAN_PAGE_MARKERS = ("江湖友人", "异世友人", "萍踪", "门客", "相会")
XIAOYUAN_PAGE_MIN_MARKERS = 2
MEET_TEXTS = ("相会",)
# 阿初页专属标记：右侧竖排动作列（赠礼/闲谈/同游/寻访/邀访）+ 左侧「手记」。
FAVOR_PAGE_MARKERS = ("闲谈", "同游", "寻访", "邀访", "手记", "知交树")
FAVOR_PAGE_MIN_MARKERS = 2
FAVOR_GIFT_TEXTS = ("赠礼",)
# 赠礼面板底部的「赠送」按钮（与阿初页右侧的「赠礼」是两个不同按钮，别混）
GIFT_ACTION_TEXTS = ("赠送",)
# 赠礼面板专属标记（实帧：左上「喜好笔记」、右上「品质」、「长按查看物品描述」、
# 底部「赠礼次数 50/50」）。
GIFT_PAGE_MARKERS = ("喜好笔记", "长按查看物品描述", "赠礼次数", "品质")
GIFT_PAGE_MIN_MARKERS = 2
# 底部联系人行 / 右侧相会按钮 / 右侧动作列 / 赠送按钮的区域限定（窗口比例）
XIAOYUAN_CONTACT_REGION_FRAC = (0.05, 0.90, 1.0, 1.0)
XIAOYUAN_MEET_REGION_FRAC = (0.55, 0.30, 1.0, 0.90)
FAVOR_GIFT_BTN_REGION_FRAC = (0.85, 0.03, 1.0, 0.95)
GIFT_ACTION_REGION_FRAC = (0.55, 0.70, 1.0, 0.90)
# 赠礼二次确认（实帧里没有，留兜底：真弹了「确定/确认」就点它）
GIFT_CONFIRM_TEXTS = ("确定", "确认")
GIFT_CONFIRM_REGION_FRAC = (0.45, 0.40, 1.0, 0.95)
# 礼物格候选点：实帧 4 列 × 3 行，第一行四格（「随便选一个」→ 从左到右试）。
# 实测 1920×1080：列中心 x≈0.6450/0.7075/0.7700/0.8325，行中心 y≈0.3510。
GIFT_SLOT_POINTS_FRAC = (
    (0.6450, 0.3510), (0.7075, 0.3510), (0.7700, 0.3510), (0.8325, 0.3510),
    (0.6450, 0.4440), (0.7075, 0.4440),
)
# 礼物名条：选中礼物后「布老虎」出现在这一带（未选中时是空的）——选中的判据。
GIFT_NAME_BAND_FRAC = (0.55, 0.60, 0.95, 0.68)
# 赠送按钮实测中心（OCR 认不到「赠送」时才用）
GIFT_ACTION_POINT_FRAC = (0.7250, 0.7900)
# 赠礼次数：「赠礼次数 50/50」→ (已用, 上限)。成功后已用数减一，是唯一硬判据。
GIFT_COUNT_RE = re.compile(r"赠礼次数(\d+)/(\d+)")
# 收尾 ESC 次数：用户口径「两次 esc 返回主世界」（实机：一次关面板、一次退侠缘页）
FAVOR_EXIT_ESC_PRESSES = 2
DEFAULT_FAVOR_TIMEOUT_SEC = 150.0

# ── 拍照子任务（2026-12-13）─────────────────────────────────────────────────
# 拍照模式专属标记：顶部镜头操作提示 + 左下「影棚/街拍」（实帧都在同一屏）。
# **刻意不认「模板/滤镜/动作/画面/灯光」**——那是左侧竖排页签的通用词，与青崖书
# 「推荐」同族，单词裸判容易把别的页面认成拍照模式。
PHOTO_PAGE_MARKERS = ("镜头移动", "镜头距离", "镜头旋转", "影棚", "街拍")
PHOTO_PAGE_MIN_MARKERS = 2
# 拍成后的海报/结算浮层：大号「恭喜获得」+ 底部「点击空白处关闭」+ 海报底部按钮。
# 只有真拍成了才会出现（浮层里带「获得了 交子…」结算行），所以它是成功判据。
PHOTO_RESULT_MARKERS = ("恭喜获得", "点击空白处关闭", "角色信息", "游戏图标", "一键美化")
PHOTO_RESULT_MIN_MARKERS = 2
# 快门 = 右下圆形按钮，实帧按钮下缘就写着「回车」提示：OCR 认得就点它，认不到才用
# 实测比例 `PHOTO_SHUTTER_POINT_FRAC` 兜底（回车是主路径，这个只是退路）。
# 比例按入库帧 `ref_nshm_photo_mode_20261213.png` 重新标定（2026-12-13）：白色圆盘中心
# (0.924, 0.890)，圆盘占 x 0.907~0.941 / y 0.870~0.913；旧值 (0.872, 0.900) 落在圆盘
# 左侧暗背景上（实测该点像素 RGB≈(20,24,22)），点下去等于点空气。
PHOTO_SHUTTER_HINT_TEXTS = ("回车",)
PHOTO_SHUTTER_HINT_REGION_FRAC = (0.75, 0.75, 1.0, 1.0)
PHOTO_SHUTTER_POINT_FRAC = (0.9240, 0.8900)
# 关闭海报点空白：实测海报左边缘约占 15%，这里取 8% 的纯背景带，压不到「编辑」/
# 二维码/「一键美化」；与 nshm_youli 的领奖浮层空白点同口径。
PHOTO_BLANK_CLOSE_FRAC = (0.0800, 0.5000)
PHOTO_CLOSE_TRIES = 3
# 关闭键兜底（2026-12-18 加）：点空白只对「恭喜获得 + 点击空白处关闭」那张领奖海报
# 有效；拍照模块自己的**作品预览页**（底部 角色信息/游戏图标、右下 下载/竖屏/分享/
# 更多/编辑、右上金色菱形 ✕）整屏都被浮层铺满，左侧根本没有空白带——2026-12-16
# 12:07:30 那一跑就是在这里空点 3 次：点落在浮层自己的深蓝边框上（该帧实测
# RGB(31,31,21)），照片亮面从 x≈0.087 才开始。
# ✕ 中心实测自同一张失败帧 20261216_120730（1920×1080，金色菱形像素中心 1727,120）
# → 比例 (0.900, 0.111)。**这是从取证图上量的，没在实机上手动点过**：首次实跑要
# 确认这一下真能把浮层关掉（关不掉的退路是 ESC，见 PHOTO_CLOSE_ESC_PRESSES）。
PHOTO_CLOSE_BTN_FRAC = (0.9000, 0.1110)
# 兜底 ESC 次数：结果浮层的海报/作品页都吃这一下，只按 1 次——再退一步由
# `_back_to_main_world` 按 HUD 判据继续收口，这里不连按（连按会把看板也一起退掉）。
PHOTO_CLOSE_ESC_PRESSES = 1
PHOTO_ENTER_TRIES = 2
PHOTO_RESULT_WAIT_SEC = 8.0
DEFAULT_PHOTO_TIMEOUT_SEC = 90.0

# ── 每周「风云狂欢礼」（2026-12-18 接入，看板右下角箱子）─────────────────────
# 入口：青崖书看板右下角「风云狂欢礼」箱子（右边是「新」角标，箱子下方写「5/1」=
# 升级次数 / 可领次数；左边那格「探域寻珍 4/8」是另一个箱子，区域限定把它排除掉）。
CARNIVAL_ENTRY_TEXTS = ("风云狂欢礼",)
# 右下角区域：x 从 0.62 起——「风云狂欢礼」标签实测中心 (0.882, 0.837)，探域寻珍
# 标签在 0.79，两者都在这一带，靠下面的纵向/标签定位区分，不靠这一层。
CARNIVAL_ENTRY_REGION_FRAC = (0.62, 0.70, 1.0, 1.0)
# 标签中心 → 箱子中心：实测差 0.083×窗高（1919×1079 帧：标签 y 0.837、箱子 y 0.920）
CARNIVAL_ENTRY_LABEL_DY = 0.083
# 实测箱子中心（OCR 认不到标签时才用）
CARNIVAL_ENTRY_POINT_FRAC = (0.9030, 0.9200)
# 「5/1」角标区域：只取 x≥0.86，把左边「探域寻珍 4/8」挡在外面
CARNIVAL_BADGE_REGION_FRAC = (0.86, 0.86, 1.0, 1.0)
CARNIVAL_BADGE_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")
# 面板专属标记：实帧顶部「本周已获得升级次数 5 / 5」+ 条件行、左侧「当前礼包」、
# 中段「概率获得以下奖励」、右下按钮「升级礼包」。**刻意不收「风云狂欢礼」**——
# 看板右下角就写着这五个字，单词裸判会把看板认成面板。
CARNIVAL_PAGE_MARKERS = ("本周已获得升级次数", "当前礼包", "概率获得以下奖励", "升级礼包")
CARNIVAL_PAGE_MIN_MARKERS = 2
# 按钮区域：面板右下角（实测「升级礼包」按钮中心约 (0.870, 0.772)；
# 2026-12-15 locked 帧「按钮暂不可用」(0.861,0.692)、「周六05：00开放领取」
# (0.867,0.756) 也都在带内，区域比例本身没问题）
CARNIVAL_ACTION_REGION_FRAC = (0.55, 0.64, 1.0, 0.94)
CARNIVAL_ACTION_POINT_FRAC = (0.8700, 0.7720)
# unknown 时短轮询重扫：升级动画/「升级成功」结束后面板淡入，`_wait_page` 凭
# 「本周已获得升级次数」+「当前礼包」两个标记就放行，那一帧正文读得很干净、右下
# 按钮区却可能整块漏识（2026-12-17 11:46 #872：9 框里按钮为 0，隔 0.6s 即完整）。
CARNIVAL_BUTTON_SETTLE_TRIES = 4
CARNIVAL_BUTTON_SETTLE_POLL_SEC = 0.6
CARNIVAL_UPGRADE_TEXTS = ("升级礼包", "升级")
CARNIVAL_CLAIM_TEXTS = ("领取",)
# 「已领取 / 已结束」这类终态：先于「领取」判，否则「已领取」会被当成还能领
CARNIVAL_DONE_TEXTS = ("已领取", "已领", "已结束", "已刷新")
# 「按钮暂不可用 / 周六05:00开放领取」：未到开放时间/升级条件（2026-12-15 11:12 实跑
# 帧，本周升级次数 2/5）。旧实现把「开放领取」里的「领取」当成可点按钮连点两次报失败；
# 这两个词优先于「领取」判，命中即按「未开放，跳过」处理（不是失败，也不算收益）。
CARNIVAL_LOCKED_TEXTS = ("按钮暂不可用", "开放领取")
# 用户口径「升级五次」→ 5；熔断上限留 8 次（OCR 偶尔漏读文案，多点两次无副作用，
# 按钮变「领取」后循环会自己停）
CARNIVAL_UPGRADE_TIMES = 5
CARNIVAL_UPGRADE_MAX = 8
# 点完「升级礼包」后要等**全屏升级动画**演完、面板回来才能判页：2026-12-14 实机
# 07:23:21 点下去，+1.8s 扫到的是只有「AR」「4」两个噪声框的金色开箱动画，
# +2.4s 是「升级成功」，约 +3~4s 面板才回来。旧实现点完只等 ACTION_COOLDOWN_SEC
# 就判页 → 把正常动画判成「升级后不在面板了」并落 #807。
CARNIVAL_UPGRADE_SETTLE_SEC = 12.0
# 用户口径「领完两次」（面板上最多两次领取），熔断 3 次
CARNIVAL_CLAIM_TIMES = 2
CARNIVAL_CLAIM_MAX = 3
# 收尾 ESC 次数：用户口径「两次 esc 回主界面」（一次关面板、一次退青崖书）
CARNIVAL_EXIT_ESC_PRESSES = 2
DEFAULT_CARNIVAL_TIMEOUT_SEC = 150.0

# ── 领取二次确认框 + 「升级次数还没满」的取舍（2026-12-19 实跑 #912）──────────
# 面板按钮**已经是「领取」**、但本周升级次数没满时（#912 实帧 3/5，条件行里
# 「获得2500风云令」「获得7000风云令」还是 0/1），点「领取」游戏不直接发奖，先弹一个
# 「提示」框：「本周可获取的礼包升级次数未达上限，是否确认领取当前礼包？」
# 左边「Esc 取消」、右边「空格 确定」。旧实现不认这个框（`_has_reward_popup` 只认
# 「恭喜获得/获得物品」），按钮区又照样读到「领取」，于是判「没领到」再点一次、
# 还提前 return 跳过了 ESC 收尾，把确认框留在屏上——落 #912。
# 也顺带纠正一个旧假设：按钮变「领取」≠ 本周升级次数已升满（#912 帧 3/5 就是「领取」），
# 判「该不该领」必须读顶部「本周已获得升级次数 N/M」这一行。
CARNIVAL_CONFIRM_TEXTS = ("是否确认领取当前礼包", "升级次数未达上限", "可获取的礼包升级次数")
CARNIVAL_CONFIRM_REGION_FRAC = (0.20, 0.30, 0.85, 0.70)
CARNIVAL_CONFIRM_CANCEL_TEXTS = ("取消",)
# 只认「确定」：正文「是否**确认**领取当前礼包」里也有「确认」，收进词表会把正文当成
# 确定按钮点（第一次跑套件就是这么点歪的）。按钮框还要求整串 ≤ 6 字（「空格确定」4 字）。
CARNIVAL_CONFIRM_OK_TEXTS = ("确定",)
CARNIVAL_CONFIRM_BUTTON_MAX_LEN = 6
# 弹框按钮实测（#912 取证帧 1919×1079）：取消 / Esc 取消 中心约 (0.355, 0.523)、
# 确定 / 空格 确定 中心约 (0.612, 0.523)。OCR 认不到按钮文字才用。
CARNIVAL_CONFIRM_CANCEL_POINT_FRAC = (0.3550, 0.5230)
CARNIVAL_CONFIRM_OK_POINT_FRAC = (0.6120, 0.5230)
# 顶部次数行「本周已获得升级次数3/5」（实帧 OCR 不带空格，也兼容「3 / 5」）
CARNIVAL_UPGRADE_COUNT_RE = re.compile(r"本周已获得升级次数\D{0,4}?(\d+)\s*/\s*(\d+)")
CARNIVAL_UPGRADE_COUNT_REGION_FRAC = (0.20, 0.06, 0.85, 0.20)
# 周重置 = **周一 04:00**（用户 2026-12-19 口径「应该是周一四点重置」）。可领窗口从
# 周六 05:00 开到下周一 04:00，所以「本周最后一次能领」= 周日整天 + 周一 04:00 前。
# 除了这个尾声窗口，次数没满就按「取消」处理：把剩下的升级次数留给本周后面的进度，
# 别用 3/5 这一档提前把礼包领走。
CARNIVAL_WEEK_RESET_WEEKDAY = 0  # datetime.weekday() 的周一
CARNIVAL_WEEK_RESET_HOUR = 4

# ── 每周日「风云宝箱」（2026-12-13 接入，看板左侧箱子 → 开箱 → 福袋 → 开宝奖励）──
# 用户口径：「每周日点那个宝箱，开启五次，再开五箱直到不足五箱，那就开一箱，没有箱子
# 就退出。左下角还有一排福袋随便点一个福袋图标，随后右上角就解锁了。小图标都点一下，
# esc 返回日课页面。」入口在青崖书看板**左侧**（右边那个是风云狂欢礼，别混）。
# 实测帧 1919×1079（2026-12-13 周日）：看板「本周风云宝箱」标签中心 (321,164)，箱子
# 中心 (330,355)，箱子右下角「15」= 已拥有箱数。
BOX_ENTRY_TEXTS = ("本周风云宝箱",)
# 只认标签那一行（0.152×窗高）：下面还有「本周风云宝箱与风云礼袋」长句（0.431），
# 不限定纵向会把那句当成入口。
BOX_ENTRY_REGION_FRAC = (0.02, 0.10, 0.34, 0.24)
# 标签中心 → 箱子中心：实测 (321,164) → (330,355)，差 0.177×窗高（点标签本身不开面板）
BOX_ENTRY_LABEL_DY = 0.177
# 实测箱子中心（OCR 认不到标签时才用）
BOX_ENTRY_POINT_FRAC = (0.1720, 0.3290)
# 看板左栏有「风云令 / 秘境宝库」两个页签（2026-12-15 手控：领完 100 日课点后左栏
# 自动切到「秘境宝库」并挂「可领取 / 打开」——此时「本周风云宝箱」标签不在场，
# 老代码退回 BOX_ENTRY_POINT_FRAC 点到的是秘境宝库图标）。找不到箱入口标签但能
# 看到「风云令」页签时，先点它切回风云令页再重读看板（已经在风云令页时点它无害）。
BOX_TAB_TEXTS = ("风云令",)
BOX_TAB_REGION_FRAC = (0.02, 0.70, 0.32, 0.80)
# 看板箱子右下角箱数角标（实测「15」在 (390,400)）；只做记录，不当跳过闸门
BOX_BADGE_REGION_FRAC = (0.16, 0.34, 0.27, 0.42)
BOX_BADGE_RE = re.compile(r"^(\d{1,3})$")
# 面板判据：专属标记 ≥2（顶部次数行 / 已拥有箱数 / 解锁进度 / 获取途径长句 /
# 两颗按钮）。**刻意不认「风云宝箱」**——看板左侧入口与面板标题都写着这四个字；
# 也不认「本周风云宝箱」——看板标签就是它。
BOX_PAGE_MARKERS = (
    "本周开宝次数", "本周解锁宝箱", "已拥有风云宝箱",
    "风云宝箱获取途径", "开启五次", "开启一次", "奖励预览",
)
BOX_PAGE_MIN_MARKERS = 2
# 开箱结果浮层：专属标记 ≥2（恭喜获得 / 再开五箱 / 再开一箱 / 退出）。
# 面板上没有「再开 X 箱」，两者互斥；「恭喜获得」单独也常在别的领奖浮层出现，
# 所以必须凑够两个才认。
BOX_RESULT_MARKERS = ("恭喜获得", "再开五箱", "再开一箱", "退出")
BOX_RESULT_MIN_MARKERS = 2
# 面板两颗按钮：OCR 把「开启」和「五次/一次」拆成两个框（实测 (1719,660)+(1719,694)），
# 所以按「五次」「一次」这两个词定位，再限定在面板右半（x≥0.72）避开别的文案。
BOX_OPEN_FIVE_TEXTS = ("开启五次", "五次")
BOX_OPEN_ONE_TEXTS = ("开启一次", "一次")
BOX_OPEN_REGION_FRAC = (0.72, 0.56, 1.0, 0.86)
BOX_OPEN_FIVE_POINT_FRAC = (0.8958, 0.6274)
BOX_OPEN_ONE_POINT_FRAC = (0.8275, 0.7702)
# 结果浮层三颗按钮（实测 退出 (539,983) / 再开一箱 (892,984) / 再开五箱 (1313,984)）
BOX_RESULT_BTN_REGION_FRAC = (0.15, 0.85, 0.85, 0.99)
BOX_RESULT_EXIT_TEXTS = ("退出",)
BOX_RESULT_FIVE_TEXTS = ("再开五箱",)
BOX_RESULT_ONE_TEXTS = ("再开一箱",)
BOX_RESULT_EXIT_POINT_FRAC = (0.2809, 0.9110)
BOX_RESULT_FIVE_POINT_FRAC = (0.6842, 0.9119)
BOX_RESULT_ONE_POINT_FRAC = (0.4649, 0.9119)
# 剩余箱数：浮层右上角「风云宝箱：13」（实测 (1614,134)）。限定 x≥0.70 是为了避开
# 面板中部的「已拥有风云宝箱:15」——后者也含「风云宝箱」四个字。
BOX_REMAIN_REGION_FRAC = (0.70, 0.03, 1.0, 0.22)
BOX_REMAIN_RE = re.compile(r"风云宝箱[：:]?(\d+)")
# 面板「已拥有风云宝箱:15」 / 顶部「本周开宝次数：0」——开箱前后的硬证据
BOX_OWNED_RE = re.compile(r"已拥有风云宝箱[：:]?(\d+)")
BOX_TIMES_RE = re.compile(r"本周开宝次数[：:]?(\d+)")
BOX_TIMES_REGION_FRAC = (0.70, 0.02, 1.0, 0.10)
# 左下风云礼袋：实测四个袋子中心 (376,928)/(526,928)/(676,928)/(826,928)，袋下数字
# 「4800/5100/5400/5700」在 (375,981) 一带；数字每帧会整体漂移 15px 左右（布局随
# 「风云令累积」数值宽度变化），所以优先按数字 x 定位再上提，认不到退回实测点。
# 袋/图标领完后会在图标上叠「已领」小字（只作辅助证据）。
BOX_BAG_NUMBER_REGION_FRAC = (0.15, 0.88, 0.52, 0.94)
BOX_BAG_REGION_FRAC = (0.15, 0.78, 0.50, 0.92)
BOX_BAG_NUMBER_RE = re.compile(r"^\d{3,5}$")
# 数字中心 → 袋中心：实测 981 → 928，差 0.049×窗高
BOX_BAG_LABEL_DY = -0.049
BOX_BAG_POINTS_FRAC = (
    (0.1962, 0.8601), (0.2744, 0.8601), (0.3525, 0.8601), (0.4307, 0.8601),
)
# 右上角「开宝奖励」三颗小图标：实测 已领 标签中心 (1547,132)/(1651,132)/(1755,132)
# （图标本体就在标签正下方，间距 104px）；OCR 常认不到图标本身，按实测点逐个点。
BOX_REWARD_ICON_POINTS_FRAC = (
    (0.8061, 0.1223), (0.8603, 0.1223), (0.9145, 0.1223),
)
BOX_REWARD_ICON_REGION_FRAC = (0.75, 0.08, 1.0, 0.18)
# 「已领」标签（袋/图标领完后出现）：只作辅助证据——全窗 OCR 对小字常读成
# 「色领」，所以真正判成功的是「恭喜获得」浮层，而不是这两个字
BOX_CLAIMED_TEXTS = ("已领",)
# 开箱循环熔断：15 个箱子 = 3~4 轮「再开五箱」，给 20 轮足够（防 OCR 漏读时空转）
BOX_OPEN_MAX_ROUNDS = 20
BOX_RESULT_WAIT_SEC = 10.0
BOX_OPEN_WAIT_SEC = 10.0
# 开箱动画轮询：点一次「再开 X 箱」后最多等 6×0.8s 看剩余箱数变化，
# 没变化就不再当作「已开完」而是留给下一轮按真实箱数重新决策（防连点动画中按钮）
BOX_OPEN_POLL_TRIES = 6
# 未知界面兜底：用户口径「遇到不认识的界面/无法操作的未知节点可尝试 esc 回主界面」
BOX_ESC_RECOVER_TRIES = 2
DEFAULT_WEEKLY_BOX_TIMEOUT_SEC = 240.0

# ── 预算与熔断 ──────────────────────────────────────────────────────────────
DEFAULT_TIMEOUT_SEC = 600.0
# 接进一条龙后的默认预算：看板自身（含游历子任务）与 480s 登录接管、180s 战令挤在
# 同一个任务线程里，累计会顶到 600s 任务心跳阈值。步骤里写 timeout_sec 可覆盖。
CHAIN_TIMEOUT_SEC = 480.0
# 不认识的卡（副本/帮会活动/探索/竞技/剧情/创意工坊/身份/庄园…）点右上角刷新换任务：
# 2026-12-15 实机手控同一张卡连刷 9 次才出「好感度」（副本→帮会活动→探索→竞技→
# 剧情→创意工坊→身份→创意工坊→庄园→好感度，可重复、无次数限制）。刷新成功（卡名变了）
# 就允许对同一张卡接着刷，直到刷出子任务/可领卡；刷新失败或到上限 `REFRESH_MAX_PER_SLOT`
# 才放弃该卡（旧口径每卡只试一次会停在 80 日课点、拿不到 100 节点奖励）。
REFRESH_MAX_PER_SLOT = 15
DEFAULT_MAX_ROUNDS = 30
DEFAULT_CLAIM_ROUNDS = 5
# 子任务预算：游历沿用 nshm_youli.CHAIN_TIMEOUT_SEC，朋友圈给这么多
DEFAULT_MOMENTS_TIMEOUT_SEC = 120.0
ACTION_COOLDOWN_SEC = 1.2
PAGE_SETTLE_SEC = 1.5


# ── 基础工具：能复用的都复用 nshm_youli（OCR / 点击 / 等待 / 心跳 / 取证）─────

def _youli():
    """惰性拿 nshm_youli 模块：本模块与它共用 OCR、点击闸、可中断睡眠与心跳。"""
    from . import nshm_youli

    return nshm_youli


def _norm(text: str) -> str:
    """OCR 文本归一化：直接走无依赖的 ocr_text.normalize_ocr_text。

    刻意不绕 `nshm_youli` 与 `ocr_click_tester`：`plan_next_action` /
    `progress_100_point` 这些纯函数要能在没装 OCR 的测试环境里单独跑
    （套件直跑就是这个场景），且口径必须与全项目一致。
    """
    from .ocr_text import normalize_ocr_text

    return normalize_ocr_text(text)


def _sleep(seconds: float, stop_check: Optional[Callable[[], bool]] = None) -> bool:
    """转发 nshm_youli._sleep（统一契约，参数顺序与其它模块一致：秒数在前）。"""
    return _youli()._sleep(seconds, stop_check)


def _stopped(stop_check: Optional[Callable[[], bool]]) -> bool:
    return _youli()._stopped(stop_check)


def _scan(logger: logging.Logger, hwnd: int):
    """一次截图 + 一次 OCR：返回 (识别结果, PIL 截图, 区域)。像素判据与 OCR 共用一帧。

    为什么不各调各的：卡名与「领取」水印都在同一次 OCR 里，像素亮度也只是同一帧的
    截图；两次抓屏之间卡片可能正好换过（刷新/领取有动画），两帧不一致就会出现
    「名字是游历、水印是另一张卡的，其实是下一张」。
    """
    try:
        from .ocr_click_tester import _ocr_scan

        return _ocr_scan(logger, hwnd=hwnd)
    except Exception as exc:  # noqa: BLE001 - OCR/抓屏异常按「读不到」处理
        logger.debug("%s 截图/OCR 异常: %s", LOG_TAG, exc)
        return [], None, None


def _mean_brightness(image, box_frac: Tuple[float, float, float, float],
                     region) -> Optional[float]:
    """窗口比例框内的平均灰度（0~255）；取不到返回 None。"""
    if image is None or not region:
        return None
    try:
        from PIL import ImageStat

        left, top, w, h = region
        img_w, img_h = image.size
        x0, y0, x1, y1 = box_frac
        px = (
            max(0, min(img_w - 1, int(img_w * x0))),
            max(0, min(img_h - 1, int(img_h * y0))),
            max(1, min(img_w, int(img_w * x1))),
            max(1, min(img_h, int(img_h * y1))),
        )
        if px[2] <= px[0] or px[3] <= px[1]:
            return None
        patch = image.crop(px).convert("L")
        return float(ImageStat.Stat(patch).mean[0])
    except Exception:  # noqa: BLE001 - 缺 PIL/裁剪失败按「无亮度」处理
        return None


# ── 纯几何：卡槽 / 领取点 / 刷新点 / 点赞点 ────────────────────────────────

def card_boxes() -> List[Tuple[float, float, float, float]]:
    """推荐区五卡的窗口比例框，按从左到右排列。"""
    x0, x1 = CARD_X_RANGE
    y0, y1 = CARD_Y_RANGE
    step = (x1 - x0) / float(CARD_COUNT)
    return [(x0 + i * step, y0, x0 + (i + 1) * step, y1) for i in range(CARD_COUNT)]


def slot_index_of(fx: float) -> Optional[int]:
    """横向比例落在第几号卡（越界返回 None）。"""
    x0, x1 = CARD_X_RANGE
    if not (x0 <= fx <= x1):
        return None
    step = (x1 - x0) / float(CARD_COUNT)
    idx = int((fx - x0) / step)
    return max(0, min(CARD_COUNT - 1, idx))


def card_sample_box(box: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
    """亮度采样框：卡片内缩一点，避开描边与卡间缝隙。"""
    x0, y0, x1, y1 = box
    dx, dy = CARD_SAMPLE_INSET
    return (x0 + dx, y0 + dy, x1 - dx, y1 - dy)


def claim_point(box: Tuple[float, float, float, float]) -> Tuple[float, float]:
    """领取点击点：卡片横向中心、纵向 62%（「领取」水印所在带）。"""
    x0, y0, x1, y1 = box
    return ((x0 + x1) / 2.0, y0 + (y1 - y0) * CLAIM_POINT_DY)


def refresh_point(box: Tuple[float, float, float, float]) -> Tuple[float, float]:
    """刷新点击点：卡片右上角内缩（用户口径「每个任务右上角点击一下会刷新」）。"""
    x0, y0, x1, _y1 = box
    dx, dy = REFRESH_INSET
    return (x1 - dx, y0 + dy)


def like_point(count_box: Sequence[float]) -> Tuple[float, float]:
    """点赞点击点：点赞计数框左边缘往左 `LIKE_ICON_DX_FRAC`，纵向同计数中心。"""
    x_left = float(count_box[0])
    y_mid = (float(count_box[1]) + float(count_box[3])) / 2.0
    return (x_left + LIKE_ICON_DX_FRAC, y_mid)


def like_sample_box(point: Tuple[float, float]) -> Tuple[float, float, float, float]:
    hx, hy = LIKE_ICON_HALF_FRAC
    return (point[0] - hx, point[1] - hy, point[0] + hx, point[1] + hy)


# ── 看板读取（OCR 认卡名 + 像素认状态）─────────────────────────────────────

def _local_frac_box(item: Dict, region) -> Optional[Tuple[float, float, float, float]]:
    """OCR 项 → 窗口比例框（优先用截图局部 box，缺 box 时用屏幕 center 反算）。"""
    if not region:
        return None
    left, top, w, h = region
    if not w or not h:
        return None
    try:
        box = item.get("box")
        if box and len(box) == 4:
            x0, y0, x1, y1 = (float(box[0]) - left, float(box[1]) - top,
                              float(box[2]) - left, float(box[3]) - top)
        elif item.get("center"):
            cx = float(item["center"][0]) - left
            cy = float(item["center"][1]) - top
            x0, y0, x1, y1 = cx - 1, cy - 1, cx + 1, cy + 1
        else:
            return None
    except (TypeError, ValueError):
        return None
    return (x0 / w, y0 / h, x1 / w, y1 / h)


def titles_by_slot(results: Sequence[Dict], region) -> List[str]:
    """把卡名文字按卡槽归位：只看 `TITLE_BAND_Y` 这条带、只认落在卡槽里的字。

    为什么限定这条带：青崖书左侧有「本周风云宝箱 / 帮会增加」、下方有「日课点进度」，
    整页认字会把这些当卡名；标题带是实测量出来的五卡卡名行（0.570~0.645）。
    """
    out = [""] * CARD_COUNT
    band_y0, band_y1 = TITLE_BAND_Y
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cy = (fb[1] + fb[3]) / 2.0
        if not (band_y0 <= cy <= band_y1):
            continue
        idx = slot_index_of((fb[0] + fb[2]) / 2.0)
        if idx is None:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text:
            continue
        # 同一张卡可能被拆成两个字框：按 x 顺序拼接，短名字（1~4 字）才留
        joined = (out[idx] + text) if out[idx] else text
        out[idx] = joined[:8]
    return out


def claim_marker_slots(results: Sequence[Dict], region) -> List[bool]:
    """OCR 认卡片上的大号「领取」水印 → 每张卡是否可领。

    整词匹配（归一化后只由「领 / 取」组成，兼容 OCR 只认到一半）+ 框高
    ≥`CLAIM_MARKER_MIN_HEIGHT_FRAC`×窗高 + 中心落在卡片区域内。正文明细里的
    「领取经营收益」不是整词且字号小，不会命中；未做完的卡没有水印，亮度再高也不算
    可领（2026-12-14「剧组」就是被亮度误判成可领、连点 7 次）。
    """
    out = [False] * CARD_COUNT
    if not region:
        return out
    try:
        _left, _top, _w, h = region
    except (TypeError, ValueError):
        return out
    if not h:
        return out
    y0, y1 = CARD_Y_RANGE
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text or any(ch not in "领取" for ch in text):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        if (fb[3] - fb[1]) < CLAIM_MARKER_MIN_HEIGHT_FRAC:
            continue
        cy = (fb[1] + fb[3]) / 2.0
        if not (y0 <= cy <= y1):
            continue
        idx = slot_index_of((fb[0] + fb[2]) / 2.0)
        if idx is not None:
            out[idx] = True
    return out


def claimed_marker_slots(results: Sequence[Dict], region) -> List[bool]:
    """OCR 认卡片上的「已领」水印 → 每张卡是否已领（= 这一项今天已做完领过）。

    与 `claim_marker_slots` 同款：只认大字水印（框高 ≥ `CLAIM_MARKER_MIN_HEIGHT_FRAC`），
    文字必须含「已」且只由「已 / 领 / 取」组成——可领水印「领取」不带「已」，不会被
    算成已领。实机 OCR 常把相邻已领卡并成一个框（实测「已领已领已领」横跨 3 张卡、
    五张全领时「已领已领已领已领已领」），所以按框的横向跨度覆盖哪些卡槽中心来记：
    12-15 手控看板逐次都读到了已领水印（单框 conf 0.88~0.99、框高 ≈0.10 窗高）。
    用途：看板轮转跳过已领灰卡（`plan_next_action`），不会对已经领过的拍照/小镇
    再跑一遍子任务、也不会把已领子任务卡当「不认识的卡」刷掉。
    """
    out = [False] * CARD_COUNT
    if not region:
        return out
    try:
        _left, _top, _w, h = region
    except (TypeError, ValueError):
        return out
    if not h:
        return out
    y0, y1 = CARD_Y_RANGE
    boxes = card_boxes()
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text or "已" not in text or any(ch not in "已领取" for ch in text):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        if (fb[3] - fb[1]) < CLAIM_MARKER_MIN_HEIGHT_FRAC:
            continue
        cy = (fb[1] + fb[3]) / 2.0
        if not (y0 <= cy <= y1):
            continue
        for i, (cx0, _cy0, cx1, _cy1) in enumerate(boxes):
            center = (cx0 + cx1) / 2.0
            if fb[0] - 0.01 <= center <= fb[2] + 0.01:
                out[i] = True
    return out


def build_cards(
    titles: Sequence[str],
    brights: Sequence[Optional[float]],
    claimables: Optional[Sequence[bool]] = None,
    claimed_flags: Optional[Sequence[bool]] = None,
) -> List[Dict]:
    """卡槽 → 卡片状态列表：slot / title / bright / claimable / claimed。

    `claimable` 只认 `claim_marker_slots` 的「领取」水印结果；`claimed` 认 OCR「已领」
    水印（`claimed_marker_slots`，`read_board` 还会用亮度灰卡兜底）；`bright` 仅留作
    旁证，不再判可领。调用方没给 `claimables`/`claimed_flags` 时一律按 False 处理
    （宁少领一次，也不要盲点把「进入任务」当成「领取」）。
    """
    cards: List[Dict] = []
    for i, box in enumerate(card_boxes()):
        title = (titles[i] if i < len(titles) else "") or ""
        bright = brights[i] if i < len(brights) else None
        claimable = bool(claimables[i]) if claimables is not None and i < len(claimables) else False
        claimed = bool(claimed_flags[i]) if claimed_flags is not None and i < len(claimed_flags) else False
        cards.append({
            "slot": i,
            "box": box,
            "title": title,
            "bright": bright,
            "claimable": claimable,
            "claimed": claimed,
        })
    return cards


def read_board(logger: logging.Logger, hwnd: int) -> Optional[Dict]:
    """读一次青崖书看板：返回 {results, image, region, cards, is_board}；失败 None。"""
    results, image, region = _scan(logger, hwnd)
    if region is None:
        return None
    brights: List[Optional[float]] = [
        _mean_brightness(image, card_sample_box(box), region) for box in card_boxes()
    ]
    titles = titles_by_slot(results, region)
    claimables = claim_marker_slots(results, region)
    cards = build_cards(titles, brights, claimables, claimed_marker_slots(results, region))
    # 已领灰卡兜底：OCR 把「已领」读成「色领」时水印认不到，但已领卡实测 120~129、
    # 未做亮卡 150~223——亮度 < CLAIMED_BRIGHT_MAX 且不可领就按已领处理。
    for card in cards:
        if card["claimed"] or card["claimable"]:
            continue
        bright = card.get("bright")
        if bright is not None and bright < CLAIMED_BRIGHT_MAX:
            card["claimed"] = True
    return {
        "results": results,
        "image": image,
        "region": region,
        "cards": cards,
        "is_board": _youli()._is_qingyashu_page(results),
    }


def _board_snapshot(board: Optional[Dict]) -> Tuple[Tuple[int, bool, int], ...]:
    """看板状态指纹：每张卡的 (位次, 可领, 亮度档)；读不到看板返回空元组。

    为什么用亮度档而不是「日课点」数字：看板左下那排是**里程碑链**
    （当前 / 20 / 40 / 60 / 80 / 100 六个菱形），逐个菱形点亮的进度没有可靠的
    OCR 锚点，抄一个数字进判定等于凭空造判据；卡槽亮度则能区分「亮卡（未领）/
    灰卡（已领，120~129）」，配合 `claimable`（OCR「领取」水印）覆盖三态。
    注意：亮度**分不开「未做（150~223）」和「可领（234）」**，可领只认水印。

    亮度只取 `//20` 的档位而不是精确值：同一张卡两帧之间会抖几个像素，精确比对
    会把噪声当状态变化；而「亮卡变灰」是 100 量级的跳变，隔着档位也一定不同。
    """
    if not board or not board.get("is_board"):
        return ()
    rows: List[Tuple[int, bool, int]] = []
    for card in board.get("cards") or []:
        try:
            bright = card.get("bright")
            bucket = int(round(float(bright) / 20.0)) if bright is not None else -1
        except (TypeError, ValueError):
            bucket = -1
        rows.append((int(card["slot"]), bool(card.get("claimable")), bucket))
    return tuple(rows)


def _claimable_count(snapshot: Sequence[Tuple[int, bool, int]]) -> int:
    """指纹里可领卡的张数（收口摘要用：可领 5→2 说明真领掉了 3 张）。"""
    return sum(1 for row in snapshot or () if len(row) > 1 and row[1])


def _card_label(card: Dict) -> str:
    """卡片在日志/摘要里的名字：卡名认不到时用「卡 N」，别写空串。"""
    title = str(card.get("title") or "").strip()
    if title:
        return title
    try:
        return f"卡{int(card.get('slot', 0)) + 1}"
    except (TypeError, ValueError):
        return "卡?"


# 已领灰卡实测 120~129；未做亮卡 150~223、可领卡 234，140 落在两簇中间的空档里。
# 亮度只能分「已领灰」与「没领」，分不开未做与可领（可领只认 OCR 水印）。
CLAIMED_BRIGHT_MAX = 140.0


def _card_looks_claimed(card: Dict) -> bool:
    """卡片是否已是「已领」灰卡（收口判残留未做卡用）。

    可领（水印还在）或读不到亮度都不算已领——收口宁严勿松，没证据就是未确认。
    """
    if card.get("claimable"):
        return False
    bright = card.get("bright")
    if bright is None:
        return False
    try:
        return float(bright) < CLAIMED_BRIGHT_MAX
    except (TypeError, ValueError):
        return False


def unclaimed_card_labels(board: Optional[Dict]) -> List[str]:
    """收尾看板里还没领的卡（可领水印还在 / 亮卡未做 / 亮度读不到）。

    2026-12-15 收口改严：以前只要「有任意真收益」就写「日课完成」，这条实跑里
    五卡只清掉一张、日课点 40/100、游历/朋友圈/拍摄/副本都还亮着也记了成功。
    现在残留任意一张未领卡都算日课未完成。
    """
    if not board or not board.get("is_board"):
        return []
    out: List[str] = []
    for card in board.get("cards") or []:
        if not _card_looks_claimed(card):
            out.append(_card_label(card))
    return out


# ── 页面判据（登记在 tests/suite_page_judgement_policy.py）──────────────────

def _is_moments_page(results: Sequence[Dict]) -> bool:
    """朋友圈页：专属标记 ≥2（猜你喜欢/全服/本服/同城/按热度）。

    这五个词是朋友圈独有的（青崖书推荐区只有卡名、游历/小镇页只有收益与总览），
    因此 ≥2 就足以与看板互斥；刻意不认「朋友圈」三个字——那张卡就长在青崖书上，
    单词裸判会把看板当成朋友圈页。
    """
    texts = _youli()._texts(results)
    return _youli()._count_markers(texts, MOMENTS_PAGE_MARKERS) >= MOMENTS_PAGE_MIN_MARKERS


def _is_xiaoyuan_page(results: Sequence[Dict]) -> bool:
    """侠缘（好感度联系人）页：专属标记 ≥2（江湖友人/异世友人/萍踪/门客/相会）。

    刻意不认「好感度」三个字——那是青崖书推荐卡上的卡名，单词裸判会把看板认成侠缘页；
    这五个词只在侠缘页出现（青崖书/游历页/小镇页/朋友圈页都没有）。
    """
    texts = _youli()._texts(results)
    return _youli()._count_markers(texts, XIAOYUAN_PAGE_MARKERS) >= XIAOYUAN_PAGE_MIN_MARKERS


def _is_gift_page(results: Sequence[Dict]) -> bool:
    """赠礼面板：专属标记 ≥2（喜好笔记/长按查看物品描述/赠礼次数/品质）。"""
    texts = _youli()._texts(results)
    return _youli()._count_markers(texts, GIFT_PAGE_MARKERS) >= GIFT_PAGE_MIN_MARKERS


def _is_favor_page(results: Sequence[Dict]) -> bool:
    """相会后的「阿初」页：右侧动作列（闲谈/同游/寻访/邀访）+「手记」≥2。

    赠礼面板上右侧那一列文字**仍然可见**，所以必须先排除赠礼面板，否则两个页面
    会同时判 True——和 `_is_youli_page` 排除青崖书是同一个道理。
    """
    if _is_gift_page(results):
        return False
    texts = _youli()._texts(results)
    return _youli()._count_markers(texts, FAVOR_PAGE_MARKERS) >= FAVOR_PAGE_MIN_MARKERS


def _is_photo_page(results: Sequence[Dict]) -> bool:
    """拍照模式页：专属标记 ≥2（镜头移动/镜头距离/镜头旋转/影棚/街拍）。

    不认「模板 / 滤镜 / 动作 / 画面 / 灯光」——它们是左侧竖排页签的通用词，单词裸判
    容易把别的页面（含青崖书）认成拍照模式；顶部镜头提示与左下「影棚/街拍」只在
    拍照模式出现。
    """
    texts = _youli()._texts(results)
    return _youli()._count_markers(texts, PHOTO_PAGE_MARKERS) >= PHOTO_PAGE_MIN_MARKERS


def _is_photo_result_page(results: Sequence[Dict]) -> bool:
    """拍照结果海报：专属标记 ≥2（恭喜获得/点击空白处关闭/角色信息/游戏图标/一键美化）。

    浮层里带「获得了 交子…」的结算行，只有**真的拍成了**才会出现，所以拍照子任务
    的成功只认它——「按了回车」不等于「拍到了」。
    """
    texts = _youli()._texts(results)
    return (_youli()._count_markers(texts, PHOTO_RESULT_MARKERS)
            >= PHOTO_RESULT_MIN_MARKERS)


def _is_carnival_page(results: Sequence[Dict]) -> bool:
    """风云狂欢礼面板：专属标记 ≥2（本周已获得升级次数/当前礼包/概率获得以下奖励/升级礼包）。

    **刻意不认「风云狂欢礼」**——青崖书看板右下角就写着这五个字，单词裸判会把看板
    认成面板。标记里那四个词只在面板里出现（顶部次数行、左侧「当前礼包」、
    中段「概率获得以下奖励」、右下按钮），看板/游历/小镇/朋友圈页都没有。
    """
    texts = _youli()._texts(results)
    return _youli()._count_markers(texts, CARNIVAL_PAGE_MARKERS) >= CARNIVAL_PAGE_MIN_MARKERS


def _is_box_page(results: Sequence[Dict]) -> bool:
    """每周「风云宝箱」面板：专属标记 ≥2（本周开宝次数/本周解锁宝箱/已拥有风云宝箱/
    风云宝箱获取途径/开启五次/开启一次/奖励预览）。

    两种互斥：①**刻意不认「风云宝箱」**——看板左侧入口标签就叫「本周风云宝箱」，
    面板标题也是「风云宝箱」；②先排掉开箱结果浮层：浮层里盖着面板、顶部「本周开宝
    次数」仍可能被读到，但它有「再开五箱/再开一箱/退出」，必须按浮层处理。"""
    if _is_box_result_page(results):
        return False
    texts = _youli()._texts(results)
    return _youli()._count_markers(texts, BOX_PAGE_MARKERS) >= BOX_PAGE_MIN_MARKERS


def _is_box_result_page(results: Sequence[Dict]) -> bool:
    """开箱结果浮层：专属标记 ≥2（恭喜获得/再开五箱/再开一箱/退出）。

    「恭喜获得」是通用领奖词，单认它会和拍奖/赠礼浮层串页；再开五箱/再开一箱只在
    这个浮层出现，所以要求凑够两个。"""
    texts = _youli()._texts(results)
    return (_youli()._count_markers(texts, BOX_RESULT_MARKERS)
            >= BOX_RESULT_MIN_MARKERS)


def gift_count(results: Sequence[Dict]) -> Optional[Tuple[int, int]]:
    """从「赠礼次数 N/M」读出 (已用, 上限)；读不到返回 None。

    这是赠礼成功的**硬判据**：实帧赠送前后 50/50 → 49/50。读不到就不写成功。
    """
    for text in _youli()._texts(results):
        match = GIFT_COUNT_RE.search(text)
        if not match:
            continue
        try:
            return int(match.group(1)), int(match.group(2))
        except (TypeError, ValueError):
            continue
    return None


def gift_name_texts(results: Sequence[Dict], region) -> List[str]:
    """礼物名条（面板下半部「布老虎」那一行）里读到的文字，按出现顺序。

    未选中礼物时这一带是空的，选中后才出现名字——「选中了没」就靠它判，
    不靠「点了就是选中」。
    """
    x0, y0, x1, y1 = GIFT_NAME_BAND_FRAC
    out: List[str] = []
    for item in results or []:
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        text = _norm(str(item.get("text") or ""))
        if text:
            out.append(text)
    return out


# ── 决策（纯函数：给定看板状态，挑下一个动作）───────────────────────────────

def subtask_key(title: str) -> Optional[str]:
    """卡名 → 子任务键（town / youli / moments / favor）；不是子任务卡返回 None。

    卡名可能带版本噪声（「小镇（1）」/「朋友圈·新」），所以按关键词包含判断，
    不按整串比；找不到对应子任务时返回 None，交给刷新通道。
    """
    norm = _norm(str(title or ""))
    if not norm:
        return None
    for words, key, _label in SUBTASK_CARDS:
        if any(_norm(w) in norm for w in words):
            return key
    return None


def plan_next_action(
    cards: Sequence[Dict],
    done_titles: Sequence[str],
    tried_refresh: Sequence[int],
    allow_refresh: bool = True,
    skip_slots: Sequence[int] = (),
) -> Tuple[str, Optional[int]]:
    """看板状态 → 下一个动作。**子任务没有固定先后**，认得出哪张就做哪张。

    用户 2026-12-16 口径：「子任务没有顺序，是看识别的，哪个刷出来了做哪个，刷到游历
    走游历路径，刷到小镇走小镇路径，免得你已经刷到其中一个了但是非要刷到另一个浪费
    时间」。所以每轮按**卡位次（从左到右）**挑第一个「认得出且今天还没做过」的子任务卡，
    完全不看它是小镇还是游历（也不会因为想要另一张而先点别的卡）。

    1. `claim`：任意可领卡（领完变灰，不再参与后续判断）；
    2. `town` / `youli` / `moments` / `favor`：卡位次最靠前的未做子任务卡
       （已领灰卡 `claimed` = 今天已做完领过，跳过——不然已领的拍照/小镇会被
       当成未做子任务再跑一遍）；
    3. `refresh`：不认识的卡（且没试过刷新）→ 点右上角换任务；子任务卡即使
       带噪声也不会被刷掉；
    4. `done`：没有可做的事。

    `skip_slots`：本轮「点了没到账」的卡位次。`claimable` 只认 OCR 的「领取」水印，
    点击没到账/把卡片点开时水印还在、它**不会变**，所以这类卡必须被显式跳过——否则
    每轮都会再选中同一张卡，2026-12-14 12:51 实跑就是这样把同一张「剧组」卡连点了 7 次。
    `tried_refresh` 是「刷不动/刷到上限」的卡位次集合（由编排层累计后传入——
    刷新成功只换出一张新的未知卡时**不**进来，下一轮还会接着刷同一张）。
    """
    done = {_norm(str(t)) for t in done_titles if str(t or "").strip()}
    tried = {int(s) for s in tried_refresh}
    skipped = {int(s) for s in skip_slots}
    for card in cards:
        if card.get("claimable") and int(card["slot"]) not in skipped:
            return "claim", int(card["slot"])
    for card in cards:
        if card.get("claimable") or card.get("claimed"):
            continue
        key = subtask_key(card.get("title") or "")
        if key is None or _norm(SUBTASK_LABELS[key]) in done:
            continue
        return key, int(card["slot"])
    if allow_refresh:
        for card in cards:
            slot = int(card["slot"])
            title = _norm(str(card.get("title") or ""))
            if card.get("claimable") or card.get("claimed") or slot in tried:
                continue
            if subtask_key(title) is not None:
                continue
            if title and title in done:
                continue
            return "refresh", slot
    return "done", None


def progress_100_point(results: Sequence[Dict], region) -> Optional[Tuple[float, float]]:
    """左下「日课点进度」100 节点的点击点（窗口比例）；认不到返回 None。

    优先 OCR 找「100」再往上提一颗菱形的高度；没有就把候选文字放宽成「含 100」的
    短串（OCR 偶尔把 100 读成 10O / 1OO，短串仍能拦住长数字如 1000）。
    """
    if not region:
        return None
    x0, y0, x1, y1 = PROGRESS_REGION_FRAC
    best = None
    best_x = -1.0
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text or len(text) > 4:
            continue
        if not any(w in text for w in PROGRESS_100_TEXTS):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        if cx > best_x:
            best, best_x = (cx, cy), cx
    if best is None:
        return None
    return (best[0], best[1] + PROGRESS_NODE_DY)


def weekly_activity_claim_points(
    results: Sequence[Dict], region,
) -> List[Tuple[float, float]]:
    """看板底部「周活跃奖励」进度条上所有可领节点的点击点（窗口比例，从左到右）。

    可领只认节点图标上方的「可领取」气泡（实帧 conf 1.00；领完后气泡消失、图标叠
    「已领」——OCR 对「已领」小字常只读出半边「领」，所以不用「已领」反判）。
    点击点取气泡中心正下方 `WEEKLY_ACTIVITY_ICON_DY` 处的奖励图标：实帧气泡中心
    (0.3768, 0.8174)、图标中心 y≈0.875。区域限定 `WEEKLY_ACTIVITY_REGION_FRAC`
    把「日课点进度 / 当前进度」与右边的「探域寻珍 / 风云狂欢礼」挡在外面。
    """
    if not region:
        return []
    x0, y0, x1, y1 = WEEKLY_ACTIVITY_REGION_FRAC
    points: List[Tuple[float, float]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text or not any(_norm(w) in text for w in WEEKLY_ACTIVITY_CLAIMABLE_TEXTS):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        points.append((cx, min(0.995, cy + WEEKLY_ACTIVITY_ICON_DY)))
    points.sort(key=lambda p: p[0])
    return points


# ── 风云狂欢礼：入口点 / 角标 / 按钮状态（纯函数，实机帧量出来的比例）─────────

def carnival_entry_point(results: Sequence[Dict], region) -> Tuple[float, float]:
    """看板右下角「风云狂欢礼」箱子的点击点（窗口比例）。

    实帧里箱子在「风云狂欢礼」标签**正下方** `CARNIVAL_ENTRY_LABEL_DY`（0.083×窗高）
    处——点标签本身或右上角「新」角标都不会打开面板，必须落到箱子上。OCR 认不到
    标签（或标签被角标挡掉半个字）时退回实测比例 `CARNIVAL_ENTRY_POINT_FRAC`。
    """
    x0, y0, x1, y1 = CARNIVAL_ENTRY_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not any(_norm(w) in text for w in CARNIVAL_ENTRY_TEXTS):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        return (cx, min(0.995, cy + CARNIVAL_ENTRY_LABEL_DY))
    return CARNIVAL_ENTRY_POINT_FRAC


def carnival_badge(results: Sequence[Dict], region) -> Optional[Tuple[int, int]]:
    """看板右下角箱子下方的「5/1」角标 → (升级次数, 可领次数)；读不到返回 None。

    用户口径里的「右下角 5/1」就是它：`5` = 本周拿到的升级次数、`1` = 可领次数。
    两格都是 0 说明本周已经做完，可以不开面板直接跳过（少一次进页面）。
    左侧「探域寻珍 4/8」同样长成 `N/M` 的样子，靠 `CARNIVAL_BADGE_REGION_FRAC`
    的 x≥0.86 把它挡在外面。
    """
    x0, y0, x1, y1 = CARNIVAL_BADGE_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        match = CARNIVAL_BADGE_RE.match(_norm(str(item.get("text") or "")))
        if not match:
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        try:
            return int(match.group(1)), int(match.group(2))
        except (TypeError, ValueError):
            continue
    return None


def carnival_button(
    results: Sequence[Dict], region,
) -> Tuple[str, Optional[Tuple[float, float]]]:
    """面板右下角那颗按钮 → (状态, 点击点比例)。

    状态就是按钮文案：`upgrade`（「升级礼包」）/ `claim`（「领取」）/
    `done`（「已领取」「已结束」）/ `locked`（「按钮暂不可用 / 开放领取」，未开放）/
    `unknown`（这块区域一个字都没认出来）。
    **先判 locked / done 再判 claim**：否则「已领取」「周六05:00开放领取」里的「领取」
    都会被当成还能再领一次（后者 2026-12-15 实跑把未开放的面板连点两次报失败）。
    只在这块区域里认字，避开面板中段「概率获得以下奖励」里的奖励名。
    """
    x0, y0, x1, y1 = CARNIVAL_ACTION_REGION_FRAC
    hits: Dict[str, Tuple[float, float]] = {}
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text:
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        point = (cx, cy)
        if any(_norm(w) in text for w in CARNIVAL_LOCKED_TEXTS):
            hits.setdefault("locked", point)
        elif any(_norm(w) in text for w in CARNIVAL_DONE_TEXTS):
            hits.setdefault("done", point)
        elif any(_norm(w) in text for w in CARNIVAL_CLAIM_TEXTS):
            hits.setdefault("claim", point)
        elif any(_norm(w) in text for w in CARNIVAL_UPGRADE_TEXTS):
            hits.setdefault("upgrade", point)
    for state in ("locked", "done", "claim", "upgrade"):
        if state in hits:
            return state, hits[state]
    return "unknown", None


def _carnival_button_settled(
    logger, hwnd, results: Sequence[Dict], region, stop_check,
) -> Tuple[str, Optional[Tuple[float, float]], Sequence[Dict], object]:
    """读按钮文案；unknown 时短轮询重扫，等面板淡入落定再定论。

    2026-12-17 11:46 实机 #872：点完「升级礼包」→「升级成功」过后面板淡入，
    `_wait_page` 见到「本周已获得升级次数3/5」+「当前礼包」就返回；这一帧正文读得
    很干净，右下按钮区却整块漏识（按钮还没渲染/被淡入压住），`carnival_button`
    返回 unknown。旧实现据此在升级过一次后直接收口，把一次已经成功的升级写成
    「既没升级也没领取」。unknown 不再立刻当终局：每 0.6s 重扫一帧（有上限），
    仍读不出才交回调用方按 unknown 处理（盲点一次/如实失败）。
    """
    state, btn = carnival_button(results, region)
    for _ in range(CARNIVAL_BUTTON_SETTLE_TRIES):
        if state != "unknown" or _stopped(stop_check):
            break
        if not _sleep(CARNIVAL_BUTTON_SETTLE_POLL_SEC, stop_check):
            break
        fresh, _image, fresh_region = _scan(logger, hwnd)
        if fresh_region is None:
            break
        results, region = fresh, fresh_region
        state, btn = carnival_button(results, region)
    return state, btn, results, region


def carnival_upgrade_count(
    results: Sequence[Dict], region,
) -> Optional[Tuple[int, int]]:
    """面板顶部「本周已获得升级次数 3/5」→ (3, 5)；读不到返回 None。

    这条行是**唯一**能区分「已升满、该领」和「没满、但按钮已经写着领取」的证据：
    2026-12-19 #912 实帧里次数只有 3/5，右下角按钮却已经是「领取」（剩下两次要靠
    条件行里还没达成的「获得2500风云令 / 获得7000风云令」拿到）。旧实现只看按钮文案，
    把「3/5 + 领取」当成「该领了」直接点下去，撞上游戏的确认框。
    """
    x0, y0, x1, y1 = CARNIVAL_UPGRADE_COUNT_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        match = CARNIVAL_UPGRADE_COUNT_RE.search(_norm(str(item.get("text") or "")))
        if not match:
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        try:
            return int(match.group(1)), int(match.group(2))
        except (TypeError, ValueError):
            continue
    return None


def carnival_claim_confirm(
    results: Sequence[Dict], region,
) -> Optional[Dict[str, Tuple[float, float]]]:
    """「本周可获取的礼包升级次数未达上限，是否确认领取当前礼包？」这个确认框。

    命中返回 `{"cancel": (窗口x, 窗口y), "ok": (窗口x, 窗口y)}`（都是窗口比例，
    直接喂 `_click_frac`）；不是这个框返回 None。

    认框**必须靠正文**（`CARNIVAL_CONFIRM_TEXTS`）：光有「取消 / 确定」两个词不算，
    别的面板（赠礼二次确认之类）也有。正文认不到就当没这个框，宁可走原来的
    「点了没到账」也不乱点确定——按 2026-12-19 用户口径，点「确定」= 用当前档位
    提前领走，剩下的升级次数作废，不能猜。
    """
    items: List[Tuple[str, Dict]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if text:
            items.append((text, item))
    if not any(any(_norm(w) in text for w in CARNIVAL_CONFIRM_TEXTS)
               for text, _item in items):
        return None

    def point(words, fallback: Tuple[float, float]) -> Tuple[float, float]:
        x0, y0, x1, y1 = CARNIVAL_CONFIRM_REGION_FRAC
        for text, item in items:
            # 正文行（含「是否确认领取当前礼包」）先排除，再看是不是按钮：
            # 正文字数也远超 CARNIVAL_CONFIRM_BUTTON_MAX_LEN。
            if any(_norm(w) in text for w in CARNIVAL_CONFIRM_TEXTS):
                continue
            if len(text) > CARNIVAL_CONFIRM_BUTTON_MAX_LEN:
                continue
            if not any(_norm(w) in text for w in words):
                continue
            fb = _local_frac_box(item, region)
            if fb is None:
                continue
            cx = (fb[0] + fb[2]) / 2.0
            cy = (fb[1] + fb[3]) / 2.0
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                return cx, cy
        return fallback

    return {
        "cancel": point(CARNIVAL_CONFIRM_CANCEL_TEXTS, CARNIVAL_CONFIRM_CANCEL_POINT_FRAC),
        "ok": point(CARNIVAL_CONFIRM_OK_TEXTS, CARNIVAL_CONFIRM_OK_POINT_FRAC),
    }


def is_claim_tail_window(now: Optional[datetime.datetime] = None) -> bool:
    """现在是不是「本周最后一次能领」的尾声（周重置周一 04:00）。

    用户 2026-12-19 口径：「应该是周一四点重置」。可领窗口从周六 05:00 开到下周一
    04:00，所以**周日整天 + 周一 04:00 前**都是「再不确认领取就要作废」的尾声——
    这期间即使升级次数没满也点「确定」把礼包领走；其余日子没满就按「取消」，
    把剩下的升级次数留给本周后面的周课点/风云令进度。
    """
    now = now or datetime.datetime.now()
    weekday = now.weekday()
    if weekday == 6:  # 周日
        return True
    return weekday == CARNIVAL_WEEK_RESET_WEEKDAY and now.hour < CARNIVAL_WEEK_RESET_HOUR


# ── 每周风云宝箱：入口 / 箱数 / 按钮 / 礼袋与小图标点位（纯函数）───────────

def box_entry_point(results: Sequence[Dict], region) -> Tuple[float, float]:
    """看板左侧「本周风云宝箱」箱子的点击点（窗口比例）。

    实测：标签中心 (0.167, 0.152) → 箱子中心 (0.172, 0.329)，差 `BOX_ENTRY_LABEL_DY`
    (0.177×窗高)。OCR 认不到标签（或只认到半句）时退回实测 `BOX_ENTRY_POINT_FRAC`。
    纵向限定 `BOX_ENTRY_REGION_FRAC` 是为了避开下方「本周风云宝箱与风云礼袋」。
    """
    x0, y0, x1, y1 = BOX_ENTRY_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not any(_norm(w) in text for w in BOX_ENTRY_TEXTS):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        return (cx, min(0.995, cy + BOX_ENTRY_LABEL_DY))
    return BOX_ENTRY_POINT_FRAC


def box_badge(results: Sequence[Dict], region) -> Optional[int]:
    """看板左侧箱子右下角的箱数角标（实测「15」）；读不到返回 None。

    只做日志记录与「本周已开完」的提示，**不当跳过闸门**：实测该角标常常不被 OCR
    读到，靠它做闸门会天天跳过。
    """
    x0, y0, x1, y1 = BOX_BADGE_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        match = BOX_BADGE_RE.match(_norm(str(item.get("text") or "")))
        if not match:
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        try:
            return int(match.group(1))
        except (TypeError, ValueError):
            continue
    return None


def box_owned_count(results: Sequence[Dict]) -> Optional[int]:
    """面板「已拥有风云宝箱:15」的箱数；读不到返回 None。"""
    for text in _youli()._texts(results):
        match = BOX_OWNED_RE.search(text)
        if not match:
            continue
        try:
            return int(match.group(1))
        except (TypeError, ValueError):
            continue
    return None


def box_remaining_count(results: Sequence[Dict], region) -> Optional[int]:
    """开箱结果浮层右上角「风云宝箱：13」的剩余箱数；读不到返回 None。

    限定 x≥0.70：面板中部的「已拥有风云宝箱:15」也带「风云宝箱」四个字，且归一化后
    同样能撞上这个正则。
    """
    x0, y0, x1, y1 = BOX_REMAIN_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if "已拥有" in text:
            continue
        match = BOX_REMAIN_RE.search(text)
        if not match:
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        try:
            return int(match.group(1))
        except (TypeError, ValueError):
            continue
    return None


def box_open_times(results: Sequence[Dict], region) -> Optional[int]:
    """面板顶部「本周开宝次数：0」；这是「真开过箱」的硬证据（开完 29）。"""
    x0, y0, x1, y1 = BOX_TIMES_REGION_FRAC
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        match = BOX_TIMES_RE.search(_norm(str(item.get("text") or "")))
        if not match:
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        try:
            return int(match.group(1))
        except (TypeError, ValueError):
            continue
    return None


def box_text_point(
    results: Sequence[Dict], region, words: Sequence[str], region_frac,
) -> Optional[Tuple[float, float]]:
    """在指定区域里按词表找一条 OCR 结果，返回其中心（窗口比例）；找不到 None。"""
    x0, y0, x1, y1 = region_frac
    norm_words = tuple(_norm(w) for w in words if _norm(w))
    best: Optional[Tuple[float, float]] = None
    best_conf = -1.0
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text or not any(w in text for w in norm_words):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        if conf > best_conf:
            best, best_conf = (cx, cy), conf
    return best


def box_open_button(
    results: Sequence[Dict], region,
) -> Tuple[str, Optional[Tuple[float, float]]]:
    """面板「开启五次 / 开启一次」两颗按钮 → (状态, 点击点)。

    OCR 把按钮拆成「开启」+「五次/一次」两个框，所以按「五次」「一次」定位；
    两颗都认不到返回 `unknown`，交给调用方决定是否退回实测点。
    """
    five = box_text_point(results, region, BOX_OPEN_FIVE_TEXTS, BOX_OPEN_REGION_FRAC)
    if five is not None:
        return "five", five
    one = box_text_point(results, region, BOX_OPEN_ONE_TEXTS, BOX_OPEN_REGION_FRAC)
    if one is not None:
        return "one", one
    return "unknown", None


def box_result_button(
    results: Sequence[Dict], region,
) -> Tuple[str, Optional[Tuple[float, float]]]:
    """开箱结果浮层的三颗按钮 → (`exit` / `five` / `one`, 点击点)。

    注意「再开五箱」是灰色禁用状态时**文字仍在**（2026-12-13 实帧：剩 4 箱时
    它变灰），所以能不能开五箱只能看右上角剩余箱数，不能看按钮能否点击。
    """
    order = (
        ("exit", BOX_RESULT_EXIT_TEXTS),      # 先判退出：它最短，不会被前缀撞上
        ("five", BOX_RESULT_FIVE_TEXTS),
        ("one", BOX_RESULT_ONE_TEXTS),
    )
    for state, words in order:
        pt = box_text_point(results, region, words, BOX_RESULT_BTN_REGION_FRAC)
        if pt is not None:
            return state, pt
    return "unknown", None


def box_bag_points(results: Sequence[Dict], region) -> List[Tuple[float, float]]:
    """左下风云礼袋的点击点：优先按袋下数字定位（数字大、OCR 稳），否则用实测点。

    数字每帧会整体漂移十几像素（「风云令累积」数值宽度变化导致），固定点容差够，
    但按数字算更稳；数字中心 → 袋中心上提 `BOX_BAG_LABEL_DY`。
    """
    x0, y0, x1, y1 = BOX_BAG_NUMBER_REGION_FRAC
    found: List[Tuple[float, float]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not BOX_BAG_NUMBER_RE.match(text):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        found.append((cx, cy + BOX_BAG_LABEL_DY))
    if len(found) >= 2:
        found.sort(key=lambda pt: pt[0])
        return found
    return list(BOX_BAG_POINTS_FRAC)


def box_claimed_marks(results: Sequence[Dict], region, region_frac) -> int:
    """区域里「已领」标签的个数（辅助证据）。全窗 OCR 对小字常读成「色领」，
    所以它只用于「多认到几条就是多领了几个」的倾向判断，不单独当成功判据。"""
    x0, y0, x1, y1 = region_frac
    count = 0
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not any(_norm(w) in text for w in BOX_CLAIMED_TEXTS):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            count += 1
    return count


# ── 动作：进看板 / 领取 / 刷新 / 游历 / 朋友圈 / 100 进度 ───────────────────

def _click_frac(logger: logging.Logger, rect, frac: Tuple[float, float]) -> bool:
    return _youli()._click_frac(logger, rect, (float(frac[0]), float(frac[1])))


def _press_escape(logger: logging.Logger) -> None:
    _youli()._press_escape(logger)


def _ensure_board(logger, hwnd, step, stop_check) -> Tuple[bool, str]:
    """回到青崖书看板：主世界 → F1（已经在看板上就直接过）。"""
    y = _youli()
    rect = y._rect(hwnd)
    if not rect:
        return False, "窗口区域取不到（最小化/句柄失效）"
    ok, detail, _results = y._ensure_main_world(logger, hwnd, stop_check)
    if not ok:
        return False, f"起点不是可识别的界面：{detail}"
    ok, detail, _results = y._open_qingyashu(logger, hwnd, step, stop_check, rect)
    if not ok:
        return False, detail
    return True, detail


def _claim_one(logger, hwnd, rect, card, stop_check) -> Tuple[bool, str]:
    """点一张可领卡的「领取」，**确认到账**才返回成功。

    成功判据（任一）：
      ① 点完出现领奖浮层（`nshm_youli.REWARD_POPUP_TEXTS`：恭喜获得 / 获得物品）；
      ② 重读看板，那张卡的「领取」水印消失（`claimable` 由 True 变 False）。

    为什么必须验到账（2026-12-14 12:51 实跑事故）：旧实现只保证「点下去了」就
    return True，同一张卡因此能被一路连点到轮次上限，收口又把这个**点击计数**
    （`claims`）当成收益，于是「日课点 0、五卡全未完成」的一天被写成
    「日课完成：领取 7 次」（同一张「剧组」卡连点 7 次，一次都没领到）。

    失败只如实回报（`"用户停止"` 由调用方直接收口），这里不中断整块日课——其余卡、
    100 进度与回大世界照走，最后由收口判失败并把未到账明细写进摘要。
    """
    y = _youli()
    slot = int(card["slot"])
    name = _card_label(card)
    pt = claim_point(card["box"])
    logger.info("%s 领取「%s」@ 比例 %s", LOG_TAG, name, (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return False, "领取点击失败（前台归属闸拒绝/坐标异常）"
    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止"

    # ① 领奖浮层 = 到账的最强证据（「恭喜获得」只在真领到时出现），先取证再关掉
    popup = _scan(logger, hwnd)[0]
    if y._hit(y._texts(popup), y.REWARD_POPUP_TEXTS):
        y._dismiss_popups(logger, hwnd, stop_check)
        _sleep(ACTION_COOLDOWN_SEC, stop_check)
        return True, f"已领取「{name}」（出现领奖浮层）"

    # ② 没有浮层：重读看板，看这张卡的「领取」水印是不是没了
    board = read_board(logger, hwnd)
    if board is None:
        return False, f"点了「{name}」后读不到看板，无法确认是否到账"
    if not board["is_board"]:
        # 点到卡片主体会把子任务页打开（「领取」只在卡片角落）：ESC 回看板，如实报未到账
        _press_escape(logger)
        _sleep(ACTION_COOLDOWN_SEC, stop_check)
        return False, f"点了「{name}」把卡片点开了（进到子任务页），没出现领奖浮层"
    for item in board["cards"]:
        if int(item["slot"]) != slot:
            continue
        if not item.get("claimable"):
            return True, f"已领取「{name}」（卡片已变灰）"
        return False, f"点了「{name}」但卡片仍是可领状态（未到账）"
    return False, f"重读看板找不到第 {slot + 1} 张卡（版式变了？）"


def _refresh_card(logger, hwnd, rect, card, stop_check) -> Tuple[bool, str, str]:
    """点卡片右上角刷新任务；成功判据是**这张卡的卡名变了**。

    返回 (是否换成新任务, 说明, 新卡名)。点了没变化、或页面被点走，都算「刷不了」。
    """
    before = str(card.get("title") or "")
    pt = refresh_point(card["box"])
    logger.info("%s 刷新卡%d（当前「%s」）@ 比例 %s", LOG_TAG, card["slot"] + 1,
                before or "未识别", (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return False, "刷新点击失败（前台归属闸拒绝/坐标异常）", before
    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", before
    board = read_board(logger, hwnd)
    if board is None:
        return False, "刷新后读不到看板", before
    if not board["is_board"]:
        # 点右上角把任务点开了（没有刷新控件时可能这样）：ESC 回看板，本卡记「刷不了」
        _press_escape(logger)
        _sleep(ACTION_COOLDOWN_SEC, stop_check)
        return False, "点右上角没换任务而是把任务点开了（已 ESC 回看板）", before
    after = ""
    for c in board["cards"]:
        if int(c["slot"]) == int(card["slot"]):
            after = str(c.get("title") or "")
            break
    if after and before and after != before:
        return True, f"刷新成功：「{before}」→「{after}」", after
    if after and not before:
        return True, f"刷新后卡名可读：「{after}」", after
    return False, "点右上角后卡名没变（该卡可能不可刷新）", after or before


def _do_youli(logger, hwnd, step, stop_check, *, scales=None, confidences=None) -> Tuple[bool, str]:
    """游历子任务：直接交给 nshm_youli（看板不重复实现地图/任务卡/连点）。"""
    y = _youli()
    sub = step.get("youli")
    youli_step = dict(sub) if isinstance(sub, dict) else {}
    # 子步骤的模板路径要自己锚一遍：`_normalize_flow_paths` 只扫顶层 steps[]，
    # 嵌在 step.youli 里的 marker_templates 到不了，会留着相对串按进程 CWD 解析
    # （2026-12-15 11:12 误报"模板文件不存在"就是这么来的）。
    from .foreground_flow_runner import _anchor_step_templates

    youli_step = _anchor_step_templates(youli_step)
    try:
        timeout = float(
            youli_step.get("timeout_sec")
            or step.get("youli_timeout_sec")
            or y.CHAIN_TIMEOUT_SEC
        )
    except (TypeError, ValueError):
        timeout = y.CHAIN_TIMEOUT_SEC
    youli_step["timeout_sec"] = timeout
    logger.info("%s 执行游历子任务（预算 %.0fs）...", LOG_TAG, timeout)
    # 子流程不经 run_flow，没人替它解析流程级 match_scales / match_confidences；
    # 以前直接调默认 None 把彩色模板匹配打死（2026-12-17 修）。
    scales, confidences = y.resolve_match_params(scales, confidences, logger)
    try:
        return y.run_youli_daily(
            logger, hwnd, youli_step,
            scales=scales, confidences=confidences, stop_check=stop_check,
        )
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块看板崩掉
        detail = f"游历子流程异常: {exc}"
        try:
            y._record_failure(logger, hwnd, "游历子流程异常", detail, _scan(logger, hwnd)[0])
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 游历异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail


def _do_town(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """小镇子任务：点「小镇」卡进模块 → 切「小镇」页领经营收益 → ESC 回大世界。

    2026-12-16 用户口径：「子任务没有顺序，是看识别的，哪个刷出来了做哪个，刷到游历
    走游历路径，刷到小镇走小镇路径，免得你已经刷到其中一个了但是非要刷到另一个浪费
    时间」。所以小镇这张卡**只做小镇**：调 `nshm_youli.claim_town_once`（切页签 →
    「点击领取」/F2 → 关浮层），不找游历任务标记、不点「奖励领取」；出模块由看板
    接着 `_ensure_board` 重开青崖书领卡（用户口径「退出回来领奖励即可」）。
    """
    y = _youli()
    board = read_board(logger, hwnd)
    card = None
    if board is not None:
        for c in board["cards"]:
            if any(_norm(w) in str(c.get("title") or "") for w in TOWN_CARD_TEXTS):
                card = c
                break
    if card is None:
        detail = "看板上没找到「小镇」卡"
        y._record_failure(logger, hwnd, "小镇", detail, board["results"] if board else [])
        return False, detail
    x0, y0, x1, y1 = card["box"]
    pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    logger.info("%s 点「小镇」卡进模块 @ 比例 %s", LOG_TAG, (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        detail = "点「小镇」卡失败（前台归属闸拒绝/坐标异常）"
        y._record_failure(logger, hwnd, "小镇", detail, board["results"] if board else [])
        return False, detail
    if not _sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"

    # 参数与游历同源（写在看板步的 `youli` 字典里，改超时只改一处）。
    sub = step.get("youli")
    module_step = dict(sub) if isinstance(sub, dict) else {}
    try:
        page_timeout = max(8.0, float(module_step.get("step_timeout_sec") or 20.0))
    except (TypeError, ValueError):
        page_timeout = 20.0
    ok, _results = y._wait_page(logger, hwnd, y._is_module_page, stop_check, page_timeout)
    if not ok:
        # 点卡片没打开模块（可能把任务点开了/没反应）：ESC 回看板，如实报失败。
        _press_escape(logger)
        _sleep(ACTION_COOLDOWN_SEC, stop_check)
        detail = "点「小镇」卡后没认出游历/小镇页（模块没打开）"
        y._record_failure(logger, hwnd, "小镇", detail, _scan(logger, hwnd)[0])
        return False, detail

    ok, detail = y.claim_town_once(logger, hwnd, module_step, stop_check)
    if not ok:
        logger.warning("%s 小镇领取失败：%s", LOG_TAG, detail)
        # 失败也把页面退回大世界，别把看板留在模块里。
        y._back_to_main_world(logger, hwnd, stop_check)
        return False, detail
    logger.info("%s %s", LOG_TAG, detail)

    ok, back_detail, back_results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "回大世界", back_detail, back_results)
        return False, f"小镇领取后回不到大世界：{back_detail}"
    return True, detail


def like_anchors(results: Sequence[Dict], region, limit: int = LIKE_MAX_ANCHORS):
    """帖子动作条里的「点赞计数」比例框，按行从上到下、每行取最左那个，最多 `limit` 行。

    三格计数依次是 点赞 / 评论 / 转发，**一行里最左那个才是点赞数**，拇指图标在它
    左边 `LIKE_ICON_DX_FRAC` 处。两条实机约束（2026-12-15 手控）：
    ① OCR 会把「109.7万5.3万」这种相邻计数并成一个框——文本按「计数 token 连写」认，
       框左缘仍是点赞数左缘，直接用；
    ② 同一行里右侧的评论/转发/礼物计数不是别的帖子——按纵向行（`LIKE_ROW_TOL_FRAC`）
       分组，每行只留最左一个，避免把「转发计数」的图标位当点赞点乱点。
    """
    x0, y0, x1, y1 = MOMENTS_LIKE_REGION_FRAC
    found: List[Tuple[float, float, Tuple[float, float, float, float]]] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.5:
            continue
        text = _norm(str(item.get("text") or ""))
        if not text or len(text) > COUNT_TEXT_MAX_LEN or not COUNT_TEXT_RE.match(text):
            continue
        fb = _local_frac_box(item, region)
        if fb is None:
            continue
        cx = (fb[0] + fb[2]) / 2.0
        cy = (fb[1] + fb[3]) / 2.0
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        found.append((cy, cx, fb))
    found.sort(key=lambda row: (row[0], row[1]))
    rows: List[List[Tuple[float, float, Tuple[float, float, float, float]]]] = []
    for entry in found:
        if rows and abs(entry[0] - rows[-1][0][0]) <= LIKE_ROW_TOL_FRAC:
            rows[-1].append(entry)
        else:
            rows.append([entry])
    anchors = [min(row, key=lambda e: e[1])[2] for row in rows]
    return anchors[:max(1, int(limit))]


def _click_like_posts(logger, hwnd, rect, stop_check) -> Tuple[int, List[str]]:
    """当前页签动作条里认到的帖子**逐条各点一次**赞，返回 (点击被接收的次数, 逐条说明)。

    成功判据只有一条：点击被前台归属闸接收（`_click_frac` 返回 True）。亮度前后值只写进
    说明留证据，**不再当阈值**——2026-12-19 用户口径「点赞点了再取消也可以算完成，
    多点几次更保险」，所以「已亮=已赞=跳过」的旧规则一并去掉：点了等于取消赞，照样是一次互动。
    旧口径（+10 亮度即成功）在 12-19（81→158）和 12-18（101→126）都判过「已点赞」，
    可青崖书那张卡始终没变可领——亮度证明不了游戏记没记账，真凭据是 `_verify_card_done`。
    """
    results, image, region = _scan(logger, hwnd)
    if region is None:
        return 0, ["点赞前截不到窗口"]
    boxes = like_anchors(results, region)
    if not boxes:
        return 0, ["动作条里没找到点赞计数（页面可能未加载完）"]
    clicks = 0
    details: List[str] = []
    for idx, box in enumerate(boxes, 1):
        if _stopped(stop_check):
            details.append("用户停止")
            break
        pt = like_point(box)
        before = _mean_brightness(image, like_sample_box(pt), region)
        if not _click_frac(logger, rect, pt):
            details.append(f"第{idx}条点击失败（前台归属闸拒绝/坐标异常）")
            continue
        clicks += 1
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            details.append("用户停止")
            break
        _results2, image2, region2 = _scan(logger, hwnd)
        after = _mean_brightness(image2, like_sample_box(pt), region2)
        if before is not None and after is not None:
            tag = "变亮" if after - before >= LIKE_BRIGHT_DELTA else "未见变化"
            details.append(f"第{idx}条已点击 {before:.0f}→{after:.0f}（{tag}）")
        else:
            details.append(f"第{idx}条已点击（取不到亮度）")
    return clicks, details


def _do_moments(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """朋友圈子任务：点卡进朋友圈 → 全服点赞，点不动就切本服再点 → ESC 回看板。

    用户口径：「进去随机哪个朋友圈点个赞即可，全服的点过了就切到本服点。」
    所以只按「一条帖子的动作条」做，不做滚动翻页——一次点赞就够拿收益。
    """
    y = _youli()
    try:
        timeout = float(step.get("moments_timeout_sec") or DEFAULT_MOMENTS_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_MOMENTS_TIMEOUT_SEC
    deadline = time.time() + max(20.0, timeout)
    card = None
    board = read_board(logger, hwnd)
    if board is not None:
        for c in board["cards"]:
            if any(_norm(w) in str(c.get("title") or "") for w in MOMENTS_CARD_TEXTS):
                card = c
                break
    if card is None:
        return False, "看板上没找到「朋友圈」卡"
    x0, y0, x1, y1 = card["box"]
    pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    logger.info("%s 点「朋友圈」卡进朋友圈页 @ 比例 %s", LOG_TAG, (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return False, "点「朋友圈」卡失败"
    if not _sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"

    ok, results = y._wait_page(logger, hwnd, _is_moments_page, stop_check,
                               max(5.0, deadline - time.time()))
    if not ok:
        return False, "点「朋友圈」卡后没认出朋友圈页（猜你喜欢/全服/本服/同城）"

    detail = ""
    seen: List[str] = []
    total_clicks = 0
    for tab in MOMENTS_TAB_TEXTS:
        if _stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            seen.append(f"{tab}页超预算未点")
            break
        item = y._find_point(results, (tab,), rect)
        if item is not None:
            logger.info("%s 切页签「%s」@ %s", LOG_TAG, tab, item.get("center"))
            y._click_screen(logger, item["center"])
            if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止"
            results = _scan(logger, hwnd)[0] or results
        clicks, tab_details = _click_like_posts(logger, hwnd, rect, stop_check)
        total_clicks += clicks
        if clicks:
            seen.append(f"{tab}页点赞 {clicks} 次（{'，'.join(tab_details)}）")
        else:
            seen.append(f"{tab}页没点上（{'，'.join(tab_details)}）")
        logger.info("%s %s页点赞 %d 次：%s", LOG_TAG, tab, clicks, "，".join(tab_details))
        if total_clicks >= LIKE_MIN_CLICKS:
            break
    # 无论点成几次都 ESC 回看板：报错文案要落到青崖书那张卡上，不留在朋友圈页
    _press_escape(logger)
    _sleep(ACTION_COOLDOWN_SEC, stop_check)
    detail = "；".join(seen) or "两个页签都没点上"
    if total_clicks >= LIKE_MIN_CLICKS:
        return True, f"点赞点击 {total_clicks} 次（{detail}）"
    return False, f"点赞只点成 {total_clicks}/{LIKE_MIN_CLICKS} 次（{detail}）"


def _pick_gift(logger, hwnd, rect, region, before_names: Sequence[str],
               stop_check, deadline) -> Tuple[bool, str, List[Dict], object]:
    """在赠礼面板里「随便选一件礼物」：候选位逐个点，看到礼物名出现才算选中。"""
    y = _youli()
    seen = {str(n) for n in before_names}
    results: List[Dict] = []
    for idx, frac in enumerate(GIFT_SLOT_POINTS_FRAC):
        if _stopped(stop_check):
            return False, "用户停止", results, region
        if time.time() > deadline:
            return False, "选礼物超过子任务预算", results, region
        logger.info("%s 选礼物候选%d @ 比例 %s", LOG_TAG, idx + 1,
                    (round(frac[0], 4), round(frac[1], 4)))
        if not _click_frac(logger, rect, frac):
            return False, "选礼物点击失败（前台归属闸拒绝/坐标异常）", results, region
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results, region
        results, _image, region = _scan(logger, hwnd)
        if not _is_gift_page(results):
            # 点到面板外面去了：不再盲试（面板状态已不可信），交给看板重来
            return False, "选礼物时点飞了（已不在赠礼面板）", results, region
        new_names = [n for n in gift_name_texts(results, region) if n not in seen]
        if new_names:
            return True, f"已选中「{new_names[0]}」", results, region
        y._dismiss_popups(logger, hwnd, stop_check)
    return False, "候选位都没认出礼物名（面板可能没货或版式变了）", results, region


def _do_favor(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """好感度子任务：好感度卡 → 侠缘页 → 阿初 → 相会 → 赠礼 → 选一件 → 赠送 → ESC×2。

    用户口径（2026-12-17）：「点进来再点阿初，相会，赠礼，礼物随便选一个，赠送。
    两次 esc 返回主世界，子任务完毕。」成功**只认「赠礼次数 N/M」的 N 减一**——
    赠送按钮点得动并不等于礼物送出去了。

    `_run_favor_flow` 外面这层 try/except 与 `_do_youli` 同口径：子流程抛异常时
    **先取证再转成失败文案**，不让它冲出 `run_daily_board` 把后面的 100 进度节点和
    「回大世界」一起带走（那两条是看板收尾，丢掉就整块日课白跑）。
    """
    try:
        return _run_favor_flow(logger, hwnd, step, rect, stop_check)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块看板崩掉
        detail = f"好感度子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            _youli()._record_failure(
                logger, hwnd, "好感度子流程异常", detail, _scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 好感度异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail


def _run_favor_flow(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    y = _youli()
    try:
        timeout = float(step.get("favor_timeout_sec") or DEFAULT_FAVOR_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_FAVOR_TIMEOUT_SEC
    deadline = time.time() + max(30.0, timeout)
    contact = str(step.get("favor_contact") or DEFAULT_FAVOR_CONTACT).strip() or DEFAULT_FAVOR_CONTACT

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str]:
        """失败即取证：走统一取证链 `flow_diagnostics.record_failure`
        （截图 + OCR 标注图 + 当帧文本落 `flow_failures`，永不抛），经
        `nshm_youli._record_failure` 转发，flow_key=NSHM_DAILY、game_key=nshm。

        窗口此刻还活着，等看板收尾完就再也看不到这一帧了；取证自身失败只记 debug，
        不改变失败结论。
        """
        try:
            sample = results if results is not None else _scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 好感度取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail

    board = read_board(logger, hwnd)
    card = None
    if board is not None:
        for c in board["cards"]:
            if any(_norm(w) in str(c.get("title") or "") for w in FAVOR_CARD_TEXTS):
                card = c
                break
    if card is None:
        return fail("找好感度卡", "看板上没找到「好感度」卡",
                    board["results"] if board is not None else None)
    x0, y0, x1, y1 = card["box"]
    pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    logger.info("%s 点「好感度」卡进侠缘页 @ 比例 %s", LOG_TAG,
                (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return fail("进侠缘页", "点「好感度」卡失败（前台归属闸拒绝/坐标异常）")
    if not _sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"

    ok, results = y._wait_page(
        logger, hwnd,
        lambda res: _is_xiaoyuan_page(res) or _is_favor_page(res),
        stop_check, max(5.0, deadline - time.time()),
    )
    if not ok:
        y._record_failure(logger, hwnd, "进入侠缘页",
                          "点「好感度」卡后没认出侠缘页", results)
        return False, "点「好感度」卡后没认出侠缘页（江湖友人/异世友人/萍踪/门客/相会）"

    if _is_favor_page(results) and not _is_xiaoyuan_page(results):
        # 少数情况下点卡直接落到已选中联系人的阿初页：跳过选人与相会
        logger.info("%s 点卡后直接是阿初页（联系人已选中），跳过「阿初/相会」", LOG_TAG)
    else:
        item = y._find_point(results, (contact,), rect, XIAOYUAN_CONTACT_REGION_FRAC)
        if item is None:
            y._record_failure(logger, hwnd, "选联系人",
                              f"侠缘页底部没认出「{contact}」", results)
            return False, f"侠缘页底部没认出联系人「{contact}」"
        logger.info("%s 点联系人「%s」@ %s", LOG_TAG, contact, item.get("center"))
        if not y._click_screen(logger, item["center"]):
            return fail("选联系人", f"点联系人「{contact}」失败（前台归属闸拒绝/坐标异常）",
                        results)
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止"
        ok, results = y._wait_page(
            logger, hwnd,
            lambda res: y._find_point(res, MEET_TEXTS, rect, XIAOYUAN_MEET_REGION_FRAC) is not None
            or _is_favor_page(res),
            stop_check, min(15.0, max(3.0, deadline - time.time())),
        )
        if not ok:
            y._record_failure(logger, hwnd, "选联系人",
                              f"点「{contact}」后没出现「相会」按钮", results)
            return False, f"点「{contact}」后没出现「相会」按钮"
        meet = y._find_point(results, MEET_TEXTS, rect, XIAOYUAN_MEET_REGION_FRAC)
        if meet is not None:
            logger.info("%s 点「相会」@ %s", LOG_TAG, meet.get("center"))
            if not y._click_screen(logger, meet["center"]):
                return fail("进入相会页", "点「相会」失败（前台归属闸拒绝/坐标异常）", results)
            if not _sleep(PAGE_SETTLE_SEC, stop_check):
                return False, "用户停止"
        ok, results = y._wait_page(logger, hwnd, _is_favor_page, stop_check,
                                   min(20.0, max(5.0, deadline - time.time())))
        if not ok:
            y._record_failure(logger, hwnd, "进入相会页", "点「相会」后没认出阿初页", results)
            return False, "点「相会」后没认出阿初页（闲谈/同游/寻访/邀访/手记）"

    gift_btn = y._find_point(results, FAVOR_GIFT_TEXTS, rect, FAVOR_GIFT_BTN_REGION_FRAC)
    if gift_btn is None:
        results = y._ocr(logger, hwnd)
        gift_btn = y._find_point(results, FAVOR_GIFT_TEXTS, rect, FAVOR_GIFT_BTN_REGION_FRAC)
    if gift_btn is None:
        y._record_failure(logger, hwnd, "打开赠礼", "阿初页右侧没找到「赠礼」", results)
        return False, "阿初页右侧没找到「赠礼」按钮"
    logger.info("%s 点「赠礼」@ %s", LOG_TAG, gift_btn.get("center"))
    if not y._click_screen(logger, gift_btn["center"]):
        return fail("打开赠礼", "点「赠礼」失败（前台归属闸拒绝/坐标异常）", results)
    if not _sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"
    ok, results = y._wait_page(logger, hwnd, _is_gift_page, stop_check,
                               min(15.0, max(5.0, deadline - time.time())))
    if not ok:
        y._record_failure(logger, hwnd, "打开赠礼面板", "点「赠礼」后没认出赠礼面板", results)
        return False, "点「赠礼」后没认出赠礼面板（喜好笔记/长按查看物品描述/赠礼次数）"

    results, _image, region = _scan(logger, hwnd)
    if not _is_gift_page(results):
        return fail("打开赠礼面板", "赠礼面板读不到（OCR/截图失败）", results)
    before = gift_count(results)
    before_names = gift_name_texts(results, region)
    pick_ok, pick_detail, results, region = _pick_gift(
        logger, hwnd, rect, region, before_names, stop_check, deadline)
    if not pick_ok:
        y._record_failure(logger, hwnd, "选礼物", pick_detail, results)
        return False, f"选礼物失败：{pick_detail}"
    logger.info("%s %s", LOG_TAG, pick_detail)

    act = y._find_point(results, GIFT_ACTION_TEXTS, rect, GIFT_ACTION_REGION_FRAC)
    if act is not None:
        logger.info("%s 点「赠送」@ %s", LOG_TAG, act.get("center"))
        if not y._click_screen(logger, act["center"]):
            return fail("赠送礼物", "点「赠送」失败（前台归属闸拒绝/坐标异常）", results)
    else:
        logger.info("%s 未认出「赠送」文字，按实测比例兜底 %s", LOG_TAG,
                    GIFT_ACTION_POINT_FRAC)
        if not _click_frac(logger, rect, GIFT_ACTION_POINT_FRAC):
            return fail("赠送礼物", "点「赠送」失败（前台归属闸拒绝/坐标异常）", results)
    if not _sleep(ACTION_COOLDOWN_SEC * 2, stop_check):
        return False, "用户停止"
    results = y._ocr(logger, hwnd)
    if y._hit(y._texts(results), GIFT_CONFIRM_TEXTS):
        confirm = y._find_point(results, GIFT_CONFIRM_TEXTS, rect, GIFT_CONFIRM_REGION_FRAC)
        if confirm is not None:
            logger.info("%s 赠礼二次确认 @ %s", LOG_TAG, confirm.get("center"))
            y._click_screen(logger, confirm["center"])
            if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止"
            results = y._ocr(logger, hwnd)
    after = gift_count(results)
    if before is None or after is None or after[0] >= before[0]:
        y._record_failure(
            logger, hwnd, "赠送礼物",
            f"赠送后赠礼次数没减少（前 {before} / 后 {after}）", results,
        )
        return False, (
            f"赠送后没能核对成功：赠礼次数 {before} → {after}"
            "（礼物可能没送出去，或次数文案没读到）"
        )

    for _ in range(FAVOR_EXIT_ESC_PRESSES):
        _press_escape(logger)
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止"
    return True, (
        f"赠礼成功（{pick_detail}）：赠礼次数 {before[0]}→{after[0]}，"
        f"ESC {FAVOR_EXIT_ESC_PRESSES} 次回大世界"
    )


def _shutter_point(results: Sequence[Dict], rect) -> Tuple[float, float]:
    """快门点击点：优先 OCR 认「回车」提示的位置，否则用实测比例兜底。

    实帧里右下圆形按钮下缘写着「回车」两字，OCR 认得出来就直接点它；认不到（或窗口
    区域/坐标拿不到）才退到实测比例 `PHOTO_SHUTTER_POINT_FRAC`——回车是主路径，这
    只是「回车没收到」时的退路，不靠它判成功。
    """
    if rect:
        item = _youli()._find_point(
            results, PHOTO_SHUTTER_HINT_TEXTS, rect, PHOTO_SHUTTER_HINT_REGION_FRAC,
        )
        center = item.get("center") if isinstance(item, dict) else None
        left, top, w, h = rect
        if center and w and h:
            return ((float(center[0]) - left) / w, (float(center[1]) - top) / h)
    return PHOTO_SHUTTER_POINT_FRAC


def _press_enter_until_result(
    logger, hwnd, stop_check, deadline,
) -> Tuple[bool, str, List[Dict]]:
    """按回车拍照，每次都等一眼拍照结果浮层。返回 (是否拍成, 说明, 当帧 OCR)。

    用户口径「点进去直接回车」：回车是游戏按钮上写着的快捷键，走
    `nshm_youli._press_key`（扫描码按住 0.15s，Unity 只认这个）。最多按
    `PHOTO_ENTER_TRIES` 次——按了没反应时再按一次是合理的，但绝不无限空按。
    """
    y = _youli()
    results: List[Dict] = []
    for attempt in range(1, PHOTO_ENTER_TRIES + 1):
        if _stopped(stop_check):
            return False, "用户停止", results
        if time.time() > deadline:
            return False, "拍照超过子任务预算", results
        wait = min(PHOTO_RESULT_WAIT_SEC, max(1.0, deadline - time.time()))
        logger.info("%s 按回车拍照（第 %d 次）", LOG_TAG, attempt)
        if not y._press_key(logger, "enter"):
            return False, "回车发送失败（按键未被接收）", results
        ok, results = y._wait_page(logger, hwnd, _is_photo_result_page, stop_check, wait)
        if ok:
            return True, f"回车 {attempt} 次拍下照片", results
    return False, "按回车后没出现拍照结果浮层", results


def _close_photo_result(
    logger, hwnd, rect, stop_check,
) -> Tuple[bool, str, List[Dict]]:
    """关掉拍照结果：点空白 → 点右上 ✕ → ESC，三条退路依次上。返回 (关掉没, 说明, OCR)。

    为什么要有三条（2026-12-18 修正）：拍照结果其实是两个不同页面，关闭方式不同——
    ①**领奖海报**（恭喜获得 / 点击空白处关闭）：用户 2026-12-13 口径「点击关闭」，
      2026-12-13 实机验证过点海报外空白带能关，这是主路；
    ②**作品预览页**（角色信息/游戏图标 + 下载/竖屏/分享/更多/编辑 + 右上 ✕）：整屏被
      浮层铺满，左边没有空白带可点。2026-12-16 12:07:30 那一跑就是把它当海报，
      在 `PHOTO_BLANK_CLOSE_FRAC` 上连点 3 次全落在浮层边框上，然后判失败；
    ③ESC：两个变体都吃这一下，是最后的礼貌退场。

    三条都不成才返回 False。**调用方据此不判红**（`_run_photo_flow`）：拍照子任务的
    成功判据是「结果浮层出现」，关不掉的收尾交给 `_back_to_main_world` 的 ESC。
    "用户停止" 与「点击被前台归属闸拒绝」仍原样返回，不吞掉真问题。
    """
    results: List[Dict] = []

    def still_open() -> bool:
        """读一帧判「还开着吗」；结果写回 results 供上层取证/返回。"""
        nonlocal results
        results, _image, _region = _scan(logger, hwnd)
        return _is_photo_result_page(results)

    for attempt in range(1, PHOTO_CLOSE_TRIES + 1):
        if _stopped(stop_check):
            return False, "用户停止", results
        if not still_open():
            return True, f"拍照结果已关闭（点空白 {attempt - 1} 次）", results
        logger.info("%s 点空白处关闭拍照结果（第 %d 次）@ 比例 %s", LOG_TAG, attempt,
                    PHOTO_BLANK_CLOSE_FRAC)
        if not _click_frac(logger, rect, PHOTO_BLANK_CLOSE_FRAC):
            return False, "关闭拍照结果的点击失败（前台归属闸拒绝/坐标异常）", results
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
    if not still_open():
        return True, f"拍照结果已关闭（点空白 {PHOTO_CLOSE_TRIES} 次）", results

    # ② 右上角 ✕：作品预览页只有这一个关闭键（点空白对它无效）
    logger.info("%s 点空白没关掉，改点右上角 ✕ @ 比例 %s", LOG_TAG, PHOTO_CLOSE_BTN_FRAC)
    if _click_frac(logger, rect, PHOTO_CLOSE_BTN_FRAC):
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
        if not still_open():
            return True, "拍照结果已关闭（点空白没关掉，点右上角 ✕ 关掉）", results
    else:
        logger.warning("%s 点右上角 ✕ 失败（前台归属闸拒绝/坐标异常）", LOG_TAG)

    # ③ ESC：海报/作品页都退一层
    for attempt in range(1, PHOTO_CLOSE_ESC_PRESSES + 1):
        if _stopped(stop_check):
            return False, "用户停止", results
        logger.info("%s 点空白与 ✕ 都没关掉，改按 ESC（第 %d 次）", LOG_TAG, attempt)
        _press_escape(logger)
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", results
        if not still_open():
            return True, f"拍照结果已关闭（ESC {attempt} 次）", results

    return False, (
        f"点空白 {PHOTO_CLOSE_TRIES} 次、点右上角 ✕、ESC {PHOTO_CLOSE_ESC_PRESSES} 次"
        "都没关掉拍照结果浮层"
    ), results


def _do_photo(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    """拍照子任务：拍照卡 → 回车拍一张 → 关掉结果（点空白 → ✕ → ESC）→ 回大世界。

    用户口径（2026-12-13）：「日课页面，拍照子任务，点进去直接回车，点击关闭。再 esc
    返回主世界，即可完成该子任务。」成功**只认拍照结果浮层出现**（浮层里带「获得了
    交子…」结算行）——回车按下去了不等于拍到了。

    外层 try/except 与 `_do_favor` / `_do_youli` 同口径：子流程抛异常时先取证再转成
    失败文案，不让它冲出 `run_daily_board` 把 100 进度与「回大世界」一起带走。
    """
    try:
        return _run_photo_flow(logger, hwnd, step, rect, stop_check)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块看板崩掉
        detail = f"拍照子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            _youli()._record_failure(
                logger, hwnd, "拍照子流程异常", detail, _scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 拍照异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail


def _run_photo_flow(logger, hwnd, step, rect, stop_check) -> Tuple[bool, str]:
    y = _youli()
    try:
        timeout = float(step.get("photo_timeout_sec") or DEFAULT_PHOTO_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_PHOTO_TIMEOUT_SEC
    deadline = time.time() + max(30.0, timeout)

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str]:
        """失败即取证：走统一取证链（截图 + OCR 标注图 + 当帧文本落 flow_failures）。

        窗口此刻还活着，等看板收尾完就再也看不到这一帧了；取证自身失败只记 debug，
        不改变失败结论。
        """
        try:
            sample = results if results is not None else _scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 拍照取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail

    board = read_board(logger, hwnd)
    card = None
    if board is not None:
        for c in board["cards"]:
            if any(_norm(w) in str(c.get("title") or "") for w in PHOTO_CARD_TEXTS):
                card = c
                break
    if card is None:
        return fail("找拍照卡", "看板上没找到「拍照」卡",
                    board["results"] if board is not None else None)
    x0, y0, x1, y1 = card["box"]
    pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    logger.info("%s 点「拍照」卡进拍照模式 @ 比例 %s", LOG_TAG,
                (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return fail("进拍照模式", "点「拍照」卡失败（前台归属闸拒绝/坐标异常）")
    if not _sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止"

    ok, results = y._wait_page(
        logger, hwnd,
        lambda res: _is_photo_page(res) or _is_photo_result_page(res),
        stop_check, min(20.0, max(5.0, deadline - time.time())),
    )
    if not ok:
        return fail("进拍照模式",
                    "点「拍照」卡后没认出拍照模式（镜头移动/镜头距离/镜头旋转/影棚/街拍）",
                    results)

    if _is_photo_result_page(results):
        # 少数情况下点卡直接落到拍照结果页：跳过回车
        logger.info("%s 点卡后直接是拍照结果页，跳过回车", LOG_TAG)
        detail = "点卡后直接出结果"
    else:
        shot_ok, detail, results = _press_enter_until_result(
            logger, hwnd, stop_check, deadline)
        if not shot_ok:
            if _stopped(stop_check):
                return False, "用户停止"
            # 退路：点快门（实帧按钮下缘写着「回车」，OCR 认不到才用实测比例）
            shutter = _shutter_point(results, rect)
            logger.info("%s 回车没拍到，改点快门兜底 @ 比例 %s", LOG_TAG,
                        (round(shutter[0], 4), round(shutter[1], 4)))
            if not _click_frac(logger, rect, shutter):
                return fail("拍照", "点快门失败（前台归属闸拒绝/坐标异常）", results)
            if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止"
            ok, results = y._wait_page(
                logger, hwnd, _is_photo_result_page, stop_check,
                min(PHOTO_RESULT_WAIT_SEC, max(1.0, deadline - time.time())),
            )
            if not ok:
                return fail("拍照",
                            "按回车/点快门后都没出现拍照结果（恭喜获得/点击空白处关闭）",
                            results)
            detail = "点快门拍下照片"
    logger.info("%s %s", LOG_TAG, detail)

    close_ok, close_detail, results = _close_photo_result(
        logger, hwnd, rect, stop_check)
    if not close_ok:
        if _stopped(stop_check):
            return False, "用户停止"
        # 关不掉**不判红**（2026-12-18 用户拍板 A+C）：拍照子任务的判据是「结果浮层
        # 出现」，浮层还挂着由下面 `_back_to_main_world` 的 ESC 收口。这里只写 warning、
        # 不落失败取证——否则「其实已经拍到了、只是收尾多按一下」也会被算成当日失败
        # （2026-12-16 12:07 那次整块日课就是被这一步判红的）。
        # 真回不了大世界时 `_back_to_main_world` 仍会如实失败并取证，失败不会丢。
        logger.warning("%s %s（交给回大世界的 ESC 收尾，不判失败）", LOG_TAG, close_detail)
        close_note = f"{close_detail}，已由 ESC 收尾"
    else:
        close_note = close_detail

    ok, back_detail, back_results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "拍照后回大世界", back_detail, back_results)
        return False, f"拍照后回不到大世界：{back_detail}"
    return True, f"拍照完成（{detail}；{close_note}；ESC 回大世界）"


def _has_reward_popup(results: Sequence[Dict]) -> bool:
    """当前帧是不是「获得奖励」领奖浮层（恭喜获得 / 点击空白处关闭界面）。"""
    y = _youli()
    texts = y._texts(results)
    return y._hit(texts, y.REWARD_POPUP_TEXTS) or y._hit(texts, y.BLANK_CLOSE_TEXTS)


def _do_carnival_gift(
    logger, hwnd, step, rect, stop_check, deadline: Optional[float] = None,
) -> Tuple[bool, str, bool]:
    """每周「风云狂欢礼」：右下角箱子 → 升级礼包点到变「领取」→ 领取 → ESC×2。

    返回 (是否成功, 说明, 是否真拿到收益)。「本周已领完」算成功但**不算收益**——
    否则一次空跑会把整个日课写成「有收益」，正是 12-16 那次「小镇空跑写成完成」的同款坑。

    外层 try/except 与 `_do_favor` / `_do_photo` 同口径：先取证再转成失败文案，
    不让异常冲出 `run_daily_board` 把五卡与 100 进度一起带走。
    """
    try:
        return _run_carnival_flow(logger, hwnd, step, rect, stop_check, deadline)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块日课崩掉
        detail = f"风云狂欢礼子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            _youli()._record_failure(
                logger, hwnd, "风云狂欢礼子流程异常", detail, _scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 风云狂欢礼异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail, False


def _run_carnival_flow(logger, hwnd, step, rect, stop_check, deadline=None):
    y = _youli()
    cfg = step.get("carnival")
    cfg = dict(cfg) if isinstance(cfg, dict) else {}
    if cfg.get("enabled") is False:
        return True, "风云狂欢礼在步骤参数里关了（跳过）", False
    try:
        timeout = float(cfg.get("timeout_sec") or step.get("carnival_timeout_sec")
                        or DEFAULT_CARNIVAL_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_CARNIVAL_TIMEOUT_SEC
    if deadline:
        # 看板总预算只剩下一点时别硬塞：给多少算多少，但不低于 20s 的下限
        timeout = min(timeout, max(20.0, deadline - time.time()))
    deadline = time.time() + max(20.0, timeout)
    try:
        upgrade_cap = max(2, int(cfg.get("upgrade_times") or CARNIVAL_UPGRADE_MAX))
    except (TypeError, ValueError):
        upgrade_cap = CARNIVAL_UPGRADE_MAX
    try:
        claim_cap = min(CARNIVAL_CLAIM_MAX,
                        max(1, int(cfg.get("claim_times") or CARNIVAL_CLAIM_TIMES)))
    except (TypeError, ValueError):
        claim_cap = CARNIVAL_CLAIM_TIMES

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str, bool]:
        """失败即取证（走统一取证链，flow_key=NSHM_DAILY / game_key=nshm）。"""
        try:
            sample = results if results is not None else _scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 风云狂欢礼取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail, False

    # 1) 看板右下角入口。角标「5/1」只是**记录**（用户口径里先看到的就是它），
    #    不用它做跳过的闸门：面板里按钮文案才是权威状态，天天走同一条路才不会
    #    「版式变了却几个月没发现」。
    board = read_board(logger, hwnd)
    if board is None:
        return fail("读青崖书看板", "读不到青崖书看板（OCR/截图失败）")
    if not board["is_board"]:
        return fail("读青崖书看板", "当前不在青崖书看板，找不到风云狂欢礼入口",
                    board["results"])
    badge = carnival_badge(board["results"], board["region"])
    if badge is not None:
        logger.info("%s 看板右下角角标 %d/%d（升级次数/可领次数）", LOG_TAG, badge[0], badge[1])
    entry = carnival_entry_point(board["results"], board["region"])
    logger.info("%s 点风云狂欢礼箱子 @ 比例 %s", LOG_TAG,
                (round(entry[0], 4), round(entry[1], 4)))
    if not _click_frac(logger, rect, entry):
        return fail("进风云狂欢礼", "点箱子失败（前台归属闸拒绝/坐标异常）", board["results"])
    if not _sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止", False
    ok, results = y._wait_page(
        logger, hwnd, _is_carnival_page, stop_check,
        min(15.0, max(5.0, deadline - time.time())),
    )
    if not ok:
        return fail("进风云狂欢礼",
                    "点箱子后没认出风云狂欢礼面板"
                    "（本周已获得升级次数/当前礼包/概率获得以下奖励）", results)
    results, _image, region = _scan(logger, hwnd)
    if region is None or not _is_carnival_page(results):
        return fail("读风云狂欢礼面板", "面板读不到（OCR/截图失败）", results)

    # 2) 升级：按钮文案就是状态——「升级礼包」→ 点；变「领取」就停。
    #    不数点击数（用户口径是五次，但状态机自己会停在按钮改名的那一刻）。
    upgrades = 0
    state, btn, results, region = _carnival_button_settled(
        logger, hwnd, results, region, stop_check)
    if _stopped(stop_check):
        return False, "用户停止", False
    locked = state == "locked"
    if locked:
        logger.info("%s 风云狂欢礼按钮暂不可用（未到开放时间/条件），跳过升级与领取", LOG_TAG)
    while not locked:
        if _stopped(stop_check):
            return False, "用户停止", False
        state, btn, results, region = _carnival_button_settled(
            logger, hwnd, results, region, stop_check)
        if _stopped(stop_check):
            return False, "用户停止", False
        if state == "locked":
            # 升级一次后按钮可能直接变「暂不可用」（2026-12-17 实机：2/5→3/5 后
            # 周六 05:00 才开放领取），此时停止升级与领取，不能拿旧 locked 继续点。
            logger.info("%s 风云狂欢礼按钮变为暂不可用（未到开放时间/条件），"
                        "停止升级并跳过领取", LOG_TAG)
            locked = True
            break
        if state in ("claim", "done"):
            break
        if state == "unknown" and upgrades >= 1:
            # 已经点过一次还是认不出文案：不再盲点，交给下面的收口如实报告
            break
        if upgrades >= upgrade_cap:
            return fail("风云狂欢礼升级",
                        f"点了 {upgrades} 次按钮仍未变成「领取」"
                        "（可能本周升级次数不足或按钮版式改了）", results)
        if time.time() > deadline:
            return fail("风云狂欢礼升级", f"升级阶段超过预算（已点 {upgrades} 次）", results)
        point = btn or CARNIVAL_ACTION_POINT_FRAC
        logger.info("%s 点「升级礼包」（第 %d 次，按钮文案 %s）@ 比例 %s", LOG_TAG,
                    upgrades + 1, state, (round(point[0], 4), round(point[1], 4)))
        if not _click_frac(logger, rect, point):
            return fail("风云狂欢礼升级", "点「升级礼包」失败（前台归属闸拒绝/坐标异常）",
                        results)
        upgrades += 1
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
        y._dismiss_popups(logger, hwnd, stop_check)
        # 升级会放一段全屏动画（+「升级成功」），面板要几秒后才回来：等它回来再判页，
        # 别拿动画帧判「不在面板了」（2026-12-14 实机 #807）。
        ok_settle, results = y._wait_page(
            logger, hwnd, _is_carnival_page, stop_check,
            min(CARNIVAL_UPGRADE_SETTLE_SEC, max(2.0, deadline - time.time())),
        )
        region = y._rect(hwnd)
        if region is None:
            return fail("风云狂欢礼升级", "升级后截不到窗口", results)
        if not ok_settle:
            return fail("风云狂欢礼升级",
                        f"升级后 {CARNIVAL_UPGRADE_SETTLE_SEC:.0f}s 内没回到风云狂欢礼面板"
                        "（可能点飞/弹窗未关/动画未结束）", results)
    logger.info("%s 升级阶段结束（点了 %d 次，按钮文案 %s）", LOG_TAG, upgrades, state)

    # 3) 领取：用户口径「领完两次」——按钮还是「领取」就继续点，上限 claim_cap。
    #    成功判据是**领奖浮层出现或按钮变「已领取」**，点了按钮本身不算。
    #    2026-12-19 实跑（#912）多一道取舍：顶部次数行没满（实帧 3/5）时按钮**也**写着
    #    「领取」，点下去游戏先弹「本周可获取的礼包升级次数未达上限，是否确认领取当前
    #    礼包？」。用户 2026-12-19 口径（B 方案）：没满就按「取消」，把剩下几次升级留给
    #    本周后面；只有**升满 M/M** 或**周日整天 / 周一 04:00 前**这个「最后一次能领」
    #    的尾声才点「确定」，免得整周礼包作废。
    tail_window = is_claim_tail_window()
    claims = 0
    verified = 0
    skipped_unfilled = ""
    while claims < claim_cap:
        if _stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            break
        state, btn = carnival_button(results, region)
        if state != "claim":
            break
        # 每次点之前都用**当前这一帧**的次数行重新判：按钮叫「领取」不代表升满了。
        count = carnival_upgrade_count(results, region)
        count_cap = count[1] if count else CARNIVAL_UPGRADE_TIMES
        full = bool(count) and count[0] >= count_cap
        if not full and not tail_window:
            if verified:
                # 已经领到过一次（次数行多半是领完重绘后漏读）：别把已有收益改写成
                # 「跳过」，直接收口走「领取 N 次」那一支。
                break
            skipped_unfilled = (
                f"本周已获得升级次数 {count[0]}/{count_cap} 未满，按口径不确认领取"
                "（留给本周后面的升级，周日晚/周一 04:00 前再领）"
                if count else
                "面板次数行读不出且不在「最后一次能领」窗口，点「领取」可能弹确认框，"
                "按口径不确认领取"
            )
            logger.info("%s %s", LOG_TAG, skipped_unfilled)
            break
        logger.info("%s 本周已获得升级次数 %s（%s）", LOG_TAG,
                    f"{count[0]}/{count_cap}" if count else "读不出",
                    "已升满" if full else "未满，已在最后一次能领窗口，会点确定")
        point = btn or CARNIVAL_ACTION_POINT_FRAC
        logger.info("%s 点「领取」（第 %d 次）@ 比例 %s", LOG_TAG, claims + 1,
                    (round(point[0], 4), round(point[1], 4)))
        if not _click_frac(logger, rect, point):
            return fail("风云狂欢礼领取", "点「领取」失败（前台归属闸拒绝/坐标异常）", results)
        claims += 1
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
        after, _img, after_region = _scan(logger, hwnd)
        # 确认框只会出现在「点了领取」之后：认出正文才处理，认不出就当没这个框
        # （继续走原来的「点了没到账」），绝不凭「取消/确定」两个词乱点。
        confirm = carnival_claim_confirm(after, after_region) if after_region else None
        if confirm is not None:
            # 用点完之后这一帧的次数行再判一次（框会把面板压暗，读不出就退回上一帧的）：
            after_count = carnival_upgrade_count(after, after_region) or count
            after_full = bool(after_count) and after_count[0] >= count_cap
            if after_full or tail_window:
                logger.info("%s 确认框点「确定」（%s）@ 比例 %s", LOG_TAG,
                            "已升满" if after_full else "已在最后一次能领窗口",
                            (round(confirm["ok"][0], 4), round(confirm["ok"][1], 4)))
                if not _click_frac(logger, after_region, confirm["ok"]):
                    return fail("风云狂欢礼领取",
                                "点确认框「确定」失败（前台归属闸拒绝/坐标异常）", after)
                if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                    return False, "用户停止", False
                after, _img, after_region = _scan(logger, hwnd)
            else:
                # 次数没满又不是尾声：按用户口径点「取消」。ESC 就是它的快捷键，
                # 比按坐标稳；关掉框后正常退面板，不判失败、也不算收益。
                logger.info("%s 确认框按「取消」（本周升级次数没满，不提前领）", LOG_TAG)
                _press_escape(logger)
                if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                    return False, "用户停止", False
                if verified:
                    # 之前已经领到过一次：保留收益口径，不写成「跳过」
                    results, region = after, after_region or region
                    break
                skipped_unfilled = (
                    f"本周已获得升级次数 {after_count[0]}/{count_cap} 未满，"
                    "确认框按了「取消」（留给本周后面的升级，周日晚/周一 04:00 前再领）"
                    if after_count else
                    "确认框按了「取消」（次数行读不出，保守不提前领）"
                )
                results, region = after, after_region or region
                break
        popped = _has_reward_popup(after)
        if popped:
            y._dismiss_popups(logger, hwnd, stop_check)
            after, _img, after_region = _scan(logger, hwnd)
        if after_region is None:
            break
        after_state = carnival_button(after, after_region)[0]
        if popped or after_state == "done":
            verified += 1
        results, region = after, after_region
        if not _is_carnival_page(results):
            # 领完面板自己关了（或退回看板）：不再继续点
            break

    if claims and not verified and not skipped_unfilled:
        return fail("风云狂欢礼领取",
                    f"点了 {claims} 次「领取」，既没出领奖浮层也没变成「已领取」", results)

    # 4) 收尾：用户口径「两次 esc 回主界面」——一次关面板、一次退青崖书；
    #    再用可重复调用的 _back_to_main_world 以 HUD 锚点复核（已在主世界立刻返回）。
    for _ in range(CARNIVAL_EXIT_ESC_PRESSES):
        _press_escape(logger)
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
    ok, back_detail, back_results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        return fail("风云狂欢礼后回大世界", back_detail, back_results)

    tail = f"ESC {CARNIVAL_EXIT_ESC_PRESSES} 次回主界面"
    if skipped_unfilled:
        return True, f"{skipped_unfilled}（{tail}）", False
    if locked:
        if upgrades:
            return True, (f"风云狂欢礼升级 {upgrades} 次后按钮暂不可用"
                          f"（未到开放时间/条件，跳过领取；{tail}）"), False
        return True, f"风云狂欢礼暂不可用（未到开放时间/条件，跳过；{tail}）", False
    if verified:
        return True, f"升级 {upgrades} 次后领取 {verified} 次（{tail}）", True
    if state == "unknown":
        if upgrades:
            detail = (f"已点 {upgrades} 次「升级礼包」，但面板右下角按钮文案读不出"
                      "（「升级礼包」「领取」都没认到），无法确认升级是否生效/能否领取")
        else:
            detail = ("面板右下角按钮文案读不出（「升级礼包」「领取」都没认到），"
                      "既没升级也没领取")
        return fail("风云狂欢礼", detail, results)
    if upgrades:
        return True, f"升级 {upgrades} 次，按钮已是「已领取」（本周领过了，{tail}）", False
    return True, f"本周风云狂欢礼已领完（按钮「已领取」），无需处理（{tail}）", False


def _do_weekly_box(
    logger, hwnd, step, rect, stop_check, deadline: Optional[float] = None,
) -> Tuple[bool, str, bool]:
    """每周「风云宝箱」：看板左侧箱子 → 开箱（五次/一箱）→ 福袋 → 开宝奖励 → ESC。

    返回 (是否成功, 说明, 是否真拿到收益)。外层 try/except 与风云狂欢礼同口径：
    先取证再转成失败文案，不让异常冲出 `run_daily_board` 把五卡与 100 进度带走。
    """
    try:
        return _run_weekly_box_flow(logger, hwnd, step, rect, stop_check, deadline)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块日课崩掉
        detail = f"风云宝箱子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            _youli()._record_failure(
                logger, hwnd, "风云宝箱子流程异常", detail, _scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 风云宝箱异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail, False


def _escape_recover(logger, hwnd, stop_check) -> List[Dict]:
    """未知界面兜底：按用户口径「遇到不认识的界面/无法操作的未知节点可尝试 esc
    回主界面」，ESC 最多 `BOX_ESC_RECOVER_TRIES` 次，停在任一个可识别页面就收手。"""
    y = _youli()
    results = _scan(logger, hwnd)[0]

    def known(items) -> bool:
        return (_is_box_page(items) or _is_box_result_page(items)
                or y._is_qingyashu_page(items) or y._is_main_world(items))

    for _ in range(BOX_ESC_RECOVER_TRIES):
        if _stopped(stop_check) or known(results):
            break
        _press_escape(logger)
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            break
        results = _scan(logger, hwnd)[0]
    return results


def _click_and_close_popup(
    logger, hwnd, rect, point: Tuple[float, float], stop_check,
) -> Tuple[bool, List[Dict], bool]:
    """点一个点位，如果弹了「恭喜获得」领奖浮层就点空白关掉。

    返回 (点击是否发出, 最新一帧 OCR, 是否见过领奖浮层)。领奖浮层是「这个福袋/
    图标真的领到了」的主要证据（「已领」小字全窗 OCR 常读成「色领」，不可靠）。
    """
    y = _youli()
    if not _click_frac(logger, rect, point):
        return False, [], False
    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, [], False
    results = _scan(logger, hwnd)[0]
    popped = _has_reward_popup(results)
    if popped:
        y._dismiss_popups(logger, hwnd, stop_check)
        results = _scan(logger, hwnd)[0]
    return True, results, popped


def _run_weekly_box_flow(logger, hwnd, step, rect, stop_check, deadline=None):
    y = _youli()
    cfg = step.get("weekly_box")
    cfg = dict(cfg) if isinstance(cfg, dict) else {}
    if cfg.get("enabled") is False:
        return True, "每周风云宝箱在步骤参数里关了（跳过）", False
    try:
        timeout = float(cfg.get("timeout_sec") or step.get("weekly_box_timeout_sec")
                        or DEFAULT_WEEKLY_BOX_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_WEEKLY_BOX_TIMEOUT_SEC
    if deadline:
        timeout = min(timeout, max(20.0, deadline - time.time()))
    deadline = time.time() + max(20.0, timeout)

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str, bool]:
        """失败即取证（走统一取证链，flow_key=NSHM_DAILY / game_key=nshm）。"""
        try:
            sample = results if results is not None else _scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 风云宝箱取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail, False

    # 1) 看板左侧入口。箱数角标只做记录（实测经常读不到，不能当闸门）。
    board = read_board(logger, hwnd)
    if board is None:
        return fail("读青崖书看板", "读不到青崖书看板（OCR/截图失败）")
    if not board["is_board"]:
        return fail("读青崖书看板", "当前不在青崖书看板，找不到风云宝箱入口",
                    board["results"])
    badge = box_badge(board["results"], board["region"])
    if badge is not None:
        logger.info("%s 看板左侧箱子角标：%d 个风云宝箱", LOG_TAG, badge)
    # 左栏可能停在「秘境宝库」页签（100 日课点领取后会自动切过去）：先点「风云令」
    # 页签切回再重读看板；找不到页签就照旧按入口函数兜底。
    if not y._hit(y._texts(board["results"]), BOX_ENTRY_TEXTS):
        tab = y._find_point(
            board["results"], BOX_TAB_TEXTS, board["region"], BOX_TAB_REGION_FRAC)
        if tab is not None:
            logger.info("%s 看板左栏无「本周风云宝箱」标签（可能停在秘境宝库页签），"
                        "点「风云令」页签切回 @ %s", LOG_TAG, tab.get("center"))
            y._click_screen(logger, tab["center"])
            if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止", False
            refreshed = read_board(logger, hwnd)
            if refreshed is not None and refreshed.get("is_board"):
                board = refreshed
    entry = box_entry_point(board["results"], board["region"])
    logger.info("%s 点「本周风云宝箱」箱子 @ 比例 %s", LOG_TAG,
                (round(entry[0], 4), round(entry[1], 4)))
    if not _click_frac(logger, rect, entry):
        return fail("进风云宝箱", "点箱子失败（前台归属闸拒绝/坐标异常）", board["results"])
    if not _sleep(PAGE_SETTLE_SEC, stop_check):
        return False, "用户停止", False
    ok, results = y._wait_page(
        logger, hwnd, lambda items: _is_box_page(items) or _is_box_result_page(items),
        stop_check, min(15.0, max(5.0, deadline - time.time())),
    )
    if not ok:
        results = _escape_recover(logger, hwnd, stop_check)
        if not (_is_box_page(results) or _is_box_result_page(results)):
            return fail("进风云宝箱",
                        "点箱子后没认出风云宝箱面板/开箱结果浮层"
                        "（本周开宝次数/已拥有风云宝箱/开启五次…）", results)
    results, _image, region = _scan(logger, hwnd)
    if region is None:
        return fail("读风云宝箱面板", "面板截不到窗口（OCR/截图失败）", results)
    times_before = box_open_times(results, region)
    logger.info("%s 开箱前「本周开宝次数」=%s", LOG_TAG,
                "未识别" if times_before is None else times_before)

    opens = 0          # 发出的开箱点击次数（面板按钮 + 浮层按钮）
    saw_zero = False   # 浮层右上角真读到「风云宝箱：0」

    def open_panel_box(items, reg) -> bool:
        """面板上点一次「开启五次 / 开启一次」；返回是否真的发出点击。"""
        owned = box_owned_count(items)
        if owned is not None and owned <= 0:
            logger.info("%s 已拥有风云宝箱 0 个，不再点开箱按钮", LOG_TAG)
            return False
        want = "five" if (owned is None or owned >= 5) else "one"
        state, pt = box_open_button(items, reg)
        if state != want or pt is None:
            pt = BOX_OPEN_FIVE_POINT_FRAC if want == "five" else BOX_OPEN_ONE_POINT_FRAC
        logger.info("%s 点面板「开启%s」（已拥有 %s）@ 比例 %s", LOG_TAG,
                    "五次" if want == "five" else "一次",
                    "未识别" if owned is None else owned,
                    (round(pt[0], 4), round(pt[1], 4)))
        return _click_frac(logger, rect, pt)

    # 2) 面板 → 先手开一次（用户口径「开启五次」）。箱子不足五个时用「开启一次」。
    if _is_box_page(results):
        if open_panel_box(results, region):
            opens += 1
            if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止", False
            ok, results = y._wait_page(
                logger, hwnd, _is_box_result_page, stop_check, BOX_OPEN_WAIT_SEC)
            if not ok:
                results = _escape_recover(logger, hwnd, stop_check)
                if not _is_box_result_page(results):
                    return fail("开启风云宝箱",
                                "点了「开启五次/一次」后没出开箱结果浮层", results)
            results, _image, region = _scan(logger, hwnd)

    # 3) 结果浮层：按右上角剩余箱数决定点哪颗按钮（「再开五箱」灰了文字还在，
    #    不能看按钮状态，只能看箱数）。不足五箱 → 再开一箱；没有箱子 → 退出。
    rounds = 0
    while rounds < BOX_OPEN_MAX_ROUNDS:
        rounds += 1
        if _stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            return fail("风云宝箱开箱", f"开箱阶段超过预算（已点 {opens} 次）", results)
        if not _is_box_result_page(results):
            if _is_box_page(results):
                # 浮层自己收起了：还没箱就继续开，没箱就交给下面收口
                if open_panel_box(results, region):
                    opens += 1
                    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                        return False, "用户停止", False
                    results, _image, region = _scan(logger, hwnd)
                    continue
            break
        remaining = box_remaining_count(results, region)
        if remaining is not None and remaining <= 0:
            saw_zero = True
        state, pt = box_result_button(results, region)
        if remaining is None:
            # 箱数读不到：挑「退出」收口，回面板后**不再盲开**（不知道还剩几箱，
            # 再点开箱按钮就是无界空点），交给下面的「次数没涨」核验如实收口。
            point = pt if (state == "exit" and pt) else BOX_RESULT_EXIT_POINT_FRAC
            logger.info("%s 浮层箱数读不到，先点「退出」@ 比例 %s", LOG_TAG,
                        (round(point[0], 4), round(point[1], 4)))
            if not _click_frac(logger, rect, point):
                return fail("关闭开箱结果", "点「退出」失败（前台归属闸拒绝/坐标异常）",
                            results)
            if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止", False
            ok, results = y._wait_page(
                logger, hwnd, _is_box_page, stop_check, BOX_RESULT_WAIT_SEC)
            if not ok:
                results = _escape_recover(logger, hwnd, stop_check)
                if not _is_box_page(results):
                    return fail("关闭开箱结果", "点「退出」后没回到风云宝箱面板", results)
            results, _image, region = _scan(logger, hwnd)
            break
        want = "exit" if remaining <= 0 else ("five" if remaining >= 5 else "one")
        texts = {"exit": "退出", "five": "再开五箱", "one": "再开一箱"}
        if state != want or pt is None:
            pt = {"exit": BOX_RESULT_EXIT_POINT_FRAC,
                  "five": BOX_RESULT_FIVE_POINT_FRAC,
                  "one": BOX_RESULT_ONE_POINT_FRAC}[want]
        logger.info("%s 浮层剩余 %d 箱 → 点「%s」@ 比例 %s", LOG_TAG, remaining,
                    texts[want], (round(pt[0], 4), round(pt[1], 4)))
        if not _click_frac(logger, rect, pt):
            return fail("风云宝箱开箱", f"点「{texts[want]}」失败（前台归属闸拒绝/坐标异常）",
                        results)
        if want == "exit":
            if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
                return False, "用户停止", False
            ok, results = y._wait_page(
                logger, hwnd, _is_box_page, stop_check, BOX_RESULT_WAIT_SEC)
            if not ok:
                results = _escape_recover(logger, hwnd, stop_check)
                if not _is_box_page(results):
                    return fail("关闭开箱结果", "点「退出」后没回到风云宝箱面板", results)
            results, _image, region = _scan(logger, hwnd)
            break
        opens += 1
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
        # 开箱动画没走完时再点一下会“看不见变化又点一次”（多消耗/空点），
        # 所以轮询到剩余箱数变了（或浮层收起了）再进入下一轮决策。
        changed = False
        for _ in range(BOX_OPEN_POLL_TRIES):
            results, _image, region = _scan(logger, hwnd)
            if not _is_box_result_page(results):
                changed = True
                break
            current = box_remaining_count(results, region)
            if current is None or current != remaining:
                changed = True
                break
            if not _sleep(0.8, stop_check):
                return False, "用户停止", False
        if not changed:
            logger.info("%s 点「%s」后 %.1fs 内剩余箱数未变（可能点击未被接收）",
                        LOG_TAG, texts[want], BOX_OPEN_POLL_TRIES * 0.8)
        if not (_is_box_result_page(results) or _is_box_page(results)):
            results = _escape_recover(logger, hwnd, stop_check)
            if not (_is_box_result_page(results) or _is_box_page(results)):
                return fail("风云宝箱开箱", "点「再开 X 箱」后落到不认识的界面", results)

    if rounds >= BOX_OPEN_MAX_ROUNDS:
        return fail("风云宝箱开箱",
                    f"连点 {opens} 次仍未把箱子开完（熔断 {BOX_OPEN_MAX_ROUNDS} 轮）", results)

    # 4) 开箱硬证据：顶部「本周开宝次数」增加；箱数读到 0 也算（浮层右上角真读到
    #    「风云宝箱：0」）。两者都没有 = 没开成，不写成功。
    if not _is_box_page(results):
        results = _escape_recover(logger, hwnd, stop_check)
    times_after = box_open_times(results, region) if _is_box_page(results) else None
    verified_opens = 0
    if times_before is not None and times_after is not None and times_after > times_before:
        verified_opens = times_after - times_before
    if opens > 0 and verified_opens <= 0 and not saw_zero:
        return fail("风云宝箱开箱",
                    f"点了 {opens} 次开箱按钮，但「本周开宝次数」没涨、也没读到剩余 0 箱"
                    f"（{times_before}→{times_after}）", results)

    # 5) 左下风云礼袋 + 右上开宝奖励：逐个点，弹「恭喜获得」就是领到的证据。
    #    空态（本周一次都没开过 + 已拥有 0 箱）：2026-12-15 实机手控面板上只有
    #    「本周开宝次数:0」「已拥有风云宝箱:0」——左下是风云令累积里程碑
    #    （300/600/900/1200 锁定宝箱，不是福袋数字，旧实现按数字定袋会把它们当袋点）、
    #    右上三颗开宝奖励图标点开只弹「委托令」等物品说明（解锁条件是开宝 8/16/24 次），
    #    没有奖励浮层。此时整段跳过，别把里程碑数字点成一片物品说明浮层。
    popup_seen = False
    bags_clicked = 0
    icons_clicked = 0
    bags_skipped_empty = False
    bag_before = box_claimed_marks(results, region, BOX_BAG_REGION_FRAC)
    icon_before = box_claimed_marks(results, region, BOX_REWARD_ICON_REGION_FRAC)
    owned_now = box_owned_count(results) if _is_box_page(results) else None
    no_box_rewards = (opens == 0 and verified_opens <= 0 and not saw_zero
                      and owned_now == 0 and (times_before or 0) <= 0)
    if no_box_rewards:
        bags_skipped_empty = True
        logger.info("%s 0 箱可开（已拥有 0 / 本周开宝次数 %s）→ 跳过福袋与开宝奖励小图标",
                    LOG_TAG, "未识别" if times_before is None else times_before)
    bag_points = [] if no_box_rewards else box_bag_points(results, region)
    for pt in bag_points:
        if _stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            break
        ok, results, popped = _click_and_close_popup(
            logger, hwnd, rect, (float(pt[0]), float(pt[1])), stop_check)
        if not ok:
            break
        bags_clicked += 1
        popup_seen = popup_seen or popped
    logger.info("%s 福袋点击 %d/%d（%s）", LOG_TAG, bags_clicked, len(bag_points),
                "有领奖浮层" if popup_seen else "未见领奖浮层")

    icon_points = () if no_box_rewards else BOX_REWARD_ICON_POINTS_FRAC
    for pt in icon_points:
        if _stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            break
        ok, results, popped = _click_and_close_popup(
            logger, hwnd, rect, (float(pt[0]), float(pt[1])), stop_check)
        if not ok:
            break
        icons_clicked += 1
        popup_seen = popup_seen or popped
    if not _is_box_page(results):
        results = _escape_recover(logger, hwnd, stop_check)
    bag_after = box_claimed_marks(results, region, BOX_BAG_REGION_FRAC) if _is_box_page(results) else bag_before
    icon_after = box_claimed_marks(results, region, BOX_REWARD_ICON_REGION_FRAC) if _is_box_page(results) else icon_before
    clicked_claimed = ((bag_after > bag_before) + (icon_after > icon_before)) > 0
    weekly_gained = (verified_opens > 0 or saw_zero
                     or popup_seen or clicked_claimed)

    # 6) 收尾：用户口径「esc 返回日课页面」——ESC 关面板（没关掉再补一次）；
    #    最后再用 `_back_to_main_world` 以 HUD 锚点复核并落在大世界：`run_daily_board`
    #    紧接着会 `_ensure_board` 按 F1 重开青崖书（若停在看板上再按 F1 可能反把它关掉）。
    _press_escape(logger)
    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止", False
    results = _scan(logger, hwnd)[0]
    if _is_box_page(results) or _is_box_result_page(results):
        _press_escape(logger)
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False
        results = _scan(logger, hwnd)[0]
        if _is_box_page(results) or _is_box_result_page(results):
            return fail("风云宝箱收尾", "ESC 后仍停在风云宝箱面板/开箱结果浮层", results)
    ok, back_detail, back_results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        return fail("风云宝箱收尾", f"回不到主世界：{back_detail}", back_results)

    parts = []
    if verified_opens > 0:
        parts.append(f"开箱 {verified_opens} 个（本周开宝次数 {times_before}→{times_after}）")
    elif saw_zero and opens > 0:
        parts.append(f"开箱 {opens} 次（剩余箱数归 0）")
    elif opens == 0:
        parts.append("本周风云宝箱已开完（无箱可开）")
    if bags_skipped_empty:
        parts.append("无箱可开：跳过福袋/开宝奖励小图标")
    else:
        parts.append(
            f"福袋 {bags_clicked} 个（{'有领取反馈' if popup_seen else '未见领取反馈'}）"
        )
        parts.append(f"开宝奖励小图标 {icons_clicked} 个")
    parts.append("ESC 回日课页面（随后看板 F1 重开）")
    detail = "；".join(parts)
    if weekly_gained:
        return True, detail, True
    return True, f"本周风云宝箱无收益（{detail}）", False


def _do_weekly_activity(
    logger, hwnd, step, rect, stop_check, deadline: Optional[float] = None,
) -> Tuple[bool, str, bool]:
    """每周「周活跃奖励」：看板底部进度条上把「可领取」的节点领掉。

    返回 (是否成功, 说明, 是否真拿到收益)。外层 try/except 与风云宝箱/风云狂欢礼同口径：
    先取证再转成失败文案，不让异常冲出 `run_daily_board` 把 100 进度与回大世界带走。
    """
    try:
        return _run_weekly_activity_flow(logger, hwnd, step, rect, stop_check, deadline)
    except Exception as exc:  # noqa: BLE001 - 子流程异常不该让整块日课崩掉
        detail = f"周活跃奖励子流程异常: {type(exc).__name__}: {exc}"
        logger.warning("%s %s", LOG_TAG, detail)
        try:
            _youli()._record_failure(
                logger, hwnd, "周活跃奖励子流程异常", detail, _scan(logger, hwnd)[0],
            )
        except Exception as record_exc:  # noqa: BLE001 - 取证旁路自身失败不能再抛
            logger.debug("%s 周活跃奖励异常取证失败: %s", LOG_TAG, record_exc)
        return False, detail, False


def _run_weekly_activity_flow(logger, hwnd, step, rect, stop_check, deadline=None):
    y = _youli()
    cfg = step.get("weekly_activity")
    cfg = dict(cfg) if isinstance(cfg, dict) else {}
    if cfg.get("enabled") is False:
        return True, "周活跃奖励在步骤参数里关了（跳过）", False
    try:
        timeout = float(cfg.get("timeout_sec") or step.get("weekly_activity_timeout_sec")
                        or DEFAULT_WEEKLY_ACTIVITY_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = DEFAULT_WEEKLY_ACTIVITY_TIMEOUT_SEC
    if deadline:
        timeout = min(timeout, max(20.0, deadline - time.time()))
    deadline = time.time() + max(20.0, timeout)

    def fail(stage: str, detail: str, results=None) -> Tuple[bool, str, bool]:
        """失败即取证（走统一取证链，flow_key=NSHM_DAILY / game_key=nshm）。"""
        try:
            sample = results if results is not None else _scan(logger, hwnd)[0]
            y._record_failure(logger, hwnd, stage, detail, sample)
        except Exception as record_exc:  # noqa: BLE001 - 取证失败不改变结论
            logger.debug("%s 周活跃奖励取证失败(%s): %s", LOG_TAG, stage, record_exc)
        return False, detail, False

    results, _image, region = _scan(logger, hwnd)
    if region is None:
        return fail("读周活跃奖励", "截不到窗口（OCR/截图失败）", results)
    if not y._hit(y._texts(results), WEEKLY_ACTIVITY_TEXTS):
        # 刚点完 100 进度节点可能还在过关动画：等一拍再看，读不到才如实失败
        if not _sleep(PAGE_SETTLE_SEC, stop_check):
            return False, "用户停止", False
        results, _image, region = _scan(logger, hwnd)
        if region is None:
            return fail("读周活跃奖励", "截不到窗口（OCR/截图失败）", results)
        if not y._hit(y._texts(results), WEEKLY_ACTIVITY_TEXTS):
            if y._hit(y._texts(results), WEEKLY_ACTIVITY_COLLAPSED_TEXTS):
                return True, "周活跃奖励为折叠态（即将领取，当前未到可领档），跳过", False
            return fail("读周活跃奖励",
                        "看板底部没读到「周活跃奖励」（可能不在青崖书看板或版式变了）",
                        results)

    claims = 0
    verified = 0
    stuck: List[float] = []
    while claims < WEEKLY_ACTIVITY_MAX_CLAIMS:
        if _stopped(stop_check):
            return False, "用户停止", False
        if time.time() > deadline:
            if claims == 0:
                return fail("周活跃奖励", f"读取周活跃奖励超过预算（{timeout:.0f}s）", results)
            break
        points = [
            p for p in weekly_activity_claim_points(results, region)
            if all(abs(p[0] - sx) > WEEKLY_ACTIVITY_NODE_MATCH_DX for sx in stuck)
        ]
        if not points:
            break
        pt = points[0]
        logger.info("%s 领取周活跃奖励节点 @ 比例 %s", LOG_TAG,
                    (round(pt[0], 4), round(pt[1], 4)))
        if not _click_frac(logger, rect, pt):
            return fail("周活跃奖励领取", "点可领取节点失败（前台归属闸拒绝/坐标异常）", results)
        claims += 1
        if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
            return False, "用户停止", False

        # 验到账：领奖浮层（关掉后再扫下一个）或该节点「可领取」气泡消失；
        # 多等两轮防领取动画没落定被误判成未到账。
        popped = False
        settled = False
        last, last_region = results, region
        for attempt in range(WEEKLY_ACTIVITY_POLL_TRIES):
            after, _img, after_region = _scan(logger, hwnd)
            if after_region is None:
                break
            last, last_region = after, after_region
            if _has_reward_popup(after):
                popped = True
                break
            remain = weekly_activity_claim_points(after, after_region)
            if not any(abs(p[0] - pt[0]) <= WEEKLY_ACTIVITY_NODE_MATCH_DX for p in remain):
                settled = True
                break
            if attempt + 1 < WEEKLY_ACTIVITY_POLL_TRIES:
                if not _sleep(WEEKLY_ACTIVITY_POLL_INTERVAL_SEC, stop_check):
                    return False, "用户停止", False
        if popped:
            y._dismiss_popups(logger, hwnd, stop_check)
            verified += 1
            results, _image, region = _scan(logger, hwnd)
            if region is None:
                break
            continue
        if settled:
            verified += 1
            results, region = last, last_region
            continue
        # 点了没到账：这个节点不再回点（防连点），其余可领节点照试
        stuck.append(pt[0])
        logger.error("%s 周活跃奖励节点未到账 @ 比例 %s", LOG_TAG,
                     (round(pt[0], 4), round(pt[1], 4)))
        results, region = last, last_region

    if claims and not verified:
        return fail("周活跃奖励领取",
                    f"点了 {claims} 次可领取节点，既没出领奖浮层、「可领取」气泡也没消失",
                    results)
    if verified:
        detail = f"已领取周活跃奖励 {verified} 个节点（点击 {claims} 次）"
        if claims > verified:
            detail += f"，另有 {claims - verified} 次点击未到账"
        return True, detail, True
    return True, "周活跃奖励未见可领取节点（今日未到 100 或已领）", False


def _claim_progress_100(logger, hwnd, rect, stop_check) -> Tuple[bool, str]:
    """点左下「日课点进度」的 100 节点，并报告有没有领到。"""
    y = _youli()
    results, _image, region = _scan(logger, hwnd)
    pt = progress_100_point(results, region)
    if pt is None:
        pt = PROGRESS_100_FALLBACK_FRAC
        logger.info("%s 未认出 100 数字，按实测比例点兜底 %s", LOG_TAG, PROGRESS_100_FALLBACK_FRAC)
    else:
        logger.info("%s 点 100 进度节点 @ 比例 %s", LOG_TAG, (round(pt[0], 4), round(pt[1], 4)))
    if not _click_frac(logger, rect, pt):
        return False, "100 进度节点点击失败（前台归属闸拒绝/坐标异常）"
    if not _sleep(ACTION_COOLDOWN_SEC, stop_check):
        return False, "用户停止"
    after = _scan(logger, hwnd)[0]
    texts = y._texts(after)
    if y._hit(texts, y.REWARD_POPUP_TEXTS) or y._hit(texts, y.BLANK_CLOSE_TEXTS):
        y._dismiss_popups(logger, hwnd, stop_check)
        return True, "100 进度奖励已领取"
    # 没有领奖浮层 = 没能证明真领到（2026-12-15 实跑日课点只有 40 时也走这里，
    # 旧实现返回 True 把没到 100 的日课当成点成功过）；改严收口后按未领到处理。
    return False, "已点 100 进度节点但未见领奖浮层（未到 100 或今日已领）"


# ── 入口 ────────────────────────────────────────────────────────────────────

def load_daily_step(logger: Optional[logging.Logger] = None) -> Optional[dict]:
    """取 `flow_configs.json` 里 `NSHM_DAILY` 的 `nshm_daily` 步骤（无则 None）。

    返回 None 表示流程没配 / `enabled:false` / 没有该步骤：调用方据此退回旧的
    「只跑游历」路径（老配置不塌），别当失败处理。
    """
    try:
        from .foreground_flow_runner import _load_flow_config

        cfg = _load_flow_config(FLOW_KEY) or {}
    except Exception as exc:  # noqa: BLE001 - 配置读不出来按「未配置」处理
        if logger is not None:
            logger.warning("%s 读取流程配置 %s 失败: %s", LOG_TAG, FLOW_KEY, exc)
        return None
    if not cfg or cfg.get("enabled", True) is False:
        return None
    for step in cfg.get("steps") or []:
        if isinstance(step, dict) and str(step.get("action") or "") == DAILY_ACTION:
            return dict(step)
    return None


def run_daily_board(
    logger: logging.Logger,
    hwnd: int,
    step: Optional[dict] = None,
    *,
    scales=None,
    confidences=None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """逆水寒「日课」看板：主世界 → 青崖书 → 逐卡推进 → 领取 → 100 进度 → 周活跃奖励 → 回大世界。

    返回 (是否成功, 说明)。子任务没有固定先后：每一轮都重新读板、按
    `plan_next_action` 现挑一个动作，所以「先刷到哪个就做哪个」是自然结果。
    """
    step = dict(step or load_daily_step(logger) or {})
    y = _youli()
    try:
        timeout = max(60.0, float(step.get("timeout_sec") or DEFAULT_TIMEOUT_SEC))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SEC
    deadline = time.time() + timeout

    rect = y._rect(hwnd)
    if not rect:
        return False, "窗口区域取不到（最小化/句柄失效），无法开始日课"
    if _stopped(stop_check):
        return False, "用户停止"

    ok, detail = _ensure_board(logger, hwnd, step, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "打开青崖书", detail, _scan(logger, hwnd)[0])
        return False, detail

    # 每周「风云宝箱」（看板**左侧**那颗箱子）：每周只有一次收益，排在五卡轮转之前才
    # 不会被五卡子任务预算挤掉（2026-12-13 用户口径：「每周日点那个宝箱，开启五次，
    # 再开五箱直到不足五箱，那就开一箱，没有箱子就退出。左下角还有一排福袋随便点一个
    # 福袋图标，随后右上角就解锁了。小图标都点一下，esc 返回日课页面。」）
    box_ok, box_detail, box_gained = _do_weekly_box(
        logger, hwnd, step, rect, stop_check, deadline)
    if _stopped(stop_check):
        return False, "用户停止"
    if not box_ok:
        logger.warning("%s 风云宝箱失败：%s", LOG_TAG, box_detail)
    # 它收尾已经回到日课页面/主世界，这里按 F1 重开青崖书继续（与风云狂欢礼同一口径）。
    ok, back_detail = _ensure_board(logger, hwnd, step, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "风云宝箱后回看板", back_detail,
                          _scan(logger, hwnd)[0])
        return False, f"风云宝箱后回不到青崖书：{back_detail}"

    # 每周「风云狂欢礼」（看板右下角那颗箱子）：**先做**。每周只有一次，排在五卡轮转
    # 之前才不会被子任务预算挤掉（2026-12-18 用户口径：日课界面 → 右下角 5/1 →
    # 箱子 → 升级五次 → 变「领取」→ 领完两次 ESC 回主界面）。失败/本周已领完都只记
    # 进摘要，不阻断五卡与 100 进度（与小镇/游历同一口径）。
    carnival_ok, carnival_detail, carnival_gained = _do_carnival_gift(
        logger, hwnd, step, rect, stop_check, deadline)
    if _stopped(stop_check):
        return False, "用户停止"
    if not carnival_ok:
        logger.warning("%s 风云狂欢礼失败：%s", LOG_TAG, carnival_detail)
    # 它与小镇/游历/拍照同口径：收尾已经 ESC 回主界面，这里按 F1 重开青崖书继续五卡。
    ok, back_detail = _ensure_board(logger, hwnd, step, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "风云狂欢礼后回看板", back_detail,
                          _scan(logger, hwnd)[0])
        return False, f"风云狂欢礼后回不到青崖书：{back_detail}"

    try:
        max_rounds = max(1, int(step.get("max_rounds") or DEFAULT_MAX_ROUNDS))
    except (TypeError, ValueError):
        max_rounds = DEFAULT_MAX_ROUNDS
    try:
        refresh_max = max(1, int(step.get("refresh_max_per_slot") or REFRESH_MAX_PER_SLOT))
    except (TypeError, ValueError):
        refresh_max = REFRESH_MAX_PER_SLOT
    allow_refresh = bool(step.get("refresh_unknown_cards", True))

    done_titles: set = set()
    # 「刷不动/刷到上限」的卡位次（plan_next_action 据此跳过）；刷新成功只换成一张新的
    # 未知卡时**不**进这里——下一轮继续刷同一张，直到刷出子任务或到 refresh_max。
    tried_refresh: set = set()
    refresh_counts: Dict[int, int] = {}
    refresh_notes: Dict[int, str] = {}
    claims = 0
    # 点了「领取」的次数（含没到账的）：只进日志与摘要，**不参与收益判定**
    claim_attempts = 0
    # 点了没到账的卡位次：claimable 只认「领取」水印，卡被点开/点击没被接收时水印
    # 还在、它不会变，不显式跳过就会每轮再选中同一张卡（2026-12-14 连点 7 次就是这么来的）。
    stuck_slots: set = set()
    unverified: List[str] = []
    # 跑成的子任务计数：收口判「有没有真收益」时只认它和 claims，不看摘要文字
    # ——小镇那趟失败时详情里也可能带「小镇收菜完成」，按文字判会把空跑写成成功。
    subtasks_ok = 0
    # 真失败过的子任务名：收口改严后，有一条失败就不许写「日课完成」（2026-12-15）。
    failed_subtasks: List[str] = []
    notes: List[str] = []
    unknown: List[str] = []
    # 看板指纹（进循环前 / 收尾各一份）：两份都没变化 = 这一轮没在游戏里推动任何东西
    snap_before: Tuple = ()
    snap_after: Tuple = ()
    rounds = 0
    while rounds < max_rounds:
        rounds += 1
        if _stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            y._record_failure(
                logger, hwnd, "日课轮次", f"超过总预算 {timeout:.0f}s", [],
            )
            return False, f"日课超过总预算（{timeout:.0f}s，已领 {claims} 次）"
        board = read_board(logger, hwnd)
        if board is None:
            y._record_failure(logger, hwnd, "读青崖书看板", "读不到青崖书看板（OCR/截图失败）", [])
            return False, "读不到青崖书看板（OCR/截图失败）"
        if not snap_before:
            snap_before = _board_snapshot(board)
        if not board["is_board"]:
            ok, detail = _ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "回看板", detail, board["results"])
                return False, f"当前不在青崖书看板，且回不来：{detail}"
            continue

        action, slot = plan_next_action(board["cards"], done_titles, tried_refresh,
                                        allow_refresh=allow_refresh,
                                        skip_slots=stuck_slots)
        if action == "done":
            break

        if action == "claim":
            card = board["cards"][slot]
            claim_attempts += 1
            ok, detail = _claim_one(logger, hwnd, rect, card, stop_check)
            if ok:
                claims += 1
                # 这张卡能领 = 这一项今天已经做完了（用户口径「做完了点领取，每个都要点」）：
                # 顺手记进 done，别再跑一遍子任务——尤其小镇/游历，进模块是要花时间了。
                label = SUBTASK_LABELS.get(subtask_key(card.get("title") or ""))
                if label:
                    done_titles.add(label)
                continue
            if detail == "用户停止":
                return False, "用户停止"
            # 没到账：这张卡本轮不再重试（见 stuck_slots 注释），也不中断整块日课——
            # 其余卡、100 进度与回大世界照走，最后由收口如实判失败并写清哪张卡没到账。
            stuck_slots.add(int(slot))
            unverified.append(f"「{_card_label(card)}」{detail}")
            logger.error("%s 领取「%s」未到账：%s", LOG_TAG, _card_label(card), detail)
            continue

        if action == "town":
            # 只做小镇：不因为板上还有游历卡就顺手跑一趟游历（各走各的路径）。
            ok, detail = _do_town(logger, hwnd, step, rect, stop_check)
            done_titles.add("小镇")
            notes.append(f"小镇{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
            if not ok:
                failed_subtasks.append("小镇")
                logger.warning("%s 小镇子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = _ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "小镇后回看板", back_detail, [])
                return False, f"小镇后回不到青崖书：{back_detail}"
            continue

        if action == "youli":
            if scales is None and confidences is None:
                ok, detail = _do_youli(logger, hwnd, step, stop_check)
            else:
                ok, detail = _do_youli(
                    logger, hwnd, step, stop_check,
                    scales=scales, confidences=confidences,
                )
            # 无论成败都记下来：失败还反复重跑会吃掉整个预算
            done_titles.add("游历")
            notes.append(f"游历{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
            if not ok:
                failed_subtasks.append("游历")
                logger.warning("%s 游历子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = _ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "游历后回看板", back_detail, [])
                return False, f"游历后回不到青崖书：{back_detail}"
            continue

        if action == "moments":
            ok, detail = _do_moments(logger, hwnd, step, rect, stop_check)
            done_titles.add("朋友圈")
            notes.append(f"朋友圈{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
            if not ok:
                failed_subtasks.append("朋友圈")
                logger.warning("%s 朋友圈子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = _ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "朋友圈后回看板", back_detail, [])
                return False, f"朋友圈后回不到青崖书：{back_detail}"
            continue

        if action == "favor":
            ok, detail = _do_favor(logger, hwnd, step, rect, stop_check)
            done_titles.add("好感度")
            notes.append(f"好感度{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
            if not ok:
                failed_subtasks.append("好感度")
                logger.warning("%s 好感度子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = _ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "好感度后回看板", back_detail, [])
                return False, f"好感度后回不到青崖书：{back_detail}"
            continue

        if action == "photo":
            ok, detail = _do_photo(logger, hwnd, step, rect, stop_check)
            done_titles.add("拍照")
            notes.append(f"拍照{'完成' if ok else '失败'}（{detail}）")
            if ok:
                subtasks_ok += 1
            if not ok:
                failed_subtasks.append("拍照")
                logger.warning("%s 拍照子任务失败：%s", LOG_TAG, detail)
            ok, back_detail = _ensure_board(logger, hwnd, step, stop_check)
            if not ok:
                y._record_failure(logger, hwnd, "拍照后回看板", back_detail, [])
                return False, f"拍照后回不到青崖书：{back_detail}"
            continue

        if action == "refresh":
            card = board["cards"][slot]
            attempts = refresh_counts.get(int(slot), 0) + 1
            refresh_counts[int(slot)] = attempts
            ok, detail, _new_title = _refresh_card(
                logger, hwnd, rect, card, stop_check)
            if ok:
                # 刷新成功（卡名变了）：若换出来的还是不认识的任务，下一轮还挑这张卡。
                # 2026-12-15 实机手控：单卡连刷 9 次才出「好感度」；旧口径「每张卡只试
                # 一次」会直接停在 80 日课点、100 节点与周活跃都领不到。
                refresh_notes[int(slot)] = detail
                if attempts >= refresh_max:
                    tried_refresh.add(int(slot))
                    unknown.append(
                        f"卡{slot + 1}「{card.get('title') or '未识别'}」"
                        f"连刷 {attempts} 次未出可做任务")
                    logger.info("%s 卡%d 连刷 %d 次仍不认识，放弃该卡：%s",
                                LOG_TAG, slot + 1, attempts, detail)
                continue
            # 刷新失败（卡名没变/点开了任务）：这张卡别再空点，记进未知清单
            tried_refresh.add(int(slot))
            unknown.append(f"卡{slot + 1}「{card.get('title') or '未识别'}」")
            logger.info("%s 卡%d 刷不了：%s", LOG_TAG, slot + 1, detail)
            continue

        break  # 未预期的动作名：退出循环，按已有结果收口

    # 刷新记录别刷屏：每张刷过的卡合成一条（次数 + 末次文案）
    for rslot in sorted(refresh_notes):
        notes.append(
            f"刷新卡{rslot + 1} {refresh_counts.get(rslot, 1)} 次（末次：{refresh_notes[rslot]}）")

    # 收尾：再统一领一轮（子任务完成/刷新出来的卡此时都可领）
    try:
        claim_rounds = max(1, int(step.get("max_claim_rounds") or DEFAULT_CLAIM_ROUNDS))
    except (TypeError, ValueError):
        claim_rounds = DEFAULT_CLAIM_ROUNDS
    for _ in range(claim_rounds):
        if _stopped(stop_check):
            return False, "用户停止"
        if time.time() > deadline:
            break
        board = read_board(logger, hwnd)
        if board is None or not board["is_board"]:
            break
        # 已经「点了没到账」的卡不再补领：claimable 不会因为它失败而变，重试只会空点
        target = next((c for c in board["cards"]
                       if c.get("claimable") and int(c["slot"]) not in stuck_slots), None)
        if target is None:
            break
        claim_attempts += 1
        ok, detail = _claim_one(logger, hwnd, rect, target, stop_check)
        if ok:
            claims += 1
            continue
        if detail == "用户停止":
            return False, "用户停止"
        stuck_slots.add(int(target["slot"]))
        unverified.append(f"「{_card_label(target)}」{detail}")
        logger.error("%s 补领「%s」未到账：%s", LOG_TAG, _card_label(target), detail)

    progress_ok, progress_detail = _claim_progress_100(logger, hwnd, rect, stop_check)
    # 每周「周活跃奖励」（看板底部进度条）：用户口径「每天日课领完可以领周活跃奖励，
    # 一天 100，一周最多 500」。排在五卡领取与 100 进度之后（日课做完才累积到 100 的
    # 倍数）；失败只写进摘要，不阻断回大世界。
    weekly_ok, weekly_detail, weekly_gained = _do_weekly_activity(
        logger, hwnd, step, rect, stop_check, deadline)
    if _stopped(stop_check):
        return False, "用户停止"
    if not weekly_ok:
        logger.warning("%s 周活跃奖励失败：%s", LOG_TAG, weekly_detail)
    # 收尾指纹取此刻的看板：100 节点与周活跃奖励那一排都与卡槽不重叠，不改变卡片状态
    after_board = read_board(logger, hwnd)
    snap_after = _board_snapshot(after_board)
    # 复用这一帧的 OCR：判定和取证都基于同一帧（不再为取证多跑一遍识别）
    after_results = list((after_board or {}).get("results") or [])

    # 三条闸门判的是「看板还亮着哪张卡」，所以判定 + 取证都必须停在**这一帧看板**上，
    # 回大世界要挪到它们之后。2026-12-18 11:32 实跑（flow_failures #893）就是反例：
    # 取证发生在 ESC 回大世界之后，证据图是玩家站在大理竹林的空场景，12 条 OCR 全是
    # 大世界 HUD（跳跃空格 / 冲刺左Shift / 99(28)级 / 菠萝农场·种植），一条看板文字
    # 都没有——「未做卡：游历、拍照」判得对不对，事后完全没有办法复核。
    parts = [f"领取到账 {claims} 次（点击 {claim_attempts} 次）"]
    claimable_before = _claimable_count(snap_before)
    claimable_after = _claimable_count(snap_after)
    if snap_before and snap_after:
        parts.append(f"可领卡 {claimable_before}→{claimable_after}")
    if unverified:
        parts.append("未到账：" + "、".join(unverified))
    parts.extend(notes)
    parts.append(f"风云宝箱{'完成' if box_ok else '失败'}（{box_detail}）")
    parts.append(f"风云狂欢礼{'完成' if carnival_ok else '失败'}（{carnival_detail}）")
    if unknown:
        parts.append("刷不掉/不认识：" + "、".join(unknown))
    if progress_ok:
        parts.append(progress_detail)
    else:
        parts.append(f"100 进度未确认领到（{progress_detail}）")
    parts.append(f"周活跃奖励{'完成' if weekly_ok else '失败'}（{weekly_detail}）")

    # 第二道闸（2026-12-14）：看板指纹前后一样 = 这一轮没在游戏里推动任何东西。
    # 此时**无视 claims**——「点了 N 次」不是收益，只有到账（浮层/卡变灰）才算；
    # 两者矛盾说明「领取」水印判据或点击落点出了问题，宁可判空跑也不把死掉的日课写成成功。
    # 只作废领取证据、不作废子任务/每周宝箱/风云狂欢礼/周活跃奖励：它们各自有硬证据
    # （赠礼次数 50→49、点赞图标变亮、开宝次数上涨、领奖浮层、可领取气泡消失），与本闸门无关。
    board_changed = bool(snap_before) and bool(snap_after) and snap_before != snap_after
    claim_evidence = claims > 0
    if snap_before and snap_after and not board_changed:
        if claim_evidence:
            logger.error(
                "%s 领取计数 %d 与看板状态矛盾（可领卡 %d→%d 没变），不计为收益",
                LOG_TAG, claims, claimable_before, claimable_after,
            )
        claim_evidence = False
        parts.append("看板状态无变化")
    did_anything = (claim_evidence or subtasks_ok > 0 or carnival_gained or box_gained
                    or weekly_gained)

    # 第三道闸（2026-12-15）：did_anything 只防「零收益空跑」，不能当「日课做完」。
    # 12-15 11:31 实跑：可领卡 1→0 + 小镇收菜（did_anything=True），同时游历失败、
    # 朋友圈失败、风云狂欢礼失败、周活跃奖励失败、100 进度没浮层、看板还亮着
    # 游历/朋友圈/拍摄/副本，却被写成「日课完成」→ 任务级「成功」。改严后的完成条件：
    # 无未到账、无失败子任务、无失败的每周流程、100 进度真领到、收尾看板无残留未领卡，
    # 且至少有一份真收益（did_anything）。任何一条不满足都如实判「日课未完成」。
    final_board_ok = bool(after_board and after_board.get("is_board"))
    unclaimed = unclaimed_card_labels(after_board)
    if not final_board_ok:
        parts.append("收尾读不到看板")
    elif unclaimed:
        parts.append("未做卡：" + "、".join(unclaimed))
    # 子任务自报「完成」但卡片仍是亮卡 = 游戏没记账（2026-12-19 实跑：朋友圈亮度 81→158、
    # 游历点了「奖励领取」，两张卡却一直是亮的，日课点停在 60）。这里只把矛盾点明，
    # **不动 ok/subtasks_ok**（终审仍是 unclaimed 那一条，判失败的口径不变）。
    if unclaimed:
        miscredited = [label for label in ("朋友圈", "游历")
                       if label in unclaimed and any(f"{label}完成" in n for n in notes)]
        if miscredited:
            parts.append("自报完成但卡片未记账：" + "、".join(miscredited))

    incomplete_reasons: List[str] = []
    if unverified:
        incomplete_reasons.append("领取未到账")
    if failed_subtasks:
        incomplete_reasons.append("子任务失败：" + "、".join(failed_subtasks))
    if not box_ok:
        incomplete_reasons.append("风云宝箱失败")
    if not carnival_ok:
        incomplete_reasons.append("风云狂欢礼失败")
    if not weekly_ok:
        incomplete_reasons.append("周活跃奖励失败")
    if not progress_ok:
        incomplete_reasons.append("100 进度未领到")
    if not final_board_ok:
        incomplete_reasons.append("收尾读不到看板")
    elif unclaimed:
        incomplete_reasons.append("未做卡：" + "、".join(unclaimed))
    if not did_anything:
        incomplete_reasons.append("零收益")

    body = "；".join(parts)
    if incomplete_reasons:
        # 摘要不许再写「日课完成」：零收益或半成品都如实说未完成，且按 ERROR 打。
        summary = f"日课未完成（{body}）"
        logger.error("%s %s", LOG_TAG, summary)
        # 此刻还没 ESC，屏幕上就是判错的那张看板：截图 + 标注图 + 当帧 OCR 与摘要
        # 严格同源。`extra` 带上逐卡状态与前后指纹，事后不必再靠猜。
        y._record_failure(
            logger, hwnd, "日课整体", summary, after_results,
            extra={
                "reasons": list(incomplete_reasons),
                "claims": claims,
                "claim_attempts": claim_attempts,
                "board_is_board": bool((after_board or {}).get("is_board")),
                "board_cards": [
                    {
                        "slot": int(card.get("slot", 0)),
                        "title": str(card.get("title") or ""),
                        "bright": card.get("bright"),
                        "claimable": bool(card.get("claimable")),
                        "claimed": bool(card.get("claimed")),
                        "looks_claimed": bool(_card_looks_claimed(card)),
                    }
                    for card in ((after_board or {}).get("cards") or [])
                ],
                "snap_before": [list(row) for row in (snap_before or ())],
                "snap_after": [list(row) for row in (snap_after or ())],
            },
        )
    else:
        summary = f"日课完成（{body}）"

    # _back_to_main_world 的契约是 (ok, detail, results) 三元组（nshm_youli）；
    # 这里曾按二元解包，收尾「回大世界」一走到就
    # too many values to unpack (expected 2)（2026-12-13 #802/#804）。
    # 顺序：先判定+取证（看板帧）→ 再回大世界。回大世界失败单独记一条，日课整体那条
    # 证据仍然有效，两条都留（不是重复记录：一条是结论，一条是收尾动作）。
    ok, detail, _results = y._back_to_main_world(logger, hwnd, stop_check)
    if not ok:
        y._record_failure(logger, hwnd, "回大世界", detail, _scan(logger, hwnd)[0])
        return False, detail
    return (False, summary) if incomplete_reasons else (True, summary)
