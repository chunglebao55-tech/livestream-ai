"""Ước lượng mốc thời gian từng chữ của một câu tiếng Việt đã đọc sẵn (biết trước lời) — dùng cho tự chấm khẩu hình.

Tiếng Việt mỗi chữ là một âm tiết có một nguyên âm -> mỗi chữ là một "bướu" âm lượng. Cách làm:
  1. tách khoảng lặng (>= 0.12 s) thành các đoạn nói, ghép với các cụm chữ ngăn bởi dấu câu;
  2. trong mỗi đoạn chia đều theo số chữ rồi kéo từng ranh giới về chỗ âm lượng thấp nhất gần đó.

  python -m lab.words_align --audio cau.wav --text "Bạn ơi, ..." --out cau.words.json
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

import numpy as np

from .evaluate import find_ffmpeg

SR = 16000
HOP = 160  # 10 ms


def _load(path: str) -> np.ndarray:
    p = subprocess.run([find_ffmpeg(), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                       capture_output=True, check=True)
    return np.frombuffer(p.stdout, np.float32)


def _envelope(a: np.ndarray) -> np.ndarray:
    """Âm lượng dải 300–3000 Hz mỗi 10 ms (dải nguyên âm), làm mượt 30 ms."""
    n = len(a) // HOP
    fr = a[:n * HOP].reshape(n, HOP) * np.hanning(HOP)
    spec = np.abs(np.fft.rfft(fr, axis=1))
    f = np.fft.rfftfreq(HOP, 1 / SR)
    band = (f >= 300) & (f <= 3000)
    e = np.sqrt((spec[:, band] ** 2).mean(1) + 1e-12)
    return np.convolve(e, np.ones(3) / 3, mode="same")


def _phrases(text: str) -> list[list[str]]:
    out = []
    for part in re.split(r"[,.;:!?…]+", text):
        ws = [w for w in re.findall(r"[\w']+", part)]
        if ws:
            out.append(ws)
    return out


def _speech_runs(env: np.ndarray, min_gap: int = 12, min_run: int = 8) -> list[tuple[int, int]]:
    thr = max(np.percentile(env, 95) * 0.08, np.percentile(env, 10) * 2.5)
    on = env > thr
    runs, i, n = [], 0, len(on)
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            runs.append([i, j])
            i = j
        else:
            i += 1
    merged = []
    for r in runs:  # gộp chỗ ngắt ngắn hơn min_gap (giữa hai chữ trong cùng cụm)
        if merged and r[0] - merged[-1][1] < min_gap:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    return [(a, b) for a, b in merged if b - a >= min_run]


def _group_runs(runs: list[tuple[int, int]], k: int) -> list[tuple[int, int]]:
    """Gộp các đoạn nói thành đúng k đoạn (gộp qua khoảng lặng ngắn nhất trước) — khớp số cụm chữ."""
    runs = [list(r) for r in runs]
    while len(runs) > k:
        gaps = [runs[i + 1][0] - runs[i][1] for i in range(len(runs) - 1)]
        i = int(np.argmin(gaps))
        runs[i][1] = runs[i + 1][1]
        del runs[i + 1]
    return [tuple(r) for r in runs]


def align(audio: str, text: str) -> list[dict]:
    env = _envelope(_load(audio))
    phrases = _phrases(text)
    runs = _speech_runs(env)
    if not runs or not phrases:
        return []
    if len(runs) >= len(phrases):
        segs = list(zip(phrases, _group_runs(runs, len(phrases))))
    else:  # ít khoảng lặng hơn số cụm (đọc liền): gộp hết rồi chia theo số chữ
        allw = [w for p in phrases for w in p]
        segs = [(allw, (runs[0][0], runs[-1][1]))]
    words = []
    for ws, (a, b) in segs:
        n = len(ws)
        bounds = [a + (b - a) * i / n for i in range(n + 1)]
        for i in range(1, n):  # kéo ranh giới về chỗ âm lượng thấp nhất trong ±35% độ dài một chữ
            w = (b - a) / n * 0.35
            lo, hi = int(max(bounds[i - 1] + 3, bounds[i] - w)), int(min(b - 3, bounds[i] + w))
            if hi > lo:
                bounds[i] = lo + int(np.argmin(env[lo:hi + 1]))
        for i, wd in enumerate(ws):
            words.append({"word": wd, "start": round(bounds[i] * HOP / SR, 3), "end": round(bounds[i + 1] * HOP / SR, 3)})
    return words


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", required=True)
    ap.add_argument("--text", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    words = align(args.audio, args.text)
    Path(args.out).write_text(json.dumps(words, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{args.out}  ({len(words)} chữ)")


if __name__ == "__main__":
    main()
