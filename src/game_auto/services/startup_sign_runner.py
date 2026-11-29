"""启动前签到调度器。"""

from __future__ import annotations

import logging
import time
from typing import Iterable, List, Optional

from ..settings import manager as cm
from ..clients.mihoyo_sign import (
    MIHOYO_SIGN_CONFIG_KEY,
    format_sign_report,
    sign_games,
    tidy_cookie,
)
from ..clients.wuwa_kujiequ import (
    perform_sign as perform_wuwa_sign,
)
from ..clients.tajiduo_sign import (
    TAJIDUO_SIGN_CONFIG_KEY,
    format_sign_report as format_tajiduo_sign_report,
    perform_sign as perform_tajiduo_sign,
    persist_tajiduo_token,
)
from ..clients.skendfield_sign import (
    SKENDFIELD_SIGN_CONFIG_KEY,
    format_sign_report as format_skendfield_sign_report,
    perform_sign as perform_skendfield_sign,
)
from .daily_progress_tracker import DailyProgressTracker, get_tracker
from .credential_store import load_wuwa_kujiequ_profile
from .network_preflight import make_proxy_guard
from ..settings.paths import WORKFLOW_DB_PATH


LOGGER = logging.getLogger("GameAutomation")


def run_startup_sign_tasks(target_app_keys: Iterable[str]) -> List[str]:
    app_keys = {str(item) for item in target_app_keys}
    config = cm.load()
    lines: List[str] = []
    LOGGER.info("[启动前签到] 开始检查配置，目标应用：%s", "、".join(sorted(app_keys)) if app_keys else "无")

    tracker = get_tracker(WORKFLOW_DB_PATH)
    # 同一批次只探测一次系统代理：代理没启动时统一抛"系统代理未启动"，
    # 不要让 urllib 的 WinError 10061 伪装成"外网断了"。
    proxy_guard = make_proxy_guard()

    mihoyo_cfg = config.get(MIHOYO_SIGN_CONFIG_KEY, {})
    if isinstance(mihoyo_cfg, dict) and mihoyo_cfg.get("startup_sign"):
        cookie = tidy_cookie(str(mihoyo_cfg.get("cookie") or mihoyo_cfg.get("stoken_cookie") or ""))
        enabled_games = _resolve_mihoyo_enabled_games(mihoyo_cfg, app_keys)
        if cookie and enabled_games:
            try:
                proxy_guard()
                LOGGER.info("[启动前签到] 开始执行米游社签到，目标游戏：%s", "、".join(enabled_games))
                result = sign_games(cookie, enabled_games)
                for line in format_sign_report(result):
                    LOGGER.info("[启动前签到] %s", line)
                    lines.append(f"米游社启动前签到: {line}")
                _record_mihoyo_sign_to_tracker(tracker, result)
            except Exception as exc:
                LOGGER.error("[启动前签到] 米游社签到失败：%s", str(exc), exc_info=True)
                lines.append(f"米游社启动前签到: {str(exc)}")
                for gk in enabled_games:
                    tracker.record_sign_result(gk, gk, "米游社", "failed", str(exc))
        else:
            if not cookie:
                LOGGER.warning("[启动前签到] 米游社已开启启动前签到，但当前没有可用 Cookie")
            elif not enabled_games:
                LOGGER.info("[启动前签到] 米游社已开启启动前签到，但本轮目标应用不包含已启用游戏")

    wuwa_cfg = config.get("wuwa_kujiequ", {})
    if isinstance(wuwa_cfg, dict) and wuwa_cfg.get("auto_sign") and "WutheringWaves" in app_keys:
        # token/did 存在数据库（DPAPI 加密），config 只留角色等非密钥信息
        profile = load_wuwa_kujiequ_profile(config)
        if profile is not None:
            try:
                proxy_guard()
                LOGGER.info("[启动前签到] 开始执行鸣潮库街区签到")
                result = perform_wuwa_sign(profile)
                LOGGER.info("[启动前签到] 鸣潮库街区签到结果：%s", result.get("message") or "签到完成。")
                lines.append(f"鸣潮库街区启动前签到: {result.get('message') or '签到完成。'}")
                raw_status = result.get("status")
                status = "success" if raw_status in ("success", "already") else "failed"
                tracker.record_sign_result("wuwa", "鸣潮", "库街区", status, result.get("message") or "")
                _write_sign_status_to_config(
                    "wuwa_kujiequ", status, result.get("message") or "")
            except Exception as exc:
                LOGGER.error("[启动前签到] 鸣潮库街区签到失败：%s", str(exc), exc_info=True)
                lines.append(f"鸣潮库街区启动前签到: {str(exc)}")
                tracker.record_sign_result("wuwa", "鸣潮", "库街区", "failed", str(exc))

    tajiduo_cfg = config.get(TAJIDUO_SIGN_CONFIG_KEY, {})
    if isinstance(tajiduo_cfg, dict) and tajiduo_cfg.get("startup_sign") and "NevernessToEverness" in app_keys:
        token = str(tajiduo_cfg.get("token") or "").strip()
        deviceid = str(tajiduo_cfg.get("deviceid") or "").strip()
        if token and deviceid:
            try:
                proxy_guard()
                LOGGER.info("[启动前签到] 开始执行塔吉多（异环）签到")
                result = perform_tajiduo_sign(
                    token=token,
                    deviceid=deviceid,
                    uid=str(tajiduo_cfg.get("uid") or "0"),
                    do_bbs_signin=True,
                    do_game_signin=True,
                    phone=str(tajiduo_cfg.get("phone") or ""),
                    password=str(tajiduo_cfg.get("password") or ""),
                    refresh_token=str(tajiduo_cfg.get("refresh_token") or ""),
                    token_rotated_cb=persist_tajiduo_token,
                )
                for line in format_tajiduo_sign_report(result):
                    LOGGER.info("[启动前签到] %s", line)
                    lines.append(f"塔吉多启动前签到: {line}")
                _record_tajiduo_sign_to_tracker(tracker, result)
                _write_sign_status_to_config(
                    TAJIDUO_SIGN_CONFIG_KEY, *_tajiduo_overall(result))
            except Exception as exc:
                LOGGER.error("[启动前签到] 塔吉多签到失败：%s", str(exc), exc_info=True)
                lines.append(f"塔吉多启动前签到: {str(exc)}")
                tracker.record_sign_result("nte", "异环", "BBS", "failed", str(exc))
                tracker.record_sign_result("nte", "异环", "游戏", "failed", str(exc))
        else:
            LOGGER.warning("[启动前签到] 塔吉多已开启启动前签到，但缺少 token 或 deviceid")

    skendfield_cfg = config.get(SKENDFIELD_SIGN_CONFIG_KEY, {})
    if isinstance(skendfield_cfg, dict) and skendfield_cfg.get("startup_sign") and "ArknightsEndfield" in app_keys:
        token = str(skendfield_cfg.get("token") or "").strip()
        server = str(skendfield_cfg.get("server") or "cn").strip()
        if token:
            try:
                proxy_guard()
                LOGGER.info("[启动前签到] 开始执行森空岛终末地签到 (%s)", server)
                result = perform_skendfield_sign(token=token, server=server)
                for line in format_skendfield_sign_report(result):
                    LOGGER.info("[启动前签到] %s", line)
                    lines.append(f"森空岛启动前签到: {line}")
                _record_skendfield_sign_to_tracker(tracker, result)
                _write_sign_status_to_config(
                    SKENDFIELD_SIGN_CONFIG_KEY,
                    "success" if result.get("status") in ("success", "already") else "failed",
                    result.get("message") or "")
            except Exception as exc:
                LOGGER.error("[启动前签到] 森空岛终末地签到失败：%s", str(exc), exc_info=True)
                lines.append(f"森空岛启动前签到: {str(exc)}")
                tracker.record_sign_result("endfield", "终末地", "签到", "failed", str(exc))
        else:
            LOGGER.warning("[启动前签到] 森空岛终末地已开启启动前签到，但缺少 token")

    from ..clients.endfield_protocol import ENDFIELD_PROTOCOL_CONFIG_KEY, perform_query as perform_endfield_protocol_query
    endfield_protocol_cfg = config.get(ENDFIELD_PROTOCOL_CONFIG_KEY, {})
    if isinstance(endfield_protocol_cfg, dict) and endfield_protocol_cfg.get("startup_sign") and "ArknightsEndfield" in app_keys:
        api_key = str(endfield_protocol_cfg.get("api_key") or "").strip()
        framework_token = str(endfield_protocol_cfg.get("framework_token") or "").strip()
        role_id = str(endfield_protocol_cfg.get("role_id") or "").strip()
        server_id = str(endfield_protocol_cfg.get("server_id") or "1").strip()
        if api_key and framework_token and role_id:
            try:
                proxy_guard()
                LOGGER.info("[启动前签到] 开始执行终末地协议终端签到 (role_id=%s)", role_id)
                result = perform_endfield_protocol_query(
                    api_key=api_key, framework_token=framework_token,
                    role_id=role_id, server_id=server_id, query_type="attendance",
                )
                if result and result.get("code") == 0:
                    data = result.get("data", result)
                    msg = f"签到成功: {data.get('message', str(data)[:200])}"
                    lines.append(f"终末地协议终端启动前签到: {msg}")
                    tracker.record_sign_result("endfield", "终末地", "签到(协议终端)", "success", msg)
                    _write_sign_status_to_config(ENDFIELD_PROTOCOL_CONFIG_KEY, "success", msg)
                else:
                    msg = str(result.get("message", str(result)[:200])) if result else "无响应"
                    lines.append(f"终末地协议终端启动前签到: {msg}")
                    tracker.record_sign_result("endfield", "终末地", "签到(协议终端)", "failed", msg)
                    _write_sign_status_to_config(ENDFIELD_PROTOCOL_CONFIG_KEY, "failed", msg)
            except Exception as exc:
                LOGGER.error("[启动前签到] 终末地协议终端签到失败：%s", str(exc), exc_info=True)
                lines.append(f"终末地协议终端启动前签到: {str(exc)}")
                tracker.record_sign_result("endfield", "终末地", "签到(协议终端)", "failed", str(exc))
        else:
            LOGGER.warning("[启动前签到] 终末地协议终端已开启启动前签到，但缺少 api_key/framework_token/role_id")

    if not lines:
        LOGGER.info("[启动前签到] 当前没有需要执行的签到任务")
    else:
        LOGGER.info("[启动前签到] 本轮共生成 %d 条结果", len(lines))

    return lines


def _tajiduo_overall(result: dict):
    """塔吉多整体签到判定：bbs + game[] 均 success/already 才算 success。"""
    bbs = result.get("bbs") or {}
    game = result.get("game") or []
    ok = bbs.get("status") in ("success", "already")
    if game:
        ok = ok and all(g.get("status") in ("success", "already") for g in game)
    message = bbs.get("message") or (
        game[0].get("message", "") if game else "")
    return ("success" if ok else "failed"), message


def _write_sign_status_to_config(section_name: str, status: str, message: str) -> None:
    """把签到结果写入 app_config.json 顶层 {section_name}.last_sign_*。

    与 bridge._update_sign_status 同字段同格式。DailyView 的签到行读这些
    字段（wuwa/endfield/nte 不经 tracker），启动前签到路径此前只写 tracker
    不写配置，导致 UI 显示"今日尚未签到"（2026-10-12 实例：实际已签到成功，
    last_sign_date 却停在 3 个月前）。写失败只告警，不影响签到主流程。

    2026-11-09 收敛：旧实现 load 后绕过 cm.save() 直接 atomic_write_json
    全量落盘——既不走归一化（把全部默认值写进盘），又与 manager 锁外互踩
    （审计 P1-1/P1-2）。现走 cm.update_config 锁内原子读改写。

    2026-11-21 防降级：同一天已有 success/already 时，后续 failed 不覆盖
    （重复执行的启动前签到撞上本地代理未启动，不能把当天真实签到成功改成失败）。
    """
    try:
        today = time.strftime("%Y-%m-%d")

        def _apply(cfg) -> None:
            section = cfg.get(section_name)
            if not isinstance(section, dict):
                section = {}
            prev_date = str(section.get("last_sign_date") or "")
            prev_status = str(section.get("last_sign_status") or "")
            if (
                status == "failed"
                and prev_date == today
                and prev_status in ("success", "already")
            ):
                LOGGER.info(
                    "[启动前签到] 保留今日已成功签到状态: section=%s prev=%s",
                    section_name, prev_status)
                return
            section["last_sign_date"] = today
            section["last_sign_status"] = status
            section["last_sign_message"] = message or ""
            cfg[section_name] = section

        cm.update_config(_apply)
        LOGGER.info("[启动前签到] 签到状态已写入配置: section=%s status=%s",
                    section_name, status)
    except Exception as exc:
        LOGGER.warning("[启动前签到] 写 %s 签到状态失败: %s", section_name, exc)


def _record_mihoyo_sign_to_tracker(tracker: DailyProgressTracker, result: dict):
    """将米游社签到结果写入每日进度。"""
    game_names = {
        "genshin": "原神",
        "honkai_sr": "崩坏：星穹铁道",
        "zzz": "绝区零",
    }
    for game in result.get("games") or []:
        game_key = str(game.get("game_key") or "")
        if not game_key:
            continue
        game_name = game_names.get(game_key, game_key)
        accounts = game.get("accounts") or []
        if not accounts:
            tracker.record_sign_result(game_key, game_name, "米游社", "failed", "当前 Cookie 没有绑定可签到的账号")
            continue
        for account in accounts:
            uid = str(account.get("uid") or "")
            msg = str(account.get("message") or "")
            if account.get("status") == "success":
                tracker.record_sign_result(game_key, game_name, "米游社", "success", msg, uid=uid)
            elif account.get("status") == "already":
                tracker.record_sign_result(game_key, game_name, "米游社", "already", msg, uid=uid)
            else:
                tracker.record_sign_result(game_key, game_name, "米游社", "failed", msg, uid=uid)


def _record_tajiduo_sign_to_tracker(tracker: DailyProgressTracker, result: dict):
    """将塔吉多签到结果写入每日进度。

    game_key 统一用 "nte"（与 DailyView 卡片的 game_key 一致）。
    """
    bbs = result.get("bbs") or {}
    if bbs.get("status") == "success":
        tracker.record_sign_result("nte", "异环", "BBS", "success", bbs.get("message", ""))
    elif bbs.get("status") == "already":
        tracker.record_sign_result("nte", "异环", "BBS", "already", bbs.get("message", ""))
    elif bbs.get("status") == "failed":
        tracker.record_sign_result("nte", "异环", "BBS", "failed", bbs.get("message", ""))
    for game in result.get("game") or []:
        if game.get("status") == "success":
            tracker.record_sign_result("nte", "异环", game.get("name", "游戏"), "success", game.get("message", ""))
        elif game.get("status") == "already":
            tracker.record_sign_result("nte", "异环", game.get("name", "游戏"), "already", game.get("message", ""))
        elif game.get("status") == "failed":
            tracker.record_sign_result("nte", "异环", game.get("name", "游戏"), "failed", game.get("message", ""))


def _resolve_mihoyo_enabled_games(mihoyo_cfg: dict, app_keys: set[str]) -> List[str]:
    enabled = mihoyo_cfg.get("enabled_games") or {}
    app_mapping = {
        "GenshinImpact": "genshin",
        "HonkaiStarRail": "honkai_sr",
        "ZenlessZoneZero": "zzz",
        "ArknightsEndfield": "skendfield",
    }
    selected: List[str] = []
    for app_key, game_key in app_mapping.items():
        if app_key not in app_keys:
            continue
        if isinstance(enabled, dict):
            if bool(enabled.get(game_key, False)):
                selected.append(game_key)
    return selected


def _record_skendfield_sign_to_tracker(tracker: DailyProgressTracker, result: dict):
    """将森空岛终末地签到结果写入每日进度。

    game_key 统一用 "endfield"（与 DailyView 卡片的 game_key 一致），
    避免出现 skendfield / endfield 两张终末地卡片。
    """
    status = result.get("status", "")
    role = result.get("role", "")
    channel = result.get("channel", "")
    msg = result.get("message", "")
    detail = f"{role}({channel}): {msg}" if role else msg
    if status == "success":
        tracker.record_sign_result("endfield", "终末地", "签到", "success", detail)
    elif status == "already":
        tracker.record_sign_result("endfield", "终末地", "签到", "already", detail)
    elif status == "login_failed":
        tracker.record_sign_result("endfield", "终末地", "签到", "failed", f"登录失败: {msg}")
    else:
        tracker.record_sign_result("endfield", "终末地", "签到", "failed", detail)
