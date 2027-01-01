# 04 · 服务层（services/）

`services/` 提供"与 UI 无关、可被 runtime/bridge/CLI 复用"的能力。依赖方向：
`services` → `settings` / `storage` / `clients` / `games`（仅函数内只读注册表数据），
**严格不依赖 `ui` 与 `runtime`**。`automation_batch.py` 通过 `TaskBatchHooks` 与
`register_batch_executor()` 定义批次执行契约，由 `runtime/task_batch_runner.py`
注册默认执行器；原 `process_supervisor.py` 与 `screen_capture.py`（`grab_screen`）
已下沉到 `services/`，供 `settings.discovery`、`script_tool_installer`、
`game_shot_service` 直接调用，`runtime/` 仅保留兼容转发。

---

## 1. 模块总表

| 模块 | 职责 | 关键入口 |
|---|---|---|
| `daily_progress_tracker.py` | 每日进度落库与完成判定 | `get_tracker()` / `record_task()` / `record_script_run()` / `record_sign_result()` / `load_today()` |
| `startup_sign_runner.py` | 启动前签到编排 | `run_startup_sign_tasks(app_keys)` |
| `daily_*_parser.py`（8 个） | 脚本日志 → 结构化任务 | `parse_latest_*_log()` |
| `game_update_calendar.py` | 官方公告更新/维护窗口 | `get_update_info()` / `get_maintenance_state()` / `refresh_all()` |
| `automation_batch.py` | 一条龙批次编排：维护预检 → 队列 → 执行 → 结果 | `BatchRunner` / `split_maintenance_targets()` / `build_queue_items()` |
| `update_retry_queue.py` | 更新补跑队列：due 纯计算 + `update_retries.json` 读改写 | `compute_maintenance_due()` / `build_maintenance_entry()` / `enqueue_maintenance_retry()` / `make_preflight_scheduler()` |
| `post_run.py` | 一条龙收尾状态机：日报缓冲/推迟/兜发、关机决策 | `PostRunCoordinator` |
| `game_activities.py` | 活动提醒抓取 | `fetch_all()` / `load_cache()` / `filter_ending_soon()` |
| `dependency_manager.py` | 依赖自检（只检查不安装） | `run_full_dependency_check()` |
| `instance_lock.py` | 单实例文件锁 + 维护互斥 | `acquire_instance_lock()` / `acquire_aux_lock()` |
| `hang_watchdog.py` | 主线程卡死看门狗 | `HangWatchdog.start/beat/stop` |
| `task_heartbeat_watchdog.py` | 任务线程心跳看门狗 | `TaskHeartbeatWatchdog` / `set_thread_heartbeat()` / `beat_thread_heartbeat()` |
| `logging_setup.py` | 文件日志兜底 | `ensure_file_log_handler()` |
| `email_reporter.py` | SMTP 日报 | `build_daily_report()` / `send_email()` |
| `credential_store.py` | 数据库凭据门面 | `set_secret()` / `get_secret()` / `load_wuwa_kujiequ_profile()` |
| `secure_store.py` | Windows DPAPI 封装 | `protect()` / `unprotect()` / `is_available()` |
| `script_version_check.py` | 第三方脚本版本检测 | `collect_specs()` / `detect_local_version()` / `check_all()` |
| `script_tool_installer.py` | 脚本一键下载安装/换血更新 | `install_tool()` / `download_file()` / `extract_archive()` |
| `stamina_configs/` | 第三方刷本配置适配器 | `registry.get_adapter()` / `list_configs()` |
| `launch_task_catalog.py` | 独立虚拟任务目录 | `STANDALONE_TASK_APPS` / `merge_launch_apps()` |
| `disk_usage.py` | 磁盘管理扫描 | `collect_targets()` / `scan_all()` / `disk_overview()` |
| `process_supervisor.py` | 进程快照、进程树定位与终止 | `ProcessSnapshot` / `ProcessSupervisor` |
| `screen_capture.py` | 全屏与窗口截图（WGC / pyautogui） | `grab_screen()` |
| `game_shot_service.py` | 全局热键截图 | `GameShotService.start/stop` |
| `app_icons.py` | 从 exe 抽任务图标并缓存 | 由 bridge 应用列表调用 |
| `popup_dismisser.py` | 启动前清理挡路弹窗 | `dismiss_blocking_popups()` |
| `network_preflight.py` | 系统代理预检 | `make_proxy_guard()` |
| `announcement_ocr.py` | 公告长图 OCR 兜底 | 供 `game_activities` 使用 |
| `mem_reduct_detect.py` | 内存精简软件/危险驱动检测 | `warn_once_at_startup()` |
| `utils.py` | 通用工具 | `today_key()` / `read_file_with_timeout()` / `format_duration()` / 保存偏好读取 |

---

## 2. `daily_progress_tracker.py` —— 每日进度

### 2.1 日期口径

- `RESET_HOUR = 4`：凌晨 4 点前算前一天；
- `today_key(RESET_HOUR)` 统一从 `services/utils.py` 取，禁止各文件自己实现（历史上 10 处重复实现已收敛）。

### 2.2 表结构

`daily_progress`：

| 列 | 说明 |
|---|---|
| `date_key` / `game_key` / `task_key` | 唯一键 `UNIQUE(date_key, game_key, task_key)`，UPSERT 后写覆盖先写 |
| `game_name` / `uid` / `nickname` | 展示信息 |
| `source` | `community` / `script` / `pearpal_notebook` 等 |
| `status` | `pending` / `success` / `failed` / `skipped` / `already` |
| `message` | 人类可读说明 |
| `extra_json` | 计数型任务必须含 `{"current": X, "total": Y}` |
| `updated_at` | 时间戳 |

`daily_progress_errors`：游戏级查询错误，一条一行，只追加不覆盖。

### 2.3 判定契约 `GameDailyRecord.completion_state()`

返回四态：

| 状态 | 含义 |
|---|---|
| `completed` | 明确完成 |
| `unknown` | 关键计数未刷新（如库街区活跃度需进游戏才更新，`current=0`），无法判定 |
| `failed` | 有失败项 |
| `pending` | 未完成但也没失败 |

优先级：

1. **异环特判**：`日常领取 success` 且活跃度 `current < 100` → 不得判 completed（2026-11-17 实拍修正）；
2. `KEY_STATUS_TASKS`（纯状态任务）：`nte 日常领取`、`nikki 朝夕心愿`、`zzz 活跃度奖励`；
3. `KEY_PROGRESS_TASKS`（计数任务）：`wuwa 今日活跃/活跃度`、`endfield 日活跃`、`genshin 每日委托`、
   `honkai_sr 每日实训/活跃度`、`baijing 活跃度`、`zzz 活跃度奖励`、`nikki 朝夕心愿`、`nte 活跃度`；
   带 `extra.stale` 的数值不作为正向完成依据；
4. `is_all_success` 兜底；
5. `has_failed` → failed；
6. 否则 pending。

`progress_percent` 优先取关键计数真实进度（`current/total`），拿不到才退回任务条数比例（failed 不算完成）。

### 2.4 写入方/读取方

| 方向 | 调用方 | 方法 |
|---|---|---|
| 写 | `clients/daily_checker.check_games_progress` | `record_task(source=community)` |
| 写 | `task_batch_runner._run_single_task` | `record_script_run(task_key="script_<tool>")` |
| 写 | `daily_checker._record_zzz_script_tasks` / `_record_whimbox_script_tasks` | 日志解析出的关键任务 |
| 写 | `startup_sign_runner` | `record_sign_result(task_key="sign_<type>")` |
| 读 | `ui/bridge_views/daily.py` | `load_today` / `load_date` / `stats_recent_days` |
| 读 | `task_batch_runner._is_game_script_done_today` | 脚本行全成功 + `completion_state ∈ {completed, unknown}` |
| 读 | `_verify_script_log_result` / `_load_api_key_progress_tasks` | 复核时合并 API 关键计数 |

**测试守卫**：`record_task` / `record_script_run` / `record_sign_result` 在
`is_test_process() and is_production_data_path(db_path)` 时跳过写库，防止套件假进度进入日报。

---

## 3. `startup_sign_runner.py` —— 启动前签到

`run_startup_sign_tasks(target_app_keys) -> List[str]`：

1. `cm.load()` 读配置，创建 `DailyProgressTracker`；
2. `make_proxy_guard()` 只探测一次系统代理（代理未启动时统一报"系统代理未启动"）；
3. 米游社：`mihoyo_sign.startup_sign` 且 cookie 存在 → `sign_games(cookie, enabled_games)`；
4. 库街区：`wuwa_kujiequ.auto_sign` 且目标含 `WutheringWaves` → `load_wuwa_kujiequ_profile` → `perform_sign`；
5. 塔吉多：`tajiduo_sign.startup_sign` 且目标含 `NevernessToEverness` → `perform_sign`（可账密重登）；
6. 森空岛：`skendfield_sign.startup_sign` 且目标含 `ArknightsEndfield` → `perform_sign`。

**双写铁律**：

- 写 tracker：`record_sign_result(game_key, ...)`，`task_key=sign_<type>`；
- 写 `app_config`：`last_sign_date/status/message`（DailyView 只读这份，避免依赖 DB 连接）；
- 同一天 `failed` 不得覆盖已有 `success/already`（`protect_statuses` 防降级）。

失败只记录并加入返回行，不阻断后续任务启动。

---

## 4. 日志解析器（8 个）

| 解析器 | 数据源 | 输出要点 |
|---|---|---|
| `bettergi_daily_parser` | `better-genshin-impact*.log` | 委托奖励 + 探索派遣两项，全成才成功；`BetterGIDailyRewardSummary` 供 verdict |
| `starrail_daily_parser` | March7th `logs/YYYY-MM-DD.log` | 「累计分数 X/500」活跃度计数 |
| `zzz_daily_parser` | OneDragon `.log/log.txt` | `指令[任务] 执行成功/失败`，10 项 KEY_TASKS |
| `ok_ww_daily_parser` | ok-ww `ok-script.log` | 结束语即整体成功；子任务映射；开始行只记 pending |
| `ok_ef_daily_parser` | `%TEMP%/ok-ef/日常任务/*.txt` | 同日取最新；滤「无」占位 |
| `ok_nte_daily_parser` | ok-nte `ok-script.log` | 收尾汇总 `success/failed/skipped` 优先；`is_update_in_progress()` |
| `whimbox_daily_parser` | whimbox 日志 | 8 项任务白名单 + X/Y 计数（必须落 `extra`） |
| `ok_ap_daily_parser` | `%TEMP%/ok-ap/一键日常/*.txt` | 状态「完成」且至少一项成功、无失败 |

共同约定：

- 只读"当日"文件，按 `date_key`（4 点分界）过滤；
- 解析失败返回空结构而不是抛异常（批次层按无日志处理）；
- 新增解析器必须在 `KEY_STATUS_TASKS` / `KEY_PROGRESS_TASKS` 登记判定任务名，且与产出字符串逐字一致。

---

## 5. `game_update_calendar.py` + `game_activities.py`

### 5.1 更新日历

- 数据源：米哈游三家公告、鸣潮 CMS、异环官网、暖暖 API、终末地官网；
- 缓存：`data/cache/game_update_calendar.json`，6h 新鲜窗口；
- `get_update_info(app_key)`：版本、开始/开服时间；
- `get_maintenance_state(app_key)`：处于维护窗口时返回 `{version, open_at_dt}`；
- `OPEN_BUFFER_MIN`：开服缓冲；`UPDATE_RETRY_FILE`：补跑队列（`data/cache/update_retries.json`），
  队列的 due 计算与读写规则在 `services/update_retry_queue.py`；
- 支撑"维护跳过 + 开服后动态补跑"（GUI 每 30s tick 检查并起批；WebUI / CLI 只落队列）。

### 5.2 活动提醒

- `fetch_all(force=False)` 抓取各游戏活动，`httpx` 串行/并发混合；
- `load_cache()` 进页面即时展示，过期后台刷新；
- `build_activity_reminder_payload()` 结合 `data/cache/game_activities_state.json`（提醒天数阈值、社区帖过滤、单条忽略、今日已阅/24h 升级重弹）驱动弹窗、侧栏角标、首页提醒条与每日邮件汇总；
- `filter_ending_soon(doc, hours=24)` 保留向后兼容查询；
- 鸣潮长图活动使用 `announcement_ocr` 纯 CPU OCR 兜底（与实时 onnxocr 引擎互不影响）。
- 白银之城活动来自乐元素官网 CMS（`https://silverpalace.leyuansu.com/server/index.php` 免登录：`home/news_list?type=events` 列表 → `home/news_detail` 正文 HTML），按 `publish_date` 过滤 45 天外旧公告；`版本日历` 只有海报图不做 OCR。
- 终末地「<日期时间> - 版本更新维护前」相对截止按公告发布日逐条定：发布日之后有维护时间（优先）/研发通讯版本开启日（当日 04:00）就用官方值；下个版本公告未发布时按「本版本维护日 + 43 天」（历次间隔 36~49 天均值）估算并写 end_estimated（界面标「版本更新维护前（预计）」，官方公告出来后自动换确切日期）；「发放时间」类邮件发放条目不当作活动。

---

## 6. 依赖、单实例与看门狗

### 6.1 `dependency_manager.py`

- `REQUIREMENTS_FILE = <仓库根>/requirements.txt`（唯一人工清单）；
- `IMPORT_NAME_BY_PACKAGE` 只登记"包名 ≠ import 名"的例外（`pywin32→win32gui`、`Pillow→PIL` 等）；
- `run_full_dependency_check(logger) -> DependencyCheckReport`：`ok/installed_packages/failed_packages/missing_packages/warnings/errors/info`；
- **只检查不安装**；安装统一 `setup_deps.bat`（普通权限，uv + lock `--no-deps`）；
- 模块顶层仍避免 import `settings`（维持依赖检查零重依赖；`discovery` 已改为函数内通过 `services.process_supervisor` 读 `psutil`）。

### 6.2 `instance_lock.py`

- `get_lock_path()`：`%TEMP%/game_auto/game_auto.instance.lock`；
- `acquire_instance_lock()`：`msvcrt.locking` 独占；返回 `None` 成功，返回已有 PID 表示重复启动；
- 崩溃/被杀由 OS 自动释放，不依赖 atexit；
- `acquire_aux_lock("maintenance")`：维护执行器（`maintenance/generic_workflow_runner`、`screen_task_runner`）另取的互斥锁，防止与生产批次同时抢前台。

### 6.3 两个看门狗

| 看门狗 | 监控对象 | 阈值 | 动作 | 输出 |
|---|---|---|---|---|
| `HangWatchdog` | Qt 主线程心跳（QTimer 2s） | 15s | `faulthandler.dump_traceback` 全线程栈 | `data/logs/watchdog_main_thread.log` |
| `TaskHeartbeatWatchdog` | 任务线程心跳（`_monitor_game` 每轮 beat） | 默认 600s（`apps._global.task_heartbeat_timeout_sec`） | dump + 调用止损回调（置 `watchdog_aborted_task` + 杀进程树） | `data/logs/watchdog_task_heartbeat.log` |

`task_heartbeat_watchdog` 还提供 thread-local 心跳桥：`set_thread_heartbeat(cb)` /
`beat_thread_heartbeat()`，让 `run_flow` 等长等待循环不必层层透传 watchdog。
dump 文件超过 5MB 时归档为带时间戳副本，不覆盖历史现场。

### 6.4 `logging_setup.py`

`ensure_file_log_handler()` 在启动边界兜底：即使 `AutomationController` 从未初始化
（只跑 WebUI/羊毛的场景），也保证 `data/logs/auto_runner.log` 有 handler。
主日志按天轮转、`backup_count=0`（永久保留）。

---

## 7. 脚本管理

### 7.1 `script_version_check.py`

- `collect_specs()`：遍历 `games` 注册表的 `ScriptToolSpec` + `app_config` 解析安装路径；
- `detect_local_version(path, spec)`：按优先级取本地版本——
  pyappify 的 `data/apps/<exe>/app.json` → `version_file` → exe ProductVersion →
  目录名（仅 `trust_dir_version`）→ git HEAD 日期（OneDragon 系）；
- `fetch_release_with_assets(repo)`：GitHub Releases；
- `check_all(force=False)`：TTL 缓存 + 只提醒一次（`data/cache/script_versions.json` 的 `notified`）；
- 本地版本全部落空 = "未知"，**绝不拿目录名凑数**（自更新后目录名会永久过期）。

### 7.2 `script_tool_installer.py`

- `resolve_install_root()` / `resolve_tool_install_dir(tool_key)`：默认 `data/script_tools/`，可全局/每工具覆盖；
- `pick_asset(assets, patterns)`：按 `asset_patterns` 正则顺序取首个命中（必须写窄）；
- `download_file(...)`：进度回调、可取消、sha256 校验；
- `extract_archive(...)`：zip / 7z；`_assert_member_safe` 防路径穿越；
- `_strip_single_root` / `locate_launcher`：定位解压树里的启动器（限深 3）；
- `describe_running_processes()`：运行中拒绝换血；
- `register_launcher_path()`：安装完成后写回 `app_config` 的 launcher 字段。

---

## 8. 邮件、凭据与安全

### 8.1 `email_reporter.py`

- `EmailConfig`：SMTP host/port/user/password/收件人；
- 密码经 DPAPI 加密（`protect_password` / `unprotect_password`）；
- `build_daily_report(...)`：一条龙报告 + 每日进度快照，标注"发信前实时查询"还是"数据库缓存"；
- `send_email(...)`：SMTP_SSL/STARTTLS，超时与失败抛出可读错误；
- 发送由 bridge 后台线程执行，退出时最多等 150s。

### 8.2 凭据两级存储

| 层级 | 存储 | 内容 | 入口 |
|---|---|---|---|
| 数据库 | `workflow.sqlite3.credentials` | 库街区 token/did、暖暖 momoToken、终末地 token 等，`dpapi:` 前缀密文 | `credential_store.set_secret/get_secret` |
| 配置文件 | `app_config.json` 敏感键 | 米游社 cookie、塔吉多 token、邮箱密码等 | `settings.manager._walk_encrypt/_walk_decrypt` |

`secure_store.py` 是 DPAPI 底层：`is_available()` / `protect()` / `unprotect()` / `resolve()`。
DPAPI 不可用或解密失败时返回空串，上层按"未配置"处理，不崩溃。

---

## 9. `stamina_configs/` —— 第三方刷本配置

目的：把各脚本不同的配置格式（JSON/YAML）收敛为统一字段（刷什么、次数、队伍、树脂策略），
QML 不需要知道某个脚本的配置路径。

| 模块 | 适配对象 |
|---|---|
| `base.py` | `ConfigError`、`FieldSpec`、`app_section`、`script_root`、备份/原子替换 |
| `registry.py` | `ADAPTER_CLASSES`（BetterGI / ok-ww / ok-ef / ok-nte / whimbox / March7th / ZZZ OneDragon / ok-ap / ok-hna）、`get_adapter()` / `list_configs()` |
| `bettergi.py` / `ok_ww.py` / `ok_ef.py` / `ok_nte.py` / `whimbox.py` / `ok_ap.py` / `ok_hna.py` | JSON 配置适配 |
| `march7th.py` / `zzz_one_dragon.py` | YAML 配置适配 |
| `yaml_adapter.py` | `ruamel.yaml` round-trip，保留注释/键顺序，**禁止 PyYAML dump** |

写入流程：`read()` → QML 编辑 → `write(values)` → 备份到 `data/cache/config_backups/` →
临时文件 → `os.replace`；脚本运行中拒绝写入。

---

## 10. 其他工具服务

| 模块 | 要点 |
|---|---|
| `utils.py` | `today_key(reset_hour)`（4 点分界唯一实现）、`read_file_with_timeout`（默认 10s，防坏盘）、`format_duration`、`get_saved_*` 偏好读取 |
| `disk_usage.py` | 扫描根由 `disk_root_up_levels` 推导；`scan_all(stop_check)` 可取消；缓存 `data/cache/disk_usage.json` |
| `game_shot_service.py` | pynput 热键 + WGC 截图；`game_window_only` 前台门禁；输出 `data/artifacts/game_shots/` |
| `app_icons.py` | `PrivateExtractIconsW` 抽 128px 图标 → 圆角 PNG → `data/cache/app_icons/`；按 exe 路径+修改时间+大小缓存 |
| `popup_dismisser.py` | 按标题规则找弹窗，点关闭或最小化；规则来自 `app_config.popup_dismiss` |
| `network_preflight.py` | `make_proxy_guard()`：代理未启动时给出可读错误，而不是 `WinError 10061` |
| `mem_reduct_detect.py` | 检测 GlassWire 等危险驱动/内存精简软件，启动时告警一次 |
| `launch_task_catalog.py` | 4 个独立虚拟任务定义 + `merge_launch_apps` 注入与已删任务过滤 |

> AI生成
