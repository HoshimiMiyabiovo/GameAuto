from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
import threading
import time
from pathlib import Path
from typing import List, Optional

from ..services.utils import read_file_with_timeout, safe_mtime_key


# 一条龙启用的任务总数：写死在文案里必然过期（2026-10-26 那版是 6 个，
# 2026-12-09 实测只剩 5 个：领取邮件 / 每日地脉花 / 领取每日奖励 /
# 领取尘歌壶奖励 / 狗粮，其中没有「做每日委托」的任务）。改成从日志里抓：
# BetterGI 每次启动都会打「启用一条龙任务的数量: N」，跑任务时打
# 「一条龙任务执行: 1/N」。
_ONEDRAGON_TOTAL_PATTERNS = (
    re.compile(r"一条龙任务的数量[:：]\s*(\d+)"),
    re.compile(r"一条龙任务执行[:：]\s*\d+\s*/\s*(\d+)"),
)


@dataclass
class BetterGIDailyRewardSummary:
    log_found: bool
    source_files: List[str]
    commission_completed: bool
    expedition_completed: bool
    commission_incomplete_seen: bool
    expedition_incomplete_seen: bool
    last_commission_line: str = ""
    last_expedition_line: str = ""
    # BetterGI 自身报错（[ERR] 行）计数 + 样本：2026-10-26 实测复盘：报错源自
    # BetterGI 自身，日志里确实有 40+ 条 ERR（未识别到地脉花/未能返回主界面/打开大地图
    # 失败/传送失败）。不带进判定文案，失败原因就只能被读成"委托没做"。
    error_count: int = 0
    error_samples: List[str] = None  # type: ignore[assignment]
    # 当日一条龙启用的任务总数（从日志抓，抓不到留 None）。2026-12-09 实测复盘：
    # 失败文案里写死的「一条龙 6 个任务」已经过时（当天只有 5 个）。
    onedragon_task_count: Optional[int] = None

    def __post_init__(self) -> None:
        if self.error_samples is None:
            self.error_samples = []

    @property
    def all_completed(self) -> bool:
        return self.commission_completed and self.expedition_completed

    def missing_items(self) -> List[str]:
        missing: List[str] = []
        if not self.commission_completed:
            missing.append("委托奖励")
        if not self.expedition_completed:
            missing.append("探索派遣")
        return missing

    def failure_message(self) -> str:
        """失败原因要能直接看出"是谁没做"，不能只说"未确认"。

        2026-10-26 实例：用户当天没做每日委托，BetterGI 打出
        `▶ "领取『每日委托』奖励" 未完成或者已领取` 直接跳过领取，我们的旧文案
        只写"未确认今日委托奖励完成"，看起来像监控误报，实际是委托根本没做完
        （这套一条龙配置里只有"领取委托奖励"，没有"做每日委托"的任务）。
        """
        if not self.log_found:
            return "BetterGI 日志缺失，无法确认今日委托奖励与探索派遣状态"
        missing = self.missing_items()
        if not missing:
            return "成功"
        reasons: List[str] = []
        for item in missing:
            if item == "委托奖励" and self.commission_incomplete_seen:
                # 任务数优先用日志里抓到的真实值；抓不到就不写数字，
                # 绝不再写死（2026-12-09：#725 文案里的「6 个任务」已过期）。
                scope = (
                    f"一条龙 {self.onedragon_task_count} 个任务里只有「领取每日奖励」"
                    if self.onedragon_task_count
                    else "一条龙任务里只有「领取每日奖励」"
                )
                reasons.append(
                    f"委托奖励：BetterGI 判定「未完成」并跳过领取（{scope}，没有做每日委托的任务）"
                )
            elif item == "探索派遣" and self.expedition_incomplete_seen:
                reasons.append("探索派遣：BetterGI 判定「未探索完成或已领取」并跳过")
            else:
                reasons.append(f"{item}：日志里没有完成记录")
        msg = "BetterGI 日志未确认今日" + "、".join(missing) + "完成 —— " + "；".join(reasons)
        if self.error_count:
            samples = "；".join(self.error_samples[:3]) if self.error_samples else ""
            msg += f"。本次 BetterGI 自身报错 {self.error_count} 条"
            if samples:
                msg += f"（示例：{samples}）"
        return msg


class BetterGILogMonitor:
    def __init__(
        self,
        logger,
        log_dir: str,
        file_pattern: str,
        *,
        date_format: str = "%Y%m%d",
        poll_interval: float = 2.0,
        encoding: str = "utf-8",
        read_timeout: float = 10.0,
        stall_threshold_sec: float = 300.0,
    ):
        self.logger = logger
        self.log_dir = Path(log_dir)
        self.file_pattern = file_pattern
        self.date_format = date_format or "%Y%m%d"
        self.poll_interval = max(0.5, float(poll_interval))
        self.encoding = encoding or "utf-8"
        # 读超时：IO 卡住时放弃本轮，绝不死等（2026-10-15 三层防护第 2 条；
        # 此前只覆盖 script_error/ok_ww 两套监控，bettergi 漏接，审计 P2 补课）
        self.read_timeout = max(1.0, float(read_timeout))
        # 卡主界面停滞阈值：特征行（等待进入主界面）置位后日志再停滞这么久，
        # poll_stall() 即判定卡死。2026-12-03 实证正常流程 30 秒内必有动作日志
        # （等主界面 → 30s 后「一条龙任务执行: 1/5」），卡死形态是 89 分钟零日志，
        # 300s 远大于正常等待、远小于 90 分钟监控超时。
        self.stall_threshold_sec = max(60.0, float(stall_threshold_sec))

        self.stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._offsets: dict[str, int] = {}

        self.log_found = False
        self.source_files: List[str] = []
        self.commission_completed = False
        self.expedition_completed = False
        self.commission_incomplete_seen = False
        self.expedition_incomplete_seen = False
        self.last_commission_line = ""
        self.last_expedition_line = ""
        self.error_count = 0
        self.error_samples: List[str] = []
        self._pending_error = False
        # 一条龙任务总数：从日志抓（抓不到为 None），失败文案据此写实际数量。
        self.onedragon_task_count: Optional[int] = None

        # 重跑缩短模式（2026-12-18 用户口径）：当天原神已经是第二遍跑时由
        # task_batch_runner 置 True——只要「委托奖励 / 探索派遣」两项都有结论，
        # 立刻结束整个任务，不再等 BetterGI 把一条龙跑完。理由是狗粮每天只能
        # 捡一次，第一遍失败后的重跑跟着捡纯属白等；成败仍交给事后
        # _apply_bettergi_verdict 判定，这里只决定"什么时候可以收工"。
        self.retry_short_circuit = False
        # 「本次运行」内的委托/派遣结论（只认 watch 循环新读到的 live 行）。
        # 不能用上面那几个日级标记：start() 会先回放当天历史日志，第一遍的
        # "已领到"会被当成"这一遍领到了"——重试一开跑就被判收工，一个动作都
        # 没做。日级标记照旧留给摘要与 _apply_bettergi_verdict。
        self.run_commission_settled = False
        self.run_expedition_settled = False

        # 卡主界面停滞检测（2026-12-03 #629 事故：等待主界面后 89 分钟零日志被
        # 超时杀，一条龙 5 个任务一个没跑）。waiting_main_ui 由特征行置位、
        # 进流行（任务启动/一条龙任务执行）清除；last_activity_at 每读到新行刷新。
        # 两者组合判定：单看特征行会误杀正常等待（正常也先等主界面），
        # 单看日志无增长会踩"脚本不一定持续输出"的历史坑（ok_ww stall_without_update
        # 已被移除的教训）——必须在特征行置位的前提下日志停滞才判死。
        self.waiting_main_ui = False
        self.last_activity_at = time.time()

    def start(self) -> "BetterGILogMonitor":
        if self._thread and self._thread.is_alive():
            return self
        self._initialize_from_existing_logs()
        self.logger.info(
            '[GI监控] 开始监控 BetterGI 每日奖励日志: %s\\%s', self.log_dir, self.file_pattern
        )
        self._thread = threading.Thread(target=self._watch_loop, name="BetterGILogMonitor", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 2.0):
        self.stop_event.set()
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=timeout)

    def build_summary(self) -> BetterGIDailyRewardSummary:
        return BetterGIDailyRewardSummary(
            log_found=self.log_found,
            source_files=list(self.source_files),
            commission_completed=self.commission_completed,
            expedition_completed=self.expedition_completed,
            commission_incomplete_seen=self.commission_incomplete_seen,
            expedition_incomplete_seen=self.expedition_incomplete_seen,
            last_commission_line=self.last_commission_line,
            last_expedition_line=self.last_expedition_line,
            error_count=self.error_count,
            error_samples=list(self.error_samples),
            onedragon_task_count=self.onedragon_task_count,
        )

    def poll_stall(self) -> Optional[str]:
        """卡主界面停滞裁决：由 _monitor_game 主循环每轮调用（CHECK_INTERVAL=10s）。

        判定 = 特征行已置位（BetterGI 在等主界面，且此后从未看到任务启动）
        且 日志停滞超 stall_threshold_sec（2026-12-03 #629：特征行后 89 分钟
        零日志，一条龙 5 个任务一个没跑；正常等待 30 秒内必有动作日志）。

        返回触发原因文案（触发强杀），未触发返回 None。误杀安全网：即使
        真跑完了（委托+派遣确认完成），事后 _apply_bettergi_verdict 会
        一票否决改判成功，不改变当日完成结论。
        """
        if not self.waiting_main_ui:
            return None
        idle = time.time() - self.last_activity_at
        if idle < self.stall_threshold_sec:
            return None
        return (
            f"等待进入主界面后日志已停滞 {int(idle)} 秒"
            f"（阈值 {int(self.stall_threshold_sec)} 秒），判定 BetterGI 卡死"
        )

    @property
    def claims_settled(self) -> bool:
        """**当日**委托奖励与探索派遣是否都「已有结论」（完成或 BetterGI 明说跳过）。

        这是日级口径（含启动时回放的历史日志），只用于文案/排查；
        重跑缩短必须看 `run_claims_settled`（只认本次运行的新行）。
        """
        commission_settled = self.commission_completed or self.commission_incomplete_seen
        expedition_settled = self.expedition_completed or self.expedition_incomplete_seen
        return bool(commission_settled and expedition_settled)

    @property
    def run_claims_settled(self) -> bool:
        """**本次运行**内委托奖励与探索派遣是否都已有结论（live 行才计数）。"""
        return bool(self.run_commission_settled and self.run_expedition_settled)

    def poll_retry_claims_done(self) -> Optional[str]:
        """重跑缩短裁决：第二遍跑时委托/派遣一有结论就让监控层立刻收工。

        2026-12-18 定案（用户口径）：「原神第一遍失败，重跑领完委托/派遣不管
        失败与否直接杀。狗粮一天不能捡两次，第二遍纯白跑。」所以只在
        `retry_short_circuit` 置位时生效，返回原因文案（触发强杀），否则 None。

        判据用 `run_claims_settled`（本次运行的新行）：启动回放的历史日志不能
        算数，否则重试刚开跑就"两项都已领到"被秒杀。
        刻意不判成败：两项都拿满就由 `_apply_bettergi_verdict` 改判成功，
        有跳过项则如实判失败（不再为它重跑第三遍）。
        """
        if not self.retry_short_circuit or not self.run_claims_settled:
            return None
        # 文案按日级标记写"领到/无可领"：日级完成行说明今天确实领过了。
        done: List[str] = []
        skipped: List[str] = []
        for label, completed in (("委托奖励", self.commission_completed), ("探索派遣", self.expedition_completed)):
            if completed:
                done.append(label)
            else:
                skipped.append(label)
        parts: List[str] = []
        if done:
            parts.append("、".join(done) + "已领到")
        if skipped:
            parts.append("、".join(skipped) + "今天无可领（BetterGI 判定跳过）")
        return (
            "重跑只认委托/派遣：" + "；".join(parts)
            + "，立即结束（狗粮每天只能捡一次，第二遍不产出）"
        )

    def _today_token(self) -> str:
        return datetime.now().strftime(self.date_format)

    def _matching_files(self) -> List[Path]:
        if not self.log_dir.exists():
            return []
        all_files = [path for path in self.log_dir.glob(self.file_pattern) if path.is_file()]
        if not all_files:
            return []
        today_token = self._today_token()
        todays = [path for path in all_files if today_token in path.name]
        return sorted(todays, key=safe_mtime_key)

    def _initialize_from_existing_logs(self):
        files = self._matching_files()
        self.source_files = [str(path) for path in files]
        self.log_found = bool(files)
        for path in files:
            self._parse_file_from_offset(path, 0)
            try:
                self._offsets[str(path)] = path.stat().st_size
            except OSError:
                continue

    def _process_line(self, line: str, live: bool = False):
        """解析一行 BetterGI 日志。

        live=True 表示这行是**本次运行新产生**的（watch 循环读到的新内容），
        False 是启动时的历史回放。只有 live 行会更新 `run_*` 标记——重跑缩短
        靠它判断"这一遍真的走过了委托/派遣"，回放的历史日志一旦算数，重试
        刚开跑就会因为"昨天/上一遍已领到"被立刻杀掉。日级标记两种都记。
        """
        if not line:
            return

        # 任何新行都证明 BetterGI 进程活着且在动，刷新停滞计时基准。
        # 卡主界面的实锤形态（2026-12-03 #629）是特征行后 89 分钟零日志。
        self.last_activity_at = time.time()

        # 卡主界面特征行优先于 [ERR] 分支判定：即使它紧跟在 ERR 头行之后被
        # 当成错误正文，也不能丢掉置位——这是提前止损的关键信号。
        # 正常流程同样会打这行（等 30 秒自动回主界面），单看它不算卡死，
        # 必须由 poll_stall() 结合"日志停滞超阈值"裁决。
        if "当前不在游戏主界面" in line and "等待进入主界面" in line:
            self.waiting_main_ui = True
            return

        # 一条龙任务总数：必须在下面「进流行」return 之前解析，
        # 否则「一条龙任务执行: 1/5」这行会被吞掉，数量永远抓不到。
        if "一条龙" in line and ("数量" in line or "任务执行" in line):
            for pattern in _ONEDRAGON_TOTAL_PATTERNS:
                match = pattern.search(line)
                if match:
                    self.onedragon_task_count = int(match.group(1))
                    break

        # 进流行：一条龙开始跑任务（正文行 `→ "任务启动！"` /
        # `一条龙任务执行: 1/5`），等待主界面阶段结束，停滞检测解除武装。
        if "任务启动！" in line or "一条龙任务执行" in line:
            self.waiting_main_ui = False
            return

        # BetterGI 自身报错：日志格式是「[HH:mm:ss.f] [ERR] [...] 类名」+ 下一行正文，
        # 计数 + 留 3 条样本，失败文案里带上，避免把"BetterGI 跑坏了"说成"委托没做"。
        if "[ERR]" in line:
            self.error_count += 1
            self._pending_error = True
            return
        if self._pending_error:
            self._pending_error = False
            if line.startswith("["):
                return  # 又是一行日志头，说明这条错误没有独立正文行
            if len(self.error_samples) < 3:
                self.error_samples.append(line[:80])
            return

        if "▶" in line and "每日委托" in line and ("未完成" in line or "已领取" in line):
            self.commission_incomplete_seen = True
            self.last_commission_line = line
            if live:
                self.run_commission_settled = True
            return

        if "▶" in line and "每日委托" in line and "！" in line:
            self.commission_completed = True
            self.last_commission_line = line
            if live:
                self.run_commission_settled = True
            return

        if "▶" in line and "探索派遣" in line and ("未探索完成" in line or "已领取" in line):
            self.expedition_incomplete_seen = True
            self.last_expedition_line = line
            if live:
                self.run_expedition_settled = True
            return

        if "探索派遣" in line and "完成" in line and "未探索完成" not in line and "再次派遣" not in line:
            self.expedition_completed = True
            self.last_expedition_line = line
            if live:
                self.run_expedition_settled = True

    def _parse_file_from_offset(self, path: Path, offset: int, live: bool = False):
        # live=True 只给 watch 循环用（新行）；启动回放（_initialize_from_existing_logs）
        # 一律 False，避免历史日志污染"本次运行"标记。
        # 与 script_error_log_monitor 同口径：read 带超时，盘 IO 挂起时
        # 放弃本轮、offset 不退、下轮重试（读线程 daemon 化不拖累退出）
        chunk, exc = read_file_with_timeout(path, offset, self.encoding, self.read_timeout)
        if chunk is None and exc is None:
            self.logger.warning(
                '[GI监控] 读取超时(%.0fs)，本轮跳过: %s', self.read_timeout, path.name)
            return
        if exc is not None:
            self.logger.debug('[GI监控] 读取 BetterGI 日志失败 %s: %s', path, str(exc))
            return

        if not chunk:
            return

        for raw_line in chunk.splitlines():
            self._process_line(raw_line.strip(), live=live)

    def _watch_loop(self):
        missing_dir_warned = False
        while not self.stop_event.is_set():
            # 守护线程兜底：任何一轮异常都不能让线程静默死亡——否则完成
            # 检测/自动关游戏全失效且无日志痕迹（2026-11-09 审计 P2-1）
            try:
                missing_dir_warned = self._watch_once(missing_dir_warned)
            except Exception as exc:
                self.logger.error('[GI监控] 监控轮询异常（继续下一轮）: %s', exc, exc_info=True)
            self.stop_event.wait(self.poll_interval)

    def _watch_once(self, missing_dir_warned: bool) -> bool:
        """单轮轮询；返回 missing_dir_warned 的新值。"""
        if not self.log_dir.exists():
            if not missing_dir_warned:
                self.logger.warning('[GI监控] BetterGI 日志目录不存在，继续等待: %s', self.log_dir)
                return True
            return missing_dir_warned

        files = self._matching_files()
        self.source_files = [str(path) for path in files]
        self.log_found = bool(files)

        for path in files:
            file_key = str(path)
            previous_offset = self._offsets.get(file_key, 0)
            try:
                current_size = path.stat().st_size
            except OSError:
                continue

            if current_size < previous_offset:
                previous_offset = 0

            if current_size == previous_offset:
                self._offsets[file_key] = previous_offset
                continue

            self._parse_file_from_offset(path, previous_offset, live=True)
            self._offsets[file_key] = current_size
        return missing_dir_warned


def start_bettergi_log_monitor(config: dict, logger) -> Optional[BetterGILogMonitor]:
    monitor_config = config.get("bettergi_log_monitor") or {}
    log_dir = str(monitor_config.get("log_dir", "") or "").strip()
    if not log_dir:
        logger.warning("[GI监控] 未配置 BetterGI 日志目录，跳过每日奖励监控")
        return None

    return BetterGILogMonitor(
        logger,
        log_dir=log_dir,
        file_pattern=str(monitor_config.get("file_pattern", "better-genshin-impact*.log") or "better-genshin-impact*.log"),
        date_format=str(monitor_config.get("date_format", "%Y%m%d") or "%Y%m%d"),
        poll_interval=float(monitor_config.get("poll_interval", 2.0) or 2.0),
        encoding=str(monitor_config.get("encoding", "utf-8") or "utf-8"),
        read_timeout=float(monitor_config.get("read_timeout", 10.0) or 10.0),
        stall_threshold_sec=float(monitor_config.get("stall_threshold_sec", 300.0) or 300.0),
    ).start()


def format_bettergi_daily_reward_summary(summary: Optional[BetterGIDailyRewardSummary]) -> List[str]:
    if summary is None:
        return []

    if not summary.log_found:
        return ["  BetterGI 每日奖励日志：未找到今日日志，无法确认委托奖励与探索派遣状态"]

    source_hint = "、".join(Path(path).name for path in summary.source_files) if summary.source_files else "无"
    if summary.all_completed:
        return [
            f"  BetterGI 每日奖励日志：今日委托奖励与探索派遣均已至少完成一次（来源：{source_hint}）",
        ]

    commission_text = '已完成' if summary.commission_completed else '未确认完成'
    expedition_text = '已完成' if summary.expedition_completed else '未确认完成'
    lines = [
        f"  BetterGI 每日奖励日志：来源 {source_hint}",
        f"  委托奖励：{commission_text}；探索派遣：{expedition_text}",
        f"  重点提示：今日仍缺少 {'、'.join(summary.missing_items())} 完成记录",
    ]
    if summary.commission_incomplete_seen and not summary.commission_completed:
        lines.append("  原因：BetterGI 判定「每日委托未完成」，直接跳过了领取（需要先做完 4 个委托）")
    if summary.expedition_incomplete_seen and not summary.expedition_completed:
        lines.append("  原因：BetterGI 判定「探索派遣未探索完成或已领取」，跳过了再次派遣")
    if summary.error_count:
        sample = "；".join(summary.error_samples[:3]) if summary.error_samples else "（无正文样本）"
        lines.append(f"  BetterGI 自身报错 {summary.error_count} 条，示例：{sample}")
    return lines
