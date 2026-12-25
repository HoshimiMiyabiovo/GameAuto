"""OCR 文本归一化唯一实现（OCR 铁律的代码落点，2026-12-15 收敛）。

背景：`_norm_text` 曾在 astudio/dumate/lingxi/raccoon 四份逐字相同，
codearts 多 `strip(_EDGE_SYMBOLS)`、script_checklist 用 `rstrip(".…")`、
nshm_launcher 去间隔点、`ocr_click_tester._normalize_text` 只去空白+小写——
同一帧 OCR 文本在不同流程里归一化结果不一致，铁律只写在文档没落成单点。
本模块是唯一定义，各模块 `_norm_text` / `_normalize_text` 只做别名或转发
（保留模块级名字，既有调用与套件打桩点不变）。

口径（取各旧实现的并集，只会更宽容、不改变中文匹配结果）：
- 去掉全部空白（含全角空格/换行）与中文间隔点 `·•・`（OCR 会把「闯·荡江湖」
  稳定拆出间隔点，2026-12-08 逆水寒实锤）；
- 去掉省略号 `…`（OCR 行尾截断，2026-11-08 XM 实锤）；
- 去掉首尾装饰符号 `·•●○>›»→✓×` 与首尾句点 `.．`（列表圆点/箭头/截断句号）；
  数字中间的小数点保留，不破坏价格/版本号解析；
- 转小写（英文标签匹配大小写不敏感，如 "Uni ty" → "unity"）。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence

# 首尾装饰符（旧 codearts_claim 的 _EDGE_SYMBOLS，原样保留并补上句点）。
_EDGE_SYMBOLS = "·•●○>›»→✓×"
_EDGE_STRIP = _EDGE_SYMBOLS + ".．"
# OCR 稳定拆字：空白（含全角空格）与词内间隔点。
_STRIP_ANYWHERE_RE = re.compile(r"[\s\u3000·•・]+")


def normalize_ocr_text(text: Any) -> str:
    """OCR 文本归一化（纯函数，无重量级依赖）。

    所有拿 OCR 文本做子串/精确匹配或去重键的调用方统一走这里；不要再在
    单个模块里另写一份 `_norm_text`。None/空串返回 ""。
    """
    raw = _STRIP_ANYWHERE_RE.sub("", str(text or ""))
    raw = raw.replace("…", "").lower()
    return raw.strip(_EDGE_STRIP)


def extract_ocr_texts(results: Sequence[Dict[str, Any]], min_conf: float = 0.5) -> List[str]:
    """按置信度过滤 OCR 项并提取归一化非空文本列表（纯函数）。"""
    out: List[str] = []
    for item in results or []:
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < min_conf:
            continue
        text = normalize_ocr_text(str(item.get("text") or ""))
        if text:
            out.append(text)
    return out
