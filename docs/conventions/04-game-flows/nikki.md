# 无限暖暖（Nikki） — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

### 无限暖暖进入主界面 (2026-10-22)

- **接线状态**：2026-10-22 初次验证时默认不接线（一条龙由 whimbox 自己启动游戏）；
  **2026-11-01 起默认接线**（`prelaunch_flow = "NikkiLauncher"`）——因为要先在游戏内跑
  「奇想日历领奖 + 晶石兑换」（见下节），做完再把已在主界面的游戏交给 whimbox
  （其 StartGameTask 检测到已在游戏会跳过启动）。启动器是叠纸 `launcher.exe`（窗口标题
  「无限暖暖」、窗口进程 `xstarter.exe`，1280x720 实测 OCR「启动游戏」conf 0.80），
  不是 `run_one_dragon.bat`。
- 流程第一步 `action=nikki_enter_game`（`runtime/nikki_launcher.py`）：
  启动器「启动游戏/更新/运行中」→ 等 `X6Game-Win64-Shipping.exe` 窗口 →
  登录页 OCR「点击进入游戏/确认/登录」→ 加载小月卡/道具弹窗 →
  左下角聊天气泡模板 `assets/templates/暖暖-主界面.png` 连续 2 次命中；第二步 `action=nikki_calendar`
  （2026-11-01 新增，见下节）。
- **启动器「有新版本」模态框（2026-11-21 实机截图）**：新版启动器（v1.3.3.1）开局弹
  「有新版本 / 立即更新 / 退出」，弹窗在窗口中央、底下的「启动游戏」按钮还在但点不动。
  旧逻辑只扫右下角主按钮，点完直接当「已启动」→ 300s 等不到游戏窗口 → prelaunch 失败
  → 整条暖暖任务中止。现在 `_launch_game_from_launcher` / `_wait_update_done` 先整窗 OCR
  认「有新版本/版本更新说明」→ 按几何范围（标题下方 `dy∈[0,600]`、`|dx|≤400`，取最近）
  精确点「立即更新」→ 等弹窗消失 → 复用「更新」链路等更新完成；**绝不点「退出」**
  （点了启动器直接退）。启动器自更新会重建 HWND，按 `xstarter/launcher*` 进程名重新接管
  （`launcher_restart_timeout_sec` 默认 300s）；点过弹窗后主按钮若提前恢复成「启动游戏」，
  `_launcher_busy`（下载中/更新中/校验中…）没消失前不点，防假完成。回归
  `tests/suite_nikki_update_prompt_20261121.py`。风险：启动器自更新若弹 UAC，安全桌面
  OCR/点击都够不到，只能人工放行一次。
- **启动器「软件更新 / 版本升级成功，即将重启客户端」弹窗（2026-12-04 实机截图）**：启动器
  自更新完成后弹模态框，正文「版本升级成功，即将重启客户端」、只有一个「确定」；不点它
  启动器不会重启，底下的「启动游戏」被挡住点不动。12-04 09:51 / 12:53 两次都栽在这
  （失败记录 #642/#658「游戏窗口未出现」）。`_handle_update_prompt` 现在**先**查这个弹窗：
  `_update_done_state` 认正文标记 → `_dismiss_update_done` 相对正文挑「确定」点击 → 等弹窗
  消失后返回 clicked，沿用「启动器重建 HWND 重新接管 → 点启动游戏」链路；没认出「确定」
  返回 present、不点启动游戏，超时文案报清是「软件更新」还是「有新版本」。回归
  `tests/suite_nikki_update_done_20261204.py`。
- **加载态提前交棒（2026-12-20 实机，失败记录 #924/#931/#943）**：账号记住登录后点
  「启动游戏」直接进「正在进入奇迹大陆，请耐心等待片刻」+ 右上「N%」进度，**不再出现
  登录页**。旧逻辑把它当「还没到登录页」，`_enter_login` 的 `login_timeout_sec`（180s）
  整段垫在加载上，最后报「等待登录页超时」；真正给加载留的 `_wait_main`
  （`loading_timeout_sec`）根本没轮到，随后 `_kill_processes_by_name` 把游戏强杀，
  下一次又从 0% 重来——当天三次全死在这条链上（16:20 到 83% 后被重置回 2%、17:32 到
  42%、18:20 到 64%）。对照 12-19 成功那次加载全程 40s（0%→25%→53%→主界面），
  今天慢约 10 倍；同期常驻 3 个白银之城客户端（`SilverPalaceClient-Win64-Shipping`
  08:16/13:20/17:08 起）及其 `HYP.exe` 守护，空载整机 CPU 仍 53~69%，**属嫌疑未定论**。
  现在：`_loading_state()` 认「正在进入/奇迹大/耐心等待」或整块 `NN%`（全角 `％` 也认，
  置信度 ≥0.5）→ `_enter_login` 立即 `return "loading"` 交棒 `_wait_main`，加载画面上
  **不点击、不按 ESC**；`_wait_main` 每 30s 打一条「加载中 N%（已等 Xs / 预算 Ys）」
  心跳，超时消息带「最后加载进度 N%」。预算 `loading_timeout_sec` 240→600、步骤
  `timeout_sec` 900→1200（`flow_configs.json` 与 `flow_configs.example.json` 同步）。
  回归 `tests/suite_nikki_launcher_20261022.py` [9][10][11]。
- 模板来源：whimbox 2.5.6 `IconPageMainFeature` 二值化裁剪（GPL-3.0 本地自用）；
  36x30，左下角 (48,989)@1920x1080，合成背景匹配 0.99，阈值 0.8。
- `close_process_on_finish/fail=false`：游戏要留给 whimbox；whimbox 的
  `AllInOneTask` 检测到已在主界面会置 `is_already_in_game=True` 并跳过自己的
  启动/进入步骤（`StartGameTask` 返回「已成功进入游戏」）。
- 登录页防误点：OCR 同时出现「退出游戏/账号登出」时不点「确认」；加载弹窗
  点底部中央 (0.5,0.83)，早期再点顶部中央 (0.5,0.09)。
- 回归 `artifacts/test_nikki_launcher_20261022.py`（模板/启动器 OCR/已在主界面/
  启动链路/更新态/登录防误点/主界面连续命中/配置接线）。

### 奇想日历领奖 + 晶石兑换/共鸣商店（2026-11-01）

- **接线**：`apps.InfinityNikki.prelaunch_flow = "NikkiLauncher"`（defaults 与本机
  app_config 都已配）。`NikkiLauncher` 第二步 `action=nikki_calendar`
  → `runtime/nikki_calendar.py`（领奖段与编排入口；共享底座在 `nikki_common`、
  晶石兑换在 `nikki_crystal_exchange`、共鸣商店在 `nikki_resonance_shop`，见本节末尾
  「三段拆分」）：主界面 → 按 L 打开奇想日历 → 奇迹之冠 →
  奇迹之冠搭配赛 → 领取奖励（如有）→「空白区域继续」→ 晶石兑换（每月）→ 回主界面 →
  按 H 打开商城 → 左列滚动找「共鸣商店」→ 静谧水滴兑换（每月）→ ESC 回主界面。
  做完再把已在主界面的游戏交给 whimbox（它的 StartGameTask 会跳过启动）。
- **OCR 定标**（1919x1079，参考图 `data/artifacts/ref_nikki_*_20261101.png`）：
  日历标题 (0.094,0.047)，日历页「奇迹之冠」区块 (0.506,0.556)，页面特征
  每日灵感/幻境挑战/奇迹之冠/星光的追寻（命中 ≥2）；hub「奇迹之冠搭配赛」
  (0.277,0.618)、「争锋赛」(0.789,0.363)；搭配赛页「领取奖励」(0.501,0.697)、
  左列「晶石兑换」(0.078,0.718)、「赛事嘉奖」(0.078,0.830)。点开搭配赛后可能
  先弹「巅峰赛速报」（实机截图 4），领取奖励就在弹窗底部。
- **「空白区域继续」是暖暖奖励页的通用收尾**（实机确认「暖暖的领取都是这个」）：
  OCR 到「空白区域继续/点击屏幕继续」就点屏幕下方空白 (0.50,0.82)，最多 4 轮；
  **不要**按 ESC 或乱点按钮。领奖点击最多 3 轮，点不掉只记录、不阻断。
- **奇迹之冠领奖按月门控（2026-12-31）**：奇迹之冠搭配赛奖励**每月刷新一次**，
  到达搭配赛页并确认领完（或没有「领取奖励」可点）后写入月度 meta
  `monthly_sequence:nikki_crown_claim`（`nikki_common.CROWN_META_KEY`），同月再次
  运行不再点「领取奖励」：若本月晶石兑换还没做（`_crystal_exchange_pending`），
  仍按原路径进搭配赛页但只导航不领奖（`_claim_pair_rewards(check_reward=False)`，
  左列「晶石兑换」菜单只在搭配赛页才有）；若晶石兑换也已完成／未配置清单，
  则完全不按 L 开日历，在主界面直接走「本月已完成」分支检查共鸣商店。
  「领取奖励」点不掉、未进搭配赛页、日历打不开都**不写**月度标记，下次运行
  仍会检查；不要给领奖检查加按天门控（奖励按月刷新，按天会漏当月新出现的奖励）。
- **晶石兑换**：配置在 `app_config.json → nikki.crystal_exchange`（注意 `nikki`
  段同时存 uid/momo 凭据，**不要新开重复顶层键**）。默认 共鸣水晶×3 + 启示水晶×3
  （本月限购各 3、单价 120），逐件「点商品 → 确认兑换 → 空白区域继续」。
  **到账只认「本月限购 N/M」递减，或购买后出现奖励页**；价格 OCR 会被图标污染
  （120 常识别成 4120），不解析价格。按月门控 meta
  `monthly_sequence:nikki_crystal_exchange`，成功/already 才写标记。
- **兑换确认弹窗（2026-11-01 截图定标，`ref_nikki_exchange_dialog_20261101.png`）**：
  标题「兑换」(0.501,0.209)、数量默认 1（右侧有「最大」小图标，暂不用）、
  底部「确认」(0.500,0.751)、弹窗内「本月限购 3/3」(0.622,0.538)、「合计」(0.580,0.651)。
  **标题「兑换」conf 0.66 > 按钮「确认」0.64，且两者都在 DIALOG_REGION 内** —— 确认词表
  必须去掉「兑换」，用 `_pick_confirm` 按「确认兑换 > 确认 > 确定 > 购买」词序找按钮；
  按置信度选会点标题、弹窗不动却误判成功。购买后是通用「空白区域继续」奖励页。
- **商城 → 共鸣商店（2026-11-01 截图，11-06 实机更正滚动方式）**：主界面按 **H**
  进商城（页面标志 商城+购物车；主界面只有商城没有购物车）；左列「美鸭梨优选」初始
  (0.115,0.830)。**滚轮逐格与拖左列滚动条都无效**（11-06 20:26/20:51 实机 OCR 左列
  恒定不变）；正确做法是鼠标按住左键**从下往上一次拖到底**（`mouseDown` → 一次大位移
  `moveTo` → `mouseUp`，不要分 30 小步：UE5 只认按住后的第一个位移），滚完后
  「美鸭梨优选」到 (0.115,0.287)、「共鸣商店」出现在 (0.105,0.787)。每拖一次复扫 OCR。
  入口文字本身不可点，热区在文字上方约 1.1 个框高的圆形图标（与晶石兑换同规律）。
- **静谧水滴页签强校验（2026-11-06 升级为双向商品指纹；2026-12-01 版本把页签从
  顶部水平并排改为左上纵向排列并同步定标）**：共鸣商店页两个页签
  澎湃浪花兑换 (0.152,0.212) / 静谧水滴兑换 (0.152,0.325)（12 月版实测定标；
  11 月版为 (0.313,0.119) / (0.500,0.119)，旧页签搜索区域扫不到新页签导致
  失败记录 #579）。
  **两页都卖「启示水晶 / 共鸣水晶 / 无敌碎星闪粉」，只是货币不同（澎湃 20 粉色浪花 /
  静谧 40 蓝色水滴），这三个绝不能当指纹**。对齐绝区零/崩铁/原神的
  `tab_content_markers` + `forbidden_texts` 双向闸：`SERENE_MARKERS`
  （万象星实/璨光棱镜/流辉棱镜/虹彩棱镜/噗灵/纯真丝线/闪亮泡泡）必须命中，
  `SURGE_MARKERS`（各类恢复花露/日光果/星光果/盛宴毛毡）必须一个都不命中；
  `_serene_page_guard` 在切页动画中间帧（两页商品同时残留）保守判 False。
  `_select_serene_tab` 用它确认切页，`_run_resonance_shop` 在**点第一件商品前再取一次
  OCR 复核**，不过就记失败并 return，绝不进 `_buy_plan_items`。
  澎湃页的启示/共鸣水晶单价 20 且没有 5/5 限购。静谧页 启示水晶 (0.292,0.383) /
  共鸣水晶 (0.436,0.384)，本月限购 5/5 在名上方 (0.320,0.204)/(0.465,0.204)，
  单价 40；逐件「点商品→确认→空白区域继续」买满 5 个。按月门控 meta
  `monthly_sequence:nikki_resonance_shop`；清单 `app_config.json → nikki.resonance_shop.items`，
  默认 启示水晶×5 + 共鸣水晶×5。参考图 `ref_nikki_shop_20261101.png` /
  `ref_nikki_shop_menu_scrolled_20261101.png` / `ref_nikki_resonance_surge_20261101.png` /
  `ref_nikki_resonance_serene_20261101.png`。
- **失败策略**：领奖/兑换失败只记 ERROR + flow_failures（flow_key=NikkiLauncher），
  **不阻断**后续 whimbox；日历打不开、未识别主界面也返回「继续」，避免一个附加功能
  把整条暖暖任务拖死。流程内部异常吞成警告（FailSafeAborted 仍向上抛）。
  若确认弹窗结构与假设不符，会诚实报 no_dialog 并落证据截图。
- **交接兜底（2026-11-01 定案）**：流程结束必须保证游戏在主界面再交给 whimbox；
  `_ensure_main_or_close` 回不去就 `_close_game_for_whimbox_restart` 关掉
  `X6Game-Win64-Shipping.exe`（按名清理 + 等进程消失），让 whimbox 自己重新启动进入；
  开局识别不到主界面/窗口失效同样关游戏。关游戏失败只记警告，流程仍返回继续。
  **不要**把停在菜单/日历/商店里的游戏直接交给 whimbox。
- 回归：`tests/suite_nikki_calendar_20261101.py`（截图 OCR 定标 + 状态机全链路 +
  无奖励 / 点不掉 / 无确认弹窗 / 月度已兑换 / 已换完 / 日历打不开 / 用户停止 +
  共鸣商店 H→滚动→静谧页签→买 10 件 / 页签没切过去一件不买 / 滚动找不到 / 月度已完成 /
  商城打不开 + 接线静态断言）。
- **未实机验证**：本流程只做了离线截图 OCR 与状态机回归；首次实跑看
  `data/logs/auto_runner.log` 的 `[无限暖暖·奇想日历]/[无限暖暖·晶石兑换]/[无限暖暖·共鸣商店]`
  与 `data/artifacts/flow_failures/` 证据图。

### 三段拆分：领奖 / 晶石兑换 / 共鸣商店（2026-12-22）

原 `runtime/nikki_calendar.py` 1583 行把三件事写在一起（三段之间几乎不互相调用，
`_run_flow_inner` 里就是三行并列），按段拆成 4 个文件，**业务逻辑零改动**
（函数体按 AST 区间逐字节搬运，只改归属与 import）：

| 文件 | 内容 |
|---|---|
| `runtime/nikki_common.py` | OCR/文字匹配、点击与按键（含前台窗口取证）、`_wait_for`/`_dismiss_continue_screens`/`_record_failure`、清单与月度门控、**购买引擎** `_find_item_name`→`_read_limit_near`→`_wait_confirm`→`_buy_one`→`_buy_plan_items`、回主界面与交接 |
| `runtime/nikki_calendar.py` | 奇想日历 → 奇迹之冠 → 搭配赛领奖段 + `run_nikki_calendar_flow` 编排入口 |
| `runtime/nikki_crystal_exchange.py` | 晶石兑换（`_is_exchange_page` / `_exchange_entry_point` / `_exchange_crystals`） |
| `runtime/nikki_resonance_shop.py` | 商城 → 共鸣商店（上拖找入口、静谧水滴页签双向指纹闸、`_run_resonance_shop`） |

- **入口名不能动**：`foreground_flow_runner` 把 `action="nikki_calendar"` 绑到
  `.nikki_calendar:run_nikki_calendar_flow`，`flow_config_schema` 的白名单也是这个名；
  所以 `nikki_calendar.py` 必须继续存在并继续导出该函数。
- **共享工具只有一份**：`_buy_one`/`_buy_plan_items` 下沉 common，晶石兑换与共鸣商店
  共用；不要为了少改文件让两段各带一份。
- **打桩要打到定义模块**（拆分真正的成本）：Python 的 monkeypatch 按「定义该名字的
  模块的全局变量」查找。`_buy_plan_items` 搬进 common 后调的是 common 的 `_buy_one`，
  测试里 `nc._buy_one = fake` 会**静默失效**、套件看起来仍是绿的。5 个套件现在统一
  `NK_MODULES = (nc, ncommon, nce, nrs)` 逐个 setattr，且**共用同一个 stub 对象**
  （各模块各建一个 mock 的话，`as x` 的 `x.called` 只覆盖自己那个模块）。
- 共用常量落位：`MONTHLY_META_KEY`/`RESONANCE_META_KEY`/`CROWN_META_KEY`
  （`_monthly_done` 默认参数要用）、「空白区域继续」词表、顶栏图标偏移、`DIALOG_REGION`/`EXCHANGE_GRID_REGION`
  都在 common；各段只 import 自己那份清单/几何。

### 无限暖暖 · 奇想日历/晶石兑换/共鸣商店（2026-11-05）

- **L / H / ESC 也要发扫描码按键**。`nikki_calendar._press_key` 与
  `nikki_launcher._press_esc` 以前都是 `pyautogui.press` 的瞬时虚拟键事件，
  和绝区零 ESC 同一个坑（见上节）。11-01～11-05 反复「按 L 三次没打开奇想日历」、
  11-04「按 H 后未进入商城」，注释里曾归因为「焦点没切过来」「ESC 打开暂停菜单」，
  都只是表象。现统一走 `foreground_flow_runner.press_key_scancode`
  （`vk + MapVirtualKey(vk)` 按住 0.15s + `KEYEVENTF_KEYUP`，finally 保证松开）。
- **今天商店根本没执行，不是买失败**。08:32:11 点右上角奇想日历图标
  (1503,65) 没打开 → 08:32:26 / 08:32:41 按 L 两次也没打开 →
  08:32:55 落失败 #184「按 L 后未出现奇想日历」；失败截图 OCR 是主世界 HUD
  （「奇想日历 / 活动大厅 / 无限之心 / 暂无追踪中的任务」），不是日历页。
  `_run_flow_inner` 在这条分支上 `return True, "已记录，继续后续任务"` →
  `[NikkiLauncher] 流程执行成功`，但 `_exchange_crystals` / `_run_resonance_shop`
  全在 `if` 之后，**整段被静默跳过**。库里
  `monthly_sequence:nikki_crystal_exchange` / `:nikki_resonance_shop` 一条都没有。
- **为什么不能直接改成返回 False**：`NikkiLauncher` 是 `InfinityNikki` 的
  `prelaunch_flow`，`automation_controller.execute_task:1795` 对 prelaunch 失败
  直接 `return False` → 整个 whimbox 日常都不跑。所以保留 `return True` 的容错，
  但改成 `logger.error` + 明确文案「本月晶石兑换/共鸣商店未执行」，日报不能再
  看起来像商店跑完了。
- **星海拾光 failed 与商店无关**：whimbox 自己的日志
  `08:44:02 goto_page failed: 前往页面「拍照」失败` → 进度停在 200/500，
  属第三方脚本问题。

## 历史复盘

### whimbox「奇迹之冠巅峰赛」12/24 也被跳过（2026-11-02）

- **现象**：用户勾选了「完成奇迹之冠」（`config.json → OneDragonDefaultSteps.step_mira_crown
  = true`），但 whimbox 日志写「奇迹之冠巅峰赛进度为12/24 → 已做过，直接跳过」，不再做。
- **根因**：第三方脚本 `whimbox/task/mira_crown_task/mira_crown_task.py::check_mira_crown`
  只要 `finished_count != 0` 就 `return False`。12/24 是**本期累计进度**（10-30/31 是
  24/24，11-01/02 是 12/24），不是「今天已做过」，所以本周只要打过一次就整周跳过。
- **修法**（改的是实际运行的 `whimbox_app/python-embedded/.../site-packages`，
  **whimbox 更新会覆盖**，原文件已备份 `data/artifacts/whimbox_mira_crown_task_20261102.py.bak`）：
  `finished_count >= total_count` 才算打满跳过，没满继续做剩余场次；
  `total_count <= 0` 按识别异常处理。日志会多一行「还剩 N 场，继续完成」。

### 22:45 归因更正：暖暖是 UE5，「日历打不开」不是按键被吞

- **上面的「L/H/ESC 被游戏吞掉」结论只适用于绝区零（Unity），不能套到暖暖。**
  暖暖是 **UE5**；翻历史日志，11-01 12:26:07 按第 2 下 `pyautogui.press('l')` 后
  12:26:10 OCR 区域数 **18→33**（日历页），随即 12:26:11 点「奇迹之冠」、
  12:26:13 进到 hub 页（OCR 只剩 4 项：奇迹之冠 / 争锋赛 / 搭配赛 / UID，
  **没有商城·换装·任务·设计图**，所以 11-04 加的 `_is_main_world` 前置不会
  误杀真日历页）。复盘口径「点文字点不进去改为点水晶碎片」正是这之后的
  `_pair_click_point`，代码还在，但 11-02～11-05 再没跑到过 hub，**一直未实机验证**。
  扫描码按键只是加固，不是根因。
- **退化点在 11-03 起的「点图标优先」**：
  - 11-02 / 11-03：纯按 L 三次全失败（更像前台焦点时序，`_focus_and_press`
    已补前台确认 + 抬修饰键）；
  - 11-04 08:52：一进流程就被顶栏连读文本「…奇想日历…」误判成「已在奇想日历页」，
    连 L 都没按，全程在主世界空找（当晚加 `_is_main_world` 前置修掉假阳性）；
  - 11-05 08:32：假阳性没了，但 `_calendar_icon_point` 把连读文本
    「奇迹之旅活动大厅 奇想日历 无限之心」@(1502,103) 的**整排中心**当标签，
    上移算出 (1503,65) 点错位置；之后两次 L 也没打开（OCR 全程 17~20 区域，
    成功时 33），失败截图仍是主世界 HUD。
- **现在**：`_open_calendar` 改回 `L → 图标 → L`（`CALENDAR_ICON_ATTEMPT=2`，
  首轮走 11-01 唯一验证过的路径），`_calendar_icon_point` 拒绝含其它顶栏词/
  过长的连读文本 → 退回 11-01 定标的固定比例 (0.802,0.061)=(1540,66)；
  失败记录里当帧 OCR 与坐标建议一起看，别只看「按 L 失败」这一句。
- **改了 Python 必须重启 GUI**：22:08 启动的 GUI 只加载了 22:07 那批修复，
  本次 22:4x 的顺序/坐标改动要重启后才生效。首跑看三个信号：OCR 区域数是否到
  33（真进日历页）、是否出现「奇迹之冠」/搭配赛日志、`task_meta` 是否写入
  `monthly_sequence:nikki_crystal_exchange` 与 `:nikki_resonance_shop`。

### 23:00 商城（共鸣商店）单独归因

- **今天不是「H 打不开商城」，是根本没走到按 H**。`_run_resonance_shop` 在
  `_open_calendar` 失败分支之后，08:32:57 提前 `return True` → 商城那段连
  清单都没载入（今天日志 grep「共鸣商店 / 打开商城」0 条）。
- **但这条入口历史上从没成功过**：11-01～11-05「已进入商城」**0 次**，
  `monthly_sequence:nikki_resonance_shop` 一直为空。11-04 08:52:28 单独跑到
  （清单启示水晶×5 / 共鸣水晶×5），按 H 三次（08:52:28 / 38 / 46），OCR 恒定
  17 区域，08:52:55 失败 #161，截图是主世界 3D HUD（顶栏商城 / 共鸣 / 任务 /
  设计图 / 换装），画面完全没变。所以就算日历修好，商城这条仍会卡住。
- **判定侧也有风险**：`_is_shop_page` 要求「商城」+「购物车」两条都命中。
  参考图 `ref_nikki_shop_20261101.png` 里两者都是艺术字/图标（左上「商城」、
  顶部购物车图标），RapidOCR 能否稳定认出「购物车」**没有实机样本**；
  即使点图标真进了商城，也可能被判假阴性。首跑若仍失败，当帧 OCR 文本一起看。
- **现在**：`_open_shop` 改 **H → 点顶栏「商城」图标 → H**
  （`SHOP_ICON_ATTEMPT=2`）；顶栏「商城」标签 @(1222,103) 在 11-04 / 11-05
  失败记录里稳定出现，上移 0.035 窗高到 (1222,65)，连读/无标签退回固定比例
  (0.637,0.061)。图标定位抽成通用 `_top_bar_icon_point`，**连读词表必须排除
  label 自身**，否则「奇想日历 L」「商城 H」这类带键位的独立标签被自己误杀
  （回归 [5] 抓到）。
- **别和绝区零混**：今天日报里 `ZZZ_MONTHLY` 三次「未找到主菜单「商城」入口」
  是另一个游戏，22:07 已修（扫描码 ESC + 24HOUR 图标固定比例兜底），与暖暖无关。

### 23:11 实测：主世界鼠标被锁，顶栏图标必须有 Alt 才能点

- **机制**：暖暖（UE5）主世界默认把鼠标光标锁在屏幕正中，**按 Alt 才显示可
  自由移动的光标**。项目此前没有任何 Alt 呼出鼠标逻辑：`_focus_window` 里的
  Alt 只为绕过 Windows 前台锁（按下立刻抬起），`_release_modifier_keys` 反而
  抬 Alt；`_click_screen` → `_pyautogui_click_held` 是 `pyautogui.moveTo(x,y)`
  + 按住点击，光标被游戏拉回中心时点击就落在世界里。11-05 08:32 点 (1503,65)
  与 11-04 点商城都无反应，比「连读坐标」更根本的原因就是这条；两张失败截图
  都没有可见光标、顶栏也没有 hover 高亮。
- **顶栏键位实证**（`data/artifacts/nikki_topbar_ref_20261105.png`，参考图 3 倍
  放大）：商城 **H** / 共鸣 O / 奇迹之旅 J / 活动大厅 K / 奇想日历 **L** /
  无限之心 I / 任务 U / 设计图 Y / 换装 C。**键盘快捷键才是官方入口**，鼠标只是
  兜底；这也解释了 11-01 按 L 第 2 下能开日历，而 11-01 那两次点击生效是在
  日历页 / hub 页（纯 UI，鼠标自动可用）。
- **现在**：新增 `_click_with_alt(point)` = 按下 Alt（带扫描码）→ 等 0.15s →
  点击 → 松开，`finally` 保证异常也松开；「按一下切换」和「必须按住才显示」
  两种机制都覆盖。`_click_ratio` 加 `unlock_mouse` 参数，日历 / 商城两处图标
  点击与固定比例兜底全部走它。**L/H 仍是首轮主路径**，Alt 只作用于鼠标兜底轮。
- **回归**：`suite_nikki_shop_scancode_20261105.py` [8]（down→click→up、异常也
  松键、unlock_mouse 路由、两处都接线）；`suite_nikki_calendar_20261101.py` 的
  Harness 桩同步 `click_ratio(..., unlock_mouse=False)` 与 `click_with_alt`。
  全量 pytest 71 项绿、ruff 过。
- **未实机验证**：Alt 是否需要在点击后继续保持、游戏是否把 Alt+左键当组合键，
  都要明早首跑看日志（新日志会带「Alt 呼出鼠标后点击…」）。若仍打不开，
  优先看首轮 L/H 是否生效，别再纠结鼠标坐标。

### 23:28 定案：撤掉鼠标方案，只按 L / H

- **上面 23:00 / 23:11 两节的「点顶栏图标 / Alt 呼出鼠标」全部撤出主流程**，
  helper 保留但**未接线**，别再接回去。顶栏放大图已实证 **商城 H / 奇想日历 L**
  是官方快捷键；主世界光标被 UE5 锁在中心，点图标本来就不该是入口。
  `_open_calendar` = 按 L 三次，`_open_shop` = 按 H 三次，不按 ESC（主世界 ESC
  会开暂停菜单，菜单盖着时 L 无效）。
- **「摁个 H 摁不明白」的真正原因：按键发丢了**。全局 `keybd_event` 只发给前台
  窗口。11-04 08:49 两次 `[窗口] SetForegroundWindow 失败`，08:50:40
  `[OCR防护] 窗口不可用（已最小化或已关闭）HWND=3277396，还原失败`，
  08:52 连按三次 H 画面纹丝不动；而 11-01 窗口正常时，同样的瞬时
  `pyautogui.press('l')` 第 2 下就开了日历。**差别在焦点，不在按键形式**。
- **现在**：新增 `_ensure_game_foreground(logger, hwnd)` —— 按 **PID** 比较
  （兼容 UE5 多窗口，比 `GetForegroundWindow() == hwnd` 稳），不是游戏就
  `ShowWindow(SW_RESTORE)` + `AttachThreadInput` + `BringWindowToTop` +
  `SetForegroundWindow`，`finally` 保证 detach；仍抢不回来打 WARNING，带
  目标/实际 hwnd、PID、实际窗口标题。`_focus_and_press` 每轮先调它，再抬
  修饰键、发带扫描码的按键，并打 INFO「已按 H/L（前台确认=…）」。
  **不用 `_focus_window`**：它会发 Alt 短按绕过 Windows 前台锁，而 Alt 正是
  暖暖呼出鼠标的切换键，会顺手切走游戏状态。
- **回归**：`suite_nikki_shop_scancode_20261105.py` [6][7] 改纯键盘三轮 +
  全程不碰鼠标，[8] 断言两个流程函数体里没有任何 `_click`，[9] 覆盖
  「已在前台不抢」「抢不回前台 → False 且 attach/detach 成对」「每轮按键前
  先抢前台」；`suite_nikki_calendar_retry_20261102.py` [2] 顺序断言同步。
  全量 pytest 71 项绿、ruff 过。
- **明早首跑只看三行日志**：`已按 L/H（前台确认=True/False…）`、
  `前台不是游戏：… 标题=…`（有这条就说明按键发给了谁）、`已进入奇想日历 /
  已进入商城`。若 `前台确认=False`，先查窗口被谁抢了，别再改按键或加鼠标。

### 23:50 更正：没有「不在前台」的快照证据，别把推断写成定论

- 复盘质询「所以为啥暖暖不在前台？有失败快照证据吗」——**没有**。逐条复核：
  | 我上一轮引用的证据 | 实际时间/对象 | 能否证明 08:52 按 H 时前台 |
  |---|---|---|
  | 两次 `SetForegroundWindow 失败` | 08:49:34，**启动器窗口**（xstarter），游戏窗口 08:50:09 才就绪 | 不能，对象和时间都错配 |
  | `[OCR防护] 窗口不可用（已最小化或已关闭）` | 08:50:40 加载途中，之后 08:51:44 起 OCR 正常、08:52:16 报「已进入主界面」 | 不能，按 H 时窗口已可用 |
  | 失败快照 `20261104_085255_…共鸣商店-商城.jpg` | `capture_failure_image(hwnd=…)` 用 `GetWindowRect` 裁**全屏截图**，画面是干净的主世界、无其它窗口 | 反而**不支持**「被别的窗口盖住」 |
  | `flow_failures.window_title = 无限暖暖` | 记的是**目标**窗口（`_window_title(hwnd)`），不是前台窗口 | 不能 |
  | 失败记录 `hwnd=8718944` ≠ 日志里的 `HWND=3277396` | 说明中途窗口重建/重新枚举过 | 只是线索，非前台证据 |
- **现有证据只能证明**：08:52:28/38/46 三次 H 后，OCR 恒定 17 区域、画面始终是
  主世界 HUD，商城没开。候选原因至少四个：①前台/焦点；②按键形式（瞬时 vs
  扫描码）；③游戏状态（前面刚 ESC 退回主界面）；④`_is_shop_page` 要求
  「商城 + 购物车」双命中，艺术字 OCR 假阴性。**一个都还没排除**。
- **为什么可能不在前台（推测，非证据）**：Windows 前台锁让后台线程调
  `SetForegroundWindow` 失败（日志里那两次 `No error message is available`
  就是这个机制）、启动器残留窗口被 `SetWindowPos(TOPMOST)` 顶住、批次里
  其它游戏进程抢焦点。但按 H 时没有任何记录，别再当结论用。
- **现已补上取证能力**：`_foreground_snapshot()` 每轮按键前记录**真实前台
  窗口** `{hwnd, pid, exe, title}`（INFO 日志）；抢不回前台时 WARNING 带
  完整快照；三次全失败 `_record_key_no_response` 落**整屏**快照
  （`capture_failure_image(hwnd=None)`，不裁剪到游戏窗口，能看到谁盖在上面）
  并打 ERROR。只在三次全失败这条罕见路径抓一次，避免常态存用户桌面。
- **回归**：[10] 锁快照字段与 `hwnd=None`；[6][7] 锁三次失败会触发取证。
  明早实跑用「前台窗口记录 + 整屏快照 + 是否已进入商城」三样东西一次定案，
  别再靠日志里的只言片语反推。
- 回归：`tests/suite_nikki_shop_scancode_20261105.py`（vk/扫描码/抬起、
  L/H/ESC 两处接线、日历失败文案不再冒充成功、月度键与取证）。

> AI生成
