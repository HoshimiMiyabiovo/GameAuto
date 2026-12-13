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

## 历史复盘

（本篇暂无历史复盘，以上为全部现行口径。）

> AI生成
