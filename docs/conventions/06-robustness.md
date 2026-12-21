# 稳定性、OCR、长等待与失败诊断

> 由 AGENTS.md 拆分；改动相关代码前先读本篇。

> 索引页：本篇已按主题拆到 `06-robustness/`（原文搬移，未改语义），改动相关代码前按主题查对应分篇。

## 目录

| 主题 | 文件 | 覆盖内容 |
|---|---|---|
| 启动、看门狗与长等待 | [stability.md](06-robustness/stability.md) | 三层防护、看门狗止损、启动超时打断、断线恢复、卡死避坑、长等待可中断、本机代理判别 |
| OCR、模板匹配与资源路径 | [ocr-and-templates.md](06-robustness/ocr-and-templates.md) | OCR 铁律/引擎/拆字/命中即存在/复核/勾选/结构化匹配、模板路径与参数归一化 |
| 窗口、遮挡、输入与进程清理 | [window-and-input.md](06-robustness/window-and-input.md) | 置顶小窗劫持、托盘辅助壳窗、模态弹窗、overlay_guard、极短按住、UIPI、提权、按 PID 清理 |
| 日志、心跳与任务护栏 | [logging-and-guards.md](06-robustness/logging-and-guards.md) | ok 系日志监控与三条口径、任务心跳、ok-ww runner 护栏、日志队列自愈、stop_check |
| 失败诊断与收尾 | [failure-diagnosis.md](06-robustness/failure-diagnosis.md) | 失败诊断记录、pyautogui fail-safe、finally 兜底、日报卡死兜底、dispatch 落 flow_failures、确认失败取证、未找到窗口/异常退出取证 |

> AI生成
