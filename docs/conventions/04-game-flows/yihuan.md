# 异环（NTE） — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

### 版本七日签到 NTE_VERSION_SIGNIN（2026-12-24 新增，action=`nte_version_signin`）

- 异环每个版本更新后，主世界按 `F4`（兜底点右上角 HUD `F4` 图标）打开「活动」→ 左栏「限时 → 环期赠礼」有累计签到七天送十连（1+1+2+1+1+1+3 = 10 颗红骰子）。
- 调度走 `version_cycle:NTE_VERSION_SIGNIN`（`app_key="NevernessToEverness"`，`open_delay_days=6`：开服当天算第 1 天，+6 个自然日起放行，如 12-17 开服 → 12-23 起领）。
- 实现在 `runtime/nte_version_signin.py`：进入活动页先排除/关闭登录奖励浮层与月卡每日领奖浮层（2026-12-26 #1052 实机：`异晶开采凭证 / 剩余天数 / ANOMALY HUNTERS GUILD / 点击领取今日奖励` 全屏浮层会吞掉 F4，淡入帧只认到「晶开采凭证」+ 页脚英文，点「点击领取今日奖励」后不占 F4 重试次数，若紧跟「获得物品」浮层由外层继续关闭）；判据 `_is_event_page` / `_is_signin_page` 已登记 `tests/suite_page_judgement_policy.py`；逐张点击右侧卡片区「可领取」，每次领后走落定状态机（关闭晚到的「获得物品 / 点击空白区域关闭」浮层并等按钮计数变化稳定）。
- **只有无「可领取」且「已领取」≥7 才返回成功并写版本标记**；未领满或失败时不关闭活动页（保留取证现场），下次批次自动继续领。
- 参考图：`data/artifacts/ref_nte_main_20261224.png`、`data/artifacts/ref_nte_version_signin_20261224.png`；回归：`tests/suite_nte_version_signin_20261224.py`（已登记 CI）。**未实机验证**。

### 版本活动日历解析（2026-12-27 新增，已接活动提醒）

- **为什么不能只看公告**：2026-12-27 某公告聚合口径只列出 5 条「进行中」异环活动，而官方 1.6
  「绯愿的终幕曲」活动日历海报上当天实际在跑 **12 条**（限定棋盘 2 + 弧盘研募 2 + 七日签到 1 +
  活动日历 7）。日程只印在海报图里：`getPostFull` 返回体 1883 字节，正文 3 段引言 + 1 张
  1920×3323 JPEG，**一个日期都没有**。
- **数据链（全匿名可读，不需要 token）**：`GET /bbs/api/searchPost?communityId=2&keyword=活动日历`
  → 官方号 `uid=10100006` 每版本一篇「X.Y版本「…」活动日历现已发布！」→ 取 `createTime` 最新
  → `GET /bbs/api/getPostFull?postId=` → `data.post.images[0].url`。实现在
  `clients/tajiduo_calendar.py`，复用 `tajiduo_sign` 的 `_send_request` / `_make_ds`，不引新依赖。
- **海报版式（1920×3323，左侧竖栏 4 个板块锚点，x≈80）**：

  | 板块 | 是否印日期 | 版式 |
  |---|---|---|
  | 01 限定棋盘 | **不印** | 横幅标题 + 右侧「S 角色名」徽标，区间只在时间轴上 |
  | 02 弧盘研募 | 印 | `终局特刊12.17-01.07`（标题与日期同一行） |
  | 03 限时领取 | 印 | 标题一行、`12.17-01.28` 下一行 |
  | 04 活动日历 | 印 | `妮夏开市预演` 标题一行、区间下一行 |

- **限定棋盘借区间口径（2026-12-27 用户定案）**：4 张限定棋盘卡按**同角色「〈角色〉开市预演」**
  （04 板块）的区间补，本版本对应关系为姬夏↔流形理论、伊洛伊↔生命线、绘璃↔人偶的悖论、
  残虹↔惑心谲影。匹配先精确、再相似度兜底（阈值 0.6 且须明显优于次优）——**OCR 会把同一角色名
  在两处错得一样**（实测姬夏→妮夏、绘璃→绘莉），所以精确匹配通常直接命中；两处读法不一致时
  兜底接管。徽标缺失、名字对不上、相似度有歧义一律留空标 `unknown`，**不按卡片顺序硬配**。
- **OCR 实测（v6 CUDA，切块 1060 宽 × 200 高 + 100 重叠，最长边不超 960 不缩图）**：24 条条目
  全部召回；12/17、12/27、2027-01-10 分别 10/12/12 条，与人工读图一致。三条必须保留的防线：
  ①标题至少 2 个汉字（细粒度切块会产 `绘0`/`完0`/`*4+1`，放进来会抢走真标题的日期）；
  ②日期行挂给同卡**最靠上**的标题行（卡片版式是「标题→说明小字→日期」，按「最近」会挂成
  「茶点下面藏着什么」）；③同板块同区间、纵距 ≤60px 的近似条目合并（切块重叠会把同一张卡识别两遍）。
  另外**切块高度直接影响召回**：480 高的块会把左侧深色卡整张漏检（实测丢了
  `铸心环线〈轨外之境〉12.11-12.25`），改 200 高才捞回来。
- **回归**：`tests/suite_nte_calendar_calendar_20261227.py`（夹具
  `tests/fixtures/nte_calendar_1p6_ocr.json` 是 171 行真实 OCR 输出，未做人工改写），已登记 CI。
- **接活动提醒（2026-12-27 同批）**：`services/nte_calendar.py` 作数据源挂在
  `game_activities.fetch_nte` 末尾（源码：`日历失败不影响公告条目`），生成的条目
  `source="tajiduo_calendar"`、界面来源显示「塔吉多活动日历」，与公告同款进
  活动提醒页与临期强提醒。三条口径：
  - **按帖缓存**：`data/cache/nte_calendar.json` 记帖号 + 条目；帖号没变就一个 OCR 都不跑，
    3 天内不重查帖列表，识别失败后 `RETRY_FAILED_HOURS=6h` 内不重试（冷加载曾实测卡 22 分钟）；
  - **OCR 引擎**：优先 runtime 的 onnxocr v6（CUDA，与流程判定共用单例），失败退
    `services/announcement_ocr` 的 RapidOCR（CPU）。**CPU 版在这张海报上明显更差**
    （实测弧盘研募四日期错位、4 张限定棋盘有 3 张借不到区间、12/27 只数出 9 条），
    因此 `ocr_backend` 写进缓存，降级一眼可见；
  - **与公告去重**：`drop_covered_by` 用规范化标题包含判定，公告已覆盖的活动（如
    「「终局特刊」弧盘研募计划即将开启！」覆盖日历「终局特刊」）只留公告那条
    （公告有精确到分钟的时间）。
  - 日期粒度只有天：行里 `start` 取 `00:00`、`end` 取 `23:59`——宁可晚判"已结束"，
    也不按 04:59 截断把还能做的活动提前藏掉。
  - 解析侧新增一条硬规则：**左侧竖栏 x<200 永远不是卡片标题**（锚点被误读成
    「限的颈取」时曾建出一条假活动并抢走日期）。
- **回归（数据源层）**：`tests/suite_nte_calendar_source_20261227.py`（接线锁 / 行映射 /
  缓存节流 / 公告覆盖去重 / OCR 后端回落），已登记 CI。
- **未做**：海报换版本后需按新图核对一次版式与年份推算；OCR 漏卡不会报错（条数变少
  只能人工比对），首次跨版本使用时要盯 `entry_count`/`dated_count`。

## 历史复盘

### 异环 2026-10-29 两次失败：标题页「进入游戏」没人点

- **现象**：10:24 与 11:48 两次 ok-nte 运行，日常任务逐个恰好 10 分钟超时，
  报 `主界面检测失败`，异象家具跳过；GameAuto 日志复核改判失败
  （flow_failures #104）。
- **根因链**（三件事叠加）：
  1. 游戏进程已存在且停在标题页——ok-nte 自己的失败截图
     `ok-nte/.../screenshots/2026-10-29_11-59-31-627_..._daily_anomaly_original.png`
     画面底部就是「进入游戏」；
  2. ok-nte 的 LauncherTask 发现 HTGame.exe 已存在就跳过"启动器→进入游戏"
     流程，直接切窗口识别；
  3. GameAuto 的 `post_launch_ocr_flow` 在 app_config 里是空串（默认 nte_start），
     而且即使启用，`_run_nte_ocr_click` 在游戏进程存在时也会直接跳过——
     三方都不点按钮。
- **修复（2026-10-29）**：新增 `runtime/nte_launcher.ensure_game_main` +
  默认配置 `apps.NevernessToEverness.post_launch_ensure_main = "nte"`。
  `execute_task` 启动 ok-nte 后调用：游戏未运行 → 放行（交给 ok-nte 启动）；
  找不到「进入游戏」→ 视为已在主界面/加载中，零点击放行；找到 → 点击并等
  按钮消失；一直不消失 → 提前失败并清理进程（不再白跑 45 分钟）。
  模板 `assets/templates/异环-进入游戏.png` 在真实标题页帧上峰值 0.9988 @(960,933)，
  OCR 兜底 0.792 @(960,932)。
- **回归**：`tests/suite_nte_ensure_main_20261029.py`（未运行放行/标题页点击/
  按钮不消失失败/已在主界面零点击/停止/点击异常/默认配置/控制器接线/模板存在）。
- **注意**：`post_launch_ocr_flow` 仍保持本地空值（用户配置），本次兜底不依赖它。

### 为什么 OneDragon 自己的恶名狩猎「从来没跑成」（2026-11-01 排查）

复盘记录：「我明明启用了，但一次都没成功跑过」。实测日志（`.log/log.txt` 11:43）：

```
节点 开始恶名狩猎 -> 查找下一条计划 返回状态 本轮计划已完成
节点 查找下一条计划 -> 点击奖励入口 返回状态 奖励入口
节点 点击奖励入口 -> 全部领取 返回状态 未找到 全部领取   ×3
指令[ 恶名狩猎 ] 执行成功 返回状态 大世界-普通
```

- **根因**：`config/01/one_dragon/notorious_hunt.yml` 里 `run_times: 3 / plan_times: 3 / loop: false`。
  OneDragon 有**两个次数**，只有一个按周重置：
  - `app_run_record/notorious_hunt.yml` 的 `left_times`（游戏内剩余奖励）→ `AppRunRecordPeriod.WEEKLY`，
    周一 04:00 回 3；
  - `config` 里 `plan.run_times`（该计划已执行次数）→ **不按周重置**，只有 `loop: true` 时
    `reset_plans()` 才会把它减回去（`notorious_hunt_app.py::find_next_plan`）。
  所以第一周打满 3 次后 `run_times=3`，之后每周 `left_times` 刷回 3、应用照常被调度，
  但 `all_plan_finished()` 立刻判「本轮计划已完成」，直接跳到领奖。
  **修法**：GUI「恶名狩猎 → 循环执行」打开（= `loop: true`），或手动把 `run_times` 改回 0。
- **次要问题**：`claim_all` 节点没设失败语义，「全部领取」OCR 找不到也照样报 `执行成功`，
  领奖失败被吞掉（`screen_info/notorious_hunt.yml` 的「全部领取」是 `text: 全部领取` 纯 OCR，
  在灰色/已领状态下认不出）。
- **定案（2026-11-01）**：OneDragon 的这个应用已在 `config/01/one_dragon/_group.yml` 里
  `notorious_hunt: enabled: false`，改用本项目的 `ZZZ_NOTORIOUS_HUNT`。
  **注意 OneDragon 的 `run_times` 坑没动**：将来若重新启用，必须同时打开「循环执行」。
- **决定反转（2026-11-11，定案「恶名狩猎交给 zzz 一条龙，你别研究了」）**：
  上一条作废。核查 `<DownRoot>\ZZZ\ZenlessZoneZero-OneDragon` 现状——
  `config/01/one_dragon/_group.yml` 的 `notorious_hunt: enabled: true`、
  `notorious_hunt.yml` 的 `loop: true`（`run_times` 坑已避开）、
  `config/01/app_run_record/notorious_hunt.yml` 记录 `left_times: 0 / dt: 20261109 / 11-09 22:00`，
  即一条龙本周已接管并打满 3 次。本项目自研周常是重复执行且天天失败
  （11-11 08:48「没看到 boss 列表」），**整段停用，不再排查/修复该流程**。
  落地：`flow_configs.json` 与 `flow_configs.example.json` 的
  `ZZZ_NOTORIOUS_HUNT.enabled=false`（附 `_comment_disabled` 说明）；
  `task_batch_runner._run_pending_weekly_flow` 在 `is_weekly_flow_done` 之前加
  `enabled` 短路（照月商店范式）——否则 `run_flow` 返回「流程已禁用」会被计成失败，
  每批次塞一条 ❌ 并反复重试；写入本周 `weekly_flow:ZZZ_NOTORIOUS_HUNT=2026-W46`
  让运行中的旧 GUI 立即静默（与一条龙 11-09 已完成的事实一致）。
  `runtime/zzz_notorious_hunt.py`、`foreground_flow_runner` 的 action 及既有测试**保留不删**，
  把 `enabled` 改回 true 即可切回；OneDragon 侧的体力计划「深度追猎」不受影响。
  回归 `tests/suite_weekly_flow_disabled_20261111.py`。

### 2026-11-02 失败复盘（11 个 failed → 逐条定性 + 5 处修复）

当日 `daily_progress` 统计：success 22 / already 6 / pending 6 / skipped 2 / **failed 11**。
**11 个失败里只有 4 个是"当天新坏"的**，其余是存量问题（1 个还是假的）。

| 任务 | 真因 | 定性 |
|---|---|---|
| zzz「等待大世界画面」 | OneDragon 日志里它 12:12:25~32 连挂 6 次「未到达大世界」，12:12:33 **执行成功（大世界-普通）**；解析器只扫「执行失败」行 → 把重试中间态当成最终结果 | **假失败，连报 14 天（10-20~11-02）** |
| zzz「迷失之地-邦布商店/层间移动/迷失之地/执行应用组」 | 12:29:27 OneDragon 抛 `RuntimeError('游戏窗口未就绪')`（pc_controller_base.py:172 截图失败） | 真失败 |
| baijing enter_game | 启动器「开始游戏」模板+OCR 双失配，14 次重试 61s 全败 | 真失败（10-22/10-23 同款，老毛病复发） |
| wuwa script_ok-ww | 游戏窗口 120s 没就绪 → 脚本空跑 30 分 8 秒 → 判「超时」 | 真失败 |
| nikki script_whimbox | **复用了上一个游戏（鸣潮）的残留窗口** HWND=6491822（PID 15492，标题='鸣潮'），把鸣潮启动器的「进入游戏」当暖暖的点了 | 真失败（跨游戏串窗口） |
| CJFlow | 客户端自动更新弹「检测到新版本 V2.8.7」挡住登录界面 | 真失败（客户端侧） |
| WoolFlow MINIMAX | UI 步骤 1~4 全中（点「签到得」@182,958），但 api 日志只有 `signin/config`+`signin/status`，**没有 `signin/claim`** → 点击没被应用接收 | 真失败（老毛病复发） |

**已修 5 处（回归 `tests/suite_failures_20261102.py`）**：
1. **ZZZ 解析器假失败**（`services/zzz_daily_parser.py`）：通用失败收录改为「同一任务**最后一次**
   执行成功/失败」为准。重试后成功的任务不再上失败卡；全程真失败的照旧报 failed。
   用真实 OneDragon 日志复验：「等待大世界画面」已从失败列表消失。
2. **窗口归属校验**（`runtime/foreground_flow_runner.py`）：`GENERIC_LAUNCHER_PROCESS_NAMES`
   （launcher.exe / launcher_main.exe / client.exe / game.exe / start.exe / update.exe / krlauncher.exe）
   是**多游戏通用启动器名**，这类进程名命中时**必须再核对窗口标题**才认这个窗口
   （`_is_window_owned`）。游戏专属进程名（xstarter.exe / X6Game-Win64-Shipping.exe 等）本身即归属证据。
   → 暖暖不会再接管鸣潮启动器窗口。**注意 `launcher.exe`/`launcher_main.exe` 千万别当"专属名"**。
3. **鸣潮提前止损**（`runtime/automation_controller.py::_wait_game_window_ready`）：三态返回
   （True=就绪 / False=用户停止 / None=超时未就绪），调用点按 `is None` 不拉脚本，
   **不再空跑 30 分钟**。只有鸣潮配了 `wait_game_window_before_script`。
   **2026-11-02 18:xx 二次修正（17:54 误杀正在加载的游戏）**：
   - 120s → **300s**（`settings/defaults.py` + 本机 `app_config.json`）。实测鸣潮从
     「进入游戏」到窗口出现约 **43s**（18:34:14 开始等 → 18:34:57 窗口出现 → 18:34:59 拉 ok-ww）。
   - 判据放宽：**只要看到过任意可见窗口就放行**（加载中切分辨率会让 rect 每轮都变，
     旧逻辑的「连续 2 轮完全不变」会一直判不稳定）；窗口按**进程树 PID** 匹配（UE 窗口可能由子进程持有）。
   - 新增每 15s 诊断日志（进程数/窗口数/最大面积），下次超时看日志就知道卡在哪。
   - **超时不再杀游戏进程**：用户可能正看着加载画面；只拒绝拉脚本，游戏留给下一轮/用户。
   - 教训：`execute_task` 开头本来就会「终止已有游戏进程」，所以让用户「先手动进主世界再跑」
     **没有意义**——程序会把游戏杀掉重来。要么自动等够，要么别跑。
   - 回归 `tests/suite_wuwa_window_wait_20261102.py`（稳定即走/加载抖动放行/小窗口放行/
     从未出现窗口→None/进程退出→None/用户停止/子进程窗口/默认值+失败不杀）。
4. **失败必留证据**（`runtime/flow_diagnostics.py::record_failure`）：原来 `save_image and hwnd`
   才截图，**启动器级失败（还没有窗口句柄）一条图都没有**（11-02 白荆失败就是如此，事后完全看不出
   启动器长什么样）。改成没有 hwnd 时抓**全屏**；给了 hwnd 但窗口已关/最小化仍不退化成全屏
   （避免把用户桌面存进证据目录）。白荆侧新增 `_record_baijing_flow_failure` 把启动器/进游戏阶段
   失败写进 flow_failures，启动器按钮等待 60s → **120s**。
5. **薅羊毛 MINIMAX 判据**（`runtime/wool_claim_logs.py`）：末步日志核验现在能区分
   「日志没落盘」与「**卡片打开但没有 signin/claim**（点击没生效）」，并在核验失败时**自动重新定位
   再点一次**「签到得」（`_click_minimax_sign_button`）。失败文案要直说"点击没被应用接收"。

   **根因已锁定（2026-11-02 18:31 实测确认）**：
   - **已证实**：15:10 自动化那次，api 日志里有 `signin/config`+`signin/status`（卡片确实打开了），
     **一个 `signin/claim` 都没有**；而 **17:08:30 用户手动点同一个按钮，claim 成功发出**。
     坐标没错（OCR 框 (140,948)-(225,968)，点击 (182,958) 正在文字正中）→
     **人点得动、程序点不动**。
   - **公告弹窗的真相**：实机实测「**没再弹，但能看到有更新**」（左上角常驻「更新」角标）。
     → 公告只在**更新后第一次启动**弹一次，不是每次都弹；
       15:10 恰好是更新后首次启动 → 弹窗在场 → 合成点击被吞；
       17:05 重开后弹窗不再出现 → 手动点击成功。
     **用户的直觉「关掉重开就能避免」是对的**（对"一次性公告"成立，对"服务端每次下发"不成立）。
   - **所以修法**：新增动作 `wool_dismiss_update`（`runtime/wool_claim_logs.py::
     dismiss_minimax_update_popup`），**接成 MINIMAX 流程的第一步**（`flow_configs.json`
     与 `flow_configs.example.json` 同步），签到前先把「更新已来」公告关掉（先 ESC，
     不行就按「更新已来」标题 + 偏移点 X：实测标题中心 (699,411)、X 在 (1333,349)，
     全屏 1936x1048 → 偏移 frac (+0.327,-0.059)）。没弹窗就算成功（`optional_if_missing`）。
   - 另外三层通用兜底（与根因无关，防所有可能性）：点击前 `_focus_window` 提前台
     （窗口不在前台时第一次点击只会激活窗口）；点两个候选位（文字中心 + 左侧 18px 硬币图标位）；
     末步日志核验失败时自动重试点击一次 + 读 UI「今日已签到」。
    - **遗留的流程缺陷**：步骤1~3 是"假成功"——签到面板本来就是上次会话恢复打开的，
      这几步只是"找到本来就可见的东西"，没有校验状态变化。仓库早就有规矩
      「optional 点击后必须有非 optional 验证」，MINIMAX 这条链只靠末步一个 30s 窗口兜。
    - **2026-11-26 #513：新版公告弹窗 X 点不动 + 多窗口遮挡**（21:02 失败，截图
      `20261126_210232_MINIMAX_日志确认签到_ocr.jpg`）：
      - **X 点不动的根因**：弹窗是固定像素尺寸的模态卡，旧逻辑把 X 偏移按**窗宽比例**
        外推，窗口非最大化时差 ~90px——算出 (1234,341)，OCR 的 × 字形实际在 ≈(1325,343)，
        点到弹窗空白处 → 模态遮罩吞掉「签到得400」点击 → api 日志零 signin/claim。
        **X 必须用「标题中心 + 固定像素偏移 (+634,-62)」**（2026-11-02 全屏实测
        X(1333,349) - 标题中心(699,411)），窗宽比例外推降级为兜底；
      - **OCR ×/X 字形候选**：标题右侧 250px 外、竖直 ±90px 内、conf ≥0.4（实测 0.55），
        竖直窗口太小会把窗口标题栏的关闭 ×（dy≈-300）误收进来，必须卡死；
      - **dismiss 三段式**：ESC → X 候选位（OCR 字形 / 固定像素偏移 / 比例外推）
        逐个点击、**每次点击后 OCR 复核弹窗真的消失** → 「立即体验」CTA（弹窗底部
        通栏按钮，OCR 定位最高置信度）最后兜底；动手前先 `_focus_window`——wool 批量
        并行时 qoder 等窗口可能压在上面，ESC 会发进别的程序、点击会落在遮挡窗口上；
      - **自愈重试点改强制置顶闭环**（`_click_minimax_sign_button`）：当晚 qoder 窗口
        压住按钮区域，前台校验过了、点击点归属却是别的窗口（遮挡窗口浮在目标之上，
        `_focus_window` 的 TOPMOST→NOTOPMOST 舞步压不过同样置顶的窗口）→ 点击防护
        两次拒绝、一个输入都没发出去。改法：聚焦 → `_foreground_click_block_reason`
        校验 → 被挡**保留 TOPMOST**（不走舞步）再校验（最多 3 次）→ 通过才发点击，
        收尾（含放弃路径）必撤 TOPMOST；换算后出窗的坐标整组丢弃（当晚出现过
        窗口内坐标 (-130,814) 的无效点）；
      - 回归 `tests/suite_minimax_dismiss_cta_20261126.py`（已登记 CI）：CTA 兑底链 /
        字形一次点掉 / 无弹窗零点击 / 一直被挡零输入 / 置顶后两处点击 / 出窗坐标丢弃
        等 7 组。当晚 23:03 用户选择不跑实机，实机验证由次日批次承担。
     - **2026-12-04 #652：第三次复发，病根是"只认标题"**（截图
       `20261204_113054_MINIMAX_日志确认签到_ocr.jpg`，链路与上面完全一致：遮罩吞点击、
       api 日志零 claim、末步日志核验失败；这已是 `flow_failures` 里同一步的第 3 条——
       11-11 #272、11-26 #513、12-04 #652）：
       - 公告文案换成了「M4 首发上线：原生适配，定义极致效率。」，旧 `_find_title` 只认
         「更新已来」→ 函数第一行 `return False`，**压根没进关闭流程**；且第一步
         11:30:01 扫不到（公告卡比启动 11:29:46 晚 ~19s 才渲染），11:30:12 起就在场；
       - **别再按标题定 X**：两版卡面的「标题→X」偏移不同（旧版 +634,-62、新版
         +567,-79），按老偏移点会落到卡片外 ~78px——和 #513 的"比例外推差 90px"同类错误。
         稳定的是「立即体验」→X：两版实测 (+513,-378) / (+520,-397)，统一取 (+517,-388)；
       - 检测口径改成 **CTA「立即体验」为锚点 + 必须落在窗口中部**（x 20~85%、y 15~92%；
         左下角签到卡在 9%/90%，页面宣传位不在中带）。X 用 CTA 偏移外推，外推前先在
         预测点附近 180x140 小区域再 OCR 一次抠「×」（整窗 OCR 常漏这种 12px 图标，
         那帧只认到顶部横幅的「升级套餐×」）；标题路径降为兑底；
       - `verify_minimax` 进场先兜一次弹窗并**立刻补点**（不再干等半程超时 15s）；
         失败文案纠正「signin/status = 卡片已打开」的误导（该请求启动即拉，不能当证据）；
       - 关弹窗步加 `wait_sec=8`（`wool_dismiss_update` 会按它轮询等公告卡渲染）；
       - 离线用 #652 的真实 OCR 帧回放：锚点命中 CTA(807,717) → 外推 X(1324,329)，
         与截图实测 ×(1327,320) 差 9px（仍在图标内）；
       - 回归 `tests/suite_minimax_announcement_20261204.py`（已登记 CI，8 组，含
         「顶部横幅『升级套餐×』不许点」「CTA 不在中带不算弹窗」两条反例）。
        - **2026-12-04 晚：改由通用 overlay_guard 驱动，私有实现只留薄封装**（同一天
          第三次复发后的结构性收口，定案"MINIMAX 改用通用函数"）：
          - 病根不在"X 点不准"，在**私有实现 + 单文案门**：11-02 建函数时同一处就写了三候选
            元组 _UPDATE_POPUP_TEXTS 却只用其中「更新已来」一个；11-26 加上「立即体验」CTA
            兜底常量，但前置判定仍是单标题 → 12-04 文案一换直接 return False。改文案 = 复发，
            已经发生三次（#272 / #513 / #652）。
          - flow_configs 的 MINIMAX.overlay_guard 接管全部语义：texts（立即体验 + 三个标题
            候选）、require: 1、band（x 20~85%、y 15~92%，排除页头「升级套餐×」横幅与左下角
            签到卡）、actions（ESC → anchor_click 按 CTA 偏移 (517,-388) 点 X → anchor_click
            按标题偏移 (634,-62) 点 X → click_frac 0.685/0.305 兜底）、settle_sec、max_dismiss。
            dismiss_minimax_update_popup 只做三件事：等卡片渲染（wait_sec 轮询特征）、聚焦、
            调 _dismiss_flow_overlay（动作后重扫复核由通用层统一提供）。
          - 通用层配套：_overlay_signature_hits(band=...) 区域闸；新动作 anchor_click（锚点
            文字 + 像素偏移 + 预测点附近 180x140 小区域字形精修，找不到字形才点外推点）。
          - **启动后才弹的第三方窗口**：dismiss_blocking_popups 只在批次启动前跑一次，12-04 的
            公告卡 11:30:12 才渲染（启动 11:29:46），启动前那一眼永远错过。新增
            _dismiss_external_popups：每步骤开始前按 popup_dismiss.recheck_sec（默认 20s）节流
            复检；规则命中当前流程自己驱动的应用（window_title_keywords / window_process_names）
            自动跳过，绝不在 MINIMAX 流程里最小化 MiniMax Code。
          - 回归：重写 suite_minimax_dismiss_cta_20261126（薄封装接线 + guard 同构 + wait_sec
            轮询）、suite_minimax_announcement_20261204（band 闸 / anchor_click 精修与偏移 /
            出窗丢弃），新增 suite_popup_dismiss_recheck_20261204（节流 / 自伤闸 / 配置未开的
            零开销）。历史断言"点击用窗口内坐标"改锚到 runner 的 _run_anchor_click（换算已随
            动作搬走）。

**已排除的误判（别再重复踩）**：
- **白荆启动器模板没坏**。用 2026-11-02 的启动器截图（`data/artifacts/ref_baijing_launcher_20261102.png`，
  1304x723）实测：旧模板 `assets/templates/白荆回廊-开始游戏.png` 在 **scale=1.0 匹配分 1.000**，位置 (1083,665)。
  模板、界面、分辨率**都没问题** → 11-02 失败是**运行时那 60s 里启动器还没渲染出来**（或被别的东西盖住），
  不是"界面改版"。**别再去重裁模板**，要修的是等待时长 + 失败取证。
- **自塑尘脂是崩铁的道具**，不是原神。出现在 `HSR_MONTHLY` 第 3 步（`runtime/hsr_resin_craft.py`：
  背包 B→贵重物→第一行第 5 格自塑尘脂→万能合成机）；原神月度是星尘兑换。
- **有猫兑换 11-02 不需要补跑**：11-01 05:01 那次一条龙已经买完（`monthly success 已购买 11 件：
  同调线索×5、一刹闪回×5、心迹`），月度 meta `monthly_sequence:baijing_cat_exchange=2026-11` 已写。
- **重聚 CJ 的更新**：用户 2026-11-02 手动处理过 —— 点「自动更新」→ 下载 → 删旧 exe → 起新 exe。
  自动化侧目前只能识别到更新公告页（步骤1 连着重试 3 次失败）；要自动化需等客户端更新完再跑。
- **旧版本 exe 删除失败会在流程结束后重试**（2026-12-23）：`flow_exe_paths.CJ` 通配符按 mtime 取最新，
  目录里历次残留的 `重聚脱机巅峰【x.y.z】.exe` 会被 `_delete_old_script_exe` 尽力删除；11-14 换血启动
  失败（WinError 32）根本没走到删除、11-29 删除 WinError 5 只记 warning，导致 2.8.9/2.9.1 长期残留。
  现在换血启动新 exe 前先登记 `pending_old_script_exes`，删除成功才摘除，`run_flow` 的 `finally`
  （进程清理之后）最多重试 3 次×1s，仍失败只记 warning 不改流程结论。回归
  `tests/suite_cj_script_update_20261107.py` [3]。
- **重聚 CJ「一键刷任务」点完必须验开打**（2026-12-06 实机）：第 7 步
  `confirm_type=none` 只保证模板/OCR 找到按钮并发出点击，CJ 流程到这一步就结束，
  点空也报成功（18:24 截图任务表空、`剩余：/10` 无数字仍算成功）。成功帧
  （19:34）工具左下日志面板会新增「开始匹配 / 匹配成功 / 即将(即)进入战斗」；
  现在第 8 步「确认开打」`wait_template` 只盯日志面板
  `ocr_region_frac=[0.04,0.67,0.66,0.86]`，30s 无任一特征就
  `on_fail=retry_prev` 回退重点「一键刷任务」。别把判据扩到任务表/状态栏，
  也别拿上面的「一键领取」当开打证据（流程根本不点它）。
  回归 `tests/suite_cj_start_verify_20261206.py`。

### 2026-11-02 晚：三处「月商店/周店没买成」的根因与修法

**先说清楚 11-02 当天的事实**（DB + 日志实查，别再当成"跑了只是没买"）：
- 白荆**月度有猫兑换 11-01 已买完**（meta `monthly_sequence:baijing_cat_exchange=2026-11`）；
  白荆**每周商店购买没买**——标记停在 `2026-W44`（实际买于 10-26 周一），周口径是
  `%G-W%V`，11-02 是 **W45** → 本周该重买，白荆当天三次一条龙都卡在启动器，没进游戏。
- 崩铁/绝区零/原神/异环/暖暖的 11 月月商店**全都没成**
  （`is_monthly_flow_done` 四项全 False，暖暖两个 marker 为 None）。

**坑 1：月流程只在「该游戏当天在批次里」时触发（已修）**
- 实锤：10:18 那批跑到原神时被 GUI 中途退出打断，11:20 / 17:26 两批都没带原神 →
  `GENSHIN_MONTHLY` 一次都没触发，11 月星尘兑换到月底都没买。
  **原神当天在进度里有记录，是因为米游社签到（`run_startup_sign_tasks`）跟批次 app 列表无关，
  跟月流程无关**——别拿"进度里有原神"推断月商店跑过。
- 修法（`runtime/task_batch_runner.py`）：批次收尾 `_sweep_pending_monthly_flows()` 把
  **当天没进批次、但本月还没买**的月商店补跑一遍（`_MONTHLY_CHECKED` 记录本批次已查过的，
  不重复启动客户端；已买过的只读一次标记返回）。「月初自动随日常跑」从此不依赖用户每次都勾上那个游戏。

**坑 2：月商店只做一次整窗 OCR，长列表页必然静默漏买（已修）**
- 实锤：崩铁余烬兑换页同屏只有 2~3 行商品，证据图
  `data/artifacts/monthly_shop/20261102_120641_余烬兑换_采购前.jpg` 可见「命运的足迹 /
  冒险记录 / 信用点 / 无生残刃…」，清单里的**星轨专票、星轨通票在折叠区以下** → 一次整窗
  OCR 看不到 → 被「看不到=已买过」吞掉 → 日志里两条 0/5，实际是**漏买**。
- 修法：`runtime/monthly_exchange.py::_scroll_find_item` —— 当前视图定位不到就往下翻页找，
  用**列表区域截图指纹**判断滚轮有没有生效（像素没变就停，别白等几轮 OCR）；找到后**不滚回去**
  （坐标马上要用来点击）；翻遍仍没有才滚回顶部——**一件都没买到时判失败（2026-11-08 收口），
  买到过才按已买过处理**。
  `zzz_monthly_shop._locate_item` 是拆出来的商品定位（模板 → OCR 商品名 两道，item 级
  point_frac 已废除），`_buy_once(..., scroll_finder=...)` 注入兜底；后勤商店 `zzz_shop_buy`
  不传 → 行为不变。
  step 可用 `item_scroll_search: false` 关掉（默认开）。

**坑 3：暖暖奇想日历链一断，晶石兑换 + 共鸣商店整段没买（已修）**
- 实锤：11-01 失败截图 `20261101_122627_NikkiLauncher_晶石兑换-入口.jpg` 显示**还停在
  奇迹之冠 hub 页** → 点「奇迹之冠搭配赛」没进去 → 左列「晶石兑换」入口（只在搭配赛页有）
  自然找不到 → 又因为回不到主界面 → **共鸣商店整段被跳过** → 两个每月清单一件没买。
- 修法（`runtime/nikki_calendar.py`）：
  1. 奇想日历页面判定把**标题「奇想日历」**也算特征（正文是艺术字，OCR 常认不出）。
     **2026-11-03 修正**：11-02 的「ESC 收起 → 再按 L」在 11-03 实盘全失败——主世界里
     ESC 会打开暂停菜单，菜单盖着时 L 完全无效。现改为**优先点右上角「奇想日历」图标**
     （`CALENDAR_ICON_POINT=(0.802,0.061)`，ref_nikki_main_20261101.png 实测；鼠标点击
     不受输入法/键盘焦点影响），OCR 命中标签时按标签位置上移 0.035 窗高；图标点不到
     再退回按 L，每次失败后先 `_dismiss_continue_screens()` 收奖励页再复检。
  2. 点「奇迹之冠搭配赛」最多重试 3 次（`CROWN_PAIR_CLICK_ATTEMPTS`），每次重新 OCR 取位置；
     还进不去就 `_leave_crown_hub()` 点左上角返回箭头退出 hub（全屏 overlay，ESC 关不掉）。
      **点击目标不是文字（2026-11-02 实测）**：「奇迹之冠搭配赛」文字本身点不动，
     真正可点的是文字**左上方**的多边形玻璃碎片（实机复盘「哪是右侧，难道不是左上方」）。
     `_pair_click_point()` 按 OCR 文字框偏移：右移 0.03 个字宽、上移 2.2 个字高
     （参考图实测文字框 (369,645)-(695,690)、文字中心 (531,667) → 亮白碎片重心
     (541,569)，像素 (247,247,250)）；box 缺失时退固定比例 (0.28,0.53)。
     回归里 hub 行改用真实 OCR 框 + 参考图像素采样，并模拟「点文字中心无效、
     点左上方碎片才进入」。
  3. 搭配赛页左列「晶石兑换」入口轮询 3 次再判失败（菜单渲染慢）。
  4. `_back_to_main_for_shop()`：ESC 回不去时先退出 hub 再回一次，**别让共鸣商店被整段跳过**。
  5. 2026-11-03：`_focus_and_press()` 按键前先 `_release_modifier_keys()`（Alt/Ctrl/Shift/Win），
     防止上次流程中断留下的修饰键把 L/H 变成组合键（"键盘摁上了"的表现）。

回归：`tests/suite_monthly_scroll_find_20261102.py`（翻页查找 6 组）、
`tests/suite_nikki_calendar_retry_20261102.py`（暖暖断链修复 9 组）、
`tests/suite_monthly_auto_schedule_20261101.py`（新增 [7b] 收尾补漏 3 组）；
`tests/suite_monthly_exchange_20261025.py` 要把新加的 `mx._scroll_find_item` mock 掉
（否则测试会真的移动鼠标滚轮）。

**陈旧回归（不是本次改动引入，stash 验证过）**：`data/artifacts/test_wool_claim_logs_20261024.py`
3 项（UI 兜底已从模板改 OCR、WorkBuddy 关进程策略 10-30 改过、`wool_verify_log` 分发已挪进
`_dispatch_step_action`）、`data/artifacts/test_flow_diagnostics_20261018.py` 1 项
（`ocr_results=ocr_failed` 变量名已变）。改断言或重写，别当成新 bug。

### 2026-11-04 月商店严格语义 + 邻卡守卫 + 失败可观测

- **当天事故链（先看证据再读修法）**：原神 08:29 纠缠之缘/相遇之缘各 1/5（浮层遮挡误判
  "已达上限"）却整步成功，`monthly_flow:GENSHIN_MONTHLY=2026-11` 已写库 → 本月不会补买
  （标记已备份清除，备份 `data/workflow.sqlite3.bak_20261104_marker`，下批自动补买）；
  崩铁 11:49 翻页空转 12 分钟（8 屏 × 25s OCR × 3 件）零购买，票类在折叠区、当时的 MD5
  校验被角标动画骗过 → 三项全部"按已购买处理"，步骤 2 报"完成"；自塑尘脂 12:02 首跑失败
  （比例坐标点歪）全程零日志零取证，批次无声跳到下一个游戏。
- **翻页校验 v2（像素平均差 + 熔断）**：`_list_thumb`（32x18 灰度像素列表）+ `_thumb_diff`
  平均差代替 MD5——真实滚动差 >10、动画噪声 <1（阈值 `SCROLL_DIFF_THRESHOLD=2.0`），
  连续 `SCROLL_STATIC_STREAK=2` 次不动即熔断；翻页内定位 OCR 从 25s 降到 6s
  （`_locate_item(..., ocr_timeout=)`）。翻遍了仍没找到会走 `_record_scroll_failure` 落
  flow_failures 证据（截图 + 当帧文字）。
- **diag 严格语义（"看不到≠已买过"收口，本次补上）**：`_scroll_find_item(..., diag=)` 把
  `effective_pages` / `scroll_verified_dead` 报给 `_buy_items`——翻页开着但**一屏都没滚成功**
  时，"看不到"判失败（"商品未找到且页面无法滚动"），**不写月度标记**、下批带证据重试；
  有效滚动 >0 且翻遍仍没有，还要看"有没有买到过"：买到过才维持"已买过"口径，一件没买到仍判
  失败（2026-11-08 收口）。滚轮对崩铁商城网格是否
  真有效仍未实机验证——下次实跑若报"页面无法滚动"，先看 flow_failures 的翻页取证截图再改
  （拖拽滚动/更大滚轮量都是候选，别盲改）。
- **`item_scroll_search` 各游戏口径**：HSR_MONTHLY 默认开（滚动条 + 折叠区实锤，吃严格
  语义）；**NTE 2026-11-08 起改 true**（质感骰子/三重钥匙 11-07 起不在迷迭兑换首屏，
  翻页定位走模板/OCR 是安全的）；GENSHIN / ZZZ 兑换步仍**显式 false**（单屏页或无折叠
  证据——这些页滚轮本来就不动，严格语义会每月假失败）。要给谁打开，先确认那个页面真能滚。
- **剩余读数邻卡守卫**：`_read_item_remaining(..., item_text=)` 要求商品自己的名字也出现
  在点击坐标附近（= 还是这张卡）才允许报"剩余 > 0"。崩铁商品到月上限**整卡消失**（08:47
  证据图：命运的足迹 2/2 后第一格空掉），点中邻卡时邻卡的「可兑换: 80/80」不得判
  NOT_FULL。实现注意："名字判定"与"徽标读取"是两个独立判断，别用一个 continue 把不含
  商品名的徽标行过滤掉（首版踩坑：徽标恒读不到、剩余恒 None）。
- **失败可观测（dispatch 层统一）**：`run_flow` 的 `if not dispatch_ok` 现在打
  `logger.error` + `_collect_failure_evidence(error=分支消息)`（截图 + OCR 标注落
  flow_failures）；消息含"用户停止"只留 info、不落库（手动停止不是故障，别污染失败报告）。
  `hsr_resin_craft.fail()` 失败先打日志再退主界面，`_select_precious_tab` / `_select_resin`
  的失败带坐标与等待时长——自塑尘脂下次失败能直接看出点歪在哪。
- **月商店结果进 runner 日志**：`_run_monthly_flow` 打 ✅/❌ 行、`_append_monthly_report`
  把报告行同步 `controller.logger`——以前成败只在邮件日报，11-03 那种静默失败日志无痕。
- 回归：`tests/suite_monthly_scroll_find_20261102.py`（+diag 三态 + 严格语义两组）、
  `tests/suite_monthly_shop_observability_20261104.py`（8 组：error 参数 / run_flow 失败
  取证 / 停止不落库 / 邻卡守卫 4 例 / _buy_once 行为 / 月度日志两处 / craft fail 日志）、
  `tests/suite_monthly_shop_buy_20261103.py`（mock 签名加 `item_text`）。全部 ALL PASS。

> AI生成
