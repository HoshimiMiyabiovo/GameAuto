"""按键/鼠标键的归一化助手（agent 内输入链路专用）。

只保留 agent_input 实际用到的最小集合：侧键（XBUTTON）判定与 pynput 键名映射。
复刻自上游 ok.device.interaction_methods.keys 的对应子集，键名约定保持一致，
宿主侧发送的键名与 ok 系脚本生态兼容。
"""

# 侧键标识（与 Win32 XBUTTON1/2 对齐，仅作键名归一化用，不直接参与 SendInput）
XBUTTON1 = 0x0001
XBUTTON2 = 0x0002

# 侧键的键名集合：mouse4/mouse5 是 ok 系脚本的习惯叫法
MOUSE_BUTTON_MAP = {
    'mouse4': XBUTTON1,
    'xbutton1': XBUTTON1,
    'mouse5': XBUTTON2,
    'xbutton2': XBUTTON2,
}


def is_mouse_button(key) -> bool:
    """key 是否指鼠标侧键（'mouse4'/'mouse5'/'xbutton1'/'xbutton2'）。"""
    if not isinstance(key, str):
        return False
    return key.strip().lower() in MOUSE_BUTTON_MAP


def get_mouse_button(key) -> int:
    """key → XBUTTON 常量；不是侧键返回 0。"""
    if not isinstance(key, str):
        return 0
    return MOUSE_BUTTON_MAP.get(key.strip().lower(), 0)
