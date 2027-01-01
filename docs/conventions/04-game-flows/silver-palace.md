# 白银之城（Silver Palace） — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义）。

## 现行口径

- 白银之城（Silver Palace，乐元素，2026-12-12 **预注册**，未实机启动）：
  `games/silver_palace.py` 只有身份与启动配置（`normal` 型、
  `SilverPalaceClient-Win64-Shipping.exe`、`disk_root_up_levels=4`），**没有任何
  日常流程、模板与第三方脚本**。链路（静态取证 + 只读探针）：安装根
  `Launcher.exe`（asInvoker stub，只导入 `ShellExecuteExW`，内含 `runas`）→
  `<安装根>\<版本>\SilverPalaceLauncherCN.exe`（**requireAdministrator**，Qt 6.9.3，
  窗口标题「白银之城」）→ `Silver Palace\SilverPalaceClient.exe`（UE 引导，内嵌
  Shipping 路径）→ `SilverPalace\Binaries\Win64\SilverPalaceClient-Win64-Shipping.exe`。
  四处坑（细节见档案 docstring）：
  ①**整条链提权**。取证机 UAC 是管理员自动提权（`ConsentPromptBehaviorAdmin=0`），
  stub 的 runas 静默升权；默认策略机器会在安全桌面弹 UAC，把后续任务的点击全
  挡住——无人值守先预提权（同逆水寒）。
  ②**磁盘统计上溯 4 层**（Win64 → Binaries → SilverPalace → `Silver Palace` →
  安装根），不是逆水寒的 1：实跑后进程快照回写的永远是那层深路径。父目录
  `<ProgramFiles>\Game` 是公共父目录，不能去；缺 `_discovery.game_exe_path`
  种子时 disk_usage 会回落拿安装根的 `Launcher.exe` 再上溯 4 层、一路顶到盘符根，
  所以本机 app_config 已种种子（清空自动识别缓存后需实跑一次回填）。
  ③**根 stub 是通用名 `Launcher.exe`**（逆水寒同名）——2026-12-12 起档案开
  `cleanup_by_pid_only`，任务全程只按 PID 管本轮进程（机制见 06 分篇「通用名
  启动器只按 PID 清理」）。开关没开时控制器有三处从 `launcher` 文件名推导出
  全机通杀的 `launcher.exe`（收尾的启动器主进程 + normal 型脚本名兜底、启动前
  预清理、收尾轮询与任务间隔冷却期扫杀），会误杀蓝原 / 鸣潮 / 逆水寒的启动器；
  `_launch_normal` 的子串匹配还会把别人的启动器认成本任务的脚本 PID。接流程时
  `close_flow_processes` / `window_process_names` / `cleanup_processes` 等
  **显式点名**名单照旧禁入 `launcher.exe`（开关只关「推导出来的」按名杀）。
  真启动器 `SilverPalaceLauncherCN.exe` 不在本轮进程树里（runas 链父 PID 断），
  游戏关闭后会留着；若它会抢前台，按明确点名补
  `close_launcher_processes: [SilverPalaceLauncherCN.exe]`。备选仍是把
  `apps.SilverPalace.launcher` 改指版本目录里的 `SilverPalaceLauncherCN.exe`
  （路径发现随版本目录迁移），但那必须**管理员** GameAuto 才拉得起（非管理员
  CreateProcess 立刻报 WinError 740）。
  ④**客户端自带腾讯 ACE 反作弊**（`SilverPalace\Binaries\Win64\AntiCheatExpert\`，
  内核驱动 ACE-BASE / ACE-CORE）。预注册只启动与监控、不发合成输入；将来接
  点击 / OCR 流程前先确认 ACE 的检测口径与封号风险并由使用者拍板，不要照搬
  其他游戏的点击链。
  另：启动器里游戏目录可改（`app.conf.dat` 的 `SilverPalacerPath`），本体可能装在
  别的盘——磁盘统计只信真实进程路径，不要按启动器所在盘推。

- 2026-12-15 **启动器「开始游戏」接管**（用户实机截图
  `data/artifacts/ref_silver_palace_launcher_20261215.png`，1285x714）：
  官方启动器就绪界面右下角是金色按钮「开始游戏」（按钮矩形
  (988,551)-(1229,610)，onnxocr v6 文字框 (1083,566)-(1173,593) conf 1.00），
  模板 `assets/templates/白银之城-开始游戏.png` 从该图裁 (986,549)-(1232,613)
  （246x64，在参考图上匹配中心 (1109,581)，已登记 `TEXT_TEMPLATE_OCR_MEMORY`）。
  新增 `flow_configs` 流程 `SilverPalaceLauncher`（双份配置同步）：
  `exe_from_app: SilverPalace`（取 `apps.SilverPalace.launcher` 安装根
  `Launcher.exe`）→ 按标题「白银之城」/进程 `SilverPalaceLauncherCN.exe`
  接管启动器窗口（`reuse_existing_window: true`，`close_process_on_finish` /
  `close_process_on_fail` 都关——复用用户已开启动器时不误杀）→ 点「开始游戏」
  （模板 + OCR smart 兜底，180s 内等按钮，找不到如实失败取证）→ wait_process
  等 `SilverPalaceClient-Win64-Shipping.exe`（900s）。档案 default_app 接
  `prelaunch_flow: "SilverPalaceLauncher"`：GameAuto 在拉起脚本/模块 runner
  前先点起来，模块模式的 `_ensure_game_running_for_module` 与 ok-sp runner
  首帧才不空等；ok-sp `LauncherTask` 保留作为游戏未运行时的脚本侧兜底。
  整条链提权：非管理员时流程 `_uipi_block_reason` 直接诚实失败（默认 UAC
  策略机器需预提权）。**只处理就绪态「开始游戏」**：更新中/登录弹窗等其它
  启动器界面尚无实机截图，不猜按钮文案。启动器界面与点击链路**未实机跑过**
  （按截图定标；回归 `tests/suite_silver_palace_launcher_20261215.py`）。

- 2026-12-18 **一条龙接入**：ok-sp 新增整合任务 `OneDragonTask`（`tasks/one_dragon.py`）：
  主世界 → 待办领取 → 邮箱「领取全部」→ 清体力进「实战锻炼」副本 → 副本内驱动
  `BaseCombatTask.run_combat_round()` 自动战斗 → 等回主世界 → 收尾确认主世界；`Max Dungeon Runs`
  可配多轮。复用 `TodoDailyFlowMixin` / `StaminaFlowMixin` / `MailClaimMixin`，领取/进本仍走
  `ActionJournal`。ok-script 的 onetime 任务运行期间不调度 trigger，所以战斗回合由一条龙内驱动，
  与 `AutoCombatTask` 共用同一套逻辑。实机「战斗失败」页（「战斗失败」+ 底部「复苏」，ESC 无效）
  只识别 + 截图 + OCR 后如实失败，**不点未取证的「复苏」**；副本结束以「回到主世界」为准
  （没有独立结算领奖页证据，不猜按钮）。同步修 12-18 实机问题：入战滞回 `Combat Exit Frames`（默认 3）、
  槽位头像记忆兜底（劳伦战斗内 0.48~0.59 不命中时按主世界预读恢复角色类）、切人超时 3s + 2s 冷却
  保持当前角色输出（不再抛错结束整轮）、`BaseCombatTask` 继承 `GameTaskBase` 接入输入守卫。
  game_auto 侧 `games/silver_palace.py` 的 `module_mode.task` 默认值由 `LauncherTask` 改为
  `OneDragonTask`（`close_game` 仍 False）；ok-sp 仓库全量离线单测通过（12-18 为 406 项），**整条链与
  修复后自动战斗于 2026-12-19 提权实机复测通过**（见下条）。

- 2026-12-19 **一条龙提权实机整链复测通过**（客户端 1.0.0.31，管理员 ok-sp `.venv` python，
  `OK(headless).run_task("OneDragonTask")`）：① 冷启动轮（15:20:39 起，`AutoStartGameTask` →
  `LauncherTask` → 一条龙）：官方启动器 → 标题页 → 主世界约 87s；待办领取 1 项；邮箱「领取全部」
  （无确认/浮层，默认口径）；历练「实战锻炼」进本自动战斗约 2m17s 回主世界；侦探行令「纪事」
  金环确认 →「一键收取」→ 行录等级提升 8→9、任务行变「已领取」；随后因旧页面判据要求「一键收取」
  仍在而误判离开页面失败。② 修复后从主世界起第二轮 351s 全链完成：日志
  「一条龙完成：待办领取 0 项；邮箱领取完成；历练副本 1 轮；侦探行令 纪事无可收/行录已收」
  （纪事页无按钮按常驻锚点认页面并跳过；行录页「一键收取」→「已获得」浮层 → 点「点击空白区域
  关闭」→ ESC×2 回主世界确认）。`configs/daily-pending.json` 全程无残留。
  本轮修掉的实机问题（均在 ok-sp 仓库，未改 game_auto 流程代码）：
  - `AutoStartGameTask` 同步调 `LauncherTask.run()`：LauncherTask 不在 onetime 队列（`_enabled=False`），
    `GameTaskBase._is_task_stopped` 误判 stopped，输入守卫拒绝点击启动器「开始游戏」→ 新增
    `delegated_task_run` 委派标记（守卫改看 `executor.current_task._enabled` + 委派上下文，无当前任务 fail-closed）；
  - 1.0.0.31 更新完成弹窗：文字先被 OCR 识别、按钮还在淡入，首次点击被吞后干等 180s → 先等 1.5s，
    点后每 20s 未重启就重新定位「确认」再点（最多 3 次，总预算 180s）；
  - 侦探行令页面判据补常驻锚点「真理的信标」（包含匹配、只读不点）；收取回执新增「一键收取按钮
    消失且标题仍在」；「已领取」是任务状态标签（点前可能已存在），移出 `PASS_NOTICE_TEXTS`；
  - ok-sp 页面骨架统一 `PageSkeletonTask` 管线（读屏→规则→配置坐标→ActionJournal→FrameGate→回执）
    + `SkeletonModuleAdapter` 接 `DailyOrchestrator`；7 个骨架默认仍禁用/PLANNED/visible=False；
    ok-sp 全量离线 552 项通过、隐私体检通过。
  仍未做/未验证：E/Q/F 读屏校准（仍盲发 + 0.5s 冷却）、红黄闪光「提示音模板」缺失（视觉实机
  偶有命中日志，第二轮 0 命中）、`战斗失败` 页只识别取证不点「复苏」及人工退出方式、
  `Max Dungeon Runs > 1` 的多轮副本、GameAuto `module_mode.enabled` 仍 False（按需手开）。

- 2026-12-20 **提权复测（客户端 1.0.0.36，启动器版本目录 1.2.8.2416）**，实机方式同 12-17
  （ShellExecuteW runas 静默提权 + ok-sp headless `python -m ok run_task <task> -c config:config`）：
  ① 轮次 A 冷启动（`AutoStartGameTask` → `LauncherTask`）：启动器段全部通过（拉安装根 stub →
  2s 后接管启动器窗口 1296x736 → 点「开始游戏」→ 等到客户端窗口 1920x1080 → 切前台），但
  「等待标题页」满 300s 超时，失败取证 OCR 是「正在编译着色器,请耐心等待 / 80.46%」——
  **新版本首次启动整轮着色器编译 5 分钟以上**（约 08:17:20 窗口可见 → 08:22:40 标题页），期间既无
  标题页文案也无主世界 HUD。预钩子失败把同批的一条龙连带禁用，游戏留在编译页。修（ok-sp
  `tasks/launcher.py`，未改 game_auto 流程代码）：`_handle_title_screen` 新启动/已运行两个分支命中
  `_shader_compiling()`（画面下部中央小区域只读 OCR，不新增点击）就把计时起点拉到当前、每 30s 一条
  心跳；编译总时长超过 `SHADER_COMPILE_MAX_SEC=1800s` 才走 `_raise_enter_game_failed` 熔断。
  新增 `ShaderCompileWaitTest` 6 个用例；用当次失败取证截图做同款 onnxocr 命中回放
  （`正在编译着色器,请耐心等待` 0.99，框 (842,910)-(1077,929)）+ 标题页截图负例（同区域无命中）。
  **修复后的编译场景未再实机复现**（着色器只编译一次），下次版本更新首启时验收。
  ② 轮次 B-1 已运行接管（游戏停在标题页，手跑 `LauncherTask`）：点 CLICK TO START (961,762) →
  23s「已确认进入主世界」。
  ③ 轮次 B-2 一条龙（主世界起，08:33:23 → 08:37:04）：待办城中漫游领取 1 项 → 邮箱「领取全部」
  （默认口径）→ 城市地产余额 34521 → 41744、与预览 +7223 一致、冷却 299s → 历练「实战锻炼」
  前往 → 快速移动 → W 2 步 → F 开启历练 → 进入历练 → 副本 HUD，自动战斗（切人/右键化解）→
  **08:37:03 输入守卫 `user_busy`「用户正按着 Left mouse button」按设计让位，一条龙停止**（守卫用
  `GetAsyncKeyState(VK_LBUTTON)`，脚本当时只发右键化解，左键来自外部）。「等回主世界 → 侦探行令 →
  收尾确认」本轮未执行，`daily-pending.json` 无残留；脚本停手后副本倒计时走完停在「战斗失败」页。
  ④ 「战斗失败」页「复苏」一次实机取证（使用者问答里明确授权、仅此一次）：提权一次性脚本在
  「前台 = 游戏窗口、无按键/鼠标按住、区域 OCR 命中」三项校验后点框中心 (959,989)@1080p 一次
  （Pynput 20 步平滑 + 悬停 0.35s + 按住 0.15s）→ **点击后 ≤3s 回到主世界**，落点在副本入口沙漏
  传送点旁，无确认弹窗/无可见消耗提示；**是否消耗道具未取证**（单次观察），不构成自动点击授权。
  提权包装的坑（一次性脚本层面，不在任务代码里）：PowerShell 5.1 把无 BOM UTF-8 的 `.ps1` 按 GBK
  解码，中文注释行末落单的高位字节会吞掉换行、把下一行代码并进注释（`$bat` 未定义 → `cmd /c ""`
  空跑，退出码 0 且没有任何日志）——提权包装脚本一律纯 ASCII；`python -m ok run_task <不存在的
  任务名>` 打印 `Task not found` 后进程不退出，别拿它当探针（本次残留一个提权 python，按 PID 提权
  taskkill 清掉）；提权 cmd 的工作目录是 `System32`，在里面直接用 onnxocr 会把优化模型缓存写到
  `System32\cache\`（管理员所有），本次已提权删除——一次性脚本先 `cd` 到工程目录。
  **并发提示**：本轮运行期间同机另一会话正在给 ok-sp 接入「历练领奖闭环」（08:32 重生成模板、
  08:33~08:49 改 `tasks/` 与 `OneDragonTask.json`），B-2 跑的是 08:33:21 那一刻的磁盘快照、不含领奖
  闭环；08:37:03 的左键来自外部，无法区分是使用者还是另一会话。实机期间不要有两个会话同时占用
  这台机器的前台。当前工作区全量离线 652 项通过（含对方新增用例），ok-sp 隐私门禁通过。
  仍未做/未验证：修复后的编译场景实机复现、含领奖闭环的一条龙整链无中断实机复测、侦探行令 + 收尾
  （12-19 已通过，本轮未跑到）、`Max Dungeon Runs > 1`、E/Q/F 读屏校准、GameAuto
  `module_mode.enabled` 仍 False。另观察到一个待定缺口（未改）：`AutoStartGameTask` 在游戏进程已存在时
  直接「跳过自动拉起」，不处理「已运行但停在标题页/加载页」——那种状态要手跑「启动游戏」任务接管；
  GameAuto prelaunch 拉起后客户端还在加载时，module runner 的一条龙会在 15s 主世界确认处失败。

- 2026-12-21 **对照其他脚本补齐功能**（ok-sp 工程，全部默认关闭/离线验证、未实机取证；细节见 ok-sp
  `README.md` 与 `AGENTS.md` 的 2026-12-21 节）：一条龙配置页新增可选步骤——阶段计划、一键派遣、
  活动签到、漫游足迹礼盒、补活跃（峰值咖啡回调走咖啡流程/绿色消耗品）、咖啡工坊（MIT sp-auto-coffee 识别核心）、
  红藤秘弈（MIT silverpalace-auto 策略移植）、希尔伯特旅馆；历练增强支持 5 分类副本/最高难度/预算/倍率/预留/
  多场续战/队列/周本重案回顾（旧 `Max Dungeon Runs` 默认配置链路保持兼容）；`LauncherTask` 新增一键登录/小月卡
  （`启用一键登录`/`自动领取小月卡` 默认关，都关时不进入流程）；邮件「领取全部」亮灰多状态（`Verify Mail Button State`）
  与侦探行令周经验上限守卫（`Pass Weekly Cap Guard` 默认开）；任务页新增可见项「皇家骑术竞技赛」（无入口导航，
  需手动到赛前页）与触发区「自动推进剧情」「自动收集线索」（默认 `_enabled=False`）；基础设施补齐每步异常 5s
  重试/连续 5 次失败暂停通知（`resilience.py`/`notify.py`）、诊断包 CLI（`tools/export_diagnostics.py`）与
  预览/保存截图左下 UID 马赛克（`preview_privacy.py`，`config.screenshot_processor`）。所有新页面文案/坐标/模板
  未在本工程实机校准，按 ok-sp `docs/validation.md` 校准顺序补夹具后再启用；新增离线测试与隐私门禁通过。

- 2026-12-21 **一条龙启动前置（GameAuto 侧）**：GameAuto 的 `prelaunch_flow` 只等客户端进程出现，
  游戏可能仍停在标题页/着色器编译/加载页，而 `OneDragonTask` 的 `_ensure_main_world` 只等 15s
  （12-20 已记录该缺口）。game_auto `module_mode` 新增 `bootstrap_task: LauncherTask` /
  `bootstrap_timeout: 2100`：controller 在一条龙前先让 ok-sp `LauncherTask` 接管已运行游戏
  （点 CLICK TO START → 等更新/编译/加载 → 确认主世界），前置失败短路并带失败取证，不再空跑
  一条龙；模块等待总预算 = bootstrap + 主任务。未配置 bootstrap 的 ok-ww/ok-hna 行为不变。
  离线回归 `tests/suite_silver_palace_one_dragon_20261221.py`；**未实机跑过 bootstrap 链路**
  （需管理员 GameAuto + 游戏停在标题页/加载页时验收）。

- 2026-12-22 **一条龙跑完后残留客户端霸占前台 → 本轮拉起的客户端跑完就关**：
  `module_mode.close_game=False` 原本是「跑完停在主世界、用户想接着玩」，但 GameAuto
  自己经官方启动器拉起的客户端会**全屏占着前台**，直到下一个任务自己清理它
  ——12-22 白银之城客户端（PID 18868）从 12:04:42 一直活到 12:32:27，期间把崩铁
  12:17:53 的整屏取证拍成了白银之城的画面（崩铁游戏 12:17:30 已自行退出，取证时
  前台只剩白银之城）。
  **用户口径「一条龙打完就关」**：收尾按归属分三档（`_settle_leftover_game_window`）
  ——① 本轮由 GameAuto 经启动器拉起的客户端（`_module_game_launch_owned=True`，
  `_monitor_module_task` 写进 `runtime_processes["game_owned"]`）**直接关闭**（含子
  进程树，走 `safe_kill_process`，关闭后再扫杀可能弹出的启动器/更新窗），用户想玩
  再自己启动；② 任务开始时游戏已在跑（用户自己的实例，`False`）**一律不动**，不杀
  进程也不动窗口；③ 归属未知（`script_starts_game` 交给脚本拉起等）或关闭没成功时
  退回最小化（`_minimize_leftover_game_window`），只回收前台占用。认领按 PID + 进程名
  + 创建时间三重核对，PID 被系统回收给别人时绝不动手。「跑完关游戏」开关（`close_game`）
  因此只管「你自己开着的实例」：关掉它时本轮拉起的客户端照样会关。
  回归 `tests/suite_hsr_stale_logdir_20261222.py` [4]~[7]（30 项）。

- 2026-12-25 **GameAuto 提权实机复测白银之城一条龙（含 `bootstrap_task=LauncherTask` 与领奖闭环核验，两轮）**：
  ① **通过段**：`SilverPalaceLauncher` 前置流程（模板命中「开始游戏」→ 拉起 `SilverPalaceClient-Win64-Shipping.exe`）
  与 `module_mode.bootstrap_task=LauncherTask`（首次实机验收：编译着色器检测 → 标题页唤醒/CLICK TO START →
  小月卡自动领取 28 天并关闭回主世界 → 主世界确认，约 60–73s）两轮均稳定通过；一条龙内记住 4 角色头像、
  商城月度跳过（2026-12 已购）、待办「城中漫游」领取 1 项、城市地产领取核验（88410→105951，+17541=预览，
  冷却 299s）、增强历练页读右上角场景精力（`195/240`，按清空体力规划 6 场）及进入「实战锻炼」自动战斗通关
  （含音频/视觉黄光右键化解）均实机跑通。
  ② **首轮失败并已修复（ok-sp 侧）**：邮箱有未领补偿邮件时点「领取全部」弹出「已获得」浮层并领完附件，
  但 `OneDragonTask` 多继承 MRO 中 `MallFlowMixin._close_reward_overlay` 排在 `MailClaimMixin._close_reward_overlay`
  之前，关浮层后误调商城 `_wait_overlay_closed` 死等回到商城页超时（`mall_reward_close_failed`，截图确认已回邮件页）。
  已将 ok-sp `tasks/mall.py` 重命名为 `_close_mall_reward_overlay` / `_wait_mall_overlay_closed` 并在
  `tests/test_one_dragon.py` 补 MRO 回归测试；次轮邮箱空列表按默认口径顺利通过。另静态审计 MRO 发现
  `RoamGiftFlowMixin` 与 `SignInFlowMixin` 亦存在 `read_view`/`decide`/`verify`/`action_effect` 同名覆盖隐患
  （当前均属默认未勾选的实验性日常，启用前需拆分）。
  ③ **次轮卡点（历练领奖闭环未跑通）**：第 1 轮副本通关回主世界后，模板命中屏幕左边缘离屏书页徽记 `< 📖`
  （初始 `(322,368)`），但 `TrainingClaimFlowMixin._turn_camera_step` 连续发送 36 步
  `SendInput(MOUSEEVENTF_MOVE, dx=-260)`（含 2 轮 `S` 后退恢复）未能将沙漏转入视野，标记停在椭圆最左端
  `(272,442)` 纹丝不动，行走 0 步后在 `training_claim_prompt_not_found` 失败取证（未发领奖输入、无
  `daily-pending.json` 残留）；后续 F 弹窗/选档/确认领奖/「再来一次」续战/侦探行令本轮未跑到。待后续专门
  查明 UE + ACE 环境下白银之城转镜头生效方式（小步长 / `mouse_event` / 键位移动 + 视角复位等）后再复测。
  ④ **GameAuto 侧旁路观察（未改）**：本轮冷启动由 `prelaunch_flow` 拉起客户端后，进入
  `_ensure_game_running_for_module` 时客户端进程已存在，`_module_game_launch_owned` 被记为 `False`
  （「任务开始时游戏已由用户启动，收尾保持不动」），与 12-22「本轮拉起的客户端打完就关」口径存在归属脱节，
  留待后续在 `automation_controller` 统一处理。

- 2026-12-26 **每月商店统一监控接入**：ok-sp 已在一条龙启动检测中实现商城月度采购（思维砂砾
  买满审视弹/解谜弹，状态落盘 `<ok-sp>/configs/mall-monthly-state.json`，开关在
  `OneDragonTask.json`「商城月度采购」/ 旧 `Run Mall Monthly`，待核验账本在
  `daily-pending.json`）。`runtime/external_handoff.py` 新增 `resolve_oksp_root()` /
  `read_oksp_monthly()` 并注册入 `collect()`（键 `sp_oksp_monthly`），每天随批次巡检与日报
  报账（1-4 号未购等待不告警，5 号起告警，存在 `mall_monthly` 待核验账本按 `partial` 告警），
  同时经 `AutomationView.getExternalPeriodicStatus()` 在「一条龙配置 → 随日常自动执行（月商店 /
  周常）」卡片底部「外部脚本周期监控（只读）」分区统一展示（细节见
  [07-operations/scheduling.md](../07-operations/scheduling.md)）。回归
  `tests/suite_external_handoff_oksp_20261226.py`。

- 2026-12-26 **提权实机一条龙（冷启动，管理员 ok-sp `.venv` `python -m ok run_task OneDragonTask -c config:config`，
  11:31:42–11:41:21）**：启动器（版本目录 1.2.8.2416）点「开始游戏」→ 客户端窗口 → 标题页唤醒 +
  CLICKTOSTART (961,763) → 小月卡领取 27 天并关闭 → 11:34:03 主世界；一条龙：商城月度 2026-12 已购跳过 →
  待办城中漫游领取 1 项 → 邮箱领取全部（无确认/浮层，默认口径）→ 城市地产余额
  (108358,112000)→(121115,112000)（+12757=预览，冷却 299s）→ 增强历练（场景精力 240/240，清空体力规划 8 场，
  `结算直接再来一次=true`）：第 1 轮自动战斗（音频/视觉黄光化解多次）→ 回主世界 → 新横向转镜头
  `turn_camera_horizontal`（Win32 `mouse_event` 相对位移 + 半窗宽拆段 + 每段光标归中）实机首次生效——
  沙漏徽记转出并逼近，识别「领取奖励」交互提示（转向 31 步、行走 17 步、耗时 39.7s）→ F 弹窗精力 240/240、
  选项 [(1,30),(2,60)]、蓝底占比 [0.924, 0.003] 选中 x1 → 点「领取奖励」→「历练成功」+「消耗：30」回执
  核验通过 → 点「再来一次」续战第 2 场（该分支首次实机验证通过）。
  第 2 轮通关回主世界（11:40:22）后转镜头再卡屏幕左缘：初始扫描 dx=1800 找到徽记 (704,200)，
  随后 dx=-511/-1800 将徽记推到左缘并在 (272,442)/(268,452) 连续 12 步不动；第 1 次恢复（后退 2 步 S）后
  徽记一度转回中部（456→754→848→886）并 W 走近 12→4m，随后又停在 (878,180)/(886,180)；第 2 次恢复后
  再次被推到左缘 (268,452)，2 次恢复额度耗尽，11:41:19 `training_claim_prompt_not_found` 如实失败取证
  （未发领奖输入、`daily-pending.json` 无残留，客户端留在主世界）；剩余 6 场未打，侦探行令与收尾未执行。
  **待查**：为何同一 `mouse_event` 分段归中方案第 1 轮能转出、第 2 轮同向大位移停在屏幕左缘（相机限位 /
  归中 `SetCursorPos` 被游戏当作反向位移 / 徽记是否为屏幕边缘指示而非世界坐标）；修复后仍需整链复测
  （后续 6 场、侦探行令、收尾）。另记：本轮运行期间同机另一会话正在 ok-sp 工程并发改 `tasks/`、跑离线单测
  （未发实机输入，但共用 `logs/ok-script.log` 导致日志交错）；实机运行前确认无其它会话占用前台/写入工程。

- 2026-12-26 **复盘：第 2 轮领奖定位失败根因与 ok-sp 修复**：高沙漏贴近后书页徽记升到画面上方/头顶、距离文字
  随之消失。旧逻辑把头顶后徽记从画面消失（state=none）当走丢、立刻后退 2 步；且徽记 y≈180 时
  err=-82px 略超旧横向容差 76.8px 仍触发转镜头，最终 2 次恢复额度耗尽。已改 ok-sp `tasks/training_claim.py`：
  徽记中心 ≤0.25 屏高判「到头顶」并把横向容差放宽到 ±0.08 屏宽（少转镜头）；头顶后徽记移出视锥继续前推最多
  3 步等「领取奖励」提示（不后退）；头顶且无距离读数连续前推 6 步仍无提示按受阻恢复（侧移+跳跃）。
  离线 `tests/test_training_claim.py` 39 项通过（新增 3 项：头顶放宽容差、头顶丢失继续前推、头顶前推上限触发恢复）；
  **实机复测待做**（12:26 尝试重跑时旧客户端已成无窗口僵尸被 AutoStartGameTask 拒绝、且前台被崩铁占用，
  已清理僵尸并恢复 `StaminaTask` 配置）。

- 2026-12-26 **活动签到入口加按键直达（F1）+ 回退点击**：使用者口径「白银之城主世界 F1 打开活动，可能能看到
  签到」并给出 1919×1079 截图（城中大事 → 十四日推演，08–14 共 7 格：12、13 待领取，14 明日可领）。ok-sp
  `tasks/signin.py` 新增配置 `Sign Entry Open Key`（默认空；仅接受 F1–F12 或单个字母/数字键，非法值在 attach
  前拒绝）：主世界按该键后先等签到页（标题 + 7 格状态文案）直接出现，直达则不再点击入口；未直达再回退现有
  入口点击（`Sign Entry Open Esc` → `Sign Entry Texts` → `Sign Entry Point`），都未命中按 `signin_entry_not_found`
  如实失败。`SIGNIN_CALIBRATED_DEFAULTS` 更新为 `Sign Entry Open Key=f1`（保留 12-24 的 ESC → 城中大事 作回退）。
  离线 `tests/test_signin.py` 35 项通过（新增 3 项：F1 直达 0 点击、F1 未直达回退点击、无回退入口如实失败）；
  `SignInTask.json` 本机配置仍是默认空入口 + 关闭，未改；**F1 是否直接落在十四日推演页签、12/13 多格同领
  实机待验**。

- 2026-12-27 **提权实机验收 ok-sp 默认禁用流程（活动签到 / 漫游足迹礼盒通过，阶段计划只取证）**：方式同 12-26
  （`ShellExecuteW runas` 静默提权 + 管理员 ok-sp headless `python -m ok run_task OneDragonTask -c config:config`，
  一条龙每次只勾目标实验步骤、其余默认步骤关掉，避免重复清体力），冷启动约 2 分钟进主世界。
  ① **活动签到**：F1 直达签到页 → 读 6「已领取」+1「待领取」→ 点第 14 格 → 弹新道具展示页（「点击空白处继续」）
  →「已获得」浮层（午间梦之谜 x1）→ 回签到页 7 格全「已领取」；复跑走「无可领 skip → 回主世界」。
  ② **漫游足迹礼盒**：待办领「登录游戏 +20」后足迹 20、20 档礼盒亮起 → 点礼盒 →「已获得」浮层（10/5/300）→
  该档变已领取、积分不变；复跑走「无可领 skip → 回主世界」。
  ③ 实机修掉的问题都在 ok-sp 仓库，**未改 game_auto 流程代码**：本机旧任务 json 的旧默认值盖住校准常量（页面明明是
  签到页却判不出）→ 校准常量并入默认配置 + 启动时重置旧默认值键；领取后的中间页没处理 → 抽成共用混入；
  F1 打开的是「上次选中的页签」、页签被标题栏遮住或在列表底部 → 左栏滚动找页签、入口回退前先回主世界；
  整窗 OCR 读不到偏暗的「100」档与衬线积分数字 → 档位格/积分区放大 OCR；积分与档位同名数字干扰「唯一命中」→
  按格子限定；二级页面回主世界每次干等 15s → ESC 菜单已开就提前按下一次。
  ④ **阶段计划只取证、流程未改**：ESC 菜单直达；可领取卡片顶部带 ✓、底部「领取」是上下镜像渲染（OCR 读成
  GPO/GOOG 之类）、页面上没有红点；平滑慢点后卡片由灰变蓝、无浮层，**疑似已领取但未核到账**。ok-sp 现有判据
  （「领取」OCR + 红点）与实机页面不符。
  ⑤ 收尾：两条待核验账本都是奖励已到账、只是流程没处理中间页而留下的，人工核对截图后删除；本轮拉起的客户端
  已用 `tools/kill_silver_palace_admin.py` 关闭。**实机未复测**：中间页抽成共用混入、加 ESC 菜单短路之后签到与
  漫游都没有再跑过一轮（ok-sp 全量离线单测通过）。
  **待办（未修）**：`services/stamina_configs/ok_sp.py` 适配器仍按旧英文键（`Run Mall Monthly` 等）读写
  `OneDragonTask.json`，而 ok-sp 已把该文件迁成中文键（ok-sp 读配置时中文键优先）——按代码走读，一条龙配置页的
  ok-sp 开关既不反映真实状态、拨动也不生效，且没有暴露「实验性日常项目 / 实验性活动项目」多选；未实机点页面验证。
  逐轮取证流水与 ok-sp 侧待办见其 `AGENTS.md`「2026-12-27」节与 `docs/validation.md`。

- 2026-12-27 **一条龙三次失败（#1065 14:38、#1072 14:55、#1074 15:31）复盘与 ok-sp 修复**：
  前两次死在回沙漏领奖（`training_claim_prompt_not_found`）：14:38 书页徽记模板 0.912 命中背景同类图标
  （正下方无白光/无距离），9m 外被判 overhead 继续走；14:55 真沙漏走到 6m 后 overhead 段恢复跳跃把角色
  甩到 8m 外、随后转镜头疑似失效耗尽对准。第三次死在待办后按 ESC 回主世界：20ms 短按第二次 ESC 被吞，
  失败截图仍是 ESC 主菜单，旧实现只按 2 次。ok-sp 已改（`tasks/training_claim.py` / `tasks/daily.py`）：
  ① 书页徽记模板命中必须在正下方找到沙漏白光（实测 6m 5280px / 8m 6993px / 3m 25000px，越近越大）才采信，
  无白光忽略；徽记出视锥用白光框 `source=glow` 继续对准/逼近；overhead 只放宽容差、接近看白光面积增长；
  overhead 恢复不跳跃；走路中提示+徽记+白光全消失 → 反向转半圈（18 步、最多 2 次）转身找回；
  ② ESC 最多 4 次、每次按住 70ms、按前确保前台，失败文案「连续 4 次 ESC 后仍停留在 ESC 菜单（主世界 HUD 未命中）」。
  ok-sp 离线 44+23 项与全量 1649 项通过；**未实机复跑**。game_auto 侧未改流程代码。

- 2026-12-28 **历练会话三次中止核对与 ok-sp 二次修复（代码与离线回放完成，实机复跑待做）**：
  用户反馈「12:12 / 13:22 / 14:25 三次 TaskDisabledException 整圈没识别到书页徽记」。核对 GameAuto 日志、
  `flow_failures` 与 ok-sp 日志/截图：**当天白银之城只有 13:22:11（#1102，第 3 轮）与 14:25:36（#1107，第 1 轮）
  两次失败**，12:12 是异环 ok-nte 报错（白银之城当天 13:12 才首次启动）。报错末尾 `7/10 02:03` / `8/10 01:24`
  是 `_dungeon_progress` 旧缓存（分别停在 32s / 47s 前），两张失败原图 `H/Alt/Tab` 均在主城精确坐标命中
  0.87~0.998 且带 `召唤马匹 V` 与任务追踪 `308m / 318m`，**画面确实已回主城**，不是没通关被误判回城。
  同日另一会话先改了 `tasks/training_claim.py`（`glow_far` 加书页模板锚点 + 追踪阶段一致性校验 +
  `acquire_invalid` 清 `acquired`）；评审回放发现：① 14:25 被假 `glow_far`（2414px 地面受光白条，无锚点）
  劫持已防住（终帧 `(687,419)` 下方 `18m` 书页偏离 `glow=3009px` 中线 +251px 也会被拒）；② 13:22 终帧
  `(1048,458)`（模板 0.958，正下方 OCR `17m` @ (1042,492,47,20)）下方 10px 有 `92x47 / 1565px / 宽高比 1.96`
  亮斑，只差面积 93px（下限 1658px）和宽度 4px（下限 96px）被旧 `_claim_glow_blobs` 硬下限漏掉，原修复 0 改善；
  ③ 原修复 `acquire_invalid` 一票否决独立白光、清 `acquired` 时清零 `scan_turns/degrade_mode/degrade_turns`
  有循环重置死循环风险。
  **本次在 ok-sp 修正**（`tasks/training_claim.py` / `training_flow.py` / `one_dragon.py`）：
  ① `_find_claim_glow_for_marker` 在模板分 ≥0.85 + 下方 OCR 读到 `Nm` + 白光上沿距文字底边 0~1.5% 屏高内时，
  放宽白光面积/宽度下限至 ~1204px / ~81px（长宽比与横向中线一致性不变）；
  ② 追踪阶段模板未过时优先看独立白光 `source=glow`（加 `CLAIM_GLOW_MAX_ASPECT=3.0` 上限挡地面长条），
  仅无 template 且无独立白光时才报 `acquire_invalid=True`；
  ③ 清 `acquired` 改为连续 2 帧确认、最多 3 次（`CLAIM_MAX_ACQUIRE_RESETS`），不清 `scan_turns/degrade_mode/degrade_turns`，
  底部 `none` 分支在降级模式下继续推进 `degrade_turns` 保证有界退出，并同步清 `last_diag`；
  ④ `glow_far` 锚点横向容差由 ±18% 收窄到 ±12%，两帧确认同时校验锚点位置一致（≤2% 屏宽/高）；
  ⑤ 判 `_is_main_world()` 回城时补调 `_update_dungeon_progress()`，日志与失败文案统一写「最后读到的副本进度」。
  **验证**：真实组件端到端回放（真 `FeatureSet` + 真 `onnxocr`）13:22 原图 `acquire=True` 采信
  `template / dist=17m / area=1565px`、14:25 原图仍拒绝；单测改用真实 OCR 框坐标并补完整 `_locate_claim_prompt`
  多帧闭环用例；`test_training_claim` 68 项、`test_one_dragon` 29 项、全量 `unittest discover` 1708 项 OK，
  `check_hygiene`（含 `--history`）与改动文件 `ruff check` 通过。误留 `tasks/`、`tests/` 的两个 `.bak` 已移入
  ok-sp `.temp/backup_20261228/`。game_auto 侧未改代码；**修复后的白银之城一条龙尚未提权实机复跑**。

- 2026-12-28 **历练配置源统一到 `StaminaTask.json` + 本机领奖倍率改「自动 (优先双倍)」**：用户问「oksp 似乎
  不会使用双倍领奖，效率太低」。核对：ok-sp 历练配置在 `<runtime_root>/configs/StaminaTask.json` 中文键
  （ok-sp GUI「历练清体力」卡片写这份，`tasks/ui_config.py::stamina_config_to_runtime` 转运行时键；一条龙
  `merged_task_config` 里 host.config=OneDragonTask.json 优先），本机 `"领奖倍率": "单倍 (30精力)"`、
  OneDragonTask.json 无旧英文训练键 → 实际一直单倍（240 精力清空要 8 场 x30，日志 21:50 Config:init 同值）。
  GameAuto `OkSpConfigAdapter` 原先仍把 9 个历练字段写 OneDragonTask.json 旧英文键，与 ok-sp GUI 成两个配置源。
  改：① 本机 `StaminaTask.json`「领奖倍率」单倍 → `自动 (优先双倍)`（240 精力 4 场 x60，剩 30 自动落回单倍；
  备份 `data/backups/oksp/StaminaTask.json.bak_20261228_multiplier`）；② `services/stamina_configs/ok_sp.py`
  历练字段统一读写 `StaminaTask.json` 中文键（分类选项加「培养目标」、副本按分类读写 `<分类>副本`、倍率接口
  仍 single/double/auto 落盘转中文、新增「清空体力」），`Training Difficulty` 仍落 OneDragonTask.json；
  写入成功后清理 OneDragonTask.json 残留旧英文训练键（对齐 ok-sp `_migrate_stamina_json` 名单，先备份，
  不动步骤开关/难度/其余键）；③ 回归 `suite_onedragon_config_page_20261221.py`（112 项）等 ALL PASS、ruff 过。
  **未实机验证**：x2 分支（`docs/validation.md` 仍列待验）需下次一条龙清体力盯日志出现「改点目标档位 x2」→
  「已改选目标档位 x2（消耗 x60）并复核」→ 结算「消耗：60」，失败必须报红不点领取；GameAuto GUI 需重启加载新适配器。

- 2027-01-01 **活动提醒接入**（`services/game_activities.py::fetch_silver_palace`）：
  数据源为乐元素官网 CMS `https://silverpalace.leyuansu.com/server/index.php`（免登录，
  GET `/home/news_list?lang=zh-cn&type=events&page=&size=` 取「活动」页签列表 →
  GET `/home/news_detail?id=` 取 HTML 正文，`_strip_html` 后正则提取时间区间）。实测活动
  tab 9 条，45 天窗内可提取 6 条：`「短途旅行指南」活动说明` 12/31 04:00~01/14 03:59、
  `「她心、炉芯」限时独白开场` 与 `「蝼蚁的复仇」限时剧目开场`（正文「服务器开放后 ~
  2027年1月4日 11:59:59」→ 起点空）、`「拾星入夜」活动说明` 01/25 05:59、`特惠礼包上新一览`
  01/25 05:59（归噪音，默认不显示）、`「侦探行令」说明` 02/17 03:59；`版本日历` 只有两张
  海报图不做 OCR；2026-01-09 的旧测试活动按 `publish_date` 45 天窗过滤（否则无年份
  「1月13日 10:00~1月18日 10:00」会被 `_PAIR_CN` 落到今年而误报）。
  `_PAIR_OPEN_END` 增补「版本开启/服务器开放后」起点为空（**不吞「开服后」**：带前置日期的
  「2026年11月26日 开服后 - …」由 `_PAIR_SLASH` 处理，同时匹配会多出一条空起点重复条目）；
  `_NOISE_TITLE_RE` 扩 `礼包.*上[架新]`；`SOURCE_LABELS` 加 `silver_palace_official` →
  「白银之城官网」，`all_labels` / tasks 纳入「白银之城」；`ActivitiesView.qml` 的
  `knownGameOrder`、来源标签与搜索别名（白银之城/白银/silver palace/sp/ok-sp）同步。
  回归 `tests/suite_game_activities_20261205.py [1g]` 与 `suite_activities_risk_cooldown_20261224.py`；
  未实机点 GUI，需重启 GUI 或在活动提醒页点刷新后生效。
- **每日进度分步明细与历练未清完提示（2027-01-01）**：
  `ok-sp` `OneDragonTask.run()` 通过 `_record_daily_item` 向 `self.info["DailyItems"]` 写入启用步骤（`商城月度采购` / `待办事项` / `邮箱领取` / `城市地产收益` / `同谋赠礼` / `历练清体力` / `侦探行令` 及各可选步骤；`stamina_incomplete=True` 记 `pending` + `current=rem`；步骤抛错记 `failed` 并保留前置已完成明细）；`task_batch_runner._persist_task_outcome` 在存在 `pending` / `failed` 子项时把 `script_ok-sp` 文案改为 `已收工（N 项未完成：…）` 避免伪满。同步接入 `services/ok_sp_daily_parser.py` + `silver_palace.py:merge_daily_log` + `daily_checker.py` 离线回填，旧日仅含 `script_ok-sp` 的记录与独立启动 `ok-sp` 的日志均按 4:00 换日窗解析补全。

## 历史复盘

（本篇暂无历史复盘，以上为全部现行口径。）

> AI生成
