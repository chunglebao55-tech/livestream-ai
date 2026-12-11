"""Điều khiển dịch vụ avatar người thật (avatar_lab/lab/live.py) chạy trong môi trường Python riêng có GPU.

App chính không cần torch: chỉ bật tiến trình con, gửi lệnh qua HTTP 127.0.0.1, tự khởi động lại nếu tiến trình chết.
Gói avatar cài riêng bằng avatar_lab/setup_windows.bat (vào %USERPROFILE%\\LivestreamAI-Avatar).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import config_dir


def _resource(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def avatar_home() -> Path:
    return Path(os.environ.get("AVATAR_HOME", Path.home() / "LivestreamAI-Avatar"))


def env_python() -> Path:
    h = avatar_home()
    return h / "env" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def lab_dir() -> Path:
    return _resource("avatar_lab")


def speech_key(text: str, voice: str, rate, volume) -> str:
    from .tts import replacement_sig
    sig = replacement_sig()  # trống khi chưa dùng từ thay thế -> khóa cũ giữ nguyên
    from . import tts as _tts
    chin = float((_tts._settings.get("avatar_chin") if _tts._settings is not None else 0) or 0)
    if abs(chin) > 1e-3:  # chỉnh cằm -> câu đã dựng với cằm cũ phải dựng lại
        sig = f"{sig}|chin{chin:+.2f}"
    return hashlib.sha1(f"{text}|{voice}|{rate}|{volume}{'|' + sig if sig else ''}".encode("utf-8")).hexdigest()[:20]


def audio_dir() -> Path:
    d = config_dir() / "avatar_audio"
    d.mkdir(exist_ok=True)
    return d


class AvatarReal:
    def __init__(self, settings, log):
        self.settings = settings
        self.log = log
        self.proc: subprocess.Popen | None = None
        self.port = 17891
        self.want = False  # người dùng muốn bật -> tự khởi động lại nếu chết
        self.ready = threading.Event()
        self.restarts = 0
        self.last_error = ""
        self._lock = threading.Lock()
        self._watch = None

    # ---------- kiểm tra cài đặt ----------
    def check(self) -> dict:
        s = self.settings.all()
        py, lab = env_python(), lab_dir()
        problems = []
        if not py.exists():
            problems.append(f"Chưa cài gói Avatar (thiếu {py}). Chạy avatar_lab\\setup_windows.bat.")
        if not (lab / "lab" / "live.py").exists():
            problems.append(f"Thiếu mã avatar ({lab}).")
        if not s.get("avatar_real_video") or not Path(s["avatar_real_video"]).exists():
            problems.append("Chưa chọn video mẫu của người dẫn.")
        unet = s.get("avatar_real_unet") or ""
        if unet and not Path(unet).exists():
            problems.append(f"Không thấy file mô hình đã train: {unet}")
        return {"ok": not problems, "problems": problems}

    # ---------- vòng đời ----------
    def start(self) -> dict:
        chk = self.check()
        if not chk["ok"]:
            return {"ok": False, "error": " ".join(chk["problems"])}
        self.want = True
        self.restarts = 0
        self._spawn()
        if self._watch is None or not self._watch.is_alive():
            self._watch = threading.Thread(target=self._watchdog, daemon=True)
            self._watch.start()
        return {"ok": True}

    def _spawn(self):
        with self._lock:
            if self.proc and self.proc.poll() is None:
                return
            s = self.settings.all()
            self.port = int(s.get("avatar_real_port") or 17891)
            self.ready.clear()
            self._kill_stale()
            cmd = [str(env_python()), "-m", "lab.live", "--video", s["avatar_real_video"], "--port", str(self.port),
                   "--parent-pid", str(os.getpid()),
                   "--device-main", s.get("output_main") or "", "--device-monitor", s.get("output_monitor") or ""]
            if s.get("avatar_real_unet"):
                cmd += ["--unet", s["avatar_real_unet"]]
            cmd += ["--sharp", str(float(s.get("avatar_sharp", 1.0)))]
            cmd += ["--chin", str(float(s.get("avatar_chin") or 0))]
            logf = open(config_dir() / "avatar_service.log", "a", encoding="utf-8")
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
            # --parent-pid: app chết -> dịch vụ tự thoát (không mồ côi)
            self.proc = subprocess.Popen(cmd, cwd=str(lab_dir()), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT,
                                         text=True, encoding="utf-8", errors="replace", creationflags=flags, env=env)
            threading.Thread(target=self._pump, args=(self.proc, logf), daemon=True).start()
            self.log("Đang khởi động avatar người thật (lần đầu với video mới sẽ mất vài phút để chuẩn bị)...")

    def _kill_stale(self):
        """Có dịch vụ cũ còn sót trên cổng (app trước bị tắt ngang) -> bảo nó thoát trước khi chạy cái mới."""
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{self.port}/status", timeout=1.5).read()
        except Exception:  # noqa: BLE001 - không có gì đang chạy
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
                self.log("Đã tắt avatar cũ còn sót lại.")
                return

    def _pump(self, proc, logf):
        for line in proc.stdout:
            logf.write(line)
            logf.flush()
            line = line.strip()
            if line.startswith("AVATAR_READY"):
                self.ready.set()
                self.log("Avatar người thật đã sẵn sàng — chọn camera 'OBS Virtual Camera' trong TikTok Live Studio/OBS.",
                         "success")
            elif line.startswith(("Camera ảo", "Không mở được camera", "Tách khung", "Dò khuôn mặt", "Mã hóa",
                                  "Tạo mặt nạ", "Avatar sẵn sàng", "Tràn VRAM", "Video gốc đang nói",
                                  "vòng nghỉ", "Dựng vòng nghỉ", "Tự chọn đoạn", "Tải mô hình làm nét")):
                self.log("Avatar: " + line)
            elif "Error" in line or "error" in line[:40]:
                self.last_error = line[-300:]
        logf.close()

    def _watchdog(self):
        while self.want:
            time.sleep(3)
            p = self.proc
            if self.want and p is not None and p.poll() is not None:
                self.ready.clear()
                if self.restarts >= 5:
                    self.log(f"Avatar người thật dừng liên tục, đã tắt. Lỗi cuối: {self.last_error}", "error")
                    self.want = False
                    break
                self.restarts += 1
                self.log(f"Avatar người thật bị dừng (mã {p.returncode}) — tự khởi động lại lần {self.restarts}...", "error")
                time.sleep(min(30, 2 * self.restarts))
                self._spawn()

    def stop(self) -> dict:
        self.want = False
        p = self.proc
        if p and p.poll() is None:
            try:
                self._post("/quit", {}, timeout=3)
                p.wait(timeout=8)
            except Exception:  # noqa: BLE001
                p.kill()
        self.ready.clear()
        return {"ok": True}

    @property
    def running(self) -> bool:
        return self.ready.is_set() and self.proc is not None and self.proc.poll() is None

    # ---------- lệnh ----------
    def _post(self, path: str, body: dict, timeout: float = 10) -> dict:
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def status(self) -> dict:
        base = {"want": self.want, "running": self.running, "restarts": self.restarts,
                "preview": f"http://127.0.0.1:{self.port}/preview.mjpg", **self.check()}
        if not self.running:
            return base
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/status", timeout=2) as r:
                return {**base, **json.loads(r.read())}
        except Exception as exc:  # noqa: BLE001
            return {**base, "error": str(exc)}

    def configure(self, device_main: str, device_monitor: str, volume: int = 100):
        if self.running:
            try:
                self._post("/config", {"device_main": device_main, "device_monitor": device_monitor, "volume": volume})
            except Exception:  # noqa: BLE001
                pass

    def say(self, wav_path: str, key: str) -> bool:
        """Chặn tới khi nói xong. False = dịch vụ không phản hồi (app tự phát tiếng thay)."""
        try:
            r = self._post("/say", {"audio": wav_path, "key": key, "wait": True}, timeout=900)
            return "error" not in r
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def cached(self, key: str) -> dict:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/cached?key={key}", timeout=2) as r:
                return json.loads(r.read())
        except Exception:  # noqa: BLE001
            return {"cached": False, "gen_fps": 0}

    def say_nowait(self, wav_path: str, key: str) -> bool:
        try:
            r = self._post("/say", {"audio": wav_path, "key": key, "wait": False}, timeout=30)
            return "error" not in r
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def set_chin(self, v: float) -> bool:
        if not self.running:
            return False
        try:
            self._post("/config", {"chin": float(v)}, timeout=3)
            return True
        except Exception:  # noqa: BLE001
            return False

    def switch(self, video: str) -> dict:
        try:
            return self._post("/switch", {"video": video}, timeout=10)
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}

    def prepare(self, video: str) -> dict:
        try:
            return self._post("/prepare", {"video": video}, timeout=10)
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}

    def skip(self):
        if self.running:
            try:
                self._post("/skip", {}, timeout=3)
            except Exception:  # noqa: BLE001
                pass

    def prerender(self, items: list[dict]) -> dict:
        return self._post("/prerender", {"items": items}, timeout=60)

    def cached_many(self, keys: list[str]) -> dict:
        try:
            return self._post("/cached_many", {"keys": keys}, timeout=10)
        except Exception:  # noqa: BLE001
            return {}

    def forget(self, keys: list[str]) -> dict:
        return self._post("/forget", {"keys": keys}, timeout=15)
