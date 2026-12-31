"""Offline CPU question grouping with PP-DocLayoutV4 and one full-page OCR pass."""

import argparse
import hashlib
import io
import json
import math
import os
import re
import sys
import time
import uuid
from bisect import bisect_right
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

from PIL import Image, ImageOps

import cpu_ocr
from infer import SUFFIXES
from parser_core import NOTICES, _elapsed, _write_log, log_path
from result_contract import build_result

LAYOUT = "PP-DocLayoutV4"
CAPTIONS = {"image": "配图", "chart": "图表", "table": "表格"}
TITLE_LABELS = {"figure_title", "table_title", "caption"}
TITLE = re.compile(r"(?:图|表)\s*[一二三四五六七八九十\d甲乙丙丁]+(?:[-.－]\d+)*|[（(]?[甲乙丙丁][）)]?")
BLANK = re.compile(r"_|[=＝]\s*[.。·]\s*$", re.M)
SUBQUESTION = re.compile(r"[（(]\s*[一二三四五六七八九十\d]+\s*[）)]|[①-⑳]|第\s*\d+\s*问")
CONTINUATION = ("再", "并", "继续", "接着", "进一步", "然后", "那么", "由此", "根据上", "则", "请说明理由")


def load_layout(root: Path):
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    from paddleocr import LayoutDetection

    return LayoutDetection(model_name=LAYOUT, model_dir=str(root / f"{LAYOUT}_infer"),
                           device="cpu", cpu_threads=4, enable_mkldnn=False)


class Box(NamedTuple):
    x: int
    y: int
    r: int
    b: int

    @property
    def area(self):
        return (self.r - self.x) * (self.b - self.y)

    def overlap(self, other):
        return (max(0, min(self.r, other.r) - max(self.x, other.x)) *
                max(0, min(self.b, other.b) - max(self.y, other.y)))


def _box(coords, width, height):
    x, y, r, b = map(float, coords)
    if x < r and y < b:
        box = Box(max(0, math.floor(x * 1000 / width)), max(0, math.floor(y * 1000 / height)),
                  min(1000, math.ceil(r * 1000 / width)), min(1000, math.ceil(b * 1000 / height)))
        if box.x < box.r and box.y < box.b:
            return box


def _union(boxes):
    return Box(min(v.x for v in boxes), min(v.y for v in boxes),
               max(v.r for v in boxes), max(v.b for v in boxes))


def _pad(box, obstacles):
    x, y, r, b = max(0, box.x - 8), max(0, box.y - 8), min(1000, box.r + 8), min(1000, box.b + 8)
    for other in obstacles:
        if other.x < r and other.r > x:
            if other.b <= box.y:
                y = max(y, other.b)
            if other.y >= box.b:
                b = min(b, other.y)
        if other.y < b and other.b > y:
            if other.r <= box.x:
                x = max(x, other.r)
            if other.x >= box.r:
                r = min(r, other.x)
    return Box(x, y, r, b)


def _figures(layout, words):
    # Prefer the larger detection for nested image/chart/table predictions.
    figures = []
    for box, label in sorted(layout, key=lambda item: -item[0].area):
        if label not in CAPTIONS or any(box.overlap(f) >= .8 * box.area for f, _ in figures):
            continue
        figures.append((box, CAPTIONS[label]))

    titles = [box for box, label in layout if label in TITLE_LABELS]
    titles.extend(box for box, text in words if TITLE.fullmatch(text))
    crops = []
    for box, caption in figures:
        # A title must follow this figure, not a sibling in the same row.
        nearby = [t for t in titles if -5 <= t.y - box.b <= 45 and box.x <= (t.x + t.r) / 2 <= box.r]
        if nearby:
            box = _union([box, min(nearby, key=lambda t: t.y)])
        elif caption == CAPTIONS["image"] and (
                box.r - box.x <= 180 and box.b - box.y <= 150 and
                (box.x >= 780 or box.r <= 220) and (box.y >= 780 or box.b <= 220)):
            continue  # Small isolated corner logos are not evidence of a figure.
        crops.append((box, caption))
    # Ignore text inside logos too, and spurious OCR rectangles enclosing a diagram.
    masks = [b for b, _ in figures + crops]
    words = [(w, text) for w, text in words if not any(w.overlap(f) > .5 * min(w.area, f.area) for f in masks)]
    return words, crops


def _cue(text):
    return cpu_ocr.CUE.search(text) or BLANK.search(text)


def _rows(words, *, align_top=False):
    def position(item):
        box, _ = item
        return box.y if align_top else (box.y + box.b) / 2

    row = []
    for item in sorted(words, key=position):
        box, _ = item
        if row and position(item) - start > min(height, box.b - box.y) / 2:
            yield row
            row = []
        if not row:
            start, height = position(item), box.b - box.y
        row.append(item)
    if row:
        yield row


def _line(row):
    return _union([b for b, _ in row]), " ".join(t for _, t in row)


def _gutters(boxes):
    edge = 0
    for box in sorted(boxes):
        middle = (edge + box.x) / 2
        if edge and box.x - edge >= 40 and 250 <= middle <= 750:
            yield box.x - edge, middle
        edge = max(edge, box.r)


def _columns(words, figures, paragraphs):
    # First use layout extents, then try OCR alone if a merged text region
    # obscures a gutter. Pictures and A/B options aren't independent flows.
    boxes = [b for b, _ in words + figures]
    gaps = sorted(_gutters(boxes + paragraphs), reverse=True)
    gaps.extend(sorted(_gutters(boxes), reverse=True))
    for _, cut in gaps:
        left, right = ([(b, t) for b, t in words if (b.x < cut) == side] for side in (True, False))
        if not left or not right:
            continue
        flows = [[_line(sorted(row)) for row in _rows(side)] for side in (left, right)]
        starts = [flow[0] for flow in flows]
        if any(cpu_ocr.OPTION.match(t) for _, t in starts):
            continue
        intent = all(_cue(stem) or options for stem, options in
                     (_parse("\n".join(t for _, t in flow)) for flow in flows))
        regions = ([p for p in paragraphs if p.r <= cut], [p for p in paragraphs if p.x >= cut])
        parallel = (abs(starts[0][0].y - starts[1][0].y) <= 80 and all(
            (b.r - b.x >= 230 and len(t) >= 8) or
            any(p.overlap(b) > b.area / 2 and p.r - p.x >= 230 and p.b - p.y >= 80 for p in side)
            for (b, t), side in zip(starts, regions)))
        if intent or parallel:
            return [(left, [(b, t) for b, t in figures if b.r <= cut], regions[0]),
                    (right, [(b, t) for b, t in figures if b.x >= cut], regions[1])]
    return [(words, figures, paragraphs)]


def _option_marks(text):
    # Parenthesized symbols inside prose (e.g. 物质(A)和物质(B)) aren't choices.
    marks = list(cpu_ocr.OPTION.finditer(text))
    while marks:
        start = marks[0].start()
        if not start or text[start - 1].isspace() or text[start - 1] in "：:？?。；;）)":
            break
        marks.pop(0)
    return marks


def _parse(text):
    marks = _option_marks(text)
    labels = "".join(m[1] or m[2] for m in marks)
    if len(labels) >= 2 and "ABCDEFGH".startswith(labels):
        ends = [m.start() for m in marks[1:]] + [len(text)]
        bodies = [text[m.end():end].strip() for m, end in zip(marks, ends)]
        if all(bodies):
            return text[:marks[0].start()].strip(), bodies
    return text, []


def _label_x(fragments, offset):
    # A single OCR fragment can contain several labels; interpolate only within it.
    for box, text in fragments:
        if offset < len(text):
            return box.x + offset * (box.r - box.x) / len(text)
        offset -= len(text) + 1


def _display(block, stem, options, rows):
    if not rows:
        return dict(stem_md=stem, options_md=options.copy(), source="paddle")
    lines = [part.split("\n") for part in [stem, *options]]
    anchors = {}
    starts = [0]
    if options:
        text = "\n".join(t for _, t, _ in block)
        offsets = [0]
        for _, value, _ in block[:-1]:
            offsets.append(offsets[-1] + len(value) + 1)
        for index, mark in enumerate(_option_marks(text), 1):
            line = bisect_right(offsets, mark.start()) - 1
            x = _label_x(block[line][2], mark.start() - offsets[line])
            anchors.setdefault(line, []).append((x, index))
            starts.append(bisect_right(offsets, mark.end()) - 1)

    def slot(box):
        x, y = (box.x + box.r) / 2, (box.y + box.b) / 2
        line = -1
        for i, (bounds, _, _) in enumerate(block):
            if y < bounds.y or (y <= bounds.b and x < bounds.x):
                break
            line = i
        label_line = max((i for i in anchors if i <= line), default=None)
        if label_line is None:
            return 0, min(line + 1, len(lines[0]))
        labels = anchors[label_line]
        # Horizontal choices share a baseline, not necessarily a text box.
        part = next((n for left, n in reversed(labels) if left <= x), None)
        # A diagram covering multiple labels has no unambiguous choice.
        if part is None or sum(box.x <= left <= box.r for left, _ in labels) > 1:
            return 0, len(lines[0])
        return part, max(0, min(line - starts[part] + 1, len(lines[part])))

    inserts = {}
    number = 0
    for row in rows:
        grouped = {}
        for box, _ in row:
            number += 1
            grouped.setdefault(slot(box), []).append("{{fig:%d}}" % number)
        for position, markers in grouped.items():
            inserts.setdefault(position, []).append(" ".join(markers))
    for (part, index), markers in sorted(inserts.items(), reverse=True):
        lines[part][index:index] = markers
    rendered = ["\n".join(items) for items in lines]
    return dict(stem_md=rendered[0], options_md=rendered[1:], source="paddle")


def _new_question(block, box, text, regions, captions):
    previous, last, _ = block[-1]
    # Require whitespace of at least one line and no shared text region.
    if box.y - previous.b < max(40, min(previous.b - previous.y, box.b - box.y)):
        return False
    if not _cue(text) or not any(ch.isalnum() for ch in text):
        return False
    if cpu_ocr.OPTION.match(text) or SUBQUESTION.match(text) or text.startswith(CONTINUATION):
        return False
    if text.startswith(("图", "表")) and TITLE.match(text):
        return False
    if any(c.overlap(box) > box.area / 2 for c in captions):
        return False
    if any(p.overlap(box) > box.area / 2 and p.overlap(previous) > previous.area / 2 for p in regions):
        return False
    stem, options = _parse("\n".join(t for _, t, _ in block))
    if not any(ch.isalnum() for ch in stem):
        return False
    return bool(options) or (last.endswith(("?", "？")) and not cpu_ocr.OPTION.match(last)
                             and not SUBQUESTION.match(last))


def questions(page, boxes, width: int, height: int) -> list[dict]:
    layout = [(b, item["label"]) for item in boxes if (b := _box(item["coordinate"], width, height))]
    words = [(b, text.strip()) for coords, text in zip(page["rec_boxes"], page["rec_texts"], strict=True)
             if text.strip() and (b := _box(coords, width, height))]
    words, figures = _figures(layout, words)
    paragraphs = [b for b, label in layout if label == "text"]
    captions = [b for b, label in layout if label in TITLE_LABELS]
    result = []
    for column, images, regions in _columns(words, figures, paragraphs):
        # The raw gutter is at least 40 units, so an 8-unit crop margin stays in its column.
        obstacles = [b for b, _ in column + images]
        images = [(_pad(b, obstacles), label) for b, label in images]
        blocks = []
        for row in _rows(column):
            fragments = sorted(row)
            box, text = _line(fragments)
            if not blocks or cpu_ocr.NUMBER.match(text) or _new_question(blocks[-1], box, text, regions, captions):
                blocks.append([])
            blocks[-1].append((box, text, fragments))
        for i, block in enumerate(blocks):
            stem, options = _parse("\n".join(t for _, t, _ in block))
            body = cpu_ocr.NUMBER.sub("", stem).strip()
            if not any(ch.isalnum() for ch in body) or not (options or _cue(body)):
                continue
            # Use even rejected blocks as barriers. Don't guess ownership across a start.
            top = block[0][0].y - 12 if i else 0
            bottom = blocks[i + 1][0][0].y if i + 1 < len(blocks) else 1000
            owned = [(b, label) for b, label in images if top <= b.y and b.b <= bottom]
            bounds = [b for b, _, _ in block] + [b for b, _ in owned]
            # Include unrecognized fragments at the edges of matching text regions.
            bounds.extend(p for p in regions if top <= p.y and p.b <= bottom
                          and any(p.overlap(b) > b.area / 2 for b, _, _ in block))
            rows = [sorted(row) for row in _rows(owned, align_top=True)]
            result.append(dict(stem=stem, options=options, bbox=list(_union(bounds)),
                               figures=[dict(bbox=list(b), caption=label) for row in rows for b, label in row],
                               display=_display(block, stem, options, rows)))
    return result


def transcribe(engine, layout, path: Path) -> dict:
    data = b""
    stage = "invalid_image"
    start = predicted = None
    try:
        data = path.read_bytes()
        with TemporaryDirectory() as tmp, Image.open(io.BytesIO(data)) as image:
            source = path
            if image.getexif().get(274, 1) != 1:
                image = ImageOps.exif_transpose(image)
                source = Path(tmp) / "upright.png"
                image.convert("RGB").save(source)
            width, height = image.size
            start = time.monotonic()
            stage = "layout_error"
            detection, = layout.predict(str(source))
            boxes = detection.json["res"]["boxes"]
            stage = "ocr_error"
            page, = engine.predict(str(source))
            predicted = time.monotonic()
            stage = "rule_error"
            items = questions(page, boxes, width, height)
    except Exception:
        items, status, error = [], "error", stage
    else:
        status, error = ("review" if items else "rejected"), None
    end = time.monotonic()
    elapsed = round((end - start) * 1000) if start is not None else 0
    rules = round((end - predicted) * 1000) if predicted is not None else 0
    meta = dict(trace_id=uuid.uuid4().hex, image_sha256=hashlib.sha256(data).hexdigest(),
                model="paddle-layout", profile="cpu", cost_usd=None, error_type=error,
                elapsed_ms=elapsed, predict_ms=elapsed - rules, rules_ms=rules)
    meta["log_written"] = _write_log(dict(meta, attempt=int(start is not None), status=status))
    row = build_result(sample_id=path.stem, status=status, notice=NOTICES.get(error, NOTICES[status]),
                       questions=items, meta=meta)
    for question, item in zip(row["questions"], items, strict=True):
        question.update(bbox=item["bbox"], figures=item["figures"], display=item["display"])
    return row


def main(argv: list[str] | None = None) -> int:
    start = time.monotonic()
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("--models", "--images", "--output"):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args(argv)
    det, rec, layout_dir = (args.models / f"{name}_infer" for name in (cpu_ocr.DET, cpu_ocr.REC, LAYOUT))
    if not all(p.is_dir() for p in (det, rec, layout_dir, args.images)):
        parser.error("请提供本地版面、检测、识别模型与图片目录。")
    images = sorted(p for p in args.images.iterdir() if p.suffix.lower() in SUFFIXES and p.is_file())
    if not images or len({p.stem for p in images if p.stem.strip()}) != len(images):
        parser.error("图片列表为空，或图片 ID 为空或重复。")
    if args.output.exists() or str(args.output.resolve()).casefold() == str(log_path().resolve()).casefold():
        parser.error("请指定不同于日志的新文件。")
    engine, layout = cpu_ocr.load_engine(det, rec), load_layout(args.models)
    startup = _elapsed(start)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    failures = 0
    with args.output.open("x", encoding="utf-8") as out:
        for path in images:
            row = transcribe(engine, layout, path)
            print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
            failures += row["status"] == "error" or not row["meta"]["log_written"]
    print(json.dumps(dict(images=len(images), failures=failures, startup_ms=startup,
                          wall_ms=_elapsed(start), cost_usd=None)), file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
