# 失败诊断与收尾

> 从 [../06-robustness.md](../06-robustness.md) 按主题拆出（原文搬移，未改语义；标题统一为二级以便归入本篇）。

## 失败诊断记录 (重要, 2026-10-18)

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
     把已写库的 id 吞掉）。诊断/取证旁路写日志统一用 `services/safe_log.py` 的
     `safe_log` / `safe_debug` / `safe_warning`（logger 自身抛错也吞掉），禁止手写
     `try: logger.debug(...) / except Exception: pass` 嵌套样板（2026-12-21 起）；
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
- **whimbox 异常结束补取证（2026-12-29）**：`runtime/whimbox_log_monitor` 识别无汇总块的异常结束行（「一条龙任务完成: ...失败」）时打 `abnormal_exit`，完成回调必须在**终止暖暖进程之前**调 `_capture_abnormal_exit_evidence` 抓全屏图并落 `kind=whimbox_abnormal_evidence`（`flow_key=InfinityNikki` / `game_key=nikki`），随后 `_persist_task_outcome` 经 `latest_failure_evidence` 自动复用同一张图；否则 script_task 行在游戏进程已死后才落库，现场永久丢失（12-28 两轮均无截图）。回归 `tests/suite_whimbox_abnormal_evidence_20261229.py`。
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

## pyautogui fail-safe (重要)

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

## 收尾动作必须 finally 兜底 (重要)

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

## 日报推迟上限与卡死兜底 (2026-12-02)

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

## 日报批次中途卡死兜底：实时缓冲 + 任务动静判据 (2026-12-03)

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

## dispatch 类步骤失败必须打日志 + 落 flow_failures (2026-11-04)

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

## 确认失败取证 / 窗口不可用止损 / Cookie 过期 / 测试日志隔离 (2026-11-04 晚)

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

## 「未找到窗口」出口必须落诊断 + 失败记录（2026-12-06）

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
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 异常退出必须先取证：守卫 + 结构闸（2026-12-13 #802/#804）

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
