# 定时任务、更新日历与版本门控

> 从 [../07-operations.md](../07-operations.md) 按主题拆出（原文搬移，未改语义；标题统一为二级以便归入本篇）。

## 补跑只在当前 GUI 会话内有效（2026-12-17）

用户定性：「这个标记应该只存活到 GUI 关闭，哪有电脑都重启了还补跑」。

- **事故链条**（`data/logs/auto_runner.log` 12-17 实证）：19:47:40
  `[更新补跑] 到点执行: NevernessToEverness, WoolFlow`（异环被强杀重开）→ 19:48:18
  `[Bridge] Initialized`（用户关掉 GUI 想让它停）→ 19:50:18 又一批同样的补跑。
  根因不是「停止按钮坏了」，而是**队列是磁盘文件**：`_auto_run_paused` 只在内存里
  （`stopAutomation` 置 True、手动「开始」置 False、进程重启后回落到 False），
  而 `data/cache/update_retries.json` 会跨 GUI 重启、跨开关机一直挂着，宽限期一过
  30s 定时器就把它兑现。顺带两个观感问题：`attempt` 用尽的条目只是 `continue`
  跳过、不删除（要等隔天按日期清），界面上像「永远挂着」。
- **规则**：执行侧只承认 `created_at >= RETRY_SESSION_STARTED_AT` 的条目——
  `RETRY_SESSION_STARTED_AT` 是 `ui/bridge_views/scheduler.py` 的模块级常量
  （进程启动时刻）。更早的一律丢弃并记日志
  `[更新补跑] 放弃 N 条上次会话遗留的补跑…`——口径一句话：**补跑不跨 GUI 会话**
  （也不跨开关机），纯函数在 `services/update_retry_queue.py::split_stale_session_entries`
  （`created_at` 缺失/解析失败按遗留处理，fail-safe）。
- **接线三处**：`_check_update_retries`（触发前，连同过期清理一起落盘）、
  `_pending_update_retries`（收尾判定：遗留条目不再算「今天还有补跑」，不再挡
  日报邮件/关机）、`_schedule_client_update_retry`（不给上次会话的条目续命，
  attempt 从 0 起算）。
- **代价（有意接受）**：WebUI / CLI 在 GUI 没开时排的队，等 GUI 起来后也不再自动
  执行——本模块 docstring 里「等 GUI 在同一应执行日内运行」的交接语义因此收窄为
  「同一 GUI 会话内」。要补当天没跑的，用定时任务的「仅补跑今日未完成」或手动跑。
- **Agent 受控重启等价手动重启（2026-12-22）**：`POST /v1/reload` 拉起新 GUI 进程不携带
  “reload 来源”特权/标记；旧会话的更新补跑按上面的会话围栏丢弃，定时任务按 `last_fired_date`
  防重放。细节见 `docs/agent/README.md` §6.3。
- **重排必须刷新 `created_at`（2026-12-23 崩铁事故）**：条目的 `created_at` 是「这次排队
  发生在哪个会话」的凭据，`merge_entry` 复用同 app/同应执行日的旧条目时**只**保留
  `attempt` / `max_attempts`，创建时刻一律刷成本次排队。旧实现连 `created_at` 一起保留，
  于是 07:37:51 GUI 重启后、07:37:54 新会话预检重新排进来的同一条，仍带着 07:37:15 的创建
  时间 → 5 秒后被自己的围栏判成「上次会话遗留」→ 11:05 补跑不执行、崩铁当天日常为空。
  配套两条：丢弃要**就地落盘**（`_pending_update_retries` 也负责保存，不能只让常被
  `paused` / `is_running` / 启动宽限早退挡住的 `_check_update_retries` 落盘，否则死条目整天
  挂在文件里），且**同一批丢弃只记一次日志**（否则 30s tick 每个调用点打一行，12-23 刷了
  611 行）。回归 `suite_update_retry_session_fence_20261217` [9][10]。
- 回归 `tests/suite_update_retry_session_fence_20261217.py`（旧会话不兑现 / 本会话
  照跑 / 跨开机形态 / pending 与收尾闸 / 坏 created_at / 纯函数边界 / 客户端更新
  重排 / 静态接线）；`suite_update_retry_crossday_20261111.py` 的 `_probe` 把会话起点
  挪到创建日零点，只为隔离跨日语义。**运行时代码改动需重启 GUI 生效**——重启后
  残留条目会被判成遗留并丢弃，这正是要的行为。

## 定时任务补跑 (2026-10-21)

- GUI 定时任务保存在 `app_config.json` 的 `scheduled_tasks`，`UiBridge._sched_timer`
  每 30 秒检查一次；GUI 必须常开才会触发。撞上正在跑的任务会进入
  `_pending_scheduled` 排队，到点不丢。
- 每个任务可带 `skip_if_done_today: true`（UI 勾“仅补跑今日未完成”）：到点后
  `_fire_scheduled_task` 传 `force_rerun=False`，`run_task_batch` 会按
  `_is_game_script_done_today` 逐游戏跳过已完成项；缺省/False 保持旧的强制重跑。
- **`_is_game_script_done_today` 脚本成功 ≠ 当日完成**（2026-10-24 修正）：
  白荆回廊把部分完成（1/15 任务、活跃度 5/100）也记 success（10-20 设计），
  曾导致手动运行被"今日脚本任务已全部成功"跳过。现在脚本行全成功之外还要求
  `completion_state ∈ {completed, unknown}`——关键指标未满（pending）或有关键
  失败一律视为未完成，允许手动/补跑重新执行。副作用：活跃度不满的游戏
  （如鸣潮 40/100）在当天第二次批次会重跑一次脚本（幂等，无害）。
  手动运行想无视跳过逻辑就勾 AutomationView 的"强制重跑"勾选框。
  回归 `artifacts/test_done_today_predicate_20261024.py`（12 项）。
- **qBittorrent 未配置不再报错**（2026-10-24）：`QBITTORRENT["path"]` 默认空，
  `Popen([""])` 曾在每批次抛 WinError 87；`ensure_qbittorrent_running` 现在
  空路径直接跳过（debug 级日志）。要用 qBittorrent 就在设置里配好路径。
- 2026-10-21 晚已删除 11:05 / 11:35 两条固定兜底，只保留 Qoder 10:01：
  固定时间兜底每天空跑，而各游戏更新日期/开服时间不同，靠时间猜不智能。
- 维护日改为**开批前预检**：`services/automation_batch.py::split_maintenance_targets`
  在 `run_task_batch` 前逐个 `get_maintenance_state`，维护中的游戏从本批剔除并按
  公告开服 +5min 排队补跑，其余游戏照常执行；全部维护中时传空列表（仍执行启动前签到）。
  GUI / WebUI / CLI 三个入口共用这一份（2026-12-12 前只有 GUI 有预检）。
  排队规则在 `services/update_retry_queue.py`（2026-12-12 从 bridge 抽出）：
  `compute_maintenance_due` / `build_maintenance_entry` / `merge_entry` 是纯函数
  （入参 app_key + script_choice + 维护信息，产出 `due_at` 与队列条目），
  `enqueue_maintenance_retry` / `make_preflight_scheduler` 负责读改写
  `update_retries.json`，路径与锁可注入。三个入口各自注入
  `make_preflight_scheduler(...)`（GUI 另把 `UPDATE_RETRY_FILE` 与实例锁传进去），
  差别只在 `source` 标记（`preflight` / `webui-preflight` / `cli-preflight`）。
  **排队 ≠ 触发**：到点起批仍由常开 GUI 的 30s 定时器 `_check_update_retries`
  负责；WebUI / CLI 落下的条目要等 GUI 在同一应执行日内运行才执行，没有 GUI
  时条目留着、过期后被清。客户端自身更新的固定延迟重排（`CLIENT_UPDATING_SKIP`）
  来自任务结果，只在 GUI 宿主里发生。
- 批次串行：`startAutomation` 在锁内同步置 `_is_running`，同一 30s tick 内
  定时任务/更新补跑不会并发启动；`email/shutdown` 作为批次参数传入，全部任务
  结束后统一发一封日报、只调度一次关机。
- 改 `ui/bridge.py` / QML 后必须重启 GUI 进程才生效（运行中的 GUI 不会热加载
  Python/QML）。

## 游戏更新日历与动态补跑 (2026-10-21)

- `services/game_update_calendar.py` 拉官方公告 `getAnnContent`：
  原神国服 `hk4e_cn`、崩铁 `sg-hkrpg-api.hoyoverse.com/common/hkrpg_global`、
  绝区零 `sg-announcement-static.hoyoverse.com/common/nap_global`，`lang=zh-cn`。
  公告时间为 UTC+8，解析“更新时间 / 更新开始时间 … 06:00 … 预计 N 个小时”，
  `开服 = 开始 + N 小时`。缓存 `data/cache/game_update_calendar.json`（6 小时 TTL）。
- 2026-10-21 实测：原神 7.1 2026/09/23 06:00+5h、崩铁 4.6 2026/09/28 06:00+5h、
  绝区零 3.3 2026/10/21 06:00+5h（今天 11:00 开服）。
- `automation_controller._monitor_game` 给三款米游加 `progress_hint`：公告维护窗口内
  快速跳过（`GAME_UPDATING_SKIP`），不白等 launch 超时。
- `UiBridge` 动态补跑：维护跳过/失败 → `_handle_update_retry_result` 按公告开服 +5min
  写入 `data/cache/update_retries.json`；`_check_update_retries` 到点用
  `force_rerun=False` 补跑（最多 3 次）；补跑成功/已无需补跑/达到上限后自动移除；
  `_unfired_scheduled_today` / 关机顺延包含补跑条目。
- 维护窗口边界用严格小于：11:00 开服、buffer 5 分钟 → 11:05 视为已开服，
  避免 11:05 的补跑又被维护检查跳过。
- **跨日补跑必须按 `due_at` 判日期（2026-11-11 修复，复盘质询「什么鬼东西不关机了」）**：
  条目的 `date` 历史上存的是**创建当天**，而公告开服常在**次日**；
  `_pending_update_retries` / `_check_update_retries` / `_remove_update_retry` /
  `_handle_update_retry_result` 旧代码一律 `date == today`，于是 ① 创建当天
  把跨日条目算成"今天还有补跑没跑"，`_has_unfired_scheduled_today()` 恒真 →
  日报邮件与自动关机被无限推迟（11-10、11-11 连续两天，日志「还有 1 个定时
  任务/更新补跑未执行」）；② 到真正该执行的次日又因日期不匹配永不触发。
  **统一入口 `_retry_scheduled_date(entry)`**：以 `due_at` 的日期为准，解析失败
  才回退旧 `date`（兼容存量队列）。配套：`_schedule_update_retry` 写入时把
  `date` 迁移成应执行日、复用键也按应执行日（不会重复建条目）；
  `_remove_update_retry` 成功/终止时清掉该 app 的全部排队，不再按日期挑；
  `_check_update_retries` 加可注入 `now` 参数（定时器仍无参调用）并清理
  应执行日已过的残留。回归 `tests/suite_update_retry_crossday_20261111.py`。
  存量 `data/cache/update_retries.json` 已就地迁移（备份 `.bak_20261111`）——
  因为旧代码只看 `date`，把 `date` 改成应执行日后**运行中的旧 GUI 也立即
  解除阻塞**，不必等重启；新代码仍按项目惯例需重启 GUI 生效。
- 2026-10-21 扩展：鸣潮用官方 CMS
  `media-cdn-mingchao.kurogame.com/akiwebsite/website2.0/json/G152/zh/`
  （ArticleMenu.json + article/<id>.json，正文「更新维护时间：2026年9月30日04:00 ~ 11:00」）；
  异环用官网静态公告列表 `yh.wanmei.com/m/news/gamebroad/index.html`
  （des 含「10月15日06:00 - 11:00」）；无限暖暖用官方
  `https://infinitynikki.nuanpaper.com/api/news?offset=0&limit=30` 列表 +
  `/news/<id>` 详情页（服务端渲染），解析「2026年10月12日10:00-11:00（UTC+8）
  进行停服维护更新」；实测 2.10 的 10/12 更新为 10:00-11:00。只有接口失败时
  才退回 10:00-11:00 窗口兜底。日期来自公告本身，不要再用固定窗口猜日期。
- 2026-11-25 扩展：终末地官网公告 `endfield.hypergryph.com/news`——列表页是
  Next.js SSR，条目内嵌在 RSC payload 里（引号带反斜杠转义，`_RE_ENDFIELD_ENTRY`
  正则做了容错），按标题词筛维护类公告后抓 `/news/<cid>` 详情页（服务端渲染），
  正文「■ 更新维护时间 2026/11/25 06:00 - 2026/11/25 12:00（UTC+8）」与
  `_RE_RANGE` 兼容，经 `_parse_update_item` 的 `title_keywords` 参数复用米游解析；
  正文「2026.11.23」点分日期会被 `(\d+\.\d+)` 当版本号吃掉，搜正文版本前先中性化
  日期样式的点分串。最新 3 条逐条试、无窗口回退次新。此前 endfield 只有注册表
  `update_key="endfield"` 声明、`_SOURCES` 没有源，`get_maintenance_state` 对终末地
  KeyError 被批处理裸 except 静默吞掉、维护检查长期空转（1.7 停服 06:00-12:00
  当天上午 09:48/10:41 两轮 ok-ef 全在窗口内白跑实证）；接入后终末地同批获得
  批处理启动前跳过 + `progress_hint`（games 注册表指向通用
  `build_maintenance_hint`）运行中快速跳过。已知边界：游戏内/微博临时停服公告
  不一定同步到官网，短窗口覆盖不到；停服结束后的强制客户端更新（1.7 PC 约 7GB）
  日历管不到，启动前版本前置检查是独立待办。
- 维护检测有两层：`services/automation_batch.py::split_maintenance_targets` **开批前预检**
  （维护中的游戏不进入本批，直接排队，避免空跑/半开启动器；GUI/WebUI/CLI 共用，
  排队落盘规则见 `services/update_retry_queue.py`）；
  `task_batch_runner._run_single_task`
  **启动前**再查一次（覆盖 GUI 未预检、WebUI/CLI 调用、批次中途进入维护的情况）。
  公告维护窗口内直接 skipped（不启动 launcher/脚本），桥接层按公告开服 +5min 排队；
  `automation_controller` 的 progress_hint 覆盖三款米游 + 鸣潮 + 无限暖暖，
  异环保留 ok-nte 更新日志检测并叠加公告维护状态。
- Qoder：`flow_configs.json` QODER 加 `not_before: "10:00"`；新增独立
  `QoderFlow`（`STANDALONE_TASK_APPS`）只跑 QODER，定时 10:01；QODER 的
  `close_process_on_finish=false`，**不许关 Qoder**；定时任务支持任务级
  `email_on_finish=false`，补跑任务不重复发邮件。
- 定时配置（2026-10-21）：Qoder 10:01（QoderFlow）；固定兜底 11:05 / 11:35 已删除，
  维护补跑完全由动态队列驱动（`data/cache/update_retries.json`）。
- 改 bridge/QML 后必须重启 GUI 才生效。

## 版本周期流程门控 `version_cycle:<KEY>`（2026-11-12，第三种刷新节奏）

- **为什么三种门控并存**：monthly_flow（自然月 `YYYY-MM`）会漏掉"一个月两个版本
  更新"的采购（42 天节奏一年约 8.7 个版本窗口 vs 12 个自然月，必然错位）；weekly_flow
  （ISO 周）则一天到晚重跑。崩铁「戏言成真」随**版本**重置可兑换次数，只能按版本号
  门控——这是全库第一个版本周期流程，机制在 `background_template_runner`
  （`version_cycle_meta_key` / `version_cycle_due` / `_run_version_cycle_flow`），
  调度接线镜像附加月流程（`task_batch_runner._EXTRA_VERSION_CYCLE_FLOWS` /
  `_run_pending_version_cycle_flow` / `_run_extra_version_cycle_flows` /
  `_sweep_pending_version_cycle_flows`，两条日常出口 + 收尾补漏 + `_VERSION_CYCLE_CHECKED`
  批次清场，全同 `_EXTRA_MONTHLY_*` 口径）。
- **门控判定顺序**（`version_cycle_due` 纯函数）：① 更新日历有版本号（`get_update_info("hsr")`，
  模块缓存 6h）：版本号 ≠ 已存 → 到期，相同 → 跳过；② 日历不可用 → 距上次成功
  **≥42 天 CD 兜底**（口径：防日历长期不可用时永不采购）；③ 无任何记录 → 到期。
  meta 值 `"<版本号>|<YYYY-MM-DD>"`，**成功才写**，失败下批自动重试。
- **两层顺延**：公告已出未开服 → `_version_shop_open` 用 `open_at+5min` 判（更新日历
  同款 buffer）；关服维护窗口 → 调度层 `get_maintenance_state` 顺延（同月商店）。
  naive/aware 混比（注入时钟的测试路径）统一去 tz 按挂钟比，**不许"保守放行"**——
  那会把"未开服顺延"整个吞掉（套件实锤）。
- 与「崩铁每月事项交接给三月七」不冲突：三月七管的是余烬兑换+自塑尘脂合成（月度），
  戏言成真是三月七不覆盖的新页签，本项目自研。回归
  `tests/suite_hsr_version_shop_20261112.py`（门控四态/CD 兜底/meta 容错/未开服顺延/
  enabled 短路/维护顺延/双份配置/接线静态，全打桩不真跑商店）。
- **第二个版本周期流程：鸣潮海市兑换（`WUWA_VERSION_SHOP`，2026-12-06）**。海市兑换
  「残振珊瑚」页的 -46% 抽卡道具（浮金波纹/铸潮波纹各限购 7）同样随版本重置，
  且版本周期 41~43 天与自然月错位更明显，故复用同一套门控（`version_cycle:WUWA_VERSION_SHOP`）。
  为此把 `_fetch_hsr_update_info` 通用化成 `_fetch_update_info(app_key)`、
  `_run_version_cycle_flow` 增 `app_key` 形参（默认 `HonkaiStarRail`，崩铁零改动）。
  **app_key 必须是注册表里的 `WutheringWaves`**——传公告解析 key「wuwa」会恒得 None
  （与 11-14「hsr」同一个坑）。4.0「永明的烬焰」2026-12-22 开服，
  商店那批折扣 12-21 中午前后就下架，别等版本日。回归
  `tests/suite_wuwa_version_shop_20261206.py`。
- **第三个版本周期流程：异环猎人交易所（`NTE_VERSION_SHOP`，2026-12-20）**。货架随版本更新
  刷新（页头「TYCOON LEVEL」横幅挂着版本倒计时，12-20 实帧剩 38 天），环石 / 三重钥匙 /
  材料自选箱逐卡买空；口径、实现要点与踩坑见
  [04-game-flows/monthly-shops.md](../04-game-flows/monthly-shops.md) 的「异环猎人交易所」条。
  app_key=`NevernessToEverness`（日历源是官网公告，版本号形如 1.6）。与 NTE_MONTHLY
  （集市兑换 → 迷迭兑换，自然月）互不影响。回归
  `tests/suite_nte_hunter_exchange_20261220.py`。
- **第四个版本周期流程：异环版本七日签到（`NTE_VERSION_SIGNIN`，2026-12-24）**。主世界
  `F4` 活动 → 左栏「限时 → 环期赠礼」累计签到 7 天送十连。`_version_shop_open` /
  `_run_version_cycle_flow` 新增可选 `open_delay_days`（默认 0，现有流程零变化）；
  `NTE_VERSION_SIGNIN` 取 `open_delay_days=6`（开服当天算第 1 天，第 7 个自然日起放行，
  如 12-17 开服 → 12-23 起领），只有 7/7 全「已领取」才写 `version_cycle:NTE_VERSION_SIGNIN`。
  口径见 [04-game-flows/yihuan.md](../04-game-flows/yihuan.md)，回归
  `tests/suite_nte_version_signin_20261224.py`。

## 外部脚本交接进度监控（2026-12-20 定案，12-21 落地）

- **为什么**：月商店/周常交出去之后（崩铁余烬兑换→三月七、绝区零恶名狩猎→
  OneDragon 一条龙），调度层原来只打一行「流程已禁用，跳过（由外部脚本负责）」，
  本项目标记不更新、报告里也没有这一项，过几周谁都答不出「到底做没做」。
  用户原话：「如果是交由外部软件执行，应当监控进度，不能说给别人了就不管了
  一问三不知」。
- **实现**：`runtime/external_handoff.py` 只读外部工具自己的进度文件，不启动、
  不点击、不写任何东西；`task_batch_runner._report_periodic_status` 用它的行
  替换通用 `handoff` 行，并且**外部行每天进报告**（不只告警时），正常完成也报账。
- **三月七（崩铁每月商店）**：读 `<March7th>/userdata/config.yaml` 的
  `asset_ember_special_pass` / `asset_ember_regular_pass` /
  `asset_ember_tracks_of_destiny` / `asset_self_molding_resin` 四组
  `_enable` + `_timestamp`。时间戳落在本月 = 本月已买，落在上月 = 本月未确认；
  开关关闭单独报 `⏭`，不算未完成。旧版根目录 `config.yaml` 也能读。
  月初 1-4 号未确认先不刷告警，5 号起仍未确认才进 warnings。
- **OneDragon（绝区零恶名狩猎）**：读
  `<OneDragon>/config/01/app_run_record/notorious_hunt.yml` 的 `left_times`
  （每周 3 次，3-left_times=本周已完成）、`dt`（最近运行日期）、`run_status`
  （0 未运行 / 1 成功 / 2 失败 / 3 运行中）。`dt` 不在本周 → 报「本周暂无记录」
  并带出上次周键与进度；周口径复用 `periodic_keys.weekly_flow_week_key`
  （周一 04:00 刷新）。周一至周四未开跑属正常窗口，周五起仍未记录才进 warnings。
  另外读 `config/01/one_dragon/notorious_hunt.yml` 的 `loop`，`false` 时在行尾
  提醒「下周会跳过」（这是 2026-11-01 查明的第二周起空转坑）。
- **三个周常同样交给外部工具（2026-12-21 补）**：都在 `collect()` 里每天报账，
  按周判（复用同一份 `weekly_flow_week_key`，周一 04:00 刷新），周五起仍未确认才告警：
  - **崩铁货币战争周常**（`hsr_currencywars`）：三月七 `config.yaml` 的
    `currencywars_enable` + `currencywars_timestamp`（上次完成积分奖励时间）。
    注意游戏里货币战争是**周常积分奖励**，不是每日；时间戳落本周 = done。
  - **崩铁历战余响周常**（`hsr_echo_of_war`，每周 3 次周本）：三月七 `config.yaml`
    的 `echo_of_war_enable` + `echo_of_war_timestamp`（上次完成 3 次的时间）。
    与 `asset_ember_*` 那套月度读法共用 `_read_m7_weekly` 通用 helper。
  - **绝区零丽都周纪**（`zzz_ridu_weekly`，每周积分上限 8000）：OneDragon
    `app_run_record/ridu_weekly.yml` 的 `dt` + `run_status`。这是「领奖」应用
    （把本周攒的周纪积分领掉），记录里**没有积分字段**，所以只判本周有没有领过、
    不脑补分数；本周 `run_status=1` = done，失败/运行中 = partial，上周记录 =
    「本周暂无记录」。
  - 三者沿用外部状态码：done ✅ / partial ⚠️ / waiting ⏳ / disabled ⏭ /
    unknown ❓；读不到一律 unknown，不写成已完成。
- **白银之城每月商店（`sp_oksp_monthly`，2026-12-26 补）**：ok-sp 在一条龙启动检测里
  实现「商城月度采购」（每月 1 号刷新，买满思维砂砾的审视弹 / 解谜弹），统一纳入
  `external_handoff.collect()`（5→6 项）每天报账：
  - 读 `<ok-sp>/configs/OneDragonTask.json` 开关（优先中文键「商城月度采购」，兼容
    旧英文键 `Run Mall Monthly`，缺键按代码默认开；显式关闭报 `⏭ disabled`、不告警）；
  - 读 `<ok-sp>/configs/mall-monthly-state.json` 的 `purchased_month`（严格匹配
    `YYYY-MM`）与 `updated_at`：当月报 `✅ done`，往月或「有 `OneDragonTask.json`
    但无状态文件（首次使用/人工删文件重跑）」报 `⏳ waiting`（月初 1-4 号不告警，
    5 号起告警）；未来月份、格式非法、JSON 损坏、空 `configs/` 一律 `❓ unknown`；
  - 同步检查 `<ok-sp>/configs/daily-pending.json`（`ActionJournal`）：存在且
    `module_id == "mall_monthly"`（或文件损坏无法排除商城模块）时报 `⚠️ partial` 并
    告警，点名商品与原因提醒人工核对后清理；其它模块的 pending 不干扰本月已完成状态。
- **GUI 同步展示（2026-12-26 补）**：`AutomationView.getExternalPeriodicStatus()` 返回
  未被上方开关表（`flow_key_map()`）吸收的纯外部监控项（白银之城每月商店 + 崩铁货币战争 /
  历战余响 + 绝区零丽都周纪），在「一条龙配置 → 随日常自动执行（月商店 / 周常）」的
  `PeriodicFlowSwitchesCard` 底部「外部脚本周期监控（只读）」分区统一展示，与批次巡检 /
  日报完全同源。
- **路径解析**：从 `app_config.json` 的 `HonkaiStarRail` → `March7th`、
  `ZenlessZoneZero` → `OneDragonDirect` launcher 与 `SilverPalace.module_mode.runtime_root`
  推外部工具根目录；也支持 `GAMEAUTO_MARCH7TH_ROOT` / `GAMEAUTO_ONEDRAGON_ROOT` /
  `GAMEAUTO_OKSP_ROOT` 环境变量覆盖。
  文件缺失、字段缺失、日期解析失败一律 `❓ unknown`，**绝不把「读不到」写成
  「已完成」**。
- 回归 `tests/suite_external_handoff_20261220.py`（三月七四态/开关关闭/旧配置/
  时间戳为 0/月初不告警；OneDragon 3-2-1-0、上周记录、运行中、loop=false、
  周一 04:00 边界、坏字段；接线端到端：done 也进报告、unknown 进 warnings）；
  `tests/suite_external_handoff_weekly_20261221.py`（货币战争/历战余响本周完成、
  上周 waiting、开关关闭、无记录、字段缺失；丽都周纪本周领奖/失败/运行中/上周
  记录/坏字段/未来日期、周一 03:59 与 04:00 边界；collect 覆盖三项）；
  `tests/suite_external_handoff_oksp_20261226.py`（白银之城 ok-sp 路径解析、月度
  状态全分支、中英文开关与优先级、`daily-pending.json` 待核验、bridge 过滤与配色、
  `PeriodicFlowSwitchesCard` 外部只读分区离屏渲染）。

> AI生成
