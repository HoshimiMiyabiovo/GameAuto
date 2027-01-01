# 历史复盘归档 · genshin

> 由 [`docs/conventions/04-game-flows/genshin.md`](../../conventions/04-game-flows/genshin.md) 的「历史复盘」节原文迁出，正文只保留现行口径。

（本篇暂无历史复盘，以上为全部现行口径。）

### 自研外部解帧与 FufuLauncher.UnlockerIsland 集成（2026-12-23，默认关闭）

- **默认模式 `mode="external"`（`runtime/genshin_fps_unlocker.py` + `tools/genshin_fps_stub/fps_stub.cpp`）**：
  自研 `WH_GETMESSAGE` Stub DLL + 共享内存实现，参考 MIT 项目 `34736384/genshin-fps-unlock`
  ——**零联网、无鉴权、无 Zydis Hook、无阻塞弹窗**。
  - 编译脚本 `tools/genshin_fps_stub/build.bat`（支持 `x86_64-w64-mingw32-g++` / `g++` / MSVC `cl`）
    产物为 `tools/genshin_fps_stub/GameAutoFpsStub.dll`，只导出 `WndProc`，仅依赖
    `kernel32` / `user32`（运行时动态解析 `ntdll!LdrAddRefDll` 自固定）。
  - 宿主创建命名共享内存 `Local\GameAutoGenshinFpsStub_v1`（48 字节 IPC 头），对
    `UnityWndClass` 线程安装 `WH_GETMESSAGE` 钩子并发送 `WM_NULL` 唤醒加载，看到
    `STATUS_READY` 后立刻 `UnhookWindowsHookEx`（`finally` 保证必摘钩子）。
  - Stub 在游戏进程内扫描 `il2cpp` 节特征码 `B9 3C 00 00 00 E8` → 沿 `E8`/`E9` 链追踪
    → 校验终点为 `89 0d <disp32> c3` 且落点页可写，每 62ms 写目标帧率并递增 `Heartbeat`
    （支持 `power_save` 失焦降帧至 10 FPS）。
  - `DllMain` 仅在 `YuanShen.exe` / `GenshinImpact.exe` 内启动线程，Python 宿主
    `LoadLibraryW` 取 `WndProc` 不会误触发。
- **离线内联模式 `mode="island_lite"`（`tools/genshin_island_lite/`）**：
  参考 `FufuLauncher.UnlockerIsland` 的 7.3 挂钩方案与随目录源码编译的 `MinHook v1.3.4`
  （BSD-2-Clause），编译产物为 `GameAutoIslandLite.dll`——**零联网、零 UID/封禁鉴权、
  无 `TerminateProcess` 强退、无弹窗与 `heartbeat.log`**。
  - 仅挂载 3 个钩子：`ChangeFOV`（解帧 + 可选 `SetSyncCount(0)` 关垂直同步）、
    `GetFrameCount`（防弹窗钳制回 `60 / 45 / 30`）、`OpenTeam`（移除队伍打开加载条：
    仅在 `state == 1`、`PageTransition == 0`、`PageState == 3` 时临时将 `LoadingDuration`
    置 0，返回时经 RAII 还原）。
  - 强校验原神 7.3 CN/OS PE 指纹（`SizeOfImage` + `TimeDateStamp`）与
    `RtlLookupFunctionEntry` 边界；大版本更新后自动安全跳过挂钩。
  - 支持同目录 `config.ini` 热重载（mtime 轮询或游戏聚焦按 `HOME`）。
- **可选模式 `mode="fufu_plugin"`（`runtime/genshin_unlocker.py`）**：复用本机已安装的
  芙芙启动器 `FufuLauncher.UnlockerIsland.dll`（闭源、原仓库已不可访问、AGPL-3.0，
  **不随仓库分发**；留在原目录避免破坏同目录 `uids.json` / `heartbeat.log`），同步
  `config.ini` 的 5 个段：`FpsUnlock` / `TargetFps` / `PreventDetectionPopup` /
  `DisableCharFade` / `RemoveTeamAnim`（仅改目标 5 段，其余配置与换行符原样保留，首次修改前
  备份至 `data/cache/config_backups/`），以挂起注入方式启动 `YuanShen.exe`。
- **配置与界面**：`app_config.genshin_unlocker`（默认 `enabled=false`、`mode="external"`）；
  脚本管理页 `ToolManagerView.qml` 提供模式切换、目标帧率、后台降帧、实时写入状态与
  启动/附加/停止按钮；`fufu_plugin` 模式下显示 DLL 路径与反虚化/移除队伍加载条开关。
- **接线点**：`foreground_flow_runner.run_flow`（启动 `YuanShen.exe` 前）与
  `automation_controller.execute_task`（原神未配 `prelaunch_flow` 且启用时，拉 BetterGI 前
  预启动或附加）。失败一律回退普通启动，不阻断日常。
- 回归：`tests/suite_genshin_unlocker_20261223.py`（含合成 PE64 校验与本机 `YuanShen.exe`
  只读特征扫描）。

> AI生成
