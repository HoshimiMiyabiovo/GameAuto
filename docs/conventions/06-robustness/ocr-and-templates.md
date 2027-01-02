# OCR、模板匹配与资源路径

> 从 [../06-robustness.md](../06-robustness.md) 按主题拆出（原文搬移，未改语义；标题统一为二级以便归入本篇）。

## OCR 防护两条铁律 (重要, 2026-10-17)

**背景事故**：2026-10-17 09:59-10:03 XM 流程整体失败。窗口不可用 → OCR 安静回退全屏 → 记事本里开着的 `auto_runner.log` 被拍进截图 → OCR 把日志文字当成「进入脱机」假命中（0.87）→ 点到记事本上 → 确认失败 → 步骤重试到耗尽。即注释里的"自己干扰自己"。

- **铁律 1：窗口不可用不许回退全屏**。`runtime/ocr_click_tester.py` 的 `ocr_window_content(logger, hwnd, region)`：传了 hwnd 但 `_ensure_window_region` 返回 None（最小化/已关闭）→ 先 `_restore_window_if_minimized()` 尝试 SW_RESTORE 还原；仍失败 → 打 ERROR（30s 节流）+ **返回 `[]`**。上层按"未匹配"重试，`run_flow` 的 `_refresh_flow_window` 会重新枚举窗口——比全屏瞎认正确。区域优先级不变：显式 `region` > hwnd 窗口区域 > 全屏（仅 hwnd=None 且 region=None 时才真全屏）。
- **铁律 2：日志污染硬拦截，不只告警**。`_check_log_contamination(logger, results) -> List[Dict]` 现在**返回剔除后的结果**：命中 `_LOG_SIGNATURE_PATTERNS` 的 OCR 条目一律剔除、禁止参与匹配。阈值策略：≥2 条才节流告警（防噪音）；**任何 1 条命中即剔除**（防漏网）。目标文字都是界面标签（进入脱机/登录/开始），不含日志特征模式，剔除不会误杀目标。
- 回归测试：`artifacts/test_ocr_guard_20261017.py`（7 个用例：干净零误剔 / 污染剔除 / 单条也剔 / 死窗口不抓屏 / 还原成功后继续 / 显式 region 优先）。改这块代码后必须跑。
- 模板匹配路径 `_locate_template_in_window` 本来就是 `rect=None → return None`，没有全屏洞，别改出洞来。

## OCR 引擎：onnxocr v6 单档（2026-11-07 晚定稿）

- **单档架构**（`runtime/ocr_click_tester.py`）：唯一引擎 `_get_onnxocr_engine()` = onnxocr PP-OCRv6（CUDA）。RapidOCR（v3 mobile）与 v4 server / v5 onnxocr 已于 2026-11-07 全部删除——基准实测 v3 全窗漏检、v4 慢（窗口 1019ms）、v5 det box_thresh=0.6 漏检；v6 全窗命中且最快（窗口 239ms / panel 15ms，相似度 1.00）。Tesseract 仅作可选兜底。
- **免检测单行识别（2026-12-17）**：`ocr_recognize_region(logger, region)` →
  `OnnxOcrEngine.recognize` 用 `det=False` 只走识别头，用于检测头丢首字/并框的
  场景（逆水寒回赞按钮首字被顶部装饰压住，全窗只剩 `赞167.6万|详情`；把按钮
  左段按一行裁出来直接识别，两帧都稳定读回 `已赞`）。只用于「复核一行文字」，
  不替代整窗 OCR；截图/识别失败返回 None，调用方按读不出处理。
- **步骤 opt-in**：`"ocr_precision": true` 步骤走高精度链（`_locate_with_ocr_fallback` → `ocr_find_any_text` 透传 `engine=`）；失败取证同步骤也用高精度引擎。引擎不可用时 `_get_onnxocr_engine` 返回 None，上层按未匹配重试。
- **CUDA 依赖**：onnxruntime-gpu + NVIDIA 运行库 pip 轮子（cublas/cudnn9/cufft/curand/cusolver/cusparse/cuda-runtime/nvjitlink，共约 2.5GB DLL）。`_ensure_nvidia_cuda_dlls(force=True)` 把 site-packages/nvidia/*/bin 加进 DLL 搜索路径 + PATH（必须在 session 创建前；CUDA EP 缺 DLL 会**静默回退 CPU**）。全局 env 门控 `GAMEAUTO_OCR_CUDA=1`。
- **显存错峰**：v6 走 CUDA EP 单进程常驻 ~730MB（nvidia-smi 实测）。GUI 常驻但 OCR 只在批次任务时用，`run_task_batch` 收尾调 `_release_onnxocr_engine()` 卸载引擎（断引用 + gc），与 ok-ww（鸣潮）/ok-ef 等独立 GPU 进程错峰；下次批次首次 OCR 自动重建（冷启动 ~450ms）。实测释放回落 ~81%、残留 ~137MB（onnxruntime CUDA 显存池固有，Python 侧无法完全消除，要 100% 归还需子进程隔离）。
- **基准**（`tools/bench_ocr_engines.py`，RTX 5070，XM 窗口 901×610，预热后 best of 3）：v6 窗口 239ms 命中（整行 1.00）、panel 15ms。结果 `data/artifacts/ocr_bench_20261107.json`。
- 回归：`tests/suite_onnxocr_precision_20261107.py`（vendored 无 one_dragon 残留 / v6 命中与格式 / CUDA EP / 工厂单档 / runner 接线）；`suite_step_ocr_region_20261107.py` 锁 v6 端到端命中与区域换算。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## OCR 空格拆字：子串匹配前先去空白归一化（2026-11-08 XM 实锤）

- **事实**：onnxocr v6 会把部分英文标签**稳定**拆开——"Unity" 两天三次取证都是
  "Uni ty"（11-07 10:37 conf 0.78、11-08 08:17 conf 0.96），不是偶发抖动；同帧其余
  标签（Flash/精灵因子/巅峰圣战…）全部正常。中文标签未见此现象。
- **规则**：拿 OCR 文本做**子串包含类**匹配（标签页/目标词/锚点/去重键）时，两边先过
  `runtime/ocr_text.normalize_ocr_text`（2026-12-15 起全项目唯一实现：去全部空白/全角空格、
  去间隔点 `·•・` 与省略号 `…`、strip 首尾装饰符 `·•●○>›»→✓×` 与句点 `.．`、转小写；
  保留数字中间的小数点）再比。各模块的 `_norm_text` / `_norm` / `_normalize_text` 只是它的
  别名或转发（保留模块级名字供套件打桩），**不要再写新的归一化函数**。原始子串匹配会在
  稳定拆字上永远落空。
  `_rank_ocr_candidates` 的分级匹配有漏字反向兜底不受影响；这里是手写子串的地方，
  别照抄原始 `in`。
- **领取等待**：`_wait_for` / 分相预算闭包同型代码在五个羊毛领取模块里收成
  `runtime/ocr_poll.py`（`wait_for_ocr` 每轮先心跳再查 stop_check 再 OCR；`claim_budget`
  返回 `(deadline, budgeted, stopped)`）。各模块保留 `_wait_for` 薄包装并传 `ocr=_ocr`，
  模块级 `patch.object(模块, "_ocr")` / 改 `POLL_SEC` 的打桩点不变。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## OCR 命中即存在：禁止用绝对坐标带拦点击（2026-12-02 定口径）

- **口径**：onnxocr v6 命中目标文字就等于目标存在。位置只允许两种用途——
  ①在多个同名候选之间排序/消歧（取列内、取离锚点近的），②限定"哪一列/哪个面板"
  这类语义边界（如左侧 20% 宽排除右侧商品网格里撞词的商品名）。
  **禁止**用绝对窗口比例带把命中判成未命中，也禁止在漏识时退化成点一个写死的比例坐标。
- **要位置就给相对关系**：竖列条目用 `baijing_common._resolve_column_entry`
  （列序表 `RETAIL_SIDE_ORDER` + 本帧具名行实测行距，±1 行邻居优先）；
  弹窗按钮之类用「锚点文字 + 偏移」（商品名 → 价格数字就是名下方 0.035 窗高）。
  内容刷新导致整列位移时相对锚点自己跟着走，绝对坐标必然过期。
- **省时间**：一份 OCR 快照喂多个判定（`_scene_results` + `_pick_result`），
  别每个判定各截一次屏——这套语义定位的目的就是不掉回回放的耗时，不是给它加戏。
- **安全网不变**：页面是否切对仍由页面**独有内容**判定（有猫兑换页的「大猫兑换/橘猫尊享」），
  不是由坐标判定；定不出坐标就失败并落 `flow_failures` 取证（截图 + 当帧文字 + 列快照），
  绝不"赌一把点一下"。见 [[feedback-verify-state-no-fake-success]]。
- **危险的是盲点，不是错页**（2026-12-02 纠正）：错页会被页面特征拦住，真正的风险是
  **识别不到却照样点**。据此把全仓 69 处 `_click_ratio` 分三类处置：
  **A 有真实代价**（买/领/开打/消耗资源，14 处）→ 一律禁盲点，能锚点推算就推算，定不出就失败取证；
  **B 返回/关闭/切页**（36 处）→ 允许，但点完必须有页面特征或场景恢复表接住；
  **C 点空白推进对话/结算**（18 处）→ 保留，目标本来就是"任意空白"，点哪儿都一样。
  本轮 A 类落地的四处：有猫兑换 `max_qty`（→ `max_unsupported`）、回声 boss 声量阶梯
  （删 `ECHO_BOSS_LADDER_FALLBACK`，未识别就返回未领取）、关卡页「快速战斗」入口
  （删 `IMAGING_QUICK_BATTLE_BTN`，未识别就不点并回面板）、俱乐部商店「最大」（唯一保留：
  它在已确认的弹窗内，且点前后比对「合计」验证是否生效，没生效就 WARNING 记「按 1 件买」）。
- 回归：`tests/suite_baijing_column_entry_20261202.py`（11-26 位移帧 / 锚点推算 / 列外撞词 /
  无锚点不乱点 / 两轮自愈 / 取证带列快照 / 静态防退化：绝对坐标常量已删 / A 类盲点撤除）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 切标签复核 = 滚动整份清单找行（2026-12-02 纠正 11-29 XM #542 误诊）

- **11-29 原结论（已推翻）**：当时把「点击 Unity 后 3 轮 OCR 0 行」判成**点击被
  吞、界面仍停在 Flash 页**。12-02 复核取证：11-29~12-02 四张失败帧的清单都是
  Unity 内容（精灵王试炼/H5训练营/忍法研习社…，与 11-07 手动点 Unity 后完全
  一致），点击（pyautogui 物理点击）在 2.6.5/2.6.8 都有效。
- **真实原因**：Unity 页签的任务行分两段——**日常行在上、`限时活动` 行在清单
  底部**，初始视口只有日常行（11-07 交互记录：滚到底约 20+ 格）。旧复核要求
  「点击后立即 OCR 到任务行」→ 永远判未切换，4 天全失败；11-26~28 更早的形态
  则是 1 轮 0 行直接报「清单已同步（0 行）」假成功，同一根因。
- **新口径**：点标签 → 滚回清单顶部 → 逐格向下滚动扫描，**滚动中发现
  `row_prefix` 行才算切换成功**（复核与勾选扫描合并成一条链路）。零个任务行
  不再中途早退（日常行区段本来就没有限时活动行）；整份清单滚到底仍无任务行才
  重点标签重试，重试耗尽判失败并落 OCR 样例。「到底」判定用**列表区文本签名
  连续两轮滚动不变**——取样带 `x∈[0.18,0.45]`、`y∈[0.09,0.88]`（窗口比例），
  日志面板/状态栏/顶部标签每秒都在变，不能参与判定。
- **其它保留**：`SetForegroundWindow` 失败只告警不阻断；`pre_click_wait_sec`
  （XM 配 12s）可中断就绪等待；`tab_click_attempts` / `tab_settle_secs` 可配。
- 回归：`tests/suite_cj_script_update_20261107.py` [6][7]（滚动复核全链 / 到底
  确认 / 重试耗尽 / 失败不写基线 / 两份配置 pre_click_wait_sec=12 / 静态防退化）
  + `suite_script_checklist_tab_20261108.py`（标签定位归一化 / 取样带过滤 /
  滚动复核成功与重试 / 用户停止）。取样带已用 11-07 真实窗口帧验证：顶部帧取到
  22 行日常行、底部帧 28 行且含限时活动行，日志时间戳全部排除。

## 清单勾选 = 像素级定位复选框，不猜固定偏移（2026-12-03 XM 假失败定案）

- **新口径**：`_locate_checkbox` 在行文本附近做像素定位——已勾 = 蓝色实心
  方块（列/行分组 + 近方形 + 填充率 ≥0.55 + 贴行中心）；未勾 = 深灰描边
  空心方框（顶/底描边列对齐 + 左右竖边 ±2px 取最强列 + 内部近空）。点击就
  点检测到的方块中心；点击后复核允许 ≤3 次截屏重试吸收重绘延迟。定位不到的
  行先暂缓（可能被视口底裁切，滚进完整视口再验），**扫到列表底部仍定位不出
  就整步失败，绝不盲点行体**（文字区点击只选中行，不改变勾选）。
- 验证：两帧真实失败截图（12-02 / 12-03）全表回放——所有清单行定位中心
  全部落在复选框列（x=195/196），立绘蓝色碎片（12-02 帧 x≈166）被行中心
  约束排除；合成图回归覆盖蓝框/空心框/立绘碎片三种形态。
- 回归：`suite_script_checklist_tab_20261108.py` [10]~[13] +
  `suite_cj_script_update_20261107.py` [6][7]（`_checkbox_checked` 取色
  接口已删，全部改走 `_locate_checkbox`）。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 登录失败先重点「登录」再扫清单，不滚四轮空表（2026-12-31 XM #1126；2027-01-02 #1144 补连接失败）

- **事故形状**：12-31 07:39 XM 2.7.2 首跑，步骤5 点完「登录」后脚本右下日志面板
  07:39:41 打「[Flash]服务器连接失败」「游戏服务器登录失败！」；2027-01-02 08:09 XM 2.7.3
  #1144 则**只打**「[08:09:58]:[Flash]服务器连接失败」（OCR 识成 `F1ash`）而无
  「游戏服务器登录失败！」一行。旧步骤5 的确认模板 `XM开始.png` 在未登录时也会以
  0.956 命中灰色「开始」按钮，步骤6 又只匹配「服务器登录失败」，导致漏重试点 Unity
  滚 4 轮空表判死（#1126/#1127/#1144）。
- **步骤5 收紧口径（2027-01-02）**：步骤5「登录」改 `confirm_type: "disappear"` +
  `confirm_templates: ["assets/templates\\XM退出.png"]`（`max_attempts: 5`）。未登录态
  `XM登录.png` 保持 0.997、`XM退出.png` ≤0.7311（<0.80），登录后「登录」替换为「退出」
  （`XM登录.png` ≤0.7319、`XM退出.png` 1.000），只有登录按钮消失且退出按钮出现才放行，
  失败或超时直接走 `retry_step` 原地重点登录。
- **步骤6 兜底口径**：`sync_checklist` 在 `pre_click_wait_sec` 之后、以及某轮滚完整表仍无
  「限时活动」行时，先 OCR 找登录失败标记（`login_fail_texts` / `DEFAULT_LOGIN_FAIL_TEXTS`，
  含「服务器登录失败」「服务器连接失败」，`_norm_text` 去空白子串）；命中就 OCR 定位
  「登录」按钮（整词相等优先、取最靠上；**含「失败」的日志行一律不算按钮**、包含匹配
  只认比按钮文字多 ≤2 字的短标签）→ `_pyautogui_click_guarded` 前台防护点击 → 可中断等待
  `login_retry_wait_sec`（XM 20s）→ 复查；最多 `login_retry_attempts` 次（XM 5 次）。
- **出口**：失败标记消失才继续滚清单找行（清单是否齐全仍由滚表复核说了算）；
  重试用尽 → 「游戏服务器登录失败（已重试点击「登录」N 次仍未登录成功）——未点击
  开始」；有失败文字但找不到按钮 → 「未找到「登录」按钮（OCR 无匹配）」；
  用户停止照旧返回「用户停止」。**未配 `login_retry_attempts` 的流程零变化**
  （不产生任何额外 OCR 扫描，CJ 等不受影响）。
- 回归：`tests/suite_xm_login_retry_20261231.py`（登录/仅连接失败重试后同步成功 / 重试用尽 /
  未配置零变化 / 无失败文字不点 / 无按钮不盲点 / 等待期停止 / 定位口径 /
  双份配置锁 / 静态接线 / 步骤5 disappear 行为与 schema）+ `suite_script_checklist_tab_20261108.py`。
- **未实机复跑**：需重启 GUI 生效；下次 XM 首跑若遇连接或登录失败，应直接在步骤5 重点重试，
  若进入步骤6 亦会在日志见「检测到登录失败「…」，点击「登录」@ … 重试（第 k/5 次）」。

## OCR 结构化匹配：不要靠堆排除词 (2026-10-31)

- **匹配质量分层**（`runtime/ocr_click_tester.py` 的 `_rank_ocr_candidates`）：精确 > 前缀 > 子串 > OCR 漏字反向；同等级再按锚点距离、置信度、目标顺序排。`ocr_find_any_text` 默认仍是 `legacy`（旧行为，避免影响未迁移流程），步骤/流程配 `ocr_match_mode: "smart"` 才启用排序；`exact` / `prefix` / `substring` 是更严格的子集。
- **锚点与几何**：步骤字段 `ocr_anchor`（字符串 / 列表 / `{"texts": [...], "required": bool}`）+ `ocr_near`（`direction: below|above|near`、`max_distance`、`max_dx`、`min_dy`）。先找锚点，再只接受满足方向/距离的候选；锚点找不到时默认回退全量，`required=true` 则直接判未匹配。`ocr_near` 没有 `ocr_anchor` 会被忽略并只告警一次。MiniMax 用「连续签到」锚点 + `direction=below, max_distance=500`，按钮在文案下方，宣传语与锚点同点被方向过滤。
- **歧义**：同等级、同分数附近且相距 >40px 的多个候选会打 `⚠️ 候选歧义` 告警并保存标注图；默认仍按分数选，`ocr_ambiguous: "fail"` 可改成宁可不点。**禁止**用"多候选就随机/瞎点"兜底。
- **候选标注图**：`ocr_debug_snapshot: true`（步骤级）或 `GAMEAUTO_OCR_DEBUG=1`（全局）时，把当帧所有 OCR 框、状态（chosen/anchor/excluded/near_rejected/...）、tier、距离、分数画到 `data/artifacts/ocr_debug/ocr_match_<tag>_<时间>.jpg`；同一 tag 5 秒内最多一张，歧义时强制保存。未命中也会存图，先看图再改配置。
- **`_ocr_scan` 数据缝**：单次 OCR 返回 `(结果, 实际截图, 区域)`，`box` 是截图局部坐标、`center` 已换算屏幕绝对坐标；`ocr_window_content` 仍是只返回结果的薄包装，旧调用方不受影响。测试要 mock 扫描时 patch **`_ocr_scan`**，只 patch `ocr_window_content` 拦不住 `ocr_find_any_text`。
- **已迁移**：`flow_configs(.example).json` 的 MINIMAX / WORKBUDDY 流程级 `ocr_match_mode: "smart"`；MiniMax 步骤4 锚点几何 + 标注图，WorkBuddy 步骤2/6/7（导航与「今日已领取」验证）开标注图。其他流程保持 legacy，验证稳定后再逐步迁移。
- **范围限制**：anchor/near 只作用于步骤的首次匹配（click_template / wait_template）；`confirm_type=disappear/text_change` 仍走旧的全量确认逻辑，目前迁移的两个流程都用 `confirm_type=none`，不冲突。
- 回归：`tests/suite_ocr_structured_match_20261031.py`（legacy 撞词复现 / smart 前缀优先 / 锚点方向距离 / required / exact/prefix/substring/reverse / 排除词 / 歧义与 fail / 标注图与节流 / runner 透传 / 两份配置迁移）；旧 `tests/suite_minimax_ocr_exclude_20261031.py` 已改为 patch `_ocr_scan`。
> 本节的事故现场、根因与逐条复盘已移到 [06-robustness 事故复盘](../../notes/incidents/06-robustness.md)，此处只保留判据与接线。

## 模板/资源路径必须锚到 BASE_DIR，不许依赖进程 CWD（2026-12-15 实锤）

现象：报错说 `assets/templates/逆水寒-游历-任务标记-蓝.png` 不存在，可图明明在仓库里。

本质：代码拿配置里的**相对串**直接 `os.path.exists()`，解析基准是**进程 CWD**；
当时 `scripts/launchers/start_gui_admin.bat` 是 `PACKAGE_DIR=仓库根` → `PROJECT_DIR=仓库
上一级` → `cd /d "%PROJECT_DIR%"`，于是相对路径全部指到仓库外面，图被判不存在
（启动器 CWD 已于 2026-12-22 修正为仓库根并加 dry-run 回归；模板仍必须锚定 `BASE_DIR`，
不依赖启动器 CWD 永远正确）。

为什么只有游历炸：`_normalize_flow_paths` 有字段白名单，`template` /
`exit_marker_template` 等都被加载期锚成绝对路径，漏登记的字段才会露出来。这一次漏的是
`marker_template(s)`（还在 `step.youli` 子步骤里，顶层扫不到），代价是模板通道从上线起
一次没成功过、日志里 9 次「模板文件不存在」全是误报。

口径：

1. **新模板字段落地时三处一起改**：`foreground_flow_runner._STEP_TEMPLATE_KEYS`
   （真正锚定）、`flow_config_schema.TEMPLATE_KEYS`（校验器报"图不在"）、失败文案里别
   把相对串当证据。两处都有注释提醒，别再只改一处。
2. **嵌套子步骤（`step.youli` 这类）要调用方自己过一遍** `_anchor_step_templates`：
   `_normalize_flow_paths` 只走顶层 `steps[]`，不会递归。
3. **模块级兜底常量也不许写相对路径**：`DEFAULT_MARKER_TEMPLATES` 改用 `TEMPLATES_DIR`。
   "配置没写就退回默认"的默认值同样要能扛住 CWD 漂移。
4. **判"文件在不在"要能证明与 CWD 无关**：回归里必须把 CWD 切到一个不含 `assets/` 的
   目录再断言命中（`tests/suite_nshm_marker_cwd_20261215.py`）。只在仓库根跑，测试永远绿。

同族待收口（B 方案，本轮未动）：`foreground_flow_runner._locate_template_in_window`
与 `flow_vision._get_cached_template` 里的 `os.path.exists` 仍是裸相对判定；
`zzz_scene.py:67-68` 两个相对常量直接进该函数，现在靠 OCR 兜底静默降级，不会报错但会
悄悄丢掉模板通道。

## 模板匹配参数缺省必须归一化，别把 TypeError 吞成「未命中」（2026-12-17 游历实锤）

现象：逆水寒游历日志稳定出现「彩色模板未命中」/「彩色模板匹配异常」，随后因
`marker_point_fracs` 为空走到「没有可试的候选点」硬失败；但两张蓝档模板根本没上过场。

链路：`nshm_daily._do_youli → run_youli_daily(scales=None, confidences=None) →
_locate_marker → _locate_template_in_window(..., use_color=True)`。整屏分支在
`for scale in scales` 抛 `TypeError`，被外层 `except Exception` 吞成「未命中」；局部兜底
分支同样抛 `TypeError`，被 `_locate_marker` 包成「彩色模板匹配异常」；另外
`_match_template_cv2_once` 里 `min(confidences)` 在 `confidences=None` 时也会静默返回
`None`。

口径：
1. `nshm_youli.resolve_match_params` 按「显式入参 > `flow_configs` 的
   `match_scales`/`match_confidences` > 模块默认（1.0/1.25/0.8、0.9/0.85/0.8）」解析；
   `nshm_daily_youli._do_youli`（`nshm_daily` 重导出）、`run_youli_daily`、`run_youli_visit`、`run_youli_task` 入口
   都调它（直接走模块、不经 `run_flow` 时没人替你读流程级匹配参数）。
2. `_locate_marker` 再做一道纯默认兜底，保证交给 runner 的永远是非空数值列表。
3. `flow_vision._normalize_match_scales` / `_normalize_match_confidences` 在
   `_locate_template_on_screen`、`_locate_template_in_window`、`_match_template_cv2_once`
   统一兜住 None/空/非法值；整屏分支的宽 `except` 至少 `debug` 留痕。
4. 新增模板通道入口同样要先归一化参数，不许直接迭代可能为 None 的 scales/confidences。

回归：`tests/suite_nshm_youli_marker_params_20261217.py`（resolve 优先级 / `_locate_marker`
喂有效参数 / runner 两条路径接受 None / 彩色匹配缺省阈值 / `_do_youli` 透传 / 直接调
`run_youli_daily` 解析），已登记 `tests/ci_suites.txt`。

> AI生成
