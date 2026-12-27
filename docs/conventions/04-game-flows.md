# 各游戏进入/日常/月度流程与踩坑

> 由 AGENTS.md 拆分；改动相关代码前先读本篇。

> 索引页：各游戏细节已按游戏拆到 `04-game-flows/`（原文搬移，未改语义），改动相关代码前按游戏查对应分篇。

## 目录

| 游戏 / 主题 | 文件 | 内容 |
|---|---|---|
| 绝区零（ZZZ） | [zzz.md](04-game-flows/zzz.md) | 双链路、商城入口、月卡弹窗、按键 |
| 跨游戏月商店清单 | [monthly-shops.md](04-game-flows/monthly-shops.md) | 信号残响 / 余烬兑换 / 星尘兑换 / 异环猎人交易所（随版本） |
| 鸣潮（Wuthering Waves） | [wuwa.md](04-game-flows/wuwa.md) | 启动器更新、启动链、海市兑换 |
| 无限暖暖（Nikki） | [nikki.md](04-game-flows/nikki.md) | 进入主界面、奇想日历、晶石/共鸣商店 |
| 崩坏：星穹铁道 | [hsr.md](04-game-flows/hsr.md) | 进入主界面（复刻三月七，默认不启用） |
| 原神 | [genshin.md](04-game-flows/genshin.md) | 进入主界面（复刻 BetterGI）、更新日协议弹窗 |
| 白荆回廊 | [baijing.md](04-game-flows/baijing.md) | 日常视觉流程、启动器定位、任务列表防护、拟合回归 |
| 异环（NTE） | [yihuan.md](04-game-flows/yihuan.md) | 标题页进入、恶名狩猎、月商店/周店口径 |
| 抽卡记录采集与「歪/中」判定 | [gacha.md](04-game-flows/gacha.md) | 蓝原三数据源 + 跨游戏判定口径 |
| 终末地 | [endfield.md](04-game-flows/endfield.md) | 战争回响三档周门控、物资调度全买（清空溢出调度券前窗口） |
| 蓝色星原：旅谣 | [azur.md](04-game-flows/azur.md) | 启动链与日常流程 |
| 星布谷地（Petit Planet） | [petit-planet.md](04-game-flows/petit-planet.md) | 启动链与日常流程 |
| 因缘精灵（Nexus Anima） | [nexus-anima.md](04-game-flows/nexus-anima.md) | ok-hna module_mode 全链路、两层启动器（HYP.exe）、日报明细、管理员/前台约束 |
| 逆水寒手游 | [nshm.md](04-game-flows/nshm.md) | 启动链、日常与回赞流程 |
| 白银之城（Silver Palace） | [silver-palace.md](04-game-flows/silver-palace.md) | 启动链与日常流程 |

## 统一入口：所有流程必须从主世界/主界面开始（2026-11-04 定规）

定案口径：「所有流程必须在主世界开始，这样才会统一。哪有在其他页面开始的？」

参照白荆的实现（`baijing_flow.run_baijing_ingame_flow`）：**目标态优先**——
主界面模板连续命中才算进入成功；弹窗点「点击屏幕继续/关闭异常」；未知态
连续 ESC（最多 10 次）；确认到主界面后才开始日常/月度。任何流程都不能假设
自己从启动器、登录页或某个子页面开始。

**ESC 不是万能的（2026-12-04 #651）**：ESC 只对「游戏内可返回的子页/弹窗」有效，
标题页、启动器、模态框一律不吃 ESC。恢复链必须先有「点击入口」的分支（标题页
「开始旅程」、启动器「启动游戏」等），ESC 只能是最后兜底；并且兜底要有熔断——
连续 N 次 ESC 且画面哈希基本没变 = 停在同一页，立刻失败取证，不许把整个
`timeout_sec` 空耗掉。反面教材：蓝色星原 #651 在标题页按了 900s ESC。

各游戏现状：

### 各游戏起始态现状（一句话）

- 白荆：任意态 ESC 恢复到主界面（模板连续 5 帧）后才继续。
- 原神 / 崩铁：`enter_main_interface` 第一步先查主界面模板（派蒙 / 主界面图标），
  已在主界面连续 2 帧命中即快速通过，否则才点登录页。
- 暖暖：`nikki_calendar._run_flow_inner` 先 `_has_main`，确认不了就关游戏交给 whimbox。
- 绝区零：ZZZ_MONTHLY 原来直接从「点击进入游戏」开始 → 已在主世界会空点失败。
  现在流程配置 `start_from_main`（`绝区零-主界面-电台.png`）命中直接跳到第 3 步兑换。
- 异环：NTE_MONTHLY 原来固定走启动器 1-6 步 → 游戏已在运行会死等「开始游戏」。
  现在配置 `skip_steps_if_process`（`HTGame.exe` 在跑就跳过 1-4 步），
  「进入游戏」步骤改 `optional_if_missing`（已在游戏里没有该按钮就跳过）。

通用机制在 `foreground_flow_runner._resolve_start_guard`：
- 流程级 `start_from_main: {template, skip_to_step}`：主界面模板命中 → 从第 N 步开始。
- 流程级 `skip_steps_if_process: {process_name, steps}`：进程已在运行 → 跳过指定步骤。
新增游戏/流程时优先用这两个守卫，不要再写「假设从启动器开始」的步骤序列。

## 页面判定铁律（2026-11-04 定规，强制）

复盘质询实录：「有奇想日历就在奇想日历界面？考虑问题这么不周全？你不会用判定法测一下
其他页面，有相同文本不就误判了吗？」

1. **禁止「页面上出现某个词就判成该页」**。同名词（晶石兑换 / 本月限购 / 背包 /
   商城 / 奇想日历）会在多个页面出现，必须至少满足一条：
   - 专属特征 + 最少证据数（≥2 个专属标记）；
   - 标题 + 内容双证据（如「晶石兑换」AND「本月限购」）；
   - 标题 + 区域限定（如背包只认左上角标题区，避开 ESC 菜单里的「背包」按钮）；
   - 模板匹配优先（连续帧），OCR 只作兜底。
2. **每个判定函数必须在 `tests/suite_page_judgement_policy.py` 登记表写明证据**。
   新增 `_is_*page` / `*_visible` 函数不登记 → 该测试直接失败；裸单关键词判定
   会被 AST 扫描拦下（登记过的专属词例外）。
3. **每个游戏的实际截图必须进页面判定矩阵**（`tests/suite_<game>_page_matrix_*.py`），
   正/负样本逐张断言互斥。模板见 `tests/suite_nikki_page_matrix_20261104.py`
   （17 张图 × 10 个判定，含 flow_failures 的真实失败现场）。
4. **新增截图必须存档**到 `data/artifacts/ref_<game>_<page>_<YYYYMMDD>.png`
   （运行失败现场在 `data/artifacts/flow_failures/`），并加入矩阵。
5. 已抓到的真实误判案例（别再犯）：
   - 「晶石兑换」→ 兑换页/弹窗被误判成搭配赛页；
   - 「本月限购」→ 共鸣商店被误判成晶石兑换页；
   - 「奇想日历」→ 主世界顶部图标栏被误判成日历页；
   - 「背包」→ 崩铁 ESC 菜单被误判成背包已打开（已加左上角区域限定）。


This file mirrors important repository-level development notes inside the project so they are visible in the repo itself.

### 统一坐标口径（换分辨率 / 开 DSR 必读）

用户机器是 **1080p 桌面 + NVIDIA DSR / 游戏内 2160p 渲染**。桌面合成后的
**窗口 rect 仍是 1920x1080**，所以 UI 点击坐标按窗口走；内部渲染倍率不改变
窗口坐标系，无需为 DSR 单独适配。但窗口真的变成 4K（换显示器/改桌面分辨率）
时，任何 1080p 绝对像素都会点空。口径如下：

1. **正式代码/配置只写窗口比例**：`*_point_frac` / `*_region_frac` 经
   `zzz_monthly_shop._frac_point`（`_window_rect(hwnd)` 换算）、
   `monthly_exchange._region_frac`、`nikki_calendar._click_ratio` 落地；
   模板匹配走多尺度 `scales`，天然跟分辨率走。16:9 之外的比例按宽高独立缩放。
2. **OCR 返回的 `center` 已经是屏幕绝对坐标**（`_ocr_scan` docstring：box 是
   截图局部坐标，center 已换算成屏幕绝对坐标），**禁止再按窗口缩放**，否则二次
   换算点飞；`box` 的宽高可作相对偏移单位（随分辨率自适应）。
3. **相对偏移按文字框高/宽算，不写死像素**：`_pair_click_point` 的
   `-2.2 * box_h`、`_exchange_entry_point` 的 `-1.1 * box_h` 都是这个口径，
   box 取不到才退窗高比例（`PAIR_FALLBACK_POINT` / `EXCHANGE_ICON_DY_WINDOW_RATIO`）。
4. **一次性提权探针**（`data/artifacts/*_stage*.py）里的 1080p 基准数字统一走
   `game_auto.runtime.ui_coords.screen(win, x, y)` / `offset` / `min_confirm_y` 换算；
   `click()` / `click_at()` 吃屏幕坐标，`click_ref()` 吃 1080p 基准坐标，
   两者别混。底部确认按钮阈值 `y>700` 也改成 `min_confirm_y(win)`（700/1080）。
5. 回归：`tests/suite_ui_coords_scaling_20261106.py` 锁 1080p/720p/1440p/2160p、
   副屏偏移、非 16:9、配置换算与暖暖图标偏移。

### 每月任务的边界：一个刷新周期 = 一条独立流程（2026-11-06）

**别把两个每月刷新的商店串进一条 `run_flow`。** 绝区零原 `ZZZ_MONTHLY` 是
7 步单流程：步骤 3「信号残响」的 action 返回 False 时
`foreground_flow_runner` 直接 `return False`，步骤 4–7「后勤商店」连跑都跑不到；
整条又只有 `monthly_flow:ZZZ_MONTHLY` 一个标记，一个失败下月两条一起重来。
11-01～11-06 日志里「后勤商店采购 / 哨站后勤 / 协会物资」0 条即此因。

正确口径（对齐暖暖晶石兑换/共鸣商店各自的 `monthly_sequence:*`）：
- 每个独立刷新周期一个 `flow_key`，各自 `monthly_flow:<KEY>` 门控、各自成败。
- `ZZZ_MONTHLY` 只留信号残响 3 步；新增 `ZZZ_LOGISTICS_MONTHLY` 6 步
  （启动 → 主界面 → 功能菜单 → 后勤商店 → 商店页 → 采购）。
- **2026-11-15 补第三例**：邦布币商店（`ZZZ_BANGBOO_MONTHLY`，买满邦布券）也没有并进
  `ZZZ_MONTHLY`——除了上面这条理由，还有个更硬的死锁：商品**买满后整卡消失**（11-08 起
  「一件没买到就看不到 = 失败不写标记」），共流程时任一步失败后的下批重跑，先跑的那步会因
  商品已消失永久失败，后一步永远轮不到。两条独立流程共享同一刷新周期没有问题；共享的是
  **标记和失败传播**才有问题。
- 调度主映射 `_MONTHLY_FLOW_BY_APP` / `_MONTHLY_RUNNERS` 仍是「一个 app 一条主流程」，
  **其它三个游戏零影响**；附加流程走 `_EXTRA_MONTHLY_FLOWS` /
  `_EXTRA_MONTHLY_RUNNERS`，`_append_monthly_report` 无论主流程成功、失败还是
  本月已完成（旧版在这里 `return`）都会跑附加流程。
- 两条都显式 `close_process_on_finish: true`：各自启动/关闭，避免上一条失败把游戏
  停在商城页、下一条接手残留状态；`reused_window` 时仍不误杀用户已开的窗口。
  代价是月初多启动一次客户端。
- 回归：`tests/suite_zzz_monthly_split_20261106.py` 锁配置拆分、独立 meta key、
  主映射不变、以及「主流程失败/已完成时附加流程照样跑」。

## 附录：沙箱临时目录挂死坑

**同批修了 `tests/sandbox_temp.py` 的挂死坑（影响所有直跑套件）**：
本机 `TEMP` 目录对 python 令牌**写入 Errno 13**（目录 DACL 只读，PowerShell
能列不能写），而 `os.access(dir, W_OK)` 误报 True——shim 旧 `_probe_writable`
用的 `tempfile.mkstemp` 在 Windows 上遇 PermissionError 且 access 误报可写会
**换名重试 TMP_MAX（≈1 万）次**，install() 挂死 60s+。已改为一次性 `os.open`
直写（无重试循环）；`_sandbox_mkdtemp` 的 PermissionError 重试同样加 100 次
上限。gettempdir() 因此回退 cwd 的机器会由 shim 钉到仓库 `.temp`（gitignore）。

> AI生成
