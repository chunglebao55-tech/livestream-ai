"""Quét cấu hình máy lúc mở app (không chạy tải GPU) -> xếp hạng chế độ avatar để báo khách rõ ràng ngay từ đầu.

Hạng sơ bộ theo card (VRAM), sau đó chấm lại theo TỐC ĐỘ DỰNG ĐO THẬT khi avatar chạy (gen_fps) vì cùng VRAM
nhưng tốc độ rất khác nhau (RTX 3050 6GB đo được ~7 khung/giây; live cần 25 khung/giây):
  realtime : dựng ≥ 25 khung/giây -> trả lời bình luận bằng avatar gần như tức thì, kịch bản làm mới liên tục.
  hybrid   : 12–25 khung/giây     -> trả lời bình luận trễ vài giây (có câu đệm), kịch bản làm mới gần liên tục.
  render   : < 12 khung/giây hoặc card 6–8GB chưa đo -> chế độ Render kịch bản an toàn: dựng sẵn kịch bản trước,
             trong live dựng thêm đoạn mới khi kịp; trả lời bình luận chậm.
  none     : không có card NVIDIA ≥ 6GB -> không chạy được avatar người thật (vẫn dùng giọng offline + avatar 2D).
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


def tier_from_fps(gen_fps: float) -> str:
    if gen_fps >= LIVE_FPS:
        return "realtime"
    if gen_fps >= 12:
        return "hybrid"
    return "render"


MESSAGES = {
    "realtime": ("Máy đạt chuẩn Real-time",
                 "Avatar người thật trả lời bình luận gần như tức thì, kịch bản tự làm mới liên tục."),
    "hybrid": ("Máy tầm trung",
               "Avatar chạy tốt; câu trả lời bình luận trễ vài giây (avatar nói câu đệm trong lúc chờ). "
               "Nên bấm Dựng sẵn kịch bản trước khi live."),
    "render": ("Chế độ Render kịch bản an toàn",
               "Máy của bạn không đủ cấu hình chạy Real-time. App tự chuyển sang Render kịch bản: dựng sẵn kịch bản "
               "trước khi live, trong lúc live dựng thêm đoạn mới khi kịp (đoạn chưa kịp sẽ phát lại đoạn cũ). "
               "Trả lời bình luận bằng avatar sẽ chậm — hình vẫn mượt, không giật."),
    "none": ("Không chạy được avatar người thật",
             "Máy không có card NVIDIA từ 6GB. Vẫn dùng đầy đủ: trả lời bình luận, giọng đọc offline/nhân bản giọng, "
             "avatar hoạt hình 2D."),
}


def scan(gen_fps: float | None = None) -> dict:
    """gen_fps: tốc độ dựng đã đo (nếu avatar đã chạy) -> xếp hạng theo số thật, không đoán theo VRAM."""
    gpus = _gpus()
    best = max(gpus, key=lambda g: g["vram_gb"], default=None)
    vram = best["vram_gb"] if best else 0.0
    if not best or vram < 5.5:
        tier, measured = "none", False
    elif gen_fps:
        tier, measured = tier_from_fps(gen_fps), True
    else:
        # chưa đo: card ≥ 8GB đời mới có thể đạt real-time; card 6–8GB chắc chắn chưa -> báo an toàn trước
        tier, measured = ("hybrid" if vram >= 8 else "render"), False
    try:
        free = round(shutil.disk_usage(Path.home()).free / 1024 ** 3, 1)
    except OSError:
        free = None
    title, msg = MESSAGES[tier]
    return {"tier": tier, "measured": measured, "gen_fps": round(gen_fps, 1) if gen_fps else None,
            "gpu": best["name"] if best else None, "vram_gb": vram, "ram_gb": _ram_gb(), "disk_free_gb": free,
            "title": title, "message": msg,
            "fresh_ratio": round(min(1.0, (gen_fps or 0) / LIVE_FPS), 2) if gen_fps else None}


if __name__ == "__main__":
    import json
    print(json.dumps(scan(), ensure_ascii=False, indent=1))
