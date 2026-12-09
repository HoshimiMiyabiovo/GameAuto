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

修正（纯配置，runner 零改动）：
1. TRAE 步骤3/4 `ocr_match_mode: smart`（exact「签到」按钮压倒 substring
   标题行）+ `ocr_exclude_texts: ["每日签到"]` 兜底；
2. TRAE 流程级 `overlay_guard`：促销特征命中 → ESC 关居中卡 → anchor_click
   点两个 ×（偏移取自 #733 取证原图像素级测量：小浮窗锚「会员首月立减¥30」
   OCR 中心 (94,877)→×(298,892)、居中卡锚「查看优惠」(959,760)→×(1155,264)，
   anchor_click 自带 180x140 内 × 字形精修）→ click_frac 兜底。

本套件锁定：促销特征匹配命中 #733 真实 OCR 文本、对晚间签到浮窗文案零误伤、
双份配置 smart/exclude + overlay_guard 合约、两份配置一致。
"""

import json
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


def _load_cfg(name):
    return json.loads((PROJECT_ROOT / name).read_text(encoding="utf-8"))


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


def _check_trae_config(name):
    cfg = (_load_cfg(name) or {}).get("TRAE") or {}
    steps = cfg.get("steps") or []
    s3 = next((s for s in steps if s.get("name") == "等待侧边栏签到按钮出现"), {})
    s4 = next((s for s in steps if s.get("name") == "点击侧边栏签到按钮"), {})
    for tag, s in (("步骤3", s3), ("步骤4", s4)):
        check(f"{name} {tag} ocr_match_mode=smart",
              s.get("ocr_match_mode") == "smart", s.get("ocr_match_mode"))
        check(f"{name} {tag} ocr_exclude_texts=['每日签到']",
              s.get("ocr_exclude_texts") == ["每日签到"], s.get("ocr_exclude_texts"))

    guard = cfg.get("overlay_guard") or {}
    texts = guard.get("texts") or []
    for pat in GUARD_PATTERNS:
        check(f"{name} overlay_guard 认特征「{pat}」", pat in texts, texts)
    check(f"{name} overlay_guard require=1", guard.get("require") == 1, guard.get("require"))

    actions = guard.get("actions") or []
    check(f"{name} 首动作 ESC",
          bool(actions) and actions[0].get("type") == "key" and actions[0].get("key") == "escape",
          actions[:1])
    anchors = {
        tuple(a.get("anchor_texts") or []): tuple(a.get("offset") or ())
        for a in actions if a.get("type") == "anchor_click"
    }
    check(f"{name} 小浮窗 ×：锚「会员首月立减」offset(204,15)",
          anchors.get(("会员首月立减",)) == (204, 15), anchors)
    check(f"{name} 居中卡 ×：锚「查看优惠」offset(196,-496)",
          anchors.get(("查看优惠",)) == (196, -496), anchors)
    fracs = [(a.get("x"), a.get("y")) for a in actions if a.get("type") == "click_frac"]
    check(f"{name} click_frac 兜底 (0.154,0.851)", (0.154, 0.851) in fracs, fracs)
    try:
        check(f"{name} max_dismiss>=3", int(guard.get("max_dismiss") or 0) >= 3,
              guard.get("max_dismiss"))
    except (TypeError, ValueError):
        check(f"{name} max_dismiss>=3", False, guard.get("max_dismiss"))
    # 自洽：anchor_click 的锚文字都来自特征 texts（特征在、锚才可能在场）
    check(f"{name} anchor 锚点均来自特征 texts",
          all(t in texts for pair in anchors for t in pair),
          [t for pair in anchors for t in pair if t not in texts])


def test_config():
    print("[2] 双份 flow_configs：TRAE smart/exclude + overlay_guard 合约")
    for name in ("flow_configs.json", "flow_configs.example.json"):
        _check_trae_config(name)


def test_config_parity():
    print("[3] 两份配置 TRAE 段一致（机器路径除外）")
    try:
        from flow_config_contract import strip_machine_paths  # type: ignore
    except ImportError as exc:
        print(f"  SKIP 配置契约 helper 不可用: {exc}")
        return
    a = (strip_machine_paths(_load_cfg("flow_configs.json")) or {}).get("TRAE") or {}
    b = (strip_machine_paths(_load_cfg("flow_configs.example.json")) or {}).get("TRAE") or {}
    check("steps 一致", a.get("steps") == b.get("steps"), "steps differ")
    check("overlay_guard 一致", a.get("overlay_guard") == b.get("overlay_guard"), "guard differs")


def main():
    test_overlay_signature_matching()
    test_config()
    test_config_parity()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
