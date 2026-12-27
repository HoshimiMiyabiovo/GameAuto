"""第三方脚本「体力刷本」配置适配层。

为什么单独一层：
- 各脚本的配置格式/路径都不同，但 GameAuto 只想暴露统一的字段（刷什么、次数、
  队伍、树脂策略），QML 不应该知道某个脚本的 JSON 路径；
- 第三方配置里有大量 GameAuto 不关心的键、注释和顺序，必须只改白名单字段，
  写入前备份、原子替换；脚本在跑（或 GameAuto 正在跑该游戏任务）时拒绝写入，
  避免写坏配置 / 改完被脚本覆盖；只开着游戏不影响修改。

数据流：
    app_config.json（脚本安装路径） → adapter._resolve_files()
    → read() 返回 {game_key, fields, values, files, running}
    → QML 编辑 → write(values) → 备份 → 临时文件 → os.replace

格式：JSON 与 YAML。YAML 走 ruamel.yaml round-trip（YamlConfigAdapter），
保留注释/键顺序/行内注释，**禁止用 PyYAML dump**（会重排整份配置并丢注释）。
"""

from __future__ import annotations

import copy
import json
import logging
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ...settings.paths import CONFIG_BACKUP_DIR
from ..file_ownership import ensure_owner_full_control

LOGGER = logging.getLogger("GameAutomation.StaminaConfigs")


class ConfigError(Exception):
    """配置不存在、格式错误、校验失败或运行中拒绝写入。"""


# 伪文件名：FieldSpec.file 写它表示该字段落在 app_config.json（如 module_mode.close_game）。
# 不能把 APP_CONFIG_PATH 当普通文件读写——app_config 的所有读改写必须走 settings.manager
# 锁内入口（update_config），否则会与 GUI/后台线程的写者互相整文档覆盖（01-workflow 约定）。
APP_CONFIG_FILE = "__app_config__"

def app_section(app_config: Dict[str, Any], app_key: str) -> Dict[str, Any]:
    apps = app_config.get("apps") if isinstance(app_config, dict) else {}
    app = (apps or {}).get(app_key)
    return app if isinstance(app, dict) else {}


def script_root(app_config: Dict[str, Any], app_key: str) -> Path:
    """从 app_config 的脚本/启动器路径推导脚本根目录，不写死盘符。"""
    app = app_section(app_config, app_key)
    disc = app.get("_discovery") if isinstance(app.get("_discovery"), dict) else {}
    for value in (
        disc.get("script_exe_path"),
        app.get("script_exe_path"),
        disc.get("launcher"),
        app.get("launcher"),
    ):
        if value:
            path = Path(str(value))
            return path.parent if path.suffix else path
    raise ConfigError(f"app_config.json 中 apps.{app_key} 没有可用的脚本路径")


@dataclass(frozen=True)
class FieldSpec:
    """一个可编辑字段。path 是相对某个 JSON 文件的嵌套键路径。"""

    key: str
    label: str
    kind: str  # bool / int / str / list
    file: str
    path: Tuple[str, ...]
    help: str = ""
    min_value: Optional[int] = None
    max_value: Optional[int] = None
    allow_empty: bool = True
    options: Tuple[str, ...] = ()
    option_labels: Tuple[str, ...] = ()
    depends_on: Optional[Tuple[str, Tuple[str, ...]]] = None
    readonly: bool = False
    # 界面分组：onedragon = 一条龙任务/跑完关游戏，stamina（默认）= 刷本与体力配置。
    # 配置页按它插分组标题，字段顺序保持适配器给的原样（先一条龙后刷本）。
    group: str = "stamina"
    # 路径读不到时回给界面的默认值（如 app_config 缺省键 = 代码默认值 开）。
    # None = 沿用旧行为（读不到显示空）；注意 bool 字段读到 None 在界面显示为关。
    default: Any = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "file": self.file,
            "group": self.group,
            "help": self.help,
            "min": self.min_value,
            "max": self.max_value,
            "allow_empty": self.allow_empty,
            "options": list(self.options),
            "option_labels": list(self.option_labels),
            "depends_on": (
                {"key": self.depends_on[0], "values": list(self.depends_on[1])}
                if self.depends_on else None
            ),
            "readonly": self.readonly,
        }


def _get_path(data: Any, path: Tuple[str, ...]) -> Any:
    cur = data
    for key in path:
        if isinstance(cur, dict):
            cur = cur[key]
        elif isinstance(cur, list):
            cur = cur[int(key)]
        else:
            raise KeyError(key)
    return cur


def _set_path(data: Any, path: Tuple[str, ...], value: Any) -> None:
    cur = data
    for key in path[:-1]:
        nxt = cur[int(key)] if isinstance(cur, list) else cur[key]
        cur = nxt
    last = path[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    elif isinstance(cur, dict):
        cur[last] = value
    else:
        raise ConfigError("配置路径不是对象/数组，无法写入")


def _coerce(spec: FieldSpec, raw: Any) -> Any:
    if spec.readonly:
        raise ConfigError(f"{spec.label} 是只读字段，不能修改")
    if spec.kind == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, (int, float)) and raw in (0, 1):
            return bool(raw)
        text = str(raw).strip().lower()
        if text in ("true", "1", "yes", "on", "是"):
            return True
        if text in ("false", "0", "no", "off", "否"):
            return False
        raise ConfigError(f"{spec.label} 需要是/否")
    if spec.kind == "int":
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ConfigError(f"{spec.label} 需要整数") from None
        if spec.min_value is not None and value < spec.min_value:
            raise ConfigError(f"{spec.label} 不能小于 {spec.min_value}")
        if spec.max_value is not None and value > spec.max_value:
            raise ConfigError(f"{spec.label} 不能大于 {spec.max_value}")
        return value
    if spec.kind == "list":
        if isinstance(raw, (list, tuple)):
            items = [str(x).strip() for x in raw]
        else:
            text = str(raw or "")
            for sep in ("，", ";", "；", "\n", "|"):
                text = text.replace(sep, ",")
            items = [x.strip() for x in text.split(",")]
        items = [x for x in items if x]
        if not items and not spec.allow_empty:
            raise ConfigError(f"{spec.label} 不能为空")
        return items
    value = str(raw or "").strip()
    if not value and not spec.allow_empty:
        raise ConfigError(f"{spec.label} 不能为空")
    if value and spec.options and value not in spec.options:
        raise ConfigError(f"{spec.label} 只能是: {', '.join(spec.options)}")
    return value


class JsonConfigAdapter:
    """JSON 配置适配器基类。子类负责路径、字段和特殊写入。"""

    game_key = ""
    display_name = ""
    app_key = ""
    primary_file = ""
    # 写配置守卫（2026-12-27 起 B 口径）：只锁「脚本在跑」，只开着游戏不锁。
    # script_process_names：能按进程名直接认出的脚本本体（手工启动也能挡）；
    # game_process_names：本游戏进程名，仅用于从 app_config 推导进程名时剔除同名项
    # （如 ok-hna 的 NexusAnima.exe 同时被记成 script_process_name / 游戏进程）。
    script_process_names: Tuple[str, ...] = ()
    game_process_names: Tuple[str, ...] = ()

    def __init__(
        self,
        app_config: Optional[Dict[str, Any]] = None,
        files: Optional[Dict[str, Path]] = None,
    ):
        self.app_config = app_config or {}
        self._files = {k: Path(v) for k, v in (files or self._resolve_files()).items()}

    # ── 子类实现 ────────────────────────────────────────────────

    def _resolve_files(self) -> Dict[str, Path]:
        raise NotImplementedError

    def _fields(self, data: Dict[str, Any]) -> List[FieldSpec]:
        raise NotImplementedError

    # ── 公共能力 ────────────────────────────────────────────────

    def _app(self) -> Dict[str, Any]:
        apps = self.app_config.get("apps") if isinstance(self.app_config, dict) else {}
        app = (apps or {}).get(self.app_key)
        return app if isinstance(app, dict) else {}

    @staticmethod
    def _is_wrapper_name(name: str) -> bool:
        """外壳进程（python / cmd 等）不能按名字当脚本本体，否则任何 python 都误锁。"""
        try:
            from ...settings.discovery import WRAPPER_PROCESS_NAMES
        except Exception:
            WRAPPER_PROCESS_NAMES = frozenset({"cmd.exe", "python.exe", "pythonw.exe"})
        return name.lower() in WRAPPER_PROCESS_NAMES

    def _game_process_names(self) -> Tuple[str, ...]:
        app = self._app()
        disc = app.get("_discovery") if isinstance(app.get("_discovery"), dict) else {}
        game_cfg = app.get("game") if isinstance(app.get("game"), dict) else {}
        names: set[str] = {Path(str(n)).name.lower() for n in self.game_process_names if n}
        for container in (app, disc):
            for key in ("game_process_name", "game_exe_path"):
                value = container.get(key)
                if value and (key == "game_process_name" or str(value).lower().endswith(".exe")):
                    names.add(Path(str(value)).name.lower())
        if game_cfg.get("process_name"):
            names.add(Path(str(game_cfg.get("process_name"))).name.lower())
        return tuple(sorted(n for n in names if n and not self._is_wrapper_name(n)))

    def _script_process_names(self) -> Tuple[str, ...]:
        """可由进程名直接认出的脚本本体（不含游戏/启动器/外壳进程）。"""
        app = self._app()
        disc = app.get("_discovery") if isinstance(app.get("_discovery"), dict) else {}
        game_names = set(self._game_process_names())
        names: set[str] = {Path(str(n)).name.lower() for n in self.script_process_names if n}
        for container in (app, disc):
            value = container.get("script_process_name")
            if value:
                names.add(Path(str(value)).name.lower())
            value = container.get("script_exe_path")
            if value and str(value).lower().endswith(".exe"):
                names.add(Path(str(value)).name.lower())
        for opt in app.get("launcher_options") or []:
            if not isinstance(opt, dict):
                continue
            value = opt.get("script_process_name")
            if value:
                names.add(Path(str(value)).name.lower())
            value = opt.get("launcher")
            if value and str(value).lower().endswith(".exe"):
                names.add(Path(str(value)).name.lower())
        # app 级 launcher 不参与：它可能是官方启动器 stub（Launcher.exe），开着不该锁
        return tuple(
            sorted(n for n in names if n and n not in game_names and not self._is_wrapper_name(n))
        )

    def running_reason(self) -> str:
        """脚本在跑（或 GameAuto 正在跑该游戏任务）返回原因；只开着游戏返回空串。"""
        # ① GameAuto 任务运行状态 + 本轮亲手拉起的脚本/runner 进程（覆盖 python 脚本）
        try:
            from ..script_activity import busy_reason

            reason = busy_reason(self.app_key)
            if reason:
                return reason
        except Exception as exc:
            LOGGER.debug("[刷本配置] 查询运行时任务状态失败（继续按进程名检查）: %s", exc)
        # ② 手工在 GameAuto 之外启动、且能按名字认出的脚本本体
        wanted = set(self._script_process_names())
        if not wanted:
            return ""
        try:
            import psutil

            for proc in psutil.process_iter(["name"]):
                name = str((proc.info or {}).get("name") or "").lower()
                if name and name in wanted:
                    return f"{name} 正在运行，请先关闭脚本再改配置"
        except Exception as exc:
            LOGGER.debug("[刷本配置] 检查进程失败（按未运行处理）: %s", exc)
        return ""

    def _read_files(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for key, path in self._files.items():
            if not path.is_file():
                raise ConfigError(f"配置文件不存在: {path}")
            try:
                out[key] = json.loads(path.read_text(encoding="utf-8-sig"))
            except Exception as exc:
                raise ConfigError(f"读取 {path.name} 失败: {exc}") from exc
        return out

    @staticmethod
    def _prune_backups(dest_dir: Path, keep: int = 50) -> None:
        """按数量留顶备份（审计 P2-11）：每份 45KB 级低频写入，仅防以年计累积。"""
        try:
            baks = sorted(dest_dir.glob("*.bak"), key=lambda f: f.stat().st_mtime, reverse=True)
            for old in baks[keep:]:
                old.unlink(missing_ok=True)
        except OSError:
            pass  # 清理失败不影响主流程（备份本体已写成功）

    def _backup(self, path: Path) -> str:
        try:
            dest_dir = CONFIG_BACKUP_DIR / self.game_key
            dest_dir.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            dest = dest_dir / f"{path.name}.{stamp}.bak"
            shutil.copy2(path, dest)
            ensure_owner_full_control(dest)
            self._prune_backups(dest_dir)
            LOGGER.info("[刷本配置] 已备份 %s → %s", path, dest)
            return str(dest)
        except Exception as exc:
            raise ConfigError(f"备份 {path.name} 失败，已中止写入: {exc}") from exc

    def _write_json(self, path: Path, data: Any) -> None:
        try:
            text = json.dumps(data, ensure_ascii=False, indent=2)
            if path.read_text(encoding="utf-8-sig").endswith("\n"):
                text += "\n"
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
            ensure_owner_full_control(path)
        except Exception as exc:
            raise ConfigError(f"写入 {path.name} 失败: {exc}") from exc

    def _write_file(self, path: Path, data: Any) -> None:
        """按文件格式落盘；YAML 适配器覆盖为保留注释的 ruamel 写回。"""
        self._write_json(path, data)

    def _apply(self, data: Dict[str, Any], spec: FieldSpec, value: Any) -> None:
        """默认按 path 写入；特殊字段（如列表成员开关）由子类覆盖。"""
        _set_path(data[spec.file], spec.path, value)

    def _read_value(self, data: Dict[str, Any], spec: FieldSpec) -> Any:
        """默认按 path 读取；特殊字段由子类覆盖。"""
        return _get_path(data[spec.file], spec.path)

    def _load_data(self) -> Dict[str, Any]:
        """读取全部落点文件，并把 app_config 快照以 APP_CONFIG_FILE 键注入。

        注入的是 self.app_config 的深拷贝：`_fields(data)` / `_read_value` 按
        `data[spec.file]` 统一取值，不想为 app_config 字段另开一套读取接口。
        """
        data = self._read_files()
        data[APP_CONFIG_FILE] = copy.deepcopy(self.app_config) if isinstance(self.app_config, dict) else {}
        return data

    def read(self) -> Dict[str, Any]:
        data = self._load_data()
        specs = self._fields(data)
        values: Dict[str, Any] = {}
        for spec in specs:
            try:
                values[spec.key] = self._read_value(data, spec)
            except Exception:
                # 缺键/类型不符：回落到字段声明的默认值（None = 旧行为显示空）
                values[spec.key] = spec.default
        return {
            "game_key": self.game_key,
            "display_name": self.display_name,
            "app_key": self.app_key,
            "files": {k: str(v) for k, v in self._files.items()},
            "primary_file": str(self._files.get(self.primary_file, "")),
            "fields": [spec.to_dict() for spec in specs],
            "values": values,
            "running": self.running_reason(),
        }

    def write(self, values: Dict[str, Any]) -> Dict[str, Any]:
        reason = self.running_reason()
        if reason:
            raise ConfigError(reason)
        data = self._load_data()
        specs = {spec.key: spec for spec in self._fields(data)}
        unknown = [key for key in values if key not in specs]
        if unknown:
            raise ConfigError("不支持的字段: " + ", ".join(unknown))
        changed: Dict[str, int] = {}
        app_changes: List[Tuple[FieldSpec, Any]] = []
        for key, raw in values.items():
            spec = specs[key]
            value = _coerce(spec, raw)
            if spec.file == APP_CONFIG_FILE:
                # app_config.json 不在这里落盘：攒起来走 manager.update_config 锁内写
                app_changes.append((spec, value))
                continue
            try:
                self._apply(data, spec, value)
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise ConfigError(f"{spec.label} 写入失败: {exc}") from exc
            changed[spec.file] = changed.get(spec.file, 0) + 1
        backups = []
        for file_key in changed:
            path = self._files[file_key]
            backups.append(self._backup(path))
            self._write_file(path, data[file_key])
        if app_changes:
            from ...settings import manager as cfg_manager

            def _mut(root_cfg: Dict[str, Any]) -> None:
                scratch = {APP_CONFIG_FILE: root_cfg}
                for spec, value in app_changes:
                    try:
                        self._apply(scratch, spec, value)
                    except (KeyError, IndexError, TypeError, ValueError) as exc:
                        # 抛 ConfigError 会被 update_config 传播：本次整份不落盘
                        raise ConfigError(f"{spec.label} 写入失败: {exc}") from exc

            cfg_manager.update_config(_mut)
            changed[APP_CONFIG_FILE] = len(app_changes)
        message = f"已保存 {sum(changed.values())} 项"
        LOGGER.info("[刷本配置] %s %s，备份: %s", self.display_name, message, backups)
        return {"ok": True, "message": message, "backups": backups}

    def primary_path(self) -> Optional[Path]:
        path = self._files.get(self.primary_file)
        return path if path else next(iter(self._files.values()), None)
