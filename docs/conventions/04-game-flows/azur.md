# 蓝色星原：旅谣 — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义）。

## 现行口径

- 蓝色星原：旅谣：ok-ap 的 `DailyTask` 自带游戏启动与 `ensure_main`，GameAuto 直接跑
  `ok-ap.exe -t DailyTask --headless -e`，不再叠官方启动器前置；日报读
  `%TEMP%/ok-ap/一键日常/` 汇总。**必须写 `--headless` 不能写 `-h`**：
  ok-script 内部有两个 argparse 对 `-h` 语义打架——`ok/util/process.py` 是
  `add_help=False` + `-h/--headless`（认 `-h`），而 `ok/util/logger.py` 的
  `config_logger` 用默认 parser（`add_help=True`，`-h` 即 `--help`），且
  `parse_known_args(sys.argv)` 抢在任务解析前跑；`-h` 被后者消费就打印 usage
  后 `SystemExit(0)`，脚本在 import 阶段退、游戏永远没被拉起
  （2026-11-29 实跑 #550：GameAuto 空等 600s 记「启动超时」）。两侧都安全
  的只有长选项 `--headless`。另提供可选内建动作 `azur_enter_main`
  （`runtime/azur_promilia_launcher.py`）：移植 ok-ap v0.5.0 的已知子页 ESC、
  登录/确认/领奖弹窗恢复链，主世界图标连续 2 帧确认；模板复制自 ok-ap COCO
  标注并按标注 ROI 限位，点击/ESC 均走前台归属闸，领奖点底部安全区。该动作
  当前不接日常启动链，供蓝色星原自有流程/月商店复用。月商店 `AZUR_MONTHLY`
  （2026-11-29）：ESC → 商城 → 底部分类条向左拖一屏（`nav_drag`）→ 星轨兑换 →
  星轨回归页签 → 璀璨/析光忆痕各买满（纯粹忆痕不买，同日拍板，模板保留便于
  复开）；页签用「幻彩的灵粹/永耀之星辰」等
  专属商品做内容校验，弹窗先点 MAX 再「兑换」，以卡片「本月限购」剩余数归零
   为买满依据（`buy_mode=max`）；分类条/页签位置变化时只调 step 配置。
   **窗口口径（2026-12-02，#607/#620）**：进程存在 ≠ 窗口存在——月商店自拉游戏后
   `run_flow` 按启动 PID 抓到的常是引导期临时窗口，Unity 起真窗口/换进程承载时会
   把它关掉，句柄失效**不判死**：`azur_enter_main` 按 `AzurPromilia.exe` 进程名在
   预算内（step `window_refind_sec`，默认 120s）轮询重抓可见窗口继续恢复；进程
   持续缺席超过宽限（`window_process_grace_sec`，默认 15s）才判「游戏进程已退出」，
   进程在但窗口没出则等到预算耗尽报「等待游戏窗口超时」。配套
   `AZUR_MONTHLY.startup_wait_sec` 20→60s。回归：`suite_azur_window_refind_20261202`。
  **启动方式（2026-12-03 定案，必读）**：蓝原**必须经官方启动器 `1.0.2.2\launcher.exe`
  启动，禁止直拉游戏本体 `AzurPromilia_Game\AzurPromilia.exe`**。直拉只跑到 renderer
  初始化就打 `MJUnionSDK: game quitting`（Player.log 全长 393 行、从未进登录页），
  `azur_enter_main` 当场判「游戏进程已退出」——2026-12-03 11:41 / 21:05 两次月商店
  都栽在这。实现：flow 字段 `exe_from_official_launcher: AzurPromilia` 从
  `apps.AzurPromilia.official_launcher`（回落 `_discovery.official_launcher`）取启动器，
  **优先级高于 `exe_from_game`**；步骤链变成
  `click_template(启动游戏) → wait_process(AzurPromilia.exe, switch_window_to_process) →
  azur_enter_main → monthly_exchange`。启动器按钮文案「启动游戏」（繁中「啟動遊戲」），
  标 `optional_if_missing`（启动器记住登录时会直接进游戏，按钮可能不在场）。
  **两个坑**：①`window_process_names` **绝不能放 `launcher.exe`**——它是通用启动器名，
  `close_flow_processes` 的按名兜底会把本机其他游戏的启动器一起杀掉（2026-12-03 探针
  实锤误杀 5 个）；启动器窗口靠**启动 PID 快路径**定位，实测足够。②（2026-12-13 改回现行口径）
  `close_process_on_finish` / `close_process_on_fail` **必须为 `true`**：月商店跑成没跑成都得把游戏与官方启动器一起收掉。误杀风险的唯一来源是通用名进 `window_process_names`（现为且只允许 `AzurPromilia.exe`，按名兜底只认这份精确名单，见 `_comment_window_process_names`）；启动器那棵树由**本轮启动 PID** 兜底关，用户自己手开的窗口由 `close_reused_window=false`（默认）保护。
  （WuwaLauncher/NikkiLauncher 敢配 `window_process_names: [launcher.exe]` 是因为它们
  本来就要管理启动器生命周期，蓝原不是）。**历史（别改回去）**：2026-12-03 为防误杀把两个开关设成 `false`，代价是 12-12（18:14/18:46/20:38 三轮补跑）与 12-13（12:20 一轮）月商店跑完全程零关闭动作——`run_flow` 的 `close_on_exit = bool(cfg.get("close_process_on_finish", False))` 为 False 时 `finally` 连「已关闭流程进程树 / 按配置保留进程」两行日志都不打，`AzurPromilia.exe` 与 `launcher.exe` 一直留着。回归：`suite_azur_official_launcher_20261203`、`suite_periodic_close_switch_20261213`。
  **标题页兜底与空转熔断（2026-12-04，#651）**：换成官方启动器后游戏会停在标题页
  「开始旅程」，`azur_enter_main` 当时没有这条分支；而 `commission_check.png` 只有
  12×13，在标题页底部合规文字/动态背景上能刷出 0.83~1.06 的假阳性（用 #651 的取证帧
  复算真实得分只有 0.57），于是整个 900s 被认成「委托子页」狂按 ESC（标题页不吃 ESC）。
  现在恢复链是 `主世界(char_button 连续 2 帧) → 已知子页 → 弹窗 → 标题页(OCR 点「开始
  旅程/開始旅程/点击开始」) → ESC 兜底`，step 可配 `title_check: false` / `title_texts`。
  子页判定改为**连续两帧同位置（±8px）**才认领、>1 的掩膜退化分数直接丢，且
  `SUBPAGE_TEMPLATES` 里的 `page_threshold` 直接生效（旧的 `min(step, page)` 会把收紧
  的 0.90 压回 0.80）；连续 8 次 ESC（`stall_esc_limit`）画面变化像素 <5% 即判失败取证。
  `AZUR_MONTHLY` 步骤 3 超时同步 900s→240s。回归：`suite_azur_titlepage_20261204`。
  **星轨兑换三连败复盘（2026-12-06，#680 / 12-04 #661 / 12-05 #669，必读）**：
  三天都停在「璀璨忆痕 未买满 + 析光忆痕 商品未找到」，真因是**没钱**——账号星轨
  30、忆痕单价 90，卡片价格「90」是**红字**（可买的 10 是白字）。点「兑换」什么都
  不会发生，详情面板赖着不走，旧判据就报成「确认后弹窗未关」，日志完全看不出是
  余额不足；面板又盖住整片商品网格，第二件自然定位失败。四条修正：
  ① `afford_gate`：点商品**之前**按价格数字 OCR box 取色，红像素占比 ≥0.02（且顶部
  货币条数字确实 < 价格）就记「星轨余额不足（30 < 90）」并跳过，不点面板、不进兑换
  链路；红字与余额矛盾时以余额为准放行（宁可照买，不因认错色少买）；
  ② `confirm_verify_numbers`：蓝原「兑换」是详情面板常驻按钮，成交也不消失 →
  成交判据改成「本月限购数字变了」或「出现获得物品浮层」，旧的按钮消失口径对它
  永远失败；③ `item_panel_markers=[拥有数量]`：每件商品处理完（含失败）按 ESC 关面板，
  标记消失即收手，**没看到标记绝不按 ESC**（商店页按一次就退回主菜单）；
  ④ MAX：MIN/MAX 是同一颗灰圆按钮（灰度互匹 0.966），整窗模板会先命中 MIN，故
  `quantity_max_template` + `quantity_max_region_frac` 限定数量条右端；比例坐标按实测
  圆心改成 (0.746, 0.578)（旧 0.736/0.574 落在 MAX 圆外约 10px，等于空点）。
  回归：`suite_azur_monthly_20261129`（新增买不起门控/数字成交/面板收尾/摘要用例）。

## 一键日常弹窗守卫（「上限已满」，2026-12-21）

ok-ap 的 `claim_home`（`working/src/home/harvest.py`）是**白名单式**画面识别，只认升级弹窗、
收获页右上 X、家园页锚点三种画面。元素微粒存满后点家园「领取」，游戏先弹「**上限已满** /
部分元素微粒存储上限已满，是否仍要领取？ / 取消·确认」，循环里没有分支认识它，于是空等
20 秒（`10 + len(_CLAIM_FEATURES) * 5.0`，硬编码常量，不是账号配置）→
`TimeoutError: Loop time out.` → `HomeDailyTask` 抛异常 → 整轮「一键日常」中止。

实机证据：12-20 17:51 / 18:26、12-21 12:13 / 13:39 四轮全部只在 Home Daily 失败，report 写
`Unprocessed: Commission Daily, Daily Claim, Homestead orders, Update inventory`；13:39 那轮
0.2s 后 ok-ap 的 SkipDialogTask 补点了确认，收获页才弹出来（所以 `flow_failures` 里那张
截图是收获页，不是卡点画面）。上游 issue #41（2026-10-03 起）、#359（2026-12-20）同因至今
未修，v0.11.6 是当前最新且本地 `harvest.py` 与上游 HEAD blob 一致（`b94d8dc`），等更新等不到。

处置：`runtime/ap_popup_guard.py` 在监控阶段起一个守护线程，1.0s 轮询游戏窗口的按钮区（单轮区域 OCR 实测 0.39~0.52s，一个周期约 1.5s），
**三件套同时命中才动手**（标题含「上限已满」+ 整块文字的「取消」+ 整块文字的「确认」，且
确认在取消右侧、同一行），点确认后 1s 复查弹窗是否消失。

- 时间预算：区域 OCR 实测 0.39~0.52s/轮（1228×432），所以最坏 ~2s 内能点掉；但**必须 10s 内
  点掉**——点完 ok-ap 还要关收获页、领牧场、再关收获页（12-19 实测约 1.4s），拖到 18s 才点
  照样超时。
- 参数：冷却 8s、单次会话最多 3 次、非前台不点（防点到别的窗口）、OCR 抖动不判定不点。
  总开关 `automation_controller.AP_POPUP_GUARD_ENABLED`（置 False 即回到 12-21 之前）。
- 挂载点：`_monitor_game`（游戏进程起来之后）挂载，`execute_task` 的 finally 摘掉；游戏进程
  消失线程自己退出，不拖住收尾。
- 夹具：`tests/fixtures/ap_popup/` 4 张真弹窗（按守卫搜索区 rel=(0.18,0.30,0.82,0.70) 裁成
  1228×432）+ 1 张收获页反例；回归 `tests/suite_ap_popup_guard_20261221.py`。
- **未实机验证**：外部注入点击能否落到游戏窗口、点完 ok-ap 是否顺畅接上，还差一次真跑。
  「取消」分支也没实测——「确认后翻收获页」有 13:39 实证，「取消后直接回家园页」只是推断。

## 日常活跃度旁路读数（2026-12-24）

用户口径：「蓝原在领取日常的时候是多少活跃度？现在活跃没满也算成功，根本不知道。」
查证结论是**两侧都没有这个数**：

- ok-ap 的 `ClaimDailyTask` 进 `page_active` 后只按坐标点一次
  `active_daily_claim_task` + 一次 `active_daily_exclamation_mark`
  （`data/apps/ok-ap/working/logs/ok-script*.log` 2026-12-18/19/22/23/24 五天同形态），
  **没有任何 OCR 读数输出**；
- 本仓库只解析「一键日常」汇总（成功/失败/跳过），`is_all_success` 与活跃度无关。

顺带查出的第二个事实：**ok-ap 每天只领一条活跃任务 + 一个活跃宝箱**——同一帧里常有两行
「领取」，`active_daily_claim_task` 的点击 y 每天不同（172/236/508/644），但每次只点一次，
所以活跃度本来也领不满。这一版**只解决"看得见"**，"领不全"另议。

做法（只读，不点不管游戏）：

- `runtime/azur_promilia_activity_probe.py`：监控阶段起线程，0.8s 轮询游戏窗口左下角
  （rel=(0.16,0.86,0.34,0.98)）那块「60/100 日常活跃度」。挂载点
  `controller/monitor.py::_start_azur_activity_probe`（仅 `AzurPromilia`，经
  `TaskRun.attach` 登记，任务结束卸载；游戏进程消失线程自己退出）。总开关
  `automation_controller.AZUR_ACTIVITY_PROBE_ENABLED`。
- `services/azur_activity_record.py`：落盘 `data/azur_activity/<date_key>.json`
  （当天只记最大值 + 首末采样；4:00 分界；损坏/跨天/超龄一律读不到）。
- `services/ok_ap_daily_parser.py::attach_activity_task`：给日报补一行「日常活跃」。
  未满 → `pending` + `60/100（未满，差 40）`（**不是 failed**：该领的都领了，只是没刷满，
  不能因此重跑或把卡片染红）；满 100 → `success` + `已满`。有读数时 `progress_percent`
  用真实比例、`progress_source` 标这一行，免得卡片一边写"脚本 100%"一边写"未完成"。
  读不到就**不加占位行**。

判据来自实机截图实测（不是推测）：

- 1919×1079 截图按上面的 rel 裁出区域 `(307,928,345,129)`，喂仓库 onnxocr v6 引擎，
  实测输出 `['60'] ['日活跃度'] ['/100'] ['3小时51分钟']`，单轮 0.16~0.81s；
  整链（区域换算 → OCR → 判据）跑通读出 `60/100`；
- **数字、分母、标签是三块独立文本**，标签稳定被读成「日活跃度」（少「常」字），
  不能要求 `日常活跃度` 整串；分子取「分母左侧、同一行（行高容差 3% 窗高）的纯数字块」
  （OCR 有时把斜杠粘在分子上，如 `80/` + `/100`，纯数字判据允许尾随 `/`）；
- **周常活跃页签上限也是 100**：整块文本出现「周」就整帧放弃，绝不串成日常；
- 读不到就认不出（缺「日…活跃」标签、跨行错配、分母不是 /100 都返回 None），不猜。

刻意没做：不把「日常活跃」登记进 `KEY_PROGRESS_TASKS`（那会连带改完成判定、历史完成率
统计与「今日已完成跳过」），也不点任何按钮。回归
`tests/suite_azur_activity_probe_20261224.py`（23 组）。

### 2026-12-28 误报 `0/100` 复盘（分子块 `80/` 被丢）

用户拿 12-28 日报行（「已收工（1 项未完成：日常活跃）」+ 提醒 `0/100`）问
「真的领满 100 活跃了吗」。核对 12:00:58~12:01:03 日志里的区域 OCR 帧：

- `page_active` 刚打开时数字从 `0` 起跑动画，12:00:58 / 12:00:59 两帧都是 `0`，
  被探针当成首次读数落盘；
- 12:01:00 点领取后弹「获得」浮层，随后 12:01:01 那一帧 OCR 读到
  `80/` + `日活跃度` + `/100`（斜杠粘在分子块上）；旧分子判据 `^(\d{1,3})$`
  拒绝 `80/`，整帧返回 None，于是当天只留下动画起始的 `0/100`；
- 12:01:03 画面转到周常页（`周活跃度` / `0/100`），按周常过滤规则整帧放弃。

实际读数应为 **80/100（未满，差 20）**：ok-ap 汇总 5 项子任务全成功，但活跃度
只靠它每天那一次领取本来就不一定满。修复：分子正则接受尾随 `/`；
`data/azur_activity/2026-12-28.json` 按该帧 OCR 证据改为 80/100（保留 0→80 采样）；
回归套件补该实机帧用例。**注意**：动画起始的 `0` 仍会被当成读数落盘，若后续结算帧
一直没被 OCR 命中，当天仍可能停在 `0/100`——所以别只看首次读数，日志里要看有没有
领取后的更高读数（探针只保留最大值）。

## 活动提醒（2027-01-01 新增，已接活动提醒）

- **数据源**：`services/game_activities.py::fetch_azur_promilia`——客户端内置公告接口
  `POST https://prod-version-all-p3-cn.manjuu.com/version/client/v1_0/announce`，
  请求体 `{"zoneId":22,"serverId":3,"channel":"C000","buildPipe":1,"subChannel":"SC000"}`
  字段顺序固定；头部 `client_sign = sha256(请求体 JSON 原文 + launchSecret)`（launchSecret
  是客户端 resources.assets 内嵌常量 `abc123456`，不是账号凭据）。**参数必须整组带齐**：
  实测空 `subChannel` 少 2 条资讯，换 `serverId`/`channel`（`0`/`ob1.0`/`alpha_debug`）
  返回 `data={}`；接口 `code=0` 但缺 `infos` 视为失败（标 failed 而非 ok 0 条）。
- **范围**：只取 `tabId=0`（活动）且 `hide=false` 的公告（实测 18 条；tabId=1 是维护/
  处罚公告、2 是资讯）；标题以「商店上新」开头的只有折扣/在售时间，直接跳过；列表
  `endTime` 与正文截止不一定同口径，起止一律以正文「活动时间」为准。
- **正文**：`https://prod-patch-all-p3-cn.manjuu.com/` + `meta[0].content`（公开静态
  HTML，`&lt;mj ...&gt;` 转义富文本）；`_clean_azur_detail_text` 去标签/实体、去
  `<mj>` 标记、**剥掉 `（UTC+8）` 时区注记**（括号含数字，`_PAIR_SLASH` 的注记分组不认，
  不剥会整条匹配失败）。「开服后/版本维护后」起点由 `[^0-9]{0,6}` 吃掉、落当日 00:00；
  单篇正文失败只记 debug 跳过（宁缺毋滥）。
- **界面/缓存**：游戏名「蓝色星原：旅谣」，`source=azur_promilia_official` →
  「蓝色星原官方公告」；`ActivitiesView.qml` 的 `knownGameOrder`/搜索别名
  （蓝色星原/蓝原/azur/promilia/ok-ap）与 `SOURCE_LABELS` 同步；`fetch_all` 的
  `all_labels`/tasks 已纳入，48h 新鲜期按其他免风控源口径。回归：
  `tests/suite_game_activities_20261205.py [1f]`、`suite_activities_risk_cooldown_20261224.py`。

## 历史复盘

（本篇暂无历史复盘，以上为全部现行口径。）

> AI生成
