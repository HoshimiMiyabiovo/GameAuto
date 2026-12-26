# 工作流、依赖、日志、注释与工程基线

> 由 AGENTS.md 拆分；改动相关代码前先读本篇。

## Execution Workflow

- Before modifying code, adding a module, or changing a runtime flow, write a brief plan first. The plan should name the target file or symbol, the local hypothesis, and the first validation step.
- Prefer the smallest grounded edit. If behavior is still uncertain, make a reversible local change instead of widening scope early.
- After the first substantive edit, immediately run the narrowest validation available for the touched slice before doing more edits. For this repo that usually means diagnostics on touched files, plus a focused import or config check when interfaces changed.
- Before finishing, proactively inspect new errors in every touched file and resolve issues introduced by the change instead of stopping at a successful patch.
- When a task changes Python imports, module boundaries, or startup/runtime wiring, do at least one focused static validation beyond visual inspection.
## Dependency Rules

- When adding a new Python dependency, update **requirements.txt only**（唯一人工清单，2026-10-29 起）。
- dependency_manager.py 运行时解析 requirements.txt 生成 import 名映射（`REQUIRED_PYTHON_PACKAGES` 是推导值，不要手改）；只有「包名与 import 名不同」的例外才登记 `IMPORT_NAME_BY_PACKAGE`。启动**只检查不安装**，安装统一走 setup_deps.bat——详见下文「工程化基线」，旧的双登记/自动安装口径已废弃。
## Logging Rules

- New UI flows and new data/task flows should write logs to the GameAutomation logger.
- Prefer logs at user action boundaries and IO boundaries: start, key step, success summary, failure reason.
- Do not write full secrets such as cookies or tokens into logs. Use masked account identifiers or short summaries instead.
- **日志长期保留，不自动删除**：`logs/auto_runner.log` 按天轮转，`log.backup_count=0` 表示永久保留历史文件；禁止把默认值改回正数或新增日志清理逻辑。看门狗 dump 超过 5MB 只归档为带时间戳的副本，不覆盖旧内容。
- **日志调用一律延迟格式化**：用 `logger.info("xx %s", value)`，禁止 `logger.info(f"xx {value}")`——f-string 在调用前就求值，日志级别过滤时仍白拼字符串（轮询循环里的 `logger.debug` 最明显）。`src/game_auto` 已于 2026-12-15 全量清理（1084 处），新增/改动沿用 `%s` 占位写法。
- **`except` 里记 `error`/`critical` 必须带 `exc_info=True`**（或直接用 `logger.exception(...)`）：只打 `{e}`/`str(e)` 会丢异常类型与完整堆栈；只有同一处理块里记录与当前异常无关的现场信息才可不带（2026-12-15 补齐 42 处）。
- **禁止无说明的 `except Exception: pass`**：预期异常用窄类型并写明原因；非预期异常至少记 `logger.debug`；只有日志/信号基础设施自身失败才允许静默，且必须注释说明（2026-10-28 已清理 123 处）。**禁止手写 `try: logger.xxx(...) / except Exception: pass` 嵌套样板**——日志/取证旁路统一走 `services/safe_log.py` 的 `safe_log` / `safe_debug` / `safe_warning`（logger 为 None 或自身抛错（含 handler emit 抛错）都吞掉返回 False，msg/args 保持延迟格式化；2026-12-21 起）。2026-12-21 复核 `src/game_auto`：`except` 体只有 `pass` 的处理点 73 处（AST 扫描，含窄类型），其中宽口径（`Exception`/`BaseException`）19 处、全部带原因注释（0 处无注释）。高风险吞业务异常的一律补 `logger.debug`/`exception`（事件回调、DB 计数、会话收尾），基础设施自身的保留 `pass` 但写清"为什么不能记日志（递归）"，防御性枚举/清理按调用面窄化成 `psutil.Error`/`OSError` 或补 debug。**残留口径**：这 19 处不要求一次性全补注释（历史遗留集中在抽卡缓存解码、Qt 对象生命周期、日志桥接这类"到这儿也没别的可做"的面），按「改到哪清到哪」处理；新增或本次改动到的点必须带原因注释或已窄化。审计口径提醒：搜索工具对含空格的短语（`except Exception`）返回空，用 `Exception:` 查行号再本地复核。
## Scope Notes

- Startup sign behavior should be shared through startup_sign_runner.py rather than duplicated separately in QML and CLI flows.
- Keep project-visible notes like this file concise and focused on repeated engineering pitfalls.
- **测试桩一律用明显假的账号标识**（2026-12-05 起）：OCR mock / API 罐头响应 / cookie 桩里的 UID、昵称、account_id 必须是编造值（250000000001 / 100000001 这类），不照抄实机截图或事故取证里的真实数据；桩值是惰性填充或桩内自洽比对，真值没有测试价值只会把账号标识带进公开仓库。

## 配置写入规则（2026-11-09 审计 P1-1 起）

- **app_config.json 的所有读-改-写必须走 `settings.manager` 锁内入口**：单键/单段写用 `update_*` 系列，任意段的复合读改写用 `update_config(mutator)`（mutator 直接改传入 dict）。模块自带线程锁，`load()` 返回深拷贝（改返回值不影响缓存）。
- **禁止** `cfg = load(); cfg[...] = ...; save(cfg)` 两段式（两次持锁之间会放锁，跨线程后写者用旧快照整文档覆盖先写者）；**禁止**绕过 manager 直接 `atomic_write_json(APP_CONFIG_PATH, ...)` / 自管加解密链——startup_sign_runner / daily_checker / email_reporter / webui.auth / scheduler 曾各自绕行，2026-11-09 已全部收敛，新代码别开新洞。
- `flow_configs.json` 的读-改-写（GUI `_save_wool_flow_field` / WebUI `api/wool.toggle`）全程持 `settings.paths.FLOW_CONFIG_LOCK`，新写方同样要持锁。
- 跨进程（`maintenance/settings_gui.py`）保存前必须 `cm.load(force=True)` 从盘重读，否则本进程陈旧快照整文档回滚主 GUI 的写入；进程级互斥（msvcrt 文件锁）尚未实现，settings_gui 只改 qbittorrent/log/global 段，别扩到 scheduled_tasks/凭据段。
- **维护执行器必须取互斥锁**（2026-11-10 起）：`generic_workflow_runner` / `screen_task_runner` 入口调 `services.instance_lock.acquire_aux_lock("maintenance")`，拿不到即拒绝执行——两边都是实点击抢前台，与生产 GUI 批处理并发会互相把对方窗口切到前台、点击落进对方流程。新增同类"实操作"维护脚本一律先取锁。
## 代码注释规范（2026-10-24 起分阶段补全）

分阶段给自有代码补详细注释，**只加注释不改任何逻辑**，每文件完成后 py_compile 验证。
- 语言一律中文；风格对齐 AGENTS.md：讲"为什么/约束/坑"，不复述代码字面意思。
- 模块 docstring：职责、数据流（从哪来到哪去）、与其他模块的关系、不变量与坑。
- 公共函数 docstring：契约（参数/返回/副作用/失败模式）。
- 行内注释只标非直观处：魔法数字来源、顺序约束、竞态窗口、踩过的坑。
- **排除**：`flet/`（内嵌第三方框架）、`ui/flet_app.py` + `ui/flet/`（已停维护）、
  `data/reference/temp_project/`（参考项目副本，随 data/ 忽略）、`artifacts/`（测试已带注释）。
- 阶段：①判定与数据核心（tracker/task_batch_runner/discovery/解析器）
  ②任务执行层（controller/flow_runner/ocr_tester/click_sequence/process_supervisor）
  ③客户端 API 层 ④启动器与诊断 ⑤bridge/workflow_db/webui。
### 阶段进度（2026-10-24）

- **阶段① 已完成**：daily_progress_tracker（模块数据流/UPSERT 语义/判定契约/
  is_all_success 陷阱）、discovery（四层瀑布/包装器识别/缓存回读/安全边界）、
  task_batch_runner（模块总览/run_task_batch/_run_single_task 分支地图/三个
  数据结构/三个 verdict 助手）、7 个解析器（_today_key/查找函数一行注释；
  模块 docstring 原本就齐）。全部 py_compile 通过，done_today/nte_dayvalue
  回归 ALL PASS。
- 踩坑：批量插 docstring 的脚本必须按 def 的实际缩进插入（类方法 8 空格、
  嵌套函数更深）——已两次修错缩进，后续阶段（bridge 大量类方法）务必注意。
- 阶段②起从 automation_controller.py 开始（执行层与 batch_runner 互为表里）。

--------------------------------------------------------------------------------
## 工程化基线（2026-10-29 起）

- **测试目录**：纯逻辑回归套件统一在 `tests/suite_*.py`（从 `artifacts/test_*.py`
  迁入，文件名日期后缀不变；本文旧段里出现的 `artifacts/test_xxx_日期.py` 按此映射到
  `tests/suite_xxx_日期.py`）。`tests/test_suites.py` 逐个子进程跑，隔离各套件的
  monkeypatch；新增套件按 `suite_*.py` 命名即自动纳入，并必须登记 `tests/ci_suites.txt`。
  - **套件禁写生产库（2026-11-22 起）**：套件用假 hwnd（`1`/`1234`）调流程时，
    失败取证要自己打桩（`mock.patch.object(模块, "_record_failure")`）；代码侧另有
    兜底——`is_test_process() and is_production_data_path(目标路径)` 同时成立才
    拒写（目标改成临时库照写，套件自建库测 DB 是合法用法）。已铺三处：
    `flow_diagnostics.record_failure`（不截图不写库）、`DailyProgressTracker.record_task`
    （假进度：`wuwa/script_script` 就是这么进日报的）、`WorkflowDB.set_task_meta`
    （月度/周常门控）。起因：白荆套件往生产库写了 138 条 hwnd 假的"没有截图的
    失败"，复盘对着 GUI「最近失败记录」质询「这是什么情况，也不留证据」。
  - **配置内容不参与回归断言（2026-12-10 定案，取代 2026-12-05 的双份比对口径）**：
    `flow_configs.json` / `flow_configs.example.json` 属**运行时可改数据**——用户随时
    会改步骤、键值、开关。套件不得把「两份不一致 / 某键不存在 / 步骤名或顺序变了 /
    某步骤没配某字段」判 FAIL；要验证行为就在套件内**构造配置字典**，不要读仓库里的
    配置文件做断言。2026-12-10 已清空全部 52 个读配置的套件（纯配置断言函数删除，
    混合测试改为内联固定样例），并删除 `tests/flow_config_contract.py` 与
    `suite_zzz_monthly_main_screen_20261021.py`。新增套件再写配置内容断言视为违规。
  - **套件不读本机流程开关（2026-12-14 起）**：`is_periodic_flow_enabled` 第一级读
    `app_config.periodic_flow_switches`（GUI「随日常自动执行」卡片写入），优先于
    `flow_configs.json` 的 `enabled`，只打桩第二级的套件会被本机个人开关短路。
    调 `is_periodic_flow_enabled` / `_run_pending_*_flow` 的套件在 `sys.path.insert`
    后加 `from isolate_periodic_switches import install; install()`（测试进程内剔除该键，
    生产行为不变）。读库门控同理：`WORKFLOW_DB_PATH` 指向临时库，别读生产
    `workflow.sqlite3` 的当日标记。
  - **沙箱临时目录垫片（2026-11-22 起）**：DSH workspace-write 沙箱下
    `tempfile.mkdtemp/TemporaryDirectory` 的 mode=0700 会建出受保护 DACL，
    受限令牌写不进自己建的目录（WinError 5，约 40 套件假红；默认权限
    `os.mkdir` 正常——不是工作区 ACL 缺陷）。`tests/sandbox_temp.py` 把
    `tempfile.mkdtemp` 换成默认权限版；**新套件用到 tempfile 目录 API 时**，
    在 `sys.path.insert` 后加 `from sandbox_temp import install; install()`
    （conftest 已覆盖 pytest 路径，直跑路径靠套件自己装）。临时库/夹具一律
    放 `.temp` 或系统 temp，**别放 `data/`**（生产目录，会被"测试进程不写
    生产库"守卫拦，见 05-daily-progress）。

    **实测矩阵（2026-11-22，受限令牌、工作区内，venv 3.13 与内置 3.12 双解释器
    同结果；.temp / data/cache / 系统 temp 三处位置同结果）**：

    | 建目录方式 | 建目录 | 往里写文件 | 能读它的权限 |
    |---|---|---|---|
    | `os.makedirs(p)` / `os.mkdir(p)` / `os.mkdir(p, 0o755)` | ✅ | ✅ | ✅ |
    | `os.mkdir(p, 0o700)` | ✅ | ❌ PermissionError | ❌ 连 icacls 都 Access is denied |
    | `tempfile.mkdtemp()` / `TemporaryDirectory()` | ✅ | ❌ WinError 5 | ❌ |

    机制：带 mode=0700 建目录写出的是**受保护 DACL**（丢掉继承），沙箱受限
    令牌（CodexSandboxUsers / S-1-4-* 能力组）拿不到任何授权——目录建完自己
    立刻进不去，也删不掉；不带 mode 则继承父目录授权，一切正常。文件类
    `tempfile.mkstemp / NamedTemporaryFile` 不受影响（实测可写）。
    **推论**：① 沙箱里建目录永远别带 mode；② 0700 目录一旦建出来就是死目录，
    沙箱内无解，只能沙箱外 `rmdir /s /q`；③ 这不是工作区 ACL 缺陷，跑 ACL
    修复脚本没用（diagnose-windows-sandbox-acl 流程已走过，审批无应答未执行，
    结论以本矩阵为准）。
  - **默认快回归（2026-11-16 起）**：`.venv\Scripts\python.exe -m pytest tests -q`
    跑 `GAMEAUTO_TEST_TIER=fast`，即 ci 清单减去 `LOCAL_HEAVY_SUITES`（真机 OCR /
    >30s / 依赖会被改写的本机文件）；结尾打印最慢 10 个套件耗时。
    **耗时不要在文档里写死**：以每轮结尾打印的最慢 10 项为准。清单条数同理——
    套件文件数 / include / exclude 一律看
    [项目说明文档 §16](../项目说明文档.md)（`tools/docs_stats.py` 实时统计），
    正文不再抄具体数字。
  - 需要完整验证时显式 `GAMEAUTO_TEST_TIER=full ...`（含真机套件，可能十几分钟）；
    CI 用 `GAMEAUTO_TEST_TIER=ci ...`（跑清单全部 include）。被跳过的套件在 pytest
    结果里以 skip + 原因呈现，不计为通过。
- **测试禁锁实现写法**（2026-11-13 起）：套件里禁止「读源码文本断言某段代码存在」
  的写法锁——注释、日志文案、类型注解、精确调用格式（含参数排版）、「旧代码已
  删除」墓碑都不许锁；改一处措辞就红、重构必误报，且基本都有行为等价物。允许的
  例外只有**接线锚点**：巨型入口函数无法在测试里真调用时，允许用
  `inspect.getsource(具体函数)` 或源码子串检查**稳定标识符**（函数名/内建动作名/
  配置键），优先 `hasattr`；函数存在性一律 `hasattr` 不做源码子串。QML 结构用
  离屏实例化 + `findChild` 验证，不 grep `.qml` 文本。
- **artifacts/ 留什么**：截图证据 + 依赖本机日志/游戏配置/真实屏幕的真机脚本
  （如 wool_claim_logs、wool_flow_fixes、stamina_configs、genshin/starrail_launcher 的
  app_config 断言）。纯逻辑测试不要再往 artifacts 放；**套件夹具尤其不许写
  `data/artifacts`**——2026-11-22 审计在这里捡到一个套件留下的 0 字节
  `_minimax_fake_api.log`，夹具该写 `data/cache/` 或临时目录，收尾删掉。
- **依赖单一来源**：`requirements.txt` 是唯一人工清单，`services/dependency_manager.py`
  运行时解析它（import 名例外表 `IMPORT_NAME_BY_PACKAGE`），**不要再硬编码第二份包列表**。
  新增依赖只改 requirements.txt，然后在本机验证并运行
  `.venv\Scripts\python.exe tools\refresh_requirements_lock.py` 刷新 `requirements.lock`。
- **锁文件**：`requirements.lock` 是已验证环境的精确快照（含 `onnxruntime-gpu`，
  **绝不含 CPU 版 onnxruntime**——会让 onnxocr 静默降级）。安装必须 `--no-deps` 回放。
- **安装入口**：统一 `setup_deps.bat`（普通权限；检测到管理员会用 explorer 降权重启）。
  GUI/CLI 启动**只检查不安装**，缺包提示运行 setup_deps.bat。**禁止**恢复启动时提权
  pip install（`run_full_dependency_check` 已无 auto_install 参数）。
- **静态检查**：`pyproject.toml` 配 ruff 规则（E9/F401/F821/F822/F823/F841/E722/E731/E741/E501/
  W292/W293/F541；2026-12-12 在零噪音类基础上扩入未用导入、未用变量、歧义变量名、lambda 赋值、
  超长行，全量清零后常开；2026-12-26 再扩入 bugbear `B`、圈复杂度 `C901`（阈值 20）、
  写法简化 `SIM`、异常处理 `TRY`，存量全量清零后常开），前端 CI 门禁是
  `regression.yml` 里不参与分片的 `lint` job；开发工具在 `requirements-dev.txt`；
  `pyproject.toml` 不放运行时依赖，避免第三份清单。
  - C901 存量豁免：超过阈值 20 的既有函数在定义行挂 `# noqa: C901` 逐个锁定，新代码不得再超标；
    拆分/重构后顺手删掉标记，别把 noqa 当永久护身符。
  - TRY 的 `TRY003`（异常消息内联）、`TRY300`（try/else）、`TRY301`（try 内 raise）、`TRY004`
    （类型错误抛 ValueError）存量豁免，原因写在 `pyproject.toml` 的 `ignore` 注释里；
    `TRY400`（except 里别用 logger.error 丢堆栈）、`TRY401`（logger.exception 别重复打异常对象）常开。
  - E402（模块导入不在文件顶部）**刻意不开**：`settings/manager.py`、`ui/webui/app.py` 等
    是 `sys.path`/环境变量引导后的有意导入，开规则等于逼着逐处加 noqa。
  - 新代码必须 `ruff check .` 零违规；确实需要的副作用导入（如 `pyhuskarui.*_rc` 资源注册）
    写 `import x  # noqa: F401  原因`，不要改成"删掉再报错"。
- **打包元数据（2026-12-26 起）**：`pyproject.toml` 补了 `[build-system]` + `[project]`
  （name=`game-auto`、CalVer 版本号、两个 console script），只为让开发机拿得到
  `pip install -e .`、可查的版本号与 `game-auto` 命令，**部署方式不变**（仍走
  `setup_deps.bat` + `requirements.lock`）。
  - 版本号唯一真相在 `src/game_auto/__init__.py` 的 `__version__`，由
    `[tool.setuptools.dynamic]` 静态读取（不 import 包，包里有重依赖）。发版只改那一行，
    别另建 `version.py`。口径是 CalVer，跟 `docs/changelog/` 的日期标题对齐——
    用户报 bug 时报版本号就能落到哪批改动，不当兼容性契约用。
  - 依赖仍不写进 `[project].dependencies`（留空），`requirements.txt` / `requirements.lock`
    是唯一来源；加依赖只改 requirements.txt，不往 TOML 抄包清单。
  - **只支持 `-e`，且必须 `--no-deps`**：`assets/`、`data/`、`src/onnxocr`（vendored
    OneDragon OCR）都在包目录之外，`settings/_layout.py` 的 `BASE_DIR` 又靠
    `Path(__file__).parents[3]` 反推仓库根——非 -e 安装会把它们全算成 site-packages，
    装完必然起不来。所以**不发布 wheel、文档里不写 `pip install .`**。
  - `[tool.setuptools.packages.find]` 的 `include = ["game_auto*"]` 是有意的：排除 vendored `src/onnxocr`。
- **类型检查（2026-11-30 起，只走云端）**：mypy 配置在 `pyproject.toml` 的 `[tool.mypy]`，
  CI 是 `.github/workflows/typecheck.yml`，门禁脚本 `tools/typecheck_gate.py`。
  口径是**增量**不是全库清零——注解率约 75%，直接开必红一片，所以把当前水位钉在
  `.github/typecheck_baseline.json`，只拦"比基线更差"。
  - **基线数字只能 `python tools/typecheck_gate.py --update` 回写，禁止手改**，否则水位失真。
  - 修掉一批错误后重跑 `--update` 把水位调低；降到 0 后把 `allow_failure` 改 `false` 转硬门禁。
  - 本机沙箱装不上 mypy 时走云端：手动触发 typecheck workflow 并勾 `update_baseline`，
    把产物里的 json 提交回仓库。
  - 新报错优先**收窄检查范围或补注解**，不要靠调高基线数字绕过去。
  - 与 ruff 分工：ruff 管语法级（E9/F821 等），mypy 管类型，两者互不替代。
- **Bridge 拆分**：`ui/bridge.py` 只保留核心状态、Qt 属性/信号与事件分发；各视图的
  `@Slot` 实现在 `ui/bridge_views/`（click_sequence / setup / automation / scheduler /
  daily / gacha / disk_manager / tool_manager 八个 mixin，PySide6 会把 mixin 里的 Slot/Property/Signal 注册进最终
  QObject），后台领域逻辑仍在 `ui/bridge_backends/`。**新逻辑按视图放对应 mixin 或 backend，
  不要再往 bridge.py 堆**；单文件目标 <1000 行。
- **run_flow 拆分**：内建动作分发 `_dispatch_step_action`、失败取证
  `_collect_failure_evidence` 已抽成模块函数；动作清单统一用 `_BUILTIN_ACTIONS`。
  单步执行的四块也已抽出（2026-12-12）：`_parse_step_spec`（步骤字典 → `_StepSpec`，
  30+ 个隐式字段一次摊平）、`_locate_step_target`（定位轮询，返回 `_StepLocateResult`）、
  `_click_step_target`（悬停/仅确认/点击 + 点击后窗口刷新）、
  `_next_step_after_failure`（失败计数 + 「回退上一步 / 重试当前步 / 耗尽」路由）。
  **契约**：循环下标 `i` 仍由 `run_flow` 的 while 持有，helper 只返回下一个下标或
  带 `stopped` 标记的定位结果，不要在 helper 里自行 `return False`；三条失败链的
  计数口径不同（未匹配/确认失败走 `_next_step_after_failure`，内建动作失败走
  `_retry_prev_should_backoff` 且不重试当前步），改之前先读三个分支的注释。
- **`execute_task` 拆分**（2026-12-12）：启动配置选择 `_select_launch_config`、启动后
  专用接管 `_run_post_launch_hooks`（nte / nshm / nte_start / 白荆，按 `launch_config`
  的 `post_launch_*` 键分发）、监控结果判定 `_settle_task_result` 已抽成方法；
  `execute_task` 只保留「准备段顺序脚本 + 三次调用 + try/finally 骨架」。**契约**：
  ① helper 一律用返回值交结果，`_run_post_launch_hooks` 回 `None` 才进监控阶段；
  ② `launch_started_at` / `script_pid` 两个赋值必须留在 `execute_task` 帧内——finally
  的出口时长靠 `locals()` 取前者，看门狗回调 `_on_task_stall` 靠闭包读后者，挪进
  helper 会静默失效（时长记 0 / 止损杀不到脚本进程）；③ `script_choice` 在
  `_select_launch_config` 里可能被默认成第一项，后续快照登记与 `_monitor_game` 认的是
  返回的生效值；④ 启动前准备段（弹窗清理 / 预清理 / 前置流程 / 等窗口）故意不抽——
  每一步失败时杀不杀进程的口径各不相同（前置/启动失败不杀脚本，进主界面失败连脚本
  一起杀，窗口未就绪一个都不杀），留在入口里按顺序读才看得清。helper 里清进程传
  原始 `config` 而非合并后的 `launch_config`，沿用拆分前口径。
- **内建动作注册表（2026-12-12 起）**：`_dispatch_step_action` 不再是 if/elif 分支
  链，实现规格统一在 `foreground_flow_runner._STEP_ACTION_SPECS`：一行 =
  `(模块, 函数, 成功日志文案, 调用形态)`，形态只有 step / timeout / bare / enter
  四种（签名见各自 `_call_*_style`）。新增内建动作 = `BUILTIN_ACTIONS` 加一项 +
  表里加一行，普通形态不用写任何逻辑代码；套不上形态才写 `_act_xxx` 直方并标
  `custom`。成功日志与「步骤失败: 名称 (原因)」前缀由 dispatch 统一生成，
  `_act_*` 只回原始说明，别再自己拼前缀。表缺项、形态名写错、目标模块/函数名拼错
  都由 `tests/suite_flow_config_schema_20261212.py` 判红（解析源码，不 import
  runtime，避免缺包假红）。
## 运行时数据目录（2026-10-29 起）

- 所有运行时数据统一放 `data/`：
  - `data/logs/`：auto_runner.log、看门狗 dump；
  - `data/artifacts/`：失败截图、白荆验证图、本地真机脚本；
  - `data/cache/`：第三方配置备份、各接口缓存、月度重跑队列；
  - `data/workflow.sqlite3`：本机偏好与运行数据库（含 WAL 文件）。
- 包代码统一在 `src/game_auto/`（src 布局）；根目录只保留 `src/`、`assets/`（模板与点击序列）、
  `scripts/`（启动脚本）、`data/`、`docs/`、`tests/`、`tools/` 与配置。
  运行时导入需把 `src/` 加进 `PYTHONPATH`（启动脚本已自动处理；pytest 由 `pythonpath=src` 处理）。
  - **启动批处理约束（2026-12-22 起）**：根目录与 `scripts/start/` 的用户入口各自直接转调
    `scripts/launchers/`，不得再串成三层；`scripts/launchers/` 下 `PACKAGE_DIR` 与 `PROJECT_DIR`
    都是仓库根，`cd /d` 必须在仓库根。批处理一律保存为**纯 ASCII、无 BOM、CRLF**（BOM 会让
    首行变成带 `U+FEFF` 的 `@echo` 报错；`>nul` 也不要在 Git Bash 字符串里被改写成 `/dev/null`）。
    Flet 命名的入口只是兼容别名，必须转调 `start_gui_admin.bat`，禁止再启动 `game_auto.ui.flet_app`。
    GUI/CLI 两份 launcher 共用的 PYTHONPATH 设置、解释器选择、`cd /d`、UAC 自提权与异常 `pause`
    只在 `scripts/launchers/_launcher_common.bat` 保留一份；`start_*_admin.bat` 仅声明
    `GAME_AUTO_LAUNCH_MODE` / `GAME_AUTO_LAUNCH_MODULE` / `GAME_AUTO_LAUNCHER` 后 `call` 它，
    新增同类入口也照此办理，别再复制整段模板。
  资源路径统一由 `settings/paths.py` 的 `ASSETS_DIR` / `TEMPLATES_DIR` / `CLICK_SEQUENCES_DIR`
  给出；新增模板写到 `assets/templates/`，flow 配置里写 `assets/templates/xxx.png` 相对路径。
- 一次性迁移脚本：`tools/migrate_data_layout_20261029.py`（关闭 GUI/CLI 后运行；
  会同步把 app_config 的 `log.dir` 改成 `data/logs`，并修正本地 artifacts 脚本的相对路径）。
- 本文旧段落里出现的 `logs/…`、`artifacts/…`、`storage/cache/…`、根目录
  `workflow.sqlite3` 一律按新的 `data/` 路径理解。`storage/` 目录现在只放
  SQLite 访问层代码，不再存缓存。

## 文件所有者归还登录用户（2026-12-19 起）

- 管理员（UAC 提权）进程的令牌默认所有者是 `BUILTIN\Administrators`，它落盘的
  `app_config.json`、日志、证据图、缓存、`workflow.sqlite3` 等会变成管理员组所有，
  普通权限下编辑/删除/同步都受限（用户实报「有时候会导致问题」）。**新增保存点
  落盘后必须调用 `services.file_ownership.ensure_owner_full_control(路径)`**：
  走 `settings.manager.atomic_write_json` 的自动覆盖；直写点（图片 `.save`、
  `write_text`、`shutil.copy2`、`os.replace`、日志 handler、SQLite 建库等）手动调。
- 目标用户取 WTS 交互登录会话的用户：进程自身在交互会话时优先取本会话（多会话
  下谁拉起进程就归谁），会话 0 的进程（计划任务/SYSTEM/服务）枚举活动/已连接
  会话，都取不到才回退进程用户。函数永不抛异常、失败按错误码节流告警且
  不阻断保存；**禁止**把权限异常上抛到保存链路，也**禁止**改成每次保存拉起
  `icacls`/`takeown` 子进程（开销与口径都差）。
- 所有者已是登录用户时提前返回 True、不重复写 DACL；只有所有者不符（提权进程
  新落盘）才改所有者并合并一条显式「登录用户完全控制」ACE，目录用可继承 ACE。
- 存量修复：`app/gui.py` / `app/cli.py` 启动边界调 `start_ownership_repair_async()`，
  后台扫默认范围（配置 + `data/{logs,artifacts,cache,backups,tmp}` + 数据库 +
  点击序列），跳过 `data/okww` / `reference` / `models` 等大目录。新增运行时保存
  目录/资产保存根时同步加进 `file_ownership._default_repair_targets()`。
- 回归：`tests/suite_file_ownership_20261219.py`；真机核对方式：管理员启动 GUI
  保存一次配置后 `(Get-Acl app_config.json).Owner` 应为登录用户而不是
  `BUILTIN\Administrators`。

## 工作区卫生（2026-11-17 起定案）

**根目录禁止堆临时产物，用完即删。** 适用于所有 AI 会话（Claude Code / Trae /
Kilo / Qoder / WorkBuddy / 星辰等）与人工操作：

- 一次性脚本、探针、中间产物放**系统临时目录**或 `.temp/`（已 gitignore），
  **绝不落在仓库根**；根目录出现 `_tmp_*`、`tmp*`、`*_tmp*`、`pytest-of-*`、
  `ga_*` 等一律视为未清理的垃圾。
- 任务收尾动作：删除本任务产生的临时文件/目录/截图/探针脚本——**收尾即清理，
  不等用户提醒**。pytest/mkdtemp 的临时目录在套件 finally 里回收。
- 并行会话正在写入的产物（按 mtime 判断，几分钟内活跃）不删，等其收尾；
  已在 changelog 里宣告收尾的会话遗留物可清。
- 有保留价值的产物进正式目录：截图/工件 `data/artifacts/`，脚本入 `tools/`，
  套件入 `tests/`——**不放根目录**。
- **改前快照交给 git，不再留 `.bak`（2026-12-23 起）**：改代码/测试/文档前不留
  `.bak` 或 `*.bak_日期_标记` 恢复点——历史由 git 管（`git diff`、`git show HEAD:<path>`），
  代码目录里的备份文件既干扰检索，又可能被文件扫描/打包工具误收进分发包。确需保留的
  本机快照放 `data/backups/`（已忽略）。
- `app_config.json.bak`（`_BACKUP_SUFFIX` 只有这一个）是程序自动备份 + 主文件损坏时的恢复契约，**必须留在原地**，不属于垃圾（不入库，但磁盘上要保留）；带日期/标签后缀的 `*.bak_*`（如 `app_config.json.bak_20261205_pre_nshm`、`flow_configs.json.bak_20261204_azur_titlepage`）是编辑会话留的恢复点，清出代码目录，确需留档归档到 `data/backups/`。
- **套件/脚本自建临时目录必须显式 `dir=` 钉到 `data/cache/`**（gitignored）：
  本机 Git Bash 的 `TEMP=/tmp` 不存在，绕过 pytest 直跑 python/套件时
  tempfile 一路回退 **cwd（仓库根）**——11-16 conftest 修过 pytest 侧，
  2026-11-18 又在四个直跑套件复发
  （根目录 ga_git_ver_×15 + tmp×9）。sqlite 的 `order by` 排序临时文件
  同理报 unable to open，连接上 `PRAGMA temp_store = MEMORY`。
- 兜底（2026-12-10）：`tests/sandbox_temp.py` 的 `install()` 检测 `tempfile.gettempdir()`
  是否已回退 cwd，回退就钉到可写目录（TEMP / `%LOCALAPPDATA%\Temp` /
  `%SYSTEMROOT%\Temp` 优先，兜底仓库 `.temp`），没回退不动平台设置；直跑套件
  也覆盖，不用每条路径自己判断。当天根目录扫出 69 个 tmp* + 40 个 ga_*/wb_* 目录。

## 入库文件禁止本机绝对路径（2026-12-12 起）

入库文件（`docs/`、`tests/`、`AGENTS.md`、`README.md`）**一律不写本机绝对路径**。
起因：2026-12-12 全仓扫描，`docs/` 与 `tests/` 里有 20 余处「盘符 + 仓库 / 游戏 / 数据
目录」形式的绝对路径、`%USERPROFILE%` 下的真实用户目录，以及 `file:///` 本机 URI；既把开发机
盘符与目录布局带进公开仓库，也把套件钉死在作者本机（换机 clone 直接 ImportError
或断言必红）。`tests/ci_suites.txt` 当时已有一条 `!suite_okhna_daily_items…` 就是
为绕开这类写死路径而退出 CI 的。

- **仓库内路径从 `__file__` 推导**：`PROJECT_ROOT = Path(__file__).resolve().parents[1]`，
  `sys.path.insert(0, str(PROJECT_ROOT / "src"))`。禁止
  `sys.path.insert(0, "<盘符>:/…/src")` 这种写死仓库路径的写法——同一仓库换个目录就
  import 不到。
- **仓库外路径按「app_config 登记 → 环境变量覆盖 → SKIP」三层解析，缺文件 SKIP 而不是 FAIL**：
  某个工具装在哪儿，用户本来就登记在 `app_config.json` 里（`apps.GenshinImpact.bettergi_log_monitor.log_dir`、
  `apps.HonkaiStarRail._discovery.script_exe_path` 等），套件直接读这份本机配置取路径——既不
  把路径写进仓库，也不用每台机器记环境变量；`BETTERGI_LOG_DIR` / `M7A_CONFIG` / `OK_HNA_ROOT`
  只作临时覆盖，两者都拿不到就 `SKIP` 并打印原因。**外部工具/游戏装在哪不是回归契约**，
  找不到不能判红。
- **固定系统位置写环境变量形式**：`%ProgramFiles%\…`、`%ProgramData%\…`、
  `%LOCALAPPDATA%\…`、`%USERPROFILE%\…`；文档里的示例路径用占位符
  `<数据盘>:\data\…`、`<ProgramFiles>\Game\…`、`<ProjectsRoot>\autoGame\…`
  （`04-game-flows` / `overview-2026-11` 早就是这个写法，照它抄）。
- **测试夹具必须是一眼可辨的假值**：`X:\labs\…`、`E:\a\b`、`C:\tools`、`D:\libs`、
  `C:/fake/game.exe` 这类；不要照抄本机真实安装位置或真实用户目录（Star Rail /
  DoubaoWork / 小浣熊快捷方式这类真实路径第一版就是照抄事故现场留下的）。
- **文档链接禁止 `file:///` 本机 URI**，用仓库相对路径（`src/game_auto/games/registry.py`）。
- 复核办法（提交前顺手跑一遍，再人工分辨合成值）：
  `Get-ChildItem docs,tests -Recurse -Include *.md,*.py,*.txt | Select-String '[A-Za-z]:[\\/]'`
  命中项只允许占位符、环境变量、`qrc:/` 与上面那类假路径。`*.bak_*` 备份已被
  `.gitignore` 挡住，不算入库内容。

## 变更记录约定

- 每次改动在 [docs/changelog.md](../changelog.md) 对应日期下**追加一行**，
  只写"做了什么 / 为什么"；实现细节与踩坑写进本目录对应分篇，不写进 changelog。
- 新增游戏：在 `games/` 加一个 `GameProfile` 模块并 `register()`，不要再手改
  `settings/defaults.py`、`game_update_calendar.py`、`task_batch_runner.py` 的映射表。

> AI生成
