# -*- coding: utf-8 -*-
"""TRAE 签到 12-09 双失败回归：点击点错位置 + 促销浮层占位（#733/#737）。

事故（同日两败，两因）：
- #737 20:24 晚间补跑：步骤3/4 目标「签到」在 legacy 模式（OCR 阅读顺序
  先命中先返回）被更靠前的「【每日签到】领取100积分」标题行子串命中，
  点击落在 (75,623) 标题行而非深色「签到」按钮（约 143,667）——点空后
  confirm_type=none 静默"成功"→ 抽奖弹窗不出 → 日志零 claim → 末步日志
  核验如实判失败（取证帧里「签到」按钮 conf 1.00 还在，核验判得没错）。
- #733 12:09 上午轮次：TRAE 冷启动后左下角被「会员首月立减¥30/立即升级」
  促销浮窗占位、居中再压「双12限时优惠/查看优惠」模态卡，签到入口整场
  不可见（56 个 OCR 区域零「签到」），步骤3 白等 2 分钟判失败。

修正：
1. TRAE 步骤3/4 `ocr_match_mode: smart`（exact「签到」按钮压倒 substring
   标题行）+ `ocr_exclude_texts: ["每日签到"]` 兜底；
2. TRAE 流程级 `overlay_guard`：促销特征命中 → 关浮窗动作链 → ESC →
   比例兜底，每次动作后重扫。

12-10 复盘（#745/#749，两轮全废）：昨晚按 #733 单帧量的小浮窗 × 偏移
(204,15) 是误测——像素扫描实锤 × 真实中心 (276,881)，(298,892) 点在浮窗
外空白。动作链已升级为「× 图标模板（region 限定）优先 + 锚点偏移修正
(186,5)」；本套件的 guard 合约同步更新（详见 suite_trae_overlay_x_20261210）。

12-11 修复（#759）：12-10 起左下角签到促销浮窗消失（#737 定标前提不复
存在），签到入口变为用户面板「每日签到」菜单项——原「等浮窗『签到』
按钮」+ 排除「每日签到」在新形态下永不命中，12-10/12-11 三轮同型连败。
步骤3 改为点击「每日签到」入口（模板 trae-每日签到.png 裁自 12-11 失败
截图，匹配 conf 1.00）；步骤4 改为 optional 点击签到页「签到」按钮
（入口点击后是否自动发签到接口未实测，两种形态都兼容，成败由末步日志
核验判定）。步骤3/4 属纯配置改动（runner 零改动，能力均已有套件覆盖），
按 2026-12-10 口径配置内容不参与回归断言——本套件遗留的配置断言函数
（清理漏网死代码）随之删除。
"""


import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_temp import install  # noqa: E402

install()

from game_auto.runtime.foreground_flow_runner import (  # noqa: E402
    _match_overlay_signatures,
)

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


GUARD_PATTERNS = ("双12限时优惠", "双十二限时优惠", "查看优惠", "会员首月立减", "立即升级")


def test_overlay_signature_matching():
    print("[1] 促销浮层特征匹配（#733 真实 OCR 文本回放）")
    promo_texts = [
        "双十二限时优惠",           # 居中卡插画区（汉字，conf 1.00）
        "年费7折超值*/",
        "TRAE会员升级",
        "双12限时优惠会员低至7折",  # 居中卡标题（数字，conf 1.00）
        "12月9日—12月13日，TRAE会员限时优惠",
        "立即获取积分，享受模型折扣，高峰期优先响应",
        "查看优惠",                 # 居中卡 CTA（conf 1.00）
        "会员首月立减¥30",          # 左下小浮窗标题（conf 0.99）
        "升级会员立即获得大额积分，专享模型优惠",
        "高峰期优先响应。",
        "立即升级",                 # 小浮窗按钮（conf 1.00）
        "用户7912044979 免费",
    ]
    hits = _match_overlay_signatures(promo_texts, GUARD_PATTERNS)
    check("促销文案命中全部 5 条特征", sorted(hits) == sorted(GUARD_PATTERNS), hits)

    # 晚间签到浮窗文案（#737 取证帧）零误伤——guard 不得把签到卡当促销关掉
    signin_texts = [
        "白【每日签到】领取100积分",
        "开通会员每日可领200积分",
        "会员专享模型折扣、高峰期优先响应",
        "升级权益",
        "签到",
        "用户7912044979 免费",
    ]
    check("签到浮窗文案零误伤",
          _match_overlay_signatures(signin_texts, GUARD_PATTERNS) == [],
          _match_overlay_signatures(signin_texts, GUARD_PATTERNS))


def main():
    test_overlay_signature_matching()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
