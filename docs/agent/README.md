# Game Auto 本地 Agent 控制面

> 给本机 AI（Claude Code / Codex / DeepSeek Harness / 任何 MCP 客户端或能执行命令的 agent）
> 用的受控入口：观察运行状态、启停批次、暂停/跳过、截图/OCR、在租约下点击/按键。
> 默认关闭；网关只监听 `127.0.0.1`，每个请求都要一次性 Bearer token。

## 1. 组成

| 模块（`src/game_auto/agent/`） | 职责 |
|---|---|
| `protocol.py` | 默认配置（`DEFAULT_AGENT_CONFIG`）、权限范围、`AgentError` 错误码→HTTP 状态 |
| `runtime_info.py` | 运行时发现文件（pid/port/token，默认 `%LOCALAPPDATA%/game_auto/agent-runtime.json`，可用 `GAMEAUTO_AGENT_RUNTIME_FILE` 覆盖） |
| `events.py` | 内存有界事件环（游标 = 单调事件 id）+ 长轮询 |
| `host.py` | `GuiAgentHost`：落到 UiBridge / 控制器 / `ui.webui.state` / `WorkflowDB` / `desktop` |
| `desktop.py` | 窗口级原语：目标窗口解析、WGC/区域截图、onnxocr OCR、守卫点击、扫描码按键 |
| `gateway.py` | FastAPI 回环网关：鉴权、回环 Host/Origin 校验、权限分档、审计 JSONL、路由 |
| `client.py` | 发现文件 + HTTP 客户端（CLI 与 MCP 共用） |
| `cli.py` | `python -m game_auto.agent.cli <子命令>` |
| `mcp_server.py` + `tools.json` | MCP stdio 服务器（按行 JSON-RPC 2.0；工具 schema 在 tools.json） |
| `server.py` | GUI 启动/停止网关、写/删发现文件、端口被占 fail-closed |

接线的既有文件：`app/gui.py`（延迟 6s 启动/退出清理）、`ui/bridge.py`（处理
`agent_run_requested` / `agent_stop_requested` 两个 uiEvent，主线程调既有 slot）、
`ui/bridge_views/automation.py`（暂停中止时按代际号跳过本批邮件/关机收尾；WebUI 队列透传
原始 `script_choice`）、`services/automation_batch.py`（`QueueItem.script_choice`）、
`runtime/automation_controller.py` + `runtime/task_batch_runner.py`（`skip_current_task` 标志
与当前任务 skipped 收口）、`settings/manager.py`（默认 `agent` 配置段）。

## 2. 启用与配置

`app_config.json` 增加（或修改）`agent` 段，默认值：

```json
"agent": {
  "enabled": false,
  "port": 60172,
  "allow_control": true,
  "allow_input": false,
  "input_lease_ttl_sec": 120
}
```

- 改完 `enabled: true` 后**重启 GUI** 生效（运行时代码改动同样需要重启）。
- `allow_control=false` 时只保留只读查询，`run/stop/pause/resume/skip` 返回 403。
- `allow_input=false` 时输入租约与点击/按键返回 403；截图/OCR 属只读，不受它限制。
- 端口被占用时网关拒绝启动（fail-closed，只记 warning），不会抢端口。
- 网关只绑 `127.0.0.1`；还会校验来源地址/Host 头是回环、拒绝带 `Origin` 的浏览器请求。
- token 每次启动随机生成，只写入发现文件，不写日志、不接受 URL 查询参数传递；
  发现文件由提权 GUI 进程落盘并归当前登录用户可读，退出时删除；客户端发现 pid 已退出会清掉过期文件并报错。
- 审计日志：`data/logs/agent_audit.jsonl`（JSONL：method/path/query 摘要/status/耗时/来源，不含 token 与请求体）。

## 3. 给本地 AI 用

### 3.1 配成 MCP 工具

MCP 客户端（Claude Code / Codex / DSH 等）的 stdio 配置示例（路径换成仓库实际位置）：

```json
{
  "mcpServers": {
    "game-auto": {
      "command": "<仓库目录>\\.venv\\Scripts\\python.exe",
      "args": ["-m", "game_auto.agent.mcp_server"],
      "env": {"PYTHONPATH": "<仓库目录>\\src"}
    }
  }
}
```

stdio 客户端通常不继承仓库启动脚本的 `PYTHONPATH`，所以 `env.PYTHONPATH` 必须显式带上。
外层客户端未运行 GUI 时 `initialize` / `tools/list` 仍可正常应答，`tools/call` 返回
`isError: true` 的明确中文原因，不会拖垮会话。

暴露的工具（17 个，参数 schema 见 `tools.json`）：

| 工具 | 作用 |
|---|---|
| `gameauto_status` | 运行状态、队列、当前任务、暂停/待恢复项、输入租约、最近报告 |
| `gameauto_tasks` | 任务列表（app_key/显示名/启用/默认脚本选择） |
| `gameauto_logs` | 最近/增量日志（cursor 分页、子串过滤） |
| `gameauto_failures` | 最近失败记录与汇总（`flow_failures` 表） |
| `gameauto_events` | 查询或长轮询事件（`task_started` / `task_finished` / `batch_finished` / `attention` 等） |
| `gameauto_run` | 启动一条龙批次（同 GUI 点开始；运行中排队；不发邮件/不关机） |
| `gameauto_stop` | 停止当前批次（同 GUI 点停止，暂停自动补跑） |
| `gameauto_pause` / `gameauto_resume` / `gameauto_skip` | 暂停 / 恢复 / 跳过当前任务 |
| `gameauto_screenshot` / `gameauto_ocr` | 目标游戏窗口截图（返回图片）/ OCR 文本块（屏幕坐标） |
| `gameauto_acquire_input_lease` / `gameauto_release_input_lease` | 申请/释放输入租约 |
| `gameauto_click` / `gameauto_click_text` / `gameauto_press_key` | 坐标点击 / 按文字 OCR 点击 / 扫描码按键 |

### 3.2 命令行（不接 MCP 也能用）

```powershell
$env:PYTHONPATH = "<仓库目录>\\src"
.venv\\Scripts\\python.exe -m game_auto.agent.cli status
```

常用命令（都支持 `--json` 输出原始响应信封）：

```text
status                              查看状态/队列/暂停/租约/最近报告
tasks                               列出任务与启用状态
logs [--limit N] [--cursor C] [--q 文本] [--follow]
failures [--days 7] [--limit 20] [--flow KEY]
events [--since ID] [--timeout 秒] [--kind 事件类型]
run [--app APP[:SCRIPT_CHOICE] ...] [--force]     # 不传 --app 则跑已启用的任务
stop | pause | resume | skip
wait [--until batch_finished|task_finished|attention] [--timeout 120]
shot [--hwnd N] [-o out.png]
ocr [--hwnd N] [--min-confidence 0.5]
lease [--ttl 秒] | release --lease ID
click X Y --lease ID [--hwnd N] [--clicks 1]
click-text "确认" --lease ID [--hwnd N] [--min-confidence 0.6]
key esc --lease ID [--hwnd N]
```

CLI 自动读取运行时发现文件（自动找 GUI 的端口与 token），不需要手传地址或 token。

## 4. HTTP 接口（`/v1`，JSON 信封）

成功 `{"ok": true, ...}`；失败 `{"ok": false, "error": "错误码", "message": "中文说明"}`，
配套 HTTP 状态：400 bad_request / 401 unauthorized / 403 forbidden|input_disabled|input_locked /
404 not_found|text_not_found / 409 conflict|not_running|automation_running|input_blocked|no_game_window / 503 unavailable / 500 internal。

| 方法+路径 | 说明 |
|---|---|
| `GET /v1/health` | 版本、pid、权限范围 |
| `GET /v1/status` | 运行状态快照（含 `paused`/`pause_pending`/`paused_targets`/`input_lease`/`events_cursor`） |
| `GET /v1/tasks` | `{"tasks": [...]}` |
| `GET /v1/logs?cursor=&limit=&q=` | 日志环最近/增量 |
| `GET /v1/failures?days=&limit=&flow=` | 失败记录 |
| `GET /v1/events?since=&limit=&timeout=&kinds=` | 事件查询/长轮询（`timeout` 上限 30s；`since` 省略=拿当前游标不返历史） |
| `POST /v1/run` | `{"apps": [{"app_key":..., "script_choice":...}], "force_rerun": false}`；`apps` 省略=已启用任务 |
| `POST /v1/stop` / `POST /v1/pause` / `POST /v1/resume` / `POST /v1/skip` | 批次控制 |
| `GET /v1/screenshot?hwnd=` | 返回 `{hwnd,width,height,region,format:"png",image_base64}` |
| `GET /v1/ocr?hwnd=&min_confidence=` | 返回 `{hwnd,count,items:[{text,confidence,center,box,source}]}`（center 为屏幕绝对坐标） |
| `POST /v1/input/lease` | `{"ttl_sec": 可选}` → `{lease_id, expires_at, ttl_sec}` |
| `POST /v1/input/release` | `{"lease_id": ...}` |
| `POST /v1/input/click` | `{x,y,lease_id,hwnd?,clicks?}`（屏幕绝对坐标，必须在目标窗口矩形内） |
| `POST /v1/input/click_text` | `{text,lease_id,hwnd?,min_confidence?,clicks?}` |
| `POST /v1/input/key` | `{key,lease_id,hwnd?}`（esc/enter/tab/space/backspace/shift/ctrl/alt/f1..f12/字母数字等） |

事件 kind：`batch_started` / `task_started` / `task_finished` / `batch_finished` /
`attention`（`task_failed`）/ `run_requested` / `stop_requested` / `pause_requested` /
`resumed` / `paused` / `skip_requested` / `input_lease_acquired` / `input_lease_released` /
`input_click` / `input_key`。事件环内存上限 500 条；跨进程重启不保留。

## 5. 暂停 / 跳过语义（重要）

- **pause = 安全点中止 + 队列快照，不是把流程冻结在原地**：记录当前批次里未完成项
  （未 `completed/skipped`，带原始 `script_choice`），随后走用户停止同一条链路
  （`stop_current_task` → 各流程在既有停止安全点收尾、杀进程树）。
  因此：所有任务类型（常规脚本/ok 系/独立流程/月商店）都能在数秒内停住；
  代价是被中断的那个任务 `resume` 时从头重跑（之前已完成的任务靠队列状态过滤不重跑）。
- 暂停中止的批次**不会发日报、不会自动关机**：`host.pause` 把 `bridge._post_run_suppressed_generation`
  记为当前批次代际号，`_run_automation_backend` 收尾时匹配该代际号就跳过 `PostRunCoordinator.begin`；
  新批次代际号不同，不受旧暂停标记影响（暂停 wool 等其他后台流程也不会误伤下一批）。
- `resume` 通过 `agent_run_requested` 复用 `startAutomation` 语义；若旧批次还在收尾，
  会进入「运行中排队」并在 `finished` 后自动启动。
- `skip` 只给控制器置 `skip_current_task`（与看门狗止损同层、不写 `stop_current_task`）；
  当前任务被 `_task_abort_requested` 中止到安全点后，批次层记 `state=skipped`、
  不跑失败取证与事后判定、不重试、继续执行后面的任务。任务间隙（还没进入执行阶段）
  的 skip 请求会在进入新任务时清掉，不会误伤下个任务。
- 输入动作要求：`allow_input=true` + 持有未过期的 `lease_id` + 自动化当前未在运行
  （即先 `pause` 并轮询 `status.running=false`）。用户停止 / FailSafe / 看门狗优先级永远高于 Agent。

典型干预流程：

```text
pause                → 等 status.running=false 且 paused=true
shot / ocr           → 看画面；需要时拿到 OCR 文字中心坐标
lease                → 拿 lease_id
click-text "确认" ... → 或 click x y / key esc
resume               → 从被中止的任务继续；或 release + run 重新点选任务
```

## 6. 安全与边界

- 外部 AI 不需要管理员权限：游戏窗口是提权进程，普通权限进程的合成输入会被 UIPI 静默丢弃，
  所以点击/按键/截图/OCR 全部在已提权的 Game Auto GUI 进程里代执行。
- 目标窗口解析：不传 `hwnd` 时只在游戏库登记的进程里找（优先前台游戏窗口，否则面积最大的可见
  游戏窗口）；显式 `hwnd` 要求窗口存在且可见；最小化/关闭直接报错，`ocr_window` 绝不回退全屏。
- 点击走 `_click_window_local`（置顶/前台化 + `_foreground_click_block_reason` 复核前台归属与
  点击点归属），按键前用同一条前台校验复核；均不走 pyautogui/PostMessage 旁路。
- 不暴露任意 shell / Python eval；不读取凭据；日志脱敏沿用既有约定；截图/OCR 文本视为不可信数据。
- 运行时发现文件在 `%LOCALAPPDATA%/game_auto/`（用户作用域），不写仓库 `data/`；
  提权进程写文件后由 `services.file_ownership.ensure_owner_full_control` 归还属主，普通权限 CLI 可读。
- 网关宿主目前是 GUI 进程；独立 WebUI/CLI 无头运行时不提供 Agent 网关（`stop` 对 WebUI
  发起的批次同样生效，因为都在同一个 GUI 进程内）。
- 本阶段没有开放流程配置/开关写入接口（改流程仍走仓库文件/既有 GUI 设置），也没有失败自动
  唤醒外部 Agent 的 webhook；需要外部 Agent 自己用 `wait` / `events` 长轮询。

## 7. 回归

- `tests/suite_agent_gateway_20261221.py` 已登记 `tests/ci_suites.txt`：
  协议/事件环/发现文件/网关鉴权与审计/GuiAgentHost 暂停恢复与租约/desktop 原语打桩/
  task_batch_runner skip 行为/接线锚点/CLI 与 MCP 子进程端到端。

改动运行时文件（`agent/*` 或接线文件）后需重启 GUI 才生效。
