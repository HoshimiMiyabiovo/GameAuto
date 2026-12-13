"""鼠标拖拽的时序模板（agent 内 swipe 命令的共享实现）。

每次拖拽都走同一序列，游戏才把它认成拖动：

1. 不按键移到起点并悬停；
2. 按下并短暂保持（很多控件要按住一小会儿才开始拖）;
3. 小步越过 Windows 拖拽阈值（DragDetect / OLE 拖放判定）;
4. smoothstep 缓动滑行，恰好停在终点;
5. 终点附近再蹭几步（落点控件与悬停判定需要终点上有移动）;
6. 按住 ``settle_time``，期间继续轻推终点;
7. 在终点松开——中途任何一步抛异常也在 finally 里松开，绝不留下按死的键。

只有路径与时序在这里；移动/按下/松开由调用方注入。
``duration`` 单位是秒（与上游 ok.device.interaction_methods.drag 一致）。
"""

import math
import time

STEP = 0.01  # 两次移动之间的间隔（秒）
HOVER = 0.05  # 按下前在起点的悬停
HOLD = 0.1  # 按下后、开始移动前的保持
MIN_DURATION = 0.05


def drag_threshold():
    """Windows 认定「拖拽」所需的按住移动像素数（SM_CXDRAG/SM_CYDRAG，至少 4）。"""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        return max(user32.GetSystemMetrics(68), user32.GetSystemMetrics(69), 4)
    except Exception as e:
        _ = e  # 非 Windows/精简系统拿不到指标时按保守阈值处理
        return 4


def drag_path(x1, y1, x2, y2, duration):
    """(x1,y1)→(x2,y2) 的整数路径点：不含起点，恰好落在终点。

    至多每 STEP 秒动一次、总时长约 duration：先以 3 个小步越过拖拽阈值，
    再 smoothstep 缓动滑完全程。
    """
    dist = math.hypot(x2 - x1, y2 - y1)
    if dist < 1:
        return [(round(x2), round(y2))]
    raw = []
    nudge = drag_threshold() + 2
    start = 0.0
    if dist > nudge * 2:
        for i in (1, 2, 3):
            f = nudge * i / 3 / dist
            raw.append((x1 + (x2 - x1) * f, y1 + (y2 - y1) * f))
        start = nudge / dist
    steps = max(4, min(500, int(max(duration, MIN_DURATION) / STEP)))
    for i in range(1, steps + 1):
        t = i / steps
        e = start + (1 - start) * (t * t * (3 - 2 * t))
        raw.append((x1 + (x2 - x1) * e, y1 + (y2 - y1) * e))
    points = []
    for x, y in raw:
        p = (round(x), round(y))
        if not points or points[-1] != p:
            points.append(p)
    points[-1] = (round(x2), round(y2))
    return points


def end_hover(x, y):
    """终点附近的小步移动，最后一步精确落回终点。"""
    x, y = round(x), round(y)
    return [(x + 1, y), (x, y + 1), (x - 1, y), (x, y)]


def perform_drag(x1, y1, x2, y2, duration, *, down, up, move_held, move=None, settle_time=0, hold=HOLD,
                 sleep=time.sleep):
    """用调用方的原语执行整套拖拽。

    down(x, y) / up(x, y)：在某点按下/松开；
    move_held(x, y)：按住状态下的移动；
    move(x, y)：按下前的移动（缺省复用 move_held）。
    duration / settle_time 单位秒。sleep 可注入（测试用假时钟）。
    """
    move = move or move_held
    x1, y1, x2, y2 = round(x1), round(y1), round(x2), round(y2)
    move(x1, y1)
    sleep(HOVER)
    down(x1, y1)
    try:
        sleep(hold)
        for x, y in drag_path(x1, y1, x2, y2, duration):
            move_held(x, y)
            sleep(STEP)
        for x, y in end_hover(x2, y2):
            move_held(x, y)
            sleep(0.03)
        if settle_time and settle_time > 0:
            n = max(1, math.ceil(settle_time / 0.1))
            for _ in range(n):
                sleep(settle_time / n)
                move_held(x2, y2)
    finally:
        up(x2, y2)
