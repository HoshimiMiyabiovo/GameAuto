# 各游戏进入/日常/月度流程与踩坑

> 由 AGENTS.md 拆分；改动相关代码前先读本篇。

## 统一入口：所有流程必须从主世界/主界面开始（2026-11-04 用户定规）

用户原话：「所有流程必须在主世界开始，这样才会统一。哪有在其他页面开始的？」

参照白荆的实现（`baijing_flow.run_baijing_ingame_flow`）：**目标态优先**——
主界面模板连续命中才算进入成功；弹窗点「点击屏幕继续/关闭异常」；未知态
连续 ESC（最多 10 次）；确认到主界面后才开始日常/月度。任何流程都不能假设
自己从启动器、登录页或某个子页面开始。

**ESC 不是万能的（2026-12-04 #651）**：ESC 只对「游戏内可返回的子页/弹窗」有效，
标题页、启动器、模态框一律不吃 ESC。恢复链必须先有「点击入口」的分支（标题页
「开始旅程」、启动器「启动游戏」等），ESC 只能是最后兜底；并且兜底要有熔断——
连续 N 次 ESC 且画面哈希基本没变 = 停在同一页，立刻失败取证，不许把整个
`timeout_sec` 空耗掉。反面教材：蓝色星原 #651 在标题页按了 900s ESC。

各游戏现状：
- 蓝色星原：旅谣：ok-ap 的 `DailyTask` 自带游戏启动与 `ensure_main`，GameAuto 直接跑
  `ok-ap.exe -t DailyTask --headless -e`，不再叠官方启动器前置；日报读
  `%TEMP%/ok-ap/一键日常/` 汇总。**必须写 `--headless` 不能写 `-h`**：
  ok-script 内部有两个 argparse 对 `-h` 语义打架——`ok/util/process.py` 是
  `add_help=False` + `-h/--headless`（认 `-h`），而 `ok/util/logger.py` 的
  `config_logger` 用默认 parser（`add_help=True`，`-h` 即 `--help`），且
  `parse_known_args(sys.argv)` 抢在任务解析前跑；`-h` 被后者消费就打印 usage
  后 `SystemExit(0)`，脚本在 import 阶段退、游戏永远没被拉起
  （2026-11-29 实跑 #550：GameAuto 空等 600s 记「启动超时」）。两侧都安全
  的只有长选项 `--headless`。另提供可选内建动作 `azur_enter_main`
  （`runtime/azur_promilia_launcher.py`）：移植 ok-ap v0.5.0 的已知子页 ESC、
  登录/确认/领奖弹窗恢复链，主世界图标连续 2 帧确认；模板复制自 ok-ap COCO
  标注并按标注 ROI 限位，点击/ESC 均走前台归属闸，领奖点底部安全区。该动作
  当前不接日常启动链，供蓝色星原自有流程/月商店复用。月商店 `AZUR_MONTHLY`
  （2026-11-29）：ESC → 商城 → 底部分类条向左拖一屏（`nav_drag`）→ 星轨兑换 →
  星轨回归页签 → 璀璨/析光忆痕各买满（纯粹忆痕不买，同日拍板，模板保留便于
  复开）；页签用「幻彩的灵粹/永耀之星辰」等
  专属商品做内容校验，弹窗先点 MAX 再「兑换」，以卡片「本月限购」剩余数归零
   为买满依据（`buy_mode=max`）；分类条/页签位置变化时只调 step 配置。
   **窗口口径（2026-12-02，#607/#620）**：进程存在 ≠ 窗口存在——月商店自拉游戏后
   `run_flow` 按启动 PID 抓到的常是引导期临时窗口，Unity 起真窗口/换进程承载时会
   把它关掉，句柄失效**不判死**：`azur_enter_main` 按 `AzurPromilia.exe` 进程名在
   预算内（step `window_refind_sec`，默认 120s）轮询重抓可见窗口继续恢复；进程
   持续缺席超过宽限（`window_process_grace_sec`，默认 15s）才判「游戏进程已退出」，
   进程在但窗口没出则等到预算耗尽报「等待游戏窗口超时」。配套
   `AZUR_MONTHLY.startup_wait_sec` 20→60s。回归：`suite_azur_window_refind_20261202`。
  **启动方式（2026-12-03 用户拍板，必读）**：蓝原**必须经官方启动器 `1.0.2.2\launcher.exe`
  启动，禁止直拉游戏本体 `AzurPromilia_Game\AzurPromilia.exe`**。直拉只跑到 renderer
  初始化就打 `MJUnionSDK: game quitting`（Player.log 全长 393 行、从未进登录页），
  `azur_enter_main` 当场判「游戏进程已退出」——2026-12-03 11:41 / 21:05 两次月商店
  都栽在这。实现：flow 字段 `exe_from_official_launcher: AzurPromilia` 从
  `apps.AzurPromilia.official_launcher`（回落 `_discovery.official_launcher`）取启动器，
  **优先级高于 `exe_from_game`**；步骤链变成
  `click_template(启动游戏) → wait_process(AzurPromilia.exe, switch_window_to_process) →
  azur_enter_main → monthly_exchange`。启动器按钮文案「启动游戏」（繁中「啟動遊戲」），
  标 `optional_if_missing`（启动器记住登录时会直接进游戏，按钮可能不在场）。
  **两个坑**：①`window_process_names` **绝不能放 `launcher.exe`**——它是通用启动器名，
  `close_flow_processes` 的按名兜底会把本机其他游戏的启动器一起杀掉（2026-12-03 探针
  实锤误杀 5 个）；启动器窗口靠**启动 PID 快路径**定位，实测足够。②因此
  `close_process_on_fail` / `close_process_on_finish` 必须为 `false`，只按 PID 关本轮那棵树
  （WuwaLauncher/NikkiLauncher 敢配 `window_process_names: [launcher.exe]` 是因为它们
  本来就要管理启动器生命周期，蓝原不是）。回归：`suite_azur_official_launcher_20261203`。
  **标题页兜底与空转熔断（2026-12-04，#651）**：换成官方启动器后游戏会停在标题页
  「开始旅程」，`azur_enter_main` 当时没有这条分支；而 `commission_check.png` 只有
  12×13，在标题页底部合规文字/动态背景上能刷出 0.83~1.06 的假阳性（用 #651 的取证帧
  复算真实得分只有 0.57），于是整个 900s 被认成「委托子页」狂按 ESC（标题页不吃 ESC）。
  现在恢复链是 `主世界(char_button 连续 2 帧) → 已知子页 → 弹窗 → 标题页(OCR 点「开始
  旅程/開始旅程/点击开始」) → ESC 兜底`，step 可配 `title_check: false` / `title_texts`。
  子页判定改为**连续两帧同位置（±8px）**才认领、>1 的掩膜退化分数直接丢，且
  `SUBPAGE_TEMPLATES` 里的 `page_threshold` 直接生效（旧的 `min(step, page)` 会把收紧
  的 0.90 压回 0.80）；连续 8 次 ESC（`stall_esc_limit`）画面变化像素 <5% 即判失败取证。
  `AZUR_MONTHLY` 步骤 3 超时同步 900s→240s。回归：`suite_azur_titlepage_20261204`。
  **星轨兑换三连败复盘（2026-12-06，#680 / 12-04 #661 / 12-05 #669，必读）**：
  三天都停在「璀璨忆痕 未买满 + 析光忆痕 商品未找到」，真因是**没钱**——账号星轨
  30、忆痕单价 90，卡片价格「90」是**红字**（可买的 10 是白字）。点「兑换」什么都
  不会发生，详情面板赖着不走，旧判据就报成「确认后弹窗未关」，日志完全看不出是
  余额不足；面板又盖住整片商品网格，第二件自然定位失败。四条修正：
  ① `afford_gate`：点商品**之前**按价格数字 OCR box 取色，红像素占比 ≥0.02（且顶部
  货币条数字确实 < 价格）就记「星轨余额不足（30 < 90）」并跳过，不点面板、不进兑换
  链路；红字与余额矛盾时以余额为准放行（宁可照买，不因认错色少买）；
  ② `confirm_verify_numbers`：蓝原「兑换」是详情面板常驻按钮，成交也不消失 →
  成交判据改成「本月限购数字变了」或「出现获得物品浮层」，旧的按钮消失口径对它
  永远失败；③ `item_panel_markers=[拥有数量]`：每件商品处理完（含失败）按 ESC 关面板，
  标记消失即收手，**没看到标记绝不按 ESC**（商店页按一次就退回主菜单）；
  ④ MAX：MIN/MAX 是同一颗灰圆按钮（灰度互匹 0.966），整窗模板会先命中 MIN，故
  `quantity_max_template` + `quantity_max_region_frac` 限定数量条右端；比例坐标按实测
  圆心改成 (0.746, 0.578)（旧 0.736/0.574 落在 MAX 圆外约 10px，等于空点）。
  回归：`suite_azur_monthly_20261129`（新增买不起门控/数字成交/面板收尾/摘要用例）。
- 星布谷地（Petit Planet，2026-12-02 **预注册**）：`games/petit_planet.py` 目前只有身份
  与启动配置（`normal` 型、`PetitPlanet.exe`、`disk_root_up_levels=0`），**没有任何
  进入主界面/日常/月度流程与模板**。HoYoPlay 系、exe 直挂安装根，与因缘精灵同形态；
  因为还没取到主界面样本，不预设 `post_launch_ingame_flow` / `prelaunch_flow`——接流程
  前先按本篇「目标态优先」定主界面模板，再补 flow 配置，别先塞一个猜出来的点击链。
  另：安装根的父目录 `<ProgramFiles>\Game` 是公共父目录（因缘精灵也在这），
  **磁盘统计不能上溯**，否则会把别的游戏算进来。
- 逆水寒手游（NetEase，2026-12-05 **预注册**；2026-12-06 提权实机走通启动链；
  2026-12-07 补登录接管 `runtime/nshm_launcher.py`；2026-12-08 按改版界面改成
  页面阶段推进）：
  `games/nshm.py` 只有身份与启动配置（`normal` 型、`nshm.exe`、
  `disk_root_up_levels=1`），**没有任何日常流程、模板与第三方脚本**。
  链路：安装根 `Launcher.exe`（asInvoker，只做 CreateProcess，随即退出）→
  `NGP/LootHoarder.exe`（Electron 3.0.3764，**requireAdministrator**，带
  `--url=http://loot-hoarder/ui/zrhtml/main.html --zr-home-dir=../../..`）→
  点「闯荡江湖」后壳直接起 `game/nshm.exe -ngp`（继承管理员）→ 本体起
  `NSHNeacClient.exe <pid>` 并装载 `NSHNeac` 过滤驱动（`game/NeacSafe64.sys`
  复制为 `System32/drivers/NSHNeacSafe.sys`，SHA256 一致；服务/过滤注册是**临时**的，
  退出即销毁，只剩那个 sys 文件）。两处会卡自动化：
  ①壳要提权（默认 UAC 策略在安全桌面弹框，需预提权 GameAuto 再拉启动器）；
  ②壳启动先跑 `nshm_patcher` 版本检查、还可能弹「启动器可更新」，`timeouts.launch`
  600s 就是给这些留的。提权进程对非提权查询不可见（CommandLine 全空、psutil 带
  attrs 会整条跳过），只按**进程名 + PID** 管树；要往壳里发合成点击，GameAuto
  必须管理员运行（UIPI）。⚠️ 启动器文件名是通用 `Launcher.exe`：接流程时禁入
  `close_flow_processes` / `window_process_names` 按名清理名单（见上蓝原
  2026-12-03 误杀教训），只按 PID 管理本轮进程树。
  **登录接管（2026-12-07 到主世界；12-08 按改版界面重写）**：
  `apps.Nshm.post_launch_ensure_main="nshm"` 时控制器在启动器拉起后调
  `nshm_launcher.ensure_game_main`，预算 **480s**（12-08 实测启动器→主世界
  约 324s，登录点击到主世界就占 3 分 12 秒，300s 会卡线）。顺序：
  ①`IsUserAnAdmin` 不满足直接失败（壳/本体都是提权进程，UIPI 静默吞点击，OCR
  空转没有意义）；②更新弹窗（独立顶层窗，标题含「可更新」）点「取消」按当前
  版本继续，最多 3 次；③壳主界面点**「闯荡江湖」**（12-08 起改名，旧版
  「进入游戏」保留兼容），每 6s 重试直到 `nshm.exe` 窗口出现；④本体按 OCR
  **页面阶段**推进：登录页只点中央「进入游戏」（页面上的「闯荡江湖」是装饰位，
  12-08 连点 14 次页面不动；加载页「进入游戏中」含子串，必须 exact 匹配）→
  加载页只等不点（`进入游戏中 xx%` + 资源版本）→ 选角页（`登录展示`/`资讯`）
  点右下角「进入游戏」→ **主世界用 HUD 锚点双帧确认**（`跳跃`/`冲刺`/`上马`/
  `承影` 命中 ≥2 个，连续 2 帧），不再把“登录按钮消失”当成功（加载页/选角页
  也会让按钮消失）。登录页没有「进入游戏」（需手机号/验证码）等 60s 后诚实
  失败；登录/选角各最多点 3 次，仍停原页面则失败并带最后一帧 OCR 摘要。
  进主世界后的「新活动速递」「邮箱邮件积压」提示**不代点**（「立即参与」会跳
  活动页，关闭 X 没有文字），留给后续日常流程。控制器已先拉过启动器；模块只在
  确认 `Launcher.exe` / `LootHoarder.exe` 都不存在时才按配置路径提权补拉一次，
  避免撞 Electron 单实例锁。回归 `tests/suite_nshm_login_20261207.py`（12-08
  用实机 OCR 帧重写：阶段判定 / 找点过滤 / 全链路 / 各失败收口）。
- 白荆：任意态 ESC 恢复到主界面（模板连续 5 帧）后才继续。
- 原神 / 崩铁：`enter_main_interface` 第一步先查主界面模板（派蒙 / 主界面图标），
  已在主界面连续 2 帧命中即快速通过，否则才点登录页。
- 暖暖：`nikki_calendar._run_flow_inner` 先 `_has_main`，确认不了就关游戏交给 whimbox。
- 绝区零：ZZZ_MONTHLY 原来直接从「点击进入游戏」开始 → 已在主世界会空点失败。
  现在流程配置 `start_from_main`（`绝区零-主界面-电台.png`）命中直接跳到第 3 步兑换。
- 异环：NTE_MONTHLY 原来固定走启动器 1-6 步 → 游戏已在运行会死等「开始游戏」。
  现在配置 `skip_steps_if_process`（`HTGame.exe` 在跑就跳过 1-4 步），
  「进入游戏」步骤改 `optional_if_missing`（已在游戏里没有该按钮就跳过）。

通用机制在 `foreground_flow_runner._resolve_start_guard`：
- 流程级 `start_from_main: {template, skip_to_step}`：主界面模板命中 → 从第 N 步开始。
- 流程级 `skip_steps_if_process: {process_name, steps}`：进程已在运行 → 跳过指定步骤。
新增游戏/流程时优先用这两个守卫，不要再写「假设从启动器开始」的步骤序列。

## 页面判定铁律（2026-11-04 用户定规，强制）

用户原话：「有奇想日历就在奇想日历界面？考虑问题这么不周全？你不会用判定法测一下
其他页面，有相同文本不就误判了吗？」

1. **禁止「页面上出现某个词就判成该页」**。同名词（晶石兑换 / 本月限购 / 背包 /
   商城 / 奇想日历）会在多个页面出现，必须至少满足一条：
   - 专属特征 + 最少证据数（≥2 个专属标记）；
   - 标题 + 内容双证据（如「晶石兑换」AND「本月限购」）；
   - 标题 + 区域限定（如背包只认左上角标题区，避开 ESC 菜单里的「背包」按钮）；
   - 模板匹配优先（连续帧），OCR 只作兜底。
2. **每个判定函数必须在 `tests/suite_page_judgement_policy.py` 登记表写明证据**。
   新增 `_is_*page` / `*_visible` 函数不登记 → 该测试直接失败；裸单关键词判定
   会被 AST 扫描拦下（登记过的专属词例外）。
3. **每个游戏的实际截图必须进页面判定矩阵**（`tests/suite_<game>_page_matrix_*.py`），
   正/负样本逐张断言互斥。模板见 `tests/suite_nikki_page_matrix_20261104.py`
   （17 张图 × 10 个判定，含 flow_failures 的真实失败现场）。
4. **新增截图必须存档**到 `data/artifacts/ref_<game>_<page>_<YYYYMMDD>.png`
   （运行失败现场在 `data/artifacts/flow_failures/`），并加入矩阵。
5. 已抓到的真实误判案例（别再犯）：
   - 「晶石兑换」→ 兑换页/弹窗被误判成搭配赛页；
   - 「本月限购」→ 共鸣商店被误判成晶石兑换页；
   - 「奇想日历」→ 主世界顶部图标栏被误判成日历页；
   - 「背包」→ 崩铁 ESC 菜单被误判成背包已打开（已加左上角区域限定）。

# Game Auto Agent Notes

This file mirrors important repository-level development notes inside the project so they are visible in the repo itself.
### 绝区零双链路 + 主界面检测 (重要, 2026-10-21)

**两条链路互不相干，别混**：
- **链路 A（每月一次）**：`ZzzMonthlyFlow` **已删除独立任务**（2026-11-01），现在由每日一条龙在绝区零日常跑完后自动触发 `_run_pending_monthly_flow` → `run_zzz_monthly_background` → `run_flow("ZZZ_MONTHLY")`（flow_configs.json）。exe 走 `exe_from_app: "ZenlessZoneZero"` 从 app_config 取游戏本体。
- **链路 B（每日一条龙）**：`execute_task("ZenlessZoneZero")` 直接拉 `OneDragon ScriptChainer Runner.exe --chain 1`，**不经过 ZZZ_MONTHLY**，进主界面由 OneDragon 自己的「进入游戏序章」节点完成；本项目只监控 `<DownRoot>\ZZZ\ZenlessZoneZero-OneDragon\.log\log.txt` 并用 `services/zzz_daily_parser.py` 出卡片。

**「点击进入游戏」≠ 进入主界面**：ZZZ_MONTHLY 第一步（OCR 点"点击进入游戏"）只过客户端登录界面，之后还要 loading（OneDragon 的状态文本：加载配置数据中/版本校对中/登录游戏服务器中/登录成功，最长各有时限）。2026-10-21 已在第一步后加第二步「等待进入主界面」：`wait_template` 等大世界特征——模板 `assets/templates\绝区零-主界面-电台.png`（52x52 右侧电台图标，**复制自 OneDragon `assets/template/normal_world/map/raw.png`，GPL-3.0 本地自用**）+ OCR 兜底「星期」（OneDragon 同画面文字特征，pc_rect 201,38-270,86）；**2026-11-03 改为快速失败**：单轮 timeout 100s、`on_fail: retry_prev`、最多回退 1 次（进入阶段整体约 4~5 分钟，不再 600s×3 傻等 40 分钟）。

**直连链路本体清理（2026-11-08）**：直连模式的进程链是 GUI → `OneDragon-Launcher.exe`（引导器，拉起链路后 ~50 秒自退）→ 安装目录自带 `.venv\scripts\pythonw.exe`（链路本体，跑 1~2 小时）。任务收尾的脚本快照 PID / 快照名都指向引导器——杀它等于空枪；顶层 `script_process_name`（pythonw.exe）会被快照名覆盖，是死配置；`pythonw.exe` 又在 `WRAPPER_PROCESS_NAMES` 里禁止裸名杀。11-08 09:21 实证：用户退 GUI 后链路"复活"自己跑完整条龙，把游戏留在功能菜单（#219/#220 的机制根源）。修法：`games/zzz.py` default_app 配 `cleanup_cmd_patterns`（`{"name": "pythonw.exe", "cmdline": "ZenlessZoneZero-OneDragon"}`，cmdline 走 `re.search`，特征串取安装目录名——解释器绝对路径必含它，与异环 ok-nte / 鸣潮 ok-ww / 终末地 ok-ef 同款机制），5 个杀点自动全覆盖：启动前清理 / 用户停止 / 监控超时 / 游戏退出收尾 / 脚本报错止损（补刀循环不受 `include_script` 门控）。**换机注意**：特征串依赖 script_tool_installer 按 repo 名装目录（`ZenlessZoneZero-OneDragon`），自定目录名装的话要同步改特征串；pythonw 实际命令行含不含该串以首次实跑日志为准。回归 `tests/suite_zzz_chain_cleanup_20261108.py`。

**周一迷失之地必挂的旧案（2026-10-12 ~ 11-02 四连，已随壳退役）**：链路 A 走 ScriptChainer 壳的时代，`config/script_chain/1.yml` 配 `run_timeout_seconds: 1200` + `kill_game_after_done: true`——整条链 20 分钟硬超时。周中迷失之地判「完成通关次数」0.02 秒跳过（OneDragon 自记账 `bounty_commission_complete`，跨周 `reset_for_weekly()` 清零），链路 ~10 分钟正常结束；**每周一 04:00 周重置后迷失之地真打**（extra_task=完成悬赏委托要刷满 8000 分，官方注释自认「耗时较长」），排在链路最后、前面 11 个日常应用已花 17-19 分钟 → 1200 秒一到壳强关游戏，OneDragon 截图时窗口没了抛 `RuntimeError('游戏窗口未就绪')`（pc_controller_base.py:172），迷失之地/层间移动/邦布商店/执行应用组全记「异常」，链路走不到「全部结束」。三个周一的游戏进程存活时间 19分45秒/19分50秒/19分48秒，精确卡在超时线上。**经验**：见到「游戏进程正常退出 + 运行时间精确等于某整数分钟 + 只在周 X 失败」，先查外部壳/定时器，别当游戏崩溃排查。直连后该杀手已不存在；项目侧 `monitor: 3600` 超时会强杀游戏+脚本（include_game=True），周一若再失败看日志「游戏监控超时」字样，预算不够再议调大（11-08 用户拍板先不动）。

**点击无反应（2026-11-03 实盘）**：ZZZ 标题页「点击进入游戏」(961,887) 连续 4 次点击无效，40 分钟画面没变，失败截图见 `data/artifacts/flow_failures/20261103_094242_ZZZ_MONTHLY_等待进入主界面.jpg`。对照 ok-script/OneDragon：它们对游戏统一用**后台 PostMessage**（WM_MOUSEMOVE + LBUTTONDOWN/UP，且先把光标移到目标再恢复），本项目原来只走 pyautogui 前台点击——游戏窗口被其他窗口盖住时，点击会落到覆盖窗口上。已加两个 step 级开关：`background_click`（基线点击方式）与 `click_fallback`（同一步确认失败后自动换另一种点击方式）；「点击进入游戏」配 `confirm_type: disappear`（10s 内文字不消失即判点击失败），点击前还会抬起 Alt/Ctrl/Shift/Win 防止修饰键卡住导致游戏吞点击。

**踩坑记录**：项目匹配器是 `cv2.matchTemplate` TM_CCOEFF_NORMED 灰度单尺度取全局最大值，**不支持 mask**——直接套 OneDragon 带背景的 raw.png 即可（图标图案对比强烈，1080p 自匹配 1.0），但阈值别高于 0.8；match_scales 已补 1.5/0.67 覆盖 2K/低分辨率渲染。验证脚本：`artifacts/test_zzz_monthly_main_screen_20261021.py`（配置静态）、`artifacts/test_zzz_main_screen_match_20261021.py`（合成图多尺度匹配 + 导入链）。主界面检测失败时 `record_failure` 会自动截图+OCR 快照落库，先看 `tools/flow_failure_report.py` 聚合再改。

#### 后勤商店采购（2026-10-21 接入；2026-11-01 清单定稿）

大世界之后链路（用户 2026-11-09 拍板纠错）：**按数字 1 左边的「·」/`~` 键（VK_OEM_3=0xC0）打开手机 → 手机菜单里点「后勤商店」→ 等「哨站后勤」页签出现 → `zzz_shop_buy` 采购 → 按 ESC 回主世界**。清单在 flow_configs.json 的 `shop_groups`，交互在 `runtime/zzz_monthly_shop.py`。

- **「丽都菜单」≠「丽都城募」（11-09 事故根因）**：前者是手机/快捷菜单（粉色「后勤商店 / 攻略」卡片，`绝区零-后勤商店入口.png` 模板就裁自这一页），后者是 NEW ERIDU CITY FUND 活动页。11-08 把两者混为一谈，加了「点击丽都城募」中间层；11-09 22:28 实跑取证停在活动页、步骤「点击后勤商店」4 轮全未匹配。ESC 功能菜单里同样没有后勤商店入口，整条旧链路作废。
- **按键与防假成功**：`press_key` 的 `key=oem3` 依赖 `foreground_flow_runner._SCANCODE_VK_ALIASES`（Unity 只认扫描码 `keybd_event`）。手机是 toggle 菜单，配置必须 `max_attempts=1`——重按会把刚打开的手机又关掉；配 `verify_texts=["后勤商店"]` 要求按下后 OCR 见到入口文字才算成功，没见就诚实失败、下次重试，绝不盲点。

- **2026-11-01 用户定稿清单**：哨站后勤 **音擎残芯×6 + 原装母带×2 + 日常业绩×10**；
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
- **买完必须退回主世界（用户原话「记得返回」）**：step 配 `exit_marker_template`（`绝区零-主界面-电台.png`）后，
  `_leave_shop_to_main` 先看主世界特征再按 ESC（最多 3 次），不会把游戏停在商店页。**没配就不退出**，
  测试里的自构造 step 靠这个避免触发真实按键。
- **音擎残芯 ≠ 音擎能源模块**：前者是拼图状「残芯」（500 币 / 限购 6），后者是 EXP 卡。2026-10-21 的悬案已结，
  模板 `绝区零-商店-音擎残芯.png` 在协会物资页最高分 0.608，不会串。

#### ZZZ 场景登记表：后台月/周任务的状态校正（2026-11-08，#219/#220 事故驱动）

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
  页签是「城募赠礼」）。用户拍板：点返回图标即可返回（ESC 也行）。登记表规则 2.5
  点左上红色返回箭头（窗口宽/高各 12% 区的中心，图标无文字 OCR 认不出只能按位置点），
  点完 OCR 复核页签词消失才算退出；图标点不掉按 ESC 兜底；两者都失败落证据返回。
  `_wait_loading_scene` 的可认领场景也补了活动页（logo 过场后直接落活动页时不再空等
  90s cap）。回归 `tests/suite_zzz_cityfund_exit_20261109.py` 15 项。
- **好友页登记（2026-12-01 09:08:59 取证，flow_failures #575/#576/#577）**：后勤商店
  步骤 3 模板误命中好友入口（历史成功坐标 (1360,597)，这次 (1629,770)），步骤配
  `confirm_type=none` 没拦住，点完停在手机「我的好友」页；步骤 4 等「哨站后勤」页签
  空等 6 分钟超时，紧接着邦布币流程进来仍在同页、场景校正 2 轮 unknown 直接失败。
  词表 `FRIEND_MARKERS`（我的好友/添加好友/寻找好友/好友数量/黑名单）任 2 词认领；
  用户 12-01 拍板这页 ESC 就退出：只按扫描码 ESC、不点任何坐标，按完 OCR 复核页签词
  消失才算数，两次不退落证据失败。回归 `tests/suite_zzz_friend_scene_20261201.py` 17 项。
  **12-02 更正退到哪**：ESC 只是「在手机内部后退」→ 回到**手机菜单**，不是大世界
  （好友列表本身在手机里），所以手机菜单必须一起登记，见下条。
- **手机菜单登记（2026-12-02 00:32:22 取证，flow_failures #596/#597）**：后勤商店
  步骤 3 失败时手机是开着的，邦布币流程的场景校正**没有这页的规则**，连续 2 轮
  unknown 就失败，还把手机开着扔给下一个流程（用户实拍那张 App 宫格截图即此现场）。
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
  ② 用用户 12-02 实拍的手机菜单帧重裁模板为 **120×100 单卡**（1242,548~1362,648），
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

#### 商店兑换每月采购：信号残响 / 余烬兑换 / 星尘兑换（2026-10-25 接入；2026-11-01 三游戏清单定稿）

用户 2026-10-25 需求：绝区零 主界面 ESC → 商城(24 HOUR) → 信源清单 → **信号残响**；崩铁 主界面 ESC → 商店 → 兑换商店 → **余烬兑换**；原神 主界面 ESC → 商城 → 尘辉兑换 → **星尘兑换**。三家都每月买点小东西；**2026-11-01 清单全部定稿：绝区零（加密/原装母带各 5）、崩铁（星轨专票/通票各 5 + 命运的足迹 2）、原神（纠缠/相遇之缘各 5）**；用户反复强调「一定要进入余烬兑换/信号残响」「一定要确认在星尘兑换（不能看到宗室长剑/宗室大剑/宗室猎枪/宗室秘法录/宗室长弓）」。通用实现是 `runtime/monthly_exchange.py`（action=`monthly_exchange`），三游戏差异全在 flow_configs 的 step 参数里；旧的 `zzz_signal_exchange.py` 已并入此模块（改名，不要再单建一份）。

- **接线位置**：ZZZ_MONTHLY 第 3 步（`等待进入主界面` 之后、`打开功能菜单` 之前）；HSR_MONTHLY 第 2 步，第 1 步同时改成 `starrail_enter_main`；新流程 `GENSHIN_MONTHLY`（第 1 步 `genshin_enter_main`、第 2 步星尘兑换）。**三个流程都没有独立任务入口了**（2026-11-01 用户要求删掉 `HsrMonthlyFlow/ZzzMonthlyFlow/GenshinMonthlyFlow`）：catalog 只剩 XM/CJ/Wool/Qoder，老配置里残留的 key 由 `launch_task_catalog.REMOVED_TASK_KEYS` 在 merge 时静默过滤。
- **清单位置**：`flow_configs.json → <流程>.steps[每月兑换].items`，项写法 `{"name", "template"?, "ocr_text"?, "count"?}`；没给模板/ocr_text 时用商品名做 OCR 定位。
- **月初自动随日常跑（2026-11-01 用户拍板，别再让人手动勾）**：`task_batch_runner._MONTHLY_FLOW_BY_APP`
  把 `HonkaiStarRail / ZenlessZoneZero / GenshinImpact` 映射到三个 MONTHLY 流程，批次里每个游戏
  **日常任务跑完之后**调 `_append_monthly_report` → `_run_pending_monthly_flow`，本月没买才启动，
  已买只读一次 `monthly_flow:<FLOW>` 标记直接返回（零窗口操作）。**两处出口都要接**：正常执行后 +
  「今日已完成，跳过」分支后（月初头几天日常早就跑完，不能因为跳过而漏买）。失败/异常只进 warnings，
  不拖垮当天一条龙，也不写月度标记 → 下一批自动重试。
  月度标记口径唯一：`background_template_runner.monthly_flow_meta_key()` / `is_monthly_flow_done()`，
  别在别处再拼一遍 key。
- **异环 NTE_MONTHLY（2026-11-01 用户新增）**：主界面 ESC → 二级菜单「商城」→ 左侧「集市兑换」→
  顶部「迷迭兑换」→ **质感骰子×5（限定抽卡道具）+ 三重钥匙×20**；**捏造骰子不换**
  （2026-11-01 16:06 用户明确去掉，别再加回来）。
  第 1-6 步直接复用 flow_configs 的 `NTE` 进游戏链路（开始更新/开始游戏/确定/启动确认/进入游戏），
  第 7 步才是兑换。**页签用固定比例坐标**（`tab_point_frac`）：RapidOCR 把「迷迭兑换」认成
  「迷送兑换」（conf 0.69），文字定位不可用；点完仍用 `tab_content_markers`（资深猎人攻略/无彩染剂/
  并肩达人/茫昧絮语）验证页面。**商品定位只有彩色模板（`color_match: true`）→ OCR 商品名
  （`ocr_text`）两道，item 级 `point_frac` 盲点已废除（2026-11-08：11-07 月初布局变化时旧坐标
  把捏造骰子买光）**；质感骰子/三重钥匙 11-07 起不在首屏，`item_scroll_search: true` 开翻页找
  （翻页定位同样走模板/OCR，找到哪屏算哪屏）。
- **异环「开始游戏」≠「进入游戏」（2026-11-04 实锤，两个按钮）**：
  `NTE` / `NTE_MONTHLY` 的步骤2「等待开始游戏」等的是**启动器**上的「开始游戏」，
  但异环更新完**游戏本体自己起来**，游戏本体登录页底部的按钮是「**进入游戏**」
  （用户 11-04 给的真实截图 `data/artifacts/ref_nte_enter_game_20261104.png`），
  两个按钮长得像、位置也不同 → 只等前者的后果：
  10:10 / 14:26 / 20:35 三轮全卡在步骤2，10:11 那次**空转 60 分钟**才失败（失败记录 #168，
  失败截图 `20261104_111109_NTE_MONTHLY_等待开始游戏.jpg` 就是游戏本体登录页）。
  - 实测：`异环-进入游戏.png` 在真实截图上 **0.961 @scale1.0**（模板没问题）；
    `异环-开始游戏.png` 只有 **0.430**、`异环-确定.png` 只有 **0.551**（这两个是启动器元素，
    游戏本体里根本没有）；RapidOCR 能读出「进入游戏」conf **0.72** @ (960, 931)。
  - 修法：步骤2 的 `target_text` 改成 **"开始游戏 / 进入游戏"**（模板命中启动器按钮，
    OCR 兜底命中游戏本体按钮，任一出现即就绪）；步骤3「开始游戏」与步骤4「确定」
    加 `optional_if_missing: true` 并把 timeout 压到 45s / 20s（当前版本没有这两个元素，
    原来白等 180s×4 + 45s×4 再失败）；步骤6「进入游戏」（点 `异环-进入游戏.png`）保留。
  - **通用教训**：「等某个按钮」时先确认按钮属于哪个窗口。启动器按钮 ≠ 游戏内按钮，
    两者同名/同义时，模板必须在**对应那个窗口**里找，OCR 兜底要覆盖另一种形态。
  - **2026-12-03 补盲区（11-30~12-03 四天同型复现）**：11-04 的「OCR 兜底命中游戏本体按钮」
    设计后来被 OCR 遮挡防护掐死——月商店永远紧跟日常游戏会话之后打开启动器，游戏会话触发
    更新标记（ok-nte 脚本 11-03 日志实锤：日常开启动器时按钮就是「开始游戏」无更新，月商店
    重开就变「开始更新」），点「开始更新」后补丁秒级应用、游戏自启全屏盖住启动器，窗口范围
    OCR 按「被遮挡 100%」拒绝识别（防把遮挡窗口文字当目标），步骤2 重新盲等 1200s×3（12-02
    失败取证图 `20261202_131515_NTE_MONTHLY_等待开始游戏.jpg` 就是干净的游戏登录页）。
    修法：步骤2 配 `switch_window_to_process_on_appear: "HTGame.exe"`——等待循环每轮探测该
    进程，出现即把流程窗口锚切到游戏窗口（runner `_follow_process_window`），模板/OCR 直接
    对着游戏窗口做。**通用教训升级**：等「另一个窗口的按钮」时，锚也要跟着换——遮挡防护会
    挡住「透过 A 窗口区域看 B 窗口内容」的老路，正确做法是把锚切到 B。另注：12-01 的置顶 +
    WGC 兜底救不了这种场景（置顶压不过全屏游戏；窗口 WGC 对被全屏游戏盖住的窗口
    CreateForWindow 拿不到 item——生产 12-02 全天 1821 条窗口会话全失败零成功，而
    ok-nte 脚本对可见的同一启动器窗口 WGC 成功），与并行加入的 `skip_steps_if_process`
    （流程启动时游戏已在跑则跳过启动器步骤）互补：前者管「等待期间自启」，后者管「启动时已在」。
- **异环月商店「进游戏后找不到商城入口」（2026-12-04 实锤，差一步型）**：12-03 的切锚修复
  生效后（11:48:59 锚切 HTGame.exe、11:50:38 点「进入游戏」进主城），11:52 步骤7 仍报
  「未找到主菜单「商城」入口」（#656）——取证图里手机菜单开着、「商城」按钮清晰可见
  (1436,531) conf 1.00。逐帧还原（11:50:57~11:52:05 的 OCR 日志）：点完「进入游戏」进城要
  加载 → 第 1 轮搜索在加载画面空转、ESC 被吞；加载完弹「获得物品（点击空白区域关闭）」
  登录奖励浮层 → 第 2 轮整窗 OCR 只剩浮层几行字、ESC 把浮层关掉（ESC 对这类浮层是逐层
  语义：先关浮层、再按才开菜单）；第 3 轮搜的还是主城 HUD（菜单没开）→ 第 3 次 ESC 刚把
  手机菜单打开，MENU_ATTEMPTS 恰好用完，**最后一次 ESC 之后没有搜索**，直接判失败。
  修法（`monthly_exchange._open_exchange_page`，五家月商店共用）：① 每轮搜索前窄口径检测
  登录浮层（`LOGIN_POPUP_MARKERS=获得物品/点击空白区域关闭`，刻意不含裸「获得」防主世界
  任务文案误触），命中即复用 `_dismiss_reward_popup` 点右下角空白（11-05 实机验证的异环
  浮层关闭路径）；② 循环耗尽后**补搜最后一轮**（必然已按过 ESC，`shop_entry_point_frac`
  兜底一并启用；NTE 刻意不配该键——OCR 对菜单「商城」conf 1.00 够用，宁缺毋滥）。
  **通用教训**：「重试 N 次、每次失败后按一个键改变界面」的循环，最后一次按键的效果永远
  不会被看到——循环结束后要么补一次搜索/确认，要么把按键移到搜索之前。

- **绝区零邦布币商店 ZZZ_BANGBOO_MONTHLY（2026-11-15 用户新增）**：主界面 → `zzz_enter_main`
  场景校正 → ESC → 商城(24HOUR) → 信源清单 → **邦布币** 页签，**只买邦布券×5**
  （月剩余 5，50% 折扣单价 20 邦布币；特邀帮手礼盒/浓缩型冷却液/邦布系统控件/玛瑟尔改装原件
  **不买**——用户 11-15 拍板，这四件只当页签特征指纹）。页签走内容优先路径：
  `tab_content_markers` 四件本页独占商品任一命中即放行购买（**礼盒卡片名是「特邀帮手」**，
  OCR 子串会被书名号断开，特征词不能写整名）；`tab_point_frac [0.8153,0.1483]` 从 11-15 实机
  截图实测（黄色页签中心 1564.5,160 @1919x1079），`tab_between_texts ["信号残响","母带兑换"]`
  中点兜底。`forbidden_texts` = 邻页独占商品（储值电卡/硫磺石/燃狱齿轮/嵌合编译器/啜泣摇篮/
  嚼泣摇篮/原装母带/加密母带）第二道闸。商品模板 `绝区零-商店-邦布币页-邦布券.png` 从实机截图
  裁**图标区**（120×108，避开 50% OFF 角标——折扣可能随版本变化；物流店的
  `绝区零-商店-邦布券.png` 是协会物资页裁片，图案不同不混用）。
  参考图 `data/artifacts/ref_zzz_bangboo_coin_20261115.png`。
  **为什么独立第三条流程**：邦布券买满后整卡消失（同母带口径），塞进 ZZZ_MONTHLY 共用标记的话
  任一步失败后的重跑会因先跑的那步商品消失而永久失败、后一步永远轮不到。挂
  `_EXTRA_MONTHLY_FLOWS` 第 2 条（后勤之后）、独立 `monthly_flow:ZZZ_BANGBOO_MONTHLY` 门控，
  `close_process_on_finish: true`（ZZZ 月流程槽最后一个任务，跑完关游戏）。
  回归 `tests/suite_zzz_bangboo_monthly_20261115.py`（配置镜像/接线/重跑语义桩）。

- **彩色模板匹配 `color_match`（2026-11-01 新增，默认关闭）**：`_match_template_cv2_once(..., use_color=True)`
  → `_locate_template_in_window` / `_locate_template_on_screen` / `zzz_monthly_shop._locate` 全链透传；
  step/item 配 `color_match: true` 才开。意义不是"灰度认不出目标"，而是**目标消失后会误认隔壁同类图标**：
  异环质感骰子（红）与捏造骰子（蓝）灰度互匹配 **0.976**，红骰子撤架后灰度仍指向蓝骰子那块
  （继续点 → 点错商品），彩色只有 **0.689**，直接判定"已消失"。实测颜色：红 B67/G73/R153、蓝 B108/G96/R104，
  灰度均值 95.9 vs 99.5 —— 灰度公式对红蓝权重太低，这是根因。
  代价：单次匹配慢 2~3 倍（模板小，无感）；彩色模式下**跳过 pyautogui.locate 兜底**（它只认灰度）。
  换机器有渲染色差时下调阈值即可，互匹配 0.689 给了 0.16+ 余量，别把阈值压到 0.85 以下。
- **比例坐标 `point_frac` / `tab_point_frac`**：跟着窗口尺寸走（换分辨率不失效），但**游戏改版布局变了
  必须重新量**（对截图跑 OCR 拿文字框、再用 `cv2.matchTemplate` 自匹配 1.0 校验）。
  只负责"点哪里"，验证一步都不能省：页签靠 content_markers，商品靠「购买」弹窗（点空会暴露成 NO_POPUP）。
  **item 级 point_frac 已废除（2026-11-08）**：商品购买定位只有 模板 → OCR 商品名 两道
  （详见 07-operations「商店采购禁盲点铁律」）；页签/入口类 `tab_point_frac`/`shop_entry_point_frac`
  保留（有内容校验兜底，点错不花钱），崩铁自塑尘脂合成链路有自己的校准闭环不受限。
- **测试绝对不能真跑月商店流程（2026-11-01 误触，血的教训）**：`_MONTHLY_RUNNERS` 是模块加载时
  绑定的函数对象字典，`patch.object(task_batch_runner, "run_xxx_monthly_background")` **不影响字典
  里的引用**，测试会真的启动游戏并清理进程——当时把 `StarRail.exe` / `ZenlessZoneZero.exe` 一起
  列进了终止名单。一律用 `patch.dict(tbr._MONTHLY_RUNNERS, {flow_key: fake})`。
- **「没看到商品」按"有没有买到过"分两段收口（2026-11-08 起，异环 11-07 事故后修）**：商品到月
  上限后商店直接不展示，**买到一半后消失 = 买满隐藏**，`ITEM_MISSING`（模板 + OCR 都定位不到）
  维持"已购买"口径不算失败；**一件都没买到就看不到 = 布局变化/加载异常，判失败、不写月度标记**
  （旧口径 11-01「看不到=已买过」在布局变化时会把 0 命中写成「3/20 按已购买处理」，已废）。
  两个采购实现共用 `zzz_monthly_shop.ALREADY_BOUGHT_REASONS`（`已达上限或无弹窗` /
  `页面上没看到该商品，按已购买处理`），`monthly_exchange` 直接 import 同一常量，**别各写一份**。
  真失败：配置错（模板缺失且无 OCR）、一件没买到且定位不到、确认后弹窗不关、用户停止。
  每件都买到过、之后整张清单全部消失时按已买完处理，仍打一条 WARNING
  （`清单 N 项全部未在页面上出现…请检查模板/OCR`）便于事后排查。页签内容强校验
  （`tab_content_markers`）是这条口径的前提：先确认页面对，再说商品看不到。
- **截图证据（2026-11-01 用户要求）**：`runtime/monthly_shop_evidence.py::capture_shop_evidence`
  在采购前 / 采购后各抓一张窗口截图（宽 960、JPEG q72），存
  `data/artifacts/monthly_shop/<YYYYMMDD_HHMMSS>_<流程>_<阶段>.jpg`，并往同目录
  `index.jsonl` 追加一行 `{ts, flow, stage, file, summary}`，不打开图片也能知道买了几件。
  **长期保留，不挂到 flow_failures 的 14 天清理**（每月只跑一次，占不了空间）。
  三条硬约束：截图失败只记 debug（绝不能影响采购）；窗口取不到区域时直接跳过、
  **不退化全屏**（会把用户桌面存进证据目录）；`grab_screen` 的 region 是
  `(left, top, width, height)`，不是 win32 的 `(left, top, right, bottom)`，换算错会截偏。
  失败场景的截图仍走 `flow_diagnostics.record_failure`（flow_failures + 结构化落库）。
- **空清单语义（当前状态）**：items 为空 → 只记一条「待定」日志并直接返回成功，**不按 ESC、不点开商店**；绝区零后面的后勤商店采购照常跑。别把空清单改成报失败，否则每月流程白挂。
- **页签强校验（对应「一定」）**：
  - **有专属商品可查时以页面内容为准（2026-11-01 用户指出视觉判据不可靠）**：step 配
    `tab_content_markers` 后，进入后必须 OCR 到这些专属商品（原神星尘页的摩拉/嬗变之尘/
    并生嵌合胞/嵌合种），看不到就整步失败、不购买；购买前再复核一次。这比“选中态模板/
    亮度”硬。原神已改用这条，`tab_template` 置空。
  - 无内容标记的游戏（绝区零/崩铁）才用未选中态模板消失 / 亮度确认：
    页签模板一律裁「未选中态」；点完必须等模板消失（= 变选中态）才算进入成功，点两次仍在 → 整步失败，**不进入购买**。
  - 进来时模板就不命中（上次已停在该页签 / 模板失效）：用「页签中心亮度」确认选中态（实测 1919x1079：绝区零选中 145 vs 未选中 78；崩铁 188 vs 53，阈值默认 110；**原神 186 vs 未选中 104/114 → 必须用 150**，原神页签栏底色本来就亮，用 110 会把「原石购买」误判成已选中）。不够就点一次再测；亮度读不到或仍不够 → 失败，**绝不放行到购买**。
  - 崩铁「余烬兑换」会被 RapidOCR 认成「余煨兑换」（conf 0.60，实测）→ 目标文字 OCR 不可靠，step 配 `tab_between_texts=["星芒兑换","星尘之礼"]`，认错时取两者中点（(441,132)/(889,132) → (665,132) 正好是余烬兑换）；原神同理配 `["星辉兑换","原石购买"]`（中点 (898,127) = 星尘兑换）。
- **错页签拦截（绝区零信号余波商品 / 崩铁五星光锥 / 原神宗室武器）**：`forbidden_texts` 在进入页签后、购买前做一次全窗 OCR，命中任意词即失败不买。
  - 绝区零：信号余波的「硫磺石 / 燃狱齿轮 / 嵌合编译器 / 啜泣摇篮」（用户 2026-10-25 要求屏蔽）。**RapidOCR 把「啜泣摇篮」认成「嚼泣摇篮」**（conf 0.61，实测），配置里两个写法都列，别只留正确名导致拦不住。
  - 崩铁：星芒兑换的五星光锥「银河铁道之夜 / 时节不居 / 但战斗还未结束 / 无可取代的东西 / 以世界之名」**一定要消失**（用户 2026-10-25 原话），实测这五个名字在 1919x1079 截图上 conf 0.74-0.87 全部可识别；截图里还能看到「制胜的瞬间 / 如泥酣眠」，用户只点名五件，**别自行加词**（要加先问）。
  - 原神：宗室长剑/大剑/猎枪/秘法录/长弓（星辉兑换页实测 conf 0.71-0.81 全部可识别）。
  - OCR 失败只告警不拦截（页签模板/亮度已是第一道闸）；拦截只在「有商品要买」时执行，空清单不打开商店。
- **导航定位**：绝区零商城入口走模板 `assets/templates/绝区零-商城入口.png`（24HOUR 图标，主菜单 1.000 / 商城页 0.476）+ OCR「商城」（0.67）；「信源清单」纯 OCR（黄色选中行与其它导航行同款，模板区分度不够，选中态 OCR 0.73）；页签模板 `绝区零-信号残响页签.png`（1.000 / 主菜单 0.555）+ OCR「信号残响」（0.71-0.80）。
- **绝区零信号残响清单（2026-11-01 用户确认）**：抽卡道具 **加密母带 ×5、原装母带 ×5**
  （月剩余 5/5、单价 90，合计 900）；储值电卡/芯片/认证章一律不买。
  **信号余波页也有同名母带**（2026-10-25 旧参考图实测：加密母带/原装母带都在），
  不能用商品名判页签：`tab_content_markers=["储值电卡"]` 做内容强校验（储值电卡只在
  信号残响页，OCR 0.80；信号余波页没有），看不到就整步失败、不购买，购买前再复核；
  原页签模板/亮度保留作无内容标记时的兜底；硫磺石等 `forbidden_texts` 仍作第二道闸。
  确认模板 `assets/templates/绝区零-商店-确认.png` 在新弹窗上 1.000、无弹窗商店页 0.659
  （生效阈值 0.8）。参考图 `data/artifacts/ref_zzz_signal_resonance_20261101.png` /
  `ref_zzz_signal_resonance_dialog_20261101.png`。
- **崩铁左侧导航必须限定区域**：「兑换商店」同时出现在顶层面包屑 (153,80) 和左侧导航行 (170,382)，全窗 OCR 先命中的是面包屑（点了无效），所以配 `nav_region_frac=[0.0,0.18,0.2,0.95]`。商店入口只有 OCR「商店」（菜单格 (1322,408)，0.67），没裁模板。
- **崩铁余烬兑换清单（2026-11-01 用户确认）**：抽卡道具 **星轨专票 ×5 + 星轨通票 ×5 +
  命运的足迹 ×2**（买满可兑换 5/5、5/5、2/2；单价 90/90/60，合计 1020）；信用点/
  冒险记录/凝缩以太/遗失碎金/四星光锥一律不买。**星芒兑换页也有星轨专票/通票/命运的
  足迹**（2026-10-25 旧参考图实测），不能用商品名判页签：`tab_content_markers=["信用点"]`
  做内容强校验（「信用点×10000」只在余烬页，OCR 0.83；星芒页没有），看不到就整步失败、
  不购买，购买前再复核；原页签模板/亮度保留作无内容标记时的兜底；五星光锥
  `forbidden_texts` 仍作第二道闸。确认模板 `assets/templates/崩铁-兑换确认.png`（用户 2026-11-01
  弹窗截图底部白色「确认」按钮，367x70）在弹窗上 1.000、无弹窗商店页 0.636/0.661
  （生效阈值 0.8）。参考图 `data/artifacts/ref_starrail_ember_20261101.png` /
  `ref_starrail_ember_dialog_20261101.png`。
- **崩铁戏言成真版本商店（2026-11-12 用户新增，`HSR_VERSION_SHOP`）**：常驻商店新页签
  「戏言成真」（未熄的虹辉兑换，随版本重置可兑换次数），只买金品质三件 **自塑尘脂×1（1200）
  + 遗器残骸×100×2（120）+ 孤星明尘×100×2（100）**，每期合计 1640 虹辉；紫品质/信用点
  不买。导航与余烬兑换同窗（ESC → 商店 → 左侧兑换商店 `nav_region_frac` → 顶部最右页签），
  复用 `monthly_exchange` 引擎同款确认弹窗/退出/取证。三个判据坑：
  ① **tab_content_markers=["自塑尘脂","孤星明尘"]**——信用点两页都有不能当判据（余烬页
  教训同款）；forbidden_texts 沿用五星光锥五件防落光锥呈现页；
  ② **故意不配 tab_template**：用户截图只有选中态（白字+下划线），引擎模板路径要求
  **未选中态外观**（点击后 `_wait_gone` 等模板消失），裁选中态会破坏协议——内容优先
  路径（`_select_tab`）完全绕开模板，OCR「戏言成真」失败时的校准杠杆是补
  `tab_point_frac≈(0.605,0.157)`（页签/入口比例坐标有内容校验兜底，属禁盲点铁律允许范围）；
  ③ 与余烬兑换（HSR_MONTHLY，2026-11-04 停用交三月七）**互不影响**：每 42 天/版本周期
  一刷的节奏用独立 `version_cycle:HSR_VERSION_SHOP` 门控（见 07-operations），不串用
  自然月的 monthly_flow 标记。参考图 `data/artifacts/ref_starrail_xiyan_20261112.png`
  （1919x1079，页签文字中心 ≈(0.605,0.157)）。**未实机验证**：页签 OCR/确认弹窗复用/
  商品卡定位按首跑证据图校准。回归 `tests/suite_hsr_version_shop_20261112.py`。
- **原神定位**：商城入口 OCR「商城」（ESC 菜单 (196,455)，0.67，没裁模板——左侧面板背景固定，OCR 够用）；左侧「尘辉兑换」OCR（(130,434)，0.74，只有选中态截图，不做模板）；页签模板 `assets/templates/原神-星尘兑换页签.png`（1.000 / ESC 菜单 0.579）+ OCR「星尘兑换」（0.80）。
- **原神星尘清单（2026-11-01 用户确认）**：只买抽卡道具 **纠缠之缘 ×5、相遇之缘 ×5**
  （本月剩余 5/5、单价 75，合计 750 星尘）；冒险家的经验/精锻用魔矿/摩拉/嬗变之尘/
  并生嵌合胞/嵌合种一律不买。确认模板 `assets/templates/原神-兑换确认.png`（用户弹窗截图底部
  蓝色「兑换」按钮，330x80；弹窗标题「兑换物品」、数量默认 1、「本月剩余数量:5」、
  「消耗 75」、「取消/兑换」）。参考图
  `data/artifacts/ref_genshin_{main,esc_menu,shop,stardust,stardust_dialog}_20261101.png`。
- **原神页签判据（2026-11-01 修正）**：**不要**用选中态模板/亮度判断星尘页——实测
  未选中态模板在已选中页仍有 **0.854**（旧阈值 0.85 会误判），拉阈值只是打补丁，
  用户明确指出“视觉天然容易混”。改为 `tab_content_markers=["摩拉","嬗变之尘",
  "并生嵌合胞","嵌合种"]`：进入后必须 OCR 到星尘专属商品，看不到就整步失败、不购买；
  购买前再复核一次；`tab_template` 已置空，`tab_selected_brightness` 只留作没有内容
  标记时的旧流程兜底。宗室武器 `forbidden_texts` 仍保留作第二道闸。实测：星尘页命中
  摩拉/并生嵌合胞/嵌合种（conf 0.78-0.83），星辉页（2026-10-25 旧参考图）一个都不命中。
- **原神启动路径（exe_from_game）**：`apps.GenshinImpact.launcher` 是 BetterGI（一条龙脚本），**不能给每月流程用 exe_from_app**（会启动 BetterGI 而不是游戏）。新增 flow 字段 `exe_from_game`，从 `apps.<key>._discovery.game_exe_path` 取游戏本体（`_resolve_exe_path` 里实现），GENSHIN_MONTHLY 用 `exe_from_game: GenshinImpact` → YuanShen.exe。**不要**再走 GenshinLauncher 的 `exe_path` 硬编码，也不要把它加进「路径配置」的 launcher 列表（那会改坏 BetterGI 启动路径）。
- **购买交互未实跑**：复用后勤商店 `zzz_monthly_shop._buy_once`（新增 `label` 参数只为日志前缀），即「点商品 → 确认 → 确认按钮」。绝区零信号残响沿用 `assets/templates/绝区零-商店-确认.png`；原神/崩铁均已补齐确认模板（2026-11-01 用户弹窗截图：`assets/templates/原神-兑换确认.png` / `assets/templates/崩铁-兑换确认.png`）。
- **退出**：买完先查 `exit_marker_template`（绝区零主世界「···」/ 崩铁主界面图标 / 原神派蒙图标），看不到才按 ESC，最多 3 次；先查再按是防止多按一次又把主世界切回菜单。未确认回到主界面只在摘要里标注，不单独判失败。
- **月度门控在流程层**（`background_template_runner._run_monthly_flow` 的 `monthly_flow:<KEY>`）：本月流程已跑过再补 items，需要手动重跑，不会自动补。
- 回归：`tests/suite_monthly_exchange_20261025.py`（三游戏：空清单/完整链路/已在菜单/已达上限/页签缺失/商品定位失败/停止/回不到主世界/确认模板缺失/页签已选中/区域导航/页签未切换必须失败/亮度读不到必须失败/原神错页签拦截必须失败/原神清单与确认模板 + **绝区零清单（加密/原装母带各 5）与储值电卡内容校验** + **崩铁清单（星轨专票/通票各 5 + 命运的足迹 2）与信用点内容校验** + 原神内容强校验（星尘页有摩拉、星辉页没有）+ 三游戏「外观已选中但无内容标记必须失败、零购买」+ 三游戏内容标记/确认模板真图分离度 + 配置与独立任务静态）、`data/artifacts/test_monthly_exchange_templates_20261025.py`（三游戏真图模板正反向 + RapidOCR + 面包屑陷阱 + 选中态亮度夹逼 + 原神宗室武器可识别，参考图 `data/artifacts/ref_{zzz,starrail,genshin}_exchange_{menu,shop}_20261025.png`）。插入新步骤后 `test_zzz_monthly_main_screen_20261021.py` 的步骤数/序号同步改为 7 步。
### 鸣潮启动器更新流程 (重要, 2026-10-16)

- 鸣潮官方启动器**有游戏更新时右下角按钮从「进入游戏」变为「更新」**（同位置青色渐变按钮，只文字不同）。`flow_configs.json` 的 `WuwaLauncher` 流程已加 4 步：①「游戏更新」click_template `assets/templates\鸣潮-更新.png` + `optional_if_missing: true`（无更新跳过，timeout 8s）②「等待更新完成」wait_template `鸣潮-进入游戏.png`（timeout 3600s，下载完按钮变回进入游戏）③「进入游戏」④ wait_process
- 两个按钮模板**灰度互不混淆**（同场景匹配 1.0，交叉 0.625 < 阈值 0.8），裁模板用 HSV 青色分割定位右下角按钮
- `optional_if_missing` 的语义是 **timeout 到点才跳过**（循环内搜到即 break），所以"检测某状态不存在"的步骤 timeout 要短（8s），否则无更新时每次空等
- 下载中按钮若变「更新中 xx%」导致更新模板失配 → optional 跳过 → wait_template 等「进入游戏」回来即可，流程不会卡死
### 鸣潮启动链 (重要)

- `apps.WutheringWaves.prelaunch_flow = "WuwaLauncher"`：跑鸣潮任务时先执行
  `flow_configs.json` 的 `WuwaLauncher` 流程（启动官方启动器 launcher.exe →
  模板/OCR 点击「进入游戏」→ wait_process 等 `Wuthering Waves.exe` 出现），
  **完成后才启动 ok-ww**。机制由 `automation_controller._run_prelaunch_flow` 提供。
- 启动器进程：launcher.exe 启动后主进程是 `launcher_main.exe`（PID 不同），
  窗口跟随靠 `window_title_keywords`（['wuthering','waves','鸣潮','launcher']），
  不要只依赖启动 PID。
- launcher 最小化到托盘时 `ShowWindow(SW_RESTORE)` 需要**同完整性级别**（GUI 以管理员
  运行才能恢复管理员的启动器窗口）。非管理员进程恢复无效会表现为"模板一直匹配不到"。
- WuwaLauncher 开了 `enable_ocr_fallback=true`（OCR 找「进入游戏」兜底），
  模板分辨率与实际屏幕不符时靠它救。
- **2026-11-04 起可选模块模式**：`apps.WutheringWaves.module_mode.enabled=true`
  时，WuwaLauncher 之后不再启动 `ok-ww.exe`，而是启动常驻 headless runner
  （`tools/okww_module/runner.py`，ok-ww bundled python）并调度 `DailyTask`。
  运行时固定 `data/okww/src`（v3.7.17），`configs` 用 junction 指向现有安装；
  旧链路保留，改回 false 即回滚。输入节流和验收口径见
  `docs/鸣潮自动战斗脚本编写流程.md` 第 13 节。
  **退出回收（2026-11-17 补，11-16 深夜漏杀实锤）**：runner 常驻等待重连、
  控制端退出不自杀——GUI 退出钩子原来只置停止标志，空闲 runner 会以无窗口
  后台 python 形态一直挂着。现 `AutomationController.shutdown_module_runtime()`
  （停当前会话 + 扫杀孤儿）由 `gui._cleanup_on_quit` 显式调用；回归
  `tests/suite_module_runtime_shutdown_20261117.py`。
  **runner 空闲自杀（2026-11-28 补）**：退出钩子只在 GUI 正常退出时跑，GUI 被强杀/
  崩溃时孤儿扫杀也不执行——11-28 实锤 PID 8448 在客户端断开、任务停掉后还挂了一整晚。
  现 runner 自己判断「无控制端连接 + 无任务在跑 + 空闲 ≥ `IDLE_EXIT_SEC`（默认 120s，
  环境变量 `GAMEAUTO_OKWW_IDLE_EXIT_SEC` 可调）」就收摊；有任务时永不触发。回归
  `tests/suite_okww_runner_idle_exit_20261128.py`。
- **GUI 内置 ok-ww 开关（2026-11-19）**：鸣潮专项页顶部「内置 ok-ww」开关用内置副本的
  `data/apps/ok-ww/python/pythonw.exe main.py` 直启 GUI 引擎（同 `start-ok-ww-direct.bat`，
  不走 ok-ww.exe 管理器、不触发 UAC/自动更新），关闭开关结束该 pythonw 进程。只认
  项目 `data/` 下的副本（当前 `data/okww/ok-ww-v3.8.3`；外置安装被忽略）；一条龙运行中禁用；子进程
  PYTHONPATH 剥离项目 `src`（沿用 2026-11-16 的 onnxocr 坑护栏）。回归
  `tests/suite_builtin_okww_gui_20261119.py`。
- **收尾必须清理官方启动器（2026-11-15 事故固化）**：官方启动器 launcher.exe
  （主进程 launcher_main.exe，装**独立目录**）在鸣潮任务收尾后残留，会自我
  激活拉到前台遮挡下一个游戏——09:27 鸣潮收尾杀漏 → 09:35:20 暖暖启动时
  「窗口归属不符已跳过: launcher_main.exe 标题=鸣潮」→ 09:35:38 暖暖游戏窗口
  「被遮挡约 100%」失败（11:08 重试成功只是启动器已被关掉的时序运气）。
  根因：`_kill_related_processes` 清单来源里 config["launcher"]（鸣潮没配）、
  `cleanup_processes`（没配）；`_sweep_post_close_launcher_once` 三路候选
  （launcher 键 / `close_launcher_processes` / **游戏目录扫 \*launcher\*.exe**）
  全空——启动器不在游戏目录，第三路天生扫不到；`_cooldown_before_next_task`
  的冷却期扫杀是死代码无调用点。修法：`games/wuwa.py` default_app 配
  `cleanup_processes` + `close_launcher_processes` 双键（launcher.exe /
  launcher_main.exe）——前者任务各杀点（含启动前预清理，时序在 prelaunch
  之前安全）立即杀，后者收尾 4s 轮询扫杀覆盖延迟弹出。回归
  `tests/suite_wuwa_launcher_cleanup_20261115.py`。**同款排查提示**：其它
  用独立目录官方启动器的游戏（暖暖 xstarter.exe 等）如有同类遮挡事故，
  照此配两个键即可。
### 鸣潮海市兑换（残振珊瑚）随版本买满（2026-12-06）

- **导航**：主世界 ESC → 终端（图标网格）「商城」→ 左侧「海市兑换」→ 顶部「残振珊瑚」。
- **买什么（用户口径）**：三件 -46% 里只买两件金色限定——浮金波纹（角色活动唤取）
  + 铸潮波纹（武器活动唤取），各限购 7、单价 70（原价 128），买满共 980 残振珊瑚；
  唤声涡纹是常驻唤取道具，不买。注意「余波珊瑚」页还有同名的 8 珊瑚常规兑换，
  页签点错就会买错东西。
- **刷新节奏：随版本重置，不是自然月**（页面底部「部分商品限购次数将随新版本
  更新重置」）。故走 version_cycle 门控 `version_cycle:WUWA_VERSION_SHOP`，
  不接 `monthly_flow`——月度标记在「一个月跨一个版本」时会把新版本份额误判成
  本月已买。4.0「永明的烬焰」2026-12-22 开服；商店里那批 -46% 的下架倒计时
  （截图 14天20小时）约 12-21 中午，比开服早一天，别等到版本日才买。
- **引擎细节**：页签用内容强校验（调频仪/高级共鸣促剂/中频蚀语声核），
  **不能**用浮金波纹/铸潮波纹当判据（两个页签同名）；不配 `tab_template`（截图只有
  选中态，引擎协议要未选中态）；导航区 `y` 下限 0.30 排除左上角同名「海市兑换」标题；
  弹窗先点 MAX 再「确认」，剩余数用「限购：x/7」口径（`_REMAIN_PATTERNS` 里排在
  「本月限购」之后，「不限购」不会误命中）；`window_process_names` 禁止写通用
  `launcher.exe`（收尾按名清理会误杀别的启动器）。
- **进入阶段**：登录/加载期单按一次 ESC 是空按，用 `press_key` + `verify_texts:["商城","终端"]`
  循环等终端真的出来，再交给 monthly_exchange，否则三次 ESC 一过就判「未找到商城入口」。
- **登录页确认（2026-12-06 #685 实锤）**：点完启动器「进入游戏」后客户端进程起来了
  却可能停在登录页底部「点击连接」（本次登录态没延续/服务器要重新验证），旧流程直接
  进 ESC 循环，12 轮全空判「主世界就绪」失败（取证
  `flow_failures/20261206_184431_WUWA_VERSION_SHOP_主世界就绪.jpg`）。修法：等进程与
  ESC 循环之间插一步 `click_template`——模板 `wuwa/login_click_connect.png` **裁自该
  失败帧** (505,858)-(805,906) 按钮横幅（300x48，同帧自匹配 1.000、其余位置最高
  0.421，OCR 兜底「点击连接」conf 1.00；失败取证帧可以直接当模板源，帧是全窗口截图
  不是裁好的模板图），`optional_if_missing=true`（登录态留存时没有这个按钮，等 60s
  就跳过，正常路径零影响）+ `confirm_type=disappear`（点完按钮必须真的消失，点空
  重试两次耗尽后诚实失败落取证，绝不假装进了游戏）。
- **窗口锚点必须切到游戏本体（2026-12-07 三连败实锤）**：「游戏启动确认」这步必须
  `switch_window_to_process: true`。启动器点完「进入游戏」会把画面让给全屏客户端，
  启动器窗口（1308x784 @306,124）留在原地；锚若还停在启动器上，`WindowFromPoint`
  网格采样会 100% 命中游戏窗口（日志报「被遮挡约 100%」），退到窗口级 WGC 抓启动器
  又只有全黑帧 → OCR 防护按铁律拒绝识别 → 「登录页确认」白等 60s 被 optional 跳过、
  后续 ESC×12 全盲（09:45 / 12:02 / 12:07 三连败，12-08 又四连败
  09:10 / 12:14 / 12:20 / 12:39）。
- **切锚目标必须是 `Client-Win64-Shipping.exe`，不是 `Wuthering Waves.exe`（2026-12-08
  实锤）**：`Wuthering Waves.exe` 只有 487KB，是拉起 UE 客户端的启动壳、从不持有窗口；
  真正承载游戏窗口的是 `Client\Binaries\Win64\Client-Win64-Shipping.exe`（166MB）。
  12-07 的修法把切锚进程名写成了启动壳，日志每次都是「目标进程已出现，但未找到可见
  窗口」，锚一直留在启动器上——四连败取证图全是 1308x784 的启动器裁切（画面内容是
  盖在上面的游戏登录页）。配套：`switch_window_timeout_sec: 180` 放宽切锚窗口等待
  （旧硬上限 45s 对首次启动不够）；第 5/6 步再配
  `switch_window_to_process_on_appear: Client-Win64-Shipping.exe` 做兜底，窗口晚出现
  也能在步骤循环里接管。**WuwaLauncher 只到「进入游戏」为止，那里保持 false 是对的，
  别照抄过来**。切锚后每轮 `_refresh_flow_window` 还会按标题+面积纠偏到游戏主窗口，
  不用额外定坐标。
- 回归 `tests/suite_wuwa_version_shop_20261206.py`（含「游戏启动确认必须切锚」断言）。**未实机验证**：坐标与模板按
  2026-12-06 用户截图定标，首跑看商店证据图/日志校准。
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
- 模板来源：whimbox 2.5.6 `IconPageMainFeature` 二值化裁剪（GPL-3.0 本地自用）；
  36x30，左下角 (48,989)@1920x1080，合成背景匹配 0.99，阈值 0.8。
- `close_process_on_finish/fail=false`：游戏要留给 whimbox；whimbox 的
  `AllInOneTask` 检测到已在主界面会置 `is_already_in_game=True` 并跳过自己的
  启动/进入步骤（`StartGameTask` 返回「已成功进入游戏」）。
- 登录页防误点：OCR 同时出现「退出游戏/账号登出」时不点「确认」；加载弹窗
  点底部中央 (0.5,0.83)，早期再点顶部中央 (0.5,0.09)。
- 回归 `artifacts/test_nikki_launcher_20261022.py`（模板/启动器 OCR/已在主界面/
  启动链路/更新态/登录防误点/主界面连续命中/配置接线）。

#### 奇想日历领奖 + 晶石兑换/共鸣商店（2026-11-01）

- **接线**：`apps.InfinityNikki.prelaunch_flow = "NikkiLauncher"`（defaults 与本机
  app_config 都已配）。`NikkiLauncher` 第二步 `action=nikki_calendar`
  → `runtime/nikki_calendar.py`：主界面 → 按 L 打开奇想日历 → 奇迹之冠 →
  奇迹之冠搭配赛 → 领取奖励（如有）→「空白区域继续」→ 晶石兑换（每月）→ 回主界面 →
  按 H 打开商城 → 左列滚动找「共鸣商店」→ 静谧水滴兑换（每月）→ ESC 回主界面。
  做完再把已在主界面的游戏交给 whimbox（它的 StartGameTask 会跳过启动）。
- **OCR 定标**（1919x1079，参考图 `data/artifacts/ref_nikki_*_20261101.png`）：
  日历标题 (0.094,0.047)，日历页「奇迹之冠」区块 (0.506,0.556)，页面特征
  每日灵感/幻境挑战/奇迹之冠/星光的追寻（命中 ≥2）；hub「奇迹之冠搭配赛」
  (0.277,0.618)、「争锋赛」(0.789,0.363)；搭配赛页「领取奖励」(0.501,0.697)、
  左列「晶石兑换」(0.078,0.718)、「赛事嘉奖」(0.078,0.830)。点开搭配赛后可能
  先弹「巅峰赛速报」（用户截图 4），领取奖励就在弹窗底部。
- **「空白区域继续」是暖暖奖励页的通用收尾**（用户原话「暖暖的领取都是这个」）：
  OCR 到「空白区域继续/点击屏幕继续」就点屏幕下方空白 (0.50,0.82)，最多 4 轮；
  **不要**按 ESC 或乱点按钮。领奖点击最多 3 轮，点不掉只记录、不阻断。
- **晶石兑换**：配置在 `app_config.json → nikki.crystal_exchange`（注意 `nikki`
  段同时存 uid/momo 凭据，**不要新开重复顶层键**）。默认 共鸣水晶×3 + 启示水晶×3
  （本月限购各 3、单价 120），逐件「点商品 → 确认兑换 → 空白区域继续」。
  **到账只认「本月限购 N/M」递减，或购买后出现奖励页**；价格 OCR 会被图标污染
  （120 常识别成 4120），不解析价格。按月门控 meta
  `monthly_sequence:nikki_crystal_exchange`，成功/already 才写标记。
- **兑换确认弹窗（2026-11-01 用户截图定标，`ref_nikki_exchange_dialog_20261101.png`）**：
  标题「兑换」(0.501,0.209)、数量默认 1（右侧有「最大」小图标，暂不用）、
  底部「确认」(0.500,0.751)、弹窗内「本月限购 3/3」(0.622,0.538)、「合计」(0.580,0.651)。
  **标题「兑换」conf 0.66 > 按钮「确认」0.64，且两者都在 DIALOG_REGION 内** —— 确认词表
  必须去掉「兑换」，用 `_pick_confirm` 按「确认兑换 > 确认 > 确定 > 购买」词序找按钮；
  按置信度选会点标题、弹窗不动却误判成功。购买后是通用「空白区域继续」奖励页。
- **商城 → 共鸣商店（2026-11-01 用户截图，11-06 实机更正滚动方式）**：主界面按 **H**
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
- **交接兜底（2026-11-01 用户叮嘱）**：流程结束必须保证游戏在主界面再交给 whimbox；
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

#### whimbox「奇迹之冠巅峰赛」12/24 也被跳过（2026-11-02）

- **现象**：用户勾选了「完成奇迹之冠」（`config.json → OneDragonDefaultSteps.step_mira_crown
  = true`），但 whimbox 日志写「奇迹之冠巅峰赛进度为12/24 → 已做过，直接跳过」，不再做。
- **根因**：第三方脚本 `whimbox/task/mira_crown_task/mira_crown_task.py::check_mira_crown`
  只要 `finished_count != 0` 就 `return False`。12/24 是**本期累计进度**（10-30/31 是
  24/24，11-01/02 是 12/24），不是「今天已做过」，所以本周只要打过一次就整周跳过。
- **修法**（改的是实际运行的 `whimbox_app/python-embedded/.../site-packages`，
  **whimbox 更新会覆盖**，原文件已备份 `data/artifacts/whimbox_mira_crown_task_20261102.py.bak`）：
  `finished_count >= total_count` 才算打满跳过，没满继续做剩余场次；
  `total_count <= 0` 按识别异常处理。日志会多一行「还剩 N 场，继续完成」。
### 崩铁进入主界面（复刻三月七方法, 2026-10-24, 默认不启用）

- `StarRailLauncher` 流程 + `action=starrail_enter_main`（`runtime/starrail_launcher.py`）
  复刻 March7th Assistant v2.2.0.3 的进入方法（其本地 logs/2026-10-19、10-23 实证）：
  **直接启动 StarRail.exe（不走官方启动器）→ 循环检测「点击进入」→ 点击 →
  等主界面特征连续 2 次命中**。模板分离度（三月七日志实测）：click_enter 真屏
  0.98+/加载界面 ≤0.31；main.png 主界面 0.96-1.00、其他界面 ≤0.55。
- **默认不接线**：`apps.HonkaiStarRail` 不配 `prelaunch_flow`，一条龙仍由 March7th
  自己启动游戏；要启用时在 app_config.json 加 `"prelaunch_flow": "StarRailLauncher"`。
  `close_process_on_finish/fail` 必须 false（游戏要留给 March7th 用）。
- 模板复制自 March7th `assets/images/screen`（本地自用）：崩铁-点击进入.png（101x27
  「点击进入」文字）/ 崩铁-主界面.png（32x29 特征图标）/ 开始游戏 / 月卡 / 欢迎 /
  消息通知（后四张为可选点击弹窗模板，匹配到才点）。
- OCR 兜底只认「点击进入」，**不能用"进入游戏"**——加载页问候语
  「156*****68，欢迎进入游戏」含该子串会误点问候语；OCR 见「前往启动器」字样
  快速失败（客户端未更新，等下去只有超时）。阈值 0.9（match_confidences=[0.92,0.9]）。
- 回归 `artifacts/test_starrail_launcher_20261024.py`（26 项：模板合成匹配/
  进程校验/全链路/已主界面零点击/弹窗/OCR 兜底+快速失败/退出路径/接线且未启用）。
  测试踩坑：`_run` helper 内部统一 patch `_click`，外部**再嵌套 patch 会内层覆盖外层**，
  状态机点击函数永不执行 → 循环死转（time.sleep 被 patch 成 no-op 后 600s 超时内纯热转）。
- **HSR_MONTHLY 也走这套进入方法（2026-10-25）**：月度流程第 1 步从「点一下点击进入」
  改成 `starrail_enter_main`（去月卡/欢迎弹窗 + 主界面连续 2 次命中），第 2 步是
  `monthly_exchange` 余烬兑换（见「商店兑换每月采购」一节）。
### 原神进入主界面（复刻 BetterGI 方法, 2026-10-24, 默认不启用）

- `GenshinLauncher` 流程 + `action=genshin_enter_main`（`runtime/genshin_launcher.py`）
  复刻 BetterGI 0.66 `GameTask/GameLoading` 的进入方法（其 Recognition.json 实证）：
  **直接启动 YuanShen.exe（不走米哈游启动器）→ 「点击进入/进入游戏」→ 空月祝福
  弹窗领取 → 等主界面特征连续 2 次命中**。
- ROI 沿用 BetterGI 的 rect(cw*a, ch*b, ...) 比例写法：「点击进入」在下半屏中 1/3、
  「进入游戏」在中央带 (685,595,549,64)@1920x1080 外扩、主界面（paimon_menu 派蒙
  图标 38x40，BetterGI 全任务共用的主界面判定）限定左上角 (0,0,0.3,0.3)。
- 模板复制自 BetterGI 安装目录（本地自用）：原神-点击进入 / 原神-进入游戏 /
  原神-主界面 / 原神-空月祝福。
- 空月祝福弹窗：welkin_moon_logo 标记命中后 OCR 点「领取」，无 OCR 命中按
  (0.5w, 0.8h) 比例兜底点击。OCR 入口文字只在下半屏中 2/3 区域内认——
  防止类似崩铁"欢迎进入游戏"问候语的区域外误点。
- **默认不接线**：`apps.GenshinImpact` 不配 `prelaunch_flow`，一条龙仍由 BetterGI
  自己启动游戏；要启用时加 `"prelaunch_flow": "GenshinLauncher"`。
  `close_process_on_finish/fail` 必须 false（游戏留给 BetterGI 用）。
- 回归 `artifacts/test_genshin_launcher_20261024.py`（36 项：四模板合成匹配/
  ROI 换算/进程校验/两条入口路径/已主界面零点击/空月祝福 OCR+比例兜底/
  OCR 区域防护/退出路径/接线且未启用）。
- **GENSHIN_MONTHLY 月度流程（2026-10-25）**：第 1 步复用 `genshin_enter_main`，
  第 2 步 `monthly_exchange` 星尘兑换（见「商店兑换每月采购」一节）。启动游戏用
  新字段 `exe_from_game: GenshinImpact` 取 `_discovery.game_exe_path` 的 YuanShen.exe；
  **不能用 `exe_from_app`**（apps.GenshinImpact.launcher 是 BetterGI）。
  ~~独立任务 `GenshinMonthlyFlow` 已接入 catalog / STANDALONE_TASK_ORDER /~~
  ~~`run_genshin_monthly_background` / task_batch_runner 分支~~ —— 该独立任务 2026-11-01 已删除，
  现在只由 `task_batch_runner._MONTHLY_FLOW_BY_APP` 在原神日常跑完后自动补跑。
### 白荆回廊日常流程改视觉版 (重要, 2026-10-18)

- **模块布局（2026-11-14 拆分后）**：白荆族按域分 6 文件——基础设施
  `baijing_common.py`（窗口/OCR/滚动/取证/遮挡关闭）、场景识别与恢复
  `baijing_scene.py`（登记表 + recover_scene + _ensure_main_ui）、任务列表
  `baijing_tasklist.py`（扫描/找行/领取/目录）、专项任务 `baijing_task_handlers.py`
  （研发室/烙痕/茶憩/叶脉/阶段战斗/好友）、俱乐部+回声猎区 `baijing_echo.py`
  （每日任务领取 + 节点链/boss/阶梯/分贝奖励）、周活动 `baijing_fitting.py`
  （拟合回归战斗链）/`baijing_joint_training.py`（联合训练场侦察）/
  `baijing_trial.py`（角色试玩）、主流程胶水 `baijing_daily.py`
  （零售礼包 + process_task_list + run_baijing_daily_vision_flow，尾部有过渡性
  re-export facade）。**mock 必须打在符号实际所属模块**，patch baijing_daily 对
  已迁符号不生效。下文历史条目里出现的 `baijing_daily.py` 路径按此映射。
- 日常从「固定坐标序列回放」（`assets/click_sequences/白荆回廊-日常.json`，100+ 步录于
  1.0.2.1082）重构为 `runtime/baijing_daily.py` 视觉版：主界面 → 点右侧「任务」按钮
  → 日常任务列表 → 一键/逐个「领取」→ 关闭列表回主界面。旧 JSON 保留作归档，
  `BAIJING_DAILY_SEQ` 常量仍在但不再默认回放。
- **「任务」按钮识别**：OCR 优先（RapidOCR 认成「一任务」，0.62 可用），模板
  `assets/templates/白荆回廊-任务按钮.png` 兜底（1920 参考分辨率，红色角标已 inpaint 抹除，
  匹配时按窗口宽度换算缩放）。**不要先裁剪区域再 OCR**——实测裁剪会改变检测结果
  （右侧裁剪后「一任务」直接丢失），必须全窗识别后按 `TASK_BUTTON_REGION`（fx≥0.70）
  过滤；主界面中部「阶段任务154/200」也含「任务」，另有黑名单排除双保险。
- **「前往」类未完成任务暂不自动跳转**：会进战斗/抽卡/养成等子活动，需按活动类型
  分别实现，v1 只记录（`process_task_list` 的 `goto_seen`）。要补的话先截图各子活动页面。
- **日常任务静态目录**（2026-10-18 实测提取，列表每日相同）：`DAILY_TASK_CATALOG`
  15 项，理论总分 **140**（研发室紫角徽章无数字，分值 10 由用户确认）。
  **活跃度口径（用户 2026-10-18 确认）：里程碑 20/40/60/80/100 五档，满 100 即
  领完全部日常奖励**（叶脉联结页「日常任务累计活跃度达到100」任务可印证）；
  记录的「活跃度」任务 current 按 `DAILY_ACTIVITY_TARGET`(100) 封顶、total=100，
  原始实得（可超 100，用户实测 130）保留在 extra.earned。
  流程滚动列表逐屏 OCR（行聚类 ±40px + 目录关键词匹配），聚合出 15 个任务的
  (X/Y) 状态，核算活跃度记入「活跃度」任务（`KEY_PROGRESS_TASKS["baijing"]`，
  extra.current/total 口径，与 wuwa 一致）。
- **研发室「前往」任务已自动化**（`_handle_lab_harvest_task`，2026-10-18 用户截图实测）：
  点行内「前往」→「白荆穹顶」设施弹窗 →「一键**收取**」（注意是收取不是领取！）→
  点弹窗 X（关闭提示文字右侧 +25px）或空白处关闭 → 回日常列表，随后该任务的
  「领取奖励」由常规领取循环处理。其余「前往」类任务（战斗/漫巡/茶歇等）流程
  未实测，仍只记录不点击（`goto_seen`），要补按此模式先截图再实现。
- **记忆烙痕经验「前往」任务已自动化**（`_handle_memory_exp_task`，同日用户截图实测）：
  点行内「前往」→ 烙痕列表页（3列卡片网格）→ 点首个卡片（实测 (402,442)@1919x1079，
  → 窗口相对 (0.21,0.41)，列距≈0.15/行距≈0.38 作兜底候选）→ 详情页右下「强化**烙痕**」
  →「重置」→「+」一次 →「确认」→ 等级提升动画「点击屏幕继续」→ `_return_to_task_panel`
  逐层返回任务面板。新模板 `assets/templates/白荆回廊-强化烙痕按钮.png`（匹配 conf=1.000；
  注意按钮是"烙痕"不是"熔垣"，低分辨率图样字易看错，用户 2026-10-18 指正）；
  「+」按钮位置由「重置」OCR 位置 + 0.1225 倍窗宽偏移推算（**已用用户
  2026-10-30 截图定标，参考图 `docs/refs/baijing_memory_enhance_20261030.png`：
  1919x1079 下重置 (1189,669)、最大 (1529,670)、+ 约 (1424,669)，同一行**）。
- **2026-11-11 10:15 实锤：强化弹窗默认停在「特质提升」页，必须先切「等级提升」页签**
  （用户「看一下图片，其实只要切到等级提升页面就好了」）：取证帧
  `20261111_101511_BaiJingDaily_记忆烙痕强化_ocr.jpg` 顶部两个页签
  「等级提升」@(447,206)、「特质提升」@(758,205，白底高亮 = 当前选中)，画面只有
  「特质变动 / 特质升级 / 消耗材料 / 当前选择 / 取消 / 确认」，**没有**
  「指定等级 / 重置 / + / 最大」。旧流程 `MEMORY_DIALOG_MARKERS` 含「等级提升」，
  看到页签标题就判"强化窗已就绪"，接着按 `MEMORY_RESET_REGION` 找「重置」→
  推算「+」→ 报「未找到 + 按钮（重置=None）」（#271，白荆少 10 分只有 90/100）。
  修复：`_ensure_memory_level_tab` 在「重置」之前先查等级页独占标记
  （指定等级/重置/最大），没有就点顶部「等级提升」页签（区域限定
  `MEMORY_LEVEL_TAB_REGION=(0.15,0.13,0.45,0.26)`，OCR 未命中按比例
  (0.233,0.191) 兜底），切完**必须复验**才允许继续，否则落证据返回，绝不盲点。
  **坑**：`_abs_region` 的 frac 是 (x0,y0,x1,y1) 而非 (x0,y0,w,h)——写成
  (0.15,0.13,0.35,0.12) 会得到高度 0 的死区域，页签永远匹配不上。
  回归 `tests/suite_baijing_memory_level_tab_20261111.py`（helper 四态 +
  主流程状态机「特质页起始 → 切页签 → 重置/+1/确认 → 成功」+ 静态守卫），
  白荆四套件 ALL PASS。**未实机验证，需重启 GUI**。
  `_return_to_task_panel` 返回顺序：已在面板→主界面重开「任务」→ 退出确认框点「确认」→
  页面左上角「返回」按钮（fx<0.2,fy<0.15 区域）→ ESC，最多 5 层。
- **场景退出登记表已扩到 22 个场景**（`SCENE_RULES`，2026-10-27 / 10-29 / 10-30 失败取证驱动补登记）：
  原有 过场遮罩/茶憩摘要/关注特写/休息室 之外，新增 **烙痕详情**（特质提升/烙痕等级；
  10-27 10:18 实锤 +1/确认都点中了、等级提升都出了，只因页面不在登记表里恢复认不出，
  连环拖死茶憩和叶脉联结）、**茶憩房间**（茶憩纪念函/飞镖/棒球 并集——10:22 当帧 OCR
  只认出房间陈设，纪念函没进识别结果；话题名"古典余温"每日轮换不能当特征）、
  **有猫零售**（有猫精选/精选礼包/有猫推荐；10-26 20:10 当帧流程漂进零售页认不出）、
  **计划等级提升**（2026-10-29 20:12 取证：叶脉联结「16 计划等级提升」整屏动画，
  点屏幕中心继续；规则带 `exact_only`——OCR 匹配是双向子串，旧页面的「等级提升」
  会反向命中「计划等级提升」，必须只允许"候选 ⊆ OCR 文本"）。
  2026-10-29 20:03 再补：技能同调页签的烙痕详情没有「特质提升/烙痕等级」，特征加
  「漫巡属性」「烙痕唤醒」（「基础属性」「技能同调」太通用，不用）。
  2026-10-30 再补：**烙痕列表**（「前往技能列表/只看红点/排序与筛选」，点左上返回；
  记忆烙痕从详情返回后卡在这里）、**定巡之礼**活动弹窗（无「返回」，点右上 X，
  比例 (0.913,0.239)；10-30 10:35 流程漂进活动页认不出）。
  2026-11-07 再补两条（11-06 09:15 #197 取证驱动）：**加载过场**（ASHECHOES logo
  是唯一稳定特征，提示文字每日轮换、进度 99%/%86 不稳；10-31～11-06 五次
  「未匹配任何已知场景」失败全是它——#120/#129/#153/#163/#197，恢复轮次全烧在
  加载页上、加载完才弹出的真页面从来没轮到被处理；规则只等待不点击，60s 上限，
  特征消失交回下一轮识别）+ **定巡之礼先领后关**（弹窗里「可领取」的签到天数
  直接 X 等于丢奖，2026-11-07 用户拍板「遇到就给他领了呗」：先点「可领取」、
  重识别、弹窗还在再点 X；「可领取」只在规则命中定巡之礼后查找，不误伤其它页面）。
  长期参考图 `data/artifacts/ref_baijing_dingxun_dialog_20261107.jpg`（含 可领取@conf0.75）。
  **好友页**（2026-11-13 #282 取证驱动登记，排在规则表末尾）：友情勋章任务领完
  留在好友页，恢复认不出白等 90s 才自愈。detector ≥2 独有词
  （「好友列表/列表内查找好友/今日赠礼/键领取/赠送/一键领取/赠送」——OCR 实测
  「一键领取/赠送」的「一」常被截掉），单「好友列表」不许命中；退出点左上「返回」
  （好友入口在主界面左上图标行，返回即到家）。回归 scene_registry 套件 [4.9]。
  **2026-11-27 再补两条（#522/#524 取证驱动）**：① **战斗结算**「任务完成」页
  （显影行动等「快速战斗」打完的合并结算，第1次/第2次两列战利品）——点屏幕中心
  只能翻标签、左上没有「返回」，实测 ESC 一次退关（22:49:27）；detector ≥2 独有词
  且必须带「获得战利品/第X次」硬证据（防「任务完成+执行官等级」在别处同现误判）。
  ② **外勤作战中心**（联合训练场侦察返回后漂到的作战地图）——实测 ESC 一次回
  主界面（22:53:37）；detector 要求标题「外勤作战中心」+ ≥1 个防区独有词，任务
  列表同名行（联合训练场/物资筹备/拟合回归）不误判。回归 scene_registry 套件 [4.11]。
  **2026-11-10 更正（用户「加载过场不能登记吗？为什么总是对着加载报失败」）**：
  规则 11-07 就登记了、还排在 `SCENE_RULES` 第一位，但 `LOADING_SCREEN_MARKERS=("ASHECHOES",)`
  当天 **0 次命中**——10:00:32 生产 onnxocr v6 的真实当帧是「白荆廊」(0.85) /
  「白荆回廊」(0.71) /「白荆回廓」+ 47%→98% +「24919904」乱码，拉丁小字
  一个字母都没认出来。三处修复：① 特征扩成中文 logo 三种 OCR 变体 + 拉丁词，
  **并加组合闸** `_loading_screen_hit`（logo 与 `\d{1,3}%` 同时在场才算加载）——
  只列词会让任何含「白荆回廊」字样的固定页面被子串命中、白等满 60s（实测）；
  `SCENE_RULES` 因此新增可选 `detector` 字段。② `recover_scene` 轮次耗尽时若最后
  一轮未匹配，证据文案改为「最后识别到「X」，收尾时画面已变成未登记界面；当帧文字: …」，
  并抽成纯函数 `_scene_failure_detail`；旧实现拿上一轮的 `last_scene`「休息室」
  配当帧 98% 加载页截图，才报出「对着加载页说休息室反复退出失败」。真·同场景
  退不出去仍报原结论。③ 加载卡死（等满 60s）的文案改为「加载过场等待 60s 后仍在
  加载，未强行点击」，不再叫「反复退出失败」。回归
  `tests/suite_baijing_scene_registry_20261026.py` [4.7]（中文 logo 命中 / 组合闸防误判 /
  三种文案），全量 pytest 全绿、ruff 过。**未实机验证，改完必须重启 GUI**。
  **2026-11-12 补（#279「对着定巡之礼说仍在加载」）**：11-12 10:14 退出链
  茶憩房间→关注特写→休息室→加载过场四轮**全部成功**，正好烧满 `SCENE_RECOVERY_ROUNDS=4`，
  加载 3s 就完成、当帧已弹出定巡之礼，却仍落了「加载过场等待 60s 后仍在加载」
  假失败（用户质询「换一天你就认不出来了？」——其实 3 秒后下一轮恢复就把
  「可领取」领了、不可领取路径照旧关 X，页面登记 10-30 起一直有效）。教训：
  **轮次耗尽 ≠ 失败**。`recover_scene` 收尾加闸：当帧已是任务面板/主界面/
  另一张登记表内场景（规则名 ≠ last_scene）→ 不落证据，按 `scene:<名称>` 交回
  调用方继续下一轮恢复；只有仍卡在同名规则（真·退不出去）或画面未登记时才落
  证据。`_scene_failure_detail` 加 `last_acted` 形参区分加载超时（False→「仍在
  加载」）与加载完成后耗尽（True→不许再说 60s 超时）。回归同套件 [4.8]
  （红绿验证：旧代码逐字复现 #279 假文案）。
  **加载页会叠活动公告横幅**（11-04 #163 取证：生死轮回×叶脉联结计划，参考图
  `ref_baijing_loading_event_banner_20261104.jpg`）：取证瞬间的 OCR 只抓到 4 条加载页
  小字、横幅文字全漏（证据截图与 OCR 时序错位，非能力问题——事后直跑 RapidOCR
  叶脉联结计划 0.73 / 前往获取 0.80 / 点击空白区域关闭 0.80 / 本期不再显示 0.82 全部可读）。
  **2026-11-07 用户拍板「他只是个活动公告，点一下就好了」→ 已登记「活动公告」规则**
  （特征=公告独有的「点击空白区域关闭/本期不再显示」，点左边缘空白 (0.10,0.50)；
  **「叶脉联结计划」绝不能当特征**——叶脉联结页面上就有这五个字，10-20 曾实锤误命中，
  拿它当特征会在领叶脉奖励时误点空白）。排加载过场之后：加载期间它弹出来不点
  （加载规则只等待），加载完下一轮由公告规则关掉。
  烙痕详情/有猫零售 = 点左上「返回」即走（共享 `_exit_via_top_left_back`）；
  茶憩房间 = 返回 → 确认框（与休息室同交互），退出后回休息室由下一轮恢复接手；
  烙痕详情返回后的列表页无独占特征，如实报 unknown 交通用兜底。
  照证据补登记的闭环继续有效：`未匹配任何已知场景` 的当帧文字就是候选特征来源。
  回归 `tests/suite_baijing_scene_registry_20261026.py`（[4.5] 节含 10-29/10-30 新增 6 项 +
  顺序断言 16 条）。
- **午后茶憩「前往」任务已自动化**（`_handle_tea_break_task`，同日用户 7 张截图实测）：
  点行内「前往」（关键词「午后茶」，OCR 常把"歇"认成"憩"）→「是否前往茶憩?」确定
  (0.62,0.63) → 角色选择页（今日可邀份额）点首个角色 (0.41,0.42) → 茶憩场景喝茶 →
  （2026-10-29 20:06 补：休息室入口改为 OCR 优先点卡片文字「午后茶憩」，识别不到
  再退回固定比例 REST_ROOM_TEA_ENTRY；当天固定比例点完没进茶憩，场景/摘要证据规则不变）→
  等待 10s 后再来一杯（共 2 轮）→「茶憩结束」摘要随意点击 → 休息室「返回」→「确认」→
  主界面。喝茶/再来一杯是场景内动态交互（截图未捕捉按钮形态），OCR 轮询文字点击，
  轮询不到只记警告不盲点 3D 场景；话题菜单（选择话题）出现时点第一个话题兜底。
  **2026-11-04 实锤**：角色详情页的说明文字「每名同调者一天仅能邀请一次，重复邀请请
  使用通用邀请函」含「邀请」，旧逻辑 OCR 子串命中后点了正文，页面原地不动 → 茶憩
  永远进不去。现在邀请入口只认 ≤12 字的短按钮名，并排除「一天仅能邀请一次/重复邀请/
  通用邀请函」；找不到入口就落 flow_failures 返回，不再误点正文。午后茶憩在
  11-01/11-03/11-04 的连续失败就是这一条；11-05 的整轮失败则是下面的启动器更新弹窗。
  **2026-11-07 13:20 当帧再修正（用户指路「点喝茶就能进入下一步」）**：点角色卡后
  页面根本不跳页——当帧（`20261107_132050_BaiJingDaily_午后茶憩.jpg`）就是角色选择页
  本身（首位角色卡已打勾、今日可邀份额 3/3、上述说明文字就挂在这页上），之前认定的
  "角色详情页"多半就是它。真正的前进按钮是右下「喝茶」圆钮：竖排艺术字，当帧 OCR
  15 个文字区域里完全没有它，光加 OCR 候选命不中。`_nudge_into_tea_scene` 现在在
  快检 TEA_SELECT_MARKERS 在场后按 TEA_SELECT_DRINK_RATIO (0.827,0.800) 兜底点
  「喝茶」（与休息室入口的 OCR 优先/比例兜底同模式）；「喝茶」也加进了
  TEA_INVITE_TEXTS（OCR 哪天认出竖排字就直接点）。不在选择页就不点，交给原失败
  路径落证据。回归 `tests/suite_baijing_tea_select_drink_20261107.py`。
  11-02 的失败是另一条旧 bug（全屏 OCR 读到控制台日志里的「开始游戏」），已由
  `suite_baijing_launcher_scope_20261102.py` 的窗口限定修复覆盖。
- **2026-11-06 09:15 实锤 + 2026-11-07 修复（用户指路「那不是有个退出关注？点那个 X
  就关掉了」）**：链路停在「关注特写」镜头里（取证帧
  `20261106_091513_BaiJingDaily_午后茶憩_ocr.jpg`，右上「退出关注」conf 0.80 挂着
  没人点）干等茶憩纪念函直到失败，之后两杯喝茶的盲点对话全打在特写里。茶憩处理器
  自己的等待循环不查场景登记表，登记表的关注特写规则帮不到它。现新增
  `_exit_focus_if_present`（口径与登记表一致，FOCUS_MODE_REGION 右上角限定）+
  `_retry_tea_entry_after_focus`（退出特写只会回到休息室全景，必须按
  「午后茶憩立牌卡 → 角色卡」重找一次入口），接线四处：nudge 开头（点角色卡可能
  直接切进特写，10-26 12:50 同款）、场景等待超时后、nudge 失败兜底、喝茶轮询循环
  （特写里不盲点对话框）。回归 `tests/suite_baijing_tea_focus_20261107.py`
  （恢复成功/退不掉诚实失败/无特写回归/区域限定/接线静态）。
- **为什么会点进关注特写（2026-11-07 用 11-06 完整日志定根因，用户追问「任务步骤里
  没这条，触发概率挺高」）**：12 次茶憩失败帧 10 次停在休息室全景、2 次停在关注特写
  （特写对象一次是角色「莫红袖」一次是家具「复古镂空木格栅」——对象不固定，说明是
  固定比例盲点落进了 3D 休息室，那里站着一排可点击角色、摆着家具）。11-06 逐击日志
  实锤根因链：①点「午后茶憩」入口后角色选择面板正常弹出（今日可邀份额 0.86）；②点
  首个角色卡并不跳页——13:20 当帧实锤停在**角色选择页本身**（卡已打勾，11-03/11-04
  时认定的"角色详情页"多半就是它）；③nudge
  找「邀请」按钮时 legacy 子串匹配命中**道具名「定向邀请函」(0.82)**——5 个字，通过了
  11-04 加的 ≤12 字过滤（排除表只有长句子），点击等于没点；④之后喝茶轮询在错误页面
  每 2.5s 盲点 (0.50,0.92)，把详情页点回休息室、继续在休息室里漫游，偶尔点中角色/
  家具 → 关注特写。**修复（根因层）**：`TEA_INVITE_EXCLUDE_TEXTS` 加「邀请函/邀约函」
  （兜住整族道具名，真按钮「邀请/开始茶憩」不受影响）；喝茶轮询的盲点推进**只在
  茶憩场景确认在场时才允许**（`scene_seen` 或当帧命中场景标记），场景未确认只轮询
  不点——漫游没了，特写自然也进不去了；特写自愈（上一条）继续兜底。
  回归 `suite_baijing_tea_focus_20261107.py` [3][6]。
- **启动器维护后更新弹窗（2026-11-05 实锤）**：游戏维护后启动器会弹「检测到游戏有
  新版本，请确认是否更新？」+ 取消/确定，不点「确定」时「开始游戏」按钮还在但点不动，
  300s 等不到 `GateMK-Win64-Shipping.exe`（11-05 08:53/09:36 两轮，失败截图
  `20261105_093654_BaiJing_等待游戏进程.jpg`）。`run_baijing_ingame_flow` 现在点开始前
  先 `_confirm_launcher_update`，等待进程时每 30s 再兜一次；确认更新后等待上限放宽到
  `UPDATE_WAIT_TIMEOUT_SEC=1800`（可停止），启动器窗口重建时按进程名重新接管。
  失败诊断会明确写「启动器仍显示更新提示」，不再只报“点击未生效”。
- **显影行动等四个关卡战斗「前往」任务已自动化**（`_handle_stage_battle_task`，
  同日用户截图实测 + 用户确认操作相同）：显影行动/自由贸易/定向物资保障/光刻协议
  共用 `STAGE_BATTLE_TASKS` 配置（task_key, 行关键词, 展示名）。流程：点行内「前往」
  → 关卡选择页（进入关卡/行动力特征）→ 点右下「快速战斗」→「快速战斗设置」
  弹窗（指定次数默认 1）→ 再点弹窗内蓝色「快速战斗」(0.62,0.80，精确匹配防标题截胡）
  → 战斗结算页随意点击屏幕中心 → ESC 逐层返回。**关卡页那一下只认 OCR**：
  2026-12-02 删掉固定比例 (0.784,0.893)（11-03 已实锤它会把「进入关卡/行动力」确认框点出来），
  认不出「快速战斗」文字就不点、落取证并回任务面板报失败——点下去是真扣体力，不接受盲点。
- **`_find_row_button` 滚动重试**（重要，2026-10-20 修复）：扫描阶段会把列表滚到底部，
  而每个处理器返回面板时滚动位置不确定。找不到时用 `_scroll_row_list_to_top` 足量回顶
  （原实现只发 6 格，扫描累计下滚 12 格，导致第 3 行「研发室」永远不可见），再用
  `_scroll_list_with_verify` 逐屏校验下滚、覆盖到底，必要时回顶重扫一轮；
  **禁止**改回固定 3 次重试 + 不校验的 PostMessage 兜底。
- **2026-10-20 其他稳定性修复**：茶憩角色选择页等待 10s→45s（加载条 47%→99% 实测超 20s，
  加载中不得点返回/确认）；叶脉联结 tab OCR 失败时按 (0.10,0.55) 比例兜底，搜索区排除
  底部 VEINOS logo（历史误命中「叶脉联结计划」）；俱乐部卡片无「领取」按钮时记
  `no_claim→skipped`，只有点过「领取」仍未变化才记 failed；处理完重扫一次任务列表，
  `daily` 消息如实写“部分完成/未完成任何日常任务”（状态仍 success，避免整条重跑）。
- **友情勋章已自动化**（2026-10-20 用户截图实测）：任务行「前往」优先；若未进好友页，
  则关任务列表回主界面，点左上角功能图标行第 2 个（好友，比例 (0.138,0.047)，
  同行：设置 0.052 / 邮件 0.095 / 好友 0.138 / 俱乐部 0.183）→ 好友页
  OCR「一键领取/赠送」→ 弹窗点「确定/确认/知道了/关闭/点击屏幕继续」或 ESC →
  `_return_to_task_panel` 重开列表领奖励。弹窗按钮搜索区 (0.15,0.12,0.85,0.92)，
  失败字样只在中部 (0.20,0.18,0.80,0.82) 判断且只用“赠送失败/赠送次数/没有好友”等
  赠送独有词组，避免好友签名里的“失败/不足”误伤。
- **友情勋章 2026-10-20 21:35 实操验证**：主界面左上好友图标 (264,50)@1920x1080
  （比例 0.138,0.047）点中 → 好友页「一键领取/赠送」(1703,57) → 弹窗是
  「点击屏幕继续」模板（conf=0.991）→ 任务行变「赠送1次友情勋章 (1/1)」。
  证据：`artifacts/baijing_verify/manual_friend_popup_20261020.jpg` 与
  `manual_friend_after_20261020.jpg`。主界面入口单独验证也通过（点到好友页后返回）。
- **`_focus_game_window` 必须置顶兜底**（2026-10-20 实操）：游戏被 IDE 挡在后面时
  `SetForegroundWindow` 抛错 `(2, 'SetForegroundWindow', '系统找不到指定的文件。')`，
  原实现直接跳 except，后面的 SetWindowPos 置顶不执行，截图 OCR 读到的是遮挡窗口。
  现在失败时用 AttachThreadInput 兜底，并且无论前台是否成功都执行
  SetWindowPos TOPMOST→NOTOPMOST。别把置顶挪回 SetForegroundWindow 成功分支里。
- **`_ensure_daily_tab` 切页要重试**（2026-10-20 实操）：任务面板默认可能停在
  「叶脉联结」，点「日常」后切页有 1-2s 过渡；原实现固定等 1.2s 只查一次会误判
  “未切到日常页”。现在重试 3 次 ×1.2s，别改回单次检查。
- **中途领取**（`_claim_rewards_midway`，用户 2026-10-18 建议）：每个「前往」任务
  完成后立即点固定底栏的「一键领取」（底栏是固定件、任何滚动位置都可见，所以中途
  领取不需要滚动），并用模板 + 屏幕中心随意点双保险关奖励弹窗。避免已完成奖励
  堆积、把后面的任务行挤到可视区外。候选词含「全部领取」——在叶脉联结页也会正确
  命中该页的领取按钮。
- 用户通用叮嘱：**任务完成后若不知道页面到哪了，就 ESC 返回**（`_return_to_task_panel`
  的 ESC 兜底即为此设计，返回顺序：面板→主界面重开任务→退出确认点"确认"→左上"返回"→ESC）。
- **日常完毕后必须领叶脉联结**（`_claim_leaf_vein_rewards`，2026-10-18 用户叮嘱+截图实测）：
  日常 tab 处理完后切左侧「叶脉联结」tab（左列区域找，游戏内是"联结"不是"连结"）→
  「任务总览」→「全部领取」。该页有本日/本周/本期任务（含「日常任务累计活跃度
  达到100」300 分），**奖励与日常 tab 不互通**，漏领丢每日联结经验。
  入口在 `run_baijing_daily_vision_flow` 的 process_task_list 之后、close_task_list 之前。
- **`_ocr_best_match` 精确匹配优先**（重要，2026-10-18 踩坑）：子串匹配会被对话框正文
  截胡——「确认」按钮 (1196,684) 输给正文「将离开休息室，是否确认退出?」(952,479)，
  点到正文中间等于没点按钮。现在先精确匹配（OCR 文本==候选文字）再子串兜底，
  「一任务」这类子串场景不受影响。
- **面板落地页不一定在日常 tab**：`_ensure_daily_tab` 靠「累计活跃度」文字确认，
  不在则点左侧「日常」tab（tab 列区域限定 fx<0.28，避开任务名里的"日常"字样）。
- 任务列表打开后会存快照 `artifacts/baijing_verify/daily_list_<日期>.jpg`，核对导航是否正确。
- **有猫零售每日免费礼包**（`buy_daily_free_gift_pack`，2026-10-18 用户截图实测）：
  主界面底栏「有猫零售」→ 左侧「精选礼包」→ 顶部「有猫精选」→ 首张卡
  「每日外勤赠礼」点**卡底**「免费」→ 购买弹窗点「购买」→ 关奖励弹窗 → 返回主界面。
  挂在 `run_baijing_daily_vision_flow` 的 close_task_list 之后（必须先回主界面，
  底栏入口只在主界面），独立记一条 daily_progress（task_key=`daily_gift`）。
  实测坐标（1919x1077 窗口比例）：有猫零售 (0.712,0.935)｜返回 (0.102,0.049)｜
  精选礼包 (0.105,0.217)｜有猫精选 (0.670,0.203)｜卡底免费 (0.267,0.833)｜购买 (0.606,0.707)。
  两个 OCR 陷阱（都靠 `artifacts/test_baijing_shop_20261018.py` 回归）：
  ① 同页有两个「免费」——卡片顶部角标 (0.267,0.287，conf 仅 0.54) 与卡底价格按钮，
     搜索区域必须限定 fy 0.70~0.90，否则点角标等于点了别的地方；
  ② **购买弹窗特征不能用「购买」**——买完卡片按钮变「已购买」，子串匹配让弹窗判定
     永远为"仍在"，每次都判失败重试；改用弹窗独有的「内容:」「合计」+ 区域限定。
  零售页特征词也**不要用「客服」**：主界面左下角有「Q客服」会假命中。
- **俱乐部商店每周全量购买**（`runtime/baijing_shop.py::buy_club_store_all`，2026-10-18
  视觉版，替代已删除的旧固定坐标序列 `白荆回廊-每周商店购买.json`）：商店每周刷新，漏买等一周。
  入口仍是「有猫零售」→ 左侧功能列底部「俱乐部商店」(0.106,0.834，搜索区 fy 0.72~0.98
  以避开「家具兑换」) → **反复全屏扫描**价格按钮（`^[¥￥]?\d{1,6}$` 或 免费/兑换）
  → 逐个点开 → 弹窗**先点「最大」把购买数量拉满**（+ 号右侧蓝色双箭头，
  `SHOP_MAX_QTY_FALLBACK=(0.713,0.524)`@1919x1079，无文字只能按比例点；
  2026-10-20 用户反馈不点永远只买 1 件。**2026-12-02 起这一下必须可证伪**：点前后各读一次
  「合计」（`baijing_common.read_dialog_total`，锚在弹窗里的「合计」文字上），金额没涨就
  WARNING「未生效（本件按 1 件买）」——这是白荆模块里唯一保留的无文字比例点击，
  理由是它在已用页面特征确认过的弹窗内，且效果当场核对）→ 点「购买」→ 等弹窗关闭 → **重新扫描**
  （买过的卡片不再有价格按钮，扫不到新目标即收敛）。挂在 `baijing_flow._maybe_run_weekly`（周一次，meta 键不变）。
  **2026-12-05 起不再回退固定坐标序列**（`白荆回廊-每周商店购买.json` 已删除，主文件与
  `.protected_backup` 备份同步移除，`PROTECTED_CLICK_SEQUENCES`/GUI 内置名单已摘）：旧序列
  录于 1.0.2.1082、34 步盲点，界面改版后既买不到东西，回放又只校验"点击派发完成"不校验成交，
  2026-11-30 正是靠它把「未处于主界面」的失败写成「本周已完成」，W49 整周被门控跳过（截图
  95,210 货币未扣、商品剩余件数全满）。现在的门控规则：**只有视觉版 `purchased>0` 才写
  `weekly_sequence:` 键**；`already`（扫不到可买，也可能是页面没加载）与 `skipped/failed`
  只记当日进度、不写门控，下次运行重新进店核验。每日免费礼包（`_buy_in_dialog`）
  无数量选择，**不要**套用最大点击。
  关键设计：
  - 不写死坐标，卡片位置随数量/改版变；商品名靠「按钮正上方同列最近非价格文本」猜，
    只用于日志与去重签名；
  - 卡片图里的装饰数字（10/40/1000）也会被当成价格按钮，点开无弹窗即跳过，
    不会误购也不会死循环（`tried` 集合去重）；**success 只认成交后置校验**（见下条），
    `already` 仍用"有没有真的弹出过购买对话框"区分「全买完」与「扫到但没成交」，
    否则全买完后残留装饰数字会把结果误判成 failed；
  - **成交后置校验**（`_verify_purchase`，2026-12-05 加；弹窗关掉 ≠ 买到）：点「购买」前
    抓一帧 `_read_shop_state`（顶栏货币数值 + 目标卡「剩余N件」+ 已购标记），结算并关掉
    奖励弹窗后再抓一帧，三路证据任一成立才返回 `purchased`：
    ① 顶栏货币槽位差值 ≥ 单价×0.9（「免费/兑换」按任意正扣减算）；② 目标卡「剩余N件」
    减少；③ 目标卡出现「已购买/已售罄」。货币按**槽位一一比对**（95,210 / 64 两格），
    OCR 少读一格导致长度不一致时宁可放弃这条证据，绝不跨槽位相减（否则 95,210−64 会
    造出假成交）；三路都不成立返回 `unverified`，不计入 `purchased`，日志打印前后货币/
    剩余/已购标记，`extra.verified_by` 记录每件靠哪路证据成交。`read_shop_state` 的
    「剩余N件」只认目标卡 ±0.09 窗宽内、卡面上方 0.26 窗高范围，避免串到邻卡。
  - 顶栏货币（60,880/64）与左侧功能列靠 `CLUB_GRID_REGION`(fx≥0.18, fy 0.18~0.95) 排除；
  - **只覆盖当前可见区域**，若商店要翻页/滚动购买，日志里的"首屏可见 N 个目标"
    与快照 `artifacts/baijing_verify/club_store_<日期>.jpg` 可判断，需要再补翻页逻辑。
  回归：`artifacts/test_baijing_club_20261018.py`（4 组：全买完/装饰数字跳过/已买完
  already/不在主界面 skipped + 周常钩子不回放序列）；`tests/suite_baijing_shop_verify_20261205.py`
  （14 项：货币差值/剩余减少/已购标记三路证据、免费商品、槽位错位不造假、before 已购不重复计数）；
  `tests/suite_baijing_shop_max_qty_20261020.py`（顺序断言已含 state→click→…→verify + 校验
  不过返回 unverified）。
- **俱乐部每日任务奖励**（`claim_club_daily_reward`，2026-10-18 用户截图实测，每日刷新）：
  挂在 `run_baijing_daily_vision_flow` 的 close_task_list 之后、免费礼包之前
  （用户原话「活跃度100领奖后」——即叶脉联结领完之后；底栏/左上角入口都只在主界面）。
  流程：主界面左上**第 4 个图标** → 弹「新物品已存入S.E.E.D.仓库」点空白继续 →
  俱乐部页点「俱乐部每日任务」卡片 → 卡片变「今日任务已完成」→ 返回主界面。
  三个坑：
  ① **入口图标没文字**，纯比例点击容易点错邻居（旁边是邮件/好友/铃铛）→ 裁了模板
     `assets/templates/白荆回廊-俱乐部入口.png`（红点已 inpaint），整图只有 1 个峰 conf=0.924，
     `_template_center` 命中优先、比例 (0.183,0.047) 兜底。
  ② **俱乐部页特征不能用底部「俱乐部成员/俱乐部商店/俱乐部支援」**——弹「新物品已存入
     仓库」提示时这三行照样能 OCR 到，会把弹窗状态误判成已进页面，后面点卡片被弹窗挡住。
     实测弹窗帧只有底部按钮行能读出来，左栏「俱乐部等级/首席/共响金」「俱乐部每日任务/
     活动」全被白色遮罩冲淡认不出 → 用后者当页面特征。
  ③ **成功凭据只能用卡片上的「今日任务已完成」**：页面顶栏那条「今日俱乐部奖励已领取」
     在进页面前就存在，拿它当判据会永远判定成功。
  领取动作按实测做成三段兜底：点卡片标题 → 若出现独立「领取」按钮则点掉 →
  再兜底点卡片中心 (0.573,0.381)。
  回归：`artifacts/test_baijing_club_daily_20261018.py`（5 组，含"弹窗帧不得命中页面
  特征"这条防回归断言）。
- **俱乐部活动「回声猎区」分支入口**（`_run_club_activity_echo_zone`，2026-11-11 用户
  截图实测，活动重置剩余 12 天）：挂在 `claim_club_daily_reward` 领完每日任务之后、
  `_leave_club_page` 之前，仍在俱乐部页时顺手检测右侧「俱乐部活动」卡片（整张可点，
  「回声猎区」标题中心 ≈ (0.819, 0.370)，检测区域限定 (0.50,0.26,1.0,0.52)）。
  **分支先行、内容未实现**：命中 → 点 OCR center → 快照取证
  （`club_activity_echo_*.jpg`）→ 立即复用 `_leave_club_page` 退回主界面；
  未命中（活动结束/换期）→ 不点击直接跳过——**禁比例盲点**，活动结束后卡片可能
  消失或换内容。活动页布局未实机探明，**刻意不做页面判定**（无已验证标记集，
  遵守页面判定铁律），进页证据只靠快照。分支结果挂 `result["activity"]`
  （entered / returned_main / status），**不改动每日任务主状态**——退出失败只把
  分支自身标 failed 并提示人工恢复，后续步骤各自 `_ensure_main_ui` 自保兜底。
  活动内容（刷本/领奖/专属退出链路）等实机截图补齐后再写，届时应从
  `claim_club_daily_reward` 拆出独立任务行记录（同俱乐部每日任务的 observability
  口径），不要永远寄生在 club_daily 的 extra 里。
  回归：`tests/suite_baijing_club_activity_20261111.py`（常量守卫/未命中禁点/命中
  点 OCR center/退出失败标注/接线与停止，全打桩无真窗口）。
  **2026-11-13 内容落地**（用户实机截图两张 + 口径「先打 abcde 按顺序打，点进去
  是编队选择页面，可以复用拟合回归」）：猎区地图 = 标题「回声猎区」+ ≥1 地图
  独有词（纯净回声/重置时间剩余/猎区累计分贝奖励）**双证据**——俱乐部页入口
  卡片也有「回声猎区」，单标题必误判（铁律）。节点链 A~E 顺序解锁（11-13 截图
  A 可打、B~E 带锁），每节点：OCR 标签「纯净回声·X」定位（**字母优先、x 序兜底
  仅当 5 标签全在；禁固定比例**——选中节点后地图会平移，A 标签两张截图分别在
  x≈0.107/x≈0.046；标签搜索区右界 0.66 避开详情面板，面板标题同名）→ 点标签 →
  面板有「开始收录」才开打（没有 = 锁定/不可打，顺序链到此为止，**正常收尾非
  失败**）→ 编队段整体复用 `baijing_fitting`（同款编队页判定/作战开始/布阵稳定
  等待+补点；作战开始后 deploy/battle 谁先出现走谁，回声猎区可能没布阵页）→
  战后落点未探明，`_echo_wait_battle_settled` 按证据自适应：结算页点空白/奖励页
  继续/物品浮层 ESC/地图双证据先到先收，480s 上限。**已清节点用本地标记跳过**
  （workflow.db meta `baijing_echo_zone:cleared` 存 JSON，过期日 = 地图 OCR
  「重置时间剩余N天」推算，读不到按 3 天保守失效；标记只是跳过优化，面板
  「开始收录」在场与否才是每次开打前的真闸——用户手动打的节点标记不知道，
  最多重打一场）。中央 boss「不协和音·鱼叉将军」用户没让打，刻意不动。
  失败取证走 `_record_step_failure`（节点定位/战斗/地图确认分步落 flow_failures）。
  **2026-11-13 首跑校准（#283）**：链路走到布阵页确认了「编队页→布阵页」与拟合
  同构；但**战斗页对 OCR 是盲页**（取证帧只有「01/02/uid/关卡号」，无「当前波次/
  战术终端」）——用户复核指出 01/02 是**队员编号**（03/04 未被识别）非波次，帧面
  可能是进场加载、战斗尚未确认开始，故 01/02 不登记为战斗特征（短数字他页常见
  且识别不全）。三次复核（每次点完 +2s 现场帧）分类恒 unknown →「开始战斗」被
  误判未生效补点 3 次 → 分支失败 → 退不出主界面 → 游戏关闭（节点未记已清，下次
  自动重打，无损）。开打判定改「**布阵页已离开**」：点完「开始战斗」当帧不再是
  team/deploy 即算开打（加载/进场页同样满足，**战斗过程本身不检测**——自动挂机，
  收敛交给 `_echo_wait_battle_settled` 等回地图；稳定等待沿用
  `_wait_deploy_settled`；卡布阵页补点 3 次报败）。
  **2026-11-14 实机收口（提权接管会话，A~D + boss + 双奖励全打过，E 未清）**：
  战后落点全套实锤并落码——①**胜利结算页**文案是「任务完成/关卡目标」（非拟合的
  「作战完成/达成波次」，fitting result 分类不认、原实现干等 480s 报败）→
  `_echo_result_frame` 双词同帧判定后点屏幕中心推进；②**战败页**「任务失败+推荐您
  （提升刻印/培养同调者）」**不自动消失**（实机挂 8 分钟）→ 点空白推进（点位取中心，
  避开左侧「前往」按钮防跳养成页），点完回猎区地图但**节点未清**——
  `_echo_wait_battle_settled` 返回 `map_defeated`、`_echo_zone_fight_node` 如实报败
  「未收录」，`_echo_zone_run_content` 只在 ok=True 写已清标记 → 战败绝不假清
  （假清=下次自动化跳过=永久漏奖励）；③**误报陷阱**：战斗目标横幅也含「任务失败」
  字样，单词判定会把开场过场点没+假回图（会话两次实锤），战败判定必须与「推荐」
  同帧（`_echo_defeat_frame`）。④**E 节点四连秒败根因**：编队（队伍10）页面警告
  「缺少【轻卫】或【铁御」、刻印激励 0/10（B 队 6/10），战斗内只部署 1 人且 toast
  「当前场上同调者数量不足，可尝试出战后备同调者」——自动化修不了编队构成，
  用户已手动重配队伍10（旒珠/云无月/玄戈/逸虚+谛卡/珑/晴雪）待下批重试；战败
  现在会 35s 级快速报败不再干等。⑤workflow.db 假标记已修正（会话期两次假完成
  把 E 写进 cleared，已 unmark；现 cleared=[A,B,C,D] period_end=2026-11-22）。
  ⑥**boss「不协和音·鱼叉将军」实测并固化自动化（2026-11-14 晚，用户拍板「固化一下」）**：
  从地图点 boss 标题/图标开面板，按钮叫「**开始降噪**」非「开始收录」，计分制
  （有效分贝/总分贝/本期最高分贝/今日降噪分贝，词条「镜花水月」，可用系统刻印），
  编队页可能为空 → 弹「编队成员数量不足，是否自动编队？」确认框（自动编队 7 人队
  实测 19532 分贝）；结算页「作战完成+有效分贝/总分贝」（无「达成波次」，fitting
  result 分类同样不认）；战后总结页（出战队伍/本轮分贝/重新降噪）点左上「返回」
  回 boss 面板；面板左侧「个人声量奖励」阶梯 1000~9000 逐档点图标领取（金额→图标
  实测偏移 +118,+20），首次通关后出现「快速降噪」；boss 开打不依赖 E 清（已收录
  回声 4/5 图标即可打）；boss 分贝计入个人累计声量（实测 0→19532，排名 NO.22→
  NO.20）；地图左下「猎区累计分贝奖励」页有「一键领取」。**自动化落地**：
  `_echo_boss_and_map_rewards` 挂在节点链之后（分支层 result["boss"]，不连坐节点
  链状态）——战斗闸门 =「重新降噪/快速降噪」在场或「本期最高分贝」≥ 顶档 9000
  → 跳过战斗只领奖励（重置期分数归零自动重开）；开面板顺序「点标题 → 没面板再点
  图标」（标题只弹「已收录」条）；空编队弹窗点「确认」自动编队；
  `_echo_boss_wait_settled` 处理作战完成→总结页→返回面板的 boss 专属收敛；
  阶梯领取 OCR 档位金额（x<0.20 列）+ 实测偏移点击、**认不出档位就不点**（2026-12-02 删掉
  原来的固定比例逐档盲点 `ECHO_BOSS_LADDER_FALLBACK`，改为返回「未领取」并落 flow_failures，
  detail 带面板当帧文字），
  已领档点击幂等；「猎区累计分贝奖励」页双证据（标题+一键领取，防地图同名入口
  字样误判）后「一键领取」→ 关 X → 回地图。回归：club_activity 套件 [12]+[13]~
  [17]（面板判定/分数读取/战斗闸门/空编队弹窗/阶梯偏移/分贝奖励页/接线不连坐）
  17 组 ALL PASS、py_compile/ruff 过；实机证据（截图+会话日志）在 tmp_echo_takeover/
  （未跟踪）。仍待下批：E 重试（新编队）、「已清节点面板形态」仍未探明（面板
  「开始收录」在场与否仍是唯一真闸）。
  **2026-11-30 #560/#561 补丁与 2026-12-01 #581 翻案（用户实锤）**：节点 B 开战约
  2 分钟回布阵页曾被判「疑似战败」（11-30 加的「离开过布阵页又回 deploy=战败」
  规则），布阵页同时补登记场景（点屏显 Esc 退场）。12-01 用户实锤：**回声猎区
  节点战斗分两阶段**，第 1 阶段打完正常回布阵页等重新布阵开打第 2 阶段——
  11-30/12-01 两张回布阵页取证帧都在 (~195,77) 稳定读到阶段指示「2/2」（置信度
  1.00），两天都是转阶段不是战败，节点 B 本周期从未打下来（已清标记只有 A）。
  修正口径：`_echo_wait_battle_settled` 见 deploy 回落先查 `_echo_deploy_phase_pending`
  （整框「2/2」或前缀，防「12/2」截断误配）——命中且未转过阶段（限 1 次）→
  `_echo_deploy_and_start` 重新布阵点「开始战斗」继续等收敛（共用本场 480s
  deadline）；没读到「2/2」或已转过仍回落 → 维持战败/未开打判定落证据；开场
  30s 未开打规则原样保留（`seen_non_deploy` 闸，开局没离开过布阵页不算转阶段）。
  首次开打与转阶段重开共用 `_echo_deploy_and_start`（别两处各点各的）。
  **连锁修复——战斗内设置面板补登记（#582/#583）**：布阵页/战斗中按 Esc 弹出的
  系统设置面板（导航「基础/图像/声音/战斗/隐私」+ 音量滑杆 + 底部红字「离开战斗」
  +「确认设置」，11-30 给布阵页登记的 Esc 退场正是弹它的入口），此前未登记 →
  恢复接力断链 → 拟合/试玩/训练场/每月有猫整链拖挂。判据双证据：「离开战斗」+
  ≥1 面板独有词（确认设置/后台静音/主音量/游戏版本），主界面设置页（无「离开
  战斗」）与战斗 UI 同名按钮（无面板词）都不误判；退出点「离开战斗」+ 确认框
  同轮补点（仿休息室模式），落点交下一轮恢复重新识别；登记在「战斗布阵页」**之前**
  （覆盖层先清）。回归 `suite_baijing_echo_phase_20261201`（检测口径/重开/战败/
  限额/30s 闸/点击失败 6 组）+ scene_registry [4.12]（真帧命中/双证据负样本/
  退场链/确认框变体/规则顺序）ALL PASS；未实机重跑，等次日批次实跑验证。
- **联合训练场入口层（2026-11-15 用户新增，`runtime/baijing_joint_training.py`）**：
  新活动「联合训练·捷速难逃」（外勤作战中心 → 联合训练场，2026-12-21 结束）。
  **玩法口径（用户 11-15）**：3 防区各 3 槽位摆队后**纯挂机推演**（无战斗），
  总进度 0%/180%；**每周结算**（周一 04:00 周重置——hub 页「6小时54分后结算」
  倒计时即距周一 04:00 的剩余时间）；摆队约束 **队长不可重复**；防区分期解锁
  （11-18 04:00 解锁下一个）。**phase 1 只读侦察**（用户拍板「先实装入口层」）：
  主界面 → 外勤（复用 fitting P_FIELD_ENTRY/field 判定）→ OCR 点「联合训练场」
  入口（区域限定 (0.50,0.50,0.78,0.66)，实测 (1220,616)@1919x1080；**未命中=skip
  不点击**）→ 防区页双证据判定 `_is_joint_zone_page`（标题含「联合训练」AND
  body 独有词「防区未完成/防区推演进度」≥1——hub 的「联合训练场」是标题超集
  但永无 body 词）→ 状态解析（未完成防区数/进度/结束与解锁文案）→ 快照 →
  左上返回 → `_ensure_main_ui`。挂 `baijing_flow` 4.7 步（拟合回归/角色试玩之后），
  失败不连坐；活动过期（EVENT_END=2026-12-21）直接 skip。**入口点击先点标签
  再按比例点图标兜底**（echo boss 同款，每次点击后都有页面验证）。实机帧
  `data/artifacts/ref_baijing_joint_{center,zones}_20261115.png` + OCR 转录
  `ref_baijing_joint_ocr_20261115.json`；回归 `tests/suite_baijing_joint_training_20261115.py`。
  **phase 2 待实机取证**：点「+」槽位后的选队页面（队长不可重复约束怎么落）、
  结算/领取界面形态、`weekly_flow` 门控写入。
  **2026-11-16 实机 6 连败与加固**：入口层首跑 22:38-23:21 六次「点击入口后
  未见防区页」——失败帧全是 hub 页（「联合训练场」标签原地不动），标签点
  (1220,616) 与目测图标点 (1047,605) 都没导航（同页拟合回归的标签点击每周
  成功，坐标系 `_ocr_scan` 明确屏幕绝对、echo 同链路实机成功——排除坐标系；
  弧形节点热区未探明）。修复：①裁六边形图标模板
  `assets/templates/白荆回廊-联合训练场入口.png`（(1042,580)-(1150,690)，避开
  会消失的道具角标），定位链改 **模板 → OCR 标签 → 静态比例**（网格重测图标
  中心 ≈(1070,630)），**模板+OCR 双未命中才 skip**，比例点只在入口确认存在后
  作第三点击（禁盲点不变）；②轮询间隔 1.0→0.8s 且**去掉点击后 2.5s 盲睡**，
  `_wait_zone_page` 返回轮询期间全部不同画面的签名摘要写进失败 detail（点击
  后短命页面/被弹回也能留证据）；③逐点击验证改 3 点循环（每点验证后再试
  下一点）。回归同套件 [4][6][7][8] 同步。
  **2026-11-15 17:07 E 节点战败（配队重置后仍败）**：取证帧为回图后地图
  （A~D 绿勾、E 无勾）——结构化记录明确「节点 E 战败（任务失败），未收录」；
  战败页双词判定按 11-14 口径正常工作，未写已清标记（下次自动重打）。E 仍需
  人工看编队/刻印（自动化只负责开打与如实回报）。
  **2026-12-05 形态切换（用户截图+口径）**：布阵页站位角色头像正上方有一枚蓝紫
  六边形图标，图标下方文字「攻击」（橙红）/「防御」（蓝），**点图标即切换**；用户
  要求开打前点一下切到防御形态（E 连败根因之一是只部署 1 人站不住，防御是实测
  解法）。实现 `_echo_read_form` / `_echo_form_center` / `_echo_switch_defense_form`，
  接线在 `_echo_deploy_and_start` 的 `_wait_deploy_settled` 之后、点「开始战斗」
  之前。**只在首次开打切一次**：该函数虽被首次开打与转阶段重开共用，但带有
  `switch_form` 开关，转阶段调用方传 False（用户 2026-12-05 口径：转阶段是同一场
  战斗的第 2 阶段，阵型/形态第 1 阶段已定，不需要再切）。
  **判定区必须限定头像行 (0.18,0.72,0.40,0.90)**：同帧顶栏 y≈51 也有「攻击 3258 /
  防御 1129」两个属性标签，全窗匹配会稳定误读成 attack 并对顶栏坐标盲点。
  OCR 实测两词置信度均 1.00（离线用用户两张 1919x1079 截图验证），故按**文字判定 +
  点文字中心上方 42px（1920 口径，随窗宽缩放）的图标**，不做颜色阈值（配色随队伍
  主题变，文字更稳）。安全侧三条：①已是防御 → 幂等不点；②读不到形态 → 一律不点
  返回 failed（盲点切错形态比不切更坏）；③点完复读确认翻转，未翻转补点 1 次为上限。
  **切换失败不拦开打**：形态只是战力加成，只告警并按原形态开打，绝不因切不成中止
  节点链。回归 `tests/suite_baijing_echo_form_20261205.py`（10 组，含「转阶段重开
  零切换」端到端断言）ALL PASS，已登记 CI；`suite_baijing_echo_phase_20261201` /
  `suite_baijing_echo_deploy_return_20261130` 同步回归通过。**仍待实机验证**：真实
  布阵页点图标后是否稳定翻转。
- **角色试玩（试玩关卡）周期活动（2026-11-19 用户截图接入，`runtime/baijing_trial.py`）**：
  入口：主界面「活动中心」（OCR，底栏区域 (0.55,0.86,0.45,0.14)）→ 活动页左列
  「试玩关卡」→ 试玩页双证据 `_is_trial_page`（「开始试玩」AND「体验角色完成关卡
  领取奖励」；左列菜单与 hub 同词，只认按钮+正文）。角色缩略图条 5 槽（NEW 徽标
  y≈0.233 下方，x=0.674/0.738/0.798/0.861/0.924），逐槽点选后「开始试玩」进编队页，
  战斗段**复用拟合链**（作战开始 → [布阵] → 开始战斗 → 挂机 → 结算点空白；
  未见布阵页按「直接进战斗」兼容，结算后可能有「新物品已存入」领奖弹窗，点
  「点击屏幕继续」回试玩页）。周期：用户口述约 14 天刷新 → `baijing_flow` 4.6 步
  独立日期门控（meta `periodic_flow:BAIJING_TRIAL`，成功才写日期、失败下批重试）；
  挂拟合回归之后、联合训练场之前（试玩退场停哪页不确定，joint 的 `_ensure_main_ui`
  兜底恢复）。**v1 边界（未实机验证）**：已完成/已领状态 UI 未取证——槽位点开
  不满足双证据或点「开始试玩」原地不动即跳过该槽，绝不盲点；**「获取同调者」是
  抽卡入口，任何情况下不点**（FORBIDDEN_TEXTS 防呆 + 套件断言）。实机帧
  `data/artifacts/ref_baijing_trial_20261119.png`；回归
  `tests/suite_baijing_trial_20261119.py`（文本快照+截图矩阵+门控+打桩全流程）。
  **待实机校正**：完成态 UI、超过 5 个角色时的滚动（结算页文案已 12-07 #689 取证登记，见下）。
  **编队页版式与拟合不同（2026-12-03 补，两轮同型失败）**：试玩「开始试玩」后停的
  编队页只有「作战开始 + 详细属性 + 编队队长」，**没有**拟合编队页的「队伍/载入队列/
  自动编队」——`_is_team_page` 要求「作战开始」AND 编队标记 ≥2 因此恒不成立，白等
  `WAIT_TEAM` 15s 判 unknown 失败（12-02 09:17 #604、12-03 20:39 #636，两帧截图
  分别是伊琅相思 / 言雀版式）。同时日常「恢复主界面」也不认这页（#603/#637），只能
  连按 2 次 ESC 硬退。修法两处：① `baijing_fitting.TEAM_MARKERS` 补「编队队长」
  （实拍三帧 OCR 0.92~0.93，稳定带噪字「三编队队长三」）；② `baijing_scene.SCENE_RULES`
  补「角色试玩编队页」（`_trial_team_page_hit` = 作战开始 + 编队队长双证据，退出走
  左上「返回」零 ESC；排在战斗布阵页之后、关卡页之前——那两页按钮分别是「开始战斗」
  「进入关卡」，互斥不串）。**新增同类活动前先确认编队页版式是否复用拟合那套标记**，
  否则整套 `_is_*_page` 双证据会集体落空。回归 `suite_baijing_trial_20261119`
  [2b]（含 12-03 真实失败帧回放）+ `suite_baijing_scene_registry_20261026` [4.13]。
  **开战前技能介绍浮层（2026-12-05 #664/#665 补，12-04 #646/#647 同因）**：点「作战
  开始」、加载 100% 后，游戏先弹**该角色的技能介绍浮层**（半透明面板：角色名 + 职业
  定位 + 主动/自动/异核技能逐条说明，右上角只有图标 X，背景是战斗地图），不点掉进不了
  布阵页。旧逻辑两处都不认：`classify_trial_page` 判 unknown → 等 20s 失败；日常恢复
  也判 unknown 落"需要补登记"。判据双证据：「异核技能」+（「主动技能」或「自动技能」）
  ——任务列表只有「同调者的任意非异核技能升级1次」带前者，布阵页只有「6/10 施放主动
  技能后触发」带后者，都不满足。修法：① 试玩链加 `skill_intro` 页 + 等待循环里点 X
  后继续等 deploy/battle；② `SCENE_RULES` 补「角色技能介绍浮层」（`_click_skill_intro_close`
  模板「白荆回廊-关闭.png」优先、实测比例 (0.806,0.322) 兜底，模板命中点 #665 当帧
  (1548,348)@1920x1080）。同轮还修了两个次生误命中（#665 实锤）：
  ① `_pick_result` 的反向包含（OCR 文本 ⊆ 规则词）让设置面板「显示」页签命中活动公告
  的「本期不再显示」→ 活动公告规则加 `exact_only`（与「计划等级提升」同口径）；
  ② `_scene_exit_battle_settings` 的确认框用 ("确认","确定") 点到正文「确定离开当前
  战斗吗？」中心 (951,477) 等于没点按钮 → 改为优先点「离开战斗」按钮本体并
  `exclude=("吗","？","?","当前")`。**新增"带 X 的浮层"登记时，先确认 OCR 里有没有
  只言片语的通用词（如「显示」）会被 `_pick_result` 反向包含命中别的规则。**
  回归 `suite_baijing_trial_20261119` [1]/[5c] + `suite_baijing_scene_registry_20261026`
  [4.14]，`suite_page_judgement_policy` 登记 `_is_skill_intro_page`。
- **角色试玩是「技能同调」教学关，打赢前会被强制暂停（2026-12-06 #675，14 天连败根因）**：
  试玩战斗**不是**波次制——HUD 顶部是目标条「击败所有敌人 1/1」，**没有「当前波次」**，
  故 `baijing_fitting._is_battle_page` 照抄波次制判据会整场判 unknown（已补登记目标词，
  仍走「目标词 AND HUD 标记」双证据）。更要命的是**游戏会中途强制暂停弹「技能同调」
  教学浮层等玩家操作**，此时挂机循环只轮询 OCR 从不交互，12-06 17:35→17:42 整场停在
  暂停页空等 420s 超时（「未结算（unknown）」），14 天门控下试玩一次没打过。
  画面给了**两条**指令，必须按顺序都走，缺一条照样卡住：
  - ① **第 13 号「点击空白继续」**（(614,760)@1920x1080 → 比例 0.320,0.703）是**教学浮层
    自己的提示**，指示点空白处关掉浮层——**不是**战斗继续键；浮层在时它会吞掉按钮点击，
    只点「继续」战斗照样卡在暂停页。
  - ② 右下角「继续」键（(1819,963) → 比例 0.947,0.892）= 恢复战斗（对应顶部提示
    「点击右下角按钮，或使用技能指令继续战斗」）。
  实现：`baijing_trial._wait_battle_settled` 检出暂停态（暂停中/PAUSE/技能同调）后，
  浮层提示在场就先点它（3s 冷却，不点「继续」），下一轮浮层没了再点「继续」（6s 冷却）；
  两处都 OCR 定位 + 比例兜底。**「点击空白继续」含「继续」子串，两个区域必须互相隔开**
  （`REGION_TUTORIAL_DISMISS`=(0.20,0.60,0.55,0.78) vs `REGION_RESUME`=(0.70,0.78,1,1)），
  否则 `_ocr_best_match` 会把浮层提示当继续键点。
  **教训：看到画面上写着「点击 XX 继续」先分清是哪一层的提示**——浮层提示与战斗继续键
  同名不同物，坐标差 1200px。回归 `suite_baijing_trial_20261119` [5d]/[5e]。
- **试玩结算面板是「任务完成」族，与拟合「作战完成」不同（2026-12-07 #689 补，打赢后首次取到结算帧）**：
  战斗打赢后落的结算面板是标题「任务完成」+「获得战利品」区块（当帧另有 关卡目标/
  守卫战术终端/击败所有敌人/执行官等级/暂停，取证
  `flow_failures/20261207_110006_BaiJingTrial_挂机结算.jpg`，日志实锤 10:54:35 起
  页面恒为 battle、空等到 420s 判「未结算」）。**当帧 OCR 三条战斗证据恰好凑齐**：
  「守卫战术终端」含战斗标记「战术终端」、「击败所有敌人」是目标词、「暂停」是 HUD
  标记——旧判据把结算面板整段误判成 battle，挂机循环根本不认它是终态。修法三处：
  ① `baijing_trial` 补 `TRIAL_RESULT_MARKERS=（任务完成，获得战利品）` 双证据判页
  `_is_trial_result_page`，插在 `TRIAL_PAGE_CHECKS` **battle 之前**（判序错了会被
  战斗判据抢走，等于没登记）；② `_wait_battle_settled` 把 `trial_result` 计入已结算；
  ③ `_back_to_trial_page` 退场交替——第 1 次点空白（拟合同款 P_RESULT_CONTINUE），
  仍在本页第 2 次改按 ESC（#522 实证这族结算页点中心只能翻标签、ESC 一次即出），
  退到哪页交下一轮判页，若退成领奖弹窗/物品浮层由既有分支接着处理。
  **教训：新结算页登记时先对着帧核对它会不会撞现有判据**——结算面板自带战斗标记
  是常态（关卡目标重述+HUD 透出），只加标记不控判序等于白加。日常恢复侧无需新增：
  场景登记表「战斗结算」（#522）判定词（任务完成/获得战利品/执行官等级 ≥2 且带
  战利品）已覆盖该面板，失败路径的 `_ensure_main_ui` 能 ESC 退关。回归
  `suite_baijing_trial_20261119` [1]/[5f]/[5g]/[7c]（#689 失败帧真实 OCR 回放，
  改前为 battle）+ `suite_page_judgement_policy` 登记 `_is_trial_result_page`。
   **待实机验证**：点空白/ESC 后落点（试玩页/领奖弹窗/其他）未实机取证，首跑按
   取证帧校正。
- **开战前特性介绍弹窗（2026-12-08 #704 补，#664 技能浮层的姊妹弹窗）**：点「作战
  开始」加载完除技能介绍浮层外还会弹**特性**介绍弹窗——左侧半透明面板：角色名
  （「司旸」）+ 职业名（「游徒」）+ 定位标签（「输出·爆发·元素区域」）+ 四句特性
  描述，右上角纯图标 X 同技能浮层位 (1548,348)@1920x1080，底部无按钮（取证
  `flow_failures/20261208_101623_BaiJingTrial_作战开始.jpg`）。**帧里没有「异核技能」
  四连字**（只有「异核充能/异核可降低」），#664 判据落空 → 试玩链「技能浮层关闭
  0 次」、20s 判「作战开始」失败；同帧 10:16:30 每日流程场景恢复也落假失败（#704）。
  判据（铁律双证据 + 排除词）：职业名「游徒」+ 特性机制词（异核/元素反应/输出·爆发）
  ≥1，排除词（作战开始/编队队长/开始试玩/体验角色/异核技能）任一在场即让路——
  编队页角色卡与试玩页角色名区可能出现职业名、技能浮层帧带「异核技能」，靠排除词
  三方互斥。X 关闭模板 region (0.55,0.18,0.92,0.45) 与技能浮层一致、比例兜底
  (0.806,0.323)、模板阈值 0.80——**X 与技能浮层同位**（#729 12-09 实锤：#729/#704
  两帧模板匹配最佳点均在 (1548,348)；#704 登记时目测的 (775,310) 系误判，12-09
  试玩链按旧值连点 7 次 + 场景恢复 20+ 次全落空才修正；特性面板底色与技能浮层
  不同，同模板实测最佳分 0.813 < 0.85，阈值卡 0.85 会在模板路径落空）。两处接线：
  ① 试玩链 `_is_trait_intro_page` 插 `TRIAL_PAGE_CHECKS` skill_intro 之后（同 #689
  教训排在 battle 之前——弹窗叠在战斗地图上，帧里若恰好有 HUD 词会被战斗判据抢走），
  `_run_single_slot` 开战前等待循环补 trait_intro 分支点 X 后继续等 deploy/battle；
  ② `SCENE_RULES` 插「角色技能介绍浮层」之后（每日流程恢复同帧即认）。
  **试玩角色每期轮换（14 天），下期职业名不同判据会失效**——判不中照常落取证帧，
  按新帧把新职业名补进 `TRAIT_INTRO_MARKERS` 即可（#664→#704 同款取证驱动演进）。
  回归 `suite_baijing_trial_20261119` [1]/[5h]/[7d]（#704 失败帧真实 OCR 回放，改前
  unknown）+ `suite_baijing_scene_registry_20261026` [4.15] + `suite_page_judgement_policy`
  登记 `_is_trait_intro_page`。**关闭后落点（战斗页/布阵页）未实机验证**。
- **有猫兑换每月购买**（`runtime/baijing_cat_exchange.py`，2026-10-25 用户新增需求）：
  「有猫零售 → 有猫兑换」页每月刷新，可以每月买点小东西；清单做成配置
  `app_config.json → baijing.cat_exchange.items`（2026-10-25 时待定；**2026-11-01 用户
  已确认，见下方清单**），清单为空时每月任务只报「待定」、**不进商店、不买任何东西、
  也不写月度 meta**（清单补上后本月还能补跑）。
  挂在 `baijing_flow._maybe_run_monthly`（月一次，meta 键 `monthly_sequence:baijing_cat_exchange`），
  一条龙里排在周常之后、关游戏之前；结果落 daily_progress（task_key=`monthly`）。
  定位策略与俱乐部商店**相反**：那边「扫价格按钮全量买」，这边「按清单点名买」，
  主锚是**商品名**（名称 OCR 置信度下限 0.45），价格只做预算校验：
  - 左列入口（**2026-12-02 改为语义定位，别再写死坐标**）：`open_cat_exchange` 走
    `baijing_common._resolve_column_entry`——命中「有猫兑换」就点它自己的中心，
    漏识才按列序表 `RETAIL_SIDE_ORDER` 取最近的具名邻居 × 实测行距推算，两级都给不出
    坐标就失败并落 `flow_failures`（flow_key=`BaiJingCatExchange`，detail 带整列快照）。
    点完页面标记不出现会再取一帧重定位（零售子页共用同一条左列，能自愈）。
    旧写法是窄带 fy 0.44~0.53 + 兜底点 (0.105,0.489)（2026-10-25 参考图
    `artifacts/ref_baijing_cat_exchange_20261025.png` 实测定标）：**2026-11-26 更新撤掉
    列首「有猫推荐」后整列上移一行**，「有猫兑换」实际到了 fy 0.421（159/233 行位由日常侧
    「精选礼包」命中点从 11-25 的 y=233 变成 11-27 起的 y=159 交叉证实），窄带拦掉命中、
    兜底点落到下一行「特级商店」→ 12 月购买连续落空（12-01 是主界面判定、12-02 是入口定位）。
    页签行 fy 0.200（小猫礼品/大猫兑换/橘猫尊享/活动拾遗/动态立绘，页面特征取后两个）；
    商品名行 fy 0.483/0.795，五列 fx 0.280/0.433/0.587/0.741/0.895；
    价格数字在名下方 0.035 窗高、数字中心比名中心右移 0.013 窗宽（这两处仍是窗内比例，
    但都是**相对商品名**的偏移，不是绝对行位）。
    列里新增/改名条目时补 `RETAIL_SIDE_ORDER` 一行即可；回归 `suite_baijing_column_entry_20261202`。
  - **价格数字 OCR 召回只有约 60%**（个位价 6/6/6/6 全部漏检）→ 价格读不到时按
    「名+0.013w / 名+0.035h」比例兜底点价格按钮，**不要**因为读不到价格就放弃；
    但**设了 max_price 又读不到「合计」金额时一律不买**（宁可漏买不可超支）。
  - 弹窗复用商店同款「内容/合计」特征（**不要**用「购买」当特征：买完变「已购买」，
    子串匹配会让弹窗判定永远为"仍在"，每次都判失败重试）。
  - 状态口径：点完没弹窗要**复扫该列售罄标记**，区分「已买完」与「没点到」；
    「未找到」（商品不在当前页签/需翻页）与「已买完」分开记，**只有全部已买完才报 already**，
    其余一律 failed（宁可报失败也不报假成功）。
  - **只覆盖当前可见区域**（商店右侧还有翻页箭头，翻页未实现）→ 找不到就报"未找到"，需要时再补。
  - **2026-11-01 清单已定（用户确认）**：小猫礼品每月只换 **同调线索**（角色抽卡券）、
    **一刹闪回**（记忆烙痕抽卡券）、**心迹**，别的都不换；两张券每月库存各 5（单价 40），
    按用户选择「买满库存」；心迹库存 1（单价 160）。`items[]` 新增 `qty`（缺省 1）：
    逐件走「点商品 → 购买 → 弹窗确认」，**不点「最大」**——本页签的「最大」按钮没实测过，
    逐件只依赖已验证的单件路径；2026-12-02 起配置里写 `max_qty` 直接返回 `max_unsupported`
    并落取证（无文字 + 未定标 = 不盲点），不再是"顺手按比例点一下"。部分买到（库存不足/点击失败）仍报 success，但 detail 带
    `未买满：同调线索 3/5(sold_out)`；中途停止不写 success（避免月度 meta 误记完成）；
    全部买到 `purchased` 按件计数（同调线索×5 → `items=["同调线索×5"]`）。
    新参考图 `data/artifacts/ref_baijing_cat_exchange_20261101.png`（1919x1079）：OCR 实测
    同调线索 0.70 / 一刹闪回 0.78 / 心迹 0.65，价格 40/40/160 全部可读，`剩余5件/1件` 不误判售罄。
  - 回归：`tests/suite_baijing_cat_exchange_qty_20261101.py`（qty 解析 / 逐件循环 / 部分买到 /
    already / 窗口丢失 / 用户停止 / 默认清单静态断言 / 新参考图 OCR）+ 旧
    `data/artifacts/test_baijing_cat_exchange_20261025.py`（几何定标 + 月度门控等；
    月度断言已改为当前月份动态生成，避免过月假失败）。
### 白荆启动器「开始游戏」定位范围 (重要, 2026-11-02)

**事故**：2026-11-02 17:53 / 18:01 两次白荆一条龙失败（flow_failures #145/#146），
日志表现是「游戏本体进程 GateMK-Win64-Shipping.exe 未启动（超时 300s）」。
**模板 `assets/templates/白荆回廊-开始游戏.png` 没问题**（181x54，模板连续 3 次「定位失败」是
对的——按钮当时根本不在屏幕上）。

**根因链（自己干扰自己）**：

1. 跑日志的 cmd 控制台把白荆启动器整个盖住（失败截图
   `data/artifacts/flow_failures/20261102_180142_BaiJing_等待游戏进程.jpg`
   全屏只有 `C:\WINDOWS\system32\cmd.exe`）。`automation_controller._click_game_window_after_launch`
   只是「点游戏窗口中心」，盖住的窗口点不到，控制台照样在最上层。
2. `runtime/baijing_flow.py::_find_and_click` 调的是
   `ocr_and_template_match(target_text, tpl, logger, hwnd=None)`——**既没 hwnd 也没 region**，
   模板匹配和 OCR 都是全屏。
3. 模板找不到 → 兜底的全屏 OCR 读到**控制台里自己的日志行**
   `[白荆回廊] 启动: 点击启动器「开始游戏」按钮` / `已点击启动器"开始游戏"`，
   RapidOCR 把「开始游戏」读成独立文本框（conf 0.80），落点 (918, 976) / (827, 976)
   **都在控制台区域内** → 点击打在日志上 → 启动器没被点到 → 300s 超时。
4. 防护网漏了：`[OCR防护] 🚫 硬拦截日志污染文本 0 条（保留 130 条）`——硬拦截只剔
   「带日志特征串」（`GameAutomation:xxx` / `Traceback`）的条目，那行「开始游戏」不含
   特征串反而被保留；`⚠️ 识别区域疑似包含日志/控制台窗口（命中 7 条特征文本）」只告警不拦截。

**修法**（`runtime/baijing_flow.py`）：

- 新增 `_resolve_launcher_window()`：按进程 `Seed_OB_Prod.exe` 找启动器窗口，回退标题含
  「白荆回廊」（要排除游戏本体窗口，标题同款）。`_wait_launcher_window(timeout=30)` 等它出现。
- 点「开始游戏」前 `_focus_game_window()` 置顶；之后模板匹配与 OCR **都传
  `hwnd=启动器窗口` + `region=窗口矩形`**，物理上不可能再命中控制台。
- 命中点二次校验 `_point_in_window()`，窗外命中（控制台里的同名文字）一律丢弃。
- 再加一道精确防线 `_point_covered_by_other_window()`：用 `win32gui.WindowFromPoint`
  看命中点那一像素的顶层窗口是不是目标窗口——矩形命中还不够，控制台只压住启动器
  一角时坐标仍在矩形内，但合成点击会落在控制台上；压住就先抬高自己再确认一次。
- 窗口被遮挡 ≥30% → 先置顶再识别；置顶后仍 ≥90% 被挡 → 本轮**不识别**。
- **拿不到目标窗口就拒绝全屏识别**直接失败（`_find_and_click` hwnd=None 直接 return False）。
  这条是本条事故的核心教训，别再加回去。
- 点击后校验：`_wait_process(..., on_wait=_diagnose)` 在等待超 60s 时调
  `_diagnose_launcher_state()`，把「启动器窗口还在吗 / 按钮是否还在原位 / 被遮挡多少」
  写进日志，并**写进 flow_failures 的 error 字段**（以后一眼能看出点击是否生效）。
- 失败取证现在传 `hwnd=启动器窗口`，截图按启动器窗口区域抓（不是全屏）。

**通用教训**：日志里出现的文字（按钮名、页签名）就是 OCR 的高危诱饵。
凡是「点某个按钮」，都必须限定在目标窗口内识别；全屏 OCR + 日志窗口 = 必然点歪。
参见「OCR 防护两条铁律」与 `ocr_click_tester._ocr_scan` 的窗口遮挡检测。

回归：`tests/suite_baijing_launcher_scope_20261102.py`（11 组：点内判定 / 拒绝全屏 /
限定窗口识别 / 窗外命中丢弃 / 命中点被别窗压住 / 遮挡不识别 / 窗口不可用 /
等待期诊断回调 / 点击后诊断文案 / 流程层拒绝全屏 / 静态接线断言）。
### 白荆回廊任务列表防护 + 零售/俱乐部自保 (重要, 2026-10-22)

**10-21 事故复盘**：日常只完成 3/15、活跃度 20/100，flow_failures 显示俱乐部连续
3 天失败，零售礼包被跳过且**无记录**（用户看不到漏买）。根因链：
① 研发室收取后任务列表面板被关回主界面，`_wait_task_list` 被主界面右下角 2 字
「任务」按钮文字**反向子串命中**（候选含"日常任务/任务列表"等长词时，
`_ocr_best_match` 规则"OCR 文本 ∈ 候选 且 ≥2 字符"让 2 字"任务"通关），
假阳性判"列表已打开" → 之后 5 个任务的找行全部在错误界面空转（每行 6 次滚动 ≈21s）；
② close_task_list 的 OCR「关闭」被新手引导气泡「点击按钮或空白区域关闭」(conf 0.89)
截胡，点它无效 → 判未回主界面 → 俱乐部+零售被 `back_ok` 门禁整体跳过。

**四项修复（全在 `runtime/baijing_daily.py`）**：
1. **`TASK_LIST_MARKERS` 只留强特征且不含「任务」二字**（累计活跃度/主线指引/
   一键领取/全部领取/领取奖励）。反向子串陷阱是主因，候选含"任务"即死。
2. **`_ensure_task_list_open`**：`process_task_list` 每个任务处理前（研发室/记忆/
   茶憩/友情/战斗循环/领取循环/重扫共 7 处）强特征快检列表在屏（`_wait_task_list`
   snapshot=False 不覆盖快照），丢了就 `open_daily_task_list` 重开，重开失败记
   warning 跳过该任务，不再空转。
3. **`close_task_list` 失败后重开列表再关**：`_ensure_main_ui` 3 轮没回主界面的
   中间态，重开任务列表（面板有可靠关闭按钮模板）再走 2 轮 ensure。
4. **`_enter_club_page` 入口重试**：原有两轮特征验证之外，补"重试点入口 +
   第三次特征确认"，不点了就算。

**零售/俱乐部自保（10-21 深夜先做的一批）**：
- 新增 `_ensure_main_ui`（文件头规划的步骤 1，之前一直没实现）：检测→消遮挡→
  点关闭（OCR `exclude=("点击按钮","空白区域")` 排引导气泡 + 模板兜底）→ESC→再检测，
  最多 MAX_CLOSE_ATTEMPTS 轮；`close_task_list` 是其薄包装（失败时加重开恢复）。
- `buy_daily_free_gift_pack` / `claim_club_daily_reward` 开头改为先 `_ensure_main_ui`
  自保，**移除主流程 `back_ok` 门禁**（close 失败不再连坐跳过），gift 循环内
  attempt>1 也 ensure 一次。
- **skipped 也落 daily_progress**（`daily_gift`/`club_daily`）：10-21 静默跳过
  无记录，用户看不到漏买；现在 skipped 带 detail 落库，邮件/卡片可见。

**测试**（7 个套件全绿）：
- `artifacts/test_baijing_task_list_guard_20261022.py`（21 项：四项修复逐一锁定，
  含"主界面 2 字任务按钮不得假阳性"防回归断言）
- `artifacts/test_baijing_ensure_main_20261022.py`（12 项：ensure 五场景/自保/门禁移除/skipped 落账）
- 既有 5 套件回归（daily_fixes/club_daily/club/shop/max_qty）ALL PASS。

**串行跑测试的坑（2026-10-22 实测）**：测试进程共享鼠标物理位置——mock 没覆盖
`bd.pyautogui` 时，`_ensure_main_ui`/`baijing_shop` 的裸 `pyautogui.press("escape")`
会真实执行，pyautogui 所有函数（**含 press 等键盘函数**）都带 fail-safe 检查，
鼠标恰在角落就 FailSafeException（单独跑碰巧过、串行跑炸）。**所有 mock 测试的
Env 都必须隔离 `mod.pyautogui`**（press 记录式），三个旧测试已补。

#### 2026-10-24 日常 1/15 事故：特征撞车 + 返回死循环

当天 12:12 一条龙只完成登录 1/15、活跃度 5/100，两处根因：

1. **`LAB_DIALOG_MARKERS` 里的「白荆穹顶」撞车**：任务行描述「在白荆穹顶的初级
   研发室…」和收取提示「资源已存入白荆穹顶仓库」都含这四个字，弹窗关掉后
   `_close_lab_dialog` 仍判"还开着"→ 补按 ESC 把任务列表一起关掉。现在特征只留
   「当前设施生产情况/一键收取」，并在关闭循环顶部先判结果列表（`TASK_LIST_CORE_MARKERS`）。
2. **`_return_to_task_panel` 对静态「确认」文字死循环**：记忆烙痕强化后页面上有个
   点不动的「确认」，原实现每轮都点同一坐标、从不 ESC，卡 2 分钟；后续任务全部
   "列表不在屏"跳过。现在同坐标连续命中判定为静态文字，改走 ESC；并补点
   「点击屏幕继续」过场遮罩。
3. **`_ensure_task_list_open` 重开失败时先 `_ensure_main_ui`**：原来只重试找
   「任务」按钮，界面卡在子页面时永远失败并连带跳过整轮。

回归：`artifacts/test_baijing_stuck_recovery_20261024.py`（5 组）+
既有 7 套件 ALL PASS。注意 `runtime/baijing_daily.py` 目前是**未跟踪文件**，
`git diff` 看不到改动，别误以为没改。

#### 2026-10-25 白荆一条龙心跳盲区（看门狗误杀，已修）

- **事故**：提权单跑白荆，冷启动等游戏本体 4 分钟 + 进入阶段耗满后，任务
  09:28:41 启动、09:38:41 被 task_heartbeat_watchdog 按"600 秒无心跳"强杀
  （整点 600s，一个 beat 都没有）。根因：`execute_task` 开任务即启动看门狗，
  但 `beat()` 只写在 `_monitor_game` 循环里——白荆走 `run_baijing_full_flow`，
  全程零心跳。10-24 GUI 跑 446s < 600s 纯属侥幸没炸；**任何白荆一条龙总时长
  超 10 分钟（冷启动基本必超）都会被腰斩**，哪怕提权跑。
- **修复**：`runtime/baijing_flow.py::_make_stop_check_with_heartbeat` 把
  `controller._heartbeat.beat()` 挂到 stop_check 每次轮询上（白荆流程所有长循环
  本就轮询 stop_check）。线程真卡死 → 停止轮询 → 心跳停 → 看门狗照常兜底，
  保护不失效。回归 `artifacts/test_baijing_heartbeat_20261025.py`（13 项：
  纯逻辑 7 + 全流程接线 3 + 停止传播 3）。修后实测 795s 全程无看门狗干扰。
- **遗留疑点（当天已修，2026-10-25 下午）**：末轮重扫 0/15 + 叶脉漏领的根因
  是 `_dismiss_overlay` 的「关闭」模板撞上**任务面板自己的右上角 X** (1847,159)：
  无弹窗时也稳定命中（conf 0.968），一点面板就没了。日志实锤链：09:58:20.939
  "列表已打开" → 09:58:21.466 dismiss 点 (1847,159) → 重扫 6 屏 0 行（快照里
  列表明明开着）；领取循环同样每轮"误关面板→重开"空转烧掉 12 轮。四项修复
  （全在 `runtime/baijing_daily.py`）：① `_in_host_panel_close_zone`（窗口相对
  fx≥0.88, fy≤0.25）命中即跳过不点，中央弹窗 X 不受影响；② `CLAIM_EXCLUDE`
  加「已领取」——那是行内状态文字不是按钮，曾 3+ 轮点了没反应；③ 重扫前奏
  改为先 dismiss 后 ensure（自愈顺序）；④ `scan_daily_task_states` 首屏 0 行
  且全窗 OCR 无列表强特征 → 立即止损 + `_record_step_failure` 落库，不再白滚
  5 屏。另：叶脉入口加 `_ensure_task_list_open` 自愈（此前默认面板还开着，
  在错误界面上找 tab 永远找不到）、失败补 `_record_step_failure` 埋点（此前
  只有 warning，flow_failures 查不到）。回归
  `artifacts/test_baijing_scan_churn_20261025.py`（22 项）+ 既有 9 套件全绿；
  `daily_fixes` 的 LeafHarness 需补 mock `_ensure_task_list_open`（不 mock 会
  在 NoSleepTime 冻结时间下把真实 `_wait_task_list` 跑成死循环，已补）。

#### 2026-10-25 17:49 / 19:06 提权实跑结果（最终 10/15，活跃度 85/100）

- **17:49 第一轮**（`artifacts/run_baijing_only_20261025.py` 经 UAC 启动）500s：
  日常 9/15、活跃度 70/100、叶脉联结=True、免费礼包=failed、俱乐部=skipped；
  没有 UIPI / 看门狗 / 游戏崩溃干扰。
- **19:06 第二轮** 391s：本地记录 10/15、85/100，免费礼包=**already**；
  但其中茶憩是**假成功**：本地记 1/1，游戏内实际仍 0/1（19:50 截图实锤）。
  真实当时应为 9/15、70/100，之后补完 5 次战斗才是 105。
- **免费礼包 failed 是误报**：同一天上午 09:59 已领过「每日外勤赠礼」，
  17:49 强制重跑时商品已从货架消失。修复：`buy_daily_free_gift_pack` 开头读
  今日 `daily_progress` + 新增 `task_meta` 日标记
  （`baijing_daily_gift:<date>`，一天只写一次、不会被后续失败覆盖），
  success/already/标记命中直接返回 already。回归
  `artifacts/test_baijing_gift_guard_20261025.py`（11 项）。**注意**：该守卫会
  读真实 DB，所有调用该 handler 的旧测试（shop/ensure_main）必须 mock
  `_baijing_task_status_today` / `_daily_gift_marked_done` / `_mark_daily_gift_done`。
- **茶憩假成功（2026-10-25 19:06，已修）**：`_handle_tea_break_task` 末尾
  `return _return_to_task_panel(...)`——只要能回到任务面板就 True，caller 随即
  `tea_state["done"]=True`；最终重扫的 `old.done or st.done` 也无法纠正。实际
  那轮既没看到茶憩场景/摘要，游戏内仍是 0/1。修复：① handler 必须有
  **茶憩场景或结束摘要**证据才 True，否则 `_record_step_failure` + False；
  ② `process_task_list` 不再乐观写 tea done，最终以任务列表重扫为准（重扫失败
  保守判未完成）；③ 点确定后有时**直接进休息室 3D 场景**（19:50 截图 OCR：
  午后茶憩/拜访他人/布置模式，左下茜茜/伊琅相思/卯绒绒），此时点左下第一个
  头像（约 (0.057,0.83)）再走场景/摘要，不再死等角色选择页标签。回归
  `artifacts/test_baijing_tea_false_positive_20261025.py`（13 项）+
  `test_baijing_tea_marker_20261025.py`（同调者位阶长词保留）。
  截图证据 `artifacts/flow_failures/20261025_195202_BaiJingDaily_午后茶憩.jpg`。
  **教训：任何 UI 流程的"成功"只能是任务行/接口的真实结果，不能是"回到面板了"
  这种中间状态。**
- **「完成5次战斗」目录修正 + 指定次数=2**（2026-10-25 用户弹窗截图实锤）：
  日常实际有 16 项，包含「完成3次战斗」(10) 和「完成5次战斗」(4/5, 20)；
  旧目录只有前者且误称「完成2次战斗」，所以本地活跃度一直少 20。已改为
  `battle_3` + `battle_5`，理论总分 160。四个关卡任务各 1 场只有 4 场，
  `process_task_list` 现在给**本批第一个实际执行**的关卡传 `battle_count=2`：
  「快速战斗设置」弹窗里点一次蓝色 `+`（`IMAGING_DIALOG_PLUS_BTN=(0.580,0.570)`，
  来自用户 1919x1079 截图，HSV 蓝钮中心实测一致），再点确认；其余三关仍 1 场。
  这样 2+1+1+1=5，完成 5 次战斗后本地/游戏内都是 105。回归
  `artifacts/test_baijing_battle_count_20261025.py`（15 项，含截图比例校验）。
  **注意**：同一天四个关卡任务已完成时本批不会进关卡，2 次逻辑只在
  新一天/关卡任务未完成时触发；不要用当天已完成的状态判断功能没生效。
- **剩余 5 项本来就没自动化**（只记录不跳转）：回廊漫巡、卓越道路、技能升级、
  击败60、休息室小游戏。当前自动化覆盖 16 项中的 11 项，满打 105/100；
  这 5 项要实现才拿得到更高分（回廊漫巡 20、击败60 10 等）。

#### 2026-10-26 休息室 / 关注特写：ESC 无效的场景态必须独立处理

- **事故链**（12:47-12:53 日志 + 两张 flow_failures 截图）：午后茶憩点「确定」后掉进
  **休息室 3D 场景** → 旧代码按 10-25 的经验点左下第一个角色头像 → 进入的其实是
  **「关注」特写镜头**（画面只剩莫红袖 + 右上「退出关注」）→ 茶憩场景/摘要永远等不到
  → `_return_to_task_panel` 连按 5 次 ESC（**这两个界面都不吃 ESC**）→ 任务列表反复
  "重开失败"→ 友情勋章/显影行动/领取阶段/叶脉联结/俱乐部/零售全部跳过 → 日常只剩
  **2/16、活跃度 20/100**（前一天 9/16、70/100）。
- **正确操作（用户 12:53 截图实锤）**：休息室茶憩入口是**右下「午后茶憩」立牌卡**
  （`REST_ROOM_TEA_ENTRY=(0.883,0.830)`），离开必须点**左上「返回」**
  （`REST_ROOM_BACK=(0.101,0.048)`）→ 确认框「确认」（OCR 优先，读不到按
  `REST_ROOM_LEAVE_CONFIRM=(0.623,0.634)` 比例兜底）。
- **场景退出登记表 `recover_scene()` + `SCENE_RULES`（同日重构，取代一次性 if/else）**：
  - 规则表顺序即优先级：`过场遮罩(点击屏幕继续) → 茶憩摘要(茶憩结束/点击退出) →
    关注特写(退出关注) → 休息室(拜访他人/布置模式)`，每条 = 特征文字 + 专属退出函数。
  - **每轮只截一次屏**：`_scene_results()` 取一次 `ocr_window_content`，所有判定用
    `_pick_result()` 在同一份结果上做（匹配规则与 `_ocr_best_match` 一致：精确优先、
    区域过滤、exclude 黑名单）。旧实现每个判定各自截屏，恢复一轮要跑 4-6 次 OCR。
  - 返回 `(状态, 是否做过动作)`：`panel` / `main` / `scene:<名称>` / `unknown`。
    `unknown` 与"命中场景但反复退不出去"都会调 `_record_unknown_scene()` 落
    flow_failures（截图 + 当帧前 12 条文字），**同一 context 600 秒只记一次**。
    以后遇到新页面 = 照证据加一行登记，不再靠猜。
  - 接入三处恢复入口：`_return_to_task_panel`（步骤 2.4）、`_ensure_main_ui`
    （消遮挡之前）、`_ensure_task_list_open`（重开失败之后）。**ESC/点关闭只作为
    "谁都没匹配上"时的兜底**。一次性函数 `_leave_rest_room` / `_recover_scene_state` /
    `_in_focus_mode` / `_exit_focus_mode` 已删除，别再往回加。
  - **规则：凡是 ESC 无效的游戏内场景，一律登记成一条场景规则，不要指望 ESC。**
  - 哨兵坑：节流用 `None` 判断"从未记录"，不能用 `_SCENE_LOGGED.get(key, 0.0)`——
    测试里 `time.time` 被换成从 0 起步的假时钟，`now - 0.0 < 600` 会把第一次记录也吞掉。
- **休息室特征只用「拜访他人 / 布置模式」**（`REST_ROOM_MARKERS`）——
  「午后茶憩」在日常任务行里也有这四个字，拿它判定会把任务列表误认成休息室。
- 回归：`artifacts/test_baijing_scene_registry_20261026.py`（10 组：四场景各自退出 +
  panel/main/blank 判定 / 一轮一次 OCR / 未知场景落证据 / 反复退不出去落证据且点击有界 /
  登记表顺序（面板特征优先，绝不在面板上点「返回」）/ 三个恢复入口在休息室残留时全程零 ESC /
  旧函数确已删除）；`test_baijing_tea_false_positive_20261025.py` 的休息室用例同步改成
  断言点立牌卡。桩数据要点：驱动 `recover_scene` 要 patch **`bd.ocr_window_content`**
  （登记表的数据缝），只 patch `_ocr_best_match` 喂不进去。
- **未实机验证**：本轮只跑了静态与状态机回归，真实休息室界面是否就是这两张截图
  的形态，要下次跑白荆才能确认（茶憩失败仍会诚实落 flow_failures + 截图，不会再拖整轮）。

#### 2026-10-27 活跃度记录改为读游戏面板（目录 90 vs 面板 105）

- 用户实锤：验证截图累计活跃度 **105**、五档奖励全部「已领取」，daily_progress 却记
  90/100。根因是活跃度用 `DAILY_TASK_CATALOG` 已完成任务分值相加；目录已和游戏版本
  脱节（当天游戏是「完成2次战斗」，目录写「完成3次战斗」），同样 10 个已完成任务
  目录算出 90、面板 105。10-25 也出现过同样的 +15（目录 70 / 面板 85）。
- 修复：`process_task_list` 结束优先 OCR 每日面板顶部大数字
  （`_read_activity_number`：全窗 OCR + `ACTIVITY_NUMBER_REGION` 区域过滤 + 3 次
  取非零最大，兼容 1/0/5 拆块），读不到才回退目录；`activity_source` /
  `activity_catalog` 落库留痕。`current` 仍按 100 封顶，`earned` 保留面板值
  （105），所以 UI 显示 100/100「已完成」而不是 90/100。
- 诊断：`scan_daily_task_states` 新增 `capture_prefix`，初始扫描/重扫每屏存
  `daily_scan_*_日期.jpg`，下次对不上时直接看每屏任务与徽标分值，别再只靠日志猜。
- **战斗项是每日变体（用户 2026-10-27 指出）**：游戏每天可能是「完成2/3/4次战斗」
  中的一种（不会同时显示），旧目录只认「完成3次战斗」→ 当天是「完成2次战斗」时
  匹配不到，靠 OCR 误读成 3/3。目录 `battle_3` 已改为匹配 2/3/4（同一个 10 分
  槽位，key 保留兼容历史数据），`battle_5` 仍是独立 20 分；4 次战斗的分值尚未
  实测、暂按 10，最终活跃度仍以面板值为准。
- 回归：`artifacts/test_baijing_activity_panel_20261027.py`（完整/拆分数字、区域外、
  只读到 0、动画取最大、超上限、真实 2026-10-27 截图 105 定位、战斗 2/3/4/5 变体、
  快照接线、源码接线）。
  2026-10-27 的 activity/daily 记录已补正为 `100/100（实得 105）`，原值备份在
  `storage/cache/daily_progress_baijing_20261027_backup.json`。

#### 2026-10-30 只有 90/100：茶憩一直没成，这次记忆烙痕也失败

- **三天对比**：10-27/28/29 都是 10/16、实得 105（100 封顶），未完成项都包含
  `tea_break / gallery_tour / excellent_road / skill_upgrade / kill_60 / restroom_mini_game`
  ——**茶憩从来没有真正完成过**，能满是因为「记忆烙痕 +15」把 90 补到 105。
  10-30 记忆烙痕也失败 → 9/16、90/100。
- **记忆烙痕失败点（10-30 10:25）**：详情页点「强化烙痕」→ 弹窗出现
  （OCR「强化费用」）→ 点「重置」(0.56) → 1.7 秒后 `_find_plus_button` 再 OCR
  「重置」时认不出 → 「未找到 + 按钮」→ 提前返回；随后卡在未登记的**烙痕列表**
  → 场景恢复 unknown。两天前的同样流程第二次 OCR 还能以 0.57-0.62 认出「重置」。
- **截图定标（2026-10-30 用户实拍）**：`docs/refs/baijing_memory_enhance_20261030.png`
  （1919x1079）确认「指定等级」行布局 `[重置][Lv][+][最大]`：重置 (1189,669)、
  最大 (1529,670)、**+ 约 (1424,669)**，与重置同一行、右移 0.1225 倍窗宽。
  今天的失败不是坐标错，而是点完重置后**第二次 OCR 认不出「重置」**（0.56 低置信度）
  → + 推算失败。修复：调用方传刚点过的重置坐标作 anchor，直接推算 +，
  不再依赖第二次 OCR；OCR 失败仍补 `_record_step_failure` 截图。
  烙痕列表已登记，恢复不会卡死。
  回归 `tests/suite_baijing_scene_registry_20261026.py`（截图定标 anchor 用例 +
  "参考截图已入库"断言）。
- **流程教训**：用户发的界面截图必须存进 `docs/refs/` 并在 AGENTS 引用路径，
  不能只在聊天里看一眼——否则后续只能靠偏移/猜，迟早点错。
- **茶憩仍未打通**：10-30 10:27 OCR 命中「午后茶憩」0.77 并点击，28 秒后仍在
  休息室；入口点击需专项排查，别标成功。

#### 2026-11-22 茶憩卡在「怎么了？」：场景不再算完成 + 卡点当场取证

- **复盘（11-08 → 今天）**：11-08 12:34:34 点中「再来一杯」（全部日志唯一一次），
  13s 后弹「选择话题」，点第一个话题后 12:34:55 出现「怎么了？」@(1438,508) 并
  **冻结**；之后 14 次点底部对话框 (0.50,0.92) 没有任何反应。11-09 起每天进茶憩
  第一帧都是同一句（会话被游戏持久化），今天连角色选择页都不弹（45s 超时）——
  不是加载慢，是在续这个没走完的死会话。
- **为什么没证据**：旧 `has_evidence = scene_seen or summary_seen`，12:34:30 一进
  场景 OCR 到「茶憩纪念函」就置 True，直接跳过 `_record_step_failure`；"没喝到"
  只剩一条 warning。当天唯一落下的失败是退出链的 #222。
- **为什么点中也没完成**：11-08 当天 `daily_progress.tea_break` 仍是 0/1
  （workflow.sqlite3 实锤）——**受理 ≠ 完成**，所以成功门槛只能是「茶憩结束」摘要。
- **改动**：① 证据口径收紧为只有摘要（场景/喝茶按钮都不算）；② 每杯轮询没命中、
  摘要 45s 等不到，就在**当时**落证据（截图 + 当帧 OCR），不等退出后画面已变；
  ③ 摘要等待从纯 `_wait_page_markers` 改为边点边等，并新增中右侧孤立气泡识别
  （限定区 (0.55,0.30)-(0.92,0.68)，排除侧栏/对话条/纯数字/已知 UI 词）点气泡本身；
  ④ 同一帧 OCR 文字 30s 不变判卡死（`_TeaFreezeTracker`），落证据后返回 False
  （旧链路要白等两轮 40s + 摘要 45s）。
- **回归**：`tests/suite_baijing_tea_stall_evidence_20261122.py`（证据口径/每轮取证/
  气泡点击/冻结/单元/接线 6 组）；既有 `suite_baijing_tea_focus`、`tea_select_drink`、
  `tea_false_positive` 按新口径更新，场景登记表套件 ALL PASS。
- **未实机验证**：需重启 GUI 后跑一轮；若游戏里会话还停在「怎么了？」，气泡是否
  真的可点要实机确认一次（点不动就该在游戏里手工结束这个会话）。
## 白荆回廊「拟合回归」每周活动（2026-11-07 提权实机探索落地）

**入口**：主界面右侧大图标「外勤」(0.904,0.648) → 外勤页节点链「拟合回归」(0.571,0.851)
→ 活动页「拟合开始」(0.836,0.893) → 编队页「作战开始」(0.822,0.927) → 布阵页
「开始战斗」(0.909,0.907) → **自动战斗默认开启，全程不用点技能**，当前波次 1/25
打到 25/25 约 100 秒 → 结算页「作战完成」**没有任何按钮，点空白 (0.5,0.5)** 才回活动页
（中间有加载过场）→ 点左下角波次里程碑 (0.078,0.889) **一次领完 10/15/20/23/25 五档**
→ 弹「新物品已存入 S.E.E.D. 仓库」→ 点「点击屏幕继续」(0.5,0.927) → 活动页「返回」(0.101,0.046)。

坐标全是 1080p 基准换算的窗口比例，点击走 `baijing_daily._click_ratio`，换 4K / 开 DSR
都不失效；**别把探针里的绝对像素搬进 src**。

- **每周打 2 场**：活动页「本周累积波次 N/50」，单场上限 25 波。流程读 N/50 算还差几场
  （0/50→2、25/50→1、50/50→0），用户手动打过自动少打；读不到保守按 2 场，最多 2 场。
  11-07 实测两场后 50/50、已领 60/60 与 25000/25000。转化奖励（海隅点数/拓片/X晶粒）
  是结算时自动发放的，左下角五档是「本周最高波次」里程碑，需手动点一次全领。
- **独立周门控**：`weekly_flow:BAIJING_FITTING`，周键走 `weekly_flow_week_key()`
  （ISO 周、整体后移 4 小时）。与俱乐部商店 `weekly_sequence:白荆回廊-每周商店购买`
  各写各的 meta，一个失败不影响另一个；失败不写标记，下次批次按 N/50 幂等补打。
  **不另建 flow_configs 独立流程**：白荆是 `post_launch_ingame_flow=baijing` 的内置模板
  流程（启动器/加载过场/进主界面都有专门逻辑），独立 `run_flow` 要重做整套并多启动一次
  客户端；挂在 `baijing_flow._maybe_run_fitting_weekly` 复用已到主界面的窗口即可。
- **页面判定（铁律）**：「拟合回归」在外勤页和活动页**都出现**，不能当任何一页的判据；
  「点击屏幕继续」在白荆多个过场都有。八页各用 ≥2 个专属标记或「标题+内容」双证据
  （`_is_main_page` 底栏 ≥3 + 外勤、`_is_field_page` 外勤作战中心 + 左列 ≥2、
  `_is_activity_page` 拟合开始 + 本周累积波次、…），登记表在
  `tests/suite_page_judgement_policy.py`，实机截图矩阵在 `tests/suite_baijing_fitting_20261107.py`
  与 `data/artifacts/ref_baijing_fitting_*_20261107.png`（8 张）。
- **每步必须等页面特征出现再点下一步**：第二轮连点实测「作战开始」→ 布阵页加载超过 7 秒，
  第三下点空停在了布阵页。战斗等待 420s 上限、每 20s 一条波次心跳、全程 `stop_check` 可中断；
  失败落 `flow_diagnostics.record_failure`（截图 + 当帧 OCR），`finally` 统一点「返回」收尾。
- **「开始战斗」按钮出现 ≠ 可交互（2026-11-09 10:02 实跑，2026-11-10 修）**：主流程旧实现
  `_wait_page("deploy")` 只等按钮文字出现（约 11s）就点一次，随后死等 25s，10:02:00 那一下
  点击被吞 → 判「第1场: 战斗未开始（deploy）」；失败取证帧里红色按钮还挂着、OCR 1.00 认到，
  不是页面判据问题。11-07 提权真机是点「作战开始」后等约 19s 才点，一次进战斗。现在
  `runtime/baijing_fitting.py` 的 `_start_battle_with_retry`：`_wait_deploy_settled` 给 15s
  可中断稳定窗口 → 点 `P_BATTLE_START` → 2s 后 `_page_now` 复核 → 没进 `battle/result`
  就补点，最多 3 次 → 仍不进才 `_fail` 落取证，失败信息带点击次数。旧的 `WAIT_BATTLE=25s`
  单点死等已删。回归 `tests/suite_baijing_fitting_20261107.py` [4c]。**未实机验证**，
  下次白荆批次才跑得到；若仍不进，下一嫌疑是取证帧里 4 个角色头像的红 ×（队伍状态
  是否满足开战条件），需点击前/后连续两帧确认按钮可交互态。
- **提权是硬前提**：游戏窗口权限高于普通 shell，低权限合成点击被 UIPI 静默拦截
  （11-07 实机点「外勤」两次画面纹丝不动，提权后立刻进页）。GUI/CLI 必须用
  `00_START_HERE_GUI_ADMIN.bat` 提权启动，否则整段看着"成功"其实一步没点动。
  一次性探索脚本 `data/artifacts/baijing_weekly_run.py` 用 `ShellExecuteW(runas)` 每条指令
  短命提权一次（常驻提权 agent 会被会话清理，UAC 在本机自动批准无需人工点）。
- **收尾（用户 11-07 21:59 更正）**：点活动页「返回」是**正常动作**，不是崩溃容错。
  实机最后截图拍到桌面是**用户主动关闭了游戏**，此前误判为「切场景崩溃」。
  `run_fitting_regression` 在 `finally` 里点一次 `P_BACK` 把游戏退出拟合回归页，
  **不校验返回后落在外勤页还是主界面**（本次没拍到该帧），收尾也不计入本轮成败
  —— 打完并领完奖即算完成，后续月度等任务由 `baijing_flow` 自行确认/恢复主界面。

## 异环 2026-10-29 两次失败：标题页「进入游戏」没人点

- **现象**：10:24 与 11:48 两次 ok-nte 运行，日常任务逐个恰好 10 分钟超时，
  报 `主界面检测失败`，异象家具跳过；GameAuto 日志复核改判失败
  （flow_failures #104）。
- **根因链**（三件事叠加）：
  1. 游戏进程已存在且停在标题页——ok-nte 自己的失败截图
     `ok-nte/.../screenshots/2026-10-29_11-59-31-627_..._daily_anomaly_original.png`
     画面底部就是「进入游戏」；
  2. ok-nte 的 LauncherTask 发现 HTGame.exe 已存在就跳过"启动器→进入游戏"
     流程，直接切窗口识别；
  3. GameAuto 的 `post_launch_ocr_flow` 在 app_config 里是空串（默认 nte_start），
     而且即使启用，`_run_nte_ocr_click` 在游戏进程存在时也会直接跳过——
     三方都不点按钮。
- **修复（2026-10-29）**：新增 `runtime/nte_launcher.ensure_game_main` +
  默认配置 `apps.NevernessToEverness.post_launch_ensure_main = "nte"`。
  `execute_task` 启动 ok-nte 后调用：游戏未运行 → 放行（交给 ok-nte 启动）；
  找不到「进入游戏」→ 视为已在主界面/加载中，零点击放行；找到 → 点击并等
  按钮消失；一直不消失 → 提前失败并清理进程（不再白跑 45 分钟）。
  模板 `assets/templates/异环-进入游戏.png` 在真实标题页帧上峰值 0.9988 @(960,933)，
  OCR 兜底 0.792 @(960,932)。
- **回归**：`tests/suite_nte_ensure_main_20261029.py`（未运行放行/标题页点击/
  按钮不消失失败/已在主界面零点击/停止/点击异常/默认配置/控制器接线/模板存在）。
- **注意**：`post_launch_ocr_flow` 仍保持本地空值（用户配置），本次兜底不依赖它。
### 为什么 OneDragon 自己的恶名狩猎「从来没跑成」（2026-11-01 排查）

用户反馈「我明明启用了，但一次都没成功跑过」。实测日志（`.log/log.txt` 11:43）：

```
节点 开始恶名狩猎 -> 查找下一条计划 返回状态 本轮计划已完成
节点 查找下一条计划 -> 点击奖励入口 返回状态 奖励入口
节点 点击奖励入口 -> 全部领取 返回状态 未找到 全部领取   ×3
指令[ 恶名狩猎 ] 执行成功 返回状态 大世界-普通
```

- **根因**：`config/01/one_dragon/notorious_hunt.yml` 里 `run_times: 3 / plan_times: 3 / loop: false`。
  OneDragon 有**两个次数**，只有一个按周重置：
  - `app_run_record/notorious_hunt.yml` 的 `left_times`（游戏内剩余奖励）→ `AppRunRecordPeriod.WEEKLY`，
    周一 04:00 回 3；
  - `config` 里 `plan.run_times`（该计划已执行次数）→ **不按周重置**，只有 `loop: true` 时
    `reset_plans()` 才会把它减回去（`notorious_hunt_app.py::find_next_plan`）。
  所以第一周打满 3 次后 `run_times=3`，之后每周 `left_times` 刷回 3、应用照常被调度，
  但 `all_plan_finished()` 立刻判「本轮计划已完成」，直接跳到领奖。
  **修法**：GUI「恶名狩猎 → 循环执行」打开（= `loop: true`），或手动把 `run_times` 改回 0。
- **次要问题**：`claim_all` 节点没设失败语义，「全部领取」OCR 找不到也照样报 `执行成功`，
  领奖失败被吞掉（`screen_info/notorious_hunt.yml` 的「全部领取」是 `text: 全部领取` 纯 OCR，
  在灰色/已领状态下认不出）。
- **用户决定（2026-11-01）**：OneDragon 的这个应用已在 `config/01/one_dragon/_group.yml` 里
  `notorious_hunt: enabled: false`，改用本项目的 `ZZZ_NOTORIOUS_HUNT`。
  **注意 OneDragon 的 `run_times` 坑没动**：将来若重新启用，必须同时打开「循环执行」。
- **决定反转（2026-11-11，用户「恶名狩猎交给 zzz 一条龙，你别研究了」）**：
  上一条作废。核查 `<DownRoot>\ZZZ\ZenlessZoneZero-OneDragon` 现状——
  `config/01/one_dragon/_group.yml` 的 `notorious_hunt: enabled: true`、
  `notorious_hunt.yml` 的 `loop: true`（`run_times` 坑已避开）、
  `config/01/app_run_record/notorious_hunt.yml` 记录 `left_times: 0 / dt: 20261109 / 11-09 22:00`，
  即一条龙本周已接管并打满 3 次。本项目自研周常是重复执行且天天失败
  （11-11 08:48「没看到 boss 列表」），**整段停用，不再排查/修复该流程**。
  落地：`flow_configs.json` 与 `flow_configs.example.json` 的
  `ZZZ_NOTORIOUS_HUNT.enabled=false`（附 `_comment_disabled` 说明）；
  `task_batch_runner._run_pending_weekly_flow` 在 `is_weekly_flow_done` 之前加
  `enabled` 短路（照月商店范式）——否则 `run_flow` 返回「流程已禁用」会被计成失败，
  每批次塞一条 ❌ 并反复重试；写入本周 `weekly_flow:ZZZ_NOTORIOUS_HUNT=2026-W46`
  让运行中的旧 GUI 立即静默（与一条龙 11-09 已完成的事实一致）。
  `runtime/zzz_notorious_hunt.py`、`foreground_flow_runner` 的 action 及既有测试**保留不删**，
  把 `enabled` 改回 true 即可切回；OneDragon 侧的体力计划「深度追猎」不受影响。
  回归 `tests/suite_weekly_flow_disabled_20261111.py`。
### 2026-11-02 失败复盘（11 个 failed → 逐条定性 + 5 处修复）

当日 `daily_progress` 统计：success 22 / already 6 / pending 6 / skipped 2 / **failed 11**。
**11 个失败里只有 4 个是"当天新坏"的**，其余是存量问题（1 个还是假的）。

| 任务 | 真因 | 定性 |
|---|---|---|
| zzz「等待大世界画面」 | OneDragon 日志里它 12:12:25~32 连挂 6 次「未到达大世界」，12:12:33 **执行成功（大世界-普通）**；解析器只扫「执行失败」行 → 把重试中间态当成最终结果 | **假失败，连报 14 天（10-20~11-02）** |
| zzz「迷失之地-邦布商店/层间移动/迷失之地/执行应用组」 | 12:29:27 OneDragon 抛 `RuntimeError('游戏窗口未就绪')`（pc_controller_base.py:172 截图失败） | 真失败 |
| baijing enter_game | 启动器「开始游戏」模板+OCR 双失配，14 次重试 61s 全败 | 真失败（10-22/10-23 同款，老毛病复发） |
| wuwa script_ok-ww | 游戏窗口 120s 没就绪 → 脚本空跑 30 分 8 秒 → 判「超时」 | 真失败 |
| nikki script_whimbox | **复用了上一个游戏（鸣潮）的残留窗口** HWND=6491822（PID 15492，标题='鸣潮'），把鸣潮启动器的「进入游戏」当暖暖的点了 | 真失败（跨游戏串窗口） |
| CJFlow | 客户端自动更新弹「检测到新版本 V2.8.7」挡住登录界面 | 真失败（客户端侧） |
| WoolFlow MINIMAX | UI 步骤 1~4 全中（点「签到得」@182,958），但 api 日志只有 `signin/config`+`signin/status`，**没有 `signin/claim`** → 点击没被应用接收 | 真失败（老毛病复发） |

**已修 5 处（回归 `tests/suite_failures_20261102.py`）**：
1. **ZZZ 解析器假失败**（`services/zzz_daily_parser.py`）：通用失败收录改为「同一任务**最后一次**
   执行成功/失败」为准。重试后成功的任务不再上失败卡；全程真失败的照旧报 failed。
   用真实 OneDragon 日志复验：「等待大世界画面」已从失败列表消失。
2. **窗口归属校验**（`runtime/foreground_flow_runner.py`）：`GENERIC_LAUNCHER_PROCESS_NAMES`
   （launcher.exe / launcher_main.exe / client.exe / game.exe / start.exe / update.exe / krlauncher.exe）
   是**多游戏通用启动器名**，这类进程名命中时**必须再核对窗口标题**才认这个窗口
   （`_is_window_owned`）。游戏专属进程名（xstarter.exe / X6Game-Win64-Shipping.exe 等）本身即归属证据。
   → 暖暖不会再接管鸣潮启动器窗口。**注意 `launcher.exe`/`launcher_main.exe` 千万别当"专属名"**。
3. **鸣潮提前止损**（`runtime/automation_controller.py::_wait_game_window_ready`）：三态返回
   （True=就绪 / False=用户停止 / None=超时未就绪），调用点按 `is None` 不拉脚本，
   **不再空跑 30 分钟**。只有鸣潮配了 `wait_game_window_before_script`。
   **2026-11-02 18:xx 二次修正（17:54 误杀正在加载的游戏）**：
   - 120s → **300s**（`settings/defaults.py` + 本机 `app_config.json`）。实测鸣潮从
     「进入游戏」到窗口出现约 **43s**（18:34:14 开始等 → 18:34:57 窗口出现 → 18:34:59 拉 ok-ww）。
   - 判据放宽：**只要看到过任意可见窗口就放行**（加载中切分辨率会让 rect 每轮都变，
     旧逻辑的「连续 2 轮完全不变」会一直判不稳定）；窗口按**进程树 PID** 匹配（UE 窗口可能由子进程持有）。
   - 新增每 15s 诊断日志（进程数/窗口数/最大面积），下次超时看日志就知道卡在哪。
   - **超时不再杀游戏进程**：用户可能正看着加载画面；只拒绝拉脚本，游戏留给下一轮/用户。
   - 教训：`execute_task` 开头本来就会「终止已有游戏进程」，所以让用户「先手动进主世界再跑」
     **没有意义**——程序会把游戏杀掉重来。要么自动等够，要么别跑。
   - 回归 `tests/suite_wuwa_window_wait_20261102.py`（稳定即走/加载抖动放行/小窗口放行/
     从未出现窗口→None/进程退出→None/用户停止/子进程窗口/默认值+失败不杀）。
4. **失败必留证据**（`runtime/flow_diagnostics.py::record_failure`）：原来 `save_image and hwnd`
   才截图，**启动器级失败（还没有窗口句柄）一条图都没有**（11-02 白荆失败就是如此，事后完全看不出
   启动器长什么样）。改成没有 hwnd 时抓**全屏**；给了 hwnd 但窗口已关/最小化仍不退化成全屏
   （避免把用户桌面存进证据目录）。白荆侧新增 `_record_baijing_flow_failure` 把启动器/进游戏阶段
   失败写进 flow_failures，启动器按钮等待 60s → **120s**。
5. **薅羊毛 MINIMAX 判据**（`runtime/wool_claim_logs.py`）：末步日志核验现在能区分
   「日志没落盘」与「**卡片打开但没有 signin/claim**（点击没生效）」，并在核验失败时**自动重新定位
   再点一次**「签到得」（`_click_minimax_sign_button`）。失败文案要直说"点击没被应用接收"。

   **根因已锁定（2026-11-02 18:31 用户确认）**：
   - **已证实**：15:10 自动化那次，api 日志里有 `signin/config`+`signin/status`（卡片确实打开了），
     **一个 `signin/claim` 都没有**；而 **17:08:30 用户手动点同一个按钮，claim 成功发出**。
     坐标没错（OCR 框 (140,948)-(225,968)，点击 (182,958) 正在文字正中）→
     **人点得动、程序点不动**。
   - **公告弹窗的真相**：用户实测「**没再弹，但能看到有更新**」（左上角常驻「更新」角标）。
     → 公告只在**更新后第一次启动**弹一次，不是每次都弹；
       15:10 恰好是更新后首次启动 → 弹窗在场 → 合成点击被吞；
       17:05 重开后弹窗不再出现 → 手动点击成功。
     **用户的直觉「关掉重开就能避免」是对的**（对"一次性公告"成立，对"服务端每次下发"不成立）。
   - **所以修法**：新增动作 `wool_dismiss_update`（`runtime/wool_claim_logs.py::
     dismiss_minimax_update_popup`），**接成 MINIMAX 流程的第一步**（`flow_configs.json`
     与 `flow_configs.example.json` 同步），签到前先把「更新已来」公告关掉（先 ESC，
     不行就按「更新已来」标题 + 偏移点 X：实测标题中心 (699,411)、X 在 (1333,349)，
     全屏 1936x1048 → 偏移 frac (+0.327,-0.059)）。没弹窗就算成功（`optional_if_missing`）。
   - 另外三层通用兜底（与根因无关，防所有可能性）：点击前 `_focus_window` 提前台
     （窗口不在前台时第一次点击只会激活窗口）；点两个候选位（文字中心 + 左侧 18px 硬币图标位）；
     末步日志核验失败时自动重试点击一次 + 读 UI「今日已签到」。
    - **遗留的流程缺陷**：步骤1~3 是"假成功"——签到面板本来就是上次会话恢复打开的，
      这几步只是"找到本来就可见的东西"，没有校验状态变化。仓库早就有规矩
      「optional 点击后必须有非 optional 验证」，MINIMAX 这条链只靠末步一个 30s 窗口兜。
    - **2026-11-26 #513：新版公告弹窗 X 点不动 + 多窗口遮挡**（21:02 失败，截图
      `20261126_210232_MINIMAX_日志确认签到_ocr.jpg`）：
      - **X 点不动的根因**：弹窗是固定像素尺寸的模态卡，旧逻辑把 X 偏移按**窗宽比例**
        外推，窗口非最大化时差 ~90px——算出 (1234,341)，OCR 的 × 字形实际在 ≈(1325,343)，
        点到弹窗空白处 → 模态遮罩吞掉「签到得400」点击 → api 日志零 signin/claim。
        **X 必须用「标题中心 + 固定像素偏移 (+634,-62)」**（2026-11-02 全屏实测
        X(1333,349) - 标题中心(699,411)），窗宽比例外推降级为兜底；
      - **OCR ×/X 字形候选**：标题右侧 250px 外、竖直 ±90px 内、conf ≥0.4（实测 0.55），
        竖直窗口太小会把窗口标题栏的关闭 ×（dy≈-300）误收进来，必须卡死；
      - **dismiss 三段式**：ESC → X 候选位（OCR 字形 / 固定像素偏移 / 比例外推）
        逐个点击、**每次点击后 OCR 复核弹窗真的消失** → 「立即体验」CTA（弹窗底部
        通栏按钮，OCR 定位最高置信度）最后兜底；动手前先 `_focus_window`——wool 批量
        并行时 qoder 等窗口可能压在上面，ESC 会发进别的程序、点击会落在遮挡窗口上；
      - **自愈重试点改强制置顶闭环**（`_click_minimax_sign_button`）：当晚 qoder 窗口
        压住按钮区域，前台校验过了、点击点归属却是别的窗口（遮挡窗口浮在目标之上，
        `_focus_window` 的 TOPMOST→NOTOPMOST 舞步压不过同样置顶的窗口）→ 点击防护
        两次拒绝、一个输入都没发出去。改法：聚焦 → `_foreground_click_block_reason`
        校验 → 被挡**保留 TOPMOST**（不走舞步）再校验（最多 3 次）→ 通过才发点击，
        收尾（含放弃路径）必撤 TOPMOST；换算后出窗的坐标整组丢弃（当晚出现过
        窗口内坐标 (-130,814) 的无效点）；
      - 回归 `tests/suite_minimax_dismiss_cta_20261126.py`（已登记 CI）：CTA 兑底链 /
        字形一次点掉 / 无弹窗零点击 / 一直被挡零输入 / 置顶后两处点击 / 出窗坐标丢弃
        等 7 组。当晚 23:03 用户选择不跑实机，实机验证由次日批次承担。
     - **2026-12-04 #652：第三次复发，病根是"只认标题"**（截图
       `20261204_113054_MINIMAX_日志确认签到_ocr.jpg`，链路与上面完全一致：遮罩吞点击、
       api 日志零 claim、末步日志核验失败；这已是 `flow_failures` 里同一步的第 3 条——
       11-11 #272、11-26 #513、12-04 #652）：
       - 公告文案换成了「M4 首发上线：原生适配，定义极致效率。」，旧 `_find_title` 只认
         「更新已来」→ 函数第一行 `return False`，**压根没进关闭流程**；且第一步
         11:30:01 扫不到（公告卡比启动 11:29:46 晚 ~19s 才渲染），11:30:12 起就在场；
       - **别再按标题定 X**：两版卡面的「标题→X」偏移不同（旧版 +634,-62、新版
         +567,-79），按老偏移点会落到卡片外 ~78px——和 #513 的"比例外推差 90px"同类错误。
         稳定的是「立即体验」→X：两版实测 (+513,-378) / (+520,-397)，统一取 (+517,-388)；
       - 检测口径改成 **CTA「立即体验」为锚点 + 必须落在窗口中部**（x 20~85%、y 15~92%；
         左下角签到卡在 9%/90%，页面宣传位不在中带）。X 用 CTA 偏移外推，外推前先在
         预测点附近 180x140 小区域再 OCR 一次抠「×」（整窗 OCR 常漏这种 12px 图标，
         那帧只认到顶部横幅的「升级套餐×」）；标题路径降为兑底；
       - `verify_minimax` 进场先兜一次弹窗并**立刻补点**（不再干等半程超时 15s）；
         失败文案纠正「signin/status = 卡片已打开」的误导（该请求启动即拉，不能当证据）；
       - 关弹窗步加 `wait_sec=8`（`wool_dismiss_update` 会按它轮询等公告卡渲染）；
       - 离线用 #652 的真实 OCR 帧回放：锚点命中 CTA(807,717) → 外推 X(1324,329)，
         与截图实测 ×(1327,320) 差 9px（仍在图标内）；
       - 回归 `tests/suite_minimax_announcement_20261204.py`（已登记 CI，8 组，含
         「顶部横幅『升级套餐×』不许点」「CTA 不在中带不算弹窗」两条反例）。
        - **2026-12-04 晚：改由通用 overlay_guard 驱动，私有实现只留薄封装**（同一天
          第三次复发后的结构性收口，用户拍板"MINIMAX 改用通用函数"）：
          - 病根不在"X 点不准"，在**私有实现 + 单文案门**：11-02 建函数时同一处就写了三候选
            元组 _UPDATE_POPUP_TEXTS 却只用其中「更新已来」一个；11-26 加上「立即体验」CTA
            兜底常量，但前置判定仍是单标题 → 12-04 文案一换直接 return False。改文案 = 复发，
            已经发生三次（#272 / #513 / #652）。
          - flow_configs 的 MINIMAX.overlay_guard 接管全部语义：texts（立即体验 + 三个标题
            候选）、require: 1、band（x 20~85%、y 15~92%，排除页头「升级套餐×」横幅与左下角
            签到卡）、actions（ESC → anchor_click 按 CTA 偏移 (517,-388) 点 X → anchor_click
            按标题偏移 (634,-62) 点 X → click_frac 0.685/0.305 兜底）、settle_sec、max_dismiss。
            dismiss_minimax_update_popup 只做三件事：等卡片渲染（wait_sec 轮询特征）、聚焦、
            调 _dismiss_flow_overlay（动作后重扫复核由通用层统一提供）。
          - 通用层配套：_overlay_signature_hits(band=...) 区域闸；新动作 anchor_click（锚点
            文字 + 像素偏移 + 预测点附近 180x140 小区域字形精修，找不到字形才点外推点）。
          - **启动后才弹的第三方窗口**：dismiss_blocking_popups 只在批次启动前跑一次，12-04 的
            公告卡 11:30:12 才渲染（启动 11:29:46），启动前那一眼永远错过。新增
            _dismiss_external_popups：每步骤开始前按 popup_dismiss.recheck_sec（默认 20s）节流
            复检；规则命中当前流程自己驱动的应用（window_title_keywords / window_process_names）
            自动跳过，绝不在 MINIMAX 流程里最小化 MiniMax Code。
          - 回归：重写 suite_minimax_dismiss_cta_20261126（薄封装接线 + guard 同构 + wait_sec
            轮询）、suite_minimax_announcement_20261204（band 闸 / anchor_click 精修与偏移 /
            出窗丢弃），新增 suite_popup_dismiss_recheck_20261204（节流 / 自伤闸 / 配置未开的
            零开销）。历史断言"点击用窗口内坐标"改锚到 runner 的 _run_anchor_click（换算已随
            动作搬走）。

**已排除的误判（别再重复踩）**：
- **白荆启动器模板没坏**。用 2026-11-02 用户提供的启动器截图（`data/artifacts/ref_baijing_launcher_20261102.png`，
  1304x723）实测：旧模板 `assets/templates/白荆回廊-开始游戏.png` 在 **scale=1.0 匹配分 1.000**，位置 (1083,665)。
  模板、界面、分辨率**都没问题** → 11-02 失败是**运行时那 60s 里启动器还没渲染出来**（或被别的东西盖住），
  不是"界面改版"。**别再去重裁模板**，要修的是等待时长 + 失败取证。
- **自塑尘脂是崩铁的道具**，不是原神。出现在 `HSR_MONTHLY` 第 3 步（`runtime/hsr_resin_craft.py`：
  背包 B→贵重物→第一行第 5 格自塑尘脂→万能合成机）；原神月度是星尘兑换。
- **有猫兑换 11-02 不需要补跑**：11-01 05:01 那次一条龙已经买完（`monthly success 已购买 11 件：
  同调线索×5、一刹闪回×5、心迹`），月度 meta `monthly_sequence:baijing_cat_exchange=2026-11` 已写。
- **重聚 CJ 的更新**：用户 2026-11-02 手动处理过 —— 点「自动更新」→ 下载 → 删旧 exe → 起新 exe。
  自动化侧目前只能识别到更新公告页（步骤1 连着重试 3 次失败）；要自动化需等客户端更新完再跑。
- **重聚 CJ「一键刷任务」点完必须验开打**（2026-12-06 实机）：第 7 步
  `confirm_type=none` 只保证模板/OCR 找到按钮并发出点击，CJ 流程到这一步就结束，
  点空也报成功（18:24 截图任务表空、`剩余：/10` 无数字仍算成功）。成功帧
  （19:34）工具左下日志面板会新增「开始匹配 / 匹配成功 / 即将(即)进入战斗」；
  现在第 8 步「确认开打」`wait_template` 只盯日志面板
  `ocr_region_frac=[0.04,0.67,0.66,0.86]`，30s 无任一特征就
  `on_fail=retry_prev` 回退重点「一键刷任务」。别把判据扩到任务表/状态栏，
  也别拿上面的「一键领取」当开打证据（流程根本不点它）。
  回归 `tests/suite_cj_start_verify_20261206.py`。
### 2026-11-02 晚：三处「月商店/周店没买成」的根因与修法

**先说清楚 11-02 当天的事实**（DB + 日志实查，别再当成"跑了只是没买"）：
- 白荆**月度有猫兑换 11-01 已买完**（meta `monthly_sequence:baijing_cat_exchange=2026-11`）；
  白荆**每周商店购买没买**——标记停在 `2026-W44`（实际买于 10-26 周一），周口径是
  `%G-W%V`，11-02 是 **W45** → 本周该重买，白荆当天三次一条龙都卡在启动器，没进游戏。
- 崩铁/绝区零/原神/异环/暖暖的 11 月月商店**全都没成**
  （`is_monthly_flow_done` 四项全 False，暖暖两个 marker 为 None）。

**坑 1：月流程只在「该游戏当天在批次里」时触发（已修）**
- 实锤：10:18 那批跑到原神时被 GUI 中途退出打断，11:20 / 17:26 两批都没带原神 →
  `GENSHIN_MONTHLY` 一次都没触发，11 月星尘兑换到月底都没买。
  **原神当天在进度里有记录，是因为米游社签到（`run_startup_sign_tasks`）跟批次 app 列表无关，
  跟月流程无关**——别拿"进度里有原神"推断月商店跑过。
- 修法（`runtime/task_batch_runner.py`）：批次收尾 `_sweep_pending_monthly_flows()` 把
  **当天没进批次、但本月还没买**的月商店补跑一遍（`_MONTHLY_CHECKED` 记录本批次已查过的，
  不重复启动客户端；已买过的只读一次标记返回）。「月初自动随日常跑」从此不依赖用户每次都勾上那个游戏。

**坑 2：月商店只做一次整窗 OCR，长列表页必然静默漏买（已修）**
- 实锤：崩铁余烬兑换页同屏只有 2~3 行商品，证据图
  `data/artifacts/monthly_shop/20261102_120641_余烬兑换_采购前.jpg` 可见「命运的足迹 /
  冒险记录 / 信用点 / 无生残刃…」，清单里的**星轨专票、星轨通票在折叠区以下** → 一次整窗
  OCR 看不到 → 被「看不到=已买过」吞掉 → 日志里两条 0/5，实际是**漏买**。
- 修法：`runtime/monthly_exchange.py::_scroll_find_item` —— 当前视图定位不到就往下翻页找，
  用**列表区域截图指纹**判断滚轮有没有生效（像素没变就停，别白等几轮 OCR）；找到后**不滚回去**
  （坐标马上要用来点击）；翻遍仍没有才滚回顶部——**一件都没买到时判失败（2026-11-08 收口），
  买到过才按已买过处理**。
  `zzz_monthly_shop._locate_item` 是拆出来的商品定位（模板 → OCR 商品名 两道，item 级
  point_frac 已废除），`_buy_once(..., scroll_finder=...)` 注入兜底；后勤商店 `zzz_shop_buy`
  不传 → 行为不变。
  step 可用 `item_scroll_search: false` 关掉（默认开）。

**坑 3：暖暖奇想日历链一断，晶石兑换 + 共鸣商店整段没买（已修）**
- 实锤：11-01 失败截图 `20261101_122627_NikkiLauncher_晶石兑换-入口.jpg` 显示**还停在
  奇迹之冠 hub 页** → 点「奇迹之冠搭配赛」没进去 → 左列「晶石兑换」入口（只在搭配赛页有）
  自然找不到 → 又因为回不到主界面 → **共鸣商店整段被跳过** → 两个每月清单一件没买。
- 修法（`runtime/nikki_calendar.py`）：
  1. 奇想日历页面判定把**标题「奇想日历」**也算特征（正文是艺术字，OCR 常认不出）。
     **2026-11-03 修正**：11-02 的「ESC 收起 → 再按 L」在 11-03 实盘全失败——主世界里
     ESC 会打开暂停菜单，菜单盖着时 L 完全无效。现改为**优先点右上角「奇想日历」图标**
     （`CALENDAR_ICON_POINT=(0.802,0.061)`，ref_nikki_main_20261101.png 实测；鼠标点击
     不受输入法/键盘焦点影响），OCR 命中标签时按标签位置上移 0.035 窗高；图标点不到
     再退回按 L，每次失败后先 `_dismiss_continue_screens()` 收奖励页再复检。
  2. 点「奇迹之冠搭配赛」最多重试 3 次（`CROWN_PAIR_CLICK_ATTEMPTS`），每次重新 OCR 取位置；
     还进不去就 `_leave_crown_hub()` 点左上角返回箭头退出 hub（全屏 overlay，ESC 关不掉）。
     **点击目标不是文字（2026-11-02 用户实锤）**：「奇迹之冠搭配赛」文字本身点不动，
     真正可点的是文字**左上方**的多边形玻璃碎片（用户原话「哪是右侧，难道不是左上方」）。
     `_pair_click_point()` 按 OCR 文字框偏移：右移 0.03 个字宽、上移 2.2 个字高
     （参考图实测文字框 (369,645)-(695,690)、文字中心 (531,667) → 亮白碎片重心
     (541,569)，像素 (247,247,250)）；box 缺失时退固定比例 (0.28,0.53)。
     回归里 hub 行改用真实 OCR 框 + 参考图像素采样，并模拟「点文字中心无效、
     点左上方碎片才进入」。
  3. 搭配赛页左列「晶石兑换」入口轮询 3 次再判失败（菜单渲染慢）。
  4. `_back_to_main_for_shop()`：ESC 回不去时先退出 hub 再回一次，**别让共鸣商店被整段跳过**。
  5. 2026-11-03：`_focus_and_press()` 按键前先 `_release_modifier_keys()`（Alt/Ctrl/Shift/Win），
     防止上次流程中断留下的修饰键把 L/H 变成组合键（"键盘摁上了"的表现）。

回归：`tests/suite_monthly_scroll_find_20261102.py`（翻页查找 6 组）、
`tests/suite_nikki_calendar_retry_20261102.py`（暖暖断链修复 9 组）、
`tests/suite_monthly_auto_schedule_20261101.py`（新增 [7b] 收尾补漏 3 组）；
`tests/suite_monthly_exchange_20261025.py` 要把新加的 `mx._scroll_find_item` mock 掉
（否则测试会真的移动鼠标滚轮）。

**陈旧回归（不是本次改动引入，stash 验证过）**：`data/artifacts/test_wool_claim_logs_20261024.py`
3 项（UI 兜底已从模板改 OCR、WorkBuddy 关进程策略 10-30 改过、`wool_verify_log` 分发已挪进
`_dispatch_step_action`）、`data/artifacts/test_flow_diagnostics_20261018.py` 1 项
（`ocr_results=ocr_failed` 变量名已变）。改断言或重写，别当成新 bug。

### 2026-11-04 月商店严格语义 + 邻卡守卫 + 失败可观测

- **当天事故链（先看证据再读修法）**：原神 08:29 纠缠之缘/相遇之缘各 1/5（浮层遮挡误判
  "已达上限"）却整步成功，`monthly_flow:GENSHIN_MONTHLY=2026-11` 已写库 → 本月不会补买
  （标记已备份清除，备份 `data/workflow.sqlite3.bak_20261104_marker`，下批自动补买）；
  崩铁 11:49 翻页空转 12 分钟（8 屏 × 25s OCR × 3 件）零购买，票类在折叠区、当时的 MD5
  校验被角标动画骗过 → 三项全部"按已购买处理"，步骤 2 报"完成"；自塑尘脂 12:02 首跑失败
  （比例坐标点歪）全程零日志零取证，批次无声跳到下一个游戏。
- **翻页校验 v2（像素平均差 + 熔断）**：`_list_thumb`（32x18 灰度像素列表）+ `_thumb_diff`
  平均差代替 MD5——真实滚动差 >10、动画噪声 <1（阈值 `SCROLL_DIFF_THRESHOLD=2.0`），
  连续 `SCROLL_STATIC_STREAK=2` 次不动即熔断；翻页内定位 OCR 从 25s 降到 6s
  （`_locate_item(..., ocr_timeout=)`）。翻遍了仍没找到会走 `_record_scroll_failure` 落
  flow_failures 证据（截图 + 当帧文字）。
- **diag 严格语义（"看不到≠已买过"收口，本次补上）**：`_scroll_find_item(..., diag=)` 把
  `effective_pages` / `scroll_verified_dead` 报给 `_buy_items`——翻页开着但**一屏都没滚成功**
  时，"看不到"判失败（"商品未找到且页面无法滚动"），**不写月度标记**、下批带证据重试；
  有效滚动 >0 且翻遍仍没有，还要看"有没有买到过"：买到过才维持"已买过"口径，一件没买到仍判
  失败（2026-11-08 收口）。滚轮对崩铁商城网格是否
  真有效仍未实机验证——下次实跑若报"页面无法滚动"，先看 flow_failures 的翻页取证截图再改
  （拖拽滚动/更大滚轮量都是候选，别盲改）。
- **`item_scroll_search` 各游戏口径**：HSR_MONTHLY 默认开（滚动条 + 折叠区实锤，吃严格
  语义）；**NTE 2026-11-08 起改 true**（质感骰子/三重钥匙 11-07 起不在迷迭兑换首屏，
  翻页定位走模板/OCR 是安全的）；GENSHIN / ZZZ 兑换步仍**显式 false**（单屏页或无折叠
  证据——这些页滚轮本来就不动，严格语义会每月假失败）。要给谁打开，先确认那个页面真能滚。
- **剩余读数邻卡守卫**：`_read_item_remaining(..., item_text=)` 要求商品自己的名字也出现
  在点击坐标附近（= 还是这张卡）才允许报"剩余 > 0"。崩铁商品到月上限**整卡消失**（08:47
  证据图：命运的足迹 2/2 后第一格空掉），点中邻卡时邻卡的「可兑换: 80/80」不得判
  NOT_FULL。实现注意："名字判定"与"徽标读取"是两个独立判断，别用一个 continue 把不含
  商品名的徽标行过滤掉（首版踩坑：徽标恒读不到、剩余恒 None）。
- **失败可观测（dispatch 层统一）**：`run_flow` 的 `if not dispatch_ok` 现在打
  `logger.error` + `_collect_failure_evidence(error=分支消息)`（截图 + OCR 标注落
  flow_failures）；消息含"用户停止"只留 info、不落库（手动停止不是故障，别污染失败报告）。
  `hsr_resin_craft.fail()` 失败先打日志再退主界面，`_select_precious_tab` / `_select_resin`
  的失败带坐标与等待时长——自塑尘脂下次失败能直接看出点歪在哪。
- **月商店结果进 runner 日志**：`_run_monthly_flow` 打 ✅/❌ 行、`_append_monthly_report`
  把报告行同步 `controller.logger`——以前成败只在邮件日报，11-03 那种静默失败日志无痕。
- 回归：`tests/suite_monthly_scroll_find_20261102.py`（+diag 三态 + 严格语义两组）、
  `tests/suite_monthly_shop_observability_20261104.py`（8 组：error 参数 / run_flow 失败
  取证 / 停止不落库 / 邻卡守卫 4 例 / _buy_once 行为 / 月度日志两处 / craft fail 日志）、
  `tests/suite_monthly_shop_buy_20261103.py`（mock 签名加 `item_text`）。全部 ALL PASS。

### 原神 7.2 更新日「用户协议和隐私政策更新提示」自动处理（2026-11-04）

- **事故**：11-04 06:00-11:00 维护后游戏弹协议窗，`GenshinLauncher` /
  `GENSHIN_MONTHLY` 的 `genshin_enter_main` 连等 600s 都判「等待主界面超时」，
  原神月商店一整天没进去。当帧 OCR（`flow_failures` #170/#171）实锤弹窗上有
  「拒绝(0.65)@812,659」「同意(0.67)@1107,660」两个按钮。
- **根因不是"没识别到按钮"**：旧 `_pick` 用 `cand in text` 子串匹配 + 按置信度
  择优。正文「力。如您拒绝，将无法进入游戏。(0.89)」命中 `ENTRY_OCR_TEXTS` 的
  「进入游戏」，点在正文上并 `continue` 掉后面的确认分支；就算走到
  `CONFIRM_TEXTS`，正文「…应当阅读并同意《用户…」(0.94) 也会压过按钮
  「同意」(0.67)。**弹窗类界面里长正文含按钮词是常态，按钮 OCR 不能子串匹配**。
- **口径**：按钮级 OCR 一律走 `_pick_short_button`（`text.strip()` 精确等于目标词
  或至多长 2 字，长度 > 6 的长句直接丢弃）；协议弹窗在循环里优先级最高，识别靠
  标题关键词或「同意 + 拒绝」两个短按钮同时出现；点按钮按
  模板 `assets/templates/原神-用户协议-同意.png`（从当天失败截图裁、放大 2 倍，
  自匹配 0.9997）→ 精确短文本 → 固定比例 `(1107/1920, 660/1080)` 三级兜底。
  一次 OCR 由弹窗 / 入口 / 确认共用，点完重置节流重扫，别拿旧帧重复点。
- **ROI** `AGREE_REGION=(0.45,0.52,0.30,0.18)` 只覆盖右侧「同意」，把左侧
  「拒绝」挡在外面；宁可走固定比例兜底，也绝不能点到「拒绝」（点了就进不去游戏）。
- **边界**：只覆盖走 `genshin_enter_main` 的启动器 / 月度流程。日常原神由
  BetterGI exe 自己启动游戏（`apps.GenshinImpact` 未配 `prelaunch_flow`），
  登录页由 BetterGI 自己的 GameLoading 任务负责，本项目不介入；11-04 两次
  90 分钟超时属那条链路，别把两者混为一谈。
- 回归：`tests/suite_login_agreement_scroll_20261104.py` [1][2]。

## 绝区零游戏内按键/开菜单（2026-11-07 补全：···按钮与 F2 都不吃瞬时事件）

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

## 绝区零 ZZZ_MONTHLY 商城入口（2026-11-05 实机逐项验证）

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

### 统一坐标口径（换分辨率 / 开 DSR 必读）

用户机器是 **1080p 桌面 + NVIDIA DSR / 游戏内 2160p 渲染**。桌面合成后的
**窗口 rect 仍是 1920x1080**，所以 UI 点击坐标按窗口走；内部渲染倍率不改变
窗口坐标系，无需为 DSR 单独适配。但窗口真的变成 4K（换显示器/改桌面分辨率）
时，任何 1080p 绝对像素都会点空。口径如下：

1. **正式代码/配置只写窗口比例**：`*_point_frac` / `*_region_frac` 经
   `zzz_monthly_shop._frac_point`（`_window_rect(hwnd)` 换算）、
   `monthly_exchange._region_frac`、`nikki_calendar._click_ratio` 落地；
   模板匹配走多尺度 `scales`，天然跟分辨率走。16:9 之外的比例按宽高独立缩放。
2. **OCR 返回的 `center` 已经是屏幕绝对坐标**（`_ocr_scan` docstring：box 是
   截图局部坐标，center 已换算成屏幕绝对坐标），**禁止再按窗口缩放**，否则二次
   换算点飞；`box` 的宽高可作相对偏移单位（随分辨率自适应）。
3. **相对偏移按文字框高/宽算，不写死像素**：`_pair_click_point` 的
   `-2.2 * box_h`、`_exchange_entry_point` 的 `-1.1 * box_h` 都是这个口径，
   box 取不到才退窗高比例（`PAIR_FALLBACK_POINT` / `EXCHANGE_ICON_DY_WINDOW_RATIO`）。
4. **一次性提权探针**（`data/artifacts/*_stage*.py）里的 1080p 基准数字统一走
   `game_auto.runtime.ui_coords.screen(win, x, y)` / `offset` / `min_confirm_y` 换算；
   `click()` / `click_at()` 吃屏幕坐标，`click_ref()` 吃 1080p 基准坐标，
   两者别混。底部确认按钮阈值 `y>700` 也改成 `min_confirm_y(win)`（700/1080）。
5. 回归：`tests/suite_ui_coords_scaling_20261106.py` 锁 1080p/720p/1440p/2160p、
   副屏偏移、非 16:9、配置换算与暖暖图标偏移。

### 每月任务的边界：一个刷新周期 = 一条独立流程（2026-11-06）

**别把两个每月刷新的商店串进一条 `run_flow`。** 绝区零原 `ZZZ_MONTHLY` 是
7 步单流程：步骤 3「信号残响」的 action 返回 False 时
`foreground_flow_runner` 直接 `return False`，步骤 4–7「后勤商店」连跑都跑不到；
整条又只有 `monthly_flow:ZZZ_MONTHLY` 一个标记，一个失败下月两条一起重来。
11-01～11-06 日志里「后勤商店采购 / 哨站后勤 / 协会物资」0 条即此因。

正确口径（对齐暖暖晶石兑换/共鸣商店各自的 `monthly_sequence:*`）：
- 每个独立刷新周期一个 `flow_key`，各自 `monthly_flow:<KEY>` 门控、各自成败。
- `ZZZ_MONTHLY` 只留信号残响 3 步；新增 `ZZZ_LOGISTICS_MONTHLY` 6 步
  （启动 → 主界面 → 功能菜单 → 后勤商店 → 商店页 → 采购）。
- **2026-11-15 补第三例**：邦布币商店（`ZZZ_BANGBOO_MONTHLY`，买满邦布券）也没有并进
  `ZZZ_MONTHLY`——除了上面这条理由，还有个更硬的死锁：商品**买满后整卡消失**（11-08 起
  「一件没买到就看不到 = 失败不写标记」），共流程时任一步失败后的下批重跑，先跑的那步会因
  商品已消失永久失败，后一步永远轮不到。两条独立流程共享同一刷新周期没有问题；共享的是
  **标记和失败传播**才有问题。
- 调度主映射 `_MONTHLY_FLOW_BY_APP` / `_MONTHLY_RUNNERS` 仍是「一个 app 一条主流程」，
  **其它三个游戏零影响**；附加流程走 `_EXTRA_MONTHLY_FLOWS` /
  `_EXTRA_MONTHLY_RUNNERS`，`_append_monthly_report` 无论主流程成功、失败还是
  本月已完成（旧版在这里 `return`）都会跑附加流程。
- 两条都显式 `close_process_on_finish: true`：各自启动/关闭，避免上一条失败把游戏
  停在商城页、下一条接手残留状态；`reused_window` 时仍不误杀用户已开的窗口。
  代价是月初多启动一次客户端。
- 回归：`tests/suite_zzz_monthly_split_20261106.py` 锁配置拆分、独立 meta key、
  主映射不变、以及「主流程失败/已完成时附加流程照样跑」。

## 无限暖暖 · 奇想日历/晶石兑换/共鸣商店（2026-11-05）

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

### 22:45 归因更正：暖暖是 UE5，「日历打不开」不是按键被吞

- **上面的「L/H/ESC 被游戏吞掉」结论只适用于绝区零（Unity），不能套到暖暖。**
  暖暖是 **UE5**；翻历史日志，11-01 12:26:07 按第 2 下 `pyautogui.press('l')` 后
  12:26:10 OCR 区域数 **18→33**（日历页），随即 12:26:11 点「奇迹之冠」、
  12:26:13 进到 hub 页（OCR 只剩 4 项：奇迹之冠 / 争锋赛 / 搭配赛 / UID，
  **没有商城·换装·任务·设计图**，所以 11-04 加的 `_is_main_world` 前置不会
  误杀真日历页）。用户记得的「点文字点不进去改为点水晶碎片」正是这之后的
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

### 23:11 用户实锤：主世界鼠标被锁，顶栏图标必须有 Alt 才能点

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

### 23:28 定案（用户拍板）：撤掉鼠标方案，只按 L / H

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

- 用户追问「所以为啥暖暖不在前台？有失败快照证据吗」——**没有**。逐条复核：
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

## 蓝色星原抽卡记录采集（2026-12-05 落地，链路与坑）

抽卡记录是**游戏原生 UI**，没有 authkey 链接、没有 HTTP 接口，协议是 KCP over
UDP 2001 上的 `manjuu/gate/v3` 加密通道（详见
[02-credentials-security.md](02-credentials-security.md) 与
[notes/azur-promilia-gacha-research-20261205.md](../notes/azur-promilia-gacha-research-20261205.md)）。
因此整条链路是「本地旁路抓包 → 映射 → 入库 → 抽卡页」，分五层：

| 层 | 文件 | 职责 |
|---|---|---|
| 协议 | `gacha/azur_promilia_kcp.py` | KCP 分片重组（按 `una` 推窗口）、protobuf wire 解码 |
| 采集 | `gacha/azur_promilia_capture.py` | WinDivert 旁路，**强制 recv→send 回注** |
| 提权 | `tools/azur_capture_elevated.py` | 管理员子进程，状态机写文件；全量行写 `*.rows.jsonl` |
| 编排 | `gacha/azur_promilia_job.py` | 起子进程、轮询状态、读回行、入库（uid 解析） |
| 展示 | `gacha/hub.py` / `GachaView.qml` | 蓝原装配分支 + 采集面板 |

**必须记住的四条口径**：

1. **uid 只从记录里取**：`GachaRecord.player_id`（回包字段 1）是唯一「从协议
   直采」的身份来源。抓包侧不读账号配置；一条都没有时**拒写**而不是造一个
   uid——编出来的 uid 会污染抽卡页账号列表，比"没采到"更难收拾。
2. **状态文件与全量行分开**：`capture_out.json` 每 0.5 秒整份重写，只放进度 +
   200 行预览；全量行收尾时一次性写 `*.rows.jsonl`。两处命名必须同步改
   （`job.ROWS_SUFFIX` ↔ `rows_path_for`）。
3. **池分类按映射表大类判，不按产物反推**：角色池一样会出灵子（专武位），
   按"池里出过灵子"判会把限定角色池整池标成武器池（已实测踩到）。分类走
   `_azur_pool_category`：category 1→角色、2/10→武器位、8/9→常驻。
4. **垫数按池号（`uigf_gacha_type`）累计，不按显示名**：限定池换期会改名，
   按名聚合会把同一池拆成两个、垫数从 0 重算。显示名取最近一次导入的那行。

保底：角色池 90、灵子池 80（灵子池不歪）。灵子池判定先用映射表大类，
未登记的池才退回「池名含灵子」。

实机注意：采集需要管理员权限（WinDivert 驱动），主进程非管理员时由
`ShellExecuteW(runas)` 只把采集这一件事提权，采完即退出、权限不外溢。
玩家需要在游戏里打开抽卡记录页并翻到底，服务端只按 category 分页下发。

回归：`tests/suite_azur_gacha_kcp_20261205.py`（协议/映射，26 组）+
`tests/suite_azur_gacha_job_20261205.py`（编排/装配，19 组）。

### OCR 读屏采集（2026-12-05 落地，第二条数据源）

抓包这条路**解不了密**（34 字节头之后是 AES-GCM 密文），而抽卡记录是原生 UI、
本来就以明文渲染在屏幕上。因此并行做了一条 **OCR 读屏**链路，两条互补：
抓包快且能自动取 uid，OCR 慢但确定、普通权限、不受协议改版影响。

| 层 | 文件 | 职责 |
|---|---|---|
| 版面 | `gacha/azur_promilia_ocr.py` | 帧 → 记录行（纯逻辑，不截图/不点击） |
| 采集 | `runtime/azur_promilia_ocr_collect.py` | 场景识别、池标签、翻页、UI 入口 |
| 展示 | `gacha/hub.py` / `GachaView.qml` | 「OCR 读屏采集」按钮（`azurOcrCollectButton`） |

**五条口径**：

1. **必须双证据才认记录页**：标题类文案（观测历史/抽卡记录/观测记录…）**且**
   至少 2 条已知产物名。只有产物名 → 可能在主世界；只有标题 → 可能还在加载。
   两道都过不了就 `is_history=False`，**绝不往库里写主世界 HUD 的角色名**。
2. **星级不从画面认**：一律走映射表按名字反查（`stars = rarity_raw + 1` 已在
   映射表里归一化）。认颜色/星星图标在版本改版和分辨率变化下必碎。
3. **名字近似只在 ≥3 字且编辑距离 ≤1 且唯一命中时接受**：2 字名（佩佩/芃芃）
   模糊匹配会把 A 认成 B，落错 `item_id` 后统计直接错位，宁可漏一条。
4. **池号靠标签行判，判不出就不采该池**：记录页顶部同屏列出所有卡池标签
   （选中高亮、其余灰暗）。判定要「多个池名在同一水平带」+「置信度最高者
   比次高者高 ≥0.08」；分不出选中态返回空串并跳过该屏的池归属——
   用错池号会让垫数跨池串味，比少采更糟。
5. **uid 必须由调用方给**：OCR 读不到 `player_id`。缺 uid 直接失败，
   **不编 uid**（与抓包链路口径一致）。UI 从账号列表取第一个，没有就提示
   先跑一次抓包。

翻页：逐格发滚轮（`pyautogui.scroll(-1)` 之间留 80ms，Unity 逐帧吃事件，
一次性发 delta 会整段被吞）、**方向为负（向下 = 更早）**、用「文本集合签名」
判内容是否真的换了（带坐标会被卡片光效抖动骗），连续 2 屏无变化判定到底。
重叠行按「池+名字+时间+星级」去重（不带坐标——翻页后同一行会换高度）。

做不到的事（明确写死）：滚动到中途若出现「加载更多」按钮需人工先点一次；
长列表滚动期间若游戏掉帧，OCR 可能读到半渲染行，表现为该行缺时间（不会
错配，因为时间按 ±3% 帧高的行带绑定）。

回归：`tests/suite_azur_gacha_ocr_20261205.py`（12 组 50 项，含端到端写临时库
与幂等、HUD 拒采、池标签歧义拒猜、跨年时间推断）。

### 悠悠 data.json 导入（2026-12-06 落地，第三条数据源）

外部悠悠采集器（`yoyo-gate`，闭源、带 WinDivert、需管理员）在用户本机采完后
会导出 `yoyo-data` v2 JSON。本仓**只读文件**：不下载、不缓存、不打包、不代跑，
也不把它的二进制放进仓库（无 LICENSE）。入口是抽卡页「导入悠悠 data.json」
（`azurYoyoImportButton`）→ `bridge.importAzurYoyo` → `gacha/azur_promilia_yoyo.py`。

**三条口径**（都来自实机 61 抽校验）：

1. **十连必须合成键**：`GachaHistoryItem` 一条 = 一次十连，`record_id` 共用，
   靠 `reward_index`（1 起、10→1 倒序）区分。本仓 `gacha_records` 只按
   `record_id` 去重，所以导入时写 `<record_id>_<reward_index>`；不合成会把
   十连压成一条。
2. **池名只到分类级**：文件里只有 `category`（1/2/8/9/10），没有 `pool_id`
   和单期池名。`gacha_type` 取映射表 `categories` 的名称（弦定观测/羁点观测/
   新手观测/角色常驻/灵子常驻），`uigf_gacha_type` 写 `category:<n>`。
   因此抽卡页的「限定/常驻」分组正确，但看不到「桃笺为契」这类单期名。
3. **名字/星级靠映射表回填**：文件不带名字与星级，按 `item_type:item_id`
   查 `azur_promilia_mapping.json`；查不到时名字写 `未知 #<id>`、星级留空，
   **不按画面或概率猜**。新角色上线后要同步刷新映射表，否则会显示未知。

重复导入同一文件靠 `(game_code, uid, record_id)` 唯一键更新，不翻倍。
实机校验：61 抽 / 5 批次 / 3 个池 / 2 个五星，30 个物品 ID 全部命中映射表
（resource_version 2302423）。回归：`tests/suite_azur_yoyo_import_20261206.py`
（校验/合成键/分类池名/回填/未知回退/时间口径/重复导入只更新）。

## 抽卡页「歪/中」判定口径（2026-12-06 补终末地）

出金明细里的 歪/中、以及池汇总行的歪率，按游戏分两套口径：

| 游戏 | 判定方式 | 常驻/不判范围 |
|---|---|---|
| 原神 / 星铁 / 绝区零 / 鸣潮 | 名字落在常驻名单 = 歪 | 武器/光锥/音擎池、集录祈愿、常驻池、邦布池 |
| 终末地 | **按卡池档期判**：`raw_json.pool_name` 查 `gacha/endfield_banners.json`，≠当期 UP 就是歪 | 复刻角色池（自选/累计多红）、辉光庆典（joint 多 UP）、常驻池、武器 |
| 异环 | **不逐条判**：官方明细只有 charid/rareCount/luckyType/timeStamp，不带 UP 标记 | 角色棋盘与弧盘研募整池都不出逐条歪标，机制写在池卡上（见下） |

**终末地为什么不能照抄米哈游那套**：特许寻访里可能出现的 6★ = 当期 UP +
常驻五人（别礼/骏卫/余烬/艾尔黛拉/黎风）+ 前 3 期 UP（官方规则：UP 干员
3 次特许寻访后移出、且不进基础寻访）。所以「歪」不一定是常驻——08-11
「晨星于此闪耀」池（UP 梨诺）里出的两条诀就是歪，只拿常驻名单判会把它
标成中。档期表只收官方「特许寻访说明」明确写了「概率提升的6星干员为
【X】」的池子，查不到就不判（表里没有的池 `up_state` 留空，不猜）。

**展示口径**（2026-12-06）：出金明细的逐条徽章**只标「歪」不标「中」**——中了没中看角色名就知道，命中 UP 再挂个绿「中」是视觉噪声；`GachaView.qml` 徽章 `visible` 由 `up_state` 非空收窄为 `=== "lost"`。后端 `up_state` 仍两个值都写（池汇总「歪 N · 中 M · 歪率」依赖），只收展示层。

**保底口径**：终末地 6★ 基础 0.8%、65 抽起加概率、**80 抽小保底**必出
（`hub.GACHA_GAME_DEFS["endfield"]["pity_cap"]`，旧值 99 是早期猜的）；另有
「本期累计 **120 抽**必出当期 UP」的大保底，**不跨池继承**，也不存在「歪了
下一金必中」。所以池汇总对终末地不给「大保底必中/小保底」文案，改由后端拼
`pool_stats[*].summary_text`：「歪 N · 中 M · 歪率 X%（50/50 共 N 金）·
大保底 120 抽·不跨池」；`GachaView.qml` 优先用这段，取不到才回退旧拼法。

数据落地链：`endfield_analysis.db_to_endfield_records` 保留 `pool_name`
（真实卡池名）→ `hub._draw_row(banner_name=…)` → `luck_analysis.mark_record_tags`
→ `judge_up_state(..., banner_name=…)`。加新一期卡池只需在档期表里补一条
（池名 + 池号 + UP + 公告链接），不用改代码。

回归：`tests/suite_endfield_up_banner_20261206.py`（档期表完整性、正反样本、
本机真实 11 金序列 → 6 歪 5 中 / 54.5%、上限 80、池汇总文案、QML 绑定）。

**异环弧盘研募口径**（2026-12-06）：角色棋盘 90 抽必出当期 UP、100% 不歪；
弧盘研募是**含歪池**——S 弧盘 60 抽小保底、当期 UP 80 抽大保底，80 抽前出的
S 只有 25% 是当期 UP（约 75% 歪）。以前 `_pity_cap` 把它当普通武器池返回 80，
池头用官方 `m=60`、行上欧非档位却按 80 分档：57 抽被标「正常」，真实离 S 保底
只剩 3 抽（38 抽也被错标「偏欧」）。现在 `_pity_cap("nte", "弧盘研募")` 返回
60，80 抽大保底只作为 `up_pity_cap` 写进池卡说明，不再混进统一上限。

**不能拿常驻 S 弧盘名单判歪**：往期 UP 歪出来的也是 S 弧盘，75% 歪率下会错一
大片；`luckyType` 实测也不是歪/中标记（6 条 100% 不歪的限定棋盘里取值为
0/1/3/3/0/4）。因此逐条歪标保持留空，口径放在池卡：`NTE_POOL_MECHANICS`
给弧盘研募 `mechanic_tag=含歪`、`mechanic_note`（60/80/25% 三段）与
`high_noun=S 弧盘`，QML 在池卡/卡池行渲染「含歪」标、展开区渲染说明，并把
「出金 N」换成「S 弧盘 N」。12 条 S 弧盘按 25% UP 口径期望只有约 3 条是当期
专武，不再看起来像「12 把限定」。异环的稀有度标签同步改为「S级」（
`GACHA_GAME_DEFS["nte"]["high_label"]`），不再显示五星。

回归：`suite_gacha_hub_20261129` 增 6 项（弧盘 60 / 角色池 90 / 其他武器池仍
80 / 含歪字段完整 / 57→非、38→正常 / QML 机制标与说明实际渲染）。

> AI生成
