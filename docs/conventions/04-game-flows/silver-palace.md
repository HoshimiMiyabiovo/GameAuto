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

## 历史复盘

（本篇暂无历史复盘，以上为全部现行口径。）

> AI生成
