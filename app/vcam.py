"""Kiểm tra / sửa camera ảo OBS Virtual Camera (nơi avatar người thật phát hình ra) trên Windows.

Avatar ghi hình vào vùng nhớ chung của OBS Virtual Camera. Phần mềm live (TikTok LIVE Studio, OBS...) chỉ thấy
camera này nếu nó được đăng ký trong danh mục camera DirectShow với đúng tên "OBS Virtual Camera".
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

CLSID = "{A3FCE0F5-3493-419F-958A-ABA1250EC20B}"  # OBS Virtual Camera
VIDEO_CAT = "{860BB310-5D01-11d0-BD3B-00A0C911CE86}"  # CLSID_VideoInputDeviceCategory
NAME = "OBS Virtual Camera"


def _reg(path: str, value: str = "") -> str | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return str(winreg.QueryValueEx(k, value)[0])
    except OSError:
        return None


def _candidates() -> list[Path]:
    """Bộ DLL camera ảo có trên máy: bản đang đăng ký, OBS Studio, bản đi kèm TikTok LIVE Studio."""
    out = []
    reg = _reg(rf"SOFTWARE\Classes\CLSID\{CLSID}\InprocServer32")
    if reg:
        out.append(Path(os.path.expandvars(reg)))
    pf = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")]
    out += [Path(p) / "obs-studio" / "data" / "obs-plugins" / "win-dshow" / "obs-virtualcam-module64.dll" for p in pf if p]
    out.append(Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "TikTokLiveStudio" / "vcam" / "obs-virtualcam-module64.dll")
    seen, res = set(), []
    for p in out:
        k = str(p).lower()
        if k not in seen and p.exists():
            seen.add(k)
            res.append(p)
    return res


def status() -> dict:
    """{state: ok|bad|warn|na, detail, name, dll, can_fix}"""
    if sys.platform != "win32":
        return {"state": "na", "detail": "Camera ảo chỉ hỗ trợ trên Windows.", "can_fix": False}
    dll = _reg(rf"SOFTWARE\Classes\CLSID\{CLSID}\InprocServer32")
    name = _reg(rf"SOFTWARE\Classes\CLSID\{VIDEO_CAT}\Instance\{CLSID}", "FriendlyName")
    cands = _candidates()
    base = {"name": name, "dll": dll, "can_fix": bool(cands)}
    if dll and not Path(os.path.expandvars(dll)).exists():
        return {**base, "state": "bad", "detail": f"Camera ảo trỏ tới file không còn ({dll}). Bấm Sửa camera ảo."
                + ("" if cands else " Cần cài OBS Studio trước.")}
    if not dll:
        return {**base, "state": "bad", "detail": "Chưa có camera ảo — cài OBS Studio (miễn phí) rồi bấm Sửa camera ảo."
                if not cands else "Camera ảo chưa được đăng ký với Windows. Bấm Sửa camera ảo."}
    if not name:
        return {**base, "state": "bad",
                "detail": "Camera ảo có nhưng không nằm trong danh sách camera — phần mềm live sẽ không thấy. Bấm Sửa camera ảo."}
    if name != NAME:
        return {**base, "state": "warn",
                "detail": f"Camera ảo đang mang tên \"{name}\" thay vì \"{NAME}\". Bấm Sửa camera ảo để trả về tên gốc."}
    return {**base, "state": "ok", "detail": f"Phần mềm live chọn camera \"{NAME}\"."}


def _ps_command(parts: list[str], elevate: bool) -> str:
    # cmd /c bóc cặp ngoặc kép ngoài cùng -> bọc cả lệnh thêm một cặp để giữ đường dẫn có dấu cách
    cmd = '/c "' + " & ".join(parts) + '"'
    return ("$ErrorActionPreference='Stop'; try { $p = Start-Process -FilePath cmd.exe -ArgumentList '" + cmd.replace("'", "''")
            + "'" + (" -Verb RunAs" if elevate else "") + " -WindowStyle Hidden -Wait -PassThru; exit $p.ExitCode } catch { exit 1223 }")


def fix() -> dict:
    """Đăng ký lại DLL camera ảo (bản 64 + 32 bit) bằng regsvr32 — Windows hỏi quyền quản trị. Chỉ chạy khi người dùng bấm."""
    if sys.platform != "win32":
        return {"ok": False, "error": "Chỉ hỗ trợ Windows."}
    cands = _candidates()
    if not cands:
        return {"ok": False, "error": "Không thấy bộ camera ảo trên máy. Cài OBS Studio (obsproject.com) rồi bấm lại."}
    d64 = cands[0]
    d32 = d64.with_name(d64.name.replace("module64", "module32"))
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    parts = [f'"{sysroot}\\System32\\regsvr32.exe" /s "{d64}"']
    if d32.exists():
        parts.append(f'"{sysroot}\\SysWOW64\\regsvr32.exe" /s "{d32}"')
    ps = _ps_command(parts, elevate=True)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, timeout=180,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Chờ xác nhận quyền quản trị quá lâu."}
    if r.returncode == 1223:
        return {"ok": False, "error": "Chưa cho phép quyền quản trị — bấm lại và chọn Có."}
    st = status()
    return {"ok": st["state"] == "ok", "status": st, "dll": str(d64),
            "error": None if st["state"] == "ok" else st["detail"]}
