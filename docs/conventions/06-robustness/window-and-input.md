# 窗口、遮挡、输入与进程清理

> 从 [../06-robustness.md](../06-robustness.md) 按主题拆出（原文搬移，未改语义；标题统一为二级以便归入本篇）。

## 流程窗口选择：置顶小窗劫持 (2026-11-17)

- **修法**：统一 `_flow_window_sort_key` = `(标题关键词, 面积, 前台, 当前句柄)`；并在**关键词过滤之前**先过 `_filter_flow_window_candidates` 尺寸门槛（`MIN_FLOW_WINDOW_WIDTH/HEIGHT` = 200×120，小于阈值视为宠物/气泡/工具窗；全是小窗时原样回退，迷你模式应用不会没窗口可用）。**顺序关键**：反过来先按关键词过滤的话，「标题含关键词的宠物窗」会把不含关键词的真正主窗挤出候选，门槛白设。
- **排查手法**：`flow_failures.window_title` + 失败日志里的 `region=(left, top, width, height)` 能直接看出选中的是不是主窗口——客户端主窗口至少几百像素，出现个两位数宽高必是宠物/气泡/工具窗。
- 回归：`tests/suite_flow_window_pick_20261117.py`（尺寸门槛纯函数 / 事故复现 / 先尺寸后关键词 / 双大窗取面积 / 只有小窗回退 / 关键词优先 / 句柄稳定性 / `_find_window_by_filters` 同源）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 托盘隐藏主窗 + 极小辅助壳窗（2026-12-08 灵犀实锤）

- **修法**：
  1. `_find_window_by_pid` 改为按 `(够尺寸, 面积)` 取主窗；
  2. 标题不命中关键词的候选加尺寸门槛（`_find_window_by_filters` 与
     `_wait_window_for_flow` 各一处）。**边界**：标题**命中**的小窗仍走「全是小窗」
     回退（迷你模式应用要用）；标题不命中但够尺寸的大窗仍按旧口径接管
     （WorkBuddy 这类改名双进程要靠它）。
  3. `reuse_existing_window` 流程补「隐藏主窗可唤回」：`_find_hidden_main_window`
     在进程内找标题命中、够尺寸、当前隐藏的顶层窗，`_reveal_hidden_window` 用
     `ShowWindow(SW_RESTORE)` + `SetForegroundWindow` 唤回后直接复用。**不要**指望
     「重拉 exe 唤出」：单实例应用收到启动请求只会激活已有实例再退出，窗口仍隐藏。
- **排查手法**：取证图字节数（<1KB）和尺寸就能一眼定性；再按 `flow_failures.hwnd`
  枚举该 PID 的全部顶层窗（含 hidden）看有没有标题命中的大窗。
- 回归：`tests/suite_lingxi_tray_shell_window_20261208.py`（5 组：主窗优先 / 小壳窗拒收 /
  `<wait_window_for_flow>` 不盲接管 / 隐藏主窗识别 / 唤回成功与诚实失败）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 同 PID 模态弹窗不得算遮挡（2026-11-18 #431）
- **口径**：遮挡防护的目标是拦截**其他进程**窗口的文字污染；目标应用自己的模态/提醒窗属于同一应用内容，必须放行。`_window_obscured_ratio` 对 `WindowFromPoint` 命中窗口与目标窗口 PID 相同的情况不计覆盖（`_foreground_click_block_reason` 早在 11-17 已同口径放行同 PID 点击）。
- **配置侧**：标题「启动器版本更新」同样含「更新」，`legacy` 子串匹配会先点标题。步骤配 `ocr_match_mode: "exact"` 只匹配正文按钮；WuwaLauncher 步骤1 已接线。
- 回归：`tests/suite_wuwa_launcher_update_modal_20261118.py`（同 PID/跨进程遮挡比例、exact 避开标题、两份 flow_configs 接线）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 前台点击防护：拒点不是终局，要重试并取证（2026-12-29 XM #1108）
- **事实**：07:39 XM 步骤3「进入脱机」模板已命中 (518,283)，发点击前硬闸判定「目标窗口
  不在前台（前台 HWND=131984 标题为空，目标 HWND=723326）」→ 零输入拒点。这是防护该有的
  行为（11-17 测速软件抢前台时就是它挡住了乱点），问题在**之后**的处理。
- **旧行为（三处一起坏）**：① `_click_window_local` 只抢 1 次前台（0.12s 后一次）；
  ② `run_flow` 收到 `clicked=False` 直接 `return False` —— 步骤配的
  `on_fail=retry_step` / `max_attempts=3` 一次都没生效，`_collect_failure_evidence`
  也没走，落库「截图=无」，事后无法确认抢焦点的是谁；③ XMFlow 属 standalone，
  被 `retry_candidates` 的 `not is_standalone_task(...)` 挡在统一重试外，当天再没跑过。
- **现口径**：
  1. 抢前台按 `FOREGROUND_FOCUS_RETRY_DELAYS=(0.12, 0.3, 0.6)` 多轮（累计 ~1s），
     仍抢不到才拒点；拒点本身不变，**始终零输入**（不许为了「跑通」放宽这一条）。
  2. 拒点并入「未匹配 / 确认失败」同一条重试链：`_next_step_after_failure`
     （`on_fail` / `max_attempts` 生效），每轮重试前重新聚焦 + `CLICK_GUARD_RETRY_DELAY_SEC`
     退避（`_sleep_interruptible`，可被停止打断）；**重试耗尽后补采一次取证帧**，
     error 写真实拒点原因，不吞成「未匹配模板」。
  3. 拒点日志带**前台窗口进程名**（`_hwnd_process_label`）：标题为空的抢焦点窗口
     （桌面壳/常驻程序/输入法状态窗）光看 HWND 认不出是谁。
  4. 统一重试入选口径收敛到 `task_batch_runner._select_retry_candidates`：`state="failed"`
     且非熔断即重试，**standalone（XM/Wool/Qoder）不再豁免**——它们是不启游戏的虚拟任务，
     重跑各自幂等（XM 重入步骤、Wool 逐站「已领取」识别、Qoder skip_if_done），
     整批更新跳过的羊毛是 `skipped` 天然不入选。CJFlow 排批次末尾单独跑、本就不进 `app_results`。
- 回归：`tests/suite_click_guard_retry_20261229.py`（23 项：诊断/抖动自愈/fail-closed/
  retry_step 语义/run_flow 端到端重试+取证/重试入选口径）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## ok-ef 自定义任务切前台：`ensure_in_front()` 返回 True ≠ 真切过去（2026-12-30 终末地分拣实锤）

- **事实**：ok-ef `HwndWindow.bring_to_front()`（`ok/device/capture_methods/hwnd_window.py`）的
  `_activate_hwnd` 在 `SetForegroundWindow` 被 Windows 前台锁拦下后走 Alt 轻敲/置顶抬升兜底，
  **最后无条件 `return True`**；调用方 `task.ensure_in_front()` 也不校验。终末地「分拣吧！管礼员」
  首跑就是这样：任务以为切到游戏了，实际前台仍在别的程序（ok-ef `update_window_size` 日志
  `visible:False` 一直没翻 True），小游戏失焦自动暂停+整屏虚化 → 画面锚点不命中，6s 后误报
  「请先手动进入小游戏」。
- **口径**：自定义任务需要游戏在前台时，不要只调 `ensure_in_front()` 就信；**以
  `win32gui.GetForegroundWindow() == 游戏 hwnd` 为准校验**，失败再逐级重试：
  常规 `ShowWindow/BringWindowToTop/SetForegroundWindow` → Alt 轻敲（按下必须抬起）→
  `HWND_TOPMOST→HWND_NOTOPMOST` 抬升 → `AttachThreadInput` + `SetForegroundWindow/SetFocus` →
  在窗口未被遮挡的安全空带上真点一下（`WindowFromPoint` 顶层窗口是目标窗/同 PID 才点，
  落点被别的窗口盖住就放弃，绝不误点桌面/ok-ef）。参考实现：
  `tools/ok_ef_tasks/gift_sorting_task.py` 的 `activate_window()` / `click_window()`。
- **诊断**：失败日志带当前前台窗口的 hwnd/class/title/process（`describe_window`），否则
  事后不知道是谁抢了焦点（同 12-29 前台点击防护的 `_hwnd_process_label` 口径）。
- 回归：`tests/suite_endfield_gift_sorting_20261229.py` 失焦恢复 7 组（fake win32：逐级成功路径 /
  AttachThreadInput 配对释放 / 点击兜底 / 遮挡不点 / 运行中失焦切回 / 虚化点击恢复 / 失败报因）。
- **补（2026-12-30 23:06 复跑）**：`GetForegroundWindow()==游戏 hwnd` 只校验调用后瞬间仍不够——
  终末地游戏有自有的平台窗口 UIPlatform（`PlatformProcess.exe`，Qt5158QWindowToolSaveBits，
  owner 链根=游戏主窗口），`SetForegroundWindow(主窗口)` 后约 0.2s 前台就被它抢走；旧代码误判
  「已切回」后整局空转（125s、0 次按键）。另外点击时「同 PID 窗口也放行」有坑：点到 owned 窗口
  只会激活它自己。口径改为：**点击只认顶层落点就是游戏主窗口本身**；抢前台后必须**连续稳定
  0.35s（每 0.05s 轮询）** 才算成功，中途被抢判失败；先真实点击（用户同款，激活的是主窗口本身）
  再走 API 逐级；仍被抢时临时隐藏游戏 owned 窗口/游戏目录下的 platform 进程窗口（`SW_HIDE`，
  收尾 `SW_SHOW` 恢复）。参考实现同文件 `activate_window()` / `_foreground_holds()` /
  `_suppress_focus_thief()` / `get_root_owner()`；回归新增 owner 链（多层/成环）、点击优先、
  API 被抢不算成功、隐藏兜底与收尾恢复、始终不稳 6s 内明确 FAIL。
- **纠正（2026-12-31 00:03 复跑）**：UIPlatform 不是抢焦点的外来窗口，而是**游戏自有的游戏内网页
  窗口**（`PlatformProcess.exe` 承载活动页/网页小游戏，`Qt5158QWindowToolSaveBits`，owner 链根=
  游戏主窗口）。把它当抢焦窗口 `SW_HIDE` 会让活动页直接消失；反复顶主窗口/隐藏它还会让前台
  来回跳、ok-ef 卡顿且切不出前台（`update_window_size` 的 `visible` 与 overlay 每 ~0.2s 翻转）。
  口径改为：**游戏自有窗口（owner 链根=游戏主窗口）和游戏目录 platform 进程窗口都算游戏在前台**；
  绝不隐藏；需要切回时优先切回上次在前台/可见的游戏自有窗口（而不是硬切主窗口）；它在前台时用
  桌面抓屏取帧（内容不在主窗口 WGC 里）、校验「前台是游戏窗口家族」后直接发键。参考实现
  `is_game_window()` / `find_game_overlay_hwnds()` / `grab_screen_frame()` /
  `press_key_foreground()`，均在 `tools/ok_ef_tasks/gift_sorting_task.py`；上一段的
  `_suppress_focus_thief()` 已删除。

## 应用自己弹的活动遮罩：流程级 overlay_guard 兜底（2026-11-26 WorkBuddy 实锤）

- **为什么步骤级 dismiss_texts 不够**：那套机制要求「弹窗上有字可点」（「今日到账」/「点击屏幕继续」）；
  这种活动遮罩的关闭键是纯 ✕ 图标，OCR 读不到，只能靠按键或模板。
- **口径**：run_flow 每个步骤开始前，若流程配了 **overlay_guard**（流程级，步骤级可覆盖），
  先做一次窗口 OCR，按「归一化后包含」数命中条数；达到 require 条就依次执行 actions
  （key 扫描码按键 / template 点关闭钮 / click_frac 比例点），每执行一条 settle_sec
  后重扫，特征消失即判「遮罩已关」并**继续当前步骤**；全部动作无效则只告警、按既有
  「未匹配 → 重试」路径走，绝不静默改流程状态。不配 overlay_guard 的流程零开销（一次 OCR 都不做）。
- **预算**：max_dismiss 只在**真的识别到遮罩**时才计一次（不是每步都计），否则 7 个步骤各扫一次
  就把预算耗光、真弹遮罩时反而不兜底；关不掉的遮罩最多拖两次，避免每步都白等 settle_sec。
- **✕ 模板怎么来的、为什么只用 1.0 尺度**：assets/templates/hy4-成长计划关闭.png 是从事故截图
  实锤帧裁的 40×40（弹窗右上角 ✕ 圆形钮，中心 (1395,232)@1920×1035）。同帧自匹配 1.0，但
  **0.8/1.25 尺度会以 0.79~0.81 分数命中别处**（(1548,498)），所以配置里把该动作锁成
  scales:[1.0] / confidences:[0.9]——多尺度搜索对这个低对比小圆钮是纯风险。
- **ESC 尚未实机验证**：11-26 晚想复现时 WorkBuddy 拉不起来（桌面正在跑游戏/其他应用），
  ESC 作为第一动作是先验最可能有效的通用手段，✕ 模板是有实锤位置的兜底。**首次实跑要看日志**
  [WORKBUDDY] 遮罩兜底：… / 全屏遮罩已关闭（剩余特征 …）；若 ESC 既没关掉也没副作用，
  日志会接着打 遮罩兜底：点击 hy4-成长计划关闭.png @ (x,y) -> True，两种都失败才告警
  遮罩关闭失败。届时补新的关闭手段只需往 overlay_guard.actions 里加，不用改执行器。
- **顺带堵住「闭眼点模板」（同批问题3）**：步骤4 的 hy4-立即领取.png 是 58×30 的黑色小按钮，
  以前只要模板相似就在 (229,958) 点下去，没有页面上下文校验。新增步骤字段
  **template_require_texts**：模板命中后必须再用 OCR 看到指定页面特征（WorkBuddy 配
  「Buddy加油站 / 每日可领 / 今日已领取」），看不到就丢弃本次命中、改走 OCR 判定
  （OCR 侧另有 ocr_anchor: {texts:[...], required:true} 同口径拦截）。步骤3/4 同时开
  ocr_debug_snapshot，下次再出问题先看标注图再改配置。
- **页面级特征校验拦不住「同页隔壁卡片」**：`template_require_texts` 只回答「这页
  有没有这个词」，控件密集/配色雷同的页面（绝区零手机菜单粉色双卡）页面对、点错
  照样放行。需要几何上下文时配 **`template_require_near`**（特征命中点距模板命中点
  的容差，按窗口高度比例，1080p 下 0.16≈173px）：超容差即丢弃模板、改走 OCR；
  不配就保持页面级语义（WorkBuddy 的特征是页标题，本来就离按钮很远）。
  实锤与数值见 04-game-flows「后勤商店入口误点兜底」，回归
  `tests/suite_zzz_shop_entry_gate_20261202.py`。
- **回归**：tests/suite_wool_overlay_guard_20261126.py（实锤帧 22 条 OCR 命中 3 条特征 / 聊天页
  「做任务赢积分好礼」不误报 / 动作顺序与预算 / settle 被停止 / 模板门控四态 / 双份配置接线）
  与 tests/suite_wool_trae_yearly_report_20261223.py（多组调度与预算共用 / 文字带与 ✕ 模板
  双判据 / schema 六种失效形态）。
- 配置位置：flow_configs(.example).json → WORKBUDDY.overlay_guard（texts / require /
  actions / settle_sec / max_dismiss）。
- **一个流程可以挂多组**（2026-12-23 TRAE 年度报告卡 #1011）：`overlay_guard` 写成列表时
  逐组识别、各组执行自己那组 `actions`、`max_dismiss` 预算仍共用一份。同一应用挂着几种
  互不相干的遮罩时别硬塞成一份——`band` / `detect_region` / `region` 只有一套，混写会
  互相污染。每组的判据可取「文字特征 + band」或「图标模板 + detect_region」，任一命中
  即算在场；关不掉仍只告警、按既有「未匹配 → 重试」走。
- **配置写错是静默失效**：`flow_config_schema` 现校验 `overlay_guard`（dict 或 dict 列表；
  空列表 / 既无 `texts` 又无 `detect_template` / 动作类型拼错 / 模板文件不存在 /
  `band`、`region`、`click_frac` 比例越界，一律 error 级拒绝执行）。没有这层校验时，
  守卫哑火只能等某一步反复未匹配才暴露，很容易被误读成「模板过期」。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 流程结束关闭进程 (重要)

- `runtime/foreground_flow_runner.py` 的 `close_flow_processes(logger, flow_key, pid, process_names)` 是统一收口：先按 PID 杀**整棵进程树**（`ProcessSupervisor.safe_kill_process`），再按 `window_process_names` **按名兜底**清残留。
  - Electron 类应用（TRAE SOLO / MiniMax Code / WorkBuddy）由启动器拉起子进程，只 `terminate()` 启动 PID 会留下真实窗口进程 —— 必须按名兜底。
  - **自身保护**：`_protected_pids()` = 当前进程 + 全部祖先 PID，绝不在清理时自杀（WORKBUDDY 流程与 GUI 宿主同名，靠这个保护）。
- `run_flow` 用 `try/finally` 保证收尾：`close_process_on_finish=true` 时成功/失败都关；`close_process_on_fail=false` 可只在失败时保留进程便于排查。
- **例外**：`stop_after_step` 提前返回（XM 后台流程跑到"运行中确认"）**不会**关闭进程 —— 挂机类流程要继续跑。
- 薅羊毛集合（`background_template_runner.run_wool_background`）对每个子流程额外兜底关闭，默认关闭、`close_process_on_finish=false` 才保留，日志尾缀 `（已关闭程序）` / `（程序保留）`。集合清单以代码为准：`WOOL_FLOW_KEYS = MINIMAX / WORKBUDDY / TRAE / QODER / TELEAGENT / CODEARTS / ASTUDIO / DUMATE / RACCOON / DOUBAOWORK`（10 来源，2026-12-02 对齐；本行写于 4 来源时代，后续新增见 07 分篇各节）。**注意这是按进程名批量清理**——目标应用可能正承载本程序（例如商汤小浣熊、豆包工作这两条流程的宿主就是它自己，后者还是本 Agent 的直接父进程），这类流程必须 `close_process_on_finish/fail=false` + 内建动作按 pid 精确关闭，见 07 分篇「商汤小浣熊 每日打开」「DoubaoWork 每日打开 5 秒」。
- **假成功事故（2026-10-21 WorkBuddy，复盘定案）**：`optional_if_missing: true` 的步骤找不到元素时**直接跳过并报成功**——WorkBuddy 流程 11 秒没等到「立即领取」按钮（单实例应用，用户旧会话的加油站弹窗早已自动消失）→ 跳过 → 报 ✅ 实际没领。**规则：optional 的点击/等待步后面必须跟一个非 optional 的验证步**（确认达成态，如 MINIMAX 的「今日已签到」二步结构），否则弹窗不在时无法区分"已领取"和"没领到"。
- **用户正在用的软件：默认不关，但尊重显式勾选**：WorkBuddy 是日常聊天软件（GUI 还常从其进程树外启动，`_protected_pids` 护不住），默认 `close_process_on_finish/fail=false`；TRAE/QODER 是同类 IDE，默认建议 false。**但用户可以在 GUI 薅羊毛页显式勾选「完成后关闭」，勾选后必须执行**——2026-10-30 定案关 WorkBuddy/Qoder，曾加过 `PROTECTED_CLOSE_FLOWS` 硬保护并锁 QML，后已撤掉。禁止再用代码拦截用户的显式关闭选择。
- **弹窗是自动轮换的展示卡（2026-10-21 三张截图实测修正）**：WorkBuddy「Buddy加油站 每日可领 100 积分」弹窗为左下角**轮换 carousel**，至少三张卡（加油站→积分包购买→做任务赚积分），所以「立即领取」按钮**只有轮到的那个间隙可见**。展示一段时间后会整体退场，**悬停不唤回、二次启动不重弹**（单实例）。靠它领不可靠——实测存在"延迟太高点错"风险（轮换场景下匹配→点击间隙卡片转走），仅靠确认失败重试兜底不够。
- **常驻入口（2026-10-21 定案）**：**左下角头像 → 菜单「Buddy加油站」→ 加油站页面**（可领时显示「立即领取」，已领显示「今日已领取」，积分余额在头像菜单里可见）。头像菜单任何时候都能打开，不依赖轮换弹窗。头像走 `click_fixed` 窗口比例坐标（1920x1035 基准 `(43,1006)`，定案参照 `x=95` 左移 52）。
  - **「领没领到」只看 App 日志**（`%USERPROFILE%/.workbuddy/logs/main.log`，JSON 行）：`[Checkin] claimDailyCheckin success`（接口成功，最硬）/ `handleClaim skipped: today already checked in`（当天早先已领，幂等通过）/ `fetchCheckinStatus ... today_checked_in:true`（服务端确认）。所以不把轮换卡上的「立即领取 / 今日已领取」当证据——它只能说明卡片长得像。
  - 回归 `tests/suite_workbuddy_logverify_20261209.py`（日志三类证据 + since 过滤 + 时效围栏 + 接线 + 双份配置 5 步契约，含真实日志行格式）与 `tests/suite_workbuddy_logwait_20261210.py`（`wait_for_log` 的 `pattern`：状态就绪命中、旧行不认、非法正则/未知来源报错、optional 语义）。
- **领取后加油站页面会整个关闭（2026-10-27 实锤，假失败事故）**：10-27 流程点完「立即领取」（领取成功）后页面退回底下的聊天窗口，验证步在 74 秒里扫了 15+ 轮都找不到「今日已领取」→ 判 ❌，用户实看已领取。修复即在点击与验证之间插两个 optional 重新导航步——页面还开着时头像被盖住、超时跳过，验证照常命中；页面关了则重新进站再看。**不能**删掉非 optional 验证步来"修"这个问题（会退回 10-21 假成功事故）。
  头像区不再依赖模板：2026-11-27 用户更换头像后 `hy4-左下角头像.png` 失配，WorkBuddy 5.11.3 第一歩即失败、根本没到领取。现按定案固定区点击：历史成功点 `(43,1006)@1920x1035`（参照 `x=95` 左移 52），配置写 `x_frac/y_frac` 随窗口等比缩放；缺失或越界坐标拒绝点击。回归 `tests/suite_wool_workbuddy_20261029.py`（固定坐标换算/双份配置/八步结构），参考截图固化在 `artifacts/ref_workbuddy_*_20261021.png`。
- **挂机类流程禁止开启关闭**：`CJ`（重聚脱机）是挂机流程，跑完必须继续运行，`close_process_on_finish` 与 `close_process_on_fail` 均为 `false`，配置里已加 `_comment` 标注，不要改。XM 走 `stop_after_step="运行中确认"` 提前返回，同样不关。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 通用名启动器只按 PID 清理（`cleanup_by_pid_only`，2026-12-12）

- **适用**：启动器文件名是通用名的游戏——白银之城 / 逆水寒的根 stub 都叫
  `Launcher.exe`，蓝原、鸣潮的官方启动器也叫 `launcher.exe`。按游戏开
  `apps.<App>.cleanup_by_pid_only: true`（写在 `games/<game>.py` 的
  `default_app`；白银之城、逆水寒均已开——逆水寒 2026-12-14 补开，当天
  12:51 启动前预清理按名杀 `Launcher.exe` 把蓝原 5 个启动器进程一起误杀），
  **默认关，其余游戏行为不变**。
- **为什么**：`automation_controller` 有三处从 `launcher` 的文件名**推导**出按名
  杀（大小写不敏感、全机通杀）——①`_kill_related_processes` 的「额外终止启动器
  主进程」与 normal/script 型脚本名兜底；②启动前预清理
  `_cleanup_stale_script_before_launch`（同函数 + 路径发现回写的
  `script_process_name`）；③收尾轮询扫杀 `_sweep_post_close_launcher_once`
  （`_kill_related_processes` 尾部与任务间隔冷却期 `_cooldown_before_next_task`
  都在调）。另有一处认错人：`_launch_normal` 用**子串**匹配找启动器 PID，
  `launcher.exe` 会命中同时在跑的 `WuwaLauncher.exe` / 别家的 `launcher.exe`，
  记成 `script_pid` 后收尾连坐杀整棵树。
- **契约**（`AutomationController._cleanup_by_pid_only`）：只关「由文件名推导
  出来的按名杀」。**显式点名**的 `cleanup_processes` / `cleanup_cmd_patterns` /
  `close_launcher_processes`、扫游戏 exe 同目录的兜底窗口都照旧生效——这些
  名单里仍然禁止写 `launcher.exe` 这种通用名，它们是漏杀时的补刀口，不是绕过
  开关的后门。游戏进程仍按它独有的进程名杀（任务开始前本来就会清掉同名残留）。
  按安装目录的 `_kill_processes_under_roots` 也不受影响，前提是 `launcher`
  所在目录是本游戏独占的安装根（不能是公共父目录 `<ProgramFiles>\Game`）。
- **怎么认「自己的进程」**：`_start_launcher` 把 CreateProcess 返回的 PID 记到
  `_last_launch_pid`（每次调用先清，ShellExecuteW 通道 / 失败保持 None），
  `_launch_normal` 在该模式下只认这个 PID、不再按名找；拿不到 PID（`.lnk` /
  网址走 ShellExecuteW）就**不认领**——宁可不杀，也不认错。`execute_task` 启动
  后立刻把该 PID 的快照记进 `runtime_processes["launched"]`（必须先于「剥包装器」
  ——那一步换成的是子进程快照，PID 已经不是 `script_pid`）。
- **按 PID 杀之前先核对身份**（`_is_owned_pid_alive`）：PID 存活 + 创建时间与
  登记值一致（留 2 秒容差：psutil 的创建时间基于系统时钟，任务期间 NTP / 手动
  校时会让启动时与收尾时两次读取有少量偏差；同一时刻重复读是稳定的）+ 进程名
  一致（大小写不敏感），三者都对了才杀；登记快照缺失也不杀。stub 型启动器拉起
  真启动器后秒退，任务却能跑半小时，光凭 PID 杀可能杀到系统回收后分到这个 PID
  的别的程序。
- **扫杀的游戏目录扫描也只按路径清（2026-12-15 实跑补漏）**：
  `_sweep_post_close_launcher_once` 原来还会扫 `game.exe` 所在目录里的
  `*launcher*.exe` 文件名加进**全机按名**候选（逆水寒 `game\Launcher.exe` 正是
  通用名）——`cleanup_by_pid_only` 只跳过了 launcher/launcher_options 两路，
  12-15 提权实跑带着一个 `.temp` 同名 `launcher.exe` 占位进程，启动前清理阶段
  （`_cleanup_stale_script_before_launch → _kill_related_processes → 扫杀`）就
  把它误杀了。现在 PID-only 下目录里扫出的 launcher 文件名不再进全机候选名，
  只清 exe 路径确实在该游戏 `game` 目录内的同名进程（「本游戏目录内」兜底保留）；
  非 PID-only 行为不变。`suite_pid_only_cleanup_20261212` [9] 复现现场。
- **代价是漏杀不补**：stub 退出后本轮进程树就断了（runas / 提权链的父 PID 不是
  stub），真启动器及其子进程不在树里，游戏关闭后会留着。出现「残留启动器自我
  激活抢前台」（04 分篇鸣潮 2026-11-15 那种事故）时，用**明确点名**的
  `close_launcher_processes` 补（名字必须唯一），不要去关开关。包装器型启动器
  （.bat → cmd.exe → 引擎）同样只管得到 cmd 还活着时的那棵树，引擎残留靠
  `cleanup_cmd_patterns`。
- 回归 `tests/suite_pid_only_cleanup_20261212.py`（收尾 / 预清理 / 扫杀 / 认
  PID / 身份核对，外加开关关着时旧行为不变的对照；[8] 复现 12-14 逆水寒
  启动前预清理误杀蓝原 5 个启动器的现场；[9] 复现 12-15 轮询扫杀把游戏目录
  扫出来的通用名 `Launcher.exe` 拿去全机按名杀的现场）。**教训**：新游戏档案若启动器
  文件名是通用名（`launcher.exe` 等），必须在 `default_app` 开
  `cleanup_by_pid_only`，漏开会从三处推导名单里复现同类误杀。

## UIPI 权限护栏（2026-10-20 白荆实测，重要）

- **解法**：本程序必须同样以管理员运行（`start_gui_admin.bat` / `00_START_HERE_GUI_ADMIN.bat` 自带 `Start-Process -Verb RunAs` 自提权）。GUI 设计上就是提权跑的；手动跑脚本验证时也要提权（UAC 弹窗需用户点"是"）。
- **护栏**：`foreground_flow_runner._uipi_block_reason(pid)`（`_process_is_elevated` 读 TokenElevation）在 `run_flow` 窗口就绪后预检——仅"本程序普通 + 目标管理员"才拦，报可行动的错并直接失败，不再让步骤匹配超时把问题带偏。回归：`artifacts/test_uipi_guard_20261020.py`（8 组权限组合）。
- **排查手法**：`psutil` + `OpenProcessToken`/`GetTokenInformation(TokenElevation=20)` 比对两进程权限；提权后同坐标点击立即生效即可实锤。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 绝区零 Unity 启动器：提权 + 按住，两个条件缺一不可（2026-11-04 实机）

- 用户当场开着游戏，做了两次实验：普通权限 `data/artifacts/probe_zzz_click_20261104.py`、
  管理员权限 `data/artifacts/probe_zzz_click_admin_20261104.py`（由
  `Start-Process -Verb RunAs` 启动，结果写 `zzz_click_probe_admin_result.json`，
  前后截图同目录）。窗口 `ZenlessZoneZero.exe` PID 37532 (0,0,1920,1080)，
  OCR 命中「点击进入游戏」@ (961,887)。
- **普通权限**：`_uipi_block_reason(pid)` 实锤「游戏管理员 / 脚本普通权限，
  UIPI 静默拦截所有合成点击」；前台 guarded、前台按住 80ms、后台 PostMessage
  三种全无效，3s 后按钮仍在。截图只有登录页电视宣传画面轮播（再次说明
  背景动画会骗过像素差判据），按钮没动。
- **提权后**：`elevated_self=true` / `uipi_reason=""`，但**瞬时 `pyautogui.click`
  仍然点不动**（guarded 步骤 `button_still_there=true`）；只有 `mouseDown`
  按住 80ms 再 `mouseUp` 才在 3s 内出现「登录成功」+ `UID:21000091`。
- **结论**：11-04 `ZZZ_MONTHLY` 08:10 / 10:10 / 14:25 三次
  「点击进入游戏：元素 10s 未消失」不是模板/坐标/确认策略问题，是
  **权限 + 点击注入**：GUI 必须提权（护栏在 `run_flow:2144`），且 Unity
  启动器按钮必须按住。后台 PostMessage 首发 + 前台瞬时兜底（11-03 的改法）
  两个条件都不满足，所以三次全废。
- **修法**：新增 `foreground_flow_runner._pyautogui_click_held`、
  `_click_window_local(hold_sec=)`、`run_flow` 读步骤级 `click_hold_sec`；
  两份 `flow_configs` 的 `ZZZ_MONTHLY` / `ZZZ_NOTORIOUS_HUNT` 第 1 步改成
  `background_click=false` / `click_fallback=false` / `click_hold_sec=0.08`。
  默认 0 保持其它流程旧行为；后台 PostMessage 成功时自动忽略 hold。
- 回归 `tests/suite_zzz_click_hold_20261104.py`（含本机实机结果断言）。

## 所有前台点击默认「极短按住」（2026-11-04 定案）

- **动机**：瞬时 down+up 既是典型脚本输入特征，又点不动 Unity 启动器。
  按 21:35 实机验证的结论，把按住式点击推广到所有点击。
- **唯一收口**：`foreground_flow_runner._pyautogui_click_guarded` 现在默认走
  `_pyautogui_click_held`，`DEFAULT_CLICK_HOLD_SEC=0.06`（可用环境变量
  `GAMEAUTO_CLICK_HOLD_SEC` 全局调/关）。参数语义：
  `hold_sec=None` → 全局默认按住；`0` → **显式瞬时**（逃生口）；`>0` → 指定时长。
  `_click_window_local` / `run_flow` 只负责透传，不再自己分叉；
  `run_flow` 未配置 `click_hold_sec` 时传 `None`，日志会打 `[按住: 0.06s]`。
- **覆盖面**：`run_flow` 所有前台点击、白荆 / 猫兑换等几十处直接调用
  `_pyautogui_click_guarded` 的模块，以及原先 11 处裸 `pyautogui.click`：
  `automation_controller`（扩 import）、`ocr_click_tester`(4)、`click_sequence`(1)、
  `zzz_battle_assist._click`(1)、`maintenance/{generic_workflow_runner,screen_task_runner}`(3)。
  后 5 个模块用 `_guarded_click` 小 wrapper 做**函数内局部 import**，避免和
  `foreground_flow_runner` 循环依赖；`click_sequence` 自己的 FAILSAFE /
  回放节奏管理不变，只是把 click 调用换成统一收口。
- **两处特殊**：战斗高频连点 `zzz_battle_assist._click` 用 `hold_sec=0.02`
  （仍带按住语义但几乎不拖慢 APM）；后台 `PostMessage` 的
  `WM_LBUTTONDOWN` / `WM_LBUTTONUP` 之间本来就有 20ms 间隔，天然是按住式，
  不需要改。
- **回退**：`GAMEAUTO_CLICK_HOLD_SEC=0` 全局瞬时，或单个步骤
  `click_hold_sec: 0`。默认 0 之外的值才影响行为，别把它当成"越大越像人"。
- 回归：`suite_zzz_click_hold_20261104.py` [3][4][6][8][9]（默认按住、
  显式 0 瞬时、透传、`src` 里不再有裸 `pyautogui.click`）。
- **人手缓动移鼠（2026-12-16 起，opt-in）**：`_pyautogui_click_held/guarded(...,
  human_move=True)` 走 `_human_move_to`（min-jerk 五次缓动分步 `pyautogui.moveTo(..., _pause=False)`，
  按距离 0.16–0.48s、0.012s/步、≤3px 弧线+轻抖、末点精确等于目标；到点停
  `HUMAN_CLICK_SETTLE_SEC=0.12s` 再按）。`_click_window_local(..., human_move=)` 与
  `window_ops.click_window_local(..., human_move=True)` 透传；目前只给小浣熊签到开
  （`runtime/raccoon_claim.py` 三处点击）。**默认 False**：其它流程仍单次 `moveTo` 落点，
  别把默认改 True——会拖慢所有点击，且旧套件按「moveTo 一次」锁行为。
  回归 `tests/suite_raccoon_human_move_20261216.py`（已登记 CI）。
- **UIPI 只护 `run_flow` 路径，白荆 `execute_task` 路径没有预检（2026-10-25 实锤）**：用非提权驱动跑白荆（artifacts 单游戏驱动脚本），启动器「开始游戏」能点中（启动器是自己拉的非提权进程），但游戏本体（腾讯反作弊 TQMCenter 全家桶，提权）之后**所有点击/ESC 全被静默拦截**——"已点击关闭公告"打了日志但弹窗纹丝不动，常态匹配 ESC 按 10 次全无效。日志特征签名：`SetWindowPos 置顶失败: (5, 拒绝访问)` + `_terminate_process` 一片"终止进程异常"（OpenProcess 被拒）。**白荆/游戏内流程的任何驱动（CLI、测试、临时脚本）必须和 GUI 一样提权跑**；诊断时看到"点击日志正常但画面不变"先查权限再查模板。

> AI生成
