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

- `runtime` 可以依赖 `services/games/clients/settings/storage`；
- `services` 可以依赖 `settings/storage/clients`，**不应依赖 `runtime/ui`**；
- `games` 只描述元数据，**禁止依赖 `settings`**（初始化顺序）；
- `settings` 是配置与路径底座，**不应依赖 `runtime/services`**；
- `ui` 可以依赖一切，但业务逻辑放 `runtime/services`，不反向被依赖。

### 1.2 实际顶层 import 矩阵（`from ..X` 位于模块顶层）

| 来源 \ 依赖 | app | ui | runtime | services | games | clients | gacha | settings | storage |
|---|---|---|---|---|---|---|---|---|---|
| `app` | — | ✓ | ✓ | ✓ | — | — | — | ✓ | — |
| `ui` | — | — | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `runtime` | — | — | — | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `services` | — | — | — | — | ✓ | ✓ | — | ✓ | ✓ |
| `games` | — | — | — | — | — | — | — | — | — |
| `clients` | — | — | — | ✓ | — | — | — | ✓ | — |
| `gacha` | — | — | — | — | — | — | — | ✓ | ✓ |
| `settings` | — | — | ✓ | ✓ | ✓ | — | — | — | — |
| `storage` | — | — | — | — | — | — | — | ✓ | — |

实测证据（顶层 import）：

| 边 | 位置 | 说明 |
|---|---|---|
| `settings → runtime` | `settings/discovery.py:38` | `from ..runtime.process_supervisor import ProcessSnapshot, ProcessSupervisor` |
| `settings → services` | `settings/manager.py:42`、`settings/__init__.py:18` | `secure_store`（DPAPI）、`launch_task_catalog.merge_launch_apps` |
| `settings → games` | `settings/defaults.py:11` | 由注册表生成默认配置 |
| `storage → settings` | `storage/workflow_db.py:9` | `is_test_process / is_production_data_path` 写入守卫 |
| `services → clients` | `services/startup_sign_runner.py` | 签到编排 |
| `services → games` | `services/script_version_check.py`（延迟引用）等 | 读 `ScriptToolSpec` |
| `clients → services` | `clients/daily_checker.py:36` | `credential_store.load_wuwa_kujiequ_profile` |
| `runtime → gacha` | 抽卡同步/导入入口 | 抽卡任务由 runtime 触发 |
| `gacha → storage` | 各导入器 | `WorkflowDB` 落库 |

### 1.3 已知反向依赖与处理方式

| 反向依赖 | 为什么存在 | 处理 |
|---|---|---|
| `settings.discovery → runtime.process_supervisor` | 路径发现需要进程快照 | 顶层 import；因此 `dependency_manager` **禁止顶层 import settings**，否则 psutil 缺失时会在依赖检查前先炸 |
| `settings.manager → services.secure_store` | 配置加解密 | `secure_store` 是纯 DPAPI 封装，无重依赖，可接受 |
| `settings → services.launch_task_catalog` | 合并独立虚拟任务 | 该模块只依赖标准库，安全 |
| `clients → services` | 每日检查需要读库街区凭据 | 函数级/顶层混合；`credential_store` 只依赖 storage，安全 |
| `services → runtime`（函数内） | `game_shot_service` 需要 `grab_screen`；`script_tool_installer` 需要进程查杀 | **惰性导入**，避免启动即拉起 OCR/psutil 重依赖 |
| `games → services`（函数内） | `build_maintenance_hint` / `nte.build_progress_hint` 需要更新日历 | **惰性导入**；档案模块顶层只 import `base` |
| `storage → services`（函数内） | `workflow_db` 的凭据加密 | 函数内 `from ..services import secure_store` |

**新增跨层依赖的原则**：

1. 优先把共用逻辑下沉到 `settings`/`storage`/`services`；
2. 必须反向依赖时用**函数内惰性导入**，并写注释说明原因；
3. 禁止 `services` 顶层 import `runtime`/`ui`，禁止 `games` 顶层 import `settings`。

### 1.4 关键模块级初始化顺序

```
import settings
  → settings.defaults
      → games.registry._discover()
          → 逐个 import games/<game>.py
              → games/base（只 import 标准库）
  → settings.discovery（import runtime.process_supervisor → psutil）
  → services.launch_task_catalog
  → apply_runtime_config()  # 首次合并配置
```

因此：

- `games/*.py` 顶层不能 import `settings`，否则 `DEFAULT_APPS` 只拿到部分档案；
- `services/dependency_manager.py` 顶层不能 import `settings`，否则依赖检查自身先失败；
- `app/gui.py` 把 `dependency_manager` 的 import 放在最前，Qt 相关 import 延后到 `_launch_qml_ui` 内部。

---

## 2. 第三方 Python 依赖

唯一人工清单：`requirements.txt`（**不要**在 `pyproject.toml` 再声明依赖）。
`requirements.lock` 是已验证环境（Python 3.13）的精确快照，安装用 `--no-deps` 回放。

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
