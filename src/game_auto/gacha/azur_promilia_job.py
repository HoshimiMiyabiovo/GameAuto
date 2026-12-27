"""蓝色星原抽卡采集的"提权子进程 + 入库"编排层。

现状（2026-12-27）：线上 KCP 载荷是 AES-GCM 密文，本链路没有解密层，
正常流量 ``records`` 永远为 0。抽卡页已撤下提权采集入口（旧桥接槽位
立即拒绝并提示改用 OCR/悠悠导入）；本模块保留作协议诊断与回归资产，
当前取数走 OCR 读屏采集与悠悠 data.json 导入。

为什么要单独一层
----------------
采集本身（``azur_promilia_capture``）必须管理员权限才能加载 WinDivert 驱动。
主进程（GUI）平时不一定是管理员，让用户为此重启整个 GameAuto 代价太大，
所以走 ``tools/azur_capture_elevated.py``：用 ``ShellExecuteW(runas)`` 只把
**采集这一件事**提到管理员，采完即退出、权限不外溢。

提权进程是新控制台会话，父进程读不到它的 stdout/stderr（这一点在
``tools/azur_capture_elevated.py`` 的 docstring 里已经写死为设计约束）。
因此两层之间只能靠**文件握手**：

    <CACHE>/azur_gacha_capture/capture_out.json   状态机与结果（原子替换写）
    <CACHE>/azur_gacha_capture/capture_stop.flag  父进程创建 → 子进程收尾

本模块负责父进程这一侧：起子进程、轮询状态、停止、把结果落库。

状态机（子进程写的 ``phase``）
------------------------------
    starting → capturing → decoding → done / error
                  ↑
        stopped_by_user / idle_stop / capture_ended（都是正常收尾，终态）

调用方只关心 :meth:`AzurCaptureJob.poll` 返回的 :class:`JobProgress`：
``running`` 为假即可取 :attr:`JobProgress.result`。

uid 的来源
----------
抓包链路不读账号配置，记录自带的 ``player_id`` 是唯一直采来源
（见 ``azur_promilia_kcp.GachaRecord.player_id``）。采集结果里只要有任意一条
记录带 player_id，就用它当 uid；全都缺失时**不猜、不写库**——用一个编出来的
uid 落库会污染抽卡页账号列表，比"没采到"更难收拾。
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..settings.paths import AZUR_GACHA_CAPTURE_DIR
from ..services.file_ownership import ensure_owner_full_control
from .azur_promilia_kcp import GachaRecord
from .azur_promilia_sync import build_rows, resolve_record_uid, summarize

LOGGER = logging.getLogger("GameAutomation")

GAME_CODE = "azur_promilia"
STATE_FILE = "capture_out.json"
STOP_FILE = "capture_stop.flag"
# 全量可入库行（子进程收尾时写一次 JSONL）。命名必须与
# tools/azur_capture_elevated.py 的 rows_path_for 保持一致。
ROWS_SUFFIX = ".rows.jsonl"

# 子进程终态：见到这些 phase 就认为可以收结果了。
TERMINAL_PHASES = frozenset({"done", "error", "stopped_by_user", "idle_stop", "capture_ended"})

# 提权子进程的启动等待上限。UAC 弹窗用户可能要想一会儿，给足；超时后
# 仍没有状态文件说明大概率是用户点了取消（ShellExecuteW 返回 <=32 会
# 直接报错，不会走到这里），所以这里只做兜底。
LAUNCH_TIMEOUT = 30.0

# 收到 KCP 消息后仍解不出抽卡记录的最长等待（秒）。线上载荷是 AES-GCM 密文，
# 没有解密层，等再久也是 0 条；2026-12-27 前 idle_stop 只在 records>0 时生效，
# 每轮白等满 timeout=600s。工具侧用这个判定提前收尾并报可读原因。
NO_RECORD_STOP_SEC = 20.0


def no_record_reason(
    messages: int,
    records: int,
    first_message_at: float,
    now: float,
    limit: float = NO_RECORD_STOP_SEC,
) -> str:
    """收到 KCP 消息却一直解不出记录时返回原因；否则返回空串。"""
    if records > 0 or messages <= 0 or not first_message_at:
        return ""
    if now - first_message_at < limit:
        return ""
    return (
        f"已收到 {messages} 条 KCP 消息但没有解出任何抽卡记录：载荷是 AES-GCM 密文，"
        "本链路没有解密实现，继续等也不会有记录。"
        "请改用 OCR 读屏采集或导入悠悠 data.json。"
    )


class AzurCaptureJobError(RuntimeError):
    """采集任务无法启动或结果不可用（消息可直接展示给用户）。"""


@dataclass
class JobProgress:
    """一次采集任务的当前进度（供 UI 轮询展示）。"""

    running: bool
    phase: str = ""
    segments: int = 0
    messages: int = 0
    records: int = 0
    error: str = ""
    result: Optional[Dict[str, Any]] = None

    @property
    def detail(self) -> str:
        """一行进度文案（不含任何包内容/凭据）。"""
        if self.error:
            return f"采集失败：{self.error}"
        if not self.running:
            return "采集已结束"
        return f"已见分片 {self.segments} / 消息 {self.messages} / 记录 {self.records}"


def capture_dir() -> Path:
    """采集握手指令目录（懒创建，失败时抛 :class:`AzurCaptureJobError`）。"""
    try:
        AZUR_GACHA_CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise AzurCaptureJobError(f"无法创建采集目录 {AZUR_GACHA_CAPTURE_DIR}：{exc}") from exc
    return AZUR_GACHA_CAPTURE_DIR


def _read_state(path: Path) -> Dict[str, Any]:
    """读状态文件；不存在/半截 JSON/编码坏都返回空字典。

    半截 JSON 是**正常竞态**（子进程正在原子替换前那一瞬），不该报错；
    下一次轮询就能读到完整版。
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def tool_script_path() -> Path:
    """提权脚本路径（``<repo>/tools/azur_capture_elevated.py``）。

    以包文件位置反推仓库根，不依赖 cwd——GUI 可能从任意目录启动。
    """
    return Path(__file__).resolve().parents[3] / "tools" / "azur_capture_elevated.py"


def _shell_execute_runas(target: str, params: str, workdir: str) -> int:
    """``ShellExecuteW(..., "runas", ...)`` 薄封装，返回 Win32 返回值（<=32 即失败）。

    单独抽成函数是为了让回归测试能打桩——真跑会弹 UAC，套件里不能碰。
    """
    import ctypes

    return int(
        ctypes.windll.shell32.ShellExecuteW(None, "runas", target, params, workdir, 1)
    )


def _quote(value: str) -> str:
    """按 Windows 命令行规则加引号（路径可能含空格）。"""
    return subprocess.list2cmdline([str(value)])


class AzurCaptureJob:
    """一次提权采集任务的生命周期（起 → 轮询 → 停止 → 结果）。"""

    def __init__(
        self,
        *,
        timeout: float = 600.0,
        idle_stop: float = 90.0,
        directory: Optional[Path] = None,
        launcher: Optional[Callable[[str, str, str], int]] = None,
        python_exe: Optional[str] = None,
    ) -> None:
        self.timeout = float(timeout)
        self.idle_stop = float(idle_stop)
        self._dir = Path(directory) if directory else None
        self._launcher = launcher or _shell_execute_runas
        self._python = python_exe or sys.executable
        self._started_at = 0.0
        self._launched = False
        self._last: Dict[str, Any] = {}

    # ── 路径 ─────────────────────────────────────────────────

    @property
    def directory(self) -> Path:
        return self._dir or capture_dir()

    @property
    def state_path(self) -> Path:
        return self.directory / STATE_FILE

    @property
    def stop_path(self) -> Path:
        return self.directory / STOP_FILE

    # ── 生命周期 ─────────────────────────────────────────────

    def start(self) -> None:
        """清掉上次残留并拉起提权子进程。

        失败模式：脚本缺失 / ShellExecuteW 返回 <=32（用户点了 UAC 取消、
        被策略拦）→ :class:`AzurCaptureJobError`。这些都不该重试，重试只会
        反复弹 UAC。
        """
        if self._launched:
            raise AzurCaptureJobError("采集任务已启动")
        script = tool_script_path()
        if not script.is_file():
            raise AzurCaptureJobError(f"采集脚本缺失：{script}")

        # 上一轮的残留必须清干净：否则第一次 poll 会直接读到上次的 done，
        # 把旧结果当成本次采集（真机上表现为"一点就完成、记录还是旧的"）。
        for stale in (self.state_path, self.stop_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise AzurCaptureJobError(f"清理残留失败 {stale}：{exc}") from exc

        params = " ".join([
            _quote(script),
            "--out", _quote(self.state_path),
            "--stop-file", _quote(self.stop_path),
            "--timeout", f"{self.timeout:.0f}",
            "--idle-stop", f"{self.idle_stop:.0f}",
        ])
        code = self._launcher(self._python, params, str(script.parent))
        if code <= 32:
            raise AzurCaptureJobError(
                f"提权启动失败（ShellExecuteW 返回 {code}）。"
                "通常是取消了 UAC 提示，或被安全策略拦截。"
            )
        self._started_at = time.monotonic()
        self._launched = True
        LOGGER.info(
            "[蓝色星原抽卡] 已拉起提权采集：timeout=%.0fs idle=%.0fs state=%s",
            self.timeout, self.idle_stop, self.state_path,
        )

    def request_stop(self) -> None:
        """请求子进程收尾（创建停止标志文件）。

        子进程只在「相位还是 capturing」时才看这个文件，所以重复调用、
        在已结束之后调用都无害——不抛异常，调用方不必判状态。
        """
        if not self._launched:
            return
        try:
            self.stop_path.write_text("stop", encoding="utf-8")
            ensure_owner_full_control(self.stop_path)
        except OSError as exc:
            LOGGER.warning("[蓝色星原抽卡] 写停止标志失败：%s", exc)
            return
        LOGGER.info("[蓝色星原抽卡] 已请求停止采集")

    def poll(self) -> JobProgress:
        """读一次状态文件，返回当前进度。

        防呆：启动后 ``LAUNCH_TIMEOUT`` 秒内还没有状态文件，判失败——正常
        情况子进程 1~2 秒就会写出 ``phase=starting``。
        """
        if not self._launched:
            return JobProgress(running=False, phase="not_started", error="采集未启动")
        state = _read_state(self.state_path)
        self._last = state or self._last
        phase = str(state.get("phase") or "")

        if not state:
            if time.monotonic() - self._started_at > LAUNCH_TIMEOUT:
                return JobProgress(
                    running=False, phase="no_state",
                    error="提权进程未响应（未写出状态文件），可能被安全软件拦截",
                )
            return JobProgress(running=True, phase="launching")

        progress = JobProgress(
            running=phase not in TERMINAL_PHASES,
            phase=phase,
            segments=int(state.get("segments_seen") or 0),
            messages=int(state.get("messages") or 0),
            records=int(state.get("records") or 0),
            error=str(state.get("error") or ""),
        )
        if not progress.running:
            progress.result = state
        return progress

    def wait(self, poll_interval: float = 0.5, stop_check: Optional[Callable[[], bool]] = None) -> JobProgress:
        """阻塞轮询到终态（CLI/无 UI 场景用；GUI 走 ``poll`` 自己驱动 QTimer）。

        ``stop_check`` 为真时请求子进程停止并继续等到它真正收尾——直接 return
        会把还在跑的子进程丢在后台，下次启动又要清残留。
        """
        stop_sent = False
        while True:
            progress = self.poll()
            if not progress.running:
                return progress
            if stop_check is not None and not stop_sent and stop_check():
                self.request_stop()
                stop_sent = True
            time.sleep(poll_interval)


# ── 结果 → 入库 ──────────────────────────────────────────────────


def resolve_uid(records: List[GachaRecord], fallback: str = "") -> str:
    """从采集结果里定出 uid（记录自带 player_id 优先）。

    直接委托给 ``azur_promilia_sync.resolve_record_uid``，避免两处口径漂移。
    """
    return resolve_record_uid(records, fallback)


def rows_path_for(state_path: Path) -> Path:
    """全量行文件路径（与 tools/azur_capture_elevated.py 的命名一致）。"""
    return state_path.with_suffix(ROWS_SUFFIX)


def load_rows(result: Dict[str, Any], uid: str) -> List[Dict[str, Any]]:
    """读回全量可入库行。

    三级来源，按可信度挑选：
    1. 状态文件里的 ``rows_file``（子进程收尾时写的 JSONL，全量）
    2. ``rows_preview``（最多 200 行，旧版子进程/JSONL 写失败时的退化路径）
    3. ``records`` 原始记录字典（最早期形态）

    JSONL 逐行解析：坏行只跳过并计数，不让一行脏数据毁掉整次导入。
    """
    rows: List[Dict[str, Any]] = []
    rows_file = str(result.get("rows_file") or "")
    if rows_file:
        rows = _read_rows_jsonl(Path(rows_file), uid)
        if rows:
            return rows
    return rows_from_result(result, uid)


def _read_rows_jsonl(path: Path, uid: str) -> List[Dict[str, Any]]:
    """读 JSONL 行文件；不存在/不可读返回空表（调用方走退化路径）。"""
    try:
        content = path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError, UnicodeDecodeError) as exc:
        LOGGER.warning("[蓝色星原抽卡] 读取行文件失败 %s：%s", path, exc)
        return []
    rows: List[Dict[str, Any]] = []
    bad = 0
    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            bad += 1
            continue
        if not isinstance(item, dict) or not str(item.get("record_id") or "").strip():
            bad += 1
            continue
        row = dict(item)
        row["uid"] = str(uid or row.get("uid") or "")
        rows.append(row)
    if bad:
        LOGGER.warning("[蓝色星原抽卡] 行文件 %s 有 %d 行无法解析，已跳过", path, bad)
    return rows


def rows_from_result(result: Dict[str, Any], uid: str) -> List[Dict[str, Any]]:
    """把状态文件里的 ``rows_preview`` 还原成可入库的行（退化路径）。

    子进程只写最多 200 行预览（状态文件每 0.5 秒整份重写，全量会拖垮磁盘）。
    这里**不重算**，只做形态校验：缺 ``record_id`` 的行直接丢弃。
    """
    preview = result.get("rows_preview") or []
    if not isinstance(preview, list):
        return []
    rows: List[Dict[str, Any]] = []
    dropped = 0
    for item in preview:
        if not isinstance(item, dict) or not str(item.get("record_id") or "").strip():
            dropped += 1
            continue
        row = dict(item)
        row["uid"] = str(uid or row.get("uid") or "")
        rows.append(row)
    total = int(result.get("rows") or 0)
    if total > len(rows):
        LOGGER.warning(
            "[蓝色星原抽卡] 只取回 %d/%d 行（预览上限或行文件缺失），超出部分需重新采集",
            len(rows), total,
        )
    if dropped:
        LOGGER.warning("[蓝色星原抽卡] 预览中 %d 行缺 record_id，已丢弃", dropped)
    return rows


@dataclass
class ImportOutcome:
    """一次入库的结果摘要（供 toast 与日志）。"""

    uid: str
    total: int = 0
    inserted: int = 0
    updated: int = 0
    summary: Dict[str, Any] = field(default_factory=dict)
    imported: bool = False
    message: str = ""


def import_capture_result(db, result: Dict[str, Any], uid: str, source: str = "") -> ImportOutcome:
    """把一次采集结果写进 ``gacha_*`` 表。

    失败模式：
    - 没有 uid → 不写库，返回 ``imported=False`` + 可读原因（**绝不造 uid**）
    - 没有可入库的行 → 同上，原因写清是"没抓到记录"还是"行结构不对"
    - 数据库异常向上抛：这类问题必须让用户看见，不能静默当成"没数据"

    幂等：``record_id`` 有 UNIQUE(game_code, uid, record_id) 兜底，同一份
    采集重复导入只会更新、不会翻倍。
    """
    uid = str(uid or "")
    rows = load_rows(result, uid)
    if not rows:
        records = result.get("records")
        if isinstance(records, list) and records:
            try:
                rows = build_rows(
                    [_record_from_dict(item) for item in records if isinstance(item, dict)],
                    uid,
                )
            except Exception as exc:  # noqa: BLE001 - 结果结构不可信，按失败汇报
                return ImportOutcome(uid=uid, message=f"采集结果无法解析：{exc}")
    if not uid:
        # 状态文件没带 uid 时（旧版提权脚本）从行里反查：行是入库的最终依据，
        # 比"猜一个"可靠。仍然没有就拒写。
        uid = next((str(row.get("uid") or "") for row in rows if row.get("uid")), "")
    if not uid:
        return ImportOutcome(
            uid="", message="采集结果里没有玩家 ID，无法确定入库账号——请重采或手工填 uid",
        )
    for row in rows:
        row["uid"] = uid
    if not rows:
        captured = int(result.get("records") or 0)
        if captured == 0:
            return ImportOutcome(
                uid=uid,
                message=(
                    "这次没抓到抽卡记录（KCP 载荷未解密，或没打开记录页）。"
                    "提权抓包解不了密，请改用 OCR 读屏采集或导入悠悠 data.json"
                ),
            )
        return ImportOutcome(uid=uid, message="采集结果结构不完整，无法入库")

    import_id = db.start_gacha_import({
        "game_code": GAME_CODE,
        "uid": uid,
        "source_path": source or str(result.get("out") or "kcp_capture"),
        "source_hash": "",
        "uigf_version": "",
        "export_app": "AzurPromilia KCP capture",
        "export_app_version": "",
        "export_timestamp": "",
        "lang": "zh-cn",
        "timezone": "UTC+8",
        "total_records": len(rows),
        "notes": "本地 KCP 旁路采集（WinDivert）",
    })
    stats = db.upsert_gacha_records(GAME_CODE, uid, import_id, rows)
    summary = summarize(rows)
    LOGGER.info(
        "[蓝色星原抽卡] 入库完成：uid=%s rows=%d inserted=%d updated=%d pools=%s",
        uid, stats["total_count"], stats["inserted_count"], stats["updated_count"],
        summary.get("pools"),
    )
    return ImportOutcome(
        uid=uid,
        total=int(stats["total_count"]),
        inserted=int(stats["inserted_count"]),
        updated=int(stats["updated_count"]),
        summary=summary,
        imported=True,
        message=(
            f"蓝色星原抽卡入库完成：共 {stats['total_count']} 条"
            f"（新增 {stats['inserted_count']}，更新 {stats['updated_count']}）"
        ),
    )


def _record_from_dict(item: Dict[str, Any]) -> GachaRecord:
    """把 JSON 里的记录字典还原成 :class:`GachaRecord`。

    ``raw`` 原样带回来：出处标记（``source``：kcp_capture / ocr）在里面，
    落库时要写进 ``raw_json`` 供追溯；丢掉它会让所有记录都被标成抓包来源。
    """
    raw = item.get("raw")
    return GachaRecord(
        pool_id=str(item.get("pool_id") or ""),
        item_type=str(item.get("item_type") or ""),
        item_id=str(item.get("item_id") or ""),
        gacha_time_raw=int(item.get("gacha_time_raw") or 0),
        record_id=str(item.get("record_id") or ""),
        item_num=int(item.get("item_num") or 1),
        category=str(item.get("category") or ""),
        player_id=str(item.get("player_id") or ""),
        raw=dict(raw) if isinstance(raw, dict) else {},
    )
