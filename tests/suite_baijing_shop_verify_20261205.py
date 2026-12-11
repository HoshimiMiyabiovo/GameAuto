"""俱乐部商店「成交后置校验」回归（2026-12-05）。

背景：2026-11-30 视觉版因未回主界面放弃，旧的盲点坐标序列把 34 次点击当成购买成功，
周门控被写成「已完成」，W49 整周没买。修复后只有视觉版确认成交才写门控，而「确认成交」
靠本套件覆盖的三路证据：顶栏货币差值 / 卡片「剩余N件」减少 / 卡片变已购买。

不依赖游戏窗口：打桩 ocr_window_content + 窗口/区域换算。
跑法：.venv/Scripts/python.exe tests/suite_baijing_shop_verify_20261205.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from game_auto.runtime import baijing_shop as shop


class DummyLogger:
    def info(self, *a, **k): pass
    def warning(self, *a, **k): pass
    def debug(self, *a, **k): pass


OCR_FRAME = []


def fake_ocr_window_content(logger, hwnd=None, region=None, engine=None):
    return list(OCR_FRAME)


def fake_abs_region(hwnd, frac):
    if tuple(frac) == tuple(shop.CLUB_CURRENCY_REGION):
        return (1400, 0, 500, 70)
    return None


def fake_window_region(hwnd):
    return (0, 0, 1920, 1080)


def set_frame(results):
    OCR_FRAME[:] = results


def frame(currency=(), remaining=None, sold=False, extra=()):
    """构造一帧 OCR：顶栏货币 + 目标卡剩余件数 / 已购标记。"""
    out = []
    for x, text in currency:
        out.append({"text": text, "center": (x, 30), "confidence": 0.99})
    if remaining is not None:
        out.append({"text": f"剩余{remaining}件", "center": (900, 600), "confidence": 0.99})
    if sold:
        out.append({"text": "已购买", "center": (900, 600), "confidence": 0.99})
    out.extend(extra)
    return out


def main():
    shop.ocr_window_content = fake_ocr_window_content
    shop._abs_region = fake_abs_region
    shop._window_region = fake_window_region
    logger = DummyLogger()
    target = {"name": "茶憩通用邀请函", "center": (900, 700), "text": "30"}
    ok = True

    def check(label, cond):
        nonlocal ok
        print(("PASS" if cond else "FAIL"), label)
        ok = ok and cond

    # 1) 数值解析：千分位/货币符号可读，含字母（OCR 把 0 读成 O）不猜
    check("'95,210' → 95210", shop._parse_shop_int("95,210") == 95210)
    check("带货币符号 648 → 648", shop._parse_shop_int("¥648") == 648)
    check("'95,21O' 不解析", shop._parse_shop_int("95,21O") is None)
    check("'免费' 不解析", shop._parse_shop_int("免费") is None)

    # 2) 状态读取：只认顶栏带内数字 + 目标卡附近的「剩余N件」
    set_frame(
        frame(
            currency=((1500, "95,210"), (1800, "64"), (1880, "客服")),
            remaining=10,
            extra=[{"text": "剩余3件", "center": (1500, 600), "confidence": 0.99},
                   {"text": "95,21O", "center": (1600, 40), "confidence": 0.9}],
        )
    )
    st = shop._read_shop_state(logger, 1, target)
    check("货币按 x 排序 = [95210, 64]", st["currency"] == [95210, 64])
    check("剩余取目标卡附近 = 10（远处 3 件被排除）", st["remaining"] == 10)
    check("未误判已购", st["sold"] is False)

    before = {"currency": [95210, 64], "remaining": 10, "sold": False}

    # 3) 货币扣减（30 ≥ 30*0.9）
    set_frame(frame(currency=((1500, "95,180"), (1800, "64")), remaining=10))
    check("货币差值 → currency", shop._verify_purchase(logger, 1, target, before) == "currency")

    # 4) 货币没变、剩余 10→9
    set_frame(frame(currency=((1500, "95,210"), (1800, "64")), remaining=9))
    check("剩余减少 → remaining", shop._verify_purchase(logger, 1, target, before) == "remaining")

    # 5) 货币/剩余不变、卡片出现「已购买」
    set_frame(frame(currency=((1500, "95,210"), (1800, "64")), remaining=10, sold=True))
    check("卡片变已购 → sold_out", shop._verify_purchase(logger, 1, target, before) == "sold_out")

    # 6) 什么都没变 → 校验失败（不能算成交）
    set_frame(frame(currency=((1500, "95,210"), (1800, "64")), remaining=10))
    check("无变化 → 空", shop._verify_purchase(logger, 1, target, before) == "")

    # 7) 免费商品不按金额算，任何扣减都认
    free_target = {"name": "免费礼包", "center": (900, 700), "text": "免费"}
    set_frame(frame(currency=((1500, "95,209"), (1800, "64")), remaining=10))
    check("免费商品货币减 1 → currency",
          shop._verify_purchase(logger, 1, free_target, before) == "currency")

    # 8) OCR 少读一格货币时槽位会错位：不许跨槽位配对造出假成交（此时应交给剩余件数兜底）
    set_frame(frame(currency=((1500, "95,180"),), remaining=10))
    check("货币 token 数不一致 → 不硬配对",
          shop._verify_purchase(logger, 1, target, before) == "")

    # 9) 本来就是已购（before.sold=True）不重复认成新成交
    sold_before = {"currency": [95210, 64], "remaining": 10, "sold": True}
    set_frame(frame(currency=((1500, "95,210"), (1800, "64")), remaining=10, sold=True))
    check("before 已购 → 不算成交", shop._verify_purchase(logger, 1, target, sold_before) == "")

    print("\nALL PASS" if ok else "\nHAS FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
