# Game Auto Code Wiki

> 代码级项目百科：从入口、分层、关键类/函数到依赖与运行方式。
> 与用户向的 [README](../../README.md)、全景说明 [项目说明文档](../项目说明文档.md)、
> 开发约定 [conventions/](../conventions/) 互补；本目录只讲"代码怎么组织、为什么这样组织"。

- 生成日期：2026-12-12（按当时工作区代码逐文件核对）；2026-12-21 做过一次断层补齐（新增模块/流程/套件）
- 适用版本：`master` 工作区
- 代码规模与各类清单条数：**本目录不写死**，一律看
  [项目说明文档 §16](../项目说明文档.md) 的实时统计块（由 `tools/docs_stats.py` 从代码算出，
  `tests/suite_docs_stats.py` 是漂移闸门）
- 技术栈：Python 3.13（Windows）· PySide6 + QML + PyHuskarUI · FastAPI WebUI · OpenCV + onnxocr PP-OCRv6 · SQLite(WAL) · Win32 API

---

## 1. 阅读路径

| 你的目标 | 建议顺序 |
|---|---|
| 第一次接触项目 | [01 架构总览](01-architecture.md) → [02 入口/配置/数据](02-entry-config-data.md) → [08 运行与测试](08-run-test-ops.md) |
| 改执行链、加游戏流程 | 01 → [03 编排执行层](03-runtime-orchestration.md) → [04 服务层](04-services.md) → [07 依赖关系](07-dependencies.md) |
| 改 UI / WebUI | 01 → [06 UI 层](06-ui.md) → 03（运行态事件） |
| 接新游戏/新客户端 | [02](02-entry-config-data.md)（GameProfile）→ [05 客户端与抽卡](05-clients-gacha.md) → 03 |
| 查某个文件干什么 | [09 文件索引](09-file-index.md) |

## 2. 文档索引

| 分篇 | 内容 |
|---|---|
| [01-architecture.md](01-architecture.md) | 分层架构、启动时序、一条龙数据流、线程模型、关键不变量与架构决策 |
| [02-entry-config-data.md](02-entry-config-data.md) | 入口层、`settings/`、`games/` 插件注册表、`storage/`、配置分层 |
| [03-runtime-orchestration.md](03-runtime-orchestration.md) | 批次编排、进程管家、视觉流程引擎、OCR 底座、日志监控、月度/羊毛/启动器业务 |
| [04-services.md](04-services.md) | 进度落库与判定、签到调度、日志解析器、更新日历、依赖/锁/看门狗、脚本管理、邮件、凭据 |
| [05-clients-gacha.md](05-clients-gacha.md) | 米游社/库街区/塔吉多/森空岛等客户端、每日进度 API、抽卡导入/分析与 `WorkflowDB` 交互 |
| [06-ui.md](06-ui.md) | QML 主窗、UiBridge/mixin/backend、视图懒加载与回收、主题、FastAPI WebUI、Flet 遗留 |
| [07-dependencies.md](07-dependencies.md) | 模块依赖矩阵、分层规则与已知反向依赖、第三方依赖、vendored 组件 |
| [08-run-test-ops.md](08-run-test-ops.md) | 安装、启动、配置、测试分档、静态检查、诊断工具、日志与故障排查 |
| [09-file-index.md](09-file-index.md) | `src/` 全量文件一句话索引 + `tests/tools/scripts/assets` 概览 |

## 3. 一分钟看懂项目

Game Auto 是 Windows 上的**游戏自动化编排器**：它自己不实现游戏脚本，而是按用户配置的顺序
拉起第三方脚本（BetterGI / March7th / OneDragon / ok-ww / ok-ef / ok-nte / whimbox / ok-ap / ok-hna），
补齐它们不做的部分——启动前签到、每日进度判定、月度商店采购、失败取证与重试——并提供
QML 桌面 GUI、CLI 与 Web 远程面板。

```mermaid
flowchart TB
    subgraph Entry["入口层"]
        BAT["scripts/start/*.bat<br/>UAC 自提权 + PYTHONPATH=src"]
        GUI["app/gui.py<br/>QApplication + HusApp + QML"]
        CLI["app/cli.py<br/>命令行一条龙"]
    end

    subgraph UI["UI 层 ui/"]
        BRIDGE["UiBridge<br/>属性/信号/事件总线"]
        VIEWS["bridge_views<br/>视图 mixin/@Slot 实现"]
        BACKENDS["bridge_backends<br/>领域后端"]
        QML["qml/Main.qml<br/>14 个视图 Loader"]
        WEBUI["webui/<br/>FastAPI :60171"]
    end

    subgraph Runtime["编排执行层 runtime/"]
        BATCH["task_batch_runner<br/>批次大脑"]
        CTRL["automation_controller<br/>进程管家"]
        FLOW["foreground_flow_runner<br/>模板+OCR 流程引擎"]
        OCR["ocr_click_tester / flow_vision<br/>WGC + onnxocr"]
        MON["日志监控器 × 4"]
        BG["background_template_runner<br/>月度/周常/羊毛"]
    end

    subgraph Service["服务层 services/"]
        TRACK["daily_progress_tracker"]
        SIGN["startup_sign_runner"]
        PARSE["日志解析器 × 8"]
        CAL["game_update_calendar"]
        DEP["dependency_manager / instance_lock"]
        WATCH["hang / task heartbeat watchdog"]
    end

    subgraph Domain["领域层"]
        GAMES["games/<br/>GameProfile 插件注册表"]
        CLIENTS["clients/<br/>米游社/库街区/塔吉多/森空岛"]
        GACHA["gacha/<br/>导入·分析·hub"]
        STORE["storage/workflow_db<br/>SQLite WAL"]
        SET["settings/<br/>配置·路径·自动发现"]
    end

    BAT --> GUI --> BRIDGE
    BAT --> CLI
    BRIDGE --> VIEWS --> BATCH
    VIEWS --> BACKENDS
    BRIDGE --> QML
    WEBUI --> BATCH
    BATCH --> CTRL --> FLOW --> OCR
    BATCH --> MON
    BATCH --> BG --> FLOW
    BATCH --> SIGN
    BATCH --> TRACK
    BATCH --> PARSE
    BATCH --> CAL
    SIGN --> CLIENTS
    TRACK --> STORE
    GACHA --> STORE
    BACKENDS --> GACHA
    GAMES --> SET
    SET --> STORE
    GUI --> DEP
    GUI --> WATCH
```

## 4. 术语表

| 术语 | 含义 | 代码位置 |
|---|---|---|
| `app_key` | 大驼峰应用标识，配置与任务顺序使用（`GenshinImpact`、`WutheringWaves`） | `games/<game>.py` 的 `GameProfile.app_key` |
| `game_key` | 小写领域标识，进度库/解析器/统计使用（`genshin`、`wuwa`） | `GameProfile.game_key`；互转见 `settings/defaults.py` |
| 游戏档案 | 一个游戏的静态元数据：身份、默认配置、日志解析/合并、月度流程、视图 key | `games/base.py` 的 `GameProfile` |
| 一条龙 / 批次 | 按 `app_order` 串行执行一批任务的主流程 | `runtime/task_batch_runner.run_task_batch` |
| 独立虚拟任务 | 不是真实游戏、但参与排序的任务：`XMFlow`/`CJFlow`/`WoolFlow`/`QoderFlow` | `services/launch_task_catalog.py` |
| flow / 流程 | `flow_configs.json` 里一条可视化流程（`XM`、`ZZZ_MONTHLY`…），由 steps 组成 | `runtime/foreground_flow_runner.run_flow` |
| 月度/周常/版本周期流程 | 日常跑完后自动补跑的门控流程 | `runtime/background_template_runner.py` |
| 门控 key | 记在 `task_meta` 表里防重复执行的键（`monthly_flow:X`、`weekly_flow:X`） | `storage/workflow_db.set_task_meta` |
| 每日进度 | `daily_progress` 表按游戏/任务记录当日状态，四态判定 `completion_state` | `services/daily_progress_tracker.py` |
| 签到双写 | 签到结果同时写 tracker（`sign_` 任务）和 `app_config` 的 `last_sign_*` | `services/startup_sign_runner.py` |
| `_discovery` | `app_config` 每个应用下的隐藏缓存键，保存自动发现的 exe/日志目录 | `settings/discovery.py` |
| `module_mode` | ok-ww / ok-hna 的常驻 headless runner 链路，替代拉起 exe | `runtime/okww_module_session.py` |
| 看门狗 | 主线程 / 任务线程心跳监控，超时 dump 全线程栈并止损 | `services/hang_watchdog.py`、`task_heartbeat_watchdog.py` |
| 收尾三件套 | 邮件、自动关机、UI 状态复位，必须在 `finally` 执行 | `ui/bridge_views/automation.py` |

## 5. 文档维护约定

- 代码改动影响模块边界、入口、配置键、依赖或运行方式时，同步更新对应分篇；只改实现细节不必动。
- 文中路径均相对仓库根或 `src/game_auto/`，不写本机绝对路径（与 `docs/conventions/01-workflow.md` 一致）。
- 数字（套件数、流程数、视图数、行数）易漂移：**正文不写死**，引用
  [项目说明文档 §16](../项目说明文档.md) 或直接引用清单文件（`tests/ci_suites.txt`、
  `flow_configs.example.json`）；需要更新就 `python tools/docs_stats.py --write`。
- 每次改动仍按仓库约定在 [docs/changelog.md](../changelog.md) 追加一行。

> AI生成
