# Game Auto Agent Notes

本文件是**索引**：具体约定已按主题拆到 `docs/conventions/`，改代码前先读对应分篇。

## 必读顺序

| 分篇 | 内容 | 何时必读 |
|---|---|---|
| [01-workflow.md](docs/conventions/01-workflow.md) | 执行工作流、依赖规则、日志规则、注释规范、工程化基线、数据目录 | 任何改动 |
| [02-credentials-security.md](docs/conventions/02-credentials-security.md) | DPAPI 凭据、米游社/库街区协议事实、WebUI 安全 | 碰凭据、签到、WebUI |
| [03-ui-qml.md](docs/conventions/03-ui-qml.md) | QML 视图回收、PyHuskarUI 避坑、@Slot 返回值、桥接 | 改 UI/QML/bridge |
| [04-game-flows.md](docs/conventions/04-game-flows.md) | 各游戏进入主界面、日常/月度流程、页面判定铁律；按游戏拆在 `04-game-flows/`（zzz/wuwa/nikki/hsr/genshin/baijing/yihuan/endfield/azur/petit-planet/nshm/silver-palace/nexus-anima + gacha/monthly-shops） | 改流程或模板点击 |
| [05-daily-progress.md](docs/conventions/05-daily-progress.md) | 每日进度口径、API 回填、日志复核、签到双写 | 改进度/日报/统计 |
| [06-robustness.md](docs/conventions/06-robustness.md) | 长等待可中断、OCR 铁律、fail-safe、finally 收尾、失败诊断；按主题拆在 `06-robustness/`（stability / ocr-and-templates / window-and-input / logging-and-guards / failure-diagnosis） | 改执行链路 |
| [07-operations.md](docs/conventions/07-operations.md) | 定时任务补跑、更新日历、薅羊毛、月度合成/周常；按主题拆在 `07-operations/`（wool-sites / wool-troubleshooting / scheduling / monthly-and-shops） | 改调度与后台任务 |
| [08-game-config.md](docs/conventions/08-game-config.md) | 第三方脚本刷本配置、flow_configs 本地/示例拆分 | 改刷本配置 |

## 游戏档案（插件式）

包代码在 `src/game_auto/`（src 布局）。本目录各分篇里出现的包内路径
（`runtime/`、`ui/`、`services/`、`settings/` 等）都相对 `src/game_auto/`；
`assets/`、`data/`、`docs/`、`tests/`、`tools/`、`scripts/` 相对仓库根。

新增游戏只需在 `src/game_auto/games/` 下加一个模块：构造 `GameProfile` 并 `register()`。
身份、默认配置、日常日志解析/合并、月商店、更新窗口、专项视图 key 都由
[games/registry.py](src/game_auto/games/registry.py) 自动发现，
settings / bridge / 批处理 / 更新日历无需再改映射表。

## Git 推送代理坑

- 全局 git 代理 `http.proxy=http://127.0.0.1:7897`（Clash 系）。代理客户端没开时
  push 报 `Failed to connect to github.com:443 over proxy 127.0.0.1`（端口无监听）。
- 绕开：`git -c http.proxy= -c https.proxy= push origin master`（2026-11-14 实测
  直连可用、推送成功）。用临时 `-c` 参数，**别动全局代理配置**——代理客户端在线
  时仍走它；空串 `-c http.proxy=` 只覆盖单次命令。

## 沙箱临时目录坑（对所有 AI 会话生效）

DSH workspace-write 沙箱里**建目录永远别带 mode=0700**（2026-11-22 实测，
venv 3.13 / 内置 3.12 双解释器、.temp / data/cache / 系统 temp 三处位置同结果）：

| 建目录方式 | 建目录 | 往里写文件 | 能读它的权限 |
|---|---|---|---|
| `os.makedirs(p)` / `os.mkdir(p)` / `os.mkdir(p, 0o755)` | ✅ | ✅ | ✅ |
| `os.mkdir(p, 0o700)` | ✅ | ❌ PermissionError | ❌ 连 icacls 都 Access is denied |
| `tempfile.mkdtemp()` / `TemporaryDirectory()` | ✅ | ❌ WinError 5 | ❌ |

- 机制：0700 建目录写出**受保护 DACL**（丢继承），沙箱受限令牌拿不到授权——
  建完自己立刻进不去、删不掉；不带 mode 则继承父目录授权，一切正常。
  文件类 `mkstemp / NamedTemporaryFile` 不受影响。
- 这不是工作区 ACL 缺陷，跑 ACL 修复脚本没用。0700 死目录只能沙箱外
  `rmdir /s /q` 清。
- 测试已铺垫片 `tests/sandbox_temp.py`（替换 mkdtemp 为默认权限版）；新套件
  用 tempfile 目录 API 要接 `install()`，详见
  [01-workflow.md](docs/conventions/01-workflow.md) 工程化基线节。

## 工作区卫生（对所有 AI 会话生效）

**根目录禁止堆临时产物，用完即删。** 一次性脚本/探针/中间产物放系统临时目录
或 `.temp/`（已 gitignore），收尾时删除本任务产生的临时文件——不等用户提醒。
详见 [01-workflow.md](docs/conventions/01-workflow.md) 的「工作区卫生」节。
（2026-11-17 用户拍板，起因：根目录又堆了一堆与项目无关的临时文件。）

**改前快照交给 git，不再留 `.bak`**（2026-12-23 起）：改代码/文档/测试前不留
`.bak` / `*.bak_日期_标记` 恢复点（用 `git diff` / `git show HEAD:<path>`）；确需留档的
本机快照放 `data/backups/`（已忽略）。只有程序自动备份 `app_config.json.bak`
必须留在根目录。

**入库文件禁止本机绝对路径**（2026-12-12 起）：`docs/`、`tests/`、本文件与 README 里
不写 `E:\...`、`C:/Users/...`、`file:///...` 这类本机路径，改用 `Path(__file__)` 推导、 <!-- hygiene: allow-path -->
环境变量或 `<数据盘>` / `%ProgramFiles%` 占位符。详见
[01-workflow.md](docs/conventions/01-workflow.md) 的「入库文件禁止本机绝对路径」节。

## 变更记录

每次改动在 [docs/changelog.md](docs/changelog.md) 追加一行（只写"做了什么/为什么"）。

**文档里的数量不写死**（2026-12-21 起）：文件数/流程数/套件数/Signal 数这类会漂的数字，
正文一律引用 `docs/项目说明文档.md` §16，由 `python tools/docs_stats.py --write` 生成；
改了代码没回写就由 `tests/suite_docs_stats.py` 判红。清单本来就是"唯一真相"的
（`tests/ci_suites.txt`、`flow_configs.example.json`）直接引用文件，别再抄第三份。

> AI生成
