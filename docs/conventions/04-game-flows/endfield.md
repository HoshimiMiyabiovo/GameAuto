# 终末地 — 进入 / 日常 / 月度流程

> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。

## 现行口径

### 终末地「分拣吧！管礼员」全模式打通：高级(形状)/无尽/联机（2027-01-01 实机，活动全清）

**用户口径**：08:12「我已经打开终末地，你提权把这个活动完成」——游戏停在活动选关页（中级已解锁，
高级/无尽/联机未解锁）。用管理员提权独立脚本（UIPlatform 前台 + 模拟键鼠；算法复用
`tools/ok_ef_tasks/gift_sorting_task.py` 的纯函数，新写的紧徽标模板/形状轮廓/三模式图例识别只在 `.temp`，
跑完已清理，未合入任务本体）按顺序完成：**中级通关 → 高级通关 → 无尽 300/300 → 联机 3 局 426 件**，
活动 7 项任务全部达成。奖励领取：初/中/高、体验无尽、无尽累计已点「领取」；联机两项（体验 ×50、
累计 ×5000）达成后游戏进程已被关闭（09:37 后 Endfield/PlatformProcess 消失，脚本 09:35:41 已停），
**待重开游戏补点领取**（完成状态不受影响）。证据帧：`data/artifacts/ref_endfield_gift_sorting_*_20270101.png`
（高级教程两页、高级通关 490 分、无尽教程两页、无尽 300/300 奖励、无尽结算、联机匹配/对局/三局结算、
选关全勾、星形无白板徽标模板与形状图例模板）。

**高级（形状规则）实机事实**：
- 图例三行换成棕色线描礼盒图标（圆形/方形/星形），会像颜色/地区一样整行换位；50x42 图标模板
  在 `LEGEND_ROWS` 匹配即可读（自匹配 1.0、跨类 ≤0.71；颜色/地区帧 ≤0.5，互不误中）。
- 形状与颜色/地区徽标**相互独立**：红/绿/白盒都有圆/方/星，同一盒仍带地区徽标。形状用灰带背景
  分割后的轮廓底边标准差判：方形 `bstd_norm≈0.005`、圆形 `≈0.022`、星形 `≈0.06`（阈值 0.012/0.035，
  20 个 12-31 样本全对）；炫彩被放射光污染轮廓（area>9000 / aspect>1.25），按顶行普通口键。
- **星形礼盒的地区徽标没有白色贴纸底板**、位置更高（约盒高 0.35），12-31 紧模板在星形盒上仅 0.29~0.42
  （region 模式会误落 forbidden 按空格）；补 gu/wu/bai 无白板图标模板与有板模板取最大分（阈值 0.40 + 领先 0.05）。
- 暗红礼盒（R≈183~190）会掉出 `classify_gift` 的红色门槛（mx≥195）或撞粉色毒蘑菇规则（R−B 临界 70）；
  改按自定义颜色规则：红 `R≥170 & R-G≥50 & R-B≥35 & B-G≤14`、绿 `G≥130 & G-B≥55 & R-B≥50`、
  白 `max≥160 & B≥R-8`（蘑菇 `R-G≈67`、红盒 `R-G≥80`，先判蘑菇再判红）。
- **新违禁品「两瓶红药水罐」**：白描边贴纸、无徽标、无颜色（中位色 ≈(175,158,153)，`classify_gift`→unknown）→ 空格。
- 礼盒最左 0.17W 出现时检测框被裁（宽 ~60），徽标/颜色当帧会失败——**在 x<0.48 灰带段按轨迹多帧累计**：
  颜色投票、徽标取各帧最高分、形状 bstd 取中位，投递窗只用缓存。
- 黄带参考行在 x≈0.65~0.71 会误检「伪礼盒」（中位色 ≈(170,156,101)、bbox 高 ~100），偶尔落进
  投递窗误按空格；按 `50≤R-B≤95 且 40≤G-B≤80 且 R≥150` 过滤。

**无尽模式**：无计时、3 心，心扣完出「游戏结束」（得分/已成功分拣/再来一次/分享）；**规则约 35~45s 在
颜色/地区/形状间切换**且图例行换位；每帧用三套图例读取器取唯一命中（形状模板/地区图标/颜色像素比互不误中），
映射变更需连续 5 帧稳定才采用，图例持续读不出 >0.45s 清空稳定映射不按键。累计分拣只算普通礼盒
（违禁品不计入 300）；已确认界面 300/300。

**联机模式**：4 人匹配（8~30s），一局 ≈209s、分 4 段（实测 颜色→地区→形状→形状换位，每段 30~50s，
切段换规则与图例行）；无生命限制；结算「最终排名」带「退出对局/再来一次」；三局 140/140/146 件
（累计 426 ≥ 300，两次第 2/3 名）；累计只计自己的成功分拣件数。

**代码状态**：`tools/ok_ef_tasks/gift_sorting_task.py` 仍只支持初级/中级（自动/颜色/地区）；高级(形状)/
无尽/联机三模式自动切换算法本次只在提权脚本实现并实机跑通，尚未合入任务本体与回归套件；
接入时需同时移植无白板星形徽标模板、形状图例模板、轮廓形状判定、三模式图例自动识别、药水罐违禁品、
暗红颜色规则、黄带伪礼盒过滤，并补对应回归。

### 终末地「分拣吧！管礼员」中级·地区规则接入（2026-12-31 晚）

**用户需求**：用户发来实机截图「请按照礼盒所属地区完成分拣」（已成功分拣 0 / 得分 0 /
119s / 三心 / 图例 J=谷地 兔耳、K=武陵 兽头、L=白垩洲 树冠、空格=违禁品骷髅），
要求把这个模式也加进分拣任务（此前只支持初级·颜色规则）。

**实机画面事实**（用户截图 1915x1079 + 12-31 教程帧 1920x1080）：
- 地区图例三行图标换成带棕边的地区徽标：兔耳=谷地、灰色兽头=武陵、橙黄树冠=白垩洲；
  图例区坐标与颜色模式相同（`LEGEND_ROWS`），同样会在一局内换位；违禁品回收站固定最下方空格。
- 来件礼盒是统一的白盒+青丝带，正面下半部（盒宽 0.52 / 盒高 0.70 处）带地区徽标；
  违禁品为**粉色毒蘑菇**或**灰色尖刺球**（无青丝带）；炫彩礼盒无地区徽标、可投任一普通口。

**代码落地**（`tools/ok_ef_tasks/gift_sorting_task.py`，已同步 ok-ef `working/ok_tasks/`）：
- 内嵌 6 张 base64 模板：地区图例图标 3 张（50x42，裁自用户实机截图的三行徽标）+ 礼盒
  正面徽标 3 张（裁自同帧三个收取箱上的礼盒）。模板匹配用 `TM_CCOEFF_NORMED`：
  图例在 ROI 四周外扩 0.006W 内匹配，实测地区/教程帧 0.99+、颜色模式帧 ≤0.48，
  阈值 `REGION_LEGEND_MIN_SCORE=0.68`；礼盒徽标在 bbox 内 x 0.02~0.98 / y 0.28~1.04
  多尺度（0.7~1.55）匹配，正确项 0.60~1.0、错误项 ≤0.48、尖刺球 ≤0.21，阈值 0.38+领先 0.05。
- `read_legend_mapping(frame, mode)` 支持 `auto/color/region`：auto 先试地区徽标模板
  （颜色模式帧不会误中），读不出再走原颜色逻辑；`LegendTracker` 记 `mode`，换位动画期间
  保留上次模式、稳定帧后才切模式。`detect_all_gifts(frame, mode="region")` 按徽标改写 kind。
- 地区礼盒分类 `classify_region_gift`：徽标匹配 → gu/wu/bai；匹配不到且有青色丝带
  （白盒/炫彩）→ unknown（按顶行普通口，沿用炫彩可投任一普通口的口径）；无青丝带
  （粉色毒蘑菇/灰色尖刺球）→ forbidden（空格回收站）。
- 配置新增「分拣模式」：自动（默认）/ 颜色（初级）/ 地区（中级），支持 自动/颜色/地区/
  auto/color/region/初级/中级 别名；高级（形状）/无尽/联机仍未接入。
- 回归 `tests/suite_endfield_gift_sorting_20261229.py` 增补：地区图例六种排列（自动/指定
  地区）、白盒+徽标三地区分类、粉蘑菇/灰尖刺球→forbidden、炫彩→unknown、地区换位稳定器、
  地区按键解析（gu/wu/bai→行键、forbidden→space、映射未就绪不按）、模式别名/非法值、
  run 级地区自动识别+换位跟随+违禁品回收站；本机有 `data/artifacts/ref_endfield_gift_sorting_region_*.png`
  时还会直接验实机对局/教程帧图例=谷地/武陵/白垩洲（无文件 SKIP）。套件 ALL PASS、ruff 干净。
- **未实机复跑**：地区模式目前用用户实机截图 + 教程帧离线标定；首跑请手动进中级对局开局 →
  运行任务 → 看日志「模式=地区(中级)」「图例换位：{'top': ...}」「分拣 #n: 谷地/武陵/白垩洲/
  违禁品 … -> 按键」；若礼盒徽标分数低/错判，看日志里的 RGB、bbox、region_score 再校准。

### ok-ef 界面卡成狗：日常一条龙分区矩阵 LayoutRequest 自激死循环（2026-12-31 晚）

**用户反馈**：ok-ef 运行起来极卡，「点什么东西没个五秒屁反应」。

**实锤**：ok-ef 进程（`working` 内 pythonw，PID 30896）空转时单核 CPU 占用 ~87%，py-spy
栈显示 MainThread 停在 `src/gui/components/EndfieldSectionMatrix.py` 的 `event()`
（`self._height_timer.start(0)` 那行）。根因：该自定义 UI 的「一条龙分区矩阵」在
`event()` 里收到 `LayoutRequest/StyleChange/FontChange` 就重启 0ms 定时器，而
`_lock_height()` 又无条件 `layout.invalidate()` 再次投递 LayoutRequest → 无限自激；
GUI 主线程被塞满，点击/重绘排队数秒。与分拣任务无关（12-30/31 分拣任务事故已单独修）。

**修法**（双保险，均不改任务逻辑）：
1. 直接修 ok-ef 安装目录 `working/src/gui/components/EndfieldSectionMatrix.py` 与
   `repo/src/gui/components/EndfieldSectionMatrix.py`：`_lock_height()` 只在
   StyleChange/FontChange 时 `layout.invalidate()`、加 `_height_locking` 防重入、
   高度不变不 `setFixedHeight`；`event()` 同理不再对 LayoutRequest 强制重算。
2. 防自动更新冲掉：`tools/ok_ef_tasks/endfield_login_guard.py` 增
   `install_section_matrix_perf_patch()`（`install_login_guard()` 里调用；随自定义任务/
   插件包启动加载），导入不到模块时静默跳过，幂等。
3. 离线验证：ok-ef 自带 Python 里实例化修补后的 `EndfieldSectionMatrix`，1.06s 内
   `_lock_height` 只被调用 2 次（修复前为 0ms 无限循环）；py_compile 通过。
   **当前已打开的 ok-ef 进程仍是旧代码，需重启 ok-ef 生效**（重启后点击应立即响应）。

### ok-ef 触发任务循环 × communicate.task 事件风暴（2026-12-31 深夜，第二批）

**用户反馈**：重启 ok-ef 后在「业务与战斗」页点开始（启用自动交互/自动拾取等触发任务），
窗口弹「Python 未响应」，CPU 单核 100%+。

**复现**：真机 ok-ef 以管理员运行，本机中等权限拿不到 PROCESS_QUERY_INFORMATION
（py-spy 报 AccessDenied）。改用「复制 `working` 为 `working_diag` + 自建假 Unity 窗口」：
`python.exe` 进程创建 `UnityWndClass` 的 1904×1041 窗口置底可见，改 diag 副本的
`windows.exe=[python.exe]`；启动后切到 COMBAT 页再 `og.app.start_controller.start()`。
py-spy 4 张快照 MainThread 全部停在 UI 刷新：`RunBar.refresh → button_set_variant →
buttons.set_variant`（unpolish/polish）与 `EndfieldRunDock.sync → _relayout →
EndfieldRunState.set_compact → _resize`；TaskExecutor 在 BitBlt 抓帧/触发任务里，
CPU 109~150%。（同法验证上一批矩阵补丁有效：空转 19.8%→4%，COMBAT 页空转 5.5%，
MainThread 在 `app.exec()` 空闲。）

**根因**：`TriggerTask.should_trigger` 默认 `trigger_interval=0` → 每轮都真；
`TaskExecutor.next_task` 绕一圈只 `trigger_sleep()`（`Trigger Interval` 默认 1ms）；
启用中的触发任务几乎无间隔反复 run。每次 run 前后 `task_config_lock_patch` 各
`communicate.task.emit` 一次，而 `RunBar._on_event`、`EndfieldRunDock.sync`、工作区
`_sync_run_state` 对每个 emit 都做一整轮样式 polish + 重布局 → 主线程事件队列排不完，
Windows 判「未响应」。

**修法**（`tools/ok_ef_tasks/endfield_login_guard.py`，`install_login_guard()` 里调用，
幂等、导入不到上游静默跳过；插件包随 `EXTRA_FILES` 带出）：
1. `install_task_event_coalesce_patch()`：把 `communicate.task.emit` 节流为最多 5Hz
   （`TASK_EVENT_COALESCE_SEC=0.2`，窗口内保留最后一次参数，窗口结束补发；订阅者都读
   当前任务对象状态，合并安全）。
2. `install_trigger_loop_throttle_patch()`：`TaskExecutor.trigger_sleep` 间隔下限
   0.2s（用户配置 >0.2s 时保持原值），每个触发任务至多约 5Hz。

**验证**：假窗口复现下，改前 CPU 109~150% / MainThread 4/4 在刷新栈；只合事件 70~131%
（MainThread 多空闲、TaskExecutor 仍空转抓帧）；两补丁都上 54~58% / MainThread 基本 idle。
`tests/suite_endfield_login_guard_20261230.py` 增 `test_event_coalesce_and_trigger_throttle`
（节流突发/补发/窗口外/下限/幂等），全套件 ALL PASS；已同步
`working/ok_tasks/endfield_login_guard.py`。**未在真游戏上复跑**：重开 ok-ef 后跑触发任务，
日志应见「事件节流补丁已启用」「触发循环节流补丁已启用」两行；若仍卡，先看日志与进程 CPU
是否仍有新的高占用线程，再按本页方法复现抓栈。

### 终末地「分拣吧！管礼员」2026-12-31 实机纠偏与初级通关

**实机结果（2026-12-31 07:11~07:38，管理员权限、独立提权脚本）**：
- 用户 07:11 打开终末地停在活动选关页；用提权控制脚本（UIPlatform 前台 + 管理员权限，UAC 静默）
  点「初级模式」开局。12-31 00:03 版任务代码（按 12-29 旧口径）实机一局按不出正确键；逐帧回放
  确认四个事实错误（见下）后重写算法，07:28~07:36 实跑**初级模式「通关成功」= 856 分 /
  已成功分拣 71 / 剩 2 心**（结算页停在「通关成功」，游戏解锁中级；点「下一关」进入中级教程）。
- 活动进度：初级✅；中级只到教程页（图例 J=谷地 / K=武陵 / L=白垩洲，来件顶部带地区徽标：
  长耳小动物=谷地、灰色兽头=武陵、橙黄树冠=白垩洲；另有尖刺物/粉色蘑菇=违禁品）；高级/无尽/联机
  未开始。活动任务（endfield.wiki.gg）：通关初/中/高各 50 嵌晶、体验无尽 100、体验联机 50，
  无尽/联机各累计 300 件另有 T-Creds——「把活动完成」尚缺中级、高级、无尽、联机。
- 证据帧（`data/artifacts/`，本机忽略目录）：`ref_endfield_gift_sorting_normal_20261231.png`
  （普通对局+图例 J绿/K白/L红）、`ref_endfield_gift_sorting_combo_20261231.png`（COMBO TIME
  炫彩列车）、`ref_endfield_gift_sorting_success_20261231.png`（通关成功 856 分）、
  `ref_endfield_gift_sorting_region_tutorial_20261231.png`（中级教程）、
  `ref_endfield_gift_sorting_failure_20261231.png`（通关失败结算）。

**实机纠正的四个事实（旧代码全错）**：
1. **礼盒从左往右走**（旧代码按从右往左写，一直在等「越过 0.44 线」的盒子；实际盒子从左侧
   0.18W 出现，旧逻辑只会把它当 too_late 跳过）。投递窗口=盒心进入右侧黄色分拣区
   **0.585W~0.672W**（实机 72 次按键验证；早于 0.585 不按、晚于 0.672 不补按）。屏幕仍是
   1920x1080；旧「判定线 0.44 / 深灰转浅黄分界」不成立（0.44 只是渐变起点）。
2. **三行收货口图例会在一局内换位**：Combo 满进入 COMBO TIME 时实测换过一次（整局另见多次
   换位，J/K/L 行依次出现 GWR→WRG→GWR→WRG 等排列）。**不能把「颜色→按键」写死**，必须每帧读
   右侧三行图标（颜色模式按图标像素占比判：绿=黄绿方块、红=粉红三角、白=棕白六边形）。换位动画
   中间有瞬时排列（约 0.2s），需连续 `LEGEND_MIN_FRAMES=5` 帧一致才采用、换位首帧先清空稳定
   映射；违禁品回收站固定最下方空格（不换位）。旧代码固定「红→l 绿→j 白→k」：换位前 8 个全中，
   换位后 3 个全错直接扣完 3 心。
3. **COMBO TIME**：Combo 满后进入庆典时段（背景换庆典图 + `COMBO TIME` 字样 + 放射光），
   一列**炫彩礼盒**（白/蓝紫渐变、带放射光、可投任一普通口）连发。旧逻辑两处致命：
   ① 灰+黄双锚点失效（实机灰带占比 0.013），旧代码「画面消失 2s」判回合结束提前退出；
   ② 放射光把相邻炫彩盒的主差分掩码连成一个宽 394px 的大块（超过 MAX_W_RATIO=0.09W），三只
   盒子全被当噪声丢掉。修法：锚点只用于启动判定（图例可读或锚点命中任一即开始）；回合结束只认
   结算页；新增 `detect_cool_gifts` 冷色盒体掩码（B≥155、B≥R、R+G+B≥420；放射光/黄底暖色
   不入掩码）拆出每只炫彩盒，`detect_all_gifts` 与主检测合并去重；未知/炫彩按顶行普通口
   （不再回落空格——会把炫彩送进回收站扣心）。
4. **结算页**：120s 计时结束 / 3 心扣完才出结算页；右下「下一关」=通关成功、「重新开始」=
   通关失败。`detect_result_screen` 把帧缩到 960x540，在底部按钮搜索区（430..720, 395..490）
   与内嵌 base64 按钮模板做 TM_CCOEFF_NORMED（实机命中 ≈0.94，非结算帧 ≤0.15）。结果标记只在
   结算页=通关成功时落 SUCCESS；失败/超时/等不到结算页落 FAIL。旧代码「画面消失 2s / 空场 8s」
   会误退，且失败/成功都记 SUCCESS。
另外：图例未出现/被遮挡（mapping=None）时 tracker 本帧不按也不标记（留在窗口内下一帧重试），
不拿旧映射乱按；轨迹匹配改为位置最近邻（不再按颜色兼容匹配，避免换位识别抖动拆轨重复按）。

**代码落地（2026-12-31）**：
- `tools/ok_ef_tasks/gift_sorting_task.py` 重写追踪/图例/结算/主循环：`SortingTracker(press_start,press_end)`
  右移窗口；`LegendTracker` + `read_legend_mapping`；`detect_cool_gifts`/`detect_all_gifts`；
  `detect_result_screen`（内嵌两张 161x44 按钮模板 base64，单文件同步可用）；配置键改为
  「投递窗口起点/终点 + 顶/中/底行按键 + 回收站按键」，删除「判定线位置」「空场结束」；默认最长
  运行 150→160s；保留 12-30/31 的 UIPlatform 失焦/抓屏/按键守卫逻辑。
- `tests/suite_endfield_gift_sorting_20261229.py` 重写/增补：六种图例排列、换位稳定器、冷色
  二次检测与去重、结算页识别、右移追踪窗口/延迟按/多盒、换位跟随/COMBO 锚点失效/结算成功失败；
  原有失焦/抢前台/UIPlatform/按键守卫用例保留；实机帧离线回放（press_01/09/29/34/45、通关
  成功/失败、中级教程）核对图例/结算/检测；套件 ALL PASS、ruff 干净。任务与配置已同步 ok-ef
  `working/ok_tasks/gift_sorting_task.py` / `configs/GiftSortingTask.json`（无旧键残留）。
- **当前边界**：`GiftSortingTask` 支持初级颜色规则 + 中级地区规则（2026-12-31 晚接入，见上方
  「中级·地区规则接入」节）；高级（形状）的图例图标与礼盒形状分类未接入；无尽/联机未做。
  ok-ef 任务本体在 12-31 这轮没有重启 ok-ef 实跑（实机用的是复用同一算法/模板的独立提权脚本），
  下次 ok-ef 首跑仍按「先手动进初级/中级开局 → 运行任务 → 日志 图例换位 / 分拣 #n /
  检测到结算页 → SUCCESS」确认。
- 12-29 节的「传送带从右往左 / 0.44 判定线 / 空场或画面消失收尾 / 固定颜色键位」等表述均已被
  实机推翻；下方各节保留为事故与排查历史。

### 终末地 ok-ef 登录页兜底：周年庆典月卡全屏页（2026-12-30 事故）

**事故形态**：游戏 1.7.2 周年更新当天（12-30）登录流程变为「今日月卡奖励」弹窗 →
全屏「周年庆典月卡」页（右上标题「周年庆典月卡」、底部提示「点击领取今日周年庆典月卡奖励」、
「已领取次数: 1 / 共计30次」「月卡剩余天数 28」）。ok-ef v2.0.50 的 `GameFlowMixin.is_main`
只认旧 `monthly_card/monthly_card2` 模板与底部 OCR「点击空白处继续/结束拜访」，兜底只发
PostMessage ESC——**该全屏页不响应 ESC**。

**当天后果（日志实锤）**：
- 09:13:16 起 DailyTask 在月卡页空转，每 ~1.7s 一条「主界面自然恢复等待结束，发送返回键」，
  09:22:10 满 400s 抛 `Please start in game world and in team!`，日常全部 20 项 skipped、
  汇总写「执行状态: 异常结束」，ok-ef 仍以 0 退出；GameAuto 按层 3 口径记「成功」（有本次报告），
  未提醒日常实际没跑（见 05-daily-progress 三层口径）。
- 随后周期补跑 `WarEchoDirect`（`-t WarEchoBothTask -e`）同样卡在月卡页：09:30:04、11:32:55、
  12:14:59 三次被 GameAuto 日志监控的关键字 `Please start in game world and in team!` 提前止损
  （失败记录 #1117/#1122/#1125，图 20261230_093004 / 113255 / 121459_ArknightsEndfield_script.jpg），
  三次都空转 6~7 分钟后判 `script_error`。

**修法（不改 ok-ef 安装目录源码，避免升级被冲掉）**：
- 新增 `tools/ok_ef_tasks/endfield_login_guard.py`：`install_login_guard()` 给
  `GameFlowMixin.is_main` 套一层幂等包装（进程内对所有任务生效，含上游 DailyTask 及子任务实例）。
  原 `is_main` 返回 False 后，小区域 OCR 两块：
  底部提示带 (0.28,0.68)-(0.72,0.80) 匹配 `周年庆典月卡|庆典月卡奖励|点击领取今日`；
  未命中再查右上标题区 (0.70,0.25)-(0.96,0.37) 匹配 `周年庆典月卡`。
  命中即按「点 OCR 提示文字 3 次（与上游 handle_ocr_rules 同款 `click_with_alt`）→ 点屏幕中心 2 次
  → 前台真 ESC（同 `BaseEfTask.back` 主界面分支）→ 仍不行继续点中心」推进，每次 `is_main`
  只走一步；离开该页后计数归零并记「已离开周年庆典月卡页（累计尝试 N 次）」。
  框坐标取自 12-30 失败截图（1920x1080）：提示文字 x 0.415~0.583 / y 0.727~0.747，
  标题 x 0.755~0.896 / y 0.287~0.333，留了安全余量。
- `war_echo_both_task.py` / `material_dispatch_buy_all_task.py` 顶部 import 时调用
  `install_login_guard()`（插件模式同包相对 import、裸 ok_tasks 同目录 import；离线单测无此文件时
  静默跳过）。ok-ef 启动加载 `ok_tasks/*.py` 时即生效，所以 `-t 1` 的上游日常也吃到兜底。
- 同步接线：`task_batch_runner._sync_ok_ef_custom_task` 支持 `extras`，两份任务同步时一并写
  `endfield_login_guard.py`（内容相同不重写、装了插件不写裸 py）；新增
  `sync_ok_ef_custom_tasks(app_key, logger)`，`automation_controller.execute_task_outcome`
  每次拉起终末地 ok-ef 脚本前调用（日常 + 周期单任务全覆盖，失败只告警不阻断启动）。
- 插件打包：`build_plugin.py` 新增 `EXTRA_FILES = ("endfield_login_guard.py",)`，打进 zip
  且 `--check-only`/回读自检都校验。
- 回归：新增 `tests/suite_endfield_login_guard_20261230.py`（OCR 框/正则拆框矩阵、检测优先级、
  点击→中心→前台 ESC 动作序列与离开清零、is_main 包装幂等/原 True 不打扰/无上游模块不抛、
  同步 extras/插件跳过/sync 总入口/接线锚点/EXTRA_FILES 清单），登记 CI；同步更新
  `tests/suite_ok_ef_plugin_package_20261227.py`（包内文件集合含兜底模块）。
- **未实机复跑（2026-12-30 写入时）**：下一次终末地任务（需重启 GUI 让新代码生效；未重启时
  已先手工同步 `ok_tasks` 的场景也有效）应看到日志「检测到周年庆典月卡登录页（hint）…」→
  「已离开周年庆典月卡页（累计尝试 N 次）」。首跑若仍卡住：先看日志是点了提示文字没反应、
  还是只在第 6 次起才靠前台 ESC 生效，再对照 `flow_failures` 新图校准框/匹配词；若实际是
  点提示文字触发「今日已领取」仍不关页，需要把可关闭位置补进本模块动作序列。

### 终末地「分拣吧！管礼员」：小游戏自动分拣独立任务（2026-12-29 接入）

> **2026-12-31 实机纠偏**：本节及以下 12-30 / 12-31 00:03 各节里的「传送带从右往左 /
> 判定线 0.44w / 空场或画面消失收尾 / 固定颜色键位」均已被实机推翻，现行口径见上方
> 「2026-12-31 实机纠偏与初级通关」；以下保留为事故与排查历史。

#### 2026-12-30 实机首跑事故：游戏失焦自动暂停/虚化 → 误报「未检测到小游戏画面」

**事故形态**：用户 21:16:05 在 ok-ef 点运行，6s 后弹「分拣吧！管礼员未完成: 未检测到小游戏画面 /
请先手动进入小游戏再运行本任务」，`GiftSortingTask:GiftSortingResult:FAIL`；用户明明就在小游戏对局里。

**日志/截图实锤**：
- ok-ef `update_window_size` 线程（0.2s 轮询）从 21:15:07 到 21:18:48 记的全是 `visible:False`，
  **游戏窗口从未在前台**（`visible=is_foreground()`）；21:16:07.6 topmost 监控把当时前台窗口
  `hwnd=0x90B9A class=Qt5158QWindowToolSaveBits`（Qt 5.15.8 程序，不是 ok-ef 的 Qt6.11）置顶，
  也侧证前台一直在别的程序上。
- 失败帧 `working/screenshots/log/20261230_211611_log_1_original.png` 是**整屏虚化的妙趣游乐/活动页**：
  480 宽缩图灰度拉普拉斯方差 2.8（实机小游戏帧 3108、σ≈8 高斯虚化 17），灰/黄锚点占比 0/0；
  用户手里的清晰对局截图（1918x1079）锚点占比 0.856/0.755 —— 只要游戏在前台，检测本身没问题。
- 根因：从 ok-ef 点「运行」时焦点在 ok-ef 上；终末地小游戏在窗口失焦时**自动暂停并整屏虚化**（失败帧是虚化的
  妙趣游乐页；若失焦实际让对局直接退出/结算，前台后画面会是活动页 → 对应失败诊断的最后一种）；
  任务旧代码 `ensure_in_front()` 调 ok-ef `HwndWindow.bring_to_front()`，而它在 SetForegroundWindow
  被前台锁拦下时**仍返回 True**（`_activate_hwnd` 兜底分支无条件 `return True`），任务以为切过去了；
  6s 超时后把「失焦虚化」误报成「请先手动进入小游戏」。

**修法**（`tools/ok_ef_tasks/gift_sorting_task.py`，已同步 ok-ef `working/ok_tasks/` 与本机配置）：
- 抢前台 `_bring_game_to_foreground()`：先调 ok-ef `ensure_in_front()`，**以 `GetForegroundWindow()==游戏hwnd` 为准**
  校验，没成再走 `activate_window()` 逐级重试：恢复+SetForegroundWindow → Alt 轻敲 →
  HWND_TOPMOST→NOTOPMOST 抬升 → AttachThreadInput+SetFocus → **真点击窗口安全空带**（0.5w,0.04h 等，
  `click_window` 只在 `WindowFromPoint` 顶层窗口是游戏窗/同 PID 时才点，绝不再点被遮挡的桌面或 ok-ef）。
- 失焦保护进主循环：每 0.5s 节流重抢（失败每 3s 告警一次）；**失焦期间不计入「画面消失 2s = 结算」**；
  持续失焦超 `未进小游戏超时` 报「游戏窗口连续 Ns 不在前台（当前前台: hwnd/class/title/process）」。
- 前台但整屏虚化（失焦暂停/加载/等「点击继续」）：持续 1s 后在屏幕中央真点一次尝试继续（3s 节流）。
- 失败诊断 `_fail_no_screen` 按真实原因分开：未找到游戏窗口 / 不在前台（带当前前台窗口信息）/ 严重虚化 /
  在前台但画面不是小游戏（失焦可能让对局退出/结算），并 `screenshot=True` 落失败截图；不再一律「请先手动进入小游戏」。
- `未进小游戏超时` 默认 6s→15s（给失焦恢复/加载留余量）；本机 ok-ef `configs/GiftSortingTask.json` 已从 6.0 改为 15.0。
- 回归 `tests/suite_endfield_gift_sorting_20261229.py` 新增：锚点占比、虚化判定、`activate_window` 逐级/点击兜底/
  遮挡不点/AttachThreadInput 配对释放、`run()` 基本流程、启动失焦恢复、运行中失焦切回、虚化点击恢复、
  始终失焦/非小游戏准确报因、关掉自动切前台不抢前台不点击。
- **未实机复跑**（写于 2026-12-30 晚，游戏/ok-ef 已关）：复跑门槛 = 手动进小游戏开局 → ok-ef 运行本任务 →
  日志应出现「已把游戏窗口切到前台（切前前台: …）」或「游戏窗口不在前台…已切回游戏窗口」，随后
  「检测到分拣小游戏画面」→「分拣 #n …」→ SUCCESS。若仍失败：看失败日志里的「当前前台:」是谁（谁抢焦点），
  或若画面在前台却不虚化/已是活动页，说明失焦会让对局直接退出——那需要重新进对局再运行。

#### 2026-12-30 23:06 实机复跑事故：UIPlatform 抢前台 → 整局空转、0 次按键

> **2026-12-31 00:03 复跑已推翻本节结论**：UIPlatform 不是抢焦点的外来窗口，而是游戏自有的
> 游戏内网页窗口（PlatformProcess.exe 承载活动页/网页小游戏，owner 链根=游戏主窗口），
> 活动页/小游戏就画在它里面。把它当抢焦窗口 `SW_HIDE` 会让活动页直接消失；本节「临时隐藏
> 抢焦窗口」的修法已删除，正确口径见下方「2026-12-31 00:03 实机复跑事故」。

**事故形态**：用户 23:06:37 在 ok-ef 点运行，等 125s 无一次按键后手动停止；对局停在 99s
（截图「已成功分拣 0 / 得分 0 / 爱心剩 1」）。任务日志 23:06:38–23:08:42 每 ~0.5s 一条
「游戏窗口不在前台（当前前台: hwnd=0x160994 class=Qt5158QWindowToolSaveBits title='UIPlatform'
process=PlatformProcess.exe），已切回游戏窗口」，最终「分拣统计: 共按键 0 次（无），运行 124.9s，处理 514 帧」。

**日志实锤**：
- ok-ef `update_window_size` 显示游戏窗口 `visible` 每次只 True ~0.2s（23:06:43.929 True → 44.137 False…），
  `topmost 已置顶` 反复落在 `0x160994`；`hwnd_window` 确认游戏主窗口是
  `Endfield.exe UnityWndClass`（hwnd 11143914，0xAA0F2A）。
- 即 `SetForegroundWindow(游戏主窗口)` 后约 0.2s 前台就被**游戏自有的平台窗口 UIPlatform** 抢走
  （`PlatformProcess.exe` 的 Qt5158 窗口，owner 链根=游戏主窗口；MaaFramework #1646/#1706 同款结论：
  无 WS_POPUP 的 owned 窗口 GA_ROOTOWNER 会停在自身，须沿 GW_OWNER 手工走）。
- 旧 `activate_window` 只在每次调用后瞬间校验 `GetForegroundWindow()==hwnd`，正好抓到被抢前的瞬间 →
  误判「已切回」；主循环又 `continue` 丢弃该帧，于是 125s 全在「抢回→被抢→再抢」里空转，
  从未送一帧给检测、也未发一次键。

**修法**（`tools/ok_ef_tasks/gift_sorting_task.py`，已同步 ok-ef `working/ok_tasks/`）：
- `click_window` 收紧为「落点顶层窗口就是游戏主窗口本身」才点（同 PID 的 owned 窗口也不点——点它只会激活它）；
  点击后还原光标。
- `activate_window` 改为：**先真实点击**（客户区安全空带，用户同款激活，点中的是主窗口本身）→ 再 API 逐级
  （SetForegroundWindow / Alt 轻敲 / TOPMOST 抬升 / AttachThreadInput）→ API 后仍不稳再点一次兜底；
  每次尝试后都用 `_foreground_holds` 连续校验 `FOCUS_SETTLE=0.35s`（每 0.05s 轮询），中途被抢走判失败。
- `_bring_game_to_foreground` 不再把 ok-ef `ensure_in_front()` 当主路径（它在被前台锁拦下也返回 True，且
  `SetForegroundWindow` 正是把前台交给 UIPlatform 的触发点）；`ensure_in_front` 降为兜底并同样做稳定性校验。
- 仍被抢时 `_suppress_focus_thief`：若前台是游戏主窗口 owned 窗口、或游戏目录下文件名含 platform 的进程窗口
  （`PlatformProcess.exe`；排除崩溃弹窗），临时 `ShowWindow(SW_HIDE)` 隐藏它再点一次激活；收尾/异常在
  `finally` 里 `ShowWindow(SW_SHOW)` 恢复。隐藏最多 1s 一次。
- 日志/诊断：`describe_window` 增加 rect/owner/root_owner；无法稳定切前台时点名 owned 窗口；
  「无法稳定切到前台」每 3s 一条（旧版「已切回」每 0.5s 刷屏 150 条）；持续 15s 抢不到按
  「游戏窗口不在前台」失败，不再拖满 150s。`_send_sort_key` 读 ok-ef `EfInteraction.key_down_rejections`，
  键被交互层拒绝（判定未在前台）时打 warning，不再静默。
- 分类补违禁品实机样本：**粉色毒蘑菇**（2026-12-30 实机帧中位色 (222,156,181)）→ `forbidden`（空格）；
  规则先于红色（R>B>G、蓝比绿高、红蓝差 15~70），红色礼盒（红蓝差 ~110）不受影响；暗色兜底保留。
- 回归 `tests/suite_endfield_gift_sorting_20261229.py` 新增：UIPlatform owner 链/多层链/环、`describe_window`
  rect、`activate_window` 点击优先 + API 被抢不算成功 + 点击不受抢前台影响、run 级「点击优先绕过 UIPlatform」、
  「安全空带被 UIPlatform 盖住 → API 被抢 → 临时隐藏 → 点击激活 → 收尾恢复」、始终不稳时 6s 内明确 FAIL、
  违禁品蘑菇分类 2 例；安装副本一致性改为忽略 BOM/CRLF 的内容比较。套件 ALL PASS。
- **未实机复跑**（写于 2026-12-30 23:50 左右）：需**重启 ok-ef**（23:03 启动的进程已加载旧任务代码）后再进
  小游戏开局运行。首跑查看日志：应出现「已把游戏窗口切到前台（切前前台: …）」→「检测到分拣小游戏画面」→
  「分拣 #n … -> 按键」；若出现「游戏窗口反复被游戏自有窗口抢走前台（… UIPlatform … owner=0x…），
  已临时隐藏它」，说明已走隐藏兜底；若仍失败，把「当前前台: …」和 UIPlatform 的 rect/owner 发来校准。
  **（该隐藏兜底随后被 00:03 复跑证伪，见下一节。）**

#### 2026-12-31 00:03 实机复跑事故：UIPlatform 是游戏自有网页窗口 → 隐藏它 = 活动页消失 + 卡顿/切不出前台

**事故形态**：用户 00:02:48 / 00:03:21 两次在 ok-ef 点运行「分拣吧！管礼员」后，活动页面
（「幸运萝卜」的妙趣游乐）直接消失/闪烁，ok-ef 界面和系统明显卡顿，「切前台」一直失败
（15s 报「游戏窗口连续 Ns 不在前台」），ok-ef 也切不出来，只能关掉。

**日志/截图实锤**：
- `ok-script.log` 00:02:49 / 00:03:22 各一条「游戏窗口反复被游戏自有窗口抢走前台（… UIPlatform …），
  已临时隐藏它」；00:03:06 / 00:03:41 收尾恢复后又被立刻抢走；00:02:50–00:03:41 `update_window_size`
  的 `visible` 每 ~0.2s 翻转一次，ok-ef 的 Win32GdiOverlay 跟着每 ~0.2s presented/unpresented；
  00:03:06 / 00:03:41 失败截图是主窗口里整屏虚化的活动页（不是小游戏传送带）。
- 结论：UIPlatform 是**游戏自有的游戏内网页窗口**——`PlatformProcess.exe`（与 `Endfield.exe` 同目录、
  同一套 SDK）的 `Qt5158QWindowToolSaveBits`，owner 链根=游戏主窗口；「活动」/网页小游戏（含
  「分拣吧！管礼员」）就画在它里面，主窗口只是它背后被 Unity 失焦虚化的活动页/场景。ok-ef 的
  Endfield 配置 `src/config.py windows` 没写 `top_hwnd_class`，所以 UIPlatform 在前台时 ok-ef 判
  「游戏不在前台」（`visible=False`）；12-30 23:06 的修法据此把它当抢焦窗口 `SW_HIDE`，活动页
  因此直接消失；任务又每 0.5s 顶主窗口/点安全空带/TOPMOST 升降，UIPlatform 约 0.5s 自己再显示，
  前台来回跳 → ok-ef UI 跟着卡、切不出前台。

**修法**（2026-12-31，`tools/ok_ef_tasks/gift_sorting_task.py`，已同步 ok-ef `working/ok_tasks/`）：
- `is_game_window(hwnd, game_hwnd)`：主窗口 / owner 链根=主窗口的游戏自有窗口 / 同目录 platform
  进程窗口都算「游戏窗口家族」；`_game_is_foreground()`、`_game_foreground_holds()` 按家族判定。
- 删除 `_suppress_focus_thief()` / `_restore_hidden_windows()`：**绝不隐藏任何游戏窗口**。
- 失焦时 `_bring_game_to_foreground()` 按 `_game_activation_targets()` 顺序切回：上次在前台的游戏
  窗口 → `find_game_overlay_hwnds()` 枚举到的可见游戏自有窗口（UIPlatform，不盲点网页）→ 最后
  主窗口（可点安全空带）。`activate_window()` 的稳定性校验仍保留。
- 前台是游戏自有网页窗口时：`_grab_frame()` 用 `grab_screen_frame()`（PIL ImageGrab 桌面抓屏，
  所见即所得）取帧，不抓主窗口 WGC 里那张虚化活动页；`_press_key_foreground()` 校验前台是游戏
  窗口家族后直接 `keybd_event` 发键（绕过只认主窗口的 ok-ef `EfInteraction`），前台不是游戏
  窗口则跳过并告警；`_click_to_resume()` 在游戏网页窗口在前台时不盲点中央。
- 回归 `tests/suite_endfield_gift_sorting_20261229.py` 重写/新增：UIPlatform 在前台=游戏在前台、
  不隐藏不抢焦不盲点、失焦优先切 UIPlatform、UIPlatform 前台走抓屏取帧、游戏窗口家族/按键守卫/
  失败报因；全套件 ALL PASS、ruff 干净。
- **未实机复跑**（写于 2026-12-31 00:40 左右，游戏/ok-ef 已关）：重启 ok-ef 后进活动/小游戏 → 运行
  本任务；活动页应保持可见、ok-ef 不卡，日志应见「已把游戏窗口切到前台」或「游戏窗口已在前台」→
  「检测到分拣小游戏画面」→「分拣 #n … -> 按键」。若见「按键 … 跳过：前台不是游戏窗口」或锚点
  0/0，先看 UIPlatform 前台时是否走了桌面抓屏、截图是否黑屏再校准。

**用户口径**：写一个注册为独立任务的自定义任务，必须等礼盒经过传送带中间（判定线）再按对应键。

**玩法事实**（2026-12-29 四张实机截图 + 官方版本公告 + 玩家攻略）：
- 入口是「幸运萝卜」的妙趣游乐里的「分拣吧！管礼员」小游戏；传送带从右往左送礼盒
  （❌ 2026-12-31 实机：**从左往右**）。
- 右侧图例自上而下：J=绿色、K=白色、L=红色、空格=违禁品（❌ 12-31：三行会换位，需每帧读图例）；
  礼盒过传送带中部判定线（实机 x≈844@1919，深灰段 #666666 转浅黄段 ≈(170,156,101) 的分界）
  再按才分拣（❌ 12-31：错误；应在右侧黄色分拣区 0.585~0.672W 按）；按错/漏按扣爱心。
  闪闪发光的珠光盒任意色可消（本任务按白色识别 → 按 K 即可；12-31：炫彩礼盒单独走冷色
  二次检测、可投任一普通口）。
- 实机 4 帧的礼盒中位色：红 (222,89,108)/(227,100,116)/(216,96,106)；绿 (181,177,64)/(177,175,64)；
  白/浅青 (210,218,224)/(176,196,208)/(137,205,215)。违禁品=**粉色毒蘑菇箱**
  （2026-12-30 实机帧中位色 (222,156,181)，规则见上节）；暗色（中位色 max 通道 <165）兜底保留；
  未知颜色同样回落按违禁品键并打日志（不漏按）（❌ 12-31：未知/炫彩改按顶行普通口，回落空格会把炫彩送进回收站扣心）。

**交付形态**：
- 规范版 `tools/ok_ef_tasks/gift_sorting_task.py`（类名 `GiftSortingTask`，任务名
  「分拣吧！管礼员」，分组「趣味活动」，继承上游 `Common`）；同步一份到 ok-ef
  `working/ok_tasks/`，ok-ef 启动即注册为任务列表里的独立一次性任务（手动运行，
  不改 working 其它文件）。**未加入 `tools/ok_ef_tasks/build_plugin.py` 打包清单**，
  插件包发版暂不含本任务。
- 使用：先手动进入小游戏并开始对局，再在 ok-ef 任务列表单独运行本任务；任务不会自动
  进活动。结果标记 `GiftSortingTask:GiftSortingResult:SUCCESS/FAIL`（供后续调度层接入）。

**逐帧纯像素实现（2026-12-29 初版口径，已被 12-31 纠偏取代）**：
- 画面锚点 `is_sorting_screen`：左灰带（0.17~0.30w × 0.51~0.58h）灰像素占比与右黄带
  （0.60~0.70w）黄像素占比都 ≥0.35 才算小游戏画面（4 实机帧最低 0.485 / 0.611；
  用户 2026-12-30 实机对局帧 0.856/0.755）；不在画面里绝不分拣按键。启动 15s 未见画面
  判失败（失焦/虚化/非小游戏分别报因，见上节）；进入后画面消失 2s（结算）或连续
  8s 空场收尾；见到画面 20s 无礼盒判失败（没点开始对局），不空转。
- 检测 `detect_gifts`：礼盒上方 0.486~0.493h 逐列中位数做背景基准（同时压住灰段与
  浅黄渐变段），腰线带 0.498~0.590h、检测区 0.170~0.715w；掩码 = 通道差>40 或
  色差(G-B / R-G 相对背景)>40（浅绿盒在浅黄底上单看通道差只有 ~43，靠色差补）；
  形态学闭/开 + 连通域过滤（面积 0.0012~0.02 帧面积、宽 0.025~0.09w、高 0.035~0.11h）。
- 追踪 `SortingTracker`：同色/未知最近邻连轨迹（匹配半径 0.04w，轨迹 TTL 0.35s），
  盒心首次 ≤ 判定线（默认 0.44w）发一次 press，已按轨迹允许「按后变灰」但不许异色
  顶轨；过线时已落后超过 0.04w（任务中途启动）只记 too_late 跳过，不晚按补按。
- 配置：判定线位置(0.44) / 红 l / 绿 j / 白 k / 违禁品 space / 按下时长 0.03s /
  最长运行 150s / 空场结束 8s / 首礼盒超时 20s / 未进小游戏超时 15s / 自动切前台
  （含抢前台、虚化点击恢复；关掉后不改焦点、不点击）。
- 测试 `tests/suite_endfield_gift_sorting_20261229.py`（登记 CI）：按 4 实机帧 8 个礼盒
  布局合成帧验检测与分类、锚点 fail-closed、1600x900/1280x720 缩放、噪点过滤、
  颜色边界、追踪边界（过线只按一次/迟到跳过/多盒并行/变色不连按）、配置校验、
  契约与安装副本内容一致；2026-12-30 增补失焦恢复 7 组与 UIPlatform 抢前台 4 组（见上两节）。
- **实机验证状态**：2026-12-30 21:16 首跑因失焦虚化失败；23:06 复跑因 UIPlatform 抢前台空转 125s
  （0 次按键，已修，见上节），**修后待重启 ok-ef 再复跑**：
  实机门槛 = 手动进小游戏开局 → 运行本任务 → 日志出现「已把游戏窗口切到前台 / 已切回游戏窗口」→
  「检测到分拣小游戏画面」→「分拣 #n: 颜色 越过判定线 x=… -> 按键」且成功分拣数上升、不掉爱心，
  收尾有「分拣统计: 共按键 N 次」+ SUCCESS 标记；违禁品外观首跑时若被识别成未知/其他色，
  按日志中位数 RGB 校准分类阈值。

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
  不需要装 gh**（本机实测 `gh` 不在 PATH、`%ProgramFiles%\GitHub CLI` 也不存在）。流程里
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
