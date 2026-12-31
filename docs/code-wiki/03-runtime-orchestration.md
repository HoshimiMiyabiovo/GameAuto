# 03 · 编排执行层（runtime/）

`runtime/` 是项目最重的一层：它决定"先跑谁、怎么起、何时判成功、失败怎么收尾"。
按职责分五组：

| 组 | 模块 | 作用 |
|---|---|---|
| 批次编排 | `task_batch_runner.py` | 一条龙主入口：跳过、重试、判定、月度钩子 |
| 进程与窗口 | `automation_controller.py`、`process_supervisor.py`、`window_detector.py`、`window_ops.py` | 起停进程树、找窗口、焦点守护 |
| 视觉流程 | `foreground_flow_runner.py`、`flow_vision.py`、`ocr_click_tester.py`、`onnxocr_precision.py`、`ui_coords.py`、`click_sequence.py` | 模板/OCR 定位与点击、序列录制回放 |
| 监控与诊断 | `script_error_log_monitor.py`、`ok_ww_log_monitor.py`、`bettergi_log_monitor.py`、`whimbox_log_monitor.py`、`flow_diagnostics.py`、`background_template_runner.py` | 日志增量监控、失败取证、后台流程 |
| 业务模块 | 白荆系列、`monthly_exchange.py`、`zzz_*`、`hsr_resin_craft.py`、`nikki_*`（日历/晶石兑换/共鸣商店/共享底座）、各 launcher、`*_claim.py` | 具体游戏/商店/领取流程 |

---

## 1. `task_batch_runner.py` —— 批次大脑

### 1.1 契约（模块 docstring 摘要）

- **跳过**：`_is_game_script_done_today` 只看 `script_` 前缀任务；有记录且全部 `success/already` 才跳过；
- **维护**：`GAME_UPDATING_SKIP`（`"游戏更新中，跳过"`）记为 `skipped`，不失败、不重试，由 bridge 排队补跑；
- **重试**：首轮失败项等 8 秒重试一次；用户停止 / FailSafe 不重试；断线类失败先等网络恢复；
- **收尾**：邮件/关机/状态复位在**调用方** `finally`，不在本模块；
- **FailSafe**：`FailSafeAborted` 收口为 `should_stop_batch=True`，优雅终止整批；
- **看门狗**：任务线程超时只置 `watchdog_aborted_task`，批次停止只认 `stop_current_task`。

### 1.2 关键数据结构

| 类型 | 字段 | 用途 |
|---|---|---|
| `TaskAppResult` | `app_key/script_choice/effective_script_choice/display_name/script_name/label/success/message/duration/time_str/state/report_lines/ok_script_attempt/bettergi_summary/whimbox_lines/should_stop_batch` | 单任务结果；`state ∈ {success, failed, skipped, warning, stopped}` |
| `TaskBatchHooks` | `on_startup_lines/on_before_app/on_before_ok_retry/on_after_app/on_before_cj` | bridge 注入的实时进度回调（全部可选） |
| `TaskBatchResult` | `report/warnings/startup_lines` | 整批报告（邮件与 UI 共用文本） |

### 1.3 `run_task_batch(controller, target_apps, *, xm_enabled, cj_enabled, hooks, inter_task_delay_sec=20, force_rerun=False)`

顺序：

1. 清除上一批遗留的 `stop_current_task` / `watchdog_aborted_task`（否则新批次刚启动就停）；
2. 清空本批的月度/版本周期"已检查"集合；
3. 有常规任务时 `ensure_qbittorrent_running`；
4. `run_startup_sign_tasks([app_key...])`，输出并入报告；
5. 逐任务：
   - 用户停止检查；
   - `_run_single_task`（内部再做维护预检/今日已完成跳过）；
   - 月度/周常/版本周期钩子（见 1.6）；
   - 失败统一重试一次（`inter_task_delay_sec` 冷却，清理启动器窗口）；
6. `_sweep_pending_monthly_flows` / `_sweep_pending_version_cycle_flows` 收尾补漏。

### 1.4 `_run_single_task(...)` 的分支地图

| 条件 | 分支 | 说明 |
|---|---|---|
| `is_standalone_task(app_key)` | `XMFlow/CJFlow/WoolFlow/QoderFlow` → `background_template_runner` | 虚拟任务，不启游戏 |
| `app_config.ok_script_log_monitor` 或 `ok_ww_log_monitor` | `run_ok_script_once(controller, config, ...)` | ok-ww/ok-ef/ok-nte；只跑一次，重试交给批次层 |
| 其余 | `controller.execute_task(app_key, script_choice)` | 原神/崩铁/绝区零/暖暖/白荆/因缘精灵/蓝色星原等 |

启动前：`prepare_app_for_runtime` 自动补路径，成功后 `refresh_runtime_config(force=True)`。
监控挂载：原神 `start_bettergi_log_monitor` 挂到 `controller.active_bettergi_monitor`；
暖暖 `start_infinity_nikki_log_monitor(stop_game_on_completion=True)`。

任务收尾统一：

1. `_settle_watchdog_abort`：看门狗止损 → 本任务失败，不扩散；
2. 专用判定：`_apply_bettergi_verdict` / `_apply_starrail_score_verdict` / `_apply_zzz_activity_verdict`；
3. `_verify_script_log_result`：日志复核，**只允许 success→failed**，永不反向；终末地/异环合并 API 关键计数；
4. `record_script_run` 落库（`script_` 前缀）；
5. `_auto_query_daily_progress` 查便笺补数据。

### 1.5 三个 verdict 助手

| 函数 | 口径 |
|---|---|
| `_apply_bettergi_verdict` | 原神以 BetterGI 日志为准：委托奖励+探索派遣全完成可覆盖超时判成功；未确认则失败；用户停止不覆盖；监控不可用 fail-closed |
| `_apply_starrail_score_verdict` | 崩铁超时兜底：日志「累计分数 X/500」达标可改判成功 |
| `_apply_zzz_activity_verdict` | 绝区零超时兜底：日志「活跃度已满」可改判成功 |

### 1.6 月度 / 周常 / 版本周期钩子

| 函数 | 触发 | 门控 |
|---|---|---|
| `_run_pending_monthly_flow` | 对应游戏日常跑完后 | `background_template_runner.is_monthly_flow_done` → `task_meta["monthly_flow:<KEY>"]` |
| `_run_pending_weekly_flow` | 周常流程（如恶名狩猎） | `weekly_flow:<KEY>` + 周键 |
| `_run_pending_version_cycle_flow` | 版本商店（HSR/WUWA） | `version_cycle:<KEY>` 存版本日期，按公告判断是否到期 |
| `_sweep_pending_monthly_flows` / `_sweep_pending_version_cycle_flows` | 整批结束收尾 | 补跑本轮因顺序/失败未触发的流程 |

`_MONTHLY_CHECKED` / `_VERSION_CYCLE_CHECKED` 只用于本批去重；跨批持久化靠 `task_meta`。

---

## 2. `automation_controller.py` —— 进程管家

### 2.1 模块级基础设施

| 机制 | 说明 |
|---|---|
| `WRAPPER_PROCESS_NAMES` | 包装器进程名单（cmd/python/powershell 等），不参与进程认领 |
| `GAME_UPDATING_SKIP` | 维护/更新中跳过哨兵，批次层识别为 skipped |
| `SCRIPT_ENGINE_MISSING_GRACE_SEC = 90` | 包装器活着但引擎 90s 未出现 → 判定脚本早退，快速失败 |
| `clear_motw_marker(path)` | 清 `Zone.Identifier`，避免 ShellExecuteW 弹"安全警告"阻塞 |
| 日志队列 | `GameAutomation` logger 只挂 `QueueHandler`；`QueueListener` 线程写盘/转发；`_ensure_log_guard` 哨兵检测消费线程死亡并重挂 |
| `_call_with_timeout(fn, timeout)` | 在独立线程执行并限时，防单点调用卡死 |

### 2.2 生命周期与状态

`AutomationController.__init__` 持有：

- `logger`（`GameAutomation`，DEBUG/INFO 由 `DEBUG_MODE` 决定）；
- `stop_current_task`（用户整批停止）与 `watchdog_aborted_task`（单任务止损）；
- `_module_session` / `_module_task_thread` / `_module_task_result` / `last_module_task_info`（module_mode）；
- `active_bettergi_monitor`（原神停滞监控挂载点）；
- `_last_launch_pid`（CreateProcess 通道认领本轮进程）；
- `_heartbeat = TaskHeartbeatWatchdog(...)`，阈值读 `apps._global.task_heartbeat_timeout_sec`（默认 600s）。

`_task_abort_requested()` 同时读两个标志，但**批次层只读 `stop_current_task`**——这是防止看门狗带崩整批的关键。

### 2.3 `execute_task(app_name, script_choice=None) -> (success, message, duration)`

主流水线：

```mermaid
flowchart TB
    A["resolve_app_key / 解析脚本方案"] --> B["启动任务心跳看门狗<br/>set_thread_heartbeat"]
    B --> C["清理挡路弹窗 popup_dismisser"]
    C --> D["终止已配置的游戏进程<br/>cleanup_by_pid_only 时只按 PID"]
    D --> E["清理脚本残留<br/>_cleanup_stale_script_before_launch"]
    E --> F["前置流程 _run_prelaunch_flow"]
    F --> G{"wait_game_window_before_script?"}
    G -- 是 --> H["_wait_game_window_ready"]
    G -- 否 --> I["启动脚本"]
    H --> I
    I --> J{"module_mode.enabled?"}
    J -- 是 --> K["_start_module_session / _run_module_task"]
    J -- 否 --> L["_launch_normal 或 _launch_special"]
    K --> M["_monitor_game 监控循环"]
    L --> M
    M --> N["收尾：杀进程树 / 复位窗口 / 返回结果"]
```

关键私有方法：

| 方法 | 职责 |
|---|---|
| `_init_logger` | 队列化日志 + 哨兵 + atexit 停止 |
| `_detect_game_process_snapshot` / `_wait_for_game_process_snapshot` | 按进程名/窗口/PID 认游戏，支持更新预算与维护跳过 |
| `_activate_window` / `_find_visible_window_by_pid` | 窗口前台化与可见性判断 |
| `_launch_normal` | ShellExecuteW 或 CreateProcess 拉起启动器；记录 `_last_launch_pid`；包装器早退检测 |
| `_launch_special` | `type=special` 的直启/特殊链路 |
| `_start_module_session` / `_run_module_task` / `_monitor_module_task` / `shutdown_module_runtime` | ok-ww / ok-hna 常驻 headless runner |
| `_monitor_game` | 主监控循环：进程存活、窗口可见性、日志监控、焦点守护、超时、心跳 beat |
| `_capture_monitor_evidence` | 监控期失败取证截图 |
| `_kill_related_processes` / `_kill_processes_by_name` / `_kill_processes_under_roots` | 进程树/按名/按安装目录清理 |
| `_sweep_post_close_launcher` / `_sweep_post_close_launcher_once` | 收尾扫杀"游戏关闭后自我激活"的启动器 |
| `_cooldown_before_next_task` | 任务间隔冷却，防上一个启动器抢焦点 |
| `_cleanup_by_pid_only(config)` | 只认本轮亲手拉起的 PID，按 PID+创建时间+进程名校验身份；用于同名启动器游戏（白银之城/逆水寒） |

`cleanup_by_pid_only` 是 2026-12-12 新增的按游戏开关（默认关；白银之城、逆水寒档案已开）：
开启后不再按启动器文件名全机通杀，避免误杀其他游戏同名的 `Launcher.exe`；显式配置的
`cleanup_processes` / `cleanup_cmd_patterns` 仍然生效。
2026-12-15 补漏：`_sweep_post_close_launcher_once` 扫 `game.exe` 目录得出的 launcher
文件名（逆水寒 `game\Launcher.exe`）在 PID-only 下也不再进全机候选名，只清 exe 路径
确实在该游戏 `game` 目录内的同名进程。

### 2.4 module_mode（常驻 runner）

适用于 ok-ww（默认关）、ok-hna（默认关，需管理员）与 ok-sp（默认关，需管理员）：

- `_module_mode_active(config)` 判断开关与管理员权限；
- `okww_module_session.py` 负责启动 runner 子进程、握手、发送任务、收集事件；
- `module_mode.bootstrap_task` / `bootstrap_timeout` 可选：主任务前先跑一个 ok-script 任务
  （白银之城用 `LauncherTask` 把已拉起的客户端从标题页/着色器编译接管到主世界），
  失败即短路，不空跑主任务；`_monitor_module_task` 的总预算 = bootstrap + 主任务；
- `_run_module_task` 调用 runner 的 `run_task`，`_monitor_module_task` 轮询事件与超时；
- `last_module_task_info` 保存 `DailyItems` 等子项快照，供批次层落库；
- 退出时 `shutdown_module_runtime()` 显式回收常驻 runner（否则无窗口 python 会一直挂着）。

---

## 3. `foreground_flow_runner.py` —— 视觉流程引擎

### 3.1 入口

```python
run_flow(logger, flow_key, stop_after_step=None, stop_check=None) -> (ok, message)
```

流程：

1. `stop_check` 预检 → `_load_flow_config(flow_key)`（本地 `flow_configs.json`，相对模板路径归一化）；
2. 解析 exe：`exe_path` → `exe_from_app`（取 app_config 的 launcher）→ `exe_from_game`（取游戏本体）→
   `exe_from_official_launcher`；`.lnk` 先解析成真实 exe；
3. 复用窗口：`reuse_existing_window` → 找已有窗口 / 托盘图标唤醒（`tray_activation`）/ 唤回隐藏主窗；
4. 启动：`_launch_maybe_elevated`（UIPI 预检 + 提权）；等待窗口（可中断）；
5. 逐步执行 steps；支持 `stop_after_step` 提前返回；
6. 收尾：按 `close_process_on_finish` / `close_process_on_fail` 调 `close_flow_processes`。

### 3.2 流程级字段（`flow_configs.json` 每条 flow）

| 字段 | 说明 |
|---|---|
| `enabled` | 是否启用 |
| `exe_path` / `exe_from_app` / `exe_from_game` / `exe_from_official_launcher` | 启动目标解析方式 |
| `window_title_keywords` / `window_process_names` | 找窗口的标题/进程过滤 |
| `reuse_existing_window` | 复用已存在窗口（启动器类常用） |
| `tray_icon_name` / `tray_activation_timeout_sec` | 托盘图标唤醒 |
| `startup_wait_sec` / `window_wait_sec` / `window_dead_timeout_sec` | 各类等待预算 |
| `match_scales` / `match_confidences` | 多尺度模板匹配；**生效阈值取列表最小值** |
| `enable_ocr_fallback` / `ocr_match_mode` | OCR 兜底与匹配档位（`smart` 等） |
| `close_process_on_finish` / `close_process_on_fail` | 收尾策略 |
| `overlay_guard` | 弹窗/遮罩兜底动作链 |
| `skip_steps_if_process` / `start_from_main` / `start_from_main` 相关 | 场景复用（如月度流程已在主界面） |
| `not_before` | 时间门槛（Qoder 10:00） |
| `ui_stall_fallback` | 脚本 UI 停滞时的模板点击兜底（ok-nte） |

### 3.3 步骤字段（step）

| 字段 | 说明 |
|---|---|
| `action` | `click_template` / `wait_template` / `wait_process` / `press_key` / 内建动作 |
| `name` | 步骤名（日志与失败记录） |
| `template` / `target_text` | 模板路径与 OCR 目标文字 |
| `region_frac` / `local_region` | 窗口相对搜索区域（防同形物误命中） |
| `timeout_sec` / `interval_sec` | 单步等待 |
| `optional` / `optional_if_missing` | 缺失时跳过（到点才算缺失） |
| `on_fail` | `retry_prev` 等失败策略 |
| `confirm_type` / `confirm_timeout_sec` / `expected_text` / `confirm_templates` | 确认策略 |
| `retry_prev_recover` | 回退前清场动作（`escape` 等） |
| `since_step` / `wait_for_log` 参数 | 日志核验（`pattern` / `since` / 来源） |
| `match_confidences` 覆盖 | 单步阈值 |

### 3.4 确认策略

`execute_confirm_strategy(logger, hwnd, step, ...)` 支持：

| 类型 | 判定 |
|---|---|
| `disappear` | 每 2s 轮询，模板消失即成功（按钮点击后消失） |
| `text_change` | OCR 等到 `expected_text` |
| `template_match` | 等到 `confirm_templates` 之一出现 |
| `none` | 不做确认（变化极小） |
| `auto` | 按配置推断（有 `expected_text` → text_change；无确认模板 → none；否则 template_match） |

### 3.5 内建动作

`_BUILTIN_ACTIONS`（统一清单，实体在 `runtime/flow_config_schema.BUILTIN_ACTIONS`，
runner 只保留别名；新增动作 = 清单加名字 + `_dispatch_step_action` 加分支，
`tests/suite_flow_config_schema_20261212.py` 会比对两处）：

```text
zzz_shop_buy            monthly_exchange        hsr_resin_craft
zzz_notorious_hunt      zzz_enter_main          nikki_enter_game
nikki_calendar          starrail_enter_main     genshin_enter_main
azur_enter_main         qoder_open_campaign     qoder_verify_claim
codearts_claim_daily    astudio_claim_daily     dumate_claim_daily
lingxi_claim_daily      wpslingxi_claim_daily   raccoon_claim_daily     doubaowork_claim_daily
wool_open_close_app     wool_dismiss_update     wool_verify_log
script_checklist_sync   press_key               wait_for_log
```

另有流程配置里出现的 `self_update_swap` / `click_fixed` / `anchor_click` / `uia_close` 等由
`_dispatch_step_action` 或 overlay guard 处理。

### 3.6 定位与失败处理

- 定位顺序：模板（窗口内/全屏，可配）→ OCR（局部/窗口）→ 锚点/邻近约束；
- `_stale_target_reason` / `_template_hit_corroborated` 防"模板命中的是上一页残留"；
- 失败取证 `_collect_failure_evidence` → `flow_diagnostics.record_failure`（截图 + OCR 文本 + 步骤）；
- 收尾 `close_flow_processes`：先按 PID 杀进程树，再按 `window_process_names` 兜底；自身/祖先 PID 永不自杀。

### 3.7 拆分模块

| 模块 | 职责 | 契约 |
|---|---|---|
| `flow_vision.py` | 模板缓存、单次 OpenCV 匹配、窗口/屏幕定位、OCR 标注、区域换算 | **只放原子能力，不放编排**；runner 保留同名转发函数，套件靠 `patch.object(ffr, ...)` 打桩 |
| `window_ops.py` | 窗口矩形/点击/OCR/前台化+30% 遮挡复核/进程探测的**唯一实现** | 各领取脚本/启动器以别名导入；重量级依赖函数内惰性导入 |
| `ocr_text.py` | OCR 文本归一化（去空白/间隔点/省略号/首尾装饰符/小写） | 唯一实现、零重依赖；各模块 `_norm_text` 只做别名/转发 |
| `ocr_poll.py` | OCR 轮询等待与分相预算 | `wait_for_ocr` 每轮心跳+stop_check；`claim_budget` 返回 `(deadline, budgeted, stopped)` |
| `ui_coords.py` | UI 坐标比例换算 | 纯函数 |
| `ocr_click_tester.py` | 截图与 OCR 底座（见下） | 不感知业务流程 |

---

## 4. `ocr_click_tester.py` + `onnxocr_precision.py` —— 感知底座

| 能力 | 实现 |
|---|---|
| 截图 | 优先 WGC（`windows-capture`，窗口级，不惧遮挡）；失败回退 pyautogui 整屏 |
| OCR | **onnxocr PP-OCRv6**（vendored `src/onnxocr`，`onnxruntime-gpu`）；CUDA 由 `GAMEAUTO_OCR_CUDA=1` 控制；Tesseract 仅可选兜底 |
| 模板匹配 | OpenCV 多尺度；`flow_vision._match_template_cv2_once` |
| OCR 排序 | `_rank_ocr_candidates` 支持 `anchor` / `near` / 距离与置信度加权 |
| 日志污染拦截 | `_check_log_contamination`：命中日志特征模式的 OCR 行剔除（防止把 auto_runner.log 文字当界面） |
| 遮挡检测 | `_window_obscured_ratio`（采样点），>30% 告警并尝试前台化 |
| 全屏回退禁令 | `_ensure_window_region` 拿不到 hwnd 区域时返回 None，OCR 返回空结果重试 |
| 调试 | `_save_match_debug` / `_save_ocr_overlay` 输出到 `data/artifacts/ocr_debug/` |
| 引擎预热 | `warmup_onnxocr_engine`，批次开始前预热，收尾卸载 |

公开入口：`ocr_window_content`、`ocr_find_text`、`ocr_find_any_text`、`ocr_and_template_match`、
`monitor_window_for_text`、`run_xm_enhanced_flow`、`run_xm_seer_test`。

---

## 5. 日志监控器

| 监控器 | 监控对象 | 输出/用途 |
|---|---|---|
| `script_error_log_monitor.ScriptErrorLogWatcher` | 通用脚本日志（March7th 等） | 报错关键字命中 → 触发止损 |
| `ok_ww_log_monitor.OkScriptErrorMonitor` | ok-ww / ok-ef / ok-nte `ok-script.log` | 报错、UI 停滞、重启；`run_ok_script_once` 是 ok 系单次执行入口 |
| `bettergi_log_monitor.BetterGILogMonitor` | BetterGI 日志 | 委托奖励/探索派遣完成 → `BetterGIDailyRewardSummary`；停滞检测 |
| `whimbox_log_monitor.FileCompletionMonitor` | whimbox 日志 | 任务结果块 completed/skipped/failed；`stop_game_on_completion` |

共同实现：记录启动时文件偏移，只读新增行；`read_file_with_timeout` 防坏盘 IO 卡死监控线程。

---

## 6. `background_template_runner.py` —— 业务组合层

把"跑哪条 flow、何时算完成、用什么门控"收在一处：

| 函数 | 用途 |
|---|---|
| `run_xm_background` / `run_cj_background` | XM/CJ 独立流程；`stop_after_step` 提前返回、挂机型不自动关 |
| `run_wool_flow_background(logger, flow_keys, ...)` | 按顺序跑羊毛子流程；支持 `not_before` 时间门槛、`skip_done_today`、`stop_check` |
| `run_wool_background(logger, ...)` | 全部羊毛子流程集合（清单唯一真相：`flow_config_schema.WOOL_FLOW_KEYS`，末尾为 AUTOCLAW/SCNET/PHANTHYWORK/WPSLINGXI） |
| `pending_wool_keys` | 当日未完成的羊毛项（配合 `wool_progress` 账本） |
| `is_monthly_flow_done` / `_run_monthly_flow` | 月度门控（`monthly_flow:<KEY>`） |
| `is_weekly_flow_done` / `run_zzz_notorious_hunt_background` | 周常门控（`weekly_flow:<KEY>`） |
| `run_hsr_monthly_background` / `run_genshin_monthly_background` / `run_zzz_monthly_background` / `run_zzz_logistics_monthly_background` / `run_zzz_bangboo_monthly_background` / `run_nte_monthly_background` / `run_azur_monthly_background` | 各游戏月度流程包装 |
| `version_cycle_due` / `_run_version_cycle_flow` / `run_hsr_version_shop_background` / `run_wuwa_version_shop_background` | 版本商店（按公告版本日期重置） |

---

## 7. 业务模块

### 7.1 白荆回廊（纯内置视觉）

| 模块 | 职责 |
|---|---|
| `baijing_flow.py` | 总入口 `run_baijing_full_flow` / `run_baijing_ingame_flow`；启动器→进游戏→场景识别→日常→周常/月度 |
| `baijing_scene.py` | 场景注册表与识别（主界面/加载页/商店等），加载页 logo 形态匹配 |
| `baijing_tasklist.py` | 日常任务目录与状态汇总 |
| `baijing_task_handlers.py` | 逐任务处理（领取、前往子任务） |
| `baijing_daily.py` | 视觉版日常：OCR 点任务→滚动列表→逐项领取 |
| `baijing_shop.py` | 俱乐部商店每周全量购买 |
| `baijing_cat_exchange.py` | 有猫兑换月度点名购买 |
| `baijing_echo.py` / `baijing_fitting.py` / `baijing_joint_training.py` / `baijing_trial.py` | 回声/拟合/联合训练/试炼子玩法 |
| `baijing_common.py` | 共用点击/OCR/窗口工具 |

### 7.2 月度商店与专项

| 模块 | 职责 |
|---|---|
| `monthly_exchange.py` | 通用"商店→兑换页→页签强校验→按清单购买→ESC 回主世界"；`buy_monthly_exchange` 支持 `buy_mode=max`、`nav_drag`、`forbidden_texts`、`confirm_verify_numbers` 等 |
| `zzz_monthly_shop.py` | 绝区零后勤商店采购 |
| `zzz_notorious_hunt.py` | 恶名狩猎每周挑战 |
| `zzz_battle_assist.py` / `zzz_scene.py` / `zzz_agent_state.py` | 战斗辅助、场景校正、代理人状态 |
| `hsr_resin_craft.py` | 崩铁自塑尘脂合成（只认"本月还可合成：N"） |
| `nikki_calendar.py` + `nikki_common.py` / `nikki_crystal_exchange.py` / `nikki_resonance_shop.py` | 暖暖奇想日历→奇迹之冠→晶石兑换→商城/共鸣商店（2026-12-22 按三段拆分，共享底座在 `nikki_common`） |
| `monthly_shop_evidence.py` | 采购前后截图 + `index.jsonl` 证据 |
| `script_checklist.py` | 限时活动勾选同步 |

### 7.3 启动器

| 模块 | 负责 |
|---|---|
| `genshin_launcher.py` | 直启 `YuanShen.exe` → 进入游戏 → 空月祝福 → 派蒙图标 |
| `starrail_launcher.py` | 复刻 March7th 进入主界面 |
| `nikki_launcher.py` | 叠纸启动器 → 登录页 → 弹窗清理 → 主界面气泡 |
| `nte_launcher.py` | 异环启动器更新 → 开始游戏 |
| `azur_promilia_launcher.py` / `azur_promilia_ocr_collect.py` | 蓝色星原必须经官方启动器 |
| `nshm_launcher.py` | 逆水寒启动 + 登录接管 |
| `okww_module_session.py` | ok-ww/ok-hna 常驻 runner 会话 |

### 7.4 薅羊毛领取

| 模块 | 负责 |
|---|---|
| `wool_claim_logs.py` | MiniMax/TRAE 等日志核验（claim 接口 200 才算成功） |
| `qoder_claim.py` | Qoder main.log `[Campaign]` 状态，读不到一律 fail-closed |
| `codearts_claim.py` / `astudio_claim.py` / `dumate_claim.py` / `lingxi_claim.py` / `wpslingxi_claim.py` / `raccoon_claim.py` / `doubaowork_claim.py` | 各客户端内建领取动作（豆包工作：卡片「今日签到领 200 额度」+ 前端日志证据；WPS 灵犀：主界面轮播卡 → 「灵犀成长计划」窗口「立即领取」→ 「奖励已到账」弹窗双词核验） |
| `wool_app_session.py` | 客户端会话/窗口复用 |
| `wool_progress.py` | 当日账本 `data/cache/wool_daily_state.json`（ok/failed/skipped/stopped） |
| `trae_activation.py` | 托盘/窗口唤醒辅助 |

### 7.5 序列与诊断

| 模块 | 职责 |
|---|---|
| `click_sequence.py` | 录制（pynput）/回放（窗口相对坐标）；序列存 `assets/click_sequences/`；受保护序列有备份 |
| `flow_diagnostics.py` | `record_failure()`：截图 + OCR 样本 → `flow_failures` 表 + `data/artifacts/flow_failures/`；永不抛异常 |
| `network_recovery.py` | 断线类失败重试前等待网络恢复 |
| `skip_signals.py` | 识别"更新中跳过"信号 |
| `popup_dismisser`（services） | 启动前清理挡路弹窗 |

---

## 8. 扩展点

| 需求 | 改哪里 |
|---|---|
| 新增视觉流程 | `flow_configs.example.json` 加 flow；模板放 `assets/templates/`；必要时在 `_BUILTIN_ACTIONS` 加动作（清单实体在 `runtime/flow_config_schema.py`，`run_flow` 启动前做 schema 校验，写错 action/枚举/模板路径会直接拒绝执行） |
| 新增游戏专属点击链 | `games/<game>.py` 的 `default_app` 配 `prelaunch_flow` / `post_launch_*`；实现放 `runtime/<game>_*.py` |
| 新增月度采购 | flow 配置 + `background_template_runner.run_*_monthly_background` 包装 + 档案 `monthly_flow` |
| 新增日志判定 | `services/*_daily_parser.py` + 档案 `daily_parser` + `KEY_PROGRESS_TASKS` 登记任务名 |
| 新增独立虚拟任务 | `services/launch_task_catalog.STANDALONE_TASK_APPS` + `_run_single_task` 分支 + `background_template_runner` |

> AI生成
