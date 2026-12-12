"""Đọc tiếng Việt bằng giọng offline VieNeu (giọng có sẵn + giọng nhân bản, xem app/voice_local.py).

Không còn dùng giọng Edge online (dịch vụ không chính thức, không được dùng để bán hàng).
Giọng Edge đã lưu từ bản cũ tự đổi sang giọng offline gần nhất (offline_voice).
"""
from __future__ import annotations

import asyncio

from .voice_local import PREFIX, PRESETS

DEFAULT_VOICE = PREFIX + "Ngọc Huyền"
VOICES = [{"id": PREFIX + n, "label": f"{n} — {d}"} for n, d in PRESETS]
EDGE_MAP = {"vi-VN-HoaiMyNeural": PREFIX + "Ngọc Huyền", "vi-VN-NamMinhNeural": PREFIX + "Minh Quân"}


def offline_voice(voice: str | None, default: str = DEFAULT_VOICE) -> str:
    """Giọng dùng được: giữ giọng offline, đổi giọng Edge cũ sang giọng offline tương ứng."""
    v = str(voice or "").strip()
    if v.startswith(PREFIX):
        return v
    return EDGE_MAP.get(v, default)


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


async def synthesize(text: str, voice: str, rate: int = 0, volume: int = 100, retries: int = 2,
                     pitch: int | None = None) -> bytes:
    """Đọc câu -> bytes WAV 48 kHz bằng giọng offline. Trước khi đọc: thay từ theo bảng "Từ thay thế".

    Dịch vụ giọng lỗi tạm thời (vừa khởi động lại...) -> thử lại một lần; vẫn lỗi thì báo lỗi lên trên.
    """
    text = apply_replacements(text)
    voice = offline_voice(voice)
    if _local is None:
        raise RuntimeError("Giọng đọc offline chưa sẵn sàng.")
    rate = max(-50, min(50, int(rate or 0)))
    pitch = pitch_for(voice) if pitch is None else max(-40, min(40, int(pitch)))
    for attempt in range(retries):
        try:
            return await asyncio.to_thread(_local.tts, text, voice[len(PREFIX):], volume, rate, pitch)
        except Exception:  # noqa: BLE001
            if attempt == retries - 1:
                raise
            await asyncio.sleep(1.0)
    return b""
