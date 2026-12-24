"""WebUI 账号密码与会话管理。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import threading
import time
from typing import Dict, Optional

LOGGER = logging.getLogger("GameAutomation.WebUI")

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from game_auto.settings import manager as cfg_manager
from game_auto.services.secure_store import is_available as sec_available, protect, unprotect

# 存储键
WEBUI_SECTION = "webui_auth"
TOKEN_TTL_SEC = 12 * 3600  # 12h
# 内存会话 {token: {username, exp}} 与登录尝试记录，统一加锁防止线程池并发撕裂
_sessions_lock = threading.Lock()
_sessions: Dict[str, dict] = {}
_attempts_lock = threading.Lock()
_login_attempts: Dict[str, list] = {}  # ip -> [ts, ...]

def _pbkdf2_hash(password: str, salt: str) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200000)
    return base64.b64encode(dk).decode("ascii")

def _load_section() -> dict:
    cfg = cfg_manager.load()
    sec = cfg.get(WEBUI_SECTION) or {}
    # 解密 password_hash 若为 dpapi: 前缀（兼容）
    if isinstance(sec.get("password_hash"), str) and sec["password_hash"].startswith("dpapi:"):
        try:
            sec["password_hash"] = unprotect(sec["password_hash"])
        except Exception as exc:
            LOGGER.warning("[WebUI][Auth] password_hash 解密失败，按未登录处理: %s", exc)
    return sec

def _save_section(sec: dict):
    # 2026-11-09 收敛：改走 update_config 锁内原子读改写（审计 P1-1 旁路），
    # 与 GUI/任务线程的并发写不再互相整文档覆盖。
    def _apply(cfg) -> None:
        cfg[WEBUI_SECTION] = _encrypted(sec)

    cfg_manager.update_config(_apply)


def _encrypted(sec: dict) -> dict:
    """password_hash 未加密则 DPAPI 加密后返回副本。"""
    to_save = dict(sec)
    if to_save.get("password_hash") and not str(to_save["password_hash"]).startswith("dpapi:"):
        if sec_available():
            try:
                to_save["password_hash"] = protect(str(to_save["password_hash"]))
            except Exception as exc:
                LOGGER.warning("[WebUI][Auth] password_hash 加密失败，将按明文 hash 落盘: %s", exc)
    return to_save

def has_account() -> bool:
    sec = _load_section()
    return bool(sec.get("username") and sec.get("password_hash") and sec.get("salt"))

def get_username() -> str:
    return str(_load_section().get("username") or "")

def ensure_default_account():
    """首次启动无账号时不强制创建，由 GUI 引导设置；此处仅保证结构存在。"""
    sec = _load_section()
    if not sec:
        return
    # 若旧明文密码仍以明文存于 password_hash（无 dpapi 前缀且非空），尝试加密回写
    ph = str(sec.get("password_hash") or "")
    if ph and not ph.startswith("dpapi:") and sec_available():
        try:
            sec["password_hash"] = protect(ph)
            _save_section(sec)
        except Exception as exc:
            LOGGER.warning("[WebUI][Auth] 旧明文 password_hash 加密迁移失败: %s", exc)

def set_account(username: str, password: str):
    username = str(username or "").strip()
    password = str(password or "")
    if not username or not password:
        raise ValueError("账号与密码不能为空")
    if len(username) < 3 or len(username) > 32:
        raise ValueError("账号长度 3-32")
    if len(password) < 6 or len(password) > 64:
        raise ValueError("密码长度 6-64")
    salt = secrets.token_hex(16)
    phash = _pbkdf2_hash(password, salt)
    sec = {
        "username": username,
        "salt": salt,
        "password_hash": phash,
        "updated_at": int(time.time()),
    }
    _save_section(sec)
    # 改密/重设账号后让已有 WebUI 会话立即失效
    with _sessions_lock:
        _sessions.clear()

def verify_password(password: str) -> bool:
    sec = _load_section()
    salt = str(sec.get("salt") or "")
    expect = str(sec.get("password_hash") or "")
    if not salt or not expect:
        return False
    # 若 expect 仍为 dpapi 密文，解密
    if expect.startswith("dpapi:"):
        try:
            expect = unprotect(expect)
        except Exception:
            return False
    calc = _pbkdf2_hash(str(password or ""), salt)
    return hmac.compare_digest(calc, expect)

def create_session(username: str) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with _sessions_lock:
        _sessions[token] = {"username": username, "exp": now + TOKEN_TTL_SEC}
        # 清理过期
        for k in list(_sessions.keys()):
            if _sessions[k].get("exp", 0) < now:
                _sessions.pop(k, None)
        # 容量上限（审计 P3）：单用户本机场景正常只有个位数会话；上限防异常
        # 累积（改密清会话之外的唯一泄漏面是进程长期不重启+反复登录）
        if len(_sessions) > 64:
            for k, _ in sorted(_sessions.items(), key=lambda kv: kv[1].get("exp", 0))[: len(_sessions) - 64]:
                _sessions.pop(k, None)
    return token

def verify_token(token: str) -> Optional[str]:
    if not token:
        return None
    now = int(time.time())
    with _sessions_lock:
        info = _sessions.get(token)
        if not info:
            return None
        if int(info.get("exp", 0)) < now:
            _sessions.pop(token, None)
            return None
        return str(info.get("username"))

def destroy_session(token: str):
    if not token:
        return
    with _sessions_lock:
        _sessions.pop(token, None)

def check_rate_limit(ip: str) -> bool:
    now = time.time()
    with _attempts_lock:
        lst = _login_attempts.get(ip, [])
        # 清理 60s 外
        lst = [t for t in lst if now - t < 60]
        if len(lst) >= 5:
            _login_attempts[ip] = lst
            return False
        lst.append(now)
        _login_attempts[ip] = lst
        # 容量上限（审计 P3）：只保留最近活跃的 IP 桶，防伪造源 IP 灌爆 dict
        if len(_login_attempts) > 256:
            for k in list(_login_attempts.keys())[: len(_login_attempts) - 256]:
                _login_attempts.pop(k, None)
        return True

def get_token_from_request(request: HTTPConnection) -> str:
    # Header Authorization: Bearer <token>  或 Cookie webui_token（不接受 query 参数）
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    ck = request.cookies.get("webui_token") or ""
    if ck:
        return ck.strip()
    return ""

def require_auth(request: HTTPConnection) -> str:
    token = get_token_from_request(request)
    user = verify_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    return user
