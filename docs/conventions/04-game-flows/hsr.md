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

### 版本七日签到 HSR_VERSION_SIGNIN（2026-12-24 新增，action=`hsr_version_signin`）

- 崩铁每个版本更新后，主世界按 `F1` 打开「旅情事记 / 活动札记」→ 左栏「巡星之礼」有累计签到七天送十连活动（行1 第1~3天 `1+1+3`，行2 第4~6天 `1+1+3` 共 10 张星轨专票，第 7 天为当期奖励）。
- 调度走 `version_cycle:HSR_VERSION_SIGNIN`（`app_key="HonkaiStarRail"`，`open_delay_days=6`：开服当天算第 1 天，+6 个自然日起放行，如 4.8 于 12-23 开服 → 12-29 起领），与 `HSR_VERSION_SHOP` 各自独立标记。
- 实现在 `runtime/hsr_version_signin.py`：进入前先排除/关闭「获得物品 / 点击空白处关闭」等窄口径浮层；非主世界（`崩铁-主界面.png` 未命中）且非活动页时第 2 次起先按 `ESC` 清一层再按 `F1`；判据 `_is_event_page` / `_is_signin_page` 已登记 `tests/suite_page_judgement_policy.py`；逐张点击右侧卡片区「领取 / 可领取」，每次领后走落定状态机（关晚到浮层并等按钮计数变化稳定）。
- **只有无「领取」、无「待签到」且「已领取」≥7 才返回成功并写版本标记**；仍有「待签到」、未领满或失败时不关闭旅情事记（保留取证现场），下次批次自动继续领。关闭时优先点右上「×」（OCR 未识时回退 `1919x1079` 实测亮像素质心 `(0.970, 0.061)`），兜底 `ESC`。
- **入口缺失分支（2026-12-29 实锤）**：玩家手动领满七天后，崩铁把「巡星之礼」整张卡从「活动札记」左栏摘掉——整列上移一格，`开拓任务` 顶到原「巡星之礼」的 `(106,251)`（12-29 08:38 / 11:32 两帧，`flow_failures` #1109/#1115；左栏其余 7 条 OCR conf 0.98~1.00，既不是漏识也不是滚动，活动当时还剩 37 天没有到期）。旧逻辑在此永远找不到入口，于是每天空跑一条 ❌ 且不写标记。现在 `claim_version_signin` 切页签前先走 `_signin_entry_absent` + `_confirm_signin_entry_absent`：**连续 2 帧**满足「旅情事记本体（`_classify_frame`=="event"）+ 左栏标题带以下 ≥3 条活动名 + 左栏与右侧内容区都没有「巡星之礼」+ 卡片区没有任何状态按钮」时判「已领满下架 / 活动已结束」，取证一张（`capture_shop_evidence(stage="入口缺失")`）→ 关页面 → 返回成功让门控写版本标记，不再每天报错。帧太薄（左栏读不出 3 条）或卡片区还有状态按钮时**不**走这条，仍按原样诚实失败——防 OCR 抽风被当成完成。回归见 `tests/suite_hsr_version_signin_20261224.py` [11]（12-29 实帧快照 `EVENT_AFTER_SIGNIN_GONE` + 端到端 + 反例）。
- 参考图：`data/artifacts/ref_hsr_main_20261224.png`、`data/artifacts/ref_hsr_version_signin_20261224.png`；回归：`tests/suite_hsr_version_signin_20261224.py`（已登记 CI）。**未实机验证**（`已领取` 卡片实际 OCR 形态与「获得物品」浮层待首跑确认）。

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
