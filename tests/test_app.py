import base64
import hashlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, Mock, patch

from PIL import Image

import app
import cpu_ocr

HYBRID = "/api/hybrid?profile=full&model=gpt-6.3-astra&effort=ultra&teach=1"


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

    def start(self, replay=False, model="", models="", paddle=""):
        with patch.dict(os.environ, VLM_REPLAY_DIR=str(self.root) if replay else "",
                        VLM_MODEL=model, VLM_MODELS=models, PADDLE_MODELS_DIR=paddle):
            server = app.make_server(0)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        self.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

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

    def test_only_local_preview_scripts_are_served(self):
        self.start()
        script = "/vendor/katex/katex.min.js"
        page = self.request("/")[1].decode()
        self.assertLess(page.index(script), page.index("/app.js"))
        status, body = self.request(script)
        self.assertEqual(status, 200)
        # Unmodified dist/katex.min.js from npm katex@0.19.5.
        self.assertEqual(hashlib.sha256(body).hexdigest(),
                         "0a286f25c75d7a63975a52e146b022e0df4913952f45b29286bf3755986c2ccd")
        script = "/vendor/markdown-it/markdown-it.umd.min.js"
        self.assertLess(page.index(script), page.index("/app.js"))
        status, body = self.request(script)
        self.assertEqual(status, 200)
        # Unmodified dist/browser/markdown-it.umd.min.js from npm markdown-it@15.3.0.
        self.assertEqual(hashlib.sha256(body).hexdigest(),
                         "d8cd5e99cbd1d729ca6baf67f749bccf02dcddd3e894edb7b4b302c6c45f8224")
        for path in ("/vendor/markdown-it/LICENSE", "/vendor/katex/LICENSE",
                     "/vendor/katex/katex.min.css", "/vendor/katex/../../app.py"):
            self.assertEqual(self.request(path)[0], 404)
        self.parse.assert_not_called()

    @unittest.skipUnless(shutil.which("node"), "Node.js needed to run browser script")
    def test_question_preview(self):
        script = Path(__file__).with_name("question_preview.js")
        subprocess.run(["node", script], cwd=app.WEB, check=True, timeout=10)

    def test_question_reflow_at_all_web_output_boundaries(self):
        data = png()
        row = prediction("old", data)
        row["questions"] = [
            {"stem": "小\n朋友", "options": ["一\n人", "两人"], "answer": "不\n改",
             "display": {"stem_md": "小\n朋友有______人．", "options_md": ["一\n人", "两人"],
                         "explanation_md": "保留\n换行"}},
            {"stem": "大\n朋友", "options": []},
        ]
        original = json.dumps(row)
        self.predictions.write_text(original)
        (self.images / "old.png").write_bytes(data)
        server = self.start(replay=True, model="gpt-6.3-astra")
        server.cpu = Mock(has_layout=True)
        server.cpu.parse.return_value = self.parse.return_value = row
        hybrid = Mock()
        hybrid.run.return_value = row
        expected = dict(row, questions=[
            {"stem": "小朋友", "options": ["一人", "两人"], "answer": "不\n改",
             "display": {"stem_md": "小朋友有______人．", "options_md": ["一人", "两人"],
                         "explanation_md": "保留\n换行"}},
            {"stem": "大朋友", "options": []},
        ])
        with patch.dict(sys.modules, hybrid=hybrid):
            for path in ("/api/replays/old", "/api/parse?profile=full",
                         "/api/parse?profile=full&model=gpt-6.3-astra&effort=ultra",
                         "/api/parse?profile=full&model=paddle-cpu&effort=low",
                         "/api/parse?profile=full&model=paddle-layout&effort=low", HYBRID):
                with self.subTest(path=path):
                    status, body = self.request(path, None if path.startswith("/api/replays/") else data)
                    self.assertEqual(status, 200)
                    if path == HYBRID:
                        self.assertEqual(json.loads(body.splitlines()[-1]), {"stage": "done", "result": expected})
                    else:
                        self.assertEqual(json.loads(body), expected)
        self.assertEqual(json.dumps(row), original)
        self.assertEqual(self.predictions.read_text(), original)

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

    def start_models(self):
        efforts = {"base": ("low",), "glm-5.3-flash": ("low", "medium", "high")}
        with patch.object(app.core, "efforts_for", efforts.__getitem__, create=True):
            self.start(model=" base ", models=" glm-5.3-flash,base, ,paddle-cpu,paddle-layout,glm-5.3-flash")

    def test_methods_and_explicit_parse(self):
        self.start_models()
        status, body = self.request("/api/methods")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {
            "models": ["base", "glm-5.3-flash"], "default_model": "base", "cpu": False,
            "efforts": {"base": ["low"], "glm-5.3-flash": ["low", "medium", "high"]},
        })
        self.assertEqual(self.request("/api/methods", Origin="https://elsewhere.invalid")[0], 403)
        self.parse.assert_not_called()
        data = png()
        self.parse.return_value = {"status": "ok"}
        path = "/api/parse?profile=small&model=glm-5.3-flash&effort=high"
        self.assertEqual(self.request(path, data)[0], 200)
        self.parse.assert_called_once_with(data, ANY, "small", model_override="glm-5.3-flash",
                                           effort="high", with_figures=True)
        self.assertRegex(self.parse.call_args.args[1], r"^[0-9a-f]{32}$")

    def test_reject_unavailable_or_ambiguous_methods(self):
        self.start_models()
        for query in ("profile=full&model=base&effort=high", "profile=full&model=paddle-cpu&effort=low",
                      "profile=small&model=base%20&effort=low", "profile=full&model=BASE&effort=low",
                      "profile=small&model=base", "profile=small&effort=low", "profile=full&profile=full",
                      "profile=small&model=base&effort=low&model=base", "profile=full&foo=bar",
                      "profile=large&model=base&effort=low", "profile=full&model=base&effort=low&effort=low"):
            with self.subTest(query=query):
                self.assertEqual(self.request("/api/parse?" + query, app.PNG)[0], 400)
        self.parse.assert_not_called()

    def test_cpu_requires_models_and_dependencies(self):
        with patch.object(app, "find_spec", return_value=True):
            with patch.dict(os.environ, PADDLE_MODELS_DIR=str(self.root)):
                self.assertIsNone(app.configured_cpu())
        for model in (cpu_ocr.DET, cpu_ocr.REC):
            (self.root / (model + "_infer")).mkdir()
        (self.root / "PP-DocLayoutV4_infer").mkdir()
        with patch.object(app, "find_spec", side_effect=lambda name: name == "paddleocr"):
            self.start(paddle=str(self.root))
        self.assertEqual(json.loads(self.request("/api/methods")[1]),
                         {"models": [], "default_model": "", "cpu": False, "efforts": {}})
        status, body = self.request("/api/parse?profile=full&model=paddle-layout&effort=low", png())
        self.assertEqual(status, 400)
        self.assertIn("paddle", json.loads(body)["error"])
        self.parse.assert_not_called()

    def test_reserved_models_cannot_be_default_vlm(self):
        self.start(model=" paddle-layout ", models="paddle-cpu")
        self.assertEqual(json.loads(self.request("/api/methods")[1])["models"], [])
        for name in ("paddle-layout", "paddle-cpu"):
            with patch.dict(os.environ, VLM_MODEL=f" {name} "):
                self.assertEqual(self.request("/api/parse?profile=full", png())[0], 400)
        self.parse.assert_not_called()

    def test_layout_shares_locked_engine_and_full_image_for_both_profiles(self):
        for name in (cpu_ocr.DET, cpu_ocr.REC, "PP-DocLayoutV4"):
            (self.root / f"{name}_infer").mkdir()
        with patch.object(app, "find_spec", return_value=True):
            server = self.start(paddle=str(self.root))
        data = png()
        paths = []
        layout = Mock()

        def transcribe(engine, detector, path):
            self.assertTrue(server.cpu.lock.locked())
            self.assertIs(engine, load.return_value)
            self.assertIs(detector, layout.load_layout.return_value)
            self.assertEqual(path.suffix, ".png")
            self.assertEqual(path.read_bytes(), data)
            paths.append(path)
            return prediction(path.stem, data)

        layout.transcribe.side_effect = transcribe
        route = "/api/parse?profile={}&model=paddle-layout&effort="
        with (
            patch.dict(sys.modules, layout_ocr=layout),
            patch.object(cpu_ocr, "load_engine") as load,
            patch.object(cpu_ocr, "transcribe", return_value=prediction("old", data)) as plain,
        ):
            self.assertEqual(json.loads(self.request("/api/methods")[1]),
                             {"models": [], "default_model": "", "cpu": True, "layout": True, "efforts": {}})
            self.assertEqual(self.request(route.format("full") + "high", data)[0], 400)
            self.assertEqual(self.request(route.format("small") + "low", b"invalid")[0], 400)
            load.assert_not_called()
            self.assertEqual(self.request("/api/parse?profile=full&model=paddle-cpu&effort=low", data)[0], 200)
            plain.assert_called_once_with(load.return_value, ANY)
            layout.load_layout.assert_not_called()
            for profile in ("full", "small"):
                status, body = self.request(route.format(profile) + "low", data)
                self.assertEqual(status, 200)
                row = json.loads(body)
                self.assertEqual(row["meta"]["model"], "paddle-layout")
                self.assertEqual(row["id"], paths[-1].stem)
                self.assertFalse(paths[-1].exists())
            load.assert_called_once()
            layout.load_layout.assert_called_once_with(self.root)
            self.assertEqual(len(set(paths)), 2)
        self.parse.assert_not_called()

    def test_layout_missing_dependency_is_sanitized(self):
        for name in (cpu_ocr.DET, cpu_ocr.REC, "PP-DocLayoutV4"):
            (self.root / f"{name}_infer").mkdir()
        layout = Mock()
        layout.load_layout.side_effect = ImportError("private")
        with (patch.object(app, "find_spec", return_value=True), patch.object(cpu_ocr, "load_engine"),
              patch.dict(sys.modules, layout_ocr=layout)):
            self.start(paddle=str(self.root))
            status, body = self.request("/api/parse?profile=full&model=paddle-layout&effort=low", png())
            self.assertEqual(status, 503)
            self.assertIn("paddleocr", json.loads(body)["error"])
            self.assertNotIn(b"private", body)
            layout.transcribe.assert_not_called()
        self.parse.assert_not_called()

    def test_cpu_lazy_cached_and_temporary_image(self):
        det, rec = (self.root / (name + "_infer") for name in (cpu_ocr.DET, cpu_ocr.REC))
        det.mkdir()
        rec.mkdir()
        data = png()
        ids = set()
        engine = Mock()
        engine.predict.return_value = [{"rec_boxes": [[0, 0, 1, 1]], "rec_texts": ["1. 多少？"]}]
        with (
            patch.object(app, "find_spec", return_value=True),
            patch.object(cpu_ocr, "load_engine", return_value=engine) as load,
            patch.object(cpu_ocr, "_write_log", return_value=True),
        ):
            self.start(paddle=str(self.root))
            methods = json.loads(self.request("/api/methods")[1])
            self.assertTrue(methods["cpu"])
            self.assertNotIn("layout", methods)
            self.assertEqual(self.request("/api/parse?profile=full&model=paddle-layout&effort=low", data)[0], 400)
            path = "/api/parse?profile=full&model=paddle-cpu&effort="
            self.assertEqual(self.request(path + "medium", data)[0], 400)
            self.assertEqual(self.request(path + "low", b"not an image")[0], 400)
            load.assert_not_called()
            with ThreadPoolExecutor(2) as pool:
                requests = [pool.submit(self.request, path + "low", data) for _ in range(2)]
            for request in requests:
                status, body = request.result()
                self.assertEqual(status, 200)
                row = json.loads(body)
                self.assertEqual(row["meta"]["model"], "paddle-cpu")
                self.assertEqual(row["meta"]["image_sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual(row["questions"][0]["question_id"], row["id"] + "#1")
                ids.add(row["id"])
            paths = [Path(call.args[0]) for call in engine.predict.call_args_list]
            self.assertEqual(len(ids), 2)
            self.assertEqual({path.stem for path in paths}, ids)
            self.assertFalse(any(path.exists() for path in paths))
            load.assert_called_once_with(det, rec)
            with patch.object(cpu_ocr, "transcribe", side_effect=RuntimeError("private")) as transcribe:
                self.assertEqual(self.request(path + "low", data), (500, b""))
                self.assertFalse(transcribe.call_args.args[1].exists())
        self.parse.assert_not_called()

    def test_hybrid_requires_layout_and_explicit_allowed_vlm_args(self):
        server = self.start(model="gpt-6.3-astra", models="base")
        data = png()
        for cpu in (None, Mock(has_layout=False)):
            server.cpu = cpu
            self.assertNotIn("hybrid", json.loads(self.request("/api/methods")[1]))
            self.assertEqual(self.request(HYBRID, data)[0], 400)
        server.cpu = Mock(has_layout=True)
        self.assertIs(json.loads(self.request("/api/methods")[1])["hybrid"], True)
        for path in ("/api/hybrid", "/api/hybrid?profile=full&teach=1", HYBRID.replace("&teach=1", ""),
                     HYBRID.replace("profile=full&", ""), HYBRID.replace("&model=gpt-6.3-astra", ""),
                     HYBRID.replace("&effort=ultra", ""), HYBRID.replace("full", "large"),
                     HYBRID.replace("gpt-6.3-astra", "unknown"), HYBRID.replace("gpt-6.3-astra", "base"),
                     HYBRID.replace("teach=1", "teach="), HYBRID.replace("teach=1", "teach=true"),
                     HYBRID.replace("teach=1", "teach=2"), HYBRID.replace("teach=1", "effort=low"),
                     HYBRID + "&teach=0", HYBRID + "&foo=bar", HYBRID.replace("hybrid", "parse"),
                     *(f"/api/hybrid?profile=full&model={cpu}&effort=low&teach=0" for cpu in app.CPU_MODELS)):
            with self.subTest(path=path):
                self.assertEqual(self.request(path, data)[0], 400)
        self.assertEqual(self.request(HYBRID, data, Origin="https://elsewhere.invalid")[0], 403)
        self.assertEqual(self.request(HYBRID, data, **{"Content-Type": "text/plain"})[0], 415)
        with patch.object(app, "MAX_UPLOAD", len(data) - 1):
            self.assertEqual(self.request(HYBRID, data)[0], 413)
        self.assertEqual(self.request(HYBRID, b"invalid")[0], 400)
        server.efforts.clear()
        self.assertNotIn("hybrid", json.loads(self.request("/api/methods")[1]))
        self.assertEqual(self.request(HYBRID, data)[0], 400)
        server.cpu.parse.assert_not_called()
        self.parse.assert_not_called()

    def test_hybrid_streams_before_layout_and_runs_unlocked(self):
        server = self.start(model="gpt-6.3-astra")
        (self.root / "PP-DocLayoutV4_infer").mkdir()
        server.cpu = app.CPUParser(self.root / "det", self.root / "rec")
        data = png()
        layout = Mock()
        release = threading.Event()
        events = [{"stage": stage, "order": 1, "total": 1} for stage in ("layout", "transcribe", "enrich")]
        result = {"status": "review", "notice": "核对\n题目"}

        def transcribe(engine, detector, path):
            self.assertTrue(server.cpu.lock.locked())
            self.assertTrue(release.wait(3))
            self.assertEqual(path.read_bytes(), data)
            self.assertEqual(path.suffix, ".png")
            return prediction(path.stem, data)

        def run(*args, progress, check_connected):
            self.assertFalse(server.cpu.lock.locked())
            for event in events:
                progress(event)
            return result

        layout.transcribe.side_effect = transcribe
        hybrid = Mock()
        hybrid.run.side_effect = run
        with (patch.dict(sys.modules, hybrid=hybrid, layout_ocr=layout), patch.object(cpu_ocr, "load_engine")):
            for profile, teach in (("full", True), ("small", False)):
                path = HYBRID.replace("full", profile).replace("teach=1", f"teach={int(teach)}")
                release.clear()
                conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
                try:
                    conn.request("POST", path, data, {"Content-Type": "image/png"})
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.getheader("Content-Type"), "application/x-ndjson;charset=utf-8")
                    self.assertEqual(response.getheader("Connection"), "close")
                    self.assertIsNone(response.getheader("Content-Length"))
                    self.assertEqual(json.loads(response.readline()), {"stage": "layout", "order": 0, "total": 0})
                    release.set()
                    body = response.read()
                    self.assertTrue(body.endswith(b"\n"))
                    self.assertEqual(list(map(json.loads, body.splitlines())),
                                     events + [{"stage": "done", "result": result}])
                finally:
                    release.set()
                    conn.close()
                args = hybrid.run.call_args.args
                self.assertEqual(args, (data, ANY, "gpt-6.3-astra", "ultra", profile, teach))
                self.assertIs(args[-1], teach)
                self.assertEqual(args[1]["meta"]["model"], app.LAYOUT_MODEL)
                self.assertRegex(args[1]["id"], r"^[0-9a-f]{32}$")
        self.parse.assert_not_called()

    def test_hybrid_stream_errors_are_terminal_and_sanitized(self):
        server = self.start(model="gpt-6.3-astra")
        server.cpu = Mock(has_layout=True)
        hybrid = Mock()
        with patch.dict(sys.modules, hybrid=hybrid):
            for layout_error, run_error in ((ImportError("private"), None), (None, ConnectionError("private")),
                                            (None, None)):
                server.cpu.parse.side_effect = layout_error
                hybrid.run.side_effect = run_error
                hybrid.run.return_value = {"private": float("nan")}
                status, body = self.request(HYBRID, png())
                self.assertEqual(status, 200)
                self.assertNotIn(b"private", body)
                first, last = map(json.loads, body.splitlines())
                self.assertEqual(first["stage"], "layout")
                self.assertEqual(last["stage"], "error")
                self.assertRegex(last["notice"], r"[\u4e00-\u9fff]")
        self.assertEqual(hybrid.run.call_count, 2)

    def test_hybrid_disconnect_stops_before_next_request(self):
        handler = object.__new__(app.Handler)
        handler.response_headers = Mock()
        handler.server = Mock()
        hybrid = Mock()
        next_request = Mock()

        def run(*args, progress, check_connected):
            progress({"stage": "transcribe", "order": 1, "total": 1})
            next_request()

        hybrid.run.side_effect = run
        for during_layout in (True, False):
            client, handler.connection = socket.socketpair()
            with client, handler.connection, patch.dict(sys.modules, hybrid=hybrid):
                handler.wfile = Mock()
                if during_layout:
                    handler.server.cpu.parse.side_effect = lambda *args: client.close()
                else:
                    handler.server.cpu.parse.side_effect = None
                    handler.wfile.write.side_effect = [None, BrokenPipeError()]
                handler.stream_hybrid(png(), "id", ".png", "base", "low", "full", True)
                self.assertEqual(hybrid.run.call_count, int(not during_layout))
                next_request.assert_not_called()

    def enrich_payload(self, data):
        return {"image": base64.b64encode(data).decode(), "image_sha256": hashlib.sha256(data).hexdigest(),
                "model": "glm-5.3-flash", "effort": "high",
                "question": {"question_id": "abc#1", "order": 1, "stem": "如图", "options": ["a", "b"],
                             "figures": [{"bbox": [20, 40, 230, 250], "caption": ""}]}}

    def post_enrich(self, payload, **headers):
        headers.setdefault("Content-Type", "application/json; charset=utf-8")
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return self.request("/api/enrich", body, **headers)

    def test_enrich_forwards_verified_image_and_single_question(self):
        self.start_models()
        data = png()
        payload = self.enrich_payload(data)
        result = {"status": "review", "answer": "A", "notice": "请核对"}
        enrich = Mock(return_value=result)
        with patch.dict(sys.modules, enrich=SimpleNamespace(enrich=enrich)):
            plain = payload["question"].copy()
            del plain["figures"]
            for question in (plain, payload["question"], dict(plain, figures=[], option_labels=["A", "B"]),
                             dict(plain, figures=[{"bbox": [0, 1.5, 1000, 1000], "caption": "图"}])):
                code, body = self.post_enrich(dict(payload, question=question))
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(body), result)
                enrich.assert_called_with(data, question, "glm-5.3-flash", "high")
            enrich.side_effect = RuntimeError("private")
            self.assertEqual(self.post_enrich(payload), (500, b""))
        self.parse.assert_not_called()

    def test_enrich_guards_before_inference(self):
        self.start_models()
        data = png()
        payload = self.enrich_payload(data)
        enrich = Mock()
        with patch.dict(sys.modules, enrich=SimpleNamespace(enrich=enrich)):
            self.assertEqual(self.post_enrich(payload, Origin="https://elsewhere.invalid")[0], 403)
            self.assertEqual(self.post_enrich(payload, **{"Content-Type": "text/plain"})[0], 415)
            with patch.object(app, "MAX_UPLOAD", len(data) - 1):
                self.assertEqual(self.post_enrich(payload)[0], 413)
            self.assertEqual(self.post_enrich(payload, **{"Content-Length": "20000000"})[0], 413)
            for bad in (b"{", b"[]", b'{"model":"base",' + json.dumps(payload).encode()[1:],
                        self.enrich_payload(b"not an image"), dict(payload, image_sha256="0" * 64),
                        dict(payload, image="data:image/png;base64," + payload["image"]),
                        dict(payload, image=payload["image"] + "!"), dict(payload, model="paddle-cpu"),
                        dict(payload, model="paddle-layout", effort="low"), dict(payload, model="base"),
                        dict(payload, model=[]), dict(payload, model="unknown"),
                        dict(payload, effort="extra"), dict(payload, question=[]), dict(payload, extra=True)):
                self.assertEqual(self.post_enrich(bad)[0], 400)
            for changes in ({"order": True}, {"question_id": "abc#2"}, {"stem": " "}, {"options": [1]},
                            {"option_labels": ["B", "A"]}, {"figures": {}}, {"figures": [None]},
                            {"figures": [{"bbox": [0, 0, 1, 1], "caption": 123}]}, {"answer": "A"}):
                question = dict(payload["question"], **changes)
                self.assertEqual(self.post_enrich(dict(payload, question=question))[0], 400)
            for bbox in ([0, 0, 1], [1, 0, 1, 1], [0, 2, 1, 1], [0, 0, 1001, 1], [-1, 0, 1, 1],
                         [False, 0, 1, 1], [0, 0, float("nan"), 1], [0, 0, "1", 1]):
                payload["question"]["figures"][0]["bbox"] = bbox
                self.assertEqual(self.post_enrich(payload)[0], 400)
            enrich.assert_not_called()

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

    def test_replay_ignores_malformed_question_fields_during_reflow(self):
        data = png()
        row = prediction("legacy", data)
        row["questions"] = [None, {"stem": [], "options": [None], "display": 3}, {"stem": "小\n朋友"}]
        self.predictions.write_text(json.dumps(row))
        (self.images / "legacy.png").write_bytes(data)
        self.start(replay=True)
        status, body = self.request("/api/replays/legacy")
        self.assertEqual(status, 200)
        row["questions"][-1]["stem"] = "小朋友"
        self.assertEqual(json.loads(body), row)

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
