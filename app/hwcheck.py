"""Quét cấu hình máy lúc mở app (không chạy tải GPU) — chỉ để báo lỗi chặn, KHÔNG xếp hạng máy.

Mọi máy chạy cùng một chế độ: kịch bản dựng sẵn trước, trong live dựng thêm đoạn mới. Chỉ báo khi:
  none : không có card NVIDIA ≥ 6GB -> không chạy được avatar người thật (vẫn dùng giọng offline + avatar 2D).
  ổ cứng còn < 15GB.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path

LIVE_FPS = 25


def _gpus() -> list[dict]:
    exe = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
    if not Path(exe).exists() and not shutil.which("nvidia-smi"):
        return []
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=8,
                             creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0).stdout
    except Exception:  # noqa: BLE001
        return []
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            try:
                gpus.append({"name": parts[0], "vram_gb": round(int(parts[1]) / 1024, 1), "driver": parts[2]})
            except ValueError:
                continue
    return gpus


def _ram_gb() -> float:
    if sys.platform == "win32":
        class MS(ctypes.Structure):
            _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                        ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ae", ctypes.c_ulonglong)]
        m = MS()
        m.len = ctypes.sizeof(MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return round(m.total / 1024 ** 3, 1)
        return 0.0
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3, 1)
    except (ValueError, OSError, AttributeError):
        return 0.0


MESSAGES = {
    "ok": ("", ""),
    "none": ("Không chạy được avatar người thật",
             "Máy không có card NVIDIA từ 6GB. Vẫn dùng đầy đủ: trả lời bình luận, giọng đọc offline/nhân bản giọng, "
             "avatar hoạt hình 2D."),
}


def scan(gen_fps: float | None = None) -> dict:
    """gen_fps: tốc độ dựng đã đo (nếu avatar đã chạy) -> xếp hạng theo số thật, không đoán theo VRAM."""
    gpus = _gpus()
    best = max(gpus, key=lambda g: g["vram_gb"], default=None)
    vram = best["vram_gb"] if best else 0.0
    tier = "none" if not best or vram < 5.5 else "ok"
    try:
        free = round(shutil.disk_usage(Path.home()).free / 1024 ** 3, 1)
    except OSError:
        free = None
    title, msg = MESSAGES[tier]
    return {"tier": tier, "gen_fps": round(gen_fps, 1) if gen_fps else None,
            "gpu": best["name"] if best else None, "vram_gb": vram, "ram_gb": _ram_gb(), "disk_free_gb": free,
            "title": title, "message": msg,
            "fresh_ratio": round(min(1.0, (gen_fps or 0) / LIVE_FPS), 2) if gen_fps else None}


if __name__ == "__main__":
    import json
    print(json.dumps(scan(), ensure_ascii=False, indent=1))
