# 终末地 — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

### 终末地物资调度全买：清空溢出调度券前的周末窗口（2026-12-26 接入）

**用户口径**：终末地主界面 Y 打开地区建设 → 点物资调度 →「稳定需求物资」里截图列出
的道具全买；武陵那两个字左边有「切换」，切到四号谷地后仍是物资调度，同样全买。
截图页面头顶显示「距离清空溢出调度券剩余 1 天」，卖场**每周一 04:00** 清空超出
上限的调度券并刷新每周商品（玩家口径的「每周日清空」，周日是最后一天）。

**执行主体是 ok-ef 自定义任务（升级免疫）**：
- 仓库规范版本 tools/ok_ef_tasks/material_dispatch_buy_all_task.py，类名
  MaterialDispatchBuyAllTask（任务名「物资调度全买」），继承上游 Common
  （ensure_main / to_model_area / plus_max / wait_pop_up），不继承
  RegionalBuildTask 的据点兑换/买卖货配置。类名是调度层 -t 契约，改名会断。
- 调度层到期执行前自动同步到 data/apps/ok-ef/working/ok_tasks/（同战争回响，
  内容相同不重写）；periodic_launch_options 加 MaterialDispatchDirect
  （ok-ef.exe -t MaterialDispatchBuyAllTask -e），不进 GUI「启动方式」下拉。
- 任务流程：ensure_main → 依次 **武陵 → 四号谷地**，to_model_area(area, 「物资调度」)
  （地区不对时自动点「切换」+ 确认，对应截图 8/9）→ 点「稳定需求物资」页签 →
  列表滚回顶 → 循环 OCR 当前视口卡片区：
  1. 命中「购物白名单」的商品名（默认按字面量；支持正则；正则全落空时用
     归一化 + 编辑距离 1 的模糊兜底）→ 点商品名打开购买弹窗；
  2. 在固定框 (0.825,0.793)-(0.851,0.843) 等 skip_dialog_confirm 模板
     （与上游 buy() 同框）→ plus_max() 点满数量 → 点确认 → wait_pop_up()
     等购买成功弹窗 → 等 UI 稳定 → 重扫；
  3. 同名多档折扣卡（如武陵刻写券 ×2、武陵精锻助剂 ×6）会**逐张买空**；商品
     卖空后游戏把卡片**原地置灰标「售罄 / 库存 0」**（名字仍在卡片区、仍命中白名单），
     同列卡片上方 [name_y-0.28H, name_y-0.06H] 读到「售罄」/「库存 0」证据的卡直接
     不进候选（`card_sold_out_evidence`，2026-12-27 #1073；按 14:59 实帧 onnxocr 坐标
     校准：名 y≈525..553、售罄戳 y≈397..435、库存 y≈300..331、行距 320px 不串行）；
     看到三字「已售罄」分区标题（OCR 容错 1 距；**只认带「已」的三字，卡片「售罄」戳
     不认**，防把卖空卡当分区标题导致假成功），或其上方已无目标，即停止本地区；
     视口底部滚不动（连续两次扫描指纹相同）也按到底处理；
  4. 点开卡片没出现确认购买按钮 → 关弹窗重扫，复核该卡售罄证据：有证据记跳过继续买
     同名下一档；读不到证据记「未能确认可购」也跳过继续试别的卡，但**地区收口时
     仍判 FAIL**（可能调度券不足，不把没买成当买完）；单地区跳过上限 60；
  5. 点「确认购买」后等成功弹窗分两段（2026-12-27 卡死复盘）：首段只等 2.5s——实测
     成交时弹窗最快 0.2s、最慢 1.9s 就出来，取证时机要留在点击后 2.5s，才捞得到只活
     2~3 秒的 toast；落空且**确认按钮仍在**就间隔 1s 原地**重点一次**再等 12s；按钮
     已消失则不盲点（防落到商店列表误开别的卡）。两次都不成交才记 outcome
     `not_purchased`：立即 `screenshot("untraded_<商品名>")` + 整屏 OCR 把游戏原话写进
     日志，然后**跳过这张继续买下一张**，地区收口时与「未能确认可购」一起计入 FAIL
     让下批重试。实况：19:11 蓄石秘剂、19:12 附术铁瓶都是点了既不弹成功窗、也不关
     购买弹窗、调度券一分没扣（前一瞬同坐标连成 5 笔），旧逻辑按一张卡判死整区，武陵
     剩 7 项 / 四号谷地剩 15 项直接没尝试；
  6. 只有两个地区都无剩余目标、无未确认可购卡、无未成交卡才 SUCCESS。
- 默认清单 = 2026-12-26 截图 28 项：武陵（武陵刻写券、正本补元汤剂、锦素炒饭、
  潘师傅蛋羹、陈皮拌笋、蓄石秘剂、洗灾秘剂、回响秘剂、武陵精锻助剂、
  新锐武陵探物器、新锐武陵罗盘、武陵塔晶探针）；四号谷地（谷地刻写券、附术铁瓶、
  雅各布的遗产、手撕虫肉、星融果冻、雾火之花、软骨饼干、新锐谷地探物器、
  新锐谷地罗盘、髓质相机、星门锁、冲浪大赛门票、耶尔什微风、浪潮海石、
  塞梦珂披巾、前沿瞭望）。**武陵「人文物产」不在截图里，默认不买**；要加进任务
  配置「购物白名单」（逗号分隔或列表，正则匹配；留空回退默认清单）。
- 截图存档：data/artifacts/ref_endfield_main_20261226.png、ref_endfield_wuling_region_20261226.png、
  ref_endfield_wuling_shop_20261226.png、ref_endfield_wuling_vouchers_crop_20261226.png、
  ref_endfield_wuling_industrial_crop_20261226.png、ref_endfield_buy_modal_20261226.png、
  ref_endfield_buy_success_20261226.png、ref_endfield_switch_region_modal_20261226.png、
  ref_endfield_switch_region_select_20261226.png、ref_endfield_valley4_region_20261226.png、
  ref_endfield_valley4_shop_20261226.png、ref_endfield_valley4_vouchers_crop_20261226.png、
  ref_endfield_valley4_industrial_humanity_crop_20261226.png。

**GameAuto 调度层（按清空周对齐，不是纯 N 天）**：
- 新模块 runtime/endfield_material_dispatch.py：next_reset_at(now) = 下一次
  周一 04:00（恰好 04:00 算下一期）；**采购窗口 = 清空前 48 小时**，即周六 04:00 →
  周一 04:00（用户周六 17:00 截图时距清空 34.5 小时，已在窗口内，下一批即可跑）。
  window_gate(now, done_identity) → (due, reason)；week_identity(now) = 本期
  清空日（周一日期）；成功后写 material_dispatch_week:EF_MATERIAL_DISPATCH =
  该日期，同一期再判跳过，跨期自动失效；失败/复核不过不写，下批重试。
- 调度接线：task_batch_runner._EXTRA_INTERVAL_FLOWS 给
  ArknightsEndfield 追加 ("EF_MATERIAL_DISPATCH", "终末地物资调度全买", 7,
  "MaterialDispatchDirect")；_INTERVAL_FLOW_BY_APP 主映射（战争回响）不变。
  _interval_entries_for 聚合主+附加，_append_interval_report 逐条执行；
  _interval_flow_due_now 对 EF_MATERIAL_DISPATCH 调
  endfield_material_dispatch.evaluate_gate，门控异常/返回 None 才回落 7 天口径。
  成功后同时写 interval_flow:EF_MATERIAL_DISPATCH 日期标记（周期巡检用）与本期标记。
- 结果复核：任务落 MaterialDispatchBuyAllTask:MaterialDispatchResult:SUCCESS/FAIL；
  _verify_interval_flow_result 只认本次运行时间之后的 SUCCESS，FAIL 或未读到标记
  都改判失败、不写任何标记（ok-ef 单次任务失败仍以 0 退出，不能只看进程退出）。
- 调度层专用单任务收口口径（2026-12-27，#1073 复盘）：WarEchoDirect /
  MaterialDispatchDirect 都是 ok-ef `-t <Task> -e` 单任务，不写日常报告，唯一收工
  凭据是结果标记。`_select_launch_config` 对 `periodic_launch_options` 选中的方案打
  `_periodic_direct=True`；`controller/monitor.py::daily_report_gate_applies` 据此
  跳过 `daily_parser` 日常报告门控（不再因「游戏退出 20s 无新报告」判
  `game_exited_unconfirmed`）；`_settle_task_result(periodic_direct=True)` 不按
  `MIN_RUN_TIME` 判过短、文案写「已收工（调度层单任务，结果由脚本结果标记复核）」，
  成败仍由 `_verify_interval_flow_result` 认 SUCCESS/FAIL。此前 12-24 战争回响实际
  SUCCESS 被同样误判失败、12-27 物资调度 FAIL 被归成「游戏退出但脚本未确认日常完成」。
- FAIL 标记提前识别：`games/endfield.py` 默认 `error_markers` + 本机 app_config
  `ok_script_log_monitor.error_keywords` 均含 `MaterialDispatchBuyAllTask:MaterialDispatchResult:FAIL`
  （与 `WarEchoBothTask:WarEchoResult:FAIL` 同款），命中即按 `script_error` 提前止损并
  取证；`_run_pending_interval_flow` 对失败运行再读一次本次结果标记，有 FAIL 时周期报告
  写成具体的「物资调度全买任务报告失败（仍有未买完的目标道具）」，不只写「脚本报错」。
- GUI：iter_periodic_flows() 自动收录（周期文案「每周」），「一条龙配置 → 随日常
  自动执行」卡片出现「终末地物资调度全买」开关；本机 periodic_flow_switches 已置
  EF_MATERIAL_DISPATCH: true。iter_periodic_flows 由 14 → 15 条。
- 回归：新增 tests/suite_endfield_material_dispatch_20261226.py（门控纯函数矩阵 /
  标记 / 调度执行+复核+禁用 / 结果标记 / 任务契约（默认清单 28 项、地区顺序、结果标记、
  已售罄等）/ 同步 / 注册表 / 启动方案），登记 CI；同步更新
  tests/suite_endfield_war_echo_20261212.py（附加流程与按周门控断言）、
  tests/suite_periodic_flow_switches_20261212.py（14→15 条及周期标签）。
  **未实机验证**——首次实跑按截图核对商品名 OCR、购买弹窗 skip_dialog_confirm
  与成功弹窗判定、售罄后卡片是否如期移入「已售罄」，以及 28 项目标买空后的日志
  MaterialDispatchBuyAllTask:MaterialDispatchResult:SUCCESS。


### ok-ef 自定义任务的插件化分发（2026-12-27，方案 C）

终末地面向 ok-ef 的自定义任务（物资调度全买 / 战争回响三档 / 可选月咒轴战斗）除了
「仓库 → `working/ok_tasks/` 裸 py 同步」，还打成一个 **ok-script 插件包**发到
GitHub Release：ok-ef 插件页填仓库地址即可安装，之后由 ok-ef 自己按 tag 比对版本、
提示更新（`ok/core/plugins.py` + `PluginTab` 定时自动检查；staged 更新重启生效）。

- **包 id 与清单**：`file_name = gameauto_endfield`（= ok-script 的解包目录
  `working/ok_import/<id>/` 名字，也是 `task_batch_runner.OK_EF_PLUGIN_ID` 常量）；
  `manifest.json` 另带 `script_name`、`version`、`tasks: [[模块名, 类名], ...]`。
  类名是调度层 `-t <类名>` 契约（`MaterialDispatchBuyAllTask` / `WarEchoBothTask`），改名会断。
- **打包**：`python tools/ok_ef_tasks/build_plugin.py --version 1.0.0`（`--check-only` 只校验、
  `--output-dir` 指定产物目录、`--with-moon-axis` 才把月咒轴打进包）；产物
  `gameauto_endfield-<version>.zip`，脚本按 ok-script 规则校验 manifest 并回读自检。
- **版本号口径**：必须能被 `ok/util/version.py::compare_versions` 解析——
  `1.0.0` / `v1.0.0` / `2026.12.27` 可以，`2026-12-27` 不行（连字符会被当 pre/post 分隔符），
  否则 ok-ef 判不出新旧、自动更新永远不触发。
- **发版走 GitHub Actions（方案 D，2026-12-27）**：`.github/workflows/okef-plugin-release.yml`
  在 `push: tags: v*`（或 `workflow_dispatch` 填 version）时自动出包 + 建 API Release 并挂
  `dist/*.zip`，用仓库自带 `GITHUB_TOKEN`（`permissions: contents: write`）——**本机零凭据、
  不需要装 gh**（本机实测 `gh` 不在 PATH、`C:\Program Files\GitHub CLI` 也不存在）。流程里
  「Build plugin package」先跑打包脚本自检（非法版本直接 exit 1，卡住不发版），
  「Verify package contents」再回读 zip 核 manifest 与任务文件，最后 `softprops/action-gh-release@v2`
  发布（rc/beta/alpha 自动标 prerelease，因为 ok-ef 的更新检查优先挑非 prerelease 资产），
  并用 `actions/upload-artifact` 留档。发版只需 `git tag v1.0.0 && git push origin v1.0.0`。
  资产名以 `.zip`/`.okscript` 结尾；**仓库必须公开**——`plugins.download_plugin()` 只校验
  `https`+`github.com`、`github_release_assets()` 也是匿名 GET，私有仓库一律 401/404。
- **方案 C 双轨（防双份加载）**：`task_batch_runner._ok_ef_plugin_folder()` 检测
  `working/ok_import/gameauto_endfield/manifest.json`（`file_name` 要对得上）；装了插件时
  `_sync_ok_ef_custom_task` **不写裸 py**、直接返回插件目录（调用方按「已就绪」处理、不告警），
  否则同一类名会被加载两份（插件 `tasks` 一次 + `ok_tasks/` 扫描一次）。没装插件则照旧同步，
  所以「装了 / 没装」两种机器都能跑。
- **月咒轴战斗（moon_axis_task.py）**：B 站 BV1oPJm6CEhu「YZ-月咒 祀x汤汤x诀x梨诺 懒人轴」
  逐句翻译的 `TriggerTask` 战斗轴（充能轴×3 + 爆发轴×1，角色名驱动不认站位，需游戏内把诀
  切智形态并禁用内置「自动战斗」）。**目前只在本机 `ok_tasks/`、不在版本库**，所以默认不进
  插件包；要发先把它收进 `tools/ok_ef_tasks/`，再加 `--with-moon-axis`。
- **回归**：`tests/suite_ok_ef_plugin_package_20261227.py`（manifest 规则 / 打包回读 /
  类名契约 / 版本口径 / 方案 C 检测与跳过写裸 py）。

### 终末地战争回响三档：按赛季轮换周门控（2026-12-12 接入，2026-12-15 扩残酷 3 星，2026-12-19 改按周对齐）

「战争回响」是赛季制轮换挑战：**每 7 天轮换一批**，每期固定三关，每关普通
（1 星）/困难（2 星）/残酷（3 星）三档，**首次达成各档星级分别发嵌晶玉**。
2026-12-15 用户口径更新：**三星（残酷）也打**，每关普通/困难/残酷各一次；
残酷未解锁或选不中时跳过该档（不盲打）。

> 轮换周期核实（2026-12-19）：森空岛 card/detail 里
> `warEchoes.seasons[0].weeks[0]` 的 `startTs → endTs` 是 **7 天**——游离赛季
> 「游离轮换Ⅲ」= 12-09 04:00 → 12-16 04:00；实机「警觉赛季」12-16 → 12-23 04:00
> 同样是 7 天（截图「距离下次轮换 3天18小时」对得上）。2026-12-12 接入时误记成
> 「每 14 天一期」，门控于是变成隔一周才打一次：12-14 那次成功打的是上一批，
> 12-16~12-23 这批整轮漏掉（用户 12-19 截图追问「这都要下次轮换了还不打呢」）。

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
  运行 ≥5 分钟」判 ✅ 成功并写了周期标记。
- 战斗走 ok-ef 内置 `auto_battle`：TaskExecutor 的 onetime 任务**绝对优先**
  （`next_task` 只要有 enabled 的 onetime 就不轮询 trigger），月咒轴等
  trigger 任务在战争回响运行期间不会被调度，无需手动禁用。
- 手动拉起：`ok-ef.exe -t WarEchoBothTask -e`（`-t` 按「任务名/类名/
  模块路径.类名」匹配，类名对任务列表排序免疫；数字索引是旧格式会随排序
  漂移，别用；`-e` = 跑完退出游戏和 app）。

**GameAuto 调度层（按赛季轮换周门控 + N 天兜底，与月度/每周/版本周期同构）**：
- **主门控（2026-12-19 起）**：`runtime/endfield_war_echo.evaluate_gate`。读森空岛
  card/detail 的 `warEchoes.seasons[0].weeks[0]`（当季当周）→ `star` /
  `dungeonGroups[].star` / `endTs`，判定顺序 **本周已打过 > 本周已满星 >
  本周已结束 > 距换批不足 20 分钟 > 该跑**。满星口径是每关 `star ≥ 3`
  （普通/困难/残酷），周上限 9；余量 20 分钟是给「跑一次约 10 分钟」留的保险，
  免得跑到一半被轮换清场、结算自检必然失败。
- 取数：实时接口优先（复用 `skendfield_sign.token`，与每日检查/抽卡同步同源），
  失败退 `data/cache/endfield_skland.json`（GUI 打开终末地页时写、24h 内有效）；
  两路都拿不到、或拿到的周 `endTs` 已过 → `evaluate_gate` 返回 None。
- 降级：None 时回落 `background_template_runner.interval_flow_*` 的
  `interval_flow:<KEY>` = 上次成功日期（YYYY-MM-DD），`interval_flow_due` 判
  「today - last ≥ N 天」；无记录/坏标记按到期（宁可多跑一次），时钟回拨保守
  跳过。`_INTERVAL_FLOW_BY_APP` 的 N 已从 14 改 **7**：7 天采样不会整轮漏
  （每个轮换周内必有一次），只是可能拖到换批前一天。
- 去重：成功后写 `war_echo_week:<KEY>` = `赛季名|周名|endTs`，本周再判直接跳过；
  换批后身份变化，自然重新参与调度。失败/复核不过不写任何标记，下批重试。
- 映射：`task_batch_runner._INTERVAL_FLOW_BY_APP`
  = `ArknightsEndfield → (EF_WAR_ECHO, 终末地战争回响三档, 7, WarEchoDirect)`；
  `_WEEK_GATED_INTERVAL_FLOWS` 决定走周门控还是纯 N 天。
  执行走 `controller.execute_task(app_key, "WarEchoDirect")`（完整任务链：
  启动器+游戏+ok_script 日志监控+看门狗+按 PID 收尾），成功才写标记，
  失败不写、下次批次自动重试。
  成功判定新增结果复核 `_verify_interval_flow_result`：只认本次运行时间之后的
  `WarEchoBothTask:WarEchoResult:SUCCESS` 标记；FAIL 或未读到标记都判 ❌、不写
  周标记与间隔标记、下批重试。ok-ef 日志监控的 error_keywords 也加了 FAIL 标记，
  失败时可在任务运行中提前止损（`app_config.json` 本机配置 + `games/endfield.py`
  默认 `error_markers` 同步）。
- **WarEchoDirect 属于调度层专用方案 `periodic_launch_options`，不在
  `launcher_options` 里**（2026-12-13 摘出）：GUI「启动方式」下拉只读
  `launcher_options`，摘出后终末地那一行只剩日常一项。2026-12-27 起周期流程点名的
  调度层单任务打 `_periodic_direct` 标，**不再走日常报告门控 / 最短时长判定**
  （收工凭据 = 本次 SUCCESS/FAIL 结果标记，见物资调度全买节「调度层专用单任务收口口径」）。
  此前下拉里能选到它，
  选中即**顶替当天日常一条龙**（那一行只跑战争回响），结果还按常规任务链
  `record_script_run` 落库，而 `_is_game_script_done_today` 只按 game_key 判
  `script_` 任务是否全 success，可能把没跑过的当天日常记成「今日已完成」；
  同批里周期流程看到周期到期还会再跑一次（下拉路径不写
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
  WarEchoDirect 在 `periodic_launch_options`、跨仓库任务类名契约；
  2026-12-19 增「轮换周」一组：`warEchoes` 周解析/身份/满星、判定顺序矩阵、
  周标记、实时与缓存两条取数路径及降级、调度层「满星不跑 / 本周打过不跑 /
  周门控优先于间隔 / 回落 7 天 / 门控异常不穿透」）+ `tests/suite_periodic_flow_switches_20261212.py`
  （三级回落、注册表 11 条、四层短路、bridge roundtrip、组件离屏渲染与
  setSwitch 信号、接线锚点；周期文案断言随 2026-12-19 改成「每周」）。
- 12-12 同批把 `suite_monthly_auto_schedule_20261101`
  / `suite_hsr_version_shop_20261112` / `suite_weekly_flow_disabled_20261111`
  的 runner 桩补上 `stop_check=`（12-12 凌晨累积提交 b1a9ef9 加
  stop_check 后一直红的基线）并清理 ruff 存量 F401，三套本机直跑恢复 ALL PASS。
  调度套件统一经 `tests/isolate_periodic_switches.py` 在进程内剔除本机
  `app_config.periodic_flow_switches`，个人 GUI 开关不再短路段件里的 flow_configs
  打桩（2026-12-14：5 套件因此假红）。

## 历史复盘

（本篇暂无历史复盘，以上为全部现行口径。）

> AI生成
