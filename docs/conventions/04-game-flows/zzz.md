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
- **交互模型（2027-01-01 改为数量控件一次买满）**：点商品图标 → 弹「兑换确认」→ OCR 读「兑换数量×N」「月剩余×M」→ 目标 = min(count, M)，连点加号（点多了用减号退）把数量设到目标 → 读回「兑换数量」等于目标才点「确认」，**每件商品只开一次弹窗**（旧口径「弹窗默认 ×1，买 N 个 = N 轮循环、不操作数量控件」已被用户反馈「绝区零商店你一个一个买啊」后废弃）。配置在 step.quantity_control（anchor_text / remaining_text / plus_point_frac / minus_point_frac），比例坐标实测自 2026-11-01 实机弹窗参考图 data/artifacts/ref_zzz_signal_resonance_dialog_20261101.png（1919x1079：兑换数量×1 @952,605、加号圆钮 @1272,672、减号圆钮 @645,672、月剩余×5 @960,700 → [0.6628,0.6233] / [0.3364,0.6233]），实现在 `zzz_monthly_shop._apply_quantity_control`；读不到数量锚点或读回失准时退回旧的一轮一个口径，读回超过目标绝不点确认（QUANTITY_MISMATCH）。三套 ZZZ 月流程（ZZZ_MONTHLY 信号残响 / ZZZ_LOGISTICS_MONTHLY 后勤 / ZZZ_BANGBOO_MONTHLY 邦布币）共用。**未实机验证**：首跑看日志「数量调整第 N 轮」与摘要「N/N」校准。已达上限点商品不出弹窗 → 跳过剩余次数且不计失败；确认后弹窗不关 → 该商品记失败。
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
  `_leave_shop_to_main` 先看主世界特征再按 ESC（最多 3 次，末次 ESC 后补查一次），不会把游戏停在商店页。**没配就不退出**，
  测试里的自构造 step 靠这个避免触发真实按键。
- **已买满灰卡与中断重跑收口（2027-01-01 实锤 #1143）**：`协会物资` 买满卡片留在货架写 `限购×0`（`哨站后勤` 常驻限满写 `已达上限`），`SOLD_OUT_MARKERS` + `_is_sold_out_text` 在卡面与打开的 `兑换确认` 弹窗内同时拦截（`card_badge_dy_range_frac=[0.02,0.34]` 排除上方行卡干扰）；确认失败/售罄弹窗由 `_close_confirm_dialog` 先点右上角 × 再 ESC 关掉防糊死后续商品；`buy_shop_groups` 经 `WorkflowDB` 当月逐项台账（`monthly_shop_items:<flow_key>:<YYYY-MM>`）在中断重跑且页签确认时跳过前次已买完撤架项（未入台账仍走 2026-11-08 诚实失败）。回归 `tests/suite_zzz_logistics_shop_sold_out_20270101.py`。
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

已迁至 [notes/incidents/04-game-flows-zzz.md](../../notes/incidents/04-game-flows-zzz.md)（正文只保留现行口径）。
