"""Livestream AI - desktop entry point."""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import webview

from app import __version__, audio, updater
from app.ai import describe_error
from app.config import Settings
from app.engine import Engine
from app.tts import VOICES


def resource_path(rel: str) -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return str(base / rel)


class Api:
    """Methods callable from JavaScript as window.pywebview.api.<name>()."""

    def __init__(self, settings: Settings, engine: Engine, window_ref: dict) -> None:
        self._settings = settings
        self._engine = engine
        self._window_ref = window_ref
        self._update_info: dict | None = None
        self._updating = False

    # ---------- cập nhật ----------
    def check_update(self):
        info = updater.check()
        if info.get("available"):
            self._update_info = info
        return {k: info.get(k) for k in ("available", "current", "latest", "notes", "error")}

    def start_update(self):
        if self._updating or not self._update_info:
            return {"ok": False, "error": "Không có bản cập nhật để cài."}
        self._updating = True
        info = self._update_info
        emit = self._engine.emit

        def work():
            try:
                path = updater.download(info, lambda d, t: emit("update_progress", {"done": d, "total": t}))
                emit("update_progress", {"stage": "install"})
                updater.run_installer(path)
            except Exception as exc:  # noqa: BLE001
                self._updating = False
                emit("update_error", {"message": str(exc)})
                return
            time.sleep(1.5)
            w = self._window_ref.get("w")
            if w is not None:
                w.destroy()

        threading.Thread(target=work, name="updater", daemon=True).start()
        return {"ok": True}

    def init(self):
        s = self._settings.all()
        return {"version": __version__, "settings": s, "voices": VOICES, "stats": self._engine.stats,
                "sfx": audio.list_sfx(), "devices": audio.output_devices(), "cable": audio.find_cable()}

    def save_settings(self, values: dict):
        result = self._settings.update(values)
        self._engine.refresh_pin()
        return result

    def set_auto(self, on: bool):
        self._engine.set_auto(bool(on))

    def move_pin(self, step: int = 0, index: int | None = None):
        self._engine.move_pin(int(step), None if index is None else int(index))

    def generate_script(self, product: dict):
        try:
            lines = self._engine.generate_script(product or {})
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": describe_error(exc)}
        if not lines:
            return {"ok": False, "error": "AI không trả về kịch bản."}
        return {"ok": True, "lines": lines}

    def connect(self, username: str):
        username = (username or "").strip()
        if not username:
            return {"ok": False, "error": "Nhập tên tài khoản TikTok."}
        self._engine.connect(username)
        return {"ok": True}

    def disconnect(self):
        self._engine.disconnect()
        return {"ok": True}

    def simulate_comment(self, name: str, text: str):
        self._engine.simulate_comment(name, text)

    def speak(self, text: str):
        if text and text.strip():
            self._engine.speak(text.strip())

    def set_paused(self, paused: bool):
        self._engine.set_paused(bool(paused))

    def clear_queue(self):
        self._engine.clear_queue()

    # ---------- âm thanh ----------
    def skip_speech(self):
        self._engine.skip_speech()

    def play_sfx(self, sfx_id: str):
        self._engine.play_sfx(sfx_id, force=True)

    def stop_sfx(self):
        self._engine.stop_sfx()

    def list_sfx(self):
        return audio.list_sfx()

    def add_sfx(self):
        w = self._window_ref.get("w")
        files = w.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=True,
            file_types=("Âm thanh (*.wav;*.mp3;*.ogg;*.flac)",),
        ) if w else None
        added = []
        for f in files or []:
            try:
                added.append(audio.add_custom_sfx(f))
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc), "sfx": audio.list_sfx()}
        return {"ok": True, "added": added, "sfx": audio.list_sfx()}

    def remove_sfx(self, sfx_id: str):
        audio.remove_custom_sfx(sfx_id)
        return audio.list_sfx()

    def audio_devices(self):
        return {"devices": audio.output_devices(), "cable": audio.find_cable()}

    def use_cable(self):
        cable = audio.find_cable()
        if not cable:
            return {"ok": False, "error": "Chưa thấy VB-Cable. Cài VB-Cable rồi khởi động lại app."}
        s = self._settings.update({"output_main": cable, "output_monitor": self._settings.get("output_monitor") or ""})
        return {"ok": True, "settings": s}

    def test_voice(self, text: str):
        self._engine.test_voice(text or "Xin chào, đây là giọng đọc thử của Livestream AI.")

    def test_ai(self):
        self._engine.test_ai()


def main() -> None:
    settings = Settings()
    window_ref: dict = {}

    def emit(kind: str, data: dict) -> None:
        w = window_ref.get("w")
        if w is not None:
            w.evaluate_js(f"window.onBackend && window.onBackend({json.dumps({'type': kind, 'data': data})})")

    engine = Engine(settings, emit)
    engine.start()
    window = webview.create_window(
        "Livestream AI",
        url=resource_path("web/index.html"),
        js_api=Api(settings, engine, window_ref),
        width=1280,
        height=820,
        min_size=(980, 640),
        background_color="#0f1115",
    )
    window_ref["w"] = window
    # Linux: Qt WebEngine được đóng gói sẵn, máy người dùng không cần cài WebKitGTK.
    gui = "qt" if sys.platform.startswith("linux") else None
    webview.start(gui=gui, debug="--debug" in sys.argv)


if __name__ == "__main__":
    main()
