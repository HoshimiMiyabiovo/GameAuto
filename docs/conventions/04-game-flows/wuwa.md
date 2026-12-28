# 鸣潮（Wuthering Waves） — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

### 鸣潮启动器更新流程 (重要, 2026-10-16)

- 鸣潮官方启动器**有游戏更新时右下角按钮从「进入游戏」变为「更新」**（同位置青色渐变按钮，只文字不同）。`flow_configs.json` 的 `WuwaLauncher` 流程已加 4 步：①「游戏更新」click_template `assets/templates\鸣潮-更新.png` + `optional_if_missing: true`（无更新跳过，timeout 8s）②「等待更新完成」wait_template `鸣潮-进入游戏.png`（timeout 3600s，下载完按钮变回进入游戏）③「进入游戏」④ wait_process
- 两个按钮模板**灰度互不混淆**（同场景匹配 1.0，交叉 0.625 < 阈值 0.8），裁模板用 HSV 青色分割定位右下角按钮
- `optional_if_missing` 的语义是 **timeout 到点才跳过**（循环内搜到即 break），所以"检测某状态不存在"的步骤 timeout 要短（8s），否则无更新时每次空等
- 下载中按钮若变「更新中 xx%」导致更新模板失配 → optional 跳过 → wait_template 等「进入游戏」回来即可，流程不会卡死
- **启动器版本更新模态框自动点击（2026-12-22 实锤）**：官方启动器还会弹同 PID 的独立顶层窗 `krupdatereminderdlg`（标题「启动器版本更新」，按钮「退出 / 更新」）。11-18 的 `ocr_match_mode=exact` 只保证步骤1 不点标题，但弹窗出现后没有任何步骤点弹窗的「更新」：步骤1 隔着弹窗命中主窗按钮图并 `confirm_type=none` 默认成功，步骤2 起每 5s OCR 扫到 20~29 个文本区域却永远等不到「进入游戏」，白等 `timeout_sec=3600`（12-22 4.0 更新卡 30+ 分钟，人工提权点掉才解开）。修法：`foreground_flow_runner._find_wuwa_launcher_update_modal` 按「同 PID + 类名 `krupdatereminderdlg` 或标题「启动器版本更新」」认弹窗，`_handle_wuwa_launcher_update_modal` 在弹窗窗口上 exact 扫「更新」并前台点击、等弹窗消失；`_locate_step_target` 每轮定位前按流程级开关 `handle_launcher_update_modal` 调用（无弹窗时仅一次顶层窗枚举），自更新重启后的窗口由既有 `_refresh_flow_window` / `_recover_flow_window` 接管。`WuwaLauncher` 与 `WUWA_VERSION_SHOP` 两份配置均已开启；回归 `tests/suite_wuwa_launcher_update_modal_20261222.py`。注意弹窗是独立顶层窗，窗口归属判据会把它按「标题不符」跳过，所以**不能**指望 `_find_window_by_filters` 认领它，必须按同 PID 单独扫。
- **游戏内资源下载闸（2026-12-22 #998/#999/#1001/#1003，12-08 #717/#724 同型）**：版本更新日启动器更新完、点完「进入游戏」后，客户端还要在游戏内下资源包（主界面左下角「正在下载： x.xG/x.xG」进度条 + 公告弹窗盖屏）——直接进「主世界就绪」按 ESC 全被公告页吃掉判失败，一次下载被批次撞 4 轮留 8 张取证图。修法是通用内建动作 `wait_text_absent`（`foreground_flow_runner._act_wait_text_absent`）：窗口 OCR 看到 `target_text` 就静默轮询等它消失（连续 2 轮不见才算真消失、窗口最小化/关闭绝不当「已消失」、每轮喂任务看门狗心跳、每 5 分钟一行进度日志），`WUWA_VERSION_SHOP` 在「登录页确认」与「主世界就绪」之间插「等待游戏内资源下载完成」（poll 15s / timeout 7200s / on_fail=fail）；平时下载条不存在首轮即过零开销，崩铁/异环版本商店同型坑可直接复用。已知取舍：整窗 OCR 不裁区域，公告正文若恰好含「正在下载」会等到超时判失败（宁可空等不误放行），真遇到了再配 `done_texts` 或收紧。回归 `tests/suite_wuwa_ingame_download_gate_20261222.py`。
- **游戏内热更重启提示弹窗点击与窗口重接管（2026-12-26 #1051 实锤）**：`WUWA_VERSION_SHOP` 补丁下载完转入「补丁合成进度100%」后，游戏主窗口内会弹出模态框「提示 / 更新完成，游戏即将重启。 / 确认」（非独立顶层窗）。旧流程没有处理该弹窗，步骤 7「主世界就绪」ESC×12 全被吞掉判失败。修法：`foreground_flow_runner._handle_wuwa_game_restart_modal` 按流程开关 `handle_game_restart_modal` 扫描并 `exact` 点击「确认」，再由 `_wait_restarted_process_window` 等待旧窗口关闭（或新 PID 主窗先起）并按目标游戏进程名（优先 `switch_window_to_process_on_appear`，兜底 `_process_name_of(old_pid)`，**不**走含 `launcher_main.exe` 的流程级 `window_process_names`，避免误接管仍在后台的启动器）重新接管窗口；已接入 `_act_press_key`（重置按键重试、限制最大重启次数、未重启不盲按 ESC）、`_act_wait_text_absent`（清零 `absent_streak`）、`_locate_step_target`（仅非内建动作，防首轮双扫 OCR）。两份配置 `WUWA_VERSION_SHOP` 已开启；回归 `tests/suite_wuwa_game_restart_modal_20261226.py`。
- **游戏内公告弹窗遮挡放行与模板关闭（2026-12-22 #998/#999/#1001/#1003 补齐）**：同批取证帧还暴露第二个问题——鸣潮登录页公告弹窗（「推荐 / 公告 / 资讯」）由 `Client-Win64-Shipping.exe` 的子进程 `KRWebClient.exe` / `KRWebRender.exe`（不同 PID）承载。旧 `_window_obscured_ratio` 与 `_foreground_click_block_reason` 只放行同 PID：OCR 把公告误判成「被遮挡约 100%」切到看不见公告的 WGC（四张 `_ocr.jpg` 全是底图框叠在公告截图上），点击防护也会拒点公告右上角 `✕`；同时 `overlay_guard` 此前强制要求 OCR `texts`，对纯图标 `✕` 失明。修法：① `ocr_click_tester.is_owned_overlay_pid` 按显式白名单（`krwebclient.exe` / `krwebrender.exe` / `krsdkexternal.exe`）+ 存活父子链 + `create_time` 防 PID 复用放行，接入 `_window_obscured_ratio` 与 `_foreground_click_block_reason`（非白名单/非后代/假 PID 一律 fail-closed）；② `_dismiss_flow_overlay` 新增 `detect_template` 区域限定纯图标检测与复核；③ `WUWA_VERSION_SHOP` 的「主世界就绪（ESC 唤出终端）」配步骤级 `overlay_guard`，模板 `assets/templates/wuwa/notice_close_x.png` 裁自 144532 失败帧 `(1546,155)-(1608,217)`（62×62，`region=[0.78,0.13,0.87,0.22]`，`scales=[1.0]`，`confidences=[0.9]`，四帧实测 1.000、全窗其余位置最高 0.561），连续两次模板点击兼容首击仅聚焦 WebView。回归 `tests/suite_wuwa_notice_overlay_20261222.py`。

### 鸣潮启动链 (重要)

- `apps.WutheringWaves.prelaunch_flow = "WuwaLauncher"`：跑鸣潮任务时先执行
  `flow_configs.json` 的 `WuwaLauncher` 流程（启动官方启动器 launcher.exe →
  模板/OCR 点击「进入游戏」→ wait_process 等 `Wuthering Waves.exe` 出现），
  **完成后才启动 ok-ww**。机制由 `automation_controller._run_prelaunch_flow` 提供。
- 启动器进程：launcher.exe 启动后主进程是 `launcher_main.exe`（PID 不同），
  窗口跟随靠 `window_title_keywords`（['wuthering','waves','鸣潮','launcher']），
  不要只依赖启动 PID。
- launcher 最小化到托盘时 `ShowWindow(SW_RESTORE)` 需要**同完整性级别**（GUI 以管理员
  运行才能恢复管理员的启动器窗口）。非管理员进程恢复无效会表现为"模板一直匹配不到"。
- WuwaLauncher 开了 `enable_ocr_fallback=true`（OCR 找「进入游戏」兜底），
  模板分辨率与实际屏幕不符时靠它救。
- **启动器改版本目录结构（2026-12-19 实锤）**：3.2.0.2 更新（12-18）后，安装根
  `launcher.exe` 退化成 714KB 引导 stub（拉起新版本后自退），启动器三件套（12-21 更正：版本目录的 `launcher.exe` 仍是引导 stub，真启动器本体是 `launcher_main.exe`，见下方终判条）
  `launcher.exe` + `launcher_main.exe` + `launcher_updater.exe` 移到
  `<安装根>\<版本号>\` 子目录（当前 `3.2.0.2\`），另多出 `kr_game_cache` 目录。
  `WuwaLauncher` 原先 `exe_path` 仍指根目录 stub，前置流程必超时（12-19
  10:31/11:51 两次「未找到窗口（目标进程存活=False）」；错误里列的
  `inkstone*.exe`（书生）/`FufuLauncher.exe`（米游社扫码工具，虽被路径发现误写进
  Nshm.script_process_name 但非逆水寒脚本）是桌面常驻进程，模糊匹配干扰项，与鸣潮无关）。修法：配置改 `exe_glob: .../Wuthering Waves/[0-9]*/launcher.exe`
  （`_resolve_exe_path` 按 mtime 取最新，游戏再更新不用改；**必须删掉 `exe_path`**，
  它优先级更高，存在时不会落到 `exe_glob`）；`flow_configs.json` 与
  `flow_configs.example.json` 已同步；上游 ok-ww 不碰启动器（其 `config.py` 只找
  `Wuthering Waves Game\Wuthering Waves.exe` 本体），升级 ok-ww 修不了这条，
  `window_process_names` 不变。
- **2026-11-04 起可选模块模式**：`apps.WutheringWaves.module_mode.enabled=true`
  时，WuwaLauncher 之后不再启动 `ok-ww.exe`，而是启动常驻 headless runner
  （`tools/okww_module/runner.py`，ok-ww bundled python）并调度 `DailyTask`。
  运行时固定 `data/okww/src`（v3.7.17），`configs` 用 junction 指向现有安装；
  旧链路保留，改回 false 即回滚。输入节流和验收口径见
  `docs/鸣潮自动战斗脚本编写流程.md` 第 13 节。
  **退出回收（2026-11-17 补，11-16 深夜漏杀实锤）**：runner 常驻等待重连、
  控制端退出不自杀——GUI 退出钩子原来只置停止标志，空闲 runner 会以无窗口
  后台 python 形态一直挂着。现 `AutomationController.shutdown_module_runtime()`
  （停当前会话 + 扫杀孤儿）由 `gui._cleanup_on_quit` 显式调用；回归
  `tests/suite_module_runtime_shutdown_20261117.py`。
  **runner 空闲自杀（2026-11-28 补）**：退出钩子只在 GUI 正常退出时跑，GUI 被强杀/
  崩溃时孤儿扫杀也不执行——11-28 实锤 PID 8448 在客户端断开、任务停掉后还挂了一整晚。
  现 runner 自己判断「无控制端连接 + 无任务在跑 + 空闲 ≥ `IDLE_EXIT_SEC`（默认 120s，
  环境变量 `GAMEAUTO_OKWW_IDLE_EXIT_SEC` 可调）」就收摊；有任务时永不触发。回归
  `tests/suite_okww_runner_idle_exit_20261128.py`。
- **GUI 内置 ok-ww 开关（2026-11-19）**：鸣潮专项页顶部「内置 ok-ww」开关用内置副本的
  `data/apps/ok-ww/python/pythonw.exe main.py` 直启 GUI 引擎（同 `start-ok-ww-direct.bat`，
  不走 ok-ww.exe 管理器、不触发 UAC/自动更新），关闭开关结束该 pythonw 进程。只认
  项目 `data/` 下的副本（当前 `data/okww/ok-ww-v3.8.3`；外置安装被忽略）；一条龙运行中禁用；子进程
  PYTHONPATH 剥离项目 `src`（沿用 2026-11-16 的 onnxocr 坑护栏）。回归
  `tests/suite_builtin_okww_gui_20261119.py`。
- **收尾必须清理官方启动器（2026-11-15 事故固化）**：官方启动器 launcher.exe
  （主进程 launcher_main.exe，装**独立目录**）在鸣潮任务收尾后残留，会自我
  激活拉到前台遮挡下一个游戏——09:27 鸣潮收尾杀漏 → 09:35:20 暖暖启动时
  「窗口归属不符已跳过: launcher_main.exe 标题=鸣潮」→ 09:35:38 暖暖游戏窗口
  「被遮挡约 100%」失败（11:08 重试成功只是启动器已被关掉的时序运气）。
  根因：`_kill_related_processes` 清单来源里 config["launcher"]（鸣潮没配）、
  `cleanup_processes`（没配）；`_sweep_post_close_launcher_once` 三路候选
  （launcher 键 / `close_launcher_processes` / **游戏目录扫 \*launcher\*.exe**）
  全空——启动器不在游戏目录，第三路天生扫不到；`_cooldown_before_next_task`
  的冷却期扫杀是死代码无调用点。修法：`games/wuwa.py` default_app 配
  `cleanup_processes` + `close_launcher_processes` 双键（launcher.exe /
  launcher_main.exe）——前者任务各杀点（含启动前预清理，时序在 prelaunch
  之前安全）立即杀，后者收尾 4s 轮询扫杀覆盖延迟弹出。回归
  `tests/suite_wuwa_launcher_cleanup_20261115.py`。**同款排查提示**：其它
  用独立目录官方启动器的游戏（暖暖 xstarter.exe 等）如有同类遮挡事故，
  照此配两个键即可。
- **启动器目标 exe 终判：直指版本目录 `launcher_main.exe`（2026-12-21 实锤）**：
  12-19 改的 `exe_glob: .../[0-9]*/launcher*.exe` 按 mtime 仍选中版本目录里的
  `launcher.exe`（714KB，与安装根同一个引导 stub）。`_launch_maybe_elevated` 的
  `Popen([exe], cwd=os.path.dirname(exe))` 把 cwd 钉在版本目录，stub 把当前目录当
  安装根再拼一层版本号，去找 `<安装根>\3.2.0.2\3.2.0.2\launcher_main.exe`（磁盘上
  不存在），启动器弹 Windows「找不到文件」错误框；`WuwaLauncher` 每轮 OCR 只读到
  错误框文字、永远等不到「进入游戏」，12-20 15:19 那次卡到 15:24 被用户手动停止，
  12-19 两次「未找到窗口」/ 一次卡满 30 分钟同源。**修法：`exe_glob` 收窄为
  `.../Wuthering Waves/[0-9]*/launcher_main.exe`**（版本目录里真启动器本体，709KB，
  同目录带 `.deps.json` / `.runtimeconfig.json`，可直接运行；`window_process_names`
  已含 `launcher_main.exe`、标题关键词已含「库洛」，窗口能正常认领）。两份配置已同步
  （2026-12-21），待实机验证。

### 心锁守轮椅轴本地补丁（Hsin.py）

- **生效位置**：`apps.WutheringWaves`（module_mode `runtime_root` 或内置 ok-ww
  `working`）下 `configs/custom_teams/Hsin__ShoreKeeper__Suoming/`。
  `CustomCharLoader.load_team_char_class`（`CustomCharLoader.py:459`）固定读
  `Hsin.py`（不看 `team.json` 的 `code_mode`），但导出 zip 与「恢复导入码」读
  `Hsin.import.py`，`drifted_team_members` 也比对两份——因此本地改动必须
  **两份字节同步**，避免模式切换丢补丁或触发漂移弹窗。
- **补丁一（10-31）**：`H2_R2_GAP = 0.5`（`_enter_finisher` 里 R2 前固定留 0.5s，
  等震寰宇清场后的下一波怪刷新，避免万阙垂天打空）。
- **补丁二（12-27）**：`_post_r_normal_step()` 不再无条件先打满 2.65s A4 再读协奏——
  改为**先查协奏**：满协奏（`_full_con()` 连续 3 帧真实 1.0，0.99 不算）直接标记
  `done` 走 Q 切守，一下 A 不打；未满才连点，且每拍后再查协奏，**途中打满立即
  收招交守**（不执行剩余输入与 0.25s 收招）。始终不满才按原 2.65s + 0.25s 预算跑完；
  处决打断逻辑保留（未完成时 `elapsed` 归零，但处决若补满协奏，下一步直接交守）。
- **恢复方式**：重导工坊 `心锁守轮椅轴日常`（nympheon v1.0.1）后，在原版 `Hsin.py`
  所在目录执行 `git apply <仓库根>/tools/okww_patches/hsin_post_r_full_con_skip.patch`，
  再复制一份为 `Hsin.import.py`（补丁同时包含 10-31 的 `H2_R2_GAP=0.5` 与 12-27 的
  满协奏免白打，已在原版字节上验证 `git apply` 干净应用且结果与线上一致）。
- **回归**：`tests/suite_okww_hsin_post_r_con_20261227.py`（直接 exec 真实
  `Hsin.py` + 虚拟时钟，覆盖满协奏零普攻/0.99 误判防护/途中满提前收招/预算跑满幂等/
  处决清零重打与处决补满免重打/`H2_R2_GAP` 与补丁恢复一致性；本机无 `data/okww`
  时 SKIP 退出码 0，已登记 CI）。

### 绯洛穗防原地罚站本地补丁（Suisui.py / Lucilla.py）

- **生效位置**：同上，`configs/custom_teams/Hiyuki__Lucilla__Suisui/`（楽山 v1.1.1
  `Hiyuki_Lucilla_Suisui`）。同样要求 `Suisui.py` 与 `Suisui.import.py`、
  `Lucilla.py` 与 `Lucilla.import.py` 两份字节同步（防 `drifted_team_members` 判漂移、
  防导出 zip 带走旧导入码），`team.json` 本地版本标记 `1.1.2-local` 并在说明末尾追加
  「本地补丁(12-27 防罚站)」段。改前原件备份在 `data/backups/okww_custom_teams_20261227/`。
- **背景取证（2026-12-27 22:44~22:50 日志）**：① 穗穗启动轴三格 0.1s 满后仅 17ms 就报
  `liberation not ready at R time, leaving without field` 裸切洛瑟菈（`if not opening:`
  挡住了 `wait_r_ready`），洛瑟菈拿不到延奏只能以 `target=3` 空手攒；② 洛瑟菈追光一发
  后 R 在冷却（`R icon lit 0~1 frames`），退格后 E 冷却里 `charge_once` 只 `sleep(0.15)`，
  原地干站到 7.2s 切走，协奏只有 0.16~0.65，`has_intro=False` 切绯雪连锁断档。
- **补丁内容**：
  1. `Suisui.hold_axis`：去掉 `if not opening:`，启动/循环轴统一在 `wait_forte3()` 后跑
     `wait_r_ready()`（上限 `R_READY_WAIT=2s`，且要求濯雨时剩余 `> R_MISTY_RESERVE=6s`）
     与 `top_up_con()`（协奏门槛 `CON_BEFORE_R=0.82`，剩余 `> LIB_CAST_RESERVE=3s` 保护）；
     `has_misty=False`（醒春潮没放出）仍跳过保底等待段，`cast_field()` 本身不受限制。
  2. `Lucilla.charge_once`：E 冷却时改打 `heavy_pulse(self.E_CD_HEAVY_TIME)`（1.4s，
     对齐内置 `HOLD_TIME`）替代 `sleep(0.15)`，**不加 `e_count`**（重击只回能量/协奏，
     不虚构追光印象计数）；`perform_combat` 在 `not self.resonance_available()` 且
     `self.liberation_available()` 时即使 `e_count < target` 也直接尝试 `perform_liberation()`，
     失败退一格继续重击充能，仍受 `CHARGE_TIME_OUT=7.2` 与 R 长 CD 早切分支约束。
- **恢复方式**：重导工坊 `Hiyuki_Lucilla_Suisui`（楽山 v1.1.1）后，在非 git 子目录的
  目标队目录（或加 `GIT_CEILING_DIRECTORIES`）执行
  `git -c core.autocrlf=false apply <仓库根>/tools/okww_patches/feiluosui_suisui_anti_stall.patch`
  与 `feiluosui_lucilla_anti_stall.patch`（带 `-c core.autocrlf=false` 可保证 LF 的
  `Lucilla.py` 不被全局 autocrlf 转成 CRLF），再把两份 `.py` 各复制覆盖对应 `.import.py`。
  注意**重导会丢本地补丁**，重导后按上述恢复。
- **回归**：`tests/suite_okww_feiluosui_no_stall_20261227.py`（exec 真实 `.py` + 虚拟时钟，
  8 组用例；旧 v1.1.1 负向对照复现 `r_cast_count=0` 裸切与 `heavy_count=0` 空站，已登记 CI）。


### 鸣潮海市兑换（残振珊瑚）随版本买满（2026-12-06）

- **导航**：主世界 ESC → 终端（图标网格）「商城」→ 左侧「海市兑换」→ 顶部「残振珊瑚」。
- **买什么（口径）**：三件 -46% 里只买两件金色限定——浮金波纹（角色活动唤取）
  + 铸潮波纹（武器活动唤取），各限购 7、单价 70（原价 128），买满共 980 残振珊瑚；
  唤声涡纹是常驻唤取道具，不买。注意「余波珊瑚」页还有同名的 8 珊瑚常规兑换，
  页签点错就会买错东西。
- **刷新节奏：随版本重置，不是自然月**（页面底部「部分商品限购次数将随新版本
  更新重置」）。故走 version_cycle 门控 `version_cycle:WUWA_VERSION_SHOP`，
  不接 `monthly_flow`——月度标记在「一个月跨一个版本」时会把新版本份额误判成
  本月已买。4.0「永明的烬焰」2026-12-22 开服；商店里那批 -46% 的下架倒计时
  （截图 14天20小时）约 12-21 中午，比开服早一天，别等到版本日才买。
- **引擎细节**：页签用内容强校验（调频仪/高级共鸣促剂/中频蚀语声核），
  **不能**用浮金波纹/铸潮波纹当判据（两个页签同名）；不配 `tab_template`（截图只有
  选中态，引擎协议要未选中态）；导航区 `y` 下限 0.30 排除左上角同名「海市兑换」标题；
  弹窗先点 MAX 再「确认」，剩余数用「限购：x/7」口径（`_REMAIN_PATTERNS` 里排在
  「本月限购」之后，「不限购」不会误命中）；`window_process_names` 禁止写通用
  `launcher.exe`（收尾按名清理会误杀别的启动器）。
- **进入阶段**：登录/加载期单按一次 ESC 是空按，用 `press_key` + `verify_texts:["商城","终端"]`
  循环等终端真的出来，再交给 monthly_exchange，否则三次 ESC 一过就判「未找到商城入口」。
- **登录页确认（2026-12-06 #685 实锤）**：点完启动器「进入游戏」后客户端进程起来了
  却可能停在登录页底部「点击连接」（本次登录态没延续/服务器要重新验证），旧流程直接
  进 ESC 循环，12 轮全空判「主世界就绪」失败（取证
  `flow_failures/20261206_184431_WUWA_VERSION_SHOP_主世界就绪.jpg`）。修法：等进程与
  ESC 循环之间插一步 `click_template`——模板 `wuwa/login_click_connect.png` **裁自该
  失败帧** (505,858)-(805,906) 按钮横幅（300x48，同帧自匹配 1.000、其余位置最高
  0.421，OCR 兜底「点击连接」conf 1.00；失败取证帧可以直接当模板源，帧是全窗口截图
  不是裁好的模板图），`optional_if_missing=true`（登录态留存时没有这个按钮，等 60s
  就跳过，正常路径零影响）+ `confirm_type=disappear`（点完按钮必须真的消失，点空
  重试两次耗尽后诚实失败落取证，绝不假装进了游戏）。
- **窗口锚点必须切到游戏本体（2026-12-07 三连败实锤）**：「游戏启动确认」这步必须
  `switch_window_to_process: true`。启动器点完「进入游戏」会把画面让给全屏客户端，
  启动器窗口（1308x784 @306,124）留在原地；锚若还停在启动器上，`WindowFromPoint`
  网格采样会 100% 命中游戏窗口（日志报「被遮挡约 100%」），退到窗口级 WGC 抓启动器
  又只有全黑帧 → OCR 防护按铁律拒绝识别 → 「登录页确认」白等 60s 被 optional 跳过、
  后续 ESC×12 全盲（09:45 / 12:02 / 12:07 三连败，12-08 又四连败
  09:10 / 12:14 / 12:20 / 12:39）。
- **切锚目标必须是 `Client-Win64-Shipping.exe`，不是 `Wuthering Waves.exe`（2026-12-08
  实锤）**：`Wuthering Waves.exe` 只有 487KB，是拉起 UE 客户端的启动壳、从不持有窗口；
  真正承载游戏窗口的是 `Client\Binaries\Win64\Client-Win64-Shipping.exe`（166MB）。
  12-07 的修法把切锚进程名写成了启动壳，日志每次都是「目标进程已出现，但未找到可见
  窗口」，锚一直留在启动器上——四连败取证图全是 1308x784 的启动器裁切（画面内容是
  盖在上面的游戏登录页）。配套：`switch_window_timeout_sec: 180` 放宽切锚窗口等待
  （旧硬上限 45s 对首次启动不够）；第 5/6 步再配
  `switch_window_to_process_on_appear: Client-Win64-Shipping.exe` 做兜底，窗口晚出现
  也能在步骤循环里接管。**WuwaLauncher 只到「进入游戏」为止，那里保持 false 是对的，
  别照抄过来**。切锚后每轮 `_refresh_flow_window` 还会按标题+面积纠偏到游戏主窗口，
  不用额外定坐标。
- 回归 `tests/suite_wuwa_version_shop_20261206.py`（含「游戏启动确认必须切锚」断言）。**未实机验证**：坐标与模板按
  2026-12-06 截图定标，首跑看商店证据图/日志校准。

## 历史复盘

（本篇暂无历史复盘，以上为全部现行口径。）

> AI生成
