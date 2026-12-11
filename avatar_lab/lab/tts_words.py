"""Đọc một câu bằng giọng AI (edge-tts) và lưu kèm mốc thời gian từng chữ để chấm khẩu hình.

  python -m lab.tts_words --text "Bạn ơi mua ba bộ áo mới nhé" --out test   -> test.wav + test.words.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import time
from pathlib import Path

import edge_tts

from .evaluate import find_ffmpeg

# Câu thử có nhiều âm b/p/m (đầu + cuối chữ), o/ô/u, i/ê/e, ph/v và chỗ ngắt nghỉ
TEST_TEXT_VI = ("Bạn ơi, mẫu áo mới về đẹp lắm. Mua ba bộ, shop bớt thêm mười phần trăm. "
                "Màu xanh biển, vải mềm, mặc vào mát mẻ. Vô xem liền nha, phí ship miễn phí luôn!")


async def synth(text: str, voice: str, out: Path) -> list[dict]:
    try:
        com = edge_tts.Communicate(text, voice, boundary="WordBoundary")
    except TypeError:  # bản edge-tts cũ mặc định đã là WordBoundary
        com = edge_tts.Communicate(text, voice)
    mp3 = bytearray()
    words = []
    async for ch in com.stream():
        if ch["type"] == "audio":
            mp3 += ch["data"]
        elif ch["type"] == "WordBoundary":
            s = ch["offset"] / 1e7
            words.append({"word": ch["text"], "start": round(s, 3), "end": round(s + ch["duration"] / 1e7, 3)})
    tmp = out.with_suffix(".mp3")
    tmp.write_bytes(bytes(mp3))
    subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-i", str(tmp), "-ac", "1", "-ar", "16000", str(out.with_suffix(".wav"))],
                   check=True)
    tmp.unlink()
    return words


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default=TEST_TEXT_VI)
    ap.add_argument("--voice", default="vi-VN-HoaiMyNeural")
    ap.add_argument("--out", required=True, help="đường dẫn không đuôi")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(5):  # dịch vụ đọc thỉnh thoảng đóng kết nối giữa chừng -> thử lại
        try:
            words = asyncio.run(synth(args.text, args.voice, out))
            break
        except Exception as e:  # noqa: BLE001
            if attempt == 4:
                raise SystemExit(f"Không đọc được câu thử: {e}")
            time.sleep(1.5 * (attempt + 1))
    (out.parent / (out.name + ".words.json")).write_text(json.dumps(words, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{out.with_suffix('.wav')}  ({len(words)} chữ)")


if __name__ == "__main__":
    main()
