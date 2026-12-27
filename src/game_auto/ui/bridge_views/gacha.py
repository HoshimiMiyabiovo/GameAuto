"""抽卡分析 / 各游戏专项页 / 凭据 / WebUI 设置。"""

import json
import threading
import time
import webbrowser
from typing import Any, ClassVar, Dict, Optional

from PySide6.QtCore import QTimer, Slot

from ...settings.paths import CACHE_DIR, ENDFIELD_SKLAND_CACHE, NTE_PROFILE_CACHE, WUWA_DAILY_CACHE
from ...services.file_ownership import ensure_owner_full_control
from .common import logger

# 终末地森空岛 / 鸣潮库街区缓存新鲜度窗口（秒）
ENDFIELD_SKLAND_TTL = 300
WUWA_DAILY_TTL = 300
# 异环游戏名片的缓存新鲜度窗口（秒）：一次刷新要打 8 个 H5 接口，
# 名片数据本身是官方 0 点快照、变化慢，窗口放宽到 10 分钟（手动刷新不受限）。
NTE_PROFILE_TTL = 600


class GachaView:
    """抽卡导入分析、终末地/鸣潮/暖暖专项页、凭据与 WebUI 账号。"""
    # ── Gacha slots ──

    _GACHA_GAME_MAP: ClassVar[Dict[str, str]] = {
        "原神": "hk4e",
        "星穹铁道": "hkrpg",
        "绝区零": "nap",
    }

    @Slot(str)
    def importGachaFile(self, file_path: str):
        """导入 UIGF JSON 文件。"""
        if not file_path:
            self._request_toast("请先选择文件", "#b04b44")
            return
        threading.Thread(
            target=self._import_gacha_backend,
            args=(file_path,),
            daemon=True,
        ).start()

    @Slot(str, str)
    def importHoyogachaDb(self, db_path: str, game_label: str):
        """从 HoYo.Gacha 本地数据库直接导入（v1/旧版双兼容）。
        game_label: 当前选中的游戏（"原神"/"星穹铁道"/"绝区零"），用于导入后刷新对应账号列表。
        """
        if not db_path:
            self._request_toast("请先选择 HoYo.Gacha 数据库文件", "#b04b44")
            return
        threading.Thread(
            target=self._import_hoyogacha_db_backend,
            args=(db_path, game_label or ""),
            daemon=True,
        ).start()

    @Slot(str)
    def loadGachaHub(self, game_code: str):
        """统一抽卡页：加载指定游戏账号并展示默认 UID。"""
        threading.Thread(
            target=self._load_gacha_hub_backend,
            args=(game_code or "hk4e", ""),
            daemon=True,
        ).start()

    @Slot(str, str)
    def loadGachaHubAnalysis(self, game_code: str, uid: str):
        """统一抽卡页：切换 UID 后重新装配。"""
        threading.Thread(
            target=self._load_gacha_hub_backend,
            args=(game_code or "hk4e", uid or ""),
            daemon=True,
        ).start()

    @Slot(str, str, str)
    def loadGachaRecords(self, game_code: str, uid: str, pool_name: str):
        """统一抽卡页：加载出金明细（弹窗用，time 倒序）。"""
        threading.Thread(
            target=self._load_gacha_records_backend,
            args=(game_code or "hk4e", uid or "", pool_name or ""),
            daemon=True,
        ).start()

    @Slot(str)
    def importNteGacha(self, file_path: str):
        """导入异环 NTE_Gacha_Exporter 导出的 JSON。"""
        if not file_path:
            self._request_toast("请先选择异环抽卡 JSON 文件", "#b04b44")
            return
        threading.Thread(
            target=self._import_nte_gacha_backend,
            args=(file_path,),
            daemon=True,
        ).start()

    @Slot(str)
    def importAzurYoyo(self, file_path: str):
        """手动导入外部悠悠采集器导出的 data.json（只读文件，不上传）。"""
        if not file_path:
            self._request_toast("请选择悠悠采集器导出的 data.json", "#b04b44")
            return
        threading.Thread(
            target=self._import_azur_yoyo_backend,
            args=(file_path,),
            daemon=True,
        ).start()

    @Slot(str)
    def syncHoyoGacha(self, game_code: str):
        """从游戏 webCaches 同步米哈游抽卡记录。"""
        threading.Thread(
            target=self._sync_hoyo_gacha_backend,
            args=(game_code or "hk4e",),
            daemon=True,
        ).start()

    @Slot()
    def syncWuwaGacha(self):
        """从鸣潮客户端日志 / 手动分享链接同步抽卡记录。"""
        threading.Thread(target=self._sync_wuwa_gacha_backend, daemon=True).start()

    @Slot()
    def syncEndfieldGachaAuto(self):
        """从终末地 HGWebview.log 自动读取 u8_token 并同步。"""
        threading.Thread(target=self._sync_endfield_gacha_auto_backend, daemon=True).start()

    @Slot()
    def syncNteGachaOnline(self):
        """塔吉多官方接口在线同步异环抽卡（聚合 + 稀有明细，凭据复用签到段）。"""
        threading.Thread(target=self._sync_nte_gacha_online_backend, daemon=True).start()

    @Slot()
    def startAzurGachaCapture(self):
        """已停用的蓝色星原提权抓包入口（保留槽位给旧调用明确提示）。

        2026-12-27：KCP 载荷是 AES-GCM 密文，抓包链路没有解密层，记录永远是 0 条，
        旧实现还要等满 600 秒超时才收尾。这里不再拉起提权子进程，直接引导到现行
        取数路径（OCR 读屏 / 悠悠 data.json 导入）。
        """
        self._request_toast(
            "蓝色星原提权抓包解不了 KCP 密文（永远 0 条记录），已停用；"
            "请改用「OCR 读屏采集」或「导入悠悠 data.json」",
            "#b66f1f",
        )

    @Slot()
    def startAzurGachaOcr(self):
        """蓝色星原：OCR 读屏采集抽卡历史（普通权限，无需 UAC）。

        现行主路径：提权抓包解不了 KCP 密文，OCR 慢但确定。
        槽位立即返回，后台线程跑「认页面 → 逐屏解析 → 翻到底 → 入库」，
        进度走 ``azurGachaOcr`` 事件。

        前提：游戏已打开抽卡记录页（本槽位不负责导航）。
        """
        if getattr(self, "_azur_ocr_running", False):
            self._request_toast("OCR 采集已在进行中", "#b66f1f")
            return
        try:
            from ...gacha.hub import _account_rows

            accounts = _account_rows(self._get_preference_db(), "azur_promilia")
        except Exception as exc:  # noqa: BLE001 - 账号列表取不到就按"未配置"提示
            logger.warning("[Bridge] 蓝色星原 OCR 采集读取账号失败: %s", exc)
            accounts = []
        uid = str((accounts[0].get("uid") if accounts else "") or "")
        if not uid:
            # OCR 读不到 player_id，没有 uid 就无法确定入库账号。
            self._request_toast("请先导入悠悠 data.json 建立账号（自动带 uid），再跑 OCR 采集", "#b66f1f")
            return
        self._azur_ocr_running = True
        threading.Thread(
            target=self._run_azur_ocr_collect,
            args=(uid,),
            name="AzurGachaOcr",
            daemon=True,
        ).start()
        self.emit_event("azur_gacha_ocr", payload={"running": True, "uid": uid})
        self._request_toast("OCR 采集中：正在识别抽卡记录页并翻页", "#295d86")

    def _run_azur_ocr_collect(self, uid: str):
        """后台跑 OCR 采集；结果用事件回主线程。"""
        try:
            from ...runtime.azur_promilia_launcher import _iter_game_windows
            from ...runtime.azur_promilia_ocr_collect import collect_and_import

            windows = _iter_game_windows() or []
            if not windows:
                self.emit_event(
                    "azur_gacha_ocr",
                    payload={"running": False, "error": "没找到蓝色星原窗口，请先启动游戏"},
                )
                self._request_toast("没找到蓝色星原窗口", "#b04b44")
                self._azur_ocr_running = False
                return
            # _iter_game_windows 返回 (hwnd, pid, w, h)，按面积降序
            hwnd = int(windows[0][0])
            outcome = collect_and_import(
                hwnd,
                uid=uid,
                db=self._get_preference_db(),
                stop_check=lambda: bool(getattr(self, "_azur_ocr_cancel", False)),
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("[Bridge] 蓝色星原 OCR 采集失败")
            self.emit_event(
                "azur_gacha_ocr",
                payload={"running": False, "error": f"OCR 采集失败: {exc}"},
            )
            self._request_toast(f"OCR 采集失败: {exc}", "#b04b44")
            self._azur_ocr_running = False
            return
        self._azur_ocr_running = False
        self._azur_ocr_cancel = False
        ok = bool(outcome.get("ok"))
        self.emit_event(
            "azur_gacha_ocr",
            payload={
                "running": False,
                "ok": ok,
                "error": "" if ok else str(outcome.get("error") or ""),
                "total": int(outcome.get("total") or 0),
                "inserted": int(outcome.get("inserted") or 0),
                "updated": int(outcome.get("updated") or 0),
                "pages": int(outcome.get("pages") or 0),
            },
        )
        message = str(outcome.get("message") or outcome.get("error") or "")
        self._request_toast(message or "OCR 采集结束", "#2f7d4a" if ok else "#b04b44")
        if ok:
            self.loadGachaHub("azur_promilia")

    @Slot()
    def stopAzurGachaCapture(self):
        """已停用入口的兼容槽位：没有可停止的提权进程，不做事。"""

    # ── 蓝色星原外部悠悠采集器（自备 exe，不提供下载） ──────────────

    @Slot(result=str)
    def getAzurYoyoState(self) -> str:
        """外部悠悠采集器状态 JSON（开关/路径/进度轮询用）。"""
        try:
            from ...gacha.azur_promilia_yoyo_runner import AzurYoyoError, validate_exe
            from ...settings import manager as cm

            exe_path = str((cm.get_azur_yoyo_config() or {}).get("exe_path") or "")
            installed = False
            if exe_path:
                try:
                    validate_exe(exe_path)
                    installed = True
                except AzurYoyoError:
                    installed = False
            runner = getattr(self, "_azur_yoyo_runner", None)
            return json.dumps({
                "exe_path": exe_path,
                "installed": installed,
                "running": bool(runner is not None and runner.running),
                "busy": bool(getattr(self, "_azur_yoyo_busy", False)),
                "message": str(getattr(self, "_azur_yoyo_message", "") or ""),
            }, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001 - 状态查询失败不该打穿 QML
            logger.warning("[Bridge] 读取蓝色星原悠悠采集器状态失败: %s", exc)
            return json.dumps({"running": False, "busy": False, "installed": False,
                               "error": str(exc)}, ensure_ascii=False)

    @Slot(str, result=bool)
    def setAzurYoyoExe(self, file_path: str) -> bool:
        """保存用户自备的悠悠采集器 exe 路径（不下载、不校验来源）。"""
        try:
            from ...gacha.azur_promilia_yoyo_runner import validate_exe
            from ...settings import manager as cm

            runner = getattr(self, "_azur_yoyo_runner", None)
            if runner is not None and runner.running:
                self._request_toast("请先停止当前悠悠采集器再更换程序", "#b66f1f")
                return False
            exe = validate_exe(file_path)
            cm.update_azur_yoyo_config({"exe_path": str(exe)})
            self._azur_yoyo_message = ""
            logger.info("[Bridge] 蓝色星原悠悠采集器路径已保存")
            self._request_toast("已保存悠悠采集器程序（本程序不提供下载）", "#3b7d3b")
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Bridge] 保存蓝色星原悠悠采集器路径失败: %s", exc)
            self._request_toast(f"保存悠悠采集器程序失败：{exc}", "#b04b44")
            return False

    @Slot(bool, result=bool)
    def setAzurYoyoEnabled(self, enabled: bool) -> bool:
        """启停外部悠悠采集器；只拉起用户自己提供的 exe（不提供下载）。"""
        if getattr(self, "_azur_yoyo_busy", False):
            self._request_toast("悠悠采集器正在处理，请稍候", "#b66f1f")
            return False
        if enabled:
            if getattr(self, "_azur_yoyo_runner", None) is not None:
                self._request_toast("悠悠采集器仍在运行或收尾，请稍候", "#b66f1f")
                return False
            try:
                from ...gacha.azur_promilia_yoyo_runner import validate_exe
                from ...settings import manager as cm

                exe = validate_exe((cm.get_azur_yoyo_config() or {}).get("exe_path") or "")
            except Exception as exc:  # noqa: BLE001 - 缺程序给可读提示
                self._request_toast(str(exc), "#b66f1f")
                return False
            self._azur_yoyo_busy = True
            self._azur_yoyo_message = "正在启动悠悠采集器…"
            threading.Thread(
                target=self._start_azur_yoyo_worker,
                args=(str(exe),),
                name="AzurYoyoStart",
                daemon=True,
            ).start()
            return True
        runner = getattr(self, "_azur_yoyo_runner", None)
        if runner is None:
            return True
        stop_event = getattr(self, "_azur_yoyo_stop", None)
        if stop_event is not None:
            stop_event.set()
        self._azur_yoyo_busy = True
        self._azur_yoyo_message = "正在停止悠悠采集器…"
        threading.Thread(
            target=self._stop_azur_yoyo_worker,
            args=(runner,),
            name="AzurYoyoStop",
            daemon=True,
        ).start()
        return True

    def _start_azur_yoyo_worker(self, exe_path: str) -> None:
        """启动采集器后留在本线程监视 data.json，直到停止或进程自行退出。"""
        from ...gacha.azur_promilia_yoyo_runner import AzurYoyoRunner

        stop_event = threading.Event()
        runner = None
        try:
            runner = AzurYoyoRunner(exe_path)
            ok, message = runner.start()
            if not ok:
                self._azur_yoyo_message = message
                self._request_toast(f"悠悠采集器启动失败：{message}", "#b04b44")
                return
            self._azur_yoyo_runner = runner
            self._azur_yoyo_stop = stop_event
            self._azur_yoyo_busy = False
            self._azur_yoyo_message = "运行中：请在游戏里翻完抽卡记录页，空闲约 25 秒自动收尾"
            logger.info("[Bridge] 已拉起蓝色星原悠悠采集器: pid=%s", runner.pid)
            self._request_toast("悠悠采集器已启动：请在游戏里翻完抽卡记录页", "#295d86")
            self._monitor_azur_yoyo(runner, stop_event)
        except Exception as exc:  # noqa: BLE001 - 外挂启动失败要可读
            logger.exception("[Bridge] 启动蓝色星原悠悠采集器失败")
            self._azur_yoyo_message = f"启动失败：{exc}"
            self._request_toast(f"悠悠采集器启动失败：{exc}", "#b04b44")
        finally:
            self._azur_yoyo_busy = False
            if runner is not None and self._azur_yoyo_runner is runner and not runner.running:
                self._azur_yoyo_runner = None

    def _monitor_azur_yoyo(self, runner, stop_event) -> None:
        """轮询 data.json（稳定两轮）→ 自动导入；采集器自行退出后收尾。"""
        exit_checks = 0
        while not stop_event.is_set():
            data_path = runner.poll_new_data()
            if data_path is not None:
                self._auto_import_azur_yoyo_data(runner, data_path)
                continue
            if runner.running:
                exit_checks = 0
            else:
                exit_checks += 1
                if exit_checks >= 3:
                    break
            stop_event.wait(0.8)
        if stop_event.is_set():
            return
        if self._azur_yoyo_runner is runner:
            self._azur_yoyo_runner = None
        if getattr(self, "_azur_yoyo_stop", None) is stop_event:
            self._azur_yoyo_stop = None
        if str(getattr(self, "_azur_yoyo_message", "")).startswith("运行中"):
            self._azur_yoyo_message = "采集器已结束；未发现新的 data.json"

    def _auto_import_azur_yoyo_data(self, runner, data_path) -> None:
        """把采集器新写出的 data.json 入库；失败只提示不重试（防半截文件刷屏）。"""
        try:
            from ...gacha.azur_promilia_yoyo import import_yoyo_file

            db = self._get_preference_db()
            uid, stats, total = import_yoyo_file(db, str(data_path))
        except Exception as exc:  # noqa: BLE001 - 坏文件不重试、要把原因显示出来
            runner.mark_data_handled(data_path)
            logger.warning("[Bridge] 蓝色星原悠悠 data.json 自动导入失败: %s", exc)
            self._azur_yoyo_message = f"自动导入失败：{exc}"
            self._request_toast(f"悠悠 data.json 自动导入失败：{exc}", "#b04b44")
            return
        runner.mark_data_handled(data_path)
        message = (
            f"悠悠 data.json 已自动导入：共 {total} 条，"
            f"新增 {stats['inserted_count']}，更新 {stats['updated_count']}"
        )
        logger.info(
            "[Bridge] 蓝色星原悠悠采集器自动导入完成: uid=%s total=%d inserted=%d updated=%d",
            uid, total, stats["inserted_count"], stats["updated_count"],
        )
        self._azur_yoyo_message = message
        self._request_toast(message, "#2f7d4a")
        self.loadGachaHub("azur_promilia")

    def _stop_azur_yoyo_worker(self, runner) -> None:
        try:
            ok, message = runner.stop()
        except Exception as exc:  # noqa: BLE001
            ok, message = False, str(exc)
        finally:
            if self._azur_yoyo_runner is runner:
                self._azur_yoyo_runner = None
            self._azur_yoyo_stop = None
            self._azur_yoyo_busy = False
        if ok:
            self._azur_yoyo_message = "已停止"
            self._request_toast("悠悠采集器已停止", "#3b7d3b")
        else:
            self._azur_yoyo_message = message
            self._request_toast(message, "#b66f1f")

    @Slot()
    def loadWuwaGacha(self):
        """加载鸣潮抽卡数据（从数据库）。"""
        threading.Thread(target=self._load_wuwa_gacha_backend, daemon=True).start()

    @Slot()
    def refreshWuwaDaily(self):
        """拉取鸣潮库街区每日数据（体力/活跃度/周本/深塔等）。"""
        threading.Thread(target=self._load_wuwa_daily_backend, daemon=True).start()

    @Slot()
    def loadWuwaDailyCache(self):
        """视图进入时调用：有缓存先即时展示，缺失/过期才后台刷新。

        与终末地森空岛同套机制：切页面/重启 app 都能立刻看到上次结果，
        仅在缓存超过 TTL（默认 5 分钟）或根本没有缓存时才打网络。
        """
        cache = self._wuwa_daily_cache
        if cache is not None:
            try:
                emitted = dict(cache["payload"])
                emitted["cached_at"] = cache.get("fetched_at")
                self.wuwaDailyChanged.emit(json.dumps(emitted, ensure_ascii=False))
            except Exception as exc:  # noqa: BLE001
                logger.debug("[Bridge] 推送鸣潮日报缓存失败: %s", exc)
        if self._wuwa_daily_needs_refresh():
            self._wuwa_daily_refreshing = True
            threading.Thread(target=self._load_wuwa_daily_backend, daemon=True).start()

    def _wuwa_daily_needs_refresh(self) -> bool:
        """缓存是否过期/缺失，需要后台刷新（已在进行中则返回 False）。"""
        if self._wuwa_daily_refreshing:
            return False
        cache = self._wuwa_daily_cache
        if cache is None:
            return True
        fetched_at = float(cache.get("fetched_at", 0) or 0)
        return (time.time() - fetched_at) > WUWA_DAILY_TTL

    def _load_wuwa_daily_cache(self) -> None:
        """从磁盘读入上次库街区每日数据（结构：{fetched_at, payload}）。"""
        try:
            p = WUWA_DAILY_CACHE
            if p.exists():
                obj = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and "payload" in obj:
                    self._wuwa_daily_cache = obj
        except Exception:  # noqa: BLE001 - 损坏的缓存直接忽略
            self._wuwa_daily_cache = None

    def _save_wuwa_daily_cache(self, payload: Dict[str, Any]) -> None:
        """写入磁盘缓存（仅成功结果会调用，失败保留旧缓存）。"""
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            obj = {"fetched_at": time.time(), "payload": payload}
            WUWA_DAILY_CACHE.write_text(
                json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            ensure_owner_full_control(WUWA_DAILY_CACHE)
            self._wuwa_daily_cache = obj
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Bridge] 鸣潮库街区缓存写入失败: %s", exc)

    @Slot(str)
    def importWuwaGachaFromJson(self, file_paths_json: str):
        """从 WutheringWavesTool 的 pool.json 导入抽卡记录（支持多文件合并去重）。

        Args:
            file_paths_json: JSON 数组字符串，例如 '["path1.json", "path2.json"]'
                            也兼容单路径字符串。
        """
        threading.Thread(
            target=self._import_wuwa_gacha_from_json_backend,
            args=(file_paths_json,),
            daemon=True,
        ).start()

    @Slot(str)
    def importEndfieldGacha(self, file_path: str):
        """从文件加载终末地抽卡数据并分析。"""
        if not file_path:
            self._request_toast("请先选择文件", "#b04b44")
            return
        threading.Thread(
            target=self._load_endfield_gacha_backend,
            args=(file_path,),
            daemon=True,
        ).start()

    @Slot()
    def fetchEndfieldGachaByToken(self):
        """用 user 提供的 token 直接从终末地官方接口拉取抽卡记录。

        参考 https://github.com/bhaoo/endfield-gacha 的协议：
        1. token + uid → OAuth grant → auth_token
        2. auth_token + uid → u8_token_by_uid → u8Token
        3. u8Token → ef-webview.{provider}.com/api/record/{char,weapon} 分页拉取

        凭据从 app_config.json 的 endfield_gacha 块读取（由 QML
        CredentialInput 写入），日志只输出 token 长度，绝不打印明文。
        """
        threading.Thread(
            target=self._fetch_endfield_gacha_by_token_backend,
            daemon=True,
        ).start()

    # ── Credentials slots ─────────────────────────────────────────

    @Slot()
    def loadCredentials(self):
        """加载所有凭据（cookie/token/api_key 等）从 app_config.json 到 QML。"""
        threading.Thread(target=self._load_credentials_backend, daemon=True).start()

    @Slot(str, str, str)
    def saveCredential(self, category: str, key: str, value: str):
        """保存单个凭据到 app_config.json。
        category: 顶层键 (如 "mihoyo_sign", "nikki")
        key: 子键 (如 "cookie", "momo_token")，支持点分多级
        value: 字符串值
        """
        threading.Thread(
            target=self._save_credential_backend,
            args=(category, key, value),
            daemon=True,
        ).start()

    @Slot(str, str, bool)
    def saveCredentialBool(self, category: str, key: str, value: bool):
        """保存布尔型凭据/配置到 app_config.json。"""
        threading.Thread(
            target=self._save_credential_backend,
            args=(category, key, value),
            daemon=True,
        ).start()

    @Slot(str)
    def saveMihoyoDevice(self, rawText: str):
        """识别并保存米游社设备指纹字段集合（APK 参数或抓包 fp/device_id）。"""
        threading.Thread(
            target=self._save_mihoyo_device_backend,
            args=(rawText,),
            daemon=True,
        ).start()

    @Slot()
    def clearMihoyoDevice(self):
        """清除米游社设备指纹绑定。"""
        threading.Thread(
            target=self._clear_mihoyo_device_backend,
            daemon=True,
        ).start()

    @Slot()
    def openMihoyoLoginPage(self):
        """打开米游社网页登录页（Cookie 抓取前置步骤）。"""
        try:
            from ...clients.mihoyo_sign import get_login_url

            url = get_login_url("genshin")
            webbrowser.open(url)
            logger.info("[Bridge] 已打开米游社登录页: %s", url)
            self.emit_event(
                "toast",
                message="已打开米游社登录页，登录完成后点「抓取 Cookie」",
                color="#2f7d4a",
            )
        except Exception as exc:
            logger.exception("[Bridge] 打开米游社登录页失败")
            self.emit_event("toast", message=f"打开登录页失败: {exc}", color="#b04b44")

    @Slot(str)
    def fetchMihoyoCookie(self, browser: str):
        """从本机浏览器读取米游社 Cookie 并加密保存。"""
        threading.Thread(
            target=self._fetch_mihoyo_cookie_backend,
            args=(browser,),
            daemon=True,
        ).start()

    @Slot(str)
    def runMihoyoQrLogin(self, browser: str):
        """米游社 App 扫码登录（弹出二维码图片，扫码后保存 stoken Cookie）。"""
        threading.Thread(
            target=self._run_mihoyo_qr_login_backend,
            args=(browser,),
            daemon=True,
        ).start()

    @Slot(str)
    def runMihoyoSign(self, cookie: str = ""):
        """手动执行米游社签到（原神 / 星铁 / 绝区零）。

        cookie 非空时先同步保存再签到，避免 saveCredential 后台线程与签到
        线程抢配置导致用了旧 Cookie。
        """
        threading.Thread(
            target=self._run_mihoyo_sign_backend,
            args=(cookie,),
            daemon=True,
        ).start()

    @Slot(str)
    def queryEndfieldCenter(self, query_type: str):
        """终末地数据中心查询（第三方协议终端，需 api_key/framework_token）。
        query_type: note | stamina | search_chars | spaceship | achieve | gacha_records | ...
        """
        threading.Thread(
            target=self._query_endfield_center_backend,
            args=(query_type,),
            daemon=True,
        ).start()

    @Slot()
    def queryEndfieldSkland(self):
        """终末地每日数据查询（森空岛官方 API，默认方式）。

        复用「森空岛签到」卡片里已填的 token，无需额外注册
        api_key / framework_token。
        """
        # 强制刷新（按钮触发）：忽略缓存新鲜度，直接打网络
        self._endfield_skland_refreshing = True
        threading.Thread(
            target=self._query_endfield_skland_backend,
            daemon=True,
        ).start()

    @Slot()
    def loadEndfieldSklandCache(self):
        """视图进入时调用：有缓存先即时展示，缺失/过期才后台刷新。

        这样切页面/重启 app 都能立刻看到上次结果，不必每次手动查询；
        仅在缓存超过 TTL（默认 5 分钟）或根本没有缓存时才打网络。
        """
        cache = self._endfield_skland_cache
        if cache is not None:
            try:
                # 给缓存结果打上 cached_at 标记，供 UI 显示"更新于"，不写入磁盘缓存
                emitted = dict(cache["result"])
                emitted["cached_at"] = cache.get("fetched_at")
                self.endfieldQueryResultChanged.emit(
                    json.dumps(emitted, ensure_ascii=False))
            except Exception as exc:  # noqa: BLE001
                logger.debug("[Bridge] 推送终末地查询缓存失败: %s", exc)
        if self._endfield_skland_needs_refresh():
            self._endfield_skland_refreshing = True
            threading.Thread(
                target=self._query_endfield_skland_backend, daemon=True).start()

    def _endfield_skland_needs_refresh(self) -> bool:
        """缓存是否过期/缺失，需要后台刷新（已在进行中则返回 False）。"""
        if self._endfield_skland_refreshing:
            return False
        cache = self._endfield_skland_cache
        if cache is None:
            return True
        # 老版本缓存里没有 snapshot（2026-12-12 前的格式），分区面板会显示空态，
        # 这种情况不看 TTL 直接重拉一次，免得升级后头 5 分钟页面像坏了一样。
        cached_result = cache.get("result") if isinstance(cache, dict) else None
        cached_data = (cached_result or {}).get("data") if isinstance(cached_result, dict) else None
        if not (isinstance(cached_data, dict) and cached_data.get("snapshot")):
            return True
        fetched_at = float(cache.get("fetched_at", 0) or 0)
        return (time.time() - fetched_at) > ENDFIELD_SKLAND_TTL

    def _load_endfield_skland_cache(self) -> None:
        """从磁盘读入上次查询结果（结构：{fetched_at, result}）。"""
        try:
            p = ENDFIELD_SKLAND_CACHE
            if p.exists():
                obj = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and "result" in obj:
                    self._endfield_skland_cache = obj
        except Exception:  # noqa: BLE001 - 损坏的缓存直接忽略
            self._endfield_skland_cache = None

    def _save_endfield_skland_cache(self, result: Dict[str, Any]) -> None:
        """写入磁盘缓存（仅成功结果会调用，失败保留旧缓存）。"""
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            obj = {"fetched_at": time.time(), "result": result}
            ENDFIELD_SKLAND_CACHE.write_text(
                json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            ensure_owner_full_control(ENDFIELD_SKLAND_CACHE)
            self._endfield_skland_cache = obj
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Bridge] 终末地缓存写入失败: %s", exc)

    @Slot()
    def queryNteProfile(self):
        """刷新异环「游戏名片」数据（角色/探索/成就/资产/抽卡）。

        走塔吉多 H5 接口，复用签到 token + deviceid；成功后整包落缓存，
        供进页面即时展示（与终末地森空岛同套机制）。
        """
        self._nte_profile_refreshing = True
        threading.Thread(target=self._query_nte_profile_backend, daemon=True).start()

    @Slot()
    def loadNteProfileCache(self):
        """视图进入时调用：有缓存先即时展示，缺失/过期才后台刷新。"""
        cache = self._nte_profile_cache
        if isinstance(cache, dict) and isinstance(cache.get("result"), dict):
            try:
                emitted = dict(cache["result"])
                emitted["cached_at"] = cache.get("fetched_at")
                self.nteProfileChanged.emit(json.dumps(emitted, ensure_ascii=False))
            except Exception as exc:  # noqa: BLE001
                logger.debug("[Bridge] 推送异环名片缓存失败: %s", exc)
        if self._nte_profile_needs_refresh():
            self._nte_profile_refreshing = True
            threading.Thread(target=self._query_nte_profile_backend, daemon=True).start()

    def _nte_profile_needs_refresh(self) -> bool:
        if self._nte_profile_refreshing:
            return False
        cache = self._nte_profile_cache
        if not isinstance(cache, dict):
            return True
        result = cache.get("result")
        data = (result or {}).get("data") if isinstance(result, dict) else None
        if not (isinstance(data, dict) and data.get("snapshot")):
            return True
        return (time.time() - float(cache.get("fetched_at", 0) or 0)) > NTE_PROFILE_TTL

    def _load_nte_profile_cache(self) -> None:
        """从磁盘读入上次查询结果（结构：{fetched_at, result}）。"""
        try:
            p = NTE_PROFILE_CACHE
            if p.exists():
                obj = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and "result" in obj:
                    self._nte_profile_cache = obj
        except Exception:  # noqa: BLE001 - 损坏的缓存直接忽略
            self._nte_profile_cache = None

    def _save_nte_profile_cache(self, result: Dict[str, Any]) -> None:
        """写入磁盘缓存（仅成功结果会调用，失败保留旧缓存）。"""
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            obj = {"fetched_at": time.time(), "result": result}
            NTE_PROFILE_CACHE.write_text(
                json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            ensure_owner_full_control(NTE_PROFILE_CACHE)
            self._nte_profile_cache = obj
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Bridge] 异环名片缓存写入失败: %s", exc)

    @Slot()
    def queryTajiduoDaily(self):
        """查询塔吉多（异环）每日任务进度。

        复用签到用的 token + deviceid，不需要额外凭据。
        """
        threading.Thread(
            target=self._query_tajiduo_daily_backend,
            daemon=True,
        ).start()

    # ── Sign action slots (QML 按钮调用) ────────────────────────

    @Slot()
    def runSkendfieldSign(self):
        """手动触发森空岛签到（QML "执行签到" 按钮）。"""
        threading.Thread(target=self._run_skendfield_sign_backend, daemon=True).start()

    @Slot()
    def openSklandLoginPage(self):
        """打开森空岛网页登录页（浏览器抓 Token 前置步骤）。"""
        try:
            webbrowser.open("https://www.skland.com/")
            logger.info("[Bridge] 已打开森空岛登录页")
            self.emit_event(
                "toast",
                message="已打开森空岛登录页，登录后点「从浏览器抓取 Token」",
                color="#2f7d4a",
            )
        except Exception as exc:
            logger.exception("[Bridge] 打开森空岛登录页失败")
            self.emit_event("toast", message=f"打开登录页失败: {exc}", color="#b04b44")

    @Slot(str)
    def fetchSklandToken(self, browser: str):
        """从浏览器登录态提取森空岛 token（无需密码/短信/扫码风控）。"""
        threading.Thread(
            target=self._fetch_skland_token_backend,
            args=(browser,),
            daemon=True,
        ).start()

    @Slot()
    def runWuwaKujiequSign(self):
        """手动触发库街区签到（QML "执行签到" 按钮）。"""
        threading.Thread(target=self._run_wuwa_kujiequ_sign_backend, daemon=True).start()

    @Slot(str, str, bool)
    def runWuwaKujiequCodeLogin(self, phone: str, code: str, is_web: bool):
        """手机号 + 验证码登录库街区，token/did 加密入库。"""
        threading.Thread(
            target=self._run_wuwa_kujiequ_code_login_backend,
            args=(phone, code, bool(is_web)),
            daemon=True,
        ).start()

    @Slot()
    def runWuwaKujiequAdbGrab(self):
        """通过 ADB 从手机端库街区 APP 抓取 token/did。

        库街区 4.0.0+ 走 `adb backup` 提取 MMKV 登录数据（主路径），旧版才回退
        WebView CDP。参考：https://github.com/mxyooR/Kuro_login
        前置条件：手机已通过 USB 或无线调试连接并授权、库街区 APP 已登录。
        """
        threading.Thread(target=self._run_wuwa_kujiequ_adb_grab_backend, daemon=True).start()

    @Slot()
    def runTajiduoSign(self):
        """手动触发塔吉多（异环）签到（QML "执行签到" 按钮）。"""
        threading.Thread(target=self._run_tajiduo_sign_backend, daemon=True).start()

    @Slot(str, str)
    def runTajiduoPasswordLogin(self, phone: str, password: str):
        """塔吉多手机号+密码登录（旧 Flet 页面已有，QML 补齐）。"""
        threading.Thread(
            target=self._run_tajiduo_password_login_backend,
            args=(phone, password),
            daemon=True,
        ).start()

    @Slot(str)
    def sendTajiduoSmsCode(self, phone: str):
        """塔吉多发送短信验证码。"""
        threading.Thread(
            target=self._send_tajiduo_sms_code_backend,
            args=(phone,),
            daemon=True,
        ).start()

    @Slot(str, str)
    def runTajiduoSmsLogin(self, phone: str, code: str):
        """塔吉多手机号+短信验证码登录。"""
        threading.Thread(
            target=self._run_tajiduo_sms_login_backend,
            args=(phone, code),
            daemon=True,
        ).start()

    # ── WebUI 账号与状态（GUI 内设置，WebUI 通过 /api/auth 鉴权） ──
    @Slot(result=str)
    def getWebUIStatus(self) -> str:
        """返回 {has_account, username, port, url, running} 供 QML 展示。"""
        try:
            from ..webui.auth import has_account, get_username
            from ..webui.app import WEBUI_DEFAULT_PORT
            has_acc = bool(has_account())
            user = get_username() if has_acc else ""
            # 检测是否在运行（尝试连端口）
            running = False
            try:
                import socket
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.3)
                running = s.connect_ex(("127.0.0.1", int(WEBUI_DEFAULT_PORT))) == 0
                s.close()
            except Exception:
                running = False
            info = {
                "has_account": has_acc,
                "username": user,
                "port": int(WEBUI_DEFAULT_PORT),
                "url": f"http://127.0.0.1:{int(WEBUI_DEFAULT_PORT)}",
                "running": running,
            }
            self._webui_status_json = json.dumps(info, ensure_ascii=False)
            self.webUIStatusChanged.emit(self._webui_status_json)
            return self._webui_status_json
        except Exception as exc:
            logger.warning("[Bridge] 获取 WebUI 状态失败: %s", exc)
            return json.dumps({
                "has_account": False,
                "username": "",
                "port": 60171,
                "url": "http://127.0.0.1:60171",
                "running": False,
            }, ensure_ascii=False)

    @Slot(str, str)
    def saveWebUIAccount(self, username: str, password: str):
        """保存 WebUI 登录账号（GUI 输入，DPAPI 加密落盘）。"""
        try:
            from ..webui.auth import set_account
            set_account(username, password)
            started = False
            try:
                from ..webui.app import start_webui_background
                started = start_webui_background()
            except Exception as exc:
                logger.warning("[Bridge] WebUI 账号已保存但服务启动失败: %s", exc)
            logger.info("[Bridge] WebUI 账号已更新: %s (webui_started=%s)", (username or "").strip(), started)
            self.getWebUIStatus()
            if started:
                # uvicorn 绑定端口需要几百毫秒，稍后再刷新一次状态供 QML 展示
                QTimer.singleShot(800, self.getWebUIStatus)
            message = "WebUI 账号已保存（已加密），WebUI 已启动" if started else "WebUI 账号已保存（已加密），重启 GUI 后启动 WebUI"
            self.emit_event("toast", message=message, color="#2f7d4a")
        except Exception as exc:
            logger.warning("[Bridge] 保存 WebUI 账号失败: %s", exc)
            self.emit_event("toast", message=f"保存失败: {exc}", color="#b04b44")

    @Slot()
    def openWebUIInBrowser(self):
        """用系统默认浏览器打开 WebUI。"""
        try:
            from ..webui.app import WEBUI_DEFAULT_PORT
            import webbrowser
            url = f"http://127.0.0.1:{int(WEBUI_DEFAULT_PORT)}"
            webbrowser.open(url)
            self.emit_event("toast", message=f"已打开 {url}", color="#2f7d4a")
        except Exception as exc:
            self.emit_event("toast", message=f"打开失败: {exc}", color="#b04b44")

    def _load_gacha_accounts_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _load_gacha_accounts_backend as _impl
        return _impl(self, *args, **kwargs)

    def _load_gacha_analysis_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _load_gacha_analysis_backend as _impl
        return _impl(self, *args, **kwargs)

    def _import_gacha_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _import_gacha_backend as _impl
        return _impl(self, *args, **kwargs)

    def _import_hoyogacha_db_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _import_hoyogacha_db_backend as _impl
        return _impl(self, *args, **kwargs)

    def _load_gacha_hub_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _load_gacha_hub_backend as _impl
        return _impl(self, *args, **kwargs)

    def _import_nte_gacha_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _import_nte_gacha_backend as _impl
        return _impl(self, *args, **kwargs)

    def _import_azur_yoyo_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _import_azur_yoyo_backend as _impl
        return _impl(self, *args, **kwargs)

    def _load_gacha_records_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _load_gacha_records_backend as _impl
        return _impl(self, *args, **kwargs)

    def _sync_hoyo_gacha_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _sync_hoyo_gacha_backend as _impl
        return _impl(self, *args, **kwargs)

    def _sync_wuwa_gacha_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _sync_wuwa_gacha_backend as _impl
        return _impl(self, *args, **kwargs)

    def _sync_endfield_gacha_auto_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _sync_endfield_gacha_auto_backend as _impl
        return _impl(self, *args, **kwargs)

    def _sync_nte_gacha_online_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _sync_nte_gacha_online_backend as _impl
        return _impl(self, *args, **kwargs)

    def _load_wuwa_daily_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _load_wuwa_daily_backend as _impl
        return _impl(self, *args, **kwargs)

    def _load_wuwa_gacha_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _load_wuwa_gacha_backend as _impl
        return _impl(self, *args, **kwargs)

    def _import_wuwa_gacha_from_json_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _import_wuwa_gacha_from_json_backend as _impl
        return _impl(self, *args, **kwargs)

    def _load_endfield_gacha_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _load_endfield_gacha_backend as _impl
        return _impl(self, *args, **kwargs)

    def _migrate_endfield_uids_to(self, *args, **kwargs):
        from ..bridge_backends.gacha import _migrate_endfield_uids_to as _impl
        return _impl(self, *args, **kwargs)

    def _load_endfield_db_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _load_endfield_db_backend as _impl
        return _impl(self, *args, **kwargs)

    def _fetch_endfield_gacha_by_token_backend(self, *args, **kwargs):
        from ..bridge_backends.gacha import _fetch_endfield_gacha_by_token_backend as _impl
        return _impl(self, *args, **kwargs)

    # ═══════════════════════════════════════════════════════════════
    #  Credentials backend (app_config.json)
    # ═══════════════════════════════════════════════════════════════

    # 顶层凭据键 → 应返回给 QML 的子键列表；空列表表示整块返回
    _CREDENTIAL_KEYS = (
        "mihoyo_sign",
        "wuwa_kujiequ",
        "tajiduo_sign",
        "skendfield_sign",
        "endfield_protocol",
        "endfield_gacha",
        "wuwa_gacha",
        "nikki",
    )

    def _load_credentials_backend(self):
        """读取所有凭据并推送到 QML。

        库街区 token/did 存数据库（DPAPI 加密），这里不回灌明文，
        只补 `profile.token_configured` / `did_configured` 布尔标志供界面提示。
        """
        try:
            from ...settings import manager as cfg_manager
            from ...services import credential_store

            cfg = cfg_manager.load(force=True)
            credentials: Dict[str, Any] = {}
            for top_key in self._CREDENTIAL_KEYS:
                section = cfg.get(top_key)
                credentials[top_key] = dict(section) if isinstance(section, dict) else {}

            # 库街区：剥离密钥字段（配置里可能残留迁移前的旧值），换成布尔标志
            wuwa = credentials.get(credential_store.WUWA_CATEGORY) or {}
            profile = dict(wuwa.get("profile") or {})
            for secret_key in credential_store.WUWA_SECRET_KEYS:
                profile.pop(secret_key, None)
            profile["token_configured"] = credential_store.has_secret(
                credential_store.WUWA_CATEGORY, "token",
            )
            profile["did_configured"] = credential_store.has_secret(
                credential_store.WUWA_CATEGORY, "did",
            )
            wuwa["profile"] = profile
            credentials[credential_store.WUWA_CATEGORY] = wuwa

            self.emit_event("credentials", credentials=credentials)
            logger.info(
                "[Bridge] 凭据已加载: %s",
                ", ".join(k for k, v in credentials.items() if v),
            )
        except Exception as exc:
            logger.exception("[Bridge] 加载凭据失败")
            self.emit_event("toast", message=f"加载凭据失败: {exc}", color="#b04b44")

    def _save_credential_backend(self, category: str, key: str, value: Any):
        """写回单个凭据。key 支持点分多级，例如 "profile.token"。

        库街区 token/did 属密钥，改存数据库（DPAPI 加密）；
        其余凭据仍写 app_config.json（由 settings.manager 加密敏感字段）。
        """
        try:
            if not category or not key:
                self.emit_event("toast", message="参数无效", color="#b04b44")
                return

            # 密钥路由：加密入库，配置里不再保留
            from ...services import credential_store

            if category == credential_store.WUWA_CATEGORY and key.startswith("profile."):
                sub_key = key.split(".", 1)[1]
                if sub_key in credential_store.WUWA_SECRET_KEYS:
                    credential_store.set_secret(category, sub_key, str(value or ""))
                    logger.info("[Bridge] 库街区密钥已加密入库: %s.%s", category, sub_key)
                    self._load_credentials_backend()
                    return

            from ...settings import manager as cfg_manager

            keys = key.split(".")

            def _apply(cfg: Dict[str, Any]) -> None:
                section = cfg.setdefault(category, {})
                target = section
                for k in keys[:-1]:
                    if not isinstance(target.get(k), dict):
                        target[k] = {}
                    target = target[k]
                target[keys[-1]] = value

            cfg_manager.update_config(_apply)
            logger.info(
                "[Bridge] 凭据已保存: %s.%s (类型=%s)",
                category, key, type(value).__name__,
            )
            # 重新推送凭据到 QML 以便刷新所有视图
            self._load_credentials_backend()
        except Exception as exc:
            logger.exception("[Bridge] 保存凭据失败")
            self.emit_event("toast", message=f"保存失败: {exc}", color="#b04b44")

    def _save_mihoyo_device_backend(self, raw_text: str):
        """识别粘贴的设备字段集合，写回 app_config.json 的 mihoyo_sign.device。"""
        try:
            from ...clients.daily_checker import recognize_device_input

            device, info = recognize_device_input(raw_text)
            if device is None:
                self.emit_event(
                    "toast",
                    message=info.get("error") or "设备字段识别失败",
                    color="#b04b44",
                )
                return

            from ...settings import manager as cfg_manager

            saved_device: Dict[str, Any] = {}

            def _apply(cfg: Dict[str, Any]) -> None:
                nonlocal saved_device
                section = cfg.setdefault("mihoyo_sign", {})
                old = section.get("device") if isinstance(section.get("device"), dict) else {}
                merged = dict(device)

                # 设备身份没变时保留旧缓存（fp/device_id/seed/registered），换设备则丢弃重新生成。
                # 只比较本次粘贴提供的字段：旧 dict 里的缓存键（fp/device_id 等）不参与比较。
                keep_cache = bool(merged) and all(
                    str(old.get(k) or "") == str(v or "") for k, v in merged.items()
                )
                if "fp" not in merged and keep_cache and old.get("fp"):
                    merged["fp"] = old["fp"]
                for cache_key in ("device_id", "seed_id", "seed_time", "registered"):
                    if cache_key not in merged and keep_cache and old.get(cache_key) is not None:
                        merged[cache_key] = old[cache_key]

                section["device"] = merged
                saved_device = merged

            cfg_manager.update_config(_apply)
            source_label = "抓包 fp" if info.get("format") == "captured_fp" else "APK 参数"
            fp_suffix = f", fp={str(saved_device.get('fp'))[:8]}…" if saved_device.get("fp") else ""
            logger.info(
                "[Bridge] 设备指纹已保存: 格式=%s, 字段=%d 个%s",
                info.get("format"), len(info.get("fields") or []), fp_suffix,
            )
            self.emit_event(
                "toast",
                message=f"已识别并保存设备指纹（{source_label}，识别到 {len(info.get('fields') or [])} 个字段）",
                color="#2f7d4a",
            )
            self._load_credentials_backend()
        except Exception as exc:
            logger.exception("[Bridge] 保存设备指纹失败")
            self.emit_event("toast", message=f"保存设备指纹失败: {exc}", color="#b04b44")

    def _clear_mihoyo_device_backend(self):
        """从 app_config.json 移除 mihoyo_sign.device 绑定。"""
        try:
            from ...settings import manager as cfg_manager

            removed = False

            def _apply(cfg: Dict[str, Any]) -> None:
                nonlocal removed
                section = cfg.get("mihoyo_sign")
                if isinstance(section, dict) and "device" in section:
                    section.pop("device")
                    removed = True

            cfg_manager.update_config(_apply)
            if removed:
                logger.info("[Bridge] 设备指纹绑定已清除")
                self.emit_event("toast", message="已清除设备指纹绑定", color="#2f7d4a")
                self._load_credentials_backend()
            else:
                self.emit_event("toast", message="当前没有设备指纹绑定", color="#b66f1f")
        except Exception as exc:
            logger.exception("[Bridge] 清除设备指纹失败")
            self.emit_event("toast", message=f"清除失败: {exc}", color="#b04b44")

    def _persist_mihoyo_login(
        self,
        cookie: str,
        *,
        browser: str = "edge",
        stoken_cookie: str = "",
    ) -> None:
        """保存米游社登录 Cookie（settings.manager 自动 DPAPI 加密敏感键）。

        stoken_cookie 留空时保留已保存值：浏览器抓取通常只有 cookie_token，
        不能把已有扫码得到的 stoken 覆盖掉。
        """
        from ...clients.mihoyo_sign import tidy_cookie
        from ...settings import manager as cfg_manager

        cleaned = tidy_cookie(cookie)
        if not cleaned:
            raise RuntimeError("没有读到可用的米游社 Cookie")

        saved_browser = "-"
        has_stoken = False

        def _apply(cfg: Dict[str, Any]) -> None:
            nonlocal saved_browser, has_stoken
            section = cfg.setdefault("mihoyo_sign", {})
            section["cookie"] = cleaned
            if browser:
                section["browser"] = str(browser).strip().lower()
            stoken = tidy_cookie(stoken_cookie)
            if not stoken:
                stoken = tidy_cookie(str(section.get("stoken_cookie") or ""))
            if stoken:
                section["stoken_cookie"] = stoken
            saved_browser = str(section.get("browser") or "-")
            has_stoken = bool(stoken)

        cfg_manager.update_config(_apply)
        logger.info(
            "[Bridge] 米游社 Cookie 已保存: browser=%s len=%d stoken=%s",
            saved_browser,
            len(cleaned),
            has_stoken,
        )
        self._load_credentials_backend()

    @staticmethod
    def _mihoyo_cookie_identity(cookie: str) -> str:
        """从 Cookie 中提取账号标识（仅用于日志/toast，返回非敏感摘要）。"""
        try:
            from ...clients.mihoyo_sign import extract_cookie_fields

            fields = extract_cookie_fields(cookie)
            return str(
                fields.get("account_id_v2")
                or fields.get("account_id")
                or fields.get("ltuid_v2")
                or fields.get("ltuid")
                or fields.get("stuid_v2")
                or fields.get("stuid")
                or "-"
            )
        except Exception:  # noqa: BLE001
            return "-"

    def _fetch_mihoyo_cookie_backend(self, browser: str):
        """从浏览器读取 Cookie。browser_cookie3 需要 COM 初始化（与 Flet 同口径）。"""
        browser = str(browser or "edge").strip().lower()
        try:
            import pythoncom
        except Exception:  # noqa: BLE001
            pythoncom = None
        if pythoncom is not None:
            pythoncom.CoInitialize()
        try:
            from ...clients.mihoyo_sign import extract_cookie_from_browser

            result = extract_cookie_from_browser(browser)
            cookie = str(result.get("cookie") or "")
            self._persist_mihoyo_login(cookie, browser=browser)
            account = self._mihoyo_cookie_identity(cookie)
            record_ready = bool(result.get("record_ready"))
            suffix = "，便笺查询已就绪" if record_ready else "，仅签到级别（便笺可能不可用）"
            self.emit_event(
                "toast",
                message=f"已从 {browser} 读取米游社 Cookie（账号 {account}{suffix}）",
                color="#2f7d4a",
            )
        except Exception as exc:
            logger.warning("[Bridge] 抓取米游社 Cookie 失败: %s", exc)
            self.emit_event(
                "toast",
                message=f"抓取米游社 Cookie 失败: {exc}",
                color="#b04b44",
            )
        finally:
            if pythoncom is not None:
                pythoncom.CoUninitialize()

    def _run_mihoyo_qr_login_backend(self, browser: str):
        """App 扫码登录；complete_qrcode_login 会弹出二维码并阻塞到扫码完成。"""
        browser = str(browser or "edge").strip().lower()
        try:
            from ...clients.mihoyo_sign import complete_qrcode_login

            result = complete_qrcode_login(browser_name=browser)
            cookie = str(result.get("cookie") or "")
            stoken_cookie = str(result.get("stoken_cookie") or cookie)
            self._persist_mihoyo_login(
                cookie, browser=browser, stoken_cookie=stoken_cookie,
            )
            account = str(result.get("account_id") or "-")
            self.emit_event(
                "toast",
                message=f"米游社扫码登录成功（账号 {account}），Cookie 已加密保存",
                color="#2f7d4a",
            )
        except Exception as exc:
            logger.warning("[Bridge] 米游社扫码登录失败: %s", exc)
            self.emit_event(
                "toast",
                message=f"米游社扫码登录失败: {exc}",
                color="#b04b44",
            )

    def _run_mihoyo_sign_backend(self, cookie_text: str = ""):
        """读取已保存 Cookie 执行三游戏签到，并把结果写入每日进度。"""
        try:
            from ...clients.mihoyo_sign import (
                format_sign_report,
                sign_games,
                tidy_cookie,
            )
            from ...settings import manager as cfg_manager

            typed_cookie = tidy_cookie(str(cookie_text or ""))
            if typed_cookie:
                self._persist_mihoyo_login(typed_cookie)

            cfg = cfg_manager.load(force=True)
            section = cfg.get("mihoyo_sign") or {}
            cookie = tidy_cookie(
                str(section.get("cookie") or section.get("stoken_cookie") or "")
            )
            if not cookie:
                self.emit_event(
                    "toast",
                    message="未配置米游社 Cookie，请先抓取或扫码登录",
                    color="#b04b44",
                )
                return

            enabled = section.get("enabled_games")
            all_games = ("genshin", "honkai_sr", "zzz")
            games = [key for key in all_games if bool(enabled.get(key))] if isinstance(enabled, dict) else list(all_games)
            if not games:
                self.emit_event(
                    "toast",
                    message="请至少勾选一个米游社签到游戏",
                    color="#b04b44",
                )
                return

            logger.info(
                "[Bridge] 米游社签到开始: 账号=%s games=%s",
                self._mihoyo_cookie_identity(cookie),
                ",".join(games),
            )
            result = sign_games(cookie, games)
            for line in format_sign_report(result):
                logger.info("[Bridge] 米游社签到: %s", line)

            success = sum(int(item.get("success_count") or 0) for item in result.get("games") or [])
            already = sum(int(item.get("already_count") or 0) for item in result.get("games") or [])
            failed = sum(int(item.get("failed_count") or 0) for item in result.get("games") or [])
            color = "#2f7d4a" if failed == 0 else "#b66f1f"
            self.emit_event(
                "toast",
                message=f"米游社签到完成：成功 {success}，已签 {already}，失败 {failed}",
                color=color,
            )

            try:
                from ...services.daily_progress_tracker import get_tracker
                from ...services.startup_sign_runner import _record_mihoyo_sign_to_tracker
                from ...settings.paths import WORKFLOW_DB_PATH

                tracker = get_tracker(str(WORKFLOW_DB_PATH))
                _record_mihoyo_sign_to_tracker(tracker, result)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[Bridge] 米游社签到结果写入每日进度失败: %s", exc)
        except Exception as exc:
            logger.exception("[Bridge] 米游社签到失败")
            self.emit_event("toast", message=f"米游社签到失败: {exc}", color="#b04b44")

    def _run_wuwa_kujiequ_code_login_backend(self, phone: str, code: str, is_web: bool):
        """手机号+验证码换 token；密钥入库，角色/来源写配置。"""
        try:
            from ...clients.wuwa_kujiequ import login_with_code, profile_to_dict
            from ...services import credential_store
            from ...settings import manager as cfg_manager

            profile, roles = login_with_code(phone, code, is_web=is_web)
            credential_store.set_secret(
                credential_store.WUWA_CATEGORY, "token", profile.token,
            )
            credential_store.set_secret(
                credential_store.WUWA_CATEGORY, "did", profile.did,
            )

            source = "h5" if is_web else "android"
            profile_data = profile_to_dict(profile)
            profile_data.pop("token", None)
            profile_data.pop("did", None)

            def _apply(cfg: Dict[str, Any]) -> None:
                section = cfg.setdefault(credential_store.WUWA_CATEGORY, {})
                section["phone"] = str(phone or "").strip()
                section["source"] = source
                section["roles"] = roles
                section["profile"] = profile_data

            cfg_manager.update_config(_apply)

            self._load_credentials_backend()
            role_label = profile.role_name or profile.role_id or profile.user_id or "-"
            logger.info(
                "[Bridge] 库街区验证码登录成功: role=%s roles=%d source=%s",
                role_label, len(roles), source,
            )
            self.emit_event(
                "toast",
                message=f"库街区登录成功（{role_label}），Token 已加密保存",
                color="#2f7d4a",
            )
            try:
                self.refreshWuwaDaily()
            except Exception as exc:  # noqa: BLE001
                logger.debug("[Bridge] 登录后刷新库街区数据失败: %s", exc)
        except Exception as exc:
            logger.exception("[Bridge] 库街区验证码登录失败")
            self.emit_event(
                "toast",
                message=f"库街区登录失败: {exc}",
                color="#b04b44",
            )

    def _fetch_skland_token_backend(self, browser: str):
        """从浏览器 ACCOUNT Cookie 换森空岛 token 并加密保存。"""
        browser = str(browser or "edge").strip().lower()
        try:
            from ...clients.skendfield_sign import extract_token_from_browser
            from ...settings import manager as cfg_manager

            result = extract_token_from_browser(browser)
            token = str(result.get("token") or "").strip()

            def _apply(cfg: Dict[str, Any]) -> None:
                section = cfg.setdefault("skendfield_sign", {})
                section["token"] = token
                section["browser"] = browser

            cfg_manager.update_config(_apply)
            self._load_credentials_backend()
            logger.info("[Bridge] 森空岛 token 已从 %s 读取并保存", browser)
            self.emit_event(
                "toast",
                message=f"已从 {browser} 读取森空岛 Token 并加密保存",
                color="#2f7d4a",
            )
        except Exception as exc:
            logger.warning("[Bridge] 抓取森空岛 Token 失败: %s", exc)
            self.emit_event(
                "toast",
                message=f"抓取森空岛 Token 失败: {exc}",
                color="#b04b44",
            )

    def _tajiduo_login_runtime(self) -> tuple[str, Dict[str, str]]:
        """读取/生成塔吉多 deviceid，并返回本次登录用的设备指纹。

        旧 Flet 页面的口径：deviceid 留空时生成并回填；openudid/vendorid
        每次登录重新生成（服务端不要求持久化）。
        """
        from ...clients.tajiduo_login import gen_fingerprint
        from ...settings import manager as cfg_manager

        cfg = cfg_manager.load(force=True)
        section = cfg.get("tajiduo_sign") or {}
        deviceid = str(section.get("deviceid") or "").strip()
        fp = gen_fingerprint()
        if not deviceid:
            candidate = str(fp.get("deviceid") or "").strip()
            if candidate:
                def _apply(live_cfg: Dict[str, Any]) -> None:
                    nonlocal deviceid
                    sec = live_cfg.setdefault("tajiduo_sign", {})
                    existing = str(sec.get("deviceid") or "").strip()
                    if existing:
                        deviceid = existing
                    else:
                        sec["deviceid"] = candidate
                        deviceid = candidate

                cfg_manager.update_config(_apply)
                logger.info("[Bridge] 塔吉多 deviceid 已生成并保存")
        return deviceid, fp

    def _persist_tajiduo_login(
        self,
        result: Dict[str, Any],
        *,
        phone: str = "",
        password: Optional[str] = None,
    ) -> None:
        """保存登录返回的 token/deviceid/uid；密码只在本次确实输入时覆盖。"""
        from ...settings import manager as cfg_manager

        saved_uid = "-"
        has_dev = False
        has_tok = False

        def _apply(cfg: Dict[str, Any]) -> None:
            nonlocal saved_uid, has_dev, has_tok
            section = cfg.setdefault("tajiduo_sign", {})
            for key in ("token", "deviceid", "uid"):
                value = str(result.get(key) or "").strip()
                if value:
                    section[key] = value
            if phone:
                section["phone"] = str(phone).strip()
            if password:
                section["password"] = str(password)
            saved_uid = str(section.get("uid") or "-")
            has_dev = bool(section.get("deviceid"))
            has_tok = bool(section.get("token"))

        cfg_manager.update_config(_apply)
        logger.info(
            "[Bridge] 塔吉多登录凭据已保存: uid=%s deviceid=%s token=%s",
            saved_uid,
            has_dev,
            has_tok,
        )
        self._load_credentials_backend()

    def _run_tajiduo_password_login_backend(self, phone: str, password: str):
        phone = str(phone or "").strip()
        password = str(password or "").strip()
        if len(phone) != 11:
            self.emit_event("toast", message="请输入正确的 11 位手机号", color="#b04b44")
            return
        if not password:
            self.emit_event("toast", message="请输入塔吉多账号密码", color="#b04b44")
            return
        try:
            from ...clients.tajiduo_login import complete_password_login

            deviceid, fp = self._tajiduo_login_runtime()
            result = complete_password_login(
                phone, password, deviceid, fp["openudid"], fp["vendorid"],
            )
            self._persist_tajiduo_login(result, phone=phone, password=password)
            self.emit_event(
                "toast",
                message=f"塔吉多密码登录成功（UID {result.get('uid') or '-'}）",
                color="#2f7d4a",
            )
        except Exception as exc:
            logger.exception("[Bridge] 塔吉多密码登录失败")
            self.emit_event("toast", message=f"塔吉多密码登录失败: {exc}", color="#b04b44")

    def _send_tajiduo_sms_code_backend(self, phone: str):
        phone = str(phone or "").strip()
        if len(phone) != 11:
            self.emit_event("toast", message="请输入正确的 11 位手机号", color="#b04b44")
            return
        try:
            from ...clients.tajiduo_login import send_captcha

            deviceid, fp = self._tajiduo_login_runtime()
            http_code, payload = send_captcha(
                phone, deviceid, fp["openudid"], fp["vendorid"],
            )
            body_code = payload.get("code") if isinstance(payload, dict) else None
            if http_code == 200 and body_code == 0:
                logger.info("[Bridge] 塔吉多验证码已发送: %s****%s", phone[:3], phone[7:])
                self.emit_event(
                    "toast",
                    message=f"验证码已发送到 {phone[:3]}****{phone[7:]}",
                    color="#2f7d4a",
                )
            else:
                message = str(payload.get("message", payload)) if isinstance(payload, dict) else str(payload)
                self.emit_event(
                    "toast",
                    message=f"发送验证码失败: {message}",
                    color="#b04b44",
                )
        except Exception as exc:
            logger.exception("[Bridge] 塔吉多发送验证码失败")
            self.emit_event("toast", message=f"发送验证码失败: {exc}", color="#b04b44")

    def _run_tajiduo_sms_login_backend(self, phone: str, code: str):
        phone = str(phone or "").strip()
        code = str(code or "").strip()
        if len(phone) != 11:
            self.emit_event("toast", message="请输入正确的 11 位手机号", color="#b04b44")
            return
        if len(code) < 4:
            self.emit_event("toast", message="请输入收到的短信验证码", color="#b04b44")
            return
        try:
            from ...clients.tajiduo_login import complete_sms_login

            deviceid, fp = self._tajiduo_login_runtime()
            result = complete_sms_login(
                phone, code, deviceid, fp["openudid"], fp["vendorid"],
            )
            self._persist_tajiduo_login(result, phone=phone)
            self.emit_event(
                "toast",
                message=f"塔吉多验证码登录成功（UID {result.get('uid') or '-'}）",
                color="#2f7d4a",
            )
        except Exception as exc:
            logger.exception("[Bridge] 塔吉多验证码登录失败")
            self.emit_event("toast", message=f"塔吉多验证码登录失败: {exc}", color="#b04b44")

    def _query_nte_profile_backend(self):
        """执行异环「游戏名片」查询（塔吉多 H5 接口）。

        载荷：data.snapshot 是 nte_data.build_nte_snapshot 的展示快照，
        warnings 记录降级的分区块。成功后整包写本地缓存，供进页面即时展示；
        token 失效由 TajiduoClient 自动轮换/账密重登并回写配置。
        """
        try:
            from ...settings import manager as cfg_manager
            from ...clients.nte_data import fetch_nte_profile, format_nte_profile_report

            cfg = cfg_manager.load(force=True)
            tj = cfg.get("tajiduo_sign", {}) or {}
            token = str(tj.get("token", "") or "").strip()
            deviceid = str(tj.get("deviceid", "") or "").strip()

            if not token or not deviceid:
                self.emit_event("toast", message="请先填写塔吉多 Token 和 Device ID",
                                color="#b66f1f")
                self.emit_event("nte_profile_result", result={
                    "ok": False, "success": False,
                    "message": "缺少塔吉多 Token 或 Device ID，请先在「塔吉多签到」卡片填写",
                    "data": None,
                })
                return

            def _persist_rotated(new_token: str, new_refresh: str, new_uid: str) -> None:
                from ...clients.tajiduo_sign import persist_tajiduo_token
                persist_tajiduo_token(new_token, new_refresh, new_uid)

            self.emit_event("toast", message="正在查询异环角色数据...", color="#295d86")
            data = fetch_nte_profile(
                token=token,
                deviceid=deviceid,
                uid=str(tj.get("uid", "0") or "0"),
                phone=str(tj.get("phone", "") or ""),
                password=str(tj.get("password", "") or ""),
                refresh_token=str(tj.get("refresh_token", "") or ""),
                token_rotated_cb=_persist_rotated,
            )

            snapshot = dict(data.get("snapshot") or {})
            # 官方名片不含「今天签没签」，补本地签到记录（与终末地同一做法）
            snapshot["sign"] = {
                "date": str(tj.get("last_sign_date") or ""),
                "status": str(tj.get("last_sign_status") or ""),
                "message": str(tj.get("last_sign_message") or ""),
            }
            result = {
                "ok": True,
                "success": True,
                "message": "；".join(format_nte_profile_report(snapshot)),
                "warnings": list(data.get("warnings") or []),
                "data": {
                    "role_id": data.get("role_id", ""),
                    "role_name": data.get("role_name", ""),
                    "server_name": data.get("server_name", ""),
                    "snapshot": snapshot,
                },
            }
            # 仅成功结果落地缓存；失败保留上次好缓存
            self._save_nte_profile_cache(result)
            emitted = dict(result)
            emitted["cached_at"] = time.time()
            self.emit_event("toast", message="异环角色数据查询成功", color="#2f7d4a")
            self.emit_event("nte_profile_result", result=emitted)
            logger.info("[Bridge] 异环角色数据查询完成: role=%s warnings=%d",
                        data.get("role_id"), len(result["warnings"]))
        except Exception as exc:
            logger.exception("[Bridge] 异环角色数据查询异常")
            self.emit_event("toast", message=f"查询异常: {exc}", color="#b04b44")
            self.emit_event("nte_profile_result", result={
                "ok": False, "success": False,
                "message": f"查询异常: {exc}",
                "data": None,
            })
        finally:
            self._nte_profile_refreshing = False

    def _query_tajiduo_daily_backend(self):
        """后台查询塔吉多（异环）每日任务进度。

        复用签到用的 token + deviceid，走 getUserTasks 的
        limitTimes / completeTimes 计算完成度。
        """
        try:
            from ...settings import manager as cfg_manager
            from ...clients.daily_checker import check_tajiduo_daily

            cfg = cfg_manager.load(force=True)
            tj = cfg.get("tajiduo_sign", {}) or {}
            token = str(tj.get("token", "") or "").strip()
            deviceid = str(tj.get("deviceid", "") or "").strip()

            if not token or not deviceid:
                self.emit_event("toast", message="请先填写塔吉多 Token 和 Device ID",
                                color="#b66f1f")
                self.emit_event("tajiduo_daily_result", result={
                    "ok": False,
                    "message": "缺少 token 或 deviceid（Device ID 在签到配置里，"
                               "QML 未暴露输入框，需手动写进 app_config.json）",
                    "items": [],
                })
                return

            self.emit_event("toast", message="正在查询塔吉多每日任务...", color="#295d86")

            status = check_tajiduo_daily(
                token=token,
                deviceid=deviceid,
                uid=str(tj.get("uid", "0") or "0"),
                phone=str(tj.get("phone", "") or ""),
                password=str(tj.get("password", "") or ""),
            )

            if status.errors:
                msg = "；".join(map(str, status.errors))
                self.emit_event("toast", message="塔吉多查询失败", color="#b66f1f")
                self.emit_event("tajiduo_daily_result", result={
                    "ok": False, "message": msg, "items": [],
                })
                return

            items = [
                {"name": t.name, "current": t.current,
                 "total": t.total, "done": bool(t.is_completed)}
                for t in status.tasks
            ]
            self.emit_event("toast", message="塔吉多查询成功", color="#2f7d4a")
            self.emit_event("tajiduo_daily_result", result={
                "ok": True,
                "message": "",
                "items": items,
                "all_done": bool(status.is_daily_completed),
                "game_cards": (status.extra or {}).get("game_cards", []),
            })
            logger.info("[Bridge] 塔吉多每日查询完成: %d 项任务", len(items))
        except Exception as exc:
            logger.exception("[Bridge] 塔吉多每日查询异常")
            self.emit_event("toast", message=f"查询异常: {exc}", color="#b04b44")
            self.emit_event("tajiduo_daily_result", result={
                "ok": False, "message": f"查询异常: {exc}", "items": [],
            })

    def _query_endfield_skland_backend(self):
        """执行终末地每日数据查询（森空岛官方 API）。

        复用 skendfield_sign 里已填的 token，不需要 api_key / framework_token。
        结果沿用 endfield_query_result 事件，QML 侧可复用同一套结果展示。
        成功结果会写入本地缓存（供进页面即时展示）。

        载荷除旧的 daily/extras/raw 外，多带两样（2026-12-12 起）：
        * snapshot：build_endfield_snapshot 的展示快照（便笺/干员/帝江号/地区建设/
          成就/赛季/签到全都在这一个对象里，QML 只做渲染）；
        * raw：裁掉技能长描述的 card/detail（整包 1.2MB → 约 0.35MB，缓存与
          JSON.stringify 的开销跟着降）。
        """
        try:
            from ...settings import manager as cfg_manager
            from ...clients.skendfield_data import (
                fetch_endfield_data,
                format_endfield_data_report,
                slim_card_detail_raw,
            )

            cfg = cfg_manager.load(force=True)
            sk_cfg = cfg.get("skendfield_sign", {}) or {}
            token = str(sk_cfg.get("token", "") or "").strip()
            server = str(sk_cfg.get("server", "cn") or "cn").strip() or "cn"

            if not token:
                self.emit_event("toast", message="请先在下方「森空岛签到」填写 Token",
                                color="#b66f1f")
                self.emit_event("endfield_query_result", result={
                    "query_type": "skland",
                    "success": False,
                    "message": "未配置森空岛 token。请在「森空岛签到」卡片填写，"
                               "取自 web-api.skland.com/account/info/hg 的 data.content",
                    "data": None,
                })
                return

            self.emit_event("toast", message="正在通过森空岛查询终末地数据...",
                            color="#295d86")

            # with_attendance：顺带拉签到日历（失败只丢这一块，不影响主数据）
            data = fetch_endfield_data(token, server=server, with_attendance=True)

            if data.get("ok"):
                # 官方 card/detail 不含"今天签没签"，那部分来自本地签到记录
                sign_info = {
                    "date": str(sk_cfg.get("last_sign_date") or ""),
                    "status": str(sk_cfg.get("last_sign_status") or ""),
                    "message": str(sk_cfg.get("last_sign_message") or ""),
                }
                snapshot = dict(data.get("snapshot") or {})
                snapshot["sign"] = sign_info
                # card/detail 的 base.serverName 常为空串（实测国服返回 ""），
                # 区服名只有 binding.defaultRole.serverName 里有（如 "China"），补进去
                prof = dict(snapshot.get("profile") or {})
                if not prof.get("server") and data.get("server_name"):
                    prof["server"] = str(data["server_name"])
                snapshot["profile"] = prof
                summary = "；".join(format_endfield_data_report(data))
                result = {
                    "query_type": "skland",
                    "success": True,
                    "message": summary,
                    "data": {
                        "uid": data.get("uid", ""),
                        "role_name": data.get("role_name", ""),
                        "server_name": data.get("server_name", ""),
                        "daily": data.get("daily"),
                        "extras": data.get("extras", {}),
                        "snapshot": snapshot,
                        "attendance": data.get("attendance"),
                        "raw_keys": data.get("raw_keys", []),
                        "raw": slim_card_detail_raw(data.get("raw", {})),
                    },
                }
                self.emit_event("toast", message="森空岛查询成功", color="#2f7d4a")
                # 仅成功结果落地缓存；失败保留上次好缓存
                self._save_endfield_skland_cache(result)
                # 给 UI 打上 cached_at（不写进磁盘缓存），用于显示"更新于"
                emitted = dict(result)
                emitted["cached_at"] = time.time()
                self.emit_event("endfield_query_result", result=emitted)
            else:
                msg = data.get("message") or "查询失败"
                self.emit_event("toast", message=f"森空岛查询失败：{msg}", color="#b66f1f")
                self.emit_event("endfield_query_result", result={
                    "query_type": "skland",
                    "success": False,
                    "message": msg,
                    "data": None,
                })
            logger.info("[Bridge] 森空岛终末地查询完成: ok=%s", data.get("ok"))
        except Exception as exc:
            logger.exception("[Bridge] 森空岛终末地查询异常")
            self.emit_event("toast", message=f"查询异常: {exc}", color="#b04b44")
            self.emit_event("endfield_query_result", result={
                "query_type": "skland",
                "success": False,
                "message": f"查询异常: {exc}",
                "data": None,
            })
        finally:
            self._endfield_skland_refreshing = False

    def _query_endfield_center_backend(self, query_type: str):
        """执行终末地数据中心查询。"""
        try:
            if not query_type:
                self.emit_event("toast", message="未知查询类型", color="#b04b44")
                return

            from ...settings import manager as cfg_manager
            from ...clients.endfield_protocol import perform_query

            cfg = cfg_manager.load(force=True)
            proto_cfg = cfg.get("endfield_protocol", {}) or {}
            api_key = proto_cfg.get("api_key", "")
            framework_token = proto_cfg.get("framework_token", "")
            role_id = proto_cfg.get("role_id", "")
            server_id = proto_cfg.get("server_id", "")

            if not api_key:
                self.emit_event("toast", message="请先填写 API Key", color="#b66f1f")
                return

            self.emit_event("toast", message=f"正在执行 {query_type} 查询...", color="#295d86")

            result = perform_query(
                api_key=api_key,
                framework_token=framework_token,
                role_id=role_id,
                server_id=server_id,
                query_type=query_type,
            )

            if result is None:
                self.emit_event("toast", message=f"{query_type} 查询失败或无数据", color="#b66f1f")
                self.emit_event("endfield_query_result", result={
                    "query_type": query_type,
                    "success": False,
                    "message": "查询失败或缺少必要参数（role_id/server_id 等）",
                    "data": None,
                })
            else:
                self.emit_event("toast", message=f"{query_type} 查询成功", color="#2f7d4a")
                self.emit_event("endfield_query_result", result={
                    "query_type": query_type,
                    "success": True,
                    "message": "查询成功",
                    "data": result,
                })
            logger.info("[Bridge] 终末地查询完成: type=%s success=%s",
                        query_type, result is not None)
        except Exception as exc:
            logger.exception("[Bridge] 终末地查询异常")
            self.emit_event("toast", message=f"查询异常: {exc}", color="#b04b44")
            self.emit_event("endfield_query_result", result={
                "query_type": query_type,
                "success": False,
                "message": f"查询异常: {exc}",
                "data": None,
            })
