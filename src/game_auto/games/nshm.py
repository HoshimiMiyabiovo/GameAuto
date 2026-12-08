"""逆水寒手游（NetEase，网易官方启动器系）。

2026-12-05 **预注册**：只登记身份与启动配置，让 GUI 列表 / 路径配置 / 磁盘
统计 / 游戏截图前台判定先认得出这款游戏。仓库内没有日常流程、模板点击序列
或第三方脚本适配，故不设 daily_parser / daily_tool / monthly_flow /
script_tools（宁缺毋滥，有可靠数据源再补）。

2026-12-07 补上**启动+登录接管**（`runtime/nshm_launcher.py`，仅 OCR 点击，
无模板/无日常）：管理员下可自动走完「启动器 → 壳 → 登录页 → 主世界入口」。

启动链路（2026-12-06 提权实机走通；12-05 只到安装根启动器）：

1. `Launcher.exe`（安装根，版本信息「逆水寒手游桌面版启动器 / 网易」，
   **asInvoker**）只做一件事：CreateProcess
   `NGP\\LootHoarder.exe --url=http://loot-hoarder/ui/zrhtml/main.html
   --zr-home-dir=../../..`，随后自己退出（进程树父链在它这里断掉）。
2. `NGP\\LootHoarder.exe` 是 Electron 3.0.3764 壳（产品名「逆水寒手游」，
   app-user-model-id `com.163.nshm`），**清单 requireAdministrator**：
   整条启动链必然提权，这不是可选项。本机 UAC 是「管理员自动提权」
   （ConsentPromptBehaviorAdmin=0）时静默升权；默认策略机器会在安全桌面弹
   UAC，自动化点不到 —— 预提权（管理员运行 GameAuto / 高权限计划任务）后
   再拉启动器才稳。壳的单实例锁是 `%APPDATA%\\逆水寒手游\\lockfile`，
   crash-handler 上报 `https://ssl.hi.163.com/lhpp/nshm/ngp/crash`。
   壳的顶层窗口标题是「逆水寒手游」，本体窗口是「逆水寒手游桌面版」（前台/
   截图判定可用，别拿通用进程名 `LootHoarder.exe` 当游戏）。
3. 壳启动时先跑 `nshm_patcher.exe` 做游戏文件版本检查（日志落在
   `game/log/nshm_patcher.<时间>.log`，内容是异或混淆的），再查自身更新
   （`NGP/resources/app-update.yml` → `https://l36.update.netease.com/ngp/hz/version/`）。
   自更新提示框「逆水寒手游启动器（x.y.z）可更新」会占住窗口等人工点
   【取消】/【确定】；待装包在 `%LOCALAPPDATA%\\nshm-updater\\pending\\`
   （12-06 本机是 3.0.3764 → 已下载 3.0.4096）。`NGP/resources/elevate.exe`
   只被 electron-updater 用来装更新包，**不参与起游戏**。
4. 点「进入游戏」= 壳直接 CreateProcess `game\\nshm.exe -ngp`（继承管理员
   完整性），没有 runas/ShellExecute；本体再起
   `NSHNeacClient.exe <game_pid>`（反作弊客户端 NeacProtect）与
   `UnityCrashHandler64.exe --attach <game_pid>`。
5. 提权的真正原因是反作弊驱动：`game\\NeacSafe64.sys` 被复制为
   `C:\\Windows\\System32\\drivers\\NSHNeacSafe.sys`（两者 SHA256 一致），
   注册为服务 `NSHNeac`（FILE_SYSTEM_DRIVER / DEMAND_START /
   FSFilter Activity Monitor / 依赖 FltMgr）。**服务与过滤注册是临时的**：
   游戏退出后服务/注册表键/fltmc 过滤全部消失，只剩
   `System32\\drivers\\NSHNeacSafe.sys` 这个文件（12-06 实测）；要判断
   反作弊是否在跑，别查服务是否常驻，查 `game/logs/NeacLoader<pid>.log`
   （只有两行，`port <game_pid>`）和进程 `NSHNeacClient.exe`。
6. **登录已自动化（2026-12-07 提权实机走通到主世界；12-08 界面改版后复核）**：
   本体停在 UniSDK 登录页（本机账号已记住，中央卡片只有掩码手机号
   `156****8168` + 「进入游戏」+「使用其他账号登录」，右侧竖排是账号/公告/
   协议/修复/网络/设备/找回/退出）。**登录页还有一颗「闯荡江湖」装饰位，
   点它页面不动**（12-08 连点 14 次实锤），真正入口只有「进入游戏」。
   点「进入游戏」→ 加载页（`进入游戏中 xx%` + 资源版本，约 1 分钟）→
   **选角页**（`登录展示`/`资讯` + 右下角「进入游戏」）→ 点它进主世界
   （HUD：`跳跃空格`/`冲刺左Shift`/`上马`/`承影`）。进世界后还会叠
   「新活动速递」（「立即参与」，点它跳活动页）与「邮箱邮件积压」提示。
   **NGP 壳主界面按钮 12-08 已改叫「闯荡江湖」**（旧版是「进入游戏」），
   壳里这一步必须认新文案，否则永远起不来本体。
   自动化只点三处（壳「闯荡江湖」、登录页「进入游戏」、选角页「进入游戏」），
   **不代点**活动弹窗（没有文字型关闭按钮，ESC 关不掉就不该乱按）。
   实现在 `runtime/nshm_launcher.py`，app 配置
   `post_launch_ensure_main="nshm"` 时由 automation_controller 在启动器拉起后
   接管：查管理员 → 关更新弹窗（点「取消」按当前版本继续）→ 壳里点
   「闯荡江湖」→ 等 `nshm.exe` 窗口 → 按 OCR 页面阶段（登录页/加载页/
   选角页/主世界）推进，主世界要 HUD 锚点连续 2 帧命中才算成功。
   非管理员直接诚实失败：壳和本体都是提权进程，UIPI 会把点击静默吞掉。
   明文打点在 `game\\nshm_Data\\Plugins\\x86_64\\NtUniSdk.log`（`LoginUI` +
   DRPF `https://drpf-l36.proxima.nie.netease.com/`），`game/log/client.log`
   是混淆格式，别当解析源。直拉本体（不带 `-ngp`）仍未验证：`-ngp` 是
   启动器会话标记，登录态由 NGP 壳 + UniSDK 下发，不押注。

监控口径（2026-12-06 实测）：提权后的壳/本体对非提权查询是「不可见」的——
WMI 的 CommandLine/ExecutablePath/Owner 全空，psutil 带 attrs 查询甚至会整条
跳过该进程。所以只按**进程名 + PID** 跟踪本轮进程树；将来要往壳里做模板点击
时，GameAuto 自身也必须管理员运行，否则 UIPI 会静默吞掉合成点击（与
`foreground_flow_runner._uipi_block_reason` 同一类问题）。

不设 update_window / update_key：game_update_calendar 按游戏逐家适配公告解析，
网易公告源未取样本前不猜；留空走「无官方公告」路径，不影响其他游戏补跑。

disk_root_up_levels=1：exe 在 `<安装根>/game/` 下，上溯 1 层到安装根，把
`Launcher.exe` / `NGP/` / `patch/` 一并计入磁盘占用（与蓝色星原同理）。

⚠️ 本启动器文件名是通用的 `Launcher.exe`：接流程/收尾时**不能**把它放进
close_flow_processes / window_process_names 之类的按名清理名单——蓝原
2026-12-03 探针实锤按名兜底会误杀本机其他游戏的启动器；只按 PID 管理本轮
启动的进程树。
"""

from .base import GameProfile
from .registry import register

PROFILE = GameProfile(
    game_key="nshm",
    app_key="Nshm",
    display_name="逆水寒手游",
    # 排在现有 10 个游戏之后（PetitPlanet=10）
    order=11,
    # exe 在 <安装根>/game/ 下，上溯 1 层到安装根（启动器/NGP/patch 在这层）
    disk_root_up_levels=1,
    # 官方全称「逆水寒手游桌面版」（nshm_Data/app.info 实锤）；
    # 命令行/社区语境常出现无「手游」的「逆水寒」
    aliases=("逆水寒手游桌面版", "逆水寒", "Justice Mobile"),
    # 暂无任何外部日志源与第三方脚本：不设 daily_parser / daily_tool，
    # 每日进度里不会出现这张卡片（有日志源后再补，别先塞占位假数据）。
    # 提示里点明「管理员」：壳是 requireAdministrator，非提权启动时会卡在 UAC
    # 安全桌面，用户需要知道这不是脚本 bug（2026-12-06 实机）
    hint="逆水寒手游已注册（启动+登录接管）：需用管理员运行 GameAuto；暂无日常脚本。",
    default_app={
        "display_name": "逆水寒手游",
        "type": "normal",
        # 模板不带机器路径：本机真实启动器写在 app_config.apps.Nshm
        # （GUI 路径配置页可改），换机/换盘只改配置不动代码。
        # 启动器 stub 只负责拉起 NGP 壳（requireAdministrator），壳再起本体；
        # 参数放空即可——stub 自带 NGP 的 --url/--zr-home-dir 参数
        "launcher": "",
        "launcher_params": [],
        # 进程名取自安装目录实际 exe（nshm_Data 同名实锤）
        "game": {"process_name": "nshm.exe"},
        # 启动后由 runtime/nshm_launcher.py 接管：关更新弹窗 → 壳里点
        # 「闯荡江湖」→ 登录页/选角页各点一次「进入游戏」→ 主世界 HUD 双帧确认。
        # 非管理员会在这一步诚实失败。
        "post_launch_ensure_main": "nshm",
        # 12-08 实测：启动器 → 主世界约 324s（登录点击到主世界就占 3 分 12 秒），
        # 300s 会卡线；480s 仍在模块上限 540s / 任务心跳 600s 之内。
        "post_launch_ensure_main_timeout": 480,
        # launch 600s：壳启动会先跑 nshm_patcher 版本检查，还可能弹「启动器可
        # 更新」，等人工点掉；监控上限 1800s 与其他 normal 型游戏一致
        "timeouts": {"launch": 600, "monitor": 1800},
        "initial_wait": 5,
    },
)

register(PROFILE)
