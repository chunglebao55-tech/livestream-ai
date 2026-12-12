"""In-app updates: read latest.json (hosted on Google Drive), download the installer, verify, run it."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Callable

from . import __version__

USER_AGENT = f"LiveMate/{__version__}"


def _resource(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def release_config() -> dict:
    """release_config.json bundled at build time (update link, trial days, seller contact)."""
    try:
        return json.loads(_resource("release_config.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def manifest_url() -> str:
    """URL of latest.json: env override (for testing) or release_config.json bundled at build time."""
    url = os.environ.get("LIVEMATE_UPDATE_URL") or os.environ.get("LIVESTREAMAI_UPDATE_URL")
    if url:
        return url
    return to_direct_url(release_config().get("manifest_link", ""))


def to_direct_url(link: str) -> str:
    """Turn a Google Drive share link into a direct-download URL; other URLs pass through."""
    link = (link or "").strip()
    m = re.search(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:[^#]*&)?id=)([\w-]{20,})", link)
    if m:
        return f"https://drive.usercontent.google.com/download?id={m.group(1)}&export=download&confirm=t"
    return link


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or "0")[:4]) or (0,)


def _open(url: str, timeout: float):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 - https URLs from our own config


def check() -> dict:
    """Return {"available": bool, "current", "latest", "notes", "url", "sha256"} or {"error": ...}."""
    url = manifest_url()
    if not url:
        return {"error": "Bản build này chưa cấu hình nguồn cập nhật.", "current": __version__}
    try:
        with _open(url, 15) as r:
            raw = r.read(64 * 1024)
        data = json.loads(raw.decode("utf-8-sig"))
    except json.JSONDecodeError:
        return {"error": "File latest.json không hợp lệ (kiểm tra lại link Drive đã chia sẻ công khai chưa).", "current": __version__}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"Không kiểm tra được cập nhật: {exc}", "current": __version__}
    latest = str(data.get("version", ""))
    return {
        "available": bool(data.get("url")) and parse_version(latest) > parse_version(__version__),
        "current": __version__,
        "latest": latest,
        "notes": data.get("notes", ""),
        "url": to_direct_url(data.get("url", "")),
        "sha256": (data.get("sha256") or "").lower(),
        "size": data.get("size"),
    }


def download(info: dict, progress: Callable[[int, int], None]) -> Path:
    """Download the installer to a temp file and verify its SHA-256. Raises on failure."""
    dest = Path(tempfile.gettempdir()) / f"LiveMate-Setup-{info['latest']}.exe"
    h = hashlib.sha256()
    with _open(info["url"], 60) as r:
        ctype = r.headers.get("Content-Type", "")
        if "text/html" in ctype:
            raise RuntimeError("Drive trả về trang web thay vì file. Kiểm tra file Setup đã chia sẻ 'Bất kỳ ai có đường liên kết'.")
        total = int(r.headers.get("Content-Length") or info.get("size") or 0)
        done = 0
        with open(dest, "wb") as f:
            while chunk := r.read(256 * 1024):
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                progress(done, total)
    if info.get("sha256") and h.hexdigest() != info["sha256"]:
        dest.unlink(missing_ok=True)
        raise RuntimeError("File tải về bị lỗi hoặc không khớp (sai mã SHA-256). Thử lại sau.")
    return dest


def run_installer(path: Path) -> None:
    """Start the installer silently; it closes this app, installs over it and relaunches it."""
    if sys.platform != "win32":
        raise RuntimeError("Tự cập nhật hiện chỉ hỗ trợ Windows.")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/FORCECLOSEAPPLICATIONS"],
        creationflags=flags,
        close_fds=True,
    )
