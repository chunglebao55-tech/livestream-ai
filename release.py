"""Phát hành bản mới cho khách.

    python release.py 1.0.1 "Ghi chú thay đổi"

Các bước: đổi số phiên bản -> build app -> tạo bộ cài -> tính SHA-256 -> hỏi link Drive của
file Setup -> ghi release_output/latest.json để bạn thay lên Drive (Quản lý phiên bản).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CFG = ROOT / "release_config.json"
OUT = ROOT / "release_output"
INIT = ROOT / "app" / "__init__.py"


def find_iscc() -> str:
    for p in (
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe",
    ):
        if p.exists():
            return str(p)
    found = shutil.which("ISCC")
    if found:
        return found
    sys.exit("Chưa cài Inno Setup. Chạy: winget install JRSoftware.InnoSetup --scope user")


def vtuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [Enter = giữ link cũ]" if default else ""
    val = input(f"{prompt}{suffix}: ").strip()
    return val or default


def main() -> None:
    if len(sys.argv) < 2 or not re.fullmatch(r"\d+\.\d+\.\d+", sys.argv[1]):
        sys.exit('Cách dùng: python release.py 1.0.1 "Ghi chú thay đổi"')
    version, notes = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "")
    cfg = json.loads(CFG.read_text(encoding="utf-8")) if CFG.exists() else {}
    OUT.mkdir(exist_ok=True)

    current = re.search(r'__version__ = "([^"]+)"', INIT.read_text(encoding="utf-8")).group(1)
    if vtuple(version) <= vtuple(current) and "--same" not in sys.argv:
        sys.exit(f"Phiên bản mới ({version}) phải lớn hơn bản hiện tại ({current}).")

    # Lần đầu: cần link latest.json trên Drive để gắn vào app.
    if not cfg.get("manifest_link"):
        placeholder = OUT / "latest.json"
        placeholder.write_text(json.dumps({"version": current, "url": "", "sha256": "", "notes": ""},
                                          ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nLẦN ĐẦU: tải file {placeholder} lên Google Drive,")
        print("chia sẻ 'Bất kỳ ai có đường liên kết', rồi dán link vào đây.")
        cfg["manifest_link"] = ask("Link latest.json trên Drive")
        if not cfg["manifest_link"]:
            sys.exit("Cần link latest.json.")
        CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[1/4] Đổi phiên bản {current} -> {version}")
    INIT.write_text(f'__version__ = "{version}"\n', encoding="utf-8")

    print("[2/4] Build app...")
    subprocess.run([sys.executable, "build.py"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)

    print("[3/4] Tạo bộ cài...")
    subprocess.run([find_iscc(), f"/DAppVersion={version}", "installer.iss"], cwd=ROOT, check=True,
                   stdout=subprocess.DEVNULL)
    setup = ROOT / "installer_output" / f"LivestreamAI-Setup-{version}.exe"
    data = setup.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    print(f"\n[4/4] Bộ cài: {setup}")
    print("      Tải file này lên Google Drive, chia sẻ 'Bất kỳ ai có đường liên kết', rồi dán link.")
    setup_link = ask("Link file Setup trên Drive", cfg.get("setup_link", ""))
    if not setup_link:
        sys.exit("Cần link file Setup.")
    cfg["setup_link"] = setup_link
    CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    manifest = {"version": version, "url": setup_link, "sha256": sha, "size": len(data), "notes": notes}
    (OUT / "latest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\nXONG. Bước cuối:")
    print(f"  Mở file latest.json trên Drive -> chuột phải -> 'Quản lý phiên bản' -> tải lên {OUT / 'latest.json'}")
    print("  (giữ nguyên link). Sau đó app của khách sẽ hiện nút 'Cập nhật ngay'.")


if __name__ == "__main__":
    main()
