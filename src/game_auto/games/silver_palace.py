"""白银之城（Silver Palace，乐元素 Happy Elements 官方启动器系，Unreal Engine）。

2026-12-12 **预注册**：只登记身份与启动配置，让 GUI 列表 / 路径配置 / 磁盘
统计 / 游戏截图前台判定先认得出这款游戏。仓库内没有日常流程、模板点击序列
或第三方脚本适配，故不设 daily_parser / daily_tool / monthly_flow /
script_tools（宁缺毋滥，有可靠数据源再补）。

2026-12-14 **接入 ok-sp**：独立 ok-script 3.0.13 工程（`<ProjectsRoot>\\autoGame\\ok-sp`，
见其 README/AGENTS），目前只有 `LauncherTask`/`AutoStartGameTask` 启动链路，
没有任何日常流程。module 模式默认关闭；本机 `app_config.apps.SilverPalace`
填工程根 + `.venv` 解释器后可在 GUI 里启用。因为没有 `daily_parser`，批次结论
以 runner 结果为准（与 ok-hna 同口径）；`task` 暂时是 `LauncherTask`，接日常任务后改。本文件的事实全部来自
**静态取证 + 只读探针，没有实机启动过游戏**——标注「惯例 / 未取证」的地方
接流程前必须先实机核对。

2026-12-15 **启动器接管**（用户实机截图 `data/artifacts/ref_silver_palace_launcher_20261215.png`，
1285x714）：官方启动器就绪界面右下角是金色按钮「开始游戏」（按钮矩形
(988,551)-(1229,610)，onnxocr v6 文字框 (1083,566)-(1173,593) conf 1.00），
模板 `assets/templates/白银之城-开始游戏.png` 从该图裁 (986,549)-(1232,613)
（246x64）。新增 `flow_configs` 流程 `SilverPalaceLauncher`
（`exe_from_app: SilverPalace` 拉安装根 `Launcher.exe` → 按标题「白银之城」/
进程 `SilverPalaceLauncherCN.exe` 接管窗口 → 点「开始游戏」→ 等客户端
`SilverPalaceClient-Win64-Shipping.exe`，最长 900s），本档案 default_app 接
`prelaunch_flow: "SilverPalaceLauncher"`：GameAuto 在拉起脚本/模块 runner 前
先把游戏点起来（模块模式的 `_ensure_game_running_for_module` 要先见到游戏
窗口，否则 runner 首帧空等）。整条链提权，GameAuto 非管理员时流程的
`_uipi_block_reason` 会直接诚实失败。更新中/登录弹窗等其它启动器界面还没有
实机截图：找不到「开始游戏」180s 超时后带截图+OCR 落失败取证，不猜按钮；
流程 `close_process_on_finish` / `close_process_on_fail` 都关，复用用户已开的
启动器窗口时不会误杀启动器。**启动器界面与点击链路未实机跑过**（按截图定标）。

身份取证：
- 注册表卸载项 `HKLM\\...\\Uninstall\\SilverPalaceLauncherCN`：DisplayName
  「白银之城」、Publisher `Happyelements`；开始菜单与公共桌面快捷方式都叫
  「白银之城」。
- 启动器各 exe 的 Authenticode 签名有效，签名者「上海乐元素世界科技有限
  公司」，产品名 `SilverPalace Launcher`（版本信息里没有中文名，中文名只在
  注册表 / 快捷方式 / 窗口标题里）。海外名 Silver Palace。

启动链（1~3 为静态实锤或实测；4~5 为 UE 打包惯例 + 字符串证据）：
1. `<安装根>\\Launcher.exe`（**asInvoker**）：只导入 `shell32!ShellExecuteExW`
   （没有 CreateProcess），内含 `runas` 与 `SilverPalaceLauncherCN.exe` 字符串，
   还导入 FindFirstFile/FindNextFile——即「枚举版本目录 → runas 拉起真启动器
   → 自己退出」（实测真启动器的父 PID 已不存在）。官方快捷方式的目标就是它
   （带 `--from-startmenu` / `--from-shortcut`，参数用途未取证，本档案不带）。
2. `<安装根>\\<版本>\\SilverPalaceLauncherCN.exe`（取证时是 `1.2.8.2351\\`，
   **清单 requireAdministrator**，Qt 6.9.3）：整条链必然提权。顶层可见窗口
   标题「白银之城」（类 `Qt693QWindowOwnDCIcon`）——前台/截图判定可用。
   真启动器在**版本目录**里，换版本目录名就变，所以本档案的 launcher 指向
   根 stub，不把版本号写进配置。
3. `SilverPalaceMonitorCN.exe`：真启动器的子进程（清单 asInvoker，继承提权
   令牌），角色未取证（同目录有 `launcher_ipc.dll`）。**不是游戏本体**，别把
   它当游戏进程。
4. `<安装根>\\Silver Palace\\SilverPalaceClient.exe`：UE 引导程序（PDB 名
   `BootstrapPackagedGame-Win64-Shipping`），内嵌字符串
   `SilverPalace\\Binaries\\Win64\\SilverPalaceClient-Win64-Shipping.exe`。
5. `Silver Palace\\SilverPalace\\Binaries\\Win64\\SilverPalaceClient-Win64-Shipping.exe`
   （约 222MB）：真正的客户端。进程名按 UE 惯例取它（与白荆
   `GateMK-Win64-Shipping.exe`、暖暖 `X6Game-Win64-Shipping.exe` 同口径）；
   引导程序拉起它后即退出（**惯例，未取证**），所以不能拿
   `SilverPalaceClient.exe` 当游戏进程名。

提权与监控口径（与逆水寒同类）：
- 提权进程对非提权查询「不可见」：非提权探针下 WMI 的 ExecutablePath /
  CommandLine 对真启动器及其子进程全空（进程名和 PID 仍可枚举）。进程按
  **进程名 + PID** 跟踪；GameAuto 非管理员运行时，关闭 / 点击提权的启动器
  与本体会被访问拒绝 / UIPI 静默吞掉。
- 取证机的 UAC 是「管理员自动提权」（EnableLUA=1、
  ConsentPromptBehaviorAdmin=0、PromptOnSecureDesktop=0），stub 的 runas
  静默升权。**默认策略的机器**会在安全桌面弹 UAC 确认框，自动化点不到，而
  且安全桌面会把后续任务的点击全部挡住——无人值守请预提权（管理员运行
  GameAuto / 高权限计划任务）。
- 启动器 `app.conf.dat` 的 `SilverPalacerPath` 是启动器里可改的项：游戏本体
  可以装在和启动器不同的盘。磁盘统计因此只信 `_discovery.game_exe_path`
  （真实进程路径），不要按启动器所在盘推。

磁盘统计（disk_root_up_levels=4，**别照抄逆水寒的 1**）：
- 扫描根 = `_discovery.game_exe_path` 所在目录上溯 N 层。实跑后
  `remember_process_snapshot` 回写的是客户端进程路径
  `<安装根>\\Silver Palace\\SilverPalace\\Binaries\\Win64\\<Shipping>.exe`，
  从 `Win64` 上溯 4 层正好是安装根（Win64 → Binaries → SilverPalace →
  Silver Palace → 安装根），把 `<版本>\\` 启动器本体与 `Silver Palace\\`
  游戏体一并计入。
- **父目录 `<ProgramFiles>\\Game` 是公共父目录**（原神 / 蓝原 / 逆水寒都在
  这），上溯到它就会把别的游戏算进来。
- ⚠️ 缺 `_discovery` 种子时 disk_usage 会回落拿 `apps.SilverPalace.launcher`
  （根 stub，就在安装根上）再上溯 4 层——一路顶到盘符根，把整个盘算成本游戏。
  本机 app_config 已种 `_discovery.game_exe_path`；在 GUI 清空自动识别缓存
  后，先实跑一次让进程快照回填，或在磁盘管理页按游戏覆盖扫描目录。

⚠️ 通用文件名 `Launcher.exe`（逆水寒的根 stub 同名）——2026-12-12 起本档案开
`cleanup_by_pid_only`，任务全程只按 PID 管本轮进程，不再按名杀启动器：
- 开关没开时，`automation_controller` 有三处会从 `launcher` 的文件名推导出
  `launcher.exe` 去按名杀（大小写不敏感、全机通杀）：收尾的「额外终止启动器
  主进程」与 normal 型脚本名兜底（`_kill_related_processes`）、启动前预清理
  （同函数 + `_cleanup_stale_script_before_launch` 的 `script_process_name`）、
  收尾轮询扫杀与任务间隔冷却期扫杀（`_sweep_post_close_launcher_once`）。
  本机蓝原 / 鸣潮 / 逆水寒的启动器都叫 `launcher.exe`，命中就误杀。
- `_launch_normal` 原来用**子串**匹配找 `Launcher.exe` 的 PID（会命中同时在跑
  的 `launcher.exe` / `WuwaLauncher.exe` / `NikkiLauncher.exe` 等，收尾连坐杀
  整棵树）；PID-only 模式只认 CreateProcess 返回的那个 PID。
- 开关的契约见 `AutomationController._cleanup_by_pid_only`：只关「由文件名
  **推导**出来的按名杀」；显式点名的 `cleanup_processes` /
  `cleanup_cmd_patterns` / `close_launcher_processes` 仍然生效——所以接流程时
  这些名单**照旧禁入** `launcher.exe` 这种通用名（`close_flow_processes` /
  `window_process_names` 同理，蓝原 2026-12-03 误杀教训）。
- 代价是漏杀不补：根 stub 秒退后本轮进程树就断了，真启动器
  `SilverPalaceLauncherCN.exe` 与 `SilverPalaceMonitorCN.exe` 不在树里（runas
  提权链的父 PID 不是 stub），也不在游戏 exe 同目录——游戏关闭后它们会留着；
  提权进程只有管理员 GameAuto 才关得掉。若残留的真启动器会自我激活抢前台
  （鸣潮 2026-11-15 那种事故），按「明确点名」补
  `close_launcher_processes: [SilverPalaceLauncherCN.exe]`（名字唯一，不是
  通用名），别去关 `cleanup_by_pid_only`。
- 收尾按 PID 杀之前先核对身份（PID + 创建时间 + 进程名）：任务能跑半小时，
  stub 退出的 PID 可能已被系统分给别的程序。
- 备选（没采用）：把 `app_config.apps.SilverPalace.launcher` 改成
  `<安装根>\\<版本>\\SilverPalaceLauncherCN.exe`（路径发现会随版本目录迁移，
  见 `settings.discovery._resolve_version_dir_launcher`），名字唯一就没有通用
  名问题。代价是它必须由**管理员** GameAuto 用 CreateProcess 拉起，非管理员会
  立刻报 WinError 740（快速失败，不弹 UAC）。`app.conf.dat` 的
  `DirectClose=true` 暗示启动器可能在拉起游戏后自动退出，未取证。

⚠️ 腾讯 ACE 反作弊（AntiCheatExpert）：客户端目录
`SilverPalace\\Binaries\\Win64\\AntiCheatExpert\\`（ACE-Base64.dll、
ACE-BASE.sys、ACE-CORE.sys*、ACE-Service64.exe、ACE-Setup64.exe）；
取证机的系统里已有 ACE 的服务 `AntiCheatExpert Service` 与驱动 `ACE-BASE` /
`ACE-ADVT` / `ACE-SSC-DRV64`（游戏未运行时 Stopped / Manual）。**预注册只做
启动与监控，不往游戏里发任何合成输入。** ACE 是带内核驱动的反作弊：合成
输入、读内存这类自动化手段是否触发检测、是否导致封号**均未取证**——将来
接模板点击 / OCR 流程前先确认这一点并由使用者自担风险，不要默认照搬其他
游戏的点击链。

不设 update_window / update_key：game_update_calendar 按游戏逐家适配公告
解析，乐元素公告源未取样本前不猜；留空走「无官方公告」路径，不影响其他
游戏补跑。

2026-12-18 **module_mode.task 改指 OneDragonTask**：ok-sp 侧新增整合任务
「一条龙」（`tasks/one_dragon.py`：待办领取 → 邮箱领取 → 清体力进「实战锻炼」
副本 → 副本内驱动自动战斗 → 等回主世界，失败页只取证不点未知的「复苏」）。
此前 task 是 `LauncherTask`（只启动链路），日常流程要靠独立跑 Ko 任务；
`close_game` 保持 False（跑完停在主世界）。

2026-12-19 **提权实机整链复测通过**（ok-sp 1.0.0.31，管理员 `.venv` python +
`OK(headless).run_task`）：冷启动轮（`AutoStartGameTask` → `LauncherTask` → 一条龙）
待办/邮箱/进本/自动战斗约 2m17s 回主世界/侦探行令纪事页一键收取（行录等级 8→9）跑通；
修掉三处实机问题：① `AutoStartGameTask` 同步调未入队的 `LauncherTask.run()` 被输入守卫
误判 stopped（`delegated_task_run` 委派标记）；② 1.0.0.31 更新完成弹窗文字先到、按钮淡入期
首次点击被吞（先等 1.5s，20s 未重启就重新定位「确认」最多重点 3 次）；③ 侦探行令收取后
「一键收取」消失被误判离开页面（页面判据改「标题+按钮或常驻锚点『真理的信标』」，回执新增
「按钮消失且标题仍在」；「已领取」系任务状态标签不当收取提示）。修复后从主世界起第二轮
351s 全链完成，日志「一条龙完成：待办领取 0 项；邮箱领取完成；历练副本 1 轮；侦探行令
纪事无可收/行录已收」。同轮 ok-sp 页面骨架统一为 `PageSkeletonTask` 管线并补编排器适配器
（默认仍禁用/PLANNED，26 个离线测试；全量 552 项通过）。仍未做：读屏校准（E/Q/F 盲发）、
闪光提示音模板、`战斗失败` 页自动退出（只取证不点「复苏」）、多轮副本实机验证。

2026-12-20 **提权复测（客户端 1.0.0.36）**：冷启动的启动器段通过，但新版首启「正在编译着色器」
5 分钟以上把 ok-sp 的标题页等待（300s）耗尽、同批一条龙被连带禁用——ok-sp `tasks/launcher.py`
改为编译中暂停标题页计时 + 1800s 熔断（未改 game_auto 流程代码；修复后的编译场景未再实机复现）。
已运行接管 23s 通过；一条龙的待办/邮箱/城市地产/进本自动战斗通过后，因输入守卫检测到外部鼠标
左键按住而按设计让位停止，侦探行令与收尾本轮未执行。「战斗失败」页「复苏」经使用者一次性授权
取证：点击后 ≤3s 回主世界副本入口（是否消耗道具未取证，不构成自动点击授权）。含「历练领奖
闭环」的整链仍待一次无中断的实机复测；细节见 docs/conventions/04-game-flows/silver-palace.md。
2026-12-21 **对照其他脚本补齐 ok-sp 功能**（ok-sp 工程，默认关闭/离线验证未实机）：一条龙配置页新增
可选步骤 阶段计划/一键派遣/活动签到/漫游足迹礼盒/补活跃/咖啡工坊/红藤秘弈/希尔伯特旅馆；历练增强
（分类/副本/最高难度/预算/倍率/预留/多场续战/队列/周本，旧 `Max Dungeon Runs` 链路兼容）；启动阶段
一键登录/小月卡（LauncherTask，默认关）；邮件亮灰多状态、侦探行令周经验上限守卫；任务页新增可见
「皇家骑术竞技赛」与触发区「自动推进剧情」「自动收集线索」；以及 5s 异常重试/连续 5 次失败暂停通知、
诊断包 CLI（tools/export_diagnostics.py）与预览/保存截图 UID 马赛克。全部新页面未实机取证，核对清单见
ok-sp docs/validation.md。
2026-12-21 **一条龙启动前置补齐**：GameAuto 的 `prelaunch_flow` 只等客户端进程出现，游戏可能仍停在
标题页/着色器编译/加载页，而 `OneDragonTask` 要求主世界开局（`_ensure_main_world` 只等 15s）。
`module_mode` 新增 `bootstrap_task=LauncherTask` / `bootstrap_timeout=2100`：GameAuto 在一条龙前
先让 ok-sp `LauncherTask` 接管已运行游戏（点 CLICK TO START → 等更新/编译/加载 → 确认主世界），
前置失败直接中止并带失败取证，不再空跑一条龙。控制器会把 bootstrap 超时计入模块总等待时间；
未配置 bootstrap 的其它 module 游戏行为不变。离线回归
`tests/suite_silver_palace_one_dragon_20261221.py`。

2026-12-26 **提权实机一条龙（管理员 ok-sp `.venv` `python -m ok run_task OneDragonTask -c config:config`，冷启动）**：
启动器（1.2.8.2416）→ 小月卡领取 27 天 → 主世界 → 商城月度已购跳过 → 待办 1 项 → 邮箱领取全部 → 城市地产
108358→121115/112000（+12757=预览，冷却 299s）→ 增强历练（场景精力 240/240，清空体力规划 8 场）第 1 轮
自动战斗/回主世界/新横向转镜头 `turn_camera_horizontal` 实机找到沙漏（转向 31 步、行走 17 步、39.7s）/
「领取奖励」x1 消耗 30 核验/「再来一次」续战第 2 场均通过；第 2 轮通关回主世界后转镜头卡在屏幕左缘徽记
（(272,442)/(268,452)），2 次恢复额度耗尽于 `training_claim_prompt_not_found` 如实失败（无 pending 残留，侦探行令/
收尾未执行）。待查第二轮同向 `mouse_event` 停住原因；细节见 docs/conventions/04-game-flows/silver-palace.md。

"""

from .base import GameProfile, ModuleScriptSpec
from .registry import register

PROFILE = GameProfile(
    game_key="silver_palace",
    app_key="SilverPalace",
    display_name="白银之城",
    # 排在现有 11 个游戏之后（Nshm=11）
    order=12,
    # 客户端 exe 在 <安装根>/Silver Palace/SilverPalace/Binaries/Win64/ 下，
    # 上溯 4 层到安装根；再往上就是公共父目录 <ProgramFiles>\Game，不能去
    disk_root_up_levels=4,
    # 海外名 Silver Palace；目录/可执行文件名是无空格的 SilverPalace 写法
    aliases=("Silver Palace", "silverpalace", "白银之城"),
    # 2027-01-01 起接入 ok-sp 分步明细解析与回填（module 模式由 DailyItems 直落，
    # 独立运行 ok-sp 或补读历史/旧记录时由 daily_parser/daily_merge 补全步骤卡片）。
    daily_tool="ok-sp",
    daily_parser="game_auto.services.ok_sp_daily_parser:parse_latest_ok_sp_log",
    daily_merge="game_auto.games.silver_palace:merge_daily_log",
    hint=(
        "白银之城已接入 ok-sp 工程（独立 ok-script 3.0.13 工程，module 模式默认关）："
        "启动链整条提权，需管理员运行 GameAuto；默认任务为一条龙 OneDragonTask"
        "（待办/邮箱/清体力进本/副本自动战斗/回主世界/侦探行令，2026-12-19 提权实机整链跑通；"
        "2026-12-21 起配置页另有默认关闭的 阶段计划/派遣/签到/足迹礼盒/补活跃/咖啡/红藤/旅馆/历练增强 可选步骤，未实机取证）。"
    ),
    # ok-sp 没有打包 exe（独立 ok-script 工程 + 自带 .venv），路径配置是「工程根目录 +
    # python.exe」两个值，进不了 script_tools（那边是单 exe 口径）；在这里声明给路径
    # 向导生成两条可编辑项（与因缘精灵 ok-hna 同形，2026-12-14）
    module_script=ModuleScriptSpec(label="ok-sp"),
    default_app={
        "display_name": "白银之城",
        "script_name": "ok-sp",
        # 2026-12-15：先经官方启动器前置流程点「开始游戏」把游戏进程拉起来。
        # 启动器界面 1285x714 实机截图见 data/artifacts/ref_silver_palace_launcher_20261215.png；
        # 流程用模板 白银之城-开始游戏.png + OCR「开始游戏」兜底，等客户端进程出现。
        "prelaunch_flow": "SilverPalaceLauncher",
        "type": "normal",
        # 模板不带机器路径：本机真实启动器写在 app_config.apps.SilverPalace
        # （GUI 路径配置页可改）。换机/换盘只改配置不动代码。
        # 本机值指向安装根的 Launcher.exe stub：它用 runas 拉起版本目录里的
        # 真启动器（requireAdministrator），自己随即退出。
        "launcher": "",
        # 官方快捷方式带 --from-startmenu / --from-shortcut，用途未取证；
        # 语义不明就不照抄，先留空
        "launcher_params": [],
        # 根 stub 叫通用名 Launcher.exe：收尾 / 启动前预清理 / 轮询扫杀一旦按它的
        # 文件名杀，会连坐蓝原、鸣潮、逆水寒同名的启动器。开了就只按 PID 管本轮
        # 拉起的进程（见上方 ⚠️ 通用文件名一节与
        # AutomationController._cleanup_by_pid_only 的契约）。
        "cleanup_by_pid_only": True,
        # 进程名取客户端 Shipping exe（UE 引导程序 SilverPalaceClient.exe
        # 内嵌的目标路径实锤）；引导程序拉起它后退出，不能拿引导程序当本体
        "game": {"process_name": "SilverPalaceClient-Win64-Shipping.exe"},
        # launch 600s：启动器可能先做版本检查/资源更新；点「开始游戏」已由
        # prelaunch_flow（SilverPalaceLauncher）接管。监控上限 1800s 与其他 normal 型一致
        "timeouts": {"launch": 600, "monitor": 1800},
        "initial_wait": 5,
        # 阶段 2：headless ok-script runner + ok-sp 工程（2026-12-14 接入）。
        # 默认关闭；本机填 runtime_root / python_exe 后再在 GUI/CLI 启用。
        # 2026-12-18 起 task 指向 ok-sp 整合任务 OneDragonTask「一条龙」：
        # 待办领取 → 邮箱领取 → 清体力进「实战锻炼」副本 → 副本内自动战斗 → 等回主世界。
        # （之前是只走启动链路的 LauncherTask；ok-sp 侧 OneDragonTask 见 tasks/one_dragon.py，
        # 具体行为/失败页边界以 ok-sp README 为准，GameAuto 只负责拉起 runner 并等退出。）
        # close_game=False：一条龙跑完停在主世界，不自动关游戏。
        # timeout=1800s 是主任务硬上限（启动器界面 180s + 客户端 900s + 副本 600s 余量），
        # bootstrap_timeout=2100s 另计（标题页 300s + 着色器编译 1800s 熔断），模块总等待 3900s；
        # stall_log_sec=720s 高于启动器阶段最长静默等待，真卡死先熔断。
        # 本机 app_config.apps.SilverPalace 填 runtime_root / python_exe / script_exe
        # （机器路径不入库）；require_admin：整条启动链提权，非管理员直接失败。
        "module_mode": {
            "enabled": False,
            "runtime_name": "ok-sp",
            "task": "OneDragonTask",
            # 2026-12-21：prelaunch_flow 只把客户端进程点起来，此时游戏常还停在
            # 标题页/着色器编译/加载页；OneDragonTask 要求主世界开局（15s 确认）。
            # 先跑 ok-sp 的 LauncherTask 接管已运行窗口：点 CLICK TO START、
            # 等编译/加载、确认主世界；前置失败即中止，不空跑一条龙。
            # 不配该键的游戏行为不变。
            "bootstrap_task": "LauncherTask",
            "bootstrap_timeout": 2100,
            "timeout": 1800,
            "close_game": False,
            "stall_log_sec": 720,
            "require_admin": True,
            "runtime_root": "",
            "python_exe": "",
            "script_exe": "",
        },
    },
)

register(PROFILE)


def merge_daily_log(bridge, game, data, tool_name, game_key):
    """将 ok-sp 日志解析出的分步明细合入白银之城每日进度卡片（原地更新 game，DB 已有新鲜明细时优先保留）。"""
    del bridge, tool_name  # 接口保留字段；本逻辑仅依赖 game / data / game_key
    if not data or not data.get("tasks"):
        return game

    from ..services.ok_sp_daily_parser import (
        format_unfinished_script_message,
        log_report_timestamp,
        should_apply_parsed_log,
    )

    target = game if isinstance(game, dict) else {}
    db_tasks = list(target.get("tasks") or [])
    checked_at = float(target.get("checked_at") or 0.0)
    if not should_apply_parsed_log(db_tasks, checked_at, data):
        return game

    sign_tasks = [t for t in db_tasks if str(t.get("task_key") or "").startswith("sign_")]
    script_rows = [dict(t) for t in db_tasks if str(t.get("task_key") or "").startswith("script_")]
    log_ts = log_report_timestamp(data)
    unfinished_msg = format_unfinished_script_message(data["tasks"])
    for row in script_rows:
        if log_ts > checked_at + 15.0:
            row["status"] = "failed" if data.get("has_failed") else "success"
            row["message"] = unfinished_msg or ("失败" if data.get("has_failed") else "成功")
        elif unfinished_msg and row.get("status") == "success":
            row["message"] = unfinished_msg

    parsed_rows = [
        {
            "task_key": item.get("task_key") or item["key"],
            "task_name": item.get("task_name") or item["name"],
            "source": "script",
            "status": item["status"],
            "message": item.get("message") or "",
            "current": item.get("current"),
            "total": item.get("total"),
        }
        for item in data["tasks"]
    ]
    merged_tasks = sign_tasks + script_rows + parsed_rows
    completed = sum(1 for t in merged_tasks if t.get("status") in ("success", "already"))
    active = sum(1 for t in merged_tasks if t.get("status") != "skipped")
    denom = active if active > 0 else len(merged_tasks)
    progress = int(round(completed / denom * 100)) if denom > 0 else 0

    # _inject_external_log_progress 忽略返回值、依赖原地更新 target dict
    target.update({
        "game_key": target.get("game_key") or game_key,
        "game_name": target.get("game_name") or "白银之城",
        "uid": target.get("uid") or "",
        "nickname": target.get("nickname") or "",
        "is_all_success": bool(merged_tasks) and all(
            t.get("status") in ("success", "already", "skipped") for t in merged_tasks
        ),
        "has_failed": any(t.get("status") == "failed" for t in merged_tasks),
        "progress_percent": progress,
        "tasks": merged_tasks,
        "errors": list(target.get("errors") or []),
        "is_workflow": bool(target.get("is_workflow", False)),
    })
    return target

