"""Công cụ của người bán: tạo key bản quyền cho khách.

    python license_tool.py                      # hỏi từng bước
    python license_tool.py <mã máy|*> "<tên khách>" <số ngày|0>

Lần đầu chạy sẽ tạo cặp khóa:
  license_private.pem          KHÓA BÍ MẬT - chỉ để trên máy bạn, SAO LƯU cẩn thận, không gửi ai, không đưa lên Git.
  app/license_public.txt       khóa công khai, được đóng gói vào app.
Mất khóa bí mật = không tạo được key mới cho các bản app đã phát hành.
"""
from __future__ import annotations

import base64
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent
PRIV = ROOT / "license_private.pem"
PUB = ROOT / "app" / "license_public.txt"
LOG = ROOT / "license_issued.csv"


def b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def load_or_create() -> Ed25519PrivateKey:
    if PRIV.exists():
        return serialization.load_pem_private_key(PRIV.read_bytes(), password=None)
    key = Ed25519PrivateKey.generate()
    PRIV.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    print(f"Đã tạo khóa bí mật mới: {PRIV}\n>>> HÃY SAO LƯU FILE NÀY (USB/Drive riêng tư). <<<\n")
    return key


def ensure_public(key: Ed25519PrivateKey) -> None:
    pub = b64e(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    if not PUB.exists() or PUB.read_text().strip() != pub:
        PUB.write_text(pub + "\n")
        print(f"Đã ghi khóa công khai: {PUB} (build lại app để áp dụng)")


def make_key(key: Ed25519PrivateKey, machine: str, name: str, days: float) -> tuple[str, int]:
    expiry = int(time.time() + days * 86400) if days > 0 else 0
    payload = json.dumps({"m": machine, "n": name, "e": expiry, "i": int(time.time())},
                         ensure_ascii=False, separators=(",", ":")).encode()
    return "LSAI-" + b64e(payload) + "." + b64e(key.sign(payload)), expiry


def main() -> None:
    key = load_or_create()
    ensure_public(key)
    if len(sys.argv) >= 4:
        machine, name, days = sys.argv[1], sys.argv[2], float(sys.argv[3])
    else:
        machine = input("Mã máy của khách (hoặc * = dùng mọi máy): ").strip()
        name = input("Tên khách: ").strip()
        days = float(input("Số ngày sử dụng (0 = vĩnh viễn): ").strip() or 0)
    if days < 0:
        sys.exit("Số ngày phải >= 0 (0 = vĩnh viễn).")
    machine = machine.upper() if machine != "*" else "*"
    lic, expiry = make_key(key, machine, name, days)
    new = not LOG.exists()
    with open(LOG, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ngày tạo", "tên khách", "mã máy", "hết hạn", "key"])
        w.writerow([time.strftime("%d/%m/%Y %H:%M"), name, machine,
                    time.strftime("%d/%m/%Y", time.localtime(expiry)) if expiry else "vĩnh viễn", lic])
    print(f"\nKey cho {name} ({'vĩnh viễn' if not expiry else 'hết hạn ' + time.strftime('%d/%m/%Y', time.localtime(expiry))}):\n\n{lic}\n")
    if sys.platform == "win32":
        subprocess.run("clip", input=lic.encode(), check=False)
        print("(Đã copy key vào clipboard. Đã lưu vào license_issued.csv)")


if __name__ == "__main__":
    main()
