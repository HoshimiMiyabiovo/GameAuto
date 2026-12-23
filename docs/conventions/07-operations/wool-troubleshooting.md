# 薅羊毛核验、重跑与 WorkBuddy 踩坑

> 从 [../07-operations.md](../07-operations.md) 按主题拆出（原文搬移，未改语义；标题统一为二级以便归入本篇）。

## 薅羊毛日志核验 (2026-10-24)

- **MiniMax**：`%APPDATA%/MiniMax/logs/api-MM-DD.log` 的
  `POST .../minimax-cloud/api/v1/signin/claim`，HTTP `status 200` 且
  `baseRespStatusCode:0` 才算成功。2026-10-24 12:18:10 日志实锤领取成功，
  但旧 UI「今日已签到」确认误报 ❌ —— **日志比 UI 准**。
- **TRAE**：`%APPDATA%/Trae CN/logs/<YYYYMMDD...>/main.log` 的
  `ttnet fetch response .../checkin_credits/claim 200 OK`。
  **2026-12-04 起日志格式有变**（build 变更与取证见
  [07-operations 事故复盘](../../notes/incidents/07-operations.md)）。现行口径：
  ①老格式 200 OK；②有 claim 请求 + UI OCR「已签到/今日已签到/明日再来/已领取」；
  ③无 claim 请求但 UI 已签到（当天早先签过，幂等通过）。UI 只认结果态文案，
  不要认裸「签到」二字（未签到时按钮就写着「签到」）。
- **WorkBuddy**：没有可用的本地领取日志（`%LOCALAPPDATA%/WorkBuddy/logs/main.log`
  停在 2026-09-03，`debug.log` 只有 crashpad 错误），继续用 UI「今日已领取」
  非 optional 确认；不要假装日志能覆盖它。
- `flow_configs.json` MINIMAX/TRAE 末步 `action=wool_verify_log`
  （`runtime/wool_claim_logs.py`）：只读当天日志，找不到领取记录就 ❌，
  不回退成假成功；MiniMax 额外用「今日已签到」模板兜底（已签到当天不会重复发 claim）。
- WorkBuddy 默认 `close_process_on_finish/fail=false`；用户显式勾选「完成后关闭」时按其选择执行
  （2026-10-30 修正，不再硬拦截）。回归 `data/artifacts/test_wool_claim_logs_20261024.py`（本机真机脚本，留在 artifacts 未迁 tests）。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../../notes/incidents/07-operations.md)，此处只保留判据与接线。

## 薅羊毛 2026-10-25 三连 ❌：UI 确认比实际动作更脆弱

当天 12:40 结果 `MINIMAX ❌ WORKBUDDY ❌ TRAE ❌ QODER ✅`，三家根因都不是"没点"：

- **TRAE 是假失败**：12:36:34 日志已有 `checkin_credits/claim 200 OK`（领取成功），
  流程却卡在「等待签到参与抽奖弹窗」——该弹窗不一定出现，且原配置 max_attempts
  让它空等 3 分钟，没走到末步日志核验。修复：抽奖弹窗两步 `optional_if_missing`、
  等待 15s/1 次；成败仍由末步 `wool_verify_log`（非 optional）决定。
- **WORKBUDDY 是确认太早**：`confirm_text_change` 原实现只在 `wait_time`（≤3s）
  后查一次 OCR，`timeout_sec` 只作用于模板；而领取接口实测 ~6s 才回，
  4 次重试全部误报"未检测到文字变化"。修复：`confirm_text_change` 改每 2s 轮询
  到 timeout_sec；配置上点击步直接 `confirm_type=none`，由后续非 optional 的
  「今日已领取」验证（保留 10-21 规则：optional 点击后必须有非 optional 验证）。
- **MINIMAX 是真没领到**：`api-10-25.log` 只有 `signin/status`，没有 `signin/claim`
  （10-24 是有的）。旧侧边栏「签到得」入口已随 3.1.6 新 UI 失效，步骤1 的
  `confirm_type=disappear` 也必然超时。**新 UI 实测（实机截图）**：左下角昵称 →
  菜单「每日签到」→ 签到卡片（卡片显示「本轮已连续签到 N 天」/「今日已签到」）。
  流程已改为 5 步：点昵称 → **悬停**菜单「每日签到」（浮层卡片，不点击）→
  等卡片（OCR 连续签到）→ 可选点「立即签到」→ 末步日志核验；模板
  `minimax-昵称.png` / `minimax-每日签到菜单.png` / `minimax-今日已签到.png`，
  阈值必须 0.9（按钮模板在无关页面有 0.855 误命中，菜单行关闭时只有 0.50）。
  参考截图 `artifacts/ref_minimax_ui_*_20261025.png`。**未签到状态下的按钮文案
  还没有截图**，当前靠 OCR「立即签到」可选点击 + 日志核验；若次日仍无 claim，
  先补一张未签到卡片图。runner 新增 step 级 `hover: true`（只 moveTo 不点击，
  `_hover_window_local`，同样受 fail-safe 保护）。
- 回归 `artifacts/test_wool_flow_fixes_20261025.py`（33 项：配置约束 +
  text_change 轮询 + 日志解析 + MiniMax 新 UI 三模板在实机截图上的命中/误命中 +
  hover 坐标换算）；既有 confirm/wool/Qoder 4 套件 ALL PASS。
- 改 `flow_configs.json` / Python 后必须重启 GUI 才生效。

## 薅羊毛「只重跑没跑成的项」（2026-12-12）

一个子流程挂了不该把整集合重跑一遍。口径落在 `runtime/wool_progress.py`：

- **账本是唯一判据**：`data/cache/wool_daily_state.json` = `{date, flows:{KEY:{status,ts,message}}}`，
  自然日换页（`date` 不是今天就当空账本，昨天的 ✅ 不挡今天的重跑）。
  四态只有 `ok` 算完成；`failed` / `skipped`（⏭ 客户端更新中）/ `stopped`（用户停止）
  都进 `pending_keys()`，必须补跑——把 `skipped` 记成完成等于当天签到直接丢（#694 教训）。
- **落账时机**：集合层每跑完一项当场写盘（`record()`），不是集合末尾统一写——
  用户点停止、流程抛异常提前返回时，前面已跑完的 ✅ 必须留着，否则下一轮又全跑一遍。
  写盘失败只告警（账本是辅助数据，丢了大不了多跑一遍）。
- **`skip_done_today` 三处入口**：批次统一重试的 `WoolFlow` 分支、GUI「运行勾选的流程」、
  WebUI「执行薅羊毛」都带 True；GUI/WebUI 另有「只重跑未完成」（等价于用 `pending_keys()`
  当清单调 `run_wool_flow_background`，此时不套 `skip_done_today`——点名要跑的项照跑）
  与「单跑」（`runWoolSingle` / `POST /api/wool/run {keys:[...]}`）。
- **消息语缀**：跳过已完成项写 `KEY ✅ 今日已完成（跳过重跑）`（`✅` 保证上层
  `_all_wool_subflows_skipped` / 补跑队列不会把它误判成"整批因更新没跑"）；
  全部跳过时返回 `已跳过（N 项今日已完成）`，不再用"全部禁用或未到刷新时间"那句。
- 回归 `tests/suite_wool_rerun_failed_20261212.py`（含停止/更新跳过/跨日/损坏账本）+
  `tests/suite_wool_mandatory_verdict_20261213.py`（12 个羊毛流程强制结束成败判定：
  schema 约束 + `run_flow` 运行期终验守卫 + CodeArts/AStudio/Raccoon/DoubaoWork
  防假成功 + 账本清旧消息 + 集合停机语缀拦截）。运行时代码改动需重启 GUI 生效。

## WorkBuddy 2026-10-29：验证假失败 + 误关进程

- **修复**：
  - 步骤 2/6 改为**纯 OCR** 定位「Buddy加油站」（去掉 template、
    `enable_ocr_fallback=true`、`on_fail=retry_prev` 回退重点头像）。
    OCR 实测：菜单行 0.81；侧栏促销卡文本是「连登抽取Buddy周边」，
    不会命中「Buddy加油站」，不会再点错。
  - WORKBUDDY / QODER 默认 false（example 保持安全默认）；**用户可在 GUI 自行勾选
    「完成后关闭」**。2026-10-30 定案关闭这两个软件，本地配置已按选择设为
    `finish=true / fail=false`；曾加的 `PROTECTED_CLOSE_FLOWS` 硬保护与 QML 锁定已撤销，
    禁止再用代码拦截用户选择。
  - `_close_wool_flow(logger, flow_key, cfg, ok)`：成功看 finish、失败看 fail，
    WorkBuddy 失败时仍按 `fail=false` 保留进程。
- **回归**：`tests/suite_wool_workbuddy_20261029.py`（7 步 OCR 配置、
  两个软件关闭开关、收尾四种组合）。
- **待实机确认**：20:16 那次点击「立即领取」后页面关闭，是否真的到账需要
  下次运行用「今日已领取」验证；若仍失败，先看新截图再改。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../../notes/incidents/07-operations.md)，此处只保留判据与接线。

## WorkBuddy 2026-12-08：第二次导航点中但没跳页（#693）

- **修复**（纯配置）：步骤6 与验证步之间插非 optional「确认已回到加油站页（未到则重新导航）」：
  OCR 等「每日可领/今日已领取」（加油站页独有、已领/未领两态都覆盖；「Buddy加油站」页标题
  与头像菜单项同名，进或门会在菜单未关时假通过，故不取），15s 未到走 `retry_prev` 回菜单项步、
  其自身再回退头像步，复用既有重新导航链（≤3 轮）；`ocr_debug_snapshot` 让点击后头几秒逐帧留
  OCR 标注图（`data/artifacts/ocr_debug/ocr_match_WORKBUDDY_s7_*.jpg`），再失败直接看图定位真因。
- **生效口径**：flow 配置每次运行现读（`_load_flow_config`），改完下轮薅羊毛即生效，无需重启 GUI。
- **回归**：`suite_wool_workbuddy_20261029`（4 步新路线结构 + 头像等待 + 日志核验断言）、
  `suite_wool_overlay_guard_20261126`（模板门控保留在气泡步）、`suite_ocr_structured_match_20261031`
  （气泡步标注图/菜单区域/锚点）、`suite_workbuddy_logverify_20261209`（日志证据 + since + 时效围栏）
  四套 ALL PASS。
- **待实机确认**：重新导航链与逐帧取证未实机验证，下次导航再失败看 `ocr_debug` 帧定位真因。
  （2026-12-09 已整个改走「App 自领 + 菜单气泡 + 日志核验」，上述 12-08 到达确认步随之删除，
  详见下方 12-09 段。）
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../../notes/incidents/07-operations.md)，此处只保留判据与接线。

## WorkBuddy 2026-12-09：连续四天 ❌ 的根因与路线重构

- **新路线（四步）**：点头像（`focus_settle_sec=2.0`，等 App 拉回状态后自动 `handleClaim`）
  → `wait_for_log` 核验（15s）→ 点头像菜单气泡的「立即领取」（限定菜单区域 + 页面特征门控
  + 点击前时效围栏，optional）→ `wait_for_log` 非 optional 终验（`since_step`=气泡点击命中时刻）。
- **判定口径**：只认 App 日志 `%USERPROFILE%/.workbuddy/logs/main.log`：
  `claimDailyCheckin success` / `handleClaim skipped: today already checked in` /
  `fetchCheckinStatus ... today_checked_in:true`。UI 文案一律不作证据。
- **新增通用能力**：`click_guard_missing_texts`（点前时效围栏）、`focus_settle_sec`（点前等待
  并重算固定坐标）、`wait_for_log`（`source`/`since_epoch`/`since_step` 的日志核验内建动作）。
  三者不配置时对其它流程零开销。
- **回归**：新增 `tests/suite_workbuddy_logverify_20261209.py`（已登记 CI）；
  三套既有 WorkBuddy 套件按新路线同步断言，四套 + 相关 wool/ocr 套件全部通过。
- **待实机确认**：真机首跑看日志是否出现「已等待 2.0s（App 状态回填）」且随后 15s 内命中
  `claimDailyCheckin`；若气泡步坐标需校正，`ocr_debug` 标注图会直接给出命中位置。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../../notes/incidents/07-operations.md)，此处只保留判据与接线。

## WorkBuddy 2026-12-10：点头像时机改为「等日志说状态就绪」

- **现象**：12-09 的四步路线本身没跑过实机，但复盘 App 日志发现「点头像前等 2s」这个
  固定秒数根本不够，改完照样会挂。
- **证据**（`%USERPROFILE%/.workbuddy/logs/main.log`，本地时间）：
  - 12-07 11:18:34.9 点击，11:18:38.9 才 `refreshStatus -> active uiState:available`（晚 4.0s）
  - 12-08 11:26:39.6 点击，11:26:43.5 才 available（晚 3.9s）
  - 12-09 12:05:27.0 点击，12:05:29.4 才 available（晚 2.4s）
  - 这三天 App 侧都是零 `handleClaim`、`today_checked_in` 全天 false——状态没就绪时
    点头像，菜单不展开、App 也不自动领。
- **改法**：`wait_for_log` 增加 `pattern`（正则命中日志行才算过，`since` 之后无证据不认），
  流程第 1 步改成等 `\[Checkin\] refreshStatus -> active.*"uiState":"(available|claimed)"`
  （20s）；`optional_if_missing` 对 `wait_for_log` 也生效，等不到就跳过，交给后面非 optional
  的领取终验。`focus_settle_sec=2.0` 保留当点击前的保险，不再当"状态就绪"的判据。
- **为什么不用更长秒数**：四天里状态就绪时间在 2.4~4.4s 之间波动（机器忙时更慢），
  任何固定值都是赌；日志行是 App 自己写的，命中就是真的就绪。
- **pattern 校验**：拿本机 main.log 现有 84 条 `refreshStatus -> active`（47 available /
  37 claimed）全命中，`[Settings]` 之类带 `uiState` 的无关行不误伤。
- **回归**：新增 `tests/suite_workbuddy_logwait_20261210.py`（已登记 CI）；
  `suite_workbuddy_logverify_20261209` 配置契约 4 步 → 5 步。
- **待实机确认**：明天未领取状态下首跑，日志应依次出现「步骤1日志核验通过（uiState）」
  → 「已等待 2.0s（App 状态回填）」→ 15s 内 `claimDailyCheckin success`；若第 1 步超时
  跳过（会打 WARN），说明这台机器启动更慢或 App 改了日志文案，按新文案补 pattern 即可。

## TRAE 2026-12-23：年度报告居中模态卡挡住签到（#1011）

- **现象**：薅羊毛集合当天只有 TRAE ❌（集合记录 `#1012`），失败步「点击每日签到入口」
  三次重试全空；取证帧里主窗被「TRAE 年度报告 / 2026 用户报告」居中模态卡盖着，
  一个「签到」字都没有。
- **判定链（`data/logs/auto_runner.log`，20:42:56 启动）**：步骤2 点头像 (77,1001)
  模板命中 → 当时的 `confirm_type=none` 打「无验证-默认成功」→ 步骤3
  `trae-每日签到.png` 连打 `ImageNotFoundException`、OCR 只读到卡片文案
  （全部 `[not_target]`）→ 3 次重试耗尽。**面板没展开**才是根因（模态抢焦点），
  不是模板过期——`trae-每日签到.png` 自 12-11 定标后没变过。
- **接线改动**（成败判定不变，仍由末步 `wool_verify_log` 非 optional 决定）：
  1. `overlay_guard` 支持**多组列表**：`_dismiss_flow_overlay` 逐组识别、各组用自己那组
     `actions`，`max_dismiss` 预算仍共用一份。同一应用挂多套互不相干的遮罩时（TRAE 现在
     是「左下角促销浮窗」+「居中年度报告卡」），合成一份 texts/actions 会互相污染——
     `band`/`region` 只能配一套。
  2. 年度报告组判据 = 卡片文字带（`band` 只框卡片文字区，避开左下角同主题提示卡的
     同款标题）+ ✕ 模板 `assets/templates/trae-年度报告关闭x.png`（24×24，`detect_region`
     限定卡片右上角；当帧自匹配 conf 1.0000，左下角促销区 0.46 / 顶栏 0.78 打不到）。
     动作首位点这枚 ✕，`key escape` 与 `click_frac (0.602,0.272)` 兜底。
  3. 步骤2 由 `confirm_type: none` 改 `template_match` + `confirm_templates:
     [trae-每日签到.png]`（`confirm_timeout_sec: 8`）：点完没看到面板里的「每日签到」
     就当场重试本步，不再把静默失败带到步骤3。
  4. `flow_config_schema` 新增 `overlay_guard` 校验（dict 或 dict 列表；空列表 /
     既无 `texts` 又无 `detect_template` / 动作类型拼错 / 模板不存在 / 比例越界判 error）——
     这类配置过去全是静默失效（守卫永不触发，只在步骤未匹配时才暴露）。
- **回归**：新增 `tests/suite_wool_trae_yearly_report_20261223.py`（多组调度与预算共用、
  当帧 OCR 原文命中与提示卡/促销文案互不误报、band 选点、步骤2 确认两态 + 旧 `none` 对照、
  schema 六种失效形态、关闭模板资产）；`suite_wool_overlay_guard_20261126`、
  `suite_flow_config_schema_20261212`、`suite_wool_mandatory_verdict_20261213` ALL PASS。
- **待实机确认**：下次薅羊毛首跑看日志出现「检测到全屏遮罩…命中 ['进入 TRAE LAND']」→
  「遮罩兜底：点击 trae-年度报告关闭x.png @ …」→「全屏遮罩已关闭」即为生效；✕ 模板只有
  单帧，新帧若 conf < 0.9 就按新取证帧重裁（同理，年度报告换文案时按新帧补 `texts`）。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../../notes/incidents/07-operations.md)，此处只保留判据与接线。

> AI生成
