from __future__ import annotations

import threading

from fastapi import APIRouter
from game_auto.settings.paths import PROTECTED_CLICK_SEQUENCES
from game_auto.services.file_ownership import ensure_owner_full_control
from game_auto.ui.webui.state import (
    logger,
    release_running,
    set_last_result,
    try_acquire_running,
    update_queue_state,
)

router = APIRouter(prefix="/api/click-sequences", tags=["clickseq"])

@router.get("")
def list_seq():
    from game_auto.runtime.click_sequence import ClickSequencePlayer
    player = ClickSequencePlayer(logger=logger)
    items=[]
    for n in player.list_sequences():
        try:
            seq = player.load(n)
            items.append({
                "name": n,
                "steps": len(seq.events),
                "created_at": seq.created_at or "",
                "note": seq.note or "",
                "window": seq.window_title_keyword or "",
                "protected": n in PROTECTED_CLICK_SEQUENCES,
            })
        except Exception:
            items.append({"name": n, "steps": 0, "created_at": "", "note": "", "window": "", "protected": n in PROTECTED_CLICK_SEQUENCES})
    # 补充缺失的受保护占位
    existing = {it["name"] for it in items}
    for name in PROTECTED_CLICK_SEQUENCES:
        if name not in existing:
            items.append({"name": name, "steps": 0, "created_at": "", "note": "内置序列缺失，可恢复",
                          "window": "", "protected": True, "missing": True})
    items.sort(key=lambda it: (not it.get("protected", False), it.get("name","")))
    return {"sequences": items}

@router.post("/{name}/play")
def play(name: str, payload: dict = None):
    payload = payload or {}
    try:
        loop = max(1, int(payload.get("loop", 1)))
    except (TypeError, ValueError):
        return {"ok": False, "error": "loop 参数必须是整数"}
    dry = bool(payload.get("dry", False))
    from game_auto.runtime.click_sequence import ClickSequencePlayer
    player = ClickSequencePlayer(logger=logger)
    try:
        seq = player.load(name)
    except FileNotFoundError as e:
        return {"ok": False, "error": str(e)}
    except ValueError as e:
        return {"ok": False, "error": str(e)}

    app_key = f"ClickSeq:{name}"
    label = f"点击回放: {name}" + (" [试跑]" if dry else "")
    queue = [{
        "app_key": app_key,
        "display_name": label,
        "script_choice": "",
        "state": "pending",
    }]
    if not try_acquire_running("webui", queue=queue):
        return {"ok": False, "error": "已有任务运行中"}
    update_queue_state(app_key, "running", label)

    def _bg():
        try:
            ok = player.play(seq, loop=loop, dry_run=dry)
            update_queue_state(app_key, "completed" if ok else "stopped", "回放完成" if ok else "回放中止")
            set_last_result([f"点击回放 {name}: {'完成' if ok else '中止'}"], [])
        except Exception as exc:
            logger.exception("[WebUI] 回放失败 %s", name)
            update_queue_state(app_key, "failed", str(exc))
            set_last_result([f"点击回放失败 {name}: {exc}"], [])
        finally:
            release_running("webui")
            logger.info("[WebUI][运行] 点击回放结束 %s", name)

    try:
        logger.info("[WebUI][运行] 发起%s (loop=%d)", label, loop)
        threading.Thread(target=_bg, daemon=True).start()
    except Exception:
        release_running("webui")
        raise
    return {"ok": True, "started": name, "loop": loop, "dry": dry}

@router.delete("/{name}")
def delete_seq(name: str):
    if name in PROTECTED_CLICK_SEQUENCES:
        return {"ok": False, "error": f"「{name}」为一条龙内置序列，已做防误删保护，禁止删除"}
    from game_auto.runtime.click_sequence import sequence_path
    try:
        p = sequence_path(name)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not p.exists():
        return {"ok": False, "error": "序列不存在"}
    try:
        p.unlink()
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

@router.post("/restore-protected")
def restore():
    import shutil
    from game_auto.settings.paths import CLICK_SEQUENCES_DIR, PROTECTED_BACKUP_DIR
    from game_auto.runtime.click_sequence import sequence_path
    restored=[]
    missing=[]
    for name in PROTECTED_CLICK_SEQUENCES:
        src = sequence_path(name, str(PROTECTED_BACKUP_DIR))
        dst = sequence_path(name, str(CLICK_SEQUENCES_DIR))
        if dst.exists():
            continue
        if src.exists():
            try:
                shutil.copy2(str(src), str(dst))
                ensure_owner_full_control(dst)
                restored.append(name)
            except Exception:
                missing.append(name)
        else:
            missing.append(name)
    return {"ok": True, "restored": restored, "missing": missing}
