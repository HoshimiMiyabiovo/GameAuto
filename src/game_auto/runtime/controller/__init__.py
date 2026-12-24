"""`AutomationController` 拆分后的子模块包。

- `logging_queue`：异步日志队列与哨兵守护；
- `process_probe`：进程/窗口探测与前置激活；
- `cleanup`：残留清理、进程树强杀、关闭收尾与启动器扫尾；
- `launch`：有界启动器拉起、常规/special 启动与前置流程；
- `module_mode`：ok-ww / ok-hna / ok-sp headless runner 会话；
- `monitor`：游戏运行期监控、AP 守卫挂载与退出报告；
- `evidence`：监控/启动/流程异常失败取证；
- `post_launch_hooks`：启动后接管钩子注册表（按阶段与名字分发）。

外部统一继续从 `game_auto.runtime.automation_controller` 导入
`AutomationController` 与公开常量/函数。
"""
