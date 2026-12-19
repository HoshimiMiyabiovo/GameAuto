# 稳定性、OCR、长等待与失败诊断

> 由 AGENTS.md 拆分；改动相关代码前先读本篇。

### 蓝屏复盘结论 + 任务鲁棒性三层防护 (重要, 2026-10-15)

**蓝屏 dump 时间基准铁律（2026-10-15 用两次误判换来）**：
- **日志内容时间戳 = GetLocalTime 墙钟 = 真实时间**，永远可信；cdb 的 Debug session time（崩溃时刻）与崩溃前最后一条日志相差极少（本次 09:46:45 → 09:47:49 仅 1 分钟）
- **dump 文件 mtime / BugCheck 事件时间 ≠ 崩溃时刻**：完整 dump 由下次启动的 crashdmp.sys 补写，WER 事件也是开机后才记录。本次崩溃 09:47:49，但 dump mtime 16:16:28、事件 UTC 08:16:34（=本地 16:16:34）都是用户下午 16:16 开机后产生的
- 判断真实崩溃/重启时间用 `psutil.boot_time()`（LastBootUpTime）；别用 dump mtime 推崩溃时刻，别把"日志停在 X"当成"任务卡了很久"——先算 X 与崩溃时刻的距离
- wevtutil `/f:xml` 的 TimeCreated 带 Z 是 UTC；Kernel-Power 41/EventLog 6008/Kernel-Boot 簇是崩溃重启序列

**任务鲁棒性三层防护（任务线程卡死不再无声无息）**：
1. **日志队列化**（`automation_controller._init_logger`）：GameAutomation logger 只挂 QueueHandler，写盘/UI 转发由 QueueListener 消费线程执行。盘 IO 卡住只卡消费线程，业务线程 `logger.*` 永不阻塞（冒烟：10 条日志入队 0.3ms vs 同步写 20s）
2. **watcher 读超时**（`services.utils.read_file_with_timeout`）：四套日志监控（script_error_log_monitor / ok_ww_log_monitor / bettergi_log_monitor / whimbox_log_monitor）的 open/read 全部带超时（默认 10s，配置键 `read_timeout`），超时放弃本轮、offset 不退，下轮重试；读线程 daemon 化，挂起不拖累进程退出。2026-11-09 审计发现 bettergi/whimbox 两套漏接（裸 read 在坏盘 IO 时钉死监控线程——原神 fail-closed 必败、暖暖完成回调丢失），已补齐。**新增第五套监控时必须同样接 `read_file_with_timeout`**
3. **任务线程心跳看门狗**（`services/task_heartbeat_watchdog.py`）：`_monitor_game` 循环每轮 `beat()`，超过 `task_heartbeat_timeout_sec`（默认 600s，远大于 CHECK_INTERVAL=10s）无心跳 → dump 全线程栈到 watchdog.log + 置**任务级** `watchdog_aborted_task` + 杀进程树。与 hang_watchdog（只盯主线程）互补——**主线程 QTimer 照常心跳时任务线程卡死的场景以前完全无感**
- 已验证：入队不阻塞 / 读超时返回 / 看门狗触发+栈落盘 / 持续 beat 不误触发，全部 PASS
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 看门狗止损只管当前任务，不许连坐整批 (2026-11-16 实跑事故)

- **口径**：`stop_current_task` = 用户主动停止/FailSafe，才是整批语义；看门狗改置 `AutomationController.watchdog_aborted_task`，控制器内部所有等待/停止检查统一走 `_task_abort_requested()`（用户停止 OR 看门狗），白荆 `baijing_flow._stop_and_beat` 同样透传。
- **收口**：`_run_single_task` 在单任务结果回来后调 `_settle_watchdog_abort`：清掉任务级标志、强制本任务 `failed`、把 execute_task 可能因任务级中止返回的"用户终止/快捷键"改成"看门狗止损"，使 `stopped=False`。这样后续任务照跑、失败项进入统一重试；用户同时点停止时 `stop_current_task` 保留，整批仍停。
- 新批次入口会同时清两个标志，避免上批异常退出遗留。回归 `tests/suite_watchdog_task_scope_20261116.py`（5 组行为测试，含真 `_run_single_task` 路径）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 启动调用必须能被超时打断，不许把整批钉死 (2026-11-26 实跑事故)

- **口径**：① `.bat/.cmd` 一律 `cmd /c` + `subprocess.Popen`（列表参数、
  `CREATE_NEW_CONSOLE`），不再经 shell 关联；`.py` 走当前解释器；`.exe` 直连
  CreateProcess；只有 `.lnk`/网址才回退 ShellExecuteW。② 所有启动调用统一进
  `_call_with_timeout`（`LAUNCH_CALL_TIMEOUT_SEC`，默认 60s），超时按本任务启动
  失败收口、**批次继续跑后面的游戏**；卡住的旁路线程留 daemon，迟到的返回值只记日志。
- **不许**在任务线程上直接调 ShellExecuteW / CreateProcess 而不设超时——这类 Win32
  调用被系统弹窗挂住时既不抛异常也不返回，Python 侧没有别的办法收口。
- special 启动器（`_launch_special`）走同一套，`hidden=True` 保持「不起控制台」的旧观感。
- 回归 `tests/suite_launch_timeout_20261126.py`（6 组：分派 / 有界调用 / 超时收口 /
  cmd 参数 / shell 回退 / special）；`suite_motw_clear_20261116` 的 exe 分支断言改成行为口径。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### BetterGI 卡主界面停滞检测与提前强杀（2026-12-03 #629，重要）

- **事故形态**：BetterGI 打出「当前不在游戏主界面，等待进入主界面后执行任务」后
  **89 分钟零日志**空转，一条龙 5 个任务一个没跑，直到 90 分钟监控超时才被杀；
  当天日志仅 9KB（正常日 400KB+）——日志体积是快速判据。
- **定案**：该形态几乎不可能自动恢复，检测到直接强杀脚本和游戏重试
  （判 failed 后批次统一重试免费命中，无需新增重试代码）。
- **判定口径（两条组合，缺一不可）**：特征行置位 ∧ 日志停滞超
  `stall_threshold_sec`（genshin 配置默认 300s）。单看特征行会误杀正常等待
  （正常流程等 30 秒即自动回主界面开跑，12-02 实证）；单看日志无增长会踩
  "脚本不一定持续输出"的历史坑（`ok_ww` 的 `stall_without_update` 已被移除）。
  任意新行（含 `[ERR]`）都刷新停滞基准——进程还在写日志就不杀。
- **接线**：`BetterGILogMonitor.poll_stall()` 由 `_monitor_game` 主循环仿
  error_watchers 模式轮询（monitor 由 `_run_single_task` 经
  `controller.active_bettergi_monitor` 挂载、两处 finally 清理）；命中走既有
  `_kill_related_processes`（先游戏后脚本顺序免费获得），返回新
  `end_reason="bettergi_stall"`（状态文案「BetterGI 卡等待主界面（提前强杀）」）。
- **误杀安全网**：即使真跑完了（委托+派遣确认完成），
  `_apply_bettergi_verdict` 的一票否决会改判成功，提前强杀不改完成结论。
- **进展行解除武装**：`任务启动！` / `一条龙任务执行` 置回 false——若这两行
  未被匹配（BetterGI 改版日志措辞），靠安全网兜底但会多杀一次，出现该情况
  先查 `_process_line` 的行匹配是否过期。
- **强杀前截图取证（2026-12-03 晚补齐）**：`_monitor_game` 的三个强杀出口
  （`timeout` / `script_error` / `bettergi_stall`）在 `_kill_related_processes`
  **之前**调 `_capture_monitor_evidence` 落一张全屏截图（`record_failure`
  `save_image=True`、step=end_reason、extra.kind=monitor_evidence）。#629 事后
  「截图=无」的根因是 `_run_single_task` 的失败取证 save_image=False 且调用时机
  在游戏进程已死之后——画面永久丢失；截图必须放在杀进程前，hwnd=None 走全屏
  （按窗口 rect 抓有「窗口取不到区域 → 跳过截图」的洞，游戏窗口不可见时取证
  就没了；监控场景游戏基本在前台，全屏一定看得到）。helper 永不抛异常，
  record_failure 炸掉不影响强杀主流程。
- **遗留**：画面卡点根因（登录页/公告/更新弹窗）仍未定位——下次再遇直接看
  `data/artifacts/flow_failures/` 的 `*_timeout` / `*_bettergi_stall` 截图定位。
  回归 `tests/suite_bettergi_stall_kill_20261203.py`（42 项含真实事故日志回放
  与取证 helper 行为级测试）。

### 脚本报错日志监控（ok- 系 pyappify 脚本）(重要)

- **pyappify 壳脚本有两套日志目录，监控必须指对**：
  - 外壳日志：`<app>/logs/app.*`（只有启动阶段内容，**python 子进程报错不在这里**）
  - python 子进程日志：`<app>/data/apps/<name>/working/logs/ok-script.log`（**常驻主日志，无日期后缀**，报错都在这里）
- watcher 生效需**三个条件同时满足**（2026-10-15 终末地实例全部缺失，导致脚本 09:32 异常后空转 7 小时到蓝屏）：
  1. `_discovery.monitors.<name>` 或顶层 `<name>` 段有 `abort_on_error: true`（`build_script_error_watchers` 只构建有该键的 watcher）
  2. `log_dir` 指向 `working/logs`，`file_pattern` 为 `ok-script*.log`
  3. `require_date_token: false`——`_matching_files` 默认要求文件名含当天日期，`ok-script.log` 无日期后缀会被排除。误判防护靠 watcher 构建时的 `_initialize_offsets` 记录当前偏移，只读启动后新增行
- `error_keywords` 与旧配置字段 `error_markers` 等价（build 已兼容两个名字），别再造第三种命名
- ok-ef 的 `ensure_main(time_out=600)` 超时会抛 `Please start in game world and in team!`，关键字必须包含它
- ok-ap 的致命标记认 `任务失败标记 |`、`以下任务未完成或失败`、`exception stopped`、
  `DailyTask_Exception`、`Failed to ensure main.`；日报另读
  `%TEMP%/ok-ap/一键日常/一键日常_*.txt`，只有「完成」且无失败项才算成功。

### ok 系日志监控三条口径：轮转误读 / 异常归属 / 停滞收口（2026-12-03 #634）

- **① 轮转出的新文件必须从尾部起读**。pyappify 壳的 `app.*` 日志跨日轮转：
  11:18 启动瞬间仍在写 `app.2026-12-02`，随后写出 `app.2026-12-03` 继续追加。
  旧代码把「启动后新出现的路径」当普通新文件 `previous_offset=0` 从偏移 0 读，
  整段历史错误被当成本次运行的新报错——监控一开始就置位 error，
  `last_activity_at` 又被历史行反复刷新，**真正的停滞判定失去基准**。
  `_read_once` 现在对「不在启动快照里的路径」只记当前 size 就跳过
  （`file_key not in self._offsets`）；已在快照里的文件保持原偏移续读，
  文件被截断（size 变小）仍回 0 重读。**别把这段"新文件跳过"当成漏读**：
  启动后真发生轮转时，转出的旧文件内容本来就属于上一轮运行。
- **② 异常归属：诊断给最新一条，首条只供追溯**。`first_error_line` 在整个生命周期
  只记第一条且永不重置，于是 #634 的失败记录写的是 22 分钟前早已自愈的
  「Home Daily: Unknown page」（甚至来自轮转前的往日日志），真实死因
  「Commission Daily: Loop time out」被完全掩盖。现在 `_mark_error` 同时维护
  `last_error_line/last_error_file/last_error_at`，`_describe_last_error()` 在
  首末不同时输出「最新异常：…（首条：…）」。**停滞裁决看的是最后一条异常**，
  因为卡死前那条才是现场。
- **③ 报错后停滞就是要收口，不许因「游戏在运行」跳过**。旧 `_handle_restart_requested`
  把「游戏进程在运行」当跳过条件直接 return——而「报错后停滞」的前提恰恰是
  脚本和游戏**都还活着**，这个守卫等于让回调永远只打一行日志（#634：11:37
  判定停滞到 11:40 才被另一条通路收掉，白等 3 分钟）。新口径：脚本引擎还活着 →
  脚本+游戏一起清（重试要干净起点）；脚本引擎已退出 → 说明任务已结束，只清脚本
  残留、**保留游戏**（可能是我方/别的任务在用）；`completed_event` 已置位 → 直接跳过。
- **回归**：`tests/suite_ok_monitor_rotation_restart_20261203.py`（9 组 22 项：
  轮转新文件从尾部起读 / 快照内文件续读 / 截断回 0 / 首末异常口径 / 停滞收口三态 /
  12-03 真实事故形态回放），已登记 `tests/ci_suites.txt`。
  `suite_script_monitor_20261104` / `suite_bettergi_stall_kill_20261203` /
  `suite_config_lock_robustness_20261109` / `suite_watchdog_task_scope_20261116` 无回归。
- **未解决**：委托战斗打不过、卡失败页反复重开是 **ok-ap 上游**问题
  （`data/apps/ok-ap/working/src/tasks/onetime/commission_daily_task.py` 的
  `run()` 在 `_fight_commission` 失败后没有上限地重试）。该目录被脚本自动更新
  覆盖，不在本仓打补丁；本次只保证「卡住之后 3 分钟内止损并重试」。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 断线恢复策略：取证 OCR 判定 + 等网络恢复再重试（2026-12-05 #662 终末地）

- **判定靠取证截图 OCR，不靠猜**：查 flow_failures 里本次任务时间窗
  （`now - duration - 300s`）内最新的 `step='script_error'` 记录，OCR 取证图
  （优先 `extra.raw_image` 干净原图，避免标注图例区文字污染）匹配关键词
  （重连失败/重新连接/网络异常/无法连接…）。OCR 走 `announcement_ocr` 的
  RapidOCR CPU 单例，不与实时 CUDA 引擎抢资源。**误判代价只是一次网络探测**
  （通了立即重试），漏判代价是照旧盲等重试再挂——词表宁可选召回高的。
- **等待有上限、可打断**：TCP 探测 baidu/qq 任一通即恢复（默认 15s 周期、
  10 分钟上限）；用户停止请求随时打断。到上限未恢复 → 跳过该项并写报告行
  「断线类失败且网络未恢复，本轮不再重试」，不把批次拖到天荒地老。
- **fail-open 铁律**：无取证 / OCR 引擎不可用 / 关键词未命中 / 任何内部异常 →
  一律返回 None 走既有 8 秒重试口径，恢复策略是失败链路的附属品，绝不搞崩批次。
- **回归**：`tests/suite_network_recovery_20261205.py`（33 项：关键词判定 /
  tmp 库取证检索与 raw_image 优先 / 假时钟网络等待 / 编排层四态 / 批次接线锚点 /
  合成图真实 OCR 端到端 + 真机取证图实判），已登记 `tests/ci_suites.txt`。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 脚本引擎早退要快速失败，别等满 launch 预算 (2026-11-29 ok-ap 空等 600s)
- **事故**：11-29 15:53 批次 #550 蓝色星原「启动超时」。真因不是游戏起不来，而是
  **脚本自己在 import 阶段就退**：ok-ap v0.5.0 的 `ok/util/logger.py:config_logger`
  另起一个默认 `add_help=True` 的 argparse 去 `parse_known_args(sys.argv)`，
  启动参数里的 `-h` 被它当成 `--help` 抢先消费 → 打印 usage 后 `SystemExit(0)`。
  包装器 `ok-ap.exe` 照旧存活、`pythonw` 引擎已死，GameAuto 只能干等
  `timeouts.launch=600s` 才记「启动超时」——真因被超时文案彻底掩盖。
- **判据**：`cleanup_cmd_patterns` 记的正是「包装器退出后按名杀不到的真实引擎
  子进程」（ok 系为 `pythonw.exe` + 任务特征串），即脚本是否真活着的依据。
  `_wait_for_game_process_snapshot` 现在按它做存活判定：引擎连续
  `SCRIPT_ENGINE_MISSING_GRACE_SEC`（90s）不在即判脚本早退，返回
  `script_exited` 快速失败（状态文案「脚本提前退出」），不再等满预算。
- **口径（2026-12-12 按代码校准）**：判的是「等游戏进程期间引擎**连续**不在
  满宽限」，不区分「自始至终没出现」和「起来后又消失」——每轮看到引擎活着
  就把计时清零，连续缺席满宽限即走早退分支。引擎起来后崩溃/早退同样判
  `script_exited`：引擎死了就不可能再拉起游戏，早收口是对的。游戏进程一出现
  循环立即返回，此后引擎消失不归这里管。没声明 `cleanup_cmd_patterns`
  的应用不做此判定（`_script_engine_patterns` 返回空列表）。
  **排查别被措辞带偏**：错误行与函数 docstring 写的是「脚本引擎进程始终未
  出现」，在「起来后又消失」的场景下不准——先看脚本自己的日志，确认引擎
  是没起来还是起来后死了（2026-12-12 终末地 #771：ok-ef 引擎起来约 35 秒后
  崩溃，等满宽限按此分支收口，记「脚本提前退出」）。
- **参数坑**：`ok-script` 两个 argparse 对 `-h` 语义打架（`process.py` 用
  `add_help=False` + `-h/--headless`，`logger.py` 用默认 parser），
  谁先跑到 argv 上不可依赖，**只能用 `--headless` 长选项**（详见
  [04-game-flows](04-game-flows.md) 蓝色星原条）。

### OCR 防护两条铁律 (重要, 2026-10-17)

**背景事故**：2026-10-17 09:59-10:03 XM 流程整体失败。窗口不可用 → OCR 安静回退全屏 → 记事本里开着的 `auto_runner.log` 被拍进截图 → OCR 把日志文字当成「进入脱机」假命中（0.87）→ 点到记事本上 → 确认失败 → 步骤重试到耗尽。即注释里的"自己干扰自己"。

- **铁律 1：窗口不可用不许回退全屏**。`runtime/ocr_click_tester.py` 的 `ocr_window_content(logger, hwnd, region)`：传了 hwnd 但 `_ensure_window_region` 返回 None（最小化/已关闭）→ 先 `_restore_window_if_minimized()` 尝试 SW_RESTORE 还原；仍失败 → 打 ERROR（30s 节流）+ **返回 `[]`**。上层按"未匹配"重试，`run_flow` 的 `_refresh_flow_window` 会重新枚举窗口——比全屏瞎认正确。区域优先级不变：显式 `region` > hwnd 窗口区域 > 全屏（仅 hwnd=None 且 region=None 时才真全屏）。
- **铁律 2：日志污染硬拦截，不只告警**。`_check_log_contamination(logger, results) -> List[Dict]` 现在**返回剔除后的结果**：命中 `_LOG_SIGNATURE_PATTERNS` 的 OCR 条目一律剔除、禁止参与匹配。阈值策略：≥2 条才节流告警（防噪音）；**任何 1 条命中即剔除**（防漏网）。目标文字都是界面标签（进入脱机/登录/开始），不含日志特征模式，剔除不会误杀目标。
- 回归测试：`artifacts/test_ocr_guard_20261017.py`（7 个用例：干净零误剔 / 污染剔除 / 单条也剔 / 死窗口不抓屏 / 还原成功后继续 / 显式 region 优先）。改这块代码后必须跑。
- 模板匹配路径 `_locate_template_in_window` 本来就是 `rect=None → return None`，没有全屏洞，别改出洞来。

### OCR 引擎：onnxocr v6 单档（2026-11-07 晚定稿）

- **单档架构**（`runtime/ocr_click_tester.py`）：唯一引擎 `_get_onnxocr_engine()` = onnxocr PP-OCRv6（CUDA）。RapidOCR（v3 mobile）与 v4 server / v5 onnxocr 已于 2026-11-07 全部删除——基准实测 v3 全窗漏检、v4 慢（窗口 1019ms）、v5 det box_thresh=0.6 漏检；v6 全窗命中且最快（窗口 239ms / panel 15ms，相似度 1.00）。Tesseract 仅作可选兜底。
- **免检测单行识别（2026-12-17）**：`ocr_recognize_region(logger, region)` →
  `OnnxOcrEngine.recognize` 用 `det=False` 只走识别头，用于检测头丢首字/并框的
  场景（逆水寒回赞按钮首字被顶部装饰压住，全窗只剩 `赞167.6万|详情`；把按钮
  左段按一行裁出来直接识别，两帧都稳定读回 `已赞`）。只用于「复核一行文字」，
  不替代整窗 OCR；截图/识别失败返回 None，调用方按读不出处理。
- **步骤 opt-in**：`"ocr_precision": true` 步骤走高精度链（`_locate_with_ocr_fallback` → `ocr_find_any_text` 透传 `engine=`）；失败取证同步骤也用高精度引擎。引擎不可用时 `_get_onnxocr_engine` 返回 None，上层按未匹配重试。
- **CUDA 依赖**：onnxruntime-gpu + NVIDIA 运行库 pip 轮子（cublas/cudnn9/cufft/curand/cusolver/cusparse/cuda-runtime/nvjitlink，共约 2.5GB DLL）。`_ensure_nvidia_cuda_dlls(force=True)` 把 site-packages/nvidia/*/bin 加进 DLL 搜索路径 + PATH（必须在 session 创建前；CUDA EP 缺 DLL 会**静默回退 CPU**）。全局 env 门控 `GAMEAUTO_OCR_CUDA=1`。
- **显存错峰**：v6 走 CUDA EP 单进程常驻 ~730MB（nvidia-smi 实测）。GUI 常驻但 OCR 只在批次任务时用，`run_task_batch` 收尾调 `_release_onnxocr_engine()` 卸载引擎（断引用 + gc），与 ok-ww（鸣潮）/ok-ef 等独立 GPU 进程错峰；下次批次首次 OCR 自动重建（冷启动 ~450ms）。实测释放回落 ~81%、残留 ~137MB（onnxruntime CUDA 显存池固有，Python 侧无法完全消除，要 100% 归还需子进程隔离）。
- **基准**（`tools/bench_ocr_engines.py`，RTX 5070，XM 窗口 901×610，预热后 best of 3）：v6 窗口 239ms 命中（整行 1.00）、panel 15ms。结果 `data/artifacts/ocr_bench_20261107.json`。
- 回归：`tests/suite_onnxocr_precision_20261107.py`（vendored 无 one_dragon 残留 / v6 命中与格式 / CUDA EP / 工厂单档 / runner 接线）；`suite_step_ocr_region_20261107.py` 锁 v6 端到端命中与区域换算。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### OCR 空格拆字：子串匹配前先去空白归一化（2026-11-08 XM 实锤）

- **事实**：onnxocr v6 会把部分英文标签**稳定**拆开——"Unity" 两天三次取证都是
  "Uni ty"（11-07 10:37 conf 0.78、11-08 08:17 conf 0.96），不是偶发抖动；同帧其余
  标签（Flash/精灵因子/巅峰圣战…）全部正常。中文标签未见此现象。
- **规则**：拿 OCR 文本做**子串包含类**匹配（标签页/目标词/锚点/去重键）时，两边先过
  `runtime/ocr_text.normalize_ocr_text`（2026-12-15 起全项目唯一实现：去全部空白/全角空格、
  去间隔点 `·•・` 与省略号 `…`、strip 首尾装饰符 `·•●○>›»→✓×` 与句点 `.．`、转小写；
  保留数字中间的小数点）再比。各模块的 `_norm_text` / `_norm` / `_normalize_text` 只是它的
  别名或转发（保留模块级名字供套件打桩），**不要再写新的归一化函数**。原始子串匹配会在
  稳定拆字上永远落空。
  `_rank_ocr_candidates` 的分级匹配有漏字反向兜底不受影响；这里是手写子串的地方，
  别照抄原始 `in`。
- **领取等待**：`_wait_for` / 分相预算闭包同型代码在五个羊毛领取模块里收成
  `runtime/ocr_poll.py`（`wait_for_ocr` 每轮先心跳再查 stop_check 再 OCR；`claim_budget`
  返回 `(deadline, budgeted, stopped)`）。各模块保留 `_wait_for` 薄包装并传 `ocr=_ocr`，
  模块级 `patch.object(模块, "_ocr")` / 改 `POLL_SEC` 的打桩点不变。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### OCR 命中即存在：禁止用绝对坐标带拦点击（2026-12-02 定口径）

- **口径**：onnxocr v6 命中目标文字就等于目标存在。位置只允许两种用途——
  ①在多个同名候选之间排序/消歧（取列内、取离锚点近的），②限定"哪一列/哪个面板"
  这类语义边界（如左侧 20% 宽排除右侧商品网格里撞词的商品名）。
  **禁止**用绝对窗口比例带把命中判成未命中，也禁止在漏识时退化成点一个写死的比例坐标。
- **要位置就给相对关系**：竖列条目用 `baijing_common._resolve_column_entry`
  （列序表 `RETAIL_SIDE_ORDER` + 本帧具名行实测行距，±1 行邻居优先）；
  弹窗按钮之类用「锚点文字 + 偏移」（商品名 → 价格数字就是名下方 0.035 窗高）。
  内容刷新导致整列位移时相对锚点自己跟着走，绝对坐标必然过期。
- **省时间**：一份 OCR 快照喂多个判定（`_scene_results` + `_pick_result`），
  别每个判定各截一次屏——这套语义定位的目的就是不掉回回放的耗时，不是给它加戏。
- **安全网不变**：页面是否切对仍由页面**独有内容**判定（有猫兑换页的「大猫兑换/橘猫尊享」），
  不是由坐标判定；定不出坐标就失败并落 `flow_failures` 取证（截图 + 当帧文字 + 列快照），
  绝不"赌一把点一下"。见 [[feedback-verify-state-no-fake-success]]。
- **危险的是盲点，不是错页**（2026-12-02 纠正）：错页会被页面特征拦住，真正的风险是
  **识别不到却照样点**。据此把全仓 69 处 `_click_ratio` 分三类处置：
  **A 有真实代价**（买/领/开打/消耗资源，14 处）→ 一律禁盲点，能锚点推算就推算，定不出就失败取证；
  **B 返回/关闭/切页**（36 处）→ 允许，但点完必须有页面特征或场景恢复表接住；
  **C 点空白推进对话/结算**（18 处）→ 保留，目标本来就是"任意空白"，点哪儿都一样。
  本轮 A 类落地的四处：有猫兑换 `max_qty`（→ `max_unsupported`）、回声 boss 声量阶梯
  （删 `ECHO_BOSS_LADDER_FALLBACK`，未识别就返回未领取）、关卡页「快速战斗」入口
  （删 `IMAGING_QUICK_BATTLE_BTN`，未识别就不点并回面板）、俱乐部商店「最大」（唯一保留：
  它在已确认的弹窗内，且点前后比对「合计」验证是否生效，没生效就 WARNING 记「按 1 件买」）。
- 回归：`tests/suite_baijing_column_entry_20261202.py`（11-26 位移帧 / 锚点推算 / 列外撞词 /
  无锚点不乱点 / 两轮自愈 / 取证带列快照 / 静态防退化：绝对坐标常量已删 / A 类盲点撤除）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 切标签复核 = 滚动整份清单找行（2026-12-02 纠正 11-29 XM #542 误诊）

- **11-29 原结论（已推翻）**：当时把「点击 Unity 后 3 轮 OCR 0 行」判成**点击被
  吞、界面仍停在 Flash 页**。12-02 复核取证：11-29~12-02 四张失败帧的清单都是
  Unity 内容（精灵王试炼/H5训练营/忍法研习社…，与 11-07 手动点 Unity 后完全
  一致），点击（pyautogui 物理点击）在 2.6.5/2.6.8 都有效。
- **真实原因**：Unity 页签的任务行分两段——**日常行在上、`限时活动` 行在清单
  底部**，初始视口只有日常行（11-07 交互记录：滚到底约 20+ 格）。旧复核要求
  「点击后立即 OCR 到任务行」→ 永远判未切换，4 天全失败；11-26~28 更早的形态
  则是 1 轮 0 行直接报「清单已同步（0 行）」假成功，同一根因。
- **新口径**：点标签 → 滚回清单顶部 → 逐格向下滚动扫描，**滚动中发现
  `row_prefix` 行才算切换成功**（复核与勾选扫描合并成一条链路）。零个任务行
  不再中途早退（日常行区段本来就没有限时活动行）；整份清单滚到底仍无任务行才
  重点标签重试，重试耗尽判失败并落 OCR 样例。「到底」判定用**列表区文本签名
  连续两轮滚动不变**——取样带 `x∈[0.18,0.45]`、`y∈[0.09,0.88]`（窗口比例），
  日志面板/状态栏/顶部标签每秒都在变，不能参与判定。
- **其它保留**：`SetForegroundWindow` 失败只告警不阻断；`pre_click_wait_sec`
  （XM 配 12s）可中断就绪等待；`tab_click_attempts` / `tab_settle_secs` 可配。
- 回归：`tests/suite_cj_script_update_20261107.py` [6][7]（滚动复核全链 / 到底
  确认 / 重试耗尽 / 失败不写基线 / 两份配置 pre_click_wait_sec=12 / 静态防退化）
  + `suite_script_checklist_tab_20261108.py`（标签定位归一化 / 取样带过滤 /
  滚动复核成功与重试 / 用户停止）。取样带已用 11-07 真实窗口帧验证：顶部帧取到
  22 行日常行、底部帧 28 行且含限时活动行，日志时间戳全部排除。

### 清单勾选 = 像素级定位复选框，不猜固定偏移（2026-12-03 XM 假失败定案）

- **新口径**：`_locate_checkbox` 在行文本附近做像素定位——已勾 = 蓝色实心
  方块（列/行分组 + 近方形 + 填充率 ≥0.55 + 贴行中心）；未勾 = 深灰描边
  空心方框（顶/底描边列对齐 + 左右竖边 ±2px 取最强列 + 内部近空）。点击就
  点检测到的方块中心；点击后复核允许 ≤3 次截屏重试吸收重绘延迟。定位不到的
  行先暂缓（可能被视口底裁切，滚进完整视口再验），**扫到列表底部仍定位不出
  就整步失败，绝不盲点行体**（文字区点击只选中行，不改变勾选）。
- 验证：两帧真实失败截图（12-02 / 12-03）全表回放——所有清单行定位中心
  全部落在复选框列（x=195/196），立绘蓝色碎片（12-02 帧 x≈166）被行中心
  约束排除；合成图回归覆盖蓝框/空心框/立绘碎片三种形态。
- 回归：`suite_script_checklist_tab_20261108.py` [10]~[13] +
  `suite_cj_script_update_20261107.py` [6][7]（`_checkbox_checked` 取色
  接口已删，全部改走 `_locate_checkbox`）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### OCR 结构化匹配：不要靠堆排除词 (2026-10-31)

- **匹配质量分层**（`runtime/ocr_click_tester.py` 的 `_rank_ocr_candidates`）：精确 > 前缀 > 子串 > OCR 漏字反向；同等级再按锚点距离、置信度、目标顺序排。`ocr_find_any_text` 默认仍是 `legacy`（旧行为，避免影响未迁移流程），步骤/流程配 `ocr_match_mode: "smart"` 才启用排序；`exact` / `prefix` / `substring` 是更严格的子集。
- **锚点与几何**：步骤字段 `ocr_anchor`（字符串 / 列表 / `{"texts": [...], "required": bool}`）+ `ocr_near`（`direction: below|above|near`、`max_distance`、`max_dx`、`min_dy`）。先找锚点，再只接受满足方向/距离的候选；锚点找不到时默认回退全量，`required=true` 则直接判未匹配。`ocr_near` 没有 `ocr_anchor` 会被忽略并只告警一次。MiniMax 用「连续签到」锚点 + `direction=below, max_distance=500`，按钮在文案下方，宣传语与锚点同点被方向过滤。
- **歧义**：同等级、同分数附近且相距 >40px 的多个候选会打 `⚠️ 候选歧义` 告警并保存标注图；默认仍按分数选，`ocr_ambiguous: "fail"` 可改成宁可不点。**禁止**用"多候选就随机/瞎点"兜底。
- **候选标注图**：`ocr_debug_snapshot: true`（步骤级）或 `GAMEAUTO_OCR_DEBUG=1`（全局）时，把当帧所有 OCR 框、状态（chosen/anchor/excluded/near_rejected/...）、tier、距离、分数画到 `data/artifacts/ocr_debug/ocr_match_<tag>_<时间>.jpg`；同一 tag 5 秒内最多一张，歧义时强制保存。未命中也会存图，先看图再改配置。
- **`_ocr_scan` 数据缝**：单次 OCR 返回 `(结果, 实际截图, 区域)`，`box` 是截图局部坐标、`center` 已换算屏幕绝对坐标；`ocr_window_content` 仍是只返回结果的薄包装，旧调用方不受影响。测试要 mock 扫描时 patch **`_ocr_scan`**，只 patch `ocr_window_content` 拦不住 `ocr_find_any_text`。
- **已迁移**：`flow_configs(.example).json` 的 MINIMAX / WORKBUDDY 流程级 `ocr_match_mode: "smart"`；MiniMax 步骤4 锚点几何 + 标注图，WorkBuddy 步骤2/6/7（导航与「今日已领取」验证）开标注图。其他流程保持 legacy，验证稳定后再逐步迁移。
- **范围限制**：anchor/near 只作用于步骤的首次匹配（click_template / wait_template）；`confirm_type=disappear/text_change` 仍走旧的全量确认逻辑，目前迁移的两个流程都用 `confirm_type=none`，不冲突。
- 回归：`tests/suite_ocr_structured_match_20261031.py`（legacy 撞词复现 / smart 前缀优先 / 锚点方向距离 / required / exact/prefix/substring/reverse / 排除词 / 歧义与 fail / 标注图与节流 / runner 透传 / 两份配置迁移）；旧 `tests/suite_minimax_ocr_exclude_20261031.py` 已改为 patch `_ocr_scan`。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 流程窗口选择：置顶小窗劫持 (2026-11-17)

- **修法**：统一 `_flow_window_sort_key` = `(标题关键词, 面积, 前台, 当前句柄)`；并在**关键词过滤之前**先过 `_filter_flow_window_candidates` 尺寸门槛（`MIN_FLOW_WINDOW_WIDTH/HEIGHT` = 200×120，小于阈值视为宠物/气泡/工具窗；全是小窗时原样回退，迷你模式应用不会没窗口可用）。**顺序关键**：反过来先按关键词过滤的话，「标题含关键词的宠物窗」会把不含关键词的真正主窗挤出候选，门槛白设。
- **排查手法**：`flow_failures.window_title` + 失败日志里的 `region=(left, top, width, height)` 能直接看出选中的是不是主窗口——客户端主窗口至少几百像素，出现个两位数宽高必是宠物/气泡/工具窗。
- 回归：`tests/suite_flow_window_pick_20261117.py`（尺寸门槛纯函数 / 事故复现 / 先尺寸后关键词 / 双大窗取面积 / 只有小窗回退 / 关键词优先 / 句柄稳定性 / `_find_window_by_filters` 同源）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 托盘隐藏主窗 + 极小辅助壳窗（2026-12-08 灵犀实锤）

- **修法**：
  1. `_find_window_by_pid` 改为按 `(够尺寸, 面积)` 取主窗；
  2. 标题不命中关键词的候选加尺寸门槛（`_find_window_by_filters` 与
     `_wait_window_for_flow` 各一处）。**边界**：标题**命中**的小窗仍走「全是小窗」
     回退（迷你模式应用要用）；标题不命中但够尺寸的大窗仍按旧口径接管
     （WorkBuddy 这类改名双进程要靠它）。
  3. `reuse_existing_window` 流程补「隐藏主窗可唤回」：`_find_hidden_main_window`
     在进程内找标题命中、够尺寸、当前隐藏的顶层窗，`_reveal_hidden_window` 用
     `ShowWindow(SW_RESTORE)` + `SetForegroundWindow` 唤回后直接复用。**不要**指望
     「重拉 exe 唤出」：单实例应用收到启动请求只会激活已有实例再退出，窗口仍隐藏。
- **排查手法**：取证图字节数（<1KB）和尺寸就能一眼定性；再按 `flow_failures.hwnd`
  枚举该 PID 的全部顶层窗（含 hidden）看有没有标题命中的大窗。
- 回归：`tests/suite_lingxi_tray_shell_window_20261208.py`（5 组：主窗优先 / 小壳窗拒收 /
  `<wait_window_for_flow>` 不盲接管 / 隐藏主窗识别 / 唤回成功与诚实失败）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 同 PID 模态弹窗不得算遮挡（2026-11-18 #431）
- **口径**：遮挡防护的目标是拦截**其他进程**窗口的文字污染；目标应用自己的模态/提醒窗属于同一应用内容，必须放行。`_window_obscured_ratio` 对 `WindowFromPoint` 命中窗口与目标窗口 PID 相同的情况不计覆盖（`_foreground_click_block_reason` 早在 11-17 已同口径放行同 PID 点击）。
- **配置侧**：标题「启动器版本更新」同样含「更新」，`legacy` 子串匹配会先点标题。步骤配 `ocr_match_mode: "exact"` 只匹配正文按钮；WuwaLauncher 步骤1 已接线。
- 回归：`tests/suite_wuwa_launcher_update_modal_20261118.py`（同 PID/跨进程遮挡比例、exact 避开标题、两份 flow_configs 接线）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 应用自己弹的活动遮罩：流程级 overlay_guard 兜底（2026-11-26 WorkBuddy 实锤）

- **为什么步骤级 dismiss_texts 不够**：那套机制要求「弹窗上有字可点」（「今日到账」/「点击屏幕继续」）；
  这种活动遮罩的关闭键是纯 ✕ 图标，OCR 读不到，只能靠按键或模板。
- **口径**：run_flow 每个步骤开始前，若流程配了 **overlay_guard**（流程级，步骤级可覆盖），
  先做一次窗口 OCR，按「归一化后包含」数命中条数；达到 require 条就依次执行 actions
  （key 扫描码按键 / template 点关闭钮 / click_frac 比例点），每执行一条 settle_sec
  后重扫，特征消失即判「遮罩已关」并**继续当前步骤**；全部动作无效则只告警、按既有
  「未匹配 → 重试」路径走，绝不静默改流程状态。不配 overlay_guard 的流程零开销（一次 OCR 都不做）。
- **预算**：max_dismiss 只在**真的识别到遮罩**时才计一次（不是每步都计），否则 7 个步骤各扫一次
  就把预算耗光、真弹遮罩时反而不兜底；关不掉的遮罩最多拖两次，避免每步都白等 settle_sec。
- **✕ 模板怎么来的、为什么只用 1.0 尺度**：assets/templates/hy4-成长计划关闭.png 是从事故截图
  实锤帧裁的 40×40（弹窗右上角 ✕ 圆形钮，中心 (1395,232)@1920×1035）。同帧自匹配 1.0，但
  **0.8/1.25 尺度会以 0.79~0.81 分数命中别处**（(1548,498)），所以配置里把该动作锁成
  scales:[1.0] / confidences:[0.9]——多尺度搜索对这个低对比小圆钮是纯风险。
- **ESC 尚未实机验证**：11-26 晚想复现时 WorkBuddy 拉不起来（桌面正在跑游戏/其他应用），
  ESC 作为第一动作是先验最可能有效的通用手段，✕ 模板是有实锤位置的兜底。**首次实跑要看日志**
  [WORKBUDDY] 遮罩兜底：… / 全屏遮罩已关闭（剩余特征 …）；若 ESC 既没关掉也没副作用，
  日志会接着打 遮罩兜底：点击 hy4-成长计划关闭.png @ (x,y) -> True，两种都失败才告警
  遮罩关闭失败。届时补新的关闭手段只需往 overlay_guard.actions 里加，不用改执行器。
- **顺带堵住「闭眼点模板」（同批问题3）**：步骤4 的 hy4-立即领取.png 是 58×30 的黑色小按钮，
  以前只要模板相似就在 (229,958) 点下去，没有页面上下文校验。新增步骤字段
  **template_require_texts**：模板命中后必须再用 OCR 看到指定页面特征（WorkBuddy 配
  「Buddy加油站 / 每日可领 / 今日已领取」），看不到就丢弃本次命中、改走 OCR 判定
  （OCR 侧另有 ocr_anchor: {texts:[...], required:true} 同口径拦截）。步骤3/4 同时开
  ocr_debug_snapshot，下次再出问题先看标注图再改配置。
- **页面级特征校验拦不住「同页隔壁卡片」**：`template_require_texts` 只回答「这页
  有没有这个词」，控件密集/配色雷同的页面（绝区零手机菜单粉色双卡）页面对、点错
  照样放行。需要几何上下文时配 **`template_require_near`**（特征命中点距模板命中点
  的容差，按窗口高度比例，1080p 下 0.16≈173px）：超容差即丢弃模板、改走 OCR；
  不配就保持页面级语义（WorkBuddy 的特征是页标题，本来就离按钮很远）。
  实锤与数值见 04-game-flows「后勤商店入口误点兜底」，回归
  `tests/suite_zzz_shop_entry_gate_20261202.py`。
- **回归**：tests/suite_wool_overlay_guard_20261126.py（实锤帧 22 条 OCR 命中 3 条特征 / 聊天页
  「做任务赢积分好礼」不误报 / 动作顺序与预算 / settle 被停止 / 模板门控四态 / 双份配置接线）。
- 配置位置：flow_configs(.example).json → WORKBUDDY.overlay_guard（texts / require /
  actions / settle_sec / max_dismiss）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 流程结束关闭进程 (重要)

- `runtime/foreground_flow_runner.py` 的 `close_flow_processes(logger, flow_key, pid, process_names)` 是统一收口：先按 PID 杀**整棵进程树**（`ProcessSupervisor.safe_kill_process`），再按 `window_process_names` **按名兜底**清残留。
  - Electron 类应用（TRAE SOLO / MiniMax Code / WorkBuddy）由启动器拉起子进程，只 `terminate()` 启动 PID 会留下真实窗口进程 —— 必须按名兜底。
  - **自身保护**：`_protected_pids()` = 当前进程 + 全部祖先 PID，绝不在清理时自杀（WORKBUDDY 流程与 GUI 宿主同名，靠这个保护）。
- `run_flow` 用 `try/finally` 保证收尾：`close_process_on_finish=true` 时成功/失败都关；`close_process_on_fail=false` 可只在失败时保留进程便于排查。
- **例外**：`stop_after_step` 提前返回（XM 后台流程跑到"运行中确认"）**不会**关闭进程 —— 挂机类流程要继续跑。
- 薅羊毛集合（`background_template_runner.run_wool_background`）对每个子流程额外兜底关闭，默认关闭、`close_process_on_finish=false` 才保留，日志尾缀 `（已关闭程序）` / `（程序保留）`。集合清单以代码为准：`WOOL_FLOW_KEYS = MINIMAX / WORKBUDDY / TRAE / QODER / TELEAGENT / CODEARTS / ASTUDIO / DUMATE / RACCOON / DOUBAOWORK`（10 来源，2026-12-02 对齐；本行写于 4 来源时代，后续新增见 07 分篇各节）。**注意这是按进程名批量清理**——目标应用可能正承载本程序（例如商汤小浣熊、豆包工作这两条流程的宿主就是它自己，后者还是本 Agent 的直接父进程），这类流程必须 `close_process_on_finish/fail=false` + 内建动作按 pid 精确关闭，见 07 分篇「商汤小浣熊 每日打开」「DoubaoWork 每日打开 5 秒」。
- **假成功事故（2026-10-21 WorkBuddy，复盘定案）**：`optional_if_missing: true` 的步骤找不到元素时**直接跳过并报成功**——WorkBuddy 流程 11 秒没等到「立即领取」按钮（单实例应用，用户旧会话的加油站弹窗早已自动消失）→ 跳过 → 报 ✅ 实际没领。**规则：optional 的点击/等待步后面必须跟一个非 optional 的验证步**（确认达成态，如 MINIMAX 的「今日已签到」二步结构），否则弹窗不在时无法区分"已领取"和"没领到"。
- **用户正在用的软件：默认不关，但尊重显式勾选**：WorkBuddy 是日常聊天软件（GUI 还常从其进程树外启动，`_protected_pids` 护不住），默认 `close_process_on_finish/fail=false`；TRAE/QODER 是同类 IDE，默认建议 false。**但用户可以在 GUI 薅羊毛页显式勾选「完成后关闭」，勾选后必须执行**——2026-10-30 定案关 WorkBuddy/Qoder，曾加过 `PROTECTED_CLOSE_FLOWS` 硬保护并锁 QML，后已撤掉。禁止再用代码拦截用户的显式关闭选择。
- **弹窗是自动轮换的展示卡（2026-10-21 三张截图实测修正）**：WorkBuddy「Buddy加油站 每日可领 100 积分」弹窗为左下角**轮换 carousel**，至少三张卡（加油站→积分包购买→做任务赚积分），所以「立即领取」按钮**只有轮到的那个间隙可见**。展示一段时间后会整体退场，**悬停不唤回、二次启动不重弹**（单实例）。靠它领不可靠——实测存在"延迟太高点错"风险（轮换场景下匹配→点击间隙卡片转走），仅靠确认失败重试兜底不够。
- **常驻入口（2026-10-21 定案）**：**左下角头像 → 菜单「Buddy加油站」→ 加油站页面**（可领时显示「立即领取」，已领显示「今日已领取」，积分余额在头像菜单里可见）。头像菜单任何时候都能打开，不依赖轮换弹窗。头像走 `click_fixed` 窗口比例坐标（1920x1035 基准 `(43,1006)`，定案参照 `x=95` 左移 52）。
  - **「领没领到」只看 App 日志**（`%USERPROFILE%/.workbuddy/logs/main.log`，JSON 行）：`[Checkin] claimDailyCheckin success`（接口成功，最硬）/ `handleClaim skipped: today already checked in`（当天早先已领，幂等通过）/ `fetchCheckinStatus ... today_checked_in:true`（服务端确认）。所以不把轮换卡上的「立即领取 / 今日已领取」当证据——它只能说明卡片长得像。
  - 回归 `tests/suite_workbuddy_logverify_20261209.py`（日志三类证据 + since 过滤 + 时效围栏 + 接线 + 双份配置 5 步契约，含真实日志行格式）与 `tests/suite_workbuddy_logwait_20261210.py`（`wait_for_log` 的 `pattern`：状态就绪命中、旧行不认、非法正则/未知来源报错、optional 语义）。
- **领取后加油站页面会整个关闭（2026-10-27 实锤，假失败事故）**：10-27 流程点完「立即领取」（领取成功）后页面退回底下的聊天窗口，验证步在 74 秒里扫了 15+ 轮都找不到「今日已领取」→ 判 ❌，用户实看已领取。修复即在点击与验证之间插两个 optional 重新导航步——页面还开着时头像被盖住、超时跳过，验证照常命中；页面关了则重新进站再看。**不能**删掉非 optional 验证步来"修"这个问题（会退回 10-21 假成功事故）。
  头像区不再依赖模板：2026-11-27 用户更换头像后 `hy4-左下角头像.png` 失配，WorkBuddy 5.11.3 第一歩即失败、根本没到领取。现按定案固定区点击：历史成功点 `(43,1006)@1920x1035`（参照 `x=95` 左移 52），配置写 `x_frac/y_frac` 随窗口等比缩放；缺失或越界坐标拒绝点击。回归 `tests/suite_wool_workbuddy_20261029.py`（固定坐标换算/双份配置/八步结构），参考截图固化在 `artifacts/ref_workbuddy_*_20261021.png`。
- **挂机类流程禁止开启关闭**：`CJ`（重聚脱机）是挂机流程，跑完必须继续运行，`close_process_on_finish` 与 `close_process_on_fail` 均为 `false`，配置里已加 `_comment` 标注，不要改。XM 走 `stop_after_step="运行中确认"` 提前返回，同样不关。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 通用名启动器只按 PID 清理（`cleanup_by_pid_only`，2026-12-12）

- **适用**：启动器文件名是通用名的游戏——白银之城 / 逆水寒的根 stub 都叫
  `Launcher.exe`，蓝原、鸣潮的官方启动器也叫 `launcher.exe`。按游戏开
  `apps.<App>.cleanup_by_pid_only: true`（写在 `games/<game>.py` 的
  `default_app`；白银之城、逆水寒均已开——逆水寒 2026-12-14 补开，当天
  12:51 启动前预清理按名杀 `Launcher.exe` 把蓝原 5 个启动器进程一起误杀），
  **默认关，其余游戏行为不变**。
- **为什么**：`automation_controller` 有三处从 `launcher` 的文件名**推导**出按名
  杀（大小写不敏感、全机通杀）——①`_kill_related_processes` 的「额外终止启动器
  主进程」与 normal/script 型脚本名兜底；②启动前预清理
  `_cleanup_stale_script_before_launch`（同函数 + 路径发现回写的
  `script_process_name`）；③收尾轮询扫杀 `_sweep_post_close_launcher_once`
  （`_kill_related_processes` 尾部与任务间隔冷却期 `_cooldown_before_next_task`
  都在调）。另有一处认错人：`_launch_normal` 用**子串**匹配找启动器 PID，
  `launcher.exe` 会命中同时在跑的 `WuwaLauncher.exe` / 别家的 `launcher.exe`，
  记成 `script_pid` 后收尾连坐杀整棵树。
- **契约**（`AutomationController._cleanup_by_pid_only`）：只关「由文件名推导
  出来的按名杀」。**显式点名**的 `cleanup_processes` / `cleanup_cmd_patterns` /
  `close_launcher_processes`、扫游戏 exe 同目录的兜底窗口都照旧生效——这些
  名单里仍然禁止写 `launcher.exe` 这种通用名，它们是漏杀时的补刀口，不是绕过
  开关的后门。游戏进程仍按它独有的进程名杀（任务开始前本来就会清掉同名残留）。
  按安装目录的 `_kill_processes_under_roots` 也不受影响，前提是 `launcher`
  所在目录是本游戏独占的安装根（不能是公共父目录 `<ProgramFiles>\Game`）。
- **怎么认「自己的进程」**：`_start_launcher` 把 CreateProcess 返回的 PID 记到
  `_last_launch_pid`（每次调用先清，ShellExecuteW 通道 / 失败保持 None），
  `_launch_normal` 在该模式下只认这个 PID、不再按名找；拿不到 PID（`.lnk` /
  网址走 ShellExecuteW）就**不认领**——宁可不杀，也不认错。`execute_task` 启动
  后立刻把该 PID 的快照记进 `runtime_processes["launched"]`（必须先于「剥包装器」
  ——那一步换成的是子进程快照，PID 已经不是 `script_pid`）。
- **按 PID 杀之前先核对身份**（`_is_owned_pid_alive`）：PID 存活 + 创建时间与
  登记值一致（留 2 秒容差：psutil 的创建时间基于系统时钟，任务期间 NTP / 手动
  校时会让启动时与收尾时两次读取有少量偏差；同一时刻重复读是稳定的）+ 进程名
  一致（大小写不敏感），三者都对了才杀；登记快照缺失也不杀。stub 型启动器拉起
  真启动器后秒退，任务却能跑半小时，光凭 PID 杀可能杀到系统回收后分到这个 PID
  的别的程序。
- **扫杀的游戏目录扫描也只按路径清（2026-12-15 实跑补漏）**：
  `_sweep_post_close_launcher_once` 原来还会扫 `game.exe` 所在目录里的
  `*launcher*.exe` 文件名加进**全机按名**候选（逆水寒 `game\Launcher.exe` 正是
  通用名）——`cleanup_by_pid_only` 只跳过了 launcher/launcher_options 两路，
  12-15 提权实跑带着一个 `.temp` 同名 `launcher.exe` 占位进程，启动前清理阶段
  （`_cleanup_stale_script_before_launch → _kill_related_processes → 扫杀`）就
  把它误杀了。现在 PID-only 下目录里扫出的 launcher 文件名不再进全机候选名，
  只清 exe 路径确实在该游戏 `game` 目录内的同名进程（「本游戏目录内」兜底保留）；
  非 PID-only 行为不变。`suite_pid_only_cleanup_20261212` [9] 复现现场。
- **代价是漏杀不补**：stub 退出后本轮进程树就断了（runas / 提权链的父 PID 不是
  stub），真启动器及其子进程不在树里，游戏关闭后会留着。出现「残留启动器自我
  激活抢前台」（04 分篇鸣潮 2026-11-15 那种事故）时，用**明确点名**的
  `close_launcher_processes` 补（名字必须唯一），不要去关开关。包装器型启动器
  （.bat → cmd.exe → 引擎）同样只管得到 cmd 还活着时的那棵树，引擎残留靠
  `cleanup_cmd_patterns`。
- 回归 `tests/suite_pid_only_cleanup_20261212.py`（收尾 / 预清理 / 扫杀 / 认
  PID / 身份核对，外加开关关着时旧行为不变的对照；[8] 复现 12-14 逆水寒
  启动前预清理误杀蓝原 5 个启动器的现场；[9] 复现 12-15 轮询扫杀把游戏目录
  扫出来的通用名 `Launcher.exe` 拿去全机按名杀的现场）。**教训**：新游戏档案若启动器
  文件名是通用名（`launcher.exe` 等），必须在 `default_app` 开
  `cleanup_by_pid_only`，漏开会从三处推导名单里复现同类误杀。

### UIPI 权限护栏（2026-10-20 白荆实测，重要）

- **解法**：本程序必须同样以管理员运行（`start_gui_admin.bat` / `00_START_HERE_GUI_ADMIN.bat` 自带 `Start-Process -Verb RunAs` 自提权）。GUI 设计上就是提权跑的；手动跑脚本验证时也要提权（UAC 弹窗需用户点"是"）。
- **护栏**：`foreground_flow_runner._uipi_block_reason(pid)`（`_process_is_elevated` 读 TokenElevation）在 `run_flow` 窗口就绪后预检——仅"本程序普通 + 目标管理员"才拦，报可行动的错并直接失败，不再让步骤匹配超时把问题带偏。回归：`artifacts/test_uipi_guard_20261020.py`（8 组权限组合）。
- **排查手法**：`psutil` + `OpenProcessToken`/`GetTokenInformation(TokenElevation=20)` 比对两进程权限；提权后同坐标点击立即生效即可实锤。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 绝区零 Unity 启动器：提权 + 按住，两个条件缺一不可（2026-11-04 实机）

- 用户当场开着游戏，做了两次实验：普通权限 `data/artifacts/probe_zzz_click_20261104.py`、
  管理员权限 `data/artifacts/probe_zzz_click_admin_20261104.py`（由
  `Start-Process -Verb RunAs` 启动，结果写 `zzz_click_probe_admin_result.json`，
  前后截图同目录）。窗口 `ZenlessZoneZero.exe` PID 37532 (0,0,1920,1080)，
  OCR 命中「点击进入游戏」@ (961,887)。
- **普通权限**：`_uipi_block_reason(pid)` 实锤「游戏管理员 / 脚本普通权限，
  UIPI 静默拦截所有合成点击」；前台 guarded、前台按住 80ms、后台 PostMessage
  三种全无效，3s 后按钮仍在。截图只有登录页电视宣传画面轮播（再次说明
  背景动画会骗过像素差判据），按钮没动。
- **提权后**：`elevated_self=true` / `uipi_reason=""`，但**瞬时 `pyautogui.click`
  仍然点不动**（guarded 步骤 `button_still_there=true`）；只有 `mouseDown`
  按住 80ms 再 `mouseUp` 才在 3s 内出现「登录成功」+ `UID:21000091`。
- **结论**：11-04 `ZZZ_MONTHLY` 08:10 / 10:10 / 14:25 三次
  「点击进入游戏：元素 10s 未消失」不是模板/坐标/确认策略问题，是
  **权限 + 点击注入**：GUI 必须提权（护栏在 `run_flow:2144`），且 Unity
  启动器按钮必须按住。后台 PostMessage 首发 + 前台瞬时兜底（11-03 的改法）
  两个条件都不满足，所以三次全废。
- **修法**：新增 `foreground_flow_runner._pyautogui_click_held`、
  `_click_window_local(hold_sec=)`、`run_flow` 读步骤级 `click_hold_sec`；
  两份 `flow_configs` 的 `ZZZ_MONTHLY` / `ZZZ_NOTORIOUS_HUNT` 第 1 步改成
  `background_click=false` / `click_fallback=false` / `click_hold_sec=0.08`。
  默认 0 保持其它流程旧行为；后台 PostMessage 成功时自动忽略 hold。
- 回归 `tests/suite_zzz_click_hold_20261104.py`（含本机实机结果断言）。

### 所有前台点击默认「极短按住」（2026-11-04 定案）

- **动机**：瞬时 down+up 既是典型脚本输入特征，又点不动 Unity 启动器。
  按 21:35 实机验证的结论，把按住式点击推广到所有点击。
- **唯一收口**：`foreground_flow_runner._pyautogui_click_guarded` 现在默认走
  `_pyautogui_click_held`，`DEFAULT_CLICK_HOLD_SEC=0.06`（可用环境变量
  `GAMEAUTO_CLICK_HOLD_SEC` 全局调/关）。参数语义：
  `hold_sec=None` → 全局默认按住；`0` → **显式瞬时**（逃生口）；`>0` → 指定时长。
  `_click_window_local` / `run_flow` 只负责透传，不再自己分叉；
  `run_flow` 未配置 `click_hold_sec` 时传 `None`，日志会打 `[按住: 0.06s]`。
- **覆盖面**：`run_flow` 所有前台点击、白荆 / 猫兑换等几十处直接调用
  `_pyautogui_click_guarded` 的模块，以及原先 11 处裸 `pyautogui.click`：
  `automation_controller`（扩 import）、`ocr_click_tester`(4)、`click_sequence`(1)、
  `zzz_battle_assist._click`(1)、`maintenance/{generic_workflow_runner,screen_task_runner}`(3)。
  后 5 个模块用 `_guarded_click` 小 wrapper 做**函数内局部 import**，避免和
  `foreground_flow_runner` 循环依赖；`click_sequence` 自己的 FAILSAFE /
  回放节奏管理不变，只是把 click 调用换成统一收口。
- **两处特殊**：战斗高频连点 `zzz_battle_assist._click` 用 `hold_sec=0.02`
  （仍带按住语义但几乎不拖慢 APM）；后台 `PostMessage` 的
  `WM_LBUTTONDOWN` / `WM_LBUTTONUP` 之间本来就有 20ms 间隔，天然是按住式，
  不需要改。
- **回退**：`GAMEAUTO_CLICK_HOLD_SEC=0` 全局瞬时，或单个步骤
  `click_hold_sec: 0`。默认 0 之外的值才影响行为，别把它当成"越大越像人"。
- 回归：`suite_zzz_click_hold_20261104.py` [3][4][6][8][9]（默认按住、
  显式 0 瞬时、透传、`src` 里不再有裸 `pyautogui.click`）。
- **人手缓动移鼠（2026-12-16 起，opt-in）**：`_pyautogui_click_held/guarded(...,
  human_move=True)` 走 `_human_move_to`（min-jerk 五次缓动分步 `pyautogui.moveTo(..., _pause=False)`，
  按距离 0.16–0.48s、0.012s/步、≤3px 弧线+轻抖、末点精确等于目标；到点停
  `HUMAN_CLICK_SETTLE_SEC=0.12s` 再按）。`_click_window_local(..., human_move=)` 与
  `window_ops.click_window_local(..., human_move=True)` 透传；目前只给小浣熊签到开
  （`runtime/raccoon_claim.py` 三处点击）。**默认 False**：其它流程仍单次 `moveTo` 落点，
  别把默认改 True——会拖慢所有点击，且旧套件按「moveTo 一次」锁行为。
  回归 `tests/suite_raccoon_human_move_20261216.py`（已登记 CI）。
- **UIPI 只护 `run_flow` 路径，白荆 `execute_task` 路径没有预检（2026-10-25 实锤）**：用非提权驱动跑白荆（artifacts 单游戏驱动脚本），启动器「开始游戏」能点中（启动器是自己拉的非提权进程），但游戏本体（腾讯反作弊 TQMCenter 全家桶，提权）之后**所有点击/ESC 全被静默拦截**——"已点击关闭公告"打了日志但弹窗纹丝不动，常态匹配 ESC 按 10 次全无效。日志特征签名：`SetWindowPos 置顶失败: (5, 拒绝访问)` + `_terminate_process` 一片"终止进程异常"（OpenProcess 被拒）。**白荆/游戏内流程的任何驱动（CLI、测试、临时脚本）必须和 GUI 一样提权跑**；诊断时看到"点击日志正常但画面不变"先查权限再查模板。

### 模板/资源路径必须锚到 BASE_DIR，不许依赖进程 CWD（2026-12-15 实锤）

现象：报错说 `assets/templates/逆水寒-游历-任务标记-蓝.png` 不存在，可图明明在仓库里。

本质：代码拿配置里的**相对串**直接 `os.path.exists()`，解析基准是**进程 CWD**；
而 `scripts/launchers/start_gui_admin.bat` 是 `PACKAGE_DIR=仓库根` → `PROJECT_DIR=仓库
上一级` → `cd /d "%PROJECT_DIR%"`。于是相对路径全部指到仓库外面，图被判不存在。

为什么只有游历炸：`_normalize_flow_paths` 有字段白名单，`template` /
`exit_marker_template` 等都被加载期锚成绝对路径，漏登记的字段才会露出来。这一次漏的是
`marker_template(s)`（还在 `step.youli` 子步骤里，顶层扫不到），代价是模板通道从上线起
一次没成功过、日志里 9 次「模板文件不存在」全是误报。

口径：

1. **新模板字段落地时三处一起改**：`foreground_flow_runner._STEP_TEMPLATE_KEYS`
   （真正锚定）、`flow_config_schema.TEMPLATE_KEYS`（校验器报"图不在"）、失败文案里别
   把相对串当证据。两处都有注释提醒，别再只改一处。
2. **嵌套子步骤（`step.youli` 这类）要调用方自己过一遍** `_anchor_step_templates`：
   `_normalize_flow_paths` 只走顶层 `steps[]`，不会递归。
3. **模块级兜底常量也不许写相对路径**：`DEFAULT_MARKER_TEMPLATES` 改用 `TEMPLATES_DIR`。
   "配置没写就退回默认"的默认值同样要能扛住 CWD 漂移。
4. **判"文件在不在"要能证明与 CWD 无关**：回归里必须把 CWD 切到一个不含 `assets/` 的
   目录再断言命中（`tests/suite_nshm_marker_cwd_20261215.py`）。只在仓库根跑，测试永远绿。

同族待收口（B 方案，本轮未动）：`foreground_flow_runner._locate_template_in_window`
与 `flow_vision._get_cached_template` 里的 `os.path.exists` 仍是裸相对判定；
`zzz_scene.py:67-68` 两个相对常量直接进该函数，现在靠 OCR 兜底静默降级，不会报错但会
悄悄丢掉模板通道。

### 模板匹配参数缺省必须归一化，别把 TypeError 吞成「未命中」（2026-12-17 游历实锤）

现象：逆水寒游历日志稳定出现「彩色模板未命中」/「彩色模板匹配异常」，随后因
`marker_point_fracs` 为空走到「没有可试的候选点」硬失败；但两张蓝档模板根本没上过场。

链路：`nshm_daily._do_youli → run_youli_daily(scales=None, confidences=None) →
_locate_marker → _locate_template_in_window(..., use_color=True)`。整屏分支在
`for scale in scales` 抛 `TypeError`，被外层 `except Exception` 吞成「未命中」；局部兜底
分支同样抛 `TypeError`，被 `_locate_marker` 包成「彩色模板匹配异常」；另外
`_match_template_cv2_once` 里 `min(confidences)` 在 `confidences=None` 时也会静默返回
`None`。

口径：
1. `nshm_youli.resolve_match_params` 按「显式入参 > `flow_configs` 的
   `match_scales`/`match_confidences` > 模块默认（1.0/1.25/0.8、0.9/0.85/0.8）」解析；
   `nshm_daily._do_youli`、`run_youli_daily`、`run_youli_visit`、`run_youli_task` 入口
   都调它（直接走模块、不经 `run_flow` 时没人替你读流程级匹配参数）。
2. `_locate_marker` 再做一道纯默认兜底，保证交给 runner 的永远是非空数值列表。
3. `flow_vision._normalize_match_scales` / `_normalize_match_confidences` 在
   `_locate_template_on_screen`、`_locate_template_in_window`、`_match_template_cv2_once`
   统一兜住 None/空/非法值；整屏分支的宽 `except` 至少 `debug` 留痕。
4. 新增模板通道入口同样要先归一化参数，不许直接迭代可能为 None 的 scales/confidences。

回归：`tests/suite_nshm_youli_marker_params_20261217.py`（resolve 优先级 / `_locate_marker`
喂有效参数 / runner 两条路径接受 None / 彩色匹配缺省阈值 / `_do_youli` 透传 / 直接调
`run_youli_daily` 解析），已登记 `tests/ci_suites.txt`。

## SQLite / GUI 卡死避坑 (重要)

- **WorkflowDB 必须用 WAL**：`storage/workflow_db.py` 构造时已统一执行 `PRAGMA journal_mode=WAL`。默认的 rollback journal 模式下写事务独占全库，多视图后台线程并发访问时读者全被阻塞 —— 实测 10 线程并发最慢单次 1.88s，开 WAL 后降到 0.55s。**不要**改回 DELETE 模式。
- **`_connect()` 是 `@contextmanager`，不是普通方法**：它 `yield` Connection 并在 `finally` 里 `close()`。调用点保持 `with self._connect() as conn:` 即可自动提交 + 关闭。**禁止**改成 `return conn` 的普通函数（历史 bug：只提交不 close，导致连接与文件句柄持续泄漏）。**禁止**写成 `conn = db._connect()` 裸调用。
- **GUI 卡死定位看 `logs/watchdog_main_thread.log`**：`services/hang_watchdog.py` 由主线程 `QTimer` 2s 心跳驱动，主线程冻结超 15s 时由独立 daemon 线程 `faulthandler.dump_traceback(all_threads=True)` 转储全线程栈。下次报"界面卡死"先读这个文件，能直接定位到代码行。
- **看门狗栈文件按故障类型分家**（2026-10-18）：两类硬故障原先混写 `logs/watchdog.log`，事后只能靠时间戳猜。现在 `settings/paths.py` 两个常量对应两个文件：
  - `WATCHDOG_MAIN_LOG_FILE` = `logs/watchdog_main_thread.log` ← `hang_watchdog`（主线程无心跳，`app/gui.py` 构造）
  - `WATCHDOG_TASK_LOG_FILE` = `logs/watchdog_task_heartbeat.log` ← `task_heartbeat_watchdog`（任务线程无心跳，`automation_controller` 构造）
  两个 dump 文件都受 `MAX_DUMP_BYTES`（5MB）保护，超了归档为带时间戳的副本（不删除历史）。**别再把新看门狗的 dump 指回单一 watchdog.log**，也别改文件名常量而不更新本条笔记。
- **多视图并发是常态**：`Main.qml` 每个 Loader 都是 `active: ... || xxEverLoaded`（切过即永不卸载），所有切过的视图后台线程仍在跑。新增视图的后台线程**必须**是 daemon 线程 + 网络请求带 timeout，否则会拖死主线程。
- **不要误判为网络问题**：IO 等待会释放 GIL，不会阻塞主线程。GUI 冻结的真正嫌疑是「后台线程长时间占 GIL」—— 通常是重活 import、CPU 密集计算、或 SQLite 写等待。

## 长等待必须可中断 (重要)

- **流程里的每一处长等待都必须接受停止回调**：`runtime/foreground_flow_runner.py` 的 `run_flow` 启动阶段有两处历史黑洞 —— `time.sleep(startup_wait_sec)` 与 `_wait_window_for_flow(pid, timeout=45)`。后者是纯 `time.sleep(0.6)` 轮询，**不看停止标志**，导致用户点「停止」后最长要等 45 秒才生效，表现为"按钮失灵 → 狂点 → 日志刷屏"（2026-09-11 实例：点了 27 次，40.3 秒后才关进程）。
- **新增等待一律传 `stop_check`**：`run_flow(..., stop_check=...)` / `_wait_window_for_flow(..., stop_check=...)` / `_wait_window_by_pid(..., stop_check=...)` 已支持；流程内用 `_sleep_interruptible(seconds, stop_check)` 与 `_stop_requested(stop_check)`，轮询粒度 0.25s。调用方传 `lambda: controller.stop_current_task`。
- **`stop_check=None` 必须保持旧行为**（向后兼容，勿改成必填）。中断时的收尾仍由既有 `close_on_exit` / `close_on_fail` 决定 —— 不要为"停止"另开一套关进程规则，否则会破坏 CJ 的"禁止自动关闭"。
- 2026-11-10 补课（审计 P2）：确认策略 `execute_confirm_strategy` / `confirm_disappear` / `confirm_text_change` / `_wait_any_template` 已接 `stop_check`（命中停止返回 `"用户已请求停止"`，由外层步骤循环收尾）；步骤间 `post_delay` 改 `_sleep_interruptible`；controller `_launch_normal` 的 10s 进程发现循环响应停止、`initial_wait`（默认 20s）改 `_interruptible_initial_wait`（分片睡眠 + `_watchdog_beat`）。
- 仍未接线：`run_wool_background` / `_run_monthly_flow` 内部 `run_flow` 未传 `stop_check`（签名无 controller），其 45s 窗口等待仍不可中断。
- **`_sleep` 统一契约（2026-12-15 收敛）**：唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 + `_heartbeat_beat()` 续心跳）。各 runtime 模块保留模块级 `_sleep` 别名（套件 `patch.object(模块, "_sleep", ...)` 依赖它），但签名与返回语义必须一致：`_sleep(seconds, stop_check=None) -> bool`，**`True`=完整睡完、`False`=期间收到停止请求**（调用方写 `if not _sleep(..., stop_check): return ...`）。禁止再复制循环体或反转布尔极性/参数顺序（历史上 `azur_promilia_ocr_collect` 是 True=被叫停、`nshm_youli/_daily` 是 `(stop_check, sec)` 反序、`hsr_resin_craft`/`monthly_exchange` 返回 None、`nshm_launcher` 是裸睡不可中断，全部已对齐）。

### 本机代理未启动要单独判别（2026-11-21）

- Windows 上 urllib 自动读系统代理；代理软件没开时请求本机 `127.0.0.1:7897`
  得到 `WinError 10061 目标计算机积极拒绝`，但日志表现像"外网断了"。
- `services/network_preflight.py`：只探测指向 127.0.0.1/localhost/::1 的代理端口
  （远程代理不判定，避免误报），不可连时文案直接写「系统代理 X 未启动或无法连接」。
  启动前签到的五个网络分支共用 `make_proxy_guard()`，整批只探测一次。
- 区分 10061（端口无监听，先查本机代理）与 10054（连接被重置，可能是代理/上游抖动）。

### 失败诊断记录 (重要, 2026-10-18)

**为什么要做**：改动前"步骤没匹配上 / 任务失败"只落 `logs/auto_runner.log` 的 warning
自由文本 —— 没有截图、没法按流程/步骤聚合、跨天回看只能全文 grep 日志；
`workflow_runs` 表字段齐全却**零调用**（恒空），`daily_progress_errors` 只记 API 查询失败；
`artifacts/ocr_debug/` 恒空（唯一写它的入口属于已停用的 Flet 测试路径）。

- **一站式入口**：`runtime/flow_diagnostics.record_failure(logger, flow_key, step, error,
  hwnd=, game_key=, retry_count=, ocr_results=, ocr_sample=, save_image=, extra=, reuse_evidence=)`
  → ① 抓失败当刻窗口截图 `artifacts/flow_failures/{时间}_{流程}_{步骤}.jpg`（宽 960 / JPEG q72，约 50KB）
  → ② 抓当帧 OCR 文本（`文字(0.90)@x,y` 形式，最多 15 条）
  → ③ 写 `workflow.sqlite3` 的 **`flow_failures`** 表（结构化：ts/date_key/flow_key/game_key/
  step/error/retry_count/hwnd/window_title/image_path/ocr_texts/extra_json）
  → ④ 按 mtime 清 14 天前截图（`FLOW_FAILURE_KEEP_DAYS`，同进程 10 分钟节流）
- **DB 侧**：`WorkflowDB.record_flow_failure / query_flow_failures / summarize_flow_failures /
  purge_old_flow_failures`。建表用 `CREATE TABLE IF NOT EXISTS`，老库首次打开自动迁移，无版本号。
- **埋点（新增失败务必接）**：`foreground_flow_runner.run_flow` 步骤重试耗尽（模板/OCR 未匹配）、
  `task_batch_runner._run_single_task` 状态为 failed、`baijing_common._record_step_failure`
  （白荆俱乐部每日任务 / 每日外勤赠礼失败；2026-11-14 拆分后归 common）。
- **三条铁律**：
  1. **永不抛异常** —— 调用点都在失败分支里，诊断自己炸了必须被吞掉（连 logger 抛异常也不能
     把已写库的 id 吞掉）；
  2. **不重复识别** —— 调用方已有当帧 OCR 结果时务必传 `ocr_results` 复用，一次失败重试动辄
     几秒，别为了记录再跑一遍 OCR；
  3. **窗口不可用不退化全屏** —— 传了 hwnd 但 `GetWindowRect` 失败就直接不存图，否则会把用户
     桌面截图存进证据目录（与 `ocr_click_tester` 的全屏 OCR 防护同源教训）。
  4. **测试进程不取证（2026-11-22 补）** —— `is_test_process()` 命中（pytest 用例内 /
     `GAMEAUTO_TEST_MODE=1` / argv 是 `tests/suite_*.py`）**且目标路径是生产
     `data/`** 时 `record_failure` 直接返回 None：套件用 hwnd=1/1234 之类的假句柄
     调流程，截图必然取不到，写进生产库就是"只有一行没有截图的失败"。事故：
     11-15~11-22 有 138 条（联合训练场 60 + 白荆日常 78）这样的记录，真机同期却
     天天 success，用户看到的是"失败了一周、一张证据都没有"。套件若要断言取证被
     调用，patch 自己模块的 `_record_failure` 数调用次数；要把记录写进临时库，
     改写路径即可（守卫只拦生产路径）。同一守卫已铺到 `daily_progress` 与
     `task_meta` 门控，见 05-daily-progress。
- **出报告**：`tools/flow_failure_report.py`（`--days 7 --top 20 --verbose --json --purge 30
  --flow BaiJing --purge-stub-rows`）。按 (flow_key, step) 聚合次数 → "哪一步最常失败、最该优化"，
  附最近一次时间、是否有证据截图、样例错误、失败当帧屏幕文字与图片路径。
  `--purge-stub-rows` 按键（默认 `1,1234`）清掉历史测试桩记录（真机 HWND 不会
  是这两个值，先打印将删条目再 `--yes` 才动）。
- **GUI/WebUI 入口**：`DailyView.qml` 底部「最近失败记录」卡片（bridge
  `getRecentFlowFailures(days) -> str` JSON，后台线程读库最多等 3s；截图缩略图点击
  `openFlowFailureImage` 开系统看图片、`openFlowFailureDir` 开证据目录）；
  没有 `image_path` 时卡片直接写出原因（"失败当刻窗口句柄 X 取不到画面"/
  "没有可用窗口"），不再只留一个点进去空空如也的目录按钮；WebUI
  `GET /api/daily/failures?days&limit&flow` + `GET /api/daily/failure-image/{name}`
  （`ui/webui/static/app.js` 的 `loadFailures()`）。**`getRecentFlowFailures` 必须写
  `@Slot(int, result=str)`**，漏 `result` 时 QML 拿到 undefined 且不报错。
- **脚本级失败复用同轮截图（2026-12-14 起）**：`task_batch_runner` 汇总行落库时进程已清，不能现拍；但流程内已趁窗口活着落过带图细分记录（逆水寒 `NSHM_DAILY` / `NSHM_BATTLE_PASS` / 登录接管等）。`_persist_task_outcome` 失败时按同游戏/流程 + 本轮开始时间查 `WorkflowDB.latest_flow_failure_with_image`，把该记录的 `image_path` / `ocr_texts` / `hwnd` 经 `record_failure(reuse_evidence=...)` 挂到汇总行并标 `extra.evidence_ref`（不重抓图、不重跑 OCR；原图文件不在了则保留文本、image_path 空）。起因：12-14 用户质询「为什么逆水寒失败一张图没有」——`Nshm / 默认脚本` 12 条汇总行 image_path 全空，顶端聚合把已有证的失败也显示成「无截图」。同时控制器 `_ensure_ingame_failure_evidence` 在逆水寒日课/战令失败收尾前查同轮带图取证，漏取（子流程异常/早期 return）就趁窗口活着补拍；`_record_launch_failure_evidence` 在游戏窗关闭（hwnd=0）时回退壳窗口或抓全屏（只有非管理员/UAC 失败跳过）。原有 7 条可匹配的 `Nshm / 默认脚本` 历史行已回填同一张图（第 4 残留的 #802/#804/#805/#806 发生在补取证前，现场确实无图）。
- **窗口不可用不退化全屏约定**：`capture_failure_image` 传了 hwnd 但 rect 取不到时**直接不存图**，绝不退化成全屏截图（调用方显式不传 hwnd 时才走全屏，如启动器级失败/游戏窗已关闭的兜底）。
- 回归：`artifacts/test_flow_diagnostics_20261018.py`（落库字段/查询过滤/聚合/清理/报告渲染/
  不抛异常/埋点仍在/三个 bridge slot 的 MetaObject 返回类型，共 48 项断言）。
- **小字日志面板单独放大识别（2026-12-18）**：某些流程的成败证据不在按钮上、而在**脚本自己
  左下那块 ~10px 的日志面板**里（点完按钮有没有回显「开始匹配」只有面板知道）。
  `runtime/log_panel_ocr.capture_log_panel(logger, hwnd, frac=…)` 按窗口相对比例裁剪
  （与步骤 `ocr_region_frac` 同一套坐标，换算走 `flow_vision._step_ocr_region`，
  别另写一份免得和实际搜索区域错开），Lanczos 放大（默认 ×3，按 1600 万像素上限
  自动夹住）+ 轻提对比后送同一个 onnxocr v6，识别框按纵向中心并回"行"（面板一行
  常被检测头切成「时间戳 + 正文」两段）。两处接线：`_collect_failure_evidence`
  失败时把原文写进 `extra.log_panel_texts` 并落一条 `日志面板原文:` warning；
  `run_flow` 步骤成功后按流程配置 `log_panel_ocr.capture_every_step` 每步记一行，
  这样"三次点击里哪次没回显"不用等最终失败那一帧。起因：CJ「确认开打」整窗 OCR
  只认出时间戳、正文全丢（#891），而工具自己的日志文件在安装目录（工作区外）读不到。
  只对**面板即证据**的流程开（每步多一次截图+识别，约 0.3~1s）。

### pyautogui fail-safe (重要)

- 本版本 pyautogui 的 fail-safe 触发条件是**鼠标位置精确等于 (0,0)**（`FAILSAFE_POINTS = [(0,0)]`），
  不是"角落 100px 区域"。鼠标顶到屏幕左上角 = 用户请求紧急停止，pyautogui 拒绝执行。
- **禁止裸调 `pyautogui.click`**：一律走 `runtime/foreground_flow_runner.py` 的
  `_pyautogui_click_guarded(x, y, clicks, interval, button)`。它把 FailSafeException
  转成带中文说明的 `FailSafeAborted`，由 task_batch_runner 收口成优雅失败
  （`should_stop_batch=True`，不重试不继续），而不是 traceback 崩溃。
  2026-09-29 CJ 事故：窗口贴屏幕左上角 + 用户鼠标随手放 (0,0) → 整个任务崩。
- **测试进程难以复现触发**：DPI 虚拟化会让 moveTo(0,0) 落到屏幕中心、
  SetCursorPos(0,0) 后 position() 返回 (1,1)。验证收口逻辑用 mock 抛 FailSafeAborted。
- **启动前清理遗留角落鼠标（2026-11-10 实跑事故）**："只有人类会停原点"的假设不成立——
  whimbox 每次页面切换后 `move_to((0,0))` 避悬停（whimbox/ui/ui.py:185）；暖暖超时被强杀后
  遗留光标被 pyautogui 当急停，紧接着 Qoder 每日积分 / ZZZ 后勤月商店两个前台流程首点击连续中止。
  `_clear_parked_failsafe_cursor` 在 `run_flow` / `execute_task` 两个启动边界检测鼠标精确在 (0,0)
  就用 win32 `SetCursorPos` 直挪屏幕中心并记一行日志（不能走 pyautogui：它的动作函数在 (0,0)
  会先触发 fail-safe）。**流程内 fail-safe 不变**，人类甩角落急停仍收口 FailSafeAborted 整批终止。
  回归 `tests/suite_failsafe_cursor_park_20261110.py`。
- click_sequence.py 自己管理 FAILSAFE（点击序列暂停期间禁用），不在本约定范围。

### 收尾动作必须 finally 兜底 (重要)

- `ui/bridge_views/automation.py::_run_automation_backend` 的**邮件、自动关机、每日进度刷新、
  WebUI 状态复位、finished/running 事件全部放在 finally 里**，禁止移回 try 主体。
  2026-12-12 起批次内部异常由 `services/automation_batch.py` 收进 `BatchOutcome.error`
  返回（不再向 finally 抛），finally 的兜底语义不变。
- 原因：任何任务内未捕获异常都会穿透 run_task_batch；写在 try 主体里的收尾
  会被整体跳过 —— 2026-09-29 中午事故：CJ 抛 FailSafeException，
  shutdown_on_finish=true 却没关机、邮件也没发，用户挂机跑完机器整夜没关。
- 异常路径会往报告追加 `❌ 任务异常中断（收尾兜底已执行）: <异常>`，
  邮件照发、关机照调，UI 弹"运行失败"提示。
- 验证方式：mock `task_batch_runner.run_task_batch` 抛异常，
  断言 `_schedule_shutdown` / `_send_daily_email_report` 各被调用一次、
  finished 事件发出、running 复位为 False。

### 日报推迟上限与卡死兜底 (2026-12-02)

- 实现位置（2026-12-12 起）：`services/post_run.py::PostRunCoordinator`；桥接层
  `ui/bridge_views/automation.py` 只保留 `_send_pending_email_report` 等薄转发，
  状态字段仍在 `UiBridge` 上（GUI 退出清理与 30s tick 直接读）。
- 日报统一推迟到「当天所有批次 + 定时任务 + 更新补跑」结束后发送，但待发报告
  **只存内存**：12-02 异环补跑卡死在启动器 40+ 分钟、程序中途被关，累积两批的
  日报彻底丢失（11-29/12-01 同形态）；11-30 之所以正常，只是因为全部任务按时跑完了。
- 两道保险（`services/post_run.py`；状态字段在 `UiBridge`）：①收尾推迟分支记录首次推迟时刻
  `_email_deferred_since`，满 `EMAIL_FORCE_AFTER_SEC`（2h）仍没等到全部结束就先发
  缓冲；②`_check_email_stuck` 挂在 30s 定时 tick（`bridge.py` 里与
  `_check_scheduled_tasks` 并列连接，不受其 `_auto_run_paused` 提前 return 影响），
  批次仍在跑 + 推迟满 `EMAIL_STUCK_AFTER_SEC`（30min）兜发——批次卡在收尾补跑等
  内部步骤时 finally 到不了，①够不着它，靠②兜。
- 发送逻辑拆出 `_send_pending_email_report`（三处触发共用）：**缓冲驱动**——有内容
  才发、发完清空、`_email_send_lock` 防收尾/兜底并发双发。防重复不再按
  `_email_sent_date` 日期拦截整批丢弃：旧口径下当天后续批次的新报告永远发不出去，
  现在补一封续报。发送失败的内容放回缓冲等下次触发重试（旧实现直接丢）。
- **关机不参与强制发送**：兜发后重新数 `_unfired_scheduled_today() +
  _pending_update_retries()`，未全部结束保持 `_shutdown_deferred`，关机仍等下一次
  正常收尾。强制发送是「宁可早发不丢日报」，关机是危险动作不跟进。
- 边界：待发报告仍只存内存（落盘补发未做，只拍板了上限方案），程序中途被关
  仍会丢「兜发时刻之后」的内容；卡死批次自身的报告在 run_task_batch 内部局部变量
  里，进程内拿不到——兜发保的是之前累积的部分。2026-12-03 已把单任务行改为实时
  缓冲（见下节），本条「批次自身报告拿不到」只剩批次级杂项行。
- 回归：`tests/suite_email_defer_cap_20261202.py`（7 组）；
  `suite_bridge_batch_email_20261021` 适配（11-26 排队行为断言修正 +
  续报口径）、`suite_update_preflight_20261021` 补 `__new__` 桥的两个新属性。

### 日报批次中途卡死兜底：实时缓冲 + 任务动静判据 (2026-12-03)

- 12-02 版两道保险的全部状态（缓冲灌入、`_email_pending`、`_email_deferred_since`）
  都建立在批次收尾 finally 里，批次**中途**卡死时三者全为空/未建立，30s tick
  每次空转。12-03 实况：批次 07:39 启动，11 个游戏正常跑完，11:51 异环进场后
  卡在启动器 70 分钟，13:02 程序被关——日报再次全丢，12-02 修复对该形态完全失明
  （修复只覆盖「批次已到收尾、等收尾补跑」的推迟态）。
- 修复（`services/post_run.py`；GUI 侧事件翻译在 `ui/bridge_views/automation.py`）：
  1. **实时缓冲**：`on_after_app` hook 把单任务 `report_lines` 立即灌入
     `_email_report`（`_email_send_lock` 内，防与发送清空竞态）；批次正常收尾时
     整批 report 再 extend 一遍，重复行由发送时 `dict.fromkeys` 去重，不产生双份。
     月商店/周本/版本周期等批次级行仍只在收尾出现（中途兜发不含，续报补全量）。
  2. **任务动静时间戳**：批次开始、`on_before_app`、`on_after_app` 三个时点刷新
     `_email_last_progress_ts`（`bridge.py` 初始化为 None）。
  3. **中途卡死分支**：`_check_email_stuck` 增加第二条触发线——批次运行中
     （`_is_running`）+ 缓冲非空 + 距最近任务动静满 `EMAIL_STUCK_AFTER_SEC`
     （30min）→ 先在缓冲头部插入「⏳ 部分日报」标注行再兜发；批次收尾时续报补
     全量。原收尾推迟分支（推迟态）不变。
- 已知代价：正常长任务（>30min 无任务切换，如 XM 前台流程 91 分钟）会多收一封
  部分日报，属「宁可早发也不丢」可接受；缓冲空（首批任务没跑完就卡死）时无从
  可发，程序被关仍会丢——落盘补发依旧未做。
- 回归：`suite_email_defer_cap_20261202` 扩到 12 组（新增：hook 实时缓冲、中途
  兜发含标注行、12-03 场景复现、中途分支不触发条件）；
  `suite_bridge_batch_email_20261021`/`suite_update_preflight_20261021`/
  `suite_sched_retry_20261021` 回归通过，ruff 通过，真实导入链冒烟通过。

### dispatch 类步骤失败必须打日志 + 落 flow_failures (2026-11-04)

- `run_flow` 里 `action in _BUILTIN_ACTIONS` 的分支（monthly_exchange /
  hsr_resin_craft / zzz_shop_buy / notorious_hunt / enter_main 等）失败返回
  `(False, msg)` 时，**必须在返回前打 `logger.error` 并调
  `_collect_failure_evidence(error=msg)`**（截图 + 当帧 OCR 落库）。这类失败以前
  三层静默（模块内不打日志、dispatch 直接 return、run_flow 直接 return），11-03
  自塑尘脂点歪坐标只能靠邮件日报一行 ❌ 发现，日志和 flow_failures 全空。
- **"用户停止"不算失败**：dispatch_msg 含"用户停止"时只打一行 info，不写
  flow_failures——手动停止落假失败记录会污染失败报告。
- 新增 dispatch 分支时不要绕过这段自己 return；失败原因字符串要写清楚（带坐标 /
  等待时长更好），取证图才有用。
- 回归：`tests/suite_monthly_shop_observability_20261104.py` [2][3]。

### 确认失败取证 / 窗口不可用止损 / Cookie 过期 / 测试日志隔离 (2026-11-04 晚)

- **取证路径一共有三条，别只补两条**：`run_flow` 里「未匹配模板/OCR 重试耗尽」
  (2456 附近) 与「内建动作 dispatch 失败」(2574 附近) 早就调
  `_collect_failure_evidence`，但 `execute_confirm_strategy` 返回 False 的分支
  重试耗尽直接 `return False`。结果 11-04 绝区零三次「点击进入游戏：元素 10s
  未消失」一张图都没有、`flow_failures` 里连一条 `ZZZ_MONTHLY` 都没有。现在
  第三条也统一打 `logger.error` + 取证（`error="确认失败: {reason}"`），
  **"用户停止"仍然不算失败、不落库**。新增失败返回分支时先对照这三条。
- **窗口不可用要止损，但不能一刀切缩短 timeout**：异环 `NTE_MONTHLY` 步骤2
  `wait_template` 的 `timeout_sec=1200` 是给"游戏真在下载/更新"留的，改成 300
  会误伤。11-04 20:35:31→20:47:23 的空转是启动器/游戏本体互抢窗口导致 HWND
  失效或最小化，`ocr_click_tester._ocr_scan` 恒返回空结果，上层却一直按"未匹配"
  轮询。现在 `run_flow` 每轮用 `_window_available_for_ocr`（复用
  `_ensure_window_region` 这个唯一判据）计时，连续 `window_dead_timeout_sec`
  秒不可用就 break 出匹配循环 → 走既有「未匹配 → 重试 → 取证」，既留痕又不空转。
  配置为流程级/步骤级可选，默认 45s，`0` 可退回旧行为；只写在 `NTE_MONTHLY`。
  **只判窗口不可用，不判被遮挡**：异环可后台点击，被别的窗口挡住不影响操作，
  把遮挡当失败是过度保守。
- **单步内长循环也要窗口止损（2026-12-06）**：上面 run_flow 的
  `window_dead_timeout_sec` 只罩得住「步骤匹配循环」；`baijing_trial` 这类
  单步长挂机（`_wait_battle_settled` 420s）整段绕过 run_flow，窗口死了照样
  「挂机中… 页面=unknown」空转——12-06 白荆角色试玩实锤：窗口中途被关，
  OCR 防护层按铁律 1 每轮返回空帧（设计正确），循环傻等 7 分钟才超时。
  试玩链四个等待循环（等活动页/试玩页、挂机结算、结算回试玩页、开战后等
  布阵/战斗的内联循环）统一接 `_window_unusable`（IsWindow 失效 / IsIconic
  最小化 / GetWindowRect 零尺寸，异常一律按不可用）守卫：连续
  `WINDOW_DEAD_ABORT_STREAK=3` 轮（约 3s）不可用 → 打 ERROR、以
  `dead_window` 哨兵页中止等待，交上层按失败收尾（周期门控下批重跑）。
  **最小化不误伤**：OCR 防护层会自动 SW_RESTORE，还原成功下一轮 streak 即
  清零（suite [2b] 用例锁住）。与「长等待循环必须打心跳」同级的必答题：
  **以后新增单步内 while+sleep 等待循环，窗口活性守卫和心跳都要接**。
  回归：`tests/suite_baijing_trial_dead_window_20261206.py`（29 项）登记 CI；
  `suite_baijing_trial_20261119` 打桩流程同步补 `_window_unusable` 桩——
  桩 hwnd（如 123）在真实 win32 下必然判死，不补桩会连轮 3 次误触闸门。
- **米游社 cookie_token 有两份来源**：签到链路
  `mihoyo_sign._ensure_fresh_cookie_token` 会用 stoken 刷新，但结果只用于当次
  签到、不回写 `app_config.json`；`check_games_progress` 每次 `load(force=True)`
  读到的还是旧 token → 20:15:41 `[星铁] Cookie 已过期`。`enrich_cookie_for_record_api`
  只在 `cookie_token` **缺失**时补，过期不会补。现在 `_query_hoyo_daily_note`
  遇到 retcode 10001 才现场刷新并重试一次（正常路径不多发请求、不写配置），
  三个米游社游戏共用。另外 `_check_hoyo_accounts` 旧口径把
  `stoken/stoken_v2/stuid/stuid_v2` 全当必需还用子串判断，本机每天误报
  「缺少 stuid_v2」；改成只检查账号标识 + cookie_token。
- **测试不许写生产日志**：`AutomationController._init_logger()` 以前无条件挂
  `TimedRotatingFileHandler(LOG_FILE)`，套件里 `ac.AutomationController()` 就会把
  `FakeSession` 行写进 `data/logs/auto_runner.log`（11-04 21:21-21:58 一堆，
  次日排障分不清真假运行）。现在 `GAMEAUTO_LOG_FILE_DISABLED=1` 或
  `PYTEST_CURRENT_TEST` 存在时只挂 console/UI handler；`tests/test_suites.py`
  给所有子进程套件统一设开关，`suite_okww_module_20261104.py` 顶部再
  `setdefault` 兜住手动单跑。**生产 GUI/CLI 两个变量都不满足，文件日志行为不变**
  （「日志长期保留、不自动删除」的约定不受影响）。验证口径：跑一次套件前后
  比较 `auto_runner.log` 字节数，应完全不变。
- 回归：`tests/suite_failure_evidence_cookie_20261104.py`（26 项，含 AST 检查
  confirm 分支必调取证、窗口可用性判据、过期重试的三种分支、日志两条路径）。

### 长等待循环必须每轮打任务心跳 (2026-11-05)

- **两套预算会打架**：`TaskHeartbeatWatchdog` 盯的是**任务线程主动 `beat()`**，
  全局阈值 `_global.task_heartbeat_timeout_sec` 未配时是 **600s**；而
  `app_config.apps.<游戏>.timeouts` 里的 `launch` / `update` 是「等多久算超时」。
  只要等待预算 ≥ 600s 且等待循环不打心跳，线程明明在正常轮询也会被误判死锁。
- **11-05 异环实锤**：更新补跑 11:05:27 / 11:15:57 / 11:26:27 三次都是
  `_wait_for_game_process_snapshot` 等 `HTGame.exe`。11:15 / 11:26 已明确打出
  「游戏正在更新，按更新预算等待（最长 120 分钟），更新完继续跑」，结果每次
  到 600s 就被 `_on_task_stall` 强杀。看门狗现场栈
  (`data/logs/watchdog_task_heartbeat.log`) 三次都停在
  `automation_controller.py:470 in _wait_for_game_process_snapshot`
  → `_monitor_game` → `execute_task`，也就是 `time.sleep(2)`，**不是死锁**。
  异环 `launch=600`、`update=7200` 都不短于 600s，所以必然撞。
- **为什么正好 3 次**：`scheduler._check_update_retries` 每 30s 扫队列，
  `max_attempts=3`；被强杀的任务没写完成标记，attempt 已 +1 但到点又重排，
  间隔约 10 分 30 秒（600s 等待 + 30s 排队），三次耗尽才清空队列。
- **修法**：`_wait_for_game_process_snapshot` 的轮询循环每轮
  `self._heartbeat.beat()`，与 `_monitor_game` 主循环同口径。`beat()` 只是更新
  monotonic 时间戳，不要求 `start()`，也不影响 `stop_current_task` 的停止检查。
  **以后新增任何 `while True` + `sleep` 的等待循环，都要先问有没有打心跳**；
  只加日志/只 sleep 不算活着。
- **日志监控线程三道护栏（2026-11-09 审计 P2-1，三套监控统一）**：
  ① `_matching_files` 排序 key 用 `services.utils.safe_mtime_key`——BetterGI 会
  自己清旧日志，glob 与 stat 之间文件消失时裸 `stat()` 抛 FileNotFoundError；
  ② `_watch_loop` 每轮整体 try/except 记 ERROR 继续下轮——守护线程静默死亡 =
  完成检测/自动关游戏全失效且无日志痕迹；
  ③ `task_batch_runner._run_single_task` 里监控 `start()`（含初始化读日志）在
  try **内**调用——旧代码裸露在 try 外，异常穿透烧掉整批；现在失败降级为
  "监控不可用"（原神走 fail-closed，暖暖走 monitor 超时兜底）。
- 回归：`tests/suite_nte_launch_heartbeat_20261105.py`（AST 断言 beat 在 sleep
  之前、动态 mock 跑 3 轮验证 beat 次数、预算不匹配证据、补跑队列口径）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### ok-ww 模块 runner 的任务护栏（2026-11-28）

- **焦点守护**：任务在跑、游戏窗口不是前台时，runner 每 `FOCUS_RETRY_SEC`（默认
  15s）自动切前台：先 `hwnd_window.bring_to_front()`，失败再走 AttachThreadInput
  版 `_force_foreground`。背景：ok-ww 只在交互线程启动时置顶一次，游戏热更重启
  换了 hwnd 后不会再置顶；而它的输入层有前台门禁（非前台鼠标直接跳过并打
  `window in background, not clickable`、按键打 ERROR），会静默走不动。
- **停滞判死**：任务在跑、但 `<ok-ww>/logs/ok-script.log` 连续 `STALL_LOG_SEC`
  （默认 300s，`GAMEAUTO_OKWW_STALL_LOG_SEC` 可调）无新增 → 先
  `faulthandler.dump_traceback(all_threads=True)` 把全线程栈打进
  `data/logs/okww_module_runner.log` 留现场，再 `stop_current_task()`；任务以
  `error=ok-ww 日志 Ns 无新增（疑似卡死…）` 返回失败，批次可继续/重试。
  背景：11-28 19:29 鸣潮热更重启后 ok-ww 卡在 `start_device()`（`start_device end`
  从未出现）静默 23 分钟——不是等主界面（`wait_until` 超时会打日志），是重建
  捕获的无超时调用堵死。
- 两个阈值都只作用于「任务 running」期间；等游戏启动阶段由 GUI 侧启动超时兜底。
- 回归：`tests/suite_okww_stall_focus_guard_20261128.py`（已登记 ci 清单）。

### 日志队列断流自愈：哨兵 + 原子重建（2026-12-06）

- **缺陷根**：旧 `_init_logger` 是「先 stop 旧 listener、移除旧 QueueHandler，
  再构造新 file handler」——WebUI `state.get_controller()` 懒初始化等路径二次
  执行时，构造中途失败（文件被瞬时占用等）即永久断流。
- **修复**（`automation_controller.py`）：
  - `_rebuild_log_queue`：**先构造全部新对象，成功后才替换旧件**；构造失败抛
    异常时旧 listener 继续服务，绝不断流。顺带 close 旧 listener 持有的
    file 流（旧实现每次重建泄漏一个句柄）。
  - `_log_guard_loop` 哨兵线程：每 5s 检查消费线程存活（CPython ≥3.13 的
    QueueListener 线程存 `_thread`，旧版存 `_monitor`，两代都防御），死亡即
    自动重挂；告警走 stderr——日志通道死亡时刻走正常 logger 只会再次静默入队。
  - `_stop_log_listener` 先置位 `_LOG_GUARD_STOP` 再停 listener（退出场景哨兵
    不许重挂）。
- **排查纪律**：怀疑运行状态先查 `data/workflow.sqlite3` daily_progress 与
  `data/artifacts/ocr_debug/` 快照时间戳，别只信 auto_runner.log。
- 回归：`tests/suite_log_guard_window_diag_20261206.py`（已登记 ci 清单）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 「未找到窗口」出口必须落诊断 + 失败记录（2026-12-06）

- **实锤两真因并存**：①TeleAgent 应用侧日志 18:00:59(UTC)
  `Second instance detected, focusing existing window`——已有实例接管启动请求，
  新窗口永不出现（stale 兜底撞上用户开着的窗口才救回）；②WorkBuddy 是
  「启动器 WorkBuddy.exe → 常驻 WorkBuddy-app.exe」双进程结构，配置只认
  `WorkBuddy.exe` → 就算 app 窗口存在也被 `_find_window_by_filters` 的进程名
  过滤排掉。配置已补 `WorkBuddy-app.exe`（双份）。
- **修复**（`foreground_flow_runner.py`）：`if not hwnd:` 出口新增
  `_window_wait_diagnostics`（目标 pid 存活 + 桌面相似进程 + 标题可见窗口数，
  附单实例交接/名称失判的 hint），打 WARNING 并 `record_failure(step="等待窗口",
  extra.kind="window_wait")` 落库——sqlite 不受日志断流影响；hwnd=None → 全屏
  截图（2026-11-02 教训：启动器级失败只有全屏才看得见桌面真实状态）。
- **纪律**：新流程接入时核对真实进程名（tasklist 实测），启动器+app 双进程结构
  必须把两个名都写进 `window_process_names`。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。

### 后台 runner 一律收 stop_check，不许只收 logger (2026-12-12 用户「停不了」)

- **口径**：
  1. `run_*_background(logger, stop_check=None)` 必须把 stop_check 透传给
     `run_flow`；新增后台 runner 一律照抄，别只收 logger。
  2. 批次层用 `task_batch_runner._runner_stop_check(controller)` 取回调
     （= `AutomationController._task_abort_requested`，用户停止与看门狗止损都算；
     测试桩 `__new__`/SimpleNamespace 缺方法时退回只读 `stop_current_task`）。
  3. **因停止而中止不算流程失败**：`_stopped_by_user` 命中时返回
     「已按停止请求中止」，不写 `monthly_flow:` / `weekly_flow:` /
     `version_cycle:` 标记（下次批次自动重试），报告里不写 ❌ 失败行。
- **回归**：`tests/suite_stop_monthly_weekly_20261212.py`（5 组：回调来源与桩回退 /
  三条调度路径透传 / runner→run_flow 透传与旧单参兼容 / 停止不写标记不判失败 /
  `_stopped_by_user` 边界）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../notes/incidents/06-robustness.md)，此处只保留判据与接线。


### 异常退出必须先取证：守卫 + 结构闸（2026-12-13 #802/#804）

- **口径**：一条龙里任何任务，**异常退出时不能绕开取证链路**——异常必须先在窗口还活着时
  落一条 `flow_failures`（截图 + 当帧 OCR），再由调用方决定吞掉还是继续抛；
  「接住异常只写一行日志」视为缺陷（#802/#804 就是这样把逆水寒日课的失败现场弄丢的：
  等战令跑完进程被清理，事后无法补拍）。
- **实现**：
  1. `runtime/evidence_guard.py`：`record_exception` / `evidence_on_exception`——
     只取证、不吞异常、不改返回值；取证自身失败也不掩盖原异常。
  2. `foreground_flow_runner._dispatch_step_action` 用守卫包住 `_run_step_action`：
     25 个内建动作（`_STEP_ACTION_SPECS`）的唯一入口，以后新增动作自动纳入。
  3. 控制器任务入口的 `except` 一律先调 `_record_flow_exception_evidence` 或
     `evidence_guard.record_exception` 再决定收口；前置流程 / 模块任务 / NTE / 白荆 /
     逆水寒各分支都已接上。
- **回归**：`tests/suite_task_evidence_on_exception_20261213.py`。
  [2] 遍历注册表里每个动作（换成必抛桩）断言「先留证再抛」；[3] 用 AST 扫
  `automation_controller.py` 里所有任务入口调用（run_* / claim_* / ensure_* /
  enter_* / execute_* / do_*），吞异常不 re-raise 且不留证 → 判红；[3b] 用合成代码
  自检这道闸确实会红。**新加一条分支绕开取证，CI 直接不过。**
- **边界（2026-12-13 用户拍板：不补）**：闸覆盖「内建动作」与「控制器里的任务入口」。
  `run_flow` 里模板步骤的几个返回出口——点击被拒（4979）、启动失败（4600）、
  更新换血失败（4776/4784/4799/4804）——**不再加截图取证**：这些不是窗口识别问题，
  返回值 + 日志已经能定位（哪一步、什么原因），全屏图对排查收益低。
  `_collect_failure_evidence` 只保留在「画面能解释失败」的出口：未匹配 / 确认失败 /
  等窗口失败 / 薅羊毛终验。模板步骤内的异常同理不额外包守卫，保持现状。

> AI生成
