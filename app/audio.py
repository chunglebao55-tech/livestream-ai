"""Play speech and sound effects to chosen output devices (e.g. VB-Cable for the stream + speakers to monitor)."""
from __future__ import annotations

import io
import shutil
import sys
import threading
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf

from .config import config_dir

BUILTIN_SFX = {
    "ting": "🔔 Ting",
    "pop": "✨ Pop",
    "applause": "👏 Vỗ tay",
    "fanfare": "🎺 Kèn",
    "kaching": "💰 Chốt đơn",
}
AUDIO_EXT = {".wav", ".mp3", ".ogg", ".flac"}


def _resource(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def custom_sfx_dir() -> Path:
    d = config_dir() / "sounds"
    d.mkdir(exist_ok=True)
    return d


def list_sfx() -> list[dict]:
    items = [{"id": k, "label": v, "custom": False} for k, v in BUILTIN_SFX.items()]
    for p in sorted(custom_sfx_dir().iterdir()):
        if p.suffix.lower() in AUDIO_EXT:
            items.append({"id": "custom:" + p.name, "label": "🎵 " + p.stem, "custom": True})
    return items


def sfx_path(sfx_id: str) -> Path | None:
    if not sfx_id:
        return None
    if sfx_id.startswith("custom:"):
        p = custom_sfx_dir() / Path(sfx_id[7:]).name
    else:
        p = _resource(f"assets/sfx/{Path(sfx_id).name}.wav")
    return p if p.exists() else None


def add_custom_sfx(src: str) -> str:
    p = Path(src)
    if p.suffix.lower() not in AUDIO_EXT:
        raise ValueError("Chỉ hỗ trợ file .wav, .mp3, .ogg, .flac")
    dest = custom_sfx_dir() / p.name
    shutil.copyfile(p, dest)
    return "custom:" + dest.name


def remove_custom_sfx(sfx_id: str) -> None:
    if sfx_id.startswith("custom:"):
        (custom_sfx_dir() / Path(sfx_id[7:]).name).unlink(missing_ok=True)


def decode(data: bytes | Path) -> tuple[np.ndarray, int]:
    src = io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else str(data)
    samples, sr = sf.read(src, dtype="float32", always_2d=True)
    return samples.mean(axis=1), sr  # mono


def envelope(samples: np.ndarray, sr: int, frame_ms: int = 50) -> list[float]:
    """Loudness per frame (0..1, 2 decimals) so the overlay avatar can move its mouth in sync."""
    n = max(1, int(sr * frame_ms / 1000))
    frames = len(samples) // n
    if frames == 0:
        return []
    rms = np.sqrt(np.mean(samples[: frames * n].reshape(frames, n) ** 2, axis=1))
    peak = float(np.percentile(rms, 95)) or 1.0
    return [round(float(v), 2) for v in np.clip(rms / peak, 0, 1)]


def _host_api() -> int:
    try:
        return sd.query_devices(kind="output")["hostapi"]
    except Exception:  # noqa: BLE001
        return 0


def output_devices() -> list[str]:
    """Output device names on the default host API (MME on Windows: resamples, allows shared use)."""
    ha = _host_api()
    names = []
    for d in sd.query_devices():
        if d["max_output_channels"] > 0 and d["hostapi"] == ha and d["name"] not in names:
            if "Sound Mapper" in d["name"] or "Primary Sound Driver" in d["name"]:
                continue
            names.append(d["name"])
    return names


def find_cable() -> str | None:
    for name in output_devices():
        low = name.lower()
        if ("cable input" in low or "blackhole" in low) and "16ch" not in low:
            return name
    return None


def _device_index(name: str | None) -> int | None:
    if not name:
        return None  # system default
    ha = _host_api()
    for i, d in enumerate(sd.query_devices()):
        if d["name"] == name and d["hostapi"] == ha and d["max_output_channels"] > 0:
            return i
    return None


def _resample(x: np.ndarray, sr: int, target: int) -> np.ndarray:
    if sr == target or len(x) == 0:
        return x
    n = int(round(len(x) * target / sr))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


class AudioOut:
    """Two independent channels (speech, sfx); each plays to the main device and an optional monitor device."""

    def __init__(self, settings) -> None:
        self.settings = settings
        self._stop = {"speech": threading.Event(), "sfx": threading.Event()}

    def stop(self, channel: str = "speech") -> None:
        self._stop[channel].set()

    def _targets(self) -> list[int | None]:
        s = self.settings.all()
        main = _device_index(s.get("output_main"))
        targets = [main]
        if s.get("output_monitor"):
            mon = _device_index(s["output_monitor"])
            if mon is not None and mon != main:
                targets.append(mon)
        return targets

    def play(self, samples: np.ndarray, sr: int, channel: str = "speech", gain: float = 1.0) -> None:
        """Blocking: play to all target devices at once; returns when done or stop(channel) is called."""
        stop = self._stop[channel]
        stop.clear()
        samples = np.clip(samples * gain, -1, 1).astype(np.float32)
        errors: list[Exception] = []

        def run(dev: int | None):
            try:
                info = sd.query_devices(dev if dev is not None else sd.default.device[1])
                rate = int(info["default_samplerate"])
                ch = min(2, int(info["max_output_channels"]))
                data = _resample(samples, sr, rate)
                frames = np.repeat(data[:, None], ch, axis=1)
                with sd.OutputStream(device=dev, samplerate=rate, channels=ch, dtype="float32") as stream:
                    block = 2048
                    for i in range(0, len(frames), block):
                        if stop.is_set():
                            break
                        stream.write(frames[i:i + block])
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(d,), daemon=True) for d in self._targets()]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        if errors and len(errors) == len(threads):
            raise errors[0]
