"""Agent 本地控制面：让本机 AI（Claude Code / Codex / DSH / MCP 客户端）受控地观察与干预 Game Auto 运行。

数据流（从外向里）：
    CLI（agent.cli）/ MCP stdio（agent.mcp_server）
      → agent.client（读取运行时发现文件，带 Bearer token 调本地 HTTP）
      → agent.gateway（FastAPI，只绑 127.0.0.1；token/回环/权限/审计）
      → agent.host.GuiAgentHost（与 UiBridge/AutomationController/WebUI 运行态对接）
      → 既有入口：bridge 的 startAutomation/stopAutomation、ui.webui.state 日志与队列、
        WorkflowDB 失败记录、runtime 的窗口/OCR/点击/按键原语（agent.desktop）。

不变量与边界：
- 外部 AI 不直接碰键鼠/进程：游戏窗口是提权进程，UIPI 会静默丢弃普通权限输入，
  所有实际操作都由已提权的 Game Auto GUI 进程代执行并记审计。
- 默认关闭（app_config.json 的 agent.enabled=false）；网关只监听 127.0.0.1，
  每个请求都要 Bearer token（启动时随机生成，写运行时发现文件，不落日志）。
- 不做任意 shell / Python eval；控制类动作复用既有入口，不新开调度路径。
- 注意与 runtime/child_session/agent.py（子会话桌面的常驻代理进程）不是一回事，
  那个 agent 是 RDP 子会话基础设施，本包是给本地 AI 用的控制面。
"""
