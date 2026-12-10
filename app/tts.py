"""Vietnamese text-to-speech using Microsoft Edge online voices."""
from __future__ import annotations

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


async def synthesize(text: str, voice: str, rate: int = 0, volume: int = 100) -> bytes:
    rate = max(-50, min(50, int(rate)))
    vol = max(-100, min(100, int(volume) - 100))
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
