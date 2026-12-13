# 绝区零（ZZZ） — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

### 绝区零双链路 + 主界面检测 (重要, 2026-10-21)

**两条链路互不相干，别混**：
- **链路 A（每月一次）**：`ZzzMonthlyFlow` **已删除独立任务**（2026-11-01），现在由每日一条龙在绝区零日常跑完后自动触发 `_run_pending_monthly_flow` → `run_zzz_monthly_background` → `run_flow("ZZZ_MONTHLY")`（flow_configs.json）。exe 走 `exe_from_app: "ZenlessZoneZero"` 从 app_config 取游戏本体。
- **链路 B（每日一条龙）**：`execute_task("ZenlessZoneZero")` 按 DB 保存的启动方案拉脚本——2026-11-07 起本机保存的是 `OneDragonDirect`（`OneDragon-Launcher.exe -o -c`，直拉 OneDragon 原生 CLI 一条龙），不再经过 ScriptChainer 中间壳；ScriptChainer 选项仍保留，GUI 可一键切回（旧壳的 1200s 硬超时坑见下）。进主界面由 OneDragon 自己的「进入游戏序章」节点完成；本项目只监控 `<DownRoot>\ZZZ\ZenlessZoneZero-OneDragon\.log\log.txt` 并用 `services/zzz_daily_parser.py` 出卡片。**OneDragonBat 已于 2026-12-12 退役**（模板删除；老配置里 launcher 为空的项由 `settings.manager` 加载时剔除，填过 bat 路径的保留）。

**「点击进入游戏」≠ 进入主界面**：ZZZ_MONTHLY 第一步（OCR 点"点击进入游戏"）只过客户端登录界面，之后还要 loading（OneDragon 的状态文本：加载配置数据中/版本校对中/登录游戏服务器中/登录成功，最长各有时限）。2026-10-21 已在第一步后加第二步「等待进入主界面」：`wait_template` 等大世界特征——模板 `assets/templates\绝区零-主界面-电台.png`（52x52 右侧电台图标，**复制自 OneDragon `assets/template/normal_world/map/raw.png`，GPL-3.0 本地自用**）+ OCR 兜底「星期」（OneDragon 同画面文字特征，pc_rect 201,38-270,86）；**2026-11-03 改为快速失败**：单轮 timeout 100s、`on_fail: retry_prev`、最多回退 1 次（进入阶段整体约 4~5 分钟，不再 600s×3 傻等 40 分钟）。

**直连链路本体清理（2026-11-08）**：直连模式的进程链是 GUI → `OneDragon-Launcher.exe`（引导器，拉起链路后 ~50 秒自退）→ 安装目录自带 `.venv\scripts\pythonw.exe`（链路本体，跑 1~2 小时）。任务收尾的脚本快照 PID / 快照名都指向引导器——杀它等于空枪；顶层 `script_process_name`（pythonw.exe）会被快照名覆盖，是死配置；`pythonw.exe` 又在 `WRAPPER_PROCESS_NAMES` 里禁止裸名杀。11-08 09:21 实证：用户退 GUI 后链路"复活"自己跑完整条龙，把游戏留在功能菜单（#219/#220 的机制根源）。修法：`games/zzz.py` default_app 配 `cleanup_cmd_patterns`（`{"name": "pythonw.exe", "cmdline": "ZenlessZoneZero-OneDragon"}`，cmdline 走 `re.search`，特征串取安装目录名——解释器绝对路径必含它，与异环 ok-nte / 鸣潮 ok-ww / 终末地 ok-ef 同款机制），5 个杀点自动全覆盖：启动前清理 / 用户停止 / 监控超时 / 游戏退出收尾 / 脚本报错止损（补刀循环不受 `include_script` 门控）。**换机注意**：特征串依赖 script_tool_installer 按 repo 名装目录（`ZenlessZoneZero-OneDragon`），自定目录名装的话要同步改特征串；pythonw 实际命令行含不含该串以首次实跑日志为准。回归 `tests/suite_zzz_chain_cleanup_20261108.py`。

**周一迷失之地必挂的旧案（2026-10-12 ~ 11-02 四连，已随壳退役）**：链路 A 走 ScriptChainer 壳的时代，`config/script_chain/1.yml` 配 `run_timeout_seconds: 1200` + `kill_game_after_done: true`——整条链 20 分钟硬超时。周中迷失之地判「完成通关次数」0.02 秒跳过（OneDragon 自记账 `bounty_commission_complete`，跨周 `reset_for_weekly()` 清零），链路 ~10 分钟正常结束；**每周一 04:00 周重置后迷失之地真打**（extra_task=完成悬赏委托要刷满 8000 分，官方注释自认「耗时较长」），排在链路最后、前面 11 个日常应用已花 17-19 分钟 → 1200 秒一到壳强关游戏，OneDragon 截图时窗口没了抛 `RuntimeError('游戏窗口未就绪')`（pc_controller_base.py:172），迷失之地/层间移动/邦布商店/执行应用组全记「异常」，链路走不到「全部结束」。三个周一的游戏进程存活时间 19分45秒/19分50秒/19分48秒，精确卡在超时线上。**经验**：见到「游戏进程正常退出 + 运行时间精确等于某整数分钟 + 只在周 X 失败」，先查外部壳/定时器，别当游戏崩溃排查。直连后该杀手已不存在；项目侧 `monitor: 3600` 超时会强杀游戏+脚本（include_game=True），周一若再失败看日志「游戏监控超时」字样，预算不够再议调大（11-08 定案先不动）。

**点击无反应（2026-11-03 实盘）**：ZZZ 标题页「点击进入游戏」(961,887) 连续 4 次点击无效，40 分钟画面没变，失败截图见 `data/artifacts/flow_failures/20261103_094242_ZZZ_MONTHLY_等待进入主界面.jpg`。对照 ok-script/OneDragon：它们对游戏统一用**后台 PostMessage**（WM_MOUSEMOVE + LBUTTONDOWN/UP，且先把光标移到目标再恢复），本项目原来只走 pyautogui 前台点击——游戏窗口被其他窗口盖住时，点击会落到覆盖窗口上。已加两个 step 级开关：`background_click`（基线点击方式）与 `click_fallback`（同一步确认失败后自动换另一种点击方式）；「点击进入游戏」配 `confirm_type: disappear`（10s 内文字不消失即判点击失败），点击前还会抬起 Alt/Ctrl/Shift/Win 防止修饰键卡住导致游戏吞点击。

**踩坑记录**：项目匹配器是 `cv2.matchTemplate` TM_CCOEFF_NORMED 灰度单尺度取全局最大值，**不支持 mask**——直接套 OneDragon 带背景的 raw.png 即可（图标图案对比强烈，1080p 自匹配 1.0），但阈值别高于 0.8；match_scales 已补 1.5/0.67 覆盖 2K/低分辨率渲染。验证脚本：`artifacts/test_zzz_monthly_main_screen_20261021.py`（配置静态）、`artifacts/test_zzz_main_screen_match_20261021.py`（合成图多尺度匹配 + 导入链）。主界面检测失败时 `record_failure` 会自动截图+OCR 快照落库，先看 `tools/flow_failure_report.py` 聚合再改。

### 后勤商店采购（2026-10-21 接入；2026-11-01 清单定稿）

大世界之后链路（2026-11-09 拍板纠错）：**按数字 1 左边的「·」/`~` 键（VK_OEM_3=0xC0）打开手机 → 手机菜单里点「后勤商店」→ 等「哨站后勤」页签出现 → `zzz_shop_buy` 采购 → 按 ESC 回主世界**。清单在 flow_configs.json 的 `shop_groups`，交互在 `runtime/zzz_monthly_shop.py`。

- **「丽都菜单」≠「丽都城募」（11-09 事故根因）**：前者是手机/快捷菜单（粉色「后勤商店 / 攻略」卡片，`绝区零-后勤商店入口.png` 模板就裁自这一页），后者是 NEW ERIDU CITY FUND 活动页。11-08 把两者混为一谈，加了「点击丽都城募」中间层；11-09 22:28 实跑取证停在活动页、步骤「点击后勤商店」4 轮全未匹配。ESC 功能菜单里同样没有后勤商店入口，整条旧链路作废。
- **按键与防假成功**：`press_key` 的 `key=oem3` 依赖 `foreground_flow_runner._SCANCODE_VK_ALIASES`（Unity 只认扫描码 `keybd_event`）。手机是 toggle 菜单，配置必须 `max_attempts=1`——重按会把刚打开的手机又关掉；配 `verify_texts=["后勤商店"]` 要求按下后 OCR 见到入口文字才算成功，没见就诚实失败、下次重试，绝不盲点。

- **2026-11-01 定稿清单**：哨站后勤 **音擎残芯×6 + 原装母带×2 + 日常业绩×10**；
  协会物资 **调律校音器×1 + 「仓鼠笼」访问器×1 + 日常业绩×10**。两个页签的日常业绩是独立售卖
  （哨站用调查员记录、协会用邦布券），各买满限购 10 个。邦布券不再换，别按旧清单加回来。
- **交互模型**：点商品图标 → 弹「兑换确认」→ 点「确认」；弹窗默认 ×1，买 N 个 = N 轮循环，**不操作数量控件**。已达上限点商品不出弹窗 → 跳过剩余次数且不计失败；确认后弹窗不关 → 该商品记失败。
- **确认按钮铁律（2026-11-06 实机，2026-11-07 回填正式代码）**：弹窗**标题**就叫「兑换确认」@y≈316，真正的按钮在弹窗**底部** @y≈763（1080p）；异环标题「购买」@y≈280、按钮 @y≈797，暖暖底部「确认」0.751 窗高。按「确认」找会先命中标题，点上去库存一点没扣却像"点了确认"——11-06 探针前两次就是这种假成功。正式 `_buy_once` 现在：①模板命中也必须过底部 y 闸（否则判定命中标题区、不点击）；②模板失配/命中标题区一律转 OCR 兜底，OCR **只扫窗口下部**（`ui_coords.CONFIRM_MIN_Y_RATIO = 700/1080`，`region` 从下界起，标题根本进不来），词表「确认/购买/确定」+ conf≥0.4，center 减窗口原点换算回局部坐标；③OCR 兜底路径**不能**用模板 `_wait_gone`（模板本就失配会恒真，等于开了新的假成功通道），改用 `_wait_confirm_button_gone` 复核原位置附近的按钮是否真的消失。比例按窗高换算，换 4K / 开 DSR 都不失效；`rect` 取不到（最小化/测试桩）时放行，不凭空拦掉购买。`step.confirm_min_y_ratio` 可覆盖下界比例。
- **购买证据双写（2026-11-07）**：`step.purchase_verify.labels` 配页面上的限购/库存标签词（绝区零「月剩余」、异环「本月库存」、暖暖「本月限购」）。`_buy_once` 在点商品**前**、关掉获得物品浮层**后**各扫一次整窗 OCR，把命中标签的所有数字收成排序签名；**两次都读到且完全相同 → `PURCHASE_UNVERIFIED`，判失败、不写月度标记**；任一次读不到（弹窗遮罩 / 别的游戏没这个标签 / OCR 异常）就保守放行，不误伤。ZZZ_MONTHLY / ZZZ_LOGISTICS_MONTHLY / NTE_MONTHLY 已配，崩铁/原神没有实机词表证据，先不配。回归 `tests/suite_confirm_button_guard_20261107.py`。
- **「看不到商品」按"有没有买到过"分两段收口（2026-11-08 改，异环 11-07 事故）**：买到一半后
  消失 = 买满隐藏，维持"已买过"口径走 `ALREADY_BOUGHT_REASONS`；**一件都没买到就看不到 =
  布局变化/加载异常，判失败、不写月度标记**（旧口径 11-01「看不到=已买过」在 11-07 把异环
  三重钥匙 0 次命中写成「3/20 按已购买处理」，已废）。「清单 N 项全部未出现」WARNING 现在
  只覆盖"每件都买到过、之后整张清单全部消失"。真失败：「配置错（模板缺失且无 OCR）」
  「一件没买到且模板/OCR 均未命中」「确认后弹窗不关」「购买证据未变（疑似假成功）」
  「获得物品浮层关不掉」「用户停止」。
- **买完必须退回主世界（定案「记得返回」）**：step 配 `exit_marker_template`（`绝区零-主界面-电台.png`）后，
  `_leave_shop_to_main` 先看主世界特征再按 ESC（最多 3 次），不会把游戏停在商店页。**没配就不退出**，
  测试里的自构造 step 靠这个避免触发真实按键。
- **音擎残芯 ≠ 音擎能源模块**：前者是拼图状「残芯」（500 币 / 限购 6），后者是 EXP 卡。2026-10-21 的悬案已结，
  模板 `绝区零-商店-音擎残芯.png` 在协会物资页最高分 0.608，不会串。

### 绝区零游戏内按键/开菜单（2026-11-07 补全：···按钮与 F2 都不吃瞬时事件）

- **模板点右下 ··· 按钮开不出主菜单**。11-07 12:09 ZZZ_LOGISTICS_MONTHLY 步骤3
  「打开功能菜单」模板命中 (1777,967) 并点击（按住 0.06s），`confirm_type:none`
  无验证默认成功——主菜单根本没开出来，步骤4 在主世界空找「后勤商店」4 轮失败
  （#209）。···点击是 10-21 设计时写下的路径，后勤链路 11-06 拆分前从没实机跑过，
  这是第一次执行就翻车。**开主菜单的唯一实机验证路径是扫描码 ESC**（11-05）。
- **pyautogui 的 F2 也被吞**。11-07 12:15 恶名狩猎 `_press_key` 用 `pyautogui.press`
  按了三次 F2，快捷手册页签一次都没出现（#210）——11-05 只修了 monthly_exchange
  的 ESC，漏了这个文件。
- **修法**：runner 新增通用 `press_key` action（`press_key_scancode` 扫描码按键，
  可选 `verify_texts`：按下后等 OCR 见到任一页面特征才算成功、没见重按，最多
  `max_attempts` 轮）；ZZZ_LOGISTICS 步骤3 改
  `{"action":"press_key","key":"esc","presses":1}`；`zzz_notorious_hunt` 的
  `_press_key`/`_hold_key` 全部换扫描码（战斗 W/闪避/切人同是游戏内按键）。
  **教训：绝区零（Unity）游戏内一律扫描码按键；任何「点了但没验证」的开面板步骤
  都会把失败推迟到下一步才暴露，关键导航步骤要么带确认要么 verify_texts。**
- 回归：`tests/suite_zzz_menu_key_20261107.py`（press_key 透传/验证重按/耗尽失败、
  恶名狩猎扫描码、两份配置步骤3、_BUILTIN_ACTIONS 注册）；
  `suite_zzz_monthly_main_screen_20261021.py` 步骤3 断言同步。

### 绝区零 ZZZ_MONTHLY 商城入口（2026-11-05 实机逐项验证）

- **键盘必须用带扫描码的真实按键**。11-05 提权单步实测（双方管理员、
  UIPI 无阻碍、前台窗口确认为游戏、1920x1080）：
  `pyautogui.press("escape")` / `keyDown+keyUp` / `press("f3")` **全部无效**，
  主菜单根本打不开 → `_open_exchange_page` 按 3 次 ESC 全是白按，最后报
  「未找到主菜单「商城」入口」。只有
  `win32api.keybd_event(vk, win32api.MapVirtualKey(vk, 0), 0, 0)` 按住
  `ESC_HOLD_SEC=0.15` 再发 `KEYEVENTF_KEYUP` 才被 Unity 接收：
  vk=114(F3) 开出城募页、vk=27(ESC) 一次退回主世界、再一次开出主菜单。
  `monthly_exchange._press_escape` 已统一改掉（崩铁/异环的 ESC 退出同受益），
  `finally` 保证异常时也松开键。**别再退回 `pyautogui.press`。**
- **商城入口是纯图标，不是文字**。主菜单底部一排图标里商城是「24 HOUR」
  艺术字，OCR 把图标认成 `24` / `HOUR`，中文「商城」标签太小常漏识别；
  旧模板 `绝区零-商城入口.png`（54x75 白色 24HOUR）在动态背景下也可能失配。
  因此 `_find_shop_entry` 改为 **模板 → OCR 文字 → `shop_entry_point_frac`
  固定比例坐标** 三级；`_frac_point` 与其它判据同属窗口局部坐标系。
  **固定坐标只在 `attempt > 1`（按过至少一次 ESC、确认已进主菜单）时启用**，
  否则第一轮还在主世界就瞎点。
- **实机路径**（1920x1080，按住点击 0.08s）：
  主世界 → 扫描码 ESC ×2 → 主菜单 → 点 24HOUR 图标 → 商城
  （热销推荐/礼包商店/珍藏兑换/信源清单/底片选购）→ 点「信源清单」**(183, 573)**
  → 信号残响页（信号残响 / 月剩余×1）。
  **2026-11-06 更正**：11-05 记的命中点 (1376,970) 偏右 28px，实际点到
  「丽都城募」；11-06 实机完整买到加密母带×3 + 原装母带×5 的点是 **(1348,950)**。
  两份 `flow_configs` 已改为 `[0.7021, 0.8796]`，游戏改版布局变了要重新量。
- 回归：`tests/suite_zzz_shop_entry_20261105.py`（扫描码按键/优先级/
  attempt 门控/两份配置同步）。

## 历史复盘

### ZZZ 场景登记表：后台月/周任务的状态校正（2026-11-08，#219/#220 事故驱动）

`runtime/zzz_scene.py`（builtin action `zzz_enter_main`）——后勤商店月商店与恶名狩猎
周常的第一步，把画面从**任意状态**拉回大世界，参照白荆 `recover_scene` 模式：

- **动机（11-08 事故链）**：OneDragon 异常复活后自己跑完一条龙并把游戏留在功能菜单，
  两条后台流程的「点击进入游戏→等待主界面」进入段假设冷启动登录态全面失效（步骤 1
  OCR 误点、步骤 2 干等 4 分钟回退、功能菜单里 70s 找不到「后勤商店」入口——它根本
  不在这页，OCR 把活动横幅误当入口点掉）；月商店失败 `close_process_on_finish` 杀
  游戏、69ms 后周常又冷启动。
- **登记表语义（对齐白荆）**：每轮单次整窗 OCR 共享给所有判定 → 终态检查（大世界 =
  电台模板 /「星期」OCR 任一）→ 按序认领派发 → unknown 连续 2 轮截图+当帧文字落
  flow_failures 失败，**绝不盲点**。规则：月卡/补给弹窗（今日到账/惊喜补给/月卡剩余
  → 点命中词关掉，11-07 dismiss 实机同款）→ 功能菜单（底部功能栏词 ≥2 → 扫描码
  ESC，11-05 实机）→ 丽都城募活动页（返回图标/ESC）→ 好友页（ESC）→ 登录页（点
  「点击进入游戏」）→ 商店页残留（哨站后勤页签 → ESC 退出）。月卡词与功能菜单词无交集
  （「等级提升」式教训）。
- **链路修正（2026-11-09 更正，原 11-08「补点击丽都城募」结论作废）**：后勤商店
  入口不在 ESC 功能菜单、也不在丽都城募活动页，而在大世界按「·」打开的手机菜单里。
  配置已删「点击丽都城募」整步，第 2 步改 `press_key key=oem3` 带
  `verify_texts=["后勤商店"]`，流程 6 步 → 5 步。场景登记表仍保留「功能菜单 → ESC
  退回大世界」规则（那是校正任意残留态，不是找商店入口），两条不冲突。
- **丽都城募活动页登记（2026-11-09 22:28 取证帧）**：旧链路失败后画面停在
  NEW ERIDU CITY FUND 活动页（顶部页签 选择奖励/兑换商店/等级回馈/成长任务/城募赠礼，
  词表任 2 即认领；与功能菜单词表无交集防串扰——「丽都城募」一词活动页 OCR 里不出现，
  页签是「城募赠礼」）。定案：点返回图标即可返回（ESC 也行）。登记表规则 2.5
  点左上红色返回箭头（窗口宽/高各 12% 区的中心，图标无文字 OCR 认不出只能按位置点），
  点完 OCR 复核页签词消失才算退出；图标点不掉按 ESC 兜底；两者都失败落证据返回。
  `_wait_loading_scene` 的可认领场景也补了活动页（logo 过场后直接落活动页时不再空等
  90s cap）。回归 `tests/suite_zzz_cityfund_exit_20261109.py` 15 项。
- **好友页登记（2026-12-01 09:08:59 取证，flow_failures #575/#576/#577）**：后勤商店
  步骤 3 模板误命中好友入口（历史成功坐标 (1360,597)，这次 (1629,770)），步骤配
  `confirm_type=none` 没拦住，点完停在手机「我的好友」页；步骤 4 等「哨站后勤」页签
  空等 6 分钟超时，紧接着邦布币流程进来仍在同页、场景校正 2 轮 unknown 直接失败。
  词表 `FRIEND_MARKERS`（我的好友/添加好友/寻找好友/好友数量/黑名单）任 2 词认领；
  12-01 拍板这页 ESC 就退出：只按扫描码 ESC、不点任何坐标，按完 OCR 复核页签词
  消失才算数，两次不退落证据失败。回归 `tests/suite_zzz_friend_scene_20261201.py` 17 项。
  **12-02 更正退到哪**：ESC 只是「在手机内部后退」→ 回到**手机菜单**，不是大世界
  （好友列表本身在手机里），所以手机菜单必须一起登记，见下条。
- **手机菜单登记（2026-12-02 00:32:22 取证，flow_failures #596/#597）**：后勤商店
  步骤 3 失败时手机是开着的，邦布币流程的场景校正**没有这页的规则**，连续 2 轮
  unknown 就失败，还把手机开着扔给下一个流程（那张 App 宫格实拍截图即此现场）。
  新增 `PHONE_MARKERS`（音像店/改装店/情报板/个人主页/合作者）≥2 词认领，退出再按
  一次 ·/`（VK_OEM_3 扫描码，手机是 toggle——步骤 2 的实锤记录写着「重按会把刚打开的
  手机又关掉」），按完 OCR 复核 App 名消失才算关掉。「ANGELS OF DELUSION /
  FREQUENT / COMMUNITY」是手机皮肤与分区文案，换皮肤会变，**不作判据**；「旅程」也
  剔出词表——ESC 功能菜单的活动卡名「返天空的旅程」会子串撞词（12 帧 onnxocr v6
  互斥矩阵里唯一一次跨页碰撞）。规则排在好友页之后（更具体的页先认领）。
- **后勤商店入口误点兜底（2026-12-01 #575 → 12-02 #594/#595 两道闸 + 重裁模板）**：
  旧模板 `绝区零-后勤商店入口.png`（220×165，横跨「后勤商店 + 攻略」两张粉卡）在
  手机菜单里唯一 >0.80 的峰是 (1629,770)=**0.808**，正好压在「好友 + 个人主页」那
  两张卡上（历史成功坐标 (1360,597)）；步骤原本 `confirm_type=none`，点进「我的好友」
  页也算成功。12-01 先加 `template_require_texts: ["后勤商店"]`（模板命中还必须 OCR
  见到该词，否则丢弃命中转 OCR）+ `confirm_type: template_match`（确认模板
  `绝区零-商店-哨站后勤页签.png`，`confirm_timeout_sec: 20`）。
  **12-02 00:17 证明页面级校验不够**：同一帧模板又打在 (1629,770)，OCR 同时在正确
  卡片上读到「后勤商店」(1301,623) conf 1.00——页面是对的、控件是错的，`require_texts`
  照样放行，只是这次 20s 内确认失败、不再空等 6 分钟（4 次尝试后 #594 诚实失败，
  月度标记没写、没有假成功）。当天 00:30 再跑一次仍是 #595 同一现场——**GUI 进程
  00:15 起就没重启，改的 runner 代码没被重载**（flow_configs 每次跑重读、代码不是），
  验证改动必须先重启 GUI。
  两处根治：① 新增 `template_require_near: 0.16`——特征文字命中点必须落在模板命中点
  ±0.16×窗高（1080p≈173px）内，正确时相距 59px、误命中 328px，超容差即丢弃模板、
  改点 OCR 找到的卡片文字（`foreground_flow_runner._template_hit_corroborated`；
  不配 near 时保持旧的页面级语义，WorkBuddy 的页标题特征离按钮很远，不能被几何闸误伤）；
  ② 用 12-02 实拍的手机菜单帧重裁模板为 **120×100 单卡**（1242,548~1362,648），
  刻意**避开卡面上的「NEW!」角标**（那是点进去就会消失的临时元素，裁进去模板每月就废）
  ——新模板在手机菜单帧 0.970/1.000 @ (1301,597)，好友页/后勤商店页/协会物资页/信号
  残响页/兑换弹窗/邦布币页/ESC功能菜单/大世界/按ESC后/加载页 10 帧最高只有 0.570。
  残留状态另由场景表规则 2.6（好友页 ESC）+ 2.7（手机菜单按 ·/`）收口。
  回归 `tests/suite_zzz_shop_entry_gate_20261202.py`（8 组：几何门控四态 + 双份配置
  接线 + 模板像素矩阵 + 手机菜单状态机与词表矩阵）。
- **进程接力**：LOGISTICS `close_process_on_finish/fail=false`（游戏留给紧随其后的
  周常）+ `reuse_existing_window=true`（进程在跑就接管，不再冷启动）；NOTORIOUS
  `close_process_on_finish=true`（ZZZ 槽最后一个任务，跑完关）。月→周不再杀进程。
- 回归：`tests/suite_zzz_scene_gate_20261108.py`（判定矩阵/全链状态机/大世界秒过/
  商店残留/unknown 落证据/两份配置镜像 6 组）+ 7 个旧套件断言同步反转
  （click_hold/enter_popup_dismiss/menu_key/monthly_main_screen/monthly_exchange/
  monthly_split/notorious_hunt）。
- **商品模板裁法**：裁「商品名条 + 图标 + ×N 角标」整卡（240×260），比只裁图标稳——名字唯一、
  上限后卡面变灰也不影响其它商品匹配。真实截图反向验证：确认按钮在无弹窗商店界面仅 0.614（阈值 0.8 不误点）。
- 回归：`artifacts/test_zzz_monthly_shop_20261021.py`（monkeypatch 界面状态机 24 项：正常/OCR 兜底/上限/确认卡住/OCR 也未命中/停止，点击次数精确断言）、`artifacts/test_zzz_shop_templates_20261021.py`（真实截图 12 项）、`artifacts/test_zzz_shop_ocr_fallback_20261021.py`（mock grab_screen 跑 RapidOCR 全链 4 项——注意 ocr_window_content 截的是实时屏幕，测图片必须 mock grab_screen，v1 直接传 region 截的是桌面所以零命中）。

### 绝区零进入阶段的月卡弹窗（2026-11-07 实锤 + 修复）

- **事故链**（11-07 08:37 / 08:50 两轮 `ZZZ_LOGISTICS_MONTHLY`，失败截图
  `flow_failures/20261107_08*.jpg` 当帧就是弹窗）：点「点击进入游戏」→ 加载 →
  弹「互联会员卡」月卡弹窗（OCR：`今日到账(0.73)` / `月卡剩余31天(0.83)` /
  `×90`，互联会员每天首次登录都弹）→ 弹窗把背景**压暗模糊**，主世界 HUD 里
  只剩 UID 还能认出，「星期」OCR 和电台模板全部失效 → 步骤2 等满超时 →
  `retry_prev` 回步骤1 → 标题文字也被挡住 → 重试耗尽。弹窗必须有人点，
  干等多久都不会自己消失。
- **OneDragon 同场景先例**（`zzz_od/operation/enter_game/enter_game.py` 的
  `check_screen_to_interact`，issue #893/#1996）：进入游戏的识别循环里 OCR
  命中「今日到账」（小月卡）或「惊喜补给」（免费月卡）就直接点击其中心。
- **修法（runner 通用能力 `dismiss_texts`，不是 ZZZ 专用分支）**：
  - `_ocr_locate_in_window` 重构出带标签版 `_ocr_locate_labeled_in_window`
    （返回命中词 + 窗口局部坐标，旧函数保持原契约），**弹窗词与目标词共用
    同一次 OCR 扫描**，不加倍截图开销；
  - `_locate_with_ocr_fallback(..., dismiss_texts=)`：弹窗词排在目标词前面
    （legacy 模式按候选顺序先命中先返回），命中弹窗词返回方法 `ocr_dismiss`；
  - 步骤循环里 `ocr_dismiss` 命中 → **前台短按住点击**（绝区零只吃前台真实
    点击）→ `center` 复位继续在同一超时窗口内等目标，**不算步骤命中、不消耗
    重试次数**；点完 sleep 1.5s 等关闭动画，防下一轮扫到残影连点。
  - 配置侧：`step.dismiss_texts` 列表；三条 ZZZ 流程（MONTHLY /
    LOGISTICS_MONTHLY / NOTORIOUS_HUNT）步骤1/2 都配
    `["今日到账", "惊喜补给", "月卡剩余"]`。「月卡剩余」故意用子串形态，
    OCR 读出「月卡剩余31天」也能命中。
- **连带修的两处**：
  - `ZZZ_NOTORIOUS_HUNT` 步骤1 加 `optional_if_missing`（三条流程统一）：
    接管「弹窗已在场」的旧窗口时，点掉弹窗后标题文字不会再出现，optional
    让步骤1 跳过、交给步骤2 确认主界面。11-06 #193（NOTORIOUS 接管
    ZZZ_MONTHLY 失败后留在主世界的窗口、对着主世界空找「点击进入游戏」
    3 次）还暴露了它**没配 `start_from_main`**，已补（电台命中跳到第 3 步
    恶名狩猎）。
  - **改了 Python 必须重启 GUI**：11-07 08:50 那次失败还叠了第二层原因——
    磁盘配置已是 `max_attempts=4 + optional_if_missing=true`（失败记录里
    max_attempts=4 生效），但 GUI 进程还载着 08:21 前的旧代码，旧代码的
    「未匹配」路径没有 optional 跳过分支，照样重试 5 次失败。optional 只能
    救「标题页已过」的场景，救不了「弹窗挡住主界面」，两者别混。
- 回归：`tests/suite_zzz_enter_popup_dismiss_20261107.py`（dismiss 语义 /
  带标签 OCR 兼容 / 等待途中点掉弹窗继续等 / 点不掉按时限失败 / 接管场景
  optional 跳过 / 两份配置三条流程接线 + NOTORIOUS 守卫 / 静态接线）。

> AI生成
