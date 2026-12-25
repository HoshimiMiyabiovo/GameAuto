# -*- coding: utf-8 -*-
"""高精度 OCR 的 onnxocr 实现（vendored PP-OCRv6，CUDA）。

与 rapidocr 引擎只差调用约定：``_ocr_scan`` 需要 ``(结果, 耗时)``，结果是
``[[box, text, score], ...]``；``ONNXPaddleOcr.ocr`` 返回 ``[[[box,(text,score)],...]]``。

2026-11-07 实测（RTX 5070，XM 10px 日志面板，窗口 901×610）：v6 全窗命中
「[14:50:22]：游戏数据加载完毕！」。输入保持 RGB：同图 RGB 的「Unity / 账号：」
比 BGR（"Uni ty" / "à"）干净。v5/v4/v3 与 RapidOCR 已于 11-07 全部下线。
"""

import logging
import os
import time
from typing import Optional, Tuple

import numpy as np

from ..settings.paths import BASE_DIR

_LOGGER = logging.getLogger("GameAutomation")

# CUDA EP 会把整套 cublas/cuDNN（约 2.2G DLL 映射）载入 GUI 进程，
# 默认关闭，只在 GAMEAUTO_OCR_CUDA=1 时启用。
_USE_CUDA_OCR = os.environ.get("GAMEAUTO_OCR_CUDA", "0") == "1"


def _ensure_nvidia_cuda_dlls(force: bool = False) -> None:
    """将 site-packages/nvidia/<pkg>/{bin,lib} 注册到 DLL 搜索目录与 PATH 前置位。"""
    if not _USE_CUDA_OCR and not force:
        return
    try:
        sp = os.path.dirname(os.path.dirname(np.__file__))  # .../site-packages
        base = os.path.join(sp, "nvidia")
    except Exception:
        return
    if not os.path.isdir(base):
        return
    extra = []
    for root, _dirs, _files in os.walk(base):
        for sub in ("bin", "lib"):
            p = os.path.join(root, sub)
            if os.path.isdir(p) and any(f.lower().endswith(".dll") for f in os.listdir(p)):
                try:
                    os.add_dll_directory(p)
                except Exception as exc:
                    _LOGGER.debug("[OCR] 注册 CUDA DLL 目录失败 %s: %s", p, exc)
                extra.append(p)
    if extra:
        existing = os.environ.get("PATH", "")
        seen, ordered = set(), []
        for p in extra + existing.split(";"):
            if p and p not in seen:
                seen.add(p)
                ordered.append(p)
        os.environ["PATH"] = ";".join(ordered)

ONNXOCR_MODELS_DIR = BASE_DIR / "data" / "models" / "onnx_ocr"
_MODEL_SETS = ("v6",)


class OnnxOcrEngine:
    """把 ONNXPaddleOcr 适配成 ``_ocr_scan`` 认的 engine。"""

    def __init__(self, ocr, backend: str):
        self._ocr = ocr
        self.backend = backend

    def providers(self) -> dict:
        try:
            return {
                "det": self._ocr.text_detector.det_onnx_session.get_providers(),
                "rec": self._ocr.text_recognizer.rec_onnx_session.get_providers(),
            }
        except Exception as exc:
            return {"error": str(exc)}

    def __call__(self, img):
        if not isinstance(img, np.ndarray):
            img = np.asarray(img)
        t0 = time.perf_counter()
        out = self._ocr.ocr(img, det=True, rec=True, cls=False)
        elapsed = time.perf_counter() - t0
        results = []
        for box, (text, score) in (out[0] if out else []):
            results.append([[[float(x), float(y)] for x, y in box], text, float(score)])
        return results, [elapsed]

    def recognize(self, img) -> Optional[Tuple[str, float]]:
        """免检测单行识别：把整张图当一行文字识别，返回 (text, score) 或 None。

        检测头会因装饰遮挡/并框丢掉首字（2026-12-17 逆水寒点赞按钮实帧：
        `已赞` 首字被金色徽章压住时全窗只剩 `赞167.6万|详情`）；调用方把按钮
        文字行裁出来后走这里，识别头仍能读回 `已赞`。只做识别不做检测，
        裁图由调用方负责。
        """
        if not isinstance(img, np.ndarray):
            if hasattr(img, "convert"):
                img = img.convert("RGB")
            img = np.asarray(img)
        out = self._ocr.ocr(img, det=False, rec=True, cls=False)
        best: Optional[Tuple[str, float]] = None
        for entry in out or []:
            if not isinstance(entry, (list, tuple)):
                continue
            for cand in entry:
                if not isinstance(cand, (list, tuple)) or len(cand) < 2:
                    continue
                try:
                    text, score = str(cand[0]), float(cand[1])
                except (TypeError, ValueError):
                    continue
                if best is None or score > best[1]:
                    best = (text, score)
        return best


def build_onnxocr_engine(
    model_set: str, logger: Optional[logging.Logger] = None
) -> Optional[OnnxOcrEngine]:
    """构造 onnxocr 高精度引擎；模型缺失或初始化失败返回 None（调用方回退）。"""
    lg = logger or logging.getLogger("GameAutomation")
    if model_set not in _MODEL_SETS:
        return None
    model_dir = ONNXOCR_MODELS_DIR / f"ppocr{model_set}"
    required = ("det.onnx", "rec.onnx", f"ppocr{model_set}_dict.txt")
    missing = [name for name in required if not (model_dir / name).is_file()]
    if missing:
        lg.info(f"[OCR] onnxocr {model_set} 不可用（{model_dir} 缺 {missing}）")
        return None

    # 2026-11-18 实锤：首次 OCR 冷加载曾卡 22 分钟（22:30:47 进步骤 → 22:52:53 才
    # 创建 ONNX session），历史同机只要 3-6s。当时没有阶段日志，无法区分是 DLL 搜索
    # 路径注册、onnxruntime 导入还是 session 构建慢；这里按阶段打点，下次直接定位。
    t0 = time.perf_counter()
    t = t0
    _ensure_nvidia_cuda_dlls(force=True)
    lg.info("[OCR] CUDA DLL 搜索路径注册完成: %.2fs", time.perf_counter() - t)

    t = time.perf_counter()
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr
    lg.info("[OCR] onnxocr/onnxruntime 首次导入完成: %.2fs", time.perf_counter() - t)

    # ocr_model_name 触发 fork 的 v6 调参：det 960/max、box_thresh 0.45、
    # rec 3,48,320、v6 专用字典；模型路径由 vendored 模型根（data/models/onnx_ocr）解析。
    t = time.perf_counter()
    ocr = ONNXPaddleOcr(use_gpu=True, ocr_model_name="ppocrv6", use_angle_cls=False)
    lg.info("[OCR] ONNX session 构建完成: %.2fs", time.perf_counter() - t)

    eng = OnnxOcrEngine(ocr, backend=f"onnxocr_{model_set}")
    lg.info(
        f"[OCR] onnxocr {model_set} 高精度引擎已加载，EP={eng.providers()}"
        f"（总耗时 {time.perf_counter() - t0:.2f}s）"
    )
    return eng
