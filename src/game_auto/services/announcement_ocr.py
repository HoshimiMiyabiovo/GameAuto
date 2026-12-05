# -*- coding: utf-8 -*-
"""公告长图 OCR 兜底（services 层专用，独立于 runtime 的 onnxocr v6 实时引擎）。

口径（2026-12-05 拍板）：
- runtime 流程点击判定用 onnxocr PP-OCRv6（CUDA，模型 data/models/onnx_ocr），
  对精度敏感；公告 OCR 是离线文本提取，用 rapidocr_onnxruntime（纯 CPU、
  自含模型、不占显存不与游戏冲突），两者互不影响。RapidOCR「下线」口径
  只针对 runtime 实时识别链，公告提取是新增场景。
- 引擎惰性构建 + 进程内单例；未安装/初始化失败一律返回空文本（调用方
  跳过该图），绝不让 OCR 故障拖垮活动抓取主链路。
- 长图先降采样（长边 ≤2400px）再识别：公告时间是大字，缩放不影响命中，
  实测 6.7MB 原图 det+rec ~14s，降采样后明显更快。
"""

import io
import logging
import threading
from typing import Optional

logger = logging.getLogger("GameAutomation.GameActivities")

# 长图降采样上限（长边像素）。鸣潮全平台活动长图原始 6.7MB/数千像素，
# 时间文字都是大号字，缩到 2400 后识别不受影响且耗时显著下降。
_MAX_SIDE = 2400

_LOCK = threading.Lock()
_ENGINE = None   # RapidOCR 实例（_STATE 为 True 时有效）
_STATE: Optional[bool] = None  # None=未尝试 / True=可用 / False=不可用


def _get_engine():
    """惰性构建 RapidOCR 引擎；不可用返回 None（状态被缓存，不重复尝试）。"""
    global _ENGINE, _STATE
    if _STATE is not None:
        return _ENGINE if _STATE else None
    with _LOCK:
        if _STATE is not None:
            return _ENGINE if _STATE else None
        try:
            from rapidocr_onnxruntime import RapidOCR

            _ENGINE = RapidOCR()
            _STATE = True
        except Exception as exc:  # noqa: BLE001 - 未安装/模型缺失都走这里
            logger.warning("[Activities] 公告 OCR 引擎不可用（%s），跳过长图识别", exc)
            _ENGINE = None
            _STATE = False
        return _ENGINE if _STATE else None


def ocr_available() -> bool:
    """OCR 引擎是否可用（首次调用会触发构建）。"""
    return _get_engine() is not None


def ocr_image_text(data: bytes) -> str:
    """单图 OCR，返回按行拼接的文本；引擎不可用/失败/空图返回空串。

    输入是图片原始字节（http 响应 content）。降采样经 PIL 转 PNG 后
    交引擎（bytes 入参路径已被实测验证）。
    """
    engine = _get_engine()
    if engine is None:
        return ""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = img.size
        if max(w, h) > _MAX_SIDE:
            scale = _MAX_SIDE / float(max(w, h))
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        result, _elapse = engine(buf.getvalue())
        lines = []
        for item in (result or []):
            if isinstance(item, (list, tuple)) and len(item) > 1:
                text = str(item[1]).strip()
                if text:
                    lines.append(text)
        return "\n".join(lines)
    except Exception as exc:  # noqa: BLE001 - 单图失败不影响其余
        logger.debug("[Activities] 公告 OCR 单图失败: %s", exc)
        return ""
