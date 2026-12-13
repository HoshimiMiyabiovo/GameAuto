"""子会话（Windows Child Session）：让游戏与脚本在「本机的另一个独立桌面」里运行。

职责与数据流（复刻自 ok-script ``ok/child_session``，本机 ok-ww 副本一手移植，
2026-12-13；上游以 Qt 界面承载的部分（rdp_view）改写为无头 Win32 版 rdp_connector）：

    宿主（game_auto GUI/CLI，主桌面会话）
      └─ rdp_connector：mstscax ActiveX + ConnectToChildSession=True，
         用同一账户对 localhost 发起 RDP 回环登录 → 落入新建的子会话
      └─ launcher：向子会话投放 agent（WTSQueryUserToken/CreateProcessAsUserW，
         兜底一次性 SYSTEM 计划任务，避免子会话内弹 UAC）
      └─ client：与 agent 走 localhost TCP JSON 协议（frame/输入/窗口/launch）

    子会话内
      └─ agent.py → agent_server：常驻 agent（单实例互斥量、按会话清理自启
         应用、关 SystemApps 错误框），截屏走窗口 WGC，输入走 pynput
         （SendInput 只进子会话自己的输入队列，不碰用户真实键鼠）

游戏、抓帧、点击全部发生在子会话里，因此日常自动化不占用主桌面的鼠标与窗口。

模块关系：
    protocol      线协议 + 宿主/agent 共享的状态文件（同一 Windows 用户，共用 %LOCALAPPDATA%）
    win_api       WTS 会话助手（特性开关、会话枚举、判断是否在子会话内）
    credentials   子会话登录密码（Windows 凭据管理器，宿主进程加密存储）
    launcher      投递进程进指定会话（含 SYSTEM 一次性计划任务兜底）
    host          agent 配置同步、自启快捷方式、登录瞬间禁用 Run 自启项
    agent/agent_server/agent_input/agent_capture   子会话内的一侧
    client/rdp_connector/facade                     主桌面侧的门面与连接

不变量与坑：
- agent 只在子会话里常驻：``win_api.in_child_session()`` 判否立即退出
  （主桌面误启动不会留垃圾进程）。
- 宿主与 agent 的状态文件按 project_key（项目目录哈希）命名，两个会话共用
  同一个 %LOCALAPPDATA%，agent 写 agent.json、宿主写 config.json，互不覆盖。
- agent 必须与游戏提权一致（UIPI 会静默丢弃普通进程发给提权窗口的输入），
  launcher 默认带 --elevated 由链接令牌完成提权，不在子会话里弹 UAC。
"""

METHOD_NAME = 'ChildSession'
"""捕获方式/交互方式共用的名称（对齐上游 ok-script 的命名，预留运行档切换用）。"""
