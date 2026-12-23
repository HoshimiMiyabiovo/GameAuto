# 02 · 入口层、配置、游戏注册表与数据层

本篇覆盖"程序怎么起来、配置从哪来、游戏身份怎么注册、运行数据落在哪"。

---

## 1. 入口层

### 1.1 启动脚本

```
根目录 00_START_HERE_*.bat 与 scripts/start/*.bat   用户入口（直接转调 launchers，最多两层）
scripts/launchers/start_*.bat                        只设 MODE/模块名，调用 _launcher_common.bat
scripts/launchers/_launcher_common.bat               共享启动体：仓库根解析 + PYTHONPATH + 解释器选择 + UAC 自提权 + python -m
```

| 入口 | 实际命令 | 说明 |
|---|---|---|
| `00_START_HERE_GUI_ADMIN.bat` 或 `scripts/start/00_START_GUI_ADMIN.bat` | 各自直接调 `start_gui_admin.bat` → `python -m game_auto.app.gui` | 默认入口 |
| `scripts/start/00_START_CLI_ADMIN.bat` | 直接调 `start_cli_admin.bat` → `python -m game_auto.app.cli` | 命令行；支持 `--force` 与 `<app_key> [script_choice]` |
| `00_START_HERE_FLET_ADMIN.bat` 或 `scripts/start/00_START_FLET_ADMIN.bat` | 提示 Flet 已停维护后直接调 `start_gui_admin.bat` | 兼容别名，启动当前 QML GUI |
| `scripts/start/10_OPEN_PROJECT_HOME.bat` | 直接调 `open_project_home.bat` → `explorer` 打开项目目录 | 辅助 |

共享启动体 `_launcher_common.bat`（由 [start_gui_admin.bat](../../scripts/launchers/start_gui_admin.bat) /
[start_cli_admin.bat](../../scripts/launchers/start_cli_admin.bat) 设置 `GAME_AUTO_LAUNCH_MODE`、
`GAME_AUTO_LAUNCH_MODULE`、`GAME_AUTO_LAUNCHER` 后 `call`）的关键行为：

1. 从脚本位置推导仓库根，`PACKAGE_DIR`（历史变量名）与 `PROJECT_DIR` 都等于仓库根；
2. `set PYTHONPATH=%PACKAGE_DIR%\src;%PYTHONPATH%`；
3. 优先用 `.venv\Scripts\python.exe`，不存在则回退 `python`；
4. 先 `cd /d "%PROJECT_DIR%"`，再处理 dry-run 或 `net session` 管理员检查（非管理员用
   `Start-Process -Verb RunAs` 重新拉起外层 launcher；路径经 `$env:GAME_AUTO_LAUNCHER` 传递，
   不再把路径拼进 PowerShell 单引号串）；
5. 执行 `python -m <GAME_AUTO_LAUNCH_MODULE>`；
6. 异常退出才 `pause`，正常退出直接关闭。

`start_gui_admin.bat` / `start_cli_admin.bat` 只声明自己的模式与目标模块，两份脚本不再各留一份
PYTHONPATH / 提权模板；共享体单独直跑会报错退回（exit 2）。

所有启动批处理保持纯 ASCII、无 BOM、CRLF：cmd 会把 UTF-8 BOM 拼进首行命令导致 `@echo off` 失效，
非 ASCII 文本在 `chcp 65001` 生效前也可能被按 OEM 代码页解析。

`GAME_AUTO_DRY_RUN=1` 时只打印解析出的路径与命令，不启动（测试/诊断用）。

### 1.2 `app/gui.py`

| 函数 | 职责 |
|---|---|
| `main()` | 日志初始化 → 单实例锁 → 内存精简软件告警 → 文件日志兜底 → 后台依赖检查线程 → `_launch_qml_ui` |
| `_launch_qml_ui(dep_report)` | 内联 Qt/QML 初始化、HusApp、看门狗、Bridge、热键截图、WebUI、主题、Main.qml、依赖结果 toast、退出清理 |

单实例失败用 `MessageBoxW` 明确提示已有 PID，而不是静默退出。
`acquire_instance_lock()` 返回 `None` 表示拿到锁；返回 PID 表示已有实例。

### 1.3 `app/cli.py`

| 函数 | 职责 |
|---|---|
| `require_admin()` | 非管理员时 `ShellExecuteW(runas)` 以 `-m game_auto.app.cli` 重启；参数用 `list2cmdline` 加引号；失败弹 MessageBox |
| `main()` | 实例锁 → 依赖检查 → 构造 `AutomationController` → 解析参数 → `run_task_batch` → 报告 MessageBox |

参数语义：

- 无参数：读取上次保存的任务（`get_saved_target_apps()`），没有则交互选择；
- `python -m game_auto.app.cli <app_key> [script_choice]`：单任务；未知 key 打印合法清单并以 2 退出；
- `--force` / `-f`：跳过"今日已完成"检查。

### 1.4 启动期的横切组件

| 组件 | 作用 | 位置 |
|---|---|---|
| 实例锁 | msvcrt 独占文件锁；进程崩溃由 OS 释放；维护脚本另取 `acquire_aux_lock("maintenance")` | `services/instance_lock.py` |
| 依赖检查 | 运行时解析 `requirements.txt`，只检查不安装 | `services/dependency_manager.py` |
| 内存精简软件检测 | 检测 GlassWire 等会引发系统崩溃的驱动，启动时告警一次 | `services/mem_reduct_detect.py` |
| 文件日志兜底 | 即使 `AutomationController` 未初始化也保证 `data/logs/auto_runner.log` 有 handler | `services/logging_setup.py` |

---

## 2. `settings/`：配置、路径与自动发现

### 2.1 `paths.py` —— 唯一路径来源

`BASE_DIR = Path(__file__).resolve().parents[3]`（`settings/paths.py` → `settings` → `game_auto` → `src` → 仓库根）。
所有路径都由它推导，禁止在业务代码里写盘符。

| 常量 | 值（相对仓库根） | 用途 |
|---|---|---|
| `APP_CONFIG_PATH` | `app_config.json` | 项目级配置 |
| `DATA_DIR` | `data/` | 全部运行时数据 |
| `LOG_DIR` / `LOG_FILE` | `data/logs/`、`data/logs/auto_runner.log` | 主日志 |
| `WATCHDOG_MAIN_LOG_FILE` | `data/logs/watchdog_main_thread.log` | 主线程卡死栈 |
| `WATCHDOG_TASK_LOG_FILE` | `data/logs/watchdog_task_heartbeat.log` | 任务线程卡死栈 |
| `WORKFLOW_DB_PATH` | `data/workflow.sqlite3` | SQLite（WAL） |
| `FLOW_CONFIG_PATH` | `flow_configs.json` | 本地视觉流程（不入库） |
| `FLOW_CONFIG_EXAMPLE_PATH` | `flow_configs.example.json` | 首次运行复制源 |
| `TEMPLATES_DIR` | `assets/templates/` | 图像模板 |
| `CLICK_SEQUENCES_DIR` | `assets/click_sequences/` | 点击序列 JSON |
| `ARTIFACTS_DIR` | `data/artifacts/` | 失败截图/验证图/热键截图 |
| `CACHE_DIR` | `data/cache/` | 接口缓存、配置备份、月度重跑队列 |
| `SCRIPT_TOOLS_DEFAULT_DIR` | `data/script_tools/` | 第三方脚本默认安装根 |
| `ENDFIELD_SKLAND_CACHE` / `WUWA_DAILY_CACHE` / `GAME_ACTIVITIES_CACHE` | `data/cache/*.json` | 各页面即时展示缓存 |
| `FLOW_CONFIG_LOCK` | `threading.Lock` | flow_configs 读改写互斥 |

两个测试隔离函数（`data/` 写入守卫）：

```python
is_test_process()        # pytest / GAMEAUTO_TEST_MODE / tests/suite_*.py 三路识别
is_production_data_path(p)  # p 是否位于 <仓库>/data 下
```

写入方按 `if is_test_process() and is_production_data_path(目标): 跳过` 使用，防止套件假数据污染生产库。

**模板路径一律锚到 `BASE_DIR`，不许依赖进程 CWD**（2026-12-15）：`flow_configs` 里的相对模板路径由 `foreground_flow_runner._normalize_flow_paths` → `_anchor_step_templates(step)` 在加载期换成绝对路径；**嵌套子步骤**（如 `nshm_daily` 的 `step.youli`）不在 `steps[]` 里，要调用方自己过一遍。启动器 `cd /d "%PROJECT_DIR%"` 把 CWD 定在仓库**上一级**，任何裸相对路径都会判否——`nshm_youli` 的任务标记模板就因此误报过 9 次「模板文件不存在」，模板通道一天没成功过。新模板字段要同步 `flow_config_schema.TEMPLATE_KEYS`（校验器据此报"图不在"）。

`ensure_flow_config_path()`：本地 `flow_configs.json` 缺失时从 example 复制，不覆盖已有文件。

### 2.2 `manager.py` —— `app_config.json` 唯一读写入口

数据流：`load()`（磁盘 → 合并默认值 → 剔除退役方案 → DPAPI 解密 → 深拷贝返回）→ 调用方修改 →
`update_config(mutator)` / `update_*`（锁内读改写）→ `save()`（规范化 → 备份 → 原子写 → 加密落盘）。

| 函数/机制 | 说明 |
|---|---|
| `load(force=False)` | 模块级缓存；返回深拷贝，调用方改返回值不影响缓存 |
| `save(config)` | 先写 `.bak`（当前磁盘内容的加密副本），再 `atomic_write_json` |
| `update_config(mutator)` | 复合读改写唯一正确姿势；`mutator` 直接改传入 dict |
| `atomic_write_json(path, data)` | 临时文件 + `fsync` + `os.replace`，`PermissionError` 重试 3 次；写 `app_config.json` 时自动加密敏感字段 |
| `_walk_encrypt/_walk_decrypt` | 递归识别敏感键（cookie/token/password/api_key 等），DPAPI 加密为 `dpapi:` 前缀 |
| `_merge_defaults` | 默认值 + 用户覆盖；list 整体覆盖（后续 `launcher_options` 按 name 单独补齐） |
| `_read_backup_raw` | 主文件损坏时从 `.bak` 恢复并回写，避免凭据永久丢失 |
| `update_app_order/upsert_app/remove_app/update_qbittorrent/update_script_tools_config/update_log_config/update_global/update_disk_scan_overrides` | 常用单段写入口 |
| `is_setup_completed/mark_setup_completed` | 首次启动向导门控 |

**禁止**：`cfg = load(); cfg[...] = ...; save(cfg)` 两段式；绕过 manager 直接 `atomic_write_json(APP_CONFIG_PATH, ...)`。

### 2.3 `defaults.py` —— 默认值由注册表生成

| 变量 | 来源 |
|---|---|
| `DEFAULT_APP_ORDER` | `[p.app_key for p in iter_profiles()]`（按 `order`） |
| `APP_KEY_ALIASES` | `games.registry.aliases_map()` |
| `GAME_KEYS` | `game_key → display_name` |
| `APP_KEY_TO_GAME_KEY` / `GAME_KEY_TO_SIGN_SECTION` | 注册表互转表 |
| `DEFAULT_APPS` | 每个档案的 `default_app` 深拷贝 |
| `DEFAULT_QBITTORRENT` / `DEFAULT_SCRIPT_TOOLS` | 全局默认 |
| `DEFAULT_BAIJING_CAT_EXCHANGE` / `DEFAULT_NIKKI_CRYSTAL_EXCHANGE` / `DEFAULT_NIKKI_RESONANCE_SHOP` | 月度采购清单默认值 |
| `DEFAULT_GAME_SHOT` | 全局热键截图默认值 |
| `prune_retired_launcher_options(config)` | 剔除"已退役且 launcher 为空"的方案，幂等；填过路径的保留 |

### 2.4 `discovery.py` —— 路径自动发现（四层瀑布）

任务启动前 `prepare_app_for_runtime(app_key, script_choice, logger)` 自动找出并验证：
启动器/脚本 exe、游戏进程名、日志目录。解析顺序（可靠性递减）：

1. 配置里已有且文件存在的路径（含版本目录迁移：`1.1.1.7 → 1.1.1.8`）；
2. `apps.<key>._discovery` 隐藏缓存；
3. 目标进程正在运行时抓真实 exe 路径（最准）；
4. 限深全盘搜索（`FILE_SEARCH_DEPTH=4`，跳过 `.git/.venv/node_modules`），未命中负缓存 600s。

结果写回 `app_config.json` 的 `_discovery` 键；`apply_runtime_discovery()` 在配置加载时把缓存回填到
正式字段（`launcher` / `game.process_name` / `log_dir`）。任务实际跑起来后
`remember_process_snapshot()` 用真实进程名/exe 回写，越用越准。

包装器识别：`WRAPPER_PROCESS_NAMES = {cmd, conhost, explorer, powershell, pwsh, python, pythonw}`——
这些外壳进程绝不会被缓存成"脚本进程"，否则后续进程匹配/清理全部错位。

### 2.5 `settings/__init__.py` —— 运行时配置合并

`apply_runtime_config(config)` 是"模板 + 用户配置 + 插件任务"的汇合点：

1. 深拷贝配置，`prune_retired_launcher_options`；
2. `apply_runtime_discovery` 回填缓存；
3. 补入 `DEFAULT_APPS` 中缺失的新游戏，并追加到 `app_order`；
4. `launcher_options` 按 `name` 合并模板新增项；
5. `merge_launch_apps` 注入 4 个独立虚拟任务（XM/CJ/Wool/Qoder）并过滤已删任务；
6. **原地** `clear() + update()` 更新模块级 `APPS/QBITTORRENT/SCRIPT_TOOLS`（老式直接引用在迁移期内仍可见新内容，所以不能换对象）。

`refresh_runtime_config(force=False)` 在任务启动、配置保存后调用。
注意：`settings` 包导入时就会执行一次 `refresh_runtime_config()`。

并发口径（2026-12-12）：`apply_runtime_config` 与 `refresh_runtime_config`（含 `cm.load`）全程持
模块级 `_RUNTIME_LOCK`，GUI / WebUI / 任务线程的刷新被串行化；读方不要再用
`from ..settings import APPS`，统一走 `get_apps()` / `get_app_order()` / `get_app_config()`
在锁内取快照（`get_app_display_name` / `get_script_display_name` / `resolve_app_key` 同样锁内读）。

---

## 3. `games/`：插件式游戏档案

### 3.1 `GameProfile`（`games/base.py`）

一个 frozen dataclass，只描述"这个游戏是谁"，不含玩法实现。字段按用途分组：

| 组 | 字段 | 说明 |
|---|---|---|
| 身份 | `game_key` / `app_key` / `display_name` / `order` / `aliases` | `app_key` 大驼峰，`game_key` 小写；别名用于 CLI/历史 key |
| 签到 | `sign_section` | `app_config` 顶层节名（`mihoyo_sign` / `wuwa_kujiequ` / `tajiduo_sign` / `skendfield_sign`） |
| 默认配置 | `default_app` | `DEFAULT_APPS` 单项 |
| 日常进度 | `daily_tool` / `daily_parser` / `daily_merge` / `verify_augment` / `verify_scripts` | 延迟引用 `"module:function"`，由 `load_ref` 每次重新 getattr（便于打桩）；当日无日志就不出卡片，不做占位 |
| 调度 | `monthly_flow` / `monthly_label` / `update_window` / `update_key` / `progress_hint` | 月度流程 key、公告 key、维护兜底窗口 |
| 呈现/配置 | `view_key` / `hint` / `supports_stamina` / `script_tools` / `retired_launcher_options` | QML 专项视图、刷本配置适配器、脚本工具元数据 |
| 磁盘 | `disk_root_up_levels` | 从 exe 上溯几层是安装根 |

辅助方法：

| 方法 | 作用 |
|---|---|
| `latest_daily_log()` | `load_ref(daily_parser)()`，无解析器返回 None |
| `daily_merger()` | `load_ref(daily_merge)`，缺省 `merge_replace_daily_log` |
| `augment_verify(data, load_api_tasks, logger)` | 复核前并入 API 关键任务；返回 True 表示保持原判 |
| `build_progress_hint(logger)` | 维护/更新中快速跳过提示 |

`ScriptToolSpec` 描述第三方脚本的版本检测与安装元数据：
`label` / `repo` / `option_name` / `pyappify` / `version_file` / `trust_exe_version` /
`trust_dir_version` / `git_commit_date` / `tool_key` / `asset_patterns` / `launcher_name`。
版本检测的本地来源策略是"每个工具只认自更新后仍然可信的来源，全部落空 = 未知，绝不拿目录名凑数"。

### 3.2 `registry.py` —— 自动发现

- 每个 `games/<game>.py` 模块在导入时构造 `PROFILE` 并 `register(PROFILE)`；
- 首次访问时 `pkgutil.iter_modules` 扫描 `games` 包所有非下划线模块（排除 `base`/`registry`）；
- 导入失败会回滚 `_LOADED` 标记并抛错，下次访问重试（不会半初始化后永久静默）；
- `_build_lookup()` 把 `game_key` / `app_key` / 小写 `app_key` / `display_name` / 所有别名都映射到档案；
- 对外 API：`get_profile` / `iter_profiles` / `app_keys` / `game_keys` / `aliases_map` /
  `app_key_to_game_key` / `game_key_to_app_key` / `game_key_to_sign_section` /
  `game_key_display_names` / `view_keys` / `resolve_app_key` / `resolve_game_key`。

### 3.3 当前注册档案（13 个，实测）

| order | app_key | game_key | 显示名 | 签到节 | view_key | 月度流程 | 日常工具 | 脚本工具 |
|---|---|---|---|---|---|---|---|---|
| 0 | `GenshinImpact` | `genshin` | 原神 | `mihoyo_sign` | — | `GENSHIN_MONTHLY` | BetterGI | bettergi |
| 1 | `HonkaiStarRail` | `honkai_sr` | 崩坏：星穹铁道 | `mihoyo_sign` | — | `HSR_MONTHLY` | March7th | sr-one-dragon / march7th |
| 2 | `ZenlessZoneZero` | `zzz` | 绝区零 | `mihoyo_sign` | — | `ZZZ_MONTHLY` | OneDragon | zzz-one-dragon / script-chainer |
| 3 | `WutheringWaves` | `wuwa` | 鸣潮 | `wuwa_kujiequ` | `wuwa` | — | ok-ww | ok-ww |
| 4 | `ArknightsEndfield` | `endfield` | 终末地 | `skendfield_sign` | `endfield_center` | — | ok-ef | ok-ef |
| 5 | `NevernessToEverness` | `nte` | 异环 | `tajiduo_sign` | `tajiduo` | `NTE_MONTHLY` | ok-nte | ok-nte |
| 6 | `InfinityNikki` | `nikki` | 无限暖暖 | — | — | — | whimbox | whimbox |
| 7 | `BaiJing` | `baijing` | 白荆回廊 | — | — | — | — | — |
| 8 | `NexusAnima` | `nexus_anima` | 因缘精灵 | — | — | — | — | — |
| 9 | `AzurPromilia` | `azur_promilia` | 蓝色星原：旅谣 | — | — | `AZUR_MONTHLY` | ok-ap | ok-ap |
| 10 | `PetitPlanet` | `petit_planet` | 星布谷地 | — | — | — | — | — |
| 11 | `Nshm` | `nshm` | 逆水寒手游 | — | — | — | — | — |
| 12 | `SilverPalace` | `silver_palace` | 白银之城 | — | — | — | — | — |

维护窗口兜底：`wuwa 04:00-11:00`、`nte 06:00-11:00`、`nikki 10:00-11:00`；
其余游戏只靠官方公告（`update_key`）判定维护。

### 3.4 新增一个游戏

1. 在 `src/game_auto/games/` 新建 `<game>.py`：构造 `GameProfile`，末尾 `register(PROFILE)`；
2. 需要日常日志时，在 `services/` 加解析器，档案里写 `daily_parser="module:function"`；
3. 需要自定义合并/复核时，在同模块写函数并填 `daily_merge` / `verify_augment`；
4. 第三方脚本元数据填 `script_tools`（`ScriptToolSpec`）；
5. 脚本是**独立 ok-script 工程**（没有可双击的 exe，如 ok-hna / ok-sp）时改填
   `module_script=ModuleScriptSpec(label=...)`，并把脚本名**同时**加进
   `automation_controller._module_mode_active` 与 `task_batch_runner._is_module_mode`
   两处白名单（漏一处 module 模式静默失效，落回裸启动链路）；
6. 如需月度流程，在 `flow_configs.example.json` 加 flow 并填 `monthly_flow`；
7. **不要**再改 `settings/defaults.py`、`task_batch_runner.py`、`game_update_calendar.py` 的映射表。

注意：`games/*.py` 在 `settings` 包初始化期间被扫描，**禁止顶层 import `settings`**（会拿到半初始化的 `DEFAULT_APPS`）。

---

## 4. `storage/workflow_db.py`：SQLite 数据访问层

`WorkflowDB` 使用 WAL 模式；`_connect()` 是 `@contextmanager`（自动 commit/close，防连接泄漏）。
库文件在 `data/workflow.sqlite3`，`storage/` 目录只放代码。

| 表 | 用途 | 关键方法 |
|---|---|---|
| `workflows` / `steps` | 流程定义与步骤 | `upsert_workflow` / `replace_steps` / `get_workflow_by_name` / `get_steps` |
| `image_templates` | 模板元数据 | `upsert_image_template` |
| `resolution_profiles` | 分辨率档案 | `upsert_resolution_profile` |
| `workflow_runs` | 流程运行历史 | `start_workflow_run` / `finish_workflow_run` |
| `app_launch_preferences` | 每应用启动偏好/脚本方案 | `save_app_launch_preference` / `get_app_launch_preference` |
| `task_meta` | 通用 key-value（今日标记、月度/周常门控） | `set_task_meta` / `get_task_meta` |
| `credentials` | DPAPI 密文凭据（`dpapi:` 前缀） | `set_credential` / `get_credential` / `get_credential_section` |
| `gacha_imports` | 抽卡导入批次 | `start_gacha_import` / `get_latest_gacha_import` |
| `gacha_records` | 抽卡记录（业务键去重） | `upsert_gacha_records` / `get_gacha_records` / `migrate_gacha_uid` |
| `flow_failures` | 结构化失败记录（步骤/截图/OCR） | `record_flow_failure` / `query_flow_failures` / `summarize_flow_failures` |
| `daily_progress` | 每日任务进度（tracker 建表） | 由 `services/daily_progress_tracker.py` 使用 |
| `daily_progress_errors` | 游戏级查询错误 | 同上 |

其他关键点：

- `purge_old_flow_failures` / `delete_flow_failures_by_hwnd` 支持失败记录清理；
- `set_task_meta` 内置"测试进程写生产库"守卫；
- 抽卡 UID 迁移（`migrate_gacha_uid`）用于合并临时 UID 的导入记录。

---

## 5. 配置分层与优先级

| 文件 | 谁写 | 谁读 | 是否入库 |
|---|---|---|---|
| `app_config.json` | GUI 设置页、`settings.manager`、脚本安装器、签到状态回写 | 全项目 | 否（首启从 example 复制） |
| `flow_configs.json` | GUI 羊毛开关、WebUI、手工编辑 | `foreground_flow_runner`、`background_template_runner` | 否（example 入库） |
| `data/workflow.sqlite3` | 进度、凭据、抽卡、偏好、失败记录 | 各页面/批次/统计 | 否 |
| `assets/templates/*.png` | 人工裁图 | 视觉流程 | 是 |
| `assets/click_sequences/*.json` | 录制器 | 回放器 | 是（受保护序列有备份） |

优先级：**代码默认值 < `app_config.json` 用户覆盖 < `_discovery` 自动发现回写 < 运行时显式参数**。
其中路径发现只在字段为空/失效时才写回；用户填过的路径不会被覆盖。

> AI生成
