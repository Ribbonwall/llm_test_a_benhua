import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import cpu_ocr
import layout_ocr
from result_contract import validate_result


def page(*fragments):
    return {"rec_boxes": [coords for _, *coords in fragments], "rec_texts": [t for t, *_ in fragments]}


def layout(*regions):
    return [{"coordinate": coords, "label": label} for label, *coords in regions]


class LayoutRulesTests(unittest.TestCase):
    def test_display_preserves_text_and_places_each_figure_once(self):
        words = page(("1. 观察下图，", 50, 160, 500, 190), ("哪一项正确？", 50, 350, 600, 380),
                     ("A. 前半", 50, 500, 250, 530), ("后半", 50, 660, 250, 690),
                     ("B. 乙", 50, 710, 250, 740))
        boxes = layout(("image", 100, 10, 470, 120), ("chart", 530, 230, 930, 320),
                       ("table", 50, 220, 460, 320), ("image", 100, 400, 600, 480),
                       ("image", 100, 550, 600, 630), ("image", 100, 780, 600, 970))
        item, = layout_ocr.questions(words, boxes, 1000, 1000)
        display = item["display"]
        self.assertEqual(display, dict(source="paddle",
            stem_md="{{fig:1}}\n1. 观察下图，\n{{fig:2}} {{fig:3}}\n哪一项正确？\n{{fig:4}}",
            options_md=["前半\n{{fig:5}}\n后半", "乙\n{{fig:6}}"]))
        parts = [display["stem_md"], *display["options_md"]]
        marker = re.compile(r"\{\{fig:(\d+)\}\}")
        self.assertEqual(list(map(int, marker.findall("".join(parts)))), list(range(1, len(item["figures"]) + 1)))
        for part, original in zip(parts, [item["stem"], *item["options"]], strict=True):
            self.assertEqual(marker.sub("", part).split(), original.split())

    def test_display_horizontal_choices_use_label_positions_and_fallback(self):
        words = page(("选哪一项？", 50, 60, 900, 100), ("A. 较长选项", 50, 150, 300, 190),
                     ("B. 乙", 450, 150, 600, 190))
        boxes = layout(("image", 50, 220, 390, 480), ("image", 460, 225, 900, 480),
                       ("table", 20, 540, 960, 900))
        item, = layout_ocr.questions(words, boxes, 1000, 1000)
        self.assertEqual(item["display"], dict(source="paddle", stem_md="选哪一项？\n{{fig:3}}",
                                               options_md=["较长选项\n{{fig:1}}", "乙\n{{fig:2}}"]))
        plain, = layout_ocr.questions(words, [], 1000, 1000)
        self.assertEqual(plain["display"], dict(source="paddle", stem_md="选哪一项？", options_md=["较长选项", "乙"]))

    def test_figure_padding_preserves_minimum_column_gutter(self):
        words = page(("1. 求面积？", 50, 50, 460, 90), ("2. 求周长？", 540, 50, 950, 90))
        boxes = layout(("image", 50, 130, 480, 500), ("image", 520, 130, 950, 500))
        left, right = layout_ocr.questions(words, boxes, 1000, 1000)
        self.assertEqual([left["stem"], right["stem"]], words["rec_texts"])
        self.assertEqual(left["figures"], [{"bbox": [42, 122, 488, 508], "caption": "配图"}])
        self.assertEqual(right["figures"], [{"bbox": [512, 122, 958, 508], "caption": "配图"}])
        self.assertLess(left["bbox"][2], right["bbox"][0])

    def test_unnumbered_question_after_complete_options_owns_its_figure(self):
        words = page(("下列哪项正确？", 50, 50, 470, 90), ("A. 甲", 50, 120, 200, 160),
                     ("B. 乙", 50, 180, 200, 220), ("根据下图计算面积是多少？", 50, 500, 800, 540))
        figure = ("image", 100, 600, 700, 860)
        for boxes in (layout(figure), layout(("text", 40, 40, 480, 230), ("text", 40, 490, 810, 550), figure)):
            first, second = layout_ocr.questions(words, boxes, 1000, 1000)
            self.assertEqual((first["stem"], first["options"], first["figures"]), ("下列哪项正确？", ["甲", "乙"], []))
            self.assertEqual((second["stem"], second["options"]), ("根据下图计算面积是多少？", []))
            self.assertEqual(second["figures"], [{"bbox": [92, 592, 708, 868], "caption": "配图"}])
            self.assertLess(first["bbox"][3], second["bbox"][1])

    def test_separate_unnumbered_questions_and_continuations(self):
        first = ("长方形面积是多少？", 50, 50, 600, 90)
        boxes = layout(("text", 40, 40, 620, 100), ("text", 40, 360, 620, 420))
        second = ("哪项正确？", 50, 370, 500, 410)
        items = layout_ocr.questions(page(first, second), boxes, 1000, 1000)
        self.assertEqual([q["stem"] for q in items], [first[0], second[0]])
        for text in ("（1）求长？", "②求宽？", "再求周长？", "图1 面积是多少？", "A. 多少米？"):
            item, = layout_ocr.questions(page(first, (text, *second[1:])), boxes, 1000, 1000)
            self.assertEqual(item["stem"], first[0] + "\n" + text)
        for regions, line in ((layout(("text", 40, 40, 620, 420)), second),
                              (layout(("figure_title", 40, 360, 620, 420)), second),
                              ([], ("求周长？", 50, 100, 500, 140))):
            item, = layout_ocr.questions(page(first, line), regions, 1000, 1000)
            self.assertEqual(item["stem"], first[0] + "\n" + line[0])

    def test_distant_option_with_question_mark_and_unfinished_prompt_stay_in_block(self):
        words = page(("观察下图，", 50, 50, 420, 90), ("下列哪项正确？", 50, 350, 600, 390),
                     ("A. 甲", 50, 400, 200, 440), ("B. 乙", 50, 450, 200, 490),
                     ("C. 如何计算？", 50, 760, 500, 800))
        item, = layout_ocr.questions(words, [], 1000, 1000)
        self.assertEqual(item["stem"], "观察下图，\n下列哪项正确？")
        self.assertEqual(item["options"], ["甲", "乙", "如何计算？"])

    def test_unnumbered_columns_with_parallel_stems_and_figures(self):
        words = page(("根据下表计算总量是多少？", 510, 40, 940, 80),
                     ("图中哪一个位置最合适（ ）", 20, 55, 390, 90),
                     ("干扰？", 100, 300, 180, 340), ("A. 甲", 20, 550, 110, 585),
                     ("B. 乙", 190, 546, 300, 580), ("表1", 650, 620, 690, 650))
        boxes = layout(("text", 12, 50, 410, 95), ("text", 505, 35, 950, 85),
                       ("table", 490, 100, 970, 600), ("image", 40, 130, 400, 490))
        left, right = layout_ocr.questions(words, boxes, 1000, 1000)
        self.assertEqual(left["stem"], "图中哪一个位置最合适（ ）")
        self.assertEqual(left["options"], ["甲", "乙"])
        self.assertEqual(right["stem"], "根据下表计算总量是多少？")
        self.assertLess(left["bbox"][2], right["bbox"][0])
        self.assertGreaterEqual(left["bbox"][3], 585)
        self.assertGreaterEqual(right["bbox"][3], 650)
        self.assertEqual([q["figures"][0]["caption"] for q in (left, right)], ["配图", "表格"])

    def test_parallel_prose_without_question_intent_is_not_appended(self):
        words = page(("问两车何时才能相遇？", 50, 10, 390, 50), ("请在指定时间交卷离场。", 580, 20, 950, 60))
        item, = layout_ocr.questions(words, [], 1000, 1000)
        self.assertEqual(item["stem"], "问两车何时才能相遇？")

    def test_partial_ocr_uses_layout_for_column_evidence_and_extent(self):
        words = page(("求值？", 60, 60, 170, 90), ("说明页", 640, 65, 780, 95))
        boxes = layout(("text", 40, 50, 450, 200), ("text", 625, 62, 960, 250))
        item, = layout_ocr.questions(words, boxes, 1000, 1000)
        self.assertEqual(item["stem"], "求值？")
        self.assertEqual(item["bbox"], [40, 50, 450, 200])

    def test_side_by_side_charts_titles_dedup_removal_and_corner_logo(self):
        words = page(("哪幅图正确？", 40, 35, 340, 80), ("y=", 600, 250, 670, 270),
                     ("(甲)", 200, 500, 240, 535), ("图2", 710, 504, 780, 530),
                     ("A. 左边", 50, 540, 200, 580), ("B. 右边", 600, 550, 830, 590),
                     ("水印", 910, 925, 980, 950))
        boxes = layout(("chart", 560, 140, 940, 480), ("image", 20, 150, 460, 470),
                       ("image", 22, 149, 458, 469), ("image", 900, 890, 990, 980),
                       ("figure_title", 190, 500, 245, 535), ("figure_title", 690, 500, 800, 535))
        item, = layout_ocr.questions(words, boxes, 1000, 1000)
        self.assertEqual(item["stem"], "哪幅图正确？")
        self.assertEqual(item["options"], ["左边", "右边"])
        self.assertEqual([f["caption"] for f in item["figures"]], ["配图", "图表"])
        self.assertEqual(item["bbox"][3], 590)
        for figure in item["figures"]:
            self.assertGreaterEqual(figure["bbox"][3], 535)
            self.assertLessEqual(figure["bbox"][3], 550)

    def test_numbered_flows_and_ambiguous_crossing_picture(self):
        words = page(("3、求周长。", 600, 20, 950, 50), ("1. 计算下式", 10, 25, 300, 60),
                     ("2.5 + 3", 15, 80, 210, 110), ("第2题 结果为_", 10, 520, 320, 570))
        boxes = layout(("image", 60, 150, 320, 390), ("table", 20, 600, 390, 880),
                       ("chart", 340, 400, 430, 630))
        items = layout_ocr.questions(words, boxes, 1000, 1000)
        self.assertEqual([q["stem"] for q in items], ["1. 计算下式\n2.5 + 3", "第2题 结果为_", "3、求周长。"])
        self.assertEqual([[f["caption"] for f in q["figures"]] for q in items], [["配图"], ["表格"], []])
        self.assertLess(items[0]["bbox"][3], items[1]["bbox"][1])

    def test_uncertain_options_and_non_questions(self):
        for text in ("物质(A)和物质(B)共多少克？", "选哪项？ A. 甲 C. 丙"):
            item, = layout_ocr.questions(page((text, 10, 10, 800, 40)), [], 1000, 1000)
            self.assertEqual((item["stem"], item["options"]), (text, []))
        for text in ("", "请将答题卡放在桌面上", "???", "___"):
            self.assertEqual(layout_ocr.questions(page((text, 0, 0, 100, 40)), [], 100, 100), [])
        self.assertEqual(layout_ocr.questions(page(("计算", 20, 20, 60, 50)),
                                              layout(("image", 0, 0, 100, 100)), 100, 100), [])


class LayoutBatchTests(unittest.TestCase):
    def test_exif_shared_upright_input_original_hash_and_bounds(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, VLM_LOG_DIR=tmp):
            path = Path(tmp) / "scan.jpg"
            exif = Image.Exif()
            exif[274] = 6
            Image.new("RGB", (200, 400)).save(path, exif=exif)
            sizes = []

            def predict(source):
                with Image.open(source) as image:
                    sizes.append(image.size)
                return [Mock(json={"res": {"boxes": layout(("image", 220, 90, 405, 201))}})]

            engine, detector = Mock(), Mock()
            detector.predict.side_effect = predict
            engine.predict.return_value = [page(("怎么计算？（A）甲（B）乙", 10, 20, 370, 50))]
            row = layout_ocr.transcribe(engine, detector, path)
            validate_result(row)
            self.assertEqual(sizes, [(400, 200)])
            engine.predict.assert_called_once_with(*detector.predict.call_args.args)
            self.assertEqual(row["status"], "review")
            self.assertEqual(row["meta"]["model"], "paddle-layout")
            self.assertEqual(row["meta"]["image_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            item, = row["questions"]
            self.assertEqual(item["option_labels"], ["A", "B"])
            self.assertEqual(item["display"], dict(source="paddle", stem_md="怎么计算？", options_md=["甲", "乙\n{{fig:1}}"]))
            self.assertEqual(item["bbox"], [25, 100, 1000, 1000])
            self.assertEqual(item["figures"][0]["bbox"], [542, 442, 1000, 1000])

    def test_batch_errors_redaction_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, VLM_LOG_DIR=tmp):
            root = Path(tmp)
            for name in (cpu_ocr.DET, cpu_ocr.REC, "PP-DocLayoutV4"):
                (root / f"{name}_infer").mkdir()
            for name in ("a", "b", "c", "d"):
                Image.new("RGB", (200, 100)).save(root / f"{name}.png")
            (root / "broken.png").write_bytes(b"bad image")
            paddle = Mock()
            detect = paddle.LayoutDetection.return_value.predict
            empty = [Mock(json={"res": {"boxes": []}})]
            detect.side_effect = [RuntimeError("secret"), empty, empty, empty]
            ocr = paddle.PaddleOCR.return_value.predict
            ocr.side_effect = [RuntimeError("secret"), [page()], [page(("私密问题？", 5, 10, 180, 30))]]
            out = root / "out.jsonl"
            args = ["--images", tmp, "--models", tmp, "--output"]
            stderr = io.StringIO()
            with patch.dict(sys.modules, paddleocr=paddle), redirect_stderr(stderr):
                self.assertEqual(layout_ocr.main(args + [str(out)]), 1)
                self.assertEqual(json.loads(stderr.getvalue())["failures"], 3)
                original = out.read_bytes()
                for target in (out, root / "attempts.jsonl"):
                    with self.assertRaises(SystemExit):
                        layout_ocr.main(args + [str(target)])
                self.assertEqual(out.read_bytes(), original)
            paddle.LayoutDetection.assert_called_once_with(model_name="PP-DocLayoutV4", device="cpu",
                model_dir=str(root / "PP-DocLayoutV4_infer"), cpu_threads=4, enable_mkldnn=False)
            self.assertEqual((detect.call_count, ocr.call_count), (4, 3))
            rows = list(map(json.loads, out.read_text().splitlines()))
            self.assertEqual([r["meta"]["error_type"] for r in rows],
                             ["layout_error", "ocr_error", "invalid_image", None, None])
            self.assertEqual([r["status"] for r in rows[-2:]], ["rejected", "review"])
            logs = (root / "attempts.jsonl").read_text()
            self.assertNotIn("secret", logs + stderr.getvalue() + out.read_text())
            self.assertNotIn("私密", logs + stderr.getvalue())
            for row, log in zip(rows, map(json.loads, logs.splitlines()), strict=True):
                validate_result(row)
                self.assertEqual(log["trace_id"], row["meta"]["trace_id"])
                self.assertEqual(log["elapsed_ms"], log["predict_ms"] + log["rules_ms"])
