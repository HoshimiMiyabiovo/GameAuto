# -*- coding: utf-8 -*-
"""逆水寒手游「回赞」回归（2026-12-15 建立）。

用户 12-15 口径（十张 1919×1079 实机截图，参考帧存 `data/artifacts/ref_nshm_*_20261215.png`）：
「主世界逆水寒界面 esc，主页，详情，记录，有四个当天的点赞，我们要回赞。
点第一个头像，进入个人主页，点赞。esc 一次回到这个页面，反复重复即可。」

本套件覆盖 `runtime/nshm_like_back.py` 的判据与编排，**全部打桩**：不读
flow_configs.json（配置内容不参与回归断言）、不碰真实窗口/OCR/鼠标键盘、不写生产库；
夹具里的昵称/帮会全是编造的假值。

1. 页面判据互斥：主世界 / ESC 菜单 / 自己的个人主页 / 详情展开态 / 点赞记录弹窗 /
   他人个人主页（点赞/已赞两态）/ 点击头像弹窗，各自只命中自己；
2. 标签定位：OCR 合框文字（`2879详情`、`点赞82.2万详情`、`已赞82.2万详情`）里
   子串点击点按字符权重估算；`_find_label_item` 精确优先并排除 `个人主页` / `点赞记录`
   这类子串噪声；点赞按钮状态完整词优先、再按结构认「首字被装饰压丢」的
   `赞167.6万|详情` / `已费` / `赞`（ambiguous），免检测识别按钮左段读到已/点才判态；
3. 点赞记录解析：只认时间行文字（支持 OCR 把时间冒号读成 `;`、缺空格紧凑日期），
   当天过滤、左右两列 UI 顺序、时间戳数字键抗分隔符抖动、头像点按时间框反推；
4. `load_like_back_step`：配置读取 / 禁用 / 无步骤 / 异常 → None / 返回副本；
5. 主路：主世界 ESC → 主页 → 详情 → 记录 → 逐条当天记录（点头像 → 进入个人主页 →
   点赞并确认「已赞」→ ESC 一次回记录）→ 关弹窗回主世界；旧日期记录不碰；
   已赞的跳过不重点；今日无记录是空态成功；重复 ESC 多层也能回主世界；
   **12-19 残留层**：起点是「大世界 + 一层不挡 HUD 的浮层」（拍照模式/领奖浮层那种），
   第 1 下 ESC 只关层、第 2 下开菜单；干净主世界仍只按一次，不多按；
6. 诚实失败：菜单/主页/详情/记录/弹窗/他人主页/点赞按钮任一识别不到、点赞后没变
   「已赞」（只点一次不重试）、ESC 一次没回记录、回不到主世界，全部如实失败并先取证；
   菜单始终开不出来时**画面不变即停手**（不按满 5 次）；用户停止不取证；
7. 12-17 OCR 丢首字现场：整窗只剩 `赞167.6万|详情` 时——已赞的靠首字复核
   跳过、未赞的认出「点赞」点一次并确认、点完才丢字也判成功、复核仍读不出则
   一次不点如实失败（防误触取消赞）；
8. 12-20 标题压字现场（`flow_failures/20261220_182012_NSHM_LIKE_BACK_进入个人主页`）：
   对方主页主题装饰把左上「个人主页」压成「主页」，13 个文本框仍判对方主页；
   自己的主页标题被压字仍判自己的主页；ESC 菜单自带「主页」、他人词不足 2 个、
   对方页只认到 1 个他人词都不串页；
9. 接线：`BUILTIN_ACTIONS` 含 `nshm_like_back`、`_STEP_ACTION_SPECS` 指向
   `run_like_back`、控制器钩子把它排在战令之后、页面判据已登记；
10. 真机帧回放（显式开关 `GAMEAUTO_NSHM_REAL_FRAMES=1`）：用真实 OCR 引擎跑 9 张
   参考帧验证判据矩阵与记录解析，默认跳过（不付引擎冷启动成本）。

跑法：.venv\\Scripts\\python.exe tests/suite_nshm_like_back_20261215.py
"""

import datetime
import logging
import os
import re
import sys
import types
from pathlib import Path

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from game_auto.runtime import nshm_like_back as lb  # noqa: E402

FAILURES = []
LOG = logging.getLogger("nshm_like_back_test")
LOG.setLevel(logging.CRITICAL)

REGION = (0, 0, 1919, 1079)
TODAY = datetime.date.today()
TODAY_STR = TODAY.strftime("%Y/%m/%d")
YESTERDAY_STR = (TODAY - datetime.timedelta(days=1)).strftime("%Y/%m/%d")
OLDER_STR = (TODAY - datetime.timedelta(days=2)).strftime("%Y/%m/%d")


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


def ocr(text, cx, cy, w=40, h=20, conf=0.95):
    """伪造一条 OCR 结果（box/center 都是屏幕坐标，与 _ocr_scan 约定一致）。"""
    return {
        "text": text,
        "confidence": conf,
        "box": (int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)),
        "center": (int(cx), int(cy)),
    }


# ── 合成帧（坐标取自 1919×1079 实机帧，文字/昵称全是假值）──────────────────────

def main_world_frame():
    return [
        ocr("菠萝农场·种植", 230, 44, w=210, h=34, conf=1.0),
        ocr("跳跃空格", 1300, 700, w=110, h=34, conf=1.0),
        ocr("冲刺左Shift", 1680, 1040, w=134, h=34, conf=1.0),
        ocr("99(28)级", 1084, 991, w=110, h=34, conf=1.0),
        ocr("望气", 716, 1036, w=50, h=22, conf=1.0),
    ]


def esc_menu_frame(with_home=True):
    items = [
        ocr("角色", 1871, 166, w=64, h=38, conf=1.0),
        ocr("背包", 1871, 378, w=64, h=38, conf=1.0),
        ocr("宠物", 1872, 486, w=58, h=32, conf=1.0),
        ocr("排行", 1871, 594, w=64, h=38, conf=1.0),
        ocr("设置", 1872, 701, w=62, h=38, conf=1.0),
        ocr("脱卡", 1871, 807, w=60, h=32, conf=0.85),
        ocr("自断经脉", 1870, 834, w=97, h=30, conf=1.0),
        ocr("扭蛋机", 1644, 1024, w=90, h=29, conf=1.0),
        ocr("攻略", 1768, 1024, w=87, h=37, conf=1.0),
        ocr("抽奶茶券！", 1668, 985, w=115, h=50, conf=0.98),
        ocr("庄园", 1330, 244, w=70, h=36, conf=1.0),
        ocr("副本", 1568, 522, w=90, h=50, conf=1.0),
    ]
    if with_home:
        items.append(ocr("主页", 1871, 273, w=64, h=38, conf=1.0))
    return items


def self_profile_frame(expanded=False, with_detail=True, with_record=True):
    items = [
        ocr("个人主页？", 279, 58, w=246, h=49, conf=1.0),
        ocr("沉浸朋友圈", 1177, 99, w=208, h=40, conf=1.0),
        ocr("名片", 1330, 100, w=70, h=30, conf=1.0),
        ocr("编辑", 1449, 100, w=72, h=38, conf=1.0),
        ocr("闯荡江湖", 191, 707, w=258, h=70, conf=1.0),
        ocr("历史荣耀", 167, 821, w=198, h=56, conf=1.0),
        ocr("行侠成就", 165, 922, w=194, h=49, conf=1.0),
    ]
    if expanded:
        items += [
            ocr("热度值 2879", 1498, 78, w=202, h=34, conf=0.97),
            ocr("详情", 1805, 80, w=112, h=41, conf=1.0),
            ocr("贡献总排名", 1420, 164, w=158, h=33, conf=1.0),
            ocr("贡献周排名", 1622, 164, w=158, h=33, conf=1.0),
            ocr("管理", 1848, 162, w=66, h=37, conf=1.0),
            ocr("求赞", 1813, 652, w=116, h=43, conf=1.0),
        ]
        if with_record:
            items.append(ocr("记录", 1655, 650, w=92, h=43, conf=1.0))
    else:
        if with_detail:
            # 实帧折叠态 OCR 把「热度值 2879」与「详情」并成一个框
            items.append(ocr("2879详情", 1752, 77, w=226, h=40, conf=1.0))
        else:
            items.append(ocr("2879", 1500, 78, w=78, h=34, conf=1.0))
    return items


_RECORD_ROWS = (272, 449, 627, 803)
_LEFT_TIMES = ("18:35:44", "10:34:02", "09:22:46", "05:48:26")
_RIGHT_TIMES = ("19:13:44", "15:47:41", "10:01:53", "21:10:13")
_FAKE_NAMES = ("玩家甲", "玩家乙", "玩家丙", "玩家丁", "玩家戊", "玩家己", "玩家庚", "玩家辛")


def record_frame(today_count=4, *, sep=":"):
    """点赞记录弹窗：左列 1~4、右列 5~8；前 today_count 条是今天的（按 UI 顺序）。"""
    items = [
        ocr("点赞记录", 410, 143, w=212, h=56, conf=1.0),
        ocr("保留近6个月的记录，记录更新可能会延迟", 485, 956, w=518, h=28, conf=1.0),
    ]
    for idx in range(8):
        col = idx // 4
        row = idx % 4
        cx = 506 if col == 0 else 1256
        cy = _RECORD_ROWS[row]
        if idx < today_count:
            date_s = TODAY_STR
        elif idx < today_count + 4:
            date_s = YESTERDAY_STR
        else:
            date_s = OLDER_STR
        tm = (_LEFT_TIMES if col == 0 else _RIGHT_TIMES)[row]
        if ":" in tm and sep != ":":
            tm = tm.replace(":", sep)
        items.append(ocr(
            f"{date_s} {tm}", cx, cy, w=252, h=28, conf=0.95,
        ))
        items.append(ocr(f"{_FAKE_NAMES[idx]}【假帮会】", cx, cy - 31, w=274, h=34, conf=1.0))
        items.append(ocr("点赞主页为你增加了1点热度", cx + 45, cy + 53, w=346, h=28, conf=1.0))
        items.append(ocr(str(idx % 4 + 1), 244 if col == 0 else 995, cy + 30, w=24, h=26, conf=1.0))
    return items


def popup_frame():
    items = record_frame(today_count=4)
    items += [
        ocr("玩家甲", 503, 300, w=70, h=39, conf=1.0),
        ocr("帮会：假帮会", 587, 364, w=130, h=34, conf=1.0),
        ocr("进入个人主页", 478, 467, w=196, h=34, conf=1.0),
    ]
    return items


def other_profile_frame(liked=False, with_like=True, degraded=False):
    items = [
        ocr("个人主页", 254, 60, w=196, h=55, conf=1.0),
        ocr("沉浸加为好友私聊", 1224, 100, w=302, h=38, conf=1.0),
        ocr("打赏", 1446, 102, w=62, h=30, conf=0.98),
        ocr("互赞恢复", 1067, 412, w=1140, h=520, conf=1.0),
        ocr("补赞中！", 716, 704, w=1250, h=580, conf=1.0),
    ]
    if with_like:
        if degraded:
            # 2026-12-17 两帧取证形态：装饰压掉首字，只剩「赞167.6万|详情」。
            items.append(ocr("赞167.6万|详情", 1720, 76, w=334, h=44, conf=0.96))
        else:
            text = "已赞82.2万详情" if liked else "点赞82.2万详情"
            items.append(ocr(text, 1700, 75, w=334, h=44, conf=0.98))
    return items


def other_profile_title_occluded_frame():
    """2026-12-20 18:20 #941 实帧（「冷月」的对方主页）的 13 个 OCR 文本框。

    顶部主题横幅压住左上标题「个人主页」前两字 → OCR 只读出「主页」；
    「打赏」「朋友圈」并成一框「打赏朋友圈」；点赞按钮首字被压 → 「赞1785」+「详情」。
    """
    return [
        ocr("主页", 264, 75, w=112, h=42, conf=1.00),
        ocr("赞1785", 1623, 80, w=124, h=34, conf=1.00),
        ocr("详情", 1760, 78, w=84, h=32, conf=1.00),
        ocr("更多", 878, 93, w=64, h=34, conf=0.85),
        ocr("沉浸", 1014, 93, w=64, h=34, conf=1.00),
        ocr("私聊", 1121, 93, w=64, h=34, conf=1.00),
        ocr("名片", 1231, 93, w=62, h=34, conf=1.00),
        ocr("打赏朋友圈", 1395, 93, w=158, h=36, conf=0.99),
        ocr("冷月", 236, 224, w=66, h=40, conf=0.89),
        ocr("浅拾光", 80, 324, w=90, h=32, conf=0.93),
        ocr("二当家", 186, 322, w=72, h=30, conf=1.00),
        ocr("玲珑相思", 383, 320, w=106, h=32, conf=1.00),
        ocr("闯荡江湖", 150, 765, w=196, h=56, conf=0.98),
    ]


# ── 1. 页面判据互斥 ──────────────────────────────────────────────────────────

def test_page_predicates():
    print("[1] 页面判据矩阵（合成帧，六层互斥）")
    frames = {
        "main": main_world_frame(),
        "menu": esc_menu_frame(),
        "self": self_profile_frame(False),
        "detail": self_profile_frame(True),
        "records": record_frame(4),
        "records_main": record_frame(4),
        "popup": popup_frame(),
        "other": other_profile_frame(False),
        "liked": other_profile_frame(True),
        "other_title_occluded": other_profile_title_occluded_frame(),
        "unknown": [ocr("未知画面", 500, 500)],
    }
    checks = {
        "menu": (lb._is_esc_menu_page, {"menu"}),
        "self": (lb._is_self_profile_page, {"self", "detail"}),
        "detail": (lb._is_profile_detail_page, {"detail"}),
        "records": (lb._is_like_record_page, {"records", "records_main", "popup"}),
        "other": (lb._is_other_profile_page, {"other", "liked", "other_title_occluded"}),
    }
    for page, (fn, positives) in checks.items():
        for name, frame in frames.items():
            want = name in positives
            got = fn(frame)
            check(f"{page} 判据 on {name} == {want}", got is want, got)

    check("主世界帧不被任何页面判据认领",
          not any(fn(frames["main"]) for fn, _ in checks.values()))
    check("空 OCR 不认领任何页面",
          not any(fn([]) for fn, _ in checks.values()))


# ── 2. 标签定位与点赞状态 ─────────────────────────────────────────────────────

def test_label_and_like_state():
    print("[2] 合框子串点击点 / 标签查找 / 点赞状态")
    merged_detail = ocr("2879详情", 1752, 77, w=226, h=40, conf=1.0)
    x, y = lb.label_point(merged_detail, "详情")
    check("2879详情 的「详情」点靠右", abs(x - 1811) <= 4 and abs(y - 77) <= 1, (x, y))

    merged_like = ocr("点赞82.2万详情", 1700, 75, w=334, h=44, conf=0.98)
    x, y = lb.label_point(merged_like, "点赞")
    check("点赞82.2万详情 的「点赞」点在按钮左段",
          1530 <= x <= 1620 and abs(y - 75) <= 1, (x, y))

    merged_liked = ocr("已赞82.2万详情", 1700, 75, w=334, h=44, conf=0.95)
    x2, _ = lb.label_point(merged_liked, "已赞")
    check("已赞合框同样能定位到左段", 1530 <= x2 <= 1620, x2)

    exact = ocr("进入个人主页", 478, 467, w=196, h=34, conf=1.0)
    check("整词标签点就是框中心", lb.label_point(exact, "进入个人主页") == (478.0, 467.0),
          lb.label_point(exact, "进入个人主页"))
    check("子串不存在时退回框中心",
          lb.label_point(exact, "不存在的词") == (478.0, 467.0))

    mixed = [ocr("个人主页", 254, 60, w=196, h=55, conf=1.0),
             ocr("主页", 1871, 273, w=64, h=38, conf=1.0)]
    home = lb._find_label_item(mixed, lb.HOME_TEXTS, exclude_substrings=lb.HOME_EXCLUDE_TEXTS)
    check("ESC 菜单找「主页」不会被「个人主页」抢走",
          home is not None and home["text"] == "主页", home and home["text"])

    both_record = [ocr("点赞记录", 410, 143, w=212, h=56, conf=1.0),
                   ocr("记录", 1655, 650, w=92, h=43, conf=1.0)]
    rec = lb._find_label_item(both_record, lb.RECORD_BUTTON_TEXTS,
                              exclude_substrings=lb.RECORD_BUTTON_EXCLUDE_TEXTS)
    check("找「记录」按钮排除「点赞记录」标题",
          rec is not None and rec["text"] == "记录", rec and rec["text"])

    state, item = lb.like_button_state(other_profile_frame(False))
    check("对方主页未赞 → todo", state == "todo" and item is not None
          and item["text"].startswith("点赞"), (state, item and item["text"]))
    state, item = lb.like_button_state(other_profile_frame(True))
    check("对方主页已赞 → liked", state == "liked" and item is not None
          and item["text"].startswith("已赞"), (state, item and item["text"]))
    state, item = lb.like_button_state(other_profile_frame(False, with_like=False))
    check("背景 互赞恢复/补赞中 不误判成点赞按钮", state == "unknown" and item is None,
          (state, item))
    noise = [
        ocr("互赞恢复", 1067, 412, w=1140, h=520, conf=1.0),
        ocr("补赞中！", 716, 704, w=1250, h=580, conf=1.0),
        ocr("点赞主页为你增加了1点热度", 555, 325, w=346, h=28, conf=1.0),
        ocr("点赞记录", 410, 143, w=212, h=56, conf=1.0),
    ]
    state, item = lb.like_button_state(noise)
    check("记录行/弹窗标题的「点赞」不算点赞按钮", state == "unknown", (state, item))
    both = other_profile_frame(False) + [ocr("已赞82.2万详情", 1700, 75, w=334, h=44, conf=0.95)]
    state, _ = lb.like_button_state(both)
    check("已赞与点赞同帧时以已赞为准（避免误点取消）", state == "liked", state)

    # ── 2026-12-17 OCR 丢首字：结构匹配 + 首字复核 ──────────────────────────
    degraded = other_profile_frame(degraded=True)
    state, item = lb.like_button_state(degraded)
    check("丢首字只剩 赞167.6万|详情 → 仍认出按钮（ambiguous）",
          state == "ambiguous" and item is not None, (state, item and item["text"]))
    pt = lb.like_click_point(item)
    check("丢字按钮的点击点落在左侧「赞」上",
          1530 <= pt[0] <= 1625 and abs(pt[1] - 76) <= 1, pt)

    region = lb.like_prefix_regions(item)[0]
    check("首字复核区域从按钮左缘向左扩、约 2.3 行高宽",
          region is not None
          and region[0] <= 1720 - 334 / 2
          and 88 <= region[2] <= 110
          and 48 <= region[3] <= 62,
          region)
    check("首字复核默认五刀（框内三刀 + 只给「赞」小框时左移两刀）",
          len(lb.like_prefix_regions(item)) == 5,
          lb.like_prefix_regions(item))

    split_liked = [ocr("已费", 1603, 72, w=64, h=41, conf=0.82),
                   ocr("167.6万详情", 1740, 78, w=230, h=33, conf=1.0)]
    state, item = lb.like_button_state(split_liked)
    check("首字独立成框且赞读成费（已费）→ liked",
          state == "liked" and item is not None and item["text"] == "已费",
          (state, item and item["text"]))
    state, _ = lb.like_button_state(
        [ocr("赞167.6万|详情", 1720, 76, w=334, h=44, conf=0.96),
         ocr("已赞", 1603, 72, w=64, h=41, conf=0.81)])
    check("同帧丢字框 + 独立已赞 → 以已赞为准",
          state == "liked", state)
    state, _ = lb.like_button_state([ocr("赞", 1603, 72, w=32, h=41, conf=0.97)])
    check("只剩一个「赞」也算按钮（ambiguous），不再报找不到按钮",
          state == "ambiguous", state)

    calls = []

    def fake_recognize(logger, region):
        calls.append(region)
        return "已赞", 0.66

    orig_rect, orig_recognize = lb._rect, lb._recognize_region
    lb._rect = lambda hwnd: REGION
    lb._recognize_region = fake_recognize
    try:
        resolved = lb._resolve_like_state(LOG, 1234, item)
        check("首字复核读到已赞 → liked", resolved == "liked", resolved)
        check("首字复核只裁按钮左段（约 2 行字宽）",
              calls and all(r[2] <= 130 for r in calls), calls)
        lb._recognize_region = lambda logger, region: ("赞", 0.9)
        resolved = lb._resolve_like_state(LOG, 1234, item)
        check("首字复核仍只读到赞 → ambiguous（不盲点）", resolved == "ambiguous", resolved)
    finally:
        lb._rect, lb._recognize_region = orig_rect, orig_recognize


# ── 3. 点赞记录解析 ───────────────────────────────────────────────────────────

def test_recognize_wrapper():
    print("[2b] 免检测识别适配层")
    import numpy as np

    from game_auto.runtime.onnxocr_precision import OnnxOcrEngine

    seen = {}

    class FakeInner:
        def ocr(self, img, det=True, rec=True, cls=False):
            seen.update(det=det, rec=rec, cls=cls)
            return [[("已赞", 0.87), ("已赞", 0.50)]]

    eng = OnnxOcrEngine(FakeInner(), "fake")
    got = eng.recognize(np.zeros((20, 64, 3), dtype=np.uint8))
    check("免检测识别只走识别头（det=False）",
          seen == {"det": False, "rec": True, "cls": False}, seen)
    check("多个候选取最高分", got == ("已赞", 0.87), got)

    class Empty:
        def ocr(self, img, det=True, rec=True, cls=False):
            return []

    check("识别头无结果 → None", OnnxOcrEngine(Empty(), "fake").recognize(
        np.zeros((20, 64, 3), dtype=np.uint8)) is None)


def test_parse_like_records():
    print("[3] 点赞记录解析：日期/当天过滤/排序/头像几何/键稳定")
    entries = lb.parse_like_records(record_frame(4), REGION, today=TODAY)
    check("一页 8 条全部解析出来", len(entries) == 8, len(entries))
    check("前 4 条判当天、后 4 条不是",
          [e["is_today"] for e in entries] == [True] * 4 + [False] * 4,
          [e["is_today"] for e in entries])
    check("排序是左列 1~4 再右列 5~8",
          [e["column"] for e in entries] == [0, 0, 0, 0, 1, 1, 1, 1]
          and [round(e["sort_y"]) for e in entries] == list(_RECORD_ROWS) * 2,
          [(e["column"], round(e["sort_y"])) for e in entries])
    first = entries[0]["avatar_point"]
    check("第一条头像点按时间框反推落在左列头像位",
          abs(first[0] - 318) <= 8 and abs(first[1] - 303) <= 8, first)
    second = entries[1]["avatar_point"]
    check("第二条头像点 y 落在第二行头像位",
          abs(second[1] - 478) <= 8 and abs(second[0] - 318) <= 12, second)
    right = entries[4]["avatar_point"]
    check("右列头像点在右列头像位",
          abs(right[0] - 1069) <= 12 and abs(right[1] - 303) <= 8, right)

    semicolon = lb.parse_like_records(record_frame(4, sep=";"), REGION, today=TODAY)
    check("OCR 把时间冒号读成 ; 时键不变",
          [e["key"] for e in semicolon] == [e["key"] for e in entries],
          ([e["key"] for e in semicolon], [e["key"] for e in entries]))
    compact = [ocr(f"{TODAY_STR}18:35:44", 506, 272, w=252, h=28)]
    compact_entries = lb.parse_like_records(compact, REGION, today=TODAY)
    check("日期与时间粘在一起（缺空格）仍能解析",
          len(compact_entries) == 1 and compact_entries[0]["is_today"],
          compact_entries)
    check("today 传字符串/date 同口径",
          len(lb.parse_like_records(record_frame(4), REGION, today=TODAY.isoformat().replace("-", "/"))) == 8)
    older = lb.parse_like_records(record_frame(0), REGION, today=TODAY)
    check("全旧记录时没有 is_today", not any(e["is_today"] for e in older))

    low_conf = [ocr(f"{TODAY_STR} 18:35:44", 506, 272, w=252, h=28, conf=0.2)]
    check("低置信度时间行不算记录",
          lb.parse_like_records(low_conf, REGION, today=TODAY) == [])

    dup = [ocr(f"{TODAY_STR} 18:35:44", 506, 272, w=252, h=28),
           ocr(f"{TODAY_STR} 18:35:44", 506, 449, w=252, h=28)]
    check("同一时间戳重复框去重",
          len(lb.parse_like_records(dup, REGION, today=TODAY)) == 1)


# ── 4. 步骤参数读取 ────────────────────────────────────────────────────────────

def test_load_like_back_step():
    print("[4] load_like_back_step：只认 nshm_like_back 步骤")
    check("流程键是 NSHM_LIKE_BACK", lb.FLOW_KEY == "NSHM_LIKE_BACK", lb.FLOW_KEY)
    check("动作名是 nshm_like_back", lb.ACTION == "nshm_like_back", lb.ACTION)

    from game_auto.runtime import foreground_flow_runner as ffr

    configs = {
        "ok": {
            "enabled": True,
            "steps": [
                {"name": "等待", "action": "wait_template", "template": "x.png"},
                {"name": "回赞", "action": "nshm_like_back", "timeout_sec": 77, "max_likes": 5},
            ],
        },
        "disabled": {"enabled": False, "steps": [{"action": "nshm_like_back"}]},
        "no_step": {"enabled": True, "steps": [{"action": "press_key", "key": "escape"}]},
        "no_steps": {"enabled": True},
    }
    orig = ffr._load_flow_config
    try:
        ffr._load_flow_config = lambda key: configs["ok"]
        step = lb.load_like_back_step(LOG)
        check("挑出 nshm_like_back 步骤并带出参数",
              step is not None and step.get("action") == lb.ACTION
              and step.get("timeout_sec") == 77 and step.get("max_likes") == 5,
              step)
        step["timeout_sec"] = 999
        check("返回副本（改它不影响配置）",
              configs["ok"]["steps"][1]["timeout_sec"] == 77,
              configs["ok"]["steps"][1])
        for name in ("disabled", "no_step", "no_steps"):
            ffr._load_flow_config = lambda key, _n=name: configs[_n]
            check(f"{name} → None", lb.load_like_back_step(LOG) is None)

        ffr._load_flow_config = lambda key: None
        check("流程未配置 → None", lb.load_like_back_step(LOG) is None)

        def boom(key):
            raise RuntimeError("配置损坏")

        ffr._load_flow_config = boom
        check("读取异常 → None（不抛）", lb.load_like_back_step(LOG) is None)
        check("不传 logger 也能跑", lb.load_like_back_step() is None)
    finally:
        ffr._load_flow_config = orig


# ── 5/6. 全流程打桩：主路 / 空态 / 已赞跳过 / 各类诚实失败 ─────────────────────

class FlowEnv:
    """回赞流程的假界面状态机：点哪个控件就切到对应下一页，OCR 返回该页帧。"""

    def __init__(self, *, today_count=4, already_keys=(), fails=None,
                 records_over_self=False, click_allowed=True, like_mode="normal",
                 leftover_layers=0, bounce_once=0):
        self.today_count = today_count
        self.already_keys = set(already_keys)
        self.fails = dict(fails or {})
        self.records_over_self = records_over_self
        self.click_allowed = click_allowed
        # 2026-12-22 12:32 #995：点弹窗「进入个人主页」后没进对方主页，连记录弹窗
        # 一起被关、画面退回主世界（>0 时下一次这样的点击就退回主世界，逐次递减）
        self.bounce_once = int(bounce_once)
        # normal / degraded_liked / degraded_todo / degraded_verify / degraded_unreadable
        self.like_mode = like_mode
        # 前一条流程留下的、**不挡 HUD** 的残留层（12-19 现场：拍照模式 / 领奖浮层）。
        # >0 时起点同样满足「主世界」判据，但上面还压着一层，第一下 ESC 只能关掉它。
        self.leftover_layers = int(leftover_layers)
        self.state = "layer" if self.leftover_layers else "main"
        self.pending = None
        self.clicks = []
        self.avatar_clicks = []
        self.like_clicks = []
        self.escapes = []
        self.prefix_calls = []
        self.sleeps = 0.0
        self.entries = lb.parse_like_records(record_frame(today_count), REGION, today=TODAY)

    def _like_frame_degraded(self, liked):
        if self.like_mode in ("degraded_liked", "degraded_todo", "degraded_unreadable"):
            return True
        if self.like_mode == "degraded_verify":
            return bool(liked)
        return False

    def _other_frame(self, liked):
        return other_profile_frame(
            liked, degraded=self._like_frame_degraded(liked))

    def recognize_region(self, logger, region):
        """首字复核打桩：按当前页面返回按钮左段应读到的单行文字。"""
        self.prefix_calls.append(region)
        if self.like_mode == "degraded_unreadable":
            return "赞", 0.93
        if self.state == "other_liked":
            return "已赞", 0.68
        if self.state == "other_todo":
            return "点赞", 0.72
        return None

    def frame(self):
        st = self.state
        if st == "main":
            return main_world_frame()
        if st == "layer":
            # 大世界 + 一层不挡 HUD 的残留层：主世界判据照样成立（12-19 事故根因）
            return main_world_frame() + [
                ocr("拍照模式", 960, 60, w=140, h=34, conf=1.0),
                ocr("点击空白处关闭", 960, 1010, w=220, h=30, conf=1.0),
            ]
        if st == "menu":
            return esc_menu_frame(with_home=not self.fails.get("no_home"))
        if st == "self_profile":
            return self_profile_frame(
                expanded=False, with_detail=not self.fails.get("no_detail"))
        if st == "self_detail":
            return self_profile_frame(
                expanded=True, with_detail=not self.fails.get("no_detail"),
                with_record=not self.fails.get("no_record"))
        if st == "records":
            return record_frame(self.today_count)
        if st == "popup":
            return popup_frame()
        if st == "other_todo":
            return self._other_frame(False)
        if st == "other_liked":
            return self._other_frame(True)
        if st == "other_no_like":
            return other_profile_frame(False, with_like=False)
        return [ocr("未知画面", 500, 500)]

    def _nearest_entry(self, center):
        best, best_d = None, 1e9
        for entry in self.entries:
            dx = entry["avatar_point"][0] - center[0]
            dy = entry["avatar_point"][1] - center[1]
            d = (dx * dx + dy * dy) ** 0.5
            if d < best_d:
                best, best_d = entry, d
        return best, best_d

    def click(self, logger, center):
        if not self.click_allowed:
            return False
        x, y = center
        self.clicks.append((self.state, round(x), round(y)))
        st = self.state
        if st == "menu":
            if not self.fails.get("no_home") and abs(x - 1871) <= 45 and abs(y - 273) <= 30:
                self.state = "unknown" if self.fails.get("self_profile_timeout") else "self_profile"
            return True
        if st == "self_profile":
            if self.fails.get("no_detail"):
                return True
            if x > 1600 and abs(y - 77) <= 30:
                if not self.fails.get("detail_stuck"):
                    self.state = "self_detail"
            return True
        if st == "self_detail":
            if self.fails.get("no_record"):
                return True
            if abs(x - 1655) <= 70 and abs(y - 650) <= 30:
                if not self.fails.get("records_stuck"):
                    self.state = "records"
            return True
        if st == "records":
            entry, dist = self._nearest_entry(center)
            if entry is not None and dist <= 60:
                self.avatar_clicks.append(entry["key"])
                if not self.fails.get("no_popup"):
                    self.pending = entry
                    self.state = "popup"
            return True
        if st == "popup":
            if abs(x - 478) <= 90 and abs(y - 467) <= 30:
                if self.bounce_once > 0:
                    # 点完就退：记录弹窗也一起没了，落回主世界（挂着 HUD，随后淡出）
                    self.bounce_once -= 1
                    self.state = "main"
                elif not self.fails.get("profile_stuck"):
                    key = self.pending["key"] if self.pending else ""
                    if self.fails.get("missing_like_button"):
                        self.state = "other_no_like"
                    elif key in self.already_keys:
                        self.state = "other_liked"
                    else:
                        self.state = "other_todo"
            return True
        if st == "other_todo":
            if 1500 <= x <= 1650 and abs(y - 75) <= 30:
                self.like_clicks.append((round(x), round(y)))
                if not self.fails.get("like_stuck"):
                    self.state = "other_liked"
            return True
        return True

    def escape(self, logger):
        self.escapes.append(self.state)
        st = self.state
        if st == "main":
            self.state = "unknown" if self.fails.get("menu_stuck") else "menu"
        elif st == "layer":
            # 第一下 ESC 只关掉残留层，画面落回干净大世界，菜单还得再按一下
            self.leftover_layers -= 1
            self.state = "layer" if self.leftover_layers > 0 else "main"
        elif st == "menu":
            self.state = "main"
        elif st == "self_profile":
            self.state = "menu"
        elif st == "self_detail":
            self.state = "self_profile"
        elif st == "records":
            if self.fails.get("back_fail"):
                self.state = "unknown"
            elif self.records_over_self:
                self.records_over_self = False
                self.state = "self_profile"
            else:
                self.state = "main"
        elif st in ("other_liked", "other_todo", "other_no_like"):
            self.state = "unknown" if self.fails.get("return_stuck") else "records"
        elif st == "popup":
            self.state = "records"

    def is_main_world(self, results):
        texts = lb._texts(results)
        if sum(1 for w in ("跳跃", "冲刺", "上马", "承影")
               if any(w in t for t in texts)) >= 2:
            return True
        return any(re.match(r"^\d+\(\d+\)级$", t) for t in texts)

    def make_fake(self, stop_check=None):
        calls = {"clicks": self.clicks, "escapes": self.escapes}
        fake = types.SimpleNamespace(
            _ocr=lambda logger, hwnd: self.frame(),
            _rect=lambda hwnd: REGION,
            _click_screen=self.click,
            _press_escape=self.escape,
            _stopped=lambda check: bool(check and check()),
            _sleep=lambda sec, check=None: (
                setattr(self, "sleeps", self.sleeps + sec)
                or not (check and check())
            ),
            _wait_page=lambda logger, hwnd, pred, check, timeout: (
                (True, self.frame()) if pred(self.frame()) else (False, self.frame())
            ),
            _is_main_world=self.is_main_world,
        )
        return fake, calls


def _run_env(env, *, step=None, stop_check=None):
    failures = []

    def record(logger, hwnd, stage, detail, results):
        failures.append((stage, detail))

    orig_youli = lb._youli
    orig_record = lb._record_failure
    orig_recognize = lb._recognize_region
    lb._youli = lambda: env.make_fake(stop_check)[0]
    lb._record_failure = record
    lb._recognize_region = env.recognize_region
    try:
        ok, msg = lb.run_like_back(
            LOG, 1234, step or {"action": "nshm_like_back", "timeout_sec": 60},
            stop_check=stop_check,
        )
    finally:
        lb._youli = orig_youli
        lb._record_failure = orig_record
        lb._recognize_region = orig_recognize
    return ok, msg, failures


def test_main_flow():
    print("[5] 主路：当天记录逐条回赞、不碰旧记录、已赞跳过、空态")
    env = FlowEnv(today_count=4)
    ok, msg, failures = _run_env(env)
    check("主路成功", ok is True and not failures, (ok, msg, failures))
    check("摘要写今日 4 条、新回赞 4、已赞跳过 0",
          msg == "回赞完成：今日 4 条，新回赞 4 条，已赞跳过 0 条", msg)
    today_keys = [e["key"] for e in env.entries if e["is_today"]]
    check("4 条当天记录按顺序各点一次头像",
          env.avatar_clicks == today_keys, (env.avatar_clicks, today_keys))
    check("旧记录头像一次没点",
          not any(k in env.avatar_clicks for k in
                  [e["key"] for e in env.entries if not e["is_today"]]),
          env.avatar_clicks)
    check("4 次点赞点击", len(env.like_clicks) == 4, env.like_clicks)
    check("每点一次赞后 ESC 一次回记录",
          env.escapes.count("other_liked") == 4, env.escapes)
    check("起点由主世界 ESC 打开菜单", env.escapes[0] == "main", env.escapes)
    check("收尾关掉记录弹窗回主世界", env.escapes[-1] == "records"
          and env.state == "main", (env.escapes, env.state))

    env = FlowEnv(today_count=2)
    first_today = [e for e in env.entries if e["is_today"]][0]["key"]
    env.already_keys.add(first_today)
    ok, msg, failures = _run_env(env)
    check("已赞的那条跳过：仍成功、不点它的赞",
          ok is True and not failures and len(env.like_clicks) == 1, (ok, msg, failures, env.like_clicks))
    check("摘要记新回赞 1、已赞跳过 1",
          "新回赞 1 条" in msg and "已赞跳过 1 条" in msg, msg)
    check("已赞那条仍然进主页后 ESC 一次回记录",
          len(env.avatar_clicks) == 2 and env.escapes.count("other_liked") == 2, env.escapes)

    env = FlowEnv(today_count=0)
    ok, msg, failures = _run_env(env)
    check("今日无记录 → 空态成功", ok is True and not failures, (ok, msg, failures))
    check("空态摘要", msg == "回赞完成：今日无可回赞记录", msg)
    check("空态不点任何头像/赞", not env.avatar_clicks and not env.like_clicks,
          (env.avatar_clicks, env.like_clicks))
    check("空态也关掉记录弹窗回主世界", env.state == "main", env.state)

    env = FlowEnv(today_count=1, records_over_self=True)
    ok, msg, failures = _run_env(env)
    check("记录弹窗盖在自己主页上时多次 ESC 也能回主世界",
          ok is True and env.state == "main", (ok, msg, failures, env.state))


def test_degraded_like_ocr():
    print("[5b] OCR 丢首字：结构识别 + 首字复核")
    # 12-17 第 2 轮现场：其实已赞，整窗只剩 赞167.6万|详情，旧实现报「没找到按钮」。
    env = FlowEnv(today_count=1, like_mode="degraded_liked")
    first = [e for e in env.entries if e["is_today"]][0]["key"]
    env.already_keys.add(first)
    ok, msg, failures = _run_env(env)
    check("已赞但丢首字：首字复核认出已赞 → 跳过不点",
          ok is True and not failures and not env.like_clicks,
          (ok, msg, failures, env.like_clicks))
    check("摘要记已赞跳过 1", "已赞跳过 1 条" in msg, msg)
    check("复核只用按钮左段",
          bool(env.prefix_calls) and all(r[2] <= 130 for r in env.prefix_calls),
          env.prefix_calls)

    # 12-17 第 1 轮现场：其实未赞，点了但验证帧同样只剩 赞...，旧实现写「未写成功」。
    env = FlowEnv(today_count=1, like_mode="degraded_todo")
    ok, msg, failures = _run_env(env)
    check("未赞但丢首字：首字复核认出点赞 → 点一次",
          ok is True and len(env.like_clicks) == 1,
          (ok, msg, failures, env.like_clicks))
    check("点完验证仍丢字，首字复核已赞 → 成功", "新回赞 1 条" in msg, msg)

    env = FlowEnv(today_count=1, like_mode="degraded_verify")
    ok, msg, failures = _run_env(env)
    check("点完才丢字：验证轮询首字复核为已赞，不误判失败",
          ok is True and len(env.like_clicks) == 1,
          (ok, msg, failures, env.like_clicks))

    env = FlowEnv(today_count=1, like_mode="degraded_unreadable")
    ok, msg, failures = _run_env(env)
    check("首字复核也读不出：一次都不点、如实失败取证",
          ok is False and not env.like_clicks and failures,
          (ok, msg, failures, env.like_clicks))
    check("失败文案点明 OCR 丢字与状态读不出",
          "丢字" in msg and "读不出" in msg, msg)


# ── 5c. 12-19 现场：前一条流程留下不挡 HUD 的残留层 ────────────────────────────

def test_leftover_layer():
    print("[5c] 残留层：第一下 ESC 只关掉浮层、第二下才开菜单（2026-12-19 事故）")
    env = FlowEnv(today_count=1)
    ok, msg, failures = _run_env(env)
    check("干净主世界仍只按一次 ESC 就开菜单（不多按）",
          ok is True and env.escapes == ["main", "other_liked", "records"],
          (ok, env.escapes))

    env = FlowEnv(today_count=1, leftover_layers=1)
    ok, msg, failures = _run_env(env)
    check("起点压在残留层上：仍能开出菜单、整条回赞成功",
          ok is True and not failures, (ok, msg, failures))
    check("第 1 下 ESC 关残留层、第 2 下开菜单",
          env.escapes[:2] == ["layer", "main"], env.escapes)
    check("残留层不影响后续回赞摘要", "新回赞 1 条" in msg, msg)

    env = FlowEnv(today_count=1, leftover_layers=2)
    ok, msg, failures = _run_env(env)
    check("两层残留也能逐层剥完再开菜单",
          ok is True and not failures and env.escapes[:3] == ["layer", "layer", "main"],
          (ok, msg, failures, env.escapes))


# ── 5d. 12-20 现场：主页左上标题被主题装饰压字 ────────────────────────────────

def test_title_occluded_20261220():
    print("[5d] 2026-12-20 主页标题被主题装饰压字（#941 实帧 13 文本框）")
    frame = other_profile_title_occluded_frame()
    check("对方主页·标题只剩「主页」+ 私聊/打赏 → 仍判对方主页",
          lb._is_other_profile_page(frame) is True)
    check("对方主页·不判成自己的主页", not lb._is_self_profile_page(frame))
    check("对方主页·不判成详情/点赞记录", not lb._is_profile_detail_page(frame)
          and not lb._is_like_record_page(frame))
    state, item = lb.like_button_state(frame)
    check("对方主页·点赞首字被压（赞1785）仍认出按钮（ambiguous）",
          state == "ambiguous" and item is not None and item["text"] == "赞1785",
          (state, item and item["text"]))
    own = self_profile_frame(False)
    own[0] = ocr("主页", 264, 75, w=112, h=42, conf=1.0)
    check("自己的主页·标题只剩「主页」+ 自页专属词 → 仍判自己的主页",
          lb._is_self_profile_page(own) is True)
    check("自己的主页·不判成对方主页", not lb._is_other_profile_page(own))
    menu = esc_menu_frame()
    check("ESC 菜单自带「主页」不判成任何个人主页",
          not lb._is_self_profile_page(menu) and not lb._is_other_profile_page(menu))
    check("只有「主页」+ 1 个他人词不判对方主页",
          not lb._is_other_profile_page([
              ocr("主页", 264, 75, w=112, h=42, conf=1.0),
              ocr("私聊", 1121, 93, w=64, h=34, conf=1.0),
          ]))
    weak_other = [
        ocr("主页", 264, 75, w=112, h=42, conf=1.0),
        ocr("私聊", 1121, 93, w=64, h=34, conf=1.0),
        ocr("名片", 1231, 93, w=62, h=34, conf=1.0),
        ocr("朋友圈", 1395, 93, w=80, h=36, conf=1.0),
    ]
    check("对方主页·他人词只认到 1 个也不会被凑成自己的主页",
          not lb._is_self_profile_page(weak_other))


def test_profile_bounce_20261222():
    print("[5e] 2026-12-22 12:32 #995：点「进入个人主页」后弹回主世界 → 重进列表重试一次")
    env = FlowEnv(today_count=4, bounce_once=1)
    ok, msg, failures = _run_env(env)
    check("弹回主世界一次：重进点赞记录后该条重试成功，其余照常回赞",
          ok is True and not failures and "今日 4 条" in msg,
          (ok, msg, failures))
    check("弹回主世界一次：只多点了 1 次该条头像（共 5 次）",
          len(env.avatar_clicks) == 5, env.avatar_clicks)
    check("弹回主世界一次：重进走 ESC → 菜单 → 主页 → …，没有乱按",
          env.escapes.count("main") >= 1, env.escapes)

    env = FlowEnv(today_count=1, bounce_once=2)
    ok, msg, failures = _run_env(env)
    check("连弹两次：只重试一次，仍不行就诚实失败并取证",
          ok is False and len(failures) == 1 and "对方个人主页" in msg
          and "重试" in msg, (ok, msg, failures))
    check("连弹两次：只多点了 1 次该条头像（共 2 次）",
          len(env.avatar_clicks) == 2, env.avatar_clicks)


def test_failures():
    print("[6] 诚实失败：每条都先取证、不假成功")
    cases = [
        ({"menu_stuck": True}, "系统菜单"),
        ({"no_home": True}, "没找到「主页」"),
        ({"self_profile_timeout": True}, "自己的个人主页"),
        ({"no_detail": True}, "没找到「详情」"),
        ({"detail_stuck": True}, "没展开"),
        ({"no_record": True}, "没找到「记录」"),
        ({"records_stuck": True}, "没打开点赞记录"),
        ({"no_popup": True}, "「进入个人主页」"),
        ({"profile_stuck": True}, "对方个人主页"),
        ({"missing_like_button": True}, "没找到「点赞/已赞」按钮"),
        ({"like_stuck": True}, "没等到「已赞」确认"),
        ({"return_stuck": True}, "没回到「点赞记录」"),
        ({"back_fail": True}, "仍不在主世界"),
    ]
    for fails, expected in cases:
        env = FlowEnv(today_count=1, fails=fails)
        ok, msg, failures = _run_env(env)
        check(f"失败({list(fails)[0]}) → 返回 False",
              ok is False, (ok, msg))
        check(f"失败({list(fails)[0]}) 详情点明原因",
              expected in msg, msg)
        check(f"失败({list(fails)[0]}) 已先取证",
              len(failures) >= 1, failures)

    env = FlowEnv(today_count=1, fails={"no_popup": True})
    ok, msg, failures = _run_env(env)
    check("弹窗不来：头像只重试 2 次", len(env.avatar_clicks) == 2, env.avatar_clicks)

    env = FlowEnv(today_count=1, fails={"like_stuck": True})
    ok, msg, failures = _run_env(env)
    check("点赞没确认：只点一次赞不重复点（防取消）", len(env.like_clicks) == 1, env.like_clicks)
    check("点赞没确认：不会假装 ESC 回记录", "other_liked" not in env.escapes, env.escapes)

    env = FlowEnv(today_count=1, fails={"return_stuck": True})
    ok, msg, failures = _run_env(env)
    check("ESC 一次没回记录：不补按 ESC 乱退",
          env.escapes == ["main", "other_liked"], env.escapes)

    env = FlowEnv(today_count=1, fails={"menu_stuck": True})
    ok, msg, failures = _run_env(env)
    check("ESC 没开出菜单：画面不变即停手（不按满 5 次）",
          env.escapes == ["main", "unknown"], env.escapes)
    check("ESC 没开出菜单的失败文案仍点明系统菜单", "系统菜单" in msg, msg)

    env = FlowEnv(today_count=1, click_allowed=False)
    ok, msg, failures = _run_env(env)
    check("点击被前台闸拦下 → 失败取证", ok is False and failures, (ok, msg, failures))

    env = FlowEnv(today_count=4)
    ok, msg, failures = _run_env(env, step={"action": "nshm_like_back", "max_likes": 2})
    check("超过当日条数上限 → 止损失败并取证",
          ok is False and "上限" in msg and failures, (ok, msg, failures))
    check("上限止损只处理 2 条", len(env.avatar_clicks) == 2, env.avatar_clicks)

    env = FlowEnv(today_count=4)
    ok, msg, failures = _run_env(env, stop_check=lambda: True)
    check("用户停止 → (False, 用户停止) 且不取证不点击",
          ok is False and msg == "用户停止" and not failures and not env.clicks,
          (ok, msg, failures, env.clicks))


# ── 7. 接线 ───────────────────────────────────────────────────────────────────

def test_wiring():
    print("[7] 接线")
    from game_auto.runtime import flow_config_schema as schema

    check("BUILTIN_ACTIONS 含 nshm_like_back", "nshm_like_back" in schema.BUILTIN_ACTIONS)
    runtime_dir = PROJECT_ROOT / "src" / "game_auto" / "runtime"
    runner_src = (runtime_dir / "foreground_flow_runner.py").read_text(encoding="utf-8")
    check("_STEP_ACTION_SPECS 有 nshm_like_back 且指向 run_like_back",
          '"nshm_like_back"' in runner_src and "run_like_back" in runner_src)

    ctl_src = (runtime_dir / "automation_controller.py").read_text(encoding="utf-8")
    check("钩子调用 nshm_like_back.load_like_back_step", "nshm_like_back.load_like_back_step" in ctl_src)
    check("钩子调用 run_like_back", "nshm_like_back.run_like_back" in ctl_src)
    branch_start = ctl_src.find('post_launch_ingame_flow") == "nshm"')
    branch = ctl_src[branch_start: branch_start + 16000] if branch_start >= 0 else ""
    check("回赞排在战令之后",
          branch.find("claim_battle_pass(") >= 0
          and branch.find("run_like_back(") > branch.find("claim_battle_pass("),
          (branch.find("claim_battle_pass("), branch.find("run_like_back(")))
    check("钩子分支内不调 run_flow", "run_flow(" not in branch)

    import suite_page_judgement_policy as policy
    for fn in ("_is_esc_menu_page", "_is_self_profile_page", "_is_profile_detail_page",
               "_is_like_record_page", "_is_other_profile_page"):
        check(f"页面断言 {fn} 已登记",
              ("nshm_like_back.py", fn) in policy.REGISTRY, fn)


# ── 8. 真机帧回放（显式开关）──────────────────────────────────────────────────

def test_real_frames():
    print("[8] 真机帧回放（GAMEAUTO_NSHM_REAL_FRAMES=1）")
    if os.environ.get("GAMEAUTO_NSHM_REAL_FRAMES") != "1":
        print("  SKIP 未设置 GAMEAUTO_NSHM_REAL_FRAMES=1")
        return
    ref_dir = PROJECT_ROOT / "data" / "artifacts"
    cases = {
        "ref_nshm_main_world_20261215.png": "main",
        "ref_nshm_esc_menu_20261215.png": "menu",
        "ref_nshm_self_profile_20261215.png": "self",
        "ref_nshm_self_profile_detail_20261215.png": "detail",
        "ref_nshm_like_records_20261215.png": "records",
        "ref_nshm_like_records_popup_20261215.png": "records",
        "ref_nshm_like_records_main_20261215.png": "records",
        "ref_nshm_other_profile_20261215.png": "other",
        "ref_nshm_other_profile_liked_20261215.png": "other",
    }
    missing = [n for n in cases if not (ref_dir / n).is_file()]
    if missing:
        print(f"  SKIP 参考帧缺失: {missing}")
        return
    import numpy as np
    from PIL import Image

    from game_auto.runtime import ocr_click_tester as oct

    engine = oct._get_onnxocr_engine(LOG)
    if engine is None:
        print("  SKIP onnxocr v6 引擎不可用")
        return

    def frame_items(name):
        image = Image.open(ref_dir / name).convert("RGB")
        result, _ = engine(np.asarray(image))
        items = []
        for box_poly, text, conf in result:
            xs = [p[0] for p in box_poly]
            ys = [p[1] for p in box_poly]
            items.append({
                "text": text, "confidence": float(conf),
                "box": (min(xs), min(ys), max(xs), max(ys)),
                "center": ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2),
            })
        return items

    preds = {
        "menu": lb._is_esc_menu_page,
        "self": lb._is_self_profile_page,
        "detail": lb._is_profile_detail_page,
        "records": lb._is_like_record_page,
        "other": lb._is_other_profile_page,
    }
    expect = {
        "ref_nshm_main_world_20261215.png": set(),
        "ref_nshm_esc_menu_20261215.png": {"menu"},
        "ref_nshm_self_profile_20261215.png": {"self"},
        "ref_nshm_self_profile_detail_20261215.png": {"self", "detail"},
        "ref_nshm_like_records_20261215.png": {"records"},
        "ref_nshm_like_records_popup_20261215.png": {"records"},
        "ref_nshm_like_records_main_20261215.png": {"records"},
        "ref_nshm_other_profile_20261215.png": {"other"},
        "ref_nshm_other_profile_liked_20261215.png": {"other"},
    }
    for name, want in expect.items():
        items = frame_items(name)
        hits = {k for k, fn in preds.items() if fn(items)}
        check(f"{name} 判据命中 = {sorted(want)}", hits == want, sorted(hits))
        if name == "ref_nshm_other_profile_20261215.png":
            check("真机帧·对方主页未赞→todo", lb.like_button_state(items)[0] == "todo",
                  lb.like_button_state(items)[0])
        if name == "ref_nshm_other_profile_liked_20261215.png":
            check("真机帧·对方主页已赞→liked", lb.like_button_state(items)[0] == "liked",
                  lb.like_button_state(items)[0])
        if name == "ref_nshm_like_records_main_20261215.png":
            entries = lb.parse_like_records(items, (0, 0, 1919, 1079), today="2026/12/15")
            check("真机帧·点赞记录解析出 8 条、当天 4 条",
                  len(entries) == 8 and sum(1 for e in entries if e["is_today"]) == 4,
                  [(e["date_text"], e["is_today"]) for e in entries])
            point = entries[0]["avatar_point"]
            check("真机帧·第一条头像点落在头像上", abs(point[0] - 318) <= 10
                  and abs(point[1] - 303) <= 10, point)

    ref = ref_dir / "ref_nshm_self_profile_20261215.png"
    items = frame_items(ref.name)
    merged = lb._find_label_item(items, lb.DETAIL_TEXTS)
    pt = lb.label_point(merged, "详情") if merged else (0, 0)
    check("真机帧·折叠态 2879详情 点靠右（详情按钮）", 1760 <= pt[0] <= 1860,
          (merged and merged["text"], pt))


def main():
    test_page_predicates()
    test_label_and_like_state()
    test_recognize_wrapper()
    test_parse_like_records()
    test_load_like_back_step()
    test_main_flow()
    test_leftover_layer()
    test_title_occluded_20261220()
    test_profile_bounce_20261222()
    test_degraded_like_ocr()
    test_failures()
    test_wiring()
    test_real_frames()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)} 项:")
        for item in FAILURES:
            print("  -", item)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
