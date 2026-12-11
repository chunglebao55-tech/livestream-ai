"""Dịch vụ avatar người thật cho livestream.

Phát liên tục 25 khung/giây ra CAMERA ẢO (TikTok Live Studio / OBS chọn camera "OBS Virtual Camera") + luồng xem trước MJPEG.
  * Lúc không nói: phát chính video gốc của người dẫn (chớp mắt, thở, gật nhẹ thật) — không bao giờ "đứng hình".
  * Có câu cần nói: lấy bản đã dựng sẵn (bộ nhớ đệm) hoặc dựng tức thời, phát kèm tiếng; hình chạy theo đồng hồ của tiếng.
  * Dựng sẵn kịch bản khi rảnh (/prerender) -> lúc live chỉ dựng tức thời các câu trả lời bình luận.
  * Card tràn bộ nhớ: tự giảm batch và dựng lại; dựng lỗi hẳn thì vẫn phát tiếng (không mất lời).

  python -m lab.live --video nguoi_dan.mp4 [--unet best_unet.pth] [--port 17891]

API (chỉ 127.0.0.1):
  POST /say        {"audio": "...wav/mp3", "key": "khóa đệm (tùy chọn)", "wait": true}  -> phát; wait=true: chờ nói xong
  POST /prerender  {"items": [{"audio": "...", "key": "..."}]}                         -> dựng sẵn vào bộ nhớ đệm
  POST /forget     {"keys": [...]}                                                     -> xóa clip cũ khỏi bộ nhớ đệm / hàng dựng
  POST /cached_many {"keys": [...]}                                                    -> {key: đã dựng xong?}
  POST /skip                                                                           -> bỏ câu đang nói
  POST /config     {"device_main": "...", "device_monitor": "...", "volume": 100}
  GET  /status     GET /preview.mjpg (xem trước)    POST /quit
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

from .evaluate import avatar_home, find_ffmpeg
from .render import Compositor, Renderer, pipeline

FPS = 25
XFADE = 5  # số khung hòa trộn khi chuyển từ trạng thái nghỉ sang câu nói


def file_key(path: str) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:20]


def load_audio(path: str, sr: int = 48000) -> np.ndarray:
    p = subprocess.run([find_ffmpeg(), "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True, check=True)
    return np.frombuffer(p.stdout, np.float32).copy()


class Clip:
    """Một câu nói: khung hình (JPEG trong RAM, hoặc đọc từ file đệm) + tiếng."""

    def __init__(self, cid: str, audio: str, key: str, offset: int, n: int):
        self.id, self.audio, self.key, self.offset, self.n = cid, audio, key, offset, n
        self.frames: list[bytes] = []  # JPEG
        self.done = threading.Event()  # dựng xong (hoặc lỗi)
        self.finished = threading.Event()  # phát xong
        self.failed = False
        self.gen_fps = 0.0
        self.t_request = time.time()
        self.video_path: str | None = None  # câu đã dựng sẵn: đọc tuần tự từ file
        self._cap = None
        self._pos = 0
        self._cur = None

    def frame(self, i: int) -> np.ndarray | None:
        if self.video_path:
            if self._cap is None:
                self._cap = cv2.VideoCapture(self.video_path)
            while self._pos <= i:
                ok, f = self._cap.read()
                if not ok:
                    break
                self._cur, self._pos = f, self._pos + 1
            return self._cur
        if i < len(self.frames):
            return cv2.imdecode(np.frombuffer(self.frames[i], np.uint8), cv2.IMREAD_COLOR)
        return None

    def close(self):
        if self._cap is not None:
            self._cap.release()
            self._cap = None


class AudioPlayer:
    """Phát tiếng ra 1–2 thiết bị (VB-Cable cho livestream + loa để nghe), cho biết đồng hồ phát."""

    def __init__(self):
        self.devices = {"main": "", "monitor": ""}
        self.volume = 1.0
        self.t0 = None
        self.stop_ev = threading.Event()

    def _index(self, name: str):
        import sounddevice as sd
        if not name:
            return None
        ha = sd.query_devices(kind="output")["hostapi"]
        for i, d in enumerate(sd.query_devices()):
            if d["name"] == name and d["hostapi"] == ha and d["max_output_channels"] > 0:
                return i
        return None

    def play(self, samples: np.ndarray, sr: int = 48000):
        import sounddevice as sd
        self.stop_ev.clear()
        targets = [self._index(self.devices["main"])]
        mon = self._index(self.devices["monitor"])
        if mon is not None and mon != targets[0]:
            targets.append(mon)
        data = np.clip(samples * self.volume, -1, 1).astype(np.float32)
        started = threading.Barrier(len(targets) + 1)

        def run(dev):
            try:
                info = sd.query_devices(dev if dev is not None else sd.default.device[1])
                rate = int(info["default_samplerate"])
                x = data if rate == sr else np.interp(np.linspace(0, len(data) - 1, int(len(data) * rate / sr)),
                                                      np.arange(len(data)), data).astype(np.float32)
                ch = min(2, int(info["max_output_channels"]))
                frames = np.repeat(x[:, None], ch, axis=1)
                with sd.OutputStream(device=dev, samplerate=rate, channels=ch, dtype="float32", latency="low") as st:
                    try:
                        started.wait(timeout=2)
                    except threading.BrokenBarrierError:
                        pass
                    for i in range(0, len(frames), 1024):
                        if self.stop_ev.is_set():
                            break
                        st.write(frames[i:i + 1024])
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                try:
                    started.wait(timeout=0.1)
                except threading.BrokenBarrierError:
                    pass

        ths = [threading.Thread(target=run, args=(d,), daemon=True) for d in targets]
        for t in ths:
            t.start()
        try:
            started.wait(timeout=3)
        except threading.BrokenBarrierError:
            pass
        self.t0 = time.perf_counter()
        return ths


class AvatarService:
    def __init__(self, video: str, unet: str | None, port: int, batch: int = 8, vcam: bool = True, log=print,
                 sharp: float = 1.0, chin: float = 0.0):
        self.log = log
        self.r = Renderer(unet, batch_size=batch, log=log)
        self.r.sharp = max(0.0, min(1.0, float(sharp)))
        self.chin = max(-0.15, min(0.15, float(chin)))
        self.unet_tag = f"{Path(unet).stem}_{Path(unet).stat().st_size}_{int(Path(unet).stat().st_mtime)}" if unet else "base"
        self.swap_lock = threading.Lock()
        self.video = video
        self.av = self.r.avatar(video)
        self.comp = Compositor(self.av)
        self.comp.chin = self.chin
        self.n_src = self.av.n
        self.h, self.w = int(self.av.shape[0]), int(self.av.shape[1])
        self.cam_size = (self.w, self.h)  # camera ảo giữ cỡ ban đầu; video đổi sau khác cỡ thì co giãn cho vừa
        self.idle_jpg = self._load_idle()
        self.cache_dir = self._cache_dir_for(self.av)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.idle_gen = self._idle_generated()
        self.jobs: queue.PriorityQueue = queue.PriorityQueue()
        self.play_q: queue.Queue = queue.Queue()
        self.k = 0  # bộ đếm khung nghỉ (chỉ số gốc = av.src(k))
        self.current: Clip | None = None
        self.last_frame = None
        self.preview_jpg = b""
        self.audio = AudioPlayer()
        self.skip_ev = threading.Event()
        self.quit_ev = threading.Event()
        self.gen_fps = 8.0  # ước lượng tốc độ dựng, cập nhật theo thực tế
        self.stats = {"spoken": 0, "cached_hits": 0, "rendered": 0, "failed": 0, "prerendered": 0}
        self.cam = None
        if vcam:
            try:
                import pyvirtualcam
                self.cam = pyvirtualcam.Camera(self.w, self.h, FPS, fmt=pyvirtualcam.PixelFormat.BGR)
                log(f"Camera ảo: {self.cam.device} ({self.w}x{self.h})")
            except Exception as e:  # noqa: BLE001
                log(f"Không mở được camera ảo ({e}). Cài OBS Studio (có sẵn OBS Virtual Camera) rồi chạy lại.")
        self.port = port
        self._seq = 0
        self.forgotten: set[str] = set()  # khóa đã bị xóa -> bỏ qua nếu còn trong hàng dựng sẵn

    def _cache_dir_for(self, av) -> Path:
        tag = self.unet_tag
        tag += f"_{av.loop_tag}"  # đổi cách nối vòng -> clip/vòng nghỉ cũ không còn khớp khung gốc
        tag += "_rest1"  # lúc ngừng nói/vòng nghỉ dùng miệng thật đang ngậm -> dựng lại clip cũ (miệng hé, mấp máy)
        if self.r.sharp > 0:  # clip làm nét để riêng: không phát lẫn clip cũ mờ hơn
            tag += f"_sharp{self.r.sharp:g}"
        if abs(self.chin) > 1e-3:  # chỉnh cằm -> vòng nghỉ/clip riêng (không lẫn hình cằm cũ)
            tag += f"_chin{self.chin:+.2f}"
        return avatar_home() / "cache" / f"{av.dir.name}_{tag}"

    # ---------- nhiều video avatar: chuẩn bị trước, đổi nóng không tắt camera ảo ----------
    def prepare_video(self, video: str) -> dict:
        """Chuẩn bị video (khuôn mặt, latent, vòng nghỉ) mà chưa đổi sang. Chạy trong luồng dựng."""
        from .render import Avatar
        av = self.r.avatar(video)
        comp = Compositor(av)
        comp.chin = self.chin
        cdir = self._cache_dir_for(av)
        cdir.mkdir(parents=True, exist_ok=True)
        idle = self._idle_generated(av, comp, cdir)
        return {"av": av, "comp": comp, "cache_dir": cdir, "idle_gen": idle}

    def switch_video(self, video: str) -> None:
        if str(Path(video).resolve()) == str(Path(self.video).resolve()):
            return
        from .render import Avatar
        if not Avatar(video).ready:
            self.log(f"Video {Path(video).name} chưa chuẩn bị — đang chuẩn bị (lần đầu mất vài phút)...")
        t0 = time.perf_counter()
        d = self.prepare_video(video)
        idle_jpg = [d["av"].jpg_path(j).read_bytes() for j in range(d["av"].n)]
        with self.swap_lock:
            self.av, self.comp, self.cache_dir, self.idle_gen, self.idle_jpg = (d["av"], d["comp"], d["cache_dir"],
                                                                               d["idle_gen"], idle_jpg)
            self.n_src = self.av.n
            self.h, self.w = int(self.av.shape[0]), int(self.av.shape[1])
            self.k = 0
            self.video = video
        self.log(f"Đã đổi avatar sang {Path(video).name} ({time.perf_counter() - t0:.1f}s)")

    def set_chin(self, v: float) -> None:
        self.chin = max(-0.15, min(0.15, float(v)))
        self.comp.chin = self.chin

    def _load_idle(self) -> list[bytes]:
        """Khung nghỉ giữ sẵn dạng JPEG trong RAM (giải mã ~8ms thay vì đọc PNG 1080p ~30ms) -> giữ đều 25 khung/giây."""
        return [self.av.jpg_path(j).read_bytes() for j in range(self.av.n)]

    def _idle_generated(self, av=None, comp=None, cache_dir=None) -> list[bytes] | None:
        """Video gốc phần lớn đang NÓI (thường gặp: khách quay mình nói để train) -> nếu phát nguyên làm trạng thái nghỉ,
        người xem thấy miệng mấp máy mà không có tiếng. Khi đó dựng 1 lần cả vòng nghỉ (đủ 1 vòng phát) bằng chính
        mô hình với âm thanh IM LẶNG: miệng ngậm tự nhiên, mắt/đầu/tay vẫn là cử động thật. Lưu lại dùng mãi."""
        av, comp, cache_dir = av or self.av, comp or self.comp, cache_dir or self.cache_dir
        closed = float(np.mean(av.src_closed))
        if closed >= 0.6:
            return None  # video gốc đa số ngậm miệng -> dùng thẳng làm trạng thái nghỉ
        d = cache_dir / "idle_loop"
        total = av.cycle
        if (d / "done").exists():
            return [(d / f"{i:06d}.jpg").read_bytes() for i in range(total)]
        self.log(f"Video gốc đang nói ({1 - closed:.0%} khung hở miệng) -> dựng vòng nghỉ ngậm miệng {total} khung "
                 f"(làm 1 lần, ~{total / 7 / 60:.0f} phút trên RTX 3050)...")
        d.mkdir(parents=True, exist_ok=True)
        import soundfile as sf
        silent = d / "silent.wav"
        sf.write(str(silent), np.zeros(int(16000 * (total / FPS + 0.5)), np.float32), 16000)
        out, t0 = [], time.perf_counter()

        def job(i, face):
            if i >= total:
                return None
            b = cv2.imencode(".jpg", comp.compose(i, face, 1.0), [cv2.IMWRITE_JPEG_QUALITY, 94])[1].tobytes()
            (d / f"{i:06d}.jpg").write_bytes(b)
            return b

        calm = np.ones(total + 50, np.float32)  # cả vòng là im lặng -> miệng thật đang ngậm (xem Renderer._rest)
        faces = self.r.faces(str(silent), av, offset=0, calm=calm, loop=total)
        for i, b in enumerate(pipeline(enumerate(faces), job, workers=3)):
            if b is None:
                break
            out.append(b)
            if i and i % 200 == 0:
                self.log(f"  vòng nghỉ {i}/{total} ({i / (time.perf_counter() - t0):.1f} khung/s)")
        if len(out) < total:
            self.log("Dựng vòng nghỉ không đủ khung — dùng video gốc.")
            return None
        (d / "done").write_text("ok", encoding="utf-8")
        return out

    def src_frame(self, j: int) -> np.ndarray:
        return cv2.imdecode(np.frombuffer(self.idle_jpg[j], np.uint8), cv2.IMREAD_COLOR)

    # ---------- bộ nhớ đệm ----------
    def cache_path(self, key: str) -> Path:
        return self.cache_dir / f"{key}.mp4"

    def cached(self, key: str) -> bool:
        return self.cache_path(key).exists() and self.cache_path(key).with_suffix(".json").exists()

    # ---------- dựng ----------
    def render_clip(self, clip: Clip, save: bool):
        """Dựng câu nói, đẩy dần khung (JPEG) vào clip.frames để vừa dựng vừa phát."""
        n = clip.n
        gates, calm = self.r.silence_plan(clip.audio, n, self.av, offset=clip.offset)
        writer = None
        tmp = self.cache_path(clip.key).with_suffix(".part.mp4")
        if save:
            writer = subprocess.Popen([find_ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                                       "-s", f"{self.w}x{self.h}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
                                       "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(tmp)],
                                      stdin=subprocess.PIPE)
        t0 = time.perf_counter()
        batch0 = self.r.batch
        try:
            for attempt in range(3):
                try:
                    have = len(clip.frames)  # thử lại sau tràn VRAM: bỏ qua khung đã có

                    def job(i, face):
                        if i < have:
                            return None
                        g = float(gates[i]) if i < len(gates) else 1.0
                        frame = self.comp.compose(clip.offset + i, face, g)
                        return frame, cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 93])[1].tobytes()

                    faces = enumerate(self.r.faces(clip.audio, self.av, offset=clip.offset, calm=calm))
                    for res in pipeline(faces, job, workers=3):
                        if res is None:
                            continue
                        frame, jpg = res
                        clip.frames.append(jpg)
                        if writer:
                            writer.stdin.write(frame.tobytes())
                        el = time.perf_counter() - t0
                        if el > 0:
                            clip.gen_fps = len(clip.frames) / el
                    break
                except Exception as e:  # noqa: BLE001
                    if "out of memory" in str(e).lower() and self.r.batch > 1:
                        self.r.torch.cuda.empty_cache()
                        self.r.batch = max(1, self.r.batch // 2)
                        self.log(f"Tràn VRAM -> giảm batch còn {self.r.batch}, dựng tiếp")
                        continue
                    raise
            if clip.gen_fps:
                self.gen_fps = 0.7 * self.gen_fps + 0.3 * clip.gen_fps
            if writer:
                writer.stdin.close()
                writer.wait()
                if len(clip.frames) >= n:
                    final = self.cache_path(clip.key)
                    tmp.replace(final)
                    final.with_suffix(".json").write_text(json.dumps({"n": n, "offset": clip.offset,
                                                                      "audio": clip.audio}), encoding="utf-8")
                    wav = final.with_suffix(".wav")
                    if not wav.exists():
                        subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-i", clip.audio, "-ac", "1", "-ar", "48000",
                                        str(wav)], check=True)
            self.stats["rendered"] += 1
        except Exception:  # noqa: BLE001
            clip.failed = True
            self.stats["failed"] += 1
            traceback.print_exc()
            if writer and writer.poll() is None:
                try:
                    writer.stdin.close()
                except OSError:
                    pass
                writer.kill()
            tmp.unlink(missing_ok=True)
        finally:
            if self.r.batch != batch0:
                self.log(f"Giữ batch {self.r.batch} cho các câu sau (card ít VRAM)")
            clip.done.set()

    def load_cached(self, clip: Clip):
        meta = json.loads(self.cache_path(clip.key).with_suffix(".json").read_text(encoding="utf-8"))
        clip.offset, clip.n = meta["offset"], meta["n"]
        clip.video_path = str(self.cache_path(clip.key))
        clip.audio = str(self.cache_path(clip.key).with_suffix(".wav"))
        clip.gen_fps = 1e9
        clip.done.set()

    def worker(self):
        while not self.quit_ev.is_set():
            try:
                prio, _, kind, clip = self.jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            if kind == "switch":
                try:
                    self.switch_video(clip)
                except Exception as e:  # noqa: BLE001
                    self.log(f"Không đổi được avatar ({e})")
                    traceback.print_exc()
                continue
            if kind == "prepare":
                try:
                    self.prepare_video(clip)
                    self.log(f"Đã chuẩn bị xong {Path(clip).name}")
                except Exception as e:  # noqa: BLE001
                    self.log(f"Không chuẩn bị được {Path(clip).name} ({e})")
                continue
            if kind == "say":
                if self.cached(clip.key):
                    self.stats["cached_hits"] += 1
                    self.load_cached(clip)
                else:
                    self.render_clip(clip, save=True)
            elif kind == "pre" and clip.key in self.forgotten:
                continue
            elif kind == "pre" and not self.cached(clip.key):
                self.render_clip(clip, save=True)
                self.stats["prerendered"] += 1
                clip.frames.clear()  # không giữ trong RAM

    # ---------- nhận yêu cầu ----------
    def say(self, audio: str, key: str | None = None) -> Clip:
        audio = str(Path(audio).resolve())
        key = key or file_key(audio)
        n = int(self.r.audio_len(audio) * FPS)
        self._seq += 1
        # câu dựng tức thời: bắt đầu từ khung gốc mà lúc phát xong chờ đệm, trạng thái nghỉ sẽ đi tới
        wait = 0 if self.cached(key) else int(max(0.0, 1 - self.gen_fps / FPS) * n * 1.15) + 8
        clip = Clip(f"c{self._seq}", audio, key, offset=self.k + wait, n=n)
        self.jobs.put((0, self._seq, "say", clip))
        self.play_q.put(clip)
        return clip

    def prerender(self, audio: str, key: str | None = None) -> str:
        audio = str(Path(audio).resolve())
        key = key or file_key(audio)
        self.forgotten.discard(key)
        if not self.cached(key):
            self._seq += 1
            self.jobs.put((1, self._seq, "pre", Clip(f"p{self._seq}", audio, key, offset=0,
                                                       n=int(self.r.audio_len(audio) * FPS))))
        return key

    def forget(self, keys: list[str]) -> int:
        """Xóa clip không dùng nữa (kịch bản cũ) để không đầy ổ cứng. Bỏ qua clip đang phát."""
        playing = self.current.key if self.current else None
        n = 0
        for key in keys:
            if not key or key == playing or "/" in key or "\\" in key or ".." in key:
                continue
            self.forgotten.add(key)
            for ext in (".mp4", ".json", ".wav", ".part.mp4"):
                f = self.cache_path(key).with_suffix(ext) if ext != ".part.mp4" else self.cache_dir / f"{key}.part.mp4"
                try:
                    f.unlink(missing_ok=True)
                    n += ext == ".mp4"
                except OSError:  # đang được đọc -> để lần dọn sau
                    pass
        return n

    # ---------- phát ----------
    def idle_frame(self) -> np.ndarray:
        with self.swap_lock:  # không đọc lẫn khung của video cũ/mới lúc đang đổi avatar
            if self.idle_gen:  # vòng nghỉ đã dựng: khung k ứng đúng khung gốc src(k)
                f = cv2.imdecode(np.frombuffer(self.idle_gen[self.k % len(self.idle_gen)], np.uint8), cv2.IMREAD_COLOR)
            else:
                f = self.src_frame(self.av.src(self.k))
            self.k += 1
        return f

    def ready_to_start(self, clip: Clip) -> bool:
        if clip.done.is_set():
            return True
        have = len(clip.frames)
        if have < 6:
            return False
        r = max(clip.gen_fps, 0.1)
        # phát được nếu tốc độ dựng đuổi kịp phần còn lại trước khi người xem tới đó (+10% dự phòng)
        return (clip.n - have) / r * 1.1 <= clip.n / FPS

    def emit(self, frame: np.ndarray):
        if (frame.shape[1], frame.shape[0]) != self.cam_size:  # video avatar sau khác cỡ camera ảo
            frame = cv2.resize(frame, self.cam_size, interpolation=cv2.INTER_AREA)
        self.last_frame = frame
        if self.cam is not None:
            try:
                self.cam.send(frame)
            except Exception:  # noqa: BLE001
                pass

    def player(self):
        period = 1.0 / FPS
        nxt = time.perf_counter()
        pending: Clip | None = None
        prev_idle = None
        while not self.quit_ev.is_set():
            if pending is None:
                try:
                    pending = self.play_q.get_nowait()
                except queue.Empty:
                    pending = None
            if pending is not None and self.skip_ev.is_set():  # bỏ câu đang chờ dựng
                self.skip_ev.clear()
                pending.finished.set()
                pending = None
            if pending is not None and self.ready_to_start(pending):
                self.play_clip(pending, prev_idle)
                pending = None
                nxt = time.perf_counter()
                continue
            frame = self.idle_frame()
            prev_idle = frame
            self.emit(frame)
            nxt += period
            d = nxt - time.perf_counter()
            if d > 0:
                time.sleep(d)
            else:
                nxt = time.perf_counter()

    def play_clip(self, clip: Clip, prev: np.ndarray | None):
        self.current = clip
        self.skip_ev.clear()
        try:
            samples = load_audio(clip.audio)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            clip.finished.set()
            self.current = None
            return
        ths = self.audio.play(samples)
        t0 = self.audio.t0
        dur = len(samples) / 48000
        last_i = -1
        last = prev
        while not self.skip_ev.is_set() and not self.quit_ev.is_set():
            el = time.perf_counter() - t0
            if el >= dur:
                break
            i = int(el * FPS)
            if i != last_i:
                f = None if clip.failed else clip.frame(i)
                if f is None:  # dựng chưa kịp / lỗi: phát khung gốc tương ứng (giữ tiếng, không đứng hình)
                    k = clip.offset + i
                    f = (cv2.imdecode(np.frombuffer(self.idle_gen[k % len(self.idle_gen)], np.uint8), cv2.IMREAD_COLOR)
                         if self.idle_gen else self.src_frame(self.av.src(k)))
                if i < XFADE and prev is not None and prev.shape == f.shape:
                    a = (i + 1) / (XFADE + 1)
                    f = cv2.addWeighted(prev, 1 - a, f, a, 0)
                self.emit(f)
                last, last_i = f, i
            time.sleep(0.004)
        if self.skip_ev.is_set():
            self.audio.stop_ev.set()
        for t in ths:
            t.join(timeout=1)
        # trạng thái nghỉ đi tiếp từ đúng khung gốc cuối câu -> không bị giật
        self.k = clip.offset + max(last_i, 0) + 1
        clip.close()
        self.stats["spoken"] += 1
        clip.finished.set()
        self.current = None

    def preview_loop(self):
        while not self.quit_ev.is_set():
            f = self.last_frame
            if f is not None:
                s = 540 / max(f.shape[:2])
                small = cv2.resize(f, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
                self.preview_jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
            time.sleep(1 / 12)

    def status(self) -> dict:
        c = self.current
        return {"state": "speaking" if c else ("rendering" if not self.jobs.empty() else "idle"),
                "clip": c.id if c else None, "queue": self.jobs.qsize(), "gen_fps": round(self.gen_fps, 1),
                "cache_items": len(list(self.cache_dir.glob("*.json"))), "vcam": self.cam.device if self.cam else None,
                "size": [self.w, self.h], "picked": PICKED or None, "video": self.video, "chin": self.chin,
                **self.stats}

    def serve(self):
        svc = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                b = json.dumps(obj, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o)).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n) or b"{}")

            def do_GET(self):
                if self.path.startswith("/status"):
                    return self._json(svc.status())
                if self.path.startswith("/cached"):
                    from urllib.parse import parse_qs, urlparse
                    key = parse_qs(urlparse(self.path).query).get("key", [""])[0]
                    hit = bool(key) and svc.cached(key)
                    return self._json({"cached": hit, "gen_fps": round(svc.gen_fps, 1),
                                       "video": str(svc.cache_path(key)) if hit else None,
                                       "audio": str(svc.cache_path(key).with_suffix(".wav")) if hit else None})
                if self.path.startswith("/preview.mjpg"):
                    self.send_response(200)
                    self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f")
                    self.end_headers()
                    try:
                        while not svc.quit_ev.is_set():
                            j = svc.preview_jpg
                            if j:
                                self.wfile.write(b"--f\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                                 + str(len(j)).encode() + b"\r\n\r\n" + j + b"\r\n")
                            time.sleep(1 / 12)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass
                    return
                self._json({"error": "not found"}, 404)

            def do_POST(self):
                try:
                    body = self._body()
                    if self.path == "/say":
                        clip = svc.say(body["audio"], body.get("key"))
                        if body.get("wait"):
                            clip.finished.wait(timeout=600)
                        return self._json({"id": clip.id, "cached": svc.cached(clip.key) and not clip.frames,
                                           "failed": clip.failed, "finished": clip.finished.is_set()})
                    if self.path == "/prerender":
                        keys = [svc.prerender(it["audio"], it.get("key")) for it in body.get("items", [])]
                        return self._json({"keys": keys, "queue": svc.jobs.qsize()})
                    if self.path == "/forget":
                        return self._json({"deleted": svc.forget(list(body.get("keys") or []))})
                    if self.path == "/cached_many":
                        return self._json({k: svc.cached(k) for k in body.get("keys") or []})
                    if self.path == "/skip":
                        svc.skip_ev.set()
                        return self._json({"ok": True})
                    if self.path == "/config":
                        if "device_main" in body:
                            svc.audio.devices["main"] = body["device_main"] or ""
                        if "device_monitor" in body:
                            svc.audio.devices["monitor"] = body["device_monitor"] or ""
                        if "volume" in body:
                            svc.audio.volume = max(0, min(200, float(body["volume"]))) / 100
                        if "chin" in body:
                            svc.set_chin(body["chin"])
                        return self._json({"ok": True})
                    if self.path in ("/switch", "/prepare"):
                        v = body.get("video") or ""
                        if not Path(v).is_file():
                            return self._json({"error": "Không thấy file video."}, 400)
                        svc._seq += 1
                        # đổi sau các câu đang chờ dựng (ưu tiên 0), trước việc dựng sẵn (ưu tiên 1)
                        svc.jobs.put((0 if self.path == "/switch" else 2, svc._seq + 10 ** 9,
                                      self.path[1:], v))
                        return self._json({"ok": True})
                    if self.path == "/quit":
                        svc.quit_ev.set()
                        threading.Thread(target=httpd.shutdown, daemon=True).start()
                        return self._json({"ok": True})
                    return self._json({"error": "not found"}, 404)
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"error": str(e)}, 500)

        class ExclusiveServer(ThreadingHTTPServer):
            # Windows: SO_REUSEADDR (mặc định của HTTPServer) cho phép 2 tiến trình cùng nghe 1 cổng -> lệnh tới nhầm
            # tiến trình cũ. Giữ cổng độc quyền: tiến trình thứ hai sẽ báo lỗi ngay.
            allow_reuse_address = sys.platform != "win32"

            def server_bind(self):
                if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                super().server_bind()

        httpd = ExclusiveServer(("127.0.0.1", self.port), H)
        httpd.daemon_threads = True
        for target in (self.worker, self.player, self.preview_loop):
            threading.Thread(target=target, daemon=True).start()
        self.log(f"AVATAR_READY http://127.0.0.1:{self.port}  (xem trước: /preview.mjpg)")
        try:
            httpd.serve_forever()
        finally:
            self.quit_ev.set()
            if self.cam is not None:
                self.cam.close()


def watch_parent(pid: int) -> None:
    """App (tiến trình cha) chết -> thoát luôn, không để dịch vụ mồ côi giữ camera ảo / cổng / card đồ họa.
    Windows: giữ handle của tiến trình cha và chờ trên nó (không đọc stdin: đọc ống chặn trong 1 luồng làm treo
    mọi lệnh tạo tiến trình con trên Windows)."""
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


AUTO_PICK_OVER = 40.0  # video gốc dài hơn (giây) -> tự chọn đoạn đẹp nhất
AUTO_PICK_LEN = 30.0
PICKED: dict = {}  # đoạn tự chọn từ video gốc dài (giây bắt đầu/kết thúc, điểm) -> hiện trong app


def best_source(video: str, log=print) -> str:
    """Video gốc dài: tự chọn ~30 giây đẹp nhất (nhìn thẳng, rõ nét, không che mặt) làm khuôn mặt avatar.
    Chuẩn bị nhanh hơn, tốn ít ổ cứng hơn, và avatar tự nhiên hơn. Làm 1 lần / video (lưu lại)."""
    try:
        p = subprocess.run([str(Path(find_ffmpeg()).with_name("ffprobe" + Path(find_ffmpeg()).suffix)), "-v", "error",
                            "-show_entries", "format=duration", "-of", "csv=p=0", video], capture_output=True, text=True)
        dur = float(p.stdout.strip() or 0)
    except Exception:  # noqa: BLE001
        return video
    if dur <= AUTO_PICK_OVER:
        return video
    st = Path(video).stat()
    out = avatar_home() / "auto_src" / f"{Path(video).stem}_{st.st_size}_{int(st.st_mtime)}_best.mp4"
    meta = out.with_suffix(".json")
    if out.exists() and meta.exists():
        try:
            PICKED.update(json.loads(meta.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        return str(out)
    log(f"Tự chọn đoạn đẹp nhất trong video gốc dài {dur:.0f} giây (làm 1 lần)...")
    from .pick_source import pick
    rep = pick(video, str(out), AUTO_PICK_LEN, log=log)
    meta.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    PICKED.update(rep)
    log(f"Tự chọn đoạn đẹp nhất: giây {rep['start']:.0f}–{rep['end']:.0f} (điểm {rep['score']:.2f}, "
        f"cả video {rep['score_all']:.2f}).")
    return str(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--unet")
    ap.add_argument("--port", type=int, default=17891)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--sharp", type=float, default=1.0, help="làm nét miệng Real-ESRGAN (0 = tắt, 0..1)")
    ap.add_argument("--chin", type=float, default=0.0, help="chỉnh cằm -0.15..0.15")
    ap.add_argument("--no-vcam", action="store_true")
    ap.add_argument("--device-main", default="")
    ap.add_argument("--device-monitor", default="")
    ap.add_argument("--parent-pid", type=int, default=0, help="tự thoát khi tiến trình app này đóng/chết")
    args = ap.parse_args(argv)
    if args.parent_pid:
        watch_parent(args.parent_pid)
    video = best_source(str(Path(args.video).resolve()), log=lambda m: print(m, flush=True))
    svc = AvatarService(video, str(Path(args.unet).resolve()) if args.unet else None,
                        args.port, batch=args.batch, vcam=not args.no_vcam, log=lambda m: print(m, flush=True), sharp=args.sharp, chin=args.chin)
    svc.audio.devices = {"main": args.device_main, "monitor": args.device_monitor}
    svc.serve()


if __name__ == "__main__":
    main()
