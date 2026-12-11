"""Giọng đọc offline (VieNeu-TTS v3 Turbo, Apache-2.0): giọng có sẵn + nhân bản giọng từ file mẫu / video."""
import sys

for _s in (sys.stdout, sys.stderr):  # console Windows mặc định cp1252 -> in tiếng Việt bị lỗi
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
