# 因缘精灵（Nexus Anima） — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出；本篇 2026-12-21 补齐（此前只
> 在 `08-game-config.md` 的 ok-hna 一节里有实现口径，04 篇缺条目）。

## 现行口径

- 档案：`games/nexus_anima.py`（`game_key=nexus_anima`、`app_key=NexusAnima`、
  `order=8`、`disk_root_up_levels=2`、别名「崩坏：因缘精灵 / Nexus Anima」）。
  HoYoPlay 系，exe 在 `<安装根>/games/NexusAnima Game/` 下。
- **脚本是 ok-hna，不是裸启动**（2026-11-25 接入启动配置，2026-11-28 接入 ok-hna）。
  走 `module_mode` 常驻 headless runner 驱动 ok-hna 的 `DailyActivityTask`
  （启动→登录→主世界→日常活跃→消耗精力作战→福利领取），按 runner 的 task 结果判定。
  `module_mode` 默认 `enabled=false`，本机在 `app_config.apps.NexusAnima.module_mode`
  启用并填机器路径（`runtime_root` / `python_exe`，不入库）。
- **为什么不能裸启动**：旧链路裸拉起游戏后只能等游戏退出，没有脚本完成信号，必然
  熬到 30 分钟监控超时再把游戏杀掉（11-28 #537 实锤，还打断了 ok-hna 正在盯的
  同一窗口）。
- **两层启动器（2026-12-03 实机取证）**：安装根的 `launcher.exe` 只是引导壳，起来
  0.2s 自己退出；真正带窗口的是版本目录下的 `HYP.exe`（标题「崩坏：因缘精灵」）。
  12-03 11:14 走启动器链路时 ok-hna 等的是 `launcher.exe`，等满 120s 判超时、整轮
  2 分 5 秒白跑（失败记录 #633）；ok-hna 侧已改成等 `HYP.exe`（exe 路径前缀 + 窗口
  标题正则消歧同名启动器）。**GameAuto 侧不要再按 `launcher.exe` 认窗口。**
- **启动方式（2026-12-02 起，与 ok-nte 同形态）**：`app_config` 里
  `script_starts_game: true` 时 GameAuto 不预启动游戏，由 ok-hna 的
  `AutoStartGameTask`/`LauncherTask` 经官方启动器拉起并进主世界；启动阶段交互保持
  PostMessage、进入游戏后才切 Pynput（无窗口冷启动时 Pynput 会卡在框架取首帧）。
  未配该开关时仍走旧的「直启游戏本体」链路。runner 启动前只在游戏已运行时接管。
- **不会等到死**：`module_mode.timeout=2400s` 是 controller 硬上限；runner 侧同值任务
  超时会先报；任务期间 `ok-hna/logs/ok-script.log` 720s 无新增 → 熔断停任务
  （`LauncherTask` 最长 600s 静默等待，720s 留余量）。
- **权限与前台**：游戏是管理员进程、游戏内 UI 只吃 Pynput 真实输入，所以 GameAuto 与
  runner 必须同权限（管理员）运行，任务期间游戏保持前台、不抢鼠标键盘。
  `module_mode.require_admin` 会在起 runner 前检查，非管理员直接失败并提示，不会假成功。
  别同时开 ok-hna GUI 和 GameAuto module runner（同一游戏窗口/配置）。
- **判定口径**：NexusAnima 没有 `daily_parser`，批次结论以 runner task 结果为准
  （`task_batch_runner` 对 module_mode 跳过脚本日志复核）。日报逐项明细自 2026-12-06
  起生效：`DailyActivityTask.run()` 把精力作战/每日目标/今日活跃/里程碑/帮会助力/邮件
  写进 `task.info['DailyItems']`，经 `ModuleTaskResult.info` →
  `automation_controller.last_module_task_info` → 逐条 `record_task` 落 `daily_progress`
  （task_key=中文环节名，current/total 进 extra_json）；failed/skipped 不覆盖当天已有
  success/already，success 覆盖一切。
- **没有独立 flow_configs 流程键**：因缘精灵目前只有 `module_mode` 这一条链，
  flow 清单里没有它的 KEY（对比：蓝原有 `AZUR_MONTHLY`、异环有 `NTE_MONTHLY`）。
  要加启动器点击流程再说，别先塞一条猜出来的点击链。
- **路径向导入口（2026-12-12）**：ok-hna 没有打包 exe，路径是「工程根 + python.exe」
  两个值，进不了 `ScriptToolSpec`；由档案 `module_script=ModuleScriptSpec(label="ok-hna")`
  声明，向导自动生成 `module_mode.runtime_root` / `python_exe` 两行。填路径**不会**
  自动把 `enabled` 打开。
- **磁盘统计别上溯过头**：安装根的父目录 `<ProgramFiles>\Game` 是公共父目录
  （星布谷地也在这里），`disk_root_up_levels=2` 已按「exe 上溯 2 层到安装根」定，
  统计时不要再往上走。

## 回归与日志

| 用途 | 位置 |
|---|---|
| 模块链路回归 | `tests/suite_okhna_module_20261128.py`、`tests/suite_okhna_daily_items_20261206.py` |
| runner 日志 | `data/logs/okhna_module_runner.log` + `ok-hna/logs/ok-script.log` |
| 失败截图 | ok-hna 工程内 `screenshots/` |

## 历史复盘

- **2026-12-03 #633**：官方启动器两层进程误判（等 `launcher.exe` 而不是 `HYP.exe`），
  等满 120s 判超时、整轮 2 分 5 秒白跑，且把同批后续任务连带拖住。
- **2026-11-28 #537**：裸启动游戏无完成信号 → 30 分钟监控超时杀进程，顺带打断
  ok-hna 正在跑的任务。这是 module_mode 成为唯一链路的直接原因。

> AI生成
