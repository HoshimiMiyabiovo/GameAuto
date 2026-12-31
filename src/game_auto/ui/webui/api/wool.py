from __future__ import annotations

import glob, os, threading
from fastapi import APIRouter
from game_auto.ui.webui.state import logger, release_running, try_acquire_running

router = APIRouter(prefix="/api/wool", tags=["wool"])

@router.get("/flows")
def flows():
    from game_auto.runtime.foreground_flow_runner import _load_flow_config
    from game_auto.runtime.background_template_runner import WOOL_FLOW_KEYS
    from game_auto.settings import manager as cm
    overrides = cm.load().get("flow_exe_paths") or {}
    meta = {
        "MINIMAX": "MiniMax Code 每日签到",
        "WORKBUDDY": "WorkBuddy 每日领取",
        "TRAE": "TRAE SOLO 每日签到",
        "QODER": "Qoder 每日积分领取",
        "TELEAGENT": "TeleAgent 每日签到",
        "CODEARTS": "码道Agent Space 每日领取",
        "ASTUDIO": "AStudio 每日福利领取",
        "DUMATE": "DuMate 每日福利",
        "RACCOON": "商汤小浣熊 每日积分领取",
        "DOUBAOWORK": "豆包工作 每日签到",
        "LINGXI": "灵犀AI助手 每日算力豆",
        "AUTOCLAW": "AutoClaw 每日打开",
        "SCNET": "SCNet 计算服务 每日领取",
        "PHANTHYWORK": "PhanthyWork 每日打开",
        "WPSLINGXI": "WPS 灵犀 每日智点",
    }
    out=[]
    for key in WOOL_FLOW_KEYS:
        cfg = _load_flow_config(key) or {}
        exe = str(overrides.get(key) or "").strip()
        exe_ready = bool(exe) and bool(os.path.exists(exe) or glob.glob(exe))
        out.append({"key":key,"name":meta.get(key,key),"enabled":bool(cfg.get("enabled",True)),"close_on_finish":bool(cfg.get("close_process_on_finish",True)),"exe_ready":exe_ready,"exe_path":exe})
    return {"flows": out}


@router.get("/state")
def state():
    """今日各子流程结论 + 待补跑清单（与 GUI 薅羊毛页同源账本）。"""
    from game_auto.runtime import wool_progress
    from game_auto.runtime.background_template_runner import pending_wool_keys
    try:
        data = wool_progress.load_state()
        try:
            pending = pending_wool_keys()
        except Exception:  # noqa: BLE001 - 挑项失败就只少个数字，不挡状态显示
            logger.warning("[WebUI][薅羊毛] 挑待补跑项失败", exc_info=True)
            pending = []
        return {
            "date": data.get("date") or "",
            "flows": data.get("flows") or {},
            "pending": pending,
        }
    except Exception:  # noqa: BLE001 - 账本读不到就当今天什么都没跑过
        logger.warning("[WebUI][薅羊毛] 读当日账本失败", exc_info=True)
        return {"date": "", "flows": {}, "pending": []}


@router.post("/run")
def run(payload: dict | None = None):
    """跑薅羊毛。

    body 可带 `{"keys": ["TRAE", ...]}` 只跑指定项（「哪个不行跑哪个」）；
    不带则整集合执行，且当日已成功的项自动跳过。
    """
    keys = None
    raw = (payload or {}).get("keys")
    if raw:
        from game_auto.runtime.background_template_runner import WOOL_FLOW_KEYS
        keys = [str(k).strip().upper() for k in raw]
        unknown = [k for k in keys if k not in WOOL_FLOW_KEYS]
        if unknown or not keys:
            return {"ok": False, "error": f"未知流程: {unknown or raw}"}
    label = "薅羊毛集合" if not keys else f"薅羊毛（{len(keys)} 项）"
    # 锁内原子「检查空闲→置运行」（审计 P1-4 同款修复，见 api/automation.py）
    if not try_acquire_running(
        "webui",
        queue=[{"app_key": "WoolFlow", "display_name": label, "script_choice": "", "state": "running"}],
    ):
        return {"ok": False, "error": "已有任务运行中"}
    logger.info("[WebUI][运行] 发起%s%s", label, "" if not keys else f"：{'/'.join(keys)}")
    def _bg():
        try:
            from game_auto.runtime.background_template_runner import (
                run_wool_background,
                run_wool_flow_background,
            )
            # 停止链路（2026-12-11 事故）：读取 WebUI controller 的停止标志。
            # GUI 的 stopAutomation 会同步把 WebUI controller 的标志置 True，
            # WebUI 自己的停止端点也写在同一实例上，两条停止入口都能感知。
            from game_auto.ui.webui.state import get_controller as _ws_get_ctrl
            _ctrl = _ws_get_ctrl()
            stop_check = lambda: bool(getattr(_ctrl, "stop_current_task", False))  # noqa: E731
            if keys:
                ok, msg = run_wool_flow_background(logger, keys, stop_check=stop_check)
            else:
                ok, msg = run_wool_background(
                    logger, stop_check=stop_check, skip_done_today=True
                )
            from game_auto.ui.webui.state import set_last_result
            set_last_result([msg], [])
            logger.info("[WebUI][薅羊毛] %s %s", "成功" if ok else "部分失败", msg)
        except Exception as exc:
            logger.exception("[WebUI][薅羊毛] 异常")
            from game_auto.ui.webui.state import set_last_result
            set_last_result([f"薅羊毛异常: {exc}"], [])
        finally:
            release_running("webui")
            logger.info("[WebUI][运行] 薅羊毛结束")
    threading.Thread(target=_bg, daemon=True).start()
    return {"ok": True}

@router.post("/flows/{key}/toggle")
def toggle(key: str, payload: dict):
    enabled = bool(payload.get("enabled"))
    field = payload.get("field") or "enabled"
    if field not in ("enabled", "close_process_on_finish"):
        return {"ok": False, "error": "unsupported field"}
    from game_auto.settings.paths import ensure_flow_config_path, FLOW_CONFIG_LOCK
    from game_auto.settings.manager import atomic_write_json
    import json
    path = ensure_flow_config_path()
    # flow_configs.json 读-改-写全程持锁：WebUI toggle 与 GUI 侧
    # _save_wool_flow_field 并发时后写者会丢更新（审计 P2-1 同族）
    with FLOW_CONFIG_LOCK:
        with open(path, encoding="utf-8") as f:
            all_cfg = json.load(f)
        sec = all_cfg.get(key)
        if not isinstance(sec, dict):
            return {"ok": False, "error": "unknown flow"}
        sec[field] = bool(enabled)
        atomic_write_json(path, all_cfg)
    return {"ok": True}
