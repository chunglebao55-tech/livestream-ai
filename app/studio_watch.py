"""Theo dõi cửa sổ TikTok LIVE Studio: mở LIVE Studio từ app, phát hiện cửa sổ xác minh (captcha) hiện lên để
kêu + đưa lên trên cùng + báo người bán TỰ giải. App không tự giải captcha và không thao tác chuột thay người.

Chỉ dùng tên/kích thước cửa sổ của tiến trình LIVE Studio (Win32), không chụp màn hình, không đọc dữ liệu của LIVE Studio.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

KEYWORDS = re.compile(r"captcha|verif|xác minh|xac minh|security check|kiểm tra bảo mật|puzzle|robot|slider", re.I)
EXE_HINT = "tiktok live studio"


def find_launcher() -> str | None:
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", ""),
             os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")]
    for r in roots:
        if not r:
            continue
        for name in ("TikTok LIVE Studio", "TikTokLIVEStudio"):
            base = Path(r) / name
            for exe in (base / "TikTok LIVE Studio Launcher.exe",):
                if exe.is_file():
                    return str(exe)
            if base.is_dir():  # bản cài không có launcher: lấy exe trong thư mục phiên bản mới nhất
                found = sorted(base.glob("*/TikTok LIVE Studio.exe"))
                if found:
                    return str(found[-1])
    return None


def launch() -> dict:
    exe = find_launcher()
    if not exe:
        return {"ok": False, "error": "Không tìm thấy TikTok LIVE Studio trên máy. Cài từ trang TikTok LIVE Studio rồi thử lại."}
    if studio_windows():
        return {"ok": True, "already": True}
    subprocess.Popen([exe], cwd=str(Path(exe).parent), close_fds=True)
    return {"ok": True}


def _win32():
    import ctypes
    from ctypes import wintypes
    return ctypes, wintypes, ctypes.windll.user32, ctypes.windll.kernel32


def _proc_path(pid: int) -> str:
    ctypes, wintypes, _, k32 = _win32()
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        return buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        k32.CloseHandle(h)


def studio_windows(hint: str = EXE_HINT) -> list[dict]:
    """Cửa sổ đang hiện của LIVE Studio: [{hwnd, title, w, h}]."""
    if sys.platform != "win32":
        return []
    ctypes, wintypes, user32, _ = _win32()
    out, paths = [], {}

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in paths:
            paths[pid.value] = _proc_path(pid.value).lower()
        if hint not in paths[pid.value]:
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        if w > 120 and h > 80:
            out.append({"hwnd": int(hwnd), "title": buf.value, "w": w, "h": h})
        return True

    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(proto(cb), 0)
    return out


def raise_window(hwnd: int) -> None:
    """Đưa cửa sổ lên trên cùng + nháy, KHÔNG giành bàn phím (đang chơi game/gõ phím vẫn bình thường)."""
    ctypes, wintypes, user32, _ = _win32()
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
    flags = 0x0001 | 0x0002 | 0x0010  # NOSIZE | NOMOVE | NOACTIVATE
    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags)  # HWND_TOPMOST
    user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, flags)  # HWND_NOTOPMOST: vẫn nằm trên nhưng không ghim mãi

    class FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                    ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
    fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 3 | 12, 0, 0)
    user32.FlashWindowEx(ctypes.byref(fi))


class StudioWatcher:
    """Mỗi lần poll(): trả về cửa sổ nghi là captcha (tên có từ khóa xác minh, hoặc hộp thoại nhỏ mới hiện ra
    trong lúc đang live). Cửa sổ chính/cửa sổ có sẵn lúc bắt đầu theo dõi không bị coi là captcha."""

    def __init__(self, hint: str = EXE_HINT) -> None:
        self.hint = hint
        self.known: set[int] | None = None

    def poll(self) -> tuple[bool, list[dict]]:
        wins = studio_windows(self.hint)
        if not wins:
            self.known = None
            return False, []
        if self.known is None:
            self.known = {w["hwnd"] for w in wins if not KEYWORDS.search(w["title"])}
        main = max(wins, key=lambda w: w["w"] * w["h"])
        sus = []
        for w in wins:
            if KEYWORDS.search(w["title"]):
                sus.append({**w, "why": "title"})
            elif w["hwnd"] not in self.known and w is not main and w["w"] * w["h"] < 0.6 * main["w"] * main["h"]:
                sus.append({**w, "why": "popup"})
        # cửa sổ mới nhưng không nghi ngờ (ví dụ cửa sổ chính mở lại) -> coi là đã biết
        for w in wins:
            if w["hwnd"] not in self.known and not any(s["hwnd"] == w["hwnd"] for s in sus):
                self.known.add(w["hwnd"])
        return True, sus

    def ignore(self, hwnd: int) -> None:
        """Người bán bấm 'Không phải captcha' -> bỏ qua cửa sổ này."""
        if self.known is not None:
            self.known.add(hwnd)
