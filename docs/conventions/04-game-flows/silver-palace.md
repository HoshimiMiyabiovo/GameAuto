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

## 历史复盘

（本篇暂无历史复盘，以上为全部现行口径。）

> AI生成
