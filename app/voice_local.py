"""Điều khiển dịch vụ giọng đọc offline (voice_lab/vlab/service.py, VieNeu-TTS) chạy trong môi trường Python riêng.

Giọng trong cài đặt có dạng "vieneu:<tên giọng có sẵn>" hoặc "vieneu:custom:<id>" (giọng nhân bản).
Dịch vụ chỉ bật khi cần (lần đầu đọc bằng giọng VieNeu / khi nhân bản), tự khởi động lại nếu chết, tự thoát khi app đóng.
Gói giọng cài riêng bằng voice_lab/setup_voice.bat (vào %USERPROFILE%\\LiveMate-Voice, ~1.5GB, không cần card).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import config_dir, pack_home

PREFIX = "vieneu:"
# danh sách giọng có sẵn (để hiện ngay khi app mở, trước khi dịch vụ chạy); dịch vụ là nguồn chuẩn
PRESETS = [
    ("Ngọc Huyền", "Nữ · Bắc · tự nhiên"), ("Trúc Ly", "Nữ · Bắc · tự nhiên"), ("Đoan Trang", "Nữ · Bắc · tự nhiên"),
    ("Mai Anh", "Nữ · Bắc · tin tức"), ("Ngọc Linh", "Nữ · Bắc · kể chuyện"), ("Quỳnh Anh", "Nữ · Bắc · đọc truyện"),
    ("Ngọc Trân", "Nữ · Trung · tự nhiên"), ("Thùy Dung", "Nữ · Nam · tin tức"), ("Thục Đoan", "Nữ · Nam · kể chuyện"),
    ("Mỹ Duyên", "Nữ · Nam · đọc truyện"), ("Kim Thanh", "Nữ · Nam · đọc truyện"),
    ("Minh Quân", "Nam · Bắc · tự nhiên"), ("Phạm Tuyên", "Nam · Bắc · tự nhiên"), ("Xuân Vĩnh", "Nam · Bắc · tự nhiên"),
    ("Mạnh Dũng", "Nam · Bắc · tự nhiên"), ("Minh Đức", "Nam · Bắc · tin tức"), ("Anh Khôi", "Nam · Bắc · kể chuyện"),
    ("Thanh Bình", "Nam · Bắc · kể chuyện"), ("Quang Sơn", "Nam · Trung · tự nhiên"), ("Adam", "Nam · Nam · tự nhiên"),
    ("Minh Triết", "Nam · Nam · tin tức"), ("Thái Sơn", "Nam · Nam · kể chuyện"), ("Đức Trí", "Nam · Nam · đọc truyện"),
]


def _resource(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def voice_home() -> Path:
    return Path(os.environ.get("VOICE_HOME") or pack_home("Voice"))


def env_python() -> Path:
    return voice_home() / "env" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def lab_dir() -> Path:
    return _resource("voice_lab")


def installed() -> bool:
    return env_python().exists() and (lab_dir() / "vlab" / "service.py").exists()


def custom_voices() -> list[dict]:
    """Đọc thẳng từ đĩa (không cần dịch vụ chạy) để hiện danh sách ngay khi mở app."""
    out = []
    d = voice_home() / "voices"
    if d.exists():
        for m in sorted(d.glob("*/meta.json")):
            try:
                meta = json.loads(m.read_text(encoding="utf-8"))
                out.append({"id": PREFIX + "custom:" + meta["id"], "label": meta["name"], "created": meta.get("created"),
                            "similarity": meta.get("similarity"), "source_kind": meta.get("source_kind"),
                            "problems": meta.get("problems") or [], "sample": str(m.parent / "sample.wav")})
            except Exception:  # noqa: BLE001
                continue
    return out


def voice_options() -> list[dict]:
    """Giọng VieNeu cho ô chọn giọng: giọng nhân bản trước, rồi giọng có sẵn."""
    if not installed():
        return []
    opts = [{"id": v["id"], "label": f"🎙️ {v['label']} (giọng nhân bản)", "group": "custom"} for v in custom_voices()]
    opts += [{"id": PREFIX + n, "label": f"{n} — {d} (offline)", "group": "vieneu"} for n, d in PRESETS]
    return opts


class VoiceLocal:
    def __init__(self, settings, log):
        self.settings = settings
        self.log = log
        self.proc: subprocess.Popen | None = None
        self.port = 17892
        self.ready = threading.Event()
        self.restarts = 0
        self.last_error = ""
        self._lock = threading.Lock()

    # ---------- vòng đời ----------
    @property
    def running(self) -> bool:
        return self.ready.is_set() and self.proc is not None and self.proc.poll() is None

    def ensure(self, timeout: float = 240) -> None:
        """Bật dịch vụ nếu chưa chạy và chờ sẵn sàng (lần đầu ~15–60 giây)."""
        if not installed():
            raise RuntimeError("Chưa cài gói giọng offline (bấm 'Cài gói giọng').")
        with self._lock:
            if self.proc is None or self.proc.poll() is not None:
                if self.proc is not None:
                    self.restarts += 1
                    if self.restarts > 5:
                        raise RuntimeError(f"Dịch vụ giọng dừng liên tục. Lỗi cuối: {self.last_error}")
                self._spawn()
        if not self.ready.wait(timeout):
            raise RuntimeError("Dịch vụ giọng khởi động quá lâu.")

    def _spawn(self):
        self.port = int(self.settings.all().get("voice_port") or 17892)
        self.ready.clear()
        self._kill_stale()
        cmd = [str(env_python()), "-m", "vlab.service", "--port", str(self.port), "--parent-pid", str(os.getpid())]
        logf = open(config_dir() / "voice_service.log", "a", encoding="utf-8")
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self.proc = subprocess.Popen(cmd, cwd=str(lab_dir()), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                     creationflags=flags, env=env)
        threading.Thread(target=self._pump, args=(self.proc, logf), daemon=True).start()
        self.log("Đang bật giọng đọc offline...")

    def _kill_stale(self):
        """Còn dịch vụ cũ trên cổng (app trước bị tắt ngang) -> bảo nó thoát trước."""
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{self.port}/status", timeout=1.5).read()
        except Exception:  # noqa: BLE001
            return
        try:
            self._post("/quit", {}, timeout=3)
        except Exception:  # noqa: BLE001
            pass
        for _ in range(20):
            time.sleep(0.5)
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/status", timeout=1).read()
            except Exception:  # noqa: BLE001
                return

    def _pump(self, proc, logf):
        for line in proc.stdout:
            logf.write(line)
            logf.flush()
            line = line.strip()
            if line.startswith("VOICE_READY"):
                self.ready.set()
            elif line.startswith(("Giọng đọc sẵn sàng", "Đã nhân bản", "Bỏ qua giọng hỏng")):
                self.log(line)
            elif "Error" in line or "error" in line[:40]:
                self.last_error = line[-300:]
        logf.close()

    def stop(self):
        p = self.proc
        if p and p.poll() is None:
            try:
                self._post("/quit", {}, timeout=3)
                p.wait(timeout=5)
            except Exception:  # noqa: BLE001
                p.kill()
        self.ready.clear()

    # ---------- lệnh ----------
    def _post(self, path: str, body: dict, timeout: float = 60):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                return data if r.headers.get_content_type() == "audio/wav" else json.loads(data)
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error")
            except Exception:  # noqa: BLE001
                msg = str(e)
            raise RuntimeError(msg) from None

    def tts(self, text: str, voice: str, volume: int = 100, rate: int = 0, pitch: int = 0) -> bytes:
        """voice = phần sau 'vieneu:'. rate % (-50..50), pitch Hz (-40..40). Trả về WAV 48 kHz."""
        self.ensure()
        return self._post("/tts", {"text": text, "voice": voice, "volume": volume, "rate": int(rate or 0),
                                   "pitch": int(pitch or 0)}, timeout=180)

    def enroll(self, name: str, source: str, agree: bool, source_kind: str = "file") -> dict:
        self.ensure()
        consent = {"agree": bool(agree),
                   "statement": "Người dùng xác nhận đây là giọng của mình hoặc người đã đồng ý cho dùng giọng."}
        r = self._post("/enroll", {"name": name, "source": source, "consent": consent, "source_kind": source_kind},
                       timeout=900)
        r["id"] = PREFIX + r["id"]
        return r

    def delete(self, vid: str) -> dict:
        vid = vid.removeprefix(PREFIX)
        if self.running:
            return self._post("/delete", {"id": vid})
        import shutil
        import re
        v = vid.removeprefix("custom:")
        if re.fullmatch(r"[a-z0-9_]+", v):
            shutil.rmtree(voice_home() / "voices" / v, ignore_errors=True)
        return {"ok": True}

    def status(self) -> dict:
        base = {"installed": installed(), "running": self.running, "custom": custom_voices()}
        if self.running:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/status", timeout=2) as r:
                    base["rtf"] = json.loads(r.read()).get("rtf")
            except Exception:  # noqa: BLE001
                pass
        return base
