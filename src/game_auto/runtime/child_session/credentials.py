"""子会话登录密码：存取 Windows 凭据管理器。

凭据管理器按当前 Windows 用户加密（DPAPI 链），本项目只经 win32cred 写入/读出，
从不落日志、不写任何明文文件。复刻自上游 credentials.py，目标名改为本项目域。
"""

CRED_TARGET = 'game_auto/child-session/localhost'
# Windows 自带的 RDP 凭据也认：用户在 mstsc 里勾过「记住我的凭据」时直接复用
CONNECT_TARGETS = (CRED_TARGET, 'TERMSRV/localhost')


def _decode_blob(blob) -> str:
    if isinstance(blob, str):
        return blob.rstrip('\0')
    if not blob:
        return ''
    # win32cred 返回 bytes：偶数长度按 UTF-16（凭据管理器的写入口径），否则按 UTF-8
    if len(blob) % 2 == 0:
        return blob.decode('utf-16-le', errors='ignore').rstrip('\0')
    return blob.decode('utf-8', errors='ignore').rstrip('\0')


def _read_target(target: str):
    import win32cred
    for cred_type in (win32cred.CRED_TYPE_GENERIC, win32cred.CRED_TYPE_DOMAIN_PASSWORD):
        try:
            cred = win32cred.CredRead(target, cred_type)
        except Exception:
            # 该类型下没有这条凭据属正常，继续试下一个目标
            continue
        user_name = cred.get('UserName') or ''
        password = _decode_blob(cred.get('CredentialBlob'))
        if user_name and password:
            return user_name, password
    return None


def load():
    """本项目自己保存的 (user, password)；没有返回 None。"""
    return _read_target(CRED_TARGET)


def load_for_connect():
    """连接用凭据：先认本项目存的，再认 Windows RDP 自带的。"""
    for target in CONNECT_TARGETS:
        found = _read_target(target)
        if found is not None:
            return found
    return None


def exists() -> bool:
    return load() is not None


def save(user_name: str, password: str) -> None:
    """写入凭据管理器（LOCAL_MACHINE 持久化：只有当前这台机器的当前用户能解）。"""
    import win32cred
    win32cred.CredWrite({
        'Type': win32cred.CRED_TYPE_GENERIC,
        'TargetName': CRED_TARGET,
        'UserName': user_name,
        'CredentialBlob': password,
        'Persist': win32cred.CRED_PERSIST_LOCAL_MACHINE,
        'Comment': 'game_auto child session sign-in',
    }, 0)


def forget() -> bool:
    """删除本项目存的凭据（密码改过后用户主动清掉再重输）。"""
    import win32cred
    try:
        win32cred.CredDelete(CRED_TARGET, win32cred.CRED_TYPE_GENERIC)
        return True
    except Exception as e:  # 目标不存在也按删除成功语义返回 False 交给上层提示
        _ = e
        return False
