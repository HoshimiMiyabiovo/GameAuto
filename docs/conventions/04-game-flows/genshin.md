# 原神 — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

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

### 原神重跑只领委托/派遣，领完直接收工（2026-12-18 用户定案）

- **口径（原话）**：「以后如果原神第一遍失败，重跑领完委托/派遣不管失败与否直接杀。
  狗粮一天不能捡两次，第二遍纯白跑。」
- **为什么**：BetterGI 一条龙里「狗粮」是**每天一次**的采集，重跑时它照样带着跑，
  时间全花在捡不回来的东西上；第一遍失败后重跑真正有价值的只剩「领取每日委托奖励」
  和「探索派遣」这两件**可幂等领取**的事。
- **判据（`task_batch_runner._is_genshin_second_pass`）**：这次是不是「当天第二遍」。
  两个来源任一成立即算：① 统一重试显式传 `retry_pass=True`；②
  `_has_script_run_today()` 在当日进度表里看到该游戏已有 `script_` 行（GUI「只重跑
  未完成」、定时补跑、手动再点一次都靠这条兜住）。只读当日表，读不到/异常一律
  按"第一遍"处理。
- **只有"本次运行"的新行才算数**（关键防线）：`BetterGILogMonitor.start()` 会先
  回放当天的历史日志（`_initialize_from_existing_logs` 从 offset 0 读），第一遍的
  「已领到」就在里面。若拿日级标记当收工判据，重试一开跑就"两项都已领到"被秒杀，
  一个动作都不会做。所以 `_process_line(line, live=...)` 多一个 live 参数：
  watch 循环读的新行 `live=True`，回放一律 False，只有 live 行才置
  `run_commission_settled` / `run_expedition_settled`（`run_claims_settled` 是收工
  判据）；日级 `claims_settled` 仍记全部行，供摘要与 `_apply_bettergi_verdict` 用。
- **执行（两层）**：`_run_single_task` 判定后把 `retry_short_circuit` 一路传到
  `_run_monitored_stage`，给 `BetterGILogMonitor` 置 `retry_short_circuit=True`；
  `_monitor_game` 每轮调 `poll_retry_claims_done()`，一旦 `run_claims_settled`（本次运行内
  委托奖励与探索派遣**都有结论**：完成行，或 BetterGI 那句「未完成或者已领取 / 未探索完成或
  已领取」跳过行）就立刻杀游戏+脚本进程，`end_reason="genshin_retry_claims_done"`。
- **成败仍由日志说了算**：这个出口只决定"什么时候收工"，`_apply_bettergi_verdict`
  事后照旧双向判定——两项都拿到 → 判成功（不会再触发更多重跑）；有跳过项 → 如实
  判失败并写明原因（**不**为它跑第三遍：狗粮那边的收益已经没了，第三遍同样是白跑）。
- **收工出口不落失败取证**：这是按计划提前结束，不是事故现场，所以只打
  `[原神] 重跑只认委托/派遣：…立即结束` 日志，不写 `flow_failures` 截图
  （与 `bettergi_stall` 那个"提前强杀"出口刻意区分开）。
- **已知取舍**：若第一遍压根没跑到狗粮（例如启动就失败），第二遍也不会再捡狗粮——
  按用户口径接受这个损失，不要"聪明"地判断第一遍是否捡过。
- 回归：`tests/suite_genshin_retry_short_20261218.py`（`claims_settled` 四态 /
  `poll_retry_claims_done` 门控与文案 / 监控层接线与"先杀后返回"顺序 /
  `_settle_task_result` 文案映射 / 第二遍判定 / 当日表读取五种情形 / 批次透传锚点 /
  `_run_monitored_stage` 行为级打开标志）。

> ⚠ 本改动**未跑回归**（2026-12-18 会话：命令沙箱 `WORKSPACE_COMMAND_START_FAILED
> stage=workspace_access`、Python Cell `PYTHON_PREPARATION_FAILED stage=scratch_access`，
> 起不了解释器），只经逐行回读核对。下次有执行环境先跑
> `python tests/suite_genshin_retry_short_20261218.py` 与
> `tests/suite_bettergi_stall_kill_20261203.py`、`tests/suite_genshin_verdict_20261024.py`。

## 历史复盘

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
