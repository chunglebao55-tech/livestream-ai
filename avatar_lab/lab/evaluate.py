"""Chấm điểm video avatar nói theo 5 tiêu chí (khớp khẩu hình, chi tiết miệng, ổn định, hòa trộn, cơ mặt).

Cách dùng:
  python -m lab.evaluate --video out.mp4 [--source goc.mp4 --source-map pingpong] [--words words.json]
                         [--ref video_that.mp4] [--out bao_cao]

  --video   video cần chấm (có tiếng).
  --ref     video THẬT của cùng người (vd. đoạn giữ lại không dùng để train) -> làm mốc "tự nhiên" để so tỉ lệ.
  --source  video gốc mà mô hình đã dán miệng lên (để đo đường ghép, ánh sáng, nhiễu hạt chính xác).
            --source-map: cách khung hình kết quả ứng với khung gốc: same | loop | pingpong (MuseTalk dùng pingpong).
  --words   lời thoại có mốc thời gian từng chữ [{"word","start","end"}] (lab.words_align ước lượng) -> kiểm tra b/p/m, o/u, ph/v.

Kết quả: <out>.json, <out>.html (bảng đạt/chưa đạt) và <out>_bilabial.png (ảnh miệng tại các âm b/p/m để xem bằng mắt).
Mọi số đo được chuẩn hóa theo khoảng cách hai khóe mắt ngoài (=100 điểm ảnh chuẩn) nên so được giữa các video.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

from .vn_phonetics import events_from_words

# ---------- chỉ số điểm mốc MediaPipe FaceMesh (478 điểm) ----------
EYE_L_OUT, EYE_R_OUT = 33, 263
NASION, NOSE_TIP, CHIN = 168, 1, 152
UP_INNER = [82, 13, 312]
LO_INNER = [87, 14, 317]
CORNER_L_IN, CORNER_R_IN = 78, 308
CORNER_L, CORNER_R = 61, 291
OUTER_LIPS = [61, 185, 40, 39, 37, 0, 267, 269, 270, 409, 291, 375, 321, 405, 314, 17, 84, 181, 91, 146]
INNER_LIPS = [78, 191, 80, 81, 82, 13, 312, 311, 310, 415, 308, 324, 318, 402, 317, 14, 87, 178, 88, 95]
JAW = [172, 136, 150, 149, 176, 148, 152, 377, 400, 378, 379, 365, 397]
CHEEK_LOW = [207, 427]  # má dưới cạnh miệng (vùng mô hình vẽ lại)
CHEEK_UP = [117, 346]  # gò má dưới mắt (vùng giữ nguyên)
CHIN_SKIN = 199  # da cằm dưới môi
EYE_L = [33, 160, 158, 133, 153, 144]
EYE_R = [362, 385, 387, 263, 373, 380]
MOTION_SET = [61, 291, 0, 17, 13, 14, 152, 148, 377, 207, 427, 205, 425]  # môi, cằm, má: dùng đo rung

CANON = 384  # khung chuẩn: hai khóe mắt ngoài ở (142,150) và (242,150)
EYE_TPL = np.float32([[142, 150], [242, 150]])


_FFMPEG: str | None = None


def find_ffmpeg() -> str:
    """ffmpeg bản LGPL (BtbN, cài qua winget bởi setup) trước; ffmpeg người dùng tự cài chỉ là dự phòng."""
    global _FFMPEG
    if _FFMPEG:
        return _FFMPEG
    import os
    cands = [os.environ.get("LIVEMATE_FFMPEG") or ""]
    winget = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Microsoft" / "WinGet" / "Packages"
    cands += [str(p) for p in sorted(winget.glob("BtbN.FFmpeg.LGPL*/*/bin/ffmpeg.exe"), reverse=True)]
    cands += [shutil.which("ffmpeg") or ""]
    cands += [str(p) for p in winget.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe")]
    for c in cands:
        if c and Path(c).exists():
            _FFMPEG = c
            return c
    raise SystemExit("Không tìm thấy ffmpeg (chạy lại trình cài gói)")


_H264: str | None = None


def _pick_h264() -> str:
    """Bộ mã hóa H.264 dùng được trên máy, ưu tiên loại không GPL: NVENC (card NVIDIA) -> libx264 (chỉ khi ffmpeg
    người dùng tự cài có sẵn) -> Media Foundation (có sẵn trong Windows) -> OpenH264."""
    ff = find_ffmpeg()
    try:
        enc = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30).stdout
    except Exception:  # noqa: BLE001
        enc = ""
    for name in ("h264_nvenc", "libx264", "h264_mf", "libopenh264"):
        if f" {name} " not in enc:
            continue
        test = [ff, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:r=25:d=0.2", "-pix_fmt", "yuv420p",
                *_h264_for(name, 18, True), "-f", "null", "-"]
        try:
            if subprocess.run(test, capture_output=True, timeout=60).returncode == 0:
                return name
        except Exception:  # noqa: BLE001
            continue
    return "mpeg4"


def _h264_for(name: str, crf: int, fast: bool) -> list[str]:
    if name == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4" if fast else "p6", "-tune", "hq", "-rc", "vbr", "-cq", str(crf + 1),
                "-b:v", "0"]
    if name == "libx264":
        return ["-c:v", "libx264", "-preset", "veryfast" if fast else "medium", "-crf", str(crf)]
    if name == "h264_mf":
        return ["-c:v", "h264_mf", "-rate_control", "quality", "-quality", str(max(50, min(100, 116 - 2 * crf)))]
    if name == "libopenh264":
        return ["-c:v", "libopenh264", "-b:v", "12M" if crf <= 14 else "8M"]
    return ["-c:v", "mpeg4", "-q:v", "2"]


def h264_args(crf: int = 16, fast: bool = False) -> list[str]:
    """Tham số ffmpeg mã hóa video H.264 chất lượng ~crf (nhỏ = đẹp hơn). Dò bộ mã hóa một lần rồi nhớ."""
    global _H264
    if _H264 is None:
        _H264 = _pick_h264()
    return _h264_for(_H264, crf, fast)


def read_audio(path: str, sr: int = 16000) -> np.ndarray:
    p = subprocess.run([find_ffmpeg(), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def frame_envelope(audio: np.ndarray, sr: int, fps: float, n: int) -> np.ndarray:
    """Âm lượng (dB) theo từng khung hình video."""
    win = int(sr / fps)
    out = np.full(n, -100.0)
    for i in range(n):
        c = int((i + 0.5) / fps * sr)
        seg = audio[max(0, c - win): c + win]
        if len(seg):
            out[i] = 20 * np.log10(np.sqrt(np.mean(seg ** 2)) + 1e-6)
    return out


def speech_mask(env_db: np.ndarray) -> np.ndarray:
    if env_db.max() < -70:
        return np.zeros_like(env_db, bool)
    floor, peak = np.percentile(env_db, 10), np.percentile(env_db, 97)
    thr = max(floor + 12, peak - 32)
    m = env_db > thr
    # lấp lỗ ngắn < 120ms trong câu nói
    m2 = m.copy()
    gap = 3
    for i in range(len(m)):
        if not m[i]:
            l = m[max(0, i - gap):i].any()
            r = m[i + 1:i + 1 + gap].any()
            m2[i] = l and r
    return m2


def runs(mask: np.ndarray, value: bool = True):
    i, n = 0, len(mask)
    while i < n:
        if mask[i] == value:
            j = i
            while j < n and mask[j] == value:
                j += 1
            yield i, j
            i = j
        else:
            i += 1


# ---------- đo từng khung hình ----------
def avatar_home() -> Path:
    import os
    if os.environ.get("AVATAR_HOME"):
        return Path(os.environ["AVATAR_HOME"])
    new, old = Path.home() / "LiveMate-Avatar", Path.home() / "LivestreamAI-Avatar"
    return old if (not new.exists() and old.is_dir()) else new


def landmarker_model() -> str:
    p = avatar_home() / "MuseTalk" / "models" / "mediapipe" / "face_landmarker.task"
    if not p.exists():
        raise SystemExit(f"Thiếu {p} — chạy: python -m lab.download_weights --musetalk {p.parents[2]}")
    return str(p)


class FaceTracker:
    """478 điểm mốc MediaPipe. Chế độ IMAGE: dò lại từng khung, KHÔNG làm mượt -> đo đúng rung/giật thật."""

    def __init__(self):
        import mediapipe as mp
        from mediapipe.tasks import python as mpt
        from mediapipe.tasks.python import vision
        self.mp = mp
        opts = vision.FaceLandmarkerOptions(base_options=mpt.BaseOptions(model_asset_path=landmarker_model()),
                                            running_mode=vision.RunningMode.IMAGE, num_faces=1,
                                            min_face_detection_confidence=0.5)
        self.det = vision.FaceLandmarker.create_from_options(opts)

    def __call__(self, bgr: np.ndarray) -> np.ndarray | None:
        h, w = bgr.shape[:2]
        img = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(bgr[..., ::-1]))
        res = self.det.detect(img)
        if not res.face_landmarks:
            return None
        return np.array([[p.x * w, p.y * h] for p in res.face_landmarks[0]], np.float32)


def align(lm: np.ndarray) -> np.ndarray:
    """Ma trận đồng dạng đưa mặt về khung chuẩn (bù xoay/lắc/zoom đầu)."""
    M, _ = cv2.estimateAffinePartial2D(lm[[EYE_L_OUT, EYE_R_OUT]], EYE_TPL)
    if M is None:  # 2 điểm luôn đủ, phòng hờ
        M = np.float32([[1, 0, 0], [0, 1, 0]])
    return M


def tf(M: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return pts @ M[:, :2].T + M[:, 2]


def poly_mask(shape, pts) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.round(pts).astype(np.int32)], 255)
    return m


def circle_mask(shape, c, r) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    cv2.circle(m, (int(round(c[0])), int(round(c[1]))), r, 255, -1)
    return m


def masked_stat(img: np.ndarray, m: np.ndarray, fn) -> float:
    v = img[m > 0]
    return float(fn(v)) if v.size > 20 else float("nan")


def ear(p: np.ndarray) -> float:
    a = np.linalg.norm(p[1] - p[5]) + np.linalg.norm(p[2] - p[4])
    return float(a / (2 * np.linalg.norm(p[0] - p[3]) + 1e-6))


class VideoSource:
    """Đọc video gốc theo chỉ số khung (giữ bộ đệm nhỏ, đọc tuần tự)."""

    def __init__(self, path: str, mapping: str):
        self.cap = cv2.VideoCapture(path)
        self.n = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.mapping = mapping
        self.pos = 0
        self.cache: dict[int, np.ndarray] = {}

    def index(self, i: int) -> int:
        if self.mapping == "same":
            return min(i, self.n - 1)
        if self.mapping == "loop":
            return i % self.n
        period = 2 * self.n  # pingpong: 0..n-1, n-1..0
        k = i % period
        return k if k < self.n else period - 1 - k

    def get(self, i: int) -> np.ndarray | None:
        j = self.index(i)
        if j in self.cache:
            return self.cache[j]
        if j < self.pos:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, j)
            self.pos = j
        frame = None
        while self.pos <= j:
            ok, frame = self.cap.read()
            self.pos += 1
            if not ok:
                return None
        if len(self.cache) > 64:
            self.cache.clear()
        self.cache[j] = frame
        return frame


def analyze(path: str, source: str | None = None, source_map: str = "pingpong", keep_times=(), sample_every: int = 3,
            max_frames: int | None = None, audio_path: str | None = None, gt: bool = False) -> dict:
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise SystemExit(f"Không mở được video: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    tracker = FaceTracker()
    src = VideoSource(source, source_map) if source else None
    keep_frames = {int(t * fps) for t in keep_times}
    rows, crops, prev = [], {}, []
    seam_rows = []
    i = 0
    while True:
        ok, frame = cap.read()
        if not ok or (max_frames and i >= max_frames):
            break
        lm = tracker(frame)
        r = {"i": i, "ok": lm is not None}
        if lm is not None:
            M = align(lm)
            c = tf(M, lm)  # điểm mốc trong khung chuẩn (đơn vị: 1/100 khoảng cách mắt)
            face = cv2.warpAffine(frame, M, (CANON, CANON), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            gray = cv2.cvtColor(face, cv2.COLOR_BGR2GRAY).astype(np.float32)
            lab = cv2.cvtColor(face, cv2.COLOR_BGR2LAB).astype(np.float32)
            lap = cv2.Laplacian(gray, cv2.CV_32F, ksize=3)
            hp = gray - cv2.GaussianBlur(gray, (0, 0), 1.2)  # nhiễu hạt + vân mịn

            ap = float(np.mean(np.linalg.norm(c[UP_INNER] - c[LO_INNER], axis=1))) / 100
            width = float(np.linalg.norm(c[CORNER_L_IN] - c[CORNER_R_IN])) / 100
            jaw = float(c[CHIN, 1] - c[NASION, 1]) / 100
            outer = poly_mask(gray.shape, c[OUTER_LIPS])
            inner = poly_mask(gray.shape, c[INNER_LIPS])
            lips_ring = cv2.subtract(outer, inner)
            eye_box = np.zeros_like(outer)
            for e in (EYE_L, EYE_R):
                x0, y0 = c[e].min(0) - 6
                x1, y1 = c[e].max(0) + 6
                cv2.rectangle(eye_box, (int(x0), int(y0)), (int(x1), int(y1)), 255, -1)
            # răng: điểm sáng, ít màu trong lòng miệng
            teeth = ((inner > 0) & (lab[..., 0] > np.percentile(lab[..., 0][inner > 0], 60) if inner.any() else inner > 0)
                     & (np.abs(lab[..., 1] - 128) + np.abs(lab[..., 2] - 128) < 30)).astype(np.uint8) * 255
            low_skin = sum(circle_mask(gray.shape, c[k], 12) for k in CHEEK_LOW).clip(0, 255).astype(np.uint8)
            low_skin = cv2.bitwise_or(low_skin, circle_mask(gray.shape, c[CHIN_SKIN], 10))
            up_skin = sum(circle_mask(gray.shape, c[k], 12) for k in CHEEK_UP).clip(0, 255).astype(np.uint8)

            r.update({
                "ap": ap, "width": width, "jaw": jaw,
                "corner_l": c[CORNER_L].tolist(), "corner_r": c[CORNER_R].tolist(),
                "cheek": c[[205, 425]].mean(0).tolist(),
                "motion": c[MOTION_SET].tolist(),
                "ear": (ear(c[EYE_L]) + ear(c[EYE_R])) / 2,
                "head": [float(math.degrees(math.atan2(M[1, 0], M[0, 0]))), float(math.hypot(M[0, 0], M[1, 0])),
                         float(M[0, 2]), float(M[1, 2])],
                "sharp_mouth": masked_stat(lap, cv2.dilate(outer, np.ones((7, 7), np.uint8)), np.var),
                "sharp_eyes": masked_stat(lap, eye_box, np.var),
                "lip_hf": masked_stat(hp, lips_ring, np.std),
                "teeth_hf": masked_stat(hp, teeth, np.std) if ap > 0.12 else float("nan"),
                "teeth_px": int((teeth > 0).sum()) if ap > 0.12 else 0,
                "noise_low": masked_stat(hp, low_skin, np.std),
                "noise_up": masked_stat(hp, up_skin, np.std),
                "lab_low": [masked_stat(lab[..., k], low_skin, np.mean) for k in range(3)],
                "lab_up": [masked_stat(lab[..., k], up_skin, np.mean) for k in range(3)],
            })
            # nhấp nháy (flicker): sai phân bậc 2 theo thời gian trên ảnh đã căn mặt
            low_box = np.zeros_like(outer)
            ymid = int(c[NOSE_TIP, 1])
            cv2.rectangle(low_box, (int(c[CORNER_L, 0]) - 30, ymid), (int(c[CORNER_R, 0]) + 30, int(c[CHIN, 1])), 255, -1)
            up_box = np.zeros_like(outer)
            cv2.rectangle(up_box, (120, 110), (264, ymid - 10), 255, -1)
            prev.append((gray, low_box, up_box))
            if len(prev) > 3:
                prev.pop(0)
            if len(prev) == 3 and rows and rows[-1].get("ok") and len(rows) >= 2 and rows[-2].get("ok"):
                g0, g1, g2 = prev[0][0], prev[1][0], prev[2][0]
                d2 = np.abs(g1 - (g0 + g2) / 2)
                rows[-1]["flick_low"] = masked_stat(d2, prev[1][1], np.mean)
                rows[-1]["flick_up"] = masked_stat(d2, prev[1][2], np.mean)

            if i in keep_frames or any(abs(i - k) <= 2 for k in keep_frames):
                x0, y0 = c[OUTER_LIPS].min(0) - 24
                x1, y1 = c[OUTER_LIPS].max(0) + 24
                crops[i] = face[max(0, int(y0)):int(y1), max(0, int(x0)):int(x1)].copy()

            # --gt: video gốc chính là bản quay thật của CÙNG câu nói -> so khung-với-khung
            if src is not None and gt:
                sf = src.get(i)
                lm_s = tracker(sf) if sf is not None else None
                if lm_s is not None:
                    cs = tf(align(lm_s), lm_s)
                    r["ap_gt"] = float(np.mean(np.linalg.norm(cs[UP_INNER] - cs[LO_INNER], axis=1))) / 100
                    sface = cv2.warpAffine(sf, M, (CANON, CANON), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
                    mm = cv2.dilate(cv2.bitwise_or(outer, poly_mask(gray.shape, tf(M, lm_s)[OUTER_LIPS])),
                                    np.ones((15, 15), np.uint8))
                    r["mouth_l1"] = masked_stat(np.abs(face.astype(np.float32) - sface.astype(np.float32)).mean(-1),
                                                mm, np.mean)
            # đường ghép / ánh sáng so với video gốc (lấy mẫu thưa)
            if src is not None and i % sample_every == 0:
                sf = src.get(i)
                if sf is not None and sf.shape == frame.shape:
                    seam_rows.append(seam_metrics(face, cv2.warpAffine(sf, M, (CANON, CANON), flags=cv2.INTER_LINEAR,
                                                                         borderMode=cv2.BORDER_REFLECT), c))
        else:
            prev.clear()
        rows.append(r)
        i += 1
    cap.release()
    audio = read_audio(audio_path or path)
    return {"fps": fps, "rows": rows, "crops": crops, "seam": seam_rows, "audio": audio, "path": path}


def seam_metrics(gen: np.ndarray, src: np.ndarray, c: np.ndarray) -> dict | None:
    """So khung kết quả với khung gốc: vùng bị vẽ lại, viền ghép, lệch màu và nhiễu hạt."""
    g = cv2.cvtColor(gen, cv2.COLOR_BGR2LAB).astype(np.float32)
    s = cv2.cvtColor(src, cv2.COLOR_BGR2LAB).astype(np.float32)
    diff = np.abs(g - s).sum(-1)
    changed = (cv2.GaussianBlur(diff, (0, 0), 2) > 6).astype(np.uint8) * 255
    n, lbl, stats, _ = cv2.connectedComponentsWithStats(changed)
    if n <= 1:
        return None
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    region = (lbl == k).astype(np.uint8) * 255
    region = cv2.morphologyEx(region, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    area = int((region > 0).sum())
    if area < 400:
        return None
    x, y, w, h = cv2.boundingRect(region)
    ker = np.ones((5, 5), np.uint8)
    ring = cv2.subtract(cv2.dilate(region, ker), cv2.erode(region, ker))
    inner_ring = cv2.subtract(region, cv2.erode(region, np.ones((15, 15), np.uint8)))
    outer_ring = cv2.subtract(cv2.dilate(region, np.ones((15, 15), np.uint8)), region)
    # bỏ môi khỏi vùng so màu/nhiễu (môi đổi hình là đương nhiên)
    lips = cv2.dilate(poly_mask(region.shape, c[OUTER_LIPS]), np.ones((11, 11), np.uint8))
    inner_ring = cv2.bitwise_and(inner_ring, cv2.bitwise_not(lips))
    skin_core = cv2.bitwise_and(cv2.erode(region, np.ones((9, 9), np.uint8)), cv2.bitwise_not(lips))
    outer_ring = cv2.bitwise_and(outer_ring, cv2.bitwise_not(lips))

    def grad(img):
        L = img[..., 0]
        return cv2.magnitude(cv2.Sobel(L, cv2.CV_32F, 1, 0), cv2.Sobel(L, cv2.CV_32F, 0, 1))

    def noise(img):
        L = img[..., 0]
        return L - cv2.GaussianBlur(L, (0, 0), 1.2)

    gg, gs = grad(g), grad(s)
    ng, ns = noise(g), noise(s)
    # độ "gắt" của biên vùng sửa: gradient của bản đồ chênh lệch trên viền / mức chênh lệch bên trong
    dgrad = cv2.magnitude(cv2.Sobel(diff, cv2.CV_32F, 1, 0), cv2.Sobel(diff, cv2.CV_32F, 0, 1))
    return {
        "box_fill": area / float(w * h),  # ~1.0 = vùng sửa là hình chữ nhật (dấu hiệu dán cả khung)
        "seam_grad_ratio": masked_stat(gg, ring, np.mean) / (masked_stat(gs, ring, np.mean) + 1e-6),
        "edge_hardness": masked_stat(dgrad, ring, np.mean) / (masked_stat(diff, inner_ring, np.mean) + 1e-6),
        "dE_in_out_gen": float(np.linalg.norm(np.nanmean(g[inner_ring > 0], 0) - np.nanmean(g[outer_ring > 0], 0)))
        if inner_ring.any() and outer_ring.any() else float("nan"),
        "dE_in_out_src": float(np.linalg.norm(np.nanmean(s[inner_ring > 0], 0) - np.nanmean(s[outer_ring > 0], 0)))
        if inner_ring.any() and outer_ring.any() else float("nan"),
        # cùng một vùng da bị vẽ lại (bỏ môi, bỏ dải biên): hạt của bản dựng / hạt của gốc
        "grain_match": masked_stat(ng, skin_core, np.std) / (masked_stat(ns, skin_core, np.std) + 1e-6),
    }


# ---------- tổng hợp số đo ----------
def series(rows, key):
    return np.array([r.get(key, np.nan) if r.get("ok") else np.nan for r in rows], float)


def nanmed(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    return float(np.median(x)) if x.size else float("nan")


def summarize(a: dict, words: list | None = None, closed_thr: float = 0.035) -> dict:
    rows, fps = a["rows"], a["fps"]
    n = len(rows)
    ok = np.array([r["ok"] for r in rows])
    ap, width, jaw = series(rows, "ap"), series(rows, "width"), series(rows, "jaw")
    env = frame_envelope(a["audio"], 16000, fps, n)
    speech = speech_mask(env) & ok
    silence = (~speech_mask(env)) & ok
    m = {"frames": n, "fps": fps, "face_found": float(ok.mean()) if n else 0.0,
         "duration_s": n / fps if fps else 0}

    # 1. Khẩu hình & thời điểm
    lags = range(-10, 11)
    best, best_c = 0, -1.0
    e = np.where(np.isfinite(env), env, np.nan)
    valid = np.isfinite(ap) & np.isfinite(e)
    if valid.sum() > 50:
        za = (ap - np.nanmean(ap[valid])) / (np.nanstd(ap[valid]) + 1e-6)
        ze = (e - np.nanmean(e[valid])) / (np.nanstd(e[valid]) + 1e-6)
        for L in lags:  # L>0: miệng chậm hơn tiếng L khung
            x = ze[: n - L] if L >= 0 else ze[-L:]
            y = za[L:] if L >= 0 else za[: n + L]
            vv = np.isfinite(x) & np.isfinite(y)
            if vv.sum() > 50:
                cc = float(np.corrcoef(x[vv], y[vv])[0, 1])
                if cc > best_c:
                    best, best_c = L, cc
    # tương quan quá thấp -> đỉnh tương quan chỉ là nhiễu, độ lệch nhảy lung tung ±400ms (đã gặp khi quét nhiều đoạn
    # của cùng video) -> không chấm độ lệch, chỉ chấm tương quan
    m["av_lag_ms"] = best * 1000 / fps if best_c >= 0.2 else None
    m["av_corr"] = best_c

    # nghỉ: miệng phải đứng yên/khép khi im lặng (bỏ 150ms đầu mỗi đoạn để miệng kịp khép)
    settle = int(0.15 * fps)
    sil_idx = []
    for i0, i1 in runs(silence):
        if (i1 - i0) / fps >= 0.3:
            sil_idx += list(range(i0 + settle, i1))
    dap = np.abs(np.diff(ap, prepend=np.nan))
    m["silence_s"] = len(sil_idx) / fps
    if sil_idx:
        m["silence_ap_median"] = nanmed(ap[sil_idx])
        m["silence_motion_ratio"] = nanmed(dap[sil_idx]) / (nanmed(dap[speech]) + 1e-6)
    # nhịp khép môi trong câu nói (không cần lời thoại)
    closes = 0
    sp_s = speech.sum() / fps
    for i0, i1 in runs(np.isfinite(ap) & (ap < closed_thr) & speech):
        closes += 1
    m["closures_per_s"] = closes / sp_s if sp_s > 0 else float("nan")

    ev_res = []
    if words:
        t = (np.arange(n) + 0.5) / fps
        neutral_w = nanmed(width[speech])
        for ev in events_from_words(words):
            idx = np.where((t >= ev["t0"]) & (t <= ev["t1"]) & np.isfinite(ap))[0]
            if not len(idx):
                continue
            k = idx[np.argmin(ap[idx])]
            res = {**ev, "frame": int(k), "min_ap": float(ap[k])}
            if ev["type"] == "bilabial":
                res["pass"] = bool(ap[k] <= closed_thr)
            elif ev["type"] == "labiodental":
                res["pass"] = bool(ap[k] <= 0.12)
            else:
                res["width_rel"] = float(np.nanmean(width[idx]) / (neutral_w + 1e-6))
                res["pass"] = bool(res["width_rel"] < 0.97) if ev["type"] == "rounded" else bool(res["width_rel"] > 1.0)
            ev_res.append(res)
    for typ in ("bilabial", "labiodental", "rounded", "spread"):
        xs = [r for r in ev_res if r["type"] == typ]
        if xs:
            m[f"{typ}_pass"] = sum(r["pass"] for r in xs) / len(xs)
            m[f"{typ}_n"] = len(xs)
    rw = [r["width_rel"] for r in ev_res if r["type"] == "rounded"]
    sw = [r["width_rel"] for r in ev_res if r["type"] == "spread"]
    if rw and sw:
        m["round_vs_spread"] = float(np.mean(rw) / np.mean(sw))

    apg = series(rows, "ap_gt")
    vg = np.isfinite(apg) & np.isfinite(ap)
    if vg.sum() > 25:
        m["gt_ap_corr"] = float(np.corrcoef(ap[vg], apg[vg])[0, 1])
        m["gt_ap_mae"] = float(np.mean(np.abs(ap[vg] - apg[vg])))
        m["gt_mouth_l1"] = nanmed(series(rows, "mouth_l1"))

    # 2. Chi tiết trong miệng
    m["mouth_eye_sharp"] = nanmed(series(rows, "sharp_mouth") / series(rows, "sharp_eyes"))
    m["lip_hf"] = nanmed(series(rows, "lip_hf"))
    m["teeth_hf"] = nanmed(series(rows, "teeth_hf"))
    tp = series(rows, "teeth_px")
    tpo = tp[(tp > 0) & np.isfinite(tp)]
    m["teeth_area_cv"] = float(np.std(tpo) / (np.mean(tpo) + 1e-6)) if tpo.size > 10 else float("nan")

    # 3. Ổn định theo thời gian
    mot = np.array([r["motion"] if r.get("ok") else [[np.nan, np.nan]] * len(MOTION_SET) for r in rows], float) / 100
    acc = np.linalg.norm(mot[2:] - 2 * mot[1:-1] + mot[:-2], axis=-1).mean(-1) if n > 2 else np.array([])
    m["jitter_p50"] = nanmed(acc) * 100
    m["jitter_p95"] = float(np.nanpercentile(acc, 95)) * 100 if np.isfinite(acc).any() else float("nan")
    fl, fu = series(rows, "flick_low"), series(rows, "flick_up")
    m["flicker_ratio"] = nanmed(fl) / (nanmed(fu) + 1e-6)
    rel = np.abs(np.diff(width)) / (width[:-1] + 1e-6)
    m["size_jumps_per_min"] = float(np.nansum(rel > 0.12) / (n / fps / 60)) if n > 1 else float("nan")

    # 4. Hòa trộn & ánh sáng
    nl, nu = series(rows, "noise_low"), series(rows, "noise_up")
    m["grain_low_up"] = nanmed(nl / nu)
    lab_low = np.array([r["lab_low"] if r.get("ok") else [np.nan] * 3 for r in rows], float)
    lab_up = np.array([r["lab_up"] if r.get("ok") else [np.nan] * 3 for r in rows], float)
    m["dE_low_up"] = nanmed(np.linalg.norm(lab_low - lab_up, axis=1))
    if a["seam"]:
        S = [s for s in a["seam"] if s]
        for k in ("box_fill", "seam_grad_ratio", "edge_hardness", "grain_match"):
            m[k] = nanmed([s[k] for s in S])
        m["dE_shift"] = nanmed([s["dE_in_out_gen"] - s["dE_in_out_src"] for s in S])

    # 5. Cơ mặt đi kèm
    vv = speech & np.isfinite(ap) & np.isfinite(jaw)
    if vv.sum() > 25:
        m["jaw_ap_corr"] = float(np.corrcoef(jaw[vv], ap[vv])[0, 1])
        m["jaw_range"] = float(np.nanpercentile(jaw[vv], 95) - np.nanpercentile(jaw[vv], 5))
        cl = np.array([r["corner_l"] if r.get("ok") else [np.nan, np.nan] for r in rows], float)
        cr = np.array([r["corner_r"] if r.get("ok") else [np.nan, np.nan] for r in rows], float)
        ck = np.array([r["cheek"] if r.get("ok") else [np.nan, np.nan] for r in rows], float)
        m["corner_motion"] = float(np.nanstd(np.concatenate([cl[vv], cr[vv]]), axis=0).mean()) / 100
        m["cheek_motion"] = float(np.nanstd(ck[vv], axis=0).mean()) / 100
    earr = series(rows, "ear")
    blinks = 0
    if np.isfinite(earr).sum() > 25:
        thr = nanmed(earr) * 0.6
        blinks = sum(1 for _ in runs(np.isfinite(earr) & (earr < thr)))
    m["blinks_per_min"] = blinks / (n / fps / 60) if n else 0
    head = np.array([r["head"] if r.get("ok") else [np.nan] * 4 for r in rows], float)
    m["head_motion"] = float(np.nanstd(head[:, 2:], axis=0).mean()) if np.isfinite(head).any() else float("nan")
    return {"metrics": m, "events": ev_res}


# ---------- chấm đạt/chưa đạt ----------
# (khóa, nhóm, mô tả, kiểu, ngưỡng tuyệt đối khi không có video thật, ngưỡng tỉ lệ so với video thật)
CHECKS = [
    ("bilabial_pass", 1, "Âm b/p/m: hai môi khép kín đúng lúc", "min", 0.85, None),
    ("labiodental_pass", 1, "Âm ph/v: môi dưới chạm răng trên (gần khép)", "min", 0.7, None),
    ("round_vs_spread", 1, "o/ô/u chu môi hẹp hơn i/ê/e", "max", 0.97, None),
    ("gt_ap_corr", 1, "Độ mở miệng khớp video thật cùng câu nói", "min", 0.6, None),
    ("av_lag_ms", 1, "Độ lệch tiếng - hình (ms)", "abs", 80, None),
    ("av_corr", 1, "Miệng mở theo nhịp âm lượng (tương quan)", "min", 0.25, 0.6),
    ("silence_motion_ratio", 1, "Lúc im lặng miệng không mấp máy thừa", "max", 0.35, 1.6),
    ("silence_ap_median", 1, "Lúc im lặng miệng khép/nghỉ", "max", 0.10, None),
    ("closures_per_s", 1, "Số lần khép môi khi nói (lần/giây)", "min", 0.4, 0.6),
    ("mouth_eye_sharp", 2, "Độ nét vùng miệng so với vùng mắt", "min", 0.15, 0.7),
    ("teeth_hf", 2, "Chi tiết răng (không bệt trắng)", "min", 3.0, 0.7),
    ("teeth_area_cv", 2, "Răng ổn định, không biến dạng liên tục", "max", 0.9, 1.5),
    ("lip_hf", 2, "Vân môi (không bóng nhựa)", "min", 2.0, 0.7),
    ("jitter_p95", 3, "Rung/giật điểm môi-cằm (p95)", "max", 1.2, 1.5),
    ("flicker_ratio", 3, "Nhấp nháy vùng miệng so với vùng mắt", "max", 3.0, 1.5),
    ("size_jumps_per_min", 3, "Số lần miệng đổi cỡ đột ngột / phút", "max", 6.0, 2.0),
    ("seam_grad_ratio", 4, "Không lộ viền ghép (độ gắt viền so với gốc)", "max", 1.35, None),
    ("box_fill", 4, "Vùng sửa không phải khung vuông", "max", 0.92, None),
    ("dE_shift", 4, "Lệch màu/ánh sáng trong-ngoài vùng ghép (ΔE)", "abs", 3.0, None),
    ("grain_match", 4, "Nhiễu hạt vùng ghép giống hạt gốc (tỉ lệ)", "range", (0.8, 1.25), None),
    ("grain_low_up", 4, "Nhiễu hạt da dưới/trên so với người thật", "range", None, (0.75, 1.33)),
    ("jaw_ap_corr", 5, "Hàm hạ xuống khi mở miệng to", "min", 0.4, 0.7),
    ("jaw_range", 5, "Biên độ cử động hàm", "min", 0.04, 0.6),
    ("corner_motion", 5, "Khóe miệng nhích theo lời", "min", 0.02, 0.6),
    ("cheek_motion", 5, "Má chuyển động theo lời", "min", 0.008, 0.5),
    ("blinks_per_min", 5, "Chớp mắt tự nhiên (lần/phút)", "min", 4, None),
]
GROUPS = {1: "1. Khớp âm – khẩu hình", 2: "2. Độ nét trong khoang miệng", 3: "3. Ổn định giữa các khung hình",
          4: "4. Hòa trộn ánh sáng & vùng biên", 5: "5. Cơ mặt chuyển động đồng bộ"}


def judge(m: dict, ref: dict | None) -> list[dict]:
    out = []
    for key, grp, label, kind, absthr, relthr in CHECKS:
        v = m.get(key)
        if v is None or (isinstance(v, float) and not math.isfinite(v)):
            out.append({"key": key, "group": grp, "label": label, "value": None, "pass": None, "rule": "không đo được"})
            continue
        rv = ref.get(key) if ref else None
        use_rel = relthr is not None and rv is not None and isinstance(rv, (int, float)) and math.isfinite(rv) and rv != 0
        if absthr is None and not use_rel:
            out.append({"key": key, "group": grp, "label": label, "value": v, "pass": None,
                        "rule": "chỉ chấm khi có video thật (--ref)"})
            continue
        if kind == "range":
            lo, hi = (relthr if use_rel else absthr)
            if use_rel:
                ratio = v / rv
                ok, rule = lo <= ratio <= hi, f"tỉ lệ so với video thật {ratio:.2f} trong [{lo}, {hi}]"
            else:
                ok, rule = lo <= v <= hi, f"trong [{lo}, {hi}]"
        elif use_rel:
            ratio = v / rv
            if kind == "min":
                ok, rule = ratio >= relthr, f"≥ {relthr}× video thật ({rv:.3g})"
            else:
                ok, rule = ratio <= relthr, f"≤ {relthr}× video thật ({rv:.3g})"
        else:
            if kind == "min":
                ok, rule = v >= absthr, f"≥ {absthr}"
            elif kind == "max":
                ok, rule = v <= absthr, f"≤ {absthr}"
            else:
                ok, rule = abs(v) <= absthr, f"|x| ≤ {absthr}"
        out.append({"key": key, "group": grp, "label": label, "value": v, "ref": rv, "pass": bool(ok), "rule": rule})
    return out


def contact_sheet(crops: dict, events: list, path: Path) -> None:
    items = [e for e in events if e["type"] == "bilabial" and e["frame"] in crops][:40]
    if not items:
        return
    tiles = []
    for e in items:
        im = cv2.resize(crops[e["frame"]], (160, 110))
        color = (60, 200, 60) if e["pass"] else (40, 40, 230)
        cv2.rectangle(im, (0, 0), (159, 109), color, 3)
        cv2.putText(im, f"{e['where'][:1]} {e['min_ap']:.3f}", (5, 104), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1)
        tiles.append(im)
    cols = 8
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    grid = np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)])
    cv2.imwrite(str(path), grid)


def write_html(path: Path, video: str, checks: list, summary: dict, ref_used: bool) -> None:
    passed = sum(1 for c in checks if c["pass"])
    measured = sum(1 for c in checks if c["pass"] is not None)
    rows = []
    for g, title in GROUPS.items():
        rows.append(f"<tr class=g><td colspan=4>{html.escape(title)}</td></tr>")
        for c in [c for c in checks if c["group"] == g]:
            st = "—" if c["pass"] is None else ("ĐẠT" if c["pass"] else "CHƯA ĐẠT")
            cls = "na" if c["pass"] is None else ("ok" if c["pass"] else "bad")
            val = "—" if c["value"] is None else f"{c['value']:.3f}"
            rows.append(f"<tr><td>{html.escape(c['label'])}</td><td class=num>{val}</td>"
                        f"<td>{html.escape(c['rule'])}</td><td class={cls}>{st}</td></tr>")
    fails = [e for e in summary["events"] if e["type"] == "bilabial" and not e["pass"]][:30]
    fail_txt = "".join(f"<li>{html.escape(e['word'])} ({e['where']} chữ, khung {e['frame']}, độ hở {e['min_ap']:.3f})</li>"
                       for e in fails)
    doc = f"""<!doctype html><meta charset=utf-8><title>Chấm điểm avatar</title>
<style>body{{font:14px system-ui;margin:24px;background:#fff;color:#222}}table{{border-collapse:collapse;width:100%;max-width:980px}}
td{{border-bottom:1px solid #ddd;padding:6px 8px}}tr.g td{{background:#f2f2f2;font-weight:700;padding-top:14px}}
.num{{text-align:right;font-variant-numeric:tabular-nums}}.ok{{color:#147a2e;font-weight:700}}.bad{{color:#b3261e;font-weight:700}}.na{{color:#888}}</style>
<h1>Chấm điểm avatar: {passed}/{measured} tiêu chí đạt</h1>
<p>Video: {html.escape(video)}<br>So với video thật: {"có" if ref_used else "không (dùng ngưỡng tuyệt đối)"}</p>
<table>{"".join(rows)}</table>
<h2>Âm b/p/m chưa khép môi</h2><ul>{fail_txt or "<li>Không có (hoặc không có lời thoại để kiểm tra)</li>"}</ul>"""
    path.write_text(doc, encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--ref", help="video thật cùng người để làm mốc")
    ap.add_argument("--source", help="video gốc mà mô hình dán miệng lên")
    ap.add_argument("--source-map", default="pingpong", choices=["same", "loop", "pingpong"])
    ap.add_argument("--words", help="words.json")
    ap.add_argument("--audio", help="lấy tiếng từ file này thay vì từ video")
    ap.add_argument("--gt", action="store_true", help="--source là bản quay thật của cùng câu nói: so khung-với-khung")
    ap.add_argument("--ref-audio", help="tiếng cho video thật (nếu video thật không có tiếng)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--closed-thr", type=float, default=0.035, help="độ hở môi coi là khép (theo khoảng cách mắt)")
    ap.add_argument("--max-frames", type=int, default=None)
    args = ap.parse_args(argv)

    words = json.loads(Path(args.words).read_text(encoding="utf-8")) if args.words else None
    keep = [((e["t0"] + e["t1"]) / 2) for e in events_from_words(words)] if words else []
    out = Path(args.out) if args.out else Path(args.video).with_suffix("")
    ext = lambda e: out.parent / (out.name + e)  # noqa: E731  (tên có dấu chấm như t0.15 vẫn giữ nguyên)

    print("Đang đo video...", flush=True)
    a = analyze(args.video, args.source, args.source_map, keep_times=keep, max_frames=args.max_frames, audio_path=args.audio,
                gt=args.gt)
    summary = summarize(a, words, args.closed_thr)
    ref_m = None
    if args.ref:
        print("Đang đo video thật để làm mốc...", flush=True)
        ref_m = summarize(analyze(args.ref, max_frames=args.max_frames, audio_path=args.ref_audio), None,
                          args.closed_thr)["metrics"]
    checks = judge(summary["metrics"], ref_m)
    contact_sheet(a["crops"], summary["events"], out.parent / (out.name + "_bilabial.png"))
    result = {"video": args.video, "metrics": summary["metrics"], "ref_metrics": ref_m, "checks": checks,
              "events": summary["events"]}
    ext(".json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    write_html(ext(".html"), args.video, checks, summary, ref_m is not None)
    passed = sum(1 for c in checks if c["pass"])
    measured = sum(1 for c in checks if c["pass"] is not None)
    for c in checks:
        st = "  —  " if c["pass"] is None else ("ĐẠT " if c["pass"] else "CHƯA")
        v = "—" if c["value"] is None else f"{c['value']:.3f}"
        print(f"[{st}] {GROUPS[c['group']][:2]} {c['label']}: {v} ({c['rule']})")
    print(f"==> {passed}/{measured} tiêu chí đạt. Báo cáo: {ext('.html')}")
    return result


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
