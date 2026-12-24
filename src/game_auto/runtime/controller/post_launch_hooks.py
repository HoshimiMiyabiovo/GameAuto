"""启动后接管钩子注册表：按阶段与名字分发，新增游戏无需再改控制器 if 链。

执行阶段顺序固定（与拆分前一致）：
1. `post_launch_ensure_main` —— 确保游戏已离开启动器/标题页进入主界面；
2. `post_launch_ocr_flow`    —— 启动后 OCR 点击脚本按钮；
3. `post_launch_ingame_flow` —— 游戏内一条龙接管（返回三元组直接收口任务）。

声明来源：优先读 `launch_config[stage]`；未配置时可回退读取游戏档案
`GameProfile.post_launch_hooks` 字典（如有）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

from ..process_supervisor import ProcessSnapshot
from ._deps import ac
from .evidence import _brief_flow_failure as brief_flow_failure

POST_LAUNCH_HOOK_STAGES: Tuple[str, ...] = (
    "post_launch_ensure_main",
    "post_launch_ocr_flow",
    "post_launch_ingame_flow",
)

HookResult = Optional[Tuple[bool, str, int]]
HookHandler = Callable[["PostLaunchHookContext"], HookResult]


@dataclass
class PostLaunchHookContext:
    controller: Any
    config: dict
    launch_config: dict
    game_display: str
    script_display: str
    script_pid: Optional[int]
    launch_started_at: float
    runtime_processes: Dict[str, ProcessSnapshot]
    app_name: str = ""


POST_LAUNCH_HOOKS: Dict[Tuple[str, str], HookHandler] = {}


def register_post_launch_hook(stage: str, name: str, handler: HookHandler) -> HookHandler:
    """登记一个启动后钩子（stage 必须是 POST_LAUNCH_HOOK_STAGES 之一）。"""
    if stage not in POST_LAUNCH_HOOK_STAGES:
        raise ValueError(f"未知的 post_launch 阶段: {stage!r}")
    POST_LAUNCH_HOOKS[(stage, str(name))] = handler
    return handler


def get_post_launch_hook(stage: str, name: str) -> Optional[HookHandler]:
    return POST_LAUNCH_HOOKS.get((stage, str(name)))


def _resolve_hook_name(stage: str, launch_config: dict, app_name: str) -> str:
    configured = launch_config.get(stage)
    if configured:
        return str(configured)
    if app_name:
        try:
            from ...games import get_profile

            profile = get_profile(app_name)
            declared = getattr(profile, "post_launch_hooks", None) if profile is not None else None
            if isinstance(declared, dict) and declared.get(stage):
                return str(declared[stage])
        except Exception:  # noqa: BLE001 - 档案未声明钩子不影响主链路
            pass
    return ""


def run_post_launch_hooks(
    controller: Any,
    config: dict,
    launch_config: dict,
    game_display: str,
    script_display: str,
    script_pid: Optional[int],
    *,
    launch_started_at: float,
    runtime_processes: Dict[str, ProcessSnapshot],
    app_name: str = "",
) -> HookResult:
    """按固定阶段顺序调度已登记的启动后钩子。

    返回 None = 没有钩子接管任务结局，调用方照常进监控阶段；
    返回三元组 = 任务已收口，调用方直接作为任务结果返回。
    """
    ctx = PostLaunchHookContext(
        controller=controller,
        config=config,
        launch_config=launch_config,
        game_display=game_display,
        script_display=script_display,
        script_pid=script_pid,
        launch_started_at=launch_started_at,
        runtime_processes=runtime_processes,
        app_name=app_name,
    )
    for stage in POST_LAUNCH_HOOK_STAGES:
        name = _resolve_hook_name(stage, launch_config, app_name)
        if not name:
            continue
        handler = get_post_launch_hook(stage, name)
        if handler is None:
            continue
        settled = handler(ctx)
        if settled is not None:
            return settled
    return None


def _hook_nte_ensure_main(ctx: PostLaunchHookContext) -> HookResult:
    config = ctx.config
    game_display = ctx.game_display
    runtime_processes = ctx.runtime_processes
    app_name = ctx.app_name
    # 2026-10-29 事故：游戏被留在标题页时 ok-nte 不会点「进入游戏」，
    # 每个任务 10 分钟超时后报"主界面检测失败"。这里提前点掉或诚实失败。
    from ..nte_launcher import ensure_game_main

    ctx.controller.logger.info('[%s] 启动后检查游戏是否停留在「进入游戏」界面...', game_display)
    try:
        entered, enter_msg = ensure_game_main(
            ctx.controller.logger, stop_check=ctx.controller._task_abort_requested
        )
    except Exception as exc:
        # 2026-12-13 通用取证口径：钩子里的异常先留证（当帧截图 + OCR），
        # 再按原逻辑继续/收口。这里原来只转成一行文字，事后没有画面。
        ctx.controller._record_flow_exception_evidence(app_name, "启动接管", exc)
        entered, enter_msg = True, f"检查异常，按原流程继续: {exc}"
    if not entered:
        ctx.controller.logger.error('[%s] %s', game_display, enter_msg)
        ctx.controller._kill_related_processes(
            config, include_script=True, runtime_processes=runtime_processes
        )
        return False, enter_msg, 0
    ctx.controller.logger.info('[%s] %s', game_display, enter_msg)
    return None


def _hook_nshm_ensure_main(ctx: PostLaunchHookContext) -> HookResult:
    config = ctx.config
    launch_config = ctx.launch_config
    game_display = ctx.game_display
    launch_started_at = ctx.launch_started_at
    runtime_processes = ctx.runtime_processes
    app_name = ctx.app_name
    # 2026-12-07 实机：网易 NGP 壳（requireAdministrator）必须先点掉
    # 更新弹窗、进「进入游戏」，本体登录页还要再点一次「进入游戏」。
    # 没有日常脚本可兜底，任何一步失败都应诚实收口，不假装已进入。
    from ..nshm_launcher import ensure_game_main as ensure_nshm_main

    ctx.controller.logger.info('[%s] 接管 NGP 启动器并完成登录...', game_display)
    try:
        entered, enter_msg = ensure_nshm_main(
            ctx.controller.logger,
            stop_check=ctx.controller._task_abort_requested,
            launcher_path=str(launch_config.get("launcher") or ""),
            timeout_sec=float(
                launch_config.get("post_launch_ensure_main_timeout", 300) or 300
            ),
        )
    except Exception as exc:
        entered, enter_msg = False, f"NGP 启动/登录接管异常: {exc}"
    if not entered:
        ctx.controller.logger.error('[%s] %s', game_display, enter_msg)
        # 取证必须在杀进程之前：12-13 两轮各白等 480s，事后 flow_failures 里
        # image_path / ocr_texts / hwnd 全空，只能靠日志摘要猜页面。
        ctx.controller._record_launch_failure_evidence(app_name, enter_msg)
        ctx.controller._kill_related_processes(
            config, include_script=True, runtime_processes=runtime_processes
        )
        # 时长要如实带回：以前这里固定 0，日报/进度表里的运行时间全是 0。
        return False, enter_msg, int(ac().time.time() - launch_started_at)
    ctx.controller.logger.info('[%s] %s', game_display, enter_msg)
    return None


def _hook_nte_start_ocr(ctx: PostLaunchHookContext) -> HookResult:
    launch_config = ctx.launch_config
    game_display = ctx.game_display
    app_name = ctx.app_name
    ctx.controller.logger.info('[%s] 启动后 OCR 点击启动 ok-nte 任务...', game_display)
    try:
        ac().run_nte_post_launch_ocr_click(launch_config, ctx.controller.logger)
    except Exception as exc:  # noqa: BLE001 - 留证后原样抛，任务级照旧收口
        ctx.controller._record_flow_exception_evidence(app_name, "nte 启动点击", exc)
        raise
    return None


def _hook_baijing_ingame(ctx: PostLaunchHookContext) -> HookResult:
    config = ctx.config
    launch_config = ctx.launch_config
    game_display = ctx.game_display
    script_display = ctx.script_display
    script_pid = ctx.script_pid
    launch_started_at = ctx.launch_started_at
    runtime_processes = ctx.runtime_processes
    app_name = ctx.app_name
    from ..baijing_flow import run_baijing_full_flow
    ctx.controller.logger.info('[%s] 启动后执行白荆回廊一条龙（进入游戏→日常→验证截图→周常→关闭）...', game_display)
    try:
        ok_full = run_baijing_full_flow(launch_config, ctx.controller.logger, controller=ctx.controller)
    except Exception as exc:  # noqa: BLE001 - 留证后原样抛，任务级照旧收口
        ctx.controller._record_flow_exception_evidence(app_name, "白荆一条龙", exc)
        raise
    # 白荆一条龙已含关闭，跳过 _monitor_game 的长轮询，直接按时长判定
    duration = int(ac().time.time() - launch_started_at)
    # 兜底清理残留（full_flow 已尽力关闭，这里仅清 script/launcher）
    try:
        ctx.controller._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
    except Exception as exc:
        ctx.controller.logger.warning("[%s] 兜底清理残留进程失败: %s", game_display, exc)
    if ctx.controller._task_abort_requested():
        status = "看门狗止损" if ctx.controller.watchdog_aborted_task else "用户终止"
        ctx.controller.logger.info(
            '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
            '='*40,
            game_display,
            status,
            script_display,
            duration//60,
            duration%60,
            '='*40,
        )
        return False, status, duration
    if not ok_full:
        status = "启动失败"
        ctx.controller.logger.info(
            '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
            '='*40,
            game_display,
            status,
            script_display,
            duration//60,
            duration%60,
            '='*40,
        )
        return False, status, duration
    if duration < ac().MIN_RUN_TIME:
        status = f"运行时间过短(小于{ac().MIN_RUN_TIME//60}分钟)"
    else:
        status = "成功"
    ctx.controller.logger.info(
        '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
        '='*40,
        game_display,
        status,
        script_display,
        duration//60,
        duration%60,
        '='*40,
    )
    success = duration >= ac().MIN_RUN_TIME and not ctx.controller._task_abort_requested()
    return success, status, duration


def _hook_nshm_ingame(ctx: PostLaunchHookContext) -> HookResult:
    config = ctx.config
    launch_config = ctx.launch_config
    game_display = ctx.game_display
    script_display = ctx.script_display
    script_pid = ctx.script_pid
    launch_started_at = ctx.launch_started_at
    runtime_processes = ctx.runtime_processes
    app_name = ctx.app_name
    # 2026-12-12：逆水寒进主世界后接战令领取（F4 → 任务 / 琳琅奖励两个页签
    # 各「一键领取」→ ESC 回主世界）。2026-12-16 起**先做日课再领战令**
    # （用户口径：日课是整块，游历 / 朋友圈只是其中可以换的子任务）。
    # 日课入口 12-16 再从「只跑游历」升成「青崖书看板」（nshm_daily：领五卡
    # → 游历/朋友圈 → 刷新换卡 → 100 进度），看板自己收尾回大世界，战令再从
    # 同一状态按 F4，链路上最省事。
    #
    # 两条都**直接调模块入口**、不走 run_flow：run_flow 会解析 exe 并自己
    # 拉进程，而此刻游戏已在主世界，重复拉起必撞壳的单实例锁。步骤参数
    # 仍从 flow_configs 的 NSHM_DAILY 取，用户调 marker_templates / 超时
    # 只需改一处（手动跑与串跑同源）。
    #
    # 结论只看流程自己的到达态，**不套 ac().MIN_RUN_TIME**——冷启动登录本身就占
    # 5 分钟上下，拿时长卡它只会在登录快的那天报「运行时间过短」假失败
    # （apps.Nshm 另配 skip_min_run_warning）。失败取证由各模块趁窗口还在时
    # 自己落库；这里成败都收尾清进程，再按停止 / 成功 / 失败收口。
    from ..nshm_battle_pass import claim_battle_pass
    from ..nshm_launcher import find_game_window
    from .. import nshm_daily
    from .. import nshm_youli

    # 窗口句柄取一次给两条流程用：日课失败时战令仍要能接着跑，别让第二次
    # find_game_window 在瞬时抖动里空手而归。
    hwnd = find_game_window()
    daily_ok = True
    daily_msg = ""
    # 状态行按**实际走的入口**归因：看板失败写「日课失败」，退回旧路径
    # （只跑游历）时写「游历失败」——12-16 接看板时统一写成「日课失败」，
    # 把既有「游历链路」的回归/日报口径改坏了（suite_nshm_youli_chain 抓出）。
    daily_label = "日课"
    # 2026-12-16：日课的入口从「只跑游历」升成「青崖书看板」（nshm_daily），
    # 看板自己含游历 + 朋友圈 + 逐卡领取 + 100 进度。**老配置不塌**：
    # NSHM_DAILY 里没有 `nshm_daily` 步骤时退回原路径（只跑 nshm_youli），
    # 用户只调过游历的步骤参数照旧生效。
    board_step = nshm_daily.load_daily_step(ctx.controller.logger)
    if board_step is not None:
        try:
            board_timeout = float(
                board_step.get("timeout_sec") or nshm_daily.CHAIN_TIMEOUT_SEC
            )
        except (TypeError, ValueError):
            board_timeout = nshm_daily.CHAIN_TIMEOUT_SEC
        board_step["timeout_sec"] = board_timeout
        ctx.controller.logger.info(
            '[%s] 启动后执行日课看板（青崖书 → 五卡领取 → 游历/朋友圈子任务 → 刷新换卡 → 100 进度 → 回大世界，预算 %.0fs）...',
            game_display,
            board_timeout,
        )
        try:
            daily_ok, daily_msg = nshm_daily.run_daily_board(
                ctx.controller.logger,
                hwnd,
                board_step,
                stop_check=ctx.controller._task_abort_requested,
            )
        except Exception as exc:  # noqa: BLE001 - 日课异常不该吞掉战令
            # 先取证再转文字：此刻窗口大概率还活着，等战令跑完窗口被清
            # 就再也看不到失败现场了（#802/#804 教训）。
            ctx.controller._record_flow_exception_evidence(app_name, "日课看板异常", exc)
            daily_ok, daily_msg = False, f"日课看板异常: {exc}"
        if daily_ok:
            ctx.controller.logger.info('[%s] %s', game_display, daily_msg)
        else:
            ctx.controller.logger.error('[%s] %s', game_display, daily_msg)
    else:
        daily_label = "游历"
        youli_step = nshm_youli.load_daily_step(ctx.controller.logger)
        if youli_step is None:
            # 没配流程或用户在 flow_configs 里关掉了：跳过并留痕，**不算失败**。
            # 战令照领——日课缺配置不该连战令一起丢掉；但必须打日志，否则
            # 用户会以为今天日课已经跑过了。
            daily_msg = (
                "日课流程未配置或已禁用（flow_configs.json → "
                f"{nshm_daily.FLOW_KEY} 的 nshm_daily / nshm_youli 步骤），本次跳过"
            )
            ctx.controller.logger.info('[%s] %s', game_display, daily_msg)
        else:
            try:
                youli_timeout = float(
                    youli_step.get("timeout_sec") or nshm_youli.CHAIN_TIMEOUT_SEC
                )
            except (TypeError, ValueError):
                youli_timeout = nshm_youli.CHAIN_TIMEOUT_SEC
            youli_step["timeout_sec"] = youli_timeout
            ctx.controller.logger.info(
                '[%s] 启动后执行日课「游历」（F1 青崖书 → 游历 → 任务 → 领奖 → 小镇收菜 → 回大世界，预算 %.0fs）...',
                game_display,
                youli_timeout,
            )
            try:
                daily_ok, daily_msg = nshm_youli.run_youli_daily(
                    ctx.controller.logger,
                    hwnd,
                    youli_step,
                    stop_check=ctx.controller._task_abort_requested,
                )
            except Exception as exc:  # noqa: BLE001 - 流程内异常不该吞掉战令
                ctx.controller._record_flow_exception_evidence(app_name, "游历流程异常", exc)
                daily_ok, daily_msg = False, f"游历流程异常: {exc}"
            if daily_ok:
                ctx.controller.logger.info('[%s] %s', game_display, daily_msg)
            else:
                ctx.controller.logger.error('[%s] %s', game_display, daily_msg)

    # 日课失败也继续领战令：两笔收益互不影响，战令当天不领就过期了。
    ctx.controller.logger.info(
        '[%s] 继续执行战令领取（F4 战令 → 任务 一键领取 → 琳琅奖励 一键领取 → ESC 回主世界）...', game_display
    )
    try:
        ok_flow, flow_msg = claim_battle_pass(
            ctx.controller.logger,
            hwnd,
            stop_check=ctx.controller._task_abort_requested,
            timeout_sec=float(
                launch_config.get("post_launch_ingame_flow_timeout", 180) or 180
            ),
        )
    except Exception as exc:
        ctx.controller._record_flow_exception_evidence(app_name, "战令领取异常", exc)
        ok_flow, flow_msg = False, f"战令领取异常: {exc}"
    if ok_flow:
        ctx.controller.logger.info('[%s] %s', game_display, flow_msg)

    # 2026-12-15：回赞（主世界 ESC → 主页 → 详情 → 记录 → 逐条当天记录回赞 →
    # 回主世界）。排在日课/战令之后：前两条失败不拦它、它失败也不反噬前面；
    # 流程未配置/被禁用只打跳过日志（老配置不塌），步骤参数仍从 flow_configs 的
    # NSHM_LIKE_BACK 取，手动跑与一条龙同源。
    from .. import nshm_like_back

    like_ok, like_msg = True, ""
    like_step = nshm_like_back.load_like_back_step(ctx.controller.logger)
    if like_step is not None:
        try:
            like_timeout = float(
                like_step.get("timeout_sec") or nshm_like_back.DEFAULT_TIMEOUT_SEC
            )
        except (TypeError, ValueError):
            like_timeout = nshm_like_back.DEFAULT_TIMEOUT_SEC
        like_step["timeout_sec"] = like_timeout
        ctx.controller.logger.info(
            '[%s] 启动后执行回赞（ESC → 主页 → 详情 → 记录 → 逐条回赞 → 回主世界，预算 %.0fs）...',
            game_display,
            like_timeout,
        )
        try:
            like_ok, like_msg = nshm_like_back.run_like_back(
                ctx.controller.logger,
                hwnd,
                like_step,
                stop_check=ctx.controller._task_abort_requested,
            )
        except Exception as exc:  # noqa: BLE001 - 回赞异常不炸前面的日课/战令收口
            ctx.controller._record_flow_exception_evidence(app_name, "回赞异常", exc)
            like_ok, like_msg = False, f"回赞异常: {exc}"
        if like_ok:
            ctx.controller.logger.info('[%s] %s', game_display, like_msg)
        else:
            ctx.controller.logger.error('[%s] %s', game_display, like_msg)
    else:
        like_msg = (
            "回赞流程未配置或已禁用（flow_configs.json → "
            f"{nshm_like_back.FLOW_KEY} 的 {nshm_like_back.ACTION} 步骤），本次跳过"
        )
        ctx.controller.logger.info('[%s] %s', game_display, like_msg)

    if not (daily_ok and ok_flow and like_ok) and not ctx.controller._task_abort_requested():
        # 日课/战令/回赞失败：模块多半已趁窗口活着落过带图取证，这里查同轮记录；
        # 漏取（子流程异常/早期 return）就在杀进程前用当前窗口补拍一张，
        # 别让汇总行和顶端聚合只剩「无截图」。
        _fail_parts = []
        if not daily_ok:
            _fail_parts.append(
                f"{daily_label}失败({brief_flow_failure(daily_msg)})"
            )
        if not ok_flow:
            _fail_parts.append(
                f"战令领取失败({brief_flow_failure(flow_msg)})"
            )
        if not like_ok:
            _fail_parts.append(
                f"回赞失败({brief_flow_failure(like_msg)})"
            )
        try:
            _live_hwnd = int(find_game_window() or hwnd or 0)
        except Exception:
            _live_hwnd = int(hwnd or 0)
        ctx.controller._ensure_ingame_failure_evidence(
            app_name,
            _live_hwnd,
            "日课/战令/回赞失败",
            "；".join(_fail_parts),
            launch_started_at,
        )
    duration = int(ac().time.time() - launch_started_at)
    try:
        ctx.controller._kill_related_processes(config, script_pid, runtime_processes=runtime_processes)
    except Exception as exc:
        ctx.controller.logger.warning("[%s] 游历/战令领取后清理进程失败: %s", game_display, exc)
    if ctx.controller._task_abort_requested():
        status = "看门狗止损" if ctx.controller.watchdog_aborted_task else "用户终止"
    else:
        # 三条流程各自收口：谁失败写谁，都不失败才算成功。日课/回赞被跳过时
        # 对应 ok 保持 True，状态只反映真跑过的流程。完整失败说明（含当帧 OCR）
        # 已在上面按 ERROR 打过、并由各模块落了 flow_failures，状态行只放
        # 原因本身，别把日报撑开。
        failures = []
        if not daily_ok:
            failures.append(f"{daily_label}失败(" + brief_flow_failure(daily_msg) + ")")
        if not ok_flow:
            failures.append("战令领取失败(" + brief_flow_failure(flow_msg) + ")")
        if not like_ok:
            failures.append("回赞失败(" + brief_flow_failure(like_msg) + ")")
        status = "；".join(failures) if failures else "成功"
    ctx.controller.logger.info(
        '\n%s\n[%s] 任务结束: %s (脚本: %s, 运行时间: %s分%s秒)\n%s',
        '='*40,
        game_display,
        status,
        script_display,
        duration//60,
        duration%60,
        '='*40,
    )
    return bool(
        daily_ok and ok_flow and like_ok and not ctx.controller._task_abort_requested()
    ), status, duration


register_post_launch_hook("post_launch_ensure_main", "nte", _hook_nte_ensure_main)
register_post_launch_hook("post_launch_ensure_main", "nshm", _hook_nshm_ensure_main)
register_post_launch_hook("post_launch_ocr_flow", "nte_start", _hook_nte_start_ocr)
register_post_launch_hook("post_launch_ingame_flow", "baijing", _hook_baijing_ingame)
register_post_launch_hook("post_launch_ingame_flow", "nshm", _hook_nshm_ingame)
