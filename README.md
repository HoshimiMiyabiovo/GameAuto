# Game Auto —— 游戏自动化助手

一键启动多款二次元游戏的第三方自动化脚本，支持日常签到、自动化运行、错误监控与自动恢复，以及抽卡（跃迁/祈愿）记录分析与可视化。

## 支持的游戏与自动化方案

| 游戏 | 自动化方案 | 签到/数据源 |
|---|---|---|
| 原神 (Genshin Impact) | BetterGI | 米游社 |
| 崩坏：星穹铁道 (Honkai: Star Rail) | StarRail OneDragon / March7th Assistant | 米游社 |
| 绝区零 (Zenless Zone Zero) | OneDragon 一条龙（直连）/ ScriptChainer | 米游社 |
| 鸣潮 (Wuthering Waves) | ok-ww | 库街区 |
| 明日方舟：终末地 (Arknights: Endfield) | ok-ef | 森空岛签到 + 协议终端/森空岛官方数据 |
| 异环 (Neverness to Everness) | ok-nte + 前置流程 | 塔吉多（BBS + 游戏） |
| 无限暖暖 (Infinity Nikki) | whimbox (OneDragon) | — |
| 白荆回廊 | 内置模板流程（`runtime/baijing_flow.py`） | — |
| 因缘精灵 (Nexus Anima) | ok-hna（`module_mode` 常驻 headless runner，默认关，需管理员） | — |
| 蓝色星原：旅谣 (Azur Promilia) | ok-ap（游戏本体必须经官方启动器，直拉起不来） | — |
| 星布谷地 (Petit Planet) | 仅档案预注册（暂无日常流程与第三方脚本） | — |
| 逆水寒手游 | 启动 + 登录接管 + 日课看板 + 战令领取 + 主页回赞（内置 OCR 流程，暂无第三方脚本；启动器链需提权） | — |
| 白银之城 (Silver Palace) | 仅档案预注册（暂无日常流程与第三方脚本；启动器链需提权，客户端带 ACE 反作弊） | — |

另有两款传统游戏的图像模板自动化：赛尔号脱机（XM）、重聚脱机（CJ），可作为独立虚拟任务插入执行顺序。

> **注意：** 本项目仅负责**编排和监控**这些第三方自动化脚本，你需要自行安装对应游戏的自动化工具。

## 功能特性

- **GUI & CLI 双入口**：默认 GUI 基于 PySide6 + QML + HuskarUI（`app/gui.py`），首次启动有配置向导（`SetupWizardView`）；旧 Flet 界面已在 12-25 死代码清理中整体删除（`ui/flet_app.py` 不再存在，`flet` 也不再是依赖），只留下两个 Flet 命名的启动批处理做兼容转发
- **Agent 本地控制面**：MCP / CLI / 回环 HTTP 网关（默认关闭，一次性 Bearer token、权限分档、审计 JSONL），可查状态/日志/失败记录、启停批次、暂停恢复、截图/OCR、租约下点击按键；`POST /v1/reload` 提供受控重启，配置在读取边界重读、代码/QML 通过换进程生效，详见 [docs/agent/README.md](docs/agent/README.md)
- **每日签到**：启动前自动跑米游社（原神/星铁/绝区零）、库街区（鸣潮）、塔吉多（异环 BBS+游戏）、森空岛（终末地）。米游社 cookie_token 过期会用 stoken 自动刷新；塔吉多 token 失效可用配置的手机号+密码自动重登
- **脚本管理**：侧边栏「脚本管理」页集中展示各第三方脚本的本地/最新版本，ok-ww / ok-ef / ok-nte / March7th / BetterGI 支持一键下载安装与换血式更新（进度可取消、sha256 校验、运行中拒绝），安装根目录默认 `data/script_tools/` 且全局/每工具可自定义；档案里共登记 **10 个工具**，另有 ok-ap / 星铁一条龙 / whimbox / ZZZ OneDragon 提供发布页直达，ScriptChainer 上游仓库不明、只查本地版本
- **每日进度**：汇总各游戏当日日常完成度（体力/活跃度/周本等），鸣潮每日数据卡片在专项页可直接刷新
- **终末地数据中心**：支持第三方协议终端（`end-api.shallow.ink`）与森空岛官方数据两条查询链路（后者复用签到 token，无需额外注册）
- **异环角色数据中心**：塔吉多游戏名片一次查询拉回猎人/鉴定/大亨等级、角色练度（弧盘/空幕/混频等级/觉醒/羁遇）、城市探索、成就、房产、载具与抽卡汇总，塔吉多页内 8 个分区切换（复用签到 Token + Device ID，结果缓存 10 分钟；详细抽卡流水在「抽卡记录」页）
- **自动编排**：按配置顺序依次启动游戏及对应脚本，自动聚焦游戏窗口；任务顺序可在 GUI 里 ↑/↓ 调整并持久化
- **日志监控**：实时监控脚本日志，检测报错或卡死，支持自动重试
- **抽卡分析**：米哈游系 UIGF 格式、终末地 JSON（含 token 同步抓取）、鸣潮 Excel / ADB 抓取、无限暖暖共鸣目录等多种数据源，数据统一落 SQLite
- **前置流程**：支持异环、白荆回廊等需要先启动启动器再点"开始游戏"的图像模板流程
- **邮件通知**：运行结束可发每日报告邮件，邮箱密码经 Windows DPAPI 加密落盘
- **薅羊毛集合**：一键串行跑多款 AI 工具的每日福利领取（MiniMax Code / WorkBuddy / Trae / Qoder / TeleAgent / 码道 Agent Space / AStudio / DuMate / 商汤小浣熊 / 豆包工作 / 灵犀AI助手 / AutoClaw / SCNet 计算服务 / PhanthyWork / WPS 灵犀 等子流程，清单与数量见 [项目说明文档 §16](docs/项目说明文档.md)），GUI/WebUI 可单独启停，失败自动取证截图

## 环境要求

- Windows 10/11 操作系统（大量使用 Win32 API）
- Python 3.13+（实测环境 3.13.4，`requirements.lock` 冻结于 3.13；旧文档曾写 3.10+ 但从未在 3.10 上验证过，2026-11-18 口径对齐）
- 主 OCR：**onnxocr PP-OCRv6**（vendored `src/onnxocr` + `onnxruntime-gpu`）；所有按文字定位点击都走它，建议 NVIDIA 显卡 / CUDA，无 CUDA 会退回 CPU 且明显变慢
- Tesseract：**Python 包 `pytesseract` 由 `setup_deps.bat` 自动安装（必装）**；`tesseract.exe` + `chi_sim` 中文包**可选**，仓库不含二进制（见下节）。仅当 onnxocr v6 返回空或异常时才尝试它；GUI 的「XM Seer 测试」独立工具是唯一硬依赖 `tesseract.exe` 的入口。

### 克隆后仓库里没有什么

`.gitignore` 把「只在作者本机存在」的大文件和个人数据排除了，clone 后这些路径**是空的**：

| 路径 | 体积 | 影响 | 怎么补 |
| --- | --- | --- | --- |
| `tools/tesseract/` | ~251 MB | 仅 OCR 兜底；主 OCR onnxocr v6 不装也能跑，Python 包 `pytesseract` 已由 `setup_deps.bat` 装好 | 安装 Tesseract 5.x 并加入 `PATH`，或把官方安装目录拷到 `tools/tesseract/` |
| `tools/flet/` | ~216 MB | Flet SDK 本地留存；Flet 界面源码与依赖均已删除，代码不再引用它 | 纯历史遗留，可整目录删除 |
| `data/artifacts/ref_*.png` | 若干 | 文档里「见 `ref_xxx.png`」都是本机截图，仓库未收录 | 看代码里的窗口比例常量与注释即可，点击坐标不依赖这些图 |
| `app_config.json`、`flow_configs.json` | — | 每台机器的本地配置 | **首次运行自动从 `.example.json` 复制**，无需手动创建 |

随仓库迁移的是 `assets/templates/`（图像模板）、`requirements.lock` 和 `*.example.json`。
文档里的 `1919x1079` 是**定标来源标注**（当时截图的窗口尺寸），不是运行时分辨率要求；
所有点击坐标都按窗口比例换算。

## 快速开始

```bash
# 1. 克隆项目
git clone <repo-url>
cd game_auto

# 2. 以普通权限安装依赖（uv + requirements.lock 精确复现；不要用管理员运行）
setup_deps.bat

# 3. 先自检：不提权、不启动游戏、不写个人配置，能立刻看到环境是否装好
.venv\Scripts\python.exe -m pytest tests -q
#    默认跑 fast 档（= ci 清单减去真机/慢套件；耗时随清单增长，跑完打印最慢 10 项）；
#    要跑含真机套件的全量用 GAMEAUTO_TEST_TIER=full

# 4. 启动（会弹 UAC；启动时只检查依赖，缺包会提示运行 setup_deps.bat；随后进入配置向导）
```

| 入口 | 说明 |
|---|---|
| `00_START_HERE_GUI_ADMIN.bat` | 根目录推荐入口 → 直接转调 GUI launcher → QML 图形界面 |
| `scripts\start\00_START_GUI_ADMIN.bat` | GUI 备用入口 → 直接转调 GUI launcher → QML 图形界面 |
| `scripts\start\00_START_CLI_ADMIN.bat` | 命令行模式 → 直接转调 CLI launcher |
| `00_START_HERE_FLET_ADMIN.bat` / `scripts\start\00_START_FLET_ADMIN.bat` | Flet 命名的兼容入口：打印一行「Flet UI is unmaintained」后转调同一套 GUI launcher，不加载任何 Flet 代码 |
| `scripts\start\10_OPEN_PROJECT_HOME.bat` | 直接转调 launcher 打开项目目录 |

根目录与 `scripts\start\` 的用户入口各自直接转调 `scripts\launchers\`（最多两层），实际启动逻辑（工作目录锚定仓库根 + 自动提权 + `python -m game_auto...` 包模式启动）集中在 `scripts\launchers\`。

> 所有 GUI / CLI 入口都是 `*_ADMIN.bat`：**需要管理员权限**（Win32 点击与按键要过 UIPI），
> 第一次双击会弹 UAC。第 3 步的自检不需要提权，也不需要任何游戏或账号配置；
> 想先确认「依赖装好没有」，跑它就够了。

### 开发者：可编辑安装（可选）

仓库自带 `[project]` 打包元数据，装成可编辑包后可以用 `game-auto` 命令启动，也能直接查版本号：

```bash
# 依赖仍由 setup_deps.bat 按 requirements.lock 装，--no-deps 是强制的
uv pip install --python .venv\Scripts\python.exe -e . --no-deps

.venv\Scripts\game-auto.exe          # 等同 00_START_HERE_GUI_ADMIN.bat（仍需管理员，UAC 照弹）
.venv\Scripts\game-auto-cli.exe      # 等同 CLI launcher
.venv\Scripts\python.exe -c "import game_auto; print(game_auto.__version__)"
```

- 版本号唯一真相是 `src/game_auto/__init__.py` 的 `__version__`（CalVer，与 `docs/changelog/` 的日期标题对齐）；
  装了可编辑包之后 `importlib.metadata.version("game-auto")` 也是同一个值。
- **只支持 `-e`**：`assets/`、`data/`、`src/onnxocr`（vendored OCR）都在包目录之外，`BASE_DIR` 靠
  `Path(__file__).parents[3]` 反推仓库根，普通安装（`pip install .`）落到 site-packages 后必然起不来，
  所以本仓库不发布 wheel，正式安装仍然是 `setup_deps.bat`。

## 项目结构

```
game_auto/
├── src/game_auto/  # Python 包根（导入路径是 game_auto，运行时需把 src/ 加进 PYTHONPATH）
│   ├── app/            # CLI / GUI 包入口（app/cli.py、app/gui.py）
│   ├── games/          # 游戏档案（插件式）：身份/默认配置/日常日志/月流程/更新窗口/视图 key
│   ├── ui/             # QML 视图（ui/qml/）、PySide6↔QML 桥接（ui/bridge.py + ui/bridge_views/）、
│   │                   #   主题（ui/theme.py）、FastAPI 远程面板（ui/webui/）
│   ├── runtime/        # 运行执行链：编排器、流程执行器、日志监控、OCR 工具
│   ├── services/       # 依赖检查、启动前签到调度、每日进度、邮件报告、各游戏日志解析器
│   ├── clients/        # 米游社 / 库街区 / 塔吉多 / 森空岛等外部接口客户端
│   ├── gacha/          # 各游戏抽卡导入、解析与分析
│   ├── settings/       # 默认配置、路径常量、配置读写（含原子写入）
│   ├── storage/        # SQLite 数据访问层（workflow_db.py；不再存放缓存）
│   └── maintenance/    # 维护脚本与一次性工具（旧配置编辑器、模板种子等）
├── data/           # 运行时数据（不入库）：logs/、artifacts/、cache/、workflow.sqlite3
├── assets/         # 随仓库迁移的资源
│   ├── templates/        # 图像模板流程用的截图模板
│   ├── click_sequences/  # 固定点击序列（录制/回放）
│   └── icon.ico
├── scripts/        # 启动脚本
│   ├── start/            # 用户双击入口（.bat）
│   └── launchers/        # 内部提权与包模式启动脚本（自动把 src/ 加进 PYTHONPATH）
├── tools/          # 工具脚本（入库）；Tesseract 等大二进制本机另放，不入库
├── app_config.json      # 用户覆盖配置与执行顺序（不入库）
└── flow_configs.json    # 图像模板流程定义（XM / CJ / NTE；本地文件，不入库）
```

命令行直接跑模块时需要先加导入路径（启动脚本已自动处理）：

```bat
set PYTHONPATH=%CD%\src
.venv\Scripts\python.exe -m game_auto.app.cli
```

### runtime/ 主要模块

- `automation_controller.py`：核心编排门面（2026-12-24 瘦身后职责拆到 `controller/` 子包：日志队列、进程探测、清理、启动、模块模式、监控、取证、接管钩子）
- `task_batch_runner.py`：CLI / GUI 共用任务批处理层
- `foreground_flow_runner.py`：图像模板 / OCR 流程执行器
- `baijing_flow.py`：白荆回廊游戏内流程（四件套：进游戏/日常/验证/周常）
- `window_detector.py`：窗口检测；`process_supervisor.py` 只是转发到 `services/process_supervisor.py` 的兼容层（真实实现与 `ProcessSnapshot` 都在 services/）
- `bettergi_log_monitor.py`、`ok_ww_log_monitor.py`、`whimbox_log_monitor.py`：运行期日志监控
- `ocr_click_tester.py`：OCR / 点击辅助工具

### clients/ 主要模块

- `mihoyo_sign.py`：米游社签到（原神/星铁/绝区零，stoken 自动刷新）
- `wuwa_kujiequ.py`：库街区签到 + 每日数据；`wuwa_kujiequ_adb.py`：通过 ADB + WebView CDP 从库街区 APP 抓 token
- `tajiduo_sign.py` / `tajiduo_login.py`：塔吉多签到与账密重登
- `skendfield_sign.py`：森空岛签到；`skendfield_data.py`：森空岛官方终末地数据查询（card/detail + 签到日历，整理成便笺/干员/帝江号/地区建设/成就/赛季快照供 GUI 分区展示）
- `endfield_protocol.py`：第三方协议终端数据查询；`endfield_gacha.py`：终末地抽卡记录 token 同步抓取
- `daily_checker.py`：多游戏每日进度汇总

### gacha/ 主要模块

- `hoyo_importer.py` / `hoyo_analysis.py` / `genshin_importer.py` / `genshin_analysis.py`：米哈游系抽卡
- `endfield_analysis.py`：终末地抽卡
- `wuwa_analysis.py`：鸣潮抽卡
- `nikki_resonance_fetch.py` / `nikki_resonance_analysis.py` / `nikki_item_catalog.py`：无限暖暖共鸣（抽卡）

## 配置说明

配置分两层：

- `app_config.json`：项目级共享配置，适合手工编辑或跟随项目迁移（字段参考 `app_config.example.json`）
- `workflow.sqlite3`：本机运行偏好和运行数据，主要由 GUI 自动维护，不建议手工改表

`app_config.json` 关键字段：

- `app_order` — 游戏执行顺序
- `apps` — 各游戏的启动路径、参数、进程名、超时时间等
- `mihoyo_sign` — 米游社签到 Cookie；可选 `device` 段填入真机设备指纹（copy-device-info APK 复制的字段），用于降低便笺查询触发米游社风控（1034/10041）的概率
- `wuwa_kujiequ` — 库街区签到 Token 与角色信息
- `tajiduo_sign` — 塔吉多凭据（含重登手机号+密码）
- `skendfield_sign` — 森空岛凭据
- `endfield_protocol` — 终末地协议终端 api_key / role_id 等
- `nikki` — 无限暖暖相关配置
- `log` — 日志目录与保留份数

简单说：想改"项目应该怎么跑"看 `app_config.json`；想改"这台电脑上我平时怎么用"看 `workflow.sqlite3`（任务勾选、默认脚本方案、抽卡导入记录等）。

## 依赖项

主要 Python 包（完整列表见 `requirements.txt`；`requirements.lock` 是已验证环境的精确快照，安装统一走 `setup_deps.bat`。启动时 `services/dependency_manager.py` 只检查、不安装）：

- `PySide6`（锁定 `>=6.8,<6.9`，兼容 PyHuskarUI）+ `pyhuskarui` — 默认 GUI 框架与 QML 控件库
- `psutil` — 进程管理；`pywin32` — Windows API 与 DPAPI 密码加密
- `pyautogui` / `opencv-python` / `Pillow` — 屏幕自动化与图像模板匹配
- `pytesseract` — 可选 OCR 兜底的 Python 绑定（必装，但不需要对应的 exe）；`onnxruntime-gpu` — **主 OCR 引擎 onnxocr PP-OCRv6**（vendored 于 `src/onnxocr`，必须 GPU 版，CPU 版会静默降级）
- `windows-capture` — 窗口截屏；`numpy` — 图像处理
- `genshin` — 米哈游协议（签到、便笺、stoken 换取）
- `browser-cookie3` — 浏览器 Cookie 提取；`qrcode` — 扫码登录二维码
- `rsa` / `pycryptodome` — 库街区 / 塔吉多接口签名加密
- `openpyxl` — Excel 解析（鸣潮抽卡记录）
- `ruamel.yaml` — 刷本配置（崩铁 March7th / 绝区零 OneDragon）YAML 读写，保留注释与键顺序

## 开发注意

重复踩坑的工程约定（依赖新增规则、日志规则、QML 兼容性避坑、米哈游协议已验证事实等）按主题记录在 [AGENTS.md](AGENTS.md)（索引）与 `docs/conventions/`，改代码前先看对应分篇；每次改动在 [docs/changelog.md](docs/changelog.md) 追加一行。

```bash
# 快回归（tests/suite_*.py 逐个子进程隔离，默认 fast 档；套件数已 200+，别按旧的「约 2 分钟」估，
# 跑完会打印最慢 10 项与实际耗时）
.venv\Scripts\python.exe -m pytest tests -q
# 真机/慢套件全量（十几分钟，显式 opt-in）
set GAMEAUTO_TEST_TIER=full && .venv\Scripts\python.exe -m pytest tests -q

# 静态检查（E9 / F821 / E722 窄规则集）
.venv\Scripts\ruff.exe check .

# 依赖变更后刷新锁文件（先在本机验证，再执行）
.venv\Scripts\python.exe tools\refresh_requirements_lock.py
```

## 免责声明

本项目仅用于**学习和个人便利**目的。使用者应自行遵守相关游戏的服务条款，作者不对因使用本工具导致的账号封禁或其他后果负责。
