import hashlib
import io
import unittest
from copy import deepcopy
from unittest.mock import patch

from PIL import Image

import enrich
import hybrid
import parser_core as core
from result_contract import build_result, validate_result


def result(data, count=1, status="ok", sample="page"):
    meta = dict(trace_id="trace", image_sha256=hashlib.sha256(data).hexdigest(), model="chosen", profile="small",
                elapsed_ms=30, error_type="timeout" if status == "error" else None, attempts=1,
                input_tokens=10, output_tokens=2, cost_usd=0.125,
                attempt_usage=[dict(input_tokens=10, output_tokens=2, cost_usd=0.125)])
    return build_result(sample_id=sample, status=status, notice=core.NOTICES[status], meta=meta,
                        questions=[dict(stem=r"求 $\frac{1}{2}$", options=["甲", "乙"])] * count)


def layout(data, count=2, status="review"):
    row = result(data, count, status)
    for field in ("input_tokens", "output_tokens", "attempts", "attempt_usage"):
        del row["meta"][field]
    row["meta"].update(model="paddle-layout", profile="cpu", cost_usd=None)
    for i, q in enumerate(row["questions"]):
        q.update(stem=f"OCR{i}", bbox=[101, i * 1000 // count, 901, (i + 1) * 1000 // count], figures=[])
    return row


class HybridTests(unittest.TestCase):
    def setUp(self):
        # After EXIF rotation, the upper half is red and the lower half is blue.
        page = Image.new("RGB", (102, 103), "blue")
        page.paste("red", (0, 0, 51, 103))
        exif = Image.Exif()
        exif[274] = 6
        buf = io.BytesIO()
        page.save(buf, format="PNG", exif=exif)
        self.data = buf.getvalue()
        self.parse = self.enterContext(patch.object(core, "parse_image"))
        self.parse.side_effect = lambda png, sample, **kw: result(png, sample=sample)
        self.solve = self.enterContext(patch.object(enrich, "enrich"))
        self.solve.return_value = dict(status="ok", answer="答", explanation="解",
                                       meta=dict(input_tokens=5, output_tokens=1, cost_usd=0.25, attempts=1))

    def process(self, row, teach=True, progress=None):
        before = deepcopy(row)
        out = hybrid.run(self.data, row, "chosen", "low", "small", teach, progress=progress)
        self.assertEqual(row, before)
        validate_result(out)
        self.assertEqual(out["meta"]["layout"], before["meta"])
        return out

    def test_crop_only_serial_progress_local_figures_and_stage_totals(self):
        row = layout(self.data)
        row["questions"][1]["figures"] = [dict(bbox=[200, 600, 800, 900], caption="图")]
        events = []
        out = self.process(row, progress=events.append)
        meta = out["meta"]
        self.assertEqual(out["status"], "review")
        self.assertEqual((meta["pipeline"], meta["model"], meta["effort"], meta["profile"]),
                         ("hybrid", "chosen", "low", "small"))
        self.assertGreaterEqual(meta["elapsed_ms"], 30)
        self.assertEqual(meta["image_sha256"], row["meta"]["image_sha256"])
        stages = [("transcribe", 1), ("enrich", 1), ("transcribe", 2), ("enrich", 2)]
        self.assertEqual(events, [dict(stage=s, order=n, total=2) for s, n in [("layout", 0)] + stages])
        self.assertEqual([(c["stage"], c["order"]) for c in meta["calls"]], stages)
        self.assertEqual(meta["calls"][0]["attempt_usage"][0]["input_tokens"], 10)
        self.assertEqual((meta["input_tokens"], meta["output_tokens"], meta["cost_usd"]), (30, 6, 0.75))
        for i, q in enumerate(out["questions"]):
            original = row["questions"][i]
            for field in ("question_id", "order", "bbox", "figures"):
                self.assertEqual(q[field], original[field])
            self.assertEqual(q["transcription"]["source"], "vlm")
            self.assertEqual(q["enrichment"]["answer"], "答")
            call = self.parse.call_args_list[i]
            self.assertEqual(call.kwargs, dict(model_override="chosen", effort="low", profile="small", with_figures=False))
            png, target, model, effort = self.solve.call_args_list[i].args
            self.assertEqual((png, model, effort), (call.args[0], "chosen", "low"))
            with Image.open(io.BytesIO(png)) as crop:
                self.assertEqual((crop.format, crop.size), ("PNG", (83, 51)))
                self.assertFalse(crop.getexif())
                self.assertEqual(crop.getcolors(), [(83 * 51, (0, 0, 255) if i else (255, 0, 0))])
            self.assertEqual(target["order"], 1)
            self.assertEqual(target["stem"], r"求 $\frac{1}{2}$")
            self.assertNotIn("OCR", str(target))
        self.assertEqual(target["figures"], [dict(bbox=[10600 / 83, 200, 72400 / 83, 800], caption="图")])

    def test_isolate_bad_transcriptions_and_preserve_review_without_teaching(self):
        failure = result(self.data, 0, "error")
        failure["meta"].update(input_tokens=None, cost_usd=None)
        self.parse.side_effect = [result(self.data, 2), result(self.data, 0, "rejected"), failure,
                                  result(self.data, status="review"), result(self.data)]
        out = self.process(layout(self.data, 5))
        questions = out["questions"]
        self.assertEqual([q["transcription"]["status"] for q in questions], ["fallback"] * 3 + ["review", "ok"])
        self.assertEqual([q["stem"] for q in questions[:3]], ["OCR0", "OCR1", "OCR2"])
        self.assertEqual(questions[3]["stem"], questions[4]["stem"])
        self.solve.assert_called_once()
        self.assertIn("enrichment", questions[4])
        meta = out["meta"]
        self.assertEqual(len(meta["calls"]), 6)
        self.assertEqual((meta["input_tokens"], meta["output_tokens"], meta["cost_usd"]), (None, 11, None))

    def test_malformed_transcript_and_failed_teaching_keep_independent_usage(self):
        malformed = result(self.data)
        malformed["questions"][0]["stem"] = " "
        self.parse.side_effect = [malformed, result(self.data)]
        failed = dict(status="error", notice="生成失败。", answer="", explanation="",
                      meta=dict(input_tokens=4, output_tokens=None, cost_usd=0.25, attempts=1, error_type="timeout"))
        self.solve.return_value = failed
        out = self.process(layout(self.data))
        first, second = out["questions"]
        self.assertEqual((first["stem"], first["transcription"]["source"]), ("OCR0", "paddle"))
        self.assertEqual(second["enrichment"], failed)
        meta = out["meta"]
        self.assertEqual(meta["calls"][-1], dict(failed["meta"], order=2, stage="enrich"))
        self.assertEqual((meta["input_tokens"], meta["output_tokens"], meta["cost_usd"]), (24, None, 0.5))

    def test_exceptions_and_conflicts_never_publish_answers_or_discard_text(self):
        self.parse.side_effect = [RuntimeError("private"), result(self.data), result(self.data)]
        self.solve.side_effect = [TimeoutError("private"), dict(self.solve.return_value, status="review")]
        out = self.process(layout(self.data, 3))
        self.assertNotIn("private", str(out))
        self.assertEqual(len(out["meta"]["calls"]), 5)
        for q, status in zip(out["questions"][1:], ("error", "review"), strict=True):
            self.assertEqual(q["stem"], r"求 $\frac{1}{2}$")
            solution = q["enrichment"]
            self.assertEqual((solution["status"], solution["answer"], solution["explanation"]), (status, "", ""))

    def test_invalid_or_crossing_figures_and_no_teach(self):
        row = layout(self.data)
        for q, box in zip(row["questions"], ([101, 1, 500, 501], [200, 501, 200, 700]), strict=True):
            q["figures"] = [dict(bbox=box)]
        out = self.process(row)
        for q in out["questions"]:
            self.assertIn("跳过解析", q["transcription"]["notice"])
            self.assertEqual(q["transcription"]["status"], "ok")
        self.process(layout(self.data, 12), teach=False)
        self.assertEqual(self.parse.call_count, 14)
        self.solve.assert_not_called()

    def test_no_requests_for_hash_mismatch_empty_excess_unsafe_or_whole_page(self):
        with self.assertRaises(ValueError):
            self.process(layout(b"different"))
        unsafe = layout(self.data, 3)
        unsafe["questions"][0]["bbox"] = None
        unsafe["questions"][1]["bbox"][3] = 999
        whole = layout(self.data, 1)
        whole["questions"][0]["bbox"] = [1, 0, 999, 1000]
        for row in (layout(self.data, 0, "error"), layout(self.data, 0, "rejected"), layout(self.data, 13), unsafe, whole):
            out = self.process(row)
            self.assertEqual(out["status"], row["status"])
            meta = out["meta"]
            self.assertEqual((meta["calls"], meta["input_tokens"], meta["output_tokens"], meta["cost_usd"]), ([], 0, 0, 0))
            for q in out["questions"]:
                self.assertEqual(q["transcription"]["status"], "skipped")
                self.assertTrue(q["stem"].startswith("OCR"))
        self.parse.assert_not_called()
        self.solve.assert_not_called()

    def test_progress_disconnect_stops_before_next_call(self):
        def disconnect(event):
            if event["stage"] == "enrich":
                raise BrokenPipeError

        with self.assertRaises(BrokenPipeError):
            self.process(layout(self.data), progress=disconnect)
        self.parse.assert_called_once()
        self.solve.assert_not_called()
