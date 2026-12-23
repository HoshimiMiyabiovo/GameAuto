# 01 · 整体架构

## 1. 分层与职责

| 层 | 包 | 职责 | 不做什么 |
|---|---|---|---|
| 入口层 | `app/`、`scripts/` | 提权、单实例检查、依赖自检、组装 Qt/CLI、退出清理 | 不写业务判定 |
| UI 层 | `ui/` | QML 属性/信号、视图 @Slot、WebUI 路由、主题与日志转发 | 不直接做进程/流程编排 |
| 编排执行层 | `runtime/` | 批次调度、进程与窗口管理、模板/OCR 流程、日志监控、月度/羊毛业务 | 不直接读写 Qt 对象 |
| 服务层 | `services/` | 每日进度、签到调度、日志解析、更新日历、依赖/锁/看门狗、脚本管理、邮件 | 不依赖 `ui/`、`runtime/`（个别历史反向依赖见 07） |
| 游戏档案层 | `games/` | 每个游戏的静态元数据与延迟引用 | 不含玩法实现 |
| 客户端层 | `clients/` | 官方/社区 HTTP 接口、签到、每日数据 | 不落 UI 状态 |
| 数据与配置层 | `storage/`、`settings/` | SQLite 访问、配置读写、路径常量、路径自动发现 | 不含业务判定 |
| 抽卡领域 | `gacha/` | 多游戏抽卡导入、分析、统一 hub payload | 不直接画 UI |
| 本地控制面 | `agent/` | MCP / CLI / 回环 HTTP 网关：查状态日志、启停批次、暂停/跳过、截图/OCR、租约下点击按键 | 默认关闭；不直接碰 Qt 对象（经 `host.py` 转调既有 slot） |

包代码在 `src/game_auto/`（src 布局）；`assets/`、`data/`、`docs/`、`tests/`、`tools/`、`scripts/` 在仓库根。

## 2. GUI 启动时序

```mermaid
sequenceDiagram
    participant BAT as start_gui_admin.bat
    participant OS as Windows/UAC
    participant GUI as app.gui.main
    participant QML as QQmlApplicationEngine
    participant BR as UiBridge
    participant BG as 后台线程
    participant AG as agent.gateway（回环）

    BAT->>OS: net session 检测 → Start-Process -Verb RunAs
    OS->>GUI: 管理员权限 python -m game_auto.app.gui
    GUI->>GUI: logging.basicConfig
    GUI->>GUI: acquire_instance_lock()（msvcrt 文件锁）
    alt 已有实例
        GUI-->>OS: MessageBox 提示并退出
    end
    GUI->>GUI: warn_once_at_startup（内存精简软件检测）
    GUI->>GUI: ensure_file_log_handler()
    GUI->>BG: run_full_dependency_check（daemon）
    GUI->>QML: QApplication + HusApp.initialize
    GUI->>BG: HangWatchdog + QTimer(2s) 心跳
    GUI->>QML: addImportPath(PySide6/qml) + QtQuick.Dialogs 预热
    GUI->>BR: UiBridge() → rootContext "bridge"
    GUI->>BG: GameShotService（1.5s 后启动热键）
    GUI->>BG: WebUI（5s 后，仅已设置账号）
    GUI->>AG: QTimer(6s) → start_agent_gateway(bridge)（仅 agent.enabled=true）
    GUI->>BR: UILogHandler 挂到 GameAutomation logger
    GUI->>QML: apply_tokens_to_engine + load(Main.qml)
    GUI->>BR: 未完成 setup → currentView="setup_wizard"
    GUI->>BG: 3s 后读取依赖检测结果并 toast
    QML-->>GUI: app.exec()
    GUI->>GUI: aboutToQuit → _cleanup_on_quit
    GUI->>AG: stop_agent_gateway()（停网关 + 删运行时发现文件）
    GUI->>OS: os._exit(exit_code)
```

关键点：

- **必须管理员**：目标游戏与反作弊常为提权进程，普通权限的 `SendInput/PostMessage` 会被 UIPI 静默拦截。
- **QML 初始化内联在 `app/gui.py`**：`python -m` 跨模块导入链会导致 QML 资源加载异常，`ui/main_window.py` 仅作参考实现。
- **`os._exit` 是刻意设计**：daemon 线程（requests/psutil/sqlite）和 subprocess 可能持有 console handle，正常退出会卡住终端；因此所有清理（停任务、等日报、回收 module runner、释放实例锁、复位 topmost、停 QueueListener）都在 `_cleanup_on_quit` 中显式执行。
- **退出等待有界**：后台任务最多等 8s，日报线程最多等 150s，避免关机丢日报。
- **Agent 控制面默认关闭**：`agent.enabled=false` 时根本不启网关；开启时只绑 `127.0.0.1`、
  每请求一次性 Bearer token、权限分档 + 审计 JSONL，模块分工与路由见
  [../agent/README.md](../agent/README.md)。重启走 `agent_reload_requested` → 换进程，
  代码/QML 改动不靠热重载生效。

CLI 路径（`app/cli.py`）更短：自提权 → 实例锁 → 依赖检查 → `AutomationController` →
读取已保存任务或交互选择 → `run_task_batch` → MessageBox 报告 → `finally` 清理键盘监听并刷日志。

## 3. 一条龙的完整数据流

```mermaid
flowchart TB
    A["UI/CLI/WebUI 发起"] --> B["UiBridge.startAutomation<br/>同步占位 _is_running"]
    B --> C["BatchRunner.run<br/>services/automation_batch.py"]
    C --> D["维护预检 split_maintenance_targets<br/>维护中的游戏剔除并排队"]
    D --> E["run_task_batch"]
    E --> F["run_startup_sign_tasks<br/>米游社/库街区/塔吉多/森空岛"]
    F --> G{"逐任务循环"}
    G --> H["今日已完成跳过<br/>_is_game_script_done_today"]
    H --> I["_run_single_task"]
    I --> J["standalone：background runner"]
    I --> K["ok 系：run_ok_script_once + 日志监控"]
    I --> L["常规：controller.execute_task"]
    L --> M["清理残留 → prelaunch → 拉脚本 → _monitor_game"]
    J --> N["事后判定"]
    K --> N
    M --> N
    N --> O["_apply_bettergi_verdict<br/>_apply_starrail_score_verdict<br/>_apply_zzz_activity_verdict"]
    O --> P["_verify_script_log_result<br/>success→failed 单向改判"]
    P --> Q["record_script_run / record_task 落库"]
    Q --> R["_auto_query_daily_progress<br/>便笺 API 补数"]
    R --> S["月度/周常/版本周期钩子"]
    S --> G
    G --> T["失败统一 8s 后重试一次"]
    T --> U["finally：日报 → 关机 → UI 复位"]
```

**收尾兜底铁律**：邮件、自动关机、每日进度刷新、WebUI 状态复位全部在
`ui/bridge_views/automation.py:_run_automation_backend` 的 `finally` 里。任何任务内未捕获异常
都会穿透 `run_task_batch`，收尾不能依赖 `try` 主体。

2026-12-12 起分工调整：批次编排（维护预检 / 队列 / 执行 / 异常收集）下沉到
`services/automation_batch.py`，日报与关机的状态机下沉到 `services/post_run.py`；
桥接层只把 observer 事件翻成 QML/WebUI 动作，WebUI `/run` 与 CLI 复用同一份服务
（此前 WebUI 没有预检、CLI 既无预检也无日报/关机）。

2026-12-12 再补齐预检的"排队"半边：due 计算与 `update_retries.json` 读改写搬到
`services/update_retry_queue.py`，三个入口各自注入 `make_preflight_scheduler()`
（此前只有 GUI 宿主会排队，WebUI/CLI 把维护中的游戏剔除后不落队列）。到点起批
仍由常开 GUI 的 30s 定时器负责，WebUI/CLI 只负责写队列。

## 4. 线程模型

| 线程/执行体 | 创建位置 | 生命周期 | 说明 |
|---|---|---|---|
| Qt 主线程 | `QApplication.exec()` | 进程级 | QML 渲染、`UiBridge` 属性更新、30s 调度 QTimer |
| 批处理线程 | `startAutomation` 里的 `threading.Thread(daemon=True)` | 单批 | 跑 `run_task_batch`，通过 Qt 信号回主线程更新 UI |
| 任务监控线程 | `automation_controller._monitor_game` 所在线程（即批处理线程） | 单任务 | 轮询进程/窗口/日志；挂载任务心跳 |
| 日志 QueueListener | `_rebuild_log_queue` | 进程级 | 唯一写盘/转发消费线程，业务线程只入队 |
| 日志哨兵 | `_ensure_log_guard` | 进程级 | 消费线程死亡时自动重挂，防日志静默断流 |
| HangWatchdog | `app/gui.py` | 进程级 | 主线程 2s 心跳，>15s 无心跳 dump 全线程栈 |
| TaskHeartbeatWatchdog | `AutomationController.__init__` | 单任务 | 默认 600s 无心跳 → dump + 止损回调杀进程树 |
| WebUI uvicorn | `start_webui_background` | 进程级 | 仅 `127.0.0.1:60171`，daemon |
| GameShotService | `app/gui.py` 延迟 1.5s | 进程级 | pynput 低级键盘钩子 + WGC 截图 |
| 各日志监控器 | `start_*_log_monitor` | 单任务 | 偏移量增量读日志，daemon |
| 备份/预取线程 | `UiBridge.__init__` | 进程级 | 更新日历、脚本版本、活动提醒 |

跨线程更新 UI 一律走 `emit_event` → Qt `uiEvent` 信号（QueuedConnection），后台线程不直接碰 QML 对象。

## 5. 关键不变量（改代码前先确认）

| 不变量 | 原因 | 代码锚点 |
|---|---|---|
| 单实例运行 | 多开会竞争日志、进程与游戏窗口 | `services/instance_lock.acquire_instance_lock` |
| 启动只检查依赖、不安装 | 避免提权进程执行任意包安装 | `services/dependency_manager.run_full_dependency_check` |
| `app_config.json` 读改写必须走 `settings.manager` 锁内入口 | 防跨线程/跨进程后写覆盖先写 | `manager.update_config` / `update_*` |
| `flow_configs.json` 读改写持 `FLOW_CONFIG_LOCK` | GUI 与 WebUI 并发写 | `settings/paths.py` |
| `pyautogui` 点击必须经 `_pyautogui_click_guarded` | 角落 FailSafe 转成可收口异常 | `runtime/foreground_flow_runner.py` |
| 窗口不可用时 OCR 绝不回退全屏 | 防误识别桌面/日志文字 | `runtime/ocr_click_tester._ensure_window_region` |
| 日志不得写完整 cookie/token | 泄露面 | `docs/conventions/01-workflow.md` |
| 判定任务名必须与数据源逐字一致 | 否则 `completion_state` 永远 unknown | `services/daily_progress_tracker.py` |
| 计数型任务 `extra` 必须带 `current/total` | 进度百分比来源 | 同上 |
| `@Slot` 带返回值必须写 `result=` | 否则 QML 拿到 undefined 且不报错 | `docs/conventions/03-ui-qml.md` |
| 测试进程不写生产库 | 套件假数据污染日报/失败记录 | `settings/paths.is_test_process` + `is_production_data_path` |
| 配置内容不作为回归断言 | 配置是运行时数据，随时会改 | `docs/conventions/01-workflow.md` |
| 收尾必须在 `finally` | 异常穿透会漏发邮件/漏关机 | `ui/bridge_views/automation.py` |
| 任务级看门狗只置 `watchdog_aborted_task` | 写 `stop_current_task` 会让整批静默中止 | `AutomationController._task_abort_requested` |

## 6. 架构决策记录（精简）

| 决策 | 理由 | 代价/边界 |
|---|---|---|
| 采用 src 布局 + `PYTHONPATH=src` | 避免仓库根被 Python 包名污染， pytest 用 `pythonpath=["src"]` | 直接 `python src/...` 跑不起来，必须走启动脚本或 `-m` |
| QML + PyHuskarUI 作为默认 GUI，Flet 保留 | QML 性能/主题能力更好；Flet 版 6.5k 行已停维护 | `ui/flet_app.py` 不参与 ruff/mypy |
| `UiBridge` 拆成 `bridge.py` + 9 个 view mixin + 2 个 backend | 单文件曾超 1000 行，按视图拆分降低冲突面 | 新 Slot 必须放对应 mixin，不能继续堆 `bridge.py` |
| 游戏元数据插件化（`GameProfile` + `registry`） | 新增游戏只加一个模块，settings/bridge/批处理/日历自动发现 | 档案模块禁止在顶层 import `settings`（半初始化风险） |
| `task_batch_runner` 与 `automation_controller` 分离 | 批次负责"跑哪些、判什么"，控制器负责"怎么起、怎么杀" | 两者通过 `controller.execute_task/logger/stop_current_task` 三个接口耦合 |
| 流程引擎用 JSON 配置 + 模板/OCR | 用户可改流程，不必改代码 | 流程正确性依赖模板质量与确认策略，必须 fail-closed |
| 日志队列化（QueueHandler + QueueListener） | 坏盘 IO 不阻塞业务线程（蓝屏复盘产物） | 进程退出必须显式 `_stop_log_listener()` |
| SQLite WAL + `task_meta` 门控 | 多视图后台线程并发读；月度/周常去重 | 不支持多进程同时写；跨进程维护脚本需另取互斥锁 |
| 测试用独立子进程套件（`suite_*.py`） | monkeypatch 会互相污染，崩溃不扩散 | 新增套件必须登记 `tests/ci_suites.txt` |
| 管理员权限运行 | UIPI 要求 | 第一次启动弹 UAC；`setup_deps.bat` 反而要求普通权限 |

## 7. 代码规模与热点文件

| 文件 | 行数（约） | 角色 |
|---|---|---|
| `ui/flet_app.py` | 6527 | 旧 Flet 界面（暂停维护） |
| `runtime/foreground_flow_runner.py` | 4334 | 视觉流程引擎主文件 |
| `runtime/automation_controller.py` | 2542 | 进程管家 |
| `runtime/ocr_click_tester.py` | 2136 | OCR/截图底座 |
| `clients/mihoyo_sign.py` | 1997 | 米游社签到与登录 |
| `runtime/baijing_flow.py` | 1780 | 白荆回廊全流程 |
| `clients/daily_checker.py` | 1554 | 多游戏每日数据 API |
| `ui/bridge_views/gacha.py` | 1531 | 抽卡视图 Slot |
| `gacha/hub.py` | 1439 | 抽卡统一 payload |
| `runtime/task_batch_runner.py` | 1345 | 批次编排 |

行数用于判断改动面，不作为质量指标；热点文件的第一原则是**先读模块 docstring 再动手**——
本仓库的 docstring 记录了大量事故背景与调用契约。

> AI生成
