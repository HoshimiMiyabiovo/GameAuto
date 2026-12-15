# 终末地 — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

### 终末地战争回响三档：N 天周期流程（2026-12-12 接入，2026-12-15 扩残酷 3 星）

「战争回响」是赛季制轮换挑战：每 14 天轮换一期，每期固定三关，每关普通
（1 星）/困难（2 星）/残酷（3 星）三档，**首次达成各档星级分别发嵌晶玉**。
2026-12-15 用户口径更新：**三星（残酷）也打**，每关普通/困难/残酷各一次；
残酷未解锁或选不中时跳过该档（不盲打）。

**执行主体是 ok-ef 自定义任务，不是本项目的前台流程**：
- `working/src/tasks/onetime/WarEchoTask.py`（上游，只打困难一次）与
  仓库内规范版本 `tools/ok_ef_tasks/war_echo_both_task.py`（自定义「战争回响三档」，
  继承上游，普通/困难/残酷各一次；类名沿用 `WarEchoBothTask` 保调度 `-t` 契约；
  ok_tasks 升级免疫，但过去只存在本机不进版本库——2026-12-15 起仓库有规范文件，
  调度层到期执行前自动同步到 `working/ok_tasks/war_echo_both_task.py`，内容相同不重写）。
  上游 15 项判据已用
  实机截图逐项核对：13 项命中、星2 采样框压星偏左但重叠可用（find_color
  占比 >0.8）、奖牌兜底判定偏移失效但方向安全（星判定兜底，不影响）。
  三档任务的星1/星2 采样框按实机中心重标定（(0.126,0.158) / (0.155,0.158)
  附近 10px 框）；星3（残酷）2026-12-15 截图实测中心 ≈(0.1855,0.1645)@1919×1079，
  采样框 (0.1834,0.1585)-(0.1886,0.1677)，空心时框内白色占比 0。普通/残酷项选择
  均走 OCR 点词 + 青蓝选中条验证（残酷条实测 (0.0146,0.3892)-(0.0281,0.456)，
  取安全框 (0.016,0.400)-(0.026,0.448)；选不中则跳过该档，不盲打错难度；普通
  确认不了仍诚实失败并留取证）。
- **结果口径（2026-12-15）**：全部档位跑完后 `_on_activity_completed` 重新逐关
  进入详情页复核目标档位星级必须全部点亮，缺任何一档抛 `ActivityBattleError`；
  `run()` 末尾在日志落 `WarEchoBothTask:WarEchoResult:SUCCESS/FAIL`。
  根因：上游战斗失败/入口失败时可能只结束本档或不再抛出，且 ok-ef `-e` 单次任务
  无论成败都以 0 退出并打 `Successfully Executed Task`——2026-12-14 10:32 那轮
  日志已出现「未找到挑战触碰点/战斗未正常完成」，GameAuto 仍按「进程正常退出 +
  运行 ≥5 分钟」判 ✅ 成功并写了 14 天标记。
- 战斗走 ok-ef 内置 `auto_battle`：TaskExecutor 的 onetime 任务**绝对优先**
  （`next_task` 只要有 enabled 的 onetime 就不轮询 trigger），月咒轴等
  trigger 任务在战争回响运行期间不会被调度，无需手动禁用。
- 手动拉起：`ok-ef.exe -t WarEchoBothTask -e`（`-t` 按「任务名/类名/
  模块路径.类名」匹配，类名对任务列表排序免疫；数字索引是旧格式会随排序
  漂移，别用；`-e` = 跑完退出游戏和 app）。

**GameAuto 调度层（N 天周期流程，与月度/每周/版本周期同构）**：
- 门控：`background_template_runner.interval_flow_*`——`interval_flow:<KEY>`
  = 上次成功日期（YYYY-MM-DD），`interval_flow_due` 纯函数判
  「today - last ≥ N 天」；无记录/坏标记按到期（宁可多跑一次），时钟回拨
  保守跳过。≥N 天间隔的采样数学上不会漏掉任何一个轮换期。
- 映射：`task_batch_runner._INTERVAL_FLOW_BY_APP`
  = `ArknightsEndfield → (EF_WAR_ECHO, 终末地战争回响三档, 14, WarEchoDirect)`；
  执行走 `controller.execute_task(app_key, "WarEchoDirect")`（完整任务链：
  启动器+游戏+ok_script 日志监控+看门狗+按 PID 收尾），成功才写标记，
  失败不写、下次批次自动重试。
  成功判定新增结果复核 `_verify_interval_flow_result`：只认本次运行时间之后的
  `WarEchoBothTask:WarEchoResult:SUCCESS` 标记；FAIL 或未读到标记都判 ❌、不写
  14 天标记、下批重试。ok-ef 日志监控的 error_keywords 也加了 FAIL 标记，
  失败时可在任务运行中提前止损（`app_config.json` 本机配置 + `games/endfield.py`
  默认 `error_markers` 同步）。
- **WarEchoDirect 属于调度层专用方案 `periodic_launch_options`，不在
  `launcher_options` 里**（2026-12-13 摘出）：GUI「启动方式」下拉只读
  `launcher_options`，摘出后终末地那一行只剩日常一项。此前下拉里能选到它，
  选中即**顶替当天日常一条龙**（那一行只跑战争回响），结果还按常规任务链
  `record_script_run` 落库，而 `_is_game_script_done_today` 只按 game_key 判
  `script_` 任务是否全 success，可能把没跑过的当天日常记成「今日已完成」；
  同批里周期流程看到 14 天到期还会再跑一次（下拉路径不写
  `interval_flow` 标记）。`_select_launch_config` 在 `launcher_options`
  里找不到名字时再查 `periodic_launch_options`；`get_script_display_name`
  同口径取展示名。GUI 里没有手动按钮，要手动跑就按上面那条 `ok-ef.exe -t
  WarEchoBothTask -e` 直接拉。
- 接线三处（月度同款）：跳过「今日已完成」出口、日常跑完出口、批次收尾
  `_sweep_pending_interval_flows` 补漏（当天没进批次也要跑）。维护窗口顺延。
- **GUI 开关（2026-12-12，全部周期流程统一）**：`background_template_runner.
  is_periodic_flow_enabled(flow_key)` 三级回落——`app_config.periodic_flow_switches`
  显式配置（GUI「自动化」页「随日常自动执行」卡片写入）→ `flow_configs.enabled`
  （外部脚本接管语义，崩铁交三月七/恶名狩猎交 OneDragon 的既有口径）→ True。
  月度/每周/版本/N 天四层调度全部走这个统一入口（原先各自读 flow_configs 的
  三个检查已替换）。bridge 槽：`getPeriodicFlows`（列表含 11 条：月度 5 +
  ZZZ 后勤/邦布币 + 恶名狩猎 + 崩铁/鸣潮版本商店 + 战争回响三档）/
  `savePeriodicSwitches`（`update_config` 锁内原子写）/ `savePeriodicCloseSwitches`（2026-12-13：每行右侧「跑完关游戏」，一个开关同时写 `close_process_on_finish` + `close_process_on_fail`，同用 `FLOW_CONFIG_LOCK` 原子写本地 `flow_configs.json`；回显取 `close_process_on_finish`、读不到按 False，与 `run_flow` 里的代码默认一致）。`close_process_on_*` 此前只存在于 JSON 与代码默认值、GUI 完全看不到——2026-12-13 蓝原月商店两键都是 false、天天跑完留着游戏与官方启动器就是这条盲区的代价。QML 卡片抽成独立组件
  `components/PeriodicFlowSwitchesCard.qml`（数据由父传入、只发
  `switchesChanged` / `closeSwitchesChanged` 信号，可独立离屏测试；**QVariantList 元素值语义坑**：
  改元素属性不写回，切换必须整体重建数组再赋值，否则开关显示变了、payload
  还是旧状态）。关掉的流程调度层直接 None（不写 ❌ 不写标记），周期记录
  不受影响；重新打开后按标记正常补跑。
- 回归：`tests/suite_endfield_war_echo_20261212.py`（门控纯函数矩阵、
  标记读写、调度层打桩全链、三处接线锁、本机启动方案镜像——下拉只留日常 /
  WarEchoDirect 在 `periodic_launch_options`、跨仓库任务类名契约）+ `tests/suite_periodic_flow_switches_20261212.py`
  （三级回落、注册表 11 条、四层短路、bridge roundtrip、组件离屏渲染与
  setSwitch 信号、接线锚点）。同批把 `suite_monthly_auto_schedule_20261101`
  / `suite_hsr_version_shop_20261112` / `suite_weekly_flow_disabled_20261111`
  的 runner 桩补上 `stop_check=`（12-12 凌晨累积提交 b1a9ef9 加
  stop_check 后一直红的基线）并清理 ruff 存量 F401，三套本机直跑恢复 ALL PASS。
  调度套件统一经 `tests/isolate_periodic_switches.py` 在进程内剔除本机
  `app_config.periodic_flow_switches`，个人 GUI 开关不再短路段件里的 flow_configs
  打桩（2026-12-14：5 套件因此假红）。

## 历史复盘

（本篇暂无历史复盘，以上为全部现行口径。）

> AI生成
