# -*- coding: utf-8 -*-
"""逆水寒「游历/小镇」模块入口判据（2026-12-22 flow_failures #984 误判后补）。

事故现场：点「小镇」卡后等 20s，逐帧 OCR 区域数 31~36，`_is_module_page` 一直判否
→ 报「模块没打开」→ ESC 退出 → 整轮日课中断；而 2s 后的取证帧（
20261222_120111_NSHM_DAILY_小镇.jpg）拿自身文本重跑判据，小镇标记命中 5/6。
根因口径：页内按钮（总览/可招募/集珍/拜访好友）会随场景加载、浮层遮挡、页签切换
先后消失，而左下页签条一直在——本套件锁的就是「页签条 = 在模块内」这条判据。

夹具来源（全部实机帧，onnxocr v6 离线识别，2026-12-22 取样）：
  data/artifacts/ref_nshm_xiaozhen_20261214.png      小镇页
  data/artifacts/ref_nshm_youli_20261214.png         游历页
  data/artifacts/ref_nshm_qingyashu_20261217.png     青崖书（看板）
  data/artifacts/ref_nshm_photo_board_20261213.png   看板（拍照卡在推荐位）
  data/artifacts/ref_nshm_weekly_activity_*_20261215 看板周活跃面板
  data/artifacts/ref_nshm_esc_menu_20261215.png      ESC 系统菜单
  data/artifacts/ref_nshm_photo_mode_20261213.png    拍照模式
  data/artifacts/ref_nshm_main_world_20261215.png    主世界
  data/artifacts/ref_nshm_battlepass_main_20261212.png 战令页（主世界 HUD 同款）
  data/artifacts/flow_failures/20261222_120111_NSHM_DAILY_小镇.jpg  #984 取证帧
夹具只保留「下半屏」与「页签相关词」两类行——页签区在 y>0.70，上半屏文字只影响
页面判定（classify_page），不影响页签判据。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_module_tabs_20261222.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_youli as ny  # noqa: E402

# 帧名 → (宽, 高, [(文本, 窗口内 x 比例中心, y 比例中心), ...])
FRAMES = {
    "ref_nshm_xiaozhen_20261214.png": (1919, 1079, [
        ("小镇生产效率", 0.7952, 0.0741),
        ("总览", 0.939, 0.0918),
        ("小镇已满级", 0.7014, 0.1325),
        ("欢迎光临", 0.7345, 0.5394),
        ("拜访好友", 0.6113, 0.5329),
        ("小镇", 0.061, 0.8707),
        ("动作", 0.9484, 0.8355),
        ("入可建", 0.8129, 0.8712),
        ("可招募", 0.9067, 0.8721),
        ("游", 0.1079, 0.886),
        ("历", 0.1073, 0.9194),
        ("建造", 0.8041, 0.9314),
        ("编辑", 0.8515, 0.931),
        ("伙伴", 0.901, 0.931),
        ("好友", 0.9442, 0.9328),
        ("回车", 0.1516, 0.9601),
    ]),
    "ref_nshm_youli_20261214.png": (1919, 1079, [
        ("游历", 0.1073, 0.0542),
        ("游历", 0.0532, 0.2373),
        ("桃溪村", 0.4854, 0.5255),
        ("前往航海", 0.8872, 0.5681),
        ("杭州", 0.6477, 0.5644),
        ("A", 0.3111, 0.588),
        ("大", 0.1813, 0.6339),
        ("理", 0.1803, 0.6599),
        ("A", 0.938, 0.6372),
        ("镜湖", 0.5375, 0.6937),
        ("澜都", 0.3992, 0.753),
        ("游历收益", 0.8593, 0.8234),
        ("小", 0.0412, 0.8475),
        ("镇", 0.0406, 0.8804),
        ("游历", 0.0912, 0.9022),
        ("绝品食物积攒", 0.5203, 0.8814),
        ("+0.00/天", 0.8739, 0.8758),
        ("直接领奖", 0.5281, 0.9157),
        ("+4.50/天", 0.8755, 0.9222),
        ("行囊设置", 0.6206, 0.9685),
        ("奖励领取", 0.7447, 0.9676),
        ("经验+11.4万/天", 0.8708, 0.9685),
    ]),
    "ref_nshm_qingyashu_20261217.png": (1919, 1079, [
        ("青崖书", 0.11, 0.0542),
        ("推荐", 0.334, 0.4495),
        ("品", 0.1021, 0.5449),
        ("本周开宝奖励", 0.1704, 0.544),
        ("游历", 0.3669, 0.6066),
        ("探索", 0.4911, 0.6066),
        ("好感度", 0.6165, 0.6057),
        ("副本", 0.7426, 0.6075),
        ("扮演派对", 0.8666, 0.6066),
        ("完成任意游历事", 0.3669, 0.6608),
        ("参与探索玩法", 0.4917, 0.6627),
        ("赠送礼物或完成", 0.6165, 0.6608),
        ("参与任意副本", 0.7426, 0.6617),
        ("参与或举办一次", 0.8676, 0.6608),
        ("8", 0.1063, 0.6719),
        ("16", 0.1704, 0.6728),
        ("24", 0.2293, 0.6738),
        ("件", 0.3669, 0.6895),
        ("心愿日常或完成", 0.6165, 0.6877),
        ("扮演派对", 0.8682, 0.6886),
        ("与江湖友人互动", 0.617, 0.715),
        ("风云令", 0.1266, 0.7433),
        ("秘境宝库", 0.2139, 0.7419),
        ("日课点进度日", 0.1412, 0.8309),
        ("周课点进度>", 0.5993, 0.8309),
        ("探域寻珍≥", 0.7316, 0.8318),
        ("风云狂欢礼", 0.8629, 0.8318),
        ("新", 0.9224, 0.8193),
        ("已领取", 0.6014, 0.8647),
        ("859", 0.1884, 0.886),
        ("6", 0.334, 0.8906),
        ("领", 0.6034, 0.9073),
        ("当前", 0.1193, 0.9467),
        ("20", 0.1886, 0.9486),
        ("40", 0.2603, 0.949),
        ("60", 0.334, 0.9486),
        ("80", 0.4065, 0.9476),
        ("100", 0.4794, 0.9476),
        ("600/500", 0.5972, 0.9467),
        ("4/8", 0.7379, 0.9476),
    ]),
    "ref_nshm_esc_menu_20261215.png": (1919, 1079, [
        ("业", 0.7827, 0.5209),
        ("小镇", 0.715, 0.5459),
        ("任务", 0.9218, 0.5551),
        ("排行", 0.975, 0.5505),
        ("游历", 0.7134, 0.5732),
        ("竞技", 0.8161, 0.601),
        ("珍玩", 0.715, 0.6233),
        ("开放", 0.9208, 0.6376),
        ("收藏", 0.715, 0.6515),
        ("设置", 0.9755, 0.6497),
        ("世界", 0.9213, 0.6756),
        ("N", 0.802, 0.6719),
        ("师徒", 0.7749, 0.7159),
        ("帮会", 0.8181, 0.7169),
        ("脱卡", 0.975, 0.7479),
        ("约战", 0.6936, 0.7757),
        ("自断经脉", 0.9742, 0.7729),
        ("教程", 0.9213, 0.7943),
        ("锦标", 0.6936, 0.7989),
        ("结义", 0.7759, 0.7998),
        ("情缘", 0.8192, 0.7998),
        ("态啥时候上线呀好孤独好", 0.1329, 0.8499),
        ("无助", 0.0761, 0.8814),
        ("抽奶茶券！", 0.8689, 0.912),
        ("且听雪落相思：男的更要", 0.1318, 0.9138),
        ("2", 0.4721, 0.9184),
        ("99(28)级", 0.5649, 0.9203),
        ("保护好自己", 0.0959, 0.9449),
        ("头条新", 0.7348, 0.9439),
        ("Q公告", 0.7801, 0.9467),
        ("扭蛋机", 0.8567, 0.9495),
        ("攻略", 0.9216, 0.9486),
        ("1.797亿", 0.8473, 0.9787),
    ]),
    "ref_nshm_photo_mode_20261213.png": (1919, 1079, [
        ("推荐", 0.1157, 0.2841),
        ("我的", 0.1146, 0.5338),
        ("画面", 0.037, 0.5449),
        ("灯光", 0.0448, 0.6214),
        ("福宝宝太可爱啦", 0.9323, 0.6121),
        ("官方", 0.1214, 0.6242),
        ("3080", 0.9114, 0.6492),
        ("角色", 0.0453, 0.6997),
        ("桃溪村滤镜", 0.9338, 0.7702),
        ("2800", 0.9114, 0.8054),
        ("专业", 0.0928, 0.8633),
        ("E", 0.1053, 0.943),
        ("重置", 0.7514, 0.9439),
        ("街拍", 0.0589, 0.9625),
        ("X", 0.3043, 0.9791),
        ("回车", 0.9234, 0.9703),
    ]),
    "ref_nshm_photo_board_20261213.png": (1919, 1079, [
        ("青崖书", 0.11, 0.0542),
        ("推荐", 0.334, 0.4495),
        ("本周开宝奖励", 0.173, 0.5459),
        ("游历", 0.3669, 0.6066),
        ("小镇", 0.4927, 0.6066),
        ("好感度", 0.617, 0.6075),
        ("朋友圈", 0.7421, 0.6075),
        ("拍照", 0.8676, 0.6057),
        ("完成任意游历事", 0.3669, 0.6608),
        ("领取经营收益", 0.4854, 0.6608),
        ("领取", 0.6321, 0.7011),
        ("参与朋友圈互动", 0.7415, 0.6608),
        ("完成一次拍照", 0.8676, 0.6627),
        ("8", 0.1063, 0.6719),
        ("16", 0.1704, 0.6728),
        ("24", 0.2293, 0.6738),
        ("件", 0.3669, 0.6895),
        ("建设小镇或与伙", 0.4917, 0.6886),
        ("或个人主页互动", 0.7421, 0.6877),
        ("伴互动", 0.4911, 0.715),
        ("或查看大宋头条", 0.7421, 0.7141),
        ("风云令", 0.1266, 0.7433),
        ("秘境宝库", 0.2147, 0.7424),
        ("日课点进度日", 0.1412, 0.8309),
        ("周课点进度>", 0.5993, 0.8309),
        ("探域寻珍≥", 0.7316, 0.8318),
        ("风云狂欢礼", 0.8629, 0.8318),
        ("新", 0.9224, 0.8193),
        ("已领取", 0.6019, 0.8647),
        ("领", 0.6024, 0.9073),
        ("当前", 0.1193, 0.9467),
        ("20", 0.1881, 0.9486),
        ("40", 0.2603, 0.949),
        ("60", 0.334, 0.9486),
        ("80", 0.4059, 0.9476),
        ("100", 0.4789, 0.9476),
        ("600/500", 0.5972, 0.9467),
        ("4/8", 0.7374, 0.9476),
        ("5/1", 0.8702, 0.9467),
    ]),
    "ref_nshm_main_world_20261215.png": (1919, 1079, [
        ("大轻功空格", 0.9669, 0.8234),
        ("运不负有心人。", 0.1016, 0.8517),
        ("依瑶甜", 0.1733, 0.855),
        ("竟得稀世机缘", 0.1011, 0.8823),
        ("终获顶级", 0.1746, 0.8809),
        ("内功倾照银华！", 0.1027, 0.9147),
        ("修为大", 0.1699, 0.9166),
        ("99(28)级", 0.5649, 0.9194),
        ("增，昂扬荡气震山河！", 0.1209, 0.9439),
        ("御气左Shift", 0.8744, 0.962),
    ]),
    "ref_nshm_battlepass_main_20261212.png": (1919, 1079, [
        ("上马", 0.9578, 0.671),
        ("承影·弓Z", 0.8999, 0.6942),
        ("大轻功空格", 0.9669, 0.8244),
        ("芝梦：求求你们了，带我", 0.1303, 0.8499),
        ("玩吧", 0.0761, 0.8795),
        ("[沈馥郁]获得了成就卡", 0.1235, 0.9138),
        ("99(28)级", 0.5654, 0.9212),
        ("蝶翼引珍·翩跹", 0.1073, 0.9449),
        ("望", 0.3663, 0.9601),
        ("冲刺左Shift", 0.8739, 0.962),
    ]),
    "ref_nshm_weekly_activity_claimable_20261215.png": (1919, 1079, [
        ("青崖书", 0.11, 0.0542),
        ("推荐", 0.334, 0.4495),
        ("本周开宝奖励", 0.1735, 0.544),
        ("竞技", 0.3679, 0.6066),
        ("游历", 0.4917, 0.6066),
        ("小镇", 0.618, 0.6066),
        ("朋友圈", 0.7421, 0.6075),
        ("好感度", 0.8671, 0.6066),
        ("已领", 0.3898, 0.6965),
        ("16", 0.1704, 0.6738),
        ("24", 0.2298, 0.6738),
        ("已领", 0.5162, 0.6956),
        ("已领", 0.6321, 0.6965),
        ("已领", 0.7582, 0.6946),
        ("已领", 0.8796, 0.6965),
        ("8", 0.1068, 0.6719),
        ("风云令", 0.1256, 0.7424),
        ("秘境宝库", 0.2137, 0.7424),
        ("可领取", 0.3768, 0.8179),
        ("日课点进度>", 0.1365, 0.8309),
        ("周活跃奖励", 0.2767, 0.8318),
        ("探域寻珍", 0.7483, 0.8309),
        ("风云狂欢礼", 0.864, 0.8318),
        ("生财", 0.5203, 0.8693),
        ("100", 0.2762, 0.8981),
        ("当前", 0.1483, 0.9467),
        ("当前进度", 0.2762, 0.9486),
        ("×100", 0.3695, 0.9449),
        ("200", 0.4429, 0.9467),
        ("300", 0.5151, 0.9467),
        ("400", 0.5873, 0.9467),
        ("500", 0.6592, 0.9467),
        ("5/8", 0.7566, 0.9458),
    ]),
    "20261222_120111_NSHM_DAILY_小镇.jpg": (1920, 1080, [
        ("小镇生产效率", 0.7953, 0.0745),
        ("总览", 0.9385, 0.0898),
        ("小镇已满级", 0.7016, 0.1343),
        ("欢迎光临", 0.7357, 0.5407),
        ("拜访好友", 0.6115, 0.5324),
        ("小镇", 0.0609, 0.8694),
        ("动作", 0.9479, 0.8343),
        ("可建", 0.8172, 0.8713),
        ("可招募", 0.9062, 0.8704),
        ("游", 0.1073, 0.8843),
        ("历", 0.1078, 0.9194),
        ("建造", 0.8052, 0.9292),
        ("编辑伙伴好友", 0.8969, 0.931),
        ("回车", 0.1521, 0.9593),
    ]),
}

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _frame(name):
    """帧名 → (rect, OCR 结果)。rect 用整帧，(0,0,w,h) 与真机窗口区域同构。"""
    w, h, items = FRAMES[name]
    rect = (0, 0, w, h)
    results = [
        {"text": t, "confidence": 0.99, "center": (cx * w, cy * h)}
        for t, cx, cy in items
    ]
    return rect, results


MODULE_FRAMES = (
    "ref_nshm_xiaozhen_20261214.png",
    "ref_nshm_youli_20261214.png",
    "20261222_120111_NSHM_DAILY_小镇.jpg",
)
NON_MODULE_FRAMES = (
    "ref_nshm_qingyashu_20261217.png",
    "ref_nshm_photo_board_20261213.png",
    "ref_nshm_weekly_activity_claimable_20261215.png",
    "ref_nshm_esc_menu_20261215.png",
    "ref_nshm_photo_mode_20261213.png",
    "ref_nshm_main_world_20261215.png",
    "ref_nshm_battlepass_main_20261212.png",
)


class _Logger:
    def __init__(self):
        self.lines = []

    def _log(self, msg, *args):
        self.lines.append(msg % args if args else str(msg))

    info = debug = warning = error = _log


class _Clock:
    """假时钟：每次取时间前进 0.4s，让 `_wait_page` 的轮询可数。"""

    def __init__(self):
        self.t = 0.0

    def time(self):
        self.t += 0.4
        return self.t


# ── [1] 左下页签条：14 张实机帧互斥矩阵 ─────────────────────────────────────

def test_tab_strip_matrix():
    print("[1] 左下页签条判据（模块页命中 / 其它页零命中）")
    for name in MODULE_FRAMES:
        rect, results = _frame(name)
        town_pt = ny._tab_center(results, rect, "小镇")
        youli_pt = ny._tab_center(results, rect, "游历")
        check(f"{name}：页签条命中（已在模块内）",
              ny._on_module_tabs(results, rect),
              (town_pt, youli_pt))
    for name in NON_MODULE_FRAMES:
        rect, results = _frame(name)
        check(f"{name}：页签条零命中（不误判成模块内）",
              not ny._on_module_tabs(results, rect),
              (ny._tab_center(results, rect, "小镇"),
               ny._tab_center(results, rect, "游历")))


# ── [2] #984 的盲点：页内按钮全丢、只剩页签条，入口仍要放行 ─────────────────

def test_module_open_survives_missing_page_markers():
    print("[2] 页内按钮消失时入口仍认得出（#984 盲点）")
    w, h = 1920, 1080
    rect = (0, 0, w, h)
    # 只留左下页签条，一个页内标记都没有（模拟场景加载/浮层遮挡）
    tabs_only = [
        {"text": "小镇", "confidence": 0.99, "center": (0.061 * w, 0.870 * h)},
        {"text": "游", "confidence": 0.99, "center": (0.108 * w, 0.886 * h)},
        {"text": "历", "confidence": 0.99, "center": (0.107 * w, 0.919 * h)},
        {"text": "回车", "confidence": 0.99, "center": (0.152 * w, 0.960 * h)},
    ]
    check("页签条命中", ny._on_module_tabs(tabs_only, rect))
    check("老判据（页内标记）确实判否——这就是 #984 报「模块没打开」的原因",
          not ny._is_module_page(tabs_only))
    check("入口判据（放宽版）放行", ny._is_module_open(tabs_only, rect))

    # 没有 rect（窗口区域取不到）时不许凭文字放行，行为回落到老判据
    check("rect 缺失时不凭页签放行", not ny._is_module_open(tabs_only, None))


# ── [3] 页面判定本体没被动过（页签判据只是入口闸的补充）──────────────────

def test_page_judgement_unchanged():
    print("[3] 页面判定回归（页签条不参与页面判定）")
    for name in MODULE_FRAMES:
        rect, results = _frame(name)
        page_ok = ny._is_town_page(results) or ny._is_youli_page(results)
        check(f"{name}：页内标记仍能判出游历/小镇页", page_ok)
    for name in NON_MODULE_FRAMES:
        rect, results = _frame(name)
        check(f"{name}：不判游历页", not ny._is_youli_page(results))
        check(f"{name}：不判小镇页", not ny._is_town_page(results))


# ── [4] 竖排拆字容错：只认「上下对齐 + 间距对」的两字 ──────────────────────

def test_vertical_split_geometry():
    print("[4] 竖排拆字容错（页签标签被拆成上下两字）")
    w, h = 1919, 1079
    rect = (0, 0, w, h)

    def mk(items):
        return [
            {"text": t, "confidence": 0.99, "center": (fx * w, fy * h)}
            for t, fx, fy in items
        ]

    # 实测形态：游在上、历在下，x 差 0.0006、y 间距 0.033
    normal = mk([("游", 0.1079, 0.886), ("历", 0.1073, 0.9194)])
    check("上下对齐的近距两字 → 拼回「游历」", ny._tab_center(normal, rect, "游历") is not None)
    mid = ny._tab_center(normal, rect, "游历")
    if mid:
        check("拼回的点击点落在页签区（左下角）",
              0.0 <= mid[0] / w <= 0.30 and 0.70 <= mid[1] / h <= 1.0, mid)

    wide = mk([("游", 0.1079, 0.886), ("历", 0.1800, 0.9194)])       # 横向离得远
    check("x 差超限的两字不拼（聊天行里的散字）", ny._tab_center(wide, rect, "游历") is None)

    far = mk([("游", 0.1079, 0.750), ("历", 0.1073, 0.9300)])        # 纵向离得远
    check("y 间距超限的两字不拼", ny._tab_center(far, rect, "游历") is None)

    reversed_ = mk([("历", 0.1073, 0.886), ("游", 0.1079, 0.9194)])  # 上下颠倒
    check("上下颠倒的两字不拼（顺序要 先上后下）",
          ny._tab_center(reversed_, rect, "游历") is None)

    only_one = mk([("游", 0.1079, 0.886)])
    check("只剩一个字不拼", ny._tab_center(only_one, rect, "游历") is None)

    chat = mk([("游历", 0.05, 0.85), ("卖东西的小镇商人", 0.15, 0.90)])
    check("长句里的「小镇」不算页签（长度闸）",
          ny._tab_center(chat, rect, "小镇") is None)


# ── [5] 白荆式页面登记：这一帧到底是哪一页 ────────────────────────────────

def test_classify_page():
    print("[5] classify_page 页面分类（日志/取证文案用）")
    expect = {
        "ref_nshm_xiaozhen_20261214.png": "town",
        "20261222_120111_NSHM_DAILY_小镇.jpg": "town",
        "ref_nshm_youli_20261214.png": "youli",
        "ref_nshm_qingyashu_20261217.png": "qingyashu",
        "ref_nshm_esc_menu_20261215.png": "esc_menu",
        "ref_nshm_main_world_20261215.png": "main_world",
    }
    for name, want in expect.items():
        _rect, results = _frame(name)
        got = ny.classify_page(results)
        check(f"{name} → {want}", got == want, got)

    popup = [
        {"text": "恭喜获得", "confidence": 0.99, "center": (960, 500)},
        {"text": "点击空白处关闭界面", "confidence": 0.99, "center": (960, 900)},
    ]
    check("领奖浮层 → reward_popup", ny.classify_page(popup) == "reward_popup")
    check("page_label 出中文（失败文案用）",
          ny.page_label(popup) == ny.PAGE_LABELS["reward_popup"])
    _rect, town = _frame("ref_nshm_xiaozhen_20261214.png")
    check("小镇页的 page_label 是「小镇页」", ny.page_label(town) == "小镇页", ny.page_label(town))


# ── [6] 等待超时要能复盘：逐帧判定 + 最后 3 帧文本 ─────────────────────────

def test_wait_page_timeout_diagnostics():
    print("[6] _wait_page 超时取证（#984 缺的就是这几行）")
    _rect, qingyashu = _frame("ref_nshm_qingyashu_20261217.png")
    logger = _Logger()

    orig = (ny.time, ny._ocr, ny._sleep, ny._stopped)
    ny.time = _Clock()
    ny._ocr = lambda lg, hw: list(qingyashu)
    ny._sleep = lambda seconds, stop_check=None: True
    ny._stopped = lambda stop_check=None: False
    try:
        ok, last = ny._wait_page(
            logger, 1, lambda r: False, None, 3.0, what="小镇模块",
        )
    finally:
        ny.time, ny._ocr, ny._sleep, ny._stopped = orig

    text = "\n".join(logger.lines)
    check("超时返回 False 且带回当帧结果", ok is False and bool(last))
    check("日志带上下文「小镇模块」", "小镇模块 页面等待超时" in text, text[:400])
    check("日志带逐帧判定摘要", "逐帧判定" in text, text[:400])
    check("摘要点名卡在青崖书", "青崖书×" in text, text[:400])
    check("日志带最后 3 帧文本样本", "最后 3 帧文本" in text and "青崖书" in text, text[:600])


# ── [7] 接线：小镇/游历入口真的换成了放宽判据 ──────────────────────────────

def test_wiring():
    print("[7] 接线（入口用 _is_module_open，失败文案带当帧页面）")
    runtime = PROJECT_ROOT / "src/game_auto/runtime"
    town_src = (runtime / "nshm_daily_town.py").read_text(encoding="utf-8")
    youli_src = (runtime / "nshm_youli.py").read_text(encoding="utf-8")

    check("小镇入口等待用 _is_module_open", "_is_module_open(r, rect)" in town_src, town_src[:200])
    check("小镇超时文案带当帧页面", "page_label(_results)" in town_src)
    check("游历入口等待用 _is_module_open", "_is_module_open(r, rect)" in youli_src)
    check("claim_town_once 前置闸用 _is_module_open", "if not _is_module_open(frame, rect)" in youli_src)
    check("页签拆字容错进了切页签路径",
          '_tab_center(results, rect, "小镇")' in youli_src
          and '_tab_center(results, rect, "游历")' in youli_src)


def main():
    test_tab_strip_matrix()
    test_module_open_survives_missing_page_markers()
    test_page_judgement_unchanged()
    test_vertical_split_geometry()
    test_classify_page()
    test_wait_page_timeout_diagnostics()
    test_wiring()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())