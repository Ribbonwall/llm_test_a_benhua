"""Offline PaddleOCR 3.8.0 CPU baseline. Timings in ms; CPU cost accounted separately."""

import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

from PIL import Image

from infer import SUFFIXES
from parser_core import NOTICES, _elapsed, _write_log, log_path
from result_contract import build_result

DET, REC = "PP-OCRv6_small_det", "PP-OCRv6_small_rec"
NUMBER = re.compile(r"^(?:第\s*\d+\s*题|\d{1,3}\s*(?:[、)）]|[.．](?!\d)))\s*")
OPTION = re.compile(r"(?<![a-zA-Z])(?:[（(]([A-H])[）)]|([A-H])\s*[.．、)）])\s*")
CUE = re.compile(r"[？?]|_{2,}|[（(]\s*[）)]|(?<![要需])求|计算|解答|证明|选择|判断|填空|"
                 r"下列|多少|解方程|哪[一项种个些]|什么|如何|[=＝]\s*$", re.M)


def load_engine(det: Path, rec: Path):
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    from paddleocr import PaddleOCR

    return PaddleOCR(device="cpu", text_detection_model_name=DET, text_recognition_model_name=REC,
                     text_detection_model_dir=str(det), text_recognition_model_dir=str(rec),
                     use_doc_orientation_classify=False, use_doc_unwarping=False,
                     use_textline_orientation=False, enable_mkldnn=False, cpu_threads=4)


def lines(boxes):
    # Align slightly staggered fragments on the same line before reading left to right.
    row = []
    for y, x, _, height, text in sorted(boxes):
        if row and y - center > min(height, first_height) / 2:
            yield " ".join(t for _, t in sorted(row))
            row = []
        if not row:
            center, first_height = y, height
        row.append((x, text))
    if row:
        yield " ".join(t for _, t in sorted(row))


def questions(page: dict, width: int) -> list[dict]:
    boxes = [((int(y) + int(b)) / 2, int(x), int(r), int(b) - int(y), text.strip())
             for (x, y, r, b), text in zip(page["rec_boxes"], page["rec_texts"], strict=True) if text.strip()]
    left = [box for box in boxes if box[2] <= width * .48]
    right = [box for box in boxes if box[1] >= width * .52]
    # A clear gutter plus two numbered starts avoids splitting a row of options into columns.
    split = len(left) + len(right) == len(boxes) and all(
        any(NUMBER.match(box[-1]) for box in side) for side in (left, right))
    result = []
    for column in ([left, right] if split else [boxes]):
        blocks = []
        for line in lines(column):
            if not blocks or NUMBER.match(line):
                blocks.append([])
            blocks[-1].append(line)
        for block in blocks:
            text = "\n".join(block)
            marks = list(OPTION.finditer(text))
            labels = "".join(m[1] or m[2] for m in marks)
            options = []
            if len(labels) >= 2 and "ABCDEFGH".startswith(labels):
                ends = [m.start() for m in marks[1:]] + [len(text)]
                bodies = [text[m.end():end].strip() for m, end in zip(marks, ends)]
                if all(bodies):
                    options, text = bodies, text[:marks[0].start()].strip()
            stem = NUMBER.sub("", text).strip()
            if stem and (options or CUE.search(stem)):
                result.append({"stem": text, "options": options})
    return result


def transcribe(engine, path: Path) -> dict:
    data = b""
    stage = "invalid_image"
    start = predicted = None
    try:
        data = path.read_bytes()
        with Image.open(io.BytesIO(data)) as image:
            width = image.width
        stage = "ocr_error"
        start = time.monotonic()
        page, = engine.predict(str(path))
        predicted = time.monotonic()
        stage = "rule_error"
        items = questions(page, width)
    except Exception:
        # Keep the stage code, not exception text that may contain input data.
        items, status, error = [], "error", stage
    else:
        status, error = ("review" if items else "rejected"), None
    end = time.monotonic()
    elapsed = round((end - start) * 1000) if start is not None else 0
    rules = round((end - predicted) * 1000) if predicted is not None else 0
    meta = dict(trace_id=uuid.uuid4().hex, image_sha256=hashlib.sha256(data).hexdigest(),
                model=f"{DET}+{REC}", profile="cpu", cost_usd=None, error_type=error,
                elapsed_ms=elapsed, predict_ms=elapsed - rules, rules_ms=rules)
    meta["log_written"] = _write_log(dict(meta, attempt=int(start is not None), status=status))
    return build_result(sample_id=path.stem, status=status, notice=NOTICES.get(error, NOTICES[status]),
                        questions=items, meta=meta)


def main(argv: list[str] | None = None) -> int:
    start = time.monotonic()
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("--models", "--images", "--output"):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args(argv)
    det, rec = (args.models / f"{name}_infer" for name in (DET, REC))
    if not det.is_dir() or not rec.is_dir() or not args.images.is_dir():
        parser.error("请提供本地检测、识别模型与图片目录。")
    images = sorted(p for p in args.images.iterdir() if p.suffix.lower() in SUFFIXES and p.is_file())
    if not images or len({p.stem for p in images if p.stem.strip()}) != len(images):
        parser.error("图片列表为空，或图片 ID 为空或重复。")
    if args.output.exists() or str(args.output.resolve()).casefold() == str(log_path().resolve()).casefold():
        parser.error("请指定不同于日志的新文件。")
    engine = load_engine(det, rec)
    startup = _elapsed(start)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    failures = 0
    with args.output.open("x", encoding="utf-8") as out:
        for path in images:
            row = transcribe(engine, path)
            print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
            failures += row["status"] == "error" or not row["meta"]["log_written"]
    print(json.dumps(dict(images=len(images), failures=failures, startup_ms=startup,
                          wall_ms=_elapsed(start), cost_usd=None)), file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
