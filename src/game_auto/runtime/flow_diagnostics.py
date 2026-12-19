"""自动化失败诊断记录（2026-10-18 新增）。

解决的问题：以前"步骤没匹配上 / 任务失败"只落 `logs/auto_runner.log` 的 warning
自由文本，既没有截图，也没法跨天按流程/步骤聚合统计，事后想复盘只能全文 grep 日志。

这里提供一站式失败取证：
    record_failure(logger, flow_key, step, error, hwnd=..., game_key=..., ...)
        ├─ 抓失败当刻的窗口截图 → artifacts/flow_failures/{时间}_{流程}_{步骤}.jpg
        ├─ 抓当帧 OCR 文本（可传已有结果，省一次识别开销）
        ├─ 写 workflow.sqlite3 的 flow_failures 表（结构化，可查询/聚合）
        └─ 顺手按 mtime 清理过期截图

三条铁律：
1. **永不抛异常**：诊断失败绝不能反过来搞崩正在跑的任务（调用点在失败分支里）。
2. **不重复识别**：调用方若已经有当帧 OCR 结果，务必传 `ocr_results` 复用，
   一次失败重试动辄几秒，别为了记录再花 1~2s 跑一遍 RapidOCR。
3. **写库走 WAL 的 WorkflowDB**，与 GUI 多视图并发读不互斥（见 storage/workflow_db.py）。

另有一条 2026-11-22 补的口径：**测试进程不取证**（见 is_test_process）。
套件用 hwnd=1/1234 之类的假句柄调流程，截图必然取不到，写进生产库就是
"只有一行没有截图的失败"，把日报的失败卡片和聚合统计全带歪——复盘当时
的原话是"这是什么情况，也不留证据"。
"""

import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from ..settings.paths import (
    FLOW_FAILURE_DIR,
    FLOW_FAILURE_KEEP_DAYS,
    WOOL_SUCCESS_DIR,
    WORKFLOW_DB_PATH,
    is_production_data_path,
    is_test_process,  # noqa: F401  - 对外仍从本模块导入（既有调用/套件）
)
from ..services.file_ownership import ensure_owner_full_control
from .flow_config_schema import (
    WOOL_CLAIM_VERIFY_ACTIONS,
    WOOL_FLOW_KEYS,
    wool_required_verify_indices,
)

# 截图压缩参数（2026-11-07 从 960 提到 1920 原生分辨率：960 半幅会把小字面板
# 压到 5px，人眼都看不清，事后放大复核全靠原生细节；单张全屏 JPEG 约 150~300KB，
# flow_failures 本就 14 天滚动清理，空间可承受。窗口取证的窗口矩形常小于全屏，
# 不受此上限影响）
EVIDENCE_MAX_WIDTH = 1920
EVIDENCE_JPEG_QUALITY = 72
# 取证标注的 OCR 条数上限（2026-11-07 从 15 提到 200：RapidOCR 按阅读顺序
# 从上到下返回，[:15] 会把中下部内容整块截掉——XM 取证只标出顶部条带、
# 中下部"看起来全没识别"，实际是截断假象。200 张标注图依旧轻量）
DEFAULT_OCR_SAMPLE = 200
# 文件名里的非法字符
_UNSAFE_CHARS = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff._-]+")

_logger = logging.getLogger("GameAutomation.Diagnostics")
_prune_lock = None
_last_prune_ts = 0.0


# is_test_process 的实现搬到 settings/paths（runtime / services / storage 共用），
# 这里保留同名导入，历史调用方（tests 等）import 路径不变。

def _safe_tag(text: str, limit: int = 24) -> str:
    tag = _UNSAFE_CHARS.sub("_", str(text or "").strip())
    return (tag[:limit] or "unknown").strip("_")


def _load_font(size: int):
    """加载支持中文的字体（找不到就退回 PIL 默认字体，绝不抛异常）。"""
    try:
        from PIL import ImageFont
    except Exception:
        return None
    for path in (
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ):
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        from PIL import ImageFont

        return ImageFont.load_default()
    except Exception:
        return None


def _annotate_ocr_overlay(img, results: List[Dict[str, Any]], title: str, scale: float = 1.0):
    """把 OCR 框画在截图上、编号+图例放在下方扩展区，返回新图（失败返回 None）。

    2026-11-03 加：失败证据只有一张干净截图时，事后还得对着 ocr_texts 的
    坐标脑补“哪个框是哪个字”。这里直接把识别框画上去。

    为什么不把文字标签直接贴在框上（第一版就是那样，验收不过）：
    游戏界面文字密集，标签必然和原生文字/相邻标签糊在一起，还会跑出画面。
    改成“框内标号 + 图下方图例列表”，框不遮挡正文，图例可查全文和置信度。
    坐标按 scale 缩放到已压缩的截图尺寸（OCR 结果是原始窗口分辨率）。
    """
    try:
        from PIL import Image, ImageDraw

        base = img.convert("RGBA")
        draw = ImageDraw.Draw(base, "RGBA")
        small = _load_font(max(10, int(base.width * 0.0125)))
        badge_font = _load_font(max(9, int(base.width * 0.011)))

        items: List[Tuple[int, str, float]] = []
        for idx, r in enumerate(results or [], 1):
            try:
                text = str(r.get("text") or "").strip()
                conf = float(r.get("confidence") or 0.0)
                box = r.get("box")
                if box and len(box) >= 4:
                    x1, y1, x2, y2 = (int(float(v) * scale) for v in list(box)[:4])
                else:
                    center = r.get("center") or (0, 0)
                    cx, cy = int(float(center[0]) * scale), int(float(center[1]) * scale)
                    x1, y1, x2, y2 = cx - 4, cy - 4, cx + 4, cy + 4
                if x2 <= x1 or y2 <= y1:
                    continue
                draw.rectangle((x1, y1, x2, y2), outline=(0, 200, 255), width=2)
                # 框左上角小徽标写序号：不压住框内文字，也不占用画面其它区域
                num = str(idx)
                bw = 8 + len(num) * max(5, int(base.width * 0.006))
                bx = max(0, min(x1, base.width - bw))
                by = max(0, y1 - 14)
                draw.rectangle((bx, by, bx + bw, by + 13), fill=(0, 0, 0, 205))
                if badge_font:
                    draw.text((bx + 3, by + 1), num, fill=(0, 255, 180), font=badge_font)
                items.append((idx, text, conf))
            except Exception:
                continue

        if not items:
            return base.convert("RGB")
        # 图例区贴在原图下方（不遮挡游戏画面），每行两条
        cols = 2
        rows = (len(items) + cols - 1) // cols
        line_h = max(13, int(base.width * 0.017))
        title_h = max(16, int(base.width * 0.019))
        legend_h = 4 + title_h + rows * line_h + 4
        canvas = Image.new("RGBA", (base.width, base.height + legend_h), (18, 18, 22, 255))
        canvas.paste(base, (0, 0))
        ld = ImageDraw.Draw(canvas)
        head_font = _load_font(max(11, int(base.width * 0.0135)))
        if head_font:
            # 标题画在图例区顶部（base.height + 4），别压到游戏画面上
            ld.text((6, base.height + 4), title[:120], fill=(235, 240, 245), font=head_font)
        if small:
            col_w = base.width // cols
            for i, (idx, text, conf) in enumerate(items):
                c, r = divmod(i, rows)
                x = 8 + c * col_w
                y = base.height + 4 + title_h + r * line_h
                label = f"{idx}. {text} ({conf:.2f})"
                ld.text((x, y), label[:38], fill=(190, 220, 245), font=small)
        return canvas.convert("RGB")
    except Exception as exc:
        _logger.debug("[诊断] OCR 标注图生成失败: %s", exc)
        return None


def annotate_ocr_overlay(img, results: List[Dict[str, Any]], title: str, scale: float = 1.0):
    """公共入口：给截图叠加 OCR 框 + 编号 + 图例（月商店证据图等复用）。

    实现在 `_annotate_ocr_overlay`，这里只做转发，避免外部直接依赖私有函数。
    """
    return _annotate_ocr_overlay(img, results, title, scale=scale)


def capture_failure_image(
    logger: logging.Logger,
    hwnd=None,
    tag: str = "",
    ocr_results: Optional[List[Dict[str, Any]]] = None,
    out_dir=None,
    name_stem: str = "",
) -> Tuple[str, str]:
    """抓窗口截图压缩落盘，返回 (原图名, OCR 标注图名)；失败返回 ("", "")。

    传了 ocr_results 时额外生成 `*_ocr.jpg`：把识别框 + 文字 + 置信度画在
    截图上，事后不用再对着坐标表脑补。标注失败不影响原图。

    `out_dir` / `name_stem`（2026-12-13 加）：成功取证复用同一套截图逻辑时，
    指定目标目录与固定文件名主干（`<日期>_<流程>_<步骤>`）；不传保持原行为
    （FLOW_FAILURE_DIR + 时间戳命名），历史调用点无需改动。
    """
    try:
        from PIL import Image
        from .ocr_click_tester import grab_screen

        if hwnd:
            import win32gui

            try:
                left, top, right, bottom = win32gui.GetWindowRect(int(hwnd))
                # grab_screen 的 region 约定是 (left, top, width, height)，而
                # GetWindowRect 给的是 (left, top, right, bottom)：原样透传会把右下角
                # 坐标当成宽高，裁出一块错位放大到屏幕边缘的区域（2026-12-07 鸣潮版本
                # 商店取证图 1614x908，实为屏幕 (306,124)-(1920,1032)，而锚窗口只有
                # 1308x784——截图看着"游戏一切正常"，把人全带偏到采集通道上）。
                region = (
                    (left, top, right - left, bottom - top)
                    if right > left and bottom > top
                    else None
                )
            except Exception:
                region = None
            if not region:
                # 目标窗口已关/最小化时**不要**退化成全屏截图：会把用户桌面存进证据目录
                _logger.debug("[诊断] 窗口 %s 取不到区域，跳过截图", hwnd)
                return "", ""
        else:
            region = None
        img = grab_screen(region=region) if region else grab_screen()
        w, h = img.size
        scale = 1.0
        if w > EVIDENCE_MAX_WIDTH:
            scale = EVIDENCE_MAX_WIDTH / w
            img = img.resize(
                (EVIDENCE_MAX_WIDTH, max(1, int(h * EVIDENCE_MAX_WIDTH / w))), Image.LANCZOS
            )
        if img.mode != "RGB":
            img = img.convert("RGB")
        target_dir = out_dir or FLOW_FAILURE_DIR
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        stem = (name_stem or "").strip() or f"{stamp}_{_safe_tag(tag)}"
        name = f"{stem}.jpg"
        path = target_dir / name
        img.save(str(path), "JPEG", quality=EVIDENCE_JPEG_QUALITY, optimize=True)
        ensure_owner_full_control(path)

        annotated_name = ""
        if ocr_results:
            title = f"{tag or 'failure'} · {len(ocr_results)} 个文本区域 · {stamp}"
            annotated = _annotate_ocr_overlay(img, ocr_results, title, scale=scale)
            if annotated is not None:
                ann_name = f"{stem}_ocr.jpg"
                annotated.save(
                    str(target_dir / ann_name), "JPEG",
                    quality=EVIDENCE_JPEG_QUALITY, optimize=True,
                )
                ensure_owner_full_control(target_dir / ann_name)
                annotated_name = ann_name
        return name, annotated_name
    except Exception as exc:
        _logger.debug("[诊断] 失败截图抓取异常: %s", exc)
        return "", ""


# ── 薅羊毛「成功」取证（2026-12-13）───────────────────────────────────
# 背景：失败有 record_failure 截图，成功只有一行 `领取核验通过: ...` 日志。
# 12-13 小浣熊给出「点击后显示处理中→按已受理处理」这种自证后，光凭日志
# 已经不能证明"领到了"；结论证据必须落到画面上。

def wool_success_stem(date_str: str, flow_key: str, step_name: str) -> str:
    """成功取证文件名主干（纯函数）：`<日期>_<流程>_<步骤>`。

    同名同日会覆盖（同一步骤一天只保留最新一次成功的画面）；日期传
    `YYYYMMDD`，非法字符统一压成下划线。
    """
    day = _safe_tag(date_str, limit=10)
    flow = _safe_tag(flow_key, limit=16).upper()
    step = _safe_tag(step_name, limit=20)
    return f"{day}_{flow}_{step}"


def should_capture_wool_success(
    flow_key: str,
    action: str,
    step_index: Optional[int] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> bool:
    """这一步成功后要不要落帧：只认薅羊毛的「结束判定」步骤。

    两道闸：
    1. `wool_open_close_app` 一律不落——那一步只证明客户端被拉起/关闭，
       画面里没有任何"已领取"信息，存下来只是垃圾文件；
    2. 传了 `step_index` + `cfg` 时，只认 `wool_required_verify_indices()`
       算出来的终验步（schema 里 wait_template / wait_for_log 也在这张动作表里，
       不按索引收窄会把"等待主界面"这种过场步骤也截图）。
    """
    key = str(flow_key or "").strip().upper()
    act = str(action or "").strip()
    if key not in WOOL_FLOW_KEYS or act == "wool_open_close_app":
        return False
    if act not in WOOL_CLAIM_VERIFY_ACTIONS:
        return False
    if step_index is not None and cfg is not None:
        try:
            return int(step_index) in wool_required_verify_indices(cfg, key)
        except Exception:  # noqa: BLE001 - 配置异常时退回动作口径
            return True
    return True


def capture_wool_success(
    logger: logging.Logger,
    hwnd,
    flow_key: str,
    step_name: str,
    ocr_results: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, List[str]]:
    """判成功时落一帧 + 当帧文字，返回 (图片绝对路径, 文本列表)；失败返回 ("", [])。

    绝不抛异常：取证失败不能反过来把已经判成功的流程搞崩。
    """
    try:
        results = ocr_results
        if results is None:
            results = _collect_ocr_results(logger, hwnd=hwnd)
        stem = wool_success_stem(time.strftime("%Y%m%d"), flow_key, step_name)
        name, _ann = capture_failure_image(
            logger,
            hwnd=hwnd,
            tag=stem,
            ocr_results=results,
            out_dir=WOOL_SUCCESS_DIR,
            name_stem=stem,
        )
        texts = [str((r or {}).get("text") or "").strip() for r in (results or [])]
        texts = [t for t in texts if t]
        if not name:
            return "", texts
        return str(WOOL_SUCCESS_DIR / name), texts
    except Exception as exc:  # noqa: BLE001 - 取证是旁路，失败只记 debug
        _logger.debug("[成功取证] 落帧异常: %s", exc)
        return "", []


def latest_failure_evidence(
    logger: logging.Logger,
    *,
    game_key: str = "",
    flow_key: str = "",
    since_ts: float = 0.0,
) -> Optional[Dict[str, Any]]:
    """取同轮已落库的带截图失败记录（供汇总行/兜底取证复用），永不抛异常。"""
    try:
        from ..storage.workflow_db import WorkflowDB

        return WorkflowDB(str(WORKFLOW_DB_PATH)).latest_flow_failure_with_image(
            since_ts=since_ts, game_key=game_key, flow_key=flow_key
        )
    except Exception as exc:  # noqa: BLE001 - 取证旁路查询失败不能影响主流程
        try:
            if logger is not None:
                logger.debug("[诊断] 查询同轮失败取证异常: %s", exc)
        except Exception:
            pass
        return None


def _collect_ocr_results(
    logger: logging.Logger, hwnd=None, limit: int = DEFAULT_OCR_SAMPLE
) -> List[Dict[str, Any]]:
    """取当帧 OCR 原始结果（带 box/center，供标注图画框）；无 hwnd 返回空列表。"""
    if not hwnd:
        return []
    try:
        from .ocr_click_tester import ocr_window_content

        return list(ocr_window_content(logger, hwnd=hwnd) or [])[:limit]
    except Exception as exc:
        _logger.debug("[诊断] 失败取证 OCR 异常: %s", exc)
        return []


def _results_to_sample(results: List[Dict[str, Any]]) -> List[str]:
    """把 OCR 原始结果压成 `文字(置信度)@x,y` 样本（写库用）。"""
    out: List[str] = []
    for r in results or []:
        try:
            text = str(r.get("text") or "").strip()
            conf = float(r.get("confidence") or 0.0)
            center = r.get("center") or (0, 0)
            out.append(f"{text}({conf:.2f})@{int(center[0])},{int(center[1])}")
        except Exception:
            continue
    return out


def collect_ocr_sample(
    logger: logging.Logger, hwnd=None, limit: int = DEFAULT_OCR_SAMPLE
) -> List[str]:
    """取当帧 OCR 文本样本（给不出 hwnd 时返回空列表，不做全屏识别）。"""
    return _results_to_sample(_collect_ocr_results(logger, hwnd=hwnd, limit=limit))


def _window_title(hwnd) -> str:
    if not hwnd:
        return ""
    try:
        import win32gui

        return str(win32gui.GetWindowText(int(hwnd)) or "")
    except Exception:
        return ""


def prune_old_failure_images(logger: logging.Logger, keep_days: int = FLOW_FAILURE_KEEP_DAYS) -> int:
    """按 mtime 删除过期失败截图，返回删除数量。"""
    global _last_prune_ts
    if not keep_days or keep_days <= 0:
        return 0
    # 同一进程内 10 分钟内最多清一次，避免每次失败都扫目录
    now = time.time()
    if now - _last_prune_ts < 600:
        return 0
    _last_prune_ts = now
    removed = 0
    try:
        if not FLOW_FAILURE_DIR.exists():
            return 0
        cutoff = now - keep_days * 86400
        for fp in FLOW_FAILURE_DIR.glob("*.jpg"):
            try:
                if fp.stat().st_mtime < cutoff:
                    fp.unlink()
                    removed += 1
            except Exception:
                continue
    except Exception as exc:
        _logger.debug("[诊断] 清理失败截图异常: %s", exc)
    return removed


def record_failure(
    logger: logging.Logger,
    flow_key: str,
    step: str,
    error: str,
    hwnd=None,
    game_key: str = "",
    retry_count: int = 0,
    ocr_results: Optional[List[Dict[str, Any]]] = None,
    ocr_sample: Optional[List[str]] = None,
    save_image: bool = True,
    extra: Optional[Dict[str, Any]] = None,
    reuse_evidence: Optional[Dict[str, Any]] = None,
) -> Optional[int]:
    """记录一次失败，返回 flow_failures.id（写库失败返回 None）。绝不抛异常。

    ocr_results: 调用方已有的当帧 OCR 结果（复用，别重复识别）。
    ocr_sample : 已整理好的文本样本（优先于 ocr_results）。
    reuse_evidence: 同轮已落库的带截图失败记录（`latest_failure_evidence` 的
        返回值）。传入且截图文件仍在时不再抓图/OCR，直接把那一张图与当帧文本
        挂到本条记录上——批次汇总失败落库时窗口已清，只能这样复用同轮证据。
    """
    try:
        if is_test_process() and is_production_data_path(WORKFLOW_DB_PATH):
            # 桩数据不进生产库（目标路径被套件改成 tmp 时放行——那是合法用法）。测试若想断言"取证有没有被调用"，请自行 patch
            # 本函数（tests 里的既成惯例：mock.patch.object(模块, "_record_failure")），
            # 不要靠写生产表来判断。
            try:
                if logger is not None:
                    logger.debug(
                        "[失败记录] 测试进程跳过取证（不写生产库）: %s/%s %s",
                        flow_key, step, str(error)[:80],
                    )
            except Exception:  # noqa: BLE001 - 日志设施自身失败
                # 这只是一条"测试进程跳过取证"的提示日志；logger 自身抛异常时
                # 再记录只会再次触发同一异常（递归），必须静默。
                pass
            return None
        reuse = dict(reuse_evidence or {})
        reuse_img = str(reuse.get("image_path") or "").strip()
        if reuse_img and not (FLOW_FAILURE_DIR / reuse_img).is_file():
            reuse_img = ""
        if reuse_img:
            # 复用同轮取证：窗口/进程此时可能已经不在，绝不能再抓图或跑 OCR
            results: List[Dict[str, Any]] = []
            sample = list(reuse.get("ocr_texts") or [])
            if not hwnd:
                hwnd = reuse.get("hwnd") or None
            image_name, ocr_image_name = reuse_img, ""
        else:
            # 一次取原始结果，同时用于文本样本和 OCR 标注图，避免重复识别
            results = (
                list(ocr_results)[:DEFAULT_OCR_SAMPLE]
                if ocr_results
                else _collect_ocr_results(logger, hwnd=hwnd)
            )
            sample = (
                list(ocr_sample)
                if ocr_sample
                else (list(reuse.get("ocr_texts") or []) or _results_to_sample(results))
            )

            image_name = ""
            ocr_image_name = ""
            if save_image:
                # 没有窗口句柄时也抓（capture_failure_image 内部 hwnd=None → 全屏）：
                # 2026-11-02 白荆「启动器『开始游戏』按钮未找到」就是卡在启动器阶段、
                # 还没有游戏窗口句柄，旧的 `and hwnd` 判定导致这条失败**完全没有截图**，
                # 事后无从判断启动器长什么样。启动器级失败只有全屏才看得见。
                # 注意：给了 hwnd 但窗口已关/最小化时，capture_failure_image 仍会返回空串
                # （不退化成全屏），避免把用户桌面存进证据目录。
                image_name, ocr_image_name = capture_failure_image(
                    logger, hwnd=hwnd, tag=f"{flow_key}_{step}", ocr_results=results
                )
        prune_old_failure_images(logger)

        now = time.time()
        extra_payload = dict(extra or {})
        if reuse_img:
            extra_payload.setdefault("evidence_ref", reuse.get("id"))
            extra_payload.setdefault("evidence_step", reuse.get("step") or "")
            extra_payload.setdefault("evidence_flow", reuse.get("flow_key") or "")
        # 标注图作为对外证据（打开就能看到识别框）；原图留在 extra 里可回退
        image_field = ocr_image_name or image_name
        if ocr_image_name:
            extra_payload["raw_image"] = image_name
        window_title = (
            str(reuse.get("window_title") or "")
            if reuse_img
            else _window_title(hwnd)
        )
        record = {
            "ts": now,
            "date_key": time.strftime("%Y-%m-%d", time.localtime(now)),
            "flow_key": str(flow_key or ""),
            "game_key": str(game_key or ""),
            "step": str(step or ""),
            "error": str(error or "")[:1000],
            "retry_count": int(retry_count or 0),
            "hwnd": int(hwnd or 0),
            "window_title": window_title[:200],
            "image_path": image_field,
            "ocr_texts": sample,
            "extra": extra_payload,
        }
        from ..storage.workflow_db import WorkflowDB

        row_id = WorkflowDB(str(WORKFLOW_DB_PATH)).record_flow_failure(record)
        # 日志上报是锦上添花：即便 logger 本身炸了也不能把已写库的 id 吞掉
        try:
            if logger is not None:
                raw_hint = f" 原图={image_name}" if ocr_image_name else ""
                logger.warning(
                    '[失败记录] #%s %s/%s: %s 截图=%s%s（artifacts/flow_failures/）',
                    row_id,
                    flow_key,
                    step,
                    str(error)[:120],
                    image_field or '无',
                    raw_hint,
                )
        except Exception:
            # 失败取证自身的日志写入失败不能再写日志，避免递归
            pass
        return row_id
    except Exception as exc:
        try:
            if logger is not None:
                logger.debug('[失败记录] 记录失败（已忽略）: %s', exc)
        except Exception:
            # logger 本身抛异常时绝不能再记录，避免递归
            pass
        return None


def purge_old_records(logger: logging.Logger, keep_days: int = 30) -> int:
    """清理过期失败记录（截图由 prune_old_failure_images 负责）。"""
    try:
        from ..storage.workflow_db import WorkflowDB

        removed = WorkflowDB(str(WORKFLOW_DB_PATH)).purge_old_flow_failures(keep_days)
        if removed and logger is not None:
            logger.info('[诊断] 清理过期失败记录 %s 条', removed)
        return removed
    except Exception as exc:
        _logger.debug("[诊断] 清理失败记录异常: %s", exc)
        return 0


def format_failure_report(
    summary: List[Dict[str, Any]], recent: Optional[List[Dict[str, Any]]] = None, days: int = 7
) -> str:
    """把聚合结果渲染成给人看的 markdown（tools/flow_failure_report.py 复用）。"""
    lines = [f"# 自动化失败分析（最近 {days} 天）", ""]
    if not summary:
        lines.append("最近无失败记录 ✅")
        return "\n".join(lines)
    lines.append("## 按流程/步骤聚合（次数越多越该优先优化）")
    lines.append("")
    lines.append("| 次数 | 流程 | 步骤 | 最近一次 | 证据截图 | 样例错误 |")
    lines.append("|---|---|---|---|---|---|")
    for row in summary:
        ts = row.get("last_ts") or 0
        when = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "-"
        err = str(row.get("sample_error") or "").replace("\n", " ")[:60]
        lines.append(
            f"| {row.get('fail_count')} | {row.get('flow_key') or '-'} | {row.get('step') or '-'} "
            f"| {when} | {'有' if row.get('has_image') else '无'} | {err} |"
        )
    if recent:
        lines += ["", "## 最近明细", ""]
        for r in recent[:15]:
            when = time.strftime("%m-%d %H:%M:%S", time.localtime(r.get("ts") or 0))
            img = r.get("image_path") or ""
            img_md = f"artifacts/flow_failures/{img}" if img else "-"
            texts = (r.get("ocr_texts") or [])[:6]
            lines.append(
                f"- `{when}` **{r.get('flow_key')}** / {r.get('step')}: "
                f"{str(r.get('error') or '')[:100]}\n  - 截图: {img_md}"
            )
            if texts:
                lines.append("  - 当帧文字: " + " ｜ ".join(texts))
    return "\n".join(lines)


def _json_default(obj: Any) -> Any:  # pragma: no cover - 报告脚本用
    if isinstance(obj, (bytes, bytearray)):
        return obj.decode("utf-8", "replace")
    return str(obj)


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=_json_default)
