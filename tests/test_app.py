import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import app


class AppTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.images = self.root / "images"
        self.images.mkdir()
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

    def test_only_matching_safe_replays_and_no_inference(self):
        row = {"id": "q_1-a", "status": "ok", "questions": [{"stem": r"$\sqrt{2}$", "options": []}]}
        keys = [row["id"], "../outside", "absent", "link", "bad"]
        lines = [json.dumps({**row, "id": key}) for key in keys]
        (self.root / "predictions.jsonl").write_text("bad json\n" + "\n".join(lines))
        outside = self.root / "outside.png"
        outside.write_bytes(app.PNG + b"outside")
        (self.images / "link.png").symlink_to(outside)
        (self.images / "unlisted.png").write_bytes(app.PNG)
        (self.images / "bad.png").write_text("not a PNG")
        image = self.images / "q_1-a.png"
        image.write_bytes(app.PNG + b"inside")
        self.start(replay=True)
        self.assertEqual(json.loads(self.request("/api/replays")[1]), [row["id"]])
        self.assertEqual(json.loads(self.request("/api/replays/q_1-a")[1]), row)
        self.assertEqual(self.request("/api/replays/q_1-a.png"), (200, image.read_bytes()))
        image.unlink()
        image.symlink_to(outside)
        for name in ("q_1-a.png", "link.png", "../outside.png", "unlisted.png", "%2e%2e%2foutside.png"):
            self.assertEqual(self.request("/api/replays/" + name)[0], 404)
        self.parse.assert_not_called()
