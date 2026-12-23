# 原神离线内联增强 DLL（`GameAutoIslandLite.dll`）

参考 `FufuLauncher.UnlockerIsland`（AGPL-3.0）的 7.3 挂钩方案与 `MinHook v1.3.4`（BSD-2-Clause，源码位于 `minhook/`）构建的纯离线精简版 DLL：

- **零联网**：不链接 `wininet` / `Crypt32`，无 `fufu.skin/Unlock.json` 与 `dialog.json` 请求。
- **零鉴权**：不读取 `uids.json`、不做封禁检查、不会调用 `TerminateProcess` 强退游戏。
- **零遥测**：不枚举非系统 DLL、不写 `heartbeat.log`。
- **仅保留 3 个钩子**：
  1. `ChangeFOV`：调用 `SetSyncCount(0)`（可选关垂直同步）与 `SetFrameCount(TargetFps)`（可选解帧）
  2. `GetFrameCount`：可选防弹窗钳制（将返回值钳制到 `60 / 45 / 30`）
  3. `OpenTeam`：可选移除队伍打开加载条（仅在 `state == 1`、`PageTransition == 0`、`PageState == 3` 时临时将 `LoadingDuration` 置 `0`，返回时经 RAII 还原）
- **配置热重载**：轮询同目录 `config.ini` 修改时间，或游戏聚焦时按 `ToggleKey`（默认 `HOME` / `36`）重载。
- **版本安全门控**：强校验原神 7.3 CN/OS 的 `SizeOfImage` + `TimeDateStamp` + 字节特征 + x64 unwind 边界（`RtlLookupFunctionEntry`）；大版本更新后自动跳过挂钩，不盲写内存。

## 编译

```bat
build.bat
```

产物为同目录 `GameAutoIslandLite.dll`（导出 `GameAutoIslandLiteVersion`）。
