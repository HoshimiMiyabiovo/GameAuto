# -*- coding: utf-8 -*-
"""终末地「分拣吧！管礼员」小游戏自动分拣任务回归（2026-12-29 建，2026-12-31 实机纠偏重写）。

玩法（2026-12-31 实机通关初级后定稿）：礼盒**从左往右**走；盒心进入右侧黄色分拣区
（投递窗口默认 0.585W~0.672W）时按对应键；三行收货口 J/K/L 会在一局内**换位**，必须
每帧读右侧图例图标；COMBO TIME 的炫彩礼盒列车由冷色盒体二次检测拆开；回合结束只认
结算页（右下「下一关」=通关成功、「重新开始」=通关失败）。本套件锁定 ok-ef 自定义任务
tools/ok_ef_tasks/gift_sorting_task.py 的离线纯函数与契约：

1. 画面锚点 fail-closed（仅用于启动判定；COMBO TIME 时锚点会失效）；
2. 礼盒检测：主差分（12-29 实机四帧布局）+ 冷色盒体二次检测（炫彩连片拆开、白盒去重）；
3. 颜色分类：红/绿/白/违禁品/未知，以及炫彩实测白/蓝紫中位色；
4. 图例映射：六种排列、遮挡/动画返回 None、换位稳定器不采用动画中间排列；
5. 追踪：向右进入投递窗口只按一次、窗口边界、映射未就绪延迟按、多盒并行、变色续轨；
6. 任务契约：类名/任务名/配置键/内嵌结算模板/结果标记/安装副本一致；
7. 运行流程：正常按键+结算成功/失败、换位跟随、COMBO 锚点失效不误判、炫彩按键、
   失焦抢前台/虚化点击恢复/UIPlatform 抓屏、始终失焦/非小游戏准确报因、按键守卫。

跑法：.venv/Scripts/python.exe tests/suite_endfield_gift_sorting_20261229.py
"""

import ast
import importlib.util
import itertools
import logging
import sys
import types
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TASK_SOURCE = PROJECT_ROOT / "tools" / "ok_ef_tasks" / "gift_sorting_task.py"
INSTALLED_SOURCE = (
    PROJECT_ROOT.parent
    / "autoGame"
    / "ok-ef"
    / "data"
    / "apps"
    / "ok-ef"
    / "working"
    / "ok_tasks"
    / "gift_sorting_task.py"
)
RESULT_PREFIX = "GiftSortingTask:GiftSortingResult:"

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


def _load_task_module():
    """按 stub 依赖加载仓库内 ok-ef 自定义任务模块（不碰 ok-ef 运行环境）。"""
    saved = {}
    names = (
        "ok",
        "src",
        "src.tasks",
        "src.tasks.mixin",
        "src.tasks.mixin.common",
    )
    for name in names:
        saved[name] = sys.modules.get(name)

    ok_mod = types.ModuleType("ok")

    class _Logger:
        @staticmethod
        def get_logger(name):
            return logging.getLogger(name)

    class TaskDisabledException(Exception):
        pass

    ok_mod.Logger = _Logger
    ok_mod.TaskDisabledException = TaskDisabledException
    sys.modules["ok"] = ok_mod
    for pkg in ("src", "src.tasks", "src.tasks.mixin"):
        pkg_mod = types.ModuleType(pkg)
        pkg_mod.__path__ = []
        sys.modules[pkg] = pkg_mod

    class Common:
        pass

    common_mod = types.ModuleType("src.tasks.mixin.common")
    common_mod.Common = Common
    sys.modules["src.tasks.mixin.common"] = common_mod
    try:
        spec = importlib.util.spec_from_file_location("gift_sorting_task_under_test", TASK_SOURCE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for name, value in saved.items():
            if value is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = value


MOD = _load_task_module()


DEFAULT_MAPPING = {"top": "green", "mid": "white", "bottom": "red"}
LEGEND_FILL_BGR = {
    "green": (60, 180, 180),   # RGB(180,180,60) 黄绿图标
    "red": (110, 90, 220),     # RGB(220,90,110) 粉红图标
    "white": (235, 240, 240),  # 白色/棕色六边形图标 → 两色都不够
}


def make_frame(boxes, width=1920, height=1080):
    """合成与小游戏实机同构的帧：灰底→浅黄渐变底 + 指定礼盒色块。

    boxes: [(cx 比例, RGB)]。只画检测会读到的传送带区域和两个锚点区域，
    底色分段按实机截图逐列取色标定（0.44w 起渐变、0.60w 起纯黄底）。
    """
    img = np.zeros((height, width, 3), dtype=np.uint8)
    gray = (102, 102, 102)  # BGR
    tan = (101, 156, 170)
    for x in range(width):
        r = x / float(width)
        t = min(1.0, max(0.0, (r - 0.44) / (0.60 - 0.44)))
        img[:, x, :] = tuple(int(round(gray[c] + (tan[c] - gray[c]) * t)) for c in range(3))
    for cx, rgb in boxes:
        draw_box(img, cx, rgb)
    return img


def draw_box(img, cx, rgb):
    """在合成帧上画一个礼盒色块（尺寸/位置按实机盒 bbox ≈0.044W x 0.078H）。"""
    height, width = img.shape[:2]
    bgr = (rgb[2], rgb[1], rgb[0])
    x0 = int(round((cx - 0.022) * width))
    x1 = int(round((cx + 0.022) * width))
    y0 = int(round((0.541 - 0.039) * height))
    y1 = int(round((0.541 + 0.039) * height))
    img[y0:y1, x0:x1, :] = bgr


def paint_legend(frame, mapping):
    """把三行图例图标区涂成对应颜色（模拟图例行排列）。"""
    height, width = frame.shape[:2]
    rows = dict(MOD.LEGEND_ROWS)
    for row, kind in mapping.items():
        fx0, fx1, fy0, fy1 = rows[row]
        frame[int(round(fy0 * height)):int(round(fy1 * height)),
              int(round(fx0 * width)):int(round(fx1 * width))] = LEGEND_FILL_BGR[kind]
    return frame


def make_play_frame(boxes, mapping=None):
    """小游戏对局帧：锚点双命中 + 图例可读 + 指定礼盒。"""
    return paint_legend(make_frame(boxes), mapping or DEFAULT_MAPPING)


def make_combo_frame(boxes, mapping=None):
    """COMBO TIME 帧：灰带被庆典光效盖住（锚点失效）、图例仍可读、带炫彩礼盒。"""
    img = make_play_frame(boxes, mapping)
    height, width = img.shape[:2]
    img[int(0.51 * height):int(0.58 * height), int(0.17 * width):int(0.30 * width)] = (40, 140, 230)
    return img


REGION_MAPPING = {"top": "gu", "mid": "wu", "bottom": "bai"}


def paint_region_legend(frame, mapping):
    """把三行图例区贴上内嵌的地区徽标模板（模拟地区模式图例 / 换位）。"""
    import cv2

    height, width = frame.shape[:2]
    rows = dict(MOD.LEGEND_ROWS)
    tpls = MOD._region_templates()["icon"]
    scale = width / 1920.0
    for row, kind in mapping.items():
        fx0, _fx1, fy0, _fy1 = rows[row]
        tpl = tpls[kind]
        tw, th = max(4, int(round(tpl.shape[1] * scale))), max(4, int(round(tpl.shape[0] * scale)))
        t = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
        x0, y0 = int(round(fx0 * width)), int(round(fy0 * height))
        frame[y0:y0 + th, x0:x0 + tw] = t
    return frame


def draw_region_box(img, cx, kind):
    """在合成帧上画地区礼盒：白盒+青丝带，正面下半部贴地区徽标模板。"""
    import cv2

    tpl = MOD._region_templates()["badge"][kind]
    height, width = img.shape[:2]
    scale = width / 1920.0
    x0 = int(round((cx - 0.022) * width))
    x1 = int(round((cx + 0.022) * width))
    y0 = int(round((0.541 - 0.039) * height))
    y1 = int(round((0.541 + 0.039) * height))
    img[y0:y1, x0:x1, :] = (248, 247, 246)  # 白盒体（BGR）
    ry0 = y0 + int(0.22 * (y1 - y0))
    ry1 = y0 + int(0.36 * (y1 - y0))
    img[ry0:ry1, x0 + 4:x1 - 4, :] = (190, 180, 95)  # 青色丝带（BGR）
    tw, th = max(4, int(round(tpl.shape[1] * scale * 0.9))), max(4, int(round(tpl.shape[0] * scale * 0.9)))
    t = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
    tx = (x0 + x1) // 2 - tw // 2
    ty = y0 + int(0.68 * (y1 - y0)) - th // 2
    img[ty:ty + th, tx:tx + tw] = t


def make_region_play_frame(boxes, mapping=None):
    """地区模式对局帧：锚点双命中 + 地区图例 + 白盒/地区徽标礼盒。boxes: [(cx, kind)]。"""
    img = paint_region_legend(make_frame([]), mapping or REGION_MAPPING)
    for cx, kind in boxes:
        draw_region_box(img, cx, kind)
    return img


def make_cool_train_frame():
    """三只炫彩礼盒被放射光连成一片：主差分整块丢弃，冷色盒体二次检测应拆出 3 只。"""
    img = make_frame([])
    height, width = img.shape[:2]
    img[int(0.505 * height):int(0.585 * height), int(0.16 * width):int(0.41 * width)] = (144, 198, 209)
    for cx in (0.20, 0.28, 0.36):
        draw_box(img, cx, (186, 194, 244))
    return img


def make_result_frame(status):
    """结算页帧：在合成帧底部贴内嵌的右下按钮模板（success/failure）。"""
    import cv2

    img = make_frame([])
    tpl = MOD._result_templates()[status]
    big = cv2.resize(tpl, (tpl.shape[1] * 2, tpl.shape[0] * 2), interpolation=cv2.INTER_LINEAR)
    x, y = 974, 833
    img[y:y + big.shape[0], x:x + big.shape[1]] = big
    return img


# 2026-12-29 四张实机截图（1919x1079）实测盒心 x/屏宽 与分类
REAL_FRAMES = [
    [(0.3158, "red", (222, 89, 108)), (0.4404, "white", (210, 218, 224))],
    [(0.3348, "red", (227, 100, 116)), (0.6926, "red", (216, 96, 106))],
    [(0.2353, "green", (181, 177, 64)), (0.5582, "green", (177, 175, 64))],
    [(0.4004, "white", (137, 205, 215)), (0.6616, "white", (176, 196, 208))],
]


# ---------------------------------------------------------------------------
# 1. 画面锚点 fail-closed
# ---------------------------------------------------------------------------
def test_screen_anchor():
    print("== 画面锚点 fail-closed ==")
    import numpy as np

    good = make_frame([])
    check("合成小游戏底图锚点命中", MOD.is_sorting_screen(good) is True)
    check("None 帧不算小游戏", MOD.is_sorting_screen(None) is False)
    check("黑帧不算小游戏", MOD.is_sorting_screen(np.zeros((1079, 1919, 3), np.uint8)) is False)
    check("纯灰帧（只有左半锚点）不算",
          MOD.is_sorting_screen(np.full((1079, 1919, 3), (102, 102, 102), np.uint8)) is False)
    check("纯黄帧（只有右半锚点）不算",
          MOD.is_sorting_screen(np.full((1079, 1919, 3), (101, 156, 170), np.uint8)) is False)
    rng = np.random.default_rng(7)
    noise = rng.integers(0, 256, (900, 1600, 3), dtype=np.uint8)
    check("随机噪声帧不算小游戏", MOD.is_sorting_screen(noise) is False)
    # 礼盒压在锚点区上时仍要认得出（实机最低占比 0.485 / 0.611）
    busy = make_frame([(0.20, (222, 89, 108)), (0.65, (210, 218, 224))])
    check("锚点区被礼盒压住仍算小游戏", MOD.is_sorting_screen(busy) is True)


# ---------------------------------------------------------------------------
# 2. 礼盒检测（实机四帧布局合成夹具）
# ---------------------------------------------------------------------------
def test_detect_real_layouts():
    print("== 礼盒检测（四张实机布局）==")
    for idx, frame_boxes in enumerate(REAL_FRAMES):
        boxes = [(cx, rgb) for cx, _kind, rgb in frame_boxes]
        gifts = MOD.detect_gifts(make_frame(boxes))
        expected = [(cx, kind) for cx, kind, _rgb in frame_boxes]
        check(f"实机帧{idx + 1}: 检出 {len(expected)} 个礼盒", len(gifts) == len(expected), str(gifts))
        if len(gifts) == len(expected):
            for gift, (cx, kind) in zip(gifts, expected, strict=True):
                check(
                    f"实机帧{idx + 1}: x≈{cx:.3f} 分类={kind}",
                    abs(gift["cx"] - cx) <= 0.006 and gift["kind"] == kind,
                    f"cx={gift['cx']:.4f} kind={gift['kind']} rgb={gift['rgb']}",
                )
                check(
                    f"实机帧{idx + 1}: y≈0.54 在腰线带内",
                    abs(gift["cy"] - 0.541) <= 0.01,
                    str(gift["cy"]),
                )
    # 无盒画面返回空
    check("空传送带检出 0 个", MOD.detect_gifts(make_frame([])) == [])
    check("None 帧返回空列表", MOD.detect_gifts(None) == [])


def test_detect_resolutions_and_noise():
    print("== 分辨率缩放与噪点过滤 ==")
    for w, h in ((1600, 900), (1280, 720)):
        boxes = [(0.2353, (181, 177, 64)), (0.5582, (177, 175, 64))]
        frame = make_frame(boxes, width=w, height=h)
        gifts = MOD.detect_gifts(frame)
        ok = (
            len(gifts) == 2
            and all(g["kind"] == "green" for g in gifts)
            and abs(gifts[0]["cx"] - 0.2353) <= 0.008
            and abs(gifts[1]["cx"] - 0.5582) <= 0.008
        )
        check(f"{w}x{h} 缩放帧检出 2 个绿盒", ok, str(gifts))
        check(f"{w}x{h} 画面锚点命中", MOD.is_sorting_screen(frame) is True)

    noisy = make_frame([])
    # 传送带上方随机撒 3~4px 小亮点，形态学 + 面积门槛应全部滤掉
    for i in range(12):
        x = 400 + i * 60
        y = 590
        noisy[y:y + 4, x:x + 4, :] = (60, 220, 60)
    check("小噪点不误检成礼盒", MOD.detect_gifts(noisy) == [], str(MOD.detect_gifts(noisy)))
    # 左侧收纳机区域（<0.17w）的亮块不在检测范围
    machine = make_frame([])
    machine[560:640, 200:280, :] = (200, 200, 200)
    check("左侧机器区亮块不检出", MOD.detect_gifts(machine) == [])


# ---------------------------------------------------------------------------
# 3. 颜色分类
# ---------------------------------------------------------------------------
def test_classify():
    print("== 礼盒颜色分类 ==")
    cases = [
        ((222, 89, 108), "red", "粉红波点圆盒实测中位数"),
        ((227, 100, 116), "red", "粉红方盒实测中位数"),
        ((216, 96, 106), "red", "黄底区粉红盒实测中位数"),
        ((181, 177, 64), "green", "浅绿橙结圆盒实测中位数"),
        ((177, 175, 64), "green", "浅绿圆盒实测中位数"),
        ((210, 218, 224), "white", "白盒蓝结实测中位数"),
        ((176, 196, 208), "white", "白盒实测中位数"),
        ((137, 205, 215), "white", "浅青珠光盒（任意色可消）实测中位数"),
        ((222, 156, 181), "forbidden", "违禁品·粉色毒蘑菇实测中位数（2026-12-30 实机帧）"),
        ((230, 150, 170), "forbidden", "偏粉的毒蘑菇不误判红"),
        ((117, 115, 112), "forbidden", "暗色物体"),
        ((60, 45, 35), "forbidden", "深棕骷髅箱假设色"),
        ((150, 90, 60), "forbidden", "棕色骷髅箱假设色"),
        ((170, 156, 101), "unknown", "浅黄底不误判绿"),
        ((200, 120, 220), "unknown", "紫色不误判白"),
    ]
    for rgb, expected, label in cases:
        got = MOD.classify_gift((rgb[2], rgb[1], rgb[0]))
        check(f"{label} RGB={rgb} -> {expected}", got == expected, f"got={got}")


# ---------------------------------------------------------------------------
# 4. 图例映射（每帧读图标 + 换位稳定器）
# ---------------------------------------------------------------------------
def test_legend_mapping_and_permutations():
    print("== 图例映射：六种排列 / 不可读 ==")
    rows = ["top", "mid", "bottom"]
    for perm in itertools.permutations(["green", "white", "red"]):
        mapping = dict(zip(rows, perm, strict=True))
        frame = paint_legend(make_frame([]), mapping)
        got = MOD.read_legend_mapping(frame)
        check(f"排列 {mapping} 可读", got == mapping, str(got))
    bare = make_frame([])
    check("无图例（未进游戏/模式选择）返回 None", MOD.read_legend_mapping(bare) is None)
    all_white = paint_legend(make_frame([]), {"top": "white", "mid": "white", "bottom": "white"})
    check("三行全白（图例被遮挡/动画）返回 None", MOD.read_legend_mapping(all_white) is None)
    check("None 帧返回 None", MOD.read_legend_mapping(None) is None)


def test_legend_tracker_stability():
    print("== 图例换位稳定器：动画中间排列不采用 ==")
    m1 = {"top": "green", "mid": "white", "bottom": "red"}
    m2 = {"top": "white", "mid": "red", "bottom": "green"}
    lt = MOD.LegendTracker(min_frames=3)
    check("连续 2 帧不足不采用", lt.update(m1) is None and lt.update(m1) is None)
    check("连续 3 帧一致才采用", lt.update(m1) == m1 and lt.changes == 1)
    check("单帧 None 不清空已稳定映射", lt.update(None) == m1 and lt.stable == m1)
    check("换位首帧立刻清空稳定映射", lt.update(m2) is None and lt.stable is None)
    check("换位动画中间只有 2 帧 → 不采用", lt.update(m2) is None)
    check("新排列稳定 3 帧后采用", lt.update(m2) == m2 and lt.changes == 2)
    check("同排列继续不重复计换位", lt.update(m2) == m2 and lt.changes == 2)


def test_region_mode():
    print("== 地区模式（中级）：图例六种排列 / 徽标分类 / 违禁品 / 稳定器 ==")
    rows = ["top", "mid", "bottom"]
    for perm in itertools.permutations(["gu", "wu", "bai"]):
        mapping = dict(zip(rows, perm, strict=True))
        frame = paint_region_legend(make_frame([]), mapping)
        got = MOD.read_legend_mapping(frame)
        got_region = MOD.read_legend_mapping(frame, MOD.MODE_REGION)
        check(f"地区排列 {mapping} 自动模式可读", got == mapping, str(got))
        check(f"地区排列 {mapping} 指定地区可读", got_region == mapping, str(got_region))
    check("颜色模式帧在指定地区模式下读不出（不误判）",
          MOD.read_legend_mapping(make_play_frame([]), MOD.MODE_REGION) is None)
    check("颜色模式帧自动模式仍读颜色图例",
          MOD.read_legend_mapping(make_play_frame([])) == DEFAULT_MAPPING)
    for kind, label in (("gu", "谷地"), ("wu", "武陵"), ("bai", "白垩洲")):
        frame = make_region_play_frame([(0.60, kind)])
        gifts = MOD.detect_all_gifts(frame, MOD.MODE_REGION)
        ok = len(gifts) == 1 and gifts[0]["kind"] == kind and abs(gifts[0]["cx"] - 0.60) <= 0.01
        check(f"白盒+徽标 {label} 检出并分类为 {kind}", ok, str(gifts))
        check(f"颜色模式默认检测不把地区礼盒判成 {kind}", MOD.detect_all_gifts(frame)[0]["kind"] != kind
              if MOD.detect_all_gifts(frame) else False)
    # 违禁品：粉色毒蘑菇 / 无青丝带的灰色尖刺球 → forbidden；蓝紫炫彩白盒 → unknown（顶行普通口）
    for rgb, name in (((222, 156, 181), "粉色毒蘑菇"), ((150, 150, 150), "灰色尖刺球")):
        frame = make_frame([(0.60, rgb)])
        gifts = MOD.detect_all_gifts(frame, MOD.MODE_REGION)
        check(f"违禁品·{name} 分类 forbidden", len(gifts) == 1 and gifts[0]["kind"] == "forbidden", str(gifts))
    cool = make_frame([(0.60, (186, 194, 244))])
    gifts = MOD.detect_all_gifts(cool, MOD.MODE_REGION)
    check("炫彩礼盒（无地区徽标）→ unknown（按顶行普通口）",
          len(gifts) == 1 and gifts[0]["kind"] == "unknown", str(gifts))
    # 地区图例换位稳定器
    m1 = {"top": "gu", "mid": "wu", "bottom": "bai"}
    m2 = {"top": "bai", "mid": "gu", "bottom": "wu"}
    lt = MOD.LegendTracker(min_frames=3)
    check("地区图例连续 2 帧不采用", lt.update(m1) is None and lt.update(m1) is None)
    check("地区图例稳定后采用并标记模式 region",
          lt.update(m1) == m1 and lt.mode == MOD.MODE_REGION, f"{lt.stable} {lt.mode}")
    check("地区图例换位首帧清空稳定映射", lt.update(m2) is None and lt.stable is None)
    lt.update(m2)
    check("地区图例换位稳定 3 帧后采用", lt.update(m2) == m2 and lt.changes == 2)
    # 真实参考帧（本机 artifacts 存在时才跑）
    art = PROJECT_ROOT / "data" / "artifacts"
    for name, fname in (
        ("实机地区对局", "ref_endfield_gift_sorting_region_20261231.png"),
        ("实机地区教程", "ref_endfield_gift_sorting_region_tutorial_20261231.png"),
    ):
        path = art / fname
        if path.is_file():
            import cv2

            img = cv2.imread(str(path))
            got = MOD.read_legend_mapping(img)
            check(f"{name} 图例=谷地/武陵/白垩洲", got == REGION_MAPPING, str(got))
        else:
            print(f"  SKIP {name} 参考帧不存在: {path}")
    path = art / "ref_endfield_gift_sorting_normal_20261231.png"
    if path.is_file():
        import cv2

        img = cv2.imread(str(path))
        check("实机颜色对局帧自动模式仍读颜色图例",
              MOD.read_legend_mapping(img) == DEFAULT_MAPPING, str(MOD.read_legend_mapping(img)))
    else:
        print(f"  SKIP 实机颜色对局参考帧不存在: {path}")


# ---------------------------------------------------------------------------
# 5. 炫彩礼盒二次检测 + 结算页识别
# ---------------------------------------------------------------------------
def test_cool_detection_and_merge():
    print("== 炫彩礼盒二次检测（COMBO TIME 连片）==")
    frame = make_cool_train_frame()
    check("主差分把连片炫彩整块丢弃（不是判成盒子）", MOD.detect_gifts(frame) == [], str(MOD.detect_gifts(frame)))
    cool = MOD.detect_cool_gifts(frame)
    check("冷色盒体二次检测拆出 3 个盒子", len(cool) == 3, str(cool))
    if len(cool) == 3:
        for got, expect in zip(cool, (0.20, 0.28, 0.36), strict=True):
            check(f"炫彩 cx≈{expect:.2f} 分类为白", abs(got["cx"] - expect) <= 0.012 and got["kind"] == "white", str(got))
        check("冷色检测来源标记 cool", all(g["source"] == "cool" for g in cool))
    merged = MOD.detect_all_gifts(frame)
    check("合并检测返回 3 个", len(merged) == 3, str(merged))
    single = make_frame([(0.30, (210, 218, 224))])
    merged_single = MOD.detect_all_gifts(single)
    check("普通白盒主/二次检测同位置去重 → 1 个且取主检测",
          len(merged_single) == 1 and merged_single[0]["source"] == "main", str(merged_single))
    warm = make_frame([(0.30, (222, 89, 108)), (0.50, (181, 177, 64))])
    check("红/绿盒不进冷色掩码", MOD.detect_cool_gifts(warm) == [], str(MOD.detect_cool_gifts(warm)))
    check("None 帧安全", MOD.detect_cool_gifts(None) == [] and MOD.detect_all_gifts(None) == [])


def test_combo_frame_anchor_invalid():
    print("== COMBO TIME 帧：锚点失效但图例仍可读 ==")
    frame = make_combo_frame([])
    check("灰带被庆典光效盖住 → 锚点不命中", MOD.is_sorting_screen(frame) is False)
    check("图例仍可读", MOD.read_legend_mapping(frame) == DEFAULT_MAPPING)


def test_result_screen_detection():
    print("== 结算页识别（下一关=通关成功 / 重新开始=通关失败）==")
    check("通关成功帧", MOD.detect_result_screen(make_result_frame("success")) == "success")
    check("通关失败帧", MOD.detect_result_screen(make_result_frame("failure")) == "failure")
    check("小游戏对局帧不是结算", MOD.detect_result_screen(make_play_frame([])) is None)
    check("COMBO 帧不是结算", MOD.detect_result_screen(make_combo_frame([])) is None)
    check("None/黑帧不是结算",
          MOD.detect_result_screen(None) is None
          and MOD.detect_result_screen(np.zeros((1080, 1920, 3), np.uint8)) is None)


# ---------------------------------------------------------------------------
# 6. 追踪（向右投递窗口）与任务配置/契约
# ---------------------------------------------------------------------------
def _gift(cx, kind="red"):
    return {"cx": cx, "cy": 0.54, "kind": kind, "rgb": (222, 89, 108), "bbox": (0, 0, 80, 80)}


def test_tracker_presses_in_window_once():
    print("== 追踪：进入投递窗口按一次 ==")
    tr = MOD.SortingTracker(press_start=0.585, press_end=0.672)
    timeline = [0.50, 0.55, 0.58, 0.5849, 0.5852, 0.60, 0.64, 0.67, 0.672, 0.68, 0.70]
    events = []
    for i, cx in enumerate(timeline):
        evs = tr.update([_gift(cx)], now=i * 0.05, key_resolver=lambda kind: "l")
        events.extend((i, ev) for ev in evs)
    presses = [e for e in events if e[1]["event"] == "press"]
    check("窗口前不按、进入窗口只按 1 次", len(presses) == 1 and len(events) == 1, str(events))
    check("按键帧=盒心首次 >=0.585 的那帧（0.5852）", bool(presses) and presses[0][0] == 4, str(presses))
    if presses:
        ev = presses[0][1]
        check("press 事件带 kind/cx/key/rgb",
              ev["kind"] == "red" and ev["key"] == "l" and ev["cx"] == 0.5852
              and ev["rgb"] == (222, 89, 108), str(ev))
    check("total_presses=1", tr.total_presses == 1, str(tr.total_presses))


def test_tracker_window_boundaries_and_late():
    print("== 追踪：窗口边界 / 越过窗口只报一次 too_late ==")
    tr = MOD.SortingTracker()
    evs = tr.update([_gift(0.5849)], now=0.0, key_resolver=lambda k: "l")
    check("0.5849 未进窗口不按", evs == [], str(evs))
    evs = tr.update([_gift(0.585)], now=0.05, key_resolver=lambda k: "l")
    check("0.585 进窗口按下", len(evs) == 1 and evs[0]["event"] == "press", str(evs))
    tr2 = MOD.SortingTracker()
    evs = tr2.update([_gift(0.672)], now=0.0, key_resolver=lambda k: "l")
    check("0.672 窗口终点仍按", len(evs) == 1 and evs[0]["event"] == "press", str(evs))
    tr3 = MOD.SortingTracker()
    evs1 = tr3.update([_gift(0.6721)], now=0.0, key_resolver=lambda k: "l")
    evs2 = tr3.update([_gift(0.70)], now=0.05, key_resolver=lambda k: "l")
    check("0.6721 越过窗口 → too_late 不按",
          len(evs1) == 1 and evs1[0]["event"] == "too_late" and tr3.total_presses == 0, str(evs1))
    check("too_late 只报一次、不补按", evs2 == [], str(evs2))


def test_tracker_defers_until_key_resolvable():
    print("== 追踪：图例未就绪时延迟按，不丢失窗口内礼盒 ==")
    tr = MOD.SortingTracker()
    evs = tr.update([_gift(0.60)], now=0.0, key_resolver=lambda k: None)
    check("映射未就绪：本帧不按也不标记",
          evs == [] and tr.total_presses == 0 and bool(tr.tracks) and not tr.tracks[0]["pressed"],
          str(tr.tracks))
    evs = tr.update([_gift(0.62)], now=0.05, key_resolver=lambda k: "l")
    check("映射就绪后同一轨迹在窗口内补按",
          len(evs) == 1 and evs[0]["event"] == "press" and evs[0]["key"] == "l", str(evs))
    evs = tr.update([_gift(0.64)], now=0.10, key_resolver=lambda k: "l")
    check("按过之后不重复按", evs == [], str(evs))


def test_tracker_multiple_and_kind_switch():
    print("== 追踪：多盒并行 / 变色续轨 / ttl 清理 ==")
    tr = MOD.SortingTracker()
    evs = tr.update([_gift(0.60, "red"), _gift(0.65, "white")], now=0.0,
                    key_resolver=lambda k: "l" if k == "red" else "k")
    check("同帧两盒都在窗口各按一次",
          len(evs) == 2 and {e["kind"] for e in evs} == {"red", "white"}, str(evs))
    check("最靠右的先处理", bool(evs) and evs[0]["kind"] == "white", str(evs))
    evs = tr.update([_gift(0.61, "red"), _gift(0.66, "white")], now=0.05, key_resolver=lambda k: "l")
    check("按过不连按", evs == [], str(evs))
    tr2 = MOD.SortingTracker()
    evs = tr2.update([_gift(0.58, "unknown")], now=0.0, key_resolver=lambda k: "j")
    check("窗口外未知礼盒不按", evs == [], str(evs))
    evs = tr2.update([_gift(0.60, "red")], now=0.05, key_resolver=lambda k: "l")
    check("未知→红同轨迹只按 1 次（按当帧 kind 的键）",
          len(evs) == 1 and evs[0]["event"] == "press" and evs[0]["kind"] == "red" and evs[0]["key"] == "l",
          str(evs))
    evs = tr2.update([_gift(0.62, "red")], now=0.10, key_resolver=lambda k: "l")
    check("续轨后不再按", evs == [], str(evs))
    tr2.update([], now=0.10 + MOD.TRACK_TTL + 0.05)
    check("超过 ttl 轨迹被清理", tr2.tracks == [], str(tr2.tracks))


def test_task_settings_and_key_resolution():
    print("== 任务配置与按键解析 ==")
    task = object.__new__(MOD.GiftSortingTask)
    defaults = {
        MOD.CFG_PRESS_START: MOD.DEFAULT_PRESS_START,
        MOD.CFG_PRESS_END: MOD.DEFAULT_PRESS_END,
        MOD.CFG_KEY_TOP: "j",
        MOD.CFG_KEY_MID: "k",
        MOD.CFG_KEY_BOTTOM: "l",
        MOD.CFG_KEY_RECYCLE: "space",
        MOD.CFG_KEY_DOWN: 0.03,
        MOD.CFG_MAX_SECONDS: 160,
        MOD.CFG_FIRST_GIFT_TIMEOUT: 20.0,
        MOD.CFG_SCREEN_TIMEOUT: 15.0,
        MOD.CFG_ACTIVATE: True,
    }
    task.config = dict(defaults)
    settings = task._read_settings()
    check("默认投递窗口 0.585~0.672",
          settings["press_start"] == 0.585 and settings["press_end"] == 0.672, str(settings))
    check("默认行键 j/k/l/space",
          settings["keys"] == {"top": "j", "mid": "k", "bottom": "l", "space": "space"},
          str(settings["keys"]))
    mapping = {"top": "white", "mid": "red", "bottom": "green"}
    check("红→中行 k", task._resolve_sort_key("red", mapping, settings) == "k")
    check("绿→底行 l", task._resolve_sort_key("green", mapping, settings) == "l")
    check("白→顶行 j", task._resolve_sort_key("white", mapping, settings) == "j")
    check("违禁品→回收站 space", task._resolve_sort_key("forbidden", mapping, settings) == "space")
    check("未知/炫彩→顶行普通口 j", task._resolve_sort_key("unknown", mapping, settings) == "j")
    check("映射未就绪时彩色礼盒返回 None（本帧不按）",
          task._resolve_sort_key("red", None, settings) is None)
    check("默认分拣模式=自动", settings["mode"] == MOD.MODE_AUTO, str(settings.get("mode")))
    region_mapping = {"top": "wu", "mid": "bai", "bottom": "gu"}
    check("地区·谷地→底行 l", task._resolve_sort_key("gu", region_mapping, settings) == "l")
    check("地区·武陵→顶行 j", task._resolve_sort_key("wu", region_mapping, settings) == "j")
    check("地区·白垩洲→中行 k", task._resolve_sort_key("bai", region_mapping, settings) == "k")
    check("地区·违禁品→回收站 space",
          task._resolve_sort_key("forbidden", region_mapping, settings) == "space")
    check("地区·映射未就绪返回 None", task._resolve_sort_key("gu", None, settings) is None)
    check("模式别名：地区/中级→region、颜色/初级→color、auto→auto",
          MOD.normalize_mode("地区") == MOD.MODE_REGION
          and MOD.normalize_mode("中级") == MOD.MODE_REGION
          and MOD.normalize_mode("颜色") == MOD.MODE_COLOR
          and MOD.normalize_mode("初级") == MOD.MODE_COLOR
          and MOD.normalize_mode("自动") == MOD.MODE_AUTO)
    mode_bad = False
    try:
        MOD.normalize_mode("乱填")
    except ValueError:
        mode_bad = True
    check("非法分拣模式配置被拒", mode_bad)
    calls = []
    task._press_key_foreground = lambda key, down_time=0: (calls.append((key, down_time)), True)[1]
    key = task._send_sort_key("red", settings, mapping)
    check("_send_sort_key 按解析出的键", key == "k" and calls[-1] == ("k", 0.03), str(calls))
    check("_send_sort_key 无映射时不按键返回 None",
          task._send_sort_key("red", settings, None) is None and len(calls) == 1)
    bad = dict(defaults, **{MOD.CFG_PRESS_START: 0.7, MOD.CFG_PRESS_END: 0.6})
    task.config = bad
    raised = False
    try:
        task._read_settings()
    except ValueError:
        raised = True
    check("窗口起点>=终点配置被拒", raised)
    bad2 = dict(defaults, **{MOD.CFG_PRESS_END: 0.9})
    task.config = bad2
    raised = False
    try:
        task._read_settings()
    except ValueError:
        raised = True
    check("窗口越界(0.9)配置被拒", raised)
    bad3 = dict(defaults, **{MOD.CFG_KEY_TOP: "  "})
    task.config = bad3
    raised = False
    try:
        task._read_settings()
    except ValueError:
        raised = True
    check("空按键配置被拒", raised)
    fresh = MOD.GiftSortingTask()
    check("任务默认配置·最长 160s / 未进超时 15s / 自动切前台开",
          fresh.default_config[MOD.CFG_MAX_SECONDS] == 160
          and fresh.default_config[MOD.CFG_SCREEN_TIMEOUT] == 15.0
          and fresh.default_config[MOD.CFG_ACTIVATE] is True,
          str(fresh.default_config))
    check("任务默认分拣模式=自动（配置键存在）",
          fresh.default_config.get(MOD.CFG_MODE) == "自动", str(fresh.default_config.get(MOD.CFG_MODE)))
    task.config = {k: v for k, v in defaults.items() if k != MOD.CFG_SCREEN_TIMEOUT}
    check("配置缺省未进小游戏超时取 15s", task._read_settings()["screen_timeout"] == 15.0)


def test_task_contract():
    print("== 任务契约 ==")
    check("规范版任务文件存在", TASK_SOURCE.is_file(), str(TASK_SOURCE))
    if not TASK_SOURCE.is_file():
        return
    text = TASK_SOURCE.read_text(encoding="utf-8")
    try:
        tree = ast.parse(text)
        compile(text, str(TASK_SOURCE), "exec")
        check("语法可编译", True)
    except SyntaxError as exc:
        check("语法可编译", False, str(exc))
        return
    class_names = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
    for name in ("GiftSortingTask", "SortingTracker", "LegendTracker"):
        check(f"{name} 类存在", name in class_names, str(class_names))
    for name in ("detect_cool_gifts", "detect_all_gifts", "read_legend_mapping", "detect_result_screen"):
        check(f"{name} 函数存在", hasattr(MOD, name))
    check("结果标记格式", MOD.RESULT_PREFIX == RESULT_PREFIX, str(MOD.RESULT_PREFIX))
    check("默认投递窗口 0.585~0.672",
          (MOD.DEFAULT_PRESS_START, MOD.DEFAULT_PRESS_END) == (0.585, 0.672))
    check("默认行键 j/k/l/space",
          MOD.DEFAULT_KEYS == {"top": "j", "mid": "k", "bottom": "l", "space": "space"},
          str(MOD.DEFAULT_KEYS))
    tpls = MOD._result_templates()
    check("内嵌结算页模板可解码",
          all(getattr(v, "shape", None) is not None and v.size > 0 for v in tpls.values()),
          str({k: getattr(v, "shape", None) for k, v in tpls.items()}))
    check("任务名=分拣吧！管礼员", 'self.name = "分拣吧！管礼员"' in text)
    check("任务描述含使用前提（先手动进小游戏）", "先手动进入小游戏" in text)
    check("继承 Common/BaseTask", "class GiftSortingTask(Common)" in text)
    check("含结果 SUCCESS/FAIL 落盘", "SUCCESS" in text and "FAIL" in text)
    check("不依赖 OCR/模板工具", "wait_ocr" not in text and "find_feature" not in text)
    if INSTALLED_SOURCE.is_file():
        # 副本可能被外部按文本方式重写（BOM/CRLF），内容一致即可
        def _norm(path):
            return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").strip("\n")

        same = _norm(TASK_SOURCE) == _norm(INSTALLED_SOURCE)
        check("ok-ef 已安装副本与仓库规范版内容一致", same, str(INSTALLED_SOURCE))
    else:
        print(f"  SKIP ok-ef 安装副本不存在（非本机环境）: {INSTALLED_SOURCE}")


# ---------------------------------------------------------------------------
# 7. 失焦恢复：虚化判定 / 抢前台校验 / 运行中切回前台（2026-12-30 实机事故）
# ---------------------------------------------------------------------------
class _FakeClock:
    """虚拟时钟：run() 测试不真睡，按 sleep/advance 推进单调时间。"""

    def __init__(self, now=0.0):
        self.now = float(now)

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(0.0, float(seconds))

    def advance(self, seconds):
        self.now += max(0.0, float(seconds))


class _FakeGui:
    def __init__(self, world):
        self.world = world

    def IsWindow(self, hwnd):
        w = self.world
        return hwnd in (w.game_hwnd, w.other_hwnd) or (bool(w.owned_hwnd) and hwnd == w.owned_hwnd)

    def GetForegroundWindow(self):
        w = self.world
        # 模拟实机 UIPlatform 抢前台：API 把游戏窗口置前后 steal_after_api 秒被自有窗口顶掉。
        if (
            w.steal_after_api is not None
            and w.clock is not None
            and w.api_set_at is not None
            and w.fg == w.game_hwnd
            and w.clock.monotonic() - w.api_set_at >= w.steal_after_api
        ):
            w.fg = w.owned_hwnd
            w.api_set_at = None
        return w.fg

    def IsIconic(self, hwnd):
        return False

    def ShowWindow(self, hwnd, cmd):
        w = self.world
        w.calls.append(('ShowWindow', hwnd, cmd))
        if hwnd == w.owned_hwnd:
            if cmd == 0:      # SW_HIDE
                w.owned_visible = False
            elif cmd == 5:    # SW_SHOW
                w.owned_visible = True

    def BringWindowToTop(self, hwnd):
        self.world.calls.append(('BringWindowToTop', hwnd))

    def SetForegroundWindow(self, hwnd):
        w = self.world
        w.calls.append(('SetForegroundWindow', hwnd))
        game_targets = [w.game_hwnd] + ([w.owned_hwnd] if w.owned_hwnd else [])
        if hwnd in game_targets and (w.allow_fg or (w.attach_unlocks and w.attach > 0)):
            w.fg = hwnd
            if hwnd == w.game_hwnd and w.steal_after_api is not None and w.clock is not None:
                w.api_set_at = w.clock.monotonic()

    def SetWindowPos(self, hwnd, after, x, y, cx, cy, flags):
        self.world.calls.append(('SetWindowPos', hwnd, after))
        return True

    def SetFocus(self, hwnd):
        self.world.calls.append(('SetFocus', hwnd))

    def GetClientRect(self, hwnd):
        return (0, 0, self.world.width, self.world.height)

    def ClientToScreen(self, hwnd, point):
        return point

    def WindowFromPoint(self, point):
        w = self.world
        w.calls.append(('WindowFromPoint', point))
        if w.owned_hwnd and w.owned_visible and w.owned_covers_point:
            return w.owned_hwnd
        return w.point_window if w.point_window is not None else w.game_hwnd

    def GetAncestor(self, hwnd, flag):
        return hwnd

    def GetClassName(self, hwnd):
        if self.world.owned_hwnd and hwnd == self.world.owned_hwnd:
            return 'Qt5158QWindowToolSaveBits'
        return self.world.class_name

    def GetWindowText(self, hwnd):
        if self.world.owned_hwnd and hwnd == self.world.owned_hwnd:
            return 'UIPlatform'
        return self.world.title

    def IsWindowVisible(self, hwnd):
        w = self.world
        if w.owned_hwnd and hwnd == w.owned_hwnd:
            return w.owned_visible
        return True

    def GetWindowRect(self, hwnd):
        return (0, 0, self.world.width, self.world.height)

    def GetWindow(self, hwnd, which):
        w = self.world
        if which == 4:  # GW_OWNER
            if hwnd in w.owner_map:
                return w.owner_map[hwnd]
            if w.owned_hwnd and hwnd == w.owned_hwnd:
                return w.owned_owner
        return 0

    def EnumWindows(self, callback, extra):
        """枚举顶层窗口：主窗口 + 游戏自有 overlay（UIPlatform）。"""
        w = self.world
        for hwnd in (w.game_hwnd, w.owned_hwnd):
            if hwnd and callback(hwnd, extra) is False:
                break
        return True


class _FakeApi:
    def __init__(self, world):
        self.world = world

    def GetCurrentThreadId(self):
        return 1

    def keybd_event(self, *args):
        self.world.calls.append(('keybd_event',) + args)

    def SetCursorPos(self, point):
        self.world.calls.append(('SetCursorPos', point))

    def mouse_event(self, *args):
        w = self.world
        w.calls.append(('mouse_event',) + args)
        if args and args[0] == 2 and w.click_activates:  # MOUSEEVENTF_LEFTDOWN
            w.fg = w.game_hwnd
            w.api_set_at = None


class _FakeCon:
    SW_RESTORE = 9
    SW_HIDE = 0
    SW_SHOW = 5
    VK_MENU = 0x12
    KEYEVENTF_KEYUP = 2
    SWP_NOMOVE = 2
    SWP_NOSIZE = 1
    SWP_SHOWWINDOW = 0x40
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    GA_ROOT = 2
    GW_OWNER = 4
    MOUSEEVENTF_LEFTDOWN = 2
    MOUSEEVENTF_LEFTUP = 4


class _FakeProc:
    def __init__(self, world):
        self.world = world

    def GetWindowThreadProcessId(self, hwnd):
        w = self.world
        if hwnd == w.game_hwnd or (w.owned_hwnd and hwnd == w.owned_hwnd):
            return 10, 100
        return 20, 200

    def AttachThreadInput(self, attach, attach_to, flag):
        self.world.calls.append(('AttachThreadInput', attach, attach_to, flag))
        if flag:
            self.world.attach += 1
        return True


class _FocusWorld:
    """可控的假窗口世界（替换 _load_win32）：前台句柄、前台锁、点击能否激活、遮挡。"""

    def __init__(self, game_hwnd=0x1234, other_hwnd=0x5678, fg=None, width=1920, height=1080):
        self.game_hwnd = game_hwnd
        self.other_hwnd = other_hwnd
        self.fg = game_hwnd if fg is None else fg
        self.width = width
        self.height = height
        self.allow_fg = True          # SetForegroundWindow 是否直接成功
        self.attach_unlocks = False   # 仅 AttachThreadInput 之后 SetForegroundWindow 才成功
        self.attach = 0
        self.click_activates = True   # 真点击是否把窗口激活
        self.point_window = None      # WindowFromPoint 结果；None 表示落点在游戏窗口上
        self.class_name = 'UnityWndClass'
        self.title = 'Endfield'
        self.calls = []
        # 游戏自有的平台窗口 UIPlatform（owner=游戏主窗口）与「API 置前后被抢」模拟
        self.owned_hwnd = 0
        self.owned_owner = 0
        self.owned_visible = True
        self.owned_covers_point = False   # True 时安全空带落点被 UIPlatform 盖住，点不到游戏
        self.steal_after_api = None       # 秒；None 表示 API 置后不会被抢
        self.api_set_at = None
        self.clock = None
        self.owner_map = {}

    def win32(self):
        return _FakeApi(self), _FakeCon, _FakeGui(self), _FakeProc(self)

def make_blurred_frame(width=1919, height=1079):
    """合成失焦虚化帧：低分辨率随机色块三次插值放大（锚点不命中、锐度极低）。"""
    import cv2
    import numpy as np

    rng = np.random.default_rng(11)
    small = rng.integers(40, 200, (6, 10, 3), dtype=np.uint8)
    return cv2.resize(small, (width, height), interpolation=cv2.INTER_CUBIC)


def make_sharp_other_frame(width=1919, height=1079):
    """合成锐利但非小游戏的帧（随机噪声：双锚点不命中、锐度极高）。"""
    import numpy as np

    return np.random.default_rng(3).integers(0, 256, (height, width, 3), dtype=np.uint8)


def test_blur_detection():
    print('== 失焦虚化判定 ==')
    import cv2
    import numpy as np

    blurred = make_blurred_frame()
    check('合成失焦帧判虚化', MOD.is_blurred_frame(blurred) is True)
    check('失焦帧不算小游戏画面', MOD.is_sorting_screen(blurred) is False,
          str(MOD.screen_anchor_fractions(blurred)))
    sharp_other = make_sharp_other_frame()
    check('锐利非小游戏帧不判虚化', MOD.is_blurred_frame(sharp_other) is False)
    check('噪点帧不算小游戏画面', MOD.is_sorting_screen(sharp_other) is False)
    noise_blur = cv2.GaussianBlur(sharp_other, (0, 0), 15)
    check('噪声整屏强虚化判虚化', MOD.is_blurred_frame(noise_blur) is True)
    check('None/非三维帧不判虚化',
          MOD.is_blurred_frame(None) is False
          and MOD.is_blurred_frame(np.zeros((10, 10), np.uint8)) is False)


def test_anchor_fractions():
    print('== 锚点占比（失败诊断用）==')
    import numpy as np

    gray, tan = MOD.screen_anchor_fractions(make_frame([]))
    check('合成小游戏底图锚点占比≈(1.0, 1.0)', gray >= 0.99 and tan >= 0.99, f'{gray:.3f},{tan:.3f}')
    check('非法帧锚点占比=(0.0, 0.0)', MOD.screen_anchor_fractions(None) == (0.0, 0.0))
    gray, tan = MOD.screen_anchor_fractions(np.zeros((1079, 1919, 3), np.uint8))
    check('黑帧锚点占比=(0.0, 0.0)', gray == 0.0 and tan == 0.0, f'{gray},{tan}')


def test_activate_window_paths():
    print('== 抢前台：真实点击优先 + API 逐级 + 稳定性校验 ==')
    old_load, old_time = MOD._load_win32, MOD.time
    try:
        world = _FocusWorld(fg=0x1234)
        MOD._load_win32, MOD.time = world.win32, _FakeClock()
        check('已在前台直接成功且不发窗口操作',
              MOD.activate_window(0x1234) is True and world.calls == [], str(world.calls))

        world = _FocusWorld(fg=0x5678)
        MOD._load_win32 = world.win32
        check('不在前台时先用真实点击激活（不走 SetForegroundWindow）',
              MOD.activate_window(0x1234) is True and world.fg == 0x1234
              and any(c[0] == 'mouse_event' for c in world.calls)
              and not any(c[0] == 'SetForegroundWindow' for c in world.calls),
              str(world.calls))

        world = _FocusWorld(fg=0x5678)
        MOD._load_win32 = world.win32
        check('allow_click=False 时走 SetForegroundWindow 成功',
              MOD.activate_window(0x1234, allow_click=False) is True
              and world.fg == 0x1234 and not any(c[0] == 'mouse_event' for c in world.calls),
              str(world.calls))

        # 2026-12-30 23:06 实机事故：API 把游戏窗口置前后 0.2s 被 UIPlatform 抢走，
        # 旧代码只校验瞬间状态就误判成功；现在必须连续稳定 FOCUS_SETTLE 秒才算成功。
        world = _FocusWorld(fg=0x5678)
        world.allow_fg = True
        world.owned_hwnd = 0x2222
        world.owned_owner = 0x1234
        world.steal_after_api = 0.1
        clock = _FakeClock()
        world.clock = clock
        MOD._load_win32, MOD.time = world.win32, clock
        check('API 置前后被 UIPlatform 抢走 → 不算切回成功',
              MOD.activate_window(0x1234, allow_click=False) is False
              and world.fg == 0x2222, str(world.calls))

        world = _FocusWorld(fg=0x5678)
        world.allow_fg = True
        world.owned_hwnd = 0x2222
        world.owned_owner = 0x1234
        world.steal_after_api = 0.1
        clock = _FakeClock()
        world.clock = clock
        MOD._load_win32, MOD.time = world.win32, clock
        check('点击激活不受 API 抢前台影响（稳定在前台）',
              MOD.activate_window(0x1234) is True and world.fg == 0x1234
              and not any(c[0] == 'SetForegroundWindow' for c in world.calls),
              str(world.calls))

        world = _FocusWorld(fg=0x5678)
        world.allow_fg = False
        world.attach_unlocks = True
        MOD._load_win32 = world.win32
        check('前台锁下 AttachThreadInput 后置前成功',
              MOD.activate_window(0x1234, allow_click=False) is True and world.fg == 0x1234,
              str(world.calls))
        check('AttachThreadInput 有配对释放',
              any(c[0] == 'AttachThreadInput' and c[3] is False for c in world.calls), str(world.calls))

        world = _FocusWorld(fg=0x5678)
        world.allow_fg = False
        world.click_activates = True
        MOD._load_win32 = world.win32
        check('API 不可用时真点击激活',
              MOD.activate_window(0x1234) is True and world.fg == 0x1234, str(world.calls))
        mouse = [c for c in world.calls if c[0] == 'mouse_event']
        check('点击成对发送左键按下/抬起',
              [c[1] for c in mouse] == [2, 4], str(mouse))
        check('点击前先校验落点在目标窗口',
              any(c[0] == 'WindowFromPoint' for c in world.calls))

        world = _FocusWorld(fg=0x5678)
        world.allow_fg = False
        world.click_activates = True
        world.point_window = 0x5678
        MOD._load_win32 = world.win32
        check('落点被别的窗口盖住：不点击且诚实失败',
              MOD.activate_window(0x1234) is False
              and not any(c[0] == 'mouse_event' for c in world.calls), str(world.calls))

        world = _FocusWorld(fg=0x5678)
        world.allow_fg = False
        world.click_activates = True
        MOD._load_win32 = world.win32
        check('allow_click=False 不发鼠标',
              MOD.activate_window(0x1234, allow_click=False) is False
              and not any(c[0] == 'mouse_event' for c in world.calls))

        world = _FocusWorld(fg=0x1234)
        MOD._load_win32 = world.win32
        desc = MOD.describe_window(0x5678)
        check('describe_window 带 hwnd/class/title 不抛异常',
              'hwnd=0x5678' in desc and 'UnityWndClass' in desc and 'Endfield' in desc, desc)
    finally:
        MOD._load_win32, MOD.time = old_load, old_time


class _FakeTaskHwnd:
    def __init__(self, world):
        self.world = world
        self.hwnd = world.game_hwnd

    def is_foreground(self):
        return self.world.fg == self.hwnd


def _make_run_task(world, clock, frame_fn, config_overrides=None):
    """构造一个不依赖 ok-ef 运行时的 GiftSortingTask 实例，接上假时钟/假帧/假窗口。"""
    task = object.__new__(MOD.GiftSortingTask)
    config = {
        MOD.CFG_PRESS_START: MOD.DEFAULT_PRESS_START,
        MOD.CFG_PRESS_END: MOD.DEFAULT_PRESS_END,
        MOD.CFG_KEY_TOP: "j",
        MOD.CFG_KEY_MID: "k",
        MOD.CFG_KEY_BOTTOM: "l",
        MOD.CFG_KEY_RECYCLE: "space",
        MOD.CFG_KEY_DOWN: 0.03,
        MOD.CFG_MAX_SECONDS: 160,
        MOD.CFG_FIRST_GIFT_TIMEOUT: 20.0,
        MOD.CFG_SCREEN_TIMEOUT: 1.0,
        MOD.CFG_ACTIVATE: True,
    }
    if config_overrides:
        config.update(config_overrides)
    task.config = config
    task.hwnd = _FakeTaskHwnd(world)
    task.logs = []
    task.info_set = lambda key, value: None
    task.log_info = lambda msg, **kw: task.logs.append(("info", msg))
    task.log_warning = lambda msg, **kw: task.logs.append(("warn", msg))
    task.log_error = lambda msg, **kw: task.logs.append(("error", msg))
    task.sleep = lambda seconds: clock.advance(seconds)
    task.ensure_in_front = lambda: world.calls.append(("ensure_in_front",))
    task.presses = []
    task._press_key_foreground = lambda key, down_time=0: (
        task.presses.append((key, down_time)), True
    )[1]

    def next_frame():
        clock.advance(0.05)
        return frame_fn()

    task.next_frame = next_frame
    return task


def _logs_text(task):
    return " | ".join(f"{lv}:{msg}" for lv, msg in task.logs)


def _run_with_fakes(world, clock, frame_fn, config_overrides=None):
    task = _make_run_task(world, clock, frame_fn, config_overrides)
    world.clock = clock
    old_load, old_time = MOD._load_win32, MOD.time
    old_grab = getattr(MOD, "grab_screen_frame", None)
    grab_calls = []

    def _fake_grab(hwnd):
        grab_calls.append(hwnd)
        clock.advance(0.05)
        return frame_fn()

    MOD._load_win32, MOD.time = world.win32, clock
    MOD.grab_screen_frame = _fake_grab
    try:
        ok = task.run()
    finally:
        MOD._load_win32, MOD.time = old_load, old_time
        if old_grab is not None:
            MOD.grab_screen_frame = old_grab
        else:
            del MOD.grab_screen_frame
    task.grab_calls = grab_calls
    return task, ok


# ---------------------------------------------------------------------------
# 8. run：正常流程 / 换位跟随 / COMBO / 结算成败
# ---------------------------------------------------------------------------
def test_run_presses_once_and_finishes():
    print("== run：基本流程（右移进窗口按键 + 结算成功）==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    play = make_play_frame([(0.60, (222, 89, 108))])
    success = make_result_frame("success")
    state = {"n": 0}

    def frame_fn():
        state["n"] += 1
        return play if state["n"] <= 8 else success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("进入窗口红盒按 l 一次", task.presses == [("l", 0.03)], str(task.presses))
    check("结算页通关成功 → SUCCESS", ok is True and "GiftSortingTask:GiftSortingResult:SUCCESS" in text, text)
    check("日志记录结算页通关成功", "检测到结算页：通关成功" in text, text)
    check("已在前台不调用切前台", not any(c[0] == "mouse_event" for c in world.calls), str(world.calls))


def test_run_mapping_permutation_followed():
    print("== run：换位后按新图例映射按键 ==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    m1 = {"top": "green", "mid": "white", "bottom": "red"}
    m2 = {"top": "white", "mid": "red", "bottom": "green"}
    red = make_play_frame([(0.60, (222, 89, 108))], m1)
    white_far = make_play_frame([(0.55, (210, 218, 224))], m2)
    white_near = make_play_frame([(0.65, (210, 218, 224))], m2)
    success = make_result_frame("success")
    seq = [red] * 6 + [white_far] * 5 + [white_near] * 3

    def frame_fn():
        return seq.pop(0) if seq else success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("换位前红盒按底行 l", task.presses[:1] == [("l", 0.03)], str(task.presses))
    check("换位后白盒=顶行按 j", task.presses[1:] == [("j", 0.03)], str(task.presses))
    check("日志记录图例换位", "图例换位" in text, text)
    check("最终 SUCCESS", ok is True and "SUCCESS" in text, text)


def test_run_region_mode_follows_legend():
    print("== run：地区模式（中级）自动识别图例 + 换位跟随 + 违禁品回收站 ==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    m1 = {"top": "gu", "mid": "wu", "bottom": "bai"}
    m2 = {"top": "bai", "mid": "gu", "bottom": "wu"}
    far_wu = make_region_play_frame([(0.35, "wu")], m1)
    near_wu = make_region_play_frame([(0.62, "wu")], m1)
    pink = make_frame([(0.62, (222, 156, 181))])
    pink_region = paint_region_legend(pink, m1)
    idle_m1 = make_region_play_frame([], m1)
    idle_m2 = make_region_play_frame([], m2)
    near_wu_m2 = make_region_play_frame([(0.63, "wu")], m2)
    success = make_result_frame("success")
    seq = [far_wu] * 6 + [near_wu] * 3 + [idle_m1] * 10 + [pink_region] * 2 + [idle_m2] * 10 + [near_wu_m2] * 9

    def frame_fn():
        return seq.pop(0) if seq else success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("地区模式自动识别（日志模式=地区(中级)）", "模式=地区(中级)" in text, text)
    check("地区图例稳定后武陵礼盒按中间行 k", task.presses[:1] == [("k", 0.03)], str(task.presses))
    check("粉色毒蘑菇按回收站 space", task.presses[1:2] == [("space", 0.03)], str(task.presses))
    check("地区图例换位后武陵礼盒→底行 l", task.presses[2:] == [("l", 0.03)], str(task.presses))
    check("地区模式最终 SUCCESS", ok is True and "GiftSortingTask:GiftSortingResult:SUCCESS" in text, text)


def test_run_defers_press_until_mapping_ready():
    print("== run：图例未出现时不盲按，图例稳定后才按 ==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    no_legend = make_frame([(0.60, (222, 89, 108))])
    play = make_play_frame([(0.60, (222, 89, 108))])
    success = make_result_frame("success")
    state = {"n": 0}

    def frame_fn():
        state["n"] += 1
        if state["n"] <= 3:
            return no_legend
        if state["n"] <= 11:
            return play
        return success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("无图例期间零按键", state["n"] >= 4 and task.presses == [("l", 0.03)], str(task.presses))
    check("没有把窗口内礼盒记成 too_late", "too_late" not in text and "越过投递窗口" not in text, text)
    check("图例稳定后仍在窗口内补按并 SUCCESS", ok is True and "SUCCESS" in text, text)


def test_run_combo_anchor_loss_and_iridescent():
    print("== run：COMBO TIME 锚点失效不判回合结束 + 炫彩礼盒照常按 ==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    idle = make_play_frame([])
    combo = make_combo_frame([(0.60, (186, 194, 244))])
    check("前置：COMBO 帧锚点不命中", MOD.is_sorting_screen(combo) is False)
    success = make_result_frame("success")
    state = {"n": 0}

    def frame_fn():
        state["n"] += 1
        if state["n"] <= 6:
            return idle
        if state["n"] <= 9:
            return combo
        return success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("炫彩礼盒进入窗口按普通口（白=中行 k）", task.presses == [("k", 0.03)], str(task.presses))
    check("锚点失效后仍收尾为 SUCCESS", ok is True and "GiftSortingTask:GiftSortingResult:SUCCESS" in text, text)
    check("没有把锚点失效误判为画面消失/回合结束",
          "画面已消失" not in text and "回合结束" not in text, text)


def test_run_result_failure_reports_fail():
    print("== run：结算页通关失败 → FAIL 标记 ==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    play = make_play_frame([(0.60, (181, 177, 64))])
    failure = make_result_frame("failure")
    state = {"n": 0}

    def frame_fn():
        state["n"] += 1
        return play if state["n"] <= 8 else failure

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("绿盒=顶行按 j", task.presses == [("j", 0.03)], str(task.presses))
    check("通关失败 → FAIL 标记", ok is False and "GiftSortingTask:GiftSortingResult:FAIL" in text, text)
    check("日志说明结算页通关失败", "检测到结算页：通关失败" in text and "本局通关失败" in text, text)


# ---------------------------------------------------------------------------
# 9. run：失焦抢前台 / 虚化恢复 / UIPlatform / 失败报因（沿用 12-30 事故回归）
# ---------------------------------------------------------------------------
def test_run_brings_unfocused_game_to_front():
    print("== run：启动时游戏不在前台（2026-12-30 事故）==")
    world = _FocusWorld(fg=0x5678)
    world.allow_fg = False       # 复现前台锁：SetForegroundWindow 拦下
    world.click_activates = True
    clock = _FakeClock()
    play = make_play_frame([(0.60, (210, 218, 224))])
    success = make_result_frame("success")
    state = {"n": 0}

    def frame_fn():
        state["n"] += 1
        return play if state["n"] <= 10 else success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("启动时把游戏窗口抢回前台", world.fg == 0x1234, str(world.calls))
    check("日志记录切前前台窗口信息", "切到前台" in text and "0x5678" in text, text)
    check("恢复后照常分拣白盒按 k", task.presses == [("k", 0.03)], str(task.presses))
    check("最终 SUCCESS", ok is True and "SUCCESS" in text, text)
    check("不再误报未检测到小游戏画面", "未检测到小游戏画面" not in text, text)


def test_run_refocuses_after_midrun_focus_loss():
    print("== run：运行中失焦（用户点到别的窗口）自动切回 ==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    blurred = make_blurred_frame()
    idle = make_play_frame([])
    play = make_play_frame([(0.60, (222, 89, 108))])
    success = make_result_frame("success")
    state = {"phase": 0, "n": 0, "gift": 0}

    def frame_fn():
        state["n"] += 1
        if state["phase"] == 0:
            if state["n"] >= 3:
                state["phase"] = 1
                world.fg = world.other_hwnd
            return idle
        if state["phase"] == 1:
            if world.fg == world.game_hwnd:
                state["phase"] = 2
                state["gift"] = 1
                return play
            return blurred
        state["gift"] += 1
        return play if state["gift"] <= 10 else success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("运行中失焦后自动切回游戏窗口", world.fg == 0x1234, str(world.calls))
    check("日志记录「已切回游戏窗口」", "已切回游戏窗口" in text, text)
    check("切回后红盒进入窗口按 l", task.presses == [("l", 0.03)], str(task.presses))
    check("失焦未把回合误判为结束", ok is True and "画面已消失" not in text and "回合结束" not in text, text)


def test_run_clicks_resume_on_blurred_foreground():
    print("== run：前台但整屏虚化（失焦暂停/加载）点击恢复 ==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    blurred = make_blurred_frame()
    play = make_play_frame([(0.60, (222, 89, 108))])
    success = make_result_frame("success")
    state = {"n": 0}

    def frame_fn():
        state["n"] += 1
        if state["n"] <= 26:
            return blurred
        if state["n"] <= 36:
            return play
        return success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    clicks = [c for c in world.calls if c[0] == "mouse_event"]
    check("虚化持续 1s 后发了恢复点击", len(clicks) >= 2, str(world.calls))
    check("日志记录虚化恢复点击", "点击一次尝试继续" in text, text)
    check("恢复后照常按 l", task.presses == [("l", 0.03)], str(task.presses))
    check("最终 SUCCESS", ok is True and "SUCCESS" in text, text)


def test_run_never_focused_reports_true_reason():
    print("== run：始终抢不到前台 → 报「不在前台」而不是「没进小游戏」==")
    world = _FocusWorld(fg=0x5678)
    world.allow_fg = False
    world.click_activates = False
    world.point_window = 0x5678
    clock = _FakeClock()
    blurred = make_blurred_frame()

    def frame_fn():
        return blurred

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("判 FAIL", ok is False and "GiftSortingTask:GiftSortingResult:FAIL" in text, text)
    check("问题记「游戏窗口不在前台」", "游戏窗口不在前台" in text, text)
    check("错误日志带当前前台窗口与类名", "0x5678" in text and "UnityWndClass" in text, text)
    check("不再误报「请先手动进入小游戏」", "请先手动进入小游戏" not in text, text)
    check("全程零分拣按键", task.presses == [], str(task.presses))


def test_run_focused_but_other_screen_reports_true_reason():
    print("== run：在前台但画面不是小游戏（锐利非小游戏帧）==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    other = make_sharp_other_frame()

    def frame_fn():
        return other

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("判 FAIL", ok is False and "FAIL" in text, text)
    check("错误指明「画面不是小游戏」并提示重新进对局",
          "画面不是「分拣吧！管礼员」小游戏" in text and "重新进入小游戏" in text, text)
    check("锐利画面不触发恢复点击",
          not any(c[0] == "mouse_event" for c in world.calls), str(world.calls))
    check("不点也不按", task.presses == [])


def test_run_disabled_activate_never_touches_focus():
    print("== run：关掉自动切前台后不抢前台/不点击 ==")
    world = _FocusWorld(fg=0x1234)
    clock = _FakeClock()
    other = make_sharp_other_frame()

    def frame_fn():
        return other

    task, ok = _run_with_fakes(world, clock, frame_fn, {MOD.CFG_ACTIVATE: False})
    text = _logs_text(task)
    check("关掉后不调 ensure_in_front",
          not any(c[0] == "ensure_in_front" for c in world.calls), str(world.calls))
    check("关掉后不点击",
          not any(c[0] == "mouse_event" for c in world.calls), str(world.calls))
    check("仍按画面锚点 fail-closed 判 FAIL", ok is False and "FAIL" in text, text)


def test_run_click_first_beats_platform_overlay():
    print("== run：失焦时先切回游戏自有活动窗口（UIPlatform），不隐藏不盲点主窗口 ==")
    world = _FocusWorld(fg=0x5678)
    world.allow_fg = True
    world.click_activates = True
    world.owned_hwnd = 0x2222
    world.owned_owner = world.game_hwnd
    world.steal_after_api = 0.1   # 只有切主窗口时才会被顶掉；现在应切 UIPlatform
    clock = _FakeClock()
    play = make_play_frame([(0.60, (210, 218, 224))])
    success = make_result_frame("success")
    state = {"n": 0}

    def frame_fn():
        state["n"] += 1
        return play if state["n"] <= 10 else success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("切回游戏自有窗口 UIPlatform（前台=0x2222）", world.fg == 0x2222, str(world.calls))
    check("没有隐藏任何游戏窗口",
          not any(c[0] == "ShowWindow" and c[2] == 0 for c in world.calls), str(world.calls))
    check("没有盲点主窗口", not any(c[0] == "mouse_event" for c in world.calls), str(world.calls))
    check("日志记录已把游戏窗口切到前台", "已把游戏窗口切到前台" in text, text)
    check("UIPlatform 前台时走桌面抓屏取帧",
          bool(task.grab_calls) and set(task.grab_calls) == {0x2222}, str(task.grab_calls))
    check("游戏保持前台并分拣白盒按 k", task.presses == [("k", 0.03)], str(task.presses))
    check("最终 SUCCESS", ok is True and "SUCCESS" in text, text)


def test_run_platform_overlay_foreground_no_hide():
    print("== run：UIPlatform（游戏自有活动页）在前台 → 算游戏在前台，不隐藏不抢主窗口，抓屏分拣 ==")
    world = _FocusWorld(fg=0x2222)
    world.owned_hwnd = 0x2222
    world.owned_owner = world.game_hwnd
    clock = _FakeClock()
    play = make_play_frame([(0.60, (210, 218, 224))])
    success = make_result_frame("success")
    state = {"n": 0}

    def frame_fn():
        state["n"] += 1
        return play if state["n"] <= 10 else success

    task, ok = _run_with_fakes(world, clock, frame_fn)
    text = _logs_text(task)
    check("启动时 UIPlatform 在前台直接算游戏在前台", "游戏窗口已在前台" in text, text)
    check("绝不隐藏 UIPlatform/任何窗口",
          not any(c[0] == "ShowWindow" for c in world.calls), str(world.calls))
    check("不做点击/SetForegroundWindow/TOPMOST 抢焦操作",
          not any(c[0] in ("mouse_event", "SetForegroundWindow", "SetWindowPos") for c in world.calls),
          str(world.calls))
    check("UIPlatform 前台时走桌面抓屏取帧",
          bool(task.grab_calls) and set(task.grab_calls) == {0x2222}, str(task.grab_calls))
    check("分拣白盒按 k", task.presses == [("k", 0.03)], str(task.presses))
    check("最终 SUCCESS", ok is True and "SUCCESS" in text, text)


def test_run_unstable_focus_fails_with_clear_reason():
    print("== run：始终无法稳定在前台（无 overlay 可切）→ 超时明确失败，不再整局空转 ==")
    world = _FocusWorld(fg=0x5678)
    world.allow_fg = False
    world.click_activates = False
    world.point_window = 0x5678
    clock = _FakeClock()
    blurred = make_blurred_frame()

    def frame_fn():
        return blurred

    task, ok = _run_with_fakes(world, clock, frame_fn, {MOD.CFG_SCREEN_TIMEOUT: 6.0})
    text = _logs_text(task)
    check("判 FAIL 且问题记游戏窗口不在前台",
          ok is False and "FAIL" in text and "游戏窗口不在前台" in text, text)
    check("失败日志带当前前台窗口与类名", "0x5678" in text and "UnityWndClass" in text, text)
    check("全程零分拣按键", task.presses == [], str(task.presses))
    check("运行时长不再拖满最长运行（<最长 160s）",
          "运行 160" not in text and "达到最长运行" not in text, text)


def test_owned_window_family():
    print('== 游戏自有窗口识别（UIPlatform owner 链）==')
    old_load, old_time = MOD._load_win32, MOD.time
    try:
        world = _FocusWorld(fg=0x1234)
        world.owned_hwnd = 0x2222
        world.owned_owner = 0x1234
        clock = _FakeClock()
        world.clock = clock
        MOD._load_win32, MOD.time = world.win32, clock
        check('GW_OWNER 直接 owner=游戏主窗口',
              MOD.get_window_owner(0x2222) == 0x1234, str(MOD.get_window_owner(0x2222)))
        check('root owner 沿链走到游戏主窗口',
              MOD.get_root_owner(0x2222) == 0x1234 and MOD.get_root_owner(0x1234) == 0x1234)
        check('UIPlatform 判为游戏自有窗口',
              MOD.is_game_owned_window(0x2222, 0x1234) is True
              and MOD.is_game_owned_window(0x5678, 0x1234) is False)

        # 多层 owner 链：0x3333 -> 0x2222 -> 0x1234；无 WS_POPUP 时 GA_ROOTOWNER 会停在自身，
        # 所以必须沿 GW_OWNER 手动走（MaaFramework #1706 同款）
        world.owner_map[0x3333] = 0x2222
        check('多层 owner 链也归到游戏主窗口',
              MOD.get_root_owner(0x3333) == 0x1234
              and MOD.is_game_owned_window(0x3333, 0x1234) is True)
        # owner 成环不能死循环
        world.owner_map[0x4444] = 0x5555
        world.owner_map[0x5555] = 0x4444
        check('owner 成环安全返回不挂死', MOD.get_root_owner(0x4444) in (0x4444, 0x5555))

        world.owned_hwnd = 0
        world.owner_map.clear()
        desc = MOD.describe_window(0x2222)
        check('describe_window 能输出 rect（诊断 UIPlatform 位置）', 'rect=' in desc, desc)
    finally:
        MOD._load_win32, MOD.time = old_load, old_time


def test_game_window_family_and_key_guard():
    print('== 游戏窗口家族 + 前台按键守卫（不经过 ok-ef 主窗口校验）==')
    old_load, old_time = MOD._load_win32, MOD.time
    try:
        world = _FocusWorld(fg=0x1234)
        world.owned_hwnd = 0x2222
        world.owned_owner = world.game_hwnd
        clock = _FakeClock()
        world.clock = clock
        MOD._load_win32, MOD.time = world.win32, clock
        check('主窗口算游戏窗口', MOD.is_game_window(0x1234, 0x1234) is True)
        check('UIPlatform（游戏自有窗口）算游戏窗口',
              MOD.is_game_window(0x2222, 0x1234) is True)
        check('别的程序不算游戏窗口', MOD.is_game_window(0x5678, 0x1234) is False)
        check('可见游戏自有窗口枚举到 UIPlatform',
              MOD.find_game_overlay_hwnds(0x1234) == [0x2222],
              str(MOD.find_game_overlay_hwnds(0x1234)))
        check('grab_screen_frame 无句柄安全返回 None', MOD.grab_screen_frame(0) is None)
        check('space 映射为 VK_SPACE', MOD._vk_for_key('space') == 0x20)

        task = _make_run_task(world, clock, lambda: make_frame([]))
        before = len(world.calls)
        sent = MOD.GiftSortingTask._press_key_foreground(task, 'l', 0.03)
        keys = [c for c in world.calls[before:] if c[0] == 'keybd_event']
        check('游戏在前台时直接发 l 键（按下+抬起）',
              sent is True and len(keys) == 2 and keys[0][1] == ord('L')
              and keys[1][3] == world.win32()[1].KEYEVENTF_KEYUP, str(keys))
        world.fg = world.other_hwnd
        before2 = len(world.calls)
        sent2 = MOD.GiftSortingTask._press_key_foreground(task, 'l', 0.03)
        keys2 = [c for c in world.calls[before2:] if c[0] == 'keybd_event']
        check('前台不是游戏窗口时不发键并告警',
              sent2 is False and keys2 == [] and '跳过' in _logs_text(task), _logs_text(task))
    finally:
        MOD._load_win32, MOD.time = old_load, old_time


def main():
    test_screen_anchor()
    test_detect_real_layouts()
    test_detect_resolutions_and_noise()
    test_classify()
    test_legend_mapping_and_permutations()
    test_legend_tracker_stability()
    test_region_mode()
    test_cool_detection_and_merge()
    test_combo_frame_anchor_invalid()
    test_result_screen_detection()
    test_tracker_presses_in_window_once()
    test_tracker_window_boundaries_and_late()
    test_tracker_defers_until_key_resolvable()
    test_tracker_multiple_and_kind_switch()
    test_task_settings_and_key_resolution()
    test_task_contract()
    test_blur_detection()
    test_anchor_fractions()
    test_activate_window_paths()
    test_run_presses_once_and_finishes()
    test_run_mapping_permutation_followed()
    test_run_region_mode_follows_legend()
    test_run_defers_press_until_mapping_ready()
    test_run_combo_anchor_loss_and_iridescent()
    test_run_result_failure_reports_fail()
    test_run_brings_unfocused_game_to_front()
    test_run_refocuses_after_midrun_focus_loss()
    test_run_clicks_resume_on_blurred_foreground()
    test_run_never_focused_reports_true_reason()
    test_run_focused_but_other_screen_reports_true_reason()
    test_run_disabled_activate_never_touches_focus()
    test_run_click_first_beats_platform_overlay()
    test_run_platform_overlay_foreground_no_hide()
    test_run_unstable_focus_fails_with_clear_reason()
    test_owned_window_family()
    test_game_window_family_and_key_guard()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} 项")
        for name in FAILURES:
            print(f"  - {name}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
