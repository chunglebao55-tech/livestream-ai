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

PUBLISHED = {"pinned", "reply", "event", "speaking", "avatar", "clock", "pvideo", "giveaway"}
VIDEO_TYPES = {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime", ".m4v": "video/mp4"}
MEDIA_TYPES = {**VIDEO_TYPES, ".wav": "audio/wav", ".mp3": "audio/mpeg"}  # audio: nghe thử đoạn kịch bản trên giao diện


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
        self._media: dict[str, Path] = {}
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
                elif path.startswith("/media/"):
                    server_ref._serve_media(self, path[7:])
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

    def media_url(self, path: str) -> str | None:
        """Đăng ký 1 file video để overlay phát (chỉ file đã đăng ký mới được phục vụ)."""
        import hashlib
        p = Path(path)
        if not p.is_file() or p.suffix.lower() not in MEDIA_TYPES:
            return None
        tok = hashlib.sha1(str(p.resolve()).encode("utf-8")).hexdigest()[:16] + p.suffix.lower()
        self._media[tok] = p
        return f"/media/{tok}"

    def _serve_media(self, h: BaseHTTPRequestHandler, tok: str) -> None:
        """Phục vụ video có hỗ trợ Range (trình duyệt cần để tua tới giây bất kỳ)."""
        p = self._media.get(tok)
        if not p or not p.is_file():
            h.send_error(404)
            return
        size = p.stat().st_size
        start, end = 0, size - 1
        rng = h.headers.get("Range") or ""
        if rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            try:
                start = int(a) if a else max(0, size - int(b))
                end = int(b) if a and b else size - 1
            except ValueError:
                start, end = 0, size - 1
        end = min(end, size - 1)
        length = max(0, end - start + 1)
        try:
            h.send_response(206 if rng else 200)
            h.send_header("Content-Type", MEDIA_TYPES.get(p.suffix.lower(), "application/octet-stream"))
            h.send_header("Accept-Ranges", "bytes")
            h.send_header("Content-Length", str(length))
            if rng:
                h.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            h.end_headers()
            with open(p, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    h.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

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
        if kind in ("pinned", "avatar", "clock", "giveaway"):
            self.state[kind] = data
        with self._lock:
            for q in list(self._clients):
                try:
                    q.put_nowait((kind, data))
                except queue.Full:
                    pass
