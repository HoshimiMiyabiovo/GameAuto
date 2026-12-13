# 事故复盘与取证（从 06-robustness.md 迁出）

> 由 [../../conventions/06-robustness.md](../../conventions/06-robustness.md) 迁出（原文搬移，未改语义）。正文只保留判据与接线，现场取证/根因叙述在此。

## 蓝屏复盘结论 + 任务鲁棒性三层防护 (重要, 2026-10-15)

**2026-10-15 蓝屏根因（微软官方实锤，非 USB 盘）**：BugCheck 0x133，WER 桶名 `0x133_ISR_dxgmms2!UnblockCpuWaiter`，cdb `!analyze -v` 栈回溯确认故障函数 `dxgmms2.sys+0x321bd`（DirectX 图形内核的 GPU 完成等待器），下方是 NVIDIA RTX 5070 驱动 nvlddmkm.sys（2026-07-02 版，注册表 Class\{4d36e968-...}\0000 实锤）——GPU 完成通知未按时回调，ISR 上下文高 IRQL 累计超时，看门狗主动蓝屏。当时在跑终末地自动化（9:21 启动，9:32 脚本异常，9:47:49 崩溃）。USB 盘抽风（UASPStor 129）是并行的另一个硬件问题，与蓝屏无因果。查显卡型号用注册表 `HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\000X`（DriverDesc/DriverVersion/MatchingDeviceId）；**dump 里的 AMDPCIDev.sys 是主板 AMD PCIe 驱动，不代表独显是 AMD**（本次误判教训）。分析工具：`<WindowsKits>\10\Debuggers\x64\cdb.exe -z <dmp> -y <Symbols> -sn -c "!analyze -v;q"`（-sn 禁网络符号防卡死；提权读 Minidump 用 ShellExecuteW runas）。

## 看门狗止损只管当前任务，不许连坐整批 (2026-11-16 实跑事故)

- **事故**：鸣潮 ok-ww 启动调用卡在 ShellExecuteW，看门狗 606s 无心跳止损；因为回调直接写批次级 `stop_current_task=True`，`task_batch_runner` 把鸣潮判成 `state=stopped`（用户终止）并在 `should_stop_batch` 分支静默 break——后面的终末地/暖暖/白荆/薅羊毛/异环/CJFlow 六个游戏一个没跑，统一重试也被 stop 标志挡掉。日志里甚至没有"用户已请求停止"，因为 break 发生在下一轮循环检查之前。

## 启动调用必须能被超时打断，不许把整批钉死 (2026-11-26 实跑事故)

- **事故**：无限暖暖 whimbox 的启动器是 `run_one_dragon.bat`，`_launch_normal` 用
  ShellExecuteW 拉起。09:33:26 调用进去后再没返回，任务线程整段卡死；心跳看门狗
  09:43 判定 625s 无心跳、dump 栈后只杀掉了游戏进程（`X6Game`），**杀不掉那个卡在
  Win32 调用里的线程**。12:38 电脑解锁后该调用返回 5（SE_ERR_ACCESS_DENIED，疑似
  安全警告/提权弹窗被取消），任务记「启动失败」；期间整批后续的白荆回廊/薅羊毛/CJ
  与 10:01 的 Qoder 定时任务一个都没跑（10:01 那条当时已排队、`last_fired_date`
  已写当天，随进程退出直接丢失）。

## ok 系日志监控三条口径：轮转误读 / 异常归属 / 停滞收口（2026-12-03 #634）

**事故**：12-03 蓝色星原 ok-ap 日常 #634。ok-ap 的委托战斗打不过 CHALLENGE FAILED，
脚本自己陷入「重开挑战」循环，11:34 起日志静默 6 分钟后抛 `Loop time out`。
GameAuto 侧三处缺陷把本该 3 分钟内完成的止损吞掉了。三处都不只影响蓝原——
所有走 ok-script 的（ok-ww / ok-ef / ok-nte / ok-ap）共用这套监控。

## 断线恢复策略：取证 OCR 判定 + 等网络恢复再重试（2026-12-05 #662 终末地）

**事故**：12-05 终末地 ok-ef 刷体力，第 4 轮结算后游戏与服务器断线，「与服务器
重连失败，尝试次数过多」弹窗盖住画面；ok-ef 恢复循环只会发 ESC（全被弹窗吞掉），
空转 1.5 分钟后抛 "Please start in game world and in team!"，监控 script_error
强杀（游戏+脚本已关）并留全屏取证。旧统一重试盲等 8 秒就重启——网络没恢复时
必然再挂一次。定案：ok-* 工作目录被脚本自动更新覆盖不在那边打补丁，恢复
策略落 game_auto 侧（`runtime/network_recovery.py`，挂在统一重试前）。

## OCR 引擎：onnxocr v6 单档（2026-11-07 晚定稿）

**背景**：XM「等待数据加载完毕」的目标字打在脚本右下 10px 小日志面板（灰字+花纹水印），老引擎全窗扫描必漏——检测器对大图降采样（limit_side_len 736）+ 密集 UI 小框竞争；原生截图实测，紧裁剪勉强能读但字符级噪声大。

## OCR 空格拆字：子串匹配前先去空白归一化（2026-11-08 XM 实锤）

- **事故**：2026-11-08 08:17 XM 步骤 6「同步限时活动勾选」（清单同步功能首跑），
  `script_checklist._click_tab` 匹配不到 "Uni ty" → 流程失败终止，脚本本体登录/页面
  全正常。修复后实锤帧正常命中并按顶部坐标点击。
- 回归：`tests/suite_script_checklist_tab_20261108.py`（实锤帧复现 / 精确文本 /
  多候选取 y 最小 / 无匹配不点击 / 静态防退化）。2026-11-29 增补复核与重试用例；
  2026-12-02 改为滚动复核后重写（见下节）。

## OCR 命中即存在：禁止用绝对坐标带拦点击（2026-12-02 定口径）

**事故**：白荆零售页左列入口写成「fy 0.44~0.53 窄带内命中才算数，否则点 (0.105,0.489)」。
2026-11-26 内容更新撤掉列首「有猫推荐」、整列上移一行（行距 74px），目标实际在
fy 0.421——**同一帧 OCR 明确读到了「有猫兑换」**，却因为不在预期带内被判"未找到"，
转去点写死坐标（落到了下一行「特级商店」），页面标记当然不出现，月度购买连续落空。
定口径依据：「明明识别到了文字却因为位置不在预期不敢点……这么做跟录制点击回放有啥区别？还快呢」。

## 清单勾选 = 像素级定位复选框，不猜固定偏移（2026-12-03 XM 假失败定案）

- **事故**：12-03 07:41 滚动找行、标签复核全部通过，仍失败在「已点击但未确认
  勾选：限时活动—圣光灵神能」。复核失败帧：**该行复选框本来就是蓝色已勾选**，
  点击和取色都打在复选框左侧空白区。
- **根因**：旧口径「复选框中心 = 行文本 box 左缘 − 3% 窗宽」两处失效——
  ① XM 2.6.8 窗口矩形 1409 宽而可见 UI 只占左侧 ~925，3% 算出 42px（真实
  方块中心在文本左缘**右侧** ~8px）；② OCR 有时把复选框并入词框、有时不并
  （11-07 版式方框在词框外 26px，12-03 版式并入），文本左缘相对方块的位置
  本身不固定。固定比例偏移怎么标定都会在某个版式上打偏，打偏后「已勾选」被
  读成未勾选 → 点空白 → 复核仍读未勾选 → 整步失败（12-02 及之前的多次
  「点击被吞」误诊同源）。

## OCR 结构化匹配：不要靠堆排除词 (2026-10-31)

**背景**：MiniMax 步骤4 目标「签到得」按旧逻辑（目标顺序 + OCR 顺序，先命中先返回）子串命中卡片宣传语「连续签到得更多积分」，点在文案中间，接口日志里根本没有 `signin/claim`。当天先加了 `ocr_exclude_texts`，但每遇到一句宣传语就要加一个排除词，不可持续。

## 流程窗口选择：置顶小窗劫持 (2026-11-17)

- **现象**：薅羊毛 QODER 步骤 1「打开权益中心」连败两轮，失败截图分别拍到 CrystalDiskMark / 桌面 / 黑屏（复盘质询「这是点到哪里去了」）。实锤是日志里的搜索区域 `region=(1768, 928, 51, 79)`——选中拿来识别的是 **Qoder Desktop Pet**（右下角 51×79 的置顶宠物窗），不是 Qoder 主窗口；在 51×79 区域里找 `qoder-权益中心.png`，模板图比整个区域还大，报 `needle dimension(s) exceed the haystack image or region dimensions`，重试 16 次全败。这三个步骤**都没有产生有效点击**（等待型步骤不点；点击型步骤在 `_ensure_visible` 就放弃）。同批 TELEAGENT/AStudio 报「目标窗口被遮挡约 100%」、TRAE 被 `'Agent [管理员]'` 遮挡，都是窗口选择/前台归属的同族问题。
- **根因**：`foreground_flow_runner._choose_best_window_for_flow` 旧排序 `(是否前台, 标题关键词, 面积, 当前句柄)` 把「前台」放第一位。置顶宠物窗 / 通知气泡 / 小部件长期占据前台，于是稳定胜出，面积只在第三顺位救不回来。`_find_window_by_filters`（跨进程按进程名/标题找窗口）同款排序同病。

## 托盘隐藏主窗 + 极小辅助壳窗（2026-12-08 灵犀实锤）

- **现象**：薅羊毛 LINGXI 步骤 1 两连败，失败取证图只有 **321 字节 / 16×16**（复盘质询
  「这是什么鬼」）。日志写的是「目标窗口被遮挡约 100%」「窗口 WGC 帧为空/全黑」，
  看着像采集通道坏了，其实**瞄错了窗口**。
- **根因**：灵犀客户端（Tauri）把主窗「灵犀AI助手」(1650×919) 收进托盘后
  `IsWindowVisible=false`，而进程里还留着一个**可见**的 16×16 辅助壳窗
  （标题 `com.cmcc.lingxi-assistant-siw`）与一个隐藏的 136×39 设备变更窗。
  旧 `_find_window_by_pid` 取 `EnumWindows` 命中列表的**第一个**，Z 序让壳窗排前面；
  `_filter_flow_window_candidates` 在「全是小窗」时原样回退，尺寸门槛兜不住；
  `_wait_window_for_flow` 又对标题不命中的窗**无条件**「按进程接管」——
  三条路任一条都能把壳窗扶正。

## 同 PID 模态弹窗不得算遮挡（2026-11-18 #431）

- **事故**：鸣潮 WuwaLauncher 11:37 启动官方启动器后弹「启动器版本更新」模态框（独立顶层窗 `krupdatereminderdlg`，同 `launcher_main.exe` PID）。`_window_obscured_ratio` 按 `WindowFromPoint` 归属采样，把同 PID 弹窗全部算成遮挡 → 比例 100% → OCR 防护拒绝识别；同时该窗口标题 `krupdatereminderdlg` 不含 `window_title_keywords`，`_find_window_by_filters` 也按归属不符跳过。于是步骤1 扫不到「更新」按钮，步骤3 点「进入游戏」被模态框吞掉，步骤4 等进程空转 40 分钟。

## 应用自己弹的活动遮罩：流程级 overlay_guard 兜底（2026-11-26 WorkBuddy 实锤）

- **事故**：11-26 21:03 WorkBuddy 每日领取，步骤4 点完「立即领取」（21:03:46）后应用弹出
  「WorkBuddy 成长计划」**整屏遮罩**（背景全暗、左侧头像与菜单被压住、卡片右上角只有一个
  不带文字的 ✕）。步骤6「重新点击菜单里的Buddy加油站」纯 OCR 找字，21:03:56→21:05:14
  连续 4 轮只读到遮罩内 22 个文本（WorkBuddy成长计划 / 我的 Buddy / 查看 Buddy图鉴…），
  0 命中；on_fail=retry_prev 回退的步骤5（头像模板）同样被遮罩盖住 → 死循环后记
  失败 **#514**，当晚 WoolFlow 汇总 WORKBUDDY 失败（#516）。证据截图
  data/artifacts/flow_failures/20261126_210514_WORKBUDDY_重新点击菜单里的Buddy加.jpg。

## 流程结束关闭进程 (重要)

- **2026-12-09 第五次返工：卡片路线整个作废，改「App 自领 + 菜单气泡 + 日志核验」**（12-05~12-08 连续四天 ❌ 的复盘）：
  - 12-04（5.11.3）流程点左下角轮换卡的「立即领取」，App 侧 48ms 内就出 `[Checkin] handleClaim`；12-07/08 升级 5.12.3 后点同一坐标，App 侧**零 handleClaim**，`today_checked_in` 始终 false——**桌面卡片路径在新版上点不动了**（12-06 人工领取能成功，说明账号/接口都好）。
  - 12-05 15:41 卡片在匹配与点击之间换成「去邀约」（去邀约≠立即领取，界面判定为最像），点击落空——**匹配成功到真正发点击之间有窗口**。
  - 12-08 的「到达确认」用「每日可领」判断，而轮播卡自己的文案就是「每日可领 100 积分」→ 在首页假通过，失败只是推迟到验证步。
  - 「今日已领取」这四个字只出现在轮换卡按钮上，卡片换页就没有；12-06 人工领取成功后卡片也不显示它——**拿它做非 optional 验证必然反复假失败**。
  - 现路线五步（2026-12-10 补了第 1 步）：①等 App 签到状态就绪（`wait_for_log` + `pattern` 等 `uiState:available|claimed`，`optional_if_missing`；12-05/07/08/09 的点击都比状态就绪早 2.4~4.0s，固定等 2s 仍会早 0.4~2s）→ ②点头像（`focus_settle_sec=2.0`，等 App 拉回签到状态后自动 `handleClaim`；12-08 那次头像点击比状态返回早了约 70ms，自动领取被 `!shouldShow` 跳过）→ ③`wait_for_log` 核验（15s）→ ④点菜单气泡「立即领取」（`optional_if_missing`，自领已成功就跳过；`ocr_region_frac` 限定头像菜单区域、`template_require_texts` + `ocr_anchor` 要求「Buddy加油站/每日可领」、`click_guard_missing_texts` 点前复核）→ ⑤`wait_for_log` 非 optional 终验（`since_step` 取④命中时刻，只认这之后日志）。
  - 两个新通用能力（2026-12-09）：`click_guard_missing_texts`（点击前时效围栏：目标文字已不在点击带就作废本轮点击，回匹配循环重找，不消耗重试次数）、`focus_settle_sec`（点击前等 App 状态回填，期间保持置顶并实时重算固定坐标）、`wait_for_log` 内建动作（`source` / `since_epoch` / `since_step`，只认指定时刻之后的日志，防读到昨天或人工代领的记录）。
- **2026-12-11 第六次返工：不是「点早了」，是「点歪了」**（#758 10:35 / #766 20:08 复盘，实测复现）：
  - `_window_rect` 的返回约定是 `(left, top, width, height)`，但 `_fixed_click_point` 按 `(left, top, right, bottom)` 去算 `width = rect[2] - rect[0]`、`height = rect[3] - rect[1]`——等于拿「宽 − 窗口左边」当宽、「高 − 窗口上边」当高。只有窗口贴在屏幕 `(0,0)` 时误差才为 0，所以全屏游戏流程一直没暴露。
  - WorkBuddy 窗口在 `(360,116)`、真实 `1200×800`，被算成 `840×684`：头像比例点从 `(27,778)` 变成 `(19,665)`，高了 113px 落在会话列表上，**一次都没点中头像**，App 侧自然零 `handleClaim`。12-05~12-11 六天全失败的直接原因是这个，而不是先前推断的「点击早于状态回填」（12-11 那天 `uiState:available` 比点击早 4s 仍零反应，已排除）。
  - 同一误解也写进了回归：`suite_wool_workbuddy_20261029` 的 fixture 用 `(100, 50, 2020, 1085)` 表达「1920×1035 窗口平移到 (100,50)」，在真实约定下等于「2020×1085 窗口」，断言把错误口径一起锁住了、还挡住了发现 bug。已改为 `(100, 50, 1920, 1035)`，并新增 `tests/suite_click_fixed_rect_20261211.py`（非零原点换算、贴 `(0,0)` 旧行为不变、配置头像点落在头像圆内、源码不再出现 `rect[2]-rect[0]`）。
  - 同日把第 ③ 步（点头像后等自动领取）改 `optional_if_missing`：它是提速用的快路径，不是领取门槛。**此前它一失败就 `retry_prev` 回到第 ② 步，循环三次后整条流程终止，真正去点菜单气泡「立即领取」的第 ④ 步六天一次都没跑到**；领取成不成改由第 ⑤ 步非 optional 终验把关。

## UIPI 权限护栏（2026-10-20 白荆实测，重要）

- **现象**：目标游戏以**管理员**运行时，普通权限进程的所有合成点击（pyautogui/SendInput/mouse_event）被 Windows **静默拦截**——鼠标会动、游戏没反应，流程表现为"每步匹配超时/未匹配模板"，极易误判成 UI 改版或坐标失效。
- **根因**：UIPI（User Interface Privilege Isolation）阻止低完整性进程向高完整性进程窗口发送输入。

## 长等待循环必须每轮打任务心跳 (2026-11-05)

- **2026-11-09 起心跳已内建（审计 P1-2 铺满）**：`task_heartbeat_watchdog` 新增
  thread-local 桥——`execute_task` 入口 `set_thread_heartbeat(self._heartbeat.beat)`
  / finally 清除，任务线程内**所有**长等待循环调 `beat_thread_heartbeat()` 续命
  （foreground_flow_runner 的 `_heartbeat_beat()` 包装：步骤匹配循环 /
  `_sleep_interruptible` / `_wait_window_by_pid` / `_wait_window_for_flow` /
  `_wait_script_update_exe` / 确认策略三函数；controller `_wait_game_window_ready`
  走 `_watchdog_beat()` 防御式出口——`__new__` 测试桩没有 `_heartbeat` 时静默跳过；
  ok_ww 的 NTE 启动后点击链窗口等待同样接线）。run_flow 此前全函数 0 处 beat，
  本机 WuwaLauncher 等待模板 3600s > 600s 阈值必然被误杀——11-05 只补一个循环
  是同类位点的第一个。**新增等待循环调 `_heartbeat_beat()`（fff 内）或
  `self._watchdog_beat()`（controller 内）即可，不用透传 watchdog 实例**。

## 日志队列断流自愈：哨兵 + 原子重建（2026-12-06）

- **事故**：12-06 18:03:49 起 auto_runner.log 静默断流 30+ 分钟，但任务照常跑
  （OCR 快照、sqlite 落库全正常）——QueueListener 消费线程死亡后，业务线程
  `logger.*` 只是内存入队即返回，没人消费。排查时被日志骗了两轮（先误判
  TELEAGENT 卡死、又误判失败是图标残留），最后靠 sqlite daily_progress 与
  ocr_debug 快照时间戳才定案。**数据层比日志层可信，断流时日志会骗人。**

## 「未找到窗口」出口必须落诊断 + 失败记录（2026-12-06）

- **事故**：WoolFlow 五连败（WORKBUDDY/CODEARTS/ASTUDIO/DUMATE/RACCOON）每个
  约 53s（startup_wait+45s 窗口超时）静默收场——无日志、无失败记录、无截图，
  事后无法区分「单实例交接」与「进程名失配」。

## 后台 runner 一律收 stop_check，不许只收 logger (2026-12-12 用户「停不了」)

- **事故形态**：`data/logs/auto_runner.log` 12-12 10:01——定时任务拉起 QoderFlow，
  批次开头先跑收尾补漏的月商店，`[AZUR_MONTHLY] 已启动 launcher.exe PID=19772`
  之后用户连点 8 次停止（10:01:43.978~10:01:45.679，八条
  `[Bridge] 用户请求停止任务`），流程毫无反应，日志到此断掉。
- **根因**：`background_template_runner` 里月商店/周常/版本商店三个门控
  （`_run_monthly_flow` / `_run_weekly_flow` / `_run_version_cycle_flow`）内部
  都是 `run_flow(logger, flow_key)`，**不传 stop_check**；而
  `foreground_flow_runner._stop_requested(None)` 按设计返回 False（兼容旧调用方）。
  于是流程一旦进商店，就得开客户端→走商店→购买→关客户端全程跑完，几分钟内
  点停止等于没点。`run_xm/cj/wool_*` 早就接了 stop_check，只有这三类漏了。

> AI生成
