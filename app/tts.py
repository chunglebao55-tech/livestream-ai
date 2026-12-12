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
_settings = None  # Settings (engine gán lúc khởi động) — đọc bảng từ thay thế


def bind_settings(s) -> None:
    global _settings
    _settings = s


def _active_replacements() -> list[tuple[str, str]]:
    if _settings is None:
        return []
    reps = []
    for r in _settings.get("tts_replacements") or []:
        a, b = str(r.get("from") or "").strip(), str(r.get("to") or "").strip()
        if a and r.get("on", True):
            reps.append((a, b))
    return sorted(reps, key=lambda x: -len(x[0]))  # cụm dài trước ("điếu rút" trước "điếu")


def _pitches() -> tuple[int, int]:
    if _settings is None:
        return 0, 0
    return (max(-40, min(40, int(_settings.get("voice_pitch") or 0))),
            max(-40, min(40, int(_settings.get("voice2_pitch") or 0))))


def pitch_for(voice: str) -> int:
    """Cao độ đã thiết kế cho giọng này (giọng người phụ dùng voice2_pitch)."""
    if _settings is None:
        return 0
    p1, p2 = _pitches()
    if voice and voice == _settings.get("voice2") and voice != _settings.get("voice"):
        return p2
    return p1


def replacement_sig() -> str:
    """Đổi bảng từ thay thế / cao độ giọng -> đổi khóa câu đã dựng (đọc lại cho đúng)."""
    reps = _active_replacements()
    pit = _pitches()
    if not reps and not any(pit):
        return ""
    import hashlib
    return hashlib.sha1(repr((reps, pit) if any(pit) else reps).encode("utf-8")).hexdigest()[:8]


def apply_replacements(text: str) -> str:
    """Thay nguyên từ/cụm từ (không phân biệt hoa thường, không thay giữa chữ khác: 'hút' không đụng 'chút')."""
    import re
    for a, b in _active_replacements():
        text = re.sub(rf"(?<!\w){re.escape(a)}(?!\w)", lambda _m, b=b: b, text, flags=re.IGNORECASE)
    return text


def set_local(v) -> None:
    global _local
    _local = v


async def synthesize(text: str, voice: str, rate: int = 0, volume: int = 100, retries: int = 3,
                     pitch: int | None = None) -> bytes:
    """Đọc câu -> bytes âm thanh (mp3 với Edge, wav với VieNeu).

    Giọng "vieneu:..." đọc offline qua dịch vụ giọng; lỗi thì đọc tạm bằng giọng Edge để live không bị câm.
    Edge đôi khi đóng kết nối tạm thời (gọi dồn nhiều câu) -> thử lại có giãn cách.
    Trước khi đọc: thay từ theo bảng "Từ thay thế".
    """
    text = apply_replacements(text)
    if voice and voice.startswith("vieneu:"):
        if _local is not None:
            try:
                return await asyncio.to_thread(_local.tts, text, voice[7:], volume)
            except Exception as exc:  # noqa: BLE001
                _local.log(f"Giọng offline lỗi ({exc}) — đọc tạm bằng giọng Edge.", "error")
        voice = VOICES[0]["id"]
    rate = max(-50, min(50, int(rate)))
    vol = max(-100, min(100, int(volume) - 100))
    pitch = pitch_for(voice) if pitch is None else max(-40, min(40, int(pitch)))
    for attempt in range(retries):
        try:
            communicate = edge_tts.Communicate(
                text,
                voice or VOICES[0]["id"],
                rate=f"{rate:+d}%",
                volume=f"{vol:+d}%",
                pitch=f"{pitch:+d}Hz",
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
