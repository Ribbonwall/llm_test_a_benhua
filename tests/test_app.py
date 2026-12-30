import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import app


def png(color="white"):
    buffer = io.BytesIO()
    Image.new("RGB", (1, 1), color).save(buffer, format="PNG")
    return buffer.getvalue()


def prediction(key, data):
    return {"id": key, "status": "ok", "questions": [],
            "meta": {"image_sha256": hashlib.sha256(data).hexdigest()}}


class AppTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.images = self.root / "images"
        self.images.mkdir()
        self.predictions = self.root / "predictions.jsonl"
        parser = patch.object(app, "parse_image")
        self.parse = parser.start()
        self.addCleanup(parser.stop)

    def start(self, replay=False):
        with patch.dict(os.environ, VLM_REPLAY_DIR=str(self.root) if replay else ""):
            server = app.make_server(0)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        self.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def request(self, path, body=None, **headers):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            if body is not None:
                headers.setdefault("Content-Type", "image/png")
            conn.request("GET" if body is None else "POST", path, body, headers)
            response = conn.getresponse()
            self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            return response.status, response.read()
        finally:
            conn.close()

    def test_assets_and_no_replays(self):
        self.start()
        for path in app.ASSETS:
            self.assertEqual(self.request(path)[0], 200)
        self.assertEqual(self.request("/api/replays"), (200, b"[]"))
        for path in ("/app.py", "/../parser_core.py", "/api/replays/../../app.py"):
            self.assertEqual(self.request(path)[0], 404)
        self.parse.assert_not_called()

    def test_only_local_katex_script_is_served(self):
        self.start()
        script = "/vendor/katex/katex.min.js"
        page = self.request("/")[1].decode()
        self.assertLess(page.index(script), page.index("/app.js"))
        status, body = self.request(script)
        self.assertEqual(status, 200)
        # Unmodified dist/katex.min.js from npm katex@0.19.5.
        self.assertEqual(hashlib.sha256(body).hexdigest(),
                         "0a286f25c75d7a63975a52e146b022e0df4913952f45b29286bf3755986c2ccd")
        for path in ("/vendor/katex/LICENSE", "/vendor/katex/katex.min.css", "/vendor/katex/../../app.py"):
            self.assertEqual(self.request(path)[0], 404)
        self.parse.assert_not_called()

    @unittest.skipUnless(shutil.which("node"), "Node.js needed to run browser script")
    def test_question_text_renders_only_paired_inline_math_and_preserves_fallbacks(self):
        # Exercise the vendored renderer with just the DOM operations it needs for MathML.
        script = r"""
        const assert = require('node:assert/strict');
        const tags = [], parts = [];
        const node = () => ({style: {}, appendChild() {}, setAttribute() {}, querySelector() {}});
        const context = {
          MathMLElement: class {},
          ResizeObserver: class { observe() {} },
          document: {
            compatMode: 'CSS1Compat', querySelector: node, createElement: node, createTextNode: node,
            createElementNS(ns, tag) { tags.push(tag); return node(); },
          },
        };
        context.window = context;
        for (const file of ['vendor/katex/katex.min.js', 'app.js']) {
          require('node:vm').runInNewContext(require('node:fs').readFileSync(file, 'utf8'), context);
        }
        const target = {append(...args) { parts.push(...args); }};
        const prefix = String.raw`<b> $$x$$ \$ \(y\) `;
        const invalid = String.raw` $\unknown$ `;
        const tail = ' $ $ $open\nend$';
        context.renderQuestionText(target, prefix + '$\\sqrt{2}$' + invalid + '$\\frac{1}{2}$' + tail);
        assert.deepEqual(parts.map(v => typeof v === 'string' ? v : v.className),
                         [prefix, 'formula', invalid, 'formula', tail]);
        assert.equal(tags.filter(t => t === 'math').length, 2);
        assert.ok(tags.includes('msqrt') && tags.includes('mfrac'));
        context.window.katex = undefined;
        context.renderQuestionText(target, '保持 $x$');
        assert.equal(parts.at(-1), '保持 $x$');
        """
        subprocess.run(["node", "-e", script], cwd=app.WEB, check=True, timeout=10)

    def test_raw_upload_profiles_and_status_passthrough(self):
        self.start()
        for profile, status in (("small", "review"), ("full", "rejected"), ("full", "error")):
            row = {"status": status, "questions": [], "meta": {"cost_usd": None, "trace_id": "test"}}
            self.parse.return_value = row
            code, body = self.request(f"/api/parse?profile={profile}", app.PNG,
                                      Origin=f"http://127.0.0.1:{self.port}")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body), row)
            data, sample_id, selected = self.parse.call_args.args
            self.assertEqual((data, selected), (app.PNG, profile))
            self.assertRegex(sample_id, r"^[0-9a-f]{32}$")

    def test_request_guards_and_sanitized_exception(self):
        self.start()
        path = "/api/parse?profile=full"
        for headers, status in [({"Origin": "https://elsewhere.invalid"}, 403),
                                ({"Host": "elsewhere.invalid"}, 403),
                                ({"Sec-Fetch-Site": "cross-site"}, 403),
                                ({"Content-Type": "text/plain"}, 415),
                                ({"Content-Length": "-1"}, 400),
                                ({"Content-Length": str(app.MAX_UPLOAD + 1)}, 413)]:
            self.assertEqual(self.request(path, app.PNG, **headers)[0], status)
        self.assertEqual(self.request(path, b"")[0], 400)
        self.assertEqual(self.request(path + "x", app.PNG)[0], 404)
        self.parse.assert_not_called()
        self.parse.side_effect = RuntimeError("private error")
        self.assertEqual(self.request(path, app.PNG), (500, b""))

    def assert_unavailable(self, *keys):
        for key in keys:
            for suffix in ("", ".png"):
                with self.subTest(key=key, suffix=suffix):
                    self.assertEqual(self.request("/api/replays/" + key + suffix), (404, b""))
        self.parse.assert_not_called()

    def test_only_matching_safe_replays_and_no_inference(self):
        data = png()
        row = prediction("q_1-a", data)
        row["questions"] = [{"stem": r"$\sqrt{2}$", "options": []}]
        lines = [row, prediction("../outside", data), prediction("absent", data),
                 prediction("link", data), prediction("bad", b"not a PNG")]
        self.predictions.write_text("bad json\n" + "\n".join(map(json.dumps, lines)))
        outside = self.root / "outside.png"
        outside.write_bytes(data)
        (self.images / "link.png").symlink_to(outside)
        (self.images / "unlisted.png").write_bytes(data)
        (self.images / "bad.png").write_bytes(b"not a PNG")
        image = self.images / "q_1-a.png"
        image.write_bytes(data)
        self.start(replay=True)
        self.assertEqual(json.loads(self.request("/api/replays")[1]), [row["id"]])
        self.assertEqual(json.loads(self.request("/api/replays/q_1-a")[1]), row)
        self.assertEqual(self.request("/api/replays/q_1-a.png"), (200, data))
        image.write_bytes(png("black"))
        self.assert_unavailable("q_1-a")
        image.unlink()
        self.assert_unavailable("q_1-a")
        image.symlink_to(outside)
        self.assert_unavailable("q_1-a", "link", "../outside", "unlisted", "%2e%2e%2foutside", "bad")

    def test_replays_require_matching_image_sha256(self):
        data = png()
        row = {"status": "ok", "questions": []}
        rows = [{**row, "id": "missing"}, {**row, "id": "empty", "meta": {}},
                {**row, "id": "invalid", "meta": {"image_sha256": 123}},
                prediction("mismatch", png("black"))]
        for item in rows:
            (self.images / (item["id"] + ".png")).write_bytes(data)
        self.predictions.write_text("\n".join(map(json.dumps, rows)))
        self.start(replay=True)
        self.assertEqual(self.request("/api/replays"), (200, b"[]"))
        self.assert_unavailable(*(item["id"] for item in rows))

    def test_duplicate_ids_reject_entire_group_even_with_invalid_rows(self):
        data = png()
        rows = [prediction("same", data)] * 3 + [
            {"id": "first"}, prediction("first", data), prediction("unique", data),
            prediction("last", data), prediction("last", png("black"))]
        for key in ("same", "first", "last", "unique"):
            (self.images / f"{key}.png").write_bytes(data)
        self.predictions.write_text("\n".join(map(json.dumps, rows)))
        self.start(replay=True)
        self.assertEqual(json.loads(self.request("/api/replays")[1]), ["unique"])
        self.assert_unavailable("same", "first", "last")

    def test_replay_file_and_response_limits(self):
        data = png()
        (self.images / "valid.png").write_bytes(data)
        (self.images / "large.png").write_bytes(data + b"x")
        (self.images / "escaped.png").write_bytes(data)
        (self.images / "padded.png").write_bytes(data)
        escaped = {**prediction("escaped", data), "note": "题" * 100}
        rows = [prediction("valid", data), prediction("large", data + b"x"), escaped]
        lines = [json.dumps(row, ensure_ascii=False) for row in rows]
        lines.append(json.dumps(prediction("padded", data)).ljust(513))
        raw = "\n".join(lines).encode()
        self.predictions.write_bytes(raw)
        with patch.object(app, "MAX_PREDICTIONS", len(raw) - 1):
            self.assertEqual(app.load_replays(str(self.root)), {})
        with patch.object(app, "MAX_UPLOAD", len(data)), patch.object(app, "MAX_REPLAY_ROW", 512):
            self.start(replay=True)
            self.assertEqual(json.loads(self.request("/api/replays")[1]), ["valid"])
            self.assert_unavailable("large", "escaped", "padded")
            self.assertEqual(self.request("/api/replays/valid.png"), (200, data))
            with patch.object(app, "MAX_UPLOAD", len(data) - 1):
                self.assert_unavailable("valid")
