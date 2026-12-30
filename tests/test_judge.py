import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from PIL import Image

import judge
import parser_core as core


ISSUE = dict(field="第1题.stem", category="数值", severity="major", evidence="原图为37，预测为73")


def response(score, *issues):
    text = json.dumps(dict(score=score, issues=issues))
    events = [{"type": "response.output_text.delta", "delta": text},
              {"type": "response.completed", "response": {"usage": {"input_tokens": 55, "output_tokens": 12}}}]
    return io.BytesIO("".join(f"data: {json.dumps(event)}\n\n" for event in events).encode())


class JudgeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.images = self.root / "images"
        self.images.mkdir()
        self.pred = self.root / "pred.jsonl"
        self.output = self.root / "judge.jsonl"
        self.log = self.root / "logs" / "judge_attempts.jsonl"
        self.enterContext(patch.object(os, "environ", {
            "VLM_MODEL": "judge-version", "VLM_BASE_URL": "https://example.invalid/v1",
            "VLM_API_KEY": "stub-secret", "VLM_LOG_DIR": str(self.log.parent),
        }))
        self.send = self.enterContext(patch.object(core, "build_opener")).return_value.open
        self.args = ["--images", str(self.images), "--pred", str(self.pred), "--output", str(self.output)]

    def sample(self, key, status="ok"):
        path = self.images / f"{key}.png"
        Image.new("RGB", (8, 8), "white").save(path)
        questions = [] if status in ("error", "rejected") else [{"stem": "private-stem", "options": ["乙", "甲"]}]
        return dict(id=key, status=status, questions=questions,
                    meta=dict(trace_id=f"source-{key}", model="private-model",
                              image_sha256=hashlib.sha256(path.read_bytes()).hexdigest()))

    def write(self, *rows):
        self.pred.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def results(self):
        return [json.loads(line) for line in self.output.read_text().splitlines()]

    def test_anonymous_payload_legacy_and_enriched_predictions(self):
        row = self.sample("private-id", "review")
        row["questions"][0].update(question_id="private-id#1", option_labels=["A", "B"], gt="private-gt")
        row.update(notice="private-notice", schema_version="1.0")
        self.write(row, self.sample("legacy"), self.sample("other"))
        self.send.side_effect = [response(95, ISSUE), response(90, dict(ISSUE, severity="minor"))]
        self.assertEqual(judge.main(self.args + ["--ids", "legacy", "private-id"]), 0)
        first, second = self.results()
        self.assertEqual((first["id"], first["trace_id"], first["judge_model"]),
                         ("private-id", "source-private-id", "judge-version"))
        self.assertEqual((first["status"], second["status"]), ("pending", "ok"))
        self.assertEqual(first["issues"], [ISSUE])
        self.assertEqual((first["input_tokens"], first["output_tokens"]), (55, 12))
        self.assertEqual(first["prediction_sha256"], second["prediction_sha256"])
        for call in self.send.call_args_list:
            body = json.loads(call.args[0].data)
            self.assertEqual(body["instructions"], judge.INSTRUCTIONS)
            self.assertEqual(body["reasoning"], {"effort": "high"})
            self.assertFalse(body["store"])
            user, = body["input"]
            text, image = user["content"]
            self.assertEqual(image["type"], "input_image")
            self.assertEqual(json.loads(text["text"]), [{"stem": "private-stem", "options": ["乙", "甲"]}])
            self.assertEqual(hashlib.sha256(text["text"].encode()).hexdigest(), first["prediction_sha256"])
            for token in ("private-id", "private-gt", "private-notice", "private-model", "source-", "legacy"):
                self.assertNotIn(token, str(body))
        logs = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([r["judge_trace_id"] for r in logs], [first["judge_trace_id"], second["judge_trace_id"]])
        for token in ("private-", "stub-secret", "image_url", ISSUE["evidence"], "source-"):
            self.assertNotIn(token, str(logs))
        self.assertFalse(core.log_path().exists())
        self.assertEqual(self.log.stat().st_mode & 0o077, 0)

    def test_judge_effort_default_override_and_validation(self):
        self.write(self.sample("one"))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            judge.main(self.args + ["--effort", "ultra"])
        self.send.assert_not_called()
        self.assertFalse(self.output.exists())
        self.assertFalse(self.log.exists())
        os.environ["VLM_MODEL"] = "gpt-6.2-sol"
        for flags, expected in (([], "ultra"), (["--effort", "low"], "low")):
            self.send.return_value = response(100)
            self.assertEqual(judge.main(self.args + flags), 0)
            body = json.loads(self.send.call_args.args[0].data)
            self.assertEqual(body["reasoning"], {"effort": expected})
            row, = self.results()
            self.assertEqual(row["effort"], expected)
            self.assertEqual(json.loads(self.log.read_text().splitlines()[-1])["effort"], expected)
            self.output.unlink()

    def test_log_failure_signaled_without_writing_through_link(self):
        self.write(self.sample("one"))
        target = self.root / "other.jsonl"
        target.write_text("untouched")
        self.log.parent.mkdir()
        self.log.symlink_to(target)
        self.send.return_value = response(100)
        self.assertEqual(judge.main(self.args), 1)
        row, = self.results()
        self.assertIs(row["log_written"], False)
        self.assertEqual(target.read_text(), "untouched")

    def test_log_collision_and_missing_selection(self):
        self.write(self.sample("one"))
        with contextlib.redirect_stderr(io.StringIO()):
            for args in (self.args + ["--ids", "one", "missing"], self.args[:-1] + [str(self.log)]):
                with self.assertRaises(SystemExit):
                    judge.main(args)
        self.send.assert_not_called()
        self.assertFalse(self.output.exists())
        self.assertFalse(self.log.exists())

    def test_service_failure_not_scored_but_rejection_checked(self):
        self.write(self.sample("failure", "error"), self.sample("empty", "rejected"))
        self.send.return_value = response(89)
        self.assertEqual(judge.main(self.args), 0)
        failed, empty = self.results()
        self.assertEqual((failed["status"], failed["score"], failed["error_type"]), ("skipped", None, "prediction_error"))
        self.assertEqual((empty["status"], empty["score"]), ("pending", 89))
        self.send.assert_called_once()
        self.assertEqual(json.loads(self.send.call_args.args[0].data)["input"][0]["content"][0]["text"], "[]")

    def test_hash_and_symlink(self):
        first, second = self.sample("changed"), self.sample("link")
        first["meta"]["image_sha256"] = "0" * 64
        path = self.images / "link.png"
        path.symlink_to(path.rename(self.root / "outside.png"))
        self.write(first, second)
        self.assertEqual(judge.main(self.args), 1)
        self.assertEqual([r["error_type"] for r in self.results()], ["image_sha256_mismatch", "invalid_image"])
        self.send.assert_not_called()

    def test_reject_bad_input_before_call(self):
        row = self.sample("valid")
        with contextlib.redirect_stderr(io.StringIO()):
            for rows in ([row, row], [dict(row, id="../outside")], [dict(row, id="..\\outside")],
                         [dict(row, questions=[{"stem": "x" * 32769, "options": []}])]):
                self.write(*rows)
                with self.assertRaises(SystemExit):
                    judge.main(self.args)
            self.assertFalse(self.output.exists())
            self.write(row)
            self.output.write_text("keep")
            with self.assertRaises(SystemExit):
                judge.main(self.args)
            self.assertEqual(self.output.read_text(), "keep")
        self.send.assert_not_called()

    def test_judge_errors_are_redacted_and_do_not_interrupt(self):
        self.write(*(self.sample(k) for k in "abcd"))
        self.send.side_effect = [HTTPError("", 429, "private", {}, None), TimeoutError("private"),
                                 response(True), response(100)]
        self.assertEqual(judge.main(self.args), 1)
        rows = self.results()
        self.assertEqual([r["error_type"] for r in rows], ["rate_limit", "timeout", "invalid_response", None])
        self.assertTrue(all(r["score"] is None and r["status"] == "error" for r in rows[:3]))
        self.assertNotIn("private", self.output.read_text() + self.log.read_text())

    def test_strict_verdict(self):
        invalid = [dict(score=s, issues=[]) for s in (-1, 101, True, 1.5, "100")]
        invalid += [dict(score=90, issues=[dict(ISSUE, **change)]) for change in (
            {"severity": "high"}, {"category": 1}, {"field": " "}, {"evidence": "x" * 241},
            {"evidence": "\ud800"}, {"extra": 1})]
        invalid += [dict(score=90, issues=issues) for issues in ([ISSUE] * 21, {}, [{}], None)]
        invalid += [dict(score=90, issues=[], gt="x"), {}, []]
        for text in [json.dumps(item) for item in invalid] + ['{"score":1,"score":2,"issues":[]}',
                                                             ' ' * 16384 + '{"score":1,"issues":[]}']:
            with self.assertRaises(ValueError):
                judge._verdict(text)
