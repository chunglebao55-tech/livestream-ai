"""Tải trọng số cho MuseTalk 1.5 + mô hình điểm mốc khuôn mặt (chỉ bản 1.5, bỏ bản 1.0 cho nhẹ ~3GB).

  python -m lab.download_weights --musetalk <thư mục MuseTalk>
"""
from __future__ import annotations

import argparse
import shutil
import urllib.request
from pathlib import Path

from huggingface_hub import hf_hub_download

FILES = [  # (repo, file trong repo, thư mục đích trong models/)
    ("TMElyralab/MuseTalk", "musetalkV15/musetalk.json", "."),
    ("TMElyralab/MuseTalk", "musetalkV15/unet.pth", "."),
    ("stabilityai/sd-vae-ft-mse", "config.json", "sd-vae"),
    ("stabilityai/sd-vae-ft-mse", "diffusion_pytorch_model.bin", "sd-vae"),
    ("openai/whisper-tiny", "config.json", "whisper"),
    ("openai/whisper-tiny", "pytorch_model.bin", "whisper"),
    ("openai/whisper-tiny", "preprocessor_config.json", "whisper"),
    ("yzd-v/DWPose", "dw-ll_ucoco_384.pth", "dwpose"),
    ("ByteDance/LatentSync", "latentsync_syncnet.pt", "syncnet"),
    ("ManyOtherFunctions/face-parse-bisent", "79999_iter.pth", "face-parse-bisent"),
    ("ManyOtherFunctions/face-parse-bisent", "resnet18-5c106cde.pth", "face-parse-bisent"),
]
URLS = [  # (url, đường dẫn đích tương đối với thư mục MuseTalk)
    ("https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth",
     "musetalk/utils/face_detection/detection/sfd/s3fd.pth"),
    ("https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
     "models/mediapipe/face_landmarker.task"),
    # làm nét miệng (Real-ESRGAN bản nhỏ gọn, BSD-3-Clause, ~5MB)
    ("https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
     "models/realesrgan/realesr-general-x4v3.pth"),
]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--musetalk", required=True)
    args = ap.parse_args(argv)
    root = Path(args.musetalk)
    models = root / "models"
    for repo, fname, sub in FILES:
        dest = models / sub / fname
        if dest.exists() and dest.stat().st_size > 0:
            print("có rồi:", dest.relative_to(root))
            continue
        print("tải:", repo, fname, flush=True)
        p = hf_hub_download(repo, fname, local_dir=models / sub)
        print("  ->", p)
    for url, rel in URLS:
        dest = root / rel
        if dest.exists() and dest.stat().st_size > 0:
            print("có rồi:", rel)
            continue
        print("tải:", url, flush=True)
        fetch(url, dest)
    print("WEIGHTS_OK")


def fetch(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    tmp.replace(dest)


if __name__ == "__main__":
    main()
