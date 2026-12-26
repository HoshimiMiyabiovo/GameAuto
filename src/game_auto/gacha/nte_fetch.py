"""异环抽卡在线同步：塔吉多官方接口直拉。

数据源与口径（2026-11-29 实测，协议事实见 docs/conventions/02-credentials-security.md）：
- GET /apihub/awapi/yh/gacha?roleId=（android 认证头，凭据复用签到 tajiduo_sign 段）
  返回 data.gachaDetails[]：每池 {tab, drawCount, rareCount, average, m(保底上限),
  playerOver, details[]}；details[] 是**稀有出货明细**而非逐抽流水——
  每件 {charid, rareCount(距上次出货的抽数), luckyType, time, timeStamp(毫秒)}；
  details[].time 恒为抓取日（疑似数据生成日），出货时间必须用 timeStamp 还原。
- 官方记录疑有约 180 天滚动期：若明细之和 < drawCount，说明早期明细已被清理，
  此时记录口径的「总抽数」只覆盖现存明细，聚合展示必须以 drawCount 为准。
- 物品名来自 /apihub/awapi/yh/characters 字典（fetch_item_names），缺名显示 ID。

与文件导入（nte_analysis）的合并口径：
- 行 schema 与 nte_to_db_records 完全一致（gacha_type 存池显示名）；
- record_id 前缀独立（tajiduo_*），与导出器行在 UNIQUE(game_code, uid, record_id)
  上互不冲突；
- 同一件出货可能同时存在于导出器全量与在线稀有明细（同一物理抽取），落库前按
  (time, item_id) 去重：库里已有同秒同物品且 rank_type 已填的行就丢弃在线行；
  命中行 rank_type 为空（旧版键名漂移写坏的行）则保留在线行，靠
  UNIQUE(record_id) 的 ON CONFLICT 原地补齐 rank_type/raw_json（自愈）。
- 凭据从 app_config tajiduo_sign 段读（与签到同源），token 失效由
  TajiduoClient 自行轮换/重登，轮换结果经 persist_tajiduo_token 回写。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..settings.paths import NTE_TAJIDUO_GACHA_DIR
from ..services.file_ownership import ensure_owner_full_control
from .nte_analysis import NTE_POOL_NAMES
import contextlib

LOGGER = logging.getLogger("GameAutomation")

NTE_GAME_ID = "1289"

# 塔吉多官方池名（tab）→ (uigf_gacha_type, 本项目池显示名)。
# 显示名与导出器口径（NTE_POOL_NAMES）对齐，两路数据才能在同池聚合；
# 未识别的 tab 原样当池名、uigf 码留空（新池上线时先在快照里看原始值再补映射）。
NTE_TAB_POOL_MAP: Dict[str, Tuple[str, str]] = {
    "限定卡池": ("1", NTE_POOL_NAMES["1"]),
    "常驻卡池": ("2", NTE_POOL_NAMES["2"]),
    "弧盘池": ("3", NTE_POOL_NAMES["3"]),
}

_CN_TZ = timezone(timedelta(hours=8))


class TajiduoFetchError(RuntimeError):
    """塔吉多抽卡在线同步失败。"""


def _pool_from_tab(tab: Any) -> Tuple[str, str]:
    text = str(tab or "").strip()
    uigf, display = NTE_TAB_POOL_MAP.get(text, ("", text or "未知卡池"))
    return uigf, display


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _time_from_millis(value: Any) -> str:
    """timeStamp（毫秒，兼容秒）→ UTC+8 的 "%Y-%m-%d %H:%M:%S"；非法返回空串。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    if number < 10 ** 12:  # 秒级时间戳
        number *= 1000
    try:
        return datetime.fromtimestamp(number / 1000.0, _CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return ""


def load_tajiduo_credentials(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """从 app_config 的 tajiduo_sign 段读在线拉取凭据（与签到同源）。

    缺 token 或 deviceid 抛 TajiduoFetchError——此时用户应先去「塔吉多」页登录。
    """
    if cfg is None:
        from ..settings import manager as cfg_manager

        cfg = cfg_manager.load(force=True)
    section = cfg.get("tajiduo_sign", {}) if isinstance(cfg, dict) else {}
    if not isinstance(section, dict):
        section = {}
    creds = {key: str(section.get(key) or "").strip() for key in (
        "token", "deviceid", "uid", "refresh_token", "phone", "password")}
    if not creds["token"] or not creds["deviceid"]:
        raise TajiduoFetchError("塔吉多凭据未配置（token/deviceid 缺失），请先在「塔吉多」页登录")
    return creds


def _build_rows(data: Dict[str, Any], names: Dict[str, str]) -> Tuple[str, str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """把官方 gacha data 展开成 DB 行 + 池快照。

    返回 (uid, rolename, rows, pools)。uid 取 data.roleid（游戏角色 ID，
    与导出器导出的玩家 UID 同一空间）；明细逐件一行，rank_type 固定 "5"
    （官方明细即稀有出货，luckyType 语义官方未明确，原样存 raw_json；
    rareCount 是该件距上次出货的抽数，hub 用它当出货历史垫数）。
    """
    uid = str(data.get("roleid") or "").strip()
    rolename = str(data.get("rolename") or "").strip()
    rows: List[Dict[str, Any]] = []
    pools: List[Dict[str, Any]] = []
    for pool in data.get("gachaDetails") or []:
        if not isinstance(pool, dict):
            continue
        tab = pool.get("tab")
        uigf, display = _pool_from_tab(tab)
        detail_list = [d for d in (pool.get("details") or []) if isinstance(d, dict)]
        seq_by_time: Dict[str, int] = {}
        details: List[Dict[str, Any]] = []
        for detail in detail_list:
            item_id = str(detail.get("charid") or "")
            time_text = _time_from_millis(detail.get("timeStamp"))
            if not item_id or not time_text:
                continue
            seq = seq_by_time.get(time_text, 0) + 1
            seq_by_time[time_text] = seq
            compact = "".join(ch for ch in time_text if ch.isdigit())
            # seq 区分同一秒多件出货；前缀独立，不与导出器 record_id 冲突
            record_id = f"tajiduo_{uid}_{compact}_{uigf or 'x'}_{item_id}_{seq}"
            rows.append({
                "uid": uid,
                "record_id": record_id,
                "gacha_type": display,
                "uigf_gacha_type": uigf,
                "item_id": item_id,
                "name": names.get(item_id, ""),
                "item_type": "weapon" if display == NTE_POOL_NAMES["3"] else "character",
                "rank_type": "5",
                "count": 1,
                "time": time_text,
                "raw_json": json.dumps(
                    dict(detail, pool_tab=str(tab or ""), record_time_from="timeStamp"),
                    ensure_ascii=False),
            })
            details.append({
                "item_id": item_id,
                "name": names.get(item_id, ""),
                "draws": detail.get("rareCount"),
                "time": time_text,
                "luckyType": detail.get("luckyType"),
            })
        pools.append({
            "tab": str(tab or ""),
            "pool_name": display,
            "uigf_gacha_type": uigf,
            "drawCount": pool.get("drawCount"),
            "rareCount": pool.get("rareCount"),
            "average": pool.get("average"),
            "pity_cap": pool.get("m"),
            "playerOver": str(pool.get("playerOver") or ""),
            "latest_time": max((d["time"] for d in details), default=""),
            "detail_count": len(details),
            # 明细垫数和：与 drawCount 比对判断滚动窗口是否完整（详见模块 docstring）
            "draw_sum": sum(_as_int(d.get("draws")) for d in details),
        })
    return uid, rolename, rows, pools


def _dedupe_rows(db, uid: str, rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """按 (time, item_id) 丢掉库里已有的行（导出器全量已含这些物理抽取）。

    例外自愈：命中行 rank_type 为空说明是旧版键名漂移（rarity/raw →
    rank_type/raw_json）写坏的行——保留在线行，靠 UNIQUE(record_id) 的
    ON CONFLICT 原地重写补齐稀有度与 raw_json（record_id 由
    uid/time/pool/item/seq 决定，同源重拉必然同 ID，不会产生重复行）。
    """
    if db is None or not rows:
        return rows, 0
    good: set = set()
    try:
        for record in db.get_gacha_records("nte", uid) or []:
            if isinstance(record, dict):
                key = (str(record.get("time") or ""), str(record.get("item_id") or ""))
                if str(record.get("rank_type") or "").strip():
                    good.add(key)
    except Exception as exc:  # noqa: BLE001 - 读库失败宁可多插也不丢新数据
        LOGGER.warning("[异环抽卡] 在线去重读库失败，跳过去重: %s", exc)
        return rows, 0
    kept = [row for row in rows if (row["time"], row["item_id"]) not in good]
    return kept, len(rows) - len(kept)


def save_snapshot(uid: str, data: Dict[str, Any], pools: List[Dict[str, Any]],
                  rolename: str) -> Optional[Path]:
    """官方 gacha 响应 + 池摘要落盘到 data/cache/nte_tajiduo_gacha/{uid}.json。"""
    if not uid:
        return None
    try:
        NTE_TAJIDUO_GACHA_DIR.mkdir(parents=True, exist_ok=True)
        path = NTE_TAJIDUO_GACHA_DIR / f"{uid}.json"
        payload = {
            "fetched_at": datetime.now(_CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "uid": uid,
            "rolename": rolename,
            "pools": pools,
            "raw": data,
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
        tmp.replace(path)
        ensure_owner_full_control(path)
        return path
    except OSError as exc:
        LOGGER.warning("[异环抽卡] 快照落盘失败: %s", exc)
        return None


def load_snapshot(uid: str) -> Dict[str, Any]:
    """读已落盘的官方快照（hub 合并官方口径用）；缺失/损坏返回空 dict。

    损坏时删除坏文件，下次同步会重建（快照只是缓存，不承载唯一数据）。
    """
    if not uid:
        return {}
    path = NTE_TAJIDUO_GACHA_DIR / f"{uid}.json"
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError) as exc:
        LOGGER.warning("[异环抽卡] 快照读取失败，删除重建: %s", exc)
        with contextlib.suppress(OSError):
            path.unlink()
        return {}


def sync_nte_gacha_online(db=None) -> Dict[str, Any]:
    """在线拉取官方抽卡数据：凭据 → 角色 → gacha → characters → 行 + 快照。

    返回 {"ok", "uid", "rolename", "rows"(去重后 DB 行), "raw_rows",
    "dropped"(去重丢弃数), "pools"(池快照), "names"}；失败抛 TajiduoFetchError。
    db 传 WorkflowDB 时做 (time, item_id) 去重并落快照；传 None 只解析不落盘。
    """
    from ..clients.tajiduo_sign import persist_tajiduo_token, TajiduoClient

    creds = load_tajiduo_credentials()
    client = TajiduoClient(
        token=creds["token"],
        deviceid=creds["deviceid"],
        uid=creds["uid"] or "0",
        phone=creds["phone"],
        password=creds["password"],
        refresh_token=creds["refresh_token"],
        token_rotated_cb=persist_tajiduo_token,
    )

    # 角色 ID：绑定列表里 gameId=1289 的 roleId；拿不到再用 config uid 兜底
    # （老账号 getGameRecordCard 缺绑定时 gacha 接口也拉不出数据，会走错误分支）。
    role_id = ""
    try:
        for card in client.fetch_game_cards() or []:
            if isinstance(card, dict) and str(card.get("gameId")) == NTE_GAME_ID:
                role_id = str((card.get("bindRoleInfo") or {}).get("roleId") or "")
                break
    except Exception as exc:  # noqa: BLE001 - 名片失败不阻塞，roleId 兜底走 config
        LOGGER.warning("[异环抽卡] 游戏名片获取失败: %s", exc)
    if not role_id:
        role_id = creds["uid"]
    if not role_id:
        raise TajiduoFetchError("找不到异环角色 ID（塔吉多未绑定游戏角色）")

    data = client.fetch_gacha(role_id)
    if not isinstance(data, dict) or not isinstance(data.get("gachaDetails"), list):
        raise TajiduoFetchError("官方抽卡接口未返回 gachaDetails（可能 token 失效或角色未绑定）")
    names = client.fetch_item_names(role_id)
    uid, rolename, rows, pools = _build_rows(data, names)
    if not uid:
        raise TajiduoFetchError("官方抽卡响应缺少 roleid，无法归属账号")
    raw_rows = list(rows)
    kept, dropped = _dedupe_rows(db, uid, rows)
    if db is not None:
        save_snapshot(uid, data, pools, rolename)
    LOGGER.info(
        "[异环抽卡] 在线同步完成: uid=%s role=%s pools=%d rows=%d dropped=%d",
        uid, rolename or "-", len(pools), len(kept), dropped,
    )
    return {
        "ok": True,
        "uid": uid,
        "rolename": rolename,
        "rows": kept,
        "raw_rows": raw_rows,
        "dropped": dropped,
        "pools": pools,
        "names": names,
    }
