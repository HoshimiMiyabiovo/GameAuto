# 月度事项、周常与月商店

> 从 [../07-operations.md](../07-operations.md) 按主题拆出（原文搬移，未改语义；标题统一为二级以便归入本篇）。

## 崩铁自塑尘脂每月合成（HSR_MONTHLY 第 3 步，2026-11-01）

- **路径**（4 张截图 + 实机确认）：主界面 `B` → 背包 → 顶部**倒数第二个**图标「贵重物」
  → 第一行第 5 格 自塑尘脂 → 右侧「获得途径」第二条「万能合成机 - 使用遗器残骸合成」
  → 合成界面（材料合成）→ 点到「本月还可合成 0」。
- **成本与上限**：一次消耗**遗器残骸 ×800**（2026-11-01 实机：持有 20940/800）；自塑尘脂
  **每月限购**，本月满了之后右侧显示「本月还可合成：0」、底部按钮变红「已达上限」。
  口径（2026-11-01）：**能合多少合多少**，材料用完或到月上限都算正常结束。
- **判据只有一个**：右侧「本月还可合成：N」。
  - N=0 / 按钮「已达上限」/「材料不足」→ 一次都不点，正常返回；
  - N>0 → 点底部合成 → 重读 N，每减 1 记一次成功；**连续两次不减**判定卡住并失败（不无限点）。
  - 注意「材料合成」标题里也有「合成」二字，按钮 OCR 必须限定 `craft_button_region_frac`
    （默认窗口下半部中间），否则会把标题当按钮点。
- **模板**：`assets/templates/崩铁-自塑尘脂-已达上限.png`（873×47，红条 + 白字，从实机截图
  `data/artifacts/ref_starrail_resin_synth_20261101.png` 裁，自匹配 **1.0000 @ (666,847)**）。
  贵重物页签 / 自塑尘脂格子 / 万能合成机条**没有裁模板**——当时只有 1091×613 缩略图，
  到 1920 画面是 1.76 倍，现有 `match_scales=[1.0,1.25,0.8]` 匹配不上，所以改用 `point_frac`。
- **比例坐标是唯一依据，未实机跑过（务必知道）**：`tab/item/source/craft_button` 四个
  `point_frac` 按 1920×1080 截图量的，2026-11-01 定案「先不验，等 12 月实跑」。跑偏的后果可控：
  页签/格子点歪 → 详情不显示「自塑尘脂」→ 整步失败；来源条点歪 → 看不到「本月还可合成/所需材料」
  → 整步失败；**任何一步失败都会先 `_leave_to_main` 退回主界面**再返回，不会把游戏留在背包页
  （留在背包页会让下一次 `starrail_enter_main` 认不出主界面）。
- **接线**：`runtime/hsr_resin_craft.py::craft_self_modeling_resin`；
  `foreground_flow_runner._dispatch_step_action` 新增 `hsr_resin_craft` 分支；
  `flow_configs[.example].json` 的 `HSR_MONTHLY.steps` 追加第 3 步（余烬兑换之后）。
  不独立成任务，随 `HSR_MONTHLY` 每月一次。
- **回归**：`tests/suite_hsr_resin_craft_20261101.py`（47 项断言，ALL PASS）：
  「0 次不点」「N 递减到 0」「材料不足」「已达上限模板」「卡住失败」「用户停止」
  「背包已开不按 B」「按钮区域排除标题」「失败必退回主界面」「dispatch 接线」「配置/模板自匹配」。
- **首次实跑看什么**：日志 `[自塑尘脂]` 前缀会逐条打印「已在/已切到」「模板/比例坐标 @ (x,y)」。
  12 月 1 日若失败，先看命中坐标与失败截图，再按实机画面补模板（补了模板就会自动优先走模板，
  比例坐标自动降级为兜底）。

## 绝区零恶名狩猎每周三次 + 自动战斗移植（2026-11-01）

- **路径**（9 张截图逐步确认）：主界面 `F2` → 快捷手册「训练」页签 → 左侧「恶名狩猎」
  → 「库萨里库」行「前往」→「是否立即传送？」确认 → 详情页「下一步」→ 配队页「出战」
  （**配队不改**）→ 等右上角开始计时 → 向前 `W` 走 2 秒 → 自动战斗 → 结算「完成」
  → 循环到本周 3 次 → 左下「奖励入口」→「周期挑战 → 全部领取」→ 返回。
- **自动战斗是照抄 OneDragon 的代码，不是调它的 exe/接口**（2026-11-01 原话：
  「照抄自动战斗代码，那玩意不一定能接出来」）。移植清单：
  - `one_dragon/yolo/yolov8_onnx_cls.py` + `onnx_utils.py` → `FlashClassifier`
    （letterbox 640×640、左上补 114、/255、CHW）；
  - `zzz_od/auto_battle/auto_battle_dodge_context.py` → 闪光闪避（1=红→闪避，2=黄→格挡，都是空格）；
  - `screen_info/battle.yml` → `zzz_battle_assist.py` 顶部的 4 个区域常量（1920×1080 基准）；
  - `template/battle/btn_*.png` → `assets/templates/绝区零-战斗-*.png`（9 张）；
  - `models/flash_classifier/yolov8n-640-flash-20250921/model.onnx` →
    `data/models/flash_classifier/...`（5.7MB，走 `data/` 不进版本库）。
  - **GPL-3.0 本地自用**，与之前复制 OneDragon 模板同一口径。
- **主动砍掉的（不是忘做）**：Yolo 距离识别 + 自动转向（定案「W 走两秒」）；
  音频闪避（soundcard/librosa/scipy/sklearn 四个重依赖）；24k 行 YAML 配队策略 + 条件状态机
  （换成**针对固定配队手写的轮转**，见下条）；逐角色 agent_state 层数识别（先用固定节奏代替）；
  连携技头像模板匹配（换成区域亮度，**实测不可靠所以默认关闭**）。
- **固定配队是紊乱队（2026-11-01 核实）**：用户配队是 蕾米埃尔 / 菲欧妮 / 维琳娜。查
  `src/zzz_od/game_data/agent.py` 确认三人**全是 `AgentTypeEnum.ANOMALY`**：
  - 蕾米埃尔 `remielle`：`DmgTypeEnum.LUMIFLUX`（流光），状态「浮晖」层数条 +「虚曜」连接；
  - 菲欧妮 `phoenix`：`FIRE`（火），状态「燔焰」层数条 +「升变」连接；
  - 维琳娜 `velina`：`WIND`（风），状态「风华」层数条。
  三种属性 = 典型**紊乱队**：A 打出异常 → B 用另一种属性再打出异常 → 触发紊乱高伤。
  所以正确打法不是「谁站场谁连点」，而是**三人轮流上场各自把 E 打出去**。
  **更正（2026-11-01 22:25）**：上一版这里写成「通用策略一次都没引用这三个人的状态模板」，
  是**搜错了关键字**（搜英文 `remielle/phoenix` 未命中，配置里用的是中文状态名）。实际上
  `config/auto_battle/全配队通用.merged.yml` 里 蕾米埃尔 52 行、菲欧妮 20 行、维琳娜 24 行引用，
  另有 `auto_battle_state_handler/速切模板-{菲欧妮,维琳娜}.sample.yml`、
  `蕾米埃尔-入场.sample.yml`、`连携模板-蕾米埃尔.sample.yml`、
  `auto_battle_operation/{菲欧妮-长按普攻-焚罪,蕾米埃尔-入场技}.sample.yml`。
  **OneDragon 是给这三人做过适配的**，而且写得比固定节奏轮转精细得多（见下）。
- **战斗循环（`zzz_battle_assist.py`）**：优先级 闪避 > 终结技 Q > 到点切人 > 特殊技 E > 普攻。
- **键位（2026-11-01 二次核实，之前写反过一次，务必按这个来）**：ZZZ PC 默认
  **闪避 = Shift（或鼠标右键）、切换下一位 = 空格、切换上一位 = C、特殊技 = E、
  终结技 = Q、普攻 = 鼠标左键；1/2/3 是连携队友，不是切人**。
  依据：OneDragon `_KEY_DEFAULTS`（`dodge: shift` / `switch_next: space` / `switch_prev: c`）
  与 ZZZ 官方默认完全一致；实机截图里 Space 标在黄色圆环按钮上，那个是**切人**按钮。
  踩过的坑：曾误判成「空格闪避 + 1/2/3 切人」，那样会变成该闪避时切人、该切人时按连携。
  配置项 `dodge_key` / `switch_key` 可覆盖（改过键位的用户）。
  `dwell_sec=6` 秒到点按空格切下一位；切人动画 0.6s 内不出招。
- **状态驱动（2026-11-01 补齐，`runtime/zzz_agent_state.py`）**：按 OneDragon
  `agent_state_checker.check_length_by_foreground_color` 的算法实现「HSV 前景色过滤 →
  外接矩形宽度 / 条宽 × max_length」，H 环绕（如菲欧妮 H=4±9 → -5~13）拆两段掩码处理。
  参数全抄官方：菲欧妮-燔焰 hsv(4,128,255)±(9,128,55) 上限 120；维琳娜-风华
  hsv(0,255,255)±(90,220,200) 上限 135；蕾米埃尔-浮晖 hsv(143,140,174)±(7,37,81) 上限 100。
  取样坐标：1 号位来自 agent_state/*/config.yml 原值，2/3 号位按同位置其他角色推算
  （OneDragon 只给了菲欧妮 1 号位、维琳娜 1 号位 + 2 人队 2 号位），**首跑必须用日志核对数值**。
- **决策循环（`_decide`）**：站场角色资源条读数值，按 OneDragon 策略分支——
  菲欧妮 燔焰≥90 长按普攻 3.5s 放焚罪（7×0.5s，异放伤害）、<30 切走；
  维琳娜 风华≥85 长按普攻 3s（6×0.5s）、<30 切走；
  蕾米埃尔 浮晖=100 长按强化特殊技 2.5s（模板结尾自带切下一位）、<20 切走。
  长按实现照抄「按下 → 每 0.5s 重复按下 → 松开」；长按期间阻塞主循环不闪避
  （OneDragon 同样用「无视闪光」屏蔽，刻意为之）。
  **资源条读不到（None）自动退回固定 6 秒节奏轮转**，保证不会站着不动。
- **仍未做**：黄光「招架支援」的支援攻击键（简化成同闪避）；连携技触发的主动选择；
  蕾米埃尔「整套入场技」的 3 次切人细节。这些不影响能否打死 boss，影响的是上限。
- **实测阈值（2026-11-01 战斗截图 1919×1079）**：普攻 0.982/0.966；特殊技 0.865/0.876；
  大招**可用 0.820 / 灰 0.602**。OneDragon 用 0.9 是因为它自己截 PNG 无损，这里源图有压缩，
  所以拆成 `ATTACK_THRESHOLD=0.85 / SKILL_THRESHOLD=0.78 / ULTIMATE_THRESHOLD=0.72`。
  另：OneDragon 的「禁用 X」图标模板在当前 UI 完全不命中（得分 ≈0），只能靠亮/灰模板区分。
- **周门控**：`weekly_flow:ZZZ_NOTORIOUS_HUNT=YYYY-Www`，键由 `weekly_flow_week_key()` 生成，
  **整体后移 4 小时**（游戏周一 04:00 刷新）——周一 01:00 仍算上一周，否则会把真正的新一周跳过。
  实测：周日 23:00→W44、周一 01:00→W44、周一 05:00→W45。
- **接线**：`runtime/zzz_notorious_hunt.py`（导航+领奖）、`runtime/zzz_battle_assist.py`（战斗）、
  `foreground_flow_runner` 的 `zzz_notorious_hunt` 分支 + `_BUILTIN_ACTIONS`；
  `flow_configs[.example].json` 新增流程 `ZZZ_NOTORIOUS_HUNT`（3 步：点进入游戏 → 等主界面 →
  恶名狩猎）；`task_batch_runner` 新增 `_WEEKLY_FLOW_BY_APP`/`_WEEKLY_RUNNERS`/`_append_weekly_report`，
  在**两个出口**（正常跑完 / 今日已完成）都调用，与 `_append_monthly_report` 并列。
- **打几次**：流程自己读「本周核心材料掉落次数 N/3」，`min(每周3次, 3-N)`；读不到就按 3 次打；
  读到已满则一次都不打、直接成功返回（并让上层写本周标记，避免每天白启动客户端）。
- **定位策略**：比例坐标点击 + **每步 OCR 校验**（`P_TRAINING_TAB/P_HUNT_ENTRY/P_GO/P_CONFIRM/
  P_NEXT/P_START/P_REWARD_ENTRY/P_CLAIM_ALL`，来自 1080×613 截图）；点完看不到预期文字就整步失败，
  绝不盲点。任何一步失败都 `_leave_to_world()` 退回大世界，避免把游戏留在菜单里。
- **回归**：`tests/suite_zzz_notorious_hunt_20261101.py`（ALL PASS）：周门控三个边界、
  次数解析四种写法、真实截图两帧识别分离、模型缺失降级、3/3 跳过零点击、读不到次数打 3 次、
  进战斗失败判失败并退菜单、dispatch/内建动作/批次调度接线、配置与资源存在。
- **未实机跑过（务必知道）**：8 个导航比例坐标和「W 两秒是否够到 boss」都还没在真机上验证
  （2026-11-01 游戏已关）。首次实跑看 `[恶名狩猎]` 日志的命中坐标与 `[自动战斗]` 的
  「帧/普攻/闪避/特殊技/终结技」统计：帧数高但普攻为 0 说明按钮识别没命中；闪避一直不触发
  说明闪光模型没吃到画面。跑偏时优先补模板、再改 `*_frac`。

## 商店采购禁盲点铁律（2026-11-08，异环 11-07 事故）

- **铁律 2：「看不到商品」的收口按"有没有买到过"分两段**（两处采购循环：
  `monthly_exchange._buy_items` / `zzz_monthly_shop.buy_shop_groups`）：
  买到一半后消失 = 买满隐藏，维持"已购买"口径；**一件都没买到就看不到 =
  布局变化/加载异常，判失败、不写月度标记**，取证截图交人工复核。旧口径
  （11-01"看不到=已买过"）在布局变化时会把没买硬说成买完，已废。
- **配置面**：异环质感骰子/三重钥匙删 `point_frac`、补 `ocr_text`、
  `item_scroll_search` 开翻页（翻页定位同样走模板/OCR，安全）；
  `purchase_verify.labels=["本月库存"]` 已接（它防"点了没买"，防不了
  "买错商品"——买错时邻卡库存也在减，唯一防线就是禁盲点）。
- **回归**：`tests/suite_shop_no_blind_buy_20261108.py`（禁盲点/正路径/OCR 兜底/
  收口语义/example 镜像）+ `suite_nte_monthly_20261101`（断言反转）、
  `suite_monthly_auto_schedule_20261101` / `suite_monthly_exchange_20261025` /
  `suite_zzz_monthly_shop_20261021` / `suite_monthly_scroll_find_20261102`
  （旧语义用例同步反转）。
- **遗留**：质感骰子/三重钥匙 11-07 起不在迷迭兑换首屏，翻页能找到哪屏算哪屏；
  首次实跑看 `[迷迭兑换]` 日志的命中方式（彩色模板/OCR），都找不到时按失败取证
  重新校准。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../../notes/incidents/07-operations.md)，此处只保留判据与接线。

## 月商店翻页与自塑尘脂：11-04 首跑三连翻车（补记）

- **滚轮必须逐格发，且要一次滚到底**（2026-11-04 四次取证实锤）：
  三月七 `module/automation/local_input.py::LocalInput.mouse_scroll` 是
  `for _ in range(count): pyautogui.scroll(-1, _pause=True)` —— **一次只发一格、
  每格带 pause**，日志「滚轮滚动 -12 次 / -40 次」就是这个循环。我们旧实现
  `pyautogui.scroll(-5)` 一次性发 delta=-600，Unity 网格逐帧吃 wheel 事件时
  被吞掉，表现正是「8 屏滚完商品卡一行没动」。现改 `SCROLL_STEP=-12` 且
  `_scroll_shop_list` 逐格发 12 个单格事件（间隔 0.08s）。
- **真正的翻页策略照抄 `tasks/daily/ember_exchange.py`**：它不做「每屏滚一点
  + 每屏 OCR」，`start()` 先在顶部整屏扫一遍，没命中的进 `unresolved_items`，
  然后 `_scroll_to_bottom_for_retry()` 把鼠标移到列表正中央
  `RETRY_SCROLL_CENTER_CROP=(955/1920,535/1080,10/1920,10/1080)`，
  `mouse_scroll(RETRY_SCROLL_COUNT=120,-1,False)` **一次性滚到底**，再补扫一次。
  清单商品就在列表最底下。本项目 `_scroll_find_item` 现加同样的「一次到底补扫」
  前置（`_scroll_list_to_edge` + `SCROLL_TO_BOTTOM_TICKS=120`），命中即返回，
  没命中才滚回顶部走原来的 8 屏逐格兜底。
- **「有效滚动」判据**：`_list_text_signature` 只收文字集合、**不带 y 分桶**
  （首版 `y//24` 分桶被卡片光效的 1~2px 抖动骗过，20:17 实跑 8 屏全判
  「文字变化」→ `effective=8`、一次都没切拖动），用 `_signatures_differ`
  的 12% Jaccard 容忍单帧 OCR 抖动；签名不可用才退回旧的像素差判据。
  滚轮连续两次没滚自动切 `_drag_shop_scrollbar` 拖右缘滚动条，两种都无效
  才标 `scroll_verified_dead=1`。真机分支只在签名可用时启用，回归子进程
  统一关掉，绝不动测试机鼠标。
- **自塑尘脂失败取证必须赶在 ESC 之前**：`fail()` 以前先 `_leave_to_main` 再返回，
  上层统一取证拍到的永远是主界面（11-03 / 11-04 证据图只有「观景车厢 / 信使 /
  Enter」8 项），量不到背包网格。现在先 `_capture_bag_evidence` 存
  `HSR_MONTHLY_自塑尘脂_失败前画面*.jpg`（原图 + OCR 标注，只存图不写
  `flow_failures`，避免和 dispatch 层取证重复计数）。
- **四个 `point_frac` 现状（别再凭缩略图推算）**：`craft_button_point_frac=
  [0.574,0.806]` 用 1920x1080 参考图 + `崩铁-自塑尘脂-已达上限.png` 模板自匹配
  核对为 (1102,870)=(0.574,0.8056)，吻合不动；`tab / item / source` 三个是按
  1091x613 缩略图推的，真机 (1353,61) / (769,207) 都没点中 —— 按 B 后 OCR 从
  8 项变 32 项说明背包确实开了，但「贵重物」页签是纯图标、OCR 找不到文字。
  现加 `item_grid_frac` 网格扫描：写死坐标失败后逐格点选，每格用
  「自塑尘脂 + 获得途径」复核详情，命中就把实际比例打进日志，下次把日志里的
  比例填回 `item_point_frac` 即可。两份 `flow_configs` 已同步。
- 回归：`tests/suite_login_agreement_scroll_20261104.py` [3]~[11]（含逐格滚动
  12 次单格事件、签名抖动容忍、一次到底补扫命中）；旧
  `suite_monthly_scroll_find_20261102.py` / `suite_hsr_resin_craft_20261101.py` /
  `suite_monthly_shop_observability_20261104.py` 全部 ALL PASS。
- **改完必须重启 GUI**：11-04 早批跑的是改代码前的 GUI 进程，日志里仍出现
  「按已购买处理」的旧口径；Python/QML 不热加载，重启前所有修复都不生效。

## 三月七小助手已有成熟实现：自塑尘脂 + 余烬兑换（2026-11-04 取证）

**结论：自塑尘脂与专票/通票本月已由三月七完成；「命运的足迹」是开关关着（源码有实现、上限 2 个，不是不支持），本项目清单仍要自己买到。它的「翻页」实现是本项目修滚轮的关键参考。**

- 源码：`github.com/moesnow/March7thAssistant` → `tasks/daily/synthesis.py`
  `Synthesis.self_molding_resin()`（47-84 行）。安装目录
  `<DownRoot>\March7thAssistant_v2.2.0.3_full` 是打包版（无 `.py`），但有
  `assets/images/**` 全套模板、`config.yaml`、逐日与逐次运行日志。GPL-3.0 本地自用，
  与之前复制 OneDragon 模板同一口径。
- 本机配置（`config.yaml` 204-211）：`asset_self_molding_resin_enable: true`，
  timestamp `1793503852` = **2026-11-01 11:30:52 合成成功**；
  `asset_ember_special_pass / regular_pass_enable: true`，timestamp =
  11-01 11:31:13 / 11:31:24 **购买成功**；「命运的足迹」本地特意关掉。
  11-04 20:14 运行日志四项都报「自动…尚未刷新」＝本月已完成，不是没做。
- **自塑尘脂路径与本项目背包路径完全不同**（11-01 日志 1252-1306 行，1920x1080）：
  ESC → 手机菜单 → 点「合成」(1601,489) → 消耗品合成页 → 点「材料合成」页签 (911,66)
  → 点「筛选」(124,988) → OCR 点「遗器培养材料」(568,452) → 确认 (1167,809)
  → 在 `crop(75,103,421,331)` 里点 `share/synthesis/resin.png`（备 `resin2.png`）命中 (159,182)
  → 右侧 `crop(1088,125,193,61)` 确认「自塑尘脂」→ `crop(1087,848,200,44)` 判「已达上限」
  → 点 `plus.png` (1562,870) → 点 `zh_CN/synthesis/synthesis_button.png` (1183,984)
  → 确认 (1167,700) → `click_close.png` 关闭 → 存时间戳。
  **先筛选「遗器培养材料」后自塑尘脂固定在第一格**，不需要背包、不需要「贵重物」
  页签，也不需要任何 `point_frac` 猜测；「已达上限」那块 crop 与本项目
  `崩铁-自塑尘脂-已达上限.png` 的 y=848~894 完全对齐，是同一条红条。
- **余烬兑换也由它做**（11-01 日志 1310-1400 行）：商店 (1322,408)
  → 兑换商店 (166,382) → 「余烬兑换」页签 (664,130)（用 `RGB(224,224,225)` 占比
  0.7467 / 阈值 0.7 判选中态）→ OCR 读「星轨专票 / 星轨通票 可兑换：5/5」
  → 点商品 (434,377) → `share/ember_exchange/plus.png` 连点 4 次 (1374,632)
  **一次买满 5 个** → 确认 (1167,740) → 关闭 (961,790)。
- **「命运的足迹」是开关，不是没实现**：`tasks/daily/ember_exchange.py` 的
  `ITEMS` 里第三项就是
  `EmberExchangeItem("命运的足迹", "asset_ember_tracks_of_destiny_enable", ..., 2)`，
  与专票/通票共用 `_purchase_item` / `_find_purchasable_item` / `plus` 加号流程，
  只是本机 `config.yaml` 把该 `enable` 设成 `false`、timestamp=0。
  11-04 20:14 日志直写「每月自动购买「命运的足迹」未开启」。
  所以本月它**确实没买**，我们清单里的 ×2 要么自己买、要么把开关打开。
- **三月七的「翻页」＝下滚补扫**（`ember_exchange.py`）：
  `RETRY_SCROLL_CENTER_CROP=(955/1920,535/1080,10/1920,10/1080)`、
  `RETRY_SCROLL_COUNT=120`，`_scroll_to_bottom_for_retry()` 先
  `auto.click_element(..., "crop", action="move")` 把鼠标移到列表中心，等 1s，
  再 `auto.mouse_scroll(120,-1,False)` 一次滚到底，`start()` 对
  `unresolved_items` 在底部补扫一遍（`accept_sold_out=True` 还能认「已售罄」）。
  11-01 那次商品在顶部第一屏所以没触发，但代码路径一直在。
- **对 11-04 事故的正确归因（更正上一版错误结论）**：证据图里看不到
  5/5、2/2 不是「卡片到上限消失」，是**列表没滚到底、商品压在最底下**（
  20:40 实锤）。根因链：① `pyautogui.scroll(-5)` 一次性大 delta 被游戏吞掉；
  ② 逐屏 12 格 × 8 屏的策略根本到不了底部，中间每屏还夹 6~8s OCR；
  ③ 首版文字签名带 `y//24` 分桶，卡片光效抖动让 8 屏全判「文字变化」，
  `effective=8` → 严格语义被绕过，最后又「按已购买处理」。
  上一版写的「已买完/整卡消失」是凭一屏 OCR 硬推的，作废。
- 可复用模板（本地路径，1920x1080 基准）：`share/menu/synthesis.png`、
  `share/synthesis/{filter,enter_material,resin,resin2,plus}.png`、
  `zh_CN/synthesis/synthesis_button.png`、`zh_CN/base/{confirm,click_close}.png`、
  `screen/synthesis/{consumables,material}.png`、`share/ember_exchange/plus.png`。

## 崩铁每月事项交接给三月七（2026-11-04 定案）

- **决定**：自塑尘脂 + 余烬兑换（专票/通票/命运的足迹）整体交给三月七，
  本项目 `HSR_MONTHLY` 停用，不再重复实现、不再抢游戏窗口。
- **三月七侧**：`<DownRoot>\March7thAssistant_v2.2.0.3_full\config.yaml` 把
  `asset_ember_tracks_of_destiny_enable` 从 `false` 改 `true`；
  `asset_ember_tracks_of_destiny_timestamp` 保持 `0`，这样
  `Date.is_next_month_x_am(0, refresh_hour)` 判为已跨月，下次 `main` 运行
  时「命运的足迹」进 `pending_items`，按 `exchange_limit=2` 一次买满。
  其余三个开关（自塑尘脂 / 专票 / 通票）本来就是 `true`，且 11-01 的
  timestamp 已写，本月不会重复买。
- **本项目侧**：`flow_configs(.example).json` 的 `HSR_MONTHLY.enabled=false`
  （步骤定义保留，随时可改回）。**不能只改配置**：`run_flow` 对 disabled
  返回「流程已禁用」，`_append_monthly_report` 会把它当失败写一行 ❌，
  而且不写月度标记 → 收尾补漏每批次重试。所以
  `task_batch_runner._run_pending_monthly_flow` 新增前置检查：
  读到 `enabled=false` 就打一行 info 并返回 `None`，不启动客户端、不报错。
  其它 `ZZZ_MONTHLY / GENSHIN_MONTHLY / NTE_MONTHLY` 不受影响。
- **注意**：改的是本机外部程序的配置（不在本仓库版本控制内）；换机器或
  重装三月七要重新确认这四个开关。`m7a.exe --status` 可查运行状态，
  运行任务会弹 UAC 并接管游戏窗口，别在无人值守时静默触发。
- 回归：`tests/suite_hsr_monthly_handoff_20261104.py`（开关/两份配置/
  禁用安静跳过/未禁用仍触发，4 组 ALL PASS）。

## 异环「获得物品」浮层：不点不散，会伪造「本月已买完」 (2026-11-05)

- **现在的处理**：`_dismiss_reward_popup` 在每次买成功后 OCR 检测浮层文字，
  有就点右下空白 `(0.92, 0.93)`（浮层是居中卡片，右下避开左侧导航/顶部页签/
  商品卡），复查最多 3 次；三态返回 `None`=本来没有、`True`=已关闭、
  `False`=关不掉。关不掉时 `_buy_once` 返回新码 `REWARD_POPUP_STUCK`，
  `monthly_exchange._buy_items` 和 `zzz_monthly_shop._buy_items` 都把它判成
  失败（**不在** `ALREADY_BOUGHT_REASONS`），于是不会写月度标记，下批会重试。
- **误写标记要手工清**：`_run_monthly_flow` 只看 `run_flow` 的 bool，一旦误判
  成功就写死本月标记，代码修好也不会自动补买。11-05 已把
  `monthly_flow:NTE_MONTHLY` 的值备份到
  `data/artifacts/monthly_flow_nte_marker_backup_20261105.json` 后清成空串。
  **以后遇到「买了但数量不足却报 ✅」先查这个键**，别只改代码。
- **买完不关**：`NTE_MONTHLY.close_process_on_finish` 原为 `false`，20:17 启动的
  启动器窗口挂到 20:44。现改 `true`；同时 `run_flow` 的 finally 增加
  `reused_window` 保护 —— 流程接管用户已经开着的游戏时只保留、不误杀
  （`skip_steps_if_process` 正是这种场景），确实要连复用窗口一起关就显式配
  `close_reused_window: true`。`_leave_to_main_world` 的 ESC 现在走扫描码按键
  （见 04-game-flows 绝区零段），浮层关掉后能正常逐层退回主世界。
- 回归：`tests/suite_nte_reward_popup_20261105.py`（浮层三态 / 失败码 /
  两个购买循环 / 收尾配置 / 备份取证）。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../../notes/incidents/07-operations.md)，此处只保留判据与接线。

> AI生成
