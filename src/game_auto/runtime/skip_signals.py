"""任务「因外部更新而跳过」的统一语义常量（2026-12-07）。

为什么要单独一个模块：
「更新中」不是失败——脚本没做错任何事，只是客户端/游戏在下载新版本，
此刻任何点击都可能被更新浮层/启动器吞掉。这类结果必须记成 skipped
（不计失败、不触发重试、不留失败取证），否则日报会被季节性噪音刷红，
用户也会收到「明明不是我的问题」的失败通知。

历史包袱：`GAME_UPDATING_SKIP` 原本定义在 `automation_controller`，而
`dumate_claim` / `background_template_runner` / `foreground_flow_runner`
都要用同一份措辞。从 controller 导入会形成
`runtime 子模块 → automation_controller → task_batch_runner` 的循环依赖，
所以在最底层放这个无语义依赖的模块，谁都能导入。

不变量：这里的字符串是**跨层协议**——判定方一律用 `is_updating_skip()`
做子串匹配，新增跳过原因时只需在这里登记一次，不要在下游各写一份。
"""

from __future__ import annotations

# 游戏侧：官方启动器/客户端在更新（如异环），等待游戏进程时检测到。
GAME_UPDATING_SKIP = "游戏更新中，跳过"

# 桌面客户端侧：软件自身正在下载新版本（如百度搭子 v1.0.101 更新浮层）。
# 与 GAME_UPDATING_SKIP 分开是为了让失败文案能说清「谁在更新」——
# 看日报的人不需要再去翻日志猜是游戏维护还是客户端升级。
CLIENT_UPDATING_SKIP = "客户端更新中，跳过"

# 所有「更新中跳过」哨兵。判定用子串匹配：上层会把子流程消息拼成
# "MINIMAX ✅ ... DUMATE ⏭｜客户端更新中，跳过" 这种长串，精确相等会漏。
_UPDATING_SKIP_MARKERS = (GAME_UPDATING_SKIP, CLIENT_UPDATING_SKIP)


def is_updating_skip(message) -> bool:
    """消息是否表示「因更新而跳过」（而非失败）。

    用子串而非相等：`run_wool_flow_background` 之类聚合器会把多条子流程
    结果拼成一个字符串，跳过标记只能以语缀形式存在。
    """
    return updating_skip_reason(message) != ""


def updating_skip_reason(message) -> str:
    """从消息里取出标准跳过标记（`GAME_UPDATING_SKIP` / `CLIENT_UPDATING_SKIP`）。

    命中返回其本身（保证下游拼消息时语缀仍是标准串，能被再次识别），
    没有则返回空串。聚合器只认这两个常量，不接受自由文案——否则
    "客户端更新中"换个说法就漏判成失败了。
    """
    text = str(message or "")
    for marker in _UPDATING_SKIP_MARKERS:
        if marker in text:
            return marker
    return ""
