# 终末地 — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

### 终末地战争回响两档：N 天周期流程（2026-12-12 接入）

「战争回响」是赛季制轮换挑战：每 14 天轮换一期，每期固定三关，每关普通
（1 星）/困难（2 星）/残酷（3 星）三档，**首次达成各档星级分别发嵌晶玉**。
用户口径：每关普通+困难各打一次（困难不自动算通过普通），残酷未解锁不打。

**执行主体是 ok-ef 上游自带任务，不是本项目的前台流程**：
- `working/src/tasks/onetime/WarEchoTask.py`（上游，只打困难一次）与
  本机 `working/ok_tasks/war_echo_both_task.py`（自定义「战争回响两档」，
  继承上游，普通+困难各一次；ok_tasks 升级免疫）。上游 15 项判据已用
  实机截图逐项核对：13 项命中、星2 采样框压星偏左但重叠可用（find_color
  占比 >0.8）、奖牌兜底判定偏移失效但方向安全（星判定兜底，不影响）。
  两档任务的星1/星2 采样框按实机中心重标定（(0.126,0.158) / (0.155,0.158)
  附近 10px 框）；普通项选择走 OCR 点词 + 青蓝选中条验证（选中条颜色是
  假设，实机不符会诚实失败并留取证，不盲打错难度）。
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
  = `ArknightsEndfield → (EF_WAR_ECHO, 终末地战争回响两档, 14, WarEchoDirect)`；
  执行走 `controller.execute_task(app_key, "WarEchoDirect")`（完整任务链：
  启动器+游戏+ok_script 日志监控+看门狗+按 PID 收尾），成功才写标记，
  失败不写、下次批次自动重试。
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
  ZZZ 后勤/邦布币 + 恶名狩猎 + 崩铁/鸣潮版本商店 + 战争回响两档）/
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
