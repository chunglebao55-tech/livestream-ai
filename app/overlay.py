"""Local overlay server for OBS / TikTok LIVE Studio "Browser source".

http://127.0.0.1:<port>/overlay?w=all|product|subtitle|alerts   -> transparent HTML widget
http://127.0.0.1:<port>/events                                        -> Server-Sent Events stream
"""
from __future__ import annotations

import json
import queue
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .config import config_dir

IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}

PUBLISHED = {"pinned", "reply", "event", "speaking", "avatar"}


def images_dir() -> Path:
    d = config_dir() / "images"
    d.mkdir(exist_ok=True)
    return d


def image_url(value: str) -> str:
    """Product image as the overlay should load it: http(s) URLs as-is, local files via /img/."""
    value = (value or "").strip()
    if value.startswith("local:"):
        return "/img/" + Path(value[6:]).name
    return value if value.startswith(("http://", "https://")) else ""


def _resource(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


class OverlayServer:
    def __init__(self) -> None:
        self.port: int | None = None
        self._server: ThreadingHTTPServer | None = None
        self._clients: list[queue.Queue] = []
        self._lock = threading.Lock()
        self.state: dict[str, dict] = {}  # last event per type, replayed to new clients

    @property
    def running(self) -> bool:
        return self._server is not None

    def start(self, port: int) -> int:
        if self._server:
            return self.port
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def do_GET(self):  # noqa: N802
                path = urlparse(self.path).path
                if path in ("/", "/overlay"):
                    body = _resource("web/overlay.html").read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path.startswith("/img/"):
                    f = images_dir() / Path(unquote(path[5:])).name
                    if not f.is_file() or f.suffix.lower() not in IMAGE_TYPES:
                        self.send_error(404)
                        return
                    body = f.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", IMAGE_TYPES[f.suffix.lower()])
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "max-age=3600")
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/events":
                    server_ref._serve_events(self)
                elif path == "/state":
                    body = json.dumps(server_ref.state, ensure_ascii=False).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_error(404)

        last_err = None
        for p in range(port, port + 10):
            try:
                self._server = ThreadingHTTPServer(("127.0.0.1", p), Handler)
                self._server.daemon_threads = True
                self.port = p
                break
            except OSError as exc:
                last_err = exc
        if not self._server:
            raise RuntimeError(f"Không mở được cổng overlay: {last_err}")
        threading.Thread(target=self._server.serve_forever, name="overlay", daemon=True).start()
        return self.port

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def _serve_events(self, h: BaseHTTPRequestHandler) -> None:
        q: queue.Queue = queue.Queue(maxsize=200)
        with self._lock:
            self._clients.append(q)
            snapshot = dict(self.state)
        try:
            h.send_response(200)
            h.send_header("Content-Type", "text/event-stream")
            h.send_header("Cache-Control", "no-cache")
            h.send_header("Access-Control-Allow-Origin", "*")
            h.end_headers()
            for kind, data in snapshot.items():
                h.wfile.write(self._frame(kind, {**data, "replay": True}))
            h.wfile.flush()
            while self._server:
                try:
                    kind, data = q.get(timeout=15)
                    h.wfile.write(self._frame(kind, data))
                except queue.Empty:
                    h.wfile.write(b": ping\n\n")
                h.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            with self._lock:
                if q in self._clients:
                    self._clients.remove(q)

    @staticmethod
    def _frame(kind: str, data: dict) -> bytes:
        return f"data: {json.dumps({'type': kind, 'data': data}, ensure_ascii=False)}\n\n".encode()

    def publish(self, kind: str, data: dict) -> None:
        if kind not in PUBLISHED or not self._server:
            return
        if kind in ("pinned", "avatar"):
            self.state[kind] = data
        with self._lock:
            for q in list(self._clients):
                try:
                    q.put_nowait((kind, data))
                except queue.Full:
                    pass
