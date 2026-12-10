"""Offline licensing: Ed25519-signed keys, optionally bound to a machine code, with expiry and a trial.

Key format:  LSAI-<base64url(payload json)>.<base64url(signature)>
Payload:     {"m": machine code or "*", "n": customer name, "e": expiry (unix seconds, 0 = forever), "i": issued}
Only the public key ships with the app; keys are made with license_tool.py using the private key.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import platform
import subprocess
import sys
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PREFIX = "LSAI-"
SALT = b"livestream-ai/machine/v1"
DAY = 86400


def _resource(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _raw_machine_id() -> str:
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                                0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                return winreg.QueryValueEx(k, "MachineGuid")[0]
        if sys.platform == "darwin":
            out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True).stdout
            for line in out.splitlines():
                if "IOPlatformUUID" in line:
                    return line.split('"')[-2]
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            if Path(p).exists():
                return Path(p).read_text().strip()
    except Exception:  # noqa: BLE001
        pass
    return platform.node()


def machine_code() -> str:
    """Short, stable code the customer sends to the seller, e.g. 7KQ2-M9XD-4TPA-B3VN."""
    digest = hashlib.sha256(SALT + _raw_machine_id().encode()).digest()
    code = base64.b32encode(digest).decode()[:16]
    return "-".join(code[i:i + 4] for i in range(0, 16, 4))


def public_key() -> Ed25519PublicKey | None:
    p = _resource("app/license_public.txt")
    if not p.exists():
        return None
    return Ed25519PublicKey.from_public_bytes(_b64d(p.read_text().strip()))


class LicenseError(Exception):
    pass


def verify(key: str) -> dict:
    key = "".join((key or "").split())
    if not key.startswith(PREFIX) or "." not in key:
        raise LicenseError("Key không đúng định dạng.")
    pub = public_key()
    if pub is None:
        raise LicenseError("Bản build này chưa có khóa công khai.")
    body, sig = key[len(PREFIX):].split(".", 1)
    try:
        payload_bytes = _b64d(body)
        pub.verify(_b64d(sig), payload_bytes)
        data = json.loads(payload_bytes)
    except (InvalidSignature, ValueError, json.JSONDecodeError):
        raise LicenseError("Key không hợp lệ.") from None
    if data.get("m") not in ("*", machine_code()):
        raise LicenseError("Key này dành cho máy khác.")
    if data.get("e") and data["e"] < time.time():
        raise LicenseError(f"Key đã hết hạn ngày {time.strftime('%d/%m/%Y', time.localtime(data['e']))}.")
    return data


def status(settings, trial_days: int) -> dict:
    """{"state": active|trial|locked, ...} and records first run for the trial."""
    now = time.time()
    info = {"machine": machine_code()}
    key = settings.get("license_key") or ""
    if key:
        try:
            data = verify(key)
            info.update(state="active", name=data.get("n", ""), forever=not data.get("e"))
            if data.get("e"):
                info["expires"] = time.strftime("%d/%m/%Y", time.localtime(data["e"]))
                info["days_left"] = math.ceil((data["e"] - now) / DAY)
            return info
        except LicenseError as exc:
            info["error"] = str(exc)
    started = settings.get("trial_started")
    if not started:
        started = int(now)
        settings.update({"trial_started": started})
    left = trial_days - (now - started) / DAY
    if trial_days > 0 and left > 0:
        info.update(state="trial", days_left=max(1, int(left + 0.999)))
    else:
        info["state"] = "locked"
    return info
