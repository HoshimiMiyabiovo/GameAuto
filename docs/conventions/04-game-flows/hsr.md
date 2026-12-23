# 崩坏：星穹铁道 — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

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

### 崩铁日报解析：三月七日志目录自愈（2026-12-22）

- **三月七 12-19 升级 v2026.12.16 后把设置/账号/记录搬进 `userdata/`**，日志目录随之
  从 `<根>/logs` 迁到 `<根>/userdata/logs`（旧的 `logs/` 目录整个消失）。三月七还会
  自更新换版本目录（`<根>` 名带版本号），任何写死的绝对路径下次升级即失效。
- **事故**：12-22 崩铁被判「游戏进程已退出，但脚本本次没有产出报告」——实际当天日常
  全部跑完（三月七 run json 里 redemption/activity/power/reward/daily 五项全 success，
  12:11:45~12:17:30）。原因是 `app_config` 缓存的 `starrail_daily_log_monitor.log_dir`
  指向已不存在的旧目录 → 日报解析器 `find_today_starrail_log()` 返回 None → 监控按
  「没交作业」收口，把已完成的任务判成失败。
- **修法（三处同改，缺一不可）**：
  1. 新增 `services/march7th_paths.py`：按「安装根 + 目录约定」实时解析，
     `<根>/userdata/logs` 优先、`<根>/logs` 兜底；安装根取环境变量
     `GAMEAUTO_MARCH7TH_ROOT` 或 app_config 里 March7th 启动器路径的父目录。
  2. `services/starrail_daily_parser.py` 的 `_starrail_log_dir()` 改为**缓存优先、
     失效即自愈**：配置的目录还在就用它，不在就实时重新定位。
  3. `settings/discovery.py` 的 `MONITOR_CONFIG_KEYS` 纳入 `starrail_daily_log_monitor`，
     让路径发现能自动修它的 `log_dir`（此前该键不在表里 → 发现层从不碰它）；档案侧
     补 `file_pattern: "20??-??-??.log"`，避免发现层按名搜索时命中三月七自带的
     `3rdparty/Auto_Simulated_Universe/logs`（游戏本体日志，不是脚本日志）。
- `runtime/external_handoff.py` 的 `resolve_march7th_root()` 改为薄转发到
  `services/march7th_paths.py`，三月七路径解析全库只有一份实现。
- 回归 `tests/suite_hsr_stale_logdir_20261222.py`（18 项）。

## 历史复盘

（本篇暂无历史复盘，以上为全部现行口径。）

> AI生成
