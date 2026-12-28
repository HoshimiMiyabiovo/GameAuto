# 日志、心跳与任务护栏

> 从 [../06-robustness.md](../06-robustness.md) 按主题拆出（原文搬移，未改语义；标题统一为二级以便归入本篇）。

## 脚本报错日志监控（ok- 系 pyappify 脚本）(重要)

- **pyappify 壳脚本有两套日志目录，监控必须指对**：
  - 外壳日志：`<app>/logs/app.*`（只有启动阶段内容，**python 子进程报错不在这里**）
  - python 子进程日志：`<app>/data/apps/<name>/working/logs/ok-script.log`（**常驻主日志，无日期后缀**，报错都在这里）
- watcher 生效需**三个条件同时满足**（2026-10-15 终末地实例全部缺失，导致脚本 09:32 异常后空转 7 小时到蓝屏）：
  1. `_discovery.monitors.<name>` 或顶层 `<name>` 段有 `abort_on_error: true`（`build_script_error_watchers` 只构建有该键的 watcher）
  2. `log_dir` 指向 `working/logs`，`file_pattern` 为 `ok-script*.log`
  3. `require_date_token: false`——`_matching_files` 默认要求文件名含当天日期，`ok-script.log` 无日期后缀会被排除。误判防护靠 watcher 构建时的 `_initialize_offsets` 记录当前偏移，只读启动后新增行
- `error_keywords` 与旧配置字段 `error_markers` 等价（build 已兼容两个名字），别再造第三种命名
- ok-ef 的 `ensure_main(time_out=600)` 超时会抛 `Please start in game world and in team!`，关键字必须包含它
- ok-ap 的致命标记认 `任务失败标记 |`、`以下任务未完成或失败`、`exception stopped`、
  `DailyTask_Exception`、`Failed to ensure main.`；日报另读
  `%TEMP%/ok-ap/一键日常/一键日常_*.txt`，只有「完成」且无失败项才算成功。

## ok 系日志监控三条口径：轮转误读 / 异常归属 / 停滞收口（2026-12-03 #634）

- **① 轮转出的新文件必须从尾部起读**。pyappify 壳的 `app.*` 日志跨日轮转：
  11:18 启动瞬间仍在写 `app.2026-12-02`，随后写出 `app.2026-12-03` 继续追加。
  旧代码把「启动后新出现的路径」当普通新文件 `previous_offset=0` 从偏移 0 读，
  整段历史错误被当成本次运行的新报错——监控一开始就置位 error，
  `last_activity_at` 又被历史行反复刷新，**真正的停滞判定失去基准**。
  `_read_once` 现在对「不在启动快照里的路径」只记当前 size 就跳过
  （`file_key not in self._offsets`）；已在快照里的文件保持原偏移续读，
  文件被截断（size 变小）仍回 0 重读。**别把这段"新文件跳过"当成漏读**：
  启动后真发生轮转时，转出的旧文件内容本来就属于上一轮运行。
- **② 异常归属：诊断给最新一条，首条只供追溯**。`first_error_line` 在整个生命周期
  只记第一条且永不重置，于是 #634 的失败记录写的是 22 分钟前早已自愈的
  「Home Daily: Unknown page」（甚至来自轮转前的往日日志），真实死因
  「Commission Daily: Loop time out」被完全掩盖。现在 `_mark_error` 同时维护
  `last_error_line/last_error_file/last_error_at`，`_describe_last_error()` 在
  首末不同时输出「最新异常：…（首条：…）」。**停滞裁决看的是最后一条异常**，
  因为卡死前那条才是现场。
- **③ 报错后停滞就是要收口，不许因「游戏在运行」跳过**。旧 `_handle_restart_requested`
  把「游戏进程在运行」当跳过条件直接 return——而「报错后停滞」的前提恰恰是
  脚本和游戏**都还活着**，这个守卫等于让回调永远只打一行日志（#634：11:37
  判定停滞到 11:40 才被另一条通路收掉，白等 3 分钟）。新口径：`completed_event`
  已置位直接跳过；否则不论包装器/引擎是否已退出，**脚本（含 `cleanup_cmd_patterns`
  声明的引擎子进程）与游戏一起清**（重试要干净起点）。
- **③-b 脚本退出不等于任务完成（2026-12-28 修正）**：12-03 留过「脚本已退出 →
  只清脚本残留、保留游戏」分支；12-28 异环反例：ok-nte 包装器 ok-nte.exe 早退，
  引擎 pythonw 与 HTGame.exe 都还活着，回调只打一行「不杀游戏」就 return，
  且事件没有任何消费方，主控 `_monitor_game` 死等游戏退出——47 分钟后游戏自己
  退了还按「已收工」落库。现在：① 回调不再按脚本进程存活与否分支，统一清
  `process_names` 与 `cleanup_cmd_patterns`（脚本包装器死了按名找不到引擎）；
  ② `CompletionLogMonitor.poll()` 消费 `restart_requested_event`（`completed_event`
  置位时返回 None），主控在 `_monitor_game` 循环的 `poll_monitors()` 走提前强杀
  分支（end_reason=`ok_script_stall`，状态「脚本报错后停滞（提前强杀）」），
  统一经 `_kill_related_processes` 清 PID + cleanup_processes +
  cleanup_cmd_patterns，不再依赖游戏自行退出；③ `_run_nte_ocr_click` 在游戏
  已运行时跳过 OCR 一律返回 False（未执行兜底不能报「已处理」重置停滞计时，
  否则白等一个 180s 阈值）。
- **回归**：`tests/suite_ok_monitor_rotation_restart_20261203.py`（轮转新文件从尾部
  起读 / 快照内文件续读 / 截断回 0 / 首末异常口径 / 停滞收口：脚本存活、脚本已退、
  包装器退引擎仍在 / 完成标记跳过 / 停滞请求经 `CompletionLogMonitor.poll` 暴露
  给主控 / 12-03 真实事故形态回放），已登记 `tests/ci_suites.txt`。
  `suite_script_monitor_20261104` / `suite_bettergi_stall_kill_20261203` /
  `suite_config_lock_robustness_20261109` / `suite_watchdog_task_scope_20261116` 无回归。
- **未解决**：委托战斗打不过、卡失败页反复重开是 **ok-ap 上游**问题
  （`data/apps/ok-ap/working/src/tasks/onetime/commission_daily_task.py` 的
  `run()` 在 `_fight_commission` 失败后没有上限地重试）。该目录被脚本自动更新
  覆盖，不在本仓打补丁；本次只保证「卡住之后 3 分钟内止损并重试」。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 长等待循环必须每轮打任务心跳 (2026-11-05)

- **两套预算会打架**：`TaskHeartbeatWatchdog` 盯的是**任务线程主动 `beat()`**，
  全局阈值 `_global.task_heartbeat_timeout_sec` 未配时是 **600s**；而
  `app_config.apps.<游戏>.timeouts` 里的 `launch` / `update` 是「等多久算超时」。
  只要等待预算 ≥ 600s 且等待循环不打心跳，线程明明在正常轮询也会被误判死锁。
- **11-05 异环实锤**：更新补跑 11:05:27 / 11:15:57 / 11:26:27 三次都是
  `_wait_for_game_process_snapshot` 等 `HTGame.exe`。11:15 / 11:26 已明确打出
  「游戏正在更新，按更新预算等待（最长 120 分钟），更新完继续跑」，结果每次
  到 600s 就被 `_on_task_stall` 强杀。看门狗现场栈
  (`data/logs/watchdog_task_heartbeat.log`) 三次都停在
  `automation_controller.py:470 in _wait_for_game_process_snapshot`
  → `_monitor_game` → `execute_task`，也就是 `time.sleep(2)`，**不是死锁**。
  异环 `launch=600`、`update=7200` 都不短于 600s，所以必然撞。
- **为什么正好 3 次**：`scheduler._check_update_retries` 每 30s 扫队列，
  `max_attempts=3`；被强杀的任务没写完成标记，attempt 已 +1 但到点又重排，
  间隔约 10 分 30 秒（600s 等待 + 30s 排队），三次耗尽才清空队列。
- **修法**：`_wait_for_game_process_snapshot` 的轮询循环每轮
  `self._heartbeat.beat()`，与 `_monitor_game` 主循环同口径。`beat()` 只是更新
  monotonic 时间戳，不要求 `start()`，也不影响 `stop_current_task` 的停止检查。
  **以后新增任何 `while True` + `sleep` 的等待循环，都要先问有没有打心跳**；
  只加日志/只 sleep 不算活着。
- **日志监控线程三道护栏（2026-11-09 审计 P2-1，三套监控统一）**：
  ① `_matching_files` 排序 key 用 `services.utils.safe_mtime_key`——BetterGI 会
  自己清旧日志，glob 与 stat 之间文件消失时裸 `stat()` 抛 FileNotFoundError；
  ② `_watch_loop` 每轮整体 try/except 记 ERROR 继续下轮——守护线程静默死亡 =
  完成检测/自动关游戏全失效且无日志痕迹；
  ③ `task_batch_runner._run_single_task` 里监控 `start()`（含初始化读日志）在
  try **内**调用——旧代码裸露在 try 外，异常穿透烧掉整批；现在失败降级为
  "监控不可用"（原神走 fail-closed，暖暖走 monitor 超时兜底）。
- 回归：`tests/suite_nte_launch_heartbeat_20261105.py`（AST 断言 beat 在 sleep
  之前、动态 mock 跑 3 轮验证 beat 次数、预算不匹配证据、补跑队列口径）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## ok-ww 模块 runner 的任务护栏（2026-11-28）

- **焦点守护**：任务在跑、游戏窗口不是前台时，runner 每 `FOCUS_RETRY_SEC`（默认
  15s）自动切前台：先 `hwnd_window.bring_to_front()`，失败再走 AttachThreadInput
  版 `_force_foreground`。背景：ok-ww 只在交互线程启动时置顶一次，游戏热更重启
  换了 hwnd 后不会再置顶；而它的输入层有前台门禁（非前台鼠标直接跳过并打
  `window in background, not clickable`、按键打 ERROR），会静默走不动。
- **停滞判死**：任务在跑、但 `<ok-ww>/logs/ok-script.log` 连续 `STALL_LOG_SEC`
  （默认 300s，`GAMEAUTO_OKWW_STALL_LOG_SEC` 可调）无新增 → 先
  `faulthandler.dump_traceback(all_threads=True)` 把全线程栈打进
  `data/logs/okww_module_runner.log` 留现场，再 `stop_current_task()`；任务以
  `error=ok-ww 日志 Ns 无新增（疑似卡死…）` 返回失败，批次可继续/重试。
  背景：11-28 19:29 鸣潮热更重启后 ok-ww 卡在 `start_device()`（`start_device end`
  从未出现）静默 23 分钟——不是等主界面（`wait_until` 超时会打日志），是重建
  捕获的无超时调用堵死。
- 两个阈值都只作用于「任务 running」期间；等游戏启动阶段由 GUI 侧启动超时兜底。
- 回归：`tests/suite_okww_stall_focus_guard_20261128.py`（已登记 ci 清单）。

## 日志队列断流自愈：哨兵 + 原子重建（2026-12-06）

- **缺陷根**：旧 `_init_logger` 是「先 stop 旧 listener、移除旧 QueueHandler，
  再构造新 file handler」——WebUI `state.get_controller()` 懒初始化等路径二次
  执行时，构造中途失败（文件被瞬时占用等）即永久断流。
- **修复**（`automation_controller.py`）：
  - `_rebuild_log_queue`：**先构造全部新对象，成功后才替换旧件**；构造失败抛
    异常时旧 listener 继续服务，绝不断流。顺带 close 旧 listener 持有的
    file 流（旧实现每次重建泄漏一个句柄）。
  - `_log_guard_loop` 哨兵线程：每 5s 检查消费线程存活（CPython ≥3.13 的
    QueueListener 线程存 `_thread`，旧版存 `_monitor`，两代都防御），死亡即
    自动重挂；告警走 stderr——日志通道死亡时刻走正常 logger 只会再次静默入队。
  - `_stop_log_listener` 先置位 `_LOG_GUARD_STOP` 再停 listener（退出场景哨兵
    不许重挂）。
- **排查纪律**：怀疑运行状态先查 `data/workflow.sqlite3` daily_progress 与
  `data/artifacts/ocr_debug/` 快照时间戳，别只信 auto_runner.log。
- 回归：`tests/suite_log_guard_window_diag_20261206.py`（已登记 ci 清单）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 后台 runner 一律收 stop_check，不许只收 logger (2026-12-12 用户「停不了」)

- **口径**：
  1. `run_*_background(logger, stop_check=None)` 必须把 stop_check 透传给
     `run_flow`；新增后台 runner 一律照抄，别只收 logger。
  2. 批次层用 `task_batch_runner._runner_stop_check(controller)` 取回调
     （= `AutomationController._task_abort_requested`，用户停止与看门狗止损都算；
     测试桩 `__new__`/SimpleNamespace 缺方法时退回只读 `stop_current_task`）。
  3. **因停止而中止不算流程失败**：`_stopped_by_user` 命中时返回
     「已按停止请求中止」，不写 `monthly_flow:` / `weekly_flow:` /
     `version_cycle:` 标记（下次批次自动重试），报告里不写 ❌ 失败行。
- **回归**：`tests/suite_stop_monthly_weekly_20261212.py`（5 组：回调来源与桩回退 /
  三条调度路径透传 / runner→run_flow 透传与旧单参兼容 / 停止不写标记不判失败 /
  `_stopped_by_user` 边界）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

> AI生成
