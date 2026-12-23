# 原神自研解帧 Stub DLL（`WH_GETMESSAGE` + 共享内存）

原理参考 MIT 开源项目 `34736384/genshin-fps-unlock`（`UnlockerStub/dllmain.cpp`），
去除了 Zydis 手机端 UI Hook 与阻塞弹窗；零联网、零鉴权、零第三方闭源依赖。

## 文件说明

- `fps_stub.cpp`：C++17 源码（仅依赖 `kernel32`、`user32`，运行时动态解析 `ntdll!LdrAddRefDll`）。
- `build.bat`：自动探测 `x86_64-w64-mingw32-g++`、`g++` 或 MSVC `cl` 并编译输出 `GameAutoFpsStub.dll`。

## 共享内存契约

命名：`Local\GameAutoGenshinFpsStub_v1`（48 字节，`alignas(8)`）：

| 偏移 | 类型 | 字段 | 说明 |
|---:|---|---|---|
| 0 | `int32` | `Status` | `0=None`, `1=Error`, `2=Ready`, `3=Exited` |
| 4 | `int32` | `ErrorCode` | `0=OK`, `1..6` 见源码 `IPCError` |
| 8 | `int32` | `TargetFps` | 宿主写入的目标帧率（钳位 `[10, 1000]`） |
| 12 | `uint8` | `PowerSave` | `1` = 失焦时降帧至 10 FPS |
| 13 | `uint8` | `StopFlag` | `1` = 通知 DLL 线程退出 |
| 16 | `uint32` | `Heartbeat` | Stub 每写一次帧率自增 |
| 20 | `int32` | `AppliedFps` | 实际写入的目标帧率 |
| 24 | `uint32` | `GamePid` | 目标游戏 PID |
| 32 | `uint64` | `FpsVarAddr` | 解析到的 `targetFrameRate` 运行时地址 |
| 40 | `uint64` | `FpsVarRva` | 相对 `YuanShen.exe` 基址的 RVA |

## 编译

```bat
build.bat
```
