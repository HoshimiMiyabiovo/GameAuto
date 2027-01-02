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
- **奖励浮层淡入竞态与买满重进滚底（2027-01-02，失败 #1147）**：
  ① 点击兑换「确认」后若「恭喜获得」已淡入但右下「空白区域继续」尚未渲染出来，
  `_dismiss_continue_screens` 短等（≤3s，每 0.5s 轮询）再点；`_buy_one` 复扫限购时若仍
  见奖励浮层则补清并重扫，防止最后一件被误判 `unconfirmed` 而漏写月度标记。
  ② 实机核对「静谧水滴兑换」内已买满的商品重进后会**移到滚动列表底部**（首屏顺次前移）：
  `_buy_plan_items` 接入 `scroll_fn`，优先处理当前屏可见商品、全部不可见时向下翻页
  （滚轮优先、未动则改第 1/2 列间空白缝 `x_frac=0.366` 单次大位移上拖兜底）并在底部识别
  `本月限购 0/5` 或同卡「已售罄」后正常写月度标记；若 `purchased>0` 但仍有非售罄项未找到
  同样不写标记。回归 `tests/suite_nikki_resonance_shop_scroll_20270102.py`。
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

已迁至 [notes/incidents/04-game-flows-nikki.md](../../notes/incidents/04-game-flows-nikki.md)（正文只保留现行口径）。
