# 09 · 文件索引

按目录列出 `src/game_auto/` 全部模块（一句话职责），以及仓库其他目录概览。
行数列是 2026-12-12 的粗测快照（2026-12-21 补了当期新增模块），**只用于判断改动面，不是质量指标**；
要看最新规模跑 `python tools/docs_stats.py`，各清单条数见
[项目说明文档 §16](../项目说明文档.md)。新增模块请顺手加一行，别让索引变成"半年前的目录"。

---

## 1. `src/game_auto/` 根与入口

| 文件 | 行数 | 职责 |
|---|---|---|
| `__init__.py` | 4 | 包根（src 布局） |
| `app/__init__.py` | 1 | 应用入口子包 |
| `app/gui.py` | 284 | QML GUI 入口：实例锁、依赖检查、Qt 初始化、看门狗、退出清理 |
| `app/cli.py` | 139 | CLI 入口：自提权、参数解析、`run_task_batch`、报告弹窗 |

## 2. `games/` 游戏档案

| 文件 | 行数 | 职责 |
|---|---|---|
| `games/__init__.py` | 37 | 导出注册表 API |
| `games/base.py` | 258 | `GameProfile` / `ScriptToolSpec` / 日志合并策略 / 维护提示 |
| `games/registry.py` | 102 | 自动发现、注册、别名解析、互转表 |
| `games/genshin.py` | 52 | 原神（BetterGI） |
| `games/honkai_sr.py` | 85 | 崩坏：星穹铁道（OneDragon / March7th） |
| `games/zzz.py` | 89 | 绝区零（OneDragon / ScriptChainer） |
| `games/wuwa.py` | 116 | 鸣潮（ok-ww），日志+便笺合并、活跃度复核 |
| `games/endfield.py` | 73 | 终末地（ok-ef） |
| `games/nte.py` | 176 | 异环（ok-nte），社区任务合并、更新跳过 |
| `games/nikki.py` | 87 | 无限暖暖（whimbox） |
| `games/baijing.py` | 53 | 白荆回廊（纯内置流程） |
| `games/nexus_anima.py` | 62 | 因缘精灵（ok-hna，module_mode） |
| `games/azur_promilia.py` | 76 | 蓝色星原：旅谣（ok-ap） |
| `games/petit_planet.py` | 52 | 星布谷地（预注册） |
| `games/nshm.py` | 120 | 逆水寒手游（启动+登录接管） |
| `games/silver_palace.py` | 193 | 白银之城（ok-sp `module_mode` + 启动链路，`cleanup_by_pid_only`） |

## 3. `settings/` 配置与路径

| 文件 | 行数 | 职责 |
|---|---|---|
| `settings/__init__.py` | 133 | 运行时配置合并、模块级 `APPS/APP_ORDER`、显示名解析 |
| `settings/paths.py` | 135 | 全部路径常量、测试/生产数据识别、flow 配置锁 |
| `settings/defaults.py` | 148 | 由注册表生成默认值 + 月度清单 + 热键截图默认值 |
| `settings/manager.py` | 448 | `app_config.json` 锁内读写、DPAPI 加解密、原子写、`.bak` 恢复 |
| `settings/discovery.py` | 674 | 路径自动发现四层瀑布与 `_discovery` 缓存 |

## 4. `storage/`

| 文件 | 行数 | 职责 |
|---|---|---|
| `storage/workflow_db.py` | 934 | `WorkflowDB`：SQLite WAL、11 张核心表、凭据/抽卡/失败记录/偏好 |

## 5. `clients/` 外部接口

| 文件 | 行数 | 职责 |
|---|---|---|
| `clients/mihoyo_sign.py` | 1997 | 米游社签到与登录（扫码/短信/密码/Cookie，stoken 刷新，DS 签名） |
| `clients/wuwa_kujiequ.py` | 660 | 库街区登录/签到/每日数据 |
| `clients/wuwa_kujiequ_adb.py` | 515 | ADB + WebView CDP 抓 token/did |
| `clients/tajiduo_sign.py` | 605 | 塔吉多 BBS/游戏签到 |
| `clients/tajiduo_login.py` | 329 | 塔吉多短信/密码重登 |
| `clients/skendfield_sign.py` | 327 | 森空岛 OAuth 签到（国服/国际服） |
| `clients/skendfield_data.py` | 948 | 森空岛终末地 card/detail + 签到日历 → 快照 |
| `clients/nte_data.py` | 759 | 塔吉多 H5 游戏名片 7 端点 → 展示快照（角色/探索/成就/房产/载具/抽卡） |
| `clients/endfield_protocol.py` | 243 | 第三方协议终端查询 |
| `clients/endfield_gacha.py` | 421 | 终末地抽卡 token 同步与分页拉取 |
| `clients/daily_checker.py` | 1554 | 多游戏每日进度 API 汇总与落库 |

## 6. `gacha/` 抽卡

| 文件 | 行数 | 职责 |
|---|---|---|
| `gacha/hub.py` | 1439 | 统一抽卡页 payload 装配（6 种游戏分派） |
| `gacha/sync.py` | 777 | 米哈游/鸣潮/终末地抽卡自动取数 |
| `gacha/catalog.py` | 980 | 图鉴名称/头像与本地缓存（含蓝色星原 BWIKI 角色/灵子头像） |
| `gacha/luck_analysis.py` | 564 | 歪率/大保底链/出货预测纯函数 |
| `gacha/hoyo_importer.py` | 385 | UIGF / HoYo.Gacha SQLite 导入 |
| `gacha/hoyo_analysis.py` | 232 | 米哈游抽卡统计 |
| `gacha/genshin_importer.py` | 21 | 原神 UIGF 导入薄包装 |
| `gacha/genshin_analysis.py` | 167 | 原神抽卡统计薄包装 |
| `gacha/endfield_analysis.py` | 397 | 终末地抽卡归一化/统计/DB 互转 |
| `gacha/wuwa_analysis.py` | 463 | 鸣潮 XLSX/pool.json 解析与统计 |
| `gacha/nte_fetch.py` | 264 | 异环塔吉多官方抽卡在线同步 |
| `gacha/nte_analysis.py` | 204 | 异环抽卡记录导入 |
| `gacha/nikki_resonance_fetch.py` | 850 | 暖暖共鸣在线抓取（JWT/momoToken/snappy） |
| `gacha/nikki_resonance_analysis.py` | 437 | 暖暖共鸣统计 |
| `gacha/nikki_item_catalog.py` | 270 | 暖暖物品名/类型图鉴 |
| `gacha/azur_promilia_kcp.py` | 449 | 蓝色星原 KCP 重组 + protobuf 解码 |
| `gacha/azur_promilia_capture.py` | 374 | 蓝色星原本地抓包（WinDivert，需管理员） |
| `gacha/azur_promilia_job.py` | 406 | 提权采集子进程 + 入库编排 |
| `gacha/azur_promilia_ocr.py` | 390 | 蓝色星原抽卡页 OCR 版面解析 |
| `gacha/azur_promilia_sync.py` | 238 | 蓝色星原记录映射/池分类/入库 |
| `gacha/azur_promilia_yoyo.py` | 150 | yoyo-gate `data.json` 只读导入 |

## 7. `runtime/` 编排执行

### 7.1 批次、进程、视觉

| 文件 | 行数 | 职责 |
|---|---|---|
| `runtime/task_batch_runner.py` | 1345 | 一条龙主入口、单任务分派、判定、重试、月度钩子 |
| `runtime/automation_controller.py` | 2542 | 进程管家：清理→前置→启动→监控→收尾；module_mode |
| `runtime/foreground_flow_runner.py` | 4334 | 视觉流程引擎（run_flow、确认策略、内建动作、窗口恢复） |
| `runtime/flow_vision.py` | 381 | 模板/OCR 定位原子能力 |
| `runtime/ocr_click_tester.py` | 2136 | WGC 截图 + onnxocr + 模板匹配 + OCR 防护 |
| `runtime/onnxocr_precision.py` | 73 | onnxocr PP-OCRv6 引擎工厂 |
| `runtime/process_supervisor.py` | 187 | 进程快照/查杀/进程树 |
| `runtime/window_detector.py` | 16 | 窗口检测薄封装 |
| `runtime/window_ops.py` | 135 | 窗口矩形/点击/OCR/遮挡复核统一实现 |
| `runtime/ap_popup_guard.py` | 354 | 蓝色星原「上限已满」弹窗守卫（守护线程 + OCR 三件套判据，点确认后复查） |
| `runtime/ui_coords.py` | 45 | 基准坐标 → 窗口坐标 |
| `runtime/click_sequence.py` | 587 | 点击序列录制/回放 |
| `runtime/background_template_runner.py` | 458 | 月度/周常/版本周期/羊毛后台包装 |
| `runtime/flow_diagnostics.py` | 418 | 失败取证（截图 + OCR + DB） |
| `runtime/network_recovery.py` | 222 | 断线重试前恢复网络 |
| `runtime/skip_signals.py` | 41 | "更新中跳过"语义 |
| `runtime/script_error_log_monitor.py` | 157 | 通用脚本报错监控 |
| `runtime/ok_ww_log_monitor.py` | 657 | ok 系脚本监控、单次执行、UI 停滞兜底 |
| `runtime/bettergi_log_monitor.py` | 346 | BetterGI 委托/派遣完成监控 |
| `runtime/whimbox_log_monitor.py` | 287 | whimbox 任务结果监控 |
| `runtime/tray_activation.py` | 116 | 托盘图标激活 |
| `runtime/log_panel_ocr.py` | 303 | 日志面板小字取证（裁窗口 + 放大再 OCR，2026-12-18） |
| `runtime/evidence_guard.py` | 102 | 异常退出必须留证守卫（挂内建动作/控制器钩子，2026-12-13） |

### 7.2 游戏/商店/领取业务

| 文件 | 行数 | 职责 |
|---|---|---|
| `runtime/baijing_flow.py` | 1780 | 白荆回廊总入口与游戏内流程 |
| `runtime/baijing_daily.py` | 998 | 白荆视觉版日常 |
| `runtime/baijing_scene.py` | 1019 | 白荆场景识别/恢复 |
| `runtime/baijing_tasklist.py` | 713 | 白荆任务列表扫描/领取 |
| `runtime/baijing_task_handlers.py` | 1547 | 白荆专项任务 handler |
| `runtime/baijing_common.py` | 738 | 白荆共享工具 |
| `runtime/baijing_echo.py` | 1402 | 白荆俱乐部任务与回声猎区 |
| `runtime/baijing_fitting.py` | 468 | 白荆拟合回归 |
| `runtime/baijing_joint_training.py` | 314 | 白荆联合训练场 |
| `runtime/baijing_trial.py` | 700 | 白荆角色试玩 |
| `runtime/baijing_shop.py` | 451 | 白荆俱乐部商店周采购 |
| `runtime/baijing_cat_exchange.py` | 570 | 白荆有猫兑换月采购 |
| `runtime/monthly_exchange.py` | 1349 | 通用月度兑换商店流程 |
| `runtime/monthly_shop_evidence.py` | 140 | 月度采购截图证据 |
| `runtime/zzz_monthly_shop.py` | 1325 | 绝区零后勤商店采购 |
| `runtime/zzz_notorious_hunt.py` | 396 | 绝区零恶名狩猎 |
| `runtime/zzz_battle_assist.py` | 564 | 绝区零战斗辅助 |
| `runtime/zzz_scene.py` | 391 | 绝区零场景校正 |
| `runtime/zzz_agent_state.py` | 174 | 绝区零代理人状态识别 |
| `runtime/hsr_resin_craft.py` | 680 | 崩铁自塑尘脂合成 |
| `runtime/nikki_calendar.py` | 385 | 暖暖奇想日历领奖（action=nikki_calendar 入口与编排） |
| `runtime/nikki_common.py` | 906 | 暖暖三段共享底座（OCR/点击/月度门控/购买引擎/交接） |
| `runtime/nikki_crystal_exchange.py` | 137 | 暖暖晶石兑换（每月） |
| `runtime/nikki_resonance_shop.py` | 304 | 暖暖商城→共鸣商店（静谧水滴，每月） |
| `runtime/genshin_launcher.py` | 261 | 原神进入主界面 |
| `runtime/starrail_launcher.py` | 161 | 崩铁进入主界面 |
| `runtime/nikki_launcher.py` | 695 | 暖暖进入主界面 |
| `runtime/nte_launcher.py` | 113 | 异环离开标题页 |
| `runtime/azur_promilia_launcher.py` | 588 | 蓝色星原进主世界 |
| `runtime/azur_promilia_ocr_collect.py` | 674 | 蓝色星原抽卡页截图采集 |
| `runtime/nshm_launcher.py` | 695 | 逆水寒启动/登录接管 |
| `runtime/okww_module_session.py` | 469 | ok-ww/ok-hna 常驻 runner 客户端 |
| `runtime/script_checklist.py` | 519 | 限时活动勾选同步 |
| `runtime/astudio_claim.py` | 251 | AStudio 每日福利 |
| `runtime/codearts_claim.py` | 286 | 码道 Agent Space 每日领取 |
| `runtime/dumate_claim.py` | 462 | 百度搭子每日签到 |
| `runtime/doubaowork_claim.py` | 509 | 豆包工作每日签到 |
| `runtime/lingxi_claim.py` | 340 | 灵犀 AI 每日算力豆 |
| `runtime/wpslingxi_claim.py` | 566 | WPS 灵犀每日智点 |
| `runtime/qoder_claim.py` | 222 | Qoder 每日 Credits 核验 |
| `runtime/raccoon_claim.py` | 856 | 商汤小浣熊每日积分 |
| `runtime/wool_claim_logs.py` | 745 | MiniMax/TRAE 领取日志核验 |
| `runtime/wool_app_session.py` | 234 | 打开即关闭型羊毛收尾 |
| `runtime/wool_progress.py` | 123 | 羊毛当日账本 |
| `runtime/nte_hunter_exchange.py` | 1029 | 异环猎人交易所随版本全换（三段式成交 + 卡片消失取证，2026-12-20） |
| `runtime/nshm_youli.py` | 1298 | 逆水寒日课「游历」日常（小镇/游历各走各的路径，2026-12-14） |
| `runtime/endfield_war_echo.py` | 356 | 终末地战争回响按赛季周轮换门控（2026-12-19，取代固定 14 天） |

### 7.3 子会话（`runtime/child_session/`）

远程子会话承载：`launcher`/`rdp_connector`（mstscax ActiveX 拉起）· `agent`/`agent_server`/
`agent_capture`/`agent_input`（子进程内截屏与输入）· `client`/`protocol`/`facade`（对外 API）·
`host`/`keys`/`drag`/`credentials`/`win_api`（宿主交互与凭据）。2026-12-13 接入。

## 8. `services/` 服务

| 文件 | 行数 | 职责 |
|---|---|---|
| `services/daily_progress_tracker.py` | 596 | 每日进度表、四态判定、统计 |
| `services/startup_sign_runner.py` | 300 | 启动前签到调度 + 双写 |
| `services/bettergi_daily_parser.py` | 142 | BetterGI 日志解析 |
| `services/starrail_daily_parser.py` | 271 | March7th 日志解析 |
| `services/zzz_daily_parser.py` | 241 | OneDragon 日志解析 |
| `services/ok_ww_daily_parser.py` | 230 | ok-ww 日志解析 |
| `services/ok_ef_daily_parser.py` | 179 | ok-ef 日志解析 |
| `services/ok_ap_daily_parser.py` | 170 | ok-ap 日志解析 |
| `services/ok_nte_daily_parser.py` | 241 | ok-nte 日志解析 |
| `services/whimbox_daily_parser.py` | 426 | whimbox 日志解析 |
| `services/game_update_calendar.py` | 593 | 官方公告维护窗口 |
| `services/automation_batch.py` | 215 | 一条龙批次编排（预检/队列/执行/结果） |
| `services/update_retry_queue.py` | 319 | 更新补跑队列（due 纯计算 + 队列读写） |
| `services/post_run.py` | 274 | 一条龙收尾状态机（日报推迟/兜发、关机决策） |
| `services/game_activities.py` | 617 | 活动提醒抓取 |
| `services/dependency_manager.py` | 175 | 依赖自检 |
| `services/instance_lock.py` | 142 | 单实例/维护互斥锁 |
| `services/hang_watchdog.py` | 109 | 主线程卡死看门狗 |
| `services/task_heartbeat_watchdog.py` | 179 | 任务线程心跳看门狗 |
| `services/logging_setup.py` | 72 | 文件日志兜底 |
| `services/file_ownership.py` | 601 | 保存文件后把所有者归给登录用户（Win32 ctypes）+ 启动存量修复 |
| `services/email_reporter.py` | 346 | SMTP 日报 |
| `services/credential_store.py` | 168 | DB 凭据门面 |
| `services/secure_store.py` | 93 | DPAPI 封装 |
| `services/script_version_check.py` | 407 | 脚本版本检测 |
| `services/script_activity.py` | 131 | 配置写守卫：GameAuto 任务/本轮脚本进程登记（只锁脚本不锁游戏） |
| `services/script_tool_installer.py` | 368 | 脚本下载安装 |
| `services/launch_task_catalog.py` | 54 | 独立虚拟任务目录 |
| `services/disk_usage.py` | 282 | 磁盘占用扫描 |
| `services/game_shot_service.py` | 345 | 全局热键截图 |
| `services/app_icons.py` | 317 | 任务图标抽取/缓存 |
| `services/popup_dismisser.py` | 153 | 启动前弹窗清理 |
| `services/network_preflight.py` | 75 | 代理预检 |
| `services/announcement_ocr.py` | 71 | 公告长图 OCR |
| `services/mem_reduct_detect.py` | 132 | 内存精简软件检测 |
| `services/utils.py` | 170 | 日期键/超时读文件/偏好读取 |

### `services/stamina_configs/`

| 文件 | 行数 | 职责 |
|---|---|---|
| `base.py` | 298 | 适配器基类、`FieldSpec`、备份/原子替换 |
| `registry.py` | 82 | 适配器注册与清单 |
| `yaml_adapter.py` | 49 | YAML round-trip 基类 |
| `bettergi.py` | 138 | 原神 BetterGI |
| `ok_ww.py` | 64 | 鸣潮 ok-ww |
| `ok_ef.py` | 96 | 终末地 ok-ef |
| `ok_nte.py` | 59 | 异环 ok-nte |
| `whimbox.py` | 78 | 暖暖 whimbox |
| `march7th.py` | 169 | 崩铁 March7th（YAML） |
| `zzz_one_dragon.py` | 332 | 绝区零 OneDragon（YAML） |
| `ok_ap.py` | 65 | 蓝色星原 ok-ap |
| `ok_hna.py` | 74 | 因缘精灵 ok-hna |
| `ok_sp.py` | 302 | 白银之城 ok-sp（一条龙 + 历练） |

## 9. `ui/` 界面

| 文件 | 行数 | 职责 |
|---|---|---|
| `ui/bridge.py` | 1019 | `UiBridge` 核心状态/属性/信号/事件总线 |
| `ui/bridge_views/activities.py` | 113 | 活动提醒槽 |
| `ui/bridge_views/agent_control.py` | 122 | Agent 控制面槽：状态上报、启停/暂停/跳过、截图 OCR、租约下点击按键、受控重启编排 |
| `ui/bridge_views/automation.py` | 770 | 一条龙/定时/更新补跑/羊毛槽；批次与收尾服务的事件翻译 |
| `ui/bridge_views/click_sequence.py` | 629 | 点击录制/回放槽 |
| `ui/bridge_views/common.py` | 52 | 共用 tone/logger/掩码工具 |
| `ui/bridge_views/daily.py` | 633 | 每日进度/失败/刷本配置槽 |
| `ui/bridge_views/disk_manager.py` | 108 | 磁盘管理槽 |
| `ui/bridge_views/gacha.py` | 1531 | 抽卡/专项页/凭据/WebUI 槽 |
| `ui/bridge_views/scheduler.py` | 636 | 定时任务槽 |
| `ui/bridge_views/setup.py` | 329 | 首次向导槽 |
| `ui/bridge_views/tool_manager.py` | 377 | 脚本管理槽 |
| `ui/bridge_backends/daily_progress.py` | 567 | 每日进度/失败/邮件后端 |
| `ui/bridge_backends/gacha.py` | 1027 | 抽卡导入/分析后端 |
| `ui/shared.py` | 57 | `UILogHandler`（Bridge/Flet 双后端） |
| `ui/theme.py` | 61 | Python 侧主题 token |
| `ui/automation.py` | 1159 | 旧 Flet 自动化页 mixin |
| `ui/main_window.py` | 43 | 参考实现（生产入口已内联） |
| `ui/flet_app.py` | 6527 | 旧 Flet 主界面（暂停维护） |
| `ui/webui/app.py` | 168 | FastAPI 入口/路由/鉴权/日志 WS |
| `ui/webui/auth.py` | 156 | 账号、PBKDF2、token、限流 |
| `ui/webui/state.py` | 342 | WebUI 控制器单例、日志缓冲、队列状态 |
| `ui/webui/api/auth_api.py` | 68 | 登录/登出/状态 |
| `ui/webui/api/automation.py` | 242 | 应用列表/偏好/运行/停止/日志 |
| `ui/webui/api/daily.py` | 161 | 进度/检查/失败记录 |
| `ui/webui/api/wool.py` | 113 | 羊毛状态/运行/开关 |
| `ui/webui/api/clickseq.py` | 82 | 序列列表/播放/删除/恢复 |

`ui/qml/`：`Main.qml` + 15 个 views + 11 个 components（共 27 个 `.qml`，约 1.0 万行），
清单见 [06-ui.md](06-ui.md) 第 2 节。

## 10. `agent/` 本地控制面（MCP / CLI / 回环网关）

给本机 AI 的受控入口：默认关闭（`agent.enabled=false`），只绑 `127.0.0.1`，每请求一次性
Bearer token、权限分档 + 审计 JSONL。协议、路由与启用方式见
[../agent/README.md](../agent/README.md)。

| 文件 | 行数 | 职责 |
|---|---|---|
| `agent/__init__.py` | 19 | 子包声明 |
| `agent/protocol.py` | 82 | 默认配置、权限范围、`AgentError` 错误码 → HTTP 状态 |
| `agent/runtime_info.py` | 114 | 运行时发现文件（pid/port/token）读写与清理 |
| `agent/events.py` | 86 | 内存有界事件环（游标 = 单调事件 id）+ 长轮询 |
| `agent/host.py` | 788 | `GuiAgentHost`：落到 UiBridge / 控制器 / WebUI state / WorkflowDB / desktop |
| `agent/desktop.py` | 351 | 窗口级原语：目标窗口解析、WGC/区域截图、onnxocr OCR、守卫点击、扫描码按键 |
| `agent/gateway.py` | 373 | FastAPI 回环网关：鉴权、Host/Origin 校验、权限分档、审计 JSONL、路由 |
| `agent/client.py` | 305 | 发现文件 + HTTP 客户端（CLI 与 MCP 共用） |
| `agent/cli.py` | 442 | `python -m game_auto.agent.cli <子命令>` |
| `agent/mcp_server.py` | 312 | MCP stdio 服务器（按行 JSON-RPC 2.0） |
| `agent/tools.json` | — | MCP 工具 schema（由 `mcp_server.py` 加载） |
| `agent/server.py` | 206 | GUI 侧启停网关、写/删发现文件、端口被占 fail-closed |

## 11. `maintenance/` 维护脚本

| 文件 | 行数 | 职责 |
|---|---|---|
| `generic_workflow_runner.py` | 216 | 通用流程执行器（取 maintenance 互斥锁） |
| `screen_task_runner.py` | 155 | 屏幕任务执行器（取 maintenance 互斥锁） |
| `settings_gui.py` | 571 | 跨进程配置编辑器（qbittorrent/log/global） |
| `workflow_bootstrap.py` | 100 | 流程定义初始化 |
| `seed_xm_templates.py` | 52 | XM 模板种子 |
| `debug_github.py` | 27 | GitHub 发布信息调试 |
| `__init__.py` | 1 | 子包声明 |

---

## 12. 仓库其他目录

### `tests/`（文件数与行数见 [项目说明文档 §16](../项目说明文档.md)）

| 文件 | 作用 |
|---|---|
| `conftest.py` | pytest 环境适配：临时目录修正、`sandbox_temp.install()` |
| `test_suites.py` | 套件调度器：tier/shard/timeout、清单漂移闸门 |
| `ci_suites.txt` | CI 套件清单（`!` 前缀为排除 + 原因） |
| `sandbox_temp.py` | 沙箱临时目录垫片（mkdtemp 默认权限版 + 防回退 cwd） |
| `suite_*.py` | 独立回归套件（个数见 §16） |

### `tools/`

| 文件 | 用途 |
|---|---|
| `flow_failure_report.py` | 失败记录聚合报告 |
| `qml_geometry_smoke.py` | QML 离屏几何冒烟 |
| `typecheck_gate.py` | mypy 增量门禁 |
| `refresh_requirements_lock.py` | 刷新 `requirements.lock` |
| `bench_ocr_engines.py` | OCR 引擎基准 |
| `fetch_wiki_snapshot.py` | wiki 快照抓取 |
| `azur_capture_elevated.py` | 蓝色星原提权抓包 |
| `kill_silver_palace_admin.py` | 提权强杀卡死的白银之城（启动器/监控/客户端） |
| `migrate_data_layout_20261029.py` | 数据目录迁移（一次性） |

### `scripts/`

| 路径 | 用途 |
|---|---|
| `scripts/start/00_START_GUI_ADMIN.bat` | GUI 入口（直接转调 launchers） |
| `scripts/start/00_START_CLI_ADMIN.bat` | CLI 入口（直接转调 launchers） |
| `scripts/start/00_START_FLET_ADMIN.bat` | Flet 命名兼容入口（改启 QML GUI） |
| `scripts/start/10_OPEN_PROJECT_HOME.bat` | 打开项目目录（直接转调 launchers） |
| `scripts/launchers/_launcher_common.bat` | GUI/CLI 共享启动体（仓库根解析、PYTHONPATH、解释器选择、UAC 自提权、异常 pause） |
| `scripts/launchers/start_gui_admin.bat` | 设好 MODE/模块名后调用共享体 → `python -m game_auto.app.gui` |
| `scripts/launchers/start_cli_admin.bat` | 设好 MODE/模块名后调用共享体 → `python -m game_auto.app.cli` |
| `scripts/launchers/open_project_home.bat` | explorer 打开仓库 |

### `assets/`

| 路径 | 内容 |
|---|---|
| `assets/templates/` | 132 个图像模板（按钮/页签/图标/确认框） |
| `assets/click_sequences/` | 4 个点击序列 JSON（含 2 个受保护序列） |
| `assets/icons/` | 内置任务图标（如羊毛集合） |
| `assets/icon.ico` | 应用图标 |

### 仓库根配置

| 文件 | 说明 |
|---|---|
| `app_config.example.json` | 配置模板（`apps` 为空，由注册表补全） |
| `flow_configs.example.json` | 视觉流程定义（条数见 §16；本地 `flow_configs.json` 首启复制） |
| `requirements.txt` / `requirements.lock` | 运行时依赖清单 / 精确快照 |
| `requirements-dev.txt` | pytest / ruff / mypy |
| `pyproject.toml` | pytest / ruff / mypy 配置 |
| `setup_deps.bat` | 普通权限安装入口 |

> AI生成
