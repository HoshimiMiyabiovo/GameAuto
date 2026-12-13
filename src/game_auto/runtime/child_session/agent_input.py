"""子会话内的鼠标键盘输入（pynput / SendInput）。

只在 agent（子会话）里运行：SendInput 发生在子会话，只进子会话自己的输入队列，
主桌面用户的真实键鼠完全不受影响。agent 必须与游戏提权一致——UIPI 会静默丢弃
普通进程发给提权窗口的输入（这是 launcher 默认 --elevated 的原因）。

坐标一律是游戏客户区坐标，在这里换算成子会话的屏幕坐标。
键名归一化见 keys.py；拖拽时序见 drag.py。复刻自上游 agent_input.py。
"""

import time

from game_auto.runtime.child_session.drag import perform_drag
from game_auto.runtime.child_session.keys import XBUTTON1, get_mouse_button, is_mouse_button

# 与 pynput 的 Key 枚举对齐的别名表：宿主侧沿用 ok 系脚本的键名习惯
KEY_MAP = {
    'lshift': 'shift_l', 'rshift': 'shift_r', 'lctrl': 'ctrl_l', 'rctrl': 'ctrl_r',
    'lalt': 'alt_l', 'ralt': 'alt_r', 'lcontrol': 'ctrl_l', 'rcontrol': 'ctrl_r',
    'return': 'enter', 'pageup': 'page_up', 'pagedown': 'page_down', 'capslock': 'caps_lock',
    'numlock': 'num_lock', 'scrolllock': 'scroll_lock', 'printscreen': 'print_screen',
    'windows': 'cmd', 'win': 'cmd', 'command': 'cmd', 'meta': 'cmd',
}
# 游戏在按下前要先看到一次真实的悬停移动才注册 hover
HOVER_SETTLE = 0.08
# 置前尝试次数与每次等待（Windows 前台切换需要时间结算）
FRONT_ATTEMPTS = 3
FRONT_SETTLE = 0.1
# 其它应用可能压在游戏上的标准对话框类（消息框/错误框）
DIALOG_CLASSES = ('#32770',)


class NotInFront(Exception):
    """游戏窗口无法置前，输入没有发出——调用方据此向宿主回传原因。"""


class Input:
    """面向游戏窗口 ``hwnd`` 的鼠标与键盘。"""

    def __init__(self, log=None):
        from pynput import keyboard, mouse
        self.mouse = mouse.Controller()
        self.keyboard = keyboard.Controller()
        self._mouse_module = mouse
        self._keyboard_module = keyboard
        self._log = log or (lambda *args: None)

    # --- 置前守卫 ---------------------------------------------------------------

    def bring_to_front(self, hwnd, point=None) -> bool:
        """确保游戏窗口在前、且 ``point``（屏幕坐标）上没有遮挡，输入才发出去。

        会顺手关掉其它应用弹的标准对话框并抬升游戏；多次尝试后仍不满足返回 False。
        """
        if not hwnd:
            return False
        for _ in range(FRONT_ATTEMPTS):
            blocker = self._blocker(hwnd, point)
            if blocker is None:
                return True
            self._clear(hwnd, blocker, point)
            time.sleep(FRONT_SETTLE)
        blocker = self._blocker(hwnd, point)
        if blocker is None:
            return True
        self._log(f'game window is not in front, blocked by {self._describe(blocker)}')
        return False

    def _pid(self, hwnd):
        import win32process
        try:
            return win32process.GetWindowThreadProcessId(hwnd)[1]
        except Exception as e:
            _ = e  # 窗口已销毁时拿不到 pid，按 0 处理（不会与任何进程相等）
            return 0

    def _is_game(self, window, hwnd):
        """游戏窗口本体，或游戏自己弹出的窗口（它的对话框算游戏 UI）。"""
        return bool(window) and (window == hwnd or self._pid(window) == self._pid(hwnd))

    def _blocker(self, hwnd, point):
        """挡在输入路径上的窗口；0 表示前台是空的。"""
        import win32con
        import win32gui
        foreground = win32gui.GetForegroundWindow()
        if not self._is_game(foreground, hwnd):
            return foreground
        if win32gui.IsIconic(hwnd):
            return 0
        if point is not None:
            try:
                under = win32gui.WindowFromPoint(point)
                root = win32gui.GetAncestor(under, win32con.GA_ROOT) if under else 0
            except Exception:
                root = 0
            if root and not self._is_game(root, hwnd):
                return root
        return None

    def _describe(self, window):
        import win32gui
        if not window:
            return 'nothing (no foreground window)'
        try:
            return f'{win32gui.GetClassName(window)!r} {win32gui.GetWindowText(window)!r}'
        except Exception as e:
            _ = e  # 窗口正被销毁时读不到类名，退化成裸句柄描述
            return str(window)

    def _dismissable(self, window):
        """其它应用的对话框弹窗。只关标准对话框；别的窗口交给「抬升游戏」兜底。"""
        import win32gui
        try:
            return win32gui.IsWindowVisible(window) and win32gui.GetClassName(window) in DIALOG_CLASSES
        except Exception as e:
            _ = e
            return False

    def _clear(self, hwnd, blocker, point):
        import win32con
        import win32gui
        if blocker and self._dismissable(blocker):
            self._log(f'dismissing popup {self._describe(blocker)}')
            try:
                win32gui.PostMessage(blocker, win32con.WM_CLOSE, 0, 0)
            except Exception as e:
                self._log(f'could not close popup: {e}')
            time.sleep(FRONT_SETTLE)
        try:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        except Exception as e:
            self._log(f'restore failed: {e}')
        if win32gui.GetForegroundWindow() != hwnd:
            # Windows 只允许进程在刚收到输入后抢前台；在本会话内轻点一下 Alt 即满足规则
            self.keyboard.press(self._keyboard_module.Key.alt)
            self.keyboard.release(self._keyboard_module.Key.alt)
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception as e:
                self._log(f'SetForegroundWindow failed: {e}')
        if self._blocker(hwnd, point) is None:
            return
        # 仍被盖住（topmost 窗口或前台被拒）：把游戏临时抬到最顶再放下来（不驻留 topmost）
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
        try:
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
            win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except Exception as e:
            self._log(f'raising the game failed: {e}')

    def _front(self, hwnd, x=-1, y=-1):
        """输入只发给游戏：先置前（目标点上无遮挡），否则抛 NotInFront。"""
        point = self._screen(hwnd, x, y) if x >= 0 and y >= 0 else None
        if not self.bring_to_front(hwnd, point):
            import win32gui
            raise NotInFront(f'game window is not in front '
                             f'(foreground: {self._describe(win32gui.GetForegroundWindow())})')

    def _screen(self, hwnd, x, y):
        import win32gui
        return win32gui.ClientToScreen(hwnd, (int(x), int(y)))

    def _button(self, key):
        button = self._mouse_module.Button
        if is_mouse_button(key):
            return button.x1 if get_mouse_button(key) == XBUTTON1 else button.x2
        if key == 'right':
            return button.right
        if key == 'middle':
            return button.middle
        return button.left

    def _key(self, key):
        if not isinstance(key, str):
            return key
        if len(key) == 1:
            return key
        name = KEY_MAP.get(key.lower(), key.lower())
        try:
            return self._keyboard_module.Key[name]
        except KeyError:
            return key

    def _land(self, hwnd, x, y):
        """落在目标点：先偏移 1px 再回来，制造一次「真实移动」让游戏注册 hover。"""
        sx, sy = self._screen(hwnd, x, y)
        self.mouse.position = (sx - 1, sy)
        time.sleep(0.02)
        self.mouse.position = (sx, sy)
        time.sleep(HOVER_SETTLE)

    # --- 鼠标 -------------------------------------------------------------------

    def click(self, hwnd, x=-1, y=-1, key='left', down_time=0.05):
        self._front(hwnd, x, y)
        if x >= 0 and y >= 0:
            self._land(hwnd, x, y)
        button = self._button(key)
        self.mouse.press(button)
        time.sleep(max(down_time, 0.01))
        self.mouse.release(button)

    def mouse_down(self, hwnd, x=-1, y=-1, key='left'):
        self._front(hwnd, x, y)
        if x >= 0 and y >= 0:
            self._land(hwnd, x, y)
        self.mouse.press(self._button(key))

    def mouse_up(self, hwnd, key='left'):
        self.mouse.release(self._button(key))

    def move(self, hwnd, x, y):
        self._front(hwnd, x, y)
        self.mouse.position = self._screen(hwnd, x, y)

    def move_relative(self, hwnd, dx, dy):
        """相对移动（转视角）。Windows 指针加速会对步长做缩放。"""
        self._front(hwnd)
        self.mouse.move(int(dx), int(dy))

    def scroll(self, hwnd, x, y, amount):
        self._front(hwnd, x, y)
        if x >= 0 and y >= 0:
            self.mouse.position = self._screen(hwnd, x, y)
            time.sleep(0.01)
        sign = 1 if amount > 0 else -1
        for _ in range(abs(int(amount))):
            self.mouse.scroll(0, sign)
            time.sleep(0.001)

    def swipe(self, hwnd, from_x, from_y, to_x, to_y, duration=0.5, settle_time=0):
        """左键拖拽，duration 单位秒；时序细节见 drag.perform_drag。"""
        self._front(hwnd, from_x, from_y)
        button = self._button('left')

        def move_held(x, y):
            self.mouse.position = self._screen(hwnd, x, y)

        perform_drag(from_x, from_y, to_x, to_y, duration, settle_time=settle_time,
                     move_held=move_held,
                     move=lambda x, y: self._land(hwnd, x, y),
                     down=lambda x, y: self.mouse.press(button),
                     up=lambda x, y: self.mouse.release(button))

    # --- 键盘 -------------------------------------------------------------------

    def key_down(self, hwnd, key):
        self._front(hwnd)
        if is_mouse_button(key):
            self.mouse.press(self._button(key))
        else:
            self.keyboard.press(self._key(key))

    def key_up(self, hwnd, key):
        if is_mouse_button(key):
            self.mouse.release(self._button(key))
        else:
            self.keyboard.release(self._key(key))

    def send_key(self, hwnd, key, down_time=0.02):
        self.key_down(hwnd, key)
        time.sleep(max(down_time, 0.01))
        self.key_up(hwnd, key)

    def input_text(self, hwnd, text):
        self._front(hwnd)
        self.keyboard.type(str(text))
