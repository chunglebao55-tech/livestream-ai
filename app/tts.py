"""Đọc tiếng Việt: giọng Edge (online) hoặc VieNeu offline (giọng có sẵn + giọng nhân bản, xem app/voice_local.py)."""
from __future__ import annotations

import asyncio
import edge_tts

VOICES = [
    {"id": "vi-VN-HoaiMyNeural", "label": "Hoài My (nữ)"},
    {"id": "vi-VN-NamMinhNeural", "label": "Nam Minh (nam)"},
]
FOREIGN_VOICES = [
    {"id": "en-US-AvaMultilingualNeural", "label": "Ava (nữ, đa ngôn ngữ)"},
    {"id": "en-US-EmmaMultilingualNeural", "label": "Emma (nữ, đa ngôn ngữ)"},
    {"id": "en-US-AndrewMultilingualNeural", "label": "Andrew (nam, đa ngôn ngữ)"},
    {"id": "en-US-BrianMultilingualNeural", "label": "Brian (nam, đa ngôn ngữ)"},
]
_VI_CHARS = set("ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ")


def is_vietnamese(text: str) -> bool:
    """Vietnamese-specific letters present, or no letters at all (numbers, names)."""
    low = text.lower()
    letters = [c for c in low if c.isalpha()]
    if not letters:
        return True
    return sum(c in _VI_CHARS for c in letters) / len(letters) > 0.02


_local = None  # VoiceLocal (engine gán lúc khởi động)


def set_local(v) -> None:
    global _local
    _local = v


async def synthesize(text: str, voice: str, rate: int = 0, volume: int = 100, retries: int = 3) -> bytes:
    """Đọc câu -> bytes âm thanh (mp3 với Edge, wav với VieNeu).

    Giọng "vieneu:..." đọc offline qua dịch vụ giọng; lỗi thì đọc tạm bằng giọng Edge để live không bị câm.
    Edge đôi khi đóng kết nối tạm thời (gọi dồn nhiều câu) -> thử lại có giãn cách.
    """
    if voice and voice.startswith("vieneu:"):
        if _local is not None:
            try:
                return await asyncio.to_thread(_local.tts, text, voice[7:], volume)
            except Exception as exc:  # noqa: BLE001
                _local.log(f"Giọng offline lỗi ({exc}) — đọc tạm bằng giọng Edge.", "error")
        voice = VOICES[0]["id"]
    rate = max(-50, min(50, int(rate)))
    vol = max(-100, min(100, int(volume) - 100))
    for attempt in range(retries):
        try:
            communicate = edge_tts.Communicate(
                text,
                voice or VOICES[0]["id"],
                rate=f"{rate:+d}%",
                volume=f"{vol:+d}%",
            )
            audio = bytearray()
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio.extend(chunk["data"])
            return bytes(audio)
        except Exception:  # noqa: BLE001 - lỗi mạng/dịch vụ tạm thời
            if attempt == retries - 1:
                raise
            await asyncio.sleep(0.8 * (attempt + 1) ** 2)
    return b""
