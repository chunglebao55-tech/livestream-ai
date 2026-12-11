"""Avatar người thật: chuẩn bị dữ liệu, fine-tune MuseTalk, dựng video, chấm điểm."""
import sys

for _s in (sys.stdout, sys.stderr):  # console Windows mặc định cp1252 -> in tiếng Việt bị lỗi
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
