"""逆水寒手游（NetEase，网易官方启动器系）。

2026-12-05 **预注册**：只登记身份与启动配置，让 GUI 列表 / 路径配置 / 磁盘
统计 / 游戏截图前台判定先认得出这款游戏。没有第三方脚本，也没有可解析的
脚本日志，故不设 daily_parser / daily_tool / monthly_flow / script_tools
（宁缺毋滥，有可靠数据源再补）。

2026-12-07 补上**启动+登录接管**（`runtime/nshm_launcher.py`，仅 OCR 点击，
无模板/无日常）：管理员下可自动走完「启动器 → 壳 → 登录页 → 主世界入口」。

2026-12-12 补上第一条游戏内日常**战令领取**（`runtime/nshm_battle_pass.py`）：
进主世界后 F4 打开战令 →「任务」「琳琅奖励」两个页签各把「一键领取」点到
消失 → ESC 回主世界；`post_launch_ingame_flow="nshm"` 时由控制器在登录接管
之后调用，跑完整条任务就地收口。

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
   登录阶段**不代点**活动弹窗（没有文字型关闭按钮，ESC 关不掉就不该乱按）；
   但日常流程进游历/小镇模块撞见「新活动速递」挡路时，由 `nshm_youli._dismiss_activity_popup`
   按特征字识别后只勾「下次更新前不再弹出」+ 点右上角 ✕（实测比例），OCR 复核消失
   才算关掉，**仍绝不点「立即参与」**（2026-12-27 事故起，见 docs/conventions/04-game-flows/nshm.md 5c）。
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
启动的进程树。2026-12-14 起档案开 `cleanup_by_pid_only`：此前缺这个开关，
12-14 12:51 启动前预清理从 launcher 文件名推导出 `Launcher.exe` 通杀，
把蓝原 5 个启动器进程（PID 1376/11796/13140/26456/…）一起杀了；开开关后
控制器收尾 / 启动前预清理 / 收尾轮询扫杀都不再按名杀同名启动器，只认本轮
亲手拉起的 PID（见 `AutomationController._cleanup_by_pid_only`）；游戏本体
`nshm.exe` 是独占名，照旧按名清理。

2026-12-14 补上**日课「游历」日常**（`runtime/nshm_youli.py`，内建动作
`nshm_youli`，流程键 `NSHM_DAILY`）：主世界 → F1 青崖书 → 推荐区「游历」卡 →
游历页看有没有能做的（点任务标记 → 任务卡「前往」→ 屏幕中心连点推进剧情，
选项点掉继续推，直到「点击空白」结算或退回游历页 → 复核起始标记已消失）→
「奖励领取」→ ESC 回大世界。这条路径**只管游历**——小镇是
另一张卡（`claim_town_once`：切「小镇」页 → F2/点击领取 → ESC），2026-12-16 用户口径
「子任务没有顺序，哪个刷出来了做哪个」；地图上今天没标记按空态跳过，不是失败。
纯 OCR 认页 + 认词点击，
**不是**写死坐标的序列；三处熔断（最大点击数 / 总超时 / ESC 连按不动即失败）。
两点注意：①任务标记优先配 `marker_templates`（彩色模板，use_color=True）或
`marker_point_fracs`（逐个验证的候选比例坐标）；两样都没配时走模块内的
`DEFAULT_MARKER_TEMPLATES`（12-14 从实机裁的两张蓝档模板），仍命不中则如实失败；
②未实机跑过，首次实跑要按页确认（F1 是否开青崖书 / 「游历」卡是否进对页 /
标记是否命中 / 连点是否在「点击空白」处收手）。

2026-12-16 **接进一条龙**（用户口径：游历是日课的一个分支，排在战令之前）：
`post_launch_ingame_flow="nshm"` 的钩子现在是「登录接管 → 日课游历 → 战令领取」
串跑，两条都在 `automation_controller._run_post_launch_hooks` 里直接调模块入口
（不走 run_flow：游戏已在主世界，run_flow 会重复拉进程撞单实例锁）。步骤参数
仍从 `flow_configs.json` 的 `NSHM_DAILY` 读（`nshm_youli.load_daily_step`），
手动跑与一条龙同源；该流程未配置/被禁用时**跳过游历、战令照领**（缺配置不连带
丢掉战令收益，日志会写明跳过原因）。游历失败不阻断战令，状态行写成
「游历失败(原因)；战令已领」这种逐条归因。

2026-12-16 同日后半段：日课入口从「只跑游历」升级成**青崖书看板**
（`runtime/nshm_daily.py`，内建动作 `nshm_daily`）——用户口径：日课是一整块，
「每天只需要完成五个任务即可，这五个任务可以换；每个任务右上角点一下会刷新任务；
朋友圈任务进去随便哪个朋友圈点个赞即可（全服的点过了就切本服点）；做完了点领取，
每个都要点，左下角 100 进度点一下」。看板层做的是：青崖书推荐区五卡 →
①可领的先领 ②卡名「小镇」→ 只走小镇路径（切「小镇」页领经营收益 → ESC 回看板）
③卡名「游历」→ 只走游历路径（`nshm_youli.run_youli_daily`：游历页有事件就做 → 领
「奖励领取」→ ESC）④卡名「朋友圈」→ 点赞子任务 ⑤卡名「好感度」→ 赠礼子任务（侠缘页
→ 阿初 → 相会 → 赠礼 → 随便选一件 → 赠送 → ESC×2，2026-12-17 接入）⑥卡名「拍照」→
拍照子任务（拍照模式 → 直接回车拍一张 → 点空白关闭结果 → ESC 回大世界，2026-12-13
接入）⑦不认识的卡点
右上角刷新换掉（卡名变了才算换成功）⑧收尾统一领一轮 ⑨点左下「日课点进度」100 节点 →
ESC 回大世界。**子任务没有固定先后**（2026-12-16 用户口径：「是看识别的，哪个刷出来了
做哪个，刷到游历走游历路径，刷到小镇走小镇路径，免得已经刷到其中一个了还非要刷到另一个
浪费时间」）：每轮按**卡位次（从左到右）**挑第一个认得出的未做子任务；子任务卡即使卡名
带噪声也不会被当「不认识的卡」刷掉。卡状态的可领只认 **OCR 大号「领取」水印**
（`claim_marker_slots`：整词 + 框高阈值，正文「领取经营收益」不误命中）；**不再用
像素亮度判可领**——未做完的亮卡 150~223 与可领卡 234 重叠，12-14 把没做的「剧组」
误判成可领连点 7 次。钩子侧：`NSHM_DAILY` 里配了 `nshm_daily` 步骤就
走看板，没配则退回原来的「只跑游历」，老配置不塌。
2026-12-18 补上**每周「风云狂欢礼」**（同在 `runtime/nshm_daily.py`，入口
`_do_carnival_gift`，内建动作仍是 `nshm_daily`，无新流程键）：看板右下角那颗箱子
（标签「风云狂欢礼」+ 下方角标「5/1」）→ 面板 → 右下按钮**按文案走状态机**
（「升级礼包」→ 点；变「领取」→ 停）→ 领取（用户口径两次）→ ESC 两次回主界面。
排在看板打开之后、五卡轮转之前（每周只有一次，不能被五卡子任务预算挤掉）；
失败或本周已领完只写进摘要，不阻断五卡与 100 进度，也不计入当日收益。

2026-12-15 补上**主世界「回赞」**（`runtime/nshm_like_back.py`，内建动作
`nshm_like_back`，流程键 `NSHM_LIKE_BACK`）：主世界 ESC → 系统菜单「主页」→
自己的个人主页「详情」→「记录」→ 点赞记录弹窗，只挑当天（本地日期）记录：
点头像 → 弹窗「进入个人主页」→ 对方主页「点赞」→ OCR 确认变成「已赞」→
ESC 一次回点赞记录 → 换下一条 → 全部处理完回主世界。一条龙钩子在
「日课看板 → 战令领取」之后串跑它；`NSHM_LIKE_BACK` 未配置/禁用只跳过。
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
    # 无外部日志源/第三方脚本（日常走本仓库内建 action + 一条龙 NSHM_*，
    # 见 hint 与 post_launch_ingame_flow），故不设 daily_parser / daily_tool，
    # 每日进度里也不会出现这张卡片（有外部日志源后再补，别先塞占位假数据）。
    # 2026-12-19 更正：旧注释只写「暂无…」易被读成「没有日常」，实际日课/战令/回赞已接入。
    # 提示里点明「管理员」：壳是 requireAdministrator，非提权启动时会卡在 UAC
    # 安全桌面，用户需要知道这不是脚本 bug（2026-12-06 实机）
    hint=(
        "逆水寒手游已注册（启动+登录接管+日课看板(领五卡/小镇+游历/朋友圈/好感度赠礼/拍照/100 进度)"
        "+每周风云狂欢礼(右下角箱子升级→领取)+战令领取+主页回赞，日课/战令/回赞已进一条龙）："
        "需用管理员运行 GameAuto。"
    ),
    default_app={
        "display_name": "逆水寒手游",
        "type": "normal",
        # 模板不带机器路径：本机真实启动器写在 app_config.apps.Nshm
        # （GUI 路径配置页可改），换机/换盘只改配置不动代码。
        # 启动器 stub 只负责拉起 NGP 壳（requireAdministrator），壳再起本体；
        # 参数放空即可——stub 自带 NGP 的 --url/--zr-home-dir 参数
        "launcher": "",
        "launcher_params": [],
        # 安装根启动器是通用名 Launcher.exe（蓝原 / 白银之城同名）：收尾 / 启动前
        # 预清理 / 轮询扫杀一律不能按 launcher 文件名推导通杀，只按本轮拉起的 PID 管
        # （2026-12-14 12:51 启动前预清理误杀蓝原 5 个启动器进程后补开）。
        "cleanup_by_pid_only": True,
        # 进程名取自安装目录实际 exe（nshm_Data 同名实锤）
        "game": {"process_name": "nshm.exe"},
        # 启动后由 runtime/nshm_launcher.py 接管：关更新弹窗 → 壳里点
        # 「闯荡江湖」→ 登录页/选角页各点一次「进入游戏」→ 主世界 HUD 双帧确认。
        # 非管理员会在这一步诚实失败。
        "post_launch_ensure_main": "nshm",
        # 12-08 实测：启动器 → 主世界约 324s（登录点击到主世界就占 3 分 12 秒），
        # 300s 会卡线；480s 仍在模块上限 540s / 任务心跳 600s 之内。
        "post_launch_ensure_main_timeout": 480,
        # 进主世界后由钩子串两条流程（2026-12-16 起顺序固定，见档案 docstring）：
        # ① runtime/nshm_daily.py 日课看板——青崖书 → 推荐区五卡（先领可领的）→
        #   小镇卡只走小镇路径（领经营收益）/ 游历卡只走游历路径（转调 nshm_youli）/
        #   朋友圈点赞 / 好感度赠礼 / 拍照（回车拍一张 + 点空白关结果）
        #   （子任务无固定先后：按卡位次，哪个认出来做哪个）
        #   → 不认识的卡点右上角刷新换掉 → 收尾再领一轮
        #   → 点左下「日课点进度」100 节点 → ESC 回大世界（预算默认
        #   nshm_daily.CHAIN_TIMEOUT_SEC=480s，可在 flow_configs 的 NSHM_DAILY
        #   步骤里写 timeout_sec 覆盖）；`NSHM_DAILY` 没配 `nshm_daily` 步骤时退回
        #   旧的「只跑游历」路径（nshm_youli.run_youli_daily）；
        # ② runtime/nshm_battle_pass.py 战令领取——F4 →「任务」/「琳琅奖励」两个
        #   页签各把「一键领取」点到消失 → ESC 回主世界（HUD 双帧确认才算到）；
        # ③ runtime/nshm_like_back.py 回赞——主世界 ESC → 主页 → 详情 → 记录 →
        #   只处理当天记录：点头像 → 进入个人主页 → 点赞 → 确认「已赞」→ ESC 一次
        #   回记录 → 全部处理完回主世界。流程键 NSHM_LIKE_BACK 未配置/禁用时跳过。
        # 三条跑完整条任务就地收口，不再进监控长轮询。
        "post_launch_ingame_flow": "nshm",
        # 战令预算：开页 8s + 两个页签各领一轮 + 回主世界，正常半分钟左右；180s
        # 是给首跑取证留的余量（模块上限 540s，低于任务心跳看门狗 600s）。
        # 游历单独用 CHAIN_TIMEOUT_SEC 或流程配置里的 timeout_sec，不共用这个值。
        "post_launch_ingame_flow_timeout": 180,
        # 结论以「游历 + 战令」两条流程的到达态为准，不看运行时长：冷启动登录本身
        # 就占 5 分钟上下，登录快的那天会被 MIN_RUN_TIME 刷成「运行时间过短」假警告
        "skip_min_run_warning": True,
        # launch 600s：壳启动会先跑 nshm_patcher 版本检查，还可能弹「启动器可
        # 更新」，等人工点掉。monitor 自 2026-12-12 起不再用到（启动后钩子就地
        # 收口），数值与其他 normal 型游戏保持一致
        "timeouts": {"launch": 600, "monitor": 1800},
        "initial_wait": 5,
    },
)

register(PROFILE)
