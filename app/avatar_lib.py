"""Thư viện avatar (các video người dẫn đã thêm) + video nhép môi đã xuất, cho trang Avatar & Studio.

Không cần gói Avatar để chạy: chỉ đọc file, ảnh nhỏ lấy từ khung đã tách (nếu đã chuẩn bị) hoặc ffmpeg.
"""
from __future__ import annotations

import base64
import hashlib
import io
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .avatar_real import avatar_home
from .config import config_dir

THUMB_W = 240


def _flags() -> int:
    return 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


def _key(path: str) -> str | None:
    """Khóa thư mục chuẩn bị của gói Avatar: <tên>_<cỡ>_<giờ sửa> (giống lab/render.py)."""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return f"{Path(path).stem}_{int(st.st_size)}_{int(st.st_mtime)}"


def prepared_dir(path: str) -> Path | None:
    """Thư mục đã chuẩn bị xong của video này (trực tiếp hoặc qua đoạn đẹp nhất *_best)."""
    k = _key(path)
    root = avatar_home() / "avatars"
    if not k or not root.is_dir():
        return None
    for d in sorted(root.glob(k + "*"), key=lambda p: -p.stat().st_mtime):
        if d.is_dir() and (d / "meta.npz").exists() and (d / "latents.pt").exists():
            return d
    return None


def _first_frame(d: Path) -> Path | None:
    for sub, pat in (("frames_jpg", "*.jpg"), ("frames", "*.png")):
        f = next(iter(sorted((d / sub).glob(pat))), None) if (d / sub).is_dir() else None
        if f:
            return f
    return None


_FF: list = []


def _ffmpeg() -> str | None:
    """ffmpeg bản LGPL (cài bởi gói Avatar/giọng qua winget), rồi PATH, rồi của gói Avatar; dò một lần rồi nhớ."""
    if not _FF:
        winget = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Microsoft" / "WinGet" / "Packages"
        lgpl = sorted(winget.glob("BtbN.FFmpeg.LGPL*/*/bin/ffmpeg.exe"), reverse=True)
        exe = str(lgpl[0]) if lgpl else shutil.which("ffmpeg")
        if not exe:
            try:
                from .avatar_tools import _ffmpeg as lab_ff
                exe = lab_ff()
            except Exception:  # noqa: BLE001 - chưa cài gói Avatar
                exe = None
        _FF.append(exe)
    return _FF[0]


def thumb(path: str) -> str:
    """Ảnh nhỏ (data URL JPEG) của video avatar, lưu đệm theo cỡ + giờ sửa file. Không lấy được -> ""."""
    k = _key(path)
    if not k:
        return ""
    out = config_dir() / "thumbs" / (hashlib.sha1((str(Path(path).resolve()) + k).encode()).hexdigest()[:16] + ".jpg")
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        d = prepared_dir(path)
        src = _first_frame(d) if d else None
        try:
            from PIL import Image
            if src:
                im = Image.open(src).convert("RGB")
            else:
                ff = _ffmpeg()
                if not ff:
                    return ""
                r = subprocess.run([ff, "-v", "error", "-ss", "1", "-i", path, "-frames:v", "1", "-f", "image2pipe",
                                    "-vcodec", "mjpeg", "-"], capture_output=True, timeout=30, creationflags=_flags())
                if not r.stdout:
                    return ""
                im = Image.open(io.BytesIO(r.stdout)).convert("RGB")
            im.thumbnail((THUMB_W, THUMB_W * 2))
            im.save(out, "JPEG", quality=82)
        except Exception:  # noqa: BLE001 - ảnh nhỏ không quan trọng
            return ""
    return "data:image/jpeg;base64," + base64.b64encode(out.read_bytes()).decode()


def library(s: dict, thumbs: bool = True) -> list[dict]:
    """Danh sách avatar: video chính + avatar_videos, kèm tên, trạng thái chuẩn bị, ảnh nhỏ."""
    main = s.get("avatar_real_video") or ""
    paths = list(s.get("avatar_videos") or [])
    if main and main not in paths:
        paths.insert(0, main)
    meta = s.get("avatar_meta") or {}
    out = []
    for p in paths:
        m = meta.get(p) or {}
        f = Path(p)
        ok = f.exists()
        out.append({
            "path": p, "name": m.get("name") or f.stem, "created": m.get("created") or "",
            "exists": ok, "main": p == main, "prepared": bool(ok and prepared_dir(p)),
            "size_mb": round(f.stat().st_size / 2**20, 1) if ok else 0,
            "thumb": thumb(p) if (ok and thumbs) else "",
            "vip": bool(m.get("unet")), "person": m.get("person") or "",
        })
    return out


def exports_dir() -> Path:
    return avatar_home() / "exports"


def exports() -> list[dict]:
    d = exports_dir()
    if not d.is_dir():
        return []
    files = sorted(d.glob("*.mp4"), key=lambda p: -p.stat().st_mtime)
    return [{"path": str(f), "name": f.name, "size_mb": round(f.stat().st_size / 2**20, 1),
             "at": time.strftime("%d/%m/%Y %H:%M", time.localtime(f.stat().st_mtime))} for f in files[:100]]


def delete_export(path: str = "", everything: bool = False) -> int:
    """Xóa video đã xuất — chỉ file .mp4 nằm trong thư mục exports."""
    d = exports_dir().resolve()
    if not d.is_dir():
        return 0
    targets = list(d.glob("*.mp4")) if everything else [Path(path)]
    n = 0
    for f in targets:
        try:
            f = f.resolve()
            if f.parent == d and f.suffix.lower() == ".mp4" and f.exists():
                f.unlink()
                n += 1
        except OSError:
            pass
    return n
