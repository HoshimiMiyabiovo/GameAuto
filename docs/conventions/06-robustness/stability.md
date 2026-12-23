# 启动、看门狗与长等待

> 从 [../06-robustness.md](../06-robustness.md) 按主题拆出（原文搬移，未改语义；标题统一为二级以便归入本篇）。

## 蓝屏复盘结论 + 任务鲁棒性三层防护 (重要, 2026-10-15)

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
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 看门狗止损只管当前任务，不许连坐整批 (2026-11-16 实跑事故)

- **口径**：`stop_current_task` = 用户主动停止/FailSafe，才是整批语义；看门狗改置 `AutomationController.watchdog_aborted_task`，控制器内部所有等待/停止检查统一走 `_task_abort_requested()`（用户停止 OR 看门狗），白荆 `baijing_flow._stop_and_beat` 同样透传。
- **收口**：`_run_single_task` 在单任务结果回来后调 `_settle_watchdog_abort`：清掉任务级标志、强制本任务 `failed`、把 execute_task 可能因任务级中止返回的"用户终止/快捷键"改成"看门狗止损"，使 `stopped=False`。这样后续任务照跑、失败项进入统一重试；用户同时点停止时 `stop_current_task` 保留，整批仍停。
- 新批次入口会同时清两个标志，避免上批异常退出遗留。回归 `tests/suite_watchdog_task_scope_20261116.py`（5 组行为测试，含真 `_run_single_task` 路径）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 启动调用必须能被超时打断，不许把整批钉死 (2026-11-26 实跑事故)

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
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## BetterGI 卡主界面停滞检测与提前强杀（2026-12-03 #629，重要）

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

## 断线恢复策略：取证 OCR 判定 + 等网络恢复再重试（2026-12-05 #662 终末地）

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
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 脚本引擎早退要快速失败，别等满 launch 预算 (2026-11-29 ok-ap 空等 600s)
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
  [04-game-flows](../04-game-flows.md) 蓝色星原条）。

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
- 2026-12-11/12-12 接线：`run_wool_flow_background` / `_run_monthly_flow` / `_run_weekly_flow` / `_run_version_cycle_flow` 均已把 `stop_check` 透传到 `run_flow`（`run_wool_background` 经 `run_wool_flow_background` 透传），批次层传 `AutomationController._task_abort_requested`；停止中止时不写月/周/版本标记。本条历史欠账「仍未接线」已结清（12-23 核对全部 `run_flow` 调用点均带 `stop_check=`，套件 `suite_sleep_stop_contract_20261223.py` 锁定）。
- **`_sleep` 统一契约（2026-12-15 收敛）**：唯一实现在 `foreground_flow_runner._sleep_interruptible`（每 0.25s 查停止 + `_heartbeat_beat()` 续心跳）。各 runtime 模块保留模块级 `_sleep` 别名（套件 `patch.object(模块, "_sleep", ...)` 依赖它），但签名与返回语义必须一致：`_sleep(seconds, stop_check=None) -> bool`，**`True`=完整睡完、`False`=期间收到停止请求**（调用方写 `if not _sleep(..., stop_check): return ...`）。禁止再复制循环体或反转布尔极性/参数顺序（历史上 `azur_promilia_ocr_collect` 是 True=被叫停、`nshm_youli/_daily` 是 `(stop_check, sec)` 反序、`hsr_resin_craft`/`monthly_exchange` 返回 None、`nshm_launcher` 是裸睡不可中断，全部已对齐）。
- **签名已有 `stop_check` 的函数内禁止裸 `time.sleep`（2026-12-23 补齐）**：白荆 13 个模块、原神/崩铁/绝区零/暖暖启动器与场景模块、`zzz_monthly_shop` / 暖暖日历系 / `script_checklist` / `raccoon_claim` 等羊毛模块、`wool_app_session` / `zzz_battle_assist` / `monthly_exchange` 等函数内的裸睡全部改走模块级 `_sleep(sec, stop_check)` 并按返回值提前退出（`foreground_flow_runner._wait_script_update_exe` 的 5s 也改走 `_sleep_interruptible`）。点「停止」不再等满 5~6s；本次修复前白荆 `_handle_stage_battle_task` 6.0s、暖暖 `_launch_game_from_launcher` 5.0s、暖加载 3.0s、原神/崩铁 2.0s 都是直接裸睡。白名单仅留睡眠原语自身与已自带每轮停止检查的 ≤0.6s 短轮询 helper（`_wait_window_by_pid` / `_wait_window_for_flow` / `_wait_any_template` / `_handle_wuwa_launcher_update_modal` / `_sleep_watch` 等）；`tests/suite_sleep_stop_contract_20261223.py` 用 AST 锁定「含 stop_check 的函数内零裸睡」+ 行为验证停止秒级收尾。

## 本机代理未启动要单独判别（2026-11-21）

- Windows 上 urllib 自动读系统代理；代理软件没开时请求本机 `127.0.0.1:7897`
  得到 `WinError 10061 目标计算机积极拒绝`，但日志表现像"外网断了"。
- `services/network_preflight.py`：只探测指向 127.0.0.1/localhost/::1 的代理端口
  （远程代理不判定，避免误报），不可连时文案直接写「系统代理 X 未启动或无法连接」。
  启动前签到的五个网络分支共用 `make_proxy_guard()`，整批只探测一次。
- 区分 10061（端口无监听，先查本机代理）与 10054（连接被重置，可能是代理/上游抖动）。

> AI生成
