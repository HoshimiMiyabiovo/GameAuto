# 第三方脚本一条龙配置与 flow_configs

> 由 AGENTS.md 拆分；改动相关代码前先读本篇。

## 一条龙配置页收口（2026-12-21）

- 用户口径：「不是有一条龙配置页面吗？统一扔到那里，月商店配置也扔过去。主页只留开启结束什么的」。
- **页面**：`ui/qml/views/StaminaConfigView.qml`，侧栏菜单由「脚本刷本配置」改名
  **「一条龙配置」**（`Main.qml` 的 `stamina_config` 项；key / bridge 槽不变）。页面两个页签：
  - 「游戏一条龙配置」= 游戏选择器 + 一张游戏卡：字段按 `FieldSpec.group` 分组渲染
    （`onedragon` = 一条龙任务/跑完关游戏，`stamina` = 刷本/体力）；
  - 「随日常自动执行（月商店 / 周常）」= `PeriodicFlowSwitchesCard`（启用 + 跑完关游戏），
    **2026-12-12 放在自动化主页的那张卡已从 `AutomationView.qml` 搬到本页**（主页只留启用勾、
    顺序、启动方式、运行选项）。
- **`FieldSpec` 新增**：`group`（默认 `stamina`）与 `default`（读不到路径时的回显默认值，
  如 `module_mode.close_game` 缺省=代码默认 True）；`to_dict()` 带 `group`。
- **`file=APP_CONFIG_FILE`（`__app_config__`）伪文件**：适配器字段可落在 `app_config.json`
  （只用于 `apps.<app_key>.module_mode.close_game`）；读取注入 `self.app_config` 快照，
  写入走 `settings.manager.update_config` 锁内读改写（**禁止**把 app_config 当普通文件备份落盘，
  01-workflow 约定）；只写 app 字段时 `write()` 的 `backups` 为空。
- **一条龙字段（group=onedragon）**：
  - 原神 BetterGI：`TaskDefinitions` **全量**任务 → `TaskEnabledList`（原只露体力相关 4 个）；
    `CompletionAction` 5 项下拉（无/关闭游戏/关闭软件/关闭游戏和软件/关机）。
  - 绝区零 OneDragon：`config/01/one_dragon/_group.yml` 的 `app_list[*].enabled` →
    `onedragon_app:<app_id>`（中文名表 `ONEDRAGON_APP_LABELS` 抄自它自己的 `*_const.py`，未录入显示原 id）；
    文件缺失时不加字段不报错。
  - 崩铁 March7th：`ONEDRAGON_TOGGLES` 白名单（每日实训/材料/奖励/邮件/派遣/助战/无名勋礼/兑换码/
    活动/货币战争/差分宇宙/模拟宇宙/深渊/余烬兑换…）；新版配置在 `<根>/userdata/config.yaml`，
    `_resolve_files` 优先 userdata 再退根目录（副本名单在安装根的 assets 下，不能按 config 目录找）。
  - 终末地 ok-ef：`DailyTask.json` 任务分组列表成员开关（`ef_task:<分组>:<任务名>`，如
    其他任务/奖励任务/帝江号任务/农牧任务/战斗任务-演算；「刷体力」仍是 `enable_stamina`）
    + `Exit After Task`。
  - 鸣潮 ok-ww：`module_mode.close_game`（app_config 字段，缺省 True）+ `Use Echo Box`
    + `Additional Tasks` 列表；`Exit After Task` 在模块模式下不生效，不暴露。
  - 异环 ok-nte：`Exit After Task`（DailyTask.json）+ `daily_claim` 的 邮件/活跃度奖励/环期任务奖励
    （文件不存在时不生成 daily 相关字段）。
  - 无限暖暖 whimbox：`OneDragonDefaultSteps.*`（值为字符串 `true/false`，适配器转换 bool，
    description 保留；标签用 description）+ `auto_close_game` 多选列表。
  - 蓝色星原 ok-ap：`家园每日 / 每日收菜 / 一键家园订单 / 更新背包库存`（「委托每日」仍是
    `enable_commission`）。
  - 因缘精灵 ok-hna：`module_mode.close_game`（app_config 字段）+ `DailyActivityTask.日常后执行领取福利`
    + `WelfareTask` 的 领取战令奖励 / 领取邮件附件（文件不存在时不生成）。
  - 白银之城 ok-sp（2026-12-21 补）：`module_mode.runtime_root/configs/OneDragonTask.json` 的 14 个一条龙步骤开关
    （`Run Mall Monthly` / `Run Todo Daily` / `Claim Mail` / `Run Estate` / `Run Stamina` / `Run Detective Pass` /
    `Run Roam Gifts` / `Run Sign In` / `Run Estate Dispatch` / `Run Stage Plan` / `Run Active Boost` /
    `Run Coffee Workshop` / `Run Vine Gambit` / `启用希尔伯特旅馆`，key 为 `od_<json键>`，缺键按 ok-sp
    `ONEDRAGON_DEFAULT_CONFIG` 默认值回显）+ `module_mode.close_game`（app_config 字段，缺省 False）；
    历练（刷本）字段 `Training Category / Training Dungeon / Training Difficulty / Training Multiplier /
    Training Max Runs / Training Stamina Budget / Training Reserve Stamina / Training Queue / Fight In Dungeon`。
    路径同 ok-hna 走 `module_mode.runtime_root`，缺失直接报错；进程守卫含 `SilverPalaceClient-Win64-Shipping.exe`。
    注册表 9 个 → 10 个适配器（页面游戏按钮 10 个）。
- **回归**：`tests/suite_onedragon_config_page_20261221.py`（适配器临时副本读写 + app_config
  伪字段（假 `update_config` 截获）+ QML 离屏页签/分组标题/周期卡接线），已登记
  `tests/ci_suites.txt`；旧周期套件 `suite_periodic_flow_switches_20261212` /
  `suite_periodic_close_switch_20261213` 的宿主锚点改到 `StaminaConfigView.qml` 并断言主页不再挂卡；
  `suite_stamina_view_perf_20261031` 的 stub bridge 补了三个周期流程槽。

## 第三方脚本体力刷本配置（2026-10-28 第一期）

- **页面**：`ui/qml/views/StaminaConfigView.qml`（2026-12-21 起菜单名「一条龙配置」），
  `stamina_config`（已加入 `UiBridge.switchView` 白名单）；bridge 槽
  `getStaminaConfigs()` / `saveStaminaConfig(game_key, json)` /
  `openStaminaConfigFile(game_key)`。
- **适配器**：`services/stamina_configs/`，JSON 五款：原神 BetterGI（`User/OneDragon/默认配置.json`）、
  鸣潮 ok-ww（`DailyTask.json`）、终末地 ok-ef（`DailyBattleTask.json` + `DailyTask.json` 刷体力开关）、
  异环 ok-nte（`DailyRoutineTaskConfigs.json` daily_anomaly）、暖暖 whimbox
  （`configs/config.json` OneDragon）。配置路径从 `app_config.json` 的脚本安装路径
  推导，不写死盘符。
- **下拉来源**：`FieldSpec.options` 有值且非 list 时页面用 `HusSelect`；选项分别来自
  ok-ww 源码 support_tasks/material_option_list、ok-ef 的 `world_map.json`
  stages_dict、ok-nte AnomalyTask 常量、whimbox `setting_options.json`、
  BetterGI `tp.json` MasteryDomain + AutoBoss Pathing 文件名。没有稳定枚举行的
  （如 BetterGI BOSS 队伍名、whimbox 激化材料、周本多选列表）保留输入框；
  可选字段为空时下拉带「(空/保持当前)」。
- **安全规则**：只改白名单字段；写前复制到
  `storage/cache/config_backups/<game>/<file>.<时间>.bak`；同目录临时文件 +
  `os.replace` 原子替换；脚本在跑（或 GameAuto 正在执行该游戏任务）时拒绝写入，
  **只开着游戏不锁**（2026-12-27 起 B 口径，见文末「配置写守卫 B 口径」）；
  未知字段/越界值拒绝。JSON 会按 indent=2 重排，但只影响被写的文件。
- **第二期（2026-10-29 已完成，见文末「刷本配置第二期」）**：崩铁 March7th
  `config.yaml`、绝区零 ZZZ OneDragon `config/01/one_dragon/charge_plan.yml`
  + `config/01/team.yml`。YAML 必须用 `ruamel.yaml` 保留注释/顺序，
  **禁止用 PyYAML dump**（会重排 45KB 配置并丢注释）。
- **回归**：`artifacts/test_stamina_configs_20261028.py`（5 个真实配置临时副本读写、
  备份、非法值/未知字段拒绝、运行中拒绝、bridge 槽接线、Main/QML 接线）；
  `StaminaConfigView.qml` 已用 offscreen + stub bridge 实例化验证。
- **QML 列表角色坑（2026-10-28 实机截图实锤）**：`fieldModel` 不能只用动态
  `value` 角色——第一行是 bool 时 ListModel 会把后续 int/string 全部强转成 bool，
  界面出现「地脉花次数 = false」「BOSS 队伍 = false」。必须显式 `valueText`(string)
  + `boolValue`(bool) 两个角色，保存时按 kind 取对应角色。
- **HusSelect 的 model 会遮蔽外层 delegate 的 model（同日实锤）**：在
  `HusSelect` 内部写 `model.valueText` / `model.allowEmpty` 读到的是它自己的
  选项 ListModel（恒为空），导致当前值匹配不到、回显永远落到第一项「不做…」。
  正确做法：在外层 delegate 定义 `currentValue` / `allowEmpty` 属性，select 用
  `property string sourceValue: fieldCell.currentValue` 读取，`onSourceValueChanged`
  + `Qt.callLater(syncSelection)` 同步 currentIndex。文件里的值本身没坏，是纯回显坑。
- **字段布局**：字段区用 `GridLayout` 双列（窗口 <1000px 自动单列），布尔开关与
  标签同一行、非布尔字段标签在控件上方，避免整行横跨导致“串行”观感。
- **快照 / 双副本坑（2026-10-28 截图实测）**：页面只在打开或点「刷新」时读文件，
  脚本自己的 UI 改配置后不会自动同步；保存只提交 `dirty` 字段，未触碰字段不会
  被旧快照覆盖；卡片显示「有 N 项未保存」。whimbox 有两份安装/配置
  （`whimbox_app` 与 `whimbox_launcher`），**配置路径只跟 `app_config` 里
  InfinityNikki 的 launcher**：whibox 的 bat 会 `cd /d %~dp0`，所以就是
  `<launcher 所在目录>/configs/config.json`。不要按 UI 进程或运行副本切换——UI
  开哪份不影响一条龙实际跑的那份；要换副本就改 `app_config` 的 launcher。
## 因缘精灵 ok-hna 模块模式（2026-11-28）

- **ok-hna 才是因缘精灵的脚本**（`<ProjectsRoot>\autoGame\ok-hna`，独立
  ok-script 3.0.13 工程），不要再说“无脚本”。GameAuto 的 `games/nexus_anima.py`
  已填 `script_name=ok-hna` 与 `module_mode` 默认值；本机
  `app_config.apps.NexusAnima.module_mode` 启用并填机器路径（不入库）：
  `runtime_root=ok-hna 根`、`python_exe=ok-hna/.venv/Scripts/python.exe`、
  `task=DailyActivityTask`、`timeout=2400`、`stall_log_sec=720`、
  `close_game=true`。
- **为什么走 module 模式**：`DailyActivityTask` 自带「启动→日常活跃→消耗精力
  作战→福利领取」一条龙；GameAuto 只需用 ok-hna 的 venv 起
  `tools/okww_module/runner.py`，按 runner 的 task 结果判定。旧链路裸启动游戏
  后只能等游戏退出，无脚本完成信号，必然 30 分钟监控超时并把游戏杀掉
  （11-28 #537 实锤，还打断了 ok-hna 正在盯的游戏）。
- **路径向导里的编辑入口（2026-12-12）**：ok-hna 没有打包 exe，路径是「工程根
  目录 + python.exe」两个值，塞不进 `ScriptToolSpec`（那边按单 launcher 路径
  解析），所以此前只能手改 `app_config.json`。现在由档案字段
  `GameProfile.module_script = ModuleScriptSpec(label="ok-hna")` 声明，路径向导
  按声明自动生成两行（`apps.<app_key>.module_mode.runtime_root` / `python_exe`），
  根目录那行走文件夹选择器并按目录校验存在性（`bridge.checkPathExists(path, true)`）。
  `module_script` 只声明「路径放哪」，**不参与** module_mode 的启停/超时；
  填了路径不会自动把 `enabled` 打开。以后再接 module 模式的脚本，在对应
  `games/*.py` 加一行 `module_script=...` 即可，不用改 bridge；但脚本名必须同时加进
  两处白名单——`automation_controller._module_mode_active` 与
  `task_batch_runner._is_module_mode` 的 `("ok-ww", "ok-hna", "ok-sp")`，漏一处会静默
  落回普通链路（裸启动游戏干等监控超时），见下面 ok-sp 一节。
- **runner 泛化**：同一份 runner 现支持 ok-ww 的 `main.py` 与 ok-hna 的
  `config.py` 入口；`--runtime-name` 区分工程（成功标记
  `Successfully Executed Task...` 只给 ok-ww 写）；`stall_log_sec /
  focus_retry_sec / idle_exit_sec` 由 `module_mode` 透传环境变量。
  输入层默认零改动（2026-12-10 删除 humanize 节流插件）；鸣潮可选
  `persona_config`（`tools/okww_module/persona.py`，默认关闭）：只在**普攻填充**
  上做零均值抖动 + 相位债务，状态门控循环不碰、总时长不漂，细节见
  `鸣潮自动战斗脚本编写流程.md` 13.2。ok-hna 不加载该插件。
- **不会等到死**：controller 侧 `module_mode.timeout=2400s` 是硬上限，runner
  侧同值任务超时会先报；任务运行期间 ok-hna 日志 720s 无新增 → runner 熔断
  停任务（LauncherTask 最长 600s 静默等待，720s 留余量）；用户停止/看门狗
  仍走原链路。真卡死最多 12 分钟静默熔断或 40 分钟硬超时。
- **权限与前台**：游戏是管理员进程，游戏内 UI 只接受 Pynput 真实输入；
  GameAuto/runner 必须以管理员启动，任务运行期间游戏保持前台，不能抢鼠标
  键盘。非管理员时 ok-hna 会明确报「需要管理员权限」，不会假成功。
- **别并行**：不要同时开 ok-hna GUI 和 GameAuto module runner（同一游戏窗口/
  配置）。运行日志：`data/logs/okhna_module_runner.log` +
  `ok-hna/logs/ok-script.log`；失败截图在 `ok-hna/screenshots/`。
- **判定口径**：NexusAnima 暂无 `daily_parser`，批次结论以 runner task 结果为准
  （`task_batch_runner` 对 module_mode 跳过日志复核）；**日报逐项明细**（2026-12-06 起）：
  ok-hna `DailyActivityTask.run()` 把精力作战/每日目标/今日活跃/里程碑/帮会助力/邮件
  写进 `task.info['DailyItems']`（WelfareTask 自记、一条龙末尾合并，`_raise_with_evidence`
  兜底补写精力作战部分结果），runner 经 `ModuleTaskResult.info` 透传，
  `automation_controller.execute_task` 快照到 `last_module_task_info`，
  `task_batch_runner` 逐条 `record_task` 落 daily_progress（task_key=中文环节名，
  current/total 进 extra_json）；failed/skipped 子项不覆盖当天已有 success/already
  （多轮重跑保真实历史），success 覆盖一切；回归 `tests/suite_okhna_daily_items_
  20261206.py`。
  ok-script 的失败常用 `TaskDisabledException` 表达，它不写 `task.info['Error']`、
  只打一行 `TaskDisabledException, continue`；runner 会扫描本次任务新增的
  `ok-script.log` 把它判成失败（并尽量带上邻近的「失败/超时/权限」上下文），
  绝不当成正常完成。GameAuto 侧 `module_mode.require_admin` 会在起 runner 前
  检查管理员，非管理员直接失败并提示，不会白等。
- **回归**：`tests/suite_okhna_module_20261128.py`；ok-ww module 旧套件
  （pythonpath / idle exit / stall focus / shutdown）全过。`suite_okww_module_
  20261104` 在本机因 `data/okww/src/logs` 的文件 ACL 权限失败，属环境问题。
  实跑 `DailyActivityTask` 仍需管理员会话验证。

## 白银之城 ok-sp 模块模式（2026-12-14）

- **ok-sp 才是白银之城的脚本**（`<ProjectsRoot>\autoGame\ok-sp`，独立 ok-script 3.0.13
  工程，自带 `.venv`）。2026-12-14 全球公测当天建工程，**只有启动链路**
  （`LauncherTask`/`AutoStartGameTask`：官方启动器 → 「开始」→ 等客户端进程），
  没有任何日常/刷本流程：日常按钮、主世界 HUD、体力界面都还没有实机截图。
- **档案**：`games/silver_palace.py` 已填 `script_name="ok-sp"`、
  `module_script=ModuleScriptSpec(label="ok-sp")`；`module_mode` 默认
  `enabled=False / task="LauncherTask" / timeout=1800 / close_game=False /
  stall_log_sec=720 / require_admin=True`（close_game 关是因为任务目的就是把游戏打开；
  2026-12-22 起本轮 GameAuto 拉起的客户端收尾一律关闭，close_game=False 只管「用户自己
  开着的实例」——见 04-game-flows/silver-palace 同名条目）。
  本机 `app_config.apps.SilverPalace.module_mode` 填 `runtime_root` / `python_exe` /
  `script_exe` / `log_path` / `ready_path`（机器路径不入库，改前备份
  `data/backups/app_config_before_oksp_20261214.json`）。
- **白名单两处都要加**：`automation_controller._module_mode_active` 与
  `task_batch_runner._is_module_mode`。ok-sp 已加；漏改一处 → module 模式静默失效
  （落回普通链路，裸启动游戏等 30 分钟监控超时）。`tests/suite_oksp_module_20261214.py`
  同时断言两处，并把 ok-hna 套件里「写死整段元组字面量」的那条断言放宽成包含判断。
- **不设 `script_starts_game`**：白银之城整条启动链提权——安装根 `Launcher.exe`
  （asInvoker 引导壳，`ShellExecuteExW + runas`）拉起版本目录里 requireAdministrator
  的 `SilverPalaceLauncherCN.exe`。让脚本自己拉启动器会撞 UAC 安全桌面（自动化点不到），
  所以保持 GameAuto 预启动，并由 `module_mode.require_admin` 起 runner 前先查管理员。
- **前置流程点「开始游戏」**（2026-12-15 起）：档案 default_app 接
  `prelaunch_flow: "SilverPalaceLauncher"`。流程用 `exe_from_app: SilverPalace`
  拉 `apps.SilverPalace.launcher`（安装根 stub）→ 按标题「白银之城」/进程
  `SilverPalaceLauncherCN.exe` 接管窗口 → 模板 `白银之城-开始游戏.png` + OCR
  「开始游戏」点右下角按钮（实机截图 `data/artifacts/ref_silver_palace_launcher_20261215.png`）
  → 等 `SilverPalaceClient-Win64-Shipping.exe` 出现。这样模块模式的
  `_ensure_game_running_for_module` 与 ok-sp runner 首帧才等得到游戏窗口；非管理员
  由流程的 `_uipi_block_reason` 诚实失败。更新中/登录弹窗等界面尚无截图，不猜文案。
- **runner 入口契约**：ok-sp 没有 `main.py`，与 ok-hna 一样以 `config.py` 为根
  （`configs/` 必须在），`--runtime-name=ok-sp`；成功标记 `Successfully Executed
  Task...` 只给 ok-ww 写，ok-sp 的结论只认 runner 返回值 + 本次新增日志里的
  `TaskDisabledException` 扫描。
- **ACE 红线**：客户端带腾讯 ACE（内核驱动）。ok-sp 现在只点启动器窗口、不往游戏进程
  发合成输入；接游戏内日常/战斗前必须由使用者确认 ACE 口径并写清风险（见
  `games/silver_palace.py` 的 ⚠️ 一节）。
- **首跑前**：按 `ok-sp/README.md` 的「首次实机校准」四步（管理员跑 `LauncherTask` →
  抓主世界整图进 `ok_templates/` → `FeatureSet.generate_templates` → 填
  `Main World Features`）。没做完之前该配置留空 = 跳过主世界确认，只保证客户端进程已启动。
- **回归**：`tests/suite_oksp_module_20261214.py`（档案默认值 / 两处白名单 /
  `config.py` 路径解析 / ok-sp 工程落盘契约 / 本机 module_mode 路径；本机没工程或
  没填路径时 SKIP，不在 CI 上红）。

## 脚本管理页「独立脚本启动」开关（ok-hna / ok-sp，2026-12-17）

- 对齐鸣潮专项页「内置 ok-ww」开关（`bridge.getBuiltinOkwwState / setBuiltinOkwwEnabled`）：
  脚本管理页新增「独立脚本启动」卡，两行 HusSwitch 分别启停 **因缘精灵 ok-hna** 与
  **白银之城 ok-sp**（`bridge.getModuleScriptGuiStates / setModuleScriptGuiEnabled`，
  逻辑在同文件 `ui/bridge_views/tool_manager.py` 的 `resolve_module_script_gui_paths`
  / `_find_module_script_gui_pids`）。
- **路径解析**：`get_app_config(app_key).module_mode` 的 `runtime_root` + `python_exe`
  （缺省回落 `script_exe` → `<root>/.venv/Scripts/python.exe`），要求 `start_gui.py`
  与解释器都在；`_module_script_gui_targets` 是唯一目标表（`ok-hna`→`NexusAnima`、
  `ok-sp`→`SilverPalace`），以后接同类源码工程在此加一行。
- **启动**：`subprocess.Popen([python_exe, start_gui.py], cwd=root)`，日志
  `data/logs/<key>_gui_launch.log`；一条龙运行中（`_is_running`）或该 key busy 时拒绝。
  `start_gui.py` 非管理员会 `ShellExecuteW(runas)` 重新拉起自己后 exit(0)：Popen 退出码 0
  且非管理员时提示「请在 UAC 弹窗确认」不算失败。
- **进程识别**：ok-script 实例锁在 `%TEMP%` 写 `ok-script-<md5(cwd)>.pid`
  （`pid / create_time / executable / mode`）——**只认 `mode=gui`**（headless runner 写
  `console`，不算 GUI 在跑），`executable` 必须等于本工程解释器、`create_time` 校验
  PID 复用；再以命令行扫描兜底（python/pythonw 且命令行带本工程 `start_gui.py`；
  提权进程命令行读不到时靠 owner 文件）。关闭即 `safe_kill_process` 结束进程树。
  **不要同时开脚本 GUI 和 GameAuto 一条龙**（同一游戏窗口/配置，一条龙中开关禁用）。
- **回归**：`tests/suite_module_script_gui_20261217.py`（解析 / owner 文件 /
  命令行过滤 / 槽 result 声明与 QML 接线 / 脚本管理页离屏加载）。

## flow_configs 本地/示例拆分（2026-10-28）

- **背景**：`flow_configs.json` 同时含共享流程定义和 GUI 写入的个人开关
  （`enabled` / `close_process_on_finish`），之前提交个人设置会污染仓库。
- **拆分**：仓库只跟踪 `flow_configs.example.json`（默认流程定义 + 安全默认值，
  WorkBuddy/Qoder 关闭开关为 false）；`flow_configs.json` 加入 `.gitignore`，
  作为每台机器的本地文件，GUI/WebUI 只写它。
- **首次运行**：`settings.paths.ensure_flow_config_path()` 在本地文件缺失时从
  example 复制；调用点：`foreground_flow_runner._load_flow_config`、
  `ui/bridge._save_wool_flow_field`、`ui/webui/api/wool.toggle`。
- **升级注意**：共享流程定义更新只进 example；已有本地 `flow_configs.json` 不会
  自动合并，需要手动把新流程/字段补进本地文件（或删本地让 example 重新复制，
  会丢个人开关）。这是拆分换来的代价，别再把个人开关提交回仓库。
- **回归**：`artifacts/test_flow_config_split_20261028.py`（缺失复制/已有不覆盖/
  加载器回退/GUI 只写本地/example 安全默认/接线）。
- **套件判定口径（2026-12-03 补）**：仓库套件**不得**用本机 `flow_configs.json` 的个人开关值（`enabled` / `close_process_on_finish` / `close_process_on_fail`）判红——这三个字段是 GUI「薅羊毛」页写本机文件的（`saveWoolFlowEnabled` / `saveWoolFlowCloseOnFinish` / WebUI `/flows/{key}/toggle`），用户随时可改；本机 9 个羊毛流程里 8 个是 `close_process_on_finish=true`（长期一致的个人偏好）。口径：`flow_configs.example.json`（入库）= 仓库契约，默认安全值**继续严格断言**；`flow_configs.json`（本机）= 个人偏好，**只锁「开关字段存在」**，值不判红，改为打印当前值 + 后果 WARN（收尾按进程名批量清理会关掉该程序**全部实例**，祖先链由 `_protected_pids` 兜底、用户自己开的实例不兜底）。共享实现见 `tests/wool_config_contract.py`（DUMATE / RACCOON 套件已接）。
  **例外**：宿主类应用（豆包工作 DoubaoWork）那里 close 开关是**安全闸**不是偏好——置 true 会让收尾按进程名把宿主一起杀——套件继续对本机值严格断言。**GUI 入口（2026-12-13）**：自动化页「随日常自动执行」卡片每行右侧新增「跑完关游戏」，一个开关同时写 `close_process_on_finish` 与 `close_process_on_fail`（语义是「这条流程结束后关不关游戏」，成功/失败分开配只会配出「成功关了、失败留着」的半吊子状态）；bridge 槽 `getPeriodicFlows`（回显 `close_on_finish`，读不到按 False 与 `run_flow` 代码默认一致）/ `savePeriodicCloseSwitches`（`FLOW_CONFIG_LOCK` 内原子读改写本地文件，未知 flow_key 只告警跳过），QML 侧 `components/PeriodicFlowSwitchesCard.qml`。上面的「只锁字段存在、值不判红」口径对这两个键**不变**；回归 `tests/suite_periodic_close_switch_20261213.py`。
## 刷本配置第二期（YAML：崩铁 March7th / 绝区零 OneDragon，2026-10-29）

- **适配器**：`services/stamina_configs/march7th.py`（`game_key=honkai_sr`）与
  `zzz_one_dragon.py`（`game_key=zzz`），注册后刷本配置页自动出卡（当时共 7 张卡：
  第一期 5 个 JSON + 本期 2 个 YAML）。
- **YAML 读写**：`yaml_adapter.py` 基于 **ruamel.yaml round-trip**，固定
  `mapping=2 / sequence=2 / offset=0`（这两个脚本是"顶层列表不缩进"风格）。
  **禁止用 PyYAML dump**——注释会丢、整份文件会重排。实测：charge_plan.yml
  无改动往返 0 行差异；March7th config.yaml 仅一条折叠 URL 合并为单行。
- **March7th 字段**（`<March7th 根>/config.yaml`；根目录从
  `apps.HonkaiStarRail.launcher_options` 中含 March7th 的启动器推导）：
  power_enable / power_plan_keep / instance_type（5 种副本）/ 每种类型的
  副本名与连续次数（`depends_on` 只显示选中类型，路径按类型固定，避免
  "改类型同时改名"写错槽位）/ 自动切队伍与队伍编号 / 历战余响开关与开始星期 /
  燃料与后备开拓力 / 沉浸器合成上限。**不暴露 `power_plan` 三元组列表**
  （结构复杂，改坏会中断一条龙计划）。
- **OneDragon 字段**（`<OD 根>/config/01/one_dragon/charge_plan.yml`；
  **仅支持单账户，固定 `config/01`，不支持多账户**；根目录优先取
  `apps.ZenlessZoneZero._discovery.monitors.*.log_dir` 的父目录，兜底解析
  ScriptChainer 的 `config/script_chain/*.yml` 的 script_path）：
  use_coupon / 首个计划的 **plan_target（刷本目标，可直接改）** / plan_times /
  predefined_team_idx（下拉显示 `config/01/team.yml` 的编队名）/
  auto_battle_config / level / card_num / notorious_hunt_buff_num。
  2026-10-31 起旧只读 `plan_summary` 换成 `plan_target` 下拉：选项来自
  `<OD 根>/assets/game_data/compendium_data.yml` 的「训练」页签，值是
  `分类|任务类型|关卡`，标签保留原名并附图鉴显示名（如「升温测试（火属性）」）；
  保存时拆回 `tab_name=训练 / category_name / mission_type_name / mission_name`，
  无任务类型/关卡的分类（合成电池、专业挑战室 boss）写空/None。图鉴文件缺失时
  自动退回只读 `plan_summary`，不暴露可手填的复合值。**不改 history_list**。
- **安全**：写入仍走"运行中拒绝（process_names 含脚本和游戏）→ 备份到
  `storage/cache/config_backups/<game>/` → 临时文件 + os.replace"；
  `FieldSpec.options` 非空时 str 值必须命中（`_coerce` 新增校验），
  未知字段/越界 int 一律 ConfigError。
- **依赖**：`ruamel.yaml>=0.18` 已进 requirements.txt 与 requirements.lock
  （import 映射 `ruamel.yaml → ruamel`，dependency_manager 自动识别）。
- **回归**：`tests/suite_stamina_configs_phase2_20261029.py`（合成 YAML：
  读写/注释保留/只改目标值/备份/运行中拒绝/非法枚举/越界/空计划/
  两种根目录解析/往返零差异/注册表/`plan_target` 下拉与回显/图鉴外目标拒绝/
  合成电池写空/图鉴缺失退回只读/单账户固定 config01）。实机只读验证：
  March7th 24 字段、OneDragon 7 字段均能从真实配置读出；真实图鉴生成 77 个
  刷本目标选项，当前计划回显为「实战模拟室 / 代理人技能 / 升温测试（火属性）」。
### 刷本配置页性能与编辑草稿（2026-10-31）

- `ui/qml/views/StaminaConfigView.qml` 的卡片容器必须是 **ListView**，且 model
  只绑定 `root.visibleConfigs`（当前游戏一张卡）；上方游戏按钮（现 10 个）切换。
  不能退回 `Flickable + ColumnLayout + Repeater` 一次铺 7 张卡：离屏实测首帧
  约 2.3 秒（创建 1.38s），改单卡 ListView 后约 0.22 秒（创建 0.2s）。
- ListView delegate 必须 `reuseItems: false`：每张卡有自己的 `fieldModel`/dirty
  状态，复用会串卡。切换游戏/滚出屏幕会销毁 delegate，所以未保存编辑放在页面级
  `root.fieldDrafts`（键 `gameKey + \u0001 + fieldKey`）：bool/select/input 三个
  输入回调都必须调 `setFieldDraft`，卡片 `Component.onCompleted` 灌回草稿，保存
  成功调 `clearGameDrafts`。新增输入类型时漏掉这一步会导致切换回来编辑丢失。
- 刷新配置时先清空 `fieldDrafts` 再替换 `configs`，并按 game_key 保留当前选中
  游戏，避免旧草稿灌进新数据。
- 回归：`tests/suite_stamina_view_perf_20261031.py`（QML 离屏加载、7 个游戏按钮、
  只渲染当前 1 张卡、ListView 参数、草稿写入/读取/清理）；QML 结构改动后必须跑。

## 刷本配置第三期（ok-ap / ok-hna，2026-12-05）

- **适配器**：`services/stamina_configs/ok_ap.py`（`game_key=azur_promilia`）与
  `ok_hna.py`（`game_key=nexus_anima`），注册表从 7 个适配器扩到 9 个。
- **ok-ap 路径**：`<ok-ap 根>/data/apps/ok-ap/working/configs/`（pyappify 布局）。
  `DailyTask.json` 的「委托每日」是唯一消耗体力的日常子任务；
  `CommissionDailyTask.json` 的「选择委托」决定刷哪个本、「使用游戏内自动战斗」
  决定由脚本打还是游戏托管。委托每日会自己刷到体力不足一次（单次 30/40 体力），
  所以不暴露次数。委托下拉的 20 个关卡硬编码自
  `working/src/tasks/onetime/commission_daily_task.py` 的 `COMMISSION_NAME_KEYS`，
  脚本改关卡名时要同步。
- **ok-hna 路径**：`<module_mode.runtime_root>/configs/DailyActivityTask.json`。
  **不能**走 `script_root()`：apps.NexusAnima 的 launcher 是游戏本体不是脚本；
  runtime_root 缺失时适配器直接报错并在页面显示错误卡，不猜路径。暴露 7 个字段
  （消耗精力作战 / 体力耗尽模式 / 体力材料 / 耗尽模式最大轮数 / 最多战斗次数 /
  作战轮数 / 作战等待秒数），`日常后领取福利` 不属于刷本，故意不暴露。
- **进程守卫**：ok-ap 按脚本名挡 `ok-ap.exe`（游戏本体 `AzurPromilia.exe` 归
  `game_process_names`，只开着游戏不锁）；ok-hna 跑在 python 里认不出进程名，靠
  GameAuto 任务运行登记锁（2026-12-27 起，见文末「配置写守卫 B 口径」）。
- **回归**：`tests/suite_stamina_configs_okap_okhna_20261205.py`（合成配置：
  两种路径解析 / 字段回显 / 下拉常量一致 / 白名单写入 / 备份 / 未知字段 /
  非法枚举 / 越界 int / 运行中拒绝 / 缺 runtime_root 报错 / 注册表 9 个）；
  同时更新 `suite_stamina_configs_phase2_20261029` 与
  `suite_stamina_view_perf_20261031` 里写死的 7 适配器/7 按钮断言。

## 刷本配置第四期（白银之城 ok-sp，2026-12-21）

- **适配器**：`services/stamina_configs/ok_sp.py`（`game_key=silver_palace`，`app_key=SilverPalace`），
  注册表从 9 个扩到 10 个（`suite_stamina_configs_phase2_20261029` /
  `suite_stamina_configs_okap_okhna_20261205` / `suite_stamina_view_perf_20261031`
  里的写死计数同步改成 10 适配器 / 10 游戏按钮）。
- **路径**：`<module_mode.runtime_root>/configs/OneDragonTask.json`（一条龙步骤开关）与
  `configs/StaminaTask.json`（历练配置，2026-12-28 起，见下条）；不走 `script_root()`
  （apps.SilverPalace 的 launcher 是游戏启动器 stub 不是脚本），runtime_root 缺失时直接报错
  （页面显错误卡），不猜路径。
- **字段**：一条龙步骤开关（`ONEDRAGON_SWITCHES`，抄自 ok-sp `tasks/one_dragon.py` 的
  `ONEDRAGON_DEFAULT_CONFIG`）与 `module_mode.close_game`（缺省 False：ok-sp 档案一条龙跑完停在主世界；
  2026-12-22 起只对「你自己开着的实例」生效，本轮拉起的客户端收尾仍会关闭）
  归 `onedragon` 组；历练字段归 `stamina` 组，分类/副本下拉常量抄自 ok-sp
  `tasks/training_dungeons.py`（5 分类 21 副本），难度（`auto` 或 1-6）/倍率（`single`/`double`/`auto`）
  对齐 `tasks/training_plan.py`；`Training Select Difficulty` / `Training Max Unlocked Tier` /
  `Max Dungeon Runs`（旧链路）不暴露（需坐标或与增强字段重叠）。2026-12-28 起历练字段
  改落 `StaminaTask.json` 中文键并新增「清空体力」（见下条）。
- **进程守卫**：游戏本体 `SilverPalaceClient-Win64-Shipping.exe` 归 `game_process_names`
  （只开着游戏不锁）；ok-sp 跑在自身 `.venv` 的 python 里认不出进程名，靠 GameAuto
  任务运行登记锁（2026-12-27 起，见文末「配置写守卫 B 口径」）。
- **回归**：`tests/suite_onedragon_config_page_20261221.py` 的 [8b] 段（路径解析 / 14 个开关 /
  历练字段 / 缺键默认回显 / 写入与未触碰键保持 / 非法下拉与越界与未知字段拒绝 /
  `module_close_game` 假 update_config 截获与零文件备份 / 缺 runtime_root 报错 / 运行中拒绝），
  该套件共 112 项 ALL PASS。
- **2026-12-28 历练配置源统一到 `StaminaTask.json`**：ok-sp 已把历练参数迁到
  `<runtime_root>/configs/StaminaTask.json` 中文键（ok-sp GUI「历练清体力」卡片写这份，
  `tasks/ui_config.py::stamina_config_to_runtime` 转运行时键；一条龙 `merged_task_config`
  按「host.config 优先」，所以 OneDragonTask.json 残留旧英文训练键时会反过来盖住
  StaminaTask 的中文值）。适配器改为：`_resolve_files` 同时解析 `one_dragon` 与
  `stamina` 两个文件；`training_category`→`历练分类`（选项=培养目标+5 分类）、
  `training_dungeon`→按当前分类读写对应的 `日常筹备副本/潜质探索副本/…` 键（培养目标模式按
  日常筹备读写，`depends_on` 只在 5 个具体分类显示）、`training_multiplier`→`领奖倍率`
  （接口值仍 `single/double/auto`，落盘/读取时与 ok-sp 的 `单倍 (30精力)/双倍 (60精力)/自动 (优先双倍)`
  互转）、新增 `training_drain_all`→`清空体力`、`training_max_runs`→`最大场次`、
  `training_stamina_budget`→`精力预算`、`training_reserve_stamina`→`预留精力`、
  `training_queue`→`多副本队列`、`fight_in_dungeon`→`副本内自动战斗`；`training_difficulty`
  仍写 OneDragonTask.json 的 `Training Difficulty`（StaminaTask 中文配置无此键、overlay
  不转换）。写入成功后清理 OneDragonTask.json 里遗留的旧英文训练键
  （`LEGACY_ONEDRAGON_TRAINING_KEYS`，名单对齐 ok-sp `_migrate_stamina_json`；清理前备份，
  不动步骤开关 / `Training Difficulty` / 其余键）。缺 `StaminaTask.json` 时读取直接报错。
  回归：`suite_onedragon_config_page_20261221.py` [8b] 重写（112 项，含双文件落点 / 中文键写读 /
  副本与分类不匹配拒绝 / 旧键清理 / 两文件备份 / 缺 StaminaTask 报错），`suite_script_config_guard_20261227` /
  `suite_silver_palace_one_dragon_20261221` / `suite_oksp_module_20261214` / stamina 三件套 ALL PASS。

## 配置写守卫 B 口径：只锁脚本、不锁游戏（2026-12-27）

- **为什么改**：旧 `running_reason()` 把 `app_config` 里所有相关 exe（脚本 +
  游戏 + 启动器）一视同仁按进程名扫，只开着游戏没跑脚本也会报「正在运行，请先
  关闭脚本/游戏再改配置」；而 ok-hna / ok-sp 跑在 python 里根本认不出脚本名，
  只能拿游戏进程当替身。
- **新口径（用户拍板 B）**：写入前 `JsonConfigAdapter.running_reason()` 依次查：
  1. `services/script_activity.py`：运行时在 `AutomationController.execute_task_outcome`
     全程 `begin_task(app_key, label)` / finally `end_task(token)` 登记（覆盖 ok-hna /
     ok-sp 等 python 脚本与所有 GameAuto 发起的任务）；启动后把本轮 `runtime_processes`
     （脚本进程快照）与模块 runner PID 经 `track_process()` 登记为「本轮进程树」，
     任务结束但进程成孤儿仍按 PID + 创建时间（防 PID 复用）继续锁；
  2. 手工在 GameAuto 之外启动、能按进程名认出的脚本本体：`_script_process_names()` =
     适配器 `script_process_names` + `app_config` 的 `script_process_name` /
     `script_exe_path` / `launcher_options[].script_process_name|launcher(.exe)`，
     再剔除游戏名（`game_process_names` + `game.process_name` + `_discovery.game_*`）
     与外壳进程（`WRAPPER_PROCESS_NAMES`：python / pythonw / cmd 等）。
- **不参与锁定**：游戏本体进程、app 级 `launcher`（可能是官方启动器 stub，如
  `Launcher.exe`）、外壳进程名。适配器属性由 `extra_process_names` 拆成
  `script_process_names` / `game_process_names`；ok-hna 与 ok-sp 的
  `script_process_names` 为空（只靠任务登记锁）。
- **已知局限**：用户在 GameAuto 之外手工启动 ok-hna / ok-sp（或 ZZZ OneDragonDirect
  的 pythonw）这类纯 python 脚本时，按进程名认不出来，配置页不会锁；需要时在脚本
  自带界面改，或先关掉该脚本再回页面刷新。
- **界面**：`StaminaConfigView.qml` 文案同步为「只开着游戏不影响；关闭脚本/任务后
  点右上角刷新重新检测」。运行时代码/QML 改动需重启 GUI 生效。
- **回归**：`tests/suite_script_config_guard_20261227.py`（登记表 token/重入/进程树
  活死/PID 复用；只开游戏不锁、脚本名/选项脚本/配置推导锁；同名游戏进程剔除、
  pythonw 过滤；任务在跑 write 拒绝且文件不变、释放后可写；控制器/模块模式/QML
  接线锚点），已登记 CI；同步更新 `suite_onedragon_config_page_20261221.py` 的
  进程守卫断言（游戏本体归 `game_process_names`）。


## flow_configs 加载期 schema 校验（2026-12-12）

- **为什么**：步骤全是**字符串分发**的隐式契约——`run_flow` 的 `if/elif` 链 +
  `_BUILTIN_ACTIONS` + `_dispatch_step_action` 只按字符串比对，没有枚举类型兜底。
  写错的后果分四种，都不在加载时报：
  1. `action` 拼错且配了模板：模板照样匹配、`matched` 判真，只因
     `action in ("click_template","click_fixed")` 不成立而不点击、不确认 ——
     **整条流程报成功，实际一次点击都没发**；
  2. `action` 拼错且没配模板：耗满 `timeout_sec` 才报「未匹配模板/OCR」，
     看着像界面没出现；
  3. `confirm_type` 写错：`execute_confirm_strategy` 静默降级成「无确认」；
  4. 模板路径不存在 / `press_key` 键名写错（`_scancode_vk` 抛 ValueError）/
     日志核验 `source` 不在白名单：跑到那一步才炸。
- **落点**：`runtime/flow_config_schema.py`（纯逻辑、不执行流程、不碰窗口输入）。
  `BUILTIN_ACTIONS` 由它持有，`foreground_flow_runner._BUILTIN_ACTIONS` 直接引用
  ——加内建动作只改这一处；`_dispatch_step_action` 的分支与清单由
  `tests/suite_flow_config_schema_20261212.py` 扫 AST 锁定（加分支忘登记会红）。
- **拦什么（error，拒绝启动）**：未知 `action`；模板类动作（`click_template`/
  `wait_template`）既无 `template` 也无 `target_text`；`click_fixed` 的
  `x_frac`/`y_frac` 缺失或不在 0~1；`wait_process` 无 `process_name`；日志核验
  `source` ∉ {MINIMAX, TRAE, WORKBUDDY}、`pattern` 配了但不是合法正则；
  `press_key` 键名映射不了；`confirm_type`/`on_fail`/`search_scope` 不在白名单；
  数值字段非数字或为负（`max_attempts`/`presses`/`max_rounds` 必须 ≥1）；
  `*_frac` 比例越界（2 个点或 4 个框）；步骤名重复；`since_step`/`require_step_hit`
  引用不存在的步骤；**模板文件不存在**（递归进 `items[]`/`shop_groups[i].items[j]`）。
- **只告警（warning）**：步骤缺 `name`（只能用 stepN 指代，`since_step` 也引用不到）；
  流程同时没配 `window_title_keywords` 与 `window_process_names`；
  `run_flow` 的 `stop_after_step` 指错名字（本次会跑到底）。
- **不拦的合法写法**（写校验规则时踩过）：`clicks: 0` 表示"只等不点"（XM/CJ 的
  确认步）；`wait_for_log` 不带 `pattern` 走 source 自己的领取证据核验；
  `press_key` 不写 `key` = 默认 ESC；`monthly_exchange` 的空 `items` 清单
  （月度清单待定，属有意留空）。
- **时机**：`run_flow` 在解析 exe / 启动进程**之前**校验，error 直接返回
  「流程配置校验未通过，已拒绝启动：…（前 3 条）」，不再拉一次游戏/客户端白跑；
  完整清单进日志（error 用 `logger.error`、warning 用 `logger.warning`）。
- **口径**：校验器自身绝不抛异常（畸形配置也返回 error 清单）——它是保险丝，
  崩掉会把本来能跑的流程一起拦死。
- **回归**：`tests/suite_flow_config_schema_20261212.py`（合成配置，不读仓库里的
  `flow_configs.json`：合法配置零结论、各类错写、畸形输入、启动前拦截、
  清单与 dispatch 分支一一对应）。

## 第三方脚本版本检测与更新提示（2026-11-03）

- **插件契约**：`games/base.py` 的 `ScriptToolSpec(label, repo, option_name)` +
  `GameProfile.script_tools`。**新增游戏有第三方脚本时在这里填元数据**，不要另立
  映射表：`label` 展示名；`repo` 填 GitHub `owner/repo`，**留空 = 只查本地版本**
  （上游仓库不明的，如绝区零 ScriptChainer）；多方案游戏（崩铁/绝区零）用
  `option_name` 匹配 `launcher_options[*].name`，单方案留空走顶层 `launcher`。
- **检测链路**：`services/script_version_check.py`，安装路径解析（正式字段 →
  `_discovery` 回落）→ 本地版本（按 spec 策略，见下表）→ GitHub
  `releases/latest` 取 tag → 数字版本元组比较；本地未知只展示不判"有更新"。
- **本地版本真值表（2026-11-03 实盘查证，`artifacts/probe_version_sources.py`）**：
  软件原地自更新**不会改安装目录名**，目录名只对"无自更新 + 按版本号命名
  zip 分发"的工具可信。逐工具：
  | 工具 | 本地版本来源 | 查证依据 |
  |---|---|---|
  | BetterGI | exe ProductVersion（`trust_exe_version`） | 目录无版本；更新器替换 exe，元数据跟真版本 |
  | March7th | `assets/config/version.txt`（`version_file`） | 目录名 v2.2.0.3 已过期，version.txt 实际 v2026.10.31 |
  | ok-ww/ok-ef/ok-nte/ok-ap | `data/apps/<exe名>/app.json` 的 `current_version`（`pyappify`） | pyappify 安装器自更新清单；exe 元数据是框架版本（1.2.3/0.1.0/1.2.5 全是假），目录名是初次安装版本 |
  | ScriptChainer | 目录名正则（`trust_dir_version`） | 按版本号命名 zip 分发、无自更新 |
  | OneDragon 一条龙系 / whimbox | 无（显示"本地版本未知"） | OneDragon 版本跟 git 走；whimbox 在 Electron asar 内，不值得解析 |
  新增/换工具时先实盘确认真值来源再填 spec，**不要默认目录名可信**——
  首版实现吃过亏：4 个"有更新"里 3 个是过期目录名误报。

## 脚本管理页：自动下载安装（2026-11-03）

- **页面**：侧边栏「脚本管理」（`tool_manager`），`views/ToolManagerView.qml` +
  bridge mixin `ui/bridge_views/tool_manager.py`；配置向导页版本卡片对
  可下载且未安装的工具有「一键安装」按钮（首启可选自动下载，不强制）。
- **下载范围**（逐仓库实查 release 资产后定，别凭印象扩）：
  ok-ww/ok-ef/ok-nte（pyappify 在线包 zip ~5MB，首启自补全运行时）、
  March7th（7z 474MB 优先、zip 719MB 兜底）、BetterGI（7z 465MB）。
  OneDragon 系/whimbox/ScriptChainer/ok-ap **不支持自动安装**（包结构复杂、只有
  whl/无上游或只发 setup.exe），页面只给「打开发布页」。资产正则必须写窄：ok-nte 另有
  full/body 两个 300MB+ zip，宽正则会下错包。
- **安装器**：`services/script_tool_installer.py`。流式下载（256KB 分片、
  分片级 stop_check、.part 原子改名）→ ok 系 sha256 清单对账 → 解压
  （zip stdlib + **zip-slip 成员校验**；7z py7zr + 成员名检查）→ 单一顶层
  目录剥离 → 按名定位启动器（限深 3）→ 换血落位 → `register_launcher_path`
  双写 apps + `_discovery` 并 refresh_runtime_config（同 saveSetupPaths 写法）。
- **安全规则**：脚本/游戏进程运行中拒绝（script_process_name +
  game.process_name + cleanup_cmd_patterns 三路查，pyappify 引擎必须查
  命令行）；**托管目录外的已有安装拒绝改动**（自动安装只管理
  `data/script_tools/<tool_key>` 或 overrides 指定目录）；磁盘余量 ≥ 2.5×
  包体积；更新 = 旧目录改名 `.old` → staging 就位 → 删 `.old`（失败留
  `.old` 手工恢复，日志写明）。
- **配置**：`app_config.json` 的 `script_tools` 段
  （`install_root` 空 = `paths.SCRIPT_TOOLS_DEFAULT_DIR`；`overrides` 按
  `ScriptToolSpec.tool_key` 覆盖单工具目录），defaults/manager/runtime 三处
  按 qbittorrent 范本接。新工具接入 checklist：实查 release 资产 →
  spec 填 `tool_key/asset_patterns/launcher_name` → 确认解压后
  launcher_name 能定位 → 实装一次验证路径注册与版本识别。
- **依赖**：`py7zr>=0.21`（BetterGI/March7th 只有 7z 包），import 名同为
  py7zr。
- **网络现实（2026-11-04 实测）**：GitHub API（api.github.com）与下载 CDN
  （objects.githubusercontent.com）可达性是两回事——本机 API 稳定、CDN 被
  RST/握手超时。下载失败已包装成带"稍后重试或发布页手动下载"指引的
  RuntimeError；Mirror酱/代理源在"明确不做"清单里，要做另起需求。
- **回归**：`tests/suite_tool_manager_20261103.py`（资产正则/zip-slip/7z
  往返/安装编排全流程 mock/换血/守卫/取消清理/下载与 sha/桥接与 QML 冒烟）。
- **缓存与提醒**：`data/cache/script_versions.json`，每仓库 TTL 24h，网络失败
  沿用旧值并标 `stale`；`notified` 记录实现"同版本只 toast 一次"（手动检查
  也会记账但不弹 toast；页面缓存加载不联网、不消费提醒额度）。未认证 GitHub
  API 限速 60 次/时，9 个仓库一天一查。
- **UI**：配置向导页"脚本版本 / 更新"卡片；bridge 数据推送走
  `script_versions` 事件分支 + `scriptVersionsJson` / `scriptCheckRunning`
  属性；启动 5s 静默检查（`bridge.__init__` 的 `QTimer.singleShot`）。
- **回归**：`tests/suite_script_version_check_20261103.py`（版本解析/路径提取/
  配置解析/TTL/stale 回退/notified 去重/本地未知不误报/桥接与 QML 接线/
  离屏 stub-bridge 冒烟）。仓库 slug 变更（脚本换家）只改 games 档案里的 repo。

## ok-ww v3.7.13 上游锁定与工坊域名（2026-11-04）

- **主程序锁 v3.7.13 不升级**（上游 #1824 零氪封号 + v3.7.16/17 砍角色代码/多账号
  tab），`data/apps/ok-ww/app.json` 的 `update_method` 已写死 `MANUAL_UPDATE`。
  **没有任何静默重开路径**：应用源码不调 `update_app_config`，壳每次启动从盘读
  app.json，pyappify 里两处 AUTO 只是读盘前的内存初值。会回到 AUTO 的只有三种
  **显式动作**：手改 app.json、壳 UI 里切换、删 app.json 重装（缺省即 AUTO）——
  换机部署用 `<BackupRoot>\ok-ww\ok-ww_v3.7.13_full_20261104.zip`（内层 app.json 同样
  已是 MANUAL_UPDATE）。
- **工坊域名现状**：`cfokwwchar.ok-script.com` 被上游删 DNS（NXDOMAIN），数据本体
  在 `okwwcharcode.ok-script.com`（= 公网仓库 `ok-oldking/ok-ww-char-code` 的
  GitHub Pages；`/teams.json`、`/teams/{slug}.json`、`/codes/*.zip` 路径与 JSON
  结构和 v3.7.13 解析器完全兼容，49 队/69 轴，仍在活跃更新）。
- **本地补丁**：v3.7.13 安装内 `src/gui/CharacterCodeTab.py` 的
  `WORKSHOP_TEAMS_ALL_URL` / `WORKSHOP_TEAM_URL` / `WORKSHOP_ARCHIVE_HOSTS` 三个
  常量已改指新域名（`repo/` 与 `working/` 两份同改，改前各有
  `CharacterCodeTab.py.bak_20261104`；`_import_workshop_code` 的旧域名重写对
  新域名是恒等映射，保留不动）。**重装/更新冲掉补丁后两份都要重打**；离线兜底
  是本地整仓镜像重导（重导只丢行尾，`Hsin_h2_r2_gap_0.5.patch` 可机械恢复）。
- **版本检测口径**：`games/wuwa.py` 的 ScriptTool repo 仍指向
  `ok-oldking/ok-wuthering-waves`，本地 v3.7.13 vs 上游最新（2026-11-04 当日
  三连发至 v3.7.18，全是收缩性变更：砍 tab/下载/赞助、ok-script 3.x、改为
  游戏退出后才查更新），脚本管理页会一直显示「有新版本」——这是**有意保留的
  观测窗口**（盯上游动向），不是误报；勿据此升级，也勿为消红把 repo 置空。

## ok-ww v3.8.3 并行试验版：工坊复活（2026-11-15）

- **背景**：上游 `ok-ww-char-code` 数据仓库与 `cfokwwchar`/`okwwcharcode` 两个
  域名均已下线（探活 http=000 / GitHub 404），11-04 打的域名补丁也随之失效。
  根因复查（v3.7.13→v3.8.3 diff 实锤）：**角色代码引擎从未被删**
  （`CharacterCodeTab.py` 两版逐行一致），上游只是从 config.py 移除了
  `custom_tabs` 注册项，Qt 页面连同工坊按钮整体不再挂载（对应 issue #1823
  「改下代码就能打开」）。
- **构建**：`data/okww/gui-3.8.3-ws/`（源码树 + 3.12 venv，CNB 更新仓库
  `cnb.cool/ok-oldking/ok-ww-update2.git` tag v3.8.3 浅克隆，GitHub 直连/代理
  均不通时的替代通道）。与 D 盘 v3.7.13 **并行共存**，不迁移不动现役安装。
- **三处补丁**：① config.py 恢复 `'custom_tabs': [["src.gui.CharacterCodeTab",
  "CharacterCodeTab"]]`（多账号 tab 不恢复，上游 #1831 已重构进任务配置）；
  ② `CharacterCodeTab.py` 三个函数本地镜像优先（fetch_all/fetch_team/导入
  按 filename 命中 `configs/workshop_mirror/codes/`），远端常量改指
  okwwcharcode 作兜底；③ 精简镜像落 `configs/workshop_mirror/`（由
  `data/artifacts/_okww_build_minimirror_20261115.py` 从 11-04 全仓镜像裁剪，
  仅现役两队 `Aemeath_Chisa_Denia` / `Hsin_Shorekeeper_Suoming` 各 3 版共 6 轴，
  定案："很多代码冲突不能全用"）。
- **现役轴迁移**：D 盘 working 的 `configs/custom_teams` 两队原样拷入
  （CustomCharLoader.py v3.7.13↔v3.8.3 逐字节相同，格式零迁移成本）。
- **验证**：离线探针 `data/artifacts/_okww_verify_patch_20261115.py` 四项全过
  （镜像契约/本地 fetch 6 码/导入路径 6/6 命中/slug 对齐）；GUI 冒烟
  `_okww_smoke_383_20261115.ps1` 启动无 Traceback、config dump 含 custom_tabs、
  OCR(openvino+onnxocr-ppocrv6) 初始化正常。**待人工**：点开角色代码页确认
  Workshop 按钮与 2 队 6 轴列表、试导一次。
- **启动**：`data/okww/gui-3.8.3-ws/start-ok-ww-3.8.3.bat`（pythonw 拉起）。
  源码运行无 pyappify 壳，不触发自动更新；若日后转正为正式安装需补
  app.json `MANUAL_UPDATE` 与 repo/working 双份。
- **更新检测口径**：`games/wuwa.py` 的 repo 指向与版本真值不受本试验版影响，
  仍按上一节观测窗口执行。

### v3.8.3 转正接入一条龙（2026-11-15 晚）

- **pyappify 正规安装**：`data/okww/ok-ww-v3.8.3/`，布局复刻 D 盘现役壳：
  根下 `ok-ww.exe`（v1.4.81 壳原样复制，`-t 1 -e` 参数转发语义不变）+
  `data/apps/ok-ww/{app.json, python/, repo/, working/}`。working = 补丁树
  （custom_tabs + 工坊本地镜像 + 现役配置全套），repo = `git archive HEAD`
  的纯 v3.8.3。app.json `MANUAL_UPDATE`、current_version=v3.8.3。
- **python 运行时**：复制 D 盘 3.12.10 内嵌 python（保壳兼容的
  `__install__.json`/pip.ini）→ **清空 site-packages 重装 3.8.3 锁定清单**。
  装依赖**用 uv 别用 pip**：pip 在本机走清华 IPv6 会挂在 CloseWait 空转
  （CPU 涨、site-packages 不动），uv 自有 HTTP 栈 90s 装完 555MB。
- **一条龙切换**：`_okww_flip_appconfig_20261115.py` 只改
  `app_config.json` 的 `_discovery.WutheringWaves` 四字段（launcher /
  script_exe_path / 两个 monitors 日志目录），CRLF+缩进保留，双备份
  （`app_config.json.bak_20261115_pre_okww383` 与
  `data/backups/app_config_before_okww383_20261115.json`）。
  **回滚** = 把四字段改回 `<ProgramFiles>\mc\ok-ww-v1.4.81\ok-ww\...`
  （D 盘安装全程未动，随时可切回）。
- **验证**：壳冒烟通过——pythonw 引擎窗口标题 `OK-WW v3.8.3 China`
  （2026-11-19 本地补丁后原生标题为 `python`，见下条），
  启动日志确认从 working/main.py 起跑且 custom_tabs 生效。唯一报错是
  UpdateCard 版本列表查询失败（手工 repo/ 无壳期望的 git 元数据）——
  **预期且有益**：MANUAL_UPDATE 下自更新链路本来就应瘫痪，防补丁被冲。
  **实跑验收通过（2026-11-15 晚实测确认）**：一条龙经新安装正常跑完
  鸣潮日常，working/logs/ok-script.log 有任务完成标记，监控路径切换生效。
- **运维注意**：壳与引擎随 app.json `admin:true` 提权运行，非管理员
  shell 杀不动，收尾用 `taskkill //F //IM ok-ww.exe`（Git Bash 双斜杠防
  路径转换）；一条龙监控进程名仍是 ok-ww.exe，pythonw 补刀模式靠
  cmdline 含 `ok-ww`——新安装目录名刻意带 `ok-ww` 保命中。
- **壳交互两坑（2026-11-15 晚实机反馈）**：①壳界面「自动启动」开关
  是**开机自启**（Windows 计划任务 \OK-WW），不是"开壳自动拉起引擎"——
  双击 ok-ww.exe 永远进管理器、要点「启动应用」，与"检测不到更新"无关
  （那只是更新卡片文案）。②管理器模式壳会自我提权（admin:true）→
  UAC「未知发布者」弹窗；exe 无 MotW 污染（ADS 已验）、上游本就不签名。
  **直启绕过**：`ok-ww-v3.8.3\start-ok-ww-direct.bat` 用内嵌 pythonw 直接
  拉引擎（cd working → ..\python\pythonw.exe main.py），非提权、无弹窗、
  已实测出窗可杀；bat 内容必须纯 ASCII（cmd 按 GBK 读，UTF-8 中文注释
  会变乱码命令）。一条龙 `-t 1 -e` 任务模式不走管理器，不受影响。
- **窗口标题改名 python（2026-11-19 定案）**：working 树两处本地补丁——
  `config.py` 的 `gui_title` 改 `python`（同日志/托盘/通知的应用名），
  `ok/ui/qt/MainWindow.py` 的 `setWindowTitle` 只传 title（版本/档案仍显示在
  标题栏徽章）。改前备份 `config.py.bak_20261119`、`MainWindow.py.bak_20261119`；
  原生窗口标题实测为纯 `python`。**重装/换血会冲掉，按此重打**；不影响进程名
  （任务管理器仍是 pythonw.exe）与一条龙监控。
- **战斗边界与宏脱战探针（2026-11-21，实机反馈驱动）**：ok-ww 自带判定只有
  "在战斗 / 不在战斗"两态，而配队脚本（自定义角色代码）一整轮 30-60 秒、期间把
  `skip_combat_check` 打开，框架看不见这一场什么时候结束——于是下一场从上一轮中段
  接着跑、启动轴永远轮不到。working 树四处补丁（改前备份 `*.bak_20261121`）：
  ① `src/combat/CombatCheck.py` 新增 `combat_id` / `_last_in_combat_at`，进战斗时
  脱战够 `BATTLE_REBUILD_GAP=3.0s` 就算"下一场"，把 `self.chars` 置空后重读——
  自定义类的 `__init__` 重跑，等价于作者 Tips 里的"开关一次自动战斗"
  （`reset_combat_state`）；读屏没认全时退回旧实例。深塔强制进战斗同样走这条。
  日志：首场 `new battle #1 (first battle)`，之后 `new battle #N after Xs out of
  combat`（11-22/11-24 实机日志已见 #2/#3 且随后 `loaded chars success` 重建）。
  ② 同文件 `on_executor_tick()`：宏跑在 `time.sleep` 里时，执行器每 0.1 秒还会调
  `check_enabled`，借它做便宜探针（目标锁 + 血条，0.7 秒一次），两者一起消失
  `COMBAT_LOST_TIME=4.0s` 抛 `NotInCombatException` 掐断这一轮；解放键发出后
  `LIBERATION_BLIND_TIME=7.0s` 免判（大招演出会藏 HUD，脚本作者被这个坑过），
  深塔重开挑战流程用 `_combat_probe_suspended` 全程闭嘴。抛之前先
  `reset_to_false()` 把 `_in_combat` 收回 False——否则 `combat_once` 捕获后任务里的
  `sleep_check` 会再判一次脱战，在战斗循环外再抛一次异常、把整段任务打断。
  探针读 `has_target()` 时 `_combat_probe_running` 会让它跳过「熊回声」ESC 纠错
  分支（那是会真发按键的，探针不能有副作用）。
  ③ `ok/task/TaskExecutor.py` 的 `check_enabled` 接上 `on_executor_tick`，并且**不只 tick `current_task`**：一条龙（DailyTask）用 `run_task_by_class` 原地跑 DomainTask/NightmareNestTask，executor.current_task 只指向最外层，战斗实例（`_in_combat`/`skip_combat_check` 都在它身上）躺在 `onetime_tasks` 里。只 tick current_task 的话，宏跑在 `time.sleep` 里的那几十秒探针一次都不执行；所以额外遍历 `onetime_tasks` + `trigger_tasks` 中 `skip_combat_check` 已打开的任务实例。
  ④ `src/char/BaseChar.py` 的 `send_liberation_key` 调 `task.mark_liberation_sent()`。
  **重装/换血会冲掉，按此重打**；锚点 + 6 个行为桩测（共 10 项）由
  `tests/suite_okww_battle_boundary_20261121.py` 锁住。
- **宝箱 F 提示等待放宽（2026-11-28）**：`src/task/BaseWWTask.py` 的
  `walk_to_treasure` 原版 `walk_until_f(time_out=2, backward_time=0)`——宝箱前
  F 提示偶发漏识别一次就 `CannotFindException: cant find the f to enter`，
  fail-fast 打死整轮 DailyTask（11-28 #531，波片停在 155/240；11-27 同段成功）。
  改为 `time_out=4, backward_time=2`（多等 2 秒 + 后退补等 2 秒），仍找不到才抛，
  fail-fast 语义不变。改前备份 `BaseWWTask.py.bak_20261128`；
  **重装/换血会冲掉，按此重打**；锚点 + 4 个行为桩测由
  `tests/suite_okww_treasure_f_timeout_20261128.py` 锁住。

### v3.8.26 换血（2026-12-12）

- **上游事实**：v3.8.3（11-15）→ v3.8.26（12-11）连发 23 版。此间上游**删光了自定义角色代码引擎**：
  `CharFactory.apply_team_char_classes`（31 行）、`src/char/CustomCharLoader.py`、
  `src/gui/CharacterCodeTab.py`、`src/task/CharacterCodeTask.py`、`BaseCombatTask.load_chars` 的
  apply 调用点、ok-script 的 WebCustomTab/task_tab_* API 全部移除；`custom_tabs` 消费机制
  （MainWindow `init_class_by_name(tab[0], tab[1])`）与 `CustomTab.add_after_default_tabs` 仍在。
  移植口径：运行时链路（CustomCharLoader + CharFactory 挂钩 + load_chars 接线）+ GUI 工坊 tab
  （CharacterCodeTab.py 原样回植 + config custom_tabs 注册）照 v3.8.3 原文恢复；
  `CharacterCodeTask`（Web tab 变体，依赖已删的 WebCustomTab）**不移植**，桌面 Qt tab 不受影响。
- **换血步骤**（可复用）：repo 拉新 tag → 旧 working 整目录改名 `working_v383_backup_<日期>` 留回退 →
  `git archive <tag> | tar -x` 展开纯源码 → 从备份拷回用户数据（configs 含 custom_teams/workshop_mirror、
  ok_tasks、ok_templates、cache；logs/screenshots 留在备份不拷）。**沙箱坑**：robocopy 大文件会被
  FS 过滤驱动卡死（30MB 拷 6 分钟无产出），改 `Copy-Item -Recurse` 秒过；拷完必须按「备份 vs 现树」
  文件数复核（本轮 robocopy 被杀后 configs 只到了 35/56，靠复核发现补齐）。
- **补丁重打**（改前备份 `*.bak_20261212`，锚点与 v3.8.3 版完全一致）：①战斗边界 4 文件
  （CombatCheck 类常量/状态字段/新方法/mark_liberation 免判/进战斗重建/in_combat 时戳/熊回声探针防误触
  + TaskExecutor 节拍钩子 + BaseChar 演出通报 + BaseCombatTask 深塔重建与探针静默）；
  ②宝箱 F `walk_until_f(time_out=4, backward_time=2)`；③config.py `gui_title='python'` +
  MainWindow setWindowTitle 只传 title；④config.py custom_tabs + CharacterCodeTab 回植。
  v3.8.26 锚点区域全部健在（esc_count 分支、in_liberation、chars_loaded 上下文、
  walk_until_f 签名、check_enabled 结构），重打为逐字回放。
- **依赖增量**：requirements 仅新增 playwright==1.65.2 / greenlet==3.5.6 / opencc==1.2.0
  （playwright 元数据只依赖 greenlet，无 pyee）。装法：uv 直连 PyPI 会卡死（11 分钟无产出），
  pip 本机走镜像会挂 CloseWait，定案**阿里云镜像下 wheel + `pip --no-index --no-deps` 本地装**；
  playwright 浏览器二进制不装（仅云游戏 capture 用，`ok/device/capture_methods/browser.py` 惰性导入）。
- **目录与配置**：安装目录改名 `ok-ww-v3.8.3` → `ok-ww-v3.8.26`（app.json current_version 同步）；
  app_config 五字段翻转（module_mode.runtime_root + _discovery 的 launcher/script_exe_path/两个 monitors
  log_dir），文本级替换保留原格式，双备份 `app_config.json.bak_20261212_pre_okww3826` +
  `data/backups/app_config_before_okww3826_20261212.json`。改名前全仓扫描确认零运行时硬编码
  （tool_manager 按目录扫描，套件走动态解析）。
- **套件口径**：`suite_okww_battle_boundary_20261121` / `suite_okww_treasure_f_timeout_20261128` 的
  working 路径改「app_config module_mode.runtime_root → data/okww/ok-ww-v* 扫描」动态解析
  （对齐「入库文件禁止本机绝对路径」口径），备份存在性断言接受
  `bak_20261121/bak_20261128`（v3.8.3 原打）与 `bak_20261212`（v3.8.26 重打）两代后缀。
- **回退预案**：`ok-ww-v3.8.26` 目录改名回 `ok-ww-v3.8.3` + `working_v383_backup_20261212` 改名回
  `working` + app_config 双备份还原；repo 内 v3.8.3 tag 未删，源码可随时重新 archive。
- **验证状态**：battle/treasure 15 项、persona 50+ 项、module/okhna/builtin_gui/pythonpath/
  idle_exit/stall_focus 六套全绿；runner 套件外直拉 ready 正常。**未实机验证**：待一轮真实任务
  看 `new battle #N` / persona 抖动日志 / 任务完成标记（下一轮鸣潮批次即验收）。
