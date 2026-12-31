# 薅羊毛各站点领取口径

> 从 [../07-operations.md](../07-operations.md) 按主题拆出（原文搬移，未改语义；标题统一为二级以便归入本篇）。

## Qoder 每日积分领取流程（2026-10-20 接入薅羊毛集合）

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
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../../notes/incidents/07-operations.md)，此处只保留判据与接线。

## TeleAgent 每日签到（2026-11-14 接入薅羊毛集合）

- **任务事实**：TeleAgent（电信星辰超级智能体 v3.0.1，Electron，`<ProgramFiles>\teleagent\TeleAgent.exe`，
  进程 `TeleAgent.exe`，窗口标题含 "TeleAgent"——同进程还有桌面宠物悬浮窗，必须按标题过滤）每日可领
  100 积分。定案：**并入薅羊毛集合**（`WOOL_FLOW_KEYS` 追加 TELEAGENT，GUI/WebUI/WoolFlow/
  定时任务自动获得）、**跑完关进程**、**入口 = 点击左下角头像/用户名**（实测「稳定进入签到」）。
- **页面模型（实机两张截图实锤）**：点头像/用户名 → 弹出用户面板（含 积分余额/权益中心/积分福利社块）。
  未领态：福利社块显示「每日可领100积分 **立即领取 >**」；已领态：变「**今日已领 ✓**」徽章 +
  「已领 N 天 | 累计 100积分」。点击「立即领取」后文案就地变化，无已知弹窗。
- **流程设计**（`flow_configs.json` 的 `TELEAGENT`，七步全 OCR、零模板）：
  等主界面（新建任务/随时待命，timeout 60 容 Electron 冷启动）→ 关更新提示（optional，只点
  「忽略/稍后」，`ocr_region_frac=[0.0, 0.55, 0.35, 1.0]`：2026-12-25 实拍静默下完更新后弹
  「更新已就绪，是否重启？」/「重启·稍后」，按钮在窗口底端 y≈0.95，旧 0.9 会裁掉按钮行）→
  关积分到账弹窗（见下条，optional，只点「开心收下」）→ 点左下角 `user_` 前缀
  （region 锁左下角，容忍改名；`dismiss_texts: ["忽略", "稍后"]` 兜底晚弹的更新/重启提示）→ 等「**积分余额**」出现（**面板专属词**，主界面左下另有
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

## 码道Agent Space 每日领取（2026-11-16 接入薅羊毛集合）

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

## AStudio 每日福利领取（2026-11-17 接入薅羊毛集合）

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

## DuMate 每日签到（2026-11-17 接入，2026-11-26 改为真实签到）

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

## 商汤小浣熊 每日积分领取（2026-11-22 接入，2026-12-09 改口径；2026-12-17 滑块弹窗可关掉重领）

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
> 本节的事故现场、根因与逐条复盘已移到 [07-operations 事故复盘](../../notes/incidents/07-operations.md)，此处只保留判据与接线。

## DoubaoWork 每日签到领 200 额度（2026-12-02 接入；2026-12-17 改签到）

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
- **2026-12-29 卡片改版（客户端 2.42.17）**：文案换成「签到领 200 额度」（无「今日」）+
  副标题「天天来豆包，免费领额度」+ 卡片**右侧**「立即签到」+ 右上角 ×；按钮与副标题近乎同一
  水平线，锚点必须靠标题行（「签到领」）才在其上方。实机帧（10:45:23）只露面约 2.5s 就被关掉
  （25.22 帧还在、25.58 帧消失，日志无点击），锚点白名单已补「签到领」「天天来豆包」；同日前端
  日志文件换名（`saman_frontend_*.log` 停更，新 `saman_2026.1229.0.log`/`.alaudalog` 明文无
  daily_signin）→ 日志兜底在新版本实际失效，核验只靠 OCR。**抢卡加速（2026-12-29）**：步骤1
  `post_delay_sec=0`（原 1.0），`claim_daily` 前台窗口先直接 OCR 当前帧（快路径，省
  `ensure_visible` 的 focus+0.8s），未命中或不在前台才走原慢路径；点击仍过前台防护闸。
- **签到核验口径（fail-closed，无模板全 OCR）**：先认卡片锚点（今日签到领 / 额度可用于
  完成工作任务 / 今日签到 / 签到领 / 天天来豆包），再认**锚点正下方**纵距 ≤0.20h 的「立即签到」块（无锚点不认，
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

## 灵犀AI助手 每日算力豆（2026-12-08 接入薅羊毛集合）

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

## AutoClaw 每日打开即关闭（2026-12-21 接入薅羊毛集合）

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

## SCNet 计算服务 每日免费 Tokens 领取（2026-12-25 接入薅羊毛集合）

- **任务事实**：SCNet 计算服务（曙光智算 Electron 客户端，
  `<ProgramFiles>\scnet\scnet-client\计算服务.exe`，进程 `计算服务.exe`，
  主窗类名 `Chrome_WidgetWin_1`、标题 `计算服务`），每日免费领 3000 万 Tokens
  （适用于 SCNet-Max，领取后 7 天有效）。`WOOL_FLOW_KEYS` 追加 `SCNET`（排末位），
  GUI/WebUI/WoolFlow 自动获得；exe 走 `flow_exe_paths.SCNET`，GUI「路径配置」页已加条目。
- **两代活动入口（2026-12-25 接入当天客户端由 v4.2.2 自动更新至 v4.4.1）**：
  - **v4.4.1（现行，`app.asar` 与实机截图核实）**：取消了右上角「活动福利」下拉，改为
    **左侧窄栏底部铃铛**（`通知与动态`，左下角圆形头像正上方）+ **左侧事件卡片停靠区**
    （`活动福利` / `每日免费领` / `立即领取`）。打开收件箱切「动态」→「活动」可见条目，
    点击「立即领取」后弹 toast `领取成功`，卡片徽章变 `今日已领取`（提示 `明日 00:00`）。
  - **v4.2.2（用户截图参考）**：右上角 `活动福利 / N项活动` 胶囊 → 下拉面板 →
    `每日免费领 3000 万 Tokens` 右侧黑底 [立即领取]。
- **防误判铁律（双活动并存）**：v4.2.2 截图同时挂着「每日免费领 3000 万 Tokens」
  （未领，`立即领取`）与「超算互联网11.11 年终钜惠」（长期态 `已领取`）。若整帧搜裸
  「已领取」会把未领的每日活动误判幂等成功。`runtime/scnet_claim.py` 强制：
  **`立即领取` 优先于 `已领取` 判**；裸 `已领取` 仅在邻近每日上下文词
  （`每日免费领`/`3000万`/`Tokens`/`明日00:00`）且同帧无 `立即领取` 时采信；
  `今日已领取` / `领取成功` 为无歧义证据；`正在领取` / `领取结果待确认` / `领取失败` /
  空 OCR / 找不到每日条目一律 fail-closed。
- **铃铛定位**：模板 `assets/templates/scnet-通知铃铛.png`（23×25，v4.4.1 1936×1048
  实机裁剪，自匹配 1.0000，全窗误命中 0.6097，左下条带 `x≤0.08w, y≥0.70h` 天花板 0.2717）；
  若带未读红/蓝角标导致模板失配，回退固定窄栏偏移 `(left+34, top+h-80)`。
- **权限与关闭口径**：2026-12-25 实测 `计算服务.exe` 以管理员运行（普通进程
  `OpenProcessToken` 返回 `ERROR_ACCESS_DENIED`），本程序须同样提权运行，否则 UIPI
  静默吞点击。`reuse_existing_window=true` 且 `close_process_on_finish/fail=false`
  （用户日常用它管理项目，集合收尾按进程名批量清理会误杀会话）。
- **实机验证到哪一步**：已完成窗口/进程/提权态枚举、`app.asar` v4.4.1 交互文案提取、
  通知铃铛模板误命中测算与全打桩单测；当天用户已手领（账户页见 `SCNet-Max`
  3000 万生效中），且当时壳非管理员无法点击实机窗口。**完整未领态提权实机链路
  待次日首跑核对**（关注日志：铃铛命中坐标、收件箱切「动态→活动」是否直接露出卡片、
  点击后是否见「领取成功 / 今日已领取」）。
- **回归**：`tests/suite_scnet_wool_20261225.py`（接线锁 / schema / 双活动并存防误判 /
  v4.4.1 与 v4.2.2 全打桩链路 / fail-closed），已登记 CI。

## PhanthyWork 每日打开即关闭（2026-12-28 接入薅羊毛集合）

- **任务事实**：PhanthyWork（Tauri + WebView2 桌面端，`<数据盘>\Program Files\PhanthyWork\PhanthyWork.exe`，
  进程 `PhanthyWork.exe`，主窗类名 `Tauri Window`、标题 `PhanthyWork`，实测 1936×1048 @(-8,-8)）。
  用户口径「**打开 5s 关闭即可**」——纯开合零点击（同 AUTOCLAW），无签到卡可点。WOOL_FLOW_KEYS
  追加 `PHANTHYWORK`（排末位），GUI/WebUI/WoolFlow 自动获得；exe 走 `flow_exe_paths.PHANTHYWORK`。
- **⚠ 与 DOUBAOWORK 同级的宿主风险（更极端）**：PhanthyWork 本身就是本 Agent 的宿主应用
  （2026-12-28 实测进程链 `PhanthyWork → claude-sidecar → phanthy-codeo → pwsh`），也是桌面
  用户会话的载体。`close_process_on_finish/fail` **固定 false**——集合收尾 `_close_wool_flow`
  按进程名批量清理，置 true 等于把宿主一起杀掉；真正的关闭只由 `wool_open_close_app` 按 pid
  完成，四道闸生效。**宿主祖先闸对本流程运行时必触发**（自动化就跑在 PhanthyWork 里），
  即流程实际效果是「本轮拉起的实例停 5s 后关闭；GUI/WebUI 自身场景命中宿主闸只记账不动手」。
- **流程设计（两步，同 AUTOCLAW 骨架）**：①等主界面（`wait_template` OCR
  「新建任务 / 定时任务 / IM 频道」三候选，**非 optional**——左侧栏常驻项，2026-12-28
  PrintWindow 参考帧 `data/artifacts/ref_phanthywork_20261228.png` 实拍；它同时是强制结束
  成败判定，schema 要求 `wool_open_close_app` 收尾前必须有非 optional 核验步）②`wool_open_close_app`
  （`hold_sec=5` → WM_CLOSE → 20s 没退按 pid 精确结束进程树）。
- **窗口特殊性（Tauri/WebView2，2026-12-28 实测）**：主窗类名是 `Tauri Window`（非 Electron 的
  `Chrome_WidgetWin_1`），界面在 `WRY_WEBVIEW` 子窗里；**被其他窗口全屏遮挡时 PrintWindow /
  BitBlt 都取不到自身画面**（访问被拒 error 5），只有 `Intermediate D3D Window` 子窗可
  PrintWindow 成功（取证用；生产 run_flow 走聚焦 + 遮挡复核，行为正确）。窗口标题栏顶部有
  全屏录制指示条时 OCR 不受影响。
- **跨天口径（同 AUTOCLAW 严格每天重新打开）**：复用今天 0 点前启动的实例判红
  「跨天未重启」，不伪造「今日已打开」；PHANTHYWORK 不进 `CLAIM_VERIFIED_REUSE_FLOWS`。
- **实机验证到哪一步**：窗口/进程/锚点取证完成（参考帧见上，OCR 锚点取自实拍画面）；本机
  现有实例是 12-28 23:31 启动的当日实例，**完整 `run_flow("PHANTHYWORK")` 未实机跑过**——
  首跑看日志应出现「已启动 → OCR 新建任务 → 停留 5s → 已正常退出」；若 OCR 不认锚点
  （WebView2 渲染字形与 Electron 有差异），按 `flow_failures` 取证帧补候选，不猜坐标。
- **回归**：`tests/suite_phanthywork_wool_20261228.py`（双份配置/schema 正反例/`[0,1]` 终验/
  接线锁/末位锁移交/本机路径/**宿主祖先闸专项**/跨天判红/5s 停留/四道关闭闸/dispatch 透传），
  已登记 CI。

## WPS 灵犀 每日智点（2027-01-01 接入薅羊毛集合）

- **任务事实**：WPS 灵犀（WPS 的 AI 助手，Electron，`<ProgramFiles>\lingxi-desktop\WPS 灵犀.exe`，
  进程 `WPS 灵犀.exe`，主窗类名 `Chrome_WidgetWin_1`、标题 `WPS灵犀`——进程名带空格、标题不带）。
  主界面**左下角轮播推广卡**（每 6s 切一张：登录奖励 /「灵犀成长计划」/ 邀请好友；app.asar
  `growth-plan-carousel` 的 `TN(..., 6e3)`）：登录奖励态 =「每日登录领奖励」+「每日可领 100 智点，
  领取后31天内有效」+ [前往领取] + 右上角 ×（点了当天不再显示）。**已领态该卡被前端
  `.filter(a=>a.id!=="login-reward"||n!=="claimed")` 直接滤掉**，轮播只剩「灵犀成长计划」
  （[立即前往]）等卡——「看不到登录奖励卡」不能直接当已领，要走成长计划卡到成长页复核。
  `WOOL_FLOW_KEYS` 追加 `WPSLINGXI`（排末位），GUI/WebUI/WoolFlow 自动获得；exe 走
  `flow_exe_paths.WPSLINGXI`，GUI「路径配置」页已加条目。
- **流程（两步）**：①等主界面（`wait_template` OCR「新任务 / 助理 Linx / 让工作不必从头开始」
  任一，非 optional，2026-12-31 实机主窗截图）→ ②内建动作 `wpslingxi_claim_daily`
  （`runtime/wpslingxi_claim.py`）全包：主界面左下角区域闸内认轮播卡 → 点「前往领取」
  （登录奖励卡）或「立即前往」（成长计划卡）→ 等 `window.open` 的 1100×720 独立窗口
  「灵犀成长计划」（同进程）→ 左卡「每日登录奖励」可领态点「立即领取」→ 核验居中弹窗
  「奖励已到账 / 每日登录奖励已领取 / +100 智点 / 到期时间 / [知道了]」→ 点「知道了」→
  成功时关掉本轮打开的成长计划窗口（WM_CLOSE，关不掉只告警）。
- **UI 几何（2026-12-31 三张实机截图 OCR 定标）**：
  - 主窗 1259×881：卡片 x 0.056-0.240、y 0.883-0.963；「前往领取」center (263,838)；区域闸
    `x ≤ 0.35w、y ≥ 0.80h`。参考帧 `data/artifacts/ref_wpslingxi_main_20261231.png`。
  - 成长窗 1080×708：左卡「每日登录奖励」x 0.046-0.267、y 0.453-0.80；「立即领取」center
    (229,556)，已领态同位置变「今日已领」；右卡「连续活跃奖励」从 x 0.326 起，区域闸
    `x ≤ 0.35w、y 0.40-0.88` 不会串到右卡。参考帧 `ref_wpslingxi_claimable_20261231.png` /
    `ref_wpslingxi_success_20261231.png`。
- **成败口径（fail-closed，无本地领取日志）**：主界面卡片「已领取」、成长页「今日已领」、
  上次遗留「奖励已到账」弹窗都按已领幂等通过；点「立即领取」后必须 OCR 到「奖励已到账」+
  「每日登录奖励已领取」双词，或左卡变「今日已领」，都没有 → 失败。轮播卡等满 30s 仍等不到
  （被 × 关掉/未登录/活动下线/轮播没轮到）→ 直接失败，**不按幂等成功糊弄**（卡片有独立 ×，
  昨天领过不代表今天已领；沿用 LINGXI 收紧口径）。成长页等不到「每日登录奖励」状态 → 失败。
  成功弹窗「知道了」关不掉只告警、不判失败（同 lingxi_claim）。并块兜底：按钮都在块右下角，
  按「块右缘 -30px、块底缘 -10px」换算（box 是截图局部坐标、center 是屏幕绝对坐标，用相对
  块中心偏移）。
- **权限与关闭口径**：2026-12-31 实测客户端与普通进程同为 Medium IL（TokenElevation=0），
  无需管理员；若将来提权运行，`run_flow` 的 `_uipi_block_reason` 会拦。`reuse_existing_window=true`；
  `close_process_on_finish/fail` **固定 false**：WPS 灵犀是用户日常 AI 助手，集合收尾
  `_close_wool_flow` 按进程名批量清理会误杀用户会话（只关本轮自己打开的成长计划窗口）。
- **未实机跑完整 `run_flow("WPSLINGXI")`**：2026-12-31 23:52 用户手动领取截图 + app.asar
  文案/状态机取证 + 本机窗口/进程枚举（主窗/成长窗同 PID、成长窗 1100×720、IL 均为 Medium）
  完成；状态机与全链路点击由打桩套件覆盖。本次 AI 会话的执行环境对 Win32 窗口操作（SetForegroundWindow/
  SetWindowPos/ShowWindow）一律返回拒绝访问，无法聚焦实窗做自动化验证；首跑看日志应出现
  「已点击主界面卡片「前往领取」」→「已打开「灵犀成长计划」窗口」→「已点击「立即领取」」→
  「已点击成功弹窗「知道了」」→「领取核验通过」；若 OCR 锚点不认（WebView2 字形差异），按
  `flow_failures` 取证帧补候选，不猜坐标。**主窗最小化时** run_flow 的复用检索只认可见且非
  最小化窗口，会重新拉起 exe（单实例把原窗唤回）再经「未找到本轮新窗口→复用已存在的陈旧窗口」
  兜底接管，会多吃 `window_wait_sec=20s`。
- **回归**：`tests/suite_wpslingxi_wool_20270101.py`（接线锁 / schema 正反例 / 纯函数三处状态机
  与并块换算 / 区域闸 / 双词弹窗 / pick_growth_window / claim_daily 打桩全链路 / 关窗），已登记 CI。

> AI生成
