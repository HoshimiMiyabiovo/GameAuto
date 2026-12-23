# 08 · 运行、测试与运维

---

## 1. 环境要求

| 项 | 要求 |
|---|---|
| 操作系统 | Windows 10/11（大量 Win32 API、UIPI、WGC） |
| Python | 3.13+（`requirements.lock` 冻结于 3.13） |
| 权限 | GUI/CLI **必须管理员**；`setup_deps.bat` **必须普通权限** |
| GPU | 建议 NVIDIA + CUDA；无 CUDA 时 onnxocr 退回 CPU（明显变慢） |
| 磁盘 | 游戏与第三方脚本自备；`tools/tesseract`、`tools/flet` 可选 |

---

## 2. 安装

```bat
:: 普通权限（检测到管理员会用 explorer 降权重启）
setup_deps.bat
```

步骤（[setup_deps.bat](../../setup_deps.bat)）：

1. 创建 `.venv`（优先 `uv venv --python 3.13`，否则 `python -m venv`）；
2. `requirements.lock` 存在性检查；
3. `pip/uv install --no-deps -r requirements.lock`（精确回放，避免 CPU 版 onnxruntime 覆盖 GPU 版）；
4. 校验 `onnxruntime.get_available_providers()` 是否包含 `CUDAExecutionProvider`，缺了只警告；
5. 安装 `requirements-dev.txt`（pytest/ruff/mypy）；
6. 检查可选 Tesseract。

自检（不需要提权、不启动游戏、不写个人配置）：

```bat
.venv\Scripts\python.exe -m pytest tests -q
```

---

## 3. 启动

| 入口 | 命令/文件 | 说明 |
|---|---|---|
| GUI | 根目录 `00_START_HERE_GUI_ADMIN.bat` 或 `scripts/start/00_START_GUI_ADMIN.bat` | 推荐；两者都直达 `scripts/launchers/start_gui_admin.bat` |
| CLI | `scripts/start/00_START_CLI_ADMIN.bat` | 跑完弹 MessageBox 报告 |
| CLI 单任务 | `python -m game_auto.app.cli <app_key> [script_choice]` | 需先 `PYTHONPATH=src` |
| 强制重跑 | `python -m game_auto.app.cli --force` | 跳过"今日已完成" |
| 旧 Flet 命名入口 | 根目录或 `scripts/start/` 下的 `*FLET_ADMIN.bat` | 兼容别名：提示 Flet 已停维护并启动 QML GUI |
| WebUI | 设置账号后随 GUI 自动启动 `http://127.0.0.1:60171` | 也可 `python -m game_auto.ui.webui.app` |

手动包模式（调试）：

```bat
set PYTHONPATH=%CD%\src
.venv\Scripts\python.exe -m game_auto.app.gui
```

**改 Python/QML/flow_configs 后必须重启 GUI**（无热加载）。

---

## 4. 首次配置

1. GUI 启动检测 `settings.manager.is_setup_completed()`，未完成进入 `setup_wizard`；
2. 向导页 `getSetupItems()` 由 `games` 注册表生成，逐项填：
   - 游戏本体/启动器路径；
   - 第三方脚本启动器路径；
   - QB 下载工具、羊毛客户端、XM/重聚等非游戏条目；
3. `saveSetupPaths()` 写 `app_config.json` 的 `apps.*.launcher` / `launcher_options[i].launcher`；
4. 保存后 `refresh_runtime_config(force=True)`，`_discovery` 自动发现接管未填项；
5. 签到凭据在对应专项页填写（凭据输入统一用 `CredentialInput.qml`）。

`app_config.example.json` 顶层结构：

```
_version / _comment / setup_completed / app_order / apps
wuwa_kujiequ / mihoyo_sign / nikki / tajiduo_sign
endfield_protocol / skendfield_sign / popup_dismiss
```

`apps` 内容由 `DEFAULT_APPS` 自动补全，example 里可以为空。

---

## 5. 测试体系

### 5.1 组织方式

- 套件本体：`tests/suite_*.py`，独立脚本，内部打印 PASS/FAIL，失败以非零码退出；
- 调度器：`tests/test_suites.py` 逐个子进程运行（隔离 monkeypatch，崩溃不扩散）；
- 清单：`tests/ci_suites.txt` 每行一个套件；`!suite_x.py  # 原因` 表示不进 CI；
- 漂移闸门：`test_manifest_covers_all_suites` 要求所有 `suite_*.py` 都在清单里；
- 条数：**不写死**——套件文件数与清单 include/exclude 条数见
  [项目说明文档 §16](../项目说明文档.md)（`tools/docs_stats.py` 实时统计）。

### 5.2 分档（`GAMEAUTO_TEST_TIER`）

| 档位 | 行为 | 典型用途 |
|---|---|---|
| `fast`（默认） | 跑清单 include，再排除 `LOCAL_HEAVY_SUITES`（真机 OCR / >30s / 依赖本机会被改写的文件） | 日常改代码回归 |
| `ci` | 跑清单全部 include | CI |
| `full` | 跑全部 `suite_*.py`（含真机/慢套件） | 发版前/大改 |

其他环境变量：

| 变量 | 作用 |
|---|---|
| `GAMEAUTO_TEST_SHARD=i/n` | 按序号取模分片（CI 三片并行） |
| `GAMEAUTO_TEST_SUITE_TIMEOUT_SEC` | 单套件超时（默认 300s，CI 600s） |
| `GAMEAUTO_TEST_MODE=1` | 显式标记测试进程（禁写生产库） |

每轮结束打印最慢 10 个套件；**不要在文档里写死耗时**。

### 5.3 命令

```bat
:: fast 档（默认）
.venv\Scripts\python.exe -m pytest tests -q

:: CI 档
set GAMEAUTO_TEST_TIER=ci && .venv\Scripts\python.exe -m pytest tests -q

:: full 档
set GAMEAUTO_TEST_TIER=full && .venv\Scripts\python.exe -m pytest tests -q

:: 单套件直跑
.venv\Scripts\python.exe tests\suite_xxx.py
```

### 5.4 测试硬约定

| 约定 | 原因 |
|---|---|
| 新增套件必须登记 `tests/ci_suites.txt` | 漂移闸门会红 |
| 套件禁写生产库 | `is_test_process() and is_production_data_path()` 双条件拒写；套件夹具写临时目录或 `data/cache/` |
| 配置内容不作为断言 | `flow_configs.json` 是运行时可改数据；要测行为就在套件内构造配置字典 |
| 不锁源码文本 | 只允许 `inspect.getsource` 检查稳定标识符或 `hasattr`；QML 用离屏实例化 `findChild` |
| `tempfile` 目录 API 接 `tests/sandbox_temp.install()` | 沙箱下 `mkdtemp` 的 0700 目录写不进去 |
| 测试桩用明显的假账号 | 不照抄实机 UID/昵称/截图 |
| 外部工具/游戏路径三层解析 | app_config 登记 → 环境变量 → SKIP（不是 FAIL） |

### 5.5 CI

| workflow | 触发 | 内容 |
|---|---|---|
| `.github/workflows/regression.yml` | `src/tests/assets/data/models/依赖清单` 变更、PR、手动 | Windows runner，3 分片并行，`GAMEAUTO_TEST_TIER=ci`，单套件 600s；先从 example 复制 `flow_configs.json` |
| `.github/workflows/typecheck.yml` | `src/**/*.py`、`pyproject.toml`、基线文件变更 | 只装 mypy，跑 `tools/typecheck_gate.py --check` 增量门禁 |

---

## 6. 静态检查

```bat
:: 语法/未定义名/空异常等窄规则集
.venv\Scripts\ruff.exe check .

:: 类型检查（本地可选，CI 走增量门禁）
python tools\typecheck_gate.py --check
```

| 工具 | 规则/口径 |
|---|---|
| ruff | `E9/F401/F821/F822/F823/F841/E722/E731/E741/E501/W292/W293/F541`，line-length 140，target py313；CI 由 `regression.yml` 的 `lint` job 执行 |
| mypy | 增量门禁：基线 `.github/typecheck_baseline.json`，只拦新增错误；`check_untyped_defs=true`，`ignore_missing_imports=true` |

基线数字只能 `python tools/typecheck_gate.py --update` 回写，禁止手改。

---

## 7. 诊断工具

| 工具 | 用途 |
|---|---|
| `tools/flow_failure_report.py --days 7 --top 20 --verbose` | 按（流程, 步骤）聚合失败次数 + 当帧 OCR + 证据截图 |
| `tools/qml_geometry_smoke.py` | offscreen 加载 QML 视图，打印几何树，排查卡片塌缩/溢出 |
| `tools/typecheck_gate.py` | mypy 基线检查/更新 |
| `tools/refresh_requirements_lock.py` | 依赖变更后刷新锁文件 |
| `tools/bench_ocr_engines.py` | OCR 引擎基准 |
| `tools/fetch_wiki_snapshot.py` | wiki 快照抓取（串行、失败即停） |
| `tools/azur_capture_elevated.py` | 蓝色星原提权抓包子进程 |
| `tools/kill_silver_palace_admin.py` | 自动 UAC 提权强杀卡死的白银之城进程（`--dry-run` 只列出） |
| `tools/migrate_data_layout_20261029.py` | 一次性数据目录迁移 |

日志与证据位置：

| 路径 | 内容 |
|---|---|
| `data/logs/auto_runner.log` | 主日志，按天轮转，永久保留 |
| `data/logs/watchdog_main_thread.log` | 主线程卡死栈 |
| `data/logs/watchdog_task_heartbeat.log` | 任务线程卡死栈 |
| `data/artifacts/flow_failures/` | 失败截图（14 天滚动清理） |
| `data/artifacts/monthly_shop/` | 月度采购证据（长期保留） |
| `data/artifacts/game_shots/` | 热键截图（长期保留） |
| `data/artifacts/baijing_verify/` | 白荆验证图（7 天） |
| `data/cache/` | 接口缓存、配置备份、羊毛账本、更新补跑队列 |
| `data/workflow.sqlite3` | 本机运行数据库（WAL） |

---

## 8. 常见故障排查

| 现象 | 可能原因 | 处理 |
|---|---|---|
| 启动闪退/提示已有实例 | 上次异常退出留下实例锁 | 锁在 `%TEMP%\game_auto\`；正常退出会释放，确认无残留进程后可删除锁文件 |
| UAC 弹窗被取消 | `ShellExecuteW` 返回 ≤32 | 右键管理员运行，或使用 `*_ADMIN.bat` |
| 点击游戏无效 | 权限不一致（UIPI） | GUI 与游戏都必须是管理员 |
| GUI 提示缺少依赖 | `requirements.lock` 未装或装了 CPU 版 onnxruntime | 普通权限重跑 `setup_deps.bat` |
| OCR 很慢/识别为空 | 无 CUDA / 窗口不可用 | 确认 `onnxruntime-gpu`；窗口最小化时 OCR 按设计返回空 |
| 切视图刷 `QtQuick.Dialogs` 警告 | Qt 受保护模块被 qrc 抢先加载 | `app/gui.py` 已前插 PySide6/qml；仍有警告看启动日志 |
| 代理相关报错 | 系统代理未启动 | `network_preflight` 会提示"系统代理未启动"；启动代理或关闭系统代理 |
| git push 失败 `Failed to connect ... 7897` | 全局代理未开 | 临时 `git -c http.proxy= -c https.proxy= push origin master`，不要改全局配置 |
| 套件大量 WinError 5 | 沙箱下 `tempfile.mkdtemp` 0700 目录 | 套件接 `sandbox_temp.install()`；临时目录钉到 `.temp`/系统 temp |
| 日报没收到 | 退出时 daemon 线程被杀 | 退出清理最多等 150s；不要在发信前强制杀进程 |
| 维护日任务被跳过 | 官方公告维护窗口 | 正常行为；bridge 会按开服时间排队补跑 |

---

## 9. 开发改动的验证顺序

1. `py_compile` / ruff 检查改动文件；
2. 跑同名或相关 `tests/suite_*.py`；
3. 涉及接口/配置键的改动，补一条行为回归并登记 `ci_suites.txt`；
4. 涉及 UI/QML 的改动，离屏加载或重启 GUI 实测；
5. 涉及执行链的改动，优先跑 dry-run/单任务（CLI 指定 app_key）；
6. 收尾删除临时产物（根目录禁止堆临时文件）。

> AI生成
