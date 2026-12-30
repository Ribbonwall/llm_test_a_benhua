import base64
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from PIL import Image

import infer
import parser_core as core


def picture(fmt="PNG", size=(24, 12)):
    buf = io.BytesIO()
    Image.new("RGB", size, "white").save(buf, format=fmt)
    return buf.getvalue()


def event(kind, **fields):
    data = json.dumps({"type": kind, **fields}, ensure_ascii=False)
    return f"event: {kind}\r\ndata: {data}\r\n\r\n".encode()


def response(questions, review=False, usage=True):
    text = json.dumps({"questions": questions, "needs_review": review}, ensure_ascii=False)
    completed = {"status": "completed"}
    if usage:
        completed["usage"] = {"input_tokens": 100, "output_tokens": 30}
    return io.BytesIO(
        b": ping\n\n" + event("response.created")
        + event("response.output_text.delta", delta=text[:5])
        + event("response.output_text.delta", delta=text[5:])
        + event("response.completed", response=completed)
        + b"data: [DONE]\n\n"
    )


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {
            "VLM_BASE_URL": "https://example.invalid/v1/", "VLM_API_KEY": "fake-private-key",
            "VLM_MODEL": "fake-model", "VLM_LOG_DIR": str(self.root / "logs"),
            "VLM_INPUT_USD_PER_M": "2", "VLM_OUTPUT_USD_PER_M": "5",
        }
        self.enterContext(patch.object(os, "environ", self.env))
        self.send = self.enterContext(patch.object(core, "build_opener")).return_value.open
        self.image = picture()

    def logs(self):
        return [json.loads(line) for line in core.log_path().read_text().splitlines()]

    def test_request_and_profiles(self):
        self.send.side_effect = [response([]), response([])]
        payloads = []
        for profile, size in (("full", (2048, 1024)), ("small", (768, 384))):
            row = core.parse_image(picture("JPEG", (2400, 1200)), "a", profile)
            self.assertEqual(row["status"], "rejected")
            self.assertFalse(row["is_valid_question"])
            self.assertEqual(row["question_count"], 0)
            request = self.send.call_args.args[0]
            self.assertEqual(request.full_url, "https://example.invalid/v1/responses")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Authorization"), "Bearer fake-private-key")
            body = json.loads(request.data)
            self.assertIs(body["stream"], True)
            self.assertIs(body["store"], False)
            self.assertEqual(body["reasoning"], {"effort": "low"})
            self.assertEqual(body["model"], "fake-model")
            self.assertTrue(body["instructions"])
            user, = body["input"]
            self.assertEqual(user["role"], "user")
            text, image = user["content"]
            self.assertEqual(text["type"], "input_text")
            self.assertEqual(image["type"], "input_image")
            prefix, data = image.pop("image_url").split(",")
            self.assertEqual(prefix, "data:image/png;base64")
            with Image.open(io.BytesIO(base64.b64decode(data))) as png:
                self.assertEqual(png.format, "PNG")
                self.assertEqual(png.size, size)
            payloads.append(body)
        self.assertEqual(*payloads)

    def test_order_review_usage_and_private_logs(self):
        self.send.return_value = response([
            {"stem": "原文 $\\frac{1}{2}$", "options": ["A. 甲", "（B）乙"]},
            {"stem": "下一题", "options": []},
        ], review=True)
        row = core.parse_image(self.image, "private-id")
        self.assertEqual(row["status"], "review")
        self.assertTrue(row["is_valid_question"])
        self.assertEqual(row["question_count"], 2)
        self.assertEqual(row["questions"][0], {"stem": "原文 $\\frac{1}{2}$", "options": ["甲", "乙"]})
        meta = row["meta"]
        self.assertEqual((meta["input_tokens"], meta["output_tokens"]), (100, 30))
        self.assertAlmostEqual(meta["cost_usd"], 0.00035)
        log, = self.logs()
        self.assertEqual(log["trace_id"], meta["trace_id"])
        self.assertEqual(len(log["image_sha256"]), 64)
        self.assertTrue(log["prompt_version"])
        for secret in ("private-id", "原文", "fake-private-key", "example.invalid", "base64"):
            self.assertNotIn(secret, str(log))

    def test_rate_limit_once_unknown_total(self):
        limited = HTTPError("private", 429, "secret", {}, None)
        self.send.side_effect = [limited, response([{"stem": "题", "options": []}])]
        with patch.object(core.time, "sleep") as sleep:
            row = core.parse_image(self.image, "a")
            sleep.assert_called_once_with(1)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["meta"]["attempts"], 2)
        self.assertIsNone(row["meta"]["cost_usd"])
        first, second = self.logs()
        self.assertEqual(first["error_type"], "rate_limit")
        self.assertIsNone(first["cost_usd"])
        self.assertAlmostEqual(second["cost_usd"], 0.00035)
        self.assertNotIn("secret", str([row, first, second]))

    def test_second_limit_stops(self):
        self.send.side_effect = [HTTPError("private", 429, "secret", {}, None) for _ in range(2)]
        with patch.object(core.time, "sleep"):
            row = core.parse_image(self.image, "a")
        self.assertEqual(row["status"], "error")
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(row["meta"]["error_type"], "rate_limit")

    def test_broken_stream_or_schema_is_not_rejection(self):
        for stream in (
            io.BytesIO(event("response.output_text.delta", delta='{"questions":[],"needs_review":false}')),
            io.BytesIO(event("response.failed", message="private")), io.BytesIO(b"data: invalid\n\n"),
            io.BytesIO(event("response.output_text.delta", delta='{"questions":[],"questions":[],"needs_review":false}')
                       + event("response.completed", response={})),
            response([{"stem": "", "options": []}]), response([{"stem": "题", "options": "A"}]),
            response([{"stem": "题", "options": [None]}]), response([], review="false"),
        ):
            with self.subTest(stream=stream):
                self.send.return_value = stream
                row = core.parse_image(self.image, "a")
                self.assertEqual(row["status"], "error")
                self.assertEqual(row["meta"]["error_type"], "invalid_response")
                self.assertEqual(row["questions"], [])
        self.assertAlmostEqual(self.logs()[-1]["cost_usd"], 0.00035)

    def test_missing_usage_or_price(self):
        self.send.side_effect = [response([], usage=False), response([])]
        self.assertIsNone(core.parse_image(self.image, "a")["meta"]["cost_usd"])
        del self.env["VLM_INPUT_USD_PER_M"]
        self.assertIsNone(core.parse_image(self.image, "a")["meta"]["cost_usd"])

    def test_preflight_and_network_failure(self):
        self.send.side_effect = TimeoutError("secret")
        row = core.parse_image(self.image, "a")
        self.assertEqual(row["meta"]["error_type"], "network_error")
        self.assertNotIn("secret", str([row, self.logs()]))
        del self.env["VLM_API_KEY"]
        for data, reason in ((self.image, "configuration"), (b"invalid", "invalid_image")):
            row = core.parse_image(data, "a")
            self.assertEqual(row["meta"]["error_type"], reason)
            self.assertEqual(row["meta"]["attempts"], 0)
        with self.assertRaises(ValueError):
            core.parse_image(self.image, "a", "unknown")
        self.send.assert_called_once()

    def test_cli_flush_continue_and_exclusive_output(self):
        for name, data in (("b.jpg", b"bad"), ("d.webp", picture("WEBP")), ("c.jpeg", picture("JPEG")),
                           ("a.PNG", self.image), ("ignored.txt", self.image)):
            (self.root / name).write_bytes(data)
        output = self.root / "out" / "result.jsonl"
        args = ["--images", str(self.root), "--output", str(output), "--profile", "small"]

        def send(*args, **kwargs):
            if self.send.call_count == 2:
                self.assertEqual(len(output.read_text().splitlines()), 2)
            return response([])

        self.send.side_effect = send
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(infer.main(args), 1)
            rows = [json.loads(line) for line in output.read_text().splitlines()]
            self.assertEqual([row["id"] for row in rows], list("abcd"))
            self.assertEqual([row["status"] for row in rows], ["rejected", "error", "rejected", "rejected"])
            self.assertTrue(all(row["meta"]["profile"] == "small" for row in rows))
            for existing in (output, self.root / "a.PNG", core.log_path()):
                before = existing.read_bytes()
                args[3] = str(existing)
                with self.assertRaises(SystemExit):
                    infer.main(args)
                self.assertEqual(existing.read_bytes(), before)

    def test_log_cannot_append_to_input_hardlink(self):
        source = self.root / "image.png"
        source.write_bytes(self.image)
        core.log_path().parent.mkdir()
        core.log_path().hardlink_to(source)
        self.send.return_value = response([])
        row = core.parse_image(self.image, "a")
        self.assertFalse(row["meta"]["log_written"])
        self.assertEqual(source.read_bytes(), self.image)

    def test_cli_duplicate_ids(self):
        (self.root / "same.png").write_bytes(self.image)
        (self.root / "same.jpg").write_bytes(self.image)
        output = self.root / "out.jsonl"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            infer.main(["--images", str(self.root), "--output", str(output)])
        self.assertFalse(output.exists())
        self.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
