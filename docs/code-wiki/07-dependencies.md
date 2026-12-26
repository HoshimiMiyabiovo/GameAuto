# 07 · 依赖关系

本篇分三层：**包内模块依赖**、**第三方 Python 依赖**、**外部二进制/可选工具**。

---

## 1. 包内依赖

### 1.1 设计目标分层

```
app/  ui/                      （入口与界面）
      ↓
runtime/                       （编排执行）
      ↓
services/  games/  clients/    （领域服务/档案/外部接口）
      ↓
settings/  storage/            （配置/路径/数据库）
```

规则：

- `runtime` 可以依赖 `services/games/clients/gacha/settings/storage`；
- `services` 可以依赖 `settings/storage/clients/games`（仅函数内读注册表），**禁止依赖 `runtime/ui`**；
- `games` 只描述元数据，**禁止依赖 `settings/services/runtime/ui`**（防初始化顺序与环路）；
- `settings` 是配置与路径底座，**禁止依赖 `runtime/ui`**（`settings/_layout` 零内部依赖，`defaults` 对 `games` 惰性读取）；
- `ui` 可以依赖一切，但业务逻辑放 `runtime/services`，且 `ui.webui` **禁止依赖 `ui.bridge`/`ui.bridge_views`**（经 `ui.bridge_registry` 桥接）。

### 1.2 实际顶层 import 矩阵（`from ..X` 位于模块顶层）

| 来源 \ 依赖 | app | ui | runtime | services | games | clients | gacha | settings | storage |
|---|---|---|---|---|---|---|---|---|---|
| `app` | — | — | ✓ | ✓ | — | — | — | ✓ | — |
| `ui` | — | — | ✓ | ✓ | — | — | — | ✓ | — |
| `runtime` | — | — | — | ✓ | ✓ | — | ✓ | ✓ | — |
| `services` | — | — | — | — | — | ✓ | — | ✓ | ✓ |
| `games` | — | — | — | — | — | — | — | — | — |
| `clients` | — | — | — | ✓ | — | — | — | — | — |
| `gacha` | — | — | — | ✓ | — | — | — | ✓ | ✓ |
| `settings` | — | — | — | ✓ | — | — | — | — | — |
| `storage` | — | — | — | ✓ | — | — | — | ✓ | — |

实测证据（顶层 import 与惰性跨层说明）：

| 边 | 位置 | 说明 |
|---|---|---|
| `settings → services` | `settings/manager.py:42` | `services.file_ownership`；`launch_task_catalog` 改在 `settings/__init__.py` 惰性读取 |
| `settings → games`（惰性） | `settings/defaults.py:41,153` | `_ensure_game_defaults()` 与 `prune_retired_launcher_options()` 函数内读取 `games` 注册表 |
| `storage → settings / services` | `storage/workflow_db.py:10-11` | `settings.paths` 写入守卫、`services.file_ownership` 属主辅助 |
| `services → clients` | `services/startup_sign_runner.py` 等 | 签到与状态编排 |
| `services → games`（惰性） | `script_version_check.py:226`、`disk_usage.py:87`、`game_shot_service.py:178`、`game_update_calendar.py:126` | 函数内延迟读取注册表档案 / 标识 / 更新日历映射 |
| `clients → services` | `clients/daily_checker.py:33` | `credential_store.load_wuwa_kujiequ_profile` |
| `runtime → gacha / games` | 抽卡同步与流程执行入口 | `clients`/`storage` 仅在函数内按需导入 |
| `gacha → storage / services` | 各导入器 | `WorkflowDB` 落库与凭据/路径辅助 |

### 1.3 架构解耦与依赖守卫（2026-12-25 清环与消逆向）

全库已消除所有显式模块导入环（AST 有向图含函数内导入 **0 个强连通分量**）以及全部 `settings/services/games/storage → runtime/ui` 逆向依赖：

| 原问题 | 解耦落地 |
|---|---|
| `settings.discovery` / `services.script_tool_installer` → `runtime.process_supervisor` | `ProcessSnapshot`/`ProcessSupervisor` 下沉至 `services/process_supervisor.py`（`discovery` 类型走 `TYPE_CHECKING`，执行期函数内导入），`runtime/process_supervisor.py` 保留兼容重导出 |
| `services.game_shot_service` → `runtime.ocr_click_tester.grab_screen` | 截屏实现下沉至 `services/screen_capture.py`，`runtime/ocr_click_tester.py` 直接复用 |
| `services.automation_batch` → `runtime.task_batch_runner` | 抽出 `TaskBatchHooks` 与 `register_batch_executor()` 依赖倒置接口，由 `runtime/task_batch_runner.py` 注册默认执行器 |
| 执行器内核 + OCR + 薅羊毛 17 模块环 | 抽出零 `runtime` 内部依赖叶子模块 `runtime/flow_primitives.py`，CUDA 精度/DLL 初始化迁入 `onnxocr_precision.py`，薅羊毛动作收敛为 `act_*` 上下文入口 |
| 白荆回廊 13 模块环 | 抽出共享基础 `runtime/baijing_core.py` 与零售店共享 `runtime/baijing_retail.py`，收敛为单向 DAG（`baijing_flow`/`baijing_daily` 保留兼容导出） |
| `settings` ↔ `games` 注册表 / `game_update_calendar` / `paths ↔ file_ownership` 环 | 抽出纯标准库底座 `settings/_layout.py`；提醒构建函数下沉至 `services/game_update_calendar.py`；`games` 零外部导入；`settings` 与 `defaults` 通过 `__getattr__` 惰性读取注册表 |
| `ui.bridge` ↔ `ui.bridge_views.gacha` ↔ `ui.webui.app` ↔ `ui.webui.api.automation` 环 | 抽出 `ui/bridge_registry.py`（`set_active_bridge` / `get_active_bridge`），`webui/api/automation.py` 只依赖注册中心 |

由 `tests/suite_module_dependency_guard_20261225.py` 在 CI 持续校验：零强连通分量、单向分层约束、导入顺序无关性与重入守卫。

**新增跨层依赖的原则**：

1. 优先把共用逻辑下沉到 `settings/_layout`、`services/` 或独立 registry 模块；
2. 必须跨层调用上层能力时，用**回调/注册表依赖倒置**，禁止底层直接 `import runtime` 或 `ui`；
3. 禁止 `services`/`settings`/`storage` 导入 `runtime`/`ui`，禁止 `games` 导入 `settings`/`services`/`runtime`/`ui`。

### 1.4 关键模块级初始化顺序

```
import settings
  → 只在顶层加载 settings._layout（零内部依赖）
  → 读取 APPS / APP_ORDER / QBITTORRENT / SCRIPT_TOOLS 时经 __getattr__ 惰性执行 _ensure_runtime_loaded()
  → 首次读取 settings.defaults.DEFAULT_APPS 等时触发 games.registry._discover()（带 _DISCOVERING 重入保护）
  → 逐个 import games/<game>.py（只读 games/base，零外部包依赖）
  → 即使先单独 import games.<game> 再 import settings，注册表与 DEFAULT_APPS 仍保持全量一致
```

因此：

- `games/*.py` 禁止依赖 `settings`/`services`/`runtime`/`ui`，且 `games.registry._discover()` 重入时会显式抛出 `RuntimeError`；
- `services/dependency_manager.py` 顶层仍避免过早拉起重依赖；
- `app/gui.py` 把 `dependency_manager` 放在最前，Qt 相关 import 延后到 `_launch_qml_ui` 内部。

---

## 2. 第三方 Python 依赖

唯一人工清单：`requirements.txt`（**不要**在 `pyproject.toml` 再声明依赖）。
`requirements.lock` 是已验证环境（Python 3.13）的精确快照，安装用 `--no-deps` 回放。

`pyproject.toml` 自 2026-12-26 起另有 `[project]` 打包元数据：只用于 `pip install -e . --no-deps`
（可编辑安装）、可查版本号与 `game-auto` / `game-auto-cli` 入口点。`dependencies` 恒为空串清单，
版本号唯一真相是 `src/game_auto/__init__.py::__version__`（CalVer）。**非 `-e` 安装不可用**：
`assets/`、`data/`、`src/onnxocr` 都在包目录外，`BASE_DIR` 靠 `Path(__file__).parents[3]` 反推仓库根。

### 2.1 分组

| 组 | 包 | 用途 |
|---|---|---|
| 系统/进程 | `psutil`、`pywin32`、`pynput` | 进程管理、Win32 API/DPAPI、全局热键 |
| 自动化 | `pyautogui`、`opencv-python`、`Pillow`、`numpy`、`windows-capture` | 点击、模板匹配、图像处理、WGC 截图 |
| GUI | `PySide6>=6.8.3,<6.9`、`pyhuskarui>=0.6.0` | QML 运行时与控件库（版本敏感：6.10 会炸 HuskarUI） |
| 旧 GUI | `flet>=0.28.0` | Flet 回退界面 |
| WebUI | `fastapi`、`uvicorn[standard]`、`websockets`、`pydantic` | 远程面板 |
| OCR | `onnxruntime-gpu>=1.20`、`shapely`、`pyclipper`、`pytesseract` | onnxocr PP-OCRv6（vendored）；`pytesseract` 为可选兜底绑定 |
| 公告 OCR | `rapidocr-onnxruntime` | 鸣潮长图活动识别（纯 CPU，自含模型） |
| 协议/加密 | `genshin`、`rsa`、`pycryptodome`、`browser-cookie3`、`qrcode` | 米哈游协议、库街区/塔吉多签名、浏览器 Cookie、扫码登录 |
| 数据 | `openpyxl`、`ruamel.yaml`、`py7zr` | 鸣潮 XLSX、YAML round-trip、7z 解压 |

### 2.2 版本与安装约束

| 约束 | 原因 |
|---|---|
| `PySide6>=6.8.3,<6.9` | PyHuskarUI 0.6.x 与 Qt 6.10+ 不兼容（ParallelAnimation 报错） |
| 必须 `onnxruntime-gpu`，不能装 CPU 版 `onnxruntime` | CPU 版会让 onnxocr 静默降级；`setup_deps.bat` 会校验 `CUDAExecutionProvider` |
| `ruamel.yaml` 而不是 PyYAML | 需要保留注释/键顺序做 round-trip |
| 安装必须普通权限 | 提权进程里 pip install 攻击面过大；`setup_deps.bat` 检测到管理员会用 explorer 降权重启 |
| 启动只检查不安装 | `dependency_manager` 只报告缺失，安装统一 `setup_deps.bat` |

### 2.3 开发依赖（`requirements-dev.txt`）

`pytest`（回归）、`ruff`（静态检查）、`mypy`（CI 增量类型门禁）。
这些**不进入**运行时 lock。

### 2.4 静态检查排除项

`pyproject.toml` 的 ruff / mypy 均排除：

- `src/onnxocr/`：vendored 第三方 OCR；
- `ui/flet_app.py`（以及配置中预留的 `ui/flet/`）：停维护的 Flet 界面；
- `data/reference/`、`artifacts/`：参考副本与本地证据；
- `tools/flet/`。

ruff 启用的规则集：`E9/F401/F821/F822/F823/F841/E722/E731/E741/E501/W292/W293/F541`
（2026-12-12 扩入 F401/F841/E741/E731/E501 并全量清零，CI 由 `regression.yml` 的 `lint` job 拦截）。
mypy 走增量门禁：基线在 `.github/typecheck_baseline.json`，只拦"比基线更差"。

---

## 3. 外部二进制与可选工具

| 依赖 | 是否入库 | 缺失影响 | 补法 |
|---|---|---|---|
| `tools/tesseract/` | 否（~251MB） | 仅 OCR 兜底；主 OCR onnxocr 不受影响 | 安装 Tesseract 5.x 加入 PATH，或拷到该目录 |
| `tools/flet/` | 否（~216MB） | 旧 Flet 界面不可用 | 不用旧界面可忽略 |
| `src/onnxocr/` | **是** | 主 OCR 引擎 | vendored OnnxOCR/OneDragon fork |
| 第三方游戏脚本（BetterGI/ok-ww/…） | 否 | 对应游戏无法自动化 | 脚本管理页一键安装或自行安装 |
| 游戏本体/官方启动器 | 否 | 无法启动游戏 | 用户自行安装 |
| `data/artifacts/ref_*.png` | 否 | 仅文档引用，不影响运行 | 看代码比例常量即可 |

---

## 4. 新增依赖流程

1. 只改 `requirements.txt`（必要时在 `IMPORT_NAME_BY_PACKAGE` 登记包名 ≠ import 名的例外）；
2. 本机普通权限安装并验证功能；
3. 运行 `tools/refresh_requirements_lock.py` 刷新 `requirements.lock`；
4. 确认没有引入 CPU 版 `onnxruntime`；
5. 若新增的是可选/重依赖，优先函数内惰性导入，避免拖慢 GUI 启动；
6. 在 `docs/changelog.md` 追加一行。

> AI生成
