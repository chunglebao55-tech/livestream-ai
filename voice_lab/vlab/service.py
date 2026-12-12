"""Dịch vụ giọng đọc chạy nền cho app (HTTP 127.0.0.1), dùng VieNeu-TTS v3 Turbo trên CPU (ONNX, không cần card).

  python -m vlab.service --port 17892 --parent-pid <pid app>

3 cách có giọng:
  1. Giọng có sẵn (23 giọng Bắc/Trung/Nam, đã được người thật đồng ý, dùng thương mại được).
  2. Khách tải file giọng mẫu (âm thanh hoặc video) -> tự chọn đoạn 6–8 giây sạch nhất -> nhân bản.
  3. Lấy giọng thẳng từ video avatar -> như cách 2.
Giọng nhân bản lưu ở <home>/voices/<id>/ (voice.npz = đặc trưng giọng, meta.json = tên + xác nhận quyền dùng giọng).

API:
  GET  /status                      -> {ready, voices:[{id,label,kind}], ...}
  POST /tts     {text, voice, volume, rate?, pitch?} -> audio/wav 48 kHz (rate %: -50..50, pitch Hz: -40..40)
  POST /enroll  {name, source, consent:{agree, statement}} -> báo cáo (độ giống, vấn đề cần sửa)
  POST /delete  {id}
  POST /quit
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import socket
import sys
import threading
import time
import unicodedata
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

from . import refpick

SR = 48000


def voice_home() -> Path:
    if os.environ.get("VOICE_HOME"):
        return Path(os.environ["VOICE_HOME"])
    new, old = Path.home() / "LiveMate-Voice", Path.home() / "LivestreamAI-Voice"
    return old if (not new.exists() and old.is_dir()) else new


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name.replace("đ", "d").replace("Đ", "D"))
    s = re.sub(r"[^a-zA-Z0-9]+", "_", s.encode("ascii", "ignore").decode()).strip("_").lower()
    return (s or "giong")[:32] + "_" + time.strftime("%y%m%d%H%M%S")


def wav_bytes(a: np.ndarray, sr: int = SR) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


class VoiceService:
    def __init__(self, port: int, log=print):
        self.port = port
        self.log = log
        self.home = voice_home()
        self.vdir = self.home / "voices"
        self.vdir.mkdir(parents=True, exist_ok=True)
        self.tts = None
        self.presets: list[tuple[str, str]] = []  # (nhãn, tên)
        self.custom: dict[str, dict] = {}  # id -> {meta, voice}
        self.lock = threading.Lock()  # 1 câu một lúc (phiên ONNX dùng chung)
        self.ready = threading.Event()
        self.stats = {"n": 0, "audio_s": 0.0, "gen_s": 0.0}

    # ---------- nạp ----------
    def load(self):
        t = time.time()
        from vieneu import Vieneu
        self.tts = Vieneu()
        self.presets = list(self.tts.list_preset_voices())
        for d in sorted(self.vdir.iterdir()):
            try:
                self._load_custom(d)
            except Exception as exc:  # noqa: BLE001 - 1 giọng hỏng không chặn cả dịch vụ
                self.log(f"Bỏ qua giọng hỏng {d.name}: {exc}")
        with self.lock:  # chạy thử 1 câu ngắn cho câu thật đầu tiên không bị chậm
            self.tts.infer("Xin chào.", voice=self.presets[0][1] if self.presets else None)
        self.ready.set()
        self.log(f"Giọng đọc sẵn sàng sau {time.time() - t:.0f} giây: {len(self.presets)} giọng có sẵn, "
                 f"{len(self.custom)} giọng nhân bản.")
        print("VOICE_READY", flush=True)

    def _load_custom(self, d: Path):
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        z = np.load(d / "voice.npz")
        voice = {"speaker_emb": z["speaker_emb"].astype(np.float32),
                 "codes": z["codes"].astype(np.int64) if "codes" in z and z["codes"].size else None}
        self.custom[d.name] = {"meta": meta, "voice": voice}

    def voices(self) -> list[dict]:
        out = [{"id": name, "label": label, "kind": "preset"} for label, name in self.presets]
        for vid, c in self.custom.items():
            m = c["meta"]
            out.append({"id": "custom:" + vid, "label": m["name"], "kind": "custom", "created": m.get("created"),
                        "source_kind": m.get("source_kind"), "similarity": m.get("similarity")})
        return out

    def status(self) -> dict:
        st = self.stats
        return {"ready": self.ready.is_set(), "voices": self.voices(),
                "rtf": round(st["gen_s"] / st["audio_s"], 2) if st["audio_s"] else None}

    # ---------- đọc ----------
    def _resolve(self, voice: str):
        if voice.startswith("custom:"):
            c = self.custom.get(voice[7:])
            if not c:
                raise ValueError(f"Không có giọng nhân bản '{voice[7:]}' (đã xóa?).")
            return c["voice"]
        names = {n for _, n in self.presets}
        if voice not in names:
            raise ValueError(f"Không có giọng '{voice}'.")
        return voice

    @staticmethod
    def shape(a: np.ndarray, rate: int = 0, pitch: int = 0) -> np.ndarray:
        """Tốc độ (% , giữ cao độ) và cao độ (Hz quanh giọng ~200 Hz, giữ độ dài) bằng ffmpeg (bản LGPL)."""
        rate, pitch = max(-50, min(50, int(rate or 0))), max(-40, min(40, int(pitch or 0)))
        if not rate and not pitch:
            return a
        import subprocess
        p = (200 + pitch) / 200  # đổi cao độ: phát nhanh/chậm hơn rồi kéo lại độ dài
        tempo = (1 + rate / 100) / p
        tempos = [tempo] if tempo >= 0.5 else [tempo ** 0.5, tempo ** 0.5]
        af = ([f"asetrate={int(SR * p)}", f"aresample={SR}"] if pitch else []) + [f"atempo={x:.5f}" for x in tempos]
        r = subprocess.run([refpick.find_ffmpeg(), "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-",
                            "-af", ",".join(af), "-f", "f32le", "-ar", str(SR), "-ac", "1", "-"],
                           input=a.astype(np.float32).tobytes(), capture_output=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not r.stdout:
            return a  # lỗi chỉnh giọng -> vẫn đọc giọng gốc, không để live câm
        return np.frombuffer(r.stdout, np.float32)

    def synth(self, text: str, voice: str, volume: int = 100, rate: int = 0, pitch: int = 0) -> bytes:
        v = self._resolve(voice)
        t = time.time()
        with self.lock:
            a = np.asarray(self.tts.infer(text, voice=v, temperature=0.8), dtype=np.float32).ravel()
        dt = time.time() - t
        self.stats["n"] += 1
        self.stats["audio_s"] += len(a) / SR
        self.stats["gen_s"] += dt
        a = self.shape(a, rate, pitch) * (max(10, min(200, int(volume))) / 100)
        return wav_bytes(a)

    # ---------- nhân bản ----------
    def _emb(self, wav: Path) -> np.ndarray:
        with self.lock:
            e = np.asarray(self.tts.encode_reference(str(wav), denoise=False)[0], dtype=np.float32).ravel()
        return e / (np.linalg.norm(e) + 1e-9)

    def enroll(self, name: str, source: str, consent: dict, source_kind: str = "file") -> dict:
        name = (name or "").strip()
        if not name:
            raise ValueError("Đặt tên cho giọng.")
        if not (consent or {}).get("agree"):
            raise ValueError("Cần xác nhận bạn có quyền dùng giọng này (giọng của bạn hoặc người đã đồng ý).")
        if not Path(source).exists():
            raise ValueError(f"Không thấy file: {source}")
        vid = slug(name)
        d = self.vdir / vid
        d.mkdir(parents=True)
        try:
            t0 = time.time()
            rep = refpick.pick(source, d / "ref.wav")
            # đặc trưng giọng (khử ồn) để đọc
            with self.lock:
                emb, codes = self.tts.encode_reference(str(d / "ref.wav"), denoise=True)
            np.savez(d / "voice.npz", speaker_emb=np.asarray(emb, np.float32),
                     codes=np.asarray(codes if codes is not None else [], np.int64))
            # cả file có cùng 1 người nói? (so đoạn mẫu với vài đoạn khác của file)
            ref_e = self._emb(d / "ref.wav")
            same = []
            if rep["others"]:
                a = refpick.load_audio(source)
                for s, L in rep["others"]:
                    p = d / "_tmp.wav"
                    refpick.save_wav(p, a[int(s * SR):int((s + L) * SR)])
                    same.append(float(ref_e @ self._emb(p)))
                    p.unlink(missing_ok=True)
            consistency = float(np.median(same)) if same else None
            if consistency is not None and consistency < 0.55:
                rep["problems"].append("File có vẻ có NHIỀU người nói (hoặc nhạc lấn giọng) — giọng nhân bản có thể "
                                       "không đúng người. Nên dùng file chỉ có 1 người nói.")
            # câu mẫu + đo độ giống của giọng nhân bản so với giọng thật
            voice = {"speaker_emb": np.asarray(emb, np.float32),
                     "codes": None if codes is None else np.asarray(codes, np.int64)}
            with self.lock:
                a = np.asarray(self.tts.infer("Chào cả nhà, hôm nay shop có nhiều ưu đãi lắm, mọi người xem ngay nhé.",
                                              voice=voice, temperature=0.8), np.float32).ravel()
            (d / "sample.wav").write_bytes(wav_bytes(a))
            sim = float(ref_e @ self._emb(d / "sample.wav"))
            if sim < 0.6:
                rep["problems"].append(f"Giọng nhân bản chưa giống lắm (độ giống {sim:.2f}). Thử file mẫu rõ hơn, "
                                       "nói tự nhiên, không nhạc nền.")
            sha = hashlib.sha1(Path(source).read_bytes()).hexdigest()
            meta = {"name": name, "id": vid, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "source": str(source), "source_sha1": sha, "source_kind": source_kind,
                    "consent": {"agree": True, "statement": consent.get("statement", ""),
                                "time": time.strftime("%Y-%m-%d %H:%M:%S")},
                    "similarity": round(sim, 3), "consistency": None if consistency is None else round(consistency, 3),
                    "ref": {k: rep[k] for k in ("start_s", "len_s", "speech_frac", "snr_db", "speech_total_s")},
                    "problems": rep["problems"], "engine": "vieneu-v3-turbo"}
            (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
            self._load_custom(d)
            self.log(f"Đã nhân bản giọng '{name}' trong {time.time() - t0:.0f} giây (độ giống {sim:.2f}).")
            return {"ok": True, "id": "custom:" + vid, "name": name, "similarity": round(sim, 3),
                    "consistency": meta["consistency"], "problems": rep["problems"], "notes": rep["notes"],
                    "ref": meta["ref"], "sample": str(d / "sample.wav")}
        except Exception:
            import shutil
            shutil.rmtree(d, ignore_errors=True)
            raise

    def delete(self, vid: str) -> dict:
        vid = vid.removeprefix("custom:")
        if not re.fullmatch(r"[a-z0-9_]+", vid):
            raise ValueError("id không hợp lệ")
        import shutil
        self.custom.pop(vid, None)
        shutil.rmtree(self.vdir / vid, ignore_errors=True)
        return {"ok": True}

    # ---------- HTTP ----------
    def serve(self):
        svc = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body: bytes, ctype: str):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _json(self, obj, code=200):
                self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

            def do_GET(self):
                if self.path.startswith("/status"):
                    return self._json(svc.status())
                self._json({"error": "not found"}, 404)

            def do_POST(self):
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(n) or b"{}")
                    if self.path == "/quit":
                        self._json({"ok": True})
                        threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
                        return
                    if not svc.ready.wait(300):
                        return self._json({"error": "Giọng đọc chưa sẵn sàng"}, 503)
                    if self.path == "/tts":
                        return self._send(200, svc.synth(body["text"], body["voice"], body.get("volume", 100),
                                                           body.get("rate", 0), body.get("pitch", 0)),
                                          "audio/wav")
                    if self.path == "/enroll":
                        return self._json(svc.enroll(body.get("name"), body.get("source"), body.get("consent") or {},
                                                     body.get("source_kind", "file")))
                    if self.path == "/delete":
                        return self._json(svc.delete(body.get("id", "")))
                    self._json({"error": "not found"}, 404)
                except Exception as exc:  # noqa: BLE001
                    self._json({"error": str(exc)}, 400)

        class ExclusiveServer(ThreadingHTTPServer):
            allow_reuse_address = sys.platform != "win32"
            daemon_threads = True

            def server_bind(self):
                if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                super().server_bind()

        httpd = ExclusiveServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self.load, daemon=True).start()
        self.log(f"Dịch vụ giọng đọc nghe ở cổng {self.port}, đang nạp mô hình...")
        httpd.serve_forever()


def watch_parent(pid: int) -> None:
    """App chết -> thoát luôn (không để tiến trình mồ côi giữ cổng)."""
    def run():
        if sys.platform == "win32":
            import ctypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
            if not h:
                os._exit(0)
            k32.WaitForSingleObject(h, 0xFFFFFFFF)
            os._exit(0)
        while True:
            try:
                os.kill(pid, 0)
            except OSError:
                os._exit(0)
            time.sleep(2)
    threading.Thread(target=run, daemon=True).start()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=17892)
    ap.add_argument("--parent-pid", type=int, default=0)
    args = ap.parse_args(argv)
    os.environ.setdefault("HF_HOME", str(voice_home() / "hf"))  # mô hình nằm trong gói giọng, không rải vào ~/.cache
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    if args.parent_pid:
        watch_parent(args.parent_pid)
    VoiceService(args.port, log=lambda m: print(m, flush=True)).serve()


if __name__ == "__main__":
    main()
