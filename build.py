"""Build a standalone app for the current OS with PyInstaller.

    python build.py

Output: dist/LivestreamAI/ (Windows/Linux) or dist/LivestreamAI.app (macOS).
PyInstaller cannot cross-compile: build on each OS you want to ship.
"""
import os
import sys

import PyInstaller.__main__

sep = ";" if sys.platform == "win32" else ":"
args = [
    "main.py",
    "--name=LivestreamAI",
    "--noconfirm",
    "--windowed",
    f"--add-data=web{sep}web",
    f"--add-data=release_config.json{sep}.",
    f"--add-data=assets/sfx{sep}assets/sfx",
    f"--add-data=app/license_public.txt{sep}app",
    f"--add-data=avatar_lab/lab{sep}avatar_lab/lab",  # mã avatar người thật (chạy bằng Python của gói Avatar)
    f"--add-data=avatar_lab/setup_windows.bat{sep}avatar_lab",
    f"--add-data=avatar_lab/requirements-musetalk.txt{sep}avatar_lab",
    f"--add-data=avatar_lab/cloud{sep}avatar_lab/cloud",  # gói train riêng trên máy thuê GPU
    f"--add-data=avatar_lab/README.md{sep}avatar_lab",
    f"--add-data=voice_lab/vlab{sep}voice_lab/vlab",  # giọng offline + nhân bản giọng (chạy bằng Python của gói giọng)
    f"--add-data=voice_lab/setup_voice.bat{sep}voice_lab",
    f"--add-data=voice_lab/requirements-voice.txt{sep}voice_lab",
    "--collect-all=TikTokLive",
    "--collect-all=edge_tts",
    "--collect-submodules=webview",
    "--collect-submodules=google.genai",
]
if os.path.exists("icon.ico") and sys.platform == "win32":
    args.append("--icon=icon.ico")
if os.path.exists("icon.icns") and sys.platform == "darwin":
    args.append("--icon=icon.icns")

PyInstaller.__main__.run(args)
