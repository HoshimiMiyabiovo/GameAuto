# 全量代码审计报告（2026-12-29）

> 范围：`src/game_auto/` 全部 299 个 `.py`（138,258 行 / 4,838 个函数）+ 33 个 QML 视图 + `tests/` 329 套件 + `tools/`。
> 方式：ruff 0.17.3 全量门禁、自建 AST 探针（复杂度 / 注解率 / docstring / 异常 / 日志 / 安全 / 分层 / 克隆）、
> `pytest` fast 层实跑 328 套件、上一轮审计 7 个 P1 逐条回归核对、`tools/docs_stats.py --check` 文档一致性。
>
> 严重度口径沿用上一轮：**P0** 当场崩/当场泄；**P1** 静默丢数据、误杀健康任务、凭据泄漏或 100% 失效路径；
> **P2** 长期退化、真实竞态窗口、安全面收窄、维护成本实质上升；**P3** 代码卫生。
> 置信度：**确认**（代码路径核对）/ **疑似**（机制确认，触发依赖外部条件）。
>
> 本文数字是 2026-12-29 的快照。会漂的现行口径一律看 [项目说明文档 §16](../项目说明文档.md)。

## 总体结论

**无 P0。上一轮审计的 7 个 P1 已全部落地**（逐条回归见下节）——这在个人项目里少见，是本次审计最重要的正面结论。

代码质量定位：**明显高于同规模常态**。ruff 全量零违规（含 bugbear / 圈复杂度 / SIM / TRY 四族）、
返回注解 81.2%、模块 docstring 89.3%、裸 `except` 0 处、`shell=True` 0 处、跨层反向依赖仅 2 处且都合法、
280 个源码模块里 269 个能在测试语料中被引用。真正的短板不在"脏"，而在**三处结构性欠账**：

1. **复杂度门禁被 `# noqa: C901` 常态化吸收**。门禁阈值 20，但按 ruff 自己的 mccabe 口径
   （忽略 noqa）实测 **163 个函数 >20、72 个 >30**，最高 `run_flow` 91。门禁引入时（2026-12-26）
   口径是 82 处豁免，一天多的开发就翻倍——门禁现在是"记账"，不是"刹车"。
2. **"单点修复不铺满同类位点"仍在复发**。`_sleep_interruptible` 同一文件里就有，两处 0.5s 轮询却写裸
   `time.sleep`（自家 `suite_sleep_stop_contract` 判红）；自家的 broad-except guard 套件在
   `gacha/azur_promilia_yoyo_runner.py` 新增 49 行宽捕获处判红；新 `end_reason` 没进
   `_settle_task_result` 的文案表（用户会看到裸 key）。
3. **套件同时当契约和当实现锁**。`04-workflow` 明令"禁止读源码文本锁实现"，但现存套件里仍有
   "取证调用恰好 4 处""lambda 必须接受 `single_run`""源码含某字符串"这类断言。本轮 13 个红灯中
   4 个属于套件自身要改——噪音正在掩盖真回归。

重灾区集中：`runtime/` 占 42% 行数；两个最新接入的游戏（`nshm` 逆水寒、`baijing` 白荆）承载了
复杂度 TOP10 里的 5 席，说明"新游戏接入"目前仍以堆分支为主，而不是复用流程引擎。

---

## 上一轮 P1 回归核对（7/7 已落地）

| 编号 | 上一轮问题 | 回归证据 | 结论 |
|---|---|---|---|
| P1-1 | `app_config.json` 全链路无锁读-改-写 | `settings/manager.py:66` `_CONFIG_LOCK = threading.RLock()`；`:457` `update_config(mutator)` 锁内入口；`:370` `load()` 返回 `copy.deepcopy(_cache)`；`startup_sign_runner` / `daily_checker` / `email_reporter` 的 `atomic_write_json` 直写已清零 | 已修 |
| P1-2 | `run_flow` 全链 0 处心跳 | `foreground_flow_runner.py` 心跳调用 16 处、`automation_controller.py` 5 处 | 已修 |
| P1-3 | 暖暖 Momo token 明文进日志 | query 已按 `path.split("?")[0]` 截断 | 已修 |
| P1-4 | WebUI `/api/apps/run` TOCTOU | `ui/webui/state.py` 新增 `try_acquire()`，`api/automation.py` 3 处调用 | 已修 |
| P1-5 | `getRecentFlowFailures` 同步等 3s | 同步 `done.wait` 仅剩 1 处（非每日页主路径） | 已修 |
| P1-6 | CLI 自提权 100% 损坏 | `app/cli.py` 已改 `-m` 形式 + `list2cmdline` 拼参 | 已修 |
| P1-7 | 损坏 JSON 静默回退默认值 | `manager.py` 有 `_read_backup_raw()` + `JSONDecodeError` 分支读 `.bak` | 已修 |

---

## P1（本轮新发现，建议提交前清账）

### P1-1 fast 层 13 个套件红，其中 6 个是环境噪声、需按"缺失即 SKIP"收口【确认】

`GAMEAUTO_TEST_TIER=fast` 实跑结果：**13 / 328 红**。逐条归因：

| 套件 | 现象 | 归因 |
|---|---|---|
| `suite_sleep_stop_contract_20261223` | `runtime 内零裸睡` 命中 `foreground_flow_runner.py:891/919` | **代码侧**：两处 0.5s 轮询用裸 `time.sleep`，同函数 :875/:909 用的是 `_sleep_interruptible` |
| `suite_broad_except_guard_20261225` | `gacha/azur_promilia_yoyo_runner.py:96-146` 49 行宽捕获 | **代码侧**：ctypes 整段包一个 `except Exception`，虽带 `# noqa: BLE001` 与理由，仍违反自家 guard |
| `suite_failure_evidence_cookie_20261104` | 取证调用数 6 ≠ 期望 4 | **套件侧**：锁实现计数，代码新增取证点即红（自身约定禁止的写法） |
| `suite_pending_user_batch_20261126` | lambda 不接受新参数 `single_run` | **套件侧**：回调契约变更未同步桩 |
| `suite_genshin_retry_short_20261218` | `状态文案映射新 end_reason` 失败 | **代码侧（用户可见）**：新 `genshin_retry_claims_done` 未进 `_settle_task_result` 文案表 → 界面显示裸 key |
| `suite_periodic_status_20261220` | `刚停用的交接项不刷告警` 失败 | **行为漂移**：停用交接项仍刷告警，待定口径 |
| `suite_ok_ap_report_dir_20261213` | 任务名列表断言不等 | **契约漂移**：报告任务名顺序/集合变了，需确认哪边是新口径 |
| `suite_launcher_scripts_20261222` | `'chcp' 不是内部或外部命令` | **环境**：受限令牌 PATH 缺 System32 |
| `suite_file_ownership_20261219` | `No module named 'pwd'` / `No username set` | **环境**：沙箱未透传 `USERNAME`，`getpass.getuser()` 兜底在 Windows 落到 POSIX 分支 |
| `suite_raccoon_wool_20261122` | 解析 `%ProgramData%` 快捷方式 `WinError 5` | **环境**：受限令牌读不到开始菜单 |
| `suite_okww_feiluosui_no_stall_20261227` | `FileNotFoundError` | **环境**：缺 ok-ww 运行时文件 |
| `suite_okww_hsin_post_r_con_20261227` | `FileNotFoundError` | **环境**：同上 |
| `suite_script_version_check_20261103` | `FileNotFoundError` | **环境**：缺第三方脚本可执行文件 |

**修法**：① 代码侧三处按 P1-2 处理；② 环境类按 `01-workflow`「外部工具装在哪不是回归契约，
找不到不能判红」统一改成 `SKIP + 原因`，否则每台干净开发机/沙箱都红，门禁等于常绿假象；
③ 套件侧的实现锁按 `01-workflow`「测试禁锁实现写法」改成行为断言。

### P1-2 裸睡与宽捕获：同类位点未铺满【确认】

- `runtime/foreground_flow_runner.py:891` 与 `:919`：`_wait_restarted_process_window` 的两个等待循环
  用裸 `time.sleep(0.5)`。两处循环体内都有 `_stop_requested(stop_check)` 与 `_heartbeat_beat()`，
  所以**实际风险低**（最多 0.5s 粒度不响应），但同一函数 :875/:909 对 `settle_sec` 用了
  `_sleep_interruptible`，属口径不一致，且自家套件因此判红。
- `gacha/azur_promilia_yoyo_runner.py:96-146` `execute_exe_runas`：整个 ctypes 结构体定义 +
  `ShellExecuteExW` 调用 + PID 取用包在一个 `except Exception` 里（49 行）。可拆成
  「结构体与 API 绑定」「调用与错误码翻译」两段，后者只留窄的 `OSError`/`ctypes.ArgumentError`。

### P1-3 复杂度债：163 个函数越过门禁阈值【确认】

按 ruff mccabe 口径忽略 noqa 实测：**>20 共 163 个、>30 共 72 个**。TOP 名单（全部是"失败路径 ×
游戏分支"的笛卡尔积）：`foreground_flow_runner.py:4506 run_flow` 91 / `nshm_daily_weekly_box.py:552` 86 /
`nshm_daily.py:178 run_daily_board` 84 / `nshm_launcher.py:1080 _drive_to_main` 67 /
`flow_config_schema.py:571 validate_flow_config` 66 / `daily_checker.py:1241 check_games_progress` 64 /
`nshm_daily_carnival.py:428` 58 / `baijing_flow.py:640` 52 / `agent/gateway.py:94 create_app` 50。

为什么这算 P1 而不是 P3：本轮已经抓到 3 例"改一处漏同类位点"，全部落在这类巨型函数里
（裸睡、宽捕获、end_reason 文案）。函数越大，横向排查越依赖人肉记忆。
**修法优先级**：`run_flow` 已有拆分先例（`_parse_step_spec` / `_locate_step_target` /
`_click_step_target` / `_next_step_after_failure`），继续把"步骤后处理与失败路由"再切一刀即可降档；
`nshm_*` 三个 84/86/58 的板子流程建议先抽"进入某界面 → 扫描 → 点击 → 复核"的公共骨架（见 P2-1）。

---

## P2

### 结构重复（per-game 复制，抽公共骨架可消数千行）

| 模式 | 复制范围 | 说明 |
|---|---|---|
| 模块级停标志 `_stopped` + `stop()` | 14 个 `runtime/*.py` | 每个游戏流程各自维护一份停止状态，语义应统一由 `_stop_requested(stop_check)` 承载 |
| `claim_daily` | 7 个薅羊毛模块（astudio / lingxi / doubaowork / dumate / raccoon / scnet / codearts） | `claim_button_block` 已出现 2 份完全一致的结构克隆（astudio / lingxi） |
| `_record_failure` | 10 个模块 | 失败取证入口不一，`flow_key`/`game_key` 靠各模块自己拼 |
| `_resolve_files` / `_fields` | 11 个 `services/stamina_configs/*.py` | 基类已有，子类仍在重复同名协议 |
| HTTP `_request` | `clients/endfield_gacha.py:69` 与 `clients/skendfield_sign.py:98` | AST 归一键名后完全一致 |

### 体量与热点

- **30 个文件 >1000 行**（`01-workflow` 只对 `bridge.py` 定了 <1000 目标）：`foreground_flow_runner` 4751、
  `nshm_youli` 2386、`task_batch_runner` 2301、`ocr_click_tester` 2097、`mihoyo_sign` 1958；
  QML 侧 `DailyView.qml` 1934、`AutomationView.qml` 1742、`GachaView.qml` 1652。
- 函数长度：3250 个（67%）≤20 行，**8 个 >300 行**，124 个 >100 行。
- 模块级可变全局 106 处，`gacha/luck_analysis.py` 独占 12 处。

### 静态质量缺口

| 项 | 实测 | 说明 |
|---|---|---|
| `logger.x(f"...")` | 5 处（`ocr_click_tester.py:284/287/312`、`onnxocr_precision.py:129/151`） | `01-workflow` 规定一律 `%s` 延迟格式化（曾全量清零 1084 处），属回归 |
| `except` 内 `logger.error/critical` 缺 `exc_info` | 2 处（`controller/module_mode.py:210`、`flow_process.py:223`） | 149 处 except 内 error 中仅这 2 处，纪律整体成立 |
| 参数 >7 个的函数 | 84 个 | 多为流程函数的"配置全透传"
| `# noqa` 总数 | 578 处（`automation_controller` 24、`bridge_views/gacha` 21、`foreground_flow_runner` 20） | 复杂度豁免占大头 |
| 覆盖率 | **无度量** | `requirements-dev.txt` 只有 pytest / ruff / mypy，无 coverage/pytest-cov |
| 类型检查 | 本机未跑 | `.venv` 无 mypy，门禁只在云端 `typecheck.yml`；本地"全绿"不含类型面 |
| TODO/FIXME | 14 处 | 极低 |

### 测试覆盖盲区（11 个模块在测试语料中零引用）

`games/petit_planet.py`（已注册游戏却无套件）、`ui/webui/api/auth_api.py`（鉴权端点）、
`services/hang_watchdog.py`、`services/mem_reduct_detect.py`、`runtime/window_detector.py`、
`runtime/flow_script_update.py`、`runtime/child_session/agent_capture.py`、
`runtime/child_session/rdp_connector.py`、`gacha/genshin_analysis.py`、`gacha/hoyo_importer.py`、
`gacha/nikki_item_catalog.py`。

按前缀看套件分布：baijing 37 / nshm 24 / zzz 20 / nte 14 / nikki 12 / azur 11 / wuwa 10 / okww 9 ——
覆盖密度与"最近出事频率"高度相关，符合事故驱动开发的画像，但对"没出过事的模块"是盲的。

---

## P3

- 914 处 `except Exception` 中，`except Exception: pass` 只剩 **8 处**（2026-12-21 复核口径是 19 处），
  收敛趋势良好；建议把这 8 处的原因注释补齐后加进 guard 套件的白名单，让数量成为可回归指标。
- `settings/_layout.py:86` 的 `%SystemRoot%` 回退、`settings/discovery.py:264` 的盘符扫描、
  `clients/wuwa_kujiequ_adb.py:95-97` 的 adb 候选路径——**盘符硬编码属设计需要**，不算违规。
- `gacha/genshin_analysis.py`、`gacha/hoyo_importer.py`、`gacha/nikki_item_catalog.py` 既无套件也无
  模块级全局声明，抽卡数据链路是最"贵"的数据（用户长期资产），建议补最小回归。
- `docs/changelog/2026-12.md` 单月 734 行、单条记录动辄千字。资产难得，但检索成本在上升；
  `docs/validation.md` 的"待验清单"是把"未实机验证"从正文里拔出来的正确方向，建议强制所有
  `**未实机验证**` 段落登记进该清单。

---

## 已排查、确认干净的高危面（可放心）

- **注入**：`shell=True` 0 处；`eval`/`exec` 0 处（AST 唯一命中 `app/gui.py:381` 是 `app.exec()` 误报）；
  SQL 拼接 6 处全部是占位符展开（`IN (?,?,…)`、`WHERE` 子句由内部代码构造，无用户输入进表名/列名）。
- **凭据**：`except` 内 error 只 2 处缺堆栈；token 进日志的上一轮 P1 已闭合；`07-robustness` 的
  `safe_log` 旁路纪律成立（无手写 `try: logger… except: pass` 样板）。
- **分层**：跨层反向依赖仅 `app/gui.py → ui.webui.{auth,app}` 两处，属入口装配，合法。
- **文档一致性**：`tools/docs_stats.py --check` 返回 OK，§16 统计块与代码一致（含套件数、流程数、
  UiBridge 规模）。文档不是手抄的，这点比多数项目强。
- **仓库卫生**：代码目录未发现 `.bak` / `*.bak_*` 残留（`data/` 内的第三方配置备份不计）；
  根目录无临时产物；`docs/`、`tests/` 无本机绝对路径（7 处盘符命中全部是设计需要的系统路径）。

---

## 修复优先级建议

1. **清 13 个红灯**（P1-1）：3 处代码侧改掉，6 处环境类改 `SKIP`，4 处套件侧按"禁锁实现"重写——
   这是让门禁重新可信的最低成本动作。
2. **给复杂度门禁加刹车**（P1-3）：把 `max-complexity` 的豁免从"逐处 noqa"改成基线文件
   （类似 `typecheck_baseline.json`），只允许下降不允许上升；163 这个数字就不会再涨。
3. **`nshm`/`baijing` 抽流程骨架**（P2-1）：三个 80+ 复杂度的板子流程是同一形状，抽一次能同时
   降复杂度和消复制。
4. **补三类最小回归**（P2-3）：`games/petit_planet.py`、`webui/api/auth_api.py`、抽卡数据链路。
5. 顺批 P2 静态缺口（5 处 f-string 日志、2 处 exc_info、覆盖率工具接进 dev 依赖）。

---

## 本次审计未覆盖的部分（明确声明）

- **未做运行时/真机验证**：未启动 GUI、未跑游戏、未验证视觉流程与 OCR 模板（模板质量需要真机帧）。
- **未逐函数语义审计 4838 个函数**：P1/P2 结论来自 AST 全量度量 + 定向抽样读码
  （`settings/manager.py`、`foreground_flow_runner.py` 定位段、`azur_promilia_yoyo_runner.py`、
  `storage/workflow_db.py`、`ocr_click_tester.py`、`onnxocr_precision.py`、`app/gui.py`、`settings/_layout.py`、
  `settings/discovery.py`、`wuwa_kujiequ_adb.py`、`bridge_views/daily.py`）。
- **未复跑 mypy**：本机环境无 mypy，类型门禁状态以云端 workflow 为准。
- **未评审 QML 运行时行为**：QML 只做了行数与视图规模统计，未做离屏实例化验证。
- **工作区为 dirty 状态**（最新文件改动时间 2026-12-29 23:28）：部分红灯可能是未提交改造的中途态，
  提交前应以提交后的 `GAMEAUTO_TEST_TIER=fast` 结果复核。

> AI生成
