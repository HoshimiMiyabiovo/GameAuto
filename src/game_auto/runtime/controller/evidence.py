"""监控强杀、启动失败与启动后钩子异常的统一失败取证 Mixin。"""

from __future__ import annotations

import time
from typing import Optional

from ...services.safe_log import safe_debug
from ._deps import ac


def _brief_flow_failure(message) -> str:
    """启动后钩子的失败原因压缩成日报/状态栏能放的一行（2026-12-16）。

    模块回传的说明里往往带「（当前页面：…；OCR: …）」这类取证摘要，完整说明
    已经在模块里打了 ERROR 并落了 flow_failures；状态行只留原因本身，截到 80 字
    免得把日报撑开。逆水寒「游历 + 战令」两条流程共用这一份收口。
    """
    return str(message).split("（当前页面", 1)[0][:80]



class EvidenceMixin:
    """把失败取证集中到独立 Mixin，保持各执行出口只调用语义化方法。"""

    def _capture_monitor_evidence(
        self,
        app_name: str,
        game_display: str,
        end_reason: str,
        start_time: float,
        detail: str = "",
    ) -> None:
        """监控强杀出口在杀进程**之前**抓一张全屏取证截图（永不抛异常）。

        2026-12-03 #629：BetterGI 卡等待主界面 89 分钟被超时杀，事后 #629 取证
        「截图=无」（_run_single_task 的失败取证 save_image=False，且调用时机在
        任务结束、游戏进程已死），画面永久丢失，无法定位卡在哪个界面。截图
        必须放在 _kill_related_processes 之前——这是唯一还能看到游戏画面的时机。

        hwnd=None → capture_failure_image 走全屏截图：监控场景游戏基本在前台，
        全屏一定看得到画面；按窗口 rect 抓反而有「窗口取不到区域 → 跳过截图」
        的洞（游戏窗口不可见时取证就没了）。即使拍到桌面（游戏被切后台）本身
        也是诊断信息。save_image=True 显式覆盖 _run_single_task 那次的 False。
        """
        try:
            from ..flow_diagnostics import record_failure

            record_failure(
                self.logger,
                flow_key=app_name,
                step=str(end_reason),
                error=(
                    f"{game_display} 监控提前终止({end_reason})"
                    + (f": {detail}" if detail else "")
                ),
                game_key=ac().resolve_game_key(app_name),
                save_image=True,
                extra={
                    "kind": "monitor_evidence",
                    "end_reason": str(end_reason),
                    "duration_sec": int(time.time() - start_time),
                },
            )
        except Exception as exc:
            # 取证自身失败不能影响强杀主流程（logger 自身抛错也由 safe_debug 兜住）
            safe_debug(self.logger, '[%s] 监控取证截图异常（已忽略）: %s', game_display, exc)

    def _record_launch_failure_evidence(self, app_name: str, message: str) -> None:
        """启动后接管失败时趁窗口还在取证（OCR 全量 + 截图）。永不抛异常。

        2026-12-13 逆水寒登录接管两轮失败各白等 480s，事后 flow_failures 里
        image_path / ocr_texts / hwnd 全空（批次层 _persist_task_outcome 走
        save_image=False、且调用时机在进程已被杀之后），只能靠日志里 5 条 OCR
        摘要猜页面。取证必须放在 _kill_related_processes 之前——这是唯一还能看到
        失败界面的时机。

        2026-12-14：游戏窗口中途关闭（#805/#806）时旧逻辑 hwnd=0 直接
        save_image=False，一条记录仍无图。现在优先回退到还在的启动器/更新弹窗，
        二者都没有时抓一张全屏（桌面/崩溃框/启动器就是「为什么关窗」的现场）；
        只有非管理员/UAC 这类根本起不来的失败才跳过截图，避免存无关桌面。

        会额外落一条 kind=launch_hook 的失败记录；批次层的 script_task 行照旧
        保留（两行同属一次失败，前者带图/全量 OCR，后者带脚本层原因，且会
        经 latest_failure_evidence 复用这张图）。
        """
        if not app_name:
            return
        try:
            from .. import nshm_launcher
            from ..flow_diagnostics import record_failure

            game_hwnd = int(nshm_launcher.find_game_window() or 0)
            hwnd = game_hwnd
            if not hwnd:
                hwnd = int(nshm_launcher.find_shell_window() or 0) or int(
                    nshm_launcher.find_update_window() or 0
                )
            items = nshm_launcher.scan_window(self.logger, hwnd) if hwnd else []
            page = nshm_launcher.detect_stage(items) if items else "unknown"
            non_admin = "管理员" in message or "UAC" in message
            record_failure(
                self.logger,
                flow_key=app_name,
                step="登录接管",
                error=message,
                hwnd=hwnd or None,
                game_key=ac().resolve_game_key(app_name),
                ocr_sample=[
                    str(item.get("text") or "").strip()
                    for item in items
                    if str(item.get("text") or "").strip()
                ],
                save_image=bool(hwnd) or not non_admin,
                extra={
                    "kind": "launch_hook",
                    "page": page,
                    "game_window_alive": bool(game_hwnd),
                },
            )
        except Exception as exc:
            # 取证旁路自身失败时再写日志可能递归，由 safe_debug 静默兜底
            safe_debug(self.logger, '[启动接管取证] 异常（已忽略）: %s', exc)

    def _ensure_ingame_failure_evidence(
        self,
        app_name: str,
        hwnd: Optional[int],
        step: str,
        message: str,
        since_ts: float,
    ) -> None:
        """游戏内一条龙失败且同轮没有任何带图取证时，趁窗口还在补一张兜底。

        流程模块通常自己落过带图取证（NSHM_DAILY / NSHM_BATTLE_PASS 等），
        这里先查同轮记录，已有就跳过，避免重复行；只有漏取的失败分支
        （子流程异常、早期 return、hwnd=0 等）才用当前窗口/全屏补拍一张。
        必须在 _kill_related_processes 之前调用。永不抛异常。
        """
        if not app_name:
            return
        try:
            from ..flow_diagnostics import latest_failure_evidence, record_failure

            game_key = ac().resolve_game_key(app_name)
            existing = latest_failure_evidence(
                self.logger,
                game_key=game_key,
                flow_key=app_name,
                since_ts=max(0.0, float(since_ts or 0.0) - 1.0),
            )
            if existing:
                return
            record_failure(
                self.logger,
                flow_key=app_name,
                step=str(step or "游戏内流程失败"),
                error=str(message or ""),
                hwnd=int(hwnd or 0) or None,
                game_key=game_key,
                save_image=True,
                extra={"kind": "ingame_flow_fallback"},
            )
        except Exception as exc:
            # 取证旁路自身失败时再写日志可能递归，由 safe_debug 静默兜底
            safe_debug(self.logger, '[游戏内失败取证兜底] 异常（已忽略）: %s', exc)

    def _record_flow_exception_evidence(self, app_name: str, step: str, exc: Exception) -> None:
        """启动后流程异常时趁窗口还在取证（全屏截图 + OCR），永不抛异常。

        2026-12-13 逆水寒日课看板在 run_daily_board 里抛
        too many values to unpack，这里的老 except 只把异常转成文字，
        取证一条没落（#802/#804 image_path 全空），等战令流程跑完窗口被清理，
        失败现场再也无法回看。取证必须在窗口仍存活时进行。
        """
        if not app_name:
            return
        try:
            from ..flow_diagnostics import record_failure

            record_failure(
                self.logger,
                flow_key=app_name,
                step=str(step),
                error=f"{type(exc).__name__}: {exc}",
                game_key=ac().resolve_game_key(app_name),
                save_image=True,
                extra={"kind": "flow_exception"},
            )
        except Exception as evidence_exc:
            # 取证旁路自身失败时再写日志可能递归，由 safe_debug 静默兜底
            safe_debug(self.logger, '[流程异常取证] 失败（已忽略）: %s', evidence_exc)

