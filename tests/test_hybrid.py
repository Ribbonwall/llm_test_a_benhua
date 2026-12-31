import hashlib
import io
import os
import socket
import unittest
from copy import deepcopy
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError

from PIL import Image

import app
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


class HybridDisconnectTests(unittest.TestCase):
    def setUp(self):
        buf = io.BytesIO()
        Image.new("RGB", (64, 64)).save(buf, format="PNG")
        self.data = buf.getvalue()
        self.enterContext(patch.dict(os.environ, VLM_HYBRID_GAP_SECONDS="0"))
        self.enterContext(patch.object(core, "_request"))
        self.log = self.enterContext(patch.object(core, "_write_log"))
        self.send = self.enterContext(patch.object(core, "_transcribe"))

    def test_crop_without_teaching_uses_current_display_and_preserves_cpu_on_failure(self):
        row = layout(self.data)
        for q in row["questions"]:
            q["display"] = dict(stem_md=q["stem"], options_md=q["options"], source="paddle")
        row["questions"][0]["figures"] = [dict(bbox=[200, 10, 400, 120], caption="private"),
                                          dict(bbox=[410, 10, 600, 120], caption="private")]
        self.send.side_effect = ['{"questions":[{"stem":"前{{fig:2}}后","options":["甲{{fig:1}}","乙"]}],'
                                 '"needs_review":false}', 'invalid']
        with patch.object(enrich, "enrich") as solve:
            out = hybrid.run(self.data, row, "base", "low", "full", False)
        solve.assert_not_called()
        first, second = out["questions"]
        self.assertEqual(first["figures"], row["questions"][0]["figures"])
        self.assertEqual((first["stem"], first["options"]), ("前后", ["甲", "乙"]))
        self.assertEqual(first["display"], dict(stem_md="前{{fig:2}}后", options_md=["甲{{fig:1}}", "乙"], source="vlm"))
        self.assertEqual(second["display"], row["questions"][1]["display"])
        self.assertEqual(second["transcription"]["status"], "fallback")
        for item in out["meta"]["calls"]:
            self.assertEqual(item["prompt_version"], core.CROP_PROMPT_VERSION)
        self.assertNotIn("private", str(core._request.call_args_list))
        self.assertNotIn("OCR", str(core._request.call_args_list))

    def test_missing_markers_do_not_block_teaching_or_reuse_cpu_display(self):
        row = layout(self.data, 1)
        q, = row["questions"]
        q["display"] = dict(stem_md="OCR0{{fig:1}}", options_md=q["options"], source="paddle")
        q["figures"] = [dict(bbox=[200, 10, 400, 120], caption="图")]
        self.send.return_value = '{"questions":[{"stem":"求$x_1$","options":[]}],"needs_review":false}'
        with patch.object(enrich, "enrich", return_value=dict(status="ok", meta={})) as solve:
            out = hybrid.run(self.data, row, "base", "low", "full", True)
        item, = out["questions"]
        self.assertEqual(item["display"], dict(stem_md="求$x_1$", options_md=[], source="fallback"))
        target = solve.call_args.args[1]
        self.assertEqual(target["stem"], "求$x_1$")
        self.assertEqual(target["options"], [])
        self.assertNotIn("display", target)

    def test_disconnect_before_first_transcription_or_enrichment_propagates(self):
        self.send.return_value = '{"questions":[{"stem":"题干","options":[]}],"needs_review":false}'
        for completed in (0, 1):
            check = Mock(side_effect=[None] * completed + [core.ClientDisconnected])
            with self.assertRaises(core.ClientDisconnected):
                hybrid.run(self.data, layout(self.data), "base", "low", "full", True, check_connected=check)
            self.assertEqual(self.send.call_count, completed)
            self.assertEqual(self.log.call_count, completed)

    def test_disconnect_during_429_wait_stops_retry_and_later_questions(self):
        handler = object.__new__(app.Handler)
        handler.response_headers = Mock()
        handler.wfile = io.BytesIO()
        handler.server = Mock()
        handler.server.cpu.parse.return_value = layout(self.data)
        client, handler.connection = socket.socketpair()
        self.send.side_effect = HTTPError("", 429, "limited", {"Retry-After": "2"}, None)
        with (client, handler.connection,
              patch.object(core.time, "sleep", side_effect=lambda delay: client.close()) as sleep,
              patch.object(hybrid, "_record", wraps=hybrid._record) as record):
            handler.stream_hybrid(self.data, "id", ".png", "base", "low", "full", True)
        sleep.assert_called_once_with(2)
        self.send.assert_called_once()
        self.log.assert_called_once()
        self.assertEqual(self.log.call_args.args[0]["http_status"], 429)
        record.assert_not_called()


class HybridTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("VLM_HYBRID_GAP_SECONDS", None)
        self.sleep = self.enterContext(patch.object(hybrid.time, "sleep"))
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
        self.assertEqual(meta["gap_seconds"], 0)
        self.assertIs(meta["teach"], True)
        self.sleep.assert_not_called()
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
            frames = [dict(index=1, bbox=[10600 / 83, 200, 72400 / 83, 800])] if i else []
            self.assertEqual(call.kwargs, dict(model_override="chosen", effort="low", profile="small",
                                               with_figures=False, crop_figures=frames))
            self.assertEqual(q["display"], core.fallback_display(q))
            png, target, model, effort = self.solve.call_args_list[i].args
            self.assertEqual((png, model, effort), (call.args[0], "chosen", "low"))
            with Image.open(io.BytesIO(png)) as crop:
                self.assertEqual((crop.format, crop.size), ("PNG", (83, 51)))
                self.assertFalse(crop.getexif())
                self.assertEqual(crop.getcolors(), [(83 * 51, (0, 0, 255) if i else (255, 0, 0))])
            self.assertNotIn("display", target)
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
            self.assertEqual(q["display"], core.fallback_display(q))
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

    def test_gap_only_between_actual_stages_including_failures(self):
        os.environ["VLM_HYBRID_GAP_SECONDS"] = "1.5"
        row = layout(self.data, 4)
        row["questions"][1]["bbox"] = None
        self.parse.side_effect = [TimeoutError(), result(self.data), result(self.data)]
        self.solve.side_effect = [TimeoutError(), self.solve.return_value]
        with patch.object(hybrid.time, "monotonic", return_value=0):
            out = self.process(row)
        self.assertEqual(out["meta"]["gap_seconds"], 1.5)
        self.assertEqual([(c["stage"], c["order"]) for c in out["meta"]["calls"]],
                         [("transcribe", 1), ("transcribe", 3), ("enrich", 3), ("transcribe", 4), ("enrich", 4)])
        self.assertEqual(self.sleep.call_args_list, [call(1.5)] * 4)

    def test_gap_excludes_stage_duration_and_counts_intervening_work(self):
        os.environ["VLM_HYBRID_GAP_SECONDS"] = "30"
        now = 0

        def parse(png, sample, **kw):
            nonlocal now
            now += 40
            return result(png, sample=sample)

        def progress(event):
            nonlocal now
            if event["order"] == 2:
                now += 5
            elif event["order"] == 3:
                now += 31

        self.parse.side_effect = parse
        with patch.object(hybrid.time, "monotonic", side_effect=lambda: now):
            out = self.process(layout(self.data, 3), teach=False, progress=progress)
        self.assertIs(out["meta"]["teach"], False)
        self.sleep.assert_called_once_with(25)
        self.solve.assert_not_called()

    def test_invalid_gap_fails_before_any_stage(self):
        for value in ("", "oops", "nan", "inf", "-inf", "-0.1", "30.01"):
            with self.subTest(value=value):
                os.environ["VLM_HYBRID_GAP_SECONDS"] = value
                with self.assertRaisesRegex(ValueError, "VLM_HYBRID_GAP_SECONDS.*0.*30"):
                    self.process(layout(self.data))
        self.parse.assert_not_called()
        self.solve.assert_not_called()
        self.sleep.assert_not_called()

    def test_disconnect_during_gap_rechecks_progress_before_billing(self):
        os.environ["VLM_HYBRID_GAP_SECONDS"] = "1"
        events = []

        def progress(event):
            events.append(event)
            if self.sleep.called:
                raise BrokenPipeError

        with self.assertRaises(BrokenPipeError):
            self.process(layout(self.data), progress=progress)
        self.assertEqual(events[-1], dict(stage="enrich", order=1, total=2))
        self.assertEqual(events[-1], events[-2])
        self.parse.assert_called_once()
        self.solve.assert_not_called()

    def test_rate_limit_notices_distinguish_ocr_fallback_from_failed_solution(self):
        failed = result(self.data, 0, "error")
        failed["meta"]["error_type"] = "rate_limit"
        self.parse.side_effect = [failed, result(self.data)]
        self.solve.return_value = dict(status="error", answer="答", explanation="解", meta=dict(error_type="rate_limit"))
        first, second = self.process(layout(self.data))["questions"]
        self.assertEqual(first["stem"], "OCR0")
        self.assertRegex(first["transcription"]["notice"], "限流.*本地 OCR.*未生成答案")
        self.assertNotIn("enrichment", first)
        solution = second["enrichment"]
        self.assertRegex(solution["notice"], "限流.*保留转录结果.*未生成答案")
        self.assertEqual((solution["answer"], solution["explanation"]), ("", ""))
        self.assertEqual(self.parse.call_count, 2)
        self.solve.assert_called_once()

    def test_progress_disconnect_stops_before_next_call(self):
        def disconnect(event):
            if event["stage"] == "enrich":
                raise BrokenPipeError

        with self.assertRaises(BrokenPipeError):
            self.process(layout(self.data), progress=disconnect)
        self.parse.assert_called_once()
        self.solve.assert_not_called()
