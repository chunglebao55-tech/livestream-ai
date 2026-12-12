"""Chọn đoạn giọng mẫu tốt nhất (6–8 giây) từ file âm thanh hoặc video khách đưa lên.

Dùng chung cho 2 cách: khách tải file giọng mẫu, và lấy giọng thẳng từ video avatar.
Tiêu chí: nhiều tiếng nói liên tục, không ngắt dài, không vỡ tiếng, bắt đầu/kết thúc ở chỗ lặng (không cắt giữa chữ).

  python -m vlab.refpick --src video.mp4 --out ref.wav
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 48000
HOP = SR // 50  # 20 ms


def find_ffmpeg() -> str:
    """ffmpeg bản LGPL (BtbN, cài qua winget bởi setup_voice.bat) trước; ffmpeg người dùng tự cài chỉ là dự phòng."""
    import os
    winget = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Microsoft" / "WinGet" / "Packages"
    cands = [os.environ.get("LIVEMATE_FFMPEG") or ""]
    cands += [str(p) for p in sorted(winget.glob("BtbN.FFmpeg.LGPL*/*/bin/ffmpeg.exe"), reverse=True)]
    cands += [shutil.which("ffmpeg") or ""]
    cands += [str(p) for p in winget.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe")]
    for c in cands:
        if c and Path(c).exists():
            return c
    raise RuntimeError("Không tìm thấy ffmpeg (chạy lại voice_lab\\setup_voice.bat).")


def load_audio(src: str) -> np.ndarray:
    """Đọc mọi định dạng (mp3/wav/m4a/mp4/mov...) -> mono float32 48 kHz."""
    p = subprocess.run([find_ffmpeg(), "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                       capture_output=True)
    a = np.frombuffer(p.stdout, dtype=np.float32).copy()
    if not len(a):
        raise RuntimeError("File không có tiếng (hoặc không đọc được).")
    return a


def save_wav(path: Path, a: np.ndarray, sr: int = SR) -> None:
    pcm = (np.clip(a, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def analyze(a: np.ndarray) -> dict:
    n = len(a) // HOP
    fr = a[: n * HOP].reshape(n, HOP)
    db = 20 * np.log10(np.sqrt(np.mean(fr ** 2, axis=1)) + 1e-9)
    clip = np.mean(np.abs(fr) > 0.98, axis=1)
    noise = float(np.percentile(db, 10))
    speech = db > max(noise + 15, db.max() - 35)
    snr = float(np.median(db[speech]) - noise) if speech.any() else 0.0
    return {"db": db, "clip": clip, "speech": speech, "noise_db": noise, "snr_db": snr,
            "speech_s": float(speech.sum() / 50), "dur_s": float(len(a) / SR)}


def windows(an: dict, lengths=(8.0, 7.0, 6.0)):
    """Mọi cửa sổ hợp lệ, xếp theo điểm giảm dần: (điểm, bắt đầu giây, dài giây, tỉ lệ nói, khoảng lặng dài nhất)."""
    sp, clip = an["speech"], an["clip"]
    out = []
    for L in lengths:
        n = int(L * 50)
        for s in range(0, len(sp) - n + 1, 5):
            w = sp[s:s + n]
            if w[:3].any() or w[-3:].any():  # cắt giữa chữ
                continue
            frac = float(w.mean())
            gaps = "".join("1" if x else "0" for x in w).split("1")
            gap = max((len(g) for g in gaps), default=0) / 50
            score = frac - 0.5 * max(0.0, gap - 0.6) - 5 * float(clip[s:s + n].mean()) + 0.02 * L
            out.append((score, s / 50, L, frac, gap))
    out.sort(reverse=True)
    return out


def pick(src: str, out_wav: Path) -> dict:
    """Chọn đoạn mẫu -> out_wav. Trả về báo cáo + danh sách vấn đề (tiếng Việt) để hiện cho khách."""
    a = load_audio(src)
    an = analyze(a)
    problems, notes = [], []
    if an["speech_s"] < 4:
        raise RuntimeError(f"Chỉ có {an['speech_s']:.1f} giây tiếng nói — cần ít nhất 5 giây nói rõ.")
    ws = windows(an)
    if not ws:  # file quá ngắn / nói liền không có chỗ ngắt: lấy nguyên đoạn có tiếng (tối đa 8 giây)
        idx = np.flatnonzero(an["speech"])
        s0 = max(0, idx[0] - 5) / 50
        ws = [(0.0, s0, min(8.0, an["dur_s"] - s0), float(an["speech"].mean()), 0.0)]
        notes.append("Không tìm được chỗ ngắt câu gọn — đã lấy đoạn đầu có tiếng.")
    _, s, L, frac, gap = ws[0]
    seg = a[int(s * SR):int((s + L) * SR)]
    peak = float(np.max(np.abs(seg))) or 1.0
    seg = seg * min(4.0, 0.89 / peak)  # chuẩn hóa đỉnh -1 dB
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    save_wav(out_wav, seg)
    if an["snr_db"] < 20:
        problems.append(f"Tiếng ồn/nhạc nền khá lớn (giọng chỉ cao hơn nền {an['snr_db']:.0f} dB) — "
                        "giọng nhân bản có thể lẫn tạp âm. Nên dùng file thu ở phòng yên tĩnh, không nhạc.")
    if frac < 0.6:
        problems.append("Đoạn mẫu ngắt quãng nhiều — nên dùng file nói liền mạch hơn.")
    if float(an["clip"].mean()) > 0.002:
        problems.append("Tiếng bị rè/vỡ (thu quá to) — nên thu nhỏ âm lượng micro lại.")
    # vài đoạn khác (không chồng lên đoạn mẫu) để kiểm tra cả file có cùng một người nói không
    others = []
    for w in ws[1:]:
        if len(others) >= 4:
            break
        if all(abs(w[1] - o) >= 6 for o in [s] + others):
            others.append(w[1])
    return {"start_s": round(s, 2), "len_s": round(L, 2), "speech_frac": round(frac, 2), "longest_gap_s": round(gap, 2),
            "snr_db": round(an["snr_db"], 1), "speech_total_s": round(an["speech_s"], 1), "dur_s": round(an["dur_s"], 1),
            "others": [(round(o, 2), 6.0) for o in others], "problems": problems, "notes": notes}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    print(json.dumps(pick(args.src, Path(args.out)), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
