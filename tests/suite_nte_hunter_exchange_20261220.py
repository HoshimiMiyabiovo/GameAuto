# -*- coding: utf-8 -*-
"""回归：异环「商城 → 猎人交易所」随版本全换（2026-12-20）。

背景（12-20 用户定案 + 8 张实机截图，参考图 data/artifacts/ref_nte_hunter_*_20261220.png）：
猎人交易所随版本刷新货架，把环石（3 档 库存 100/160/240）、三重钥匙（3 档 8/14/18）、
所有「…材料自选箱」逐卡买空；买空的卡片从货架消失。与 NTE_MONTHLY（集市兑换 →
迷迭兑换，自然月）互不影响，门控走 version_cycle:NTE_VERSION_SHOP。

本套件锁：
  [1] 实帧 OCR 快照矩阵：货架页 / 购买弹窗 / 二次确认 / 获得物品 / 商城首页 /
      集市兑换 互斥（快照取自真实帧，已剔除账号 UID 与截图工具通知）
  [2] 清单匹配：exact 不误伤同前缀（环石 ≠ 环石加工）、suffix 命中所有材料自选箱
  [3] 货架扫描（实帧）：目标卡按行列排序、非目标零误伤、卡片名识别率统计
  [4] 购买弹窗解析（实帧）：数量 1 / 100 两态、合计价、按钮坐标（跳过标题「购买」）
  [5] 二次确认解析（实帧）：「购买 N 个【商品名】」、花费、确认 / 取消坐标
  [6] 余额读取（实帧）：只认右上角长数字；获得物品帧读不到 → None
  [7] 商品名一致性：长名折行允许前缀、短前缀不许乱认
  [8] 滚动条滑块（合成像素）：顶部 / 底部 / 只有箭头灰 / 短亮段 四态
  [9] 全流程状态机（打桩）：正路径买空 + 翻页一次；余额不足跳过；弹窗商品不符 /
      数量拉不满 / 二次确认不符 → 取消不买；走完流程但没成交证据 → 失败；滚不动
      且没到底 → 失败、滚不动但到底 → 成功；一张没买且识别率低 → 失败；停止；
      空清单；页面未确认；成交上限
  [9b] 落定竞态与现场恢复（12-20 两次实跑事故回放）：「获得物品」浮层晚到照样买成
      （旧两段式会判 PAGE_LOST 弃单）/ 浮层第一次关不掉走现场恢复 / 页面被切走
      重进商城接着买 / 恢复耗尽如实失败且保留已买进度 / 失败时不 ESC 归位保留
      取证现场（成功才归位）/ 滚不动先重进商城再认失败
  [10] 接线：动作白名单 / 执行规格（含 keyword-only 契约）/ 版本周期注册表 / runner /
       meta 键 / 日历映射 / GUI 周期开关列表
  [11] runner 端到端（临时库）：版本变化→跑→写标记；同版本→跳过；失败 / 未开服不写
实图 + 真实 OCR 引擎的矩阵在 suite_nte_hunter_live_frames_20261220.py（CUDA 引擎
冷启动本机 ~100s，且参考图 data/artifacts/ref_nte_hunter_*_20261220.png 不入库，
所以单独成套件、不进 CI / 快档）；本套件 [1] 的快照就是从那 8 张图离线跑出来的。

跑法：.venv\\Scripts\\python.exe -m pytest tests\\suite_nte_hunter_exchange_20261220.py -q
"""

import contextlib
import inspect
import io
import itertools
import logging
import sys
import tempfile
import unittest.mock as mock
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp  # noqa: E402

_install_sandbox_temp()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import game_auto.runtime.background_template_runner as btr  # noqa: E402
import game_auto.runtime.flow_config_schema as schema  # noqa: E402
import game_auto.runtime.nte_hunter_exchange as hx  # noqa: E402
import game_auto.runtime.task_batch_runner as tbr  # noqa: E402

ART = PROJECT_ROOT / "data" / "artifacts"
FAILURES = []
LOG = logging.getLogger("nte_hunter_test")
LOG.addHandler(logging.NullHandler())

# 实帧是 1919x1079 的窗口截图，窗口左上角按 (0,0) 处理：截图内坐标 = 窗口局部坐标
RECT = (0, 0, 1919, 1079)
PATTERNS = hx._compile_items([
    {"name": "环石"},
    {"name": "三重钥匙"},
    {"name": "材料自选箱", "match": "suffix"},
])
ITEMS = [
    {"name": "环石"},
    {"name": "三重钥匙"},
    {"name": "材料自选箱", "match": "suffix"},
]


def check(label, cond, detail=""):
    if cond:
        print(f"  PASS {label}")
    else:
        print(f"  FAIL {label} — {detail}")
        FAILURES.append(label)


def _res(frame):
    """快照行 (text, conf, cx, cy) → ocr_window_content 的返回结构。"""
    return [{"text": t, "confidence": c, "center": (x, y)} for t, c, x, y in frame]


# ── 实帧 OCR 快照 ────────────────────────────────────────────────────────
# onnxocr v6 对 12-20 八张实机截图的原始识别结果（项目引擎离线跑出来的，坐标是
# 1919x1079 窗口截图内的中心点）。已剔除账号 UID 行与截图工具的系统通知。

# SHOP_HOME
SHOP_HOME = [
    ("商城", 1.0, 148, 58), ("X", 0.983, 1832, 62), ("启程特惠", 1.0, 509, 171), ("当季新品", 1.0, 844, 171),
    ("异晶凭证", 1.0, 1181, 171), ("热销推荐", 1.0, 173, 217), ("双频掷骰礼盒", 0.999, 600, 292), ("特选弧盘礼盒", 1.0, 1605, 292),
    ("礼包中心", 1.0, 173, 315), ("+327%", 1.0, 497, 345), ("新人推荐", 1.0, 705, 344), ("+1600%", 1.0, 1500, 345),
    ("dt", 0.669, 1627, 343), ("新人推荐", 1.0, 1704, 343), ("弧盘商店", 1.0, 174, 413), ("时装商店", 1.0, 175, 512),
    ("IESI", 0.805, 1121, 510), ("2", 0.548, 519, 559), ("X", 0.911, 735, 552), ("集市兑换", 0.998, 175, 610),
    ("80", 0.658, 907, 662), ("已购入", 1.0, 1482, 674), ("sis", 0.662, 89, 705), ("猎人交易所", 1.0, 186, 707),
    ("淬取异晶", 0.999, 174, 805), ("￥6", 0.938, 451, 863), ("购买", 1.0, 657, 864), ("￥18", 0.989, 1278, 860),
    ("购买", 1.0, 1482, 865), ("9", 0.963, 92, 895), ("玩法商店", 1.0, 173, 903), ("请适度娱乐，理性消费", 1.0, 1784, 1029),
]
# SHELF_TOP
SHELF_TOP = [
    ("商城", 1.0, 148, 58), ("13,437,306", 1.0, 1686, 59), ("X", 0.972, 1831, 62), ("TYCOON LEVEL", 0.974, 816, 199),
    ("热销推荐", 1.0, 175, 218), ("NEVERNESS TO EVERNESS", 0.976, 716, 269), ("TYCOON LEVEL", 0.989, 1672, 269),
    ("38天19小时", 1.0, 502, 272), ("RATON", 0.867, 891, 270), ("礼包中心", 1.0, 173, 315), ("弧盘商店", 1.0, 174, 413),
    ("时装商店", 1.0, 174, 511), ("库存:100/100", 0.993, 489, 541), ("库存:160/160", 0.996, 795, 541),
    ("库存:240/240", 0.993, 1099, 541), ("库存:：8/8", 0.826, 1404, 541), ("库存:14/14", 0.996, 1710, 541),
    ("环石", 1.0, 489, 573), ("环石", 1.0, 795, 574), ("环石", 1.0, 1098, 574), ("三重钥匙", 0.999, 1405, 571),
    ("三重钥匙", 1.0, 1709, 570), ("集市兑换", 0.998, 175, 610), ("150", 1.0, 515, 619), ("300", 1.0, 820, 621),
    ("500", 1.0, 1125, 620), ("24,000", 1.0, 1430, 622), ("48,000", 1.0, 1736, 621), ("猎人交易所", 1.0, 187, 707),
    ("淬取异晶", 0.999, 172, 805), ("C", 0.917, 91, 892), ("库存:18/18", 0.997, 490, 896), ("库存:5/5", 0.982, 794, 897),
    ("库存:28/28", 0.988, 1097, 896), ("库存:50/50", 0.986, 1403, 896), ("库存:50/50", 0.992, 1709, 896),
    ("玩法商店", 1.0, 173, 903), ("三重钥匙", 1.0, 491, 928), ("永恒的螺音", 1.0, 793, 928), ("异象追猎材料自选箱", 0.999, 1099, 928),
    ("特级猎人攻略", 1.0, 1403, 927), ("混沌染剂", 1.0, 1709, 928), ("C", 0.532, 1890, 931), ("请适度娱乐，理性消费", 1.0, 1784, 1026),
]
# DIALOG_QTY1
DIALOG_QTY1 = [
    ("13,437,306", 1.0, 1685, 59), ("购买", 1.0, 959, 283), ("X", 0.74, 1879, 281), ("库存:100/100", 1.0, 806, 370),
    ("已拥有", 0.999, 1505, 372), ("22,001", 1.0, 1608, 372), ("环石", 1.0, 438, 392), ("蕴含特殊能量的稀有货币。", 0.999, 835, 434),
    ("异晶加工后的稀有货币，蕴含着特殊能量。", 1.0, 919, 466), ("「流光溢彩的异象晶体，散落的光芒会再一次点亮旅途。」", 0.988, 1009, 498),
    ("ing,Y", 0.991, 454, 629), ("购买数量", 1.0, 807, 688), ("1", 0.979, 941, 689), ("N.T.E", 1.0, 443, 706),
    ("取消", 1.0, 656, 797), ("150", 1.0, 1015, 794), ("购买", 1.0, 1266, 797),
]
# DIALOG_QTY_MAX
DIALOG_QTY_MAX = [
    ("13,437,306", 1.0, 1685, 59), ("购买", 1.0, 959, 283), ("X", 0.733, 1881, 282), ("库存:100/100", 0.998, 804, 368),
    ("已拥有", 1.0, 1507, 372), ("22,001", 1.0, 1608, 372), ("环石", 1.0, 438, 392), ("蕴含特殊能量的稀有货币。", 0.999, 835, 434),
    ("异晶加工后的稀有货币，蕴含着特殊能量。", 1.0, 919, 466), ("「流光溢彩的异象晶体，散落的光芒会再一次点亮旅途。」", 0.988, 1009, 498),
    ("ing,Y", 0.991, 454, 629), ("购买数量", 1.0, 807, 689), ("N.T.E", 1.0, 443, 706), ("100", 1.0, 939, 692),
    ("取消", 1.0, 656, 797), ("15000", 1.0, 1015, 793), ("购买", 1.0, 1266, 797),
]
# HINT
HINT = [
    ("提示", 1.0, 959, 371), ("是否花费15,000方斯购买100个【环石】？", 1.0, 952, 540), ("取消", 1.0, 757, 710), ("确认", 1.0, 1157, 710),
]
# REWARD
REWARD = [
    ("37", 0.887, 475, 201), ("TYCOON LEVEI", 0.84, 813, 198), ("获得物品", 1.0, 958, 470), ("100", 1.0, 990, 626),
    ("点击空白区域关闭", 1.0, 958, 956),
]
# SHELF_AFTER
SHELF_AFTER = [
    ("商城", 1.0, 148, 58), ("13,422,306", 1.0, 1686, 59), ("X", 0.972, 1831, 62), ("37", 1.0, 472, 196),
    ("TYCOON LEVEL", 0.982, 818, 198), ("热销推荐", 1.0, 175, 218), ("NEVERNESS TO EVERNESS", 0.976, 716, 269),
    ("TYCOON LEVEL", 0.989, 1672, 269), ("38天19小时", 1.0, 502, 272), ("RATON", 0.867, 891, 270),
    ("礼包中心", 1.0, 173, 315), ("弧盘商店", 1.0, 174, 413), ("时装商店", 1.0, 175, 512), ("库存:8/8", 0.89, 1097, 539),
    ("库存:160/160", 0.993, 489, 541), ("库存:240/240", 0.992, 794, 541), ("库存:14/14", 0.992, 1404, 541),
    ("库存:18/18", 0.994, 1709, 541), ("环石", 1.0, 489, 573), ("环石", 1.0, 794, 574), ("三重钥匙", 1.0, 1100, 571),
    ("三重钥匙", 0.999, 1405, 571), ("三重钥匙", 1.0, 1710, 571), ("集市兑换", 0.996, 173, 607), ("300", 1.0, 515, 621),
    ("500", 1.0, 820, 621), ("24,000", 1.0, 1128, 622), ("48,000", 1.0, 1431, 621), ("80,000", 1.0, 1735, 621),
    ("猎人交易所", 1.0, 187, 707), ("淬取异晶", 0.999, 172, 805), ("C", 0.917, 91, 892), ("库存:5/5", 0.981, 490, 897),
    ("库存:28/28", 0.986, 793, 896), ("库存:50/50", 0.991, 1097, 896), ("库存:50/50", 0.986, 1403, 896),
    ("库存:50/50", 0.992, 1709, 896), ("玩法商店", 1.0, 175, 903), ("永恒的螺音", 1.0, 489, 927), ("异象追猎材料自选箱", 0.999, 794, 928),
    ("特级猎人攻略", 1.0, 1098, 927), ("混沌染剂", 0.999, 1404, 927), ("超屑井主", 0.999, 1710, 927),
    ("请适度娱乐，理性消费", 1.0, 1783, 1028),
]
# SHELF_BOTTOM
SHELF_BOTTOM = [
    ("商城", 1.0, 148, 58), ("13,057,306", 1.0, 1685, 59), ("X", 0.983, 1832, 62), ("37", 1.0, 477, 202),
    ("TYCOON LEVEL", 0.977, 817, 198), ("热销推荐", 1.0, 175, 218), ("NEVERNESS TO EVERNESS", 0.979, 716, 269),
    ("TYCOON LEVEL", 0.994, 1672, 267), ("38天19小时", 1.0, 502, 272), ("RATON", 0.867, 891, 270),
    ("礼包中心", 1.0, 173, 315), ("弧盘商店", 1.0, 174, 413), ("库存:1005000/1005000", 0.999, 487, 461),
    ("库存:100/100", 0.994, 795, 462), ("库存:100/100", 0.996, 1099, 461), ("库存:90/90", 0.969, 1404, 461),
    ("库存:50/50", 0.993, 1709, 462), ("甲硬币x1000", 1.0, 488, 494), ("资深猎人攻略", 1.0, 792, 493), ("无彩染剂", 1.0, 1097, 495),
    ("井屑达人", 0.998, 1402, 494), ("初级角色异能材料自选箱", 0.992, 1709, 494), ("时装商店", 1.0, 175, 512), ("300", 1.0, 515, 542),
    ("750", 1.0, 819, 541), ("750", 1.0, 1124, 541), ("750", 1.0, 1424, 541), ("1,500", 0.993, 1741, 540),
    ("集市兑换", 0.996, 173, 607), ("猎人交易所", 1.0, 187, 707), ("TSSO", 0.636, 1394, 771), ("淬取异晶", 0.999, 172, 805),
    ("库存:50/50", 0.98, 489, 817), ("库存:200/200", 0.995, 795, 817), ("库存:200/200", 0.99, 1098, 817),
    ("库存:150/150", 0.998, 1403, 817), ("库存:490/490", 0.973, 1709, 817), ("初级弧盘突破材料自选箱", 1.0, 488, 849),
    ("新锐猎人攻略", 1.0, 794, 848), ("淡色染剂", 1.0, 1097, 848), ("井小屑", 0.999, 1403, 849), ("初级异象材料自选箱", 0.999, 1707, 849),
    ("1,500", 1.0, 514, 898), ("150", 1.0, 819, 898), ("150", 1.0, 1122, 897), ("150", 1.0, 1428, 897),
    ("500", 1.0, 1734, 896), ("玩法商店", 1.0, 175, 903), ("请适度娱乐，理性消费", 1.0, 1784, 1029),
]

# 12-04 迷迭兑换采购后取证图的 OCR 清单（data/artifacts/monthly_shop/
# 20261204_211254_迷迭兑换_采购后_ocr.jpg，坐标为近似值）：同样有「三重钥匙」和
# 「库存」行，但没有「TYCOON LEVEL」页头——绝不能被认成猎人交易所货架。
JIMI_EXCHANGE = [
    ("失绪兑换", 0.99, 460, 172), ("迷迭兑换", 0.99, 846, 172), ("环石加工", 1.0, 1200, 172),
    ("热销推荐", 1.0, 133, 218), ("本月库存: 5/5", 0.97, 480, 443), ("质感骰子", 1.0, 480, 473),
    ("本月库存: 20/20", 0.98, 780, 440), ("三重钥匙", 1.0, 792, 473),
    ("资深猎人攻略x2", 1.0, 790, 728), ("无彩染剂x2", 1.0, 1090, 730), ("并肩达人x2", 1.0, 1392, 730),
    ("茫昧絮语x3", 1.0, 1690, 730), ("请适度娱乐，理性消费", 1.0, 1782, 1029),
]

MATRIX = [
    ("SHOP_HOME 商城首页", SHOP_HOME, ""),
    ("SHELF_TOP 货架(顶部)", SHELF_TOP, "hunter"),
    ("DIALOG_QTY1 购买弹窗(数量1)", DIALOG_QTY1, "buy_dialog"),
    ("DIALOG_QTY_MAX 购买弹窗(拉满)", DIALOG_QTY_MAX, "buy_dialog"),
    ("HINT 二次确认", HINT, "hint"),
    ("REWARD 获得物品", REWARD, "reward"),
    ("SHELF_AFTER 货架(买后)", SHELF_AFTER, "hunter"),
    ("SHELF_BOTTOM 货架(底部)", SHELF_BOTTOM, "hunter"),
    ("集市兑换(12-04 迷迭兑换)", JIMI_EXCHANGE, ""),
]


def test_matrix():
    print("[1] 实帧 OCR 快照矩阵：页面判定互斥")
    with mock.patch.object(hx, "_rect_of", return_value=RECT):
        for name, frame, want in MATRIX:
            got = hx._classify_frame(_res(frame), RECT)
            check(f"{name} → {want or '空'}", got == want, got)
            flags = (
                hx._is_hunter_page(LOG, 1, _res(frame)),
                hx._is_buy_dialog_page(LOG, 1, _res(frame)),
                hx._is_confirm_hint_page(LOG, 1, _res(frame)),
            )
            check(f"{name} 三个判页函数只认自己那层",
                  flags == (want == "hunter", want == "buy_dialog", want == "hint"), flags)
        # 单证据不判页：只有页头 / 只有库存行 / 被浮层模糊的页头（TYCOON LEVEI）
        only_header = [("TYCOON LEVEL", 0.98, 818, 198)]
        only_stock = [("库存:100/100", 1.0, 489, 541), ("环石", 1.0, 489, 573)]
        blurred = [("TYCOON LEVEI", 0.84, 813, 198), ("库存:100/100", 1.0, 806, 370)]
        check("只有页头不判货架", hx._classify_frame(_res(only_header), RECT) == "")
        check("只有库存行不判货架", hx._classify_frame(_res(only_stock), RECT) == "")
        check("被浮层模糊的页头（TYCOON LEVEI）不认", hx._classify_frame(_res(blurred), RECT) == "")
        # 购买弹窗自己也带「库存」行：先被弹窗判据抢走，不会落到货架
        dialog = [("购买数量", 1.0, 807, 688), ("取消", 1.0, 656, 797), ("购买", 1.0, 1266, 797),
                  ("库存:100/100", 1.0, 806, 370), ("TYCOON LEVEL", 0.98, 818, 198)]
        check("购买弹窗不会被认成货架", hx._classify_frame(_res(dialog), RECT) == "buy_dialog")
        # results=None 时自己 OCR；窗口取不到一律 False
        with mock.patch.object(hx, "_ocr", return_value=_res(SHELF_TOP)):
            check("不传 results 时自己 OCR 判页", hx._is_hunter_page(LOG, 1) is True)
        with mock.patch.object(hx, "_rect_of", return_value=None):
            check("窗口取不到 → 三个判页都 False",
                  not any((hx._is_hunter_page(LOG, 1), hx._is_buy_dialog_page(LOG, 1),
                           hx._is_confirm_hint_page(LOG, 1))))


def test_patterns():
    print("[2] 清单匹配与库存解析")
    norm = hx.normalize_ocr_text
    check("库存:100/100", hx._STOCK_RE.search(norm("库存:100/100")).groups() == ("100", "100"))
    check("库存:：8/8（实帧双冒号）", hx._STOCK_RE.search(norm("库存:：8/8")).groups() == ("8", "8"))
    check("库存: 5/5（带空格）", hx._STOCK_RE.search(norm("库存: 5/5")).groups() == ("5", "5"))
    check("本月库存: 5/5 同样命中（页面靠页头区分，不靠它）",
          hx._STOCK_RE.search(norm("本月库存: 5/5")).groups() == ("5", "5"))
    check("库存:1005000/1005000（甲硬币 OCR 粘连）也能解析",
          hx._STOCK_RE.search(norm("库存:100 5000/100 5000")).groups() == ("1005000", "1005000"))
    check("不是库存行", hx._STOCK_RE.search(norm("环石")) is None)
    check("exact 命中 环石", hx._match_item("环石", PATTERNS) == "环石")
    check("exact 不误伤同前缀「环石加工」", hx._match_item("环石加工", PATTERNS) is None)
    check("suffix 命中 异象追猎材料自选箱", hx._match_item("异象追猎材料自选箱", PATTERNS) == "材料自选箱")
    check("suffix 命中 初级异象材料自选箱", hx._match_item("初级异象材料自选箱", PATTERNS) == "材料自选箱")
    check("suffix 不命中 混沌染剂", hx._match_item("混沌染剂", PATTERNS) is None)
    check("suffix 不命中二次确认文案（以「】？」结尾）",
          hx._match_item("是否花费500瓦斯购买10个【初级异象材料自选箱】？", PATTERNS) is None)
    compiled = hx._compile_items([
        {"name": " 环 石 "}, {"name": "材料自选箱", "match": "SUFFIX"}, {"name": ""},
        "junk", {"name": "螺音", "match": "typo"},
    ])
    check("编译：去空白 / 模式大小写不敏感 / 空名与非字典跳过 / 未知模式退 exact",
          compiled == [("环石", "exact"), ("材料自选箱", "suffix"), ("螺音", "exact")], compiled)


def test_scan_real():
    print("[3] 货架扫描（实帧）")
    scan = hx._scan_cards(_res(SHELF_TOP), RECT, PATTERNS)
    got = [(c["name"], c["stock_left"], c["stock_total"]) for c in scan["cards"]]
    check("顶部货架：7 张目标卡，行优先（环石×3、三重钥匙×2 / 三重钥匙、异象追猎材料自选箱）",
          got == [("环石", 100, 100), ("环石", 160, 160), ("环石", 240, 240), ("三重钥匙", 8, 8),
                  ("三重钥匙", 14, 14), ("三重钥匙", 18, 18), ("异象追猎材料自选箱", 28, 28)], got)
    check("卡片名识别率 10/10（价格行没被当成商品名）",
          (scan["cards_total"], scan["cards_named"]) == (10, 10), (scan["cards_total"], scan["cards_named"]))
    check("第一张卡的点击点是「环石」商品名中心", (scan["cards"][0]["x"], scan["cards"][0]["y"]) == (489, 573))
    after = hx._scan_cards(_res(SHELF_AFTER), RECT, PATTERNS)["cards"]
    check("买后货架：库存 100 的环石已消失，剩 6 张目标",
          [(c["name"], c["stock_left"]) for c in after] == [
              ("环石", 160), ("环石", 240), ("三重钥匙", 8), ("三重钥匙", 14), ("三重钥匙", 18),
              ("异象追猎材料自选箱", 28)])
    bottom = hx._scan_cards(_res(SHELF_BOTTOM), RECT, PATTERNS)
    check("底部货架：3 张材料自选箱，甲硬币 / 染剂 / 攻略不命中",
          [(c["name"], c["stock_left"]) for c in bottom["cards"]] == [
              ("初级角色异能材料自选箱", 50), ("初级弧盘突破材料自选箱", 50), ("初级异象材料自选箱", 490)],
          [(c["name"], c["stock_left"]) for c in bottom["cards"]])
    check("底部货架识别率 10/10", (bottom["cards_total"], bottom["cards_named"]) == (10, 10))
    # 识别率自检：把商品名行全部拿掉 → 卡片数不变、读出名字的 0 张
    blind = [row for row in SHELF_TOP if row[0] not in ("环石", "三重钥匙", "永恒的螺音", "异象追猎材料自选箱",
                                                      "特级猎人攻略", "混沌染剂")]
    blind_scan = hx._scan_cards(_res(blind), RECT, PATTERNS)
    check("读不出商品名时：目标 0 张、识别率 0/10（调用方据此拒绝判「已买完」）",
          (len(blind_scan["cards"]), blind_scan["cards_total"], blind_scan["cards_named"]) == (0, 10, 0),
          (len(blind_scan["cards"]), blind_scan["cards_total"], blind_scan["cards_named"]))


def test_dialog_real():
    print("[4] 购买弹窗解析（实帧）")
    d1 = hx._parse_buy_dialog(_res(DIALOG_QTY1), RECT)
    check("数量=1：商品名 / 库存 / 数量 / 单价",
          (d1["name"], d1["stock_left"], d1["stock_total"], d1["qty"], d1["price"]) == ("环石", 100, 100, 1, 150), d1)
    check("数量=1：标签 / 取消 / 购买按钮坐标（购买取标签下方那条，不是标题）",
          (d1["label"], d1["cancel"], d1["buy"]) == ((807, 688), (656, 797), (1266, 797)),
          (d1["label"], d1["cancel"], d1["buy"]))
    d2 = hx._parse_buy_dialog(_res(DIALOG_QTY_MAX), RECT)
    check("拉满后：数量 100、合计 15000",
          (d2["qty"], d2["price"], d2["name"], d2["stock_left"]) == (100, 15000, "环石", 100),
          (d2["qty"], d2["price"]))
    check("不是购买弹窗的帧 → None", hx._parse_buy_dialog(_res(SHELF_TOP), RECT) is None)
    # 「库存」行没读到：商品名改按标签上方固定距离找，仍读得出；库存给 None
    no_stock = [row for row in DIALOG_QTY1 if not row[0].startswith("库存")]
    d3 = hx._parse_buy_dialog(_res(no_stock), RECT)
    check("弹窗「库存」行漏读：商品名仍读得出、库存为 None（调用方退回卡片库存）",
          (d3["name"], d3["stock_left"], d3["qty"]) == ("环石", None, 1), (d3["name"], d3["stock_left"]))
    # 商品名折行（长名）：两段按阅读顺序拼起来
    wrapped = [(t, c, x, y) for t, c, x, y in DIALOG_QTY1 if t != "环石"] + [
        ("初级弧盘突破材料自", 1.0, 438, 380), ("选箱", 1.0, 230, 424)]
    check("长名折行：两段拼成完整商品名",
          hx._parse_buy_dialog(_res(wrapped), RECT)["name"] == "初级弧盘突破材料自选箱",
          hx._parse_buy_dialog(_res(wrapped), RECT)["name"])


def test_hint_real():
    print("[5] 二次确认解析（实帧）")
    hint = hx._parse_hint(_res(HINT), RECT)
    check("数量 / 商品名 / 花费", (hint["qty"], hint["name"], hint["cost"]) == (100, "环石", 15000), hint)
    check("确认 / 取消坐标", (hint["confirm"], hint["cancel"]) == ((1157, 710), (757, 710)))
    check("OCR 把「瓦斯」认成「方斯」不影响解析（货币名不做判据）", "方斯" in hint["raw"])
    check("不是二次确认的帧 → None", hx._parse_hint(_res(DIALOG_QTY1), RECT) is None)
    long_hint = [("提示", 1.0, 959, 371), ("是否花费735,000瓦斯购买490个【初级异象材料自", 1.0, 952, 520),
                 ("选箱】？", 1.0, 300, 566), ("取消", 1.0, 757, 710), ("确认", 1.0, 1157, 710)]
    got = hx._parse_hint(_res(long_hint), RECT)
    check("长名折行的二次确认文案：拼起来后仍解析得出",
          (got["qty"], got["name"]) == (490, "初级异象材料自选箱"), (got["qty"], got["name"]))


def test_currency_real():
    print("[6] 余额读取（实帧）")
    check("顶部货架 13,437,306", hx._read_currency(_res(SHELF_TOP), RECT) == 13437306)
    check("买后 13,422,306（正好少了 15,000）", hx._read_currency(_res(SHELF_AFTER), RECT) == 13422306)
    check("购买弹窗帧同样读得到", hx._read_currency(_res(DIALOG_QTY_MAX), RECT) == 13437306)
    check("二次确认帧余额被遮罩压暗、OCR 读不到 → None（成交复核只靠买后货架帧）",
          hx._read_currency(_res(HINT), RECT) is None)
    check("获得物品帧（背景模糊）读不到 → None", hx._read_currency(_res(REWARD), RECT) is None)
    check("商城首页没有余额 → None", hx._read_currency(_res(SHOP_HOME), RECT) is None)
    check("右上角的「37」大亨等级不会被当成余额", hx._read_currency(_res([("37", 1.0, 472, 196)]), RECT) is None)


def test_name_consistent():
    print("[7] 商品名一致性")
    check("完全一致", hx._name_consistent("环石", "环石"))
    check("弹窗折行只读到前半段（≥4 字）→ 一致", hx._name_consistent("初级弧盘突破材料自", "初级弧盘突破材料自选箱"))
    check("折行只剩 3 个字 → 不一致（证据太少）", not hx._name_consistent("初级异", "初级异象材料自选箱"))
    check("2 字前缀不许乱认（环石 ≠ 环石加工）", not hx._name_consistent("环石加工", "环石"))
    check("读到的比预期更长也不一致（预期「三重钥匙」读到「三重钥匙扣」= 别的商品，折行不会变长）",
          not hx._name_consistent("三重钥匙扣", "三重钥匙"))
    check("完全不同的名字", not hx._name_consistent("捏造骰子", "质感骰子"))
    check("弹窗没读到名字 → 不一致", not hx._name_consistent("", "环石"))


def test_scrollbar_thumb():
    print("[8] 滚动条滑块（合成像素，颜色取自实帧）")
    import game_auto.runtime.ocr_click_tester as oct_mod
    from PIL import Image

    def make_grab(thumb=None):
        def grab(region=None, **_kw):
            x0, y0, w, h = region
            img = Image.new("RGB", (w, h), (23, 23, 23))
            px = img.load()
            for yy in range(h):
                y = y0 + yy
                if thumb and thumb[0] <= y <= thumb[1]:
                    color = (189, 189, 189)      # 滑块：中性灰
                elif 314 <= y <= 321 or 926 <= y <= 937:
                    color = (123, 123, 123)      # 上下箭头按钮：偏暗的中性灰
                else:
                    color = (63, 114, 204)       # 轨道外侧的蓝色页面背景
                for xx in range(3, 13):
                    px[xx, yy] = color
            return img
        return grab

    def _with(thumb):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(hx, "_rect_of", return_value=RECT))
        stack.enter_context(mock.patch.object(oct_mod, "grab_screen", side_effect=make_grab(thumb)))
        return stack

    with _with((327, 545)):
        thumb = hx._scrollbar_thumb(LOG, 1)
        check("顶部态：读到滑块 (327,545)", thumb == (327, 545), thumb)
        check("顶部态：不在底部", hx._scrollbar_at_bottom(LOG, 1) is False)
    with _with((656, 924)):
        check("底部态：滑块贴到轨道底端 → 已到底", hx._scrollbar_at_bottom(LOG, 1) is True)
    with _with((500, 700)):
        check("中部：不在底部", hx._scrollbar_at_bottom(LOG, 1) is False)
    with _with(None):
        check("只有箭头按钮的灰（亮度 123）不算滑块 → 读不到 → 不当成已到底",
              hx._scrollbar_thumb(LOG, 1) is None and hx._scrollbar_at_bottom(LOG, 1) is False)
    with _with((400, 420)):
        check("短亮段（< 3% 窗高，箭头 / 高光）不算滑块", hx._scrollbar_thumb(LOG, 1) is None)
    with mock.patch.object(hx, "_rect_of", return_value=None):
        check("窗口取不到 → 不当成已到底", hx._scrollbar_at_bottom(LOG, 1) is False)


# ── 全流程状态机（打桩的假游戏）────────────────────────────────────────────
COLS = (489, 795, 1099, 1404, 1709)
ROW_STOCK_Y = (541, 896)          # 可视两行的「库存」行 y；商品名在其下 32px
STATIC_ROWS = [
    ("商城", 1.0, 148, 58), ("X", 0.97, 1831, 62), ("TYCOON LEVEL", 0.98, 818, 198),
    ("热销推荐", 1.0, 175, 218), ("NEVERNESS TO EVERNESS", 0.98, 716, 269),
    ("TYCOON LEVEL", 0.99, 1672, 269), ("38天19小时", 1.0, 502, 272), ("礼包中心", 1.0, 173, 315),
    ("弧盘商店", 1.0, 174, 413), ("时装商店", 1.0, 175, 512), ("集市兑换", 1.0, 175, 610),
    ("猎人交易所", 1.0, 187, 707), ("淬取异晶", 1.0, 172, 805), ("玩法商店", 1.0, 173, 903),
    ("请适度娱乐，理性消费", 1.0, 1784, 1029),
]
# 12-20 这版货架：4 行 20 卡（名称, 库存, 单价），目标 10 张
LAYOUT_1220 = [
    ("环石", 100, 150), ("环石", 160, 300), ("环石", 240, 500), ("三重钥匙", 8, 24000),
    ("三重钥匙", 14, 48000), ("三重钥匙", 18, 80000), ("永恒的螺音", 5, 150),
    ("异象追猎材料自选箱", 28, 1500), ("特级猎人攻略", 50, 3), ("混沌染剂", 50, 3),
    ("甲硬币x1000", 1005000, 300), ("资深猎人攻略", 100, 750), ("无彩染剂", 100, 750),
    ("井屑达人", 90, 750), ("初级角色异能材料自选箱", 50, 1500),
    ("初级弧盘突破材料自选箱", 50, 1500), ("新锐猎人攻略", 200, 150), ("淡色染剂", 200, 150),
    ("井小屑", 150, 150), ("初级异象材料自选箱", 490, 500),
]


class FakeGame:
    """猎人交易所的最小行为模型：货架 / 购买弹窗 / 二次确认 / 获得物品四态。

    几何照搬实帧（标签 (807,688)、∧ (1580,692)、滑块左端 (1085,692)、购买 (1266,797)、
    确认 (1157,710)…），OCR 行由当前状态现生成；点击按落点分派。
    """

    def __init__(self, cards, balance=13_437_306):
        self.cards = [dict(name=n, stock=s, price=p) for n, s, p in cards]
        self.balance = balance
        self.state = "hunter"
        self.dialog = None            # (卡片, 当前数量)
        self.scroll = "top"
        self.force_at_bottom = False      # 滚不动但滑块确实在底端（真机：短货架 / 已到底）
        self.force_never_bottom = False   # 滑块永远不在底端（熔断用例）
        self.scrollable = True
        self.on_scroll = None             # 每次滚轮后的钩子（熔断用例改画面）
        self.qty_button = True        # 「∧」是否生效
        self.drag_works = True
        self.name_click_opens = True  # 点商品名能不能开弹窗
        self.icon_click_opens = True
        self.remove_after_buy = True  # 成交后卡片从货架消失
        self.deduct = True            # 成交后扣瓦斯（两者都关 = 走完流程却没成交）
        self.dialog_name = None       # 弹窗里读成别的商品
        self.hint_override = None     # (数量, 商品名)：二次确认文案与预期不符
        self.hide_names = False       # 货架读不出商品名
        self.hide_dialog_stock = False
        self.clicks = []              # (x, y, 点击时的状态)；拖动记 ("drag", 起点, 终点, 状态)
        self.opened = []              # 弹窗打开过的卡片名
        self.bought = []              # (商品名, 数量, 花费)
        self.dismiss_calls = 0
        self.page_lost = False        # 置位后镜头切走（回放 12-20「页面被切走」形态）
        self.page_lost_seen = False   # 切走只发生一次的闩锁（重进商城后恢复）
        # 「获得物品」浮层延迟 reward_delay_frames 帧 OCR 才渲染（12-20 实测确认后
        # ~2.1s 才弹出），期间镜头透出的是货架背景——复现旧两段式竞态的现场
        self.reward_delay_frames = 0
        self.reward_shown_frames = 0

    # ── 画面 → OCR 行 ───────────────────────────────────────────────────
    def visible(self):
        if self.scroll == "top":
            return self.cards[:10]
        return self.cards[max(0, len(self.cards) - 10):]

    def shelf_rows(self):
        rows = list(STATIC_ROWS) + [(f"{self.balance:,}", 1.0, 1686, 59)]
        for i, card in enumerate(self.visible()):
            r, c = divmod(i, 5)
            x, ys = COLS[c], ROW_STOCK_Y[r]
            rows.append((f"库存:{card['stock']}/{card['stock']}", 0.99, x, ys))
            if not self.hide_names:
                rows.append((card["name"], 1.0, x, ys + 32))
            if ys + 79 < 940:
                rows.append((f"{card['price']:,}", 1.0, x + 26, ys + 79))
        return rows

    def dialog_rows(self):
        card, qty = self.dialog
        rows = [(f"{self.balance:,}", 1.0, 1686, 59), ("购买", 1.0, 959, 283), ("已拥有", 1.0, 1505, 372),
                ("22,001", 1.0, 1608, 372), (self.dialog_name or card["name"], 1.0, 438, 392),
                ("购买数量", 1.0, 807, 688), (str(qty), 1.0, 941, 689), ("取消", 1.0, 656, 797),
                (f"{card['price'] * qty:,}", 1.0, 1015, 794), ("购买", 1.0, 1266, 797)]
        if not self.hide_dialog_stock:
            rows.append((f"库存:{card['stock']}/{card['stock']}", 1.0, 806, 370))
        return rows

    def hint_rows(self):
        card, qty = self.dialog
        n, name = self.hint_override or (qty, card["name"])
        return [(f"{self.balance:,}", 1.0, 1686, 59), ("提示", 1.0, 959, 371),
                (f"是否花费{card['price'] * n:,}瓦斯购买{n}个【{name}】？", 1.0, 952, 540),
                ("取消", 1.0, 757, 710), ("确认", 1.0, 1157, 710)]

    def reward_rows(self):
        _name, qty, _cost = self.bought[-1]
        return [("37", 0.89, 475, 201), ("TYCOON LEVEI", 0.84, 813, 198), ("获得物品", 1.0, 958, 470),
                (str(qty), 1.0, 990, 626), ("点击空白区域关闭", 1.0, 958, 956)]

    def ocr(self, logger, hwnd, region=None):
        state = self.state
        if state == "reward" and self.reward_shown_frames < self.reward_delay_frames:
            self.reward_shown_frames += 1
            state = "hunter"          # 浮层还没渲染出来：镜头里透出的还是货架背景
        rows = {"hunter": self.shelf_rows, "buy_dialog": self.dialog_rows,
                "hint": self.hint_rows, "reward": self.reward_rows}[state]()
        if region:
            x0, y0, w, h = region
            rows = [row for row in rows if x0 <= row[2] <= x0 + w and y0 <= row[3] <= y0 + h]
        return [{"text": t, "confidence": c, "center": (x, y)} for t, c, x, y in rows]

    # ── 输入 ───────────────────────────────────────────────────────────
    @staticmethod
    def _near(point, x, y, tol):
        return abs(point[0] - x) <= tol and abs(point[1] - y) <= tol

    def _purchase(self):
        card, qty = self.dialog
        if self.deduct:
            self.balance -= card["price"] * qty
        if self.remove_after_buy:
            self.cards.remove(card)
        self.bought.append((card["name"], qty, card["price"] * qty))
        self.state = "reward"

    def click(self, logger, hwnd, point, what, label="猎人交易所"):
        point = (int(point[0]), int(point[1]))
        self.clicks.append((point[0], point[1], self.state))
        if self.state == "hunter":
            for i, card in enumerate(self.visible()):
                x, ny = COLS[i % 5], ROW_STOCK_Y[i // 5] + 32
                on_name = self._near(point, x, ny, 110) and abs(point[1] - ny) <= 26
                on_icon = self._near(point, x, ny - 130, 110) and abs(point[1] - (ny - 130)) <= 70
                if (on_name and self.name_click_opens) or (on_icon and self.icon_click_opens):
                    self.dialog = (card, 1)
                    self.opened.append(card["name"])
                    self.state = "buy_dialog"
                    return True
            return True          # 点在别处：没反应
        if self.state == "buy_dialog":
            card, qty = self.dialog
            if self._near(point, 1580, 692, 22):            # 「∧」拉满
                if self.qty_button:
                    self.dialog = (card, card["stock"])
            elif self._near(point, 1513, 692, 22):          # 「+」
                self.dialog = (card, min(card["stock"], qty + 1))
            elif self._near(point, 1266, 797, 45):          # 「购买」
                if qty > 1:
                    self.state = "hint"                     # 数量 >1 才二次确认（与实机一致）
                else:
                    self._purchase()
            elif self._near(point, 656, 797, 45):           # 「取消」
                self.state, self.dialog = "hunter", None
            return True
        if self.state == "hint":
            if self._near(point, 1157, 710, 45):
                self._purchase()
            elif self._near(point, 757, 710, 45):
                self.state = "buy_dialog"
        return True

    def drag(self, logger, hwnd, start, end, label, stop_check):
        self.clicks.append(("drag", tuple(int(v) for v in start), tuple(int(v) for v in end), self.state))
        if self.state == "buy_dialog" and self.drag_works and self._near(start, 1085, 692, 25):
            card, _qty = self.dialog
            self.dialog = (card, card["stock"])
        return True

    def dismiss(self, logger, hwnd, label):
        self.dismiss_calls += 1
        visible = self.state == "reward" and self.reward_shown_frames >= self.reward_delay_frames
        if visible:
            self.clicks.append((1765, 1003, "reward"))
            self.state, self.dialog = "hunter", None
            return True
        return None      # 镜头里没有浮层：生产 _dismiss_reward_popup 同口径返回 None 放行

    def scroll_list(self, logger, hwnd, amount, anchor_frac, stop_check):
        if self.on_scroll is not None:
            self.on_scroll()
            return True
        if self.scrollable and self.scroll == "top" and len(self.cards) > 10:
            self.scroll = "bottom"
        return True               # 滚轮发出去了；网格动不动由 scrollable 决定

    def is_at_bottom(self):
        """真机上读的是滚动条滑块：贴到轨道底端 = 到底；短货架滚不动，滑块本来就占满轨道。"""
        if self.force_never_bottom:
            return False
        return self.force_at_bottom or len(self.cards) <= 10 or self.scroll == "bottom"

    def signature(self, logger, hwnd):
        return frozenset(row[0] for row in self.shelf_rows() if len(row[0]) >= 2 and row[1] >= 0.55)

    def drag_scrollbar(self, logger, hwnd, label, stop_check):
        return False             # 测试里只区分「能不能滚」，拖滚动条不改变结论

    def clicks_at(self, x, y, state):
        """落在 (x, y) 且点击时处于 state 的点击次数。"""
        return len([c for c in self.clicks if c[0] != "drag" and (c[0], c[1], c[2]) == (x, y, state)])

    def buy_clicks(self):
        return self.clicks_at(1266, 797, "buy_dialog")


def run(fake, *, stop_check=None, nav_result=(True, "已进入「猎人交易所」页面"), items=None, max_buys=None,
        extra=None):
    """在全套打桩下跑 buy_hunter_exchange，返回 (ok, msg)。

    extra: {模块属性名: mock.patch.object 的 kwargs}，在默认桩之后进场、覆盖同名
    默认桩——给「落定竞态 / 现场恢复」用例换 OCR / 导航 / 归位行为用。
    """
    step = {
        "log_label": "猎人交易所", "nav_text": "猎人交易所", "shop_entry_text": "商城",
        "items": ITEMS if items is None else items,
    }
    if max_buys is not None:
        step["max_buys"] = max_buys
    clock = itertools.count(1.0, 1.0).__next__      # 假时钟：每次读表 +1s，超时分支瞬间走完
    with contextlib.ExitStack() as stack:
        def _p(name, **kw):
            stack.enter_context(mock.patch.object(hx, name, **kw))
        _p("_rect_of", return_value=RECT)
        _p("_ocr", side_effect=fake.ocr)
        _p("_click_point", side_effect=fake.click)
        _p("_drag", side_effect=fake.drag)
        _p("_dismiss_reward_popup", side_effect=fake.dismiss)
        _p("_scroll_shop_list", side_effect=fake.scroll_list)
        _p("_list_text_signature", side_effect=fake.signature)
        _p("_drag_scrollbar", side_effect=fake.drag_scrollbar)
        _p("_scrollbar_at_bottom", side_effect=lambda logger, hwnd: fake.is_at_bottom())
        _p("_sleep", side_effect=lambda seconds, sc=None: not bool(sc and sc()))
        _p("capture_shop_evidence", return_value="")
        _p("_leave_to_main_world", return_value=True)
        _p("_open_exchange_page", return_value=nav_result)
        for name, kw in (extra or {}).items():
            _p(name, **kw)
        _p("time", new=SimpleNamespace(time=clock))
        return hx.buy_hunter_exchange(LOG, 1, step, scales=[1.0], confidences=[0.9], stop_check=stop_check)


def _names(bought):
    return [name for name, _qty, _cost in bought]


FILLER = ("永恒的螺音", 5, 150)      # 非目标卡：货架买空后仍要成页（页头 + ≥1 条「库存」行）


def test_state_machine():
    print("[9] 全流程状态机（打桩）")
    targets_1220 = {"环石", "三重钥匙", "异象追猎材料自选箱", "初级角色异能材料自选箱",
                    "初级弧盘突破材料自选箱", "初级异象材料自选箱"}

    def _fresh(cards=LAYOUT_1220, **kw):
        return FakeGame(cards, **kw)

    # ① 正路径：12-20 这版 10 张目标卡全部买空（买空后货架重排、下方卡片上浮，可视区
    #    一直有目标；买到第 9 张后可视区只剩非目标 → 翻到底部 → 买最后一张 → 已到底 → 收工）
    game = _fresh()
    ok, msg = run(game)
    want_order = ["环石", "环石", "环石", "三重钥匙", "三重钥匙", "三重钥匙", "异象追猎材料自选箱",
                  "初级角色异能材料自选箱", "初级弧盘突破材料自选箱", "初级异象材料自选箱"]
    check("正路径：成功", ok is True, msg)
    check("正路径：摘要（10 张卡、环石 500 / 三重钥匙 40 / 材料自选箱 618）",
          msg == "已买空 10 张卡（环石 500、三重钥匙 40、材料自选箱 618）", msg)
    check("正路径：按「最左上角优先」的顺序买空", _names(game.bought) == want_order, _names(game.bought))
    check("正路径：每张卡的数量 = 库存（拉满）",
          [q for _n, q, _c in game.bought] == [100, 160, 240, 8, 14, 18, 28, 50, 50, 490])
    check("正路径：弹窗只为目标卡打开过（非目标卡零点击）",
          len(game.opened) == 10 and set(game.opened) == targets_1220, game.opened)
    check("正路径：瓦斯 13,437,306 → 10,513,306（共花 2,924,000）", game.balance == 10_513_306, game.balance)
    check("正路径：每张卡都拖过一次滑块（起点 = 轨道左端，数量=1 时滑块的位置）",
          len([c for c in game.clicks if c[0] == "drag" and c[1] == (1085, 692) and c[2] == (1471, 692)]) == 10)
    check("正路径：滑块生效后不再点「∧」", game.clicks_at(1580, 692, "buy_dialog") == 0)
    check("正路径：数量 >1 的卡都走了二次确认（10 次点「确认」）", game.clicks_at(1157, 710, "hint") == 10)
    check("正路径：每张卡的「购买」只点一次（没有重复点击）", game.buy_clicks() == 10, game.buy_clicks())
    check("正路径：「获得物品」浮层逐个关掉", game.dismiss_calls == 10, game.dismiss_calls)
    check("正路径：翻页一次（顶部 → 底部）", game.scroll == "bottom", game.scroll)

    # ② 库存 =1 的卡：数量已是上限，不拉满、不弹二次确认，点「购买」直接成交
    game = _fresh([("环石", 1, 150), FILLER])
    ok, msg = run(game)
    check("库存=1：不拖滑块、不点「∧」、不点「确认」，直接成交",
          ok is True and game.bought == [("环石", 1, 150)]
          and game.clicks_at(1580, 692, "buy_dialog") == 0 and game.clicks_at(1157, 710, "hint") == 0
          and not [c for c in game.clicks if c[0] == "drag"], msg)

    # ③ 点商品名没反应 → 上移到卡面图标区再点一次，仍能买
    game = _fresh([("环石", 5, 150), FILLER])
    game.name_click_opens = False
    ok, msg = run(game)
    first, second = game.clicks[0], game.clicks[1]
    check("商品名点不开弹窗 → 上移 0.12 窗高改点卡面图标区后成交",
          ok is True and second[2] == "hunter" and abs((first[1] - second[1]) - 129) <= 1
          and game.bought == [("环石", 5, 750)],
          (ok, msg, game.clicks[:3]))

    # ④ 两次都点不开弹窗 → 诚实失败，不花钱
    game = _fresh([("环石", 5, 150), FILLER])
    game.name_click_opens = game.icon_click_opens = False
    ok, msg = run(game)
    check("两次都点不开弹窗 → 失败且零成交", ok is False and "没弹出购买弹窗" in msg and not game.bought, (ok, msg))

    # ⑤ 弹窗商品与卡片不一致 → 取消，不点「购买」
    game = _fresh([("环石", 100, 150), FILLER])
    game.dialog_name = "捏造骰子"
    ok, msg = run(game)
    check("弹窗商品不符 → 失败、已取消、零购买点击",
          ok is False and "不一致" in msg and not game.buy_clicks() and not game.bought, (ok, msg))
    check("弹窗商品不符 → 收尾关掉弹窗回到货架", game.state == "hunter", game.state)

    # ⑥ 数量拉不满（拖滑块与「∧」都无效、库存又大于「+」兜底上限）→ 取消不买
    game = _fresh([("环石", 100, 150), FILLER])
    game.qty_button = game.drag_works = False
    ok, msg = run(game)
    check("数量拉不满 → 失败、零购买点击（不许按 1 个买）",
          ok is False and "没拉到库存上限" in msg and not game.buy_clicks() and not game.bought, (ok, msg))

    # ⑦ 拖滑块无效 → 点「∧」拉满兜底
    game = _fresh([("三重钥匙", 8, 24000), FILLER])
    game.drag_works = False
    ok, msg = run(game)
    check("拖滑块无效 → 点「∧」（标签右侧 +773px，同行）拉满后成交",
          ok is True and game.bought == [("三重钥匙", 8, 192000)] and game.clicks_at(1580, 692, "buy_dialog") == 1,
          (ok, msg, game.clicks))
    check("数量 1 → 8 花的是 8×24,000", game.balance == 13_437_306 - 192_000, game.balance)

    # ⑧ 拖滑块与「∧」都无效、库存小 → 点「+」补齐
    game = _fresh([("三重钥匙", 5, 24000), FILLER])
    game.qty_button = game.drag_works = False
    ok, msg = run(game)
    plus = game.clicks_at(1513, 692, "buy_dialog")
    check("小库存 → 点 4 次「+」补到 5 后成交",
          ok is True and plus == 4 and game.bought == [("三重钥匙", 5, 120000)], (ok, msg, plus))

    # ⑨ 二次确认文案与预期不符（数量不对）→ 点「取消」，零成交
    game = _fresh([("环石", 100, 150), FILLER])
    game.hint_override = (10, "环石")
    ok, msg = run(game)
    check("二次确认数量不符 → 不点「确认」、点「取消」、失败",
          ok is False and "二次确认文案与预期不符" in msg and game.clicks_at(1157, 710, "hint") == 0
          and game.clicks_at(757, 710, "hint") == 1 and not game.bought, (ok, msg))
    check("二次确认取消后连购买弹窗一起关掉", game.state == "hunter", game.state)

    # ⑩ 二次确认商品名不符
    game = _fresh([("环石", 100, 150), FILLER])
    game.hint_override = (100, "捏造骰子")
    ok, msg = run(game)
    check("二次确认商品名不符 → 取消、失败",
          ok is False and "二次确认文案与预期不符" in msg and not game.bought, (ok, msg))

    # ⑪ 余额不足：那张卡跳过并继续买别的（钥匙 18 档 1,440,000 买不起）；最终如实报失败
    game = _fresh(balance=2_000_000)
    ok, msg = run(game)
    names = _names(game.bought)
    check("余额不足：跳过买不起的卡、其余 9 张照买",
          ok is False and len(game.bought) == 9 and names.count("三重钥匙") == 2 and game.balance == 516_000,
          (ok, msg, names, game.balance))
    check("余额不足：摘要点名瓦斯不足并带上已买部分",
          "瓦斯不足" in msg and "「三重钥匙」" in msg and "已买空 9 张卡" in msg, msg)
    check("余额不足：买不起的卡只开过一次弹窗（不原地打转）", game.opened.count("三重钥匙") == 3, game.opened)

    # ⑫ 走完流程但卡片还在、余额没变 → 未成交，失败
    game = _fresh([("环石", 100, 150), FILLER])
    game.remove_after_buy = game.deduct = False
    ok, msg = run(game)
    check("走完流程但没成交证据 → 失败（不写版本标记）", ok is False and "疑似没成交" in msg, (ok, msg))

    # ⑬ 卡片不消失但余额在扣（游戏侧异常）：靠余额证据算成交，到 max_buys 必须刹住
    game = _fresh([("环石", 100, 150), FILLER])
    game.remove_after_buy = False
    ok, msg = run(game, max_buys=3)
    check("卡片买完不消失 → 成交到 max_buys 即停并报失败（防无限扣钱）",
          ok is False and "单次上限" in msg and len(game.bought) == 3 and game.balance == 13_437_306 - 45_000,
          (ok, msg, len(game.bought)))

    # ⑭ 滚不动且无法确认到底 → 失败（下方商品可能漏买）；滚不动但在底部 → 成功
    low = [FILLER] * 10 + [("环石", 100, 150), ("三重钥匙", 8, 24000)]
    game = _fresh(low)
    game.scrollable = False
    ok, msg = run(game)
    check("滚不动且没到底 → 失败（不许当成买完）", ok is False and "货架滚不动" in msg and not game.bought, (ok, msg))
    game = _fresh(low)
    game.scrollable, game.force_at_bottom = False, True
    ok, msg = run(game)
    check("滚不动但滑块在底端 → 成功（货架上确实没有目标）",
          ok is True and msg == "货架上没有可兑换的目标商品", (ok, msg))
    # 翻页一直在「变」却永远到不了底、也扫不到目标 → 熔断（防死循环）
    game = _fresh([(f"永恒的螺音{i}", 5, 150) for i in range(12)])      # 名字各异，签名才会真变
    game.force_never_bottom = True
    game.on_scroll = lambda: setattr(game, "hide_names", not game.hide_names)   # 每滚一次画面都变
    ok, msg = run(game)
    check("翻页超过上限仍未到底 → 熔断报错", ok is False and "疑似滚动异常" in msg, (ok, msg))

    # ⑮ 一张都没买 + 卡片名识别率过低 → 失败；货架正常且确实没有目标 → 成功
    game = _fresh([FILLER] * 10)
    game.hide_names = True
    ok, msg = run(game)
    check("卡片名读不出时不许说「目标已买完」", ok is False and "识别率过低" in msg, (ok, msg))
    ok, msg = run(_fresh([FILLER, ("特级猎人攻略", 50, 3)]))
    check("货架正常、确实没有目标 → 成功", ok is True and msg == "货架上没有可兑换的目标商品", (ok, msg))

    # ⑯ 停止请求
    game = _fresh([("环石", 100, 150), FILLER])
    ok, msg = run(game, stop_check=lambda: True)
    check("开跑前已请求停止 → 失败「用户停止」、零输入", ok is False and "用户停止" in msg and not game.clicks, (ok, msg))

    # ⑰ 空清单：不开商店直接成功
    calls = []
    with mock.patch.object(hx, "_open_exchange_page", side_effect=lambda *a, **k: calls.append(1) or (True, "")), \
            mock.patch.object(hx, "_rect_of", return_value=RECT):
        ok, msg = hx.buy_hunter_exchange(LOG, 1, {"items": []}, scales=[1.0], confidences=[0.9])
    check("空清单 → 成功跳过、不开商店", ok is True and "清单为空" in msg and not calls, (ok, msg))

    # ⑱ 导航失败 / 导航后页面确认不了
    ok, msg = run(_fresh(), nav_result=(False, "未识别到「猎人交易所」"))
    check("导航失败 → 原样透传失败", ok is False and msg == "未识别到「猎人交易所」", (ok, msg))
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(hx, "_open_exchange_page", return_value=(True, "")))
        stack.enter_context(mock.patch.object(hx, "_rect_of", return_value=RECT))
        stack.enter_context(mock.patch.object(hx, "_ocr", return_value=_res(SHOP_HOME)))    # 还停在商城首页
        stack.enter_context(mock.patch.object(hx, "time", new=SimpleNamespace(time=itertools.count(1.0).__next__)))
        stack.enter_context(mock.patch.object(hx, "_sleep", return_value=True))
        stack.enter_context(mock.patch.object(hx, "capture_shop_evidence", return_value=""))
        clicks = []
        stack.enter_context(mock.patch.object(hx, "_click_point", side_effect=lambda *a, **k: clicks.append(a) or True))
        ok, msg = hx.buy_hunter_exchange(LOG, 1, {"items": ITEMS}, scales=[1.0], confidences=[0.9])
    check("导航后页面确认不了（还停在商城首页）→ 失败、零点击",
          ok is False and "未确认进入猎人交易所" in msg and not clicks, (ok, msg))


def test_settle_and_recovery():
    print("[9b] 落定竞态与现场恢复（12-20 两次实跑事故回放）")
    cards1 = [("环石", 100, 150), FILLER]

    # ① 「获得物品」浮层晚到（第一次事故：确认后 ~2.1s 才渲染，旧两段式在浮层出现
    #    前查一眼就当「没有浮层」放行、随后只认货架帧，把买成的单判 PAGE_LOST 弃单）。
    #    落定状态机每轮重新分类、按状态派发，浮层一出现就点空白关闭。
    game = FakeGame(cards1)
    game.reward_delay_frames = 2
    ok, msg = run(game)
    check("浮层晚到 2 帧：落定状态机当场关掉、照样买成",
          ok is True and game.bought == [("环石", 100, 15000)] and game.dismiss_calls >= 1,
          (ok, msg, game.bought, game.dismiss_calls))

    # ①b 浮层晚到超出落定稳定窗：买下一张时点卡没反应（NO_DIALOG）→ 现场恢复
    #    （关遮挡）→ 重扫货架接着买，不再直接弃单
    game = FakeGame([("环石", 100, 150), ("三重钥匙", 8, 24000), FILLER])
    game.reward_delay_frames = 4
    ok, msg = run(game)
    check("浮层晚到 4 帧 → 点卡落空走现场恢复 → 剩余目标继续买空",
          ok is True and _names(game.bought) == ["环石", "三重钥匙"] and game.dismiss_calls >= 1,
          (ok, msg, game.bought, game.dismiss_calls))

    # ② 浮层第一次关不掉（dismiss 返回 False）→ POPUP_STUCK → 现场恢复（关遮挡）
    #    → 继续买完，不再直接弃单
    game = FakeGame(cards1)
    dismiss_calls = {"n": 0}

    def flaky_dismiss(logger, hwnd, label):
        dismiss_calls["n"] += 1
        return False if dismiss_calls["n"] == 1 else game.dismiss(logger, hwnd, label)

    ok, msg = run(game, extra={"_dismiss_reward_popup": {"side_effect": flaky_dismiss}})
    check("浮层第一次关不掉 → 现场恢复后继续买成",
          ok is True and game.bought == [("环石", 100, 15000)] and dismiss_calls["n"] >= 2,
          (ok, msg, game.bought, dismiss_calls))

    # ③ 页面被切走（还停在商城首页）→ 关遮挡救不回 → 重进商城导航 → 剩余目标继续买
    game = FakeGame([("环石", 100, 150), ("三重钥匙", 8, 24000), FILLER])
    nav_calls = {"n": 0}

    def ocr_page_lost(logger, hwnd, region=None):
        if game.bought and not game.page_lost_seen:
            game.page_lost = True          # 买成第一张后画面被切走（只切走一次）
            game.page_lost_seen = True
        if game.page_lost:
            return _res(SHOP_HOME)          # 镜头里是商城首页：哪层判据都不认
        return game.ocr(logger, hwnd, region)

    def nav(logger, hwnd, step, label, scales, confidences, stop_check):
        nav_calls["n"] += 1
        if nav_calls["n"] > 1:
            game.page_lost = False          # 重进成功，货架回来了（弹窗一并清掉）
            game.state, game.dialog = "hunter", None
        return (True, "")

    ok, msg = run(game, extra={
        "_ocr": {"side_effect": ocr_page_lost},
        "_open_exchange_page": {"side_effect": nav},
        "_press_escape": {"return_value": True},
    })
    check("页面被切走 → 重进商城恢复 → 剩余目标继续买空",
          ok is True and _names(game.bought) == ["环石", "三重钥匙"] and nav_calls["n"] == 2,
          (ok, msg, game.bought, nav_calls))

    # ④ 买成 1 张后页面被切走、重进导航也失败 → 恢复耗尽如实失败，保留已买进度
    game = FakeGame(cards1)
    nav_fail = {"n": 0}

    def ocr_stuck(logger, hwnd, region=None):
        if game.bought:
            game.page_lost = True          # 买成第一张后画面被切走（回放事故形态）
        if game.page_lost:
            return _res(SHOP_HOME)
        return game.ocr(logger, hwnd, region)

    def nav_never_recovers(logger, hwnd, step, label, scales, confidences, stop_check):
        nav_fail["n"] += 1
        return (True, "") if nav_fail["n"] == 1 else (False, "导航失败")

    ok, msg = run(game, extra={
        "_ocr": {"side_effect": ocr_stuck},
        "_open_exchange_page": {"side_effect": nav_never_recovers},
        "_press_escape": {"return_value": True},
    })
    check("恢复耗尽 → 如实失败（成交没复核到就不冒充已买空），不无限打转",
          ok is False and "现场恢复" in msg and len(game.bought) == 1,
          (ok, msg, len(game.bought)))

    # ⑤ 失败时不按 ESC 回主世界（把卡点现场留给失败取证）；成功时照常归位
    game = FakeGame(cards1)
    leaves_ok = {"n": 0}

    def leave_ok(logger, *a, **k):
        leaves_ok["n"] += 1
        return True

    ok, msg = run(game, extra={"_leave_to_main_world": {"side_effect": leave_ok}})
    check("成功：买完后照常回主世界", ok is True and leaves_ok["n"] == 1, (ok, msg, leaves_ok))
    game = FakeGame(cards1)
    game.name_click_opens = False
    game.icon_click_opens = False      # 两次点击都点不开：真失败，不是浮层遮挡
    leaves_fail = {"n": 0}

    def leave_fail(logger, *a, **k):
        leaves_fail["n"] += 1
        return True

    ok, msg = run(game, extra={"_leave_to_main_world": {"side_effect": leave_fail}})
    check("失败：跳过 ESC 归位、保留现场（不再拍出主界面+手机菜单的废图）",
          ok is False and leaves_fail["n"] == 0, (ok, msg, leaves_fail))

    # ⑥ 货架滚不动 → 先重进商城恢复（滚动归零）再试，仍不行才认失败
    low = [FILLER] * 10 + [("环石", 100, 150), ("三重钥匙", 8, 24000)]
    game = FakeGame(low)
    game.scrollable = False
    ok, msg = run(game)
    check("滚不动：重进商城恢复仍滚不动 → 如实失败（不许当成买完）",
          ok is False and "货架滚不动" in msg and not game.bought, (ok, msg))


def test_wiring():
    print("[10] 接线")
    import game_auto.runtime.foreground_flow_runner as ffr
    from game_auto.services.game_update_calendar import APP_KEY_TO_GAME

    check("动作在内建白名单", "nte_hunter_exchange" in schema.BUILTIN_ACTIONS)
    spec = ffr._STEP_ACTION_SPECS.get("nte_hunter_exchange")
    check("执行规格指向 nte_hunter_exchange.buy_hunter_exchange",
          spec is not None and spec.module == ".nte_hunter_exchange" and spec.target == "buy_hunter_exchange", spec)
    check("step 形态（scales / confidences 按 keyword 传）", spec is not None and spec.style == ffr._STYLE_STEP)
    params = inspect.signature(hx.buy_hunter_exchange).parameters
    check("入口签名：scales / confidences / stop_check 都是 keyword-only（12-12 蓝原月商店 TypeError 的教训）",
          all(params[name].kind is inspect.Parameter.KEYWORD_ONLY for name in ("scales", "confidences", "stop_check")))
    check("注册表：NevernessToEverness 包含 NTE_VERSION_SHOP",
          ("NTE_VERSION_SHOP", "异环猎人交易所") in tbr._EXTRA_VERSION_CYCLE_FLOWS.get("NevernessToEverness", ()),
          tbr._EXTRA_VERSION_CYCLE_FLOWS.get("NevernessToEverness"))
    check("runner 映射指向新入口", tbr._EXTRA_VERSION_CYCLE_RUNNERS.get("NTE_VERSION_SHOP") is btr.run_nte_version_shop_background)
    check("崩铁 / 鸣潮版本商店未被挤掉",
          ("HSR_VERSION_SHOP", "崩铁戏言成真商店") in tbr._EXTRA_VERSION_CYCLE_FLOWS.get("HonkaiStarRail", ())
          and tbr._EXTRA_VERSION_CYCLE_FLOWS.get("WutheringWaves") == (("WUWA_VERSION_SHOP", "鸣潮海市兑换"),))
    check("meta 键格式", btr.version_cycle_meta_key("NTE_VERSION_SHOP") == "version_cycle:NTE_VERSION_SHOP")
    check("日历映射表有异环（传解析 key「nte」会恒 None）", APP_KEY_TO_GAME.get("NevernessToEverness") == "nte")
    rows = [r for r in tbr.iter_periodic_flows() if r["flow_key"] == "NTE_VERSION_SHOP"]
    check("GUI「随日常自动执行」开关列表自动收录",
          rows == [{"flow_key": "NTE_VERSION_SHOP", "label": "异环猎人交易所", "cycle": "版本", "game": "异环"}], rows)


def _run_cycle_env(tmp, run_flow_result, update_info):
    import game_auto.settings.paths as paths_mod
    import game_auto.storage.workflow_db as wdb

    calls = {"n": 0}

    def fake_run_flow(*a, **k):
        calls["n"] += 1
        return tuple(run_flow_result)

    with mock.patch.object(btr, "run_flow", side_effect=fake_run_flow), \
            mock.patch.object(paths_mod, "WORKFLOW_DB_PATH", tmp / "workflow.sqlite3"):
        ok, msg = btr._run_version_cycle_flow(
            LOG, "NTE_VERSION_SHOP", "异环猎人交易所", update_info=update_info,
            now=datetime(2026, 12, 20, 12, 0, 0), app_key="NevernessToEverness",
        )
    db = wdb.WorkflowDB(str(tmp / "workflow.sqlite3"))
    return ok, msg, db.get_task_meta("version_cycle:NTE_VERSION_SHOP"), calls["n"]


def test_runner_end_to_end():
    print("[11] runner 端到端（临时库）")
    captured = {}

    def fake_cycle(logger, flow_key, label, **kwargs):
        captured.update({"flow_key": flow_key, "label": label, **kwargs})
        return True, "ok"

    with mock.patch.object(btr, "_run_version_cycle_flow", side_effect=fake_cycle):
        ok, msg = btr.run_nte_version_shop_background(LOG)
    check("入口透传", ok is True and msg == "ok")
    check("flow_key=NTE_VERSION_SHOP / label=异环猎人交易所",
          captured.get("flow_key") == "NTE_VERSION_SHOP" and captured.get("label") == "异环猎人交易所", captured)
    check("app_key=NevernessToEverness（日历按注册表 app_key 取）", captured.get("app_key") == "NevernessToEverness")

    info = {"version": "1.6", "open_at": "2026-12-17T11:05:00+08:00"}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        ok, msg, stored, n = _run_cycle_env(tmp, (True, "已买空 10 张卡（环石 500、三重钥匙 40、材料自选箱 618）"), info)
        check("首跑到期执行", ok and n == 1, (ok, n))
        check("成功写标记 版本|日期", stored == "1.6|2026-12-20", stored)
        ok2, msg2, stored2, n2 = _run_cycle_env(tmp, (True, "x"), info)
        check("同版本二次 → 跳过且不启动客户端", ok2 and n2 == 0 and "已购" in msg2, (ok2, n2, msg2))
        ok3, msg3, stored3, n3 = _run_cycle_env(tmp, (True, "y"), {"version": "1.7", "open_at": "2026-12-20T11:05:00+08:00"})
        check("下个版本 → 再次到期执行", ok3 and n3 == 1 and stored3 == "1.7|2026-12-20", (ok3, n3, stored3))
    with tempfile.TemporaryDirectory() as td:
        ok, msg, stored, n = _run_cycle_env(Path(td), (False, "购买数量没拉到库存上限"), info)
        check("失败不写标记（下批重试接着买）", ok is False and stored is None and n == 1, (ok, stored, n))
    with tempfile.TemporaryDirectory() as td:
        ok, msg, stored, n = _run_cycle_env(Path(td), (True, "x"), {"version": "1.7", "open_at": "2026-12-25T11:05:00+08:00"})
        check("新版本未开服 → 顺延，不启动客户端、不写标记", ok is True and n == 0 and stored is None and "顺延" in msg, (ok, n, msg))


def main():
    test_matrix()
    test_patterns()
    test_scan_real()
    test_dialog_real()
    test_hint_real()
    test_currency_real()
    test_name_consistent()
    test_scrollbar_thumb()
    test_state_machine()
    test_settle_and_recovery()
    test_wiring()
    test_runner_end_to_end()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
