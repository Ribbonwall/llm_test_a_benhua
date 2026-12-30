"""题页 · local question review desk."""

import argparse
import json
import os
import re
import stat
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from parser_core import PROFILES, parse_image

WEB = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.css": ("app.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
MAX_UPLOAD = 10 * 1024 * 1024
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
PNG = b"\x89PNG\r\n\x1a\n"


def regular(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def replay_png(path: Path, *, header_only=False) -> bytes:
    if path.parent.is_symlink() or not regular(path):
        return b""
    with path.open("rb") as image:
        if image.read(len(PNG)) == PNG:
            return PNG if header_only else PNG + image.read()
    return b""


def load_replays(directory: str | None) -> dict:
    if not directory:
        return {}
    root = Path(directory)
    source = root / "predictions.jsonl"
    rows = {}
    try:
        if not regular(source):
            return {}
        with source.open("rb") as predictions:
            for line in predictions:
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                        continue
                    key = row["id"]
                    if not SAFE_ID.fullmatch(key) or row.get("status") not in ("ok", "review", "rejected", "error"):
                        continue
                    if not isinstance(row.get("questions"), list):
                        continue
                    image = root / "images" / f"{key}.png"
                    if replay_png(image, header_only=True):
                        rows[key] = (json.dumps(row, allow_nan=False).encode(), image)
                except (OSError, ValueError, RecursionError):
                    continue
    except OSError:
        return {}
    return rows


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def reply(self, status, data=b"", mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; "
                         "base-uri 'none'; frame-ancestors 'none'; object-src 'none'; form-action 'self'")
        self.end_headers()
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
        rows = self.server.replays
        if self.path == "/api/replays":
            return self.reply(200, json.dumps(list(rows)).encode())
        if self.path.startswith("/api/replays/"):
            key = self.path.removeprefix("/api/replays/")
            if key in rows:
                return self.reply(200, rows[key][0])
            if key.endswith(".png") and key[:-4] in rows:
                try:
                    image = replay_png(rows[key[:-4]][1])
                except OSError:
                    image = None
                if image:
                    return self.reply(200, image, "image/png")
        self.reply(404)

    def do_POST(self):
        if not self.local():
            return self.reply(403)
        if self.path not in {f"/api/parse?profile={key}" for key in PROFILES}:
            return self.reply(404)
        if self.headers.get_content_type() not in ("image/png", "image/jpeg", "image/webp"):
            return self.reply(415)
        length = self.headers.get("Content-Length", "")
        if ("Transfer-Encoding" in self.headers or self.headers.get_all("Content-Length") != [length]
                or not re.fullmatch(r"[0-9]{1,12}", length) or int(length) == 0):
            return self.reply(400)
        if int(length) > MAX_UPLOAD:
            return self.reply(413)
        data = self.rfile.read(int(length))
        if len(data) != int(length):
            return self.reply(400)
        try:
            result = parse_image(data, uuid.uuid4().hex, self.path.split("=")[1])
            body = json.dumps(result, allow_nan=False).encode()
        except Exception:
            return self.reply(500)
        self.reply(200, body)


def make_server(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.replays = load_replays(os.getenv("VLM_REPLAY_DIR"))
    return server


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8765)
    with make_server(cli.parse_args().port) as server:
        print(f"题页 · http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()
