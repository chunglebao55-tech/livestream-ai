"""Công cụ avatar trong app: kiểm tra video mẫu, tự chấm khẩu hình, đóng gói dữ liệu để train riêng.

Mọi việc nặng chạy bằng Python của gói Avatar (avatar_lab) ở tiến trình con, mỗi lúc một việc, app chỉ hỏi tiến độ.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

from .avatar_real import avatar_home, env_python, lab_dir
from .config import config_dir

# Câu thử có nhiều âm b/p/m (đầu + cuối chữ), o/ô/u, ph/v và chỗ ngắt nghỉ — giống câu dùng khi phát triển
SELFTEST_TEXT = ("Bạn ơi, mẫu áo mới về đẹp lắm. Mua ba bộ, shop bớt thêm mười phần trăm. "
                 "Màu xanh biển, vải mềm, mặc vào mát mẻ. Vô xem liền nha, phí ship miễn phí luôn!")

PACK_FILES = ["lab/*.py", "cloud/*.sh", "requirements-musetalk.txt", "README.md"]


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _file_tag(path: str) -> str:
    st = Path(path).stat()
    return hashlib.sha1(f"{Path(path).resolve()}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8")).hexdigest()[:16]


def _safe_name(name: str, default: str = "avatar") -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", name or "").replace("đ", "d").replace("Đ", "D")
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", s.encode("ascii", "ignore").decode()).strip("_").lower()
    return s[:40] or default


class AvatarTools:
    def __init__(self, settings, avatar_real, log):
        self.settings = settings
        self.avatar_real = avatar_real
        self.log = log
        self.job: dict = {"kind": None, "running": False}
        self._lock = threading.Lock()

    # ---------- chung ----------
    def status(self) -> dict:
        return dict(self.job)

    def _start(self, kind: str, fn, *args) -> dict:
        with self._lock:
            if self.job.get("running"):
                return {"ok": False, "error": "Đang làm việc khác — chờ xong rồi bấm lại."}
            if not env_python().exists():
                return {"ok": False, "error": "Chưa cài gói Avatar — bấm 📦 Cài gói Avatar trước."}
            self.job = {"kind": kind, "running": True, "step": "Đang bắt đầu...", "started": time.time()}

        def run():
            try:
                res = fn(*args)
                self.job.update(running=False, step="Xong", result=res)
            except Exception as e:  # noqa: BLE001
                self.job.update(running=False, step="Lỗi", error=str(e)[-400:])
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def _lab(self, *args: str, timeout: float = 1800, ok_codes=(0,)) -> str:
        p = subprocess.run([str(env_python()), "-m", *args], cwd=str(lab_dir()), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, creationflags=_flags(),
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        if p.returncode not in ok_codes:
            tail = (p.stderr or p.stdout or "").strip().splitlines()[-3:]
            raise RuntimeError(" | ".join(tail) or f"mã lỗi {p.returncode}")
        return p.stdout

    # ---------- 1. kiểm tra video mẫu ----------
    def check_video(self, path: str) -> dict:
        if not path or not Path(path).exists():
            return {"ok": False, "error": "Chưa chọn video hoặc không thấy file."}
        return self._start("check", self._check, path)

    def _check(self, path: str) -> dict:
        out = config_dir() / "video_check" / f"{_file_tag(path)}.json"
        if not out.exists():
            self.job["step"] = "Đang xem từng khung hình (khuôn mặt, độ nét, ánh sáng, tiếng)..."
            # check_video trả 1 = "chưa đạt chuẩn train" nhưng vẫn có kết quả
            self._lab("lab.check_video", "--video", path, "--out", str(out), ok_codes=(0, 1))
            if not out.exists():
                raise RuntimeError("Không đọc được video (file hỏng hoặc định dạng lạ).")
        rep = json.loads(out.read_text(encoding="utf-8"))
        if isinstance(rep, list):  # bản cũ chỉ lưu danh sách
            rep = {"checks": rep}
        return rep

    # ---------- 2. tự chấm khẩu hình ----------
    def selftest(self) -> dict:
        if not self.avatar_real.running:
            return {"ok": False, "error": "Bấm ▶ Khởi động avatar trước, đợi sẵn sàng rồi chấm."}
        return self._start("selftest", self._selftest)

    def _selftest(self) -> dict:
        ts = time.strftime("%Y%m%d_%H%M%S")
        d = avatar_home() / "reports" / f"cham_{ts}"
        d.mkdir(parents=True, exist_ok=True)
        self.job["step"] = "Đọc câu thử bằng giọng offline (có nhiều âm b/p/m)..."
        wav, words = d / "cau_thu.wav", d / "cau_thu.words.json"
        import asyncio
        from .tts import synthesize
        s = self.settings.all()
        try:
            data = asyncio.run(synthesize(SELFTEST_TEXT, s.get("voice") or "", 0, 100))
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Không đọc được câu thử bằng giọng offline: {exc}") from None
        wav.write_bytes(data)
        self.job["step"] = "Ước lượng mốc thời gian từng chữ..."
        self._lab("lab.words_align", "--audio", str(wav), "--text", SELFTEST_TEXT, "--out", str(words), timeout=120)
        if not words.exists():
            raise RuntimeError("Không ước lượng được mốc thời gian từng chữ của câu thử.")
        key = "selftest_" + hashlib.sha1(ts.encode()).hexdigest()[:12]
        self.job["step"] = "Avatar đang dựng câu thử..."
        self.avatar_real.prerender([{"audio": str(wav), "key": key}])
        t0, info = time.time(), {}
        while time.time() - t0 < 900:
            info = self.avatar_real.cached(key)
            if info.get("cached"):
                break
            if not self.avatar_real.running:
                raise RuntimeError("Avatar đã dừng giữa chừng.")
            time.sleep(1.5)
        else:
            raise RuntimeError("Dựng câu thử quá lâu (hơn 15 phút).")
        video = info.get("video")
        if not video:
            raise RuntimeError("Gói Avatar cũ chưa hỗ trợ chấm — cài lại bản mới.")
        self.job["step"] = "Đang chấm khẩu hình từng khung..."
        out = d / "bao_cao"
        self._lab("lab.evaluate", "--video", video, "--audio", info.get("audio") or str(wav), "--words", str(words),
                  "--out", str(out), timeout=900)
        # giữ một bản video có tiếng trong thư mục báo cáo để xem lại, rồi xóa khỏi bộ đệm phát live
        try:
            ff = _ffmpeg()
            if ff:
                subprocess.run([ff, "-v", "error", "-y", "-i", video, "-i", info.get("audio") or str(wav),
                                "-c:v", "copy", "-c:a", "aac", "-shortest", str(d / "cau_thu.mp4")],
                               creationflags=_flags(), timeout=120)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.avatar_real.forget([key])
        except Exception:  # noqa: BLE001
            pass
        res = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        checks = res.get("checks") or []
        measured = [c for c in checks if c.get("pass") is not None]
        passed = [c for c in measured if c["pass"]]
        lips = [{"label": c["label"], "pass": c["pass"], "value": c.get("value"), "rule": c.get("rule")}
                for c in checks if c.get("group") == 1]
        return {"passed": len(passed), "measured": len(measured), "report": str(out.with_suffix(".html")),
                "folder": str(d), "lips": lips,
                "failed": [c["label"] for c in measured if not c["pass"]]}

    # ---------- 3. train nhẹ ngay trên máy này (LoRA, card 6GB chạy được) ----------
    def train_local(self, video: str) -> dict:
        if not video or not Path(video).exists():
            return {"ok": False, "error": "Chưa chọn avatar (video người thật)."}
        if self.avatar_real.running:
            return {"ok": False, "error": "Bấm ⏹ Dừng avatar trước (train cần card trống), train xong bật lại."}
        return self._start("train", self._train, video)

    def _train(self, video: str) -> dict:
        out = avatar_home() / "runs" / f"{_safe_name(Path(video).stem)}_lora_{time.strftime('%Y%m%d_%H%M')}"
        self.job["step"] = "Đang nạp mô hình và tiếng của video..."
        p = subprocess.Popen([str(env_python()), "-m", "lab.lora_train", "--video", video, "--out", str(out),
                              "--steps", "600", "--eval-every", "50"],
                             cwd=str(lab_dir()), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", creationflags=_flags(),
                             env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        tail: list[str] = []
        for line in p.stdout:
            line = line.strip()
            if not line or "warning" in line.lower():
                continue
            tail = (tail + [line])[-5:]
            m = re.match(r"bước (\d+)/(\d+).*giữ lại ([\d.]+) \(gốc ([\d.]+)\)", line)
            if m:
                s, tot, hl, base = int(m[1]), int(m[2]), float(m[3]), float(m[4])
                self.job["step"] = (f"Đang train {s}/{tot} bước ({100 * s // tot}%) · sai khác so với mặt thật "
                                    f"giảm {100 * (1 - hl / base):.0f}% so với mô hình gốc")
            elif line.startswith("Đang chơi game"):
                self.job["step"] = "Đang chơi game → tạm dừng train, nhường card. Tắt game sẽ train tiếp."
        p.wait()
        if p.returncode != 0:
            raise RuntimeError(" | ".join(tail[-3:]) or f"mã lỗi {p.returncode}")
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        unet = out / "best_unet.pth"
        gain = round(100 * (1 - res["best_holdout"] / res["base_holdout"]), 1)
        if unet.exists():
            self.settings.update({"avatar_real_unet": str(unet)})  # dùng luôn mô hình mới
        return {"unet": str(unet) if unet.exists() else "", "gain": gain, "folder": str(out),
                "frames": res["frames_train"], "best_step": res["best_step"]}

    # ---------- 4. xuất video nhép môi từ file âm thanh bất kỳ ----------
    def export_video(self, audio: str, video: str | None = None) -> dict:
        s = self.settings.all()
        video = video or s.get("avatar_real_video") or ""
        if not audio or not Path(audio).exists():
            return {"ok": False, "error": "Chưa chọn file âm thanh."}
        if not video or not Path(video).exists():
            return {"ok": False, "error": "Chưa chọn avatar (video người thật)."}
        if self.avatar_real.running:
            return {"ok": False, "error": "Bấm ⏹ Dừng avatar trước (xuất video cần card trống), xuất xong bật lại."}
        return self._start("export", self._export, audio, video, s.get("avatar_real_unet") or "")

    def _export(self, audio: str, video: str, unet: str) -> dict:
        out_dir = avatar_home() / "exports"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{_safe_name(Path(audio).stem, 'video')}_{time.strftime('%Y%m%d_%H%M%S')}.mp4"
        self.job["step"] = "Đang dựng video nhép môi (card dựng ~7–13 khung/giây)..."
        args = ["lab.render", "--video", video, "--audio", audio, "--out", str(out)]
        if unet and Path(unet).exists():
            args += ["--unet", unet]
        self._lab(*args, timeout=3600)
        if not out.exists():
            raise RuntimeError("Không tạo được video.")
        return {"video": str(out), "folder": str(out_dir), "size_mb": round(out.stat().st_size / 2**20, 1)}

    # ---------- 5. đóng gói train trên máy thuê ----------
    def train_pack(self, videos: list[str], name: str) -> dict:
        videos = [v for v in videos or [] if v and Path(v).exists()]
        if not videos:
            return {"ok": False, "error": "Chọn ít nhất 1 video quay mẫu (1–3 phút, có tiếng)."}
        return self._start("pack", self._pack, videos, _safe_name(name))

    def _pack(self, videos: list[str], name: str) -> dict:
        out_dir = avatar_home() / "train_packs"
        out_dir.mkdir(parents=True, exist_ok=True)
        zpath = out_dir / f"{name}_{time.strftime('%Y%m%d_%H%M')}.zip"
        lab = lab_dir()
        tmp = zpath.with_suffix(".part")
        with zipfile.ZipFile(tmp, "w") as z:
            for pat in PACK_FILES:
                for f in sorted(lab.glob(pat)):
                    data = f.read_bytes()
                    if f.suffix == ".sh":
                        data = data.replace(b"\r\n", b"\n")  # chạy trên Linux
                    z.writestr(f"avatar_lab/{f.relative_to(lab).as_posix()}", data, zipfile.ZIP_DEFLATED)
            names = []
            for i, v in enumerate(videos, 1):
                self.job["step"] = f"Chép video {i}/{len(videos)}..."
                arc = f"videos/video{i}{Path(v).suffix.lower() or '.mp4'}"
                z.write(v, arc, zipfile.ZIP_STORED)  # video đã nén sẵn
                names.append(arc)
            cmd = f"bash avatar_lab/cloud/setup_and_train.sh {name} " + " ".join(names)
            z.writestr("HUONG_DAN.txt", GUIDE.format(name=name, cmd=cmd, zip=zpath.name).replace("\n", "\r\n"),
                       zipfile.ZIP_DEFLATED)
            z.writestr("chay.sh", f"#!/usr/bin/env bash\nset -e\ncd \"$(dirname \"$0\")\"\n{cmd}\n", zipfile.ZIP_DEFLATED)
        tmp.replace(zpath)
        size_mb = zpath.stat().st_size / 2**20
        return {"zip": str(zpath), "folder": str(out_dir), "size_mb": round(size_mb, 1), "name": name, "cmd": cmd,
                "videos": len(videos)}


def _ffmpeg() -> str | None:
    """ffmpeg mà gói Avatar đang dùng (ưu tiên bản LGPL cài qua winget, rồi PATH)."""
    p = subprocess.run([str(env_python()), "-c", "from lab.evaluate import find_ffmpeg; print(find_ffmpeg())"],
                       cwd=str(lab_dir()), capture_output=True, text=True, timeout=60, creationflags=_flags())
    exe = (p.stdout or "").strip().splitlines()[-1:] or [""]
    return exe[0] if exe[0] and Path(exe[0]).exists() else None


GUIDE = """GÓI TRAIN AVATAR RIÊNG: {name}
======================================

Mục đích: dạy mô hình khẩu hình của ĐÚNG người này (răng, môi, cách mở miệng) để nhép giống hệt người thật.
Cần máy thuê GPU Linux có card >= 24GB (khuyên 48-80GB): RunPod, Vast.ai, Lambda... Mất khoảng 1-3 giờ.

1. Thuê máy: chọn mẫu có sẵn PyTorch + CUDA 11.8 trở lên, ổ đĩa >= 60GB.
2. Tải file {zip} lên máy thuê (kéo thả vào Jupyter, hoặc scp), rồi mở Terminal:

     cd /workspace
     unzip {zip} -d goi_{name}
     cd goi_{name}
     bash chay.sh

   (lệnh trong chay.sh:  {cmd})

3. Chạy xong, tải về máy file:
     ~/LiveMate-Avatar/runs/{name}/best_unet.pth
   (thư mục select/ bên cạnh có video + báo cáo chấm điểm từng bản để xem bằng mắt)

4. Trong app LiveMate > Avatar người thật > "Mô hình đã train riêng": chọn file best_unet.pth > Khởi động avatar.
   Rồi bấm "Tự chấm khẩu hình" để so điểm với mô hình gốc.

Lưu ý: chỉ train trên video của chính bạn hoặc người đã đồng ý. Train xong nhớ TẮT máy thuê để không mất tiền.
"""
