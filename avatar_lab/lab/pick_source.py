"""Tự chọn đoạn ĐẸP NHẤT (mặc định 30 giây) trong video dài khách đưa lên để làm khuôn mặt avatar.

Avatar chỉ vẽ lại vùng miệng; mắt, đầu, tóc, tay lấy nguyên từ video gốc -> chọn đúng đoạn quyết định độ tự nhiên.
Mỗi khung (lấy mẫu 1/3) được chấm: thấy mặt, nhìn thẳng (không nghiêng), mặt to, rõ nét, cử động vừa phải (không
quay đầu/vung tay mạnh). Chọn cửa sổ liên tục có điểm trung bình cao nhất và KHÔNG có khung mất mặt.

  python -m lab.pick_source --video dai.mp4 --out doan_dep.mp4 [--seconds 30]
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

from .evaluate import CHIN, EYE_L_OUT, EYE_R_OUT, NOSE_TIP, FaceTracker, find_ffmpeg


def analyze(video: str, step: int = 3, log=print) -> dict:
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    tr = FaceTracker()
    rows, idx = [], 0
    prev = None
    while True:
        ok = cap.grab()
        if not ok:
            break
        if idx % step == 0:
            ok, f = cap.retrieve()
            if not ok:
                break
            lm = tr(f)
            r = {"t": idx / fps, "found": lm is not None}
            if lm is not None:
                eye = float(np.linalg.norm(lm[EYE_L_OUT] - lm[EYE_R_OUT]))
                mid = (lm[EYE_L_OUT] + lm[EYE_R_OUT]) / 2
                x0, y0 = lm.min(0).astype(int)
                x1, y1 = lm.max(0).astype(int)
                roi = cv2.cvtColor(f[max(0, y0):y1, max(0, x0):x1], cv2.COLOR_BGR2GRAY)
                c = lm[[NOSE_TIP, CHIN, EYE_L_OUT, EYE_R_OUT]].mean(0)
                r.update(yaw=float(abs(lm[NOSE_TIP, 0] - mid[0]) / eye),
                         pitch=float(np.linalg.norm(lm[NOSE_TIP] - mid) / (np.linalg.norm(lm[CHIN] - lm[NOSE_TIP]) + 1e-6)),
                         width=float(lm[:, 0].max() - lm[:, 0].min()),
                         sharp=float(cv2.Laplacian(roi, cv2.CV_64F).var()) if roi.size else 0.0,
                         speed=float(np.linalg.norm(c - prev) / eye) if prev is not None else 0.0)
                prev = c
            else:
                prev = None
            rows.append(r)
            if len(rows) % 300 == 0:
                log(f"  đã quét {rows[-1]['t']:.0f} giây...")
        idx += 1
    cap.release()
    return {"fps": fps, "step": step, "frames": idx, "rows": rows}


def score(rows: list[dict]) -> np.ndarray:
    """Điểm 0..1 mỗi khung lấy mẫu (0 = không dùng được)."""
    found = [r for r in rows if r["found"]]
    if not found:
        return np.zeros(len(rows))
    w_med = np.median([r["width"] for r in found])
    s_med = np.median([r["sharp"] for r in found]) or 1.0
    p_med = np.median([r["pitch"] for r in found])
    out = np.zeros(len(rows))
    for i, r in enumerate(rows):
        if not r["found"]:
            continue
        v = 1.0
        v -= min(1.0, max(0.0, r["yaw"] - 0.06) / 0.2)  # nghiêng ngang
        v -= min(0.5, abs(r["pitch"] - p_med) / 0.4)  # ngẩng/cúi khác thường
        v -= 0.4 * min(1.0, max(0.0, 1 - r["width"] / w_med) / 0.3)  # mặt nhỏ hơn thường (lùi xa)
        v -= 0.3 * min(1.0, max(0.0, 1 - r["sharp"] / s_med) / 0.5)  # mờ (rung/nhòe)
        v -= min(0.6, max(0.0, r["speed"] - 0.04) / 0.1)  # quay đầu/cử động mạnh
        out[i] = max(0.0, v)
    return out


def pick(video: str, out: str, seconds: float = 30.0, log=print) -> dict:
    an = analyze(video, log=log)
    rows, fps, step = an["rows"], an["fps"], an["step"]
    dur = an["frames"] / fps
    sc = score(rows)
    n = len(rows)
    win = max(1, int(round(seconds * fps / step)))
    if n <= win:  # video ngắn hơn đoạn cần chọn: dùng cả video
        a, b = 0, n
    else:
        bad = np.convolve((sc <= 0).astype(float), np.ones(win), mode="valid")  # khung mất mặt trong cửa sổ
        mean = np.convolve(sc, np.ones(win), mode="valid") / win
        cand = np.where(bad == 0, mean, mean - 10)  # ưu tiên tuyệt đối cửa sổ không mất mặt
        a = int(np.argmax(cand))
        b = a + win
    t0, t1 = rows[a]["t"], min(dur, rows[b - 1]["t"] + step / fps)
    seg = sc[a:b]
    rep = {"start": round(t0, 2), "end": round(t1, 2), "duration": round(dur, 1),
           "score": round(float(seg.mean()), 3), "score_all": round(float(sc.mean()), 3),
           "missing_face": int((seg <= 0).sum())}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    tmp = str(Path(out).with_suffix(".part.mp4"))
    subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-ss", f"{t0:.3f}", "-to", f"{t1:.3f}", "-i", video,
                    "-r", "25", "-c:v", "libx264", "-crf", "12", "-preset", "medium", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "160k", tmp], check=True)
    Path(tmp).replace(out)
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seconds", type=float, default=30.0)
    args = ap.parse_args(argv)
    print(json.dumps(pick(args.video, args.out, args.seconds), ensure_ascii=False))


if __name__ == "__main__":
    main()
