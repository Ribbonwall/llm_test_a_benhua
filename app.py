"""题页 · local question review desk."""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import select
import socket
import stat
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import parse_qsl

from PIL import Image

import parser_core as core
from parser_core import PROFILES, ClientDisconnected, parse_image
from reflow import web_result
from result_contract import _option_labels

WEB = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.css": ("app.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/vendor/markdown-it/markdown-it.umd.min.js": ("vendor/markdown-it/markdown-it.umd.min.js", "text/javascript"),
    "/vendor/katex/katex.min.js": ("vendor/katex/katex.min.js", "text/javascript"),
}
CPU_MODEL = "paddle-cpu"
LAYOUT_MODEL = "paddle-layout"
CPU_MODELS = (CPU_MODEL, LAYOUT_MODEL)
MAX_UPLOAD = 10 * 1024 * 1024
MAX_ENRICH_FIELDS = 1024 * 1024
MAX_PREDICTIONS = 16 * 1024 * 1024
MAX_REPLAY_ROW = 1024 * 1024
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
PNG = b"\x89PNG\r\n\x1a\n"


def read_replay_file(path: Path, limit: int) -> bytes:
    try:
        info = path.lstat()
        if (path.parent.is_symlink() or not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1 or info.st_size > limit):
            return b""
        with path.open("rb") as source:
            data = source.read(limit + 1)
        return data if len(data) <= limit else b""
    except OSError:
        return b""


def replay_png(path: Path, digest: str) -> bytes:
    data = read_replay_file(path, MAX_UPLOAD)
    if data.startswith(PNG) and hashlib.sha256(data).hexdigest() == digest:
        return data
    return b""


def load_replays(directory: str | None) -> dict:
    if not directory:
        return {}
    root = Path(directory)
    source = read_replay_file(root / "predictions.jsonl", MAX_PREDICTIONS)
    rows = {}
    seen = set()
    for line in io.BytesIO(source):
        try:
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                continue
            key = row["id"]
            if not SAFE_ID.fullmatch(key):
                continue
            # Even an invalid prediction makes another row with this ID ambiguous.
            if key in seen:
                rows.pop(key, None)
                continue
            seen.add(key)
            if len(line) > MAX_REPLAY_ROW or row.get("status") not in ("ok", "review", "rejected", "error"):
                continue
            if not isinstance(row.get("questions"), list) or not isinstance(row.get("meta"), dict):
                continue
            digest = row["meta"].get("image_sha256")
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                continue
            body = json.dumps(web_result(row), allow_nan=False).encode()
            image = root / "images" / f"{key}.png"
            if len(body) <= MAX_REPLAY_ROW and replay_png(image, digest):
                rows[key] = (body, image, digest)
        except (ValueError, RecursionError):
            continue
    return rows


def configured_models() -> list[str]:
    configured = os.getenv("VLM_MODEL", "") + "," + os.getenv("VLM_MODELS", "")
    names = (name.strip() for name in configured.split(","))
    return list(dict.fromkeys(name for name in names if name and name not in CPU_MODELS))


def image_suffix(data: bytes) -> str:
    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as image:
            if image.width * image.height > 40_000_000 or getattr(image, "is_animated", False):
                raise ValueError
            image.verify()
            return {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}[image.format]
    except Exception as exc:
        raise ValueError from exc


class CPUParser:
    def __init__(self, det: Path, rec: Path):
        self.det, self.rec = det, rec
        self.lock = threading.Lock()
        self.engine = None
        self.layout = None

    @property
    def has_layout(self) -> bool:
        return (self.det.parent / "PP-DocLayoutV4_infer").is_dir()

    def parse(self, data: bytes, sample_id: str, suffix: str, model: str = CPU_MODEL) -> dict:
        import cpu_ocr

        # Paddle predictors are shared; serialize inference as well as initialization.
        with self.lock:
            if self.engine is None:
                self.engine = cpu_ocr.load_engine(self.det, self.rec)
            with tempfile.TemporaryDirectory() as directory:
                # transcribe derives both the row ID and question IDs from the stem.
                path = Path(directory) / (sample_id + suffix)
                path.write_bytes(data)
                if model == LAYOUT_MODEL:
                    import layout_ocr

                    if self.layout is None:
                        self.layout = layout_ocr.load_layout(self.det.parent)
                    row = layout_ocr.transcribe(self.engine, self.layout, path)
                else:
                    row = cpu_ocr.transcribe(self.engine, path)
        row["meta"]["model"] = model
        return row


def configured_cpu() -> CPUParser | None:
    root = os.getenv("PADDLE_MODELS_DIR", "").strip()
    if not root or not find_spec("paddleocr") or not find_spec("paddle"):
        return None
    import cpu_ocr

    det, rec = (Path(root) / f"{name}_infer" for name in (cpu_ocr.DET, cpu_ocr.REC))
    return CPUParser(det, rec) if det.is_dir() and rec.is_dir() else None


def valid_text(value) -> bool:
    if not isinstance(value, str) or not value.strip() or core._CONTROL.search(value):
        return False
    value.encode("utf-8")  # Reject unpaired surrogates.
    return True


def validate_question(question: dict) -> None:
    required = {"question_id", "order", "stem", "options"}
    if not isinstance(question, dict) or not required <= question.keys() <= required | {"figures", "option_labels"}:
        raise ValueError
    order, key = question["order"], question["question_id"]
    if type(order) is not int or order < 1 or not isinstance(key, str):
        raise ValueError
    sample_id, _, number = key.partition("#")
    if not SAFE_ID.fullmatch(sample_id) or number != str(order):
        raise ValueError
    options = question["options"]
    if not valid_text(question["stem"]) or not isinstance(options, list) or not all(map(valid_text, options)):
        raise ValueError
    if "option_labels" in question and question["option_labels"] != _option_labels(options):
        raise ValueError
    figures = question.get("figures", [])
    if not isinstance(figures, list):
        raise ValueError
    for figure in figures:
        if not isinstance(figure, dict) or set(figure) != {"bbox", "caption"}:
            raise ValueError
        if figure["caption"] != "" and not valid_text(figure["caption"]):
            raise ValueError
        box = figure["bbox"]
        if not isinstance(box, list) or len(box) != 4 or any(type(n) not in (int, float) for n in box):
            raise ValueError
        x1, y1, x2, y2 = box
        if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
            raise ValueError


def enrich_args(body: bytes, efforts: dict) -> tuple:
    payload = json.loads(body.decode(), object_pairs_hook=core._unique_fields)
    if not isinstance(payload, dict) or set(payload) != {"image", "image_sha256", "question", "model", "effort"}:
        raise ValueError
    model, effort = payload["model"], payload["effort"]
    if not isinstance(model, str) or effort not in efforts.get(model, ()):
        raise ValueError
    encoded = payload["image"]
    if not isinstance(encoded, str) or not encoded:
        raise ValueError
    if len(body) - len(encoded) > MAX_ENRICH_FIELDS:
        raise OverflowError
    data = base64.b64decode(encoded, validate=True)
    if len(data) > MAX_UPLOAD:
        raise OverflowError
    if hashlib.sha256(data).hexdigest() != payload["image_sha256"]:
        raise ValueError
    question = payload["question"]
    validate_question(question)
    image_suffix(data)
    return data, question, model, effort


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def response_headers(self, status, mime, length=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        if length is None:
            self.close_connection = True
            self.send_header("Connection", "close")
        else:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; "
                         "base-uri 'none'; frame-ancestors 'none'; object-src 'none'; form-action 'self'")
        self.end_headers()

    def reply(self, status, data=b"", mime="application/json"):
        self.response_headers(status, mime, len(data))
        self.wfile.write(data)

    def local(self):
        port = self.server.server_port
        host = self.headers.get("Host")
        return (self.headers.get_all("Host") == [host]
                and host in (f"127.0.0.1:{port}", f"localhost:{port}")
                and self.headers.get_all("Origin", []) in ([], [f"http://{host}"])
                and self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))

    def do_GET(self):
        if not self.local():
            return self.reply(403)
        if self.path in ASSETS:
            name, mime = ASSETS[self.path]
            return self.reply(200, (WEB / name).read_bytes(), mime + "; charset=utf-8")
        if self.path == "/api/methods":
            models = list(self.server.efforts)
            methods = dict(models=models, default_model=models[0] if models else "",
                           cpu=self.server.cpu is not None, efforts=self.server.efforts)
            if self.server.cpu is not None and self.server.cpu.has_layout:
                methods["layout"] = True
                if models:
                    methods["hybrid"] = True
            return self.reply(200, json.dumps(methods).encode())
        rows = self.server.replays
        if self.path == "/api/replays":
            return self.reply(200, json.dumps(list(rows)).encode())
        if self.path.startswith("/api/replays/"):
            key = self.path.removeprefix("/api/replays/")
            replay = rows.get(key.removesuffix(".png"))
            if replay:
                body, path, digest = replay
                image = replay_png(path, digest)
                if image:
                    if key.endswith(".png"):
                        return self.reply(200, image, "image/png")
                    return self.reply(200, body)
        self.reply(404)

    def read_body(self, types: tuple[str, ...], limit: int) -> bytes | None:
        if len(self.headers.get_all("Content-Type", [])) != 1 or self.headers.get_content_type() not in types:
            return self.reply(415)
        length = self.headers.get("Content-Length", "")
        if ("Transfer-Encoding" in self.headers or self.headers.get_all("Content-Length") != [length]
                or not re.fullmatch(r"[0-9]{1,12}", length) or int(length) == 0):
            return self.reply(400)
        if int(length) > limit:
            return self.reply(413)
        data = self.rfile.read(int(length))
        if len(data) != int(length):
            return self.reply(400)
        return data

    def post_enrich(self):
        limit = 4 * ((MAX_UPLOAD + 2) // 3) + MAX_ENRICH_FIELDS
        body = self.read_body(("application/json",), limit)
        if body is None:
            return
        try:
            args = enrich_args(body, self.server.efforts)
        except OverflowError:
            return self.reply(413)
        except (ValueError, RecursionError):
            return self.reply(400)
        from enrich import enrich
        return enrich(*args)

    def post_parse(self, query: str, *, hybrid=False):
        try:
            params = core._unique_fields(parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                                                   errors="strict", max_num_fields=4 if hybrid else 3))
        except ValueError:
            return self.reply(400)
        profile = params.get("profile")
        model = params.get("model")
        effort = params.get("effort")
        if hybrid:
            teach = params.pop("teach", None)
            if (teach not in ("0", "1") or model in CPU_MODELS
                    or self.server.cpu is None or not self.server.cpu.has_layout):
                return self.reply(400)
        if not hybrid and set(params) == {"profile"}:
            if profile not in PROFILES:
                return self.reply(404)
            if os.getenv("VLM_MODEL", "").strip() in CPU_MODELS:
                return self.reply(400)
        elif set(params) != {"profile", "model", "effort"} or profile not in PROFILES:
            return self.reply(400)
        elif model in CPU_MODELS:
            if effort != "low":
                return self.reply(400)
            if self.server.cpu is None:
                return self.reply(400, b'{"error":"CPU OCR requires paddle, paddleocr and local OCR models"}')
            if model == LAYOUT_MODEL and not self.server.cpu.has_layout:
                return self.reply(400, b'{"error":"Missing PP-DocLayoutV4_infer in PADDLE_MODELS_DIR"}')
        elif effort not in self.server.efforts.get(model, ()):
            return self.reply(400)

        data = self.read_body(("image/png", "image/jpeg", "image/webp"), MAX_UPLOAD)
        if data is None:
            return
        sample_id = uuid.uuid4().hex
        if model is None:
            return parse_image(data, sample_id, profile)
        if hybrid or model in CPU_MODELS:
            try:
                suffix = image_suffix(data)
            except ValueError:
                return self.reply(400)
            if hybrid:
                return self.stream_hybrid(data, sample_id, suffix, model, effort, profile, teach == "1")
            try:
                return self.server.cpu.parse(data, sample_id, suffix, model)
            except ImportError:
                return self.reply(503, b'{"error":"Cannot import CPU OCR dependencies; check paddle and paddleocr"}')
        return parse_image(data, sample_id, profile, model_override=model, effort=effort, with_figures=True)

    def check_connected(self):
        # A first write after a peer's FIN can still succeed. Check before starting more work.
        try:
            if select.select([self.connection], [], [], 0)[0] and not self.connection.recv(1, socket.MSG_PEEK):
                raise ClientDisconnected
        except OSError as exc:
            raise ClientDisconnected from exc

    def stream_hybrid(self, data, sample_id, suffix, model, effort, profile, teach):
        def progress(event):
            self.check_connected()
            line = json.dumps(event, ensure_ascii=False, allow_nan=False).encode() + b"\n"
            try:
                self.wfile.write(line)
                self.wfile.flush()
            except OSError as exc:
                raise ClientDisconnected from exc

        try:
            self.response_headers(200, "application/x-ndjson;charset=utf-8")
            progress({"stage": "layout", "order": 0, "total": 0})
            try:
                layout_row = self.server.cpu.parse(data, sample_id, suffix, LAYOUT_MODEL)
                self.check_connected()
                import hybrid

                row = hybrid.run(data, layout_row, model, effort, profile, teach,
                                 progress=progress, check_connected=self.check_connected)
                progress({"stage": "done", "result": web_result(row)})
            except ClientDisconnected:
                return
            except Exception:
                progress({"stage": "error", "notice": "混合解析失败，请稍后重试。"})
        except (OSError, ClientDisconnected):
            return

    def do_POST(self):
        if not self.local():
            return self.reply(403)
        route, _, query = self.path.partition("?")
        if route == "/api/hybrid":
            return self.post_parse(query, hybrid=True)
        try:
            if self.path == "/api/enrich":
                result = self.post_enrich()
            elif route == "/api/parse":
                result = web_result(self.post_parse(query))
            else:
                return self.reply(404)
            if result is None:  # Request validation already sent an error response.
                return
            body = json.dumps(result, allow_nan=False).encode()
        except Exception:
            return self.reply(500)
        self.reply(200, body)


def make_server(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.efforts = {name: core.efforts_for(name) for name in configured_models()}
    server.cpu = configured_cpu()
    server.replays = load_replays(os.getenv("VLM_REPLAY_DIR"))
    return server


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8765)
    with make_server(cli.parse_args().port) as server:
        print(f"题页 · http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()
