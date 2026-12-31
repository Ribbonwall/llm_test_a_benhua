"""Serial, crop-only VLM transcription and optional teaching after local layout OCR."""

import hashlib
import io
import math
import os
import time
from copy import deepcopy

from PIL import Image, ImageOps

import enrich
import parser_core as core
from result_contract import validate_result

MAX_QUESTIONS = 12


def _gap_seconds() -> float:
    message = "VLM_HYBRID_GAP_SECONDS 必须是 0 到 30 之间的有限秒数（含边界）。"
    try:
        gap = float(os.getenv("VLM_HYBRID_GAP_SECONDS", "0"))
    except ValueError:
        raise ValueError(message) from None
    if not 0 <= gap <= 30:
        raise ValueError(message)
    return gap


def _page(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as image:
        if image.width * image.height > 40_000_000 or getattr(image, "is_animated", False):
            raise ValueError
        return ImageOps.exif_transpose(image)


def _pixels(box: list, size: tuple[int, int]) -> tuple[int, int, int, int]:
    x, y, r, b = box
    w, h = size
    return math.floor(x * w / 1000), math.floor(y * h / 1000), math.ceil(r * w / 1000), math.ceil(b * h / 1000)


def _crop(page: Image.Image, bounds: tuple[int, int, int, int]) -> bytes:
    # Use a fresh canvas: source EXIF (including a possible page thumbnail) stays local.
    region = page.crop(bounds).convert("RGBA")
    canvas = Image.new("RGB", region.size, "white")
    canvas.paste(region, mask=region.getchannel("A"))
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def _target(question: dict, size: tuple[int, int], bounds: tuple[int, int, int, int]) -> dict:
    x, y, r, b = question["bbox"]
    w, h = size
    left, top, right, bottom = bounds
    figures = question.get("figures", [])
    if not isinstance(figures, list) or len(figures) > 64:
        raise ValueError
    local = []
    for figure in figures:
        if not isinstance(figure, dict):
            raise ValueError
        x1, y1, x2, y2 = core._bbox(figure.get("bbox"))
        if not (x <= x1 < x2 <= r and y <= y1 < y2 <= b):
            raise ValueError  # Never clip a possibly foreign figure into this question.
        # Normalize relative to the actual outward-rounded pixel edges, not the nominal box.
        box = [(x1 * w - left * 1000) / (right - left), (y1 * h - top * 1000) / (bottom - top),
               (x2 * w - left * 1000) / (right - left), (y2 * h - top * 1000) / (bottom - top)]
        local.append({"bbox": core._bbox(box), "caption": figure.get("caption", "")})
    return dict(question_id=question["question_id"], order=1, stem=question["stem"],
                options=question["options"].copy(), figures=local)


def _record(question: dict, status: str, notice: str, meta: dict | None = None) -> None:
    source = "vlm" if status in ("ok", "review") else "paddle"
    question["transcription"] = dict(source=source, status=status, notice=notice, meta=meta)


def _call(calls: list, stage: str, order: int, func, *args, **kwargs) -> dict:
    try:
        row = func(*args, **kwargs)
        if not isinstance(row, dict) or not isinstance(row.get("meta"), dict):
            raise ValueError
    except core.ClientDisconnected:
        raise
    except Exception:
        # Unexpected provider exceptions may contain private data. Record unknown usage.
        row = dict(status="error", notice="服务异常，请稍后重试。", answer="", explanation="",
                   subject="", question_type="", knowledge_points=[], difficulty="未知", difficulty_reason="",
                   meta=dict(error_type="request_error", input_tokens=None, output_tokens=None, cost_usd=None))
    calls.append({**row["meta"], "stage": stage, "order": order})
    return row


def _process(page: Image.Image, questions: list, calls: list, model: str, effort: str, profile: str,
             teach: bool, emit, gap_seconds: float, check_connected) -> None:
    last_end = None

    def call(stage, order, func, *args, **kwargs):
        nonlocal last_end
        emit(stage, order)
        if gap_seconds and last_end is not None:
            remaining = gap_seconds - (time.monotonic() - last_end)
            if remaining > 0:
                time.sleep(remaining)
                emit(stage, order)  # Recheck the connection before starting another billed call.
        if check_connected is not None:
            kwargs["check_connected"] = check_connected
        result = _call(calls, stage, order, func, *args, **kwargs)
        last_end = time.monotonic()
        return result

    boxes = []
    for q in questions:
        try:
            boxes.append(core._bbox(q.get("bbox")))
        except ValueError:
            boxes.append(None)
    for i, (q, box) in enumerate(zip(questions, boxes, strict=True)):
        order = q["order"]
        if box is None or any(other and j != i and core._intersection_area(box, other) > 0
                              for j, other in enumerate(boxes)):
            _record(q, "skipped", "题框无效或与其他题重叠，已跳过并保留本地 OCR。")
            continue
        bounds = _pixels(box, page.size)
        if bounds == (0, 0, *page.size):
            _record(q, "skipped", "切片覆盖整页，已跳过并保留本地 OCR。")
            continue
        try:
            png = _crop(page, bounds)
        except (OSError, ValueError):
            _record(q, "skipped", "切片生成失败，已保留本地 OCR，请复核。")
            continue
        try:
            target = _target(q, page.size, bounds)
        except ValueError:
            target = None
        crop_figures = [] if target is None else [
            dict(index=n, bbox=figure["bbox"]) for n, figure in enumerate(target["figures"], 1)
        ]
        row = call("transcribe", order, core.parse_image, png, q["question_id"], profile=profile,
                   model_override=model, effort=effort, with_figures=False, crop_figures=crop_figures)
        try:
            validate_result(row)
            item, = row["questions"]
        except ValueError:
            notice = "转录失败或未识别到唯一完整题目，已保留本地 OCR，请复核。"
            if row["meta"].get("error_type") == "rate_limit":
                notice = "转录服务限流，已保留本地 OCR，未生成答案，请稍后重试。"
            _record(q, "fallback", notice, row["meta"])
            continue
        for field in ("stem", "options", "option_labels"):
            q[field] = item[field]
        display = item.get("display") if target is not None else None
        q["display"] = display or core.fallback_display(q)
        _record(q, row["status"], row["notice"], row["meta"])
        if not teach or row["status"] != "ok":
            continue
        if target is None:
            q["transcription"]["notice"] += "配图框无效或越界，已跳过解析，请复核。"
            continue
        target.update(stem=q["stem"], options=q["options"].copy())
        solution = call("enrich", order, enrich.enrich, png, target, model, effort)
        if solution.get("status") != "ok":
            solution["answer"] = solution["explanation"] = ""
            if solution["meta"].get("error_type") == "rate_limit":
                solution["notice"] = "解析服务限流，已保留转录结果，未生成答案，请稍后重试。"
        q["enrichment"] = solution


def run(data: bytes, layout_row: dict, model: str, effort: str, profile: str, teach: bool, *,
        progress=None, check_connected=None) -> dict:
    """Consume a completed Paddle result without holding the CPU parser lock."""
    start = time.monotonic()
    gap_seconds = _gap_seconds()
    validate_result(layout_row)
    row = deepcopy(layout_row)
    layout = row["meta"]
    if layout["image_sha256"] != hashlib.sha256(data).hexdigest():
        raise ValueError("原图与本地识别结果不匹配。")
    questions = row["questions"]
    total = len(questions)
    calls = []

    def emit(stage, order):
        if progress is not None:
            progress(dict(stage=stage, order=order, total=total))

    emit("layout", 0)
    if questions:
        row.update(status="review", notice="请对照原图复核切题范围、配图和逐题结果。")
        page = None
        if total > MAX_QUESTIONS:
            row["notice"] = f"本页超过 {MAX_QUESTIONS} 题，未联网，仅保留本地 OCR，请分批上传。"
        else:
            try:
                page = _page(data)
            except (OSError, ValueError, Image.DecompressionBombError):
                row["notice"] = "图片无法安全裁切，未联网，仅保留本地 OCR。"
        if page is None:
            for q in questions:
                _record(q, "skipped", row["notice"])
        else:
            with page:
                _process(page, questions, calls, model, effort, profile, teach, emit, gap_seconds, check_connected)

    meta = row["meta"] = dict(pipeline="hybrid", layout=layout, model=model, effort=effort, profile=profile,
                              gap_seconds=gap_seconds, teach=bool(teach),
                              trace_id=layout["trace_id"], image_sha256=layout["image_sha256"], calls=calls,
                              error_type=layout["error_type"], elapsed_ms=layout["elapsed_ms"] + core._elapsed(start))
    for field in ("input_tokens", "output_tokens", "cost_usd"):
        values = [call.get(field) for call in calls]
        meta[field] = None if None in values else sum(values)
    validate_result(row)
    return row
