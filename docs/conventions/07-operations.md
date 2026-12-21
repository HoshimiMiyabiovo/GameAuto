# 定时任务、更新日历、薅羊毛与月度任务

> 由 AGENTS.md 拆分；改动相关代码前先读本篇。

### 薅羊毛日志核验 (2026-10-24)

- **MiniMax**：`%APPDATA%/MiniMax/logs/api-MM-DD.log` 的
  `POST .../minimax-cloud/api/v1/signin/claim`，HTTP `status 200` 且
  `baseRespStatusCode:0` 才算成功。2026-10-24 12:18:10 日志实锤领取成功，
  但旧 UI「今日已签到」确认误报 ❌ —— **日志比 UI 准**。
- **TRAE**：`%APPDATA%/Trae CN/logs/<YYYYMMDD...>/main.log` 的
  `ttnet fetch response .../checkin_credits/claim 200 OK`。
  **2026-12-04 起日志格式有变**（build 变更与取证见
  [07-operations 事故复盘](../notes/incidents/07-operations.md)）。现行口径：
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
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../notes/incidents/07-operations.md)，此处只保留判据与接线。

### 薅羊毛 2026-10-25 三连 ❌：UI 确认比实际动作更脆弱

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

### Qoder 每日积分领取流程（2026-10-20 接入薅羊毛集合）

- **任务事实**：Qoder（AI IDE，`%USERPROFILE%\AppData\Local\Qoder\Qoder Launcher\Qoder Launcher.exe` 启动，真实进程 `Qoder.exe`）每天 10:00（UTC+8）刷新 100 Credits，领取后 30 天有效。活动弹窗由 app 内嵌 webview（Surface）承载，标题「专属活动权益 立即查收」。
- **弹窗行为模型（日志实证，`%APPDATA%/com.qoder.app.stable/logs/<session>/main.log` 的 `[Campaign]` 行）**：
  - `claimable=true`（今日未领）**不保证启动自动弹**：2026-10-24 全天的会话日志都是
    `hasClaimableCampaign:true` + `shouldShowCampaignPopup:false`，新启动也没有
    `source:automatic` 的 Surface 事件。**不能把「启动自动弹窗」当前提**。
  - 手动入口确实存在：2026-10-24 15:40 用户从 `source:"settings_menu"` 打开了
    Surface（`活动 Surface 已打开 ... "claimable":true,"source":"settings_menu"`）。
    具体菜单项位置仍待截图补模板；不要再用「USAGE placement 礼品图标」的旧猜测。
  - 点「领取」→ 服务端 `claimStatus: CLAIMABLE → CLAIMED`；验证以 Qoder 日志为准。
- **流程设计**（`flow_configs.json` 的 `QODER`）：等待领取按钮（30s，optional）→
  点击领取（optional）→ **`qoder_verify_claim` 非 optional 日志核验**。
  核验读取最新 `main.log` 的 `[Campaign]` 状态：`CLAIMED/claimable=false` 才算成功，
  `CLAIMABLE/claimable=true` 或读不到状态一律失败。**禁止再靠三步全 optional 静默报成功**。
- **默认 `close_process_on_finish/fail=false`**：Qoder 是用户日常 IDE；用户可在 GUI 薅羊毛页
  显式勾选「完成后关闭」（2026-10-30 明确要求），勾选后必须执行，不要用代码硬拦截。
  `reuse_existing_window=true`：已在跑就复用窗口不新拉进程。
- **常驻入口（2026-10-24 截图实锤）**：左下角头像 → 菜单「权益中心」
  （gift 图标带红点）→ 活动弹窗。`runtime/qoder_claim.open_campaign` 驱动：
  菜单行模板 `assets/templates/qoder-权益中心.png`（185x36）；活动页只认
  `qoder-领取.png` / `qoder-已领取.png` 模板，**禁止用泛化「领取」OCR**。
- **模板匹配阈值踩坑（2026-10-20 实测）**：`_match_template_cv2_once` 的生效阈值是 `min(match_confidences)`——列表写 `[0.88,0.84,0.8]` 实际按 0.8 匹配！QODER 的「领取」模板在 Qoder **设置页侧边栏**有 0.835 误命中（聊天页 0.595），0.8 档会放过关进而误点侧边栏。QODER 用 `[0.94,0.92,0.9]`（生效 0.9）：真实弹窗命中 1.000、误命中天花板 0.835，分离干净。**新建 Electron 应用流程务必先测误命中再定阈值**。
- 模板：`assets/templates/qoder-领取.png`（黑底白字按钮，48x37）、`assets/templates/qoder-已领取.png`（灰底白字，62x38）。点击步 `enable_ocr_fallback=false`（OCR 子串匹配会把「已领取」当「领取」命中，且描述行「领取后 30 天有效」也含"领取"）。
- **假失败事故（2026-10-21 10:03，服务端日志实锤）**：领取其实**成功了**（点击后 7.5s 服务端 `CLAIMABLE→CLAIMED`），但消失型确认连报 4 次"元素仍存在"→ 假 ❌。根因是 `confirm_disappear` **只在 +3s 单次检查**——Qoder 领取成功后弹窗要 **~30s 才关闭**（昨天实测：点击后 30s 弹窗消失；今天按钮持续可匹配 25s+）。
  修复：`confirm_disappear` 改为**每 2s 轮询直到 timeout_sec**（2026-10-21），QODER 点击步 `confirm_timeout_sec=45`。回归 `artifacts/test_confirm_disappear_poll_20261021.py`（8 组：延迟消失等到/永不消失超时/确认模板组合/立即消失快速返回）。
  阈值防线：QODER `match_confidences=[0.97,0.96,0.95]`（生效 0.95）——黑模板对灰「已领取」按钮真实交叉匹配只有 0.754（干净复测；昨天说的 0.922 是测量 bug：循环里覆盖了模板变量导致复合缩放，作废），真匹配 1.000，分离干净。
- OCR 对「领取」有子串误中风险（描述行含"领取"），仅等待步开 OCR 兜底、点击步纯模板。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../notes/incidents/07-operations.md)，此处只保留判据与接线。

### TeleAgent 每日签到（2026-11-14 接入薅羊毛集合）

- **任务事实**：TeleAgent（电信星辰超级智能体 v3.0.1，Electron，`<ProgramFiles>\teleagent\TeleAgent.exe`，
  进程 `TeleAgent.exe`，窗口标题含 "TeleAgent"——同进程还有桌面宠物悬浮窗，必须按标题过滤）每日可领
  100 积分。定案：**并入薅羊毛集合**（`WOOL_FLOW_KEYS` 追加 TELEAGENT，GUI/WebUI/WoolFlow/
  定时任务自动获得）、**跑完关进程**、**入口 = 点击左下角头像/用户名**（实测「稳定进入签到」）。
- **页面模型（实机两张截图实锤）**：点头像/用户名 → 弹出用户面板（含 积分余额/权益中心/积分福利社块）。
  未领态：福利社块显示「每日可领100积分 **立即领取 >**」；已领态：变「**今日已领 ✓**」徽章 +
  「已领 N 天 | 累计 100积分」。点击「立即领取」后文案就地变化，无已知弹窗。
- **流程设计**（`flow_configs.json` 的 `TELEAGENT`，七步全 OCR、零模板）：
  等主界面（新建任务/随时待命，timeout 60 容 Electron 冷启动）→ 关更新提示（optional，只点
  「忽略」）→ 关积分到账弹窗（见下条，optional，只点「开心收下」）→ 点左下角 `user_` 前缀
  （region 锁左下角，容忍改名）→ 等「**积分余额**」出现（**面板专属词**，主界面左下另有
  一张悬浮福利社卡片也带「立即领取」，先确认面板开了再点）→ 点「立即领取」（optional_if_missing
  ——已领态该词不存在，**幂等重跑无害**；锚「积分余额」below 500px + region y≤0.85 双闸排除
  悬浮卡片的同名文字）→ 核验「今日已领/已领」（fail-closed）。
- **登录奖励弹窗（2026-12-01 实锤，#589）**：月初登录会弹「积分到账 / 恭喜获得 **3000** 积分 /
  月度积分赠礼 已到账」，居中白卡 + 深色遮罩盖住整屏，两侧只露出侧栏与左下卡片。它不是签到
  流程的一部分（月度赠礼，自动到账），但**是全屏模态**：当时点 `user_` 的点击被遮罩吃掉、
  用户面板从未打开，步骤 5/6 自然找不到字 → 整条记失败（取证
  `data/artifacts/flow_failures/20261201_114152_TELEAGENT_核验今日已领_ocr.jpg`）。弹窗晚于
  主界面（活动数据加载完才弹，当天 11:40:42 主界面已就绪、11:40:53 才在场），所以两层处理：
  ①等主界面/等用户面板配 `dismiss_texts: ["开心收下"]`（与目标文字共用一次 OCR 扫描，命中即点掉
  再继续等，不算步骤命中、不吃重试）；②独立一步「关闭积分到账弹窗」（optional 12s，**不配
  ocr_region_frac**——按钮在窗口正中，区域闸会把弹窗按钮裁在框外）。只点「开心收下」，
  绝不点「立即领取」（那是主界面悬浮卡片，与签到无关）。
- **成败核验口径**：TeleAgent 无本地领取日志可核验（对比 MINIMAX/TRAE/Qoder 都有日志），
  OCR「今日已领」是唯一判据——沿用 MINIMAX 2026-10-26 教训（已签到模板假阳性 0.95，弃模板走 OCR），
  全程 `ocr_debug_snapshot` 开着，首跑按证据校准。
- **未实机验证**：OCR 认字（今日已领✓ 徽章/立即领取）、点头像后面板弹出时序、悬浮卡片与面板
  遮挡关系、点击后是否冒弹窗——首跑按快照取证校准。回归 `tests/suite_teleagent_sign_20261114.py`。

### 码道Agent Space 每日领取（2026-11-16 接入薅羊毛集合）

- **任务事实**：CodeArts Agent（华为码道，Electron，`<ProgramFiles>\CodeArts Agent\codearts-agent.exe`
  启动，窗口标题 `<工作区> - CodeArts Agent`，keyword 只认 "CodeArts Agent"）每日可领积分
  （每日签到领100积分）。WOOL_FLOW_KEYS 追加 CODEARTS（排末位），GUI/WebUI/WoolFlow 自动获得。
- **入口与轨迹铁律（三张截图像素级实测）**：右上角标题栏「关闭/最大化/最小化」之后
  **第 4 个**个人图标（带红点=有权益）→ 下拉面板**悬停**「活动福利」行（**千万不要点**）→ 左侧弹
  签到浮层（每日签到领100积分 + [每日领取]）。浮层与面板是**共享一条边的两个四边形**：
  1920 宽实测面板左缘 x≈1538 = 浮层右缘 x≈1537，重叠段 y 143-430；鼠标必须**从连接处**进
  浮层（从「活动福利」中心水平左移 `JUNCTION_ENTRY_DX=-100`），走其他位置浮层整体消失。
- **实现**：`runtime/codearts_claim.py::claim_daily`（内建动作 `codearts_claim_daily`，流程
  steps 只有两步：等主界面 → 该动作全包）。悬停路径三段：头像锚点 → 正下方进面板 → 面板内
  移到「活动福利」；浮层出现后再水平左移进层 → 浮层内移按钮 → 点击。坐标全是**相对像素
  偏移**（面板/浮层都是右锚定固定尺寸卡片），与窗口大小/是否最大化无关，OCR 只负责定位
  「活动福利」「每日领取」文字块。
- **模板**：`assets/templates/codearts-个人图标.png`（17x14，裁剪时**避开右上角红点**——红点
  领取后消失，含红点会已领态失配）。搜索区锁窗口顶部右侧条带（x≥0.75w、h≤5.5%）：设置面板
  「账号」行有**同款人形图标**，全窗匹配 0.997 误命中（2026-11-16 参考条带实测，排除真命中
  后条带内天花板 0.447）。
- **OCR 并块兜底**：浮层标签「每日签到领100积分」与按钮「每日领取」可能被 OCR 并成一块，
  `claim_click_point` 按按钮**右对齐**（块右缘内缩 36px≈按钮中心）换算；box 是截图局部坐标、
  center 是屏幕绝对坐标（差区域原点且结果不带原点），必须用**相对块中心的偏移**换算，不能
  直接用 box 绝对值。
- **成败核验（强制 fail-closed，2026-12-13 收紧）**：无本地领取日志，OCR 是唯一判据。
  浮层没弹出一律判失败（不再拿「无待领取副标题」假定今日已领——12-13 12:44 实锤假成功）；
  点击「每日领取」后必须看到已领态文字（已领取/今日已领/已签到/明日再来），若浮层收起且无标签
  则自动重悬停「活动福利」复核，仍可领或未出现已领态一律失败。已领态浮层（#750 实锤）会显示
  「每日签到领… + 今日已领」，正常幂等通过。
- **同名词防护（2026-12-14 #812/#818）**：会话列表标题/聊天区也会出现「活动福利」「今日已领」
  （实际标题「活动福利OCR误判今日已领」）。`find_benefit_row` 必须看到 ≥2 个面板独有文案
  （我的已用积分/码道控制台/退出登录…）才认面板已开，候选精确等于「活动福利」优先、按面板
  上下文就近消歧（并块行须离上下文列足够近，侧栏长句被距离闸拒绝）；`find_claim_button`
  只认精确「每日领取」或带标签「每日签到领」的并块；已领文字只认独立短块精确匹配，
  `verify_verdict` 需浮层标签 + 已领短块双证据才判 claimed。整帧 `find_block` 子串匹配不得
  再用于面板行/按钮/已领态判定。
- **关闭口径**：`reuse_existing_window=true`、`close_process_on_finish/fail=false`（同 QODER）——
  用户日常在用这工具（本仓库就有 `.arts/`），薅羊毛收尾 `_close_wool_flow` **不感知复用窗口**，
  开了 close 会误杀用户会话；要关就在 GUI 薅羊毛页自行勾选。
- **重试幂等**：动作入口先 OCR——面板已开（上一轮重试/用户手动）就跳过点头像（面板开着再点
  会收起，重试反而必败）。回归 `tests/suite_codearts_wool_20261116.py`。

### AStudio 每日福利领取（2026-11-17 接入薅羊毛集合）

- **任务事实**：AStudio（AI 工作台，Electron，`<ProgramFiles>\AStudio\AStudio.exe`，
  进程 `AStudio.exe`，窗口标题 "AStudio"）左下角悬浮「限时每日福利」卡片
  （今日可领100积分 + 黑底 [领取] 按钮）。WOOL_FLOW_KEYS 追加 ASTUDIO（排末位），
  GUI/WebUI/WoolFlow 自动获得。
- **口径「启动后直接领」**：全羊毛集合里唯一零导航流程（对比 QODER/CODEARTS
  要点头像/悬停轨迹），主界面出来就点卡片按钮。实现 `runtime/astudio_claim.py::
  claim_daily`（内建动作 `astudio_claim_daily`，全 OCR 零模板），流程 steps 只有两步：
  等主界面（logo「AStudio」/ 输入框占位「把任务交给我」双候选）→ 该动作全包。
- **区域闸与坐标**：卡片钉在窗口左下角，区域判定用窗口相对比例（x ≤ 0.40w、
  y ≥ 0.55h），与窗口大小/是否最大化无关。并块兜底沿用 CODEARTS 思路：OCR 把
  「今日可领100积分」和「领取」并成一块时按钮在卡片内**右对齐**，按块右缘内缩
  `MERGED_BUTTON_INSET=28` 换算；box 是截图局部坐标、center 是屏幕绝对坐标，
  必须用相对块中心的偏移换算。
- **成败核验（强制 fail-closed，2026-12-13 收紧）**：无本地领取日志，OCR 是唯一判据。
  **claimed 先于 claimable 判**（「已领取」含「领取」子串）。Phase 1 超时（`timeout_verdict`）
  无论锚点在不在、OCR 空不空一律判失败并留取证，不再假定「卡片未出现 = 今日已领」；Phase 3
  点击后出现已领类文字才算成功，或锚点彻底消失且窗内有正常 UI 连续两帧确认卡片收起（防单帧把
  `灾取` 漏读误判成卡片收起）。
- **关闭口径**：`close_process_on_finish/fail=true`（同 TELEAGENT——跑完关，避免
  残留窗口挡下一个羊毛任务；截图看「还没有任务」像新装专用号）。用户日常在用
  AStudio 的话在 GUI 薅羊毛页取消勾选「完成后关闭」即可，不要用代码硬拦截。
- 回归 `tests/suite_astudio_wool_20261117.py`（双份配置镜像/接线锁/三态判定/
  「已领取」子串顺序陷阱/并块右对齐换算/区域闸/常量）。

### DuMate 每日签到（2026-11-17 接入，2026-11-26 改为真实签到）

- **任务事实**：DuMate（`<ProgramFiles>\dumate\DuMate.exe`，进程 `DuMate.exe`，
  窗口标题「百度搭子」）。11-17 曾按「启动五秒即得」接入，但 11-26 定案要求
  点击签到；旧口径已废止。
- **两代 UI**：旧版首页直接显示「双端签到积分+500 / 立即签到」卡片；1.0.97 新版
  取消首页卡片，入口为左下角礼盒 → 账户菜单「可用积分」→ 积分页签到卡片。
- **实现**：`runtime/dumate_claim.py::claim_daily` + 内建动作 `dumate_claim_daily`。
  先认已签到；否则旧版直接点独立「立即签到」，新版点礼盒、等「可用积分」、点积分页，
  再点「立即签到」。礼盒横坐标固定 295px、纵坐标 `h-40`，点完必须以菜单出现硬校验。
- **成败口径**：只认页面出现「今日已签到 / 已签到 / 签到成功 / 明日再来」；找不到
  入口、积分页无按钮、点击被防护闸拦截、点后无已签到证据都失败并走 `flow_failures`
  取证。已签到幂等通过、零点击。
- **关闭口径**：`reuse_existing_window=true`、`close_process_on_finish/fail=false`，
  默认不关闭用户正在使用的搭子。回归 `tests/suite_dumate_wool_20261117.py`。
- **客户端更新浮层**（2026-12-07 #694 起）：搭子自己下载新版本时，窗口中部浮
  「正在下载更新...vX / A / B MB / 剩余 N 秒 / 最小化」卡片 + 全屏半透明遮罩，
  整页压灰、签到点击原样被吞（当帧左侧栏平均亮度 143.6，正常帧 237.9）。
  - 识别用「标题 / 进度 / 最小化 **任意两类同时在场**」：单条「剩余」是正常任务
    倒计时、「最小化」是任何窗口都有的按钮，单条命中会误跳过整次签到。
  - 处理顺序固定「先收起，收不起再跳过」，不直接判失败也不直接跳过——多数情况
    最小化一点就收，遮罩撤了重点一次就能签上。
  - 收不起（更新已进安装阶段）→ `CLIENT_UPDATING_SKIP`，上层记 **skipped**：
    不计失败、不进统一重试、不落 `flow_failures` 取证，并由补跑队列按 20 分钟
    （逐次翻倍、封顶 2 小时、最多 3 次）重排。**别写成「签到失败」**：那会把
    客户端自己的下载行为记到用户账上，日报连着几天飘红还不留正确线索。
  - 视觉取证可复核：失败帧「本月已签 N 天」+ 按钮仍是「立即签到」= 当天确实
    没签上（不是幂等误报）；见 `data/artifacts/flow_failures/20261207_112406_*`。
  - 回归 `tests/suite_dumate_update_overlay_20261207.py`；跨层跳过语义在
    `runtime/skip_signals.py`，新增加「因更新跳过」的流程一律复用这里的常量，
    不要再写字面量。

### 商汤小浣熊 每日积分领取（2026-11-22 接入，2026-12-09 改口径；2026-12-17 滑块弹窗可关掉重领）

- **任务事实**：商汤小浣熊桌面端（Electron）。入口仍是开始菜单快捷方式
  `<ProgramData>\Microsoft\Windows\Start Menu\Programs\商汤小浣熊.lnk`，
  `run_flow` 启动段用 `_resolve_shortcut_target` 解析成真实 exe
  （`<ProgramFiles>\商汤\@raccoonoffice-desktop\商汤小浣熊.exe`）再 Popen；
  `window_process_names` 必须写真实进程名（`商汤小浣熊.exe`）。WOOL_FLOW_KEYS 里
  RACCOON 位置不变（DUMATE 之后、DOUBAOWORK 之前），exe 走 `flow_exe_paths.RACCOON`。
- **流程（三步）**：①等主界面（OCR「新建任务 / 我的文档 / 历史会话」任一）→
  ②内建动作 `raccoon_claim_daily`（`runtime/raccoon_claim.py`）→ ③`wool_open_close_app`。
  ①② 的参数在配置里：`card_wait_sec=40`（冷启动等卡片）、
  `manual_verify_wait_sec=60`（关弹窗重领没成功时留给人拖滑块）、`timeout_sec=240`（总预算）。
- **领取内建动作的边界（重要，别"顺手"扩功能）**：自动化只做「认卡片 → 点
  『领取积分』→ 识别结果 + 关滑块弹窗重领」，**不解验证码**（不拖滑块、不伪造
  `captcha_param`）。**2026-12-17 用户口径：滑块弹窗可以关掉，然后点击『领取积分』
  重新领取**——命中「安全验证」不再原地干等：`captcha_close_point` 定位弹窗右上角 ×
  （优先当帧 OCR 里与标题「请完成安全验证」同排右侧的 ×/X 字形块，取最近者；漏认时按
  「标题中心 + `CAPTCHA_CLOSE_DX_FRAC`(0.20)·w」同排外推；同排容差 0.08h + 右侧 0.45w
  上限，排除窗口标题栏最顶端的关闭 X）→ `_click`（human_move）点 × → 轮询复核弹窗特征
  消失（`CAPTCHA_CLOSE_WAIT_SEC=4s`，关掉后再停 `CAPTCHA_CLOSE_SETTLE_SEC=0.8s` 等遮罩
  淡出）→ 卡片回到可领态后重新点「领取积分」，`CAPTCHA_RETRY_MAX=2` 次封顶（关窗后若
  已是「积分已到账 / 已领取」直接按成功收尾）。× 关不掉 / 关窗后卡片迟迟不回可领态 /
  重试用完仍弹验证码 → 退回旧口径：在 `manual_verify_wait_sec` 内等用户自己拖滑块，
  期间纯 OCR 轮询、不碰鼠标；拖完看到「积分已到账」就点掉「我知道了」按成功收尾；
  超时 fail-closed 报「需要完成安全验证（阿里云滑块）」，流程失败退出、窗口保留
  （`close_process_on_fail=false`），用户回来还能直接拖。`manual_verify_wait_sec=0`
  = 关窗重领没成功后不再等人工，直接失败退出。
- **成败口径（强制 fail-closed，2026-12-13 收紧）**：成功只认「积分已到账 / 我知道了」、
  「该笔每日积分已领取」（幂等），或人工验证后上述证据迟到出现。**「积分领取处理中 /
  领取结果确认中 / 正在领取积分」不再立即返回成功**（12-13 12:45 实锤 3 秒秒过假成功），
  轮询期内继续等待到账/安全验证，超时仍处理中判失败；**卡片 `card_wait_sec` 内等不到同样
  fail-closed 判失败并留取证**（不再假定「缺席=今日已领」）。点了按钮既无成功也无失败文案
  → 失败（当帧 OCR 进日志，取证落 `flow_failures`）。
- **⚠ 三条安全闸保持不变**（`runtime/wool_app_session.py`，改动时不要绕过）：
  ①复用既有实例（`reuse_existing_window=true` 命中）→ 只记账、不打开也不关闭；
  ②目标 PID 在本程序祖先链上（宿主 `商汤小浣熊.exe`，本自动化就跑在它里面）→ 不关闭；
  ③PID 存活超过 `max_process_age_sec`（600s）或早于本轮 `launched_after` → 不关闭。
- **`close_process_on_finish/fail` 在入库配置里必须是 false**：集合收尾
  `_close_wool_flow` 是**按进程名批量**清理，置 true 会连宿主/用户会话一起杀掉；
  真正的关闭由第③步按 pid 精确完成。本机 `flow_configs.json` 那两个是 GUI 个人开关，
  套件只报告不判红（口径见 `tests/wool_config_contract.py`）。
- **签到点击走人手缓动（2026-12-16 用户口径）**：用户要求「小浣熊签到的时候不要瞬间把
  鼠标挪过去点击，一点点模拟人手的启动停止再点击」。`raccoon_claim` 的「领取积分」「我
  知道了」「补点」三处点击（2026-12-17 起再加关弹窗的「×」）统一走 `_click`（3 参包装，固定 `human_move=True`）→
  `window_ops.click_window_local(..., human_move=True)` →
  `foreground_flow_runner._click_window_local(..., human_move=True)` → `_pyautogui_click_guarded`
  / `_pyautogui_click_held`：min-jerk 五次缓动（起止速度/加速度为 0）分步
  `pyautogui.moveTo(..., _pause=False)`（按距离 0.16–0.48s、0.012s 一步 ≈80Hz、≤3px 小弧线 +
  亚像素轻抖，末点精确等于目标），落点停 `HUMAN_CLICK_SETTLE_SEC=0.12s` 再按（沿用全局
  按住 0.06s）。**默认 `human_move=False`**，其它流程仍是一次 `moveTo` 落点——别全局打开，
  会拖慢所有点击且旧套件按「moveTo 一次」锁行为。
- **回归**：`tests/suite_raccoon_claim_20261209.py`（区域闸/状态机/并块点击点、领取行为
  全打桩、dispatch 参数透传、双份配置三步契约，已登记 CI）+
  `tests/suite_raccoon_captcha_reclaim_20261217.py`（× 定位纯函数：字形块/外推/排除窗口
  标题栏 X 与左侧字形/无标题 None；关窗重领到账成功与「领取→×→重新领取→我知道了」点击
  顺序；OCR 漏认 × 走外推；关窗后直接成功态；重试用完退人工兜底；关掉后卡片不回可领态
  不瞎点；`_close_captcha_popup` 复核消失/定位不到不点/关不掉 False）+
  `tests/suite_raccoon_human_move_20261216.py`（缓动轨迹起止慢/末点精确、分步 `_pause=False`、
  点击前停稳时序、默认不改其它流程、两层接线、`_click` 包装固定 human_move）+
  `tests/suite_raccoon_wool_20261122.py`（配置契约 / 三道安全闸 / 接线 / `.lnk` 解析）。
- **实机验证到哪一步**：交互与文案来自 `app.asar` 与实机截图取证；纯函数与全链路行为由
  打桩套件覆盖。「关弹窗重领」口径来自用户实机观察（点 × 关掉滑块弹窗后重新点
  「领取积分」能领到），外推偏移 0.20w 量自 2026-12-17 失败取证帧
  `20261217_114137_RACCOON_领取每日积分_含安全验证交接`（标题中心 0.41w、× 0.61w，同排）。
  **自动关窗重领链路尚未实机跑通**；首跑按日志核对三件事：× 命中坐标对不对、点完 × 弹窗
  是否消失且卡片回到可领态、「重新点击」后是直接到账还是又弹验证码。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../notes/incidents/07-operations.md)，此处只保留判据与接线。

### DoubaoWork 每日签到领 200 额度（2026-12-02 接入；2026-12-17 改签到）

- **任务事实**：豆包工作（`<ProgramFiles>\DoubaoWork\DoubaoWork.exe`，进程 `DoubaoWork.exe`，
  窗口标题 `<会话名> - 豆包工作`）。2026-12-02 原口径「**每天打开 5s 关闭即可**」（打开即入账、
  零点击）；**2026-12-17 客户端左侧栏底部（用户头像正上方）新增每日签到卡片**，口径改为
  「打开客户端 → 点卡片 [立即签到] 领 200 额度」：标题「今日签到领 200 额度」（200 蓝色）+
  副标题「额度可用于完成工作任务」+ 蓝底白字通栏胶囊按钮「立即签到」，卡片内无关闭 ×。
  实机截图 OCR（1919×1031 窗口）：标题 box [18,860,154,882] center (86,871)；副标题
  center (85,892)；按钮文字 box [82,920,142,942] center (112,931)（蓝底按钮视觉范围约
  [19,905,202,952]；锚点→按钮纵距 39~60px ≈ 0.038~0.058h）。WOOL_FLOW_KEYS 含 DOUBAOWORK
  （排末位），GUI/WebUI/WoolFlow 自动获得；exe 走 `flow_exe_paths.DOUBAOWORK`。
- **点击后的真实状态机（2026-12-17 22:19:33 本机用户手动点击 + 前端日志实锤）**：点
  「立即签到」→ 416ms 后 `%LOCALAPPDATA%\DoubaoWork\User Data\sdk_storage\log\saman_frontend_*.log`
  出现 `sidebar_card_popup_action_result {buttonId:"checkin", cardCode:"daily_signin", outcome:"exit"}`
  → 紧接 `sidebar_card_popup_emptied {cardCode:"daily_signin"}` —— **卡片被移出侧栏，没有留在
  卡片上的「已签到」态**；重复运行 / 用户已手签时卡片同样不在。
- **⚠ 最高风险：DoubaoWork 就是本 Agent 的宿主应用**（2026-12-02 实测：pwsh 的
  父进程链即 `DoubaoWork.exe`，`pwsh 13436 → DoubaoWork 40208 → DoubaoWork 32384`）。
  `background_template_runner._close_wool_flow` 是**按进程名批量**清理
  （`close_flow_processes` 的 `process_names` 分支），置 `close_process_on_finish/fail=true`
  会把宿主和用户正在开的会话一起杀掉。所以本流程两份配置固定 **false**（2026-12-17 发现
  本机 `flow_configs.json` 被漂移成 `close_process_on_finish=true`，已改回 false）；真正的
  关闭只由内建动作 `wool_open_close_app` 按 pid 精确完成。**不要**在 GUI 给它勾「完成后关闭」，
  也不要改成 `close_reused_window: true`。
- **流程设计（2026-12-17 起三步）**：等主界面（wait_template，OCR 候选「新工作任务」/
  「豆包工作」/「发送消息或创建任务」）→ 内建动作 `doubaowork_claim_daily`
  （`runtime/doubaowork_claim.py` 全包，timeout 90、on_fail retry_step ×2）→
  `wool_open_close_app` 收尾（`hold_sec=5`、`close_timeout_sec=20`、
  `max_process_age_sec=600`；流程 `reuse_existing_window=true`、`startup_wait_sec=8`）。
  窗口关键词只取固定后缀「豆包工作」（前缀是当前会话名，会变），进程名 `DoubaoWork.exe`。
- **签到核验口径（fail-closed，无模板全 OCR）**：先认卡片锚点（今日签到领 / 额度可用于
  完成工作任务 / 今日签到），再认**锚点正下方**纵距 ≤0.20h 的「立即签到」块（无锚点不认，
  防点到页面别处同名文字；纵距上限拦 OCR 坐标系错位帧）；点击走 `human_move=True` 缓动，
  点后立即复核一帧、按钮位漂移 ≥40px 按最新帧补点一次。**点击后**必须见下列之一才算成功：
  ① 已签到类文案（已签到/今日已签/明日再来/签到成功）；② 锚点与按钮一起消失且整帧 OCR 仍
  读得到主界面文字；③ 前端日志今日签到成功记录。**卡片不在时**先查前端日志当天是否已有
  `sidebar_card_popup_action_result`（cardCode=daily_signin、buttonId=checkin、
  outcome=exit）→ 有则「今日已签到（应用日志确认）」幂等通过（用户可能已手签）；日志也没有
  → 失败并写明（未登录/活动未下发/页面未加载都可能让卡片缺席，不伪造幂等成功——沿用
  ASTUDIO 2026-12-13 收紧口径）。schema 同步去掉 DOUBAOWORK 的 `wool_open_close_app` 特例
  （与其他羊毛流程一样，开合收尾前必须有非 optional 核验步），成功取证会落在签到核验步。
- **四道安全闸**：①执行前已有实例 → 只记账、不打开也不关闭（用户正在聊天时绝不关它）；
  ②目标 PID 在本程序祖先链上（宿主）→ 不关闭；③`launched_after` 硬判据：pid 在本轮启动前
  就存在（Electron 单实例交接/陈旧窗口兜底会把既有 pid 交回来）→ 不关闭；④存活超过
  `max_process_age_sec` 视为既有实例不关闭。**跨天复用特例（2026-12-17）**：DOUBAOWORK 已有
  前置签到核验步，`wool_app_session.CLAIM_VERIFIED_REUSE_FLOWS` 收录后，复用实例跨天未重启
  不再判失败（仍只记账不关闭）；RACCOON 等「打开即入账」语义的流程保持原跨天失败闸。
- **权限**：本流程与宿主应用同权限（普通进程）；若客户端以管理员启动，run_flow 的 UIPI
  预检会拦并给出可行动报错。
- 回归 `tests/suite_doubaowork_wool_20261202.py`（四道闸 / dispatch 透传 `launched_after` /
  接线锁 / 本机窗口标题）与 `tests/suite_doubaowork_signin_20261217.py`（接线锁 / schema 契约 /
  纯函数三态与纵距 / 前端日志行与文件读取 / 打桩 claim_daily 10 组），均已登记 CI。
- **实机验证到哪一步**：①2026-12-17 22:19:33 用户手动点击「立即签到」→ 前端日志
  `sidebar_card_popup_action_result outcome=exit` → `sidebar_card_popup_emptied`，随后
  整窗截图/OCR 确认卡片已消失、无卡片文案（参考帧 `data/artifacts/ref_doubaowork_signin_card_20261217.png`
  为点击前用户截图，记录卡片文字与几何）；②22:41 提权探针对真实窗口跑 `claim_daily`
  （今日已签）：日志「未看到签到卡片，但应用日志显示今日已签到（幂等通过）」，`ok=True`
  零点击——幂等分支实机通过。**未领态的完整「点击 → 卡片消失」实机链路待次日首跑验证**：
  日志应出现「已点击「立即签到」」→「签到核验通过: 签到成功（已点击「立即签到」，签到卡片已消失）」。
- 历史口径（仍适用）：真机曾跑过 `run_flow("DOUBAOWORK")` 复用已开窗口路径，日志「发现已
  存在的窗口，直接复用 HWND=… PID=…」→「复用已开启的 豆包工作，无需打开」，进程原样保留；
  「豆包没开 → 拉起 → 5s → 关闭」路径未实机跑过，首次遇到时看日志应有「停留 5s → WM_CLOSE」。
  若豆包最小化到托盘导致找不到窗口，流程按失败记录但**不关进程**（`close_process_on_fail=false`），
  不会误杀。

### 灵犀AI助手 每日算力豆（2026-12-08 接入薅羊毛集合）

- **任务事实**：灵犀AI助手（中国移动，Tauri + WebView2，
  `<ProgramFiles>\移动灵犀\灵犀AI助手\lingxi-assistant.exe`，进程 `lingxi-assistant.exe`，
  窗口标题「灵犀AI助手」）。左侧栏底部、用户头像/手机号上方固定「AI每日畅想计划」卡片：
  标题 + 紫色副标题「200算力豆免费领」+ 浅灰胶囊按钮 **[立即领取]** + 右侧礼物插画 +
  右上角 ×。定案：并入薅羊毛集合，每天把 200 算力豆领掉。
- **点击后的真实状态机（2026-12-08 00:14 提权实机截图/OCR/点击）**：点「立即领取」
  0.4s 内弹**居中**成功弹窗：「领取成功」+「活动名称 AI每日畅想计划」+
  「发放算力豆 **200个**」+「有效期 **31天**」+ [关闭]；点「关闭」后卡片按钮就地变
  「**已领取，去查看**」（标题/副标题不变）。已领态没有成功弹窗，重跑必须零点击。
- **流程设计**：`WOOL_FLOW_KEYS` 追加 LINGXI（排末位），GUI/WebUI/WoolFlow 自动获得；
  两步：等主界面（侧栏「新建对话」/ 中央「我是灵犀」/ 输入框「发送消息给灵犀」三候选）
  → 内建动作 `lingxi_claim_daily`（`runtime/lingxi_claim.py` 全包）。exe 走
  `flow_exe_paths.LINGXI`，GUI「路径配置」页已加条目。
- **区域闸与并块兜底**：卡片钉窗口左下角（实测 1500×959：卡片相对 x 0.046-0.267、
  y 0.797-0.925，按钮中心 0.062/0.859），搜索区锁 `x≤0.35w、y≥0.70h`；必须先认到
  卡片锚点词（AI每日畅想计划/算力豆免费领），避免把别处「立即领取」当这张卡。
  「已领取，去查看」含「领取」子串，**claimed 必须先于 claimable 判**。OCR 把标题/
  副标题/按钮并成一块时，按钮在卡片内**左对齐、位于块底行**，按「块左缘 +30px、
  块底缘 -12px」换算（box 是截图局部坐标、center 是屏幕绝对坐标，用相对块中心偏移）。
- **成败核验（fail-closed，无本地领取日志）**：点击后必须 OCR 到窗口中央
  （x 0.15-0.85、y 0.25-0.80）同时出现「**领取成功**」+「**发放算力豆**」，或卡片出现
  「已领取」；二者都没有 → 失败。**卡片完全找不到也失败，不按幂等成功糊弄**：卡片有
  独立 ×，缺席可能只是被用户关掉/未登录/活动下线，不能证明今天已领。上次运行点完
  没关的成功弹窗仍在场 → 关闭它并按今日已领通过（幂等）。成功弹窗关不掉只告警，
  不把已到账的领取判失败。
- **权限与关闭口径**：灵犀客户端以管理员运行（2026-12-08 实测 `TokenElevation=1`）；
  本程序必须同样提权，否则 UIPI 静默吞点击（`run_flow` 的 `_uipi_block_reason` 会提前
  拦并给出可行动报错）。`close_process_on_finish/fail` **固定 false**：灵犀是用户日常
  AI 助手，集合收尾 `_close_wool_flow` 是**按进程名批量**清理，置 true 会把用户正在用的
  会话一起杀掉。`reuse_existing_window=true`：窗口开着就复用；最小化到托盘/隐藏时
  重新启动 exe 会触发单实例把原窗口唤出，不新拉常驻进程。
- **实机验证到哪一步**：①00:14 提权探针真实点击「立即领取」（窗口内 93,789）→ 0.4s
  后 OCR 到「领取成功 / 发放算力豆 / 200个 / 有效期 31天 / 关闭」→ 点「关闭」→ 卡片
  OCR「已领取，去查看」，成功弹窗确认发放 200 个（31 天有效）；②00:17 生产
  `run_flow("LINGXI")`
  （今天已领）日志「发现已存在的窗口，直接复用 HWND=2167788 PID=30400」→ 步骤 1
  OCR exact「新建对话」→ 步骤 2「卡片显示「已领取」，今日已领（幂等通过）」→
  `RESULT True`，进程原样保留。**未领态的生产全流程没有再跑一遍**（当天已领，
  再跑只能测幂等）；点击→成功弹窗这一段由上面的真实探针验证，状态机由回归套件覆盖，
  次日首次未领运行看日志应出现「已点击「立即领取」」→「领取核验通过」。
  参考帧：`data/artifacts/ref_lingxi_card_20261208.png`（未领卡片）、
  `ref_lingxi_success_20261208.png`（成功弹窗）、`ref_lingxi_claimed_20261208.png`
  （已领取态）。
- **回归**：`tests/suite_lingxi_wool_20261208.py`（双份配置/接线锁/纯函数三态/
  并块换算/区域闸/成功弹窗双词/打桩 claim_daily 6 组），已登记 CI。
- **托盘壳窗劫持（2026-12-08 11:37 / 12:30 两连败）**：失败取证图
  `flow_failures/20261208_113757_LINGXI_等待灵犀主界面.jpg` 只有 **321 字节 / 16×16 像素**
  （复盘记录「这是什么鬼」）。实机枚举 PID=29496 的窗口：主窗「灵犀AI助手」
  (1650×919) **visible=false**（用户把它收进了托盘）、设备变更窗 136×39（隐藏）、
  唯一可见窗是 16×16 的辅助壳窗 `com.cmcc.lingxi-assistant-siw`。旧
  `_find_window_by_filters` 只认可见窗，且 `_filter_flow_window_candidates` 在「全是
  小窗」时原样回退 → 壳窗被当主界面接管 → OCR 防护按「被遮挡 100%」拒绝识别
  （16×16 里也放不下任何界面文字）→ 三连重试全败。修法三处：①`_find_window_by_pid`
  按「够尺寸 + 面积」选主窗（不再取 EnumWindows 的第一个）；②`_find_window_by_filters`
  与 `_wait_window_for_flow` 对「标题不命中关键词」的候选加尺寸门槛（标题命中的小窗
  仍可回退，迷你模式不受影响；标题不命中的大窗仍按旧口径接管，WorkBuddy 改名双进程
  不回归）；③`reuse_existing_window` 路径新增 `_find_hidden_main_window` +
  `_reveal_hidden_window`：主窗被收进托盘时直接 ShowWindow 唤回原窗口复用，不再
  重拉 exe（单实例应用会立刻退出、窗口照样不出现）。回归：
  `tests/suite_lingxi_tray_shell_window_20261208.py`（5 组，旧代码上 3 组必红已做对照
  实验），已登记 CI。运行时代码改动需重启 GUI 生效；**待实机验证**：下次灵犀主窗
  收在托盘时看日志是否出现「主窗口被收进托盘…已唤回可见」。

### AutoClaw 每日打开即关闭（2026-12-21 接入薅羊毛集合）

- **任务事实**：AutoClaw（智谱 AI 桌面端，Electron，
  `F:\Program Files\autoclaw\AutoClaw2\AutoClaw2.exe`；`FileVersion 2.8.3.627`、
  内嵌 chromium 44.7.0）。进程名 `AutoClaw2.exe`（Electron 多进程，实测 6 个），
  主窗类名 `Chrome_WidgetWin_1`、标题 **`AutoClaw`**（英文，不带中文后缀）、
  实测 1936×1048 @(-8,-8)；用户把它收进托盘时主窗 `visible=false`（12-21 实测
  PID 9140 就是这种状态）。界面常驻锚点：左侧栏顶部「新建任务」（右侧带 `Ctrl N`）、
  「智能体」「IM」「插件 & Skill & 连接器」「定时任务」「远程控制」。
- **用户口径（2026-12-21 当天两次拍板）**：①「每天打开 5s 关闭即可」——纯开合，
  界面左下角那张「VIP 升级会员 / 每日签到 400 积分」卡**不点**；②跨天/已在跑的实例
  **严格按「每天重新打开」判**——复用今天 0 点前启动的实例判红，不伪造「今日已打开」。
- **流程设计**：`WOOL_FLOW_KEYS` 追加 `AUTOCLAW`（排末位），GUI/WebUI/WoolFlow
  自动获得；两步：①等主界面（`wait_template` OCR「新建任务 / 定时任务 / 远程控制」
  三候选，**非 optional**）②`wool_open_close_app`（`hold_sec=5` → 发 WM_CLOSE 走正常
  退出 → 20s 内没退再按 pid 精确结束进程树）。exe 走 `flow_exe_paths.AUTOCLAW`，
  GUI「路径配置」页已加条目。
- **为什么第 1 步不能省**：schema 要求以 `wool_open_close_app` 收尾的羊毛流程前面必须
  有一条**非 optional 的核验步**（`WOOL_CLAIM_VERIFY_ACTIONS` 里 `wait_template` 算），
  否则启动前就被拦；运行期 `run_flow` 还会核对 `wool_required_verify_indices`
  （本流程 = `[0, 1]`）在本轮真实执行，跳过即判失败并落 `flow_failures`。
  纯开合无核验步 = 打开失败也报绿，属假成功，套件里专门用反例锁住。
- **关闭安全闸**：`close_process_on_finish/fail` **固定 false**——集合收尾
  `_close_wool_flow` 是**按进程名批量**清理，置 true 会把用户正在用的 AutoClaw
  会话一起杀掉；真正的关闭只由 `wool_open_close_app` 按 pid 完成，且四道闸生效：
  ①复用既有实例只记账；②目标 pid 是本程序祖先（宿主）不关；③pid 在本轮启动前就
  存在（`launched_after` 硬判据）不关；④存活超过 `max_process_age_sec`(600s) 不关。
- **实机验证到哪一步**：①窗口/进程/标题取证：12-21 枚举 PID 9140
  （`Chrome_WidgetWin_1` / `AutoClaw` / 1936×1048 / visible=false），参考帧
  `data/artifacts/ref_autoclaw_20261221.png`（临时唤出主窗截一帧后原样收回托盘）；
  ②**未实机跑过完整 `run_flow("AUTOCLAW")`**：本机现有实例是 12-20 13:29 启动的
  跨天实例，按上面拍板的口径今天应判红「跨天未重启」，所以首跑要么先手工关掉
  AutoClaw 再跑（看是否「已启动 → OCR 新建任务 → 停留 5s → 已正常退出」），要么
  直接跑一轮看是否如实报红；③OCR 锚点「新建任务」的真实命中率待首跑日志确认
  （若首跑 OCR 不认，按 `flow_failures` 取证帧再补「定时任务 / 远程控制」之外的候选
  或裁模板，不猜坐标）。
- **回归**：`tests/suite_autoclaw_wool_20261221.py`（双份配置结构/schema 正反例/
  接线锁/GUI 向导页/本机路径/跨天判红/5s 停留/四道关闭闸/dispatch 透传），已登记 CI。

### 薅羊毛「只重跑没跑成的项」（2026-12-12）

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
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../notes/incidents/07-operations.md)，此处只保留判据与接线。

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
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../notes/incidents/07-operations.md)，此处只保留判据与接线。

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
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../notes/incidents/07-operations.md)，此处只保留判据与接线。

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

## 崩铁自塑尘脂每月合成（HSR_MONTHLY 第 3 步，2026-11-01）

- **路径**（4 张截图 + 实机确认）：主界面 `B` → 背包 → 顶部**倒数第二个**图标「贵重物」
  → 第一行第 5 格 自塑尘脂 → 右侧「获得途径」第二条「万能合成机 - 使用遗器残骸合成」
  → 合成界面（材料合成）→ 点到「本月还可合成 0」。
- **成本与上限**：一次消耗**遗器残骸 ×800**（2026-11-01 实机：持有 20940/800）；自塑尘脂
  **每月限购**，本月满了之后右侧显示「本月还可合成：0」、底部按钮变红「已达上限」。
  口径（2026-11-01）：**能合多少合多少**，材料用完或到月上限都算正常结束。
- **判据只有一个**：右侧「本月还可合成：N」。
  - N=0 / 按钮「已达上限」/「材料不足」→ 一次都不点，正常返回；
  - N>0 → 点底部合成 → 重读 N，每减 1 记一次成功；**连续两次不减**判定卡住并失败（不无限点）。
  - 注意「材料合成」标题里也有「合成」二字，按钮 OCR 必须限定 `craft_button_region_frac`
    （默认窗口下半部中间），否则会把标题当按钮点。
- **模板**：`assets/templates/崩铁-自塑尘脂-已达上限.png`（873×47，红条 + 白字，从实机截图
  `data/artifacts/ref_starrail_resin_synth_20261101.png` 裁，自匹配 **1.0000 @ (666,847)**）。
  贵重物页签 / 自塑尘脂格子 / 万能合成机条**没有裁模板**——当时只有 1091×613 缩略图，
  到 1920 画面是 1.76 倍，现有 `match_scales=[1.0,1.25,0.8]` 匹配不上，所以改用 `point_frac`。
- **比例坐标是唯一依据，未实机跑过（务必知道）**：`tab/item/source/craft_button` 四个
  `point_frac` 按 1920×1080 截图量的，2026-11-01 定案「先不验，等 12 月实跑」。跑偏的后果可控：
  页签/格子点歪 → 详情不显示「自塑尘脂」→ 整步失败；来源条点歪 → 看不到「本月还可合成/所需材料」
  → 整步失败；**任何一步失败都会先 `_leave_to_main` 退回主界面**再返回，不会把游戏留在背包页
  （留在背包页会让下一次 `starrail_enter_main` 认不出主界面）。
- **接线**：`runtime/hsr_resin_craft.py::craft_self_modeling_resin`；
  `foreground_flow_runner._dispatch_step_action` 新增 `hsr_resin_craft` 分支；
  `flow_configs[.example].json` 的 `HSR_MONTHLY.steps` 追加第 3 步（余烬兑换之后）。
  不独立成任务，随 `HSR_MONTHLY` 每月一次。
- **回归**：`tests/suite_hsr_resin_craft_20261101.py`（47 项断言，ALL PASS）：
  「0 次不点」「N 递减到 0」「材料不足」「已达上限模板」「卡住失败」「用户停止」
  「背包已开不按 B」「按钮区域排除标题」「失败必退回主界面」「dispatch 接线」「配置/模板自匹配」。
- **首次实跑看什么**：日志 `[自塑尘脂]` 前缀会逐条打印「已在/已切到」「模板/比例坐标 @ (x,y)」。
  12 月 1 日若失败，先看命中坐标与失败截图，再按实机画面补模板（补了模板就会自动优先走模板，
  比例坐标自动降级为兜底）。

## 绝区零恶名狩猎每周三次 + 自动战斗移植（2026-11-01）

- **路径**（9 张截图逐步确认）：主界面 `F2` → 快捷手册「训练」页签 → 左侧「恶名狩猎」
  → 「库萨里库」行「前往」→「是否立即传送？」确认 → 详情页「下一步」→ 配队页「出战」
  （**配队不改**）→ 等右上角开始计时 → 向前 `W` 走 2 秒 → 自动战斗 → 结算「完成」
  → 循环到本周 3 次 → 左下「奖励入口」→「周期挑战 → 全部领取」→ 返回。
- **自动战斗是照抄 OneDragon 的代码，不是调它的 exe/接口**（2026-11-01 原话：
  「照抄自动战斗代码，那玩意不一定能接出来」）。移植清单：
  - `one_dragon/yolo/yolov8_onnx_cls.py` + `onnx_utils.py` → `FlashClassifier`
    （letterbox 640×640、左上补 114、/255、CHW）；
  - `zzz_od/auto_battle/auto_battle_dodge_context.py` → 闪光闪避（1=红→闪避，2=黄→格挡，都是空格）；
  - `screen_info/battle.yml` → `zzz_battle_assist.py` 顶部的 4 个区域常量（1920×1080 基准）；
  - `template/battle/btn_*.png` → `assets/templates/绝区零-战斗-*.png`（9 张）；
  - `models/flash_classifier/yolov8n-640-flash-20250921/model.onnx` →
    `data/models/flash_classifier/...`（5.7MB，走 `data/` 不进版本库）。
  - **GPL-3.0 本地自用**，与之前复制 OneDragon 模板同一口径。
- **主动砍掉的（不是忘做）**：Yolo 距离识别 + 自动转向（定案「W 走两秒」）；
  音频闪避（soundcard/librosa/scipy/sklearn 四个重依赖）；24k 行 YAML 配队策略 + 条件状态机
  （换成**针对固定配队手写的轮转**，见下条）；逐角色 agent_state 层数识别（先用固定节奏代替）；
  连携技头像模板匹配（换成区域亮度，**实测不可靠所以默认关闭**）。
- **固定配队是紊乱队（2026-11-01 核实）**：用户配队是 蕾米埃尔 / 菲欧妮 / 维琳娜。查
  `src/zzz_od/game_data/agent.py` 确认三人**全是 `AgentTypeEnum.ANOMALY`**：
  - 蕾米埃尔 `remielle`：`DmgTypeEnum.LUMIFLUX`（流光），状态「浮晖」层数条 +「虚曜」连接；
  - 菲欧妮 `phoenix`：`FIRE`（火），状态「燔焰」层数条 +「升变」连接；
  - 维琳娜 `velina`：`WIND`（风），状态「风华」层数条。
  三种属性 = 典型**紊乱队**：A 打出异常 → B 用另一种属性再打出异常 → 触发紊乱高伤。
  所以正确打法不是「谁站场谁连点」，而是**三人轮流上场各自把 E 打出去**。
  **更正（2026-11-01 22:25）**：上一版这里写成「通用策略一次都没引用这三个人的状态模板」，
  是**搜错了关键字**（搜英文 `remielle/phoenix` 未命中，配置里用的是中文状态名）。实际上
  `config/auto_battle/全配队通用.merged.yml` 里 蕾米埃尔 52 行、菲欧妮 20 行、维琳娜 24 行引用，
  另有 `auto_battle_state_handler/速切模板-{菲欧妮,维琳娜}.sample.yml`、
  `蕾米埃尔-入场.sample.yml`、`连携模板-蕾米埃尔.sample.yml`、
  `auto_battle_operation/{菲欧妮-长按普攻-焚罪,蕾米埃尔-入场技}.sample.yml`。
  **OneDragon 是给这三人做过适配的**，而且写得比固定节奏轮转精细得多（见下）。
- **战斗循环（`zzz_battle_assist.py`）**：优先级 闪避 > 终结技 Q > 到点切人 > 特殊技 E > 普攻。
- **键位（2026-11-01 二次核实，之前写反过一次，务必按这个来）**：ZZZ PC 默认
  **闪避 = Shift（或鼠标右键）、切换下一位 = 空格、切换上一位 = C、特殊技 = E、
  终结技 = Q、普攻 = 鼠标左键；1/2/3 是连携队友，不是切人**。
  依据：OneDragon `_KEY_DEFAULTS`（`dodge: shift` / `switch_next: space` / `switch_prev: c`）
  与 ZZZ 官方默认完全一致；实机截图里 Space 标在黄色圆环按钮上，那个是**切人**按钮。
  踩过的坑：曾误判成「空格闪避 + 1/2/3 切人」，那样会变成该闪避时切人、该切人时按连携。
  配置项 `dodge_key` / `switch_key` 可覆盖（改过键位的用户）。
  `dwell_sec=6` 秒到点按空格切下一位；切人动画 0.6s 内不出招。
- **状态驱动（2026-11-01 补齐，`runtime/zzz_agent_state.py`）**：按 OneDragon
  `agent_state_checker.check_length_by_foreground_color` 的算法实现「HSV 前景色过滤 →
  外接矩形宽度 / 条宽 × max_length」，H 环绕（如菲欧妮 H=4±9 → -5~13）拆两段掩码处理。
  参数全抄官方：菲欧妮-燔焰 hsv(4,128,255)±(9,128,55) 上限 120；维琳娜-风华
  hsv(0,255,255)±(90,220,200) 上限 135；蕾米埃尔-浮晖 hsv(143,140,174)±(7,37,81) 上限 100。
  取样坐标：1 号位来自 agent_state/*/config.yml 原值，2/3 号位按同位置其他角色推算
  （OneDragon 只给了菲欧妮 1 号位、维琳娜 1 号位 + 2 人队 2 号位），**首跑必须用日志核对数值**。
- **决策循环（`_decide`）**：站场角色资源条读数值，按 OneDragon 策略分支——
  菲欧妮 燔焰≥90 长按普攻 3.5s 放焚罪（7×0.5s，异放伤害）、<30 切走；
  维琳娜 风华≥85 长按普攻 3s（6×0.5s）、<30 切走；
  蕾米埃尔 浮晖=100 长按强化特殊技 2.5s（模板结尾自带切下一位）、<20 切走。
  长按实现照抄「按下 → 每 0.5s 重复按下 → 松开」；长按期间阻塞主循环不闪避
  （OneDragon 同样用「无视闪光」屏蔽，刻意为之）。
  **资源条读不到（None）自动退回固定 6 秒节奏轮转**，保证不会站着不动。
- **仍未做**：黄光「招架支援」的支援攻击键（简化成同闪避）；连携技触发的主动选择；
  蕾米埃尔「整套入场技」的 3 次切人细节。这些不影响能否打死 boss，影响的是上限。
- **实测阈值（2026-11-01 战斗截图 1919×1079）**：普攻 0.982/0.966；特殊技 0.865/0.876；
  大招**可用 0.820 / 灰 0.602**。OneDragon 用 0.9 是因为它自己截 PNG 无损，这里源图有压缩，
  所以拆成 `ATTACK_THRESHOLD=0.85 / SKILL_THRESHOLD=0.78 / ULTIMATE_THRESHOLD=0.72`。
  另：OneDragon 的「禁用 X」图标模板在当前 UI 完全不命中（得分 ≈0），只能靠亮/灰模板区分。
- **周门控**：`weekly_flow:ZZZ_NOTORIOUS_HUNT=YYYY-Www`，键由 `weekly_flow_week_key()` 生成，
  **整体后移 4 小时**（游戏周一 04:00 刷新）——周一 01:00 仍算上一周，否则会把真正的新一周跳过。
  实测：周日 23:00→W44、周一 01:00→W44、周一 05:00→W45。
- **接线**：`runtime/zzz_notorious_hunt.py`（导航+领奖）、`runtime/zzz_battle_assist.py`（战斗）、
  `foreground_flow_runner` 的 `zzz_notorious_hunt` 分支 + `_BUILTIN_ACTIONS`；
  `flow_configs[.example].json` 新增流程 `ZZZ_NOTORIOUS_HUNT`（3 步：点进入游戏 → 等主界面 →
  恶名狩猎）；`task_batch_runner` 新增 `_WEEKLY_FLOW_BY_APP`/`_WEEKLY_RUNNERS`/`_append_weekly_report`，
  在**两个出口**（正常跑完 / 今日已完成）都调用，与 `_append_monthly_report` 并列。
- **打几次**：流程自己读「本周核心材料掉落次数 N/3」，`min(每周3次, 3-N)`；读不到就按 3 次打；
  读到已满则一次都不打、直接成功返回（并让上层写本周标记，避免每天白启动客户端）。
- **定位策略**：比例坐标点击 + **每步 OCR 校验**（`P_TRAINING_TAB/P_HUNT_ENTRY/P_GO/P_CONFIRM/
  P_NEXT/P_START/P_REWARD_ENTRY/P_CLAIM_ALL`，来自 1080×613 截图）；点完看不到预期文字就整步失败，
  绝不盲点。任何一步失败都 `_leave_to_world()` 退回大世界，避免把游戏留在菜单里。
- **回归**：`tests/suite_zzz_notorious_hunt_20261101.py`（ALL PASS）：周门控三个边界、
  次数解析四种写法、真实截图两帧识别分离、模型缺失降级、3/3 跳过零点击、读不到次数打 3 次、
  进战斗失败判失败并退菜单、dispatch/内建动作/批次调度接线、配置与资源存在。
- **未实机跑过（务必知道）**：8 个导航比例坐标和「W 两秒是否够到 boss」都还没在真机上验证
  （2026-11-01 游戏已关）。首次实跑看 `[恶名狩猎]` 日志的命中坐标与 `[自动战斗]` 的
  「帧/普攻/闪避/特殊技/终结技」统计：帧数高但普攻为 0 说明按钮识别没命中；闪避一直不触发
  说明闪光模型没吃到画面。跑偏时优先补模板、再改 `*_frac`。

### 商店采购禁盲点铁律（2026-11-08，异环 11-07 事故）

- **铁律 2：「看不到商品」的收口按"有没有买到过"分两段**（两处采购循环：
  `monthly_exchange._buy_items` / `zzz_monthly_shop.buy_shop_groups`）：
  买到一半后消失 = 买满隐藏，维持"已购买"口径；**一件都没买到就看不到 =
  布局变化/加载异常，判失败、不写月度标记**，取证截图交人工复核。旧口径
  （11-01"看不到=已买过"）在布局变化时会把没买硬说成买完，已废。
- **配置面**：异环质感骰子/三重钥匙删 `point_frac`、补 `ocr_text`、
  `item_scroll_search` 开翻页（翻页定位同样走模板/OCR，安全）；
  `purchase_verify.labels=["本月库存"]` 已接（它防"点了没买"，防不了
  "买错商品"——买错时邻卡库存也在减，唯一防线就是禁盲点）。
- **回归**：`tests/suite_shop_no_blind_buy_20261108.py`（禁盲点/正路径/OCR 兜底/
  收口语义/example 镜像）+ `suite_nte_monthly_20261101`（断言反转）、
  `suite_monthly_auto_schedule_20261101` / `suite_monthly_exchange_20261025` /
  `suite_zzz_monthly_shop_20261021` / `suite_monthly_scroll_find_20261102`
  （旧语义用例同步反转）。
- **遗留**：质感骰子/三重钥匙 11-07 起不在迷迭兑换首屏，翻页能找到哪屏算哪屏；
  首次实跑看 `[迷迭兑换]` 日志的命中方式（彩色模板/OCR），都找不到时按失败取证
  重新校准。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../notes/incidents/07-operations.md)，此处只保留判据与接线。

### 月商店翻页与自塑尘脂：11-04 首跑三连翻车（补记）

- **滚轮必须逐格发，且要一次滚到底**（2026-11-04 四次取证实锤）：
  三月七 `module/automation/local_input.py::LocalInput.mouse_scroll` 是
  `for _ in range(count): pyautogui.scroll(-1, _pause=True)` —— **一次只发一格、
  每格带 pause**，日志「滚轮滚动 -12 次 / -40 次」就是这个循环。我们旧实现
  `pyautogui.scroll(-5)` 一次性发 delta=-600，Unity 网格逐帧吃 wheel 事件时
  被吞掉，表现正是「8 屏滚完商品卡一行没动」。现改 `SCROLL_STEP=-12` 且
  `_scroll_shop_list` 逐格发 12 个单格事件（间隔 0.08s）。
- **真正的翻页策略照抄 `tasks/daily/ember_exchange.py`**：它不做「每屏滚一点
  + 每屏 OCR」，`start()` 先在顶部整屏扫一遍，没命中的进 `unresolved_items`，
  然后 `_scroll_to_bottom_for_retry()` 把鼠标移到列表正中央
  `RETRY_SCROLL_CENTER_CROP=(955/1920,535/1080,10/1920,10/1080)`，
  `mouse_scroll(RETRY_SCROLL_COUNT=120,-1,False)` **一次性滚到底**，再补扫一次。
  清单商品就在列表最底下。本项目 `_scroll_find_item` 现加同样的「一次到底补扫」
  前置（`_scroll_list_to_edge` + `SCROLL_TO_BOTTOM_TICKS=120`），命中即返回，
  没命中才滚回顶部走原来的 8 屏逐格兜底。
- **「有效滚动」判据**：`_list_text_signature` 只收文字集合、**不带 y 分桶**
  （首版 `y//24` 分桶被卡片光效的 1~2px 抖动骗过，20:17 实跑 8 屏全判
  「文字变化」→ `effective=8`、一次都没切拖动），用 `_signatures_differ`
  的 12% Jaccard 容忍单帧 OCR 抖动；签名不可用才退回旧的像素差判据。
  滚轮连续两次没滚自动切 `_drag_shop_scrollbar` 拖右缘滚动条，两种都无效
  才标 `scroll_verified_dead=1`。真机分支只在签名可用时启用，回归子进程
  统一关掉，绝不动测试机鼠标。
- **自塑尘脂失败取证必须赶在 ESC 之前**：`fail()` 以前先 `_leave_to_main` 再返回，
  上层统一取证拍到的永远是主界面（11-03 / 11-04 证据图只有「观景车厢 / 信使 /
  Enter」8 项），量不到背包网格。现在先 `_capture_bag_evidence` 存
  `HSR_MONTHLY_自塑尘脂_失败前画面*.jpg`（原图 + OCR 标注，只存图不写
  `flow_failures`，避免和 dispatch 层取证重复计数）。
- **四个 `point_frac` 现状（别再凭缩略图推算）**：`craft_button_point_frac=
  [0.574,0.806]` 用 1920x1080 参考图 + `崩铁-自塑尘脂-已达上限.png` 模板自匹配
  核对为 (1102,870)=(0.574,0.8056)，吻合不动；`tab / item / source` 三个是按
  1091x613 缩略图推的，真机 (1353,61) / (769,207) 都没点中 —— 按 B 后 OCR 从
  8 项变 32 项说明背包确实开了，但「贵重物」页签是纯图标、OCR 找不到文字。
  现加 `item_grid_frac` 网格扫描：写死坐标失败后逐格点选，每格用
  「自塑尘脂 + 获得途径」复核详情，命中就把实际比例打进日志，下次把日志里的
  比例填回 `item_point_frac` 即可。两份 `flow_configs` 已同步。
- 回归：`tests/suite_login_agreement_scroll_20261104.py` [3]~[11]（含逐格滚动
  12 次单格事件、签名抖动容忍、一次到底补扫命中）；旧
  `suite_monthly_scroll_find_20261102.py` / `suite_hsr_resin_craft_20261101.py` /
  `suite_monthly_shop_observability_20261104.py` 全部 ALL PASS。
- **改完必须重启 GUI**：11-04 早批跑的是改代码前的 GUI 进程，日志里仍出现
  「按已购买处理」的旧口径；Python/QML 不热加载，重启前所有修复都不生效。

### 三月七小助手已有成熟实现：自塑尘脂 + 余烬兑换（2026-11-04 取证）

**结论：自塑尘脂与专票/通票本月已由三月七完成；「命运的足迹」是开关关着（源码有实现、上限 2 个，不是不支持），本项目清单仍要自己买到。它的「翻页」实现是本项目修滚轮的关键参考。**

- 源码：`github.com/moesnow/March7thAssistant` → `tasks/daily/synthesis.py`
  `Synthesis.self_molding_resin()`（47-84 行）。安装目录
  `<DownRoot>\March7thAssistant_v2.2.0.3_full` 是打包版（无 `.py`），但有
  `assets/images/**` 全套模板、`config.yaml`、逐日与逐次运行日志。GPL-3.0 本地自用，
  与之前复制 OneDragon 模板同一口径。
- 本机配置（`config.yaml` 204-211）：`asset_self_molding_resin_enable: true`，
  timestamp `1793503852` = **2026-11-01 11:30:52 合成成功**；
  `asset_ember_special_pass / regular_pass_enable: true`，timestamp =
  11-01 11:31:13 / 11:31:24 **购买成功**；「命运的足迹」本地特意关掉。
  11-04 20:14 运行日志四项都报「自动…尚未刷新」＝本月已完成，不是没做。
- **自塑尘脂路径与本项目背包路径完全不同**（11-01 日志 1252-1306 行，1920x1080）：
  ESC → 手机菜单 → 点「合成」(1601,489) → 消耗品合成页 → 点「材料合成」页签 (911,66)
  → 点「筛选」(124,988) → OCR 点「遗器培养材料」(568,452) → 确认 (1167,809)
  → 在 `crop(75,103,421,331)` 里点 `share/synthesis/resin.png`（备 `resin2.png`）命中 (159,182)
  → 右侧 `crop(1088,125,193,61)` 确认「自塑尘脂」→ `crop(1087,848,200,44)` 判「已达上限」
  → 点 `plus.png` (1562,870) → 点 `zh_CN/synthesis/synthesis_button.png` (1183,984)
  → 确认 (1167,700) → `click_close.png` 关闭 → 存时间戳。
  **先筛选「遗器培养材料」后自塑尘脂固定在第一格**，不需要背包、不需要「贵重物」
  页签，也不需要任何 `point_frac` 猜测；「已达上限」那块 crop 与本项目
  `崩铁-自塑尘脂-已达上限.png` 的 y=848~894 完全对齐，是同一条红条。
- **余烬兑换也由它做**（11-01 日志 1310-1400 行）：商店 (1322,408)
  → 兑换商店 (166,382) → 「余烬兑换」页签 (664,130)（用 `RGB(224,224,225)` 占比
  0.7467 / 阈值 0.7 判选中态）→ OCR 读「星轨专票 / 星轨通票 可兑换：5/5」
  → 点商品 (434,377) → `share/ember_exchange/plus.png` 连点 4 次 (1374,632)
  **一次买满 5 个** → 确认 (1167,740) → 关闭 (961,790)。
- **「命运的足迹」是开关，不是没实现**：`tasks/daily/ember_exchange.py` 的
  `ITEMS` 里第三项就是
  `EmberExchangeItem("命运的足迹", "asset_ember_tracks_of_destiny_enable", ..., 2)`，
  与专票/通票共用 `_purchase_item` / `_find_purchasable_item` / `plus` 加号流程，
  只是本机 `config.yaml` 把该 `enable` 设成 `false`、timestamp=0。
  11-04 20:14 日志直写「每月自动购买「命运的足迹」未开启」。
  所以本月它**确实没买**，我们清单里的 ×2 要么自己买、要么把开关打开。
- **三月七的「翻页」＝下滚补扫**（`ember_exchange.py`）：
  `RETRY_SCROLL_CENTER_CROP=(955/1920,535/1080,10/1920,10/1080)`、
  `RETRY_SCROLL_COUNT=120`，`_scroll_to_bottom_for_retry()` 先
  `auto.click_element(..., "crop", action="move")` 把鼠标移到列表中心，等 1s，
  再 `auto.mouse_scroll(120,-1,False)` 一次滚到底，`start()` 对
  `unresolved_items` 在底部补扫一遍（`accept_sold_out=True` 还能认「已售罄」）。
  11-01 那次商品在顶部第一屏所以没触发，但代码路径一直在。
- **对 11-04 事故的正确归因（更正上一版错误结论）**：证据图里看不到
  5/5、2/2 不是「卡片到上限消失」，是**列表没滚到底、商品压在最底下**（
  20:40 实锤）。根因链：① `pyautogui.scroll(-5)` 一次性大 delta 被游戏吞掉；
  ② 逐屏 12 格 × 8 屏的策略根本到不了底部，中间每屏还夹 6~8s OCR；
  ③ 首版文字签名带 `y//24` 分桶，卡片光效抖动让 8 屏全判「文字变化」，
  `effective=8` → 严格语义被绕过，最后又「按已购买处理」。
  上一版写的「已买完/整卡消失」是凭一屏 OCR 硬推的，作废。
- 可复用模板（本地路径，1920x1080 基准）：`share/menu/synthesis.png`、
  `share/synthesis/{filter,enter_material,resin,resin2,plus}.png`、
  `zh_CN/synthesis/synthesis_button.png`、`zh_CN/base/{confirm,click_close}.png`、
  `screen/synthesis/{consumables,material}.png`、`share/ember_exchange/plus.png`。

### 崩铁每月事项交接给三月七（2026-11-04 定案）

- **决定**：自塑尘脂 + 余烬兑换（专票/通票/命运的足迹）整体交给三月七，
  本项目 `HSR_MONTHLY` 停用，不再重复实现、不再抢游戏窗口。
- **三月七侧**：`<DownRoot>\March7thAssistant_v2.2.0.3_full\config.yaml` 把
  `asset_ember_tracks_of_destiny_enable` 从 `false` 改 `true`；
  `asset_ember_tracks_of_destiny_timestamp` 保持 `0`，这样
  `Date.is_next_month_x_am(0, refresh_hour)` 判为已跨月，下次 `main` 运行
  时「命运的足迹」进 `pending_items`，按 `exchange_limit=2` 一次买满。
  其余三个开关（自塑尘脂 / 专票 / 通票）本来就是 `true`，且 11-01 的
  timestamp 已写，本月不会重复买。
- **本项目侧**：`flow_configs(.example).json` 的 `HSR_MONTHLY.enabled=false`
  （步骤定义保留，随时可改回）。**不能只改配置**：`run_flow` 对 disabled
  返回「流程已禁用」，`_append_monthly_report` 会把它当失败写一行 ❌，
  而且不写月度标记 → 收尾补漏每批次重试。所以
  `task_batch_runner._run_pending_monthly_flow` 新增前置检查：
  读到 `enabled=false` 就打一行 info 并返回 `None`，不启动客户端、不报错。
  其它 `ZZZ_MONTHLY / GENSHIN_MONTHLY / NTE_MONTHLY` 不受影响。
- **注意**：改的是本机外部程序的配置（不在本仓库版本控制内）；换机器或
  重装三月七要重新确认这四个开关。`m7a.exe --status` 可查运行状态，
  运行任务会弹 UAC 并接管游戏窗口，别在无人值守时静默触发。
- 回归：`tests/suite_hsr_monthly_handoff_20261104.py`（开关/两份配置/
  禁用安静跳过/未禁用仍触发，4 组 ALL PASS）。

### 版本周期流程门控 `version_cycle:<KEY>`（2026-11-12，第三种刷新节奏）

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
  [04-game-flows/monthly-shops.md](04-game-flows/monthly-shops.md) 的「异环猎人交易所」条。
  app_key=`NevernessToEverness`（日历源是官网公告，版本号形如 1.6）。与 NTE_MONTHLY
  （集市兑换 → 迷迭兑换，自然月）互不影响。回归
  `tests/suite_nte_hunter_exchange_20261220.py`。

### 外部脚本交接进度监控（2026-12-20 定案，12-21 落地）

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
- **路径解析**：从 `app_config.json` 的 `HonkaiStarRail` → `March7th`、
  `ZenlessZoneZero` → `OneDragonDirect` launcher 推安装根目录；也支持
  `GAMEAUTO_MARCH7TH_ROOT` / `GAMEAUTO_ONEDRAGON_ROOT` 环境变量覆盖。
  文件缺失、字段缺失、日期解析失败一律 `❓ unknown`，**绝不把「读不到」写成
  「已完成」**。
- 回归 `tests/suite_external_handoff_20261220.py`（三月七四态/开关关闭/旧配置/
  时间戳为 0/月初不告警；OneDragon 3-2-1-0、上周记录、运行中、loop=false、
  周一 04:00 边界、坏字段；接线端到端：done 也进报告、unknown 进 warnings）；
  `tests/suite_external_handoff_weekly_20261221.py`（货币战争/历战余响本周完成、
  上周 waiting、开关关闭、无记录、字段缺失；丽都周纪本周领奖/失败/运行中/上周
  记录/坏字段/未来日期、周一 03:59 与 04:00 边界；collect 覆盖三项）。

### 异环「获得物品」浮层：不点不散，会伪造「本月已买完」 (2026-11-05)

- **现在的处理**：`_dismiss_reward_popup` 在每次买成功后 OCR 检测浮层文字，
  有就点右下空白 `(0.92, 0.93)`（浮层是居中卡片，右下避开左侧导航/顶部页签/
  商品卡），复查最多 3 次；三态返回 `None`=本来没有、`True`=已关闭、
  `False`=关不掉。关不掉时 `_buy_once` 返回新码 `REWARD_POPUP_STUCK`，
  `monthly_exchange._buy_items` 和 `zzz_monthly_shop._buy_items` 都把它判成
  失败（**不在** `ALREADY_BOUGHT_REASONS`），于是不会写月度标记，下批会重试。
- **误写标记要手工清**：`_run_monthly_flow` 只看 `run_flow` 的 bool，一旦误判
  成功就写死本月标记，代码修好也不会自动补买。11-05 已把
  `monthly_flow:NTE_MONTHLY` 的值备份到
  `data/artifacts/monthly_flow_nte_marker_backup_20261105.json` 后清成空串。
  **以后遇到「买了但数量不足却报 ✅」先查这个键**，别只改代码。
- **买完不关**：`NTE_MONTHLY.close_process_on_finish` 原为 `false`，20:17 启动的
  启动器窗口挂到 20:44。现改 `true`；同时 `run_flow` 的 finally 增加
  `reused_window` 保护 —— 流程接管用户已经开着的游戏时只保留、不误杀
  （`skip_steps_if_process` 正是这种场景），确实要连复用窗口一起关就显式配
  `close_reused_window: true`。`_leave_to_main_world` 的 ESC 现在走扫描码按键
  （见 04-game-flows 绝区零段），浮层关掉后能正常逐层退回主世界。
- 回归：`tests/suite_nte_reward_popup_20261105.py`（浮层三态 / 失败码 /
  两个购买循环 / 收尾配置 / 备份取证）。
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../notes/incidents/07-operations.md)，此处只保留判据与接线。

> AI生成
